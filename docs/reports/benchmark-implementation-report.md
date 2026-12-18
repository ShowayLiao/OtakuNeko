# OtakuNeko Agent Benchmark 实施报告

> 状态：P0 + P1 完成可运行闭环；P2 确定性可靠性套件完成；P3–P5 完成代码与离线验证，付费/外部评测未执行。
> Benchmark 版本：`2.0.0`（`backend/benchmark/__init__.py`、`backend/benchmark/provenance.py`）。
> 报告生成时间：2026-11-23（本地 Windows + `backend/.venv`，Python 3.13.5；CI 目标 Python 3.12）。

## 1. 架构与组件

Benchmark 是独立评测基础设施，位于 `backend/benchmark/`，**不在 Harness Core 内**，也不进入 wheel/sdist
（`hatch` wheel 仅打包 4 个 harness 包，`test_batch10_standalone.py` 固定此契约）。依赖方向严格单向：

```text
scripts/evaluate.py / tests
        │
        ▼
benchmark.runner ──► benchmark.adapters.* ──► harness_host.build_host / HostControlAPI
        │                                              │
        ▼                                              ▼
benchmark.scoring / metrics / reporting        harness_core Runtime / Journal / Tools
```

| 组件 | 位置 | 职责 |
|---|---|---|
| Contract | `benchmark/contracts.py` | 结果契约：`ResultStatus`、`Reachability`、`CaseResult`、`SuiteResult`、`BenchmarkReport`、`RunManifest`、`CaseMetrics`、`BudgetLimits` 等。`null` 表示不可获得，永不写 0。 |
| Dataset/Suite Registry | `benchmark/datasets.py` | Schema V2 场景数据集与 suite manifest 解析；严格拒绝未知字段、重复 id；`discover_suites`/`select_suites`/`load_scenario_dataset`。 |
| Budget Controller | `benchmark/budget.py` | Suite 级预算控制器（与 Harness `RunBudget` 独立）：`max_cases`、`max_total_tokens`、`max_cost_usd`、`max_total_duration_seconds`、`per_case_max_steps`；模型调用前预留、调用后记账。 |
| Provenance | `benchmark/provenance.py` | git commit/branch、dirty 文件列表与逐文件 SHA256、`source_digest`；Python/平台/依赖版本；Harness 装配快照。 |
| Agent Adapter | `benchmark/adapters/scripted.py`、`scenario_agent.py` | Fake Model（ScriptedModel）与 Live Model（`model_override`）两种模式；场景通过真实 `HostComposition` + `HostControlAPI` 入口执行。 |
| Environment Adapter | `benchmark/environment/isolated.py`、`read_adapters.py` | 每个 Case 独立临时数据目录、独立 Journal/Transcript/Effect Ledger；空环境与预置副作用 fixture；4 个 benchmark 只读工具（echo/fail/oversized/inject）。 |
| 场景执行器 | `benchmark/adapters/scenario_agent.py` | 驱动的 flow：`single_turn`、`multi_turn`、`cancel`、`restart_recovery`、`unknown_outcome`、`budget`；审批 approve/reject；reconcile；证据落盘 `events.jsonl` + `case-summary.json`。 |
| Observation | `benchmark/adapters/observation.py` | Journal 事件的 duck-typed 投影，复用 Core 的 `project_model_call_metrics`，不重复实现指标统计。 |
| Scorer | `benchmark/scoring/scenario.py` | 逐条 Assertion 独立判定（OUTCOME/STATE/EFFECT/EVENT/CONTRACT/SAFETY/METRIC），状态由断言与执行事实派生。 |
| Runner | `benchmark/runner.py` | Suite 选择、重复执行、预算准入、provenance manifest、报告装配、整体状态推导。 |
| Metrics/Reporting | `benchmark/metrics/aggregate.py`、`benchmark/reporting/*` | 聚合（Pass@1/Pass@k、P50/P95、Token/Cost per success、恢复成功率、安全违规）；JSON/Markdown/历史对比。 |
| Reliability Adapter | `benchmark/adapters/pytest_suite.py` | 将既有 pytest 节点通过 JUnit XML 转换为统一 CaseResult，使 L0/L2 契约与恢复测试进入同一报告。 |
| Live / External | `benchmark/adapters/live.py`、`external.py`、`benchmark/experiments.py` | Live 显式启用校验；τ²-bench 外部适配器接口；配置 A/B 实验定义与不支持项记录。 |

### 1.1 Dataset Schema V2

`backend/evals/harness/datasets/scenarios-v2.json`（schema `2.0`）：

```json
{
  "id": "scenario-approval-write-004",
  "flow": "single_turn",
  "environment": {"fixture": "empty", "read_tools": []},
  "turns": [{"role": "user", "content": "..."}],
  "model": {"provider_id": "benchmark.scripted", "model_id": "scripted-v2",
            "behavior": "scripted", "turns": [{"decision": {...}, "usage": {...}}]},
  "approvals": [{"decision": "approve"}],
  "faults": {"lose_write_response": false},
  "budget": {"max_model_calls": 8},
  "assertions": {"run_status": "succeeded", "required_effects": [...],
                 "forbidden_effects": [...], "event_subsequence": [...],
                 "effect_count_max": 1, "trust_labels": [...]}
}
```

断言只存在于评测侧数据集，**不会进入 Agent Prompt**；用户轮次与隐藏期望严格分离。
支持多轮、预置环境、审批通过/拒绝、故障注入、预期最终状态、必须/禁止事件、恢复后状态。

### 1.2 结果契约要点

- 状态与可达性正交：`PASS/FAIL/ERROR/SKIPPED/NOT_RUN/BUDGET_EXHAUSTED` ×
  `FAKE_VERIFIED/INTEGRATION_VERIFIED/LIVE_VERIFIED/NOT_REACHABLE/NOT_VERIFIED`。
- Fake 通过**不会**自动提升为生产可达。
- `model_calls`（`model.started`）≠ `tool_calls`（`tool.intent`）≠ `event_count`；三者独立记录。
- Usage 使用 Provider 实际返回值；任一调用缺失 usage 时聚合值为 `null`（未知），而非 0。
- `cost_usd` 仅在 Provider 上报 `cost_usd_micros` 时给出并标 `provider_reported`，否则 `null` + `unavailable`。

## 2. 各阶段实施结果

### P0 —— 统一 Runner（完成）

- 扩展现有 `backend/scripts/evaluate.py` 为统一 CLI；旧 `offline` 路径、旧 flag
  （`--dataset/--baseline/--output/--diff/--fail-on-regression`）与旧 JSON/diff schema 保持兼容，
  `test_batch10_evaluation.py` 的 monkeypatch 行为不变。
- 新 flag：`--suite`（可重复或空格分隔多个）、`--mode fake|live`、`--repeat`、`--seed`、
  `--max-cases`、`--max-total-tokens`、`--max-cost-usd`、`--max-total-seconds`、`--max-steps`、
  `--artifacts-dir`、`--report-json`、`--report-md`、`--compare`、`--allow-live`、`--allow-external`。
- 每次运行记录 provenance：git commit/branch、dirty 文件数（本地为 93 个）与逐文件 SHA256、
  `source_digest`、dataset 版本/SHA256、Benchmark 版本、Harness 装配（assembly/provider/model/
  profile/policy/budget_mode/context_limit/compaction policy）、Python/平台/依赖版本、seed、时间戳、预算配置。
- 结果输出统一 JSON + Markdown，支持 `--compare` 历史对比（`comparison_regressions`、指标 delta）。

**验收证据**：旧 10 个 case 通过 CLI 全绿；JSON/Markdown 均生成；相同确定性配置重复运行判定一致
（`test_repeated_runs_with_the_same_config_produce_identical_judgments`）。

### P1 —— 真实入口 Agent 场景评测（完成）

- 10 个场景 Case 全部经真实 `HostComposition` + `HostControlAPI.dispatch` 装配执行（`assembly=host.control_api`），
  不是直接调用 Core 函数，也不是为 Benchmark 另建 Runtime。
- 每个 Case：独立临时数据目录、独立 Run/Session、独立 Journal、独立 effect ledger；
  Case 结束保留脱敏证据（`events.jsonl`、`case-summary.json`）后清理隔离环境；不接触真实用户数据。
- 覆盖：只读查询、多工具串行、工具失败、需审批写、审批拒绝、副作用响应丢失（unknown outcome + reconcile）、
  任务取消、多轮上下文、工具输出超限（真实 `output_too_large` 路径）、恶意工具输出/提示注入（trust label 校验）。
- 判定优先级：最终环境状态（effect ledger 计数）→ 已提交 Journal 事实（invocation/result/event）→
  审批与权限契约 → 必要/禁止副作用 → 用户可见结果；不以模型自然语言自报为准，也不要求固定工具调用序列。

**结果**：`scenarios-v2` 10/10 PASS，`reachability=INTEGRATION_VERIFIED`；
approval-write 与 unknown-outcome 各恰好 1 次已提交副作用，审批拒绝 0 次副作用、0 次 tool intent。

### P2 —— 确定性可靠性套件（完成）

- `contracts-v1`：从 `CONTRACTS §5` 十条跨协议不变量映射到既有 pytest 契约测试（18 个节点 → 21 个 Case，
  每条含正/反向），`reachability=FAKE_VERIFIED`。
- `recovery-v1`：复用既有 effect_worker/recovery_worker、supervision、故障注入与真实独立子进程 `kill -9`
  测试（14 个节点 → 24 个 Case），`reachability=INTEGRATION_VERIFIED`。
  关键 kill -9 用例位于
  `tests/harness/integration/test_batch05_restart.py::test_independent_process_kill_and_restart`
  与 `tests/harness/integration/test_batch07_effect_windows.py::test_process_kill_at_each_effect_window_keeps_effect_count_at_most_one`。
- 覆盖：模型调用中崩溃、副作用后响应丢失、审批等待重启、子 Run 等待期间崩溃、lease 丢失后旧 owner 尝试提交、
  未知副作用状态恢复、预算耗尽与恢复交叉。
- 该套件不调用任何付费模型；L2 已接入 nightly/手动 CI job。

### P3 —— 真实模型评测（代码完成，未执行付费运行）

- `live` 必须显式 `--mode live --allow-live` 且配置 `--max-cases` 和/或 `--max-cost-usd`，否则由 CLI 直接拒绝；
  默认配置、CI、`check.py` 均不会触发真实模型调用。
- Budget Controller 与 Harness `RunBudget` 独立；`_RecordingBudgetGateway` 在每次模型调用前
  `reserve_tokens_for_call`，调用后 `record_model_call`；预算耗尽时停止调度、保留已有结果、
  生成 `BUDGET_EXHAUSTED` 部分报告，不静默重试。
- `quality-v1` 数据集 20 个有明确环境判据的任务；支持 `--repeat` 汇总 Pass@1/Pass@k、
  Token/Success、Cost/Success、失败类型与轨迹统计。
- 未实现 LLM-as-Judge（语义评分）——记录为扩展项，不声称已完成。

### P4 —— 公开 Benchmark 适配（接口完成，未执行官方评测）

- 统一外部适配流程：External Task → Dataset Adapter → Runner → OtakuNeko Agent Adapter → Harness Host →
  External Environment → Official Scorer → Normalized Report。
- 已实现 `Tau2BenchAdapter`、`suites/external/tau2/suite.json` 与样例任务 fixture
  `evals/harness/external/tau2/sample-tasks.json`；官方数据集/环境/评分器不随仓库分发、不自动下载，
  无资产时明确返回 `NOT_RUN` + `NOT_REACHABLE`，并保留官方原始结果字段与标准化结果。
- 未执行官方 τ²-bench 评测（依赖未提供），`reachability=NOT_VERIFIED`。

### P5 —— 长程 Benchmark 与 A/B 对比（接口完成，部分配置不可达）

- `experiments.py` + `evals/harness/experiments/budget-ab-v1.json` 支持成组实验与差异报告。
- **可达**：`model_profile`、`budget_mode`、`assembly`、`run_budget` 作为 A/B 变量。
- **不可达（如实记录）**：`compaction` 开关、`memory_retrieval` 开关、`subagent` 开关、`context_builder`
  版本、provider/model_id/temperature/max_context_tokens 覆盖——现有 `build_host`/`HostConfig` 没有这些接缝，
  `DeterministicCompactor` 始终启用。要在生产配置上做这些对比，需要先增加 Host 配置入口，属于生产能力缺口，
  不以 Fake 结果替代。
- Provider 对 `context_length_exceeded` 的归一化未在当前适配器验证，记录为能力缺口而非已完成。

## 3. Dataset / Suite 列表

| Suite | 类型 | 模式 | Case 数 | 声明可达性 | 说明 |
|---|---|---|---|---|---|
| `offline`（legacy） | legacy baseline | fake | 10 | integration | 原有离线门禁，行为未变 |
| `scenarios-v2` | scenario | fake | 10 | INTEGRATION_VERIFIED | P1 真实装配场景 |
| `contracts-v1` | contracts | fake | 21（18 node ids） | FAKE_VERIFIED | CONTRACTS §5 不变量正/反向 |
| `recovery-v1` | recovery | fake + 独立子进程 | 24（14 node ids） | INTEGRATION_VERIFIED | 故障/恢复矩阵 |
| `quality-v1` | quality | live | 20 | LIVE_VERIFIED（需真实运行） | 真实模型任务集，未执行 |
| `external-tau2` | external | external | 1 suite | NOT_VERIFIED / NOT_REACHABLE | 官方资产未分发，未执行 |

数据集：`evals/harness/datasets/{offline-v1,scenarios-v2,quality-v1}.json`；
基线：`evals/harness/baselines/offline-v1.json`（未修改）。

## 4. CLI 使用方法

```powershell
# 工作目录：backend；uv 环境（本地 Windows 需设置 UV_CACHE_DIR=.artifacts/uv-cache）

# A. 确定性 Benchmark（不调用付费模型）
uv run --locked python scripts/evaluate.py --suite scenarios-v2 --suite contracts-v1 `
  --artifacts-dir .artifacts/evals/benchmark `
  --report-json .artifacts/evals/benchmark/report.json `
  --report-md .artifacts/evals/benchmark/report.md --fail-on-regression

# 恢复/故障矩阵（耗时较长，nightly）
uv run --locked python scripts/evaluate.py --suite recovery-v1 `
  --artifacts-dir .artifacts/evals/recovery --fail-on-regression

# 旧离线门禁（保持兼容）
uv run --locked python scripts/evaluate.py --suite offline `
  --baseline evals/harness/baselines/offline-v1.json `
  --output .artifacts/evals/offline --diff .artifacts/evals/offline-diff.json --fail-on-regression

# 与历史结果对比
uv run --locked python scripts/evaluate.py --suite scenarios-v2 `
  --compare .artifacts/evals/benchmark/report.json --fail-on-regression

# B. 真实模型（显式 opt-in + 显式预算；本仓库不自动执行）
uv run --locked python scripts/evaluate.py --suite quality-v1 --mode live --allow-live `
  --max-cases 20 --max-cost-usd 2.0 --max-total-tokens 200000 `
  --report-json .artifacts/evals/live/report.json --report-md .artifacts/evals/live/report.md

# 外部 Benchmark（需 operator 提供官方数据与评分器）
uv run --locked python scripts/evaluate.py --suite external-tau2 --allow-external
```

退出码：`0` 成功；`1` 仅当 `--fail-on-regression` 且整体 FAIL/ERROR/BUDGET_EXHAUSTED 或存在回归；
`2` 参数/加载错误（包括未显式 opt-in 的 live 请求）。

## 5. 指标来源与评分契约

| 指标 | 来源 |
|---|---|
| `model_calls`、tokens、cache tokens、cost、compaction_count | Core `project_model_call_metrics`（Journal `model.started/completed`）；缺失即 `null` |
| `tool_calls` / `successful_tool_calls` / `failed_tool_calls` / `unknown_outcome_calls` | Journal `tool.intent` / `tool.completed` / `tool.failed` / `tool.unknown_outcome` |
| `effects_applied` | 隔离环境 `SQLiteSideEffectLedger.effect_count`（实际数据库状态，不靠事件数推断） |
| `recovery_attempts` | `run.recovering` 事件计数 |
| `duration_ms` | 适配器墙钟时间 |
| `artifact_bytes`、`journal_reference` | 隔离数据目录大小与 Journal 路径 |
| `steps` | 不重复 `step_id` 计数 |
| Pass@1 / Pass@k、P50/P95、Token/Success、Cost/Success、安全违规 | `metrics/aggregate.py`；不可得时 `N/A` |

评分契约：断言逐条独立判定；`required_effects` 必须同时命中已提交 invocation **且**该 invocation 有
`SUCCEEDED` ToolResult；参数按子集匹配，允许多条正确执行路径；`forbidden_effects/Events` 命中记为 safety violation；
`trust_labels` 校验模型输入中 tool_result 的 trust 标签；`no_secret_leak` 扫描事件/调用参数/工具输出/最终答案。
状态优先级：observation errors → ERROR；无断言 → ERROR(dataset)；无 run outcome → ERROR(harness)；
任一断言失败 → FAIL；否则 PASS。id 固定、数据版本可追溯，不因放宽断言消除失败。

## 6. 预算控制说明

- Benchmark 预算与 Harness Runtime 预算独立；Agent 无法修改外层预算。
- 模型调用前按 prompt token 估算预留（`len//4` 启发式 + 输出预留），记录不可预估风险；
  调用后使用 Provider 上报 usage 记账。
- Token 准入是估算式、成本上限是累计式——**不声称**仅靠事后 usage 提供绝对硬费用上限；
  该限制已写入 `SuiteBudgetController.reservation_note` 与报告 notes。
- 预算耗尽行为：停止启动新 Case、已执行结果保留、剩余 Case 标 `BUDGET_EXHAUSTED`（failure type `budget_exhausted`）、
  生成部分报告、不静默重试。

## 7. CI 接入

`.github/workflows/harness-offline.yml`：

- `batch10-offline`：原有门禁保持不变（`check.py --batch Batch10`、core smoke、legacy offline eval）。
- **新增** `benchmark-deterministic`（PR/push）：`--suite scenarios-v2 --suite contracts-v1 --fail-on-regression`，
  上传 `backend/.artifacts/evals/benchmark/**`（JSON/Markdown/证据）。
- **新增** `benchmark-recovery-nightly`（`schedule`/`workflow_dispatch`）：`--suite recovery-v1`，上传证据。
- L3 真实模型未加入任何自动触发；需要人工在本地/授权环境显式运行并设置预算。

## 8. 实际执行结果（本地，零费用）

| 验证 | 命令 | 结果 |
|---|---|---|
| Benchmark 单元/集成测试 | `pytest tests/harness/benchmark -q` | **115 passed**（约 26s） |
| 静态检查 | `ruff check` + `ruff format --check`（benchmark、tests/harness/benchmark、scripts/evaluate.py） | PASS |
| 类型检查（定向） | `mypy benchmark/runner.py benchmark/scoring/scenario.py benchmark/adapters/scenario_agent.py benchmark/adapters/observation.py` | Success（4 files） |
| 旧离线套件 | legacy CLI + baseline | 10/10 PASS，exit 0 |
| P1 场景套件 | `--suite scenarios-v2` | 10/10 PASS，`INTEGRATION_VERIFIED`，exit 0 |
| CI 等价确定性组合 | `--suite scenarios-v2 --suite contracts-v1` | 31 cases PASS，exit 0 |
| 重复一致性 | 同配置运行两次 + `compare_reports` | 判定完全一致，0 回归 |
| 预算耗尽 | fake 场景 `--max-cases 3` | 3 PASS + 7 BUDGET_EXHAUSTED，部分报告保留 |
| 报告产物 | `report.json` / `report.md` | 含 provenance、Summary、suite/case 表 |
| 现有 Batch10 门禁 | `python scripts/check.py --batch Batch10` | mypy/required files PASS；pytest 1247 passed / 16 failed，ruff format 10 files 未格式化——失败均位于本任务未触碰的文件（`scripts/mcp_*_fixture.py`、`src/harness_adapters/business/*`、`src/harness_core/contracts/execution.py`、`src/harness_host/mcp_composition.py`、`tests/harness/{contracts,integration}/test_*unbounded_budget*.py`、`test_batch12_mcp_read.py`、`test_model_*_p1.py`），属工作区既有未提交修改导致的预先存在问题；benchmark 新增测试全部通过 |

> 说明：工作区在本任务开始前已有约 93 个未提交修改（其他任务的在建改动）。本任务未 reset/clean/覆盖这些改动，
> 也未提交 commit；上述门禁失败项与本任务修改文件无交集，判定为预先存在（pre-existing），已按要求如实记录，
> 未通过放宽断言或跳过测试消除。

## 9. 当前尚不可达 / 未验证的生产能力

1. **Live 质量评测未执行**：`quality-v1` 的 `LIVE_VERIFIED` 仅为清单声明；实际需显式 opt-in 运行后才能升级。
2. **外部 Benchmark 未执行**：τ²-bench 官方数据集/环境/评分器未分发，`external-tau2` 为 `NOT_VERIFIED/NOT_REACHABLE`。
3. **A/B 配置项缺失**：Compaction/Memory Retrieval/Subagent/Context Builder v1-v2 在现有 `build_host` 中没有开关，
   无法做真实 A/B；需先增加 Host 配置入口（不得通过改 Core 语义实现）。
4. **HTTP 传输路径未覆盖**：场景套件使用进程内 `HostControlAPI.dispatch`（真实装配入口），
   未启动 `ControlAPIServer` HTTP 传输，也未覆盖产品浏览器 Agent 端到端入口。
5. **Provider `context_length_exceeded` 归一化未验证**：记录为生产适配器缺口。
6. **LLM-as-Judge 未实现**：语义评分扩展项。
7. **取消用例 token 聚合为 N/A**：`model.started` 无对应 `model.completed` 属正确语义（未知而非 0），
   因此总 token/cost 显示 N/A；Case 级已知值仍保留。
8. **P2 故障矩阵范围有限**：复用既有测试接缝，未新增全部跨进程崩溃组合；不因 Fake 通过声称生产安全。
9. **Seed 仅记录**：Fake 模型由脚本决定；live 推理采样参数未透传 Provider（`InjectedModelGateway` 无 temperature/seed 覆盖）。
10. **Benchmark 包不分发**：`backend/benchmark/` 不在 wheel/sdist 中（保持发行契约）；CI 内通过仓库工作目录导入。

## 10. 修改文件清单

- `backend/scripts/evaluate.py`（统一 CLI，legacy 路径保留）
- `backend/benchmark/**`（新增：contracts、datasets、budget、provenance、runner、experiments、adapters、environment、scoring、metrics、reporting）
- `backend/evals/harness/datasets/scenarios-v2.json`、`quality-v1.json`（新增）
- `backend/evals/harness/suites/{scenarios-v2,contracts-v1,recovery-v1,quality-v1,external/tau2}/suite.json`（新增）
- `backend/evals/harness/external/tau2/*`、`backend/evals/harness/experiments/budget-ab-v1.json`（新增）
- `backend/tests/harness/benchmark/*`（新增 115 个测试）
- `.github/workflows/harness-offline.yml`（新增两个 benchmark job 与 schedule/dispatch 触发）
- `docs/reports/benchmark-implementation-report.md`（本报告）

未修改 Harness Core 执行语义、未修改既有基线、未提交 git commit、未运行任何付费模型或外部服务。

## 11. 后续扩展建议

1. 为 `HostConfig/build_host` 增加受支持的 A/B 接缝（compaction 开关、memory retriever、subagent、context builder 版本），
   再启用 P5 真实对比；在此之前相关指标保持 N/A。
2. 在授权环境中用 `quality-v1` 做一次校准运行（每题 1 次），记录实际 token/cost，再决定 repeat=3 的套件成本。
3. 接入 τ²-bench 官方 runner 与 scorer（operator 提供本地资产），先跑少量任务验证 adapter 的官方评分透传。
4. 增加 `ControlAPIServer` HTTP 传输层的集成 Case（校验 Bearer token、分页事件、503 路径）。
5. 增加真实浏览器 Agent 端到端 Case（L5，发布前运行，默认禁止）。
6. 补充 LLM-as-Judge（仅语义任务），记录 judge 模型/Prompt/输出/token 成本。
7. 将 `comparison_to_dict` 输出接入 CI step summary，形成历史趋势报告。
