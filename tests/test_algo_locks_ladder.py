"""The W3 layout on this desk: every Algo starts on (SIGNALS) and keeps
reading and calculating; while it is on, the ladder is greyed and takes
no NEW manual record (W3's "Algo or Manual, never both"). Closes still
record. Each guard has its control."""

from ibtrader import algo as algo_module

from test_algo_warmup import engine, give_history


def _engine(config, legs, monkeypatch, on_at_start=True):
    config.settings['ALGO_ON_AT_START'] = on_at_start
    give_history(legs)
    coordinator, pair, clock = engine(config, legs, {'warmup_min': 0})
    return coordinator, pair, clock


def test_every_algo_starts_in_SIGNALS(config, legs, monkeypatch):
    coordinator, pair, _ = _engine(config, legs, monkeypatch)
    coordinator.algos.turn_off(pair.key)
    assert coordinator.algos_on_at_start() == [pair.key]
    assert coordinator.algos.mode(pair.key) == algo_module.SIGNALS
    assert coordinator.snapshot()['pairs'][pair.key]['algo_on']


def test_CONTROL_the_setting_off_starts_nothing(config, legs, monkeypatch):
    coordinator, pair, _ = _engine(config, legs, monkeypatch, False)
    coordinator.algos.turn_off(pair.key)
    assert coordinator.algos_on_at_start() == []
    assert not coordinator.algos.is_on(pair.key)


def test_a_ladder_click_is_refused_while_the_algo_is_on(config, legs,
                                                        monkeypatch):
    coordinator, pair, clock = _engine(config, legs, monkeypatch)
    coordinator.set_algo(pair.key, algo_module.ALGO, algo_module.SIGNALS)
    clock.now += 5
    coordinator.poll_once()
    answer = coordinator.click(pair.key, 'BUY', 0.0)
    assert not answer['ok']
    assert 'the Algo is on (SIGNALS)' in answer['reason']
    assert coordinator.book.positions(pair.key) == []


def test_CONTROL_with_the_algo_off_the_click_records(config, legs,
                                                     monkeypatch):
    coordinator, pair, clock = _engine(config, legs, monkeypatch)
    coordinator.algos.turn_off(pair.key)
    clock.now += 5
    coordinator.poll_once()
    assert coordinator.algos.manual_order_refusal(pair.key) is None
    md = coordinator.market[pair.key]
    answer = coordinator.click(pair.key, 'BUY', md.get('ask_spread') or 0.0)
    assert 'the Algo is on' not in str(answer.get('reason'))
