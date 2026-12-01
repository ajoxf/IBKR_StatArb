"""The Slippage tab's journal check, at EVERY hour of the day. Recorded
fills are stamped in UTC; W3 shifted the window by an MT5 broker's clock,
which on this desk moved it off today's fills for part of every day - and
failed the start-up tests at those hours (seen at 13:33 UTC). The
control: a fill from before the session is not counted."""

import json
import sqlite3

import pytest

from ibtrader import webapp as webapp_module
from ibtrader.database import Store
from ibtrader.webapp import create_app

DAY = 86400


def _fill(db_path, deal, at):
    with sqlite3.connect(db_path) as c:
        c.execute(
            """INSERT INTO fills (deal_id, account, order_id,
               position_ticket, symbol, side, entry, order_type, volume,
               price, commission, swap, profit, fee, broker_time_ms,
               server_offset_s, seen_at, magic, is_ours, comment, pair_key,
               leg) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (deal, 'ibkr', 'REC-1', None, '1', 'buy', 'open', 'recorded',
             1.0, 70.0, None, 0.0, None, None, int(at * 1000), 0, at, None,
             1, 'RECORDED · touch', 'K', 'A'))


@pytest.mark.parametrize('hour', range(24))
def test_a_fill_recorded_a_minute_ago_is_in_the_journal_check(
        tmp_path, monkeypatch, hour):
    now = 1_800_000_000 - (1_800_000_000 % DAY) + hour * 3600 + 1800
    db = str(tmp_path / 'desk.db')
    Store(db)
    _fill(db, 'now', now - 60)
    _fill(db, 'old', now - 2 * DAY)                       # CONTROL
    status = tmp_path / 's.json'
    status.write_text(json.dumps({'broker_clock': {'offset_sec': -21600},
                                  'pairs': {}, 'accounts': {}}))
    config = tmp_path / 'config.json'
    config.write_text(json.dumps({'accounts': {}, 'pairs': {}}))
    app = create_app(str(status), str(tmp_path / 'c.jsonl'),
                     str(tmp_path / 'r.json'), str(config), db)
    app.config.update(TESTING=True)
    monkeypatch.setattr(webapp_module.time, 'time', lambda: now)
    body = app.test_client().get('/api/slippage').get_json()
    assert body['journal']['fills'] == 1, (hour, body['window'])
