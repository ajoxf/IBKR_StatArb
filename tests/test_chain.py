"""The long backtest's months: each leg keeps its place in its chain,
rolls ROLL_WARN_DAYS before its last trade, and a segment is ONE pair of
contracts - never two months mixed."""

import datetime

from ibtrader import chain

CODES = 'FGHJKMNQUVXZ'


def ts(y, m, d):
    return datetime.datetime(y, m, d,
                             tzinfo=datetime.timezone.utc).timestamp()


def monthly(code, first_id, months):
    out = []
    for i, (y, m) in enumerate(months):
        out.append({'con_id': first_id + i,
                    'local_symbol': f'{code}{CODES[m - 1]}{y % 10}',
                    'last_trade_date': f'{y}{m:02d}20'})
    return out


def span(y0, m0, n):
    out, y, m = [], y0, m0
    for _ in range(n):
        out.append((y, m))
        m += 1
        if m > 12:
            m, y = 1, y + 1
    return out


CL = monthly('CL', 100, span(2025, 1, 26))       # CLF5 .. CLB7
HO = monthly('HO', 300, span(2025, 1, 26))
NOW = ts(2026, 12, 4)


def local(seg):
    return seg['a']['local_symbol'], seg['b']['local_symbol']


def test_front_months_roll_together_and_end_on_todays_pair():
    # In this made-up list a month last trades on the 20th of ITS month,
    # so today (4 Dec 2026) CLZ6 is the front and CLF7 the 2nd.
    cl_now = [c for c in CL if c['local_symbol'] == 'CLF7'][0]
    ho_now = [c for c in HO if c['local_symbol'] == 'HOF7'][0]
    segs, note = chain.segments(CL, HO, cl_now['con_id'], ho_now['con_id'],
                                ts(2025, 6, 1), NOW, roll_days=10)
    assert local(segs[-1]) == ('CLF7', 'HOF7')
    assert segs[-1]['to'] == NOW
    # Each segment ONE pair of months, the same month on both legs.
    for seg in segs:
        a, b = local(seg)
        assert a[2:] == b[2:]
    # 1 June 2025: the 2nd contract was July's (CLN5; CLM5 the front).
    assert local(segs[0]) == ('CLN5', 'HON5')
    # Rolled 10 days before the last trade (the 20th): on the 10th.
    second = segs[1]
    assert second['from'] == ts(2025, 6, 10)
    assert segs[0]['to'] == second['from']


def test_a_calendar_stays_first_against_second():
    cl_f7 = [c for c in CL if c['local_symbol'] == 'CLF7'][0]
    cl_g7 = [c for c in CL if c['local_symbol'] == 'CLG7'][0]
    segs, _ = chain.segments(CL, CL, cl_f7['con_id'], cl_g7['con_id'],
                             ts(2025, 6, 1), NOW, roll_days=10)
    for seg in segs:
        a, b = local(seg)
        months_a = CODES.index(a[2]) + 12 * int(a[3])
        months_b = CODES.index(b[2]) + 12 * int(b[3])
        assert months_b - months_a == 1, (a, b)


def test_the_history_starts_where_ibkrs_expired_list_does():
    cl_now = [c for c in CL if c['local_symbol'] == 'CLF7'][0]
    ho_now = [c for c in HO if c['local_symbol'] == 'HOF7'][0]
    segs, note = chain.segments(CL, HO, cl_now['con_id'], ho_now['con_id'],
                                ts(2023, 1, 1), NOW, roll_days=10)
    # The earliest listed month (CLF5) rolls 10 Jan 2025: nothing before.
    assert segs[0]['from'] == ts(2025, 1, 10)
    assert 'reaches back to 10 Jan 2025' in note
    # CONTROL: a start inside the list is kept as asked, with no note.
    segs, note = chain.segments(CL, HO, cl_now['con_id'], ho_now['con_id'],
                                ts(2025, 6, 1), NOW, roll_days=10)
    assert segs[0]['from'] == ts(2025, 6, 1) and note is None


def test_a_pair_inside_its_roll_window_stops_at_the_roll_and_says_so():
    late = ts(2027, 1, 15)                     # CLF7 rolls 10 Jan 2027
    cl_now = [c for c in CL if c['local_symbol'] == 'CLF7'][0]
    ho_now = [c for c in HO if c['local_symbol'] == 'HOF7'][0]
    segs, note = chain.segments(CL, HO, cl_now['con_id'], ho_now['con_id'],
                                ts(2026, 6, 1), late, roll_days=10)
    assert local(segs[-1]) == ('CLF7', 'HOF7')
    assert segs[-1]['to'] == ts(2027, 1, 10)
    assert 'roll window' in note


def test_a_contract_not_in_the_list_is_said():
    segs, note = chain.segments(CL, HO, 99999, 300, ts(2025, 6, 1), NOW)
    assert segs == [] and "leg A's contract 99999" in note


def test_quarterly_and_monthly_legs_each_keep_their_own_cycle():
    gc_months = [(y, m) for y, m in span(2025, 1, 26) if m % 2 == 0]
    GC = monthly('GC', 500, gc_months)          # G J M Q V Z
    gc_now = [c for c in GC if c['local_symbol'] == 'GCG7'][0]
    cl_now = [c for c in CL if c['local_symbol'] == 'CLF7'][0]
    segs, _ = chain.segments(CL, GC, cl_now['con_id'], gc_now['con_id'],
                             ts(2025, 6, 1), NOW, roll_days=10)
    held_gc = [seg['b']['local_symbol'] for seg in segs]
    assert all(CODES.index(s[2]) % 2 == 1 for s in held_gc)   # even months
    assert held_gc[-1] == 'GCG7'
