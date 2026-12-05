"""Entries pause when a pair's legs stop moving together - the
correlation of their daily moves over the recent days, against a floor
and against the pair's own normal. Each pause with a CONTROL that lets
the same entry through; exits are never held back by it."""

import random

import pytest

from ibtrader import algo, algodesk, backtest, risk
from ibtrader.coordinator import Coordinator

DAY = 86400


def daily(n=70, broken_last=0, seed=11):
    """Two legs' daily bars that move together, the last `broken_last`
    days moving independently."""
    rng = random.Random(seed)
    a, b = 4000.0, 4060.0
    bars_a, bars_b = [], []
    for i in range(n):
        common = rng.gauss(0, 20)
        if i >= n - broken_last:
            da, db = rng.gauss(0, 20), rng.gauss(0, 20)
        else:
            da, db = common, common + rng.gauss(0, 3)
        a, b = a + da, b + db
        bars_a.append({'time': (20000 + i) * DAY, 'close': a})
        bars_b.append({'time': (20000 + i) * DAY, 'close': b})
    return bars_a, bars_b


def test_the_filter_ships_on():
    assert algo.CORR_ON_DEFAULT is True


def test_holding_legs_hold_and_a_break_is_said_in_words():
    held = risk.leg_correlation(risk.leg_moves(*daily()), 15)
    assert held['long'] > 0.9 and held['recent'] > 0.9
    assert risk.corr_break(held, 0.4, 0.3) is None
    broke = risk.leg_correlation(risk.leg_moves(*daily(broken_last=15)), 15)
    why = risk.corr_break(broke, 0.4, 0.3)
    assert why and "the legs' correlation broke" in why
    assert f"{broke['recent']:.2f} over the last 15 days" in why
    # CONTROL: the floor at -1 and no drop limit - the same reading passes.
    assert risk.corr_break(broke, -1.0, 0) is None


def test_a_fall_from_the_pairs_own_normal_pauses_even_above_the_floor():
    reading = {'long': 0.95, 'recent': 0.55, 'recent_days': 15}
    why = risk.corr_break(reading, 0.4, 0.3)
    assert why and 'down 0.40, more than 0.3' in why
    # CONTROL: a pair whose normal is 0.75 - the same 0.55 is no break.
    assert risk.corr_break(dict(reading, long=0.75), 0.4, 0.3) is None


def test_too_few_days_is_unmeasured_and_pauses():
    few = risk.leg_correlation(risk.leg_moves(*daily(n=12)), 15)
    assert few['recent'] is None and 'are needed' in few['note']
    assert 'not measured' in risk.corr_break(few, 0.4, 0.3)
    assert 'not measured' in risk.corr_break(None, 0.4, 0.3)


def _judge(params, corr):
    p = algo.clean_params(params)
    stats = {'ready': True, 'sigma': 1.0, 'mean': 0.0}
    closes = [0.0, 1.0] * 50
    return algodesk.judge_filters(p, None, stats, closes, {}, None, corr)


OFF = {'edge_on': False, 'regime_on': False, 'trend_on': False,
       'prob_on': False, 'calm_on': False}


def test_the_algo_withholds_entries_on_both_sides_while_broken():
    broke = risk.leg_correlation(risk.leg_moves(*daily(broken_last=15)), 15)
    filters, check = _judge(dict(OFF, corr_on=True), broke)
    for side, z in (('SELL', 2.5), ('BUY', -2.5)):
        assert check(side, z).startswith('correlation break:')
    assert filters['corr']['state'] == 'BROKEN'
    # CONTROL: the filter off - the same entries go.
    filters, check = _judge(dict(OFF, corr_on=False), broke)
    assert check('SELL', 2.5) is None and check('BUY', -2.5) is None
    assert filters['corr']['state'] is None
    # CONTROL: legs that hold - the same entries go with it on.
    held = risk.leg_correlation(risk.leg_moves(*daily()), 15)
    filters, check = _judge(dict(OFF, corr_on=True), held)
    assert check('SELL', 2.5) is None
    assert filters['corr']['state'] == 'HOLDING'


def test_the_entry_check_is_entries_only():
    """The filters' check is read by `_entry_gate` alone: an exit is
    judged before it and never asks it."""
    import inspect
    source = inspect.getsource(algo.AlgoSignal)
    assert source.count("gates.get('entry_check')") == 1
    gate = inspect.getsource(algo.AlgoSignal._entry_gate)
    assert "gates.get('entry_check')" in gate


def test_the_engine_reads_the_legs_and_pauses_the_pair(config, pair, legs):
    pair.algo_params = {'corr_on': True}
    config.settings['SPREAD_DAY_SYNC'] = True
    bars_a, bars_b = daily(broken_last=15)
    legs['acct_a'].broker.bars['XAUUSD_'] = bars_a
    legs['acct_b'].broker.bars['GC1226'] = bars_b
    coordinator = Coordinator(config, legs, sleep=lambda s: None)
    corr = coordinator._algo_gates(pair, None)['corr']
    assert corr['reason'] and 'broke' in corr['reason']
    assert coordinator._corr_state[pair.key] is True
    row = [r for r in coordinator.risk_public()['blocks']
           if r['side'] == 'BOTH']
    assert row and row[0]['reason'].startswith('correlation break:')
    # CONTROL: the filter off - nothing is read for it, nothing paused.
    pair.algo_params = {'corr_on': False}
    assert coordinator._algo_gates(pair, None)['corr'] is None
    assert not [r for r in coordinator.risk_public()['blocks']
                if r['side'] == 'BOTH']


def test_a_pair_whose_legs_hold_is_not_paused(config, pair, legs):
    pair.algo_params = {'corr_on': True}
    config.settings['SPREAD_DAY_SYNC'] = True
    bars_a, bars_b = daily()
    legs['acct_a'].broker.bars['XAUUSD_'] = bars_a
    legs['acct_b'].broker.bars['GC1226'] = bars_b
    coordinator = Coordinator(config, legs, sleep=lambda s: None)
    corr = coordinator._algo_gates(pair, None)['corr']
    assert corr['reason'] is None and corr['recent'] > 0.9


def test_the_backtest_says_it_does_not_replay_the_pause():
    from test_backtest import COST, LEVELS, PLAIN, ranging
    on = backtest.run(ranging(), dict(PLAIN, corr_on=True), 0.01, COST,
                      LEVELS)
    off = backtest.run(ranging(), dict(PLAIN, corr_on=False), 0.01, COST,
                       LEVELS)
    assert backtest.CORR_CAVEAT in on['caveats']
    assert backtest.CORR_CAVEAT not in off['caveats']
    assert off['trades'] and len(on['trades']) == len(off['trades'])
