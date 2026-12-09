"""The spread SCANNER: every spread in the catalogue, read from IBKR on
its own schedule, scored, and ranked - a STATISTICAL SCREEN ON PAST
PRICES, not a promise, and never an order.

What it looks for is a spread STRETCHED against its own recent past that
has, in the past, come back - and paid for its costs when it did:

- **Which contracts.** For each product, the months IBKR lists now
  (`contract_months`), the liquid ones only (the catalogue's active
  months), skipping a month within `roll_days` of its last trade date.
  An inter-commodity spread is the FRONT month of each product; a
  calendar is the front month against the next.
- **Which days.** The two contracts' own daily closes over the last
  year, on the days BOTH have a bar (never forward-filled). Today's
  session is not over, so it is left out: the scan is "as of the last
  daily close", and says which.
- **The spread.** B - beta x A, beta by least squares over the last
  `fit` days (1 for a calendar), turned into WHOLE contracts
  (`pairstats.ratios`): the spread is built with the beta the whole
  contracts actually give.
- **Stretched.** z = (spread - its mean over the last `band` days) / its
  standard deviation over them.
- **Does it come back?** The Engle-Granger p-value and the half-life
  (AR(1) on the daily spread), as the pair finder states them.
- **Is it worth it?** One day's sigma of the spread in money, against a
  round trip of both legs' fees plus ONE TICK of bid-ask on each leg -
  an ASSUMED width, said on the screen, since the books of contracts
  nobody is watching are not subscribed.
- **Has it paid before?** A WALK-FORWARD signal replay on the same daily
  closes: on each day only the days before it fix the beta, the whole
  contracts, the mean and the deviation. In at |z| >= entry, out when z
  is back to `exit_z`, at |z| >= stop, or after `max_hold` days; each
  trade pays the round trip. It is a SIGNAL replay on daily closes (an
  entry is the close's price, not a fill) and says so.

Mixed currencies are not priced (no silent FX); a leg whose multiplier
or tick IBKR did not give is not priced either - the row says which leg
and why. Unmeasured is None, never 0. Nothing is built or recorded from
here: the trader builds a pair from a row with a click.
"""

import datetime
import math
import time

from . import catalogue, pairstats

DAY = 86400
#: Days of daily bars asked for per contract (calendar days).
SPAN_DAYS = 370
#: Fewer common days than this and a spread is not scored.
MIN_DAYS = 120

#: The replay and the "stretched" rule.
FIT_DAYS = 120          # beta from the last 120 common days
BAND_DAYS = 60          # mean and deviation of the last 60
ENTRY_Z = 2.0
EXIT_Z = 0.0
STOP_Z = 4.0
MAX_HOLD = 20           # trading days

#: A row is a CANDIDATE when the replay made money over at least this
#: many trades and one day's sigma is at least this many round trips.
MIN_TRADES = 3
MIN_MULTIPLE = 2.0

SAY = ('A statistical screen on past daily closes, not a promise. The '
       'replay is a SIGNAL replay (entries and exits at the close, one '
       'tick of bid-ask assumed on each leg). Nothing is built or '
       'recorded without your click.')


def _day(epoch):
    return int(epoch) // DAY


def _iso(day):
    return (datetime.date(1970, 1, 1)
            + datetime.timedelta(days=int(day))).isoformat()


def _num(value):
    try:
        value = float(value)
    except (TypeError, ValueError):
        return None
    return value if value > 0 else None


def universe():
    """The spreads scanned: the catalogue's spreads, each with its two
    product rows. A product the catalogue does not know is skipped."""
    out = []
    for row in catalogue.SPREADS:
        code_a, code_b = row['legs']
        prod_a, prod_b = catalogue.product(code_a), catalogue.product(code_b)
        if prod_a is None or prod_b is None:
            continue
        kind = row['kind']
        # The leg BOUGHT when the spread is bought goes on B, as the
        # picker builds it.
        if row.get('leg_b') == code_a:
            prod_a, prod_b = prod_b, prod_a
        name = row.get('market_name') or (
            f'{prod_a["code"]} calendar' if kind == 'calendar'
            else f'{prod_b["code"]} - {prod_a["code"]}')
        out.append({'key': f'{prod_a["code"]}|{prod_b["code"]}|{kind}',
                    'name': name, 'kind': kind, 'a': prod_a, 'b': prod_b,
                    'group': prod_a['group']})
    return out


def pick_months(rows, product, roll_days, today=None):
    """The liquid months a product can be held in now, nearest first:
    active months only, none within `roll_days` of its last trade."""
    out = []
    for row in rows or ():
        month = str(row.get('contract_month') or '')
        letter = (catalogue.MONTH_CODES[int(month[4:6]) - 1]
                  if len(month) >= 6 and month[4:6].isdigit()
                  and 1 <= int(month[4:6]) <= 12 else None)
        if letter is not None and not catalogue.active_month(letter,
                                                            product):
            continue
        left = row.get('days_left')
        if left is not None and left <= roll_days:
            continue
        out.append(row)
    return out


def contracts_for(spread, months_of):
    """(contract A, contract B, None) for a spread, or (None, None, why).
    `months_of(product)` gives that product's liquid months."""
    rows_a, why_a = months_of(spread['a'])
    if not rows_a:
        return None, None, f'{spread["a"]["code"]}: {why_a}'
    if spread['kind'] == 'calendar':
        if len(rows_a) < 2:
            return None, None, (f'{spread["a"]["code"]}: only one liquid '
                                f'month listed')
        return rows_a[0], rows_a[1], None
    rows_b, why_b = months_of(spread['b'])
    if not rows_b:
        return None, None, f'{spread["b"]["code"]}: {why_b}'
    return rows_a[0], rows_b[0], None


def _z(values):
    m = sum(values) / len(values)
    sd = math.sqrt(sum((v - m) ** 2 for v in values) / len(values))
    return m, sd


def _ratio(beta, point_a, point_b, calendar):
    if calendar:
        return {'lots_a': 1, 'lots_b': 1, 'label': '1 : 1',
                'effective_beta': 1.0, 'k': point_b}
    found = pairstats.ratios(beta, point_a, point_b, cap=5, count=1)
    return found[0] if found else None


def replay(a, b, point_a, point_b, trip, calendar=False, fit=FIT_DAYS,
           band=BAND_DAYS, entry=ENTRY_Z, exit_z=EXIT_Z, stop=STOP_Z,
           max_hold=MAX_HOLD):
    """Walk-forward signal replay on daily closes a[i], b[i]. Each day
    uses only the days before it. Returns {'trades', 'wins', 'net',
    'worst', 'list'}; money per the whole-contract ratio of the entry
    day, less `trip` per trade (None: unpriced, net is None)."""
    trades = []
    held = None
    start = max(fit, band)
    for t in range(start, len(a)):
        if held is None:
            if calendar:
                beta = 1.0
            else:
                _alpha, beta = pairstats.ols(a[t - fit:t], b[t - fit:t])
                if beta is None or beta <= 0:
                    continue
            ratio = _ratio(beta, point_a, point_b, calendar)
            if ratio is None:
                continue
            eff = ratio['effective_beta']
            past = [b[j] - eff * a[j] for j in range(t - band, t)]
            mean, sd = _z(past)
            if not sd:
                continue
            now = b[t] - eff * a[t]
            z = (now - mean) / sd
            if abs(z) >= entry:
                held = {'at': t, 'side': -1 if z > 0 else 1, 'eff': eff,
                        'k': ratio['k'], 'mean': mean, 'sd': sd,
                        'open': now, 'z': z}
            continue
        now = b[t] - held['eff'] * a[t]
        z = (now - held['mean']) / held['sd']
        back = z <= exit_z if held['side'] < 0 else z >= -exit_z
        blown = z * -held['side'] >= stop
        old = t - held['at'] >= max_hold
        if back or blown or old:
            gross = held['side'] * (now - held['open']) * held['k']
            trades.append({'in': held['at'], 'out': t,
                           'side': 'L to H' if held['side'] > 0
                           else 'H to L',
                           'why': 'back' if back else
                                  ('stop' if blown else 'time'),
                           'gross': gross,
                           'net': None if trip is None else gross - trip})
            held = None
    priced = [x['net'] for x in trades if x['net'] is not None]
    return {'trades': len(trades),
            'wins': (sum(1 for x in priced if x > 0)
                     if trip is not None else None),
            'net': sum(priced) if trip is not None else None,
            'worst': min(priced) if priced and trip is not None else None,
            # A trade still on at the last close is not counted: its end
            # is not known.
            'open': held is not None,
            'list': trades}


def score(spread, con_a, con_b, closes_a, closes_b, fee=None):
    """One spread scored from both contracts' daily closes
    ({day: close}). Pure: no IBKR."""
    row = {'key': spread['key'], 'name': spread['name'],
           'kind': spread['kind'], 'group': spread['group'],
           'a': _leg(con_a), 'b': _leg(con_b), 'days': 0,
           'first': None, 'last': None, 'ratio': None, 'beta': None,
           'z': None, 'side': None, 'pct': None, 'coint_p': None,
           'half_life_days': None, 'sigma_day_money': None,
           'round_trip': None, 'multiple': None, 'replay': None,
           'candidate': False, 'stretched': False, 'note': None}
    if con_a.get('currency') != con_b.get('currency'):
        row['note'] = (f'different currencies ({con_a.get("currency")} / '
                       f'{con_b.get("currency")}) - cannot be priced, no '
                       f'FX is assumed')
        return row
    point_a, point_b = _num(con_a.get('multiplier')), \
        _num(con_b.get('multiplier'))
    for name, con, point in (('A', con_a, point_a), ('B', con_b, point_b)):
        if point is None:
            row['note'] = (f'leg {name} ({con.get("local_symbol")}): IBKR '
                           f'gave no multiplier - not priced')
            return row
    days = sorted(d for d in closes_a if d in closes_b)
    row['days'] = len(days)
    if len(days) < MIN_DAYS:
        row['note'] = (f'only {len(days)} days both contracts traded '
                       f'(needs {MIN_DAYS})')
        if days:
            row['first'], row['last'] = _iso(days[0]), _iso(days[-1])
        return row
    row['first'], row['last'] = _iso(days[0]), _iso(days[-1])
    a = [closes_a[d] for d in days]
    b = [closes_b[d] for d in days]
    calendar = spread['kind'] == 'calendar'
    if calendar:
        beta = 1.0
    else:
        _alpha, beta = pairstats.ols(a[-FIT_DAYS:], b[-FIT_DAYS:])
        if beta is None or beta <= 0:
            row['note'] = 'no positive beta - they do not move together'
            return row
    ratio = _ratio(beta, point_a, point_b, calendar)
    if ratio is None:
        row['note'] = 'no whole-contract ratio near the beta'
        return row
    eff = ratio['effective_beta']
    row['beta'] = eff
    row['ratio'] = {'lots_a': ratio['lots_a'], 'lots_b': ratio['lots_b'],
                    'label': ratio['label'], 'k': ratio['k']}
    spread_series = [y - eff * x for x, y in zip(a, b)]
    mean, sd = _z(spread_series[-BAND_DAYS - 1:-1])
    now = spread_series[-1]
    row['now'] = now
    row['mean'] = mean
    if sd:
        row['z'] = (now - mean) / sd
        row['side'] = 'H to L' if row['z'] > 0 else 'L to H'
    below = sum(1 for v in spread_series if v < now)
    same = sum(1 for v in spread_series if v == now)
    row['pct'] = 100.0 * (below + 0.5 * same) / len(spread_series)
    row['coint_p'] = (None if calendar else
                      pairstats.coint_pvalue(a[-FIT_DAYS:], b[-FIT_DAYS:]))
    row['half_life_days'] = pairstats.half_life(spread_series[-FIT_DAYS:])
    moves = [y - x for x, y in zip(spread_series[:-1], spread_series[1:])]
    _m, move_sd = _z(moves[-BAND_DAYS:])
    row['sigma_day_money'] = move_sd * ratio['k'] if move_sd else None
    tick_a, tick_b = _num(con_a.get('min_tick')), _num(con_b.get('min_tick'))
    if tick_a is None or tick_b is None:
        missing = 'A' if tick_a is None else 'B'
        row['note'] = (f'leg {missing}: IBKR gave no tick size - the '
                       f'round trip is not priced')
        trip = None
    else:
        trip = pairstats.round_trip(tick_a, tick_b, ratio['lots_a'],
                                    ratio['lots_b'], point_a, point_b,
                                    fee, fee)
        if trip is None:
            row['note'] = 'no fee entered - the round trip is not priced'
    row['round_trip'] = trip
    if trip and row['sigma_day_money']:
        row['multiple'] = row['sigma_day_money'] / trip
    rep = replay(a, b, point_a, point_b, trip, calendar=calendar)
    row['replay'] = {k: rep[k] for k in ('trades', 'wins', 'net', 'worst',
                                        'open')}
    row['stretched'] = row['z'] is not None and abs(row['z']) >= ENTRY_Z
    row['candidate'] = bool(
        rep['net'] is not None and rep['net'] > 0
        and rep['trades'] >= MIN_TRADES
        and row['multiple'] is not None and row['multiple'] >= MIN_MULTIPLE)
    return row


def rank(rows):
    """Stretched candidates first (largest |z|), then the other
    candidates, then the rest; rows that could not be scored last."""
    def key(row):
        z = abs(row['z']) if row.get('z') is not None else -1.0
        tier = (0 if row['candidate'] and row['stretched'] else
                1 if row['candidate'] else
                2 if row.get('z') is not None else 3)
        return (tier, -z)
    return sorted(rows, key=key)


def _leg(con):
    return {'con_id': con.get('con_id'),
            'local_symbol': con.get('local_symbol'),
            'trading_class': con.get('trading_class'),
            'exchange': con.get('exchange'),
            'multiplier': con.get('multiplier'),
            'currency': con.get('currency'),
            'last_trade_date': con.get('last_trade_date')}


def scan(leg, now, roll_days=10, fee=None, spreads=None, gap_sec=0.0,
         sleep=time.sleep, progress=None, lock=None, only=None):
    """Every spread of the universe read and scored. `leg` is an IBKR
    leg (its `broker` lists months; `history_between` reads bars).
    `lock`, when given, is held for each request to IBKR only, so the
    Algo window's own History reads interleave. Reads only."""
    say = progress or (lambda text: None)
    broker = getattr(leg, 'broker', None)
    lister = getattr(broker, 'contract_months', None)
    spreads = list(spreads if spreads is not None else universe())
    if only:
        spreads = [s for s in spreads if s['group'] in only]
    today = _day(now)
    months, closes, asked = {}, {}, 0

    def months_of(product):
        code = product['code']
        if code not in months:
            if lister is None:
                months[code] = ([], 'this price source lists no months')
            else:
                say(f'listing {code}')
                rows, why = _call(lock, lister, product['ib_symbol'],
                                  product['exchange'])
                picked = pick_months(rows, product, roll_days)
                months[code] = (picked, why if not rows else
                                (None if picked else
                                 'no liquid month outside the roll'))
        return months[code]

    def closes_of(con):
        nonlocal asked
        con_id = int(con['con_id'])
        if con_id not in closes:
            say(f'reading {con.get("local_symbol")}')
            got, source = _call(lock, leg.history_between, str(con_id),
                                1440, float(now) - SPAN_DAYS * DAY,
                                float(now))
            asked += 1
            if gap_sec > 0:
                sleep(gap_sec)
            closes[con_id] = ({_day(b['time']): float(b['close'])
                               for b in got or ()
                               if b.get('close') is not None
                               and _day(b['time']) < today},
                              None if got else source)
        return closes[con_id]

    rows = []
    for n, spread in enumerate(spreads):
        say(f'{spread["name"]} ({n + 1} of {len(spreads)})')
        con_a, con_b, why = contracts_for(spread, months_of)
        if why:
            rows.append(_unscored(spread, why))
            continue
        (got_a, why_a), (got_b, why_b) = closes_of(con_a), closes_of(con_b)
        if not got_a or not got_b:
            bad, reason = ((con_a, why_a) if not got_a else (con_b, why_b))
            rows.append(_unscored(spread, f'{bad.get("local_symbol")}: '
                                          f'{reason or "no daily bars"}',
                                  con_a, con_b))
            continue
        rows.append(score(spread, con_a, con_b, got_a, got_b, fee=fee))
    return {'ok': True, 'rows': rank(rows), 'at': float(now),
            'asked': asked, 'say': SAY,
            'rules': {'entry_z': ENTRY_Z, 'exit_z': EXIT_Z,
                      'stop_z': STOP_Z, 'max_hold': MAX_HOLD,
                      'fit_days': FIT_DAYS, 'band_days': BAND_DAYS,
                      'min_trades': MIN_TRADES,
                      'min_multiple': MIN_MULTIPLE}}


def fresh(result, before):
    """The stretched candidates of `result` that were not stretched
    candidates (on the same side) in `before`: what is NEW, said once."""
    def hot(res):
        return {(r['key'], r.get('side')) for r in (res or {}).get('rows')
                or () if r.get('candidate') and r.get('stretched')}
    old = hot(before)
    return [{'key': r['key'], 'name': r['name'], 'side': r['side'],
             'z': r['z'], 'pct': r.get('pct'),
             'a': (r.get('a') or {}).get('local_symbol'),
             'b': (r.get('b') or {}).get('local_symbol'),
             'ratio': (r.get('ratio') or {}).get('label'),
             'net': (r.get('replay') or {}).get('net'),
             'trades': (r.get('replay') or {}).get('trades'),
             'wins': (r.get('replay') or {}).get('wins')}
            for r in (result or {}).get('rows') or ()
            if r.get('candidate') and r.get('stretched')
            and (r['key'], r.get('side')) not in old]


def _call(lock, fn, *args):
    if lock is None:
        return fn(*args)
    with lock:
        return fn(*args)


def _unscored(spread, why, con_a=None, con_b=None):
    return {'key': spread['key'], 'name': spread['name'],
            'kind': spread['kind'], 'group': spread['group'],
            'a': _leg(con_a or {}), 'b': _leg(con_b or {}), 'days': 0,
            'z': None, 'candidate': False, 'stretched': False,
            'replay': None, 'note': why}
