"""THE EDGE REPORT: is there any reason to expect this pair to pay?

A backtest says what the Algo WOULD have made. That is not an edge: a
profitable month can be luck, a trend the band happened to sit on the
right side of, or one big winner. This module asks the questions that
separate a signal from luck, per pair, and answers each in numbers:

1. **After costs.** Expectancy per trade, net of both legs' bid-ask and
   the commission - the replay's own P&L, which already crosses the book.
2. **Better than random?** The same number of trades, on the same sides,
   held for the same times, but entered at RANDOM candles and charged
   the same costs - thousands of times. If random entries do as well
   often, the z-score entry added nothing: whatever was made, the
   spread's drift made it.
3. **Both halves.** The window split in two by entry time. A strategy
   that made it all in one half and lost in the other is not shown to
   work in the market as it is now.
4. **The worst trade.** How much of the gross winnings one loss gave
   back - the shape of a strategy that picks up pennies.
5. **Does the spread revert, and how fast?** The half-life of the
   spread on the replay's candles against the band's memory and the
   time trades are held. A band of 5 hours on a spread that takes 5
   days to come back is measuring noise.
6. **Is the pair stable?** On daily bars over the longer history IBKR
   gives: beta in each half, the Engle-Granger cointegration p-value,
   the daily half-life. Stationarity is the Dickey-Fuller statistic
   against its published critical values, computed here - no library.

**Unmeasured is not zero.** Each figure is None where it cannot be
measured, and the verdict says what is missing - it never reads a
missing figure as a pass.

**What this is NOT.** The settings were chosen by the trader, possibly
by looking at this very window: everything here is IN SAMPLE for them,
and the verdict says so. A pass is evidence, not proof.

NOTHING HERE CAN REACH AN ORDER: numbers in, numbers out, standard
library and `pairstats` only.
"""

import datetime
import math
import random

from . import pairstats

#: Fewer closed trades than this and nothing is judged.
MIN_TRADES = 20
#: Random entries doing as well this often or more = no evidence.
P_LIMIT = 0.05
#: Random runs per pair. Seeded, so a report is reproducible.
SIMS = 2000
SEED = 20261204
#: One loss giving back more than this share of the gross wins.
WORST_SHARE_WARN = 0.5
#: Beta moving more than this between the two halves of the daily data.
BETA_DRIFT_WARN = 0.25


def _mean(xs):
    return sum(xs) / len(xs) if xs else None


def _sd(xs):
    if len(xs) < 2:
        return None
    m = _mean(xs)
    return math.sqrt(sum((x - m) ** 2 for x in xs) / (len(xs) - 1))


def trade_stats(trades):
    """The closed trades' figures - {'closed', 'net', 'expectancy', 'sd',
    't_stat', 'win_rate', 'avg_win', 'avg_loss', 'profit_factor',
    'worst', 'best', 'gross_wins', 'worst_share', 'skew'}. A trade with
    no P&L (still open, or not priced) is left out, never counted as 0."""
    pnl = [float(t['pnl']) for t in trades or ()
           if t.get('pnl') is not None]
    out = {'closed': len(pnl), 'net': None, 'expectancy': None, 'sd': None,
           't_stat': None, 'win_rate': None, 'avg_win': None,
           'avg_loss': None, 'profit_factor': None, 'worst': None,
           'best': None, 'gross_wins': None, 'worst_share': None,
           'skew': None}
    if not pnl:
        return out
    wins = [x for x in pnl if x > 0]
    losses = [x for x in pnl if x <= 0]
    out.update(net=sum(pnl), expectancy=_mean(pnl), sd=_sd(pnl),
               win_rate=len(wins) / len(pnl), avg_win=_mean(wins),
               avg_loss=_mean(losses), worst=min(pnl), best=max(pnl),
               gross_wins=sum(wins))
    if out['sd']:
        out['t_stat'] = out['expectancy'] / (out['sd'] / math.sqrt(len(pnl)))
        m, s = out['expectancy'], out['sd']
        if len(pnl) >= 3:
            out['skew'] = sum(((x - m) / s) ** 3 for x in pnl) / len(pnl)
    if losses and sum(losses) < 0:
        out['profit_factor'] = sum(wins) / -sum(losses)
    if wins and out['worst'] < 0:
        out['worst_share'] = -out['worst'] / sum(wins)
    return out


def random_entries(closes, trades, tf_sec, width, k, qty, commission,
                   sims=SIMS, seed=SEED):
    """The same trades - sides and holding times - entered at random
    candles, priced as the replay prices a trade: in at the executable
    side, out at the opposite one, less the commission.

    `closes`: the spread's candle closes the replay read, oldest first.
    Returns {'sims', 'real_net', 'mean', 'p95', 'p_value'} - `p_value`
    is the share of random runs that made at least what the Algo made
    (with the usual +1 so it is never 0) - or {'why'} when it cannot be
    run."""
    closed = [t for t in trades or () if t.get('pnl') is not None
              and t.get('opened_at') is not None
              and t.get('closed_at') is not None]
    if not closed:
        return {'why': 'no closed trades to compare'}
    if not k:
        return {'why': 'the spread\'s money multiplier k is not known'}
    # One series, or one per contract-month segment: a random hold never
    # spans a roll, as the Algo's trades never do.
    series = [list(s) for s in closes] if closes and isinstance(
        closes[0], (list, tuple)) else [list(closes or ())]
    series = [s for s in series if len(s) >= 3]
    if not tf_sec or not series:
        return {'why': 'too few candles'}
    longest = max(len(s) for s in series)
    holds = []
    for t in closed:
        h = int(round((t['closed_at'] - t['opened_at']) / float(tf_sec)))
        holds.append((1.0 if t['side'] == 'BUY' else -1.0,
                      max(1, min(h, longest - 1))))
    money = float(k) * float(qty or 1.0)
    cost = float(width or 0.0) * money + float(commission or 0.0)
    real = sum(float(t['pnl']) for t in closed)
    rng = random.Random(seed)
    starts = {}
    for _sign, h in holds:
        if h not in starts:
            room = [(s, len(s) - h) for s in series if len(s) > h]
            starts[h] = (room, sum(n for _s, n in room))
    nets = []
    for _ in range(int(sims)):
        net = 0.0
        for sign, h in holds:
            room, total = starts[h]
            pick = rng.randrange(0, total)
            for s, n in room:
                if pick < n:
                    break
                pick -= n
            net += sign * (s[pick + h] - s[pick]) * money - cost
        nets.append(net)
    nets.sort()
    beaten = sum(1 for x in nets if x >= real)
    return {'sims': len(nets), 'real_net': real, 'mean': _mean(nets),
            'p95': nets[int(0.95 * (len(nets) - 1))],
            'p_value': (beaten + 1) / (len(nets) + 1)}


def halves(trades, start, end):
    """Each half of the window's trades, by the time they were ENTERED:
    ({'from', 'to', **trade_stats}, {...})."""
    middle = start + (end - start) / 2.0
    first = [t for t in trades or () if t.get('opened_at') is not None
             and t['opened_at'] < middle]
    second = [t for t in trades or () if t.get('opened_at') is not None
              and t['opened_at'] >= middle]
    return (dict(trade_stats(first), **{'from': start, 'to': middle}),
            dict(trade_stats(second), **{'from': middle, 'to': end}))


#: Dickey-Fuller critical values (MacKinnon), regression with a constant:
#: on the spread itself, and Engle-Granger's for the residual of two legs.
DF_CRITICAL = ((0.01, -3.43), (0.05, -2.86), (0.10, -2.57))
EG_CRITICAL = ((0.01, -3.90), (0.05, -3.34), (0.10, -3.04))


def df_t(series):
    """The Dickey-Fuller t-statistic of a series (constant, no lags):
    the more negative, the stronger the pull back to its mean. None with
    fewer than 20 points or a flat series."""
    series = [float(x) for x in series]
    if len(series) < 20:
        return None
    y = [b - a for a, b in zip(series[:-1], series[1:])]
    x = series[:-1]
    n = len(y)
    mx, my = sum(x) / n, sum(y) / n
    sxx = sum((v - mx) ** 2 for v in x)
    if not sxx:
        return None
    slope = sum((u - mx) * (v - my) for u, v in zip(x, y)) / sxx
    alpha = my - slope * mx
    resid = sum((v - alpha - slope * u) ** 2 for u, v in zip(x, y))
    if n <= 2 or not resid:
        return None
    se = math.sqrt(resid / (n - 2) / sxx)
    return slope / se


def level(t, critical):
    """The strictest significance `t` clears - 0.01, 0.05 or 0.10 - or
    None when it clears none (not shown) or was not measured."""
    if t is None:
        return None
    for p, c in critical:
        if t < c:
            return p
    return None


def say_level(t, critical):
    if t is None:
        return '\u2014'
    p = level(t, critical)
    return (f't {t:.2f}: not shown (10% needs {critical[-1][1]})'
            if p is None else f't {t:.2f}: shown at {p:.0%}')


def cointegration_t(a, b):
    """Engle-Granger: the Dickey-Fuller t of B's residual on A."""
    if len(a) < 20:
        return None
    alpha, beta = pairstats.ols(a, b)
    if beta is None:
        return None
    return df_t([y - alpha - beta * x for x, y in zip(a, b)])


def reversion(closes, tf_min, band_length, trades=None):
    """How the spread the Algo traded behaves: {'half_life_hours',
    'band_memory_hours', 'avg_hold_hours', 'df_t', 'segments',
    'segments_reverting'}. With one series per contract-month segment,
    the half-life and the Dickey-Fuller t are the MEDIANS of the
    segments', and `segments_reverting` counts those shown at 5%."""
    many = bool(closes) and isinstance(closes[0], (list, tuple))
    series = [list(s) for s in closes] if many else [list(closes or ())]
    lives = [pairstats.half_life(s) for s in series]
    lives = [x for x in lives if x is not None]
    tees = [df_t(s) for s in series]
    tees = [x for x in tees if x is not None]
    held = [(t['closed_at'] - t['opened_at']) / 3600.0
            for t in trades or () if t.get('closed_at') is not None
            and t.get('opened_at') is not None]
    hl = _median(lives) if many else (lives[0] if lives else None)
    return {'half_life_hours': None if hl is None
            else hl * float(tf_min) / 60.0,
            'band_memory_hours': float(band_length) * float(tf_min) / 60.0,
            'avg_hold_hours': _mean(held),
            'df_t': _median(tees) if tees else None,
            'segments': len(series) if many else None,
            'segments_reverting': sum(
                1 for x in tees if (level(x, DF_CRITICAL) or 1) <= 0.05)
            if many else None}


def _median(xs):
    xs = sorted(xs)
    if not xs:
        return None
    mid = len(xs) // 2
    return xs[mid] if len(xs) % 2 else (xs[mid - 1] + xs[mid]) / 2.0


def long_view(bars_a, bars_b):
    """The pair over the longer daily history: the whole of it and each
    half - beta, cointegration p, half-life in days - and how far beta
    moved between the halves."""
    times, a, b = pairstats.align(bars_a, bars_b)
    out = {'days': len(times), 'from': times[0] if times else None,
           'to': times[-1] if times else None, 'whole': None,
           'first': None, 'second': None, 'beta_drift': None}
    if len(times) < 40:
        out['why'] = f'too few common daily bars ({len(times)}; 40 needed)'
        return out
    def part(lo, hi):
        sub_a = [{'time': t, 'close': x}
                 for t, x in zip(times[lo:hi], a[lo:hi])]
        sub_b = [{'time': t, 'close': x}
                 for t, x in zip(times[lo:hi], b[lo:hi])]
        stats = pairstats.regress(sub_a, sub_b, bars_per_day=1.0)
        return {'beta': stats['beta'],
                'coint_t': cointegration_t(a[lo:hi], b[lo:hi]),
                'half_life_days': stats['half_life_days'],
                'correlation': stats['correlation']}
    mid = len(times) // 2
    out['whole'] = part(0, len(times))
    out['first'] = part(0, mid)
    out['second'] = part(mid, len(times))
    b1, b2 = out['first']['beta'], out['second']['beta']
    if b1 and b2:
        out['beta_drift'] = abs(b2 - b1) / abs(b1)
    return out


def verdict(stats, null, first, second):
    """(label, why) - the first test the pair fails, or the pass."""
    n = stats['closed']
    if n < MIN_TRADES:
        return ('NOT ENOUGH TRADES',
                f'{n} closed trade{"" if n == 1 else "s"} - {MIN_TRADES} '
                f'are needed before anything can be said')
    if stats['net'] is None:
        return 'NOT PRICED', 'the trades could not be priced in money'
    if stats['net'] <= 0:
        return ('LOSES AFTER COSTS',
                f'net {stats["net"]:,.2f} over {n} trades, after the '
                f'bid-ask and commission')
    p = (null or {}).get('p_value')
    if p is None:
        return ('NOT JUDGED', 'the random-entry comparison could not run: '
                + str((null or {}).get('why')))
    if p > P_LIMIT:
        return ('NO EVIDENCE OF EDGE',
                f'random entries on the same sides, held as long, did as '
                f'well {p:.0%} of the time - the entry timing is not shown '
                f'to add anything')
    if (first['net'] is None or first['net'] <= 0 or
            second['net'] is None or second['net'] <= 0):
        return ('UNSTABLE',
                'profitable overall, but not in both halves of the window')
    return ('EDGE SHOWN (IN SAMPLE)',
            f'net {stats["net"]:,.2f} over {n} trades; random entries did '
            f'as well {p:.1%} of the time; both halves profitable. In '
            f'sample for settings chosen on this history - evidence, not '
            f'proof')


def warnings(stats, rev, long, worth=None):
    """What is worth knowing even when the verdict passes."""
    out = []
    share = stats.get('worst_share')
    if share is not None and share > WORST_SHARE_WARN:
        out.append(f'the worst trade gave back {share:.0%} of all the '
                   f'winning trades together')
    if stats.get('skew') is not None and stats['skew'] < -1.0:
        out.append(f'P&L skew {stats["skew"]:.1f}: many small wins, a few '
                   f'large losses')
    hl, band = rev.get('half_life_hours'), rev.get('band_memory_hours')
    if hl is None:
        out.append('the spread did not revert on these candles (no '
                   'half-life): it trended over the window')
    elif band and hl > 3.0 * band:
        out.append(f'the spread\'s half-life ({hl:.1f} h) is over three '
                   f'times the band\'s memory ({band:.1f} h): the band is '
                   f'measuring noise around a slower move')
    hold = rev.get('avg_hold_hours')
    if hl is not None and hold is not None and hold > 0 and hl > 3.0 * hold:
        out.append(f'trades are held {hold:.1f} h on average, the spread '
                   f'takes {hl:.1f} h to close half its gap')
    if rev.get('df_t') is not None and \
            level(rev['df_t'], DF_CRITICAL) is None:
        out.append(f'the spread is not shown to revert to a mean on these '
                   f'candles (Dickey-Fuller {say_level(rev["df_t"], DF_CRITICAL)})')
    if long and long.get('beta_drift') is not None and \
            long['beta_drift'] > BETA_DRIFT_WARN:
        out.append(f'beta moved {long["beta_drift"]:.0%} between the two '
                   f'halves of the daily history')
    whole = (long or {}).get('whole') or {}
    if whole.get('coint_t') is not None and \
            level(whole['coint_t'], EG_CRITICAL) is None:
        out.append(f'on daily bars the legs are not shown to be '
                   f'cointegrated (Engle-Granger '
                   f'{say_level(whole["coint_t"], EG_CRITICAL)})')
    if worth and worth.get('clears') is False:
        out.append(worth.get('say'))
    return out


def report(answer, tf_min, band_length, commission, daily_a=None,
           daily_b=None, sims=SIMS):
    """Everything above for one pair, from `Coordinator.algo_backtest`'s
    answer (`trades`, `candles`, `width`, `k`, `qty`, `window`)."""
    trades = answer.get('trades') or []
    candles = answer.get('candles') or []
    tf_sec = float(tf_min) * 60.0
    window = answer.get('window') or {}
    start = window.get('from') or (candles[0][0] if candles else 0.0)
    end = window.get('to') or (candles[-1][0] + tf_sec if candles else 0.0)
    if answer.get('segments') is not None:
        # The long backtest: one series per pair of contract months.
        inside = [s['closes'] for s in answer['segments'] if s['closes']]
        count = sum(len(s) for s in inside)
    else:
        inside = [c for b, c in candles if b >= start]
        count = len(inside)
    if commission is None:
        commission = answer.get('commission')
    stats = trade_stats(trades)
    null = random_entries(inside, trades, tf_sec, answer.get('width'),
                          answer.get('k'), answer.get('qty'), commission,
                          sims=sims)
    first, second = halves(trades, start, end)
    rev = reversion(inside, tf_min, band_length, trades)
    long = long_view(daily_a, daily_b) if daily_a and daily_b else None
    label, why = verdict(stats, null, first, second)
    return {'verdict': label, 'why': why, 'stats': stats, 'random': null,
            'halves': [first, second], 'reversion': rev, 'long': long,
            'warnings': warnings(stats, rev, long),
            'window': {'from': start, 'to': end, 'candles': count,
                       'timeframe_min': tf_min}}


def capital_log(trades, capital, zone=None):
    """The trades as an account of `capital` would have booked them, in
    the order they CLOSED: each trade's P&L, its return on the capital,
    the equity after it, and the drawdown from the highest equity before
    it. Equity is CLOSED-TRADE equity - an open trade's mark is not in it
    (said in the report). Unpriced trades are left out, never 0.

    Returns {'rows', 'summary', 'months'}."""
    capital = float(capital)
    done = sorted((t for t in trades or () if t.get('pnl') is not None
                   and t.get('closed_at') is not None),
                  key=lambda t: t['closed_at'])
    equity, peak, peak_at = capital, capital, None
    worst, worst_pct, worst_at, worst_from = 0.0, 0.0, None, None
    longest, under_since = 0.0, None
    rows, months = [], {}
    for n, t in enumerate(done, 1):
        equity += float(t['pnl'])
        if equity >= peak:
            if under_since is not None:
                longest = max(longest, t['closed_at'] - under_since)
            peak, peak_at, under_since = equity, t['closed_at'], None
        elif under_since is None:
            under_since = peak_at if peak_at is not None else \
                t.get('opened_at')
        dd = equity - peak
        dd_pct = dd / peak if peak else None
        if dd < worst:
            worst, worst_pct, worst_at, worst_from = dd, dd_pct, \
                t['closed_at'], peak_at
        when = datetime.datetime.fromtimestamp(t['closed_at'], zone)
        key = when.strftime('%Y-%m')
        months[key] = months.get(key, 0.0) + float(t['pnl'])
        rows.append(dict(t, n=n, return_pct=float(t['pnl']) / capital,
                         equity=equity, drawdown=dd, drawdown_pct=dd_pct))
    if under_since is not None and done:
        longest = max(longest, done[-1]['closed_at'] - under_since)
    net = equity - capital
    opens = [t['opened_at'] for t in done if t.get('opened_at') is not None]
    first = min(opens) if opens else None
    last = done[-1]['closed_at'] if done else None
    years = (last - first) / (365.25 * 86400.0) if done and first else None
    month_values = list(months.values())
    summary = {
        'capital': capital, 'trades': len(done),
        'net': net if done else None,
        'return_pct': net / capital if done else None,
        'annualised_pct': ((equity / capital) ** (1.0 / years) - 1.0)
        if years and years > 0.25 and equity > 0 else None,
        'max_drawdown': worst if done else None,
        'max_drawdown_pct': worst_pct if done else None,
        'max_drawdown_from': worst_from, 'max_drawdown_at': worst_at,
        'longest_drawdown_days': longest / 86400.0 if done else None,
        'end_equity': equity if done else None,
        'months': len(months),
        'months_up': sum(1 for v in month_values if v > 0),
        'best_month': max(month_values) if month_values else None,
        'worst_month': min(month_values) if month_values else None,
        'from': first, 'to': last}
    return {'rows': rows, 'summary': summary,
            'months': sorted(months.items())}
