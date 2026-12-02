from typing import Any

from agents.mcp import (
    MCPServer,
    MCPServerManager,
    MCPServerSse,
    MCPServerStdio,
    MCPServerStreamableHttp,
)
from nonebot import logger

from ..config import MCPServerProfile, Settings, settings


def _instantiate_mcp_server(name: str, profile: MCPServerProfile) -> MCPServer:
    if profile.transport == "stdio":
        if not profile.command:
            raise ValueError(f"MCP server '{name}' with transport='stdio' requires 'command'.")
        params: dict[str, Any] = {"command": profile.command, "args": list(profile.args)}
        if profile.env:
            params["env"] = dict(profile.env)
        return MCPServerStdio(
            params=params,  # type: ignore[arg-type]
            name=name,
            cache_tools_list=profile.cache_tools_list,
            client_session_timeout_seconds=profile.timeout,
        )

    if profile.transport == "sse":
        if not profile.url:
            raise ValueError(f"MCP server '{name}' with transport='sse' requires 'url'.")
        params = {"url": profile.url}
        if profile.headers:
            params["headers"] = dict(profile.headers)
        return MCPServerSse(
            params=params,  # type: ignore[arg-type]
            name=name,
            cache_tools_list=profile.cache_tools_list,
            client_session_timeout_seconds=profile.timeout,
        )

    if profile.transport == "streamable_http":
        if not profile.url:
            raise ValueError(
                f"MCP server '{name}' with transport='streamable_http' requires 'url'."
            )
        params = {"url": profile.url}
        if profile.headers:
            params["headers"] = dict(profile.headers)
        return MCPServerStreamableHttp(
            params=params,  # type: ignore[arg-type]
            name=name,
            cache_tools_list=profile.cache_tools_list,
            client_session_timeout_seconds=profile.timeout,
        )

    raise ValueError(f"Unsupported MCP transport '{profile.transport}' for '{name}'.")


class ManagedMCPRegistry:
    """Synchronous MCPServer instantiation + SDK MCPServerManager lifecycle management."""

    def __init__(self, cfg: Settings) -> None:
        self._cfg = cfg
        self._servers: dict[str, MCPServer] = {}
        self._manager: MCPServerManager | None = None
        self._initialized = False

    def _ensure_instantiated(self) -> None:
        if self._initialized:
            return
        self._initialized = True
        for name, profile in self._cfg.mcp_servers.items():
            self._servers[name] = _instantiate_mcp_server(name, profile)
        if self._servers:
            self._manager = MCPServerManager(
                list(self._servers.values()),
                connect_in_parallel=True,
                drop_failed_servers=True,
            )

    def get_servers(self, *names: str) -> list[MCPServer]:
        """Synchronously return configured MCPServer instances (safe at plugin import time)."""
        self._ensure_instantiated()
        if not names:
            return list(self._servers.values())
        result: list[MCPServer] = []
        for name in names:
            if name not in self._servers:
                raise KeyError(f"Unknown MCP server '{name}'.")
            result.append(self._servers[name])
        return result

    def get_active_servers(self, *names: str) -> list[MCPServer]:
        """Return currently connected MCPServer instances from SDK MCPServerManager."""
        self._ensure_instantiated()
        if self._manager is None:
            return []
        active_set = set(self._manager.active_servers)
        selected = self.get_servers(*names) if names else list(self._servers.values())
        return [srv for srv in selected if srv in active_set]

    async def startup(self) -> None:
        self._ensure_instantiated()
        if self._manager is None:
            return
        await self._manager.connect_all()
        logger.info(
            f"[uniagent] MCP startup complete: "
            f"{len(self._manager.active_servers)}/{len(self._servers)} active"
        )

    async def reload(self) -> tuple[int, int]:
        self._ensure_instantiated()
        if self._manager is None:
            return 0, 0
        await self._manager.reconnect(failed_only=False)
        return len(self._manager.active_servers), len(self._servers)

    async def shutdown(self) -> None:
        if self._manager is not None:
            await self._manager.cleanup_all()

    def status_rows(self) -> list[tuple[str, str, str]]:
        self._ensure_instantiated()
        active = set(self._manager.active_servers) if self._manager else set()
        rows: list[tuple[str, str, str]] = []
        for name, profile in self._cfg.mcp_servers.items():
            srv = self._servers.get(name)
            state = "active" if srv in active else "disconnected"
            rows.append((name, profile.transport, state))
        return rows


mcp_registry = ManagedMCPRegistry(settings)
