from typing import Literal

from arclet.alconna import Alconna, Args, CommandMeta, MultiVar, Option, Subcommand, store_true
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

agent_alc = Alconna(
    "agent",
    Subcommand(
        "status",
        help_text=t("cmd.status.help"),
    ),
    Subcommand(
        "session",
        Subcommand("info", help_text=t("cmd.session.info")),
        Subcommand("list", help_text=t("cmd.session.list")),
        Subcommand(
            "clear",
            Args["session_key?", str],
            Option(
                "--sandbox",
                action=store_true,
                default=False,
                help_text=t("cmd.clear.arg_sandbox"),
            ),
            help_text=t("cmd.session.clear"),
        ),
        Subcommand(
            "pop",
            Args["count?", int],
            help_text=t("cmd.session.pop"),
        ),
        Subcommand(
            "cancel",
            Args["session_key?", str],
            help_text=t("cmd.session.cancel"),
        ),
        help_text=t("cmd.session.help"),
    ),
    Subcommand(
        "model",
        Subcommand("list", help_text=t("cmd.model.list")),
        Subcommand(
            "set",
            Args["model", str],
            Option(
                "--global",
                dest="is_global",
                action=store_true,
                default=False,
                help_text=t("cmd.model.arg_global"),
            ),
            help_text=t("cmd.model.set"),
        ),
        Subcommand(
            "reset",
            Option(
                "--global",
                dest="is_global",
                action=store_true,
                default=False,
                help_text=t("cmd.model.arg_global"),
            ),
            help_text=t("cmd.model.reset"),
        ),
        help_text=t("cmd.model.help"),
    ),
    Subcommand(
        "clear",
        Option("--sandbox", action=store_true, default=False, help_text=t("cmd.clear.arg_sandbox")),
        help_text=t("cmd.clear.help"),
    ),
    Subcommand(
        "approve",
        Args["approval_id", str],
        help_text=t("cmd.approve.help"),
    ),
    Subcommand(
        "reject",
        Args["approval_id", str]["reason?", MultiVar(str)],
        help_text=t("cmd.reject.help"),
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
    Subcommand(
        "mcp",
        Subcommand("list", help_text=t("cmd.mcp.list")),
        Subcommand("reload", help_text=t("cmd.mcp.reload")),
        Subcommand(
            "add",
            Args["name", str]["transport", Literal["streamable_http", "sse", "stdio"]][
                "target", str
            ]["extra?", MultiVar(str)],
            help_text=t("cmd.mcp.add"),
        ),
        Subcommand("remove", Args["name", str], help_text=t("cmd.mcp.remove")),
        Subcommand("enable", Args["name", str], help_text=t("cmd.mcp.enable")),
        Subcommand("disable", Args["name", str], help_text=t("cmd.mcp.disable")),
        help_text=t("cmd.mcp.help"),
    ),
    Subcommand(
        "tool",
        Subcommand("list", help_text=t("cmd.tool.list")),
        Subcommand(
            "enable",
            Args["name", str],
            Option(
                "--global",
                dest="is_global",
                action=store_true,
                default=False,
                help_text=t("cmd.tool.arg_global"),
            ),
            help_text=t("cmd.tool.enable"),
        ),
        Subcommand(
            "disable",
            Args["name", str],
            Option(
                "--global",
                dest="is_global",
                action=store_true,
                default=False,
                help_text=t("cmd.tool.arg_global"),
            ),
            help_text=t("cmd.tool.disable"),
        ),
        Subcommand(
            "approval",
            Args["name", str]["mode", Literal["on", "off", "default"]],
            Option(
                "--global",
                dest="is_global",
                action=store_true,
                default=False,
                help_text=t("cmd.tool.arg_global"),
            ),
            help_text=t("cmd.tool.approval"),
        ),
        help_text=t("cmd.tool.help"),
    ),
    Subcommand(
        "skill",
        Subcommand("list", help_text=t("cmd.skill.list")),
        Subcommand(
            "enable",
            Args["name", str],
            Option(
                "--global",
                dest="is_global",
                action=store_true,
                default=False,
                help_text=t("cmd.skill.arg_global"),
            ),
            help_text=t("cmd.skill.enable"),
        ),
        Subcommand(
            "disable",
            Args["name", str],
            Option(
                "--global",
                dest="is_global",
                action=store_true,
                default=False,
                help_text=t("cmd.skill.arg_global"),
            ),
            help_text=t("cmd.skill.disable"),
        ),
        Subcommand("reload", help_text=t("cmd.skill.reload")),
        help_text=t("cmd.skill.help"),
    ),
    Subcommand(
        "sandbox",
        Subcommand("list", help_text=t("cmd.sandbox.list")),
        Subcommand(
            "release",
            Args["session_key?", str],
            help_text=t("cmd.sandbox.release"),
        ),
        help_text=t("cmd.sandbox.help"),
    ),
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
