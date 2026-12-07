"""Stops sized by the spread's DAILY volatility, and stops that are not
taken on a quote from a shut market.

The 6 December RB/CL trade was stopped 1.00 below break-even (10% of a
$10,000 margin) on a spread that moves about that much in a day, on a
Sunday, and was back near break-even the next session. VOL mode sizes
the stop in daily sigmas (frozen at entry); a stop breached while a leg
is outside its session is held, said, and fires at the reopen if the
breach is still there. Every guard has its control.
"""

import pytest

from ibtrader import algo, backtest
from ibtrader.database import Store
from ibtrader.models import SpreadPosition, SpreadSide

from test_backtest import COST, LEVELS, PLAIN, ranging
from test_tp_sl_size import engine, opened


def vol_mode(pair, **extra):
    pair.algo_params = dict({'stop_mode': 'VOL', 'target_mode': 'VOL',
                             'vol_stop_mult': 2.5, 'vol_target_mult': 1.0},
                            **extra)


def daily(coordinator, sigma, note=None):
    coordinator.risk_vol = lambda pair: {'sigma': sigma, 'note': note}


def test_the_settings():
    p = algo.clean_params({'stop_mode': 'vol', 'vol_stop_mult_buy': 3})
    assert p['stop_mode'] == 'VOL' and p['vol_stop_mult'] == 2.5
    assert algo.for_side(p, 'BUY')['vol_stop_mult'] == 3.0
    assert algo.clean_params({})['stop_mode'] == 'MARGIN'     # as before
    assert algo.check_params({'vol_stop_mult': 0})
    assert algo.check_params({'stop_mode': 'VOL', 'vol_stop_mult': 2,
                              'vol_target_mult': 1}) == []


def test_vol_levels_are_daily_sigmas_from_break_even(config, pair, legs):
    coordinator = engine(config, legs)
    vol_mode(pair)
    daily(coordinator, 0.40)
    position = opened(coordinator, pair, 1.0, side=SpreadSide.BUY)
    [row] = coordinator._algo_positions(pair, coordinator.market[pair.key])
    assert row['sl'] == pytest.approx(row['break_even'] - 1.00)
    assert row['tp'] == pytest.approx(row['break_even'] + 0.40)
    assert row['entry_sigma'] == pytest.approx(0.40)
    assert position.entry_sigma == pytest.approx(0.40)


def test_the_sigma_is_frozen_when_the_trade_opens(config, pair, legs):
    coordinator = engine(config, legs)
    vol_mode(pair)
    daily(coordinator, 0.40)
    opened(coordinator, pair, 1.0, side=SpreadSide.SELL)
    md = coordinator.market[pair.key]
    [before] = coordinator._algo_positions(pair, md)
    daily(coordinator, 1.60)                     # the market gets wilder
    [after] = coordinator._algo_positions(pair, md)
    assert (after['tp'], after['sl']) == (before['tp'], before['sl'])
    assert before['sl'] == pytest.approx(before['break_even'] + 1.00)


def test_the_CONTROL_margin_mode_is_what_it_was(config, pair, legs):
    coordinator = engine(config, legs)
    pair.algo_params = {'stop_loss_pct': 5.0}
    daily(coordinator, 0.40)
    position = opened(coordinator, pair, 1.0, side=SpreadSide.BUY)
    [row] = coordinator._algo_positions(pair, coordinator.market[pair.key])
    money = (row['sl'] - row['break_even']) * position.spread_units
    assert money == pytest.approx(-0.05 * 500.0)          # 5% of margin
    assert position.entry_sigma is None                   # not needed


def test_the_sigma_is_saved_with_the_position(config, pair, legs, tmp_path):
    store = Store(str(tmp_path / 'trader.db'))
    coordinator = engine(config, legs, store=store)
    vol_mode(pair)
    daily(coordinator, 0.40)
    opened(coordinator, pair, 1.0)
    coordinator._algo_positions(pair, coordinator.market[pair.key])
    [row] = store.open_positions()
    assert SpreadPosition.from_dict(row).entry_sigma == pytest.approx(0.40)


def test_no_entry_until_the_daily_sigma_is_measured(config, pair, legs):
    coordinator = engine(config, legs)
    vol_mode(pair)
    md = coordinator.market[pair.key]
    daily(coordinator, None, "4 days of both legs' daily closes")
    reason = coordinator._levels_check(pair, md)
    assert 'daily sigma is not measured' in reason and '4 days' in reason
    daily(coordinator, 0.40)                              # the control
    assert coordinator._levels_check(pair, md) is None


def test_the_backtest_prices_vol_levels_and_says_whose_sigma(config, pair,
                                                            legs):
    coordinator = engine(config, legs)
    vol_mode(pair)
    daily(coordinator, None)
    params = algo.clean_params(pair.algo_params)
    assert 'not measured' in coordinator.replay_terms(pair, params)['reason']
    daily(coordinator, 0.40)
    terms = coordinator.replay_terms(pair, params)
    side = terms['levels']['by_side']['BUY']
    assert side['stop_points'] == pytest.approx(1.00)
    assert side['target_points'] == pytest.approx(0.40)
    on = backtest.run(ranging(), dict(PLAIN, stop_mode='VOL'), 0.01, COST,
                      LEVELS)
    assert backtest.VOL_CAVEAT in on['caveats']
    off = backtest.run(ranging(), PLAIN, 0.01, COST, LEVELS)
    assert backtest.VOL_CAVEAT not in off['caveats']


# -- a stop is not taken on a shut market's quote ------------------------------


def _judge(md, closing, **pos):
    signal = algo.AlgoSignal({})
    body = {'mean': 22.0, 'sigma': 0.08, 'intents': []}
    position = dict({'position_id': 'P1', 'side': 'BUY',
                     'entry_spread': 22.0666, 'break_even': 22.0766,
                     'tp': 22.2766, 'sl': 21.0766}, **pos)
    md = dict(md, short_spread=closing, long_spread=closing + 0.05)
    return signal._judge_exit(1000.0, md, position, body), body


SHUT = {'session_closed': 'CLG7 is outside its trading hours'}


def test_a_stop_on_a_shut_market_is_held_and_said():
    row, body = _judge(SHUT, 20.9420)
    assert row['exit'] is None and body['intents'] == []
    assert 'while the market is shut' in row['stop_held']
    assert 'CLG7 is outside its trading hours' in row['stop_held']
    assert 'fires when both legs trade again' in row['stop_held']


def test_the_CONTROL_the_same_breach_in_session_stops():
    row, body = _judge({}, 20.9420)
    assert row['exit'] == 'STOP_LOSS'
    assert body['intents'][0]['reason'] == 'STOP_LOSS'
    assert 'stop_held' not in row


def test_at_the_reopen_a_breach_still_there_fires():
    signal = algo.AlgoSignal({})
    position = {'position_id': 'P1', 'side': 'BUY', 'entry_spread': 22.07,
                'break_even': 22.08, 'tp': 22.28, 'sl': 21.08}
    shut = dict(SHUT, short_spread=20.9, long_spread=20.95)
    body = {'mean': 22.0, 'sigma': 0.08, 'intents': []}
    assert signal._judge_exit(0, shut, position, body)['exit'] is None
    reopen = {'short_spread': 20.9, 'long_spread': 20.95}
    body = {'mean': 22.0, 'sigma': 0.08, 'intents': []}
    assert signal._judge_exit(60, reopen, position, body)['exit'] == \
        'STOP_LOSS'
    # ...and one that came back by the reopen does not.
    signal = algo.AlgoSignal({})
    body = {'mean': 22.0, 'sigma': 0.08, 'intents': []}
    back = {'short_spread': 21.86, 'long_spread': 21.89}
    assert signal._judge_exit(60, back, position, body)['exit'] is None


def test_a_target_on_a_shut_market_is_not_held():
    """Only STOPS wait for the session: a profit exit is never held."""
    row, body = _judge(SHUT, 22.30)
    assert row['exit'] == 'PROFIT_TARGET'
    assert body['intents'][0]['reason'] == 'PROFIT_TARGET'


def test_a_z_stop_on_a_shut_market_is_held_too():
    signal = algo.AlgoSignal({'stop_z_on': True, 'stop_z': 4.0,
                              'stop_loss_on': False})
    body = {'mean': 22.0, 'sigma': 0.08, 'intents': []}
    pos = {'position_id': 'P1', 'side': 'BUY', 'entry_spread': 22.07,
           'break_even': 22.08, 'tp': None, 'sl': None}
    md = dict(SHUT, short_spread=21.5, long_spread=21.55)    # z = -6.25
    row = signal._judge_exit(0, md, pos, body)
    assert row['exit'] is None and 'z-stop' in row['stop_held']
    body = {'mean': 22.0, 'sigma': 0.08, 'intents': []}
    md.pop('session_closed')                               # the control
    assert signal._judge_exit(0, md, pos, body)['exit'] == 'Z_STOP'


@pytest.mark.parametrize('when, held', [
    ((2026, 12, 6, 10, 0), True),     # Sunday, before the 17:00 CT open
    ((2026, 12, 1, 16, 30), True),    # the daily break
    ((2026, 12, 1, 10, 0), False),    # CONTROL: both legs trading
])
def test_the_engine_holds_a_stop_only_while_the_pair_is_shut(
        config, pair, legs, when, held):
    """A real poll at that hour: the market data the Algo judges a stop
    on says whether the pair is shut, from both legs' own hours."""
    from datetime import datetime
    from test_cme_hours import _engine
    co = _engine(config, pair, legs, datetime(*when))
    md = co.market[pair.key]
    signal = algo.AlgoSignal({})
    body = {'mean': 22.0, 'sigma': 0.08, 'intents': []}
    position = {'position_id': 'P1', 'side': 'BUY',
                'entry_spread': md['short_spread'] + 2.0,
                'break_even': md['short_spread'] + 2.0, 'tp': None,
                'sl': md['short_spread'] + 1.0}           # breached
    row = signal._judge_exit(0, md, position, body)
    if held:
        assert row['exit'] is None and row['stop_held']
    else:
        assert row['exit'] == 'STOP_LOSS' and 'stop_held' not in row
