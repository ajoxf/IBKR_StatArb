"""Margin, as the BROKER (Orient) charges it - entered by the trader.

There is no broker account behind this desk, so no margin is read from
anywhere: every figure here is one the trader typed from Orient's (or
CME's) numbers, with where it came from and when it was checked.

CME charges far less for a RECOGNISED spread than for its two legs held
apart, and this desk prices its take-profit and stop as a percentage of
margin (W3's rule) - so a pair margined as two outrights would get
targets several times too wide. Every pair therefore has a BASIS:

- **OUTRIGHT** - the sum of both legs' outright margins. No benefit.
- **SPREAD_RATE** - one margin per spread unit, as the broker quotes a
  calendar ("CL Feb-Mar: $X a spread"). It applies to the ratio it was
  quoted for (1:1 for a calendar); a pair traded at another ratio falls
  back to OUTRIGHT and says why.
- **CREDIT_PCT** - CME's inter-commodity credit, a percentage off the two
  outright margins: `(margin A x qty A + margin B x qty B) x (1 - credit%)`.

**No margin entered = no levels.** `price` answers None with the reason,
and a TP / SL "% of margin" is then not drawn - never read as zero.
"""

import datetime

OUTRIGHT = 'OUTRIGHT'
SPREAD_RATE = 'SPREAD_RATE'
CREDIT_PCT = 'CREDIT_PCT'
BASES = (OUTRIGHT, SPREAD_RATE, CREDIT_PCT)

#: Where a figure came from. 'default' is the desk's starting table and
#: is ALWAYS shown as "check with Orient" until the trader confirms it.
SOURCES = ('Orient', 'CME', 'IBKR', 'default')

#: After this many days a figure is called old on the screen.
STALE_DAYS = 30


def _num(value):
    try:
        value = float(value)
    except (TypeError, ValueError):
        return None
    return value if value >= 0 else None


def clean(raw):
    """A pair's margin block, cleaned: blanks are None, never 0."""
    raw = dict(raw or {})
    out = {}
    for leg in ('a', 'b'):
        legs = dict(raw.get(leg) or {})
        out[leg] = {'initial': _num(legs.get('initial')),
                    'maintenance': _num(legs.get('maintenance'))}
    basis = str(raw.get('basis') or OUTRIGHT).upper()
    out['basis'] = basis if basis in BASES else OUTRIGHT
    out['spread_rate'] = _num(raw.get('spread_rate'))
    credit = _num(raw.get('credit_pct'))
    out['credit_pct'] = credit if credit is None or credit < 100 else None
    ratio = raw.get('ratio') or (1, 1)
    try:
        ratio = [int(ratio[0]), int(ratio[1])]
        if ratio[0] <= 0 or ratio[1] <= 0:
            raise ValueError
    except (TypeError, ValueError, IndexError):
        ratio = [1, 1]
    out['ratio'] = ratio
    source = raw.get('source')
    out['source'] = source if source in SOURCES else None
    out['checked'] = raw.get('checked') or None
    out['confirmed'] = bool(raw.get('confirmed'))
    return out


def age_days(checked, today=None):
    if not checked:
        return None
    try:
        when = datetime.date.fromisoformat(str(checked)[:10])
    except ValueError:
        return None
    today = today or datetime.date.today()
    return (today - when).days


def price(pair, lots_a=None, lots_b=None, today=None, stale_days=None):
    """What one Qty (or the given contracts) ties up, and on what basis.

    Returns a dict that always carries `money` (None when it cannot be
    priced), `note` (why), the outright figure, the spread figure, the
    benefit in money and %, the basis actually used, its source and age.
    """
    block = clean(getattr(pair, 'margin', None))
    lots_a = float(pair.clip_lots_a if lots_a is None else lots_a)
    lots_b = float(pair.clip_lots_b if lots_b is None else lots_b)
    initial_a = block['a']['initial']
    initial_b = block['b']['initial']
    outright = None
    if initial_a is not None and initial_b is not None:
        outright = initial_a * lots_a + initial_b * lots_b
    basis = block['basis']
    used = basis
    spread = None
    note = None
    if basis == SPREAD_RATE:
        ratio_a, ratio_b = block['ratio']
        units = lots_a / ratio_a if ratio_a else None
        if block['spread_rate'] is None:
            # Priced as Outright until Orient's rate is entered: the
            # larger margin, so a level is never nearer than it should
            # be - and never a level priced off nothing.
            used = OUTRIGHT
            note = ('the spread rate is not entered — priced as Outright '
                    '(no spread benefit) until you enter Orient\'s rate')
        elif units is None or abs(units - round(units)) > 1e-9 or \
                abs(lots_b - units * ratio_b) > 1e-9:
            used = OUTRIGHT
            note = (f'the spread rate is quoted for {ratio_a}:{ratio_b} and '
                    f'this pair trades {lots_a:g}:{lots_b:g} — priced as '
                    f'Outright')
        else:
            spread = block['spread_rate'] * units
    elif basis == CREDIT_PCT:
        if block['credit_pct'] is None:
            used = OUTRIGHT
            note = ('the credit % is not entered — priced as Outright (no '
                    'credit) until you enter Orient\'s %')
        elif outright is not None:
            spread = outright * (1.0 - block['credit_pct'] / 100.0)
    if used == OUTRIGHT:
        money = outright
    else:
        money = spread
    if money is None and note is None:
        missing = [leg.upper() for leg, value in
                   (('a', initial_a), ('b', initial_b)) if value is None]
        note = ('no margin entered for leg ' + ' and '.join(missing) +
                ' — enter Orient\'s figure; the levels cannot be priced'
                if missing else 'the margin cannot be priced')
    benefit = None
    benefit_pct = None
    if outright and money is not None and used != OUTRIGHT:
        benefit = outright - money
        benefit_pct = benefit / outright * 100.0
    age = age_days(block['checked'], today)
    limit = STALE_DAYS if stale_days is None else stale_days
    return {
        'money': money,
        'source': block['source'] or ('default' if not block['confirmed']
                                      else None),
        'basis': basis, 'basis_used': used,
        'outright': outright, 'spread': spread,
        'benefit': benefit, 'benefit_pct': benefit_pct,
        'checked': block['checked'], 'age_days': age,
        'stale': bool(age is not None and age > limit),
        'confirmed': block['confirmed'],
        'check_with_orient': not block['confirmed'],
        'note': note,
        'maintenance': (None if block['a']['maintenance'] is None or
                        block['b']['maintenance'] is None else
                        block['a']['maintenance'] * lots_a
                        + block['b']['maintenance'] * lots_b),
    }
