"""What survives a restart.

The book lives in memory, and there is no broker book behind it: the
trades are RECORDED, so the database is the only record of what the
trader holds in TT. Without it the book comes back EMPTY and the desk
reads flat while positions are on. Recovery reads the database only.
"""

import pytest

from ibtrader.coordinator import Coordinator
from ibtrader.database import Store
from ibtrader.models import SpreadSide


def engine(config, legs, path, **kwargs):
    coordinator = Coordinator(config, legs, sleep=lambda s: None,
                              store=Store(str(path)), **kwargs)
    coordinator.start()
    coordinator.poll_once()
    return coordinator


def test_an_open_position_comes_back_after_a_restart(config, pair, legs,
                                                     tmp_path):
    db = tmp_path / 'trader.db'
    first = engine(config, legs, db)
    first.config.pairs[pair.key].order_type = \
        type(pair.order_type)('MARKET')
    result = first.click(pair.key, SpreadSide.SELL, None)
    assert result['ok'], result.get('reason')
    was = first.book.positions(pair.key)[0]

    # ... the process stops and starts again.
    second = engine(config, legs, db)

    recovered = second.book.positions(pair.key)
    assert len(recovered) == 1
    position = recovered[0]
    # The SAME position: same id, same fills, same tickets. One that came
    # back under a new id would be an orphan to the reconciler and a
    # ghost to the book.
    assert position.position_id == was.position_id
    assert position.entry_spread == was.entry_spread
    assert position.leg_a.position_tickets == was.leg_a.position_tickets
    assert position.leg_b.position_tickets == was.leg_b.position_tickets
    assert position.recovered is True
    assert second.recovery['recovered'] == 1
    assert second.recovery['unclaimed'] == []


def test_the_recovered_position_stays_open_however_long_it_runs(
        config, pair, legs, tmp_path):
    """Nothing on a restarted desk closes a recorded position by
    itself: many polls later it is still on the book, still open."""
    db = tmp_path / 'trader.db'
    first = engine(config, legs, db)
    first.config.pairs[pair.key].order_type = type(pair.order_type)('MARKET')
    first.click(pair.key, SpreadSide.SELL, None)

    second = engine(config, legs, db)
    for _ in range(6):
        second.poll_once()

    [position] = second.book.positions(pair.key)
    assert position.is_open
    assert position.closed_at is None


def test_a_closed_position_does_not_come_back(config, pair, legs, tmp_path):
    db = tmp_path / 'trader.db'
    first = engine(config, legs, db)
    first.config.pairs[pair.key].order_type = type(pair.order_type)('MARKET')
    first.click(pair.key, SpreadSide.SELL, None)
    position = first.book.positions(pair.key)[0]
    first.executor.close_position(pair, position, first.market[pair.key])
    first.remember(position)

    second = engine(config, legs, db)

    assert second.book.positions(pair.key) == []
    assert second.recovery['recovered'] == 0
    # ...but it is still in the record, with what it made.
    closed = Store(str(db)).closed_positions()
    assert len(closed) == 1
    assert closed[0]['realized_pnl'] is not None


def test_a_position_whose_close_was_refused_comes_back_open(
        config, pair, legs, tmp_path):
    """A close that was not recorded (half of one contract cannot be
    closed) leaves the position OPEN. Coming back closed would leave the
    trade on in TT with the screen reading flat."""
    db = tmp_path / 'trader.db'
    first = engine(config, legs, db)
    first.config.pairs[pair.key].order_type = type(pair.order_type)('MARKET')
    first.click(pair.key, SpreadSide.SELL, None)
    position = first.book.positions(pair.key)[0]

    outcome = first.executor.close_position(pair, position,
                                            first.market[pair.key],
                                            quantity=position.quantity / 2)
    first.remember(position)
    assert not outcome['ok']
    assert 'whole' in outcome['reason']

    second = engine(config, legs, db)
    assert len(second.book.positions(pair.key)) == 1
    assert second.book.positions(pair.key)[0].is_open

    # CONTROL: the whole close is recorded, and it does not come back.
    again = second.book.positions(pair.key)[0]
    assert second.executor.close_position(pair, again,
                                          second.market[pair.key])['ok']
    second.remember(again)
    third = engine(config, legs, db)
    assert third.book.positions(pair.key) == []


def test_recovery_reads_the_database_only_not_the_legs(
        config, pair, legs, tmp_path):
    """A leg whose price feed cannot be read does not make recovery
    incomplete: there is no broker book to compare with."""
    db = tmp_path / 'trader.db'
    first = engine(config, legs, db)
    first.config.pairs[pair.key].order_type = type(pair.order_type)('MARKET')
    first.click(pair.key, SpreadSide.SELL, None)

    legs['acct_a'].positions = lambda symbol=None: None
    second = engine(config, legs, db)
    assert second.recovery['complete'] is True
    assert second.recovery['error'] is None
    assert second.recovery['recovered'] == 1


def test_a_broken_database_is_said_out_loud_and_nothing_is_closed(
        config, pair, legs, tmp_path):
    db = tmp_path / 'trader.db'
    with open(db, 'wb') as f:
        f.write(b'this is not a database')

    with pytest.raises(Exception):
        # The Store itself refuses to pretend — the caller sees it.
        Store(str(db))

    # And a coordinator with no store at all says its recovery is
    # incomplete, in words.
    coordinator = Coordinator(config, legs, sleep=lambda s: None)
    coordinator.start()
    assert coordinator.recovery['complete'] is False
    assert 'no database' in coordinator.recovery['error']
