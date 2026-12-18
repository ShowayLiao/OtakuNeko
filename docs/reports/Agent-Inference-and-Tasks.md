# Agent 快速推理与独立工具任务 实施报告

- 日期：2026-11-29
- 计划：[`docs/superpowers/plans/2026-11-29-agent-inference-and-tasks.md`](../superpowers/plans/2026-11-29-agent-inference-and-tasks.md)
- 状态：Stage 1–4 实现完成；新增后端集成测试与计划验证集 PASS；Ruff PASS；前端 vitest/typecheck PASS；全仓 `mypy src` 存在 23 个**本次改动之前即存在**的错误（详见 §6），本次新增/修改模块 0 错误。
- 未提交 commit；未自动进入后续批次。

## 1. 规范依据

实现前实际读取并遵循：

- `ARCHITECTURE.md`（模块所有权、依赖方向、信任边界、安全不变量）
- `CONTRACTS.md` §1.3（Model Gateway 边界）、§8.2（Task Query 单 Run 绑定与原子关闭）、§8.5/§8.8（授权在每个边界复验）、新增 §8.9（服务端版本化用途）
- `docs/adr/ADR-0001.md`
- `docs/adr/ADR-0019-unified-runtime-task-query-and-context.md`
- `docs/adr/ADR-0011-frontend-held-credentials-byok.md`（追加 2026-11-29 单次 BYOK 授权寿命与重启失效修订）
- `docs/migration/MIGRATION.md`
- `docs/compatibility/frontend-protocol.md` §3.2（浏览器协议登记）
- `frontend/AGENTS.md`（前端工作流与验证要求）

## 2. 交付的对外契约

| 方法 | 路径 | 语义 |
| --- | --- | --- |
| POST | `/api/v2/agent/infer` | 单次快速推理，同步返回 `{schema_version, invocation_id, output:{review}, usage?}` |
| POST | `/api/v2/agent/tasks` | 提交独立工具任务，经 Task Query 持久化准入后返回 202 `{schema_version, task_id, status, run_id?, status_url}` |
| GET | `/api/v2/agent/tasks/{task_id}` | 查询任务状态；仅 `succeeded` 返回 `output`；未授权与不存在统一 404 |

- 两个 POST 使用现有登录身份、Origin/CSRF 校验、服务端模型端点白名单与 `X-Model-Credential`；`model` 与 `reasoning` 枚举收敛可选范围，Token 数/调用次数/并发/超时由服务端决定。
- 用途固定为服务端注册的版本化用例：`media.review.generate` v1.0（1 次模型调用、512 输出 token、30 s、非流式）与 `media.summary.gather` v1.0（最多 2 次模型调用、1 次工具调用、每次 512 输出 token、总 deadline 60 s）。
- 请求上限：body 8 KiB、`style` 200 字符、`media_id` 128 字符、`Idempotency-Key` 1–128；键按 tenant + 登录主体 + 入口作用域，摘要含规范化用途参数、模型目标、reasoning（工具任务另含排序后的工具 ID），凭据不入摘要。
- 快速推理拒绝任何工具字段；工具任务要求非空工具能力列表，v1 仅暴露既有只读 `otakuneko.media_get_detail`，并在执行器入口按冻结的 `media_id` 复验。
- 工具任务状态映射：`queued`（已持久化未派发或 Run 未开始）/`running`/`succeeded`/`failed`/`cancelled`/`timed_out`/`interrupted`；准入即被拒的 Query 返回 `failed` + 安全原因；`output` 仅来自已提交终态 Run。
- 快速推理调用日志仅保存元数据（invocation_id、作用域、用途版本、规范请求摘要、模型标识、安全状态、usage、时间戳），不保存凭据/原始提示/推理内容；启动时把未完成记录标记为 `interrupted`，不派生 Run 或聊天记录。
- 重启语义：未绑定 Query 无凭据时拒绝派发；已绑定但从未启动的 QUEUED Run 以 `cancelled` + `model_credential_unavailable` 安全结算并释放队列槽；已启动 Run 保持 `interrupted` 语义并可查询；重启不触发模型重新派发。

## 3. 修改与新增文件

### 契约与文档

- `CONTRACTS.md`（+§1.3 单次推理模型调用作用域、+§8.9 服务端版本化用途）
- `docs/adr/ADR-0011-frontend-held-credentials-byok.md`（+单次授权寿命与重启失效修订）
- `docs/compatibility/frontend-protocol.md`（+§3.2 三条路由、状态映射与重放语义）
- `docs/reports/Agent-Inference-and-Tasks.md`（本报告）

### 后端 Core（`backend/src/harness_core`）

- `context/builder.py`：抽取共享 `_assemble(...)`；新增 `build_inference(*, invocation_id, model_call_id, user_text, user_ref, fragments=...)`，以 `assist:<invocation_id>` 作为 Snapshot 运行作用域 ID，复用既有来源/信任标签/预算规则
- `runtime/engine.py`：新增 `settle_unstarted_task()`（确认从未启动后用 CAS 提交 `cancelled` 终态）；`_commit_stored_cancellation` 支持自定义安全错误码
- `contracts/profile.py`：冻结后的对象 schema 允许 `required` 为 tuple（修复 `media.summary.gather` Profile 输出 schema 校验失败）

### 后端应用层

- `harness_application/assist.py`（新）：用途注册表与校验、幂等摘要/作用域键、`AssistInferenceService`（单次推理 + 元数据日志 + 安全错误映射）、`AssistMediaDetailGuard`（冻结 media_id 复验）、任务状态映射
- `harness_application/sessions/service.py`：新增 `settle_unstarted_task_run()`（会话侧 Run 锁、Query 绑定校验、后台槽释放）
- `otakuneko_backend/assist_store.py`（新）：`agent-assist.sqlite3`，`assist_invocations` + `assist_tasks`，唯一 scope key 与事务化预留
- `otakuneko_backend/assist_tasks.py`（新）：冻结任务输入、单次 BYOK 授权注册表、Task Query 提交/重放、任务上下文工厂、Run 作用域凭据绑定、任务输入读取器、状态投影
- `otakuneko_backend/agent_assist_api.py`（新）：三条路由，复用既有错误包络与模型凭据/端点校验
- `otakuneko_backend/browser_agent.py`：注册 `media.summary.gather` Profile；组合 personal/assist 的 Task 上下文工厂与输入读取器；执行器外层加 `AssistMediaDetailGuard`；启动时结算从未启动的 assist 任务 Run
- `otakuneko_backend/http_api.py`：装配 assist store/服务/路由、媒体详情读取器（当前请求可信身份 + 业务目录 ACL）、启动修复与关闭

### 后端测试（新）

- `backend/tests/backend/integration/test_agent_assist_api.py`（6 项）
- `backend/tests/backend/integration/test_agent_assist_tasks.py`（7 项，使用真实 loopback Media MCP + ScriptedModel + 临时 SQLite）

### 前端

- `frontend/src/lib/apiProxy.ts`（+`isAgentAssistModelPath()`：仅两条精确 POST 路径转发 `X-Model-Credential`/`Idempotency-Key`）
- `frontend/src/lib/apiProxy.test.ts`、`frontend/src/lib/apiProxy.integration.test.ts`（正/负向、GET、相似路径、跨源、非安全传输覆盖）
- `frontend/src/services/agent/assist.ts`（新，3 个方法：单次推理、提交任务、查询任务）
- `frontend/src/services/agent/assist.test.ts`（新，17 项）

## 4. 验证命令与退出码

全部后端命令在 `backend/` 下执行；实际打印解释器为 `backend/.venv/Scripts/python.exe`。

| # | 命令 | 退出码 | 结果 |
| --- | --- | --- | --- |
| 1 | `Get-Location` | 0 | `backend` |
| 2 | `uv sync --locked --extra business-mcp` | 0 | Resolved 55 packages / Checked 52 packages |
| 3 | `uv run --locked --extra business-mcp python -c "import sys; print(sys.executable)"` | 0 | 指向 `backend/.venv/Scripts/python.exe` |
| 4 | `uv run --locked --extra business-mcp python -m pytest tests/backend/integration/test_agent_assist_api.py tests/backend/integration/test_agent_assist_tasks.py tests/backend/integration/test_browser_agent_tools.py tests/harness/contracts/test_context_budget_assessment.py tests/harness/contracts/test_core_v2_context_provenance.py tests/harness/contracts/test_task_run_start.py tests/harness/integration/test_task_query_dispatch.py tests/harness/integration/test_task_query_restart.py tests/harness/security/test_task_query_authority.py tests/harness/architecture/test_core_dependencies.py -q -p no:cacheprovider --basetemp .artifacts/pytest-agent-assist-<guid>` | 0 | **65 passed, 1 warning in 25.21s**（唯一 warning 为 starlette `BlockingPortal` DeprecationWarning） |
| 5 | 单独运行两个新测试文件 | 0 | **13 passed**（6 + 7） |
| 6 | `uv run --locked --extra business-mcp python -m ruff check src/harness_core/context src/harness_core/runtime src/harness_application src/otakuneko_backend` | 0 | All checks passed |
| 7 | `uv run --locked --extra business-mcp python -m mypy src` | **1** | **FAIL（预先存在）**：23 个错误分布于 `otakuneko_infrastructure`、`otakuneko_services`、`harness_host/tool_composition.py`；本次新增/修改文件 0 错误（详见 §6） |
| 8 | `uv run --locked --extra business-mcp python -m mypy`（按 `pyproject.toml` 配置范围） | **1** | 仅 1 个预先存在错误：`backend/src/harness_host/tool_composition.py:119`（属于本任务开始前工作区已有的未提交改动，本任务未修改该文件） |
| 9 | `pnpm --dir frontend exec vitest run src/lib/apiProxy.test.ts src/lib/apiProxy.integration.test.ts src/services/agent/assist.test.ts` | 0 | **3 files / 81 tests passed**（apiProxy 61 + assist 17 + integration 3） |
| 10 | `pnpm --dir frontend typecheck` | 0 | `tsc --noEmit` 通过 |

## 5. 新增测试覆盖

`test_agent_assist_api.py`：

1. 成功推理：单次模型调用、Snapshot 来源/信任标签（系统指令 trusted、风格 untrusted、媒体资料 authorized）、无 Run/无 Session/无 Transcript、日志仅元数据、库文件不含凭据/风格/指令。
2. 非法输入在外部 I/O 前失败：未登录 401、绕过身份字段 400、未登记模型端点 400、工具字段 400、错误用途/超长参数/缺失 Idempotency-Key 400、空凭据 401、未知媒体 404；模型零调用。
3. 幂等重放与冲突：同键同内容 409 `idempotency_replay` 且不重复调用模型；同键不同内容 409 `idempotency_conflict`。
4. 非法模型输出安全映射：非 JSON → `model_output_invalid`；工具提案 → `unexpected_tool_proposal`；日志记录 failed。
5. 启动修复：残留 `dispatching` 记录在新进程启动后标记为 `interrupted`。
6. `build_inference` 契约：来源/信任标签、空工具投影、超预算在模型调用前失败。

`test_agent_assist_tasks.py`（真实 loopback Media MCP）：

1. 端到端成功：202 → 轮询至 `succeeded`，2 次模型调用、1 次工具调用、1 个 Run/1 个 Task Query、0 聊天记录，第二轮上下文含工具结果。
2. 冻结 scope：模型改用其他 `media_id` 时被 `AssistMediaDetailGuard` 拒绝（`media_scope_mismatch`），未读到目标媒体。
3. 幂等：重复提交同键同内容返回同一 task_id 且只绑定 1 个 Run；内容变化 409。
4. 归属与投影：未知/跨租户任务统一 404；已准入未绑定 Run 的任务返回 `queued` 且无 `output`。
5. 重启不重派发：未绑定 Query 在重启后失败且新进程模型零调用。
6. 已绑定未启动 Run：启动结算为 `cancelled` + `model_credential_unavailable`，模型零调用。
7. Profile 注册：`media.summary.gather` v1.0 能力白名单与预算符合计划上限。

## 6. mypy 基线与判定

`mypy src`（计划命令）在本次改动前即无法通过：错误集中在 `otakuneko_infrastructure`（列表推导类型、`PostgresDatabase.transaction` 参数、`ProviderField` 字面量）、`otakuneko_services`（`Any` 返回）、`harness_host/tool_composition.py:119`；其中 `harness_host/tool_composition.py` 与 `otakuneko_infrastructure/repositories.py` 带有本任务开始前工作区已有的未提交改动（`git diff` 可见新增 `query_outcome` 等），其余报错文件在本任务中未被修改。`python -m mypy`（项目配置范围）只报该 1 个预先存在错误。

本次新增/修改模块（`harness_application/assist.py`、`otakuneko_backend/assist_*.py`、`agent_assist_api.py`、`http_api.py`、`builder.py`、`engine.py`、`sessions/service.py`、`contracts/profile.py`）在 `mypy src` 输出中无条目，已单独清零。未为了通过门禁而修改与本任务无关的预先存在代码。

## 7. 延迟测量（ScriptedModel，本地编排）

测量环境：ScriptedModel（进程内 Fake Provider）+ 临时 SQLite + 真实 loopback Media MCP；仅用于验证本地编排路径，不代表真实模型对比。

| 指标 | 数值 |
| --- | --- |
| 快速推理端到端（HTTP POST，n=5） | 中位 **21.67 ms**（20.39–23.16 ms） |
| 工具任务提交接受（202） | **13.8 ms** |
| 提交 → Run 开始（`run.started`） | **74.96 ms**（含 50 ms 派发轮询间隔） |
| Run 开始 → 完成（`run.completed`） | **222.19 ms**（2 次模型调用 + 1 次真实 loopback MCP 工具调用） |
| 提交 → 终态（墙钟） | **308.53 ms** |

真实对比需在获得授权的环境中使用相同模型、相同输入/输出预算；两个 API 在 v1 均为非流式，因此端到端完成时延可直接比较。

## 8. 环境与工作区记录

- 受限沙盒下默认 uv 缓存目录不可写（`Failed to initialize cache at <USER_HOME>/AppData/Local/uv/cache ... os error 5`），所有 `uv` 命令通过 `$env:UV_CACHE_DIR="<repo>/backend/.artifacts/uv-cache"` 执行；未改变仓库配置。
- 前端 vitest 在沙盒中因 Node 子进程/`net use` 触发 `spawn EPERM`，使用仅环境级的 `NODE_OPTIONS` 预加载 shim（`realpathSync.native` 抛 `EISDIR` + `--pool=threads`）完成运行；shim 已删除，未提交任何仓库改动。
- `fastapi` 不是本项目依赖，测试使用 `starlette.testclient.TestClient`。
- 工作区在本任务开始前已有大量未提交改动，本报告只描述本次相关文件；本任务未提交 commit、未执行破坏性清理。

## 9. 已知限制与后续建议

- 快速推理与工具任务在 v1 均为单 Worker；多实例部署需要额外的派发所有权与凭据分发设计。
- 工具任务 v1 只允许 `media.summary.gather` 与单个只读工具 `otakuneko.media_get_detail`；新增用途需注册新的版本化 Profile 与输入类型。
- 需要交互审批的策略下工具任务会安全失败并提示需要审批，不绕过 Policy/Executor 限制。
- 页面按钮与结果编辑按计划在真实业务页面接入时实现；当前只交付前端 3 个服务方法与代理转发。
- 后续建议：在授权环境用同一真实模型对比两种入口的实际完成时延与质量；再评估是否需要在 UI 层引入任务列表与结果编辑。
