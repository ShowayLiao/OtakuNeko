# CCO-P2 报告：Run 内接受事实时间线与投影

- 批次：CCO-P2（计划：`docs/superpowers/plans/2026-12-12-context-cache-optimization.md` §4）
- 决策记录：`docs/adr/ADR-0039-context-append-and-projection.md`
- 执行日期：2026-12-13
- 状态：完成（真实缓存收益 NOT RUN，见 §4）

## 1. 范围与结论

本批把“Run 内动态上下文事实”从“每次重新按 hook 顺序组装”改为“首次提交定位、后续按接受顺序追加”的时间线：

- Run 起始快照（以及任何没有已接受事实的 Builder 调用）保持原有布局算法，`CONTEXT_INPUT_HASH_POLICY_VERSION` 升为 `context-input-v7`。
- 首次提交时按既有 hook 顺序为每个动态事实（Memory、工具交换、ContextProvider/Contribution、Mailbox 等）分配位置；同一批提交内仍按全序键排序。
- 后续调用中，已接受事实保持原位置与原文本（仅内容版本变化时就地替换），新事实按接受顺序追加到各自注入点的动态尾部，不再跨事实重排。
- 非 `dynamic.append` 的新贡献在已存在时间线时 fail-closed（`ContractValidationError("accepted context timeline cannot re-insert source: ...")`）。
- `ContextSourceManifest` 新增 `accepted_facts` 与 `timeline_policy_version="append-timeline-v1"`；Runtime 通过 `model.started` 事件 Journal 事实时间线（超长时只写增量 + 累计计数），恢复时合并并根据 checkpoint 复核身份/来源/摘要，非法时间线 fail-closed。
- 静态指令、工具定义、历史槽位、压缩算法与消息渲染保持不变；本批不做跨批重排，不改变生产组装点（`_plan` 仍是唯一布局来源）。

实测结论（离线 Fake 模型）：同一 Run 的第二次快照中，已接受事实的位置与文本完全不变、新事实追加在对应动态尾部、控制块仍在尾部（probe 输出见 §3）。真实 provider 前缀缓存收益仍为 NOT RUN（需付费模型，计划中由 P3/P5 评测）。

## 2. 实现明细（file:line）

### 2.1 契约（`backend/src/harness_core/contracts/context.py`）

- `ContextBlock` 增加 `content_version: str | None = None`（806-840，`to_dict`/`from_dict` 906/924），用于标识渲染内容版本而不移动 `block_id`。
- `ContextAcceptedFact`（943-1005）：字段 `fact_id/source_kind/source_ref/semantic_type/trust/order/content/content_version/placement/injection_point/fact_sequence`；`identity` 属性 = `(source_kind, source_ref, fact_id)`；`from_block(block, generation=1)`、`to_block()`、`to_dict()/from_dict()`；同一身份版本递增时保持原位置。
- `ContextSourceManifest`（1018 起）新增 `accepted_facts: tuple[ContextAcceptedFact, ...] = ()` 与 `timeline_policy_version: str = ""`；校验（1062-1073）：有事实必须有策略版本、策略版本必须伴随事实；`to_dict()` 只在有事实时输出这两个字段（1102-1104），`from_dict()` 兼容旧 manifest（1129/1148）。
- `backend/src/harness_core/contracts/__init__.py`：导出 `ContextAcceptedFact`。

### 2.2 Builder（`backend/src/harness_core/context/builder.py`）

- 版本常量（65-66）：`CONTEXT_INPUT_HASH_POLICY_VERSION = "context-input-v7"`、`CONTEXT_TIMELINE_POLICY_VERSION = "append-timeline-v1"`。
- `_plan`（789 起）：已有布局逻辑；`ordered_sequence`（957-1015）按 `(injection_point, order, source_id)` 生成，首次提交与同批事实仍用它排序；`_assemble`（562 起）在有 `accepted_facts` 时写入 `timeline_policy_version`（625/658），hash 输入使用 v7 策略（见 `_snapshot_hash`/`hash_inputs` 调用）。
- `_apply_timeline_policy`（1532 起，唯一新增组装步骤）：
  - 在既有布局（`ordered_sequence`）与压缩之后执行，保证成本估算、裁剪、配对校验不因时间线变化；
  - 已接受事实与当前投影按身份配对：内容未变且未移动 → 保持原 `block_id/content/position`；内容变化 → 原位置替换并递增 `content_version`；
  - 当前投影中未配对的新事实 → 收集后按首次出现顺序追加到对应注入点的动态尾部（工具交换保留为连续组）；
  - 已接受但当前投影缺失的事实 → 保留（时间线不被移除）；
  - 重复投递折叠为同一事实；同文本不同来源保持独立；运行期非 `dynamic.append` 新贡献 → `ContractValidationError`；
  - 返回重建后的 `blocks` 与 `accepted_facts` 输出（1415-1421 调用点），并复用 `_validate_tool_pairing`（1731）做配对复验。
- 控制块/通知等半静态块不进入事实时间线，仍以 `track`/基线逻辑处理（见引擎）。

### 2.3 Runtime（`backend/src/harness_core/runtime/engine.py`）

- `_RunSession`（449-457）新增 `baseline_context_version`、`baseline_instruction_fingerprint`、`accepted_context_facts: tuple[ContextAcceptedFact, ...] = ()`。
- 构建调用（6255-6265）：把 `session.accepted_context_facts` 作为 `accepted_facts=` 传给 Builder；首次调用为空。
- 提交边界（6338-6360）：`prior_accepted_facts = session.accepted_context_facts`，仅当 `snapshot.source_versions.accepted_facts` 改变时写回会话；时间线不会因 Summary/Review 等旁路 Builder 被重置。
- Journal 编码（7019-7061，hybrid）：`_journal_context_versions(manifest, previous)` 先尝试完整 `ContextSourceManifest.to_dict()`；完整 payload 在 `MAX_EVENT_PAYLOAD_BYTES - 1024`（31744 字节）以内时直接写 `accepted_facts`（短时间线保持既有事件 shape，17 处既有读者无需改动）；超过上限才写 `accepted_fact_delta` + `accepted_fact_count`（若已接受前缀被改写则回退写全量，使恢复校验能看到非法历史）。恢复侧 `_merge_journal_source_versions` 两种 shape 都接受，delta 合并后校验数量。
- 恢复（7140-7252）：`_stored_accepted_facts(events)` 按事件顺序合并 delta；`_restore_context_baseline` 恢复 `session.accepted_context_facts`，校验事实身份/来源/摘要前缀、数量与 `baseline_context_version`/`timeline_policy_version`；非法时间线抛 `RecoveryError`/`ContractValidationError`。
- 静态/半静态基线（7063 起）继续只在主调用 track，`instruction_fingerprint` 与 `baseline_version` 用于恢复比对；`build_arguments` 未注入时间线参数，子类 Builder 覆盖路径保持不变。

### 2.4 测试

- 新增 `backend/tests/harness/integration/test_context_append_timeline.py`（10 个用例）：
  `test_first_commit_covers_all_eight_injection_points`、
  `test_second_commit_keeps_positions_and_appends_new_facts`、
  `test_changed_content_updates_in_place_without_moving`、
  `test_same_text_from_different_sources_stays_distinct`、
  `test_duplicate_delivery_of_one_source_is_one_fact`、
  `test_new_fact_with_non_append_rule_is_rejected_after_first_commit`、
  `test_tool_exchange_group_appends_as_one_contiguous_unit`、
  `test_late_low_order_hook_cannot_cross_accepted_high_order_hook`、
  `test_manifest_round_trip_preserves_timeline`、
  `test_run_start_snapshot_carries_no_timeline`。
- 适配 `backend/tests/harness/integration/test_core_v3_cache_and_usage.py`：`model.started` 在长时间线时记录增量 + 计数，重放增量与完整 manifest 一致；并新增 `test_long_timeline_journals_append_delta_and_merges_on_recovery`（临时压低 `MAX_EVENT_PAYLOAD_BYTES` 触发增量分支，验证完整 manifest / delta / 恢复合并三条路径），因既有长时间线用例只有 1 条事实、走完整 manifest 短路径。

## 3. 验收结果

命令均以 `backend/` 为工作目录、使用 locked uv 环境。

| 检查 | 命令 | 结果 |
| --- | --- | --- |
| 定向测试（计划 §4 六个文件） | `uv run --locked python -m pytest tests/harness/integration/test_context_append_timeline.py tests/harness/lifecycle/test_context_contributor.py tests/harness/contracts/test_context_management_v1.py tests/harness/acceptance/test_core_v2_reasoning_context.py tests/harness/contracts/test_batch08_snapshot.py tests/harness/integration/test_provider_continuation_journal.py -q -p no:cacheprovider` | PASS：105 passed |
| 新增时间线用例 | 同上文件单独执行 | PASS：10 passed |
| integration 全目录 | `uv run --locked python -m pytest tests/harness/integration -q -p no:cacheprovider` | PASS：540 passed, 2 skipped（2 个 live 模型用例按开关跳过） |
| Ruff lint | `uv run --locked python -m ruff check src benchmark tests/harness` | PASS：All checks passed |
| Ruff format | `uv run --locked python -m ruff format --check src benchmark tests/harness` | PASS：648 files already formatted |
| mypy（全 src） | `uv run --locked python -m mypy src` | 22 errors / 8 files，均在既有业务包（`otakuneko_infrastructure/archive_index.py` 等），与 P1 基线相同；harness 门禁范围见下 |
| 离线时间线 probe | `uv run --locked python .artifacts/p2_probe.py`（临时探针，不入库） | 见下方证据 |
| 统一门禁 | `uv run --locked python scripts/check.py --batch CCO-P2` | PASS（overall PASS）：required files / ruff check / format / mypy / pytest（2031 passed, 4 skipped）/ required tests / build wheel / wheel excludes business packages / isolated venv / offline install / repo-outside import 全部 PASS（exit 0） |

probe 证据（同一 Run 连续两次提交，Memory/工具/Provider 各一）：

```text
call1 facts: [('tool_result','inv1'), ('context_provider','f1'), ('memory','m1')]
call2 facts: [('tool_result','inv1'), ('context_provider','f1'), ('memory','m1'), ('tool_result','inv2'), ('memory','m2')]
call2 msgs : instruction, user_input, inv1, f1, m1, inv2, m2, runtime_control(tail)
changed facts: [('tool_result','inv1'), ('context_provider','f1'), ('memory','m1')]  # 文本与位置均未变
```

## 4. NOT RUN 与已知限制

- 真实 provider 前缀缓存收益（缓存命中率、成本、TTFT）NOT RUN：本批用离线 Fake 模型验证确定性时间线，付费/真实 provider 评测归 P5/P6（计划约束）。
- 跨批（多 Run 之间）不排序；同一 Run 的事件时间线不落 Context DB，恢复依赖 Journal 增量与既有 checkpoint 机制（ADR-0039 决策 7）。
- `SUPERSEDE`/`REMOVE` 生命周期语义仍不参与时间线（ADR-0039 决策 9 保留为后续工作）。
- 时间线只覆盖动态投影块；静态指令/工具定义/历史槽位/压缩投影算法未变，超长历史的行为与 P1 基线一致。
- 既有 `mypy src` 业务包错误与本批无关（P1 报告同样记录为基线与 NOT RUN 边界）。

## 5. 修改文件清单

- `backend/src/harness_core/contracts/context.py`：`ContextAcceptedFact`、`ContextBlock.content_version`、manifest 字段与校验/序列化。
- `backend/src/harness_core/contracts/__init__.py`：导出 `ContextAcceptedFact`。
- `backend/src/harness_core/context/builder.py`：v7/timeline 常量、`_apply_timeline_policy`、`_plan`/hash/配对集成。
- `backend/src/harness_core/runtime/engine.py`：会话时间线状态、构建参数、Journal 增量与恢复校验。
- `backend/tests/harness/integration/test_context_append_timeline.py`（新增，10 tests）。
- `backend/tests/harness/integration/test_core_v3_cache_and_usage.py`：delta journal 断言适配。
- `backend/scripts/batches.json`：追加 CCO-P2 批次门禁条目（累积式 `_target_batches`）。
- `docs/adr/ADR-0039-context-append-and-projection.md`（新增）。
- `docs/contracts/context-management-v1.md`：§6/§9/§10/§13.1/§14 CCO-P2 修订。
- `CONTRACTS.md`：§7.12/§8.4 CCO-P2 修订。
- `ARCHITECTURE.md`：§六 Run 内接受事实时间线段落。
- `docs/reports/Context-Cache-Optimization-CCO-P2.md`（本文件）。

说明：引擎/Builder/契约文件在本批之前已有 Ctx-P4..P7 的未提交工作（工作树整体未提交），本清单只列本批语义变更；`docs/contracts/context-management-v1.md` 在 P2 前为未跟踪文件，本次在原有内容上追加修订。

## 6. 下一步（CCO-P3 起点）

- P3 把 cache-v3 的批内输入序列确定性评测落盘：使用 P2 时间线后，`dataset.json`/`suite.json` 中的固定轨迹应在连续两轮运行中逐字节一致（含 `accepted_facts` 增量与 `context-input-v7` 指纹）。
- 在 cache-v2/v3 基线上记录 P2 后的 `calls.jsonl` 摘要（stage、call_kind、prefix 诊断、accepted_fact 数量），作为 P4 消息投影与 P5 工具渲染的前置证据。
- 真实缓存收益仍须在 P5/P6 用同一固定轨迹做对照（命中率、TTFT、成本），不得以离线指标替代。
