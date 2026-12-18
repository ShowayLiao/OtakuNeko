# OtakuNeko V2 架构与迁移计划修订报告

日期：2026-10-30；范围：设计、契约、迁移顺序与验收标准。本报告不代表业务运行代码已实现。

总体状态：**设计修订已写入权威文档；业务 Identity/Auth、双数据库 Repository、Importer、MCP 与前端迁移仍未实现或未验收。**

## 1. 审计范围与证据边界

本轮按仓库指令读取并交叉核对以下架构基线：[`ARCHITECTURE.md`](../../ARCHITECTURE.md)、[`CONTRACTS.md`](../../CONTRACTS.md)、[`ADR-0001`](../adr/ADR-0001.md)、[`MIGRATION.md`](../migration/MIGRATION.md)，以及 Backend 工作包要求的 [`ADR-0003`](../adr/ADR-0003-business-service-boundary.md)、[`ADR-0005`](../adr/ADR-0005-media-identity-and-progress.md)、[`ADR-0006`](../adr/ADR-0006-provider-capabilities-and-storage.md)、[`ADR-0007`](../adr/ADR-0007-media-library-and-sync.md)、[`backend-migration.md`](../migration/backend-migration.md) 和 [`mcp-contract.md`](../compatibility/mcp-contract.md)。同时检查了 Batch01–16 现行计划、Schema/Service/API 设计、前端调用观察、当前 `backend/src` 结构及 `docs/reports/`。

旧实现仅通过 `git worktree list --porcelain` 确认旧 worktree，并从提交 `bc1cb8546873e1b59bc9cec118cd04b85e6de92d` 只读检查相关后端与前端代码。没有启动旧应用、打开旧数据库、读取 `.env`、访问真实 Provider 或修改旧 worktree。当前可见的旧数据库按既有指令仍是测试数据；没有获得真实生产快照的指定与授权。

**实际结构结论：**当前 `backend/src` 有 Harness Core 与通用 Application 代码；尚无 `otakuneko_services`、业务 Infrastructure/Repository、业务 DB 配置与迁移、Identity/Auth 运行实现或一次性 importer。旧前端仍调用旧登录/API 形态。因此本文和新增 ADR 是设计，不是这些能力的实现证据。

## 2. 当前实现与验收状态

以下状态取自现存报告和当前源码审计；本轮没有重新运行 Python 门禁，也不把计划中的功能记为完成。

| 能力 | 当前证据与状态 | 本轮判断 |
|---|---|---|
| Harness Batch01 | [`Batch01.md`](Batch01.md)：实现完成，本地离线门禁 PASS；报告记锁定依赖同步/远端 CI 未验证 | 已实现；验证范围以报告为准 |
| Harness Batch02–03 | [`Batch02.md`](Batch02.md)、[`Batch03.md`](Batch03.md)：核心实现与功能/合同/安全/架构回归完成，统一门禁 FAIL（Ruff/锁定依赖环境问题；构建/隔离安装未完成） | 已实现但整体门禁未通过；本轮未重跑 |
| Harness Batch04–08 | 各自报告记录本地统一离线门禁 PASS | 已实现并有本地门禁证据；远端 CI/真实外部服务不由此推定 |
| Harness Batch09 | [`Batch09.md`](Batch09.md)：365 passed、2 个既定 skip，锁定离线门禁 PASS | 适配器实现并通过离线验收；真实 Provider smoke 为 NOT RUN |
| Harness Batch10 | 计划账本为 NOT STARTED | 未实现/未验收 |
| Batch11-A | [`Batch11-A.md`](Batch11-A.md)：PASS 仅限设计/契约准入；报告明示 Service/HTTP/MCP/数据库未实现，运行测试 NOT RUN | 保留为历史证据，不改写其当时结论 |
| Batch11-A2 与业务 B–F | 本轮新增/修订 ADR、Contract、Schema、Service 和计划文件；[`Batch11-A2.md`](Batch11-A2.md) 记录设计/契约审查与文档检查 | A2 仅设计/契约 PASS；业务实现、双方言 DB、Importer 与其他运行验收均 NOT RUN |
| Batch12–13 | 计划与 MCP 契约存在；业务 Server、统一身份授权、Memory 集成和 Harness Tool 接入尚无实现 | 未实现/未验收 |
| Batch14–16 | 前端现状仍为旧 API 调用；新 API E2E、切换、回滚未执行 | 未实现/未验收 |

## 3. 设计冲突矩阵

| 当前设计或实现 | 目标设计 | 冲突类型 | 影响范围 | 修订位置 | 处理阶段 | 验收方式 |
|---|---|---|---|---|---|---|
| 旧后端以用户名建立/取得用户；旧前端持有旧 Bearer token。新 Backend 仅有媒体/业务设计草案，没有权威用户运行服务 | 唯一 Identity/User Service 和稳定本地 UUID `user_id`；认证由 Application/Auth 完成 | 安全冲突、运行能力缺失 | User、API、Session、所有用户资源 | ADR-0008；`CONTRACTS.md` A.3/A.9；`service-contracts.md` §14–15；`backend-schema.md` §12 | 11-A2、11-B、14 | Local Owner 稳定；远程任意用户名不能登录；Session 撤销/身份生命周期合同测试 |
| Local Single User 无密码体验没有受保护初始化、Cookie、Host/Origin/CSRF 与代理边界 | 本机一次性 Owner setup；服务端 opaque Session；默认 loopback；远程模式仅信任配置的 IdP/OAuth | 约束缺失 | Browser、Auth、部署入口 | ADR-0008；`service-contracts.md` §14；Batch14 E2E 验收 | 11-A2、11-B、14 | 重启身份稳定；重复/远程 setup 拒绝；Cookie/Origin/CSRF/logout 测试 |
| Bangumi 用户 ID/资料容易与本地 User、登录关系、数据源授权混为一体 | `ExternalIdentity`、`ProviderConnection`、`UserProfile`、`ProviderProfileSnapshot` 分离；稳定 `(issuer, stable_subject)` 唯一 | 语义缺失 | 身份表、凭据、账户同步、资料覆盖、解绑 | ADR-0008；`backend-schema.md` §12.2；`service-contracts.md` §9/§14；`mcp-contract.md` | 11-A2、11-B、11-D、12、14 | OAuth 身份不按昵称合并；连接解绑不删用户资源；外部快照不覆盖本地修改 |
| Core 可信上下文以 actor `principal_id` 为主，缺少授权数据主体与持久委托关系的统一语义；MCP/后台任务易混淆 actor 和 owner | `principal_id/kind` 为 actor，`authorization_subject_ref` 为被授权数据主体，`delegation_ref` 为已校验授权；Core 只消费 opaque 引用 | 契约缺失/潜在越权 | Run、Session、Approval、ToolInvocation、Memory、Journal、HTTP/MCP/后台任务 | `CONTRACTS.md` A.3/A.9；`ARCHITECTURE.md`；ADR-0008；`service-contracts.md` §1/§14–15 | 11-A2、11-B、12、13 | 伪造字段拒绝；ACL 从资源 Owner 行核验；不同用户 Memory/Journal 隔离；grant 撤销后不派发新副作用 |
| `backend-schema.md` 将 SQLite 写为唯一正式 DB、PostgreSQL 为未来替换；既有业务 Repository/Migration 尚未实现 | SQLite/PostgreSQL 都是正式支持；运行实例单选，不双写；各自 Schema/Migration/Repository 与真实 DB Contract Suite | 直接冲突/实现缺失 | Service Port、Repository、Schema、搜索、事务、部署、备份恢复 | ADR-0009；`backend-schema.md` §1/§12；`service-ownership.md` §3/§6/§9；`backend-migration.md` §8–10 | 11-A2、11-B、11-C、11-E、15–16 | 真实 SQLite 文件与 PostgreSQL 服务跑同一合同；迁移/并发/容量/备份恢复有机器与数据证据 |
| 旧迁移规范将全部旧数据排除；当前旧 DB 是测试数据，不能当成迁移源 | 保持当前测试 DB 不动；为未来 Owner 单独指定、核实、授权的真实快照提供一次性只读 importer，不形成运行时 crosswalk/双写 | 目标与边界需区分 | 数据源、身份/媒体映射、暂存、恢复、切换 | ADR-0009；`backend-schema.md` §12；`backend-migration.md` §9–10；`MIGRATION.md`；Batch11-F | 11-A2、11-F、14–16 | 源 fingerprint/hash 不变；dry-run 重放稳定；owner/media/关系无丢失；未知行 quarantine；续跑及恢复演练 |
| 旧 Schedule 混合来源播出和用户安排；Model 星期为 1–7、Schema 为 0–6，前端按 Monday=0 解释 `watch_day`，旧代码还重复写入字段；`duration` 无可靠统一语义 | 分开 `SourceAiring/Release`、`UserMediaPlan`、`CalendarEvent`、`ConsumptionActivity` 与 `ProgressRecord`；无行级证据不猜 | 直接语义冲突/历史数据待核 | Catalog、日历、导入、前端 DTO | ADR-0010；`backend-schema.md`；`service-contracts.md` §5–6/§13；`business-api-inventory.md` §3/§5 | 11-A2、11-B、11-F、14 | 独立 CRUD/ACL；Plan 与 Event 生命周期分离；来源更新不改计划；歧义样本进 quarantine，不伪造 Activity |
| 既有设计要求旧前端源码不变或服务端长期提供旧 DTO 投影；当前前端确实依赖旧登录/收藏/日程/SSE 格式 | 新后端契约稳定后 Batch14 改 API client、TypeScript 模型和 UI flow；cutover release 下线旧路由，无长期 Legacy Adapter | 直接冲突 | 前端 Auth、Media、Calendar、Agent SSE、部署切换 | 主计划 Batch14；`MIGRATION.md`；`business-api-inventory.md` §5；`service-contracts.md` §10/§14 | 11-E、12–13、14–16 | Playwright 验 Local/Remote Auth、Me/Settings、Library/Progress/Plan/Calendar/Agent；新写入都带 Idempotency-Key；确认无旧 DTO 依赖 |
| 旧 Batch 顺序未把统一身份、双方言和导入语义设为用户业务功能的前置门；某些设计项易被误读为实现完成 | A2 冻结新边界，B/C 在 A2 后并行，D 依赖其所需能力，E 汇总部署，F 为独立 importer；12/13 复用身份；14 直接迁移前端 | 依赖缺失/状态易混淆 | Batch11–16 与报告 | `AGENTS.md`；主计划 §1–6/Batch11–14；`MIGRATION.md`；`backend-migration.md` | A2–16 | 各工作包独立报告，命令/退出码/证据齐全；报告区分 PASS、FAIL、NOT RUN；不因计划或 ADR 存在推断实现完成 |

## 4. 新架构关系

- **Identity/Auth 与 Harness：** Application/Auth 验证本地 Session 或 Remote IdP，生成 `AuthenticatedPrincipal`；业务入口派生 `ServiceRequestContext`，Harness Application 派生 `ExecutionContext`。Core 不实现登录、不导入业务身份服务，匿名 Run 禁止。数据 Owner 仍由 Business Service 从资源行读取并复验。完整字段和序列图见 [ADR-0008](../adr/ADR-0008-identity-authentication-and-delegation.md) 与 [CONTRACTS A.9](../../CONTRACTS.md#a9-batch11-身份主体与委托执行)。
- **Bangumi 与本地 User：** 登录身份只以已验证的 issuer/stable subject 关联本地 UUID；Provider Connection 单独持有同步授权和凭据引用。外部资料快照不覆盖用户主动维护的本地资料；解绑不级联删除本地业务事实。
- **SQLite 与 PostgreSQL：** 均为正式业务后端，部署通过 `OTAKUNEKO_DB_BACKEND` 选择其一；没有自动迁移、同时双写或方言泄漏。两套迁移与 Repository 映射实现同一逻辑 Contract。Harness Journal 的 SQLite 决策独立。
- **Business Service 与 Repository：** Service 拥有业务规则、ACL、DTO 和 Unit-of-Work 边界；Repository Port 由 Infrastructure 实现。HTTP/MCP 共用 Service；业务 Service 不导入 Harness Core。Importer 是离线迁移入口，不是运行时 API。
- **前端与 API：** 前端通过新的 HTTP/SSE Application API 使用统一 Auth、Media、Library、Progress、Plan、Calendar 和 Agent Session；不让旧字段反向定义 Domain Model。前端可在契约稳定后用合成数据开发；生产切换前必须完成指定快照导入核验，或记录 Owner 确认的无导入决定。

数据关系与登录/委托时序见 [ADR-0008 的 ER/Sequence 图](../adr/ADR-0008-identity-authentication-and-delegation.md#5-数据模型与流程)；媒体计划、日历与 Schedule 迁移语义见 [ADR-0010](../adr/ADR-0010-media-plans-calendar-and-legacy-schedule-import.md)。

## 5. 修订文件

| 内容 | 文件 |
|---|---|
| 统一身份、信任上下文与 Core 边界 | [`ADR-0008`](../adr/ADR-0008-identity-authentication-and-delegation.md)、[`CONTRACTS.md`](../../CONTRACTS.md)、[`ARCHITECTURE.md`](../../ARCHITECTURE.md) |
| 双数据库、Migration、Importer、性能/恢复目标 | [`ADR-0009`](../adr/ADR-0009-dual-database-and-legacy-import.md)、[`backend-schema.md`](../migration/backend-schema.md)、[`backend-migration.md`](../migration/backend-migration.md) |
| 计划/日历/活动领域边界 | [`ADR-0010`](../adr/ADR-0010-media-plans-calendar-and-legacy-schedule-import.md)、[`service-contracts.md`](../compatibility/service-contracts.md) |
| Service/Infrastructure、MCP 与旧 API 行为审计 | [`service-ownership.md`](../compatibility/service-ownership.md)、[`mcp-contract.md`](../compatibility/mcp-contract.md)、[`business-api-inventory.md`](../compatibility/business-api-inventory.md) |
| Batch 依赖、前端迁移、仓库执行边界 | [`AGENTS.md`](../../AGENTS.md)、[Batch01–16 主计划](../superpowers/plans/2026-10-28-harness-rebuild-batch01-16.md)、[Harness 设计说明](../superpowers/specs/2026-10-28-harness-core-design.md)、[`MIGRATION.md`](../migration/MIGRATION.md) |

历史 [`Batch11-A.md`](Batch11-A.md) 没有改写。其 SQLite-only 与“完全不迁移”的结论只代表当时设计，不覆盖本次 Accepted ADR；Batch11-A2 与后续实现必须按新契约执行，并各自记录真实结果。

## 6. 修订后的 Batch 执行表

| Batch | 前置依赖 | 实施范围与完成标准 | 当前状态 |
|---|---|---|---|
| 01–09 | 各自历史前置 | 业务无关 Harness；按历史报告执行，不重做已通过工作 | 01、04–09 报告有本地 PASS；02–03 实现完成但统一门禁报告为 FAIL；09 真实 Provider smoke NOT RUN |
| 10 | 09 | 通用 Host/CLI、安全观测、Eval 与 G1 | NOT STARTED |
| 11-A | 现有四份基线与媒体 ADR | 多媒体身份/Provider/Library/Progress 契约；仅历史设计门禁，不代表业务运行实现 | 历史报告为设计 PASS；B–F 未据此完成 |
| 11-A2 | A + 四份架构基线 + ADR-0003/5/6/7 | 冻结 Identity/Auth/actor-subject-delegation、双数据库、数据导入与日历边界；检查契约和文档相互一致 | PASS（设计/契约审查）；代码未实现，运行门禁 NOT RUN |
| 11-B | A2 PASS；Fake Catalog | Identity/Session、Library/Progress/Plan/Activity/Calendar 与双方言 Repository；真实 SQLite 文件和 PostgreSQL 合同测试 | NOT STARTED |
| 11-C | A2 PASS；不等待 B 全包 | Catalog、来源身份/能力路由与双方言实现；真实来源按策略另行 smoke | NOT STARTED |
| 11-D | B/C 所需能力与 AuthContext | Provider Connection、镜像/冲突、授权字段白名单与选择性同步；远端未知结果核对 | NOT STARTED |
| 11-E | B–D 必需证据 | 双方言 HTTP、Migration/备份恢复、SQLite 性能与独立部署验收 | NOT STARTED |
| 11-F | A2 + B/C/E；真实执行另需 Owner 指定并授权快照 | 只读 snapshot、dry-run、stable mapping、分批幂等导入、quarantine、计数/关系核对与恢复 | 未指定真实快照；NOT RUN |
| 12 | A2 后稳定 ServiceContext；Harness 集成另需 G1 | HTTP/MCP 共用 Identity/Service/ACL；标准客户端协议与真实客户端分别验收 | NOT STARTED |
| 13 | A2；G2-S 不等待 G1；G2-H 等待 G1/G2-S | 业务写工具授权/幂等/unknown 核对与 Memory 生命周期；Harness Tool 复用同一身份，不自建登录 | NOT STARTED |
| 14 | A2/E 与 12/13 新 API 契约；Agent 全链等待 G1+G2 | 前端直接迁移 Auth/Media/Calendar/HTTP/SSE；合成数据开发可先行，生产切换需 F PASS 或 Owner 明确无导入 | NOT STARTED；旧前端仍调用旧 API |
| 15 | 14 | 部署、Run owner、canary、双数据库配置与回滚演练 | NOT STARTED |
| 16 | 15 | G3、完整验收矩阵、备份恢复、数据处置与交接 | NOT STARTED |

各项逐命令验收条件、测试路径及证据文件统一列在 [`backend-migration.md` §9](../migration/backend-migration.md#9-更新验收矩阵batch11-a2-至-batch14)，包括 Local/Remote 身份、OAuth 绑定、资料覆盖、actor/owner/delegation、真实 SQLite/PostgreSQL、并发容量/恢复、一次性导入、日历语义、MCP 和 Playwright 前端闭环。性能目标是待测门槛，不是既有结果。

## 7. 未解决事项与下一步

1. **真实历史快照尚未指定。** 影响 Batch11-F 和任何声称旧业务数据已迁移的发布。建议 Owner 先确认数据来源、版本、授权、备份与 owner 映射；此前不读取当前测试数据库。若最终无快照，记录明确的不导入决定。
2. **旧 Schedule 的行级历史语义未知。** 星期编号、时区、`watch_type` 的用户意图与 `duration` 不能仅靠字段名决定。Batch11-F 必须用版本化规则与样本证据核实；不确定行保持 quarantine，不把进度快照伪造成消费历史。
3. **双数据库性能目标尚未测量。** 1/2 writer、查询延迟和数据规模是 ADR-0009 的初始验收目标；Batch11-E 要记录实测数据与环境，不能提前声称通过。

**建议下一步：** 按计划启动 Batch11-B 与 Batch11-C。A2 设计/契约准入已通过，不需等待 G1；业务运行验收仍须由各自实现报告证明。生产数据导入须等 Owner 指定快照；Batch14 前端开发可在新 API 契约稳定后用合成/隔离数据推进。

## 8. 本轮验证范围

本轮是文档/计划修订，没有修改业务运行代码，也没有执行 Python 测试、Ruff、mypy 或构建。A2 文档检查结果与未运行的代码门禁详见 [`Batch11-A2.md`](Batch11-A2.md)。
