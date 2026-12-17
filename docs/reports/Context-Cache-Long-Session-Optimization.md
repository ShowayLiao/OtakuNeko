# CCO-Long：长会话缓存测量与 cache-aware 压缩试点报告

- 日期：2026-12-15
- 状态：实现、离线回归与真实 Provider 试点完成；**opt-in 实验特性，未设为生产默认**
- 新基准：`benchmarks/cache-long-v1/`（5 cases，full profile）
- 首次 live 参考基线：`567eeb4b5f3e3eb0c802dd799a2576617a89e86d008e81c7cf8cdda8e7d67281`（最终完整 run `20261215T060103Z-066cea68`，5/5 PASS、GATE PASS）
- 代码/测试均未 commit。

## 1. 做了什么

### 1.1 新增长会话三组测量

`benchmarks/cache-long-v1/dataset.json` / `suite.json` / `gate.json`：

| Case | 目的 | 关键配置 |
| --- | --- | --- |
| `LONG-APPEND-01` | append-only 上限对照 | 128 轮、window 32768、不触发压缩 |
| `LONG-EPOCH-LEGACY-01` | 压缩压力旧策略 | 48 轮、window 8192、默认 recent-turns 选择 |
| `LONG-EPOCH-CACHE-01` | cache-aware epoch 压缩 | 与 LEGACY 相同输入/窗口，`cache_epoch_turns=4` |
| `TOOL-LOOP-LEGACY-01` | 工具循环基线 | 单轮推荐类问题，大 tool_result 原样增长 |
| `TOOL-LOOP-GOVERNED-01` | 工具结果治理 | 相同问题，`tool_microcompact_threshold_chars=800` |

### 1.2 Cache-aware history epochs（`ContextBuilder.cache_epoch_turns`）

- 仅在 `previous_snapshot is None`、无 pinned history/Memory/Fragment、且未压缩历史超过预算时启用；默认 `None`，旧路径字节/语义不变。
- 将历史从前向后按固定大小 `E` 分 epoch；每个完整 epoch 生成确定性摘要块（`epoch-collapse-v1`），按原顺序放在仍为原文的尾部之前。摘要文本只由该 epoch 内原始 turn 决定并尽量固定形状：header + 每块 `role: ≤8字符摘录`；完整 `original_refs`、覆盖范围、原文字符数保存在 `compaction.original_index`，原文未修改，metadata 记录 `cache_epoch`（policy/turns_per_epoch/epochs_collapsed/summarized_turns/raw_tail_turns/tail_provisional）。
- 后续 turn 只追加到已冻结摘要之后，**已经发出的 epoch 摘要字节不再改写**；新 epoch 闭合时在旧摘要之后追加一个新摘要，替换的只是其后的原始尾部。
- 当前 epoch 的原始 remainder 与摘要前缀放不下时，生成一个 provisional tail 摘要，下一轮只更新这个尾部摘要；旧摘要前缀继续保留。无法形成有效摘要或仍不可容纳时回退原有确定性压缩阶梯。
- 这不是无损方案：摘要是 lossy 的，信息可追溯但不可自动恢复为模型可见原文。当前摘录上限很小，是为验证缓存机制；作为通用默认前需要做任务信息保留评测，或改为更丰富/可检索的摘要。

### 1.3 主动工具结果限长（`ContextBuilder.tool_microcompact_threshold_chars`）

- 默认 `None`：只有预算不足时才缩小工具正文（原行为）。
- 启用阈值后，即使当前 `fits()` 为真，只要单个 tool_result 原文字符数超过阈值，就提前调用既有 `DeterministicCompactor` 做结构化抽取（保 identity/status/invocation，复用 `extractive-v1:microcompact` 标记），并写 lossy warning 与 compaction metadata。
- 仅缩短模型可见正文，Observation 原结果、原文 digest 与工具副作用结果不变；不删除工具调用/结果配对。

### 1.4 配置接入

- `benchmark/datasets.py`：`ContextCaseSpec` 新增可选 `cache_epoch_turns`、`tool_microcompact_threshold_chars` 及校验。
- `benchmark/context_scenario.py` → `harness_host.composition.build_host(context_cache_epoch_turns=…, context_tool_microcompact_threshold_chars=…)` → `ContextBuilder`。
- 未改任何默认 gate 阈值或既有 cache-v3 数据/基线。

## 2. 真实 Provider 结果

模型 `deepseek-flash` / Provider `deepseek`，live + warmup=1；命中率=`provider prompt_cache_hit_tokens / prompt_tokens`，usage 全为 Provider 实报。新套件专用 prompt，不与 cache-v3 数值混算。

### 2.1 Append-only：128 轮稳定追加达到并超过 90%

`LONG-APPEND-01`，window32768，无压缩；同一 Provider 上连续执行的两次 128 轮观测（此前还有一次 64 轮 pilot，均未清缓存或随机化，不能称为独立冷启动）：

| Run | 结果 | calls/usage | input | cache_read | miss | 加权命中 |
| --- | --- | --- | ---: | ---: | ---: | ---: |
| `20261215T055919Z-c49d6653` | PASS, GATE PASS | 128/128 | 354,880 | 329,600 | 25,280 | **92.876%** |
| `20261215T060103Z-066cea68`（最终 full run） | PASS | 128/128 | 354,880 | 330,225 | 24,655 | **93.053%** |

两个 run 的分段分别复算如下（早前版本误把首个 run 的分段标在最终 run 上，已更正）：

| Run | turn1–8 | turn9–16 | turn17–32 | turn33–64 | turn65–128 | turn64 单轮 | turn128 单轮 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 首次 128 轮 `c49d6653` | 63.71% | 77.31% | 84.80% | 90.99% | 94.98% | 92.96% | 94.96% |
| 最终 full run `066cea68` | **66.58%** | 77.31% | 84.80% | **91.17%** | **95.13%** | 92.96% | **97.38%** |

warmup只1次（input423/read256=60.52%）；早期低命中与冷 token 占比及分段算术一致，但顺序连续观测不能隔离 Provider 热状态。结论：在受控 echo 微负载上，**稳定追加足够长时实测可超过90%**，不代表任意业务长会话自然达到该值。

### 2.2 压缩压力：顺序非随机试点观测到命中提升，但不能当作因果效应

两个 EPOCH case 的请求/window/turn数完全相同，仅 `cache_epoch_turns` 不同；48轮仅回复“存档-xx”，输出3 tokens/轮。

| Run / 条件 | Case | 任务状态 | 有效 usage calls | input | read | miss | 命中 |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: |
| 试点 `20261215T055610Z-bb023bdb`（先 legacy 后 epoch） | LEGACY | PASS/answered | 48/48 | 110,298 | 51,584 | 58,714 | **46.768%** |
| 同上 | EPOCH | PASS/answered | 47/48（1次瞬时 model_error 无usage，最终任务仍完成） | 76,154 | 65,920 | 10,234 | **86.561%** |
| 最终 `20261215T060103Z-066cea68`（Provider 已保留上一 run 的 legacy 前缀） | LEGACY | PASS/answered | 48/48 | 110,298 | 100,224 | 10,074 | **90.867%** |
| 同上 | EPOCH | PASS/answered | 48/48 | 77,508 | 67,712 | 9,796 | **87.361%** |

**试点总量变化（legacy→epoch；两组有效调用数不同，仅作运行观测）：**

- 加权命中 **46.77% → 86.56%，+39.79 个百分点**（相对 +85.1%）。
- cache_miss **58,714 → 10,234，减少48,480 tokens（−82.57%）**。
- total input **110,298 → 76,154，−30.96%**；cache_read +27.79%。
- **同轮次配对口径（双方均有有效 usage 的 47 轮，排除 EPOCH t33 的 1 次无 usage `model_error`）**：LEGACY 输入107,252/命中51,200=47.74%，EPOCH 输入76,154/命中65,920=86.56%，命中差 **+38.82pp**；输入降幅 **29.00%**，miss 56,052→10,234（**−81.74%**）。正式报告优先引用该配对口径，同时保留完整总量。
- 旧策略逐调用证据：t0–t27 原始历史增长，命中由53.2%升至92.4%；t28窗口溢出后每轮输入固定3046、read固定384、命中固定 **12.6%**，连续20轮一致（仅静态头被复用）。
- Epoch 逐调用证据：t28溢出时压成摘要前缀，read384→随后1024/1152…；后续多数调用在80%～91%间，最后turn89.5%；compaction_count（累积动作/重用计数）到t47为11个摘要级左右，metadata `epochs_collapsed` 随历史增长。摘要前缀保留使命中不再跌回12.6%。

**必须披露的混杂与风险：**

1. Provider缓存是自动、跨请求且客户端不可控的；两个 EPOCH case 的请求/window/turn 数相同不代表观测独立。试点先跑 LEGACY、再跑 EPOCH；最终复验时两组同样受上一 run 预热影响：LEGACY 的 48/48 请求 hash 与试点相同，零基 `turn_index=28`（对应原始记录 `turn_id=...-t29`）的 read 由384→2816；EPOCH 同一零基索引请求 hash 也相同，read 由384→896。不能把 +39.79pp 或配对 +38.82pp 声称为完全排除 Provider 热状态后的因果效应。
2. 最终重复 run 的 LEGACY 直接命中上一 run 写热的原始前缀（t28以后 read=2816/3046=92.5%，全轮90.87%），EPOCH为87.36%，二者都高且 EPOCH 反倒低3.51pp。这说明：**只要跨 run 保留同一 raw 前缀，旧策略也高；epoch 方案仅在当前观测中显示对首次溢出/前缀会重写的场景有潜在价值，未证明稳定因果收益**。不能挑 cold 数字作为稳定 A/B 提升。
3. 摘要摘录上限8字符，极其压缩；echo任务并不检验长期信息回忆。原始调用记录中的 `compaction_events` 只标 `extractive-v1`，`epoch-collapse-v1` 实际进入请求的证据在 `replay.jsonl`（最终 run 180 处、pilot 172 处，旧摘要保持前缀）；尚未验证模型自主回读、信息保持或长期决策质量。当前仅 opt-in，不得宣称生产默认收益。
4. 试点 EPOCH 有 1 次无 usage 的 Provider `model_error`，有效输出合计145 tokens（不是每轮严格3）；最终完整 run 48/48 有效且输出144。最终完整 run 无此错误。

### 2.3 工具循环治理：方向积极但样本仍小

真实模型在同一推荐问题上调用只读工具，stochastic；两次 live run：

| Run | Case | 状态 | calls | tools | input | read | miss | 命中 |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 试点 | LEGACY | **FAIL waiting_approval**（企图调 synthetic.write） | 3 | 5 | 5,016 | 2,432 | 2,584 | 48.48% |
| 试点 | GOVERNED | PASS answered | 6 | 10 | 11,341 | 8,192 | 3,149 | 72.23% |
| 最终 run | LEGACY | PASS answered | 5 | 9 | 12,581 | 4,608 | 7,973 | **36.63%** |
| 最终 run | GOVERNED | PASS answered | 5 | 9 | 9,096 | 6,144 | 2,952 | **67.55%** |

- 最终 run 两 case **调用数/工具数相同（5 calls、9 tools）且都成功**，更适合比较：命中 **36.63%→67.55%（+30.92pp）**；input −27.70%；miss 7,973→2,952（**−62.98%**）；read +33.33%。
- 机制证据：LEGACY大工具结果按~3–4KB原样进入；GOVERNED入上下文前压到约0.5–1KB，compaction_count递增但整体输入更小。
- 风险：试点GOVERNED比LEGACY多跑很多工具轮次，绝对miss反而更高；截短结果可能诱导模型重复查询。模型是否调用写工具/何时收尾是随机的，2次观测不足以证明任务成功率提高。应仅作为opt-in方向，后续配合重复查询去重/工具结果缓存/上限与信息保持评测。

### 2.4 最终完整 run汇总（不是提升幅度）

`20261215T060103Z-066cea68`：5/5任务 PASS（全 answered），GATE PASS，measurement attempts234，usage_complete234，input564,363，read508,913，miss55,450，output1,454，加权命中 **90.1748%**；warmup11 calls命中51.36%；含warmup总245 calls，input579,814/read516,849=89.14%。该总体被128轮append-only大权重拉高，且包含热Provider状态；不能解读为“旧cache-v3从55%提升到90%”。

## 3. 验证命令

| 命令（除特别说明在 `backend/`，使用 `backend/.venv/Scripts/python.exe`） | 退出码 | 结果 |
| --- | --- | --- |
| `python -m pytest tests/harness/context/test_cache_epoch_compaction.py -q -p no:cacheprovider --basetemp .artifacts/pytest-cache-epoch-final` | 0 | 5 passed（epoch配置校验、前缀保持、不溢出不触发、主动工具压缩、阈下原文不动） |
| `python -m pytest tests/harness/context tests/harness/benchmark tests/harness/acceptance/test_batch08_long_context.py tests/harness/acceptance/test_core_v2_architecture_e2e.py -q -p no:cacheprovider --basetemp .artifacts/pytest-long-packages` | 0 | 341 passed（在最终类型修复前运行；修复仅变量名/annotation；最终新测试5 passed与ruff/mypy复验） |
| `python -m ruff check src/harness_core/context/builder.py src/harness_host/composition.py benchmark/datasets.py benchmark/context_scenario.py tests/harness/context/test_cache_epoch_compaction.py` | 0 | All checks passed |
| `python -m ruff format --check` 同上5文件 | 0 | already formatted |
| `python -m mypy src/harness_core/context/builder.py src/harness_host/composition.py` | 0 | Success: no issues found in 2 source files |
| `evaluate.py context run --suite ../benchmarks/cache-long-v1/suite.json --profile full --mode offline --output-dir .artifacts/cache-long-offline-final`（从backend运行） | 0 | 5/5 PASS；离线只验证脚本化流程与门禁，cache数字是脚本usage |
| `run-context.cmd -Suite cache-long-v1 -Profile full -Mode live -AllowPaid -Provider deepseek` | 0 | 最终 run `20261215T060103Z-066cea68` GATE PASS 5/5 |
| `evaluate.py context baseline --report ../benchmarks/cache-long-v1/runs/20261215T060103Z-066cea68 --baselines-root ../benchmarks/cache-long-v1/baselines ...` | 0 | published true；ID `567eeb4b…`，manifest complete=true、5/5 PASS；含热provider状态，用作新suite首次参照而非冷cold-control |

未运行全仓 `scripts/check.py` 或完整 tests/harness；仅运行受影响包/定向回归。其他工作树既有改动未触碰。

## 4. 可用于报告/简历的诚实数字

- “构建 cache-long-v1 真实 Provider 长会话缓存基准：在受控 echo 微负载上，128 轮稳定追加连续两次实测缓存命中 **92.88%～93.05%**；首次 128 轮与最终 full run 的末段64轮分别为 **94.98% / 95.13%**。验证稳定前缀下该微负载可超过90%，不代表一般业务长对话。”
- “针对紧窗口长会话，设计 opt-in epoch-collapse 前缀稳定压缩：非随机顺序试点命中 **46.77%→86.56%（总量+39.79pp）**；双方均有效 usage 的47轮配对为 **47.74%→86.56%（+38.82pp）**、miss −81.74%、输入 −29.00%。热复验中旧策略90.87%反超 epoch 的87.36%，说明观测收益依赖前缀冷/热状态，不能声称稳定因果提升。”
- “实现 opt-in 主动工具结果microcompact，在两次live试点中提高命中并压缩上下文；最终同样5 calls/9 tools任务中命中 **36.63%→67.55%（+30.92pp）**、input −27.70%、miss −62.98%，但小样本及任务随机性仍需重复实验验证。”

不要写成“cache-v3 overall 55%→90%”或“生产默认已提升40pp”：前者两套数据/负载不同，后者特性未默认启用且带混杂/质量风险。

## 5. 2026-12-15 复核勘误

本报告原稿存在两处必须更正的事实：最终 full run 的 append-only 分段/末轮数字误用了首个 run 的数值；`+39.79pp` 总量差未按共同有效 usage 轮次配对，且容易弱化 EPOCH 同样受上一 run 预热污染的事实。上表已改为原始 `calls.jsonl` 复算值，并并列配对口径；完整运行总量与判定仍保留。该报告是历史真实观测记录，不是修复后最终代码的全量 live 复测。
