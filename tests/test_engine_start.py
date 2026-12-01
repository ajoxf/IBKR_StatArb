"""`run()` calls `start()`, and so may whoever built the engine first (the
end-to-end harness does). On Windows the second pass landed after the
report was read and overwrote "recovered 1" with "recovered 0" - the
safety tests failed on the trading PC. Start happens once per engine."""

from ibtrader.config import TraderConfig
from ibtrader.coordinator import Coordinator
from ibtrader.database import Store


def _engine(tmp_path):
    config = TraderConfig(pairs={})
    config.settings['ALGO_ON_AT_START'] = False
    return Coordinator(config, {}, sleep=lambda s: None,
                       store=Store(str(tmp_path / 'desk.db')))


def test_a_second_start_runs_nothing_and_keeps_the_report(tmp_path):
    engine = _engine(tmp_path)
    first = engine.start()
    report = engine.recovery
    passes = []
    engine.recover = lambda: passes.append('again')
    assert engine.start() is first
    assert passes == []
    assert engine.recovery is report


def test_CONTROL_a_fresh_engine_does_recover(tmp_path):
    engine = _engine(tmp_path)
    passes = []
    real = engine.recover
    engine.recover = lambda: passes.append('once') or real()
    engine.start()
    assert passes == ['once']
