"""The Interactive Brokers PRICE module - the one module that imports the
IB library (`ib_async`), and it reads prices and contracts only.

It stands where W3's exchange broker and stream stood, for PRICES ONLY. It
connects to IB Gateway (the default) or TWS on this machine, READ-ONLY
(`readonly=True`, and no orders or positions fetched at start), and
`tests/test_no_order_path.py` fails the build if any order call appears
here or anywhere else. No IBKR password exists in this program: the
trader logs into IB Gateway / TWS themselves.

THREADING. `ib_async` runs on an asyncio loop. This module owns one,
on a thread of its own, and the desk's synchronous code calls in through
`_run` (a coroutine run on that loop and waited for). Tickers are
updated on that loop; reading their fields from the desk's thread is a
plain attribute read.

WHAT IT SAYS. A leg with no prices says why, in IBKR's words
(`feed_state`):

    354, 10090         REFUSED     market-data subscription missing
    200                NO_SUCH_CONTRACT
    10167, 10168       REFUSED     delayed data offered - never used
    1100, 2110         NO_SESSION  IBKR is not connected
    no bid and no ask  EMPTY       nobody is quoting it
    prices arriving    LIVE        (an unchanged price on a live line
                                    reads "LIVE · unchanged Ns", never a
                                    red STALE)

CONNECTION LIFE. Connect at start, reconnect with backoff, and on 1101 /
1102 (connection restored) or a reconnect, request every subscription
again. IB Gateway and TWS restart daily; this rides through it with no
restart of its own.

HISTORY. `reqHistoricalData` with whatToShow MIDPOINT, falling back to
BID_ASK (whose bars' mid is the average of the bid and ask bars) where
IBKR serves no MIDPOINT for a contract - and `history_source` says which
was used. Requests are PACED (IBKR allows about 6 per 2 seconds and 60 per
10 minutes): they queue, and while one waits the feed says "IBKR pacing
— waiting". They never fail for pacing.

LINES. IBKR streams a limited number of market-data lines at once (100
on most accounts). `line_count` says how many are in use.
"""

import asyncio
import datetime
import logging
import threading
import time
from types import SimpleNamespace

import ib_async

from . import contracts as contract_math

#: IBKR's codes, and what each means for a leg's prices.
REFUSED_CODES = {354, 10090, 10167, 10168, 10186, 10197}
NO_CONTRACT_CODES = {200}
NO_SESSION_CODES = {1100, 2110}
RESTORED_CODES = {1101, 1102}
PACING_CODES = {162, 420}
#: 2104 / 2106 / 2158 OK; 2103 / 2105 / 2157 broken: the data farms.
FARM_OK = {2104, 2106, 2158, 2107, 2108}
FARM_BROKEN = {2103, 2105, 2157}

#: How long a subscribed leg may show neither a bid nor an ask before
#: it is EMPTY ("nobody is quoting it") rather than still arriving.
EMPTY_AFTER_SEC = 8.0

#: Market data type 1: REAL-TIME. Never 3 (delayed).
REALTIME = 1

#: Bar sizes IBKR accepts, by minutes.
#: Months asked for today's volume / open interest when a product is
#: listed. Each is a market-data line while it is asked, and IBKR's limit
#: (100 on most accounts) is shared with the engine's live prices: asking
#: for all 120-odd CL months got "Error 101 Max number of tickers has
#: been reached" for most of them. The liquid month is a near one.
LIQUIDITY_MONTHS = 8

#: Long histories are asked for in pieces IBKR answers quickly: a 44-day
#: request of 15-minute bars timed out again and again on a live Gateway
#: (IBKR's own guideline for bars under 30 minutes is a week a request).
#: (largest bar in minutes, days a request)
HISTORY_CHUNKS = ((1, 1), (5, 3), (30, 7), (240, 30))

BAR_SIZES = {1: '1 min', 2: '2 mins', 3: '3 mins', 5: '5 mins',
             10: '10 mins', 15: '15 mins', 20: '20 mins', 30: '30 mins',
             60: '1 hour', 120: '2 hours', 240: '4 hours', 480: '8 hours',
             1440: '1 day'}


def _bar_epoch(bar):
    """A bar's time as UTC epoch seconds, whatever IBKR stamped it with."""
    stamp = bar.date
    if isinstance(stamp, datetime.datetime):
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=datetime.timezone.utc)
        return int(stamp.timestamp())
    if isinstance(stamp, datetime.date):
        return int(datetime.datetime(stamp.year, stamp.month, stamp.day,
                                     tzinfo=datetime.timezone.utc)
                   .timestamp())
    return int(stamp)


def default_factory():
    return ib_async.IB()


class Pacer:
    """IBKR's historical-data pacing: at most `burst` requests in
    `burst_sec`, and `window` in `window_sec`. `wait()` says how long to
    wait before the next one may go (0 now)."""

    def __init__(self, burst=5, burst_sec=2.0, window=55, window_sec=600.0,
                 clock=time.monotonic, violation_sec=15.0):
        self.burst, self.burst_sec = burst, burst_sec
        self.window, self.window_sec = window, window_sec
        self.clock = clock
        self.violation_sec = violation_sec
        self.sent = []
        self.blocked_until = 0.0
        #: How many times IBKR has said "pacing violation".
        self.violations = 0

    def wait(self):
        now = self.clock()
        self.sent = [t for t in self.sent if now - t < self.window_sec]
        waits = [max(0.0, self.blocked_until - now)]
        recent = [t for t in self.sent if now - t < self.burst_sec]
        if len(recent) >= self.burst:
            waits.append(self.burst_sec - (now - recent[0]))
        if len(self.sent) >= self.window:
            waits.append(self.window_sec - (now - self.sent[0]))
        return max(waits)

    def mark(self):
        self.sent.append(self.clock())

    def violated(self, seconds=None):
        """IBKR said pacing violation: hold everything for a while."""
        self.violations += 1
        self.blocked_until = self.clock() + (
            self.violation_sec if seconds is None else seconds)


class IBFeed:
    """One IB Gateway / TWS connection, prices and contracts only."""

    #: History bars are stamped in UTC epoch seconds.
    bars_utc = True

    def __init__(self, account=None, client_id_offset=0, ib_factory=None,
                 clock=time.time, reconnect_max_sec=30.0, start=True,
                 connect_timeout=6.0, reconnect_start_sec=1.0):
        self.account = account or SimpleNamespace(
            name='ibkr', app='GATEWAY', host='127.0.0.1', port=4001,
            client_id=17, paper=False)
        self.client_id = int(getattr(self.account, 'client_id', 17)) \
            + int(client_id_offset)
        self.factory = ib_factory or default_factory
        self.clock = clock
        self.connect_timeout = connect_timeout
        self.reconnect_max_sec = reconnect_max_sec
        self.reconnect_start_sec = reconnect_start_sec
        self.ib = None
        self.connected = False
        self.last_error = None
        self.last_visible = {}
        #: conId -> contract dict (from reqContractDetails)
        self._details = {}
        #: conId -> ib_async Contract
        self._contracts = {}
        #: conId -> Ticker
        self._tickers = {}
        #: conId -> (when subscribed)
        self._subscribed_at = {}
        #: conId -> {'state', 'code', 'text', 'at'}
        self._errors = {}
        #: conId -> (bid, ask, when that pair last CHANGED)
        self._last_change = {}
        #: reqId -> conId, for errors that name only the request
        self._req_con = {}
        self.farms = {}
        self.session_error = None
        self.server_version = None
        self.accounts = []
        self.history_source = {}
        #: conId -> IBKR's last word on a history request that came back
        #: empty ("162 ... HMDS query returned no data"). Kept apart from
        #: `_errors`, which is the LIVE price's state.
        self.history_errors = {}
        self.pacing_note = None
        # IBKR's 60-requests-in-10-minutes rule is for bars of 30 seconds
        # or less, which this desk never asks for. Applied to every
        # request it made Pair checks wait minutes on a live Gateway for
        # a limit IBKR was not applying. The burst rule, and IBKR's own
        # "pacing violation", still hold everything up.
        self.pacer = Pacer(window=10 ** 6)
        self._wanted = set()
        self._stop = False
        self._loop = None
        self._thread = None
        self._lock = threading.Lock()
        if start:
            self._start_loop()

    # -- the loop ---------------------------------------------------------

    def _start_loop(self):
        self._loop = asyncio.new_event_loop()
        ready = threading.Event()

        def run():
            asyncio.set_event_loop(self._loop)
            ready.set()
            self._loop.run_forever()
        self._thread = threading.Thread(target=run, daemon=True,
                                        name='ibkr-feed')
        self._thread.start()
        ready.wait(5)

    def _run(self, coro, timeout=30.0):
        """Run a coroutine on the feed's loop and wait for its answer."""
        future = asyncio.run_coroutine_threadsafe(coro, self._loop)
        return future.result(timeout)

    def _call(self, fn, *args, timeout=10.0):
        """Run a plain function on the feed's loop and wait."""
        async def wrapper():
            return fn(*args)
        return self._run(wrapper(), timeout)

    # -- connection -------------------------------------------------------

    def initialize(self):
        """Connect, read-only. True when IBKR answered."""
        try:
            return self._run(self._connect(), timeout=self.connect_timeout
                             + 5.0)
        except Exception as e:
            self.last_error = str(e) or type(e).__name__
            self.connected = False
            self._schedule_reconnect()
            return False

    async def _connect(self):
        if self.ib is None:
            self.ib = self.factory()
            self.ib.errorEvent += self._on_error
            self.ib.disconnectedEvent += self._on_disconnected
        host = getattr(self.account, 'host', '127.0.0.1')
        port = int(getattr(self.account, 'port', 4001))
        try:
            fetch = ib_async.StartupFetch(0)
        except Exception:
            fetch = 0
        try:
            await self.ib.connectAsync(host, port, clientId=self.client_id,
                                       timeout=self.connect_timeout,
                                       readonly=True, fetchFields=fetch)
        except Exception as e:
            self.connected = False
            self.last_error = (f'nothing answered on {host}:{port} '
                               f'({type(e).__name__}: {e})')
            raise
        self.connected = bool(self.ib.isConnected())
        if not self.connected:
            self.last_error = f'nothing answered on {host}:{port}'
            return False
        self.last_error = None
        self.session_error = None
        try:
            self.server_version = self.ib.client.serverVersion()
        except Exception:
            self.server_version = None
        try:
            self.accounts = list(self.ib.managedAccounts() or [])
        except Exception:
            self.accounts = []
        # REAL-TIME only. A delayed line offered instead is REFUSED.
        self.ib.reqMarketDataType(REALTIME)
        for con_id in list(self._wanted):
            await self._subscribe(con_id, again=True)
        logging.info('IBKR connected on %s:%s (client %s, server %s)%s',
                     host, port, self.client_id, self.server_version,
                     ' - PAPER' if self.is_paper else '')
        return True

    def _on_disconnected(self):
        self.connected = False
        if self._stop:
            # Closed by us (a Test, a picker request done): nothing to
            # reconnect, and nothing to warn about.
            logging.info('IBKR connection closed')
            return
        self.session_error = {'state': 'NO_SESSION', 'code': None,
                              'text': 'IBKR disconnected — is IB Gateway / '
                                      'TWS running and logged in?'}
        logging.warning('IBKR disconnected - reconnecting with backoff')
        self._schedule_reconnect()

    def _schedule_reconnect(self):
        if self._stop or self._loop is None:
            return
        if getattr(self, '_reconnecting', False):
            return
        self._reconnecting = True

        async def again():
            delay = self.reconnect_start_sec
            try:
                while not self._stop and not self.connected:
                    await asyncio.sleep(delay)
                    try:
                        await self._connect()
                    except Exception as e:
                        self.last_error = str(e)
                    delay = min(delay * 2.0, self.reconnect_max_sec)
            finally:
                self._reconnecting = False
        asyncio.run_coroutine_threadsafe(again(), self._loop)

    def shutdown(self):
        self._stop = True
        try:
            if self.ib is not None:
                self._call(self.ib.disconnect, timeout=5.0)
        except Exception:
            pass
        self.connected = False
        if self._loop is not None:
            self._loop.call_soon_threadsafe(self._loop.stop)

    def is_alive(self):
        return bool(self.connected and self.ib is not None
                    and self.ib.isConnected())

    @property
    def is_paper(self):
        if self.accounts:
            return all(str(a).upper().startswith('D') for a in self.accounts)
        return None

    def connection_info(self):
        port = int(getattr(self.account, 'port', 0) or 0)
        app = {4001: 'GATEWAY', 4002: 'GATEWAY', 7496: 'TWS',
               7497: 'TWS'}.get(port, getattr(self.account, 'app', None))
        return {'app': app, 'server_version': self.server_version,
                'paper': self.is_paper, 'farms': dict(self.farms),
                'connected': self.is_alive(), 'port': port,
                'client_id': self.client_id, 'read_only': True,
                'error': self.last_error}

    def server_time_offset_sec(self):
        from .session import exchange_offset_sec
        return exchange_offset_sec(self.clock())

    def terminal_report(self):
        return {'library': True, 'terminal': self.is_alive(),
                'logged_in': self.is_alive(), 'app': 'IBKR',
                'read_only': True, 'error': self.last_error}

    # -- errors -------------------------------------------------------------

    def _on_error(self, req_id, code, text, contract=None, *rest):
        try:
            code = int(code)
        except (TypeError, ValueError):
            return
        text = str(text or '')
        combos = getattr(self, '_combo_errors', None)
        if combos is not None and getattr(contract, 'secType', '') == 'BAG' \
                and getattr(contract, 'symbol', None) in combos:
            # A combo asked for by `combo_quote`: IBKR's words kept for it.
            combos[contract.symbol] = f'{code} {text}'
        con_id = getattr(contract, 'conId', None) or self._req_con.get(
            req_id)
        if code in FARM_OK or code in FARM_BROKEN:
            farm = text.split(':')[-1].strip() or str(code)
            self.farms[farm] = 'OK' if code in FARM_OK else 'BROKEN'
            return
        if code in NO_SESSION_CODES:
            self.session_error = {'state': 'NO_SESSION', 'code': code,
                                  'text': f'IBKR is not connected ({code} '
                                          f'{text})'}
            return
        if code in RESTORED_CODES:
            self.session_error = None
            logging.info('IBKR connection restored (%s) - subscribing '
                         'again', code)
            asyncio.ensure_future(self._resubscribe_all())
            return
        if code in PACING_CODES:
            if code == 162 and 'pacing' not in text.lower():
                # 162 is ALSO IBKR's answer "HMDS query returned no
                # data" (an expired month with no MIDPOINT, say) and "no
                # market data permissions". That is an ANSWER, not a
                # pacing violation: holding every history request for
                # it - and asking the same empty question again - froze
                # the Algo's own candle reads.
                if con_id is not None:
                    self.history_errors[con_id] = f'{code} {text}'
                return
            self.pacer.violated()
            self.pacing_note = 'IBKR pacing — waiting'
            return
        if con_id is None:
            return
        if code in REFUSED_CODES:
            exchange = (self._details.get(con_id) or {}).get('exchange') \
                or getattr(contract, 'exchange', '') or ''
            if code in (10167, 10168):
                words = (f'IBKR offered DELAYED data for {exchange} - it is '
                         f'never used; subscribe to real-time in Client '
                         f'Portal ({code})')
            else:
                words = (f'IBKR market-data subscription missing for '
                         f'{exchange} — subscribe in Client Portal ({code}: '
                         f'{text})')
            self._errors[con_id] = {'state': 'REFUSED', 'code': code,
                                    'text': words, 'at': self.clock()}
        elif code in NO_CONTRACT_CODES:
            self._errors[con_id] = {
                'state': 'NO_SUCH_CONTRACT', 'code': code,
                'text': f'IBKR does not know this contract ({code}: '
                        f'{text})', 'at': self.clock()}

    async def _resubscribe_all(self):
        for con_id in list(self._wanted):
            await self._subscribe(con_id, again=True)

    # -- contracts ------------------------------------------------------------

    @staticmethod
    def _detail_dict(details):
        c = details.contract
        return {
            'con_id': c.conId, 'symbol': c.symbol,
            'local_symbol': c.localSymbol, 'trading_class': c.tradingClass,
            'exchange': c.exchange or c.primaryExchange,
            'currency': c.currency,
            'multiplier': c.multiplier or None,
            'price_magnifier': getattr(details, 'priceMagnifier', 1) or 1,
            'min_tick': getattr(details, 'minTick', None) or None,
            'contract_month': getattr(details, 'contractMonth', '') or None,
            'last_trade_date': c.lastTradeDateOrContractMonth or None,
            'real_expiration': getattr(details, 'realExpirationDate', '')
            or None,
            'hours': getattr(details, 'tradingHours', '') or None,
            'liquid_hours': getattr(details, 'liquidHours', '') or None,
            'time_zone': getattr(details, 'timeZoneId', '') or None,
            'long_name': getattr(details, 'longName', '') or None,
            'sec_type': c.secType,
        }

    def _con_id(self, symbol):
        try:
            return int(str(symbol).strip())
        except (TypeError, ValueError):
            return None

    async def _resolve(self, con_id):
        if con_id in self._contracts:
            return self._contracts[con_id]
        found = await self.ib.reqContractDetailsAsync(
            ib_async.Contract(conId=con_id))
        if not found:
            self._errors[con_id] = {
                'state': 'NO_SUCH_CONTRACT', 'code': 200,
                'text': f'IBKR does not know contract {con_id}',
                'at': self.clock()}
            return None
        details = found[0]
        self._details[con_id] = self._detail_dict(details)
        self._contracts[con_id] = details.contract
        return details.contract

    def contract(self, con_id):
        con_id = self._con_id(con_id)
        if con_id is None:
            return None
        if con_id not in self._details and self.is_alive():
            try:
                self._run(self._resolve(con_id), timeout=15.0)
            except Exception as e:
                self.last_error = str(e)
        return self._details.get(con_id)

    def contract_months(self, ib_symbol, exchange=None, trading_class=None,
                        today=None):
        """Every listed month of a product, as IBKR answers
        `reqContractDetails` with no month: (contracts sorted by expiry,
        expired ones dropped, None) or ([], why)."""
        if not self.is_alive():
            return [], 'IBKR is not connected'

        async def ask():
            query = ib_async.Future(symbol=str(ib_symbol).upper(),
                                    exchange=exchange or '')
            if trading_class:
                query.tradingClass = trading_class
            return await self.ib.reqContractDetailsAsync(query)
        try:
            found = self._run(ask(), timeout=30.0)
        except Exception as e:
            return [], f'IBKR did not answer: {e}'
        rows = []
        for details in found or ():
            row = self._detail_dict(details)
            self._details[row['con_id']] = row
            self._contracts[row['con_id']] = details.contract
            left = contract_math.days_left(row['last_trade_date'], today)
            if left is not None and left < 0:
                continue                         # expired: never offered
            row['days_left'] = left
            rows.append(row)
        rows.sort(key=lambda r: str(r.get('last_trade_date') or ''))
        if not rows:
            where = f' on {exchange}' if exchange else ''
            return [], f'IBKR lists no future {ib_symbol}{where}'
        return rows, None

    def all_months(self, ib_symbol, exchange=None, trading_class=None):
        """Every month of a product IBKR still knows, EXPIRED ones
        included (IBKR keeps expired futures for about two years), for a
        long backtest: (contracts sorted by last trade date, None) or
        ([], why). The contracts are kept with `includeExpired`, so their
        history can be asked for. Nothing here is subscribed."""
        if not self.is_alive():
            return [], 'IBKR is not connected'

        async def ask():
            query = ib_async.Future(symbol=str(ib_symbol).upper(),
                                    exchange=exchange or '')
            query.includeExpired = True
            if trading_class:
                query.tradingClass = trading_class
            return await self.ib.reqContractDetailsAsync(query)
        try:
            found = self._run(ask(), timeout=60.0)
        except Exception as e:
            return [], f'IBKR did not answer: {e}'
        rows = []
        for details in found or ():
            row = self._detail_dict(details)
            contract = details.contract
            try:
                contract.includeExpired = True
            except Exception:
                pass
            self._details.setdefault(row['con_id'], row)
            self._contracts.setdefault(row['con_id'], contract)
            rows.append(row)
        rows.sort(key=lambda r: str(r.get('last_trade_date') or ''))
        if not rows:
            where = f' on {exchange}' if exchange else ''
            return [], f'IBKR lists no future {ib_symbol}{where}'
        return rows, None

    def history_between(self, symbol, timeframe_min, start, end):
        """Bars of one contract between `start` and `end` (UTC epoch
        seconds), oldest first, read backwards from `end` in the pieces
        IBKR answers - for an expired contract too, once `all_months`
        has listed it. The MID where IBKR has it (MIDPOINT, then
        BID_ASK); an expired month IBKR keeps only TRADES for is read
        from them and SAID: (bars, source) or (None, why)."""
        con_id = self._con_id(symbol)
        if con_id is None:
            return None, f'not a contract id: {symbol}'
        if not self.is_alive():
            return None, 'IBKR is not connected'
        size = BAR_SIZES.get(int(timeframe_min))
        if size is None:
            return None, f'IBKR has no {timeframe_min}-minute bars'
        step = None
        for largest, chunk in HISTORY_CHUNKS:
            if int(timeframe_min) <= largest:
                step = chunk
                break
        step = step or 365
        tried = []
        for what in ('MIDPOINT', 'BID_ASK', 'TRADES'):
            seen = {}
            stop = float(end)
            while stop > float(start):
                at = datetime.datetime.fromtimestamp(stop,
                                                     datetime.timezone.utc)
                piece = self._history(con_id, f'{step} D', size, what,
                                      end=at)
                if not piece:
                    break
                for bar in piece:
                    seen.setdefault(_bar_epoch(bar), bar)
                first = min(_bar_epoch(bar) for bar in piece)
                if first >= stop:
                    break
                stop = first
            if not seen:
                tried.append(what)
                continue
            out = []
            for at in sorted(seen):
                if not float(start) <= at < float(end):
                    continue
                bar = seen[at]
                if what == 'BID_ASK':
                    mid = (float(bar.open) + float(bar.close)) / 2.0
                    row = {'open': mid, 'high': float(bar.high),
                           'low': float(bar.low), 'close': mid}
                else:
                    row = {'open': float(bar.open), 'high': float(bar.high),
                           'low': float(bar.low), 'close': float(bar.close)}
                row.update(time=at, volume=getattr(bar, 'volume', 0) or 0)
                out.append(row)
            if out:
                return out, what
            tried.append(what)
        detail = self._errors.get(con_id) or {}
        why = (self.history_errors.get(con_id) or detail.get('text')
               or self.last_error or 'no bars')
        return None, (f'IBKR returned no history ({", ".join(tried)}) for '
                      f'contract {con_id}: {why}')

    # -- prices ------------------------------------------------------------------

    async def _subscribe(self, con_id, again=False):
        contract = await self._resolve(con_id)
        if contract is None:
            return None
        if again and con_id in self._tickers:
            try:
                self.ib.cancelMktData(contract)
            except Exception:
                pass
            self._tickers.pop(con_id, None)
        if con_id not in self._tickers:
            # Generic tick 588: futures open interest, the liquidity hint.
            ticker = self.ib.reqMktData(contract, '588', False, False)
            self._tickers[con_id] = ticker
            self._subscribed_at[con_id] = self.clock()
            req_id = getattr(ticker, 'reqId', None)
            if req_id is not None:
                self._req_con[req_id] = con_id
            self._errors.pop(con_id, None)
        return self._tickers[con_id]

    def _ensure(self, con_id):
        self._wanted.add(con_id)
        if con_id in self._tickers or not self.is_alive():
            return self._tickers.get(con_id)
        try:
            return self._run(self._subscribe(con_id), timeout=15.0)
        except Exception as e:
            self.last_error = str(e)
            return None

    @staticmethod
    def _price(value):
        try:
            value = float(value)
        except (TypeError, ValueError):
            return None
        if value != value or value <= 0:            # NaN, -1, 0
            return None
        return value

    def symbol_tick(self, symbol):
        con_id = self._con_id(symbol)
        if con_id is None:
            return None
        ticker = self._ensure(con_id)
        if ticker is None or not self.is_alive():
            return None
        if con_id in self._errors:
            return None
        if getattr(ticker, 'marketDataType', REALTIME) not in (REALTIME,
                                                               None):
            # Delayed or frozen offered: never used.
            self._errors[con_id] = {
                'state': 'REFUSED', 'code': 10167,
                'text': 'IBKR offered delayed data - it is never used',
                'at': self.clock()}
            return None
        bid = self._price(ticker.bid)
        ask = self._price(ticker.ask)
        if bid is None or ask is None:
            return None
        now = self.clock()
        last = self._last_change.get(con_id)
        if last is None or (last[0], last[1]) != (bid, ask):
            self._last_change[con_id] = (bid, ask, now)
        self.last_visible[str(con_id)] = True
        stamp = getattr(ticker, 'time', None)
        return SimpleNamespace(
            bid=bid, ask=ask, last=self._price(ticker.last),
            time=(stamp.timestamp() if hasattr(stamp, 'timestamp')
                  else now),
            bid_size=self._price(ticker.bidSize),
            ask_size=self._price(ticker.askSize))

    def feed_state(self, symbol):
        """Why this leg has (or has no) prices, in IBKR's words."""
        con_id = self._con_id(symbol)
        if not self.is_alive() or self.session_error:
            return dict(self.session_error or {
                'state': 'NO_SESSION', 'code': None,
                'text': 'IBKR is not connected — is IB Gateway / TWS '
                        'running and logged in?'})
        if con_id is None:
            return {'state': 'NO_SUCH_CONTRACT', 'code': None,
                    'text': f'{symbol} is not an IBKR conId'}
        if con_id in self._errors:
            return dict(self._errors[con_id])
        ticker = self._tickers.get(con_id)
        if ticker is None:
            return {'state': 'WAITING', 'code': None,
                    'text': 'not subscribed yet'}
        bid = self._price(ticker.bid)
        ask = self._price(ticker.ask)
        if bid is None and ask is None:
            since = self.clock() - self._subscribed_at.get(con_id,
                                                           self.clock())
            if since < EMPTY_AFTER_SEC:
                return {'state': 'WAITING', 'code': None,
                        'text': 'waiting for the first price'}
            return {'state': 'EMPTY', 'code': None,
                    'text': 'IBKR answered with no bid and no ask — nobody '
                            'is quoting it'}
        if bid is None or ask is None:
            return {'state': 'EMPTY', 'code': None,
                    'text': 'only one side is quoted — '
                            + ('no bid' if bid is None else 'no ask')}
        last = self._last_change.get(con_id)
        unchanged = None if last is None else self.clock() - last[2]
        words = 'LIVE' if not unchanged or unchanged < 1 else \
            f'LIVE · unchanged {unchanged:.0f}s'
        return {'state': 'LIVE', 'code': None, 'text': words,
                'unchanged_sec': unchanged}

    def resubscribe(self, symbol):
        con_id = self._con_id(symbol)
        if con_id is None or not self.is_alive():
            return None
        try:
            self._run(self._subscribe(con_id, again=True), timeout=15.0)
        except Exception as e:
            self.last_error = str(e)
            return None
        return self.symbol_tick(symbol)

    def line_count(self):
        return (len(self._tickers),
                int(getattr(self.account, 'line_limit', 0) or 100))

    def session_stats(self, symbol):
        con_id = self._con_id(symbol)
        ticker = self._tickers.get(con_id)
        if ticker is None:
            return None
        volume = self._price(getattr(ticker, 'volume', None))
        interest = self._price(getattr(ticker, 'futuresOpenInterest', None))
        if volume is None and interest is None:
            return None
        return {'symbol': symbol, 'volume': volume,
                'open_interest': interest}

    def liquidity(self, con_ids, wait=2.5):
        """Today's volume and open interest per contract (generic tick
        588 for futures open interest), from a short subscription of
        each month not already streaming. {conId: {'volume',
        'open_interest'}} - None where IBKR gave nothing, never 0."""
        if not self.is_alive():
            return {}
        added = []
        con_ids = list(con_ids)
        asked = con_ids[:LIQUIDITY_MONTHS]

        async def subscribe():
            for con_id in asked:
                if con_id not in self._tickers:
                    await self._subscribe(con_id)
                    added.append(con_id)
        self._run(subscribe(), timeout=30.0)
        time.sleep(wait)
        out = {}
        for con_id in con_ids:
            ticker = self._tickers.get(con_id) if con_id in asked else None
            out[con_id] = {
                'volume': self._price(getattr(ticker, 'volume', None)),
                'open_interest': self._price(
                    getattr(ticker, 'futuresOpenInterest', None))}

        def cancel():
            for con_id in added:
                contract = self._contracts.get(con_id)
                if contract is not None and con_id not in self._wanted:
                    self.ib.cancelMktData(contract)
                    self._tickers.pop(con_id, None)
        self._call(cancel)
        return out

    def combo_tick(self, front, back, wait=6.0):
        """IBKR's quote for a CALENDAR as ONE instrument (secType BAG:
        +1 front, -1 back), beside the two outrights' implied spread.
        For VERIFYING whether IBKR's combo is the exchange-listed spread
        book before it is ever offered as a one-instrument pair (see
        tools/bag_check.py). Market data only. The legs' BUY/SELL are
        how IBKR DEFINES a combo's direction, not orders."""
        if not self.is_alive():
            return {'ok': False, 'error': self.last_error or
                    'IBKR is not connected'}
        front, back = int(front), int(back)

        async def subscribe():
            first = await self._resolve(front)
            second = await self._resolve(back)
            if first is None or second is None:
                return None
            exchange = first.exchange or second.exchange
            combo = ib_async.Contract(
                secType='BAG', symbol=first.symbol, exchange=exchange,
                currency=first.currency,
                comboLegs=[ib_async.ComboLeg(conId=front, ratio=1,
                                             action='BUY',
                                             exchange=exchange),
                           ib_async.ComboLeg(conId=back, ratio=1,
                                             action='SELL',
                                             exchange=exchange)])
            ticker = self.ib.reqMktData(combo, '', False, False)
            await self._subscribe(front)
            await self._subscribe(back)
            return combo, ticker
        try:
            answer = self._run(subscribe(), timeout=30.0)
        except Exception as e:
            return {'ok': False, 'error': str(e)}
        if answer is None:
            return {'ok': False, 'error': 'IBKR does not know one of the '
                                          'two months'}
        combo, ticker = answer
        time.sleep(wait)
        tick_f = self.symbol_tick(front)
        tick_b = self.symbol_tick(back)
        out = {'ok': True,
               'combo_bid': self._price(ticker.bid)
               if ticker.bid == ticker.bid else None,
               'combo_ask': self._price(ticker.ask)
               if ticker.ask == ticker.ask else None,
               'front': self._details.get(front, {}).get('local_symbol'),
               'back': self._details.get(back, {}).get('local_symbol'),
               'implied_bid': (tick_f.bid - tick_b.ask
                               if tick_f and tick_b else None),
               'implied_ask': (tick_f.ask - tick_b.bid
                               if tick_f and tick_b else None)}
        # A calendar can trade at or below zero: read the raw prices.
        for field, value in (('combo_bid', ticker.bid),
                             ('combo_ask', ticker.ask)):
            try:
                value = float(value)
                out[field] = None if value != value else value
            except (TypeError, ValueError):
                out[field] = None
        self._call(lambda: self.ib.cancelMktData(combo))
        return out

    def combo_quote(self, buy, sell, symbols, exchange=None, wait=6.0):
        """IBKR's quote for an INTER-COMMODITY spread as ONE instrument
        (secType BAG: +1 `buy`, -1 `sell`, e.g. the HO - CL crack), and
        both legs' own bid / ask, for VERIFYING whether IBKR shows the
        exchange-listed spread book (tools/bag_check.py --vs). IBKR names
        an inter-commodity combo by its legs' symbols ("HO.CL"); each of
        `symbols` is tried in turn until one is quoted. Market data only:
        a combo leg's BUY / SELL is how IBKR DEFINES its direction, not
        an order. Returns {'ok', 'combo_bid', 'combo_ask', 'symbol',
        'tried': [(symbol, IBKR's words)], 'buy', 'sell'}."""
        if not self.is_alive():
            return {'ok': False, 'error': self.last_error or
                    'IBKR is not connected'}
        buy, sell = int(buy), int(sell)
        if not hasattr(self, '_combo_errors'):
            self._combo_errors = {}

        async def legs():
            first = await self._resolve(buy)
            second = await self._resolve(sell)
            if first is not None and second is not None:
                await self._subscribe(buy)
                await self._subscribe(sell)
            return first, second
        try:
            first, second = self._run(legs(), timeout=30.0)
        except Exception as e:
            return {'ok': False, 'error': str(e)}
        if first is None or second is None:
            return {'ok': False, 'error': 'IBKR does not know one of the '
                                          'two contracts'}
        where = exchange or first.exchange or second.exchange
        tried = []
        out = {'ok': True, 'combo_bid': None, 'combo_ask': None,
               'symbol': None}
        for symbol in symbols:
            def ask(symbol=symbol):
                combo = ib_async.Contract(
                    secType='BAG', symbol=symbol, exchange=where,
                    currency=first.currency,
                    comboLegs=[ib_async.ComboLeg(conId=buy, ratio=1,
                                                 action='BUY',
                                                 exchange=where),
                               ib_async.ComboLeg(conId=sell, ratio=1,
                                                 action='SELL',
                                                 exchange=where)])
                self._combo_errors[symbol] = None
                ticker = self.ib.reqMktData(combo, '', False, False)
                return combo, ticker

            async def subscribe():
                return ask()
            try:
                combo, ticker = self._run(subscribe(), timeout=30.0)
            except Exception as e:
                tried.append((symbol, str(e)))
                continue
            time.sleep(wait)
            values = []
            for value in (ticker.bid, ticker.ask):
                try:
                    value = float(value)
                    values.append(None if value != value else value)
                except (TypeError, ValueError):
                    values.append(None)
            said = self._combo_errors.pop(symbol, None)
            self._call(lambda combo=combo: self.ib.cancelMktData(combo))
            if values[0] is not None or values[1] is not None:
                out.update(combo_bid=values[0], combo_ask=values[1],
                           symbol=symbol)
                tried.append((symbol, 'quoted'))
                break
            tried.append((symbol, said or 'no quote in '
                          f'{wait:g} s, and no message from IBKR'))
        tick_b, tick_s = self.symbol_tick(buy), self.symbol_tick(sell)
        out.update(tried=tried, exchange=where,
                   buy={'local_symbol': self._details.get(buy, {})
                        .get('local_symbol'),
                        'bid': tick_b.bid if tick_b else None,
                        'ask': tick_b.ask if tick_b else None},
                   sell={'local_symbol': self._details.get(sell, {})
                         .get('local_symbol'),
                         'bid': tick_s.bid if tick_s else None,
                         'ask': tick_s.ask if tick_s else None})
        return out

    def depth(self, symbol):
        """Top of book only: the non-professional subscription."""
        return None

    # -- specs --------------------------------------------------------------------

    def ensure_symbol(self, symbol):
        detail = self.contract(symbol)
        if not detail:
            return None
        return SimpleNamespace(volume_min=1.0, volume_max=10000.0,
                               volume_step=1.0, point=detail.get('min_tick'),
                               trade_tick_size=detail.get('min_tick'))

    def symbol_report(self, symbol):
        con_id = self._con_id(symbol)
        if con_id is None:
            return {'symbol': symbol, 'found': False,
                    'error': f'{symbol!r} is not an IBKR conId - pick the '
                             f'contract from IBKR'}
        if not self.is_alive() and con_id not in self._details:
            return {'symbol': symbol, 'found': False,
                    'error': self.last_error or 'IBKR is not connected'}
        detail = self.contract(con_id)
        if not detail:
            error = (self._errors.get(con_id) or {}).get('text')
            return {'symbol': symbol, 'found': False,
                    'error': error or f'IBKR does not know contract '
                                      f'{con_id}'}
        tick = self.symbol_tick(con_id) if self.is_alive() else None
        return contract_math.report(detail, getattr(tick, 'bid', None),
                                    getattr(tick, 'ask', None))

    def find_symbols(self, pattern, limit=40):
        needle = str(pattern or '').upper()
        return [{'symbol': str(c['con_id']),
                 'description': c.get('local_symbol')}
                for c in self._details.values()
                if needle in str(c.get('local_symbol') or '').upper()][:limit]

    # -- history -------------------------------------------------------------------

    def rates(self, symbol, timeframe_min, count, days=None):
        """History bars of the MID, oldest first: MIDPOINT, or BID_ASK's
        mid where IBKR serves no MIDPOINT. None when IBKR has none.
        Paced: waits its turn, and says "IBKR pacing — waiting"."""
        con_id = self._con_id(symbol)
        if con_id is None or not self.is_alive():
            return None
        size = BAR_SIZES.get(int(timeframe_min))
        if size is None:
            return None
        minutes = int(timeframe_min) * int(count)
        if days is None:
            # Futures trade ~23 hours a day, five days a week.
            days = max(1, int(minutes / (60 * 23) * 7 / 5) + 2)
        for what in ('MIDPOINT', 'BID_ASK'):
            bars = self._history_span(con_id, days, int(timeframe_min),
                                      size, what)
            if bars:
                self.history_source[str(con_id)] = what
                out = []
                for bar in bars:
                    if what == 'BID_ASK':
                        mid = (float(bar.open) + float(bar.close)) / 2.0
                        row = {'open': mid, 'high': float(bar.high),
                               'low': float(bar.low), 'close': mid}
                    else:
                        row = {'open': float(bar.open),
                               'high': float(bar.high),
                               'low': float(bar.low),
                               'close': float(bar.close)}
                    at = _bar_epoch(bar)
                    row.update(time=at, volume=getattr(bar, 'volume', 0)
                               or 0)
                    out.append(row)
                return out[-int(count):]
        return None

    def _history_span(self, con_id, days, bar_min, size, what):
        """`days` of bars, in pieces IBKR answers quickly when the span
        is long for the bar size, newest piece first, each ending where
        the one after it began. Joined, oldest first, no bar twice."""
        step = None
        for largest, chunk in HISTORY_CHUNKS:
            if bar_min <= largest:
                step = chunk
                break
        if step is None or days <= step:
            duration = f'{min(days, 365)} D' if days < 365 else \
                f'{max(1, days // 365)} Y'
            return self._history(con_id, duration, size, what)
        seen = {}
        end = None
        left = days
        while left > 0:
            piece = self._history(con_id, f'{min(step, left)} D', size,
                                  what, end=end)
            if not piece:
                break
            older = [bar for bar in piece if _bar_epoch(bar) not in seen]
            for bar in older:
                seen[_bar_epoch(bar)] = bar
            if not older:
                break
            first = min(_bar_epoch(bar) for bar in piece)
            end = datetime.datetime.fromtimestamp(first,
                                                  datetime.timezone.utc)
            left -= step
        return [seen[at] for at in sorted(seen)] or None

    def _history(self, con_id, duration, size, what, max_wait=120.0,
                 tries=4, end=None):
        """One paced request; a request IBKR answered with a pacing
        violation is asked AGAIN once the wait is over - never failed."""
        for _ in range(tries):
            seen = self.pacer.violations
            bars = self._history_once(con_id, duration, size, what,
                                      max_wait, end)
            if self.pacer.violations == seen:
                return bars
            time.sleep(0.05)
        return None

    def _history_once(self, con_id, duration, size, what, max_wait,
                      end=None):
        waited = 0.0
        while True:
            pause = self.pacer.wait()
            if pause <= 0:
                break
            self.pacing_note = 'IBKR pacing — waiting'
            if waited > max_wait:
                return None
            time.sleep(min(pause, 1.0))
            waited += min(pause, 1.0)
        self.pacing_note = None
        self.pacer.mark()

        async def ask():
            contract = await self._resolve(con_id)
            if contract is None:
                return None
            return await self.ib.reqHistoricalDataAsync(
                contract, end or '', duration, size, what, False, 2)
        try:
            return self._run(ask(), timeout=90.0)
        except Exception as e:
            self.last_error = f'history: {e}'
            return None
