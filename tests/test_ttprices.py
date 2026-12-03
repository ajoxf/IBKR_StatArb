"""Stage 1 of TT prices: each IBKR leg's TT twin, matched in words and
priced beside IBKR's. A reading only - nothing decides on it - and,
like the rest of the desk, no order path (tests/test_no_order_path.py
holds the bridge to that too).
"""

import time

import pytest

from ibtrader import ttmatch
from ibtrader.ttprices import TTPrices
from tests.fake_ttbridge import FakeTTBridge

CL = {'exchange': 'NYMEX', 'trading_class': 'CL', 'symbol': 'CL',
      'local_symbol': 'CLG7', 'contract_month': '202702',
      'last_trade_date': '20270120'}


# -- the match --------------------------------------------------------------

def test_an_ibkr_contract_is_asked_of_tt_by_market_product_and_month():
    assert ttmatch.tt_request(CL) == {
        'market': 'CME', 'product': 'CL', 'type': 'FUT',
        'alias': 'CL Feb27', 'month': '202702'}


def test_without_ibkrs_month_the_local_symbol_and_last_trade_give_it():
    meta = dict(CL, contract_month=None)
    assert ttmatch.contract_month(meta) == '202702'
    # CLF7 (Jan 2027) last trades in December 2026 - the year before.
    meta = dict(CL, contract_month=None, local_symbol='CLF7',
                last_trade_date='20261218')
    assert ttmatch.contract_month(meta) == '202701'


def test_ice_brent_is_brn_in_tt_and_cbot_is_cme():
    brent = {'exchange': 'IPE', 'trading_class': 'COIL',
             'contract_month': '202703'}
    assert ttmatch.tt_request(brent)['market'] == 'ICE_L'
    assert ttmatch.tt_request(brent)['alias'] == 'BRN Mar27'
    corn = {'exchange': 'CBOT', 'trading_class': 'ZC',
            'contract_month': '202703'}
    assert ttmatch.tt_request(corn)['market'] == 'CME'


def test_a_contract_with_no_tt_twin_says_why_in_words():
    lme = {'exchange': 'LMEOTC', 'trading_class': 'CA',
           'contract_month': '202703'}
    assert 'OTC' in ttmatch.tt_request(lme)['error']
    unknown = dict(CL, exchange='SGX')
    assert 'SGX' in ttmatch.tt_request(unknown)['error']
    assert 'month' in ttmatch.tt_request(
        {'exchange': 'NYMEX', 'trading_class': 'CL'})['error']


# -- the bridge -------------------------------------------------------------

def _wait(check, timeout=5.0):
    end = time.time() + timeout
    while time.time() < end:
        value = check()
        if value:
            return value
        time.sleep(0.02)
    return check()


@pytest.fixture
def bridge():
    fake = FakeTTBridge({'CL Feb27': (85.76, 85.79)})
    yield fake
    fake.stop()


def test_a_matched_leg_reads_tts_bid_and_ask(bridge):
    tt = TTPrices(port=bridge.port, reconnect_max_sec=0.2)
    try:
        tt.want(1001, CL)
        quote = _wait(lambda: (tt.quote(1001) or {}).get('state') == 'LIVE'
                      and tt.quote(1001))
        assert quote['state'] == 'LIVE', tt.quote(1001)
        assert (quote['bid'], quote['ask']) == (85.76, 85.79)
        assert quote['alias'] == 'CL Feb27' and quote['market'] == 'CME'
        # want() is idempotent: one subscribe, however often it is asked.
        tt.want(1001, CL)
        tt.want(1001, CL)
        subs = [m for m in bridge.received if m.get('op') == 'subscribe']
        assert len(subs) == 1
        assert not any(m.get('op') not in ('subscribe', 'unsubscribe')
                       for m in bridge.received)
    finally:
        tt.stop()


def test_a_contract_tt_does_not_have_says_so_in_tts_words(bridge):
    tt = TTPrices(port=bridge.port, reconnect_max_sec=0.2)
    try:
        tt.want(1002, dict(CL, contract_month='203912'))
        quote = _wait(lambda: (tt.quote(1002) or {}).get('state') ==
                      'NO_SUCH_CONTRACT' and tt.quote(1002))
        assert quote['state'] == 'NO_SUCH_CONTRACT', tt.quote(1002)
        assert 'NotFound CL Dec39' in quote['text']
        assert quote['bid'] is None
    finally:
        tt.stop()


def test_no_bridge_running_is_no_session_and_says_where_it_looked():
    tt = TTPrices(port=1, reconnect_max_sec=0.2)
    try:
        tt.want(1001, CL)
        quote = tt.quote(1001)
        assert quote['state'] == 'NO_SESSION'
        assert 'not running on 127.0.0.1:1' in quote['text']
        assert quote['bid'] is None and quote['ask'] is None
    finally:
        tt.stop()


def test_tt_down_behind_the_bridge_is_said_in_its_words():
    fake = FakeTTBridge({'CL Feb27': (85.76, 85.79)}, up=False)
    tt = TTPrices(port=fake.port, reconnect_max_sec=0.2)
    try:
        tt.want(1001, CL)
        quote = _wait(lambda: 'not logged in' in
                      (tt.quote(1001) or {}).get('text', '') and
                      tt.quote(1001))
        assert quote['state'] == 'NO_SESSION'
        assert quote['text'] == 'TT: not logged in'
    finally:
        tt.stop()
        fake.stop()


def test_a_bridge_on_another_protocol_version_is_refused_not_read():
    tt = TTPrices(start=False)
    tt.want(1001, CL)
    tt.handle('{"type": "hello", "version": 2}')
    tt.handle('{"type": "status", "state": "UP"}')
    tt.handle('{"type": "instrument", "key": "1001", "found": true}')
    tt.handle('{"type": "price", "key": "1001", "bid": 1, "ask": 2}')
    quote = tt.quote(1001)
    assert quote['state'] == 'NO_SESSION' and 'version 2' in quote['text']
    # CONTROL: the same lines from a version-1 bridge are read.
    tt = TTPrices(start=False)
    tt.want(1001, CL)
    tt.handle('{"type": "hello", "version": 1}')
    tt.handle('{"type": "status", "state": "UP"}')
    tt.handle('{"type": "instrument", "key": "1001", "found": true}')
    tt.handle('{"type": "price", "key": "1001", "bid": 1, "ask": 2}')
    assert tt.quote(1001)['state'] == 'LIVE'


def test_an_unmatched_leg_asks_tt_nothing():
    tt = TTPrices(start=False)
    sent = []
    tt._send = sent.append
    request = tt.want(7, {'exchange': 'LMEOTC', 'trading_class': 'CA',
                          'contract_month': '202703'})
    assert 'error' in request and sent == []
    assert tt.quote(7)['state'] == 'UNMATCHED'
    # CONTROL: a matched leg is asked for.
    tt.want(8, CL)
    assert sent and sent[0]['op'] == 'subscribe'


def test_a_half_price_is_empty_never_live():
    tt = TTPrices(start=False)
    tt.want(1001, CL)
    tt.handle('{"type": "hello", "version": 1}')
    tt.handle('{"type": "status", "state": "UP"}')
    tt.handle('{"type": "instrument", "key": "1001", "found": true}')
    tt.handle('{"type": "price", "key": "1001", "bid": 85.7, "ask": null}')
    assert tt.quote(1001)['state'] == 'EMPTY'
    assert tt.quote(1001)['ask'] is None


# -- the desk ---------------------------------------------------------------

def test_with_tt_prices_off_the_desk_asks_the_bridge_nothing(config, legs,
                                                            tmp_path):
    from ibtrader.coordinator import Coordinator
    config.settings['TT_PRICES'] = 'OFF'
    coordinator = Coordinator(config, legs,
                              status_path=str(tmp_path / 's.json'),
                              sleep=lambda s: None)
    assert coordinator.tt is None
    assert coordinator._tt_leg('1001', CL) is None


def test_CONTROL_with_tt_prices_on_compare_each_leg_carries_its_twin(
        config, legs, tmp_path):
    from ibtrader.coordinator import Coordinator
    fake = FakeTTBridge({'CL Feb27': (85.76, 85.79)})
    config.settings['TT_PRICES'] = 'COMPARE'
    config.settings['TT_BRIDGE_PORT'] = fake.port
    coordinator = Coordinator(config, legs,
                              status_path=str(tmp_path / 's.json'),
                              sleep=lambda s: None)
    try:
        assert coordinator.tt is not None
        quote = _wait(lambda: (coordinator._tt_leg('1001', CL) or {})
                      .get('state') == 'LIVE' and
                      coordinator._tt_leg('1001', CL))
        assert quote['state'] == 'LIVE' and quote['bid'] == 85.76
    finally:
        coordinator.tt.stop()
        fake.stop()
