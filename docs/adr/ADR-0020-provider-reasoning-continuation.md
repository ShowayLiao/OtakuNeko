# ADR-0020：Provider 无关 Reasoning 与私有续接状态

- **日期：** 2026-11-20
- **状态：** Accepted（本批实现；DeepSeek Chat Completions 已实测，其他 Provider 仅保留扩展边界）
- **依据：** 用户任务要求为 Harness 完整支持 DeepSeek Thinking Mode 多轮/工具/流式，并把 Reasoning 纳入通用 Model Gateway；用户补充设计契约（Provider 无关通用能力 + Provider 专属不透明续接，禁止只做 `reasoning_content`，禁止关闭思考模式的临时修复）
- **修订范围：** 细化 [ADR-0001](ADR-0001.md) D02/D04/D09/D12/D13；沿用 [ADR-0002](ADR-0002-transactional-journal.md) 的 Journal-first/单一事务边界；不改变 Runtime/Loop 权责
- **有效契约：** [CONTRACTS.md](../../CONTRACTS.md) §1.3、§2.1、§7.7、§7.13；[ARCHITECTURE.md](../../ARCHITECTURE.md) 规则 10 与 §七

## 背景

部分 Provider（当前为 DeepSeek）默认开启思考模式，并要求在后续请求中回传此前 assistant 消息的完整推理内容；带 `tools` 时缺失会被 Provider 拒绝（HTTP 400），未带工具但产生过推理的历史轮次同样需要回传。这使“模型可见历史”不再只是普通文本：还包含 Provider 私有、不可公开、与具体协议版本绑定的续接数据。

现有 Harness 的 Model Gateway 契约只描述最终输出与工具提案；Adapter 在非流式路径丢弃 `message.content`/`reasoning_content`，流式路径只读取 `delta.content`/`refusal`/`tool_calls`，Context 只渲染 `role/content/trust/source`，Transcript 只保存最终可见文本。直接用临时修复关闭思考模式会牺牲产品能力，也会让通用 Gateway 继续无法表达真实 Provider 协议。

## 决策

1. **四类数据分离。** 模型最终输出（`FinalAnswer`）、工具调用（`ToolProposal`）、Provider 私有续接（`ProviderContinuation`）、面向用户的公开推理摘要分别建模。本批实现前三类，公开摘要只保留 `ReasoningCapabilities.supports_public_reasoning_summary` 能力位，不实现、不从私有 CoT 投影。
2. **通用意图 + 能力声明。** `ReasoningConfig(mode=auto|enabled|disabled, effort?)` 表达宿主意图；`ReasoningCapabilities` 由 Adapter 根据真实 API/模型声明支持模式、默认模式、effort 集合、是否需要带工具续接以及续接协议标识。Runtime 只做可验证的映射：`enabled` 不支持即失败，`auto` 不支持即降级为 `disabled`；Adapter 不得把 `auto` 解释成强制关闭。
3. **不透明续接。** `ProviderContinuation(ref, provider_id, protocol, payload, tool_call_ids, payload_digest)` 的 `payload` 只由 Adapter 解释；Core 只校验结构、大小、Provider/协议归属和摘要。`ModelRequest.continuations`、`ModelResponse.provider_continuation` 是私有字段，不进入 `to_dict()`、事件、Trace 或 Eval。
4. **`continuation_ref` 作为绑定身份。** `ContextMessage`/`ContextBlock` 新增可选的 `assistant_tool_calls`、`tool_call_id`、`continuation_ref`，默认序列化与 hash 字节不变；出现原生 exchange 时 hash 升为 `context-input-v4/v5`。Builder 用 `protocol_exchange` 渲染 provider 原生 assistant/tool 历史，只允许压缩 tool body，不允许压缩 assistant 身份块；配对非法时拒绝构造。
5. **Journal-first 原子持久化。** 新建 run-scoped SQLite 表 `provider_continuations`（schema v10），经 `JournalCommit.provider_continuation` 与 `MODEL_COMPLETED` durable 事件/状态/Checkpoint 在既有单一 `BEGIN IMMEDIATE` 事务内提交；每 Run 只保留最新一条，随 Run 级联删除。`accept_fact` 与状态提交之间的崩溃窗口由私有 fact `_evidence` 中的完整响应与续接记录重放覆盖。模型结果未知或流中途失败不写入部分续接。
6. **跨 Run 历史恢复。** 应用层从 Journal 读取每个已提交 assistant 条目的最新续接，并按 Transcript `entry_id` 重绑 `continuation_ref`；Runtime 在 `history` continuation 目录与当前 Run 目录合并后过滤协议兼容项。缺失、不兼容或跨 Provider/模型切换时，把对应 assistant 历史降级为普通 `untrusted_data` 语义消息（合法新续接段），在 Snapshot `warnings` 记录 `continuation_degraded`，绝不伪造 CoT、签名或缺失字段。
7. **Context 成本显式化。** 续接字节计入 Snapshot 输入 token 估算、预算和 `build_metadata.continuation_tokens`；Compaction 只压缩可见语义，不得把私有 Reasoning 当普通摘要材料，也不得因普通裁剪静默丢弃仍被协议需要的原生身份/续接绑定。
8. **错误分类与诊断。** Adapter 区分 HTTP/认证/参数或历史协议错误/SSE 传输解析错误/工具调用结构错误/Reasoning 续接不完整/响应提前中断，使用 §7.7 安全码；只记录状态码、响应长度、异常类别等安全字段，不记录 API Key、完整请求正文或原始推理内容。
9. **非思考与旧路径兼容。** 有效模式为 `disabled`、无原生 exchange 或旧会话无续接数据时保持既有 observation 渲染与行为；公开事件仍禁止 reasoning 字段；非思考模式回归测试必须通过。

## 备选方案

- **关闭 DeepSeek 思考模式：** 与产品目标冲突，且掩盖真实多轮协议问题，拒绝。
- **把 `reasoning_content` 作为通用字段：** 绑定单一厂商、污染 Core 语义并违反现有事件/Checkpoint 安全白名单，拒绝。
- **把续接状态放入 Transcript / Checkpoint / LoopState / 公共事件：** 会进入用户可见历史、恢复快照或观测 sink，扩大泄漏面并受 512 KiB 限制，拒绝。
- **用空字符串伪造缺失推理：** 社区方案不可依赖且违反“不得伪造缺失数据”，拒绝；只允许合法降级。
- **跨 Provider 复用原始推理：** 协议不兼容且安全边界不清，拒绝。

## 验证要求与状态

### 2026-11-21 续接目标绑定补充

`ProviderContinuation.provider_id` 在续接校验中表示不透明的目标身份，而不只是厂商名。Chat Completions Adapter 以 provider id、规范化 endpoint 和 model 的 SHA-256 生成该值；原始 endpoint 不进入续接身份字段。Runtime 仍独立校验协议和有效思考模式。旧库仅存 provider id 的续接无法匹配新目标身份时，按上文规则降级为普通历史，不重放旧续接。

已应用 `loop_facts` 中 `model_response` evidence 的清理仍待后续 Contract/ADR 与 Journal schema 迁移；在保持事实 digest、幂等重放与旧库读取语义前，不得直接删除事实字段。

离线必须覆盖任务要求的多轮、工具、流式、断流、崩溃恢复、Compaction、模式切换、旧会话与非思考回归；真实 Provider 测试由 `HARNESS_LIVE_MODEL_TESTS=1` 显式启用。实现结果与命令/退出码见 `docs/reports/Reasoning-Thinking-Mode.md`。本 ADR 接受的范围仅限 DeepSeek Chat Completions 的真实闭环；OpenAI Responses、Claude Thinking blocks、Gemini Thought signatures 只由模拟续接结构的合同测试证明抽象可承载，不得据此声称兼容。
