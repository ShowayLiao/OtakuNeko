# Context Management Contract — Ctx-P5 报告（L1 Snip / 类型化动作 / 原文索引 / L3 Collapse）

- 基线：HEAD `bde3333` + Ctx-P1–P4 未提交改动（本批在其上增量，不 commit）
- 日期：2026-12-09
- 范围：`docs/superpowers/plans/2026-12-09-context-management-v1.md` §7；`docs/contracts/context-management-v1.md` §11.2–§11.6、§12；`docs/adr/ADR-0038-context-management-contract-v1.md` 决策 9/12；共享任务 `task-14`
- 结论：**完成**。确定性压缩阶梯（L2 extractive → L1 Snip → L3 Collapse → 末位无损/排除）落地；L1 与 L3 产生类型化 `truncation_actions` 与 `ContextOriginalIndex`；索引/审计结构只进 `build_metadata["compaction"]`（JSON-safe、不进 hash）；非溢出 snapshot 的 hash 与字节形状不变（`context-input-v6` 未动）；原文回读复用既有 `session.conversation.search/expand` 与 `tool_result.read` 并逐次复验 ACL；全量测试与门禁通过（见 §8）。

## 1. 范围与规范依据

必读并已核对：契约 §11.2–§11.6（压缩四层与不可见原文索引）、§12（原文回读与权限）、§19（行状态与已知事项）；ADR-0038 决策 9（更新策略/压缩分级）与决策 12（原文回读）；plan §7 的 7 个 checklist；`CONTRACTS.md` §2.1/§7.12/§8.4；`ARCHITECTURE.md` §4 规则 1/4/6/9。

硬约束遵守情况：
- 非溢出 snapshot 的 hash/字节形状：**未变**（`CONTEXT_INPUT_HASH_POLICY_VERSION` 仍为 `context-input-v6`；`hash_inputs` 未改；`vertical_slice.json` 的 `snapshot_hash = sha256:1d766d…05f3` 与 P4 基线一致）。
- 未修改 `backend/evals/harness/datasets/context-v1.json` 与 `backend/evals/harness/baselines/context-v1/`（`git diff -- evals` 为空）。
- 未改 Journal event payload/ADR-0026 白名单（仅 `build_metadata` 内新增结构）；`truncation_actions` 既有字符串语义保留（旧值原样可解析，新增 `collapse-v1:<ref>`）。
- 不实现 P6/P7 的持久化/恢复、语义检索、LLM 摘要器。

## 2. 实现变更

| 文件 | 变更 | 位置 |
| --- | --- | --- |
| `src/harness_core/contracts/context_index.py`（新增，166 行） | `ContextOriginalIndexEntry` / `ContextOriginalIndex` DTO：frozen、未知字段拒绝；校验 `original_refs` 非空且唯一、`compressed_ref` 不在 refs 中、`strategy ∈ {snip, collapse}`、`strategy_version ∈ {snip-v1, collapse-v1}`、`chain_depth ≤ 1`、`coverage` 结构（snip 为 `component:<kind>:<role>`，collapse 为 `history:…+memory:…+fragments:…`）、`original_char_count ≥ 0`；`to_dict`/`from_dict` 为 JSON-safe、无正文 | entry 类 :58，index 类 :141，`__all__` :190 |
| `src/harness_core/context/index.py`（新增，139 行） | 纯函数压缩辅助：`SNIP_POLICY_VERSION="snip-v1"`、`COLLAPSE_POLICY_VERSION="collapse-v1"`；snip 占位符 `[context elided by snip-v1; original_ref=…; original_chars=…; digest=sha256:…]`；L3 摘要由各 original 的确定性 excerpt（120/80/48/24/8/0 字符贪心，尽量严格小于原文）拼成，`collapse:<sha256>` 为压缩 ref；`snip_entry`/`collapse_entry` 生成索引条目（`chain_depth` 0/1） | :16-19、:26、:32、:41、:65、:74、:98、:104 |
| `src/harness_core/context/builder.py` | `compaction_metadata` 进入 `_ContextPlan`（:310）；`build`/`build_inference` 透传 `run_id`/`session_id` 到 `_plan`；`_assemble` 仅在非空时写入 `snapshot.build_metadata["compaction"]`（:647）；压缩阶梯：保留 L2 extractive 先行，其后新增 L1 Snip 与 L3 Collapse（:1170-1316）；`ordered_sequence` 新增 `collapsed_blocks` 槽（`semi_static.before_history`，:923）；`sources` 增 collapse 块；`to_jsonable` 包装 metadata | import :12；`build` :386；`build_inference` :430；`_assemble` :551；`evaluate` :660；`_plan` :704；`ordered_sequence` :859 |
| `src/harness_core/contracts/__init__.py` | 导出 `ContextOriginalIndex`、`ContextOriginalIndexEntry`（import :72-73，`__all__` :243-244） | — |
| `tests/harness/context/test_context_original_index.py`（新增，96 行，**15 tests**） | DTO 直接测试：normalize/to_dict/from_dict round-trip、snip/collapse 条目约束、未知字段/非法 strategy/version/chain_depth/coverage/重复 refs 拒绝、snip/collapse 辅助函数的严格收缩与长引用不可见性 | — |
| `tests/harness/context/test_context_management_v1_compaction.py`（新增，381 行，**12 tests**） | builder 级压缩：L1 snip 动作/占位符/索引、L3 collapse 动作与替换块、`build_metadata["compaction"]` 结构、metadata 不进 hash、`evaluate`/`build` 一致、确定性（两次构建 hash+metadata 相同）、预算评估口径不变、L2 动作保持旧语义、工具配对不变、不可见原文索引 privacy canary | — |
| `tests/harness/security/test_context_compaction_privacy.py`（+2 tests，**6 tests**） | 新增：压缩 metadata 只含 opaque 引用（canary/正文不泄漏、payload 大小受限）；snip/collapse 占位符只含 ref/digest/chars，不含原文正文 | 既有 4 tests 不动 |
| `tests/harness/security/test_context_compaction_retrieval.py`（新增，189 行，**2 tests**） | 端到端：被 snip 的 `original_ref` 经 `SessionExpandAdapter`/`SessionService.expand_transcript_context` 回读原文（含 `content_digest` 校验），`search_transcript_context` 命中且 snippet 截断；来源撤销后回读显式 `source_not_found`/`None`，未撤销 ref 仍可读；缺少 `session:read` 时 search/expand 均抛 `SessionAccessDenied` | — |

## 3. 压缩阶梯与算法

顺序（与契约 §11 一致）：`L2 extractive`（既有，compactor 压缩正文）→ **L1 Snip**（对确认无需完整正文的组件做占位符替换，保留 block 身份与协议字段）→ **L3 Collapse**（把仍待处理的 pending 原文合并成一个确定性摘要块，`semi_static.before_history`）→ 末位无损排除（既有）。每轮最多一层有损：L1 成功的组件不再进入 L3；L3 之外不再叠加 L2；`required_history_refs` 始终不参与 L1/L3。

关键规则：
- Snip：`cost_of(sniped) >= cost_of(full)` 时跳过（避免占位符比原文更贵）；放不进 `fits()` 时回退原块，留给 L3/排除；占位符块保留 role/trust/source/tool_call_id/continuation_ref，`content_version` 置 `snip-v1`；动作 `snip-v1:<ref>`，索引 `compressed_ref = snip-v1:<ref>`。
- Collapse：仅在 L1 后仍有 pending 时尝试；摘要必须严格小于覆盖原文（否则回退排除）；块为 `SEMI_STATIC / semi_static.before_history / RUN / SUPERSEDE / SESSION_SUMMARY`，`source.kind` 取 `session_history`（其余情况取 memory 或 fragment 来源 kind），ref 为 `collapse:<sha256>`；动作 `collapse-v1:collapse:<sha256>`；索引覆盖全部被合并 refs，`chain_depth=1`。
- 元数据（仅 `build_metadata["compaction"]`，不进 hash）：`policy_versions`（extractive/snip/collapse）、`actions`（结构化 level/refs/chars_before/chars_after）、`original_index`、`prompt_floor_tokens = fixed_cost - fixed_margin`。`truncation_actions` 末尾同时保留旧字符串形式，断言/兼容不变。
- 预算评估（`evaluate_budget_pressure`）公式不变，projected 含占位符/摘要块的实际估算；`required_input_tokens` 仍只统计必需项。实测示例（`ContextBuilder` + 本地 `_NoopCompactor`）：
  - 4 轮 ×400 字符 history，limit 1600：`est=1172 / required=456 / untrimmed=5635`，动作 `snip-v1:history-7`、`snip-v1:history-6`，索引 `chain_depth=0`。
  - 1 轮 ×400 字符 history，limit 1400：`est=1126`，动作 `collapse-v1:collapse:<sha256>`，索引 1 条 `chain_depth=1`。
  - 1 条 memory（600 字符），limit 1500：`est=1074 / required=747 / prompt_floor=679`，动作 `snip-v1:memory:0`。
  - 12 轮 ×4000，limit 900：`est=456`，`excluded=24`，无动作/索引（metadata 不写入），走既有末位无损排除。
  - 无压力（limit 4096）：`truncation_actions=()`、`build_metadata` 无 `compaction`。

## 4. 设计裁决落地说明（D1 / D2）

- **D1（压缩阶梯位置与 L2 先行）**：确定性压缩位于既有 L2 extractive 之后、末位无损/排除之前；L2 语义、`_compact_turn` 与 `truncation_actions` 既有字符串完全保留，新增动作只追加在尾部；每轮至多一层有损；优先 Snip、必要时 Collapse，避免"先摘要后 snipe"的双重损失；required refs 与工具配对边界不参与。
- **D2（索引与元数据边界）**：`ContextOriginalIndex` 只放 opaque 引用（ref/kind/role/strategy/coverage/chars），不含原文正文；只进 `build_metadata["compaction"]`，不新增 snapshot 序列化字段、不进 `hash_inputs`、不改 Journal payload 白名单；回读复用既有 `SessionService.search_transcript_context`/`expand_transcript_context`（`harness_adapters/conversation_search.py` 的 `SessionSearchAdapter`/`SessionExpandAdapter`）与 `tool_result.read`，权限每次调用重新校验（`session:read` + 当前委托），非新增权限模型。完全不可恢复（excluded）时保持既有 `context_sources_excluded` 警告；`lossy_context_compaction` 警告在存在有损动作时保留。

## 5. 已知边界（N-b / N-c / N-d 登记）

- **N-b（search 语义边界）**：`search_transcript_context` 为既有子串/多关键词命中（`_validate_authorized_search` 限制 1–500 字符、最多 10 条，`_MAX_SNIPPET_CHARS=600`），不做语义检索；回读最可靠的方式是 `original_ref` + `expand`（offset/limit，单次 4000 字符、offset 100000）；索引中的 ref 是稳定入口。
- **N-c（工具轮/多模态边界）**：L3 合并按 turn 分组，assistant 工具调用与其 tool 结果必须同组处理（`_validate_tool_pairing` 仍然最后执行）；含 images/parts 的 block 不做 excerpt 合并（保持原 block，交 L2/排除）；若摘要严格不小于原文或不满足工具配对边界，回退排弃并登记 `context_sources_excluded`，不生成伪造正文。
- **N-d（基准环境边界）**：`backend/evals/harness/baselines/context-v1/` 为 2026-12-07 脏工作树产物（基线 instruction 为旧 `instruction:batch02` 文本），`test_context_benchmark` 只按当轮 suite 断言判定，本批未改动 dataset/baseline；真实 Provider 缓存效应与跨进程重启 NOT RUN（见 §10）。

## 6. 既有断言的修改（逐条说明）

本批仅修改 1 处既有断言：

- `tests/harness/acceptance/test_core_v3_compaction_runtime.py:303-315`（`test_proactive_summary_is_requested_before_the_snapshot_exhausts_history`）：`len(completed) == 1` → `extractive <= 1` 且 `llm-summary-v1 == 1`（并补充注释）。
  - 理由：Ctx-P5 起确定性压缩也会产生 `CONTEXT_COMPACTION_COMPLETED`（`strategy="extractive-v1"`）；该测试原本假设"仅 LLM 摘要完成事件恰好 1 次"。
  - 前后差异：原断言在一个含确定性压缩的 Run 中会误报；修改后仍验证"LLM 摘要完成事件恰好 1 次、extractive 至多 1 次、`started` 仍 1 次且策略为 `llm-summary-v1`"，安全/数据语义未弱化。

其余测试文件（`test_context_compaction_privacy.py` 仅新增 2 个 test）为新增测试，不改既有断言；P1–P4 的既有改动不在本批范围内。

## 7. 测试与验证（实测命令 / 退出码）

工作目录 `backend/`，`$env:UV_CACHE_DIR = (Resolve-Path .).Path + '\.uv-cache'`，interpreter = `backend\.venv\Scripts\python.exe`。

| 命令 | 退出码 | 结果 |
| --- | --- | --- |
| `uv run --locked python -m pytest tests/harness/context tests/harness/security tests/harness/contracts` | 0 | **988 passed, 2 skipped, 10.34s**（skip：`test_batch01_contracts.py:148/158` schema_version 允许项） |
| `uv run --locked python -m pytest tests/harness/context/test_context_original_index.py tests/harness/context/test_context_management_v1_compaction.py tests/harness/security/test_context_compaction_privacy.py tests/harness/security/test_context_compaction_retrieval.py` | 0 | 64 passed（含 4 文件 35 tests） |
| `uv run --locked python -m pytest tests/harness/benchmark` | 0 | **178 passed, 56.96s**（含 context-v1 suite，C05b 回归通过） |
| `uv run --locked python -m pytest tests/harness` | 0 | **1941 passed, 4 skipped, 196.84s (0:03:16)**（skip：2 batch01 schema_version + 2 个 live model，需 `HARNESS_LIVE_MODEL_TESTS=1`） |
| `uv run --locked python -m ruff check src tests` | 0 | All checks passed! |
| `uv run --locked python -m ruff format --check src tests` | 0 | 794 files already formatted |
| `uv run --locked python -m mypy src/harness_core` | 0 | Success: no issues found in 108 source files |
| `uv run --locked python scripts/check.py --batch Ctx-P5` | 见 §8 | 11 阶段 PASS，GATE_EXIT=0 |

## 8. 门禁（`check.py --batch Ctx-P5`）

`cd backend; $env:UV_CACHE_DIR=(Resolve-Path .).Path+'\.uv-cache'; uv run --locked python scripts/check.py --batch Ctx-P5`

- 11 个阶段全部 **PASS**：ruff check（457 files）、ruff format --check（457 files）、mypy（191 source files，4 个 Harness 包）、pytest（**1941 passed, 4 skipped, 197.17s**）、required tests（本批 4 个新测试文件）、build wheel（`harness_core-0.1.0` 的 sdist+wheel）、wheel excludes business packages、create isolated venv、install wheel without index、import installed wheel outside repo（0.1.0）。
- **GATE_EXIT=0**，overall PASS。

## 9. 文档与批次同步

- `docs/contracts/context-management-v1.md` §19：§2.5/§2.6/§9/§10/§11.2/§11.3/§11.4/§11.6/§12.1/§12.2-12.3/§17.9 行更新为"已满足（Ctx-P5 已完成）"并写实现位置；新增已知事项 14（D1 裁决）、15（D2 裁决）、16（N-b/N-c/N-d 边界）；§19.1 增 Ctx-P5 行 = 完成（含门禁证据与报告链接）。
- `docs/superpowers/plans/2026-12-09-context-management-v1.md` §7：7 个 checkbox 全部 `[x]`，并追加"落地补记（2026-12-09）"。
- `docs/adr/ADR-0038-context-management-contract-v1.md` 末尾追加 `## Ctx-P5 落地补记（2026-12-09）`（L2 先行、L1/L3、索引边界、回读复用）。
- `CONTRACTS.md` §8.4 追加"2026-12-09 修订（Ctx-P5/ADR-0038 决策 9/12）"（回读复用既有 Port、source 边界与可见性）。
- `backend/scripts/batches.json` 追加第 39 批 `Ctx-P5`（required_files 含 2 新源文件、4 新测试文件与文档；required_tests 为 4 个新测试文件）。

## 10. 风险 / 未验证（NOT RUN）

- 真实 Provider/真实模型的缓存命中效应与跨进程重启后的索引可用性 **NOT RUN**（离线 scripted/fake 环境；P6/P7 范围）。
- **ContextOriginalIndex 只在单轮 build_metadata 中**（方案 A）；若未来需跨轮复用索引，需要新字段/事件承载（P6/P7 scope，本批明确不做）。
- 现有 `search` 为关键词子串，不是语义检索；N-c 边界（工具轮、多模态）按上述裁决登记。
- `test_context_benchmark` 的 C05b 沿用 HEAD dataset 预算（max_input_tokens=900 / max_output_tokens=180；P4 返工后已回滚，未改数据集）；本批未改 dataset/baseline，基准 instruction 文本与历史基线仍不一致（N-d，既有问题）。
- `backend/tests/harness/acceptance/test_core_v3_compaction_runtime.py` 的修改见 §6；其余既有断言未动。

## 11. 旧/新行为对照

| 场景 | 旧（Ctx-P4） | 新（Ctx-P5） |
| --- | --- | --- |
| 无溢出 | snapshot 无 compaction 元数据 | 不变：`truncation_actions=()`、无 `build_metadata["compaction"]`、hash/字节形状不变 |
| 预算压力（L2 无法压缩） | 逐步排除 optional 原文 | 先 L1 Snip（占位符 + `snip-v1:<ref>` 动作 + 索引）；必要时 L3 Collapse（`collapse-v1:collapse:<sha256>` + 单摘要块 + 索引）；最后排除 |
| 非溢出 hash | `context-input-v6` + 既有 payload | 不变（`hash_inputs` 未改，fixture hash `sha256:1d76…05f3` 未变） |
| 动作字符串 | `snip-v1:<ref>` 等既有语义保留 | 既有值不变，新增 `collapse-v1:<ref>` 追加尾部 |
| 原文可追溯 | 仅 snapshot 中的可见文本 | 索引提供 `compressed_ref → original_refs`，后续经既有 search/expand 回读并逐次 ACL 复验 |
