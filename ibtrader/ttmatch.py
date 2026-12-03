"""An IBKR contract, as TT names the same contract.

Stage 1 of TT prices: IBKR still picks every contract (its conId is the
saved key); TT is asked for the SAME contract by market, product and
month, and the match is shown on the screen beside it - never guessed
silently. A contract with no TT twin says why, in words.

    IBKR  CLG7  NYMEX  class CL  month 202702
    TT    market CME  product CL  alias 'CL Feb27'
"""

#: IBKR's exchange -> TT's market. CME Group's four exchanges are one
#: market in TT; ICE's are two.
MARKETS = {
    'NYMEX': 'CME', 'COMEX': 'CME', 'CBOT': 'CME', 'CME': 'CME',
    'GLOBEX': 'CME', 'ECBOT': 'CME',
    'NYBOT': 'ICE',                       # ICE Futures U.S.
    'IPE': 'ICE_L',                       # ICE Futures Europe
}

#: IBKR's product code -> TT's, where they differ.
PRODUCTS = {
    ('ICE_L', 'COIL'): 'BRN',             # ICE Brent
}

#: Exchanges with no TT twin, and why.
NO_TWIN = {
    'LMEOTC': "IBKR's own OTC copy of the LME - the LME's book in TT is a "
              "different contract",
}

MONTHS = ('Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep',
          'Oct', 'Nov', 'Dec')
CODES = 'FGHJKMNQUVXZ'


def contract_month(meta):
    """'YYYYMM' of the contract IBKR described, or None.

    IBKR's own contractMonth first. Without it, the local symbol's month
    letter and year digit (CLG7), the decade taken from the last trade
    date - which can fall in the month BEFORE (CLG7 last trades in
    January), never years away."""
    meta = meta or {}
    month = str(meta.get('contract_month') or '')
    if len(month) >= 6 and month[:6].isdigit():
        return month[:6]
    local = str(meta.get('local_symbol') or '').strip().upper()
    last = str(meta.get('last_trade_date') or '')
    if len(local) < 3 or local[-2] not in CODES or not local[-1].isdigit() \
            or not last[:4].isdigit():
        return None
    digit = int(local[-1])
    base = int(last[:4]) - 1
    for year in range(base, base + 11):
        if year % 10 == digit:
            return f'{year}{CODES.index(local[-2]) + 1:02d}'
    return None


def tt_request(meta):
    """The TT lookup for an IBKR contract: {'market', 'product', 'type',
    'alias', 'month'} - or {'error': why} in words."""
    meta = meta or {}
    exchange = str(meta.get('exchange') or '').upper()
    if exchange in NO_TWIN:
        return {'error': NO_TWIN[exchange]}
    market = MARKETS.get(exchange)
    if market is None:
        return {'error': f'no TT market is known for IBKR exchange '
                         f'{exchange or "-"}'}
    product = str(meta.get('trading_class') or meta.get('symbol') or '')
    product = product.upper()
    if not product:
        return {'error': 'IBKR gave no trading class for this contract'}
    product = PRODUCTS.get((market, product), product)
    month = contract_month(meta)
    if month is None:
        return {'error': 'IBKR gave no contract month for this contract'}
    alias = f'{product} {MONTHS[int(month[4:6]) - 1]}{month[2:4]}'
    return {'market': market, 'product': product, 'type': 'FUT',
            'alias': alias, 'month': month}
