from arclet.alconna import Arparma
from nonebot.adapters import Bot, Event

from .admin_cmds import exec_clear, exec_sandbox_list, exec_sandbox_release
from .definition import (
    PERM_AGENT_ADMIN,
    PERM_AGENT_APPROVE,
    PERM_AGENT_CHAT,
    PERM_AGENT_CLEAR,
    agent_alc,
    agent_cmd,
)
from .hitl_cmds import exec_approve, exec_pending, exec_reject
from .manage_cmds import (
    exec_mcp_add,
    exec_mcp_list,
    exec_mcp_reload,
    exec_mcp_remove,
    exec_mcp_toggle,
    exec_skill_list,
    exec_skill_reload,
    exec_skill_toggle,
    exec_tool_approval,
    exec_tool_list,
    exec_tool_toggle,
)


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
    if arp.find("mcp.add"):
        return await exec_mcp_add(arp, bot, event)
    if arp.find("mcp.remove"):
        return await exec_mcp_remove(arp)
    if arp.find("mcp.enable"):
        return await exec_mcp_toggle(arp, enabled=True)
    if arp.find("mcp.disable"):
        return await exec_mcp_toggle(arp, enabled=False)
    if arp.find("mcp.reload"):
        return await exec_mcp_reload()
    if arp.find("tool.list"):
        return await exec_tool_list(bot, event)
    if arp.find("tool.enable"):
        return await exec_tool_toggle(arp, bot, event, enabled=True)
    if arp.find("tool.disable"):
        return await exec_tool_toggle(arp, bot, event, enabled=False)
    if arp.find("tool.approval"):
        return await exec_tool_approval(arp, bot, event)
    if arp.find("skill.list"):
        return await exec_skill_list(bot, event)
    if arp.find("skill.enable"):
        return await exec_skill_toggle(arp, bot, event, enabled=True)
    if arp.find("skill.disable"):
        return await exec_skill_toggle(arp, bot, event, enabled=False)
    if arp.find("skill.reload"):
        return await exec_skill_reload()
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
