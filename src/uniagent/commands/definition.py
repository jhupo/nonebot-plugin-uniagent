from typing import Literal

from arclet.alconna import (
    Alconna,
    Args,
    Arparma,
    CommandMeta,
    MultiVar,
    Option,
    Subcommand,
    store_true,
)
from nonebot_plugin_alconna import on_alconna
from uniperm import register_node

from ..i18n import t

PERM_AGENT_CHAT = "uniagent.chat"
PERM_AGENT_CLEAR = "uniagent.clear"
PERM_AGENT_APPROVE = "uniagent.approve"
PERM_AGENT_ADMIN = "uniagent.admin"

register_node(PERM_AGENT_CHAT, description="Run conversations with agents", default="deny")
register_node(
    PERM_AGENT_CLEAR,
    description="Clear, rollback, or cancel own session",
    default="deny",
)
register_node(PERM_AGENT_APPROVE, description="Approve or reject HITL tool calls", default="deny")
register_node(
    PERM_AGENT_ADMIN,
    description="Manage runtime status, sessions, models, MCP, tools, skills, and sandboxes",
    default="deny",
)


def _flag_global(help_key: str) -> Option:
    return Option(
        "--global",
        dest="is_global",
        action=store_true,
        default=False,
        help_text=t(help_key),
    )


def _opt_agent(help_key: str) -> Option:
    return Option(
        "--agent",
        Args["agent", str],
        dest="target_agent",
        help_text=t(help_key),
    )


def _flag_sandbox() -> Option:
    return Option(
        "--sandbox",
        action=store_true,
        default=False,
        help_text=t("cmd.clear.arg_sandbox"),
    )


SESSION_SUB = Subcommand(
    "session",
    Subcommand("info", help_text=t("cmd.session.info")),
    Subcommand("list", help_text=t("cmd.session.list")),
    Subcommand(
        "clear", Args["session_key?", str], _flag_sandbox(), help_text=t("cmd.session.clear")
    ),
    Subcommand("pop", Args["count?", int], help_text=t("cmd.session.pop")),
    Subcommand("cancel", Args["session_key?", str], help_text=t("cmd.session.cancel")),
    help_text=t("cmd.session.help"),
)

MODEL_SUB = Subcommand(
    "model",
    Subcommand("list", help_text=t("cmd.model.list")),
    Subcommand(
        "set",
        Args["model", str],
        _flag_global("cmd.model.arg_global"),
        help_text=t("cmd.model.set"),
    ),
    Subcommand("reset", _flag_global("cmd.model.arg_global"), help_text=t("cmd.model.reset")),
    help_text=t("cmd.model.help"),
)

HITL_SUBS = (
    Subcommand("clear", _flag_sandbox(), help_text=t("cmd.clear.help")),
    Subcommand("approve", Args["approval_id", str], help_text=t("cmd.approve.help")),
    Subcommand(
        "reject", Args["approval_id", str]["reason?", MultiVar(str)], help_text=t("cmd.reject.help")
    ),
    Subcommand(
        "pending",
        Option(
            "--all",
            dest="show_all",
            action=store_true,
            default=False,
            help_text=t("cmd.pending.arg_all"),
        ),
        help_text=t("cmd.pending.help"),
    ),
)

MCP_SUB = Subcommand(
    "mcp",
    Subcommand("list", help_text=t("cmd.mcp.list")),
    Subcommand("reload", help_text=t("cmd.mcp.reload")),
    Subcommand(
        "add",
        Args["name", str]["transport", Literal["streamable_http", "sse", "stdio"]]["target", str][
            "extra?", MultiVar(str)
        ],
        help_text=t("cmd.mcp.add"),
    ),
    Subcommand("remove", Args["name", str], help_text=t("cmd.mcp.remove")),
    Subcommand("enable", Args["name", str], help_text=t("cmd.mcp.enable")),
    Subcommand("disable", Args["name", str], help_text=t("cmd.mcp.disable")),
    help_text=t("cmd.mcp.help"),
)

TOOL_SUB = Subcommand(
    "tool",
    Subcommand(
        "list",
        _opt_agent("cmd.tool.arg_agent"),
        help_text=t("cmd.tool.list"),
    ),
    Subcommand(
        "enable",
        Args["name", str],
        _flag_global("cmd.tool.arg_global"),
        help_text=t("cmd.tool.enable"),
    ),
    Subcommand(
        "disable",
        Args["name", str],
        _flag_global("cmd.tool.arg_global"),
        help_text=t("cmd.tool.disable"),
    ),
    Subcommand(
        "approval",
        Args["name", str]["mode", Literal["on", "off", "default"]],
        _flag_global("cmd.tool.arg_global"),
        help_text=t("cmd.tool.approval"),
    ),
    Subcommand(
        "perm",
        Args["name", str]["node", str],
        _flag_global("cmd.tool.arg_global"),
        help_text=t("cmd.tool.perm"),
    ),
    help_text=t("cmd.tool.help"),
)

ROUTE_SUB = Subcommand(
    "route",
    Subcommand("list", help_text=t("cmd.route.list")),
    Subcommand("pin", Args["key", str], help_text=t("cmd.route.pin")),
    Subcommand("unpin", help_text=t("cmd.route.unpin")),
    Subcommand(
        "enable",
        Args["key", str],
        _flag_global("cmd.route.arg_global"),
        help_text=t("cmd.route.enable"),
    ),
    Subcommand(
        "disable",
        Args["key", str],
        _flag_global("cmd.route.arg_global"),
        help_text=t("cmd.route.disable"),
    ),
    help_text=t("cmd.route.help"),
)

BIND_SUB = Subcommand(
    "bind",
    Subcommand(
        "list",
        _opt_agent("cmd.bind.arg_agent"),
        help_text=t("cmd.bind.list"),
    ),
    Subcommand(
        "add",
        Args["kind", Literal["mcp", "skill"]]["name", str],
        _opt_agent("cmd.bind.arg_agent"),
        Option("--perm", Args["node", str], help_text=t("cmd.bind.arg_perm")),
        _flag_global("cmd.bind.arg_global"),
        help_text=t("cmd.bind.add"),
    ),
    Subcommand(
        "remove",
        Args["kind", Literal["mcp", "skill"]]["name", str],
        _opt_agent("cmd.bind.arg_agent"),
        _flag_global("cmd.bind.arg_global"),
        help_text=t("cmd.bind.remove"),
    ),
    help_text=t("cmd.bind.help"),
)

SKILL_SUB = Subcommand(
    "skill",
    Subcommand(
        "list",
        _opt_agent("cmd.skill.arg_agent"),
        help_text=t("cmd.skill.list"),
    ),
    Subcommand(
        "enable",
        Args["name", str],
        _opt_agent("cmd.skill.arg_agent"),
        _flag_global("cmd.skill.arg_global"),
        help_text=t("cmd.skill.enable"),
    ),
    Subcommand(
        "disable",
        Args["name", str],
        _opt_agent("cmd.skill.arg_agent"),
        _flag_global("cmd.skill.arg_global"),
        help_text=t("cmd.skill.disable"),
    ),
    Subcommand(
        "perm",
        Args["name", str]["node", str],
        _opt_agent("cmd.skill.arg_agent"),
        _flag_global("cmd.skill.arg_global"),
        help_text=t("cmd.skill.perm"),
    ),
    Subcommand("reload", help_text=t("cmd.skill.reload")),
    help_text=t("cmd.skill.help"),
)

SANDBOX_SUB = Subcommand(
    "sandbox",
    Subcommand("list", help_text=t("cmd.sandbox.list")),
    Subcommand("release", Args["session_key?", str], help_text=t("cmd.sandbox.release")),
    help_text=t("cmd.sandbox.help"),
)

agent_alc = Alconna(
    "agent",
    Subcommand("status", help_text=t("cmd.status.help")),
    SESSION_SUB,
    MODEL_SUB,
    ROUTE_SUB,
    BIND_SUB,
    *HITL_SUBS,
    MCP_SUB,
    TOOL_SUB,
    SKILL_SUB,
    SANDBOX_SUB,
    meta=CommandMeta(
        description=t("cmd.agent.desc"),
        usage=t("plugin.usage"),
        example=t("cmd.agent.example"),
    ),
)

agent_cmd = on_alconna(
    agent_alc,
    use_cmd_start=True,
    auto_send_output=True,
    block=True,
    priority=5,
)


def _format_sig(sub: Subcommand) -> str:
    parts = [sub.name]
    for arg in sub.args.argument:
        parts.append(f"[{arg.name}]" if arg.optional else f"<{arg.name}>")
    for opt in sub.options:
        if not isinstance(opt, Subcommand):
            parts.append(f"[{opt.name}]")
    return " ".join(parts)


def format_agent_help(arp: Arparma | None = None) -> str:
    """Return compact tiered help for `/agent` or a specific parent subcommand group."""
    top_subs = {opt.name: opt for opt in agent_alc.options if isinstance(opt, Subcommand)}
    if arp is not None:
        for group_name in arp.subcommands:
            group = top_subs.get(group_name)
            if group is not None:
                children = [opt for opt in group.options if isinstance(opt, Subcommand)]
                if children:
                    lines = [f"/agent {group.name} - {group.help_text}"]
                    for child in children:
                        lines.append(
                            f"  /agent {group.name} {_format_sig(child)} - {child.help_text}"
                        )
                    return "\n".join(lines)

    lines = [f"/agent - {t('cmd.agent.desc')}", ""]
    for sub in top_subs.values():
        has_children = any(isinstance(opt, Subcommand) for opt in sub.options)
        sig = f"{sub.name} <...>" if has_children else _format_sig(sub)
        lines.append(f"  /agent {sig} - {sub.help_text}")
    lines.append("")
    lines.append("Tip: /agent <subcmd> | /agent --help")
    return "\n".join(lines)
