"""The Risk page, in a real browser: it renders the book's risk from the
snapshot, says why entries are withheld, shows a dash (never 0) for what
is not measured, and saves its limits through /api/settings."""

import json
import os
import threading
import time

import pytest

try:
    import playwright.sync_api as playwright_api
except ImportError as exc:                 # missing, or a blocked DLL
    pytest.skip(f'playwright unavailable: {exc}', allow_module_level=True)

from ibtrader import risk                                   # noqa: E402
from ibtrader.webapp import create_app                      # noqa: E402

from tests.test_ui_browser import chromium_path             # noqa: E402

WAIT = 10000


def _risk_section():
    days = list(range(30000, 30060))
    moves_a = {d: 0.02 * ((d * 7919) % 13 - 6) / 6 for d in days}
    moves_b = {d: 0.9 * moves_a[d] + 0.002 for d in days}
    pairs = {
        'ho': {'name': 'HO CL', 'sector': 'Energy', 'sigma': 0.02,
               'k': 42000, 'net_qty': 4, 'changes': moves_a, 'days': 59},
        'rb': {'name': 'RB CL', 'sector': 'Energy', 'sigma': 0.018,
               'k': 42000, 'net_qty': 0, 'changes': moves_b, 'days': 59},
        'zc': {'name': 'Corn Wheat', 'sector': 'Grains', 'sigma': None,
               'k': 5000, 'net_qty': 0, 'changes': {}, 'days': 3,
               'note': "3 days of both legs' daily closes"},
    }
    limits = {'pair_pct': 0.5, 'sector_pct': 0.75, 'book_pct': 1.0,
              'margin_pct': 30.0}
    dd = risk.drawdown(1_000_000, [(1, 20_000.0), (2, -80_000.0)], 0.0,
                       5.0, 10.0)
    state = risk.book(pairs, 1_000_000, limits, dd, 40_000.0)
    out = risk.public(state)
    out.update(capital=1_000_000, per_trade_pct=0.2, limits=limits,
               blocks=[{'pair': 'HO CL', 'side': 'BUY', 'qty': 4,
                        'reason': "this pair's risk would be 6,720 a day "
                                  "(0.67% of capital), over its 0.5% "
                                  "limit"}],
               sizing={'HO CL': {'by': 'VOL', 'qty': 2.0, 'note': None}},
               settings={'CAPITAL_MANAGED': 1_000_000})
    return out


@pytest.fixture(scope='module')
def site(tmp_path_factory):
    tmp = tmp_path_factory.mktemp('risk')
    paths = {n: str(tmp / f'{n}.json') for n in ('status', 'results',
                                                  'config')}
    paths['commands'] = str(tmp / 'commands.jsonl')
    with open(paths['config'], 'w', encoding='utf-8') as f:
        json.dump({'accounts': {}, 'pairs': {},
                   'settings': {'CAPITAL_MANAGED': 1_000_000}}, f)
    state = {'risk': _risk_section()}

    def publish():
        body = {'at': time.time(), 'pairs': {}, 'accounts': {}}
        if state['risk'] is not None:
            body['risk'] = state['risk']
        tmp_file = paths['status'] + '.tmp'
        with open(tmp_file, 'w', encoding='utf-8') as f:
            json.dump(body, f)
        os.replace(tmp_file, paths['status'])
    publish()
    app = create_app(paths['status'], paths['commands'], paths['results'],
                     paths['config'])
    from werkzeug.serving import make_server
    httpd = make_server('127.0.0.1', 0, app, threaded=True)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f'http://127.0.0.1:{httpd.server_port}', paths, state, publish
    httpd.shutdown()


@pytest.fixture(scope='module')
def browser():
    with playwright_api.sync_playwright() as pw:
        try:
            b = pw.chromium.launch(executable_path=chromium_path())
        except Exception as e:
            pytest.skip(f'chromium unavailable: {e}')
        yield b
        b.close()


def _open(browser, url):
    page = browser.new_page(viewport={'width': 1400, 'height': 900})
    page.errors = []
    page.on('pageerror', lambda e: page.errors.append(str(e)))
    page.goto(url + '/risk', wait_until='domcontentloaded')
    return page


def test_the_risk_page_shows_the_book_its_limits_and_why(site, browser):
    url, paths, state, publish = site
    page = _open(browser, url)
    page.wait_for_selector('#rk-limits tr td', timeout=WAIT)
    limits = page.inner_text('#rk-limits')
    assert 'Book (all pairs)' in limits and 'Sector: Energy' in limits
    assert 'Margin tied up' in limits and '4.00%' in limits
    tiles = page.inner_text('#rk-tiles')
    assert '1,000,000' in tiles and 'HALF SIZE' in tiles
    blocks = page.inner_text('#rk-blocks')
    assert 'HO CL' in blocks and '0.5% limit' in blocks
    pairs = page.inner_text('#rk-pairs')
    # Unmeasured is a dash and a reason, never 0.
    corn = [line for line in pairs.splitlines() if 'Corn Wheat' in line][0]
    assert '—' in corn and '3 days' in corn
    assert 'HO CL' in page.inner_text('#rk-corr')
    assert page.errors == []
    page.close()


def test_without_the_engine_the_page_says_so(site, browser):
    url, paths, state, publish = site
    saved = state['risk']
    state['risk'] = None
    publish()
    try:
        page = _open(browser, url)
        page.wait_for_function(
            "() => !document.getElementById('rk-banner').hidden", timeout=WAIT)
        assert 'engine is not running' in page.inner_text('#rk-banner')
        assert page.errors == []
        page.close()
    finally:
        state['risk'] = saved
        publish()


def test_the_limits_form_saves_through_settings(site, browser):
    url, paths, state, publish = site
    page = _open(browser, url)
    page.wait_for_selector('input[name=PAIR_RISK_LIMIT_PCT]', timeout=WAIT)
    page.fill('input[name=PAIR_RISK_LIMIT_PCT]', '0.4')
    page.fill('input[name=DD_STOP_PCT]', '8')
    page.click('#rk-save')
    page.wait_for_function(
        "() => document.getElementById('rk-saved').textContent"
        ".startsWith('saved')", timeout=WAIT)
    with open(paths['config'], encoding='utf-8') as f:
        settings = json.load(f)['settings']
    assert settings['PAIR_RISK_LIMIT_PCT'] == 0.4
    assert settings['DD_STOP_PCT'] == 8
    # CONTROL: a word where a number goes is not saved, and says so.
    page.fill('input[name=BOOK_RISK_LIMIT_PCT]', 'lots')
    page.click('#rk-save')
    page.wait_for_function(
        "() => document.getElementById('rk-saved').textContent"
        ".startsWith('not a number')", timeout=WAIT)
    with open(paths['config'], encoding='utf-8') as f:
        assert json.load(f)['settings']['BOOK_RISK_LIMIT_PCT'] == 1.0
    page.close()


def test_the_desk_links_to_the_risk_page_and_offers_vol_sizing():
    from pathlib import Path
    html = Path(__file__).resolve().parents[1].joinpath(
        'ibtrader', 'templates', 'index.html').read_text(encoding='utf-8')
    assert 'href="/risk"' in html
    assert '<option value="VOL">' in html
