# Batch02 报告 — 完成第一个离线 Core 闭环

- 日期：2026-10-29（含 Batch02 独立 review 修复）
- 批次：Batch02（第一阶段：独立 Harness）
- 状态：实现与新增回归完成；完整 pytest、mypy 和 JUnit 必需测试校验 PASS。最新统一门禁 FAIL：当前 Python 环境缺少 Ruff，锁定依赖不能离线安装，因此构建和隔离安装未运行；精确锁定工具链及 GitHub Actions 仍待验证。
- 计划：[`docs/superpowers/plans/2026-10-28-harness-rebuild-batch01-16.md`](../superpowers/plans/2026-10-28-harness-rebuild-batch01-16.md)
- 规范依据：`ARCHITECTURE.md` 第三/四/五节（模块职责、Runtime 独占状态、标准执行链）、`CONTRACTS.md` 1.1–1.6、2.1、4、5（执行协议、Context、Ports、跨协议不变量）、`ADR-0001` D02/D04/D06/D07/D09/D13/D14

## 1. 范围与交付

Batch02 交付第一个可运行、完全离线的 Core 闭环：

```text
Fake Model A/B
  -> Runtime 创建 Run/Step 与预算
  -> ContextBuilder 生成每个 model call 的 Snapshot
  -> ModelGateway.infer
  -> Registry -> Schema/大小 -> Policy -> InvocationIntent
  -> Fake readonly search
  -> ToolResult -> Observation
  -> 下一次 Context/Model
  -> FinalAnswer -> RunState/RunResult/Public Events
```

明确边界：

- Runtime 是唯一 Run 状态转换者；Loop 只产生 `CallModel` / `InvokeTool` / `Finish` / `Fail` 意图，不读时钟、不创建 ID、不做 I/O。
- 只有一个只读 Fake 工具；没有真实外部写能力、审批、SQLite 持久化或恢复。
- 模型调用、工具调用和关键控制路径都会生成/引用 Snapshot，并提交 InMemory Journal。
- Public Event 与内部 Observation 分离：工具原始输出只进入模型可见的不可信 Observation；公开事件只含状态、digest、错误码和最终答复等安全投影。
- Schema 校验处理深冻结后的 `enum` 数组；不支持或格式错误的输入 Schema 关键字 fail closed，不能静默略过约束。
- Runtime 可在运行中取消模型/只读工具调用，按 Run deadline 终止等待，并执行 capability timeout；终态与调用预算及时提交，工具调用写入取消/超时结果。

## 2. 修改与新增文件

Runtime：

- `backend/src/harness_core/runtime/engine.py`
- `backend/src/harness_core/runtime/budget.py`
- `backend/src/harness_core/runtime/cancellation.py`
- `backend/src/harness_core/runtime/__init__.py`

Loop：

- `backend/src/harness_core/loop/state.py`
- `backend/src/harness_core/loop/intents.py`
- `backend/src/harness_core/loop/strategy.py`
- `backend/src/harness_core/loop/__init__.py`

Context：

- `backend/src/harness_core/context/builder.py`
- `backend/src/harness_core/context/budget.py`
- `backend/src/harness_core/context/__init__.py`

Tools / Policy / Events：

- `backend/src/harness_core/tools/registry.py`
- `backend/src/harness_core/tools/validation.py`
- `backend/src/harness_core/tools/executor.py`
- `backend/src/harness_core/tools/__init__.py`
- `backend/src/harness_core/policy/authorization.py`
- `backend/src/harness_core/policy/__init__.py`
- `backend/src/harness_core/events/observations.py`
- `backend/src/harness_core/events/projector.py`
- `backend/src/harness_core/events/__init__.py`

测试与门禁：

- `backend/tests/harness/batch02_support.py`
- `backend/tests/harness/acceptance/test_batch02_vertical_slice.py`
- `backend/tests/harness/security/test_batch02_dispatch.py`
- `backend/tests/harness/contracts/test_batch02_ports.py`
- `backend/tests/harness/acceptance/__init__.py`
- `backend/scripts/batches.json`（新增 Batch02 必需文件/测试）
- `.github/workflows/harness-offline.yml`（固定工具链、报告、JUnit artifact 和规范变更触发）
- `.github/workflows/frontend-quality.yml`（恢复前端 lint、typecheck、build）

## 3. 验收命令与结果

环境：Windows、Python 3.13.5、CPython Anaconda。以下命令在 `backend/` 目录执行；2026-10-29 仓库整理后已在 `backend/` 下复跑统一门禁。

| 命令 | 退出码 | 结果 |
|---|---:|---|
| `python -m pytest tests/harness -q -p no:cacheprovider --junitxml=.artifacts/junit/Batch02.xml` | 0 | PASS（157 passed, 2 explicitly allowlisted skips） |
| `python -m mypy src` | 0 | PASS（42 source files） |
| `uv lock --check --offline` | 0 | PASS（25 packages，lock 与 pyproject 一致） |
| `python scripts/check.py --batch Batch02` | 1 | **FAIL**：required files、mypy、pytest、required tests executed 均 PASS；Ruff 和 format 两步因当前解释器没有 Ruff 失败；后续构建/安装步骤因此 NOT RUN |
| `uv sync --locked --offline` | 1 | **FAIL / 环境限制**：缓存没有锁定的 `mypy==2.4.0` wheel；未访问网络，锁定工具链不能在本机安装 |
| `python -m build --no-isolation --outdir .artifacts/dist` | 1 | **FAIL / 环境限制**：当前 Python 环境没有 `build` 模块，wheel/sdist 尚未复验 |
| PyYAML `safe_load` 两个 GitHub workflow | 0 | PASS（Harness 与 frontend-quality YAML 均可解析） |
| 前端 `pnpm lint/typecheck/build` | — | **NOT RUN**：当前工作区无 `frontend/node_modules`；本地 pnpm 11.0.9 与 workflow 锁定的 10.15.1 不同，将由 CI 安装锁文件并执行 |
| GitHub Actions `harness-offline` | — | **NOT RUN**：本次未触发远端 CI |

两个 skip 是 Batch01 的 `RunBudget` 没有 `schema_version` 的参数化用例，在 `backend/scripts/batches.json` 中按完整 JUnit node ID 显式允许。新门禁会拒绝必需测试文件中的其他 skip，也会拒绝未出现的陈旧 allowlist 项。

`backend/pyproject.toml` 锁定 Ruff 0.17.3、mypy 2.4.0、pytest 9.2.0、hatchling 1.33.0；当前全局 Python 为 3.13.5，实际运行的 mypy 1.14.1、pytest 8.3.4。本机未能取得锁定包且没有 `build` 模块，故 Ruff、wheel 构建及隔离安装结果保持未验证；GitHub workflow 固定 Python 3.12 与 uv 0.10.10，并会上传 JUnit 报告。

## 4. 功能 / 合同 / 安全 / 架构结果

### 4.1 验收（20 passed）

`backend/tests/harness/acceptance/test_batch02_vertical_slice.py`：

- FakeModelA：两次模型调用、一次只读 Fake search、Observation、FinalAnswer；RunStatus=SUCCEEDED，RunResult 终态正确。
- FakeModelB：同一 Runtime/Loop 直接 FinalAnswer，不产生工具调用，Loop 实现未改变。
- 每次模型调用均记录实际 `ModelRequest` 与 `ContextSnapshot`；Snapshot hash 覆盖实际 messages 和 projected tool definitions；第二次模型输入包含工具 Observation，且标签为 `tool`/`untrusted_data`/`tool_result`。
- 取消：运行前取消无模型/工具调用；模型返回后取消不会派发工具；工具执行期间取消不会发起下一次模型调用。
- 运行中取消/超时：Runtime cancel 与 Python Task.cancel 均中断阻塞模型/工具；Run 状态终结，预留预算结清，在途工具结果留有取消记录；Run deadline 终结为 TIMED_OUT，能力 timeout 记录 timed-out ToolResult。
- 超时：deadline 在首次模型调用前已过期时为 TIMED_OUT，不调用模型。
- 预算：tool budget 耗尽时 FAILED/`budget_exhausted`，工具适配器调用次数为零。
- 非法模型输出：`ModelCapabilityError` 与错误 `model_call_id` 均 FAILED，无工具调用；失败模型步骤标记为 failed。
- 工具失败：失败 ToolResult 进入不可信 Observation，模型继续产生最终答复；`tool.failed` 公开事件产生。
- 结果超限：适配器抛 `PayloadTooLargeError` 被归一为 failed `output_too_large`；大工具输出触发 Context 容量拒绝，Run FAILED/`context_capacity_exceeded`，不会产生第二次模型调用。
- 终态不可重写：Run 成功后 `cancel` 不改变 state_version/status；再次以同一 run_id 运行抛 `RunAlreadyExists`，Journal 中状态不变。
- 隐私：工具输出包含 `reasoning_content`/`api_key` canary 时，canary 进入内部 Observation 与模型输入，但不出现在公开事件 JSON 中。
- 事件包含 `run.started`、`model.started/completed`、`tool.intent/completed`、`run.completed`。

### 4.2 安全（12 passed）

`backend/tests/harness/security/test_batch02_dispatch.py`：

- 空 capability allowlist：模型提出调用，但 Fake Tool 调用次数为 0；Observation 为 REJECTED/`capability_not_allowed`，模型继续得到最终答复。
- capability 不在 allowlist：拒绝且零调用。
- effect_class=WRITE：拒绝 `write_not_supported`，零调用。
- 有 approval_policy_ref：明确拒绝 `approval_not_supported`，零调用。
- 缺少 required scope：拒绝 `missing_scope`，零调用。
- 未知 capability/版本：Registry 拒绝 `unknown_capability`，零调用。
- 参数 schema/大小不合法、枚举不匹配或使用未支持的 Schema 约束：拒绝 `invalid_arguments`，零调用。
- 可信身份来自 `ExecutionContext`，不是模型 proposal 参数；`ToolInvocation.arguments_digest` 由 canonical 参数计算。
- 拒绝 Observation 在下一轮 Context 中仍是 tool/untrusted_data/tool_result，不会变成指令。
- 拒绝事件记录 AUTHORIZATION 类别与安全错误码，不回显参数值。

### 4.3 合同（15 passed）

`backend/tests/harness/contracts/test_batch02_ports.py`：

- `ModelGateway`、`CapabilityRegistry`、`ToolExecutionPort`、`RunJournalPort` 均为 `runtime_checkable` Protocol，Fake/InMemory 实际满足。
- Journal 事件 sequence 从 1 连续递增，`RunState.last_durable_sequence` 与最后事件一致；`InvocationIntent` 和 `ToolResult` 可查询且 invocation_id 对应。
- 每个 `ModelRequest` 对应一个 Snapshot；Snapshot hash 可重算，messages 与 projected tool definitions 完全一致；Snapshot JSON round-trip 通过。
- Loop 状态转换纯函数化：CallModel → InvokeTool → CallModel → Finish；模型只需 Decision，不依赖 provider。
- BudgetTracker：优先 reserve、调用后 settle；模型/工具/Step 计数和 reserved token 语义可验证；超额抛 `BudgetExhausted`。
- EventProjector：事件 JSON round-trip、durable 类型、工具事件不含原始 output、最终事件含最终答复。
- Observation：成功/失败结果转为不可信数据内容，可被 Context 使用。
- ToolExecutor.prepare：可信身份、canonical digest、未知 capability、空 allowlist、非法参数、超 `input_bounds` 均按预期处理。
- ContextBuilder：容量不足时抛 `ContextBudgetExceeded`，不静默裁剪。
- JUnit 门禁：必需测试文件中的意外 skip 会失败；只有精确列入 `allowed_skips` 的 node ID 可跳过，且陈旧 allowlist 会失败。

### 4.4 架构与安全审查

- 新增 Core 模块只导入标准库与 `harness_core`；架构 import gate 仍 PASS。
- Runtime 独占状态转换；Loop 无 I/O/时钟/随机 ID；Journal 提交由 Runtime 发起。
- 工具调用必经 Registry → Schema/大小 → Policy → 持久 Intent → ToolExecutionPort；拒绝路径不调用适配器。
- P1 Schema 校验子集在 `CONTRACTS.md` 1.4 明确；不支持的关键字或格式错误 Schema 不得进入工具执行。
- Public Event 不含原始工具输出、provider reasoning 或密钥字段；Observation 仅作为模型输入，不直接成为公开事件。
- 没有调用真实模型、生产数据库、业务服务或网络写接口。

## 5. 已知限制

- 仍使用 InMemory Journal：单进程事件循环内原子提交，不是崩溃恢复、跨进程 CAS 或 durable sequence 存储。
- StepRecord 目前由 Runtime 在内存中创建并返回，不写入 Journal；Step 持久化属于 Batch04。
- `RunBudget` 契约没有累计 used-token 字段，本批只实现会话语义上的模型/工具/Step 计数与单次输入/输出 reserve；累计 token/费用结算留给 Batch04/10。
- 没有审批流程、幂等副作用和 unknown_outcome 对账；write/approval 能力明确拒绝，真实外部写能力仍关闭。P2 引入写工具前，必须重新定义在途取消和未知结果语义。
- 没有 MemoryReader 集成、历史选择、Compaction；Context 仅固定注入 instruction、当前用户输入和工具 Observation，容量不足直接失败。
- 没有真实模型/工具适配器；ModelGateway/工具均为离线 Fake。
- 没有 streaming 消费路径；`ModelGateway.stream` 保留但本批 Runtime 只调用 `infer`。
- Public Event 最终答复内容会进入 durable event（有长度截断）；完整 Projector 白名单、SSE 投影和全链路隐私 canary 仍属于 Batch10。
- Ruff 和 `build` 缺失且锁定工具无离线缓存；统一门禁未到达 wheel 构建/隔离安装。需在锁定工具链可用的环境完成验收后，Batch02 整体门禁才能标记 PASS。
- CI workflow 本次未实际触发；Harness workflow 固定 Python/uv、pull request 无路径过滤、必需基线文档路径会触发 push，并会保留 JUnit 证据。新增前端 workflow 只运行当前 `package.json` 已提供的 lint、typecheck、build 脚本。
- 旧 `feature-harness` CI 中依赖旧 `app.*`、业务数据库、旧评测入口的 jobs 不属于独立 Core 的 CI；相关 Harness 行为已按新 Contracts/Runtime 重写为离线 Fake 测试。持久化/恢复/Approval/Postgres/E2E 与真实模型评测仍按后续批次或独立环境门禁引入。

## 6. 下一批准入条件

- Fake A/B 闭环、Snapshot、拒绝路径、取消/超时/预算和公开事件的功能/合同/安全/架构测试通过；但最新统一门禁未完成，必须先在锁定工具链可用的环境运行 `python scripts/check.py --batch Batch02` 并得到 PASS，才能把该批完整验收标为 PASS。
- Batch03 才能补 Session/Transcript、Run 去重、可信命令和 owner/tenant 隔离；当前 Runtime 仍假设每个 run_id 只创建一次，去重/并发准入未实现。
- 真实外部写能力继续关闭，直到 Batch06–07 的审批、幂等与未知结果核对通过。
- 在可联网环境运行 `uv sync --locked`，确认锁定工具版本下 `backend/scripts/check.py --batch Batch02` 仍 PASS，并触发一次 GitHub Actions。

## 2026-11-03 统一门禁复跑（后续证据）

- 状态：**PASS（2026-11-03 复跑）**。此前记录的“统一门禁失败”是 2026-10-29 环境缺少 Ruff 的历史结果；本节追加后续实际执行证据，不删除或改写历史记录，二者按时间顺序以后者为准。
- 环境：`backend/` 下的 uv 锁定项目环境（`uv.lock`），执行解释器为 `backend/.venv/Scripts/python.exe`。
- 命令：`uv run --locked python scripts/check.py --batch Batch02`
- 结果：PASS，exit 0；Ruff、格式、mypy 111 个源文件、pytest 394 passed / 2 个既定 skip、必需测试执行、wheel 构建、隔离安装与仓库外导入均通过。
- 未运行：GitHub Actions 远端 CI 仍为 NOT RUN；本次复跑不改变该事实。
