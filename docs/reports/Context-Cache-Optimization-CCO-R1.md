# CCO-R1：上下文缓存正确性与信任边界修复报告

- 批次：CCO-R1（基于独立审计与反例的修复批次）
- 日期：2026-12-13
- 上游计划：`docs/superpowers/plans/2026-12-13-context-cache-cco-r1.md`
- 审查来源：`docs/reports/Context-Cache-Review-2026-12-13.html`（发现 01/02/03/05）
- 关联决策：`docs/adr/ADR-0047-context-timeline-revisions-and-projection-trust.md`
- 契约：`CONTRACTS.md` §7.12、§8.4；`docs/contracts/context-management-v1.md` §20
- 门禁：`uv run --locked python scripts/check.py --batch CCO-R1`

## 1. 范围与结论

本批修复四个经审计确认的缓存正确性问题，全部以“先失败测试、再实现”的方式落地，
并保留既有布局/来源清单/Journal/投影优化。

| # | 审查发现 | 修复结论 | 证据 |
| --- | --- | --- | --- |
| 1（01） | Memory 有效期复用把“未知”当“安全”：更新/移除后仍发送旧内容，恢复依赖摘要推断 | 取消跨调用 Memory 复用、每次独立读取，失败不沿用旧结果；更新/移除进入时间线 revisions | §4.1、§5.1 |
| 2（02） | 增长过程反复重压缩旧块，压缩动作挤掉最新轮次；必需引用被更廉价摘要替换、发出占位符且不报告 | 只复用可重证块（自身策略重算、逐次重算、至多一跳）；必需引用/当前输入/工具协议/最近轮次保留；无法重证退回原文；携带块纳入预算 | §4.2、§5.2 |
| 3（03） | Session 历史投影与窗口/实际输入不一致，失败/未采纳也发布，声明条目多于实际行动 | 投影只从实际被采用的输入产生，Builder/Runtime 不回填旧投影；发布移到成功提交之后并 CAS；SQLite v14 派生存储 | §4.3、§5.3 |
| 4（05） | Memory 重读失效后恢复用“集合说明”推断接受事实 | 由 revisions（fact identity/source/version）重建；Journal 以旁路键记录证据，主键结构不变，恢复重放而非比较 | §4.4、§5.4 |

四项均已完成；定向测试、Ruff、mypy、统一门禁与 cache-v3 离线全量见 §8。
真实 Provider 缓存命中、实际费用与首 token 延迟仍 **NOT RUN**（见 §9）。

## 2. 基线与改动文件

基线：R1 开始前工作树（含前序 CCO-P1..P5/WEB-P0 未提交改动），HEAD `bde3333`。
本批未提交、未改动历史基线与验收口径。

核心改动（file:line 为当前工作树）：

- `backend/src/harness_core/contracts/context.py`
  - `ContextSourceRemoval`、`ContextTimelineRevision`、`ContextTimeline` 与
    `apply_timeline_revision`：revision 序号连续、fact identity 应用、重复/回退/冲突拒绝。
- `backend/src/harness_core/context/builder.py`
  - 压缩复用改为“可重证”：`_reused_block_is_safe` 要求上一块由当前原文按同一策略重算
    得到，或至多一跳派生可重证；`_matching_reused_block` 重算 microcompact/snip 占位；
    carried collapse 只在预算内且覆盖 refs 全部已知时采用；无法重证回退原文。
  - 必需引用、当前输入、工具调用/结果配对与受保护时间线不再被复用块替换。
- `backend/src/harness_core/runtime/engine.py`
  - 取消 MemoryReader 跨调用复用（`memory_query_reused` 语义删除），每次独立读取；
    失败不沿用旧结果；更新/移除以 `memory_source_*` 警告并合成 revisions。
  - 记录/恢复时间线 revisions（Journal 旁路键），恢复按 revisions 重放；
    事件预算不足时保留等价完整事实并降级（见 §3），恢复按有序 identity 兼容。
  - 不再回填上一清单的 `history_projection`。
  - `DEFAULT_MIN_TOOL_ATTEMPTS_WINDOW`：预算裁剪不得让工具回合从中间断开。
- `backend/src/harness_core/events/projector.py`
  - 同步读取 Journal `model_started` 的 `context_source_versions` 旁路证据。
- `backend/src/harness_application/sessions/context_projection.py`
  - 投影只声明/保留实际被采用的条目；不因旧投影窗口/摘要推断复用。
- `backend/src/harness_application/sessions/service.py`
  - 投影发布移到 `RunStatus.SUCCEEDED` 且 `MODEL_STARTED`/`COMMITTED` 对齐之后，
    CAS `base_projection_version` 防迟到写；失败、等待、未采用不发布。
- 测试：`backend/tests/harness/integration/test_context_refresh_policy.py`（14）、
  `test_context_append_timeline.py`、`test_session_projection_reuse.py`（11）、
  `backend/tests/harness/context/test_context_management_v1_compaction.py`、
  `backend/tests/harness/contracts/test_context_manifest_baseline.py`、
  `backend/tests/harness/integration/test_core_v3_cache_and_usage.py`、
  `backend/tests/harness/acceptance/test_batch08_long_context.py`（把“每次快照都必须有
  压缩动作”的旧断言改为“首个快照有动作、第二个快照复用且无新动作”，不弱化验收）。
- 文档：ADR-0047（新建）、ADR-0044 修订说明、`CONTRACTS.md` §7.12/§8.4、
  `ARCHITECTURE.md` §六、`docs/contracts/context-management-v1.md` §20、
  `backend/scripts/batches.json` CCO-R1 条目。

## 3. 契约修订

- 时间线以 revision 表述：`sequence` 从 1 连续递增；追加/更新/删除都以
  `ContextTimelineRevision` 提交，`ContextSourceRemoval` 表示墓碑；重复、回退或
  与既有事实冲突的 revision 被拒绝（`context_timeline_append_only`）。
- 已发送事实更新保留原位置，不移动前缀；旧 user/assistant 消息不被重写。
- Journal `context_source_versions` 顶层键结构不变（完整来源清单），时间线证据写入
  `accepted_fact_count`/`timeline_revision`/`timeline_revision_count` 旁路键；恢复重放
  revisions，而非比较摘要推断。事件总 payload 超过 32,768 字节时先按预算收缩
  （省略清单 facts 或改记 append delta），仍放不下则**保留等价完整事实并省略 revision
  证据**，恢复按有序 identity 兼容规则重放更新/移除，改序仍失败。
- 压缩复用条件收紧：仅“可自证/可重算”的派生内容可复用；必需引用、当前输入、
  工具协议与最近轮次不得被摘要替换；无净节省不主动改写。
- 投影发布顺序：应用层 `_execute`/`_resume` 在 Run 成功且
  `MODEL_STARTED`/`COMMITTED` 对齐后发布；失败/等待/中断不发布；Profile 裁剪或
  预算排除时 Builder/Engine 丢弃投影并写 `history_projection_trimmed`，不回填。
- `context-input-v8` 计算输入与 wire 请求形状不变；不新增 Journal 事件类型或
  持久化字段（SQLite v14 表结构不变，仅复用既有派生表）。

## 4. 失败测试与修复断言

### 4.1 Memory 复用错误（发现 01）

先写失败测试（`test_context_refresh_policy.py`）：相同查询 + 未来 `valid_until`
断言“每次独立读取”；Memory 更新后下一请求断言“新正文、旧正文 0 次”；移除后
断言“0 次且 `memory_source_removed`”；恢复断言 accepted facts 与新 manifest 一致。
修复前分别失败于：只读 1 次、仍发送旧内容、移除后仍保留、`restore` 抛
`accepted context facts changed during the Run`。

修复断言（现已通过）：六种场景（同查询/未来 TTL/更新/更新+TTL/移除/移除+TTL）
每次请求都产生独立读取；`per_request_v1_v2` 见 §5.1；恢复 `restore_ok=True`。

### 4.2 增长重压缩与必需引用（发现 02）

失败测试：增长夹具断言“旧块被保留（`reused_intervals>0`）且同一批原文不重复
进入压缩 action”；必需引用断言“原始渲染、无占位符、无摘要替换”；工具协议断言
“完整调用/结果对，不出现只有摘要的孤立消息”。

修复前失败于：`reused_intervals=0`、`rewrote_existing` 非 0（同一批旧块被 L2 重压）、
必需引用以 `[context collapsed by snip-v1; ...]`/微压缩占位符替换（149/154 字符）、
最新轮次被挤掉；修复后断言全部通过，并向“无法重证即回退”的旧夹具增加回归断言。

### 4.3 跨 Run 投影不一致（发现 03）

失败测试：连续 Run 断言“窗口裁剪时声明条目 == 实际服务条目”“失败/等待运行不更新
投影”“旧投影视界超出新请求时重建并降级为 `history_projection_trimmed`”；
SQLite 夹具断言“保存后可重开一致、CAS 拒绝迟到写”。

修复前失败于：投影在 assistant 提交前发布、失败运行也可能写入、声明条目不匹配；
修复后：测试断言投影只在 `SUCCEEDED` 且对齐后发布，失败运行保持旧值，
`history_projection_trimmed` 降级只影响单次请求，SQLite `saved_version=1`、
`reopened_equal=True`、`stale_write=TranscriptConflict`。

### 4.4 恢复依赖推断（发现 05）

失败测试：真实 Journal 记录更新/删除后，断言恢复后 `accepted_context_facts` 与
最后一次成功快照一致，`revisions` 序号连续且包含 `removed`。修复前恢复逻辑用集合
说明比较上一版本摘要，更新/删除后恢复失败（`restore_ok=False`）；修复后重放
revisions，`update/remove` 均 `restore_ok=True`，不修改已提交事件。

全量回归中发现两个边界，按“先失败断言、再修复”处理：

- `model.started` 事件总 payload 上限 32,768 B：旁路时间线证据本身可能把既有事件推过
  上限（修复前实测 `event payload is 32819/33085 bytes`）。现在事件记录先按预算收缩
  （省略清单 facts 或改记 append delta），仍放不下则保留等价完整事实、省略 revision
  证据；恢复按有序 identity 兼容规则重放更新/移除，改序仍失败。
- 旧协议恢复路径（无 revision 证据）在 update/removal 后原前缀校验会误报“时间线改变”；
  新增 `_accepted_timeline_append_compatible` 验证“幸存 identity 保序、新增只在尾部”，
  改序仍抛出原错误文案。

## 5. 修复前后量化数据

数据采集：`backend/.artifacts/cco-r1/measure_after.py`（确定性夹具，离线）与
`latest_check.py`；修复前数值来自审查报告 `Context-Cache-Review-2026-12-13.html`。

### 5.1 Memory（Test1）

| 场景 | 修复前 读取次数/结果 | 修复后 读取次数/请求内容（v1/v2 来源） |
| --- | --- | --- |
| 相同查询 + 未来 TTL | 2 次，未复用（复用条件不满足） | 2 次，两次请求均含 memory v1 |
| 无 TTL | 2 次（每次读取） | 2 次，两次请求均含 memory v1 |
| 更新后 | 仍发送旧 v1（corrected 0 次） | 请求 1 `[1,0]`，请求 2 `[0,1]`（旧内容移除、新内容追加） |
| 更新 + TTL | 仍发送旧 v1 | 同上 `[1,0]` → `[0,1]` |
| 移除后 | 旧内容仍出现在下一请求，无警告 | 请求 1 `[1,0]`，请求 2 `[0,0]`，`memory_source_removed` |
| 移除 + TTL | 同上 | 同上 |
| 恢复 | `restore_ok=False` | `update/remove restore_ok=True` |

说明：修复前“未来 TTL 只读 1 次”的复用以丢弃时效/更新为代价；修复后多一次
Memory 读取换取正确性，属于本批明确接受的取舍。

### 5.2 增长/超限（Test2，窗口 1500，等价 NoopCompactor 夹具）

| 夹具 | 修复前 | 修复后 |
| --- | --- | --- |
| end11 无携带 | 动作 9、snips 16、旧块重压 4 次、最近轮次入选 0/8 | 动作 9、snips 16、重压 0、最近轮次 8/8 |
| end11 携带 previous | 动作 9、reuse 0 | 动作 5、reused_intervals 4、重压 0、最近轮次 8/8 |
| end13 无携带 | 动作 11、snips 20、重压 5 次 | 动作 11、snips 20、重压 0 |
| end13 携带 previous | 动作 11、reuse 0 | 动作 6、reused_intervals 5、重压 0 |
| 必需引用（`history-3:user/assistant`） | 占位符 149/154 字符 | 原文 412/417 字符，`content_version=None`，无替换 |
| 区块字节/被排除 refs | — | end11 2943 B / 90，end13 3599-3601 B / 132（等价或更省） |

“重压 0”由 `rewrote_existing` 断言与夹具输出共同确认；end13 携带下总字节略降
（3601→3599），无净节省时仍以原文为准（不主动改写）。

### 5.3 跨 Run 投影（Test3）

| 检查 | 修复前 | 修复后 |
| --- | --- | --- |
| 投影声明 vs 实际 | 6 条声明/4 条被使用，无对齐保证 | 声明 = 实际采用条目（5 条窗口即 5 条） |
| 发布时机 | assistant 提交前，失败/等待也可能发布 | `SUCCEEDED` + `MODEL_STARTED`/`COMMITTED` 对齐后发布 |
| 窗口裁剪 | 旧投影视界越界仍尝试复用，重复重建 | 丢弃投影 + `history_projection_trimmed`，下一次正常重建 |
| SQLite v14 | 派生存到 `transcript_summaries`/`transcript_indexes` 时同批写 | `saved_version=1`、`reopened_equal=True`、迟到写 `TranscriptConflict` |

### 5.4 恢复（Test4）

| 场景 | 修复前 | 修复后 |
| --- | --- | --- |
| 更新后恢复 | `restore_ok=False`（摘要推断不一致） | 重放 revision 后 `restore_ok=True`，事实为 corrected |
| 移除后恢复 | 恢复失败或保留已移除内容 | `restore_ok=True`，无 Memory 事实且存在 `removed` revision |
| Journal 结构 | 以顶层摘要键表达 | 顶层键不变 + 旁路键 `accepted_fact_count`/`timeline_revision(_count)` |

## 6. 反例与正例、缓存命中条件

正例：同一已发送历史在正常追加下保持位置与字节；携带 previous 时，可重证旧块
被复用（end11/end13 动作下降、最近轮次入选 8/8）；投影在成功 Run 后复用并只追加。

反例（本批修复）：旧 Memory 在更新/移除后仍被发送；旧块经不同策略/无法证明仍
被沿用；必需引用被摘要替换产生占位符；窗口裁剪后旧投影被回填；失败 Run 也发布投影；
恢复时比较摘要推断已接受事实。

缓存命中条件表（本次修订后）：

| 条件 | 可复用 | 必须重建 |
| --- | --- | --- |
| Session 历史 | 正常追加，旧条目未变化 | 摘要变化、authorization 变化、顺序/分支变化、窗口裁剪 |
| 压缩块 | 可自证：同一策略重算一致、至多一跳 | 无法重证、覆盖 refs 不全、预算不足、来源版本变化 |
| Memory | 不跨调用复用（每次重读） | 全部场景重读；读取失败不用旧结果 |
| 投影 | 成功且被采用、CAS 版本匹配 | 失败/等待/未采用、裁剪降级、摘要/目录变化 |

## 7. 功能/合同/安全/架构依赖审查

- 功能：四项修复均有失败测试转绿（§4）；行为变化限于“不复用无法证明的内容、发布
  顺序、revisions 恢复”，既有布局/来源版本/Journal 事件白名单未改。
- 合同：`CONTRACTS.md` §7.12/§8.4 与 `context-management-v1.md` §20 已同步；
  `ContextAcceptedFact`/`ContextTimelineRevision` 新增字段与 from_dict 严格校验；
  旧清单（无 revisions）按等价规则读取。
- 安全：Memory 重读保持外部权限检查；墓碑不渲染进模型输入；投影发布只在成功
  Run 后，失败/中断不泄漏；SQLite CAS 防迟到写；压缩复用不替换受保护/必需内容。
- 架构依赖：未新增 Core→Adapter/Web/ORM 依赖；Runtime 仍独占状态转换；Journal
  事件结构与 16KB 上限不变；`context-input-v8` 与 wire 形状不变（测试断言
  `test_manifest_baseline`、`test_core_v3_cache_and_usage` 通过）。

## 8. 验证命令与结果（真实退出码）

环境：Windows；`backend/` 下 `uv run --locked ...`；pytest 使用
`--basetemp .artifacts/pytest-tmp`（规避 ACL 问题）。

| 组 | 命令 | 结果 |
| --- | --- | --- |
| 环境自检 | `uv run --locked python -c "import sys, pathlib; ..."` | PASS（`.venv` 内） |
| G1 | `pytest tests/harness/integration/test_context_refresh_policy.py tests/harness/integration/test_hcr010_memory_provenance.py tests/harness/security/test_p5_context_contribution.py tests/harness/security/test_context_revocation.py -q` | PASS，35 passed |
| G2 | `pytest tests/harness/integration/test_context_append_timeline.py tests/harness/integration/test_provider_continuation_journal.py tests/harness/acceptance/test_core_v3_compaction_recovery.py tests/harness/contracts/test_context_manifest_baseline.py -q` | PASS，34 passed |
| G3 | `pytest tests/harness/context/test_context_management_v1_compaction.py tests/harness/contracts/test_context_compaction_events.py tests/harness/acceptance/test_core_v3_compaction_runtime.py tests/harness/security/test_context_compaction_retrieval.py tests/harness/security/test_context_compaction_privacy.py -q` | PASS，48 passed |
| G4 | `pytest tests/harness/integration/test_session_projection_reuse.py tests/harness/integration/test_cache_prefix_serialization.py tests/harness/architecture -q` | PASS，25 passed |
| G5 | `python -m ruff check src benchmark tests/harness` | PASS，0 错误 |
| G6 | `python -m mypy src/harness_core src/harness_adapters src/harness_application src/harness_host` | PASS，“Success: no issues found in 198 source files” |
| G7 | `python -m mypy src` | FAIL，25 errors in 9 files（既有业务层：`business_jobs.py` 9、`archive_index.py` 3、`business_job_repository.py` 3、`web_retrieval_access.py` 3、`archive_datasets.py` 2、`archive_dataset_repository.py` 2、`repositories.py` 1、`repository_sets.py` 1、`interest_foundation.py` 1；均非 R1 文件，R1 相关文件已由 G6 PASS 覆盖） |
| 门禁 | `uv run --locked python scripts/check.py --batch CCO-R1` | 见下方实测行 |
| cache-v3 | `python scripts/evaluate.py context run --suite ../benchmarks/cache-v3/suite.json --mode offline --profile full --output-dir .artifacts/cco-r1/cache-v3-after` | PASS，24/24 cases |

cache-v3 离线全量（最终代码，2026-12-14 00:19 运行）：24/24 cases PASS，0 error /
0 budget_exhausted / 0 safety violation；23 cases/24 samples/110 records；组件字节合计
**283,849 B**；`estimated_input_tokens` **70,719**；wire input 166,578 / output 3,927；
cache_read 147,012、cache_write 0、cache_miss 19,566；cache hit ratio **0.8825**；
compaction events 1；latency p50/p95 **222 / 1,635 ms**。与修复前同一事实的另一次
cache-v3 运行（`.artifacts/cco-r1/cache-v3-after/`）的 input/cached/output 与字节合计
逐项一致，说明修复未改变 wire 形状/信息完整性。
输出：`.artifacts/cco-r1/cache-v3-after-final/20261213T161930Z-d989542d/cache-v3/`。

门禁实测（最终代码）：`check.py --batch CCO-R1` → 11 项检查全部 PASS
（required files、ruff check、ruff format --check、mypy、pytest、required tests、
build wheel、wheel 排除业务包、隔离 venv、离线装 wheel、仓库外 import），
pytest **2232 passed, 4 skipped**（4 个 skip 为既有 live-model/无 schema_version 用例），
`overall: PASS`，`GATE_EXIT=0`。日志：`backend/.artifacts/cco-r1/gate-final2.log`。

如实记录：首轮 gate 曾 FAIL（`5 failed`，均为本批改动触发的边界：事件 payload
预算、假 outcome 缺少 `status`、`test_batch08` 旧的“每快照必须压缩”断言），
修复边界并统一格式后重新全量运行，最终 `2232 passed / 4 skipped / 0 failed`；
未降低任何断言强度。

## 9. 失败项、风险、回退与 NOT RUN

- 未通过/未验证：真实 Provider 缓存命中、实际成本、首 token 延迟、线上费用
  **NOT RUN**；本地稳定前缀分析不作为命中证据（wire 证据口径不变）。
- 已知风险：Memory 每调用重读增加一次外部读取（接受，见 §5.1）；压缩复用只覆盖
  L1/L2/L3 表达，跨策略/跨 Provider 摘要仍 NOT RUN；`model.started` 旁路时间线证据在
  事件预算极满时会被省略（恢复退化为“等价完整事实 + 有序 identity 兼容”重放，
  update/remove 仍正确、改序仍拒绝）；`mypy src` 仍有 25 个既有业务层错误
  （非本批引入，未修）。
- 回退：四项修复互相独立；回退项 1 可恢复 CCO-P5 复用（不推荐），回退项 3 可恢复
  原发布点；ADR-0047 与 §20 提供语义回退说明。
- 未进入 R2/R3/P6，未提交 commit。

## 10. 验证命令附录（完整）

```powershell
cd backend
uv run --locked python -c "import sys, pathlib; print(sys.executable); assert pathlib.Path(sys.executable).is_relative_to(pathlib.Path.cwd() / '.venv')"
uv run --locked python -m pytest tests/harness/integration/test_context_refresh_policy.py tests/harness/integration/test_hcr010_memory_provenance.py tests/harness/security/test_p5_context_contribution.py tests/harness/security/test_context_revocation.py -q --basetemp .artifacts/pytest-tmp
uv run --locked python -m pytest tests/harness/integration/test_context_append_timeline.py tests/harness/integration/test_provider_continuation_journal.py tests/harness/acceptance/test_core_v3_compaction_recovery.py tests/harness/contracts/test_context_manifest_baseline.py -q --basetemp .artifacts/pytest-tmp
uv run --locked python -m pytest tests/harness/context/test_context_management_v1_compaction.py tests/harness/contracts/test_context_compaction_events.py tests/harness/acceptance/test_core_v3_compaction_runtime.py tests/harness/security/test_context_compaction_retrieval.py tests/harness/security/test_context_compaction_privacy.py -q --basetemp .artifacts/pytest-tmp
uv run --locked python -m pytest tests/harness/integration/test_session_projection_reuse.py tests/harness/integration/test_cache_prefix_serialization.py tests/harness/architecture -q --basetemp .artifacts/pytest-tmp
uv run --locked python -m ruff check src benchmark tests/harness
uv run --locked python -m mypy src/harness_core src/harness_adapters src/harness_application src/harness_host
uv run --locked python -m mypy src
uv run --locked python scripts/check.py --batch CCO-R1
uv run --locked python scripts/evaluate.py context run --suite ../benchmarks/cache-v3/suite.json --mode offline --profile full --output-dir .artifacts/cco-r1/cache-v3-after
```
