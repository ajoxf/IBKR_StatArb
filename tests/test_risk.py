"""The book's risk: volatility sizing, the book, sector and pair limits,
the margin and the drawdown - each limit with a CONTROL that turns it
off (or reduces the risk) and lets the same entry through."""

import math
import random

import pytest

from ibtrader import risk

DAY = 86400


def bars(closes, start=20000):
    return [{'time': (start + i) * DAY, 'close': c}
            for i, c in enumerate(closes)]


def walk(n, sd, seed, start=100.0):
    rng = random.Random(seed)
    x, out = start, []
    for _ in range(n):
        x += rng.gauss(0, sd)
        out.append(x)
    return out


def test_the_daily_spread_is_b_minus_beta_a_on_common_days_only():
    a = bars([10, 11, 12])
    b = bars([30, 32, 33])[1:]                     # B misses day 0
    assert risk.daily_spread(a, b, 2.0) == [(20001, 32 - 22),
                                            (20002, 33 - 24)]


def test_sigma_is_the_larger_of_recent_and_window_and_short_is_unmeasured():
    calm_then_wild = [100.0]
    rng = random.Random(1)
    for i in range(60):
        calm_then_wild.append(calm_then_wild[-1] + rng.gauss(
            0, 0.1 if i < 40 else 1.0))
    vol = risk.pair_vol(bars([0.0] * 61), bars(calm_then_wild), 1.0)
    assert vol['sigma'] == max(vol['sigma_ewma'], vol['sigma_window'])
    assert vol['sigma_ewma'] > vol['sigma_window']   # recent is wilder
    few = risk.pair_vol(bars([0.0] * 5), bars([1, 2, 3, 4, 5]), 1.0)
    assert few['sigma'] is None and '10 are needed' in few['note']


def test_vol_sizing_spends_the_budget_in_whole_spreads():
    # 1,000,000 x 0.2% = 2,000 a day; one spread moves 0.5 x 1000 = 500.
    assert risk.vol_qty(1_000_000, 0.2, 0.5, 1000) == (4.0, None)
    # Halved in a drawdown.
    assert risk.vol_qty(1_000_000, 0.2, 0.5, 1000, 0.5) == (2.0, None)
    # Rounded DOWN: 2,000 / 600 = 3.33 -> 3.
    assert risk.vol_qty(1_000_000, 0.2, 0.6, 1000)[0] == 3.0
    qty, why = risk.vol_qty(100_000, 0.2, 0.5, 1000)
    assert qty is None and 'more than the budget' in why
    assert risk.vol_qty(0, 0.2, 0.5, 1000)[0] is None
    assert 'not measured' in risk.vol_qty(1e6, 0.2, None, 1000)[1]
    assert 'drawdown' in risk.vol_qty(1e6, 0.2, 0.5, 1000, 0.0)[1]


def _pairs(rho_seed=3):
    """Three pairs: two energy spreads that move together, one grain."""
    rng = random.Random(rho_seed)
    common = [rng.gauss(0, 1) for _ in range(60)]
    own = [[rng.gauss(0, 1) for _ in range(60)] for _ in range(3)]
    days = list(range(30000, 30060))
    moves = {
        'ho': {d: 0.02 * (0.9 * c + 0.1 * o) for d, c, o in
               zip(days, common, own[0])},
        'rb': {d: 0.02 * (0.9 * c + 0.1 * o) for d, c, o in
               zip(days, common, own[1])},
        'zc': {d: 0.05 * o for d, o in zip(days, own[2])},
    }
    def p(name, sector, k, qty, key):
        sd = risk._sd(list(moves[key].values()))
        return {'name': name, 'sector': sector, 'sigma': sd, 'k': k,
                'net_qty': qty, 'changes': moves[key], 'days': 59,
                'margin_per_qty': 5000.0}
    return {'ho': p('HO CL', 'Energy', 42000, 0, 'ho'),
            'rb': p('RB CL', 'Energy', 42000, 0, 'rb'),
            'zc': p('Corn / Wheat', 'Grains', 5000, 0, 'zc')}


LIMITS = {'pair_pct': 0.5, 'sector_pct': 0.75, 'book_pct': 1.0,
          'margin_pct': 30.0}


def _state(pairs, capital=1_000_000, limits=LIMITS, dd=None, margin=0.0):
    return risk.book(pairs, capital, limits, dd or {'state': 'NORMAL'},
                     margin)


def test_correlated_spreads_add_up_and_uncorrelated_ones_diversify():
    pairs = _pairs()
    pairs['ho']['net_qty'] = 1
    pairs['rb']['net_qty'] = 1
    together = _state(pairs)
    x_ho, x_rb = together['_x']['ho'], together['_x']['rb']
    rho = together['_corr']('ho', 'rb')
    assert rho > 0.9
    assert together['book']['money'] == pytest.approx(
        math.sqrt(x_ho ** 2 + x_rb ** 2 + 2 * rho * x_ho * x_rb))
    # CONTROL: long one and SHORT the other - they offset.
    pairs['rb']['net_qty'] = -1
    hedged = _state(pairs)
    assert hedged['book']['money'] < 0.5 * together['book']['money']
    assert hedged['undiversified'] == pytest.approx(
        together['undiversified'])


def test_an_entry_over_the_sector_limit_is_withheld_and_controls():
    pairs = _pairs()
    ho_one = pairs['ho']['k'] * pairs['ho']['sigma']
    # HO already uses 0.4% of capital - inside its own 0.5%.
    pairs['ho']['net_qty'] = math.floor(0.004 * 1_000_000 / ho_one)
    state = _state(pairs)
    sigma_money = pairs['rb']['k'] * pairs['rb']['sigma']
    # A qty that keeps the pair inside its own limit but takes the
    # correlated Energy sector over 0.75%.
    room = 0.0049 * 1_000_000 / sigma_money
    qty = max(1, math.floor(room))
    why = risk.entry_check(state, pairs, 'rb', 'BUY', qty, 5000.0,
                           1_000_000, LIMITS)
    assert why and 'Energy sector' in why and '0.75% limit' in why, why
    # CONTROL 1: the sector limit off - the same entry goes.
    off = dict(LIMITS, sector_pct=0, book_pct=0)
    assert risk.entry_check(state, pairs, 'rb', 'BUY', qty, 5000.0,
                            1_000_000, off) is None
    # CONTROL 2: the OPPOSITE side reduces the sector risk - never withheld.
    assert risk.entry_check(state, pairs, 'rb', 'SELL', 1, 5000.0,
                            1_000_000, LIMITS) is None


def test_a_pair_over_its_own_limit_is_withheld_and_a_smaller_one_is_not():
    pairs = _pairs()
    state = _state(pairs)
    one = pairs['zc']['k'] * pairs['zc']['sigma']
    big = math.ceil(0.006 * 1_000_000 / one)
    why = risk.entry_check(state, pairs, 'zc', 'BUY', big, 5000.0,
                           1_000_000, LIMITS)
    assert why and "this pair's risk" in why and '0.5% limit' in why
    small = max(1, math.floor(0.004 * 1_000_000 / one))
    assert risk.entry_check(state, pairs, 'zc', 'BUY', small, 5000.0,
                            1_000_000, LIMITS) is None


def test_the_margin_limit_and_margin_never_read_as_zero():
    pairs = _pairs()
    state = _state(pairs, margin=295_000.0)
    why = risk.entry_check(state, pairs, 'zc', 'BUY', 1, 6000.0,
                           1_000_000, LIMITS)
    assert why and 'margin would be 301,000' in why
    assert 'not entered' in risk.entry_check(
        state, pairs, 'zc', 'BUY', 1, None, 1_000_000, LIMITS)
    unknown = _state(pairs, margin=None)
    assert 'not measured' in risk.entry_check(
        unknown, pairs, 'zc', 'BUY', 1, 6000.0, 1_000_000, LIMITS)
    # CONTROL: the margin limit off.
    assert risk.entry_check(state, pairs, 'zc', 'BUY', 1, 6000.0,
                            1_000_000, dict(LIMITS, margin_pct=0)) is None


def test_an_unmeasured_pair_withholds_entries_rather_than_count_as_zero():
    pairs = _pairs()
    pairs['ho']['sigma'] = None
    pairs['ho']['note'] = '3 days of both legs\' daily closes'
    pairs['ho']['net_qty'] = 1
    state = _state(pairs)
    assert state['book']['money'] is None
    assert state['book']['state'] == 'UNMEASURED'
    why = risk.entry_check(state, pairs, 'zc', 'BUY', 1, 5000.0,
                           1_000_000, LIMITS)
    assert why and 'HO CL' in why
    # CONTROL: with no capital, no limit applies at all.
    assert risk.entry_check(state, pairs, 'zc', 'BUY', 1, 5000.0, 0,
                            LIMITS) is None


def test_the_drawdown_halves_the_size_then_stops_entries():
    closes = [(1, 30_000.0), (2, -50_000.0)]       # peak 1,030,000
    dd = risk.drawdown(1_000_000, closes, -40_000.0, 5.0, 10.0)
    assert dd['equity'] == 940_000 and dd['peak'] == 1_030_000
    assert dd['pct'] == pytest.approx(-90_000 / 1_030_000 * 100)
    assert dd['state'] == 'HALF SIZE' and dd['multiplier'] == 0.5
    stopped = risk.drawdown(1_000_000, closes, -120_000.0, 5.0, 10.0)
    assert stopped['state'] == 'ENTRIES STOPPED'
    pairs = _pairs()
    why = risk.entry_check(_state(pairs, dd=stopped), pairs, 'zc', 'BUY', 1,
                           5000.0, 1_000_000, LIMITS)
    assert 'stops new entries (exits carry on)' in why
    # CONTROL: the limits off - the same fall stops nothing.
    off = risk.drawdown(1_000_000, closes, -120_000.0, 0, 0)
    assert off['state'] == 'NORMAL' and off['multiplier'] == 1.0
    # Unmeasured is not zero.
    assert risk.drawdown(1_000_000, [(1, None)], 0.0, 5, 10)['state'] == \
        'UNMEASURED'
    assert risk.drawdown(1_000_000, [], None, 5, 10)['state'] == \
        'UNMEASURED'


def test_var_and_the_historical_test_use_todays_positions():
    pairs = _pairs()
    pairs['zc']['net_qty'] = -3
    state = _state(pairs)
    sigma = state['book']['money']
    assert state['var95'] == pytest.approx(1.6449 * sigma)
    st = state['stress']
    assert st['days'] == 60
    worst = min(-3 * 5000 * m for m in pairs['zc']['changes'].values()
                if m is not None)
    assert st['worst'] == pytest.approx(worst)
    assert st['var95'] > 0


def test_an_unmeasured_correlation_is_taken_as_one_and_said():
    pairs = _pairs()
    pairs['zc']['changes'] = dict(list(pairs['zc']['changes'].items())[:5])
    pairs['ho']['net_qty'] = 1
    pairs['zc']['net_qty'] = 1
    state = _state(pairs)
    assert any('Corn / Wheat' in g for g in state['guessed'])
    x = state['_x']
    assert state['book']['money'] == pytest.approx(abs(x['ho']) +
                                                   abs(x['zc']))


def test_the_risk_module_reaches_no_broker():
    import ast
    import pathlib
    source = pathlib.Path(risk.__file__).read_text(encoding='utf-8')
    imported = {n.names[0].name for n in ast.walk(ast.parse(source))
                if isinstance(n, ast.Import)}
    assert imported <= {'math'}
    assert not any(isinstance(n, ast.ImportFrom)
                   for n in ast.walk(ast.parse(source)))
