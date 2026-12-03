# nonebot-plugin-uniagent

Full-featured **OpenAI Agents SDK (`openai-agents`)** runtime and multi-agent orchestration plugin for **NoneBot2**, designed with a **Native-First Passthrough** architecture so every SDK capability works without compromise.

## Highlights

- **100% Native OpenAI Agents SDK Support**: `Agent`, `SandboxAgent`, Handoffs, `as_tool`, `output_type`, `ModelSettings`, Hosted Tools, `@function_tool`, MCP (`stdio` / `sse` / `streamable_http` / `HostedMCPTool`), Sessions & Compaction, Sandbox Snapshots & Artifacts, Guardrails, HITL (`needs_approval` + durable `RunState`), Streaming, and Tracing.
- **Plug-and-Play Multi-Plugin Routing**: Mount business agents from any NoneBot2 plugin via `mount_agent()` with automatic RBAC (`uniagent.agent.<key>`), scene pinning (`/agent route pin`), per-user stickiness, and pluggable `RoutingStrategy` (default LLM `SDKRouterStrategy`, or swap in custom prompt/embedding/rule routers via `set_routing_strategy()`).
- **SDK-Native Progressive Skills & Unified Resource Bindings**:
  - `SandboxAgent` receives native `Skills(lazy_from=ScopedLazySkillSource(...), skills_path=".agents")` with read-only `SandboxPathGrant` and per-user RBAC filtering.
  - Regular `Agent` receives a lightweight progressive index + allowlisted `read_skill` tool (with path-traversal guard and size cap) — zero full-body prompt bloat.
  - Unified 4-tier overlay (`(*, global) < (*, session) < (agent, global) < (agent, session)`) for dynamically binding `mcp`, `skill`, and pooled `tool` resources to any agent or scope via `/agent bind`.
- **Production Concurrency & Self-Healing**: Global semaphore + per-session queue limits, `queue` / `reject` / `cancel_previous` / `coalesce` (debounce + multi-message merging with per-`(user, agent)` privilege isolation), group sender tagging, dangling tool-call self-healing (`sanitize_trailing_calls`), and idle sandbox reaping.
- **Host-Agnostic & Modular Ecosystem**: Platform-neutral `TurnContext` + pluggable `StreamRenderer`, built natively on `nonebot-plugin-orm`, `nonebot-plugin-alconna` (with tiered `/agent` help), and `nonebot-plugin-uniperm`.

## Installation

```bash
uv add nonebot-plugin-uniagent
# Optional extras:
# uv add "nonebot-plugin-uniagent[litellm,redis,docker,sqlite]"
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

### 2. Multi-Plugin Mounting & Pluggable Routing

```python
import uniagent

uniagent.mount_agent(
    "ops",
    ops_agent,
    description="Server operations, deployments, and incident triage.",
    # Default perm_node: "uniagent.agent.ops" (auto-registered in uniperm)
)

# Register shared tools into the dynamic pool so admins can bind them via `/agent bind add tool ...`
uniagent.register_tool("restart_service", restart_service)

# Optional: enable built-in auto-chat matcher in .env (`UNIAGENT_AUTO_CHAT=true`),
# or resolve manually in your own matcher:
# outcome = await uniagent.dispatch_agent(user_input, context=ctx)
```

To replace the default LLM router with a custom strategy (e.g. embedding / rule / custom prompt router), implement `RoutingStrategy` and call `uniagent.set_routing_strategy(my_strategy)`.

## Key Configuration (`.env`)

All configuration fields are flat `UNIAGENT_*` environment variables:

| Variable | Default | Description |
| :--- | :--- | :--- |
| `UNIAGENT_MODEL` | `None` | Global default model (e.g. `openai/gpt-5` or `deepseek/deepseek-chat`) |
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

## Commands (`/agent`)

Run `/agent` for a compact overview or `/agent <group>` for group-specific help:

- **Status & Session**: `/agent status`, `/agent clear [--sandbox]`, `/agent session info|list|clear|pop|cancel`
- **HITL Approvals**: `/agent approve <id>`, `/agent reject <id> [reason]`, `/agent pending [--all]`
- **Model & Routing**: `/agent model list|set|reset`, `/agent route list|pin|unpin|enable|disable`
- **Dynamic Resources**: `/agent bind list|add|remove <mcp|skill|tool> <name> [--agent <key>] [--perm <node>] [--global]`
- **MCP / Tool / Skill / Sandbox**: `/agent mcp ...`, `/agent tool ...`, `/agent skill ...`, `/agent sandbox ...`

## Documentation

- Complete architecture, module DAG, ORM schema, skills & binding model, concurrency/coalescing flow, and HITL sequence diagrams: [docs/design.md](docs/design.md)
