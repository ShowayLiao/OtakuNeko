# Batch14-F4：AskUser 结构化交互（最终报告）

**状态：已实现并完成定向验收。** 核心、适配器、应用层、HTTP 与前端均已落地；计划 §5 的定向验证通过。全量 `ruff check src tests` 与 `mypy src` 被与 F4 无关的未提交文件阻塞（见“风险与未验证项”），F4 涉及文件的定向检查全部通过。

## 范围与规范

- 架构与安全基线：`ARCHITECTURE.md`、`CONTRACTS.md`、`docs/adr/ADR-0001.md`、`docs/migration/MIGRATION.md`。
- 本特性契约：`CONTRACTS.md` §1.4（Capability/Tool）、§1.5（Policy/Approval）、§1.6（Journal/Checkpoint/Event）、§1.7（AskUser 交互）；`docs/adr/ADR-0021-ask-user-interaction.md`（Proposed）。
- 设计计划：`docs/superpowers/plans/2026-11-20-ask-user.md`（§§4–5）。
- 前端协议：`docs/compatibility/frontend-protocol.md` §3.1。
- 验证环境：仅 `backend/` 的 uv 环境；Ruff 目标 py312、line-length 100；前端为既有 pnpm/Playwright 环境。

## 实现内容

### Harness Core

- `backend/src/harness_core/contracts/interaction.py`（新增）：`QuestionKind`/`QuestionStatus`/`AskUserOption`/`AskUserQuestion`/`UserInputAnswer`/`SubmitUserInputCommand`/`UserInputCommandReceipt`，问题与答案边界（question 1–1000、choice 2–6 唯一 option、text 1–1000）、状态迁移（PENDING→ANSWERED/CANCELLED/EXPIRED）、答案与回执投影、稳定 option_id 与 digest。
- `contracts/execution.py`：`RunStatus.WAITING_INPUT`、`RUNNING→WAITING_INPUT`、`WAITING_INPUT→{RECOVERING,CANCELLED,FAILED,TIMED_OUT}`、`StepKind.USER_INPUT`、`RunState.pending_question_ref` 与 schema 1.2。
- `contracts/journal.py`：`JournalCommit.question`/`user_input_receipt` 及同事务校验（PENDING 需 WAITING_INPUT 与 invocation intent；ANSWERED 需 RECOVERING + receipt + invocation result；CANCELLED/EXPIRED 需终态）。
- `state/checkpoint.py`：`RunCheckpoint.pending_question_ref`（create/integrity/from_dict）；`state/recovery.py` 恢复校验；`state/commit.py::validate_journal_commit` 校验 question/receipt。
- `contracts/events.py`：`user_input.requested`/`user_input.answered`；`events/projector.py` 对应安全投影。
- `contracts/tools.py`：`EffectClass.INTERACTION`；`policy/approval.py` 对 INTERACTION 免操作审批（暂停本身即用户交互）；`tools/executor.py` 仅允许内建 `ask_user` 声明 INTERACTION，且 INTERACTION 永不进入外部 ToolExecutionPort。
- `tools/ask_user.py`（新增）：内建 `ask_user` capability（input/output schema、`parse_ask_user_intent`、`build_ask_user_output`）。
- `runtime/interaction.py`（新增）：TTL=min(10 min, Run deadline)、`create_question`、actor/binding 校验、answer/expire/cancel。
- `runtime/engine.py`：`submit_user_input`（replay、版本/过期/答案校验、`ToolResultCommitted` fact、`user_input.answered` 事件、单 Journal 事务提交、Run 置 RECOVERING）；`_request_user_input`（WAITING_INPUT + pending_question_ref + USER_INPUT step）；流式场景延迟到模型提案完整、非单独调用返回安全错误 `ask_user_requires_standalone_call`；取消/过期/重启恢复 WAITING_INPUT；checkpoint/advance 传递 pending_question_ref。
- `ports/journal.py`：`load_question`/`load_user_input_receipt`/`commit_user_input`（单事务：问题+回执+结果+RunState+Checkpoint+fact）。
- `harness_adapters/state`：SQLite schema v11（`questions`、`user_input_command_receipts`）、migrations 10→11、`commit_user_input` 先 accept fact 再 commit（同一 BEGIN IMMEDIATE 事务）、replay 校验；InMemory 同构实现。

### 应用层与 HTTP

- `harness_core/runtime/commands.py::submit_user_input`；`harness_application/sessions/service.py::answer_question`（提交答案并立即 resume 原 Run，返回 outcome+receipt）与 `pending_question`。
- `otakuneko_backend/agent_http_api.py`：`POST /api/v2/agent/sessions/{session_id}/runs/{run_id}/questions/{question_id}/answer`（body/`Idempotency-Key`/`X-Model-Credential` 校验；成功返回 Run 状态投影 + `receipt`；400/401/404/409 映射）；Run 状态在 `waiting_input` 时返回安全 `pending_question` 投影；SSE 事件沿用安全 EventEnvelope。
- `otakuneko_backend/browser_agent.py`：浏览器 Profile 装配 `ask_user` capability/scope/系统指令。

### 前端

- 新增 `frontend/src/components/chat/AskUserCard.tsx` + `AskUserCard.module.css` + 单测：choice/text、提交中/失败保留、错误提示；`data-testid="ask-user-card"`。
- `ChatInput.tsx` 顶部插槽与 send 暂停（保留 Stop）；`Composer.module.css` 与输入区同容器对齐并让出消息区空间；`chat/index.tsx` 由 Run 状态恢复 `pending_question`、SSE 仅触发刷新、提交后以平铺 Run 状态推进 watcher、保留草稿、冲突刷新。
- `services/agent/client.ts`：`AgentQuestionReceipt`/`AgentQuestionAnswerResponse`（平铺 Run 状态 + `receipt`）与 `answerQuestion`；`lib/apiProxy.ts` 仅精确答案路由放行 `X-Model-Credential`。
- `e2e/support/agent_fake_server.py` 与 `e2e/agent.fake.spec.ts`：AskUser 3 个用例（choice 刷新+续流、text 续流、1440/390 对齐+取消）。

### 文档与协议测试

- `CONTRACTS.md` §1.7；`docs/adr/ADR-0021-ask-user-interaction.md`；`docs/compatibility/frontend-protocol.md` §3.1；本报告。
- `backend/tests/harness/contracts/test_frontend_protocol_ask_user_fixtures.py` 与 `backend/tests/harness/security/test_frontend_protocol_ask_user_security.py`（纯数据契约/安全向量，26 passed）。

## 验证记录（实际执行）

### 环境

| 命令 | 退出码 | 结果 |
| --- | --- | --- |
| `Set-Location backend`；`Get-Location` | 0 | `backend` |
| `uv sync --locked` | 0 | Audited 55 packages（stderr 仅有 PowerShell NativeCommandError 噪声） |
| `uv run --locked python -c "import sys; print(sys.executable)"` | 0 | `backend\.venv\Scripts\python.exe` |

### 后端

| 命令 | 退出码 | 结果 |
| --- | --- | --- |
| 计划 §5 定向 pytest（test_ask_user、test_core_v2_early_dispatch、test_batch05_restart、test_http_agent_api、frontend_protocol_v1_fixtures、security_vectors、architecture） | 0 | **61 passed**（含 AskUser 集成 7、HTTP 23、architecture） |
| 回归 pytest（test_ask_user + early_dispatch + batch05_restart + journal_facts + batch04_journal + observation_restart + tool_scheduler） | 0 | **47 passed** |
| `uv run --locked python -m ruff check src tests` | 1 | **FAIL**：仅 1 个 E501，位于与 F4 无关的未提交文件 `backend/src/otakuneko_backend/bangumi_agent_tools.py:1145`（验证期间被其他工作流更新） |
| F4 定向 ruff（core/application/adapters-state/agent_http_api/新测试文件） | 0 | **All checks passed** |
| `uv run --locked python -m mypy src` | 1 | **FAIL**：2 个 union-attr，均在同一无关文件 `bangumi_agent_tools.py:1145-1146` |
| F4 定向 mypy（harness_core+harness_application+harness_adapters+otakuneko_backend/agent_http_api.py） | 0 | **Success: no issues found in 121 source files** |

### 前端

| 命令 | 退出码 | 结果 |
| --- | --- | --- |
| `pnpm.cmd exec vitest run src/components/chat/AskUserCard.test.tsx src/components/chat/index.test.tsx src/services/agent/client.test.ts src/lib/apiProxy.test.ts` | 0 | **4 files / 91 tests passed** |
| `pnpm.cmd typecheck` | 0 | PASS |
| `$env:E2E_OPENSSL='C:\Program Files\Git\usr\bin\openssl.exe'; pnpm.cmd exec playwright test --project=fake-backend e2e/agent.fake.spec.ts --grep AskUser` | 0 | **3 passed**（choice 刷新+续流、text 续流、1440/390 对齐+取消） |

E2E 说明：Anaconda 自带 openssl 不可用，改用 Git OpenSSL；按协议统一答案响应形状（平铺 Run 状态 + `receipt`）后，修正了 E2E 中过宽凭据断言（Run 创建等协议允许的请求可携带凭据，仅断言状态/事件/Transcript/Cancel 等不得携带）；首次失败由两项真实问题驱动修复，非放宽验收。

## 风险与未验证项

- **ADR 编号偏差**：任务文本写 `ADR-0020`，但 `docs/adr/ADR-0020-provider-reasoning-continuation.md` 已被另一工作流占用，AskUser ADR 落为 `ADR-0021`（Proposed）。已确认保留该编号并在本报告注明。
- **全量 ruff/mypy 未通过**：失败仅来自与 F4 无关、验证期间被其他工作流并发更新的未提交文件 `bangumi_agent_tools.py`；F4 文件定向检查全过。待该文件清理/修复后重跑全量门禁即可。
- **旧快照恢复**：浏览器 Profile 新增 `ask_user`，按计划 §2.5 需用旧快照验收旧 Run 恢复；已通过 `test_batch05_restart`、`test_ask_user` 两个 SQLite 重启点与核心恢复回归，但未单独构造“不含 ask_user 的旧 Profile 快照”用例。
- **真实 provider/网络未验证**：E2E 使用 Fake ASGI/Fake Model，无真实 BYOK 模型调用；真实浏览器与生产 Next 代理路径未人工验收。
- 全量 `vitest` 仍有 F3 报告记录的 2 个既有失败（与 F4 无关），本次仅跑 F4 定向用例。
- 验证期间有另一工作流在同一工作区修改未提交文件（如 `personal_client.py`、`bangumi_agent_tools.py`），不影响 F4 文件，但会干扰全量门禁结果。
