"""Two costs W3 added to break-even and the stop, and what is left of
them on two futures.

- W3 brought a stop in by the taker fee a maker break-even had not
  counted. A future's commission is per contract whichever way the
  order goes: there is no difference, the stop is not moved (0.0).
- W3's spot leg borrowed the coin it sold and paid hourly interest. Two
  futures borrow nothing: `borrow_cost` is None on both sides and
  break-even carries no borrow line. `takeprofit` (W3's, shared) still
  prices a borrow handed to it, and still says an unreadable one rather
  than zeroing it - those are tested with the borrow given directly.
"""

import types

import pytest

from ibtrader import takeprofit
from ibtrader.coordinator import Coordinator
from ibtrader.models import SpreadSide


class Maker:
    def __init__(self, on):
        self.on = on

    def enabled(self, pair):
        return self.on


def bare(maker_on=True):
    c = Coordinator.__new__(Coordinator)
    c.maker = Maker(maker_on)
    c.market = {}
    c.legs = {}
    return c


def eth_btc():
    return types.SimpleNamespace(
        key='BTC-USDT-SWAP|ETH-USDT-SWAP', clip_lots_a=1.0, clip_lots_b=3.52,
        meta_a={'contract_size': 0.01}, meta_b={'contract_size': 0.1},
        fee_bps={'a': {'maker': 2.0, 'taker': 5.0},
                 'b': {'maker': 2.0, 'taker': 5.0}},
        account_a='ibkr', account_b='ibkr',
        symbol_a='BTC-USDT-SWAP', symbol_b='ETH-USDT-SWAP')


def position(qty=1.0):
    return types.SimpleNamespace(quantity=qty, spread_units=0.352 * qty,
                                 side=SpreadSide.BUY)


MD = {'leg_a_mid': 62000.0, 'leg_b_mid': 1760.0}


def test_a_futures_stop_is_not_moved_by_a_fee_difference():
    """Commission per contract is the same maker or taker: even with the
    maker exit on, the stop is brought in by nothing."""
    assert bare(maker_on=True).stop_taker_points(
        eth_btc(), MD, position()) == 0.0


def test_it_scales_with_size_in_money_not_in_points():
    one = bare().stop_taker_points(eth_btc(), MD, position(1.0))
    five = bare().stop_taker_points(eth_btc(), MD, position(5.0))
    assert five == pytest.approx(one)          # points per spread: same


def test_CONTROL_under_the_taker_fill_there_is_no_difference():
    """Break-even already priced taker at both ends."""
    assert bare(maker_on=False).stop_taker_points(
        eth_btc(), MD, position()) == 0.0


def test_unknown_fees_add_nothing_rather_than_guess():
    pair = eth_btc()
    pair.fee_bps = None
    assert bare().stop_taker_points(pair, MD, position()) == 0.0


# -- borrow interest -------------------------------------------------------

class Broker:
    def __init__(self, rate=0.00000114):
        self.rate = rate

    def inst_type(self, symbol):
        return 'SPOT' if symbol.count('-') == 1 else 'SWAP'

    def borrow_rate(self, ccy):
        return self.rate


def basis(rate=0.00000114):
    c = bare()
    c.legs = {'ibkr': types.SimpleNamespace(broker=Broker(rate))}
    pair = types.SimpleNamespace(
        key='BTC-USDT|BTC-USDT-SWAP', account_a='ibkr', account_b='ibkr',
        symbol_a='BTC-USDT', symbol_b='BTC-USDT-SWAP', clip_lots_a=0.01,
        clip_lots_b=1.0, meta_a={'contract_size': 1.0},
        meta_b={'contract_size': 0.01})
    c.market = {pair.key: {'leg_a_mid': 62000.0, 'leg_b_mid': 62030.0}}
    return c, pair


def test_two_futures_borrow_nothing_on_either_side():
    c, pair = basis()
    assert c.borrow_cost(pair, 'BUY', nights=1) is None
    assert c.borrow_cost(pair, 'SELL', nights=1) is None
    assert c.borrow_cost(pair, 'BUY', nights=0) is None


def test_with_no_borrow_break_even_is_the_plain_one():
    c, pair = basis()
    plain = takeprofit.break_even_terms(
        types.SimpleNamespace(clip_lots_a=0.01, clip_lots_b=1.0), {}, {},
        1.0, 0.01, 1, {'money': 0.0})
    terms = takeprofit.break_even_terms(
        types.SimpleNamespace(clip_lots_a=0.01, clip_lots_b=1.0), {}, {},
        1.0, 0.01, 1, {'money': 0.0,
                       'borrow': c.borrow_cost(pair, 'BUY', nights=1)})
    assert terms['borrow_money'] is None and terms['borrow'] is None
    assert terms['added_money'] == pytest.approx(plain['added_money'])


BORROW = {'money': 0.01 * 62000 * 0.00000114 * 24, 'ccy': 'BTC',
          'hours': 24}


def test_borrow_interest_moves_break_even_out():
    terms_plain = takeprofit.break_even_terms(
        types.SimpleNamespace(clip_lots_a=0.01, clip_lots_b=1.0), {}, {},
        1.0, 0.01, 1, {'money': 0.0})
    """takeprofit's own rule, kept for the shared module: a borrow it is
    handed moves break-even out by its money."""
    borrow = dict(BORROW)
    terms = takeprofit.break_even_terms(
        types.SimpleNamespace(clip_lots_a=0.01, clip_lots_b=1.0), {}, {},
        1.0, 0.01, 1, {'money': 0.0, 'borrow': borrow})
    assert terms['borrow_money'] == pytest.approx(borrow['money'])
    assert terms['added_money'] - terms_plain['added_money'] == \
        pytest.approx(borrow['money'])


def test_an_unreadable_borrow_rate_is_said_not_zeroed():
    borrow = {'money': None, 'ccy': 'BTC', 'hours': 24}
    terms = takeprofit.break_even_terms(
        types.SimpleNamespace(clip_lots_a=0.01, clip_lots_b=1.0), {}, {},
        1.0, 0.01, 1, {'money': 0.0, 'borrow': borrow})
    assert terms['added_money'] is None
    assert 'borrow rate' in terms['note']
