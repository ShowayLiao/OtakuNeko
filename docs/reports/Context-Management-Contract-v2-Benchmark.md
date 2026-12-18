# Context Management Contract v2 Benchmark（Ctx-P7）报告

> 批次：Ctx-P7（`task-18` rev4）/ HEAD `bde3333`（工作树 dirty，未 commit）/ 日期：2026-12-10
> 范围：context-v2 场景数据集与 suite、benchmark 扩展、内容寻址基线、生产 Host 观测装配（P6 复核 N5）、§16 覆盖矩阵与文档同步。
> 边界：未修改 `backend/evals/harness/datasets/context-v1.json`、`backend/evals/harness/baselines/context-v1/`（`git diff -- evals` 为空）、Core 语义、`context-input-v6` hash、既有 Journal event payload/ADR-0026 白名单、`build_metadata["compaction"]`、Inspector 前端/API；未 commit。

## 1. 结论

1. **context-v2 验收数据集落地**：`context-v2.json`（schema 2.1，12 个场景 D01–D12，重复样本展开后 14 个 run）与 `suites/context-v2/suite.json`（`replaces=context-v1`）可用；离线 full profile `context run` 实测 **14/14 PASS、0 failed、attempts=38**。
2. **内容寻址基线已发布**：`backend/evals/harness/baselines/context-v2/a680…`（与来源 run 逐项一致；`context compare` 对同配置候选 **compatible、differences=[]、regressions=[]、exit 0**）；context-v1 基线按计划保留为历史参照、声明不可与 v2 结果直接比较。
3. **benchmark 最小扩展完成**：`ContextCaseSpec`/dataset 解析新增 `expect_instruction_components`、`expect_mailbox_source`、`expect_dedupe`、`expect_compaction_strategies`、`host_hooks=memory|contributor|mailbox|dedupe|none`、`summary_mode=covered|not_covered|llm_summary` 等字段；runner 增加对应断言与 suite manifest 的 `replaces` 透传；context-v1 默认行为零回归（既有 benchmark 测试全部 PASS）。
4. **P6 复核 N5 闭环**：`build_host`/`build_approval_lifecycle` 新增 `context_observers` 参数，生产 Host 可装配 5 个只读 Context 观测锚点；新增 Host→Run E2E 测试证明注册、失败隔离与“重建 Host 不重放旧观测”。
5. **§16 矩阵**：按任务书 15 条验收项逐条给出（见 §4）；10 条 COVERED（固定多轮/工具执行/两类注入/去重/压缩投影/权限边界/usage 分列/基线可比较等），5 条 NOT COVERED offline 并逐条给出既有替代证据；本地稳定前缀分析与缓存证据边界另见 §5.2/§7，未验证项按 NOT RUN 记录（见 §7）。
6. **验证**：定向 38 passed；全量 `tests/harness` **1974 passed / 4 skipped**；ruff/check/format、mypy 全绿；`check.py --batch Ctx-P7` 11 阶段全 PASS、`GATE_EXIT=0`（1974 passed / 4 skipped，见 §5.8）。

## 2. 交付物与标识

### 2.1 数据集

| 项 | 值 |
| --- | --- |
| 路径 | `backend/evals/harness/datasets/context-v2.json` |
| schema / dataset_id / version | `2.1` / `context-v2` / `1.0.0` |
| 场景数 / 展开样本数 | 12（D01–D12）/ 14（D11、D12 各 `repeat=2`） |
| sha256 | `bc1cc9a71d6c220b1780c842baee2c112c8ef7ad099d3f4f66d4dd5077ddf6c7`（文件字节；`doctor` 输出的 `dataset.load sha256=9baf311c…` 为规范化 JSON 主体哈希，口径不同） |
| fixtures | `fixture.answer`、`fixture.memory_note`、`fixture.contributor_fragment`、`fixture.history_seed`、`fixture.large_query`、`fixture.library_entry`、`fixture.mailbox_v1`（7；catalog 加法扩展，v1 数据集未改） |

### 2.2 Suite

| 项 | 值 |
| --- | --- |
| 路径 | `backend/evals/harness/suites/context-v2/suite.json` |
| suite_id / version / kind | `context-v2` / `1.0.0` / `CONTEXT` |
| mode / assembly / profiles | `fake`（离线）/ `host.control_api` / `standard`、`full` |
| replaces | `context-v1`（v1 suite 保留，不删除） |
| 预算 | `max_cases=12` |
| sha256 | `3357b6b37b06d871bf35946d8225577730efaaf3327a8078472009dd3539e552` |

### 2.3 内容寻址基线

| 项 | 值 |
| --- | --- |
| 目录 | `backend/evals/harness/baselines/context-v2/3f2b4f472dabb9b82ab900b0a76c2359404cd8a0eb819c7b3934483c0ccb8dde/` |
| baseline_id | `3f2b4f472dabb9b82ab900b0a76c2359404cd8a0eb819c7b3934483c0ccb8dde` |
| manifest.json sha256 | `5fe5736ee1cf9ac71aac3427f8aa31449d038fff64aaca6e87f14cab948fbe15` |
| context-report.json sha256 | `8a37f41b9f0b9d34ff9ce653d4c7fb7545ce59d4a056cf3e9def1a3919b63fc6` |
| sample_state | `attempts=38`, `case_count=14`, `complete=true`, `passed_cases=14`, `failed_cases=0`, `not_run_cases=0` |
| 标签 | `batch=ctx-p7`, `dataset=context-v2`（`--label KEY=VALUE` 形式） |
| 来源 run | `.artifacts/evals/benchmark/20261210T020905Z-eb61393e/context-v2/` |

> 口径声明：context-v1 基线（`…/baselines/context-v1/952f064e…`）按 P4/P5 既有记录保留为历史参照，**不可与 context-v2 结果直接比较**；v2 比较只使用 v2 基线。
>
> 完整性口径：`baseline_id` 由含 `generated_at`/`source` 的 canonical manifest 计算，属内容寻址但**不保证 run 级可复现**（同配置重发布 id 会变化），比较以 `context compare` 语义为准；`SHA256SUMS`/`result_files` 不含 `manifest.json` 自身（11 复核 N6/N7）。

### 2.4 代码与测试改动

| 文件 | 改动 |
| --- | --- |
| `backend/benchmark/datasets.py` | `ContextCaseSpec` 增 `expect_mailbox_source`/`expect_compaction_strategies`/`expect_instruction_components`/`expect_dedupe`/`expect_snip`/`expect_collapse` 等（:252-264）；`_CONTEXT_SPEC_KEYS`（:785-806）、`_HOST_HOOKS`（:835）、`_SUMMARY_MODES`（:836）、解析与校验（:905-980）；suite manifest `replaces` |
| `backend/benchmark/context_scenario.py` | `FIXTURE_MAILBOX_V1`（:109-133，active/superseded/deprecated/removed 四条目）；catalog 加法项（:151）；`FixtureMailboxContributor`（:747）；`fixture_host_kwargs` 的 `mailbox`/`dedupe` 分支（:828-881）；local profile `source_allowlist` 含 `mailbox`（:821） |
| `backend/benchmark/context_runner.py` | `_context_assertions` 新增 mailbox 投影（:369）、指令组件（:410）、去重（:448）、压缩策略（:611-626）断言；suite manifest `replaces` 写入 report manifest（:858）；`_suite_assertions`（:1021） |
| `backend/src/harness_host/composition.py` | N5：`build_approval_lifecycle`/`build_host` 新增 `context_observers` 参数（:244、:402）；按 5 个锚点为每个 observer 注册独立 extension（`extension_id=f"{observer_id}:{point.value}"`，:361；:423 透传） |
| `backend/tests/harness/benchmark/test_context_v2_benchmark.py` | 新增 5 tests：dataset/suite manifest 校验、full profile 实测断言、CLI list、v1 历史基线不变、published baseline resolve+compare 可复现（compatible / differences=[] / regressions=[]） |
| `backend/tests/harness/integration/test_core_v2_context_observation.py` | 新增 4 tests：Host 5 锚点注册 + 真实 Run 观测、observer 失败隔离、无效 observer fail-closed、Host 重建不重放旧观测 |
| `backend/tests/harness/benchmark/test_context_benchmark.py` | 既有 v1 数据集 fixtures 断言改为 `catalog - {"fixture.mailbox_v1"}`（加法扩展，不弱化 v1 严格性；dataset 未改） |

已知偏差与命名说明：N5 Host 观察者装配采用「每 observer × 每锚点一个独立 extension_id」（`extension_id=f"{observer_id}:{point.value}"`）以适配 Kernel 注册模型（标准形式为每 observer 一个扩展、锚点参数化）；行为等价，见 §6 D5。N6：P6 测试 `test_real_model_path_emits_all_five_anchors` 重命名为 `test_real_model_path_emits_five_anchors_and_compaction_anchors`（断言未弱化，5 锚点 + 压缩锚点仍完整断言）。

## 3. 场景总表（D01–D12）

| Case | 标题 | flow | 用户轮/模型轮 | 注入/断言要点 | 覆盖 §16 |
| --- | --- | --- | --- | --- | --- |
| D01 | 固定多轮对话（同 Session 三轮） | multi_turn | 3/3 | `expect_turn_ids` | 1 |
| D02 | 固定 Agent 工具执行（memory→media→library） | single_turn | 1/4 | `expected_tools=memory_search,media_search,library_query`、`expect_turn_ids` | 2 |
| D03 | 静态指令组件与半静态 Memory 注入（第二轮回读） | multi_turn | 2/2 | `host_hooks=memory`、`fixture.memory_note`、`expect_memory_source`、`expect_instruction_components` | 3 |
| D04 | 动态尾部注入（run-budget 控制块，窗口 1000/200） | single_turn | 1/2 | `expect_runtime_control`、`expect_budget_notice_change`、`expected_tools=media_search` | 4 |
| D05 | Mailbox 投影输入模拟（仅 active 条目注入） | single_turn | 1/1 | `host_hooks=mailbox`、`expect_mailbox_source`、`mailbox_present_refs=mailbox-active-1`、`mailbox_absent_refs`（superseded/deprecated/removed） | 5 |
| D06 | 上下文去重（同 source ref 重复贡献只绑定一次） | single_turn | 1/1 | `host_hooks=dedupe`、`expect_dedupe`、`expect_contributor_source` | 6 |
| D07 | 紧窗口确定性压缩（历史窗口有界，extractive 路径） | multi_turn | 8/8 | `context_window_limit=1900`、`expect_compaction`、`expect_compaction_strategies=extractive-v1` | 8 |
| D08 | Microcompact：默认窗口确定性压缩 | multi_turn | 3/3 | `expect_compaction`、`extractive-v1`、`expect_turn_ids` | 8 |
| D09 | 紧窗口短轮次（L3 离线不可达；无 context 断言，仅运行级检查） | multi_turn | 8/8 | `context_window_limit=1400`、`expect_turn_ids=false`（记录性：无 context 断言，见 §4 第 9 行；不宣称窗口有界） | 9（记录） |
| D10 | 权限撤销与作用域隔离（隐藏工具被拒绝） | single_turn | 1/2 | 模型请求 `media_search`（隐藏）、`expect_tool_rejection`、`expected_tools=memory_search` | 13 |
| D11 | Usage 分列记录（重复两次） | single_turn | 1/1（repeat=2） | `expect_usage_recorded`；真实 usage 与估算分列（§5.2） | 14 |
| D12 | 稳定请求身份（重复请求 request 指纹一致） | single_turn | 1/1（repeat=2） | `expect_stable_identity`、suite 级 `repeat.determinism.D12` | 14/16 |

## 4. 契约 §16 覆盖矩阵

> 口径：COVERED = 本批离线 benchmark 实测断言通过；NOT COVERED offline = 离线确定性 Host 组合无法稳定触发，按任务书要求给出**现有替代证据**，不宣称覆盖；NOT RUN = 需要真实 Provider/付费环境或本批范围外。

| # | §16 验收项 | 状态 | 证据 / 替代证据 |
| --- | --- | --- | --- |
| 1 | 固定多轮对话 | **COVERED** | D01 `expect_turn_ids`（同 Session 三轮） |
| 2 | 固定 Agent 工具执行 | **COVERED** | D02 `expected_tools` 三类只读工具全调用 |
| 3 | 静态及半静态 Hook 注入 | **COVERED** | D03 指令组件 `expect_instruction_components` + 半静态 memory 注入 `expect_memory_source` |
| 4 | 动态尾部注入 | **COVERED** | D04 `expect_runtime_control` + `context.budget_notice_changed` |
| 5 | Mailbox 原生消息模拟 | **COVERED**（离线脚本投影） | D05 active 注入、superseded/deprecated/removed 不注入（`mailbox_absent_refs`）；类型层 P1 预留，非 Mailbox 路由实现 |
| 6 | 上下文去重 | **COVERED** | D06 `expect_dedupe`（同 source ref 只绑定一次） |
| 7 | Snip | **NOT COVERED offline** | 离线确定性路径先走 extractive；替代：`tests/harness/context/test_context_management_v1_compaction.py::test_snip_replaces_memory_component_with_placeholder_and_index`、`::test_snip_history_keeps_protocol_identity_and_excludes_remainder`、`::test_snips_and_collapse_are_deterministic_across_builds`；`tests/harness/security/test_context_compaction_retrieval.py` |
| 8 | Microcompact | **COVERED** | D07（`context_window_limit=1900`）、D08 默认窗口；`expect_compaction` + `strategies=extractive-v1` |
| 9 | Context Collapse | **NOT COVERED offline** | D09 无 context 断言（仅 case 级 run/model_calls 检查），"L3 未触发"仅记录、不作窗口有界证据；替代：`tests/harness/context/test_context_management_v1_compaction.py::test_collapse_replaces_one_turn_with_single_deterministic_block`、`::test_non_history_collapse_entry_merges_sorted_source_kinds`、`::test_destructive_fallback_is_explicit_and_keeps_nothing_indexed` |
| 10 | Autocompact | **NOT COVERED offline** | report `uncovered` 明示：Host 组合未暴露窗口/压缩旋钮以确定性驱动主动摘要；替代：`tests/harness/acceptance/test_core_v3_compaction_runtime.py`、`test_core_v3_compaction_recovery.py`（恢复/失败关闭）、`tests/harness/context/test_context_management_v1_trace.py::test_compaction_and_recovery_boundaries`；真实 LLM 摘要路径 NOT RUN |
| 11 | Search / Expand 恢复 | **NOT COVERED offline** | 替代：`tests/harness/security/test_context_compaction_retrieval.py`（授权检索/回读、越权拒绝）、`tests/harness/acceptance/test_core_v3_long_run_context.py::test_expand_recovers_precise_early_content_after_compaction` |
| 12 | 暂停、重试及崩溃恢复 | **NOT COVERED offline benchmark** | 替代：recovery-v1 suite（`tests/harness/benchmark/test_reliability_suites.py::test_recovery_suite_is_offline_integration_only`）、`tests/harness/integration/test_core_v2_observation_restart.py`、`tests/harness/integration/test_context_baseline.py`、`tests/harness/integration/test_batch05_restart.py`（既有恢复矩阵） |
| 13 | 权限撤销及作用域隔离 | **COVERED** | D10 隐藏工具被拒绝（`expect_tool_rejection`），可见工具仅 memory_search |
| 14 | 真实 Usage 与本地估算分别记录 | **COVERED（fake usage 分列）** / 真实 Provider NOT RUN | D11 `usage_complete_calls=38`、`total_input_tokens=4560`、`total_output_tokens=912` 与 `estimated_input_tokens=28008` 分列记录；provider 侧 Usage/缓存统计 NOT RUN |
| 15 | 性能基线保留与可比（context-v1 保留、context-v2 新基线、声明不可比） | **COVERED** | context-v1 基线保留；context-v2 基线 `a680…` 发布；`context compare` exit 0 / verdict=compatible / differences=[] / regressions=[]（§5.4）；v1 与 v2 不可直接比较的声明见 §2.3 与 §6 D3 |

> 说明：契约 §16 另含“本地稳定前缀分析不得作为真实缓存命中证据”这一证据边界项，本报告在 §5.2 与 §7 记录（`prefix_diagnostic_calls=24` 仅为本地诊断；`provider_cache_hit_*`/`cache_hit_ratio` 为 null，明确不作真实缓存证据），不列为场景覆盖行。

## 5. 命令与实测结果

> 全部在 `backend/` 执行；`$env:UV_CACHE_DIR=(Resolve-Path .).Path+'\.uv-cache'`；`uv run --locked`。

### 5.1 数据集与 suite

```
uv run --locked python .artifacts/gen_context_v2.py
GEN_EXIT=0        # 生成 context-v2.json + suites/context-v2/suite.json
```

### 5.2 context-v2 离线运行

```
uv run --locked python scripts/evaluate.py context run --suite context-v2 --mode offline --profile full
RUN_EXIT=0
总体 status=PASS，aggregates: case_count=14 / executed_cases=14 / passed_cases=14 / failed_cases=0
/ not_run_cases=0 / attempts=38 / total_input_tokens=4560 / total_output_tokens=912
/ usage_complete_calls=38 / estimated_input_tokens=28008 / compaction_events=5
/ compaction_observed_calls=5 / prefix_diagnostic_calls=24 / coverage.with_snapshot_pressure=0
suite_assertions: fixture.catalog_digest_matches=true（fixtures=7）、repeat.determinism.D11=true、repeat.determinism.D12=true
逐 case：D01–D10 各 PASS；D11×2 PASS；D12×2 PASS。
```

`uncovered`（report 自带，如实保留）：`C07 llm-summary compaction path` NOT COVERED（Host 组合未暴露窗口/压缩旋钮）；`live mode and real-provider replay` NOT RUN；离线脚本响应无 provider request evidence（`request_hash` 覆盖 0 属离线设计口径）。

本地稳定前缀分析（证据边界）：`prefix_diagnostic_calls=24`、`coverage.with_snapshot_pressure=0` 仅为本地前缀诊断；`provider_cache_hit_*` 与 `cache_hit_ratio` 均为 null，本批不将其作为真实缓存命中证据（契约 §16 边界项）。

逐 case 指标（v2 full profile，来源基线 run report；input/output 为 fake usage 记账，`estimated_input_tokens=28008` 为估算列）：

| Case | 样本展开 | attempts | input_tokens | output_tokens | compaction_events | 状态 |
| --- | --- | --- | --- | --- | --- | --- |
| D01 | 1 | 3 | 360 | 72 | 0 | PASS |
| D02 | 1 | 4 | 480 | 96 | 0 | PASS |
| D03 | 1 | 2 | 240 | 48 | 0 | PASS |
| D04 | 1 | 2 | 240 | 48 | 0 | PASS |
| D05 | 1 | 1 | 120 | 24 | 0 | PASS |
| D06 | 1 | 1 | 120 | 24 | 0 | PASS |
| D07 | 1 | 8 | 960 | 192 | 3 | PASS |
| D08 | 1 | 3 | 360 | 72 | 2 | PASS |
| D09 | 1 | 8 | 960 | 192 | 0 | PASS |
| D10 | 1 | 2 | 240 | 48 | 0 | PASS |
| D11 | 2（repeat=2） | 2 | 240 | 48 | 0 | PASS |
| D12 | 2（repeat=2） | 2 | 240 | 48 | 0 | PASS |
| 合计 | 14 | 38 | 4560 | 912 | 5 | 14/14 PASS |

### 5.3 发布内容寻址基线

```
uv run --locked python scripts/evaluate.py context baseline --suite context-v2 --mode offline \
  --profile full --baselines-root evals/harness/baselines/context-v2 \
  --label batch=ctx-p7 --label dataset=context-v2
EXIT=0
baseline_id=3f2b4f472dabb9b82ab900b0a76c2359404cd8a0eb819c7b3934483c0ccb8dde
sample_state: attempts=38 / case_count=14 / complete=true / passed_cases=14
```

### 5.4 基线与候选比较

```
uv run --locked python scripts/evaluate.py context compare \
  --baseline 3f2b4f472dabb9b82ab900b0a76c2359404cd8a0eb819c7b3934483c0ccb8dde \
  --candidate .artifacts/evals/benchmark/20261210T020905Z-eb61393e/context-v2 \
  --baselines-root evals/harness/baselines/context-v2
EXIT=0
verdict=compatible，compatible=true，differences=[]，regressions=[]，
deltas 全 0（attempts/pass_rate/tokens_per_success/total_input_tokens/total_output_tokens）。
```

### 5.5 定向测试

```
uv run --locked python -m pytest tests/harness/benchmark/test_context_v2_benchmark.py \
  tests/harness/integration/test_core_v2_context_observation.py \
  tests/harness/benchmark/test_context_benchmark.py \
  tests/harness/benchmark/test_context_baselines.py -q -p no:cacheprovider --basetemp=.artifacts/pytest-tmp
38 passed in 14.33s
EXIT=0
```

其中 `test_context_v2_benchmark.py` 的 CLI 用例同时覆盖 `list --suite context-v2` 与 `doctor --suite context-v2`（`dataset.fixture_digests`/`dataset.profiles`/`assembly.host_control_api` 为 PASS，`capture.request_evidence` 按设计为 NOT RUN，`doctor.exit=0`）。

### 5.6 全量回归

```
uv run --locked python -m pytest tests/harness -q -p no:cacheprovider --basetemp=.artifacts/pytest-tmp
1974 passed, 4 skipped in 215.59s
EXIT=0
```

4 个 skip = 2× `test_batch01_contracts` 历史 schema 版本 + 2× `test_deepseek_thinking_live`（需 `HARNESS_LIVE_MODEL_TESTS=1`，本批不调用真实 API）。

### 5.7 静态检查

```
uv run --locked python -m ruff check src tests      → All checks passed!  EXIT=0
uv run --locked python -m ruff format --check src tests → 802 files already formatted  EXIT=0
uv run --locked python -m mypy src/harness_core     → Success: no issues found in 111 source files  EXIT=0
```

### 5.8 统一门禁

```
cd backend
$env:UV_CACHE_DIR=(Resolve-Path .).Path+'\.uv-cache'
uv run --locked python scripts/check.py --batch Ctx-P7   # 日志 .artifacts/ctxp7-gate.log
GATE_EXIT=0；11 阶段全部 PASS
测定（门禁日志实摘）：
[PASS] required files
[PASS] ruff check (exit 0)          — All checks passed!
[PASS] ruff format --check (exit 0) — 465 files already formatted
[PASS] mypy (exit 0)                — Success: no issues found in 194 source files
[PASS] pytest (exit 0)              — 1974 passed, 4 skipped in 208.32s
[PASS] required tests executed
[PASS] build wheel (exit 0)
[PASS] harness wheel excludes business packages
[PASS] create isolated venv (exit 0)
[PASS] install wheel without index (exit 0)
[PASS] import installed wheel outside repo (exit 0)
overall: PASS
```

> 说明：§5.6 为全量 pytest（`tests/harness`）独立复跑口径；§5.8 门禁内 pytest 同口径复跑为 1974 passed / 4 skipped（208.32s，含 junit 生成/构建阶段），两者一致（新增 1 个 baseline compare 测试后由 1973→1974）。

### 5.9 context-v1 零回归证据

- `git diff -- evals` 为空（dataset/baselines/suites 的 v1 资产未修改）；`git status --porcelain -- evals/harness/datasets/context-v1.json evals/harness/baselines/context-v1 evals/harness/suites/context-v1` 无输出。
- `tests/harness/benchmark/test_context_benchmark.py`、`test_context_baselines.py` 全部 PASS（38 passed 组合，§5.5）；v1 run 语义未变。
- `backend/tests/harness/benchmark/test_context_v2_benchmark.py` 显式断言 v1 dataset_id/suite `replaces is None`/mode 不变。

### 5.10 与 context-v1 的不可比较口径

- context-v1（11 场景、`context-v1/1.0.0`、基线 `…/baselines/context-v1/952f064e…`）为历史验收基线，dataset/断言/suite 与 context-v2 不同，**两者结果不可直接比较**；v2 的 PASS/指标只对 v2 自身基线 `a680…` 判定。
- 比较工具不阻止跨套件调用，但使用约定为：v2 命令显式传 `--baselines-root evals/harness/baselines/context-v2`（见 §6 D4）；任何跨套件比较结论均不作为验收依据。

## 6. 设计裁决与偏差

1. **D1 dataset 场景粒度**：12 个 case，D11/D12 各 `repeat=2` → report 展开 14 个样本；`context run` 默认 full profile 运行全部 case。D11/D12 重复用于 usage 分列与请求身份稳定性的可观察证据。
2. **D2 fixture catalog 加法项**：`fixture.mailbox_v1` 只被 context-v2 引用，加入共享 catalog；v1 数据集不声明该 fixture，故 `test_context_benchmark.py` 的 v1 fixtures 断言改为 `catalog - {"fixture.mailbox_v1"}`（仍严格等值，未放宽 v1 数据集校验；`git diff -- evals` 为空）。
3. **D3 Snip/Collapse/Autocompact 离线不可达**：离线 scripted Host 组合下确定性路径优先 extractive，L1/L3 与主动 LLM 摘要无法稳定触发；按任务书要求 COVERED/NOT COVERED 如实标注并给出 P5/P6 既有替代证据，不修改引擎去“制造”覆盖。
4. **D4 baseline CLI 默认根**：`backend/benchmark/baselines.py:47` 的 `DEFAULT_BASELINES_ROOT` 仍硬编码历史 `context-v1` 目录（既有行为，未改）。首次发布若省略 `--baselines-root` 会把 v2 基线写入 v1 目录（已核实为未跟踪产物并删除）；本批及后续 v2 命令**必须显式传 `--baselines-root evals/harness/baselines/context-v2`**，报告中已记录该约定。
5. **D5 P6 N5 装配**：按 extension point 注册，`extension_id=f"{observer.observer_id}:{point.value}"` 满足 registry 全局唯一 ID；多个 observer 用 `order` 稳定排序、`singleton=False`；未改变空参数时既有 Host 行为（默认 `()`）。
6. **D6 文档同步**：契约 §19 全行终态 + §16 已知事项 + §19.1 Ctx-P7 行；计划 §9 勾选与落地补记；ADR-0038 Ctx-P7 补记；`batches.json` 第 41 批；`CONTRACTS.md` 一句同步（§8.4 benchmark 扩展）。契约中 P1–P6 历史状态与已知事项 1–20 不回退、不改写。
7. **D7 SUPERSEDE/REMOVE 语义记录（P6 复核转入项 C）**：P5 的 collapse 块在 `build_metadata`/`ContextOriginalIndex` 中以 `SUPERSEDE` 更新策略表达“新投影替代旧正文”，投影引擎化语义（引擎按 update_policy 执行 SUPERSEDE/REMOVE）**未实现、本批不改引擎**，仅记录于契约 §19 已知事项 16/P7 报告；Inspector 不据此推断。
8. **N6 测试命名/覆盖**：P7 新增/扩展测试按功能命名（`test_context_v2_*`、`test_core_v2_context_observation.py`），未复用 P6 已复核名称；P6 复核 N1–N4/N7/N8 不复修（Lead 已落盘勘误）。

## 7. 未验证项与 NOT RUN

- 真实 Provider 的 Usage/缓存命中、真实 SSE、长程付费运行：**NOT RUN**（无付费授权；沿用 C1–C5 号口径）。
- live/replay 模式：**NOT RUN**（offline suite 不构建真实 provider replay；report `uncovered` 已记录）。
- 离线脚本响应无 provider request evidence：`request_hash` 覆盖 0 属离线设计口径，不作真实请求证据。
- L1 Snip / L3 Collapse / L4 Autocompact 的 benchmark 场景：**NOT COVERED offline**（替代证据见 §4 第 7/9/10 行）；其中 Autocompact 真实 LLM 摘要路径 NOT RUN。
- SUPERSEDE/REMOVE 语义（P6 复核转入项 C，不改引擎）：动态来源按调用重新投影（新快照反映最新来源状态）；安全撤销经 `excluded_sources`/expiry 生效（既有 `tests/harness/security/test_context_revocation.py` 等）；块级 update-log 执行未实现，作为后续批次候选（契约 §19 已知事项 21）。
- Mailbox 路由/Agent Team：仅 P1 类型预留 + 离线投影模拟，**不实现路由**（契约 §8 边界）。
- Inspector 前端/API 消费：未做（ADR-0035 只读边界不变；`ContextTrace`/`ContextObservation` 为后续 Inspector 唯一来源）。
- 真实 Provider 下 14 阶段观测锚点的行为/开销：NOT RUN（离线 fake 路径已测）。

## 8. 文档同步与剩余边界

- 契约：§19 §1/§2.6/§9/§10/§15.1/§15.4/§16 等行更新为 Ctx-P7 终态（§16 行指向本报告 §4 矩阵）；§19 已知事项 20 后追加 Ctx-P7 已知事项（N5 已闭环、N-c SUPERSEDE/REMOVE 记录、baseline CLI 默认根约定、offline NOT COVERED 清单）；§19.1 新增 Ctx-P7 行（状态/门禁数字/N5 E2E 证据）。
- 计划：§9 四项勾选 + 落地补记（dataset 12 case / 14 sample、§16 矩阵结论、基线 id）。
- ADR-0038：Ctx-P7 落地补记（context-v2、基线、N5、§16 矩阵、NOT RUN）。
- `backend/scripts/batches.json`：第 41 批 `Ctx-P7`（required_files 含 dataset/suite/baseline/benchmark 三文件/composition/新测试/契约/计划/ADR/本报告；required_tests 为 4 个 v2/N5/benchmark 文件）。
- `CONTRACTS.md`：§8.4 追加一句 P7 增量说明（不改既有协议语义）。
- 剩余边界：真实 Provider 验证、Inspector 前端、durable 观测审计存储按 P6 已登记边界继续 NOT RUN/后置。

## 9. 收口核对（Ctx-P7 rev4）

1. **契约 §19 状态覆盖**：§19.1 批次状态表 P1–P7 七行全部有状态（P1–P6 保持“完成”/复核判定，P7 为“完成”）；§19 已知事项 1–21 逐条登记（本批新增/闭环：19 = P6 复核 N5 已在 P7 闭环；20 = N1–N4/N6 勘误记录；21 = 本批验收口径与未验证项）。无空白“待办”行。
2. **plan §10 门禁命令最终结果**：`GATE_EXIT=0`、11/11 阶段 PASS、pytest 1974 passed / 4 skipped（208.32s）；日志 `.artifacts/ctxp7-gate.log`。定向回归、全量、ruff/format、mypy 与门禁记录一致（§5.5–§5.8）。`plan §10` 还要求“报告必须记录命令/退出码/PASS/FAIL/NOT RUN 与未验证项原因”，本报告 §5/§7 已逐项满足。
3. **未 commit 工作树清单**（HEAD `bde3333`，未做任何 commit；`git status --porcelain` 实测 65 行 = 36 M + 29 ??）：
   - 已跟踪修改（M，36）：P1–P7 Core/Context/生命周期/契约、`harness_host/composition.py`、benchmark 扩展、既有测试期望、docs（契约/计划/ADR/报告）与 `scripts/batches.json`。
   - 未跟踪新增（??，29 项，目录按一项计）：`evals/harness/datasets/context-v2.json`、`evals/harness/suites/context-v2/`、`evals/harness/baselines/context-v2/<a680…>/`、新增 Core context/contracts/ports 模块、`backend/tests/harness/{context,lifecycle,…}` 新增测试与 7 个新增测试文件、`docs/reports/Context-Management-Contract-*.md`、契约/计划/ADR、`docs/audits/` 审计目录；另有与本次无关的既有未跟踪目录 `how-claude-code-works/`。`.artifacts/` 临时产物不入库。
4. **本批交付物核对**（task-18 rev4 八项）：dataset ✅、suite ✅、benchmark 最小扩展（默认 v1 行为不变）✅、内容寻址基线 ✅、新测试 5 tests + N5 E2E 4 tests ✅、本报告（15 行 §16 矩阵 + 逐 case 指标 + 收口核对）✅、文档同步（契约 §19/§19.1/头部状态行、plan §9、ADR-0038、batches 第 41 批、CONTRACTS.md §8.4）✅、验收边界（context-v1 零改动、无 commit）✅。
5. **收口判定**：Ctx-P7 交付完成；Ctx-P1–P7 契约 v1 实施在文档上全部闭环；本报告与 §19.1 为唯一完成依据。ctx-reviewer 独立复核（task-19）由 Lead 另行启动，本报告不替代其结论。
