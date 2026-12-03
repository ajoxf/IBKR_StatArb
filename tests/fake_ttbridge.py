"""A stand-in for the Nexus TT bridge (ttbridge/), for tests on Linux.

It speaks the bridge's JSON-lines protocol on 127.0.0.1 and answers from
a table: {alias: (bid, ask)} is found and priced; an alias not in the
table is answered as TT would - not found, in its own words. Like the
real bridge it has no order path: it understands subscribe and
unsubscribe, and nothing else.
"""

import json
import socket
import threading


class FakeTTBridge:
    def __init__(self, prices=None, version=1, up=True):
        self.prices = dict(prices or {})
        self.version, self.up = version, up
        self.received = []
        self._server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._server.bind(('127.0.0.1', 0))
        self._server.listen(1)
        self.port = self._server.getsockname()[1]
        self._client = None
        self._stop = threading.Event()
        threading.Thread(target=self._serve, daemon=True).start()

    def _send(self, message):
        client = self._client
        if client is not None:
            try:
                client.sendall((json.dumps(message) + '\n').encode('utf-8'))
            except OSError:
                pass

    def _serve(self):
        while not self._stop.is_set():
            try:
                client, _ = self._server.accept()
            except OSError:
                return
            self._client = client
            self._send({'type': 'hello', 'bridge': 'nexus-ttbridge',
                        'version': self.version, 'environment': 'ProdSim'})
            self._send({'type': 'status', 'state': 'UP' if self.up
                        else 'DOWN', 'text': 'TT is up' if self.up
                        else 'TT: not logged in'})
            buffer = b''
            while not self._stop.is_set():
                try:
                    chunk = client.recv(65536)
                except OSError:
                    break
                if not chunk:
                    break
                buffer += chunk
                while b'\n' in buffer:
                    line, buffer = buffer.split(b'\n', 1)
                    self._handle(json.loads(line))
            self._client = None

    def _handle(self, message):
        self.received.append(message)
        if message.get('op') != 'subscribe':
            return
        key, alias = message['key'], message.get('alias')
        if alias not in self.prices:
            self._send({'type': 'instrument', 'key': key, 'found': False,
                        'error': f'TT: NotFound {alias}'})
            return
        self._send({'type': 'instrument', 'key': key, 'found': True,
                    'name': alias, 'tick_size': 0.01, 'point_value': 1000,
                    'currency': 'USD'})
        bid, ask = self.prices[alias]
        self._send({'type': 'price', 'key': key, 'bid': bid, 'ask': ask,
                    'bid_qty': 5, 'ask_qty': 7})

    def stop(self):
        self._stop.set()
        for s in (self._client, self._server):
            try:
                if s is not None:
                    s.close()
            except OSError:
                pass
