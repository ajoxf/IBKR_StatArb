"""CHECK IBKR'S PRICES AGAINST TT PRO, before trusting a single signal.

    py -3.11 tools\\ib_prices.py GC COMEX SI COMEX CL NYMEX HO NYMEX

Run it on the PC where IB Gateway (or TWS) is running and logged in. For
each product it lists IBKR's months (sorted by expiry) and then streams
the front TWO months' bid / ask for a few seconds, with IBKR's own words
for any leg that has no price (a missing subscription says which
exchange). Compare the bid / ask with TT Pro's for the SAME contracts,
and report back what you see. Prices only - nothing is ever sent; IB
Gateway's "Read-Only API" can (and should) stay ticked.
"""

import argparse
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(
    __file__))))

from ibtrader import contracts                       # noqa: E402
from ibtrader.config import AccountConfig            # noqa: E402
from ibtrader.ib_feed import IBFeed                  # noqa: E402

try:
    from dotenv import load_dotenv
    load_dotenv(os.path.join(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))), '.env'))
except ImportError:
    pass


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[1])
    parser.add_argument('pairs', nargs='+',
                        help='SYMBOL EXCHANGE, repeated: GC COMEX CL NYMEX')
    parser.add_argument('--seconds', type=float, default=8.0)
    parser.add_argument('--months', type=int, default=2)
    args = parser.parse_args()
    if len(args.pairs) % 2:
        parser.error('give SYMBOL EXCHANGE pairs, e.g. GC COMEX')

    account = AccountConfig('ibkr')
    print(f'Connecting to {account.app} on {account.host}:{account.port} '
          f'(client {account.client_id} + 8, read-only)...')
    feed = IBFeed(account, client_id_offset=8)
    if not feed.initialize():
        print(f'IBKR did not answer: {feed.last_error}')
        return 2
    info = feed.connection_info()
    print(f"Connected: {info['app']} server {info['server_version']}, "
          f"{'PAPER' if info['paper'] else 'LIVE account'}; farms "
          f"{info['farms'] or '(not reported yet)'}")
    try:
        wanted = []
        for symbol, exchange in zip(args.pairs[::2], args.pairs[1::2]):
            rows, why = feed.contract_months(symbol, exchange.upper())
            if why:
                print(f'{symbol} {exchange}: {why}')
                continue
            print(f'\n{symbol} on {exchange}: ' + ', '.join(
                f"{r['local_symbol']} ({r['last_trade_date']})"
                for r in rows))
            for row in rows[:args.months]:
                tick = contracts.describe_tick(
                    row['min_tick'], row['multiplier'],
                    row['price_magnifier'], row['currency'])
                print(f"  {row['local_symbol']:8} conId {row['con_id']:<10} "
                      f"class {row['trading_class']:5} mult "
                      f"{row['multiplier']:>7} tick {tick}")
                wanted.append(row)
        for row in wanted:
            feed.symbol_tick(str(row['con_id']))
        print(f'\nStreaming for {args.seconds:g}s - compare with TT Pro:')
        end = time.time() + args.seconds
        while time.time() < end:
            time.sleep(min(2.0, max(0.1, end - time.time())))
            stamp = time.strftime('%H:%M:%S')
            for row in wanted:
                con = str(row['con_id'])
                tick = feed.symbol_tick(con)
                state = feed.feed_state(con)
                if tick:
                    print(f'{stamp} {row["local_symbol"]:8} bid '
                          f'{tick.bid:>12} ask {tick.ask:>12}   '
                          f'{state.get("text")}')
                else:
                    print(f'{stamp} {row["local_symbol"]:8} -- '
                          f'{state.get("state")}: {state.get("text")}')
        return 0
    finally:
        feed.shutdown()


if __name__ == '__main__':
    sys.exit(main())
