"""A resting CLOSE is a level held here, and what happens when it fires.

WHY IT IS HELD HERE, in one paragraph, because on W3 this is the thing
that cost real money:

A closing order could not be a broker pending. MT5 honoured `position`
on a DEAL and IGNORED it on a PENDING, so a "closing" limit rested as an
ordinary limit — and on a hedging account an ordinary opposite limit
OPENED a second position. Live 2026-09-02, ticket 2092 was rested to
close ticket 2090 and filled as a BUY 0.01 sitting beside the SELL 0.01
it was meant to close.

On this desk nothing rests anywhere at all: the trader places every
order in TT. So the level is held HERE, and when the market reaches it
the close of that position is RECORDED by ticket, both legs at once, at
the touch, and an EXIT alert tells the trader to close it in TT. What
that costs, stated plainly: it only fires while this is running, and it
records the touch rather than the level.

Every guard has a CONTROL that turns the condition off and asserts the
opposite, so none of them can pass by doing nothing.
"""

import pytest

from ibtrader.coordinator import Coordinator
from ibtrader.models import OrderState, SpreadSide
from ibtrader.quoter import closing_trigger_reached


@pytest.fixture
def engine(config, pair, legs):
    coordinator = Coordinator(config, legs, sleep=lambda s: None)
    coordinator.start()
    coordinator.poll_once()
    return coordinator


def sell_one(coordinator, pair):
    """A SELL spread ON, the fast way, so the test is about the exit."""
    pair.order_type = pair.order_type.__class__('MARKET')
    md = coordinator.market[pair.key]
    answer = coordinator.click(pair.key, SpreadSide.SELL, md['short_spread'])
    assert answer.get('ok'), answer
    coordinator.poll_once()
    return coordinator.book.positions(pair.key)[0]


def click_to_close(coordinator, pair, offset=0.50):
    """The blue ladder, away from the market: rest a close at my price."""
    md = coordinator.market[pair.key]
    return coordinator.click(pair.key, SpreadSide.BUY,
                             md['long_spread'] - offset)


def walk_to_the_level(coordinator, pair, gold_symbols, level, through=0.01):
    """Move leg B until the spread a BUY close reads has reached `level`.

    The spread is `B - beta x A`, so leg B moves it one for one.
    """
    _spot, future = gold_symbols
    have = coordinator.market[pair.key]['long_spread']
    move = (level - have) - through
    future.bid += move
    future.ask += move


def volumes(coordinator, pair):
    """(leg A contracts on, leg B contracts on) in the recorded book."""
    on = coordinator.book.positions(pair.key)
    return (sum(p.leg_a.volume for p in on if p.is_open),
            sum(p.leg_b.volume for p in on if p.is_open))


def exit_alerts(coordinator):
    return [a for a in coordinator.alerts if a['kind'] == 'EXIT']


def refuse_closes(coordinator, monkeypatch, reason='nothing could be booked'):
    """The recorder will not book a close (the shape it answers one it
    cannot record: a refusal in its own words). Returns the calls."""
    calls = []

    def refused(pair_, position_, md=None, **kw):
        calls.append(position_.position_id)
        return {'ok': False, 'refused': True, 'legs': {}, 'reason': reason}

    monkeypatch.setattr(coordinator.executor, 'close_position', refused)
    return calls


def watches(coordinator, pair):
    return [g for g in coordinator.quoter.snapshot(pair.key)
            if g['intent'] == 'CLOSE']


# -- the fault itself -----------------------------------------------------

def test_a_resting_close_records_NOTHING_until_it_is_reached(engine, pair,
                                                             legs):
    """THE LIVE FAULT's counterpart. The close is a level this system
    watches, carrying the position it closes - and nothing is recorded,
    and no one is told to close anything, until it is reached."""
    coordinator = engine
    position = sell_one(coordinator, pair)

    assert click_to_close(coordinator, pair).get('ok')
    coordinator.poll_once()

    held = watches(coordinator, pair)
    assert len(held) == 1
    assert held[0]['ticket'] is None and held[0]['held'] is True
    assert held[0]['position_id'] == position.position_id
    # ...and nothing has been closed yet.
    assert volumes(coordinator, pair) == (0.1, 0.1)
    assert position.is_open is True
    assert exit_alerts(coordinator) == []


# -- firing at the level --------------------------------------------------

def test_reaching_the_level_closes_BOTH_legs_by_ticket(engine, pair, legs,
                                                        gold_symbols):
    """The close of THAT position is recorded, both legs together, at
    the touch it closes at — and the trader is told to close it in TT."""
    coordinator = engine
    position = sell_one(coordinator, pair)
    assert click_to_close(coordinator, pair).get('ok')
    coordinator.poll_once()
    level = watches(coordinator, pair)[0]['level']

    walk_to_the_level(coordinator, pair, gold_symbols, level)
    coordinator.poll_once()

    assert position.is_open is False
    assert volumes(coordinator, pair) == (0.0, 0.0)
    assert watches(coordinator, pair) == []
    # A SELL spread is closed by BUYING it: B bought back at its ask,
    # A sold at its bid — both legs, never one.
    md = coordinator.market[pair.key]
    assert position.leg_b.exit_price == pytest.approx(md['leg_b_ask'])
    assert position.leg_a.exit_price == pytest.approx(md['leg_a_bid'])
    assert position.exit_spread <= level + 1e-9
    # Closed by TICKET: the alert names the position, and the words for
    # TT name both legs.
    [alert] = exit_alerts(coordinator)
    assert alert['position_id'] == position.position_id
    assert 'close it in TT' in alert['text']
    assert 'XAUUSD_' in alert['text'] and 'GC1226' in alert['text']


def test_the_CONTROL_it_does_NOT_fire_before_the_level(engine, pair, legs,
                                                        gold_symbols):
    """The control for the test above. One tick short of the level and
    nothing happens — otherwise 'fires at the level' could pass by
    closing at any price at all."""
    coordinator = engine
    position = sell_one(coordinator, pair)
    assert click_to_close(coordinator, pair).get('ok')
    coordinator.poll_once()
    level = watches(coordinator, pair)[0]['level']

    # Stop one tick ABOVE the level: not reached.
    walk_to_the_level(coordinator, pair, gold_symbols, level, through=-0.01)
    coordinator.poll_once()

    assert position.is_open is True
    assert volumes(coordinator, pair) == (0.1, 0.1)
    assert len(watches(coordinator, pair)) == 1


def test_the_trigger_reads_the_EXECUTABLE_side_for_its_own_direction():
    """A BUY closes when the spread can be BOUGHT at or under its level;
    a SELL when it can be SOLD at or over it. A price nobody has never
    triggers — None is unknown, not 'reached'."""
    assert closing_trigger_reached('BUY', 58.90,
                                   {'long_spread': 58.90}) is True
    assert closing_trigger_reached('BUY', 58.90,
                                   {'long_spread': 58.91}) is False
    assert closing_trigger_reached('SELL', 58.90,
                                   {'short_spread': 58.90}) is True
    assert closing_trigger_reached('SELL', 58.90,
                                   {'short_spread': 58.89}) is False
    # The WRONG side must never fire it.
    assert closing_trigger_reached('BUY', 58.90,
                                   {'short_spread': 10.0}) is False
    assert closing_trigger_reached('BUY', 58.90, {}) is False
    assert closing_trigger_reached('BUY', 58.90, None) is False


# -- when the close does not go through -----------------------------------

def test_a_close_that_FAILS_keeps_its_level_and_the_recorders_words(
        engine, pair, legs, gold_symbols, monkeypatch):
    """The position stays open and so does the level. 'Check the log' is
    not an answer."""
    coordinator = engine
    position = sell_one(coordinator, pair)
    assert click_to_close(coordinator, pair).get('ok')
    coordinator.poll_once()
    level = watches(coordinator, pair)[0]['level']

    refuse_closes(coordinator, monkeypatch, 'forced failure')
    walk_to_the_level(coordinator, pair, gold_symbols, level)
    coordinator.poll_once()

    assert position.is_open is True
    held = watches(coordinator, pair)
    assert len(held) == 1, 'the level was dropped after a failed close'
    assert 'forced failure' in (held[0]['reason'] or ''), held[0]['reason']


def test_a_stale_print_HOLDS_the_close_and_says_so(engine, pair, legs):
    """Firing a resting order off a print the system itself calls
    untrustworthy closes at a level the market may never have shown.

    This is NOT a guard withholding a close: a close the trader asks for
    is never blocked, and the ladder says the resting one is held so
    they can do exactly that."""
    coordinator = engine
    position = sell_one(coordinator, pair)
    assert click_to_close(coordinator, pair).get('ok')
    coordinator.poll_once()
    level = watches(coordinator, pair)[0]['level']

    md = dict(coordinator.market[pair.key])
    md['long_spread'] = level - 1.0          # well through it
    md['guard_reason'] = 'the feed is stale'
    coordinator.quoter.work(pair, md)

    assert position.is_open is True
    held = watches(coordinator, pair)
    assert 'stale' in (held[0]['reason'] or '')
    assert 'held' in (held[0]['reason'] or '')


def test_the_CONTROL_the_same_price_fires_it_when_the_print_is_GOOD(
        engine, pair, legs):
    """The control for the test above."""
    coordinator = engine
    position = sell_one(coordinator, pair)
    assert click_to_close(coordinator, pair).get('ok')
    coordinator.poll_once()
    level = watches(coordinator, pair)[0]['level']

    md = dict(coordinator.market[pair.key])
    md['long_spread'] = level - 1.0
    md.pop('guard_reason', None)
    coordinator.quoter.work(pair, md)

    assert position.is_open is False


# -- a close recorded in part -------------------------------------------

def test_the_CONTROL_a_whole_close_still_closes_the_whole_position(
        engine, pair, legs):
    """The control for the part handling: a close with no quantity takes
    the whole position, both legs."""
    coordinator = engine
    position = sell_one(coordinator, pair)

    coordinator.executor.close_position(pair, position,
                                        coordinator.market[pair.key])

    assert position.is_open is False
    assert volumes(coordinator, pair) == (0.0, 0.0)


# -- whose close was it ---------------------------------------------------

def test_the_traders_own_close_is_not_recorded_as_a_take_profit(
        engine, pair, legs, gold_symbols):
    """A close the trader clicked is not automation."""
    coordinator = engine
    position = sell_one(coordinator, pair)
    assert click_to_close(coordinator, pair).get('ok')
    coordinator.poll_once()
    level = watches(coordinator, pair)[0]['level']

    walk_to_the_level(coordinator, pair, gold_symbols, level)
    coordinator.poll_once()

    assert position.close_reason == 'closed by the trader'


def test_the_CONTROL_an_automations_close_still_says_take_profit():
    """The control for the test above: the reason is read off WHO armed
    the order, so a close automation armed is not reported as the
    trader's."""
    from types import SimpleNamespace
    from ibtrader.quoter import Quoter

    auto = SimpleNamespace(orders=[SimpleNamespace(auto_armed=True)])
    hand = SimpleNamespace(orders=[SimpleNamespace(auto_armed=False)])
    assert Quoter._close_reason(None, auto) == 'auto take-profit'
    assert Quoter._close_reason(None, hand) == 'closed by the trader'


def test_the_synthetic_stops_working_once_its_close_is_whole(
        engine, pair, legs, gold_symbols, monkeypatch):
    """A part close leaves the click WORKING for the rest; a whole close
    must not. The first pass is made to record only half (a genuine part
    close of the position, through the recorder); the next records the
    rest."""
    coordinator = engine
    pair.order_type = pair.order_type.__class__('MARKET')
    md = coordinator.market[pair.key]
    assert coordinator.click(pair.key, SpreadSide.SELL, md['short_spread'],
                             quantity=2).get('ok')
    pair.order_type = pair.order_type.__class__('LIMIT')
    coordinator.poll_once()
    [position] = coordinator.book.positions(pair.key)
    md = coordinator.market[pair.key]
    assert coordinator.click(pair.key, SpreadSide.BUY,
                             md['long_spread'] - 0.50, quantity=2).get('ok')
    coordinator.poll_once()
    order = coordinator.book.orders_for_position(position.position_id)[0]
    level = watches(coordinator, pair)[0]['level']

    real = coordinator.executor.close_position

    def half_of_it(pair_, position_, md=None, **kw):
        kw['quantity'] = position_.quantity / 2.0
        return real(pair_, position_, md, **kw)

    monkeypatch.setattr(coordinator.executor, 'close_position', half_of_it)
    walk_to_the_level(coordinator, pair, gold_symbols, level)
    coordinator.poll_once()
    assert position.is_open is True
    assert position.quantity == pytest.approx(1.0)
    assert order.is_working is True, 'the remainder stopped working'

    monkeypatch.setattr(coordinator.executor, 'close_position', real)
    coordinator.poll_once()

    assert position.is_open is False
    assert order.state is OrderState.FILLED


# -- a close that keeps being refused -------------------------------------

def test_a_close_that_keeps_failing_is_ESCALATED_not_hammered(
        engine, pair, legs, gold_symbols, monkeypatch):
    """The level is watched every poll, so a close that cannot be
    recorded would be tried three times a second for as long as the
    market sits there. That is hammering, and it buries the one line the
    trader needs."""
    coordinator = engine
    coordinator.config.settings['CLOSE_ATTEMPTS'] = 3
    position = sell_one(coordinator, pair)
    assert click_to_close(coordinator, pair).get('ok')
    coordinator.poll_once()
    level = watches(coordinator, pair)[0]['level']

    calls = refuse_closes(coordinator, monkeypatch)
    walk_to_the_level(coordinator, pair, gold_symbols, level)
    for _ in range(3):
        coordinator.poll_once()
    tried = len(calls)
    assert tried == 3
    assert watches(coordinator, pair)[0]['escalated'] is True
    assert 'CLOSE IT BY HAND' in watches(coordinator, pair)[0]['reason']

    # ...and it stops asking.
    for _ in range(5):
        coordinator.poll_once()
    assert len(calls) == tried
    assert position.is_open is True


def test_the_CONTROL_it_RETRIES_before_it_gives_up(engine, pair, legs,
                                                    gold_symbols, monkeypatch):
    """The control. A close that fails once must be tried again —
    otherwise 'escalates' could pass by never retrying at all."""
    coordinator = engine
    coordinator.config.settings['CLOSE_ATTEMPTS'] = 3
    sell_one(coordinator, pair)
    assert click_to_close(coordinator, pair).get('ok')
    coordinator.poll_once()
    level = watches(coordinator, pair)[0]['level']

    calls = refuse_closes(coordinator, monkeypatch)
    walk_to_the_level(coordinator, pair, gold_symbols, level)
    coordinator.poll_once()
    assert watches(coordinator, pair)[0]['escalated'] is False
    coordinator.poll_once()
    assert len(calls) >= 2


def test_the_market_moving_AWAY_clears_the_escalation(engine, pair, legs,
                                                       gold_symbols,
                                                       monkeypatch):
    """A session break or a spread that widened out is not a fault to
    stay escalated over. When the level comes back it gets a clean
    slate — and this time the close can be recorded."""
    coordinator = engine
    coordinator.config.settings['CLOSE_ATTEMPTS'] = 2
    position = sell_one(coordinator, pair)
    assert click_to_close(coordinator, pair).get('ok')
    coordinator.poll_once()
    level = watches(coordinator, pair)[0]['level']

    real = coordinator.executor.close_position
    refuse_closes(coordinator, monkeypatch)
    walk_to_the_level(coordinator, pair, gold_symbols, level)
    coordinator.poll_once()
    coordinator.poll_once()
    assert watches(coordinator, pair)[0]['escalated'] is True

    # The market leaves...
    _spot, future = gold_symbols
    future.bid += 5.0
    future.ask += 5.0
    coordinator.poll_once()
    assert watches(coordinator, pair)[0]['escalated'] is False

    # ...and comes back, to a recorder that will take it.
    monkeypatch.setattr(coordinator.executor, 'close_position', real)
    walk_to_the_level(coordinator, pair, gold_symbols, level)
    coordinator.poll_once()
    assert position.is_open is False


def test_a_broker_that_HANGS_UP_does_not_take_the_pricing_pass_down(
        engine, pair, legs, gold_symbols, monkeypatch):
    """The close is recorded inside the pricing pass. Unguarded, a
    recording that raises takes `work()` and the whole poll with it —
    every pair's quotes, not just this level."""
    coordinator = engine
    position = sell_one(coordinator, pair)
    assert click_to_close(coordinator, pair).get('ok')
    coordinator.poll_once()
    level = watches(coordinator, pair)[0]['level']

    def hang_up(*a, **kw):
        raise ConnectionResetError('the terminal went away')

    monkeypatch.setattr(coordinator.executor, 'close_position', hang_up)
    walk_to_the_level(coordinator, pair, gold_symbols, level)
    coordinator.poll_once()          # must not raise

    # The quotes still refreshed, and the level is still watched.
    assert coordinator.market[pair.key]['long_spread'] is not None
    assert 'went away' in (watches(coordinator, pair)[0]['reason'] or '')
    assert position.is_open is True
