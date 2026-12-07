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


# -- depth-confirmed stops ------------------------------------------------------


def _confirming(**extra):
    return algo.AlgoSignal(dict({'stop_confirm_on': True,
                                 'stop_confirm_sec': 5,
                                 'stop_depth_mult': 2}, **extra))


POS = {'position_id': 'P1', 'side': 'BUY', 'entry_spread': 22.07,
       'break_even': 22.08, 'tp': 22.28, 'sl': 21.08,
       'leg_a_volume': 1.0, 'leg_b_volume': 1.0}


def _book(a_ask, b_bid, closing=20.94):
    """A BUY spread closes by buying A (its ask) and selling B (its bid)."""
    return {'short_spread': closing, 'long_spread': closing + 0.05,
            'leg_a_ask_size': a_ask, 'leg_b_bid_size': b_bid,
            'leg_a_bid_size': 50, 'leg_b_ask_size': 50}


def _look(signal, now, md, pos=POS):
    body = {'mean': 22.0, 'sigma': 0.08, 'intents': []}
    return signal._judge_exit(now, md, dict(pos), body), body


def test_a_breach_backed_by_size_fires_at_once():
    row, body = _look(_confirming(), 0, _book(5, 8))
    assert row['exit'] == 'STOP_LOSS' and body['intents']


def test_a_thin_book_must_hold_then_fires_whatever_the_book():
    signal = _confirming()
    row, body = _look(signal, 0, _book(1, 30))
    assert row['exit'] is None and body['intents'] == []
    assert 'thin book' in row['stop_held']
    assert 'leg A 1 showing for our 1' in row['stop_held']
    row, _ = _look(signal, 3, _book(1, 30))
    assert row['exit'] is None                          # 3 of 5 s
    row, body = _look(signal, 5, _book(1, 30))
    assert row['exit'] == 'STOP_LOSS' and body['intents']


def test_a_flicker_that_comes_back_is_forgotten():
    signal = _confirming()
    assert _look(signal, 0, _book(1, 1))[0]['exit'] is None
    back = _book(1, 1, closing=21.50)                   # above the stop
    assert _look(signal, 2, back)[0]['exit'] is None
    # A new breach starts its own clock: 6 s after the first one is
    # only 1 s into this one.
    assert _look(signal, 5, _book(1, 1))[0]['exit'] is None
    assert _look(signal, 6, _book(1, 1))[0]['exit'] is None
    assert _look(signal, 10, _book(1, 1))[0]['exit'] == 'STOP_LOSS'


def test_no_published_size_is_time_only_and_said():
    signal = _confirming()
    row, _ = _look(signal, 0, _book(None, None))
    assert 'publishes no book size' in row['stop_held']
    assert _look(signal, 5, _book(None, None))[0]['exit'] == 'STOP_LOSS'


def test_the_CONTROL_off_a_thin_breach_fires_on_the_poll_that_sees_it():
    signal = _confirming(stop_confirm_on=False)
    row, body = _look(signal, 0, _book(1, 1))
    assert row['exit'] == 'STOP_LOSS' and body['intents']


def test_a_short_spread_reads_the_other_two_touches():
    signal = _confirming()
    short = dict(POS, side='SELL', break_even=22.0, sl=23.0, tp=21.8)
    md = {'short_spread': 23.05, 'long_spread': 23.10,
          'leg_a_bid_size': 1, 'leg_b_ask_size': 40,       # A thin
          'leg_a_ask_size': 99, 'leg_b_bid_size': 99}
    row, _ = _look(signal, 0, md, short)
    assert row['exit'] is None and 'leg A 1 showing' in row['stop_held']


def test_a_target_never_waits_for_depth():
    row, body = _look(_confirming(), 0, _book(1, 1, closing=22.30))
    assert row['exit'] == 'PROFIT_TARGET'


def test_depth_confirmation_ships_on_and_the_replay_does_not_use_it():
    assert algo.STOP_CONFIRM_DEFAULT is True
    on = backtest.run(ranging(), dict(PLAIN, stop_confirm_on=True), 0.01,
                      COST, LEVELS)
    off = backtest.run(ranging(), dict(PLAIN, stop_confirm_on=False), 0.01,
                       COST, LEVELS)
    assert [t.get('reason') for t in on['trades']] == \
        [t.get('reason') for t in off['trades']]


def test_the_touch_sizes_reach_the_market_data():
    from ibtrader.spread import compute_spread

    class P:
        key = 'k'
    md = compute_spread(P(), {'bid': 1, 'ask': 2, 'bid_size': 3,
                              'ask_size': 4},
                        {'bid': 5, 'ask': 6, 'bid_size': 7, 'ask_size': 8})
    assert (md['leg_a_bid_size'], md['leg_a_ask_size'],
            md['leg_b_bid_size'], md['leg_b_ask_size']) == (3, 4, 7, 8)
