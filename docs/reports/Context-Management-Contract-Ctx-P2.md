# Context Management Contract — Ctx-P2 报告

- 批次：Ctx-P2（Builder 插槽化与 `context-input-v6`）
- 执行者：ctx-implementer-2
- 日期：2026-12-09
- 工作目录：`.`
- 状态：**完成**：实现、测试、定向验证与统一门禁 `scripts/check.py --batch Ctx-P2` 全部阶段 PASS（`GATE_EXIT=0`，1865 passed / 4 skipped）

## 1. 任务与范围

按 `docs/superpowers/plans/2026-12-09-context-management-v1.md` §4 与 `docs/contracts/context-management-v1.md` §3/§6/§10/§13 推进：

1. `ContextBuilder._plan` 抽出显式“段槽 + placement 全序”：无 placement 时逐块保持旧顺序，有 placement 时按 `(injection_point 顺序, order, source_id)` 全序插入；`evaluate()` 与 `build()` 共享同一 `_plan`。
2. placement 通道取最小方案：`build` / `evaluate` / `_assemble` / `_plan` 新增可选参数 `source_rules: Sequence[ContextSourceRule]`，按块来源标识匹配；不改 `ContextBlock.to_dict`、Snapshot 序列化，不新增持久化字段，不建新模块。非法 placement fail-closed（既有 `ContractValidationError`）。
3. 预计算每块成本并在 `_plan` 内缓存，避免重复估算；裁剪优先级、`required_history_refs`、工具配对校验、预算判定结果不变。
4. `_hash_policy_version` 升为单一 `context-input-v6`；更新 fixture 与 acceptance 测试的 golden 值（只改期望值，不弱化断言）。
5. 新增 8 位置合法插入、非法位置 fail-closed、同 order 以 `source_id` 决胜、默认路径等价、重复来源拒绝、evaluate/build 计划一致等测试。
6. 追加 `scripts/batches.json` Ctx-P2 条目（36 条），写本报告，并同步契约 §19 与计划 §4。

本批明确不做：不接线 Runtime/Host 的注册元数据（Ctx-P3）；不做 System Prompt 组件化（Ctx-P4）；不持久化 placement 元数据（Ctx-P6）；不改既有裁剪优先级与预算判定。

## 2. 变更清单

### 2.1 `backend/src/harness_core/context/builder.py`（+182/-55）

| 位置 | 变更 |
| --- | --- |
| `builder.py:48` | `CONTEXT_INPUT_HASH_POLICY_VERSION = "context-input-v6"`；旧的多版本选择常量（`v2/v3/v4/v5`）与 `_uses_exchange_fields` 逻辑删除 |
| `builder.py:51-59` | 新增 `_STATIC_LIFECYCLES = {global, profile}`、`_SEMI_STATIC_LIFECYCLES = {global, profile, session, run}`，用于 placement 区域/生命周期校验 |
| `builder.py:62-69` | 新增 `_source_key(source) -> str`：`"<kind>:<ref_id>"` 作为每条贡献的规范身份，`ContextSourceRule.source_id` 按此匹配（Ctx-P3 注册表须绑定同一身份，docstring 已注明） |
| `builder.py:72-115` | 新增 `_validate_source_rules(source_rules, *, placeable, pinned)`：非 `ContextSourceRule`、重复规则、移动固定协议来源（instruction/current/reference/tool/history）、未知来源、STATIC 位置但 lifecycle 非 global/profile、STATIC 位置但 update_policy 非 FROZEN、SEMI_STATIC 位置但 lifecycle 为 task/call → 全部 `ContractValidationError`；通过后返回 `dict[str, ContextSourceRule]` |
| `builder.py:272-311` | `build()` 新增 `source_rules` 参数并透传给 `_assemble` |
| `builder.py:343-381` | `_assemble()` 新增 `source_rules` 参数并透传给 `_plan`；Snapshot 构造、`build_metadata["hash_policy_version"]` 取值路径不变 |
| `builder.py:441-479` | `evaluate()` 新增 `source_rules` 参数，仍只调用 `self._plan(...)` 并返回 `.assessment`（与 `build` 共享计划） |
| `builder.py:481-499` | `_plan()` 签名新增 `source_rules`；旧 `_assemble` 中内联的硬编码顺序（原 `builder.py:550-559`，见契约 §19）收敛为 `_plan` 内部段槽 |
| `builder.py:625-644` | 计算 `pinned_sources`（instruction、current、reference、tool、history）与 `placeable_sources`（memory candidates、fragments），调用 `_validate_source_rules` 得到 `rules` |
| `builder.py:646-696` | 新增 `ordered_sequence()`：显式段槽顺序 `static.system.before → instruction → static.system.after → static.tools.extensions → semi_static.before_history → 选中 history turns（按索引）→ semi_static.after_history → dynamic.before_user_input → current → dynamic.after_user_input → reference_blocks → tool_blocks → 默认 memory → 默认 fragments → dynamic.append`；同一位置内按 `(rule.order, rule.source_id)` 排序 |
| `builder.py:698-703` | `ordered()` 统一经 `ordered_sequence(turns=selected, memory_contributions, fragment_contributions)` 生成协议序列 |
| `builder.py:705-737` | `_assemble` 旧内联 `block_cost` 改为局部缓存 `block_costs[id(block)] = (block, cost)`；`block_cost` 只把每块渲染成本 + continuation 成本算一次，`cost_of` 逐次求和；裁剪循环与预算判定使用同一函数 |
| `builder.py:742-770` | `untrimmed_blocks` 改用 `ordered_sequence(turns={全部 full_turns}, memory=渲染后候选, fragments=渲染后片段)`，保证无裁剪投影与最终装配顺序一致 |
| `builder.py:897-899` | 最终 `blocks = ordered()` 后仍执行 `_validate_tool_pairing(blocks)`（工具配对校验未削弱） |
| `builder.py:958-984` | `hash_inputs()`：payload 恒含全部投影字段（`assistant_tool_calls`/`tool_call_id`/`continuation_ref`），`source_versions` 提供时恒含其 `to_dict()`；`hash_policy_version` 来自单一常量 |
| `builder.py:1081-1090` | `_hash_policy_version()` 改为无参、只返回 `"context-input-v6"`；docstring 记录“旧 per-feature v2/v3/v4/v5 拆分由 Ctx-P2 合并” |

`build_inference()`（`builder.py:313-341`）不新增 placement 通道：该入口没有 memory/fragment 的 Host 贡献方，placement 无消费者（YAGNI）；Ctx-P3 若接线再扩展。

### 2.2 `backend/tests/harness/context/`（新增目录）

- `tests/harness/context/__init__.py`：包标记。
- `tests/harness/context/test_context_management_v1_slots.py`（475 行，15 个测试函数）：
  - `test_every_injection_point_accepts_a_placed_source`（:171）：8 个位置各插入一个 memory/fragment 来源，一次性断言完整全序，并断言 `block.injection_point is None`（placement 不进入块元数据/协议）。
  - `test_default_build_keeps_legacy_block_order`（:206）：默认路径逐块断言旧顺序 `instruction → history:0/history:1 → current user → input:reference:ref-1 → assistant/tool exchange → memory → fragment`；另断言显式 `source_rules=()` 与默认产出相同 `snapshot_hash`。
  - `test_same_order_ties_break_by_source_id`（:258）：两个 memory 候选同 `order=5`，输入顺序 b,a，输出 `instruction, memory:a, memory:b, current`（按 `source_id` 决胜）。
  - `test_static_placement_requires_global_or_profile_source`（:286）/ `test_static_placement_requires_frozen_source`（:297）：STATIC 位置的 lifecycle/update_policy 约束 fail-closed。
  - `test_semi_static_placement_rejects_call_scoped_source`（:312）：SEMI_STATIC 拒绝 `call` 作用域来源。
  - `test_placement_rejects_unknown_source`（:327）/ `test_placement_rejects_pinned_protocol_source`（:336）：未知来源、固定协议来源（`user_input:input`）均 `ContractValidationError`。
  - `test_duplicate_source_rule_is_rejected`（:349）/ `test_placement_rejects_non_rule_values`（:359）：重复规则与非法值 fail-closed。
  - `test_duplicate_contribution_paths_are_still_rejected`（:368）：fragment 与 memory 候选同源仍以 `ValueError`（既有“一个来源不得经两条路径装配”校验）拒绝。
  - `test_dynamic_placement_does_not_split_tool_pairing`（:390）：`dynamic.before_user_input` 放置不拆 assistant/tool 配对；只给 tool 结果仍拒绝。
  - `test_evaluate_and_build_share_the_same_plan`（:425）：`build` 的 `build_metadata["budget_assessment"]` 与 `evaluate` 的 estimated/required/untrimmed/deterministic_actions 一致；`snapshot.truncation_actions == tuple(assessment.deterministic_actions)`；hash 版本为 v6。
  - `test_placement_does_not_change_budget_verdict`（:447）：放置前后 required/untrimmed/estimated/deterministic_actions 完全相同。
  - `test_hash_policy_version_is_single_v6_scheme`（:468）：所有入口（含无 exchange / 有 exchange / 有 source_versions）均为 v6。

### 2.3 Golden 更新

| 文件 | 位置 | 旧值 → 新值 |
| --- | --- | --- |
| `backend/tests/harness/fixtures/contracts/vertical_slice.json` | `:412` `context_snapshot.snapshot_hash` | `sha256:bd56a5aa78586cec6de7b46bd8bf690c55767543c5f543163bad721f2c65c632`（v2 口径）→ `sha256:1d766dbddb0be562cd37a4743a127a5a3bb822a138350c8a804dc513eb7c05f3`（v6 口径，用 `ContextSnapshot.from_dict` + `ContextBuilder.hash_inputs` 重算） |
| `backend/tests/harness/acceptance/test_core_v2_reasoning_context.py` | `:77` / `:200` / `:222` / `:353` / `:365` | 期望 `hash_policy_version`：`context-input-v2`、`context-input-v4`、`context-input-v5`、`context-input-v4`、`context-input-v2` → 全部 `context-input-v6`；断言形式未改 |
| `backend/tests/harness/contracts/test_batch08_snapshot.py` | — | 不写死 hash policy 版本，断言“重算 `hash_inputs` 等于快照 hash”；v6 下继续通过，无需改期望 |
| `backend/tests/harness/fixtures/contracts/context_source_manifest_w9.json` | — | 不参与 snapshot hash 计算/断言，未受影响，无需改 |

### 2.4 `backend/scripts/batches.json`（+37）

- 末尾追加 `Ctx-P2` 条目（`scripts/batches.json:1221-1241`）：`required_files` 含 `scripts/batches.json`、`src/harness_core/context/builder.py`、`tests/harness/context/__init__.py`、`tests/harness/context/test_context_management_v1_slots.py`、`tests/harness/fixtures/contracts/vertical_slice.json`、`tests/harness/acceptance/test_core_v2_reasoning_context.py`、`tests/harness/contracts/test_batch08_snapshot.py`、契约/ADR/计划/本报告；`required_tests` 为上述 3 个测试文件（按仓库既有斜杠路径解析规则；`test_batch08_snapshot.py` 实际在 `tests/harness/contracts/`，任务书写作 `acceptance` 为笔误，已按实际路径填写）。
- `batches` 数组现为 36 条；`scripts/check.py --batch Ctx-P2` 按前缀累积执行 Ctx-P1 + Ctx-P2。

### 2.5 文档

- 本报告；契约 §19 相关行与 §19.1 Ctx-P2 状态；计划 §4 四条勾选。

## 3. 旧/新装配顺序与 hash 对照

### 3.1 装配顺序

默认路径（无 placement，逐块等价旧顺序）：

```
instruction → history turns(选中) → current user → reference_blocks → tool_blocks
→ memory_blocks(默认) → fragment_blocks(默认)
```

显式段槽全序（有 placement 时；未放置的 memory/fragment 仍留默认槽位）：

```
static.system.before → instruction → static.system.after → static.tools.extensions
→ semi_static.before_history → history turns → semi_static.after_history
→ dynamic.before_user_input → current user → dynamic.after_user_input
→ reference_blocks → tool_blocks → 默认 memory → 默认 fragments → dynamic.append
```

- 同位置内排序键 `(rule.order, rule.source_id)`：`order` 相同时以 `source_id` 决胜，避免依赖 dict/set 迭代序。
- placement 只允许 Memory 候选与 `ContextFragment` 来源；instruction、current user、reference、tool、history 为协议固定位置，不可移动（fail-closed）。
- STATIC 位置要求来源 lifecycle ∈ {global, profile} 且 update_policy=FROZEN；SEMI_STATIC 要求 lifecycle ∈ {global, profile, session, run}；越权拒绝。
- `dynamic.before_user_input` / `dynamic.after_user_input` 只锚定 current user 消息，不拆 assistant/tool 配对；最终装配仍过一次 `_validate_tool_pairing`。
- 位置仅是内部装配元数据：不写回 `ContextBlock`（新测试断言 `injection_point is None`），不进入 `to_dict`/Snapshot 序列化。

### 3.2 Hash policy 对照

| 场景 | 旧 `hash_policy_version` | 新 |
| --- | --- | --- |
| 无 exchange 字段、无 source_versions（legacy） | `context-input-v2` | `context-input-v6` |
| 含 assistant/tool exchange 投影字段 | `context-input-v4` | `context-input-v6` |
| exchange + `source_versions` | `context-input-v5` | `context-input-v6` |

旧实现的 v2/v3/v4/v5 是 **policy 记号按特性（exchange/source_versions 是否存在）选择**，payload 形状未变（`hash_inputs` 恒构造全部投影字段，`to_dict()` 只省略空值），因此可安全合并为单一 v6；新实现 payload 恒含全部投影字段与（提供时）`source_versions`，块顺序（固定段槽 + placement）参与 hash。独立审计探针证据：中和 policy 记号后旧/新 digest 相等（见 `docs/audits/context-management-contract-2026-12-09/05-ctx-p2-review.md` §5/§11）。golden 对照：`vertical_slice` snapshot hash `bd56a5aa…c632` → `1d766dbd…05f3`（见 §2.3）；acceptance 5 处版本断言 → 全部 v6（断言未弱化）。

## 4. 验证记录

环境：`cd backend`；`UV_CACHE_DIR=backend/.uv-cache`；全部 `uv run --locked`；解释器 `backend/.venv/Scripts/python.exe`（exit 0）。

| # | 命令 | 退出码 | 结果 |
| --- | --- | --- | --- |
| 1 | `python -m pytest tests/harness/context tests/harness/acceptance/test_core_v2_reasoning_context.py tests/harness/contracts -q -p no:cacheprovider --basetemp=.artifacts/pytest-ctxp2` | 0 | PASS：739 passed, 2 skipped（2 skip 为 `batches.json` `allowed_skips` 中既有 batch01 契约用例，非本批引入） |
| 2 | `python -m ruff check src tests` | 0 | PASS：All checks passed! |
| 3 | `python -m ruff format --check src tests` | 0 | PASS：786 files already formatted |
| 4 | `python -m mypy src/harness_core` | 0 | PASS：no issues found in 106 source files |
| 5 | `python -m ruff check .` | 1 | **FAIL（既有问题，非本批引入）**：50 errors 全部位于 `backend/benchmarks/concurrency/*`（`aggregate.py`/`instrument.py`/`report.py`/`runner.py`/`scenarios.py`/`system.py` 的 E501/UP035/I001/F401/SIM 等）；本批未触碰该目录 |
| 6 | `python -m ruff format --check .` | 101 | **FAIL/崩溃（既有问题，非本批引入）**：`ruff` 在 `benchmarks/concurrency` 文件上 panic（`Annotation range 0..40043 beyond buffer 40039`）；定向 `ruff format --check src tests` 与改动文件均 PASS（见 #3） |
| 7 | 定向格式检查（builder.py + 新增测试 + acceptance） | 0 | PASS：4 files already formatted（新增测试文件首次检查 1 处不满足，`ruff format` 修正后复检 PASS） |

说明：

- 本地 pytest 直接运行会在 `backend\pytest-of-<USER>` 陈旧临时目录上触发 `PermissionError [WinError 5]`（23 个 setup ERROR，与代码无关）；显式 `--basetemp=.artifacts/...` 后全 PASS。`scripts/check.py` 自带 `.artifacts` basetemp，不受影响。
- `ruff check .` / `ruff format --check .` 的全量路径包含未清理的 `benchmarks/concurrency`，属 HEAD 既有问题；`scripts/check.py` 的 ruff 阶段只覆盖 Harness 包、`tests/harness`、`scripts`（`scripts/check.py:44-46`），故批次门禁口径不受影响。建议后续单独批次清理 benchmarks 的 lint 债，不在 Ctx-P2 夹带无关重构。
- `mypy src` 全量仍会被既有业务包类型问题阻塞（Ctx-P1 报告已记录 22 errors/8 files）；本批范围按 `mypy src/harness_core` 验证 PASS。

## 5. `scripts/check.py --batch Ctx-P2`

实际命令（cwd=`backend/`，`UV_CACHE_DIR=backend/.uv-cache`）：

```powershell
uv run --locked python scripts/check.py --batch Ctx-P2
```

退出码：**0**（`GATE_EXIT=0`）。门禁按前缀累积执行 Ctx-P1 + Ctx-P2。逐阶段 summary：

```
[PASS] required files
[PASS] ruff check (exit 0)
[PASS] ruff format --check (exit 0)        # 449 files already formatted
[PASS] mypy (exit 0)                       # 189 source files, no issues
[PASS] pytest (exit 0)                     # 1865 passed, 4 skipped in 196.35s
[PASS] required tests executed
[PASS] build wheel (exit 0)                # harness_core-0.1.0 sdist+wheel
[PASS] harness wheel excludes business packages
[PASS] create isolated venv (exit 0)
[PASS] install wheel without index (exit 0)
[PASS] import installed wheel outside repo (exit 0)
overall: PASS
```

4 个 skip：2 个为 `batches.json` `allowed_skips` 中既有的 `test_batch01_contracts.py` 用例（“contract has no schema_version”），2 个为 `test_deepseek_thinking_live.py` 的真实模型集成测试（需 `HARNESS_LIVE_MODEL_TESTS=1`，NOT RUN）。本批新增/修改的测试全部在 `tests/harness` 中被执行且 PASS。门禁在代码、测试与文档最终化后运行；其后仅向本报告 §5 追加该结果记录，不改变门禁输入。

## 6. 偏差、风险与未验证项

1. **placement 尚未接线生产调用方**：本批只提供 `ContextBuilder.build/evaluate` 的可选 `source_rules` 参数；Runtime/Host 无调用方传入规则（Ctx-P3 做注册元数据与 Runtime 校验）。因此生产路径行为等价于“无 placement”，仅测试验证了放置语义。
2. **`source_rules` 类型**：任务建议 `Mapping[str, ContextSourceRule]` 或 tuple；实现取 `Sequence[ContextSourceRule]`，按 `rule.source_id == "<kind>:<ref_id>"` 匹配（`builder.py:62-69` 注明身份约定）。效果等价（重复/未知/固定来源均 fail-closed），且不要求调用方先构造映射。
3. **placement 不进入协议/持久化**：`ContextBlock` 的 `zone`/`injection_point` 等可选元数据仍为 `None`（新测试显式断言）；Snapshot 序列化与既有字段不变。持久化/引用级视图在 Ctx-P6。
4. **`build_inference` 无 placement 通道**：该入口没有 memory/fragment 贡献方，placement 无消费者；Ctx-P3 若需要再扩展（YAGNI）。
5. **未验证**：真实 Provider 请求前缀/缓存命中变化（本地无法验证，P7 口径 NOT RUN）；Runtime/Host 实际传入规则的端到端路径（P3）；placement 对真实长上下文压缩与预算的交互（测试只覆盖判定结果不变）；`ruff check .` 全量 lint 债与 ruff format 崩溃（既有 benchmarks 问题，非本批）。
6. **门禁可信度**：沿用契约 §19 已知事项——`docs/reviews/workspace-review-2026-12-07/SUMMARY.md` 的 B09-2（cache 回归门禁恒真）与 B10-1（CI `--suite full` 目录不一致）修复前，批次 PASS 只代表当前门禁口径通过，不自动等同契约达标。
