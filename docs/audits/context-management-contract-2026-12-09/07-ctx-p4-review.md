# Ctx-P4 独立复核报告：System Prompt 组件化 / 动态控制信息 / 基线版本 / Adapter 合并

- 复核者：ctx-reviewer（独立复核，未参与实现）
- 日期：2026-12-09
- 基线：HEAD `bde3333` + 未提交 Ctx-P1/P2/P3/P4 工作树
- 约束：只读实现（源码/测试/fixture/`batches.json`/`CONTRACTS.md`/契约文档均未改）、未 commit；唯一写产出为本报告；探针与日志在 `backend/.artifacts/audit-ctx-p4/`（gitignored）。
- 结论：**实现主体通过 A–H；C05b benchmark 基线数据变更判为不可接受（阻塞项 B），建议返工后复核。**

## 1. 复核范围与方法

- 实现 diff：24 modified + 13 untracked（+1872/−173，含 P1–P4 累计）。
- P4 主要文件：
  - `backend/src/harness_core/context/builder.py`（组件化/控制块/基线与预算）
  - `backend/src/harness_core/contracts/context.py`（`InstructionComponent`、manifest 新字段）
  - `backend/src/harness_core/contracts/__init__.py`（导出）
  - `backend/src/harness_core/runtime/engine.py`（Profile 组件、基线与恢复）
  - `backend/src/harness_adapters/model/chat_completions.py`（前导 SYSTEM 合并）
  - 新增测试：`tests/harness/context/test_context_management_v1_instructions.py`（387 行/14 测试）
  - 新增测试：`tests/harness/contracts/test_context_manifest_baseline.py`（171 行/7 测试）
- 规范依据：
  - ADR-0038 决策 3/4/5/6/7/9/13/17/18 及文末「Ctx-P4 落地补记（2026-12-09）」
  - `docs/contracts/context-management-v1.md` §2.1/§2.4/§4/§6/§9/§9.1/§13/§16/§19
  - 计划 `docs/superpowers/plans/2026-12-09-context-management-v1.md` §5/§6/§10/§11
  - `CONTRACTS.md` §2.1/§7.12/§8.4
- 方法：
  - 逐项读实现与测试；
  - 用 `git show bde3333:backend/src/harness_core/context/builder.py` 载入 HEAD builder 做默认路径对照；
  - 独立探针 `backend/.artifacts/audit-ctx-p4/p4_probe.py`（14 项不变式）；
  - C05b 归因/修复可行性探针 `c05b_probe.py` / `c05b_fix_probe.py`；
  - 亲自跑定向测试、基准测试、ruff/format/mypy 与 `scripts/check.py --batch Ctx-P4`。

## 2. 逐项结论（A–I）

| 项 | 结论 | 主要证据 |
| --- | --- | --- |
| A 契约一致性 | **PASS** | `InstructionComponent` 定义、`RUNTIME_CONTROL` 枚举、manifest 新字段、导出、旧 payload 兼容均成立（明细见 §2.1-A） |
| B 零行为回归 | **PASS（附注）** | 默认单字符串路径 provider 可见消息与 HEAD 字节一致；仅 instruction identity ref 变化（预期）；其余无关变化未发现（见 §2.1-B） |
| C 组件化语义 | **PASS** | 确定性排序、kind 唯一、互斥 fail-closed、instruction 源不可移动、Adapter 合并语义均成立（见 §2.1-C） |
| D 动态控制信息 | **PASS** | 控制块离开静态区、位于动态尾部、role/trust/source 合法、build/evaluate 共用 `_plan`、计入预算（见 §2.1-D） |
| E 基线版本 | **PASS** | `baseline_version` 稳定性/三分支原因/`policy_template_version`/legacy 兼容/restore 不误判均成立（见 §2.1-E） |
| F 失败关闭与安全 | **PASS** | 非法组件/互斥/未知字段/trust 违规 raise；未放宽权限边界；无静态指令搬入动态区覆盖安全声明的路径（见 §2.1-F） |
| G 测试真实性 | **PASS** | 真实 Runtime/FakeModel 断言而非空转；独立探针 14/14；门禁 11 阶段 PASS 1909/4（见 §3） |
| H 报告/文档真实性 | **PASS（有差异）** | 报告 §4 计数亲自复现一致；§19/§19.1/plan §6/CONTRACTS/ADR 同步；但 `context-v1` 数据集被改（见 §4、§6、N1–N10） |
| I 范围 | **FAIL（阻塞）** | C05b benchmark 基线数据被修改（域外数据变更）；其余无 P5/P6/P7 实现、无无关重构、无 commit |

### 2.1 逐项证据明细

**A 契约一致性（PASS）**

- `InstructionComponent`/`InstructionComponentKind`：`contracts/context.py:138-258`，frozen/slots/kw_only；
- 字段 `component_id/kind/version/content/schema_version/trust`；`trust` 固定 `trusted_instruction` 且类型校验；
- `source_ref` 由 `instruction:{component_id}:{version}` 派生；`to_dict/from_dict` 拒绝未知字段并支持旧 payload 缺省；
- `SourceKind.RUNTIME_CONTROL`（:71）与 `ContextSemanticType.RUNTIME_CONTROL`（:135）；`SourceRef` 要求 runtime_control 为 trusted_instruction+SYSTEM（:416-422）；
- `ContextSourceManifest`：`contracts/context.py:942-1052`，新增 `lifecycle_registry_digest/selection_policy_version`（P3）与 `baseline_version/baseline_change_reason`（P4）；reason 依赖 version、条件序列化、from_dict 兼容旧 payload；
- 导出：`contracts/__init__.py:63-64,269-270`；
- `INSTRUCTION_REF_ID` 已从 `src/harness_core/context`、`contracts` 完全退出（grep 无匹配），P1 兼容路径未被破坏。

**B 零行为回归（PASS，附注）**

- 探针 `p4_probe.py` 1–2：单字符串 builder 与 HEAD builder 的 provider 可见消息（role/content/trust 等，忽略内部 source）**字节完全一致**；
- 探针 3–6：块数/内容/role/trust 一致；仅首块 `source.ref_id` 由 `instruction:batch02` 变为 `instruction:base:sha256:<前16>`；非 instruction 块 ref 不变；hash 差异仅由该 identity 变化解释；
- hash 口径仍 `context-input-v6`，未升版；
- `acceptance/test_core_v2_reasoning_context.py` diff 仅期望值/role 列表/ref 更新（见 git diff），未弱化断言；
- `vertical_slice.json` 仅 `snapshot_hash` 行保持 `sha256:1d766dbd…05f3`（P2 值，P4 未再改；fixture 无 instruction/control 块）；
- 附注：带指令内容的历史 Snapshot hash 会因 instruction identity 变化而改变，属报告 §3.2 已声明的预期内容变化。

**C 组件化语义（PASS）**

- `builder.py:295-331`：组件字段校验（id 唯一、非 CONFIGURED kind 唯一、与 `system_instruction` 互斥或合成 base）；
- `builder.py:434-452`：每组件一个 STATIC/FROZEN/GLOBAL SYSTEM 块；
- `builder.py:456-521`：动态控制块（retrieved notice/run_budget/controller_notes/continuation）；
- kind 排序 base→profile→trust_boundary→extension_protocol→configured：固定 kind 顺序与声明顺序无关，CONFIGURED 保持声明顺序（探针 9、测试 t2）；
- Adapter `chat_completions.py:795-850`：仅将相邻前导 SYSTEM 消息以 `\n\n` 合并为一条，动态 SYSTEM 保持位置，data 前缀不被破坏；新增 2 个测试（合并为一条 / 单条 system 字节不变）。

**D 动态控制信息（PASS）**

- 控制块固定 dynamic 尾部、`trust=trusted_instruction`、role SYSTEM、`SourceKind.RUNTIME_CONTROL`、ref `control:*`（测试 t8/t9/t13、探针 14）；
- `evaluate` 与 `build` 共用同一 `_plan`（`builder.evaluate` 源码直接委托；`evaluate` docstring 说明）；
- 探针 12–13：build 记录的 `budget_assessment` 与 `evaluate` 返回值一致；控制块计入预算（required 差值 > 0）；
- 既有 continuation/预算测试保持通过。

**E 基线版本（PASS）**

- `engine.py:6741-6750`：`policy_template_version=digest_json({policy_version, instruction_fingerprint})`，非空；
- `engine.py:6785-6963`：digest 含 instruction_fingerprint/profile/visible tool defs/policy template/compaction policy；原因优先级 instruction→tool→rebase；仅主调用写 manifest；`_contribution_manifest_fields` 零贡献者返回 {}；
- `engine.py:6914-6925`：恢复时旧版本无字段不误判、静默变化 raise、有 reason 接受；
- Profile 版本化在 `engine.py:5944-5956`（PROFILE 组件 version=profile.version）；内部摘要/复核 builder 在 `:5251-5265`、`:9069-9084` 显式清空并替换 BASE 组件；
- 测试 `test_context_manifest_baseline.py` t1–t7 覆盖 legacy/DTO/指纹/真实 Run 两次 MODEL_STARTED/helper 恢复/静默变化/摘要调用忽略。

**F 失败关闭与安全（PASS）**

- `InstructionComponent.__post_init__` 拒绝非法 kind/id/version/content/trust；
- builder 互斥与唯一性拒绝；
- placement 规则不能移动 instruction/控制块（测试 t11/t12：`unknown context source rule`、`fixed and cannot be moved`）；
- 伪造 `RUNTIME_CONTROL` fragment 被拒（t14）；
- 控制块 trust 不可由模型内容伪造；P3 来源注册/authority 校验未被削弱。

**G 测试真实性（PASS）**

- manifest t4 为真实 Runtime FakeModel Run；instructions 测试为真实 build；
- 独立探针 14/14 通过（含 HEAD 对照、evaluate/build 一致性）；
- 门禁 11 阶段 PASS 1909 passed/4 skipped，GATE_EXIT=0。

**H 报告/文档真实性（PASS，有差异）**

- 报告 §4 命令亲自复现：§3 表 #2–#7（计数一致）；
- §19/§19.1 行、计划 §6 勾选与落地补记（plan:60-73）、`CONTRACTS.md` §2.1/§7.12/§8.4、ADR 落地补记均已同步；
- `batches.json` 38 条最后 Ctx-P4、19 required_files 全部存在、5 required_tests 可解析；
- 差异记录：C05b 数据集被改（阻塞，见 §4）；D1 表述、行号偏移、计划过度声称等见 §5 N1–N10。

**I 范围（FAIL，阻塞）**

- `backend/evals/harness/datasets/context-v1.json` 被修改 2 行（C05b title/budget），属 benchmark 基线数据变更；
- 其余无 P5/P6/P7 代码、无无关重构、无 commit；`backend/evals/harness/baselines/` 未被修改。

## 3. 实测命令与退出码

均在本机非沙箱、`backend/` 下执行：`UV_CACHE_DIR=backend/.uv-cache`，`uv run --locked python ...`；直接 pytest 使用 `-p no:cacheprovider --basetemp=.artifacts/...` 规避既有 `backend/pytest-of-<USER>` ACL 环境问题。

| # | 命令 | 结果 |
| --- | --- | --- |
| 1 | `uv run --locked python .artifacts/audit-ctx-p4/p4_probe.py` | `TOTAL 14 checks, 0 failures`，EXIT=0 |
| 2 | 定向（context + manifest_baseline + batch09_adapter + run_budget_notice + acceptance reasoning + security p5 + lifecycle contributor） | **115 passed**，0.48s，EXIT=0 |
| 3 | `uv run --locked python -m pytest tests/harness/benchmark/test_context_benchmark.py -q` | **6 passed**，5.31s，EXIT=0（C05b 在当前数据下通过） |
| 4 | `uv run --locked python -m ruff check src tests` | `All checks passed`，EXIT=0 |
| 5 | `uv run --locked python -m ruff format --check src tests` | `789 files already formatted`，EXIT=0 |
| 6 | `uv run --locked python -m mypy src/harness_core` | `Success: no issues found in 106 source files`，EXIT=0 |
| 7 | `uv run --locked python scripts/check.py --batch Ctx-P4` | 11 阶段全 PASS；`1909 passed, 4 skipped in 173.79s`；`overall: PASS`；GATE_EXIT=0 |
| 8 | `uv run --locked python -m ruff check .` | 退出码 1，`Found 50 errors`（均在 `backend/benchmarks/concurrency`，既有问题，非本批范围） |
| 9 | `c05b_probe.py` / `c05b_fix_probe.py` | 见 §4；每次结束校验数据集还原为原 sha |

### 3.1 原始输出摘要

探针 `p4_probe.py`（节选）：

```
PASS legacy single-string path keeps provider-visible message bytes identical
PASS legacy messages differ only in the internal instruction source ref
PASS only the static instruction identity ref changes
PASS explicit synthesized component equals single-string build
PASS component order is deterministic ...
PASS legacy manifest payload round-trips without new keys
PASS build records the same budget assessment evaluate returns
PASS runtime-control block is charged to the budget assessment
PASS runtime-control block rides the dynamic tail as trusted system data
TOTAL 14 checks, 0 failures
```

门禁日志 `backend/.artifacts/audit-ctx-p4/gate.log`（节选）：

```
[PASS] required files
[PASS] ruff check
[PASS] ruff format
[PASS] mypy
[PASS] pytest (1909 passed, 4 skipped)
[PASS] required tests
[PASS] clean install: build wheel
[PASS] clean install: wheel excludes business packages
[PASS] clean install: create isolated venv
[PASS] clean install: install wheel without index
[PASS] clean install: import installed wheel outside repo
overall: PASS
```

## 4. C05b dataset 变更裁决（单列；结论 **B = 不可接受，阻塞项**）

### 4.1 变更事实

`git diff -- backend/evals/harness/datasets/context-v1.json` 仅 2 行（`case_version` 仍为 1）：

- `title`：`预算提示 B（同一轮两次调用，受限窗口 600/180）` → `…960/180`；
- `budget.max_input_tokens`：`900` → `960`。

该 case 自首次加入仓库（commit `a97a4bf`「feat(evals): track context-v1 suite and dataset for CI baseline gate」）起 title 即写「600/180」而 budget 为 900（历史不一致）；HEAD 已提交基线记录显示 C05b **PASS**（11/11 场景 PASS，dataset digest `c16d3add…`），说明 900 在 P3 及之前是**功能性有效**的既有基线口径。

### 4.2 独立复现（临时换入 HEAD 数据、测后还原）

探针 `c05b_probe.py` 先把工作树数据集换为 HEAD 字节（budget 900），跑当前实现，再还原并校验 sha 一致（每次运行结束均 restored 成功，当前工作树 diff 仍为上述 2 行）：

- HEAD 数据 900：C05b **FAIL**，`model_calls=1`，run FAILED `context_capacity_exceeded`；第二次调用未发生；
- 预算 sweep：900/910/920/930/935/936/940/950 全部 FAIL；**955/956/957/958/959/960 PASS**；
- 归因探针（执行计划内省）：第二调用 `required_input_tokens=835`，`allowed=936-156=780` → `required(835) > allowed(780)`；块构成：instruction 94、user 64、tool_result 206、`control:run_budget` 114、tool definition 249、margin 76/44；去掉控制块后 `required=710` 可通过；
- `_run_budget_notice_text` 与 HEAD 文本**逐字相同**（diff 验证）——超支根因是 P4 把原本内联在 instruction 中的通知拆成**独立 SYSTEM 消息**带来的 per-message JSON/wrapper 开销（约 +125 required tokens），不是正文变长或估算错误；
- 修复可行性探针（HEAD 数据 900 + monkeypatch notice 文本，含 marker 以保证 `budget_notice_changed` 断言）：
  - `Run budget: remaining model calls 1.`（37 字符）→ C05b **PASS**（est 523，call_count 2）；
  - `Run budget: remaining model calls=1; answer.`（44 字符）→ **PASS**（est 525）；
  - 56/60/71 字符变体 → 第二调用 FAIL（`model_calls=1`）；
  - 无 marker 的 28 字符文本 → 可容纳但 `budget_notice_changed`=False → FAIL；
  - 结论 bracket：**≤44 字符且含 marker 的 notice 可在 900 通过；≥56 字符不可**（45–55 区间需实现方实测）。

### 4.3 判定

**B = 不可接受（阻塞）**，理由：

1. **A 的前提不成立**：900 并非「本身已失真」——HEAD 已提交基线记录证明旧布局在 900 下 C05b PASS；本次失败由 P4 新布局新增的必需计费导致。title「600/180」的历史不一致只说明标题陈旧，不能证明预算 900 失效。
2. **口径未升级**：修改 benchmark 场景预算/标题后 `case_version` 仍为 1，数据集 digest 由 `c16d3add…` 变为 `0d620df1…`，但未做版本化/基线重录；契约 §16 行明确「context-v1 保留为基线；新增 context-v2」，改动原始基线数据会破坏可比较性。§19 已知事项 10 与 ADR 落地补记只是事后登记「过渡」，不能替代 case/suite 版本升级与基线重录。
3. 因此该改动不属于「benchmark 场景适配」可接受范围；应回滚数据并在实现侧修复，或走显式授权的版本化路线。

### 4.4 最小合规修法（建议，不由复核者实施）

**B1（推荐，可修实现而不改数据）**：

1. 回滚 `backend/evals/harness/datasets/context-v1.json` 两行（title/budget 恢复 600/180、900）。
2. 在 `builder._run_budget_notice_text` 对「仅剩一次模型调用」的终局形态渲染**短通知**（保留 `Runtime budget status`/`remaining model calls` 等 marker，长度经验证 ≤44–50 字符；建议 `Runtime budget status: remaining model calls 1.` 之类，需实测落在 PASS bracket 内）；正常形态通知保持原样，避免丢失工具/步数信息。
3. 同步调整依赖原文的断言：`tests/harness/contracts/test_core_v2_run_budget_notice.py:56-59`（`remaining steps: 1`/`final opportunity to answer`）、`tests/harness/integration/test_core_v2_tool_budget_rejection.py:180`（`Runtime budget status (trusted, authoritative`）等；作为模型可见提示的受控变更在 §19 记录。
4. 重跑 C05b 基准测试（6 tests）+ 定向测试 + 全量门禁，更新 §19 事项 10 与报告 §6 D1（改为「终局通知压缩」，不再引用数据集变更），并确认 1909/4 计数/门禁仍 PASS。

**B2（仅当保留完整通知不可妥协时）**：回滚数据后，把 C05b 预算变更作为**显式规格版本升级**：`case_version 1→2`、dataset/suite 版本记录、按批准流程重录 `backend/evals/harness/baselines/...` 对应基线（当前 §19 事项 10 明确「基线保留为历史参照、不回填」，此路径需 Lead/Owner 明确授权且超出 Ctx-P4 范围）。不建议在 P4 内静默改基线数据。

## 5. 非阻塞发现（N1–N10）

- **N1 报告 §6 D1 表述不精确**：`报告:92` 写「936 限额下 required≈835+reserved156>936」，实际失败条件是 `required(835) > allowed(936-156=780)`；「936 限额」是 `model_context_limit`，不是输入预算。建议改写为「required 835 > allowed 780」。
- **N2 报告行号整体偏移 +1~+5**：如 `builder.py:295`→实际 297、`:322`→324、`:487`→497；`contracts/context.py:179`→181、manifest `:943`→945；报告称 engine 10479 行，实际 10587 行（P4 后）。证据充分但建议校正。
- **N3 计划 §6 过度声称**：`plan:67` 称 Adapter「合并分段 hash」，实际仅按 `\n\n` 合并前导 SYSTEM 消息、无分段 hash；`plan:68` 将 Profile 版本化文件指向 `contracts/profile.py`/`harness_application/assist.py`，实际接线在 `runtime/engine.py:5944-5956`。计划为未跟踪文档，建议修正措辞/路径。
- **N4 测试命名陈旧**：`acceptance/test_core_v2_reasoning_context.py:77` 的 `test_legacy_snapshot_keeps_legacy_hash_policy_and_token_formula` 现断言 `context-input-v6`（P2 起已升 v6），名称与新语义不符。
- **N5 基线恢复仍缺真实 E2E 篡改路径**：`test_context_manifest_baseline.py:121-171` 的 t5–t7 均直接调用 `runtime._restore_context_baseline`（helper 级）；真实 Run 仅覆盖稳定基线（t4）。P3 复核 N5（journal 篡改端到端失败路径）仍未补，非 P4 阻塞。
- **N6 报告「首次门禁 FAIL 仅因报告文件缺失」为自报历史**，当前状态已 PASS；与 `check.py` required_files 存在性检查行为一致，但无法独立复现当时输出。
- **N7 报告 §6 D8「UTF-8/BOM 事故」为自报工具链事件**，代码层无从验证；当前工作树文件编码正常（`builder.py` UTF-8 无 BOM）。
- **N8 控制块容量设计**：`_run_budget_notice_text` 与 HEAD 逐字相同（我 diff 验证），C05b 超支由「拆分消息」的结构性开销导致；设计上可接受（数据回滚后按 §4.4 B1 处理），但建议在 §19 事项 10 如实记录 residue。
- **N9 计划 §6 勾选偏乐观**：`[x]` 已勾但 D1（C05b 数据适配）、D2/D3 偏差只在报告 §6/§19 登记；建议计划补记区注明「D1 待返工」。
- **N10 §19.1 计数与门禁一致**（1909/4 GATE_EXIT=0），无问题；仅提示修复后需同步更新计数/证据行。

## 6. H 项文档同步核对表

| 文档/位置 | 期望 | 复核结果 |
| --- | --- | --- |
| 契约 §19 P4 行（§2.4/§6/§9/§9.1/§13 等） | 更新为已满足+证据 | 已更新（`docs/contracts/context-management-v1.md:808-857` 等） |
| 契约 §19.1 | Ctx-P4 完成记录（计数/GATE） | 已更新（:869，1909/4、GATE_EXIT=0） |
| 计划 §6 | 4 项勾选+落地补记 | 已勾选（plan:67-70，补记 :73） |
| `CONTRACTS.md` §2.1/§7.12/§8.4 | 组件化/动态控制/基线/贡献者字段同步 | 已同步（diff 见工作树） |
| ADR-0038 文末补记 | System Prompt/动态控制/基线/偏差登记 | 已追加（文末「Ctx-P4 落地补记（2026-12-09）」） |
| `batches.json` Ctx-P4 | 末尾、19 files/5 tests、格式一致 | 成立（38 条，required_files 全部存在） |
| `context-v1` 基线数据 | 未修改 | **数据集被改 2 行（阻塞，见 §4）** |
| 无 commit / 无无关改动 | 是 | 无 commit；除 C05b 数据外无越界改动 |

## 7. §19 建议状态

- **不建议维持「Ctx-P4 已完成」**：建议在 §19/§19.1 将 Ctx-P4 标为「**实现完成、验收阻塞：C05b dataset 越界修改待返工（数据回滚 + 终局通知压缩或显式版本化）**」；其余行为（控制块/基线/组件化）验收结论成立。
- 修复后需重跑 C05b 基准测试 + 全量门禁（11 阶段）+ 定向复核本报告 §4.4 项，再更新 §19.1 与 batches 状态；在修复前不应进入 Ctx-P5。

## 8. 未验证项

- 真实 Provider 中途 SYSTEM 更新/缓存影响、真实模型行为（报告已标 NOT RUN；与契约 §19 已知事项 11 一致）。
- `context-v2` 基准场景与 C05a/C05 其他基础设施（不在 P4 范围）。
- 门禁可信度 B09-2/B10-1 的既有结论（P3 复核已引用，未在本轮重验）。
- 报告自报的首次门禁 FAIL 历史与 D8 工具链事故（见 N6/N7）。

## 9. 工作树与交付状态

- HEAD `bde3333`；`git status --porcelain` 37 行（24 modified + 13 untracked），与实现方交接状态一致；
- `backend/evals/harness/datasets/context-v1.json` 仍为本次 2 行变更（阻塞项，待实现方按 §4.4 处理）；
- `backend/evals/harness/baselines/` 未被修改；无 commit；
- 探针/日志：`backend/.artifacts/audit-ctx-p4/`（`p4_probe.py`：14 checks 0 failures；`c05b_probe.py`/`c05b_fix_probe.py`/`engine_dump.py`/`gate.log`），均 gitignored，不影响工作树；
- 本报告：`docs/audits/context-management-contract-2026-12-09/07-ctx-p4-review.md`（本轮唯一写产出；未改实现文件、未改基线数据、未 commit）。
