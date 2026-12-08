"""WHAT THIS SPREAD HAS BEEN: the Algo window's History, from REAL
contracts only.

Every number here is a daily close of a contract that actually traded,
read from IBKR. No continuous or roll-adjusted series is used: a
back-adjusted series shifts old prices by the roll gaps, and a spread
built from it is not a price anyone could have traded.

How the history is put together:

- Each leg keeps its PLACE in its product's chain (`chain.segments`, the
  long backtest's rule): if today's pair is the 2nd CL month against the
  2nd RB month, every past day is the 2nd CL month against the 2nd RB
  month of THAT day. A calendar stays a calendar.
- A leg is held until `roll_days` before its last trade date, then the
  next month: one day is always ONE pair of contracts, never two months
  mixed.
- A day counts only when BOTH legs have a daily bar for it. Today's
  session is not finished, so it is left out; the live mid stands for
  today.
- The spread is B - beta x A, with TODAY's beta on every day, in the
  quoted units (a leg read x 42 is x 42 here too).
- IBKR keeps expired futures for about two years, so that is as far back
  as this goes; the span is always said.

`summary` is pure arithmetic and states its definitions: the percentile
is the share of days BELOW today's spread (ties count half); medians and
10-90% are of daily closes, linearly interpolated. Unmeasured is None,
never 0.
"""

import datetime
import time

from . import chain
from .contracts import split_symbol

DAY = 86400


def _day(epoch):
    return int(epoch) // DAY


def _iso(day):
    return (datetime.date(1970, 1, 1)
            + datetime.timedelta(days=int(day))).isoformat()


def read(legs, pair, months, roll_days, now, store=None, gap_sec=0.0,
         sleep=time.sleep, progress=None):
    """Both legs' daily closes, day by day, from the contracts this pair
    would have held: {'ok': True, 'days': [(day, a, b, segment index)],
    'segments': [...], 'note'} or {'ok': False, 'reason'}. Reads only."""
    from .longtest import _bars
    say = progress or (lambda text: None)
    lists, scales, current, readers = {}, {}, {}, {}
    for name, account, symbol in (('a', pair.account_a, pair.symbol_a),
                                  ('b', pair.account_b, pair.symbol_b)):
        leg = legs.get(account)
        if leg is None:
            return {'ok': False, 'reason': f'leg {name.upper()}\'s price '
                                           f'source is not connected'}
        raw, scale = split_symbol(symbol)
        broker = getattr(leg, 'broker', None)
        info = (broker.contract(raw) if broker is not None else None) or {}
        lister = getattr(broker, 'all_months', None)
        if lister is None or not info.get('symbol'):
            return {'ok': False, 'reason': f'leg {name.upper()}: this price '
                                           f'source lists no expired months'}
        say(f'listing leg {name.upper()}\'s months')
        rows, why = lister(info['symbol'], info.get('exchange'),
                           info.get('trading_class'))
        if not rows:
            return {'ok': False, 'reason': f'leg {name.upper()}: {why}'}
        lists[name], scales[name], readers[name] = rows, scale, leg
        current[name] = int(raw)
    start = float(now) - float(months) * 30.4375 * DAY
    segs, note = chain.segments(lists['a'], lists['b'], current['a'],
                                current['b'], start, now, roll_days)
    if not segs:
        return {'ok': False, 'reason': note or 'no contract months to read'}
    today = _day(now)
    days, out_segs = [], []
    asked = 0
    for n, seg in enumerate(segs):
        label = (f"{seg['a'].get('local_symbol')} / "
                 f"{seg['b'].get('local_symbol')}")
        say(f'reading {label} ({n + 1} of {len(segs)})')
        got, sources = {}, {}
        for name in ('a', 'b'):
            bars, source, cached = _bars(readers[name], seg[name],
                                         scales[name], 1440, seg['from'],
                                         seg['to'], store, now)
            if not cached:
                asked += 1
                if gap_sec > 0:
                    # Never crowd out the Algo's own candle reads: IBKR
                    # paces every history request of this connection.
                    sleep(gap_sec)
            got[name], sources[name] = bars, source
        closes = {}
        for name in ('a', 'b'):
            closes[name] = {_day(b['time']): float(b['close'])
                            for b in got[name] or ()
                            if b.get('close') is not None}
        shared = sorted(d for d in closes['a'] if d in closes['b']
                        and seg['from'] <= d * DAY < seg['to']
                        and d < today)
        for d in shared:
            days.append((d, closes['a'][d], closes['b'][d], n))
        out_segs.append({'a': seg['a'].get('local_symbol'),
                         'b': seg['b'].get('local_symbol'),
                         'from': seg['from'], 'to': seg['to'],
                         'days': len(shared),
                         'source_a': sources['a'], 'source_b': sources['b']})
    if not days:
        why = '; '.join(f"{s['a']}: {s['source_a']}, {s['b']}: "
                        f"{s['source_b']}" for s in out_segs[-2:])
        return {'ok': False, 'reason': f'IBKR returned no daily bars both '
                                       f'legs share ({why})'}
    return {'ok': True, 'days': days, 'segments': out_segs, 'note': note,
            'asked': asked}


def _quantile(ordered, q):
    if not ordered:
        return None
    at = q * (len(ordered) - 1)
    low = int(at)
    high = min(low + 1, len(ordered) - 1)
    return ordered[low] + (ordered[high] - ordered[low]) * (at - low)


def summary(days, beta, now=None, today=None):
    """What the panel shows, from `read`'s days and today's beta.

    `now` is today's live mid spread; None uses the last daily close and
    says so."""
    rows = [(d, b - beta * a) for d, a, b, _seg in days]
    values = [v for _d, v in rows]
    ordered = sorted(values)
    source = 'live mid'
    if now is None:
        now, source = rows[-1][1], f'last daily close ({_iso(rows[-1][0])})'
    below = sum(1 for v in values if v < now)
    same = sum(1 for v in values if v == now)
    low = min(rows, key=lambda r: r[1])
    high = max(rows, key=lambda r: r[1])
    out = {
        'first': _iso(rows[0][0]), 'last': _iso(rows[-1][0]),
        'days': len(rows), 'beta': beta,
        'now': now, 'now_source': source,
        'pct': 100.0 * (below + 0.5 * same) / len(values),
        'median': _quantile(ordered, 0.5),
        'p10': _quantile(ordered, 0.1), 'p90': _quantile(ordered, 0.9),
        'low': low[1], 'low_date': _iso(low[0]),
        'high': high[1], 'high_date': _iso(high[0]),
    }
    # Month by month: the median daily close of each calendar month of
    # each year, with how many days it is made of.
    cells = {}
    for d, v in rows:
        date = datetime.date(1970, 1, 1) + datetime.timedelta(days=d)
        cells.setdefault((date.year, date.month), []).append(v)
    years = sorted({y for y, _m in cells})
    today_date = (datetime.date(1970, 1, 1)
                  + datetime.timedelta(days=int(today))) \
        if today is not None else None
    out['years'] = years
    out['months'] = []
    for month in range(1, 13):
        row = {'month': month,
               'current': today_date is not None
               and today_date.month == month, 'cells': {}}
        for year in years:
            got = cells.get((year, month))
            if got:
                ordered_cell = sorted(got)
                row['cells'][str(year)] = {
                    'median': _quantile(ordered_cell, 0.5),
                    'days': len(got),
                    'low': ordered_cell[0], 'high': ordered_cell[-1]}
        out['months'].append(row)
    return out
