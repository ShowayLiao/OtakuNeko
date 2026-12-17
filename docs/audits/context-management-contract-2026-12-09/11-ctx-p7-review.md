# Ctx-P7 独立复核报告（context-v2 基准 / §16 覆盖矩阵 / 基线 / 收口）

- 复核对象：Ctx-P7（task-18 rev4 实现；HEAD `bde3333`，工作树未提交）
- 复核人：ctx-reviewer（task-19）；日期：2026-12-10
- 唯一写产出：本报告（探针仅写入 gitignored `backend/.artifacts/audit-ctx-p7/`；未修改实现/测试/数据/基线/文档，未 commit）

## 0. 结论

**PASS（放行）**。Ctx-P7 交付物与文档同步在独立复跑下成立：context-v2 数据集/suite/内容寻址基线可用且与 archive 逐项一致；离线 full profile 14/14 PASS、指标与报告一致；§16 覆盖矩阵 10 COVERED / 5 NOT COVERED offline 的声明逐条可复核（替代证据路径全部存在）；context-v1 dataset/baselines 逐字节未变且 v1 套件 11/11 PASS、与 v1 历史基线 compare compatible/无回归；独立门禁 11 阶段 PASS、`GATE_EXIT=0`、1974 passed / 4 skipped。无阻塞项；10 条非阻塞 N 见 §6。

## 1. 复核范围与方法

- 对照：task-19 A–I 清单、`docs/reports/Context-Management-Contract-v2-Benchmark.md`、契约 §12/§13/§16/§19、plan §9/§10、ADR-0038 决策 16/17/18、`07-ctx-p4-review.md`（C05b 前车之鉴）。
- 独立动作：git 数据洁净核验；dataset/suite JSON 结构解析；基线 SHA256SUMS/manifest/archive 字节比对；`context-v2` full profile 离线复跑；`context-v1` 回归复跑并与 v1 历史基线 compare；基线 resolve/compare 幂等性复跑与基线目录前后哈希比对；baseline 重新发布（临时根）验证内容寻址语义；benchmark 断言实现审读（mailbox/instruction/dedupe/compaction 路径）；定向 pytest、ruff/format/mypy、`scripts/check.py --batch Ctx-P7` 独立复跑；P6 转入项 A/B/C 逐项核对。
- 命令均在 `backend/`、`$env:UV_CACHE_DIR=(Resolve-Path .).Path+'\.uv-cache'`、`uv run --locked` 下执行。

## 2. A–I 逐项结论

### A. 数据集 / 套件（PASS）

- `backend/evals/harness/datasets/context-v2.json`：`schema_version=2.1`、`dataset_id=context-v2`、`version=1.0.0`、12 case（D01–D12，重复样本展开 14 run）；`profiles.standard=10 个 case`、`profiles.full=12`；fixtures 7 项（含 `fixture.mailbox_v1`）；文件 sha256 `bc1cc9a71d6c…f6c7`（与报告 §2.1 一致）。
- `backend/evals/harness/suites/context-v2/suite.json`：`suite_id=context-v2`、`version=1.0.0`、`kind=CONTEXT`、`mode=fake`、`assembly=host.control_api`、`replaces=context-v1`、`budget.max_cases=12`；sha256 `3357b6b37…e552`（与报告 §2.2 一致）。
- 与 context-v1 完全独立：独立 dataset/suite 文件；`fixture.mailbox_v1` 为共享 catalog 加法项，v1 数据集未声明。
- **context-v1 逐字节未变**：`git diff --exit-code -- backend/evals` → exit 0；v1 dataset/baselines/suite 在 HEAD 跟踪的 28 个文件 `git status --porcelain` 无输出；`git diff --exit-code -- backend/evals/harness/datasets/context-v1.json` → exit 0。
- 新增 v2 资产为 untracked 且不被忽略：`git check-ignore` 对 baseline/dataset/suite 均 exit 1。

### B. §16 覆盖矩阵真实性（PASS，附 N5/N1）

- 契约 §16 实际为 17 条 bullet：13 条场景 + 「真实 Usage 与本地估算分列」+「本地稳定前缀分析不得作为缓存命中证据」+「保留原始性能基线并可比较」+「不得宣称缓存性能提高」。报告 §4 用 15 行矩阵覆盖 13 场景 + Usage + 基线保留；2 条证据边界项在 §5.2/§7 明确记录（`prefix_diagnostic_calls=24` 仅本地诊断、`provider_cache_hit_*`/`cache_hit_ratio` 为 null）→ **无遗漏**。
- 独立复跑 `context-v2` offline full profile（run `20261210T030124Z-a8276532`）：14/14 PASS、attempts=38、`usage_complete_calls=38`、`total_input_tokens=4560`、`total_output_tokens=912`、`estimated_input_tokens=28008`、`compaction_events=5`、`prefix_diagnostic_calls=24`、`with_snapshot_pressure=0`、`suite_assertions` 3/3 true（fixture catalog digest、D11/D12 repeat determinism）——与报告 §5.2 数字完全一致。
- 逐 case 实际触发的 context 断言（来自我的 run report，非报告声明）：
  - D01 `context.turn_ids`；D02 `context.expected_tools_visible`+turn_ids；D03 `context.memory_source_present`+`context.instruction_components`+turn_ids；D04 `context.runtime_control_components`+`context.budget_notice_changed`+`context.user_input_stable`；D05 `context.mailbox_source_present`+`context.mailbox_absent_refs`+turn_ids；D06 `context.contributor_source_present`+`context.contributions_deduplicated`+turn_ids；D07/D08 `context.compaction_observed`+`context.compaction_strategies`；D10 `context.expected_tools_visible`+`context.hidden_tool_rejected`+turn_ids；D11 `context.usage_recorded`；D12 `context.stable_request_identity`；全部 PASS。
  - 断言实现审读：mailbox 断言从实际请求组件中取 `source_kind=="mailbox"` 的 `source_ref_id`，分别校验 active 注入与 superseded/deprecated/removed 不泄漏（`benchmark/context_runner.py:363-408`）；instruction 断言要求每次请求至少一个 instruction 组件（:410-425）；dedupe 断言要求每轮 `context_provider` 组件恰为 1 且 `component_id` 唯一（:448-471），D06 host 侧注册两个同 ref 贡献者（`context_scenario.py:874-887`）；compaction 断言合并事件策略与“历史可见窗口有界”证据（:585-630），D07 实际观测到 `extractive-v1`。
- NOT COVERED offline 5 行（Snip/Collapse/Autocompact/Search-Expand/暂停恢复）均给出替代证据；我逐一确认路径与测试名真实存在（含 `test_context_management_v1_compaction.py` 的 6 个具名测试、`test_context_compaction_retrieval.py`、`test_core_v3_long_run_context.py::test_expand_recovers_precise_early_content_after_compaction`、`test_reliability_suites.py::test_recovery_suite_is_offline_integration_only` 等）→ 不存在“代码存在即覆盖”的替代。
- N1：报告 §4 第 9 行称 D09“只验证窗口有界 + L3 未触发记录”，但 D09 的 `context` 无任何断言（report 中 `assertions=[]`，仅 case 级 run success/model_calls_max≤8），既不校验窗口有界也不校验 L3 未触发；描述过度，建议删改（仍保持 NOT COVERED 状态）。

### C. benchmark 扩展最小性（PASS）

- v1 零回归证据：`context-v1` offline full 复跑 11/11 PASS（含 C05b）；`context-v1` candidate 与 v1 历史基线 `952f064e…` compare：`compatible=true`、`differences=[]`、`regressions=[]`、deltas 全 0（组件 ref 显示 P4 以来的 `instruction:base` 替换，属已登记变更，不影响比较 verdict）。
- v1 dataset 字节与 HEAD 相同（A 项证据），v1 suite 未改；`test_context_benchmark.py` 仅把 fixtures 断言由 `== catalog` 改为 `== catalog - {"fixture.mailbox_v1"}`（`backend/tests/harness/benchmark/test_context_benchmark.py` diff），对 v1 声明集合仍是严格等值，非弱化。
- 新字段默认关闭：`ContextCaseSpec` 新字段默认 `False`/`()`/`none`/`not_covered`（`benchmark/datasets.py:252-266,794-807`），v1 解析不受影响（v1 run PASS）。
- `replaces` 透传：run manifest `suite.replaces="context-v1"` 实测存在（my run report manifest）。
- fixture catalog digest：`suite_assertions fixture.catalog_digest_matches=true`；dataset `fixture_sha256` 与 manifest 中 7 个 fixture digest 一致。

### D. 基线（PASS，附 N6/N7）

- 目录：`backend/evals/harness/baselines/context-v2/3f2b4f472dabb9b82ab900b0a76c2359404cd8a0eb819c7b3934483c0ccb8dde/`；manifest.json sha256 `5fe5736e…be15`、context-report.json sha256 `8a37f41b…3fc6`（与报告 §2.3 一致）；`sample_state={attempts:38, case_count:14, passed_cases:14, failed_cases:0, not_run_cases:0, complete:true}`；labels `batch=ctx-p7, dataset=context-v2`；`baseline_id` 与目录名一致。
- **与 archive 一致**：基线 30 个 result file 与 `backend/.artifacts/evals/benchmark/20261210T020905Z-eb61393e/context-v2/` 同名文件 sha256 全部相等；基线 context-report.json 与 archive 报告 sha256 相等（`8a37f41b…`）；`SHA256SUMS` 30 条逐条重算全部匹配。
- **resolve/compare 可复现且幂等**：`resolve_baseline(a680…)` 两次结果一致；`compare_baseline(record, candidate)` 两次输出完全相同（`idempotent=True`），verdict=compatible、differences=[]、regressions=[]、deltas 全 0；对 archive candidate 比较亦 compatible/differences=[]；compare 前后基线目录 32 个文件哈希完全不变（无写入）。
- **重新发布（临时根）**：同配置重跑基线得到 id `0a17680ba2…`（≠`a680…`），manifest 仅 `baseline_id/generated_at/result_files/source` 与已发布基线不同，report sha 不同（含时间戳）；resolve/compare 语义不受影响。N6：`baseline_id` 是“内容寻址”但内容含 generated_at，同一 suite 重发布 id 不稳定；现有流程以 compare 为比较依据，建议文档注明（不阻塞）。
- context-v1 基线未被重写（A 项）；基线目录 gitignore 检查未被忽略（A 项）。N7：`SHA256SUMS`/manifest `result_files` 均不含 manifest.json 自身（自引用限制），已发布基线的完整性以 result_files + report sha 覆盖。

### E. 报告真实性（PASS，附 N9）

- 亲自复跑并比对：定向 38 passed（13.83s，报告 14.33s，波动）；`context-v2` run 指标见 B；v1 run 11/11 PASS；ruff `All checks passed!` exit 0；`ruff format --check src tests` **802 files** exit 0；`mypy src/harness_core` **111 source files** exit 0；门禁 ruff 465 files、mypy 194 files、pytest 1974 passed/4 skipped（我 205.34s，报告 208.32s，属耗时波动；计数一致）。
- 报告 §5.3 基线命令产物 id、§5.4 compare 结果与我的复现一致；§5.2 全部指标一致；`v1/v2 不可直接比较`声明存在于 §2.3/§5.10/§6 D3；§7 NOT RUN 清单完整（真实 Provider Usage/缓存、SSE、长程付费、live/replay 等）；未发现把本地估算当真实缓存证据的表述（provider cache 字段 null 且明确说明）。
- N9：报告 §5.6 全量套件 215.59s 未单独复跑（门禁内同数据 205.34s，计数一致）；耗时差异属环境波动，口径已写明。

### F. 文档同步（PASS，附 N3/N4/N5/N6）

- 契约 §19：表头状态 `现状（2026-12-10，Ctx-P7 收口）`；45 个条款行均非空状态（含 `§16` 行 842 指向本批报告矩阵）；已知事项 19/20/21 已落（N5 闭环、勘误、验收口径/未验证项）；§19.1 批次表 P1–P7 七行均有状态，P7 行含 1974/4 与 `GATE_EXIT=0`（`docs/contracts/context-management-v1.md:803-882`，核对通过）。
- 契约头部实施状态：`Ctx-P1–Ctx-P7 均已完成（2026-12-10 收口…）`（:8）✓。
- plan §9 四项 `[x]` + 落地补记（`docs/superpowers/plans/2026-12-09-context-management-v1.md` §9）✓；ADR-0038 末尾 `## Ctx-P7 落地补记（2026-12-10）` 41 行（ADR 总 93 行）✓；`backend/scripts/batches.json` 共 41 批，末条 `Ctx-P7`（required_files 15、required_tests 4 个 v2/N5/benchmark 文件；required-files 阶段门禁 PASS）✓；`CONTRACTS.md` §8.4 追加 P7 增量说明 ✓（diff 核对）。
- N3：契约已知事项 21 ⑤ 称重命名后的 P6 测试“继续断言 5 个基础锚点 + 压缩锚点”，但实测 `test_real_model_path_emits_five_anchors_and_compaction_anchors`（`backend/tests/harness/integration/test_context_observation_runtime.py:100-130`）只断言 `BASE_ANCHOR_VALUES`（3 个基础锚点），压缩锚点在 `test_llm_summary_path_emits_compaction_and_snapshot_anchors` 等多个测试中覆盖；与已知事项 20“实断言 3 个基础锚点”矛盾。建议修文案（或补断言）。
- N4：契约 §19 行 §11.2 仍引用不存在的测试 `test_snip_keeps_tool_identity`（实际为 `test_snip_history_keeps_protocol_identity_and_excludes_remainder`）；P5 遗留，本批按“不回退历史行”策略未改，建议加注更正。
- N5：报告 §4/契约已知事项 21② 称“§16 矩阵 15 条（按任务书清单）”，而 task-19 清单表述为 14 条；实际矩阵 15 行 + 2 条边界项 = 契约 17 条 bullet 全覆盖。建议统一表述，避免计数歧义。

### G. 独立门禁与定向验证（PASS）

- 独立门禁（我本人启动，后台 job 完成后取日志 `backend/.artifacts/audit-ctx-p7/gate.log`）：11 阶段全 PASS、`GATE_EXIT=0`；`[PASS] ruff check`、`[PASS] ruff format --check — 465 files`、`[PASS] mypy — 194 source files`、`[PASS] pytest — 1974 passed, 4 skipped in 205.34s`、required files/tests、build wheel/隔离 venv/离线安装/导入均 PASS；4 skip = 2×`test_batch01_contracts`(schema 版本) + 2×`test_deepseek_thinking_live`(需 `HARNESS_LIVE_MODEL_TESTS=1`，本批不调用真实 API)。
- 定向：`pytest tests/harness/benchmark/test_context_v2_benchmark.py tests/harness/integration/test_core_v2_context_observation.py tests/harness/benchmark/test_context_benchmark.py tests/harness/benchmark/test_context_baselines.py -q` → **38 passed in 13.83s**，exit 0。
- `context-v2` CLI run（`scripts/evaluate.py context run --suite context-v2 --mode offline --profile full`）→ exit 0，14/14 PASS；`context-v1` 同命令 → exit 0，11/11 PASS。

### H. 收口核验（PASS）

- 契约 §19 每行均有状态（无空状态/待办行）；plan §10 门禁命令结果已记录（`GATE_EXIT=0`、11/11、1974/4）；§16 未覆盖项在报告 §4 明示并附替代证据；工作树清单与报告 §9.3 一致：`git status --porcelain` **65 行 = 36 M + 29 ??**（我复测同值；临时 pytest tmp 目录已清理），HEAD `bde3333` 无 commit；改动范围限于 P1–P7 交付（无 events/journal 改动新增）。
- P7 报告 §9.1（§19.1 七行全部有状态）、§9.4（八项交付物）、§9.5（收口判定）与我复核一致。

### I. 风险与声明（PASS）

- 真实 Provider Usage/缓存/SSE/长程付费运行：报告明确 **NOT RUN**（§7）；live/replay NOT RUN；本地前缀诊断不作为真实缓存命中证据（`provider_cache_hit_*` null）；`v1 与 v2 不可直接比较`声明存在；无“缓存命中已提升”类过度声明。未验证项与已知限制均留存。

## 3. P6 复核转入项核对

- **A（Host context_observers 注册路径 + E2E 5 锚点）**：`backend/src/harness_host/composition.py` diff 确认 `build_approval_lifecycle`/`build_host` 新增 `context_observers` 参数（:244/:402），按 5 个锚点为每个 observer 注册独立 extension（`extension_id=f"{observer_id}:{point.value}"`，:361；:423 透传）；`test_core_v2_context_observation.py` 4 tests 覆盖：注册后 5 个 `has_point` 全真（:55-75）、真实 Run 观测到 6 条基础锚点（2 次模型调用×3）、observer 抛异常 Run 仍 SUCCEEDED 且诊断 6 条 FAILED（:78-98）、无效 observer 在创建 durable state 前 fail-closed（:101-114）、重建 Host 不重放已提交 Run 的观测（:117-143）。**PASS**，N2：Host 层 E2E 只观测 3 个基础锚点，压缩锚点仍由 P6 内核/builder 测试覆盖，未见 Host 级压力 Run E2E。
- **B（N6 测试命名/覆盖修正）**：重命名已落地（`test_context_observation_runtime.py:100`）；断言未弱化亦未增强（仍 3 个基础锚点；压缩锚点由其他测试覆盖）；失败隔离测试仍未比对完整事件序列。**部分落地（非阻塞 N3）**：名称/文档仍 over-claim（contract 已知事项 21 ⑤ 与 20 矛盾）。
- **C（SUPERSEDE/REMOVE 语义记录）**：未改引擎；语义与边界记录于契约 §19 已知事项 16/21⑦ 与 P7 报告 §6 D7/§7（“投影引擎化留后续批次、动态来源按调用重新投影、安全撤销经 excluded_sources/expiry”）。**PASS**。

## 4. 实测命令与退出码

| # | 命令（backend/） | 结果 |
| --- | --- | --- |
| 1 | `uv run --locked python scripts/check.py --batch Ctx-P7` | **exit 0 / GATE_EXIT=0**；11 阶段 PASS；pytest 1974 passed/4 skipped 205.34s；ruff 465 files；mypy 194 files；日志 `backend/.artifacts/audit-ctx-p7/gate.log` |
| 2 | `pytest tests/harness/benchmark/test_context_v2_benchmark.py tests/harness/integration/test_core_v2_context_observation.py tests/harness/benchmark/test_context_benchmark.py tests/harness/benchmark/test_context_baselines.py -q` | **38 passed / exit 0**（13.83s） |
| 3 | `scripts/evaluate.py context run --suite context-v2 --mode offline --profile full` | **exit 0**；14/14 PASS；attempts=38、usage=38、tokens 4560/912、estimated 28008、compaction 5、prefix 24 |
| 4 | `scripts/evaluate.py context run --suite context-v1 --mode offline --profile full` | **exit 0**；11/11 PASS（含 C05b） |
| 5 | `scripts/evaluate.py context compare --baseline a680… --candidate <ctx-v2 run>` | **exit 0**；compatible=true、differences=[]、regressions=[]、deltas 全 0；幂等 |
| 6 | `scripts/evaluate.py context compare --baseline 952f064e… --candidate <ctx-v1 run> --baselines-root evals/harness/baselines/context-v1` | **exit 0**；compatible、无回归 |
| 7 | `scripts/evaluate.py context baseline --suite context-v2 … --baselines-root .artifacts/audit-ctx-p7/baselines-repro` | **exit 0**；新 id `0a17680b…`（内容含时间戳，非 run 可复现，N6） |
| 8 | `ruff check src tests` / `ruff format --check src tests` / `mypy src/harness_core` | **exit 0 / 0 / 0**；802 files、111 source files |
| 9 | `git diff --exit-code -- backend/evals`；v1 asset status；`git check-ignore`(v2 baseline) | **0 / 无输出 / exit 1（未被忽略）** |
| 10 | 基线 SHA256SUMS 重算；baseline↔archive 逐文件 sha256 比对；compare 前后基线哈希 | 30/30 匹配；archive 全部相等（report sha `ede72d…`）；32 文件前后不变 |

## 5. §19 / 文档建议

1. **§19.1 维持 Ctx-P7=完成、Ctx-P1–P7 收口**；建议保留本报告作为 P7 独立复核证据链接（可加在 §19.1 行证据列）。
2. 已知事项 21⑤ 更正为“重命名后仍断言 3 个基础锚点，5 锚点覆盖由 base+compaction 多测试共同构成”（N3）；§19 §11.2 行补注真实测试名（N4）。
3. P7 报告 §4 第 9 行/D09 描述修正（N1）；矩阵计数口径统一为“15 覆盖项 + 2 证据边界”（N5）。
4. 建议注明：context-v2 baseline_id 为内容寻址（含 generated_at，不保证 run 级可复现），比较以 `context compare` 为准（N6）；`SHA256SUMS`/result_files 不含 manifest.json 自身（N7）；数据集生成脚本建议入库 `backend/scripts/`（N8）。

## 6. 非阻塞 N 列表

- N1 D09 描述过度（无 context 断言，未验证“窗口有界/L3 未触发”）。
- N2 Host 级 E2E 只观测 3 个基础锚点，压缩锚点无 Host 压力 Run E2E。
- N3 N6 重命名后测试名/契约文本仍 over-claim（3 vs 5 基础锚点），与已知事项 20 矛盾。
- N4 契约 §19 §11.2 行引用不存在测试名（P5 遗留）。
- N5 §16 矩阵计数口径不一致（任务书 14 条 vs 报告/契约 15 条 vs 契约实际 17 bullet）。
- N6 baseline_id 非 run 可复现（内容含 generated_at）；resolve/compare 可复现幂等。
- N7 SHA256SUMS/manifest.result_files 不含 manifest.json 自身。
- N8 数据集生成脚本 `backend/.artifacts/gen_context_v2.py` 未入库（gitignored），provenance 仅报告记录。
- N9 报告全量套件耗时 215.59s 与门禁 208.32s 未逐一复现（计数一致、属耗时波动）。
- N10 报告 §2.4 部分行号为约值（如 `context_scenario.py` host hooks 标注 `:828-881`，实际到 :895）；无实质影响。

## 7. 未验证项（NOT RUN，与报告一致）

真实 Provider Usage/缓存命中/SSE、live/replay、长程付费运行；L1 Snip / L3 Collapse / L4 Autocompact / Search-Expand / 暂停恢复的 benchmark 场景（替代证据已核对真实存在，但未在 v2 离线套件内覆盖）；Inspector 前端/API 与 durable 观测审计存储（后置）；P6 N6 的“失败隔离完整事件序列比对”增强未实施。
