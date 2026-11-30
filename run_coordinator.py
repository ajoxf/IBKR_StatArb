"""Start the engine on its own (start.py does this for you).

    python run_coordinator.py --config config.json

Connects to Interactive Brokers (IB Gateway or TWS, already running and
logged in on this machine) for PRICES ONLY, fuses the two legs' prices
into a spread per configured pair, and publishes one status snapshot
the ladders, the Market Grid and the Trading Monitor all render from.
It sends no order: every trade is placed by hand in TT and RECORDED
here.
"""

import argparse
import logging
import signal
import sys
import threading

from ibtrader.commands import CommandRunner
from ibtrader.config import TraderConfig
from ibtrader.coordinator import Coordinator
from ibtrader.database import Store
from ibtrader import logsetup
from ibtrader.legs import LocalLeg


def build_legs(config):
    """One leg per price source. A source that does not answer is
    simply absent - NOT fatal: `leg_factory` tries it again."""
    legs = {}
    for name, account in config.accounts.items():
        leg = feed_leg(account)
        if leg is not None:
            legs[name] = leg
    return legs


def feed_leg(account):
    """IBKR (IB Gateway or TWS) or the simulator, as a price leg. None
    when it does not answer - retried later by `leg_factory`."""
    if account.is_sim:
        from ibtrader.simfeed import SimFeed
        leg = LocalLeg(SimFeed(account))
    else:
        from ibtrader.ib_feed import IBFeed
        leg = LocalLeg(IBFeed(account))
    if leg.connect():
        logging.info("price source '%s' connected (%s)", account.name,
                     account.exchange)
        return leg
    logging.error("price source '%s' did not connect: %s", account.name,
                  getattr(leg.broker, 'last_error', None) or 'no answer')
    return None


def leg_factory(config):
    """Try ONCE to bring up a price source that was not answering."""
    def connect(name):
        account = config.accounts.get(name)
        return feed_leg(account) if account is not None else None
    return connect


def main():
    parser = argparse.ArgumentParser(description='NEXUS IB engine')
    parser.add_argument('--config', default='config.json')
    parser.add_argument('--status', default='status.json')
    parser.add_argument('--commands', default='commands.jsonl')
    parser.add_argument('--results', default='results.json')
    parser.add_argument('--db', default='ibtrader.db')
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.INFO,
        format='%(asctime)s - %(levelname)s - [coord] %(message)s',
        handlers=[logging.StreamHandler(sys.stdout)])
    logsetup.setup('coordinator')

    config = TraderConfig.from_file(args.config)
    legs = build_legs(config)
    if not legs:
        logging.error(
            'IBKR did not answer yet — starting anyway, and retrying. Is IB '
            'Gateway / TWS running and logged in, with the API enabled? '
            '(%s)', args.config)

    coordinator = Coordinator(config, legs, status_path=args.status,
                              store=Store(args.db),
                              leg_factory=leg_factory(config))
    # PRIME before the first drain: a command written to a process that
    # is gone must not be replayed now, at today's prices.
    runner = CommandRunner(coordinator, args.commands, args.results)
    runner.prime()
    coordinator.commands = runner

    def stop(signum, frame):
        # Recorded positions stay in the database and come back at the
        # next start. Nothing is closed: there is nothing to close here.
        coordinator.stop()
        sys.exit(0)

    signal.signal(signal.SIGINT, stop)
    signal.signal(signal.SIGTERM, stop)
    threading.Thread(target=coordinator.serve_commands, daemon=True).start()
    coordinator.run()


if __name__ == '__main__':
    main()
