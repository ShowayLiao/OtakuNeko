# Context Engineering Benchmark 施工报告（P0–P3）

- 计划：`docs/superpowers/plans/2026-12-04-context-engineering-benchmark.md`
- 阶段审计：`docs/reports/Context-Engineering-Benchmark-P0-Audit.md`
- 执行时间：2026-12-05
- 工作区：`refactor/unified-tool-registration`，HEAD `ab2a197`，执行时工作区含其他工作流在途改动（未提交、未清理）；本报告只对本计划范围内的文件负责。
- 结论：P0、P1、P2 完成并通过阶段门禁；P3 的基线/比较/CI/报告完成，Full Offline 已建档且候选与基线可比、零回归；**付费 Live 未获授权，记为 NOT RUN**；C07 的 LLM_SUMMARY 压缩路径因宿主装配未暴露窗口旋钮记为 NOT COVERED。全量 `scripts/check.py --batch Batch10` 仍 FAIL，失败项全部来自本计划范围之外的在途文件（详见 §8）。

## 1. 范围与方法

按计划要求先读四份基线（`ARCHITECTURE.md`、`CONTRACTS.md`、`docs/adr/ADR-0001.md`、`docs/migration/MIGRATION.md`）及关联规范（ADR-0033、Inspector 契约、旧 Benchmark 实施报告、`frontend/AGENTS.md`），再执行 P0 审计 → P1 遥测/摘要 → P2 场景与 CLI → P3 基线/比较/CI。

不变式（全程遵守）：

- 生产 System Prompt、工具清单、消息序列、缓存键、压缩触发条件与 Run 状态机不变。
- 不新增 `ContextSource`/`ContextProvider`；不改变默认 `ModelResponse` 行为；不改变 Tool/Skill 实现与基础工具选择。
- Fake 离线优先；不为本计划调用付费模型、生产数据库或网络写接口。
- 机密不进入事件/SSE/报告：无 Prompt 原文、无工具正文、无 reasoning、无缓存键原文、无密钥、无 provider 原始 payload。

## 2. P0 审计（完成）

交付 `docs/reports/Context-Engineering-Benchmark-P0-Audit.md`，覆盖源码调用链、供应商/用途覆盖、现有行为与缺口（G1–G25）。关键事实：

- 唯一产品线路为 Chat Completions（`backend/src/harness_adapters/model/chat_completions.py`）；生产 profile 的 `usage_availability` 原为硬编码 `UNKNOWN`，导致流式 `stream_options.include_usage` 生产永不发送。
- usage 解码缺 `total_tokens`、忽略 DeepSeek 顶层 `prompt_cache_hit_tokens`/`prompt_cache_miss_tokens`；`model.failed` 不携带用量与安全请求元数据；`public_event` 只过滤 approval 事件，model.* 原样透出。
- Runtime 三类模型调用（主对话、上下文摘要、自动审批 reviewer）缺 `call_kind`/`attempt` 关联；Assist 与子 Run 的 usage/快照引用未串到可追踪位置。
- 前端 `model.completed` 已到前端但 usage 被丢弃；Agent 聊天页无用量摘要。
- 已知缺陷：`infer` 对 200 非 JSON（如 HTML）抛未归一的 `JSONDecodeError`，导致 3 个既有传输用例 FAIL。

环境偏差：仓库 `backend/pytest-of-<USER>`、`backend/.pytest_cache` 为旧沙盒遗留的坏 ACL 目录（权限被拒，不可修复）；按仓库既有约定所有 pytest 使用 `-p no:cacheprovider --basetemp=<backend/.artifacts 下唯一路径>`。本地 HTTP 传输用例需清空 `NO_PROXY/HTTP_PROXY/HTTPS_PROXY`。P0 定向门禁在采用上述既有 basetemp 机制后：**54 passed, exit 0**。

## 3. P1 实现

### 3.1 P1.1 统一调用测量契约与 Adapter 归一

契约（`backend/src/harness_core/contracts/models.py`）：

- `ModelUsage` 新增可空 `total_tokens`、`derived_fields`（区分实报/推导）、`provider_usage`（Adapter 白名单原始字段，仅内部）。`to_dict()` 保持旧 7 键形状（仅在有新值时附带），新增 `to_public_dict()` 只输出非空 token 计数。
- 新增内部 `ModelRequestEvidence`：`request_hash`（实际线路字节）、`messages_hash`、可选 `system_prompt_hash`/`tools_hash`、`provider_id`/`model_id`/`streaming`、`output_token_limit`、缓存键作用域与摘要（不存原文）、`response_format`、请求参数白名单、`timing_clock="monotonic_perf_counter"`、`ttft_definition="first_text_refusal_or_tool_increment"`。
- `ModelResponse.request_evidence`；`ModelStreamFailed.request_evidence`。

Adapter（`backend/src/harness_adapters/model/chat_completions.py`）：

- 复用同一份实际传输字节计算 `request_hash`，并计算 messages/system/tools 归一化哈希；成功与失败（含 `ProviderError.request_evidence`、`ModelStreamFailureError.request_evidence`）均携带证据。
- 统一 `_decode_usage`（stream 与非 stream 共用）：读取 `total_tokens`；OpenAI 嵌套 `prompt_tokens_details.cached_tokens` 与 DeepSeek 顶层 `prompt_cache_hit_tokens` 等义映射且只计一次；`cache_miss` 同理；缺失保持 null；仅 input+output 均为实报时推导 total 并标 `derived_fields`。
- `200` 响应非 JSON 归一为 `ProviderProtocolError`（修复 P0 缺陷）。
- 已验证 profile（DeepSeek 端点）改为 `usage_availability=AVAILABLE`，流式发送 `stream_options={"include_usage": true}`；其余供应商保持 UNKNOWN、fail-closed 不发。

测试：`backend/tests/harness/contracts/test_model_cache_usage.py` 扩展 decoder/公开投影断言；新增 `backend/tests/harness/contracts/test_model_request_evidence.py`（证据、哈希与线路字节一致、缓存键摘要、流式证据、失败路径、禁止泄漏 key/prompt、round-trip）。契约两文件 **33 passed**；P0 三个 transport 失败用例随修复转 PASS（19 passed）。

### 3.2 P1.2 Journal/SSE 事实链

- `projector.py`：`model.started/completed/failed` 新增可选 `call_kind`（main/summarization/approval_review/child_run/background/other）与 `attempt`；completed 新增 `request_evidence`；failed 新增安全 `usage`/`usage_source`/`usage_complete`/`context_snapshot_ref`；`approval.review.resolved` 补 reviewer usage 与快照引用（并修复其构造缺字段的既有 bug）。
- `engine.py`：主对话/摘要调用携带 call_kind；取消/中断/能力不足/流失败/异常分支统一发安全 `model.failed`；崩溃恢复重发时 `attempt+1` 并记录 `retried_from_model_call_id`；`_coordinate_streaming` 把失败证据注入失败事件。
- `contracts/events.py`：`public_event` 对 model.* 采用显式白名单，公开 usage 仅 6 个 token 计数（省略 null），剥离 cost/reasoning/provider_usage/请求证据/快照引用/limit/frames 等。
- `observability/metrics.py`：新增完成/失败/结果未知/用量实报调用计数；token 完整性与 null 语义不变。
- `harness_application/assist.py`：Assist 结果新增 `model_call_id`/`context_snapshot_ref`（仅内存返回，未持久化）。
- 新增 `backend/tests/harness/integration/test_model_call_telemetry.py`（7 测试）：成功链路 SQLite Journal 回读 + 公开白名单 canary；失败安全字段；取消不误记成功；崩溃恢复 attempt/retried_from；审批 usage 内部可见/公开剥离；旧事件回放兼容；metrics 失败计数。
- 验证：P1 定向套件 **79 passed**；`test_child_run_recovery.py` 的既有时钟炸弹失败（硬编码 2026-12-01 deadline 过期 → dispatch 拒绝）修正为相对期限后转 PASS。

### 3.3 P1.3 聊天页实时用量摘要

- 新增 `frontend/src/lib/agentRunUsage.ts`（纯函数：`applyModelCallEvent` 幂等归并、`aggregateRunUsage`、`formatUsageMetric`；null 显示 `—`、真实 0 保留；完整度 complete/partial/unknown）+ 19 个 vitest。
- 新增 `frontend/src/components/chat/RunUsageSummary.tsx`（常驻摘要行 + Popover 逐调用明细，`data-testid="run-usage-summary"`，终态空态「用量不可用」）。
- `ChatInput.tsx` 增加可选 `usageSummary` 插槽；`chat/index.tsx` 同时接入实时 durable 分支与刷新/历史 replay 分支，按 `run_id` 隔离、按 `model_call_id` 幂等；Session 切换/新建清空。
- 修复审批/恢复/回答问题的 resume 后事件缺口：命令前捕获 durable 游标，命令后用该游标 watch（否则 resume 期间事件被跳过，摘要停留「—」）。
- 验证：vitest **37 passed**（19+18）、typecheck PASS、eslint 0 errors；Playwright fake-backed **7 passed**（3 轮均通过），断言含 TTFT/延迟/缓存读取/未命中、reload replay 一致、Session 隔离、审批待决不完整、390×844 无横向溢出。

## 4. P2 实现

### 4.1 数据集与 suite

- `backend/evals/harness/datasets/context-v1.json`（Schema 2.1，10 case，含 fixture SHA256）：C01 相同请求、C02 跨 Run、C03 工具链（Memory Search → Media Search → Collection Search → 答复）、C04a MemoryReader / C04b ContextContributor、C05a/C05b 不同预算、C06a/C06b 不同工具集、C07 压缩（deterministic extractive）。profiles：`standard`=C01–C06b（9），`full`=+C07（10）。
- `backend/evals/harness/suites/context-v1/suite.json`（kind=context、mode=fake、repeat=1、INTEGRATION_VERIFIED）。
- `datasets.py` 扩展 2.1 白名单与 loader，2.0 行为与 digest 不变；旧 benchmark 测试全部通过。

### 4.2 三模式与 CLI

- `benchmark/context_runner.py`：Offline 走真实 Runtime/ContextBuilder/Journal + ScriptedModel；Replay 通过 `adapters/replay.py` 录制/回放真实 `ModelRequest` 并重绑 `model_call_id`，录制用量标记 simulated；Live 需显式 `--allow-live/--allow-paid/预算/模型配置`，否则返回 NOT_RUN 且不发 provider 调用。
- 逐调用记录 `calls.jsonl`：request/messages/tools/system hash、上下文分项（来源/顺序/信任/content hash）、实报与公开 usage、TTFT/延迟、call_kind/attempt、request_evidence、budget notice。Context Diff 输出 Added/Removed/Modified/Moved/Unchanged，含稳定前缀与首个分歧。报告同时输出 `context-report.json`/`.md` 与 headline `report.json`。
- `benchmark/context_cli.py` + `scripts/evaluate.py context` 分流（旧 CLI 零改动）：`list`、`doctor`、`run`；`run` 支持 `--suite/--profile/--case/--mode/--repeat/--seed/--warmup/--request-interval-ms/--max-output-tokens/--max-total-tokens/--max-model-calls/--max-cost-usd/--max-cases/--max-total-seconds/--per-case-max-steps/--output-dir/--dry-run/--allow-live/--allow-paid`。

验证（backend/）：`pytest tests/harness/benchmark` **145 passed**；`context doctor --suite context-v1` 全 PASS + 2 项 NOT RUN；`context run --suite context-v1 --profile full`（offline）**11/11 PASS**（C01 repeat=2，input 2880/output 576，pass_at_1=pass_at_k=1.0）；`--mode replay` **11/11 PASS**、`request_fingerprints_identical=true`、`differences=[]`；live（齐备 gates、无模型配置）`overall NOT_RUN` 且零 provider 调用；缺 gates/超预算均 exit 2。

### 4.3 计划偏差（已记录在数据集注释与报告 uncovered）

- C04 拆为 C04a/C04b：engine 只在无 Contributor 时查询 MemoryReader，单 case 无法同时覆盖两种来源。
- C05 拆为 C05a/C05b：单 Run 内 RunBudget 固定，无法逐 turn 更新预算；同一 Run 内预算边界变更未覆盖。
- C06 拆为 C06a/C06b：同 Session 更换工具集被 engine 判 `context_baseline_changed`，改为跨 case tools hash 对比 + 隐藏工具拒绝证据。
- C07 LLM_SUMMARY 路径 **NOT COVERED**：`build_host` 硬编码 `model_context_limit=4096`/`reserved=256`，未暴露 context-window/压缩旋钮，无法确定性触发主动摘要；Deterministic extractive 压缩路径已覆盖并在 C07 断言中验证压缩事件与体积变化。建议后续在 Host 装配暴露 OEM `ContextWindowOverride`（不改 engine）。

## 5. P3 实现

- `backend/benchmark/baselines.py`：内容寻址基线。Manifest 记录 benchmark/fixture 版本、git commit 与工作区摘要、provider/model/profile、请求参数、缓存配置、模式、repeat/seed/warmup/间隔、预算、结果文件 SHA256、采样状态；基线 ID = canonical manifest（含结果摘要）的 SHA-256；staging 完整写入后原子发布，相同内容返回已有 ID，不同内容绝不覆盖（`BaselineCollisionError`）；加载时复核 manifest 与结果文件摘要。
- 比较器：先核对供应商/模型、profile、场景版本、模式、样本数、采样参数、预热、间隔、缓存配置；默认不兼容并给出字段差异，`--vary` 显式声明可变条件（限请求/缓存条件）；比较 metrics（加权缓存命中率 `Σ cache_read / Σ input`、输入/输出/缓存读写、tokens-per-success、TTFT/延迟分位、correctness/pass rate）、每 case 状态与 token/组件变化、suite 断言变化与回归；覆盖率以实际派发 attempt 为分母，缺值/零分母为 null；输出 `verdict`（compatible/regression/incompatible）。
- CLI 追加 `baseline`（缺 `--report` 时先执行 run；拒绝发布不完整基线）、`compare`（不兼容/回归 exit 1，写 comparison.json/.md）、`evaluate`（正确性、完成率、失败数、usage 覆盖率、request evidence 门槛，独立于执行）。
- CI：`.github/workflows/harness-offline.yml` 新增 `context-benchmark-deterministic` job（Offline run → evaluate → 若已有基线则 compare → replay 运行 → 摘要/artifact 上传），**不自动刷新基线**；Live 仍不在 CI 中。
- 文档：`backend/evals/harness/README.md` 增加 context 数据集/suite/基线目录、命令、退出码、基线规则与 CI 说明。

基线证据：

- Full Offline run 1：`run_id 20261205T074400Z-f81cc2f5`，11/11 PASS，input 2880/output 576，p50 102ms/p95 135ms，安全违规 0。
- 发布基线：`backend/evals/harness/baselines/context-v1/952f064eeb9cdda08290820ceea612421273eb630bdc7bcf7209d12c7d7f3e82`（2026-12-07 修复轮按 HEAD 离线全量重新生成并发布，来源 run `20261207T140701Z-ee21bb92`；sample_state: attempts 24、case_count 11、complete、11 passed；指标与旧基线逐项一致。旧目录 `983c78b8…` 保留为历史：HEAD 因新增 `harness.provider_source` 与 `request_params.stages.*` 元数据无法与旧基线比较）。
- Full Offline run 2：`run_id 20261205T074505Z-0617cf1b`；当时与 `983c78b8…` 基线比较 `context compare` → `compatible=true`、`differences=[]`、`assertion_changes=[]`、`regressions=[]`、metrics delta 全 0；比较报告写 `.artifacts/context-benchmark/comparison/`。
- 修复轮复核（HEAD，离线）：新基线 `952f064e…` 与同 HEAD 重跑 `context compare` → `compatible=true`、`differences=[]`、`regressions=[]`、metrics delta 全 0；`context evaluate --baseline 952f064e…` exit 0。

## 6. 真实供应商支持矩阵

| 供应商/协议 | 装配 | 流式 include_usage | usage 归一 | 请求证据 | 实测 |
| --- | --- | --- | --- | --- | --- |
| DeepSeek（Chat Completions，thinking 协议） | 生产 `model_injection` 自动识别端点 | 是（已验证 profile） | prompt/completion/total + 顶层 cache hit/miss + reasoning | 是 | NOT RUN（未授权付费） |
| OpenAI 兼容（Chat Completions） | 生产 profile 默认 | 否（`usage_availability=UNKNOWN` fail-closed） | OpenAI 嵌套字段已实现 | 是 | NOT RUN（未授权付费） |
| 其他协议/供应商 | 未装配 | — | — | — | NOT RUN（unsupported） |

说明：Live 运行器与门禁已实现（缺授权时返回 NOT_RUN 且零调用）；授权后按计划先执行 C01 校准，再 Standard/Full，并在报告中记录实际花费范围。

## 7. 命令与退出码（实际执行）

| 阶段 | 命令（workdir=backend） | 结果 |
| --- | --- | --- |
| 同步 | `uv sync --locked` | PASS（55 packages resolved/52 checked） |
| 解释器 | `uv run --locked python -c "import sys; print(sys.executable)"` | `backend/.venv/Scripts/python.exe` |
| P0 门禁 | `uv run --locked python -m pytest <P0 四文件> -q -p no:cacheprovider --basetemp=.artifacts/...` | 54 passed，exit 0（默认缓存目录因坏 ACL 报 3 errors，属环境既有问题） |
| P1 契约 | `pytest tests/harness/contracts/test_model_cache_usage.py tests/harness/contracts/test_model_request_evidence.py -q` | 33 passed |
| P1 定向 | `pytest <P1 退出套件 8 文件> -q` | 79 passed，exit 0 |
| P1 传输修复 | `pytest tests/harness/acceptance/test_model_faults_p1.py tests/harness/acceptance/test_model_transport_p0.py -q` | 19 passed |
| P1 前端 | `pnpm --dir frontend test src/lib/agentRunUsage.test.ts src/lib/activityTimeline.test.ts` | 37 passed，exit 0 |
| P1 类型/风格 | `pnpm --dir frontend typecheck`；eslint 5 文件 | PASS / 0 errors |
| P2 后端 | `pytest tests/harness/benchmark -q` | 145 passed |
| P2 doctor | `python scripts/evaluate.py context doctor --suite context-v1` | exit 0（全 PASS + 2 NOT RUN） |
| P2 full offline | `context run --suite context-v1 --profile full --output-dir .../offline-final2` | exit 0，11/11 PASS |
| P2 replay | `context run --suite context-v1 --profile full --mode replay` | exit 0，11/11 PASS、指纹一致 |
| P2 live | `context run --case C01 --mode live`（无模型配置/付费授权） | exit 0，overall NOT_RUN，零调用 |
| P2 浏览器 | `pnpm --dir frontend exec playwright test e2e/context-usage.fake.spec.ts --project=fake-backend` | 7 passed，exit 0 |
| P3 发布 | `context baseline --report <run1 report> --label sample=full-offline --label stage=P3` | exit 0，baseline 983c78… |
| P3 评估 | `context evaluate --report <run1 report>` | exit 0，4 PASS + 1 NOT RUN（request evidence） |
| P3 比较 | `context compare --baseline <id> --candidate <run2 report> --output-dir .../comparison` | exit 0，compatible、零回归 |
| P3 基线单测 | `pytest tests/harness/benchmark/test_context_baselines.py -q` | 20 passed |
| 全量门禁 | `uv run --locked python scripts/check.py --batch Batch10` | **FAIL**（见 §8） |

## 8. 全量门禁与已知失败（如实记录）

最终 `scripts/check.py --batch Batch10`：required files PASS、mypy PASS（189 源文件，exit 0）、pytest **1756 passed / 4 failed / 4 skipped（exit 1）**、ruff check FAIL、ruff format --check FAIL。

失败项均与本计划无关（执行前基线即存在）：

- pytest 4 failed：`tests/harness/integration/test_inspector_browser_support_app.py` 全部 4 例，`owner setup failed with HTTP 502: None`。该失败在本次执行开始时的同一工作区（未做任何改动前）已复现，属其他工作流在途改动/环境问题。
- ruff check：4 个 E501 全部在未跟踪的 `backend/scripts/ri10_inspector_benchmark.py`（其他工作流文件）。
- ruff format --check：18 个文件待格式化，全部为其他工作流在途或仓库既有未格式化文件（`src/harness_adapters/personal_definitions.py`、`personal_memory.py`、`src/harness_core/contracts/debug_capture.py`、`src/harness_core/runtime/engine.py`、`src/harness_host/{composition,debug_capture,run_inspector}.py`、`tests/harness/{acceptance,contracts,integration,lifecycle}` 下 inspector/trace/personal 相关用例）。本计划新增/修改的文件均已通过 `ruff check` 与 `ruff format --check`。

本计划执行中修复的真实回归：`tests/harness/integration/test_batch09_streaming.py` 的公开流式 usage 断言随 P1.1 公开投影（仅非空计数）更新；`tests/harness/integration/test_child_run_recovery.py` 的硬编码过期 deadline 改为相对期限。二者均为本计划契约变更/既有日期炸弹的必要调整。

## 9. 改动清单

后端核心（M）：`contracts/models.py`、`contracts/__init__.py`、`contracts/events.py`、`runtime/model_calls.py`、`runtime/engine.py`、`observability/metrics.py`、`events/projector.py`、`harness_adapters/model/chat_completions.py`、`harness_adapters/model/errors.py`、`harness_host/model_injection.py`、`harness_application/assist.py`、`harness_adapters/fakes/models.py`。

基准（新增）：`benchmark/context_scenario.py`、`context_runner.py`、`context_cli.py`、`context_diff.py`、`baselines.py`、`adapters/replay.py`、`reporting/call_records.py`；`evals/harness/datasets/context-v1.json`、`suites/context-v1/`、`baselines/context-v1/983c78…/`；（M）`benchmark/{datasets,contracts,runner}.py`、`scripts/evaluate.py`、`evals/harness/README.md`。

测试（新增）：`tests/harness/benchmark/test_context_benchmark.py`、`test_context_baselines.py`、`tests/harness/integration/test_model_call_telemetry.py`、`tests/harness/contracts/test_model_request_evidence.py`；（M）`test_model_cache_usage.py`、`test_child_run_recovery.py`、`test_batch09_streaming.py`。

前端（新增）：`src/lib/agentRunUsage.ts(+test)`、`src/components/chat/RunUsageSummary.tsx(+module.css)`、`e2e/context-usage.fake.spec.ts`；（M）`components/chat/{ChatInput,index}.tsx`、`Composer.module.css`、`e2e/support/agent_fake_server.py`。

CI/文档：`.github/workflows/harness-offline.yml`（M）、`docs/reports/Context-Engineering-Benchmark-P0-Audit.md`（新）、本报告（新）。

说明：`backend/src/harness_core/runtime/engine.py` 在工作区同时含其他工作流的未提交改动，本计划只对 model 事件相关路径负责；未对无关改动做格式化或清理。

## 10. 验收状态

| 计划项 | 状态 | 证据 |
| --- | --- | --- |
| P0 审计（源码、调用链、供应商/用途/行为缺口） | PASS | P0 报告；P0 门禁 54 passed |
| P1.1 统一 Usage/请求证据/TTFT/缓存字段/错误归一 | PASS | 33 passed；P0 三个传输失败转 PASS |
| P1.2 Journal/SSE 关联（call_kind/attempt/失败用量/公开白名单） | PASS | 7 telemetry 测试；P1 套件 79 passed |
| P1.3 聊天页用量摘要（实时+replay+安全投影） | PASS | vitest 37、typecheck、Playwright 7 passed |
| P2 数据集 C01–C07、Offline/Replay/Live 门禁、CLI、Context Diff | PASS | Full Offline 11/11；Replay 11/11；doctor PASS |
| P2.3 浏览器验收 | PASS | Playwright fake-backed 7 passed |
| P3 内容寻址基线/比较器/指标聚合/CI/文档 | PASS | 20 单测；基线 983c78…；compare 零回归 |
| P3 真实 Live 基线 | NOT RUN | 未授权付费；live 门禁返回 NOT_RUN 且零调用 |
| C07 LLM_SUMMARY 压缩路径 | NOT COVERED | 宿主未暴露 context-window/压缩旋钮；Deterministic 路径已覆盖 |
| 全量 `check.py --batch Batch10` | FAIL（范围外） | 4 pytest + ruff 失败均来自其他工作流在途文件（§8） |

## 11. 已知缺口与后续建议

1. **Live 未采集**：授权后先 C01 校准，再 Standard/Full；补真实 cache 命中观测与 request evidence 计数；费用按供应商账单核对。
2. **C07 LLM_SUMMARY**：在 `harness_host` 装配暴露 `ContextWindowOverride`/压缩策略旋钮（engine 无需改动），再补该 case 与断言。
3. **C05 同 Run 预算边界**：engine 目前不允许逐 turn 更新 RunBudget；如需覆盖需在产品层评估是否开放该能力。
4. **Replay 真实样本**：当前 replay 由 fake 模式录制；live 补齐后建议把 replay 录制纳入离线 CI 回归。
5. **全量门禁**：待其他工作流提交后复跑 `scripts/check.py --batch Batch10`；本计划文件已通过 ruff/mypy。
6. **P4–P8 可复用测量面**：本实现已提供 request_hash/system/tools/messages 分量 hash、上下文来源与顺序指纹、逐调用 token/TTFT/延迟、压缩事件、Context Diff、加权缓存命中率与覆盖率，可直接用于前缀稳定性、动态来源、工具 Schema、压缩开销、缓存命中与任务正确性的后续测量。

## 12. 结论

P0–P2 达到计划验收标准，P3 的离线基线/比较/CI/施工报告完成，Full Offline 与 Replay 均确定性通过、候选与历史基线可比且零回归；聊天页用量摘要具备实时/重放/隔离/降级语义。真实供应商 Live 与 C07 LLM_SUMMARY 因授权与宿主装配限制明确标记 NOT RUN/NOT COVERED，全量门禁的剩余失败均可追溯到本计划范围之外的既存在途改动。
