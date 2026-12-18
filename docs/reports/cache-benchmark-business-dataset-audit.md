# Cache Benchmark 业务数据集 — P0 现状审计

- 日期：2026-12-06
- 审计范围：`backend/benchmark/`、`backend/src/harness_host/`、`backend/src/harness_core/`（只读相关契约）、`benchmarks/cache-v1/`、相关测试。
- 审计方式：实际读取源码与测试（非仅文档推断）。行号基于当前工作区（HEAD `ab2a197` + 在途未提交改动）。

## 1. 结论摘要

现有 Context Benchmark（Schema 2.1 + context runner + CLI + baseline/compare + gate/index）**足以复用**，无需新建 Cache Runner 或 Cache Runtime。但当前 `cache-v1` 只是占位数据集，执行机制存在以下真实缺陷：

| 缺陷 | 状态 | 影响 |
|---|---|---|
| Warmup 未实际执行（仅参数校验 + Manifest 记录） | 确认 | 缓存实验无真实预热，A/B 对照无效 |
| `request_interval_ms` 未实际等待 | 确认 | 连续请求无间隔控制 |
| CallRecord / 报告无 warmup↔measurement 阶段区分 | 确认 | 预热会污染测量，无法分别统计 |
| 无 per-case 缓存实验配置（预热对象/顺序/变异） | 确认 | 无法表达 CACHE-MUTATE-* / CROSS-SESSION 对照 |
| 业务工具与业务数据不可达（benchmark host 只注册 benchmark.* 与 3 个上下文占位工具） | 确认 | 媒体/收藏/Memory 业务 case 需 fixture 数据源扩展 |
| Context Window 硬编码 4096、无法配置 | 确认（`harness_host/composition.py:425-463`） | 长程/压缩实验只能靠填充大文本触发 |
| CallRecord 无每消息摘要、无前缀诊断字段 | 确认 | 无法回答“改哪个位置影响多少前缀” |
| 报告聚合无 warmup/measurement 分账、无 domain/profile 维度 | 确认 | 不满足 P6 报告要求 |
| 离线 suite 预算不覆盖模型调用（仅 live 路径有 `_LiveBudgetGateway`） | 确认 | P1.3 要求所有模式预算可观测 |

结论：**可通过 Schema 2.1 的兼容性可选字段扩展 + benchmark 层改动完成 P1–P7**，核心 Runtime/ContextBuilder/Adapter/Journal 契约不需要破坏性修改。

## 2. 14 项审计问题回答

### 2.1 Dataset Schema 2.1 能力
- 顶层键：`schema_version/dataset_id/version/title/description/cases/fixtures/profiles`；`fixtures` 为 `key -> string` 映射并逐个计算 SHA-256（`backend/benchmark/datasets.py:907-944`）。
- case 键（`_CASE_KEYS` + context 扩展，`datasets.py:332-351`）：`id/case_version/title/tags/environment/flow/model/turns/approvals/faults/budget/assertions/entry/assembly/notes/context`。
- `environment`：`fixture/read_tools/faults`（`datasets.py:353`）。
- `model`：`provider_id/model_id/behavior/turns`；每个 turn 为 `{decision, usage, latency_ms, safe_error}`；decision 支持 `final`（content/disposition）与 `invoke`（proposals[{capability_id, action_id, arguments}]）（`datasets.py:154-176, 438-475`）；usage 支持 input/output/cache_read/cache_write/cache_miss/reasoning/cost（`datasets.py:136-143`）。
- `flow` 枚举：`single_turn/multi_turn/cancel/restart_recovery/unknown_outcome/budget`（`datasets.py:48-49`）。
- assertions：task_success/run_status/observed_statuses/final_disposition/final_answer_contains(_not)/effects/event 序列/tool_calls_max/model_calls_max/trust_labels/no_secret_leak/recovery_observed/user_visible_result_contains（`datasets.py:209-229`）。
- context spec（`datasets.py:242-258`）：fixtures/expected_tools/expect_compaction/expect_pressure/expect_budget_notice_change/expect_memory_source/expect_contributor_source/expect_tool_rejection/expect_tools_change_with/host_hooks(none|memory|contributor)/summary_mode(not_covered|deterministic|llm)/expect_turn_ids/repeat/notes。

### 2.2 repeat 生命周期与独立环境边界
- `context_runner.run_context_suite` 对每个 `case × repeat` 调用 `_execute_case`；每次 `create_case_environment` 创建独立 data_dir，finally `discard_case_environment`（`context_runner.py:895-1150` 区域）。repeat=独立 Session、独立 Journal、独立业务库，**满足 Repeat 语义**。

### 2.3 同一 Session 连续多用户 Turn
- 支持。`ScenarioAgentAdapter._run_flow` 创建一次 Session，然后对 `case.user_turns` 逐个 `_run_turn`（`scenario_agent.py:415-422`）；每 turn 提交一个 Run 并等待终态（`_run_turn` L606-648）。context-v1 已有多轮 case（`flow=multi_turn`）。

### 2.4 固定历史会话初始化
- **不支持**。Session transcript 从空开始，只能通过执行期间的真实 Turn 累积；没有“预置历史 Session”的 loader/host 注入点。P4 的“固定历史”只能在 case 内用多轮 turn 现场构造，或写入 Memory/Session History fixture 后通过 Memory 检索路径提供（后者依赖 P3 fixture 扩展）。

### 2.5 Fixture 初始化 Media/Collection/Personal Service
- **不支持**。`fixture_host_kwargs` 只支持 `memory_reader`（FixtureMemoryReader）与 `context_contributors`（FixtureContextContributor）+ `profile_registry`（`backend/benchmark/context_scenario.py:377-400`）。
- 可读工具只有 3 个字符串占位工具 `memory_search/media_search/library_query`（返回固定前缀文本，`context_scenario.py:199-224`）+ `benchmark.echo/fail/oversized/inject`（`environment/read_adapters.py`）。
- 生产 OtakuNeko 业务服务（Media/P Collection/Memory/Source Provider）**未在 benchmark host 中注册**；`harness_host/composition.build_host` 只组合 `FakeReadOnlySearchTool`、`SQLiteSideEffectTool` 和 `additional_read_*`（`composition.py:384-395`）。因此业务 case 必须使用“固定测试 Source Provider / 固定工具数据响应”（P3.5 允许），不得宣称覆盖生产业务服务。

### 2.6 Offline scripted turns 多轮/多模型调用/工具调用
- 支持。`build_scripted_model` 按调用顺序消费 turns（`datasets.py` ModelTurnSpec），支持 invoke decisions 触发工具、工具结果回灌后继续下一次模型调用；context-v1 C03/C06 已验证工具链。多轮 case 里 scripted turns 总数必须等于实际模型调用次数（含工具续跑）。

### 2.7 Live 模式替换 scripted model
- 支持。`ScenarioAgentAdapter(model_override=...)`；`runner._live_model_factory` 在每次 case 执行时 `load_live_model` 并包 `_RecordingBudgetGateway`；`context_runner._live_model_factory` 进一步包 `RecordingModelGateway`。live 仅支持 single_turn/multi_turn（cancel/restart 明确报 `live_flow_unsupported`）。

### 2.8 Replay 请求身份与调用顺序校验
- 支持。`RecordingModelGateway` 记录每次 infer 的 request fingerprints（request_sha256/messages_sha256/tools 等）与响应；`ReplayModelGateway` 按 digest 消费记录、重绑 `model_call_id`、恢复 usage/request_evidence；`compare_deterministic_records` 校验调用序列与字段一致性；`--replay-source` 支持回放 live 捕获。replay 只有 `<case>/replay.jsonl` 一个来源，无 stage 区分。

### 2.9 Warmup / request_interval 实际行为
- **Warmup**：仅 `_validate_options` 拒绝非 live 的 warmup>0（`context_runner.py:167-172`），manifest 记录 `request_params.warmup`（L568），live 门槛要求 warmup 或 interval 至少一个非 0（`_live_block_reason` L1497-1498）；**runner 没有任何预热调用**。
- **request_interval_ms**：同名，仅记录/校验；**没有任何 sleep 或等待**。

### 2.10 预算覆盖
- `SuiteBudgetController`：`max_cases/max_total_tokens/max_output_tokens/max_cost_usd/max_duration_seconds`（`budget.py` + `contracts.BudgetLimits`），案例准入 +（live）调用准入/记账。
- live 路径：`_LiveBudgetGateway` 对每次 `infer` 做估算准入、成功后按真实 usage 记账（`context_runner.py`）；Runtime 的 AutoCompact/摘要调用也走同一 gateway → 覆盖。工具续跑、审批 reviewer 的调用同样经 gateway → 覆盖。
- **非 live 路径：suite 预算只统计 case 起停，不统计 scripted 模型调用**；报告里的 token 统计来自 CallRecord，不进入预算控制器。P1.3 需要补齐所有模式的模型调用计数/记账（至少统一从 CallRecord 汇总 + 在 live 保持准入）。

### 2.11 请求证据可定位的上下文区段
- `ModelRequestEvidence` 当前字段：request_hash/messages_hash/system_prompt_hash/tools_hash/output_token_limit/prompt_cache_key_scope/prompt_cache_key_digest/response_format/request_parameters/timing_clock/ttft_definition/schema_version（`backend/src/harness_core/contracts/models.py`）。
- **无法**定位到具体消息/区段：没有每消息 digest、没有消息数量与字节数、没有前一次调用引用。P6 需要兼容性可选扩展（新增 `message_digests`/`message_bytes`/`tools_digests` 等，仍 schema 1.0 可选键）。

### 2.12 Baseline Compare 可比性
- `baselines.py`：manifest `comparison` 子字典包含 benchmark/suite/profile/mode/execution_mode/dataset/harness/request_params/cache_config/sampling{repeat,seed,warmup,request_interval_ms}/budget；`compare_baseline` 默认逐字段校验、`--vary` 允许显式差异；然后再比较 metrics/case 快照/断言。
- **缺**：experiment order、stage（warmup）配置、fixture 版本（dataset 内有 fixture_sha256，但未进 comparison 摘要列表）、profile 预算配置。新增字段后必须纳入 comparison 才能避免误比。

### 2.13 Context Compaction 触发
- 触发依赖 ContextBuilder 预算压力（`ok/deterministic_compaction_available/llm_summary_required/uncontainable`），Host 侧 `build_host` 使用 `resolve_provider_context_window(capabilities, configured_limit=4096)`、`reserved_output_tokens=256`（`composition.py:425-463`）。
- 现有 context-v1 C07 用大文本触发；`expect_compaction`/`summary_mode` 由 `_context_assertions` 校验 `context.compaction.*` 事件（`context_runner.py:361-400`）。
- **缺陷**：4096 窗口不可配置；无法在小上下文下稳定触发，也无法为 LONG-01/02 设计受控压缩点。需给 `build_host` 增加兼容性可选参数 `context_window_limit`。

### 2.14 生产工具/业务服务注册方式
- 生产 Host 的工具注册在 `harness_host` 的 catalog/tool bundles（`_compose_host_tools` + `tool_bundles`），业务适配器由应用层装配。benchmark 的 `build_host` 未装配生产 catalog，也没有 media/collection/memory 业务 service 注入点。
- 因此：业务 case 的可执行路径 = benchmark 自有 fixture-backed read tools（确定性 source provider）+ 真实 Model/ContextBuilder/Runtime/Journal/Executor。报告中必须标记“生产业务服务未覆盖，使用固定测试 Source Provider”。

## 3. 可直接复用（不重复建设）

1. Schema 2.1 loader 与 canonical hashing；2. context runner 的 case×repeat 隔离、归档、索引；3. CLI（list/doctor/run/baseline/compare/evaluate）与 gate.json；4. `ScenarioAgentAdapter` 多轮/工具/断言/证据；5. `build_scripted_model`（offline）与 live/replay gateway 链；6. `RecordingModelGateway`/`ReplayStore`；7. `ModelRequestEvidence` 与 CallRecord/报告；8. `baselines.py` 内容寻址/比较；9. `run-context.ps1/.cmd`、`show-usage.*`；10. 现有 161 个 benchmark 测试与 12 个 live 测试。

## 4. 需要补充的最小基础设施

### 4.1 Schema 2.1 兼容扩展（可选键，旧数据集不受影响）
- case 级可选 `cache` 块：
  ```json
  "cache": {
    "warmup": {"user_turns": ["..."], "repeat": 1},
    "interval_ms": 0,
    "stage": "measurement",
    "experiment": {"kind": "identical|mutate_early|mutate_user|mutate_tail|append|cross_session", "order": "A_then_B", "note": "..."}
  }
  ```
  - `warmup.user_turns` 在独立 Session/环境中执行（不污染 measurement），走同一真实模型链路；offline 复用该 case 的 scripted turns（独立模型实例），live 走真实 provider。
  - `interval_ms` 覆盖 repeat 之间、warmup→measurement 之间、同 case 连续真实请求之间（跨 turn 的等待由 adapter 提供）。
  - 未配置 warmup 的 case 不执行预热；报告标记 warmup 未执行（不得标记完成）。
- `context` 可选键：`context_window_limit`（int，2000~1_000_000）、`business_domain`（str，如 `chat/media/recommend/collection/memory/tool/long_context`）、`fixture_data`（fixture key 列表，用于 fixture-backed 工具数据）。
- dataset 可选顶层 `fixture_files`：`path -> sha256`，验证 `benchmarks/cache-v1/fixtures` 文件完整性；`profiles` 扩展为 `name -> {cases, budget}`（保持与现有 `name -> [case_id...]` 兼容——两种形态都接受）。

### 4.2 执行层
- `context_runner`：新增 warmup 阶段执行（isolated `CaseEnvironment` + 独立 `ReplayStore`，tag 为 `warmup`）、measurement stage tag、interval 等待（asyncio.sleep，可取消）、stage-aware 聚合（`warmup_usage`/`measurement_usage`/`total_usage`，measurement 缓存比排除 warmup）、prefix diagnostics 计算（对同 case 连续 measurement 调用，基于每消息 digest）。
- `CallRecord`：新增可选 `stage`（warmup/measurement）、`business_domain`、`message_digests`（[{index,sha256,bytes,role,source_kind}]）、`comparison_reference_call_id`、`common_prefix_bytes`、`common_prefix_tokens_estimate`（显式 estimate）、`first_changed_message_index`、`context_segment_hashes`。全部可选，旧记录/基线不受影响。
- `ModelRequestEvidence`：新增可选 `message_digests`（含 role/source_kind/sha256/bytes）与 `message_count`，供 CallRecord 与诊断使用；仍 schema 1.0，公开 SSE 不暴露。
- `build_host`：新增 `context_window_limit: int | None = None`（默认保持 4096），供长程/压缩实验显式配置；Manifest 记录测试预算。
- `ScenarioAgentAdapter`：新增可选 `turn_interval_ms`（真实等待发生在 Turn 提交之间，不注入模型上下文）与 `read_adapters_factory(case)`（用 fixture 数据构建业务读工具）。
- fixture-backed 业务工具（benchmark 环境，固定测试数据）：`media_search`/`media_detail`/`library_query`/`collection_query`/`memory_search`/`source_bangumi`/`source_tmdb`，输入 query，输出确定性 JSON 字符串（来自 fixtures 文件，按 title/media_id 过滤）。

### 4.3 数据与文档
- `benchmarks/cache-v1/fixtures/*.json` + manifest（P3，独立 teammate 负责）。
- `benchmarks/cache-v1/dataset.json` 23 个正式 Case + 2 个保留占位 case；`suite.json` 增加 profiles 预算；`gate.json` 增加 profile 上限与三类门禁阈值。
- 新增 `backend/benchmark/fixture_loader.py`（或 dataset loader 内）解析 fixture 文件、校验 sha256、提供给适配器。
- 文档：`benchmarks/README.md`、`cache-v1/README.md`、`docs/reports/cache-benchmark-business-dataset-implementation-report.md`。

## 5. 现有测试覆盖

- `backend/tests/harness/benchmark/`：161 tests（dataset/loader、context offline/replay/live、budget、baselines/CLI、runner、reporting）。
- 与本次直接相关：`test_context_benchmark.py`（offline/replay/live 阻断）、`test_context_live.py`（12 live 测试，含 fake gateway/录制/回放/预算）、`test_context_baselines.py`（20 内容寻址/比较/CLI）、`test_context_archive.py`（4 根 suite/index）。
- 缺口：warmup/interval 无测试；多轮 Session 缓存无测试；fixture 完整性无测试；prefix diagnostics 无测试；profile 预算无测试；业务工具无测试。

## 6. 架构边界（实施必须遵守）

1. 不新建 Cache Runner/Runtime；扩展 benchmark 层与 Schema 2.1 可选键。
2. 不修改真实 Provider 调用链路语义；live 仍走 `ChatCompletionsModelGateway` + Host/Runtime/ContextBuilder。
3. Usage 唯一来源 Provider → Adapter 归一 → Journal → CallRecord → Report；本地估算只能标记 estimate，不得冒充 provider 数据。
4. 不污染真实用户数据；fixture 用户/数据仅隔离测试环境。
5. 不自动付费调用；live 需显式授权与预算门禁。
6. Baseline 兼容性字段（dataset/fixture/模型/采样/warmup/interval/顺序/预算）必须进入 comparison，否则拒绝比较。
7. 生产业务服务不可达时明确标记 UNSUPPORTED，使用 fixture source provider 并如实报告覆盖范围。

## 7. 后续实施顺序

P1（warmup/interval/stage/budget/context window）→ P2（6 基础 case）→ P3（fixtures）→ P4（18 业务 case）→ P5（2 长程/压缩 case）→ P6（诊断/报告/Profiles/门禁）→ P7（测试/验证/文档/报告）。P0 不阻塞：审计完成后直接进入 P1。

## 8. 实施状态（2026-12-06 补充）

本审计的 P1–P7 已实施完成，实施与验证证据见
`docs/reports/cache-benchmark-business-dataset-implementation-report.md`。

- 数据集：`benchmarks/cache-v2/`（23 case、fixtures 引用、profiles、三类门禁）。
- 已修复审计缺口：warmup 实际执行与分账、request interval、业务 fixture 工具、context window 可配置、前缀诊断、聚合维度、profile 预算、replay fixture 数据、LONG 压缩证据。
- 与本文建议的偏差（扁平 cache 结构、fixture_files 用路径而非 sha、digest 放 CallRecord、复用 fixture_host_kwargs、无独立 fixture_loader、LONG 用有界历史证据）已在实施报告第 7.1 节如实记录。
- Live（真实付费）未执行：NOT RUN，命令见实施报告第 15 节。
