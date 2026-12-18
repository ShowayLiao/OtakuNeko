# Context Cache Optimization CCO-P5 实施记录：按来源有效性复用 Memory 与 Hook

## 1. 范围与结论

本批对应计划 §7（CCO-P5）：重复读取不重复注入，失效内容不进入新请求；在来源提供可信有效性证明且作用域/查询/策略/预算兼容时跳过重取，纠正或撤销时删除无效投影并标记原因。

结论：Memory 读取复用与失效过滤已完成并接入 Runtime；Builder 下游沿用 P2 接受事实时间线（同身份新版本就地替换、不重复注入），Hook/贡献路径沿用既有 Kernel 过滤与 Reader/Contribution 互斥。本批未修改 Builder 与生命周期 Kernel 的运行语义（核对后确认既有行为满足协议，未制造无使用者的改动）。真实 Provider 用量、跨进程复用与真实 Memory Service 均 **NOT RUN**，离线测试只用 Fake Memory/Fake Contributor/脚本模型。

## 2. 实现明细（file:line）

### 2.1 Runtime Memory 读取复用（`backend/src/harness_core/runtime/engine.py`）

- 复用状态：`_RunSession.baseline_memory_versions: dict[str, int]`、`memory_reuse: _MemoryQueryReuse | None`、`memory_reuse_hits: int`（engine.py:467-470）。
- `_MemoryQueryReuse(query_digest, valid_until, result)`（engine.py:531）与 `_memory_query_digest(query)`（engine.py:539）：对 `MemoryQuery.to_dict()` 去掉仅作上限的 `token_budget` 后做 canonical JSON sha256，确保“同作用域、同策略、结果完整”才可比。
- `_memory_result_valid_until(result)`（engine.py:548）：结果为空或任一记录 `valid_until` 为空 → `None`（不可复用）；否则取所有记录 `valid_until` 的最小值。
- Memory 读取路径（`_call_model` 内，engine.py:6252-6332）：查询摘要一致、`reuse.result.truncated is False`、`reuse.valid_until > now` 时跳过 `MemoryReader.read`，写 warning `memory_query_reused` 并累加 `memory_reuse_hits`；否则查询，并在所有记录均带未到期 `valid_until` 时缓存结果。
- 每次调用过滤：`valid_until <= now` → `memory_source_expired`；`status is not MemoryStatus.ACTIVE` → 不注入；与 `baseline_memory_versions` 差集 → `memory_source_removed`；同 id 版本变化 → `memory_source_updated`；随后把过滤后的活动记录集合覆盖回 `memory`，`memory_candidates` 只含活动记录。失效内容因此不会进入 Builder/请求。
- 恢复边界：`_restore_context_baseline`（engine.py:7285）每次调用都会执行，复用状态不在此重置（resume 新建 session 字段为空），避免复用与移除检测被错误清空；复用本身不写 Journal、不改变 `accepted_facts` 前缀或恢复语义。

### 2.2 Builder / Kernel 核对结论

- `backend/src/harness_core/context/builder.py`：同身份事实版本变化按 P2 时间线就地替换（`_apply_timeline_policy`，builder.py:1837），Memory 与贡献/工具观察按来源身份区分，不做文本去重；无正文按文本合并逻辑，本批无需改动。
- `backend/src/harness_core/lifecycle/kernel.py`：`contribute_context` 已按 `expires_at` 过滤并对同 ref 冲突 fail-closed，贡献者与独立 Reader 路径由 Runtime 互斥选择；既有过滤足以满足“发送前失权内容零泄漏”，本批未改其语义。

### 2.3 测试

新增 `backend/tests/harness/integration/test_context_refresh_policy.py`（9 个测试）：

- `test_memory_read_is_reused_when_the_source_proves_validity`（:112）：`valid_until` 在将来时两次调用只读一次，memory 块位置不变，warning `memory_query_reused`。
- `test_memory_is_reread_when_the_source_provides_no_validity_proof`（:138）：无 `valid_until` 时必须重读。
- `test_memory_version_change_updates_in_place_and_reports_the_reason`（:151）：版本变化重读、同一位置更新为纠正内容并写 `memory_source_updated`（遵循既有 P2 契约）。
- `test_same_text_from_different_memory_sources_is_not_deduplicated`（:185）与 `test_identical_tool_results_from_distinct_invocations_are_not_deduplicated`（:202）：同文本不同来源/不同工具调用不按文本去重。
- `test_reader_and_contributor_paths_remain_mutually_exclusive`（:247）：有注册贡献者时不读独立 Reader（memory 读取 0 次）。
- `test_removed_memory_source_is_absent_from_the_next_request`（:278）：第二次查询为空时从投影移除并写 `memory_source_removed`。
- `test_expired_memory_is_dropped_before_any_request`（:298）：到期记录不注入并写 `memory_source_expired`。
- `test_removed_fragment_is_not_retained_by_a_carried_collapse`（:314）：合成上一 Snapshot 中携带 Collapse 覆盖了已撤销 Fragment 时，P4 携带的引用过滤会丢弃失权 ref，渲染与原始索引均不泄漏。

## 3. 验收与验证

| 项 | 命令 | 结果 |
| --- | --- | --- |
| 新增刷新策略测试 | `uv run --locked python -m pytest tests/harness/integration/test_context_refresh_policy.py -q --basetemp .artifacts/pytest-tmp` | PASS（9 passed） |
| 计划定向测试集 | `uv run --locked python -m pytest tests/harness/integration/test_context_refresh_policy.py tests/harness/security/test_p5_context_contribution.py tests/harness/security/test_context_revocation.py tests/harness/integration/test_hcr010_memory_provenance.py -q --basetemp .artifacts/pytest-tmp` | PASS（30 passed） |
| Ruff check（本批文件） | `uv run --locked python -m ruff check src/harness_core/runtime/engine.py tests/harness/integration/test_context_refresh_policy.py` | PASS |
| Ruff format（本批文件） | `uv run --locked python -m ruff format --check src/harness_core/runtime/engine.py tests/harness/integration/test_context_refresh_policy.py` | PASS |
| Mypy（本批模块） | `uv run --locked python -m mypy src/harness_core/runtime/engine.py src/harness_core/context/builder.py src/harness_core/lifecycle/kernel.py` | PASS（Success: no issues found in 3 source files） |
| 统一门禁 | `uv run --locked python scripts/check.py --batch CCO-P5` | PASS（2026-12-13；required files、Ruff check、Ruff format、mypy、pytest、required tests、wheel 构建/隔离 venv/安装/import 全部 PASS；`2194 passed, 4 skipped, 1 warning in 228.89s`；`overall: PASS`） |

验收映射：重复接受与失权内容发送均为零（复用结果仍逐条过滤到期/非 ACTIVE，失权来源删除后不再注入；过期记录在构造 Request 之前被剔除）。查询量、重复输入估算与位置变化分别计数（`memory_reuse_hits`/warning 与测试断言），**不把减少读取次数折算为 Provider 缓存命中收益**。

## 4. NOT RUN 与已知限制

- 真实 MemoryReader、真实 Provider usage/缓存命中、真实 Hook 网络/外部副作用：NOT RUN（离线仅 Fake）。
- 跨 Run 的 Memory 复用：未实现，跨 Run 仍由当前授权重新读取；本批复用只存在同一 Run 进程内会话状态。
- 复用判定依赖来源提供的 `valid_until` 证据：来源不提供时始终重读（符合“缺少可靠版本或失效信号时继续查询”）；不读取 Memory Service 内部存储，不推断授权。
- 权限收缩与恢复不重复接受：由既有发送前过滤、来源清单与 Journal 前缀校验保证（本批未削弱），跨进程恢复仍以既有 CCO-P2/P3 语义为准，未新增专项重启测试。

## 5. 修改文件清单

- `backend/src/harness_core/runtime/engine.py`：新增复用状态/助手函数、Memory 读取复用与到期/删除/更新过滤（不新增事件或持久化字段）。
- `backend/tests/harness/integration/test_context_refresh_policy.py`：新增 9 个测试。
- `docs/adr/ADR-0044-memory-source-validity-reuse.md`：新增（ADR-0043 已被并行 WEB 会话占用）。
- `docs/contracts/context-management-v1.md`：§9、§13.1、§14 增补来源有效性复用与恢复边界。
- `CONTRACTS.md`：§7.12 新增 bullet，§8.4 新增 2026-12-13 修订条目。
- `ARCHITECTURE.md` §六：CCO-P4 段后追加 CCO-P5 段。
- `backend/scripts/batches.json`：新增 CCO-P5 条目（required files/tests）。
- 本报告；计划文档复选框状态未改动（沿用前几批约定，以报告判定完成）。

## 6. CCO-P6 下一步

P6 为 Adapter 核验与固定轨迹对照：核对 `harness_adapters/model/chat_completions.py` 的 `_payload`/`_request_evidence`/`_merge_leading_system_messages`，在 `benchmark/reporting/call_records.py`、`benchmark/context_runner.py`、`tests/harness/integration/test_cache_prefix_serialization.py`、`tests/harness/benchmark/test_cache_v3_trajectory.py` 汇总三层证据（逻辑组件/最终渲染分段/供应商 usage），新增 `benchmarks/cache-v3/gate.json`，并完成固定轨迹 A/A、A/B、门禁反例与回退检查。真实 Provider 付费运行仍属 NOT RUN，只做离线合成请求与既有 wire 捕获。
