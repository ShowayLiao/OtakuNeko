# ADR-0021：AskUser 结构化交互与 Run 暂停恢复

- **日期**：2026-11-21
- **状态**：Proposed（提案；实现与验证状态见 `docs/reports/Batch14-F4-AskUser.md`，当前为 NOT RUN，待评审与验收）
- **依据**：Batch14 F4 任务约定；`docs/superpowers/plans/2026-11-20-ask-user.md`；`CONTRACTS.md §1.4/§1.5/§1.6/§1.7`；`ARCHITECTURE.md`（Runtime 独占 Run 状态、Journal 持久化、SSE 安全投影）
- **修订范围**：`CONTRACTS.md` 新增 §1.7，扩展 Execution 协议的 EffectClass、Approval、Run 状态机、Checkpoint、Journal 事务、Event 与 HTTP 投影；不改变既有 Run 语义。
- **有效契约**：`CONTRACTS.md §1.7`；本 ADR 与 `ADR-0002`（Journal 事务与恢复边界）共同约束 AskUser 持久化。

## 背景

浏览器 Agent 在对话中需要向用户确认目标、偏好或可选范围。若把问题当作普通 assistant 文本、把答案当作新的 user message，会有三个问题：原 Run 的 invocation、pending 状态与预算上下文丢失，答案只能开启新 Run；无法证明某个答案对应哪个问题、哪个 Run；前端无法把“对话文本”和“对结构化问题的回答”安全区分。

同时，该交互必须满足 Harness 既有不变量：Run 权威状态只由 Runtime 转换；问题与答案必须可跨进程恢复；答案提交必须幂等且不能由模型输出或前端请求伪造身份；模型凭据不得进入 Journal、SSE、Trace 或日志。问题也不能无限挂起 Run，因此需要 TTL 与终态。

## 决策

1. **新增 `EffectClass.INTERACTION`。** 只有内建 `ask_user`（`ask_user@1.0.0`，permission `session:ask_user`）可声明 `interaction`。Executor 拒绝任何非内建 `interaction` 定义（`interaction_capability_not_permitted`），且 `INTERACTION` 永不调用外部 `ToolExecutionPort`（返回 `interaction_requires_runtime`），实际由 Runtime 执行。审批分类对 `INTERACTION` 恒为不需人工审批，因为问题挂起本身就是用户决策点；此豁免不改变其它 effect class 的审批规则。
2. **问题是一等 durable 实体。** `AskUserQuestion` 绑定 `question_id/run_id/invocation_id/principal/tenant/session` 与 `requested_at/expires_at`；状态为 `pending|answered|cancelled|expired`，只允许 `pending→answered|cancelled|expired`，resolved 为终态。choice 问题有 2..6 个唯一 label 的选项，`option_id` 由 Runtime 分配；text 问题不带选项。回执 `UserInputCommandReceipt` 只记录命令、Run、问题与状态。
3. **Run 增加暂停态。** 新增 `RunStatus.WAITING_INPUT`、`RunState.pending_question_ref`（RunState schema `1.2`）与 `StepKind.USER_INPUT`；`pending_question_ref` 与 `waiting_input` 互为必要条件。只允许 `RUNNING→WAITING_INPUT` 与 `WAITING_INPUT→{RECOVERING,CANCELLED,FAILED,TIMED_OUT}`，`RunCheckpoint.pending_question_ref` 必须与 RunState 一致。
4. **TTL 与终态由 Runtime 提交。** 问题 `expires_at = min(创建时刻+10 分钟, Run deadline)`，不可延长。到期与取消不在答案提交路径上，而由 Runtime 以终态 Journal 事务提交：取消为 `CANCELLED`/`cancelled`，过期或 deadline 为 `TIMED_OUT`/`question_expired`；Run 截止时间不因等待而延长。
5. **答案通过受信命令接纳。** 应用层构造 `SubmitUserInputCommand` 并校验 actor 为 `user`、`authorization_subject_ref` 绑定、tenant/session/run/question 匹配、`expected_state_version` 与 TTL。接纳成功后问题变 `ANSWERED`，对应 invocation 产出 succeeded `ToolResult`（observation 为 `{kind:"choice",option_id}` 或 `{kind:"text",text}`），Run 进入 `RECOVERING`；应用层随后用新的浏览器模型凭据调用 `resume` 续跑同一 Run。
6. **单 Journal CAS 事务。** `JournalCommit` 新增 `question` 与 `user_input_receipt`；`commit_user_input(commit, fact)` 在同一事务中提交 answered question、回执、succeeded invocation result、清除 pending question 的 `RECOVERING` RunState、匹配 Checkpoint，并接纳 `ToolResultCommitted` loop fact。相同 `command_id` + digest 重放返回已存回执；同 key 异内容或问题已由其它命令完成返回 `409 conflict`。SQLite Journal schema 升至 v11，新增 `questions` 与 `user_input_command_receipts` 表；旧版本经迁移读取，未知版本拒绝启动。
7. **安全投影与 HTTP 合约。** 新增 durable 事件 `user_input.requested`/`user_input.answered`，payload 只含 question/invocation 引用与 kind/status，不含答案正文。`GET run status` 在 `waiting_input` 时返回 `pending_question={question_id,kind,question,options:[{option_id,label}],expires_at}` 安全投影。答案路由为 `POST /api/v2/agent/sessions/{session_id}/runs/{run_id}/questions/{question_id}/answer`，body 恰为 `{schema_version,command_id,expected_state_version,answer,model}`，`Idempotency-Key` 必须等于 `command_id`，`X-Model-Credential` 仅由同源代理在该精确路由转发；成功返回 Run 状态投影加 `receipt`。跨 Session/Run/问题引用为 404 `not_found`，版本/幂等/过期冲突为 409 `conflict`，缺失凭据为 401 `authentication_required`。
8. **前端恢复体验。** `AskUserCard` 位于 composer 上方，支持键盘选择/输入、草稿保留；问题挂起期间暂停普通发送、保留停止 Run。刷新后从 Run 状态的安全投影重建卡片，答案提交成功后等待 Run 重新进入 `recovering/running`，不本地伪造状态。已答问答在提交成功后作为一条 user Transcript entry 写入会话历史（`entry_id` 为 `{run_id}:answer:{question_id}`，内容含问题与回答），使取消后"继续"的新 Run 入场历史与刷新后的 transcript 都能保留该问答；同一 Run 内仍只以 tool observation 续跑，不重复注入。

## 备选方案

- **复用审批机制（`waiting_approval`）承载问题。** 拒绝：approval 只表达 approve/reject/revoke，无法承载 choice/text 与答案回执；把用户问答混入审批审计会破坏两者的状态与安全语义。
- **用普通 assistant 文本提问、新 user message 回答。** 拒绝：丢失 invocation/pending 上下文与预算；答案无法幂等绑定到问题；无法安全恢复。
- **仅在内存保存 pending question。** 拒绝：进程重启即丢失，无法满足 durable Journal 恢复；也会让 Run 处于无法解释的悬挂态。
- **问题表独立事务、答案与 Run 恢复分两次提交。** 拒绝：存在“答案已存但 Loop 不可见”或“Run 已恢复但答案未提交”的窗口，必须单事务提交并接纳 loop fact。
- **把 `INTERACTION` 当外部工具交给 `ToolExecutionPort`。** 拒绝：外部 port 无法暂停 Run 或修改 Run 状态，且会绕过 Runtime 状态机与审批豁免约束。
- **TTL 仅依赖 Run deadline 或无限等待。** 拒绝：会导致 Run 长时间被占用；10 分钟上限是产品约束，Run deadline 仍是硬上限。

## 安全不变量

- 答案命令必须由服务端构造并携带可信 `ExecutionContext`；模型输出、前端 body 和 ToolResult 都不能授予身份或权限。
- 跨 session/run/question 引用统一 404，避免资源存在性泄漏；版本/幂等/过期冲突统一 409。
- 模型凭据只经 `X-Model-Credential` 在 answer 精确路由转发，不写入 Journal、回执、SSE、Trace、日志或错误体。
- `pending_question` 投影排除 principal/tenant/session/invocation 等内部字段；SSE 只投影引用与 kind/status。
- replay 使用完整 command digest 绑定内容，重复提交返回已存 receipt，不重复执行；问题 resolved 后不可再次 answered。
- 恢复同时校验 question、invocation、Checkpoint、RunState 与 state_version；answered 但 Run 仍等待视为不一致，拒绝静默重放。
- 不宣称 exactly-once：Journal 单事务只覆盖事实提交；接纳答案与后续 resume/模型调用之间仍可能崩溃，依赖幂等与状态恢复。

## 版本与兼容

- RunState schema `1.2`（`pending_question_ref` 可选；未使用时 1.0/1.1 序列化不变）；Checkpoint 增加可选 `pending_question_ref`；Journal SQLite schema v11（由 0..10 迁移）。
- HTTP 请求/响应 `schema_version` 保持 `"1.0"`，新增字段（`pending_question`、`receipt`）均为可选，旧客户端可忽略；既有 Run 状态与 resume 语义不变。
- `frontend-protocol/1.0` 向后兼容增量：答案路由是新增路由，旧路由与旧错误码不变；Next 代理 allowlist 需精确加入新路径，仍拒绝其它路径携带凭据。
- 非 AskUser Run 的状态、Journal 与事件序列不变。

## 验证要求与状态

- 计划命令见 `docs/superpowers/plans/2026-11-20-ask-user.md §5` 及 `docs/reports/Batch14-F4-AskUser.md`；**当前全部 NOT RUN**，由 integrator 在实现落齐后执行并回填实际命令/退出码/结果。
- 最小验收：AskUser integration flow、HTTP contract、Journal 重启恢复、contract fixtures 与 security vectors、frontend vitest/typecheck/Playwright、Ruff/mypy、architecture 检查。
- Review 重点：单事务内容与 loop fact 可见性、崩溃窗口、receipt 与 SSE 的凭据/答案泄漏、404/409 语义、旧 schema 迁移、前端刷新恢复。
- 状态维护：F4 集成完成后由 Lead 在报告中记录验收结论，并将本 ADR 更新为 Accepted/Rejected/Iterate。
