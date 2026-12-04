# nonebot-plugin-uniagent

Full-featured **OpenAI Agents SDK (`openai-agents`)** runtime and multi-agent orchestration plugin for **NoneBot2**, designed with a **Native-First Passthrough** architecture so every SDK capability works without compromise.

## Highlights

- **100% Native OpenAI Agents SDK Support**: `Agent`, `SandboxAgent`, Handoffs, `as_tool`, `output_type`, `ModelSettings`, Hosted Tools, `@function_tool`, MCP (`stdio` / `sse` / `streamable_http` / `HostedMCPTool`), Sessions & Compaction, Sandbox Snapshots & Artifacts, Guardrails, HITL (`needs_approval` + durable `RunState`), Streaming, and Tracing.
- **Plug-and-Play Multi-Plugin Routing**: Declare & mount business agents from any NoneBot2 plugin in one step via `@uniagent.agent` (decorator or expression form) with automatic RBAC (`uniagent.agent.<key>`), scene pinning (`/agent route pin`), per-user stickiness, and pluggable `RoutingStrategy` (default LLM `SDKRouterStrategy`, or swap in custom prompt/embedding/rule routers via `set_routing_strategy()`).
- **SDK-Native Progressive Skills & Unified Resource Bindings**:
  - `SandboxAgent` receives native `Skills(lazy_from=ScopedLazySkillSource(...), skills_path=".agents")` with read-only `SandboxPathGrant` and per-user RBAC filtering.
  - Regular `Agent` receives a lightweight progressive index + allowlisted `read_skill` tool (with path-traversal guard and size cap) — zero full-body prompt bloat.
  - Unified 4-tier overlay (`(*, global) < (*, session) < (agent, global) < (agent, session)`) for dynamically binding `mcp` and `skill` resources to any agent or scope via `/agent bind`; Python `@function_tool` stays 100% native (`Agent(tools=...)`, NoneBot2 `Depends` + `extra_tools`, and `/agent tool` runtime policy).
- **Production Concurrency & Self-Healing**: Global semaphore + per-session queue limits, `queue` / `reject` / `cancel_previous` / `coalesce` (debounce + multi-message merging with per-`(user, agent)` privilege isolation), group sender tagging, dangling tool-call self-healing (`sanitize_trailing_calls`), and idle sandbox reaping.
- **Host-Agnostic & Modular Ecosystem**: Platform-neutral `TurnContext` + pluggable `StreamRenderer`, built natively on `nonebot-plugin-orm`, `nonebot-plugin-alconna` (with tiered `/agent` help), and `nonebot-plugin-uniperm`.

## Installation

```bash
uv add nonebot-plugin-uniagent
# Optional extras:
# uv add "nonebot-plugin-uniagent[litellm,redis,docker,sqlite,langfuse]"
```

Run database migrations before starting NoneBot2:

```bash
nb orm upgrade
```

## Quick Start

### 1. Direct Execution (`run` / `reply` / `stream`)

```python
from agents import Agent, RunContextWrapper, function_tool
from nonebot import on_message, require
from nonebot.rule import to_me
from nonebot_plugin_alconna.uniseg import UniMsg

require("uniperm")
require("uniagent")

import uniagent
from uniagent import TurnContext, TurnCtx, perm_enabled
from uniperm import require_perm


@function_tool(is_enabled=perm_enabled("ops.restart"), needs_approval=True)
async def restart_service(ctx: RunContextWrapper[TurnContext], service: str) -> str:
    """Restart a managed service after human approval."""
    return f"Restarted {service}"


ops_agent = Agent(
    name="ops",
    instructions="You are an operations assistant.",
    tools=[restart_service],
)

chat = on_message(rule=to_me(), permission=require_perm("uniagent.chat"))


@chat.handle()
async def _(ctx: TurnCtx, msg: UniMsg) -> None:
    user_input = await uniagent.prepare_input(msg, context=ctx)
    await uniagent.reply(ops_agent, user_input, context=ctx)
```

### 2. Dual-Mode `@uniagent.agent`, DI `extra_tools`, & Native SDK Introspection

```python
from typing import Annotated

from agents import Agent, Tool
from nonebot.params import Depends
import uniagent
from uniagent import TurnContext, TurnCtx, check_turn_perm


# Form A: @uniagent.agent decorator (auto-uses agent.name as key & docstring as description)
@uniagent.agent
def ops_agent() -> Agent[TurnContext]:
    """Server operations, deployments, and incident triage."""
    return Agent(
        name="ops",
        instructions="You are an operations assistant.",
        tools=[restart_service],
    )


# Form B: single expression (NoneBot2 on_command style, returns the native Agent directly)
# ops_agent = uniagent.agent(Agent(name="ops", handoff_description="...", instructions="..."))


# Inject per-request Python tools cleanly via NoneBot2 Depends (zero global tool registry):
async def ops_extra_tools(ctx: TurnCtx) -> list[Tool]:
    return [restart_service] if await check_turn_perm(ctx, "ops.restart") else []


@chat.handle()
async def _(
    ctx: TurnCtx,
    msg: UniMsg,
    tools: Annotated[list[Tool], Depends(ops_extra_tools)],
) -> None:
    user_input = await uniagent.prepare_input(msg, context=ctx)
    await uniagent.reply(ops_agent, user_input, context=ctx, extra_tools=tools)
```

`uniagent.list_tools(ctx)`, `uniagent.list_skills(ctx)`, and `uniagent.list_mcps(ctx)` return **native SDK objects** (`Tool`, `SkillMetadata`, `MCPServer`) directly — no wrapper DTOs.

To replace the default LLM router with a custom strategy (e.g. embedding / rule / custom prompt router), implement `RoutingStrategy` and call `uniagent.set_routing_strategy(my_strategy)`.

### Completion hooks

Use `@uniagent.on_completed()` or `@uniagent.on_completed` to handle completed turns for any agent, including turns that complete after HITL approval. Use `@uniagent.on_completed(agent)` to register a callback for a specific agent. Callbacks receive `(outcome, context)` and can be synchronous or asynchronous. UniAgent runs agent-specific callbacks first and logs callback errors before continuing with the remaining callbacks.

### SDK router customization

`SDKRouterStrategy` accepts an instruction string or a synchronous function that receives the `TurnContext` and the filtered list of mounted agents. Pass native SDK tools in `extra_tools` to make them available on both the router and its fallback agent. The router places these tools before any tools generated from mounted agents.

```python
from agents import function_tool

import uniagent


@function_tool
def list_topics() -> str:
    """List the general topics this bot can help with."""
    return "Orders and shipping"


def router_instructions(ctx, candidates):
    specialists = ", ".join(entry.key for entry in candidates) or "none"
    return f"Answer general questions and route specialist requests when available. Specialists: {specialists}."


uniagent.set_routing_strategy(
    uniagent.SDKRouterStrategy(instructions=router_instructions, extra_tools=[list_topics])
)
```

## Key Configuration (`.env`)

All configuration fields are flat `UNIAGENT_*` environment variables:

| Variable | Default | Description |
| :--- | :--- | :--- |
| `UNIAGENT_MODEL` | `None` | Global default model (e.g. `openai/gpt-5` or `deepseek/deepseek-chat`) |
| `UNIAGENT_REASONING_EFFORT` | `None` | Default reasoning effort for supported models (e.g. `low`, `medium`, `high`) |
| `UNIAGENT_ROUTER_MODEL` | `None` | Optional lightweight model for `SDKRouterStrategy` |
| `UNIAGENT_AUTO_CHAT` | `false` | Enable built-in `to_me()` router matcher using mounted agents |
| `UNIAGENT_CONCURRENCY` | `queue` | Per-session mode: `queue` \| `reject` \| `cancel_previous` \| `coalesce` |
| `UNIAGENT_MAX_CONCURRENCY` | `16` | Global concurrent turn limit (`0` = unlimited) |
| `UNIAGENT_MAX_QUEUE_SIZE` | `3` | Max pending turns per session (`0` = unlimited) |
| `UNIAGENT_DEBOUNCE_MS` | `0` | Debounce window in ms (active in `coalesce` mode) |
| `UNIAGENT_COALESCE_SCOPE` | `user` | Coalescing scope: `user` \| `session` |
| `UNIAGENT_TAG_GROUP_SENDER` | `true` | Prepend `[sender]` speaker tag in shared group sessions |
| `UNIAGENT_SESSION_BACKEND` | `sqlalchemy` | `sqlalchemy` \| `sqlite` \| `redis` \| `mongodb` \| `dapr` \| `conversations` \| `memory` |
| `UNIAGENT_SESSION_ISOLATION` | `scene` | Session key isolation: `scene` \| `member` \| `user` |
| `UNIAGENT_SANDBOX_IDLE_TTL` | `1800` | Seconds before reaping idle live sandboxes (`0` = disabled) |
| `UNIAGENT_SKILLS_DIRS` | `[]` | Directories containing `SKILL.md` folders (progressive disclosure) |
| `UNIAGENT_DEFAULT_AGENT_PERM` | `allow` | Default `uniperm` policy for auto-registered `uniagent.agent.<key>` nodes |

Set `UNIAGENT_REASONING_EFFORT=high` in `.env` to set `RunConfig.model_settings.reasoning.effort` for UniAgent runs. An unset or blank value leaves the SDK's existing model settings behavior in effect. When you pass model settings in a `run_config` dictionary, an explicit `reasoning` value takes precedence. A complete `RunConfig` is passed through as supplied.

### Langfuse tracing

Install `nonebot-plugin-uniagent[langfuse]` and add the following to your NoneBot2 `.env`.

```dotenv
UNIAGENT_TRACING=true
LANGFUSE_PUBLIC_KEY=pk-lf-...
LANGFUSE_SECRET_KEY=sk-lf-...
LANGFUSE_BASE_URL=https://cloud.langfuse.com
```

Set `LANGFUSE_BASE_URL` to the base URL of your Langfuse instance or omit it to use the Langfuse SDK default.
Both Langfuse keys are required. With `UNIAGENT_TRACING_API_KEY` unset, the Langfuse integration replaces the SDK's default OpenAI trace exporter. Set `UNIAGENT_TRACING_API_KEY` to explicitly enable export to OpenAI alongside Langfuse. Set `UNIAGENT_TRACING=false` to disable SDK tracing and skip Langfuse setup.

Langfuse is configured when UniAgent loads and flushes buffered spans during NoneBot shutdown. Restart the bot after changing the Langfuse settings. If the optional packages are missing, UniAgent logs a warning and keeps the SDK's usual tracing behavior.

## Commands (`/agent`)

Run `/agent` for a compact overview or `/agent <group>` for group-specific help:

- **Status & Session**: `/agent status`, `/agent clear [--sandbox]`, `/agent session info|list|clear|pop|cancel`
- **HITL Approvals**: `/agent approve <id>`, `/agent reject <id> [reason]`, `/agent pending [--all]`
- **Model & Routing**: `/agent model list|set|reset`, `/agent route list|pin|unpin|enable|disable`
- **Dynamic Resources**: `/agent bind list|add|remove <mcp|skill> <name> [--agent <key>] [--perm <node>] [--global]`
- **MCP / Tool / Skill / Sandbox**: `/agent mcp ...`, `/agent tool ...`, `/agent skill ...`, `/agent sandbox ...`

## Documentation

- Complete architecture, module DAG, ORM schema, skills & binding model, concurrency/coalescing flow, and HITL sequence diagrams: [docs/design.md](docs/design.md)
