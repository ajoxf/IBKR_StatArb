"""THE BOOK'S RISK, the way a risk desk measures it - and what it allows.

A single spread can look harmless and still be the fifth bet on the same
thing. So risk is measured per POSITION, then per PAIR, per SECTOR and
for the whole BOOK, with the correlations between them, against limits
set as a share of the CAPITAL (`CAPITAL_MANAGED`):

- **Volatility.** Each pair's DAILY spread move, from both legs' daily
  bars (`B - beta x A`): the larger of the recent figure (EWMA, lambda
  0.94 - RiskMetrics) and the plain figure over the whole window, so a
  quiet week never shrinks the risk below what the spread has shown.
- **Volatility sizing.** One Algo trade is sized so a one-sigma day of it
  is `RISK_PER_TRADE_PCT` of the capital: `qty = budget / (k x sigma)`,
  in whole spreads, rounded DOWN. Halved in a drawdown (`DD_HALF_PCT`).
- **The book.** Each position's one-sigma day in money, signed by its
  side, combined through the pairs' correlations: sqrt(x' C x). Beside it
  the undiversified sum, the 1-day VaR (95%, 99%) and a HISTORICAL test:
  today's positions through each of the last days' actual moves.
- **Limits** - each a share of the capital, 0 = off: a pair's risk, a
  sector's, the book's, the margin tied up, and the drawdown from the
  equity's peak. A new ENTRY that would take a measure over its limit is
  withheld, in words; one that REDUCES the risk is never withheld; and
  no limit ever withholds an exit.

Unmeasured is not zero: a pair with no daily history has no sigma, and
the book's risk is then unmeasured too - an entry is withheld saying
which pair, rather than counted as if that pair were riskless. A
correlation that cannot be measured is taken as 1 (no diversification)
and said.

- **Correlation break.** A spread is a hedge only while its two legs
  move together. `leg_moves` / `leg_correlation` compare the legs' daily
  moves over the RECENT days with the whole window; `corr_break` says,
  in words, when the recent figure is under a floor or has fallen too
  far from the pair's own normal - and the Algo pauses ENTRIES on that
  pair until it recovers (exits carry on).

Pure arithmetic: numbers in, numbers out. Nothing here can reach an
order.
"""

import math

#: RiskMetrics' daily decay.
EWMA_LAMBDA = 0.94
#: Common days needed before a correlation is believed.
MIN_CORR_DAYS = 20
#: Daily changes needed before a sigma is believed.
MIN_DAYS = 10
#: One-sided normal quantiles.
Z95, Z99 = 1.6449, 2.3263
#: "Near" a limit: this share of it used.
NEAR = 0.8

DAY = 86400


# -- one pair's daily spread ---------------------------------------------------

def daily_spread(bars_a, bars_b, beta):
    """[(day number, spread)] on the days both legs have a daily close."""
    def by_day(bars):
        return {int(float(b['time']) // DAY): float(b['close'])
                for b in bars or () if b.get('close') is not None
                and b.get('time') is not None}
    a, b = by_day(bars_a), by_day(bars_b)
    beta = float(beta or 1.0)
    return [(d, b[d] - beta * a[d]) for d in sorted(set(a) & set(b))]


def changes(series):
    """{day: change from the previous common day}."""
    return {d1: s1 - s0 for (d0, s0), (d1, s1) in zip(series[:-1],
                                                       series[1:])}


def _sd(xs):
    if len(xs) < 2:
        return None
    m = sum(xs) / len(xs)
    return math.sqrt(sum((x - m) ** 2 for x in xs) / (len(xs) - 1))


def ewma_sigma(xs, lam=EWMA_LAMBDA):
    """RiskMetrics: var = lam x var + (1 - lam) x change^2, seeded with
    the first ten changes' variance."""
    if len(xs) < MIN_DAYS:
        return None
    seed = xs[:10]
    var = sum(x * x for x in seed) / len(seed)
    for x in xs[10:]:
        var = lam * var + (1.0 - lam) * x * x
    return math.sqrt(var)


def pair_vol(bars_a, bars_b, beta):
    """{'sigma', 'sigma_ewma', 'sigma_window', 'days', 'changes', 'note'}
    - sigma in SPREAD points per day, the larger of the two figures."""
    series = daily_spread(bars_a, bars_b, beta)
    moves = changes(series)
    xs = [moves[d] for d in sorted(moves)]
    out = {'sigma': None, 'sigma_ewma': None, 'sigma_window': None,
           'days': len(xs), 'changes': moves, 'note': None}
    if len(xs) < MIN_DAYS:
        out['note'] = (f'{len(xs)} days of both legs\' daily closes - '
                       f'{MIN_DAYS} are needed to measure the spread\'s '
                       f'daily move')
        return out
    out['sigma_ewma'] = ewma_sigma(xs)
    out['sigma_window'] = _sd(xs)
    candidates = [x for x in (out['sigma_ewma'], out['sigma_window'])
                  if x is not None]
    out['sigma'] = max(candidates) if candidates else None
    if not out['sigma']:
        out['sigma'] = None
        out['note'] = 'the spread did not move on these days'
    return out


def leg_moves(bars_a, bars_b):
    """[(day, change of A, change of B)] on consecutive common days."""
    def by_day(bars):
        return {int(float(b['time']) // DAY): float(b['close'])
                for b in bars or () if b.get('close') is not None
                and b.get('time') is not None}
    a, b = by_day(bars_a), by_day(bars_b)
    days = sorted(set(a) & set(b))
    return [(d, a[d] - a[p], b[d] - b[p]) for p, d in zip(days, days[1:])]


def _pearson(pairs):
    n = len(pairs)
    if n < 3:
        return None
    mx = sum(x for x, _ in pairs) / n
    my = sum(y for _, y in pairs) / n
    sxy = sum((x - mx) * (y - my) for x, y in pairs)
    sxx = sum((x - mx) ** 2 for x, _ in pairs)
    syy = sum((y - my) ** 2 for _, y in pairs)
    if sxx <= 0 or syy <= 0:
        return None
    return sxy / math.sqrt(sxx * syy)


#: Fewest daily moves the recent correlation is read over.
MIN_RECENT_DAYS = 5


def leg_correlation(moves, recent_days):
    """How the two legs' daily moves correlate over the whole window
    ('long') and the last `recent_days` ('recent'). None, with a note,
    where there are too few days to say."""
    moves = list(moves or ())
    recent_days = max(MIN_RECENT_DAYS, int(recent_days or 0))
    out = {'long': None, 'recent': None, 'days': len(moves),
           'recent_days': recent_days, 'note': None}
    if len(moves) < max(MIN_CORR_DAYS, recent_days + 5):
        out['note'] = (f'{len(moves)} days of both legs\' daily closes - '
                       f'{max(MIN_CORR_DAYS, recent_days + 5)} are needed')
        return out
    out['long'] = _pearson([(x, y) for _d, x, y in moves])
    out['recent'] = _pearson([(x, y) for _d, x, y in moves[-recent_days:]])
    if out['long'] is None or out['recent'] is None:
        out['note'] = 'a leg did not move on these days'
    return out


def corr_break(reading, floor, max_drop):
    """Why the legs' relationship counts as BROKEN - in words - or None.

    Broken when the recent correlation is under `floor`, or has fallen
    more than `max_drop` below the pair's own whole-window figure.
    Unmeasured is not 'holding': it is said, and it pauses."""
    reading = reading or {}
    recent, long_run = reading.get('recent'), reading.get('long')
    if recent is None or long_run is None:
        return ('correlation of the legs not measured - '
                + (reading.get('note') or 'daily bars not read yet'))
    n = reading.get('recent_days')
    if floor is not None and recent < float(floor):
        return (f'the legs\' correlation broke: {recent:.2f} over the last '
                f'{n} days, under the {float(floor):g} floor (normally '
                f'{long_run:.2f})')
    if max_drop and long_run - recent > float(max_drop):
        return (f'the legs\' correlation broke: {recent:.2f} over the last '
                f'{n} days against {long_run:.2f} normally - down '
                f'{long_run - recent:.2f}, more than {float(max_drop):g}')
    return None


def correlation(moves_x, moves_y):
    """Pearson on the days both have, or None under MIN_CORR_DAYS."""
    days = sorted(set(moves_x) & set(moves_y))
    if len(days) < MIN_CORR_DAYS:
        return None
    xs = [moves_x[d] for d in days]
    ys = [moves_y[d] for d in days]
    sx, sy = _sd(xs), _sd(ys)
    if not sx or not sy:
        return None
    mx, my = sum(xs) / len(xs), sum(ys) / len(ys)
    cov = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / (len(xs) - 1)
    return max(-1.0, min(1.0, cov / (sx * sy)))


# -- sizing ----------------------------------------------------------------------

def vol_qty(capital, risk_pct, sigma, k, multiplier=1.0):
    """(qty, note): the whole spreads whose one-sigma day is at most
    `risk_pct` of `capital` (x `multiplier`). qty None, with the reason,
    when it cannot be sized or the budget is below one spread."""
    if not capital or capital <= 0:
        return None, 'the capital is not set (Risk page)'
    if not risk_pct or risk_pct <= 0:
        return None, 'the risk per trade is not set (Risk page)'
    if sigma is None:
        return None, 'the spread\'s daily move is not measured yet'
    if not k:
        return None, 'the spread\'s money multiplier k is not known'
    if multiplier <= 0:
        return None, 'entries are stopped by the drawdown limit'
    budget = float(capital) * float(risk_pct) / 100.0 * float(multiplier)
    one = float(sigma) * float(k)
    qty = math.floor(budget / one + 1e-9)
    if qty < 1:
        return None, (f'one spread\'s daily move ({one:,.0f}) is more than '
                      f'the budget for one trade ({budget:,.0f})')
    return float(qty), None


# -- the book ---------------------------------------------------------------------

def combine(exposures, corr):
    """sqrt(x' C x) over {name: signed money sigma}, `corr(a, b)` giving
    the correlation (None = unmeasured, taken as 1)."""
    names = list(exposures)
    total = 0.0
    for i in names:
        for j in names:
            rho = 1.0 if i == j else corr(i, j)
            if rho is None:
                rho = 1.0
            total += exposures[i] * exposures[j] * rho
    return math.sqrt(max(total, 0.0))


def book(pairs, capital, limits, drawdown=None, margin_used=None):
    """The whole book's risk.

    `pairs`: {key: {'name', 'sector', 'sigma' (spread pts/day), 'k',
    'net_qty' (signed: + long the spread), 'changes', 'margin_per_qty'}}.
    `limits`: {'pair_pct', 'sector_pct', 'book_pct', 'margin_pct'}.

    Returns the readings, each with its limit and status, and the
    correlation function the entry check uses."""
    capital = float(capital or 0.0)
    unmeasured = []
    x = {}
    for key, p in pairs.items():
        if not p.get('net_qty'):
            continue
        if p.get('sigma') is None or not p.get('k'):
            unmeasured.append(p.get('name') or key)
            continue
        x[key] = float(p['net_qty']) * float(p['k']) * float(p['sigma'])
    cache = {}
    guessed = set()

    def corr(a, b):
        pair = tuple(sorted((a, b)))
        if pair not in cache:
            cache[pair] = correlation(pairs[a].get('changes') or {},
                                      pairs[b].get('changes') or {})
            if cache[pair] is None:
                guessed.add(pair)
        return cache[pair]

    book_sigma = None if unmeasured else combine(x, corr)
    sectors = {}
    for key, value in x.items():
        sectors.setdefault(pairs[key].get('sector') or 'Other',
                           {})[key] = value
    sector_rows = []
    for name, members in sorted(sectors.items()):
        sigma = combine(members, corr)
        sector_rows.append(_reading(
            name, sigma, capital, limits.get('sector_pct'),
            pairs=[pairs[k].get('name') or k for k in members]))
    pair_rows = []
    for key, p in pairs.items():
        sigma_one = None if p.get('sigma') is None or not p.get('k') \
            else float(p['k']) * float(p['sigma'])
        held = abs(x[key]) if key in x else (
            None if p.get('net_qty') else 0.0)
        row = _reading(p.get('name') or key, held, capital,
                       limits.get('pair_pct'))
        row.update(key=key, sector=p.get('sector') or 'Other',
                   net_qty=p.get('net_qty') or 0.0, sigma=p.get('sigma'),
                   k=p.get('k'), sigma_per_qty=sigma_one,
                   days=p.get('days'), note=p.get('note'),
                   sigma_ewma=p.get('sigma_ewma'),
                   sigma_window=p.get('sigma_window'),
                   legs=p.get('legs'))
        pair_rows.append(row)
    undiversified = None if unmeasured else sum(abs(v) for v in x.values())
    out = {
        'capital': capital or None,
        'book': _reading('Book (1-day, one sigma)', book_sigma, capital,
                         limits.get('book_pct')),
        'undiversified': undiversified,
        'diversification': (undiversified / book_sigma
                            if book_sigma and undiversified else None),
        'var95': None if book_sigma is None else Z95 * book_sigma,
        'var99': None if book_sigma is None else Z99 * book_sigma,
        'sectors': sector_rows, 'pairs': pair_rows,
        'unmeasured': unmeasured,
        'margin': _reading('Margin tied up', margin_used, capital,
                           limits.get('margin_pct')),
        'drawdown': drawdown,
        'correlations': [],
        'stress': historical(x, pairs),
    }
    keys = [k for k in pairs]
    for i, a in enumerate(keys):
        for b in keys[i + 1:]:
            out['correlations'].append({
                'a': pairs[a].get('name') or a, 'b': pairs[b].get('name') or b,
                'rho': corr(a, b)})
    out['guessed'] = [f'{pairs[a].get("name") or a} / '
                      f'{pairs[b].get("name") or b}' for a, b in
                      sorted(guessed)]
    out['_corr'] = corr
    out['_x'] = x
    return out


def _reading(name, value, capital, limit_pct, **extra):
    """A measure in money, as a share of the capital, against a limit."""
    pct = (value / capital * 100.0) if value is not None and capital \
        else None
    limit = float(limit_pct or 0.0) or None
    used = (pct / limit) if pct is not None and limit else None
    if value is None and limit and capital:
        state = 'UNMEASURED'
    elif used is None:
        state = 'OFF' if not limit else '—'
    elif used > 1.0:
        state = 'BREACH'
    elif used >= NEAR:
        state = 'NEAR'
    else:
        state = 'OK'
    return dict({'name': name, 'money': value, 'pct': pct,
                 'limit_pct': limit, 'used': used, 'state': state}, **extra)


def historical(x, pairs):
    """Today's positions through each past day's ACTUAL moves: the
    worst day, the 5th worst share (historical VaR 95) and how many days
    it was tried on. Only days EVERY held pair has."""
    if not x:
        return {'days': 0, 'worst': None, 'var95': None, 'worst_day': None}
    sets = [set((pairs[k].get('changes') or {}).keys()) for k in x]
    days = sorted(set.intersection(*sets)) if sets else []
    pnl = []
    for d in days:
        total = 0.0
        for key, money_sigma in x.items():
            p = pairs[key]
            sign = 1.0 if p['net_qty'] > 0 else -1.0
            total += (sign * abs(float(p['net_qty'])) * float(p['k'])
                      * p['changes'][d])
        pnl.append((total, d))
    if not pnl:
        return {'days': 0, 'worst': None, 'var95': None, 'worst_day': None}
    ordered = sorted(pnl)
    cut = int(math.floor(0.05 * len(ordered)))
    return {'days': len(pnl), 'worst': ordered[0][0],
            'worst_day': ordered[0][1] * DAY,
            'var95': (-ordered[cut][0] if len(ordered) >= 20 else None)}


# -- the drawdown ----------------------------------------------------------------

def drawdown(capital, closes, open_pnl, half_pct, stop_pct):
    """The equity and its drawdown from its peak.

    `closes`: [(closed_at, realized P&L)] - None P&L makes it unmeasured.
    Peak: the highest of the capital, the closed-trade equity after each
    close, and the equity now. Returns {'equity', 'peak', 'pct',
    'multiplier', 'state', 'note'}."""
    capital = float(capital or 0.0)
    out = {'equity': None, 'peak': None, 'pct': None, 'multiplier': 1.0,
           'state': 'OFF', 'note': None, 'realized': None,
           'open_pnl': open_pnl, 'half_pct': float(half_pct or 0) or None,
           'stop_pct': float(stop_pct or 0) or None}
    if not capital:
        out['note'] = 'the capital is not set'
        return out
    running, peak, realized = capital, capital, 0.0
    for at, pnl in sorted(closes or (), key=lambda c: c[0]):
        if pnl is None:
            out['note'] = 'a recorded close has no P&L - the equity is ' \
                          'not measured'
            out['state'] = 'UNMEASURED'
            return out
        running += float(pnl)
        realized += float(pnl)
        peak = max(peak, running)
    if open_pnl is None:
        out['note'] = 'an open position cannot be marked - the equity is ' \
                      'not measured'
        out['state'] = 'UNMEASURED'
        out['realized'] = realized
        return out
    equity = running + float(open_pnl)
    peak = max(peak, equity)
    pct = (equity - peak) / peak * 100.0 if peak else None
    out.update(equity=equity, peak=peak, pct=pct, realized=realized)
    fall = -(pct or 0.0)
    if out['stop_pct'] and fall >= out['stop_pct']:
        out.update(multiplier=0.0, state='ENTRIES STOPPED')
    elif out['half_pct'] and fall >= out['half_pct']:
        out.update(multiplier=0.5, state='HALF SIZE')
    else:
        out['state'] = 'NORMAL'
    return out


# -- what a new entry may do ------------------------------------------------------

def entry_check(state, pairs, key, side, qty, margin_per_qty, capital,
                limits):
    """Why ONE new entry (pair `key`, SELL or BUY, `qty` spreads) is
    withheld by the book's limits - in words - or None.

    An entry that reduces a measure is never withheld by it. No limit
    applies without the capital; `limits` 0 / None are off."""
    if not capital:
        return None
    dd = state.get('drawdown') or {}
    if dd.get('state') == 'ENTRIES STOPPED':
        return (f'drawdown {dd["pct"]:.1f}% from the peak - the '
                f'{dd["stop_pct"]:g}% limit stops new entries (exits '
                f'carry on)')
    if dd.get('state') == 'UNMEASURED' and dd.get('stop_pct'):
        return 'drawdown limit: ' + (dd.get('note') or 'not measured')
    p = pairs.get(key) or {}
    risky = any(limits.get(n) for n in ('pair_pct', 'sector_pct',
                                         'book_pct'))
    if risky:
        if p.get('sigma') is None or not p.get('k'):
            return ('risk limits: this pair\'s daily move is not measured '
                    'yet' + (f' ({p["note"]})' if p.get('note') else ''))
        if state.get('unmeasured'):
            return ('risk limits: the book\'s risk is not measured - no '
                    'daily move yet for ' + ', '.join(state['unmeasured']))
    sign = 1.0 if side == 'BUY' else -1.0
    corr = state['_corr']
    before = dict(state['_x'])
    after = dict(before)
    if p.get('sigma') is not None and p.get('k'):
        after[key] = after.get(key, 0.0) + sign * float(qty) * \
            float(p['k']) * float(p['sigma'])

    def check(name, limit_pct, was, now):
        if not limit_pct or now <= was + 1e-9:
            return None
        cap = float(limit_pct) / 100.0 * float(capital)
        if now > cap:
            return (f'{name} risk would be {now:,.0f} a day '
                    f'({now / capital * 100:.2f}% of capital), over its '
                    f'{float(limit_pct):g}% limit')
        return None
    if risky:
        why = check('this pair\'s', limits.get('pair_pct'),
                    abs(before.get(key, 0.0)), abs(after.get(key, 0.0)))
        if why:
            return why
        sector = p.get('sector') or 'Other'
        members = [k for k in after
                   if (pairs[k].get('sector') or 'Other') == sector]
        why = check(f'the {sector} sector\'s', limits.get('sector_pct'),
                    combine({k: before[k] for k in members if k in before},
                            corr),
                    combine({k: after[k] for k in members}, corr))
        if why:
            return why
        why = check('the book\'s', limits.get('book_pct'),
                    combine(before, corr), combine(after, corr))
        if why:
            return why
    margin_pct = limits.get('margin_pct')
    if margin_pct:
        used = (state.get('margin') or {}).get('money')
        if used is None:
            return ('margin limit: the margin tied up is not measured - '
                    'enter Orient\'s margin for every pair with a position')
        if margin_per_qty is None:
            return ('margin limit: this pair\'s margin is not entered - '
                    'margin is never read as zero')
        now = used + float(margin_per_qty) * float(qty)
        cap = float(margin_pct) / 100.0 * float(capital)
        if now > cap:
            return (f'margin would be {now:,.0f} ({now / capital * 100:.1f}'
                    f'% of capital), over its {float(margin_pct):g}% limit')
    return None


def public(state):
    """The state without its private working parts, for the snapshot."""
    return {k: v for k, v in state.items() if not k.startswith('_')}
