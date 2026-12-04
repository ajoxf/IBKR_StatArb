"""THE LONG BACKTEST: a pair's Algo over ~2 years of IBKR history.

The Algo window's backtest reads up to 30 days of ONE pair of contracts.
That is too few trades to judge anything. This chains the contract months
the pair would have held (`chain.py`) and replays the Algo in each:

- each SEGMENT is one pair of contracts; its band is warmed on those
  months' own bars before the segment opens, and restarts at every roll
  (the desk's rule: one pair's history never mixes two contract months);
- a trade still on at a roll is CLOSED there, at the executable side, with
  its commission, and marked ROLL - the cost of rolling is in the result;
- trades are priced exactly as the Algo window's backtest prices them
  (`Coordinator.replay_terms`): today's bid-ask, the commission, the
  pair's stop and target;
- an expired month's bars never change, so they are kept on disk
  (reports/history_cache) and a second run reads them from there.

What it cannot see, besides the replay's own caveats: the bid-ask of two
years ago (today's is used), and the months IBKR no longer keeps (about
two years). A month IBKR keeps only TRADES for is read from them, and the
result says which.

Sends nothing. It reads prices through the legs, and nothing else.
"""

import os
import time

from . import algo as algo_module
from . import atomicfile, backtest, bands, chain
from .contracts import SCALE_MARK, split_symbol

DAY = 86400.0
#: Candles of warm-up before each segment: the band and every filter
#: that looks back (trend, ATR, regime) is warm when the segment opens.
WARM_CANDLES = 200


class HistoryStore:
    """An EXPIRED contract's bars on disk - they never change. A contract
    still trading is always read again."""

    def __init__(self, folder):
        self.folder = folder

    def _path(self, con_id, tf_min):
        return os.path.join(self.folder, f'bars_{con_id}_{tf_min}m.json')

    def get(self, con_id, tf_min, start, end):
        body = atomicfile.read_json(self._path(con_id, tf_min))
        if not body or body.get('from') is None:
            return None
        if body['from'] > start or body['to'] < end:
            return None
        return ([b for b in body.get('bars') or ()
                 if start <= b['time'] < end], body.get('source'))

    def put(self, con_id, tf_min, start, end, bars, source):
        if not bars:
            return
        os.makedirs(self.folder, exist_ok=True)
        old = atomicfile.read_json(self._path(con_id, tf_min)) or {}
        merged = {b['time']: b for b in old.get('bars') or ()}
        merged.update({b['time']: b for b in bars})
        lo, hi = start, end
        if old.get('from') is not None and old['to'] >= start and \
                old['from'] <= end:
            lo, hi = min(lo, old['from']), max(hi, old['to'])
        atomicfile.write_json(self._path(con_id, tf_min), {
            'from': lo, 'to': hi, 'source': source,
            'bars': [merged[t] for t in sorted(merged)]})


def _symbol(con_id, scale):
    return str(con_id) if scale == 1.0 else \
        f'{con_id}{SCALE_MARK}{scale:g}'


def _bars(leg, contract, scale, tf_min, start, end, store, now):
    expired = (chain.last_trade_epoch(contract) or now) < now - DAY
    if store is not None and expired:
        hit = store.get(contract['con_id'], tf_min, start, end)
        if hit is not None:
            bars, source = hit
            if scale != 1.0:
                bars = [dict(b, **{k: b[k] * scale for k in
                                   ('open', 'high', 'low', 'close')
                                   if b.get(k) is not None}) for b in bars]
            return bars, source, True
    raw, source = leg.history_between(str(contract['con_id']), tf_min,
                                      start, end)
    if raw and store is not None and expired:
        store.put(contract['con_id'], tf_min, start, end, raw, source)
    if not raw:
        return None, source, False
    if scale != 1.0:
        raw = [dict(b, **{k: b[k] * scale for k in
                          ('open', 'high', 'low', 'close')
                          if b.get(k) is not None}) for b in raw]
    return raw, source, False


def _close_at_roll(trade, last_close, width, k, qty, commission, at):
    """A trade still on at the roll, closed at the executable side."""
    half = (width or 0.0) / 2.0
    sign = 1.0 if trade['side'] == 'BUY' else -1.0
    exit_at = last_close - half if trade['side'] == 'BUY' \
        else last_close + half
    pnl = None if not k else (sign * (exit_at - trade['entry']) * k * qty
                              - commission)
    return dict(trade, closed_at=at, exit=exit_at, reason='ROLL', pnl=pnl)


def run(coordinator, pair, months=24, store=None, progress=None,
        now=None):
    """Replay the pair's Algo over `months` of chained contract months.

    Returns {'ok': True, 'trades', 'segments', 'window', 'width', 'k',
    'qty', 'commission', 'note', 'sources', 'caveats'} or {'ok': False,
    'reason'}."""
    say = progress or (lambda text: None)
    now = float(now if now is not None else time.time())
    params = algo_module.clean_params(pair.algo_params)
    tf = params['timeframe_min']
    terms = coordinator.replay_terms(pair, params)
    if 'reason' in terms:
        return {'ok': False, 'reason': terms['reason']}
    width, cost_in, levels = terms['width'], terms['cost_in'], \
        terms['levels']
    k, qty = terms['k'], terms['qty']
    commission = float(cost_in.get('commission') or 0.0)
    roll_days = pair.roll_warn_days
    if roll_days is None:
        roll_days = coordinator.config.get('ROLL_WARN_DAYS', 10)
    legs, lists, scales, current = {}, {}, {}, {}
    for name, account, symbol in (('a', pair.account_a, pair.symbol_a),
                                  ('b', pair.account_b, pair.symbol_b)):
        leg = coordinator.legs.get(account)
        if leg is None:
            return {'ok': False, 'reason': f'leg {name.upper()}\'s price '
                                           f'source is not connected'}
        raw, scale = split_symbol(symbol)
        info = leg.broker.contract(raw) or {}
        lister = getattr(leg.broker, 'all_months', None)
        if lister is None or not info.get('symbol'):
            return {'ok': False, 'reason': f'leg {name.upper()}: this price '
                                           f'source lists no expired months'}
        say(f'  listing every {info.get("local_symbol") or raw} month IBKR '
            f'keeps, expired ones included...')
        rows, why = lister(info['symbol'], info.get('exchange'),
                           info.get('trading_class'))
        if not rows:
            return {'ok': False, 'reason': f'leg {name.upper()}: {why}'}
        legs[name], lists[name], scales[name] = leg, rows, scale
        current[name] = int(raw)
    start = now - float(months) * 30.4375 * DAY
    segs, note = chain.segments(lists['a'], lists['b'], current['a'],
                                current['b'], start, now, roll_days)
    if not segs:
        return {'ok': False, 'reason': note or 'no months to replay'}
    anchor = bands.round_offset(
        coordinator.algos.offset_for(pair.account_a)) or 0.0
    warm = WARM_CANDLES * tf * 60.0 * 24.0 / 23.0 * 7.0 / 5.0 + 3 * DAY
    trades, out_segs, sources = [], [], {}
    for n, seg in enumerate(segs, 1):
        a, b = seg['a'], seg['b']
        label = f"{a.get('local_symbol')} / {b.get('local_symbol')}"
        say(f'  [{n}/{len(segs)}] {label}')
        got = {}
        for name, contract in (('a', a), ('b', b)):
            bars, source, cached = _bars(legs[name], contract, scales[name],
                                         tf, seg['from'] - warm, seg['to'],
                                         store, now)
            got[name] = bars
            sources[contract.get('local_symbol')] = source
        entry = {'from': seg['from'], 'to': seg['to'], 'label': label,
                 'a': a.get('local_symbol'), 'b': b.get('local_symbol'),
                 'closes': [], 'trades': 0, 'net': None, 'why': None}
        if not got['a'] or not got['b']:
            which = 'A' if not got['a'] else 'B'
            entry['why'] = (f'no bars for leg {which}: '
                            f'{sources.get((a if which == "A" else b).get("local_symbol"))}')
            out_segs.append(entry)
            continue
        rows = bands.spread_bars(got['a'], got['b'], pair.hedge_ratio,
                                 tf * 60.0, 0.0, 0.0, anchor=anchor)
        if not rows:
            entry['why'] = 'the two months share no candles'
            out_segs.append(entry)
            continue
        result = backtest.run(rows, params, width, cost_in, levels,
                              terms['offset'], terms['cutoff'])
        inside = [t for t in result['trades']
                  if seg['from'] <= (t.get('opened_at') or 0) < seg['to']]
        last = [r for r in rows if r[0] < seg['to']]
        done = []
        for t in inside:
            if t.get('closed_at') is None and last:
                t = _close_at_roll(t, last[-1][1], width, k, qty,
                                   commission, last[-1][0] + tf * 60.0)
            done.append(dict(t, segment=label))
        trades.extend(done)
        entry['closes'] = [c for at, c in rows
                           if seg['from'] <= at < seg['to']]
        entry['trades'] = len(done)
        priced = [t['pnl'] for t in done if t.get('pnl') is not None]
        entry['net'] = sum(priced) if priced else None
        out_segs.append(entry)
    backtest.excursions(trades, [], k, qty)
    caveats = list(backtest.CAVEATS) + [
        'the bid-ask is TODAY\'s width on every month - two years ago it '
        'may have been wider or narrower',
        'each roll restarts the band on the new months, warmed on their '
        'own bars; a trade on at a roll is closed there (ROLL)']
    trades_only = sorted(m for m, s in sources.items() if s == 'TRADES')
    if trades_only:
        caveats.append('IBKR keeps only TRADES (last trade, not the mid) '
                       'for ' + ', '.join(trades_only))
    return {'ok': True, 'trades': trades, 'segments': out_segs,
            'window': {'from': segs[0]['from'], 'to': segs[-1]['to'],
                       'timeframe_min': tf},
            'width': width, 'k': k, 'qty': qty, 'commission': commission,
            'note': note, 'sources': sources, 'caveats': caveats,
            'months': months}
