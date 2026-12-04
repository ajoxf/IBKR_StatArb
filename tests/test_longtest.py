"""The long backtest, end to end on the simulator: chained contract
months, one pair of contracts per segment, a trade on at a roll closed
there, expired months read once and then from disk."""

import importlib.util
import json
import os
import sys
import time

import pytest

from ibtrader import config as cfg
from ibtrader import edge, longtest
from ibtrader.coordinator import Coordinator
from ibtrader.legs import LocalLeg
from ibtrader.simfeed import SimFeed
from ibtrader.webapp import create_app


@pytest.fixture
def desk(tmp_path):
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
    return coordinator, pair, sim, tmp_path


def test_months_are_chained_one_pair_of_contracts_at_a_time(desk):
    coordinator, pair, _sim, tmp = desk
    said = []
    out = longtest.run(coordinator, pair, months=8,
                       store=longtest.HistoryStore(str(tmp / 'cache')),
                       progress=said.append)
    assert out['ok'], out
    segs = out['segments']
    assert len(segs) >= 6
    for seg in segs:
        # ONE month on each leg - and the same month, as front months.
        assert seg['a'][2:] == seg['b'][2:], seg['label']
        assert seg['from'] < seg['to']
    # Ends on today's pair.
    today = {pair.meta_a.get('local_symbol'), pair.meta_b.get('local_symbol')}
    assert {segs[-1]['a'], segs[-1]['b']} == today
    assert out['trades'], 'no trades at all on 8 months'
    for t in out['trades']:
        seg = [s for s in segs if s['label'] == t['segment']][0]
        assert seg['from'] <= t['opened_at'] < seg['to']
        # Every trade is closed - at an exit or at the roll - and priced.
        assert t['closed_at'] is not None and t['pnl'] is not None
        assert t['closed_at'] <= seg['to'] + 3600
    assert any('[1/' in line for line in said)


def test_a_trade_on_at_a_roll_is_closed_there_at_the_executable_side():
    trade = {'side': 'BUY', 'entry': 10.0, 'opened_at': 0}
    closed = longtest._close_at_roll(trade, 10.5, 0.02, 1000.0, 1.0, 5.0,
                                     900.0)
    assert closed['reason'] == 'ROLL' and closed['exit'] == 10.49
    assert closed['pnl'] == pytest.approx(0.49 * 1000 - 5.0)
    short = longtest._close_at_roll(dict(trade, side='SELL'), 10.5, 0.02,
                                    1000.0, 1.0, 5.0, 900.0)
    assert short['exit'] == 10.51
    assert short['pnl'] == pytest.approx(-0.51 * 1000 - 5.0)


def test_expired_months_are_read_once_then_from_disk(desk):
    coordinator, pair, sim, tmp = desk
    store = longtest.HistoryStore(str(tmp / 'cache'))
    calls = []
    real = sim.history_between

    def counted(symbol, *args):
        calls.append(symbol)
        return real(symbol, *args)
    sim.history_between = counted
    first = longtest.run(coordinator, pair, months=4, store=store)
    asked = len(calls)
    assert first['ok'] and asked
    calls.clear()
    again = longtest.run(coordinator, pair, months=4, store=store)
    # Only the months still trading are asked for again.
    live = {str(c) for c in sim.contracts}
    assert calls and all(symbol in live for symbol in calls), calls
    assert len(calls) < asked
    assert [t['pnl'] for t in again['trades']] == \
        [t['pnl'] for t in first['trades']]
    # CONTROL: without a store, everything is asked for again.
    calls.clear()
    longtest.run(coordinator, pair, months=4, store=None)
    assert len(calls) == asked


def test_the_edge_report_reads_the_long_run_segment_by_segment(desk):
    coordinator, pair, _sim, tmp = desk
    out = longtest.run(coordinator, pair, months=8)
    result = edge.report(out, 15, 20, None, sims=50)
    assert result['window']['candles'] == sum(len(s['closes'])
                                              for s in out['segments'])
    assert result['reversion']['segments'] == len(
        [s for s in out['segments'] if s['closes']])
    assert result['stats']['closed'] == len(out['trades'])
    assert result['random'].get('p_value') is not None


def test_the_tool_writes_the_long_report_with_its_months(desk):
    coordinator, pair, _sim, tmp = desk
    tools = os.path.join(os.path.dirname(__file__), '..', 'tools')
    sys.path.insert(0, tools)
    spec = importlib.util.spec_from_file_location(
        'edge_report', os.path.join(tools, 'edge_report.py'))
    tool = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tool)
    result = tool.measure(coordinator, pair, 30, 50, months=6,
                          store=longtest.HistoryStore(str(tmp / 'c')))
    assert 'error' not in result, result
    page = tool.render_html([('HO CL', result)], time.time(), months=6)
    assert 'Month by month' in page and 'up to 6 months' in page
    assert result['segments'][0]['label'] in page
    assert 'TODAY' in page                       # the bid-ask caveat
    tool.write_trades(str(tmp / 't.csv'), [('HO CL', result)])
    lines = (tmp / 't.csv').read_text(encoding='utf-8').splitlines()
    assert len(lines) == len(result['trades']) + 1
    # CONTROL: the 30-day report has no month table.
    short = tool.measure(coordinator, pair, 30, 50)
    assert 'Month by month' not in tool.render_html([('HO CL', short)],
                                                    time.time())


def test_the_long_backtest_double_click_asks_for_24_months():
    root = os.path.join(os.path.dirname(__file__), '..')
    with open(os.path.join(root, 'LONG-BACKTEST.bat'), 'rb') as f:
        raw = f.read()
    assert b'\r\n' in raw and all(b < 128 for b in raw)
    assert b'EDGE-REPORT.bat" --months 24' in raw


def test_the_report_books_every_pair_on_the_capital(desk):
    coordinator, pair, _sim, tmp = desk
    tools = os.path.join(os.path.dirname(__file__), '..', 'tools')
    sys.path.insert(0, tools)
    spec = importlib.util.spec_from_file_location(
        'edge_report', os.path.join(tools, 'edge_report.py'))
    tool = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tool)
    result = tool.measure(coordinator, pair, 30, 50, months=6)
    result['capital'] = 1_000_000
    results = [('HO CL', result)]
    page = tool.render_html(results, time.time(), months=6,
                            capital=1_000_000)
    assert 'The book on $1,000,000' in page and 'Every trade' in page
    assert 'Maximum drawdown' in page and 'Month by month' in page
    log = tool.write_trades(str(tmp / 't.csv'), results, 1_000_000)
    lines = (tmp / 't.csv').read_text(encoding='utf-8').splitlines()
    assert lines[0].startswith('#,pair,months held')
    assert len(lines) == log['summary']['trades'] + 1
    last = lines[-1].split(',')
    assert float(last[12]) == pytest.approx(log['summary']['end_equity'],
                                            abs=0.01)
    # CONTROL: without a capital the report has no book section.
    assert 'The book on' not in tool.render_html(results, time.time(), 6)
