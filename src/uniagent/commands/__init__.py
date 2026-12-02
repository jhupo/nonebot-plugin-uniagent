from arclet.alconna import Arparma
from nonebot.adapters import Bot, Event

from .admin_cmds import (
    exec_clear,
    exec_mcp_list,
    exec_mcp_reload,
    exec_sandbox_list,
    exec_sandbox_release,
)
from .definition import (
    PERM_AGENT_ADMIN,
    PERM_AGENT_APPROVE,
    PERM_AGENT_CHAT,
    PERM_AGENT_CLEAR,
    agent_alc,
    agent_cmd,
)
from .hitl_cmds import exec_approve, exec_pending, exec_reject


async def dispatch_agent(arp: Arparma, bot: Bot, event: Event, *, render: bool = False) -> str:
    """Dispatch a parsed /agent Arparma result directly (convenient for tests/automation)."""
    if arp.find("clear"):
        return await exec_clear(arp, bot, event)
    if arp.find("pending"):
        return await exec_pending(bot, event)
    if arp.find("approve"):
        return await exec_approve(arp, bot, event, render=render)
    if arp.find("reject"):
        return await exec_reject(arp, bot, event, render=render)
    if arp.find("mcp.list"):
        return await exec_mcp_list()
    if arp.find("mcp.reload"):
        return await exec_mcp_reload()
    if arp.find("sandbox.list"):
        return await exec_sandbox_list()
    if arp.find("sandbox.release"):
        return await exec_sandbox_release(arp, bot, event)
    return agent_alc.get_help()


__all__ = [
    "PERM_AGENT_ADMIN",
    "PERM_AGENT_APPROVE",
    "PERM_AGENT_CHAT",
    "PERM_AGENT_CLEAR",
    "agent_alc",
    "agent_cmd",
    "dispatch_agent",
]
