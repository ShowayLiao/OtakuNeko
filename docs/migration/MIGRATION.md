# Harness 重建计划入口：三个阶段

日期：2026-10-28；并行开发约定更新于 2026-10-29。当前批次 Batch01–Batch16；三阶段保留交付边界，第一、二阶段允许按契约并行开发。

| 阶段 | 批次 | 目标 |
|---|---|---|
| 第一阶段 | Batch01–Batch10 | 完整可运行、业务无关的 Harness；持久化、恢复、审批、幂等、Context、模型、安全事件和通用入口 |
| 第二阶段 | Batch11–Batch13 | 将原后端整理为 Service / Infrastructure，复用业务 HTTP/MCP 入口，Harness 经 MCP 使用业务能力 |
| 第三阶段 | Batch14–Batch16 | 前端直接迁移新 Auth/HTTP/SSE 与业务 API，完成浏览器验收、旧端点下线、切换回滚和交接 |

- [当前完整实施计划](../superpowers/plans/2026-10-28-harness-rebuild-batch01-16.md)
- [Harness 生命周期扩展增量路线](../superpowers/plans/2026-11-28-harness-lifecycle-extensions.md) · [P0 审计](../reports/Harness-Lifecycle-Extension-Audit-2026-11-28.md) · [P1 设计记录](../reports/Harness-Lifecycle-Extension-P1.md) · [迁移与删除清单](harness-lifecycle-extensions-migration.md)。各阶段以对应报告与实测门禁为准。
- [G1 后 Harness Core v2 增量计划（W0 → Batch201，W0A → Batch202）](../superpowers/plans/2026-11-05-harness-core-v2-runtime-loop.md)：W0 合同/fixture 已登记 Batch201；W0A Session 准入与补偿已登记 Batch202，验收证据见 [Batch202 报告](../reports/CoreV2-W0A-Batch202.md)；W1 Runtime/Loop 关系改造已登记 Batch203，验收证据见 [Batch203 报告](../reports/CoreV2-W1-Batch203.md)；W2 Observation 一致投影已登记 Batch204，验收证据见 [Batch204 报告](../reports/CoreV2-W2-Batch204.md)；W3 可恢复的累计预算账本已登记 Batch205，实施与验收结果见 [Batch205 报告](../reports/CoreV2-W3-Batch205.md)。W4 已登记并由 Batch206 实施，验收结果见 [Batch206 报告](../reports/CoreV2-W4-Batch206.md)；W5 已由 Batch207 实施与验收，详见 [Batch207 报告](../reports/CoreV2-W5-Batch207.md)；W6 调度 Contract 已冻结并登记 Batch208，实施及验收状态以 [Batch208 报告](../reports/CoreV2-W6-Batch208.md) 为准；W7 Contract 已冻结并映射 Batch209，实施及验收见 [Batch209 报告](../reports/CoreV2-W7-Batch209.md)；W8 Contract 已冻结并映射 Batch210，实施与验收状态只以 [Batch210 报告](../reports/CoreV2-W8-Batch210.md) 为准；W9 Contract 已冻结并映射 Batch211，实施与验收见 [Batch211 报告](../reports/CoreV2-W9-Batch211.md)。
- [架构与三阶段设计说明](../superpowers/specs/2026-10-28-harness-core-design.md)
- [独立业务 MCP 接口约定 v2](../compatibility/mcp-contract.md)
- [Personal Agent 持续学习修订 ADR-0018](../adr/ADR-0018-personal-memory-continuous-learning.md)、[Memory v2 Contract](../contracts/personal-memory-learning-v2.md)与[设计变更报告](../superpowers/specs/2026-11-12-personal-agent-memory-design-revision.md)：取代 ADR-0017/v1 中的受限后台触发目标，不改变现有批次验收状态。
- 增量计划执行记录：[统一 Runtime Core 计划](../superpowers/plans/2026-11-16-unified-runtime-core.md)（Core-P1–P6、G2-H）与 [Personal Agent Service 计划](../superpowers/plans/2026-11-16-personal-agent-service.md)（Personal-P1–P8、G2-S）。验收证据见 `docs/reports/Core-P*.md`、`Personal-P*.md`、`G2-H.md`；G2-S PASS，G2-H 定向验收 PASS，G2-H 批次门禁仅被并发在途改动阻塞。提交记录：`7baeda7`（P5）、`900d23d`/`20dd568`（Core-P6a/P6b）、`27c594e`（P6）、`dd15c33`（P7）、`490a860`（P8）、`e4fe9b2`（任务 Run 审批 + HTTP 端点）。
- [Backend 渐进式迁移规范](backend-migration.md)
- [业务边界 ADR-0003](../adr/ADR-0003-business-service-boundary.md)、[媒体身份/Progress ADR-0005](../adr/ADR-0005-media-identity-and-progress.md)、[Provider/存储 ADR-0006](../adr/ADR-0006-provider-capabilities-and-storage.md)、[Library/同步 ADR-0007](../adr/ADR-0007-media-library-and-sync.md)、[身份认证/委托 ADR-0008](../adr/ADR-0008-identity-authentication-and-delegation.md)、[计划/日历/旧日程 ADR-0010](../adr/ADR-0010-media-plans-calendar-and-legacy-schedule-import.md)、[外部来源只读与本地合并 ADR-0012](../adr/ADR-0012-external-media-readonly-and-local-merge.md)
- [原 B00–B18 历史计划](archive/2026-10-28-original-b00-b18.md)
- [三阶段重排前 Batch01–16](archive/2026-10-28-pre-three-phase-batch01-16.md)
- [三阶段重排前设计](archive/2026-10-28-pre-three-phase-design.md)

第一阶段不依赖 OtakuNeko、业务数据库、业务登录或前端；用合成工具验证读写可靠性，Memory 使用 Fake/No-op。第二阶段业务 Service 与 Infrastructure 独立于 Core，HTTP 与 MCP 共用身份上下文、业务规则和资源授权。第三阶段修改前端使其直接调用新 API，并下线旧业务端点，不维持旧 DTO 兼容层。

业务线以标准 MCP 接口约定面向 Claude Code、Cursor、Codex 与标准 SDK Client，不等待 Core 或 G1。Batch12 客户端验收要求 SDK 合同测试和 Claude Code 实际认证/发现/只读调用；Cursor/Codex 实测为可选，未运行不阻塞且不作兼容声明。Batch11、Batch12 服务端、Batch13 业务端可按自身依赖推进；Harness MCP Adapter、Memory Reader 和 Host 联调单列为汇合工作。G2-S 证明业务 HTTP/MCP 可独立交付；G2-H 在 G1 与 G2-S 就绪后证明 Harness 集成；完整 G2 要求两者均通过。Core 写入门禁继续约束 Harness 接入，业务端独立写能力也必须经过自身授权、幂等及核对认证。

Backend 升级为多媒体、多来源管理平台：A 设计身份/关系、Provider/Connector、Library/Progress 和全新 Schema；B 基础本地服务与 C 多来源 Catalog 在契约稳定后并行；D 的既有报告保留其当时范围与结论。Batch11-E 前必须完成 Pre-E-01–05：冻结外部只读契约、Bangumi 可信读边界、用户确认的本地 Merge、Provider/SQLite/PostgreSQL 证据及共享入口准备；全部 Gate 通过后，E 才按独立 HTTP/部署计划启动。MCP 完整 Server 仍归 Batch12，Batch13 业务端仍不等待 G1。

稳定内部 media_id + 多来源三元组外部引用是身份基础，Anime 不再是顶层抽象。首批 Bangumi Archive+API、TMDB 在线、Open Library 在线使用独立存储/刷新策略，其他来源预留或需核实。外部来源业务只读；私有账户读取由用户逐次发起。Remote Snapshot 与本地状态分离；Preview → Selection → Trusted Confirmation → 本地 Commit 只修改用户明确选择的本地字段，不存在云端 Push 或自动 Pull。Provider 故障不破坏本地媒体库；Calendar/Progress/Memory 各有 owner（详见 [ADR-0012](../adr/ADR-0012-external-media-readonly-and-local-merge.md)）。

当前已知旧 worktree/数据库仍是测试数据，本轮不读取、导入、修改或删除。新决策要求保留针对项目 Owner 单独指定并核实的真实快照的一次性只读 importer；临时 crosswalk/quarantine 仅在受限迁移 staging，不能进入运行时 Schema、双写或长期 API 适配。业务数据库正式支持 SQLite/PostgreSQL，部署显式选择其一并分别执行 Migration/Repository 验收；Harness Journal 不受此决定自动改变。Batch14 前端改为直接消费新 Auth/Media/Calendar API。ADR-0004 已被新 ADR 取代；既有 Core、执行报告/归档及历史状态不变。

本次修订以 [`Batch11-A2.md`](../reports/Batch11-A2.md) 记录设计/契约审查 PASS；这不表示 Batch11 业务运行实现已完成。Batch11-B/C 与 Batch11-D 的历史报告保留原执行范围；D 中回写/自动拉取实现不符合 ADR-0012，Pre-E 阶段须明确废弃并替换为只读 Snapshot + 本地 Merge。Pre-E 各 Gate、后续 Batch11-E–F、Batch12–13 的运行结果、真实 Provider 条件/接口、双方言数据库、实际导入、MCP 与浏览器流程均须分别留证。Batch14–16 改为前端直接迁移新 API；G3、完整 G2 和生产授权边界保持。

旧 B00–B18 以及重排前 Batch01–16 不再指导当前执行。Batch01 同步原 ARCHITECTURE/CONTRACTS/ADR/AGENTS 的旧入口和相应语义；身份、权限、隐私、原工作区只读、禁止盲目重试等边界继续保留。

Batch01 本地离线门禁 PASS；Batch02–Batch03 的实现及功能、合同、安全和架构回归已完成。Batch04、Batch05 本地统一离线门禁均 PASS；Batch05 已实现 Checkpoint 与单 Worker 重启恢复。Batch06 已实现审批摘要和绑定、可持久等待与恢复、执行时重新授权、撤销/拒绝/超时/取消处理；`uv run --locked python scripts/check.py --batch Batch06` 本地完整门禁 PASS（295 passed、2 个既定 skip，Ruff、mypy、构建、隔离安装和仓库外导入通过）。Batch07 已实现 scoped idempotency、unknown outcome 核对、合成效果 kill/restart 故障矩阵及人工主体校验；`uv run --locked python scripts/check.py --batch Batch07` 本地累计门禁 PASS（318 passed、2 个既定 skip；Ruff、格式、mypy、构建、隔离安装和仓库外导入均通过）。此前 Windows DLL 初始化失败已通过同一 venv 的沙盒/非沙盒对照确认与 Codex 执行沙盒有关；本次门禁使用锁定项目环境。远端 Actions 尚未运行。`harness-offline` 已滚动为 Batch09 必需门禁；Fake/合成 Eval PR baseline 仍计划在 Batch10 稳定 Eval 后建立。Batch04 详情见 [docs/reports/Batch04.md](../reports/Batch04.md)、Batch05 详情见 [docs/reports/Batch05.md](../reports/Batch05.md)、Batch06 详情见 [docs/reports/Batch06.md](../reports/Batch06.md)、Batch07 详情见 [docs/reports/Batch07.md](../reports/Batch07.md)；Batch08 本地 PASS、Batch09 本地累计离线门禁 PASS（368 passed、2 个既定 skip）。截至 2026-10-30 真实 Provider smoke 尚未运行；2026-11-03 已用 DeepSeek `deepseek-flash` 完成 3 次限额 smoke，Batch02/Batch03 也在锁定 uv 环境复跑统一门禁并通过（394 passed、2 个既定 skip），`uv run --locked python scripts/check_phase.py --phase 1 --reports docs/reports` 现为 **PASS**，G1 已验收。远端 Actions 仍为 NOT RUN；以对应 `docs/reports/` 报告为准。
