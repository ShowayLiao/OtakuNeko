# Cache Benchmark — Live 执行、录制与真实 Usage 回填

> 日期：2026-12-05 ｜ 范围：`backend/benchmark` context runner 的 live 路径 + `benchmarks/` 一键运行
> 结论：live 执行、录制（`replay.jsonl`）与真实 usage/cache 回填已接通并通过离线测试；
> 真实供应商调用 **NOT RUN**（本机未配置 key，未发起任何付费请求）。

## 1. 目标

把 context benchmark 的 live 路径从占位（`_blocked_live_suite`）改为真实执行：

1. 通过 `HARNESS_MODEL_*`（或 `benchmarks/store/local/providers.json`）加载供应商；
2. 每次真实调用经过 suite 预算门禁（`SuiteBudgetController`）后才发出；
3. 录制真实请求/响应到每 case 的 `replay.jsonl`，供离线确定性回放；
4. 把真实 `usage`（含 `cache_read`/`cache_miss`）、`provider_usage` 原始计数、
   `request_evidence` 回填进 `calls.jsonl` 与 `context-report.json`；
5. 保持 offline/replay 原有行为与基线 digest 不变。

## 2. 改动

| 文件 | 职责 |
| --- | --- |
| `backend/benchmark/context_runner.py` | live 真执行分支；`_LiveBudgetGateway`（调用前按估算 prompt 预留预算、调用后按真实 usage 记账）；`_live_model_factory`（`load_live_model` → 预算网关 → `RecordingModelGateway`）；`_resolve_replay_source_dir` + `_missing_capture_case`（回放缺失 case 标记 `NOT_RUN/skipped`）；live 时写 `replay.jsonl`、不跑 repeat 确定性断言并追加说明；`_call_payload` 增加 `cache_miss_tokens`/`provider_usage`；`_public_usage` 优先 provider 实报 miss |
| `backend/benchmark/runner.py` | `RunOptions.replay_source`（仅 replay 使用） |
| `backend/benchmark/context_cli.py` | `--replay-source`（要求 `--mode replay`，相对/绝对路径均可） |
| `backend/benchmark/reporting/call_records.py` | `CallRecord` 可选 `cache_miss_tokens`/`provider_usage`（条件序列化，离线记录形状/基线不变）；`request_evidence` 用 `to_jsonable` 序列化（修复嵌套冻结 mapping 无法 JSON 化） |
| `backend/tests/harness/benchmark/test_context_live.py` | 9 个 live 测试 |
| `benchmarks/run-context.ps1` / `.cmd` | `-ReplaySource`；live 结束后打印录制位置与回放命令；无 key 时提前报错不联网 |
| `benchmarks/README.md`、`benchmarks/cache-v1/README.md`、`benchmarks/cache-v1/gate.json` | 三模式说明、回放用法、live 预算上限（`max_cases 4` / `max_total_tokens 40000`） |
| `backend/benchmark/datasets.py` | （前置）根目录 suite 的相对 dataset 解析回退；`TokenUsageSpec.cache_miss_tokens` |

## 3. 行为

- **live**：gates 全过（`--allow-live --allow-paid` + 预算 + warmup/间隔）且
  `validate_live_mode` 成功才执行；每次调用 `infer` 前预算准入，拒绝即
  `BUDGET_EXHAUSTED` 并停止后续 case；成功后录制 `replay.jsonl`，写入真实
  usage/`provider_usage`/`request_evidence`，`journal_usage_simulated=False`。
- **replay**：`-Mode replay -ReplaySource <run_dir|case_dir>` 从录制回放，不再联网；
  回放记录按 request digest 匹配并重绑当前 `model_call_id`；缺失录制的 case 标
  `NOT_RUN/skipped`，不硬失败；捕获完整时同一 request 的指纹与记录一致。
- **offline**：不变（脚本化 usage，仅验证管线）。

## 4. 验证（实际命令与结果）

| 命令 | 结果 |
| --- | --- |
| `uv run --locked python -m pytest tests/harness/benchmark/test_context_live.py -q` | **9 passed** |
| `uv run --locked python -m pytest tests/harness/benchmark -q` | **158 passed in 39.08s** |
| `ruff check`（context_runner/context_cli/runner/call_records/replay/test） | All checks passed |
| `powershell -File benchmarks/run-context.ps1 -Suite cache-v1 -NoOpen` | 3/3 PASS，input 1800，cache_read 1024，cache_hit 56.9%，GATE PASS |
| `powershell -File benchmarks/run-context.ps1 -Suite cache-v1 -Mode live -AllowPaid -NoOpen`（无 key） | 启动前报错退出 1：`no API key for profile 'deepseek'`，**未发起任何网络调用** |
| `evaluate.py context run --mode live ...`（无 provider 配置） | `NOT_RUN`，2 case `live_opt_in_required`，exit 0，报告记录阻塞原因 |
| `-Mode replay -ReplaySource <不完整 live 录制>` | 1 PASS + 2 `NOT_RUN/skipped`，门禁如实 FAIL（partial capture） |

## 5. 首次真实 live 运行暴露并修复的问题（2026-12-05）

用户在自己的终端配置 `DEEPSEEK_API_KEY` 后实跑：

```powershell
.\benchmarks\run-context.cmd -Suite cache-v1 -Mode live -Provider deepseek -AllowPaid
```

现象：run `20261205T135405Z-9eb8285f`，3 个 case 全部 `FAIL`（`assertion_failure`），exit 1；
但 run 级 aggregate 已捕获真实用量（input 1844 / output 328 / cached 640，latency ~2.1s），
说明真实调用已经发生。两个根因：

1. **`calls.jsonl`/语法记录为空（代码缺陷）**：`_LiveBudgetGateway` 只做预算准入/记账，没有
   像脚本模型那样暴露 `.requests`；真实 `ChatCompletionsModelGateway` 也没有该属性。
   `ScenarioAgentAdapter` 从模型对象读取 `requests` 生成 `ScenarioObservation.model_requests`，
   于是 live 观测到的请求列表为空 → `build_call_records` 返回空 → 报告 `calls=[]`、
   `aggregates.attempts=0`、`context.turn_ids` 断言失败。此前的 fake live 测试没暴露，
   因为 fake gateway 自带 `.requests`，经 `__getattr__` 透传成功。
2. **脚本化文案断言对真实模型不成立（口径错误）**：数据集里的
   `final_answer_contains` 写死了占位回答「星尘档案馆：缓存基准占位回答已生成。」，
   真实供应商回答不可能一致 → `final_answer_contains` 与派生 `task_success` 断言失败，
   进而整例 `FAIL`。

修复：

- `_LiveBudgetGateway` 记录通过预算准入的每个请求并暴露 `requests` 属性（与脚本模型同语义）。
- 新增 `_scoring_case_for_capture()`：对 live 执行与 live 录制回放（captured execution）
  不再强制脚本化回答文本断言（`final_answer_contains`/`user_visible_result_contains`），
  保留 `task_success`、`run_status`、`final_disposition`、`model_calls_max`、工具/契约断言；
  报告 `notes` 明确记录该口径（offline 修复后的 `score_scenario` 使用该替换后的 case）。
- `ruff format` 顺带格式化 `context_runner.py` 与 live 测试（含既有格式债）。

回归验证：

| 命令 | 结果 |
| --- | --- |
| `pytest tests/harness/benchmark/test_context_live.py -q` | **12 passed**（新增 3 个：真实 provider 无 `.requests` 的回归、非脚本回答 live PASS、放松断言 helper 单测） |
| `pytest tests/harness/benchmark -q` | **161 passed in 41.09s** |
| `ruff check` / `ruff format --check`（两个改动文件） | 0 / 0 |
| 同一命令重跑 live | 预期 PASS：`calls.jsonl` 含真实 `usage.raw.provider_usage`、`aggregates.attempts>0`、`cache_read_ratio` 可算；若仍 FAIL，应查真实 Run 状态/`final_disposition`，而不再是文案不匹配 |

上述修复后，真实 live 的 PASS 判据为「Run succeeded + disposition answered + 调用数/工具断言成立」，
脚本化占位文案只在 offline/replay（脚本应答）中校验。

### 5.1 修复后的端到端验证（本地 OpenAI 兼容端点，未付费）

为验证真实 Adapter 链路（而不是只跑 fake-gateway 单测），本机用
`backend/.artifacts/fake_openai_server.py` 起了一个 OpenAI Chat Completions 兼容端点
（`http://127.0.0.1:18099/v1/chat/completions`，非流式返回 `usage.prompt_cache_hit_tokens=512` /
`prompt_cache_miss_tokens=88`，回答文本故意与数据集占位文案不同），通过真实 CLI 走 live 路径：

| 步骤 | 命令/结果 |
| --- | --- |
| live 端到端 | `HARNESS_MODEL_ENDPOINT=http://127.0.0.1:18099/... HARNESS_MODEL_API_KEY=local-verify-key HARNESS_MODEL_NAME=fake-chat uv run --locked python scripts/evaluate.py context run --suite ../benchmarks/cache-v1/suite.json --profile standard --mode live --allow-live --allow-paid --warmup 1 --max-cases 4 --max-total-tokens 40000 --max-output-tokens 128` → **PASS 3/3**，`aggregates.attempts=3`、`total_input_tokens=1800`、`total_cached_input_tokens=1536`、`cache_read_ratio=0.8533` |
| 真实 usage/证据 | `calls.jsonl`：`usage.raw.input_tokens=600/... cache_read_tokens=512/cache_miss_tokens=88`；`usage.raw.provider_usage={"prompt_tokens":600,"completion_tokens":20,"total_tokens":620,"prompt_cache_hit_tokens":512,"prompt_cache_miss_tokens":88}`；`request_evidence` 含 `request_hash/messages_hash/tools_hash/system_prompt_hash/output_token_limit/...`；`replay.jsonl` 已录制（`provider_replay="recorded"`，`journal_usage_simulated=false`） |
| 回放 live 录制 | `--mode replay --replay-source .../<run_id>/cache-v1 --output-dir ../benchmarks/cache-v1/runs-local-verify-replay` → **PASS 3/3**，`provider_replay="replayed_from_capture"`，`input 1800 / cached 1536`，latency ~80ms |

该过程还暴露并修复了第三个问题：**回放 live 录制时请求指纹用了数据集 case 的 stub 身份**
（`provider_id: benchmark.scripted`/`scripted-v2`），而录制记录里是真实 provider 身份，
导致 `model_capability_unsupported`（实为 replay record digest not found）。
修复：`_execute_case` 的 replay-source 分支改用 `store.identity()`（录制身份）构造
`ReplayModelGateway`，找不到时才退回 case.model；`test_live_capture_replays_deterministically`
的 fake provider 响应也改为携带真实 provider 身份，作为回归覆盖。

测试更新后：`pytest tests/harness/benchmark/test_context_live.py -q` → **12 passed**；
`pytest tests/harness/benchmark -q` → **161 passed**。

### 5.2 用户 live 结果审计后补充的修复（2026-12-05）

用户实跑的 live run `20261205T150943Z-d95d6407` 与同源回放
`20261205T151951Z-0b918735` 审计发现两处数据质量问题：

1. **`calls.jsonl` 的 provider 身份仍是数据集 stub**：`build_call_records` 一直用
   `case.model`（`benchmark.scripted`/`scripted-v2`）打标，与真实调用不符。修复：
   `build_call_records(..., identity=...)` 新增可选身份参数，live 与 live 录制回放传入
   `store.identity()`（真实 `deepseek`/`deepseek-chat`）；离线路径形状不变。
2. **结果查看路径不直观**：新增 `benchmarks/show-usage.cmd`（包装 stdlib 脚本
   `benchmarks/show_usage.py`），无参数默认最新 run、可传 run id 前缀，打印逐 case
   状态/`calls`/`input`/`output`/`cache_read`/命中率、汇总 `weighted cache hit`、供应商
   `hit/miss` 原始计数与报告/`calls.jsonl` 绝对路径；FAIL case 额外打印
   `task_success`/`disposition`/`decision`/`finish`，便于区分「模型选了工具」与「运行错误」。

同时把数据集两个占位 turn 的末尾补上「请直接用一句简短的话作答，不要调用任何工具」，
降低真实模型选择工具（`decision=invoke`/`finish=tool_proposals`）导致 case 无最终回答的概率；
缓存用量即使 case FAIL 仍会记录，重跑即可。

验证：`test_context_live.py` 12 passed（新增 `calls[0].provider_id == "deepseek"` 断言）；
`pytest tests/harness/benchmark` 161 passed；ruff check 通过；离线一键脚本重跑
`20261205T153003Z-011cf0a4` → 3/3 PASS、56.9%、GATE PASS，`runs/index.md` 已刷新。

## 6. NOT RUN / 限制

- **真实供应商 live 调用**：修复后的同命令由用户本机重跑验证；仓库侧无 key，未再次发起付费调用
  （历史唯一一次为上述用户实跑，证据见其终端输出与 run 目录）。live 路径由 fake-gateway 测试覆盖
  （`test_context_live.py` monkeypatch `load_live_model`，走真实预算/录制/报告代码）。
- 首次 live 运行需要用户自行配置 key，并按 `benchmarks/README.md`「供应商密钥存储」步骤操作。
- 真实缓存命中率依赖供应商 TTL/前缀稳定性；数据集中 `repeat=2` 与 `warmup=1` 已覆盖观察条件，
  但真实数值需一次 live 运行后才能写入门禁/基线。
- `context-report.json` 的 `cases` 只归档实际执行的 case；预算跳过/回放缺失的 case 在
  `report.md` 与 `report.json` 的 aggregates（`not_run_cases`/`failure_types`）中体现（沿用
  P2 既有结构，本次未改该结构以免影响基线 digest）。
