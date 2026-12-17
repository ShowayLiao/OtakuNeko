# Ctx-P3 独立复核：注册元数据绑定、零贡献者兼容、Runtime 与恢复

- 复核对象：task-8（Ctx-P3 实现，未提交工作树）
- 复核任务：task-9（独立复核者 `ctx-reviewer`）
- 基线：`HEAD=bde3333`（P1/P2/P3 全部为未提交改动）；工作树 `.`
- 依据：`AGENTS.md`、`docs/adr/ADR-0038-context-management-contract-v1.md` 决策 5/6/13、`docs/contracts/context-management-v1.md` §5/§6/§8.4/§9/§19、`docs/superpowers/plans/2026-12-09-context-management-v1.md` §5、`docs/reports/Context-Management-Contract-Ctx-P3.md`
- 方法：只读实现；逐行核对 diff + 独立探针（旧实现/基线对照）+ 亲自复跑全部验证命令。唯一写产出为本报告；探针与日志位于 gitignored `backend/.artifacts/audit-ctx-p3/`。
- 环境：`backend/`，`UV_CACHE_DIR=backend/.uv-cache`，`uv run --locked`，Python 3.13（`backend\.venv\Scripts\python.exe`）；裸 pytest 因既有 `backend\pytest-of-<USER>` 陈旧 ACL 使用 `--basetemp=.artifacts/audit-ctx-p3/... -p no:cacheprovider`（与本批无关）。

## 1. 结论

**PASS — 可接受 Ctx-P3。无阻塞问题。**

- 零贡献者硬门禁成立：无 `CONTEXT_CONTRIBUTE` 注册时 `ContextSourceManifest` 不出现 `lifecycle_registry_digest`/`selection_policy_version`，`vertical_slice` fixture 的 snapshot hash 仍为 P2 基线 `sha256:1d766dbd…7c05f3`；engine 仅在 `source_rules` 非空时向 Builder 注入新关键字（真实 `_RecordingContextBuilder` 集成测试 + 探针双重证据）。
- 注册绑定语义与 fail-closed 行为正确：wildcard 只认领本次 accepted 来源、concrete 必须恰好一个、ref 冲突先赢者不被二次绑定、required/optional 失败语义沿用既有码、digest 确定且不含 handler/内容。
- 恢复语义如实：Run 内 MODEL_STARTED digest 不一致 raise；跨重启不一致受控失败；旧运行（任一为空）不误判；生产路径可从真实 Run 触发（探针 D8）。
- 全量门禁亲身复跑：`GATE_EXIT=0`，11 阶段全 PASS，**1885 passed / 4 skipped**；定向/组合回归、ruff、format、mypy 全绿。
- 非阻塞问题 8 项（报告 2 处计数过期、1 处文档引用偏差、计划勾选与偏差披露的措辞、任务清单 D 项的失败码预期与重写后契约 §8.4 不一致、测试覆盖缺口等），均不改变安全性/正确性结论；详见 §8。

## 2. 复核范围与基线事实

- 变更面：`git status --short` 为 13 modified + 未跟踪 docs/tests；`git diff --stat` = **13 files changed, +1178/−89**（含 P1/P2/P3 累计）。
- 本批（P3）改动文件：`CONTRACTS.md`、`backend/scripts/batches.json`、`contracts/context.py`（P1/P2 累计）、`contracts/__init__.py`、`context/builder.py`（P2 累计 +2 行）、`lifecycle/registry.py`（+44）、`lifecycle/kernel.py`（+102）、`runtime/engine.py`（+80/−20）、`harness_host/composition.py`（+25）、新增 `tests/harness/context/test_context_management_v1_registry.py`、扩展 `tests/harness/lifecycle/test_context_contributor.py`（+90/+92）、`tests/harness/security/test_p5_context_contribution.py`（+286）。
- 未跟踪文档：ADR-0038、`docs/contracts/context-management-v1.md`、计划、Ctx-P1–P3 报告、本审计目录；`batches.json` 共 37 条，末条为 Ctx-P3。
- 探针：`backend/.artifacts/audit-ctx-p3/ctx_p3_probe.py`（只读 import 生产代码 + `git show bde3333` 对照思想），33 项功能/安全断言 + 4 项契约文档断言，**37 checks / 0 failures / PROBE_EXIT=0**（日志 `probe-utf8.log`）。

## 3. A–J 逐项结论

| 项 | 结论 | 证据 |
| --- | --- | --- |
| A 契约/计划一致性 | **PASS** | `registry.py:134` 新增 `context_rule` 字段；`:136-175` 构造期校验：非 `ContextSourceRule` / 非 `context.contribute` 点携带 rule 均拒绝（测试 `test_context_management_v1_registry.py:164`）；`contexts/context.py:176` `WILDCARD_SOURCE_ID="*"`、`:192` wildcard 跳过安全标识符正则、`:320-330` `context_source_key()`；`builder.py:40,63-70` 与 `kernel.py:43,1078,1085`、`engine.py:89,6676` 全部复用该函数，grep 未发现第二份 `"<kind>:<ref_id>"` 拼接（仅 `context.py:329` 本体）；Builder 手写 `"*"` 被 `_validate_source_rules` 拒绝（探针 E4：`unknown context source rule: *`）；未恢复 `ContextProvider` Port（仅保留既有契约类型 `contracts/context.py:1564,1671`），未新建第二套注册内核（`lifecycle/registry.py:200` 单一 `ExtensionRegistry`）。 |
| B 绑定正确性 | **PASS** | `kernel.py:1053-1091` `_bind_context_rule`：wildcard→本次 accepted 全部来源、concrete→恰好一个匹配且必须在 accepted 集合、冲突 key 记 `context_contribution_conflict` 并跳过；`kernel.py:1093-1121` 无效绑定 required→聚合 `INVALID_RESULT`/`context_contribution_invalid`，optional→固定 warning；`registry.py:182-197` digest 仅覆盖 `extension_id/version/order/required/rule`，`:212-250` 具体来源唯一认领（`context.contribute source is already claimed: <id>`）。探针：wildcard 认领全部 accepted 并写具体 key（C3）、重复 key 先赢不覆盖（C4）、0/多匹配 invalid（C5）、ref 冲突丢弃来源不绑定且无越权 warning（C2/C6，kernel 级 `context_rules==()`）、digest 与 handler/内容无关且随 placement 变化（B7/B8）。既有 handler 失败/超时/required 语义未变（`test_context_contributor.py` 15 测试全绿，含 :169/:187/:208/:224）。 |
| C 零贡献者不变式（硬门禁） | **PASS** | 探针 A1–A9：fixture hash = `sha256:1d766dbddb0be562cd37a4743a127a5a3bb822a138350c8a804dc513eb7c05f3`（P2 基线）；fixture 全 JSON 无 lifecycle/selection 字样；零贡献者真实 Run SUCCEEDED；`MODEL_STARTED.context_source_versions` 为 P2 形状 9 键（空 `fragment_versions` 被既有 `to_dict` 省略）；snapshot.source_versions 两新字段回 `""` 且字节形状不变；`build_metadata.hash_policy_version == "context-input-v6"`；空 kernel `context_registry_digest is None` 且 `has_point` False；`_contribution_manifest_fields` 对 None/空 kernel 返 `{}`。engine `:6147-6169` 用 `build_arguments` 字典，仅当 `source_rules` 非空注入新 kwarg；`_RecordingContextBuilder.build` 签名无 `source_rules`/`**kwargs`（探针 E5），该 Builder 被 `tests/harness/integration/test_core_v2_observation_restart.py` 真实使用且全量门禁通过（兼容性有真实测试证据）；摘要/评估路径 `engine.py:5071` 调 `evaluate(...)` 不传规则。 |
| D Runtime 接线与恢复 | **PASS（含 1 项预期差异，见 N4）** | `engine.py:6080-6089` 三元组返回、`:6606-6699` 合并后按 `context_source_key` 过滤只保留实际发送来源、`:6701/:6763-6778` manifest 门控写 digest+selection、`:6780-6840` 恢复核对（Run 内不一致 raise `Context lifecycle registry changed during the Run`；循环后仅历史与当前均非空且不同才 raise）。探针：D1 匹配通过、D2 旧运行不误判、D3/D4 两处不一致均 raise、D5 生产路径异常映射 `invalid_context_sources`、D6/D7 说明 `context_baseline_changed` 仅用于既有工具定义基线、D8 对真实 `harness.runtime.run(...)` patch `_restore_context_baseline` → `Run FAILED / safe_error_code="invalid_context_sources"`（真实可达，非只测 helper）。非法 placement（STATIC+SESSION）端到端 Run FAILED 且无模型调用：`test_p5_context_contribution.py:413`。 |
| E 安全/架构 | **PASS（memory 回归仅间接证据，见 §9）** | 无 authority 升级通道：`contexts/context.py:198-206` `TRUSTED_INSTRUCTION` 仅允许 instruction 语义，`test_context_contributor.py:127` 等既有拒绝保持；fragment 信任标签/来源类型拒绝逻辑未改；`kernel.py` 仅新增 `contexts` 导入（`context_source_key`），依赖方向合法；`git status` 无新 src 模块/DB/Service；`builder.py` 本批仅 +2 行注释与 import，无 I/O；`model_started` 只新增 digest/selection 两个安全字符串，无原文/敏感 payload；placement/digest 不进入模型文本（探针 A4/A5 + security :330/:369 块序断言）。 |
| F 测试质量 | **PASS（覆盖缺口见 N5）** | 新增 `test_context_management_v1_registry.py` 11 测试（实质断言：身份函数/ wildcard 元数据 vs Builder 拒绝 / manifest 门控 / 重复具体来源 / digest 覆盖边界 / wildcard 绑定 / concrete 唯一匹配 / 冲突不绑定 / composition 绑定）；生命周期 +4（digest、wildcard、concrete required/optional、concrete 匹配）；安全 +5（STATIC 端到端、SEMI_STATIC 槽位、越权 fail-closed、零贡献者 P2 形状、恢复三态）。无空断言，未只测 mock（真实 kernel/engine/Run 路径）；命名与仓库惯例一致。 |
| G batches.json | **PASS** | 37 条、Ctx-P3 居末；16 个 `required_files` 按 `check.py:82-86` 解析规则全部存在（含 docs 走 REPO_ROOT，已用脚本验证 missing=[]）；3 个 `required_tests` 由 `check.py` junit 校验执行且门禁 PASS；`required_files/required_tests/id` 字段格式与既有条目一致。 |
| H 报告/文档真实性 | **PASS（3 处偏差，非阻塞 N1–N3）** | 见 §7：报告 §4 命令 #1/#4/#5 与门禁结果可复现；#2/#3 计数过期（814→实测 834、340→实测 345）；§1 item 6 的 “CONTRACTS.md §2.1/§8.4” 与 diff 实际（§7.12/§8.4）不符；计划 §5 勾选与报告 D1/D2 偏差披露存在措辞落差。§19 行/§19.1/计划 §5/契约 §8.4 内容准确；P2 复核 N1/N2 已修（Ctx-P2 报告 §3.2 改写、`builder.py:771-772` 注释）。 |
| I 实测 | **PASS** | 全部命令亲自复跑，退出码/计数见 §4；独立探针见 §5。 |
| J 判定 | **PASS（可接受）** | 无阻塞；非阻塞建议见 §8；§19 状态建议见 §10。 |

## 4. 独立实测命令与真实结果

环境：`cd backend`；`UV_CACHE_DIR=backend/.uv-cache`；全部 `uv run --locked python ...`；pytest 均加 `-p no:cacheprovider --basetemp=.artifacts/audit-ctx-p3/...`。

| # | 命令 | 退出码 | 结果（实测） |
| --- | --- | --- | --- |
| 1 | `python -m pytest tests/harness/context/test_context_management_v1_registry.py tests/harness/lifecycle/test_context_contributor.py tests/harness/security/test_p5_context_contribution.py -q` | 0 | **36 passed** in 0.30s |
| 2 | `python -m pytest tests/harness/lifecycle tests/harness/security/test_p5_context_contribution.py tests/harness/context tests/harness/contracts -q` | 0 | **834 passed, 2 skipped**（0.75s 收集；2 skip 为既有 batch01 契约用例） |
| 3 | `python -m pytest tests/harness/context tests/harness/acceptance/test_core_v2_reasoning_context.py tests/harness/contracts -q` | 0 | **750 passed, 2 skipped** |
| 4 | `python -m pytest tests/harness/acceptance tests/harness/security -q` | 0 | **345 passed** in 23.82s |
| 5 | `python -m ruff check src tests` | 0 | All checks passed! |
| 6 | `python -m ruff format --check src tests` | 0 | **787 files** already formatted |
| 7 | `python -m mypy src/harness_core` | 0 | Success: no issues found in **106** source files |
| 8 | `python scripts/check.py --batch Ctx-P3` | **0** | **GATE_EXIT=0, overall PASS**，11 阶段全 PASS；pytest **1885 passed / 4 skipped in 160.02s**；ruff 450 files；format 450 files；mypy 189 files；required tests PASS；build wheel / excludes / venv / install / import 全 PASS。4 skip = 2×`test_batch01_contracts.py:148/:158`（no schema_version）+ 2×`test_deepseek_thinking_live.py:73/:163`（需 `HARNESS_LIVE_MODEL_TESTS=1`） |
| 9 | 复现报告 §4 #1：`pytest tests/harness/lifecycle/test_context_contributor.py tests/harness/security/test_p5_context_contribution.py tests/harness/context -q` | 0 | **51 passed**（与报告一致） |

门禁日志：`backend/.artifacts/audit-ctx-p3/gate.log`。`ruff check .`（50 errors，全部 `backend/benchmarks/concurrency/*`）与 `ruff format --check .`（panic）为既有问题，本批未触达该目录，本次未重复复跑（报告 #5/#6 结论与 Lead 已知环境一致）。

## 5. 独立探针证据（37 checks / 0 failures）

`backend/.artifacts/audit-ctx-p3/ctx_p3_probe.py`（只读生产代码）关键断言：

- **A 零贡献者（9）**：fixture snapshot_hash == P2 基线 `1d766dbd…7c05f3`；fixture JSON 无 `lifecycle_registry_digest`/`selection_policy_version` 字样；最小 fake Host 真实 Run SUCCEEDED；`MODEL_STARTED.context_source_versions` 键集 = P2 9 键（无 `fragment_versions`、无新键）；`snapshot.source_versions` 两新字段回 `""` 且 `to_dict()==payload`；`build_metadata.hash_policy_version=="context-input-v6"`；空 kernel `digest is None`/`has_point False`；`_contribution_manifest_fields` 对 None/空 kernel 返 `{}`。
- **B digest/注册（8）**：有注册 digest 非 None 且稳定；manifest 门控值 = digest + `recent-turns-v1`；`approval.review` 携 `context_rule` 构造期拒绝（`approval.review does not accept a context_rule`）；非 rule 拒绝；两个 match 重叠注册声明同一 concrete 来源拒绝；不重叠可注册；digest 不含 handler/贡献内容；digest 随 rule placement 变化。
- **C 绑定（6）**：concrete 命中 accepted → key=`<kind>:<ref_id>`；wildcard 认领全部 accepted 并解析为具体 key；重复 key 先赢不覆盖 + `context_contribution_conflict`；concrete 0/多匹配 invalid；ref 冲突丢弃来源在 kernel 级 `context_rules==()`、无 invalid warning、fragment 仍保留（行为良性）；concrete 指向被丢弃来源时 helper 静默不绑定（无越权）。
- **D 恢复（8）**：匹配 digest 通过；旧运行无 digest 不误判；跨重启不一致 raise `Context lifecycle registry changed during the Run`；Run 内多 MODEL_STARTED 不一致 raise；生产路径 `_restore_context_baseline` 异常映射 `invalid_context_sources`；`context_baseline_changed` 仅既有工具基线（2 处）；**D8 真实 Run patch 恢复异常 → `Run FAILED / invalid_context_sources`**（非只测 helper）。
- **E 接线（6）**：真实 kernel.contribute_context 把 wildcard 绑定为 `context_provider:provider:one`；Builder 接受 concrete STATIC_SYSTEM_AFTER 规则得到 `['instruction','context_provider','user_input']`；Builder 不写 digest（source_versions None/空）；Builder 拒绝手写 `"*"`；`_RecordingContextBuilder.build` 签名无 `source_rules`/`**kwargs`；Host composition 路径（`composition.py:300-317`）把 rule 写入 `ExtensionRegistration.context_rule`。

## 6. 实现关键点核对（file:line）

| 文件 | 核对结果 |
| --- | --- |
| `contracts/context.py` | `:176` WILDCARD、`:192` 跳过安全标识符正则；`:320-330` `context_source_key`；`:870-871` manifest 新字段默认 `""`；`:888-891` 非空才校验；`:911-914` 非空才序列化；`:934-935/:949-950` from_dict 兼容；总 1727 行。 |
| `contracts/__init__.py` | `:57/:67` 导出、`:244-245` `__all__`。 |
| `context/builder.py` | `:40` 导入、`:63-70` `_source_key` 委托契约函数、`:766` untrimmed 投影、`:771-772` P2-N2 注释修正；总 1123 行。 |
| `lifecycle/registry.py` | `:134` `context_rule` 字段（位于 handler 后，构造兼容）；`:136-175` `__post_init__` 校验；`:182-197` digest 输入；`:212-250` 唯一认领；`:289` 行。 |
| `lifecycle/kernel.py` | `:165-176` `context_rules` 字段+校验；`:304-314` 冻结时 digest；`:332-341` 只读属性；`:610` `bound_rules`；`:680-700` 绑定/返回；`:1053-1091` binder；`:1093-1121` 失败语义；总 1199 行。 |
| `runtime/engine.py` | `:71-89` 导入；`:6080-6089` 三元组+规则抽取；`:6147-6169` 条件注入；`:6606-6699`/`:6676` 过滤；`:6701`/`:6763-6778` manifest；`:6780-6840` 恢复核对；总 10479 行。 |
| `harness_host/composition.py` | `:233-241` 参数；`:256-266` 校验；`:300-317` 注入 `ExtensionRegistration.context_rule`；`:359/:382/:401` `build_host` 透传。 |
| `CONTRACTS.md`（root） | 仅 `@@ -450`（§7.12 manifest 门控）与 `@@ -531`（§8.4 2026-12-09 修订）两处；修订文本准确写明零贡献者字节形状不变、恢复不一致按 `invalid_context_sources` 失败、不新增失败码；§2.1 未改且无需改（泛列字段，不枚举 manifest 键）。 |
| `docs/contracts/context-management-v1.md` | §19 行 `:807/:815/:816/:817/:818/:824/:825` 已含 Ctx-P3；`:848` ref 冲突先赢；`:849` v6；`:851` `ContextBuildRequest` 保留裁决；`### 19.1` `:855`、Ctx-P2 `:860`、Ctx-P3 `:861` 均“**完成**”，行内 1885/4 与实测一致。 |
| 计划 §5 | 四个复选项均 `[x]`（:57-62）；内容与实现基本一致（见 N3 措辞偏差）。 |

## 7. 报告真实性核对

| 报告声明 | 实测/核对 | 判定 |
| --- | --- | --- |
| §4 #1 = 51 passed | 51 passed | ✓ |
| §4 #2 = 814 passed / 2 skipped | **834 passed / 2 skipped**（差 +20 = 新增 11 registry + 5 security + 4 lifecycle 测试） | ✗ 计数过期（N1） |
| §4 #3 = 340 passed | **345 passed**（差 +5 = security 新测试） | ✗ 计数过期（N1） |
| §4 #4 = 787 files | 787 files | ✓ |
| §4 #5 = 106 source files | 106 files | ✓ |
| §5 门禁 = 1885/4、11 阶段 PASS、GATE_EXIT=0、mypy 189、format 450 | 全部一致；仅 pytest 耗时 197.83s（报告）vs 160.02s（实测） | ✓（耗时环境差异） |
| §4.1 首跑 FAIL：1883 passed/2 failed/4 skipped，`_RecordingContextBuilder.build() got an unexpected keyword argument 'source_rules'` | 当前树已修复（条件注入，`:6147-6169`），旧状态不可复现；1883+2=1885 与最终计数自洽；`_RecordingContextBuilder` 确为显式签名（探针 E5） | 自报历史，可接受（未独立复现） |
| §1 item 6“同步 … CONTRACTS.md §2.1/§8.4” | root `CONTRACTS.md` 实际改动 §7.12 与 §8.4；§2.1 未改 | ✗ 文档引用偏差（N2） |
| §2.2 测试行号锚点（registry `:152…:341`、lifecycle `:348/:364/:381/:400`、security `:333/:374/:418/:444/:462`） | 实际 def 行为 `:151/:164/…/:326`、`:346/:362/:379/:398`、`:330/:369/:413/:439/:457`；报告取首个断言行作锚点（偏移 +1~+5） | 风格性偏差（N6） |
| §2.3 `builder.py:770-772` | 实际注释 `:771-772` | 偏 1 行（N6） |
| §6 D1“Checkpoint 无 manifest 字段” | `state/checkpoint.py` 无 `manifest` 字段；digest 随 `model_started` durable event 持久化 | ✓ |
| §6 D2“不新增失败码/`ContextSourceUnavailable` 无使用点” | 代码未新增失败码；`invalid_context_sources` 为既有安全码；未注册来源结构上不可达 | ✓ |
| §6 D3“`*` 仅注册元数据→绑定后解析具体 key” | 探针 C3/E4 双重验证 | ✓ |
| 计划 §5 勾选 [x] 第 2/3 条 | 第 2 条“required → `ContextSourceUnavailable`”未使用（D2）；第 3 条“准入时写 checkpoint”实际写 manifest（D1） | 计划措辞 > 实现；报告 D1/D2 已披露（N3） |

## 8. 非阻塞问题（不改变 PASS 结论）

1. **N1 报告 §4 #2/#3 计数过期**：实测 834/345，报告写 814/340。建议在 `Context-Management-Contract-Ctx-P3.md` §4 更正并注明“测试补齐后复跑”，避免后续审计误判回归。
2. **N2 报告 §1 item 6 文档引用**：写 “CONTRACTS.md §2.1/§8.4”，实际改 `§7.12` 与 `§8.4`；§2.1 无需改。建议改引用。
3. **N3 计划 §5 勾选与偏差披露的落差**：计划第 2/3 条勾选 `[x]`，而实现按 D1（digest 写 manifest 未写 checkpoint）、D2（未使用 `ContextSourceUnavailable`）取舍；报告 §6 已如实披露，但计划文本仍读作“已按原方案实现”。建议在计划勾选处加注“见报告 §6 D1/D2 偏差”，或在 §19 已知事项登记。
4. **N4 任务清单 D 项失败码预期与实现/重写后契约不一致**：清单预期“跨重启 digest 不一致走 `context_baseline_changed`”；实测实现与**本批重写后的** `CONTRACTS.md` §8.4 均为 `invalid_context_sources`（fail-closed、Run FAILED、无静默复用；HEAD 契约无 `context_baseline_changed` 用于 registry digest 的要求）。这是“清单预期 vs 契约文本”的分歧，不是运行时安全问题；建议 Lead/ADR owner 裁决以哪一方为准（可更新清单措辞，或在后续批次把 digest 变化并入基线变更语义）。
5. **N5 测试覆盖缺口（建议 Ctx-P6/P7 补）**：①恢复 tamper 测试仅 helper 级（`test_p5_context_contribution.py:457` 直接调 `_restore_context_baseline`），无 Journal 篡改 + 跨重启的 E2E；②`build_host(contributor_rules=…)` 无 Host→Run 端到端测试（仅 composition 单测 + 探针手工 kernel）；③同进程动态改 registry 不支持（设计约束，非缺陷）。
6. **N6 报告行号锚点与 1 行级偏移**：测试锚点取首个断言行、`builder.py` 注释标 `:770-772` 实为 `:771-772`；属可读性风格，无需必修。
7. **N7 门禁耗时差异**：pytest 197.83s（报告）vs 160.02s（实测），计数完全一致；环境差异，无动作。
8. **N8 全库 ruff 既有问题未复跑**：`ruff check .` 50 errors 全在 `backend/benchmarks/concurrency/*`、`ruff format --check .` 既有 panic；本批门禁范围为 `src tests`（全绿）。与 Lead 已知状态一致，记录备查。

## 9. 未验证项与限制

- **首跑 FAIL 历史不可复现**（树已修复）：只能以报告自述 + 计数自洽 + 代码修复存在作为间接证据（§4.1）。
- **真实 Provider / SSE 缓存未运行**：沿用 C1–C5 NOT RUN 口径（报告 §6 如实标注），本批不改变该结论。
- **Journal 篡改跨重启 E2E 不存在**（N5①）；生产可达性由探针 D8 的 patch 方式证明。
- **memory 源“不被静默丢弃”（SUMMARY B01-1）未定位到独立命名用例**：由 `tests/harness/acceptance`/`security`/`lifecycle` 全量通过与全量门禁间接覆盖，未单独取证。
- 未验证真实“规则版本变化”跨进程重启（依赖 durable journal；InMemory 侧已验证；进程重启不在本批测试范围）。

## 10. §19 建议状态

- **维持 Ctx-P3 “完成”**（`docs/contracts/context-management-v1.md:861`）。行内证据与实测一致（11 注册/绑定测试 + 4 内核绑定 + 5 端到端/恢复；`check.py --batch Ctx-P3` 全 PASS、1885/4、GATE_EXIT=0）。
- 可选：若报告不改 N1，建议在 §19 已知事项追加一句“Ctx-P3 报告 §4 #2/#3 计数以复核实测 834/345 为准”，避免下游引用过期数字。

## 11. 结论与建议下一步

- **Ctx-P3 可接受（PASS）**：注册元数据绑定、零贡献者字节级兼容、Runtime 接线与恢复核对、门禁与文档同步总体真实且可复现；没有发现阻塞缺陷、静默失败或安全边界削弱。
- 建议下一步：① 修正报告 N1/N2（一分钟级文档修正）；② Lead 裁决 N4 的失败码措辞（契约 vs 清单）；③ 进入 Ctx-P4 前把 N3 的计划注记与 N5 的恢复 E2E/`build_host` 端到端测试列入后续批次；④ 本批不改实现、不 commit（符合 AGENTS.md 与任务约束）。
