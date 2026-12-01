"""§4A against fake_ib: selecting instruments and building a pair. A
wrong contract does not fail loudly - so every trap gets a test and a
control."""

import pytest

from fake_ib import FakeGateway, gateway_feed
from ibtrader import catalogue, pairbuild, pairstats
from ibtrader.legs import LocalLeg

GC, MGC, SI, CL, HO, BRL, CLG, CLH, OLD = (1001, 1002, 1003, 2001, 2002,
                                           3001, 2011, 2012, 1099)
HOURS = '20261130:1700-20261201:1600;20261201:1700-20261202:1600'
DAY_ONLY = '20261201:0830-20261201:1300;20261202:0830-20261202:1300'
NIGHT_ONLY = '20261201:1400-20261201:1600;20261202:1400-20261202:1600'


def bars(base, slope, n=200, start=1_800_000_000, step=900, wiggle=0.0):
    out = []
    for i in range(n):
        x = base + slope * i + wiggle * ((i % 7) - 3)
        out.append({'date': start + i * step, 'open': x, 'high': x,
                    'low': x, 'close': x, 'volume': 1})
    return out


@pytest.fixture
def gateway():
    gw = FakeGateway()
    gw.add_future(GC, 'GC', 'GCG7', 'COMEX', 100, 0.10, '20270224',
                  hours=HOURS)
    gw.add_future(MGC, 'MGC', 'MGCG7', 'COMEX', 10, 0.10, '20270224',
                  hours=HOURS)
    gw.add_future(SI, 'SI', 'SIH7', 'COMEX', 5000, 0.005, '20270326',
                  hours=HOURS)
    gw.add_future(CL, 'CL', 'CLF7', 'NYMEX', 1000, 0.01, '20261218',
                  hours=DAY_ONLY)
    gw.add_future(HO, 'HO', 'HOF7', 'NYMEX', 42000, 0.0001, '20261231',
                  hours=NIGHT_ONLY)
    gw.add_future(BRL, 'BRL', 'BRLF7', 'CME', 100000, 0.0005, '20261231',
                  currency='BRL', hours=HOURS)
    gw.add_future(CLG, 'CL', 'CLG7', 'NYMEX', 1000, 0.01, '20270120',
                  hours=HOURS)
    gw.add_future(CLH, 'CL', 'CLH7', 'NYMEX', 1000, 0.01, '20270220',
                  hours=HOURS)
    gw.add_future(OLD, 'GC', 'GCZ5', 'COMEX', 100, 0.10, '20251229',
                  hours=HOURS)
    for con, bid in ((GC, 2650.0), (MGC, 2650.0), (SI, 31.2), (CL, 71.4),
                     (HO, 2.28), (BRL, 0.18), (CLG, 71.5), (CLH, 71.6)):
        gw.quote(con, bid, round(bid * 1.0001, 6))
    gw.bars[GC] = bars(2600.0, 0.5, wiggle=1.0)
    gw.bars[SI] = bars(30.0, 0.01)
    gw.bars[MGC] = bars(2600.0, 0.5)
    gw.bars[CLG] = bars(70.0, 0.01, wiggle=0.05)
    gw.bars[CLH] = bars(70.2, 0.01, wiggle=0.05)
    return gw


@pytest.fixture
def leg(gateway):
    feed = gateway_feed(gateway)
    yield LocalLeg(feed)
    feed.shutdown()


def check(leg, a, b, **kw):
    kw.setdefault('fee_a', 2.5)
    kw.setdefault('fee_b', 2.5)
    kw.setdefault('wait_sec', 1.0)
    return pairbuild.check(leg, a, b, **kw)


# -- micro and full size ---------------------------------------------------

def test_a_search_for_gold_shows_full_size_AND_micro():
    found = [r['code'] for r in catalogue.search('gold')]
    assert 'GC' in found and 'MGC' in found


def test_a_micro_hedging_its_full_size_leg_shows_a_10x_difference(leg):
    result = check(leg, MGC, GC)
    size = [c for c in result['checks'] if c['name'] == 'size']
    assert size and '10x multiplier difference' in size[0]['message']
    assert result['micro'] == ('MGC', 'GC')
    # The ratios account for it: 10 micros against 1 full size.
    best = result['ratios'][0]
    assert best['effective_beta'] == pytest.approx(
        best['lots_a'] * 10 / (best['lots_b'] * 100))


def test_CONTROL_two_full_size_legs_show_no_multiplier_warning(leg):
    result = check(leg, SI, GC)
    assert not [c for c in result['checks'] if c['name'] == 'size']
    assert result['micro'] is None


# -- a missing subscription -------------------------------------------------

def test_a_leg_on_a_refused_exchange_cannot_be_saved_in_ibkrs_words(gateway):
    gateway.refuse('NYMEX', 354)
    feed = gateway_feed(gateway)
    try:
        result = check(LocalLeg(feed), CLG, CLH)
        assert not result['ok']
        assert any('subscription missing for NYMEX' in r
                   for r in result['refusals'])
        config, why = pairbuild.pair_config(result)
        assert config is None and 'NYMEX' in why
    finally:
        feed.shutdown()


def test_CONTROL_a_subscribed_exchange_saves(leg):
    result = check(leg, CLH, CLG)
    assert result['ok'], result['refusals']
    config, why = pairbuild.pair_config(result)
    assert why is None and config['leg_a']['symbol'] == str(CLH)


# -- whole-contract ratios -----------------------------------------------------

def test_beta_1_37_offers_1_1_3_4_and_2_3_with_their_effective_beta():
    rows = pairstats.ratios(1.37, 100.0, 100.0, cap=4, count=3)
    by_label = {r['label']: r['effective_beta'] for r in rows}
    assert set(by_label) == {'1 : 1', '3 : 4', '2 : 3'}
    assert by_label['1 : 1'] == pytest.approx(1.0)
    assert by_label['3 : 4'] == pytest.approx(4 / 3)      # 3 B : 4 A
    assert by_label['2 : 3'] == pytest.approx(1.5)
    # Closest first.
    assert rows[0]['label'] == '3 : 4'


def test_the_saved_pair_uses_the_chosen_ratios_beta_never_a_fraction(leg):
    result = check(leg, SI, GC)
    pick = result['ratios'][-1]
    config, why = pairbuild.pair_config(result, lots_a=pick['lots_a'],
                                        lots_b=pick['lots_b'])
    assert why is None
    assert config['hedge_ratio'] == pytest.approx(pick['effective_beta'])
    assert config['hedge_ratio'] == pytest.approx(
        pick['lots_a'] * 5000 / (pick['lots_b'] * 100))
    assert (config['clip_lots_a'], config['clip_lots_b']) == (
        pick['lots_a'], pick['lots_b'])
    # CONTROL: the history's fractional beta is NOT what was saved.
    assert config['hedge_ratio'] != pytest.approx(result['beta_history'])


def test_each_ratio_says_its_hedge_error_in_money():
    rows = pairstats.ratios(1.37, 100.0, 100.0, cap=4, a_sigma_day=10.0)
    one = [r for r in rows if r['label'] == '1 : 1'][0]
    # k = 1 x 100; |1.37 - 1.0| x 10 a day.
    assert one['hedge_error_money'] == pytest.approx(100 * 0.37 * 10.0)


# -- hours ------------------------------------------------------------------------

def test_two_legs_with_no_common_hours_are_refused(leg):
    result = check(leg, CL, HO)
    assert not result['ok']
    assert any('never trade at the same time' in r
               for r in result['refusals'])


def test_CONTROL_legs_that_overlap_show_the_overlap(leg):
    result = check(leg, SI, GC)
    hours = [c for c in result['checks'] if c['name'] == 'hours'][0]
    assert hours['status'] == 'PASS' and 'CT' in hours['message']


# -- currency -----------------------------------------------------------------------

def test_a_mixed_currency_pair_cannot_be_priced_and_says_so(leg):
    result = check(leg, BRL, GC)
    assert not result['ok']
    assert any('BRL and USD' in r and 'cannot be priced' in r
               for r in result['refusals'])


def test_CONTROL_one_currency_prices(leg):
    result = check(leg, SI, GC)
    assert any(c['message'] == 'both legs in USD' for c in result['checks'])


# -- months -----------------------------------------------------------------------------

def test_months_sort_by_expiry_and_an_expired_month_is_never_offered(leg):
    rows, why = leg.broker.contract_months('CL', 'NYMEX')
    assert why is None
    dates = [r['last_trade_date'] for r in rows]
    assert dates == sorted(dates)
    rows, _ = leg.broker.contract_months('GC', 'COMEX')
    assert 'GCZ5' not in [r['local_symbol'] for r in rows]     # expired
    assert 'GCG7' in [r['local_symbol'] for r in rows]          # CONTROL


# -- calendars ----------------------------------------------------------------------------

def test_a_calendar_is_beta_1_one_to_one_front_minus_back(leg):
    result = check(leg, CLH, CLG)        # A = back (Mar), B = front (Feb)
    assert result['calendar'] is True
    assert result['beta_suggested'] == 1.0
    assert result['ratios'][0]['label'] == '1 : 1'
    assert result['calendar_sign'] == 'front minus back'
    assert result['swap_for_cme'] is False


def test_CONTROL_a_calendar_built_back_to_front_is_told_to_swap(leg):
    result = check(leg, CLG, CLH)        # A = front, B = back
    assert result['swap_for_cme'] is True
    assert 'swap' in result['calendar_sign']


# -- worth trading ---------------------------------------------------------------------------

def test_a_spread_whose_sigma_does_not_clear_the_round_trip_says_so():
    worth = pairstats.worth(0.01, 100.0, 50.0)
    assert worth['clears'] is False and 'does NOT clear' in worth['say']
    # CONTROL
    assert pairstats.worth(2.0, 100.0, 50.0)['clears'] is True


def test_with_no_fees_entered_the_round_trip_is_unpriced_not_zero():
    assert pairstats.round_trip(0.1, 0.1, 1, 1, 100, 100, None, 2.5) is None
    assert pairstats.round_trip(0.1, 0.1, 1, 1, 100, 100, 2.5, 2.5) == \
        pytest.approx(10 + 10 + 10)


# -- a spread the market defines: the crack ------------------------------------------

def test_the_crack_offers_the_markets_1_1_first_and_picks_it(leg):
    result = check(leg, CL, HO)          # A = CL, B = HO: +HO - CL
    assert result['market']['flipped'] is False
    first = result['ratios'][0]
    assert (first['lots_b'], first['lots_a']) == (1, 1) and first['market']
    assert result['chosen'] is first
    # Quoted x42 on HO, so the 1 : 1 reads 42 x HO - 1 x CL in $/bbl.
    assert result['quote_scale']['b'] == 42.0
    assert result['quote_scale']['a'] == 1.0


def test_CONTROL_the_crack_picked_back_to_front_is_told_to_swap(leg):
    result = check(leg, HO, CL)          # A = HO, B = CL: CL - 42 HO
    assert result['market']['flipped'] is True
    assert 'Swap the legs' in result['market']['say']
    assert 'buys HO' in result['market']['say']


def test_CONTROL_a_pair_the_market_does_not_define_picks_from_history(leg):
    result = check(leg, SI, GC)
    assert 'market' not in result
    assert not any(r.get('market') for r in result['ratios'])


# -- the desk's oil spreads ------------------------------------------------------------

@pytest.mark.parametrize('a, b, leg_b, scale, name', [
    ('BZ', 'CL', 'CL', None, 'WTI - Brent: CL - BZ, $/bbl'),
    ('BRN', 'CL', 'CL', None, 'WTI - Brent: CL - ICE Brent, $/bbl'),
    ('BZ', 'RB', 'RB', 42, 'RBOB - Brent crack: 42 x RB - BZ'),
    ('COIL', 'RB', 'RB', 42, 'RBOB - Brent crack: 42 x RB - ICE Brent'),
])
def test_the_oil_spreads_are_the_markets_own(a, b, leg_b, scale, name):
    """WTI - Brent and the RBOB - Brent crack, as the market quotes them:
    which leg is bought, 1 : 1, and RB read x 42 into $/bbl. ICE Brent is
    found by IBKR's trading class (COIL) as well as its code (BRN)."""
    row = catalogue.recognised_spread(a, b)
    assert row['leg_b'] == leg_b and row['ratio'] == (1, 1)
    assert row['market_name'] == name
    assert (row.get('quote_scale') or {}).get('RB') == scale


@pytest.mark.parametrize('code', ['BZ', 'BRN', 'COIL', 'CL'])
def test_each_crude_has_a_calendar(code):
    assert catalogue.recognised_spread(code, code)['kind'] == 'calendar'


def test_CONTROL_an_unrelated_pair_is_not_a_market_spread():
    assert catalogue.recognised_spread('CL', 'GC') is None


def test_ice_brent_is_asked_for_as_COIL_on_IPE():
    row = catalogue.product('BRN')
    assert (row['ib_symbol'], row['exchange']) == ('COIL', 'IPE')
    assert catalogue.product('COIL')['code'] == 'BRN'
    assert 'BRN' in [p['code'] for p in catalogue.search('brent')]


def test_london_hours_are_read_on_londons_clock():
    from ibtrader import hours
    sessions = hours.parse('20261202:0100-20261202:2300', 'GB-Eire')
    start, end = sessions[0]
    assert start.utcoffset().total_seconds() == 0          # GMT in winter
    assert (end - start).total_seconds() == 22 * 3600
