"""The launcher: one file, no arguments, and nothing to edit by hand.

The rules here exist because the operator is not the person who built
this: a fresh clone must start, the screen must come up even with
nothing configured, and saving an account on that screen must be enough
to get the engine running.
"""

import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import start                                                    # noqa: E402


@pytest.fixture
def workdir(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    return tmp_path


def test_a_fresh_clone_makes_the_files_it_needs(workdir):
    """Nobody should have to know that config.example.json exists."""
    (workdir / 'config.example.json').write_text(
        json.dumps({'accounts': {}, 'pairs': {'X|Y': {}}}), encoding='utf-8')
    (workdir / '.env.example').write_text('MT5_PASSWORD_A=""\n',
                                          encoding='utf-8')

    made = start.first_run('config.json')

    assert (workdir / 'config.json').exists()
    assert (workdir / '.env').exists()
    assert len(made) == 2
    assert json.loads((workdir / 'config.json').read_text())['pairs'] == {
        'X|Y': {}}
    # Second time: nothing to do, and nothing overwritten.
    (workdir / 'config.json').write_text('{"accounts": {"a": {}}}',
                                         encoding='utf-8')
    assert start.first_run('config.json') == []
    assert 'a' in json.loads((workdir / 'config.json').read_text())['accounts']


def test_it_starts_even_with_no_example_to_copy(workdir):
    made = start.first_run('config.json')
    assert made == ['config.json', str(workdir / '.env')]
    assert json.loads((workdir / 'config.json').read_text()) == {
        'accounts': {}, 'pairs': {}, 'settings': {}}


def test_the_env_file_is_not_world_readable(workdir):
    """It holds the passwords, and nothing else does."""
    start.first_run('config.json')
    mode = os.stat(workdir / '.env').st_mode & 0o777
    assert mode == 0o600 or os.name == 'nt'


def test_only_what_the_engine_reads_at_startup_triggers_a_restart(workdir):
    """Restarting for a display setting would interrupt trading for no
    reason; not restarting for a symbol change would leave the engine
    trading the wrong instrument."""
    config = {
        'accounts': {'a': {'exchange': 'ibkr', 'demo': True}},
        'pairs': {'X|Y': {'leg_a': {'account': 'a', 'symbol': 'X'},
                          'hedge_ratio': 1.0, 'enabled': True,
                          'increment': 0.01}},
        'settings': {'MARKET_PROTECTION_TICKS': 3.0},
    }
    (workdir / 'config.json').write_text(json.dumps(config), encoding='utf-8')
    before = start.engine_fingerprint('config.json')

    # Comfort settings and per-ladder knobs: no restart.
    config['settings']['MARKET_PROTECTION_TICKS'] = 5.0
    config['pairs']['X|Y']['increment'] = 0.05
    (workdir / 'config.json').write_text(json.dumps(config), encoding='utf-8')
    assert start.engine_fingerprint('config.json') == before

    # A symbol is structural: the engine reads it at startup.
    config['pairs']['X|Y']['leg_a']['symbol'] = 'Z'
    (workdir / 'config.json').write_text(json.dumps(config), encoding='utf-8')
    assert start.engine_fingerprint('config.json') != before


def test_a_new_account_is_a_restart_because_the_engine_cannot_see_it(workdir):
    (workdir / 'config.json').write_text(
        json.dumps({'accounts': {}, 'pairs': {}}), encoding='utf-8')
    empty = start.engine_fingerprint('config.json')

    (workdir / 'config.json').write_text(
        json.dumps({'accounts': {'a': {'exchange': 'ibkr', 'demo': True}},
                    'pairs': {}}), encoding='utf-8')

    assert start.engine_fingerprint('config.json') != empty


def test_a_half_written_config_is_not_read_as_a_change(workdir):
    """The UI writes through a tmp file, but a reader can still catch a
    filesystem mid-flight. A restart on a partial read would be a
    restart for nothing."""
    (workdir / 'config.json').write_text('{"accounts": ', encoding='utf-8')
    assert start.engine_fingerprint('config.json') is None


def test_an_IBKR_account_needs_no_key_to_start_the_engine(workdir):
    """IBKR is reached through the trader's own logged-in IB Gateway or
    TWS: there is no key to save, and nothing in .env is needed for the
    engine to start."""
    (workdir / 'config.json').write_text(json.dumps({
        'accounts': {'ibkr': {'exchange': 'IBKR'}},
        'pairs': {}}), encoding='utf-8')

    assert start.check_config('config.json') == []


def test_a_config_with_no_accounts_holds_the_engine_and_says_where(workdir):
    """A fresh install has no price source. The engine is held - there
    is nothing to read prices from - and the reason says where to add
    one. The control for the test above."""
    (workdir / 'config.json').write_text(
        json.dumps({'accounts': {}, 'pairs': {}}), encoding='utf-8')
    problems = start.check_config('config.json')
    assert problems and 'no price source' in problems[0]
    assert 'Exchanges page' in problems[0]


class FakeChild:
    """Records what the launcher would have spawned."""

    started = []
    stopped = []

    def __init__(self, name, argv):
        self.name = name
        self.argv = argv
        self.alive_ = False

    def start(self):
        self.alive_ = True
        FakeChild.started.append(self.name)

    def alive(self):
        return self.alive_

    def restart_if_dead(self):
        return False

    def stop(self):
        self.alive_ = False
        FakeChild.stopped.append(self.name)




def test_no_account_starts_nothing_and_is_not_a_crash(workdir, monkeypatch):
    (workdir / 'config.json').write_text(
        json.dumps({'accounts': {}, 'pairs': {}}), encoding='utf-8')
    FakeChild.started = []
    monkeypatch.setattr(start, 'Child', FakeChild)
    engine = start.Engine(_args(workdir))

    engine.restart()

    assert engine.children == []
    assert FakeChild.started == []


def test_an_ibkr_account_starts_the_engine_and_nothing_else(workdir,
                                                             monkeypatch):
    """IBKR is a REST API the coordinator talks to directly: there is no
    terminal to host, so no leg runner — just the coordinator."""
    (workdir / 'config.json').write_text(
        json.dumps({'accounts': {'ibkr': {'exchange': 'ibkr'}}, 'pairs': {}}),
        encoding='utf-8')
    FakeChild.started = []
    monkeypatch.setattr(start, 'Child', FakeChild)
    monkeypatch.setattr(start.time, 'sleep', lambda seconds: None)
    engine = start.Engine(_args(workdir))

    engine.restart()

    assert FakeChild.started == ['coordinator']
    engine.stop('test')


def _args(workdir):
    import argparse
    return argparse.Namespace(
        config='config.json', status='status.json',
        commands='commands.jsonl', results='results.json', db='trader.db')


def test_a_second_launcher_refuses_the_port_instead_of_being_invisible(
        workdir, monkeypatch, capsys):
    """The failure this exists for: the last instance is still running,
    the browser goes on being served by THAT one, and a pull looks like
    it did nothing however many times it is run — old page, old engine,
    and nothing on screen to say so."""
    import socket
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.bind(('127.0.0.1', 0))
    # Backlog of 5, not 1, and the number is load-bearing on Windows.
    #
    # This stand-in never calls accept(), so every probe stays queued.
    # `port_in_use` is called TWICE here - once by the assert below and
    # once inside main() - and Linux quietly allows backlog+1 waiting,
    # so a backlog of 1 held both and the test passed there.
    #
    # Windows holds exactly `backlog`. The second probe could not
    # complete, port_in_use answered False, and main() went on to start
    # a REAL engine in the tmp directory: a web child that cannot import
    # ibtrader, restarted forever on a backoff that caps at 30s. That
    # is the fourteen minutes the suite appeared to hang for.
    #
    # A real second instance is a running server that accepts, so its
    # backlog never fills. Five keeps the stand-in honest to that.
    listener.listen(5)
    port = listener.getsockname()[1]
    try:
        assert start.port_in_use('127.0.0.1', port) is True

        monkeypatch.setattr(sys, 'argv',
                            ['start.py', '--web-port', str(port)])
        code = start.main()

        assert code == 1
        printed = capsys.readouterr().out
        assert 'ALREADY IN USE' in printed
        assert 'Close the other black window' in printed
        # ...and the way to run a second one on purpose.
        assert f'--web-port {port + 1}' in printed
    finally:
        listener.close()

    # The control: a free port is not refused.
    assert start.port_in_use('127.0.0.1', port) is False




# --- Opening the screen -------------------------------------------------
#
#     A desk reported ERR_CONNECTION_REFUSED at every start, then TWO
#     windows on one screen. Both came from the same line: a fixed
#     sleep(2) before opening the browser.

def test_the_window_waits_for_the_server_rather_than_a_fixed_two_seconds():
    """The port is the only honest signal. How long the web child takes
    to import Flask, read the config and bind is a property of the
    machine, not a number anybody can pick - and on a PC that had just
    run the safety tests, two seconds was not enough."""
    import start
    calls = {'slept': 0.0}
    clock = {'t': 0.0}

    def sleep(seconds):
        calls['slept'] += seconds
        clock['t'] += seconds

    # Answering on the fourth look, not the first.
    looks = {'n': 0, 'url': None}

    def busy(url):
        looks['n'] += 1
        looks['url'] = url
        return looks['n'] >= 4

    assert start.wait_until_serving('127.0.0.1', 8000, sleep=sleep,
                                    now=lambda: clock['t'], probe=busy)
    assert looks['n'] == 4
    assert calls['slept'] > 0        # it waited, rather than spinning
    # It asks for the PAGE. A bare TCP connect succeeds from the moment
    # the server binds, which is before it can answer anything.
    assert looks['url'] == 'http://127.0.0.1:8000/'


def test_control_a_server_that_never_comes_up_opens_no_window():
    """The control: it must give up and SAY so. A window opened onto a
    port with nothing behind it is the refused-connection page the
    trader was shown, and the natural fix - opening the app by hand -
    is what left two windows on the screen."""
    import start
    clock = {'t': 0.0}

    def sleep(seconds):
        clock['t'] += seconds

    assert start.wait_until_serving('127.0.0.1', 8000, timeout=5.0,
                                    sleep=sleep, now=lambda: clock['t'],
                                    probe=lambda url: False) is False


def test_a_pwa_desk_can_stop_a_second_window_opening(tmp_path):
    """A trader who has installed the page as a PWA already has a
    window, in their own browser profile. This start cannot see it and
    would open a second one beside it."""
    import json as _json
    import start
    path = tmp_path / 'config.json'
    path.write_text(_json.dumps(
        {'settings': {'OPEN_WINDOW_ON_START': False}}), encoding='utf-8')
    assert start.open_window_wanted(str(path)) is False
    path.write_text(_json.dumps(
        {'settings': {'OPEN_WINDOW_ON_START': 'false'}}), encoding='utf-8')
    assert start.open_window_wanted(str(path)) is False


def test_control_the_window_opens_when_nothing_says_otherwise(tmp_path):
    """The control, and it covers the cases that matter more than the
    setting: a config with no such key, a config that will not parse,
    and no config at all. A trader whose config has a problem still
    needs the screen that fixes it."""
    import json as _json
    import start
    path = tmp_path / 'config.json'
    path.write_text(_json.dumps({'settings': {}}), encoding='utf-8')
    assert start.open_window_wanted(str(path)) is True
    path.write_text('{ not json', encoding='utf-8')
    assert start.open_window_wanted(str(path)) is True
    assert start.open_window_wanted(str(tmp_path / 'nope.json')) is True


def test_a_page_that_answers_with_an_error_still_counts_as_up():
    """A 404 or a 500 is a SERVED page. The screen is what shows the
    reason, so refusing to open the window over it would hide the only
    diagnosis there is - and leave the trader with nothing at all
    rather than a page with the fault written on it."""
    import urllib.error
    import start

    def raises_http(url, timeout=None):
        raise urllib.error.HTTPError(url, 500, 'boom', {}, None)

    import urllib.request
    original = urllib.request.urlopen
    urllib.request.urlopen = raises_http
    try:
        assert start.page_is_served('http://127.0.0.1:8000/') is True
    finally:
        urllib.request.urlopen = original


def test_control_a_refused_connection_is_not_up():
    """The control. The point of the probe is to tell those apart."""
    import start
    import urllib.request
    original = urllib.request.urlopen

    def refused(url, timeout=None):
        raise ConnectionRefusedError('nothing listening')

    urllib.request.urlopen = refused
    try:
        assert start.page_is_served('http://127.0.0.1:8000/') is False
    finally:
        urllib.request.urlopen = original


def test_the_launcher_says_when_it_is_the_one_opening_a_window():
    """So a refused page can be attributed. If this line is not above
    it in the black window, the window came from somewhere else - a
    pinned tab, a restored session, or a PWA Windows starts at
    sign-in."""
    source = (Path(__file__).resolve().parent.parent /
              'start.py').read_text(encoding='utf-8')
    assert "print('[launcher] opening the screen now')" in source
    assert source.index('opening the screen now') < \
        source.index('appwindow.open_window(url)')


def _batch_lines():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    with open(os.path.join(root, 'START-TRADING.bat'), encoding='utf-8') as f:
        return f.read().splitlines(), root


def test_every_label_in_the_launcher_is_unique_and_every_goto_lands():
    """`goto :x` jumps to the FIRST `:x`. A label written twice once sent
    every start straight into "The engine has NOT been started" - with
    nothing above it to read."""
    import re
    lines, _ = _batch_lines()
    labels = [line.strip()[1:].lower() for line in lines
              if re.match(r'^\s*:[A-Za-z_]', line)]
    assert len(labels) == len(set(labels)), labels
    targets = re.findall(r'goto\s+:?([A-Za-z_]\w*)', '\n'.join(lines),
                         flags=re.I)
    for target in targets:
        if target.lower() == 'eof':
            continue
        assert target.lower() in labels, f'goto {target}: no such label'


def test_CONTROL_a_duplicated_label_is_caught():
    import re
    lines = ['goto :tests', ':tests', 'echo refused', ':tests']
    labels = [line.strip()[1:] for line in lines
              if re.match(r'^\s*:[A-Za-z_]', line)]
    assert len(labels) != len(set(labels))


def test_the_launcher_reaches_the_safety_tests():
    """Nothing between the dependency check and the safety tests may
    stop the start: the lines that run are in order, and no `exit`
    stands between them outside an error branch."""
    lines, _ = _batch_lines()
    text = '\n'.join(lines)
    deps = text.index('Checking dependencies...')
    tests = text.index('-m pytest tests -q')
    between = text[deps:tests]
    # Every exit in between sits inside an `if errorlevel` block.
    depth = 0
    for line in between.splitlines():
        stripped = line.strip().lower()
        depth += stripped.count('(') - stripped.count(')')
        if stripped.startswith('exit'):
            assert depth > 0, 'an exit outside an error branch'


def test_batch_files_check_out_with_windows_line_endings():
    _, root = _batch_lines()
    with open(os.path.join(root, '.gitattributes'), encoding='utf-8') as f:
        assert '*.bat text eol=crlf' in f.read()


# --- Auto restart -------------------------------------------------------
#
#     The launcher falling over while the desk is up exits CRASHED, and
#     START-TRADING.bat starts it again on that code ONLY: a refused
#     second copy (1) or a Ctrl+C (0) must never loop.

def _run_loop_raising(workdir, monkeypatch, error):
    calls = []

    def check(path):
        calls.append(path)
        raise error
    monkeypatch.setattr(start, 'check_config', check)
    monkeypatch.setattr(sys, 'argv', ['start.py', '--no-web',
                                      '--no-browser'])
    code = start.main()
    assert calls, 'the supervising loop never ran'
    return code


def test_a_launcher_that_falls_over_while_running_exits_crashed(
        workdir, monkeypatch):
    code = _run_loop_raising(workdir, monkeypatch, RuntimeError('boom'))
    assert code == start.CRASHED == 75


def test_CONTROL_a_ctrl_c_is_a_stop_not_a_crash(workdir, monkeypatch):
    code = _run_loop_raising(workdir, monkeypatch, KeyboardInterrupt())
    assert code in (0, None)


def test_the_batch_starts_the_desk_again_only_on_crashed():
    lines, _ = _batch_lines()
    text = '\n'.join(lines)
    run = text.index(':run_desk')
    branch = text.index('if errorlevel 75 if not errorlevel 76', run)
    assert text.index('start.py --config config.json', run) < branch
    assert 'goto run_desk' in text[branch:branch + 400]
    # The safety tests come before the loop: a restart never skips them
    # on a new build, and never re-runs them on the same one.
    assert text.index('-m pytest tests -q') < run


def test_auto_restart_on_and_off_touch_only_the_users_startup_entry():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    on = open(os.path.join(root, 'AUTO-RESTART-ON.bat'),
              encoding='utf-8').read()
    off = open(os.path.join(root, 'AUTO-RESTART-OFF.bat'),
               encoding='utf-8').read()
    entry = r'Programs\Startup'
    assert entry in on and entry in off
    assert 'START-TRADING.bat' in on      # the same start, tests first
    assert 'NEXUS IB.cmd' in on and 'NEXUS IB.cmd' in off
    for text in (on, off):
        text.encode('ascii')               # plain ASCII, like the launcher
        lowered = text.lower()
        for word in ('schtasks', 'reg add', 'runas', 'password'):
            assert word not in lowered, word


# --- Settings an old example pinned --------------------------------------

def test_the_old_examples_roll_warning_moves_to_ten_days(workdir):
    path = workdir / 'config.json'
    path.write_text(json.dumps({'accounts': {}, 'pairs': {}, 'settings': {
        'ROLL_WARN_DAYS': 5, 'MAX_QUOTE_AGE_SEC': 15}}), encoding='utf-8')
    moved = start.move_pinned_settings(str(path))
    assert moved and 'ROLL_WARN_DAYS 5 -> 10' in moved[0]
    saved = json.loads(path.read_text(encoding='utf-8'))['settings']
    assert saved['ROLL_WARN_DAYS'] == 10
    assert saved['MAX_QUOTE_AGE_SEC'] == 15          # untouched
    # Once only: the next start finds nothing to move.
    assert start.move_pinned_settings(str(path)) == []


def test_CONTROL_a_roll_warning_the_trader_chose_is_kept(workdir):
    path = workdir / 'config.json'
    path.write_text(json.dumps({'accounts': {}, 'pairs': {}, 'settings': {
        'ROLL_WARN_DAYS': 7}}), encoding='utf-8')
    assert start.move_pinned_settings(str(path)) == []
    saved = json.loads(path.read_text(encoding='utf-8'))['settings']
    assert saved['ROLL_WARN_DAYS'] == 7
