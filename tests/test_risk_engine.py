"""The book's risk in the engine: an Algo sized by VOL, the per-side
risk gate on Algo ENTRIES, and the snapshot the Risk page reads. Every
gate with a CONTROL that lets the same entry through."""

import pytest

from ibtrader import algo
from ibtrader.coordinator import Coordinator
from ibtrader.models import SpreadPosition


def _coordinator(config, legs, pair, sigma=2.0, margin=10.0):
    coordinator = Coordinator(config, legs, sleep=lambda s: None)
    coordinator.margin_detail = lambda p, side=None: {'money': margin}
    coordinator.risk_vol = lambda p: {
        'sigma': sigma, 'sigma_ewma': sigma, 'sigma_window': sigma,
        'days': 60, 'changes': {}, 'note': None}
    pair.meta_b = dict(pair.meta_b or {}, contract_size=100)  # k = 10
    settings = config.settings
    settings.update(CAPITAL_MANAGED=1_000_000, RISK_PER_TRADE_PCT=0.2,
                    PAIR_RISK_LIMIT_PCT=0.5, SECTOR_RISK_LIMIT_PCT=0,
                    BOOK_RISK_LIMIT_PCT=0, MARGIN_LIMIT_PCT=0,
                    DD_HALF_PCT=5, DD_STOP_PCT=10)
    return coordinator


def test_vol_sizing_spends_the_risk_budget(config, pair, legs):
    # 1,000,000 x 0.2% = 2,000; one spread moves 2.0 x k 10 = 20 a day.
    pair.algo_params = {'algo_size_by': 'VOL', 'algo_qty': 1.0}
    coordinator = _coordinator(config, legs, pair)
    coordinator._algo_size_from_margin(pair)
    assert pair.algo_params['algo_qty'] == 100.0
    sized = coordinator._algo_sizing[pair.key]
    assert sized['by'] == 'VOL' and sized['note'] is None
    # A wilder spread is traded smaller.
    coordinator.risk_vol = lambda p: {'sigma': 8.0}
    coordinator._algo_size_from_margin(pair)
    assert pair.algo_params['algo_qty'] == 25.0


def test_vol_sizing_without_capital_or_vol_sizes_nothing_and_says_why(
        config, pair, legs, monkeypatch):
    pair.algo_params = {'algo_size_by': 'VOL', 'algo_qty': 7.0}
    coordinator = _coordinator(config, legs, pair, sigma=None)
    coordinator.risk_vol = lambda p: {'sigma': None,
                                      'note': '4 days of daily closes'}
    coordinator._algo_size_from_margin(pair)
    assert pair.algo_params['algo_qty'] == 7.0
    note = coordinator._algo_sizing[pair.key]['note']
    assert 'not measured' in note and '4 days' in note
    gates = coordinator._algo_gates(pair, {'x': 1})
    assert gates['size'].startswith('sized by VOL')
    config.settings['CAPITAL_MANAGED'] = 0
    coordinator.risk_vol = lambda p: {'sigma': 2.0}
    coordinator._algo_size_from_margin(pair)
    assert 'capital managed' in coordinator._algo_sizing[pair.key]['note']
    # CONTROL: sized by QTY, the trader's Qty stands and no gate says so.
    pair.algo_params = {'algo_qty': 7.0}
    coordinator._algo_size_from_margin(pair)
    assert pair.key not in coordinator._algo_sizing
    assert not (coordinator._algo_gates(pair, None)['size'] or '').startswith(
        'sized by VOL')


def test_the_drawdown_halves_a_vol_size(config, pair, legs):
    pair.algo_params = {'algo_size_by': 'VOL'}
    coordinator = _coordinator(config, legs, pair)
    coordinator._risk_drawdown = lambda capital: {'multiplier': 0.5,
                                                  'state': 'HALF SIZE'}
    coordinator._algo_size_from_margin(pair)
    assert pair.algo_params['algo_qty'] == 50.0


NORMAL = {'state': 'NORMAL', 'multiplier': 1.0}


def _hold(coordinator, pair, side, qty):
    position = SpreadPosition(pair.key, side, qty, None, None, 100.0,
                              'MARKET', 10.0)
    coordinator.book._positions[position.position_id] = position
    return position


def test_an_entry_over_the_pair_limit_is_withheld_on_that_side_only(
        config, pair, legs):
    # 0.5% of 1,000,000 = 5,000 a day; 20 a spread -> 250 spreads.
    pair.algo_params = {'algo_qty': 100.0}
    coordinator = _coordinator(config, legs, pair)
    coordinator._risk_drawdown = lambda capital: NORMAL
    _hold(coordinator, pair, 'BUY', 200.0)
    gate = coordinator._risk_gate(pair)
    assert gate['BUY'] and "this pair's risk" in gate['BUY']
    # CONTROL: the SELL side reduces the pair's risk - never withheld.
    assert gate['SELL'] is None
    # CONTROL: the limit off - the same BUY goes.
    config.settings['PAIR_RISK_LIMIT_PCT'] = 0
    assert coordinator._risk_gate(pair)['BUY'] is None
    # CONTROL: no capital - no limit at all.
    config.settings['PAIR_RISK_LIMIT_PCT'] = 0.5
    config.settings['CAPITAL_MANAGED'] = 0
    assert coordinator._risk_gate(pair) is None


def test_the_algo_entry_reads_the_risk_gate_per_side():
    signal = algo.AlgoSignal({})
    body = {'ready': True, 'z_sell': 2.5, 'z_buy': -2.5}
    gates = {'risk': {'BUY': 'over the limit', 'SELL': None}}
    assert signal._entry_gate(body, {'x': 1}, gates, 'BUY') == \
        'book risk: over the limit'
    # CONTROL: the other side is not held by it.
    assert signal._entry_gate(body, {'x': 1}, gates, 'SELL') is None
    # With no side yet, only a block on BOTH sides holds the ladder.
    assert signal._entry_gate(body, {'x': 1}, gates, None) is None
    both = {'risk': {'BUY': 'a', 'SELL': 'b'}}
    assert signal._entry_gate(body, {'x': 1}, both, None) == 'book risk: b'


def test_the_drawdown_stop_withholds_entries_never_exits(config, pair, legs):
    pair.algo_params = {'algo_qty': 1.0}
    coordinator = _coordinator(config, legs, pair)
    lost = _hold(coordinator, pair, 'BUY', 1.0)
    lost.closed_at, lost.realized_pnl = 1000.0, -150_000.0
    gate = coordinator._risk_gate(pair)
    assert 'stops new entries (exits carry on)' in gate['BUY']
    assert 'stops new entries' in gate['SELL']
    # CONTROL: the drawdown limits off - nothing withheld.
    config.settings.update(DD_HALF_PCT=0, DD_STOP_PCT=0)
    assert coordinator._risk_gate(pair) == {'SELL': None, 'BUY': None}


def test_the_snapshot_carries_the_book_risk(config, pair, legs):
    pair.algo_params = {'algo_qty': 100.0}
    coordinator = _coordinator(config, legs, pair)
    coordinator._risk_drawdown = lambda capital: NORMAL
    _hold(coordinator, pair, 'SELL', 100.0)
    risk = coordinator.risk_public()
    assert risk['capital'] == 1_000_000
    assert risk['book']['money'] == pytest.approx(2000.0)
    assert risk['book']['pct'] == pytest.approx(0.2)
    row = risk['pairs'][0]
    assert row['net_qty'] == -100.0 and row['state'] == 'OK'
    assert risk['var95'] == pytest.approx(1.6449 * 2000.0)
    assert risk['settings']['PAIR_RISK_LIMIT_PCT'] == 0.5
    assert '_corr' not in risk and '_x' not in risk
    import json
    json.dumps(risk)


def test_the_daily_move_is_read_from_both_legs_daily_bars(config, pair, legs):
    """The real read: both legs' daily closes, the spread B - beta x A,
    its daily change. And with no capital nothing is fetched at all."""
    import random
    rng = random.Random(5)
    a, b = 4000.0, 4060.0
    bars_a, bars_b = [], []
    for i in range(70):
        a += rng.gauss(0, 20)
        b = a + 60 + rng.gauss(0, 1.5)
        bars_a.append({'time': (20000 + i) * 86400, 'close': a})
        bars_b.append({'time': (20000 + i) * 86400, 'close': b})
    legs['acct_a'].broker.bars['XAUUSD_'] = bars_a
    legs['acct_b'].broker.bars['GC1226'] = bars_b
    coordinator = Coordinator(config, legs, sleep=lambda s: None)
    config.settings['SPREAD_DAY_SYNC'] = True
    # CONTROL first: no capital - no limit, and no daily bars asked for.
    config.settings['CAPITAL_MANAGED'] = 0
    coordinator.risk_state()
    assert not any(tf == 1440 for _s, tf, _n in
                   legs['acct_a'].broker.rates_asked)
    config.settings['CAPITAL_MANAGED'] = 1_000_000
    _state, pairs = coordinator.risk_state()
    row = pairs[pair.key]
    assert row['days'] >= 59 and 1.0 < row['sigma'] < 4.0
    assert (pair.symbol_a, 1440, 65) in legs['acct_a'].broker.rates_asked
