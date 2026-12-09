"""Fakes. The whole desk is testable with nothing in here needing IBKR,
a network or a clock (the IBKR price module itself is tested against
`fake_ib.py`, which stands in for IB Gateway / TWS).

`FakeBroker` is a PRICE source: quotes, contract specs, history. It has
no order methods because nothing on this desk sends an order; trades
are RECORDED by `ibtrader.recorder`.
"""

import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ibtrader.config import PairConfig, TraderConfig           # noqa: E402
from ibtrader.legs import LocalLeg                             # noqa: E402


class FakeSymbol:
    def __init__(self, name, bid, ask, contract_size=100.0, volume_min=0.01,
                 volume_step=0.01, volume_max=100.0, tick_size=0.01,
                 trade_allowed=True, swap_long=None, swap_short=None,
                 swap_mode=None, expiry=0):
        self.name = name
        self.bid = bid
        self.ask = ask
        self.contract_size = contract_size
        self.volume_min = volume_min
        self.volume_step = volume_step
        self.volume_max = volume_max
        self.tick_size = tick_size
        self.trade_allowed = trade_allowed
        #: What the broker charges to hold this symbol overnight, and
        #: WHAT UNITS that figure is in. None on both by default: most
        #: symbols on a fixture have no swap, and a fixture that always
        #: reported one would make the "unconvertible is not zero" test
        #: pass on anything.
        self.swap_long = swap_long
        self.swap_short = swap_short
        self.swap_mode = swap_mode
        self.expiry = expiry
        self.time = 1_700_000_000
        #: {'open','high','low','volume'} when this broker publishes a
        #: session for the symbol, None when it does not.
        self.session = None

    def quote(self, bid, ask):
        self.bid, self.ask = bid, ask
        self.time += 1


class FakeBroker:
    """One account's book, in memory."""

    def __init__(self, name='fake', symbols=None, timeline=None, login=None):
        self.account = SimpleNamespace(name=name)
        #: One MT5 login per broker, DIFFERENT per account by default —
        #: two legs reporting the same login is a real fault (both
        #: runners attached to one terminal), and a fixture that always
        #: modelled it would make the test for it pass on anything.
        self.login = login or (100000 + (abs(hash(name)) % 8999))
        #: What this account is geared at. None models a broker that
        #: reports none — where a margin the terminal cannot price has
        #: no fallback either, and the target must simply not appear.
        self.leverage = 100
        self.symbols = {s.name: s for s in (symbols or [])}
        #: ticket -> position dict. Hedging mode: one per fill.
        self.positions = {}
        self.pendings = {}
        #: Every request that reached the broker, in order, so a test can
        #: assert that an "unwind" never sent an opposite market order.
        self.sent = []
        #: Shared across both accounts when the fixture passes one, so a
        #: test can assert which leg reached its broker FIRST.
        self.timeline = [] if timeline is None else timeline
        self.fail_symbols = set()
        #: Fails CLOSES only, leaving entries working — the shape of a
        #: leg that goes on and then cannot be taken off again.
        self.fail_closes = set()
        self.reject_orders = {}          # symbol -> error string
        #: symbol -> price points a market order fills WORSE than the
        #: touch it was sent at: a broker that executes off its quote.
        self.fill_worse = {}
        #: symbol -> (lots that DEAL anyway, the broker's refusal).
        #: The shape the real fault had: order_send answers with a
        #: retcode that is not DONE, and a position is on regardless -
        #: 10010 DONE_PARTIAL, or a rejection that lands after the
        #: first deal. A fake that can only reject cleanly cannot see
        #: it, which is why nothing caught this until a desk did.
        self.refuse_but_fill = {}
        #: Margin per lot this terminal reports, or None for a broker
        #: that cannot price it.
        self.margin_per_lot = None
        #: symbol -> was it in Market Watch when a tick was last read?
        #: The real one records this on every read; the fake says every
        #: symbol it knows is watched.
        self.last_visible = {}
        self.next_ticket = 1000
        self.next_deal = 500000
        self.connected = False
        #: MT5's own deal history — what `order_log()` reads back, and
        #: what the journal is built from. The fake records a deal on
        #: every fill, exactly as the terminal does, including for
        #: positions opened outside this system.
        self.deals = []
        #: Seconds the broker's clock runs ahead of ours.
        self.server_offset_sec = 3 * 3600
        #: Our own clock, so a test can put a fill in the past. The real
        #: one stamps every deal and position with the SERVER's wall
        #: clock; the fake does too (`_stamp`), because the whole point
        #: of the naked-window measurement is that those two clocks are
        #: hours apart and the offset has to come off before they can be
        #: subtracted.
        self.now = time.time
        #: symbol -> MT5 history bars, oldest first, as `rates` returns
        #: them. A symbol with none answers None — the terminal had no
        #: history — which is NOT an empty list.
        self.bars = {}
        #: (symbol, timeframe in minutes, count) for every history read.
        self.rates_asked = []

    # -- helpers for tests -------------------------------------------------

    def quote(self, symbol, bid, ask):
        self.symbols[symbol].quote(bid, ask)

    # -- the BrokerSession interface --------------------------------------

    def initialize(self):
        self.connected = True
        return True

    def connection_info(self):
        return {'app': 'FAKE', 'server_version': 176, 'paper': True,
                'login': self.login, 'connected': self.connected}

    def line_count(self):
        return (len(self.symbols), 100)

    def shutdown(self):
        self.connected = False

    def is_alive(self):
        return self.connected

    def ensure_symbol(self, symbol):
        info = self.symbols.get(symbol)
        if info is not None:
            self.last_visible[symbol] = True
        return info

    def resubscribe(self, symbol):
        """Dropped from Market Watch and taken back. The fake counts
        it, because the point of the button is that it HAPPENS."""
        self.resubscribed = getattr(self, 'resubscribed', [])
        self.resubscribed.append(symbol)
        info = self.symbols.get(symbol)
        if info is None:
            return None
        info.time += 1                    # a fresh tick, as a real one is
        from types import SimpleNamespace
        return SimpleNamespace(bid=info.bid, ask=info.ask, last=info.bid,
                               time=info.time)

    def depth(self, symbol):
        """The DOM this broker publishes, or None.

        None by default: most CFD accounts publish no depth at all, and
        that is the case the ladder has to handle without inventing a
        size.
        """
        return getattr(self, 'depth_book', None)

    def session_stats(self, symbol):
        """What the terminal publishes for this symbol's own session.

        None when the broker publishes nothing, which is the case the
        ladder has to fall back from — several brokers fill in no
        session fields at all for CFDs.
        """
        info = self.symbols.get(symbol)
        if info is None or getattr(info, 'session', None) is None:
            return None
        return dict(info.session, symbol=symbol)

    def symbol_info(self, symbol):
        return self.symbols.get(symbol)

    def symbol_tick(self, symbol):
        info = self.symbols.get(symbol)
        if info is None:
            return None
        return SimpleNamespace(bid=info.bid, ask=info.ask,
                               last=(info.bid + info.ask) / 2, time=info.time)

    def find_symbols(self, pattern, limit=40):
        needle = (pattern or '').upper()
        return [{'symbol': s.name, 'description': s.name,
                 'contract_size': s.contract_size, 'volume_min': s.volume_min,
                 'volume_max': s.volume_max, 'volume_step': s.volume_step}
                for s in self.symbols.values() if needle in s.name.upper()]

    def symbol_report(self, symbol):
        info = self.symbols.get(symbol)
        if info is None:
            return {'symbol': symbol, 'found': False,
                    'error': f'{symbol} does not exist on this broker'}
        return {
            'symbol': symbol, 'found': True, 'description': symbol,
            'visible': True, 'bid': info.bid, 'ask': info.ask,
            'digits': 2, 'point': info.tick_size, 'tick_size': info.tick_size,
            'tick_value': info.contract_size * info.tick_size,
            'contract_size': info.contract_size,
            'volume_min': info.volume_min, 'volume_max': info.volume_max,
            'volume_step': info.volume_step, 'currency': 'USD',
            'filling_mode': 1, 'trade_mode': 4,
            'trade_allowed': info.trade_allowed,
            'expiry': getattr(info, 'expiry', 0),
            'swap_long': info.swap_long, 'swap_short': info.swap_short,
            'swap_mode': info.swap_mode, 'swap_rollover3days': 3,
        }

    def rates(self, symbol, timeframe_min, count):
        self.rates_asked.append((symbol, timeframe_min, count))
        bars = self.bars.get(symbol)
        return None if bars is None else [dict(b) for b in bars[-count:]]

    def server_time_offset_sec(self):
        """Seconds this broker's clock runs ahead of ours — measured
        from a tick, as the real one does."""
        return self.server_offset_sec

    def terminal_report(self):
        return {'library': True, 'terminal': True, 'logged_in': True,
                'algo_trading': True, 'hedging': True,
                'login': self.login, 'server': 'FakeServer'}

class FakeLeg(LocalLeg):
    """The real LocalLeg over a FakeBroker — the wiring is under test too."""

    def __init__(self, broker):
        super().__init__(broker)
        self.broker.initialize()


@pytest.fixture
def gold_symbols():
    #: Spot 0.01-lot minimum against a future's 0.10 — CFI's real shape,
    #: and the reason a click is quoted in spreads rather than leg lots.
    return (FakeSymbol('XAUUSD_', 4292.00, 4292.20, contract_size=100.0,
                       volume_min=0.01, volume_step=0.01),
            FakeSymbol('GC1226', 4351.00, 4351.40, contract_size=100.0,
                       volume_min=0.10, volume_step=0.10))


@pytest.fixture
def timeline():
    """Every request that reached EITHER broker, in the order it did."""
    return []


@pytest.fixture
def legs(gold_symbols, timeline):
    spot, future = gold_symbols
    a = FakeLeg(FakeBroker('acct_a', [spot], timeline))
    b = FakeLeg(FakeBroker('acct_b', [future], timeline))
    return {'acct_a': a, 'acct_b': b}


@pytest.fixture
def pair():
    return PairConfig(
        'XAUUSD_|GC1226', name='Gold basis',
        leg_a={'account': 'acct_a', 'symbol': 'XAUUSD_'},
        leg_b={'account': 'acct_b', 'symbol': 'GC1226'},
        hedge_ratio=1.0, hedge_ratio_for='XAUUSD_|GC1226',
        increment=0.01, default_quantity=1.0,
        # What ONE Qty is on each leg. Typed now, not derived — and set
        # to what this pair's matched minimum used to resolve to, so
        # every test written against that size goes on testing what it
        # was written to test. The future's minimum is 0.10 against the
        # spot's 0.01, which is CFI's real shape and the reason a click
        # is quoted in Qty rather than in lots.
        clip_lots_a=0.10, clip_lots_b=0.10)


@pytest.fixture
def config(pair):
    cfg = TraderConfig(pairs={pair.key: pair})
    return cfg


@pytest.fixture(autouse=True)
def _algos_start_off(monkeypatch):
    """The desk starts every Algo in SIGNALS (ALGO_ON_AT_START). The
    tests written for W3's ladder start with it OFF, as W3 did; the
    tests of the auto-start switch it back on."""
    from ibtrader import config as cfg
    monkeypatch.setitem(cfg.DEFAULT_SETTINGS, 'ALGO_ON_AT_START', False)
    # The correlation-break filter ships ON (`algo.CORR_ON_DEFAULT`) and
    # reads daily bars these fakes do not have. The tests written before
    # it start with it off; its own tests switch it on.
    from ibtrader import algo as algo_module
    monkeypatch.setitem(algo_module.DEFAULT_PARAMS, 'corr_on', False)
    # Depth-confirmed stops ship ON too; the stop tests written before
    # them expect a breach to fire on the poll that sees it.
    monkeypatch.setitem(algo_module.DEFAULT_PARAMS, 'stop_confirm_on',
                        False)
    # The History keeps expired months on disk and paces its requests
    # on the desk; a test keeps nothing on disk and waits for nothing.
    monkeypatch.setitem(cfg.DEFAULT_SETTINGS, 'HISTORY_CACHE_DIR', '')
    monkeypatch.setitem(cfg.DEFAULT_SETTINGS, 'HISTORY_REQUEST_GAP_SEC', 0.0)
    # The spread scanner runs on its own schedule on the desk; a test
    # never starts one unless it asks, and keeps nothing on disk.
    monkeypatch.setitem(cfg.DEFAULT_SETTINGS, 'SCAN_EVERY_HOURS', 0.0)
    monkeypatch.setitem(cfg.DEFAULT_SETTINGS, 'SCAN_DIR', '')


@pytest.fixture(autouse=True)
def _no_economic_calendar(monkeypatch):
    """The calendar reads BLS, DOL and EIA on the trading PC. A
    coordinator built in a test has it off; the tests of the calendar
    itself switch it on, with agencies of their own."""
    from ibtrader import config as cfg, econcal

    def offline(*args, **kwargs):
        raise ConnectionError('no network in tests')
    monkeypatch.setitem(cfg.DEFAULT_SETTINGS, 'CALENDAR_ON', False)
    monkeypatch.setattr(econcal, '_http_get', offline)
    monkeypatch.setattr(econcal, '_http_post_json', offline)


def pytest_configure(config):
    # Marks this suite uses, so pytest does not warn about them.
    config.addinivalue_line('markers', 'quote: a test of the quoting path')
