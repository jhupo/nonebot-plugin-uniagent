from arclet.alconna import Arparma
from nonebot.adapters import Bot, Event
from nonebot.matcher import Matcher
from uniperm import check_perm, perm_guard

from ..config import plugin_config
from ..context import resolve_turn_context
from ..exceptions import InvalidCommandArgError
from ..execution import approval_service, resume_approval
from ..i18n import t
from .definition import PERM_AGENT_ADMIN, PERM_AGENT_APPROVE, agent_cmd
from .helpers import run_agent_command


async def exec_pending(arp: Arparma, bot: Bot, event: Event) -> str:
    show_all = bool(arp.query("pending.show_all.value", False))
    if show_all:
        if not await check_perm(bot, event, PERM_AGENT_ADMIN):
            raise InvalidCommandArgError("--all requires uniagent.admin permission.")
        items = await approval_service.list_pending(None)
    else:
        ctx = await resolve_turn_context(
            bot, event, isolation=plugin_config.uniagent_session_isolation
        )
        items = await approval_service.list_pending(ctx.session_key)

    if not items:
        return t("reply.pending_empty")
    lines = [t("reply.pending_header", count=len(items))]
    for item in items:
        if show_all:
            lines.append(
                t(
                    "reply.pending_item_all",
                    id=item.approval_id,
                    session_key=item.session_key,
                    kind=item.item_kind,
                    tool=item.tool_name,
                    requester=item.requester_id or "-",
                )
            )
        else:
            lines.append(
                t(
                    "reply.pending_item",
                    id=item.approval_id,
                    kind=item.item_kind,
                    tool=item.tool_name,
                    requester=item.requester_id or "-",
                )
            )
    return "\n".join(lines)


async def exec_approve(arp: Arparma, bot: Bot, event: Event, *, render: bool = True) -> str:
    approval_id = str(arp.query("approve.approval_id"))
    ctx = await resolve_turn_context(
        bot, event, isolation=plugin_config.uniagent_session_isolation
    )
    is_admin = await check_perm(bot, event, PERM_AGENT_ADMIN)
    await resume_approval(
        approval_id,
        decision="approve",
        context=ctx,
        allow_cross_session=is_admin,
        render=render,
    )
    return "" if render else t("reply.approved", id=approval_id)


async def exec_reject(arp: Arparma, bot: Bot, event: Event, *, render: bool = True) -> str:
    approval_id = str(arp.query("reject.approval_id"))
    reason_parts = arp.query("reject.reason") or ()
    reason = " ".join(str(p) for p in reason_parts).strip()
    ctx = await resolve_turn_context(
        bot, event, isolation=plugin_config.uniagent_session_isolation
    )
    is_admin = await check_perm(bot, event, PERM_AGENT_ADMIN)
    await resume_approval(
        approval_id,
        decision="reject",
        context=ctx,
        reason=reason,
        allow_cross_session=is_admin,
        render=render,
    )
    return "" if render else t("reply.rejected", id=approval_id)


@agent_cmd.assign("pending", parameterless=[perm_guard(PERM_AGENT_APPROVE)])
async def _on_pending(arp: Arparma, bot: Bot, event: Event, matcher: Matcher) -> None:
    await run_agent_command(matcher, "pending", lambda: exec_pending(arp, bot, event))


@agent_cmd.assign("approve", parameterless=[perm_guard(PERM_AGENT_APPROVE)])
async def _on_approve(arp: Arparma, bot: Bot, event: Event, matcher: Matcher) -> None:
    await run_agent_command(matcher, "approve", lambda: exec_approve(arp, bot, event))


@agent_cmd.assign("reject", parameterless=[perm_guard(PERM_AGENT_APPROVE)])
async def _on_reject(arp: Arparma, bot: Bot, event: Event, matcher: Matcher) -> None:
    await run_agent_command(matcher, "reject", lambda: exec_reject(arp, bot, event))
