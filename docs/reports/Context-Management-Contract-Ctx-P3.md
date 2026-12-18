# Context Management Contract — Ctx-P3 报告

- 批次：Ctx-P3（贡献注册元数据绑定与 Runtime 校验）
- 执行者：ctx-implementer-2
- 日期：2026-12-09
- 工作目录：`.`（HEAD `bde3333` + Ctx-P1/P2/P3 未提交改动，不 commit）
- 状态：**完成**（实现 + 定向测试全绿 + ruff/mypy + 独立门禁 `scripts/check.py --batch Ctx-P3` 全阶段 PASS，见 §5）

## 1. 任务与范围

按 `docs/superpowers/plans/2026-12-09-context-management-v1.md` §5、`docs/contracts/context-management-v1.md` §2.3/§5/§5.3/§6/§10/§19 与 `docs/adr/ADR-0038-context-management-contract-v1.md` 决策 5/6/13 推进，把 Ctx-P1 的 `ContextSourceRule` 与 Ctx-P2 的 Builder placement 通道接到真实贡献路径：

1. `ExtensionRegistration.context_rule: ContextSourceRule | None`，point 一致性校验；Host 组装期经 `build_approval_lifecycle(contributor_rules=...)` / `build_host(contributor_rules=...)` 绑定。
2. `ContextSourceRule` 增加 `WILDCARD_SOURCE_ID = "*"`（跳过安全标识符校验）与单一身份函数 `context_source_key(source) -> "<kind>:<ref_id>"`（builder 与 kernel 共用）。
3. `LifecycleKernel`：冻结时计算 `context_registry_digest`；`contribute_context` 把 rule 绑定到实际供应的来源（wildcard 解析为具体 key，concrete 必须恰好匹配一个返回来源）；绑定结果 `LifecycleContributionOutcome.context_rules` 返回给 Runtime。
4. `AgentRuntime._contribute_context` 把绑定规则传给 `ContextBuilder.build/evaluate` 的 `source_rules`；Builder 既有 `_validate_source_rules` 负责位置/生命周期/越权 fail-closed（本批不重复实现，只做接线与 digest）。
5. `ContextSourceManifest` 增 `lifecycle_registry_digest` 与 `selection_policy_version`，**仅在存在 `context.contribute` 注册时**序列化（零贡献者字节级保持 P2 形态）；恢复时核对。
6. 新增/扩展测试；追加 `scripts/batches.json` Ctx-P3 条目（第 37 条）；同步契约 §19/§19.1/§2.3/§5/§5.3/§6/§10、计划 §5、`CONTRACTS.md` §7.12/§8.4；处理 P2 复核 N1/N2。

本批不做：System Prompt 组件化（Ctx-P4）、Snapshot/Checkpoint 持久化（Ctx-P6）、L1/L2/L3（Ctx-P5）、真实 Provider 运行；不改 Ctx-P2 的 hash policy（仍 `context-input-v6`）。

## 2. 变更清单（file:line）

### 2.1 `backend/src/harness_core/contracts/context.py`（+286/−1，1727 行）

| 位置 | 变更 |
| --- | --- |
| `:176` | `ContextSourceRule.WILDCARD_SOURCE_ID: ClassVar[str] = "*"`；`:192` wildcard 跳过安全标识符正则（其余字段校验不变） |
| `:320-330` | 新增 `context_source_key(source: SourceRef) -> str`：`"<kind>:<ref_id>"`，非法输入抛 `ContractValidationError`；docstring 注明所有注册/placement/绑定必须复用它 |
| `:870-871` | `ContextSourceManifest` 增 `lifecycle_registry_digest: str = ""`、`selection_policy_version: str = ""`（空 = 未记录） |
| `:888-891` | 两字段仅在非空时做 `require_non_empty_str` 校验（旧快照/无贡献者快照 from_dict 不要求） |
| `:911-914` | `to_dict()` 仅在非空时输出两字段 → 零贡献者 manifest 字节形状与 P2 完全一致 |
| `:934-935`,`:949-950` | `from_dict()` whitelist 接受并回填两字段（缺失回 `""`） |

### 2.2 `backend/src/harness_core/contracts/__init__.py`（+14）

`:57` 导入 `ContextSourceRule`、`:67` 导入 `context_source_key`；`:244-245` 加入 `__all__`（公共契约出口）。

### 2.3 `backend/src/harness_core/context/builder.py`（P2 基础上本批 +2 行）

- `:40` 从 `contracts.context` 导入 `context_source_key`；`:63-70` `_source_key()` 改为委托 `context_source_key()`（消除私有重复身份实现；Ctx-P2 的 `"<kind>:<ref_id>"` 行为不变）。
- `:770-772` 修正 P2 复核 **N2**：`untrimmed_blocks` 注释明确“该投影只用于无损成本估算；placement 只重排块，token 总量与最终装配完全相同”。该投影不参与 hash/预算判定，无行为变更。

### 2.4 `backend/src/harness_core/lifecycle/registry.py`（+44）

| 位置 | 变更 |
| --- | --- |
| `:134` | `ExtensionRegistration.context_rule: ContextSourceRule | None = None`（位于 `handler` 之后，保持既有构造位置兼容） |
| `:136-175` | `__post_init__` 校验：非 `ContextSourceRule` → `LifecycleRegistrationError("context_rule must be a ContextSourceRule")`；非 `context.contribute` 注册携带 rule → `"<point> does not accept a context_rule"` |
| `:182-197` | 新增 `context_extension_digest_input()`：仅覆盖 `extension_id/version/order/required/rule`（handler、请求、贡献内容不进入 digest） |
| `:212-250` | `register()` 增加“具体来源唯一认领”检查：两个 **match 重叠** 的 `context.contribute` 注册不得声明同一个具体 `source_id`（`"context.contribute source is already claimed: <id>"`）；`*` 不占用具体来源 |

### 2.5 `backend/src/harness_core/lifecycle/kernel.py`（+102，1199 行）

| 位置 | 变更 |
| --- | --- |
| `:165-176` | `LifecycleContributionOutcome.context_rules: tuple[tuple[str, ContextSourceRule], ...] = ()`；`__post_init__` 校验元素为 rule 且 `rule.source_id == key`、key 不重复 |
| `:304-314` | 冻结时计算 digest：`digest_json([registration.context_extension_digest_input() for registration in context_registrations])`；无注册为 `None` |
| `:332-341` | 只读属性 `context_registry_digest`；docstring 明确“None 表示无贡献者，默认路径与无贡献 Run 字节一致” |
| `:610` | `contribute_context` 内 `bound_rules: dict[str, ContextSourceRule]` |
| `:680-700` | 每个成功结果后调用 `_bind_context_rule(...)`；返回 `context_rules=tuple(bound_rules.items())` |
| `:1053-1091` | `_bind_context_rule`：无 rule → 通过；wildcard → 认领本次全部 **accepted** 来源；concrete → 返回来源中按 `context_source_key` 恰好一个匹配（0 或多个 → 无效），且必须在本结果 accepted 集合内（被 ref 冲突丢弃的不绑定）。冲突 key → warning `"context_contribution_conflict"` 并跳过 |
| `:1093-1121` | `_record_contribution` 透传 `context_rules`；无效绑定按既有 required/optional 语义：required → `LifecycleCallOutcome.INVALID_RESULT` + `required_failure="context_contribution_invalid"`，optional → warning `"context_contribution_invalid"` |

### 2.6 `backend/src/harness_core/runtime/engine.py`（+80/−20，10479 行）

| 位置 | 变更 |
| --- | --- |
| `:71-89` | 导入 `ContextSourceRule`、`context_source_key` |
| `:6080-6089` | `_contribute_context` 返回 `(fragments, binding_rules, warnings)`；`source_rules = tuple(rule for _source_id, rule in binding_rules)`（kernel 已把 `*` 解析为具体 key，因此进入 Builder 的规则不含 `*`，Builder 的 `_validate_source_rules` 仍会拒绝手工传入的 `*`）；注释说明该约束 |
| `:6147-6169` | Snapshot 装配改为 `build_arguments: dict[str, Any]` + **仅当 `source_rules` 非空**才注入 `source_rules=source_rules`，再 `build(**build_arguments)`：零贡献者路径不向自定义 Builder 传新关键字，保住既有 Builder 兼容（统一门禁首跑两例 `_RecordingContextBuilder` 失败后修复，见 §4.1）；贡献者 placement 参与真实装配 |
| `:6606-6699` | `_contribute_context` 返回三元组并在合并后过滤 `context_source_key`（`:6676-6678`），只保留实际发送来源的规则 |
| `:6701` / `:6763-6778` | `_source_manifest()` 追加 `_contribution_manifest_fields()`：仅当 `lifecycle` 有 `context.contribute` 注册时返回 `{"lifecycle_registry_digest": <digest|"">, "selection_policy_version": SELECTION_POLICY_VERSION}`，否则 `{}` |
| `:6780-6840` | `_restore_context_baseline`：逐条 MODEL_STARTED 收集 `manifest.lifecycle_registry_digest`，Run 内两值不同 → `ContractValidationError("Context lifecycle registry changed during the Run")`；循环后仅当历史 digest 与当前 kernel digest **均非空** 且不同才 raise（旧版本/无 digest 运行不误判）；之后既有 session_order/tool/fragment 校验不变 |

### 2.7 `backend/src/harness_host/composition.py`（+25）

`:233-241` `build_approval_lifecycle(..., contributor_rules: Mapping[str, ContextSourceRule] | None = None)`；`:256-266` 校验 key 必须命名已注册 contributor（`ValueError("contributor rule keys must name a registered contributor: ...")`）且 value 为 `ContextSourceRule`；`:313-314` 组装时按 `contributor.contributor_id` 取 rule 赋给 `ExtensionRegistration`；`:359-401` `build_host(..., contributor_rules=...)` 透传。

### 2.8 测试（3 文件）

- 新增 `backend/tests/harness/context/test_context_management_v1_registry.py`（11 测试）：`:152` 单一身份函数、`:165` wildcard 元数据合法但 Builder 拒绝、`:186` manifest digest 键条件出现/from_dict 兼容、`:206` 重复具体来源注册拒绝、`:216` `*` 不占用具体来源、`:233` digest 只覆盖贡献元数据、`:254` wildcard 绑定全部 accepted、`:271` concrete 必须恰好匹配、`:297` concrete 绑定并保留 authority、`:322` ref 冲突丢弃不绑定、`:341` composition 未知键/类型拒绝。
- 扩展 `backend/tests/harness/lifecycle/test_context_contributor.py`（+92，15 测试）：`:348` digest 属性（无贡献者 None、同配置稳定、有/无 rule 不同）、`:364` wildcard 绑定并解析为具体 key、`:381` concrete 不匹配的 required/optional 语义、`:400` concrete 匹配绑定；helper `_wildcard_rule()`/`_concrete_rule()`。
- 扩展 `backend/tests/harness/security/test_p5_context_contribution.py`（+291，10 测试）：`:333` STATIC_SYSTEM_AFTER+GLOBAL+FROZEN 端到端进入 `messages[1]`（SYSTEM→provider USER→user_input），manifest digest 出现在 `snapshot.source_versions` 与 model_started 事件；`:374` SEMI_STATIC_BEFORE_HISTORY 槽位（短对话无 history 时位于 current 前、工具块后）；`:418` STATIC+SESSION 越权 → Run FAILED `invalid_context_sources` 且无模型调用；`:444` 零贡献者 manifest 保持 P2 形状（无 digest/selection 键）；`:462` 恢复路径：匹配 digest 通过、旧版无 digest 通过、不匹配与前序事件互相矛盾均 raise。

## 3. 关键语义与设计决策

### 3.1 来源身份

`context_source_key(source) = "<kind>:<ref_id>"` 是注册、绑定、placement 的唯一身份（Ctx-P2 builder 的私有 `_source_key` 收敛到契约函数）。`ContextSourceRule.source_id` 对 concrete 规则使用该格式；`*` 仅作为注册元数据通配，**不进入 Builder**。

### 3.2 绑定时机与失败语义

绑定发生在 `contribute_context` 聚合内、结果被接受之后：`accepted` 列表排除被 ref 冲突丢弃的来源，因此“先赢的 ref”不会被后注册者二次绑定。规则不匹配属于 registration result 无效，不是新的安全失败码：required → 既有 `context_contribution_invalid`（聚合 `INVALID_RESULT`，Run 按既有必需贡献失败终止语义处理）；optional → 固定 warning 后继续。未注册来源在结构上不可调用（内核只派发已注册 handler）；composition 对未注册 contributor id 的 rule 直接拒绝；Builder 对未知来源规则 fail-closed（Ctx-P2 已实现，本批未改）。

### 3.3 规则版本可识别（digest 与 selection policy）

- digest = `digest_json([{extension_id, version, order, required, rule}, ...])`，按注册顺序；不含 handler、请求与贡献内容。规则/注册顺序变化 → digest 变化；贡献内容变化（payload）不影响 digest。
- 仅当存在 `context.contribute` 注册时写 manifest：`lifecycle_registry_digest`（空串表示 kernel 存在但 digest 异常的空值兜底，正常非空）与 `selection_policy_version = "recent-turns-v1"`（`harness_core.context.selection.SELECTION_POLICY_VERSION`，既有 history 选择策略版本，P3 只要求可识别，不改选择算法）。
- 恢复核对：Run 内多次 MODEL_STARTED 的 digest 必须一致；重启后当前 registry digest 与历史 digest 必须一致（任一方为空则跳过，兼容 P1/P2 旧运行）。

### 3.4 零贡献者兼容（硬约束）

无 `context.contribute` 注册时：manifest 不新增键 → `context_source_versions` 字节形状与 P2 完全一致；`source_rules=()` → Builder 走默认段槽（逐块等价旧顺序）；`context-input-v6` hash、vertical_slice fixture、reasoning_context/batch08 golden **全部未改**。验证：`tests/harness/acceptance` + `tests/harness/security` 345 passed（复核复跑，见 §4 #3）；`test_zero_contributor_manifest_keeps_the_p2_shape` 显式断言键不存在。

### 3.5 权威与生命周期

- authority 越权仍由 `ContextSourceRule` 构造校验（`TRUSTED_INSTRUCTION` 仅允许 instruction 语义）+ Builder 对 Fragment 信任标签/来源类型的既有拒绝逻辑；本批不新增重复校验。
- lifecycle 位置合法性由 Builder `_validate_source_rules` 按 zone 校验（STATIC 需 GLOBAL/PROFILE+FROZEN，SEMI_STATIC 需 ≥SESSION）；Runtime 只传递规则，不复制该校验。
- 静态/半静态“记录原因/新版本”属 Ctx-P4，本批以 digest 提供“规则集变了”的可识别性。

## 4. 验证记录

环境：`cd backend`；`UV_CACHE_DIR=backend/.uv-cache`；全部 `uv run --locked`；解释器 `backend/.venv/Scripts/python.exe`（exit 0）。

| # | 命令 | 退出码 | 结果 |
| --- | --- | --- | --- |
| 1 | `python -m pytest tests/harness/lifecycle/test_context_contributor.py tests/harness/security/test_p5_context_contribution.py tests/harness/context -q -p no:cacheprovider --basetemp=.artifacts/pytest-ctx-p3-9` | 0 | 51 passed |
| 2 | `python -m pytest tests/harness/lifecycle tests/harness/security/test_p5_context_contribution.py tests/harness/context tests/harness/contracts -q -p no:cacheprovider --basetemp=.artifacts/pytest-ctx-p3-6` | 0 | 834 passed / 2 skipped（复核实测；测试补齐后复跑） |
| 3 | `python -m pytest tests/harness/acceptance tests/harness/security -q -p no:cacheprovider --basetemp=.artifacts/pytest-ctx-p3-7` | 0 | 345 passed（零贡献者 hash/manifest 未变；复核实测） |
| 4 | `python -m ruff check src tests` | 0 | All checks passed |
| 5 | `python -m ruff format --check src tests` | 0 | 787 files already formatted |
| 6 | `python -m mypy src/harness_core` | 0 | Success: no issues found in 106 source files |
| 7 | `python scripts/check.py --batch Ctx-P3` | 0（修复后，首跑 1 见 §4.1） | 11 阶段全 PASS，1885 passed / 4 skipped，见 §5 |

### 4.1 统一门禁

`uv run --locked python scripts/check.py --batch Ctx-P3` → 首次 **FAIL**（exit 1）：ruff/format/mypy 全绿，pytest `1883 passed / 2 failed / 4 skipped`；两例失败均在 `tests/harness/integration/test_core_v2_observation_restart.py`，错误 `_RecordingContextBuilder.build() got an unexpected keyword argument 'source_rules'` —— engine 无条件向自定义 Builder 传新关键字。修复（见 §2.6 `:6147-6169`：改为 `build_arguments` 字典、仅非空时注入）后重跑定向 54 passed，再次执行门禁 → **PASS**（见 §5）。

## 5. 完整门禁结果

`uv run --locked python scripts/check.py --batch Ctx-P3`（修复后，GATE_EXIT=0，11 阶段全 PASS）：

| 阶段 | 结果 |
| --- | --- |
| required files | PASS（16 项源/测试/文档/报告全部存在） |
| ruff check | exit 0，450 files |
| ruff format --check | exit 0，450 files already formatted |
| mypy | exit 0，189 source files |
| pytest | exit 0，**1885 passed / 4 skipped**（197.83s；4 skip 均为既定：2×`test_batch01_contracts` no schema_version、2×`test_deepseek_thinking_live` 需 `HARNESS_LIVE_MODEL_TESTS=1`） |
| required tests executed | PASS（3 个 required_tests 模块全部执行且无失败/未允许 skip） |
| build wheel | exit 0，`harness_core-0.1.0` sdist+wheel |
| harness wheel excludes business packages | PASS |
| create isolated venv | exit 0 |
| install wheel without index | exit 0（`--no-index --no-deps`） |
| import installed wheel outside repo | exit 0（`0.1.0`，`find_spec` 断言无 `otakuneko_*`） |
| **overall** | **PASS** |

## 6. 偏差、未验证项与风险

1. **偏差 D1（Checkpoint 未新增字段）**：计划 §5 第 3 项写“准入时写 checkpoint”，实现选择把 digest 写入 `ContextSourceManifest`（随 `model_started` durable event 持久化），恢复时从 Journal 已提交事件核对。理由：Checkpoint 无 manifest 字段，新增持久化字段属 Ctx-P6（持久化裁决）；现有恢复路径本就以 durable `model_started.context_source_versions` 重建基线。偏差记录于此，Ctx-P6 若需要 checkpoint 直达字段再评估。
2. **偏差 D2（无独立“未注册来源”失败码）**：内核只派发已注册 handler，“未注册来源”在结构上不可达；composition 对未注册 contributor id 的 rule 抛 `ValueError`（Host 组装期，非 Run 期）。Run 期规则不匹配走既有 `context_contribution_invalid`/`invalid_context_sources`，未新增 `ContextSourceUnavailable` 使用点（保持 ADR-0033 既有失败码语义）。
3. **偏差 D3（wildcard 解析时机）**：`*` 在 kernel 绑定后即解析为具体 `source_id`；Task 表述“Builder 必须天然拒绝 `*`”仍成立（手写 `*` 规则被 `_validate_source_rules` 拒绝，`test_wildcard_rule_is_valid_metadata_but_builder_never_accepts_it` 覆盖）。
4. **未验证/已知风险**：真实 Provider 缓存与 SSE 未运行（沿用 C1–C5 NOT RUN 口径）；digest 变化只在 Host 重新组装时发生，同一进程内动态改 registry 不支持（registry freeze 语义既有约束）；`selection_policy_version` 取自既有 `recent-turns-v1`，未引入新策略算法（Ctx-P5 再评估）；N3（跨版本 builder 字节级对拍/ PROFILE-RUN 半静态成功用例）未在本批补，已由 Ctx-P2 独立审计探针覆盖（`05-ctx-p2-review.md` §5/§11），留待 Ctx-P5/P7。
5. **独立复核与 N1–N4 处理**：ctx-reviewer 复核 **PASS、无阻塞**（`06-ctx-p3-review.md`，独立探针 37 checks/0 failures、独立门禁 1885 passed/4 skipped）。N1：本报告 §4 #2/#3 计数已按复跑更新（834 passed/2 skipped、345 passed），§1 文档引用改为 `CONTRACTS.md` §7.12/§8.4；N2：已修 `builder.untrimmed_blocks` 注释（`builder.py:770-772`）；N3：计划 §5 已加注 D1/D2 实现取舍；**N4 裁决：保留 `invalid_context_sources`**（fail-closed→Run FAILED、无静默复用；`context_baseline_changed` 仅保留给工具定义/历史顺序基线），已记入契约 §19 已知事项 7 与 ADR-0038。

## 7. 结论

Ctx-P3 把贡献注册元数据接到真实路径：注册期绑定/校验、内核绑定与冲突规则、Runtime 传递与 manifest digest、恢复期核对，同时保持零贡献者路由字节级兼容（fixture/hash/golden 未动）与 Builder 既有 fail-closed 语义。定向测试、ruff、mypy 全绿，统一门禁 `check.py --batch Ctx-P3` 11 阶段全 PASS（1885 passed / 4 skipped，GATE_EXIT=0），并通过独立复核。未 commit；下一批 Ctx-P4（静态/半静态更新原因与新版本记录）可按计划启动。
