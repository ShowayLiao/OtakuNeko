# Ctx-P2 独立复核：Builder 插槽化与 `context-input-v6`

- 批次：Ctx-P2（`docs/superpowers/plans/2026-12-09-context-management-v1.md` §4）
- 复核任务：共享任务 `task-7`（阻塞依赖 `task-6` 已完成）
- 复核者：ctx-reviewer（独立于实现者 ctx-implementer-2）
- 日期：2026-12-09
- 基线：HEAD `bde3333`（分支 `refactor/unified-tool-registration`），工作树**未提交**
- 实现产物：`backend/src/harness_core/context/builder.py`（+182/−55）、`backend/tests/harness/context/{__init__.py,test_context_management_v1_slots.py}`（新增，475 行/15 测试）、`backend/tests/harness/fixtures/contracts/vertical_slice.json`、`backend/tests/harness/acceptance/test_core_v2_reasoning_context.py`、`backend/scripts/batches.json`（36 条）、`docs/reports/Context-Management-Contract-Ctx-P2.md`
- 规范依据：ADR-0038 决策 2/5/6/10/17/18；契约 §3/§6/§9/§10/§13/§19；计划 §1/§3/§4/§10/§11
- 复核方式：只读实现 + 独立对照探针（用 `git show bde3333:...builder.py` 载入旧 builder 做新旧逐项对比）+ 亲自复跑报告命令与统一门禁；**未修改任何实现文件、未 commit**（仅在本机 `backend/.artifacts/` 下写探针脚本，Git 已忽略）

## 1. 结论总览

| 项 | 检查点 | 结论 |
| --- | --- | --- |
| A | 契约/计划一致性：8 注入位置与 ADR-0038 冻结集合一致；static/semi/dynamic 槽位落点正确；默认路径与 HEAD `bde3333` 逐块等价 | **PASS** |
| B | 排序正确性：`(injection_point, order, source 标识)` 全序稳定确定；同 order 以 source_id 决胜；重复来源拒绝；非法 placement fail-closed、不静默吞掉 | **PASS** |
| C | 零回归：`evaluate()`/`build()` 共享同一 `_plan`；裁剪优先级、`required_history_refs`、工具配对、预算判定不变（除 hash policy 版本） | **PASS** |
| D | hash/golden：`context-input-v6` 唯一来源；仅 policy 常量（+消息顺序）影响 hash；fixture/断言更新完整且未弱化 | **PASS**（报告 2 处措辞不精确，非阻塞） |
| E | 测试质量：8 位置、非法输入、决胜、默认等价、重复来源均有真实断言；无误导性弱断言 | **PASS**（覆盖缺口见 §6，非阻塞） |
| F | batches.json：Ctx-P2 居末、36 条、格式一致、required_files 存在、required_tests 可被 check.py 解析执行 | **PASS** |
| G | 报告真实性：命令/退出码/计数可复现；偏差未粉饰；契约 §19 与计划 §4 已同步且描述准确 | **PASS** |
| H | 实测：定向测试、组合回归、ruff check、ruff format、mypy、`check.py --batch Ctx-P2` | **PASS**（全 PASS；含 1 项环境阻塞已归因，见 §5） |
| I | 安全/架构：未新增模块/DB/Service；builder 无外部副作用；未发送静态内部元数据；无越权 authority 通道 | **PASS** |

**阻塞问题：0。Ctx-P2 可接受。** 建议契约 §19 维持“完成”。非阻塞建议见 §6。

## 2. A — 契约/计划一致性

**A1. 8 个注入位置与 ADR-0038 冻结集合一致。**

- ADR-0038 决策 2 冻结 8 个 `InjectionPoint`；契约 §6（`docs/contracts/context-management-v1.md:817`）要求 Builder 按 8 位置显式段槽装配并 fail-closed。
- 实现 `ordered_sequence()`（`backend/src/harness_core/context/builder.py:646-696`）的槽位顺序与契约/计划声明完全一致：`static.system.before → instruction → static.system.after → static.tools.extensions → semi_static.before_history → history turns（按索引）→ semi_static.after_history → dynamic.before_user_input → current → dynamic.after_user_input → reference_blocks → tool_blocks → 默认 memory → 默认 fragments → dynamic.append`。
- 独立探针（非仓库测试）构造 14 块、8 位置各插入一个 fragment/memory，实测输出顺序与声明逐项一致，见 §4 输出 `PASS 8 injection points produce the declared total order`。

**A2. 默认路径与 HEAD `bde3333` 逐块等价。**

- 用 `git show bde3333:backend/src/harness_core/context/builder.py` 提取旧 builder，独立构造 15 个场景（最小、history、observations、references、memory、fragments、source_versions、kitchen-sink、紧预算裁剪、protocol exchange、exchange+source_versions、build_inference 等），新旧 builder 同输入对比：块身份/顺序/内容、预算与警告、错误语义全部相同；**唯一差异是 `hash_policy_version` 记号**（旧 `context-input-v2/v3/v4/v5`，新 `context-input-v6`），对中和 policy 记号后的 payload 独立重算 digest 相同。
- 见 §4 `A. default path: HEAD(bde3333) vs current` 15/15 PASS，含 `s12-uncontainable`（错误文本逐字相同）与 `s11-evaluate-kitchen`（assessment 逐字段相同）。
- 新测试 `test_default_build_keeps_legacy_block_order`（`test_context_management_v1_slots.py:206`）亦逐块断言默认顺序，并断言显式 `source_rules=()` 与默认产出相同 `snapshot_hash`（:245-255）。

**A3. static / semi-static / dynamic 槽位语义。**

- `_STATIC_LIFECYCLES = {global, profile}`、`_SEMI_STATIC_LIFECYCLES = {global, profile, session, run}`（`builder.py:51-59`）；校验逻辑 `builder.py:98-113`。STATIC 要求 lifecycle∈{global,profile} **且** update_policy=FROZEN；SEMI_STATIC 要求 lifecycle∈{global,profile,session,run}；dynamic 位置无额外 lifecycle 约束。探针与新增测试（:286/:297/:312）均 fail-closed。

## 3. B — 排序正确性

**B1. 全序稳定、确定性。**

- 排序键见 `builder.py:646-696`：段槽序 → 同槽内 `(rule.order, rule.source_id)`；history turns 按 turn 索引排序。
- 探针：同一输入重复构建 hash 相同（`PASS repeated build is deterministic`）；规则输入顺序反转后 hash 相同（`PASS rule iteration order does not affect the snapshot`）；同 order 两个 memory 候选按 source_id 决胜（`memory:a` 在 `memory:b` 前）；数字 order 升序（`low` 在 `high` 前）。新增测试 :258 覆盖决胜。

**B2. 重复来源/重复规则拒绝。**

- 同一来源经 memory 与 fragment 两条路径装配仍由既有校验以 `ValueError` 拒绝（新测试 :368，为既有语义保留，非本批新增通道）；`source_rules` 内重复规则由 `_validate_source_rules` 拒绝（`builder.py:90-91`；探针 `duplicate context source rule: memory:memory:pref-1`；测试 :349）。

**B3. 非法 placement fail-closed，错误类型与语义合理。**

- 统一抛 `ContractValidationError`（`harness_core.contracts.codec`），不静默吞掉。探针独立复现 8 类：
  - 非 `ContextSourceRule` 值：`source_rules must contain ContextSourceRule values`
  - 重复规则：`duplicate context source rule: memory:memory:pref-1`
  - 固定协议来源（user_input）：`context source position is fixed and cannot be moved: user_input:input`
  - 固定协议来源（history，实际存在时）：`context source position is fixed and cannot be moved: session_history:history:0`
  - 未知来源：`unknown context source rule: memory:not-present`
  - STATIC 但 lifecycle=session：`static context placement requires a global or profile source`
  - STATIC 但 update_policy≠FROZEN：`static context placement requires a frozen source`
  - SEMI_STATIC 但 lifecycle=call：`semi-static context placement requires a session or wider source`
- 校验顺序为“非 Rule → 重复 → 固定 → 未知 → STATIC lifecycle → STATIC policy → SEMI lifecycle”（`builder.py:87-115`）；固定位置先于未知判定，因此“移动固定来源”总能得到明确的 fixed 错误。

## 4. C — 零回归

**C1. `evaluate()` 与 `build()` 共享同一 `_plan`。**

- `build()`（`builder.py:272-311`）→ `_assemble()`（:343-381）→ `_plan()`（:380）；`evaluate()`（:441-479）直接 `self._plan(...)` 并返回 `.assessment`。探针 `s11-evaluate-kitchen` 显示新旧实现对同一输入 assessment 逐字段相同；新增测试 :425 断言 `build_metadata["budget_assessment"]` 与 `evaluate()` 的 estimated/required/untrimmed/deterministic_actions 相等。

**C2. 裁剪优先级、`required_history_refs`、工具配对、预算判定不变。**

- builder diff 的删除行仅为：旧 4 个 policy 常量、`_uses_exchange_fields`、旧内联 `ordered()`/`block_cost`/`untrimmed_blocks` 构造与旧 hash policy 选择逻辑；裁剪循环（`builder.py:772-899`）逻辑保留，仅改调用新装配函数。
- 探针场景 `s9-trim`、`s10-protocol-exchange`、`s13-build-inference` 在旧/新 builder 下产生相同的 included/excluded/truncation/estimated（中和 policy 后 hash 相同），`s12-uncontainable` 错误文本逐字相同。
- 工具配对校验仍在最终装配后执行（`builder.py:897-899`，实现 :1093-1112）；新增测试 :390 覆盖“放置到 `dynamic.before_user_input` 不拆 assistant/tool 配对、单独 tool 结果仍拒绝”。
- 成本缓存（`builder.py:705-717`，`block_costs[id(block)]`）不改变评估：渲染/裁剪通过 `_recontent→_block` 生成新对象（:1020-1032），缓存键不会命中被改写的旧块；探针 `PASS placement does not change budget math or evaluation`（estimated 5508 两侧相同、included/excluded/truncation 排序后相同）；紧预算下 `PASS trimming keeps placements slot-correct and budget-invariant`（`placed_at=3 < input_at=4`，included/excluded 与未放置一致）。

## 5. D — hash 与 golden

**D1. `context-input-v6` 唯一来源。**

- 常量 `CONTEXT_INPUT_HASH_POLICY_VERSION = "context-input-v6"`（`builder.py:48`），只被 `hash_inputs()`（:966）与无参 `_hash_policy_version()`（:1082-1090）引用；仓库 `src/tests/scripts` 全部 `context-input-v*` 字面量仅剩 `builder.py:48` 与 6 条测试断言（5 处 acceptance + 2 处新测试，均 v6），旧 `v2/v3/v4/v5` 字面量已不存在（grep 证据）。
- 旧/新口径：HEAD `bde3333` 在探针 15 个场景中确实产生全部四种旧 policy 记号 `[v2,v3,v4,v5]`（按 exchange 字段/source_versions 组合选择），新实现全部 `v6`。证明“旧 per-feature 口径消失、统一为单一 v6”。

**D2. 仅 policy 常量影响无 placement 路径的 hash。**

- 中和 `hash_policy_version` 后，新旧 `hash_inputs` payload digest 逐场景相同（探针 15/15）；即无 placement 场景的 hash 变化仅来自 policy 记号，**没有隐藏的 payload 字段/顺序变化**。
- 旧 `hash_inputs`（`.artifacts/head_builder.py:823-845`）本就 `ContextMessage` 恒构造全部投影字段、`to_dict()` 只省略空值；即旧实现的 v2/v3/v4/v5 是 **policy 记号按特性选择**，payload 形状并未变化。报告 §3.2（`docs/reports/...-Ctx-P2.md:116`）“旧实现……投影字段按需进入 payload”的措辞与该事实不符（**非阻塞，建议修正措辞**，见 §6 N1）。
- placement 影响 hash 的路径只有 `messages` 列表中的消息顺序（`builder.py:958-984`）；placement 元数据字段保持 `None`、不序列化（新测试 :203；探针 `non-null=[]`），未改变块内容与 trust。

**D3. fixture 与断言更新完整、未弱化。**

- `vertical_slice.json`：仅 `:412` `context_snapshot.snapshot_hash` 一行变化，`sha256:bd56a5aa78…c632` → `sha256:1d766dbdd…05f3`；探针用 `ContextSnapshot.from_dict` + `ContextBuilder.hash_inputs` 独立重算 = `1d766dbd…05f3`，且任何旧 policy 摘要都不匹配；round-trip 一致。
- `test_core_v2_reasoning_context.py`：`git diff -U0` 仅 5 行期望值变化（`:77/:200/:222/:353/:365`），仍是完整等值断言 `== "context-input-v6"`，未放宽为前缀/存在性断言；断言形式未改。
- `test_batch08_snapshot.py` 未修改（不在 `git status` 修改列表），其断言为“重算 `hash_inputs` 等于快照 hash”，v6 下继续通过（定向运行含该文件，41 passed）。
- `context_source_manifest_w9.json` 未修改（不在工作树变更中），不参与 snapshot hash 断言。

## 6. E — 测试质量

- 新增 `backend/tests/harness/context/test_context_management_v1_slots.py`：475 行、15 个 `test_*` 函数 + 包标记 `__init__.py`（46 B）；命名符合仓库 `tests/harness/**` 惯例；check.py 会执行该目录（`tests/harness` 全量）。
- 报告 §2.2 给出的 15 处行号（171/206/258/286/297/312/327/336/349/359/368/390/425/447/468）与实际文件逐项核对一致。
- 覆盖情况：
  - 8 位置：`test_every_injection_point_accepts_a_placed_source`（:171）一次性断言完整 12 块全序，并断言 `block.injection_point is None`（:203）；每个位置实际被放置一个 fragment（探针另以 memory+fragment 双类型、14 块独立复核）。
  - 非法输入：非法值（:359）、重复规则（:349）、固定来源（:336）、未知来源（:327）、STATIC lifecycle/policy（:286/:297）、SEMI lifecycle（:312）、动态放置拆配对（:390）均 `pytest.raises(ContractValidationError, match=...)`，非空断言。
  - 决定性：同 order 以 source_id 决胜（:258）。
  - 默认等价：逐块旧顺序 + 显式空规则同 hash（:206/:245-255）。
  - 重复来源：memory/fragment 同源仍 ValueError（:368）。
  - 一致性：evaluate/build 计划一致（:425）、放置不改预算判定（:447）、单 v6 断言（:468）。
- 质量缺口（非阻塞）：无“字节级 `hash_inputs` payload / 与 HEAD 旧 builder 等价”的仓库内断言（本次由独立探针补足）；无 PROFILE/RUN 半静态**成功**用例（仅覆盖拒绝 call）；`test_every_injection_point` 只使用 fragments；多数 `match=` 为子串断言。建议 Ctx-P3/P7 补一条跨版本等价断言或引用本审计探针。

## 7. F — batches.json

- 条目：`backend/scripts/batches.json:1221-1241`，`{"id": "Ctx-P2", "required_files": 11 项, "required_tests": 3 项}`；位于 `batches` 数组末尾；与既有条目键集一致（既有 34 条为 `{id, required_files, required_tests}`，Batch16 为 `{id, required_files}`，为历史既有差异）。
- 全量 36 条、id 唯一、Ctx-P2 为最后一条（探针 D 段 PASS）。
- `required_files` 11 项全部存在：`scripts/batches.json`、`src/harness_core/context/builder.py`、`tests/harness/context/__init__.py`、`tests/harness/context/test_context_management_v1_slots.py`、`tests/harness/fixtures/contracts/vertical_slice.json`、`tests/harness/acceptance/test_core_v2_reasoning_context.py`、`tests/harness/contracts/test_batch08_snapshot.py`、契约/ADR/计划/本报告。`docs/` 等按仓库根解析，其余按 `backend/` 解析（`backend/scripts/check.py:82-86`），与条目写法一致。
- `required_tests` 3 个斜杠路径全部存在且能被 check.py 解析、由 JUnit 校验实际执行（`check.py --batch Ctx-P2` 的 `[PASS] required tests executed`；探针 `bad=[]`）。
- 报告 §2.4 引用行号 `:1221-1241` 与实际一致。

## 8. G — 报告真实性

按报告 §4 表逐条复跑（cwd=`backend/`，`UV_CACHE_DIR=backend/.uv-cache`，`uv run --locked`），结果与报告主张一致：

| # | 报告命令（摘要） | 我的实测 | 报告主张 | 结论 |
| --- | --- | --- | --- | --- |
| 1 | pytest `tests/harness/context` + acceptance/reasoning_context + `tests/harness/contracts` | 739 passed, 2 skipped，exit 0 | 同 | 一致 |
| 2 | `ruff check src tests` | All checks passed，exit 0 | 同 | 一致 |
| 3 | `ruff format --check src tests` | 786 files already formatted，exit 0 | 同 | 一致 |
| 4 | `mypy src/harness_core` | no issues in 106 source files，exit 0 | 同 | 一致 |
| 5 | `ruff check .` | exit 1，Found 50 errors，全部 `benchmarks/concurrency/*` | 同（既有问题） | 一致 |
| 6 | `ruff format --check .` | exit 101，panic `Annotation range 0..40043 beyond buffer 40039` | 同（既有问题） | 一致 |
| 7 | 定向格式（builder + 新测试目录 + acceptance） | 4 files already formatted，exit 0 | 同 | 一致 |
| — | `check.py --batch Ctx-P2` | exit 0，GATE_EXIT=0，11 阶段全 PASS，1865 passed/4 skipped（实测 199.72s；报告记 196.35s，仅为运行时长差异） | 同 | 一致 |

- 偏差与 NOT RUN 清单（报告 §6）如实，包括：placement 尚未接线生产调用方、`Sequence` vs `Mapping` 类型取舍、placement 不持久化、`build_inference` 无通道、真实 Provider/缓存/Runtime 端到端未验证、门禁可信度 B09-2/B10-1。
- 契约同步已核对：`docs/contracts/context-management-v1.md:810/811/817/824/825/849/860` 的 Ctx-P2 状态行与 §19.1 `Ctx-P2 … 完成 … GATE_EXIT=0，1865 passed / 4 skipped` 与实测一致；计划 `:52-55` 四条勾选均为 `[x]` 且描述与实现对应。
- 未发现伪报或把环境问题冒充代码 PASS 的情况：本地 pytest 若不带 `--basetemp` 会命中 `backend/pytest-of-<USER>` 陈旧 ACL（既有环境问题，P1 审计已归因），报告明确标注为环境问题并给出 `--basetemp` 复现方式；`check.py` 自带 `.artifacts` basetemp 不受影响。

## 9. H — 实测命令与退出码

均为实际运行结果；`backend/` 下 `$env:UV_CACHE_DIR = (Join-Path (Get-Location) '.uv-cache')`，`uv run --locked python ...`，未申请沙箱升级。

| 命令 | 退出码 | 结果 |
| --- | --- | --- |
| `python -m pytest tests/harness/context tests/harness/acceptance/test_core_v2_reasoning_context.py tests/harness/contracts/test_batch08_snapshot.py -q --basetemp=.artifacts/pytest-audit-ctxp2 -p no:cacheprovider` | 0 | 41 passed |
| 报告 #1 原命令（`... tests/harness/contracts`） | 0 | 739 passed, 2 skipped in 7.33s |
| `python -m ruff check src tests` | 0 | All checks passed! |
| `python -m ruff format --check src tests` | 0 | 786 files already formatted |
| `python -m mypy src/harness_core` | 0 | no issues found in 106 source files |
| `python -m ruff check .` | 1 | 50 errors（全部 `benchmarks/concurrency/*`，HEAD 既有 lint 债，本批未触碰） |
| `python -m ruff format --check .` | 101 | ruff panic（既有，同上） |
| `python -m ruff format --check`（builder + `tests/harness/context` + acceptance） | 0 | 4 files already formatted |
| 独立审计探针（`.artifacts/audit-ctx-p2/ctx_p2_probe.py`，Git ignored） | 0 | 43 checks, 0 failures |
| `uv run --locked python scripts/check.py --batch Ctx-P2` | 0 | GATE_EXIT=0；11 阶段 PASS；ruff 449 files；mypy 189 files；pytest 1865 passed/4 skipped（199.72s）；wheel/venv/install/import 全 PASS |

4 个 skip 与报告一致：2 个 `test_batch01_contracts.py`（消息 “contract has no schema_version”，在 `batches.json` 顶层 `allowed_skips` 中，非本批引入）+ 2 个 `test_deepseek_thinking_live.py`（需 `HARNESS_LIVE_MODEL_TESTS=1`，NOT RUN）。

环境说明（非阻塞）：直接 `pytest`（不带 basetemp）仍会命中 `backend/pytest-of-<USER>` 陈旧 ACL 的 `PermissionError [WinError 5]`，属既有环境问题，与代码无关；本次统一用 `--basetemp` 规避。`ruff check .` 的 50 errors 与 `ruff format --check .` 的 panic 均位于未清理的 `benchmarks/concurrency/`，`git status` 证明本批未修改该目录；`scripts/check.py` 的 ruff/mypy 阶段只覆盖 Harness 包 + `tests/harness` + `scripts`（`backend/scripts/check.py:280-309`），批次门禁口径不受影响。

## 10. I — 安全/架构

- **未新增模块/DB/Service**：`git status --short -- backend/src` 无新增源文件，`src/harness_core/` 目录结构不变；新增仅为测试包 `tests/harness/context/`（`__init__.py` + 1 个测试文件），不产生生产抽象使用者。
- **builder 无外部副作用**：`builder.py` 仅导入 Harness 内部模块（budget/compaction/provenance/selection/tokens 与 contracts/events）；grep 无 `open`/`requests`/`httpx`/`socket`/`subprocess`/`os.`/`adapters` 使用；只做纯内存装配与 hash 计算。
- **静态内部元数据不发送给模型**：placement 只存在于 Builder 内部装配过程；`ContextBlock` 的 `zone/injection_point/lifecycle/update_policy/...` 保持 `None`（新测试 :203；探针 `non-null=[]`），`hash_inputs`/`messages_from_snapshot`（`builder.py:958-1000`）只用旧 `ContextMessage` 字段重建，不序列化 placement 元数据。
- **无越权 authority 通道**：本批未新增 trust/authority 赋值路径；`ContextSourceRule.authority` 的提权禁止仍由 Ctx-P1 的 `_validate` 承担（本批未改动 `contracts/context.py`），placement 校验只涉及位置/生命周期/更新策略，不修改块 trust（探针归一化后的块内容与 trust 与旧实现一致）。

## 11. 独立对照探针（补充证据，非仓库测试）

- 脚本：`backend/.artifacts/audit-ctx-p2/ctx_p2_probe.py`（Git 忽略，不参与交付/门禁）；方法：`git show bde3333:backend/src/harness_core/context/builder.py` → `.artifacts/head_builder.py`，独立载入旧/新 `ContextBuilder`，同输入对拍。
- 覆盖：A 段 15 个场景 × 6 项子断言（旧/新块身份与内容、build_metadata 除 policy、hash_inputs 重算、中和 policy 的 digest、错误/警告语义）；B 段 8 位置全序、placement 不落元数据、同 order 决胜、数字 order、规则顺序无关、确定性、放置前后 hash payload 内容同一、放置不改预算、8 类 fail-closed、紧预算放置/裁剪一致性；C 段 fixture golden 独立重算与 round-trip；D 段 batches 结构/路径/存在性。
- 结果：`TOTAL 43 checks, 0 failures`，exit 0。关键原始结论：旧 policy 集合恰为 `['context-input-v2','context-input-v3','context-input-v4','context-input-v5']`、新实现恒为 `context-input-v6`；fixture v6 digest 独立重算命中 `1d766dbd…05f3` 且无旧 policy digest 命中；8 位置全序与声明一致、placement 元数据未持久化、`estimated` 放置前后均为 5508。

## 12. 非阻塞建议（不建议因此判 FAIL）

- **N1（报告措辞，建议修）**：报告 §3.2（`docs/reports/Context-Management-Contract-Ctx-P2.md:116`）“旧实现……投影字段按需进入 payload”不准确。事实：HEAD `hash_inputs` 恒构造全部投影字段（`.artifacts/head_builder.py:823-845`），v2/v3/v4/v5 只是 policy **记号**按 exchange/source_versions 存在性选择；payload 形状未变。建议改为“‘policy 记号按特性选择’，payload 形状不变，故可安全合并为 v6”，并补一句“中和 policy 记号后旧/新 digest 相等”的对照证据（可引用本审计 §5/§11）。
- **N2（代码/文档一致性，建议 Ctx-P3/P5 一并处理）**：`untrimmed_blocks = ordered_sequence(...)`（`builder.py:765-769`）未传 `source_rules`，与紧邻注释“exactly what a lossless build would emit”（:742）及报告 §2.1 第 40 行“保证无裁剪投影与最终装配顺序一致”不符（有 placement 时该投影顺序不等于最终顺序）。当前该投影只用于 `cost_of` 求 `untrimmed_input_tokens`（:770），预算与评估结果不受顺序影响（探针已验证放置/未放置 untrimmed 相等），**无行为变更**；但语义上应传入同一 rules 或修正注释/报告措辞，避免后续批次误用该顺序。
- **N3（测试补充）**：仓库内测试没有“旧 builder 对拍/字节级 hash payload”断言、没有 PROFILE/RUN 半静态**成功**用例、`test_every_injection_point` 只用 fragments；建议 Ctx-P3/P7 补一条跨版本等价或 golden payload 断言，或引用本审计探针作为补充证据。
- **N4（行号精度）**：报告 §2.1 “block_cost `:705-737`”实际为 `block_cost` :707-717 / `cost_of` :719-726 / `continuation_cost` :728-734；§4 说明中“`scripts/check.py:44-46`”实际 ruff 调用在 :280-308（`HARNESS_PACKAGES` 定义在 :39-46）。不影响结论。
- **N5（环境债，独立批次）**：`backend/benchmarks/concurrency/` 的 50 条 lint 错误与 `ruff format` panic 为 HEAD 既有问题，建议单独批次清理，不在 Ctx 批次夹带无关重构。

## 13. 未验证项 / 限制

- 真实 Provider 的请求前缀与 prompt cache 命中变化（本地无网络/无收费调用，报告与任务均标 NOT RUN）。
- Runtime/Host 实际传入 `source_rules` 的端到端路径（Ctx-P3 才接线；本批仅有 Builder 单元/一致性验证）。
- placement 与真实长上下文压缩、真实长会话预算的交互（测试仅覆盖判定结果不变）。
- `mypy src` 全量（既有业务包 22 errors/8 files，Ctx-P1 报告已记录；本批按 H 要求只验证 `mypy src/harness_core`）。
- 不带 `--basetemp` 的裸 pytest（既有 ACL 环境问题，非本批代码）。

## 14. 结论

- **Ctx-P2 PASS，可接受**：默认路径与 HEAD `bde3333` 逐块等价（唯一变化为 hash policy 记号）、`context-input-v6` 单一来源、golden/fixture 更新完整且断言未弱化、8 位置全序与 fail-closed 正确、evaluate/build 共享计划、预算/裁剪/工具配对无回归、批次条目与文档同步、门禁全 PASS。
- **阻塞问题：无。** 非阻塞建议 N1–N5 见 §12；其中 N1（报告措辞）与 N2（`untrimmed_blocks` 语义/注释）建议随 Ctx-P3 修正，不影响 Ctx-P2 验收。
- **契约 §19 建议状态**：维持 `§19` / `§19.1` 对 Ctx-P2 的“**完成**”；本审计（`docs/audits/context-management-contract-2026-12-09/05-ctx-p2-review.md`）可作为独立复核证据补充到 Ctx-P2 报告或 §19.1 的 evidence 列（可选，不改变状态）。
- **建议下一步**：进入 Ctx-P3（注册元数据与 Runtime 校验），将 `ContextSourceRule` 接线到注册表/`_contribute_context`；Ctx-P3 设计时注意：`source_id` 身份须保持 `"<kind>:<ref_id>"`（`builder.py:62-69` docstring）、fail-closed 与既有失败码语义（ADR-0033）兼容、规则版本需可识别/可恢复（契约 §19 已知事项），并顺带处理 N1/N2 文档与注释一致性。

---

复核记录：本报告仅基于上述实际命令、diff 与独立探针输出；未修改实现文件、未提交 commit、未清理仓库。探针脚本位于 `backend/.artifacts/audit-ctx-p2/`（Git 忽略），需要复现时可重跑；若后续实现文件变更，本报告的实测结论需重新验证。
