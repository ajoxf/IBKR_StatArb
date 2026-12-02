"""A TT spread's name, read as the two legs of a NEXUS pair.

TT names its exchange spreads in three ways, and each says which leg is
BOUGHT when the spread is bought - which is leg B here, because the
spread is B - beta x A:

    Feb27 RB-CL Crack                    42 x RB Feb27 - CL Feb27
    CL Feb27 - BZ Feb27 Inter-Product    CL Feb27 - BZ Feb27
    CL Feb27-Mar27 (Calendar)            CL Feb27 - CL Mar27

The month is the CONTRACT month (Feb27 = 202702), matched against
IBKR's own `contract_month` for that product - never typed as a conId.
A crack's x42 is not set here: the Pair check offers the market's scale
for a spread it recognises, as it does for a pair picked by hand.
"""
import re

MONTHS = {name: i + 1 for i, name in enumerate(
    ('JAN', 'FEB', 'MAR', 'APR', 'MAY', 'JUN', 'JUL', 'AUG', 'SEP', 'OCT',
     'NOV', 'DEC'))}

_MON = r'(JAN|FEB|MAR|APR|MAY|JUN|JUL|AUG|SEP|OCT|NOV|DEC)\s*(\d{2})'
_CODE = r'([A-Z][A-Z0-9]{0,4})'

#: Feb27 RB-CL Crack: one month for both, the first product bought.
_CRACK = re.compile(r'^' + _MON + r'\s+' + _CODE + r'\s*-\s*' + _CODE +
                    r'\s+CRACK\b')
#: CL Feb27 - BZ Feb27: each product with its own month, first bought.
_TWO = re.compile(r'^' + _CODE + r'\s+' + _MON + r'\s*-\s*' + _CODE +
                  r'\s+' + _MON + r'\b')
#: CL Feb27-Mar27: a calendar, the first (front) month bought.
_CALENDAR = re.compile(r'^' + _CODE + r'\s+' + _MON + r'\s*-\s*' + _MON +
                       r'\b')

EXAMPLES = "'Feb27 RB-CL Crack', 'CL Feb27 - BZ Feb27' or 'CL Feb27-Mar27'"


def _month(name, yy):
    return f'20{yy}{MONTHS[name]:02d}'


def parse(text):
    """`text` -> {'b': {'code', 'month'}, 'a': {...}, 'kind'} with B the
    leg that is bought, or {'error': ...} in words."""
    # TT's window title carries the account after a bar; '_' and the
    # word 'Spread' / 'Inter-Product' / 'Calendar' say nothing here.
    clean = str(text or '').split('|')[0].upper().replace('_', ' ')
    clean = re.sub(r'\s+', ' ', clean).strip()
    found = _CRACK.match(clean)
    if found:
        month = _month(found.group(1), found.group(2))
        return {'kind': 'crack',
                'b': {'code': found.group(3), 'month': month},
                'a': {'code': found.group(4), 'month': month}}
    found = _TWO.match(clean)
    if found:
        return {'kind': 'inter',
                'b': {'code': found.group(1),
                      'month': _month(found.group(2), found.group(3))},
                'a': {'code': found.group(4),
                      'month': _month(found.group(5), found.group(6))}}
    found = _CALENDAR.match(clean)
    if found:
        return {'kind': 'calendar',
                'b': {'code': found.group(1),
                      'month': _month(found.group(2), found.group(3))},
                'a': {'code': found.group(1),
                      'month': _month(found.group(4), found.group(5))}}
    return {'error': f"could not read '{str(text or '').strip()}' as a TT "
                     f"spread name - type it as TT shows it, e.g. "
                     f"{EXAMPLES}"}


def pick(rows, month):
    """The row of IBKR's listed months whose contract month is `month`
    (YYYYMM), or None. IBKR's `contract_month` first; a row without one
    is matched on its local symbol's month code and year digit."""
    for row in rows:
        if str(row.get('contract_month') or '')[:6] == month:
            return row
    codes = 'FGHJKMNQUVXZ'
    want = codes[int(month[4:6]) - 1] + month[3]
    for row in rows:
        if row.get('contract_month'):
            continue
        if str(row.get('local_symbol') or '').upper().endswith(want):
            return row
    return None
