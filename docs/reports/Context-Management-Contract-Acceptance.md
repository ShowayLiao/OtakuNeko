# Context Management Contract v1 — 接受报告

- 日期：2026-12-09
- 状态：**Accepted（目标接受 + 分批判验收）**；实现未完成，完成状态以契约 §19 与各批报告为准
- 基线：HEAD `bde3333`；工作树在本报告落库时仅含本次新增/修改文件（见 §5）
- 关联：[契约](../contracts/context-management-v1.md)、[ADR-0038](../adr/ADR-0038-context-management-contract-v1.md)、[施工计划](../superpowers/plans/2026-12-09-context-management-v1.md)

## 1. 结论

1. Context Management Contract v1 按 **ADR-0038「目标接受 + 分批判验收」** 接受：目标语义、偏差登记方式与验收口径冻结；接受不等于实现完成，任何实现完成声明以契约 §19 状态和 `docs/reports/` 的实测证据为准。
2. 契约头部已修正为真实链接并明确“接受 ≠ 完成”；§19 已补逐条追踪表（条款 → 现状 → 批次 → 偏差）与 6 项接受时已知事项。
3. 同日三份只读审计（映射/代码/Runtime 观测）结论一致：方向与现有架构一致，主要缺口在实现级（三区域/注入位置、组件身份、基线、注册元数据、L1/L3、索引、持久化观测），无架构方向性冲突；直接冲突为 System Prompt 单字符串与动态信息拼入 system。
4. 施工按 Ctx-P1…Ctx-P7 分批判验收，每批独立报告、独立门禁；未获授权不自动进入下一批、不提交 commit。
5. Ctx-P1（契约类型骨架）已实现并通过定向验证与独立复核（见 §4、§6）；后续批次未开始。

## 2. 审计结论摘要（证据：`docs/audits/context-management-contract-2026-12-09/01–03`）

| 维度 | 结论 |
| --- | --- |
| 方向一致性 | §1/§10/§13/§17/§18 与 `ARCHITECTURE.md` §4/§5/§6、`CONTRACTS.md` §2/§7.12/§8 及 ADR-0025/0027/0028/0032/0033 不冲突 |
| 已有可复用 | ContextBlock/Snapshot/manifest/build_metadata、Builder 单一 `_plan`、ExtensionRegistry/Kernel、ContextContributor 单路径、DeterministicCompactor、四态 BudgetAssessment、L4 摘要链路、Search/Expand、Journal/Checkpoint、context-v1 Benchmark |
| 实现缺口 | 三区域/注入位置、组件身份、ContextBaseline、注册六类元数据、更新策略/生命周期枚举、L1/L3、压缩产物索引、Snapshot 持久化观测、规则版本可识别 |
| 直接冲突 | System Prompt 为单字符串；continuation/budget notice/controller notes 拼入 system（与 §4、§13 冲突） |
| 治理项 | 契约原头部自述 Accepted 并引用不存在的 ADR/报告/计划、§19 为空 → 已修（ADR-0038 + 计划 + §19） |

## 3. 接受决策要点（详见 ADR-0038）

- 三区域与 8 个注入位置冻结；位置为内部元数据，不发送给模型。
- `ContextBlock` 以可选字段承载组件元数据；Ctx-P1 零行为变更（`to_dict` 字节级不变）。
- 基线用 `ContextSourceManifest.baseline_version`/`baseline_change_reason` 表达，不新建持久实体。
- 贡献注册用轻量 `ContextSourceRule` 扩展既有 `ExtensionRegistration`，不建第二套注册内核、不恢复 `ContextProvider` Port。
- 保留 ADR-0033 per-call 贡献检索语义（已写入契约 §19 已知事项 1）。
- 压缩升级顺序与四态压力映射冻结：ok / deterministic_compaction_available（L1→L2→L3）/ llm_summary_required（L4）/ uncontainable（安全失败）。
- 原文索引只读推导，不复刻存储；禁止摘要套摘要（深度 ≤1）。
- Mailbox 仅语义预留（`SourceKind.MAILBOX`、`ContextSemanticType.MAILBOX`），不实现路由/Agent Team。
- 预计 Ctx-P2/P4 升 `context-input` hash policy（预期 v6），一次性更新 golden fixture 与断言。

## 4. 门禁与基线证据（真实运行）

### 4.1 接受前基线门禁（HEAD `bde3333`，非沙箱终端）

命令（cwd=`backend/`，`UV_CACHE_DIR=backend/.uv-cache`）：

```powershell
uv run --locked python scripts/check.py --batch Batch16
```

结果：**overall PASS，`GATE_EXIT=0`**，逐阶段全部 PASS：required files / ruff check / ruff format --check / mypy（189 files）/ pytest（**1850 passed, 4 skipped**）/ required tests executed / build wheel / wheel 内容检查 / create isolated venv / install wheel without index / import installed wheel outside repo。

说明：workspace-write 沙箱内 `python -m venv` 的 ensurepip 会因临时目录 `os.chmod` 被拒绝而失败（`PermissionError [WinError 5]`）；该失败为环境限制，完整输出见 `backend/.artifacts/gate-batch16-fullaccess.log`。非沙箱重跑后 clean-install 全通过。

### 4.2 Ctx-P1 定向验证

见 [`Context-Management-Contract-Ctx-P1.md`](Context-Management-Contract-Ctx-P1.md) §4–§5 与独立复核 `docs/audits/context-management-contract-2026-12-09/04-ctx-p1-review.md`：新增契约测试 44 passed；契约回归 724 passed/2 skipped；ruff/mypy（scoped）PASS；批门禁除沙箱 clean-install 外全部 PASS（非沙箱复跑结果以复核报告为准）。

## 5. 工作树状态（本报告落库时）

- 修改：`backend/src/harness_core/contracts/context.py`、`backend/src/harness_core/contracts/__init__.py`、`backend/scripts/batches.json`。
- 新增：`docs/contracts/context-management-v1.md`、`docs/adr/ADR-0038-context-management-contract-v1.md`、`docs/superpowers/plans/2026-12-09-context-management-v1.md`、`docs/audits/context-management-contract-2026-12-09/01–04`、`docs/reports/Context-Management-Contract-Ctx-P1.md`、`backend/tests/harness/contracts/test_context_management_v1.py`。
- 未跟踪参考目录：`how-claude-code-works/`（用户提供，未纳入实现）。
- 未提交 commit；无破坏性清理。

## 6. 未验证 / 已知风险

1. 真实 Provider 缓存命中、真实 SSE、长程付费运行、前端 Inspector 消费：沿用 C1–C5 与 Benchmark 报告的 **NOT RUN** 口径。
2. 门禁可信度：`docs/reviews/workspace-review-2026-12-07/SUMMARY.md` 的 B09-2（cache 回归门禁恒真）、B10-1（CI `--suite full` 目录不一致）修复前，批次 PASS 只代表当前门禁口径通过；本报告不据此宣称缓存性能提升。
3. Ctx-P2/P4 将升 hash policy 并改 golden fixture，属高风险批次，需独立验收。
4. Ctx-P1 的 `ContextSourceRule.trigger/compression_policy` 目前仅格式校验，语义在 Ctx-P2/P3 细化（已登记）。
5. `mypy src` 全量存在 22 个既有业务包错误（8 文件），与本契约改造无关；门禁 mypy 范围为 `HARNESS_PACKAGES`。

## 7. 下一步

Ctx-P2（Builder 插槽化 + `context-input-v6`）为下一批；需明确授权后启动。Ctx-P3 可与 Ctx-P2 部分并行，但 `builder.py`/`engine.py` 写域需串行协调。
