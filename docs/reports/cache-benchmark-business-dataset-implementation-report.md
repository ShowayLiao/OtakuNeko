# Cache Benchmark 业务数据集 — P1–P7 实施报告

- 日期：2026-12-06
- 任务来源：用户指令「OtakuNeko Cache Benchmark 修复与正式业务数据集建设」（P0→P7）
- 工作区：HEAD `ab2a197` + 在途未提交改动（dirty_paths=81，含此前任务在途文件）
- 关联文档：`docs/reports/cache-benchmark-business-dataset-audit.md`（P0 审计）
- 数据集：`benchmarks/cache-v2/`
- 结论：P1–P6 全部完成；P7 的测试、离线验证、基线、文档完成；**Live（真实付费）未执行（NOT RUN）**，原因是本次未获授权且本机未配置供应商密钥。

## 0. 真实性声明（必读）

本报告严格区分四类信息：

| 类别 | 说明 | 本报告中的对应内容 |
|---|---|---|
| (a) 真实执行证据 | 本机实际运行命令、退出码、归档产物、SQLite Journal 读取结果 | 第 12 节全部 run_id、evaluate 输出、pytest/ruff 输出、一键脚本输出；`benchmarks/cache-v2/runs/**` 归档 |
| (b) 静态分析结论 | 阅读源码/契约/测试得出、未执行验证 | 第 4 节执行语义、第 7 节 Schema 兼容性、第 13 节估算口径、第 16 节 baseline 规则 |
| (c) 模拟结果 | scripted model / fake fixture 产生的确定性数据 | 所有 offline 运行的 usage（含 cache_read/miss）是数据集写死的 scripted 数值；业务工具返回 `benchmarks/cache-v1/fixtures/` 中合成数据 |
| (d) 未验证结论 | 未在本环境执行或缺乏证据 | Live 真实 provider 缓存观测、真实业务服务（Media/Collection/Memory Service）覆盖、LLM summary 压缩路径 |

**没有发生任何真实付费 provider 调用**；offline/replay 的"缓存命中率"是脚本化用量或回放用量，不能当作供应商线上缓存表现。真实指标需按第 15 节命令在获得授权后运行 live。

## 1. 结论摘要

1. 现有 Context Benchmark 管线（Schema 2.1、context runner、CLI、baseline/compare、gate、archive）经兼容性扩展后足以承载缓存实验；**未新建 Cache Runtime / Runner / 框架**。
2. 修复了 8 类真实缺陷：warmup 未执行、request interval 未等待、warmup/measurement 未分账、profile 预算未生效、业务工具不可用、replay 分支缺 fixture 数据、LONG 压缩不可观测、聚合/门禁维度缺失。
3. 新增 23 个正式 case（6 缓存实验 + 17 业务/长程），全部可加载、可执行、可记录、可归档、可比较。
4. 新增 10 个 fixtures 文件（1 用户 / 50 媒体 / 30 收藏 / 12 偏好 / 15 评价 / 10 Memory / 5 历史会话 / 20 Bangumi + 32 TMDB 固定响应），确定性生成、引用完整、SHA-256 校验。
5. Offline 全量 23/23 PASS；replay 全量 23/23 PASS；三类门禁（offline_deterministic / live_paid / baseline_compare）落地，full profile 在已发布基线上 compatible、无回归。
6. Live 未执行（NOT RUN）：命令与安全边界见第 15 节。

## 2. 交付物

- 数据集：`benchmarks/cache-v2/{dataset.json,suite.json,gate.json,README.md}`、`benchmarks/cache-v2/baselines/<id>/`
- Fixtures：`benchmarks/cache-v1/fixtures/**`（10 文件 + manifest）
- Fixture 生成/校验脚本：`backend/.artifacts/gen_cache_v1_fixtures.py`、`check_cache_v1_fixtures.py`、`verify_cache_v1_fixtures.py`
- 数据集生成器：`backend/.artifacts/gen_cache_v2_business_dataset.py`（可重跑，确定性）
- 运行/查看：`benchmarks/run-context.ps1`、`run-context.cmd`、`show-usage.cmd`、`show_usage.py`
- 文档：本报告 + P0 审计 + `benchmarks/README.md`、`benchmarks/cache-v2/README.md`

## 3. P0 审计缺口与修复映射

| P0 缺口 | 修复 | 证据 |
|---|---|---|
| Warmup 只记录不执行 | `context_runner._cache_plan/_execute_warmup`：每 case 独立环境执行预热 turn，stage=warmup 独立归档/聚合 | `CACHE-IDENTICAL` 的 `warmup/calls.jsonl`；`aggregates_by_stage.warmup` |
| `request_interval_ms` 无等待 | `_sleep_interval` 实测等待；case 级 `cache.interval_ms` 与 CLI 同为实测记录 | `experiment.interval_ms_measured` |
| warmup 污染 measurement | 归档 `warmup`/`experiment` 块；顶层 `aggregates` 只含 measurement，另给 `warmup`/`total` 分账 | full run `aggregates_by_stage`：measurement 109 / warmup 7 / total 116 |
| 无 per-case 实验配置 | Schema 2.1 兼容新增 `case.cache{kind,warmup,interval_ms,order,note}` 与 `context.{context_window_limit,business_domain,fixture_data}` | `datasets.py` 新键；6 个 CACHE-* case |
| 业务工具/数据不可达 | `context_scenario` 新增 4 个 fixture-backed 只读工具（media_catalog/media_detail/source_bangumi/source_tmdb），复用 3 个已有工具；7 工具均读 fixtures JSON | MEDIA/REC/COLLECTION/TOOL case 的 `tool_capability_ids` |
| Context Window 硬编码 4096 | `build_host(..., context_window_limit=...)` 兼容参数（默认不变） | LONG-01 window=1024、LONG-02 window=1536；CallRecord `context_limit_tokens` |
| 无逐消息摘要/前缀诊断 | `CallRecord` 新增 message_digests/segment_hashes/common_prefix_*/first_changed_*；`--replay-source` 之外全部 call 均计算 | full run prefix_diagnostic_calls=86 |
| 聚合无阶段/延迟/provider 维度 | `_aggregate_payload` 扩展 estimated/latency/ttft/provider/prefix/compaction 字段 + Stage 汇总 | 第 12 节 full run 聚合值 |
| 非 live 预算不统计调用 | profile budget 合并进 `RunOptions.budget`（max_cases/max_total_tokens/max_cost_usd）；live 保持逐调用准入 | manifest.budget、smoke 2/2 截断 |

## 4. 执行机制（P1）

- **执行语义区分**：`offline`（scripted）、`replay`（已录制/回放）、`live`（真实 provider）在报告 manifest、调用记录、门禁、baseline 比较中均显式标注；replay 不产生新的缓存观测，live 才是真实指标。
- **Warmup**：
  - case 级 `cache.warmup.user_turns` + `repeat` 优先；否则沿用旧 CLI `--warmup`（用于管线验证）。
  - 每个 case×repeat 的 warmup 使用独立 `CaseEnvironment`（独立 data_dir/Journal），不写入 measurement 归档；warmup 失败 → 主 case `NOT_RUN` + `failure_types=["warmup_failed"]`。
  - warmup 记录 `stage="warmup"`，写入 `<case>/warmup/calls.jsonl`。
- **Request interval**：case×repeat 之间、同一 case 的多轮 turn 之间均可等待；记录配置值与实测值（毫秒）。
- **预算**：profile budget 与 CLI 预算合并（CLI 显式值优先），限制 `max_cases`；live 的每次 infer 经 `_LiveBudgetGateway` 估算准入 + 真实 usage 记账，工具续跑/压缩调用同样覆盖；`max_output_tokens`/`max_model_calls` 等无法映射到 `BudgetLimits` 的键在报告中记录并显式提示，不静默丢弃。
- **LONG 压缩**：`context_window_limit` 真正传给 ContextBuilder；当历史被确定性窗口裁剪时，以「session_history 组件计数相对 turn 数的有界证据」判定压缩发生（真实执行事实，非推算缓存命中），并把 `deterministic_window` 写入 case 归档。未修改核心 runtime（`test_context_window_journaling.py` 的冻结契约保持不变）。

## 5. 数据集与 Case（P2/P4/P5）

`benchmarks/cache-v2/dataset.json`：schema 2.1、version `1.0.0-business`、23 case。

| 分组 | Case | 说明 |
|---|---|---|
| 基础缓存（6） | CACHE-IDENTICAL / MUTATE-EARLY / MUTATE-USER / MUTATE-TAIL / APPEND / CROSS-SESSION | 固定前缀 + warmup 对照；compare 指纹/前缀诊断；CROSS-SESSION 验证跨 Run/Session 行为 |
| 对话（3） | CHAT-01/02/03 | 同一 Session 连续 3/4/5 轮用户消息，为后续轮次累积上下文 |
| 媒体（2） | MEDIA-01/02 | 媒体搜索→详情；搜索→Bangumi/TMDB 固定评分 |
| 推荐（2） | REC-01/02 | 收藏画像→候选推荐；Memory+媒体搜索个性化推荐 |
| 收藏（2） | COLLECTION-01/02 | 收藏状态查询；收藏→媒体详情 |
| Memory（3） | MEMORY-01/02/03 | Memory 检索；偏好相关记忆；两轮对话中的记忆延续 |
| 工具（3） | TOOL-01/02/03 | 多工具串联；并行双提案（TOOL-02）；外部评分双源（TOOL-03） |
| 长程（2） | LONG-01（30 turns，window 1024）、LONG-02（24 turns，window 1536） | 触发确定性上下文压缩并验证有界历史 |

- 多轮 case 均通过**同一 Session 的正常用户消息**进入下一轮，未把多轮拼成单个大 prompt；`expect_turn_ids`/`turn_ids` 断言校验。
- 业务 case 的 `business_domain` 写入 CallRecord/报告；`fixture_data` 引用 P3 fixtures。
- Profile（数据集 `profiles`，对象形态含预算）：

| Profile | Case 数 | 估算模型调用 | 估算 input tokens | 估算 output tokens | 来源 |
|---|---|---|---|---|---|
| smoke | 2 | 4 | 3,820 | 160 | scripted_usage |
| standard | 6 | 13 | 13,260 | 514 | scripted_usage |
| business | 21 | 55 | 61,350 | 2,070 | scripted_usage |
| full | 23 | 109 | 165,678 | 3,887 | scripted_usage |
| stress | 23 | 109 | 165,678 | 3,887 | scripted_usage |

> 估算来自数据集 scripted turns 的静态求和（`context list` 的 `dataset.profiles`），不触发调用；live 实际 token 以 provider usage 为准。

## 6. Fixtures（P3）

位于 `benchmarks/cache-v1/fixtures/`（cache-v2 通过 `fixture_files` 相对引用）：

| 文件 | 内容 | 计数 |
|---|---|---|
| user.json | 合成用户 profile（is_synthetic=true） | 1 |
| preferences.json | genre/theme/style/length/completion/language | 12 |
| media_catalog.json | anime_tv 30 / anime_movie 8 / movie 6 / tv 6 | 50 |
| collections.json | watched/watching/plan_to_watch/on_hold/dropped | 30 |
| reviews.json | 评分 3–10、关联 watched 媒体 | 15 |
| memories.json | preference/experience/plan/observation | 10 |
| histories.json | 历史会话（6/6/6/6/8 turns） | 5 |
| source_responses/bangumi.json | 固定外部响应（fixture=true） | 20 |
| source_responses/tmdb.json | 固定外部响应（fixture=true） | 32 |
| manifest.json | schema/版本/counts/SHA-256/bytes | 1 |

- 确定性：连续两次生成 SHA-256 完全一致；无 `random`/`datetime.now`/网络引用。
- 关联完整性：收藏/评价/偏好/Memory 的引用均可解析；`manifest.json` 与实际文件 SHA-256/bytes 一致。
- 工具只读取 fixtures（`FIXTURE_DATA_PREFIX="fixture_data."`），无真实业务库；Live/offline 均可使用同一 fixture 数据（但 live 模型回答不受控）。

## 7. Schema 兼容性

| 扩展 | 位置 | 兼容性 |
|---|---|---|
| `case.cache{kind,warmup,interval_ms,order,note}` | Dataset 2.1 可选新键 | 旧数据集无该键 → 默认无实验配置 |
| `context.{context_window_limit,business_domain,fixture_data}` | context spec 可选键 | 旧 context-v1 不受影响 |
| dataset `fixture_files` / `profiles` 对象形态 | 顶层可选 | 旧 list profiles 仍支持；`fixture_files` 缺省时行为不变 |
| `CallRecord` 新字段（stage/business_domain/prefix 诊断等） | CallRecord JSON 可选键 | 旧记录读取兼容；`stage` 默认 measurement |
| manifest `request_params.stages` / `warmup_mode` | manifest 新增键 | compare 的 compatibility 字段集未破坏 |
| `build_host(context_window_limit=...)` | Host 兼容参数 | 默认 4096/256，行为不变；仅 benchmark 显式传值时生效 |
| 报告 `aggregates_by_stage` / 新聚合键 | 报告新增键 | `aggregates` 旧键保持 measurement 语义 |

## 7.1 与 P0 建议方案的偏差（如实记录）

| P0 建议 | 实际实现 | 原因 |
|---|---|---|
| `case.cache.stage` + 嵌套 `experiment{kind,order,note}` | `case.cache{kind,order,note,warmup,interval_ms}` 扁平结构（stage 由执行器区分） | 减少冗余：stage 由 runner 决定，数据集不应声明 |
| `fixture_files: path -> sha256` | `fixture_files: fixture_key -> 相对路径`，SHA-256 由 loader 读取内容后计算并写入 `fixture_sources`/manifest | 避免手写哈希与文件漂移，单一事实源 |
| `ModelRequestEvidence.message_digests/message_count` | 未改核心证据；逐消息 digest/区段哈希放在 benchmark `CallRecord` | 保持核心契约冻结；调用记录已足够诊断 |
| `ScenarioAgentAdapter.read_adapters_factory(case)` | 复用既有 `fixture_host_kwargs` + `additional_read_adapters` 机制，通过 `fixture_data` 构建工具 | 避免新增 adapter 接口；与既有 host 注入点一致 |
| 新增 `backend/benchmark/fixture_loader.py` | fixture 文件解析在 `datasets.load_context_dataset` 内完成 | 无独立消费者，YAGNI |
| profile 预算放 suite/gate | `dataset.profiles.<name>.budget`（对象形态 profiles） | profile 属数据集语义；合并逻辑在 runner/CLI |
| LONG 压缩用 `expect_compaction` + 压缩事件 | 增加 deterministic_window 证据（历史窗口有界）并让断言接受；不修改核心 runtime | 核心 `Snapshot.truncation_actions` 不记录整轮历史丢弃，改核心会破坏冻结契约测试 |
| `case.cache.interval_ms` 跨 repeat/turn | 已实现（case 间 + 同 case 多轮之间） | — |

## 8. 诊断字段与报告维度（P6）

每次调用（CallRecord）新增：

- `stage`（measurement/warmup）、`business_domain`、`compaction_count`、`context_limit_tokens`、`reserved_output_tokens`、`context_window_source`；
- `message_digests`（逐消息 normalized digest）、`context_segment_hashes{system_prompt,tools,messages}`；
- `comparison_reference_call_id`、`common_prefix_bytes`、`common_prefix_tokens_estimate`、`first_changed_message_index`、`first_changed_segment`。

> 前缀比较基于归一化消息视图（volatile run-/inv- id 已归一）；wire 层字节仍以 `request_evidence.request_hash` 为准。`common_prefix_tokens_estimate` 是本地估算，不冒充 provider usage。

聚合新增：`estimated_input_tokens`、`latency_p50/p95`、`first_token_latency_p50/p95`、`provider_reported_calls`、`provider_cache_hit_tokens/miss`、`provider_cache_hit_ratio`、`compaction_observed_calls`、`prefix_diagnostic_calls`，以及 `aggregates_by_stage={measurement,warmup,total}`。

`context list` 输出 profiles 的 `estimated_model_calls/estimated_input_tokens/estimated_output_tokens/estimate_source`。

## 9. 三类门禁

`gate.json` → `gates`：

| Gate | 适用 | 检查 |
|---|---|---|
| `offline_deterministic` | offline/replay | pass_rate/completion/failing/usage coverage；`require_repeat_determinism` 时检查 `repeat.determinism` 与 replay 指纹 |
| `live_paid` | live | 阈值 + usage coverage + `require_provider_request_evidence`；非 live → NOT RUN |
| `baseline_compare` | 提供 `--baseline` | compatibility/regressions/`max_cache_hit_drop`/`max_input_token_growth`；未提供 → NOT RUN |

`run-context.ps1` 会自动选择 **profile+mode 匹配** 的 baseline；无匹配时明确打印 NOT RUN（避免拿 full 基线比 standard 造成误判）。

## 10. 修改文件

**核心 Benchmark（backend/benchmark/）**

| 文件 | 改动 |
|---|---|
| `datasets.py` | +471/−5：CacheExperiment/Warmup、ContextCaseSpec 新字段、fixture_files/profiles 对象、解析与校验 |
| `context_runner.py` | 新增/扩展：warmup/stage/interval/budget/聚合/诊断/manifest/LONG 证据（2081 行） |
| `context_cli.py` | +evaluate 三类门禁/`--gate`/`--baseline`/profile 估算/`--replay-source`（1277 行） |
| `context_scenario.py` | fixture-backed 业务工具 + `context_window_limit` host kwargs（683 行） |
| `reporting/call_records.py` | stage/domain/前缀诊断/compaction/context limit 字段（915 行） |
| `adapters/scenario_agent.py` | +42/−2：`fixture_data`、`turn_interval_ms` 与实测记录 |
| `adapters/scripted.py` | +1：cache_miss 映射 |
| `budget.py` | +26/−1：profile 预算合并 |
| `contracts.py` | +3：`FAILURE_WARMUP` |
| `runner.py` | +40/−1：RunOptions/profile/context 数据集预算与分派 |
| `adapters/replay.py`、`baselines.py`、`context_diff.py` | P3–P6 能力（沿用并扩展） |

**Host**：`backend/src/harness_host/composition.py` +10/−2：`context_window_limit`/`reserved` 兼容参数。

**测试**：`backend/tests/harness/benchmark/test_context_{archive,baselines,benchmark,cache_pipeline,live}.py`（新增 2 个 P6 测试 + 1 个 profile 估算测试；live 12 项）。

**数据/脚本/文档**：`benchmarks/cache-v2/**`、`benchmarks/cache-v1/fixtures/**`、`benchmarks/{README.md,run-context.ps1,run-context.cmd,show-usage.cmd,show_usage.py}`、`docs/reports/cache-benchmark-business-dataset-audit.md`、本报告。

## 11. 测试

```powershell
cd backend
$env:UV_CACHE_DIR=".artifacts/uv-cache"
uv run --locked python -m pytest tests/harness/benchmark -q -p no:cacheprovider --basetemp=.artifacts/bench-p7-tests2
uv run --locked python -m ruff check benchmark tests/harness/benchmark
uv run --locked python -m ruff format --check benchmark tests/harness/benchmark
```

- pytest：**176 passed in 45.04s, exit 0**（含 warmup/stage、多轮前缀、业务工具、aggregates 分阶段、profile 预算、三类门禁、replay 往返、live 捕获/回放）。
- ruff check：**All checks passed**；关键文件 format：已格式化。
- mypy：`src/harness_host/composition.py` → `Success: no issues found`（backend/benchmark 不在 mypy files 范围）。

## 12. 验证证据（真实执行）

命令（backend/）：

```powershell
uv run --locked python scripts/evaluate.py context run --suite ..\benchmarks\cache-v2\suite.json --profile <p> --output-dir ..\benchmarks\cache-v2\runs
uv run --locked python scripts/evaluate.py context evaluate --report <run_dir> --gate ..\benchmarks\cache-v2\gate.json [--baseline <id> --baselines-root ..\benchmarks\cache-v2\baselines]
```

| 运行 | run_id | 结果 | attempts | input | cache_read | 加权命中 | gate |
|---|---|---|---|---|---|---|---|
| smoke | `20261206T071230Z-5a7fb71a` | 2/2 PASS | 4 | 3,820 | 2,052 | 53.7% | PASS（baseline/live NOT RUN） |
| standard | `20261206T071231Z-1134acaf` | 6/6 PASS | 13 | 13,260 | 9,368 | 70.6% | PASS |
| business | `20261206T071234Z-0bbd2f12` | 21/21 PASS | 55 | 61,350 | 45,892 | 74.8% | PASS |
| full | `20261206T071241Z-5b9052ee` | 23/23 PASS | 109 | 165,678 | 146,500 | 88.4% | PASS + baseline_compare PASS |
| full replay | `20261206T071254Z-d2ed1075` | 23/23 PASS | 109 | 165,678 | 146,500 | 88.4% | PASS（determinism.replay_fingerprints PASS） |
| one-click standard | `20261206T071717Z-719e719c` | 6/6 PASS | — | 13,260 | 9,368 | 70.6% | GATE PASS |
| one-click full | `20261206T071719Z-226413a4` | 23/23 PASS | — | 165,678 | 146,500 | 88.4% | GATE PASS（baseline compatible） |

补充：full offline 的 `aggregates` 中 `estimated_input_tokens=70,529`、`prefix_diagnostic_calls=86`、`compaction_observed_calls` 见报告；**latency/ttft/provider_usage 均为 null**（scripted offline 不提供，非 0）；`aggregates_by_stage` measurement 109/warmup 7/total 116。

## 13. 缓存口径

- 归一化：provider usage → Adapter（DeepSeek 顶层/OpenAI 嵌套等义映射，去重）→ Journal → CallRecord → report。
- 单次命中率：`cache_read/input`；多次：`Σcache_read/Σinput`（只统计两项均已知的调用），不是算术平均；未知显示 `—`，0 保留 0。
- offline 的 cache_read 是 scripted 数值；replay 是 live 录制值；**live 才是供应商真实观测**。
- `latency`/`ttft` 只有 provider 实际观测才有值；scripted offline 恒 null。

## 14. 生产能力覆盖

- 覆盖：benchmark host 的真实 Runtime/Loop/ContextBuilder/Journal/Tool Registry/Policy/SSE 投影链路；业务场景通过 fixture-backed 只读工具与固定外部响应模拟。
- 未覆盖：真实 Media/Collection/Memory/Source Provider 业务服务（benchmark host 未组合生产服务，且不允许污染真实用户数据）；固定历史 Session 初始化（用同 Session 多轮现场构造）；LLM summary 压缩（LONG 仅验证确定性窗口压缩；LLM summary 需真实模型，offline 不可控）；live 的 provider 缓存真实表现（NOT RUN）。

## 15. Live 运行（用户实跑 + 本轮修复）

> 2026-12-07 用户在其本机（已配置 `DEEPSEEK_API_KEY`）执行了一次 live full：
> `run 20261207T065324Z-12bb8d79`，23 case 中 16 PASS / 7 FAIL，执行过程真实发生了
> 113 次 measurement 调用（107 次带完整 provider usage、6 次失败）。失败原因与修复见 §19；
> 本轮修复后请重跑同一条命令。报告中的 live 数字均来自这次用户执行，Agent 本身未发起真实付费调用。

本机未配置供应商 key，且本次未获真实付费授权，**未由 Agent 执行**任何 live 调用。授权后执行：

```powershell
# 方式一：环境变量（推荐）
$env:DEEPSEEK_API_KEY="<your-key>"
.\benchmarks\run-context.ps1 -Suite cache-v2 -Mode live -Provider deepseek -AllowPaid

# 方式二：benchmarks/store/local/providers.json（gitignore）
# 复制 providers.example.json → local/providers.json，填 api_key/api_key_env
.\benchmarks\run-context.ps1 -Suite cache-v2 -Mode live -Provider deepseek -AllowPaid
```

- live 首次会校验 gate.json 的 `live.max_cases/max_total_tokens/max_output_tokens/warmup` 上限；无 key 或未授权会在启动前报错，不发请求。
- 录制产物：每 case `replay.jsonl`；`calls.jsonl` 含真实 `usage`/`cache_read`/`cache_miss`/`provider_usage`/`request_evidence`。
- 回放：`.\benchmarks\run-context.ps1 -Suite cache-v2 -Mode replay -ReplaySource .\benchmarks\cache-v2\runs\<run_id>`。
- 真实 live 的 PASS 判据不含脚本化文案断言（离线/fixture 回答文本），以 Run 状态/disposition/调用数为准。

## 16. Baseline

已发布（本任务、验证通过后发布）：

- `benchmarks/cache-v2/baselines/703261b19625b6522af3056c2e9ae6d26ac60d1f260b14e9da31ebca90e33ff5`（2026-12-07 修复轮按 HEAD 离线全量重新生成并发布；旧基线 `6c328116…`（ab2a197 生成）仅因 manifest 新增非语义元数据 `harness.provider_source` 而不可比，已保留为历史目录，不再作为默认比较目标）
- 来源 run：`20261207T140651Z-127105ac`（offline、full、23/23 PASS、109 attempts、input 165,678、cached 146,500、权重命中 88.42%；指标与旧基线逐项一致）
- labels：`dataset=cache-v2`、`stage=baseline`；`sample_state.complete=true`、`warmup_calls_excluded=true`
- 同 run 与其比较：`compatible=True`、`differences=()`、`regressions=()`、`cache_hit_drop=0.0`（阈值 `max_cache_hit_drop=0.05`）、`input_token_growth=0.0`；`context evaluate --gate … --baseline …` exit 0

首次发布步骤（授权/确认后）：

```powershell
uv run --locked python scripts/evaluate.py context run --suite ..\benchmarks\cache-v2\suite.json --profile full --output-dir ..\benchmarks\cache-v2\runs
uv run --locked python scripts/evaluate.py context baseline --report ..\benchmarks\cache-v2\runs\<run_id> --label dataset=cache-v2 --label stage=baseline
uv run --locked python scripts/evaluate.py context evaluate --report <run_dir> --gate ..\benchmarks\cache-v2\gate.json --baseline <baseline_id> --baselines-root ..\benchmarks\cache-v2\baselines
```

## 17. 已知限制 / 未完成

1. **Live 仅由用户执行过一次**（其 key、其授权）：`20261207T065324Z-12bb8d79`，暴露的 5 类问题已修复（§19），修复后尚未再次 live 验证；offline 命中率不代表生产。
2. **业务服务为 fixture 模拟**：未接真实 Media/Collection/Memory/Source Provider；只能声明"基于 fixture 的业务链路覆盖"。
3. **LLM summary 压缩路径未覆盖**：LONG 验证的是确定性历史窗口（真实快照裁剪证据），不是 LLM 摘要；LLM 摘要需 live/真实模型。
4. **stress profile** 与 full 相同 case 集，仅是名字占位，未加入压测参数（如需可后续扩展 case 数/重复）。
5. `max_output_tokens` / `max_model_calls` 无法映射进 `BudgetLimits` 的 profile 预算键只在报告中记录提示，不构成硬门禁（live 由 CLI 门槛约束）。
6. live 与 live 录制回放的 scripted 文案断言被跳过（记录于 notes）；模型可能选择工具而非最终回答，此时 case FAIL 但 usage 仍被记录。
7. 工作区存在 81 个 dirty 路径（含此前任务在途改动）；本报告未清理、未提交 commit。

## 18. 建议下一步

1. 授权后跑一次 live smoke（`--profile smoke --max-cases 2`，成本极低）验证真实链路与 provider_usage 回填，再决定是否跑 standard/full live。
2. 将 replay 基线纳入 CI（`context evaluate --gate` + `--baseline`），离线即可回归真实数据。
3. 如需要真实业务服务覆盖，新增 Host 集成测试或专用 fixture server，而不是在 benchmark host 里直连生产。
4. LLM summary 压缩实验需在 live 或可控 fake 网关下补充，并单独记录为模拟/未验证。

## 19. 首次真实 live full 运行暴露的问题与修复（2026-12-07）

用户实跑 `run 20261207T065324Z-12bb8d79`（live、full）后，7 个 case FAIL。逐项诊断与修复：

| # | 现象 | 根因 | 修复 |
|---|---|---|---|
| 1 | 控制台在 `model tool call rejected: ... name_invalid` 后中断，未打印结果/GATE | `run-context.ps1` 在 `$ErrorActionPreference=Stop` 下用 `2>&1` 捕获 native stderr，Windows PowerShell 把 provider warning 当终止错误 | `Invoke-PythonUv` 临时 `ErrorActionPreference=Continue`，运行结束恢复；失败也会继续打印报告与 gate |
| 2 | `REC-01` run.failed `context_capacity_exceeded` | fixture 工具输出过大（media_catalog 50 项、library_query 30 项、source 记录整条），多工具回合灌爆 4096 上下文 | `context_scenario.py` 输出上限 3000 字节 + 收紧条数/字段（catalog 10、library 10、source 3、detail 摘要截断） |
| 3 | `CACHE-MUTATE-USER`/`CHAT-01`/`MEMORY-01`/`MEMORY-03`/`TOOL-02` FAIL（model_calls 超 `model_calls_max`） | live 模型自行选择工具调用次数，脚本化 `model_calls_max` 断言不适用 | `_scoring_case_for_capture` 在 live / live 录制回放时同时清空 `model_calls_max`（调用数仍记录在报告，作为诊断而非 pass/fail） |
| 4 | `COLLECTION-02` run.failed `model_error`（provider_tool_call_invalid/name_invalid） | provider 偶发返回非法工具名（被匿名化 `tool_N` 契约拒绝） | Adapter 记录 `provider tool call name invalid: <name>` 诊断；`_LiveBudgetGateway` 对 NAME_INVALID 重试一次（重新预算准入） |
| 5 | 报告写「151 model calls reported no provider usage」但多数调用 token 已知 | `record_model_call` 把「无 cost」也算进 `unknown_usage_calls` | `BudgetSnapshot` 拆分 `unknown_usage_calls` / `unknown_cost_calls`，报告分别说明「无 token usage」与「无 provider cost」 |

修复后回归（真实执行）：

- `pytest tests/harness/benchmark -q` → **177 passed**（含新增 NAME_INVALID 重试测试、更新 live 断言口径测试）。
- offline full `20261207T073056Z-8e4ecafb` → **23/23 PASS**；`context evaluate --gate --baseline` → `passed=true`（baseline compatible、regressions=()、input_token_growth=0.0）。
- replay full `20261207T073123Z-57710ddc` → **23/23 PASS**；evaluate gate → PASS（`determinism.replay_fingerprints` 23 例指纹一致）。
- 一键脚本 `run-context.cmd -Suite cache-v2 -Profile smoke -NoOpen` → GATE PASS，脚本正常打印 run/gate。

**未验证**：修复后未再次执行 live（需用户 key 与付费授权）。预期重跑 live full 后：REC-01 不再因输出超限失败；调用次数不再判 FAIL；偶发 name_invalid 可自动重试一次；脚本即使出现 provider warning 也会继续完成并打印结果。live 的剩余风险仍是模型自由行为（可能选择不调用工具、回答不符合脚本化断言）与 provider 波动，这些会以 FAIL/`model_error` 如实记录，不会被静默忽略。
