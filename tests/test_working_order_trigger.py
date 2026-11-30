"""A working order is held here and RECORDED when the SPREAD gets there.

The fault it replaces, live on spot gold against the gold future: SELL
clicked at 28.30, on at 26.84. The old working order was a real limit
on ONE leg, and two legs that are the same metal move together - the
limit filled on a move in gold, and the leg crossed after it had moved
the same way. A held order fires only when the executable spread is at
its level, and then both legs are recorded at the touch together.
Nothing is ever sent: the trader places it in TT.
"""

import pytest

from ibtrader.coordinator import Coordinator
from ibtrader.database import Store
from ibtrader.models import OrderState, OrderType, SpreadSide


@pytest.fixture
def engine(config, pair, legs):
    pair.order_type = OrderType.LIMIT
    coordinator = Coordinator(config, legs, sleep=lambda s: None)
    coordinator.start()
    coordinator.poll_once()
    return coordinator


def move(legs, symbol_leg, by):
    broker = legs[symbol_leg].broker
    [symbol] = broker.symbols.values()
    symbol.quote(symbol.bid + by, symbol.ask + by)


def sell_above(coordinator, pair, ticks=20):
    md = coordinator.market[pair.key]
    return round(md['short_spread'] + ticks * pair.increment, 10)


def nothing_recorded(engine, pair):
    """No position on the book and no ENTRY recorded for this pair."""
    return (engine.book.positions(pair.key) == [] and
            not [r for r in engine.records
                 if r.get('pair') == pair.key and r.get('kind') == 'ENTRY'])


def test_a_working_order_records_nothing_until_it_is_reached(engine, pair,
                                                            legs):
    level = sell_above(engine, pair)
    answer = engine.click(pair.key, SpreadSide.SELL, level)
    engine.poll_once()
    assert answer['ok']
    assert not answer.get('recorded')
    assert nothing_recorded(engine, pair)
    [quote] = engine.quoter.snapshot(pair.key)
    assert quote['held'] is True and quote['leg'] == 'BOTH'
    assert quote['ticket'] is None and 'symbol' not in quote
    [order] = engine.book.orders(pair.key)
    assert order.state is OrderState.WORKING


def test_it_records_both_legs_when_the_sell_spread_reaches_it(engine, pair,
                                                             legs):
    level = sell_above(engine, pair)
    engine.click(pair.key, SpreadSide.SELL, level)
    engine.poll_once()
    move(legs, 'acct_b', +0.30)                    # the spread widens
    engine.poll_once()
    [position] = engine.book.positions(pair.key)
    assert position.side is SpreadSide.SELL
    assert position.order_type is OrderType.LIMIT
    assert position.position_id.startswith('REC-')
    # Both legs at the touch: a SELL spread sells B at its bid and buys
    # A at its ask.
    md = engine.market[pair.key]
    assert position.leg_b.price == pytest.approx(md['leg_b_bid'])
    assert position.leg_a.price == pytest.approx(md['leg_a_ask'])
    # On at the level or better ...
    assert position.entry_spread >= level - 1e-9
    # ... and unmeasured until the trader enters the TT fill: the touch
    # against itself is not a slippage.
    assert position.entry_slippage is None
    assert engine.book.orders(pair.key) == []
    assert engine.quoter.snapshot(pair.key) == []
    # The trader is told what to place in TT.
    [record] = [r for r in engine.records if r.get('kind') == 'ENTRY']
    assert record['position_id'] == position.position_id
    assert 'place it in TT' in record['tt']


def test_the_gold_case_both_legs_rising_together_fills_nothing(engine, pair,
                                                               legs):
    """The live fault: gold rises $1.46, both legs with it. The spread
    did not move, so a SELL above it is not reached - nothing goes on."""
    level = sell_above(engine, pair, ticks=10)
    engine.click(pair.key, SpreadSide.SELL, level)
    engine.poll_once()
    move(legs, 'acct_a', +1.46)
    move(legs, 'acct_b', +1.46)
    engine.poll_once()
    assert engine.book.positions(pair.key) == []
    assert nothing_recorded(engine, pair)
    assert engine.book.orders(pair.key)[0].is_working


def test_a_buy_reads_the_buy_spread(engine, pair, legs):
    md = engine.market[pair.key]
    level = round(md['long_spread'] - 20 * pair.increment, 10)
    engine.click(pair.key, SpreadSide.BUY, level)
    engine.poll_once()
    assert engine.book.positions(pair.key) == []
    move(legs, 'acct_b', -0.30)                    # the spread narrows
    engine.poll_once()
    [position] = engine.book.positions(pair.key)
    assert position.side is SpreadSide.BUY
    assert position.entry_spread <= level + 1e-9


def test_a_stale_price_holds_the_order_and_the_CONTROL_fires_it(engine, pair,
                                                                legs):
    level = sell_above(engine, pair)
    engine.click(pair.key, SpreadSide.SELL, level)
    engine.poll_once()
    move(legs, 'acct_b', +0.30)
    md = dict(engine.market[pair.key], guard_reason='leg A stale 30s')
    engine.quoter.work(pair, md)
    assert engine.book.positions(pair.key) == []
    assert 'stale' in engine.quoter.snapshot(pair.key)[0]['reason']
    engine.poll_once()                             # the price is good again
    assert len(engine.book.positions(pair.key)) == 1


def test_a_cancelled_order_never_fires(engine, pair, legs):
    level = sell_above(engine, pair)
    answer = engine.click(pair.key, SpreadSide.SELL, level)
    engine.poll_once()
    engine.cancel_order(answer['order']['order_id'])
    move(legs, 'acct_b', +0.30)
    engine.poll_once()
    assert engine.book.positions(pair.key) == []
    assert nothing_recorded(engine, pair)


def test_a_refusal_at_the_level_ends_the_order_in_the_recorders_words(
        config, pair, legs, tmp_path):
    """Reached, but the recorder will not book it - here the legs have
    come to be quoted in two currencies, which nothing converts
    silently. The order ends, saying why and at what level, once."""
    pair.order_type = OrderType.LIMIT
    store = Store(str(tmp_path / 'trader.db'))
    engine = Coordinator(config, legs, sleep=lambda s: None, store=store)
    engine.start()
    engine.poll_once()
    level = sell_above(engine, pair)
    answer = engine.click(pair.key, SpreadSide.SELL, level)
    engine.poll_once()
    pair.meta_b = dict(pair.meta_b, currency='EUR')
    move(legs, 'acct_b', +0.30)
    engine.poll_once()
    order = engine.book.order(answer['order']['order_id'])
    assert order.state is OrderState.REJECTED
    assert 'different currencies' in order.reason
    assert f'{level:g}' in order.reason
    assert engine.book.orders(pair.key) == []        # not re-fired
    assert nothing_recorded(engine, pair)
    [refused] = store.events('refused')
    assert 'different currencies' in refused['detail']['reason']
    # Once, not three times a second.
    engine.poll_once()
    assert len(store.events('refused')) == 1


def test_the_CONTROL_the_same_level_with_one_currency_is_recorded(
        engine, pair, legs):
    """The control: the refusal above is the currency and nothing else."""
    level = sell_above(engine, pair)
    answer = engine.click(pair.key, SpreadSide.SELL, level)
    engine.poll_once()
    move(legs, 'acct_b', +0.30)
    engine.poll_once()
    order = engine.book.order(answer['order']['order_id'])
    assert order.state is OrderState.FILLED
    assert len(engine.book.positions(pair.key)) == 1


def test_the_ladder_does_not_count_a_held_order_as_missing_at_the_broker(
        engine, pair):
    engine.click(pair.key, SpreadSide.SELL, sell_above(engine, pair))
    engine.poll_once()
    row = engine.snapshot()['pairs'][pair.key]
    assert row['working_orders'] == 'TRIGGER'
    assert row['held_entries'] == 1 and row['broker_pendings'] == 0


# -- the re-check before sending ------------------------------------------------


def flicker(engine, pair, legs, level):
    """The poll saw the spread at the level; by the time the trade would
    be recorded, the prices are back where they were."""
    seen = dict(engine.market[pair.key])
    seen['short_spread'] = level + 0.01
    return seen


def test_a_level_the_spread_only_flickered_to_is_not_sent(engine, pair, legs):
    level = sell_above(engine, pair)
    engine.click(pair.key, SpreadSide.SELL, level)
    engine.poll_once()
    events = engine.quoter.work(pair, flicker(engine, pair, legs, level))
    assert [e['action'] for e in events] == ['recheck_missed']
    assert engine.book.positions(pair.key) == []
    assert nothing_recorded(engine, pair)
    [quote] = engine.quoter.snapshot(pair.key)
    assert quote['rechecks_missed'] == 1
    assert engine.book.orders(pair.key)[0].is_working   # still working
    # When the spread really is there, it goes.
    move(legs, 'acct_b', +0.30)
    engine.poll_once()
    assert len(engine.book.positions(pair.key)) == 1


def test_the_CONTROL_with_the_recheck_off_the_flicker_is_traded(engine, pair,
                                                                legs):
    engine.config.settings['RECHECK_BEFORE_SEND'] = False
    level = sell_above(engine, pair)
    engine.click(pair.key, SpreadSide.SELL, level)
    engine.poll_once()
    engine.quoter.work(pair, flicker(engine, pair, legs, level))
    [position] = engine.book.positions(pair.key)
    # ...and it went on below the level: the bad fill the re-check stops.
    assert position.entry_spread < level


def test_it_is_sent_on_the_fresh_prices_not_the_polls(engine, pair, legs):
    level = sell_above(engine, pair)
    engine.click(pair.key, SpreadSide.SELL, level)
    engine.poll_once()
    seen = flicker(engine, pair, legs, level)
    move(legs, 'acct_b', +0.50)               # further still, by now
    engine.quoter.work(pair, seen)
    [position] = engine.book.positions(pair.key)
    assert position.entry_spread > level + 0.1


def test_a_leg_that_cannot_be_re_read_sends_nothing(engine, pair, legs):
    level = sell_above(engine, pair)
    engine.click(pair.key, SpreadSide.SELL, level)
    engine.poll_once()
    move(legs, 'acct_b', +0.30)
    seen = dict(engine.market[pair.key], short_spread=level + 0.3)
    legs['acct_a'].tick = lambda symbol: None
    engine.quoter.work(pair, seen)
    assert engine.book.positions(pair.key) == []
    assert 'could not re-read' in engine.quoter.snapshot(pair.key)[0]['reason']
