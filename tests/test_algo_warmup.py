"""The Algo's live warm-up: ready is the band AND a feed it has watched.

MT5's history fills the band the second the Algo is turned on — and a
band from history is not this session's tape. So no entry is taken until
the Algo has watched `warmup_min` minutes of LIVE prices, and time with
no price does not count toward it.

Every test that shows the warm-up withholding an entry has a CONTROL
beside it, the warm-up done (or off), showing the same stretch entered.

This desk never trades: the Algo is OFF or SIGNALS. "Entered" here is
W3's word for what SIGNALS does with an entry - an ENTRY alert put in
front of the trader, which their "Record it" (`record_signal`) records
as a position. "Withheld" is no ENTRY alert and nothing recorded.
"""

from ibtrader.coordinator import Coordinator

from test_algo_desk import QUIET, Clock, give_history

#: Far enough out that it is still past 2.5 sigma once the live prices
#: watched during the warm-up are in the forming candle.
STRETCH = (4352.20, 4352.30)


def engine(config, legs, params, mode='SIGNALS'):
    pair = next(iter(config.pairs.values()))
    pair.algo_params = dict(QUIET, **params)
    clock = Clock()
    coordinator = Coordinator(config, legs, sleep=lambda s: None, clock=clock)
    coordinator.start()
    coordinator.poll_once()
    answer = coordinator.set_algo(pair.key, 'ALGO', mode=mode,
                                  confirmed=True)
    assert answer['ok'], answer
    coordinator.poll_once()
    return coordinator, pair, clock


def tick(coordinator, legs, clock, seconds):
    """`seconds` of live prices, one fresh quote on BOTH legs every 5
    seconds — a leg left unquoted goes stale, and stale is no price."""
    for _ in range(int(seconds // 5)):
        clock.now += 5
        for name, symbol in (('acct_a', 'XAUUSD_'), ('acct_b', 'GC1226')):
            book = legs[name].broker.symbols[symbol]
            legs[name].broker.quote(symbol, book.bid, book.ask)
        coordinator.poll_once()


def stretch(coordinator, legs, pair):
    legs['acct_b'].broker.quote('GC1226', *STRETCH)
    coordinator.poll_once()
    return coordinator.snapshot()['pairs'][pair.key]['algo_block']


def entry_signal(coordinator, pair):
    """The ENTRY alert in front of the trader now, or None."""
    alert = (coordinator.snapshot()['pairs'][pair.key]['algo_block']
             or {}).get('signal_alert')
    return alert if alert and alert['kind'] == 'ENTRY' else None


def record_entry(coordinator, pair):
    """The trader's "Record it" on the ENTRY alert: there must be one,
    and it must record. Returns the positions now on the ladder."""
    alert = entry_signal(coordinator, pair)
    assert alert is not None, 'no ENTRY signal to record'
    assert alert['recorded'] is None
    answer = coordinator.record_signal(pair.key, alert['id'])
    assert answer['ok'], answer
    return coordinator.book.positions(pair.key)


def withheld(coordinator, pair):
    """No ENTRY signal, and nothing recorded."""
    return entry_signal(coordinator, pair) is None and \
        coordinator.book.positions(pair.key) == []


def test_the_default_is_a_90_minute_warm_up():
    from ibtrader import algo
    assert algo.DEFAULT_PARAMS['warmup_min'] == 90


def test_a_band_from_history_is_not_ready_until_the_warm_up(config, pair,
                                                            legs):
    give_history(legs)
    coordinator, pair, clock = engine(config, legs, {'warmup_min': 90})
    body = stretch(coordinator, legs, pair)
    # The band itself is full, from MT5 — and still no entry.
    assert body['ready'] is True
    assert body['filters']['ready'] is False
    assert body['warmup']['done'] is False
    assert body['warmup']['need_sec'] == 90 * 60
    assert withheld(coordinator, pair)
    assert 'warming up' in body['blocked']


def test_the_CONTROL_with_the_warm_up_off_it_enters_at_once(config, pair,
                                                            legs):
    give_history(legs)
    coordinator, pair, clock = engine(config, legs, {'warmup_min': 0})
    body = stretch(coordinator, legs, pair)
    assert body['filters']['ready'] is True
    assert entry_signal(coordinator, pair)['side'] == 'SELL'
    assert len(record_entry(coordinator, pair)) == 1


def test_once_warmed_up_the_same_stretch_is_entered(config, pair, legs):
    give_history(legs)
    coordinator, pair, clock = engine(config, legs, {'warmup_min': 1})
    tick(coordinator, legs, clock, 30)
    body = stretch(coordinator, legs, pair)
    assert body['warmup']['done'] is False
    assert withheld(coordinator, pair)
    # The control: the rest of the minute watched, and it signals.
    tick(coordinator, legs, clock, 40)
    stretch(coordinator, legs, pair)
    assert len(record_entry(coordinator, pair)) == 1


def test_time_with_no_price_does_not_count(config, pair, legs):
    """A feed that went quiet for ten minutes has not been watched for
    ten minutes."""
    give_history(legs)
    coordinator, pair, clock = engine(config, legs, {'warmup_min': 1})
    clock.now += 600                  # ten minutes, and no new quote
    coordinator.poll_once()
    body = stretch(coordinator, legs, pair)
    assert body['warmup']['sec'] < 60
    assert withheld(coordinator, pair)
    # The control: a minute of live prices, and the same stretch signals.
    tick(coordinator, legs, clock, 70)
    stretch(coordinator, legs, pair)
    assert len(record_entry(coordinator, pair)) == 1


def test_a_refused_LIVE_leaves_the_warm_up_running(config, pair, legs):
    """W3 warmed up in a dry run and went LIVE without waiting again.
    Here LIVE is refused, in words - and the refusal neither switches
    the Algo off nor throws away the warm-up it has watched; switching
    it on again (SIGNALS, or W3's DRY_RUN) keeps it too."""
    give_history(legs)
    coordinator, pair, clock = engine(config, legs, {'warmup_min': 1},
                                      mode='DRY_RUN')
    tick(coordinator, legs, clock, 70)
    answer = coordinator.set_algo(pair.key, 'ALGO', mode='LIVE',
                                  confirmed=True)
    assert answer['ok'] is False and 'never trades' in answer['reason']
    assert coordinator.algos.is_on(pair.key)
    assert coordinator.set_algo(pair.key, 'ALGO', mode='SIGNALS')['ok']
    body = stretch(coordinator, legs, pair)
    assert body['warmup']['done'] is True
    assert len(record_entry(coordinator, pair)) == 1


def test_turning_it_off_starts_the_warm_up_again(config, pair, legs):
    give_history(legs)
    coordinator, pair, clock = engine(config, legs, {'warmup_min': 1})
    tick(coordinator, legs, clock, 70)
    # The control: warmed up, it would signal now.
    assert coordinator.snapshot()['pairs'][pair.key]['algo_block'][
        'warmup']['done'] is True
    coordinator.set_algo(pair.key, 'NONE')
    assert coordinator.set_algo(pair.key, 'ALGO')['ok']
    body = stretch(coordinator, legs, pair)
    assert body['warmup']['done'] is False
    assert withheld(coordinator, pair)


def test_a_new_timeframe_keeps_the_algo_on_and_signalling(config, pair,
                                                         legs):
    """A new candle series is the same Algo. Rebuilding it used to drop
    the ladder's mode (W3: LIVE fell to a dry run, which then entered
    nothing). It stays on, in SIGNALS, and still signals."""
    give_history(legs)
    coordinator, pair, clock = engine(config, legs, {'warmup_min': 0})
    pair.algo_params = dict(pair.algo_params, length=30)
    coordinator.poll_once()
    row = coordinator.snapshot()['pairs'][pair.key]
    assert row['algo_on'] is True and row['algo_mode'] == 'SIGNALS'
    stretch(coordinator, legs, pair)
    assert len(record_entry(coordinator, pair)) == 1


def test_the_live_price_builds_candles(config, pair, legs):
    """No MT5 history at all: the candles come from the live mid, one per
    15 minutes. The mid was published as `spread` and read as
    `mid_spread`, so this never happened — a band from history went
    stale all session, and one without history collected forever."""
    coordinator, pair, clock = engine(config, legs, {'warmup_min': 0})
    before = coordinator.snapshot()['pairs'][pair.key]['algo_block']['count']
    for _ in range(3):
        clock.now += 900                    # into the next candle
        tick(coordinator, legs, clock, 5)
    after = coordinator.snapshot()['pairs'][pair.key]['algo_block']['count']
    assert after == before + 3


def test_the_market_carries_the_mid_by_the_name_the_algo_reads(config, pair,
                                                                legs):
    coordinator, pair, clock = engine(config, legs, {})
    md = coordinator.market[pair.key]
    assert md['mid_spread'] == md['spread']
    assert md['short_spread'] <= md['mid_spread'] <= md['long_spread']


# -- across a restart ----------------------------------------------------------


def restart_engine(config, legs, store, clock):
    """A fresh engine on the same journal: what a restart is."""
    coordinator = Coordinator(config, legs, sleep=lambda s: None,
                              clock=clock, store=store)
    coordinator.start()
    coordinator.poll_once()
    answer = coordinator.set_algo(pair_of(config).key, 'ALGO')
    assert answer['ok'], answer
    coordinator.poll_once()
    return coordinator


def pair_of(config):
    return next(iter(config.pairs.values()))


def warmed(config, legs, tmp_path, minutes=2):
    from ibtrader.database import Store
    give_history(legs)
    pair = pair_of(config)
    pair.algo_params = dict(QUIET, warmup_min=minutes)
    store = Store(str(tmp_path / 'trader.db'))
    clock = Clock()
    first = restart_engine(config, legs, store, clock)
    tick(first, legs, clock, 70)
    sec = first.snapshot()['pairs'][pair.key]['algo_block']['warmup']['sec']
    assert sec >= 60
    return store, clock, sec


def test_a_quick_restart_carries_the_warm_up_on(config, pair, legs,
                                                 tmp_path):
    store, clock, sec = warmed(config, legs, tmp_path)
    clock.now += 120                     # back two minutes later
    second = restart_engine(config, legs, store, clock)
    warmup = second.snapshot()['pairs'][pair.key]['algo_block']['warmup']
    # Within one save interval of where it was — and the gap not counted.
    assert sec - 10 <= warmup['sec'] <= sec + 5


def test_an_update_with_its_tests_still_carries_it(config, pair, legs,
                                                   tmp_path):
    """git pull, the test suite and a restart take longer than five
    minutes on the desk PC; fourteen still carries."""
    store, clock, sec = warmed(config, legs, tmp_path)
    clock.now += 14 * 60
    second = restart_engine(config, legs, store, clock)
    warmup = second.snapshot()['pairs'][pair.key]['algo_block']['warmup']
    assert sec - 10 <= warmup['sec'] <= sec + 5


def test_the_CONTROL_a_long_gap_starts_it_again(config, pair, legs,
                                                tmp_path):
    store, clock, sec = warmed(config, legs, tmp_path)
    clock.now += 20 * 60                 # twenty minutes later
    second = restart_engine(config, legs, store, clock)
    warmup = second.snapshot()['pairs'][pair.key]['algo_block']['warmup']
    assert warmup['sec'] < 10


def test_switching_it_off_starts_it_again(config, pair, legs, tmp_path):
    store, clock, sec = warmed(config, legs, tmp_path)
    assert store.warmup(pair.key) is not None
    second = restart_engine(config, legs, store, clock)
    second.set_algo(pair.key, 'NONE')
    assert store.warmup(pair.key) is None


# -- the ARMING carries over with it ----------------------------------------

def _armed_restart(config, legs, store, clock):
    """A restart, read the moment the Algo is back on - before a price
    has had a chance to arm or disarm anything."""
    coordinator = Coordinator(config, legs, sleep=lambda s: None,
                              clock=clock, store=store)
    coordinator.start()
    coordinator.poll_once()
    assert coordinator.set_algo(pair_of(config).key, 'ALGO')['ok']
    return coordinator.algos._runs[pair_of(config).key].signal._armed


def test_an_armed_side_is_still_armed_after_a_quick_restart(config, pair,
                                                            legs, tmp_path):
    """ETH vs BTC, 23 Nov: H to L armed at z +2.0, the desk restarted for
    an update, z back to +1.6 - and nothing, because the arming was in
    memory only. It is saved the moment it changes, and comes back with
    the warm-up."""
    store, clock, _sec = warmed(config, legs, tmp_path)
    pair.algo_params['reentry_on'] = True
    first = restart_engine(config, legs, store, clock)
    first.algos._runs[pair.key].signal._armed = {'SELL': True, 'BUY': False}
    tick(first, legs, clock, 5)
    assert store.warmup_state(pair.key)['armed'] == {'SELL': True,
                                                      'BUY': False}
    clock.now += 120
    assert _armed_restart(config, legs, store, clock) == {'SELL': True,
                                                         'BUY': False}


def test_the_CONTROL_after_a_long_gap_the_arming_is_gone(config, pair, legs,
                                                         tmp_path):
    store, clock, _sec = warmed(config, legs, tmp_path)
    first = restart_engine(config, legs, store, clock)
    first.algos._runs[pair.key].signal._armed = {'SELL': True, 'BUY': False}
    tick(first, legs, clock, 5)
    clock.now += 20 * 60
    assert _armed_restart(config, legs, store, clock) == {'SELL': False,
                                                         'BUY': False}


def test_a_warm_up_saved_before_arming_was_kept_reads_as_unarmed(tmp_path):
    from ibtrader.database import Store
    store = Store(str(tmp_path / 'trader.db'))
    store.save_warmup('K', 300.0, 1000.0)
    assert store.warmup_state('K')['armed'] == {'SELL': False, 'BUY': False}
    assert store.warmup('K') == (300.0, 1000.0)
