# cache-v3 Live 基准失败修复记录（deepseek-flash）

- 日期：2026-12-14 ～ 2026-12-15
- 范围：`benchmarks/run-context.cmd -Suite cache-v3 -Profile full -Mode live -AllowPaid -Provider deepseek`
- 状态：两处确定的 harness/基准缺陷已修复并验证；配置断言通过数由 0/24 提升至 22/24～24/24。live 模式下真实模型行为仍有随机性，严格门禁并非每次退出 0（见 §4）。**2026-12-15 复核更正：**任务 PASS 是脚本断言口径，不等于 24 个子任务语义质量全部正确；也不代表输出截断已消失（见 §2.3）。
- 未提交 commit；未改动真实 provider 配置、密钥、`benchmarks/store/local/providers.json` 或其它并行工作树文件。

## 1. 修复前症状（run 20261214T161918Z-ab428770）

| 指标 | 值 |
| --- | --- |
| PASS / FAIL / BUDGET_EXHAUSTED | 0 / 23 / 1 |
| measurement attempts | 98（成功 85，`model_error` 13） |
| finish_reason=length | 49 个 final、若干 tool 轮次；reasoning_tokens 共 8,641 |
| probe 状态 | captured 65 / probe_failed 33；`trajectory.captured` FAIL |
| 费用/usage 汇聚 | total_input_tokens/total_cost_usd 均 N/A（部分失败调用无 usage） |
| LONG-02 | BUDGET_EXHAUSTED（未执行） |

## 2. 根因与修复

### 2.1 真实模型默认思考耗尽极小输出预算，且 wire probe 无法承载 reasoning continuation

- `deepseek-flash` 在 `api.deepseek.com` 默认启用 thinking；Adapter 对 DeepSeek 端点声明 `reasoning_default_mode=ENABLED`。思考 token 与正文共享输出预算，而 benchmark 为 4096 窗口只预留 256、为 1536 窗口只预留 64（`--max-output-tokens` 仅作门禁存在性检查，实际 `max_tokens` 来自 host 预留）。
- 结果：部分调用推理吃满预算，返回 `finish_reason=length` 且正文为空（`empty_final_answer`），或容忍的 tool call 截断被 Adapter 安全拒绝（`ProviderProtocolError` / `ProviderToolCallError`），Runtime 归一为 `model_error`；同时 reasoning 模式使用私有 continuation，离线 `WireProbeGateway` 只有无推理 feature profile，无法重放带 continuation_ref 的 assistant tool call，出现 33 次 `probe_failed`（`assistant_calls_without_continuation`）。
- 修复（仅 benchmark runner，`backend/benchmark/context_runner.py`）：新增 `_context_host_kwargs_factory` 与 `_live_benchmark_reasoning()`，在 live 模式构建生产 Host 时显式注入 `ReasoningConfig(mode=ReasoningMode.DISABLED)`；覆盖 warmup、measurement 以及从 live 捕获做 replay 的路径。纯 offline/replay 不变。这样请求不再发送 thinking，Adapter 不再生成 continuation，probe 与真实调用均为普通 legacy 观察投影；同时避免思考占用为内容/工具决定预留的极小输出额度。
- 说明：这不是关闭生产默认推理；只是 benchmark runner 针对 cache/context 测试的显式配置。原生 reasoning 续接本身仍由既有测试覆盖。
- 回归测试 `backend/tests/harness/benchmark/test_context_live.py::test_live_run_pins_reasoning_disabled_for_every_request`：fake provider 下断言每个捕获请求 `reasoning.mode == disabled` 且无 continuations。

### 2.2 live gate 的 max_cases 覆盖了 full profile 的必要预算，导致 LONG-02 永远不被执行

- `cache-v3` 的 `CACHE-IDENTICAL` 声明 `context.repeat=2`，full profile 有 23 个 case、24 次 admission；dataset/profile/suite 都预留 24。但 `benchmarks/cache-v3/gate.json` 的 `live.max_cases` 为 23，`run-context.ps1` 在 live 模式把该值作为 `--max-cases` 显式传给 CLI，覆盖 profile 预算。结果第 24 次 admission（LONG-02）触发 `SuiteBudgetController` 拒绝，记 BUDGET_EXHAUSTED。
- 修复：`gate.live.max_cases` 23 → 24；`max_total_tokens` 等其它门禁不变，不降低通过阈值。

### 2.3 2026-12-15 复核更正：修复不等于截断或质量已解决

- 关闭 benchmark live 推理只消除了“思考吃光极小输出预算 → 空回答/截断工具调用 → probe 无法重放 continuation”的集中故障。修复后 run4 仍有 **60/88 个 final 为 `finish_reason=length`**（LONG-01 30/30、LONG-02 有效23轮全部 length），只是回答/断言仍可被判 PASS；不能说截断消失、输出均完整或均短决策。
- run4 的 24/24 是配置断言全部通过，报告中的 `task_success=true` 不等于独立语义评估：REC-01 最终回答自述“检索结果还不足以给出可靠推荐”，仍被脚本判 PASS。`output=11,185` 含 length 截断输出，引用时必须与“任务语义正确性”区分。
- 修复后其他 full run 仍有 `model_error`、审批等待/容量失败（22/24、23/24）；run4 报告层 PASS 但 live_paid gate 因 usage coverage 119/120 FAIL。只能称 run4 断言 24/24，不能称 live 严格绿灯稳定。
- 回归测试 `backend/tests/harness/benchmark/test_cache_v3_dataset.py::test_live_gate_budget_covers_full_profile_admissions`：断言 live gate 的 max_cases/max_total_tokens 覆盖 full profile admissions。

## 3. 静态/离线验证

命令均在 `backend/` 使用 `backend/.venv/Scripts/python.exe`（uv 锁定环境对应解释器；未使用全局 Python 执行测试）：

| 命令 | 退出码 | 结果 |
| --- | --- | --- |
| `python -m pytest tests/harness/benchmark/test_cache_v3_dataset.py tests/harness/benchmark/test_context_live.py tests/harness/benchmark/test_cache_v3_trajectory.py tests/harness/benchmark/test_cache_v3_benchmark.py tests/harness/benchmark/test_context_cache_pipeline.py -q -p no:cacheprovider --basetemp .artifacts/pytest-live-fix-2` | 0 | 70 passed（含 2 个新增回归） |
| `python -m pytest tests/harness/benchmark -q -p no:cacheprovider --basetemp .artifacts/pytest-bench-all-2` | 0 | 233 passed（修改后的完整 benchmark 测试包） |
| `python -m ruff check benchmark/context_runner.py tests/harness/benchmark/test_context_live.py tests/harness/benchmark/test_cache_v3_dataset.py` | 0 | All checks passed |
| `python -m ruff format --check benchmark/context_runner.py tests/harness/benchmark/test_context_live.py tests/harness/benchmark/test_cache_v3_dataset.py` | 0 | 3 files already formatted |

修改文件：

- `backend/benchmark/context_runner.py`（新增 reasoning 注入 helper 与 live/replay 接入）
- `backend/tests/harness/benchmark/test_context_live.py`（新增 reasoning disabled 回归测试）
- `backend/tests/harness/benchmark/test_cache_v3_dataset.py`（新增 live gate 预算覆盖测试；该文件在当前工作树为未跟踪的既有新文件）
- `benchmarks/cache-v3/gate.json`（live.max_cases=24；该目录为未跟踪的既有基准资产）

## 4. 修复后的真实 Provider 运行

均执行用户的原始入口（仅显式从 User 级环境补 `DEEPSEEK_API_KEY` 到子进程；未写入文件）：`benchmarks/run-context.cmd -Suite cache-v3 -Profile full -Mode live -AllowPaid -Provider deepseek`。

| Run ID | PASS/24 | 整体 | 剩余失败/原因 |
| --- | --- | --- | --- |
| 20261214T164430Z-6fe74569 | 23 | FAIL(exit1) | 仅 REC-01 FAIL：模型多轮调用后选择 `synthetic.write`，进入 waiting_approval；suite 断言 `trajectory.captured` PASS（118 records captured，0 probe_failed） |
| 20261215T035140Z-99f8ab8a | 22 | FAIL(exit1) | REC-01、TOOL-01 FAIL：均为 `context_capacity_exceeded`，模型连续 5 轮/11～13 次工具调用，4096 窗口无法容纳持续堆积的必需最新 tool_result |
| 20261215T035854Z-43e5138f | **24** | FAIL(exit1，仅 gate) | 任务与 suite 断言全部 PASS；唯一失败 gate 检查 `coverage.usage=119/120=0.9917<1.0`：LONG-02 第 1 个 measurement 调用 transient `model_error`（无 usage），后续 23 轮 succeeded；无任何 probe_failed |
| 20261215T040548Z-25634bd8 | 23 | FAIL(exit1) | 仅 REC-01 FAIL：`context_capacity_exceeded`，模型 6 轮/13 次工具调用 |
| 20261215T041212Z-40e5cae9 | 23 | FAIL(exit1) | 仅 REC-01 FAIL：首轮并行提议 `library_query` + `synthetic.write(mode=read)`，进入 waiting_approval；trajectory/usage 覆盖均正常 |
| 20261214T165258Z-62ad9698（`-Case REC-01` 定向重跑） | 1/1 | **GATE PASS(exit0)** | REC-01 实际推进 6 个 model call 后正常 answered；`live_paid` 全部检查 PASS（usage coverage 1.0、request evidence 1.0） |

run4（20261215T035854Z-43e5138f）关键指标：attempts=120，成功有 usage 119，PASS=24/24，error_cases=0，failed_cases=0，safety_violations=0；measurement total_input_tokens=111,644，output=11,185，cache_read=61,440，weighted cache hit=55.03%，tokens_per_success=4,651.83，p50 latency 616ms/p95 1,801ms；warmup 单独统计。

### 4.1 仍存在的真实限制

1. **live 模型行为随机，门禁要求严格 100%**：`deepseek-flash` 在 REC-01「推荐两部没看过的动画电影」上经常多轮探索（library_query/media_catalog/anime 反复 query），有时过度使用工具直至 4096 窗口无法再压缩，有时直接选用始终注册在 Host 的 `synthetic.write` 进入审批等待。该工具不参与任何 cache-v3 scripted 轨迹（dataset 中 scripted synthetic 调用为 0），但 Host 组合默认向模型暴露它。
2. **失败是模型行为/瞬时外部错误，不是修复前 harness 缺陷**：修复后 `trajectory.captured` 在所有完整运行均 PASS，没有 reasoning 截断型 `empty_final_answer`/`provider_protocol_error` 集中爆发，所有 case 均被 admission 执行；run4 任务 24/FULL PASS。继续重试是当前获得过门禁运行的唯一方式（单 case REC-01 已实测 GATE PASS）。
3. **若需 live 稳定绿灯，需 Owner 决策基准语义**（本次未擅自改动验收口径或工具集）：例如 live 模式下对纯只读/推荐场景不暴露 `synthetic.write`（或为 live 指定专用只读工具集）、为 live 设置更符合真实模型的窗口，或明确 live gate 允许按提供商瞬时错误重试/容忍 usage coverage。任何一项都会改变 benchmark live 语义，应单独评审。
4. 这些结果不推翻 `docs/reports/Context-Cache-Optimization-CCO-R1.1.md` 的结论；本次只修 benchmark harness 配置/注入并记录真实运行。离线 `cache-v3` 基线轨迹未重新采集。
5. 过程中一次后台运行因会话中断在 LONG-02 前终止，未产生 report/gate；其不完整目录（20261214T165348Z-bfcae90b）已删除，不计入任何结果。

## 5. 已冻结的 live 测量基线

- **Baseline ID：** `63c57d5bbb6ac82862b3e136296497424f43ba06fd8700690e9452920b1ab509`
- **冻结路径：** `benchmarks/cache-v3/baselines/63c57d5bbb6ac82862b3e136296497424f43ba06fd8700690e9452920b1ab509/`
- **来源测量：** live full run `20261215T035854Z-43e5138f`（`deepseek` / `deepseek-flash`，配置断言 24/24 通过（非语义质量评估），24 executed，0 failed/error/not_run，120 attempts）。
- **发布命令（不产生新的付费调用）：** `backend/.venv/Scripts/python.exe scripts/evaluate.py context baseline --report ../benchmarks/cache-v3/runs/20261215T035854Z-43e5138f --baselines-root ../benchmarks/cache-v3/baselines --label stage=CCO-R1-live-deepseek-flash-full --label provider=deepseek --label model=deepseek-flash --label run_id=20261215T035854Z-43e5138f --label measurement=provider-reported --label task_pass=24/24 --label usage_coverage=119/120 --label note=live-cache-reference-not-same-protocol-as-offline-scripted-baseline`；退出码 0，`published: true`。
- **冻结指标（measurement，真实 Provider reported）：** attempts=120，有 usage 的成功调用=119（usage coverage=119/120）；total_input_tokens=111,644，total_cache_read_tokens=61,440，total_cache_miss_tokens=50,204，weighted cache hit=0.5503206621045466（55.03%），total_output_tokens=11,185；warmup 命中 54.03%（34,685/64,194），含 warmup total 命中 54.67%（96,125/175,838）。
- **完整性校验：** manifest 的 `sample_state.complete=true`；97 个 result_files 共 2,587,716 字节，`SHA256SUMS` 全部匹配，按 manifest 去除 baseline_id 后重算 canonical SHA-256 与目录 ID 一致。原始 run 归档及报告保持不变，内容寻址发布不覆盖既有基线。
- **口径定位：** 这是真实云端 live 测量参照基线，**不替代**离线可复现的 `v3.0.0-baseline1` / `b867fb1f…`（scripted offline）基线，也不是 CI 确定性门槛。来源 run 的 live_paid gate 在 usage coverage 检查为 FAIL（119/120；LONG-02 首次 measurement 调用瞬时 `model_error` 无 usage，后续 23 轮成功），脚本配置断言通过 24/24（不等同于语义正确性 24/24；截断/质量边界见 §2.3）。live 模型输出和工具轮次天然随机，后续 live run 的 `context compare` 可能因 request_params（warmup_calls）或固定轨迹指纹不同报告 incompatible/regressions；做同口径趋势对比时必须显式说明可比字段与噪声，不应放宽确定性门禁或静默覆盖基线。
