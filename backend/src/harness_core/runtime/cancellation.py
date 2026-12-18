"""运行取消令牌：取消是控制信号，不代表外部副作用已回滚。

父子 Run 的取消关系是单向的：父 Run 被取消时向所有存活子 Run 传播；
子 Run 被取消时不反向取消父 Run，也不影响兄弟 Run。
"""

from __future__ import annotations

import asyncio


class CancellationToken:
    def __init__(self, *, parent: CancellationToken | None = None) -> None:
        self._event = asyncio.Event()
        self._parent: CancellationToken | None = parent
        self._children: set[CancellationToken] = set()
        if parent is not None:
            parent._children.add(self)

    def derive(self) -> CancellationToken:
        """派生一个受当前令牌单向影响的子令牌。

        父令牌已取消时，派生出的子令牌立即处于已取消状态，
        避免“父 Run 已取消却仍派生可执行子 Run”的窗口。
        """
        child = CancellationToken(parent=self)
        if self._event.is_set():
            child.cancel()
        return child

    def detach(self) -> None:
        """解除与父令牌的关联；已取消状态保留。"""
        parent = self._parent
        if parent is not None:
            parent._children.discard(self)
            self._parent = None

    def cancel(self) -> None:
        """取消自身并向下传播；重复调用幂等。"""
        if self._event.is_set():
            return
        self._event.set()
        for child in tuple(self._children):
            child.cancel()

    async def wait(self) -> None:
        """等待 Runtime 收到取消请求。"""

        await self._event.wait()

    @property
    def cancelled(self) -> bool:
        return self._event.is_set()


__all__ = ["CancellationToken"]
