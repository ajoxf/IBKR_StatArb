"""Everything the HELD LEVELS record must reach the database.

`quoter.work` returns its events and the coordinator drops them, so for
as long as nothing on that path wrote through, the database never learned
anything a level did:

- an entry recorded at its level was recovered as NOTHING after a
  restart — a trade the trader placed in TT with no book entry at all;
- a close recorded at its level came back OPEN;
- a part close came back at its old size.

#15 wired this for `reduce_first` (`on_closed=self.remember`) and not for
the levels' own path.
"""

import pytest

from ibtrader.coordinator import Coordinator
from ibtrader.database import Store
from ibtrader.models import SpreadSide


@pytest.fixture
def store(tmp_path):
    return Store(str(tmp_path / 'positions.db'))


@pytest.fixture
def engine(config, pair, legs, store, tmp_path):
    coordinator = Coordinator(config, legs, store=store,
                              status_path=str(tmp_path / 'status.json'),
                              sleep=lambda s: None)
    coordinator.start()
    coordinator.poll_once()
    return coordinator


def stored(store):
    """(id, quantity) for every position the DATABASE calls open."""
    return {row['position_id']: row['quantity']
            for row in store.open_positions()}


def sell(coordinator, pair, quantity=1.0):
    pair.order_type = pair.order_type.__class__('MARKET')
    md = coordinator.market[pair.key]
    assert coordinator.click(pair.key, SpreadSide.SELL, md['short_spread'],
                             quantity=quantity).get('ok')
    pair.order_type = pair.order_type.__class__('LIMIT')
    coordinator.poll_once()
    return coordinator.book.positions(pair.key)[0]


def sell_one(coordinator, pair):
    return sell(coordinator, pair, 1.0)


def rest_a_close(coordinator, pair, quantity=None):
    md = coordinator.market[pair.key]
    if quantity is None:
        return coordinator.click(pair.key, SpreadSide.BUY,
                                 md['long_spread'] - 0.50)
    return coordinator.click(pair.key, SpreadSide.BUY,
                             md['long_spread'] - 0.50, quantity=quantity)


def watched_level(coordinator, pair):
    return [g for g in coordinator.quoter.snapshot(pair.key)
            if g['intent'] == 'CLOSE'][0]['level']


def walk_to_the_level(coordinator, pair, gold_symbols, level):
    """Move leg B until a BUY close reads its level as reached."""
    _spot, future = gold_symbols
    move = (level - coordinator.market[pair.key]['long_spread']) - 0.01
    future.bid += move
    future.ask += move


def walk_up_to(coordinator, pair, gold_symbols, level):
    """Move leg B until a SELL level reads as reached."""
    _spot, future = gold_symbols
    move = (level - coordinator.market[pair.key]['short_spread']) + 0.01
    future.bid += move
    future.ask += move


def part_closed(coordinator, pair, gold_symbols):
    """SELL 2 on the book, a level to BUY 1 of it back, reached."""
    position = sell(coordinator, pair, 2.0)
    assert rest_a_close(coordinator, pair, quantity=1.0).get('ok')
    coordinator.poll_once()
    walk_to_the_level(coordinator, pair, gold_symbols,
                      watched_level(coordinator, pair))
    coordinator.poll_once()
    assert position.is_open and position.quantity == pytest.approx(1.0)
    return position


# -- entries --------------------------------------------------------------

def test_a_LIMIT_entry_recorded_at_its_level_is_written_through(
        engine, pair, legs, store, gold_symbols):
    """The worst of the three. A restart recovered NOTHING, so a trade
    the trader had placed in TT had no book entry at all."""
    coordinator = engine
    md = coordinator.market[pair.key]
    level = md['short_spread'] + 0.50
    assert coordinator.click(pair.key, SpreadSide.SELL, level).get('ok')
    coordinator.poll_once()
    assert coordinator.book.positions(pair.key) == []     # held, not reached
    assert stored(store) == {}

    walk_up_to(coordinator, pair, gold_symbols, level)
    coordinator.poll_once()

    position = coordinator.book.positions(pair.key)[0]
    assert position.position_id.startswith('REC-')
    assert position.position_id in stored(store), (
        'an entry recorded at its level is not in the database')
    assert stored(store)[position.position_id] == pytest.approx(
        position.quantity)


def test_the_CONTROL_a_MARKET_entry_was_always_written_through(engine, pair,
                                                               legs, store):
    """The control. The market path already persisted, and must still —
    otherwise the test above could pass on a store that saves everything
    by accident."""
    coordinator = engine
    position = sell_one(coordinator, pair)
    assert position.position_id in stored(store)


# -- closes ---------------------------------------------------------------

def test_a_close_that_fires_at_its_LEVEL_is_written_through(engine, pair,
                                                             legs, store,
                                                             gold_symbols):
    """It came back OPEN: the book had it closed, the broker was flat,
    and a restart put an exposure on the screen that was not there."""
    coordinator = engine
    position = sell_one(coordinator, pair)
    assert position.position_id in stored(store)
    assert rest_a_close(coordinator, pair).get('ok')
    coordinator.poll_once()

    walk_to_the_level(coordinator, pair, gold_symbols,
                      watched_level(coordinator, pair))
    coordinator.poll_once()

    assert position.is_open is False
    assert position.position_id not in stored(store), (
        'the database still calls a closed position open')


def test_a_PART_close_at_a_level_is_written_through_at_its_NEW_size(
        engine, pair, legs, store, gold_symbols):
    """Half closed in the book, whole in the database: a restart would
    have put the other half back on the screen."""
    coordinator = engine
    position = part_closed(coordinator, pair, gold_symbols)

    assert stored(store)[position.position_id] == pytest.approx(1.0)


def test_a_close_that_was_NOT_recorded_is_written_through_as_OPEN(
        engine, pair, legs, store, gold_symbols, monkeypatch):
    """A close that did not go through leaves the position OPEN, and that
    is exactly the state a restart must come back to rather than guess
    at."""
    coordinator = engine
    position = sell_one(coordinator, pair)
    assert rest_a_close(coordinator, pair).get('ok')
    coordinator.poll_once()

    def refused(pair_, position_, md=None, **kw):
        return {'ok': False, 'refused': True, 'legs': {},
                'reason': 'futures close in whole contracts'}

    monkeypatch.setattr(coordinator.executor, 'close_position', refused)
    walk_to_the_level(coordinator, pair, gold_symbols,
                      watched_level(coordinator, pair))
    coordinator.poll_once()

    assert position.is_open is True
    assert position.position_id in stored(store)
    assert stored(store)[position.position_id] == pytest.approx(1.0)


# -- and back again -------------------------------------------------------

def test_a_reduced_position_RECOVERS_at_its_reduced_size(engine, pair, legs,
                                                          store, tmp_path,
                                                          gold_symbols):
    """The round trip that matters: part close, restart, and the book
    must come back at the size that was RECORDED, rather than at what
    was first written."""
    coordinator = engine
    position = part_closed(coordinator, pair, gold_symbols)

    fresh = Coordinator(coordinator.config, legs, store=store,
                        status_path=str(tmp_path / 'status2.json'),
                        sleep=lambda s: None)
    fresh.recover()

    back = fresh.book.position(position.position_id)
    assert back is not None, 'the position did not come back at all'
    assert back.is_open
    assert back.quantity == pytest.approx(1.0)
    assert back.leg_a.volume == pytest.approx(position.leg_a.volume)
    assert back.leg_b.volume == pytest.approx(position.leg_b.volume)
