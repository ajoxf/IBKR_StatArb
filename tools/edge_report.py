"""EDGE REPORT: is there any reason to expect each pair to pay?

    py -3.11 tools\\edge_report.py                 (every enabled pair)
    py -3.11 tools\\edge_report.py --pair "HO CL"  (one)

Run it on the PC where NEXUS IB is installed, with IB Gateway (or TWS)
logged in. It reads config.json, connects to IBKR READ-ONLY under its own
client ID (the desk's + 7, so the running desk is not disturbed), and for
each pair:

- replays the pair's Algo, with its saved settings, over the last
  --days of IBKR's candles (30 at most - IBKR's limit at 15 minutes),
  exactly as the Algo window's backtest does: one look per candle, at
  today's bid-ask, with the commission;
- measures, in `ibtrader/edge.py`: the result after costs, the same
  trades entered at RANDOM candles (does the entry timing add anything?),
  each half of the window, the worst trade, how fast the spread reverts
  against the band, and - on a year of daily bars - whether beta and the
  pair's tie hold;
- gives each pair a verdict, and says which test it failed.

It writes reports\\edge_report_<date>.html (open it in the browser) and
a .csv beside it, and prints the verdicts. Nothing is ever sent.

What it cannot do: the settings were chosen by the trader, maybe on this
same history, so every pass is IN SAMPLE. Thirty days is a short sample
for a spread whose cycle is weeks. A pass is evidence, not proof.
"""

import argparse
import csv
import datetime
import html
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, 'tools'))

try:
    from dotenv import load_dotenv
    load_dotenv(os.path.join(ROOT, '.env'))
except ImportError:
    pass

from zoneinfo import ZoneInfo                         # noqa: E402

from ibtrader import edge                             # noqa: E402

CT = ZoneInfo('America/Chicago')
DASH = '—'
#: Daily bars read for the long view (about a year of trading days).
DAILY_BARS = 260

COLOURS = {
    'EDGE SHOWN (IN SAMPLE)': '#1b7f3b',
    'UNSTABLE': '#b26a00', 'NO EVIDENCE OF EDGE': '#b26a00',
    'LOSES AFTER COSTS': '#b3261e',
    'NOT ENOUGH TRADES': '#555', 'NOT JUDGED': '#555', 'NOT PRICED': '#555',
    'COULD NOT RUN': '#555',
}


def day(epoch):
    if epoch is None:
        return DASH
    return datetime.datetime.fromtimestamp(epoch, CT).strftime('%d %b %Y')


def money(x):
    return DASH if x is None else f'{x:+,.2f}'


def num(x, fmt='{:.2f}'):
    return DASH if x is None else fmt.format(x)


def pct(x, digits=0):
    return DASH if x is None else f'{x:.{digits}%}'


def summary_row(name, result):
    """One pair's line for the table and the CSV."""
    if result.get('error'):
        return {'pair': name, 'verdict': 'COULD NOT RUN',
                'why': result['error'], 'trades': DASH, 'net': DASH,
                'per trade': DASH, 'random did as well': DASH,
                '1st half': DASH, '2nd half': DASH,
                'half-life (h)': DASH, 'band memory (h)': DASH,
                'warnings': ''}
    s = result['stats']
    first, second = result['halves']
    rev = result['reversion']
    return {'pair': name, 'verdict': result['verdict'],
            'why': result['why'], 'trades': s['closed'],
            'net': money(s['net']), 'per trade': money(s['expectancy']),
            'random did as well': pct(result['random'].get('p_value'), 1),
            '1st half': money(first['net']), '2nd half': money(second['net']),
            'half-life (h)': num(rev['half_life_hours'], '{:.1f}'),
            'band memory (h)': num(rev['band_memory_hours'], '{:.1f}'),
            'warnings': ' | '.join(result['warnings'])}


def _detail(name, result):
    e = html.escape
    if result.get('error'):
        return (f'<section><h2>{e(name)}</h2><p class="verdict" '
                f'style="background:#555">COULD NOT RUN</p>'
                f'<p>{e(result["error"])}</p></section>')
    s, null, rev = result['stats'], result['random'], result['reversion']
    first, second = result['halves']
    long = result.get('long') or {}
    w = result['window']
    colour = COLOURS.get(result['verdict'], '#555')
    rows = [
        ('Window', f'{day(w["from"])} to {day(w["to"])} - {w["candles"]} '
                   f'candles of {w["timeframe_min"]} min'),
        ('Closed trades', s['closed']),
        ('Net after costs', money(s['net'])),
        ('Per trade (expectancy)', money(s['expectancy'])),
        ('t-statistic of the mean', num(s['t_stat'])),
        ('Win rate', pct(s['win_rate'])),
        ('Average win / loss', f'{money(s["avg_win"])} / '
                               f'{money(s["avg_loss"])}'),
        ('Profit factor', num(s['profit_factor'])),
        ('Best / worst trade', f'{money(s["best"])} / {money(s["worst"])}'),
        ('Worst trade vs all wins', pct(s['worst_share'])),
        ('P&L skew', num(s['skew'])),
        ('Random entries: average net', money(null.get('mean'))),
        ('Random entries: 95th percentile', money(null.get('p95'))),
        ('Random entries that did as well',
         pct(null.get('p_value'), 1) if null.get('p_value') is not None
         else e(null.get('why') or DASH)),
        ('First half: trades / net', f'{first["closed"]} / '
                                     f'{money(first["net"])}'),
        ('Second half: trades / net', f'{second["closed"]} / '
                                      f'{money(second["net"])}'),
        ('Half-life of the spread', num(rev['half_life_hours'],
                                        '{:.1f} h')),
        ('Band memory (length x timeframe)',
         num(rev['band_memory_hours'], '{:.1f} h')),
        ('Average hold', num(rev['avg_hold_hours'], '{:.1f} h')),
        ('Reverts to a mean? (Dickey-Fuller)',
         edge.say_level(rev['df_t'], edge.DF_CRITICAL)),
    ]
    if long.get('why'):
        rows.append(('Daily history', e(long['why'])))
    elif long:
        for label, part in (('whole', long['whole']),
                            ('1st half', long['first']),
                            ('2nd half', long['second'])):
            rows.append((f'Daily, {label}: beta / tie / half-life',
                         f'{num(part["beta"], "{:.4f}")} / '
                         f'{edge.say_level(part["coint_t"], edge.EG_CRITICAL)}'
                         f' / {num(part["half_life_days"], "{:.1f} days")}'))
        rows.append(('Beta moved between the halves',
                     pct(long.get('beta_drift'))))
        rows.append(('Daily bars', f'{long["days"]}, {day(long["from"])} to '
                                   f'{day(long["to"])}'))
    if result.get('capital'):
        cap = edge.capital_log(result.get('trades') or (),
                               result['capital'], CT)['summary']
        rows.append((f'On ${result["capital"]:,.0f}: return / max '
                     f'drawdown', f'{pct(cap["return_pct"], 2)} / '
                     f'{money(cap["max_drawdown"])} '
                     f'({pct(cap["max_drawdown_pct"], 2)})'))
    if rev.get('segments'):
        rows.append(('Months that revert (5%)',
                     f'{rev["segments_reverting"]} of {rev["segments"]} '
                     f'pairs of contract months'))
    table = ''.join(f'<tr><th>{e(str(a))}</th><td>{e(str(b))}</td></tr>'
                    for a, b in rows)
    warn = ''.join(f'<li>{e(x)}</li>' for x in result['warnings'])
    segs = ''
    if result.get('segments'):
        lines = ''.join(
            f'<tr><td>{e(seg["label"])}</td><td>{day(seg["from"])}</td>'
            f'<td>{day(seg["to"])}</td><td>{seg["trades"]}</td>'
            f'<td>{money(seg["net"])}</td>'
            f'<td>{e(seg.get("why") or "")}</td></tr>'
            for seg in result['segments'])
        segs = ('<h3>Month by month (each a pair of contracts; the band '
                'restarts at every roll)</h3><table><tr><th>months held'
                '</th><th>from</th><th>to</th><th>trades</th><th>net</th>'
                '<th></th></tr>' + lines + '</table>')
    notes = ''
    if result.get('note'):
        notes += f'<p><b>History:</b> {e(result["note"])}</p>'
    if result.get('caveats'):
        notes += ('<h3>What this replay cannot see</h3><ul>' +
                  ''.join(f'<li>{e(c)}</li>' for c in result['caveats'])
                  + '</ul>')
    return (f'<section><h2>{e(name)}</h2>'
            f'<p class="verdict" style="background:{colour}">'
            f'{e(result["verdict"])}</p><p>{e(result["why"])}</p>'
            + (f'<h3>Worth knowing</h3><ul>{warn}</ul>' if warn else '')
            + f'<table class="detail">{table}</table>{segs}{notes}'
            + '</section>')


def book_trades(results):
    """Every pair's trades in one list, each with its pair's name."""
    out = []
    for name, result in results:
        for t in result.get('trades') or ():
            out.append(dict(t, pair=name))
    return out


def _book(results, capital):
    """The whole book on `capital`: summary, month by month, and every
    trade with the equity and drawdown after it."""
    e = html.escape
    log = edge.capital_log(book_trades(results), capital, CT)
    s = log['summary']
    sizes = ', '.join(f'{name} {r.get("qty"):g}' for name, r in results
                      if r.get('qty') is not None)
    facts = [
        ('Capital', f'${capital:,.0f}'),
        ('Trades booked', s['trades']),
        ('From / to', f'{day(s["from"])} to {day(s["to"])}'),
        ('Net P&L after costs', money(s['net'])),
        ('Return on capital', pct(s['return_pct'], 2)),
        ('Annualised', pct(s['annualised_pct'], 2)),
        ('Ending equity', DASH if s['end_equity'] is None
         else f'${s["end_equity"]:,.2f}'),
        ('Maximum drawdown', f'{money(s["max_drawdown"])} '
                             f'({pct(s["max_drawdown_pct"], 2)}), '
                             f'{day(s["max_drawdown_from"])} to '
                             f'{day(s["max_drawdown_at"])}'
         if s['max_drawdown'] else money(s['max_drawdown'])),
        ('Longest time below a high', num(s['longest_drawdown_days'],
                                          '{:.0f} days')),
        ('Months up / months traded', f'{s["months_up"]} / {s["months"]}'),
        ('Best / worst month', f'{money(s["best_month"])} / '
                               f'{money(s["worst_month"])}'),
        ('Size traded (spreads per signal)', sizes or DASH),
    ]
    table = ''.join(f'<tr><th>{e(str(a))}</th><td>{e(str(b))}</td></tr>'
                    for a, b in facts)
    month_rows = ''.join(
        f'<tr><td>{e(m)}</td><td>{money(v)}</td>'
        f'<td>{pct(v / capital, 2)}</td></tr>' for m, v in log['months'])
    trade_rows = ''.join(
        f'<tr><td>{r["n"]}</td><td>{e(r["pair"])}</td>'
        f'<td>{e(str(r.get("segment") or ""))}</td>'
        f'<td>{"sell" if r["side"] == "SELL" else "buy"}</td>'
        f'<td>{e(_ct(r.get("opened_at")))}</td>'
        f'<td>{e(_ct(r.get("closed_at")))}</td>'
        f'<td>{num(r.get("entry_z"))}</td>'
        f'<td>{e(str(r.get("reason") or ""))}</td>'
        f'<td>{money(r["pnl"])}</td><td>{pct(r["return_pct"], 3)}</td>'
        f'<td>${r["equity"]:,.2f}</td><td>{money(r["drawdown"])}</td>'
        f'<td>{pct(r["drawdown_pct"], 2)}</td></tr>' for r in log['rows'])
    return f'''<h2>The book on ${capital:,.0f}</h2>
<p>Every pair's trades together, booked when they CLOSED (closed-trade
equity: a position still open is not marked in it). Each trade at the
size its pair's Algo is set to - returns on ${capital:,.0f} at that size,
not scaled up.</p>
<table class="detail">{table}</table>
<h3>Month by month</h3>
<table><tr><th>month</th><th>P&amp;L</th><th>on capital</th></tr>
{month_rows}</table>
<h3>Every trade</h3>
<table><tr><th>#</th><th>pair</th><th>months held</th><th>side</th>
<th>entered (CT)</th><th>exited (CT)</th><th>entry z</th><th>exit</th>
<th>P&amp;L</th><th>on capital</th><th>equity</th><th>drawdown</th>
<th>dd %</th></tr>{trade_rows}</table>'''


def render_html(results, generated_at, months=None, capital=None):
    """The whole report: [(pair name, edge.report(...) or {'error'})]."""
    e = html.escape
    head = list(summary_row('', {'error': 'header'}).keys())
    head.remove('why')
    head.remove('warnings')
    body = []
    for name, result in results:
        row = summary_row(name, result)
        colour = COLOURS.get(row['verdict'], '#555')
        cells = ''.join(
            f'<td style="color:#fff;background:{colour}">{e(str(row[h]))}'
            f'</td>' if h == 'verdict' else f'<td>{e(str(row[h]))}</td>'
            for h in head)
        body.append(f'<tr>{cells}</tr>')
    when = datetime.datetime.fromtimestamp(generated_at, CT).strftime(
        '%a %d %b %Y %H:%M CT')
    sample = ('' if months else ' - and a month is a short sample for a '
              'spread whose cycle is weeks')
    span = (f', over up to {months} months of chained contract months - '
            f'each leg kept its place in its chain and rolled before its '
            f'last trade' if months else ', over the last 30 days')
    return f'''<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<title>NEXUS IB - edge report</title>
<style>
body {{ font: 14px/1.45 system-ui, sans-serif; margin: 24px; color: #222;
       max-width: 1200px; }}
table {{ border-collapse: collapse; margin: 8px 0 20px; }}
th, td {{ border: 1px solid #ccc; padding: 4px 8px; text-align: left; }}
table.detail th {{ background: #f4f4f4; font-weight: 600; width: 300px; }}
.verdict {{ display: inline-block; color: #fff; padding: 4px 10px;
            font-weight: 700; border-radius: 3px; }}
.banner {{ background: #fff4d6; border: 1px solid #e0c060; padding: 10px; }}
section {{ border-top: 2px solid #ddd; margin-top: 24px; }}
</style></head><body>
<h1>Edge report</h1>
<p>Generated {e(when)}. A SIGNAL REPLAY of each pair's saved Algo
settings on IBKR's own candles, priced at today's bid-ask with the
commission{e(span)}. Nothing was sent.</p>
<div class="banner"><b>Read this first.</b> The verdict is the FIRST
test a pair fails, in this order: enough trades ({edge.MIN_TRADES}),
profitable after costs, better than random entries (at
{edge.P_LIMIT:.0%}), profitable in both halves of the window. Every pass
is IN SAMPLE - the settings were chosen on history like this{e(sample)}.
A pass is evidence, not proof. A fail is a reason to stop trading the pair on
these settings.</div>
{_book(results, capital) if capital else ''}
<h2>Verdicts</h2>
<table><tr>{''.join(f"<th>{e(h)}</th>" for h in head)}</tr>
{''.join(body)}</table>
<h2>How each is measured</h2><ul>
<li><b>Random did as well</b>: the same trades - sides and holding
times - entered at random candles and charged the same costs,
{edge.SIMS:,} times. The share that made at least what the Algo made.
Low is good: it is the chance the result is the spread's drift, not the
entry.</li>
<li><b>Half-life</b>: how long the spread takes to close half its gap to
its mean, on these candles. Against the band's memory and the hold.</li>
<li><b>Reverts to a mean</b>: the Dickey-Fuller statistic against its
published critical values. <b>Tie</b>: the same for the residual of leg
B on leg A on daily bars (Engle-Granger).</li>
</ul>
{''.join(_detail(name, result) for name, result in results)}
</body></html>
'''


def write_csv(path, results):
    rows = [summary_row(name, result) for name, result in results]
    with open(path, 'w', newline='', encoding='utf-8') as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]) if rows
                                else ['pair'])
        writer.writeheader()
        writer.writerows(rows)


def write_trades(path, results, capital=1_000_000):
    """Every trade, in the order it closed, with the equity and the
    drawdown after it on `capital`."""
    log = edge.capital_log(book_trades(results), capital, CT)
    with open(path, 'w', newline='', encoding='utf-8') as f:
        writer = csv.writer(f)
        writer.writerow(['#', 'pair', 'months held', 'side', 'entered (CT)',
                         'exited (CT)', 'entry', 'exit', 'entry z',
                         'exit reason', 'P&L', 'return on capital %',
                         'equity', 'drawdown', 'drawdown %', 'MAE', 'MFE'])
        for r in log['rows']:
            writer.writerow([
                r['n'], r['pair'], r.get('segment') or '', r.get('side'),
                _ct(r.get('opened_at')), _ct(r.get('closed_at')),
                r.get('entry'), r.get('exit'), r.get('entry_z'),
                r.get('reason'), round(r['pnl'], 2),
                round(r['return_pct'] * 100, 4), round(r['equity'], 2),
                round(r['drawdown'], 2),
                '' if r['drawdown_pct'] is None
                else round(r['drawdown_pct'] * 100, 4),
                r.get('mae'), r.get('mfe')])
    return log


def _ct(epoch):
    if epoch is None:
        return ''
    return datetime.datetime.fromtimestamp(epoch, CT).strftime(
        '%Y-%m-%d %H:%M')


def measure(coordinator, pair, days, sims, months=None, store=None,
            progress=None):
    """One pair's edge.report, or {'error': why} in words. With
    `months`, the long backtest over chained contract months."""
    from ibtrader import algo as algo_module
    from backtest_report import wait_for_prices
    if not wait_for_prices(coordinator, pair):
        return {'error': 'no live price for the pair - the replay prices '
                         'trades at today\'s bid-ask. Is the market open '
                         'and are both legs subscribed?'}
    if months:
        from ibtrader import longtest
        answer = longtest.run(coordinator, pair, months=months, store=store,
                              progress=progress)
    else:
        answer = coordinator.algo_backtest(pair.key, days=days,
                                           compare=False, minutes=False)
    if not answer.get('ok'):
        return {'error': f'the replay could not run: {answer.get("reason")}'}
    params = algo_module.clean_params(pair.algo_params)
    commission = coordinator._algo_cost(pair).get('commission')
    daily = {}
    for name, account, symbol in (('a', pair.account_a, pair.symbol_a),
                                  ('b', pair.account_b, pair.symbol_b)):
        leg = coordinator.legs.get(account)
        try:
            daily[name] = leg.rates(symbol, 1440, DAILY_BARS) if leg else None
        except Exception:
            daily[name] = None
    result = edge.report(answer, params['timeframe_min'], params['length'],
                         commission, daily.get('a'), daily.get('b'),
                         sims=sims)
    result['trades'] = answer.get('trades') or []
    result['qty'] = answer.get('qty')
    if months:
        result['segments'] = [
            {k: v for k, v in seg.items() if k != 'closes'}
            for seg in answer['segments']]
        result['note'] = answer.get('note')
        result['caveats'] = answer.get('caveats')
    return result


def main():
    import time
    parser = argparse.ArgumentParser(
        description='Is there an edge? Each pair\'s Algo replayed and '
                    'tested against random entries. Nothing is sent.')
    parser.add_argument('--pair', default=None,
                        help='one pair, by its name on the desk or its key '
                             '(default: every enabled pair)')
    parser.add_argument('--days', type=int, default=30,
                        help='days of candles to replay (default and most: '
                             '30)')
    parser.add_argument('--months', type=int, default=None,
                        help='the LONG backtest: chain the contract months '
                             'the pair would have held over this many '
                             'months (IBKR keeps about 24)')
    parser.add_argument('--capital', type=float, default=1_000_000.0,
                        help='the capital returns and drawdowns are '
                             'measured on (default 1,000,000)')
    parser.add_argument('--sims', type=int, default=edge.SIMS,
                        help=f'random runs per pair (default {edge.SIMS})')
    parser.add_argument('--config', default=os.path.join(ROOT,
                                                         'config.json'))
    parser.add_argument('--out', default=os.path.join(ROOT, 'reports'))
    args = parser.parse_args()

    from backtest_report import connect, find_pair
    from ibtrader.config import TraderConfig
    from ibtrader.coordinator import Coordinator

    config = TraderConfig.from_file(args.config)
    if args.pair:
        pair, why = find_pair(config, args.pair)
        if pair is None:
            sys.exit(why)
        pairs = [pair]
    else:
        pairs = list(config.enabled_pairs().values())
        if not pairs:
            sys.exit('no enabled pair in config.json')
    legs = {}
    for pair in pairs:
        for name, leg in connect(config, pair).items():
            legs.setdefault(name, leg)
    coordinator = Coordinator(config, legs, sleep=lambda s: None)
    coordinator.start()
    store = None
    if args.months:
        from ibtrader.longtest import HistoryStore
        store = HistoryStore(os.path.join(args.out, 'history_cache'))
        print(f'The long backtest: up to {args.months} months. The first '
              f'run reads every month from IBKR at its pace (it can take '
              f'an hour or more); expired months are then kept in '
              f'{store.folder} and read from there.')
    results = []
    try:
        for pair in pairs:
            name = pair.name or pair.key
            print(f'{name}: replaying '
                  + (f'up to {args.months} months' if args.months
                     else f'{args.days} days') + ' and testing...')
            try:
                result = measure(coordinator, pair, args.days, args.sims,
                                 months=args.months, store=store,
                                 progress=print)
                if 'error' not in result:
                    result['capital'] = args.capital
            except Exception as e:                    # one pair, not all
                result = {'error': f'{type(e).__name__}: {e}'}
            results.append((name, result))
            row = summary_row(name, result)
            print(f'  {row["verdict"]}: {row["why"]}')
            for warning in result.get('warnings') or ():
                print(f'  - {warning}')
    finally:
        for leg in legs.values():
            leg.close()

    os.makedirs(args.out, exist_ok=True)
    stamp = datetime.datetime.now(CT).strftime('%Y%m%d_%H%M')
    kind = f'edge_report_{args.months}m' if args.months else 'edge_report'
    html_path = os.path.join(args.out, f'{kind}_{stamp}.html')
    csv_path = os.path.join(args.out, f'{kind}_{stamp}.csv')
    with open(html_path, 'w', encoding='utf-8') as f:
        f.write(render_html(results, time.time(), args.months,
                            args.capital))
    write_csv(csv_path, results)
    trades_path = os.path.join(args.out, f'{kind}_{stamp}_trades.csv')
    log = write_trades(trades_path, results, args.capital)
    s = log['summary']
    print()
    print(f'The book on ${args.capital:,.0f}: {s["trades"]} trades, net '
          f'{money(s["net"])} ({pct(s["return_pct"], 2)}), max drawdown '
          f'{money(s["max_drawdown"])} ({pct(s["max_drawdown_pct"], 2)})')
    print(f'Trades: {trades_path}')
    print()
    print(f'Report: {html_path}')
    print(f'CSV:    {csv_path}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
