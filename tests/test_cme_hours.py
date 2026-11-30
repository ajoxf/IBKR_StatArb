"""CME hours on the exchange's clock: a pair is quoted only while BOTH
legs trade (each leg's own IBKR tradingHours), entries wait outside the
pair's hours and say why, and a close is never withheld by it."""

from datetime import datetime

import pytest

from ibtrader.coordinator import Coordinator
from ibtrader.session import PairSession, globex_state

HOURS = '20261130:1700-20261201:1600;20261201:1700-20261202:1600'


@pytest.mark.parametrize('when, state', [
    (datetime(2026, 11, 29, 16, 59), 'CLOSED'),    # Sunday before the open
    (datetime(2026, 11, 29, 17, 0), 'OPEN'),       # Sunday 17:00 CT
    (datetime(2026, 12, 1, 15, 59), 'OPEN'),
    (datetime(2026, 12, 1, 16, 30), 'BREAK'),      # the daily break
    (datetime(2026, 12, 1, 17, 0), 'OPEN'),
    (datetime(2026, 12, 4, 16, 0), 'CLOSED'),      # Friday 16:00
    (datetime(2026, 12, 5, 12, 0), 'CLOSED'),      # Saturday
])
def test_globex_week_and_its_daily_break(when, state):
    assert globex_state(when) == state


def _engine(config, pair, legs, at):
    from ibtrader.models import OrderType
    pair.order_type = OrderType.MARKET          # a click records now
    coordinator = Coordinator(config, legs, sleep=lambda s: None)
    coordinator.start()
    for meta in (pair.meta_a, pair.meta_b):
        meta.update(hours=HOURS, time_zone='US/Central', exchange='COMEX')
    coordinator.session_clock.broker_now = lambda: at
    coordinator.poll_once()
    return coordinator


def test_outside_the_pairs_hours_an_entry_waits_and_says_why(config, pair,
                                                             legs):
    co = _engine(config, pair, legs, datetime(2026, 12, 1, 16, 30))
    md = co.market[pair.key]
    assert 'entries wait' in (md['session_closed'] or '')
    answer = co.click(pair.key, 'BUY', md['long_spread'], 1)
    assert not answer.get('ok') and 'entries wait' in answer['reason']
    assert co.book.positions(pair.key) == []


def test_CONTROL_inside_both_legs_hours_it_is_recorded(config, pair, legs):
    co = _engine(config, pair, legs, datetime(2026, 12, 1, 10, 0))
    md = co.market[pair.key]
    assert md['session_closed'] is None
    answer = co.click(pair.key, 'BUY', md['long_spread'], 1)
    assert answer.get('ok') and answer.get('tt')
    assert len(co.book.positions(pair.key)) == 1


def test_a_close_is_never_withheld_outside_the_hours(config, pair, legs):
    co = _engine(config, pair, legs, datetime(2026, 12, 1, 10, 0))
    co.click(pair.key, 'BUY', co.market[pair.key]['long_spread'], 1)
    position = co.book.positions(pair.key)[0]
    co.session_clock.broker_now = lambda: datetime(2026, 12, 5, 12, 0)
    co.poll_once()
    assert co.market[pair.key]['session_closed']
    answer = co.close(pair, position, co.market[pair.key], 'by hand')
    assert answer['ok'] and position.closed_at is not None


def test_the_pairs_hours_are_the_overlap_of_both_legs(pair, config):
    pair.meta_a = {'hours': '20261201:0830-20261201:1300',
                   'time_zone': 'US/Central', 'exchange': 'CBOT'}
    pair.meta_b = {'hours': '20261201:1200-20261201:1600',
                   'time_zone': 'US/Central', 'exchange': 'CME'}
    hours = PairSession(pair, config)
    assert hours.quoted(datetime(2026, 12, 1, 12, 30)) is True
    assert hours.quoted(datetime(2026, 12, 1, 9, 0)) is False   # B shut
    assert hours.quoted(datetime(2026, 12, 1, 14, 0)) is False  # A shut
