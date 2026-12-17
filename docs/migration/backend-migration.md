# Backend 多媒体 Clean-Slate 重建执行规范

日期：2026-10-30。状态：规划约定，尚未实现。保留文件路径以复用现有索引。本文区分运行时 Clean-Slate Schema 与一次性旧数据 importer：当前已知旧库仍是测试数据，不导入；仅单独指定并核实的真实快照可按 `9/F 导入。工作包、文件和命令以[主计划](../superpowers/plans/2026-10-28-harness-rebuild-batch01-16.md)为准。

权威决策：[ADR-0003](../adr/ADR-0003-business-service-boundary.md)、[ADR-0005](../adr/ADR-0005-media-identity-and-progress.md)、[ADR-0006](../adr/ADR-0006-provider-capabilities-and-storage.md)、[ADR-0007](../adr/ADR-0007-media-library-and-sync.md)、[ADR-0008](../adr/ADR-0008-identity-authentication-and-delegation.md)、[ADR-0009](../adr/ADR-0009-dual-database-and-legacy-import.md)、[ADR-0010](../adr/ADR-0010-media-plans-calendar-and-legacy-schedule-import.md)、[ADR-0012](../adr/ADR-0012-external-media-readonly-and-local-merge.md)、[Service Contract v2](../compatibility/service-contracts.md) 与 [MCP Contract v2](../compatibility/mcp-contract.md)。ADR-0004 已被取代；ADR-0012 优先于旧 ADR 中任何外部业务写入或自动拉取语义。Core 仍业务无关，但 trusted actor/subject/delegation 字段按 Contracts A.9 修订。

## 1. 范围与开发依赖

目标为 Provider-Agnostic、Media-Type-Extensible、Harness-Independent 的媒体收藏/追踪/推荐/管理 Backend。Media Catalog、Media Library、Progress、Calendar、Users/Settings、Memory 是逻辑所有权边界，可合并进程/实现模块；初版不强制微服务。

~~~text
Batch11-A（既有多媒体设计） → Batch11-A2（身份/双 DB/导入/日历契约）
Batch11-A2 ─┬─→ Batch11-B（Identity/Library/Progress/Calendar，SQLite+PostgreSQL）─┐
            └─→ Batch11-C（Catalog/Provider，SQLite+PostgreSQL）───────────────┴─→ Batch11-D（历史实现）
Batch11-D 历史报告 → Pre-E-01 → 02 → 03 → 04 → 05 → cumulative acceptance → Batch11-E
稳定 Service + AuthContext → Batch12/13（MCP 与 Harness 使用统一主体）
G1 + G2-S + Harness 安全门禁 → G2-H；E/F/A2 + G2 → Batch14 前端直接迁移新 API
~~~

B/C 不等待另一路完整验收或 Archive 导入。A 明确共享 DTO/Port 文件归属，避免互相覆盖。业务门禁尚未就绪时，各包可用相同 uv 项目环境直接运行相关 pytest/Ruff/mypy/架构检查并保留证据，不产生对 Core 或 B 全包的隐性依赖。

## 2. Clean-Slate 与所有权

当前已知旧 Anime、Collection、Calendar、Users、Settings、Memory 数据仍是测试数据，不读取、不迁入、不修改、不删除；这一限制不否定为另行指定并验证的真实生产快照提供一次性 importer。Importer 只读源库，采用短期迁移 staging/crosswalk/quarantine 与 dry-run/人工核对，成功后不留运行时旧 ID 映射，不双写、不提供 Legacy API。新系统仍从空库初始化，支持版本化 Schema Migration、备份/恢复和后续正式升级。

| Owner | 数据及生命周期 |
|---|---|
| MediaCatalogService | 内部 media_id、多来源引用、名称/别名、实体关系、类型详情与受来源策略约束的公共资料；不依赖用户收藏 |
| MediaLibraryService | owner scoped 本地收藏状态/个人评分/标签/笔记，支持无外部来源的私有媒体；不依赖 Provider 在线 |
| ProgressService | 引用内部媒体/单元的类型化观看/阅读进度；revision、单位、未知总量明确 |
| Account Connection / Snapshot / Merge | 不含凭据的账户绑定、用户主动只读 Snapshot、Preview/Selection/Confirmation、本地决策/Receipt；不向外部写入 |
| CalendarService | 内部媒体引用；外部发行/播出、用户日程、Agent 提议/已确认计划分开，外部更新不静默覆盖确认内容 |
| Users/Settings / Memory | 身份/权限/用户配置与受作用域约束的偏好/记忆分别负责；Memory 不成为公共媒体事实或本地收藏数据库 |
| Harness Runtime/Journal | 只拥有执行事实，不成为业务库 owner，也不接管 Backend Provider Registry |

公共 Catalog 默认共享；用户本地创建的媒体默认私有并检查 owner。公共缓存/快照更新不级联删除 Library、Progress、Calendar 或 Memory。外部字段过期/禁止保留时按策略移除该来源值，保留允许持有的身份引用和用户自有内容，不以缓存策略删除本地用户状态。

## 3. Batch11-A 交付与代码参考

通过 git worktree list --porcelain 实际发现旧分支 feature-harness；本轮只读参考提交 bc1cb8546873e1b59bc9cec118cd04b85e6de92d 的 API/数据源/收藏同步调用片段，不代表完整业务审计已完成。旧代码存在 Bangumi 与豆瓣相关路径；是否保留具体行为需逐接口审计，旧访问方式不作为新 Provider 的授权或稳定性证明。

已抽查旧 models/collection.py：其收藏唯一性绑定 user/source/source_id，包含个人评分、私密标记和卷/集进度；旧 subjects API 也按 source/subject_id 查询。这些用于核对行为与权限消费者，新模型按内部媒体身份、独立 Library 和类型化 Progress 重建，不复用旧键或搬迁旧行。

A 的历史设计产物仍保留；新增 A2 负责把已变化的产品决策落实到下列权威产物，而不是另建平行方案：

- docs/compatibility/business-api-inventory.md：真实接口/行为/权限/校验/错误、旧前端所需语义、直接重建/适配/暂缓处置；不记录旧数据库行迁移。
- docs/compatibility/service-contracts.md 与 service-ownership.md：Catalog/Library/Progress/Calendar/Users/Memory 的 DTO、Port、错误、ACL、事务/生命周期；相同 HTTP/MCP 语义和必要 fixtures。
- docs/compatibility/provider-matrix.md：首批/预留/需核实状态、三类能力、类型/语言、鉴权、来源、使用/缓存/持久化/署名、限流及 conformance/smoke 证据；明确 Open Library 使用范围与豆瓣默认禁用。
- docs/migration/backend-schema.md：跨数据库逻辑 Schema、SQLite/PostgreSQL 方言迁移、Identity/Session/Provider Connection、Media Plan/Calendar/Activity、Library/Progress/镜像/基线/操作表，以及一套新库版本化升级/备份恢复。运行时无旧测试数据映射；一次性 importer 的 staging 与 temporary crosswalk 单独定义。
- 在 ADR-0003/0005/0006/0007 补齐实际签名、Schema 和第 8 节的准入决策。必要过渡 API Adapter 仅改写行为、不读旧库，登记消费者、替换目标与移除条件，不强制创建空过渡层。

A 与 A2 均以文档/契约设计为主，不要求实现整套服务。A2 必须用流程图与矩阵推演身份生命周期、后台委托、系统身份、双数据库差异、Schedule 字段冲突、导入 quarantine 与恢复；原 A 的本地无来源媒体、新媒体类型、search-only Provider、第二个 Fake Connector、Work/Edition/Season 粒度、账户撤销和 unknown 写入场景继续有效。

## 4. 身份、Provider 与存储规则

内部 ID、三元组外部引用、实体关系和 Progress 以 ADR-0005 为准。不同来源确认同一实体后关联引用；同名/相似标题只产生候选，不自动合并。搜索候选先解析为内部实体再进入 Library，来源详情未允许持久化时不能无条件保存完整响应。

Provider 协议/Registry 和来源矩阵以 ADR-0006 为准：Import、Lookup（Search/Detail 分开可选）、Account Connector 可组合。Registry 通过可信显式注册/配置注入；媒体类型/语言/能力路由不在 Library 里按 Provider 名分支。请求范围、超时/次数/分页/载荷和安全错误都在契约中固定。

首批 Bangumi Archive+API、TMDB 在线 Search/Detail、Open Library 在线 Search/Detail 按最小纵向切片渐进实现。只给 Bangumi 实现首版 Account Connector。Google Books/TVmaze/AniList/IGDB/MusicBrainz 仅预留扩展；豆瓣先审计访问与使用依据，默认禁用。某首批来源未获必要条件则该验收 NOT RUN，不把全部 Provider 都视为已上线。Source Airing/Release、UserMediaPlan、CalendarEvent、ConsumptionActivity 和 ProgressRecord 按 ADR-0010 拆分；旧 Schedule 字段不能仅凭名称映射。

Bangumi 按实际核实类别导入动画/漫画及有消费者的相关实体，保留原始 entity_type/external_id 与内部粒度映射；不将全媒体都按 Bangumi Subject 建模。Archive staging/校验/索引/激活和 Live Overlay 按字段/版本/完整性合并；首次无有效版本明确未就绪，失败保留旧版本。

TMDB 和 Open Library 采用各自在线请求、缓存/持久化/署名规则，不全量镜像。来源值记录 provider、时间/版本、新鲜度与完整性；不同平台评分分别呈现。Provider 故障仅影响其结果与远端同步，本地 Library/Progress 继续可用。跨来源 partial、排序/分页/去重与不支持能力的行为在 A 固定，不以无界请求补齐。

## 5. 外部只读与用户确认的本地合并（ADR-0012）

本地 Library/Progress、只读远端 Snapshot、账户绑定及 Merge 记录分开。私有账户读取仅由用户当次发起，且每次用临时凭据验证远端稳定账户 ID。首次创建和已有本地字段变更都须进入 Preview/Selection/Trusted Confirmation；不自动覆盖，不提供无人值守私有拉取。部分或失败 Snapshot 不推断远端删除。

Bangumi Connector 仅声明账户验证和只读集合读取能力。云端业务写入能力不存在；OAuth token exchange 与语义只读搜索可使用 POST。新增只读 Connector 消费相同 Snapshot/Preview/Merge 用例，不重写 Library，也不要求 Search-only Provider 实现账户接口。

外部网络读取在本地事务外。每项本地 Merge 的效果、Decision、基线/Override、Confirmation 消费和 Receipt 在同一 Repository UoW 原子提交；本地版本变化返回 stale_preview，按同一 request key 查询未知提交结果。HTTP/Harness Tools/MCP 共享这些 Service 用例；入口确认不能替代业务 ACL 或可信确认事实。无外部写副作用，因此不建立远端 write-retry / unknown-write 操作。

## 6. 新数据库、部署与前端兼容

B 建立 SQLite 与 PostgreSQL 两个隔离真实后端的 Schema/Repository；E 验空库初始化、升级、并发、容量和备份恢复；不访问当前已知旧测试数据库。F 对另行核实的只读真实快照执行 importer dry-run/批准后导入，登记 crosswalk/quarantine 和核验结果。新 schema/备份恢复、Bangumi 快照回退、同步操作核对及 Harness owner 回滚分别演练，恢复本地备份不表示远端效果回滚。

Batch14 直接修改前端调用和 UI 数据模型以使用新 Auth/Media/Library/Progress/Plan/Calendar/Session API；删除 `POST /auth/login` 任意用户名语义及旧 Schedule 双向 DTO 依赖。外部来源三元组只用于新 Catalog 查询，业务资源始终使用内部 media_id。不得为保持旧 UI 不变建设长期 Legacy API Adapter。身份及可归属业务行由 Batch11-F 一次性导入；旧会话、Run 与 token 不导入。Batch14 对前端源码的修改是验收范围，不再要求源码不变。

新前端核心闭环直接验证新媒体/Provider/API 模型，包含 Local Single User 与 Remote Auth、用户设置、Library、Progress、Plan、Calendar、Agent Session。旧端点的废弃清单和移除版本记录在 frontend-protocol；迁移期间只允许有明确下线日期的短暂部署切换策略，不维持双套业务 API。

## 7. 测试分配与证据

| 工作包 | 必需验证 |
|---|---|
| 11-A | 契约示例推演多媒体/无来源/多引用/可选能力/新 Connector；owner、Schema、冲突和来源规则一致，设计审查留证 |
| 11-A2 | Identity/Auth 与 actor/subject/delegation 流程、Local/Remote 安全、SQLite/PostgreSQL 逻辑映射、Schedule 语义冲突表、一次性导入/恢复决策；文档链接/Contract 一致性与 `docs/reports/Batch11-A2.md` |
| 11-B | Fake Catalog + SQLite 真实文件和 PostgreSQL 真实服务：稳定用户/Session、无 Provider 的本地创建/收藏/进度、MediaPlan/Activity/Calendar 分离、ACL/委托撤销、两方言初始化/升级/Repository contract 与 SQLite 并发容量 |
| 11-C | 新 Fake Provider 只注册/适配、search-only 无 Import；多外部引用/同名不同类型/新媒体类型；禁用 Bangumi 其他来源与已有 Library 可用；来源值/时间；中文/日文/别名/模糊查询、字段合并/去重、429/超时隔离；Archive 导入更新失败；三首批来源实际证据单列 |
| 11-D（历史实现） | 只保留 `Batch11-D.md` 当时测试范围与结果；其中外部写入/自动 Pull 是历史能力，不是现行目标，按 ADR-0012 在 Pre-E 中退役 |
| Pre-E-01–05 | 只读 Bangumi 边界、Snapshot/本地 Merge、第二 Provider、SQLite/PostgreSQL Merge 合同、共享入口用例准备；五份阶段报告 + 累计验收报告；每个 Gate 通过才进入下一阶段 |
| 11-E | Pre-E 累计验收通过后再启动：HTTP 主要业务、OAuth/只读导入与 Merge 闭环、双方言空库/迁移/Repository/备份恢复、独立部署；不实现云端业务写入，不提前做完整 MCP Server |
| 11-F | 经确认只读快照的 dry-run/import、Stable source key 重放、用户/媒体关系核对、Schedule 自动/待确认/排除计数、quarantine 原因、目标双方言计数与关键查询、失败续跑/备份恢复；报告不得包含原始个人数据 |
| 12 服务端 | HTTP/MCP 同 Service/DTO/ACL；MCP 不直读 Repository；新增 Provider 不改 Core/通用工具；SDK 协议合同测试及固定版本 Claude Code 实际认证/发现/只读调用必测；Cursor/Codex 可选，NOT RUN 不阻塞且不得声称兼容 |
| 13 业务端 / G2-S | 所有开放本地与外部 MCP 写工具的授权/幂等/unknown 核对；Memory 显式写入/纠正/forget/禁用/保留及缓存更新；与 Library/公共目录隔离 |
| G2-H | MCP Adapter/Reader/Host 的审批、Journal、恢复/核对和安全投影全链路，等待 G1/G2-S/必要安全门禁 |

执行相关包定向测试，E/G2-S 汇总承诺范围，统一 review，不每包全跑 Core/浏览器。Python 使用 backend 的 uv.lock 环境，先 uv sync --locked，再验证 sys.executable，所有命令通过 uv run --locked python；pytest 仍用 .artifacts。

PASS 须有命令、退出码、实际测试统计/必要测试执行证据、源/协议/Adapter 版本与脱敏产物。失败为 FAIL，缺条件/未执行为 NOT RUN，相关完整承诺不得标通过。Fake/Mock、实际隔离 DB、公开实际包/查询、真实客户端、实际授权写入证据分开，不互相替代；离线 CI 不使用凭据或真实外部写入。

A 与旧 Batch11-A 报告保持历史记录；A2–F 各写实际 `docs/reports/Batch11-A2.md`、`Batch11-B.md`…`Batch11-F.md`，再汇总 Batch11。G2-S 独立交付不等待 Core；完整 G2 = G2-S + G2-H。当前已有代码/报告/归档与 Core 计划不改写，本轮不创建数据库、不打开旧测试库、不导入实际数据。

## 8. 尚未实现的实现选择与明确排除项

以下只列编码前需落定的技术选择。已确定的 Clean-Slate、内部 ID、三元组、方案 C、可选能力与 Core 独立性不再作为待决事项。

| 决策 | 推荐默认 | 替代及取舍 | 最迟时点 |
|---|---|---|---|
| 内部 ID 编码 | 服务端 UUID，opaque 对外 | ULID 更利于时序，但增加生成/排序约定；均不得使用 Provider ID | 11-A 完成前 |
| 业务 DB/搜索 | 双方言均为正式目标；SQLite FTS5 / PostgreSQL `tsvector` 由 Repository 封装 | 不引入独立搜索集群，除非性能实测证明需求 | 11-C/E 实测；不得重新选择只支持单一数据库 |
| 类型详情/进度存储 | 窄基础表 + 有消费者的详情表，进度为版本化 tagged union | JSON 扩展减少表数量，但需显式 Schema/索引；不建无界任意 payload | A2 已冻结逻辑边界，B/C 选物理切片并验证 |
| 跨源身份/私有关联 | 精确外部引用复用，证据/确认后关联；未确认保留候选 | 只有评测和可靠依据支持才增加自动规则；标题相似不足；合并需原子核对用户引用 | 11-A 固定首版规则 |
| 跨来源搜索分页/来源优先级 | 有界 fan-out，固定查询快照/游标与 deterministic 排序，公开 partial | 来源分组分页更简单但展示不同；禁止持续无界补抓 | 11-A 契约，11-C 测量调整 |
| 各来源缓存/字段/刷新 | 逐来源核实后配置最小保留与有界刷新，关闭未满足条件的能力 | 不用统一永久缓存；使用范围变化只影响对应来源，不删自有用户状态 | 11-A 准入核实，11-C 启用前冻结 |
| 外部账户数据 / 本地 Merge | 外部业务只读；私有读取用户主动发起；Snapshot/Preview/Selection/Confirmation/Commit/Receipt；Skip 不推进确认基线 | 无自动 Pull、Push 或 Provider-side query-operation；公共只读 POST 按端点语义允许 | ADR-0012 冻结；Pre-E Gate 01–05 |
| 首批进度策略 | episodic、completion、reading；实际消费者测试 | playback、game duration/custom 后续按需新增，不预实现全部类型功能 | 11-A 固定最小 Schema，11-B 落地 |

真实来源凭据/使用范围、实际性能和已指定真实迁移快照需在所属实现包核验；外部账户业务写字段不再属于待实现能力。若真实 PostgreSQL Merge 证据缺失，Pre-E Gate 04 为 BLOCKED，Batch11-E 不得启动。任何新通用 Core 能力诉求单独 RFC；本次 Core 语义更新仅限 Contracts A.9 中通用的 actor/subject/delegation 引用，不引入媒体或数据库字段。

## 9. 更新验收矩阵（Batch11-A2 至 Batch14）

以下均是后续实现门槛，不代表当前功能已实现。每个实现包须在其 `docs/reports/Batch*.md` 记录命令、退出码、统计、数据库/客户端版本、证据路径与 FAIL/NOT RUN；未获真实数据/Provider 条件时只对依赖项记 NOT RUN。

| 领域/批次 | 可执行验证与最小通过条件 | 证据路径 |
|---|---|---|
| 身份本地模式（11-B、14） | Local Owner 首次初始化并重启后 `user_id` 不变；重复/远程 setup 被拒；本机 Cookie 属性/Host/Origin/CSRF 检查通过；logout 后旧 Session 不再认证 | `backend/tests/backend/security/test_local_owner_auth.py`、`tools/harness-ui-e2e/tests/auth-local.spec.ts`、reports Batch11-B/14 |
| 远程身份/链接（11-B、14） | 任意 username 无法换 Session；正确 issuer+stable_subject 唯一 resolve；OAuth state/PKCE/redirect/audience 失败拒绝；解绑不删 User；最后身份解绑需恢复路径；Profile Snapshot 不覆盖本地 Profile | `backend/tests/backend/contracts/test_identity_lifecycle.py`、`security/test_oauth_identity.py`、E2E auth-remote |
| actor/owner/delegation（11-B、12、13） | 参数/Tool/MCP metadata 伪造 user/subject/delegation 均拒绝；资源 owner 从 DB 读取；不同 user 的 Library/Calendar/Memory/Journal 隔离；grant 过期/撤销后新 dispatch/resume 被拒，unknown 结果保留核对 | `backend/tests/backend/security/test_delegation_acl.py`、`backend/tests/harness/security/test_batch12_delegation.py`、Batch13 security + reports |
| 双数据库合同（11-B/E） | 同一 Repository Contract Suite 分别运行真实 SQLite 文件、真实 PostgreSQL；初始化、每版升级、唯一约束、事务回滚、JSON/全文搜索映射与分页结果一致；配置选择一个 DB，不产生第二写路径 | `backend/tests/backend/contracts/test_repository_contract.py`、`integration/test_schema_lifecycle.py`、Batch11-B/E reports |
| SQLite 并发/容量（11-B/E） | 1 writer+5 query 60 秒、2 writer+5 query 60 秒；10k/100k/1m；常用查询 P95≤300ms，10万导入期间≤1s；记录 P50/P95/P99、锁等待/错误率/事务时长与机器配置 | `backend/tests/backend/performance/` artifacts + Batch11-E report |
| PostgreSQL Migration/恢复（11-E） | 真实服务从空库及旧 schema version 升级；备份恢复后 constraints、关键计数、关联和固定查询一致 | `backend/tests/backend/integration/test_postgres_migrations.py`、`docs/reports/Batch11-E.md` |
| 数据一致性/一次性导入（11-F） | 只读 snapshot fingerprint；dry-run 可重复；verified owner/source mapping；batch 重放无重复；无孤儿关联；未知行保留 quarantine；源库 hash/只读证明不变；目标回滚/恢复可演练 | `backend/tests/backend/migration/test_legacy_import.py`、`docs/reports/Batch11-F.md`（仅脱敏计数/摘要） |
| Media / Plan / Calendar / Activity（11-B、F、14） | 四类数据独立 CRUD/owner ACL；Plan 删除不删 Event；Provider 刷新不改计划；Progress 更新不伪造 Activity；旧 schedule 的星期制/时间来源不明时进入 quarantine | `backend/tests/backend/contracts/test_calendar_media_models.py`、migration schedule fixtures、Batch11-B/F reports |
| MCP（12/13） | MCP ServiceRequestContext 与 HTTP 一致；伪造 actor/subject/delegation、跨用户 owner 和撤销身份测试被拒；授权恢复后不复用过期 grant | `backend/tests/backend/security/test_mcp_delegation.py`、MCP client evidence、Batch12/13 reports |
| 前端新 API（14） | 修改前端 API client/types/flows；Local/Remote Auth、Me/Settings、搜索、Library、Progress、Plan、Calendar、Agent Session/SSE 完成浏览器读写；所有写请求发送 Idempotency-Key；不存在 `/auth/login` 或旧 Schedule DTO 依赖 | `tools/harness-ui-e2e/tests/{auth,library,calendar,agent}.spec.ts`、frontend typecheck/build、Batch14 report |

初始 SQLite 目标来自 ADR-0009。若真实数据分布或硬件下指标不合理，Batch11-E 报告应给出可复现数据与建议值，须先修订 ADR/验收矩阵再降低门槛；不得仅凭 Mock/SQLite 内存库/PostgreSQL 替代品声称通过。

## 10. 迁移切换与回滚

Batch11-F 先准备只读源快照、目标双方言空库、目标备份、版本化 mapping 和 dry-run 审核，再分批提交。所有目标行带 importer source fingerprint/batch receipt；失败可从 batch cursor 幂等续跑。切换前发现严重错误可丢弃目标并由备份重建；切换后新 API 已产生写入时，不把旧系统视为可接收新数据的回滚目标，需维护窗口+目标备份恢复或经审核的前向修复。

Batch14 的前端开发与 staging E2E 可用合成/隔离数据先行；生产切 API Origin/路由前，若 Owner 已指定真实快照则必须有 Batch11-F 实际导入与核对 PASS，若未指定则记录 Owner 确认的无导入决定。不得双写旧 API。切换验收记录旧端点下线时间、历史数据处置、浏览器证据、监控与回滚触发条件。导入后新增用户状态不通过 Legacy API 回写；切回旧前端/旧服务不得声称数据同步。
