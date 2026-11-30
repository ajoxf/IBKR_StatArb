"""The arithmetic behind the Pair check and the pair finder.

Everything here is a STATISTICAL SCREEN ON PAST PRICES - it says how two
contracts have moved together, not how they will. It is pure (bars in,
numbers out), so it is tested without IBKR.

- `align`: two legs' bars on their common timestamps (never forward-
  filled: a bar one leg did not trade is not a price).
- `regress`: B = alpha + beta x A on the aligned MIDS, correlation (levels
  and changes), the spread's half-life (AR(1) on its changes) and the
  Engle-Granger cointegration p-value.
- `ratios`: beta turned into WHOLE-CONTRACT ratios. Futures trade in whole
  contracts, so beta becomes what a ratio of contracts actually gives:

      effective beta = (A contracts x A's point value)
                       / (B contracts x B's point value)

  ...the same `L_B = L_A x C_A / (beta x C_B)` the desk sizes with, read
  the other way. A ratio is written B : A - "3 : 4" is 3 contracts of B
  against 4 of A. Each carries the hedge error it leaves, in money per
  one-sigma daily move of leg A.
- `worth`: one sigma of the spread in money per unit, against the round
  trip (both legs' bid-ask plus the fees, both ways).
"""

import math
from fractions import Fraction


def align(bars_a, bars_b):
    """(times, closes A, closes B) on the timestamps BOTH legs have."""
    a = {int(b['time']): float(b['close']) for b in bars_a or ()
         if b.get('close') is not None}
    b = {int(x['time']): float(x['close']) for x in bars_b or ()
         if x.get('close') is not None}
    times = sorted(set(a) & set(b))
    return times, [a[t] for t in times], [b[t] for t in times]


def _mean(xs):
    return sum(xs) / len(xs)


def _std(xs):
    if len(xs) < 2:
        return None
    m = _mean(xs)
    return math.sqrt(sum((x - m) ** 2 for x in xs) / len(xs))


def _corr(xs, ys):
    if len(xs) < 3:
        return None
    mx, my = _mean(xs), _mean(ys)
    sx = math.sqrt(sum((x - mx) ** 2 for x in xs))
    sy = math.sqrt(sum((y - my) ** 2 for y in ys))
    if not sx or not sy:
        return None
    return sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / (sx * sy)


def ols(xs, ys):
    """(alpha, beta) of y = alpha + beta x, or (None, None)."""
    if len(xs) < 3:
        return None, None
    mx, my = _mean(xs), _mean(ys)
    sxx = sum((x - mx) ** 2 for x in xs)
    if not sxx:
        return None, None
    beta = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / sxx
    return my - beta * mx, beta


def half_life(spread):
    """Bars for the spread to close half its gap to its mean, from an
    AR(1) fit of its changes on its level. None when it does not revert
    (or there is too little to say)."""
    if len(spread) < 10:
        return None
    lagged = spread[:-1]
    changes = [b - a for a, b in zip(spread[:-1], spread[1:])]
    _alpha, slope = ols(lagged, changes)
    if slope is None or slope >= 0:
        return None
    return -math.log(2) / math.log(1 + slope) if slope > -1 else 0.0


def coint_pvalue(a, b):
    """Engle-Granger p-value that B and A are cointegrated (statsmodels'
    `coint`, MacKinnon's p-values). None when it cannot be computed."""
    if len(a) < 20:
        return None
    try:
        from statsmodels.tsa.stattools import coint
        _t, p, _crit = coint(b, a)
        return float(p)
    except Exception:
        return None


def regress(bars_a, bars_b, bars_per_day=None):
    """The pair's statistics over the aligned history."""
    times, a, b = align(bars_a, bars_b)
    out = {'bars': len(times), 'beta': None, 'alpha': None,
           'correlation': None, 'correlation_changes': None,
           'half_life_bars': None, 'half_life_days': None,
           'coint_p': None, 'spread_sigma': None, 'a_sigma_day': None,
           'from': times[0] if times else None,
           'to': times[-1] if times else None}
    if len(times) < 3:
        out['note'] = ('too few common bars to say anything '
                       f'({len(times)})')
        return out
    alpha, beta = ols(a, b)
    out['alpha'], out['beta'] = alpha, beta
    out['correlation'] = _corr(a, b)
    da = [y - x for x, y in zip(a[:-1], a[1:])]
    db = [y - x for x, y in zip(b[:-1], b[1:])]
    out['correlation_changes'] = _corr(da, db)
    if beta is not None:
        spread = [y - beta * x for x, y in zip(a, b)]
        out['spread_sigma'] = _std(spread)
        hl = half_life(spread)
        out['half_life_bars'] = hl
        if hl is not None and bars_per_day:
            out['half_life_days'] = hl / bars_per_day
    out['coint_p'] = coint_pvalue(a, b)
    step = _std(da)
    if step is not None and bars_per_day:
        out['a_sigma_day'] = step * math.sqrt(bars_per_day)
    out['note'] = None
    return out


def effective_beta(lots_a, lots_b, point_a, point_b):
    if not lots_a or not lots_b or not point_a or not point_b:
        return None
    return (lots_a * point_a) / (lots_b * point_b)


def ratios(beta, point_a, point_b, cap=5, count=3, a_sigma_day=None):
    """The nearest whole-contract ratios to `beta`, each B : A with the
    effective beta it gives and the hedge error it leaves. The plain 1 : 1
    is always offered. Sorted by how close they come."""
    if not beta or beta <= 0 or not point_a or not point_b:
        return []
    cap = max(1, int(cap))
    seen = {}
    for lots_b in range(1, cap + 1):
        for lots_a in range(1, cap + 1):
            key = Fraction(lots_a, lots_b)
            if key in seen:
                continue
            eff = effective_beta(lots_a, lots_b, point_a, point_b)
            seen[key] = {'lots_a': lots_a, 'lots_b': lots_b,
                         'label': f'{lots_b} : {lots_a}',
                         'effective_beta': eff,
                         'error': abs(eff - beta) / beta}
    rows = sorted(seen.values(), key=lambda r: (r['error'],
                                                r['lots_a'] + r['lots_b']))
    chosen = rows[:count]
    one = seen[Fraction(1, 1)]
    if one not in chosen:
        chosen = chosen[:max(count - 1, 1)] + [one]
    for row in chosen:
        # Money per spread unit, and the leg-A exposure the rounding
        # leaves: k x |beta - effective| x sigma(A per day).
        k = row['lots_b'] * point_b
        row['k'] = k
        row['hedge_error_money'] = (
            None if a_sigma_day is None else
            k * abs(beta - row['effective_beta']) * a_sigma_day)
    return sorted(chosen, key=lambda r: r['error'])


def round_trip(width_a, width_b, lots_a, lots_b, point_a, point_b,
               fee_a=None, fee_b=None):
    """Both legs' bid-ask (crossed once in, once out = one width each
    way... i.e. one full width per leg per round trip) plus the fees
    per contract, both ways. None when a part is unknown - never 0."""
    if None in (width_a, width_b, point_a, point_b):
        return None
    crossing = (width_a * lots_a * point_a) + (width_b * lots_b * point_b)
    if fee_a is None or fee_b is None:
        return None
    fees = 2.0 * (fee_a * lots_a + fee_b * lots_b)
    return crossing + fees


def worth(spread_sigma, k, trip):
    """{'sigma_money', 'round_trip', 'multiple', 'clears', 'say'}."""
    sigma_money = None if spread_sigma is None or not k else \
        spread_sigma * k
    if sigma_money is None or trip is None:
        return {'sigma_money': sigma_money, 'round_trip': trip,
                'multiple': None, 'clears': None,
                'say': 'cannot be judged yet - '
                       + ('no spread sigma' if sigma_money is None
                          else 'the round trip is not priced (fees not '
                               'entered?)')}
    multiple = sigma_money / trip if trip else None
    clears = trip <= sigma_money
    return {'sigma_money': sigma_money, 'round_trip': trip,
            'multiple': multiple, 'clears': clears,
            'say': (f'one sigma ({sigma_money:,.2f}) is {multiple:.1f}x the '
                    f'round trip ({trip:,.2f})' if clears else
                    f'one sigma of the spread ({sigma_money:,.2f}) does NOT '
                    f'clear the round trip ({trip:,.2f}) — not worth '
                    f'trading on these numbers')}
