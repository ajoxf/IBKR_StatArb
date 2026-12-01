"""A spread QUOTED as the market quotes it: the crack is 42 x HO - CL in
$/bbl, while IBKR prices HO in $/gal. A leg's key may carry a scale
(`conId*42`): its prices are read x 42 and its contract size / 42, so
price x size - the money - never changes. Every test here has its control
at scale 1."""

import pytest

from ibtrader import pairbuild
from ibtrader.config import PairConfig, TraderConfig
from ibtrader.contracts import quote_scale, scaled_report, split_symbol
from ibtrader.coordinator import Coordinator
from ibtrader.models import SpreadSide


def test_a_key_carries_its_scale_and_a_plain_key_is_scale_1():
    assert split_symbol('600696482*42') == ('600696482', 42.0)
    assert split_symbol('600696482') == ('600696482', 1.0)
    assert quote_scale('600696482*42') == 42.0
    assert quote_scale('XAUUSD_') == 1.0


def test_a_report_in_quoted_units_keeps_the_money():
    raw = {'bid': 2.30, 'ask': 2.31, 'tick_size': 0.0001, 'point': 0.0001,
           'contract_size': 42000.0, 'tick_value': 4.2}
    quoted = scaled_report(raw, 42.0)
    assert quoted['bid'] == pytest.approx(96.6)
    assert quoted['tick_size'] == pytest.approx(0.0042)
    assert quoted['contract_size'] == pytest.approx(1000.0)
    # Money per tick, and price x size, unchanged.
    assert quoted['tick_value'] == 4.2
    assert quoted['bid'] * quoted['contract_size'] == pytest.approx(
        raw['bid'] * raw['contract_size'])
    # CONTROL: scale 1 is the report as IBKR gave it.
    assert scaled_report(raw, 1.0) is raw


def test_the_leg_reads_prices_x_scale_for_a_scaled_key(legs):
    leg = legs['acct_b']
    plain = leg.tick('GC1226')
    scaled = leg.tick('GC1226*10')
    assert scaled['bid'] == pytest.approx(plain['bid'] * 10)
    assert scaled['ask'] == pytest.approx(plain['ask'] * 10)
    report_plain = leg.symbol_report('GC1226')
    report_scaled = leg.symbol_report('GC1226*10')
    assert report_scaled['contract_size'] == pytest.approx(
        report_plain['contract_size'] / 10)
    assert leg.ensure_symbol('GC1226*10')['ok']


def _crack(scale):
    """The CL/HO check, as pairbuild returns it for a passing pair."""
    a = {'con_id': 300, 'local_symbol': 'CLF7', 'contract_size': 1000.0,
         'tick_size': 0.01}
    b = {'con_id': 600, 'local_symbol': 'HOF7', 'contract_size': 42000.0,
         'tick_size': 0.0001}
    result = {'refusals': [], 'legs': {'a': a, 'b': b}, 'calendar': False,
              'recognised': {'basis': 'CREDIT_PCT'},
              'quote_scale': {'a': 1.0, 'b': scale, 'unit': '$/bbl'}}
    return pairbuild.pair_config(result, account='ibkr', lots_a=1, lots_b=1,
                                 scale_b=scale)


def test_the_crack_saved_x42_is_42_HO_minus_1_CL_in_dollars_a_barrel():
    config, why = _crack(42.0)
    assert why is None
    assert config['leg_b']['symbol'] == '600*42'
    assert config['leg_a']['symbol'] == '300'
    assert config['key'] == '300|600*42'
    assert config['hedge_ratio'] == pytest.approx(1.0)       # 42 x 1/42
    assert config['clip_lots_a'] == 1.0 and config['clip_lots_b'] == 1.0
    assert config['increment'] == pytest.approx(0.01)         # CL's tick
    assert config['name'] == '42 x HOF7 - CLF7 ($/bbl)'


def test_CONTROL_the_crack_saved_x1_is_HO_minus_CL_over_42_in_gallons():
    config, _ = _crack(1.0)
    assert config['leg_b']['symbol'] == '600'
    assert config['hedge_ratio'] == pytest.approx(1 / 42)
    assert config['name'] == 'HOF7 / CLF7'


def _engine(legs, scale):
    symbol_b = 'GC1226' if scale == 1 else f'GC1226*{scale:g}'
    pair = PairConfig(
        f'XAUUSD_|{symbol_b}', name='scaled',
        leg_a={'account': 'acct_a', 'symbol': 'XAUUSD_'},
        leg_b={'account': 'acct_b', 'symbol': symbol_b},
        hedge_ratio=1.0 * scale, hedge_ratio_for=f'XAUUSD_|{symbol_b}',
        increment=0.01 * scale, default_quantity=1.0, order_type='MARKET',
        clip_lots_a=0.10, clip_lots_b=0.10)
    config = TraderConfig(pairs={pair.key: pair})
    coordinator = Coordinator(config, legs, sleep=lambda s: None)
    coordinator.start()
    coordinator.poll_once()
    return coordinator, pair


@pytest.mark.parametrize('scale', [10.0])
def test_a_scaled_pair_reads_k_times_the_spread_for_the_same_money(legs,
                                                                  scale):
    plain, p1 = _engine(legs, 1.0)
    scaled, p2 = _engine(legs, scale)
    md1, md2 = plain.market[p1.key], scaled.market[p2.key]
    assert md2['long_spread'] == pytest.approx(md1['long_spread'] * scale)
    assert md2['short_spread'] == pytest.approx(md1['short_spread'] * scale)

    def round_trip(coordinator, pair):
        md = coordinator.market[pair.key]
        answer = coordinator.click(pair.key, SpreadSide.BUY,
                                   md['long_spread'])
        assert answer.get('ok'), answer
        position = coordinator.book.positions(pair.key)[0]
        coordinator.close(pair, position, coordinator.market[pair.key],
                          'test')
        return position

    # Same prices, one engine after the other: the same money.
    one = round_trip(plain, p1)
    two = round_trip(scaled, p2)
    assert two.entry_spread == pytest.approx(one.entry_spread * scale)
    assert two.realized_pnl == pytest.approx(one.realized_pnl)


def test_a_TT_fill_is_entered_in_TTs_price_and_booked_x_scale(legs):
    scaled, pair = _engine(legs, 10.0)
    md = scaled.market[pair.key]
    scaled.click(pair.key, SpreadSide.BUY, md['long_spread'])
    position = scaled.book.positions(pair.key)[0]
    tt_price = position.leg_b.price / 10 + 0.5          # TT's own price
    scaled.amend_fill(position.position_id, 'b', 'entry', tt_price)
    assert position.leg_b.price == pytest.approx(tt_price * 10)
    # CONTROL: an unscaled leg is booked as typed.
    a_price = position.leg_a.price + 0.25
    scaled.amend_fill(position.position_id, 'a', 'entry', a_price)
    assert position.leg_a.price == pytest.approx(a_price)
