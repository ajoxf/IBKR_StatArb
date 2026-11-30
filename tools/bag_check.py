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
    args = parser.parse_args()

    account = AccountConfig('ibkr')
    print(f'Connecting to {account.app} on {account.host}:{account.port} '
          f'(client {account.client_id} + 9, read-only)...')
    feed = IBFeed(account, client_id_offset=9)
    if not feed.initialize():
        print(f'IBKR did not answer: {feed.last_error}')
        return 2
    try:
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


def fmt(value):
    return f'{value:>12.4f}' if value is not None else f"{'—':>12}"


if __name__ == '__main__':
    sys.exit(main())
