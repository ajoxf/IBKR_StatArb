"""The Algo window's History (`pairhistory`): every number a daily close
of a REAL contract the pair would have held. The arithmetic is checked
by hand; each rule about which days count has a CONTROL."""

import datetime
import json
import time

import pytest

from fake_ib import FakeGateway, gateway_feed
from ibtrader import chain, pairhistory
from ibtrader import config as cfg
from ibtrader.coordinator import Coordinator
from ibtrader.legs import LocalLeg
from ibtrader.simfeed import SimFeed
from ibtrader.webapp import create_app

DAY = 86400


def _d(text):
    return (datetime.date.fromisoformat(text)
            - datetime.date(1970, 1, 1)).days


# -- the arithmetic, by hand ------------------------------------------------

def test_the_summary_numbers_are_exactly_these():
    # B - 2 x A = 1, 2, 3, 4, 5 on five days.
    days = [(_d('2026-01-0%d' % i), 10.0, 16.0 + i, 0) for i in range(5, 10)]
    out = pairhistory.summary(days, 2.0, now=4.5, today=_d('2026-01-12'))
    assert out['days'] == 5 and out['first'] == '2026-01-05'
    assert out['last'] == '2026-01-09'
    # Above 4 of the 5 days.
    assert out['pct'] == pytest.approx(80.0)
    assert out['median'] == pytest.approx(3.0)
    # Linear interpolation: 1 + 0.4 x (2 - 1), 4 + 0.6 x (5 - 4).
    assert out['p10'] == pytest.approx(1.4)
    assert out['p90'] == pytest.approx(4.6)
    assert (out['low'], out['low_date']) == (1.0, '2026-01-05')
    assert (out['high'], out['high_date']) == (5.0, '2026-01-09')
    assert out['now_source'] == 'live mid'


def test_ties_count_half_and_no_live_price_says_which_close_stands_in():
    days = [(_d('2026-01-05'), 0.0, 1.0, 0), (_d('2026-01-06'), 0.0, 2.0, 0),
            (_d('2026-01-07'), 0.0, 2.0, 0), (_d('2026-01-08'), 0.0, 3.0, 0)]
    out = pairhistory.summary(days, 1.0, now=2.0)
    assert out['pct'] == pytest.approx(100.0 * (1 + 0.5 * 2) / 4)
    last = pairhistory.summary(days, 1.0, now=None)
    assert last['now'] == 3.0
    assert last['now_source'] == 'last daily close (2026-01-08)'


def test_the_month_table_is_each_months_median_with_its_day_count():
    days = []
    for day, value in (('2025-12-01', 10.0), ('2025-12-02', 30.0),
                       ('2025-12-03', 20.0), ('2026-01-05', 7.0),
                       ('2026-12-01', 40.0)):
        days.append((_d(day), 0.0, value, 0))
    out = pairhistory.summary(days, 1.0, now=1.0, today=_d('2026-12-08'))
    assert out['years'] == [2025, 2026]
    dec = out['months'][11]
    assert dec['current'] and not out['months'][0]['current']
    assert dec['cells']['2025'] == {'median': 20.0, 'days': 3,
                                    'low': 10.0, 'high': 30.0}
    assert dec['cells']['2026']['median'] == 40.0
    # A month with no days has no cell (the screen says "—"), never 0.
    assert out['months'][0]['cells'] == {'2026': {
        'median': 7.0, 'days': 1, 'low': 7.0, 'high': 7.0}}
    assert out['months'][5]['cells'] == {}


# -- which days count -------------------------------------------------------

class Broker:
    """Two products, months as IBKR lists them, daily bars by conId."""

    account = type('Account', (), {'name': 'ib'})()

    def __init__(self, months, bars):
        self.months = months
        self.bars = bars
        self.asked = []

    def contract(self, con_id):
        for rows in self.months.values():
            for row in rows:
                if str(row['con_id']) == str(con_id):
                    return row
        return None

    def all_months(self, symbol, exchange=None, trading_class=None):
        return list(self.months[symbol]), None


class Leg(LocalLeg):
    def history_between(self, symbol, tf, start, end):
        self.broker.asked.append(symbol)
        bars = [b for b in self.broker.bars.get(int(symbol), ())
                if start <= b['time'] < end]
        return (bars or None), 'MIDPOINT' if bars else 'no bars'


def _month(con_id, symbol, last):
    return {'con_id': con_id, 'symbol': symbol, 'local_symbol':
            f'{symbol}{con_id}', 'last_trade_date': last,
            'exchange': 'NYMEX', 'trading_class': symbol}


class Pair:
    account_a = account_b = 'ib'
    roll_warn_days = None
    name = 'B|A'

    def __init__(self, a, b):
        self.symbol_a, self.symbol_b = a, b


def _book():
    """A and B, monthly; today (10 Mar) the pair holds the front months
    A3 / B3 (last trade 20 Mar). Rolls 10 days before last trade."""
    months = {'A': [_month(1, 'A', '20260120'), _month(2, 'A', '20260220'),
                    _month(3, 'A', '20260320'), _month(4, 'A', '20260420')],
              'B': [_month(11, 'B', '20260120'), _month(12, 'B', '20260220'),
                    _month(13, 'B', '20260320'),
                    _month(14, 'B', '20260420')]}
    bars = {}
    for con_id in (1, 2, 3, 4, 11, 12, 13, 14):
        bars[con_id] = [{'time': d * DAY, 'close': float(con_id * 100 + i)}
                        for i, d in enumerate(range(_d('2025-12-01'),
                                                    _d('2026-03-12')))]
    return Broker(months, bars)


NOW = (_d('2026-03-10') * DAY) + 15 * 3600


def test_each_day_is_the_pair_of_contracts_held_that_day():
    broker = _book()
    leg = Leg(broker)
    out = pairhistory.read({'ib': leg}, Pair('3', '13'), months=6,
                           roll_days=10, now=NOW)
    assert out['ok'], out
    held = [(s['a'], s['b']) for s in out['segments']]
    assert held == [('A2', 'B12'), ('A3', 'B13')]
    for day, a, b, seg in out['days']:
        s = out['segments'][seg]
        assert s['from'] <= day * DAY < s['to']
        con_a = int(s['a'][1:])
        con_b = int(s['b'][1:])
        # The close of exactly that contract on exactly that day.
        assert a == [x['close'] for x in broker.bars[con_a]
                     if x['time'] == day * DAY][0]
        assert b == [x['close'] for x in broker.bars[con_b]
                     if x['time'] == day * DAY][0]
    # A2 rolls on 10 Feb: that day is already A3 / B13.
    roll = _d('2026-02-10')
    assert [seg for day, _a, _b, seg in out['days'] if day == roll] == [1]
    # Today's session is not over: today is not a past day.
    assert max(day for day, *_ in out['days']) == _d('2026-03-09')
    days = [day for day, *_ in out['days']]
    assert days == sorted(set(days))


def test_a_day_only_one_leg_traded_is_left_out():
    broker = _book()
    gone = _d('2026-03-02')
    broker.bars[13] = [b for b in broker.bars[13] if b['time'] != gone * DAY]
    out = pairhistory.read({'ib': Leg(broker)}, Pair('3', '13'), months=6,
                           roll_days=10, now=NOW)
    days = {day for day, *_ in out['days']}
    assert gone not in days
    # CONTROL: the day before, both legs traded, and it counts.
    assert gone - 1 in days


def test_a_leg_read_x42_is_x42_in_the_history():
    broker = _book()
    out = pairhistory.read({'ib': Leg(broker)}, Pair('3', '13*42'),
                           months=6, roll_days=10, now=NOW)
    day, a, b, seg = out['days'][-1]
    raw = [x['close'] for x in broker.bars[13] if x['time'] == day * DAY][0]
    assert b == pytest.approx(42 * raw)


def test_history_requests_are_paced_and_expired_months_come_from_disk(
        tmp_path):
    from ibtrader.longtest import HistoryStore
    broker = _book()
    waits = []
    first = pairhistory.read({'ib': Leg(broker)}, Pair('3', '13'), months=6,
                             roll_days=10, now=NOW,
                             store=HistoryStore(str(tmp_path)), gap_sec=15,
                             sleep=waits.append)
    assert first['asked'] == 4 and waits == [15] * 4
    broker.asked.clear()
    waits.clear()
    again = pairhistory.read({'ib': Leg(broker)}, Pair('3', '13'), months=6,
                             roll_days=10, now=NOW,
                             store=HistoryStore(str(tmp_path)), gap_sec=15,
                             sleep=waits.append)
    # Only the months still trading are asked for again.
    assert sorted(broker.asked) == ['13', '3'] and waits == [15, 15]
    assert again['days'] == first['days']
    # CONTROL: no pause asked for, none taken.
    waits.clear()
    pairhistory.read({'ib': Leg(_book())}, Pair('3', '13'), months=6,
                     roll_days=10, now=NOW, gap_sec=0, sleep=waits.append)
    assert waits == []


def test_a_contract_IBKR_returns_nothing_for_is_said():
    broker = _book()
    broker.bars = {}
    out = pairhistory.read({'ib': Leg(broker)}, Pair('3', '13'), months=6,
                           roll_days=10, now=NOW)
    assert out['ok'] is False and 'no daily bars' in out['reason']
    assert 'no bars' in out['reason']


# -- IBKR's own daily bars of an expired month (fake gateway) ---------------

def test_the_feed_reads_daily_bars_of_an_expired_month():
    gw = FakeGateway()
    gw.add_future(5001, 'CL', 'CLF6', 'NYMEX', 1000, 0.01, '20251219',
                  expired=True)
    gw.add_future(5002, 'CL', 'CLF7', 'NYMEX', 1000, 0.01, '20261218')
    gw.bars[5001] = [{'date': (_d('2025-12-01') + d - 1) * DAY, 'open': 60.0,
                      'high': 60.0, 'low': 60.0, 'close': 60.0 + d,
                      'volume': 1} for d in range(1, 13)]
    feed = gateway_feed(gw)
    try:
        rows, why = feed.all_months('CL', 'NYMEX', 'CL')
        assert [r['local_symbol'] for r in rows] == ['CLF6', 'CLF7'], why
        start = _d('2025-12-01') * DAY
        bars, source = feed.history_between('5001', 1440, start,
                                            start + 31 * DAY)
        assert source == 'MIDPOINT' and len(bars) == 12
        assert bars[0]['time'] == start and bars[0]['close'] == 61.0
        assert gw.history_calls[-1][2] == '1 day'
    finally:
        feed.shutdown()


# -- the engine -------------------------------------------------------------

@pytest.fixture
def desk(tmp_path):
    path = tmp_path / 'config.json'
    path.write_text(json.dumps({'accounts': {'sim': {'exchange': 'SIM'}},
                                'pairs': {}, 'settings': {}}))
    app = create_app(str(tmp_path / 's.json'), str(tmp_path / 'c.jsonl'),
                     str(tmp_path / 'r.json'), str(path))
    feed = SimFeed()
    app.config.update(TESTING=True, FEED_FACTORY=lambda account: feed)
    client = app.test_client()
    code = {}
    for c in sorted(feed.contracts.values(), key=lambda c: c['con_id']):
        code.setdefault(c['code'], c['con_id'])
    body = client.post('/api/pairs/build', json={
        'a': code['CL'], 'b': code['HO'], 'lots_a': 1, 'lots_b': 1,
        'name': 'HO CL'}).get_json()
    assert body['ok'], body
    config = cfg.TraderConfig.from_file(str(path))
    sim = SimFeed(config.accounts['sim'])
    leg = LocalLeg(sim)
    assert leg.connect()
    coordinator = Coordinator(config, {'sim': leg},
                              status_path=str(tmp_path / 'st.json'),
                              sleep=lambda s: None)
    coordinator.start()
    coordinator.poll_once()
    pair = list(config.pairs.values())[0]
    return coordinator, pair, sim


def _wait(coordinator, key):
    end = time.time() + 30
    while time.time() < end:
        body = coordinator.pair_history(key)
        if not body.get('pending'):
            return body
        time.sleep(0.05)
    raise AssertionError('history never came in')


def test_the_engine_reads_in_the_background_then_answers(desk):
    coordinator, pair, _sim = desk
    first = coordinator.pair_history(pair.key)
    assert first == {'ok': False, 'pending': True,
                     'progress': first['progress']}
    body = _wait(coordinator, pair.key)
    assert body['ok'], body
    assert body['now_source'] == 'live mid'
    assert body['segments'] >= 12 and body['days'] > 200
    assert body['last_pair'] == (f"{pair.meta_a['local_symbol']} / "
                                 f"{pair.meta_b['local_symbol']}")
    assert len(body['months']) == 12 and body['years']
    assert body['sources'] == ['MIDPOINT']
    assert body['low'] <= body['p10'] <= body['median'] <= body['p90'] \
        <= body['high']


def test_today_s_beta_is_applied_without_reading_again(desk):
    coordinator, pair, sim = desk
    coordinator.config.settings['SPREAD_DAY_SYNC'] = True
    calls = []
    real = sim.history_between

    def counted(*args):
        calls.append(args[0])
        return real(*args)
    sim.history_between = counted
    one = coordinator.pair_history(pair.key)
    asked = len(calls)
    pair.hedge_ratio = 2.0
    two = coordinator.pair_history(pair.key)
    assert len(calls) == asked
    assert two['median'] != pytest.approx(one['median'])
    # CONTROL: Load (refresh) reads IBKR again.
    coordinator.pair_history(pair.key, refresh=True)
    assert len(calls) == 2 * asked


# -- IBKR's "no data" is an answer, not a pacing violation ------------------

def test_IBKR_no_data_162_does_not_hold_history_or_ask_again():
    """162 is IBKR's code for a pacing violation AND for "HMDS query
    returned no data". Read as pacing, every expired month with no
    MIDPOINT froze ALL history requests - the Algo's candles included -
    and asked the same empty question four times."""
    gw = FakeGateway()
    gw.add_future(5001, 'CL', 'CLF6', 'NYMEX', 1000, 0.01, '20251219',
                  expired=True)
    gw.bars[5001] = [{'date': (_d('2025-12-01') + d) * DAY, 'open': 60.0,
                      'high': 60.0, 'low': 60.0, 'close': 60.0,
                      'volume': 1} for d in range(10)]
    gw.no_midpoint.add(5001)
    feed = gateway_feed(gw)
    try:
        feed.all_months('CL', 'NYMEX', 'CL')
        start = _d('2025-12-01') * DAY
        began = time.time()
        bars, source = feed.history_between('5001', 1440, start,
                                            start + 20 * DAY)
        assert source == 'BID_ASK' and len(bars) == 10
        time.sleep(0.1)                      # the error event lands
        assert feed.pacer.violations == 0
        assert feed.pacer.wait() < 2.5       # bursts only - no 15 s hold
        assert time.time() - began < 5
        asked = [c[2:] for c in gw.history_calls if c[0] == 5001]
        assert asked.count(('1 day', 'MIDPOINT')) == 1
        assert 'returned no data' in feed.history_errors[5001]
        # CONTROL: a real pacing violation still holds everything.
        gw.pacing_next = 1
        feed.history_between('5001', 1440, start, start + 20 * DAY)
        assert feed.pacer.violations == 1
    finally:
        feed.shutdown()


def test_the_last_12_months_are_summed_up_on_their_own():
    # A year at 10, then a year at 30: 25 is HIGH against both years,
    # but LOW against the last 12 months.
    today = _d('2026-12-08')
    days = [(d, 0.0, 10.0, 0) for d in range(today - 700, today - 365)]
    days += [(d, 0.0, 30.0 + (d % 2), 0) for d in range(today - 364, today)]
    out = pairhistory.summary(days, 1.0, now=25.0, today=today)
    assert out['pct'] > 45 and out['recent']['pct'] == 0.0
    assert out['recent']['days'] == 364
    assert out['recent']['median'] == pytest.approx(30.5)
    assert out['recent']['low'] == 30.0 and out['recent']['high'] == 31.0
    assert out['recent']['first'] == pairhistory._iso(today - 364)
    # CONTROL: fewer than 20 days in the last year - not summed up.
    few = [(d, 0.0, 10.0, 0) for d in range(today - 700, today - 366)]
    few += [(d, 0.0, 30.0, 0) for d in range(today - 10, today)]
    assert pairhistory.summary(few, 1.0, now=25.0,
                               today=today)['recent'] is None


# -- kept on disk: a restart asks IBKR nothing ------------------------------

def _counting(sim):
    calls = []
    real = sim.history_between

    def counted(*args):
        calls.append(args[0])
        return real(*args)
    sim.history_between = counted
    return calls


def _restart(coordinator, sim):
    again = Coordinator(coordinator.config, coordinator.legs,
                        sleep=lambda s: None)
    return again


def test_a_restart_shows_the_kept_history_without_asking_IBKR(desk,
                                                              tmp_path):
    coordinator, pair, sim = desk
    settings = coordinator.config.settings
    settings.update(SPREAD_DAY_SYNC=True,
                    HISTORY_CACHE_DIR=str(tmp_path / 'cache'))
    calls = _counting(sim)
    first = coordinator.pair_history(pair.key)
    assert first['ok'] and calls
    kept = list((tmp_path / 'cache').glob('pair_*.json'))
    assert len(kept) == 1 and '|' not in kept[0].name   # a Windows name
    calls.clear()
    again = _restart(coordinator, sim)
    body = again.pair_history(pair.key)
    assert calls == []                              # nothing asked
    assert body['ok'] and body['days'] == first['days']
    assert body['median'] == pytest.approx(first['median'])
    assert body['read_at'] == first['read_at'] and body['updating'] is None
    # CONTROL: past 6 hours it is read again - and only the months still
    # trading are asked for; the expired ones come from disk.
    later = again.clock() + again.HISTORY_TTL_SEC + 60
    again.clock = lambda: later
    again.pair_history(pair.key)
    live = {str(c) for c in sim.contracts}
    assert calls and all(symbol in live for symbol in calls), calls


def test_a_pair_on_other_contracts_does_not_use_the_kept_history(
        desk, tmp_path):
    coordinator, pair, sim = desk
    coordinator.config.settings.update(
        SPREAD_DAY_SYNC=True, HISTORY_CACHE_DIR=str(tmp_path / 'cache'))
    coordinator.pair_history(pair.key)
    again = _restart(coordinator, sim)
    path = again._history_file(pair)
    body = json.loads(open(path, encoding='utf-8').read())
    body['contracts'] = ['1', '2']                  # a rolled pair
    open(path, 'w', encoding='utf-8').write(json.dumps(body))
    assert again._history_load(pair) is None
    # CONTROL: the file as written is used.
    coordinator._history_save(pair, coordinator._history[pair.key]['read'])
    assert again._history_load(pair)['ok']


def test_while_it_is_read_again_the_kept_history_stays_on_screen(
        desk, tmp_path):
    coordinator, pair, sim = desk
    coordinator.config.settings.update(
        SPREAD_DAY_SYNC=True, HISTORY_CACHE_DIR=str(tmp_path / 'cache'))
    first = coordinator.pair_history(pair.key)
    coordinator.config.settings['SPREAD_DAY_SYNC'] = False
    gate = __import__('threading').Event()
    real = sim.history_between

    def slow(*args):
        gate.wait(5)
        return real(*args)
    sim.history_between = slow
    try:
        body = coordinator.pair_history(pair.key, refresh=True)
        assert body['ok'] and body['updating']
        assert body['days'] == first['days']
    finally:
        gate.set()
    done = _wait(coordinator, pair.key)
    end = time.time() + 10
    while done.get('updating') and time.time() < end:
        time.sleep(0.05)
        done = coordinator.pair_history(pair.key)
    assert done['ok'] and done['updating'] is None
