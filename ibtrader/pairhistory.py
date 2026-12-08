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
#: Days of a contract's life read, back from its last trade date: the
#: same span for every pair, so a month kept on disk serves them all.
YEAR_SPAN = 360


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
    # Each contract is read ONCE, over a fixed span ending at its last
    # trade date: a contract held in two segments (the legs roll on
    # different days) is not asked for twice, and an expired month kept
    # on disk serves every pair that holds it.
    wanted = {}
    for seg in segs:
        for name in ('a', 'b'):
            con = seg[name]
            key = (name, int(con['con_id']))
            last = chain.last_trade_epoch(con) or float(now)
            lo = min(last - YEAR_SPAN * DAY, seg['from'])
            span = wanted.get(key)
            wanted[key] = (con, min(lo, span[1]) if span else lo,
                           min(last + DAY, float(now)))
    bars, sources = {}, {}
    asked = 0
    for n, ((name, con_id), (con, lo, hi)) in enumerate(wanted.items()):
        say(f'reading {con.get("local_symbol")} ({n + 1} of {len(wanted)})')
        got, source, cached = _bars(readers[name], con, scales[name], 1440,
                                    lo, hi, store, now)
        if not cached:
            asked += 1
            if gap_sec > 0:
                # Spaced out, so the Algo's own candle reads always come
                # first.
                sleep(gap_sec)
        bars[(name, con_id)] = {_day(b['time']): float(b['close'])
                                for b in got or ()
                                if b.get('close') is not None}
        sources[(name, con_id)] = source
    days, out_segs = [], []
    for n, seg in enumerate(segs):
        closes = {name: bars[(name, int(seg[name]['con_id']))]
                  for name in ('a', 'b')}
        shared = sorted(d for d in closes['a'] if d in closes['b']
                        and seg['from'] <= d * DAY < seg['to']
                        and d < today)
        for d in shared:
            days.append((d, closes['a'][d], closes['b'][d], n))
        out_segs.append({'a': seg['a'].get('local_symbol'),
                         'b': seg['b'].get('local_symbol'),
                         'from': seg['from'], 'to': seg['to'],
                         'days': len(shared),
                         'source_a': sources[('a', int(seg['a']['con_id']))],
                         'source_b': sources[('b',
                                              int(seg['b']['con_id']))]})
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


#: Days in the last 12 months before they are summed up on their own.
MIN_RECENT = 20


def _stats(rows, now):
    """Where `now` sits among `rows` [(day, spread)], and their range."""
    values = [v for _d, v in rows]
    ordered = sorted(values)
    below = sum(1 for v in values if v < now)
    same = sum(1 for v in values if v == now)
    low = min(rows, key=lambda r: r[1])
    high = max(rows, key=lambda r: r[1])
    return {'first': _iso(rows[0][0]), 'last': _iso(rows[-1][0]),
            'days': len(rows),
            'pct': 100.0 * (below + 0.5 * same) / len(values),
            'median': _quantile(ordered, 0.5),
            'p10': _quantile(ordered, 0.1), 'p90': _quantile(ordered, 0.9),
            'low': low[1], 'low_date': _iso(low[0]),
            'high': high[1], 'high_date': _iso(high[0])}


def summary(days, beta, now=None, today=None):
    """What the panel shows, from `read`'s days and today's beta.

    `now` is today's live mid spread; None uses the last daily close and
    says so."""
    rows = [(d, b - beta * a) for d, a, b, _seg in days]
    source = 'live mid'
    if now is None:
        now, source = rows[-1][1], f'last daily close ({_iso(rows[-1][0])})'
    out = dict(_stats(rows, now), beta=beta, now=now, now_source=source)
    # The same, over the last 12 months only: where today sits against
    # the level the spread has traded at lately, not against older years.
    end = rows[-1][0] if today is None else int(today)
    recent = [r for r in rows if r[0] > end - 365]
    out['recent'] = (_stats(recent, now) if len(recent) >= MIN_RECENT
                     else None)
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
