# Harness Context Management Contract v1 — 最终验收（Ctx-P1–P7 收口）

- 日期：2026-12-10
- 状态：**接受并落地（离线验收口径）**；`HEAD bde3333` 工作树未提交，未 commit。
- 范围：`docs/contracts/context-management-v1.md`（Accepted v1）+ 本仓 Harness Core 实现；批次 Ctx-P1–Ctx-P7 全部完成并经独立复核。
- 结论来源：契约 §19/§19.1、各批报告、独立复核报告 04–11，以及最终 P7 门禁独立复跑（`GATE_EXIT=0`）。

## 1. 交付物

| 交付物 | 路径 |
| --- | --- |
| 契约（Accepted，含 §19 追踪表与 §19.1 批次状态） | `docs/contracts/context-management-v1.md` |
| 接受决策 ADR | `docs/adr/ADR-0038-context-management-contract-v1.md` |
| 审计 01–03（映射/Context 实现/Runtime 观测） | `docs/audits/context-management-contract-2026-12-09/01-mapping-and-conflicts.md`、`02-context-code-audit.md`、`03-runtime-observability-audit.md` |
| 施工计划（P1–P7） | `docs/superpowers/plans/2026-12-09-context-management-v1.md` |
| 批次报告 P1–P6 | `docs/reports/Context-Management-Contract-Ctx-P1.md` … `-Ctx-P6.md` |
| P7 基准/验收报告 | `docs/reports/Context-Management-Contract-v2-Benchmark.md` |
| 独立复核报告 04–11 | `docs/audits/context-management-contract-2026-12-09/04-ctx-p1-review.md` … `11-ctx-p7-review.md` |
| 基准资产（离线、内容寻址） | `backend/evals/harness/datasets/context-v2.json`、`suites/context-v2/suite.json`、`baselines/context-v2/3f2b4f47…/`；context-v1 保留为历史基线 |

## 2. 批次链与证据

| 批次 | 能力 | 独立复核 | 门禁证据 |
| --- | --- | --- | --- |
| Ctx-P1 | 契约类型骨架（Zone/InjectionPoint/Lifecycle/UpdatePolicy/SemanticType/ContextSourceRule、`SourceKind.MAILBOX` 预留、ContextBlock 可选元数据，零行为变更） | PASS（04） | `check.py --batch Ctx-P1` 11 阶段 PASS，`GATE_EXIT=0` |
| Ctx-P2 | Builder 8 位置显式段槽 + `(order, source_id)` 全序、静态/半静态越权 fail-closed、hash 统一 `context-input-v6`（一次性更新黄金） | PASS（05） | 11 阶段 PASS，1865 passed / 4 skipped |
| Ctx-P3 | 贡献注册元数据（`ExtensionRegistration.context_rule`）、内核绑定/摘要、Runtime fail-closed、恢复双非空校验 | PASS（06） | 11 阶段 PASS，1885 passed / 4 skipped |
| Ctx-P4 | System Prompt 组件化（base/profile/trust_boundary/extension_protocol/configured）、动态控制块、`baseline_version`/`baseline_change_reason`、Adapter 前导 SYSTEM 合并 | PASS（07/08，含 C05b 返工复核） | 11 阶段 PASS，1910 passed / 4 skipped |
| Ctx-P5 | L1 Snip / L2 Microcompact 结构化 / L3 Collapse + `ContextOriginalIndex`（build_metadata，不升 hash）、原文 ref 命名空间 | PASS（09） | 11 阶段 PASS，1941 passed / 4 skipped |
| Ctx-P6 | 持久化边界核对（不新增字段）、`ContextTrace`/`rebuild_context_trace` 纯函数重建与 8 类变化、5 个只读观测锚点（主+摘要双路径、失败隔离） | PASS（10） | 11 阶段 PASS，1965 passed / 4 skipped |
| Ctx-P7 | context-v2 数据集/suite（12 case/14 样本）、benchmark 最小扩展、内容寻址基线 `a680…`、§16 矩阵、N5 生产 Host 观测装配 + Host→Run E2E | PASS（11） | 11 阶段 PASS，**1974 passed / 4 skipped（205–208s），`GATE_EXIT=0`** |

关键数字：最终门禁 ruff 465 files、mypy 194 files、pytest 4 skip = 2 个历史 schema 版本 skip + 2 个 live-model skip（`HARNESS_LIVE_MODEL_TESTS=1` 才运行，本批 NOT RUN）；定向 P7 38 passed；`context-v2` offline full 14/14 PASS（fake usage：input 4560 / output 912；估算 28008；compaction 5）；`context-v1` 11/11 PASS 且与 v1 历史基线 compare compatible/differences=[]/regressions=[]。

## 3. 契约覆盖

- §19 追踪表 45 行均有状态（已满足 / 部分满足，部分满足项均登记偏差与后续边界）；§19.1 七批全部有完成状态、门禁数字与报告链接。
- 已知事项 1–21 全部落盘（含 P4 C05b 偏差登记、P5 阶梯/索引边界、P6 持久化边界、P7 验收口径/未验证项、SUPERSEDE/REMOVE 记录）。
- 与契约的关键实现取舍均在 ADR-0038 与批次报告中记录（P4 控制块 per-message 估算、P5 确定性阶梯 L2 先行、P6 引用级观测、P7 benchmark 计数口径与 baseline_id 说明）。

## 4. 已知偏差与边界（均已登记，不阻塞接受）

1. ContextBlock 组件元数据为可选字段、未持久化进 Snapshot 正文（§2.1/§2.6：部分满足）。
2. Core 原生来源（instruction/history/tools/memory 内置路径）仍可绕过贡献注册（§5：部分满足）。
3. 三区域映射未新增协议层字段，由 Adapter 前导 SYSTEM 合并与逻辑段槽实现（§3/§3.5：已满足，协议映射为 Adapter 职责）。
4. `ContextOriginalIndex` 与压缩动作保存在 `build_metadata["compaction"]`，不进入 hash、不落持久化字段（§12.1：已满足，持久化复用 Journal 最小事实）。
5. Before/After 为引用级视图，无组件级 durable 视图与 `unavailable_reason`（§15.1/15.2：部分满足）。
6. Mailbox 仅类型层（`SourceKind.MAILBOX`/`ContextSemanticType.MAILBOX`）+ benchmark 离线投影；无原生路由（§8：部分满足，预留）。
7. 缓存：本地前缀诊断与 fake usage 分列已记录（`prefix_diagnostic_calls=24`），**不得当作真实供应商缓存命中证据**；真实 Provider 缓存/Usage NOT RUN（§13：部分满足）。
8. Hook 控制型点与观测锚点为既有内核扩展，未实现契约 §7.2 全部 14 个独立钩子（以逻辑阶段清单解释，§7.1/§7.2：部分满足）。
9. Inspector 前端/API 未消费观测 DTO，UI 后置（§15.4：部分满足）。

## 5. NOT RUN / 未验证

真实 Provider 的 Usage/缓存命中/SSE/付费长程运行；live/replay 模式；L1 Snip / L3 Collapse / L4 Autocompact / Search-Expand 的 benchmark 场景（已有 P5/P6 离线测试替代证据，但不在 context-v2 套件内覆盖）；Mailbox 原生路由；块级 update-log 与投影引擎化；durable Hook 诊断审计存储；Journal 篡改跨重启 E2E；会话语义下 SUPERSEDE/REMOVE 的完整执行。

## 6. 仓库状态与安全边界

- `HEAD bde3333`，无 commit（按仓库规则未自动提交）；工作树 65 行 = 36 M + 29 ??（含既有 `how-claude-code-works/`），context-v1 dataset/baselines/suite 逐字节未变。
- 未新增数据库/服务/独立注册内核/事件 payload；未改 snapshot hash v6 语义；未改 Inspector；未调用收费模型。
- 产生的临时 pytest 目录与探针均在 gitignored 区域；基线为 untracked 但未被 gitignore（需随交付物一并保留）。

## 7. 验收判定

- 契约 v1 的“目标语义接受 + 分批实现 + 离线测试与 backend 门禁证明”目标**已达成**；无阻塞项（P1–P7 均 PASS 并有独立复核）。
- 真实供应商缓存收益、live 行为与 UI 消费**未验证**，本报告不作相关性能声明。

## 8. 建议的后续候选（不自动进入）

1. 真实 Provider 探针/基准（cache-v2/live-replay）验证多 SYSTEM、缓存字段与推理续写。
2. Inspector 前端/API 消费 `ContextTrace`/`ContextObservation`（Before/After 视图）。
3. Mailbox 原生路由与消息生命周期（按契约 §8 预留语义）。
4. 投影引擎化（组件级有效视图）与 durable Hook 诊断审计。
5. 将 v2 数据集生成脚本入库 `backend/scripts/`（11 复核 N8），并统一 `baseline_id` 可复现口径。
