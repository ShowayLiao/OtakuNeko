# CCO-P1 报告：固定调用轨迹 harness 与优化前基线

- 批次：CCO-P1（`backend/scripts/batches.json` 第 42 批）
- 状态：完成（实现 + 离线测试 + 优化前基线发布 + 统一门禁 PASS；真实 Provider / live 付费运行 NOT RUN）
- 日期：2026-12-12
- 计划：[`docs/superpowers/plans/2026-12-12-context-cache-optimization.md`](../superpowers/plans/2026-12-12-context-cache-optimization.md) §3
- 适用规范：[`ARCHITECTURE.md`](../../ARCHITECTURE.md) §四（依赖方向/信任边界）、§六（ContextSnapshot 为每次模型调用不可变投影；确定性重放只指同版本状态转换）、§八（测试与付费 benchmark 分离，实际 PASS/FAIL/NOT RUN）；[`CONTRACTS.md`](../../CONTRACTS.md) ContextSnapshot 与缓存感知基线条款；[`ADR-0001`](../adr/ADR-0001.md) D09/D12/D14；[`MIGRATION.md`](../migration/MIGRATION.md) 三阶段边界。
- 上游：Ctx-P7（context-v2 数据集/基线）、cache-v2 数据集与 `context-v2` 基线
- 交付面：`backend/benchmark/trajectory.py`、`backend/benchmark/adapters/wire_capture.py`、`backend/benchmark/context_runner.py`、`backend/benchmark/datasets.py`、`backend/benchmark/reporting/call_records.py`、`benchmarks/cache-v3/**`、`backend/scripts/batches.json`、`backend/scripts/check.py`

## 1. 范围与结论

本批只做优化前观测基建，不做任何缓存/上下文优化，也不改生产装配路径。四件事全部交付：

1. **固定轨迹契约与比较**：新增 `benchmark/trajectory.py`，按 `(case, repeat, stage, turn, kind, ordinal, attempt)` 坐标记录每次请求的 wire 视图（消息/工具/请求仅存 SHA-256 摘要）、逐 case 指纹与严格顺序比较；失败请求保留坐标（不位移），新增/缺失请求显式报告首个分歧位置。
2. **真实 Adapter wire 捕获**：新增 `benchmark/adapters/wire_capture.py`，在不改生产 `src/harness_*` 的前提下包装 `ChatCompletionsModelGateway`，复用真实 `_payload`/`_request_evidence` 渲染与 `httpx.MockTransport` 离线回放，捕获合成请求的 messages/tools 摘要；probe 失败不影响真实响应，流式请求记录 `stream_unsupported`。
3. **运行管线接入**：`context_runner` 在声明了顶层 `trajectory` 块的 context 数据集上，为 warmup/measurement 生成并落盘 `trajectory.jsonl`，在 suite report 中输出 `trajectory` 块（config/totals/by_case/assertions），并断言 `require_identical`、`CACHE-IDENTICAL` 跨 repeat 稳定；未声明 `trajectory` 的旧数据集（如 cache-v2）行为不变。
4. **cache-v3 与优化前基线**：新增 `benchmarks/cache-v3`（23 cases，schema 3.0，`CACHE-IDENTICAL.repeat=2`），两次独立 offline full run 逐条一致后发布 `baselines/v3.0.0-baseline1`（149 文件，含 `baseline.json`、轨迹指纹、分阶段汇总、每 case calls/trajectory/context-diff、`SHA256SUMS`）。

关键结论：**同版本 Harness + 同一 cache-v3 数据集连续两次执行，117 条确定性调用记录与 30 条（warmup/measurement）轨迹逐条一致**；人工前置插入消息会在首个位置被检出。离线 Fake 命中率与 token 数字仅作为后续对比的分段基线，不作为“优化成功”的验收依据。

## 2. 实现明细（file:line）

### 2.1 轨迹契约（新增 `backend/benchmark/trajectory.py`，648 行）

- `Attempt`（`trajectory.py:66`）：稳定坐标 `case_id/repeat_index/stage/turn_index/turn_id/call_kind/in_turn_ordinal/attempt`，含 `to_dict/from_dict`（`:89/:101`）与坐标重复校验。
- `WireView`（`:125`）：仅保存 `messages_sha256`、`tools_sha256`、`request_sha256` 与消息数量——**不保存任何消息明文**（单测断言 JSONL 无明文）。
- `WireCapture`（`:149`）：`status ∈ {captured, failed, stream_unsupported, not_attempted}` + 可选错误码；离线 probe 捕获；`to_dict/from_dict`（`:162/:172`）。
- `TrajectoryRecord`（`:192`）与 `_fingerprint`（`:238`）：记录按 attempt 坐标 + wire 视图 + 起点摘要。
- `TrajectoryStore`（`:254`）：`record`、`records`、`fingerprint()`（`:280`）、JSONL 读写与 `from_jsonl`；序列号在 `to_dict` 中重排，保证多轮合并/多 warmup 轮不冲突。
- `build_trajectory(records, captures, stage)`（`:365`）：按 `model_call_id` 配对 call 记录与 wire 捕获，保留调用顺序；缺失捕获保留坐标（`status=failed/missing`），**多余捕获**抛 `ValueError`（fail-closed，不猜测）；标记 stage 段。
- `TrajectoryDivergence`（`:417`）/`TrajectoryComparison`（`:435`）：首个分歧字段、前后摘要、缺失/额外坐标。
- `compare_trajectories`（`:518`）：严格顺序比较（aligned/equal/fingerprint），missing/extra 均报告；key 序列不一致时仍比较公共位置前缀摘要，确保“前部插入”不会被 extra 掩盖。
- `compare_attempts`（`:636`）：逐坐标比较，供 runner 断言与单测使用。

### 2.2 真实 Adapter wire 捕获（新增 `backend/benchmark/adapters/wire_capture.py`，259 行）

- `normalize_wire_payload`（`:60`）：递归规范化字符串中的易变标识（`run-<id>`/`inv-<id>`/`collapse:<digest>` → 稳定标记），与 `call_records` 的确定性比较口径一致，避免每次 run 重新生成 id 改变请求摘要。
- `wire_payload_sha256`（`:78`）：基于排序规范化 JSON 的 SHA-256；**不落盘请求/响应明文**，也不记录 API Key（probe 使用独立离线假 key/端点）。
- `probe_feature_profile`（`:109`）：与真实调用一致的 `ChatCompletionsFeatureProfile(supports_tools=True, usage_availability=AVAILABLE)`。
- `WireProbeRecorder`（`:123`）：`record(model_call_id, payload, status, error)` 追加捕获，只保留摘要和状态。
- `WireProbeGateway`（`:160`）：包装 `ModelGateway`；`infer` 通过真实 `ChatCompletionsModelGateway._payload(request)` 渲染请求、`_request_evidence` 取证据，经 `httpx.MockTransport` 回放后把真实响应原样返回；probe 异常记为 `failed` 并继续返回真实响应；`stream` 请求记为 `stream_unsupported` 且不发起额外 probe；`aclose` 关闭包装的 client（由 runner `_close_probes` 统一回收）。
- 测试：`backend/tests/harness/benchmark/test_wire_capture.py`（6 tests）覆盖捕获/透传/probe 失败隔离/摘要稳定/流式/易变标识规范化。

### 2.3 运行管线接入（修改 `backend/benchmark/context_runner.py`）

- 常量与导入：`CONTEXT_TRAJECTORY_FILENAME = "trajectory.jsonl"`、`CONTEXT_TRAJECTORY_SCHEMA_VERSION = "trajectory/1.0"`（`context_runner.py:123-124`），从 `benchmark.trajectory` 导入 `TrajectoryStore/build_trajectory/compare_trajectories`（`:107`）。
- 开关与探针：`_trajectory_enabled(dataset)`（`:1638`）只在数据集声明 `trajectory` 块时启用；`_probe_override`（`:1642`）在 scripted/live 模型工厂外再包一层 `WireProbeGateway`；`_close_probes`（`:1690`）在 `finally` 回收。
- warmup：`_execute_warmup` 内按 observation 切片捕获（`captured_before = len(recorder.captures)`，`:1749-1759`），避免多次 warmup 轮捕获串轮；每次 observation 的 records 构建轨迹后 `_merge_trajectory` 合并（`:1761-1788`），写出 `warmup/trajectory.jsonl`（`:1793`），warmup 汇总含 `trajectory`（`:1806`）。仅传本 observation 的 captures，避免 `build_trajectory` 因累积捕获报错（hidden live warmup_repeat>1 缺陷已在此修复）。
- measurement：`_execute_case` 构建 `TrajectoryStore`（`:1970`），`build_trajectory(records=..., captures=recorder.captures, stage="measurement")`（`:1973`），写 `case_dir/trajectory.jsonl`（`:1979`），summary（`:1980`），并在 case archive 中输出 `trajectory` 与内部 `_trajectory`（`:2102-2113`）。
- 合并与摘要：`_merge_trajectory`（`:1657`）重排序列号合并多轮；`_trajectory_summary`（`:1663`）输出 schema/repeat/记录数/segments/指纹/records；`_repeat_normalized_store`（`:1675`）与 `_repeat_normalized_fingerprint`（`:1686`）用于跨 repeat 稳定性比较（忽略 repeat 坐标本身）。
- suite 级：`trajectories_by_repeat[(case_id, repeat)]`（`:1331`）收集每个 case 的轨迹，payload 传 `trajectories=`（`:1452`）、断言 `_trajectory_assertions`（`:1502`）；`_trajectory_aggregate`（`:1148`）汇总 totals/by_case/status；`_trajectory_assertions`（`:1205`）校验 `require_identical`、声明配置、捕获数、missing 列表、`CACHE-IDENTICAL` 跨 repeat 指纹一致；仅当数据集声明 `trajectory` 时输出 report `trajectory` 块（`:1482`）。

### 2.4 数据集 schema 3.0（修改 `backend/benchmark/datasets.py`）

- `SUPPORTED_CONTEXT_SCHEMA_VERSIONS = ("2.1", "3.0")`（`datasets.py:49`），2.1 语义完全不变（cache-v2 回归测试覆盖）。
- `ContextDataset.trajectory: Mapping[str, Any]`（`:362`）；允许键集新增 `trajectory`（`:789`）。
- `_parse_context_trajectory`（`:1092`）：宽松校验 `schema/capture/compare/segments/require_identical` 形状（`wire-view/1`、`probe`、`strict`，segments ∈ `{stage,kind,attempt,status}`），拒绝未知键/非法枚举；loader 在 `:1121` 接受 2.1/3.0，并在 `:1192-1212` 解析可选顶层 `trajectory`（缺失为空映射）。
- 测试：`backend/tests/harness/benchmark/test_cache_v3_dataset.py`（12 tests）覆盖 2.1/3.0 共存、trajectory 解析、与 cache-v2 的 case 差异、fixtures/profiles/identity/预算、确定性加载、suite 解析、gate 声明、cache-v2 无 trajectory 仍可加载、可选块/未知键/非法 schema 拒绝。

### 2.5 确定性指纹规范化（修改 `backend/benchmark/reporting/call_records.py`）

- `_VOLATILE_SEGMENT_DIGEST`（`call_records.py:45-48`）：`collapse:<digest>` 由会话事件摘要重新铸造，跨 repeat/replay 变化但逻辑块相同。
- `_canonical_source_ref_id`（`:172-190`）扩展把 `collapse:<digest>` 规范化为 `collapse:<id>`；新增公共导出 `canonicalize_volatile_identifiers`（`:189`，`__all__` 同步），供 wire 捕获复用同一口径。原有 `run-<id>`/`inv-<id>` 规范化与 `VOLATILE_RECORD_FIELDS` 不变（`comparison_reference_call_id` 等仍按既有语义过滤）。

### 2.6 cache-v3 资产（新增 `benchmarks/cache-v3/`）

- `dataset.json`：schema 3.0 / dataset_id `cache-v3` / version `1.0.0`；23 个 case 与 cache-v2 逐字一致，仅 `CACHE-IDENTICAL.context.repeat=2`；顶层 `trajectory` 块 `{schema: wire-view/1, capture: probe, compare: strict, segments: [stage,kind,attempt,status], require_identical: true}`；fixtures 复用 cache-v1 合成 fixture；profiles/suite 预算各 +1（smoke 3 / standard 7 / business 22 / full 24 / suite 24），保证 repeat=2 的额外 admission。
- `suite.json`：`kind=context`、`assembly=host.control_api`、`repeat=2`；`gate.json` 保留 cache-v2 阈值并新增声明式 `trajectory` 块（`require_identical`/`baseline_dir`；`context evaluate --gate` 当前不消费该块，作为约定保留）。
- `README.md`：数据集差异、profiles、运行命令、门禁、基线契约与已知限制。
- 基线 `baselines/v3.0.0-baseline1/`（149 文件）：`baseline.json`（实验版本指纹：dataset/suite SHA-256、harness 指纹、source commit/dirty 状态、execution_mode/repeat/seed、totals/aggregates/aggregates_by_stage/suite_assertions/reproducibility）、`trajectory-fingerprints.json`（23 cases/24 测量轨迹，per case 指纹与 segments）、`context-report.{json,md}`、每 case 的 `calls.jsonl`/`trajectory.jsonl`/`context-diff.json`/`record/` 与 `warmup/`、`SHA256SUMS`、`README.md`、`reproducibility.json`。
- 基线数据（离线 full，两次一致）：measurement attempts 110 + warmup attempts 8，合计 118；input 174,168 tok、cache_read 152,196（ratio 0.8738）、cache_miss 21,972、output 4,253、estimated_input 73,065、compaction_events 1、provider_reported_calls 0；trajectory totals cases 23 / trajectories 24 / records 110 / status captured 110。

### 2.7 批次门禁登记

- `backend/scripts/batches.json` 末尾追加 `CCO-P1`（第 42 批），required_files 覆盖实现/测试/资产/计划/本报告，required_tests 覆盖 4 个 benchmark 测试文件；累计门禁会回放全部历史批次要求。
- `backend/scripts/check.py:82-86`：`_required_path` 的仓库根解析前缀新增 `benchmarks/`，使根目录 benchmark 资产可在 required_files 中声明（其余路径语义不变）。

## 3. 验收结果

### 3.1 P1 验收标准（计划 §3）

| 标准 | 结果 | 证据 |
|---|---|---|
| 同一轨迹重放：调用集合与指纹一致 | PASS | cache-v3 两次独立 offline full run；`reproducibility.json`：117 条确定性调用记录、30 条轨迹逐条一致（`deterministic_records_identical=true`，`problems=[]`）；`test_identical_replays_share_call_set_and_fingerprint` |
| 人工插入轨迹变化可检出 | PASS | `test_artificial_prompt_insertion_is_detected`（首分歧位置）、`test_inserted_message_diverges_at_index`、`test_inserted_leading_turn_still_reports_prefix_drift`、`compare_trajectories` missing/extra 检测 |
| 不改变生产装配 | PASS | P1 新代码全部位于 `backend/benchmark/`（观测层）；未修改 `backend/src/harness_core|adapters|application|host`；cache-v3 经生产 `host.control_api` 装配与真实 Builder/Adapter 路径运行，probe 仅包装模型网关 |
| 不以 Fake 命中率为验收 | PASS | 离线 report `provider_reported_calls=0`、provider 缓存字段 `null`、命中率为 journal 模拟口径；基线只记录不判定“优化成功”；`trajectory` 断言与调用指纹才是本批验收对象 |
| 保存优化前完整轨迹 + 版本指纹 + 分段汇总 | PASS | `benchmarks/cache-v3/baselines/v3.0.0-baseline1/`（baseline.json/trajectory-fingerprints.json/context-report/每 case 轨迹/SHA256SUMS） |

### 3.2 固定轨迹验收口径（cache-v3 README）

1. 同模式、同 seed、同数据集重复执行 → 调用集合与轨迹指纹一致：PASS（两次独立 run + `CACHE-IDENTICAL` repeat=2 的 warmup→measurement 断言）。
2. 缓存优化改动后必须显式报告轨迹差异、不得以命中率掩盖语义变化：由 `baseline_compare` + 轨迹指纹/`compare_trajectories` 提供；后续批次复用。
3. `CACHE-IDENTICAL` 至少重复两次：PASS（`context.repeat=2`，suite `repeat=2`；report `suite_assertions` 中 `trajectory.stability.CACHE-IDENTICAL=true`）。

### 3.3 命令与退出码

命令均在 `backend/` 下执行（`uv run --locked`，打印的 `sys.executable` 位于 `backend/.venv`）。

| 命令 | 结果 |
|---|---|
| `uv run --locked python -m pytest tests/harness/benchmark -q -p no:cacheprovider --basetemp=.artifacts/pytest-bench3` | **PASS** — 229 passed，exit 0 |
| `uv run --locked python -m pytest tests/harness/benchmark tests/harness/architecture tests/harness/security/test_context_revocation.py tests/harness/security/test_context_compaction_privacy.py tests/harness/contracts/test_context_manifest_baseline.py -q -p no:cacheprovider --basetemp=.artifacts/pytest-cco2` | **PASS** — 259 passed，exit 0 |
| `uv run --locked python -m ruff check src benchmark tests/harness` | **PASS** — All checks passed，exit 0 |
| `uv run --locked python -m ruff format --check benchmark/adapters/wire_capture.py benchmark/reporting/call_records.py tests/harness/benchmark` | **PASS** — 25 files already formatted，exit 0 |
| `uv run --locked python -m mypy src/harness_core src/harness_adapters src/harness_application src/harness_host` | **PASS** — no issues in 194 source files，exit 0 |
| `uv run --locked python scripts/evaluate.py context run --suite ../benchmarks/cache-v3/suite.json --mode offline --profile full --output-dir .artifacts/cache-v3-baseline/run-N`（N=1,2） | **PASS** — 24 admissions/23 cases，pass_rate 1.0，exit 0 |
| 两次 run 的确定性调用记录 + 轨迹比较脚本（`compare_runs.py`） | **PASS** — measurement 24 cases / warmup 6 cases / calls 117 / trajectories 30，全部一致 |
| `uv run --locked python scripts/check.py --batch CCO-P1` | **PASS** — 见 §3.4 |

### 3.4 统一门禁

`uv run --locked python scripts/check.py --batch CCO-P1`：**overall: PASS，exit 0**（2026-12-13 实测，日志 `backend/.artifacts/gate-CCO-P1.log`）

| 门禁步骤 | 结果 |
|---|---|
| required files（累计 42 批，含本报告/cache-v3 资产/基线文件） | PASS（0 缺失） |
| ruff check（`src/harness_core src/harness_adapters src/harness_application src/harness_host tests/harness scripts`） | PASS — All checks passed，exit 0 |
| ruff format --check（同上范围） | PASS — 469 files already formatted，exit 0 |
| mypy（4 个 Harness 包） | PASS — no issues found in 194 source files，exit 0 |
| pytest `tests/harness`（`--basetemp` 在 `.artifacts`、JUnit 写入 `backend/.artifacts/junit/CCO-P1.xml`） | PASS — **2020 passed, 4 skipped**，exit 0（4 skip = 2 个既定 contract skip + 2 个需 `HARNESS_LIVE_MODEL_TESTS=1` 的 live skip） |
| required tests executed（JUnit 校验本批 5 个必测文件实际执行且未 skip） | PASS |
| build wheel（`harness_core-0.1.0` sdist+wheel） | PASS，exit 0 |
| harness wheel excludes business packages | PASS |
| create isolated venv / `pip install --no-index --no-deps` / 仓库外导入 | PASS，exit 0 |

## 4. NOT RUN 与已知限制

- **真实 Provider / live 付费运行 NOT RUN**：本批未调用任何收费模型（遵守计划与仓库规则）；`live_paid` 门禁、`context run --mode live`、真实 Provider usage/cache 字段采集均未运行。因此 P1 的“优化前基线”是**离线 Fake 口径**；真实 cache_read/cache_write/latency 需由后续 live 批次（或用户显式授权的小额 smoke）补齐。
- **`context evaluate --gate` 不消费 `trajectory` 块**：该块是声明式约定；跨 run 轨迹比较当前通过基线目录 + `compare_trajectories`/`baseline_compare` 完成，未新增 CLI 子命令。
- **warmup repeat>1 的目录命名**：同一 case 的 warmup 目录不带 repeat 后缀，`CACHE-IDENTICAL` repeat=2 的第二次 warmup 会覆盖第一次的 `warmup/trajectory.jsonl`（suite report 的 aggregates 仍包含两次 attempts：warmup attempts 8 vs 持久化 7 条 calls）。为既有命名行为，非本批引入；轨迹断言使用 report 内存聚合，不受覆盖影响。
- **`mypy src`（计划 §3 写法）会带出 22 条既有业务包错误**（`src/otakuneko_infrastructure`/`src/otakuneko_services`，与 P1 无关）；门禁只检查 Harness 包，P1 已验证 `mypy src/harness_*` 干净。计划中的该命令按“Harness 包范围”执行并记录差异。
- **离线缓存命中为 journal 模拟口径**，不是 Provider 真实缓存；`provider_cache_*`/latency 在离线 report 中为 `null`，不得用于宣称优化收益。
- **工作区既有未提交改动**：仓库中 Context 管理/邮箱/去重等既有 dirty 文件不是本批产物；本批只增量修改上述文件，未回滚或格式化无关代码。
- 旧 worktree/数据库未读取、未导入、未修改；未提交 commit。

## 5. 修改文件清单

新增：

- `backend/benchmark/trajectory.py`（648 行）
- `backend/benchmark/adapters/wire_capture.py`（259 行）
- `backend/tests/harness/benchmark/test_cache_v3_trajectory.py`（19 tests）
- `backend/tests/harness/benchmark/test_cache_v3_benchmark.py`（5 tests）
- `backend/tests/harness/benchmark/test_cache_v3_dataset.py`（12 tests）
- `backend/tests/harness/benchmark/test_wire_capture.py`（6 tests）
- `benchmarks/cache-v3/{dataset.json,suite.json,gate.json,README.md,baselines/v3.0.0-baseline1/**}`

修改：

- `backend/benchmark/context_runner.py`（trajectory 接入：warmup/measurement/suite 聚合与断言）
- `backend/benchmark/datasets.py`（context schema 3.0 + optional trajectory 块）
- `backend/benchmark/reporting/call_records.py`（`collapse:<digest>` 易变指纹规范化 + 公共 helper）
- `backend/scripts/batches.json`（追加 CCO-P1）
- `backend/scripts/check.py`（required_files 根目录 `benchmarks/` 解析）

## 6. 下一步（CCO-P2 起点）

- 任何缓存/上下文改动后，用同一 cache-v3 数据集跑 offline full，先比较：调用集合与 `tool_definitions`/messages 摘要是否逐条不变；变化必须显式列为轨迹分歧，不得只看命中率。
- 真实收益（provider cache_read/write、latency）需 live 小样本补测；离线 journal 模拟命中率不能证明 Provider 前缀缓存收益。
- 基线目录只读复用：后续 run 报告 `source.git_commit`/`baseline_version` 与 `v3.0.0-baseline1` 对齐后再更新基线，不覆盖 P1 基线。
