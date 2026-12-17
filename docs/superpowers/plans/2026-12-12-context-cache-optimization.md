# 上下文缓存优化实施计划（CCO-P1–P6）

> **面向执行者**　按 `executing-plans` 逐项执行用户指定的批次，使用复选框跟踪。也可在明确授权后按 `subagent-driven-development` 分工。本文是实施提案，尚未修改已接受的契约。每批独立验收，不自动跨批、不提交 commit。

**目标**　普通新增消息只追加，同一会话内复用仍有效的历史压缩结果。在固定任务轨迹上验证消息顺序、输入开销和信息保留，再单独评估真实缓存收益。

**架构**　沿用 ContextBuilder 的统一预算计划和每次调用的不可变 ContextSnapshot。SessionService 管理跨 Run 可验证的历史派生数据，Runtime 从已提交事实恢复 Run 内顺序，Adapter 保证协议合法并提供请求观测。

**技术栈**　Python、uv、pytest、httpx MockTransport、现有 Journal / Transcript、离线 Benchmark。

---

## 1. 范围与决定

截至 2026-12-12，工作区基于 `bde3333`，包含未提交的 Ctx-P1–P7 实现。启动每批时核对工作区与 [现有验收报告](../../reports/Context-Management-Contract-Final-Acceptance.md)，记录 HEAD 和相关改动指纹。仅用 HEAD 无法复原本次工作区。

每批先确认并阅读 [ARCHITECTURE.md](../../../ARCHITECTURE.md)（§六）、[CONTRACTS.md](../../../CONTRACTS.md)（§2、§7.12–13、§8.4–6）、[ADR-0001](../../adr/ADR-0001.md) 和 [MIGRATION.md](../../migration/MIGRATION.md)。本计划另依赖 [Context Management v1](../../contracts/context-management-v1.md) §6、9–17、[ADR-0038](../../adr/ADR-0038-context-management-contract-v1.md)、[ADR-0032](../../adr/ADR-0032-budget-driven-session-compaction.md) 与 [CCO-P0 审计](../../reports/Context-Cache-Optimization-Audit.md)。

**为何先测量**　旧、新记录分别有 114、121 次成功调用，未命中增加 3,884 tokens，其中未配对调用净增 1,946。轨迹和失败样本均有差异。LONG-01 的 30 个 Run 共享一个 Session，29 次相邻比较从消息 1 开始变化。REC-01 在一个 Run 内有 4 次调用。两条路径要分开验证。沿用[审计分项计划](../../audits/context-cache-optimization/11-proposed-implementation-plan.md)的测量优先原则，下表是本轮批次编号。

| 批次 | 交付 | 依赖 | 放行条件 |
| --- | --- | --- | --- |
| CCO-P1 | cache-v3 固定轨迹和优化前证据 | 现有工作区 | 同轨迹可重放，能发现人为插队 |
| CCO-P2 | 契约修订、Run 内统一追加和恢复 | P1 | 普通追加保留已有顺序，工具配对合法 |
| CCO-P3 | Session 历史投影跨 Run 复用 | P2 | 未改变的覆盖区间可复用，变更立即失效 |
| CCO-P4 | 压缩目标与改写收益 | P3 | 必要压缩可执行，减少重复改写且不丢必要信息 |
| CCO-P5 | Memory 和 Hook 刷新与去重 | P4 | 重复读取不重复注入，失效内容不进入新请求 |
| CCO-P6 | Adapter 核验与固定轨迹对照 | P1–P5 | 对照可复核，离线和真实用量独立结论 |

### 四类管理，共用一条动态时间线

| 类别 | 示例与边界 | 规则 |
| --- | --- | --- |
| Session Stable | 同一授权会话的有效摘要、历史投影、兼容的基础配置 | 已覆盖区间保持稳定，新增历史按真实顺序追加。工具集合须逐次核对 |
| Run Stable | 已解析的任务配置、首次调用前确认的稳定贡献 | 首次构建后冻结顺序，内容仅在授权和有效期内复用 |
| Run Dynamic | 当前用户输入、已提交的模型和工具事实 | 按确认顺序追加，保留实际发生的相同内容的独立事实 |
| Run Injection | 执行中到达的 Memory、Hook、环境更新、预算提醒 | 与 Dynamic 共用序列，类型、来源、优先级均不能让新消息插队 |

逻辑布局为 `Session Stable → Run Stable → [Dynamic 和 Injection 交错追加]`。复用现有生命周期、来源、信任和更新策略字段，不增加四套容器。协议要求的前导指令和顶层工具由 Adapter 合法渲染，不能将数据提升为指令。跨 Run 只比较仍有效的 Session 部分，上一 Run 的私有注入和临时控制消息不自动进入 Session 历史。

- 首次构建按现有 8 个 InjectionPoint 解析位置，保留初始用户输入和引用的约束。首次 Snapshot 提交后，普通新增贡献只在尾部接受。注册顺序只裁决同一待接受批次中的并列贡献；历史不重排。明确要求回插且不能追加的规则应在注册或首次使用时拒绝，不静默改变其语义。
- Assistant ToolCall 与其全部结果组成受保护的协议组。组内到达的普通注入按接受顺序等到组闭合后追加。撤销立即阻断发送。调用级控制消息过期时显式移除或更新并标记变化，禁止无限累积旧预算提示。
- 只有真实压缩、来源失效或替代、授权变化、协议续接边界及不兼容配置变更等明确原因允许重建或受控停止。每次记录机器码、首个受影响位置和安全版本。普通到达、重新排序和重复查询不得用作重建理由。

## 2. 每批共同流程

以下代码路径和定向命令以 `backend/` 为根。文档及 `benchmarks/` 以仓库根为准。每批先从仓库根执行下列命令，分别记录退出码。解释器不在当前 `.venv` 时停止验证。

```powershell
Set-Location -LiteralPath backend
Get-Location
uv sync --locked
uv run --locked python -c "import sys, pathlib; print(sys.executable); assert pathlib.Path(sys.executable).is_relative_to(pathlib.Path.cwd() / '.venv')"
```

1. 先写各批列出的失败用例并执行定向命令，确认失败点命中目标，再做最小实现并复跑。旧行为特征测试应先通过。权限、恢复、持久化用例在相应改动后立即运行。
2. 在 `scripts/batches.json` 尾部按批登记对应 ID、文件、测试模块点路径及报告，参考 `Ctx-P7`。每批执行文末共同检查和该批的统一门禁。保留现有 `.artifacts` 临时目录机制。
3. 在 `docs/reports/Context-Cache-Optimization-CCO-P1.md` 至 `docs/reports/Context-Cache-Optimization-CCO-P6.md` 分批记录规范路径、变更、命令、退出码、PASS/FAIL/NOT RUN、功能、合同、安全、依赖审查、风险及建议。仅以报告判定完成。沙盒 uv 缓存权限、Ruff DLL 或 _ctypes 故障按 AGENTS.md 授权重跑原命令并分列。
4. 仅用合成数据、Scripted Fake Model、Fake Memory、Fake Tool 和本地临时存储。保留 cache-v2、context-v1/v2 和既有 baseline 原件。禁用真实业务读写、付费模型和原始 reasoning 归档。

## 3. CCO-P1　先建立 cache-v3 对照

**文件**　新增 `benchmarks/cache-v3/dataset.json`、`benchmarks/cache-v3/suite.json`、`benchmark/trajectory.py` 和 `tests/harness/benchmark/test_cache_v3_trajectory.py`。接入 `benchmark/datasets.py`、`benchmark/context_runner.py`、`benchmark/reporting/call_records.py`，沿用 `benchmark/adapters/scenario_agent.py` 的真实分轮启动方式。

- [ ] 固定用户轮次、模型决策、工具调用及结果、Memory、Hook、窗口、初始预算和脚本用量。保留真实预算扣减。按场景、重复号、阶段、轮次、调用类型、轮内序号、尝试号配对。轨迹分叉须报告首处分歧，不移位配对。既有严格请求摘要 replay 保留原义。
- [ ] 在真实 Builder 和 Adapter 上用 MockTransport 捕获合成请求。加入普通追加、Memory→Tool→Hook、并行工具、REC-01、LONG-01（30 轮，1024）、LONG-02（24 轮，1536）、宽窗口对照、来源撤销和重启场景。长对话逐轮新建 Run。
- [ ] 加入故障对照。人为把新 Hook 插入历史前部或仅改 tool_call_id 时，断言能定位首个变化。失败请求计入尝试数，缺失 usage 为 null；预热、正式、重试、失败和摘要分别汇总。
- [ ] 保存优化前合成轨迹、版本指纹及分段摘要到 `benchmarks/cache-v3/baselines/` 下独立版本目录。重复两次，去掉时间等易变字段后逐调用一致。保留可定位的合成 ID，禁止为匹配旧请求而抹除真实顺序差异。

```powershell
uv run --locked python -m pytest tests/harness/benchmark/test_cache_v3_trajectory.py tests/harness/benchmark/test_context_cache_pipeline.py -q
uv run --locked python scripts/check.py --batch CCO-P1
```

**验收**　同轨迹得到相同调用集合和指纹，人工改动可检出。该批不改生产组装行为，不以 Fake 命中率作验收。

## 4. CCO-P2　冻结契约并实现 Run 内统一追加

**文件**　先起草修订提案，涉及 `docs/adr/ADR-0039-context-append-and-projection.md`（新建前核对编号）、`docs/contracts/context-management-v1.md` §6、9、10、13、14、`CONTRACTS.md` §7.12、8.4 和 `ARCHITECTURE.md` §六。涉及 `src/harness_core/contracts/context.py`、`src/harness_core/context/builder.py`、`src/harness_core/runtime/engine.py`、`src/harness_core/lifecycle/registry.py`、`src/harness_core/lifecycle/kernel.py`。新增 `tests/harness/integration/test_context_append_timeline.py`。

- [ ] 先明确与 ADR-0038 的差异。原有按槽位全量排序改为初始化定位、后续按接受顺序追加。定义首次提交边界、历史投影复用、控制消息失效、拒绝回插及恢复兼容性，经契约决定后再修改运行语义。用现有注册规则的合成夹具逐一验证 8 个位置。
- [ ] 写入两组反例。Memory 已在序列中时新工具不能排到它之前；后到低 order 的 Hook 不能越过早已接受的高 order Hook。覆盖重复文本但不同事实、同一批次并列、重复投递、等待审批、工具组内注入和崩溃恢复。
- [ ] 事实身份取稳定的来源种类、来源引用及事实标识，版本单列。Runtime 在既有 Journal 提交边界绑定接受顺序、来源版本和可恢复引用。恢复时重验授权和摘要，已提交身份不重复接受，不靠重跑 Hook 猜测顺序。不能合法恢复时受控停止。
- [ ] Builder 的 `_plan` 供 `evaluate` 与 `build` 共用。将 `ordered_sequence` 中每次按工具、Memory、Fragment 重新拼接改为消费已接受的统一顺序。对同批并列贡献用注册 order、source_id、稳定来源引用确定全序，跨批不排序。继续执行 `_validate_tool_pairing`。
- [ ] 版本化新选择策略与输入哈希规则，保留旧 manifest 读取和恢复拒绝条件。核对 `tests/harness/fixtures/contracts/vertical_slice.json`、`tests/harness/fixtures/contracts/context_source_manifest_w9.json`，仅更新能由新协议解释的黄金值，保留旧版兼容测试。

普通追加的最小回归断言如下。真实用例从每次 Snapshot 和 MockTransport 分别提取有序身份与渲染消息，单独断言静态指令和工具不变。

```python
def assert_append(previous: list[str], current: list[str], added: list[str]) -> None:
    assert current[:len(previous)] == previous
    assert current[len(previous):] == added

assert_append(["u1", "memory1"], ["u1", "memory1", "call1", "result1", "hook1"],
              ["call1", "result1", "hook1"])
```

```powershell
uv run --locked python -m pytest tests/harness/integration/test_context_append_timeline.py tests/harness/lifecycle/test_context_contributor.py tests/harness/contracts/test_context_management_v1.py tests/harness/acceptance/test_core_v2_reasoning_context.py tests/harness/contracts/test_batch08_snapshot.py tests/harness/integration/test_provider_continuation_journal.py -q
uv run --locked python scripts/check.py --batch CCO-P2
```

**验收**　无重建原因的同 Run 普通追加，旧消息被移动、改写或重复的次数均为零。协议组连续，恢复前后顺序一致。任何可见前缀变化必须有可核对的事实依据。

## 5. CCO-P3　跨 Run 复用历史投影

**文件**　扩展 `src/harness_core/contracts/context.py`、`src/harness_core/context/builder.py`、`src/harness_core/context/index.py` 和 `src/harness_core/runtime/engine.py`。应用侧使用 `src/harness_application/sessions/context_projection.py`、`history_reader.py`、`service.py`、`transcript.py`、`sqlite_transcript.py`（后四项同目录）。新增 `tests/harness/integration/test_session_projection_reuse.py`。

- [ ] 测试同 Session 压缩后启动新 Run，保持已覆盖前缀并增加两条新历史。分别改变区间内正文、顺序、重试选中分支、摘要版本、授权和策略，验证失效。覆盖跨租户相同内容及无 Session 的 Task。
- [ ] 将稳定配置 `baseline_version`、历史派生版本 `projection_version`、事实游标 `journal_cursor` 分开。在历史投影中记录按顺序覆盖的 entry 引用及来源版本、表示方式、排除与保留范围、策略版本、派生摘要和变更原因。完整 `session_history_version` 继续用于审计，正常追加不能仅因该值改变使前缀失效。
- [ ] SessionService 按当前授权取得逻辑历史。仅在同作用域、覆盖区间有序匹配、摘要和策略兼容时，复用已提交的纯 Session 历史部分。未覆盖原文按顺序参与预算。不得固化上次临时排除、混合 Memory 的折叠块或 Run 私有信息。可用空间增大时重新评估被省略且与任务相关的内容。
- [ ] Builder 输出可重建引用及摘要，Runtime 记录实际采用的版本，Session owner 仅发布已提交事实对应的派生结果。复用现有 Transcript 存储边界，按来源版本防止迟到写覆盖新版。验证 SQLite 关闭重开、发布前中断、旧记录缺字段、并发旧版本写入。InMemory 只验证进程内行为。
- [ ] 缺失或不匹配时仅从当前仍获授权的原始事实重建，必要来源不可用时受控失败。恢复不得重放工具或摘要调用。核对 Search / Expand、原文索引、续接降级与旧引用撤销。

```powershell
uv run --locked python -m pytest tests/harness/integration/test_session_projection_reuse.py tests/harness/acceptance/test_core_v3_compaction_recovery.py tests/harness/security/test_context_compaction_retrieval.py tests/harness/security/test_context_revocation.py -q
uv run --locked python scripts/check.py --batch CCO-P3
```

**验收**　固定已压缩区间，新增内容能够容纳时，原区间表示和顺序逐项相同，不重新压缩。来源变更时旧派生内容零泄漏，丢失派生数据不改变原始事实。不得新增第二套 Journal。

## 6. CCO-P4　减少无收益的历史重写

**文件**　修改 `src/harness_core/context/budget.py`、`src/harness_core/context/builder.py`、`src/harness_core/context/compaction.py`、`src/harness_core/runtime/engine.py` 和 `tests/harness/context/test_context_management_v1_compaction.py`。

- [ ] 分别测试无压力、预警但仍可容纳、刚超限、连续小幅增长、必要内容已超限、工具组和近期关键信息。保留 ADR-0032 的预算触发与首次调用边界，不恢复按消息条数自动摘要。
- [ ] 以窗口减输出预留为可用输入，按同一估算器计算压缩前后开销，包含工具、包装、续接及安全余量。先尝试已有投影加新增内容，避免对同一批原文重复运行 L1–L3。
- [ ] 在 P1 固定轨迹比较现行刚好容纳与超限后预留空间两种方案。75% 仅作实验目标。保护当前输入、必需引用和完整工具关系，无法达到实验目标时以安全容纳和保留必要信息优先。无净节省不主动改写。硬超限必须继续合法压缩或明确失败，不设阻止必要压缩的次数上限。
- [ ] 分列评估次数、实际压缩动作、涉及条目数、既有区间改写次数、复用次数及耗时。追加新内容不计为改写，一次处理两条不算两次事件。对 LONG-02 的无动作但窗口变化单列首次差异，不能由读量恒定推断复用成功。

```powershell
uv run --locked python -m pytest tests/harness/context/test_context_management_v1_compaction.py tests/harness/contracts/test_context_compaction_events.py tests/harness/acceptance/test_core_v3_compaction_runtime.py tests/harness/benchmark/test_cache_v3_trajectory.py -q
uv run --locked python scripts/check.py --batch CCO-P4
```

**验收**　宽窗口不新增无意义压缩，受压轨迹至少一条减少重复改写且保留必需事实。小窗口列明每次必需重写的预算依据，不能靠丢弃近期原文、禁用压缩或少记事件过关。无收益的实验参数不启用。

## 7. CCO-P5　按来源有效性复用 Memory 和 Hook

**文件**　修改 `src/harness_core/runtime/engine.py`、`src/harness_core/context/builder.py`、`src/harness_core/lifecycle/kernel.py`。核对 `src/harness_core/ports/memory.py` 和 `src/harness_core/contracts/context.py` 的现有版本、有效期和查询约束。新增 `tests/harness/integration/test_context_refresh_policy.py`。

- [ ] 用 Fake Memory 和 Fake Contributor 覆盖相同查询重复读取、新事实同文本、来源版本变化、到期、遗忘、删除、委托撤销、工具结果与贡献内容相似。分别计数查询、接受、注入和位置变化。
- [ ] 先解决重复注入。相同来源、事实、版本和内容保持原位置；不同工具调用即使正文相同也不能按文本去重。Reader 与已注册贡献路径继续互斥。
- [ ] 仅当可信来源支持当前有效性证明且作用域、查询、策略和预算兼容时跳过重取。普通新事实追加；纠正或撤销时删除无效投影并标记原因。缺少可靠版本或失效信号时继续查询，不从本地旧 Hash 推断当前授权。
- [ ] 在发送前再次检测权限收缩。失权内容不得留在摘要、折叠块、待注入队列或请求中。恢复不得重复接受已提交贡献。

```powershell
uv run --locked python -m pytest tests/harness/integration/test_context_refresh_policy.py tests/harness/security/test_p5_context_contribution.py tests/harness/security/test_context_revocation.py tests/harness/integration/test_hcr010_memory_provenance.py -q
uv run --locked python scripts/check.py --batch CCO-P5
```

**验收**　重复接受与失权内容发送均为零。分别报告查询量、重复输入估算和前缀变化，不能把减少读取次数折算为 Provider 命中收益。

## 8. CCO-P6　协议与综合验收

**文件**　核对 `src/harness_adapters/model/chat_completions.py` 的 `_payload`、`_request_evidence` 和 `_merge_leading_system_messages`。在 `benchmark/reporting/call_records.py`、`benchmark/context_runner.py`、`tests/harness/integration/test_cache_prefix_serialization.py` 与 `tests/harness/benchmark/test_cache_v3_trajectory.py` 汇总和断言。新增 `benchmarks/cache-v3/gate.json`，不改变现有供应商缓存参数。

- [ ] 对比逻辑组件、最终渲染的 system / tools / messages 分段和供应商实际 usage 三层证据。离线仅对合成请求在内存比较字节，归档安全摘要、首个差异位置和变化原因。区分真实传输捕获与重建，禁止将 bytes/4 作为真实 token。
- [ ] 按 P1 配对键运行 A/A 确定性检查及 A/B 对照。按场景列出成功与失败、必要事实保留、工具配对、前缀变化、投影复用和改写、输入估算、摘要调用与耗时。对照新增调用、缺失调用或不可比版本必须显式报告。
- [ ] 注入一次旧消息移位、一次工具 ID 变化和一次缺失调用，确认对应门禁确实失败。比较器不能仅靠元数据兼容检查判定性能。保留 cache-v2 旧 manifest 的已知偏差，不覆盖历史。
- [ ] 检查回退。旧版记录按兼容规则读取；无法解释的新版本受控拒绝恢复。派生结果可以停止复用并从已授权事实重建，不删除原文、旧快照或 Journal，不重置预算。

```powershell
uv run --locked python -m pytest tests/harness/benchmark/test_cache_v3_trajectory.py tests/harness/benchmark/test_context_cache_pipeline.py tests/harness/benchmark/test_context_v2_benchmark.py tests/harness/integration/test_cache_prefix_serialization.py tests/harness/integration/test_core_v3_cache_and_usage.py -q
uv run --locked python scripts/check.py --batch CCO-P6
```

### 每批的共同检查与最终判定

下列检查在该批统一门禁前执行，已在门禁内等效运行的检查可引用完整证据，避免重复执行。

```powershell
uv run --locked python -m pytest tests/harness/architecture tests/harness/security/test_context_revocation.py tests/harness/security/test_context_compaction_privacy.py tests/harness/contracts/test_context_manifest_baseline.py -q
uv run --locked python -m ruff check src benchmark tests/harness
uv run --locked python -m mypy src
```

| 层次 | 判定 |
| --- | --- |
| 正确性与安全 | 普通追加零插队，跨 Session/租户零误用，已撤销内容零发送，零工具配对破坏，零预算越界，固定轨迹必需事实及预期工具结果全部保留。任一失败阻断 |
| 离线优化 | P1 对照中出现的普通插队归零，可容纳的稳定区间零重复重写，至少一条受压轨迹减少改写。逐例列出输入增长和原因。无净收益或靠漏掉调用取得的收益不能判优化通过 |
| 真实收益 | 当前范围一律 NOT RUN。另获授权后才可在同模型、同工具、同窗口下分离预热并重复对照，按完整任务比较未命中 tokens、总输入、缓存读写、摘要成本、调用次数、首 token 与总延迟、成功率和质量。无真实证据不宣称命中率或费用改善 |

首批交付边界止于 CCO-P1 的可重复离线基线及报告。以上复选框仅供执行时跟踪，当前均未开始。
