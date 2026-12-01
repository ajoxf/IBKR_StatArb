"""Contract arithmetic: what a futures contract's numbers MEAN.

IBKR describes a future with `multiplier`, `minTick` and
`priceMagnifier`. Some contracts quote in dollars (GC at 2650.10), some
in cents (ZC at 452.25 cents a bushel), and the magnifier says which:
money per one point of the quoted price is `multiplier / priceMagnifier`.

    GC  multiplier 100,  magnifier 1,   tick 0.10  -> $10.00 a tick
    CL  multiplier 1000, magnifier 1,   tick 0.01  -> $10.00 a tick
    ZC  multiplier 5000, magnifier 100, tick 0.25  -> $12.50 a tick

`point_value` is the number every spread-to-money conversion on this
desk uses as a leg's contract size (W3's `contract_size`, the C in
`L_B = L_A x C_A / (beta x C_B)`). Unknown is None, never a guess: a leg
whose multiplier or tick is unknown records nothing.
"""


def _num(value):
    try:
        value = float(value)
    except (TypeError, ValueError):
        return None
    return value if value > 0 else None


def point_value(multiplier, price_magnifier=1):
    """Money per one point of the QUOTED price, or None."""
    multiplier = _num(multiplier)
    magnifier = _num(price_magnifier) or 1.0
    if multiplier is None:
        return None
    return multiplier / magnifier


def tick_value(min_tick, multiplier, price_magnifier=1):
    """Money per one tick, or None: `minTick x multiplier / magnifier`."""
    tick = _num(min_tick)
    per_point = point_value(multiplier, price_magnifier)
    if tick is None or per_point is None:
        return None
    return round(tick * per_point, 10)


def describe_tick(min_tick, multiplier, price_magnifier=1, currency='USD'):
    """'0.10 = $10.00' - the line the trader checks at a glance."""
    money = tick_value(min_tick, multiplier, price_magnifier)
    if money is None or _num(min_tick) is None:
        return '—'
    sign = '$' if str(currency or 'USD').upper() == 'USD' else \
        f'{currency} '
    unit = '¢' if (_num(price_magnifier) or 1.0) == 100 else ''
    return f'{float(min_tick):g}{unit} = {sign}{money:,.2f}'


def multiplier_ratio(meta_a, meta_b):
    """How many times bigger one leg's point value is than the other's
    (>= 1), or None. A micro hedging a full-size leg shows 10."""
    a = (meta_a or {}).get('contract_size')
    b = (meta_b or {}).get('contract_size')
    if not a or not b:
        return None
    big, small = max(a, b), min(a, b)
    return big / small


MONTHS = 'FGHJKMNQUVXZ'
MONTH_NAMES = ('Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug',
               'Sep', 'Oct', 'Nov', 'Dec')


def month_label(last_trade_date, contract_month=None):
    """'Feb27' for a contract month, from IBKR's contract month
    (YYYYMM) or, failing that, its last trade date."""
    raw = str(contract_month or last_trade_date or '')
    if len(raw) < 6 or not raw[:6].isdigit():
        return None
    year, month = raw[2:4], int(raw[4:6])
    if not 1 <= month <= 12:
        return None
    return f'{MONTH_NAMES[month - 1]}{year}'


def expiry_epoch(last_trade_date):
    """IBKR's last trade date (YYYYMMDD, maybe with a time) as epoch
    seconds at 00:00 UTC of that day, or None."""
    import datetime
    raw = str(last_trade_date or '').strip()[:8]
    if len(raw) != 8 or not raw.isdigit():
        return None
    try:
        day = datetime.date(int(raw[:4]), int(raw[4:6]), int(raw[6:8]))
    except ValueError:
        return None
    return int(datetime.datetime(day.year, day.month, day.day,
                                 tzinfo=datetime.timezone.utc).timestamp())


def days_left(last_trade_date, today=None):
    """Whole days from today to the last trade date, or None."""
    import datetime
    stamp = expiry_epoch(last_trade_date)
    if stamp is None:
        return None
    day = datetime.datetime.fromtimestamp(stamp,
                                          datetime.timezone.utc).date()
    today = today or datetime.date.today()
    return (day - today).days


#: A leg quoted in other units than it trades in: `conId*k` reads the
#: contract's prices x k (HO in $/gal x 42 = $/bbl) and its contract size
#: / k, so price x size - the money - is unchanged. Used for a spread
#: quoted the way the market quotes it: the crack 42 x HO - CL in $/bbl.
SCALE_MARK = '*'


def split_symbol(symbol):
    """'600696482*42' -> ('600696482', 42.0); '600696482' -> (.., 1.0)."""
    text = str(symbol)
    if SCALE_MARK not in text:
        return text, 1.0
    raw, _, scale = text.partition(SCALE_MARK)
    try:
        value = float(scale)
    except ValueError:
        return raw, 1.0
    return raw, (value if value > 0 else 1.0)


def quote_scale(symbol):
    return split_symbol(symbol)[1]


def scaled_report(report_row, scale):
    """A symbol report in the quoted units: prices x scale, size / scale.
    tick_value (money per tick) is unchanged."""
    if not report_row or scale == 1.0:
        return report_row
    row = dict(report_row)
    for key in ('bid', 'ask', 'point', 'tick_size'):
        if row.get(key) is not None:
            row[key] = float(row[key]) * scale
    if row.get('contract_size') is not None:
        row['contract_size'] = float(row['contract_size']) / scale
    row['quote_scale'] = scale
    return row


def report(contract, bid=None, ask=None):
    """A feed's `symbol_report` for one contract dict: the facts the
    coordinator's `_meta_from_report` reads, with IBKR's own fields
    beside them. A contract whose multiplier or tick is unknown is still
    FOUND - and its contract_size / tick_size are None, so nothing can be
    recorded on it and the screen says which is missing."""
    contract = contract or {}
    if not contract:
        return {'found': False, 'error': 'IBKR does not know this contract'}
    per_point = point_value(contract.get('multiplier'),
                            contract.get('price_magnifier') or 1)
    tick = _num(contract.get('min_tick'))
    label = contract.get('local_symbol') or contract.get('symbol')
    return {
        'symbol': str(contract.get('con_id')), 'found': True,
        'description': (f"{label} {contract.get('exchange') or ''} "
                        f"{month_label(contract.get('last_trade_date'), contract.get('contract_month')) or ''}"
                        ).strip(),
        'visible': True, 'bid': bid, 'ask': ask,
        'digits': None, 'point': tick, 'tick_size': tick,
        'tick_value': tick_value(tick, contract.get('multiplier'),
                                 contract.get('price_magnifier') or 1),
        'contract_size': per_point,
        'multiplier': _num(contract.get('multiplier')),
        'price_magnifier': _num(contract.get('price_magnifier')) or 1.0,
        # Futures trade in WHOLE contracts.
        'volume_min': 1.0, 'volume_max': 10000.0, 'volume_step': 1.0,
        'currency': contract.get('currency'),
        'trade_allowed': True,
        'expiry': expiry_epoch(contract.get('last_trade_date')),
        'last_trade_date': contract.get('last_trade_date'),
        'con_id': contract.get('con_id'),
        'local_symbol': contract.get('local_symbol'),
        'trading_class': contract.get('trading_class'),
        'exchange': contract.get('exchange'),
        'hours': contract.get('hours'),
        'liquid_hours': contract.get('liquid_hours'),
        'time_zone': contract.get('time_zone'),
        'swap_long': None, 'swap_short': None, 'swap_mode': None,
        'swap_rollover3days': None,
    }
