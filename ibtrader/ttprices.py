"""TT's prices, read through the Nexus TT bridge - READ ONLY.

The bridge (`ttbridge/`) is a small Windows program on the trading PC
that logs in to TT with the trader's own TT .NET SDK app key and passes
PRICES to Nexus over 127.0.0.1. It has no order path, and neither has
this module: it can ask for an instrument and read its best bid / ask,
nothing else. TT_PRICES in Settings:

    OFF       no bridge, nothing asked (the default)
    COMPARE   TT's bid / ask shown beside IBKR's on each leg. Signals and
              recordings still read IBKR - this is Stage 1's check that
              the right contract is matched and the prices agree.

The protocol is one JSON object a line, both ways:

    Nexus -> bridge   {"op": "subscribe", "key": "<conId>", "market":
                       "CME", "product": "CL", "type": "FUT",
                       "alias": "CL Feb27"}
                      {"op": "unsubscribe", "key": "<conId>"}
    bridge -> Nexus   {"type": "hello", "bridge": "nexus-ttbridge",
                       "version": 1, "environment": "ProdLive"}
                      {"type": "instrument", "key": ..., "found": true,
                       "name": "CL Feb27", "tick_size": 0.01,
                       "point_value": 1000, "currency": "USD"}
                      {"type": "instrument", "key": ..., "found": false,
                       "error": "<TT's own words>"}
                      {"type": "price", "key": ..., "bid": 85.76,
                       "ask": 85.79, "bid_qty": 12, "ask_qty": 9}
                      {"type": "status", "state": "UP" | "DOWN",
                       "text": "<TT's own words>"}

States per leg, as the IBKR feed's: LIVE, EMPTY (matched, no price yet),
NO_SUCH_CONTRACT (TT does not have it - its words), NO_SESSION (the
bridge or TT is down - said how), and UNMATCHED (no TT twin: why).
"""

import json
import logging
import socket
import threading
import time

from . import ttmatch

PROTOCOL_VERSION = 1


class TTPrices:
    """One connection to the bridge, reconnecting with backoff."""

    def __init__(self, host='127.0.0.1', port=8020, clock=time.time,
                 reconnect_max_sec=30.0, start=True):
        self.host, self.port = host, int(port)
        self.clock = clock
        self.reconnect_max_sec = reconnect_max_sec
        self._lock = threading.Lock()
        self._wanted = {}          # key -> request (what to ask TT for)
        self._quotes = {}          # key -> {'bid', 'ask', ..., 'at'}
        self._found = {}           # key -> instrument answer
        self._sock = None
        self._stop = threading.Event()
        self.hello = None
        self.session_error = f'the TT bridge is not running on ' \
                             f'{self.host}:{self.port}'
        self._thread = None
        if start:
            self._thread = threading.Thread(target=self._run,
                                            name='tt-prices', daemon=True)
            self._thread.start()

    # -- what Nexus asks ---------------------------------------------------

    def want(self, key, meta):
        """Ask for an IBKR contract's TT twin (idempotent). Returns the
        request, or {'error'} when it has no twin."""
        key = str(key)
        request = ttmatch.tt_request(meta)
        with self._lock:
            if self._wanted.get(key) == request:
                return request
            self._wanted[key] = request
            self._found.pop(key, None)
            self._quotes.pop(key, None)
        if 'error' not in request:
            self._send(dict(request, op='subscribe', key=key))
        return request

    def quote(self, key):
        """This leg's TT price and state, for the screen."""
        key = str(key)
        with self._lock:
            request = self._wanted.get(key)
            found = self._found.get(key)
            quote = self._quotes.get(key)
            down = self.session_error
        if request is None:
            return None
        out = {'alias': request.get('alias'), 'market': request.get('market'),
               'bid': None, 'ask': None, 'at': None}
        if 'error' in request:
            return dict(out, state='UNMATCHED', text=request['error'])
        if down:
            return dict(out, state='NO_SESSION', text=down)
        if found is not None and not found.get('found'):
            return dict(out, state='NO_SUCH_CONTRACT',
                        text=found.get('error') or 'TT has no such '
                        'instrument')
        if not quote or quote.get('bid') is None or quote.get('ask') is None:
            return dict(out, state='EMPTY', text='matched - no TT price yet'
                        if found else 'asking TT for ' + str(out['alias']))
        return dict(out, state='LIVE', text='LIVE', bid=quote['bid'],
                    ask=quote['ask'], at=quote.get('at'),
                    name=(found or {}).get('name'))

    def stop(self):
        self._stop.set()
        self._close()

    # -- the connection ----------------------------------------------------

    def _send(self, message):
        sock = self._sock
        if sock is None:
            return False                  # sent again on (re)connect
        try:
            sock.sendall((json.dumps(message) + '\n').encode('utf-8'))
            return True
        except OSError:
            self._close()
            return False

    def _close(self):
        sock, self._sock = self._sock, None
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass

    def _run(self):
        delay = 1.0
        while not self._stop.is_set():
            try:
                sock = socket.create_connection((self.host, self.port),
                                                timeout=3.0)
            except OSError as e:
                with self._lock:
                    self.session_error = (f'the TT bridge is not running on '
                                          f'{self.host}:{self.port} ({e})')
                self._stop.wait(delay)
                delay = min(delay * 2.0, self.reconnect_max_sec)
                continue
            delay = 1.0
            sock.settimeout(None)
            self._sock = sock
            with self._lock:
                self.session_error = 'connected to the TT bridge - waiting ' \
                                     'for TT'
                wanted = dict(self._wanted)
            for key, request in wanted.items():
                if 'error' not in request:
                    self._send(dict(request, op='subscribe', key=key))
            self._read(sock)
            self._close()
            with self._lock:
                if not self._stop.is_set():
                    self.session_error = 'the TT bridge closed the ' \
                                         'connection - reconnecting'
                self._quotes.clear()

    def _read(self, sock):
        buffer = b''
        while not self._stop.is_set():
            try:
                chunk = sock.recv(65536)
            except OSError:
                return
            if not chunk:
                return
            buffer += chunk
            while b'\n' in buffer:
                line, buffer = buffer.split(b'\n', 1)
                if line.strip():
                    self.handle(line.decode('utf-8', 'replace'))

    def handle(self, line):
        """One line from the bridge. Anything unreadable is logged and
        skipped - never a guess."""
        try:
            message = json.loads(line)
        except ValueError:
            logging.info('TT bridge: unreadable line skipped')
            return
        kind = message.get('type')
        key = str(message.get('key')) if message.get('key') is not None \
            else None
        with self._lock:
            if kind == 'hello':
                self.hello = message
                if message.get('version') != PROTOCOL_VERSION:
                    self.session_error = (
                        f"the TT bridge speaks version "
                        f"{message.get('version')}, Nexus "
                        f"{PROTOCOL_VERSION} - update both together")
            elif kind == 'status':
                up = message.get('state') == 'UP'
                if self.hello and self.hello.get('version') != \
                        PROTOCOL_VERSION:
                    return
                self.session_error = None if up else (
                    message.get('text') or 'TT is down')
            elif kind == 'instrument' and key in self._wanted:
                self._found[key] = message
            elif kind == 'price' and key in self._wanted:
                self._quotes[key] = {
                    'bid': _number(message.get('bid')),
                    'ask': _number(message.get('ask')),
                    'bid_qty': _number(message.get('bid_qty')),
                    'ask_qty': _number(message.get('ask_qty')),
                    'at': self.clock()}


def _number(value):
    try:
        return None if value is None else float(value)
    except (TypeError, ValueError):
        return None
