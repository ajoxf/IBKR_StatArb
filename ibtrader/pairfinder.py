"""Find pairs: a STATISTICAL SCREEN ON PAST PRICES, not a promise.

Input: a basket of contracts already picked from IBKR (GC, SI, HG, PL;
or CL, BZ, HO, RB). For every two of them, from IBKR's history - paced,
and cached on disk so a second run is quick - it works out the
correlation, beta, Engle-Granger p-value, half-life, one sigma of the
spread in money at the nearest whole-contract ratio, and how many round
trips that sigma is. A ranked table; a pair whose sigma does not clear
its costs is shown, greyed, with that reason. Nothing is added without
the trader's click ("Build pair" opens the picker with both legs).
"""

import itertools
import json
import os
import time

from . import pairstats


class HistoryCache:
    """Bars on disk, keyed by contract, bar size and window, for a day."""

    def __init__(self, folder, ttl_sec=6 * 3600, clock=time.time):
        self.folder = folder
        self.ttl = ttl_sec
        self.clock = clock

    def _path(self, con_id, bar_min, days):
        return os.path.join(self.folder,
                            f'bars_{con_id}_{bar_min}m_{days}d.json')

    def get(self, con_id, bar_min, days):
        path = self._path(con_id, bar_min, days)
        try:
            with open(path, encoding='utf-8') as handle:
                body = json.load(handle)
        except (OSError, ValueError):
            return None
        if self.clock() - float(body.get('at') or 0) > self.ttl:
            return None
        return body.get('bars')

    def put(self, con_id, bar_min, days, bars):
        if not bars:
            return
        os.makedirs(self.folder, exist_ok=True)
        from . import atomicfile
        path = self._path(con_id, bar_min, days)
        tmp = path + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as handle:
            json.dump({'at': self.clock(), 'bars': bars}, handle)
        atomicfile.replace(tmp, path)


def history(leg, con_id, bar_min, days, cache=None):
    if cache is not None:
        bars = cache.get(con_id, bar_min, days)
        if bars:
            return bars, True
    bars_per_day = 23 * 60 / float(bar_min)
    count = int(days * bars_per_day * 5 / 7) + 10
    bars = leg.rates(str(con_id), bar_min, count) or []
    if cache is not None:
        cache.put(con_id, bar_min, days, bars)
    return bars, False


def find(leg, con_ids, days=30, bar_min=15, cap=5, fees=None, cache=None):
    """Every two of the basket, ranked. `fees` is per contract per side
    (one figure for every leg, the desk default) - None leaves the round
    trip unpriced, said rather than taken as free."""
    reports, bars, cached = {}, {}, 0
    for con_id in con_ids:
        report = leg.symbol_report(str(con_id))
        if not report.get('found'):
            continue
        reports[con_id] = report
        tick = leg.tick(str(con_id))
        if tick:
            reports[con_id] = dict(report, bid=tick['bid'], ask=tick['ask'])
        bars[con_id], hit = history(leg, con_id, bar_min, days, cache)
        cached += 1 if hit else 0
    bars_per_day = 23 * 60 / float(bar_min)
    rows = []
    for con_a, con_b in itertools.combinations(list(reports), 2):
        ra, rb = reports[con_a], reports[con_b]
        stats = pairstats.regress(bars[con_a], bars[con_b],
                                  bars_per_day=bars_per_day)
        row = {'a': _leg(ra), 'b': _leg(rb), 'bars': stats['bars'],
               'correlation': stats['correlation'],
               'beta': stats['beta'], 'coint_p': stats['coint_p'],
               'half_life_days': stats['half_life_days'],
               'ratio': None, 'sigma_money': None, 'round_trip': None,
               'multiple': None, 'clears': None, 'note': stats.get('note')}
        if ra.get('currency') != rb.get('currency'):
            row['note'] = 'different currencies - cannot be priced'
            rows.append(row)
            continue
        beta = stats['beta']
        ratios = pairstats.ratios(beta, ra.get('contract_size'),
                                  rb.get('contract_size'), cap=cap,
                                  count=1) if beta and beta > 0 else []
        if not ratios:
            row['note'] = row['note'] or ('no positive beta - they do not '
                                          'move together')
            rows.append(row)
            continue
        best = ratios[0]
        row['ratio'] = best
        _times, xa, xb = pairstats.align(bars[con_a], bars[con_b])
        sigma = pairstats._std([y - best['effective_beta'] * x
                                for x, y in zip(xa, xb)])
        width = {}
        for name, r in (('a', ra), ('b', rb)):
            width[name] = (r['ask'] - r['bid']) if r.get('ask') and \
                r.get('bid') else None
        fee = fees
        trip = pairstats.round_trip(width['a'], width['b'], best['lots_a'],
                                    best['lots_b'], ra.get('contract_size'),
                                    rb.get('contract_size'), fee, fee)
        worth = pairstats.worth(sigma, best['k'], trip)
        row.update(sigma_money=worth['sigma_money'],
                   round_trip=worth['round_trip'],
                   multiple=worth['multiple'], clears=worth['clears'])
        if worth['clears'] is False:
            row['note'] = 'one sigma does not clear the round trip'
        elif worth['clears'] is None:
            row['note'] = worth['say']
        rows.append(row)

    def rank(row):
        # Cointegrated, reverting quickly, and paying for itself: first.
        # Unpriceable and costs-not-cleared sink to the bottom.
        bad = 0 if row['clears'] else (1 if row['clears'] is None else 2)
        p = row['coint_p'] if row['coint_p'] is not None else 1.0
        return (bad, p, -(row['multiple'] or 0))
    rows.sort(key=rank)
    return {'rows': rows, 'legs': len(reports), 'cached': cached,
            'days': days, 'bar_min': bar_min,
            'say': ('A statistical screen on past prices, not a promise. '
                    'Nothing is added without your click.')}


def _leg(report):
    return {'con_id': report.get('con_id'),
            'local_symbol': report.get('local_symbol'),
            'trading_class': report.get('trading_class'),
            'exchange': report.get('exchange'),
            'multiplier': report.get('multiplier')}
