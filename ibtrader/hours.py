"""Trading hours from IBKR's own `tradingHours` / `liquidHours`.

IBKR writes a contract's sessions as

    20261130:1700-20261201:1600;20261201:1700-20261202:1600;20261205:CLOSED

on the contract's own time zone (`timeZoneId`, US/Central for CME Group
products). Two legs on different exchanges or products keep different
hours, and a PAIR is quoted only while BOTH trade - so the pair's hours
are the intersection of its legs', and two legs with no overlap are not
a pair.
"""

import datetime


def _tz(name):
    try:
        from zoneinfo import ZoneInfo
        aliases = {'US/Central': 'America/Chicago',
                   'US/Eastern': 'America/New_York',
                   'CST': 'America/Chicago', 'CST (Central Standard Time)':
                   'America/Chicago', 'EST': 'America/New_York',
                   # ICE Futures Europe (Brent) reports London time.
                   'GB-Eire': 'Europe/London', 'GB': 'Europe/London',
                   'GMT': 'Europe/London', 'BST': 'Europe/London',
                   'Europe/London': 'Europe/London'}
        return ZoneInfo(aliases.get(name, name or 'America/Chicago'))
    except Exception:
        return datetime.timezone.utc


def parse(hours, tz_name=None):
    """[(start, end)] as aware datetimes, CLOSED days dropped."""
    if not hours:
        return []
    zone = _tz(tz_name)
    out = []
    for part in str(hours).split(';'):
        part = part.strip()
        if not part or part.endswith('CLOSED') or '-' not in part:
            continue
        try:
            start, end = part.split('-')
            out.append((_stamp(start, zone), _stamp(end, zone)))
        except (ValueError, IndexError):
            continue
    return [(s, e) for s, e in out if e > s]


def _stamp(text, zone):
    day, hhmm = text.split(':')
    return datetime.datetime(int(day[:4]), int(day[4:6]), int(day[6:8]),
                             int(hhmm[:2]), int(hhmm[2:4]), tzinfo=zone)


def overlap(sessions_a, sessions_b):
    """The intersection of two legs' sessions."""
    out = []
    for sa, ea in sessions_a:
        for sb, eb in sessions_b:
            start, end = max(sa, sb), min(ea, eb)
            if end > start:
                out.append((start, end))
    return sorted(out)


def describe(sessions, zone_name='America/Chicago'):
    """'Mon 17:00 – Tue 16:00 CT · …', and the hours, for the screen."""
    zone = _tz(zone_name)
    words = []
    total = 0.0
    for start, end in sessions[:7]:
        s, e = start.astimezone(zone), end.astimezone(zone)
        total += (end - start).total_seconds() / 3600.0
        words.append(f"{s:%a %H:%M} – {e:%a %H:%M} CT")
    return {'text': ' · '.join(words) if words else 'no common hours',
            'hours': round(total, 1), 'sessions': len(sessions)}


def pair_hours(meta_a, meta_b):
    """The pair's quoted hours from both legs' IBKR hours: the overlap,
    described, and whether there is any. Unknown hours on a leg are
    said, never assumed to be 24 hours."""
    a = parse((meta_a or {}).get('hours'), (meta_a or {}).get('time_zone'))
    b = parse((meta_b or {}).get('hours'), (meta_b or {}).get('time_zone'))
    if not a or not b:
        missing = [leg for leg, s in (('A', a), ('B', b)) if not s]
        return {'known': False, 'overlap': None, 'any': None,
                'text': 'IBKR gave no trading hours for leg '
                        + ' and leg '.join(missing)}
    both = overlap(a, b)
    out = describe(both)
    out.update(known=True, any=bool(both), overlap=both,
               legs={'a': describe(a), 'b': describe(b)})
    return out


def open_now(meta, at=None):
    """Is this leg inside one of its IBKR sessions at `at` (aware, or
    epoch seconds)? None when IBKR gave no hours."""
    sessions = parse((meta or {}).get('hours'), (meta or {}).get('time_zone'))
    if not sessions:
        return None
    if at is None:
        at = datetime.datetime.now(datetime.timezone.utc)
    elif not isinstance(at, datetime.datetime):
        at = datetime.datetime.fromtimestamp(float(at),
                                             datetime.timezone.utc)
    return any(s <= at < e for s, e in sessions)
