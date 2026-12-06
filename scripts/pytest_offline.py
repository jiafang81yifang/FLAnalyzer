"""Run pytest with all outbound sockets blocked at connect().

Why this file exists: the cloud sandbox has no reliable egress, and a handful of
production paths (okooo WAF retries, 500 board prefetch) sleep for tens of seconds
per attempt when a connection fails slowly instead of instantly. That makes the
suite's wall-clock depend on the sandbox, not on the code — a full run took
>12 minutes sitting in one `SocketIO.readinto`.

Blocking `socket.socket.connect` (and `getaddrinfo`) makes every transport fail
immediately, which is exactly what the offline contract of these tests assumes.
It is a *harness* condition, not a product change: no repository file is touched.

Usage:
    python3 scripts/pytest_offline.py [pytest args...]
"""
from __future__ import annotations

import os
import socket
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _block_network() -> None:
    def _connect(self, address):
        host = address[0] if isinstance(address, tuple) else address
        host = address[0] if isinstance(address, tuple) else address
        if host in ('127.0.0.1', '::1', 'localhost'):
            return _real_connect(self, address)
        raise OSError(101, 'Network is unreachable (offline test harness)')

    def _getaddrinfo(host, *args, **kwargs):
        if host in ('127.0.0.1', '::1', 'localhost', None):
            return _real_getaddrinfo(host, *args, **kwargs)
        raise socket.gaierror(-2, 'Name or service not known (offline test harness)')

    _real_connect = socket.socket.connect
    _real_getaddrinfo = socket.getaddrinfo
    socket.socket.connect = _connect
    socket.getaddrinfo = _getaddrinfo


def main() -> int:
    os.environ.pop('PYTHONPATH', None)
    for key in ('TELEGRAM_BOT_TOKEN', 'DEEPSEEK_API_KEY', 'AUTO_CHAT_ID',
                'OKOOO_STORE_PATH', 'OKOOO_CACHE_DIR', 'RUFF_CACHE_DIR',
                'API_FOOTBALL_KEY', 'BLADE_API_FOOTBALL_KEY', 'SNIPER_BOT_TOKEN'):
        os.environ.pop(key, None)
    os.environ.setdefault('NODE_PATH', '/tmp/nm/node_modules')
    sys.path.insert(0, str(ROOT))
    import pytest

    _block_network()
    return pytest.main(sys.argv[1:])


if __name__ == '__main__':
    raise SystemExit(main())
