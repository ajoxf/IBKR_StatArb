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

from .contracts import scaled_report, split_symbol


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

    # A symbol may carry a quote scale (`conId*42`): the feed is asked for
    # the contract itself, and every PRICE coming back is x scale, every
    # contract size / scale. Nothing past this class knows the difference.

    def ensure_symbol(self, symbol):
        raw, scale = split_symbol(symbol)
        info = self.broker.ensure_symbol(raw)
        if not info:
            return {'ok': False, 'error': f'contract {raw} not found'}
        point = getattr(info, 'point', None)
        tick = (getattr(info, 'trade_tick_size', 0) or point)
        return {
            'ok': True,
            'volume_min': getattr(info, 'volume_min', 1.0),
            'volume_max': getattr(info, 'volume_max', 1000.0),
            'volume_step': getattr(info, 'volume_step', 1.0),
            'point': None if point is None else point * scale,
            'tick_size': None if tick is None else tick * scale,
        }

    def tick(self, symbol):
        raw, scale = split_symbol(symbol)
        t = self.broker.symbol_tick(raw)
        if not t:
            return None

        def x(value):
            return None if value is None else value * scale
        return {'bid': x(t.bid), 'ask': x(t.ask), 'last': x(t.last),
                'time': getattr(t, 'time', time.time()),
                'time_msc': getattr(t, 'time_msc', None),
                'bid_size': getattr(t, 'bid_size', None),
                'ask_size': getattr(t, 'ask_size', None),
                'visible': getattr(self.broker, 'last_visible',
                                   {}).get(raw)}

    def feed_state(self, symbol):
        """Why this leg has (or has no) prices, in IBKR's words:
        {'state': LIVE | EMPTY | REFUSED | NO_SUCH_CONTRACT | NO_SESSION,
        'code', 'text'}. None when the feed cannot say."""
        reader = getattr(self.broker, 'feed_state', None)
        return reader(split_symbol(symbol)[0]) if reader else None

    def session_stats(self, symbol):
        """Volume and open interest: counts of contracts, not prices."""
        return self.broker.session_stats(split_symbol(symbol)[0])

    def depth(self, symbol):
        raw, scale = split_symbol(symbol)
        book = self.broker.depth(raw)
        if not book or scale == 1.0:
            return book
        try:
            return [dict(level, price=level['price'] * scale)
                    if isinstance(level, dict) and 'price' in level
                    else level for level in book]
        except TypeError:
            return book

    def rates(self, symbol, timeframe_min, count):
        """History bars, oldest first, or None when there are none."""
        raw, scale = split_symbol(symbol)
        reader = getattr(self.broker, 'rates', None)
        bars = reader(raw, timeframe_min, count) if reader else None
        if not bars or scale == 1.0:
            return bars
        out = []
        for bar in bars:
            row = dict(bar)
            for key in ('open', 'high', 'low', 'close'):
                if row.get(key) is not None:
                    row[key] = row[key] * scale
            out.append(row)
        return out

    def history_between(self, symbol, timeframe_min, start, end):
        """One contract's bars between two times (UTC epoch seconds), in
        the quoted units, for the long backtest: (bars, source) or
        (None, why)."""
        raw, scale = split_symbol(symbol)
        reader = getattr(self.broker, 'history_between', None)
        if reader is None:
            return None, 'this price source keeps no dated history'
        bars, source = reader(raw, timeframe_min, start, end)
        if not bars or scale == 1.0:
            return bars, source
        out = []
        for bar in bars:
            row = dict(bar)
            for key in ('open', 'high', 'low', 'close'):
                if row.get(key) is not None:
                    row[key] = row[key] * scale
            out.append(row)
        return out, source

    def continuous_daily(self, symbol, years=7):
        """Years of daily closes of the product behind this leg's
        contract (IBKR's continuous future), in the QUOTED units (x the
        leg's scale): (bars, info) or (None, why)."""
        raw, scale = split_symbol(symbol)
        reader = getattr(self.broker, 'continuous_daily', None)
        if reader is None:
            return None, 'this price source keeps no long daily history'
        bars, info = reader(raw, years)
        if not bars or scale == 1.0:
            return bars, info
        return [dict(bar, close=bar['close'] * scale) for bar in bars], info

    def resubscribe(self, symbol):
        raw, scale = split_symbol(symbol)
        tick = self.broker.resubscribe(raw)
        if not tick:
            return None
        def x(value):
            return None if value is None else value * scale
        return {'bid': x(tick.bid), 'ask': x(tick.ask), 'last': x(tick.last),
                'time': getattr(tick, 'time', time.time())}

    def terminal_report(self):
        return dict(self.broker.terminal_report(), account=self.name)

    def server_offset(self):
        """Seconds the feed's clock runs ahead of ours, or None."""
        return self.broker.server_time_offset_sec()

    def symbol_report(self, symbol):
        raw, scale = split_symbol(symbol)
        report_row = scaled_report(self.broker.symbol_report(raw), scale)
        return dict(report_row, account=self.name)

    def find_symbols(self, pattern, limit=40):
        return self.broker.find_symbols(pattern, limit)

    def line_count(self):
        """(lines streaming now, the limit) or None."""
        reader = getattr(self.broker, 'line_count', None)
        return reader() if reader else None
