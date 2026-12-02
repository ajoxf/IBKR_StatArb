"""BACKTEST REPORT: the desk's own Algo, replayed over a window of IBKR
history, written up trade by trade with MAE and MFE.

    py -3.11 tools\\backtest_report.py --pair "HO CL" --from "2026-11-27 08:00" --to "2026-12-01 16:00"

Run it on the PC where NEXUS IB is installed, with IB Gateway (or TWS)
logged in - on this PC or another, as set on the Exchanges page. It reads
config.json for the pair, its Algo settings, fees and margin, connects to
IBKR READ-ONLY under its own client ID (the desk's + 7, so the running
desk is not disturbed), and replays the Algo exactly as the Algo
window's backtest does:

- the pair's own settings: entry z and ARMING (armed past the entry z,
  entered coming back inside it), every filter, the TP / SL;
- IBKR's own candles at the Algo's timeframe (15 minutes);
- the window in EXCHANGE time (US Central, the NYMEX clock); the day
  before it warms the band and the arming up, and only trades ENTERED
  inside it are counted;
- a TIME STOP of --time-stop-hours (default 5): a trade still on after
  that is closed, as the Algo's time stop would. Run beside it: the
  pair's settings as saved, for comparison.

It writes reports\\backtest_<pair>_<from>.html (open it in the browser)
and a .csv beside it, and prints the summary. Nothing is ever sent.
"""

import argparse
import csv
import datetime
import html
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

try:
    from dotenv import load_dotenv
    load_dotenv(os.path.join(ROOT, '.env'))
except ImportError:
    pass

from zoneinfo import ZoneInfo                         # noqa: E402

from ibtrader.config import TraderConfig              # noqa: E402
from ibtrader.coordinator import Coordinator          # noqa: E402
from ibtrader.legs import LocalLeg                    # noqa: E402

CT = ZoneInfo('America/Chicago')
REASONS = {'STOP_LOSS': 'stop loss', 'PROFIT_TARGET': 'target',
           'Z_STOP': 'z-stop', 'MEAN_REVERSION': 'mean',
           'TIME_STOP': 'time stop', 'still open': 'still open'}


def ct(epoch):
    if epoch is None:
        return '—'
    return datetime.datetime.fromtimestamp(epoch, CT).strftime(
        '%a %d %b %H:%M CT')


def hours(seconds):
    if seconds is None:
        return '—'
    h, m = divmod(int(seconds) // 60, 60)
    return f'{h}h {m:02d}m'


def money(x):
    return '—' if x is None else f'{x:+,.2f}'


def points(x, digits=4):
    return '—' if x is None else f'{x:+.{digits}f}'


def find_pair(config, wanted):
    """A pair by its key or its name (case-insensitive), or why not."""
    wanted_l = wanted.strip().lower()
    for key, pair in config.pairs.items():
        if key.lower() == wanted_l or (pair.name or '').lower() == wanted_l:
            return pair, None
    names = ', '.join(f'"{p.name}"' for p in config.pairs.values())
    return None, f'no pair "{wanted}" in config.json - the pairs are: {names}'


def feed_for(account):
    if account.is_sim:
        from ibtrader.simfeed import SimFeed
        return SimFeed(account)
    from ibtrader.ib_feed import IBFeed
    return IBFeed(account, client_id_offset=7)


def connect(config, pair):
    legs = {}
    for name in {pair.account_a, pair.account_b}:
        account = config.accounts.get(name)
        if account is None:
            sys.exit(f'the pair\'s price source "{name}" is not in config.json')
        leg = LocalLeg(feed_for(account))
        print(f'Connecting to {account.exchange} '
              f'{getattr(account, "host", "")}:{getattr(account, "port", "")}'
              f' (read-only)...')
        if not leg.connect():
            sys.exit('IBKR did not answer: '
                     f'{getattr(leg.broker, "last_error", None) or "no answer"}'
                     ' - is IB Gateway running and logged in, and is this PC '
                     'allowed in its API settings?')
        legs[name] = leg
    return legs


def wait_for_prices(coordinator, pair, seconds=20.0):
    """The replay prices trades at today's bid-ask: wait for one."""
    end = time.time() + seconds
    while time.time() < end:
        coordinator.poll_once()
        md = coordinator.market.get(pair.key) or {}
        if md.get('long_spread') is not None and \
                md.get('short_spread') is not None:
            return True
        time.sleep(0.5)
    return False


def run(coordinator, pair, start, end, overrides=None, minutes=True):
    answer = coordinator.algo_backtest(pair.key, start=start, end=end,
                                       overrides=overrides, minutes=minutes)
    if not answer.get('ok'):
        sys.exit(f'the backtest could not run: {answer.get("reason")}')
    return answer


def stats(trades):
    closed = [t for t in trades if t.get('pnl') is not None]
    wins = [t for t in closed if t['pnl'] > 0]
    losses = [t for t in closed if t['pnl'] <= 0]

    def avg(values):
        values = [v for v in values if v is not None]
        return sum(values) / len(values) if values else None
    return {
        'trades': len(trades), 'closed': len(closed), 'wins': len(wins),
        'losses': len(losses),
        'win_rate': len(wins) / len(closed) * 100 if closed else None,
        'net': sum(t['pnl'] for t in closed) if closed else None,
        'avg_win': avg([t['pnl'] for t in wins]),
        'avg_loss': avg([t['pnl'] for t in losses]),
        'best': max((t['pnl'] for t in closed), default=None),
        'worst': min((t['pnl'] for t in closed), default=None),
        'avg_mae': avg([t.get('mae') for t in trades]),
        'avg_mfe': avg([t.get('mfe') for t in trades]),
        'worst_mae': min((t['mae'] for t in trades
                          if t.get('mae') is not None), default=None),
        'avg_hold': avg([t.get('duration_sec') for t in trades]),
        'exits': {r: sum(1 for t in trades if t.get('reason') == r)
                  for r in sorted({t.get('reason') for t in trades})},
    }


def summary_lines(title, s):
    rate = '—' if s['win_rate'] is None else f"{s['win_rate']:.0f}%"
    exits = ', '.join(f"{REASONS.get(r, r)} {n}"
                      for r, n in s['exits'].items()) or '—'
    return [
        f'{title}',
        f"  trades {s['trades']}  |  won {s['wins']}  lost {s['losses']}"
        f"  |  win rate {rate}  |  net {money(s['net'])}",
        f"  avg win {money(s['avg_win'])}  avg loss {money(s['avg_loss'])}"
        f"  |  best {money(s['best'])}  worst {money(s['worst'])}",
        f"  avg MAE {money(s['avg_mae'])}  worst MAE {money(s['worst_mae'])}"
        f"  avg MFE {money(s['avg_mfe'])}  |  avg hold "
        f"{hours(s['avg_hold'])}",
        f'  exits: {exits}',
    ]


def rows_for(trades):
    out = []
    for n, t in enumerate(trades, 1):
        out.append({
            '#': n, 'side': 'H to L (sell)' if t['side'] == 'SELL'
            else 'L to H (buy)',
            'entered (CT)': ct(t.get('opened_at')),
            'exited (CT)': ct(t.get('closed_at')),
            'held': hours(t.get('duration_sec')),
            'entry': points(t.get('entry'), 4).lstrip('+'),
            'exit': points(t.get('exit'), 4).lstrip('+'),
            'entry z': points(t.get('entry_z'), 2),
            'exit reason': REASONS.get(t.get('reason'), t.get('reason')),
            'P&L $': money(t.get('pnl')),
            'MAE pts': points(t.get('mae_points')),
            'MAE $': money(t.get('mae')),
            'MFE pts': points(t.get('mfe_points')),
            'MFE $': money(t.get('mfe')),
        })
    return out


def leg_bars(coordinator, pair, start_epoch, tf_min):
    """Each leg's own candle closes from IBKR over the replay, as the
    desk reads them (a quoted leg x its scale) - {time: close}."""
    days = max(1, int((time.time() - start_epoch) // 86400) + 2)
    count = int(days * 1440 / tf_min) + 50
    out = {}
    for name, account, symbol in (('a', pair.account_a, pair.symbol_a),
                                  ('b', pair.account_b, pair.symbol_b)):
        leg = coordinator.legs.get(account)
        bars = leg.rates(symbol, tf_min, count) if leg else None
        out[name] = {int(b['time']): b['close'] for b in bars or ()}
    return out


def write_candles(path, pair, answer, bars):
    beta = float(pair.hedge_ratio)
    with open(path, 'w', newline='', encoding='utf-8') as f:
        writer = csv.writer(f)
        writer.writerow(['candle opens (CT)', 'leg A close', 'leg B close',
                         'B - beta x A', 'spread the replay used',
                         'trade'])
        opened = {int(t['opened_at']): f"enter {t['side']}"
                  for t in answer['trades'] if t.get('opened_at')}
        closed = {int(t['closed_at']): f"exit ({t.get('reason')})"
                  for t in answer['trades'] if t.get('closed_at')}
        for at, spread in answer.get('candles') or ():
            key = int(at)
            a = (bars.get('a') or {}).get(key)
            b = (bars.get('b') or {}).get(key)
            own = None if a is None or b is None else b - beta * a
            note = ' '.join(x for x in (opened.get(key + 900),
                                        closed.get(key + 900)) if x)
            writer.writerow([
                datetime.datetime.fromtimestamp(at, CT).strftime(
                    '%Y-%m-%d %H:%M'),
                '' if a is None else f'{a:.6g}',
                '' if b is None else f'{b:.6g}',
                '' if own is None else f'{own:.4f}', f'{spread:.4f}', note])


def write_csv(path, trades):
    rows = rows_for(trades)
    with open(path, 'w', newline='', encoding='utf-8') as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]) if rows
                                else ['#'])
        writer.writeheader()
        writer.writerows(rows)


def table(rows):
    if not rows:
        return '<p>No trade was entered inside the window.</p>'
    head = ''.join(f'<th>{html.escape(k)}</th>' for k in rows[0])
    body = ''
    for row in rows:
        pnl = row['P&L $']
        tone = 'up' if pnl.startswith('+') and pnl != '+0.00' else (
            'down' if pnl.startswith('-') else '')
        body += f'<tr class="{tone}">' + ''.join(
            f'<td>{html.escape(str(v))}</td>' for v in row.values()) + '</tr>'
    return f'<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>'


def as_positions(pair, answer, margin=None):
    """The replay's trades as the desk RECORDS a trade - so the Trader
    report reads them exactly as it reads real ones: a BT-n ticket, the
    Algo as source, the spread in and out, k, its net, and its worst and
    best points (MAE / MFE) with when they came."""
    k = (answer.get('k') or 0.0) * (answer.get('qty') or 1.0) or None
    rows, events = [], []
    for n, t in enumerate(answer['trades'], 1):
        if t.get('closed_at') is None:
            continue                    # still open at the window's end
        pid = f'BT-{n}'
        qty = t.get('quantity') or 1.0
        units = None if t.get('mae') is None or not t.get('mae_points') \
            else abs(t['mae'] / t['mae_points'])
        if units is None and t.get('mfe_points'):
            units = abs(t['mfe'] / t['mfe_points'])
        rows.append({
            'position_id': pid, 'pair_key': pair.key, 'side': t['side'],
            'quantity': qty, 'entry_spread': t['entry'],
            'exit_spread': t['exit'], 'spread_units': units or k,
            'order_type': 'BACKTEST', 'opened_at': t['opened_at'],
            'closed_at': t['closed_at'],
            'close_reason': 'Algo: ' + REASONS.get(t.get('reason'),
                                                   t.get('reason') or ''),
            'realized_pnl': t.get('pnl'), 'source': 'ALGO',
            'entry_margin': None if margin is None else margin * qty,
            'peak_pnl': t.get('mfe'), 'peak_min': t.get('mfe_min'),
            'trough_pnl': t.get('mae'), 'trough_min': t.get('mae_min'),
            'leg_a': {'symbol': pair.symbol_a}, 'leg_b': {'symbol': pair.symbol_b},
            'exit_levels': {}})
        events.append({'kind': 'algo_signal', 'pair_key': pair.key,
                       'at': t['opened_at'],
                       'detail': {'action': 'ENTER', 'z': t.get('entry_z')}})
        events.append({'kind': 'algo_order', 'pair_key': pair.key,
                       'at': t['opened_at'],
                       'detail': {'action': 'ENTER', 'ok': True,
                                  'position_id': pid}})
    return rows, events


def trader_report(config, pair, window, answer, margin, title_bits,
                  capital=None):
    """The desk's own Trader report page (the format the live record
    is reported in), over the backtest's trades, with a BACKTEST banner."""
    from ibtrader import analysis, report as trade_report
    trade_report.DISPLAY_ZONE = CT     # trades on the exchange's clock
    positions, events = as_positions(pair, answer, margin)
    if capital is None:
        capital = float(config.get('CAPITAL_MANAGED', 0.0) or 0.0)
    body = analysis.report(positions, events, now=window['to'],
                           capital=capital, period_start=window['from'])
    days = max(1.0, (window['to'] - window['from']) / 86400.0)
    page = trade_report.render(body, {pair.key: pair.name or pair.key},
                               days, pair.key, window['to'],
                               desk_name='NEXUS IB - BACKTEST')
    banner = ('<div style="background:#fff4d6;border:1px solid #e0b84a;'
              'padding:8px 12px;margin:0 0 12px;font:13px system-ui">'
              '<b>BACKTEST - a signal replay, not a trading record.</b> ' +
              html.escape(title_bits) + '</div>')
    return page.replace('<body>', '<body>' + banner, 1) \
        if '<body>' in page else banner + page


def write_html(path, pair, window, params, with_stop, saved, stop_hours):
    def block(title, answer):
        s = stats(answer['trades'])
        lines = summary_lines(title, s)
        return ('<h2>' + html.escape(lines[0]) + '</h2><pre>' +
                html.escape('\n'.join(l.strip() for l in lines[1:])) +
                '</pre>' + table(rows_for(answer['trades'])))
    caveats = ''.join(f'<li>{html.escape(c)}</li>'
                      for c in with_stop.get('caveats') or [])
    page = f"""<!doctype html><html><head><meta charset="utf-8">
<title>Backtest - {html.escape(pair.name or pair.key)}</title>
<style>
body {{ font: 13px system-ui, sans-serif; margin: 24px; color: #111; }}
h1 {{ font-size: 18px; }} h2 {{ font-size: 15px; margin-top: 28px; }}
table {{ border-collapse: collapse; margin-top: 8px; }}
th, td {{ border: 1px solid #ccc; padding: 3px 7px; text-align: right;
         white-space: nowrap; }}
th {{ background: #f2f2f2; }}
tr.up td {{ background: #eefaf0; }} tr.down td {{ background: #fdeeee; }}
pre {{ background: #f7f7f7; padding: 8px; }}
.note {{ color: #555; }}
</style></head><body>
<h1>Backtest - {html.escape(pair.name or pair.key)}</h1>
<p>Window <b>{ct(window['from'])} - {ct(window['to'])}</b>,
{window['timeframe_min']}-minute IBKR candles. The pair's own Algo:
arm at |z| &ge; {params['entry_z']} (entered coming back by
{params['reentry_back']}), band {params['length']} candles,
filters and TP / SL as saved. Nothing was sent.</p>
<p class="note">MAE: the furthest the spread went AGAINST a trade
between its entry and its exit; MFE: the furthest it went FOR it - on
candle closes, in points and in dollars for the Algo's size.</p>
{block(f'With a {stop_hours:g}-hour time stop', with_stop)}
{block("The pair's settings as saved (for comparison)", saved)
 if saved is not None else ''}
<h2>What a backtest cannot see</h2><ul>{caveats}</ul>
</body></html>"""
    with open(path, 'w', encoding='utf-8') as f:
        f.write(page)


def main():
    parser = argparse.ArgumentParser(
        description='Replay a pair\'s Algo over a window of IBKR history, '
                    'with MAE / MFE per trade. Nothing is sent.')
    parser.add_argument('--pair', required=True,
                        help='the pair\'s name as on the desk, or its key')
    parser.add_argument('--from', dest='start', required=True,
                        help='window start, exchange time (CT): '
                             '"YYYY-MM-DD HH:MM"')
    parser.add_argument('--to', dest='end', default=None,
                        help='window end, CT (default: now)')
    parser.add_argument('--time-stop-hours', type=float, default=5.0,
                        help='close a trade still on after this many hours '
                             '(default 5; 0 = the pair\'s own setting)')
    parser.add_argument('--candles', action='store_true',
                        help='one look per candle at its close, instead of '
                             'every 1-minute close (the default)')
    parser.add_argument('--capital', type=float, default=None,
                        help='the capital to measure returns, Sharpe and '
                             'drawdown % on (default: CAPITAL_MANAGED on '
                             'the desk, if set)')
    parser.add_argument('--config', default=os.path.join(ROOT,
                                                         'config.json'))
    parser.add_argument('--out', default=os.path.join(ROOT, 'reports'))
    args = parser.parse_args()

    config = TraderConfig.from_file(args.config)
    pair, why = find_pair(config, args.pair)
    if pair is None:
        sys.exit(why)
    legs = connect(config, pair)
    coordinator = Coordinator(config, legs, sleep=lambda s: None)
    coordinator.start()
    try:
        if not wait_for_prices(coordinator, pair):
            sys.exit('no live price for the pair yet - the replay prices '
                     'trades at today\'s bid-ask. Is the market open, and '
                     'are both legs subscribed?')
        start = args.start.replace(' ', 'T')
        end = args.end.replace(' ', 'T') if args.end else None
        from ibtrader import algo as algo_module
        saved_params = algo_module.clean_params(pair.algo_params)
        candles = None
        overrides = None
        if args.time_stop_hours > 0:
            candles = max(1, int(round(args.time_stop_hours * 60.0 /
                                       saved_params['timeframe_min'])))
            overrides = {'time_stop_on': True,
                         'time_stop_candles': candles}
        print(f'Replaying "{pair.name}" {start} -> {end or "now"} CT...')
        minutes = not args.candles
        print('  on IBKR 1-minute closes (the band from 15-minute candles, '
              'the Algo judged every minute, as live)...' if minutes else
              '  one look per candle, at its close...')
        with_stop = run(coordinator, pair, start, end, overrides, minutes)
        saved = run(coordinator, pair, start, end, None, minutes) \
            if overrides else None
        legs_bars = leg_bars(coordinator, pair, with_stop['window']['from']
                             - 86400, saved_params['timeframe_min'])
    finally:
        for leg in legs.values():
            leg.close()

    os.makedirs(args.out, exist_ok=True)
    stem = 'backtest_' + ''.join(
        c if c.isalnum() else '_' for c in (pair.name or pair.key)) + \
        '_' + start.replace(':', '').replace('-', '')
    html_path = os.path.join(args.out, stem + '.html')
    csv_path = os.path.join(args.out, stem + '.csv')
    write_html(html_path, pair, with_stop['window'], saved_params,
               with_stop, saved,
               args.time_stop_hours if overrides else 0)
    write_csv(csv_path, with_stop['trades'])
    # The same backtest in the desk's TRADER REPORT format - statistics,
    # Sharpe / Sortino, drawdown, the journal, worst / best points (MAE /
    # MFE) and the stop study - as the live record is reported.
    margin = (coordinator.margin_detail(pair) or {}).get('money')
    window = with_stop['window']
    bits = (f"{pair.name or pair.key} - window {ct(window['from'])} to "
            f"{ct(window['to'])}, {window['timeframe_min']}-minute IBKR "
            f"candles, the pair's Algo as saved"
            + (', judged on every 1-minute close' if minutes
               else ', one look per candle')
            + (f", with a {args.time_stop_hours:g}-hour time stop"
               if overrides else '') +
            ('' if margin else ' - margin not entered, so returns on '
                               'margin are not measured') + '.')
    trader_path = os.path.join(args.out, stem + '_trader_report.html')
    with open(trader_path, 'w', encoding='utf-8') as f:
        f.write(trader_report(config, pair, window, with_stop, margin, bits,
                              args.capital))

    print()
    title = (f'With a {args.time_stop_hours:g}-hour time stop '
             f'({candles} candles)' if overrides
             else "The pair's settings as saved")
    for line in summary_lines(title, stats(with_stop['trades'])):
        print(line)
    if saved is not None:
        for line in summary_lines("The pair's settings as saved",
                                  stats(saved['trades'])):
            print(line)
    print()
    print('Trades (exchange time, CT):')
    for row in rows_for(with_stop['trades']):
        print(f"  #{row['#']} {row['side']:14} in {row['entered (CT)']} "
              f"at {row['entry']} (z {row['entry z']})  out "
              f"{row['exited (CT)']} at {row['exit']}  {row['exit reason']}"
              f"  P&L {row['P&L $']}  MAE {row['MAE $']}  MFE {row['MFE $']}")
    held = sorted((with_stop.get('held') or {}).items(),
                  key=lambda kv: -kv[1])
    if held:
        print()
        print('Signals the Algo HELD BACK in the window, and why '
              '(times held; one signal can be held on several):')
        for reason, count in held[:12]:
            print(f'  {count:5}  {reason}')
    params = algo_module.clean_params(
        dict(pair.algo_params or {}, **(overrides or {})))
    print()
    print('Settings replayed: entry z {entry_z}, back {reentry_back}, band '
          '{length} x {timeframe_min}m, max entry z {max_entry_z}, edge '
          '{edge_on}, regime {regime_on}, trend {trend_on}, back to mean '
          '{reversion_on}, stop on {stop_loss_on} ({stop_mode}), target '
          '{target_mode}, time stop {time_stop_on} ({time_stop_candles} '
          'candles)'.format(**params))
    print(f"Stop / target used: {with_stop.get('levels')}")
    print()
    # THE CANDLES the replay read - each leg's close and the spread, on
    # the exchange's clock - to lay beside a chart candle by candle.
    candles_path = os.path.join(args.out, stem + '_candles.csv')
    write_candles(candles_path, pair, with_stop, legs_bars)
    print(f'Candles:       {candles_path}  (compare the spread with your '
          f'chart, candle by candle)')
    print(f'Trader report: {trader_path}')
    print(f'Trade list:    {html_path}')
    print(f'CSV:           {csv_path}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
