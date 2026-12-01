"""Telegram set from the Exchanges page: the bot token and the allowed
user ids go to .env (never shown back, never logged), saving starts the
bot, and Send test reaches each allowed user. Controls: a malformed
token and a non-numeric id are refused, and nothing is written."""

import json
import logging
import time

import pytest

from ibtrader.webapp import create_app

TOKEN = '123456789:' + 'A' * 35


class SlowFakeAPI:
    """Telegram, answering at once - but not spinning on getUpdates."""

    def __init__(self):
        self.calls = []

    def call(self, method, **params):
        self.calls.append((method, params))
        if method == 'getUpdates':
            time.sleep(0.05)
            return []
        if method == 'getMe':
            return {'username': 'nexus_test_bot'}
        return {'message_id': len(self.calls)}


@pytest.fixture
def desk(tmp_path, monkeypatch):
    monkeypatch.delenv('TELEGRAM_BOT_TOKEN', raising=False)
    monkeypatch.delenv('TELEGRAM_ALLOWED_USERS', raising=False)
    path = tmp_path / 'config.json'
    path.write_text(json.dumps({'accounts': {}, 'pairs': {}}))
    app = create_app(str(tmp_path / 's.json'), str(tmp_path / 'c.jsonl'),
                     str(tmp_path / 'r.json'), str(path))
    api = SlowFakeAPI()
    app.config.update(TESTING=True, TELEGRAM_API_FACTORY=lambda token: api)
    client = app.test_client()
    client.env = tmp_path / '.env'
    client.api = api
    client.app = app
    return client


def test_saving_writes_env_starts_the_bot_and_never_shows_the_token(
        desk, caplog):
    assert desk.get('/api/telegram').get_json()['running'] is False
    with caplog.at_level(logging.INFO):
        body = desk.post('/api/telegram', json={
            'token': TOKEN, 'users': '111, 222'}).get_json()
    assert body['ok'] and body['running'] and body['token_set']
    assert body['users'] == [111, 222]
    assert body['username'] == 'nexus_test_bot'
    env = desk.env.read_text()
    assert f'TELEGRAM_BOT_TOKEN="{TOKEN}"' in env
    assert 'TELEGRAM_ALLOWED_USERS="111,222"' in env
    # Never shown back, never logged.
    assert TOKEN not in json.dumps(desk.get('/api/telegram').get_json())
    assert TOKEN not in caplog.text


def test_send_test_reaches_each_allowed_user(desk):
    desk.post('/api/telegram', json={'token': TOKEN, 'users': '111 222'})
    body = desk.post('/api/telegram/test').get_json()
    assert body['ok'] and body['sent'] == [111, 222]
    sent = [p['chat_id'] for m, p in desk.api.calls if m == 'sendMessage']
    assert sorted(sent) == [111, 222]


def test_CONTROL_send_test_with_no_bot_says_why(desk):
    body = desk.post('/api/telegram/test').get_json()
    assert not body['ok'] and 'no bot is running' in body['error']


@pytest.mark.parametrize('payload, words', [
    ({'token': 'not-a-token', 'users': '1'}, 'not a bot token'),
    ({'token': TOKEN, 'users': '111, me'}, 'a Telegram user id is a number'),
])
def test_CONTROL_a_bad_token_or_id_is_refused_and_nothing_written(
        desk, payload, words):
    body = desk.post('/api/telegram', json=payload).get_json()
    assert not body['ok'] and words in body['error']
    assert not desk.env.exists() or 'TELEGRAM' not in desk.env.read_text()
    assert desk.app.config.get('TELEGRAM_BOT') is None


def test_changing_the_users_applies_to_the_running_bot(desk):
    desk.post('/api/telegram', json={'token': TOKEN, 'users': '111'})
    body = desk.post('/api/telegram', json={'users': '333'}).get_json()
    assert body['users'] == [333]
    assert desk.app.config['TELEGRAM_BOT'].allowed == {333}
    assert 'apply now' in body['note']
