"""What a spread USUALLY is: the History panel's arithmetic
(`seasonal.py`), the IBKR read behind it (continuous futures, against
`fake_ib`), and the engine's `pair_history`. Every finding has a CONTROL
that takes its cause away and shows the finding go."""

import datetime
import math

import pytest

from fake_ib import FakeGateway, gateway_feed
from ibtrader import seasonal
from ibtrader.coordinator import Coordinator
from ibtrader.legs import LocalLeg

DAY = 86400
#: 8 Dec 2026, the day these tests stand on.
TODAY = datetime.date(2026, 12, 8)
TODAY_N = (TODAY - datetime.date(1970, 1, 1)).days


def _rows(years=7, season=5.0, peak_day=TODAY.timetuple().tm_yday,
          level=lambda day: 20.0, today=TODAY_N):
    """Weekday spreads for `years` up to `today`: a level, plus a
    yearly swing of `season` peaking on day-of-year `peak_day`, plus a
    little deterministic noise."""
    rows = []
    for day in range(today - int(years * 365.25), today + 1):
        if (day + 3) % 7 >= 5:
            continue
        yday = (datetime.date(1970, 1, 1)
                + datetime.timedelta(days=day)).timetuple().tm_yday
        swing = season * math.cos(2 * math.pi * (yday - peak_day) / 365.25)
        noise = 0.3 * math.sin(day * 1.7)
        rows.append((day, level(day) + swing + noise, 70.0))
    return rows


def test_daily_spread_is_B_minus_beta_A_on_common_days():
    a = [{'time': 0, 'close': 10.0}, {'time': DAY, 'close': 11.0}]
    b = [{'time': DAY + 3600, 'close': 30.0}, {'time': 2 * DAY,
                                                'close': 31.0}]
    assert seasonal.daily_spread(a, b, 2.0) == [(1, 8.0, 11.0)]


def test_the_season_is_found_and_the_fair_value_carries_it():
    body = seasonal.context(_rows(), today=TODAY_N)
    season = body['season']
    assert season['years'] == 6
    # Today is the season's PEAK: the spread usually runs ~+5 above its
    # trailing level now, every year.
    assert 3.5 < season['offset'] < 6.0
    assert season['up'] == season['years']
    assert season['fair'] == pytest.approx(
        body['trailing']['median'] + season['offset'])
    assert season['band_lo'] < season['fair'] < season['band_hi']
    # The month table: December is the dear month, June the cheap one,
    # and each month says the level it means at today's 12-month level.
    months = {m['month']: m for m in body['months']}
    assert months[12]['current'] and not months[6]['current']
    assert months[12]['offset'] > 3 and months[6]['offset'] < -3
    assert months[12]['level'] == pytest.approx(
        body['trailing']['median'] + months[12]['offset'])
    assert all(m['median'] is not None and m['years'] >= 6
               for m in body['months'])
    # From the peak, the next 20 trading days usually fall.
    later = [f for f in body['forward'] if f['days'] == 20][0]
    assert later['n'] == 6 and later['median'] < 0 and later['up'] == 0


def test_CONTROL_no_season_no_offset():
    body = seasonal.context(_rows(season=0.0), today=TODAY_N)
    assert abs(body['season']['offset']) < 0.5
    assert all(abs(m['offset']) < 0.5 for m in body['months'])


def test_each_year_is_read_against_its_own_level():
    # The crack sat at 10 for years, then at 40: the same season in
    # every year must still read as the same season - not as "40 is
    # always above usual".
    shift = TODAY_N - 3 * 365
    body = seasonal.context(
        _rows(level=lambda day: 10.0 if day < shift else 40.0),
        today=TODAY_N)
    assert 3.5 < body['season']['offset'] < 6.0
    # ...while the whole-history percentile does see 40 as high.
    assert body['all']['pct'] > 50


def test_today_against_the_band_says_above_or_inside():
    rows = _rows()
    usual = seasonal.context(rows, now=rows[-1][1], today=TODAY_N)
    assert usual['season']['where'] == 'INSIDE'
    assert usual['now_source'] == 'live'
    high = seasonal.context(rows, now=rows[-1][1] + 15, today=TODAY_N)
    assert high['season']['where'] == 'ABOVE'
    assert high['season']['deviation'] > 10
    assert high['all']['pct'] > 99


def test_too_short_a_history_says_so_and_prices_no_fair_value():
    body = seasonal.context(_rows(years=1.5), today=TODAY_N)
    assert 'fair' not in body['season']
    assert 'past year' in body['season']['note']
    # Nothing in the month table is invented: no trailing level, or no
    # month, means None ("—"), never 0.
    assert all(m['level'] is None or m['offset'] is not None
               for m in body['months'])


def test_no_live_price_uses_the_last_close_and_says_so():
    rows = _rows()
    body = seasonal.context(rows, today=TODAY_N)
    assert body['now'] == rows[-1][1] and body['now_source'] == 'last close'


def test_a_crack_is_also_read_as_a_share_of_leg_A():
    rows = _rows()
    body = seasonal.context(rows, now=21.0, now_a=70.0, today=TODAY_N)
    assert body['share']['now'] == pytest.approx(30.0)
    # CONTROL: leg A not positive - no share is made up.
    rows = [(d, s, 0.0) for d, s, _a in rows]
    assert 'share' not in seasonal.context(rows, now=21.0, now_a=0.0,
                                           today=TODAY_N)


# -- the IBKR read ----------------------------------------------------------

CL, HO, CONT_CL, CONT_HO = 2001, 2002, 7001, 7002


@pytest.fixture
def gateway():
    gw = FakeGateway()
    gw.add_future(CL, 'CL', 'CLF7', 'NYMEX', 1000, 0.01, '20261218')
    gw.add_future(HO, 'HO', 'HOF7', 'NYMEX', 42000, 0.0001, '20261231')
    gw.contfut[('CL', 'CL')] = CONT_CL
    start = TODAY_N - 7 * 365
    gw.bars[CONT_CL] = [
        {'date': datetime.date(1970, 1, 1) + datetime.timedelta(days=d),
         'open': 70.0, 'high': 70.0, 'low': 70.0, 'close': 70.0 + d % 3,
         'volume': 1} for d in range(start, TODAY_N)]
    gw.head[CONT_CL] = datetime.datetime(2019, 12, 9)
    return gw


@pytest.fixture
def feed(gateway):
    f = gateway_feed(gateway)
    yield f
    f.shutdown()


def test_the_feed_reads_years_of_the_continuous_future(gateway, feed):
    bars, info = feed.continuous_daily(str(CL), 7)
    assert len(bars) == 7 * 365 and bars[0]['close'] == 70.0 + (
        TODAY_N - 7 * 365) % 3
    assert info['source'].startswith('IBKR continuous future')
    assert info['product'] == 'CL (CL)'
    assert datetime.datetime.fromtimestamp(info['first'], datetime.timezone.utc).year == 2019
    # One request, no end date (IBKR refuses one for CONTFUT), daily
    # TRADES, years back.
    assert gateway.history_calls[-1] == (CONT_CL, '7 Y', '1 day', 'TRADES')
    assert ('reqHeadTimeStamp', CONT_CL, 'TRADES') in gateway.calls


def test_a_product_with_no_continuous_future_says_so(feed):
    bars, why = feed.continuous_daily(str(HO), 7)
    assert bars is None and 'no continuous future for HO' in why


def test_the_leg_applies_its_scale(gateway, feed):
    leg = LocalLeg(feed)
    bars, _info = leg.continuous_daily(f'{CL}*42', 7)
    assert bars[0]['close'] == pytest.approx(
        42 * (70.0 + (TODAY_N - 7 * 365) % 3))


# -- the engine -------------------------------------------------------------

class HistoryLeg:
    def __init__(self, series):
        self.name = 'hist'
        self.series = series
        self.asked = 0

    def continuous_daily(self, symbol, years):
        self.asked += 1
        bars = self.series.get(symbol)
        if bars is None:
            return None, 'IBKR has no continuous future for X'
        return bars, {'source': 'test', 'first': bars[0]['time'],
                      'product': symbol}


def _engine(config, legs, pair, series):
    coordinator = Coordinator(config, legs, sleep=lambda s: None)
    leg = HistoryLeg(series)
    coordinator.legs = {pair.account_a: leg, pair.account_b: leg}
    coordinator.clock = lambda: TODAY_N * DAY + 3600
    pair.meta_a = dict(pair.meta_a or {}, trading_class='CL')
    pair.meta_b = dict(pair.meta_b or {}, trading_class='HO')
    return coordinator, leg


def _series(pair):
    rows = _rows()
    return {pair.symbol_a: [{'time': d * DAY, 'close': 70.0}
                            for d, _s, _a in rows],
            pair.symbol_b: [{'time': d * DAY, 'close': 70.0 + s}
                            for d, s, _a in rows]}


def test_the_engine_answers_what_the_spread_usually_is(config, legs, pair):
    coordinator, leg = _engine(config, legs, pair, _series(pair))
    body = coordinator.pair_history(pair.key)
    assert body['ok'] and body['season']['years'] == 6
    assert len(body['months']) == 12 and body['caveats']
    # Kept: a second look costs IBKR nothing.
    coordinator.pair_history(pair.key)
    assert leg.asked == 2


def test_a_calendar_spread_has_no_continuous_history_and_says_why(
        config, legs, pair):
    coordinator, leg = _engine(config, legs, pair, _series(pair))
    pair.meta_b = dict(pair.meta_b, trading_class='CL')
    body = coordinator.pair_history(pair.key)
    assert body['ok'] is False and body['calendar']
    assert 'FRONT month' in body['reason'] and leg.asked == 0


def test_a_leg_IBKR_has_no_history_for_is_named(config, legs, pair):
    series = _series(pair)
    del series[pair.symbol_b]
    coordinator, _leg = _engine(config, legs, pair, series)
    body = coordinator.pair_history(pair.key)
    assert body['ok'] is False
    assert body['reason'].startswith('leg B: IBKR has no continuous')
