# `nonebot-plugin-uniagent` 架构与设计文档 (v0.3.7)

> 基于 **OpenAI Agents SDK (`openai-agents >= 0.26`)** + **NoneBot2 (`>= 2.5.0`)** + **`nonebot-plugin-alconna`** + **`nonebot-plugin-orm`** + **`nonebot-plugin-uniperm`** 构建的全功能智能体运行时与多插件编排底座。

---

## 1. 设计原则与命名边界

1. **Native-First 透传**：业务插件直接使用原生 `agents.Agent` / `agents.SandboxAgent`、`@function_tool`、`handoffs`、`output_type`、`ModelSettings`、`Guardrails` 与 `Skills`，不在 SDK 之外重造套壳抽象。
2. **宿主中立（Platform-Neutral）**：核心包零平台硬编码（无钉钉/QQ/飞书/A2UI 耦合）；渠道差异通过 `TurnContext` + 双形态 `@uniagent.renderer("<adapter>")` 扩展。
3. **严格分层单向 DAG**：`L1 基础层 -> L2 运行时层 -> L3 执行层 -> L4 命令层 -> L5 门面导出`，禁止反向依赖与循环导入。
4. **单职责模块与轻量无副作用 DI**：`TurnCtx` 仅毫秒级解析 `session_key` / `bot` / `event` / `perm`，绝不在依赖注入阶段触发大模型推理或网络发送；命令与执行逻辑按职责拆分到独立文件。
5. **命名规范**：包名 `uniagent`（与 `uninfo` / `uniseg` / `uniperm` 对齐并避开 `agents` 导入冲突）；内部类不加冗余 `UniAgent` 前缀，仅 ORM 物理表名保留 `uniagent_` 前缀。

---

## 2. 整体分层架构与包目录

### 2.1 分层架构图

```mermaid
flowchart TB
    subgraph Caller["业务插件 / 入口适配器 / 定时任务"]
        M1["自定义 Matcher (on_message / on_alconna)"]
        M2["内置路由入口 (UNIAGENT_AUTO_CHAT / dispatch_agent)"]
        AGT["原生 Agent / SandboxAgent + @uniagent.agent + Depends(extra_tools)"]
    end

    subgraph L1["L1 基础契约层"]
        CFG["config.py (扁平 Config)"]
        CTX["context.py (TurnContext / TurnCtx / check_turn_perm / perm_enabled)"]
        MOD["models.py (8 张 ORM 状态与策略表)"]
        TYP["types.py / exceptions.py / i18n.py"]
    end

    subgraph L2["L2 SDK 运行时桥接层 (runtime/)"]
        PRV["providers.py (MultiProvider + Tracing + 模型覆盖)"]
        SES["sessions.py (SessionFactory + sanitize_trailing_calls)"]
        MCP["mcp.py (SDK MCPServerManager + 动态 MCP 绑定与查询)"]
        SBX["sandbox.py (SandboxState + 空闲回收 Reaper)"]
        SKL["skills.py (SkillCatalog + ScopedLazySkillSource + 技能查询与绑定)"]
        TOL["tools.py (SDK get_all_tools 内省查询 + ToolPolicy 策略过滤)"]
        RTR["router.py + strategies.py (AgentRouterRegistry + RoutingStrategy)"]
    end

    subgraph L3["L3 执行编排与渲染层 (execution/)"]
        CONC["concurrency.py (全局信号量 + 队列上限 + Coalesce 合并)"]
        MED["media.py (多模态输入 + 群聊发言人标记 + Artifacts 提取)"]
        PREP["prepare.py (代理克隆装配 / 技能与资源注入 / 结果归整)"]
        RUN["runner.py (run / stream / reply + 故障自愈 + 排空循环)"]
        HITL["hitl.py (ApprovalService + RunState 原子审批续跑)"]
        HOOK["hooks.py (CompletionHookRegistry + 流事件解析)"]
        REN["renderer.py (StreamRenderer 协议 + PlainChunkRenderer)"]
    end

    subgraph L4["L4 管理命令层 (commands/)"]
        CMD["definition.py (/agent 分层命令树 + 分级帮助)"]
        SUB["hitl / session / system / mcp / policy / route / bind_cmds.py"]
    end

    subgraph SDK["OpenAI Agents SDK (openai-agents >= 0.26)"]
        RUNNER["Runner.run / Runner.run_streamed / RunState / Sandbox Skills"]
    end

    M1 & M2 --> CTX --> RUN
    AGT --> RTR
    M2 --> RTR
    CMD --> SUB --> L2 & HITL
    RUN --> CONC & PREP & MED & HITL & HOOK & REN
    PREP --> PRV & MCP & SBX & SKL & TOL
    RUN --> SES & RUNNER
    HITL --> RTR & RUNNER
```

### 2.2 目录结构（每文件单一职责）

```text
src/uniagent/
├── __init__.py                  # PluginMetadata、生命周期钩子与公开门面导出
├── config.py                    # 扁平 Config / ProviderProfile / MCPServerProfile
├── context.py                   # TurnContext / TurnCtx / check_turn_perm / perm_enabled
├── exceptions.py                # 结构化领域异常
├── i18n.py                      # tarina.lang 双语封装 (locales/zh-CN.json & en-US.json)
├── models.py                    # 8 张 ORM 表定义
├── types.py                     # TurnOutcome[TOutput] / TurnStream / TurnStatus / OutputArtifact
├── migrations/                  # Alembic 增量迁移 (0001 ~ 0004)
├── runtime/
│   ├── _store.py                # 共享作用域行加载与 4 层绑定表读写辅助
│   ├── providers.py             # MultiProvider 装配、Tracing 与运行时模型覆盖
│   ├── sessions.py              # SQLAlchemy/SQLite/Redis/MongoDB/Dapr/Conversations + 断层自愈
│   ├── mcp.py                   # SDK MCPServerManager 生命周期、MCP 绑定解析与查询
│   ├── sandbox.py               # SandboxSessionState 持久化、活体复用与 idle reaper
│   ├── skills.py                # 仅元数据目录索引、Sandbox 原生 Skills、普通 Agent read_skill 与技能查询/绑定
│   ├── tools.py                 # SDK AgentBase.get_all_tools() 内省查询 (list_tools) 与 ToolPolicy 过滤
│   ├── strategies.py            # MountedAgent / RoutingStrategy Protocol / SDKRouterStrategy
│   └── router.py                # AgentRouterRegistry (挂载、场景 Pin、RBAC、按人粘性 LRU、活体 Agent 追踪)
├── execution/
│   ├── concurrency.py           # 全局 Semaphore、每会话队列上限与 coalesce 防抖合并箱
│   ├── media.py                 # 附件下载、群聊发言人标签与合并输入拼装、Artifacts 提取
│   ├── renderer.py              # StreamRenderer 协议、RendererRegistry 与 PlainChunkRenderer
│   ├── hooks.py                 # CompletionHookRegistry (@on_completed) 与流文本提取
│   ├── prepare.py               # prepare_agent (工具/MCP/Skill/群边界/HITL 提示注入) 与结果归整
│   ├── hitl.py                  # ApprovalService (原子防重放 + mounted:* 前向恢复 + context_override)
│   └── runner.py                # run() / stream() / reply() 主控与 _run_with_coalesce 排空循环
└── commands/
    ├── definition.py            # /agent Alconna 命令树、uniperm 节点注册与分级帮助 format_agent_help
    ├── helpers.py               # 命令层共享辅助函数
    ├── hitl_cmds.py             # /agent clear | approve | reject | pending
    ├── session_cmds.py          # /agent session info | list | clear | pop | cancel
    ├── system_cmds.py           # /agent status | model | sandbox
    ├── mcp_cmds.py              # /agent mcp list | reload | add | remove | enable | disable
    ├── policy_cmds.py           # /agent tool ... | /agent skill ...
    ├── route_cmds.py            # /agent route list | pin | unpin | enable | disable
    ├── bind_cmds.py             # /agent bind list | add | remove
    └── __init__.py              # 子命令注册、分级帮助兜底与可选 UNIAGENT_AUTO_CHAT 入口
```

---

## 3. 配置模型（扁平 `.env` 友好）

`Config` 采用扁平化字段，直接对应 NoneBot2 `.env` 中的 `UNIAGENT_*` 和 `LANGFUSE_*` 环境变量（仅 `uniagent_providers` 与 `uniagent_mcp_servers` 保留结构化字典值）：

| 字段 (`plugin_config.*`) | 类型与默认值 | 说明 |
| :--- | :--- | :--- |
| `uniagent_model` | `str \| None = None` | 全局默认模型标识（如 `openai/gpt-5`、`deepseek/deepseek-chat`） |
| `uniagent_reasoning_effort` | `ReasoningEffort \| None = None` | 对应 `UNIAGENT_REASONING_EFFORT`，为支持推理的模型设置默认推理强度 |
| `uniagent_router_model` | `str \| None = None` | 路由策略模型（默认回退至 `uniagent_model`） |
| `uniagent_stream` | `bool = True` | 默认是否启用流式执行与渲染 |
| `uniagent_max_turns` | `int = 20` | 单次 `Runner.run*` 最大轮次上限 |
| `uniagent_concurrency` | `"queue" \| "reject" \| "cancel_previous" \| "coalesce"` | 会话并发策略（默认 `"queue"`） |
| `uniagent_max_concurrency` | `int = 16` | 全局最大并发执行轮数（`0` 不限） |
| `uniagent_max_queue_size` | `int = 3` | 单会话排队/合并上限（`0` 不限） |
| `uniagent_debounce_ms` | `int = 0` | `coalesce` 模式下合并前防抖窗口（毫秒） |
| `uniagent_coalesce_scope` | `"user" \| "session"` | `coalesce` 合并粒度：按同用户或同会话（仍隔离权限与目标 Agent） |
| `uniagent_coalesce_max` | `int = 10` | 单次合并批次最多吸纳的消息条数 |
| `uniagent_tag_group_sender` | `bool = True` | 群聊共享会话下自动附加 `[sender]` 发言人标识 |
| `uniagent_default_agent_perm` | `"allow" \| "deny"` | `@uniagent.agent` 自动注册 `uniagent.agent.<key>` 的默认策略 |
| `uniagent_auto_chat` | `bool = False` | 是否启用内置 `to_me()` 路由 Matcher 自动调度挂载智能体 |
| `uniagent_approval_ttl` | `int = 1800` | HITL 审批单有效期（秒） |
| `uniagent_session_backend` | `"sqlalchemy" \| "sqlite" \| "redis" \| ...` | SDK 原生 Session 后端（默认复用 `nonebot-plugin-orm`） |
| `uniagent_session_isolation` | `"scene" \| "member" \| "user"` | 会话隔离粒度：群共享 / 群内按人 / 跨场景按人 |
| `uniagent_session_compaction` | `bool = False` | 自动外包 `OpenAIResponsesCompactionSession` |
| `uniagent_session_encrypt_key` | `SecretStr \| None = None` | 自动外包 `EncryptSession` 透明加密历史 |
| `uniagent_sandbox_mode` | `"ephemeral" \| "persistent"` | 沙箱生命周期模式 |
| `uniagent_sandbox_idle_ttl` | `int = 1800` | 活体沙箱空闲回收阈值（秒，`0` 关闭） |
| `uniagent_max_file_bytes` | `int = 52428800` | 入站附件流式下载单文件上限（默认 50MB，`0` 不限） |
| `uniagent_reply_max_bytes` | `int = 3500` | 纯文本分段发送 UTF-8 字节上限 |
| `uniagent_tracing` | `bool = True` | 是否启用 SDK Tracing 和 Langfuse 集成 |
| `uniagent_tracing_api_key` | `SecretStr \| None = None` | 显式配置 OpenAI trace 导出的密钥，允许与 Langfuse 同时导出 |
| `uniagent_tracing_sensitive_data` | `bool = True` | SDK trace 是否包含敏感数据 |
| `langfuse_public_key` | `SecretStr \| None = None` | 对应 `LANGFUSE_PUBLIC_KEY` |
| `langfuse_secret_key` | `SecretStr \| None = None` | 对应 `LANGFUSE_SECRET_KEY` |
| `langfuse_base_url` | `str \| None = None` | 对应 `LANGFUSE_BASE_URL`，省略时使用 Langfuse SDK 的默认地址 |
| `uniagent_skills_dirs` | `list[str] = []` | `SKILL.md` 根目录列表（仅扫元数据，按需渐进式加载） |
| `uniagent_providers` | `dict[str, ProviderProfile]` | 注入 SDK `MultiProvider` 的多模型提供商配置 |
| `uniagent_mcp_servers` | `dict[str, MCPServerProfile]` | 静态 MCP 服务池（启动时与 DB 动态表合并） |

在 `.env` 中设置 `UNIAGENT_REASONING_EFFORT=high`，会将推理强度写入 UniAgent 生成的 `RunConfig.model_settings.reasoning.effort`。省略该变量或留空时沿用原有 SDK 行为。字典形式的 `run_config` 通过 SDK 的 `ModelSettings.resolve()` 合并，调用方提供的非空 `reasoning` 字段整体优先。直接传入的 `RunConfig` 实例原样使用。

安装 `nonebot-plugin-uniagent[langfuse]` 后，同时设置 `LANGFUSE_PUBLIC_KEY` 和 `LANGFUSE_SECRET_KEY`，并启用 `UNIAGENT_TRACING`。`configure_tracing()` 在插件加载时初始化 Langfuse 客户端和 OpenInference 插桩，重复调用只初始化一次。未设置 `UNIAGENT_TRACING_API_KEY` 时，OpenInference 替换 SDK 的默认 processor，避免使用 `OPENAI_API_KEY` 向 OpenAI 导出 trace。设置该字段时，OpenInference 追加 processor，两个后端同时接收 trace。使用 Langfuse 独占模式时，请在 UniAgent 加载后调用 `register_trace_processor()` 添加自定义 processor。

可选依赖缺失时，插件记录 warning 并保留 SDK 原有的 tracing 行为。NoneBot 关闭时，插件在工作线程中调用 Langfuse 的 `flush()`。

---

## 4. 核心子系统设计

### 4.1 即插即用多插件路由与可替换策略 (`runtime/router.py`, `runtime/strategies.py`)

- **双形态声明即挂载（`@uniagent.agent`）**：同时支持 `@uniagent.agent` / `@uniagent.agent(...)` 装饰工厂函数与 `ops = uniagent.agent(Agent(...))` 单表达式直包两种形式，自动复用 `agent.name` 为 `key`、`handoff_description` 或函数 docstring 为路由描述，返回值直接是原 `Agent` / `SandboxAgent`；未指定 `perm_node` 时自动向 `uniperm` 注册 `uniagent.agent.<key>`（默认策略受 `uniagent_default_agent_perm` 控制）。
- **四级路由解析优先级**：
  1. **场景 Pin 绑定**（`/agent route pin <key>`，存储在 `uniagent_scene_route`）：仍对当前用户执行 `check_turn_perm` 权限复核，越权直接拒绝而非静默放行；
  2. **候选集过滤**：结合 `routable=True`、`uniagent_agent_policy`（全局/会话级启停）与当前用户 RBAC 权限，过滤出可见候选智能体；
  3. **可插拔 `RoutingStrategy` 协议**：默认使用 `SDKRouterStrategy`（将候选智能体以 `handoff` 或 `as_tool` 组合进 `uniagent_router`，保留闲聊兜底并传入 `(session_key, user_id)` 粘性提示 `last_agent_key`）；调用 `set_routing_strategy(custom_strategy)` 可无缝切换为规则路由、提示词路由或语义检索路由；
  4. **按 `(session_key, user_id)` 有界 LRU 粘性记忆**：避免群聊中用户 A 触发的专家智能体意外劫持用户 B 的下一轮对话。
- **零反向依赖的 HITL 恢复**：`@uniagent.agent(..., routable=True|False, formatter=...)` 统一承载可恢复智能体（即使直接调用 `uniagent.reply(ops_agent, ...)` 也会自动写入 `mounted:<key>`，无需单独 `bind_resumable`）；`execution/hitl.py` 前向调用 `agent_router.resolve_resumable_entry()` 恢复实例与格式化器。
- **原生 SDK 对象透传查询**：`list_tools(ctx)`、`list_skills(ctx)`、`list_mcps(ctx)` 分别直接返回原生 SDK `Tool`、`SkillMetadata`、`MCPServer` 对象（零自定义 DTO 包装），命令层或业务层自行按需读取 `.name` / `.description` 等字段。

在 Python 中用 `set_routing_strategy(SDKRouterStrategy(instructions=..., extra_tools=...))` 自定义 SDK 路由。`instructions` 接受字符串或同步回调 `(ctx, candidates) -> str`，回调接收当前 `TurnContext` 和过滤后的候选列表，候选为空时也会调用。命中粘性路由时，SDK 路由器在解析后的指令末尾附加上一轮的专家提示。`extra_tools` 接收原生 SDK 工具序列，工具会加入 `mounted:__default__` 和 `mounted:__router__`，并排在候选智能体转换出的工具之前。跨进程恢复 `mounted:__default__` 或 `mounted:__router__` 时使用内置路由配置。

### 4.2 SDK 原生渐进式 Skills、工具/MCP 透传与统一资源绑定 (`runtime/tools.py`, `runtime/skills.py`, `runtime/mcp.py`)

#### Skills 渐进式披露（绝不把 `SKILL.md` 正文塞进 System Prompt）

- **扫描阶段 (`SkillCatalog`)**：只解析 `SKILL.md` 的 YAML frontmatter（`name`、`description`、`path`、`perm_node`），零正文内存常驻；支持 `/agent skill reload` 热刷新。
- **沙箱智能体 (`SandboxAgent`)**：复用 SDK 原生 `agents.sandbox.capabilities.skills.Skills` + 自定义 `ScopedLazySkillSource(LazySkillSource)`：
  - 基于当前 `(agent_name, session_key, user_perm)` 动态过滤可见技能集合；
  - 通过 `SandboxPathGrant(read_only=True)` 只读挂载到沙箱 `.agents/` 目录，由 SDK 原生 `_LoadSkillTool` 按需加载说明与附带脚本/参考文档。
- **普通智能体 (`Agent`)**：在 `prepare.py` 注入紧凑的 `<available_skills>` 名称+简介目录，并动态挂载带白名单与 `Path.is_relative_to()` 路径穿越校验（单文件 64KB 上限）的 `read_skill(name, relative_path="")` 工具按需读取。

#### 统一资源绑定与 4 层叠加规则 (`ResourceBindingRecord` / `/agent bind`)

将天然可发现的跨边界资源 **MCP Server** 与 **Skill** 统一收敛到 `uniagent_binding` 表，按由粗到细 4 层覆盖结算（更具体层级覆盖通用层级）：

```text
(*, global)  <  (*, session_key)  <  (agent_name, global)  <  (agent_name, session_key)
```

每条绑定可附带独立 `perm_node`（由 `uniperm` 实时校验当前用户或合并批次中所有发言人的权限交集），管理员可随时通过 `/agent bind add <mcp|skill> <name> [--agent <key>] [--perm <node>] [--global]` 将 MCP 服务或技能动态挂载给指定普通智能体或沙箱智能体。

而纯 Python `@function_tool` 保持 100% 原生代码态与零全局工具注册表：
- 代码中通过 `Agent(tools=[...])` 或在 Handler 中配合 NoneBot2 `Depends` 传入 `extra_tools=[...]` 按请求注入（`coalesce` 并发合并按 `extra_tools` 隔离分桶，杜绝工具泄漏）；
- 运行时由管理员通过 `/agent tool enable|disable|approval|perm` 统一控制启停、审批与角色可见性。

### 4.3 并发控制、消息合并（Coalesce）与断层自愈 (`execution/concurrency.py`, `runner.py`, `runtime/sessions.py`)

```mermaid
flowchart LR
    U["入站消息 (session_key, user_id, agent)"] --> G["全局 Semaphore (max_concurrency)"]
    G --> MODE{"uniagent_concurrency"}
    MODE -- "reject" --> REJ["会话忙碌 -> status='busy'"]
    MODE -- "cancel_previous" --> CXL["取消进行中 Task 后执行"]
    MODE -- "queue" --> Q["校验 max_queue_size -> 串行排队"]
    MODE -- "coalesce" --> COAL{"已有 Leader 在跑?"}
    COAL -- "是" --> INBOX["入 PendingInbox (按 (user_id, agent) 分桶) -> 立即返回 status='merged'"]
    COAL -- "否" --> LEAD["成为 Leader: 防抖 debounce_ms -> 执行本轮"]
    LEAD --> DRAIN["排空 Inbox 同桶/异桶积压消息 (权限取交集)"]
    DRAIN --> HEAL["异常退出时 sanitize_trailing_calls 清理悬挂 function_call"]
```

- **权限与目标隔离**：`PendingInbox` 按 `(user_id, agent)` 分桶（`coalesce_scope="session"` 时保留相同 `agent` 并对所有合并用户的权限取交集），杜绝低权限用户的缓冲消息借高权限 Leader 的身份或特权 Agent 越权执行。
- **断层自愈**：若上一轮因取消、网络断开或异常中断导致 Session 尾部残留没有对应 `function_call_output` 的悬挂 `function_call` 项，`sessions.sanitize_trailing_calls()` 会在下轮运行前自动剥离尾部坏项，避免 OpenAI API 报 400 永久锁死会话。
- **资源兜底**：`sandbox_store.start_reaper()` 后台按 `uniagent_sandbox_idle_ttl` 自动释放空闲活体沙箱，防止容器/本地句柄泄漏。

### 4.4 HITL 断点续跑与原子防重放 (`execution/hitl.py`)

```mermaid
sequenceDiagram
    autonumber
    participant User as 用户 / 管理员
    participant Runner as execution/runner.py
    participant SDK as OpenAI Agents SDK
    participant HITL as execution/hitl.py
    participant ORM as ORM (uniagent_approval)

    User->>Runner: 触发带 needs_approval 的工具或 MCP 调用
    Runner->>SDK: Runner.run / run_streamed
    SDK-->>Runner: result.interruptions + result.to_state()
    Runner->>HITL: persist_interruptions(RunState.to_string())
    HITL->>ORM: 写入 ApprovalRecord (status='pending', expires_at)
    Runner-->>User: 返回 approval_ids (status='approval_required')

    User->>HITL: /agent approve <id> 或 /agent reject <id> [reason]
    HITL->>ORM: 原子条件更新 WHERE approval_id=? AND status='pending'
    HITL->>HITL: 校验会话隔离 (跨会话需 uniagent.admin) & 解析 agent / mounted:*
    HITL->>SDK: RunState.from_string(..., context_override=最新 TurnContext)
    HITL->>SDK: state.approve/reject -> 续跑至完成
    HITL-->>User: 渲染最终结果并触发 @on_completed 回调
```

---

## 5. 数据持久化与 ER 设计

对话历史由 SDK 原生 `SQLAlchemySession` 管理（复用 `nonebot-plugin-orm` 引擎，表名 `uniagent_sessions` 与 `uniagent_messages`）。`uniagent` 自身维护 **8 张配置与状态表**：

```mermaid
erDiagram
    UNIAGENT_APPROVAL {
        string approval_id PK
        string session_key
        string agent_name
        string resumable_key
        string requester_id
        string item_kind "tool | mcp"
        string tool_name
        json tool_args
        text run_state_json
        string status "pending | approved | rejected | expired"
        string decided_by
        datetime expires_at
        datetime created_at
    }

    UNIAGENT_SANDBOX_STATE {
        int id PK
        string session_key UK
        string agent_name
        text session_state_json
        datetime updated_at
        datetime created_at
    }

    UNIAGENT_MCP_SERVER {
        string name PK
        string transport "stdio | sse | streamable_http"
        string command
        json args
        json env
        string url
        json headers
        bool enabled
        datetime updated_at
    }

    UNIAGENT_TOOL_POLICY {
        int id PK
        string scope_key "global | session_key"
        string tool_name
        bool enabled
        bool require_approval
        string perm_node
        datetime updated_at
    }

    UNIAGENT_BINDING {
        int id PK
        string resource_kind "mcp | skill"
        string resource_name
        string target_agent "* | agent_name"
        string scope_key "global | session_key"
        string perm_node
        bool enabled
        datetime updated_at
    }

    UNIAGENT_MODEL_OVERRIDE {
        string scope_key PK "global | session_key"
        string model_name
        datetime updated_at
    }

    UNIAGENT_AGENT_POLICY {
        int id PK
        string scope_key "global | session_key"
        string agent_key
        bool enabled
        datetime updated_at
    }

    UNIAGENT_SCENE_ROUTE {
        string session_key PK
        string agent_key
        datetime updated_at
    }
```

---

## 6. 结果信封 (`TurnOutcome[TOutput]`) 与消费模式

```python
TurnStatus = Literal[
    "completed",
    "approval_required",
    "guardrail_blocked",
    "busy",
    "merged",
]
```

| 入口 API | 行为与适用场景 |
| :--- | :--- |
| `await uniagent.run(agent, input, context=ctx)` | 纯执行不发消息，返回 `TurnOutcome[TOutput]`（适合 `output_type` 结构化输出、后台任务、多步编排） |
| `ts = uniagent.stream(agent, input, context=ctx)` | 返回 `TurnStream[TOutput]` 异步事件流，支持 `ts.cancel()` 与 `await ts.outcome()`（`coalesce` 模式自动降级为 `queue` 保持事件流语义） |
| `await uniagent.reply(agent, input, context=ctx, formatter=...)` | 通过已注册 `StreamRenderer` 流式推送到当前渠道并返回 `TurnOutcome`；结构化输出抑制裸 JSON 碎片，生成完毕后经 `formatter` 渲染并附带 `artifacts` |
| `await uniagent.dispatch_agent(input, context=ctx)` | 经 `agent_router` 解析最佳挂载智能体并调用 `reply()` |
| `@uniagent.on_completed(agent)` | 指定智能体完成后执行回调 `(outcome, ctx)`，包括 HITL 审批续跑后的完成 |
| `@uniagent.on_completed()` 或 `@uniagent.on_completed` | 任意智能体完成后执行回调 `(outcome, ctx)`，包括 HITL 审批续跑后的完成 |

完成钩子支持同步和异步回调。先按注册顺序执行该智能体的钩子，再按注册顺序执行全局钩子。某个钩子抛出异常时记录 warning 并继续执行剩余钩子。

---

## 7. 权限体系与 `/agent` 命令矩阵

| `uniperm` 节点 | 默认策略 | 覆盖范围 |
| :--- | :--- | :--- |
| `uniagent.chat` | `deny` | 发起对话与内置 `UNIAGENT_AUTO_CHAT` 路由入口 |
| `uniagent.clear` | `deny` | `/agent clear`、当前会话 `info/clear/pop/cancel` |
| `uniagent.approve` | `deny` | `/agent approve|reject|pending`（同会话内审批） |
| `uniagent.admin` | `deny` | `status`、`model`、`route`、`bind`、`mcp`、`tool`、`skill`、`sandbox` 及跨会话管理/审批 |
| `uniagent.agent.<key>` | `uniagent_default_agent_perm` | `@uniagent.agent` 自动注册的业务智能体访问权限 |

### 命令树概览（支持 `/agent` 与 `/agent <group>` 分级帮助）

- `/agent status` — 运行时总览（模型、并发、MCP、技能、沙箱、待审批数）
- `/agent session info|list|clear [session_key] [--sandbox]|pop [count]|cancel [session_key]`
- `/agent model list|set <model> [--global]|reset [--global]`
- `/agent route list|pin <key>|unpin|enable|disable <key> [--global]`
- `/agent bind list [--agent <key>]|add <mcp|skill> <name> [--agent <key>] [--perm <node>] [--global]|remove <mcp|skill> <name> [--agent <key>] [--global]`
- `/agent clear [--sandbox]` | `/agent approve <id>` | `/agent reject <id> [reason...]` | `/agent pending [--all]`
- `/agent mcp list|reload|add <name> <transport> <target> [extra...]|remove|enable|disable <name>`
- `/agent tool list [--agent <key>]|enable|disable <name> [--global]|approval <name> <on|off|default> [--global]|perm <name> <node> [--global]`（无 `--agent` 时通过 SDK `AgentBase.tools`/`get_mcp_tools()` 直查全部已挂载/活体 Agent；带 `--agent` 时调用 `prepare_agent` + `get_all_tools()` 返回实时生效工具、MCP 与技能）
- `/agent skill list [--agent <key>]|enable|disable <name> [--agent <key>] [--global]|perm <name> <node> [--agent <key>] [--global]|reload`
- `/agent sandbox list|release [session_key]`
