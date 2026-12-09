"""The web process: it renders, and it asks. It never trades.

The browser talks to this Flask app; trades are RECORDED by the
coordinator, which is the only process holding the price feed. Nothing
on this desk sends an order: the trader places every one in TT. Everything the
UI shows comes from the coordinator's status snapshot, and everything
it does goes out as a command through `commands.py` — which is executed
once and never replayed.

Two rules from the spec shape the endpoints here:

- **Symbol setup must work with the coordinator DOWN.** Otherwise the
  system deadlocks: the coordinator will not start until the symbols
  are right, and these are the tools for finding out. So the account
  and contract endpoints open a short-lived connection of their own to
  IB Gateway / TWS (with a different client ID from the engine's).
- **Never send the operator to a log for a decision already made.** A
  refusal carries the broker's — or the config's — own words, in the
  response body, for the panel to print.
"""

import calendar
import datetime
import json
import logging
import os
import re
import secrets
import threading
import sys
import time
from datetime import date
from urllib.parse import urlencode

from flask import Flask, jsonify, render_template, request

from . import analysis, atomicfile, config as cfg, diagnostics, fairvalue, \
    hedgeratio, signals, sizing, slippage
from . import report as trade_report
from .commands import CommandLog
from .legs import LocalLeg

#: How old the status file may be before the UI says the engine is not
#: running. Six polls at the default 0.3s: long enough not to flicker,
#: short enough that a dead coordinator is not mistaken for a quiet
#: market — which is the one confusion that gets orders clicked into a
#: screen nothing is behind.
STATUS_STALE_SEC = 2.0


def create_app(status_path='status.json', command_path='commands.jsonl',
               results_path='results.json', config_path='config.json',
               db_path='ibtrader.db'):
    app = Flask(__name__)
    # The TEMPLATE is compiled once and cached for the life of the
    # process unless this is on. A `git pull` therefore updated the CSS
    # and the JS — they are fetched by URL with a stamp — while the
    # HTML stayed on the version the process started with: new
    # handlers, old markup, elements missing, and a screen that looks
    # like the pull did not land. It is one file read per request, and
    # it makes a pull enough on its own.
    app.config['TEMPLATES_AUTO_RELOAD'] = True
    app.jinja_env.auto_reload = True
    commands = CommandLog(command_path)

    # --- the screen lock ---------------------------------------------
    #
    #     Enforced HERE, in the process that queues the orders. A lock
    #     drawn only in the browser is one that a refresh, a second tab
    #     or the developer console walks straight through - and what is
    #     on the other side of it places live trades.
    #
    #     The overlay in app.js is the courtesy; this is the guard.
    from . import screenlock as lockmod
    lock = lockmod.ScreenLock()
    env_path = os.path.join(os.path.dirname(os.path.abspath(config_path)),
                            '.env')

    def auto_lock_seconds():
        raw = cfg.load_raw(config_path)
        settings = dict(cfg.DEFAULT_SETTINGS)
        settings.update(raw.get('settings') or {})
        try:
            return float(settings.get('AUTO_LOCK_MINUTES') or 0) * 60.0
        except (TypeError, ValueError):
            return 0.0

    @app.before_request
    def refuse_while_locked():
        """THE GUARD ITSELF. Every state-changing request, in one place.

        Not a decorator on each route: a route added later would
        silently not be covered, and the one it would not cover is
        whichever one somebody adds in a hurry. A list of what is
        ALLOWED while locked is a list somebody has to defend.

        The idle check rides here too, on the polling the screen does
        anyway - so a browser that was closed without unlocking still
        finds the machine locked when it comes back.
        """
        bot_secret = app.config.get('BOT_SECRET')
        if bot_secret and secrets.compare_digest(
                request.headers.get('X-MT5Trader-Bot', ''), bot_secret):
            # The Telegram bot, from INSIDE this process (telegram.py).
            # The lock guards the desk PC; the bot has its own guard,
            # the allow-list of Telegram users, and this secret is made
            # fresh at start-up and never leaves the process.
            return None
        if request.method == 'GET':
            # Reading is not trading. The ladder goes on ticking behind
            # the overlay, exactly as it does behind TT's.
            lock.lock_if_idle(auto_lock_seconds())
            return None
        if request.path in ('/api/unlock', '/api/lock', '/api/pin'):
            return None
        if lock.locked:
            return jsonify({
                'ok': False, 'locked': True,
                'error': 'The screen is locked. Enter the PIN to trade.'
            }), 423
        lock.touch()
        return None

    @app.get('/api/lock')
    def api_lock_state():
        return jsonify({'locked': lock.locked,
                        'pin_set': lock.pin_is_set(),
                        'auto_lock_sec': auto_lock_seconds(),
                        'idle_sec': lock.idle_seconds()})

    @app.post('/api/lock')
    def api_lock():
        lock.lock()
        return jsonify({'ok': True, 'locked': True})

    @app.post('/api/unlock')
    def api_unlock():
        payload = request.get_json(silent=True) or {}
        ok, reason = lock.unlock(payload.get('pin'))
        return (jsonify({'ok': True, 'locked': False}) if ok
                else (jsonify({'ok': False, 'error': reason}), 403))

    @app.post('/api/pin')
    def api_set_pin():
        """Set or change the PIN.

        Changing it needs the CURRENT one. Setting the first one does
        not - there is nothing to prove yet, and a machine that has to
        be unlocked before it can be given a lock is a machine nobody
        can start using.
        """
        payload = request.get_json(silent=True) or {}
        if lock.pin_is_set():
            if lock.locked:
                return jsonify({'ok': False, 'error': 'Unlock the screen '
                                'before changing its PIN.'}), 423
            if not lockmod.verify_pin(payload.get('current'),
                                      lockmod.stored_hash()):
                return jsonify({'ok': False,
                                'error': 'The current PIN is wrong.'}), 403
        problem = lockmod.check_new_pin(payload.get('pin'),
                                        payload.get('again'))
        if problem:
            return jsonify({'ok': False, 'error': problem}), 400
        # The HASH, into .env, beside the account passwords. The PIN
        # itself is not written anywhere and is not in this response.
        cfg.write_env_value(env_path, lockmod.PIN_ENV_KEY,
                            lockmod.hash_pin(payload.get('pin')))
        lock.touch()
        return jsonify({'ok': True, 'pin_set': True})

    def store():
        """A read-only view of the coordinator's database.

        Opened per request rather than held: SQLite in WAL mode lets a
        reader in while the writer works, and a connection kept across
        requests in a threaded server is a connection used from the
        wrong thread.
        """
        from .database import Store
        try:
            return Store(db_path)
        except Exception as e:
            logging.error('the journal could not be opened: %s', e)
            return None

    #: The snapshot is re-read only when the FILE has changed. The
    #: browser polls three times a second and every tab polls
    #: separately, so the file is opened constantly — and on Windows an
    #: open file is one the coordinator's own `os.replace` cannot land
    #: on, which failed its whole poll (WinError 5). Two things keep
    #: this side of it out of the way: `os.stat` does not hold the file
    #: at all, so asking "has it changed?" is free; and the read itself
    #: goes through `atomicfile.read_text`, which opens share-delete so
    #: the publish lands underneath it.
    cache = {'stamp': None, 'body': None, 'path': None}

    def read_json(path, default=None):
        return atomicfile.read_json(path, default)

    def read_status_file():
        try:
            stat = os.stat(status_path)
            stamp = (stat.st_mtime_ns, stat.st_size)
        except OSError:
            stamp = None
        if cache['path'] == status_path and cache['stamp'] == stamp \
                and stamp is not None:
            return cache['body']
        body = read_json(status_path)
        cache.update({'stamp': stamp, 'body': body, 'path': status_path})
        return body

    def held_reasons():
        """What the launcher is holding the engine for, read from the
        same config by the same rules (`config.engine_hold_reasons`).
        Only asked while the engine is not up, so it costs nothing in
        the normal case."""
        try:
            return cfg.engine_hold_reasons(cfg.load_raw(config_path))
        except Exception:
            return []

    def waiting_note(held):
        # What to DO comes first: the banner is one line, and the
        # path in the reason can be long enough to push it off the end.
        return ('the engine is waiting — open Exchanges to fix its setup; '
                'it starts by itself once that is right. ' + held[0])

    def recorded_fills(db, positions, now):
        """The recorded legs over the positions' lives (a day either
        side). [] when the journal cannot be read."""
        try:
            first = min((p.get('opened_at') or now for p in positions),
                        default=now)
            return db.fills(ours_only=True,
                            since_ms=int((first - 86400.0) * 1000),
                            limit=200000)
        except Exception as e:
            logging.error('the fills could not be read: %s', e)
            return []

    def ibkr_net(db, positions, now):
        """(positions, their recorded fills, no ledger). A recorded trade
        is net of the commission and fees ENTERED for its pair; there is
        no broker ledger to re-price it from."""
        return positions, recorded_fills(db, positions, now), None

    def attach_fees(db, body, positions, now, fills=None, bills=None):
        """The fees per trade, from the recorded legs. No broker ledger
        and no balance: the account section is None."""
        try:
            if fills is None:
                fills = recorded_fills(db, positions, now)
            body['fee_tally'] = analysis.attach_fills(
                body.get('journal'), positions, fills, None)
            body['fee_tally']['expected_bp'] = None
        except Exception as e:
            logging.error('the fills could not be matched: %s', e)
            body['fee_tally'] = None
        body['account'] = None

    def start_capital(balance, closed):
        """The capital at the START of a period, from the balance now:
        less what the period's closed trades made, and less the open
        P&L the balance holds now. Money moved in or out of the account
        in the period is not known here and is not taken off."""
        made = sum(float(p.get('realized_pnl') or 0.0) for p in closed)
        open_pnl = 0.0
        for row in ((status() or {}).get('pairs') or {}).values():
            try:
                open_pnl += float((row or {}).get('open_pnl') or 0.0)
            except (TypeError, ValueError):
                continue
        start = balance - made - open_pnl
        return round(start, 2) if start > 0 else balance

    def attach_notes(db, body):
        """Each journal row's note from the trader, where there is one."""
        try:
            notes = db.notes(with_time=True)
        except Exception as e:
            logging.error('trade notes could not be read: %s', e)
            return
        for row in body.get('journal') or ():
            note, at = notes.get(str(row.get('position_id'))) or ('', None)
            row['note'], row['note_at'] = note, at

    def track_record_since(raw):
        """The track record's start as a UTC timestamp, from the
        TRACK_RECORD_FROM setting; None when it is not set."""
        text = str((raw.get('settings') or {}).get('TRACK_RECORD_FROM')
                   or '').strip()
        if not text:
            return None
        try:
            return float(calendar.timegm(time.strptime(text, '%Y-%m-%d')))
        except ValueError:
            return None

    def track_record(raw, positions, start, capital, capital_source):
        """(live positions, testing summary, period start, equity at the
        start): the trades before the track record's start set aside as
        the testing period, and the equity the time-weighted return is
        chained from - the balance now less everything closed since the
        period began, where the capital IS the balance."""
        since = track_record_since(raw)
        live, test = analysis.split_track_record(positions, since)
        period_start = start
        if since is not None and (period_start is None
                                  or since > period_start):
            period_start = since
        if period_start is None:
            opened = [p.get('opened_at') for p in live if p.get('opened_at')]
            period_start = min(opened) if opened else None
        equity = capital
        if capital and capital_source == 'balance':
            closed = sum(float(p.get('realized_pnl') or 0.0) for p in live
                         if p.get('closed_at') is not None)
            equity = capital - closed
        return (live, analysis.testing_summary(test, since), period_start,
                equity)

    def desk_capital(raw):
        """THE CAPITAL returns are read against: the CAPITAL_MANAGED
        setting. There is no broker balance behind this desk, so without
        it returns are not priced (capital, 'set' | None)."""
        try:
            typed = max(0.0, float((raw.get('settings') or {}).get(
                'CAPITAL_MANAGED') or 0.0))
        except (TypeError, ValueError):
            typed = 0.0
        if typed:
            return typed, 'set'
        return 0.0, None

    def status():
        snapshot = read_status_file()
        if snapshot is None:
            held = held_reasons()
            if held:
                # Not "down": WAITING, and for something a person can
                # fix on this screen. Said, with where to fix it.
                return {'engine': 'down', 'engine_held': held,
                        'engine_note': waiting_note(held),
                        'pairs': {}, 'accounts': {}}
            return {'engine': 'down',
                    'engine_note': ('the coordinator is not running — no '
                                    'prices, and a click would go nowhere'),
                    'pairs': {}, 'accounts': {}}
        age = time.time() - (snapshot.get('at') or 0)
        snapshot['status_age_sec'] = age
        if age > STATUS_STALE_SEC:
            snapshot['engine'] = 'stalled'
            held = held_reasons()
            if held:
                # The launcher stopped the engine over a config change
                # it will not run on. The last snapshot is still on disk,
                # so the screen must say plainly that none of it is live.
                snapshot['engine_held'] = held
                snapshot['engine_note'] = (
                    waiting_note(held) + ' Nothing on this screen is live.')
            else:
                snapshot['engine_note'] = (
                    f'the last snapshot is {age:.1f}s old — the coordinator '
                    f'has stopped or is stuck. Nothing on this screen is '
                    f'live.')
        else:
            snapshot['engine'] = 'up'
        return snapshot

    # -- what the panels render from ---------------------------------------

    def asset_version():
        """A stamp that changes when the screen's own files change.

        Without it a browser serves the CSS and JS it cached last week
        against today's HTML — which is not merely stale, it is MIXED:
        new markup with old handlers, and one missing element takes out
        every button wired after it. `git pull` then has to be followed
        by a hard refresh that nobody remembers, and the screen looks
        broken in ways that are nowhere in the code.
        """
        newest = 0.0
        for name in ('static/app.js', 'static/settings.js',
                     'static/managed.js', 'static/scanner.js',
                     'static/calendar.js', 'static/picker.js',
                     'static/ladder.css', 'static/desk.css',
                     'templates/index.html', 'static/risk.js',
                     'static/risk.css', 'templates/risk.html'):
            path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                name)
            try:
                newest = max(newest, os.path.getmtime(path))
            except OSError:
                pass
        return str(int(newest))

    @app.get('/')
    def index():
        response = app.make_response(
            render_template('index.html', asset_version=asset_version()))
        # The PAGE itself is never cached: it carries the stamp that
        # tells the browser whether its cached CSS and JS are current.
        response.headers['Cache-Control'] = 'no-store'
        return response

    @app.get('/risk')
    def risk_page():
        """The book's risk: its own page, read from the same status."""
        response = app.make_response(
            render_template('risk.html', asset_version=asset_version()))
        response.headers['Cache-Control'] = 'no-store'
        return response

    @app.get('/api/status')
    def api_status():
        # The lock rides on the poll the screen already makes, rather
        # than a second one of its own. The overlay has to appear the
        # instant the auto-lock fires, and a screen that learns it is
        # locked one poll late is a screen somebody clicked on.
        snapshot = status()
        snapshot['lock'] = {'locked': lock.locked,
                            'pin_set': lock.pin_is_set(),
                            'auto_lock_sec': auto_lock_seconds()}
        return jsonify(snapshot)

    @app.get('/api/chart/<path:key>')
    def api_chart(key):
        """One ladder's chart: its spread and the Algo's z over the
        last `minutes`, as the engine last wrote them. Read-only."""
        from .chart import chart_path
        try:
            minutes = max(1.0, min(float(request.args.get('minutes', 60)),
                                   120.0))
        except ValueError:
            minutes = 60.0
        body = read_json(chart_path(status_path)) or {}
        series = (body.get('pairs') or {}).get(key)
        if series is None:
            return jsonify({'ok': True, 'candles': [], 'minutes': minutes,
                            'note': 'no prices for this ladder yet \u2014 '
                                    'the chart fills while the engine '
                                    'runs'})
        at = body.get('at')
        candles = series.get('candles') or []
        if at is not None:
            since = float(at) - minutes * 60.0
            candles = [c for c in candles if c.get('t', 0) >= since]
        lows = [c['l'] for c in candles if c.get('l') is not None]
        highs = [c['h'] for c in candles if c.get('h') is not None]
        return jsonify(dict(series, ok=True, at=at, minutes=minutes,
                            candles=candles,
                            spread_min=min(lows) if lows else None,
                            spread_max=max(highs) if highs else None))

    @app.get('/api/chart_history/<path:key>')
    def api_chart_history(key):
        """One ladder's 15m / 1h / 4h candles, as the engine last fetched
        them from MT5 - or that there are none yet, so the screen asks
        the engine for them. Read-only."""
        from .chart import history_path
        tf = request.args.get('tf', '15')
        body = (read_json(history_path(status_path)) or {}).get(
            f'{key}#{tf}')
        if not body:
            return jsonify({'ok': False, 'missing': True})
        return jsonify(body)

    # -- the screen's layout, kept on the desk -------------------------------
    #
    # Where each window sits, its size, and which tools (charts, the
    # calculator, the monitor) are open. The browser keeps its own copy;
    # this one survives a cleared cache and follows the desk to another
    # browser. A preference, never state the engine reads.

    def layout_path():
        return os.path.join(os.path.dirname(os.path.abspath(config_path)),
                            'screen_layout.json')

    @app.get('/api/layout')
    def api_layout():
        return jsonify({'ok': True,
                        'layout': read_json(layout_path(), None)})

    @app.post('/api/layout')
    def api_save_layout():
        payload = request.get_json(silent=True) or {}
        layout = payload.get('layout')
        if not isinstance(layout, dict):
            return jsonify({'ok': False, 'error': 'a layout is an object'}), 400
        body = json.dumps(layout)
        if len(body) > 200000:
            return jsonify({'ok': False, 'error': 'layout too large'}), 400
        path = layout_path()
        tmp = f'{path}.{os.getpid()}.{threading.get_ident()}.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            f.write(body)
        if not atomicfile.replace(tmp, path):
            try:
                os.remove(tmp)
            except OSError:
                pass
            return jsonify({'ok': False, 'error': 'could not be written'}), 503
        return jsonify({'ok': True})

    @app.get('/api/config')
    def api_config():
        raw = cfg.load_raw(config_path)
        # The password is a NAME here, never a value (spec §10).
        return jsonify(raw)

    # -- what a click does --------------------------------------------------

    @app.post('/api/command')
    def api_command():
        payload = request.get_json(silent=True) or {}
        kind = payload.get('kind')
        if not kind:
            return jsonify({'ok': False, 'error': 'a command needs a kind'}), 400
        snapshot = status()
        if snapshot.get('engine') != 'up' and kind not in ('set_pair',):
            # Refuse rather than queue: a command written while nothing
            # is running would be executed by whatever starts next, at
            # prices from another hour.
            return jsonify({'ok': False, 'error': snapshot['engine_note']}), 409
        command_id = commands.submit(kind, payload.get('payload'))
        return jsonify({'ok': True, 'id': command_id})

    @app.get('/api/result/<command_id>')
    def api_result(command_id):
        results = read_json(results_path, {}) or {}
        result = results.get(command_id)
        if result is None:
            return jsonify({'ok': None, 'pending': True})
        return jsonify(result)

    @app.get('/api/settings')
    def api_settings():
        """Every tunable, with its default beside it.

        A guessed number gets corrected from measurement, and that needs
        it on screen first.
        """
        raw = cfg.load_raw(config_path)
        settings = dict(cfg.DEFAULT_SETTINGS)
        settings.update(raw.get('settings') or {})
        from .commands import CommandRunner
        return jsonify({'settings': settings,
                        'defaults': cfg.DEFAULT_SETTINGS,
                        'hot': sorted(CommandRunner.HOT_SETTINGS),
                        'structural': list(cfg.STRUCTURAL_SETTINGS)})

    @app.post('/api/settings')
    def api_save_settings():
        """Save settings, and make the hot ones true NOW.

        Written to config.json so they survive a restart, and pushed to
        the running coordinator as a command so the next click already
        obeys them. A setting that only takes effect on restart says so
        rather than looking applied.
        """
        payload = request.get_json(silent=True) or {}
        fields = payload.get('fields') or {}
        unknown = [name for name in fields if name not in cfg.DEFAULT_SETTINGS]
        if unknown:
            return jsonify({'ok': False,
                            'error': 'not a setting: ' + ', '.join(unknown)}), 400
        if 'TRACK_RECORD_FROM' in fields:
            text = str(fields.get('TRACK_RECORD_FROM') or '').strip()
            try:
                if text:
                    time.strptime(text, '%Y-%m-%d')
            except ValueError:
                return jsonify({'ok': False, 'error': 'the track record '
                                'starts on a date: YYYY-MM-DD'}), 400
            fields['TRACK_RECORD_FROM'] = text
        raw = cfg.load_raw(config_path)
        raw.setdefault('settings', {}).update(fields)
        cfg.save_raw(config_path, raw)

        from .commands import CommandRunner
        hot = {name: value for name, value in fields.items()
               if name in CommandRunner.HOT_SETTINGS}
        if hot and status().get('engine') == 'up':
            commands.submit('set_setting', {'fields': hot})
        cold = [name for name in fields if name not in hot]
        return jsonify({'ok': True, 'applied_now': sorted(hot),
                        'restart_required': sorted(cold)})

    # -- the journal: Fills, as the BROKER reported them ------------------

    @app.get('/api/fills')
    def api_fills():
        """The trade journal.

        Read from MT5's own deal history, so it carries the trader's
        manual terminal clicks as well as ours — `is_ours` says which is
        which. This is the record that survives the process.
        """
        db = store()
        if db is None:
            return jsonify({'ok': False,
                            'error': 'the journal database could not be '
                                     'opened — fills are still at the '
                                     'broker, but this table cannot show '
                                     'them'}), 503
        pair_key = request.args.get('pair') or None
        account = request.args.get('account') or None
        ours = request.args.get('ours') == '1'
        limit = min(int(request.args.get('limit', 200)), 2000)
        fills = db.fills(pair_key=pair_key, account=account, ours_only=ours,
                         limit=limit)
        return jsonify({'ok': True, 'fills': fills,
                        'totals': db.fill_totals(pair_key,
                                                 ours_only=ours)})

    @app.get('/api/fills.csv')
    def api_fills_csv():
        """The same rows, for a spreadsheet. Broker time first, because
        that is the column that has to line up with MT5's History."""
        import csv
        import io
        db = store()
        if db is None:
            return 'the journal database could not be opened', 503
        fills = db.fills(pair_key=request.args.get('pair') or None,
                         limit=int(request.args.get('limit', 5000)))
        buffer = io.StringIO()
        columns = ['broker_time_ms', 'server_offset_s', 'account', 'symbol',
                   'pair_key', 'leg', 'side', 'entry', 'order_type', 'volume',
                   'price', 'commission', 'swap', 'profit', 'deal_id',
                   'order_id', 'position_ticket', 'is_ours', 'comment']
        writer = csv.DictWriter(buffer, fieldnames=columns,
                                extrasaction='ignore')
        writer.writeheader()
        for fill in fills:
            writer.writerow(fill)
        return (buffer.getvalue(), 200,
                {'Content-Type': 'text/csv',
                 'Content-Disposition': 'attachment; filename=fills.csv'})

    # -- the slippage report, over a real session --------------------------

    def slippage_report():
        """Build the report, or say why it cannot be built.

        Everything it needs is already recorded: the positions table
        holds the measured slippage at both ends, the status snapshot
        holds the measured broker offset that cuts the session, and the
        journal holds what the broker filled over the same stretch. This
        assembles them; it computes no price of its own.
        """
        db = store()
        if db is None:
            return None, ('the database could not be opened — the session '
                          'report is built from recorded positions, and '
                          'there are none to read')
        raw = cfg.load_raw(config_path)
        settings = dict(cfg.DEFAULT_SETTINGS)
        settings.update(raw.get('settings') or {})
        snapshot = status()
        offset = ((snapshot.get('broker_clock') or {}).get('offset_sec'))
        if str(settings.get('MARKET_HOURS', 'SESSION')).upper() == '24/7':
            # Round the clock: the last 24 hours, not a session cut at
            # an MT5 desk's 16:55.
            window = slippage.rolling_window(time.time())
        else:
            window = slippage.session_window(
                time.time(), offset,
                settings.get('OVERNIGHT_CLOSE_HOUR', 16),
                settings.get('OVERNIGHT_CLOSE_MINUTE', 55))
        if request.args.get('session') == 'all':
            window = dict(window, **{
                'from': None,
                'label': 'every session recorded',
                'note': ('every position in the database, not one session '
                         '— sessions are not comparable across a change of '
                         'symbol, ratio or clip size')})
        pair_key = request.args.get('pair') or None
        positions = db.positions_between(window['from'], window['to'],
                                         pair_key=pair_key)
        names = {key: (pair or {}).get('name') or key
                 for key, pair in (raw.get('pairs') or {}).items()}
        body = slippage.report(positions, window=window, names=names)
        # Where the prices came from: IBKR, and which app answered.
        body['account_info'] = {
            name: {'login': None,
                   'broker': ('IBKR ' + str((info or {}).get('app') or ''))
                   .strip()}
            for name, info in (snapshot.get('accounts') or {}).items()}
        # The journal over the SAME window, as the check on coverage.
        # Recorded fills are stamped in UTC (server offset 0) - W3 shifted
        # this window by an MT5 broker's clock, which on this desk moved
        # it off the fills for part of every day and failed the start-up
        # tests at those hours.
        shift = 0.0
        from_ms = None if window['from'] is None else \
            (window['from'] * 1000.0 + shift)
        try:
            body['journal'] = db.fills_between(
                from_ms, window['to'] * 1000.0 + shift, ours_only=True)
        except Exception as e:                    # a journal mid-write
            logging.error('the journal could not be counted: %s', e)
            body['journal'] = None
        # Maker or taker is a broker's answer; a recorded trade has none.
        body['fill_quality'] = None
        return body, None

    # -- the Analysis tab ------------------------------------------------------

    @app.get('/report')
    def trading_report():
        """The Analysis tab's record as a printable report: the same
        trades, period (`days`) and ladder (`pair`), laid out for A4 and
        the browser's Print / Save as PDF, with the logo on top."""
        db = store()
        if db is None:
            return 'the database could not be opened', 503
        try:
            days = float(request.args.get('days', 7))
        except ValueError:
            days = 7.0
        pair_key = request.args.get('pair') or None
        now = time.time()
        start = None if days <= 0 else now - days * 86400.0
        positions = db.positions_between(start, None, pair_key=pair_key)
        # Net P&L on the fees entered for Orient.
        positions, fills, bills = ibkr_net(db, positions, now)
        events = db.events_between(('algo_signal', 'algo_order'), start)
        if pair_key:
            events = [e for e in events if e.get('pair_key') == pair_key]
        raw = cfg.load_raw(config_path)
        names = {key: (pair or {}).get('name') or key
                 for key, pair in (raw.get('pairs') or {}).items()}
        capital, capital_source = desk_capital(raw)
        positions, testing, period_start, start_equity = track_record(
            raw, positions, start, capital, capital_source)
        body = analysis.report(positions, events, now=now, capital=capital,
                               start_equity=start_equity,
                               period_start=period_start)
        body['testing'] = testing
        body.setdefault('summary', {})['capital_source'] = capital_source
        analysis.number_trades(body, analysis.trade_numbers(
            db.positions_between(None, None)))
        attach_notes(db, body)
        attach_fees(db, body, positions, now, fills, bills)
        # VOLUME over the report's period, opening and closing deals
        # apart, instrument by instrument.
        try:
            # The same window as the statistics: from the period's (or
            # the track record's) start, to now.
            since = (period_start if period_start is not None
                     else start if start is not None
                     else min((p.get('opened_at') or now
                               for p in positions), default=now))
            deals = db.fills(pair_key=pair_key, ours_only=True,
                             since_ms=int((since - 86400.0) * 1000),
                             limit=200000)
            sizes = analysis.contract_sizes(
                (status() or {}).get('pairs'),
                db.positions_between(now - 400 * 86400.0, None))
            body['volume'] = analysis.notional_traded(
                deals, sizes, now, date='period',
                date_ms=(int(since * 1000), int(now * 1000) + 1))[
                    'total'].get('date')
            if body['volume']:
                body['volume']['window'] = (since, now)
        except Exception as e:
            logging.error('volume could not be read: %s', e)
            body['volume'] = None
        folder = os.path.dirname(os.path.abspath(config_path))
        pnl = request.args.get('pnl') or 'show'

        def link(mode):
            query = dict(request.args.items(), pnl=mode)
            return '/report?' + urlencode(query)
        if request.args.get('view') == 'client':
            # Returns only: never what was traded, or how often. Built on
            # its own: the trades CLOSED in the period (a result belongs
            # to the period it was realised in), and the capital as it
            # stood at the period's START.
            closed = [p for p in db.positions_between(
                None if start is None else start - 400 * 86400.0, None,
                pair_key=pair_key)
                if p.get('closed_at') is not None
                and (start is None or p['closed_at'] >= start)]
            closed, _fills, _bills = ibkr_net(db, closed, now)
            # The CLIENT sees the track record only: the testing period
            # is not theirs to be shown.
            since = track_record_since(raw)
            closed = [p for p in closed if since is None
                      or (p.get('opened_at') or 0) >= since]
            base, base_source = capital, capital_source
            if capital_source == 'balance' and capital:
                base = start_capital(capital, closed)
                base_source = 'balance at the start'
            client_start = start if since is None else max(start or since,
                                                            since)
            client = analysis.report(closed, now=now, capital=base,
                                     period_start=client_start)
            client.setdefault('summary', {})['capital_source'] = base_source
            page = trade_report.render_client(
                client, days, now, logo=trade_report.logo_html(folder),
                pnl=pnl, link=link)
        else:
            page = trade_report.render(body, names, days, pair_key, now,
                                       logo=trade_report.logo_html(folder),
                                       pnl=pnl, link=link)
        response = app.make_response(page)
        response.headers['Content-Type'] = 'text/html; charset=utf-8'
        response.headers['Cache-Control'] = 'no-store'
        return response

    CALENDAR_KEYS = ('BLS_API_KEY', 'EIA_API_KEY')

    @app.get('/api/calendar/keys')
    def calendar_keys():
        """Whether the BLS and EIA keys are saved - never their values."""
        env_path = os.path.join(os.path.dirname(
            os.path.abspath(config_path)) or '.', '.env')
        try:
            from dotenv import dotenv_values
            saved = dotenv_values(env_path)
        except Exception:
            saved = {}
        return jsonify({'ok': True, 'keys': {
            k: bool(saved.get(k) or os.environ.get(k))
            for k in CALENDAR_KEYS}})

    @app.post('/api/calendar/keys')
    def calendar_keys_save():
        """The free BLS and EIA keys, into .env. Used from the next read,
        no restart."""
        payload = request.get_json(silent=True) or {}
        env_path = os.path.join(os.path.dirname(
            os.path.abspath(config_path)) or '.', '.env')
        saved = []
        for key in CALENDAR_KEYS:
            value = str(payload.get(key) or '').strip()
            if not value:
                continue
            if not re.fullmatch(r'[A-Za-z0-9_-]{8,128}', value):
                return jsonify({'ok': False, 'error': f'{key} does not look '
                                f'like a key'}), 400
            cfg.write_env_value(env_path, key, value)
            os.environ[key] = value
            saved.append(key)
        return jsonify({'ok': True, 'saved': saved})

    @app.get('/api/analysis')
    def api_analysis():
        """The Analysis tab, built from what is recorded: the positions
        table (with each trade's extremes), the Algo's audit trail for
        its z at both ends, the what-if shadows and the excursion
        counters. Computes no price of its own.

        `days`: trades OPENED in the last N days (0 = every one kept).
        `zone_days`: the SIGMA ZONE track's own range, which is a
            different question and has its own dropdown — the zone rows
            are a tick-by-tick record and a day of them is the usual
            read, where a day of trades is usually none. Filtered in
            the query (see `Store.zone_events`), never by handing the
            browser everything and throwing most of it away.
        `pair`: one ladder, or all.
        """
        db = store()
        if db is None:
            return jsonify({'ok': False,
                            'error': 'the database could not be opened'}), 503
        try:
            days = float(request.args.get('days', 7))
        except ValueError:
            days = 7.0
        pair_key = request.args.get('pair') or None
        now = time.time()
        start = None if days <= 0 else now - days * 86400.0
        positions = db.positions_between(start, None, pair_key=pair_key)
        # Net P&L on the fees entered for Orient.
        positions, fills, bills = ibkr_net(db, positions, now)
        events = db.events_between(('algo_signal', 'algo_order'), start)
        if pair_key:
            events = [e for e in events if e.get('pair_key') == pair_key]
        shadows = db.shadows(since=start, pair_key=pair_key)
        excursions = db.excursions()
        if pair_key:
            excursions = {k: v for k, v in excursions.items()
                          if k == pair_key}
        raw = cfg.load_raw(config_path)
        names = {key: (pair or {}).get('name') or key
                 for key, pair in (raw.get('pairs') or {}).items()}
        capital, capital_source = desk_capital(raw)
        positions, testing, period_start, start_equity = track_record(
            raw, positions, start, capital, capital_source)
        body = analysis.report(positions, events, shadows, excursions, now,
                               capital=capital, start_equity=start_equity,
                               period_start=period_start)
        body['testing'] = testing
        body['track_record_from'] = (raw.get('settings') or {}).get(
            'TRACK_RECORD_FROM') or ''
        body.setdefault('summary', {})['capital_source'] = capital_source
        # TRADE NO, over the whole record: a trade keeps its number in
        # every window and on every ladder filter.
        analysis.number_trades(body, analysis.trade_numbers(
            db.positions_between(None, None)))
        attach_notes(db, body)
        attach_fees(db, body, positions, now, fills, bills)
        try:
            zone_days = float(request.args.get('zone_days', 1))
        except ValueError:
            zone_days = 1.0
        zone_since = None if zone_days <= 0 else now - zone_days * 86400.0
        # ONE DAY, on the BROKER's clock, beats the rolling window when
        # it is given: "5 Nov" is a question about a day, not about the
        # last 24 hours, and the two are different near a boundary.
        zone_date = (request.args.get('date') or '').strip() or None
        if zone_date and not re.fullmatch(r'\d{4}-\d{2}-\d{2}', zone_date):
            return jsonify({'ok': False,
                            'error': f'{zone_date} is not a date — '
                                     f'YYYY-MM-DD'}), 400
        try:
            signal_rows = db.signals(pair_key, since=zone_since,
                                     broker_day=zone_date)
            signal_days = db.signal_days(pair_key)
        except Exception as e:
            # A tab that cannot read one section still shows the rest:
            # the zone track is a reading, not the money.
            logging.error('the signal track could not be read: %s', e)
            signal_rows, signal_days = [], []
        # NOTIONAL TRADED: the broker's own deals over the last 30 days,
        # priced lots x contract size x price. A day of margin on the
        # query, because it is on the BROKER's clock.
        # A picked RANGE as well - from one broker day to another, both
        # inclusive - from the two date pickers. One of them alone is
        # that one day.
        def day(name):
            value = (request.args.get(name) or '').strip()
            return value if re.fullmatch(r'\d{4}-\d{2}-\d{2}', value) \
                else None
        volume_from, volume_to = day('volume_from'), day('volume_to')
        volume_from = volume_from or volume_to
        volume_to = volume_to or volume_from
        if volume_from and volume_to and volume_to < volume_from:
            volume_from, volume_to = volume_to, volume_from
        try:
            since = now - 31 * 86400.0
            picked = None
            if volume_from:
                # Midnights on the BROKER's clock: its stamps are its
                # wall clock written as an epoch.
                def midnight(value):
                    return datetime.datetime.strptime(
                        value, '%Y-%m-%d').replace(
                        tzinfo=datetime.timezone.utc).timestamp()
                picked = (midnight(volume_from),
                          midnight(volume_to) + 86400.0)
                since = min(since, picked[0] - 86400.0)
            deals = db.fills(pair_key=pair_key, ours_only=True,
                             since_ms=int(since * 1000), limit=200000)
            snapshot = status() or {}
            sizes = analysis.contract_sizes(
                snapshot.get('pairs'),
                db.positions_between(now - 400 * 86400.0, None))
            label = None
            if volume_from:
                label = volume_from if volume_from == volume_to \
                    else f'{volume_from} \u2192 {volume_to}'
            notional = analysis.notional_traded(
                deals, sizes, now, date=label,
                date_ms=None if picked is None else
                (int(picked[0] * 1000), int(picked[1] * 1000)))
            notional['from'], notional['to'] = volume_from, volume_to
            # Which MT5 account, at which broker, each account is: the
            # terminal's own word, read live.
            notional['account_info'] = {
                name: {'login': (info or {}).get('login'),
                       'broker': ((info or {}).get('company')
                                  or (info or {}).get('server'))}
                for name, info in (snapshot.get('accounts') or {}).items()}
        except Exception as e:
            logging.error('notional traded could not be read: %s', e)
            notional = None
        return jsonify(dict(body, ok=True, days=days, pair=pair_key,
                            names=names,
                            notional=notional,
                            zone_days=zone_days,
                            date=zone_date,
                            # The JOURNAL shape: newest first, each row
                            # carrying why it ended and a running total.
                            signals=signals.journal(signal_rows),
                            signal_days=signal_days,
                            signal_tally=signals.tally(signal_rows)))

    @app.post('/api/trade-note')
    def api_trade_note():
        """The trader's note on one trade - why it won or lost. Stored
        with the desk's record; an empty note removes it."""
        db = store()
        if db is None:
            return jsonify({'ok': False,
                            'error': 'the database could not be opened'}), 503
        payload = request.get_json(silent=True) or {}
        position_id = str(payload.get('position_id') or '').strip()
        if not position_id or db.position(position_id) is None:
            return jsonify({'ok': False, 'error': 'no such trade'}), 404
        note = db.set_note(position_id, payload.get('note'))
        return jsonify({'ok': True, 'position_id': position_id,
                        'note': note, 'note_at': time.time() if note
                        else None})

    @app.get('/api/position/<position_id>')
    def api_position(position_id):
        """One position as recorded, with what its message needs that the
        record alone does not hold: each leg's CLOSING price from the
        broker's own closing deals, and the Algo's z at both ends."""
        db = store()
        if db is None:
            return jsonify({'ok': False,
                            'error': 'the database could not be opened'}), 503
        row = db.position(position_id)
        if row is None:
            return jsonify({'ok': False, 'error': 'no such position'}), 404
        exits = {}
        for leg in ('leg_a', 'leg_b'):
            fill = row.get(leg) or {}
            try:
                exits[leg] = db.closing_price(fill.get('account'),
                                              fill.get('position_tickets'))
            except Exception as e:                # a journal mid-write
                logging.error('closing price of %s: %s', position_id, e)
                exits[leg] = None
        # WHAT IBKR FILLED: each leg's own fills, open and close - the
        # prices, P&L and fees the exit message reports.
        ibkr = None
        try:
            ibkr = analysis.ibkr_exit(row, {
                leg: db.ticket_fills((row.get(leg) or {}).get('account'),
                                     (row.get(leg) or {})
                                     .get('position_tickets'))
                for leg in ('leg_a', 'leg_b')})
        except Exception as e:                    # a journal mid-write
            logging.error('recorded fills of %s: %s', position_id, e)
        opened = row.get('opened_at') or 0
        events = [e for e in db.events_between(
            ('algo_signal', 'algo_order'), opened - 120.0,
            (row.get('closed_at') or time.time()) + 60.0)
            if e.get('pair_key') == row.get('pair_key')]
        entry_z, exit_z = analysis.algo_z(events)
        return jsonify({'ok': True, 'position': row, 'exit_prices': exits,
                        'ibkr': ibkr,
                        'entry_z': entry_z.get(position_id),
                        'exit_z': exit_z.get(position_id)})

    @app.get('/api/slippage')
    def api_slippage():
        body, error = slippage_report()
        if body is None:
            return jsonify({'ok': False, 'error': error}), 503
        return jsonify(dict(body, ok=True))

    @app.get('/api/slippage.csv')
    def api_slippage_csv():
        """One row per position, both ends, for a spreadsheet.

        Empty cells, not zeros, where nothing was measured: a zero here
        would be read as a perfect fill by every tool that opens it.
        """
        import csv
        import io
        body, error = slippage_report()
        if body is None:
            return error, 503
        buffer = io.StringIO()
        columns = ['opened_at', 'closed_at', 'pair_key', 'side', 'quantity',
                   'order_type', 'entry_points', 'entry_money', 'exit_points',
                   'exit_money', 'round_trip_points', 'round_trip_money',
                   'click_to_on_ms', 'realized_pnl', 'position_id',
                   # Which LEG slipped: its own price points against the
                   # touch it was sent at, positive a cost.
                   'symbol_a', 'entry_leg_a', 'exit_leg_a',
                   'entry_leg_a_bps', 'exit_leg_a_bps',
                   'symbol_b', 'entry_leg_b', 'exit_leg_b',
                   'entry_leg_b_bps', 'exit_leg_b_bps']
        writer = csv.DictWriter(buffer, fieldnames=columns,
                                extrasaction='ignore')
        writer.writeheader()
        for row in body['rows']:
            writer.writerow({column: ('' if row.get(column) is None
                                      else row.get(column))
                             for column in columns})
        return (buffer.getvalue(), 200,
                {'Content-Type': 'text/csv',
                 'Content-Disposition':
                     'attachment; filename=slippage.csv'})

    @app.get('/api/algo_signals.csv')
    def api_algo_signals_csv():
        """Every Algo signal, for a spreadsheet: what it said, when, at
        what z and spread — and, for an exit, what the position would
        have made after costs. Signals only: nothing here was sent.

        Empty cells, not zeros, where nothing was measured.
        """
        import csv
        import io
        db = store()
        if db is None:
            return 'the database could not be opened', 503
        rows = db.events('algo_signal',
                         min(int(request.args.get('limit', 5000)), 50000))
        buffer = io.StringIO()
        columns = ['at', 'pair_key', 'mode', 'action', 'side', 'reason', 'z',
                   'spread', 'mid_spread', 'mean', 'sigma', 'upper', 'lower',
                   'entry_z', 'position_id', 'entry_spread', 'break_even',
                   'tp', 'net_pnl']
        writer = csv.DictWriter(buffer, fieldnames=columns,
                                extrasaction='ignore')
        writer.writeheader()
        for row in reversed(rows):                  # oldest first
            line = dict(row.get('detail') or {})
            line['at'] = time.strftime('%Y-%m-%d %H:%M:%S',
                                       time.localtime(row['at']))
            line['pair_key'] = row.get('pair_key')
            writer.writerow({c: ('' if line.get(c) is None else line.get(c))
                             for c in columns})
        return (buffer.getvalue(), 200,
                {'Content-Type': 'text/csv',
                 'Content-Disposition':
                     'attachment; filename=algo_signals.csv'})

    @app.get('/api/events')
    def api_events():
        db = store()
        if db is None:
            return jsonify({'ok': False, 'error': 'no database'}), 503
        return jsonify({'ok': True,
                        'events': db.events(request.args.get('kind') or None,
                                            int(request.args.get('limit',
                                                                 200)))})

    # -- the price source, which must work with the engine down ----------

    def ib_rows(raw):
        out = []
        for name, account in (raw.get('accounts') or {}).items():
            parsed = cfg.AccountConfig.from_dict(name, account or {})
            out.append(dict(parsed.describe(), name=name))
        return out

    @app.get('/api/accounts')
    def api_accounts():
        """The price source(s): IBKR's app, host, port and client ID
        (from .env), or the simulator. No password exists to show."""
        raw = cfg.load_raw(config_path)
        return jsonify({'accounts': ib_rows(raw),
                        'defaults': {'GATEWAY': {'live': 4001, 'paper': 4002},
                                     'TWS': {'live': 7496, 'paper': 7497}}})

    @app.post('/api/accounts/<path:name>')
    def api_save_account(name):
        """IBKR's connection: IB_APP, IB_HOST, IB_PORT (blank = the app's
        default), IB_CLIENT_ID, IB_PAPER - into .env, never a password.
        `exchange` SIM adds the simulator instead."""
        payload = request.get_json(silent=True) or {}
        raw = cfg.load_raw(config_path)
        raw.setdefault('accounts', {})
        account = raw['accounts'].setdefault(name, {})
        exchange = str(payload.get('exchange') or account.get('exchange')
                       or 'IBKR').upper()
        account['exchange'] = 'SIM' if exchange == 'SIM' else 'IBKR'
        env_path = os.path.join(os.path.dirname(
            os.path.abspath(config_path)) or '.', '.env')
        if account['exchange'] == 'IBKR':
            app_name = str(payload.get('app') or '').strip().upper()
            if app_name and app_name not in ('GATEWAY', 'TWS'):
                return jsonify({'ok': False, 'error': 'the app is GATEWAY or '
                                                      'TWS'}), 400
            port = str(payload.get('port') or '').strip()
            if port and not port.isdigit():
                return jsonify({'ok': False, 'error': 'the port is a number '
                                                      '- or blank for the '
                                                      'app\'s default'}), 400
            client = str(payload.get('client_id') or '').strip()
            if client and not client.isdigit():
                return jsonify({'ok': False, 'error': 'the client ID is a '
                                                      'whole number'}), 400
            host = str(payload.get('host') or '').strip()
            if host and not re.match(r'^[A-Za-z0-9.\-:]+$', host):
                return jsonify({'ok': False, 'error': 'the host is a name or '
                                                      'an address, like '
                                                      '127.0.0.1'}), 400
            for key, value in (('IB_APP', app_name), ('IB_HOST', host),
                               ('IB_PORT', port), ('IB_CLIENT_ID', client)):
                if key in ('IB_APP', 'IB_CLIENT_ID') and not value:
                    continue
                if key in ('IB_HOST', 'IB_PORT') and key.lower()[3:] \
                        not in payload:
                    continue
                cfg.write_env_value(env_path, key, value)
            if 'paper' in payload:
                cfg.write_env_value(env_path, 'IB_PAPER',
                                    'true' if payload.get('paper')
                                    else 'false')
        cfg.save_raw(config_path, raw)
        return jsonify({'ok': True, 'account': name,
                        'exchange': account['exchange'],
                        'restart_required': True,
                        'note': 'saved — the engine restarts by itself to '
                                'pick it up'})

    def account_config(name):
        raw = cfg.load_raw(config_path)
        row = (raw.get('accounts') or {}).get(name)
        return None if row is None else cfg.AccountConfig.from_dict(name, row)

    def open_feed(account):
        """A short-lived connection of the WEB process's own: the
        simulator, or IB Gateway / TWS under the engine's client ID + 1,
        so the two never collide. The caller closes it."""
        factory = app.config.get('FEED_FACTORY')
        if factory is not None:
            leg = LocalLeg(factory(account))
            if not leg.ping():
                leg.connect()
            return leg
        if account.is_sim:
            from .simfeed import SimFeed
            feed = SimFeed(account)
        else:
            from .ib_feed import IBFeed
            feed = IBFeed(account, client_id_offset=1)
        leg = LocalLeg(feed)
        leg.connect()
        return leg

    def no_account(name):
        return jsonify({'ok': False,
                        'error': f"no price source '{name}' - add IBKR on "
                                 f"the Exchanges page"}), 404

    @app.get('/api/accounts/<path:name>/test')
    @app.get('/api/accounts/<path:name>/connect')
    def api_test_account(name):
        """What answered: which app, its server version, live or paper,
        the market-data farms. Nothing on the configured port: tries the
        other app's defaults and SAYS what it found - never switches."""
        account = account_config(name)
        if account is None:
            return no_account(name)
        checklist = diagnostics.Checklist()
        found = diagnostics.check_ibkr(checklist, name, account,
                                       open_feed=open_feed,
                                       probe=app.config.get('IB_PROBE'))
        result = checklist.result()
        return jsonify(dict(result, account=name, connected=result['ok'],
                            found=found,
                            problems=[c['message'] for c in result['checks']
                                      if c['status'] == 'FAIL']))

    @app.get('/api/connection')
    def api_connection():
        """Is the SYSTEM connected - plainly, in one answer: IBKR
        answering, the engine up, and prices arriving."""
        raw = cfg.load_raw(config_path)
        snapshot = status()
        blockers = []
        feeds_up = snapshot.get('feed') or {}
        accounts = []
        for name in (raw.get('accounts') or {}):
            row = feeds_up.get(name) or {}
            accounts.append({'account': name,
                             'connected': bool(row.get('connected')),
                             'word': row.get('word') or 'DISCONNECTED',
                             'lines': row.get('lines')})
            if not row.get('connected'):
                blockers.append(f'{name}: DISCONNECTED - is IB Gateway / '
                                f'TWS running and logged in?')
        if not accounts:
            blockers.append('no price source is configured yet')
        if snapshot.get('engine') != 'up':
            blockers.append(snapshot.get('engine_note') or
                            'the coordinator is not running')
        configured = raw.get('pairs') or {}
        if not configured:
            blockers.append('no pairs are configured yet')
        elif not [key for key, pair in configured.items()
                  if (pair or {}).get('enabled', True)]:
            blockers.append('every pair is disabled')
        feeds = []
        for key, pair in (snapshot.get('pairs') or {}).items():
            if not pair.get('enabled'):
                continue
            market = pair.get('market') or {}
            feeds.append({'pair': key, 'name': pair.get('name'),
                          'priced': market.get('spread') is not None,
                          'badge': market.get('feed_badge'),
                          'dark_reason': pair.get('dark_reason'),
                          'errors': pair.get('errors') or []})
            if market.get('spread') is None:
                blockers.append(f'{key}: ' + (pair.get('dark_reason')
                                              or 'no price yet'))
        return jsonify({
            'ok': not blockers, 'connected': not blockers,
            'accounts': accounts, 'feeds': feeds,
            'engine': snapshot.get('engine'),
            'broker_clock': snapshot.get('broker_clock'),
            'blockers': blockers,
            'summary': ('Connected — IBKR answering and prices arriving. '
                        'The Algo signals; every trade is placed in TT.'
                        if not blockers else
                        'Not ready: ' + blockers[0]),
        })

    # -- the pair picker: contracts picked from IBKR, never typed ----------

    _feeds = {}
    _feeds_lock = threading.Lock()

    def shared_feed():
        """The web process's own connection to the price source, kept
        open between requests (a picker asks many questions). The first
        configured source; under the engine's client ID + 1."""
        raw = cfg.load_raw(config_path)
        names = list((raw.get('accounts') or {}))
        if not names:
            return None, 'no price source - add IBKR on the Exchanges page'
        name = names[0]
        with _feeds_lock:
            leg = _feeds.get(name)
            if leg is not None and leg.ping():
                return leg, None
            if leg is not None:
                try:
                    leg.close()
                except Exception:
                    pass
            account = account_config(name)
            leg = open_feed(account)
            if not leg.ping():
                error = getattr(leg.broker, 'last_error', None)
                try:
                    leg.close()
                except Exception:
                    pass
                _feeds.pop(name, None)
                return None, (f'IBKR did not answer ({error}) - is IB '
                              f'Gateway / TWS running and logged in?')
            _feeds[name] = leg
            return leg, None

    # -- Telegram, set from the Exchanges page --------------------------------
    #
    # The bot token and the allowed user ids go to .env, as every
    # credential does - typed on the screen, never shown back, never
    # logged. Saving starts the bot at once when none is running.

    TOKEN_SHAPE = re.compile(r'^\d{5,}:[A-Za-z0-9_-]{30,}$')

    def telegram_status(note=None):
        from . import telegram
        bot = app.config.get('TELEGRAM_BOT')
        users = sorted(telegram.allowed_users(
            os.environ.get('TELEGRAM_ALLOWED_USERS')))
        body = {'ok': True,
                'token_set': bool((os.environ.get('TELEGRAM_BOT_TOKEN')
                                   or '').strip()),
                'users': users, 'running': bot is not None,
                'username': getattr(bot, 'username', None)}
        if note:
            body['note'] = note
        return body

    @app.get('/api/telegram')
    def api_telegram():
        return jsonify(telegram_status())

    @app.post('/api/telegram')
    def api_save_telegram():
        from . import telegram
        payload = request.get_json(silent=True) or {}
        token = str(payload.get('token') or '').strip()
        if token and not TOKEN_SHAPE.match(token):
            return jsonify({'ok': False, 'error': (
                'that is not a bot token - it looks like 123456789:AAE... '
                'and comes from @BotFather')}), 400
        raw_users = str(payload.get('users') or '').replace(',', ' ').split()
        bad = [u for u in raw_users if not u.isdigit()]
        if bad:
            return jsonify({'ok': False, 'error': (
                f"{', '.join(bad)}: a Telegram user id is a number - ask "
                f"@userinfobot for yours")}), 400
        users = ','.join(raw_users)
        if token:
            cfg.write_env_value(env_path, 'TELEGRAM_BOT_TOKEN', token)
            os.environ['TELEGRAM_BOT_TOKEN'] = token
        cfg.write_env_value(env_path, 'TELEGRAM_ALLOWED_USERS', users)
        os.environ['TELEGRAM_ALLOWED_USERS'] = users
        logging.info('[telegram] settings saved from the screen '
                     '(%d allowed user(s))', len(raw_users))
        bot = app.config.get('TELEGRAM_BOT')
        note = None
        if bot is not None:
            bot.allowed = set(telegram.allowed_users(users))
            if token and token != app.config.get('TELEGRAM_TOKEN_IN_USE'):
                note = ('saved - restart the desk to use the new bot token; '
                        'the allowed users apply now')
            else:
                note = 'saved - the allowed users apply now'
        elif (os.environ.get('TELEGRAM_BOT_TOKEN') or '').strip():
            factory = app.config.get('TELEGRAM_API_FACTORY')
            try:
                bot = telegram.start(app, api=factory(
                    os.environ['TELEGRAM_BOT_TOKEN']) if factory else None)
            except Exception as e:
                return jsonify(dict(telegram_status(), ok=False, error=(
                    f'saved, but the bot did not start: {e}'))), 502
            note = ('saved - the bot is running' if bot is not None
                    else 'saved')
        else:
            note = 'saved - enter the bot token to start the bot'
        return jsonify(telegram_status(note))

    @app.post('/api/telegram/test')
    def api_test_telegram():
        bot = app.config.get('TELEGRAM_BOT')
        if bot is None:
            return jsonify({'ok': False, 'error': (
                'no bot is running - save the token and your user id '
                'first')}), 409
        if not bot.allowed:
            return jsonify({'ok': False, 'error': (
                'no allowed user - add your Telegram user id')}), 409
        sent, failed = [], []
        for chat in sorted(bot.allowed):
            try:
                bot.send(chat, 'NEXUS IB: Telegram is connected. Alerts '
                               'and the desk menu come here. Nothing here '
                               'places an order.')
                sent.append(chat)
            except Exception as e:
                failed.append(f'{chat}: {e}')
        if failed:
            return jsonify({'ok': False, 'sent': sent, 'error': (
                'not delivered to ' + '; '.join(failed) + ' - each user '
                'must open the bot in Telegram and press Start once')}), 502
        return jsonify({'ok': True, 'sent': sent})

    @app.get('/api/catalogue')
    def api_catalogue():
        from . import catalogue
        return jsonify({'ok': True,
                        'products': catalogue.search(request.args.get('q'))})

    @app.get('/api/contracts')
    def api_contracts():
        """Every listed month of one product, from IBKR, sorted by
        expiry, with today's volume and open interest where IBKR gives
        them and the liquid month marked."""
        from . import catalogue, pairbuild
        symbol = (request.args.get('symbol') or '').strip()
        if not symbol:
            return jsonify({'ok': False, 'error': 'which product?'}), 400
        product = catalogue.product(symbol) or {}
        leg, error = shared_feed()
        if leg is None:
            return jsonify({'ok': False, 'error': error}), 503
        rows, why = leg.broker.contract_months(
            product.get('ib_symbol') or symbol,
            request.args.get('exchange') or product.get('exchange'),
            request.args.get('trading_class') or None)
        if why:
            return jsonify({'ok': False, 'error': why}), 404
        reader = getattr(leg.broker, 'liquidity', None)
        if reader is not None:
            try:
                hints = reader([r['con_id'] for r in rows])
            except Exception as e:
                logging.info('liquidity hint: %s', e)
                hints = {}
            for row in rows:
                row.update(hints.get(row['con_id']) or {})
        liquid = pairbuild.liquid_month(rows)
        for i, row in enumerate(rows):
            row['liquid'] = i == liquid
            row.pop('_base', None)
            row.pop('_vol', None)
        return jsonify({'ok': True, 'product': product, 'months': rows})

    @app.get('/api/tt_spread')
    def api_tt_spread():
        """A TT spread's name ('Feb27 RB-CL Crack') -> its two contracts
        from IBKR, leg B the one bought. Nothing is saved."""
        from . import catalogue, ttnames
        read = ttnames.parse(request.args.get('q'))
        if read.get('error'):
            return jsonify({'ok': False, 'error': read['error']}), 400
        leg, error = shared_feed()
        if leg is None:
            return jsonify({'ok': False, 'error': error}), 503
        found = {}
        for which in ('b', 'a'):             # the bought leg said first
            want = read[which]
            product = catalogue.product(want['code'])
            if product is None:
                return jsonify({'ok': False, 'error':
                                f"{want['code']} is not a product the "
                                f"picker knows - pick that leg by "
                                f"hand"}), 404
            rows, why = leg.broker.contract_months(
                product['ib_symbol'], product['exchange'], None)
            if why:
                return jsonify({'ok': False, 'error': why}), 404
            row = ttnames.pick(rows, want['month'])
            if row is None:
                month = want['month']
                label = (list(ttnames.MONTHS)[int(month[4:]) - 1].title()
                         + month[2:4])
                return jsonify({'ok': False, 'error':
                                f"IBKR lists no {product['code']} "
                                f"contract for {label}"}), 404
            row = dict(row)
            row.pop('_base', None)
            row.pop('_vol', None)
            row['product'] = product
            found[which] = row
        return jsonify({'ok': True, 'kind': read['kind'], 'a': found['a'],
                        'b': found['b']})

    def _desk_fees():
        raw = cfg.load_raw(config_path)
        settings = dict(cfg.DEFAULT_SETTINGS)
        settings.update(raw.get('settings') or {})
        return (settings.get('COMMISSION_PER_LOT_A'),
                settings.get('COMMISSION_PER_LOT_B'))

    @app.post('/api/pair_check')
    def api_pair_check():
        """The Pair check for two contracts, before the pair exists."""
        from . import pairbuild
        payload = request.get_json(silent=True) or {}
        try:
            con_a, con_b = int(payload.get('a')), int(payload.get('b'))
        except (TypeError, ValueError):
            return jsonify({'ok': False, 'error': 'pick both legs from '
                                                  'IBKR first'}), 400
        leg, error = shared_feed()
        if leg is None:
            return jsonify({'ok': False, 'error': error}), 503
        fee_a, fee_b = _desk_fees()

        def number(key, default):
            try:
                return float(payload.get(key) or default)
            except (TypeError, ValueError):
                return default
        result = pairbuild.check(
            leg, con_a, con_b,
            window_days=int(number('window_days', 30)),
            bar_min=int(number('bar_min', 15)), cap=int(number('cap', 5)),
            fee_a=payload.get('fee_a', fee_a),
            fee_b=payload.get('fee_b', fee_b),
            lots_a=payload.get('lots_a'), lots_b=payload.get('lots_b'))
        return jsonify(dict(result, ok=True, passes=result['ok']))

    @app.post('/api/pairs/build')
    def api_build_pair():
        """Save a pair from the picker: the check runs again, and the
        save is refused - with the reason - while anything that prices
        the pair fails. Beta is the chosen ratio's effective beta."""
        from . import pairbuild
        payload = request.get_json(silent=True) or {}
        try:
            con_a, con_b = int(payload.get('a')), int(payload.get('b'))
            lots_a, lots_b = int(payload.get('lots_a')), \
                int(payload.get('lots_b'))
        except (TypeError, ValueError):
            return jsonify({'ok': False, 'error': 'both legs and a whole-'
                                                  'contract ratio are '
                                                  'needed'}), 400
        leg, error = shared_feed()
        if leg is None:
            return jsonify({'ok': False, 'error': error}), 503
        fee_a, fee_b = _desk_fees()
        result = pairbuild.check(leg, con_a, con_b, fee_a=fee_a,
                                 fee_b=fee_b, lots_a=lots_a, lots_b=lots_b,
                                 wait_sec=1.0, history=False)
        raw = cfg.load_raw(config_path)
        account = next(iter(raw.get('accounts') or {}), 'ibkr')
        scales = {}
        for leg in ('a', 'b'):
            value = payload.get('scale_' + leg)
            if value in (None, ''):
                value = (result.get('quote_scale') or {}).get(leg, 1.0)
            try:
                scales[leg] = float(value)
            except (TypeError, ValueError):
                scales[leg] = 0.0
            if not 0 < scales[leg] <= 10000:
                return jsonify({'ok': False, 'error': (
                    f'the quote scale of leg {leg.upper()} is a number '
                    f'above 0 (1 = as IBKR quotes it; 42 = $/gal to '
                    f'$/bbl)')}), 400
        config, why = pairbuild.pair_config(
            result, name=payload.get('name') or None, account=account,
            lots_a=lots_a, lots_b=lots_b, margin=payload.get('margin'),
            scale_a=scales['a'], scale_b=scales['b'])
        if config is None:
            return jsonify({'ok': False, 'error': why,
                            'check': result}), 409
        key = config.pop('key')
        if key in (raw.get('pairs') or {}):
            return jsonify({'ok': False, 'error': f'{key} is already a '
                                                  f'pair'}), 409
        rolled = None
        old_key = payload.get('roll_from')
        if old_key:
            # ROLL: a new pair on the new months, carrying the old one's
            # settings. Its history starts afresh - candles are kept by
            # pair, and this is a new pair - so one pair's band never
            # mixes two contract months. The old pair is switched off,
            # never silently, and never while it holds a recorded trade.
            old = (raw.get('pairs') or {}).get(old_key)
            if old is None:
                return jsonify({'ok': False, 'error': f'no pair {old_key} '
                                                      f'to roll'}), 404
            held = (((status() or {}).get('pairs') or {}).get(old_key)
                    or {}).get('positions') or []
            if held:
                return jsonify({'ok': False, 'error': (
                    f'{old_key} still holds {len(held)} recorded '
                    f'position(s) - close them (and in TT) first; a roll '
                    f'never carries a position across months')}), 409
            for field in ('margin', 'algo_params', 'overnight',
                          'time_in_force', 'order_type', 'exit_type',
                          'commission_per_lot_a', 'commission_per_lot_b',
                          'slippage_allowance', 'tp_target_pct_of_margin',
                          'break_even_nights', 'max_positions',
                          'max_quote_age_sec', 'default_quantity', 'rows',
                          'roll_warn_days', 'algo_window'):
                if field in old:
                    config[field] = old[field]
            config['name'] = payload.get('name') or old.get('name') or \
                config['name']
            old['enabled'] = False
            old['rolled_to'] = key
            rolled = old_key
        raw.setdefault('pairs', {})[key] = config
        cfg.save_raw(config_path, raw)
        if rolled:
            return jsonify({'ok': True, 'pair': key, 'config': config,
                            'rolled_from': rolled,
                            'note': f'rolled from {rolled}, which is now '
                                    f'off - the band starts afresh'})
        return jsonify({'ok': True, 'pair': key, 'config': config,
                        'note': 'saved — the engine restarts by itself to '
                                'pick it up'})

    @app.post('/api/find_pairs')
    def api_find_pairs():
        """Analysis -> Find pairs: every two of a basket, ranked."""
        from . import pairfinder
        payload = request.get_json(silent=True) or {}
        try:
            con_ids = [int(c) for c in payload.get('con_ids') or ()]
        except (TypeError, ValueError):
            return jsonify({'ok': False, 'error': 'the basket is IBKR '
                                                  'conIds'}), 400
        if len(con_ids) < 2:
            return jsonify({'ok': False, 'error': 'put at least two '
                                                  'contracts in the '
                                                  'basket'}), 400
        leg, error = shared_feed()
        if leg is None:
            return jsonify({'ok': False, 'error': error}), 503
        fee_a, _fee_b = _desk_fees()
        folder = os.path.join(os.path.dirname(os.path.abspath(config_path)),
                              'data', 'history')
        body = pairfinder.find(
            leg, con_ids, days=int(payload.get('days') or 30),
            bar_min=int(payload.get('bar_min') or 15),
            cap=int(payload.get('cap') or 5),
            fees=payload.get('fee', fee_a),
            cache=pairfinder.HistoryCache(folder))
        return jsonify(dict(body, ok=True))

    @app.get('/api/accounts/<path:name>/symbol/<path:symbol>')
    def api_symbol(name, symbol):
        """One contract's specs, read from IBKR - never typed in."""
        account = account_config(name)
        if account is None:
            return no_account(name)
        leg = open_feed(account)
        try:
            report = leg.symbol_report(symbol)
        finally:
            leg.close()
        if not report.get('found'):
            return jsonify({'ok': False, 'error': report.get('error'),
                            'report': report}), 404
        return jsonify({'ok': True, 'report': report})

    @app.delete('/api/accounts/<path:name>')
    def api_delete_account(name):
        """Remove a price source - never one a pair still reads."""
        raw = cfg.load_raw(config_path)
        if name not in (raw.get('accounts') or {}):
            return jsonify({'ok': False, 'error': f'no account {name}'}), 404
        used_by = [key for key, pair in (raw.get('pairs') or {}).items()
                   if name in ((pair.get('leg_a') or {}).get('account'),
                               (pair.get('leg_b') or {}).get('account'))]
        if used_by:
            return jsonify({'ok': False,
                            'error': f"'{name}' is still leg A or leg B of "
                                     f"{', '.join(used_by)}. Point those "
                                     f"pairs somewhere else (or delete them) "
                                     f"first."}), 409
        del raw['accounts'][name]
        cfg.save_raw(config_path, raw, allow_shrink=True)
        return jsonify({'ok': True, 'deleted': name})

    # -- pairs --------------------------------------------------------------

    @app.get('/api/pairs')
    def api_pairs():
        raw = cfg.load_raw(config_path)
        return jsonify({'pairs': raw.get('pairs') or {}})

    @app.post('/api/pairs/<path:key>/derive')
    def api_derive_pair(key):
        """Read both legs out of MT5 and derive what follows from them.

        Beta, the increment, the matched-minimum clip and the minimum
        tradable notional are all consequences of the two symbols'
        contract specs and live prices. Deriving them here means the
        operator sees the numbers — and the DERIVATION — before saving,
        instead of typing a beta that silently redefines the spread.
        """
        raw = cfg.load_raw(config_path)
        payload = request.get_json(silent=True) or {}
        pair = dict((raw.get('pairs') or {}).get(key) or {})
        pair.update(payload)
        legs = {}
        specs = {}
        for side in ('a', 'b'):
            leg_cfg = pair.get(f'leg_{side}') or {}
            name, symbol = leg_cfg.get('account'), leg_cfg.get('symbol')
            if not name or not symbol:
                return jsonify({'ok': False,
                                'error': f'leg {side.upper()} needs an '
                                         f'account and a symbol'}), 400
            account = account_config(name)
            if account is None:
                return no_account(name)
            leg = open_feed(account)
            legs[side] = leg
            try:
                specs[side] = leg.symbol_report(symbol)
            finally:
                leg.close()
            if not specs[side].get('found'):
                return jsonify({'ok': False,
                                'error': specs[side].get('error')}), 404

        price_a, price_b = _mid(specs['a']), _mid(specs['b'])
        kind, kind_why = futures_pair_type(specs['a'], specs['b'])
        suggested, why = hedgeratio.suggest(
            pair.get('pair_type') or kind or 'RELATED',
            price_a, price_b)
        beta = float(pair.get('hedge_ratio') or suggested or 1.0)
        # What one Qty means on each leg. BOTH are the trader's, and a
        # blank reads as 1 — nothing is derived here any more.
        clip_a = float(pair.get('clip_lots_a') or 1.0)
        clip_b = float(pair.get('clip_lots_b') or 1.0)
        tick_a = specs['a'].get('tick_size') or 0.0
        tick_b = specs['b'].get('tick_size') or 0.0
        increment = max(tick_b, beta * tick_a) if (tick_a and tick_b) else None
        floor = sizing.minimum_notional(
            specs['a'].get('contract_size'), specs['b'].get('contract_size'),
            price_a, price_b, beta, specs['a'].get('volume_min'),
            specs['b'].get('volume_min'))
        width_a = _width(specs['a'])
        width_b = _width(specs['b'])
        return jsonify({
            'ok': True,
            'specs': specs,
            'suggested_beta': suggested,
            'beta_reason': why,
            # Two months of one product are a CALENDAR; two products
            # are two instruments priced by a hedge ratio.
            'pair_type_suggestion': kind,
            'pair_type_reason': kind_why,
            'stamped_for': hedgeratio.pair_signature(
                (pair.get('leg_a') or {}).get('symbol'),
                (pair.get('leg_b') or {}).get('symbol')),
            'increment': increment,
            'increment_derivation': (
                f'max(tick B {tick_b:g}, beta {beta:g} x tick A {tick_a:g})'
                if increment else 'both legs need a tick size from IBKR'),
            'clip_lots_a': clip_a, 'clip_lots_b': clip_b,
            'clip_derivation': (
                f'1 Qty = {clip_a:g} contracts A / {clip_b:g} contracts B '
                f'- futures trade in whole contracts'),
            'spread_units': sizing.spread_units(
                clip_b, specs['b'].get('contract_size')),
            'min_notional_usd': floor,
            'spread_now': (price_b - beta * price_a
                           if (price_a and price_b) else None),
            'widths': {'a': width_a, 'b': width_b},
            # Which leg SHOULD quote, from measurement rather than
            # assumption — and the tension stated, not hidden.
            'quoting_leg_suggestion': (
                'b' if (width_b or 0) >= (width_a or 0) else 'a'),
            'quoting_note': (
                'Default is the wider bid-ask — that is the spread you earn '
                'by quoting. It is usually also the less liquid leg, where '
                'you queue longest and fill least.'),
        })

    @app.post('/api/pairs/<path:key>')
    def api_save_pair(key):
        """Create or edit a pair. Routed on `<path:key>` because the pair
        that most needs deleting has a slash in its key.

        The key is TIDIED before it is used: it is an identifier, matched
        exactly by the snapshot and by every panel, and one typed by hand
        arrives with the spaces a person puts round a separator.
        `XAUUSD.f | GCZ6.f` and `XAUUSD.f|GCZ6.f` are the same pair to
        the operator and two different ones to everything else.
        """
        key = _tidy_key(key)
        payload = request.get_json(silent=True) or {}
        raw = cfg.load_raw(config_path)
        raw.setdefault('pairs', {})
        if key not in raw['pairs'] and not (payload.get('leg_a')
                                            and payload.get('leg_b')):
            # A setting for a pair that is not there - a window of a
            # pair deleted while it was open, saving as it closes - must
            # not bring the pair back as an empty one with no legs.
            return jsonify({'ok': False, 'error': f'no pair {key} - it '
                                                  f'was deleted'}), 404
        pair = raw['pairs'].setdefault(key, {})
        open_position = _open_position(status(), key)
        renaming = payload.get('name') and payload['name'] != pair.get('name')
        disabling = payload.get('enabled') is False and pair.get('enabled')
        if (renaming or disabling) and open_position:
            return jsonify({'ok': False, 'error': open_position}), 409
        # Resizing what ONE SPREAD MEANS while spreads are open changes
        # the unit every open figure is quoted in. The position's own
        # P&L is anchored to the size it filled at and would survive
        # it, but the exit maths is not: break-even and the take-profit
        # are computed from the pair's CURRENT clip, so a position
        # entered at 0.01 would silently acquire the target of a 0.10
        # one. It is refused while anything is on.
        # The Algo's numbers are checked BEFORE anything is written: a
        # timeframe MT5 has no bars for, or an entry z of 0, saved
        # quietly would signal on every tick or never.
        if 'algo_params' in payload:
            from . import algo as algo_module
            problems = algo_module.check_params(payload['algo_params'] or {})
            if problems:
                return jsonify({'ok': False,
                                'error': 'Algo: ' + '; '.join(problems)}), 400
        # This ladder's hours: a time that will not parse is REFUSED with
        # what was wrong, and a break needs both its ends.
        from . import session as session_module
        hours = {'session_open': 'Session open',
                 'session_close': 'Session close',
                 'break_start': 'Break start', 'break_end': 'Break end'}
        for field, label in hours.items():
            if field in payload:
                try:
                    session_module.parse_hhmm(payload[field])
                except ValueError as e:
                    return jsonify({'ok': False,
                                    'error': f'{label}: {e}'}), 400
                payload[field] = session_module.clean_hhmm(payload[field])
        ends = [payload.get(f, pair.get(f)) for f in ('break_start',
                                                       'break_end')]
        if sum(1 for v in ends if v not in (None, '')) == 1:
            return jsonify({'ok': False, 'error': (
                'Break: give both a start and an end, or leave both '
                'blank')}), 400
        resizing = ('clip_lots_a' in payload
                    and _changed(payload['clip_lots_a'],
                                 pair.get('clip_lots_a')))
        if resizing and open_position:
            net = ((status().get('pairs') or {}).get(key) or {}).get(
                'net_position')
            return jsonify({'ok': False, 'error': (
                f'{key} has {net:+g} spreads open, so what one spread '
                f'MEANS cannot be changed now — the exit levels of the '
                f'open position are computed from it. Flatten it first.'
            )}), 409
        for field in ('name', 'leg_a', 'leg_b', 'pair_type', 'hedge_ratio',
                      'increment', 'default_quantity', 'order_type',
                      'exit_type',
                      'time_in_force', 'overnight', 'quoting_leg',
                      'fill_style', 'usd_per_qty', 'enabled',
                      'rows', 'clip_lots_a', 'clip_lots_b',
                      'contract_size_a', 'contract_size_b',
                      'max_quote_age_sec', 'max_positions',
                      'expiry', 'expiry_a',
                      'swap_a_long_per_lot', 'swap_a_short_per_lot',
                      'swap_b_long_per_lot', 'swap_b_short_per_lot',
                      # What a trade on THIS ladder costs, and therefore
                      # where it gets out. Per pair, because a gold
                      # basis and an oil differential are not the same
                      # trade priced twice.
                      'commission_per_lot_a', 'commission_per_lot_b',
                      'slippage_allowance', 'break_even_nights',
                      'tp_target_pct_of_margin',
                      'carry_rate_pct',
                      'show_fair_window', 'algo_window', 'algo_params',
                      'session_open', 'session_close',
                      'break_start', 'break_end', 'roll_warn_days'):
            if field in payload:
                pair[field] = payload[field]
        if 'margin' in payload:
            # Orient's figures as the trader entered them: cleaned, never
            # a 0 for a blank, and dated when they say it was checked.
            from . import margin as margin_module
            pair['margin'] = margin_module.clean(payload['margin'])
        # A date that will not parse is REPORTED and the old value kept:
        # silently dropping it leaves the operator looking at a blank
        # field with no way to tell whether it was rejected or ignored.
        # A date already past is accepted, and flagged.
        notes = []
        for field, leg in (('expiry', 'Leg B'), ('expiry_a', 'Leg A')):
            if field not in payload or payload[field] in (None, ''):
                continue
            parsed = fairvalue.parse_expiry(payload[field])
            if parsed is None:
                pair[field] = (raw.get('pairs', {}).get(key) or {}).get(field)
                notes.append(f"{leg}: {payload[field]!r} is not a date this "
                             f"reads — try 2026-09-26 or 26/09/2026. The "
                             f"previous value was kept.")
            elif parsed < date.today():
                notes.append(f'{leg} expiry {parsed} has already passed.')
        if 'hedge_ratio' in payload:
            # Beta belongs to the PAIR: stamp it, so a stale one from the
            # previous instrument cannot silently define the spread.
            from .hedgeratio import pair_signature
            pair['hedge_ratio_for'] = pair_signature(
                (pair.get('leg_a') or {}).get('symbol'),
                (pair.get('leg_b') or {}).get('symbol'))
        cfg.save_raw(config_path, raw)
        return jsonify({'ok': True, 'pair': key, 'notes': notes,
                        # The carry inputs feed a PANEL, not the engine:
                        # they are read again on the next poll, so they
                        # are deliberately NOT in this set.
                        'restart_required': bool(
                            {'leg_a', 'leg_b', 'hedge_ratio', 'enabled'}
                            & set(payload))})

    @app.delete('/api/pairs/<path:key>')
    def api_delete_pair(key):
        raw = cfg.load_raw(config_path)
        if key not in (raw.get('pairs') or {}):
            return jsonify({'ok': False, 'error': f'no pair {key}'}), 404
        open_position = _open_position(status(), key)
        if open_position:
            return jsonify({'ok': False, 'error': open_position}), 409
        del raw['pairs'][key]
        # allow_shrink: this endpoint legitimately removes something.
        cfg.save_raw(config_path, raw, allow_shrink=True)
        return jsonify({'ok': True, 'deleted': key})

    return app


def _tidy_key(key):
    """A pair key as everything else writes it: no stray whitespace, and
    one spelling of the separator."""
    return re.sub(r'\s*\|\s*', '|', str(key or '').strip())


def futures_pair_type(spec_a, spec_b):
    """(pair type, why) for two futures: two months of one product (one
    trading class) are a calendar, decided when the near one expires;
    two products are two instruments priced by a hedge ratio."""
    class_a = spec_a.get('trading_class') or spec_a.get('local_symbol')
    class_b = spec_b.get('trading_class') or spec_b.get('local_symbol')
    if not class_a or not class_b:
        return None, None
    if class_a == class_b:
        return 'FUTURE_FUTURE', (f'two {class_a} months: a calendar, front '
                                 f'minus back, beta 1')
    return 'RELATED', (f'{class_a} against {class_b}: two products, priced '
                       f'by a hedge ratio')


def _mid(report):
    bid, ask = report.get('bid'), report.get('ask')
    return ((bid + ask) / 2.0) if (bid and ask) else None


def _width(report):
    bid, ask = report.get('bid'), report.get('ask')
    return (ask - bid) if (bid and ask) else None


def _changed(new, old):
    """Is this field actually being MOVED?

    A save sends the whole form, so every field arrives on every save.
    Comparing numerically keeps 0.10 and 0.1 the same value, and keeps
    a guard from refusing a save that changes something else entirely.
    """
    if new in (None, '') or old in (None, ''):
        return bool(new not in (None, '')) != bool(old not in (None, ''))
    try:
        return abs(float(new) - float(old)) > 1e-9
    except (TypeError, ValueError):
        return new != old


def _open_position(snapshot, key):
    """The refusal message for a pair that is not free to be changed.

    A leftover row is one resolving symbol away from a second live
    position on the same underlying — but a pair carrying money must not
    be renamed or deleted out from under it either.
    """
    row = (snapshot.get('pairs') or {}).get(key) or {}
    net = row.get('net_position') or 0.0
    if not net:
        return None
    return (f'{key} has {net:+g} spreads open. Flatten it first — renaming '
            f'or removing it now would leave the position with nothing '
            f'watching it.')


def main():
    import argparse
    parser = argparse.ArgumentParser(description='NEXUS IB web UI')
    parser.add_argument('--config', default='config.json')
    parser.add_argument('--status', default='status.json')
    parser.add_argument('--commands', default='commands.jsonl')
    parser.add_argument('--results', default='results.json')
    parser.add_argument('--db', default='ibtrader.db')
    parser.add_argument('--host', default='127.0.0.1')
    parser.add_argument('--port', type=int, default=8010)
    args = parser.parse_args()
    # The screen's own process logs too: a refused command, a lock, a
    # settings change. Without it the only record of what the operator
    # did was the console window they closed.
    from . import logsetup
    logging.basicConfig(level=logging.INFO,
                        format='%(asctime)s - %(levelname)s - [web] '
                               '%(message)s',
                        handlers=[logging.StreamHandler(sys.stdout)])
    logsetup.setup('web')
    # The screen polls three times a second; a line for each poll buried
    # every error in web.log. Button presses and failures still log.
    logsetup.quiet_polling()
    app = create_app(args.status, args.commands, args.results, args.config,
                     args.db)
    # Telegram, if .env carries a bot token. The token is read from the
    # environment only — never from config.json, never logged.
    if cfg.load_dotenv is not None:
        cfg.load_dotenv(os.path.join(
            os.path.dirname(os.path.abspath(args.config)) or '.', '.env'))
    from . import telegram
    telegram.start(app)
    # Never Flask's debug mode or reloader, whatever the environment says:
    # an old Stat_Arb_W3 .env carries FLASK_DEBUG=true, and Flask obeys it
    # on its own - an interactive debugger on the trading desk, and a
    # reloader that runs a second copy of this process (and its Telegram
    # bot) beside the first.
    app.run(host=args.host, port=args.port, threaded=True, debug=False,
            use_reloader=False)


if __name__ == '__main__':
    main()
