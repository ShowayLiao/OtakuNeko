"""Harness 测试的离线与路径约束。

- 默认测试禁止任何网络连接（socket.connect/connect_ex 全部拒绝）。
- Windows 上 asyncio 创建事件循环时，``socket.socketpair()`` 内部会用 loopback
  临时连接做自管道；该连接由本 fixture 自己的 ``socketpair`` 包装器放行，其他
  任何 connect 仍然被拒绝。
- 不读取真实 ``.env``；Fake 不依赖环境变量。
- 仓库根加入 ``sys.path``，便于架构测试导入扫描器。
"""

from __future__ import annotations

import socket
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tests.harness.support import NetworkAccessBlocked  # noqa: E402

_REAL_SOCKET_CONNECT = socket.socket.connect
_REAL_SOCKET_CONNECT_EX = socket.socket.connect_ex


@pytest.fixture(autouse=True, scope="session")
def block_network() -> Iterator[None]:
    original_connect = socket.socket.connect
    original_connect_ex = socket.socket.connect_ex
    original_socketpair = socket.socketpair
    internal_socketpair = False

    def denied(self: socket.socket, address: object, *args: object, **kwargs: object) -> None:
        if internal_socketpair:
            return original_connect(self, address, *args, **kwargs)
        raise NetworkAccessBlocked(f"network access is disabled in offline tests: {address!r}")

    def denied_ex(self: socket.socket, address: object, *args: object, **kwargs: object) -> int:
        if internal_socketpair:
            return original_connect_ex(self, address, *args, **kwargs)
        raise NetworkAccessBlocked(f"network access is disabled in offline tests: {address!r}")

    def guarded_socketpair(*args: object, **kwargs: object) -> tuple[socket.socket, socket.socket]:
        nonlocal internal_socketpair
        internal_socketpair = True
        try:
            return original_socketpair(*args, **kwargs)
        finally:
            internal_socketpair = False

    socket.socket.connect = denied  # type: ignore[method-assign]
    socket.socket.connect_ex = denied_ex  # type: ignore[method-assign]
    socket.socketpair = guarded_socketpair  # type: ignore[assignment]
    try:
        yield
    finally:
        socket.socket.connect = original_connect  # type: ignore[method-assign]
        socket.socket.connect_ex = original_connect_ex  # type: ignore[method-assign]
        socket.socketpair = original_socketpair  # type: ignore[assignment]


@pytest.fixture
def allow_loopback_connections(monkeypatch: pytest.MonkeyPatch) -> None:
    """Allow an opted-in local Host test while continuing to reject external sockets."""

    def guarded_connect(self: socket.socket, address: object, *args: object, **kwargs: object):
        host = address[0] if isinstance(address, tuple) and address else None
        if host not in {"127.0.0.1", "::1"}:
            raise NetworkAccessBlocked(f"network access is disabled in offline tests: {address!r}")
        return _REAL_SOCKET_CONNECT(self, address, *args, **kwargs)

    def guarded_connect_ex(
        self: socket.socket,
        address: object,
        *args: object,
        **kwargs: object,
    ) -> int:
        host = address[0] if isinstance(address, tuple) and address else None
        if host not in {"127.0.0.1", "::1"}:
            raise NetworkAccessBlocked(f"network access is disabled in offline tests: {address!r}")
        return _REAL_SOCKET_CONNECT_EX(self, address, *args, **kwargs)

    monkeypatch.setattr(socket.socket, "connect", guarded_connect)
    monkeypatch.setattr(socket.socket, "connect_ex", guarded_connect_ex)
