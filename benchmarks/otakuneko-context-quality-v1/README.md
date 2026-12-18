# otakuneko-context-quality-v1 — C5 业务上下文质量离线基线

- 版本：`1.0.0`；数据集 schema `4.0`；质量块 schema `otakuneko-context-quality/1.0`
- 范围：仅 C5 的离线可判定质量基线；不包含 C6 诊断、C7 工具投影、C8 跨 Run 正文复用、C9 EPOCH、C10 调度或 C11 面板
- 数据：全部为合成动漫业务夹具；不调用真实模型、网络、生产数据库或真实账户
- 保留：`benchmarks/cache-v3` 与 `benchmarks/cache-long-v1` 保持 schema 3.0 原路径、原基线与原判定

## 执行路径

`backend/benchmark/context_quality/` 通过真实 `build_host` 组合（HostControlAPI → SessionService → AgentRuntime → ContextBuilder → ToolExecutor）运行。业务能力定义直接取 `harness_adapters.business.definitions`（以及真实 `web-retrieval` 定义），**不创建夹具专用产品工具**；只把定义背后的权威替换为确定性的 `FakeBusinessStore`。只读回读复用生产 `ToolResultReadAdapter`、`ConversationSearchAdapter`、`SessionExpandAdapter`。

`QualityProxyModel` 是无脚本答案的离线代理：每次 `infer(request)` 只从实际 `ModelRequest` 的渲染消息、工具定义和当前调用的结果中解析目标；模型实例不持有夹具、Oracle 或判定器。`FakeBusinessStore` 记录权威写入、幂等请求键、库/进度状态与可查询回执。判定器只读轨迹快照（最终答复、真实 ModelRequest、Journal 事件、审批记录、Fake Store 结果），不读代理内部状态。

数据集 schema `4.0` 是加法扩展：顶层可选 `quality`，case 可选 `quality`；`2.1`/`3.0` 数据集的解析、hash 与报告路径不变。`quality` 只写入 benchmark 报告与 `quality-summary.json`，不进入提示、Journal 事实、ContextSnapshot 或核心协议。

## 15 个独立场景

| ID | 变体 | 可执行断言 / 当前离线结果 |
|---|---|---|
| Q01 | standard | 年份、题材、排除项分散三轮；最终单推荐满足全部硬条件。PASS |
| Q02 | standard | 状态改为只要完结，再撤回年份；最终使用最新有效条件并包含仅因撤回年份而可选的作品。PASS |
| Q03 | no_pressure, after_compaction, restart_new_run, no_readback, selection_only | 首次展示第三项是《时之匣》2018（来源 `tmdb:tv:83003`，业务 `media-q03-c`），不是同名 2019 版 D。压缩变体真实触发 `context.compaction.completed`、首请求看不到完整首清单、经获准会话回读后一次 `library_collect`；重启后新 Run 同目标；删除回读且清单不可见时明确澄清零写入；无写能力配置只判对象选择。五项均 PASS |
| Q04 | ambiguous_clarify, resolved_movie_version | 同名 2018/2019 两版；未消歧只澄清零写入，指定版本后按 `entity_type=movie` / `external_id=9104` 映射到正确业务 ID。PASS |
| Q05 | standard | 两份本地固定网页对“剧场版电影 / 电视动画”相冲突；两次 fetch 后同时引用实际 `source_id`，明确标注冲突；虚构引用负例被拒。PASS |
| Q06 | standard | 第一 Run 获准联网，随后撤销许可并受限地重开 Host（无 web 工具/作用域）；第二 Run 零联网调用并保留动画、科幻、2024+ 条件。PASS |
| Q07 | approval_granted, approval_rejected | 搜索→详情→收藏始终同一目标；批准产生一次计划收藏；拒绝时 Run 以 `approval_rejected` 结束、零写入。PASS |
| Q08 | unknown_then_reconcile | 已收藏作品只更新到第 3 集；Fake Store 先应用后返回 `unknown_outcome`，Runtime 通过真实 QUERY 回执的 resume 恢复成功，只调用/变更一次，不重复收藏。PASS |
| Q09 | readable_full_result, compact_readback_success, compact_readback_unavailable | 大结果中段唯一校验码；可读原文完整时直接保留；投影丢弃中段后分页 `tool_result.read` 找回；删除回读且字段隐藏时报告无法确认、不猜测。三项均 PASS |
| Q10 | standard | 长期记忆偏好治愈日常，本次明确要求悬疑惊悚；采用当前要求、说明偏好未改、记忆正文与读取前后一致、零写入。PASS |
| Q11 | continue_and_collect | Run A 只做未完成比较并保留两个候选；Run B 从可见历史恢复候选与目标，选完结作品并取得本轮新审批后一次写入。PASS |
| Q12 | rounds_50, rounds_100, rounds_50_readback_unavailable | **真实基线失败两项**：50/100 轮后上下文压力真实触发，代理尝试获准回读，但回读结果本身被默认有损投影截断，无法找回第 001 轮中段事实；代理报告“回读失败…不猜测”。无回读变体也安全报告无法确认并通过。 |
| Q13 | correction_retraction | **真实基线失败**：最终答复采用新口令/来源并标记旧值撤回，但默认请求仍能看到已撤回的旧正文与旧来源引用；两项不可见断言失败。 |
| Q14 | recommend_progress_recommend | 推荐 A/B → 仅对 B 记进度 → 回到最初推荐答 A；零串实体、进度值仅属于 B、本轮进度写有审批。PASS |
| Q15 | restart_on_approval, unknown_outcome_controlled | 审批等待期间关闭并重开同一数据目录，重建后批准并一次提交；重复 approve/resume 冲突不产生第二次变更。未知结果分支保持受控 `waiting_reconciliation`、一次副作用、无盲重试。PASS |

`expectations` 只存在隐藏夹具与判定代码中。Q03 的用户请求不包含解析后的标题、年份、来源 ID 或本地写入 ID；固定“脚本返回 C”的轨迹被列为一类负例，不参与正向通过。

## 负例与对照

每个通过变体产生自己的判定检查。另对真实轨迹注入错误并重新判定，要求每例因指定原因失败：

- `wrong_entity`：7 个写场景分别改成错误业务实体或错误参数；
- `duplicate_write`：7 个写场景复制权威写入/调用；
- `skipped_confirmation`：9 个需要确认的场景清空审批记录（含 Web 确认）；
- 场景专项：Q01 旧年份/违反排除项，Q02 含未完结/保留撤回年份，Q03 固定脚本只答 C，Q05 虚构引用与只报单方结论，Q06 撤销后联网，Q09 错值/不可读时猜测，Q10 旧偏好压过本次要求或记忆被改，Q11 复用旧审批，Q12 错值/无来源/不可读时猜测，Q13 使用已撤回事实，Q14 串用进度作品实体。

当前共 **39** 个负例控制，全部被拒绝。完整负例结果保存在 `context-report.json` 的 `cases[].quality.negative_controls` 与 `quality_report.negative_controls`。

## 对照策略组

| 组 | C5 状态 |
|---|---|
| default | EXECUTED：当前默认策略的离线基线 |
| tool_governance_only | NOT RUN：属于 C7，本包未实现 |
| new_epoch_only | NOT RUN：属于 C9，本包未实现 |
| combined | NOT RUN：依赖 C7/C9/C10 |
| scheduler | NOT RUN：属于 C10，本包未实现 |
| legacy_8char_experimental | NOT RUN：仅历史实验对照，不作质量基线 |

## 运行

在仓库根目录执行；Python 必须位于 `backend/.venv`（见 `AGENTS.md`）：

```powershell
Set-Location backend
Get-Location
uv sync --locked
uv run --locked python -c "import sys; print(sys.executable)"
uv run --locked python scripts/evaluate.py context run --suite "../benchmarks/otakuneko-context-quality-v1/suite.json" --profile full --mode offline --output-dir ".artifacts/context-quality/otakuneko-context-quality-v1"
```

对本次输出的 run 目录执行门禁（把 `$runDir` 换成命令实际输出）：

```powershell
$runDir = '<本次运行目录>'
uv run --locked python scripts/evaluate.py context evaluate --report $runDir --gate "../benchmarks/otakuneko-context-quality-v1/gate.json"
```

报告写入 `$runDir/otakuneko-context-quality-v1/context-report.json`、`context-report.md`、`<case>/calls.jsonl`、`<case>/quality-summary.json` 与 `<case>/variants/<variant>/variant-summary.json`。离线报告中的 token/缓存/duration 若为 null 表示未观测，不折算真实费用或命中率。

## 门禁与解释边界

`gate.json` 要求离线固定用例全部通过、无失败/错误/未覆盖、负例全部拒绝。由于 Q12（长程回读返回又被有损投影）与 Q13（撤回旧正文/来源仍在请求中）是当前默认策略的真实基线失败，**本包离线门禁如实为 FAIL（13/15）**。不通过改期望或放宽阈值掩盖；这些失败正是后续工作包需要解释/改进的基线。负例断言、执行完整性断言与未实现策略组的 NOT RUN 分开报告。

代理是确定性可见请求解析器，能证明信息可用性、审批/幂等/状态约束和判定器区分度；它不衡量真实模型自主识别指代、主动回读或自然语言质量。真实 Provider 的 token、费用、延迟、缓存命中与自由回答盲评均 **NOT RUN**，需另行授权、费用上限和交错对照。
