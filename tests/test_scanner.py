"""The spread scanner: hand-checked scores, the walk-forward replay, and
the reading loop against a stub IBKR leg (each contract read once,
today's unfinished bar left out, the lock held per request)."""

import threading

import pytest

from ibtrader import catalogue, scanner

DAY = scanner.DAY
CAL = {'key': 'XX|XX|calendar', 'name': 'XX calendar', 'kind': 'calendar',
       'group': 'Energy'}


def con(con_id, local, currency='USD', multiplier='10', tick=0.01,
        month='202702', days_left=60):
    return {'con_id': con_id, 'local_symbol': local, 'currency': currency,
            'multiplier': multiplier, 'min_tick': tick,
            'contract_month': month, 'days_left': days_left,
            'trading_class': local[:2], 'exchange': 'NYMEX',
            'last_trade_date': '20270120'}


def alternating(n):
    """A spread of +1, -1, +1, ...: mean 0, deviation 1."""
    return [1.0 if i % 2 == 0 else -1.0 for i in range(n)]


def calendar_closes(spread):
    """Leg A flat at 100, so B - A is the spread itself."""
    a = [100.0] * len(spread)
    b = [100.0 + s for s in spread]
    return a, b


# --- the replay ------------------------------------------------------------

def test_the_replay_takes_a_stretch_back_to_the_mean_and_pays_the_trip():
    s = alternating(130) + [3.0, -1.0] + alternating(10)
    a, b = calendar_closes(s)
    rep = scanner.replay(a, b, 10.0, 10.0, trip=5.0, calendar=True)
    # In at +3 (z = 3, short the spread), out the next day at -1 (z = -1,
    # back past the mean): 4 points x k 10 = 40, less the 5 trip.
    assert rep['trades'] == 1
    only = rep['list'][0]
    assert (only['in'], only['out'], only['side'], only['why']) == \
        (130, 131, 'H to L', 'back')
    assert only['gross'] == pytest.approx(40.0)
    assert rep['net'] == pytest.approx(35.0)
    assert rep['wins'] == 1 and rep['worst'] == pytest.approx(35.0)


def test_the_replay_stops_a_stretch_that_keeps_going():
    s = alternating(130) + [3.0, 5.0] + alternating(10)
    a, b = calendar_closes(s)
    rep = scanner.replay(a, b, 10.0, 10.0, trip=5.0, calendar=True)
    first = rep['list'][0]
    # z = 5 against the entry's mean and deviation: past the stop of 4.
    assert first['why'] == 'stop'
    assert first['gross'] == pytest.approx(-20.0)
    assert first['net'] == pytest.approx(-25.0)


def test_the_replay_uses_only_the_days_before_each_day():
    """A stretch on day 130 is judged on days 70-129 only: the same
    series with wild days AFTER it gives the same entry."""
    s = alternating(130) + [3.0, -1.0]
    a, b = calendar_closes(s)
    plain = scanner.replay(a, b, 10.0, 10.0, trip=0.0, calendar=True)
    later = calendar_closes(s + [50.0, -50.0, 50.0])
    wild = scanner.replay(later[0], later[1], 10.0, 10.0, trip=0.0,
                          calendar=True)
    assert plain['list'][0]['in'] == wild['list'][0]['in'] == 130


def test_an_unpriced_trip_leaves_the_replay_net_unknown_not_zero():
    s = alternating(130) + [3.0, -1.0]
    a, b = calendar_closes(s)
    rep = scanner.replay(a, b, 10.0, 10.0, trip=None, calendar=True)
    assert rep['trades'] == 1
    assert rep['net'] is None and rep['wins'] is None
    # CONTROL: priced, it is a number.
    assert scanner.replay(a, b, 10.0, 10.0, trip=0.0,
                          calendar=True)['net'] == pytest.approx(40.0)


# --- one spread scored -----------------------------------------------------

def _closes(values, start=19000):
    return {start + i: v for i, v in enumerate(values)}


def test_a_stretched_spread_is_scored_with_its_z_side_and_percentile():
    s = alternating(150) + [3.0]
    a, b = calendar_closes(s)
    row = scanner.score(CAL, con(1, 'XXG7'), con(2, 'XXH7'), _closes(a),
                        _closes(b), fee=2.5)
    # The last 60 days before today: mean 0, deviation 1.
    assert row['z'] == pytest.approx(3.0)
    assert row['side'] == 'H to L' and row['stretched'] is True
    # 3 is above all 150 other days: (150 + 0.5) / 151.
    assert row['pct'] == pytest.approx(100.0 * 150.5 / 151)
    assert row['ratio']['label'] == '1 : 1' and row['beta'] == 1.0
    # One tick (0.01) of each leg x 10, plus 2 x 2.5 a contract each leg.
    assert row['round_trip'] == pytest.approx(0.01 * 10 * 2 + 2 * 5.0)
    assert row['days'] == 151 and row['note'] is None
    # CONTROL: back inside the band it is not stretched.
    calm = calendar_closes(alternating(151))
    row = scanner.score(CAL, con(1, 'XXG7'), con(2, 'XXH7'),
                        _closes(calm[0]), _closes(calm[1]), fee=2.5)
    assert row['stretched'] is False and abs(row['z']) <= 1.0001


def test_two_currencies_are_not_priced():
    a, b = calendar_closes(alternating(150) + [3.0])
    row = scanner.score(CAL, con(1, 'XXG7'), con(2, 'YYH7', currency='EUR'),
                        _closes(a), _closes(b), fee=2.5)
    assert row['z'] is None and 'different currencies' in row['note']
    # CONTROL: one currency, it is scored.
    row = scanner.score(CAL, con(1, 'XXG7'), con(2, 'YYH7'), _closes(a),
                        _closes(b), fee=2.5)
    assert row['z'] is not None


def test_a_leg_without_a_multiplier_says_which_leg():
    a, b = calendar_closes(alternating(150) + [3.0])
    row = scanner.score(CAL, con(1, 'XXG7'), con(2, 'XXH7', multiplier=''),
                        _closes(a), _closes(b), fee=2.5)
    assert row['z'] is None
    assert row['note'].startswith('leg B (XXH7): IBKR gave no multiplier')


def test_no_tick_size_leaves_the_round_trip_unpriced_and_no_candidate():
    s = []
    for _ in range(6):
        s += alternating(30) + [3.0, -1.0]
    a, b = calendar_closes(alternating(120) + s)
    row = scanner.score(CAL, con(1, 'XXG7', tick=None), con(2, 'XXH7'),
                        _closes(a), _closes(b), fee=2.5)
    assert row['round_trip'] is None and row['candidate'] is False
    assert 'no tick size' in row['note']
    # CONTROL: with both ticks it is priced, and several paying trades
    # with a sigma well above the trip make it a candidate.
    row = scanner.score(CAL, con(1, 'XXG7', tick=0.0001),
                        con(2, 'XXH7', tick=0.0001), _closes(a),
                        _closes(b), fee=0.01)
    assert row['round_trip'] is not None
    assert row['replay']['trades'] >= scanner.MIN_TRADES
    assert row['replay']['net'] > 0 and row['candidate'] is True


def test_too_few_common_days_is_said_not_scored():
    a, b = calendar_closes(alternating(50))
    row = scanner.score(CAL, con(1, 'XXG7'), con(2, 'XXH7'), _closes(a),
                        _closes(b), fee=2.5)
    assert row['z'] is None and 'only 50 days' in row['note']


def test_an_inter_commodity_spread_uses_whole_contracts():
    """B moves 2 for every 1 of A: beta 2, and with A worth 1,000 a
    point and B 1,000, the nearest whole contracts are 1 B : 2 A."""
    n = 151
    a = [50.0 + (i % 7) for i in range(n)]
    noise = alternating(n)
    b = [2.0 * x + 0.01 * e for x, e in zip(a, noise)]
    spread = dict(CAL, kind='inter', key='AA|BB|inter')
    row = scanner.score(spread, con(1, 'AAG7', multiplier='1000'),
                        con(2, 'BBG7', multiplier='1000'), _closes(a),
                        _closes(b), fee=2.5)
    assert row['ratio']['lots_a'] == 2 and row['ratio']['lots_b'] == 1
    assert row['beta'] == pytest.approx(2.0)


# --- months, ranking ---------------------------------------------------------

def test_only_liquid_months_outside_the_roll_are_held():
    gc = catalogue.product('GC')              # active G J M Q V Z
    rows = [con(1, 'GCZ6', month='202612', days_left=5),
            con(2, 'GCF7', month='202701', days_left=30),
            con(3, 'GCG7', month='202702', days_left=60),
            con(4, 'GCJ7', month='202704', days_left=120)]
    picked = scanner.pick_months(rows, gc, roll_days=10)
    # Z6 is inside the roll, F7 is not an active gold month.
    assert [r['local_symbol'] for r in picked] == ['GCG7', 'GCJ7']
    # CONTROL: with no roll window, Z6 is held.
    picked = scanner.pick_months(rows, gc, roll_days=0)
    assert picked[0]['local_symbol'] == 'GCZ6'


def test_stretched_candidates_rank_first():
    rows = [{'z': 3.0, 'candidate': False, 'stretched': True},
            {'z': 2.5, 'candidate': True, 'stretched': True},
            {'z': None, 'candidate': False, 'stretched': False},
            {'z': 0.5, 'candidate': True, 'stretched': False},
            {'z': -3.5, 'candidate': True, 'stretched': True}]
    order = [(r['z'], r['candidate']) for r in scanner.rank(rows)]
    assert order == [(-3.5, True), (2.5, True), (0.5, True),
                     (3.0, False), (None, False)]


# --- the reading loop --------------------------------------------------------

class StubBroker:
    def __init__(self, products):
        self.products = products
        self.asked = []

    def contract_months(self, symbol, exchange=None, trading_class=None):
        self.asked.append(('months', symbol))
        rows = self.products.get(symbol)
        return (rows, None) if rows else ([], f'IBKR lists no future '
                                              f'{symbol}')


class StubLeg:
    def __init__(self, broker, series, lock=None):
        self.broker = broker
        self.series = series
        self.reads = []
        self.lock = lock
        self.held = []

    def history_between(self, symbol, tf, start, end):
        self.reads.append(int(symbol))
        if self.lock is not None:
            self.held.append(self.lock.locked())
        values = self.series.get(int(symbol))
        if values is None:
            return None, '162 HMDS query returned no data'
        first = int(end) // DAY - len(values) + 1
        return [{'time': (first + i) * DAY, 'close': v}
                for i, v in enumerate(values)], 'MIDPOINT'


def _world():
    cl = [con(11, 'CLG7', month='202702'), con(12, 'CLH7', month='202703')]
    ho = [con(21, 'HOG7', month='202702')]
    broker = StubBroker({'CL': cl, 'HO': ho})
    calm = alternating(160)
    series = {11: [80.0 + x for x in calm], 12: [81.0 + 0.5 * x for x in calm],
              21: [2.5 + 0.01 * x for x in calm]}
    spreads = [s for s in scanner.universe()
               if s['key'] in ('CL|CL|calendar', 'CL|HO|inter',
                               'RB|RB|calendar')]
    return broker, series, spreads


def test_the_scan_reads_each_contract_once_and_leaves_today_out():
    broker, series, spreads = _world()
    leg = StubLeg(broker, series)
    now = 20500 * DAY + 3600
    slept = []
    out = scanner.scan(leg, now, roll_days=10, fee=2.5, spreads=spreads,
                       gap_sec=15.0, sleep=slept.append)
    # CLG7 is in both the calendar and the HO crack: read once.
    assert sorted(leg.reads) == [11, 12, 21]
    assert slept == [15.0] * 3 and out['asked'] == 3
    rows = {r['key']: r for r in out['rows']}
    # The stub's last bar is today's: never counted.
    assert rows['CL|CL|calendar']['days'] == 159
    assert rows['CL|CL|calendar']['last'] == scanner._iso(20499)
    # RB is not listed: IBKR's own words, the spread unscored.
    assert rows['RB|RB|calendar']['note'] == 'RB: IBKR lists no future RB'
    assert rows['RB|RB|calendar']['z'] is None


def test_a_contract_with_no_bars_says_why_in_ibkrs_words():
    broker, series, spreads = _world()
    del series[21]
    out = scanner.scan(StubLeg(broker, series), 20500 * DAY, fee=2.5,
                       spreads=spreads)
    row = {r['key']: r for r in out['rows']}['CL|HO|inter']
    assert row['note'] == 'HOG7: 162 HMDS query returned no data'
    # CONTROL: the calendar, whose contracts answered, is scored.
    assert {r['key']: r for r in out['rows']}['CL|CL|calendar'][
        'z'] is not None


def test_the_lock_is_held_per_request_not_for_the_whole_scan():
    broker, series, spreads = _world()
    lock = threading.Lock()
    leg = StubLeg(broker, series, lock=lock)
    free = []
    out = scanner.scan(leg, 20500 * DAY, fee=2.5, spreads=spreads,
                       lock=lock, gap_sec=1.0,
                       sleep=lambda s: free.append(not lock.locked()))
    assert leg.held and all(leg.held)          # held while asking IBKR
    assert free and all(free)                  # free while it waits
    assert out['ok'] is True


def test_the_scan_can_keep_to_commodity_groups():
    broker, series, spreads = _world()
    out = scanner.scan(StubLeg(broker, series), 20500 * DAY, fee=2.5,
                       spreads=scanner.universe(), only=('Energy',))
    assert out['rows'] and all(r['group'] == 'Energy' for r in out['rows'])
    # CONTROL: without the filter, rates and indices are there too.
    out = scanner.scan(StubLeg(broker, series), 20500 * DAY, fee=2.5,
                       spreads=scanner.universe())
    assert {'Rates', 'Equity indices'} <= {r['group'] for r in out['rows']}


# --- what is new ---------------------------------------------------------------

def _hot(key, side='H to L'):
    return {'key': key, 'name': key, 'side': side, 'z': 2.5, 'pct': 95.0,
            'candidate': True, 'stretched': True, 'a': {}, 'b': {},
            'ratio': {'label': '1 : 1'},
            'replay': {'net': 100.0, 'trades': 4, 'wins': 3}}


def test_only_stretched_candidates_not_in_the_scan_before_are_new():
    before = {'rows': [_hot('CL|CL|calendar')]}
    now = {'rows': [_hot('CL|CL|calendar'), _hot('HO|RB|inter'),
                    dict(_hot('ZC|ZW|inter'), candidate=False)]}
    assert [r['key'] for r in scanner.fresh(now, before)] == ['HO|RB|inter']
    # CONTROL: the same spread stretched the OTHER way is new again.
    now = {'rows': [_hot('CL|CL|calendar', side='L to H')]}
    assert [r['key'] for r in scanner.fresh(now, before)] == \
        ['CL|CL|calendar']


# --- the engine ------------------------------------------------------------------

import json  # noqa: E402

from ibtrader import config as cfg  # noqa: E402
from ibtrader.coordinator import Coordinator  # noqa: E402
from ibtrader.legs import LocalLeg  # noqa: E402
from ibtrader.simfeed import SimFeed  # noqa: E402


class Clock:
    def __init__(self, at):
        self.at = at

    def __call__(self):
        return self.at


@pytest.fixture
def engine(tmp_path):
    path = tmp_path / 'config.json'
    path.write_text(json.dumps({'accounts': {'sim': {'exchange': 'SIM'}},
                                'pairs': {}, 'settings': {}}))
    config = cfg.TraderConfig.from_file(str(path))
    config.settings.update(SCAN_DIR=str(tmp_path / 'scan'),
                           SCAN_GROUPS=['Grains'], SPREAD_DAY_SYNC=True,
                           SCAN_START_DELAY_SEC=300.0)
    sim = SimFeed(config.accounts['sim'])
    leg = LocalLeg(sim)
    assert leg.connect()
    clock = Clock(1_800_000_000.0)

    def make():
        return Coordinator(config, {'sim': leg},
                           status_path=str(tmp_path / 'st.json'),
                           sleep=lambda s: None, clock=clock)
    return make, config, sim, clock


def test_the_engine_scans_on_schedule_and_keeps_the_result(engine):
    make, config, sim, clock = engine
    reads = []
    real = sim.history_between

    def counted(*args):
        reads.append(args[0])
        return real(*args)
    sim.history_between = counted
    coordinator = make()
    # Off at 0: nothing, however long it waits.
    config.settings['SCAN_EVERY_HOURS'] = 0
    clock.at += 3600
    assert coordinator.scan_due() is False and not reads
    # On: not before the start delay ...
    config.settings['SCAN_EVERY_HOURS'] = 4
    coordinator = make()
    assert coordinator.scan_due() is False    # the first poll: the start
    clock.at += 60
    assert coordinator.scan_due() is False and not reads
    # ... then a scan, of the grain spreads only.
    clock.at += 300
    assert coordinator.scan_due() is True
    body = coordinator.spread_scan()
    rows = body['result']['rows']
    assert rows and {r['group'] for r in rows} == {'Grains'}
    assert any(r['z'] is not None for r in rows)
    assert body['next_at'] == pytest.approx(clock.at + 4 * 3600)
    # Not again within the 4 hours.
    asked = len(reads)
    clock.at += 3600
    assert coordinator.scan_due() is False and len(reads) == asked
    # A restart shows the kept result and asks IBKR for nothing ...
    again = make()
    again.scan_due()
    clock.at += 600
    assert again.spread_scan()['result']['at'] == body['result']['at']
    assert again.scan_due() is False and len(reads) == asked
    # ... until it is 4 hours old (CONTROL).
    clock.at += 3 * 3600
    assert again.scan_due() is True and len(reads) > asked


def test_no_scan_while_IBKR_is_not_connected(engine):
    make, config, sim, clock = engine
    config.settings['SCAN_EVERY_HOURS'] = 4
    coordinator = make()
    coordinator.scan_due()                    # the first poll: the start
    clock.at += 400
    sim.is_alive = lambda: False
    assert coordinator.scan_due() is False
    assert 'not connected' in coordinator.spread_scan()['progress']
    # CONTROL: connected, it scans (after its 10 minutes' wait).
    sim.is_alive = lambda: True
    clock.at += 601
    assert coordinator.scan_due() is True


def test_the_snapshot_carries_what_is_new(engine):
    make, config, _sim, clock = engine
    coordinator = make()
    coordinator.spread_scan(refresh=True)
    public = coordinator.snapshot()['scan']
    assert public['at'] == clock.at and public['reading'] is False
    assert isinstance(public['new'], list)


def test_telegram_says_a_new_find_once():
    from ibtrader import telegram as tg
    clock = Clock(1_800_000_000.0)
    watch = tg.AlertWatch(clock=clock)
    found = scanner.fresh({'rows': [_hot('HO|RB|inter')]}, None)
    snap = {'engine': 'up', 'pairs': {}}
    # Bearings: what was found before the bot looked is not news.
    assert watch.check(dict(snap, scan={'at': 1.0, 'new': found}), [],
                       lambda r: None) == []
    told = watch.check(dict(snap, scan={'at': 2.0, 'new': found}), [],
                       lambda r: None)
    [text] = [t for t in told if 'SPREAD SCANNER' in t]
    assert 'Leans</b>  <code>H to L' in text
    assert '4 trades, 3 won, net $100' in text
    assert 'not a signal' in text
    # Said once.
    assert not [t for t in watch.check(dict(snap, scan={'at': 2.0,
                                                         'new': found}),
                                       [], lambda r: None)
                if 'SPREAD SCANNER' in t]
