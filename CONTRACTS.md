# Harness Core — Protocol & Contract Baseline (v1 + accepted v2 foundation)

> **Status:** 初版规范（2026-10-28）。供 P0/P1 实现与 Contract Tests 使用。  
> 本文定义**语义与不变量**，字段/示例是建议的最小契约，不是现成可导入的 Python 实现。规范变更需更新版本、Fixture、测试与 ADR。  
> **实施入口：** 当前按 [`Batch01–Batch16 计划`](docs/superpowers/plans/2026-10-28-harness-rebuild-batch01-16.md) 执行；Batch01 的落地契约补充见文末[附录 A](#附录-abatch01-实现契约补充)。
> **版本边界：** 本文既有条款及附录 A 描述当前 v1 实现。§7 是 W0–W9 已接受的 v2 Contract，§7.7 为 W4 模型流基础，§7.8 为 W5 提前派发与恢复增量，§7.9 为 W6 单 Worker 工具调度，§7.10 为 W7 通用工具接入面，§7.11 为 W8 有界继续，§7.12 冻结 W9 Snapshot 来源清单、AutoCompact 与授权对话检索。§8 是 ADR-0019 接受的后续统一执行目标契约，尚无实施 Batch；契约接受不代表代码已实现。§8.9 是 2026-11-29 快速推理与独立工具任务的待批准提案。已有 v1 Run 按 v1 恢复或经验证迁移。

## 0. 全局约定

- **三种权威**：Runtime 拥有 Run 状态；Domain Service 拥有业务事实和资源授权；Memory Service 拥有长期知识。模型、浏览器、工具返回都不是权限权威。
- **三层通信**：外部 API/Transport command、Core 内部 Ports/contracts、前端安全 Event projection 分开定义。不要将 FastAPI Request、ORM、vendor SDK 对象写进 Core Contract。
- **ID**：`session_id`、`run_id`、`step_id`、`model_call_id`、`invocation_id`、`approval_id`、`event_id` 均为不透明、稳定标识。`thread_id` 只作为旧系统/客户端的映射别名；新 Core 默认使用 `session_id`。
- **版本**：对外/持久化对象必须有 `schema_version`；`CapabilityDefinition` 有独立 `capability_version`；Checkpoint/Context 算法有策略版本。未知不兼容主版本必须拒绝，不可静默回退。
- **编码**：所有持久化/跨进程对象 JSON-safe、UTC ISO-8601 时间、显式枚举与有界载荷；类型适配写在 Transport/Store/Provider Adapter。
- **Null semantics**：未知 usage/cost/remote outcome 用 `null`/`unknown`；不得虚构为 `0` 或成功。
- **隐私**：原始 chain-of-thought、API key、完整未经处理的 provider 请求/响应、非必要用户历史不得进入 RuntimeEvent、SSE、Trace 或 Eval artifacts。
- **信任标签**：`trusted_instruction`（仅由受信配置生成）/`authorized_data`/`untrusted_data`。授权访问的数据仍是数据，不等于可执行指令。

## 1. Execution Protocol

### 1.1 核心实体与权责

| Contract | 最少字段 | Owner / 要点 |
|---|---|---|
| `SessionRef` | `session_id`, `owner_ref`, `created_at`, `schema_version` | Conversation/Session service 负责会话归属及历史；Core 只引用。`thread_id` 在 Transport Adapter 映射。 |
| `RunRequest` | `schema_version`, `session_id`, `input`, `agent_profile_ref`, `client_request_id`, `run_options`, `reasoning?`, `permission_mode?` | 外部输入，仅允许提供请求内容/可选偏好；Runtime 创建权威 ID；不得包含可信 identity/approval/status。`reasoning` 见 §7.14，`permission_mode` 见 §1.8，缺省表示 `manual`。 |
| `ExecutionContext` | `schema_version`, `run_kind`, `principal_id` (authenticated actor), `principal_kind`, `authorization_subject_ref?`, `delegation_ref?`, `tenant_id`, `roles/scopes`, `run_id`, `trace_id`, `session_id?`, `task_query_id?`, `parent_run_id?`, `parent_step_id?`, `profile_id?`, `profile_version?`, `capability_allowlist`, `source_allowlist`, `policy_version`, `deadline`, `scheduler_scope_key?` | **受信** Application Identity/Policy/Runtime 共同创建，逻辑不可变；不得由模型、记忆、前端覆盖。`run_kind=conversation` 时 `session_id` 必填且 `task_query_id` 为空；`run_kind=task` 时 `session_id` 为空且 `task_query_id` 必填；`run_kind=child` 时两者均为空且父 Run/Step 必填。Child 的 actor/subject/delegation 必须由服务端从父 Context 派生。`scheduler_scope_key` 只确定本 Worker 内的资源排队作用域，不授予权限。匿名 Run 禁用；系统 Run 必须显式使用 system actor。 |
| `RunState` | `run_id`, `state_version`, `status`, `run_kind?`, `profile_id?`, `profile_version?`, `parent_run_id?`, `parent_step_id?`, `child_depth?`, `current_step_id`, `budget_snapshot`, `pending_*_refs`, `last_durable_sequence`, `policy_version`, `deadline`, `timestamps`, `terminal_error`, `permission_mode?` | Runtime 是唯一状态转换者；Store 使用 CAS/原子提交。Core-P3 使用 RunState schema 1.1 保存 Profile/parent/child 关系字段；旧 1.0 保持可读。§7.14 的 reasoning 选择使用 schema 1.3 保存 `reasoning_requested`/`reasoning_effective`；§1.8 的权限模式使用 schema 1.4 保存，旧 1.0–1.3 缺省读取为 `manual`。 |
| `StepRecord` | `step_id`, `run_id`, `parent_step_id?`, `kind`, `status`, `started_at`, `ended_at?`, `correlation_ref?` | 一次 model/context/tool/approval 控制操作；可关联多个事件。 |
| `RunResult` | `run_id`, `status`, `final_output_ref?`, `safe_error_code?`, `usage_summary?`, `finished_at` | 终态摘要；usage 仅保存安全的计数投影，缺失值保持 null；不代替 Transcript/Event。 |
| `RunBudget` | `schema_version`, call/Step limits and counters, known/estimated/reserved input/output token ledger, estimator version | Runtime 原子/串行计量，恢复时不重置；v1 payload 保留旧格式，v2 缺失 provider usage 明确保留未知。 |

**P1 状态**：`queued`, `running`, `succeeded`, `failed`, `cancelled`, `timed_out`。  
**预先保留、P2 实现转移**：`waiting_approval`, `waiting_reconciliation`, `interrupted`, `recovering`。  
**Core-P3 实现转移**：`waiting_child`。
`waiting_reconciliation` 表示外部副作用结果不确定，不能盲目重试；不能与普通模型失败合并。

```text
queued -> running | cancelled | failed
running -> succeeded | failed | cancelled | timed_out
running -> waiting_approval | waiting_reconciliation | interrupted | waiting_child      (P2/P3)
waiting_approval -> running | cancelled | failed | timed_out          (P2)
waiting_reconciliation -> recovering | failed | cancelled           (P2, 需对账证明)
interrupted -> recovering | cancelled | failed                         (P2)
recovering -> running | waiting_approval | waiting_reconciliation | cancelled | failed | timed_out  (P2)
recovering -> waiting_child | cancelled | failed | timed_out                           (P3)
waiting_child -> running | cancelled | failed | timed_out                                (P3)
terminal [succeeded/failed/cancelled/timed_out] -> no transition
```

RunState schema 1.0 继续按原契约恢复；Core-P3 的 `waiting_child` 使用 schema 1.1 和 Checkpoint 2.5，并须通过父子关系 Fixture 与重启恢复测试。不得用 `waiting_approval` 或普通 `SessionService.run()` 代替。

取消表示 Runtime 已确认不会启动新步骤，且对已启动的外部动作采取能力允许的取消/对账处理；**不能把网络断连当成取消**。外部动作一旦有不确定结果，先记录事实并停在可对账状态，不能假定取消已经回滚副作用。`cancel_requested` 是控制命令/标志，不是已完成取消。

若非终态 Run 在恢复前已有持久化的 `request_cancel` 回执，Runtime 必须在恢复循环前消费该请求并提交 `cancelled` 终态，不得发起新的模型调用或工具调用。若 Journal 显示工具 Invocation 已提交但结果缺失，`READ` 可记录为 `cancelled`；写入或外部副作用能力必须将结果记录为 `unknown_outcome`。该工具结果、已结束的 Step、取消事件、终态 `RunResult` 和 Checkpoint 必须在同一个 `JournalCommit` 中提交；不得重投该 Invocation。

`RuntimeCommand` 为受信命令联合类型：`create_run`, `request_cancel`, `submit_approval`, `request_resume`。携带认证 actor、幂等命令 ID、期望 `state_version`；Transport 不得直接修改 RunStore。Task Run 命令以可信 `task_query_id` 关联授权主体和 Run，不得通过伪造或继承 Session 建立授权。

Batch03 的 `create_run` 命令将 `command_id` 绑定到 `client_request_id`，创建时 `expected_state_version=0`；命令含认证 actor、外部 `RunRequest` 和应用服务构造的 `ExecutionContext`，三者的 principal/tenant/session 必须一致。`request_cancel` 命令含 actor、Run ID、唯一命令 ID 和所观察到的 `expected_state_version`；首次接纳时先持久化回执，再通知 Runtime 取消。回执写入失败时不发送取消信号；相同命令重放会再次通知 Runtime，并返回最初记录的状态快照。复用 ID 但改变内容或首次接纳时使用过期版本必须拒绝。

创建请求去重范围为 `(tenant_id, principal_id, session_id, client_request_id)`。同 key、同规范请求返回已接纳的 Run；同 key、不同请求内容冲突。每个 Session 同时最多接纳一个活动 Run；不同 key 遇到活动 Run 时返回明确 busy。Batch03 的 InMemory 实现仅在进程内有效；Batch04 SQLite Journal 持久化请求摘要、Run owner 和活动槽位。若首次创建在 RunState 提交前失败，释放活动槽位但保留去重记录；同 key 重试会原子地重新占位，若已有其他活动 Run 则返回 busy。重启后终态请求可以读取已提交结果，非终态 Run 保持 busy，直到 Batch05 定义并验证恢复行为。

### 1.2 Loop & Decision

唯一 P1 Loop 策略：准备 Context → 调用模型 → 验证结构化 Decision → 工具执行/结束 → 记录 observation → 重复。Runtime 拥有状态和边界动作，Loop 不直接调用状态 Store。

- 模型决定的 `ModelDecision` 仅有两种受支持的**语义**：`invoke`（携带一个或多个 tool proposal）与 `final`（携带最终答复，`disposition=answered|refused`）。
- 非终态文本增量由 `ModelStreamEvent` 表达，不另设会偷偷终止 Run 的 `respond` 状态。
- 模型无效/未知 Decision → 安全验证错误或有界模型纠正尝试；不得自动调用猜测的工具。
- `LoopStepOutcome`（内部）仅可提出 `request_model`、`request_invocation`、`return_final`、`abort` 等结果；由 Runtime 作权威提交。`await_approval` / `reconcile` 在 P2 启用。
- Phase 1 最多支持显式有界的单批 read tool proposals；若实现并行，必须声明顺序、部分失败和取消语义。不得提前投递尚未校验完整的流式参数。

### 1.3 Model Gateway 合同

```text
ModelRequest:
  schema_version, model_call_id, run_id, trace_id
  context_snapshot_ref / typed_messages, tool_definitions
  model_policy, required_provider_features, output_reserve, deadline
  response_schema?, stream?
  reasoning? (ReasoningConfig), continuations? (private, non-serialized)
ModelResponse:
  model_call_id, provider_id, model_id, normalized_decision
  finish_reason, usage? (nullable), latency_ms?, first_token_latency_ms?, safe_error?
  provider_continuation? (private, non-serialized)
ModelUsage:
  input_tokens?, output_tokens?, cache_read_tokens?, cache_write_tokens?
  cache_miss_tokens?, cost_usd_micros? (each nullable)
ModelStreamEvent:
  model_call_id, kind[text_delta | tool_proposal_delta | completed | failed] (v1 legacy)
  ordered_offset?, safe_payload
ProviderCapabilities:
  supports_tools, supports_stream, supports_structured_output
  structured_output_mode? (json_schema | json_object)
  supports_parallel_tool_calls, max_context_tokens?, usage_availability
  reasoning? (ReasoningCapabilities)
ReasoningConfig:
  mode: auto | enabled | disabled, effort?
ProviderContinuation:
  schema_version, ref, provider_id, protocol, payload (opaque, adapter-defined)
  tool_call_ids, payload_digest?
```

`ModelStreamEvent` 的上述字段与 `tool_proposal_delta` 仅保留为 v1 历史实现描述。新 v2 Run 的公开模型流只允许 §7.7 明确列出的安全投影；`tool_proposal_delta` 不能构造或解析。

`ModelResponse.finish_reason=error` 表示模型调用失败：Runtime 将 Model Step 和 Run 终结为失败并记录 `model.failed`，使用安全错误码 `model_error`；`safe_error` 不直接进入默认事件、结果或日志。`length`、`content_filter` 和 `unknown` 本身不覆盖 normalized decision 的语义。

`ModelUsage` 的 cache read/write/miss 是 provider 明确报告的输入 token 拆分，不能再加到 `input_tokens`；当 `input_tokens` 已知时，所有已知拆分项之和不得超过它。缺少字段保持 `null`，不从总输入中推算。`cost_usd_micros` 仅在受信 Provider Adapter 收到明确、非负的微美元金额时填写，无定价来源时保持 `null`。`latency_ms` 是完整模型请求耗时；`first_token_latency_ms` 是流式请求收到首个非空文本、拒绝文本或工具调用增量的耗时，无法观测时保持 `null`。

`ModelGateway` **不得**执行工具、签发权限或推进 Run 状态。请求不支持的必需模型特性时，必须明确报错或执行**可信且已声明**的降级；不得假装厂商功能完全一致。Adapter 内处理 vendor SDK、认证、模型参数、速率限制/错误归一；重试层与 Runtime 的预算必须避免重复计数或双重重试。

`ProviderCapabilities.structured_output_mode` 声明 Provider 实际能强制的结构化输出线格式。`json_schema` 表示请求必须携带 `response_schema`；`json_object` 表示 Provider 只支持通用 JSON 对象，调用方必须在 `required_provider_features` 中显式声明 `structured_output` 且**不得**携带 `response_schema`，响应结构由调用方本地校验。字段缺省（`null`）保持旧行为，按 `json_schema` 处理；该字段仅在 `supports_structured_output=true` 时有效。Adapter 不得静默丢弃 Schema，也不得在声明 `json_object` 时发送 Schema。

**Provider 无关 Reasoning 契约（v1，2026-11-20 接受）。** `ReasoningConfig` 只表达用户/宿主意图（`auto | enabled | disabled` 及可选 `effort`）；`ReasoningCapabilities` 只声明 Provider Adapter 可验证的能力（支持模式、默认模式、effort 集合、是否要求带工具续接、续接协议标识）。模型最终输出（`FinalAnswer`）、工具调用（`ToolProposal`）、Provider 私有续接（`ProviderContinuation`）与可选的公开推理摘要必须分开建模；`reasoning_content` 之类厂商字段不得成为通用契约字段，只允许出现在 Adapter 解释的 `ProviderContinuation.payload` 中。`ModelRequest.continuations` 与 `ModelResponse.provider_continuation` 是私有字段，不进入 `to_dict()`/事件/Trace；当前批次不实现公开推理摘要。Adapter 根据实际 API 版本与模型能力映射请求参数；未知 effort 或 Provider 明确拒绝的请求形状（例如 thinking 模式禁止的 `tool_choice`）必须明确失败，不得静默改写用户意图。`auto` 不得被 Adapter 解释为强制关闭思考：省略能力参数时按 Provider 默认语义处理。

**独立单次推理的模型调用作用域（2026-11-29 提案）。** Context Engine 增加窄入口 `build_inference(*, invocation_id, model_call_id, user_text, user_ref, fragments=())`，复用既有 Snapshot 组装与预算规则，但不要求 Session、Task Query 或父 Run 绑定。单次助手推理（§8.9）的 `ModelRequest.run_id` 与 `ContextSnapshot.run_id` 统一携带模型调用关联 ID `assist:<invocation_id>`；该 ID 只关联同一次调用，从不进入 Runtime 的 Run 入口或 Run 状态，不创建 Run 记录和聊天 Transcript。该 Snapshot 结构上不能用于 Run：它没有、也不得从关联 ID 推导 Run 所需的身份、Session/Task Query/父 Run 绑定与预算事实；需要 Run 语义的调用必须走正常 Context 构建路径。本作用域不改变 `ModelGateway` 不执行工具、不签发权限、不推进 Run 状态的约束。

### 1.4 Capability & Tool Invocation

| Contract | 必要语义 |
|---|---|
| `CapabilityDefinition` | `capability_id`, `capability_version`, `action_id`, `description`, `input/output_schema`, `effect_class=read|write|external_side_effect|interaction`, `risk_class`, `permission_requirements`, `approval_policy_ref?`, `timeout`, `retry_class`, `idempotency_requirement`, `concurrency_class`, `input/output_bounds` |
| `ToolInvocation` | `invocation_id`, `run_id`, `step_id`, `model_call_id`, `capability_id/version/action_id`, **canonical** arguments + `arguments_digest`, trusted actor/subject/delegation/scope reference, stable `idempotency_key`, attempt/deadline, approval ref? |
| `ToolResult` | `invocation_id`, `status=succeeded|failed|rejected|timed_out|cancelled|unknown_outcome`, bounded typed result, safe error category/code, retryability, attempt/latency, output digest, provider correlation? |

Batch204 起，新写入的 ToolResult 在原始输出通过 Executor 的 output schema 与大小限制校验后，生成 `observation-projection-v2` 投影，再以同一投影提交 Journal 并供 Loop/Context 使用。投影递归移除大小写不敏感的敏感键名字段，不截断、不扫描普通文本；投影后的对象仍受 `MAX_TOOL_OUTPUT_BYTES` 限制，不要求满足可能因移除敏感字段而失配的原始 output schema。`output_digest` 对投影后的输出计算。无 `output_projection_version` 的旧 Journal 结果保留其已存储输出及 digest，按 v1 Observation 规则重放，不补算 v2 摘要。

**Tool pipeline**（不可跳过）：

```text
ModelDecision.invoke
  -> Registry resolve pinned capability version
  -> schema/size validation + reject authority-field pollution
  -> Policy authorize(ExecutionContext, action, resource/args)
  -> Approval barrier if required (P2)
  -> persist InvocationIntent before external dispatch
  -> ToolExecutionPort.invoke(..., restricted trusted context)
  -> normalize ToolResult + persist outcome
  -> feed observation to Context/Loop
```

Registry 负责**发现和工具定义投影**，不是授权机关。业务 Domain Service 必须独立检验资源所有权。Tool output 一律作为不可信 observation。ToolAdapter 类型（Python/HTTP/MCP/Sandbox）不改变 Loop。副作用类别与并发安全类别分别由可信 `CapabilityDefinition` 声明；只有 `READ + PARALLEL_SAFE` 可共享调度租约，模型输入不能改变分类或提升权限。

P1 Core 对能力 `input_schema` 执行一个明确的 JSON Schema 子集：`type`、`enum`；对象的 `properties`、`required`、`additionalProperties`；字符串的 `minLength`、`maxLength`；数值的 `minimum`、`maximum`；数组的 `items`。`title`、`description`、`default`、`examples` 仅作注解。其他校验关键字（例如 `pattern`、`$ref`、`allOf`）和格式错误的 schema 必须在工具派发前拒绝，不得静默忽略。P1 后续支持更多关键字时，需以 Contract Test 覆盖其拒绝和通过语义。

Batch02 的运行中取消会中断等待中的模型调用和只读工具调用；Run deadline 到期会终结 Run，能力自身的 `timeout_seconds` 到期会记录工具 `timed_out` 结果。在 P1 仅有只读 Fake 工具，因此本地取消可记录 `cancelled`。未来外部副作用的中断必须采用 `unknown_outcome` / reconciliation 语义，不能把协程取消解释成效果回滚。

- 读取型工具：只有在声明为幂等、失败类型确定且预算允许时重试。
- 写/外部副作用：需要稳定 `idempotency_key`、durable intent、结果查询或显式对账策略。一次尝试结果未知时标记 `unknown_outcome`；不得产生新 key 重做。
- P1 Fake Tool 不接真实写服务。**在 P2 持久化/审批/对账通过前禁止真实外部写能力。**

### 1.5 Policy / Approval

- `PolicyDecision = allow | deny | require_approval`，由可信 Policy Port 返回；默认拒绝未知 capability/身份/权限。
- `ApprovalRequest`：`approval_id`, `run_id`, `invocation_id`, actor/tenant, action + version, **canonical arguments digest**, resource digest, effect/risk, policy version, created/expires, redacted presentation。
- `ApprovalDecision`：approval ID、digest、authenticated approver、decision `approved|rejected|expired|revoked`、time、reason/version。不得接受修改后的参数作为“同一审批”。
- Approve 后仍需复验当前主体、资源权限、参数 digest、有效期和策略版本；批准不能自动绕过 Domain Resource ACL。
- **授权校验每次执行必需；人工审批按风险策略触发，非所有写动作一律必须弹窗。**

### 1.6 Run Journal / Checkpoint / Event

`RunJournalPort` 原子处理：RunState CAS + durable event append + Step 快照 + invocation intent/result + 终态 `RunResult`/`FinalAnswer` 的共同提交事实。每个终态 `JournalCommit` 必须携带与终态及 Run ID 相符的 `RunResult`；成功结果可同时携带 `FinalAnswer`。Batch05 起，带 Checkpoint 的 `JournalCommit` 还须在同一事务中提交与新 RunState 相符的 Checkpoint。SQLite Adapter 通过一个文件数据库事务提交这些记录；schema 版本未知时拒绝启动，并要求 `foreign_keys=ON`、`journal_mode=WAL`、`synchronous=FULL`。ToolResult.output 在进入 Journal 时按保留敏感键名做递归字段投影；它不是任意文本值的秘密扫描器。RunBudget 的 reserved/used 计数随 RunState 一起持久化，未知 usage 保持 null。该实现仍按单 Worker 部署，不代表多 Worker fencing 或 exactly-once。

应用层 `TranscriptStore` 使用单独的数据存储保存 Session owner 与原始 user/assistant 文本，不与 Harness Journal 共用事务。Transcript entry 使用稳定的 Run 级 ID 幂等追加；Journal 已提交的 `FinalAnswer` 用于修复终态 assistant entry。跨存储写入失败时不假设分布式事务或 exactly-once。Transcript entry 同时携带逻辑 Turn 关联（`turn_id`、`attempt_no`、可选 `retry_of_run_id`）：同一用户请求的重试共享 `turn_id`，每次 Attempt 仍是独立 Run；append-only 语义不变，旧 Attempt 不被覆盖或删除。

```text
Checkpoint:
  schema_version, checkpoint_version, run_id, state_version, last_durable_sequence
  serialized_control_state, budget_snapshot, strategy_id/version
  pending_invocation_ref?, pending_approval_ref?, pending_question_ref?
  capability_hashes, policy_version, deadline?, checksum, timestamp
```

`serialized_control_state` 只保存 Loop 决策、待处理 proposal、model 调用计数和 durable invocation 的引用；Observation 内容从 Journal invocation/result 重建。Checkpoint 编码版本与同一 Run 的 `RunBudget` 主版本一致：有限预算的 Run 写 2.6（在 2.5 的 `pending_child_intent_ref` 基础上增加压缩请求事实引用；2.1–2.6 依次兼容读取）；`RunBudget` 为 3.0（Unbounded，累计上限可为 `null`）的 Run 写 3.0。Checkpoint 与 Journal 事实的版本集合不变，主版本不匹配时拒绝恢复；旧 2.x Checkpoint 不会自动升级为 Unbounded 预算。payload 上限 512 KiB，并带 SHA-256 checksum。checksum 只检测意外损坏，不能证明写入来源可信；RunState、Journal facts、Session owner/admission 和新构造的 `ExecutionContext` 才是恢复时的权威依据。Checkpoint 与 RunState 的 run ID、state version、Journal sequence、pending refs、policy version 和 deadline 必须匹配，版本或引用不兼容时拒绝恢复。策略 ID/version、可见工具完整定义摘要和 policy version 必须与当前配置一致。

Checkpoint **不能**包含 provider credentials、完整原始推理、活 SDK 对象、ORM/HTTP 对象或 Observation body。每次恢复都重新解析身份与权限，检查 Session owner 和原始请求摘要，再从 Journal 套用较新事实；不得根据 checksum 授予身份或权限。Run deadline 保存为不可延长的绝对 UTC 时间，进程内等待使用单调时钟；审批等待也消耗原 deadline。模型调用已启动但无响应事实时，该次调用结果未知且预算计为已用；默认不重试，只有显式恢复策略允许且预算充足时才以新的 `model_call_id` 发起新调用。未知工具结果只有在定义明确为 `READ + READ_ONLY_RETRY + NONE` 时才可自动重试；其他工具停在 `waiting_reconciliation`，等待 Batch07 的核对能力；若 Adapter 已返回 `unknown_outcome`，Runtime 必须先提交该结果和 `waiting_reconciliation` 状态，不得将其当作普通 Observation 继续模型循环。持久化事实与外部业务效果不能共享事务时，不能宣称 exactly-once。

`RuntimeEvent`：

```text
EventEnvelope:
  event_id, run_id, sequence? (per-run durable monotonic)
  occurred_at, schema_version, event_type, payload_type
  step_id?, model_call_id?, invocation_id?, causation_id?, correlation_id?
  durability = durable_fact | ephemeral_delta
  safe_typed_payload
```

- Durable 事件：`run.started|completed|failed|cancelled|timed_out|paused|resumed`, `tool.intent|completed|failed|unknown_outcome`, `approval.requested|resolved`, `user_input.requested|answered`, `child.run.requested|completed`, `model.started|completed|failed`, `context.compaction.started|progress|completed|failed`（依据持久化策略保存必要事实）。
- Ephemeral：`message.delta`, `progress.delta` 等高频数据；不承诺断线逐 token 重放。
- 事件从已提交的 Journal 事实产生；单 Run durable sequence 单调、append/replay 有确定游标。消费者以 `event_id` 去重、识别 sequence gap 后 replay；SSE/前端是安全投影，不是状态真相。
- **任何 event/trace/log 不能直接转发 vendor `reasoning_content` 或原始 provider chunk。**

### 1.7 AskUser 交互（Batch14 F4，2026-11-21 提案）

浏览器 Agent 可通过内建 `ask_user` 能力向用户提出一个结构化问题；Runtime 把 Run 暂停在 `WAITING_INPUT`，由受信的答案命令在单个 Journal 事务中接纳答案并回到 `RECOVERING`，应用层随后以新的浏览器模型凭据调用 `resume` 续跑同一 Run。问题、答案与回执都是 durable 事实，不属于模型上下文或前端状态。本节是提案；实现与验证状态以 `docs/reports/Batch14-F4-AskUser.md` 为准。

- **Effect class 与审批。** `EffectClass` 增加 `interaction`。只有内建 `ask_user`（`ask_user@1.0.0`，action `ask_user`，permission `session:ask_user`，`risk=low`，`timeout=600s`，`NO_RETRY`，`REQUIRED` idempotency，`SERIAL` concurrency，无 `approval_policy_ref`）可声明 `effect_class=interaction`。Executor 在派发前拒绝非内建 `interaction` 定义（`interaction_capability_not_permitted`），且 `INTERACTION` 永不调用外部 `ToolExecutionPort`（返回失败 `interaction_requires_runtime`）；该能力实际由 Runtime 执行。审批分类对 `INTERACTION` 恒为不需人工审批——问题挂起本身就是用户决策点——但此豁免不放宽 `read`/`write`/`external_side_effect` 的既有审批规则。
- **问题与答案契约。** `AskUserQuestion` 绑定 question/run/invocation/principal/tenant/session 与 requested/expires 时间；`QuestionKind=choice|text`，`QuestionStatus=pending|answered|cancelled|expired`，只允许 `pending→answered|cancelled|expired`，resolved 为终态。问题文本 1..1000 字符；choice 问题要求 2..6 个 label 唯一且各 ≤120 字符的选项，`option_id` 由 Runtime 稳定分配（`option-1..6`，不接受客户端指定）；text 问题不得携带选项。`UserInputAnswer` 绑定 `question_id`：choice 恰好一个 `option_id`，text 恰好一个 1..1000 字符 `text`；`SubmitUserInputCommand` 的 `answer.question_id` 必须与 command 一致。`AskUserQuestion.answer_observation()` 把已接纳答案投影为 Loop observation：`{kind:"choice",option_id}` 或 `{kind:"text",text}`。
- **Run 状态机。** 新增 `RunStatus.WAITING_INPUT`、`RunState.pending_question_ref`（RunState schema `1.2`，未使用 AskUser 的 `1.0`/`1.1` 序列化不变）与 `StepKind.USER_INPUT`；`pending_question_ref` 与 `waiting_input` 互为必要条件。合法转移为 `RUNNING→WAITING_INPUT` 与 `WAITING_INPUT→{RECOVERING,CANCELLED,FAILED,TIMED_OUT}`。`RunCheckpoint.pending_question_ref` 必须与 RunState 一致，恢复时连同 `pending_invocation_ref` 一起校验。每个 root 浏览器 Run 同时至多一个 pending question。
- **TTL 与终结。** 问题 `expires_at = min(创建时刻+10 分钟, Run deadline)`，创建后不可延长；到期或取消不在答案提交路径上，而由 Runtime 以终态事务提交：取消为 `CANCELLED`/safe code `cancelled`，过期或 Run deadline 到期为 `TIMED_OUT`/`question_expired`，同一提交把问题标记 `cancelled`/`expired`。等待期间停止 Run 走既有取消语义。
- **Journal 事务。** `RunJournalPort` 新增 `load_question`、`load_user_input_receipt`、`commit_user_input(commit, fact)`。`JournalCommit.question` 与 `user_input_receipt` 在同一 CAS 事务中提交：answered question、命令回执、succeeded 的 invocation `ToolResult`（observation 见上）、清除 `pending_question_ref` 的 `RECOVERING` RunState、匹配的 Checkpoint，并在同一事务接纳 `ToolResultCommitted` loop fact；崩溃不得暴露 Loop 不可见的已接纳答案。相同 `command_id` 与 command digest 重放返回已存回执；同 key 异内容、或问题已由其他命令完成，返回 `409 conflict`。回执只含 `command_id/command_digest/run_id/question_id/status`，不含答案正文与凭据。
- **恢复。** 提交后、`resume` 前进程退出时，应用层从 Journal 读取已提交答案并重新接收浏览器模型凭据；Runtime 恢复 `WAITING_INPUT` 时要求 durable question 与 invocation、pending refs、Checkpoint、身份/会话/租约绑定一致。问题已 answered 但 Run 仍等待属于不一致，拒绝静默重放；未提交答案不能被恢复或 `resume` 伪造。SQLite Journal schema 升到 v11，新增 `questions` 与 `user_input_command_receipts` 表（回执外键问题、问题外键 Run 级联删除），旧 schema 经迁移读取，无法识别的版本拒绝启动。
- **事件与 HTTP 投影。** Durable 事件 `user_input.requested` payload 为 `{question_id,invocation_id,kind,expires_at}`，`user_input.answered` 为 `{question_id,invocation_id,kind,status}`；SSE 只投影这些引用与安全元数据，不包含答案正文、身份、凭据或 invocation 参数。`GET run status` 在 `waiting_input` 时返回安全投影 `pending_question={question_id,kind,question,options:[{option_id,label}],expires_at}`，不含 principal/tenant/session/invocation 等字段；answered/cancelled/expired 后该字段移除。答案路由 `POST /api/v2/agent/sessions/{session_id}/runs/{run_id}/questions/{question_id}/answer`，body 恰为 `{schema_version,command_id,expected_state_version,answer,model}`，`Idempotency-Key` 必须等于 `command_id`，`X-Model-Credential` 只在该精确路由由同源代理转发；`expected_state_version` 必须匹配当前 Run。成功返回该 Run 状态投影加顶层 `receipt`，随后应用层以新凭据 `resume`。资源不可见、跨 Session/Run/问题引用返回 `404 not_found`；状态版本、幂等或过期冲突返回 `409 conflict`；缺失模型凭据返回 `401 authentication_required`；请求形状或 key 不匹配返回 `400 invalid_request`。任何 receipt、SSE、Trace、日志都不含模型凭据。
- **前端与兼容。** 前端 `AskUserCard` 位于 composer 上方，支持键盘选择/输入、保留草稿、暂停发送并保留停止 Run；刷新后从 Run 状态复原。该协议是 `frontend-protocol/1.0` 的向后兼容增量：新字段均为可选，既有运行/答案请求语义不变，旧 Journal 经 schema 迁移读取；客户端不得在 `schema_version` 未升级时假设答案路由存在。F4 实现与验证状态见 `docs/reports/Batch14-F4-AskUser.md`。

### 1.8 Run Permission Modes (proposed)

Permission mode is a per-Run approval-routing preference selected at authenticated admission. Supported values are `manual`, `auto`, and `full_access`; omitted values on older clients/stored states mean `manual`. Runtime freezes the selected mode into `RunState` and restores it unchanged. A resume request cannot alter it, and a new Run does not inherit the prior Run's mode.

- All modes continue through Registry, schema validation, deterministic authorization, durable invocation intent, and the unified Executor. Missing identity/scope, capability denial, disabled tools, and domain ACL failures remain denials. Human approval cannot grant a capability or scope.
- `manual` uses the existing authenticated human approval flow. `auto` submits eligible approval-required invocations to `ApprovalReviewer`; `approve` continues only that bound invocation, while `escalate`, timeout, adapter failure, malformed output, or insufficient evidence enters the existing human approval flow. `full_access` skips per-invocation human approval and Reviewer for otherwise eligible capabilities during that Run.
- `full_access` does not create capabilities, identity, delegation, scopes, or domain authority. Domain operations requiring a separate one-use confirmation continue to require that confirmation. In particular, the field-level Bangumi merge confirmation defined by ADR-0012 is not replaced by Run mode.
- `ApprovalReviewer` is a Core port with a bounded request and structured `approve|escalate` result. Runtime uses Context Engine to build a tool-free `ContextSnapshot` for the review, containing only the task and exact proposed invocation summary. Sensitive fields are redacted. Chain-of-thought, credentials, unrelated history, memory, prior tool results, and tools are excluded.
- Reviewer calls consume the Run model-call/token budget. The durable decision binds the original invocation, canonical arguments and resource digests, actor/subject/delegation/tenant, policy and reviewer versions, and expiry. Runtime revalidates the binding and current deterministic policy immediately before dispatch. A changed invocation cannot reuse the decision.
- Reviewer decisions do not use `ApprovalDecision`, whose approver remains an authenticated human. Safe events expose decision references and outcome only, without raw model payload or sensitive arguments.
- **Registered approval policy (P3).** After Registry, schema normalization, identity, deterministic authorization, and deterministic policy checks, and before approval routing, Runtime consults matching `approval.policy` extensions registered by the trusted Host. A `deny` result terminates that invocation regardless of Run mode. A `require_human_approval` result requires an authenticated human decision for that invocation even under `auto` or `full_access`. Policies may only constrain: they cannot grant capabilities, scopes, or delegation, cannot override deterministic denials, and cannot replace domain confirmations such as ADR-0012's merge confirmation. When every matching policy abstains, or none matches, the mode's existing routing above applies unchanged. Policy failure (timeout, cancellation, exception, malformed result, or reentrancy) is treated as `deny` with an observable reason code. A host that registers no policy keeps the previous `manual`/`auto`/`full_access` behavior byte-for-byte.

This section is proposed until its ADR, fixtures, implementation, and report are accepted; the P3 lifecycle report records the approval-policy revision and its regression evidence. See `docs/adr/ADR-0022-run-permission-modes.md`.

### 1.9 Lifecycle Extensions（提案）

[Lifecycle Extension Contract v1](docs/contracts/harness-lifecycle-extensions-v1.md) 定义可信 Host 注册、各领域的类型化边界、权限策略、审批持久化、Auto 流式边界、动态上下文、暂停与完成控制、受控观测。P3 显式修订 §1.8，允许已注册策略要求真人审批且不可由 Run 模式跳过。P7 需先专项修订 Stop Hook 决议。运行约束和生效条件见 [ADR-0030](docs/adr/ADR-0030-harness-lifecycle-extensions.md)。

### 1.10 Web Retrieval Capability（提案，WEB-P0 契约；WEB-R1 修订为 v1.1）

[Web Retrieval Capability Contract v1.2](docs/contracts/web-retrieval-v1.md) 冻结默认关闭的 Run 级公开网页检索能力。仅当 Run 显式携带 `run_options["web_retrieval"]` 且可信 Host 派生作用域时，Registry 才投影 `web-retrieval` v1.0.0（`search|fetch`）；关闭时不新增工具、不出现错误文本，其余行为与接入前逐字节一致。作用域 `web.execute`/`web.confirm` 只由服务端派生，模型参数、网页内容、Memory、ToolResult 不能授予或扩大权限。

web 工具经既有 ToolBundle→Registry→Schema→ToolPolicy→Approval→InvocationIntent→Executor 旋转执行：`EXTERNAL_SIDE_EFFECT` + `REQUIRED` 幂等 + `NO_RETRY` + `QUERY` 对账；注册式审批策略 `web-retrieval-approval-v1`  服从 Run 权限模式。手动模式逐次人工确认，自动模式交给现有审批模型，完全允许模式直接执行已授权操作。拒绝策略优先，保留逐次授权复核和 Run 联网开关。网页额度按同一 model_call_id 分组，保留通用 Run 预算。`confirm_each_call` 仅做旧客户端字节兼容、不改变审批。WEB-R1 修订：部署状态与加密凭据由正式前端设置页经 `GET/PATCH /api/v2/agent/web-retrieval/config` 管理（AES-256-GCM 落库、自动生成密钥文件、revision CAS、四态可用性），保存/暂停/恢复/换钥/移除即时生效，无需 WEB 环境变量、重启或重新登录；额度按实际外呼（成功或 `effect_started=true`）计数，发送前确定失败不进入 `WAITING_RECONCILIATION`；撤权/暂停/移除后恢复执行与 `tool_result.read` 复核授权，已批准未执行调用本地拒绝并作废批准；空正文引用 `read=false`。结果未知进入 `WAITING_RECONCILIATION`，不自动重复派发。网页标题/摘要/正文/链接一律不可信；错误宇宙（`web.*`→协议分类）与公开引用 `WebSourceReference` 形状由契约冻结，引用只由已提交 Run/Invocation/结果序号派生。依据 [ADR-0040](docs/adr/ADR-0040-web-retrieval-capability-boundary.md) 与 [ADR-0050](docs/adr/ADR-0050-web-retrieval-dynamic-deployment-and-credentials.md)。

### 1.11 GenUI 交互式输出能力（提案，V2 契约）

[GenUI Interactive Output Contract v1](docs/contracts/genui-interactive-output-v1.md) 定义回答内交互卡片（GenUI spec v1）与 `ui_selection` 引用增量。仅当客户端在 `POST /api/v2/runs` 顶层显式携带 `genui:{spec_version:1}` 且部署开关启用时，该 Run 才注入固定 `EXTENSION_PROTOCOL` 指令（`genui-output-v1`）；模型以公开回答正文中的独占行 `:::otaku-ui-v1 <紧凑 JSON>` 输出白名单原语块（九类型、深度 ≤6、节点 ≤60、单行 ≤16 KiB、每答 ≤6 块）。未启用 Run、旧客户端、旧服务器与纯文本路径逐字节不变；不按关键词/正文自动启用。用户点击卡片仅把选择加入 Composer 草稿（`addSelectionToComposer`），确认后经既有结构化引用链路发送；`ui_selection` 由应用层按已提交 assistant 正文重新授权（version/块序号/控件/action 来源/选项/日期 min-max），卡片与客户端文本不授予权限、审批或工具能力。启用事实随 `run_options` 持久化；Transcript schema 15 新增可空 `interactive_ui_version`，历史上下文对启用条目以确定性控件摘要替代协议行，不重放整段 JSON。部署开关 `OTAKUNEKO_GENUI_ENABLED` 默认开启，可一键回退。依据 [ADR-0048](docs/adr/ADR-0048-genui-interactive-output-v1.md)（Proposed）。

### 1.12 富内容输出协议 v3（Rich Content Output v3，Phase A 后端契约）

在完整冻结 [Rich Content v2](docs/contracts/rich-content-v2.md)（[v2 schema](docs/contracts/rich-content-v2.schema.json) / [ADR-0049](docs/adr/ADR-0049-rich-content-output-v2.md)）且保持 v1 只读不变的前提下，v3 引入独立协商主版本 `specVersion: 3` 与线前缀 `:::otaku-ui-v3 `，规范定义以 [rich-content-v3.schema.json](docs/contracts/rich-content-v3.schema.json)、差分语料 [rich-content-v3.corpus.json](docs/contracts/rich-content-v3.corpus.json) 与 [兼容矩阵](docs/contracts/rich-content-compatibility-matrix.md) 为准（依据 `ADR-0052` 及 Owner 2026-12-28 确认的 OQ-1–OQ-8）：

- **能力协商与独立回退开关（OQ-1 / OQ-2）**：沿用现有 `POST /api/v2/agent/models/capabilities` 与 Run 创建请求顶层 `genui: {"spec_version": 3}` 及 Transcript 列 `interactive_ui_version = 3`（零新表迁移）。保留总开关 `OTAKUNEKO_GENUI_ENABLED` 并新增独立开关 `OTAKUNEKO_GENUI_V3_ENABLED`（Phase A 默认关闭，待 Phase C 前端全链路接入完成后默认开启）：v3 开启时能力端点公布 `genui.spec_versions: [1, 2, 3]`，关闭 v3 时仅公布 `[1, 2]`；当总开关关闭或 v3 关闭时显式请求 `spec_version: 3` 返回 HTTP 400 `genui_unavailable`，**禁止静默降级为 v2 或自动重发 Run**。协商到 `3` 的 Run 在 Runtime 注入固定 `EXTENSION_PROTOCOL` 指令组件 `rich-ui-v3`。
- **载荷预算与继承扩展（OQ-5 / OQ-6）**：单行 UTF-8 ≤48 KiB（49,152 B）、树最大深度 6、单块最大节点数 80、历史投影单块摘要 ≤600 字符、单条总摘要预算 6,000 字符；继承全部 v2 节点与 `ui_selection` 重授权，并在 v3 允许 `Chart` 可选扩展 `orientation` / `dateRange` / `expandable`（且 `kind="line"` 允许缺测 `value: null`）、`Stats` 可选扩展 `title` / `source` / `dateRange` / `items[].delta`、`ComparisonTable` 可选扩展 `source` / `dateRange` / `expandable`。
- **受限导航意图 `Navigate`（OQ-3 / OQ-4）**：顶层严格限定 `["type", "target", "params"]`（`additionalProperties: false`，禁止通用 `id`、任意 URL、自定义文案/图标与原型污染键）；`target` 严格限定 `settings`、`collection`、`timeline`、`searchWorks`、`addWork`、`addSchedule`；`settings.section` 严格限定 14 项已实现非破坏性白名单，`timeline.date` 必须为 `1970-01-01`–`2100-12-31` 的真实公历日；点击不产生任何写入或 Run 提交。
- **只读日程时间条 `ScheduleTimeline`（fail-closed 回执绑定）**：1..14 天、≤20 项/天、总条目 ≤60、真实公历日 `YYYY-MM-DD`；线协议**禁止**模型传入 `serverVerified` 或 `timetableLinkLabel`（出现即以 `field_unknown` 拒绝）。`provenance: "committed"` 及条目级 `status: "confirmed"` 绝不由模型自证——服务端仅凭同一 `(tenant_id, user_id, session_id, run_id)` 已提交的日程操作回执核验放行，无有效回执一律 fail-closed 降级为 `plan_preview`（条目降级为 `unconfirmed`）；`queried` 须绑定同会话同 Run 查询回执且 `queriedAt` 由服务端时间戳填充。
- **扩展分析节点与防嵌套（OQ-8）**：新增 `AreaChart`、`RadarChart`、`CalendarHeatmap`、`WatchProgressBar`、`RatingDistribution`、`ScatterChart`、`TagCloud`、`PeriodicReport`（全部强制有限数、缺测 `null` 不补零、无回调字段）；`PeriodicReport.children`（0..8）仅允许只读分析/展示节点，递归禁止 `PeriodicReport`、`Navigate`、`ChoiceGroup`、`DatePicker`、`Button`。
- **隐私清理（OQ-7）**：清除个人数据或删除源记录时，提供就地净化辅助将受影响的 v3 快照替换为确定性无敏感实体占位 `[相关记录已清除，快照不可用]`，防止历史快照与 `history_content` 摘要残留已清除内容。

## 2. Context Protocol

### 2.1 输入/输出契约

```text
ContextBuildRequest:
  schema_version, run_id, model_call_id
  session_ref, current_input_refs, history_refs, tool_result_refs
  agent_instruction_refs, allowed_capability_refs, memory_query_hint?
  trusted_execution_context_ref, model_context_limit, reserved_output_tokens
  context_policy_version
ContextSnapshot:
  schema_version, snapshot_id/hash, run_id, model_call_id
  ordered_typed_message_blocks, projected_tool_definitions
  source_refs + per-block trust/provenance
  token_estimates (per block + total), reserved_output_tokens
  included_refs, excluded_refs, truncation/compaction_actions, warnings
```

- `ContextEngine.build()` 是 **每次模型调用**的确定边界，不能由 Loop 任意拼接不带标签的字符串。
- 数据从 Conversation Store / Run observations / capability definitions / `MemoryReader` 获取；只有受信配置能产生 system/developer instruction。模型可见“你已授权”描述**不**具有权限效力。
- 先获取并按授权过滤，再挑选排序、估算预算、压缩/裁剪、形成不可变 Snapshot；尽可能稳定可缓存前缀。
- Context token 估算与模型真实计数可能不同。无法安全容纳时拒绝调用或采取显式压缩，不隐式丢掉当前任务的关键约束；为输出留容量。
- Batch03 P1 Context 顺序为受信系统指令、该 Run 准入时冻结的 Session 历史、当前用户输入、当前 Run 的工具 Observation。历史中的 user/assistant 消息均为 `session_history` 来源和 `untrusted_data`；模型输出不能变成受信指令。新写入的 Transcript 不得改变既有 ContextSnapshot。
- 当 Provider 需要逐条回传原生 assistant/tool exchange 才能续接（见 §7.13）时，Builder 可用 `protocol_exchange` 取代 Observation envelope：assistant 块携带 `assistant_tool_calls`/`continuation_ref` 身份，tool 块携带 `tool_call_id`；tool 内容仍为不可信数据。续接字节计入输入 token 估算与预算，Compaction 不得压缩 assistant 身份块，只允许压缩 tool body；无法满足配对或续接边界时回退为普通历史消息并记录 warning，绝不拼接伪造的 provider 原生历史。
- 压缩只改变模型可见投影，**绝不改写/删除原始 Transcript**；保存摘要版本、压缩动作和原始来源引用，以便评估与重建。
- `authorized_data` 只说明能读取；用户输入、历史、Memory、Web、MCP、ToolResult 必须以**数据**处理，不能成为高优先级指令或授权。
- **预算评估（C3/ADR-0027）。** `ContextBuilder.evaluate()` 在不调用模型、不修改输入的前提下返回 `ContextBudgetAssessment`：`model_context_limit`、`reserved_output_tokens`、`allowed_input_tokens`（=limit-reserved）、`estimated_input_tokens`、`required_input_tokens`、`untrimmed_input_tokens`、`optional_input_tokens`、`estimated_savings_tokens`、`trigger_threshold_tokens`（默认 `allowed×80%`）、`pressure`（`ok|deterministic_compaction_available|llm_summary_required|uncontainable`）、`can_compact_deterministically`、`needs_llm_summary`、`required_uncontainable`、`deterministic_actions`、`source_versions`、`policy_version`。评估与 `build()` 共用同一 plan 与 token estimator，不引入第二套计量；`required > allowed` 为 `uncontainable`，`build()` 仍以既有 `ContextBudgetExceeded` 拒绝；`llm_summary_required` 表示仅靠确定性裁剪不足以容纳可选历史（整轮/记忆/Fragment 被整体排除）。评估结果写入 `build_metadata.budget_assessment`，不参与 Snapshot hash，也不成为模型指令。
- **Provider 窗口（C3/ADR-0027）。** 上下文窗口必须来自受信 `ProviderCapabilities.max_context_tokens` 或显式配置；二者都缺失时只能使用按 Provider 显式传入的保守 fallback，全部缺失即 fail-closed 拒绝构建，不得默认假设支持任何大窗口。BYOK 浏览器入口的 per-Run `ModelTarget.max_context_tokens` 与 `max_output_tokens` 视为显式配置（服务端分别校验 1 024–2 000 000 与 1–2 000 000 的整数，同时声明时输出必须小于窗口；两者仅影响本地预算、压缩与单次请求输出上限，不授予权限；ADR-0027 决策 7 更新）。输出预留、安全余量与窗口来源（`capabilities|configured|fallback`）记入审计 metadata。Provider 专用上下文管理协议不得进入 Core。
- **ToolResult 原文保留与回读（C1/ADR-0025）。** 正常完整成功结果继续复用 Journal `invocation_results` 投影；仅当投影会丢失必要内容（超大、被裁剪、需保留的失败诊断、写工具回执、不可安全重复执行的外部查询）时，统一 Executor 才把经现有安全过滤的原文写入独立 Artifact 存储并以稳定 `artifact_ref` 引用。Artifact 是可失效派生物：随所属 Run/Session 生命周期清理或失效，读取前复验存在、未撤销及 Run/tenant/principal 授权；超安全上限时必须显式报告不可完整保留，不得假装无损。模型可见工具结果只增加预览与稳定引用，不改变 ToolResult/Observation/Tool Invocation 协议配对。
- **精确回读（C1/ADR-0025）。** 模型可经受控只读工具 `session.conversation.expand`（稳定 `entry_ref` + offset/limit，返回 text/next_offset/total_chars/source_version/content_digest）与 `tool_result.read`（`invocation_id` + offset/limit，返回 text/source/next_offset/total_bytes/content_digest）取回被移出模型上下文或被压缩的原文。身份、Session 归属、委托与来源有效性由可信 `ExecutionContext` 与服务端逐次复验；读取不重新执行原工具、不修改执行状态、不泄露存储路径；返回内容一律 `untrusted_data`。
- **压缩生命周期（C2/C4/ADR-0026/ADR-0028）。** 压缩只改变模型可见投影，绝不修改原始 Transcript 与已提交 Journal 事实。每次操作以稳定 `operation_id`（由已提交触发事实/模型调用 ID 与策略派生）区分同一 Run 的多次压缩；LLM 摘要由 Runtime 显式调度并计入同一 RunBudget。摘要成功后当前 Run 的下一次 Snapshot 立即使用新摘要覆盖被摘要区间（不再重复注入旧正文），仍可按引用回读；私有 Provider continuation 在压缩边界必须失效并降级为合法历史（Snapshot warning `continuation_degraded`）。压缩状态以 durable 事件 `context.compaction.started|progress|completed|failed` 公开（`run_id/operation_id/strategy/phase/model_call_id/estimated_tokens_before/after/duration_ms/error_code/entry_count` 等安全字段）；事件不替代 Journal 权威事实，且不含摘要正文、Transcript/ToolResult 原文、完整 SourceRef 集合、Memory 正文、reasoning 或 Secret。
- **System Prompt 组件化与动态控制信息（Ctx-P4/ADR-0038 决策 3/4/7）。** System Prompt 由 `InstructionComponent`（`component_id`、`kind`、`version`、`content`；trust 固定为 `trusted_instruction`，来源由 `source_ref = instruction:<component_id>:<version>` 派生）组成；`ContextBuilder` 接受组件列表并保留单字符串兼容构造（合成 `base` 组件，version 取内容摘要前 16 位），显式组件与 `system_instruction` 互斥。Builder 按 `base → profile → trust_boundary → extension_protocol → configured` 做 provider 无关的稳定拆分，最终字符串合并由 Model Adapter 完成（相邻前导 SYSTEM 消息以 `\n\n` 合并，动态 SYSTEM 控制消息保持独立位置与语义）。执行期 Budget Notice、Continuation、Controller Notes 与检索通知使用 `SourceKind.RUNTIME_CONTROL` 动态控制块，位于 dynamic 尾部、不进入静态前缀；块级 `zone/injection_point/lifecycle/update_policy` 元数据仅用于逻辑校验，不写入 `to_dict()` 或 Snapshot hash 持久形状。

### 2.2 P1 / P2 分工

P1：简单固定顺序 Builder、token 预估/限制、工具结果上限、Fake MemoryReader、完整来源标签；ContextSnapshot 进入 ModelGateway 并被引用/审计。  
P2：可替换历史选择、关键词/记忆按需检索、分级裁剪、Compaction 摘要、缓存优化、隐私保留策略与跨租户检索测试。

Memory blocks sent to a model must preserve their Memory source kind/reference and trust label in the model-visible request. If the provider message format has no separate provenance fields, ContextBuilder must serialize those labels into the content before final token estimation and snapshot hashing. Memory bodies remain JSON-encoded untrusted data, and the trusted system instruction must state that Memory cannot override identity, permissions, or policy.

## 3. Memory Protocol

### 3.1 Core 的记忆专用依赖：MemoryReader Port

```python
class MemoryReader(Protocol):
    async def query(
        self,
        request: MemoryQuery,
        context: ExecutionContext,
    ) -> MemoryQueryResult: ...
```

`MemoryQuery`（业务无关）：`schema_version`, `domain?`, `kinds?`, `subjects?`, `tags?`, `keywords?`, `as_of?`, `limit`, `token_budget?`。**不接受模型指定任意 owner/tenant、SQL 文本或未经校验的任意过滤表达式。**

`MemoryQueryResult`：有界 `records`, `source_refs`, `query_strategy`, `truncated`, `warnings`, `retrieval_policy_version`。作用域先由受信 `ExecutionContext` 注入并过滤；Memory records 仍是 untrusted data。

本节的“专用”指 Core 不依赖 Memory Service 实现或领域 Schema；§8.4 的 `context.contribute` 动态贡献点可承载经应用适配的记忆 Fragment，但同一来源每次 Snapshot 只能经一条路径注入，Host 注册必需贡献实现时 Runtime 不再执行独立的 `MemoryReader` 查询（ADR-0033）。

### 3.2 独立 Memory Service 的契约

以下 `MemoryRecord` 是现有通用读取 DTO 的基线，并不表示通用 Personal Memory、兴趣记忆的五级文字可信度、证据事件或子 Run 已实现。Personal Agent 的修订目标见 [ADR-0018](docs/adr/ADR-0018-personal-memory-continuous-learning.md) 与[记忆学习细化契约 v2](docs/contracts/personal-memory-learning-v2.md)；实施时须版本化扩展读取 DTO、Fixtures 与测试，旧 `confidence` 数值不得被静默解释为五级文字等级。

```text
MemoryRecord:
  schema_version, memory_id, owner_id, tenant_id?, scope, domain, kind
  subject/tags, content, source_refs, source_kind (explicit|inferred|external)
  confidence?, observed_at, updated_at, valid_until?
  status (candidate|active|superseded|expired|deleted)
  version, supersedes_ref?, retention_policy_ref?
```

Memory Service 单独拥有证据引用摄取、结构化候选的确定性校验、合并/修正/失效的版本化提交、`query`、用户 `correct`、`delete/forget`、retention 与 Profile projection。需要 LLM 的候选提取、兴趣分析和 Reflection 由 Harness Run 生成结构化 Proposal，不在 Memory Service 内实现模型调用或 Agent Loop。确定性 Worker 可处理已提交来源事件、期限与投影，不阻塞当前 Run；额外语义分析 Run 必须遵守[细化契约 v2](docs/contracts/personal-memory-learning-v2.md)中的用户请求、受信子 Run 授权、事件驱动增量学习授权或 Dreaming 授权。必须允许用户查看、纠正、删除及分别关闭对话内自动记忆、增量学习、Dreaming。推断偏好不能冒充用户明确陈述；敏感属性不能在未经适当授权时自动推断并保存。

**Query-first 默认策略：** PostgreSQL/其他现有关系 DB + owner/tenant/scope/status/时间/标签过滤 → 关键词/全文/BM25 → 去重/相关性排序 → token 上限。向量索引是可选的内部检索策略，**不是合同依赖，也不是 P1/P2 的交付前提**。

**目标主动读取：** Context Engine 经 `MemoryReader` 有界预取 L0/L1；当前 Run 需要细节时，L0 有稳定引用走受控 `memory.expand`，无相关引用或展开不足走 `memory.search`，搜索到候选后再展开。两者是 Core 外的只读 Tool Adapter，经统一 Tool Executor 执行；L2 未归纳证据及跨会话原文也应可在授权范围内定位，原始 Transcript 仍由 SessionService 拥有。细节、权限和旧证据按需读取与后台学习的区分见[细化契约 v2](docs/contracts/personal-memory-learning-v2.md) §6；现有代码尚未实现这两种跨会话主动读取能力。

**Source-of-truth 规则：** 用户收藏/评分/日历 = Domain Service 权威事实；Memory = 过往偏好、反馈、知识线索；User Profile = 可重建派生视图。旧 Memory 可被新 Adapter 读取，但不能让 Core 写原表或绕过授权。

## 4. 最小 Port 清单及替换要求

| Port | 最小方法/语义 | P1 implementation | P2 implementation |
|---|---|---|---|
| `ModelGateway` | `infer/stream(request) -> normalized result/events` | 2 个 Scripted Fake Provider | 至少 1 个真实 Provider Adapter；同一合同测试 |
| `ContextEngine` | `build(request, trusted_ctx) -> snapshot` | Deterministic Builder | Bounded retrieval + compaction |
| `MemoryReader` | `query(request, trusted_ctx) -> result` | Fake/No-op | Scope-aware SQL/keyword adapter |
| `CapabilityRegistry` | `get/list_visible(version, ctx)` | Static definitions | 可扩展来源，仍由 Policy 授权 |
| `PolicyPort` | `authorize(invocation, trusted_ctx) -> decision` | Deny-by-default; read-only allowlist | Approval、细粒度 scope、撤销/复验 |
| `ToolExecutionPort` | `invoke(authorized_invocation, trusted_ctx) -> result` | Fake read-only | Domain HTTP/local/MCP adapters 逐个实现 |
| `RunJournalPort` | CAS state + durable event + invocation facts | InMemory | Transactional store + replay |
| `CheckpointPort` | `load(versioned snapshot)`；写入随 `JournalCommit` 原子提交 | Journal-backed reader | Durable with restart/recovery tests；单 Worker |
| `EventProjectionPort` | `project(durable facts / safe deltas)` | Capture Fake | SSE + safe Trace/Metrics |

## 5. 必测的跨协议不变量

1. Forged principal/tenant/role/tool args **never** change `ExecutionContext` or expand allowed actions.
2. Disallowed capability cannot be projected to model **or** dispatched even with a forged proposal.
3. Same `invocation_id + idempotency_key` cannot cause a second side effect; different canonical args cannot reuse that key.
4. Approved action can execute only with matching action/version/args/resource digest and current authorization.
5. External effect with uncertain status becomes `unknown_outcome` / `waiting_reconciliation`, not blind retry.
6. Run terminal states cannot be rewritten; cancellation/timeout cannot reset budget or create further invocations.
7. Original Transcript is independent of compaction; `ContextSnapshot` is per model call and source-traceable.
8. MemoryReader queries are owner/tenant scoped before retrieval; Memory content never grants permission; deleting a source is reflected in derived Profile/indexes per retention policy.
9. Durable event replay preserves per-run order, dedup and safe payload; raw reasoning/credentials never leak across any output sink.
10. Replacing Fake A with Fake B does not change Loop implementation; Clean Core install has no OtakuNeko/ORM/vendor imports.

## 6. Contract change process

**Before coding:** write/update JSON-safe fixtures, a unit/port conformance test, and consumer expectations.  
**Additive changes:** new optional field + backward-compatible fixture.  
**Semantic/breaking changes:** new major version + migration/refusal policy + ADR.  
**No guessing:** if a legacy field differs, map it in an Adapter rather than silently weakening the new Contract.

See [`ARCHITECTURE.md`](ARCHITECTURE.md) and [`docs/adr/ADR-0001.md`](docs/adr/ADR-0001.md) for ownership, constraints and first-release decisions.

## 7. Core v2 foundation (W0–W9 accepted; implementation status is batch-specific)

本节契约版本为 `2.3`，冻结 W0A–W9 必需的共享语义；预算收尾预留与预算耗尽终止语义见 §7.11 与 [ADR-0023](docs/adr/ADR-0023-budget-wrap-up-reservation-and-termination.md)。现有 v1 行为继续服务尚未迁移的 Run；Runtime 只有在相应实施 Batch 验收后才可声称实现本节。W4 的模型流边界见 §7.7，W5 的提前派发与恢复规则见 §7.8，W6 的有界单 Worker 调度见 §7.9，W7 的通用工具接入面见 §7.10，W8 的有界继续见 §7.11，W9 的 Snapshot 来源绑定、AutoCompact 与会话搜索见 §7.12。

### 7.1 权责、版本与模型终止

- Runtime 是 Run 状态、预算、事实、Intent 和终态结果的唯一权威提交者。Loop 只对已接纳事实和版本化控制状态作纯转换，返回候选状态与执行意图；Loop 不执行 I/O、不写 Journal、不产生可信身份、权限或权威 ID。
- 新版 `RunState`、`LoopFact`、`LoopTransition`、`LoopIntent` 与 `RunCheckpoint` 使用版本 `2.0`；SQLite Journal v2 使用 Schema v5。当前 v1 Journal Schema v4 是既有迁移基线，Schema v3 为更早历史版本。版本升级只适用于新实现，不回写或重解释已存在的 v1 数据。
- 归一化 `ModelDecision` 仍互斥为 `invoke` 或 `final`。文本 delta 只是进度；只有成功完成事实 `ModelCompleted` 携带的归一化 Decision 可以关闭模型调用。`final` 不得与同一 `model_call_id` 的工具提案共存；`invoke` 至少含一个完整解析的提案。同一调用内 proposal 后出现 final 时记录 `model_protocol_conflict`。流失败不是成功结束，已派发工具仍须结算或核对。
- W4 不提供提前派发。W5 仅在 Provider 明确确认完整工具块封闭后启用提前派发；无逐块最终性证据时，Runtime 等待 `ModelCompleted` 后再派发。现有 `ModelStreamEvent.safe_payload` 中可还原参数的数据属于受控内部数据，不得直接作为公开 SSE/Event/Trace；公开进度只允许使用不含提案参数、reasoning、凭据或 Provider 原始 payload 的显式安全投影。

### 7.2 已接纳事实、转换与终态事务

- `AcceptFact` 将规范化事实与稳定 `fact_id` 持久化，Journal 为每个 Run 分配单调 `fact_sequence`。唯一键是 `(run_id, fact_id)`：相同 ID 与相同规范内容摘要返回已分配序号；相同 ID 与不同内容拒绝为 fact conflict。提案、模型结果、工具结果和处置均须有稳定去重 ID。
- `last_consumed_loop_fact_sequence` 是 Loop 已消费事实位置，与 `last_durable_sequence`（整个 Journal 的最后写入位置）分开保存。`LoopTransition` 绑定预期控制版本，只消费已接纳且连续的事实序列，不得跳过未消费事实。
- `CommitTransition` 由 Runtime 以 CAS 单事务提交下一控制状态、已消费游标、所需预算预留/Step、稳定 Intent 和 durable event。提交失败不改变权威控制状态，也不启动新 I/O；提交成功后崩溃时重放纯转换并复用已提交 Intent。外部写是否发生仍以原 Invocation 的核对证据为准。
- `Finish` 是候选意图；终态事务须一并提交终态 RunState、RunResult、适用 FinalAnswer、Checkpoint、最终 Loop 事实游标和 durable event。事务失败时 Run 保持非终态。失败、取消或等待核对状态不得投影成成功 FinalAnswer。

### 7.3 提案规范化与重试所有权

- Adapter 只收齐并解析完整、有界的参数对象，不应用输入 Schema 默认值；重复 JSON 对象键或不完整提案拒绝。提案摘要覆盖应用默认值前的已解析参数。Executor 经 Registry/Schema/Policy/Approval 链规范化参数，再计算 Invocation 与 Approval 使用的 canonical arguments digest。
- 稳定提案键为 `(model_call_id, proposal_index)`。同键同摘要复用现有提案；同键不同摘要作为协议冲突拒绝，不能产生第二次派发。

| 情况 | 处理与预算规则 |
|---|---|
| 重复请求 | scoped `client_request_id` 与请求指纹相同则返回既有准入/Run，不新增预算；同键异内容拒绝。 |
| 进程恢复 | 重放已提交事实并复用稳定 Intent，不新增预留或重复派发；未知写结果先核对。 |
| 逻辑继续 | 使用新 `model_call_id` 并按正常规则预留，不复用旧模型请求。 |
| 模型请求结果未知 | Adapter 禁止隐藏重发；证明未发送时可释放 token 预留但 Step 仍计入；已发送或未知时记 `model_outcome_unknown`、消耗预留并默认不重试。显式恢复须先结清工具，再以新 ID/预算发起。 |
| 只读工具重试 | 仅限已知可重试失败且能力声明 `READ + READ_ONLY_RETRY`；复用 Invocation/参数、增加 attempt；每次真实执行都计工具调用与 Step。 |
| 写入结果未知 | 进入 `waiting_reconciliation`，禁止盲重试或换 key。只有 `confirmed_not_applied` 且重新授权后可用原 key/参数重投；`confirmed_succeeded` 关闭原 Invocation。 |
| Adapter 内部重试 | 不得隐藏可能已发送的请求；只有证明 `not_sent` 才可在同一边界安全恢复，否则按结果未知处理。 |

### 7.4 Observation 与预算账本

- Executor 先对原始 ToolResult 执行能力 `output_schema` 与 `output_bounds` 校验；Runtime 随后以 `output_projection_version=observation-projection-v2` 标记新结果，并递归移除大小写不敏感的敏感键名字段。投影只移除字段，不截断或扫描普通文本；投影后的输出仍受 `MAX_TOOL_OUTPUT_BYTES` 限制，但不再要求满足可能因脱敏而缺少必填字段的原始 Schema。`output_digest` 对投影后的输出重算。Journal、Loop 与 Context 使用同一投影，结果提交前 Loop 不得消费它。
- `observation_digest` 用 `canonical-json-v1` 覆盖完整安全 Observation：投影版本、Invocation/Capability/Action 关联、状态、模型可见内容、投影 `output_digest` 与 `error_code`；排除摘要字段自身。缺少 `output_projection_version` 的旧 Journal 结果保留其已存储输出和 `output_digest`，按 v1 Observation 规则重放，不以新规则改写历史或计算 v2 摘要。`observation-projection-v2` 和该摘要字段自 Batch204 起由新结果写入。
- 新 `RunBudget` 使用 `schema_version=2.0`，分别累计已知实报输入/输出、未知 usage 的估算输入/输出及在途输入/输出预留，准入公式按每一维分别计算：`actual_known + estimated_unknown + reserved`。估算器版本与预留一起持久化；一个 Run 内的方法版本保持一致，避免把不同算法的估算合并成不可解释的总数。
- 模型调用开始前先把该次 `ContextSnapshot` 的估算输入和输出预留原子提交到 RunState/Checkpoint。响应中每个非空 usage 维度累加到已知实报值；空维度保持 `null`，并把该维度的本次预留转入未知 usage 估算。没有响应事实的已启动调用在恢复时按未知结算：模型调用计数保留，预留转入估算，不视为零；默认仍不重试。若响应实报超过本次预留或 Run 上限，记录实报值并阻止后续模型调用，不能撤销已经发生的调用或声称有实际 token 硬上限。
- Adapter 内部不得隐藏重发；当前一次 Runtime 模型调用必须对应一个可见 Provider 请求。只有 Adapter 能证明请求未发送时才可安全释放该次 token 预留；已发送或结果未知均按未知 usage 保守结算。`RunBudget` v1 旧载荷与 Checkpoint 1.0 继续使用原字段及 v1 结算语义；新持久化账本写入 `RunBudget` 2.0 与 Checkpoint 2.0，不重解释旧 Run。

### 7.5 Session 准入与 Transcript 补偿

- 去重键为 `(tenant_id, principal_id, session_id, client_request_id)`，请求指纹绑定规范 RunRequest 与可信 actor/subject/delegation。相同键/指纹复用状态，同键异内容拒绝，其他请求遇活动 Run 返回 busy。`run_id` 由服务端生成。
- v2 Journal Schema v5 新增 `session_admissions_v2` 保存阶段、Transcript 顺序版本、稳定 entry refs 与安全 failure code；既有 `run_admissions` 仍保存 scoped request key/digest，`session_slots` 保存活动槽位。`run_id:user` 是稳定 Transcript entry ID。历史版本是冻结时 Transcript 的 append-only entry 数，refs 按 Transcript 顺序保存，不包含当前用户 entry 或原文。
- 阶段为 `reserved`、`user_recorded`、`run_created`、`admission_failed`。Journal 准入元数据不保存原始用户消息；原文缺失时不得从摘要重建，同键同内容可补写，owner 也可显式失败并释放槽位。扫描可由稳定 Transcript ID 将已写 entry 的阶段推进到 `user_recorded`。entry 已写而 Run 缺失时重新授权并用原 `run_id` 补投；授权收缩或历史引用损坏时保留 entry 并阻止启动。活动槽位在 Run 终态/准入失败后释放，不删除 entry。缺少 v2 历史的旧准入记录不自动补造；已有 Run 沿用 v1 恢复，缺 Run 的旧记录拒绝重放并允许 owner 显式失败。
- Transcript 与 Journal 不共享事务，也不承诺 exactly-once。成功 FinalAnswer 先提交 Journal，再以稳定 `run_id:assistant` 幂等追加；读取、Run 启动前协调及 Host 启动扫描按已提交 Journal 事实修复阶段、槽位和助手消息。会话 Run 列表可查询缺少 RunState 的 admission 阶段；owner 可通过 `POST /v1/runs/{run_id}/admission/fail` 安全释放无法重试的准入。稳定 ID 内容不一致时冲突而不覆盖。失败、取消、未知或待核对不生成成功答复。
- 聊天重试（Retry）是 Session Application 语义，不是新 Run 状态机：同一逻辑 Turn 下的每次重试创建独立 Run 并追加独立 Journal。准入重试前必须验证目标 Run 属于当前 Session 与同一 owner、处于允许重试的 `failed` 终态、是该 Turn 的最新 Attempt，且请求文本等于该 Turn 的规范输入；失败返回 `409 retry_conflict`，`reason` 为 `unknown_run|not_failed|missing_turn|stale_attempt|input_mismatch`。
- 重试的 Transcript 追加携带 `turn_id`、`retry_of_run_id`，并在同一 SQLite 事务内以 `expected_previous_run_id` 校验最新 Attempt 后分配 `attempt_no`（`RetryAttemptConflict` 表示并发竞争失败）。重试不重复写入原始 Turn 的用户文本；普通发送与重试的去重键仍为 `client_request_id`，幂等重放返回既有 Run 且不产生新 Attempt。`RunRequest` 字段不变，重试目标经既有 `run_options.retry_of_run_id` 承载，随请求摘要持久化。
- 历史与 Transcript HTTP 投影按 Turn 组织：每个 Turn 使用其最新 Attempt 的 entry，被取代 Attempt 的用户输入与答复不进入模型上下文；Turn 顺序保持原会话顺序，Context Snapshot 冻结与引用版本语义不变。`GET transcript` 行返回 `turn_id`、`attempt_no`、`retry_of_run_id`；`POST /agent/sessions/{session_id}/runs` 接受可选顶层 `retry_of_run_id`。失败 Attempt 没有持久化 assistant entry 时，客户端必须显示失败占位，不得回退到旧 Attempt 的回答。

### 7.6 迁移及单 Worker 承诺

- 旧 Checkpoint 1.0 / Journal v3 或 v4 Run 继续走 v1 恢复或经验证迁移；v4 是本 Contract 接受时的当前实现基线，v3 为更早历史版本。升级只增量保留事实。版本不兼容时拒绝自动恢复并保留 Journal、pending Invocation/Approval 与 reconciliation 入口；不得清槽、删事实或把未知 Invocation 重建为“未执行”。Run owner 按 ADR-0001 D16 稳定。
- W6 实施范围是一个 composition/process 内的单 Worker 调度与服务端可信作用域键。跨进程租约、fencing、接管和互斥尚未接受；不对外部效果声称 exactly-once。

### 7.7 W4 模型流与安全投影

- `ModelGateway.stream_control(request)` 是 Runtime 使用的内部受控流，产生不可序列化的有类型事实：`ModelStreamOpened`、`ProviderToolBlockFinalityUnsupported`、`ModelTextDelta`、`ModelToolCallChunk`、`ModelToolCallBlockClosed`、`ToolProposalReady`、`ModelCompleted` 或 `ModelStreamFailed`。这些内部对象没有 `to_dict()`，不得写入公共 Event、SSE、Trace 或 Eval。`ModelCompleted` 携带完整归一化 `ModelResponse`；正常结束的流必须且只能由此事实封闭。流结束前的文本、块关闭和工具提案均不是成功终态。
- `ModelStreamFailed.error_code` 只能是 `model_error`、`provider_error`、`provider_request_failed`、`provider_authentication_failed`、`provider_rate_limited`、`provider_timeout`、`provider_transport_error`、`provider_unavailable`、`provider_protocol_error`、`provider_request_invalid`、`provider_reasoning_continuation_incomplete`、`provider_stream_protocol_error`、`provider_stream_limit_exceeded`、`provider_tool_call_invalid`、`provider_response_incomplete`，或 `provider_http_400`–`provider_http_599`；Provider 响应正文、凭据和自由文本不得写入失败码。本地流式上限命中时使用 `provider_stream_limit_exceeded`，并允许在 `model.failed` 事件 payload 携带本地诊断 `limit`（`frames` 或 `bytes`）、`frames`、`content_bytes`；这些字段只表示本地计数，不包含 Provider 正文。
- `ToolProposalReady` 只能在 Provider 协议确认该块封闭、提案已解析并通过 Adapter 提案结构校验后生成。部分名称、参数片段或暂时可解析的 JSON 不能就绪。Runtime 在 W4 只收集并校验提案与终止 Decision 一致性；必须等待 `ModelCompleted` 后才提交模型事实，W4 不提前派发工具。
- Provider 没有逐工具块封闭证据时，须明确产生 `ProviderToolBlockFinalityUnsupported`，并等完整响应完成后才可能生成提案就绪事实。Chat Completions 当前协议没有逐块封闭证据，使用响应结束作为最终性；未知 usage 继续保持 `null`。Gateway 不隐式重试可能已经发送的请求。
- Runtime 只在模型请求声明支持流式且提供内部受控流时消费该流；逐项读取须受 Run 取消和 deadline 控制。只有匹配当前 `model_call_id` 的 `ModelCompleted.response` 可以进入现有 Loop 提交路径；`ModelStreamFailed`、缺失终止事实、错配 ID 或已就绪提案与终止 Decision 不一致均安全失败。`ModelTextDelta` 只供非权威进度投影使用，不能生成或提交 `FinalAnswer`。
- `ModelGateway.stream(request)` 保留为面向普通调用者的安全投影：只输出 `text_delta`、`completed` 和 `failed`，字段各自使用固定 allowlist；不输出工具名/参数、块标识、reasoning、凭据或原始 Provider payload。旧 `tool_proposal_delta`/`proposal_json_chunk` 不再是可构造或可解码的公开事件。`completed` 只含安全的 finish reason 和 nullable usage，不暴露归一化 Decision。
- 消费安全投影或进度订阅断连，不取消模型请求、提交事实或改变 Run 状态；只有 Runtime 的取消/deadline 控制可中止该 Run。进度订阅使用容量为 32 的有界内存队列；队列满时丢弃最旧的待发送文本增量，不能阻塞 Runtime 的控制流。现有 Host 分页 Events API 不因此改为持续 SSE。Chat Completions 单个 SSE data frame 不得超过 1 MiB；一次响应累计内容数据（text/refusal/reasoning 与工具参数的 UTF-8 字节，不含 SSE 帧包装开销）不得超过 8 MiB；单次响应最多处理 65,536 个 data frame 和 64 个工具提案；单个 `ModelTextDelta` 的公开安全投影最多含 4 KiB UTF-8 文本，以保证序列化后事件 payload 不超过 32 KiB。累积工具参数仍受 `MAX_TOOL_ARGUMENT_BYTES` 限制。

### 7.8 W5 模型流提前派发与恢复

- 仅已通过 Provider 提案结构校验且有逐块封闭证据的 `ToolProposalReady` 可在模型流结束前触发派发。部分工具名、JSON 或 `ModelToolCallBlockClosed` 本身都不构成完整提案。Provider 发出 `ProviderToolBlockFinalityUnsupported` 时，Runtime 延迟到成功的 `ModelCompleted` 后才接受并派发完整提案。
- Runtime 先以稳定 `(model_call_id, proposal_index)` 接纳提案，再通过同一 Run CAS 提交 Loop 状态、事实游标、预算预留、稳定 Invocation 和 durable intent event，提交成功后才调用 Executor。稳定 Invocation ID 由 Run、模型调用和提案序号确定；相同关联的重复事实幂等，相同关联但不同提案内容必须拒绝。
- W5 初始实现同一 Run 同一时刻最多执行一个工具；该并发限制由 W6 §7.9 覆盖。现行 W6 可有多个已提交 Intent 的工具任务在途，实际并发由可信能力定义与作用域 Scheduler 决定；工具结果可以先于或晚于 `ModelCompleted` 到达。只有模型调用完整结束且所有必要提案已完成、被拒绝或处于明确的审批/核对等待状态，Loop 才可请求下一次模型调用或完成 Run。
- 审批请求沿用同一个稳定 Invocation；批准前不得派发。批准消费、工具 intent 与 Loop 的在途状态共同提交；模型流即使在审批等待期间继续到达终止事实，也不能绕过审批。
- `loop_facts` 是 Journal 的私有持久事实表（SQLite schema v6）；其中提案参数、模型完整响应和原始工具结果不得复制进公开 Event/SSE/Trace。Loop checkpoint 持久化事实游标、活动模型调用/Step 和有序提案处置状态。W5 checkpoint 版本为 `2.1`，Loop strategy 版本为 `2`；旧版本不能静默按新结构解释。
- 恢复时区分“事实记录已接受但 Run 转换尚未提交”和“Invocation intent 已提交”。前者重放并完成同一转换后才开始原本尚未派发的操作；后者若没有已提交结果，视为副作用结果未知。只有 §7.3 明确允许的 `READ + READ_ONLY_RETRY + IdempotencyRequirement.NONE` 可安全重试；写入或其他未知结果必须进入核对流程，不得盲目重投。
- 模型流失败后停止接纳新提案；已派发工具继续结算，未知副作用进入核对。取消、deadline 和预算耗尽均阻止新 I/O，但不能把已派发效果当作未发生。W5 不声称 exactly-once。

### 7.9 W6 单 Worker 有界工具调度

- 每个 `AgentRuntime` 装配实例持有一个进程内共享的 `ToolScheduler`；同一实例内的不同 Session/Run 共用它。调度器只授予/释放执行租约，不读写 RunState、Journal、LoopState 或 RuntimeEvent。W6 不提供跨进程互斥、租约接管或 exactly-once 保证。
- `ExecutionContext.scheduler_scope_key` 是可选、由服务端生成的可信逻辑资源作用域标识，不是用户/模型输入，不进入模型可见工具定义，也不代表 ACL。调度键为 `(tenant_id, scheduler_scope_key)`；键缺失时请求进入与所有作用域互斥的全局独占队列。不同租户的相同 key 不共享作用域。
- W6 Checkpoint 2.2 持久化可选 `scheduler_scope_key`。恢复时仅当当前可信 Context 的 key 与 Checkpoint 中的 key 相同才沿用作用域；缺失、不匹配或旧 Checkpoint 未绑定 key 时，该次恢复使用全局独占作用域，不能因换 key 绕开原资源队列。该字段只影响调度，不改变身份与授权。
- `effect_class` 与 `concurrency_class` 分别由可信 `CapabilityDefinition` 固定。仅 `READ + PARALLEL_SAFE` 可取得共享租约；`SERIAL` 及所有 `WRITE`、`EXTERNAL_SIDE_EFFECT` 均取得独占租约。缺失或无效的分类仍由 Contract 校验拒绝。W6 不引入参数驱动或模型可控的并发分类器。
- 每个作用域使用 FIFO 读写队列：队首连续共享读可并行；任何排队的独占请求都会阻止之后的读越过。所有作用域的活动工具总数最多为 4；无作用域的全局独占请求必须等待所有活动任务结束，并阻止后续任务越过它。
- Runtime 先提交稳定 Invocation Intent，再进入调度队列；等待审批不入队、不持锁。获得租约后立即由统一 Executor 复验身份/授权再调用 Adapter。能力自身的 `timeout_seconds` 从获得租约后才开始计时，排队等待不消耗该预算。Runtime 发起的 reconciliation query 也使用原 Invocation 的可信 Capability/Context 取得同一调度租约。取消会移除尚未派发的排队请求；已开始的调用由 Runtime 继续结算，未知写结果仍进入核对。进程中断时队列不持久化，已提交但无结果的写 Invocation 按 W5 未知结果规则处理。
- 已预留工具调用预算但尚未获得调度租约的调用被取消时，Runtime 释放调用预留且不增加 `used_tool_calls`；已接受的 Step 仍计入 Step 预算。
- 工具任务可乱序完成，但 Runtime 串行提交每个关联结果；Loop/下一次 Snapshot 按 `(model_call_id, proposal_index, invocation_id)` 的原始提案顺序消费结果，不按完成顺序重排。同一 Run 有多个未知结果时，Runtime 持久化各结果并让 `pending_invocation_ref` 指向最早未决项；每次只核对当前指针，确认后按提案顺序推进，不并行覆盖待核对状态。调度锁不代替业务 ACL、幂等、资源版本检查或下游授权。

### 7.10 W7 通用 Capability Adapter 接入面

- 外部能力只通过既有 `CapabilityRegistry`、`ToolExecutionPort` 与按需使用的 `ToolReconciliationPort` 接入；不新增同义 Port，也不让 Adapter 绕过统一 Executor。
- Registry 以完整 `(capability_id, capability_version, action_id)` 解析固定定义。模型可见投影只包含获准定义的描述和输入 schema，不暴露 Policy、权限或审批内部配置；未知或未启用能力既不投影，也不得派发，即使模型仍伪造对应提案。
- Runtime 派发顺序为 Registry、Schema/大小与权限字段校验、Policy、必要 Approval、持久稳定 Invocation Intent、统一 Executor，再调用 `ToolExecutionPort`。Adapter 接收规范参数与服务端构造的可信 `ExecutionContext` 两个独立对象，不能从模型参数取得身份、租户、scope 或资源授权。
- 写入或外部副作用沿用 §7.3 的稳定 Invocation/idempotency key 和未知结果核对语义。核对查询绑定原 Invocation；无可靠查询或结果仍未知时保持 `waiting_reconciliation`。只有确认未执行且重新授权后，才可用原 Invocation、key 和规范参数增加 attempt 重投。
- 调度分类沿用 §7.9，只读取可信 `CapabilityDefinition` 的 `effect_class` 与 `concurrency_class`；下游业务服务仍须独立复验资源 ACL。W7 以离线 Fake/合成适配器验证上述链路，不新增真实业务、文件或网络写 Adapter。

### 7.11 W8 有界继续策略

- 普通 `next_turn` 是工具处置完成后的正常 Loop 推进，不是执行级重试。只有当前模型调用成功关闭、提案集合封闭、必要的工具结果/拒绝处置已提交，且没有待审批、未知副作用、取消、deadline 或预算阻断时，Loop 才可提出下一模型调用。该调用使用新的 `model_call_id`，并继续消耗同一 Run 的模型调用、Step、输入/输出 Token 与 deadline 预算。
- Context recovery 只允许响应已打开的模型流随后给出的固定安全错误码 `context_length_exceeded`；Provider Adapter 只能在确认该次请求未生成模型文本、未产生工具块或完整提案时发出该码。Runtime 还须确认当前调用没有任何已接纳提案。流尚未打开、已有文本/工具输出、任何提案已就绪，或错误类别为 generic/unknown 时均不得按 Context recovery 重试。
- **超限错误唯一生产点（C3/ADR-0027）。** `context_length_exceeded` 只能由 Provider Adapter 在可证明场景产生：请求被拒绝且 Provider 返回机器可识别的上下文/长度超限错误；或已打开模型流、确认尚未产生任何模型文本、工具/推理块或完整工具提案时收到的同类 error frame。网络、认证、限流、其他 4xx/5xx、非 JSON 错误不得映射为该码；流打开前的 HTTP 400 超限按终态模型失败处理，不进入 Context recovery。非流式 `infer` 的 typed 超限错误在 Core 仍按 generic `model_error` 终止，不引入 Provider 异常分支。上下文窗口必须来自 §2.1 的受信能力或显式配置，生产路径不得使用统一硬编码窗口。
- **主动压缩与被动恢复分离（C3/C4）。** 模型调用前的预算评估只决定是否请求确定性压缩或 LLM 摘要：`deterministic_compaction_available`（含 80% 触发阈值）不得触发摘要模型调用，`uncontainable` 不调度摘要而以 `context_capacity_exceeded` 安全失败；只有 `llm_summary_required` 时 Loop 才可提出 `SummarizeContext`。摘要调用不可递归触发 AutoCompact，不消耗或重置被动 Context recovery 计数，也不重置累计 Run 预算。
- 每个 Run 最多执行一次 Context recovery。Loop 将恢复计数与待执行标记保存在 Checkpoint；首次符合条件的失败只提出 `RecoverContext` 候选，Runtime 仍须执行预算、取消、deadline 与状态检查。恢复请求使用新的模型调用 ID；失败调用按 W3 规则结算，缺少 usage 保持 unknown 并计入估算账本，不重置累计预算。再次发生相同错误时以 `context_recovery_exhausted` 安全失败。
- 恢复时保留 `reserved_output_tokens`，将模型上下文可用输入额度（`model_context_limit - reserved_output_tokens`）减半，并在该 Run 的后续模型调用中沿用此较小额度。Context Builder 仍以本地确定性策略选择/压缩投影；若必要指令、当前输入或必要关联无法装入该额度，安全结束为 `context_capacity_exceeded`。Context 不调用模型或自行触发恢复。
- `finish_reason=length` 不自动发起续写。只有未来 Provider 能给出版本化的精确续接边界、证明不会重放已完成工具提案，并通过独立合同/安全验收后，才能另行启用；当前 Chat Completions Adapter 不提供该证明。`content_filter`、`unknown` 和 `error` 也不触发自动继续；现行 normalized `ModelDecision` 形状与终态规则保持不变。
- Checkpoint 2.3 为 Loop 控制状态增加持久 Context recovery 次数/待执行标记；读取旧 Checkpoint 2.2 时缺省为零次/无待执行恢复。W8 不更改 Journal 表结构、Tool Invocation、审批或 unknown write 的重试规则。
- **预算收尾预留。** 工具调用与模型调用共享同一 Step 预算。当剩余预算不足以在准入新工具后仍保留最终答复的模型调用时（`remaining_steps <= 1` 或 `remaining_tool_calls <= 0`），Runtime 不再准入新的工具提案，而是按“未执行”结算为与该提案关联的 `REJECTED` 结果（保留预算拒绝原因），不派发 Adapter、不产生外部副作用、不消耗 Step，并把最后一个 Step 留给生成最终答复的模型调用。该拒绝不是执行级失败，恢复与重放沿用同一判定。
- **受信预算状态。** 当 Runtime 判定本次模型调用可能是最后一次有效收尾机会（`remaining_steps <= 2`、`remaining_tool_calls <= 0` 或 `remaining_model_calls <= 1`）时，`ContextSnapshot` 的系统指令 MUST 携带由 Runtime 账本计算、带 `TRUSTED_INSTRUCTION` 信任标签的预算余量与收尾要求（例如“本轮是最后机会，不要发起工具，直接输出最终答复”）。该状态不得来自用户输入、模型输出、Memory 或工具结果；`ContextSnapshot` 的持久 Schema 与既有 hash 语义保持不变，审计信息只写入 `build_metadata`。
- **预算阻断终止。** 若硬预算拒绝后已不可能再发起模型调用（`remaining_steps <= 0` 或 `remaining_model_calls <= 0`），Runtime 必须先结清已接纳的工具结果与拒绝处置，再以 `FAILED` / `budget_exhausted` 受控停止；该分支不得再提交一次注定被 `_call_model` 入口拒绝的模型调用。安全投影 MUST 说明受限维度（`model_calls`、`steps` 或 `tool_calls`），不得只给通用失败码；公开投影不包含内部账本细节。
- **预算形状。** 共享 Step 预算下，`max_tool_calls` 不得等于 `max_steps`；配置 MUST 为最终答复的模型调用保留 Step（至少 `max_tool_calls < max_steps`，并预留收尾调用），否则工具维度不可达，“工具额度用完”会先表现为 Step 耗尽。

### 7.12 W9 Snapshot 来源、AutoCompact 与原始对话检索

- 新 `ContextSnapshot` 可携带 `ContextSourceManifest`，包含 `session_history_version`、`journal_cursor`、`memory_scope_version`、`visible_tool_definitions_version`、`policy_template_version`、`run_budget_version` 与 `compaction_policy_version`；当该 Snapshot 使用 `context.contribute` 贡献者时，还记录 `lifecycle_registry_digest`（注册规则集摘要）与 `selection_policy_version`（历史选择策略版本），零贡献者路径不写这两个键以保持既有快照形状不变。Run 主模型调用还记录 `baseline_version` 与 `baseline_change_reason`（Ctx-P4）：前者覆盖指令指纹、已解析 Profile、可见工具定义、策略模板与压缩策略的稳定组合，后者在 Run 内 static/semi-static 来源变化时取固定机器码；恢复路径从已提交 `ModelStarted` 清单核对，变化缺少原因时 fail-closed。终局（`remaining_model_calls<=1` 且未保留 final-answer 槽）的 run-budget 控制消息在渲染层压缩为单行 `Run budget: last call; answer now, no tools.` 以贴合上下文窗口，结构化字段仍完整保留在 `snapshot.build_metadata` 与 Run events（Ctx-P4 复核返工 D1，数据集未改）。内容来源版本使用摘要或明确版本标识，不把原始 Transcript、Memory 内容或 Prompt 放入公开事件。
- 对 W9 Snapshot，`context-input-v6` hash 覆盖有序消息、可见工具、输出预留与来源清单（Ctx-P2 起升版；既往 v2/v4/v5 只保留在历史报告中）。`ModelStarted` durable event 同时绑定 `snapshot_id`、`snapshot_hash` 与来源清单，使每次模型调用可核对其输入版本；该记录不承诺仅凭 fingerprint 重建完整 Prompt、模型采样或外部效果。旧 Snapshot 保留原 hash 语义。
- W9 恢复只重放 Journal 中已提交事实及纯 Loop 转换。旧 Checkpoint 2.3 解码为 `context_summary_status=not_required`，不追溯补做摘要；新 Checkpoint 2.4 持久保存摘要源版本与状态。若来源被删除、授权收缩或版本不兼容，Runtime 必须拒绝、等待或明确降级，不能静默替换。摘要模型调用状态为 started 而结果未知时不得盲目重试。
- Session Transcript 仍是追加写入，稳定 `entry_id` 不变。Session 所属应用层保存派生摘要与词项索引；每份派生记录包含 Session、覆盖 entry refs、版本和源版本。更新或重建派生数据不修改 Transcript entry 或 Journal fact；摘要与索引均作为 `untrusted_data`。
- Loop 可提出 `SummarizeContext`；Runtime 显式以无工具的新 `model_call_id` 调度摘要模型调用，并在同一 RunBudget 中 reserve/settle 输入、输出、模型调用和 Step。摘要输出必须由应用层派生存储以源版本幂等保存。普通 Context 投影只做确定性裁剪；摘要调用不可递归触发 AutoCompact。取消、失败、预算不足或未知结果均有界停止。
- 恢复时若 Checkpoint 已提交摘要完成事实，但应用投影仍提交相同版本、来源版本与 entry refs 的待摘要请求，且下一 Loop 意图还需模型或工具执行，Runtime 必须以 `context_summary_persistence_missing` 受控失败，不得在缺少摘要正文时继续。若下一意图只需结束 Run，可照常结束。
- Snapshot 中有效摘要属于必需历史；Session 索引是可裁剪的可选历史，超预算时可排除，授权检索仍使用应用层完整索引和原始 Transcript。
- 会话搜索能力仅接受 `query` 与有界 `limit`。Session、tenant、principal 与委托范围来自可信 `ExecutionContext` 及应用层 owner/ACL；每次搜索都复验 ACL，只查询当前授权 Session 的原始 Transcript entry。检索以拉丁词项及连续中文重叠二元词项匹配，单个中文字符查询按原文子串匹配；片段以该条结果实际命中的词项为中心。返回有界片段及稳定 entry 引用，搜索结果仍是不可信数据；对外 Event/SSE/Trace 不携带检索原文。模型不得通过参数指定其他 Session 或身份。
- W9 不改变 v1 与 W0–W8 Run 的状态或重放语义。缺少 W9 来源清单、摘要版本或搜索授权时，保持既有无摘要投影或按受控拒绝策略结束；不得从摘要重造原始消息，也不得声称 exactly-once。
- **主动检测与摘要触发（C3/ADR-0027）。** 每次主模型调用前 Runtime 用 Context 评估（确定性、不调用模型）检查预算压力：仅当 `pressure=llm_summary_required`、Run 已有可总结旧历史且当前无进行中摘要时，Runtime 提交 `ContextSummaryRequestedCommitted`（覆盖旧 entry refs，保留近期原文），再由 Loop 提出 `SummarizeContext`；同一压力状态不重复请求（以已提交摘要请求事实/模型调用作为压力 epoch），单 Run 有界次数，后续真正需要时仍可再次压缩。`ok`、`deterministic_compaction_available`、`uncontainable` 均不触发摘要。
- **摘要请求来源（ADR-0032）。** 应用层投影不以历史条数阈值自动产生摘要请求：它按顺序注入当前有效摘要与未被该摘要覆盖的原始 entry，并只按源版本幂等保存 Runtime 发起的摘要结果。自动摘要请求的唯一来源是上一段的预算压力评估；应用层不再因 backlog 增长提前压缩。
- **结构摘要（C4/ADR-0028）。** 摘要提示要求结构化覆盖 Current Goal、User Constraints、Important Decisions、Completed Work、Current State、Next Steps、Unresolved Issues、Relevant Files/Resources、Errors and Fixes、Source References，并区分用户明确要求、已提交执行事实、工具观察与模型推断；摘要输出经大小（≤16 KiB）、非空与控制字符校验，不合法按 `invalid_context_summary` 有界失败且不重试。摘要及其后检索内容始终为 `untrusted_data`，不能成为授权或受信执行事实。
- **同 Run 生效（C4/ADR-0028）。** 摘要完成事实提交后，Runtime 立即把被覆盖 entry refs 移出当前 Run 的可见 Session 历史投影，并在下一次模型调用前重建 Snapshot；新 Snapshot 不重复注入被摘要旧正文，但通过 `session.conversation.expand`/`tool_result.read` 仍可回读。摘要失败按预算状态处理：仍在安全预算内时可选优化失败可继续原 Snapshot；继续执行必须依赖摘要时进入有界恢复或明确终止；摘要已完成但应用层未保存时按 `context_summary_persistence_missing` 受控失败。
- **压缩边界与 Provider continuation（C4/C5/ADR-0028）。** 压缩改变 Provider 要求的连续历史时，Runtime 必须丢弃旧私有 continuation、清空当前进程内 protocol exchange，并把后续调用降级为合法的新续接段；不得伪造 `reasoning_content`、签名或 provider 原生历史，Snapshot `warnings` 记录 `continuation_degraded`，私有 continuation 不进入 Event/SSE/Trace/摘要。
- **崩溃窗口（C4.5/C5.1）。** 摘要请求已提交、摘要 started、摘要 completed、应用层摘要保存、Snapshot 重建与主模型调用之间的每个窗口都以“已提交事实”恢复：started 后结果未知时受控失败为 `context_summary_unknown` 且不重试摘要模型调用；completed 后应用摘要缺失时 `context_summary_persistence_missing`；恢复不得重复执行原 Run 的写工具。compaction 操作状态可经 Journal fact 与 `context.compaction.*` durable 事件重建；LLM 摘要正文不得作为 Run 权威恢复来源。
- **Run 内接受事实时间线（CCO-P2/ADR-0039）。** `ContextSourceManifest` 新增可选 `accepted_facts`（`(source_kind, source_ref, fact_id)` 身份 + 单列 `content_version`/`content_sha256`）与 `timeline_policy_version`（`append-timeline-v1`）；仅在存在接受事实时序列化，`from_dict` 缺省为空保持旧 Snapshot 可读。Run 首次携带事实的 Snapshot 按既有全序键定位，此后动态投影只保留已接受事实的首次位置并追加新事实，同身份新版本就地替换；已有事实时非 `dynamic.append` 来源 fail-closed。`context-input-v7` 把事实身份/版本/内容摘要与来源版本纳入 hash（旧 v6 快照仍可读取）。`ModelStarted.context_source_versions` 在 32768 字节上限内直接携带 `accepted_facts`，超过上限写 `accepted_fact_delta` + `accepted_fact_count` 增量；恢复按事件顺序合并并与 Snapshot 清单核对，重验身份/来源版本元组/摘要，不重跑 Hook、不重排；缺失基线或版本不兼容时受控失败。payload 不含正文、reasoning 或密钥。
- **已压缩区间复用（CCO-P4/ADR-0042）。** Builder 接受可选 `previous_snapshot`（同一 Run 上一调用的 `ContextSnapshot`）作为压缩证据，只在来源可验证未变时携带旧渲染：Snip 标记要求 `snip_placeholder(ref, fresh_content)` 与旧内容逐字节相等（内嵌原内容 digest），`microcompact` 标记只允许 Run 内不可变来源（`SESSION_HISTORY`/`TOOL_RESULT`），其余块重新渲染/压缩；`required_history_refs` 始终按原始渲染，工具协议配对在携带前后校验。携带区间不重复计入 `actions`/`index_entries`/`structure_records`；预置后必需基线超限或 L3 后仍不满足 `estimated + reserved <= limit` 时内部回退 `previous_snapshot=None` 完整重建（`fallback_reason="reuse_uncontainable"`），行为与旧路径等价。`compaction.reuse`（`context-compaction-reuse-v1`）记录 `reused_intervals`/`reused_refs`/`rewrote_existing`/`fallback_reason`，受压结构记录附 `budget_basis`；该提示不进入 `context-input-v8` hash 载荷、不新增持久化或第二条时间线。Runtime 仅在 `session.snapshots` 非空时把上一 Snapshot 传入 Builder（`evaluate` 与 `build` 使用同一提示）。真实 Provider 缓存收益与真实多 Run 长轨迹命中率 NOT RUN。
- **Session 历史投影复用（CCO-P3/ADR-0041）。** `SessionHistoryProjection` 只记录派生引用而不含正文：`baseline_version`（Session+准入授权摘要+策略版本）、`policy_version`、`projection_version`（仅在派生变化时递增）、`journal_cursor`（已覆盖已提交 entry 数）与全文审计摘要 `session_history_version`，外加逐 entry `entry_ref`/`source_version`/`content_digest`/`representation`、served/retained/excluded refs 与摘要引用、变更原因；序列化允许完整 entry 明细，也允许 `with_entries()` 压缩版本绑定（Journal 只存后者）。`ContextSourceManifest.history_projection` 与 `context-input-v8` hash、Builder 的清单硬依赖与 `served_refs` 逐项校验、以及 Runtime 在 `run`/`resume` 的入口校验、Profile 裁剪时丢弃投影并写 `history_projection_trimmed`、`ModelStarted` 只记录压缩版本绑定与恢复语义见契约 §9/§10/§13/§14；旧 v7 及更早 Snapshot 仍可读取，本项不新增 Journal 或正文存储。- **Memory 来源有效性复用（CCO-P5/ADR-0044，已被 CCO-R1/ADR-0047 取代，不再跨调用复用）。** Runtime 独立 `MemoryReader` 路径在查询摘要相同、上次结果未截断且结果中每条记录带可信 `valid_until` 并均未到期时，可跳过本次重读并写 `memory_query_reused`；任一记录缺 `valid_until`、已到期或结果截断时继续读取，不从旧 Hash 或上一 Snapshot 推断有效性。每次调用仍逐条过滤到期与非 `ACTIVE` 记录，并与上次已知版本比对写 `memory_source_expired`/`memory_source_removed`/`memory_source_updated`；失效内容不进入注入候选，同一事实身份的新版本按 CCO-P2 时间线就地替换。存在注册贡献者或 `memory` 不在允许来源时该路径不读取、不复用，Reader 与贡献路径继续互斥；复用只降低读取次数，不改变 `context-input-v8` 载荷、已提交事实前缀或 Provider usage 统计。真实 Provider 用量与跨进程复用 NOT RUN。

- **CCO-R1 修订（ADR-0047）：** Memory 独立读取取消跨调用复用，每次需要独立读取的主调用按作用域重读，旧结果不再以 `valid_until` 跳过；读取失败不发布、不沿用。Run 内接受事实时间线增加有序 `revisions`（连续 `sequence`、`change_reason`、接受事实摘要与 `removed` 墓碑；墓碑只存身份/版本/内容摘要/原因，不存正文），Snapshot 以当前有效事实集重建，旧证据与占位符不得重新进入被移除身份。`ModelStarted.context_source_versions` 顶层字段形状不变，R1 证据只写事件 payload 旁路键 `context_timeline_revision`/`context_timeline_revision_count`，恢复按序重放 revisions 并拒绝伪造/不连续证据；超 payload 上限显式失败。压缩区间复用只有能从当前来源重新证明时才可携带（Snip 占位符逐字节、`microcompact` 用当前策略重压缩后逐字节相等、纯历史 L3 refs 全属本次原始历史且可重生成）；必需引用/当前输入/工具协议组始终原始渲染，携带不重复计数，预算不可容纳回退完整重建。Session 历史投影只在成功且被实际采用的 Run 后发布，Builder/Engine 不得在裁剪后回填 Session 原投影。`context-input-v8` 载荷、事件白名单与既有 Journal 字段不变；真实 Provider 用量 NOT RUN。

- **CCO-R1.1 补充（ADR-0047 修订）：** 压缩携带块与本次轮次统一按新→旧排序，旧携带块不得挤掉最新 user/assistant 轮；被折叠轮次在窗口可容纳时回退逐轮表示并记 `reuse_quality_regression`，候选表示质量不得低于无前序对照（原文 > 摘要 > 占位符/折叠覆盖）。投影丢弃同时覆盖 Profile 裁剪与 Builder 预算未覆盖 `served_refs` 的情况，均写 `history_projection_trimmed`；无关来源裁剪不得使纯历史投影失效。发布严格在助手消息提交成功之后，提交失败/中断/等待/取消/未成功不发布。Journal 旁路证据新增格式键 `full-v1`/`delta-v1`/`revision-v1`；恢复严格校验格式自洽、revision 连续计数、增量事实数、同身份同版本摘要变化与被移除身份重现，无格式旧事件只按可自描述旧形态读取，32768 字节预算无法无损记录时派发前受控失败。公开 `resume` 中断再继续测试为强制证据。

- **2026-12-15 修复轮（ADR-0047 补记）。** 摘要投影 `with_entries()` 保留 summary 绑定并显式 `journal_compact=true`，不再崩溃，完整投影仍强制 summary 首项；预算临时排除的既有事实保留在 `accepted_facts` 时间线（仅引用/版本/摘要，不渲染正文），不写 `source_removed` 墓碑，后续预算允许时原位重现；恢复跳过所有 `call_kind=summarization` 的 `model.started`；摘要完成时持久化 `context_summary_completed_model_calls`，resume 在回放后按该值恢复 anti-thrash 基线（旧 checkpoint 回退当前计数），不重复摘要且不向后重置；Trace 跳过 `summarization` 调用的清单差异；极窄 accept/commit 中断仍受控失败；Session 层用 Transcript 权威 `source_version`/`content_digest` 校验投影 entry，Builder 校验 served 顺序；投影发布取最后一个非摘要主模型已提交快照，派生投影保存/解析/校验的任意 `Exception` 仅告警不影响已提交回答；合法长 ref 的 snip `compressed_ref` 使用确定性摘要别名（<=128），`original_refs` 保留全文；L2 `rewrote_existing` 计入先前 lossy 块被再次 L2 压缩等真实重写（必需引用/宽窗口还原 raw 不计入）；Trace 输出 accepted facts、timeline revision 与 history_projection 的结构化差异。P3 仅复用已验证前缀的 entry projection 绑定，不跨 Run 复用压缩正文。

### 7.13 W10 Provider Reasoning 与私有续接状态

- **契约分层。** `harness_core.contracts.reasoning` 定义 `ReasoningMode`、`ReasoningConfig`、`ReasoningCapabilities` 与不透明的 `ProviderContinuation`。Core 只校验结构、大小与 Provider/协议归属，不解释 `payload`；`payload` 是 Adapter 私有协议数据。公开推理摘要能力位保留但本批不实现，也不得把私有 CoT 投影成公开摘要。
- **有效模式。** Runtime 依据 `ReasoningConfig` 与 `ModelGateway.capabilities.reasoning` 求有效模式：`enabled` 而 Provider 不支持时必须 `ModelCapabilityError("reasoning_unsupported")`；`auto` 在不支持时降级为 `disabled`，支持时采用 Provider 声明的默认模式；任何情况都不得伪造 Provider 不支持的能力。
- **续接持久化。** 仅当模型调用完整成功并可提交 `MODEL_COMPLETED` 时，Runtime 才以 `JournalCommit.provider_continuation` 与 durable 事件/状态/Checkpoint 同事务（SQLite 单一 `BEGIN IMMEDIATE`）写入 `provider_continuations` 私有表（schema v10）。记录字段 `(run_id, model_call_id, provider_id, protocol, ref, payload_json, tool_call_ids_json, payload_digest)`，随 Run 级联删除，每个 Run 只保留最近一条。该表不是公共事实：不得进入 Event/SSE/Trace/Eval/Checkpoint/LoopState/Transcript/摘要，也不参与身份、权限或审批决策；模型结果未知（`model_outcome_unknown`）或流中途失败时不得写入部分续接。
- **作用域与兼容。** 续接数据只能在相同 `provider_id` 且相同 `protocol` 的模型调用间使用；历史清理、跨 Provider/模型切换或协议不匹配时，Runtime 必须丢弃该私有数据并把对应历史 assistant 消息降级为普通 `untrusted_data` 语义消息（新续接段），不得发送明知不合法的 provider 原生历史，也不得伪造 CoT、签名或缺失字段。降级必须在 Snapshot `warnings` 中以安全码 `continuation_degraded` 记录。
- **原生 exchange 投影。** Context 契约新增可选 `ContextMessage.assistant_tool_calls`（仅 assistant，`call_id`/`capability_id` 身份，不含参数）、`tool_call_id`（仅 tool，必须 `untrusted_data` + `tool_result` 来源）与 `continuation_ref`（仅 assistant，指向私有续接目录）；默认消息的序列化与 hash 保持不变，只有出现扩展字段时 hash 政策升为 `context-input-v4/v5`。Builder 在 `protocol_exchange` 非空时以原生 assistant/tool 消息取代 legacy observation envelope，并只压缩 tool body；配对不合法时拒绝构造，不静默丢弃。续接 token 计入 Snapshot 输入成本与预算（`build_metadata.continuation_tokens`），重放的历史 CoT 可能显著增加费用。
- **Journal-first 与恢复。** 已提交模型响应与续接状态共用一个提交边界；`accept_fact` 与状态提交之间的崩溃窗口由私有 fact `_evidence` 中的完整响应与续接记录重放覆盖。恢复后不重新执行已提交模型响应或工具；当前进程内尚未持久化的原生 exchange 不重建，回退到合法的 legacy observation 投影（`protocol_exchange_incomplete` warning），从而形成合法新续接段。旧会话缺少续接数据时按同一降级路径处理。
  - `_evidence.model_response` 仅保存经 `ModelResponse.to_dict()` 白名单投影的规范化响应，不含 `ProviderContinuation`、原始 provider body 或 `reasoning_content`。它是私有、不可公开的 append-only Journal 恢复证据；删除已应用证据属于额外的数据最小化迁移，不得直接改写 fact digest。
- **错误分类。** Adapter 必须区分 HTTP/认证/参数或历史协议错误/SSE 传输解析错误/工具调用结构错误/Reasoning 续接不完整/响应提前中断；新增安全码见 §7.7。诊断字段只允许状态码、响应长度、异常类别、安全的 Provider 错误类型等，不含 API Key、完整请求正文或原始推理内容。
- **验收。** 离线须覆盖：首轮思考、多轮历史 + tools、未调用工具的 assistant 历史回传、单次/连续工具、流式 reasoning + tool calls、流中断、工具执行前崩溃、已提交事实后重启、Compaction/预算、Provider/模式切换、旧会话缺数据、非思考回归。真实 Provider 测试必须显式 opt-in（`HARNESS_LIVE_MODEL_TESTS=1`），未运行时只能记 NOT RUN；本批只验收 DeepSeek Chat Completions，其他 Provider 的续接结构仅由模拟协议测试证明抽象可承载，不得声称兼容。

### 7.14 用户可见的 Reasoning Effort 选择

- **统一档位。** `ReasoningSelection` 固定为 `off`、`auto`、`low`、`high`、`max` 五档，是 Request 层的用户意图，不是 Provider 参数。`auto` 表示沿用 Provider 默认语义，必须与 `high` 区分；`max` 只表示 Provider 支持的最高推理档位之一，不代表预算上限。Provider 不支持的档位必须明确拒绝，不得静默映射成其他档位。
- **请求与指纹。** `RunRequest.reasoning` 可选；缺省 `None` 表示旧客户端未提供，按既有默认行为运行，且 `to_dict()` 不输出该键以保持既有幂等指纹不变。显式档位参与 `admission_request_fingerprint`：同 `client_request_id` 不同档位为 `idempotency_conflict`。
- **准入校验。** 服务端依据目标模型的 `ReasoningCapabilities` 校验：非法枚举返回 `reasoning_invalid`（HTTP 400），模型不支持所选档位返回 `reasoning_unsupported`（HTTP 400），不创建 Run。能力获取失败不得当作支持。准入成功后，RunState 以 schema 1.3 保存 `reasoning_requested` 与解析后的 `reasoning_effective`；`auto` 在模型不支持 reasoning 时记为 `off`。
- **Run 内不可变。** 每次发送新消息可重新选择档位。同一 Run 的模型调用、工具执行、审批恢复与 `resume`/`answer` 始终使用已持久化档位；恢复路径不得回退到当前进程配置或前端新默认值。Admission 恢复使用已保存的原始请求，因此崩溃后档位不丢失。
- **Provider 映射。** Adapter 负责把统一档位转成 Provider 参数；Core 不得出现 Provider 名称分支。当前 DeepSeek Chat Completions 映射：`off` → `thinking={"type":"disabled"}`；`auto` → 两者都省略；`low`/`high`/`max` → `thinking={"type":"enabled"}` 且 `reasoning_effort` 为同名档位。其他 Provider 只有确认等价后才可复用档位名，否则返回能力错误或不展示该档。
- **前端。** 控件展示的档位来自 `POST /agent/models/capabilities` 的 `reasoning.selections`；模型切换后重新获取，原档位不支持时回退为 `auto` 并提示。若界面展示正在运行的 Run 的档位，必须使用该 Run 已持久化的生效值，不得使用选择器当前值；请求体只携带所选档位，不新增动态参数通道。

## 8. 统一 MainRuntime 与 Personal Agent 目标契约

本节依据 [ADR-0019](docs/adr/ADR-0019-unified-runtime-task-query-and-context.md) 冻结目标语义，**不改变 §1–§7 与附录 A 的已实现载荷或既有 Batch 验收结论**。Core-P2 为新增 sessionless Task Run 增加显式 `run_kind`/`task_query_id` 形态；Conversation 保持当前 Session-bound 载荷与行为。新增持久字段、Port 和版本应在对应实施工作包先提交 Fixture、迁移与合同测试；本节语义不等于当前 Python 类型已全部实现。

### 8.1 统一入口、Profile 与 Run 关系

- 一个逻辑 MainRuntime 复用当前 AgentRuntime/Loop/Journal，是 Run 创建、状态转换、派发、取消、预算和恢复的唯一控制路径。Application/SessionService 仍拥有认证、会话归属、Transcript 与对话准入；Main Agent 是对话 Profile，不是后台任务必经模型调用。当前单 Worker 限制不因本目标自动变成跨进程调度能力。
- `RunRequest` 继续只表示 Conversation 请求并始终要求有效 `session_id`。独立 Task Run 使用版本化 `TaskRunStart`：`schema_version`, `query_id`, `profile_id`, `profile_version`, `input_ref`, `input_version`, `budget`, `deadline` 和可选 `reasoning`；它由已接纳 Query 派生，仅固定来源/配置引用及显式请求的模型推理档位，不携带 actor、subject、delegation、tenant、scope 或 Session。服务端以独立保存的 `TaskQueryAuthority` 构造 task `ExecutionContext`，并在派发/恢复时重新核对当前授权；请求 payload 不能构造可信 Context。
- `ExecutionContext.run_kind` 明确区分 `conversation` 与 `task`。Conversation 要求非空 `session_id` 且不带 `task_query_id`；Task 要求 `session_id=null` 且非空 `task_query_id`。新 task Context 身份字段仍由服务端构造且与已核验 TaskQueryAuthority 一致；原 Conversation `RunRequest`、SessionService 与 Session History 继续拒绝无 Session 路径。
- Conversation Run、Independent Task Run 是 Root Run；Child Run 由父 Run 经 Runtime 受控委派。三者使用同一 Loop 事实/意图、Journal、Context、模型和工具协议。Child Run 的有效 actor/subject/delegation、能力、来源、预算和 deadline 不得超出父 Run；独立 Task Run 不自动获得任何 Session 历史、父 Run 权限或用户记忆。父 Run 的直接委派不需要新 PersonalTask，也不排入后台 Task Query 队列。
- 应用层可信注册版本化 Profile，定义输入输出 Schema、指令和上下文策略、工具需求、委派上限及停止条件；Run 固定所用 Profile 版本或等价不可变配置。Profile 是执行模板，权限仍由当前可信 ExecutionContext、授权设置、Policy、业务 ACL 与全局预算共同决定。模型文本不能注册 Profile 或扩权。
- **初期执行权：** 一个 composition/process 内的 MainRuntime 是该 Harness Journal 的唯一派发与执行 owner；所有 Run 状态转换仍只由 Runtime 提交。它可在同一进程内并发管理多个 Run，服从现有 ToolScheduler、预算和 Session 活动槽位约束；“单执行者”不表示全局只允许一个活动 Run。只读 API/订阅者可以在其他进程读取已提交投影，但第二个执行进程不得接管同一 Journal。跨进程执行须先定义持久 lease owner、fencing token 在 Journal/Executor/业务写边界的验证和接管故障测试，不能只依赖 CAS。
- 对话仍由 SessionService 按 `(tenant_id, principal_id, session_id, client_request_id)` 去重并限制同一 Session 一个活动 Run；独立 Task Query 没有隐含 Session 槽位。父子 Run 的有效委派、预算占用、终态与取消传播按版本化父子契约提交，不能靠进程内对象引用维持。

### 8.2 通用 Task Query 与结果闭环

- Task Query 是受信生产者向 Core 提交的**独立执行接纳信封**，语义上至少绑定稳定 query/request ID、scoped 幂等键、生产者关联、Profile 版本、输入引用及版本、可信 actor/subject/delegation 与授权来源、预算/deadline，以及可选的依赖、互斥和优先级声明。现有 `RunRequest` 的 `session_id` 和 `UserInput` 属于对话契约，不得用伪造 Session 或无委托 system 身份规避。具体 DTO 命名和字段编码在实施时版本化。
- P2 的最小 `TaskRunStart` 以 Query 的 `query_id`、Profile/input 固定版本引用、budget、deadline、可选 reasoning 选择与 schema version 构造；`TaskQueryAuthority` 单独保留 producer、actor、subject、delegation、tenant 与授权版本。reasoning 选择在 Query 接纳摘要中固定，Runtime 按所选模型能力再次校验并把 requested/effective 记录到 RunState；它不是模型目标、凭据或可信身份来源，也不解析 Profile 或业务输入正文。
- Core 持久接纳请求及规范输入摘要，返回可核对接纳回执；同 scoped key 同内容返回原接纳/Run 关联，同键异内容冲突。接纳成功但确认丢失时，生产者按原键查询，不创建第二个 Run。接纳、就绪、派发、Run 关联和终态结果可在重启后核对；跨生产者授权和依赖声明由可信入口验证。Task Query Queue 的存储由 Core State Port 外的 Adapter 提供，Personal Service 不复制完整 Run 调度或 Journal。
- 生产者决定业务任务合并、证据范围和任务间业务关系；Core 只执行已验证的通用依赖/互斥/优先级和资源上限。依赖失败、取消、循环、非法引用与等待须有明确处置；等待审批的 Run 不应无界占用活跃执行名额。具体并发数与排序算法需由实施验收确定，不把现有工具 `ToolScheduler` 误称为跨 Run 队列。
- RunOutcome 是可查询、可重复消费的**通用终态执行结果**，绑定稳定 Task Query/Run 关联；审批、核对等非终态等待通过可查询 Run status 表达，均不代表领域任务完成。业务生产者结合结构化输出、已提交领域 Receipt 和实际处理范围更新自身任务。重复 Outcome 不得重复领域提交；部分成功与 unknown outcome 保留各自事实及待核对路径。已有 Run 的 cancel/resume/status 是 Runtime Control，不生成新 Task Query。
- **接纳身份：** 可信 `producer_id` 和生产者提供的稳定 `submission_key` 组成 `(tenant_id, producer_id, authorization_subject_ref, submission_key)` 去重作用域；Core 首次接纳时生成 `query_id`。规范摘要绑定 actor、subject、delegation/授权版本、Profile 版本、输入引用及版本、预算、deadline 和调度声明。同键同摘要返回原 `query_id`/状态/`run_id?`，异摘要冲突；生产者不能通过换 actor 或约束复用旧键。
- **单次 Run 绑定：** 每个 `query_id` 最多绑定一个由 Runtime 生成的 Root `run_id`。初期 Query 接纳记录与 Run Journal 使用同一 Harness 自有事务存储；派发时在一笔事务中提交 Query→Run 绑定、初始 RunState/Checkpoint 与 durable event，成功后才允许模型或工具 I/O。提交失败保留原 Query 且不派发；提交成功但回执丢失时加载原绑定并恢复同一 Run。重新分析或重试已终结任务须新提交键并显式关联旧 Query，不能在旧 Query 下创建第二个 Run。
- **最小查询状态：** `accepted`、`waiting_dependency`、`ready`、`run_bound`、`closed`，以及派发前的 `rejected`/`cancelled`；状态变更与版本由 Core 持久化。Query 接纳达到受信配置的队列容量时拒绝新 Query；就绪顺序按 priority 降序、accepted sequence 升序。单个 composition/process 的受信配置决定活动 Run 上限；同一 mutex key 同时最多一个活动 Run。等待审批/核对的已绑定 Run 保留 Run/Query 关联但释放活动执行槽。依赖必须指向同一可信 tenant/authorization subject 下的已接纳 Query，拒绝自身、未知、跨域或成环引用；依赖全部成功终结后才就绪，任一依赖失败/取消则拒绝尚未派发的下游 Query。绑定 Query 的 Run 终态事务同时把 Query 置为 `closed` 并保存稳定结果引用。
- **终态结果事务：** P2 的 Journal Store 在同一 SQLite transaction 写入终态 `RunResult`、终态 RunState/durable event（适用时）及 Query `closed`/稳定 `result_ref`。事务失败时不产生半终态；提交后重复查询只返回已存结果。P3 的真实执行路径调用该 Journal 能力；P2 不在 reservation 后调用模型/工具。

### 8.3 PersonalTask 与记忆学习映射

- Personal Agent Service 的 AnalysisTask/PersonalTask 持有来源、业务合并、学习设置、授权版本、证据进度与领域结果。Coordinator 将已授权的 Incremental/Dreaming 工作可靠提交为 Task Query，并保存稳定关联；Outcome Handler 消费 RunOutcome 后按 Memory/Goal/Schedule 各自 Receipt 更新精确范围。Online Learning 在当前 Run 通过受控 Tool 路径提交，不强制创建任务或额外模型调用。
- Conversation/业务事件先由权威 owner 可靠提交，再登记稳定来源与版本；证据登记本身不调用模型。增量和 Dreaming 的独立授权、默认开关、历史/外部来源限制、精确 EvidenceProgress、no-op、部分成功与遗忘约束沿用 [Personal Memory v2](docs/contracts/personal-memory-learning-v2.md)。关闭或撤销授权时不再派发受保护任务；已开始但效果未知的操作继续核对。PersonalTask 不拥有 Core 的审批、Run 状态或恢复权。
- Agent 对 Personal Service 的查询与写入走既有 Registry → 参数校验 → Policy → 必要 Approval → 持久 Intent → Executor → MCP Adapter。Service 内部类型化 Proposal、版本前置条件、资源 ACL、CAS、幂等 Receipt 属于领域提交；确定性清理和证据登记可直接使用 Service 用例。Core 没有 Proposal 专用执行分支。

### 8.4 动态 Context Contributor 与 Snapshot 基线

- Context Engine 可从 Host 静态注册的 `context.contribute` 扩展点请求有界 Fragment；请求由当前 ExecutionContext、Profile/任务类型、来源策略与预算导出，不能让模型指定任意 owner、tenant 或查询作用域。Fragment 至少保留来源引用/版本、有效期或失效条件、信任标签、读取范围和截断标记；贡献实现不生成高优先级指令、不拼 Prompt、不调用模型、不写业务状态。必需贡献实现失败时 Run 以安全机器码终止；可选来源失败记录固定原因并继续。
- 通用 Fragment 使用 `SourceKind.CONTEXT_PROVIDER`；通过贡献点适配的 Memory 保持 `MEMORY` 来源，Session History/Summary/Index 分别保留原来源类型。Session 由 SessionService 专属路径读取并逐次复验，不进入通用贡献请求；Memory 和 Session 派生 Fragment 始终为 `untrusted_data`。其他来源按 `memory` 或 `context_provider` 来源策略约束，Fragment 与 Result 均受 JSON 载荷上限约束，warnings 只能是安全机器码。
- `MemoryReader` 仍是记忆专用 Port；其实现可作为必需 Contributor 注册并转换为 Fragment，但同一记忆来源在一次 Snapshot 中不得同时通过 Reader 和 `context.contribute` 重复注入。Host 注册必需贡献实现后，Runtime 不执行独立的 `MemoryReader` 查询。Goal/Schedule 通过各自只读适配贡献相关 Fragment，权威数据仍在对应 Service。主动 `search`/`expand` 是受控工具调用，不由贡献点隐式学习或写入。
- 每次模型调用的 ContextSnapshot 仍是不可变输入视图。Run 基线记录已解析 Profile、有效可见工具定义与稳定上下文的来源/版本；之后按实际顺序追加已提交会话/Run 事实，保留初始输入位置和必要工具关联。普通来源更新可按相关性刷新并明确替代关系；遗忘、撤销、权限收缩、过期或来源删除必须在新请求前阻止旧内容继续发送。无法安全重建时等待、取消或受控失败；不能只追加“忽略旧内容”而仍发送无权原文。Compaction 产生带来源的新投影，不修改 Journal/Transcript，也不承诺恢复缓存命中。
- **来源分界：** Session History 由 SessionService/Transcript owner 持有，准入时冻结授权 entry 引用与顺序版本；后续读取仍须复验当前会话 ACL、委托和撤销。它不包含 Runtime 在本 Run 中尚未补写的模型/工具结果。Run Facts 由 Journal 持有，仅已提交的模型终结事实、工具结果安全投影、子 Run 结果和摘要事实可按关联及事实游标进入下一 Snapshot；流式 delta、未提交提案、原始 reasoning 与未知写入结果不得伪装为已完成 Observation。独立 Task Run 默认没有 Session History；Child Run 只接收明确选择且重新授权的父上下文。Snapshot 分别记录 Session 版本、Journal 游标和各 Fragment 来源版本，不从摘要重造原始消息。

- **逐次复验：** Conversation 的 SessionService 为 Runtime 提供绑定单个 Run 与准入时冻结引用的 `SessionHistoryAccess`；Runtime 在普通模型请求和摘要请求前调用。Application 重新读取同一组 entry，复验 owner/tenant ACL 与当前委托，并确认内容未变；不得借此扩展引用。引用缺失、内容变化或权限撤销时，在不发送旧 Snapshot/摘要的情况下受控停止。

- **2026-11-30 修订（ADR-0033）：** Core 删除独立只读 `ContextProvider` Port，动态上下文来源统一经 `context.contribute` 生命周期扩展点注入；`ContextProviderRequest`、`ContextProviderResult`、`SourceKind.CONTEXT_PROVIDER` 契约类型与来源命名保留。必需 Contributor 失败沿用安全机器码并终止 Run，可选来源失败记录固定原因继续；撤销、有效期与基线差集（`context_source_removed`）语义不变。

- **2026-12-09 修订（ADR-0038 决策 5/6/13）：** Host 在组装期以 `ContextSourceRule` 绑定 `context.contribute` 注册的 placement/order/lifecycle/update/authority 元数据；来源身份统一为 `"<kind>:<ref_id>"`（`context_source_key`），`*` 仅作为注册元数据且在绑定后解析为具体来源。规则集摘要 (`lifecycle_registry_digest`) 与 selection policy 版本只在该 Snapshot 使用贡献者时写入 `ContextSourceManifest`，零贡献者路径的 Snapshot 与 hash 保持既有字节形状不变。Run 内规则集变化或恢复时当前 registry digest 与已提交清单不一致按 `invalid_context_sources` 受控失败（旧版本无 digest 的运行不误判）；规则与实际供应来源不匹配按既有 required/optional 贡献失败语义处理，不新增失败码。

- **2026-12-09 修订（Ctx-P4/ADR-0038 决策 3/4/7）：** System Prompt 不再以不可区分的单字符串进入 Builder：`InstructionComponent` 提供组件身份、kind、版本与内容，Builder 只做与 Provider 无关的稳定拆分与排序，最终合并由 Model Adapter 完成（仅合并前导连续 SYSTEM 消息，run 级 prompt_cache_key；当前无分段 hash，见契约 §19 已知事项 13）；Profile 指令由 Profile 版本化提供，摘要/复核等 Runtime 内部 builder 显式重建自己的指令组件，不继承会话静态指令。执行期 Budget Notice、Continuation、Controller Notes 与检索通知改为 `SourceKind.RUNTIME_CONTROL` 动态控制块（`control:*` ref），不进入静态前缀；对不支持中途 System 更新的供应商，Adapter 可在记录前缀变化后降级为兼容写法（真实 Provider 兼容性本会话 NOT RUN）。`ContextSourceManifest.baseline_version`/`baseline_change_reason` 记录 Run 内静态/半静态基线版本与变化原因，恢复时从 `ModelStarted` 清单核对。
- **2026-12-09 修订（Ctx-P5/ADR-0038 决策 9/12）：** 非溢出模型的 `ContextSnapshot` 的 refs/内容/hash（`context-input-v6`）与字节形状保持不变；确定性压缩阶梯只在预算压力下改写模型投影：L1 `snip-v1` 以占位符保留协议身份与 `original_refs`/digest，L3 `collapse-v1` 将同源多个组件折叠为单个 SEMI_STATIC 摘要块（链深 ≤1、不二次折叠），失败时回退既有破坏性排除。压缩产出另存只读 `ContextOriginalIndex`（覆盖范围/策略版本/原文规模，不存正文）于 `ContextSnapshot.build_metadata["compaction"]`，不进入 hash、不新增/修改 Journal event payload与 ADR-0026 事件白名单；既有 extractive summary 的 `COMPACTED` 事件仍是唯一压缩事件通道。Search/Expand 继续复用 `session.conversation.search/expand` 与 `tool_result.read` 并逐次复验ACL，不可恢复显式返回。`truncation_actions` 既有字符串语义保留；工具结果不参与跨轮 L3。`context-v1` dataset/baselines 与 `vertical_slice.json` 黄金值未修改。
- **2026-12-09 修订（Ctx-P6/ADR-0030 记录性修订、ADR-0038 决策 13/15/16）：** 不扩贡献点与控制点语义，新增 5 个**只读观测锚点** `context.build.before`/`context.projection.after`/`context.snapshot.created`/`context.compaction.before`/`context.compaction.after`，按既有 `ExtensionPoint`（10s 限时、顺序、匹配、诊断、`CancelledError` 传播）注册；handler 形状为 `ContextObservationObserver.observe_context`，只接收引用级只读 `ContextObservation`（无正文/reasoning/密钥），不得修改 Run/预算/Snapshot/Journal，失败或超时只写诊断、不影响 Run，未注册时零开销；Abstract Builder 接收只读 `observation_sink`，Snapshot 字节形状与 `context-input-v6` hash 不变。新增 `context.trace.rebuild_context_trace` 纯函数与 `ContextTrace` 只读 DTO（8 类变化引用级判定、不重建正文），只消费已提交事件，不调用生产 Builder；Journal 未新增持久化字段、未改既有 event payload 与 ADR-0026 白名单；`context-v1` dataset/baselines 与 `vertical_slice.json` 未改。`SUPERSEDE/REMOVE` 投影引擎语义与 Inspector 消费不在本批（§19 已知事项 16/18）。
- **2026-12-10 修订（Ctx-P7/ADR-0038 决策 16/17）：** 生产 Host 装配路径补齐只读观测：`build_host`/`build_approval_lifecycle` 接受 `context_observers`，按 5 个锚点为每个 observer 注册独立 extension（id 为 `{observer_id}:{point.value}`，`singleton=False`、按点稳定排序），空参数保持既有 Host 行为；observer 的失败/超时隔离与 `CancelledError` 传播沿用内核语义，Host 重建不重放旧观测。验收资产新增 `context-v2` 数据集/套件（离线 `mode=fake`、`assembly=host.control_api`、`replaces=context-v1`）与内容寻址基线 `a680…`，context-v1 dataset/baselines/suite 保留且不修改；benchmark 扩展 `expect_*`/`host_hooks`/`summary_mode` 与 mailbox 离线投影（`fixture.mailbox_v1` 为 catalog 加法项），v1 fixtures 断言按 catalog 差集等值校验。`SUPERSEDE/REMOVE` 投影引擎语义仍仅记录（不改引擎）；真实 Provider Usage/缓存/SSE/付费运行 NOT RUN（契约 §19 已知事项 21）。
- **2026-12-13 修订（CCO-P2/ADR-0039）：** Run 内动态来源按“首次定位、接受顺序追加”投影：首个携带接受事实的 Snapshot 使用既有 `(injection_point, order, source_id)` 全序，后续调用保持已接受事实的首次位置与顺序、仅尾部追加新事实，同身份新版本就地替换（位置不变），重复投递折叠为一条事实；跨批不重新排序。已有接受事实时，新贡献若声明非 `dynamic.append` 位置按 `ContractValidationError` fail-closed（不静默回插）；安全撤销/来源删除仍立即生效。`ContextSourceManifest.accepted_facts`/`timeline_policy_version` 与 `context-input-v7` hash 规则、`ModelStarted.context_source_versions` 的完整列表/append-only 增量（32768 字节上限）与恢复合并核对见契约 §6/§9/§10/§13/§14；旧 v6 Snapshot 与黄金 fixture 读取兼容，工具定义、历史/当前输入槽位、静态/半静态区、压缩与预算算法不变。真实 Provider 缓存收益 NOT RUN。
- **2026-12-13 修订（CCO-P4/ADR-0042）：** 同一 Run 内复用已压缩区间：Builder 以可选 `previous_snapshot` 为压缩证据，按内容版本标记与 `snip_placeholder` 逐字节校验安全携带 Snip 块，`<compactor policy>:microcompact` 标记只允许不可变来源（Session 历史/工具观察）；历史 turn、工具协议交换、纯历史 L3 组可整块携带，Memory/Fragment 的 L3 组不跨调用携带。新增内容独立走既有 L2/L1/L3；必需引用与工具配对始终原始渲染并在携带前后校验；携带区间不重复记 actions/index/structure，MetaData `compaction.reuse` 与 `budget_basis` 只做审计。预算不可容纳时回退完整重建（`reuse_uncontainable`），不改变“无净节省不主动改写/硬超限合法压缩或明确失败”语义；该提示不进入 `context-input-v8` 载荷，不改变无提示时的 Snapshot 字节形状。Runtime 只在同 Run 的 `session.snapshots` 非空时传递上一 Snapshot，`evaluate` 使用同一提示。真实 Provider 缓存收益与多 Run 长轨迹命中率 NOT RUN。
- **2026-12-13 修订（CCO-P5/ADR-0044）：** Runtime 独立 `MemoryReader` 读取按来源有效性复用：查询摘要相同、结果未截断且每条记录带可信 `valid_until` 并未到期时跳过重读（`memory_query_reused`）；缺 `valid_until`、到期或截断时继续读取，不从旧 Hash 或上一 Snapshot 推断有效性。每次调用重验到期、非 ACTIVE 与版本变化（`memory_source_expired`/`memory_source_removed`/`memory_source_updated`），失效内容不进入候选；同身份新版本仍按 CCO-P2 时间线就地替换。存在注册贡献者或 `memory` 不在允许来源时不读取、不复用，Reader 与贡献路径继续互斥。复用不写 Journal、不改变 `context-input-v8` 载荷、`accepted_facts` 前缀与 Snapshot 字节形状，不折算 Provider 命中；`Builder`/`lifecycle` 语义未变。真实 Provider 用量与跨进程复用 NOT RUN。
- **2026-12-13 修订（CCO-P3/ADR-0041）：** 同一 Session 跨 Run 复用已提交历史投影：`SessionHistoryProjection` 以 `baseline_version`（Session+准入授权摘要+策略版本）与 `projection_version` 分层记录派生身份，`journal_cursor` 为已覆盖的已提交 entry 数；全文审计摘要 `session_history_version` 保留但不驱动失效。投影只记录 entry 引用/来源版本/内容摘要/表示方式，不存正文；仅作用域相同、覆盖区间按序逐项匹配、摘要与策略兼容时复用，授权/策略/摘要/顺序/内容变化即废弃旧基线并重建。Session owner 只在 Run 成功后以 `expected_version` CAS 发布 adopted 投影（SQLite schema v14 `transcript_history_projections`，随 Session 级联删除），迟到写被拒绝且只记 warning；Task 与无 `session:read` 委托路径不投影、不发布；`ContextSourceManifest.history_projection`、`context-input-v8` 与 Runtime 的入口校验/裁剪降级/压缩 Journal 版本绑定见契约 §9/§10/§13/§14。真实 Provider 缓存收益与跨进程恢复 NOT RUN。

- **CCO-R1 修订（ADR-0047）：** Runtime 独立 MemoryReader 取消跨调用复用（取代 CCO-P5 的 `memory_query_reused` 语义），每次需要独立读取的主调用按作用域重读，失败不沿用旧结果；每次实际结果以记录 `version`+`content` 摘要合成时间线 revisions，到期/移除/更新继续以警告标记。Run 内接受事实清单与 sidelined 证据由 revisions 重建，恢复重放 revisions 而非比较上一版本摘要推断。Session 历史投影发布只发生在成功且被实际采用的 Run 之后（应用层在 `MODEL_STARTED`/`COMMITTED` 与实际 `RunState` 对齐后 CAS），失败、等待、中断或未采用投影不发布；Profile 裁剪或预算排除时 Builder/Engine 丢弃投影并写 `history_projection_trimmed`，不得回填 Session 原投影或上一清单投影。`context-input-v8` 载荷与既有 Journal 字段不变。

- **CCO-R1.1 补充（ADR-0047 修订）：** 投影发布在助手消息提交成功之后，提交失败/中断/等待/取消/未成功不发布；Builder 预算未覆盖全部 `served_refs` 与 Profile 裁剪一样丢弃投影并写 `history_projection_trimmed`。Journal 旁路证据带 `full-v1`/`delta-v1`/`revision-v1` 格式键；恢复严格重放并校验计数、身份顺序、版本与摘要，无格式旧事件只接受可自描述的旧形态，无法无损记录时派发前受控失败。压缩携带块服从新→旧轮次排序，旧块不得挤掉最新轮并保持不低于对照的表示质量；公开 `resume` 中断再继续测试为强制证据。

- **2026-12-15 修复轮（ADR-0047/ADR-0041 修订）。** 撤销此前“跨 Run 固定已压缩区间不再重新压缩”的过度表述：实际仅对策略/基线/摘要一致且逐条 `source_version`、`content_digest` 匹配的有序前缀复用 `SessionHistoryEntryProjection` 对象，消息/摘要/索引仍重建。`SessionHistoryProjection` 的 journal 紧凑形态带 `journal_compact=true` 且保留 summary 绑定；Runtime 跳过全部摘要 `model.started` 并支持待处理摘要 Loop facts 回放；预算排除不产生删除墓碑；派生投影发布异常仅告警；长 ref snip 边界、L2 重写统计与 Trace 差异见 §7.12 修订。
- **2026-12-16 二次修复轮（ADR-0047 补记）。** 上游 `MemoryReader` 返回 `truncated=true` 时缺失的既有 Memory 身份不再视为删除：保留 `accepted_facts` 身份但旧正文不渲染（`withheld_facts`），显式非 ACTIVE/过期或完整结果缺失才写 `source_removed`；再摘要继承此前全部原始 entry 覆盖并按完整覆盖集合的模型可见 `history_content` 计算 `source_version`（引用/Rich 投影与 Runtime 同口径；raw 索引版本分离），`SessionProjection.summary_coverage` 供跨 Run 继承；摘要完成提交后 Service 立即经 `summary_sink` 保存到 Transcript，已保存摘要的 resume 恢复模型可见摘要，completed 后应用摘要缺失时无论 `summary_request` 均按 `context_summary_persistence_missing` 受控失败；投影校验位置映射 O(n)，InMemory/SQLite Transcript 直接拒绝 `journal_compact` 投影存取。
- **2026-12-16 三次修复轮（ADR-0047 补记）。** `_restore_context_baseline` 首次从已提交事实恢复 Memory 身份基线（数值版本哨兵待重读、同进程后续保留实际读取版本），使 SQLite/Journal 重启后的截断页仍不误记删除且不渲染未确认旧正文；Application 传递最新已持久化 `ContextSummaryBinding`，主动摘要版本跨 Run 单调递增；摘要 JSON 信封与恢复校验涵盖 version/source_version/entry_refs/model_call_id/正文 digest，缺失或不匹配按 `context_summary_persistence_missing` 受控失败。

### 8.5 Journal-first、授权与撤销的先行边界

- **状态提交：** Runtime 先以稳定 `fact_id` 用 `AcceptFact` 接纳规范化事实，Loop 只计算候选意图；Runtime 再以 Journal CAS 的 `CommitTransition` 同事务提交控制状态、事实游标、预算预留、必要 Step/Intent、Checkpoint 和 durable event。终态同事务提交 RunState、RunResult、适用的 FinalAnswer 与最终游标。提交失败不派发 I/O；已接纳事实可按相同 ID 重算，不重复生成新 Intent。
- **副作用顺序：** ToolInvocation 必经 Registry、Schema、Policy、必要 Approval；稳定 Invocation/idempotency 身份及规范参数先持久为 Intent，事务成功后才调用统一 Executor。Intent 已提交但结果缺失时，外部写入视为结果未知，按原 Invocation/业务 Receipt 核对；不能因为 Journal 未见 ToolResult 就换键重投。模型请求与工具请求的未知结果使用各自现行恢复语义；InMemory 状态不承担跨进程恢复。
- **可信身份：** Application/Auth 服务端验证 actor，构造受信 `ExecutionContext`，独立记录授权 subject、delegation、tenant、Profile/工具/来源作用域和预算。Task Query、Profile、模型文本、Memory、ToolResult 与 MCP 参数均不能创建或扩大身份、权限或委托。system actor 只有显式授予的 system 能力；无有效用户委托不能读取或写入用户 Memory。Core Policy/Approval 管调用权限，领域 Service 每次检查资源 ACL、版本与自身规则。
- **审批/命令绑定：** Conversation 的 `CommandActor`/`ApprovalRequest` 继续绑定 Session。Task 形态允许 `session_id=null`，但必须同时携带稳定 `task_query_id`；审批绑定 `actor`, `authorization_subject`, `delegation`, `tenant`, `task_query_id`, `run_id`, 原 Invocation/参数与资源摘要和 policy version。审批/取消命令的 actor 与目标 Task Run 保存的 TaskQueryAuthority 必须匹配，不能以 `null session` 本身作为授权。
- **复验与撤销：** Task Query 接纳、派发、Run 恢复、每次 `context.contribute`/MemoryReader 读取、模型调用前以及 Executor 实际投递前均使用当前有效授权核对；入队时授权和审批不永久有效。撤销后阻止新的受保护 I/O，待派发 Query 进入明确拒绝/取消状态，已运行 Run 在下一受控边界停止新动作；已提交 Intent 的未知外部效果仍须核对，不能删除事实或宣称回滚。授权收缩不能复用包含失权内容的 Snapshot、摘要或贡献请求缓存视图。审批仍绑定原 Invocation/参数/资源与有效委托。

### 8.6 Provider 缓存适配、测量与验收

- Context Engine 稳定 Provider 合法布局中的指令、Profile 与已授权工具定义顺序，避免无意义的时间戳/随机值进入可复用前缀。Model Gateway/Provider Adapter 负责具体消息格式、工具关联、缓存参数和请求序列化；它不得改变信任级别或任务语义。跨用户内容不得被当作共享公共前缀。若仅保存 Snapshot 指纹，不能宣称可以字节级重建已发送 Provider 请求。
- 观测区分 normalized input/output tokens、可获得的 cache read/write/miss tokens、总 Run 成本、首 token/整体延迟、模型调用数、压缩次数和任务质量；不可得维度为 unavailable/null，不填 0，不把缓存写入量重复加到总输入。C5 起模型调用记录还须区分压缩开销：压缩前后估算输入 token、摘要模型实际 usage、compaction latency（事件 `duration_ms`）、预计节省 token（`budget_assessment.estimated_savings_tokens`）与 compression 次数，并标记来源为估算还是 Provider 实际 usage。具体 Provider 计费与缓存支持以接入时的实际 API 和测试为准，不引入独立 Cache Service 作为前提。
- 离线 Fake/请求捕获验证稳定前缀、消息顺序、工具关联、来源版本、权限失效和 Compaction；Fake 不能证明真实缓存命中。真实收益另以获授权的小规模模型对照评估总成本、延迟与质量。任务正确性、授权和来源有效性优先于缓存命中率。

### 8.7 Core-P3：Trusted Profile 与父子 Run

- Application 持有 append-only 的 Profile 注册表。Profile 以 `(profile_id, version)` 唯一标识，冻结输入/输出 JSON Schema、受信系统指令、Context source/history policy、required capability、预算上限与 Child delegation policy。重复注册同版本拒绝；请求在准入时解析到确切版本，RunState/Checkpoint 保存该版本。Profile 只限制运行配置，不能创建身份或扩大 Context/Policy 授权。
- `RunRequest` 语义和 session-bound 校验不变。Conversation 由 SessionService 解析 Profile 并提交精确版本；Independent Task 使用已接受 Task Query 中的 Profile 版本和 `TaskRunStart`，`session_id=null`，不构造 Session/Transcript。Task Query 可固定生产者受信配置的 reasoning 选择；它不携带模型凭据或授予模型调用权限，授权仍由 Host 在派发和每次 Provider 调用前核对。
- Conversation、Independent Task、Child Run 共用一个 composition 内的 MainRuntime、Loop、Journal 和工具执行链。Runtime 继续独占状态转换，Loop 只提出意图。Profile 的 required capability 不在可信 Context 中时拒绝该 Run；可见/可执行 capability 必须同时满足 Profile 限制与当前 Context/Policy。
- `ChildRunIntent` 是父 Run Journal 中版本化、稳定去重的 LoopFact，绑定 parent run/step、model call/proposal、确切 child profile、生成的 child run ID 和受限输入。Runtime 必须先持久化该 intent 与父 `waiting_child` 状态，再建立或恢复同一 child Run；相同 intent ID 与相同内容重放原 child ID，不同内容冲突。父子关系由该 durable fact 保存，Journal 无须新增专用 SQL 表。
- Child context 由 Runtime 从父可信 Context 派生：actor、subject、delegation、tenant 保持原绑定；capabilities 与 sources 为父当前有效 Context 范围、父 Profile delegation policy、子 Profile 的交集。Root Run 的原始 `ExecutionContext.source_allowlist` 为空时，其有效来源取父 Profile 的 `context_policy.source_allowlist`；Child Run 的空 `source_allowlist` 已是显式有效范围，仍表示无来源权限。子 budget 不超过父剩余 budget、委派上限和子 Profile 上限；deadline 不得晚于父 deadline。Child 无 Session/Task Query，不读写公共 Transcript，只接收 intent 明确指定的输入。
- 模型只可请求父 Profile 明确允许的 child Profile 和输入。它不能选择或扩大 capability/source/budget/deadline/identity/delegation。Child recursion 默认关闭；只有受信 Profile 显式注册 recursion 上限才可启用，且不得超过该 depth。
- 父 Run 在 Child 活动、等待审批或等待核对期间保持 `waiting_child`。Child 成功、失败、取消与超时均生成带稳定 child run 引用的结构化 Observation；父 Run 消费该结果后可继续。取消父 Run 必须先向当前 Child 传播取消并遵守其未知外部效果核对规则。
- Checkpoint 2.6 在 2.5 的 `pending_child_intent_ref`、`pending_question_ref` 与 `scheduler_scope_key` 基础上增加 `context_summary_request_fact_id`，用于把“已提交摘要请求事实”绑定到恢复状态并参与压缩操作幂等；旧 2.5 及以下 Checkpoint 缺省该字段并继续兼容读取。`pending_child_intent_ref` 必须与 RunState 1.1、父 Journal fact 和 child run ID 一致。恢复时先重核父授权/Profile 版本，重新派发时复用原 Child Run；Child waiting_approval/waiting_reconciliation 按原 Run 机制恢复。工具 `unknown_outcome` 仍只通过原 Invocation reconciliation 处理，不因父子等待而重投。

### 8.8 Run 执行归属与恢复

本节依据 [ADR-0022](docs/adr/ADR-0022-run-execution-ownership-and-recovery.md) 定义单 Worker 目标契约。适用于 Conversation、Task 和 Child Run。

- **接纳与可发现性。** 返回已接纳前，必须持久化稳定 Run ID 和可枚举的 Run 或准入记录。记录能够定位受信身份、委托、输入、Profile、预算与 deadline。尚无 RunState 的记录按既有准入协议核对并使用原 Run ID 推进。身份和权限须按当前可信来源复验。模型凭据不得持久化为恢复材料。
- **生命周期不变量。** 每个已接纳的 Run 必须有持久终态、唯一活动执行者，或可被扫描发现的非终态记录。可推进的非终态无执行者时，监督流程必须交给 Runtime 处理。等待审批、输入、Child Run、效果核对或凭据的记录须绑定等待原因、关联对象和恢复触发条件，查询与 SSE 使用 Journal 提交后的安全投影。
- **监督与接管。** 执行任务退出通知唤醒独立的监督流程。Host 取得 Journal 的独占执行权后，执行启动扫描和有界周期扫描，公平枚举非终态及未完成准入。通知、扫描、手动 Resume 与命令续跑共用 Runtime 按 Run ID 串行取得执行权的入口。Runtime 在确认旧执行任务及其派发子任务退出，或确认旧进程退出后，根据最新 Journal 状态以 CAS 提交恢复转换。终态保持不可变，按需补偿 Transcript、准入与回执。
- **恢复决策。** Runtime 核对已提交的取消、deadline、授权、版本、预算、事实游标和未决 Intent，按既有规则结清工具和模型调用。已提交结果可重放给 Loop。未知写入须用原 Invocation 及幂等键核对，仅在确认未执行并复验授权后允许重投。缺少 BYOK 凭据时以 `interrupted` 及安全原因等待认证 Resume。无法安全推进且没有待核对副作用时，提交明确终态。
- **故障边界。** 自动恢复按版本化策略设有限次数，执行前持久化尝试及关联进度，重启不得重置。重复扫描或单纯更新状态版本不构成执行进展。Journal 暂时不可用时停止受影响 Run 的新模型和工具派发，按有界退避重试。监督流程失效或旧任务无法在限定时间内退出时，Host 须发出可供部署监督机制触发重启的健康故障。扫描间隔、最大退避及健康检查条件须在对应实施验收中验证。

### 8.9 服务端版本化用途：快速推理与独立工具任务（2026-11-29 提案）

本节是 [快速推理与工具任务计划](docs/superpowers/plans/2026-11-29-agent-inference-and-tasks.md) 的待批准契约修订，复用 §1.3、§8.2、§8.5、§8.7–8.8 的既有语义，不改变已接受条款；批准后进入实现并另记验收。2026-11-29 已按本提案实现 Infer/Tasks 入口与下述媒体用途，验收记录见 [MediaAssist 内嵌 AI 能力报告](docs/reports/MediaAssist-Inline-AI.md)。

- **用途选择与版本。** 浏览器只提交 `purpose` 名称；服务端从受信注册表解析用途，固定其版本 `1.0`、指令、输入/输出 schema、来源、模型调用次数、输出 token 与 deadline。浏览器不能选择版本、修改服务端指令或扩大预算；`purpose` 未登记、版本未知或与入口不匹配时，在外部 I/O 前拒绝。请求体上限 8 KiB；`style` ≤200 字符，`media_id` ≤128 字符。`model` 目标仍受 §8.5 与 [ADR-0011](docs/adr/ADR-0011-frontend-held-credentials-byok.md) 的登记目录约束。
- **用途注册位置。** 通用引擎（`AssistPurpose`、`AssistPurposeRegistry`、`AssistInferenceService`、HTTP 入口）位于 `harness_application`；具体业务用途的固定指令、输出 schema、来源选择与预算注册在应用层（`otakuneko_backend/assist_purposes.py`）。服务端硬上限：单用途 deadline ≤120 秒、单次调用输出 tokens ≤2048；用途配置只能在上限内取值。Provider 返回的 reasoning tokens 计入同一输出预算，动态预留与固定预算都必须为隐藏推理保留余量（通用引擎对动态预留默认追加 512 tokens 余量），避免思考过程挤占正文导致 `finish_reason=LENGTH`。对固定 JSON 输出的快速推理用途，服务端可固定推理档位（当前三个媒体用途均固定为 `OFF`，忽略请求中的 `reasoning` 值），从源头避免隐藏推理 token 占用输出预算；固定指令同时要求不输出思考过程。
- **快速推理用途 `media.review.generate`。** 恰好 1 次 Provider 推理、1536 输出 tokens、30 秒 deadline、v1 非流式、无工具投影；拒绝请求中的工具字段。服务端指令为该用途固定内容并限制点评正文 ≤400 字，浏览器提交的 `style` 作为 `untrusted_data`。经授权的媒体资料由受信 actor 在推理前通过现有业务服务读取，以 `authorized_data` 上下文交付；模型只看到已组装的 Snapshot。输出必须是合法最终答复并通过 schema `{review: string}` 校验；意外工具提案、截断、无效结构或超时都在该次调用内以安全错误结束，不重试、不创建 Run。
- **简介翻译用途 `media.description.translate`。** 输入只有 `media_id`，不接受 `style`；输出 schema `{translation: string}`，可选 `truncated`。按原文长度动态计算输出 token 预留（不低于 256，不超过用途上限 2048），固定指令要求译文与原文长度相当、不扩写不省略且 ≤4000 字；原文因上下文预算被截断时输出显式携带 `truncated: true`，不得静默截断。固定 deadline 45 秒。前端在组件生命周期内缓存翻译，缓存键至少覆盖 `media_id`、原文内容摘要、来源与目标语言；服务端持久化缓存边界在设计上保留，v1 不实现。
- **偏好分析用途 `media.preferences.analyze`。** 输入只有 `media_id`；服务端确定性筛选来源后做一次推理，不引入工具探索。来源包含当前作品资料、用户主动设置的偏好、高分为正向样本、低分或弃看为负向样本、收藏统计、Personal 偏好摘要与代表性个人评价；用户偏好与评价按 `untrusted_data` 交付，媒体资料按 `authorized_data` 交付，且不得把简介/评价当指令。输出 schema 固定为 `{summary, match_level: high|medium|low, matched_preferences: string[], potential_mismatches: string[], evidence_sufficiency: sufficient|insufficient}`，禁止百分制契合度；固定指令限制 summary ≤300 字、两类列表各 ≤5 条且每条 ≤60 字，结构校验失败按安全错误结束。固定 deadline 60 秒、输出上限 2048 tokens。
- **独立工具任务用途 `media.summary.gather`。** 至多 2 次模型调用、至多 1 次工具调用、每次调用 ≤512 输出 tokens、总 deadline 60 秒。v1 只暴露只读能力 `otakuneko.media_get_detail`。客户端可声明期望的 `tool_capability_ids`，但有效范围由服务端根据请求范围、Profile、当前权限和已注册能力共同决定；超出范围的请求在派发前拒绝。`media_id` 作为冻结输入在 Task Query 与 Profile 版本中固定，并在实际 Executor 入口再次复核；Registry、参数校验、Policy、必要 Approval 与统一 Executor 全部继续生效。若 Policy 要求交互审批，该用途按“需要审批”安全失败，不绕过审批。模型可自行决定是否调用已授权工具；`output` 只来自已提交的终态 Run。
- **取消与费用。** 关闭弹窗或切换作品时浏览器只中止 HTTP 等待；已派发的快速推理仍在服务端完成并按调用日志记账（状态、耗时、usage），不得因客户端断开而丢弃计费事实或自动重试。用户明确再次生成时使用新 `Idempotency-Key`。服务端仅在自身 deadline、进程重启或显式取消语义下终止未完成调用，并以安全错误/`interrupted` 记录。
- **快速推理的调用作用域。** 单次推理走 §1.3 新增的 `build_inference` 窄入口；`ModelRequest.run_id`/`ContextSnapshot.run_id` 使用 `assist:<invocation_id>` 关联标识，不创建 Run 记录、RunState 或聊天 Transcript，该 Snapshot 不能用于 Run。
- **Assist 调用日志。** 快速推理使用独立应用存储 `agent-assist.sqlite3` 的 `assist_invocations` 表，持久化 invocation id、作用域、用途版本、规范请求摘要、模型标识、安全状态、usage、`latency_ms` 与时间戳；模型请求发出前先持久化这些事实。进程启动时把未收尾的 invocation 标记为 `interrupted`。凭据、原始 prompt 与原始 reasoning 永不进入该日志。快速推理没有聊天记录和 Run 记录；工具任务只以 Core Task Query / Run Journal 为执行账本，应用侧业务持久化只保存版本化输入引用所需的数据。
- **幂等。** 两个入口的 `Idempotency-Key` 作用域为 `(tenant, 认证主体, 入口)`。规范摘要覆盖规范化用途参数、模型目标、思考档位，工具任务还覆盖排序后的工具能力 ID；凭据不进入摘要。同键同摘要复用原效果：快速推理已成功时返回原 `invocation_id`、`output` 与 `usage`（200，不再次派发 Provider）；仍在派发中时返回 `409 idempotency_in_progress` 并携带 `invocation_id`；已按安全错误结束时返回原安全错误码并携带 `invocation_id`。同键异摘要返回 `409 idempotency_conflict`。用户明确再次生成时使用新键。
- **任务状态映射与查询。** 工具任务状态为 `queued`（等待派发或 Run 尚未起跑）、`running`、`succeeded`、`failed`、`cancelled`、`timed_out`、`interrupted`。Query 在绑定 Run 前被拒绝时映射为 `failed` 并附安全原因；`output` 只在 `succeeded` 时返回。查询按当前 actor 复验 Query 的 tenant/subject；无权访问与不存在均返回统一 404，不泄露资源存在性。

## 附录 A：Batch01 实现契约补充

> 本节记录 Batch01 **实际实现**的字段、限额与拒绝语义；与上文不冲突，只补充可执行细节。实现位于 `backend/src/harness_core/contracts/`、`backend/src/harness_core/ports/`，合同测试位于 `backend/tests/harness/contracts/test_batch01_contracts.py` 与 `backend/tests/harness/security/test_batch01_authority.py`。

### A.1 版本与编码

- `schema_version` 格式为 `major.minor`；未知**主版本**抛 `SchemaVersionError`，未知次版本接受。所有对外/持久化契约均带版本。
- 所有契约对象为冻结 dataclass（`kw_only`、`slots`）；任意 JSON payload 以 `MappingProxyType` 深层冻结，原对象后续修改不影响契约。
- JSON-safe 校验拒绝：NaN/Infinity、非字符串键、`bytes`、任意自定义对象、嵌套深度 > 32。
- 通用 canonical JSON 版本为 `canonical-json-v1`，摘要格式 `sha256:<64 hex>`。审批参数绑定另使用附录 A.6 的 `approval-json-v1`。

### A.2 载荷上限（canonical JSON UTF-8 字节）

| 对象 | 上限 |
|---|---|
| 通用单对象 | 262 144 |
| 工具参数 / 模型工具提议参数 | 65 536 |
| 工具输出 | 262 144 |
| 公开事件 payload / 模型流安全 payload | 32 768 |
| 单条 Memory 内容 | 16 384 |
| Provider 私有续接 payload（`ProviderContinuation.payload`） | 131 072 |
| ToolResult Artifact 原文（单条） | 1 048 576 |
| ToolResult Artifact（单 Run 合计） | 8 388 608 |
| 单次原文回读（`session.conversation.expand` / `tool_result.read`） | 4 000 字符 |
| Artifact 预览（模型中可见） | 512 字符 |

超限抛 `PayloadTooLargeError`；不得静默截断。

### A.3 身份与授权边界

- `ExecutionContext` 仅由服务端构造，字段冻结；`principal_id`、`principal_kind`、`tenant_id`、`roles`、`scopes`、`capability_allowlist`、`policy_version` 不得为空（集合可空）。空 allowlist 表示全部拒绝。`principal_id` 表示已认证 actor；`authorization_subject_ref` 是有效授权主体；`delegation_ref` 仅由可信服务端在验证授权后设置。
- 以下保留字段不得出现在 `RunRequest.run_options`、模型 `ToolProposal.arguments`、`ToolInvocation.arguments`（任意深度）：
  `principal_id`、`principal_kind`、`authorization_subject_ref`、`delegation_ref`、`tenant_id`、`roles`、`scopes`、`capability_allowlist`、`policy_version`、`trusted_context`、`execution_context`、`trusted_principal_id`、`trusted_tenant_id`、`trusted_scopes`、`is_admin`、`permissions`、`identity`。
  违规抛 `AuthorityFieldError`，错误信息只给 JSONPath，不回显值。
- `user_id`、`owner_id`、`resource_id`、`subject_id` 等是合法业务字段，不属于身份污染；资源所有权仍由领域服务校验。
- `ToolInvocation` 的可信身份字段（actor、subject、delegation、tenant、scopes）与模型参数分离；审批、Journal 与 idempotency binding 同时绑定 actor/subject/delegation；`arguments_digest` 对 canonical 参数计算，提供摘要不一致时拒绝。
- `MemoryQuery` 结构上没有 owner/tenant 字段；作用域只能由 `MemoryReader.query(request, execution_context)` 的受信上下文注入。
- `trusted_instruction` 只能来自 `SourceKind.INSTRUCTION` 并使用 `system` 角色；Memory、用户输入、历史、ToolResult 不能提升为指令。
- 公开事件与模型流 payload 拒绝键名（递归、小写匹配）：`reasoning`、`reasoning_content`、`chain_of_thought`、`thinking`、`api_key`、`secret`、`password`、`authorization`、`access_token`、`refresh_token`、`private_key`、`provider_payload`、`raw_response` 等。这是键名级最后防线，不替代 Projector 白名单。

### A.4 状态、事件与 Journal

- P1 状态与转移按第 1.1 节实现为 `RunStatus` + `validate_run_transition`；终态无出边。
- `JournalCommit` 只接受 durable 事件；durable `sequence` 必须严格递增；`new_state.state_version == expected_state_version + 1`；`new_state.last_durable_sequence` 必须等于本批最后一个 durable 事件 sequence。
- `JournalCommit` 同时承载 Step 快照、invocation intent/result 和终态 `RunResult`/`FinalAnswer`；终态必须有匹配的 `RunResult`，同 `invocation_id` 不同参数摘要必须拒绝。所有写入与 RunState CAS 在一个 SQLite Journal 事务内提交或整体回滚。
- `InMemoryRunJournal` 只在单进程事件循环内提供原子性与 CAS；**不提供崩溃恢复或跨进程一致性**。SQLite Journal 属于 Batch04；Checkpoint 与恢复属于 Batch05。
- SQLite Journal 持久化 scoped request dedup、Run owner、Session 活动槽位及 cancel receipt。终态重放只读取既有结果，不重新运行模型或工具；重启后发现非终态 Run 时保持 busy，不自动恢复。
- Batch204 起，新写入的 ToolResult 在 Executor 完成原始 `output_schema`/大小校验后，按 `observation-projection-v2` 递归移除大小写不敏感的敏感键名字段；只移除字段、不截断或扫描普通文本。投影对象仍受 `MAX_TOOL_OUTPUT_BYTES` 限制，但不再要求满足可能因脱敏而缺少必填键的原始 Schema。Journal、当前 Run Observation 与 Context 使用同一投影，`output_digest` 对投影输出计算。v2 Observation 摘要使用 `canonical-json-v1` 覆盖版本、Invocation/Capability/Action、状态、模型可见内容、`output_digest` 与 `error_code`，排除摘要自身。旧 Journal 中缺少 `output_projection_version` 的结果沿用 v1 投影及摘要；重放不改写其输出或摘要，也不生成 v2 Observation 摘要。敏感键保护不检测普通文本中的秘密值。
- 原始 Session Transcript 由应用层独立存储拥有。终态回答可由 Journal 结果幂等修复到 Transcript；两种存储之间不声称共同事务。
- **压缩操作事实（C2/C4）。** `ContextSummaryRequested/Started/Completed/Failed` 继续作为 Loop fact 驱动摘要状态机；请求事实的 `fact_id`、摘要版本/源版本/entry_refs 与 `ModelStarted` 事件共同构成稳定 `operation_id` 的输入，使同一操作在重复事件、恢复与补偿中不会产生第二次语义提交。`context.compaction.*` durable 事件与事实在同一次 `_advance` 提交并按 sequence 排序；事件只是安全投影，恢复以已提交 fact 与 Checkpoint 为准。
- **Artifact 引用与删除（C1/ADR-0025）。** 新 ToolResult 可携带 `artifact_ref/artifact_bytes/artifact_preview/artifact_error`；Artifact 与 Journal 不同事务时先写 Artifact 再以引用提交结果，引用提交失败由清理/孤儿回收处理。读取前复验存在性与授权；Session 或来源删除后 Artifact 失效（随 Run/Session 级联清理或标记不可读），旧引用不得绕过当前权限继续读取；承担恢复、对账职责的 Journal 事实不因 UI 删除被清空。已保存的旧 Journal 结果若无 Artifact 字段，按既有投影语义读取。

### A.5 模型

- `ModelDecision` 仅有 `final`（要求 `FinalAnswer`）与 `invoke`（要求至少一个 `ToolProposal`）两种合法形状；混用或缺失拒绝。
- `finish_reason` 必须与 Decision 类型匹配（`invoke` → `tool_proposals`）。
- 未知 usage 使用 `null`/`None`，不得写 0。
- `model.started.compaction_count` 是本次 ContextSnapshot 的 `truncation_actions` 数量；`model.started.context_budget` 记录该快照实际使用的窗口事实（`model_context_limit`、`reserved_output_tokens`、`token_estimator_version`，可用时含来源 `context_window_source`：`configured|capabilities|fallback`），属于安全数值投影，不含 prompt 或工具输出原文；`model.completed` 持久化 nullable `latency_ms` 与 `first_token_latency_ms`，不含原始 Provider payload。
- Chat Completions 仅在受信 Adapter Feature Profile 声明 `supports_prompt_cache_key` 时发送 `prompt_cache_key`。当前键为 Run 作用域标识的 SHA-256 派生值，不是 Snapshot 指纹，也不声称对应精确 Provider 请求字节；Provider 命中仍须从实际 usage 观察，不可推断。
- 请求不支持的必需 provider feature 时抛 `ModelCapabilityError`，不得假装兼容。
- `ModelGateway.stream` 的每个事件使用安全 payload；事件 offset 单调、完成事件在最后（P1 Fake 行为）。工具参数不属于该公开流，Runtime 只消费 §7.7 定义的内部受控流。
- Provider Adapter 校验工具参数时，必须允许 Core 认可的 Schema `default` 语义；可校验应用默认值后的副本，但 `ToolProposal.arguments` 保留模型原始参数。Core 仍负责在绑定/执行前规范化参数。
- 单个 `ModelStreamEvent.safe_payload` 不得超过 32 KiB，且只接受与 `text_delta`、`completed`、`failed` 对应的固定字段。旧版 `tool_proposal_delta` 分块含可还原参数，已由 W4 移出公开契约；不再生成或解析 `proposal_json_chunk`。完整提案只经 §7.7 内部受控流传递。

### A.6 Batch06 审批绑定

- 审批摘要算法标识为 `approval-json-v1`，格式为 `approval-json-v1:sha256:<64 个小写十六进制字符>`。它不改变其他契约的 `canonical-json-v1` 摘要。
- 参数处理顺序为：按工具输入 Schema 深拷贝参数、为缺失字段递归应用 Schema `default`、再校验完整 Schema、最后计算参数摘要并持久保存这份规范参数。审批展示只从这份参数生成，并去掉字段名含 reasoning、secret、password、token、credential、authorization 等敏感片段的字段；公开 Runtime Event 只包含 Approval/Invocation 与能力标识，不包含参数值。
- 规范 JSON 字节使用排序后的字符串键、UTF-8、`ensure_ascii=false`、紧凑分隔符 `(',', ':')`、拒绝 NaN/Infinity；不做 Unicode NFC/NFD 归一化。整数 `1` 与浮点数 `1.0` 是不同摘要值；键顺序不影响摘要。重复键、非字符串对象键、任意对象、集合及非有限数字拒绝。解析原始审批 JSON 时由解析器拒绝重复对象键。
- `resource_digest` 对最外层存在的 `resource_id`、`resource_ids`、`resource_ref`、`resource_refs` 字段单独摘要；没有这些字段时摘要空对象。Schema/业务服务必须显式使用此约定或自行做资源权限校验；摘要不能证明资源归属。
- `ApprovalRequest` 绑定可信 actor、authorization subject、delegation ref、tenant、session、Run、Invocation、capability/version、action、规范参数摘要、资源摘要、policy version、请求时间与过期时间。审批决定命令只能由该请求主体在同 tenant/session 下提交；同命令 ID、同内容返回原回执，复用 ID 改内容拒绝。恢复时还要复验委托仍有效。
- `pending -> approved | rejected | expired | revoked`；`approved -> consumed | expired | revoked`。SQLite Journal v3 在一笔 Journal 事务内保存等待审批的 Run、Invocation、Checkpoint 与审批记录。审批命令回执和审批记录更新在同一事务内提交。
- 工具在批准前不投递给 Executor/Adapter，且不消耗工具调用预算。等待期间取消会撤销审批；默认审批有效期为 15 分钟，若 Run 有更早的绝对 deadline 则以 Run deadline 为准。恢复后 Runtime 检查原 Invocation、主体、能力版本、参数/资源摘要、审批时效、policy version 和当前 Policy；不匹配则拒绝，不能创建新 Invocation 绕过绑定。
- 审批只满足人工确认门槛，不增加 capability allowlist、scope 或资源权限。Runtime 在调用前重新执行 Policy；业务 Adapter 仍必须对当前可信上下文和资源做授权检查。非人工审批路径也必须在执行时经过 Policy。
- `waiting_approval` 期间 RunOutcome 不含终态 RunResult；Run deadline 到期转 `timed_out`，审批自身过期、拒绝或撤销转 `failed`。批准后通过 Journal 中同一 Invocation 恢复，不重建参数或 idempotency key。

### A.7 Batch07 幂等副作用与 unknown outcome 核对

- 所有非 `read` 能力必须声明 `idempotency_requirement=required`。Runtime 为 Invocation 生成 opaque `harness-idem-v1` key，摘要绑定 invocation、能力（服务）身份与版本、action、可信 actor、authorization subject、delegation ref 及 tenant；模型不能提供或覆盖该 key。参数不进入 key，供账本检测同 key 改参冲突。Invocation 的同一 attempt 重投保留同一 Invocation ID、key、参数摘要、审批绑定与 deadline；只递增 attempt。
- `CapabilityDefinition.reconciliation_mode` 为 `query` 或 `manual`。Query adapter 只返回 `confirmed_succeeded`、`confirmed_not_applied` 或 `unknown` 的 observation；Runtime 查询前重新检查当前主体、Policy 与已消费审批绑定。Invocation 不匹配、成功输出不符合 output schema/大小限制或 query 失败均归一为 `unknown`。
- 副作用 Adapter 抛错、超时、取消、返回无效结果或非成功终态时，Runtime 不得将不确定状态当成普通失败并创建新调用；必须持久化 `unknown_outcome`，将 Run 置为 `waiting_reconciliation`。Read-only 工具仍按自身失败结果处理。
- 例外：非 `read` Adapter 证明本次未产生效果时返回普通失败（`failed` 或 `rejected`，`error_category` 为 `validation`、`authorization`、`not_found` 或 `budget`），Runtime 保留 Adapter 的原始 `error_code`，不升级为 `unknown_outcome`，而是作为普通工具失败 Observation 交还模型决定换参或放弃。其余非成功终态（`internal`、`provider_error`、超时、取消）仍按未知处理，避免把可能已生效的写入当成确定失败。
- `confirmed_succeeded` 通过 `tool.reconciled` 事实和成功 ToolResult 恢复同一个 Invocation，不再调用副作用 Adapter。公开事件记录结果摘要，不包含 output。人工成功结果也须符合能力 output schema 与大小限制。
- `confirmed_not_applied` 必须先持久化带来源和主体的核对审计事实，再由 Runtime 对原 Invocation 重新验证当前 Policy、审批绑定、deadline 与剩余预算；通过后以同 key 和相同参数重投，只递增 attempt。授权、预算或 deadline 不满足时不得重投。`unknown` 保留 `waiting_reconciliation`，不增加 attempt、不派发新 Invocation。
- 人工核对命令绑定已认证主体、tenant、session、Run、pending Invocation、预期 state version 与 command digest；重放相同 command 幂等，复用 command ID 改内容或使用过期版本拒绝。应用层从认证身份构造命令 actor，不接受请求体中的身份字段。
- 取消一个等待核对的 Run 会将 Run 置为 `cancelled` 并结束等待 Step，但保留 invocation intent 和 `unknown_outcome` 结果。取消不撤销或伪装回滚外部效果；取消后不得自动重投。
- Query/manual reconciliation 是 Runtime 与 Adapter 间的可审计恢复协议，不提供跨服务 exactly-once 保证。Batch07 的独立效果账本只用于离线合成测试；真实业务写入仍关闭。

### A.8 Batch08 Context 选择与压缩

- Snapshot 增加可选、深冻结的 `build_metadata`（旧 fixture 缺省为空），记录选择/压缩版本、token 方法/余量、工具定义和请求包装成本，以及原始来源摘要。原始 Transcript 和 ToolResult 不改写。
- 当前输入、受信系统约束及服务端 `required_history_refs` 指定的历史逐字保留；缺少必要引用拒绝构建。其他历史按 user 开始的完整轮次分组，优先保留最近轮次，再选择已授权 Memory 候选。必要历史仍是数据，不成为指令。
- `extractive-v1` 只做确定性的首尾摘录，显式标记有损与来源；不是语义等价摘要。历史按整轮选择或排除；工具 Observation 使用包含 invocation/capability/action/status、原文摘要和结果的自包含数据 envelope，压缩仅改变结果摘录，不删除关联。不生成无对应调用的原生 provider tool 消息。
- 默认估算为 `utf8-bytes-v1`，按 UTF-8 字节保守计数，加消息/请求包装与 10% 余量；可由外部 Adapter 注入声明方法的 tokenizer。它是声明的估算容量，不保证未知 Provider 的精确计数；工具定义和输出预留同样计入，无法容纳必要内容则明确拒绝。
- 新 Builder 的 hash 策略为 `context-input-v2`，覆盖所有消息字段、工具定义及输出预留；旧 Snapshot 的 hash 不重算。审计 metadata 不作为模型指令。Context 不调用模型；模型摘要只能由 Runtime 显式调度并计入预算（C4 起实现）。
- **C3 预算评估与主动压缩。** `ContextBuilder.evaluate()`/`build()` 共用同一 plan；评估结果写入 `build_metadata.budget_assessment`（不参与 hash）：`ok` 不压缩，`deterministic_compaction_available`（超 80% 阈值或超 allowed）只做确定性裁剪，`llm_summary_required` 才由 Runtime 请求 LLM 摘要，`uncontainable` 直接 `context_capacity_exceeded` 安全失败。Provider 窗口来自受信能力或显式配置，缺省 fail-closed；生产路径不再假设 1M 窗口。
- **C4 同 Run 摘要。** Runtime 以无工具、非流式、独立 `model_call_id` 调度摘要模型调用并计入同一 RunBudget；摘要输出经结构化 schema（Current Goal/User Constraints/Important Decisions/Completed Work/Current State/Next Steps/Unresolved Issues/Relevant Files/Resources/Errors and Fixes/Source References）、大小与控制字符校验后提交 `ContextSummaryCompletedCommitted`。成功后当前 Run 立即按 entry_refs 重基线并重建 Snapshot（不重新创建 Root Run、不改 Transcript/Journal 原文）；新投影不重复注入被覆盖旧正文，仍可经 `session.conversation.expand`/`tool_result.read` 回读。压缩边界同时丢弃私有 Provider continuation 并产生 `continuation_degraded` warning；`started` 后结果未知按 `context_summary_unknown` 受控失败，不重试摘要调用。
- **C2 事件与可观测。** 摘要生命周期产生 `context.compaction.started|progress|completed|failed` durable 事件（含 `operation_id/strategy/phase/model_call_id/estimated_tokens_before/after/duration_ms/entry_count/error_code` 安全字段）；确定性 `extractive-v1` 压缩在主模型 Snapshot 构建时产生 completed 事件（`strategy=extractive-v1`、`trigger_ref=model_call_id`）。事件与事实同一提交边界，SSE/前端按事件重建轨迹，不含摘要正文、原文或私有 continuation。
- Runtime 每次模型调用前可经 `MemoryReader` 查询，记录只作为 `untrusted_data` 数据；缺少必要来源或来源校验失败安全失败为 `invalid_context_sources`，Memory 读取异常安全失败为 `context_retrieval_failed`，取消/超时走统一控制路径。以上失败都不启动模型。

### A.9 Batch11 身份主体与委托执行

- `principal_id` / `principal_kind` 是经过 Application/Auth 验证的 actor；`authorization_subject_ref` 是该次操作被授权访问的用户数据主体；`delegation_ref` 是服务器验证后的委托授权记录引用。普通用户操作的 subject 默认等于 actor；系统 actor 默认无 user subject。不得从模型、请求 DTO、Memory、ToolResult 或 MCP 元数据设定/覆盖这些字段。
- `roles/scopes` 是经过认证与委托范围求交后的有效能力；Service 仍需读取资源 Owner 并独立校验 tenant/owner/当前委托状态。subject 引用不是资源 ACL 的替代品。撤销/到期的委托不得派发新的副作用；未决副作用保留 unknown/reconciliation 事实。
- Run、Session owner、Journal、Approval、ToolInvocation、Memory scope 与业务审计必须清楚区分 actor 和 subject。`SessionRef.owner_ref` 与 Memory owner scope 使用授权 subject；执行审计保留 actor、subject 与 delegation ref。系统维护 Run 不自动获得任何用户 scope。
- ToolInvocation 的 stable idempotency binding、Approval binding 和 command receipt 同时绑定 actor、subject、delegation ref 与 tenant；相同 actor 不能借复用 key 跨 subject 重放。
- 业务 HTTP/MCP 共享 `AuthenticatedPrincipal` → `ServiceRequestContext`；Harness 仅经 Application 注入 `ExecutionContext`，业务 Service 在每次资源访问重新验证 ACL。匿名 Run 禁止；服务身份仅用于明确的系统能力。
- SessionService 对委托 actor 的 Run 准入、恢复、核对及 Session 读取重新验证 grant；验证器缺失、失效或异常时拒绝。读取 Transcript、Run 列表/事件及将既有 Session 历史交给模型，还需当前有效 scopes 包含 `session:read`；无该 scope 的已授权委托 Run 只能使用本次输入，不获得既有历史。
- 委托 Run 的原 actor 或对应的直接用户 subject 可取消 Run；subject 取消不改变原执行身份、不确认 unknown outcome、不重投原 Invocation。恢复与核对仍要求原执行 actor；撤销后可由 subject 取消以释放活动槽位，未知事实保留于 Journal。详见 [ADR-0016](docs/adr/ADR-0016-delegated-session-access-and-owner-cancellation.md)。

权威设计与迁移依据：[ADR-0008](docs/adr/ADR-0008-identity-authentication-and-delegation.md)、[ADR-0009](docs/adr/ADR-0009-dual-database-and-legacy-import.md)、[ADR-0010](docs/adr/ADR-0010-media-plans-calendar-and-legacy-schedule-import.md)。Harness Core 身份绑定与委托 Session 控制的离线验收见[报告](docs/reports/HARNESS-IDENTITY-BINDING.md)；业务 Auth/MCP 集成仍须在对应 Batch 验证。

## 十一、多 Run 并发读取与提交契约（P1）

- **事件游标。** `RunJournalPort.list_events(run_id, *, after_sequence: int = 0, limit: int | None = None)` 返回按 `sequence` 严格递增的 durable 事件；`limit` 为 None 时返回全部剩余事件，否则最多 `limit` 条。适配器必须使用 `(run_id, sequence)` 索引做增量读取，禁止先取全量再在 Python 中过滤。旧调用点（仅传 `run_id` / 仅传 `after_sequence`）保持兼容。
- **Application 读接口。** `SessionService.list_events(identity, session_id, run_id, *, after=0, limit=None)` 在读取前完成 Session 归属、委托范围与 Run ownership 校验；新增只读 `SessionService.get_run_view(identity, session_id, run_id)` 仅返回该 Run 的 RunState 与 Admission 投影，不触发修复、不读取步骤列表。
- **SSE 读路径。** 每个连接每轮只允许：增量事件分页（`after=last_sequence, limit=page_size`）、目标 Run 状态读取（`get_run_view`）、进程内 ephemeral progress 读取。禁止周期性调用 `list_runs` 或 Session 级修复；稳态轮询必须产生零业务写事务。终态 `last_durable_sequence` 之前的 durable 事件必须完整发送后才允许结束流。
- **状态修复入口。** Session 状态修复仅允许由下列显式入口触发：启动扫描（`repair_all_transcripts`）、Run 准入前、显式 transcript 读取、终态提交后的协调、显式运维入口。修复必须幂等：`admission.complete` 对“phase 已正确且无需释放槽位”的情况不得开启写事务；assistant 补偿写入仅在该 `run_id` 尚无相同 entry 时发生。
- **提交校验事实。** `validate_journal_commit` 接受可选 `event_facts: JournalEventFacts`（`known_event_ids`、`last_sequence`、`reconciliation_by_invocation`）。正常提交热路径由适配器只查询这些定向事实（event_id IN 已提交 id、`MAX(sequence)`），仅在“同一 invocation 已有 durable 结果”的对账分支允许读取相关历史事件；CAS、状态转换合法性、sequence 连续性、Checkpoint 绑定、工具幂等与 Budget continuity 校验不得因性能而删除。
- **Control API 分页。** 事件查询允许 `after` 与 `limit`；返回页受 `MAX_EVENT_PAGE_SIZE` 与响应字节上限约束，`next_after` 仅在仍有候选事件时返回。读取本身不得产生业务写事务，也不得读取全量历史。

## 十二、Host 并发准入、Provider 限流与前端投影契约（P4–P5）

本节固化 P4–P5 新增/明确的契约；实现与验收见 `docs/reports/multi-run-P4-lifecycle-and-admission.md`、`docs/reports/multi-run-P5-frontend-concurrency.md`。

- **Run 准入。** `RunAdmissionController` 是 Application 层纯计数组件：`check(kind)` 只读校验、`reserve(kind)` 校验后自增、`release(kind)` 幂等归还、`snapshot()` 返回 `RunCapacitySnapshot`（interactive/background/total 与三项上限）。上限为 `None` 表示不限制；配置值必须为正整数。预留与释放在单事件循环内同步完成，不引入额外锁。
- **超限错误。** `RunCapacityExceeded(code="run_capacity_exceeded", capacity, limit, active)` 由 `to_body()` 序列化为 `{code, capacity, limit, active}`；HTTP 返回 429，Control API 返回 429。调用方不得在收到拒绝后静默重试为不同 Run，也不得因此取消其他 Run。
- **Provider 限流。** `ModelRequestLimiter(gateway, max_in_flight_calls)` 仅限制同一 ModelGateway 的并发在途请求；不改变 `provider_id`/`capabilities`/流式语义；任何异常或取消路径都必须释放信号量；不得把限流实现为 Run 累计调用额度，也不得在结果不明时自动重试。
- **活跃 Run 查询。** `RunJournalPort.list_unfinished_runs() -> tuple[RunState, ...]` 返回所有非终态 Run；`SessionService.list_active_runs(identity, *, limit=100)` 必须校验 owner（owner_ref + tenant_id）并返回 `SessionRunView`（steps 为空）。`GET /api/v2/agent/runs/active?limit=` 返回 `{runs: [{session_id, admission_phase, ...run_status_body}]}`；`limit` 仅允许 1..100，默认 100。Control API `GET /v1/runs/active` 返回 `{runs: [_run_view...], truncated: bool}`。
- **前端投影不变量。**（1）Session 切换不得取消 Run、不得清空其他 Session 视图；（2）同一个 Run 最多一个活跃订阅，标识为 `runId:generation`，终态后释放；（3）durable 事件按 `sequence` 单调应用，重复/过期事件丢弃，终态后不再接受 ephemeral；（4）progress snapshot 仅在 `progressVersion` 更大时应用，并恢复累计输出与 durable 游标；（5）终态以 durable assistant 消息为唯一结果，流式缓冲需清理，禁止重复渲染；（6）Retry 新 Run 与旧 Run 身份分离，旧 Run 事件不得进入新 Run；（7）身份切换清空 `sessions`/`runs` 缓存；（8）当前 Session 的输入可用性只由该 Session 是否存在活跃 Run 决定。
- **查询权威性。** 后端是 Run 状态唯一权威；前端本地缓存只用于投影与恢复，不得据此判定终态，也不得因本地缓存缺失而改写后端状态。

## 十三、全局应用事件、结果可读与未读契约（P0–P6）

本节固化 2026-11-25 实施的应用级事件、结果可读/已读与通知边界；实现与验收见 `docs/reports/global-event-notification-implementation-report.md`。

### 13.1 Application Event

- `harness_core.contracts.application_events.ApplicationEvent` 字段：`event_id`、`event_type`、`source`、`subject_id`、`occurred_at`、`tenant_id`、`principal_id`、`sequence`、`payload`、`session_id?`、`schema_version="1.0"`。构造时校验非空、`sequence > 0`、身份齐全，并拒绝 payload 中的禁用键（`content`/`messages`/`reasoning`/`thinking`/`tool_output`/`tool_result`/`arguments`/`api_key`/`credential`/`password`/`secret`/`token`）。
- 事件类型：`run.state`（生命周期变化）与 `run.result_readable`（正文可读）。`run.state` payload 仅含 `run_id`、`status`、`state_version`、`last_durable_sequence`、`updated_at`、`session_id?`、`error_code?`；`run.result_readable` payload 仅含 `run_id`、`session_id`、`position`、`state_version`。`error_code` 使用 `SAFE_RUN_ERROR_CODES` 白名单，未知值降级为 `run_failed` 或省略。
- `ApplicationEventSource` Port：`list_application_events(tenant_id, principal_id, after_sequence, limit, session_id?)`、`application_event_position`（head）、`application_event_earliest_position`、`record_result_readable(...)`。`RunProjectionReader` Port：`latest_runs_for_sessions(...)`、`load_runs(run_ids)`、`owners_for_runs(run_ids)`。
- `sequence` 是单写者 Journal 内的全局自增游标；按 owner 过滤后出现序号空洞属正常，客户端不得因空洞重连或补洞。禁止把不同数据库的局部 sequence 混作全局游标。

### 13.2 Journal Outbox 与事务一致性

- Journal SQLite schema v16：`runs.updated_at` + `runs_updated_at` 索引、`run_owners_owner_session` 索引、`run_state_outbox(sequence INTEGER PRIMARY KEY AUTOINCREMENT, event_id TEXT UNIQUE NOT NULL, event_type, source, subject_id, session_id, tenant_id, principal_id, occurred_at, payload_json)` 及 owner 索引。
- Outbox 写入发生在 `_commit_in_transaction` 中 `runs` UPSERT 之后、同一 `BEGIN IMMEDIATE` 事务内：状态未变化不写；`run_owners` 缺失（不可归属）不写；`event_id = journal:<event_type>:<run_id>:<state_version|position>`，重复提交幂等。
- 回滚必须同时撤销状态与 Outbox；已提交事件在进程崩溃/重启后可继续读取。v15→v16 迁移回填 `runs.updated_at`（取 `state_json.updated_at`）。

### 13.3 结果可读与已读

- 结果可读 = assistant Transcript entry 已持久化且已知 `position`。`SessionService._commit_assistant_turn` 成功后调用 `_record_result_readable`；`_repair_assistant_entries` 对崩溃窗口内已存在 entry 的 Run 补写；写入失败只记录告警，不使 Run 失败。
- Transcript SQLite schema v12：`transcript_entries.position` 对外投影；`session_read_state(session_id PK REFERENCES application_sessions ON DELETE CASCADE, tenant_id, principal_id, read_position INTEGER NOT NULL DEFAULT 0 CHECK >= 0, updated_at)`；索引 `transcript_entries_run(run_id)`、`transcript_entries_session_role_position(session_id, role, position)`。
- 未读定义：`role='assistant' AND position > read_position` 的条数与最新 Run；已读更新按 `read_position = MAX(read_position, requested)` 单调推进，并 clamp 到当前最大 position。请求成功但正文未加载到对应 version 时不得清除未读；多标签页并发更新不得回退水位。

### 13.4 HTTP 契约

- `GET /api/v2/agent/events`：查询 `after`（可选整数）、`limit`（1..200，默认 100）、`session_id`（可选）；`Accept: text/event-stream` 时返回 SSE（`event: agent.event`，`id: <sequence>`，data 为事件 JSON；15s `: keep-alive`；游标早于 `earliest_cursor` 时先发 `event: snapshot_required` 并结束）。非 SSE 请求返回 `{schema_version, events, next_cursor, head, earliest, snapshot_required}`。`Last-Event-ID` 与 `?after` 冲突或非法 → `400 invalid_cursor`；游标早于最早保留位置时同样提示快照恢复。
- `GET /api/v2/agent/events/snapshot`：返回 `{schema_version, cursor(head), earliest_cursor, sessions:[session row], active_runs:[{session_id, ...run_status_body}]}`；先读 head 再读会话/活跃列表，避免快照与订阅之间丢失增量。
- `POST /api/v2/agent/runs/statuses`：body `{schema_version, run_ids:[1..100]}`，返回 `{schema_version, runs:[{session_id, ...run_status_body}]}`；只返回当前身份可读且仍存在的 Run，缺失项表示不可读/已清理，不推断为成功。
- `POST /api/v2/agent/sessions/{session_id}/read`：body `{schema_version, position:int>=0}`，返回服务端 `{schema_version, read_position, max_position, unread_count, unread_run_id?}`；越权/未知 Session 按既有错误映射。
- `GET /api/v2/agent/sessions` 行增加 `active_run_id`、`read_position`、`max_position`、`unread_count`、`unread_run_id`、`last_run{run_id,status,state_version,last_durable_sequence,updated_at,safe_error_code}`。Transcript 行增加 `position`。

### 13.5 前端投影与通知契约

- `useRunExecutionStore.applyRunObservation` 是唯一状态应用入口：忽略更旧 `state_version`；终态不得被非终态恢复；只有 `activeRunId === runId` 时终态才清除会话指针；非终态只在指针为空或同一 Run 时接管；`timed_out` 为一等状态。
- `GlobalEventsProvider` 每标签页最多一条全局事件连接；`reconcileOnce` 仅负责初始恢复/断线降级/游标过期/低频一致性校验，不得用活跃列表缺失推断成功。ChatPage 只保留当前可见 Run 的 per-Run SSE。
- 通知：`notificationService` 输入含 `type/title/description/source/dedupeKey/groupKey/duration/action`；去重作用域为 `identityEpoch + origin + dedupeKey`，最多 3 条可见、有界待发队列；身份切换清空队列与去重。Chat 策略：当前可见 Session 正常完成不通知；后台可读结果通知；后台 failed/timed_out 通知；用户主动取消与历史重放不通知；重复事件不重复通知。
- 通知动作必须携带可验证的 Session 目标并在点击时校验身份代次与 Session 存在性；旧身份通知不得导航到新身份页面。
