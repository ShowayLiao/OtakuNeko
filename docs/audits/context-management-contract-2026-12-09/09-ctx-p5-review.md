# Ctx-P5 独立复核报告（L1 Snip / 类型化动作 / OriginalIndex / L3 Collapse / Search-Expand / 隐私）

- 复核人：独立验收者（ctx-reviewer），不看实现者结论，全部结论基于本人实测
- 基线：HEAD `bde3333` + 未提交 Ctx-P1–P5 改动（不 commit）
- 复核对象：`task-14`（已完成）及其报告 `docs/reports/Context-Management-Contract-Ctx-P5.md`
- 复核依据：契约 §11.2–§11.6、§12、§15、§19；ADR-0038 决策 9/12；plan §7；`CONTRACTS.md`；task-15 任务书 A–I
- 工作树状态：`git rev-parse --short HEAD` = `bde3333`；`git status --porcelain` = 42 行；无 commit
- 数据洁净：`git diff --exit-code -- backend/evals/harness/datasets backend/evals/harness/baselines` → `DATASET_DIFF_EXIT=0`
- 本审计只写本文件；探针全部位于 gitignored 的 `backend/.artifacts/audit-p5/`
- 独立探针：`probe_l1.py`（13/13 PASS）、`probe_l1b.py`（7/7 PASS）、`probe_l3_final.py`（26/26 PASS）、`probe_hash.py`、`report_example_check.py`、`gate-verify.log`

## 结论

**放行 Ctx-P5 验收（无阻塞项）。** 实现满足 task-15 A–I 的核心要求：L1 占位与 L3 折叠的身份/覆盖/索引语义正确；非溢出路径 hash 与字节形状未被本批改动；既有断言修改确有必要且未削弱原语义；context-v1 benchmark 11/11 运行全 PASS（含 C05b）；隐私与回读权限测试真实；独立门禁 11 阶段 PASS、`GATE_EXIT=0`。报告与文档存在若干**非阻塞**数字/行号/措辞偏差与两处登记缺口（N1–N8），不影响放行，建议在 P6 启动前顺手清理。

## A–I 逐项结论

| 项 | 结论 | 证据摘要 |
| --- | --- | --- |
| A 契约符合（L1/L3/L2/压力顺序） | PASS | L1 占位符保留 role/trust/source/tool_call_id/continuation_ref（`probe_l1.py` 13/13；`builder.py:1169-1220` `_recontent` 语义）；L3 单块 `SESSION_SUMMARY / SEMI_STATIC / SEMI_STATIC_BEFORE_HISTORY / RUN / SUPERSEDE`、`chain_depth=1`、覆盖 refs 与原文规模、失败回退不伪造正文（`probe_l3_final.py` 26/26）；L2 既有字符串语义保留、结构化动作追加（`test_context_management_v1_compaction.py`）；四态压力/升级顺序见 §19 事项 14 的 D1 解释，未改变 ADR-0032 边界 |
| B 零回归 | PASS（HEAD 逐字节对拍因上游已登记变更加不可行，改用等价证据） | 见下文 §B 专项 |
| C 索引正确性 | PASS | `ContextOriginalIndexEntry`/`Index` frozen、唯一性、roundtrip；snip `chain_depth=0`、collapse `chain_depth=1`；`coverage`/`original_refs` 覆盖真实原块；无“摘要套摘要”（L3 只对 pending 原文，不二次折叠）；探针核对 entry.refs 与输入 refs 一致 |
| D Search/Expand 回读与权限 | PASS（含 1 项 NOT RUN） | `test_context_compaction_retrieval.py`：snip original_ref 经 `SessionExpandAdapter`/`SessionService.expand_transcript_context` 回读并校验 `content_digest`；撤销后 `source_not_found`/None；缺 `session:read` 抛 `SessionAccessDenied`（search/expand 均拒绝）；**collapse 覆盖 refs 的端到端回读未单独测试**（NOT RUN，见 N6） |
| E 隐私 | PASS | 新增 `test_context_compaction_privacy.py`：canary 正文/长文不进 build_metadata/序列化 payload，payload_size 受限、entry 大小 ≤512；`build_metadata["compaction"]` 不进 hash（探针 + 测试）；公共事件/SSE 无新增原文 payload（事件白名单未改） |
| F 测试质量 | PASS（报告数字有偏差，N1） | 新测试非空转、断言精确（marker/长度/pairing/refs/chain_depth）；无新增 skip/xfail；本人复跑 4 个新测试文件 35 passed；报告 §7 第 2 行“64 passed（含 4 文件 35 tests）”自相矛盾（实测 35）；报告行数/行号多处偏差（N1） |
| G 独立门禁 | PASS | 本人自跑 `check.py --batch Ctx-P5`：11 阶段全 PASS，**1941 passed / 4 skipped / 198.55s，GATE_EXIT=0**（报告 197.17s 属耗时波动）；ruff 457 files / format 457 / mypy 191；wheel、venv、无 index 安装、import 全 PASS；日志 `backend/.artifacts/audit-p5/gate-verify.log` |
| H 工作树/数据洁净 | PASS | HEAD 无 commit；dataset/baselines `git diff` 为 0；`events/persistence/recovery` 无 diff（无 P6 越界）；改动清单与报告大体一致（N1 行号/计数偏差；报告少记 1 个既有测试文件改动，N5） |
| I 文档真实性 | PASS（有 N 项） | plan §7 7 个 `[x]` + 落地补记 :85；ADR-0038 末尾 Ctx-P5 补记 :73-77；`CONTRACTS.md` §8.4 2026-12-09 修订；契约 §19 行更新 + §19.1 Ctx-P5=完成 :873；batches 第 39 条格式/所需文件齐全；报告 file:line 大体正确但有多处小偏差（N1-N4） |

## B 专项：hash 零回归的正确证明路径

Lead 要求的“与 HEAD `bde3333` 在非溢出 `ContextBuildRequest` 上 snapshot_hash 逐字节一致”在本工作树**不可直接满足**：HEAD→工作树的 hash 变化由已登记的 P2（单一 `context-input-v6` 常量、`hash_inputs` 重写）与 P4（instruction 组件化拆块 + dynamic 控制块）引入，已分别登记在 05/07 报告。`probe_hash.py` 实测差异全部可归因于这两批：

1. HEAD 的 `instruction:batch02` 单块（含检索通知内联，95 chars）在 P4 后拆为 `instruction:base:sha256:e6052…`（22 chars）+ 独立 `control:retrieved_context_notice`（71 chars，dynamic 尾部）；
2. HEAD 旧 v2/v3/v4/v5 策略常量在 P2 后统一为 `context-input-v6`。

因此本审计改用以下**等价证据**判定 P5 零回归，全部成立：

- `hash_inputs`（`backend/src/harness_core/context/builder.py:1407-1433`）在 P5 diff 中无改动；payload 字段集合不变；`_hash_policy_version()` 仍恒返回 `context-input-v6`；
- 非溢出快照：`probe_l3_final.py` 断言 `ContextBuilder.hash_inputs(snapshot.blocks, (), 256) == snapshot.snapshot_hash`，且 `truncation_actions=()`、无 `build_metadata["compaction"]`；
- `vertical_slice.json` 的 `snapshot_hash = sha256:1d766dbd…05f3` 保持 P4 基线（P5 未改动该 fixture，报告 §1 声明与实测一致）；
- 既有 snapshot/golden 测试全部 PASS（含 `test_batch08_snapshot.py`、contracts 全量，见 G 门禁）；
- benchmark：`pytest tests/harness/benchmark` = **178 passed（68.34s）**，context-v1 suite 11 次运行全 PASS（`statuses.count("PASS")==11`），C05b 未回退。

## 关键实测（本人执行，命令 + 退出码）

| 命令（cwd=backend，UV_CACHE_DIR=backend/.uv-cache） | 退出码 | 结果 |
| --- | --- | --- |
| `uv run --locked python scripts/check.py --batch Ctx-P5` | 0 | 11 阶段 PASS，1941 passed/4 skipped/198.55s，GATE_EXIT=0 |
| `uv run --locked python -m pytest tests/harness/context/test_context_original_index.py tests/harness/context/test_context_management_v1_compaction.py tests/harness/security/test_context_compaction_privacy.py tests/harness/security/test_context_compaction_retrieval.py` | 0 | 35 passed（报告称 64，N1） |
| `uv run --locked python -m pytest tests/harness/context tests/harness/security tests/harness/contracts` | 0 | 988 passed, 2 skipped, 11.65s |
| `uv run --locked python -m pytest tests/harness/benchmark` | 0 | 178 passed，context-v1 10 case/11 run 全 PASS |
| `uv run --locked python -m ruff check src tests` | 0 | All checks passed |
| `uv run --locked python -m ruff format --check src tests` | 0 | 794 files already formatted |
| `uv run --locked python -m mypy src/harness_core` | 0 | 108 source files, no issues |
| `git diff --exit-code -- backend/evals/harness/datasets backend/evals/harness/baselines` | 0 | 数据未改 |

## 既有断言修改必要性（Lead 重点 1）

`backend/tests/harness/acceptance/test_core_v3_compaction_runtime.py:303-315` 将 `len(completed) == 1` 改为“extractive ≤1 且 llm-summary-v1 ==1，started 仍 1 且策略为 llm-summary-v1”。

- 机制：`engine.py:6294-6327` 对任何非空 `truncation_actions` 的模型调用都发 `CONTEXT_COMPACTION_COMPLETED(strategy="extractive-v1")`；LLM 摘要另有 STARTED/COMPLETED（`engine.py:5138/5486`）。P5 起该 Run 出现确定性 L2/snip 动作，旧断言假设“仅 LLM 摘要完成事件”不再成立。
- 本人独立复现：把该测试复制到 `.artifacts/audit-p5/`、断言还原为 `assert len(completed) == 1` 后运行 → `AssertionError: assert 2 == 1`（1 extractive + 1 llm-summary）。证明修改**必要**。
- 语义未削弱：原意图“本 Run 只触发一次 LLM 摘要”由 `started==1` + `llm-summary-v1 summaries==1` 完整保留；extractive 只允许 ≤1 且未删除任何安全/预算断言。

## 独立探针结果（不依赖实现者测试）

- `probe_l1.py`（13/13 PASS）：memory 压入占位符 `[context elided by snip-v1; …]`；动作 `snip-v1:memory:0`；索引 1 条 `chain_depth=0`、scope/refs 正确；占位块保留 role USER/trust UNTRUSTED/source MEMORY/`content_version="snip-v1"`；instruction 与 current input 未被 snip；每 ref 至多一次有损；metadata 不进 hash。
- `probe_l1b.py`（7/7 PASS，limit=2600）：工具交换块 assistant+tool 完整保留、未被 snip；3 个 dynamic 控制块（retrieved/run_budget/controller_notes）不被 snip；snip 动作只指向 memory；metadata 无工具正文。
- `probe_l3_final.py`（26/26 PASS）：单 collapse 动作 `collapse-v1:collapse:7934f140…`；单 SESSION_SUMMARY 块、排序在 current input 前、excerpt 不含原文长串；index `chain_depth=1/strategy/version/refs/coverage=history:0/scope`；严格变小 371<829 chars；`est=1126 ≤ 1400-256`；hash 重算一致、两次构建确定；破坏性回退（limit 1000/1 轮）无动作、excluded 4、`context_sources_excluded`、无索引/无伪造正文。
- 报告 §3 示例抽查（`report_example_check.py`）：1×400/limit1400 → est 1126 + collapse 动作（与报告一致）；4×400/limit1600 → est 1172、snip 覆盖最新 turn 两 refs、较旧 6 refs 显式 excluded（报告示例的 history-7/history-6 即全局消息编号，一致）；破坏性排除与 snip 共存属既有压力循环的预期行为（有 warning/无索引）。

## 非阻塞问题（N）

- **N1 报告数字/行号偏差**：`context_index.py` 报告 166 行→实际 187；`index.py` 139→137；`test_context_original_index.py` 96 行→116；`test_context_management_v1_compaction.py` 381→448；`test_context_compaction_retrieval.py` 189→220；§7 第 2 行“64 passed（含 35 tests）”与实际 35 矛盾；若干 builder/file:line 偏差 1–2 行。建议按实测修订报告。
- **N2 DTO 校验过度声明**：报告 §2 声称校验“`compressed_ref` 不在 refs 中、`strategy_version ∈ {snip-v1,collapse-v1}`、`coverage` 结构”，`contracts/context_index.py:58-142` 实际只实现 schema/标识符/refs 唯一/scope/strategy/chain_depth/coverage 非空/artifact_ref 等；建议补实现或改正报告（不阻塞，安全边界不依赖这些声明）。
- **N3 契约 §19 行失效引用**：行 826 称测试 `test_snip_keeps_tool_identity`，实际不存在（真实 `test_snip_history_keeps_protocol_identity_and_excludes_remainder`，`tests/harness/context/test_context_management_v1_compaction.py:194`）。建议更正测试名。
- **N4 plan 与 §19 的 D1 次序表述不一致**：plan §7 checkbox :79 仍写“按 L1→L2→L3”，而落地补记 :85 与 §19 事项 14 :861 明确“L2 先行”；契约 §11.6 :538 默认顺序文本为“Snip → Microcompact → Collapse → Autocompact”。建议统一 checkbox 文案并注明以落地补记为准。
- **N5 报告少记既有测试改动**：`tests/harness/security/test_batch08_injection.py` 也被修改（P4 的 RUNTIME_CONTROL 分支 + P5 的 memory snip 分支；trust 断言仍覆盖所有非 INSTRUCTION 块，未削弱），报告 §6 “仅修改 1 处既有断言”未计入。建议补记。
- **N6 L3 回读未覆盖**：`test_context_compaction_retrieval.py` 只端到端验证 snip 的 original_ref 回读；collapse 覆盖 refs 的同链路回读未测（NOT RUN）。建议 P6 前补 collapse 回读用例（索引原 refs 均为 session history，expected 可 expand）。
- **N7 报告 §10 C05b 表述过期**：行 102 称依赖“P4 已调整 dataset 预算（960/180）”，实际 dataset 仍 HEAD 的 `max_input_tokens=900` 且 title 保持“600/180”（P4 已回滚）；建议改写为“dataset/baselines 未改，C05b 以现行 900 断言通过”。
- **N8 L1 与破坏性排除共存**：实测 limit 1600/4 轮时 snip 最新 turn、较旧 turn 显式 excluded（warnings 同时含 lossy 与 excluded）。与现有测试/报告 §3 示例一致、有显式 warning 且不伪造正文；建议在 §19 边界文字中明确“排除仍作用于最旧历史，L1/L3 作用于其余 pending”，避免读者误解为“永不排除”。

## 未验证项（NOT RUN）

- 真实 Provider/真实模型的缓存命中效应与跨进程重启后索引可用性（离线 fake 环境；P6/P7 范围）。
- L3 collapse 覆盖 refs 的端到端 `search/expand` 回读与 ACL 撤销（N6）。
- `search` 为关键词子串而非语义检索（N-b 已登记）。
- 含 images/parts 的块不参与 excerpt 合并；工具轮/多模态边界仅由代码与测试覆盖，未独立构造多模态探针。

## §19 建议状态

- 维持契约 §19.1 的 **Ctx-P5 = 完成**；建议补正 N3（行 826 测试名）与 N4（plan §7 checkbox 与 §19 事项 14 口径对齐），把 N1/N2/N5/N7 作为报告/契约文字修订，N6/N8 作为 P6 前清理项登记到已知事项 16。
