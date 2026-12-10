"""VERIFY a CME calendar spread on IBKR, before the desk ever offers one
as a single instrument.

    py -3.11 tools\\bag_check.py CL NYMEX
    py -3.11 tools\\bag_check.py GC COMEX --front GCG7 --back GCJ7

Run it on the PC where IB Gateway (or TWS) is running and logged in. It
reads PRICES ONLY - it asks IBKR for:

  1. the calendar as ONE instrument (a combo, secType BAG: +1 front,
     -1 back), and
  2. the two outright months,

and prints IBKR's combo bid / ask beside the spread the two outrights
imply (front bid - back ask / front ask - back bid).

THEN LOOK AT TT PRO: open the SAME exchange-listed calendar spread there
(e.g. CL Feb27-Mar27) and compare its bid / ask with the combo line.

- If IBKR's combo bid / ask is the SAME as TT Pro's listed spread (and
  usually TIGHTER than the implied one), IBKR is showing the exchange's
  own spread book, and the desk can offer it as a one-instrument pair.
- If IBKR's combo just equals the implied price from the outrights, it
  is IBKR's own synthetic, not the exchange book: keep calendars as two
  legs.

THE CRACK (or any spread of two products), with --vs:

    py -3.11 tools\\bag_check.py HO NYMEX --vs CL --scale 42
    py -3.11 tools\\bag_check.py HO NYMEX --vs CL --scale 42 --month 202701

asks IBKR for HO - CL as ONE instrument (+1 HO, -1 CL; IBKR names it
"HO.CL", and "HO" is tried if that is refused), for the same contract
month of both (the nearest both list, or --month YYYYMM), and prints it
beside what the two legs give: as the market quotes the crack (42 x HO
- CL, $/bbl) and raw (HO - CL). Open TT's listed crack for the SAME
month (e.g. "Jan27 HO-CL Crack") and compare:

- IBKR's combo = TT's listed crack (and WIDER than the legs): IBKR shows
  the exchange's spread book - the read-only monitor can be built on it.
- IBKR's combo = what the legs give: IBKR's own synthetic - the monitor
  must wait for the TT bridge.
- No quote: IBKR's own words are printed for each name tried.

Report the printed lines and TT Pro's quote back. Nothing here sends an
order; IB Gateway's "Read-Only API" can (and should) stay ticked.
"""

import argparse
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(
    __file__))))

from ibtrader.config import AccountConfig          # noqa: E402
from ibtrader.ib_feed import IBFeed                 # noqa: E402

try:
    from dotenv import load_dotenv
    load_dotenv(os.path.join(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))), '.env'))
except ImportError:
    pass


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[1])
    parser.add_argument('symbol', help="IBKR's symbol, e.g. CL, GC")
    parser.add_argument('exchange', help='CME, CBOT, NYMEX or COMEX')
    parser.add_argument('--front', help='front local symbol, e.g. CLF7')
    parser.add_argument('--back', help='back local symbol, e.g. CLG7')
    parser.add_argument('--samples', type=int, default=3)
    parser.add_argument('--vs', help="the product SOLD in the spread, "
                                     "e.g. CL for the HO - CL crack")
    parser.add_argument('--vs-exchange', help='its exchange, if not the '
                                              'same')
    parser.add_argument('--scale', type=float, default=1.0,
                        help='the first product read x this, as the '
                             'market quotes the spread (42 for HO / RB '
                             'in $/bbl)')
    parser.add_argument('--month', help='contract month, YYYYMM')
    args = parser.parse_args()

    account = AccountConfig('ibkr')
    print(f'Connecting to {account.app} on {account.host}:{account.port} '
          f'(client {account.client_id} + 9, read-only)...')
    feed = IBFeed(account, client_id_offset=9)
    if not feed.initialize():
        print(f'IBKR did not answer: {feed.last_error}')
        return 2
    try:
        if args.vs:
            return crack(feed, args)
        months, why = feed.contract_months(args.symbol, args.exchange)
        if why:
            print(why)
            return 2
        by_local = {m['local_symbol']: m for m in months}
        front = by_local.get(args.front) if args.front else months[0]
        back = by_local.get(args.back) if args.back else months[1]
        if not front or not back:
            print('Months IBKR lists:', ', '.join(by_local))
            return 2
        print(f"Calendar {front['local_symbol']} - {back['local_symbol']} "
              f"(front minus back), conIds {front['con_id']} / "
              f"{back['con_id']}")
        print(f"{'':12}{'bid':>12}{'ask':>12}")
        for i in range(args.samples):
            q = feed.combo_tick(front['con_id'], back['con_id'])
            if not q.get('ok'):
                print('IBKR refused:', q.get('error'))
                return 1
            stamp = time.strftime('%H:%M:%S')
            print(f"{stamp} combo  {fmt(q['combo_bid'])}{fmt(q['combo_ask'])}"
                  f"   <- IBKR's BAG")
            print(f"{stamp} implied{fmt(q['implied_bid'])}"
                  f"{fmt(q['implied_ask'])}   <- from the two outrights")
        state = feed.feed_state(str(front['con_id']))
        print('Front month market data:', state.get('text'))
        print('\nNow compare the combo line with TT Pro\'s quote for the '
              'same listed spread, and report both back.')
        return 0
    finally:
        feed.shutdown()


def pick(rows, month):
    by_month = {}
    for row in rows:
        by_month.setdefault(str(row.get('contract_month') or ''), row)
    return by_month.get(month) if month else None, by_month


def crack(feed, args):
    """The spread of two products, IBKR's combo beside the legs."""
    rows_b, why = feed.contract_months(args.symbol, args.exchange)
    if why:
        print(why)
        return 2
    rows_s, why = feed.contract_months(args.vs, args.vs_exchange
                                       or args.exchange)
    if why:
        print(why)
        return 2
    _, months_b = pick(rows_b, None)
    _, months_s = pick(rows_s, None)
    common = sorted(set(months_b) & set(months_s))
    month = args.month or (common[0] if common else None)
    if month not in months_b or month not in months_s:
        print(f'No month both list{" as " + month if month else ""}. '
              f'{args.symbol}: {", ".join(sorted(months_b))}; {args.vs}: '
              f'{", ".join(sorted(months_s))}')
        return 2
    buy, sell = months_b[month], months_s[month]
    k = args.scale
    print(f"{args.symbol} - {args.vs}, {month}: +1 {buy['local_symbol']} "
          f"(conId {buy['con_id']}), -1 {sell['local_symbol']} "
          f"(conId {sell['con_id']})")
    names = [f'{args.symbol}.{args.vs}', args.symbol]
    print(f"{'':16}{'bid':>12}{'ask':>12}")
    for _ in range(args.samples):
        q = feed.combo_quote(buy['con_id'], sell['con_id'], names)
        if not q.get('ok'):
            print('IBKR refused:', q.get('error'))
            return 1
        stamp = time.strftime('%H:%M:%S')
        for name, said in q['tried']:
            if said != 'quoted':
                print(f'{stamp} combo "{name}": {said}')
        print(f"{stamp} combo   {fmt(q['combo_bid'])}{fmt(q['combo_ask'])}"
              f"   <- IBKR's BAG"
              + (f' "{q["symbol"]}"' if q.get('symbol') else ''))
        lo, hi = legs(q, k)
        print(f"{stamp} legs x{k:g} {fmt(lo)}{fmt(hi)}   <- {k:g} x "
              f"{args.symbol} - {args.vs}, as the market quotes it")
        lo, hi = legs(q, 1.0)
        print(f"{stamp} legs raw {fmt(lo)}{fmt(hi)}   <- {args.symbol} - "
              f"{args.vs}, each in its own units")
    print(f"\nNow open TT's listed {args.symbol}-{args.vs} spread for "
          f"{month} and report its bid / ask beside these lines.")
    return 0


def legs(q, k):
    """What the two legs give for the spread: sell it = buy-leg bid -
    sell-leg ask; buy it = buy-leg ask - sell-leg bid."""
    b, s = q.get('buy') or {}, q.get('sell') or {}
    if None in (b.get('bid'), b.get('ask'), s.get('bid'), s.get('ask')):
        return None, None
    return k * b['bid'] - s['ask'], k * b['ask'] - s['bid']


def fmt(value):
    return f'{value:>12.4f}' if value is not None else f"{'—':>12}"


if __name__ == '__main__':
    sys.exit(main())
