# Backend 工作包执行补充

- 执行 Batch11–13 前，额外读取 `docs/adr/ADR-0003-business-service-boundary.md`、`ADR-0005-media-identity-and-progress.md`、`ADR-0006-provider-capabilities-and-storage.md`、`ADR-0007-media-library-and-sync.md`、`ADR-0008-identity-authentication-and-delegation.md`、`ADR-0009-dual-database-and-legacy-import.md`、`ADR-0010-media-plans-calendar-and-legacy-schedule-import.md`（均在 docs/adr/）、`docs/migration/backend-migration.md` 与 MCP 契约。ADR-0004 已被取代，不再执行其 Anime-only 要求。
- Batch11-A 是既有多媒体设计记录；Batch11-A2 冻结统一身份/委托、SQLite 与 PostgreSQL 双支持、一次性导入及 Media Plan/Calendar 契约后，B/C 方可开始依赖这些部分的实现。B/C 的无依赖工作仍可并行；D 消费已实现业务能力，E 汇总独立部署，F 实施一次性 importer。不得将设计报告当作实现 PASS。
- 内部 media_id 独立于来源，外部三元组唯一；未确认跨源身份不自动合并，同标题不构成相同作品。Library 支持无来源本地记录，Progress 类型/单位明确，不假设所有媒体都有 Episode。Provider Registry 属 Backend，Import/Lookup/Account 能力可选，来源策略分别核实。
- 方案 C 保持本地状态、外部镜像与选择性同步分离，字段冲突默认待确认，远端删除/失败不删除本地状态。外部写入须用户授权、业务 ACL/幂等/unknown 核对，经 Harness 的路径还需原执行控制。目录/Memory/Library 不混用，全局导入不作普通 Agent 写工具。
- 当前已知旧 worktree/数据库继续视为测试数据：不读取、不导入、不修改、不删除。另保留针对项目 Owner 单独指定并核实的真实旧数据快照的一次性只读 importer；临时 crosswalk/quarantine 仅限受限迁移 staging，不进入运行时业务 Schema，不双写、不提供长期 Legacy API。没有数据来源与操作授权证据时不得执行实际导入。
- SQLite 与 PostgreSQL 均为正式业务数据库目标，运行实例显式选择一个，不双写；各自维护迁移序列并运行真实 DB Contract/集成验证。Harness Journal 当前数据库决策独立，不随业务双支持自动改变。HTTP/MCP 共用 Service，新增来源/类型不修改 Core Contract/Runtime/Loop。
- Backend 开发及 G2-S 不等待 G1；G2-H 等待 G1/G2-S 与对应 Harness 安全门禁。按工作包运行相关检查，独立业务门禁不导入 Core，保留 uv 与 .artifacts 规则。`check_backend.py` 等新入口须在计划指定包实现，不能假定本文已提供可用脚本。
- Batch11-A2–F 各自记录实际报告，由 Batch11 汇总；Batch01–08 报告、归档计划与真实完成状态不得因规划修订改写。Batch14 直接迁移前端到新 API，不建设长期旧 API 兼容适配器。

