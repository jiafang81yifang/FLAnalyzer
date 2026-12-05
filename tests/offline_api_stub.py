"""Offline HTTPS/HTTP fake for api.telegram.org, api.deepseek.com and api-sports.io.

Routes are chosen from the URL path so the wizard's real code paths run
unchanged: it just points its base URLs at this server.

  /bot<token>/getMe   -> 200 {"ok":true,"result":{"username":...}} for good tokens
                         401 {"ok":false} for tokens containing "bad"
  /user/balance       -> 200 for keys starting with "sk-good", 401 otherwise
  /status             -> 200 for a 32-char lowercase hex key in the
                         `x-apisports-key` header (shape matches the real
                         API-Football /status), 401 otherwise;
                         200 **with `errors.token`** for the specific key
                         `00000000000000000000000000000000` — that is how the
                         real service answers a well-formed but unknown key

A control port lets tests flip modes (e.g. force connection refusal) without
restarting, and records every request path so tests can assert the token
never leaks into output.
"""
from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

STATE = {
    'mode': 'normal',      # normal | closed
    'requests': [],        # (path, headers.get('Authorization'))
    'lock': threading.Lock(),
}


class Handler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def log_message(self, *_args):  # keep test output clean
        pass

    def _record(self):
        with STATE['lock']:
            STATE['requests'].append(
                (self.path, self.headers.get('Authorization') or '')
            )

    def _send(self, code: int, payload: dict):
        body = json.dumps(payload).encode('utf-8')
        self.send_response(code)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):  # BaseHTTPRequestHandler names this handler do_GET
        self._record()
        path = self.path.split('?')[0]

        if path == '/__state':
            with STATE['lock']:
                self._send(200, {'mode': STATE['mode'], 'count': len(STATE['requests'])})
            return
        if path == '/__reset':
            with STATE['lock']:
                STATE['requests'] = []
            self._send(200, {'ok': True})
            return
        if path == '/__requests':
            with STATE['lock']:
                self._send(200, {'requests': STATE['requests']})
            return
        if path == '/__mode':
            # mode is carried in the query string: /__mode?m=closed
            query = self.path.split('?', 1)[1] if '?' in self.path else ''
            for part in query.split('&'):
                if part.startswith('m='):
                    STATE['mode'] = part[2:]
            self._send(200, {'mode': STATE['mode']})
            return

        if path.startswith('/bot') and path.endswith('/getMe'):
            token = path[4:-len('/getMe')]
            if 'bad' in token or 'revoked' in token:
                self._send(401, {'ok': False, 'description': 'Unauthorized'})
                return
            if 'boom' in token:
                self._send(500, {'ok': False, 'description': 'Internal'})
                return
            self._send(200, {
                'ok': True,
                'result': {'id': 123456, 'is_bot': True, 'username': 'blade_test_bot'},
            })
            return

        if path == '/user/balance':
            auth = self.headers.get('Authorization') or ''
            key = auth.replace('Bearer ', '').strip()
            if key.startswith('sk-good'):
                self._send(200, {'is_available': True, 'balance_infos': []})
                return
            self._send(401, {'error': {'message': 'invalid key'}})
            return

        if path == '/status':
            # API-Football 的 /status：key 走 x-apisports-key 头。32 位小写十六进制
            # 视为有效（与真实服务的形状一致），其余 401。
            #
            # 但**形状合法不等于 key 有效**：真实服务对「格式对、但没注册/被停用」
            # 的 key 回 HTTP 200 + `errors.token`，而不是 401。这个桩必须复现它，
            # 否则「只看状态码」的实现会在离线测试里一路绿，到用户机上把无效 key
            # 报成「key 有效」并存进 config.env（见 2026-12-05 的向导缺陷）。
            key = (self.headers.get('x-apisports-key') or '').strip()
            if key == '0' * 32:
                self._send(200, {
                    'get': 'status', 'parameters': [], 'errors': {
                        'token': ('Error/Missing application key. Go to '
                                  'https://www.api-football.com/documentation-v3 '
                                  'to learn how to get your API application key.'),
                    },
                    'results': 0, 'paging': {'current': 1, 'total': 1}, 'response': [],
                })
                return
            if len(key) == 32 and all(c in '0123456789abcdef' for c in key):
                self._send(200, {
                    'get': 'status', 'parameters': [], 'errors': [], 'results': 0,
                    'paging': {'current': 1, 'total': 1},
                    'response': {
                        'account': {'firstname': 'Test', 'lastname': 'Account',
                                    'email': 'test@example.com'},
                        'subscription': {'plan': 'Pro', 'end': '2026-12-28T17:22:54+00:00',
                                         'active': True},
                        'requests': {'current': 5, 'limit_day': 7500},
                    },
                })
                return
            self._send(401, {'get': 'status', 'errors': {'token': 'invalid'}, 'response': []})
            return

        self._send(404, {'ok': False, 'description': 'not found'})


def serve(port: int = 0):
    server = HTTPServer(('127.0.0.1', port), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server


if __name__ == '__main__':
    import sys

    listen_port = int(sys.argv[1]) if len(sys.argv) > 1 else 8799
    srv = serve(listen_port)
    print(f'listening on 127.0.0.1:{srv.server_address[1]}', flush=True)
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        srv.shutdown()
