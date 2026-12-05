"""The calm-market filter.

A pair that has re-rated on news - ETH against BTC on an upgrade, an ETF
flow, a liquidation - is not mean-reverting, and the Algo's band, fitted
to the last hours, keeps fading it. The calm filter holds back NEW
entries, on either side, while the two legs' price ratio has moved
`calm_pct` % or more over the last `calm_days` days. Measured off 1-hour
bars of both legs; unmeasured blocks, as every filter does.
"""

import math

from ibtrader import algo, backtest
from ibtrader.algodesk import CALM_BAR_MIN, calm_move, judge_filters
from ibtrader.coordinator import Coordinator

HOUR = 3600.0


def bars(prices, start=1_000_000 * HOUR):
    """Hourly bars, oldest first, as `broker.rates` gives them."""
    return [{'time': start + i * HOUR, 'close': p, 'spread': 0, 'point': 0.01}
            for i, p in enumerate(prices)]


def week(a_then, a_now, b_then, b_now, hours=7 * 24 + 4):
    """Two legs moving in a straight line from `then` to `now`."""
    def line(x0, x1):
        return [x0 + (x1 - x0) * i / (hours - 1) for i in range(hours)]
    return bars(line(a_then, a_now)), bars(line(b_then, b_now))


# -- the measurement ------------------------------------------------------------


def test_the_move_is_the_log_change_of_the_ratio_over_the_days():
    a, b = week(100.0, 100.0, 50.0, 49.0)          # B fell 2 %: A/B rose
    reading = calm_move(a, b, 7)
    hours = 7 * 24 + 4
    then_b = 50.0 + (49.0 - 50.0) * 3 / (hours - 1)  # the bar 7 days back
    want = 100 * math.log((100 / 49.0) / (100 / then_b))
    assert abs(reading['moved_pct'] - want) < 1e-9
    assert reading['now_at'] - reading['then_at'] == 7 * 86400


def test_up_and_down_are_the_same_size():
    up = calm_move(*week(100, 103, 50, 50), 7)['moved_pct']
    down = calm_move(*week(103, 100, 50, 50), 7)['moved_pct']
    assert up > 0 > down


def test_history_short_of_the_lookback_is_not_measured():
    a, b = week(100, 101, 50, 50, hours=5 * 24)
    assert calm_move(a, b, 7) is None
    assert calm_move([], [], 7) is None


def test_an_unmeasured_clock_is_not_guessed():
    a, b = week(100, 101, 50, 50)
    assert calm_move(a, b, 7, None, 0.0) is None


def test_each_leg_is_placed_by_its_own_clock():
    """Leg A's broker runs 2 h ahead: its bars line up with B's once
    moved back to UTC."""
    a, b = week(100, 100, 50, 49)
    shifted = [dict(x, time=x['time'] + 2 * HOUR) for x in a]
    assert abs(calm_move(shifted, b, 7, 2 * HOUR, 0.0)['moved_pct']
               - calm_move(a, b, 7)['moved_pct']) < 1e-9


# -- the filter -----------------------------------------------------------------


PARAMS = algo.clean_params({'calm_on': True, 'calm_pct': 2.0,
                            'calm_days': 7, 'trend_on': False,
                            'edge_on': False, 'regime_on': False,
                            'corr_on': False})
STATS = {'ready': True, 'mean': None, 'sigma': 0.1}


def test_off_by_default_so_nothing_changes_until_a_trader_turns_it_on():
    assert algo.DEFAULT_PARAMS['calm_on'] is False
    assert algo.DEFAULT_PARAMS['calm_pct'] == 2.0
    assert algo.DEFAULT_PARAMS['calm_days'] == 7.0


def test_a_moving_pair_holds_back_both_sides():
    filters, check = judge_filters(PARAMS, None, STATS, [], {},
                                   {'moved_pct': -2.4})
    assert filters['calm']['state'] == 'MOVING'
    assert 'calm filter' in check('SELL', 1.6)
    assert 'calm filter' in check('BUY', -1.6)
    assert '-2.4%' in check('SELL', 1.6)


def test_a_calm_pair_is_let_through():
    filters, check = judge_filters(PARAMS, None, STATS, [], {},
                                   {'moved_pct': 1.2})
    assert filters['calm']['state'] == 'CALM'
    assert check('SELL', 1.6) is None and check('BUY', -1.6) is None


def test_unmeasured_blocks_with_its_reason():
    filters, check = judge_filters(PARAMS, None, STATS, [], {},
                                   {'moved_pct': None, 'note': 'no leg'})
    assert filters['calm']['state'] is None
    assert filters['calm']['note'] == 'no leg'
    assert 'not measured' in check('SELL', 1.6)
    _f, check = judge_filters(PARAMS, None, STATS, [], {})
    assert 'not measured' in check('BUY', -1.6)


def test_off_it_holds_nothing_back_whatever_the_move():
    off = dict(PARAMS, calm_on=False)
    filters, check = judge_filters(off, None, STATS, [], {},
                                   {'moved_pct': 9.0})
    assert filters['calm']['on'] is False
    assert check('SELL', 1.6) is None


def test_the_settings_are_checked_and_kept_in_range():
    assert algo.check_params({'calm_pct': 0})
    assert algo.check_params({'calm_days': 0})
    assert algo.check_params({'calm_days': 45})
    assert algo.check_params({'calm_on': True, 'calm_pct': 2,
                              'calm_days': 7}) == []
    assert algo.clean_params({'calm_days': 90})['calm_days'] == \
        algo.CALM_DAYS_MAX
    assert algo.clean_params({'calm_pct': -1})['calm_pct'] == 2.0


def test_the_spread_replay_says_it_did_not_replay_the_calm_filter():
    rows = [(i * 900.0, 10.0 + 0.01 * ((i % 7) - 3)) for i in range(200)]
    on = backtest.run(rows, {'calm_on': True}, 0.02, {}, {})
    off = backtest.run(rows, {'calm_on': False}, 0.02, {}, {})
    assert backtest.CALM_CAVEAT in on['caveats']
    assert backtest.CALM_CAVEAT not in off['caveats']
    assert len(on['trades']) == len(off['trades'])


# -- the desk reads the legs, and not on every poll ------------------------------


class _Leg:
    def __init__(self, series):
        self.series = series
        self.calls = []

    def rates(self, symbol, timeframe_min, count):
        self.calls.append((symbol, timeframe_min, count))
        return self.series


class _Pair:
    key = 'P'
    account_a, account_b = 'A', 'B'
    symbol_a, symbol_b = 'BTC-USDT-SWAP', 'ETH-USDT-SWAP'

    def __init__(self, params):
        self.algo_params = params


def _desk(a, b, now):
    desk = Coordinator.__new__(Coordinator)
    desk.legs = {'A': _Leg(a), 'B': _Leg(b)}
    desk._calm = {}
    desk.clock = lambda: now[0]
    desk._offset_of = lambda account: 0.0
    return desk


def test_the_desk_reads_hourly_bars_and_keeps_the_reading_a_while():
    a, b = week(100, 100, 50, 48.5)
    now = [1000.0]
    desk = _desk(a, b, now)
    pair = _Pair({'calm_on': True, 'calm_pct': 2, 'calm_days': 7})
    first = desk._calm_gate(pair)
    assert first['moved_pct'] > 2.0 and first['note'] is None
    leg = desk.legs['A']
    assert leg.calls == [('BTC-USDT-SWAP', CALM_BAR_MIN, 7 * 24 + 8)]
    now[0] += 60
    assert desk._calm_gate(pair) is first           # cached
    assert len(leg.calls) == 1
    now[0] += Coordinator.CALM_REFRESH_SEC
    desk._calm_gate(pair)
    assert len(leg.calls) == 2                      # read again


def test_off_the_desk_fetches_nothing():
    desk = _desk([], [], [0.0])
    assert desk._calm_gate(_Pair({'calm_on': False})) is None
    assert desk.legs['A'].calls == []


def test_a_short_history_is_retried_sooner_and_explained():
    now = [0.0]
    desk = _desk(bars([100] * 10), bars([50] * 10), now)
    pair = _Pair({'calm_on': True})
    reading = desk._calm_gate(pair)
    assert reading['moved_pct'] is None and '7 days' in reading['note']
    now[0] += Coordinator.CALM_RETRY_SEC
    desk._calm_gate(pair)
    assert len(desk.legs['A'].calls) == 2
