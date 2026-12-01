"""NO PRICE IS NOT NOTHING TO DO.

2026-09-16, on W3: a trader's leg filled at 18:47:12 and was hedged at
19:00:03 — twelve minutes and fifty-one seconds naked, in silence. One
leg's tick went missing, the coordinator's poll said

    if not tick_a or not tick_b:
        continue

and that `continue` skipped EVERYTHING below it: the staleness log, the
automatic re-subscribe, and the only call that watched what was resting.

This desk sends no order, so there is no pending to fill and no leg to
leave naked. What is left of the rule is still the rule: a leg with no
price makes the SPREAD stale, and a stale spread is a reason to stop
SIGNALLING and RECORDING, never a reason to stop WATCHING or to withhold
an EXIT. So, while a leg is dark:

- nothing is signalled or recorded on it — no click, no held level;
- a held level stays held, saying why, and fires when prices return;
- an exit is never withheld: a close is recorded on the last prices
  seen, and says "prices not live";
- it re-subscribes itself;
- the screen says which leg, and why, in words.

Every guard here has a CONTROL that turns the darkness off and asserts
the opposite, because a test that only ever sees the dark path cannot
tell "withheld correctly" from "never worked at all".
"""

import logging

import pytest

from ibtrader.coordinator import Coordinator
from ibtrader.models import OrderState, SpreadSide


@pytest.fixture
def engine(config, pair, legs):
    coordinator = Coordinator(config, legs, sleep=lambda s: None)
    coordinator.start()
    coordinator.poll_once()
    return coordinator


def said(caplog, level=logging.WARNING):
    """Every line at `level` or above, rendered. A fault nobody can find
    in the log is a fault nobody finds at all."""
    return [r.getMessage() for r in caplog.records if r.levelno >= level]


def go_dark(legs, account):
    """That leg has no price at all — the shape of every cause.

    A dropped subscription, IBKR, the line, the PC: they all arrive here
    as `tick()` returning nothing.
    """
    legs[account].tick = lambda symbol: None


def come_back(legs, account):
    del legs[account].tick


def entries(coordinator, pair):
    """Every ENTRY recorded on this pair."""
    return [r for r in coordinator.records
            if r.get('pair') == pair.key and r.get('kind') == 'ENTRY']


def hold_a_sell(coordinator, pair, ticks=20):
    """A SELL entry level the market has not reached: held, not recorded."""
    md = coordinator.market[pair.key]
    level = round(md['short_spread'] + ticks * pair.increment, 10)
    answer = coordinator.click(pair.key, SpreadSide.SELL, level)
    assert answer['ok'] and not answer.get('recorded'), answer
    coordinator.poll_once()
    assert coordinator.book.positions(pair.key) == []
    return level, answer['order']['order_id']


def widen(gold_symbols, by=0.30):
    """Leg B up: the spread can now be SOLD higher."""
    _spot, future = gold_symbols
    future.bid += by
    future.ask += by


def buy_one_now(coordinator, pair):
    pair.order_type = pair.order_type.__class__('MARKET')
    md = coordinator.market[pair.key]
    assert coordinator.click(pair.key, SpreadSide.BUY,
                             md['long_spread'])['ok']
    return coordinator.book.positions(pair.key)[0]


# -- a held level on a dark pair --------------------------------------------

@pytest.mark.parametrize('account', ['acct_a', 'acct_b'])
def test_a_held_level_records_NOTHING_while_a_leg_is_dark_and_says_why(
        engine, pair, legs, gold_symbols, account):
    """The market moves through the level while one leg — either — has
    no price. There is no spread, so nothing is reached on nothing: no
    position, no ENTRY, and the level says why it is waiting."""
    coordinator = engine
    _level, order_id = hold_a_sell(coordinator, pair)

    go_dark(legs, account)
    widen(gold_symbols)
    coordinator.poll_once()

    assert coordinator.market[pair.key] is None       # a stale SPREAD
    assert coordinator.book.positions(pair.key) == []
    assert entries(coordinator, pair) == []
    order = coordinator.book.order(order_id)
    assert order.is_working, 'the level was dropped because a feed hiccuped'
    [held] = coordinator.quoter.snapshot(pair.key)
    dark = 'XAUUSD_' if account == 'acct_a' else 'GC1226'
    assert dark in (held['reason'] or ''), held['reason']
    assert 'no spread' in held['reason']


@pytest.mark.parametrize('account', ['acct_a', 'acct_b'])
def test_the_level_fires_the_moment_the_prices_return(engine, pair, legs,
                                                      gold_symbols, account):
    """Held, not cancelled: when the leg is priced again and the spread
    is through the level, it is recorded at the touch on that poll."""
    coordinator = engine
    level, order_id = hold_a_sell(coordinator, pair)

    go_dark(legs, account)
    widen(gold_symbols)
    coordinator.poll_once()
    assert coordinator.book.positions(pair.key) == []

    come_back(legs, account)
    coordinator.poll_once()

    [position] = coordinator.book.positions(pair.key)
    assert position.side is SpreadSide.SELL
    assert position.entry_spread >= level - 1e-9
    md = coordinator.market[pair.key]
    assert position.leg_b.price == pytest.approx(md['leg_b_bid'])
    assert position.leg_a.price == pytest.approx(md['leg_a_ask'])
    assert coordinator.book.order(order_id).state is OrderState.FILLED
    assert len(entries(coordinator, pair)) == 1


def test_CONTROL_the_same_move_on_a_lit_pair_is_recorded_at_once(
        engine, pair, legs, gold_symbols):
    """The control: the level above waited because of the dark leg, not
    because the move never reached it."""
    coordinator = engine
    level, _order_id = hold_a_sell(coordinator, pair)

    widen(gold_symbols)
    coordinator.poll_once()

    [position] = coordinator.book.positions(pair.key)
    assert position.entry_spread >= level - 1e-9
    assert len(entries(coordinator, pair)) == 1


def test_BOTH_legs_going_dark_names_both_and_still_holds(engine, pair, legs):
    """The whole connection. Nothing left to price with, and every level
    still held, saying so."""
    coordinator = engine
    hold_a_sell(coordinator, pair)

    go_dark(legs, 'acct_a')
    go_dark(legs, 'acct_b')
    coordinator.poll_once()

    reason = coordinator.snapshot()['pairs'][pair.key]['dark_reason']
    assert 'XAUUSD_' in reason and 'GC1226' in reason
    assert len(coordinator.book.orders(pair.key)) == 1
    [held] = coordinator.quoter.snapshot(pair.key)
    assert 'XAUUSD_' in held['reason'] and 'GC1226' in held['reason']


# -- a guard must never prevent a close ------------------------------------

def test_a_dark_pair_does_not_touch_a_resting_CLOSE(engine, pair, legs):
    """A closing level is a trader's exit. Pulling it because a feed
    hiccuped would leave a position with no exit and nobody told."""
    coordinator = engine
    position = buy_one_now(coordinator, pair)
    md = coordinator.market[pair.key]
    assert coordinator.close_at_limit(pair.key, md['short_spread'] + 5.0)['ok']

    go_dark(legs, 'acct_a')
    coordinator.poll_once()

    still = coordinator.book.orders_for_position(position.position_id)
    assert len(still) == 1 and still[0].is_working, \
        'the trader\'s exit was pulled because a feed went quiet'
    assert coordinator.book.positions(pair.key)[0].is_open


def test_CONTROL_that_same_resting_close_still_fires_when_the_market_arrives(
        engine, pair, legs, gold_symbols):
    """The control: the exit above survived because nothing pulled it,
    not because it was already dead."""
    coordinator = engine
    position = buy_one_now(coordinator, pair)
    md = coordinator.market[pair.key]
    level = md['short_spread'] + 5.0
    coordinator.close_at_limit(pair.key, level)

    _spot, future = gold_symbols
    move = (level - coordinator.market[pair.key]['short_spread']) + 0.01
    future.bid += move
    future.ask += move
    coordinator.poll_once()

    assert coordinator.book.positions(pair.key) == []
    assert position.is_open is False
    assert position.exit_spread >= level - 1e-9


def test_a_close_by_hand_is_recorded_while_the_pair_is_dark(engine, pair,
                                                            legs):
    """Spec §8, and the rule this whole file could most easily have
    broken: a guard may withhold an ENTRY, never an EXIT. A trader who
    wants out while the screen shows dashes gets the close recorded — on
    the last prices seen, and told plainly that they are not live."""
    coordinator = engine
    position = buy_one_now(coordinator, pair)
    coordinator.poll_once()
    last = dict(coordinator.market[pair.key])

    go_dark(legs, 'acct_a')
    coordinator.poll_once()
    assert coordinator.market[pair.key] is None
    closed = coordinator.close(pair, position, None, 'manual')

    assert closed.get('ok'), closed
    assert position.is_open is False
    assert coordinator.book.positions(pair.key) == []
    # A long is closed by SELLING: B at its last bid, A at its last ask.
    assert position.leg_b.exit_price == pytest.approx(last['leg_b_bid'])
    assert position.leg_a.exit_price == pytest.approx(last['leg_a_ask'])
    assert closed['live'] is False
    assert 'prices not live' in closed['tt']
    [alert] = [a for a in coordinator.alerts if a['kind'] == 'EXIT']
    assert alert['position_id'] == position.position_id
    assert 'prices not live' in alert['text']


def test_CONTROL_the_same_close_on_a_lit_pair_is_live(engine, pair, legs):
    coordinator = engine
    position = buy_one_now(coordinator, pair)
    coordinator.poll_once()

    closed = coordinator.close(pair, position, coordinator.market[pair.key],
                               'manual')

    assert closed.get('ok') and closed['live'] is True
    assert 'prices not live' not in closed['tt']
    [alert] = [a for a in coordinator.alerts if a['kind'] == 'EXIT']
    assert 'prices not live' not in alert['text']


# -- saying so -------------------------------------------------------------

def test_the_ladder_is_told_WHICH_leg_is_dark_and_why(engine, pair, legs):
    """Dashes alone read as a quiet market. A blind one has to say so,
    and name the leg, because that is the difference between waiting and
    going to look at a terminal."""
    coordinator = engine
    go_dark(legs, 'acct_a')
    coordinator.poll_once()

    row = coordinator.snapshot()['pairs'][pair.key]
    assert row['market'] is None
    reason = row['dark_reason']
    assert reason and 'XAUUSD_' in reason
    assert 'GC1226' not in reason, 'blamed the leg that was answering'
    assert 'nothing is signalled' in reason
    assert 'exits stand on the last prices' in reason


def test_CONTROL_a_priced_pair_carries_no_dark_reason(engine, pair):
    coordinator = engine
    coordinator.poll_once()
    row = coordinator.snapshot()['pairs'][pair.key]
    assert row['market'] is not None
    assert row['dark_reason'] is None


def test_the_reason_clears_the_moment_the_feed_comes_back(engine, pair, legs):
    coordinator = engine
    go_dark(legs, 'acct_a')
    coordinator.poll_once()
    assert coordinator.snapshot()['pairs'][pair.key]['dark_reason']

    come_back(legs, 'acct_a')
    coordinator.poll_once()

    assert coordinator.snapshot()['pairs'][pair.key]['dark_reason'] is None


def test_going_dark_is_logged_and_re_subscribes_itself(engine, pair, legs,
                                                       caplog):
    """A dropped subscription is the commonest cause and re-subscribing
    is what fixes it. The stale path already did this; withholding it
    from the WORSE case made no sense.

    Logged at WARNING here, not W3's CRITICAL: W3 shouted because a
    resting order could fill naked into a dark leg. Nothing rests on
    this desk; a dark leg is a stale spread, and it is said as one."""
    coordinator = engine
    tried = []
    original = coordinator.refresh_feed
    coordinator.refresh_feed = lambda key: tried.append(key) or original(key)

    # Past the first seconds after the start, when a leg that has not
    # sent its first price yet is not a fault (the test below).
    coordinator._started_clock -= 60.0
    go_dark(legs, 'acct_a')
    with caplog.at_level(logging.WARNING):
        coordinator.poll_once()

    assert tried == [pair.key]
    assert any('XAUUSD_' in line for line in said(caplog))


def test_a_leg_with_no_first_price_yet_just_after_start_is_not_a_warning(
        engine, pair, legs, caplog):
    """In the first seconds after a start a leg has simply not sent its
    first price: the screen says so, but it is no warning and no
    re-subscribe (the trading PC's log said both on every start). The
    control is the test above: past those seconds it is both."""
    coordinator = engine
    tried = []
    original = coordinator.refresh_feed
    coordinator.refresh_feed = lambda key: tried.append(key) or original(key)
    go_dark(legs, 'acct_a')
    with caplog.at_level(logging.WARNING):
        coordinator.poll_once()
    assert tried == []
    assert not any('no spread' in line for line in said(caplog))
    assert pair.key in coordinator._dark            # still said on screen


def test_CONTROL_a_lit_pair_neither_warns_nor_re_subscribes(engine, pair,
                                                            legs, caplog):
    coordinator = engine
    tried = []
    original = coordinator.refresh_feed
    coordinator.refresh_feed = lambda key: tried.append(key) or original(key)

    with caplog.at_level(logging.WARNING):
        coordinator.poll_once()

    assert tried == []
    assert not [line for line in said(caplog) if 'no spread' in line]


# -- nothing new is recorded while the pair is blind -----------------------

def test_nothing_is_RECORDED_while_a_leg_has_no_price(engine, pair, legs):
    """The other half of the rule. Watching is compulsory; adding to the
    book is the opposite. Both modes refuse, and the refusal says why in
    words a trader can act on."""
    coordinator = engine
    md = coordinator.market[pair.key]
    level = round(md['short_spread'] - 0.05, 10)
    go_dark(legs, 'acct_a')
    coordinator.poll_once()

    limit = coordinator.click(pair.key, SpreadSide.BUY, level)
    pair.order_type = pair.order_type.__class__('MARKET')
    market = coordinator.click(pair.key, SpreadSide.BUY, level)

    for answer in (limit, market):
        assert answer['ok'] is False and answer['refused']
        assert 'no price' in answer['reason']
        assert not answer.get('recorded')
    assert coordinator.book.positions(pair.key) == []
    assert coordinator.book.orders(pair.key) == []
    assert entries(coordinator, pair) == []


def test_CONTROL_the_same_two_clicks_are_taken_when_both_legs_are_priced(
        engine, pair, legs):
    coordinator = engine
    md = coordinator.market[pair.key]
    level = round(md['short_spread'] - 0.05, 10)

    assert coordinator.click(pair.key, SpreadSide.BUY, level)['ok']
    pair.order_type = pair.order_type.__class__('MARKET')
    market = coordinator.click(pair.key, SpreadSide.BUY, md['long_spread'])
    assert market['ok'] and market.get('recorded')

    coordinator.poll_once()
    assert len(coordinator.book.orders(pair.key)) == 1       # the held level
    assert len(coordinator.book.positions(pair.key)) == 1    # the recorded one
