"""Which contract months a pair held, month by month, over a long history.

A futures pair is two CONTRACTS, and each expires. A backtest longer than
a contract's life has to say which months each leg held when, and it must
never mix two months in one history (the desk's rule: one pair's history
never mixes two contract months; a roll restarts the band). So the long
history is cut into SEGMENTS, each ONE pair of contracts:

- Each leg keeps its PLACE in its product's chain. CLG7 is today the 2nd
  contract still trading of CL (CLF7 is 1st), so in March 2025 that leg
  held the 2nd contract of March 2025. A calendar (1st against 2nd) stays
  a calendar; an inter-commodity pair of front months stays front months.
- A leg rolls `roll_days` before its contract's last trade date - the
  desk's ROLL_WARN_DAYS - so a contract is held until then, never into
  its delivery period.
- A segment starts only where the chain IBKR listed is complete: IBKR
  keeps expired futures for about two years, and before its earliest
  listed month the place-in-chain would point at the wrong contract.

Pure: contract dicts in, segments out. Nothing here reads a price.
"""

import datetime

DAY = 86400.0


def last_trade_epoch(contract):
    """The last trade date as UTC epoch seconds (start of that day), or
    None when IBKR gave none."""
    raw = str((contract or {}).get('last_trade_date') or '')[:8]
    try:
        day = datetime.datetime.strptime(raw, '%Y%m%d')
    except ValueError:
        return None
    return day.replace(tzinfo=datetime.timezone.utc).timestamp()


def roll_epoch(contract, roll_days):
    last = last_trade_epoch(contract)
    return None if last is None else last - float(roll_days) * DAY


def _chain(contracts, roll_days):
    out = [c for c in contracts or () if roll_epoch(c, roll_days)
           is not None]
    out.sort(key=lambda c: roll_epoch(c, roll_days))
    return out


def held_at(chain, place, at, roll_days):
    """The contract at `place` (0 = the front) among those not yet rolled
    at `at`, or None when IBKR lists none that far out."""
    alive = [c for c in chain if roll_epoch(c, roll_days) > at]
    return alive[place] if 0 <= place < len(alive) else None


def place_of(chain, con_id, at, roll_days):
    alive = [c for c in chain if roll_epoch(c, roll_days) > at]
    for i, c in enumerate(alive):
        if int(c['con_id']) == int(con_id):
            return i
    return None


def segments(contracts_a, contracts_b, con_a, con_b, start, now,
             roll_days=10):
    """[{'from', 'to', 'a', 'b'}] oldest first, each one pair of contracts,
    and a note in words (or None). The last segment is the pair as it is
    configured today."""
    chain_a = _chain(contracts_a, roll_days)
    chain_b = _chain(contracts_b, roll_days)
    if not chain_a or not chain_b:
        return [], 'IBKR listed no contracts with a last trade date'
    mine = {}
    for name, chain, con in (('a', chain_a, con_a), ('b', chain_b, con_b)):
        own = [c for c in chain if int(c['con_id']) == int(con)]
        if not own:
            return [], (f'leg {name.upper()}\'s contract {con} is not in '
                        f'the months IBKR listed')
        mine[name] = own[0]
    # The places are read just before either of today's contracts rolls:
    # a pair already inside its roll window is still the pair it is.
    ref = min(float(now), roll_epoch(mine['a'], roll_days) - 1.0,
              roll_epoch(mine['b'], roll_days) - 1.0)
    place_a = place_of(chain_a, con_a, ref, roll_days)
    place_b = place_of(chain_b, con_b, ref, roll_days)
    end = min(float(now), roll_epoch(mine['a'], roll_days),
              roll_epoch(mine['b'], roll_days))
    note = None
    if end < float(now):
        note = ('today\'s pair is inside its roll window - the history '
                'stops at its roll date')
    earliest = max(roll_epoch(chain_a[0], roll_days),
                   roll_epoch(chain_b[0], roll_days))
    begin = max(float(start), earliest)
    if begin > float(start):
        day = datetime.datetime.fromtimestamp(
            begin, datetime.timezone.utc).strftime('%d %b %Y')
        note = ((note + '; ') if note else '') + (
            f'IBKR\'s list of expired months reaches back to {day} - '
            f'the history starts there')
    rolls = sorted({roll_epoch(c, roll_days) for c in chain_a + chain_b
                    if begin < roll_epoch(c, roll_days) < end})
    points = [begin] + rolls + [end]
    out = []
    for lo, hi in zip(points[:-1], points[1:]):
        if hi <= lo:
            continue
        a = held_at(chain_a, place_a, lo, roll_days)
        b = held_at(chain_b, place_b, lo, roll_days)
        if a is None or b is None:
            out = []                 # a gap: keep only what follows it
            continue
        if out and int(out[-1]['a']['con_id']) == int(a['con_id']) and \
                int(out[-1]['b']['con_id']) == int(b['con_id']):
            out[-1]['to'] = hi
        else:
            out.append({'from': lo, 'to': hi, 'a': a, 'b': b})
    if out and (int(out[-1]['a']['con_id']) != int(con_a) or
                int(out[-1]['b']['con_id']) != int(con_b)):
        return [], ('the chain does not lead to today\'s pair - its months '
                    'are not a fixed place in their chains')
    return out, note
