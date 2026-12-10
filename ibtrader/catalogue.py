"""The starting catalogue of CME Group futures this desk is likely to use.

It SEEDS a search and nothing more. Every contract a pair is built on is
read from IBKR (`reqContractDetails`): its conId, local symbol, trading
class, multiplier, tick and hours. Nothing here is treated as the truth
about a contract - an exchange listed here is only where the picker
asks IBKR first, and the picker shows what IBKR answered.

Traps this table exists to keep visible:

- **IBKR's symbol is not always CME's code.** Currency futures use the
  currency as the symbol (EUR) and CME's code (6E) is the TRADING
  CLASS. `ib_symbol` is what to ask IBKR for; `code` is what the trader
  knows it as.
- **Full size and micro share a root.** GC / MGC, SI / SIL, CL / MCL,
  ES / MES, NQ / MNQ differ by trading class and multiplier - a 10x
  difference if confused. They are separate rows here, and the saved key
  is always IBKR's conId.

`SPREADS` is the starting table of spreads CME recognises for a margin
benefit. EVERY entry is marked "check with Orient": the figure Orient
charges is the one that counts, and a default is never the broker's
number.
"""

#: Product groups, in the order the picker lists them.
GROUPS = ('Metals', 'Energy', 'Grains', 'Rates', 'Equity indices', 'FX',
          'Softs', 'Livestock')

#: code, ib_symbol, exchange (where to ask IBKR first), name, group,
#: active months (letters; None = every month), searchable words.
PRODUCTS = [
    # --- metals (COMEX, NYMEX for PL / PA) -------------------------------
    ('GC', 'GC', 'COMEX', 'Gold', 'Metals', 'GJMQVZ', 'gold xau'),
    ('MGC', 'MGC', 'COMEX', 'Micro Gold', 'Metals', 'GJMQVZ',
     'gold micro'),
    ('SI', 'SI', 'COMEX', 'Silver', 'Metals', 'HKNUZ', 'silver xag'),
    ('SIL', 'SIL', 'COMEX', 'Micro Silver (1,000 oz)', 'Metals', 'HKNUZ',
     'silver micro'),
    ('HG', 'HG', 'COMEX', 'Copper', 'Metals', 'HKNUZ', 'copper'),
    ('PL', 'PL', 'NYMEX', 'Platinum', 'Metals', 'FJNV', 'platinum'),
    ('PA', 'PA', 'NYMEX', 'Palladium', 'Metals', 'HMUZ', 'palladium'),
    # --- energy (NYMEX) --------------------------------------------------
    ('CL', 'CL', 'NYMEX', 'WTI Crude Oil', 'Energy', None,
     'crude oil wti'),
    ('MCL', 'MCL', 'NYMEX', 'Micro WTI Crude Oil', 'Energy', None,
     'crude oil wti micro'),
    ('BZ', 'BZ', 'NYMEX', 'Brent Crude Oil (NYMEX last day)', 'Energy',
     None, 'brent crude oil nymex'),
    # ICE Brent, the benchmark most desks trade in TT. IBKR calls it COIL
    # on exchange IPE (ICE Futures Europe), which needs IBKR's ICE
    # Futures Europe market-data subscription.
    ('BRN', 'COIL', 'IPE', 'Brent Crude Oil (ICE)', 'Energy', None,
     'brent crude oil ice ipe coil'),
    ('HO', 'HO', 'NYMEX', 'NY Harbor ULSD (heating oil)', 'Energy', None,
     'heating oil diesel ulsd'),
    ('RB', 'RB', 'NYMEX', 'RBOB Gasoline', 'Energy', None,
     'gasoline rbob'),
    ('NG', 'NG', 'NYMEX', 'Henry Hub Natural Gas', 'Energy', None,
     'natural gas natgas'),
    # --- grains (CBOT) ---------------------------------------------------
    ('ZC', 'ZC', 'CBOT', 'Corn', 'Grains', 'HKNUZ', 'corn'),
    ('ZW', 'ZW', 'CBOT', 'Chicago SRW Wheat', 'Grains', 'HKNUZ', 'wheat'),
    ('ZS', 'ZS', 'CBOT', 'Soybeans', 'Grains', 'FHKNQUX', 'soybeans soy'),
    ('ZM', 'ZM', 'CBOT', 'Soybean Meal', 'Grains', 'FHKNQUVZ',
     'soybean meal soy'),
    ('ZL', 'ZL', 'CBOT', 'Soybean Oil', 'Grains', 'FHKNQUVZ',
     'soybean oil soy'),
    # --- rates (CBOT) ----------------------------------------------------
    ('ZT', 'ZT', 'CBOT', '2-Year T-Note', 'Rates', 'HMUZ',
     'treasury 2y note'),
    ('ZF', 'ZF', 'CBOT', '5-Year T-Note', 'Rates', 'HMUZ',
     'treasury 5y note'),
    ('ZN', 'ZN', 'CBOT', '10-Year T-Note', 'Rates', 'HMUZ',
     'treasury 10y note'),
    ('ZB', 'ZB', 'CBOT', 'U.S. Treasury Bond', 'Rates', 'HMUZ',
     'treasury bond 30y'),
    # --- equity indices (CME; YM on CBOT) ---------------------------------
    ('ES', 'ES', 'CME', 'E-mini S&P 500', 'Equity indices', 'HMUZ',
     'sp500 s&p spx'),
    ('MES', 'MES', 'CME', 'Micro E-mini S&P 500', 'Equity indices', 'HMUZ',
     'sp500 s&p spx micro'),
    ('NQ', 'NQ', 'CME', 'E-mini Nasdaq-100', 'Equity indices', 'HMUZ',
     'nasdaq ndx'),
    ('MNQ', 'MNQ', 'CME', 'Micro E-mini Nasdaq-100', 'Equity indices',
     'HMUZ', 'nasdaq ndx micro'),
    ('RTY', 'RTY', 'CME', 'E-mini Russell 2000', 'Equity indices', 'HMUZ',
     'russell 2000'),
    ('YM', 'YM', 'CBOT', 'E-mini Dow ($5)', 'Equity indices', 'HMUZ',
     'dow jones djia'),
    # --- FX (CME): IBKR's symbol is the CURRENCY, CME's code the class ---
    ('6E', 'EUR', 'CME', 'Euro FX', 'FX', 'HMUZ', 'euro eur 6e'),
    ('6J', 'JPY', 'CME', 'Japanese Yen', 'FX', 'HMUZ', 'yen jpy 6j'),
    ('6B', 'GBP', 'CME', 'British Pound', 'FX', 'HMUZ',
     'pound sterling gbp 6b'),
    ('6A', 'AUD', 'CME', 'Australian Dollar', 'FX', 'HMUZ',
     'aussie aud 6a'),
    # --- softs: coffee (listed last, so earlier products keep their
    # places) ------------------------------------------------------------
    # ICE Futures US arabica, the real coffee market: physically
    # delivered, quoted in cents a pound. IBKR's exchange for ICE US is
    # NYBOT, and it needs IBKR's ICE Futures US market-data subscription.
    ('KC', 'KC', 'NYBOT', 'Coffee "C" arabica (ICE US)', 'Softs', 'HKNUZ',
     'coffee arabica ice nybot kc'),
    # NYMEX's cash-settled copy: settles on ICE's price, ends the day
    # before ICE's first notice day. Thinly traded - check TT's book.
    ('KT', 'KT', 'NYMEX', 'Coffee (NYMEX, cash-settled)', 'Softs', 'HKNUZ',
     'coffee arabica nymex kt cash'),
    # --- added later, so listed last (earlier products keep their
    # places) ------------------------------------------------------------
    # KC hard red winter wheat: the protein wheat, against Chicago's soft
    # red winter (ZW). On CBOT; IBKR's symbol is KE.
    ('KE', 'KE', 'CBOT', 'KC Hard Red Winter Wheat', 'Grains', 'HKNUZ',
     'wheat hrw kansas kc hard red winter protein'),
    # Livestock (CME), cents a pound. Feeder cattle and lean hogs are
    # CASH-SETTLED on CME's indices; live cattle is delivered.
    ('LE', 'LE', 'CME', 'Live Cattle', 'Livestock', 'GJMQVZ',
     'live cattle beef'),
    ('GF', 'GF', 'CME', 'Feeder Cattle (cash-settled)', 'Livestock',
     'FHJKQUVX', 'feeder cattle beef'),
    ('HE', 'HE', 'CME', 'Lean Hogs (cash-settled)', 'Livestock',
     'GJKMNQVZ', 'lean hogs pork pigs'),
    # Base metals beyond copper: COMEX aluminium, 25 t in $/t, and the
    # micro copper (2,500 lb - a tenth of HG).
    ('ALI', 'ALI', 'COMEX', 'Aluminum (COMEX)', 'Metals', None,
     'aluminum aluminium base metal'),
    ('MHG', 'MHG', 'COMEX', 'Micro Copper', 'Metals', 'HKNUZ',
     'copper micro base metal'),
    # LME base metals as IBKR offers them: IBKR's OWN OTC futures on the
    # LME price (exchange LMEOTC, IB UK the counterparty, not cleared,
    # never delivered), monthly to the 3rd Wednesday, USD a tonne. Their
    # bid / ask are IBKR's, NOT the LME book traded in TT - every entry
    # is checked against TT. Needs IBKR's LME market-data subscription.
    ('CA', 'CA', 'LMEOTC', 'LME Copper (IBKR OTC)', 'Metals', None,
     'copper lme london base metal'),
    ('AH', 'AH', 'LMEOTC', 'LME Aluminium (IBKR OTC)', 'Metals', None,
     'aluminium aluminum lme london base metal'),
    ('ZSLME', 'ZSLME', 'LMEOTC', 'LME Zinc (IBKR OTC)', 'Metals', None,
     'zinc lme london base metal'),
    ('PB', 'PB', 'LMEOTC', 'LME Lead (IBKR OTC)', 'Metals', None,
     'lead lme london base metal'),
    ('NI', 'NI', 'LMEOTC', 'LME Nickel (IBKR OTC)', 'Metals', None,
     'nickel lme london base metal'),
    ('SNLME', 'SNLME', 'LMEOTC', 'LME Tin (IBKR OTC)', 'Metals', None,
     'tin lme london base metal'),
    # Henry Hub gas, CASH-SETTLED on the NG contract's final settlement
    # (NG itself is delivered): never a delivery, whatever the date.
    # HH is the full 10,000 MMBtu, NN a quarter (2,500), MNG a tenth.
    ('HH', 'HH', 'NYMEX', 'Henry Hub Natural Gas (cash-settled)', 'Energy',
     None, 'natural gas natgas henry hub cash financial'),
    ('NN', 'NN', 'NYMEX', 'Henry Hub Natural Gas 2,500 (cash-settled)',
     'Energy', None, 'natural gas natgas henry hub cash financial'),
    ('MNG', 'MNG', 'NYMEX', 'Micro Henry Hub Natural Gas (cash-settled)',
     'Energy', None, 'natural gas natgas henry hub cash micro'),
    # --- added for the spread scanner (listed last, so earlier products
    # keep their places) ---------------------------------------------------
    # ICE Futures US softs (IBKR's exchange NYBOT; needs IBKR's ICE
    # Futures US market-data subscription), cents a pound except cocoa
    # ($ a tonne).
    ('SB', 'SB', 'NYBOT', 'Sugar No. 11 (ICE US)', 'Softs', 'HKNV',
     'sugar raw ice nybot sb'),
    ('CC', 'CC', 'NYBOT', 'Cocoa (ICE US)', 'Softs', 'HKNUZ',
     'cocoa ice nybot cc'),
    ('CT', 'CT', 'NYBOT', 'Cotton No. 2 (ICE US)', 'Softs', 'HKNVZ',
     'cotton ice nybot ct'),
    # ICE Futures Europe low sulphur gasoil, $ a tonne, and SGX iron ore
    # (62% Fe, $ a tonne). IBKR's SYMBOLS FOR THESE TWO ARE NOT CONFIRMED
    # here: the scanner and the picker show IBKR's own answer, and a
    # refusal says so in IBKR's words. Each needs its exchange's IBKR
    # market-data subscription.
    ('G', 'GOIL', 'IPE', 'Low Sulphur Gasoil (ICE)', 'Energy', None,
     'gasoil diesel ice ipe ulsd europe'),
    ('FEF', 'FEF', 'SGX', 'Iron Ore 62% Fe (SGX)', 'Metals', None,
     'iron ore sgx singapore steel'),
    # ICE Futures Europe robusta coffee, $ a tonne (10 t). IBKR's SYMBOL
    # AND EXCHANGE FOR IT ARE NOT CONFIRMED here: the scanner and the
    # picker show IBKR's own answer.
    ('RC', 'RC', 'ICEEUSOFT', 'Robusta Coffee (ICE Europe)', 'Softs',
     'FHKNUX', 'coffee robusta ice london europe'),
]

#: Spreads CME recognises for a margin benefit - a STARTING table. kind:
#: 'calendar' (intra-commodity spread rate) or 'inter' (SPAN credit %).
#: `credit_pct` / `rate` are None: the trader enters Orient's figure.
#: Every entry is "check with Orient" until confirmed.
SPREADS = [
    {'legs': ('GC', 'GC'), 'kind': 'calendar', 'basis': 'SPREAD_RATE'},
    {'legs': ('SI', 'SI'), 'kind': 'calendar', 'basis': 'SPREAD_RATE'},
    {'legs': ('CL', 'CL'), 'kind': 'calendar', 'basis': 'SPREAD_RATE'},
    {'legs': ('NG', 'NG'), 'kind': 'calendar', 'basis': 'SPREAD_RATE'},
    {'legs': ('HO', 'HO'), 'kind': 'calendar', 'basis': 'SPREAD_RATE'},
    {'legs': ('RB', 'RB'), 'kind': 'calendar', 'basis': 'SPREAD_RATE'},
    {'legs': ('BZ', 'BZ'), 'kind': 'calendar', 'basis': 'SPREAD_RATE'},
    {'legs': ('BRN', 'BRN'), 'kind': 'calendar', 'basis': 'SPREAD_RATE'},
    {'legs': ('ZC', 'ZC'), 'kind': 'calendar', 'basis': 'SPREAD_RATE'},
    {'legs': ('ZW', 'ZW'), 'kind': 'calendar', 'basis': 'SPREAD_RATE'},
    {'legs': ('ZS', 'ZS'), 'kind': 'calendar', 'basis': 'SPREAD_RATE'},
    {'legs': ('ES', 'ES'), 'kind': 'calendar', 'basis': 'SPREAD_RATE'},
    # ICE charges coffee calendars an inter-month margin per pair of
    # months - Orient's figure goes in as the spread rate.
    {'legs': ('KC', 'KC'), 'kind': 'calendar', 'basis': 'SPREAD_RATE'},
    {'legs': ('KT', 'KT'), 'kind': 'calendar', 'basis': 'SPREAD_RATE'},
    {'legs': ('KE', 'KE'), 'kind': 'calendar', 'basis': 'SPREAD_RATE'},
    {'legs': ('HG', 'HG'), 'kind': 'calendar', 'basis': 'SPREAD_RATE'},
    {'legs': ('LE', 'LE'), 'kind': 'calendar', 'basis': 'SPREAD_RATE'},
    {'legs': ('GF', 'GF'), 'kind': 'calendar', 'basis': 'SPREAD_RATE'},
    {'legs': ('HE', 'HE'), 'kind': 'calendar', 'basis': 'SPREAD_RATE'},
    # The cash-settled gas calendars (the March / April "widowmaker"
    # among them), and cash against the delivered NG.
    {'legs': ('HH', 'HH'), 'kind': 'calendar', 'basis': 'SPREAD_RATE'},
    {'legs': ('NN', 'NN'), 'kind': 'calendar', 'basis': 'SPREAD_RATE'},
    {'legs': ('MNG', 'MNG'), 'kind': 'calendar', 'basis': 'SPREAD_RATE'},
    {'legs': ('NG', 'HH'), 'kind': 'inter', 'basis': 'CREDIT_PCT'},
    {'legs': ('GC', 'SI'), 'kind': 'inter', 'basis': 'CREDIT_PCT'},
    # The cracks are quoted in $/bbl: 42 x HO (or RB, $/gal) - CL. The
    # gallon leg is read x 42 so the ladder shows the market's number.
    # `leg_b`: the product that is BOUGHT when the crack is bought (+42
    # HO - 1 CL), so it belongs on leg B of B - beta x A. `ratio`: the
    # contracts the market trades it in, lots_b : lots_a.
    {'legs': ('CL', 'HO'), 'kind': 'inter', 'basis': 'CREDIT_PCT',
     'quote_scale': {'HO': 42}, 'quote_unit': '$/bbl', 'leg_b': 'HO',
     'ratio': (1, 1), 'market_name': 'the HO crack: 42 x HO - CL'},
    {'legs': ('CL', 'RB'), 'kind': 'inter', 'basis': 'CREDIT_PCT',
     'quote_scale': {'RB': 42}, 'quote_unit': '$/bbl', 'leg_b': 'RB',
     'ratio': (1, 1), 'market_name': 'the RB crack: 42 x RB - CL'},
    # WTI - Brent, as the market quotes it: CL minus Brent, $/bbl, 1 : 1
    # (both 1,000 bbl). Buying it buys WTI.
    {'legs': ('CL', 'BZ'), 'kind': 'inter', 'basis': 'CREDIT_PCT',
     'leg_b': 'CL', 'ratio': (1, 1),
     'market_name': 'WTI - Brent: CL - BZ, $/bbl'},
    # Across two exchanges (NYMEX and ICE) there is no CME credit: margin
    # is both outrights unless Orient says otherwise.
    {'legs': ('CL', 'BRN'), 'kind': 'inter', 'basis': 'OUTRIGHT',
     'leg_b': 'CL', 'ratio': (1, 1),
     'market_name': 'WTI - Brent: CL - ICE Brent, $/bbl'},
    # The RBOB - Brent crack: 42 x RB ($/gal) - Brent, $/bbl, 1 : 1.
    {'legs': ('BZ', 'RB'), 'kind': 'inter', 'basis': 'CREDIT_PCT',
     'quote_scale': {'RB': 42}, 'quote_unit': '$/bbl', 'leg_b': 'RB',
     'ratio': (1, 1), 'market_name': 'RBOB - Brent crack: 42 x RB - BZ'},
    {'legs': ('BRN', 'RB'), 'kind': 'inter', 'basis': 'OUTRIGHT',
     'quote_scale': {'RB': 42}, 'quote_unit': '$/bbl', 'leg_b': 'RB',
     'ratio': (1, 1),
     'market_name': 'RBOB - Brent crack: 42 x RB - ICE Brent'},
    {'legs': ('HO', 'RB'), 'kind': 'inter', 'basis': 'CREDIT_PCT'},
    # The same coffee on two exchanges (ICE and NYMEX): no credit across
    # them - both outrights unless Orient says otherwise.
    {'legs': ('KC', 'KT'), 'kind': 'inter', 'basis': 'OUTRIGHT',
     'ratio': (1, 1), 'market_name': 'ICE coffee - NYMEX coffee, c/lb'},
    {'legs': ('ZC', 'ZW'), 'kind': 'inter', 'basis': 'CREDIT_PCT'},
    # KC minus Chicago wheat, as the market quotes it: c/bu, 1 : 1 (both
    # 5,000 bu). Buying it buys the KC (protein) wheat.
    {'legs': ('ZW', 'KE'), 'kind': 'inter', 'basis': 'CREDIT_PCT',
     'leg_b': 'KE', 'ratio': (1, 1),
     'market_name': 'KC - Chicago wheat: KE - ZW, c/bu'},
    {'legs': ('LE', 'HE'), 'kind': 'inter', 'basis': 'CREDIT_PCT'},
    {'legs': ('LE', 'GF'), 'kind': 'inter', 'basis': 'CREDIT_PCT'},
    # Copper against aluminium: no recognised credit known - both
    # outrights unless Orient says otherwise.
    {'legs': ('HG', 'ALI'), 'kind': 'inter', 'basis': 'OUTRIGHT'},
    # COMEX - LME copper, as the market quotes it: COMEX's premium in
    # $/t, so HG ($/lb) is read x 2,204.62 lb a tonne. Two venues (CME
    # and IBKR's OTC book): no offset - both outrights.
    {'legs': ('CA', 'HG'), 'kind': 'inter', 'basis': 'OUTRIGHT',
     'quote_scale': {'HG': 2204.62}, 'quote_unit': '$/t', 'leg_b': 'HG',
     'market_name': 'COMEX - LME copper: 2,204.62 x HG - CA, $/t'},
    {'legs': ('CA', 'AH'), 'kind': 'inter', 'basis': 'OUTRIGHT'},
    {'legs': ('CA', 'CA'), 'kind': 'calendar', 'basis': 'OUTRIGHT'},
    {'legs': ('AH', 'AH'), 'kind': 'calendar', 'basis': 'OUTRIGHT'},
    {'legs': ('ZS', 'ZM'), 'kind': 'inter', 'basis': 'CREDIT_PCT'},
    {'legs': ('ZS', 'ZL'), 'kind': 'inter', 'basis': 'CREDIT_PCT'},
    {'legs': ('ES', 'NQ'), 'kind': 'inter', 'basis': 'CREDIT_PCT'},
    {'legs': ('ZN', 'ZB'), 'kind': 'inter', 'basis': 'CREDIT_PCT'},
    {'legs': ('ZF', 'ZN'), 'kind': 'inter', 'basis': 'CREDIT_PCT'},
    {'legs': ('ZT', 'ZF'), 'kind': 'inter', 'basis': 'CREDIT_PCT'},
    # Added for the spread scanner. ICE and SGX calendars, and spreads
    # across two exchanges: no CME credit across them - both outrights
    # unless Orient says otherwise.
    {'legs': ('SB', 'SB'), 'kind': 'calendar', 'basis': 'SPREAD_RATE'},
    {'legs': ('CC', 'CC'), 'kind': 'calendar', 'basis': 'SPREAD_RATE'},
    {'legs': ('CT', 'CT'), 'kind': 'calendar', 'basis': 'SPREAD_RATE'},
    {'legs': ('G', 'G'), 'kind': 'calendar', 'basis': 'SPREAD_RATE'},
    {'legs': ('FEF', 'FEF'), 'kind': 'calendar', 'basis': 'SPREAD_RATE'},
    # NYMEX Brent against ICE Brent: the same crude on two venues.
    {'legs': ('BZ', 'BRN'), 'kind': 'inter', 'basis': 'OUTRIGHT'},
    # The gasoil crack (gasoil $/t against Brent $/bbl) and gasoil
    # against NY Harbor ULSD: diesel on both sides of the Atlantic.
    {'legs': ('BRN', 'G'), 'kind': 'inter', 'basis': 'OUTRIGHT'},
    {'legs': ('HO', 'G'), 'kind': 'inter', 'basis': 'OUTRIGHT'},
    # From the December research (reports/Commodity spread opportunities
    # Dec 2026.md): platinum against palladium, the soy OILSHARE (oil
    # against meal), and arabica against robusta (ICE US c/lb against
    # ICE Europe $/t - two venues, both outrights), with robusta's
    # calendar.
    {'legs': ('PA', 'PL'), 'kind': 'inter', 'basis': 'CREDIT_PCT'},
    {'legs': ('ZM', 'ZL'), 'kind': 'inter', 'basis': 'CREDIT_PCT'},
    {'legs': ('RC', 'KC'), 'kind': 'inter', 'basis': 'OUTRIGHT'},
    {'legs': ('RC', 'RC'), 'kind': 'calendar', 'basis': 'SPREAD_RATE'},
]

MONTH_CODES = 'FGHJKMNQUVXZ'

#: A MICRO and the full-size contract it is a tenth (or a fifth) of.
#: Saved as the hedge for its own full-size leg, a pair is mis-sized by
#: that much - the Pair check says so.
MICROS = {'MGC': 'GC', 'SIL': 'SI', 'MCL': 'CL', 'MES': 'ES', 'MNQ': 'NQ',
          'MHG': 'HG', 'NN': 'HH', 'MNG': 'HH'}


def full_size_of(code):
    """The full-size product a micro belongs to, or the code itself."""
    code = str(code or '').upper()
    return MICROS.get(code, code)


def micro_against_full(code_a, code_b):
    """(micro, full) when one leg is the micro of the other's product,
    else None."""
    a, b = str(code_a or '').upper(), str(code_b or '').upper()
    if a != b and full_size_of(a) == full_size_of(b):
        return (a, b) if a in MICROS else (b, a)
    return None


def products():
    """Every product as a dict, in the catalogue's order."""
    return [{'code': code, 'ib_symbol': symbol, 'exchange': exchange,
             'name': name, 'group': group, 'active_months': months,
             'words': words}
            for code, symbol, exchange, name, group, months, words
            in PRODUCTS]


def product(code):
    code = str(code or '').upper()
    for row in products():
        if row['code'] == code or row['ib_symbol'] == code:
            return row
    return None


def search(text, limit=20):
    """Products matching "gold", "GC" or "COMEX", best first: an exact
    code, then a code or symbol prefix, then a word in the name."""
    needle = str(text or '').strip().lower()
    rows = products()
    if not needle:
        return rows[:limit]
    scored = []
    for row in rows:
        code = row['code'].lower()
        hay = ' '.join((row['name'], row['words'], row['exchange'],
                        row['ib_symbol'], row['group'])).lower()
        if needle == code or needle == row['ib_symbol'].lower():
            score = 0
        elif code.startswith(needle):
            score = 1
        elif needle in hay.split() or needle == row['exchange'].lower():
            score = 2
        elif needle in hay:
            score = 3
        else:
            continue
        scored.append((score, rows.index(row), row))
    return [row for _, _, row in sorted(scored)[:limit]]


def active_month(month_code, product_row):
    """Is this month letter one of the product's liquid (active) ones?"""
    months = (product_row or {}).get('active_months')
    return True if not months else month_code in months


def recognised_spread(code_a, code_b):
    """The catalogue's recognised-spread row for two product codes, or
    None. Always marked check_with_orient."""
    # IBKR reports a TRADING CLASS (COIL for ICE Brent); the table uses
    # the code the trader knows (BRN).
    def known(code):
        row = product(code)
        return row['code'] if row else str(code).upper()
    pair = (known(code_a), known(code_b))
    for row in SPREADS:
        if row['legs'] == pair or row['legs'] == pair[::-1]:
            return dict(row, check_with_orient=True)
    return None
