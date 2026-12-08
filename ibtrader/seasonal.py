"""WHAT A SPREAD USUALLY IS: its long history and its season.

The Algo's band says where the spread sits against the last few days. A
position held overnight also wants the longer view: is today's level
ordinary for this pair over years, and for THIS TIME OF YEAR (a crack
is dear before the driving season, cheap in the autumn)?

From years of daily closes of both legs' products (IBKR's continuous
future), with the pair's own beta:

- the WHOLE history: today's percentile, median, 10-90% range;
- the SEASONAL FAIR VALUE now: the spread's median over the last 12
  months plus what this time of year usually adds to it (the spread's
  gap from its own trailing 12-month median, within +-15 days of today's
  date, in each past year: median across years). Its band is the 10-90%
  of those gaps. Measuring each year against ITS OWN trailing level is
  what lets 2019's and 2023's very different crack levels say the same
  thing about the season;
- the MONTHLY profile: the same gap, month by month;
- the NEXT DAYS from this date in past years (5 and 20 trading days):
  the median move, how many years it rose - what an overnight hold has
  usually met;
- for a crack (leg A positive), the spread as a % of leg A's price,
  which travels better across oil-price regimes than dollars do.

Pure arithmetic on lists of numbers. Unmeasured is None, never 0.
"""

import bisect
import datetime

DAY = 86400
YEAR_DAYS = 365.25
#: Days either side of today's date that count as "this time of year".
WINDOW_DAYS = 15
#: The trailing level each day is measured against.
TRAIL_DAYS = 365
#: Trading days in the trailing window before a day's gap is measured.
MIN_TRAIL = 150
#: Past years needed before a season is said.
MIN_YEARS = 2
#: The forward looks, in trading days.
HORIZONS = (5, 20)


def _date(day):
    return datetime.date(1970, 1, 1) + datetime.timedelta(days=int(day))


def daily_spread(bars_a, bars_b, beta):
    """[(day number, spread, leg A close)] on the days BOTH legs closed:
    spread = B - beta x A, in the quoted units."""
    a = {}
    for bar in bars_a or ():
        if bar.get('close') is not None:
            a[int(bar['time']) // DAY] = float(bar['close'])
    rows = []
    for bar in bars_b or ():
        if bar.get('close') is None:
            continue
        day = int(bar['time']) // DAY
        if day in a:
            rows.append((day, float(bar['close']) - beta * a[day], a[day]))
    rows.sort()
    return rows


def _quantile(sorted_values, q):
    if not sorted_values:
        return None
    if len(sorted_values) == 1:
        return sorted_values[0]
    at = q * (len(sorted_values) - 1)
    low = int(at)
    high = min(low + 1, len(sorted_values) - 1)
    return (sorted_values[low]
            + (sorted_values[high] - sorted_values[low]) * (at - low))


def _median(values):
    return _quantile(sorted(values), 0.5)


def percentile(values, value):
    """Where `value` sits among `values`, 0-100 (ties count half)."""
    if not values or value is None:
        return None
    below = sum(1 for v in values if v < value)
    same = sum(1 for v in values if v == value)
    return 100.0 * (below + 0.5 * same) / len(values)


def gaps(rows, trail=TRAIL_DAYS, min_trail=MIN_TRAIL):
    """{day: spread minus its median over the `trail` calendar days
    before it} - each day against its own year's level. Days with too
    little behind them are left out."""
    out = {}
    window = []          # sorted spreads in the trailing window
    start = 0
    for i, (day, value, _a) in enumerate(rows):
        while start < i and rows[start][0] < day - trail:
            window.pop(bisect.bisect_left(window, rows[start][1]))
            start += 1
        if len(window) >= min_trail:
            out[day] = value - _quantile(window, 0.5)
        bisect.insort(window, value)
    return out


def _season_distance(day_a, day_b):
    one = _date(day_a).timetuple().tm_yday
    two = _date(day_b).timetuple().tm_yday
    gap = abs(one - two)
    return min(gap, 365 - gap)


def context(rows, now=None, now_a=None, today=None, window=WINDOW_DAYS,
            horizons=HORIZONS):
    """Everything the History panel says about one pair.

    `rows` from `daily_spread`; `now` today's live spread (None: the
    last close is used, and said); `today` a day number (default: the
    last row's)."""
    if not rows:
        return {'note': 'no daily history'}
    values = [r[1] for r in rows]
    last_day = rows[-1][0]
    today = last_day if today is None else int(today)
    source = 'live'
    if now is None:
        now, now_a, source = rows[-1][1], rows[-1][2], 'last close'
    ordered = sorted(values)
    out = {
        'first': _date(rows[0][0]).isoformat(),
        'last': _date(last_day).isoformat(),
        'days': len(rows),
        'years': round((last_day - rows[0][0]) / YEAR_DAYS, 1),
        'now': now, 'now_source': source,
        'all': {'median': _quantile(ordered, 0.5),
                'p10': _quantile(ordered, 0.1),
                'p90': _quantile(ordered, 0.9),
                'low': ordered[0], 'high': ordered[-1],
                'pct': percentile(values, now)},
    }
    recent = [r[1] for r in rows if r[0] > today - TRAIL_DAYS]
    trailing = _median(recent) if len(recent) >= MIN_TRAIL else None
    out['trailing'] = {'median': trailing, 'days': len(recent)}

    gap = gaps(rows)
    # This time of year, in each PAST year (the last half-year is this
    # season itself, and is left out).
    by_year = {}
    for day, value in gap.items():
        if day > today - 180:
            continue
        if _season_distance(day, today) > window:
            continue
        back = int(round((today - day) / YEAR_DAYS))
        by_year.setdefault(back, []).append(value)
    pooled = sorted(v for vs in by_year.values() for v in vs)
    years = sorted(by_year)
    season = {'years': len(years), 'window_days': window,
              'by_year': [{'year': _date(today).year - back,
                           'offset': _median(by_year[back]),
                           'days': len(by_year[back])}
                          for back in years]}
    if len(years) < MIN_YEARS:
        season['note'] = (f'{len(years)} past year(s) of this season in '
                          f'the history - {MIN_YEARS} are needed')
    elif trailing is None:
        season['note'] = ('fewer than %d days in the last 12 months - no '
                          'level to add the season to' % MIN_TRAIL)
    else:
        offset = _median([row['offset'] for row in season['by_year']])
        lo, hi = _quantile(pooled, 0.1), _quantile(pooled, 0.9)
        fair = trailing + offset
        season.update(offset=offset, lo=lo, hi=hi, fair=fair,
                      band_lo=trailing + lo, band_hi=trailing + hi,
                      deviation=None if now is None else now - fair,
                      up=sum(1 for row in season['by_year']
                             if row['offset'] > 0))
        if now is not None:
            season['where'] = ('ABOVE' if now > trailing + hi else
                               'BELOW' if now < trailing + lo else 'INSIDE')
    out['season'] = season

    # The monthly profile: each month's usual gap from the trailing level.
    months = {}
    for day, value in gap.items():
        date = _date(day)
        months.setdefault(date.month, {}).setdefault(date.year,
                                                     []).append(value)
    raw = {}
    for day, value, _a in rows:
        raw.setdefault(_date(day).month, []).append(value)
    out['months'] = []
    for m in range(1, 13):
        offset = (_median([_median(v) for v in months[m].values()])
                  if m in months else None)
        out['months'].append({
            'month': m, 'offset': offset,
            'years': len(months.get(m, {})),
            # What that month usually reads at TODAY's 12-month level.
            'level': (None if offset is None or trailing is None
                      else trailing + offset),
            # What it actually traded at, every year pooled.
            'median': _median(raw[m]) if m in raw else None,
            'current': m == _date(today).month})

    # What the next days have usually brought, from this date.
    days = [r[0] for r in rows]
    forward = []
    for h in horizons:
        moves = []
        back = 1
        while True:
            target = today - int(round(back * YEAR_DAYS))
            if target < days[0]:
                break
            i = bisect.bisect_left(days, target)
            if i < len(rows) and rows[i][0] <= target + 6 \
                    and i + h < len(rows) and rows[i + h][0] < today:
                moves.append(rows[i + h][1] - rows[i][1])
            back += 1
        moves.sort()
        forward.append({'days': h, 'n': len(moves),
                        'median': _quantile(moves, 0.5),
                        'low': moves[0] if moves else None,
                        'high': moves[-1] if moves else None,
                        'up': sum(1 for m in moves if m > 0)})
    out['forward'] = forward

    # A crack read as a share of leg A's price.
    shares = [100.0 * r[1] / r[2] for r in rows if r[2] and r[2] > 0]
    if shares and now_a and now_a > 0:
        ordered = sorted(shares)
        share = 100.0 * now / now_a
        out['share'] = {'now': share, 'median': _quantile(ordered, 0.5),
                        'p10': _quantile(ordered, 0.1),
                        'p90': _quantile(ordered, 0.9),
                        'pct': percentile(shares, share)}
    return out
