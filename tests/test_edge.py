"""The edge report: a signal is told apart from luck, in numbers.

Each judgement has a CONTROL. The core one: the SAME fade rule is run on
a spread that mean-reverts (it must beat random entries) and on a random
walk (it must not).
"""

import math
import random

import pytest

from ibtrader import edge

TF = 900.0                       # 15-minute candles
K, QTY, WIDTH, COMMISSION = 1000.0, 1.0, 0.01, 10.0


def ou(n, theta, sigma, seed):
    """A spread that reverts to 0 at speed `theta` per candle."""
    rng = random.Random(seed)
    x, out = 0.0, []
    for _ in range(n):
        x += -theta * x + rng.gauss(0.0, sigma)
        out.append(x)
    return out


def walk(n, sigma, seed):
    rng = random.Random(seed)
    x, out = 0.0, []
    for _ in range(n):
        x += rng.gauss(0.0, sigma)
        out.append(x)
    return out


def fade(closes, length=40, entry=2.0):
    """A z-score fade priced as the replay prices it: in at the
    executable side, out at the opposite, less the commission."""
    trades, pos = [], None
    for i in range(length, len(closes)):
        window = closes[i - length:i]
        m = sum(window) / length
        s = math.sqrt(sum((x - m) ** 2 for x in window) / length)
        if not s:
            continue
        z = (closes[i] - m) / s
        at = i * TF
        if pos is None and abs(z) > entry:
            side = 'SELL' if z > 0 else 'BUY'
            pos = (side, closes[i], at)
        elif pos is not None and ((pos[0] == 'SELL' and z <= 0) or
                                  (pos[0] == 'BUY' and z >= 0)):
            sign = 1.0 if pos[0] == 'BUY' else -1.0
            pnl = sign * (closes[i] - pos[1]) * K * QTY \
                - WIDTH * K * QTY - COMMISSION
            trades.append({'side': pos[0], 'opened_at': pos[2],
                           'closed_at': at, 'entry': pos[1],
                           'exit': closes[i], 'pnl': pnl})
            pos = None
    return trades


def answer_for(closes, trades):
    return {'trades': trades, 'candles': [(i * TF, c)
                                          for i, c in enumerate(closes)],
            'width': WIDTH, 'k': K, 'qty': QTY,
            'window': {'from': 0.0, 'to': len(closes) * TF}}


def test_a_fade_on_a_reverting_spread_beats_random_entries():
    closes = ou(2000, 0.08, 0.05, seed=1)
    out = edge.report(answer_for(closes, fade(closes)), 15, 40, COMMISSION,
                      sims=400)
    assert out['stats']['closed'] >= edge.MIN_TRADES
    assert out['random']['p_value'] <= edge.P_LIMIT, out['random']
    assert out['verdict'] == 'EDGE SHOWN (IN SAMPLE)', out['why']
    assert 'evidence, not proof' in out['why']
    assert out['reversion']['half_life_hours'] < 5


def test_CONTROL_the_same_fade_on_a_random_walk_shows_no_edge():
    closes = walk(2000, 0.05, seed=1)
    out = edge.report(answer_for(closes, fade(closes)), 15, 40, COMMISSION,
                      sims=400)
    assert out['verdict'] in ('LOSES AFTER COSTS', 'NO EVIDENCE OF EDGE',
                              'UNSTABLE'), out
    assert out['verdict'] != 'EDGE SHOWN (IN SAMPLE)'


def test_too_few_trades_are_not_judged_and_a_control_with_enough_is():
    closes = ou(2000, 0.08, 0.05, seed=1)
    trades = fade(closes)
    few = edge.report(answer_for(closes, trades[:5]), 15, 40, COMMISSION,
                      sims=100)
    assert few['verdict'] == 'NOT ENOUGH TRADES'
    assert '5 closed trades' in few['why']
    enough = edge.report(answer_for(closes, trades), 15, 40, COMMISSION,
                         sims=100)
    assert enough['verdict'] != 'NOT ENOUGH TRADES'


def test_a_loss_after_costs_is_said_before_anything_else():
    trades = [{'side': 'BUY', 'opened_at': i * TF, 'closed_at': i * TF + TF,
               'pnl': -5.0} for i in range(30)]
    stats = edge.trade_stats(trades)
    label, why = edge.verdict(stats, {'p_value': 0.01},
                              *edge.halves(trades, 0, 30 * TF))
    assert label == 'LOSES AFTER COSTS' and '30 trades' in why


def test_profitable_in_one_half_only_is_unstable_and_a_control_is_not():
    trades = [{'side': 'BUY', 'opened_at': i * TF, 'closed_at': i * TF + TF,
               'pnl': 50.0 if i < 20 else -10.0} for i in range(40)]
    stats = edge.trade_stats(trades)
    first, second = edge.halves(trades, 0, 40 * TF)
    assert first['net'] > 0 and second['net'] < 0
    assert edge.verdict(stats, {'p_value': 0.01}, first, second)[0] == \
        'UNSTABLE'
    steady = [dict(t, pnl=20.0) for t in trades]
    assert edge.verdict(edge.trade_stats(steady), {'p_value': 0.01},
                        *edge.halves(steady, 0, 40 * TF))[0] == \
        'EDGE SHOWN (IN SAMPLE)'


def test_random_entries_doing_as_well_is_no_evidence():
    trades = [{'side': 'BUY', 'opened_at': 0, 'closed_at': TF, 'pnl': 1.0}
              for _ in range(25)]
    label, why = edge.verdict(edge.trade_stats(trades), {'p_value': 0.4},
                              *edge.halves(trades, 0, TF))
    assert label == 'NO EVIDENCE OF EDGE' and '40%' in why


def test_unmeasured_is_not_zero():
    stats = edge.trade_stats([{'pnl': None}, {'side': 'BUY'}])
    assert stats['closed'] == 0 and stats['net'] is None
    assert stats['profit_factor'] is None and stats['t_stat'] is None
    assert edge.random_entries([1, 2, 3], [], TF, WIDTH, K, QTY, 0)['why']
    no_k = edge.random_entries([1, 2, 3, 4], [
        {'side': 'BUY', 'opened_at': 0, 'closed_at': TF, 'pnl': 1.0}],
        TF, WIDTH, None, QTY, 0)
    assert 'k is not known' in no_k['why']
    # A trade that was not priced is not judged as a loss or a win.
    label, _ = edge.verdict(edge.trade_stats([]), None, {'net': None},
                            {'net': None})
    assert label == 'NOT ENOUGH TRADES'


def test_the_random_comparison_is_reproducible():
    closes = ou(800, 0.08, 0.05, seed=3)
    trades = fade(closes)
    a = edge.random_entries(closes, trades, TF, WIDTH, K, QTY, COMMISSION,
                            sims=200)
    b = edge.random_entries(closes, trades, TF, WIDTH, K, QTY, COMMISSION,
                            sims=200)
    assert a == b


def test_the_worst_trade_giving_back_the_wins_is_warned_and_a_control():
    trades = [{'pnl': 10.0}] * 20 + [{'pnl': -150.0}]
    stats = edge.trade_stats(trades)
    assert stats['worst_share'] == pytest.approx(0.75)
    rev = {'half_life_hours': 1.0, 'band_memory_hours': 10.0,
           'avg_hold_hours': 1.0, 'df_t': -5.0}
    said = edge.warnings(stats, rev, None)
    assert any('gave back 75%' in w for w in said)
    calm = edge.warnings(edge.trade_stats([{'pnl': 10.0}] * 20 +
                                          [{'pnl': -15.0}]), rev, None)
    assert not any('gave back' in w for w in calm)


def test_a_band_much_shorter_than_the_half_life_is_warned_and_a_control():
    stats = edge.trade_stats([{'pnl': 1.0}])
    slow = {'half_life_hours': 40.0, 'band_memory_hours': 10.0,
            'avg_hold_hours': 2.0, 'df_t': -5.0}
    said = edge.warnings(stats, slow, None)
    assert any('measuring noise' in w for w in said)
    assert any('held 2.0 h' in w for w in said)
    fast = dict(slow, half_life_hours=5.0)
    assert not any('noise' in w for w in edge.warnings(stats, fast, None))
    trending = dict(slow, half_life_hours=None)
    assert any('trended' in w for w in edge.warnings(stats, trending, None))


def _daily(closes):
    return [{'time': 86400 * i, 'close': c} for i, c in enumerate(closes)]


def test_the_long_view_sees_beta_move_between_halves_and_a_control():
    rng = random.Random(5)
    a = [60.0 + x for x in walk(300, 1.0, seed=9)]
    noise = [rng.gauss(0, 0.3) for _ in a]
    steady = [2.0 * x + n for x, n in zip(a, noise)]
    moved = [(1.0 if i < 150 else 2.0) * x + n
             for i, (x, n) in enumerate(zip(a, noise))]
    calm = edge.long_view(_daily(a), _daily(steady))
    assert calm['beta_drift'] < 0.05
    assert edge.level(calm['whole']['coint_t'], edge.EG_CRITICAL) == 0.01
    shifted = edge.long_view(_daily(a), _daily(moved))
    assert shifted['beta_drift'] > edge.BETA_DRIFT_WARN
    stats = edge.trade_stats([{'pnl': 1.0}])
    rev = {'half_life_hours': 1.0, 'band_memory_hours': 10.0,
           'avg_hold_hours': 1.0, 'df_t': -5.0}
    assert any('beta moved' in w for w in edge.warnings(stats, rev, shifted))
    assert not any('beta moved' in w
                   for w in edge.warnings(stats, rev, calm))


def test_too_little_daily_history_says_so():
    out = edge.long_view(_daily([1.0] * 10), _daily([2.0] * 10))
    assert out['beta_drift'] is None and '10' in out['why']


def test_the_edge_module_reaches_no_broker():
    import ast
    import pathlib
    source = pathlib.Path(edge.__file__).read_text(encoding='utf-8')
    imported = {getattr(n, 'module', None) if isinstance(n, ast.ImportFrom)
                else n.names[0].name
                for n in ast.walk(ast.parse(source))
                if isinstance(n, (ast.Import, ast.ImportFrom))}
    assert imported <= {'datetime', 'math', 'random', None}  # and `from . import pairstats`
    assert 'pairstats' in source


def test_dickey_fuller_tells_a_reverting_spread_from_a_walk():
    reverting = [edge.level(edge.df_t(ou(1000, 0.1, 0.05, seed=s)),
                            edge.DF_CRITICAL) for s in range(40)]
    assert all(p == 0.01 for p in reverting)
    # CONTROL: random walks are shown to "revert" at 5% only about one
    # time in twenty - the size of the test, and no more.
    walks = [edge.level(edge.df_t(walk(1000, 0.05, seed=s)),
                        edge.DF_CRITICAL) for s in range(200)]
    false_alarms = sum(1 for p in walks if p is not None and p <= 0.05)
    assert false_alarms <= 20, false_alarms
    assert edge.df_t([1.0] * 30) is None and edge.df_t([1, 2]) is None
    assert edge.say_level(None, edge.DF_CRITICAL) == '\u2014'


# -- the tool, end to end on the simulator ----------------------------------

def _tool():
    import importlib.util
    import os
    import sys
    tools = os.path.join(os.path.dirname(__file__), '..', 'tools')
    sys.path.insert(0, tools)
    spec = importlib.util.spec_from_file_location(
        'edge_report', os.path.join(tools, 'edge_report.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_report_runs_on_the_simulator_and_writes_every_pair(tmp_path):
    import json
    import time as clock
    from ibtrader import config as cfg
    from ibtrader.coordinator import Coordinator
    from ibtrader.legs import LocalLeg
    from ibtrader.simfeed import SimFeed
    from ibtrader.webapp import create_app
    path = tmp_path / 'config.json'
    path.write_text(json.dumps({'accounts': {'sim': {'exchange': 'SIM'}},
                                'pairs': {}, 'settings': {
                                    'COMMISSION_PER_LOT_A': 2.5,
                                    'COMMISSION_PER_LOT_B': 2.5}}))
    app = create_app(str(tmp_path / 's.json'), str(tmp_path / 'c.jsonl'),
                     str(tmp_path / 'r.json'), str(path))
    feed = SimFeed()
    app.config.update(TESTING=True, FEED_FACTORY=lambda account: feed)
    client = app.test_client()
    code = {c['code']: c['con_id'] for c in feed.contracts.values()}
    body = client.post('/api/pairs/build', json={
        'a': code['SI'], 'b': code['GC'], 'lots_a': 2, 'lots_b': 5,
        'name': 'Gold / Silver'}).get_json()
    assert body['ok'], body
    config = cfg.TraderConfig.from_file(str(path))
    leg = LocalLeg(SimFeed(config.accounts['sim']))
    assert leg.connect()
    coordinator = Coordinator(config, {'sim': leg},
                              status_path=str(tmp_path / 'st.json'),
                              sleep=lambda s: None)
    coordinator.start()
    tool = _tool()
    pair = list(config.pairs.values())[0]
    result = tool.measure(coordinator, pair, days=3, sims=50)
    assert 'error' not in result, result
    assert result['verdict'] in tool.COLOURS
    assert result['window']['candles'] > 0
    results = [('Gold / Silver', result),
               ('Broken', {'error': 'no live price for the pair'})]
    page = tool.render_html(results, clock.time())
    assert 'Gold / Silver' in page and 'COULD NOT RUN' in page
    assert 'IN SAMPLE' in page and 'evidence, not proof' in page
    assert 'None' not in page.replace('NONE', '')   # unmeasured is a dash
    tool.write_csv(str(tmp_path / 'e.csv'), results)
    text = (tmp_path / 'e.csv').read_text(encoding='utf-8')
    assert text.count('\n') == 3 and 'COULD NOT RUN' in text


def test_the_double_click_runs_the_edge_report_and_sends_nothing():
    import os
    root = os.path.join(os.path.dirname(__file__), '..')
    with open(os.path.join(root, 'EDGE-REPORT.bat'), 'rb') as f:
        raw = f.read()
    assert b'\r\n' in raw and all(b < 128 for b in raw)
    text = raw.decode('ascii')
    assert 'tools\\edge_report.py' in text
    assert 'Nothing is ever sent' in text


def test_the_capital_log_books_equity_and_the_drawdown_from_its_peak():
    day = 86400.0
    pnl = [10000.0, -4000.0, -6000.0, 8000.0, 5000.0]
    trades = [{'side': 'BUY', 'opened_at': i * day, 'closed_at': i * day
               + 3600, 'pnl': p} for i, p in enumerate(pnl)]
    trades.append({'side': 'BUY', 'opened_at': 9 * day, 'closed_at': None,
                   'pnl': None})                  # open: not booked
    log = edge.capital_log(trades, 1_000_000)
    rows, s = log['rows'], log['summary']
    assert [r['equity'] for r in rows] == [1_010_000, 1_006_000, 1_000_000,
                                           1_008_000, 1_013_000]
    # The worst fall is from the 1,010,000 peak to 1,000,000.
    assert s['max_drawdown'] == -10_000
    assert s['max_drawdown_pct'] == pytest.approx(-10_000 / 1_010_000)
    assert rows[2]['drawdown'] == -10_000 and rows[4]['drawdown'] == 0
    assert s['net'] == 13_000 and s['return_pct'] == pytest.approx(0.013)
    assert rows[0]['return_pct'] == pytest.approx(0.01)
    assert s['trades'] == 5
    # Under water from the peak (day 0) until the new high (day 4).
    assert s['longest_drawdown_days'] == pytest.approx(4.0)
    # CONTROL: only winners - no drawdown at all.
    calm = edge.capital_log([dict(t, pnl=abs(t['pnl'])) for t in trades
                             if t['pnl'] is not None], 1_000_000)
    assert calm['summary']['max_drawdown'] == 0
    assert calm['summary']['longest_drawdown_days'] == 0


def test_an_empty_log_is_unmeasured_not_zero():
    s = edge.capital_log([], 1_000_000)['summary']
    assert s['net'] is None and s['max_drawdown'] is None
    assert s['return_pct'] is None
