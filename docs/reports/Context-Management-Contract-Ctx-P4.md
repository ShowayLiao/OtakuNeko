# Ctx-P4 报告 — System Prompt 组件化与基线版本

- 批次：Ctx-P4（施工计划 §6；契约 §4/§19.1）
- 基线：`HEAD bde3333` + 未提交的 Ctx-P1/P2/P3 改动（本批不改动/不回退这些改动，不 commit）
- 结论：**完成**。System Prompt 组件化、动态 RUNTIME_CONTROL 控制块、`ContextSourceManifest` 基线版本与恢复核对、Adapter 前导 SYSTEM 合并、`context-v1` 回归适配均已落地；门禁见 §5。
- 日期：2026-12-09

## 1. 范围

本批按 task-10 规格实现：

1. `InstructionComponent` + `ContextBuilder.instruction_components`（保留单字符串兼容构造），Provider 无关的稳定拆分与排序，Adapter 负责最终合并。
2. `instruction:{component_id}:{version}` 取代 `instruction:batch02`/`INSTRUCTION_REF_ID`；Profile 指令由 Profile 版本化提供。
3. Budget Notice、Continuation、Controller Notes、检索通知改为 `SourceKind.RUNTIME_CONTROL` 动态控制块（`control:*`），离开静态区。
4. `ContextSourceManifest.baseline_version`/`baseline_change_reason` 与 engine 基线记录/恢复核对。
5. 同步测试、`context-v1` 回归、`batches.json`、`CONTRACTS.md`、契约 §19、计划 §6、ADR 补记与本报告。

明确不做：Ctx-P5（L1/L2/L3 与原文索引）、Ctx-P6（持久化/观测）、Ctx-P7（context-v2 验收）；未修改 `backend/evals/harness/baselines/context-v1/` 任何文件。

## 2. 变更清单（file:line）

工作树相对 `HEAD` 含 Ctx-P1–P3 未提交改动；下表为 P4 相关落点（当前工作树行号）。

| 文件 | 变更 |
| --- | --- |
| `backend/src/harness_core/contracts/context.py` | `:71` `SourceKind.RUNTIME_CONTROL`；`:135` `ContextSemanticType.RUNTIME_CONTROL`；`:138` `InstructionComponentKind`（base/profile/trust_boundary/extension_protocol/configured）；`:179` `InstructionComponent`（component_id/kind/version/content/schema_version、`source_ref` 派生、`to_dict`/`from_dict` 校验）；`:398` `context_source_key`；`:410-423` `_validate_trust` 增 runtime_control 分支（trusted_instruction + SYSTEM，先于通用 trusted 拒绝）；`:955,958` manifest 字段 `lifecycle_registry_digest`/`baseline_version`/`baseline_change_reason`；`:970-990` 基线字段校验（原因必须是合法机器码且需要版本）；`:1005-1020` 条件序列化；`:1030-1055` `from_dict` 白名单与缺省 |
| `backend/src/harness_core/contracts/__init__.py` | `:73-84` 导出 `InstructionComponent`/`InstructionComponentKind` |
| `backend/src/harness_core/context/builder.py` | `:143-181` `_run_budget_notice_text`（终局 `remaining_model_calls<=1` 且无 final-answer 保留时压缩为单行 44B 文本，其它分支不变）；`:199` `_instruction_component_version`；`:205` `synthesized_instruction_component`；`:307` 新字段 `instruction_components: tuple[...] = ()`（field 末尾，位置参数不变）；`:314-332` 互斥/非空/重复校验；`:334-364` `effective_instruction_components`/`instruction_fingerprint`；`:371` `build`、`:414` `build_inference`（`continuation_prompt: str | None = None` 默认参数，转发 `_assemble`）、`:446` `_instruction_blocks`、`:468-533` `_runtime_control_block(s)`（`control:retrieved_context_notice/run_budget/controller_notes/continuation`）；`:535` `_assemble`、`:636` `evaluate`、`:678` `_plan`（`continuation_prompt` 形参贯穿，指令段槽 + 控制块动态尾部）；`:1158` `hash_inputs`、`:1202` `_block` |
| `backend/src/harness_core/runtime/engine.py` | `:85-86` import；`:445-446` session 基线字段；`:5027/5042/5091` 主动摘要 builder 传递 `continuation_prompt`；`:5253-5261` 摘要 builder 用 `InstructionComponent(BASE)`；`:5947-5956` Profile run builder 用 `InstructionComponent(PROFILE)`；`:5969` continuation 改为专属参数（删除 system_instruction replace 注入）；`:6132` 主调用 `_source_manifest(..., track_baseline=True)`；`:6162-6189` `build_arguments` 按需注入 `source_rules`/`continuation_prompt`（零贡献者/无 continuation 时不传，保持自定义 builder 兼容）；`:6721` `_source_manifest`；`:6796-6851` `_context_baseline_fields`；`:6866-6960` `_restore_context_baseline` 基线恢复与原因校验；`:9075-9089` 复核 builder 用 `InstructionComponent(BASE, "approval_reviewer")` |
| `backend/src/harness_adapters/model/chat_completions.py` | `:795-800` `_payload` 先合并前后导 system；`:830-850` `_merge_leading_system_messages`（连续前导 SYSTEM 以 `\n\n` 合并；动态 control 消息保持独立位置）；`:291-354` `_request_evidence` 的 `system_prompt_hash` 基于合并后 payload，保持一致 |
| `backend/evals/harness/datasets/context-v1.json` | **本批终局回滚至 HEAD，无改动**：C05b 保持既有 `max_input_tokens=900`（`:632`）与 title“受限窗口 600/180”（`:552`，a97a4bf 既有陈述）；`git diff` 退出 0，见 §4 与 §7 说明 |
| `backend/scripts/batches.json` | 追加第 38 条 `Ctx-P4`（required_files 19、required_tests 5） |
| 测试 | 新增 `backend/tests/harness/context/test_context_management_v1_instructions.py`（14 tests）、`backend/tests/harness/contracts/test_context_manifest_baseline.py`（7 tests）；扩展 `context/test_context_management_v1_slots.py`、`contracts/test_batch09_model_adapter.py`（+2）、`contracts/test_core_v2_run_budget_notice.py`（+1 终局压缩）、`contracts/test_core_v2_context_provenance.py`、`acceptance/test_core_v2_reasoning_context.py`、`security/test_p5_context_contribution.py`（+1）、`lifecycle/test_context_contributor.py`、`integration/test_ask_user.py`、`integration/test_child_run_recovery.py`、`integration/test_hcr010_memory_provenance.py`、`security/test_batch08_injection.py`、`security/test_context_revocation.py`、`contracts/test_batch08_snapshot.py`；返工批追加 `test_terminal_model_call_notice_is_compact_and_marked` |
| 文档 | `CONTRACTS.md` §2.1/§7.12/§8.4；契约 §19 行 + 已知事项 2/10–13 + §19.1；计划 §6 勾选与落地补记；ADR-0038 末尾“Ctx-P4 落地补记” |

## 3. 顺序与 hash 对照

### 3.1 组装顺序（旧 → 新）

- 旧（P3）：单个 `instruction:batch02` SYSTEM 块，内含 base 指令、检索通知、Runtime budget notice、controller notes、continuation；之后依次 current → reference → history/tool → memory/fragment 槽。
- 新（P4）：
  - STATIC：`instruction:<component_id>:<version>` 块按 `base → profile → trust_boundary → extension_protocol → configured` 稳定排序（同 kind 的 configured 保持构造顺序），块级元数据 `zone=static/injection_point=static.system.before/lifecycle=global/update_policy=frozen`（不序列化）。
  - DYNAMIC 尾部（全部 placement 之后）：`control:retrieved_context_notice`（有 memory/fragment 时）→ `control:run_budget` → `control:controller_notes` → `control:continuation`，`zone=dynamic/injection_point=dynamic.append/lifecycle=run/update_policy=append`。
  - `control:run_budget` 在“最后模型调用”终局分支（`remaining_model_calls<=1` 且未保留 final-answer 槽）压缩为单行 `Run budget: last call; answer now, no tools.`（44 字节），避免独立 SYSTEM 控制消息在紧凑窗口（C05b）下顶破预算；其余分支文案不变。
  - 其余默认路径顺序与 P2/P3 逐块等价（插槽 + `(order, source_id)` 全序不变）。
- Adapter：相邻前导 SYSTEM 消息用一个 `\n\n` 连接为单条 system；动态 SYSTEM 控制消息保持独立位置，不并入静态前缀。

### 3.2 hash / 黄金值

- hash 口径**未升版**，仍为 `context-input-v6`（`context/builder.py:48`）；覆盖 messages/tool definitions/reserved/source_versions 的算法不变。
- 指令 ref 由 `instruction:batch02` 变为 `instruction:base:sha256:<内容摘要前16>`（单字符串兼容构造）或 `instruction:<component_id>:<version>`（显式组件），因此带指令/控制内容的 Run 的 `snapshot_hash` 与 P3 不同属预期内容变化，非口径变化。
- `backend/tests/harness/fixtures/contracts/vertical_slice.json` 不含 instruction/control 块，`snapshot_hash` 保持 `sha256:1d766dbd…05f3`（:412，未改动）；`acceptance/test_core_v2_reasoning_context.py` 的 v6 断言不变。
- `context_v2`/P3 前的历史 Snapshot 黄金记录（非仓库 fixture）需按新 ref 重新生成，见 §7 风险。

## 4. 验证命令与退出码

均在本机非沙箱、`backend/` 下执行（`UV_CACHE_DIR=backend/.uv-cache`，全部 `uv run --locked`；解释器 `backend\.venv\Scripts\python.exe`）。

| 命令 | 结果 |
| --- | --- |
| `python -m pytest tests/harness/context tests/harness/contracts/test_context_manifest_baseline.py tests/harness/contracts/test_batch09_model_adapter.py tests/harness/contracts/test_core_v2_run_budget_notice.py tests/harness/acceptance/test_core_v2_reasoning_context.py tests/harness/security/test_p5_context_contribution.py tests/harness/lifecycle/test_context_contributor.py -q -p no:cacheprovider --basetemp=.artifacts/pytest-tmp-ctxp4-targeted` | 退出码 0，115 passed，0.76s（签名微调前批次；最终 `build_inference` 加默认参数后同组 + assist 复跑 71 passed） |
| `python -m pytest tests/harness/contracts/test_core_v2_run_budget_notice.py tests/harness/integration/test_core_v2_tool_budget_rejection.py tests/harness/integration/test_tool_budget_wrap_up.py tests/harness/context/test_context_management_v1_instructions.py tests/harness/benchmark/test_context_benchmark.py -q -p no:cacheprovider --basetemp=.artifacts/pytest-tmp-ctxp4-rework`（返工后） | 退出码 0，**29 passed**，5.92s（C05b 在 HEAD 数据集 900 下 PASS） |
| `python .artifacts/audit-ctx-p4/rework_measure.py`（返工实测探针） | C05b 第二次调用 **required=778 ≤ allowed=780**（reserved=156；`control:run_budget` 62 tokens / 44 bytes；`context.budget_notice_changed` PASS） |
| `python -m pytest tests/harness -q -p no:cacheprovider --basetemp=.artifacts/pytest-tmp-ctxp4-full` | 退出码 0，1909 passed / 4 skipped，197.67s（返工前独立复跑；返工后门禁内 1910 passed / 4 skipped，199.63s） |
| `python -m pytest tests/harness/benchmark/test_context_benchmark.py -q -p no:cacheprovider --basetemp=.artifacts/pytest-tmp-ctxp4-bench` | 退出码 0，6 passed（11 场景全部 PASS；C05b 数据集保持 HEAD 900） |
| `python -m ruff check src tests` | 退出码 0，All checks passed |
| `python -m ruff format --check src tests` | 退出码 0，789 files already formatted |
| `python -m mypy src/harness_core` | 退出码 0，Success: no issues found in 106 source files |
| `python scripts/check.py --batch Ctx-P4` | 退出码 0，11 阶段全 PASS；**1910 passed / 4 skipped**；`GATE_EXIT=0`（见 §5） |

**基准数据回滚证明**：`git checkout -- backend/evals/harness/datasets/context-v1.json`（exit 0）；`git diff --exit-code -- backend/evals/harness/datasets/context-v1.json`（exit 0，无改动）；文件当前 sha256 = `8e0c844fa3602a2afbe7d0499c242ac145262a2706787743bbeeebc763c63da7`（工作树 CRLF 表示）/ `78c428012c0c9bac3a795582c6b146350afdb2fe49c5b8028be7a0e1151b57ad`（HEAD blob LF 内容）。任务书/探针中的 `c6ee812d…` 是回滚前 **dirty（960）** 文件字节的哈希（Lead 探针 `restored_sha256` 记录的是探针开始前的 dirty 状态）；干净状态以 `git diff` 与 HEAD blob 一致为准。

> 注：首次门禁在报告文件尚未生成时 FAIL（`required files (missing: docs/reports/Context-Management-Contract-Ctx-P4.md)`，退出码 1），仅属报告存在性检查；报告落库后重跑即全 PASS，非代码缺陷。

## 5. 门禁结果

```
===== summary =====
[PASS] required files
[PASS] ruff check
[PASS] ruff format
[PASS] mypy
[PASS] pytest (1910 passed, 4 skipped)
[PASS] required tests
[PASS] clean install: build wheel
[PASS] clean install: wheel excludes business packages (
[PASS] clean install: create isolated venv
[PASS] clean install: install wheel without index
[PASS] clean install: import installed wheel outside repo (0.1.0)

overall: PASS
GATE_EXIT=0
```

## 6. 设计裁决落地说明

1. **D1 C05b 终局通知压缩（基准数据回滚，不升版本）**：`RUNTIME_CONTROL` 块按普通消息计入 token 估算（与 Provider 实际收到的 SYSTEM 消息一致），保留既有裁剪优先级与 `required/allowed` 预算判定算法。P4 把动态信息拆成独立控制消息后，per-message JSON 估算开销约 +119 tokens；C05b 第二次调用 **allowed=780、原通知 required=835 → `context_capacity_exceeded`**。复核裁决 B1：**不改数据集**（`context-v1.json` 回滚至 HEAD，`max_input_tokens` 保持 900、title 保持既有“600/180”），仅把“最后模型调用”终局分支（`remaining_model_calls<=1` 且无 final-answer 保留）的 run-budget 控制消息渲染为单行 `Run budget: last call; answer now, no tools.`（44 字节）；实测 **required=778 ≤ allowed=780** 通过，`context.budget_notice_changed` 等断言未削弱、`baselines/context-v1/` 未重建。其它通知分支文案不变，结构化字段仍完整保存在 `snapshot.build_metadata`（`ModelStarted` 载荷不含该字段）。
2. **D2 RUNTIME_CONTROL trust**：契约 §4 只要求“动态控制信息”。实现固定 `trust` 为 `trusted_instruction`、role 为 SYSTEM、`SourceKind.RUNTIME_CONTROL` 且 ref 以 `control:` 前缀与静态 instruction 区分（模型内容不可伪造；`_validate_trust` 先于通用 trusted 拒绝分支处理该来源）。属过渡期协议映射裁决，真实 Provider 中途 system 更新/缓存影响 NOT RUN（契约 §19 已知事项 11）。
3. **D3 基线记录范围**：仅主模型调用（`track_baseline=True`）写 `baseline_version`/`baseline_change_reason`；摘要/复核等内部 builder 不写，避免内部调用污染 Run 基线。`baseline_version = digest_json({instruction_fingerprint, profile_version, visible_tool_definitions_version, policy_template_version, compaction_policy_version})`；变化原因优先级 `instruction_baseline_changed > tool_baseline_changed > context_baseline_rebased`。恢复路径从 `ModelStarted` 清单取最新 baseline；变化缺原因 fail-closed（`ContractValidationError`），旧版本无字段不误判。
4. **D4 组件字段形态**：`InstructionComponent` 字段为 `component_id`/`kind`/`version`/`content`/`schema_version`；`trust` 固定、来源由 `source_ref` 派生（原计划“显式 trust/source 输入”取更小且不可伪造的形态）；`ContextBuilder` 在 `__post_init__` 允许 `system_instruction` 为空仅当组件非空，否则合成 `base` 组件（version=`sha256:<摘要前16>`），显式组件与单字符串互斥。
5. **D5 内部 builder 不继承静态指令**：摘要/复核 builder 从 `_active_context_builder()` 复制预算/工具设置后显式 `replace(instruction_components=(...BASE...), system_instruction="")`，防止会话 Profile 指令泄漏到内部调用。
6. **D6 兼容性**：`build_arguments` 仅在 `source_rules` 非空、`continuation_prompt` 非 None 时注入新关键字，第三方/测试自定义 builder 不受影响；Adapter 单 SYSTEM 输入字节保持不变（`test_payload_keeps_a_single_system_message_byte_identical`）。
7. **D7 `_validate_source_rules` 不重复实现**：P3 的 placement/lifecycle/update 校验保持唯一实现；P4 仅让 instruction/control 块不进入 placeable/pinned 集合之外的新增校验。
8. **D8 环境坑修复**：仓库工具链对 UTF-8 敏感（PowerShell 默认编码曾损坏 `builder.py` 的 BOM/中文注释，已按原语义修复并用 `ast.parse` + 全量测试验证）；后续源文件编辑一律使用 edit/write 工具或 UTF-8 显式读写。

## 7. 已知风险与 NOT RUN

1. **真实 Provider 兼容 NOT RUN**：多前导 SYSTEM 合并、中途 SYSTEM 控制消息、供应商缓存前缀收益均未对真实 Provider 验证（沿用既有 NOT RUN 口径）。
2. **历史黄金记录**：P4 前生成的非 fixture Snapshot 黄金值/基线（P3 报告、`backend/evals/harness/baselines/context-v1/` 之外的本地记录）需按新指令 ref 重新生成；仓库 fixture 未变。
3. **`context-v1` C05b 容量适配**：P4 独立控制消息的 per-message 估算开销使 C05b 原通知 required 835 > allowed 780；终局单行压缩渲染后 required=778 ≤ 780（§6 D1）。压缩仅影响该终局分支的渲染文本，预算算法/裁剪优先级/字段审计均未改变；dataset 与 `baselines/context-v1/` 保持 HEAD 原样、未重建基线。
4. **指令组件 schema 演进**：`InstructionComponent.schema_version` 固定 `"1.0"`，向前兼容策略留 P6/P7。
5. **门禁可信度**：沿用契约 §19 已知事项 3（B09-2/B10-1 修复前，PASS 仅代表当前门禁口径）。
6. **既有编码脏点**：`backend/tests/harness/integration/test_ask_user.py:469` 存在 P4 前既有的 mojibake 字符串（未主动修，避免扩大改动面）。
7. **复核 N4（测试命名）**：`acceptance/test_core_v2_reasoning_context.py` 中 `test_legacy_snapshot_keeps_legacy_hash_policy_and_token_formula`、`test_source_versioned_exchange_snapshot_uses_the_next_hash_policy` 仍沿用“legacy/next”历史命名；语义已由 §3.2 澄清，且该文件不在本返工批 write scope，未改名（避免越界改动）。

## 8. 偏差登记与后续

- 契约 §19 已更新：§2.1/§2.3/§2.4/§2.6/§3/§3.5/§4/§5/§6×2/§9/§13.1/§13.2/§14 与已知事项 2、10–13；已知事项 10 已改为“终局通知压缩 + dataset 回滚至 HEAD、基线未重建”；§19.1 Ctx-P4 行标记完成（门禁 1910 passed / 4 skipped，11 阶段全 PASS，`GATE_EXIT=0`）。
- 计划 §6 五项全部勾选并加“落地补记”（D1 表述改为终局通知压缩、dataset 保持 HEAD 900）。
- CONTRACTS.md §2.1（组件化/控制块/Adapter 合并 bullet）、§7.12（baseline 字段与 v6 口径；补终局 last model call 单行压缩渲染说明）、§8.4（Ctx-P4 修订）已同步；ADR-0038 末尾追加落地补记（C05b 记录改为回滚 + 终局压缩）。
- 建议 Ctx-P5：按计划 §7 实现 L1 Snip / L3 Collapse / 原文索引与四态压力升级；复用本批的指令组件与 `control:*` ref 命名；注意与 `context-input-v6` 的 hash golden 更新口径（P5 若改 hash 须统一升级）。
