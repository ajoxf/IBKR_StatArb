"""A stand-in for IB Gateway / TWS, at the level `ib_async.IB` speaks -
as W3's ibkr_sim stood in for IBKR.

`FakeGateway` is the "machine": the contracts it lists, the prices it
streams, the exchanges it refuses, whether it is up. Its `factory()`
hands `ibtrader.ib_feed.IBFeed` an object with the parts of
`ib_async.IB` the feed uses - connectAsync, reqContractDetailsAsync,
reqMktData, cancelMktData, reqMarketDataType, reqHistoricalDataAsync,
managedAccounts, client.serverVersion, errorEvent, disconnectedEvent.

It has NO order methods, on purpose: a feed that reached for one would
raise AttributeError here, on top of failing tests/test_no_order_path.

Controls a test drives:

    gw.quote(con_id, bid, ask)       a price
    gw.refuse('NYMEX', 354)          market data refused on an exchange
    gw.delayed(con_id)               IBKR offers delayed data (10167)
    gw.drop() / gw.restore()         the daily restart, or a dead line
    gw.bars[con_id] = [...]          history; gw.no_midpoint.add(con_id)
    gw.pacing_next = 1               the next history request is paced
"""

import asyncio
import datetime
from types import SimpleNamespace

import ib_async


class Event:
    def __init__(self):
        self.handlers = []

    def __iadd__(self, handler):
        self.handlers.append(handler)
        return self

    def emit(self, *args):
        for handler in list(self.handlers):
            handler(*args)


class FakeTicker:
    def __init__(self, contract, req_id):
        self.contract = contract
        self.reqId = req_id
        self.bid = float('nan')
        self.ask = float('nan')
        self.bidSize = float('nan')
        self.askSize = float('nan')
        self.last = float('nan')
        self.volume = float('nan')
        self.futuresOpenInterest = float('nan')
        self.marketDataType = 1
        self.time = None


class FakeGateway:
    """The IB Gateway (or TWS) this test pretends is running."""

    def __init__(self, port=4001, accounts=('U1234567',), server_version=176):
        self.port = port
        self.up = True
        self.accounts = list(accounts)
        self.server_version = server_version
        self.contracts = {}                  # con_id -> contract dict
        self.prices = {}                     # con_id -> (bid, ask)
        self.combo_prices = {}               # (front, back) -> (bid, ask)
        self.refused = {}                    # exchange -> code
        self.delayed_ids = set()
        self.bars = {}
        self.no_midpoint = set()
        #: Contracts IBKR keeps only TRADES history for.
        self.trades_only = set()
        self.pacing_next = 0
        #: Answer a history request with only its duration's bars (off:
        #: every bar, as the older tests expect).
        self.honour_duration = False
        self.clients = []
        self.calls = []
        self.history_calls = []
        #: (symbol, trading class) -> conId of IBKR's continuous future;
        #: its daily bars live in `bars` like any contract's.
        self.contfut = {}
        #: conId -> where IBKR says its history starts (a datetime).
        self.head = {}
        self.loop = None

    # -- the catalogue ---------------------------------------------------

    def add_future(self, con_id, symbol, local_symbol, exchange,
                   multiplier, min_tick, last_trade_date, trading_class=None,
                   currency='USD', price_magnifier=1, contract_month=None,
                   hours='20261130:1700-20261201:1600',
                   liquid_hours='20261201:0830-20261201:1330',
                   expired=False):
        self.contracts[int(con_id)] = dict(expired=expired,
            con_id=int(con_id), symbol=symbol, local_symbol=local_symbol,
            exchange=exchange, multiplier=str(multiplier),
            min_tick=min_tick, last_trade_date=last_trade_date,
            trading_class=trading_class or symbol, currency=currency,
            price_magnifier=price_magnifier,
            contract_month=contract_month or last_trade_date[:6],
            hours=hours, liquid_hours=liquid_hours)
        return int(con_id)

    def _details(self, row):
        contract = ib_async.Future(
            conId=row['con_id'], symbol=row['symbol'],
            lastTradeDateOrContractMonth=row['last_trade_date'],
            exchange=row['exchange'], multiplier=row['multiplier'],
            currency=row['currency'], localSymbol=row['local_symbol'],
            tradingClass=row['trading_class'])
        return ib_async.ContractDetails(
            contract=contract, minTick=row['min_tick'],
            priceMagnifier=row['price_magnifier'],
            contractMonth=row['contract_month'],
            tradingHours=row['hours'], liquidHours=row['liquid_hours'],
            timeZoneId='US/Central', longName=row['symbol'])

    # -- controls --------------------------------------------------------

    def _on_loop(self, fn, *args):
        if self.loop is not None:
            self.loop.call_soon_threadsafe(fn, *args)
        else:
            fn(*args)

    def quote(self, con_id, bid, ask):
        self.prices[int(con_id)] = (bid, ask)
        for client in self.clients:
            ticker = client.tickers.get(int(con_id))
            if ticker is not None and client.connected:
                self._on_loop(self._apply, ticker, bid, ask)

    @staticmethod
    def _apply(ticker, bid, ask):
        ticker.bid = float('nan') if bid is None else bid
        ticker.ask = float('nan') if ask is None else ask
        ticker.bidSize, ticker.askSize = 5.0, 7.0
        ticker.time = datetime.datetime.now(datetime.timezone.utc)

    def refuse(self, exchange, code=354):
        self.refused[exchange] = code

    def delayed(self, con_id):
        self.delayed_ids.add(int(con_id))

    def drop(self, code=1100):
        """The line is gone: IB Gateway's nightly restart, or a crash."""
        self.up = False
        for client in self.clients:
            if client.connected:
                client.connected = False
                self._on_loop(client.errorEvent.emit, -1, code,
                              'Connectivity between IB and Trader '
                              'Workstation has been lost.', None)
                self._on_loop(client.disconnectedEvent.emit)

    def restore(self):
        self.up = True


class FakeClient:
    def __init__(self, gateway):
        self.gateway = gateway

    def serverVersion(self):
        return self.gateway.server_version


class FakeIB:
    """One API client of the FakeGateway: the `ib_async.IB` surface the
    price feed uses, and no more."""

    def __init__(self, gateway):
        self.gateway = gateway
        gateway.clients.append(self)
        self.errorEvent = Event()
        self.disconnectedEvent = Event()
        self.connectedEvent = Event()
        self.client = FakeClient(gateway)
        self.connected = False
        self.tickers = {}
        self.next_req = 100
        self.data_type = None
        self.connect_args = None

    async def connectAsync(self, host='127.0.0.1', port=7497, clientId=1,
                           timeout=4, readonly=False, account='',
                           raiseSyncErrors=False, fetchFields=None):
        self.gateway.loop = asyncio.get_running_loop()
        self.gateway.calls.append(('connect', host, port, clientId,
                                   readonly))
        self.connect_args = dict(host=host, port=port, clientId=clientId,
                                 readonly=readonly, fetchFields=fetchFields)
        if not self.gateway.up or int(port) != int(self.gateway.port):
            raise ConnectionRefusedError(
                f'Connect call failed ({host!r}, {port})')
        self.connected = True
        self.tickers = {}
        self.connectedEvent.emit()
        return self

    def isConnected(self):
        return self.connected and self.gateway.up

    def disconnect(self):
        self.connected = False

    def managedAccounts(self):
        return list(self.gateway.accounts)

    def reqMarketDataType(self, kind):
        self.data_type = kind
        self.gateway.calls.append(('reqMarketDataType', kind))

    async def reqContractDetailsAsync(self, contract):
        self.gateway.calls.append(('reqContractDetails', contract.conId,
                                   contract.symbol, contract.exchange))
        if contract.secType == 'CONTFUT':
            con_id = self.gateway.contfut.get(
                (contract.symbol, contract.tradingClass or contract.symbol))
            if con_id is None:
                return []
            return [ib_async.ContractDetails(contract=ib_async.Contract(
                secType='CONTFUT', conId=con_id, symbol=contract.symbol,
                exchange=contract.exchange,
                tradingClass=contract.tradingClass))]
        rows = self.gateway.contracts.values()
        # As IBKR: an expired contract is answered only when asked for
        # with includeExpired.
        if not getattr(contract, 'includeExpired', False):
            rows = [r for r in rows if not r.get('expired')]
        if contract.conId:
            rows = [r for r in rows if r['con_id'] == contract.conId]
        else:
            rows = [r for r in rows
                    if r['symbol'] == contract.symbol
                    and (not contract.exchange
                         or r['exchange'] == contract.exchange)
                    and (not contract.tradingClass
                         or r['trading_class'] == contract.tradingClass)]
        return [self.gateway._details(r) for r in rows]

    def reqMktData(self, contract, genericTickList='', snapshot=False,
                   regulatorySnapshot=False, mktDataOptions=None):
        self.next_req += 1
        ticker = FakeTicker(contract, self.next_req)
        if contract.secType == 'BAG':
            legs = tuple(leg.conId for leg in contract.comboLegs)
            self.gateway.calls.append(('reqMktData', 'BAG', legs))
            price = self.gateway.combo_prices.get(legs)
            if price is not None:
                self.gateway._apply(ticker, *price)
            return ticker
        con_id = int(contract.conId)
        self.tickers[con_id] = ticker
        self.gateway.calls.append(('reqMktData', con_id, genericTickList))
        loop = asyncio.get_event_loop()
        code = self.gateway.refused.get(contract.exchange)
        if code is not None:
            loop.call_soon(self.errorEvent.emit, ticker.reqId, code,
                           'Requested market data is not subscribed.',
                           contract)
            return ticker
        if con_id in self.gateway.delayed_ids:
            ticker.marketDataType = 3
            loop.call_soon(self.errorEvent.emit, ticker.reqId, 10167,
                           'Requested market data is not subscribed. '
                           'Displaying delayed market data.', contract)
        price = self.gateway.prices.get(con_id)
        if price is not None:
            self.gateway._apply(ticker, *price)
        return ticker

    def cancelMktData(self, contract):
        self.tickers.pop(int(contract.conId or 0), None)
        self.gateway.calls.append(('cancelMktData', int(contract.conId or 0)))
        return True

    async def reqHeadTimeStampAsync(self, contract, whatToShow, useRTH,
                                    formatDate):
        self.gateway.calls.append(('reqHeadTimeStamp', contract.conId,
                                   whatToShow))
        return self.gateway.head.get(int(contract.conId))

    async def reqHistoricalDataAsync(self, contract, endDateTime,
                                     durationStr, barSizeSetting, whatToShow,
                                     useRTH, formatDate=1, keepUpToDate=False,
                                     chartOptions=(), timeout=60):
        con_id = int(contract.conId)
        self.gateway.history_calls.append(
            (con_id, durationStr, barSizeSetting, whatToShow))
        if self.gateway.pacing_next:
            self.gateway.pacing_next -= 1
            asyncio.get_event_loop().call_soon(
                self.errorEvent.emit, -1, 162,
                'Historical Market Data Service error message:'
                'Historical data request pacing violation', contract)
            return []
        if whatToShow == 'MIDPOINT' and con_id in self.gateway.no_midpoint:
            return []
        if whatToShow != 'TRADES' and con_id in self.gateway.trades_only:
            return []
        row = self.gateway.contracts.get(con_id) or {}
        if row.get('expired') and not getattr(contract, 'includeExpired',
                                              False):
            return []
        rows = self.gateway.bars.get(con_id) or []
        if endDateTime:
            # As IBKR: the bars before `endDateTime`, `durationStr` back.
            end = endDateTime.timestamp() if hasattr(
                endDateTime, 'timestamp') else float(endDateTime)
            number, unit = str(durationStr).split()
            span = int(number) * {'S': 1, 'D': 86400, 'W': 7 * 86400,
                                  'M': 30 * 86400, 'Y': 365 * 86400}[unit]
            rows = [r for r in rows if end - span <= r['date'] < end]
        elif self.gateway.honour_duration:
            number, unit = str(durationStr).split()
            span = int(number) * {'S': 1, 'D': 86400, 'W': 7 * 86400,
                                  'M': 30 * 86400, 'Y': 365 * 86400}[unit]
            newest = max((r['date'] for r in rows), default=0)
            rows = [r for r in rows if r['date'] > newest - span]
        return [SimpleNamespace(**row) for row in rows]


def gateway_feed(gateway, port=None, client_id=17, **kwargs):
    """An IBFeed wired to `gateway`, connected."""
    from ibtrader.ib_feed import IBFeed
    account = SimpleNamespace(name='ibkr', app='GATEWAY',
                              host='127.0.0.1',
                              port=gateway.port if port is None else port,
                              client_id=client_id, paper=False)
    feed = IBFeed(account, ib_factory=lambda: FakeIB(gateway),
                  reconnect_max_sec=0.2, connect_timeout=1.0,
                  reconnect_start_sec=0.05, **kwargs)
    feed.initialize()
    return feed
