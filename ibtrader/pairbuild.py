"""The Pair check: everything about two contracts BEFORE they become a
pair, read from IBKR - and the reasons saving is refused.

A wrong contract does not fail loudly. It quietly prices the wrong
thing, and every signal after it is wrong. So before a pair exists the
trader sees, for each leg: conId, local symbol, exchange, trading class,
multiplier, tick and tick value, currency, hours and expiry; whether
IBKR is streaming it (LIVE, or REFUSED in IBKR's words); the two legs'
hours overlap; beta from history with correlation, half-life and the
Engle-Granger p-value; whole-contract ratios; and whether one sigma of
the spread clears the round trip.

Saving is refused, with the reason, while any check that PRICES the pair
fails: multiplier, tick, currency, market data, hours.
"""

import time

from . import catalogue, contracts, hours as hours_module, pairstats

#: The checks that price the pair: any one failing refuses the save.
PRICING = ('multiplier', 'tick', 'currency', 'market data', 'hours')


def _leg(report, state, today=None):
    meta = {
        'con_id': report.get('con_id'),
        'local_symbol': report.get('local_symbol'),
        'exchange': report.get('exchange'),
        'trading_class': report.get('trading_class'),
        'multiplier': report.get('multiplier'),
        'price_magnifier': report.get('price_magnifier'),
        'contract_size': report.get('contract_size'),
        'tick_size': report.get('tick_size'),
        'tick_value': report.get('tick_value'),
        'tick_words': contracts.describe_tick(
            report.get('tick_size'), report.get('multiplier'),
            report.get('price_magnifier') or 1, report.get('currency')),
        'currency': report.get('currency'),
        'last_trade_date': report.get('last_trade_date'),
        'days_left': contracts.days_left(report.get('last_trade_date'),
                                         today),
        'month': contracts.month_label(report.get('last_trade_date')),
        'hours': report.get('hours'),
        'time_zone': report.get('time_zone'),
        'bid': report.get('bid'), 'ask': report.get('ask'),
        'feed': state,
    }
    return meta


def _wait_for_prices(leg, symbol, seconds):
    end = time.time() + seconds
    while True:
        tick = leg.tick(symbol)
        state = leg.feed_state(symbol) or {}
        if tick or state.get('state') in ('REFUSED', 'NO_SUCH_CONTRACT',
                                          'NO_SESSION', 'EMPTY'):
            return tick, state
        if time.time() >= end:
            return tick, state
        time.sleep(0.1)


def _code(trading_class):
    """The catalogue's code for an IBKR trading class (COIL -> BRN)."""
    row = catalogue.product(trading_class or '')
    return row['code'] if row else str(trading_class or '').upper()


def check(leg, con_a, con_b, window_days=30, bar_min=15, cap=5,
          fee_a=None, fee_b=None, lots_a=None, lots_b=None, today=None,
          wait_sec=3.0, history=True):
    """The Pair check for leg A = `con_a`, leg B = `con_b` (IBKR conIds),
    on one price leg (the IBKR connection)."""
    out = {'checks': [], 'refusals': [], 'legs': {}, 'ok': False}
    reports = {}
    for side, con in (('a', con_a), ('b', con_b)):
        report = leg.symbol_report(str(con))
        if not report.get('found'):
            out['refusals'].append(f"leg {side.upper()}: "
                                   f"{report.get('error')}")
            continue
        tick, state = _wait_for_prices(leg, str(con), wait_sec)
        if tick:
            report = dict(report, bid=tick.get('bid'), ask=tick.get('ask'))
        reports[side] = report
        out['legs'][side] = _leg(report, state, today)
    if len(reports) < 2:
        return out
    a, b = out['legs']['a'], out['legs']['b']

    def add(name, status, message):
        out['checks'].append({'name': name, 'status': status,
                              'message': message})
        if status == 'FAIL' and name in PRICING:
            out['refusals'].append(message)

    # -- what prices it ----------------------------------------------------
    for side, meta in (('A', a), ('B', b)):
        if not meta['contract_size']:
            add('multiplier', 'FAIL', f'leg {side}: IBKR gave no multiplier '
                                      f'- it cannot be priced')
        if not meta['tick_size']:
            add('tick', 'FAIL', f'leg {side}: IBKR gave no tick size - it '
                                f'cannot be priced')
        if not meta['currency']:
            add('currency', 'FAIL', f'leg {side}: IBKR gave no currency')
        state = (meta['feed'] or {}).get('state')
        if state == 'LIVE':
            add('market data', 'PASS', f"leg {side} {meta['local_symbol']}: "
                                       f"LIVE")
        elif state in ('REFUSED', 'NO_SUCH_CONTRACT', 'NO_SESSION'):
            add('market data', 'FAIL', f"leg {side} {meta['local_symbol']}: "
                                       f"{meta['feed'].get('text')}")
        else:
            add('market data', 'WARN',
                f"leg {side} {meta['local_symbol']}: "
                f"{(meta['feed'] or {}).get('text') or 'no price yet'}")
    if a['currency'] and b['currency'] and a['currency'] != b['currency']:
        add('currency', 'FAIL',
            f"the legs are in {a['currency']} and {b['currency']} - this "
            f"pair cannot be priced; nothing is converted silently")
    elif a['currency'] and b['currency']:
        add('currency', 'PASS', f"both legs in {a['currency']}")
    ratio = contracts.multiplier_ratio(a, b)
    micro = catalogue.micro_against_full(a['trading_class'],
                                         b['trading_class'])
    if micro is not None:
        add('size', 'WARN',
            f"{ratio:g}x multiplier difference: {micro[0]} is the MICRO of "
            f"{micro[1]} (leg A {a['local_symbol']} "
            f"{a['contract_size']:g} a point, leg B {b['local_symbol']} "
            f"{b['contract_size']:g}). Sized lot for lot it is mis-hedged "
            f"{ratio:g} times over - the ratios below account for it.")
    out['multiplier_ratio'] = ratio
    out['micro'] = micro

    # -- hours ---------------------------------------------------------------
    pair_hours = hours_module.pair_hours(a, b)
    out['hours'] = {k: v for k, v in pair_hours.items() if k != 'overlap'}
    if pair_hours.get('known') and not pair_hours.get('any'):
        add('hours', 'FAIL', 'the two legs never trade at the same time - '
                             'a pair needs both to be open')
    elif pair_hours.get('known'):
        add('hours', 'PASS', f"quoted while both trade: "
                             f"{pair_hours['text']}")
    else:
        add('hours', 'WARN', pair_hours.get('text'))

    # -- expiries --------------------------------------------------------------
    if a['last_trade_date'] and b['last_trade_date']:
        first = 'a' if str(a['last_trade_date']) <= str(b['last_trade_date']) \
            else 'b'
        out['earlier_expiry'] = first.upper()
        meta = out['legs'][first]
        add('expiry', 'INFO', f"leg {first.upper()} {meta['local_symbol']} "
                              f"expires first: last trade "
                              f"{meta['last_trade_date']} "
                              f"({meta['days_left']} days)")

    # -- calendar? --------------------------------------------------------------
    calendar = bool(a['trading_class'] and
                    a['trading_class'] == b['trading_class'])
    out['calendar'] = calendar
    if calendar:
        # CME's convention is FRONT minus BACK; the spread here is B - A,
        # so the front month belongs on leg B.
        front_is_b = str(b['last_trade_date']) <= str(a['last_trade_date'])
        out['calendar_sign'] = ('front minus back' if front_is_b else
                                'back minus front - swap the legs to match '
                                'CME (front minus back)')
        out['swap_for_cme'] = not front_is_b

    # -- history ------------------------------------------------------------------
    bars_per_day = 23 * 60 / float(bar_min)
    count = int(window_days * bars_per_day * 5 / 7) + 10
    # SAVING re-checks what can refuse a pair (contracts, market data,
    # hours, currency) - not the history, which refuses nothing and took
    # over a minute on a live Gateway while the Save button said nothing.
    history_a = leg.rates(str(con_a), bar_min, count) if history else None
    history_b = leg.rates(str(con_b), bar_min, count) if history else None
    stats = pairstats.regress(history_a or [], history_b or [],
                              bars_per_day=bars_per_day)
    out['stats'] = stats
    out['history'] = {'days': window_days, 'bar_min': bar_min,
                      'bars_a': len(history_a or []),
                      'bars_b': len(history_b or [])}
    beta = 1.0 if calendar else stats.get('beta')
    out['beta_history'] = stats.get('beta')
    out['beta_suggested'] = beta
    out['ratios'] = pairstats.ratios(
        beta, a['contract_size'], b['contract_size'], cap=cap,
        a_sigma_day=stats.get('a_sigma_day')) if beta else []
    if calendar:
        one = [r for r in out['ratios'] if (r['lots_a'], r['lots_b']) == (1, 1)]
        out['ratios'] = one + [r for r in out['ratios'] if r not in one]
    # A spread the market defines (the crack: +42 HO - 1 CL, 1 : 1): its
    # ratio is offered FIRST and picked, marked as the market's - the
    # history's best fit stays in the list beside it. Which leg the
    # market BUYS belongs on B; picked the other way round the desk would
    # read the spread with its sign flipped, and says so.
    market = catalogue.recognised_spread(a['trading_class'] or '',
                                         b['trading_class'] or '') or {}
    if market.get('ratio'):
        want_b, want_a = market['ratio']
        flipped = bool(market.get('leg_b')) and \
            _code(b['trading_class']) != market['leg_b']
        if flipped:
            want_b, want_a = want_a, want_b
        out['market'] = {
            'name': market.get('market_name'), 'flipped': flipped,
            'say': (f"picked the other way round: this reads "
                    f"-({market.get('market_name')}). Swap the legs so "
                    f"buying the spread buys {market['leg_b']}"
                    if flipped else market.get('market_name'))}
        same = [r for r in out['ratios']
                if (r['lots_b'], r['lots_a']) == (want_b, want_a)]
        if not same and a['contract_size'] and b['contract_size']:
            eff = pairstats.effective_beta(want_a, want_b,
                                           a['contract_size'],
                                           b['contract_size'])
            same = [{'lots_a': want_a, 'lots_b': want_b,
                     'label': f'{want_b} : {want_a}',
                     'effective_beta': eff,
                     'error': (abs(eff / beta - 1) if beta else None),
                     'hedge_error_money': None}]
        for row in same:
            row['market'] = True
        out['ratios'] = same + [r for r in out['ratios'] if r not in same]
    chosen = None
    if lots_a and lots_b:
        eff = pairstats.effective_beta(lots_a, lots_b, a['contract_size'],
                                       b['contract_size'])
        chosen = {'lots_a': lots_a, 'lots_b': lots_b,
                  'label': f'{lots_b} : {lots_a}', 'effective_beta': eff}
    elif out['ratios']:
        chosen = out['ratios'][0]
    out['chosen'] = chosen

    # -- worth it? ---------------------------------------------------------------
    if chosen:
        width_a = (a['ask'] - a['bid']) if a['ask'] and a['bid'] else None
        width_b = (b['ask'] - b['bid']) if b['ask'] and b['bid'] else None
        trip = pairstats.round_trip(width_a, width_b, chosen['lots_a'],
                                    chosen['lots_b'], a['contract_size'],
                                    b['contract_size'], fee_a, fee_b)
        k = chosen['lots_b'] * (b['contract_size'] or 0)
        sigma = stats.get('spread_sigma')
        if beta and chosen.get('effective_beta') and \
                history_a and history_b:
            # The sigma of the spread the account will actually hold.
            times, xa, xb = pairstats.align(history_a, history_b)
            series = [y - chosen['effective_beta'] * x
                      for x, y in zip(xa, xb)]
            sigma = pairstats._std(series)
        out['worth'] = pairstats.worth(sigma, k, trip)
    else:
        out['worth'] = None

    # -- recognised spread (margin) -----------------------------------------------
    out['recognised'] = catalogue.recognised_spread(
        a['trading_class'] or '', b['trading_class'] or '')
    # How the market QUOTES it (the crack: 42 x HO - CL, $/bbl): a scale
    # per leg, offered; the trader can change it before saving.
    scales = (out['recognised'] or {}).get('quote_scale') or {}
    out['quote_scale'] = {
        'a': float(scales.get(_code(a['trading_class']), 1.0)),
        'b': float(scales.get(_code(b['trading_class']), 1.0)),
        'unit': (out['recognised'] or {}).get('quote_unit')}
    out['ok'] = not out['refusals']
    return out


def liquid_month(rows):
    """The index of the month to mark as the liquid one: the most open
    interest, else the most volume, else the first ACTIVE month."""
    def number(value):
        try:
            return float(value)
        except (TypeError, ValueError):
            return None
    for field in ('open_interest', 'volume'):
        values = [(number(r.get(field)), i) for i, r in enumerate(rows)]
        values = [v for v in values if v[0] is not None and v[0] > 0]
        if values:
            return max(values)[1]
    for i, row in enumerate(rows):
        product = catalogue.product(row.get('trading_class')
                                    or row.get('symbol'))
        month = str(row.get('contract_month') or '')[4:6]
        if product and month.isdigit() and catalogue.active_month(
                catalogue.MONTH_CODES[int(month) - 1], product):
            return i
    return 0 if rows else None


def scaled_symbol(con_id, scale):
    scale = float(scale or 1.0)
    return str(con_id) if scale == 1.0 else f'{con_id}*{scale:g}'


def quoted_name(a, b, scale_a, scale_b, unit=None):
    """'42 x HOF7 - CLF7 ($/bbl)' for a scaled pair, 'HOF7 / CLF7' else."""
    if scale_a == 1.0 and scale_b == 1.0:
        return f"{b['local_symbol']} / {a['local_symbol']}"
    def part(scale, row):
        return (row['local_symbol'] if scale == 1.0
                else f"{scale:g} x {row['local_symbol']}")
    return (f"{part(scale_b, b)} - {part(scale_a, a)}"
            + (f' ({unit})' if unit else ''))


def pair_config(result, name=None, account='ibkr', lots_a=None, lots_b=None,
                margin=None, scale_a=1.0, scale_b=1.0):
    """The pair as it is SAVED, from a passing check and the ratio the
    trader picked: beta is that ratio's EFFECTIVE beta - never a
    fractional beta the account cannot trade. (None, why) when the check
    refuses the save."""
    if result.get('refusals'):
        return None, 'cannot be saved: ' + '; '.join(result['refusals'])
    a, b = result['legs']['a'], result['legs']['b']
    if lots_a and lots_b:
        lots_a, lots_b = int(lots_a), int(lots_b)
    elif result.get('chosen'):
        lots_a = result['chosen']['lots_a']
        lots_b = result['chosen']['lots_b']
    else:
        return None, 'pick a whole-contract ratio first'
    if lots_a < 1 or lots_b < 1:
        return None, 'a ratio is whole contracts, at least 1 on each leg'
    beta = pairstats.effective_beta(lots_a, lots_b, a['contract_size'],
                                    b['contract_size'])
    calendar = result.get('calendar')
    tick_a, tick_b = a['tick_size'] or 0, b['tick_size'] or 0
    increment = max(tick_b, beta * tick_a) if beta else None
    # QUOTED units: leg A read x s_a, leg B x s_b. The spread is then
    # s_b x (B - beta A) = (s_b B) - (beta s_b / s_a)(s_a A): beta and
    # the increment are carried over, the money is unchanged.
    scale_a = float(scale_a or 1.0)
    scale_b = float(scale_b or 1.0)
    if scale_a <= 0 or scale_b <= 0:
        return None, 'a quote scale is a number above 0'
    beta = beta * scale_b / scale_a
    if increment is not None:
        increment = increment * scale_b
    symbol_a = scaled_symbol(a['con_id'], scale_a)
    symbol_b = scaled_symbol(b['con_id'], scale_b)
    key = f"{symbol_a}|{symbol_b}"
    recognised = result.get('recognised') or {}
    block = dict(margin or {})
    block.setdefault('basis', recognised.get('basis') or 'OUTRIGHT')
    # A spread rate is quoted for one calendar unit, 1 : 1.
    block.setdefault('ratio', [1, 1])
    return {
        'key': key,
        'name': name or quoted_name(a, b, scale_a, scale_b,
                                    (result.get('quote_scale') or {})
                                    .get('unit')),
        'leg_a': {'account': account, 'symbol': symbol_a},
        'leg_b': {'account': account, 'symbol': symbol_b},
        'pair_type': 'FUTURE_FUTURE' if calendar else 'RELATED',
        'hedge_ratio': beta, 'hedge_ratio_for': key,
        'clip_lots_a': float(lots_a), 'clip_lots_b': float(lots_b),
        'increment': increment, 'default_quantity': 1.0,
        'order_type': 'MARKET', 'enabled': True, 'rows': 30,
        'margin': block,
    }, None
