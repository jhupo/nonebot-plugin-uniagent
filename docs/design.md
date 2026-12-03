# `nonebot-plugin-uniagent` 架构与详细设计文档

> 基于 **OpenAI Agents SDK (`openai-agents >= 0.26`)** + **NoneBot2 (`>= 2.5.0`)** + **`nonebot-plugin-alconna`** + **`nonebot-plugin-orm`** + **`nonebot-plugin-uniperm`** 构建的全功能智能体运行时插件。

---

## 1. 核心设计原则与命名规范

### 1.1 命名边界（为什么包名叫 `uniagent`，内部类不加 `UniAgent` 前缀）

- **包名 `uniagent`**：`Uni` 取自 **Unified / Universal**（与 `uninfo`、`uniseg`、`uniperm` 一脉相承），代表跨平台统一接入（钉钉、QQ、TG、飞书、未来 HTTP/Webhook 适配器及后台任务），同时规避与 `openai-agents` 顶层包名 `agents` 的导入冲突。
- **内部类名去冗余**：既然已经在 `uniagent` 命名空间下，内部类不再重复堆砌 `UniAgent*` 前缀，统一使用简洁领域名：
  - 配置：扁平化 `Config` -> `plugin_config: Config`（适配 NoneBot2 `.env` 直接配置，仅保留 `ProviderProfile`、`MCPServerProfile` 两个结构化子模型）
  - 上下文：`TurnContext`（轻量无副作用 DI 别名 `TurnCtx`，直接收敛在 `context.py`）
  - 显式执行入口：`uniagent.run(agent, input, *, context=ctx)`（纯拿结果）与 `uniagent.reply(agent, input, *, context=ctx)`（流式渲染回复）
  - ORM 模型：`ApprovalRecord`、`SandboxState`、`MCPServerRecord`、`ToolPolicyRecord`、`SkillPolicyRecord`（仅物理表名保留 `uniagent_` 前缀防止多插件撞表）

### 1.2 轻量上下文注入 + Handler 内显式调用（零 `register_agent`、零黑盒 `UseAgent`）

`Depends` 阶段**严禁**执行大模型推理或发送消息等重副作用操作；`uniagent` 将“获取上下文”与“执行智能体”严格解耦：
1. **DI 只负责毫秒级准备上下文**：`ctx: TurnCtx` 仅解析 `session_key`、`bot`、`event`、`perm`，不发起任何模型请求。
2. **Handler 掌握 100% 控制权（三层输入过滤）**：
   - **第 1 层（前置零成本过滤）**：NoneBot2 `Rule` / `Permission`（`require_perm`）/ Alconna 参数解析 + Handler 开头的业务校验、长度截断、清洗或直接 `return` 跳过；
   - **第 2 层（并发模型护栏）**：原生 `Agent(input_guardrails=[...])`；
   - **第 3 层（工具级护栏与人工确认）**：`@tool_input_guardrail` + `needs_approval=True`。
3. **显式调用对齐 SDK `Runner` 心智**：
   - `await uniagent.run(ops_agent, user_input, context=ctx)`：只执行并返回结果（适合结构化输出 `output_type`、多步编排、后台任务或自定义后处理）；
   - `await uniagent.reply(ops_agent, user_input, context=ctx)`：执行并通过渠道 `StreamRenderer` 流式输出（钉钉卡片/消息编辑/HITL 审批卡片）。
4. **HITL 恢复与原子防重放**：进程内审批默认缓存 `(agent_ref, formatter_ref)` 零配置可用；需要跨进程重启恢复的高危智能体通过 `uniagent.bind_resumable(key, agent, formatter=...)` 显式绑定，避免脆弱反射；审批落库使用原子条件更新 `WHERE approval_id=? AND status='pending'` 并校验同会话隔离（跨群需 `uniagent.admin`）。

---

## 2. 对齐 `openai-agents 0.26+` 的全能力覆盖矩阵

| # | SDK 模块 | 直接复用的 `openai-agents 0.26` 原生原语 | `uniagent` 桥接职责 |
| :--- | :--- | :--- | :--- |
| 1 | **Agents & Multi-Agent** | `Agent`, `SandboxAgent`, `handoffs`, `as_tool`, `output_type`, `DynamicPromptFunction` | 原生实例直接传入 `uniagent.run()` / `uniagent.reply()`；支持动态指令读取 `RunContextWrapper[TurnContext]` 与结构化输出。 |
| 2 | **Models & MultiProvider** | `MultiProvider`, `OpenAIResponsesModel`, `OpenAIResponsesWSModel`, `OpenAIChatCompletionsModel`, `LitellmModel`, `any_llm`, `ModelSettings`, `ModelRetrySettings` | 基于 `settings.providers` 构建 SDK 原生 `MultiProvider`（支持 `provider/model` 前缀路由、WebSocket 低延迟传输与 SDK 原生指数退避重试）。 |
| 3 | **Context** | `RunContextWrapper[TurnContext]` | 宿主无关 `TurnContext`（`session_key`、可选 `bot`/`event`/`perm`、`attachments`、`metadata`），兼容 IM、HTTP 适配器、定时任务与纯代码调用。 |
| 4 | **Sessions & Wrappers** | `SQLAlchemySession`, `AsyncSQLiteSession`, `RedisSession`, `MongoDBSession`, `DaprSession`, `OpenAIConversationsSession`, `EncryptSession`, `OpenAIResponsesCompactionSession` | 默认用 `SQLAlchemySession` **共享 `nonebot-plugin-orm` 的 `AsyncEngine`**；支持按 `scene` / `member` / `user` 生成 `session_key`；按配置自动外包 `EncryptSession` 与 Compaction 压缩会话。 |
| 5 | **Sandbox, Memory & Skills** | `SandboxAgent`, `SandboxRunConfig`, `SandboxSessionState`, `Manifest`, `Snapshot`, `Memory`, `Skills`, `mounts`, `artifacts`, Docker / UnixLocal / E2B / Modal / Daytona / Cloudflare / Vercel / Blaxel | **不重造容器池**，直接复用 SDK `agents.sandbox` 会话与快照机制；ORM 仅持久化 `session_key -> SandboxSessionState`；桥接聊天附件入箱与 `artifacts` 出站回传。 |
| 6 | **Tools（全量内置 + 本地）** | `@function_tool`, `WebSearchTool`, `FileSearchTool`, `CodeInterpreterTool`, `ImageGenerationTool`, `ComputerTool`, `ShellTool`, `LocalShellTool`, `ApplyPatchTool`, `ToolSearchTool`, `ProgrammaticToolCallingTool`, `HostedMCPTool`, `tool_output_trimmer` | 100% 原生可用；可选提供轻量包装器在工具执行前校验 `uniperm` 节点。 |
| 7 | **MCP 生命周期托管** | `MCPServerManager`, `MCPServerStdio`, `MCPServerSse`, `MCPServerStreamableHttp`, `HostedMCPTool` | 直接使用 SDK 原生 `MCPServerManager(connect_in_parallel=True)` 挂载到 NoneBot2 `on_startup` / `on_shutdown`，向业务暴露已连接的 MCP Server 句柄。 |
| 8 | **Human-in-the-Loop (HITL)** | `needs_approval`, `ToolApprovalItem`, `MCPApprovalRequestItem`, `RunState.to_string()`, `RunState.from_string(..., context_override=...)` | 同时兼容普通工具与 MCP 工具审批中断；`RunState` 序列化存库；审批恢复时通过 `context_override` 注入审批当刻的新 `TurnContext`（避免旧 `sessionWebhook` 过期）。 |
| 9 | **Guardrails & ErrorHandlers** | `@input_guardrail`, `@output_guardrail`, `@tool_input_guardrail`, `@tool_output_guardrail`, `RunErrorHandlers` | 原生护栏与 SDK `RunErrorHandlers` 结合，统一将拦截/超轮次（`MaxTurnsExceeded`）/拒绝（`ModelRefusalError`）映射为本地化回复。 |
| 10 | **Streaming** | `Runner.run_streamed()`, `RawResponsesStreamEvent`, `RunItemStreamEvent`, `AgentUpdatedStreamEvent` | 可插拔 `StreamRenderer`：钉钉走 AI 卡片 `send_card` + 节流 `update_card`；支持消息编辑的平台走编辑更新；普通平台分段文本；HTTP 适配器走异步事件流。 |
| 11 | **Tracing & Hooks** | `trace()`, `TracingProcessor`, `RunHooks`, `AgentHooks`, `set_tracing_disabled()` | 正向配置 `tracing.enabled`；自动打标 `group_id=session_key` 与用户/场景元数据；支持挂载 Langfuse / Logfire / OTLP Processor。 |
| 12 | **Voice & Realtime（可选）** | `VoicePipeline`, `RealtimeRunner`, `RealtimeAgent`（`[voice]` extra） | 可选模块桥接语音消息收发与实时双向音频流，纯文本环境零额外依赖。 |

---

## 3. 配置模型设计（扁平 `.env` 友好、无深层套娃、正向布尔）

```python
class Config(BaseModel):
    uniagent_model: str | None = None
    uniagent_stream: bool = True
    uniagent_tracing: bool = True
    ...
    uniagent_skills_dirs: list[str] = Field(default_factory=list)
    uniagent_providers: dict[str, ProviderProfile] = Field(default_factory=dict)
    uniagent_mcp_servers: dict[str, MCPServerProfile] = Field(default_factory=dict)
```

| 配置字段（`plugin_config.*` / `.env` 大写） | 类型与默认值 | 说明 |
| :--- | :--- | :--- |
| `uniagent_model` | `str \| None = None` | 全局默认模型标识（如 `"openai/gpt-5"` 或 `"deepseek/deepseek-chat"`） |
| `uniagent_stream` | `bool = True` | 默认是否启用流式执行与渲染 |
| `uniagent_max_file_bytes` | `int = 52428800` | 入站附件流式下载单文件上限（默认 50MB，`0` 不限） |
| `uniagent_reply_max_bytes` | `int = 3500` | 默认纯文本分段发送的 UTF-8 字节上限 |
| `uniagent_concurrency` | `"queue" \| "reject" \| "cancel_previous"` | 同一 `session_key` 并发消息策略：排队 / 提示忙碌拒绝 / 取消上一轮 |
| `uniagent_max_turns` | `int = 20` | 单次 `Runner.run*` 最大轮次上限 |
| `uniagent_approval_ttl` | `int = 1800` | HITL 审批单有效期（秒） |
| `uniagent_session_backend` | `"sqlalchemy" \| "sqlite" \| "redis" \| ...` | SDK 原生 Session 存储后端（默认复用 `nonebot-plugin-orm`） |
| `uniagent_session_isolation` | `"scene" \| "member" \| "user"` | 会话隔离粒度：群共享（`scene`）/ 群内按人（`member`）/ 跨场景按人（`user`） |
| `uniagent_session_compaction` | `bool = False` | 是否外包 `OpenAIResponsesCompactionSession` 自动压缩上下文 |
| `uniagent_session_encrypt_key` | `SecretStr \| None = None` | 配置后自动外包 `EncryptSession` 透明加密落盘历史 |
| `uniagent_tracing` | `bool = True` | 是否开启 SDK Tracing（内部映射 `set_tracing_disabled(not uniagent_tracing)`） |
| `uniagent_skills_dirs` | `list[str] = []` | `SKILL.md` 技能目录列表（支持 `/agent skill reload` 热扫描） |
| `uniagent_providers` | `dict[str, ProviderProfile]` | 注入 SDK `MultiProvider` 的多模型提供商配置 |
| `uniagent_mcp_servers` | `dict[str, MCPServerProfile]` | 静态 MCP 服务池（运行时自动与 ORM 动态表合并） |

---

## 4. 整体分层架构图

```mermaid
flowchart TB
    subgraph Caller["任意业务插件 / 入口适配器"]
        M1["NoneBot2 Matcher (on_message / on_alconna / HTTP Event)"]
        AGT["业务原生实例: Agent / SandboxAgent"]
        API["后台任务直接调用: uniagent.run(agent, ...)"]
    end

    subgraph DI["NoneBot2 依赖注入层 (depends.py & context.py)"]
        PERM["uniperm (require_perm / PermContext)"]
        TCTX["TurnCtx -> TurnContext (session_key / bot / event / perm)"]
        BRUN["AgentRunner / UseAgent(agent) -> BoundRunner"]
    end

    subgraph Runtime["SDK 原生桥接层 (runtime/)"]
        MP["MultiProvider (OpenAI / WS / ChatCompletions / LiteLLM / any_llm)"]
        SF["SessionFactory (SQLAlchemy / Redis + Encrypt + Compaction)"]
        MCP["SDK MCPServerManager (并行连接与清理)"]
        SBX["SandboxState Store (SandboxRunConfig + SandboxSessionState)"]
        TRC["Tracing & RunHooks"]
    end

    subgraph Exec["执行、审批与流式输出层 (execution/)"]
        CONC["ConcurrencyController (queue | reject | cancel_previous)"]
        HITL["ApprovalService (ToolApprovalItem / MCPApprovalRequestItem)"]
        MED["MediaBridge (入站附件流式下载 + Sandbox Artifacts 回传)"]
        REN["StreamRenderer (DingTalk AI Card / Edit / Plain / AsyncGen)"]
    end

    subgraph SDK["OpenAI Agents SDK (openai-agents 0.26+)"]
        RUNNER["Runner.run / Runner.run_streamed / RunState"]
    end

    M1 --> PERM --> TCTX --> BRUN
    AGT --> BRUN
    API --> CONC

    BRUN --> CONC
    CONC --> RUNNER
    MP & SF & MCP & SBX & TRC --> RUNNER

    RUNNER <--> MED
    RUNNER --> HITL
    RUNNER --> REN
```

---

## 5. 数据持久化与 ER 设计

对话历史直接由 SDK 原生 `SQLAlchemySession` 管理（表名定制为 `uniagent_sessions` 与 `uniagent_messages`，共享 `nonebot-plugin-orm` 异步引擎）。`uniagent` 自身仅维护 **2 张轻量状态表**：

```mermaid
erDiagram
    UNIAGENT_APPROVAL {
        string approval_id PK "短审批单号，如 ap_8f3a2c"
        string session_key "关联会话键"
        string agent_qualname "原生 Agent 模块路径 (module:qualname)，供重启后恢复"
        string requester_id "发起人 user_id"
        string item_kind "tool | mcp"
        string tool_name "待审批工具名"
        json tool_args "工具参数摘要"
        text run_state_json "SDK RunState.to_string() 快照"
        string status "pending | approved | rejected | expired"
        string decided_by "审批人 user_id"
        datetime expires_at
        datetime created_at
    }

    UNIAGENT_SANDBOX_STATE {
        int id PK
        string session_key UK "如 scene:Ding:cid_ops 或 user:Ding:staff01"
        string agent_name "关联 SandboxAgent 名称"
        text session_state_json "SDK SandboxSessionState 序列化状态"
        datetime updated_at
        datetime created_at
    }
```

---

## 6. 执行流与 HITL 断点续跑时序图

```mermaid
sequenceDiagram
    autonumber
    participant User as 用户 (钉钉 / QQ / HTTP)
    participant Matcher as 业务 Matcher (DI)
    participant Runner as BoundRunner
    participant SDK as OpenAI Agents SDK
    participant ORM as ORM (Session / Approval / SandboxState)
    participant Renderer as StreamRenderer

    User->>Matcher: 发送消息 / 文件
    Matcher->>Runner: 注入 AgentRunner / UseAgent(ops_agent)
    Runner->>ORM: 加载 SDK Session + SandboxSessionState
    Runner->>SDK: Runner.run_streamed(ops_agent, input, session, context=TurnContext, run_config=...)

    loop 流式事件
        SDK-->>Runner: RawResponsesStreamEvent / RunItemStreamEvent
        Runner->>Renderer: 节流刷新 (钉钉 update_card / 编辑消息)
    end

    alt 触发 ToolApprovalItem 或 MCPApprovalRequestItem
        SDK-->>Runner: result.interruptions + result.to_state()
        Runner->>ORM: 保存 ApprovalRecord (含 agent_qualname + RunState.to_string())
        Runner->>Renderer: 发送钉钉确认按钮卡片 或 /agent approve <id> 提示
        User->>Matcher: 点击确认按钮 或 执行 /agent approve <id>
        Matcher->>Runner: perm_guard("uniagent.approve") 通过 -> resume_approval(id)
        Runner->>ORM: 读取 ApprovalRecord + 解析 initial_agent
        Runner->>SDK: RunState.from_string(initial_agent, state_str, context_override=new_TurnContext)
        Runner->>SDK: state.approve(item) -> Runner.run_streamed(initial_agent, state, ...)
        SDK-->>Runner: 完成后续执行与最终输出
    end

    Runner->>ORM: 更新 SandboxSessionState (若为 SandboxAgent)
    Runner->>Renderer: 输出终态内容 + 回传沙箱 Artifacts 文件
    Renderer-->>User: 完成响应
```

---

## 7. 模型输出结果传递机制（`TurnOutcome[TOutput]`）

一次 Agent 运行可能产生 **纯文本、结构化 Pydantic 对象（`output_type`）、生成图片/沙箱产物文件、HITL 审批挂起、或护栏拦截**，不能简单靠返回 `str` 或黑盒发送掩盖。

### 7.1 泛型结果信封 `TurnOutcome[TOutput]`

```python
@dataclass
class TurnOutcome(Generic[TOutput]):
    status: Literal["completed", "approval_required", "guardrail_blocked", "busy"]
    output: TOutput | None = None                    # 支持 output_type=Model 推导或 outcome.output_as(Model)
    raw_result: RunResultBase | None = None          # 100% 保留 SDK 原生 RunResult (new_items / last_agent / usage)
    artifacts: list[OutputArtifact] = field(...)     # 沙箱生成文件与 ToolOutputImage / File
    approval_ids: list[str] = field(...)             # 审批挂起时的审批单号列表
    blocked_reason: str | None = None                # 护栏拦截说明
```

### 7.2 三种输出消费模式 + 异步审批完成回调

| 接口 | 输出流向 | 典型场景 |
| :--- | :--- | :--- |
| **`await uniagent.run(agent, input, context=ctx)`** | **不发任何聊天消息**，直接返回 `TurnOutcome[TOutput]` | 结构化输出 `output_type` 落库、多智能体串联预处理、定时任务/脚本调用 |
| **`ts = uniagent.stream(agent, input, context=ctx)`** | 返回 **`TurnStream[TOutput]`**（可 `async for` 消费 `StreamEvent`，支持 `ts.cancel()`，结束后 `await ts.outcome()` 拿完整 `TurnOutcome`） | 自定义 UI 渲染、未来 HTTP 适配器的 SSE 流式响应 |
| **`await uniagent.prepare_input(msg, context=ctx)`** | 将消息段转为多模态 SDK 输入项，并将文件附件按 `max_file_bytes` 流式下载记录至 `ctx.attachments` | 保证图片与大文件附件在过滤后完整传入模型或沙箱工作区 |
| **`await uniagent.reply(agent, input, context=ctx, formatter=...)`** | 自动投递到当前渠道 **并返回** `TurnOutcome[TOutput]` | 常规对话与工具交互：若 `output_type` 为默认 `str` 则实时增量流式刷卡片；若为结构化模型则**抑制流式裸 JSON 碎片**，待生成完毕经 `formatter(output)` 格式化后一次性渲染，并自动附带投递 `artifacts` 文件/图片 |
| **`@uniagent.on_completed(agent)`** | 无论是当轮直接完成，还是 10 分钟后管理员点“同意”审批续跑完成，统一回调 `(outcome: TurnOutcome[TOutput], ctx: TurnContext)` | 解决 HITL 异步审批跨事件断链问题，让业务后处理逻辑只需写一份 |

---

## 8. 包目录结构与使用示例

### 8.1 模块化包结构（每文件单一职责）

```text
src/uniagent/
├── __init__.py              # PluginMetadata 与公开 API 导出
├── api.py                   # run() / stream() / reply() / @on_completed()
├── types.py                 # TurnOutcome[TOutput] / OutputArtifact / TurnStatus
├── config.py                # Config / Settings / 子配置模型
├── context.py               # TurnContext 与 session_key 推导
├── depends.py               # TurnCtx 轻量无副作用依赖注入原语
├── exceptions.py            # 结构化异常
├── i18n.py                  # tarina.lang 双语封装
├── locales/                 # .config.json / zh-CN.json / en-US.json
├── models.py                # ApprovalRecord / SandboxState ORM 模型
├── migrations/              # Alembic 迁移脚本
├── runtime/
│   ├── providers.py         # MultiProvider 装配与默认 RunConfig 生成
│   ├── sessions.py          # SQLAlchemy / Redis / Conversations + Encrypt / Compaction
│   ├── mcp.py               # SDK MCPServerManager 生命周期桥接
│   ├── sandbox.py           # SandboxSessionState 存取与 RunConfig 注入
│   └── tracing.py           # Tracing 与 Hooks 初始化
├── execution/
│   ├── concurrency.py       # queue / reject / cancel_previous 会话并发控制器
│   ├── runner.py            # BoundRunner 核心执行实现
│   ├── hitl.py              # ApprovalService（agent 自动寻址 + RunState 恢复）
│   ├── media.py             # 入站附件下载与 Sandbox Artifacts 出站提取
│   └── renderer.py          # StreamRenderer 协议、PlainChunkRenderer 与可插拔 RendererRegistry
├── voice/                   # 可选 [voice] 扩展：VoicePipeline / Realtime 桥接
└── commands/
    ├── definition.py        # /agent 管理命令树（clear / approve / reject / pending / mcp / sandbox）
    ├── hitl_cmds.py         # /agent approve|reject|pending 全平台审批命令
    └── admin_cmds.py        # /agent clear|mcp|sandbox
```

### 8.2 业务插件使用方式（`TurnCtx` 轻量注入 + Handler 显式过滤与结果传递）

```python
from agents import RunContextWrapper, SandboxAgent, WebSearchTool, function_tool
from nonebot import on_message, require
from nonebot.rule import to_me
from nonebot_plugin_alconna.uniseg import UniMsg

require("knowledge")
require("uniperm")
require("uniagent")

import knowledge as kb
import uniagent
from uniagent import TurnContext, TurnCtx
from uniperm import require_perm


@function_tool
async def search_docs(ctx: RunContextWrapper[TurnContext], query: str) -> str:
    """Search knowledge base documents."""
    res = await kb.search(query, kb="ops", top_k=5)
    return "\n\n".join(h.content for h in res.hits) or "No results."


@function_tool(needs_approval=True)
async def restart_node(ctx: RunContextWrapper[TurnContext], host: str) -> str:
    """Restart target host after human approval."""
    who = ctx.context.perm.user_id if ctx.context.perm else "unknown"
    return f"Restarted {host} (requested by {who})"


# 原生 OpenAI Agents SDK 实例，无需任何 register_agent
ops_agent = SandboxAgent(
    name="ops_assistant",
    instructions="You are an operations engineer assistant.",
    tools=[search_docs, restart_node, WebSearchTool()],
)

ops_chat = on_message(rule=to_me(), permission=require_perm("ops.chat"))


@ops_chat.handle()
async def _(ctx: TurnCtx, msg: UniMsg) -> None:
    # 1. Handler 内自由做入口过滤、参数校验与输入拼装（此时尚未调用大模型）
    text = msg.extract_plain_text().strip()
    if not text or len(text) > 4000:
        return

    # 2. 模式 A：执行并直接流式渲染到当前渠道（钉钉卡片 / 消息编辑 / 审批卡片）
    await uniagent.reply(ops_agent, text, context=ctx)

    # 3. 模式 B：若需拿结构化 output_type 自行后处理，改调 uniagent.run()
    # result = await uniagent.run(ops_agent, text, context=ctx)
```

---

## 9. 分阶段实施计划

1. **Phase 1 — 配置、ORM 与 SDK 运行时底座**：完成 `exceptions.py`、`i18n.py` + 双语词条、`models.py` + 初始迁移、`runtime/{providers,sessions,mcp,sandbox,tracing}.py`。
2. **Phase 2 — 并发控制、流式渲染与 `run` / `reply` 执行管线**：完成 `execution/{concurrency,media,renderer,runner}.py`，打通 `uniagent.run()` 与 `uniagent.reply()` 端到端流式执行（含钉钉 AI 卡片流式渲染）。
3. **Phase 3 — HITL 断点审批与 `/agent` 管理命令**：完成 `execution/hitl.py`（自动 `agent_qualname` 寻址 + `RunState.from_string(..., context_override=...)`）及 `/agent approve|reject|pending|clear|mcp|sandbox`。
4. **Phase 4 — 可选 `[voice]` 扩展与全量测试发版**：完成 `voice/` 模块、端到端测试套件（FakeModel / FakeSandbox 离线全覆盖）、`ruff` 校验与 `v0.1.0` 发版。
