# Context Engineering Benchmark — P0 审计报告

- 计划：`docs/superpowers/plans/2026-12-04-context-engineering-benchmark.md`（下称"计划"）
- 审计日期：2026-12-05
- 仓库基线：HEAD `ab2a197`（`refactor/unified-tool-registration`），工作区 **238 项未提交改动、0 staged**（backend 156 / docs 41 / frontend 40 / 其他零散）。本报告以**当前工作区源码**为准。
- 审计方式：Lead 组织 4 条只读审计线（模型线路 / Runtime-Journal-SSE / 前端 / Benchmark 基建）并行执行，Lead 汇总并复核关键结论；审计员只写 `.artifacts/context-benchmark/audit/*.md`，未改任何源码。
- 未执行项（诚实声明）：收费模型调用、生产数据库、真实用户数据、网络写接口、Live 质量套件、tau2 外部套件、全量门禁；`uv sync --locked` 已执行成功（Resolved 55 / Checked 52）。
- 审计原始证据：
  - `backend/.artifacts/context-benchmark/audit/wire.md`（135 行，task-1）
  - `backend/.artifacts/context-benchmark/audit/journal.md`（156 行，task-2）
  - `backend/.artifacts/context-benchmark/audit/frontend.md`（200 行，task-3）
  - `backend/.artifacts/context-benchmark/audit/benchmark.md`（168 行，task-4）

## 1. 审计范围与验收

对照计划 §2（现状判断）、§3（P0）、§4（P1）逐项核对：

1. 生产链路中 Session → Run → ContextBuilder → ModelGateway → Provider 的真实调用路径与上下文来源；
2. 已装配的 provider / 协议 / profile 与活跃性，请求字节的实际构造位置；
3. provider usage 报告 → 归一化 → Protobuf/契约 → Journal → SSE/Inspector/前端 → 预算/指标 的当前边界；
4. 模型事件的可关联性、失败/取消/恢复语义与公开投影；
5. Benchmark Runner / CLI / 数据集 / 预算 / 报告 / CI 的现有能力与扩展缝；
6. 与计划 P1.1/P1.2/P1.3、P2、P3 的落点与前置改动。

P0 退出条件（计划 L52-55）：拿到可回答计划问题的审计报告，并为 P1 确定唯一改动面与兼容策略。**本报告结论：满足进入 P1 的条件；P1 不需要改变 Run 状态机、压缩触发、现有 System Prompt/Tools/Messages 正文或 Cache Key 生成逻辑，改造集中在"用量/证据/关联/投影"层。**

## 2. 环境与门禁证据（实际命令与退出码）

| 命令（cwd=`backend/`） | 退出码 | 结果 | 说明 |
| --- | --- | --- | --- |
| `uv sync --locked` | 0 | PASS（Resolved 55 packages / Checked 52） | `UV_CACHE_DIR=.artifacts/uv-cache` |
| `uv run --locked python -c "import sys; print(sys.executable)"` | 0 | `backend/.venv/Scripts/python.exe`（Python 3.13.5） | 确认 venv |
| 计划 P0 定向 pytest：`tests/harness/contracts/test_model_cache_usage.py tests/harness/contracts/test_batch09_model_adapter.py tests/harness/benchmark/test_live_adapter.py tests/backend/integration/test_http_agent_events.py`（追加 `-p no:cacheprovider --basetemp=.artifacts/pytest-p0-gate-*`，清空 `NO_PROXY` 族环境变量） | 0 | **54 passed, 1 warning in 6.40s** | warning 为既有 starlette BlockingPortal DeprecationWarning |
| `uv run --locked python scripts/check.py --batch Batch10` | **1** | **FAIL**：ruff check 4 errors（`backend/scripts/ri10_inspector_benchmark.py:182/255` 等 E501）、ruff format --check 50 files 未格式化、pytest **8 failed / 1700 passed / 4 skipped**（137.76s）、mypy PASS、required files PASS | 失败均为**工作区在途未提交改动**引入（`scripts/ri10_*`、`tests/harness/lifecycle/*`、`engine.py` 审批在途修改、inspector 在途应用），审计时本会话未改任何文件；按 AGENTS 不擅自修改无关在途文件，如实记为 FAIL 并归因 |

8 个 pytest 失败清单（均 pre-existing，与本次计划无因果关系）：

- `tests/harness/acceptance/test_model_faults_p1.py::test_local_html_and_redirect_are_protocol_errors`
- `tests/harness/acceptance/test_model_transport_p0.py::{test_malformed_json_and_empty_choices_are_protocol_errors,test_html_and_redirect_are_protocol_errors}`
- `tests/harness/integration/test_child_run_recovery.py::test_independent_task_run_starts_without_a_conversation_session`
- `tests/harness/integration/test_inspector_browser_support_app.py` 4 个（fake app 启动 502）

其中 3 个 transport 失败根因经定向复现确认：`backend/src/harness_adapters/model/chat_completions.py:348` 使用 `body = response.json()` 未捕获 `json.decoder.JSONDecodeError`（HTML/非 JSON 响应），而测试期望 `ProviderProtocolError`。**这是真实缺陷，且正落在 P1.1"错误归一化/协议失败"范围内，将在 P1.1 修复并补测试。**

环境注意事项（写入 P1/P2 执行约束）：

- `backend/pytest-of-<USER>` 与 `backend/.pytest_cache` 为旧 sandbox 遗留不可读目录（DACL 不可读，跨机器 SID 残留）→ **所有 pytest 必须 `-p no:cacheprovider --basetemp=<backend/.artifacts 下唯一路径>`**；`scripts/check.py` 已内置 basetemp。
- 本地传输类测试须清空 `NO_PROXY/no_proxy/HTTP_PROXY/HTTPS_PROXY`，否则出现 `httpx.InvalidURL: Invalid port ':1]'`。
- 领域服务 PostgreSQL 用例在未配置 `OTAKUNEKO_TEST_POSTGRES_DSN` 时 skip。
- 前端必须直接调用 `pnpm`（corepack 解析到 v12.26.0 与项目 `pnpm@10.15.1` 冲突，报 `ERR_PNPM_BAD_PM_VERSION`）；Node v24.12.0。

## 3. 结论摘要

1. **产品只有一种线路协议**：OpenAI 风格 Chat Completions（`harness_adapters/model/chat_completions.py:213`）。差异仅在 reasoning 协议（DeepSeek thinking）与 structured output 线格式。装配为 `InjectedModelGateway` →（env 配置或浏览器 BYOK per-Run target）→ `ChatCompletionsModelGateway`（`harness_host/model_injection.py:123,177-191`、`otakuneko_backend/browser_agent.py:946-1004`）。
2. **产品 profile 的 `usage_availability` 恒为 UNKNOWN**（`harness_host/model_injection.py:286`），导致 `stream_options.include_usage` 在生产链路**永不发送**（`chat_completions.py:732-735`）；流式调用是否带 usage 完全取决于 provider 自发返回 → 生产流式用量长期缺失。仅测试 fixture 声明 AVAILABLE。
3. **请求字节唯一构造点** `chat_completions.py:262-271 _encoded`（`infer:306`、`stream_control:399` 各调用一次），同一份字节既作 HTTP body 又算 `request_digest`；无重试、无 attempt 证据（Runtime 与 Adapter 均不重发；恢复重试产生全新 `model_call_id` 且不引用原调用，`engine.py:3422-3443`、`recovery.py:29-32`）。
4. **Usage 解码只有 `_decode_usage`（`chat_completions.py:1204-1231`）**，stream/non-stream 共用；只读 `prompt_tokens/completion_tokens/嵌套 details/cost_usd_micros`，**不读 `total_tokens`、完全忽略 DeepSeek 顶层 `prompt_cache_hit_tokens`/`prompt_cache_miss_tokens`**，无原始字段保留、无实报/推导/缺失区分。
5. **流式失败丢失已解码 usage**：`ModelStreamFailed` 不携带 usage，`ModelStreamFailureError` 不携带，Runtime 无条件 `finish_model(usage=None)`（`engine.py:7915-7916`），`model.failed` 只有 error_code（`projector.py:502-538`）。
6. **TTFT 已按契约实现**：首个非空文本/拒绝文本/工具增量（`chat_completions.py:517-522`），单调时钟，非流式 null；`model.completed` 携带 `first_token_latency_ms`。Latency 同 `perf_counter` 单调时钟（`infer:384`、`stream:613`）。
7. **Runtime 内只有两个模型调用点**产 `model.*` 事件：主对话 `_call_model`（`engine.py:5815`，流式 6656）与上下文摘要/压缩 `_summarize_context`（`engine.py:5157`，含 AutoCompact 主动摘要 4987）。两者均经 `model_call_id` 关联、写 Journal、与 LoopFact 同事务。第三类自动审批 reviewer（`engine.py:8693` → `approval_reviewer.py:60-129`）只有 `approval.review.*` 事件，usage 只进预算不进证据。
8. **`public_event` 只白名单 approval 系事件**（`contracts/events.py:292-315`），`model.*` 全 payload 原样出 SSE：浏览器当前能看到 usage 全 7 键（含 cost/reasoning）、`context_snapshot_hash`、`context_budget`、`context_source_versions`、`limit/frames/content_bytes`，超出计划 P1.3 白名单。
9. **指标两套口径分叉**：`observability/metrics.py` 按事件聚合（完整性=completed 数==started 数，**忽略 model.failed**，无 total/cache_miss/TTFT 分布、无逐调用/失败计数）；`RunResult.usage_summary`（`engine.py:9409-9488`）按 budget 权威计数（含 reviewer 调用）。同一 Run 两处可相互矛盾。
10. **前端已能拿到 `model.completed` 全 payload 但丢弃 usage**：`activityTimeline.ts:247-260` 只消费 `model_call_id/decision/latency_ms`；聊天页无用量摘要，`UsageIndicator` 只在非 agent 模式渲染（`ChatInput.tsx:546`）；刷新/历史重放依赖 `replayRunActivities(afterSequence:0)`（`chat/index.tsx:1167-1251`），**用量必须同时接入实时 durable 分支与重放分支**。
11. **Benchmark 基建完整可扩展**：`backend/benchmark/` 已有 runner（783 行）、严格版本化数据集/suite schema（canonical SHA-256）、预算控制器、报告/compare、provenance、隔离环境、read adapter、Scripted/Live adapter；`scripts/evaluate.py`（633 行）扁平 argparse 可前置分流 `context` 子命令。缺口：`ExecutionMode` 仅 FAKE/LIVE（无 OFFLINE/REPLAY）、无 warmup/请求间隔/seed 注入/case 过滤/逐调用 JSONL、`_RecordingBudgetGateway` 只包 `infer` 未包 `stream_control`、无 max_model_calls/付费授权/价格表、`CaseMetrics` 无 cache_miss/total/TTFT、compare 无可比性校验、无内容寻址基线、`check.py` 不 lint `backend/benchmark`。
12. **场景可达性**：C01/C02/C03/C05/C06 在 Offline（fake/scripted）可构造；C04（动态内容）经 `context.contributors`/`FakeContextProvider` 可构造，但 required contributor 未暴露给 `build_host`；C07（压缩）Offline 只有确定性裁剪 `DeterministicCompactor`，LLM 摘要路径需给 build_host 增加 context window/compaction 旋钮。**Snapshot 本体不落 Journal（payload 仅 id+hash）→ 逐调用证据只能从 ModelGateway/JSONL 采集。**
13. **Live/付费档位**：本环境无 provider 凭据、未获付费授权 → 所有 Live 场景记 NOT RUN，不冒充 PASS；报告与 CI 以 `NOT_RUN`/reachability 表达。

## 4. 当前模型调用线路

```
装配
  B/browser_agent.py:946-1004 ──(model is None)──> H/model_injection.py:209-263 load_external_model_settings
        │  env HARNESS_MODEL_ENDPOINT/MODEL/API_KEY/SUPPORTS_STREAM...；缺省 provider_id="external", supports_stream=False
        ├─ H/model_injection.py:249-263 build_external_model → InjectedModelGateway(123)
        └─ B/browser_agent.py:952-971 无 server 配置时用 BYOK 占位 ExternalModelSettings(provider="browser-byok", supports_stream=True)
  每 Run：B/agent_http_api.py:655/697/807/937/1169/1232 with use_model_target(...), use_model_credential(...)
        └─ A/targets.py:40-47 continuation_target_id = target:<sha256(provider\0endpoint\0model)>
  InjectedModelGateway._gateway:177-191 → ChatCompletionsConfig + A/chat_completions.py:213 ChatCompletionsModelGateway
  可选并发门：H/composition.py:415-421 ModelRequestLimiter（H/config.py:71 max_in_flight_model_calls，默认 None）
执行（一次模型调用）
  R/engine.py:5815 _call_model → ContextBuilder.build → ModelRequest(6095-6134)
    → model.started(6202-6216) → R/engine.py:6228 流式 / 6235 非流式
  流式：R/engine.py:6656 _coordinate_streaming_model_call → R/model_calls.py:39-133 validated_model_stream
    → A/chat_completions.py:396-665 stream_control：_payload(703-736) → _encoded(262-271) → observe request_handoff(400-408)
      → httpx.stream(413-420) → streaming.py:44 iter_sse_frames → usage=_decode_usage(488-490) → ModelCompleted(627-631)
    → R/engine.py:7798 _complete_streamed_model → model.completed(projector:453-500) → 原子提交 → SSE
  非流式：A/chat_completions.py:301-386 infer → _decode_response(961-1021) → _decode_usage(1204) → R/engine.py:6236-6396
失败
  A/chat_completions.py:658-665 ModelStreamFailed → R/model_calls.py:23-36 ModelStreamFailureError
    → R/engine.py:6770 handle_failure → 7901 _fail_streamed_model → finish_model(usage=None)(7915-7916) → model.failed(projector:502-538)
出口
  C/events.py:148-207 EventEnvelope（durable，敏感键名断言）→ events/projector._envelope:877-908
  B/agent_http_api.py:408-477 _event_stream → C/events.py:292-314 public_event → SSE `event: run.event`
外围
  摘要调用 R/engine.py:5210-5420；审批复核 R/engine.py:8760-8905 + A/approval_reviewer.py:37-129
  Assist AP/assist.py:541-739；CLI H/cli.py:170-173
```

## 5. Provider / 协议 / profile 与 usage 现状

### 5.1 已装配 provider / profile

- 唯一协议 Chat Completions；无原生 SDK / 其他协议 adapter。
- 产品 profile 构造（`harness_host/model_injection.py:266-318`）：DeepSeek 端点（`_is_deepseek_endpoint:316-318`，`api.deepseek.com` 或 `*.deepseek.com`）→ `structured_output_mode="json_object"`(279-281)、`supports_parallel_tool_calls=True`(285)、`max_output_tokens_parameter="max_tokens"`、reasoning protocol=`deepseek.chat_completions.thinking.v1`(306-313)；非 DeepSeek 端点用 `json_schema` + `max_completion_tokens`。
- `UsageAvailability` 契约枚举 `contracts/models.py:95`（available/unavailable/unknown）；`harness_adapters/model/features.py:39` 默认 UNKNOWN；**产品唯一构造硬编码 UNKNOWN**（`model_injection.py:286`）；只有 test fake/fixture 为 AVAILABLE（`harness_adapters/fakes/models.py:235,248`、`tests/harness/contracts/test_batch09_model_adapter.py:107`）。
- `include_usage` 仅 profile AVAILABLE 时加入（`chat_completions.py:732-735`）；`test_batch09_model_adapter.py:408-433` 明确断言默认 profile 下不发送 `stream_options`。
- 流式/非流式由 Runtime 依 `capabilities.supports_stream` 选择（`engine.py:6118`）；env 配置默认 `supports_stream=False`，BYOK 占位默认 True。
- 活跃链路：浏览器 Agent Run（BYOK/env）、Assist API、CLI、审批复核。仅测试：FeatureProfile 能力矩阵、AVAILABLE fixture、reasoning/structured-output 变体、Scripted Fake。

### 5.2 Usage 解码（`chat_completions.py:1204-1231`）

读取全部原始字段：`prompt_tokens`、`completion_tokens`、`prompt_tokens_details.cached_tokens`、`prompt_tokens_details.cache_write_tokens`、`prompt_tokens_details.cache_miss_tokens`、`completion_tokens_details.reasoning_tokens`、顶层 `cost_usd_micros`。

- `total_tokens`：不读取（契约 `ModelUsage` 也无该字段，`contracts/models.py:249-314`）；fixture 中的 total 被忽略。
- DeepSeek 顶层 `prompt_cache_hit_tokens`/`prompt_cache_miss_tokens`：完全忽略 → DeepSeek 明确报告的缓存命中/未命中在契约中为 null（违反 `CONTRACTS.md:108`"provider 明确报告的拆分，不得从总输入推算"的反向缺失）。
- 嵌套 `cached_tokens` → `cache_read_tokens`；`cache_write_tokens`/`cache_miss_tokens` 同名 1:1 映射；`ModelUsage.__post_init__` 仅校验 read+write+miss ≤ input（`models.py:268-279`），无 vendor 归一化/去重/推导。
- 重复表示：多帧 usage 后到者覆盖先到者（488-490），无冲突检测；一次 body 同时给 `cached_tokens` 与 `cache_miss_tokens` 且和 > input → `ContractValidationError` → `ProviderProtocolError`，整次调用失败。
- 无 usage：键缺失 → `usage=None`；`usage={}` → `ModelUsage()` 全 null（非 None）；`cached_tokens=0` → `cache_read_tokens=0`（保留明确零值）。
- 流式最终 usage 帧（空 choices）可被解码（488-495）；但失败路径丢失（见 §6）。

### 5.3 请求字节与请求证据

- 唯一字节构造点 `_encoded`（`chat_completions.py:262-271`）：`json.dumps(...,ensure_ascii=False,separators=(",",":"),allow_nan=False,sort_keys=False)` + sha256；调用点 `infer:306`、`stream_control:399`，所得字节直接作为 HTTP body（`infer:320`、`stream:416`），digest 作 `request_digest` 上报 → **"实际交给传输层的字节"与哈希是同一份**，可直接作为 P1.1 的 `request_hash`。
- 子哈希需在 Adapter 内基于 `_payload`（703-736）渲染结果计算：messages 逐条 `_render_message`、system 为 `messages[0]`、tools 由 `_tools`（944-959）按 index 重命名 `tool_N`、Part 顺序在 `_render_user_content` 保留。`ModelRequest` 契约层无 profile/渲染结果，**不能**在契约层复现实际字节哈希。
- 传输边界观测（在途未提交 RI8 特性，`chat_completions.py:177-202`）：`TransportBoundaryObservation` 已含 phase/model_call_id/run_id/endpoint_host/model/provider_id/streaming/request_bytes/request_digest/response_bytes/response_digest/http_status/stream_frames/error_category，observer 异常不影响调用；已有 4 用例测试 `tests/harness/integration/test_ri8_transport_boundary.py` 全过。**可作为 P1.1 请求证据的现成基础**，但它是 ephemeral 观测，未进入 Journal/公开事件；缺实际 payload/缓存参数/输出限制/策略参数，`provider_id` 语义不一致（配置名 vs target 摘要）。
- `prompt_cache_key` 为 run 作用域 `sha256("harness-cache-key-v1:"+run_id)`（712-714），产品默认不发送（`features.py:38` 默认 False，`model_injection` 未开启）。**Cache Key 只应公开作用域与摘要，不公开键本身。**

### 5.4 流式语义、失败、TTFT、延迟

- 结束条件必须收到 `[DONE]` 且 `finish_reason` 非空（563-564）；`aborted`/`insufficient_system_resource` → `ProviderResponseIncompleteError`（565-566）；`length`/`content_filter` 正常映射（1243-1254）。
- HTTP 错误在消费 SSE 前检查（421、1274-1288）；错误体最多读 8KiB 仅用于分类（1290-1310），异常只带 `safe_code`/status（`errors.py`），不入事件、不落库。
- 取消/截断：统一 `except Exception`（634-665）→ yield `ModelStreamFailed` 后不再 raise；**局部 usage 被丢弃**。
- 失败时部分 usage 当前不可能拿到；`model.failed` 无 snapshot/attempt/usage。
- TTFT：首个文本/拒绝/工具增量（517-522、613-614），reasoning 增量不计；非流式 null（377-386）；起点在序列化之后、HTTP 打开之前，含建连/TTFB 与流式头等待，不含序列化时间。传播到 `model.completed`（`projector.py:453-500`），但流式进度事件不含 TTFT。
- 重试：传输层无重试；Runtime 非流失败分类后终止（6236-6317），流失败 `_fail_streamed_model`；恢复时未知在途模型 Step 要求 durable `model.started`（3383-3429），`settle_unknown_model_call` 后 `model.failed(model_outcome_unknown)`；仅 `retry_unknown_model_call`（`recovery.py:32`，默认 False）允许继续 RECOVERING，产生**新的 model_call_id**。**无 attempt 字段，无法证明第几次尝试。**

## 6. Runtime / Journal / SSE / 指标现状

### 6.1 调用点登记

- 主对话（非流式）：`engine.py:5815 _call_model`，started 6202，completed 6379，failed 6269-6313；`budget.finish_model(response.usage)` 6315；started 记 snapshot_id/hash/context_budget/source_versions；恢复 `_recover_session` 3400-3443 对未结算 started 补 failed。
- 主对话（流式）：`engine.py:6656 _coordinate_streaming_model_call`，完成 7798，失败 7901；事件 id 固定 `{model_call_id}:started|completed|failed` 保证幂等（6711-6727、7830、7930）；失败 `budget.finish_model(None)`（7915-7916）。
- 上下文摘要/压缩：`engine.py:5157`（AutoCompact 主动摘要 4987），started 5290，infer 5317，completed 5403，failed 5348/5372；失败同时 `context.compaction.failed`；中断补 failed（4915、9561-9579）。
- 自动审批 reviewer：`engine.py:8693 _review_prepared_tool`，reviewer 调用 `approval_reviewer.py:60-129`，`model_call_id` 由 `_ids("review-model-call")` 生成（8760），事件 `approval.review.started/resolved/applied`（8833/8917/8933），usage 只 `budget.finish_model`（8854），**无 model.\* 事件**，`ApprovalReviewEvidence`（8886）不含 usage/latency。
- 子 Run：普通 Runtime Run，使用子 Run 的 `_ids("model")`；父侧 `child.run.requested/completed`，子 usage 经 `child_budget` 结算父预算（4652-4656）；per-call 细节在子 Run。
- Personal Analysis：经 TaskQuery 提交普通 Run，同主对话。
- 独立 Assist：`harness_application/assist.py:600-719`，无 Run（invocation scope），`model_call_id=f"assist-call:{invocation_id}"`（625），`AssistInvocationRecord`（383-399）含 request_digest/status/usage/latency，但**不记录 model_call_id/snapshot_ref**，也无 Session/Agent/Run 边界。
- Host 探活（`harness_host/model_probe.py:86-157`）直接 httpx，不写 Journal，无模型事件。

### 6.2 事件与公开投影

- `EventEnvelope`（`contracts/events.py:147-207`）13 字段；durable 必须 `sequence>=1`，ephemeral 不得带 sequence；构造时 `assert_safe_public_payload` 按 `SENSITIVE_PAYLOAD_KEYS`（42-65）拒绝敏感键名。`to_dict/from_dict` envelope 层严格白名单；**payload 是自由 Mapping，新增可选键对旧解码器无影响**；新增 envelope 顶层键会破坏旧解码器。
- Journal：SQLite `runtime_events(run_id, sequence, event_id UNIQUE, event_json)`；读路径 `list_events`（`adapters/state/sqlite.py:1095-1123`）逐行 `EventEnvelope.from_dict`；旧库迁移测试存在（`tests/harness/integration/test_journal_migrations.py:13-29`）。
- projector 字段：`model_started`（407-451）固定 `{model_call_id, context_snapshot_ref, context_snapshot_hash, compaction_count}` + 可选 `context_source_versions/context_budget/provider_id/model_id`；`model_completed`（453-500）固定 `{model_call_id, decision, finish_reason, usage, latency_ms, first_token_latency_ms}` + 可选 `provider_id/model_id/usage_source/usage_complete`；`model_failed`（502-538）固定 `{model_call_id, error_code}` + 可选 `limit/frames/content_bytes`。三者均无 attempt/session/run_kind/parent/失败 snapshot/失败 usage/请求证据。
- 公开 SSE：`agent_http_api.py:408-477` 逐事件 `public_event`（`contracts/events.py:292-315`）；**仅 approval.\* 白名单，model.\* 原样输出**（usage 7 键含 cost/reasoning、snapshot_id/hash、context_budget、source_versions、limit/frames/content_bytes）。`frontend_protocol_v1` fixture 钉住帧结构（`tests/harness/contracts/test_frontend_protocol_v1_fixtures.py:74-98`、`fixtures/frontend_protocol_v1/events.sse`）。
- 全局 application SSE（`agent_http_api.py:496-569`）只出 `run.state`/`run.result_readable` 类事件，payload 已白名单（`contracts/application_events.py:72-120`），不含模型 usage。
- Inspector：`harness_host/run_inspector.py:1001-1076` 按 `model_call_id` 聚合 model 操作（started→begin+snapshot 关系；completed→latency/decision/finish_reason/usage 7 键；failed→state+error_code）；wire 白名单 `harness_host/run_inspector_contract.py:114-278`（failed 仅 model_call_id+error_code），读取经授权（`service.py:1824-1834`）。

### 6.3 指标与预算

- `observability/metrics.py`：`ModelCallMetrics`（60-87）无 total_tokens/失败计数/per-call 明细/TTFT 分位；聚合 `model_calls=len(model.started)`、完整性 `len(model.completed)==len(model.started)`（93）**忽略 model.failed**；不完整时全部 token/latency/cost 置 None（严格未知，不写 0）。
- `engine._usage_summary`（9409-9488）：`model_calls=budget.used_model_calls`（含 reviewer），input/output 用 budget 权威值（含估算/未知），cache/reasoning 按 completed usage 聚合，并提供 `usage_reported_model_calls/usage_unknown_model_calls/token_usage_complete`。与 metrics 口径分叉。
- Budget：`session.budget.finish_model(usage)` 已存在；`RunResult.usage_summary` 表达未知。
- 兼容策略：新增诊断信息只加 **payload 可选键**；`ModelUsage`/`ModelResponse`/`model_response` LoopFact evidence（`engine.py:7888` 严格 `ModelResponse.from_dict`）**不得在不兼容的前提下加字段**；如需新增契约字段按 CONTRACTS §6 流程（先 fixture+旧解码回归）。

## 7. 前端现状与 P1.3 落点

- 无独立 Composer 组件：输入区为 `ChatInput.tsx` + `Composer.module.css`；聊天页 `chat/index.tsx:2952-3006` 调用，未传 usage；`UsageIndicator` 见 `ChatInput.tsx:546`（仅非 agent 模式），Agent 聊天页当前无任何用量展示。
- 事件只经 SSE：HTTP 只取 transcript/Run 状态；刷新/历史 Run 的时间线由 `replayRunActivities(afterSequence:0)` 重建（`chat/index.tsx:1167-1251`）；会话切换 `restoreSession`（1253-1419）含终态 replay。**用量若不接入 replay 分支，刷新即丢失。**
- `model.completed` 已被前端收到但 usage 被 `activityTimeline.ts:247-260` 丢弃；信封 payload 为 `Record<string, unknown>`。
- 摘要插入点：`ChatInput.tsx:421` composer-card 之后新增可选 `usageSummary?: ReactNode`（继承 `.composer` 宽度/容器查询），聊天页传入；不建议在 `.composer` 外做兄弟节点。
- 可复用：`UsageIndicator.module.css` 的 `.panel/.metricRow/.trigger/.note`、`activityTimeline.ts` 的 `formatTokenCount/formatDuration`、`useRunExecutionStore` 的去重与终态短路模式、`runActivitiesRef` 页面局部聚合模式。
- 门禁：`pnpm --dir frontend test src/lib/activityTimeline.test.ts` 18/18 PASS、`pnpm --dir frontend typecheck` PASS（见 §2 环境注意）。
- Playwright：`frontend/playwright.config.ts:77-80` fake 项目（`*.fake.spec.ts`、1440x900、自动拉起 fake 后端 8100 + dev 3100），`frontend/e2e/support/agent_fake_server.py` 的 `PlaywrightFakeModel` 已有"工具前无 usage、工具后 usage 96/12"素材；P2.3 需扩展受控释放点、usage prompt 分支与窄屏断言。

## 8. Benchmark 基建现状

- CLI：`scripts/evaluate.py`（633 行）扁平 argparse、`_new_mode_flags:384-411` 分流 legacy/benchmark/exit 码 0/1/2；**最小侵入接入 `context` 的方式是在 `main:624` 前按 `sys.argv[1]=="context"` 分流到新 `benchmark/context_cli.py`**，旧路径零改动。
- 数据集：Dataset V2/suite 1.0 严格白名单 + canonical JSON + SHA-256（`datasets.py:40-41,117-121,273-345`）；context-v1 必须**版本化增量扩展（建议 2.1）+ 同步改 loader**，不能仅追加字段；`canonical_digest` 可复用为 fixture/数据集 SHA-256。
- Runner：suite→adapter 分发、repeat、每 sample 隔离、run 级预算准入、报告组装可复用；缺 warmup、请求间隔、seed 注入、case 过滤、逐调用 JSONL、case 级超时。
- Replay：正确落点是 **ModelGateway 装饰器**（实现 5 成员，随 `ScenarioAgentAdapter(model_override=...)` 注入 `build_host`），Runtime/ContextBuilder/Journal 全走生产装配；不改 Runner/Adapter。
- 预算：`_RecordingBudgetGateway`（`runner.py:295-322`）只包 `infer`；`SuiteBudgetController` 已有 `max_output_tokens_per_call` 但 runner 未传（输出预留=0）；缺 max_model_calls/付费授权/版本化价格/purpose 分账。
- 报告：`CaseMetrics` 无 cache_miss/total/TTFT；`AggregateMetrics` 无加权命中率/覆盖率/分位；`compare.py` 无可比性校验；provenance 无 fixture/结果摘要/内容寻址基线；CI 已有 deterministic job，可直接加 context-offline 步骤，禁止自动刷新基线。
- 门禁：`check.py` 的 ruff/mypy 不覆盖 `backend/benchmark`（`check.py:39-44` HARNESS_PACKAGES 不含），pytest 覆盖 `tests/harness`；P2/P3 应把 benchmark 纳入 lint/type 或显式记录例外。
- `version.py`（1.0.0）与 `provenance.BENCHMARK_VERSION`（2.0.0）冲突，需在 P2 收敛。

## 9. P0 缺口总表（P1/P2 输入）

| # | 缺口 | 证据 | 影响 | 落点 |
| --- | --- | --- | --- | --- |
| G1 | 契约无 `total_tokens`、无原始 provider usage、无实报/推导/缺失区分 | `contracts/models.py:249-314`；`chat_completions.py:1204-1231` | P1.1 合成断言（total=120 等）无法满足；DeepSeek 缓存读数丢失 | P1.1 `ModelUsage` 加可选字段与 to/from_dict 白名单；原始字段入内部 `provider_usage`（Journal 可见、SSE 剥离） |
| G2 | `_decode_usage` 不识别 DeepSeek 顶层缓存字段、无重复/冲突策略 | 同上 | 命中/未命中为 null；hit+miss 同时出现可能误判；多帧静默覆盖 | P1.1 重写 decoder：嵌套/顶层等义映射+重复只计一次+冲突归一，失败映射为既有 `ProviderProtocolError` |
| G3 | 产品 profile 恒 UNKNOWN → include_usage 永不发送 | `model_injection.py:286`；`chat_completions.py:732-735`；`test_batch09_model_adapter.py:408-433` | 生产流式无最终 usage 帧，完整度长期 unknown | P1.1 对**已验证** DeepSeek 置 AVAILABLE（或 env 可配），补产品 profile 测试断言 `include_usage=True`，保留"未知 profile 绝不发"的 fail-closed |
| G4 | 流式失败丢失已解码 usage | `chat_completions.py:658-665`；`model_calls.py:23-36`；`engine.py:7915-7916`；`projector.py:502-538` | 失败调用记 null，无法显示已知用量/完整度 | P1.1 `ModelStreamFailed` 携带累计 usage；P1.2 `model.failed` 加安全 usage 摘要 |
| G5 | 请求证据无 system/tools/messages 哈希与声明/实际发送参数、cache key 作用域 | `chat_completions.py:177-202,262-271,703-736` | 基准无法审计请求内容/缓存依据；无法证明同一请求 | P1.1 在 Adapter 内复用 `_encoded` 产子哈希；证据经成功响应/失败载体回传；Journal 内部记录，SSE 不公开 |
| G6 | 无 attempt/重试引用 | `engine.py:3422-3443`；`recovery.py:29-32` | 无法表达"可证明的重试" | P1.2 model.\* 加可选 `attempt`/`retried_from_model_call_id`；仅恢复重试路径填写，其余未知 |
| G7 | 无用途/调用类别 | `projector.py:407-451` | 主/摘要/复核/assist/子 Run 不可区分 | P1.2 `call_kind`（conversation/summarization/approval_review/subagent/background）；reviewer 与 assist 至少记录关联 |
| G8 | `model.failed` 无 snapshot/usage/source | `projector.py:502-538` | 失败不可归因请求 | P1.2 可选 snapshot/usage/usage_source/usage_complete |
| G9 | 公开面超出 P1.3 白名单 | `events.py:292-315`；`projector.py:407-500` | 浏览器可见 cost/reasoning/snapshot hash/source_versions/limit/frames | P1.3 `public_event` 对 model.\* 白名单投影（token 数值/TTFT/latency/完整度/决策与 finish_reason），内部证据保留在 Journal/Inspector |
| G10 | metrics 忽略 failed、无 per-call/失败计数、与 usage_summary 分叉 | `metrics.py:90-122`；`engine.py:9409-9488` | 基准无法看失败率/TTFT 分布，两处口径矛盾 | P1.2 扩展失败计数/未知原因；P2 逐调用 JSONL 作为基准权威；报告声明口径 |
| G11 | 取消不结算（非流式取消无 failed） | `engine.py:6240-6268,7915-7916` | 取消后可见 started 无结算 | P1.2 统一补 `model.failed(error_code∈{cancelled,interrupted})`（带已获 usage） |
| G12 | reviewer/assist 缺统一账本关联 | `engine.py:8760-8905`；`assist.py:383-399,625-733` | 复核/辅助用量不可追溯 | P1.2 approval.review 事件+AssistInvocationRecord 增 model_call_id/usage/latency/snapshot_ref（不强制新增 model.\*） |
| G13 | 前端无 usage 展示且刷新会丢 | `activityTimeline.ts:247-260`；`chat/index.tsx:1084-1251`；`ChatInput.tsx:546` | P1.3 验收不可达 | P1.3 新 `agentRunUsage.ts` + 摘要组件 + 实时/重放双接入 |
| G14 | Benchmark CLI 无 context 子命令 | `evaluate.py:624-629` | 计划 P2.2 不可达 | 新 `benchmark/context_cli.py`，`main` 前置分流 |
| G15 | 数据集 schema 无 context 字段 | `datasets.py:226-345` | C01-C07 无法表达 | 新 schema 2.1 + loader 白名单扩展（turn_id/tool_calls/context_sources/fixtures/trusted_identity/time_policy/state_changes/request_options） |
| G16 | 无 OFFLINE/REPLAY 执行模式 | `contracts.py:30-34` | 三模式不可达 | `ExecutionMode` 增 OFFLINE/REPLAY（版本化，旧 fake/live 语义不变） |
| G17 | Replay 无 gateway 实现 | `runner.py:295-332`；`scenario_agent.py:408-412` | Replay 模式不可达 | 新 `benchmark/adapters/replay.py`（ModelGateway 装饰器 + fixture 匹配 + 证据 JSONL） |
| G18 | 预算只包 infer、无 max_model_calls/付费授权/价格 | `runner.py:295-322,340`；`budget.py:63-284` | 付费保护与调用上限缺失 | P2.2 升级预算 wrapper（infer+stream_control）、版本化价格表、`--allow-paid` 双确认 |
| G19 | 无逐调用 JSONL/请求指纹/Context Diff | 报告缺口 | P2/P3 证据不可审计 | 新 `benchmark/{fingerprint,context_diff}.py`、`reporting/call_records.py` |
| G20 | `CaseMetrics/AggregateMetrics` 缺 cache_miss/total/TTFT/加权命中率/覆盖率 | `contracts.py:231-258,310-335` | 计划 §6.2 指标不可产出 | P3 扩展（null 语义），旧报告可读回归 |
| G21 | compare 无可比性校验 | `compare.py:244` | 不同供应商/模型/模式混比产生假结论 | P3 新 `reporting/compat.py` + `--vary` 白名单 |
| G22 | 无内容寻址基线/原子发布/碰撞策略 | `provenance.py:27-235` | 基线不可重放、可被覆盖 | P3 新 `benchmark/baselines.py`（staging+原子发布+幂等/碰撞失败） |
| G23 | CI 无 context-offline；付费 job 缺失 | `.github/workflows/harness-offline.yml:90-130` | 计划 §7 验收不可达 | P3 加 job/步骤、workflow_dispatch 付费闸门、禁止自动刷新基线 |
| G24 | `check.py` 不 lint `backend/benchmark`；版本冲突 | `check.py:39-44`；`version.py:5-12` vs `provenance.py:27` | 新代码不在门禁内；基线版本不可信 | P3 纳入或记录例外；收敛版本号 |
| G25 | 既有 8 个 pre-existing 测试失败 + transport JSON 归一化缺陷 | §2 | 全量门禁 FAIL，无法作为最终 PASS 证据 | P1.1 修复 transport 缺陷；其余归因在途改动，最终报告如实记录并区分 |

## 10. P1 实施面与兼容策略（由 P0 结论确定）

### P1.1 统一调用测量契约（唯一改动面）

- `harness_core/contracts/models.py`：`ModelUsage` 新增可空 `total_tokens`、内部 `provider_usage`（白名单键值、长度受限）、实报/推导标记；新增请求证据契约（request_hash + system/tools/messages hash + provider/model/stream/输出限制/缓存参数/缓存键作用域与摘要）；`ModelStreamFailed` 携带累计 usage。**所有新字段可选，旧 Journal 事件保持可解码；不改变 cache 拆分语义（read/write/miss 是 input 子集，未知保持 null）。**
- `harness_adapters/model/chat_completions.py`：单一路由复用 `_encoded` 计算四类摘要；统一 usage decoder（stream/non-stream 共用）识别 OpenAI 嵌套与 DeepSeek 顶层字段、等义只计一次、冲突归一；失败异常附着安全请求证据；`response.json()` 解析失败归一为 `ProviderProtocolError`。
- `harness_adapters/model/errors.py`：失败载体增加安全请求元数据（不含 header/密钥/原始 body）。
- `harness_host/model_injection.py`：对已验证 DeepSeek profile 置 `usage_availability=AVAILABLE`（或 env 显式配置），使流式请求 `include_usage`，未知 profile 维持 fail-closed。
- 合成断言（计划 L57-60）必须成立：`prompt=100, completion=20, total=120, cache_hit=64, cache_miss=36, reasoning=5 => input=100, output=20, total=120, read=64, miss=36, write=null, reasoning=5`；`missing usage => usage=null`；`reported cached_tokens=0 => read=0`。

### P1.2 调用事实链与 Journal 关联

- 只加 **payload 可选键**（`call_kind`、`attempt`、`retried_from_model_call_id`、失败 snapshot/usage/usage_source/usage_complete），不动 EventEnvelope 顶层、不动 `model_response` LoopFact evidence 的严格契约。
- 恢复重试（`retry_unknown_model_call=True`）填 attempt=2 + 原调用引用；其余 attempt 保持 1/未知。
- reviewer/assist 以最小关联补账（approval.review 事件带 model_call_id/usage/latency；AssistInvocationRecord 带 model_call_id/snapshot_ref），不强行改变其生命周期。
- 取消统一补 `model.failed`（cancelled/interrupted，带已获 usage）。

### P1.3 公开投影与前端

- `public_event` 对 `model.started/completed/failed` 白名单：`model_call_id、call_kind、attempt、decision、finish_reason、usage{input,output,total,cache_read,cache_write,cache_miss}、latency_ms、first_token_latency_ms、usage_source、usage_complete、error_code`；**剥离** cost/reasoning/snapshot_id/hash/source_versions/context_budget/limit/frames/provider 原始 usage/请求与消息哈希/cache key/错误体。
- 前端按前端审计落点实现：`agentRunUsage.ts` 纯函数（null≠0、按 model_call_id 幂等、乱序按 sequence、部分/完整度）、`RunUsageSummary`、`ChatInput` 插槽、`chat/index.tsx` 实时 durable 分支与 replay 分支双接入、Session 作用域隔离。
- 前端不得自行计算费用，不渲染未知 payload 键。

## 11. 风险与限制（P1 前必须知晓）

1. **工作区极脏**：238 项未提交改动来自其他在途任务；与本次直接相关的在途特性（RI8 transport observation、engine 审批重投递修复）可能继续变化。P1 改动须最小化，行号可能漂移，最终 Review 以 diff 为准；不得 reset/clean/回滚他人改动。
2. **生产流式用量依赖 profile 修正**：若上游 endpoint 并非 DeepSeek 或未验证 usage 支持，不得乐观置 AVAILABLE；未知 profile 维持 UNKNOWN（宁缺勿假）。
3. **`ModelUsage` 是严格契约**：新增字段必须给默认值并保留旧事件解码回归（`test_journal_migrations.py` 模式）；`model_response` LoopFact evidence 不可扩展。
4. **公开投影收窄是行为变更**：现有 SSE 响应/前端 fixture/Inspector 测试可能钉住旧字段；需同步更新白名单与测试，并保持"新增可选字段可回放"的兼容策略。
5. **Snapshot 本体不落 Journal**：C01/C07 的逐调用证据只能来自 ModelGateway 侧（P2 JSONL），报告须声明证据来源；不能声称 Journal 可直接重建 Snapshot。
6. **Live/付费**：本环境未获授权 → Live 与付费档位一律 NOT RUN；Offline 结论不得外推为 Live 结论。
7. **既有 8 个失败 + format/lint 失败**：属在途改动，最终报告需区分"本计划引入/修复"与"pre-existing"；P1 退出前至少保证计划 P0/P1 定向套件全绿。
8. **check.py 不含 benchmark 包**：P2 新增的 `backend/benchmark/*` 不会被统一门禁 lint；需在 P2/P3 显式纳入或记录例外，避免未检查代码进基线。

## 12. P0 退出结论

- 已实际阅读四份基线（`ARCHITECTURE.md`、`CONTRACTS.md`、`docs/adr/ADR-0001.md`、`docs/migration/MIGRATION.md`）与本计划，并按计划 §3 完成线路/usage/请求证据/Journal/SSE/指标/前端/Benchmark 基建的审计。
- 计划问题已有 file:line 级答案；P1 的唯一改动面、契约修订点与兼容策略已确定（§10）；P2/P3 前置改动清单已列为 G14-G24。
- 未解决/不可在本环境验证：Live 与付费档位（NOT RUN）、真实 provider 的 usage 字段实际形态（以协议文档与本仓 fixture 为准）、既有 8 个 pre-existing 失败（归因他人在途改动）。
- **判定：P0 完成，允许进入 P1。**
