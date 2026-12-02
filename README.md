# nonebot-plugin-uniagent

Full-featured **OpenAI Agents SDK** (`openai-agents`) runtime and multi-agent orchestration plugin for **NoneBot2**, designed with a **Native-First Passthrough** architecture so every SDK capability works without compromise.

## Highlights

- **100% Native OpenAI Agents SDK Support**: `Agent`, `SandboxAgent`, Handoffs, `as_tool`, `output_type`, `ModelSettings`, Hosted Tools, `@function_tool`, MCP (`stdio` / `sse` / `streamable_http` / `HostedMCPTool`), Sessions & Compaction, Sandbox Memory & Skills, Guardrails, HITL (`needs_approval` + durable `RunState`), Streaming, Tracing & Hooks, and optional Voice/Realtime.
- **Host-Agnostic `TurnContext`**: Works uniformly across IM adapters (DingTalk, QQ, Telegram, Discord, Feishu, Satori), future HTTP/Webhook adapters, scheduled jobs, and direct Python API calls.
- **Native Ecosystem Integration**: Built on `nonebot-plugin-orm`, `nonebot-plugin-alconna`, and `nonebot-plugin-uniperm`.

## Documentation

- Complete architecture, capability matrix, data model, and Mermaid flowcharts: [docs/design.md](docs/design.md)
