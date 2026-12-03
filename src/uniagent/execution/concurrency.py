import asyncio
import weakref
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Literal

ConcurrencyMode = Literal["queue", "reject", "cancel_previous"]


class SessionConcurrencyController:
    """Coordinate per-session concurrent turns via queue, reject, or cancel_previous."""

    def __init__(self) -> None:
        self._locks: weakref.WeakValueDictionary[str, asyncio.Lock] = weakref.WeakValueDictionary()
        self._active_tasks: dict[str, asyncio.Task[object]] = {}

    def _get_lock(self, session_key: str) -> asyncio.Lock:
        lock = self._locks.get(session_key)
        if lock is None:
            lock = asyncio.Lock()
            self._locks[session_key] = lock
        return lock

    def is_busy(self, session_key: str) -> bool:
        lock = self._locks.get(session_key)
        return lock.locked() if lock is not None else False

    def active_count(self) -> int:
        return sum(1 for task in self._active_tasks.values() if not task.done())

    def cancel(self, session_key: str) -> bool:
        """Cancel the currently running task for `session_key`, if any."""
        task = self._active_tasks.get(session_key)
        if task is not None and not task.done():
            task.cancel()
            return True
        return False

    @asynccontextmanager
    async def acquire(
        self,
        session_key: str,
        *,
        mode: ConcurrencyMode = "queue",
    ) -> AsyncIterator[bool]:
        """Acquire the session slot; yields False immediately when mode='reject' and busy."""
        lock = self._get_lock(session_key)

        if mode == "reject" and lock.locked():
            yield False
            return

        if mode == "cancel_previous" and lock.locked():
            prev = self._active_tasks.get(session_key)
            cur = asyncio.current_task()
            if prev is not None and prev is not cur and not prev.done():
                prev.cancel()

        await lock.acquire()
        cur_task = asyncio.current_task()
        if cur_task is not None:
            self._active_tasks[session_key] = cur_task
        try:
            yield True
        finally:
            if self._active_tasks.get(session_key) is cur_task:
                self._active_tasks.pop(session_key, None)
            lock.release()


concurrency_controller = SessionConcurrencyController()
