"""Leg interface: the coordinator's view of one PRICE SOURCE.

NEXUS IB reads prices and contracts from Interactive Brokers and sends
nothing, so a leg here has no order methods at all: there is nothing on
it that could reach a market. `LocalLeg` wraps a feed in-process
(`ib_feed.IBFeed` on the desk, `simfeed.SimFeed` for the demo, a fake in
the tests). Every method speaks plain dicts, so the coordinator and the
UI never depend on the feed's own objects.

A leg's `symbol` is the contract key the feed resolves: for IBKR, the
contract's `conId` as a string. What the trader sees is the local
symbol, trading class and multiplier the feed reports beside it.
"""

import time


class LocalLeg:
    def __init__(self, broker):
        #: The feed. Named `broker` for the shape W3's code reads; it
        #: holds prices only.
        self.broker = broker
        self.name = broker.account.name

    @property
    def bars_utc(self):
        """True when this feed's history bars are stamped in true UTC
        epoch seconds (IBKR, the simulator) - no broker-clock offset to
        take off them."""
        return bool(getattr(self.broker, 'bars_utc', False))

    def connect(self):
        return self.broker.initialize()

    def close(self):
        self.broker.shutdown()

    def ping(self):
        return self.broker.is_alive()

    def account_info(self):
        """The connection's own description (which app answered, live
        or paper, server version). No balance, equity or margin: there
        is no broker account behind this desk's figures."""
        reader = getattr(self.broker, 'connection_info', None)
        info = reader() if reader else None
        if not info:
            return None
        return dict(info, account=self.name)

    def ensure_symbol(self, symbol):
        info = self.broker.ensure_symbol(symbol)
        if not info:
            return {'ok': False, 'error': f'contract {symbol} not found'}
        return {
            'ok': True,
            'volume_min': getattr(info, 'volume_min', 1.0),
            'volume_max': getattr(info, 'volume_max', 1000.0),
            'volume_step': getattr(info, 'volume_step', 1.0),
            'point': getattr(info, 'point', None),
            'tick_size': (getattr(info, 'trade_tick_size', 0)
                          or getattr(info, 'point', None)),
        }

    def tick(self, symbol):
        t = self.broker.symbol_tick(symbol)
        if not t:
            return None
        return {'bid': t.bid, 'ask': t.ask, 'last': t.last,
                'time': getattr(t, 'time', time.time()),
                'time_msc': getattr(t, 'time_msc', None),
                'bid_size': getattr(t, 'bid_size', None),
                'ask_size': getattr(t, 'ask_size', None),
                'visible': getattr(self.broker, 'last_visible',
                                   {}).get(symbol)}

    def feed_state(self, symbol):
        """Why this leg has (or has no) prices, in IBKR's words:
        {'state': LIVE | EMPTY | REFUSED | NO_SUCH_CONTRACT | NO_SESSION,
        'code', 'text'}. None when the feed cannot say."""
        reader = getattr(self.broker, 'feed_state', None)
        return reader(symbol) if reader else None

    def session_stats(self, symbol):
        return self.broker.session_stats(symbol)

    def depth(self, symbol):
        return self.broker.depth(symbol)

    def rates(self, symbol, timeframe_min, count):
        """History bars, oldest first, or None when there are none."""
        reader = getattr(self.broker, 'rates', None)
        return reader(symbol, timeframe_min, count) if reader else None

    def resubscribe(self, symbol):
        tick = self.broker.resubscribe(symbol)
        if not tick:
            return None
        return {'bid': tick.bid, 'ask': tick.ask, 'last': tick.last,
                'time': getattr(tick, 'time', time.time())}

    def terminal_report(self):
        return dict(self.broker.terminal_report(), account=self.name)

    def server_offset(self):
        """Seconds the feed's clock runs ahead of ours, or None."""
        return self.broker.server_time_offset_sec()

    def symbol_report(self, symbol):
        return dict(self.broker.symbol_report(symbol), account=self.name)

    def find_symbols(self, pattern, limit=40):
        return self.broker.find_symbols(pattern, limit)

    def line_count(self):
        """(lines streaming now, the limit) or None."""
        reader = getattr(self.broker, 'line_count', None)
        return reader() if reader else None
