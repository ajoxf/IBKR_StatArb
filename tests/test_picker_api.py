"""The pair picker's web endpoints, on the simulator: catalogue search,
every listed month from the source, the Pair check, and a save that is
refused while the check refuses it."""

import json

import pytest

from ibtrader import config as cfg
from ibtrader.simfeed import SimFeed
from ibtrader.webapp import create_app


@pytest.fixture
def client(tmp_path):
    path = tmp_path / 'config.json'
    path.write_text(json.dumps({'accounts': {'sim': {'exchange': 'SIM'}},
                                'pairs': {}, 'settings': {
                                    'COMMISSION_PER_LOT_A': 2.5,
                                    'COMMISSION_PER_LOT_B': 2.5}}))
    app = create_app(str(tmp_path / 's.json'), str(tmp_path / 'c.jsonl'),
                     str(tmp_path / 'r.json'), str(path))
    feed = SimFeed()
    app.config.update(TESTING=True, FEED_FACTORY=lambda account: feed)
    test = app.test_client()
    test.config_path = str(path)
    test.feed = feed
    return test


def first(feed, code):
    return [c for c in feed.contracts.values() if c['code'] == code]


def test_the_catalogue_finds_gold_by_name_code_and_exchange(client):
    for query in ('gold', 'GC', 'COMEX'):
        codes = [p['code'] for p in client.get(
            f'/api/catalogue?q={query}').get_json()['products']]
        assert 'GC' in codes, query


def test_months_come_from_the_source_sorted_with_the_liquid_one_marked(
        client):
    body = client.get('/api/contracts?symbol=GC').get_json()
    assert body['ok']
    months = body['months']
    dates = [m['last_trade_date'] for m in months]
    assert dates == sorted(dates)
    assert sum(1 for m in months if m['liquid']) == 1
    assert all(m['con_id'] and m['trading_class'] == 'GC' for m in months)
    assert months[0]['volume'] is not None


def test_the_pair_check_answers_with_its_ratios(client):
    gc = first(client.feed, 'GC')[0]['con_id']
    si = first(client.feed, 'SI')[0]['con_id']
    body = client.post('/api/pair_check', json={'a': si, 'b': gc}).get_json()
    assert body['ok'] and body['passes']
    assert body['legs']['b']['local_symbol'].startswith('GC')
    assert body['ratios'] and body['worth']['round_trip'] is not None


def test_a_save_uses_the_chosen_ratio_and_lands_in_the_config(client):
    gc = first(client.feed, 'GC')[0]['con_id']
    si = first(client.feed, 'SI')[0]['con_id']
    body = client.post('/api/pairs/build', json={
        'a': si, 'b': gc, 'lots_a': 2, 'lots_b': 5,
        'name': 'Gold / Silver'}).get_json()
    assert body['ok'], body
    saved = cfg.load_raw(client.config_path)['pairs'][f'{si}|{gc}']
    assert saved['hedge_ratio'] == pytest.approx(2 * 5000 / (5 * 100))
    assert (saved['clip_lots_a'], saved['clip_lots_b']) == (2.0, 5.0)
    assert saved['leg_a']['symbol'] == str(si)
    # CONTROL: saving it twice is refused, in words.
    again = client.post('/api/pairs/build', json={
        'a': si, 'b': gc, 'lots_a': 2, 'lots_b': 5}).get_json()
    assert not again['ok'] and 'already a pair' in again['error']


def test_a_pair_the_check_refuses_is_not_saved(client):
    gc = first(client.feed, 'GC')[0]['con_id']
    si = first(client.feed, 'SI')[0]['con_id']
    client.feed.contracts[si]['currency'] = 'EUR'
    body = client.post('/api/pairs/build', json={
        'a': si, 'b': gc, 'lots_a': 1, 'lots_b': 1}).get_json()
    assert not body['ok'] and 'cannot be priced' in body['error']
    assert cfg.load_raw(client.config_path)['pairs'] == {}


def test_find_pairs_ranks_every_two_and_greys_what_does_not_pay(client):
    basket = [first(client.feed, code)[0]['con_id']
              for code in ('GC', 'SI', 'HG', 'PL')]
    body = client.post('/api/find_pairs', json={'con_ids': basket,
                                                'days': 10}).get_json()
    assert body['ok'] and body['legs'] == 4
    assert len(body['rows']) == 6                     # 4 choose 2
    assert 'not a promise' in body['say']
    for row in body['rows']:
        assert row['a']['con_id'] in basket and row['b']['con_id'] in basket
        if row['clears'] is False:
            assert 'does not clear' in row['note']
    # A second run reads the history from disk.
    again = client.post('/api/find_pairs', json={'con_ids': basket,
                                                 'days': 10}).get_json()
    assert again['cached'] == 4
    # CONTROL: a basket of one is refused in words.
    one = client.post('/api/find_pairs', json={'con_ids': basket[:1]})
    assert one.status_code == 400 and 'at least two' in one.get_json()[
        'error']


def test_a_pair_that_does_not_clear_its_costs_is_kept_and_said():
    from ibtrader import pairfinder
    from ibtrader.legs import LocalLeg
    feed = SimFeed(vol_scale=0.0001)
    leg = LocalLeg(feed)
    leg.connect()
    basket = [first(feed, 'GC')[0]['con_id'], first(feed, 'MGC')[0]['con_id']]
    body = pairfinder.find(leg, basket, days=3, fees=500.0)
    row = body['rows'][0]
    assert row['clears'] is False and 'does not clear' in row['note']
    # CONTROL: the verdict IS sigma against the round trip - a sigma big
    # enough clears and is not greyed.
    cheap = pairfinder.find(leg, basket, days=3, fees=0.0)['rows'][0]
    assert cheap['round_trip'] < row['round_trip']
    feed.vol_scale = 1.0
    wide = pairfinder.find(leg, basket, days=3, fees=0.0)['rows'][0]
    assert wide['clears'] == (wide['sigma_money'] >= wide['round_trip'])
    if wide['clears']:
        assert wide['note'] is None


def test_a_roll_is_a_new_pair_with_the_old_settings_and_the_old_one_off(
        client):
    gc = first(client.feed, 'GC')
    si = first(client.feed, 'SI')
    client.post('/api/pairs/build', json={
        'a': si[0]['con_id'], 'b': gc[0]['con_id'], 'lots_a': 2,
        'lots_b': 5, 'name': 'Gold / Silver'})
    raw = cfg.load_raw(client.config_path)
    old_key = f"{si[0]['con_id']}|{gc[0]['con_id']}"
    raw['pairs'][old_key]['margin'] = {'a': {'initial': 9000},
                                       'b': {'initial': 11000},
                                       'basis': 'CREDIT_PCT',
                                       'credit_pct': 70}
    cfg.save_raw(client.config_path, raw)
    body = client.post('/api/pairs/build', json={
        'a': si[1]['con_id'], 'b': gc[1]['con_id'], 'lots_a': 2,
        'lots_b': 5, 'roll_from': old_key}).get_json()
    assert body['ok'] and body['rolled_from'] == old_key
    raw = cfg.load_raw(client.config_path)
    new = raw['pairs'][body['pair']]
    assert new['margin']['credit_pct'] == 70
    assert new['name'] == 'Gold / Silver'
    assert raw['pairs'][old_key]['enabled'] is False
    assert raw['pairs'][old_key]['rolled_to'] == body['pair']
    # One pair's history never mixes two months: a new key, a new band.
    assert body['pair'] != old_key


def test_CONTROL_a_pair_holding_a_recorded_trade_is_not_rolled(client,
                                                              tmp_path):
    gc = first(client.feed, 'GC')
    si = first(client.feed, 'SI')
    client.post('/api/pairs/build', json={
        'a': si[0]['con_id'], 'b': gc[0]['con_id'], 'lots_a': 2,
        'lots_b': 5})
    old_key = f"{si[0]['con_id']}|{gc[0]['con_id']}"
    import os
    import time
    status = os.path.join(os.path.dirname(client.config_path), 's.json')
    with open(status, 'w') as handle:
        json.dump({'at': time.time(), 'pairs': {old_key: {
            'positions': [{'position_id': 'REC-1'}]}}}, handle)
    body = client.post('/api/pairs/build', json={
        'a': si[1]['con_id'], 'b': gc[1]['con_id'], 'lots_a': 2,
        'lots_b': 5, 'roll_from': old_key}).get_json()
    assert not body['ok'] and 'still holds 1 recorded' in body['error']
    assert cfg.load_raw(client.config_path)['pairs'][old_key].get(
        'enabled', True) is not False


def test_a_save_asks_IBKR_for_no_history(client):
    """On a live Gateway the save re-ran the whole Pair check, 30 days of
    history included, and the button said nothing for over a minute. A
    save re-checks what can refuse a pair - not the history. The control:
    the Pair check itself still reads it."""
    gc = first(client.feed, 'GC')[0]['con_id']
    si = first(client.feed, 'SI')[0]['con_id']
    asked = []
    real = client.feed.rates

    def counting(*args, **kwargs):
        asked.append(args)
        return real(*args, **kwargs)
    client.feed.rates = counting
    body = client.post('/api/pairs/build', json={
        'a': si, 'b': gc, 'lots_a': 2, 'lots_b': 5}).get_json()
    assert body['ok'], body
    assert asked == []
    client.post('/api/pair_check', json={'a': si, 'b': gc})
    assert asked, 'the Pair check no longer reads history'
