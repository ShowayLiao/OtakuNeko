# Human Interaction Protocol Completion 实施报告

- 任务来源：`m00822` Human Interaction Protocol Completion（P0–P6）
- 完成日期：2026-11-27
- 工作区：`.`（branch `refactor/unified-tool-registration`，HEAD `bcade8b`）
- 范围：Approval / Ask User 的协议、事件、持久化、公共 API、前端交互闭环；未重写 Runtime、Permission System 与聊天页面整体设计。

## 1. 修改前后的架构差异

修改前：

```text
ApprovalRequest（无 review/capability 描述/change preview）
        ↓
Journal / approval_requested（仅 id、invocation、capability、action、expires_at）
        ↓
Run 状态 API（仅 pending_approval_ref / pending_invocation_ref）
        ↓
前端 ApprovalPanel（只能用 approval_id 与活动行里的 capability_id 猜测内容）

AskUserQuestion（单题：question + kind + options）
        ↓
question_projection（单题）
        ↓
前端 AskUserPanel（只支持单题单/多选或文本）
```

修改后：

```text
ApprovalRequest + capability_description + change_preview + review(AutoReviewOutcome/reason/reviewer)
        ↓
Journal 持久化 → approval_requested payload 携带安全投影
        ↓
GET /runs/{run_id}/approvals/{approval_id} → approval_projection（脱敏 detail）
        ↓
前端 ApprovalPanel：工具说明、参数、改动预览、真实自动审批理由、授权范围、折叠技术详情
        ↓
终态（approved/rejected/expired/revoked）→ InteractionSummary 只读摘要

AskUserQuestion.questions[]（1–10 个 item，choice/multi_choice/text + required/allow_custom）
        ↓
SubmitUserInputCommand.answers[]
        ↓
question_projection → questions[] + 单题兼容字段
        ↓
前端 AskUserPanel：逐题导航、进度、多选、其他自定义输入，一次提交
```

Core 仍然不感知 Bangumi/Media：change preview 通过新增的 `ApprovalPreviewProvider` Port 由应用层适配，Core 只持通用结构。

## 2. 各阶段完成情况

| 阶段 | 状态 | 主要内容 |
|---|---|---|
| P0 现状核查 | 完成 | 核对了 `ApprovalRequest`、`ApprovalReviewResult`、`PreparedTool`、`engine._review_prepared_tool`、display_arguments 脱敏、Journal/SSE/API 投影、ToolPolicy 授权顺序、前端面板/全局事件。缺口：公共 API 无审批详情、review reason 被 engine 丢弃、Ask User 仅单题、前端无法展示真实理由/参数。 |
| P1 审批详情与安全预览 | 完成 | `ApprovalRequest` 新增 `capability_description`、`change_preview`、`review`；新增 `approval_projection`；新增 GET 审批详情路由与 `AgentApprovalDetail` 前端类型；display_arguments 仍取自创建时的脱敏投影。 |
| P2 自动审批决策闭环 | 完成 | `_review_prepared_tool` 不再丢弃 reason/审查器身份，返回 `(evidence, ApprovalReviewRecord)`；区分 approved/escalated/unavailable/failed/timed_out/budget_exhausted；失败/超时/预算耗尽均不默认放行，转人工审批；reason 持久化并进入 Journal、事件与详情 API。 |
| P3 Ask User 协议升级 | 完成 | 多题 `questions[]`、choice/multi_choice/text、required/allow_custom、逐题 `question_id`、自定义答案；服务端验证选项合法性、必答覆盖、重复/未知 question_id、长度与数量限制；旧单题记录/请求仍兼容。 |
| P4 共享生命周期 | 完成 | 保留 Approval 与 Question 各自的 payload/校验/消费路径；提交仍走既有 `submit_approval` / `submit_user_input` 原子命令与幂等 receipt；409 冲突响应携带 `_conflict_status_body` 当前状态；未新增第二套交互系统。 |
| P5 前端闭环 | 完成 | 前端 client 新增多题 answers、审批详情、review/change preview 类型；AskUserPanel 支持逐题/多选/自定义；ApprovalPanel 展示工具说明、参数、改动前后、真实理由、授权范围、折叠 ID；审批终态转只读摘要；刷新/切换 Session 通过既有 `restoreSession` + 详情重取恢复。 |
| P6 测试与验收 | 完成 | 新增/更新 Core、Application、API、Frontend 回归；后端定向 105 passed，前端 78 unit + 6 e2e passed；完整 harness 1417 passed，剩余 2 个失败为工作区既有未提交改动引入（见第 6 节）。 |

## 3. 协议、API、事件与数据结构变更

### 3.1 Approval 协议（`backend/src/harness_core/contracts/approval.py`）

新增：

- `AutoReviewOutcome`：`approved | escalated | unavailable | failed | timed_out | budget_exhausted`
- `ApprovalReviewRecord(outcome, reason?, reviewer_id?, reviewer_version?, reviewed_at?)`
- `ApprovalChangePreviewItem(field, label?, before?, after?)`、`ApprovalChangePreview(items)`
- `ApprovalRequest.capability_description`、`.change_preview`、`.review`（可选；存在时 schema 升到 `1.2`）
- `approval_projection(approval)`：公共安全详情
  - `approval_id / run_id / invocation_id / capability_id / capability_version / action_id`
  - `status / requested_at / expires_at / resolved_at?`
  - `display_arguments`（创建时已脱敏）
  - `available_authorization_scopes`（当前仅 `["once"]`）
  - 可选 `capability_description / change_preview / review`

### 3.2 Ask User 协议（`backend/src/harness_core/contracts/interaction.py`）

- `INTERACTION_SCHEMA_VERSION = "1.2"`
- `QuestionKind` 增加 `MULTI_CHOICE`
- `AskUserQuestionItem(question_id, question, kind, options, required, allow_custom)`
- `AskUserQuestion.questions[]` + `answers[]`；单题保留 `question/kind/options/answer` 兼容属性
- `UserInputAnswer(question_id, kind, option_id?, option_ids?, text?)`，自定义文本可与选项同时出现
- `SubmitUserInputCommand.answers[]`，并接受旧 `answer` 单题字段
- `question_projection` 输出 `questions[]`，单题额外输出旧字段
- 限制：1–10 题；每问 2–6 选项；问题/答案 ≤1000 字；选项 ≤120 字
- `backend/src/harness_core/tools/ask_user.py` capability `1.1.0`，模型输入同时接受 `questions[]` 与旧单题结构；输出 `answers[]` + 单题旧字段

### 3.3 公共 API（`backend/src/otakuneko_backend/agent_http_api.py`）

- 新增 `GET /api/v2/agent/sessions/{session_id}/runs/{run_id}/approvals/{approval_id}` → `{schema_version, approval: approval_projection}`
- `POST .../approvals/{approval_id}`：
  - 成功响应增加 `approval` 投影
  - 冲突（busy/replay/version/approval error）返回 409 + 当前 status body（`_conflict_status_body`）
- `POST .../questions/{question_id}/answer`：
  - body 支持 `answers[]`（新）或 `answer`（旧单题）
  - 拒绝重复 `question_id`、未知/非法选项、必答缺失
  - 409 冲突同样携带当前状态

### 3.4 事件投影（`backend/src/harness_core/events/projector.py`）

- `approval_requested`：新增可选 `capability_description`、`change_preview`、`review`（均为安全投影）
- `user_input_requested`：payload 改为 `{question_id, invocation_id, expires_at, questions[...]}`，单题额外带 `kind`
- `user_input_answered`：保持只发布 `{question_id, invocation_id, kind, status}`，不通过 SSE 暴露用户答案（沿用既有隐私不变量）

### 3.5 Runtime / Application

- `backend/src/harness_core/runtime/engine.py`
  - `HarnessEngine.__init__(..., approval_preview_provider: ApprovalPreviewProvider | None = None)`
  - `_request_approval`：AUTO 模式记录 review outcome；调用可选的 `_approval_change_preview`（5s 超时，失败安全降级为 `None`）；把 description/preview/review 写入 ApprovalRequest
  - `_review_prepared_tool`：返回 `(ApprovalReviewEvidence | None, ApprovalReviewRecord | None)`；异常、超时、预算耗尽、reviewer 缺失分别记录；只有 APPROVE 才返回 bypass evidence
  - `submit_user_input` 使用 `command.answers` 与 `build_ask_user_output(answered, answers)`
- `backend/src/harness_core/runtime/interaction.py`：`create_question` 构建 questions/items；`answer_question` 接收 answers 元组
- `backend/src/harness_core/runtime/approval.py`：`create_approval_request` 接收并保存新字段
- `backend/src/harness_core/ports/approval_preview.py`：新增 `ApprovalPreviewProvider` Protocol
- `backend/src/harness_application/sessions/service.py`：`answer_question` 接收 answers；`_commit_answer_turn` 渲染多题；新增 `approval_detail` 带 owner/session/actor 校验

### 3.6 前端

- `frontend/src/services/agent/client.ts`：多题类型、`AgentApprovalDetail`、`approvalDetail()` GET、`answerQuestion(answers[])`
- `frontend/src/components/chat/AskUserPanel.tsx`：逐题导航/进度、多选、其他自定义输入、必答校验、一次提交
- `frontend/src/components/chat/ApprovalPanel.tsx`：`detail` 驱动工具说明、change preview（before → after）、display_arguments、review outcome + 真实 reason、授权范围、折叠技术详情
- `frontend/src/components/chat/InteractionSummary.tsx`：新增 expired/revoked 只读终态
- `frontend/src/components/chat/index.tsx`：审批详情拉取、终态摘要、多题答案提交、提交中的 composer placeholder
- `frontend/e2e/support/agent_fake_server.py`：fake runtime 显式预算（`make_budget(max_input_tokens=16384, max_output_tokens=4096)`、`context_limit=8192`），仅测试基础设施调整

## 4. 权限与安全边界

- 审批仍绑定 Prepared Tool Invocation：`validate_approval_binding` 校验 run/invocation/arguments_digest/resource_digest，参数变化后旧一次性审批不可复用（既有 `test_batch06_tampering.py` 覆盖）。
- 确定性策略拒绝先于审批：`ToolPolicy.authorize` 的 capability/scope 拒绝不会被 `approved=True` 或 `approval_bypassed=True` 覆盖。
- 自动审批失败不默认放行：reviewer 缺失/异常/超时/预算耗尽一律转人工审批；review reason 仅作为展示信息，不参与安全策略判断。
- 敏感字段：`display_arguments` 与 `change_preview` 在创建时过滤 `reasoning/api_key/secret/password/credential/authorization/token/private_key/provider_payload/raw_response` 等键；详情 API 只返回该安全投影，不返回 argv 原文以外的凭据。
- Ask User 答案不进入 SSE：`user_input_answered` 只发状态，不发答案内容。
- 审批详情 GET 做 owner/session/actor 校验，非本人返回 404，不暴露他人审批。
- 前端不伪造：详情缺失时退回通用展示（工具能力名/授权范围），不显示固定的“自动审批未通过”文案；终态只按服务端 status 渲染。
- 授权范围未扩大：当前运行时只支持一次性授权，投影固定 `["once"]`，前端不提供永久/会话/批量授权。

## 5. 兼容性与迁移

- Approval：旧 schema `1.0/1.1` 记录可直接 `from_dict`；新字段默认 `None`，仅当存在时才 bump 到 `1.2` 并写入 Journal。无需数据库迁移。
- Ask User：旧单题 Journal 记录通过 `question`/`kind`/`options`/`answer` 兼容字段归一化；新记录写 `questions`/`answers`。HTTP 提交同时接受旧 `answer` 单题 body。
- 前端：`PendingQuestion` 同时支持 `questions[]` 与旧单题投影；旧 `PendingQuestionAnswer` 调用已迁移为 answers 数组。
- `ask_user` capability 版本 `1.0.0 → 1.1.0`：凭 capability/version 解析的注册表可同时检索旧版本记录；单题模型提案仍被 schema 与 intent parser 接受。
- 已知约束：项目 JSON-Schema 子集校验器不支持 `minItems/maxItems`，因此 questions 数量边界由 intent/contract 校验保证，而非模型输入 schema。

## 6. 实际测试与结果

### 后端（`backend/`，uv locked 环境）

| 命令 | 结果 |
|---|---|
| `uv run --locked python -m ruff check src/harness_core src/harness_application src/otakuneko_backend tests/harness/integration/test_ask_user.py tests/harness/contracts/test_frontend_protocol_ask_user_fixtures.py tests/harness/security/test_frontend_protocol_ask_user_security.py tests/harness/security/test_batch02_dispatch.py` | PASS（All checks passed） |
| `uv run --locked python -m mypy src/harness_core src/harness_application src/otakuneko_backend` | PASS（148 source files） |
| 定向 pytest：`test_ask_user.py`、`test_frontend_protocol_ask_user_fixtures.py`、`test_frontend_protocol_ask_user_security.py`、`test_batch02_dispatch.py`、`tests/backend/integration/test_http_agent_api.py`、`test_agent_api_sessions.py` | PASS：105 passed（42.36s） |
| 完整 harness：`pytest tests/harness`（Python 内清除 proxy 环境变量后运行，`--basetemp=.artifacts/pytest-tmp-harness2`） | 2 failed / 1417 passed / 4 skipped（130.63s）；失败均为工作区既有未提交改动导致，见下 |

完整 harness 的 2 个失败（在 pristine HEAD worktree 中通过，与本次协议改动无关）：

- `tests/harness/acceptance/test_unified_runtime.py::test_restart_recovery_reuses_recover_bound_and_the_same_run`：既有 dirty dispatcher 使 `dispatch_once()` 返回 1。
- `tests/harness/contracts/test_batch12_mcp.py::test_business_capability_schemas_are_supported_by_harness_core`：`KeyError: 'otakuneko.library_sync_preview'`，仅存在于工作区未提交的业务 adapter 定义。

环境注记：DSH 注入的 `NO_PROXY` 包含 `[::1]` 会让 model fault/host 测试的 httpx 抛 `InvalidURL`，必须在 Python 进程内清除 proxy 环境后再运行 pytest；pytest 默认临时目录在受限环境触发 `PermissionError`，统一使用 `--basetemp=backend/.artifacts/...`。

### 前端（`frontend/`）

| 命令 | 结果 |
|---|---|
| `npm run typecheck` | PASS（tsc --noEmit 无输出） |
| `npx vitest run src/components/chat/AskUserPanel.test.tsx src/components/chat/ChatInput.test.tsx src/components/chat/index.test.tsx src/services/agent/client.test.ts` | PASS：4 files / 78 tests（15.05s） |
| `npx playwright test e2e/agent.fake.spec.ts --project=fake-backend` | PASS：6 passed（32.7s），覆盖审批 approve→resume、choice 刷新/恢复、文本回答、composer 对齐、取消、重试 |
| `npx eslint`（本次修改文件） | PASS：0 error；仅 1 条既有 warning（`index.tsx:700` 与本次改动无关） |

## 7. 未完成事项与风险

1. **Change preview 适配器**：Core 只提供 `ApprovalPreviewProvider` Port，尚未为 Bangumi/媒体业务实现具体 provider；未注册时前端回退展示脱敏 `display_arguments`，不会伪造 before/after。后续可在应用层注册业务适配器。
2. **持久/会话级授权**：运行时目前只支持一次性授权；`available_authorization_scopes` 固定为 `["once"]`，未实现持久 scope 匹配存储。本次按要求未扩大授权范围。
3. **多题交互的终态 UI**：审批终态可展示只读摘要；问题请求过期/取消时 Run 进入失败/取消，当前面板移除，没有独立“问题已过期”只读卡片（服务端没有 question 终态投影 API）。
4. **非当前 Session 的交互提示**：GlobalEvents 流会更新所有 Session 的 Run 状态到 store，侧边栏状态保持新鲜；切换到该 Session 时会重新拉取 Run/问题/审批详情。未新增跨 Session 的交互 toast/通知（现有 Notifications 系统未改动）。
5. **测试预算调整**：e2e fake server 与 `test_http_agent_api` 的 fake runtime 显式提高 token budget/context limit，原因是多题 ask_user 工具 schema 使原 4096 预算在回答恢复后越界。这是测试夹具修正，不代表生产预算策略变更。
6. **完整 harness 的 2 个既有失败**：详见第 6 节，需要在后续清理统一工具注册遗留改动时一并处理。
7. **隐私规则保持现状**：审批详情只做敏感键名过滤，未新增对任意字符串内容的扫描；与既有 `approval_display_arguments`/事件安全投影保持一致。

## 8. 主要修改文件

### Backend

- `backend/src/harness_core/contracts/approval.py`
- `backend/src/harness_core/contracts/interaction.py`
- `backend/src/harness_core/events/projector.py`
- `backend/src/harness_core/ports/__init__.py`
- `backend/src/harness_core/ports/approval_preview.py`（新增）
- `backend/src/harness_core/runtime/approval.py`
- `backend/src/harness_core/runtime/engine.py`
- `backend/src/harness_core/runtime/interaction.py`
- `backend/src/harness_core/tools/ask_user.py`
- `backend/src/harness_application/sessions/service.py`
- `backend/src/otakuneko_backend/agent_http_api.py`
- 测试：`backend/tests/harness/integration/test_ask_user.py`、`backend/tests/harness/contracts/test_frontend_protocol_ask_user_fixtures.py`、`backend/tests/harness/security/test_frontend_protocol_ask_user_security.py`、`backend/tests/harness/security/test_batch02_dispatch.py`、`backend/tests/backend/integration/test_http_agent_api.py`、`backend/tests/harness/contracts/test_tool_composition.py`

### Frontend

- `frontend/src/services/agent/client.ts`
- `frontend/src/services/agent/client.test.ts`
- `frontend/src/components/chat/AskUserPanel.tsx`（新增）
- `frontend/src/components/chat/AskUserPanel.module.css`（新增）
- `frontend/src/components/chat/AskUserPanel.test.tsx`（新增）
- `frontend/src/components/chat/ApprovalPanel.tsx`（新增）
- `frontend/src/components/chat/ApprovalPanel.module.css`（新增）
- `frontend/src/components/chat/InteractionPanel.tsx` / `.module.css`（新增）
- `frontend/src/components/chat/InteractionSummary.tsx` / `.module.css`
- `frontend/src/components/chat/index.tsx`
- `frontend/src/components/chat/index.test.tsx`
- `frontend/e2e/agent.fake.spec.ts`
- `frontend/e2e/support/agent_fake_server.py`

## 6. 2026-11-30 修订记录（B1 死链清理）

- 删除 `backend/src/harness_core/ports/approval_preview.py`（`ApprovalPreviewProvider`）及 `ApprovalRequest.change_preview` / `ApprovalChangePreview` 契约：该 Port 自 P1 起没有生产消费者、适配器实现或测试引用，`change_preview` 也从未由任何生产路径持久化写入。
- `ApprovalPreviewProvider` 无法并入 `approval.review` 或 `approval.policy`：预览发生在审批创建之前的人工展示阶段，reviewer 只在 `auto` 模式下评审，policy 只能约束；把 before/after 放进 reviewer 结果会让模型输出经持久化进入用户展示面。
- 前端 `ApprovalPanel` 的 `display_arguments` 回退展示保留不变；无 schema 迁移需求（不存在含 `change_preview` 的存量数据）。本报告其余段落保留为 P1 完成时的历史记录。
