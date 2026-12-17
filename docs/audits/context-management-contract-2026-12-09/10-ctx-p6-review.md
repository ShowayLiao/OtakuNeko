# Ctx-P6 独立复核（task-17）：持久化边界与上下文生命周期观测

- 复核者：ctx-reviewer（独立复核）
- 日期：2026-12-09
- 基线：HEAD `bde3333` + 未提交 Ctx-P1…P6 工作树；`git status --porcelain` 55 项，无 commit
- 范围：Ctx-P6 契约/观测锚点/重建器/持久化边界/测试/文档/门禁
- 只读：未修改实现、测试、fixture、batches.json、文档；唯一写产出为本报告；探针在 `backend/.artifacts/audit-p6/`（gitignored）
- 实现者报告：`docs/reports/Context-Management-Contract-Ctx-P6.md`（158 行）

## 结论：PASS（放行 Ctx-P6 验收，无阻塞）

核心能力（5 个只读锚点、双路径接入、引用级重建器、持久化边界、无注册零开销）经独立探针与门禁复现成立；存在报告表述偏差与非阻塞覆盖缺口（N1–N10），不影响批次目标达成，建议 §19.1 维持「完成」并补「独立复核通过」。

## A–H 逐项结论

| 项 | 结论 | 证据 |
| --- | --- | --- |
| A 契约一致性 | PASS（含 N1–N4 偏差） | 5 锚点名称/§7.2 一致；8 类 `ContextChangeType` 与契约 §15.3 完全一致；DTO roundtrip/reject_unknown/JSON-safe 独立验证通过（probe A1–A6）。偏差：`ContextStateEntry` 实际字段为 key/value/source_kind/role/token_estimate，**无 source_id/ref_id/order/压缩状态**（N1）；重建为 manifest 字段级而非"source_id+引用键"（N2）；无 `unavailable_reason`（N3）；`ContextObservation` 亦缺 `from_dict`（N4） |
| B 重建正确性 | PASS（引用级；N2 范围收窄） | `rebuild_context_trace` 纯函数、无 I/O、不调 Builder（静态阅读）；probe B1/B2/B4 与 C1/C2：canary 不入 trace、2 calls/1 recovery、确定性与乱序输入等价；8 类可判定（Moved/Compressed/Restored/Added/Removed/Modified/Unchanged/Superseded）；相同 manifest 不同 snapshot_hash → UNCHANGED（D1，证明无组件/hash 级判定）。实现不物化 before/after 状态对象（契约 §15.2 允许引用级重建），自洽性由相邻 MODEL_STARTED 的 manifest 差量表达；首调用无 before 且无原因字段（N3） |
| C 5 个锚点 | PASS | 名称/注册/顺序/10s 超时/异常隔离由 lifecycle 测试覆盖；probe G1：抛异常 observer 下 Run 事件序列（8 条）与状态（SUCCEEDED）与无 observer 完全一致；G2：每次模型调用收到 build.before/snapshot.created/projection.after 三锚点（2 calls × 3）；G3：无注册 runtime `_lifecycle is None`；取消传播由 `test_context_observation.py` 覆盖 |
| D 持久化边界/恢复 | PASS | `git diff --stat` 对 events/persistence/state/transcript 为空（无新字段/白名单改动）；恢复不重复注入为真实崩溃窗口：`test_context_baseline.py:322-378` 用 `_CommitProxy` 在 MODEL_COMPLETED 前抛 `_SimulatedCrash`，journal 仅 1 条 MODEL_STARTED，再 `runtime.resume` 断言版本一致、`stable fact` 恰一次、refs 唯一；另两个扩展测试同理 |
| E 安全/隐私 | PASS | probe B1：合成事件 payload 中的 canary/正文（messages/content/summary）不出现在 trace JSON；H1：真实 run 的 user 文本不出现在 trace；trace 只读取白名单 payload 键；Observation 仅引用/限额/facts；`ContextStateEntry.value` 受标识符字符集约束 |
| F 测试质量 | PASS（N6） | 新 24 tests 实测全过；测试含真实断言（锚点顺序/失败诊断/超时/去重/取消/字节等价），非自证式；N6：`test_real_model_path_emits_all_five_anchors` 实际只断言 3 个基础锚点；失败隔离测试未比对完整事件序列（本复核 probe G1 补证） |
| G 独立门禁 | PASS | `check.py --batch Ctx-P6`：11 阶段全 PASS，pytest **1965 passed / 4 skipped / 206.50s**，ruff/format/mypy/构建安装导入全绿，**GATE_EXIT=0**（日志 `backend/.artifacts/audit-p6/gate.log`）；与报告 §5.1 计数一致（195.71s→206.50s 为耗时波动） |
| H 工作树/文档 | PASS（N5/N7/N8） | HEAD `bde3333` 无 commit；dataset/baselines diff=0；无 P7 实现（events/journal 无 diff）；plan §8 全 `[x]`+落地补记、ADR-0030 追加修订、ADR-0038 P6 补记、CONTRACTS.md §8.4 P6 修订、batches.json Ctx-P6（21 required_files）均同步；偏差见 N5/N7/N8 |

## 实测命令与退出码（backend/，`UV_CACHE_DIR=backend/.uv-cache`）

| # | 命令 | 结果 |
| --- | --- | --- |
| 1 | `uv run --locked python -m pytest tests/harness/context/test_context_management_v1_trace.py tests/harness/lifecycle/test_context_observation.py tests/harness/integration/test_context_observation_runtime.py -q` | 24 passed，0.24s，exit 0 |
| 2 | `uv run --locked python -m pytest tests/harness/integration/test_context_baseline.py tests/harness/integration/test_core_v2_observation_restart.py tests/harness/acceptance/test_core_v3_compaction_recovery.py -q` | 14 passed，0.56s，exit 0 |
| 3 | 组合回归（context/lifecycle/3 扩展/acceptance reasoning/contracts） | 916 passed，2 skipped，8.31s，exit 0 |
| 4 | `uv run --locked python -m ruff check src tests` | All checks passed，exit 0 |
| 5 | `uv run --locked python -m ruff format --check src tests` | 800 files already formatted，exit 0 |
| 6 | `uv run --locked python -m mypy src/harness_core` | Success: 111 source files，exit 0 |
| 7 | `uv run --locked python scripts/check.py --batch Ctx-P6` | 11 阶段 PASS，1965 passed/4 skipped，GATE_EXIT=0 |
| 8 | `git diff --exit-code -- backend/evals/harness/datasets backend/evals/harness/baselines` | exit 0（数据洁净） |
| 9 | `uv run --locked python .artifacts/audit-p6/probe_p6.py` | **24/24 PASS，EXIT=0** |
| 10 | `uv run --locked python -m pytest tests/harness/benchmark -q` | 178 passed，65.23s，exit 0（context-v1 11 场景全 PASS，无压缩回归） |

## 独立探针要点（`backend/.artifacts/audit-p6/probe_p6.py`，24 检查）

- DTO：`ContextStateEntry`/`ContextChange`/`ContextCallTrace` roundtrip 相等、未知字段被拒、JSON-safe；`ContextTrace`/`ContextRecovery`/`ContextObservation` 无 `from_dict`；非法锚点被拒。
- 重建：合成事件（含 canary 正文/摘要）→ trace JSON 无 canary；2 calls + Moved/Compressed/Restored 判定；重复重建与乱序输入结果相同；相同 manifest 不同 hash → 仅 UNCHANGED；`fragment_versions` 差异 → Added/Removed；缺 `context_snapshot_hash` 的 MODEL_STARTED 被静默跳过且无 `unavailable_reason`（证明 N3）。
- Builder：非溢出时 `observation_sink` 零调用且 snapshot hash/blocks/build_metadata 与无 sink 完全一致；压力路径恰发 before/after 两锚点、facts 为引用级（无 content 键）、有/无 sink 的 snapshot hash/估算/truncation_actions/compaction metadata 相同。
- Runtime：抛异常 observer 下事件序列与状态不变、每调用收到 3 个基础锚点、无注册 runtime 无 lifecycle；真实 run 重建 trace 的 calls 带 ref/hash 且不含 user 正文。

## 非阻塞问题

- **N1** 报告 §2.1 对 `ContextStateEntry` 字段（source_id/ref_id/order/压缩状态）的描述与实现不符；该类当前未被重建器使用。
- **N2** 报告 §2.2 "按 source_id+引用键比较" 不准确：实际为 manifest 字段 + `fragment_versions` 级；契约 §15.1 的"组件变化/来源生命周期/估算 Token 变化"仅部分覆盖，建议修正报告或把组件级视图列入 P7；契约 §19 :838/:839 的"已满足（引用级）"措辞应同步收窄。
- **N3** 报告称 `ContextTrace` 含 `unavailable_reason`，实现无此字段；ADR-0038 P6 补记与契约 §15.2 要求"未形成上下文时明确原因"，当前首调用/畸形事件均无原因表达（malformed MODEL_STARTED 静默跳过）。
- **N4** 报告称"除 ContextTrace/ContextRecovery 外均提供 from_dict"，`ContextObservation` 亦无。
- **N5** 报告 §2.3/D9 称 `composition.py` 已把 observer 装配进 Runtime 观测通道；`src/harness_host/*.py` 对 `ContextObservationObserver/context_observers/observe_context` 零命中，`build_host` 无 lifecycle/observer 参数 → **生产 Host 无注册观测者路径**（仅测试 support 可装配）。建议 P7 增加 Host 参数或修正报告。
- **N6** 测试 `test_real_model_path_emits_all_five_anchors` 名不副实（仅 3 个基础锚点）；失败隔离测试未比对完整事件序列。
- **N7** plan §8 :91 checkbox 写"Hook 诊断按 commit 边界落安全字段，可事后审计"，与报告 §6.2 自认"内存 ring 未 durable"及 §19 :821 部分满足不一致；建议勾选旁注明边界。
- **N8** §19.1 :876 仍为"待独立复核"，本报告 PASS 后应更新为"复核通过"；§19 §15 行措辞按 N2 修正。
- **N9** 报告 §5.1 门禁耗时 195.71s，本次 206.50s（计数一致，属波动）。
- **N10** 摘要子调用不发 `projection.after`、Hook 诊断未 durable、SUPERSEDE/REMOVE 投影语义留 P7 均已在 §19 已知事项 17/18 登记，本复核认可为批次边界，非阻塞。

## §19 建议

1. Ctx-P6 状态维持「完成」，验收证据追加本复核报告；`§19.1 :876` 更新为「独立复核 PASS」。
2. §19 :838/:839 建议把"已满足（引用级）"改为"已满足（manifest/压缩事件引用级；组件级视图与 unavailable_reason 留 P7）"，与实现一致。
3. 报告 N1–N6 建议在 P6 报告内做勘误或由 P7 处理；N5 若 Host 观测通道属 P6 目标，需补一行装配（`build_host`/`build_approval_lifecycle` 透传 context_observers），否则明确记为 P7。

## 未验证项（NOT RUN）

- 真实 Provider/缓存命中、长程付费运行、Inspector 前端/API 消费（沿用 §19 已知事项 18 口径）。
- Journal 篡改跨重启 E2E、`build_host(contributor_rules)` Host→Run E2E（Ctx-P3 N5，仍留 P7）。
- 真实进程崩溃（非模拟 `_CommitProxy`）下的观测通道行为；超时/取消在生产调度下的边界。
- 逐字符合规工具（`git diff` 仅证明未改 events/persistence 目录，未审计全部调用点）。
