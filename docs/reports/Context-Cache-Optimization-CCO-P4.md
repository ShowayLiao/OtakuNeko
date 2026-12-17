# Context Cache Optimization — CCO-P4 报告

- 批次：CCO-P4（减少无收益的历史重写）
- 计划：`docs/superpowers/plans/2026-12-12-context-cache-optimization.md` §6
- 决策：`docs/adr/ADR-0042-compaction-interval-reuse.md`
- 日期：2026-12-13
- 结论：**完成**。同一 Run 内已压缩区间在来源可验证未变时整块沿用，新内容独立压缩；必需引用与工具配对始终原始渲染，预算不可容纳时回退完整重建。宽窗口无新增无意义压缩，固定轨迹下旧压缩区间全部保留（21/21），定向与门禁验证通过。

## 1. 范围与结论

CCO-P4 解决 Builder 每次调用都对同一批旧原文重新执行 L2/L1/L3 的问题：窗口不变、历史增长时，旧压缩结果逐次漂移，已稳定前缀反复改写，压缩动作与来源版本随之失效。实现把“同一 Run 上一次实际发出的 Snapshot”作为压缩证据：

- 只携带可验证的确定性压缩：Snip 块要求 `snip_placeholder` 与旧内容逐字节相等（内嵌原内容 digest）；`<compactor policy>:microcompact` 标记只允许 Run 内不可变来源（`SESSION_HISTORY`/`TOOL_RESULT`）；Memory/Fragment/普通块重新渲染或压缩。
- 整块携带：历史 turn、工具协议交换、纯历史 L3 collapse 组；新增 turn/Memory/Fragment 独立走既有阶梯。
- 保护：`required_history_refs` 始终原始渲染；工具配对在携带前后各校验一次；当前输入/引用/控制块不参与携带。
- 回退：预置后必需基线超限，或 L3 后仍不满足 `estimated + reserved <= limit`，内部 `_ReuseRebuild` 放弃携带并以 `previous_snapshot=None` 完整重建，行为与 P3 等价。
- 不新增持续状态：提示不进入 `context-input-v8` 载荷，无提示时 Snapshot 字节形状不变；不设次数上限、不改变 ADR-0032 预算触发、不恢复按条数自动摘要。

## 2. 实现明细（file:line）

### 2.1 Builder（`backend/src/harness_core/context/builder.py`）

- `COMPACTION_REUSE_POLICY_VERSION = "context-compaction-reuse-v1"`（:69）。
- `_ReuseRebuild`（:337）、`_reused_block_is_safe`（:341）、`_matching_reused_block`（:366）、`_compaction_carryover`（:391）。
- `build(..., previous_snapshot: ContextSnapshot | None = None)`（:501）与 `evaluate(..., previous_snapshot=...)`（:885）；两者都把提示传给 `_assemble` → `_plan`。
- `_plan`（:933）捕获 `_ReuseRebuild` 后以无提示路径重建，并写 `compaction.reuse`（policy_version/attempted/source_snapshot_id/reused_intervals/reused_refs/rewrote_existing/fallback_reason）；`_plan_with_reuse`（:962）保留原有计划逻辑。
- 携带点：历史 turn（:1119-1125，交叉 `selected` 并跳过新压缩）、工具协议交换（:1153-1160，保留 `tool_call_id`）、Memory（:1451-1462，原始块比对）、Fragment（:1484-1509，原始块比对）、L3 collapse 组（:1090-1100 预置）。
- `_recontent` 增加 `content_version` 参数（:1560）；工具正文 L2（:1352-1366）与历史 L2 `_compact_turn`（:2009-2022）写入 `f"{compactor.policy_version}:microcompact"`，使下轮可安全携带。
- 压缩元数据（:1731-1812）：`reused_rewritten_refs = reused_refs ∩ 结构记录 refs ∪ excluded ∩ reused_refs`；受压调用每条结构记录补 `budget_basis`（required/allowed/reserved）；有结构记录、复用或 carry collapse 时输出 `compaction`，其中 `reuse` 仅在存在 `previous_snapshot` 时输出。
- `_apply_timeline_policy`（:1837）在压缩后执行，接受事实时间线语义不变；`hash_inputs`（:1901）不包含复用提示与 `content_version`。

### 2.2 Runtime（`backend/src/harness_core/runtime/engine.py`）

- 预算预评估调用带同一提示：`evaluate(..., previous_snapshot=session.snapshots[-1] if session.snapshots else None)`（:5139）。
- 主模型构建：`session.snapshots` 非空时 `build_arguments["previous_snapshot"] = session.snapshots[-1]`（:6359）；首调用与恢复后无 Snapshot 时保持旧路径。
- 恢复语义：复用只依赖已提交 Snapshot，不新增 Journal 字段；`_merge_journal_source_versions` 的 accepted facts 前缀校验、`_restore_context_baseline` 的投影/摘要/工具基线校验均不受影响。
- `context/budget.py` 与 `context/compaction.py` 无需修改：既有 `evaluate_budget_pressure` 已用“窗口-输出预留”计算 allowed/trigger 与四态压力，`DeterministicCompactor` 已提供确定性 L2；P4 只在 Builder 内部复用其输出，不新增预算参数或压缩器状态。

### 2.3 契约与文档

- 契约无新增字段；`docs/contracts/context-management-v1.md` 新增 §11.7（已压缩区间复用）、§13.1 bullet、§14 恢复边界段。
- `CONTRACTS.md` §7.12 新增 CCO-P4 bullet，§8.4 新增 2026-12-13 修订段；`ARCHITECTURE.md` §六新增一段。
- 新 ADR：`docs/adr/ADR-0042-compaction-interval-reuse.md`（9 条决策）。
- 计划未改动复选框（与 P1–P3 做法一致）；批次状态以本报告与 `backend/scripts/batches.json` 为准。

### 2.4 测试（`backend/tests/harness/context/test_context_management_v1_compaction.py`）

原有 12 个压缩测试保留；新增 10 个 P4 测试：

- `test_previous_snapshot_keeps_prior_snip_and_only_appends_new_work`（:460）
- `test_previous_snapshot_keeps_prior_collapse_instead_of_recollapsing`（:480）
- `test_reuse_metrics_and_budget_basis_record_incremental_projection`（:495）
- `test_carried_projection_overflow_falls_back_to_fresh_rebuild`（:519）
- `test_required_history_stays_raw_when_carrying_projection`（:557）
- `test_snapshot_without_predecessor_has_no_reuse_channel_and_is_stable`（:579）
- `test_evaluate_matches_build_when_carrying_previous_projection`（:589）
- `test_fixed_trajectory_reduces_repeated_rewrites_of_compressed_intervals`（:612）
- `test_tool_protocol_group_is_reused_instead_of_recompacted`（:657）
- `test_window_growth_without_rewrites_reports_first_difference_at_tail`（:686，LONG-02 等价场景）

`_RecordingContextBuilder.build()` 与其余测试 wrapper 增加可选 `previous_snapshot` 透传；`tests/harness/integration/test_core_v2_observation_restart.py` 同步更新。

固定轨迹测试直接对应计划要求：`range(2,13)` 逐次增长历史、limit=1500，不带提示时上一 Snapshot 的 20 个已压缩块在新 Snapshot 中保留 0 个；带提示链式构建时保留 20/20、`reused_intervals` 累计 6、`rewrote_existing` 为 0（演示用 12 序列，要求方向不变；该测试不写入固定基线）。

## 3. 验收结果

| 项 | 命令 | 结果 |
| --- | --- | --- |
| 定向测试 | `uv run --locked python -m pytest ... -q --basetemp .artifacts/pytest-tmp`（4 个计划指定路径） | PASS（57 passed, 1 warning） |
| Ruff lint | `uv run --locked python -m ruff check .`（门禁内） | PASS（exit 0） |
| Ruff format | `uv run --locked python -m ruff format --check .`（门禁内） | PASS（exit 0） |
| mypy | `uv run --locked python -m mypy harness_core harness_application harness_adapters`（门禁内） | PASS（exit 0；scoped 实测 177 files） |
| 全量 harness pytest | 门禁内 pytest | PASS（2147 passed, 4 skipped, 3:43） |
| 批次门禁 | `uv run --locked python scripts/check.py --batch CCO-P4` | **PASS**（required files/ruff check/ruff format/mypy/pytest/required tests/build wheel/wheel excludes business/isolated venv/install/import 共 11 步全部 PASS，overall: PASS） |

对照 P1 固定轨迹（计划要求）：不带提示时上一 Snapshot 的已压缩块在新 Snapshot 中保留 0 个；链式携带时保留 20/20、`reused_intervals` 累计 6、`rewrote_existing` 为 0——受压轨迹明确减少重复改写，必需引用与工具关系未丢失。`test_window_growth_without_rewrites_reports_first_difference_at_tail` 覆盖 LONG-02 的判定语义：窗口逐次变化、输入持续增长时，从首次受压步骤之后，上一 Snapshot 的块序列始终是新 Snapshot 的完整前缀，首个差异只出现在追加尾部，`rewrote_existing` 保持 0，`reused_intervals` 单独累计；不把读量恒定当作复用成功的证据。完整 LONG-02 benchmark 的 wire 级首差异与真实 token 读量留给 CCO-P6。

## 4. NOT RUN 与已知限制

- 真实 Provider 缓存命中率、真实费用与延迟收益 NOT RUN：默认 scripted fake model 不产生真实 Usage；固定轨迹比较是离线可重复证据，不宣称线上命中率。
- 真实长会话（数十 Run）的缓存前缀稳定性、真实 SQLite 并发/恢复 NOT RUN。
- Memory/Fragment 的 L2 块不跨调用携带；跨 Run 复用仍由 P3 负责；REPLACE/SUPERSEDE/REMOVE 块级引擎不在本批。
- 复用提示依赖调用方传入上一 Snapshot；无提示或恢复后首调用退化为完整重建，属设计内行为，不视为回退失败。
- `_reused_block_is_safe` 对 microcompact 标记只按来源类型（历史/工具）放行，不逐字节证明内容一致；安全边界是所有被标记来源在 Run 内不可变，若未来允许历史正文改写，该放行需重新审查。

## 5. 修改文件清单

| 文件 | 变更 |
| --- | --- |
| `backend/src/harness_core/context/builder.py` | 复用辅助函数、`_plan` 回退、携带点、`_recontent` 标记、`budget_basis`/`compaction.reuse` 元数据（+约 320 行） |
| `backend/src/harness_core/runtime/engine.py` | evaluate/build 传递 `previous_snapshot`（+16 行） |
| `backend/tests/harness/context/test_context_management_v1_compaction.py` | 新增 10 个测试、载体透传（+约 310 行） |
| `backend/tests/harness/integration/test_core_v2_observation_restart.py` | wrapper 兼容 `previous_snapshot` |
| `backend/scripts/batches.json` | 新增 CCO-P4 条目 |
| `docs/adr/ADR-0042-compaction-interval-reuse.md` | 新建 |
| `docs/contracts/context-management-v1.md` | §11.7、§13.1、§14 |
| `CONTRACTS.md` | §7.12 CCO-P4 bullet、§8.4 修订段 |
| `ARCHITECTURE.md` | §六 CCO-P4 段 |
| `docs/reports/Context-Cache-Optimization-CCO-P4.md` | 本报告 |

未修改 contracts/context.py：P4 不新增契约字段，压缩复用是 Builder 内部优化，提示与标记不进入 hash 与持久化。

## 6. 下一步（CCO-P5 起点）

- CCO-P5：按来源有效性复用 Memory 与 Hook（`lifecycle/kernel.py`、`ports/memory.py`、`builder.py`、`engine.py`；新增 `tests/harness/integration/test_context_refresh_policy.py`）。复用时应沿用本批的“先验证来源版本/有效期再携带”模式，不得把复用扩到未知/失权来源。
- CCO-P6：完整协议验收（来源版本 + wire 证据）与真实 Provider 缓存收益的授权后对照实验。
