"""PHASE 7, end to end, on the engine: an ENTRY signal (both legs spelled
out for TT) -> "Record it" -> the position on the Trading Monitor -> the
Algo's EXIT (the close recorded, an alert kept until acknowledged) ->
the TT fills entered -> Analysis and the Trader report read the trade.
Nothing is sent at any step."""

import pytest

from ibtrader import analysis, report as trade_report
from ibtrader.database import Store

from test_algo_warmup import engine, entry_signal, give_history, stretch


@pytest.fixture
def desk(config, pair, legs, tmp_path):
    give_history(legs)
    # Target at break-even (0% of margin): the Algo's own exit fires as
    # soon as the spread has come back past the costs.
    pair.tp_target_pct_of_margin = 0.0
    coordinator, pair, clock = engine(config, legs, {'warmup_min': 0})
    coordinator.store = Store(str(tmp_path / 'desk.db'))
    coordinator.recorder._next_number = coordinator.store.next_rec_number
    return coordinator, pair, clock


def test_signal_record_exit_alert_and_report(desk, legs):
    coordinator, pair, clock = desk

    # 1. ENTRY: a signal, the orders spelled out for TT - nothing sent,
    #    nothing recorded.
    stretch(coordinator, legs, pair)
    alert = entry_signal(coordinator, pair)
    assert alert is not None and alert['side'] == 'SELL'
    assert 'Place in TT' in alert['tt'] and 'GC1226' in alert['tt']
    assert coordinator.book.positions(pair.key) == []

    # 2. "Record it": both legs at the touch, under REC-1.
    answer = coordinator.record_signal(pair.key, alert['id'])
    assert answer['ok'] and answer['position_id'] == 'REC-1'
    assert 'Recorded — place it in TT' in answer['tt']
    position = coordinator.book.positions(pair.key)[0]
    assert position.source == 'ALGO' and position.entry_slippage is None
    snap = coordinator.snapshot()['pairs'][pair.key]
    assert [p['position_id'] for p in snap['positions']] == ['REC-1']

    # 3. The trader enters the TT fills: slippage is now measured.
    a_touch, b_touch = position.leg_a.price, position.leg_b.price
    coordinator.amend_fill('REC-1', 'a', 'entry', a_touch + 0.10)
    coordinator.amend_fill('REC-1', 'b', 'entry', b_touch)
    assert position.entry_slippage is not None

    # 4. EXIT: the spread comes back; the Algo records the close by
    #    ticket and raises an alert that stays until acknowledged.
    legs['acct_b'].broker.quote('GC1226', 4351.00, 4351.40)
    for _ in range(3):
        clock.now += 5
        coordinator.poll_once()
    assert not position.is_open
    assert position.close_reason.startswith('Algo:')
    exit_alert = coordinator.snapshot()['pairs'][pair.key]['algo_block'][
        'signal_alert']
    assert exit_alert['kind'] == 'EXIT' and 'close it in TT' in \
        exit_alert['tt']
    alerts = coordinator.snapshot()['alerts']
    assert alerts and alerts[-1]['kind'] == 'EXIT'
    assert 'close it in TT' in alerts[-1]['text']
    assert coordinator.ack_alert(alerts[-1]['id'])['ok']
    assert coordinator.snapshot()['alerts'] == []

    # 5. The record: Analysis and the Trader report read the recorded
    #    trade, with its TT fills.
    store = coordinator.store
    rows = store.positions_between(None, None)
    assert [r['position_id'] for r in rows] == ['REC-1']
    assert rows[0]['realized_pnl'] is not None
    fills = store.fills(pair_key=pair.key, ours_only=True)
    assert {f['comment'] for f in fills} >= {'RECORDED · TT fill'}
    body = analysis.report(rows, [], now=clock.now + 10)
    assert body['summary']['closed'] == 1
    page = trade_report.render(body, {pair.key: pair.name}, 7, None,
                               clock.now + 10)
    assert 'REC-1' in page or 'Gold basis' in page


def test_CONTROL_an_ignored_signal_records_nothing(desk, legs):
    coordinator, pair, clock = desk
    stretch(coordinator, legs, pair)
    assert entry_signal(coordinator, pair) is not None
    clock.now += 30
    coordinator.poll_once()
    assert coordinator.book.positions(pair.key) == []
    assert coordinator.snapshot()['alerts'] == []
