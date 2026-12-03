import asyncio
import weakref
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any, Literal

from agents import AgentBase

from ..config import plugin_config
from ..context import TurnContext
from .media import merge_inputs

ConcurrencyMode = Literal["queue", "reject", "cancel_previous", "coalesce"]
CoalesceScope = Literal["user", "session"]


@dataclass
class _PendingMessage:
    agent: AgentBase[Any]
    input_data: Any
    context: TurnContext
    user_id: str
    extra_tools: tuple[Any, ...] = ()


def _tool_ids(tools: Sequence[Any]) -> tuple[int, ...]:
    return tuple(id(tool) for tool in tools)


def _user_id_of(ctx: TurnContext) -> str:
    if ctx.perm is not None and ctx.perm.user_id:
        return ctx.perm.user_id
    return "anonymous"


def _combine_bucket(
    bucket: list[_PendingMessage],
    *,
    intersection_perms: bool,
) -> tuple[AgentBase[Any], Any, TurnContext, tuple[Any, ...]]:
    merged_input = merge_inputs([entry.input_data for entry in bucket])
    latest = bucket[-1]
    latest_ctx = latest.context
    merged_attachments: list[dict[str, Any]] = []
    for entry in bucket:
        merged_attachments.extend(entry.context.attachments)
    combined_ctx = TurnContext(
        session_key=latest_ctx.session_key,
        bot=latest_ctx.bot,
        event=latest_ctx.event,
        perm=latest_ctx.perm,
        attachments=merged_attachments,
        metadata=dict(latest_ctx.metadata),
    )
    if intersection_perms:
        perms = [entry.context.perm for entry in bucket if entry.context.perm is not None]
        if len({p.user_id for p in perms}) > 1:
            combined_ctx.metadata["_coalesce_perms"] = perms
    return latest.agent, merged_input, combined_ctx, latest.extra_tools


class SessionConcurrencyController:
    """Coordinate per-session concurrency, global backpressure, debounce, and message coalescing."""

    def __init__(self) -> None:
        self._locks: weakref.WeakValueDictionary[str, asyncio.Lock] = weakref.WeakValueDictionary()
        self._active_tasks: dict[str, asyncio.Task[object]] = {}
        self._waiting: dict[str, int] = {}
        self._inbox: dict[str, list[_PendingMessage]] = {}
        self._debounce_active: set[str] = set()
        self._sem_limit: int = -1
        self._global_sem: asyncio.Semaphore | None = None

    def _get_lock(self, session_key: str) -> asyncio.Lock:
        lock = self._locks.get(session_key)
        if lock is None:
            lock = asyncio.Lock()
            self._locks[session_key] = lock
        return lock

    def _get_global_semaphore(
        self, max_concurrency: int | None = None
    ) -> asyncio.Semaphore | None:
        limit = (
            plugin_config.uniagent_max_concurrency if max_concurrency is None else max_concurrency
        )
        if limit <= 0:
            return None
        if self._global_sem is None or self._sem_limit != limit:
            self._sem_limit = limit
            self._global_sem = asyncio.Semaphore(limit)
        return self._global_sem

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

    def enqueue_pending(
        self,
        session_key: str,
        agent: AgentBase[Any],
        input_data: Any,
        context: TurnContext,
        *,
        extra_tools: Sequence[Any] | None = None,
        max_items: int | None = None,
    ) -> bool:
        """Append a message + its target agent/extra_tools to the coalescing inbox."""
        cap = plugin_config.uniagent_coalesce_max if max_items is None else max_items
        buf = self._inbox.setdefault(session_key, [])
        if len(buf) >= cap:
            return False
        buf.append(
            _PendingMessage(
                agent=agent,
                input_data=input_data,
                context=context,
                user_id=_user_id_of(context),
                extra_tools=tuple(extra_tools or ()),
            )
        )
        return True

    def drain_next_batch(
        self,
        session_key: str,
        *,
        scope: CoalesceScope | None = None,
    ) -> tuple[AgentBase[Any], Any, TurnContext, tuple[Any, ...]] | None:
        """Pop the next coalesced `(agent, input, context, extra_tools)` batch."""
        buf = self._inbox.get(session_key)
        if not buf:
            self._inbox.pop(session_key, None)
            return None

        eff_scope = plugin_config.uniagent_coalesce_scope if scope is None else scope
        first_agent = buf[0].agent
        first_tools = _tool_ids(buf[0].extra_tools)

        if eff_scope == "session":
            # Only coalesce entries sharing the same agent AND extra_tools so a lower-privilege
            # user's turn never inherits a privileged agent or DI-injected extra tools.
            split_idx = 1
            while (
                split_idx < len(buf)
                and buf[split_idx].agent is first_agent
                and _tool_ids(buf[split_idx].extra_tools) == first_tools
            ):
                split_idx += 1
            batch = buf[:split_idx]
            del buf[:split_idx]
            if not buf:
                self._inbox.pop(session_key, None)
            return _combine_bucket(batch, intersection_perms=True)

        # Default scope='user': coalesce consecutive messages with same user, agent, and tools.
        first_uid = buf[0].user_id
        split_idx = 1
        while (
            split_idx < len(buf)
            and buf[split_idx].user_id == first_uid
            and buf[split_idx].agent is first_agent
            and _tool_ids(buf[split_idx].extra_tools) == first_tools
        ):
            split_idx += 1
        batch = buf[:split_idx]
        del buf[:split_idx]
        if not buf:
            self._inbox.pop(session_key, None)
        return _combine_bucket(batch, intersection_perms=False)

    def has_pending(self, session_key: str) -> bool:
        return bool(self._inbox.get(session_key))

    async def debounce_or_merge(
        self,
        session_key: str,
        agent: AgentBase[Any],
        input_data: Any,
        context: TurnContext,
        *,
        extra_tools: Sequence[Any] | None = None,
        debounce_ms: int | None = None,
        scope: CoalesceScope | None = None,
    ) -> tuple[bool, AgentBase[Any], Any, TurnContext, tuple[Any, ...]]:
        """Entry debounce window (used in coalesce mode)."""
        tools_tuple = tuple(extra_tools or ())
        ms = plugin_config.uniagent_debounce_ms if debounce_ms is None else debounce_ms
        if ms <= 0:
            return True, agent, input_data, context, tools_tuple

        if session_key in self._debounce_active:
            self.enqueue_pending(
                session_key, agent, input_data, context, extra_tools=tools_tuple
            )
            return False, agent, input_data, context, tools_tuple

        self._debounce_active.add(session_key)
        self.enqueue_pending(session_key, agent, input_data, context, extra_tools=tools_tuple)
        try:
            await asyncio.sleep(ms / 1000.0)
        finally:
            self._debounce_active.discard(session_key)

        drained = self.drain_next_batch(session_key, scope=scope)
        if drained is None:
            return True, agent, input_data, context, tools_tuple
        return True, drained[0], drained[1], drained[2], drained[3]

    @asynccontextmanager
    async def acquire(
        self,
        session_key: str,
        *,
        mode: ConcurrencyMode = "queue",
        max_queue_size: int | None = None,
        max_concurrency: int | None = None,
    ) -> AsyncIterator[bool]:
        """Acquire session slot + global concurrency semaphore."""
        lock = self._get_lock(session_key)
        q_limit = (
            plugin_config.uniagent_max_queue_size if max_queue_size is None else max_queue_size
        )

        if mode in ("reject", "coalesce") and lock.locked():
            yield False
            return

        if mode == "queue" and lock.locked():
            waiting = self._waiting.get(session_key, 0)
            if waiting >= q_limit:
                yield False
                return

        if mode == "cancel_previous" and lock.locked():
            prev = self._active_tasks.get(session_key)
            cur = asyncio.current_task()
            if prev is not None and prev is not cur and not prev.done():
                prev.cancel()

        self._waiting[session_key] = self._waiting.get(session_key, 0) + 1
        try:
            await lock.acquire()
        finally:
            rem = self._waiting.get(session_key, 1) - 1
            if rem <= 0:
                self._waiting.pop(session_key, None)
            else:
                self._waiting[session_key] = rem

        sem = self._get_global_semaphore(max_concurrency)
        sem_acquired = False
        try:
            if sem is not None:
                await sem.acquire()
                sem_acquired = True
            cur_task = asyncio.current_task()
            if cur_task is not None:
                self._active_tasks[session_key] = cur_task
            yield True
        finally:
            if self._active_tasks.get(session_key) is asyncio.current_task():
                self._active_tasks.pop(session_key, None)
            if sem_acquired and sem is not None:
                sem.release()
            lock.release()


concurrency_controller = SessionConcurrencyController()
