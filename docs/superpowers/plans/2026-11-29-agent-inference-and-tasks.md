# 快速推理与工具任务 API 实现计划

> 2026-11-29 设计与实施草案。按复选框推进，先冻结 API 与授权契约，再按阶段用 Fake Model 和临时 SQLite 验收。
>
> **2026-11-29 实施状态**：Stage 1–4 已完成，验收记录见 [Agent-Inference-and-Tasks 实施报告](../../reports/Agent-Inference-and-Tasks.md)。计划中的 pytest 验证集、Ruff、前端 vitest/typecheck 均 PASS；`mypy src` 仍失败，但错误全部属于本任务开始前工作区已有的未提交改动或未修改模块（新增/修改模块零错误），详见报告 §6。

**目标**　业务页面通过两个入口发起独立执行。点评草稿单次推理直接返回，媒体资料整理可在后台调用受控工具并查询结果。

**架构**　两个入口共用身份、模型目标白名单、BYOK 传输和 Model Gateway。快速推理使用带来源、信任标签和预算的单次 ContextSnapshot 及独立调用日志。工具任务接入现有 `TaskQueryAdmission → TaskQueryDispatcher → AgentRuntime.run_task`，由 Run Journal 保存执行事实。

**技术栈**　Python、Starlette、SQLite、Next.js 同源代理、Scripted Fake Model。

## 契约草案

| 方法与路径 | 请求 | 响应 |
| --- | --- | --- |
| `POST /api/v2/agent/infer` | `{schema_version:"1.0", purpose:"media.review.generate", input:{media_id, style?}, model:{name,endpoint}, reasoning?}` | `200 {schema_version, invocation_id, output:{review}, usage?}` |
| `POST /api/v2/agent/tasks` | `{schema_version:"1.0", purpose:"media.summary.gather", input:{media_id}, tool_capability_ids:["otakuneko.media_get_detail"], model:{name,endpoint}, reasoning?}` | Task Query 持久接纳后返回 `202 {schema_version, task_id, status, run_id?}` 和状态 URL |
| `GET /api/v2/agent/tasks/{task_id}` | 当前用户认证 | `200 {schema_version, task_id, status, run_id?, output?, safe_error_code?}`。结果来自已提交的终态 Run；无权访问与不存在均按统一 404 返回 |

- 两个 POST 使用现有登录身份、Origin/CSRF 校验、精确模型 endpoint 目录和 `X-Model-Credential` 安全头。Next.js 代理仅对两个确切的 POST 路径增加转发。请求中的 `model` 和现行 `reasoning` 枚举限定模型选项。服务端决定 token、调用次数、并发和时限。
- 工具任务状态映射为 `queued`（等待派发或 Run 尚未起跑）、`running`（实际运行）、`succeeded`、`failed`、`cancelled`、`timed_out` 或 `interrupted`。Query 在绑定前被拒绝时映射为 `failed` 并附安全原因。`output` 仅在 `succeeded` 时返回。
- `purpose` 选择服务端注册的版本化用途，固定指令、输入输出 schema、来源与预算。浏览器提交的 `style` 按不可信数据处理。客户端可声明希望使用的工具，服务端用请求范围、Profile、当前权限及已注册能力共同决定有效范围。请求超出范围时在派发前明确拒绝。
- `infer` 拒绝工具字段。其用途可在推理前通过现有业务服务读取经授权的媒体资料，模型只收已组装的上下文。最多一次 Provider 推理，首版非流式。输出须为合法最终答复并通过 schema 校验。意外工具提案、截断、无效结构或超时均映射为安全错误。
- `tasks` 要求非空工具能力列表。首版只开放现有只读 `otakuneko.media_get_detail`，并在实际调用前绑定、复核该任务冻结的 `media_id` 与资源 ACL。Registry、参数校验、Policy、必要的 Approval 与统一 Executor 继续生效。首版用途只使用现行 Policy 允许直接执行的只读工具。若策略要求交互审批，该用途安全失败并提示需要审批，保留 Policy 和 Executor 的限制。模型可根据任务自行决定是否调用已授权工具。
- 两条路径均使用 `Idempotency-Key`。键按租户、认证主体及入口隔离，摘要含规范化后的用途参数、模型目标、思考档位，工具任务还含排序后的工具 ID；凭据不参与摘要。工具任务同键同内容返回原 ID，异内容返回 `409 idempotency_conflict`。快速推理同键最多尝试一次，如果首次响应丢失，重复请求返回调用 ID、已记录状态和安全冲突码。首版调用日志只存元数据，用户明确再次生成时使用新键。
- 快速推理的调用日志持久化调用 ID、作用域、用途版本、规范请求摘要、模型标识、安全状态、用量和时间戳。启动时将未收尾的调用标记为 `interrupted`。单次推理没有聊天记录和 Run 记录。工具任务只有 Core 的 Task Query / Run Journal 执行账本，业务持久化仅保存版本化输入引用所需的数据。
- 工具任务的凭据是用户为这次任务提交的进程内授权，按租户、主体、冻结输入引用和模型目标绑定。脱离页面后仍可执行，任务结束或授权到期后释放。派发前、读取上下文前和每次 Provider 调用前复验当前授权与凭据；工具实际执行前由现有策略与业务服务复验资源 ACL。后台 Personal 授权保持其专用范围。
- 首版采用单 Worker。服务重启后，未绑定 Run 的无凭据 Query 拒绝派发，已经绑定且从未开始的 QUEUED Run 由 Runtime 安全结算并释放队列名额，已开始的 Run 沿用中断语义并公开安全状态。进程重启不会触发模型重投。用户可重新提交新任务，原任务仍可查询。结果未知时保留已有执行事实。

## 依据与最小契约修订

- 基线见 [ARCHITECTURE.md](../../../ARCHITECTURE.md)、[CONTRACTS.md §1.3、§8.2、§8.5、§8.7–8.8](../../../CONTRACTS.md)、[ADR-0001](../../adr/ADR-0001.md)、[迁移入口](../../migration/MIGRATION.md)。另见 [ADR-0019](../../adr/ADR-0019-unified-runtime-task-query-and-context.md)、[ADR-0011](../../adr/ADR-0011-frontend-held-credentials-byok.md) 和 [浏览器协议](../../compatibility/frontend-protocol.md)。
- [ContextBuilder.build](../../../backend/src/harness_core/context/builder.py) 目前接收 `ExecutionContext`，后者的各 Run 类型都要求真实的 Session、Task Query 或父 Run 绑定。建议在 Context Engine 增加窄入口 `build_inference(*, invocation_id, model_call_id, user_text, user_ref, fragments=())`，复用快照组装和预算规则。既有 `ModelRequest.run_id` 与 `ContextSnapshot.run_id` 以 `assist:<invocation_id>` 作模型调用关联标识。先在 Contract 明确这一作用域，再实现该入口。该标识从未进入 Runtime 的 Run 入口。
- [浏览器任务装配](../../../backend/src/otakuneko_backend/browser_agent.py) 会在凭据缺失时保留 QUEUED reservation 供以后尝试，当前 Runtime 取消也不处理该状态。为一次性授权任务增加「确认从未起跑」的结算分支。绑定、版本、reservation checkpoint 和无执行事实全部匹配时，由 Runtime CAS 提交 `cancelled` 终态及 Query 关闭，原因使用 `model_credential_unavailable`。按既有可恢复流程保留其他 Run。
- 在 ADR-0011 增补独立任务的单次 BYOK 授权寿命和重启失效语义，在浏览器协议登记两个 POST、一个 GET、状态映射及重放语义。上述范围作为待批准的契约修订，批准后进入实现。
- 能力完成依据见 [Core-P2](../../reports/Core-P2.md)、[Core-P3](../../reports/Core-P3.md)、[Core-P6a](../../reports/Core-P6a.md)、[Personal 学习验收](../../reports/Personal-Learning-Activation.md)。本计划的验证结果随实施另记。

## 实施顺序

### 1. 冻结协议与测试夹具

**文件**　`CONTRACTS.md`、`docs/adr/ADR-0011-frontend-held-credentials-byok.md`、`docs/compatibility/frontend-protocol.md`、新增 `backend/tests/backend/integration/test_agent_assist_api.py`。

- [x] 写明三条路由的字段、状态、调用与重放语义。给两个用途各定义一份只在服务端选择的 schema，并固定两个用途为版本 `1.0`。首版限制请求体 8 KiB、`style` 200 字符、`media_id` 128 字符。快速推理 1 次模型调用、512 输出 tokens、30 秒。工具任务至多 2 次模型调用、1 次工具调用、每次最多 512 输出 tokens、总 deadline 60 秒。模型目标的上下文上限仍适用。
- [x] 先加走真实认证入口的 HTTP 测试，使用 Fake Model 和临时 SQLite。覆盖缺登录、传入身份字段、未登记模型目标、缺凭据、工具字段误传和重复提交。无效输入须在外部 I/O 前失败。

### 2. 快速推理和调用日志

**文件**　`backend/src/harness_core/context/builder.py`、新增 `backend/src/harness_application/assist.py`、`backend/src/otakuneko_backend/assist_store.py`、`backend/src/otakuneko_backend/agent_assist_api.py`，通过 `backend/src/otakuneko_backend/http_api.py` 装配。

- [x] 补 Context Engine 合同测试，断言服务器指令与用户风格分别带正确的来源及信任标签，输入超预算在模型调用前失败，投影工具为空。
- [x] 装配一次推理。业务用途通过受信 actor 读取媒体资料，服务构造 Snapshot、调用 `ModelGateway.infer`、检查调用 ID 和最终答复并验证 `{review: string}`。使用现有 Adapter 的能力和错误分支。同一推理可按能力选择结构化输出或文本 JSON 校验，校验失败时一次调用结束。
- [x] 使用独立 `agent-assist.sqlite3` 的 `assist_invocations` 表，以唯一作用域键先持久化调用事实，再发送模型请求。并发重复键只允许一次派发。Fake Model 测试覆盖成功、日志重启修复、同键冲突、无效结果和意外工具提案，断言凭据、原始 prompt 和 reasoning 不进入日志，且 Run、Session、Transcript 计数无变化。

### 3. 把独立工具任务接入 Task Query

**文件**　新增 `backend/src/otakuneko_backend/assist_tasks.py`，扩展 `agent_assist_api.py`、`assist_store.py`、`browser_agent.py`、`http_api.py`，以及既有 Runtime 和工具装配接缝。测试新增 `backend/tests/backend/integration/test_agent_assist_tasks.py`。

- [x] 在应用存储中写入一条不可变任务输入，持有 owner、`media_id`、用途版本、请求工具、模型目标、预算和固定 deadline。用同一作用域键找回同一输入；`TaskQueryRequest.input_ref` 只传 `{kind,ref}`，`input_version` 固定。先写入输入并准备进程内授权，再提交 Query。提交确认丢失时按原键核对回执，重试沿用原 deadline，活跃任务的凭据和目标不被普通重放替换。
- [x] 以服务端认证结果建立 `TaskQueryAuthority`，在 Context Factory 和 Task Input Reader 中按生产者和输入引用类型选择逻辑。固定 `media.summary.gather` Profile；在工具投影和执行前校验授权交集，在实际执行器入口复核冻结的 `media_id`，再调用现有业务读工具。Fake Model 先发一次工具提案、再据结果输出总结。测试断言轮数、仅调指定工具、越权资源和工具执行次数为零，以及整个过程创建零条聊天记录。
- [x] 在 GET 投影中按当前 actor 校验 Query 所属租户和主体，读取原 Run 的已提交结果。测跨用户和跨租户 404、重复提交只绑定一个 Run、HTTP 断开后任务继续，以及已接纳但尚未绑定 Run 的状态查询。
- [x] 先补重启测试，分别覆盖未绑定 Query、已绑定但从未启动的 QUEUED Run、以及已开始的 Run。实现缺凭据时不出站、QUEUED 安全收尾、已开始 Run 的中断查询与释放活动容量。通过日志和出站调用计数验证重启未重投，并复跑现有 Personal 后台任务测试。对已起跑但存在未结算步骤的 Run 保留中断状态和原 Journal，测试覆盖其不会占住后台活动槽或触发 Provider 重投。

### 4. 同源接入与联合验收

**文件**　`frontend/src/lib/apiProxy.ts`、代理测试，新增 `frontend/src/services/agent/assist.ts` 及客户端测试，实施报告 `docs/reports/Agent-Inference-and-Tasks.md`。

- [x] 给两个 POST 增加精确的模型头转发测试。覆盖相似路径、GET、非安全传输和跨源请求的现有拦截。前端客户端分别提供一次推理、提交任务、查询任务三个方法，用 HTTP 集成路径验收。页面按钮和结果编辑由实际业务页面接入时实现。
- [x] 在 `backend/` 显式确认当前目录、用 locked uv 同步并确认解释器在项目 `.venv`。以下为定向验证，pytest 临时目录按每次执行生成唯一后缀。复用 Fake Model、Fake Tool、临时 SQLite，记录命令、退出码及 PASS/FAIL/NOT RUN。

```powershell
Get-Location
uv sync --locked --extra business-mcp
uv run --locked --extra business-mcp python -c "import sys; print(sys.executable)"
uv run --locked --extra business-mcp python -m pytest tests/backend/integration/test_agent_assist_api.py tests/backend/integration/test_agent_assist_tasks.py tests/backend/integration/test_browser_agent_tools.py tests/harness/contracts/test_context_budget_assessment.py tests/harness/contracts/test_core_v2_context_provenance.py tests/harness/contracts/test_task_run_start.py tests/harness/integration/test_task_query_dispatch.py tests/harness/integration/test_task_query_restart.py tests/harness/security/test_task_query_authority.py tests/harness/architecture/test_core_dependencies.py -q -p no:cacheprovider --basetemp (".artifacts/pytest-agent-assist-" + [guid]::NewGuid().ToString("N"))
uv run --locked --extra business-mcp python -m ruff check src/harness_core/context src/harness_core/runtime src/harness_application src/otakuneko_backend
uv run --locked --extra business-mcp python -m mypy src
```

- [x] 在仓库根目录运行 `pnpm --dir frontend exec vitest run src/lib/apiProxy.test.ts src/lib/apiProxy.integration.test.ts src/services/agent/assist.test.ts` 和 `pnpm --dir frontend typecheck`。
- [x] 记录快速推理的端到端耗时、工具任务的提交→起跑与起跑→完成耗时，Fake Model 数据只用于检查本地编排。需要真实对照时固定相同模型、输入和输出预算，在授权环境另测。首版两个 API 都无流式响应，端到端完成耗时是直接可比的指标。
