"""Margin with SPREAD BENEFITS: the take-profit and stop are a % of the
margin entered, so a calendar margined as two outrights would get targets
several times too wide."""

import pytest

from ibtrader import margin as margin_module
from ibtrader.coordinator import Coordinator


def engine(config, pair, legs, margin):
    pair.margin = margin_module.clean(margin)
    config.settings['TP_TARGET_PCT_OF_MARGIN'] = 10.0
    co = Coordinator(config, legs, sleep=lambda s: None)
    co.start()
    co.poll_once()
    return co


def target_points(co, pair):
    exit_ = co.snapshot()['pairs'][pair.key]['exit']
    if exit_['tp_buy'] is None:
        return None
    return exit_['tp_buy'] - exit_['break_even_buy']


CALENDAR = {'a': {'initial': 6000}, 'b': {'initial': 6000},
            'basis': 'SPREAD_RATE', 'spread_rate': 600, 'ratio': [1, 1]}


def test_a_calendar_on_its_spread_rate_prices_tp_from_that_margin(
        config, pair, legs):
    pair.clip_lots_a = pair.clip_lots_b = 1.0
    co = engine(config, pair, legs, CALENDAR)
    detail = co.margin_detail(pair)
    assert detail['money'] == 600 and detail['basis_used'] == 'SPREAD_RATE'
    assert detail['benefit'] == 11400
    points = target_points(co, pair)
    # 10% of 600 = 60 of money, over k = 1 lot x 100 a point = 0.60.
    assert points == pytest.approx(0.60)


def test_CONTROL_the_same_pair_on_outright_prices_from_both_legs(
        config, pair, legs):
    pair.clip_lots_a = pair.clip_lots_b = 1.0
    co = engine(config, pair, legs, dict(CALENDAR, basis='OUTRIGHT'))
    assert co.margin_detail(pair)['money'] == 12000
    # Twenty times wider - the reason the basis exists.
    assert target_points(co, pair) == pytest.approx(12.0)


def test_the_credit_is_taken_off_both_outright_margins(config, pair, legs):
    pair.clip_lots_a, pair.clip_lots_b = 2.0, 3.0
    co = engine(config, pair, legs, {'a': {'initial': 1000},
                                     'b': {'initial': 2000},
                                     'basis': 'CREDIT_PCT',
                                     'credit_pct': 75})
    detail = co.margin_detail(pair)
    assert detail['outright'] == 8000
    assert detail['money'] == pytest.approx(2000)
    assert detail['benefit_pct'] == pytest.approx(75)


def test_a_pair_with_no_margin_gets_no_levels_and_says_so(config, pair,
                                                          legs):
    co = engine(config, pair, legs, None)
    assert target_points(co, pair) is None
    detail = co.margin_detail(pair)
    assert detail['money'] is None and 'no margin entered' in detail['note']


def test_a_spread_rate_for_another_ratio_falls_back_to_outright_and_why(
        config, pair, legs):
    pair.clip_lots_a, pair.clip_lots_b = 2.0, 3.0
    co = engine(config, pair, legs, CALENDAR)
    detail = co.margin_detail(pair)
    assert detail['basis_used'] == 'OUTRIGHT'
    assert 'quoted for 1:1' in detail['note']
    assert detail['money'] == 2 * 6000 + 3 * 6000


def test_an_old_margin_says_when_it_was_last_checked(config, pair, legs):
    import datetime
    old = (datetime.date.today() - datetime.timedelta(days=45)).isoformat()
    co = engine(config, pair, legs, dict(CALENDAR, checked=old,
                                         source='Orient', confirmed=True))
    detail = co.margin_detail(pair)
    assert detail['age_days'] == 45 and detail['stale'] is True
    assert detail['check_with_orient'] is False
    # CONTROL: a default nobody confirmed says "check with Orient".
    co = engine(config, pair, legs, CALENDAR)
    assert co.margin_detail(pair)['check_with_orient'] is True


@pytest.mark.parametrize('method', ['CREDIT_PCT', 'SPREAD_RATE'])
def test_both_legs_entered_but_the_methods_figure_blank_prices_outright(
        config, pair, legs, method):
    """On the trading PC: both legs' margins entered, Credit % chosen (the
    catalogue's default for RB / BZ) and the % left blank - and no TP, no
    SL, with the trade on. Priced as Outright, the larger margin, until
    the figure is entered, and said so. The control: a pair with NO
    margin still gets no levels (the test above)."""
    pair.clip_lots_a = pair.clip_lots_b = 1.0
    co = engine(config, pair, legs, {'a': {'initial': 6000},
                                     'b': {'initial': 6000},
                                     'basis': method})
    detail = co.margin_detail(pair)
    assert detail['money'] == 12000 and detail['basis_used'] == 'OUTRIGHT'
    assert 'priced as Outright' in detail['note']
    assert target_points(co, pair) == pytest.approx(12.0)
