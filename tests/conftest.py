"""Shared test fixtures.

Network guard: every test runs with outbound connections blocked except to loopback,
so no test can reach a paid API. Implemented by patching ``socket.socket.connect``
rather than with pytest-socket, because asyncio on Windows needs real sockets for
its internal self-pipe (a loopback socketpair).
"""

from __future__ import annotations

import ipaddress
import socket
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent

_LOOPBACK_NAMES = {"localhost"}


class NetworkBlockedError(RuntimeError):
    """Raised when a test tries to open a non-loopback connection."""


def _is_loopback(address: object) -> bool:
    if not isinstance(address, tuple) or not address:
        return True  # AF_UNIX paths and similar local addresses
    host = address[0]
    if isinstance(host, bytes):
        host = host.decode()
    if host in _LOOPBACK_NAMES:
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False  # any other hostname is treated as external


@pytest.fixture(autouse=True)
def _block_network(monkeypatch: pytest.MonkeyPatch) -> None:
    real_connect = socket.socket.connect
    real_connect_ex = socket.socket.connect_ex

    def guarded_connect(self: socket.socket, address: object) -> None:
        if not _is_loopback(address):
            raise NetworkBlockedError(f"Network access blocked in tests: {address!r}")
        return real_connect(self, address)

    def guarded_connect_ex(self: socket.socket, address: object) -> int:
        if not _is_loopback(address):
            raise NetworkBlockedError(f"Network access blocked in tests: {address!r}")
        return real_connect_ex(self, address)

    monkeypatch.setattr(socket.socket, "connect", guarded_connect)
    monkeypatch.setattr(socket.socket, "connect_ex", guarded_connect_ex)


@pytest.fixture(autouse=True)
def _clean_relayfix_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Tests never see the developer's RELAYFIX_* or SARVAM_* environment."""
    import os

    for name in list(os.environ):
        if name.startswith(("RELAYFIX_", "SARVAM_")):
            monkeypatch.delenv(name)


@pytest.fixture
def project_root() -> Path:
    return PROJECT_ROOT
