"""A SIMULATED price feed: CME futures that move, for the demo and the
tests. It stands where `ib_feed.IBFeed` stands and answers the same
questions, so the whole desk runs on it with no IB Gateway.

It is labelled SIM everywhere it shows. Its contracts use the real
multipliers, ticks and magnifiers of the products they are named after,
and fake conIds (900000+) that no real IBKR contract has. Its prices are
a seeded random walk: products in one group (metals, energy, grains...)
share a driver, so pairs such as GC / SI and CL / HO behave like the
related markets they are named after, and calendar months share their
product's driver plus a small, slowly moving basis.
"""

import datetime
import math
import random
import time
import zlib
from types import SimpleNamespace

from . import catalogue, contracts

#: code -> (multiplier, price magnifier, min tick, starting price, daily
#: volatility as a fraction). Real contract specs; made-up prices.
SPECS = {
    # Coffee, cents a pound: 37,500 lb, 0.05c = $18.75.
    'KC': (37500, 100, 0.05, 263.45, 0.020),
    'KT': (37500, 100, 0.05, 263.45, 0.020),
    # Cents a bushel / a pound, like ZW and ZL.
    'KE': (5000, 100, 0.25, 520.00, 0.017),
    'LE': (40000, 100, 0.025, 227.10, 0.010),
    'GF': (50000, 100, 0.025, 327.50, 0.012),
    'HE': (40000, 100, 0.025, 57.625, 0.018),
    'ALI': (25, 1, 0.25, 2650.0, 0.012),
    'MHG': (2500, 1, 0.0005, 4.15, 0.014),
    # IBKR's LME OTC futures, USD a tonne (nickel 6 t, tin 5 t).
    'CA': (25, 1, 0.50, 9150.0, 0.014), 'AH': (25, 1, 0.50, 2650.0, 0.012),
    'ZSLME': (25, 1, 0.50, 2900.0, 0.015),
    'PB': (25, 1, 0.50, 2000.0, 0.013), 'NI': (6, 1, 5.0, 15500.0, 0.020),
    'SNLME': (5, 1, 5.0, 31000.0, 0.018),
    # Henry Hub gas, cash-settled: 10,000 / 2,500 / 1,000 MMBtu.
    'HH': (10000, 1, 0.001, 3.49, 0.035), 'NN': (2500, 1, 0.001, 3.49, 0.035),
    'MNG': (1000, 1, 0.001, 3.49, 0.035),
    'GC': (100, 1, 0.10, 2650.0, 0.010), 'MGC': (10, 1, 0.10, 2650.0, 0.010),
    'SI': (5000, 1, 0.005, 31.20, 0.018), 'SIL': (1000, 1, 0.005, 31.20,
                                                   0.018),
    'HG': (25000, 1, 0.0005, 4.15, 0.014), 'PL': (50, 1, 0.10, 980.0, 0.015),
    'PA': (100, 1, 0.50, 1010.0, 0.022),
    'CL': (1000, 1, 0.01, 71.40, 0.020), 'MCL': (100, 1, 0.01, 71.40, 0.020),
    'BZ': (1000, 1, 0.01, 74.90, 0.019), 'HO': (42000, 1, 0.0001, 2.2850,
                                                0.019),
    'RB': (42000, 1, 0.0001, 2.0510, 0.021), 'NG': (10000, 1, 0.001, 3.105,
                                                    0.035),
    'ZC': (5000, 100, 0.25, 452.25, 0.013), 'ZW': (5000, 100, 0.25, 561.50,
                                                   0.016),
    'ZS': (5000, 100, 0.25, 1012.75, 0.012),
    'ZM': (100, 1, 0.10, 301.40, 0.014), 'ZL': (60000, 100, 0.01, 43.12,
                                                0.016),
    'ZT': (2000, 1, 0.0078125, 103.40, 0.0012),
    'ZF': (1000, 1, 0.0078125, 107.10, 0.0025),
    'ZN': (1000, 1, 0.015625, 110.20, 0.0035),
    'ZB': (1000, 1, 0.03125, 117.50, 0.0070),
    'ES': (50, 1, 0.25, 5950.0, 0.010), 'MES': (5, 1, 0.25, 5950.0, 0.010),
    'NQ': (20, 1, 0.25, 21100.0, 0.013), 'MNQ': (2, 1, 0.25, 21100.0, 0.013),
    'RTY': (50, 1, 0.10, 2310.0, 0.014), 'YM': (5, 1, 1.0, 43900.0, 0.009),
    '6E': (125000, 1, 0.00005, 1.0590, 0.005),
    '6J': (12500000, 1, 0.0000005, 0.006620, 0.006),
    '6B': (62500, 1, 0.0001, 1.2710, 0.005),
    '6A': (100000, 1, 0.00005, 0.6510, 0.006),
}

#: Globex hours, as IBKR's tradingHours reads for most CME products.
GLOBEX_HOURS = '1700-1600 CT, Sunday to Friday, daily break 16:00-17:00 CT'

CON_ID_BASE = 900000
#: Expired simulated months: conIds no live one has.
EXPIRED_BASE = 50_000_000


def globex_hours(today, open_='1700', close='1600', days=10):
    """IBKR's tradingHours string for CME Globex from `today`: Sunday
    17:00 to Friday 16:00 CT, with the daily 16:00-17:00 break, Saturday
    closed. ('0830', '1315') gives the liquid (pit) hours instead."""
    parts = []
    # From YESTERDAY, as IBKR lists it: the session under way now (an
    # evening open) began the day before.
    for i in range(-1, days):
        day = today + datetime.timedelta(days=i)
        stamp = day.strftime('%Y%m%d')
        if open_ > close:            # overnight: opens the evening before
            if day.weekday() in (4, 5):          # Fri, Sat evenings
                parts.append(f'{stamp}:CLOSED')
                continue
            nxt = (day + datetime.timedelta(days=1)).strftime('%Y%m%d')
            parts.append(f'{stamp}:{open_}-{nxt}:{close}')
        else:
            if day.weekday() >= 5:
                parts.append(f'{stamp}:CLOSED')
                continue
            parts.append(f'{stamp}:{open_}-{stamp}:{close}')
    return ';'.join(parts)


def _months_for(row, today, count=6):
    """The next `count` listed months of a product: its active months
    (GC: G J M Q V Z) or every month."""
    letters = row['active_months'] or catalogue.MONTH_CODES
    out = []
    year, month = today.year, today.month
    while len(out) < count:
        month += 1
        if month > 12:
            month, year = 1, year + 1
        letter = catalogue.MONTH_CODES[month - 1]
        if letter in letters:
            out.append((year, month, letter))
    return out


class SimFeed:
    """Simulated futures, one connection, prices only."""

    #: History bars are stamped in UTC epoch seconds.
    bars_utc = True

    def __init__(self, account=None, seed=7, clock=time.time, today=None,
                 vol_scale=1.0):
        self.account = account or SimpleNamespace(name='sim')
        self.clock = clock
        self.rng = random.Random(seed)
        self.vol_scale = vol_scale
        self.connected = False
        self.last_visible = {}
        today = today or datetime.date.today()
        self.contracts = {}
        self._by_code = {}
        self._factor = {group: 0.0 for group in catalogue.GROUPS}
        self._idio = {}
        self._basis = {}
        self._last = None
        #: Expired months, made on demand by `all_months`.
        self._expired = {}
        self.today = today
        con_id = CON_ID_BASE
        for row in catalogue.products():
            spec = SPECS.get(row['code'])
            if spec is None:
                continue
            multiplier, magnifier, tick, price, vol = spec
            for i, (year, month, letter) in enumerate(_months_for(row,
                                                                  today)):
                con_id += 1
                last_day = datetime.date(year, month, 26)
                local = f'{row["code"]}{letter}{str(year)[-1]}'
                contract = {
                    'con_id': con_id, 'symbol': row['ib_symbol'],
                    'local_symbol': local, 'trading_class': row['code'],
                    'exchange': row['exchange'], 'currency': 'USD',
                    'multiplier': multiplier, 'price_magnifier': magnifier,
                    'min_tick': tick,
                    'contract_month': f'{year}{month:02d}',
                    'last_trade_date': last_day.strftime('%Y%m%d'),
                    'hours': globex_hours(today),
                    'liquid_hours': globex_hours(today, '0830', '1315'),
                    'time_zone': 'US/Central', 'sim': True,
                    'group': row['group'], 'code': row['code'],
                    # Today's volume falls off with the month, and the
                    # active month is the liquid one.
                    'volume': int(80000 / (1 + i * i)),
                    'open_interest': int(250000 / (1 + i)),
                }
                self.contracts[con_id] = contract
                self._by_code.setdefault(row['code'], []).append(contract)
                self._idio[con_id] = 0.0
                # Each later month a little dearer (contango) - a basis
                # that wanders slowly.
                self._basis[con_id] = 0.002 * i
                contract['_base'] = price
                contract['_vol'] = vol

    # -- the connection -------------------------------------------------

    def initialize(self):
        self.connected = True
        return True

    def shutdown(self):
        self.connected = False

    def is_alive(self):
        return self.connected

    def connection_info(self):
        return {'app': 'SIM', 'server_version': None, 'paper': True,
                'account_type': 'SIMULATED', 'farms': {'sim': 'OK'},
                'connected': self.connected}

    def server_time_offset_sec(self):
        """Seconds the EXCHANGE clock (US Central) runs from UTC."""
        from .session import exchange_offset_sec
        return exchange_offset_sec(self.clock())

    def terminal_report(self):
        return {'library': True, 'terminal': True, 'logged_in':
                self.connected, 'app': 'SIM', 'read_only': True}

    def line_count(self):
        return (len(self.last_visible), 100)

    # -- prices -----------------------------------------------------------

    def _step(self):
        now = self.clock()
        if self._last is None:
            self._last = now
            return
        dt = max(0.0, min(now - self._last, 60.0))
        self._last = now
        if dt <= 0:
            return
        day = dt / 86400.0
        for group in self._factor:
            self._factor[group] += self.rng.gauss(0, 1) * math.sqrt(day) \
                * 0.012 * self.vol_scale
        for con_id in self._idio:
            # Mean-reverting idiosyncratic part, so spreads revert.
            self._idio[con_id] += (-self._idio[con_id] * dt / 3600.0
                                   + self.rng.gauss(0, 1) * math.sqrt(day)
                                   * 0.006 * self.vol_scale)

    def _mid(self, contract):
        vol = contract['_vol'] / 0.012
        level = contract['_base'] * math.exp(
            self._factor[contract['group']] * vol
            + self._idio[contract['con_id']]
            + self._basis[contract['con_id']])
        tick = contract['min_tick']
        return round(round(level / tick) * tick, 9)

    def _contract(self, symbol):
        try:
            key = int(str(symbol))
        except ValueError:
            return None
        return self.contracts.get(key) or self._expired.get(key)

    def symbol_tick(self, symbol):
        contract = self._contract(symbol)
        if contract is None or not self.connected:
            return None
        self._step()
        self.last_visible[str(symbol)] = True
        mid = self._mid(contract)
        tick = contract['min_tick']
        half = tick * (1 if contract['volume'] > 1000 else 2)
        bid = round(round((mid - half / 2.0) / tick) * tick, 9)
        ask = round(bid + max(tick, round(half / tick) * tick), 9)
        return SimpleNamespace(bid=bid, ask=ask, last=round(mid, 9),
                               time=int(self.clock()), bid_size=12,
                               ask_size=9)

    def feed_state(self, symbol):
        if not self.connected:
            return {'state': 'NO_SESSION', 'code': None,
                    'text': 'the simulator is not running'}
        if self._contract(symbol) is None:
            return {'state': 'NO_SUCH_CONTRACT', 'code': 200,
                    'text': f'no simulated contract {symbol}'}
        return {'state': 'LIVE', 'code': None, 'text': 'SIM prices',
                'sim': True}

    def resubscribe(self, symbol):
        return self.symbol_tick(symbol)

    def session_stats(self, symbol):
        return None

    def liquidity(self, con_ids, wait=0.0):
        return {c: {'volume': (self.contracts.get(c) or {}).get('volume'),
                    'open_interest': (self.contracts.get(c) or {})
                    .get('open_interest')} for c in con_ids}

    def depth(self, symbol):
        return None

    def rates(self, symbol, timeframe_min, count):
        """History bars of the MID, oldest first, made by walking the
        same process backwards from now."""
        contract = self._contract(symbol)
        if contract is None:
            return None
        rng = random.Random(contract['con_id'])
        step = timeframe_min * 60
        now = int(self.clock()) // step * step
        price = self._mid(contract)
        bars = []
        vol = contract['_vol'] * math.sqrt(timeframe_min / 1440.0)
        for i in range(count):
            at = now - i * step
            bars.append({'time': at, 'open': price, 'high': price,
                         'low': price, 'close': price, 'volume': 0})
            price *= math.exp(rng.gauss(0, vol) * 0.5)
        bars.reverse()
        return bars

    # -- contracts ----------------------------------------------------------

    def ensure_symbol(self, symbol):
        contract = self._contract(symbol)
        if contract is None:
            return None
        return SimpleNamespace(volume_min=1.0, volume_max=10000.0,
                               volume_step=1.0, point=contract['min_tick'],
                               trade_tick_size=contract['min_tick'])

    def symbol_report(self, symbol):
        contract = self._contract(symbol)
        if contract is None:
            return {'symbol': symbol, 'found': False,
                    'error': f'no simulated contract {symbol}'}
        tick = self.symbol_tick(symbol) if self.connected else None
        return contracts.report(
            contract, getattr(tick, 'bid', None), getattr(tick, 'ask', None))

    def find_symbols(self, pattern, limit=40):
        needle = str(pattern or '').upper()
        out = []
        for contract in self.contracts.values():
            if needle in contract['local_symbol'] or needle in \
                    contract['symbol']:
                out.append({'symbol': str(contract['con_id']),
                            'description': contract['local_symbol']})
        return out[:limit]

    def contract_months(self, ib_symbol, exchange=None, trading_class=None):
        """Every listed month of a product, as IBKR's reqContractDetails
        with no month would answer: (contracts, None) or ([], why)."""
        found = [dict(c) for c in self.contracts.values()
                 if c['symbol'] == str(ib_symbol).upper()
                 and (exchange is None or c['exchange'] == exchange)
                 and (trading_class is None
                      or c['trading_class'] == trading_class)]
        for contract in found:
            contract.pop('_base', None)
            contract.pop('_vol', None)
            contract['days_left'] = contracts.days_left(
                contract['last_trade_date'])
        found = sorted((c for c in found
                        if c['days_left'] is None or c['days_left'] >= 0),
                       key=lambda c: c['last_trade_date'])
        if not found:
            return [], f'no simulated contract for {ib_symbol} on {exchange}'
        return found, None

    def all_months(self, ib_symbol, exchange=None, trading_class=None,
                   back_months=30):
        """The listed months AND the expired ones of the last
        `back_months`, as IBKR answers with includeExpired."""
        live = [c for c in self.contracts.values()
                if c['symbol'] == str(ib_symbol).upper()
                and (exchange is None or c['exchange'] == exchange)
                and (trading_class is None
                     or c['trading_class'] == trading_class)]
        if not live:
            return [], f'no simulated contract for {ib_symbol} on {exchange}'
        template = live[0]
        row = catalogue.product(template['code']) or {}
        letters = row.get('active_months') or catalogue.MONTH_CODES
        year, month = self.today.year, self.today.month + 1
        for _ in range(back_months):
            month -= 1
            if month < 1:
                month, year = 12, year - 1
            letter = catalogue.MONTH_CODES[month - 1]
            if letter not in letters:
                continue
            last_day = datetime.date(year, month, 26)
            if last_day >= self.today:
                continue
            con_id = (EXPIRED_BASE + live[0]['con_id'] % 10000 * 10000
                      + (year % 100) * 12 + month)
            if con_id not in self._expired:
                self._expired[con_id] = dict(
                    template, con_id=con_id,
                    local_symbol=f'{template["code"]}{letter}{str(year)[-1]}',
                    contract_month=f'{year}{month:02d}',
                    last_trade_date=last_day.strftime('%Y%m%d'),
                    volume=0, open_interest=0, expired=True)
        found = [dict(c) for c in live] + [
            dict(c) for c in self._expired.values()
            if c['symbol'] == template['symbol']
            and c['trading_class'] == template['trading_class']]
        for contract in found:
            contract.pop('_base', None)
            contract.pop('_vol', None)
        found.sort(key=lambda c: c['last_trade_date'])
        return found, None

    def history_between(self, symbol, timeframe_min, start, end):
        """Bars of any month, live or expired, between two times: the
        product group's slow driver, the product's own wander and a
        quicker mean-reverting part per contract - so related products
        and calendar months make spreads that revert, as the live
        simulation's do. Deterministic: the same bars every time."""
        contract = self._contract(symbol)
        if contract is None:
            return None, f'no simulated contract {symbol}'
        step = int(timeframe_min) * 60
        group = contract.get('group') or 'x'
        product = contract.get('code') or 'x'
        con_id = contract['con_id']
        rng = random.Random(zlib.crc32(f'{group}/g'.encode()))
        waves = [(rng.uniform(0.02, 0.10), 2 * math.pi /
                  rng.uniform(5, 120) / 86400.0, rng.uniform(0, 6.3))
                 for _ in range(6)]
        own = random.Random(zlib.crc32(f'{product}/p'.encode()))
        drift = [(own.uniform(0.005, 0.02), 2 * math.pi /
                  own.uniform(10, 200) / 86400.0, own.uniform(0, 6.3))
                 for _ in range(3)]
        quick = random.Random(con_id)
        fast = [(quick.uniform(0.002, 0.006), 2 * math.pi /
                 quick.uniform(0.3, 4.0) / 86400.0, quick.uniform(0, 6.3))
                for _ in range(4)]
        vol = contract['_vol'] / 0.012
        basis = 0.0001 * (int(contract.get('contract_month') or 0) % 100)
        bars = []
        at = int(start) // step * step
        while at < end:
            if at >= start and ((at // 86400) + 3) % 7 < 5:   # Mon-Fri
                level = sum(a * math.sin(w * at + p) for a, w, p in waves)
                level = level * vol + sum(a * math.sin(w * at + p)
                                          for a, w, p in drift)
                level += sum(a * math.sin(w * at + p) for a, w, p in fast)
                noise = random.Random(con_id * 1000003 + at).gauss(0, 0.0008)
                price = contract['_base'] * math.exp(level + basis + noise)
                tick = contract['min_tick']
                price = round(round(price / tick) * tick, 9)
                bars.append({'time': at, 'open': price, 'high': price,
                             'low': price, 'close': price, 'volume': 0})
            at += step
        return (bars or None), ('MIDPOINT' if bars else 'no bars')

    def continuous_daily(self, symbol, years=7):
        """Years of daily closes of the product behind `symbol`, as
        IBKR's continuous future would give them: the product's slow
        wander, its group's driver and a SEASON (a yearly swing of its
        own), so the History panel has something to find. Deterministic."""
        contract = self._contract(symbol)
        if contract is None:
            return None, f'no simulated contract {symbol}'
        product = contract.get('code') or 'x'
        group = contract.get('group') or 'x'
        rng = random.Random(zlib.crc32(f'{group}/g'.encode()))
        waves = [(rng.uniform(0.02, 0.10), 2 * math.pi /
                  rng.uniform(20, 400) / 86400.0, rng.uniform(0, 6.3))
                 for _ in range(4)]
        own = random.Random(zlib.crc32(f'{product}/season'.encode()))
        season = (own.uniform(0.03, 0.08), own.uniform(0, 6.3))
        drift = [(own.uniform(0.01, 0.04), 2 * math.pi /
                  own.uniform(30, 600) / 86400.0, own.uniform(0, 6.3))
                 for _ in range(3)]
        year = 365.25 * 86400.0
        end = int(self.clock()) // 86400 * 86400
        start = end - int(max(1, min(int(years), 20)) * year)
        bars = []
        for at in range(start, end, 86400):
            if ((at // 86400) + 3) % 7 >= 5:             # weekend
                continue
            level = sum(a * math.sin(w * at + p) for a, w, p in waves)
            level += sum(a * math.sin(w * at + p) for a, w, p in drift)
            level += season[0] * math.sin(2 * math.pi * at / year
                                          + season[1])
            noise = random.Random(zlib.crc32(
                f'{product}/{at}'.encode())).gauss(0, 0.006)
            price = contract['_base'] * math.exp(level + noise)
            bars.append({'time': at, 'close': round(price, 6)})
        return bars, {'source': 'simulated continuous future',
                      'first': bars[0]['time'] if bars else None,
                      'product': f'{contract["symbol"]} ({product})'}

    def contract(self, con_id):
        found = self._contract(con_id)
        if found is None:
            return None
        return {k: v for k, v in found.items() if not k.startswith('_')}
