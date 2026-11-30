"""SIGNALS mode: the Algo signals, the trader trades.

What the trader is told - an entry the Algo would take, or THEIR
position reaching its exit - carries an id so the desk and Telegram
each say it once. Nothing is sent - SIGNALS is the only mode. An
entry is recorded only when the trader says so ("Record it"); an exit
RECORDS the close of their position and says it for TT.
"""

from ibtrader import algodesk
from ibtrader.database import Store
from ibtrader.models import OrderType, SpreadSide

from tests.test_algo_desk import QUIET, block, engine, give_history, \
    nothing_sent

PARAMS = {'algo_qty': 0.5}


def test_an_entry_says_the_trade_it_would_take():
    alert = algodesk.signal_alert(
        {'action': 'ENTER', 'side': 'SELL', 'spread': 13.805, 'z': 1.523},
        [], PARAMS, 100.0)
    assert alert['kind'] == 'ENTRY' and alert['side'] == 'SELL'
    assert alert['text'] == 'H to L — SELL 0.5 @ 13.8050 (z +1.52)'


def test_an_exit_is_about_the_traders_own_position():
    alert = algodesk.signal_alert(
        {'action': 'EXIT', 'side': 'BUY', 'spread': 12.7271,
         'reason': 'STOP_LOSS', 'position_id': 'P1', 'net_pnl': -3.9},
        [{'position_id': 'P1', 'quantity': 2.0}], PARAMS, 100.0)
    assert alert['kind'] == 'EXIT' and alert['position_id'] == 'P1'
    assert 'close your BUY 2 at 12.7271' in alert['text']
    assert alert['text'].endswith('(net -3.90)')


def test_an_unmeasured_price_is_a_dash_not_zero():
    alert = algodesk.signal_alert({'action': 'ENTER', 'side': 'BUY'}, [],
                                  PARAMS, 100.0)
    assert alert['text'] == 'L to H — BUY 0.5 @ — (z —)'


def test_each_alert_has_its_own_id_even_in_the_same_second():
    first = algodesk.signal_alert({'action': 'ENTER', 'side': 'SELL'}, [],
                                  PARAMS, 100.0)
    second = algodesk.signal_alert({'action': 'ENTER', 'side': 'SELL'}, [],
                                   PARAMS, 100.0, first)
    assert first['id'] != second['id']


def test_signals_mode_tells_the_trader_and_sends_nothing(config, pair, legs,
                                                         tmp_path):
    give_history(legs)
    pair.algo_params = dict(QUIET)
    coordinator = engine(config, legs, store=Store(str(tmp_path / 't.db')))
    coordinator.set_algo(pair.key, 'ALGO')
    coordinator.poll_once()
    assert block(coordinator, pair)['signal_alert'] is None    # at the mean
    legs['acct_b'].broker.quote('GC1226', 4352.00, 4352.10)
    coordinator.poll_once()
    alert = block(coordinator, pair)['signal_alert']
    assert alert['kind'] == 'ENTRY' and alert['side'] == 'SELL'
    assert alert['text'].startswith('H to L — SELL')
    assert nothing_sent(legs)
    assert coordinator.book.positions(pair.key) == []


def test_the_CONTROL_record_it_records_the_signal_once(config, pair, legs,
                                                       tmp_path):
    """The trader's "Record it" on the entry alert: the trade it spelled
    out - its side and armed quantity - recorded at the touch, owned by
    the Algo. Only the alert in front of them, and only once."""
    give_history(legs)
    pair.algo_params = dict(QUIET)
    coordinator = engine(config, legs, store=Store(str(tmp_path / 't.db')))
    coordinator.set_algo(pair.key, 'ALGO')
    coordinator.poll_once()
    # Nothing to record at the mean.
    assert coordinator.record_signal(pair.key)['ok'] is False
    legs['acct_b'].broker.quote('GC1226', 4352.00, 4352.10)
    coordinator.poll_once()
    alert = block(coordinator, pair)['signal_alert']
    assert alert['kind'] == 'ENTRY' and alert['recorded'] is None
    assert alert['tt'] and alert['quantity'] == QUIET.get('algo_qty', 1.0)
    stale = coordinator.record_signal(pair.key, 'not-' + alert['id'])
    assert stale['ok'] is False and 'replaced' in stale['reason']
    assert coordinator.book.positions(pair.key) == []
    answer = coordinator.record_signal(pair.key, alert['id'])
    assert answer['ok'], answer
    [position] = coordinator.book.positions(pair.key)
    assert position.position_id == answer['position_id']
    assert position.side == SpreadSide.SELL
    assert position.quantity == alert['quantity']
    assert position.position_id in coordinator.algos.owned(pair.key)
    assert block(coordinator, pair)['signal_alert']['recorded'] == \
        position.position_id
    again = coordinator.record_signal(pair.key, alert['id'])
    assert again['ok'] is False and 'already recorded' in again['reason']
    assert len(coordinator.book.positions(pair.key)) == 1
    assert nothing_sent(legs)


def test_your_position_reaching_its_target_is_told(config, pair, legs,
                                                   tmp_path):
    give_history(legs)
    pair.algo_params = dict(QUIET)
    pair.tp_target_pct_of_margin = 0.0
    coordinator = engine(config, legs, store=Store(str(tmp_path / 't.db')))
    pair.order_type = OrderType.MARKET
    md = coordinator.market[pair.key]
    assert coordinator.click(pair.key, SpreadSide.BUY,
                             md['long_spread']).get('ok')
    [held] = coordinator.book.positions(pair.key)
    coordinator.set_algo(pair.key, 'ALGO')
    coordinator.poll_once()
    legs['acct_b'].broker.quote('GC1226', 4352.00, 4352.40)
    coordinator.poll_once()
    alert = block(coordinator, pair)['signal_alert']
    assert alert['kind'] == 'EXIT'
    assert alert['position_id'] == held.position_id
    assert 'close your BUY' in alert['text']
    # Told AND recorded: the close is on the book, by its ticket, and
    # the alert carries what to enter in TT. Nothing was sent.
    assert not held.is_open
    assert alert['tt']
    assert nothing_sent(legs)
