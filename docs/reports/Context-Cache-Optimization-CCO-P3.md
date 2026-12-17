# CCO-P3 报告：跨 Run 复用 Session 历史投影

- 批次：CCO-P3（计划：`docs/superpowers/plans/2026-12-12-context-cache-optimization.md` §5）
- 决策记录：`docs/adr/ADR-0041-session-history-projection-reuse.md`
- 执行日期：2026-12-13
- 状态：实现与文档完成（真实缓存收益与真实跨进程恢复 NOT RUN，见 §4）；统一门禁 **PASS**（`--batch CCO-P3`，11 项全 PASS，pytest 2060 passed / 4 skipped，见 §3 末行）

## 1. 范围与结论

本批把“同一 Session 的历史派生投影”从“每个新 Run 全量重算”改为“版本化保存、兼容时复用、变化时重建”：

- 应用层把按序提交的 Session 历史投影为 `SessionHistoryProjection`：`baseline_version` 绑定 Session、准入授权摘要与投影策略版本，`projection_version` 只在派生结果实际变化时递增，`journal_cursor` 记录已派生覆盖的已提交 entry 数，完整 `session_history_version` 仅作审计摘要。
- 投影只保存 entry 引用、来源版本、内容摘要与表示方式，以及 served/retained/excluded 范围与摘要引用，不保存正文；原始事实仍只存在于 Transcript。
- 同 Session 的新 Run 加载已提交投影，仅在作用域相同、覆盖区间按序逐项匹配、摘要与策略兼容时复用：固定已压缩区间不再重新派生，只追加新 entry；授权、策略、摘要版本、顺序或区间内容任一变化即废弃旧基线并从当前仍授权的原始事实重建。
- `ContextSourceManifest` 新增可选 `history_projection`；Builder 只在同时提交来源清单时接受并校验 served refs，`context-input-v8` 把投影身份纳入 hash，`build_metadata["history_projection"]` 只记录版本统计。
- Runtime 在 `run`/`resume` 入口校验投影与逻辑历史；Profile 裁剪导致派生历史 refs 不一致时丢弃投影并写 `history_projection_trimmed`（受控降级，不发送未服务内容）；`model.started` 只记录压缩后的版本绑定，恢复不重放工具或摘要调用。
- Session owner 仅发布成功 Run 的最后一个已提交 Snapshot 中的投影，写入以 `expected_version` CAS 防止迟到写覆盖新版；SQLite schema v14 新增 `transcript_history_projections` 派生存储，InMemory 只承诺进程内行为。

实测结论（离线 Fake 模型）：同一 Session 的第二个 Run 复用已提交 baseline，`change_reason` 为 `append`，只新增新 entry 的 RAW 投影；`no_change` 时不递增版本；授权变化只重建 baseline、不改写既有 entry 引用；迟到写被拒绝。已知本地验证事实（由 Lead 提供，本报告未重跑重型门禁）：新增 `tests/harness/integration/test_session_projection_reuse.py` 为 6 passed。真实 Provider 缓存收益仍为 NOT RUN。

## 2. 实现明细（file:line）

### 2.1 契约（`backend/src/harness_core/contracts/context.py`）

- 版本常量（1023-1025）：`SESSION_HISTORY_BASELINE_VERSION="session-history-baseline-v1"`、`SESSION_HISTORY_PROJECTION_POLICY_VERSION="session-history-projection-v1"`、`_MAX_SESSION_HISTORY_ENTRIES=4096`。
- `SessionHistoryRepresentation`（1028-1033）：`SUMMARY`/`RAW`/`EXCLUDED`。
- `SessionHistoryEntryProjection`（1036-1100）：字段 `entry_ref/source_kind/source_version/content_digest/representation/schema_version`；只允许 `SourceKind.SESSION_HISTORY`，`source_version` 非空、`content_digest` 为合法摘要。
- `SessionHistoryProjection`（1103-1126）：`baseline_version`、`policy_version`、`projection_version`、`journal_cursor`、`session_history_version`、`entries`、`served_refs`、`retained_refs`、`excluded_refs`、`summary_version/summary_ref/summary_digest`、`change_reason`。`__post_init__`（1128-1192）校验版本/摘要、“served/retained/excluded 必须是有序且唯一的历史引用”、“summary 三字段必须同时出现”；`with_entries()`（1194-1203）返回去掉 entry 明细的版本绑定；`to_dict()`（1205-1227）仅在存在摘要时输出 `summary_*`，`from_dict()`（1230-1269）兼容缺省字段。
- `_validate_served_history_refs`（1272-1294）与 `validate_session_history_projection`（1297-1318）：校验 served refs 唯一、属于 Session 派生来源、保持提交顺序、且未遗漏 retained entry；与传入逻辑历史消息逐项比对，失败抛 `ContractValidationError("served history messages do not match the session history projection")`。
- `ContextSourceManifest.history_projection`（1340）：可选；校验（1379-1387）要求类型为 `SessionHistoryProjection` 且 `policy_version` 为当前策略；`to_dict`（1419-1420）仅在存在时序列化，`from_dict`（1426）兼容旧清单。

### 2.2 Builder（`backend/src/harness_core/context/builder.py`）

- 版本常量（67-68）：`CONTEXT_INPUT_HASH_POLICY_VERSION="context-input-v8"`、`CONTEXT_TIMELINE_POLICY_VERSION="append-timeline-v1"`。
- `_history_projection_metadata`（71-82）：只输出 `baseline_version/policy_version/projection_version/change_reason/journal_cursor/served_entries/retained_entries/excluded_entries/summary_version`，不含 entry 列表。
- `build(... history_projection=...)`（409）透传到 `_assemble`（582，`history_projection` 参数在 605）；有投影时必须同时提交来源清单（609-613，`ContractValidationError("history_projection requires the committed source manifest")`），且类型必须正确（614-616）。
- `_assemble` 把采用的实际投影写回最终清单（651-662，未显式传参时使用 `source_versions.history_projection`），并把 metadata 写入 `build_metadata["history_projection"]`（687-696）；`hash_inputs`（1636-1662）在存在来源清单时纳入其序列化结果，`context-input-v8` 因而绑定投影身份。
- 未携带投影的 Builder 调用（摘要/Review 等旁路）不改变既有布局、预算与 hash 字节形状。

### 2.3 Runtime（`backend/src/harness_core/runtime/engine.py`）

- 导入并调用 `validate_session_history_projection`（97）；`_RunSession.history_projection` 字段（429）。
- `run` 入口参数与校验（998、1007-1008）：先校验投影与逻辑历史一致，再执行既有 `validate_history_projection`；不匹配抛 `ContractValidationError`（fail-closed），不静默降级。`resume` 同样（2118、2153-2154）。Task/Child 仍不接受历史或摘要。
- `_derived_history_refs`（569-576）按序提取 `SESSION_HISTORY`/`SESSION_SUMMARY`/`SESSION_INDEX` 引用；构建时若与 `served_refs` 不一致（Profile 裁剪历史窗口）则丢弃投影并追加 warning `history_projection_trimmed`（6286-6305），即降级重建而非 fail。
- `_source_manifest`（6984-7064）把采用投影写入清单 `history_projection`（6993、7061-7063）；`session_history_version` 仍是对实际 history 的全文审计摘要。
- `_journal_context_versions`（7067-7103）：`model.started` 的 `context_source_versions.history_projection` 写 `with_entries()` 压缩版本绑定（7084-7090），不写 entry/served 明细；完整明细只在已提交 Snapshot 清单中。
- 恢复 `_restore_context_baseline`（7194-7313）用 Journal 版本绑定合并 accepted-fact 增量后由 `ContextSourceManifest.from_dict` 重建清单（7223-7225），校验摘要重基线只允许在压缩完成且逻辑历史已一致时发生（7286-7309）；`_merge_journal_source_versions`（7106-7122）负责增量合并与数量核对。恢复不重放工具/摘要调用，也不尝试从版本绑定还原 entry 明细。

### 2.4 应用层投影与发布（`backend/src/harness_application/sessions/`）

- `context_projection.py`：`SessionProjection` 增加 `history_projection` 与 `base_projection_version`（42-47）。`project()`（73-164）校验摘要状态后按当前授权 entry 计算 `served_refs`（138-143），调用 `_history_projection` 并加载已存投影（144-157），把已存 `projection_version` 作为 `base_projection_version` 交给发布方（163）。`_history_projection`（166-246）：`baseline_version = digest_json({schema: session-history-baseline-v1, session_id, authorization_version, policy_version})`（184-191）；被摘要覆盖的 entry 不逐条建投影，只记录 served raw entries（196-206）；`session_history_version` 为全 entry 审计摘要（207-216）；`change_reason` 由 `_projection_change` 计算（221-229）；`journal_cursor` 为已覆盖 entry 数（237）。`_projection_change`（249-295）判定 `initial`/`projection_version`/`policy_change`/`authorization_change`/`summary_change`/`order_change`/`branch_change`/`content_change`/`no_change`/`append`/`retained_change`，`no_change` 保持版本不变。
- `service.py`：`_project_history`（2996-3040）——Task 返回空投影（3003-3004），delegated 且无 `session:read` 直接透传历史、不投影（3005-3010），其余按 `history` 中 `SESSION_HISTORY` refs 从 Transcript 取授权 entry（3011-3019），`authorization_version` 覆盖 tenant/principal/roles/scopes/授权主体/委托/Profile 版本/policy/来源 allowlist/run_kind（3020-3034）。Run（2767、2775）与 Resume（2822）把投影交给 Runtime；成功后 `_publish_history_projection`（2931-2964）取最后一个 Snapshot 清单中的 adopted 投影（2946-2952），以 `expected_version=base_projection_version` 写 Transcript（2954-2958）；`TranscriptConflict` 只记 warning “session history projection superseded”（2959-2964），不回滚已成功 Run。
- `transcript.py`：Port 增加 `load_history_projection`（625）、`save_history_projection(expected_version)`（627-633）与 async 变体（667-673）；InMemory 实现（690、1255-1284、753-764）校验类型、Session 存在、expected-version 与版本单调，幂等写入返回当前值；Session 删除时同步清理（870）。
- `sqlite_transcript.py`：`_SCHEMA_VERSION=14`，迁移新增 `transcript_history_projections(session_id PK REFERENCES application_sessions ON DELETE CASCADE, session_history_version, projection_version CHECK>0, payload, updated_at)`（397-408）；`load_history_projection`（1297-1307）反序列化 payload；`save_history_projection`（1308-1364）在 `BEGIN IMMEDIATE` 内做 owner 检查与 expected-version CAS，迟到/旧版本写抛 `TranscriptConflict`，否则 UPSERT；async 版经 store 线程执行（1366-1379）。

### 2.5 测试

新增 `backend/tests/harness/integration/test_session_projection_reuse.py`（6 个用例）：

- `test_service_publishes_initial_projection_then_reuses_the_baseline`：首 Run 发布 `initial`（v1、cursor 0、无 entry），第二个 Run 复用 baseline 得到 `append`（v2、cursor 2、2 条 RAW entry）；journal 只带压缩版本绑定。
- `test_unchanged_projection_keeps_its_version`：无变化时 `no_change`，版本与 baseline 不变。
- `test_authorization_change_forces_a_rebuild_without_rewriting_entries`：授权变化触发 `authorization_change`，baseline 版本更新、entry 顺序不变。
- `test_stale_projection_write_is_rejected`：不同 `session_history_version` 的迟到/旧版本写入均抛 `TranscriptConflict`。
- `test_summary_transition_marks_covered_entries_as_summarized`：摘要完成后 `summary_change`，被覆盖 entry 退出 served raw 序列，未覆盖 entry 保持 RAW。
- `test_builder_manifest_and_hash_bind_the_projection_identity`：Builder 清单/`build_metadata` 绑定投影身份，清单往返保留投影。

## 3. 验收结果

命令均以 `backend/` 为工作目录、使用 locked uv 环境；下表结果为本次实际复验（`backend/.venv\Scripts\python.exe`，HEAD `bde3333`，工作树含在途改动）。因本机存在历史遗留的 ACL 损坏临时目录 `backend/pytest-of-<USER>`，手动 pytest 统一 `-p no:cacheprovider --basetemp=backend/.artifacts/pytest-tmp*`；统一门禁自身使用 `.artifacts` 下 basetemp，不受影响。

| 检查 | 命令 | 结果 |
| --- | --- | --- |
| 新增历史投影用例 | `uv run --locked python -m pytest tests/harness/integration/test_session_projection_reuse.py -q -p no:cacheprovider --basetemp=.artifacts/pytest-tmp-cco3c` | PASS：6 passed（exit 0） |
| 定向测试（计划 §5 四个文件） | `uv run --locked python -m pytest tests/harness/integration/test_session_projection_reuse.py tests/harness/acceptance/test_core_v3_compaction_recovery.py tests/harness/security/test_context_compaction_retrieval.py tests/harness/security/test_context_revocation.py -q -p no:cacheprovider --basetemp=.artifacts/pytest-tmp-cco3b` | PASS：20 passed（exit 0） |
| 相关回归（含 SQLite transcript 持久化） | `uv run --locked python -m pytest tests/harness/integration/test_session_projection_reuse.py tests/harness/integration/test_core_v2_inflight_restart.py tests/harness/integration/test_transcript_reference_persistence.py -q -p no:cacheprovider --basetemp=.artifacts/pytest-tmp-cco3` | PASS：15 passed（exit 0） |
| Ruff lint | `uv run --locked python -m ruff check src benchmark tests/harness` | PASS：All checks passed（exit 0） |
| mypy（全 src） | `uv run --locked python -m mypy src` | 22 errors / 8 files，全部在既有业务包 `otakuneko_infrastructure/`、`otakuneko_services/`，与 CCO-P2 基线相同，不在 Harness 门禁范围（exit 1）；门禁范围 `uv run --locked python -m mypy src/harness_core src/harness_adapters src/harness_application src/harness_host` PASS：Success，196 source files |
| 全量 harness 回归（并行 web-retrieval 改动单列） | `uv run --locked python -m pytest tests/harness -q -p no:cacheprovider` | 由统一门禁的 pytest 步骤覆盖且 PASS（见下行）；WEB-P0 改动单列为 `docs/reports/Web-Retrieval-WEB-P0.md` |
| Ruff format 检查 | `uv run --locked python -m ruff format --check src benchmark tests/harness` | PASS：652 files already formatted（exit 0） |
| 统一门禁 | `uv run --locked python scripts/check.py --batch CCO-P3` | **PASS（exit 0）**：11 项全 PASS（required files / ruff check / ruff format --check / mypy / pytest / required tests executed / build wheel / wheel 排除业务包 / 隔离 venv / 无索引安装 / 仓库外 import）；pytest 全量 `2060 passed, 4 skipped in 225.48s`；JUnit `backend/.artifacts/junit/CCO-P3.xml`。首跑曾因并行 WEB-P0 在途改动（`web_retrieval_run_options`/`web_source_reference` 进入 `CONTRACT_TYPES` 而 fixture 未登记）导致 pytest 7 failed，WEB-P0 以“自有版本串不进入数值版本目录”修正后本门禁复跑通过，与 CCO-P3 代码无关 |
| 真实跨进程恢复 / SQLite 关闭重开 | 未新增专项用例 | NOT RUN：InMemory 实现只验进程内；SQLite v14 读写路径由 migration/transcript 回归与门禁间接覆盖，但“关闭连接后重开读取投影”的专项断言未落地 |

## 4. NOT RUN 与已知限制

- 真实 Provider 缓存收益（命中率、TTFT、成本）NOT RUN：本批只验证离线派生复用与版本一致性，付费对照归 P5/P6。
- 真实跨进程恢复与 SQLite 关闭重开 NOT RUN：InMemory 实现只验证进程内行为；SQLite v14 的 `load/save_history_projection` 读写路径由 transcript 迁移/持久化回归与统一门禁间接覆盖，但“关闭连接后重开读取投影”没有专项断言，本批不声称已验证。
- 计划 §5 列出的 `backend/src/harness_core/context/index.py` 与 `backend/src/harness_application/sessions/history_reader.py` 本批无语义改动：原文索引与确定性压缩是既有 Ctx-P5 机制，逻辑历史取自已授权 `history` 的 `SESSION_HISTORY` 引用 + Transcript，未新增独立 reader。改动清单以 §5 为准。
- 表示方式现状：当前投影只为 served entry 产出 `RAW`，被摘要覆盖区间通过 `summary_ref`/`summary_digest` 表达，不逐条写 `SUMMARY`/`EXCLUDED` entry；`EXCLUDED` 枚举暂无可达生产路径。这与计划“逐项记录表示方式、排除与保留范围”的措辞存在差异：范围由 served/retained/excluded 三组 refs 记录，逐条表示方式目前只对原文生效。
- 跨租户相同内容与无 Session 的 Task：实现上 Task 返回空投影（`service.py` 3003-3004）、跨租户由 `authorization_version` 纳入 `baseline_version` 隔离，但本批新增测试未包含这两个专项用例，属待补测试而非已知缺陷。
- 预算裁剪不固化：Profile 裁剪派生历史时 Runtime 丢弃投影并降级为完整重建（`history_projection_trimmed`），不把上次临时排除写成持久投影。
- 工作树整体仍未提交，本报告只描述本批语义变更，不代表已完成 commit。

## 5. 修改文件清单

- `backend/src/harness_core/contracts/context.py`：`SessionHistoryRepresentation`/`SessionHistoryEntryProjection`/`SessionHistoryProjection`、served refs 校验、`ContextSourceManifest.history_projection`。
- `backend/src/harness_core/context/builder.py`：`context-input-v8`、投影 metadata、`build`/`_assemble` 校验与 hash 绑定。
- `backend/src/harness_core/runtime/engine.py`：会话投影字段、run/resume 入口校验、裁剪降级、清单/Journal 压缩版本绑定与恢复。
- `backend/src/harness_application/sessions/context_projection.py`：投影器、版本分层与变更原因判定。
- `backend/src/harness_application/sessions/service.py`：逻辑历史投影与应用、成功 Run 后的 expected-version 发布与冲突降级。
- `backend/src/harness_application/sessions/transcript.py`：Port 与 InMemory 的投影读写、版本 CAS、Session 级清理。
- `backend/src/harness_application/sessions/sqlite_transcript.py`：schema v14 `transcript_history_projections`、CAS 写入与读取。
- `backend/tests/harness/integration/test_session_projection_reuse.py`（新增，6 tests）。
- `backend/scripts/batches.json`：CCO-P3 门禁条目（`required_files` 含本 ADR 与本报告）。
- `docs/adr/ADR-0041-session-history-projection-reuse.md`（新增）。
- `docs/contracts/context-management-v1.md`：§9/§10/§13.1/§14 CCO-P3 修订。
- `CONTRACTS.md`：§7.12/§8.4 CCO-P3 修订。
- `ARCHITECTURE.md`：§六 跨 Run 历史投影复用段落。
- `docs/reports/Context-Cache-Optimization-CCO-P3.md`（本文件）。

说明：工作树中引擎/Builder/契约/应用层文件在本批之前已有 Ctx-P4..P7 与 CCO-P2 的未提交工作，本清单只列本批语义变更；`docs/contracts/context-management-v1.md` 保持追加修订，未重排既有内容。

## 6. 下一步（CCO-P4 起点）

- P4（减少无收益的历史重写）：在 P3 复用元数据之上按预算比较压缩前后开销，未变化区间不重复运行 L1–L3，只处理新增尾部，并分列既有区间改写次数与复用次数。
- P5（按来源有效性复用 Memory 和 Hook）：相同来源/版本/内容不重复注入，失效内容不进入新请求；复用不改变已发送前缀的位置与顺序。
- P6（协议与综合验收）：对比逻辑组件、渲染分段与真实 usage，运行 A/A 与 A/B 对照；真实 Provider 缓存收益与成本结论在 P6 汇总，P3 保存的固定 Session 轨迹作为对照输入。
- 补测跨租户相同内容、无 Session Task 与 SQLite 关闭重开/并发旧版本写；排除路径接入后补齐 `SUMMARY`/`EXCLUDED` 逐条表示。
