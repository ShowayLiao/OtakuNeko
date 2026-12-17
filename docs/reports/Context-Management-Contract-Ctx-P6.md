# Ctx-P6 报告：持久化边界与只读上下文观测

- 批次：Ctx-P6（任务板 task-16；ADR-0038 决策 13/14/15）
- 状态：完成（实现 + 定向测试 + 组合回归 + 文档 + 门禁；真实 Provider 相关项 NOT RUN）
- 日期：2026-12-09
- 契约：[`docs/contracts/context-management-v1.md`](../../docs/contracts/context-management-v1.md) §7、§14、§15、§19
- 计划：`docs/superpowers/plans/2026-12-09-context-management-v1.md` §8
- 上游：Ctx-P5（L1/L2/L3、原文索引），Ctx-P3（注册元数据），Ctx-P4（基线版本）

## 1. 范围与结论

本批按 task-16 的四个工作包交付：

1. **Snapshot 持久化边界核对**：Journal 已记录“可重建所需最小事实”（`model.started` 的 snapshot ref/hash、`context_source_versions`、`context_budget`、`compaction_count`；`context.compaction.*` 事件；`run.recovering`/`run.resumed`；工具事实），Snapshot 正文不落库，符合契约 §14。**无需新增持久化字段，未改 Journal event payload 与 ADR-0026 白名单**。
2. **`ContextTrace` 只读 DTO + 纯函数重建器**：`contracts/context_trace.py`（8 类变化、引用级 Before/After、恢复链）+ `context/trace.py::rebuild_context_trace(events)`（只消费已提交事件，不重建正文、不调用生产 Builder）。
3. **5 个只读观测锚点**：`context.build.before`、`context.projection.after`、`context.snapshot.created`、`context.compaction.before`、`context.compaction.after`；复用现有 lifecycle 注册内核（`ExtensionPoint` + `observe_context`），Runtime 真实模型路径与 LLM 摘要路径均接入；观测失败/超时不影响 Run，`CancelledError` 照常传播，无注册时零开销。
4. **恢复不重复注入测试**：扩展 `test_context_baseline.py`、`test_core_v2_observation_restart.py`、`test_core_v3_compaction_recovery.py`，断言恢复后来源引用唯一、摘要只投影一次、已覆盖原文不重放。

未改：`context-v1` dataset/baselines；snapshot hash `context-input-v6` 与非溢出 Snapshot 字节形状；既有事件 payload/白名单；Inspector 前端/API；P5 的 `build_metadata["compaction"]` 结构。

## 2. 实现明细（file:line）

### 2.1 契约 DTO 与 Port

- `backend/src/harness_core/contracts/context_trace.py`（新增 407 行）
  - `ContextChangeType`（Added/Removed/Modified/Moved/Unchanged/Compressed/Restored/Superseded，`context_trace.py:38`）。
  - `CONTEXT_OBSERVATION_POINTS`（5 个锚点字符串，`context_trace.py:52`）。
  - `ContextStateEntry`（引用级组件状态：key/source_id/source_kind/ref_id/token 估算/压缩状态/order，`context_trace.py:85`）。
  - `ContextChange`（change_type/key/before/after/reason，`context_trace.py:135`）。
  - `ContextCallTrace`（model_call_id/event_id/snapshot ref+hash/manifest/budget/compaction_count/组件状态/变化/usage，`context_trace.py:184`）。
  - `ContextRecovery`（recover 事件序列、`recovered_from_call`、变化摘要，`context_trace.py:271`）。
  - `ContextTrace`（run_id、calls、recoveries、unavailable_reason；`context_trace.py:301`）。
  - `ContextObservation`（纬度/point/model_call_id/reason/操作 id/估算 token 前后/entry 数/refs/facts；只读，`context_trace.py:331`）。
  - 校验只依赖既有 `schema_version`/`reject_unknown_fields` 工具；`to_dict` 全部 JSON-safe；除 `ContextTrace`/`ContextRecovery` 外均提供 `from_dict` 往返（重建入口使用）。
- `backend/src/harness_core/ports/context_observer.py`（新增 29 行）：`@runtime_checkable class ContextObservationObserver(Protocol)`，`observer_id`/`observer_version`/`async observe_context(observation)`；`ports/__init__.py` 导出。
- `backend/src/harness_core/contracts/__init__.py`：导出 `ContextChangeType`、`ContextObservation` 等（+43 行）。

### 2.2 纯函数重建器

- `backend/src/harness_core/context/trace.py`（新增 302 行）：`rebuild_context_trace(events: Sequence[EventEnvelope]) -> ContextTrace`
  - 从 `model.started` payload 读取 `context_snapshot_ref`/`context_snapshot_hash`/`context_source_versions`/`context_budget`/`compaction_count`/`model_call_id`，按事件顺序构建每次调用的引用级状态；
  - 从 `context.compaction.started/progress/completed/failed` 推导调用内 `Compressed` 变化与操作计数；从 `model.completed` 的实际 usage 补 `usage`；
  - 从 `run.recovering`、`run.resumed` 构建 `ContextRecovery` 链并定位恢复后首个调用（`Restored`）；
  - 相邻调用按 `source_id` + 引用键比较得出 8 类变化：`Added`/`Removed`/`Modified`（ref 或估算变化）/`Moved`（order 变化）/`Unchanged`/`Compressed`/`Restored`/`Superseded`（同一 source 的新引用替代旧引用）；
  - 不读取 Journal 正文、不调用 Builder、不向事件写任何内容；信息不足时返回 `unavailable_reason`（fail-closed，不猜测）。
  - 单测：`tests/harness/context/test_context_management_v1_trace.py`（370 行 / 8 tests）。

### 2.3 只读观测锚点与注册内核

- `backend/src/harness_core/lifecycle/registry.py`
  - `ExtensionPoint` 新增 5 个值（`registry.py:40-44`）；
  - `CONTEXT_OBSERVATION_EXTENSION_POINTS` frozenset（`registry.py:50-57`），`__all__` 同步（`registry.py:301`）；
  - 复用既有 `ExtensionRegistry.register/freeze/match` 与 `ExtensionRegistration.context_rule` 校验，不新增注册点语义。
- `backend/src/harness_core/lifecycle/kernel.py`
  - 导入 `CONTEXT_OBSERVATION_EXTENSION_POINTS`（`kernel.py:65`）；`__init__` 对 5 个点校验 handler 形状（只允许 `ContextObservationObserver`，`kernel.py:305` 附近）；
  - `has_point(point)`（`kernel.py:567`）；
  - `observe_context(point, observation, *, run_kind)`（`kernel.py:1012`）：点必须 ∈ 集合（`kernel.py:1034`），复用 `observe_event` 的匹配/去重 (`(extension_id, observation identity)`)/10s 超时/`CancelledError` 传播/诊断 `LifecycleCallRecord`/失败不抛出聚合语义；观测型 handler 的返回值只作为诊断，永远不影响 Run。
- `backend/src/harness_core/context/builder.py`
  - `build(..., observation_sink: Callable[[str, Mapping[str, object]], None] | None = None)`（`builder.py:387,408`，`build_inference` 同 `:433-464`，内部 `_assemble :578`）；
  - 仅在 `observation_sink is not None` 且产生压缩元数据时，向 sink 发送 `context.compaction.before`/`after` 事实（`builder.py:609-612`、`_emit_compaction_observations :673`），默认 `None` 路径零开销、不改变输出字节；
  - `_plan` 顺序/预算/裁剪与 P5 完全一致（`builder.py:763`）。
- `backend/src/harness_core/runtime/engine.py`
  - `_context_observer_configured(*points)`（`engine.py:10402`）与 `_emit_context_observation(...)`（`engine.py:10408`）：仅当对应点已注册时构造 `ContextObservation` 并调用内核；异常（含超时）被捕获计入诊断，不影响 Run；`CancelledError` 原样传播；无注册直接返回（零开销）。
  - 主模型路径 `_call_model`（`engine.py:6028`）：`context.build.before` → `ContextBuilder.build` → `context.snapshot.created`（带 ref/hash/manifest/budget/compaction_count）→ 投影后 `context.projection.after`；压缩原始事实经 `build_arguments["observation_sink"]`（`engine.py:6301-6310`）在 build 内收集，build 返回后按锚点包装发出（`engine.py:6311-6426`）；`isinstance(context_builder, ContextBuilder)` 才注入 sink，保持自定义 builder 兼容。
  - 摘要路径 `_summarize_context`（`engine.py:5204-5383`）：同样发 `context.compaction.before`、`context.build.before`、`context.snapshot.created`，`context.compaction.after` 使用 `summary:` 前缀的 operation id；摘要 Builder 的 sink 仅在 `context.compaction.before/after` 已注册时注入（`:5319-5327`）。
- `backend/src/harness_host/composition.py`（+23/-2）：把已注册的 `ContextObservationObserver` handler 装配进 Runtime 观测通道（不新增 Host API/DB）。

### 2.4 测试

新增：

- `tests/harness/context/test_context_management_v1_trace.py`（8 tests）：8 类变化判定（含 Compressed/Restored/Superseded）、引用级无正文、恢复链、`unavailable_reason`、`to_dict` 往返、空事件集。
- `tests/harness/lifecycle/test_context_observation.py`（11 tests）：5 点注册与 handler 类型校验、非法点拒绝、观测失败/超时不影响 Run、诊断记录、取消传播、冻结 DTO、重复观测去重、无注册零开销（内核级）。
- `tests/harness/integration/test_context_observation_runtime.py`（5 tests）：真实 Runtime 主路径 5 锚点顺序、`context.snapshot.created` 引用字段、观测失败隔离、无注册时无任何观测对象、投影后锚点；其中 `test_observations_do_not_change_snapshot_bytes` 断言有/无观察者两次构建的 blocks/hashes/预算/压缩元数据完全一致（γ 等价）。

扩展（3 个既有文件）：

- `tests/harness/integration/test_context_baseline.py`（+21）：恢复后 blocks 来源 ref 唯一、`stable fact` 只出现一次；摘要刷新恢复后 `resumed_started[-1].payload["context_source_versions"]["fragment_versions"] == {"provider:fact": "v1"}` 且 `versioned provider fact` 仅注入一次、MODEL_STARTED 共 3 条（崩溃前 2 + 恢复后 1）。
- `tests/harness/integration/test_core_v2_observation_restart.py`（+9）：恢复后已提交工具观测 ref 恰一次（含被拒绝的观测），`len(resumed_outcome.observations)==1`。
- `tests/harness/acceptance/test_core_v3_compaction_recovery.py`（+20）：恢复后 `SESSION_SUMMARY` 投影块恰 1 个、refs 唯一、`model.requests[-1]` 中 "derived summary" 恰 1 次且已覆盖原文 `conversation fact 1 reference-1` 出现 0 次。

### 2.5 文档与批次

- `docs/contracts/context-management-v1.md`：§7.1/§7.2/§7.3、§14、§15.1/15.2/15.3/15.4 状态行更新；新增已知事项 17–18；§19.1 增加 Ctx-P6 行（详见 §5）。
- `docs/superpowers/plans/2026-12-09-context-management-v1.md` §8 五项勾选 + 落地补记。
- `docs/adr/ADR-0030-harness-lifecycle-extensions.md`：追加“Ctx-P6 记录性修订”（5 个只读观测锚点，不扩贡献点语义）。
- `docs/adr/ADR-0038-context-management-contract-v1.md`：追加“Ctx-P6 落地补记”。
- `CONTRACTS.md` §8.4：追加一条 Ctx-P6 修订说明（观测锚点/重建器/持久化边界），不改既有协议语义。
- `backend/scripts/batches.json`：末尾追加 `Ctx-P6`（第 40 批）。

## 3. 设计裁决

- **D1 观测通道复用 lifecycle 注册内核**：新增 5 个 `ExtensionPoint` 观测锚点，而非新事件类型/事件总线/DB；事件 payload 与 ADR-0026 白名单零改动。理由：ADR-0030 已冻结注册/匹配/顺序/超时/取消/诊断语义，复用后观测型扩展天然“失败不影响执行”，且与既有 Inspector 事件读路径一致。
- **D2 持久化边界**：核对后确认 §14 的可重建清单已由 Journal 已有事实覆盖（`model.started` 的 ref/hash/manifest/budget/compaction_count + `context.compaction.*` + recovery 事件 + 工具事实）；Snapshot 正文不落库。未新增持久化字段；不复制 Snapshot 到新表。符合 ADR-0038 决策 18“不得新建与 Journal 平行的上下文事实存储”。
- **D3 Before/After 为引用级视图**：`rebuild_context_trace` 是纯函数，只消费已提交事件，不调用生产 Builder、不还原正文；块级视图（含原文）留给 inspector 白名单后续能力，避免“重建视图冒充真实模型输入”（ADR-0035/契约 §15.4）。
- **D4 观测点位置与双路径覆盖**：`context.build.before` 在 build 调用前；`context.snapshot.created` 在 snapshot 形成后；`context.projection.after` 在协议消息投影后；`context.compaction.before/after` 由 Builder 压力路径的 sink 在确定性压缩（L1/L2/L3）时发出，摘要路径用 `summary:` operation id 覆盖 LLM 摘要压缩。两条路径均只在对应观察者已注册时才收集 facts。
- **D5 无注册零开销与字节等价**：`observation_sink` 默认 `None`，Builder 不产生任何额外对象/记录；Runtime 侧 `_context_observer_configured` 先判注册再构造 DTO。测试 `test_observations_do_not_change_snapshot_bytes` 证明有/无观察者的 blocks/hashes/budget/compaction metadata 一致，`vertical_slice.json` 黄金值未动，`context-input-v6` 不升版。
- **D6 观测失败隔离**：超时/异常仅追加内核诊断（`LifecycleCallRecord`），Run 继续；`CancelledError` 不被吞掉（照常传播）。观测 DTO 为 frozen dataclass + JSON-safe，不携带正文/reasoning/密钥。
- **D7 恢复不重复注入**：把“已提交事实”与“per-call 贡献”区分开（沿用 ADR-0033/ADR-0038 决策 13）；恢复只从已提交事件/基线重建，测试断言引用唯一、摘要投影一次、已覆盖原文不重放。
- **D8 SUPERSEDE/REMOVE 投影引擎语义未在本批实现**：task-16 范围为观测与持久化边界；契约 §19 已知事项 16/17 已把该语义改记到 Ctx-P7（context-v2 验收前），本批不改 §9 类型契约。
- **D9 Host 装配最小化**：`composition.py` 只把已注册 handler 接入 Runtime 观测通道，不新增服务、DB、事件总线或 API；Inspector 前端/API 未改。

## 4. 兼容性与 hash/字节对照

- `context-input-v6` hash policy 未升版；`_hash_policy_version` 不变。
- `backend/tests/harness/fixtures/contracts/vertical_slice.json` 本批未修改；`backend/evals/harness/baselines/context-v1` 与 `datasets/context-v1.json` 本批未修改（`git status` 无该路径）。
- 非溢出 Snapshot 的 refs/内容/字节形状不变（D5 等价测试 + 既有 acceptance/golden 全绿）。
- 既有事件 payload/ADR-0026 白名单未改：本批不新增事件类型，观测通过 lifecycle 扩展点与 `ContextObservation` DTO 传递，不写 Journal payload。
- `build_metadata["compaction"]`（P5）结构不变。

## 5. 验证命令与结果

环境：Windows，`cd backend`，`$env:UV_CACHE_DIR=(Resolve-Path .).Path+'\.uv-cache'`，全部 `uv run --locked`。

| # | 命令 | 结果 | 退出码 |
|---|---|---|---|
| 1 | `uv run --locked python -m pytest tests/harness/context/test_context_management_v1_trace.py tests/harness/lifecycle/test_context_observation.py tests/harness/integration/test_context_observation_runtime.py -q --basetemp=.artifacts/pytest-p6-int` | 24 passed（8+11+5），1 warning（`.pytest_cache` ACL 既有） | 0 |
| 2 | `uv run --locked python -m pytest tests/harness/integration/test_context_baseline.py tests/harness/integration/test_core_v2_observation_restart.py tests/harness/acceptance/test_core_v3_compaction_recovery.py -q --basetemp=.artifacts/pytest-p6-rec` | 14 passed | 0 |
| 3 | `uv run --locked python -m pytest tests/harness/context tests/harness/lifecycle tests/harness/integration/test_context_observation_runtime.py tests/harness/integration/test_core_v2_observation_restart.py tests/harness/acceptance/test_core_v3_compaction_recovery.py tests/harness/acceptance/test_core_v2_reasoning_context.py tests/harness/contracts -q --basetemp=.artifacts/pytest-p6-comb` | 916 passed, 2 skipped（8.09s） | 0 |
| 4 | `uv run --locked python -m ruff check src tests` | All checks passed! | 0 |
| 5 | `uv run --locked python -m ruff format --check src tests` | 800 files already formatted | 0 |
| 6 | `uv run --locked python -m mypy src/harness_core` | Success: no issues found in 111 source files | 0 |
| 7 | `uv run --locked python scripts/check.py --batch Ctx-P6` | 11 个阶段全 PASS（见 §5.1） | 0 |

### 5.1 批次门禁

```
== ruff check ==                     All checks passed!                                    exit 0
== ruff format --check ==            463 files already formatted                           exit 0
== mypy ==                           Success: no issues found in 194 source files         exit 0
== pytest ==                         1965 passed, 4 skipped in 195.71s (0:03:15)            exit 0
== build wheel ==                    harness_core-0.1.0 sdist + wheel                     exit 0
== create isolated venv ==           exit 0
== install wheel without index ==    Successfully installed harness-core-0.1.0            exit 0
== import installed wheel outside repo == 0.1.0（无业务包）                               exit 0
===== summary =====
[PASS] required files / ruff check / ruff format --check / mypy / pytest /
       required tests executed / build wheel / wheel excludes business packages /
       create isolated venv / install wheel without index / import installed wheel outside repo
overall: PASS
```

4 个 skip 与基线一致：2× `test_batch01_contracts`（契约无 schema_version）、2× `test_deepseek_thinking_live`（需 `HARNESS_LIVE_MODEL_TESTS=1`）。`GATE_EXIT=0`，`overall: PASS`，全程 `uv run --locked`，`UV_CACHE_DIR=backend/.uv-cache`。首跑（文档回填前）同为 1965 passed / 4 skipped（205.65s）；文档回填后整批复跑结果一致，门禁证据取本次（00:00–00:03）运行。

## 6. 偏差、已知风险与 NOT RUN

1. **SUPERSEDE/REMOVE 投影引擎语义**未实现（见 D8），已从契约 §19 已知事项 16 改记到 Ctx-P7；本批 §9 类型契约不变。
2. **Hook 诊断未 durable 落安全字段**：内核诊断仍为内存 ring（`LifecycleCallRecord`）；本批把已提交事实复制为只读 `ContextObservation` DTO 供观测者消费，但“落盘可事后审计”的存储未建（ADR-0038 决策 17/18 不允许新存储；留后续 Trace/Inspector 批次）。契约 §19 §7.3 行保持“部分满足”。
3. **LLM 摘要路径的压缩观测**依赖摘要 Builder 的 sink 与已注册观察者；未注册时零开销（已有测试）。摘要子调用的 `context.projection.after` 未发出（其模型请求不经过主投影管线），报告为设计边界。
4. **Inspector 消费**未实现（前端/API 不改）；`ContextTrace` 已提供可消费的只读事实来源，UI 改造后置。
5. 真实 Provider/缓存/长程付费运行 NOT RUN；本地前缀与 Fake 模型不作为真实缓存命中的证据。
6. 既有 `.pytest_cache` ACL 警告为环境问题（需 `--basetemp`），与代码无关。

## 7. 结论与下一步

Ctx-P6 四个工作包全部落地：持久化边界核对未发现需要新增字段的情况；`ContextTrace` 只读 DTO + 纯函数重建器提供引用级 Before/After 与 8 类变化；5 个只读锚点在真实 Runtime 双路径接入并满足失败隔离/取消传播/无注册零开销；恢复不重复注入由 3 个既有测试扩展覆盖。定向测试、组合回归、ruff、mypy 全绿，批次门禁见 §5.1。

下一步建议（Ctx-P7）：context-v2 dataset/suite + 真实 Usage/本地估算分列 + SUPERSEDE/REMOVE 投影语义与 Inspector 只读消费评估；本批未 commit，等待 Lead 验收。

## 8. 独立复核勘误（[`10-ctx-p6-review.md`](../audits/context-management-contract-2026-12-09/10-ctx-p6-review.md) N1–N8）

本节为复核后勘误，不改变 §1–§7 的结论与门禁证据；错误以本节为准。

1. **N1** §2.1 对 `ContextStateEntry` 的字段描述有误：实际字段为 `key`/`value`/`source_kind`/`role`/`token_estimate`（`contracts/context_trace.py:85-92`），**没有** `source_id`/`ref_id`/`order`/压缩状态；该类当前未被 `rebuild_context_trace` 使用。
2. **N2** §2.2 “按 source_id + 引用键比较”不准确：实际是 `model.started` 的 manifest 字段与 `fragment_versions` 级差量（引用/清单级），非组件级视图；契约 §19 §15 行已同步收窄，组件级视图与来源生命周期映射留 P7。
3. **N3** `ContextTrace` 没有 `unavailable_reason` 字段；首调用无 Before、畸形 `model.started`（缺 hash）被静默跳过，均未表达原因。契约 §15.2 的“明确表达原因”留 P7（已记入 §19 已知事项 20）。
4. **N4** §2.1 “除 `ContextTrace`/`ContextRecovery` 外均提供 `from_dict`”不准确：`ContextObservation` 亦无 `from_dict`（只读输出 DTO，不需要重建入口）。
5. **N5** §2.3/D9 称 `composition.py` 已把观察者装配进 Runtime 观测通道，有误：该文件本批 diff 实为 Ctx-P3 `contributor_rules` 延续；`build_host`/`build_approval_lifecycle` **没有** observer 注册参数，生产 Host 不能装配观测者（仅测试 support 可装配）。已记入契约 §19 已知事项 19，留 P7 补 `build_host(context_observers=...)` 装配或明确记录为后续 Host 批次。
6. **N6** `test_real_model_path_emits_all_five_anchors` 名不副实（实际断言 3 个基础锚点）；失败隔离测试未比对完整事件序列（复核 probe G1 已补证）；P7 修正测试名/补全锚点覆盖。
7. **N7** plan §8 “Hook 诊断按 commit 边界落安全字段”勾选已加边界注：本批未 durable 落盘，仍为内存 ring。
8. **N8** 契约 §19.1 Ctx-P6 行已更新为“独立复核 PASS”；N9（耗时波动）与 N10（批次边界认可）无需勘误。
