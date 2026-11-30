"""An Algo entry that went on as NOTHING gives its signal back.

Live, 30 Nov: ENTER SELL at z +1.56, the maker legs rested 5 s, nothing
filled, nothing went on - and the Algo never tried again. Its arming had
been spent by the ENTER, and a maker entry that ends unfilled was never
reported to it: to enter again the spread had to stretch past the band
all over, and the attempt was counted as one of the day's trades.
"""

import types

import pytest

from okxtrader import algo
from okxtrader.algodesk import AlgoDesk
from okxtrader.coordinator import Coordinator

from test_algo_signal import feed

REENTRY = {'entry_z': 2.0, 'reentry_on': True, 'reentry_back': 0.5,
           'confirm_ticks': 1, 'max_entry_z': 0, 'cutoff_buffer_min': 0,
           'cooldown_min': 5}


def _entered(signal):
    feed(signal, 10.25, 10.27, 1, start=0, now=0.0)          # armed
    body = feed(signal, 10.14, 10.16, 1, start=1, now=1.0)   # back in
    [intent] = body['intents']
    assert intent['side'] == 'SELL'
    assert body['armed']['SELL'] is False                    # spent
    return body


def test_unfilled_it_is_armed_again_and_enters_after_the_pause():
    signal = algo.AlgoSignal(REENTRY)
    _entered(signal)
    signal.entry_unfilled('SELL', 2.0, 30.0)
    body = feed(signal, 10.14, 10.16, 1, start=2, now=10.0)
    assert body['intents'] == []                 # inside the 30 s pause
    assert body['armed']['SELL'] is True
    body = feed(signal, 10.14, 10.16, 1, start=3, now=33.0)
    [intent] = body['intents']                   # the same setup, again
    assert intent['action'] == 'ENTER' and intent['side'] == 'SELL'


def test_CONTROL_without_it_the_spread_must_stretch_all_over_again():
    signal = algo.AlgoSignal(REENTRY)
    _entered(signal)
    signal.entry_failed(2.0)                     # the old path: cooldown
    body = feed(signal, 10.14, 10.16, 1, start=2, now=400.0)
    assert body['intents'] == []
    assert body['armed']['SELL'] is False


def test_a_spread_already_back_at_the_mean_is_not_entered():
    signal = algo.AlgoSignal(REENTRY)
    _entered(signal)
    signal.entry_unfilled('SELL', 2.0, 30.0)
    feed(signal, 9.99, 10.01, 1, start=2, now=40.0)          # z ~0: disarms
    body = feed(signal, 10.14, 10.16, 1, start=3, now=41.0)
    assert body['intents'] == []


class _Pair:
    key = 'P'
    algo_params = None


def test_the_desk_does_not_count_it_as_a_trade():
    desk = AlgoDesk({}, clock=lambda: 100.0)
    run = types.SimpleNamespace(day={'trades': 1}, pending_z=1.56,
                                signal=algo.AlgoSignal(REENTRY))
    desk._runs['P'] = run
    assert desk.entry_unfilled('P', 'SELL', 30.0)
    assert run.day['trades'] == 0 and run.pending_z is None
    assert run.signal._armed['SELL'] is True
    assert not desk.entry_unfilled('nobody', 'SELL', 30.0)   # Algo off


def _coordinator():
    coord = Coordinator.__new__(Coordinator)
    coord.lock = __import__('threading').RLock()
    coord.store = None
    coord.config = types.SimpleNamespace(get=lambda k, d=None: {
        'ALGO_RETRY_SEC': 30.0}.get(k, d))
    calls = []
    coord.algos = types.SimpleNamespace(
        entry_unfilled=lambda *a: calls.append(a))
    return coord, calls


def _job(source):
    return types.SimpleNamespace(source=source, pair_key='P',
                                 side=types.SimpleNamespace(value='SELL'),
                                 level=None, rearm=False)


def test_the_maker_fill_ending_with_nothing_on_tells_the_algo():
    coord, calls = _coordinator()
    result = types.SimpleNamespace(ok=False, position=None, reason='x',
                                   naked=None)
    coord._maker_done(_job('algo'), result)
    assert calls == [('P', 'SELL', 30.0)]


def test_CONTROL_a_click_or_a_leg_left_on_does_not():
    coord, calls = _coordinator()
    plain = types.SimpleNamespace(ok=False, position=None, reason='x',
                                  naked=None)
    coord._maker_done(_job('manual'), plain)
    naked = types.SimpleNamespace(ok=False, position=None, reason='x',
                                  naked={'a': 1.0})
    coord._maker_done(_job('algo'), naked)
    assert calls == []
