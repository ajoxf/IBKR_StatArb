"""A TT spread's name read as the two legs of a pair: which product is
bought (leg B), which month, and the contracts IBKR lists for them."""

import json

import pytest

from ibtrader import ttnames
from ibtrader.simfeed import SimFeed
from ibtrader.webapp import create_app


@pytest.mark.parametrize('text, kind, b, a', [
    # The four ladders on the trader's TT screen.
    ('CL Feb27 - BZ Feb27 Inter-Product', 'inter',
     ('CL', '202702'), ('BZ', '202702')),
    ('Feb27 RB-BZ Crack', 'crack', ('RB', '202702'), ('BZ', '202702')),
    ('Feb27 RB-CL Crack', 'crack', ('RB', '202702'), ('CL', '202702')),
    ('Jan27 HO-CL Crack', 'crack', ('HO', '202701'), ('CL', '202701')),
    # As TT's window title shows it, with the account after a bar.
    ('Jan27 HO-CL Crack | ACCOUNT1', 'crack',
     ('HO', '202701'), ('CL', '202701')),
    ('  feb27  rb - cl  crack ', 'crack', ('RB', '202702'), ('CL', '202702')),
    ('CL Feb27-Mar27', 'calendar', ('CL', '202702'), ('CL', '202703')),
    ('CL Feb27 - BZ Mar27', 'inter', ('CL', '202702'), ('BZ', '202703')),
])
def test_a_tt_name_says_which_leg_is_bought_and_the_month(text, kind, b, a):
    read = ttnames.parse(text)
    assert read['kind'] == kind
    assert (read['b']['code'], read['b']['month']) == b
    assert (read['a']['code'], read['a']['month']) == a


@pytest.mark.parametrize('text', ['', 'crude', 'RB-CL Crack', 'Feb RB-CL'])
def test_a_name_it_cannot_read_is_said_in_words(text):
    read = ttnames.parse(text)
    assert 'b' not in read
    assert 'Feb27 RB-CL Crack' in read['error']


def test_the_month_is_matched_on_ibkrs_contract_month():
    rows = [{'local_symbol': 'CLF7', 'contract_month': '202701'},
            {'local_symbol': 'CLG7', 'contract_month': '202702'}]
    assert ttnames.pick(rows, '202702')['local_symbol'] == 'CLG7'
    assert ttnames.pick(rows, '202703') is None


def test_a_row_without_a_contract_month_is_matched_on_its_symbol():
    rows = [{'local_symbol': 'CLG6'}, {'local_symbol': 'CLG7'}]
    assert ttnames.pick(rows, '202702')['local_symbol'] == 'CLG7'
    # CONTROL: a row that HAS a contract month is never read off its
    # symbol - IBKR's month is the one that counts.
    rows = [{'local_symbol': 'CLG7', 'contract_month': '202612'}]
    assert ttnames.pick(rows, '202702') is None


@pytest.fixture
def client(tmp_path):
    path = tmp_path / 'config.json'
    path.write_text(json.dumps({'accounts': {'sim': {'exchange': 'SIM'}},
                                'pairs': {}, 'settings': {}}))
    app = create_app(str(tmp_path / 's.json'), str(tmp_path / 'c.jsonl'),
                     str(tmp_path / 'r.json'), str(path))
    feed = SimFeed()
    app.config.update(TESTING=True, FEED_FACTORY=lambda account: feed)
    test = app.test_client()
    test.feed = feed
    return test


def months_of(feed, code):
    return sorted(c['contract_month'] for c in feed.contracts.values()
                  if c['code'] == code)


def label(month):
    return list(ttnames.MONTHS)[int(month[4:]) - 1].title() + month[2:4]


def test_a_crack_fills_both_legs_from_ibkr(client):
    month = months_of(client.feed, 'RB')[1]
    body = client.get('/api/tt_spread?q=' + label(month) +
                      ' RB-CL Crack').get_json()
    assert body['ok'], body
    assert body['b']['code'] == 'RB' and body['a']['code'] == 'CL'
    assert body['b']['contract_month'] == month == body['a']['contract_month']
    assert body['b']['con_id'] and body['a']['con_id']
    assert body['b']['multiplier'] and body['b']['trading_class'] == 'RB'
    # The pair check takes the two contracts as they came back.
    check = client.post('/api/pair_check', json={
        'a': body['a']['con_id'], 'b': body['b']['con_id']}).get_json()
    assert check['legs']['b']['local_symbol'] == body['b']['local_symbol']


def test_an_inter_product_puts_the_first_product_on_b(client):
    month = months_of(client.feed, 'CL')[0]
    body = client.get('/api/tt_spread?q=CL ' + label(month) + ' - BZ ' +
                      label(month)).get_json()
    assert body['ok'], body
    assert body['b']['code'] == 'CL' and body['a']['code'] == 'BZ'


def test_a_month_ibkr_does_not_list_is_said_in_words(client):
    body = client.get('/api/tt_spread?q=Feb39 RB-CL Crack')
    assert body.status_code == 404
    assert body.get_json()['error'] == 'IBKR lists no RB contract for Feb39'


def test_an_unknown_product_is_said_in_words(client):
    body = client.get('/api/tt_spread?q=Feb27 XX-CL Crack')
    assert body.status_code == 404
    assert 'XX is not a product' in body.get_json()['error']


def test_an_unreadable_name_is_refused_before_ibkr_is_asked(client):
    body = client.get('/api/tt_spread?q=crude please')
    assert body.status_code == 400
    assert 'could not read' in body.get_json()['error']


def test_coffee_is_in_the_picker_from_ice_and_nymex(client):
    from ibtrader import catalogue
    found = {p['code']: p for p in client.get(
        '/api/catalogue?q=coffee').get_json()['products']}
    assert found['KC']['exchange'] == 'NYBOT'      # ICE Futures US
    assert found['KT']['exchange'] == 'NYMEX'
    # A coffee calendar is a recognised spread, margined on Orient's
    # spread rate; ICE against NYMEX has no credit across exchanges.
    assert catalogue.recognised_spread('KC', 'KC')['basis'] == 'SPREAD_RATE'
    assert catalogue.recognised_spread('KT', 'KC')['basis'] == 'OUTRIGHT'


def test_a_coffee_calendar_fills_from_its_tt_name(client):
    front, back = months_of(client.feed, 'KC')[:2]
    body = client.get('/api/tt_spread?q=KC ' + label(front) + '-' +
                      label(back)).get_json()
    assert body['ok'], body
    assert body['b']['contract_month'] == front     # front month bought
    assert body['a']['contract_month'] == back
    assert body['b']['code'] == body['a']['code'] == 'KC'


@pytest.mark.parametrize('query, code, exchange', [
    ('kansas', 'KE', 'CBOT'), ('live cattle', 'LE', 'CME'),
    ('feeder', 'GF', 'CME'), ('hogs', 'HE', 'CME'),
    ('aluminum', 'ALI', 'COMEX'), ('micro copper', 'MHG', 'COMEX')])
def test_wheat_livestock_and_base_metals_are_in_the_picker(
        client, query, code, exchange):
    found = {p['code']: p for p in client.get(
        '/api/catalogue?q=' + query).get_json()['products']}
    assert found[code]['exchange'] == exchange
    body = client.get('/api/contracts?symbol=' + code).get_json()
    assert body['ok'] and body['months'], body


def test_kc_minus_chicago_wheat_puts_kc_on_the_bought_leg(client):
    from ibtrader import catalogue
    row = catalogue.recognised_spread('KE', 'ZW')
    assert row['leg_b'] == 'KE' and row['ratio'] == (1, 1)
    month = months_of(client.feed, 'KE')[0]
    body = client.get('/api/tt_spread?q=KE ' + label(month) + ' - ZW ' +
                      label(month)).get_json()
    assert body['ok'], body
    assert body['b']['code'] == 'KE' and body['a']['code'] == 'ZW'


def test_micro_copper_is_known_as_a_tenth_of_hg():
    from ibtrader import catalogue
    assert catalogue.full_size_of('MHG') == 'HG'
    # CONTROL: the full size is its own.
    assert catalogue.full_size_of('HG') == 'HG'


@pytest.mark.parametrize('code', ['CA', 'AH', 'ZSLME', 'PB', 'NI', 'SNLME'])
def test_lme_metals_come_from_ibkrs_otc_book(client, code):
    found = {p['code']: p for p in client.get(
        '/api/catalogue?q=lme').get_json()['products']}
    assert found[code]['exchange'] == 'LMEOTC'
    assert 'IBKR OTC' in found[code]['name']     # never passed off as LME
    body = client.get('/api/contracts?symbol=' + code).get_json()
    assert body['ok'] and body['months'], body


def test_lme_zinc_is_not_soybeans():
    from ibtrader import catalogue
    assert catalogue.product('ZSLME')['exchange'] == 'LMEOTC'
    # CONTROL: ZS is still CBOT soybeans.
    assert catalogue.product('ZS')['exchange'] == 'CBOT'


def test_comex_minus_lme_copper_is_quoted_in_dollars_a_tonne(client):
    from ibtrader import catalogue
    row = catalogue.recognised_spread('HG', 'CA')
    assert row['leg_b'] == 'HG' and row['basis'] == 'OUTRIGHT'
    assert row['quote_scale'] == {'HG': 2204.62}
    hg = [c for c in client.feed.contracts.values() if c['code'] == 'HG'][0]
    ca = [c for c in client.feed.contracts.values() if c['code'] == 'CA'][0]
    body = client.post('/api/pair_check', json={
        'a': ca['con_id'], 'b': hg['con_id']}).get_json()
    assert body['quote_scale']['b'] == 2204.62
    assert body['quote_scale']['a'] == 1.0
    assert body['quote_scale']['unit'] == '$/t'


@pytest.mark.parametrize('code', ['HH', 'NN', 'MNG'])
def test_cash_settled_henry_hub_is_in_the_picker(client, code):
    found = {p['code']: p for p in client.get(
        '/api/catalogue?q=henry hub').get_json()['products']}
    assert found[code]['exchange'] == 'NYMEX'
    assert 'cash-settled' in found[code]['name']
    body = client.get('/api/contracts?symbol=' + code).get_json()
    assert body['ok'] and body['months'], body


def test_a_henry_hub_calendar_is_a_recognised_spread(client):
    from ibtrader import catalogue
    assert catalogue.recognised_spread('HH', 'HH')['basis'] == 'SPREAD_RATE'
    front, back = sorted(c['contract_month'] for c in
                         client.feed.contracts.values()
                         if c['code'] == 'HH')[:2]
    body = client.get('/api/tt_spread?q=HH ' + label(front) + '-' +
                      label(back)).get_json()
    assert body['ok'], body
    assert body['b']['contract_month'] == front


def test_the_small_henry_hub_contracts_are_sized_against_hh():
    from ibtrader import catalogue
    assert catalogue.micro_against_full('NN', 'HH') == ('NN', 'HH')
    assert catalogue.micro_against_full('HH', 'MNG') == ('MNG', 'HH')
    # CONTROL: two HH months are not a micro against a full size.
    assert catalogue.micro_against_full('HH', 'HH') is None
