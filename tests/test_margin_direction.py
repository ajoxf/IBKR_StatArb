"""The margin a position's TP %, SL % and profit % are measured on.

W3 asked each terminal for its margin ON THE SIDE each leg was on. Here
nothing is asked of a broker: the trader ENTERS each leg's margin from
Orient, and a future's margin is the same long or short - so both
directions price the same, and the source the figure came from is kept
with the position, so an unconfirmed default is never shown as
Orient's own figure.
"""

import pytest

from ibtrader import telegram as tg
from ibtrader.coordinator import Coordinator
from ibtrader.models import OrderType, SpreadPosition


@pytest.fixture
def engine(config, pair, legs):
    co = Coordinator(config, legs, sleep=lambda s: None)
    co.start()
    co.poll_once()
    return co


def entered(pair, a=100.0, b=200.0, source='Orient', confirmed=True):
    pair.margin = {'a': {'initial': a}, 'b': {'initial': b},
                   'basis': 'OUTRIGHT', 'source': source,
                   'confirmed': confirmed}


def test_a_sell_spread_is_priced_on_the_entered_figures(engine, pair):
    entered(pair)
    detail = engine.margin_detail(pair, 'SELL')
    assert detail['money'] == pytest.approx(
        100.0 * pair.clip_lots_a + 200.0 * pair.clip_lots_b)
    assert detail['source'] == 'Orient'


def test_CONTROL_a_buy_spread_and_no_side_price_the_same(engine, pair):
    entered(pair)
    sell = engine.margin_detail(pair, 'SELL')['money']
    assert engine.margin_detail(pair, 'BUY')['money'] == pytest.approx(sell)
    assert engine.margin_detail(pair)['money'] == pytest.approx(sell)


def test_a_position_freezes_its_margin_and_the_source(engine, pair):
    entered(pair)
    md = engine.market[pair.key]
    pair.order_type = OrderType.MARKET
    assert engine.click(pair.key, 'SELL', md['short_spread'], 1)['ok']
    pair.order_type = OrderType.LIMIT
    [position] = engine.book.positions(pair.key)
    position.entry_margin = None
    engine.entry_margin(pair, position)
    assert position.entry_margin == pytest.approx(
        100.0 * pair.clip_lots_a + 200.0 * pair.clip_lots_b)
    assert position.entry_margin_source == 'Orient'
    again = SpreadPosition.from_dict(position.to_dict())
    assert again.entry_margin_source == 'Orient'             # saved


def test_an_unconfirmed_margin_is_frozen_as_the_default(engine, pair):
    """A figure nobody confirmed with Orient is the desk's default, and
    the position says so - the control for the test above."""
    entered(pair, source=None, confirmed=False)
    md = engine.market[pair.key]
    pair.order_type = OrderType.MARKET
    assert engine.click(pair.key, 'SELL', md['short_spread'], 1)['ok']
    pair.order_type = OrderType.LIMIT
    [position] = engine.book.positions(pair.key)
    position.entry_margin = None
    engine.entry_margin(pair, position)
    assert position.entry_margin_source == 'default'
    assert engine.margin_detail(pair)['check_with_orient'] is True


# -- what Telegram says -----------------------------------------------------

POSITION = {'quantity': 2.0, 'entry_margin': 500.0,
            'leg_a': {'volume': 1.0, 'contract_size': 1000, 'price': 82.0},
            'leg_b': {'volume': 1.0, 'contract_size': 1000, 'price': 92.0}}


def test_an_estimated_margin_is_said_to_be_one():
    est = dict(POSITION, entry_margin_source='leverage')
    assert 'estimated from leverage' in tg.margin_text(est)
    assert 'of margin (estimated)' in tg.pnl_shares(100.0, est)


def test_CONTROL_the_terminals_own_margin_carries_no_note():
    own = dict(POSITION, entry_margin_source='terminal')
    assert 'estimated' not in tg.margin_text(own)
    assert 'estimated' not in tg.pnl_shares(100.0, own)
    # Both legs, times the size: 500 per spread x 2.
    assert '$1,000' in tg.margin_text(own) or '1,000' in tg.margin_text(own)
    assert '+10.00% of margin' in tg.pnl_shares(100.0, own)
