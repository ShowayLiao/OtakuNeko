# OtakuNeko Media Business Backend 架构审计与 MCP 演进设计

日期：2026-11-04（Asia/Shanghai）

范围：截至 Batch11-D 的当前工作区；审计、设计差异分析与迁移计划。
结论：**保留现有总体分层；当前实现尚不满足外部只读、可信账户绑定和用户控制本地合并的目标。相关能力应整改后再开放。**

本报告与配套探针不修改生产源码、既有测试、正式 ADR、数据库迁移或历史批次报告；未提交 Git。验证只使用新建合成 SQLite 数据和 HTTP MockTransport，未访问旧工作区/旧数据库、真实用户账户、收费模型或真实 Provider 业务接口。

## 1. Executive Summary

已有架构值得保留：本地 UUID 用户与媒体、三元组外部引用、独立 Library/类型化 Progress/Plan/Calendar/Activity、共享 Service ACL 与业务幂等、双方言 Infrastructure、静态 Provider Registry。独立 MCP Adapter 可以复用这些服务，无须重写 Core 或把每个来源拆成微服务。

但 Batch11-D 的“门禁范围 PASS”不代表本次目标通过：

- **存在真实云端写代码链**：可信配置启用 Bangumi 后，进程内调用者可以从 push_fields 走到 HTTP PATCH。默认关闭与尚无 HTTP/MCP handler，均不能代替可信出站只读约束。
- **绑定只验证初次凭据**：导入不复验当次 token 与已绑定账户一致；初次验证端点也与官方当前 token 身份端点不一致。
- **本地合并有可复现缺陷**：跨媒体键碰撞、业务值/基线分事务、旧计划覆盖新编辑、冲突 ID 失真、remote 解决只改状态、Keep Local 后重新开冲突、已有条目被初始进度导入。
- **秘密保护存在出口**：Connector 原始异常可进入 SQL 操作结果和返回 DTO；已用假密钥 canary 复现，不表示发生过真实密钥泄漏。
- **OAuth、HTTP、MCP 与真实平台验收缺项**：未实现能力不应描述为已经运行的漏洞，也不能描述为已通过。

本轮现有业务门禁 exit 0：**78 passed / 3 PostgreSQL skipped / 1 warning**；Ruff、格式、mypy、业务 wheel 通过。Core 依赖检查另有 **3 passed**。探针确认 10 组观察，其中 R9 是 Provider 可替换性的正面证据；探针退出 0 表示观察被确认，**不表示目标符合性通过**。真实 PostgreSQL 本轮 NOT RUN，不继承历史测试作为本轮 PASS。

### 1.1 规范与证据范围

四份强制基线均真实存在、可读取；相关业务 ADR 与契约亦已读取：

| 规范路径 | 本次适用条款 |
|---|---|
| ARCHITECTURE.md §三、四、Backend 边界 | Service 拥有业务事实与 ACL；Core 不导入业务/Transport；秘密不进默认输出 |
| CONTRACTS.md §1.4–1.6、§6、A.6–A.9 | 执行控制、幂等/unknown、审批不授予权限、actor/subject/delegation、语义变化先修合同 |
| docs/adr/ADR-0001.md D02/D07/D08/D13/D15 | 依赖向内、可信授权、秘密投影、业务 CRUD 独立 |
| docs/migration/MIGRATION.md | 当前 Batch01–16 入口、G2-S/G2-H 分开、批次事实以 reports 为准 |
| docs/adr/ADR-0003-business-service-boundary.md、ADR-0005 至 ADR-0010 | Service/Repository、媒体身份、Provider、Library/镜像、统一身份、双 DB、Plan/Event/Activity |
| docs/adr/ADR-0011-frontend-held-credentials-byok.md | 已接受 per-request BYOK；不保存用户 Provider token、不回退共享 key |
| docs/compatibility/service-contracts.md、service-ownership.md、mcp-contract.md | DTO/错误、事务、同步、身份、薄 Adapter、独立批准 |
| docs/migration/backend-migration.md、backend-schema.md | 双方言、独立部署、迁移不可改写、旧测试数据禁止读取 |
| docs/superpowers/plans/2026-10-28-harness-rebuild-batch01-16.md | Batch11-D/E、12/13 的依赖和验收；本轮不执行新 Batch |

审计对象是当前大量已修改/未跟踪文件的工作区；HEAD 为 5e765d7f57e15a02683ae5d8c1c4e14bf445b090，**不是只审该提交**。B/C/D 报告和 harness-core-review-batch11d.md 仅作历史背景与复核清单。本轮没有重新读取 legacy 源码，不将旧报告中的描述冒充独立核实。

证据标记：Confirmed＝当前源码与合成运行一致；Static＝源码/官方合同确认但未实际调用平台；Gap＝目标能力尚未实现；NOT RUN＝本轮未运行。未发现证据支持的 P0。所有整改建议均待实施，不表示已修复。下文源码引用给出仓库相对路径与行号；省略目录的关联模块均可由同节完整路径定位。

## 2. Current Architecture Map

实线表示现有实现，虚线表示计划入口。

~~~mermaid
flowchart TB
    HTTP["HTTP / Frontend（Batch11-E，未实现）"] -.-> Services
    MCP["MCP Server（Batch12，未实现）"] -.-> Services
    Harness["Harness Core"] -.-> HA["Core 外 MCP Adapter（计划）"]
    HA -.-> MCP
    Internal["进程内调用者 / 离线测试"] --> Composition["build_services"]
    Composition --> Identity["Identity / Users / Settings"]
    Composition --> Services["Catalog / Library / Progress / Plan / Calendar / AccountSync"]
    Services --> Domain["业务 DTO / 共享 ACL / 本地幂等"]
    Services --> Repos["RepositorySet → CatalogRepository / BusinessRepositories"]
    Services --> SyncStore["AccountSyncStore → AccountSyncRepository"]
    SyncStore --> Repos
    Repos --> DB["SqliteDatabase 或 PostgresDatabase"]
    Services --> Registry["ProviderRegistry：Lookup / Import"]
    Registry --> BGM["Bangumi Lookup / Archive"]
    Registry --> Others["TMDB / OpenLibrary Lookup"]
    Composition --> Connector["单独装配 BangumiAccountConnector"]
    Services --> Connector
    BGM --> Client["JsonHttpClient"]
    Others --> Client
    Connector --> Client
    Client --> Remote["外部 Provider；当前账户 Connector 有 PATCH"]
~~~

关键调用链：

- 组合与单数据库选择：backend/src/otakuneko_backend/composition.py:44–101。
- 本地 Session → 可信上下文：backend/src/otakuneko_services/identity.py:181–237；每次 ACL/委托复验：backend/src/otakuneko_services/context.py:20–70。
- Catalog：backend/src/otakuneko_services/catalog.py:628–680，网络请求在事务外，之后 Repository 保存。
- AccountSync：backend/src/otakuneko_services/account_sync.py:759–829，调用 Library/Progress 的公开方法，各自提交后再写 baseline。
- ProviderRegistration 有 account_connector 槽，但 AccountSync 使用另一份字典；组合根按 Bangumi 单独接线：backend/src/otakuneko_services/provider_contracts.py:207–235、backend/src/otakuneko_backend/composition.py:76–83。
- 当前业务入口只有配置/组合等文件，没有已实现的 HTTP/MCP handler；未发现当前 Harness 工具接通该业务同步链。因此不能声称已有部署中的远程攻击入口。

## 3. Ownership Matrix

| 数据 | 权威来源 | 可读者 | 可写者 | 当前事务边界 / 目标要求 |
|---|---|---|---|---|
| Local User / Session | IdentityService、本地 UUID、登录身份映射、Session digest | 已认证用户/授权管理用例 | IdentityService | 本地用户/身份/Session 事务；Bangumi ID 不作主键 |
| Subject / Media | 本地 Catalog 身份；各来源拥有各自观测事实 | 公共查询；私有记录仅 owner/有效委托 | Catalog 维护；私有本地媒体当前由 LibraryService 创建 | 内部 UUID、外部三元组唯一；跨源关联需确认；实现位置与文档需对齐 |
| Collection / Library | 用户本地状态 | owner/有效委托 | LibraryService；受控导入/合并消费者 | 普通写的行/标签/幂等同事务；同步 baseline 当前另事务 |
| Progress | ProgressService，kind/unit/revision 明确 | owner/有效委托 | ProgressService | 行/单元状态/幂等同事务；合并需纳入决定/基线 |
| Plan / Calendar / Activity | 用户意图、确认事件、已发生活动分别独立 | owner/有效委托 | 对应 Service | 不由来源刷新或 Progress 更新自动合成；Plan 删除不删事件 |
| Remote Snapshot / Mirror | Provider 最近观测，不是本地收藏权威 | binding owner/有效委托 | 只读观测落库用例 | 当前独立 upsert；目标增加可绑定 snapshot 版本/摘要/完整性 |
| Account Binding | owner 的连接选择 + Provider 可信身份 | binding owner/有效委托 | register/revoke 用例 | 只存元数据；每次私有读取复验凭据账户，不保存 token |
| Merge Decision | 用户对具体预览/字段/版本的确认 | owner/授权审计 | 可信确认入口 + Merge Service | 当前 resolution_json 不证明效果完成；目标与效果/receipt 原子提交 |
| Provider token / App Secret | 客户端凭据 / 独立可信应用配置 | 受限认证/Connector | 客户端/运维配置 | 用户 token 不进 SQL/模型/Journal；App Secret 不作用户凭据回退 |
| Journal / Memory | Runtime 执行事实 / Memory 长期知识 | 各自授权消费者 | 各自 owner | 不成为业务权威，不替业务确认/ACL |

依据：backend/migrations/sqlite/0001_business_core.sql:17–35,97–172,188–255；0002_catalog.sql:21–31；0003_account_sync.sql。PostgreSQL 有对应迁移。

绑定唯一索引按 tenant/owner/provider/external_account 隔离；同一外部账号在不同本地 owner 下的绑定不等于共享授权。若产品禁止多用户绑定同一外部账号，应另修业务唯一性合同，不能取消 owner ACL。

## 4. Bangumi Authentication Review

### 4.1 当前链路

| 环节 | 实际状态 |
|---|---|
| 本地认证 | 本地 User/Session digest、受信上下文、Service Session/owner/grant 复验已实现 |
| Bangumi OAuth authorize/callback/exchange | **尚未实现**；D 已移除原 Authorizer，现由调用者直接传 transient token |
| state/CSRF/redirect/code 一次性与过期 | 浏览器流程缺项；不能编造已有 callback 漏洞，E 实现前需验收 |
| token → 外部身份 | register_binding 调 verify_credential；请求 /v0/users/-，并允许 id 或 username 回退 |
| 账户绑定 | owner 来自可信上下文；保存元数据，credential_ref=NULL |
| 每次私有读取/导入 | 本地 owner/status 和非空凭据检查存在；**不复验当次账户一致性**，R1 已确认 |
| 过期/撤销 | 缺凭据拒绝，HTTP 401/403 归一 unauthorized；binding active 不证明 token 当前有效/同账户 |
| 云端只读 | **不符合**，有 push_patch，R2 捕获实际构造的 PATCH |
| 网络/错误 | 默认 client 未启用重定向；注入 client 策略未冻结；通用异常有 SQL/DTO 泄漏出口 |
| 真实认证/API | 本轮 NOT RUN；官方文档核对不等于平台 smoke |

未发现收集 Bangumi 密码、代理密码表单或 Cookie 模拟登录。IdentityService.login_with_username 明确拒绝，不是可用的密码登录路径。credential_ref 空列是历史结构，不应仅因列存在就声称 SQL 保存了 token；真实风险是自由异常文本等其他出口。

### 4.2 官方资料核对

核对日期为 2026-11-04：

- 官方说明为 authorization code 流程；授权、交换、状态查询位于 bgm.tv 的 oauth/authorize、oauth/access_token、oauth/token_status。文档称 code 有效期 60 秒，scope 尚未实现，未列出 PKCE。**未列出不证明绝不支持，但不能声称项目已具备支持证据。** [官方 OAuth 说明](https://raw.githubusercontent.com/bangumi/api/master/docs-raw/How-to-Auth.md)
- 官方明确 GET /v0/me 返回当前 token 对应身份；/v0/users/{username} 是指定用户查询。当前 /v0/users/- 不能作为已核实的 token 身份证明。POST /v0/search/subjects 是搜索，不能靠禁用所有 POST 实现只读。[官方 OpenAPI](https://raw.githubusercontent.com/bangumi/api/master/open-api/v0.yaml)
- Connector 静态 descriptor 的 read:collection/write:collection 不是实际 OAuth 授权结果，也不证明 token 只有读取权限。

### 4.3 目标认证方案（待正式纳入）

先认证本地 Session，再开启专门的 Bangumi 数据连接授权：高熵一次性 state 绑定本地 Session、用途、固定回调和短时效；缺失、重放、过期、Session/回调不一致均拒绝。只跳官方页面；受信后端使用可信配置中的 Client ID/App Secret 交换 code，Secret 不进入前端、模型、URL、日志。App Secret 的应用配置边界须在 ADR-0011 后续修订中明确。

code 只在本次请求使用；通过 /v0/me 的稳定 id 绑定当前本地 owner，必要时读取 token_status 的安全投影。禁止 username 回退、原始含 token 响应落库。每次受保护读取重新验证 token 的稳定账户与 binding 一致；不一致/401/403/不可验证均拒绝，不降级成另一账户的公开查询。

沿用 BYOK：用户 token 仅客户端受控会话持有，经 TLS 已认证请求传入，后端单次请求消费；无 Secret Store。交换所得 token 若交还客户端，只经受保护响应，不放 URL/redirect fragment，不自动长期保存 refresh token。重启或丢失凭据重新授权，不后台续跑。短期 state 元数据可放内存，重启失效；不保存 code/token。

ADR-0008 通用 Remote 登录 PKCE 要求不能静默放宽。Bangumi 能力依据不足时，用满足要求的本地/其他远程登录渠道，Bangumi 仅作数据连接；必要例外先写 ADR。Bangumi token 不能直接成为本地 Session 或 MCP Access Token。

## 5. Provider Boundary Review

**符合且保留**：Descriptor/Registry 的类型、粒度、能力、存储策略与默认禁用；声明无实现时拒绝；search-only 不要求 importer；Catalog 消费统一 ProviderEntity；Library 不按 Bangumi ID 建主键或直调 Bangumi。Lookup/Archive 解析位于 Adapter，公共目录维护与用户账户导入分开。

本轮 R9 使用独立 audit-readonly ID、book/work、Search/Detail，完成候选查询和 UUID 保存，不改 Core/Schema。尚未证明完整“导入预览→用户确认→保存”，因为专门 Preview 用例缺失。

| 新来源类型 | 实际修改范围 |
|---|---|
| 公共 Search/Detail | 新 Adapter/registration/conformance；backend/src/otakuneko_infrastructure/provider_registry.py:116–126 加可信 factory/config。Registry 本身无需改 |
| 应用组合 | build_services 当前不接受自定义注册列表，可一次性开放现有组合入口注入或增加静态接线，不要求零行改动 |
| 本地身份保存 | 复用 ensure_external_entity、Repository、三元组约束；当前要求 catalog.maintain |
| 普通用户候选→收藏 | 需窄用例解析候选并保存必要身份；不能为收藏授予全局 catalog.maintain |
| 账户读取 | 可选身份验证/只读分页/规范化；无此能力明确 unsupported |
| 导入预览 | 新通用 Snapshot/Preview/Selection，不能把 create_missing=true 当预览 |
| 无须修改 | Core/Runtime/Loop、通用 User/Library Provider 分支；仅增加来源无需重建 Schema |

账户边界尚需调整：Registry 的 account_connector 槽未统一消费，AccountSync 用独立字典且组合根硬编码 Bangumi；AccountConnectorPort 强制 push/query，readonly 来源也得实现写接口。通用 backend/src/otakuneko_services/account_sync.py 仍有 Bangumi 数字状态表和固定 episode/volume→EpisodicProgress 规则。Source Adapter 应输出规范状态和类型/单位，共享领域只验证本地规则。无需另建动态插件系统或每来源一套 User/ACL。

豆瓣保持未核实/默认关闭。TMDB/OpenLibrary 的真实准入与来源条款按既有矩阵处理；本轮未重新认证其使用许可，不因用户列作未来来源而引入非官方登录/抓取。

## 6. Storage & Repository Review

**已符合**：UUID 本地身份；三元组外部引用；Library owner/media 唯一；类型化 Progress；Plan/Event/Activity 与来源播出分离；账户元数据不写 token，本地 Session 存摘要。SQLite 配置 FK/WAL/FULL，Postgres 独立事务/类型映射；每实例选择一个 DB，无双写证据。Migration runner 校验顺序/已应用校验和并拒绝过新 Schema，两方言均有 0001–0003。

普通 Library 更新在同一事务复验 ACL、CAS、行/标签与幂等结果，是应复用的正确模式：backend/src/otakuneko_services/library.py:438–484。

主要缺口：

1. AccountSync 调用已提交的 Library/Progress 后另存 baseline；R8 注入故障留下 local=7/base=8。外层再套独立连接事务不能补救。
2. pull 子键缺 media/binding；import 的 request_key 未形成整体操作 receipt。固定 binding/media 创建键不等于请求摘要与批次恢复合同。
3. Mirror 有 ref、账户关联、时间、可选 remote version，但原位更新；FieldDiff 缺 local_revision/snapshot_id/preview digest，决定无法绑定用户所见事实。
4. 多源字段/评分分开保存，但 canonical title 被最后刷新来源改写；同 title/type/language 的唯一键不含 source，upsert 可替换 provenance。
5. Source Service 的 SQL 实际位于 Infrastructure，符合；Library 删除却直接 tx.execute/tx._id，事务 Port 大量 Any。只建议局部 Repository CAS 方法，不扩建纯转发接口。
6. 当前 PostgreSQL 运行缺证据，历史迁移/切片不代表 D Service 全矩阵、并发/故障/备份恢复已通过，E 必须实测。

没有必要为每个 Provider 重写本地 User/Library/Progress ACL。公共维护导入与普通用户账户导入应分权限，不能为解决流程缺口把 catalog.maintain 授予 Agent。

## 7. One-way Sync & Merge Review

### 7.1 当前行为与目标

| 场景 | 当前 | 目标 |
|---|---|---|
| Remote Read | 每次传 token，最多100页后截5000条 | 复验账户、总 deadline、complete/partial/cursor 明确，不把截断当完整 |
| Mirror | 独立 upsert，通常不覆盖已有 Library | 保留并增加可绑定 snapshot |
| 初次创建 | 显式 flag 可建身份/Library | 确认创建集合，只创建缺失项，记录 receipt |
| 已有 Library | import 不直接覆盖 status/rating/notes | 保留，差异供 Preview |
| 初始 Progress | 所有 item 进入分支 | 只限本轮真正新建，已有项独立选择 |
| plan_sync | 比较并写冲突；重复返回未存 UUID | 可写独立预览元数据，不改业务值，ID 稳定 |
| Keep Local | 只改冲突状态，下次重开 | 保存 override 决定，不伪造远端相等 |
| Use Remote | 只标 resolved_remote，不应用值 | 确认后原子写本地/决定/receipt，失败不标完成 |
| pull | sticky pull_fields，以最新 revision 应用旧计划 | 每次具体字段选择绑定预览时版本，漂移拒绝 |
| Push | 有实际 PATCH 链 | 移除能力，可信 Connector 出站拒绝业务写 |
| 删除/失败 | 不删本地 Library/Progress | 保留；缺页不证明删除 |

plan_sync 保存冲突元数据本身不违反本次“预览不修改业务字段”；现有合同称其只读又要求开放冲突，应明确逻辑只读与元数据持久化。MCP annotations 也不能掩盖实际行为。

### 7.2 差异分类与最小合同

建议分类分两维：条目层为 mapped/local_only/remote_only/mapping_missing/remote_deleted/partial_unknown，Catalog metadata change 单列；字段层为 equal/remote_changed/local_changed/both_changed/no_baseline/unsupported。无基线不同值不能自动声称三方冲突，未映射也不是字段冲突；partial 不可推断删除/local_only。当前 plan_sync 跳过未解析 mirror，缺完整解释面。

~~~text
RemoteSnapshot:
  schema_version, snapshot_id, binding_id, provider, external_account_id,
  observed_at, source_version?, content_digest, completeness, next_cursor?,
  normalized_entries, mapping_version

MergePreview:
  preview_id/digest, actor/subject/tenant binding, binding_id,
  snapshot_id/digest, mapping_version, expiry,
  items[media/ref, record_id/type, local_revision, field,
        local/base/remote, item_classification, field_classification]

MergeSelection:
  preview_id/digest, snapshot_id, decision_id, request_key,
  selected media/fields, keep_local | use_remote | skip, expected revisions

TrustedConfirmation:
  opaque one-time reference; server binds actor/subject/tenant,
  preview, exact selection, revisions, expiry, consumption state

MergeReceipt:
  operation_id, request_key, status, completed/skipped/failed items,
  decisions, resulting revisions, safe_error_code
~~~

这些持久化/模型可见对象不含 Provider credential。凭据经受信请求作用域传给 Connector。确认引用仍须核验全部绑定，不接受模型 approved=true。确认可来自用户 HTTP 交互或等价可信审批。

基线可分别保存 local_base_value/remote_base_value；Keep Local 保留真实远端 snapshot，另存用户 override。只有确认的一致事实才推进“已一致”基线，不以单一值冒充两端相同。

### 7.3 Local Commit 事务

网络读取在本地事务外。提交时在一个短业务事务内复验 Session/grant/owner/binding/确认与幂等；比较**预览时** revision 和 snapshot/映射版本；消费现有领域规则与同一个 tx，原子保存业务效果、MergeDecision、必要基线、审计、receipt、确认消费。Skip 不改值；Keep Local 只记录相应决定。

不能读取最新 revision 给旧预览“补票”。公开 Service 可仍自行开启事务，内部合并消费者复用接受当前 tx 的领域操作，避免复制校验。

推荐逐条目原子批量 + 父操作进度，避免长事务；明确已完成/未完成。子键绑定身份作用域、binding、preview、media/record、selection；同 key 同摘要返回 receipt，改参数拒绝。响应丢失查询原 receipt；结果不明返回 unknown，不换 key 重做，不承诺跨服务 exactly-once。

### 7.4 HCR-003–008 逐项处置

| Finding | 本轮复核 | 新目标处置 |
|---|---|---|
| HCR-003 凭据与账户 | R1/R2 仍确认，读取也受影响 | **保留整改**，每次私有读取验证同一账户，修身份端点；不能随删除Push一并关闭 |
| HCR-004 冲突仍Push | R4 仍派发 | **因新架构废弃回写实现**；移除/出站拒绝后才能关闭对应风险，本轮未修复 |
| HCR-005 键/事务 | R3/R8 再现 | **保留整改+迁移**，原子本地Merge，旧pull关闭或明确拒绝 |
| HCR-006 ID/解决状态 | R4/R10 再现 | **保留整改+迁移**，真实ID与效果/决定一致；旧resolved不作效果证明 |
| HCR-007 初始进度 | R5 再现 | **保留整改**，只限本轮created，已有项显式选择 |
| HCR-008 未核实writable | R2 确认volume仍可写 | **废弃全部业务写白名单/映射**，无需为新目标认证写字段；只读类型/单位仍待验证 |

真实 Bangumi OAuth/字段/效果仍 NOT RUN。

## 8. MCP Readiness Assessment

**服务复用基础存在，当前 MCP Server 尚未实现。** 业务包与 uv.lock 未锁 MCP SDK，没有 handler 或标准客户端验收。不能把普通 HTTP CRUD 迁移视作自动开放 MCP 写能力。

### 8.1 版本与部署

项目选定协议参考版本为 **2025-11-25**（mcp-contract.md:23），不是已实测版本或最新版本。本轮核对该固定版本；Batch12 选官方 Python SDK 具体版本并锁入 uv.lock，记录依赖/initialize/客户端实测版本。本次不虚构 SDK 号或安装 SDK。

主入口为认证的 Streamable HTTP /mcp，HTTPS、精确 Origin、面向本服务的 token；GET/POST/SSE 按选定版本验收。[固定版本 Transport](https://modelcontextprotocol.io/specification/2025-11-25/basic/transports)

stdio 有本地分发需求时另加：本地受信进程/凭据映射业务身份，stdout 仅 JSON-RPC，不照搬 HTTP OAuth，也不由工具参数指定 owner。MCP token 必须面向本服务，上游 Bangumi token 分离，不能作为本地认证。[固定版本 Authorization](https://modelcontextprotocol.io/specification/2025-11-25/basic/authorization)

### 8.2 候选工具

| 工具 | 共享用例 | 条件 |
|---|---|---|
| media_search | CatalogService.search | 读；有界fan-out/partial/来源策略 |
| media_get_detail | 本地get_media / 外部只读detail | 不把会保存Catalog的ensure当纯读 |
| library_list | LibraryService.list_items | owner ACL，来源离线可用 |
| bangumi_import_preview | 新只读账户快照/预览用例 | 账户匹配、BYOK就绪；不改已有本地字段 |
| library_merge_preview | 通用MergePreview | 可写受限预览元数据 |
| library_merge_commit | 原子Local Commit | 可信确认、版本、幂等/receipt/恢复通过才开 |
| library_update | 现有LibraryService | 独立ACL，按风险核验可信用户意图/审批 |
| get_operation_result | 业务receipt查询 | 当前身份/owner，不能代理SQL |

禁止 arbitrary SQL、任意 Provider URL/HTTP、云端业务写、凭据工具参数、未验证账户导入、参数指定可信身份。工具候选名后续一次冻结；新增来源不强制新增专用工具。

### 8.3 身份、BYOK、确认桥接

HTTP/MCP 各自认证后建立同一 ServiceRequestContext；Service 继续复验 Session/grant/owner。Harness Adapter 仅映射可信 actor/subject/delegation 与稳定 key，模型不得覆盖。

标准 MCP 不自动提供本项目上游 BYOK 合同。建议受信 middleware 从独立脱敏 HTTPS header/显式客户端通道接收当次 Provider token，绑定本地身份与请求，仅供 Connector；不进 tools/call.arguments、不建跨请求 vault。具体 header/客户端能力须 Batch12 实测；不具备当次凭据通道的客户端只开公共/本地读，私有导入预览拒绝。

确认由可信用户 UI/审批入口生成；MCP 提交已绑定 selection 的引用。没有可信确认的客户端不开放 Merge Commit。Harness Approval 可桥接，但 Business Service 仍验证预览/字段/版本/主体/一次消费，不导入 Core Approval 类型。

## 9. Findings

分级：P0＝已证实严重立即风险；P1＝阻塞相关能力开放的安全/一致性问题；P2＝正确性或目标缺口；P3＝局部建议。新要求不追溯解释为旧 ADR 当时已禁止双向设计。以下源码路径均相对 backend/src，脚本/迁移另标。

### MBR-001 / P1 — 云端业务写链仍存在

- **源码/行为**：backend/src/otakuneko_backend/composition.py:76–83；backend/src/otakuneko_services/account_sync.py:831–931；backend/src/otakuneko_infrastructure/providers/bangumi/account_connector.py:147–170。启用后内部调用可发送 PATCH；不是空 stub。未发现创建/删除远端收藏的其他具体方法，但目标应拒绝所有业务修改。
- **目标/影响**：新原则外部只读；后续 HTTP/MCP 接线或内部消费者可修改云端。默认关闭不等于可信出站禁止；无已部署远程入口证据。
- **验证**：Confirmed，R2；真实云端效果 NOT RUN。
- **最小整改/阻塞**：移除 Push/写白名单/工具注册，Connector 按语义允许列表拒绝业务写，旧接口明确拒绝。**阻塞账户写路径和“外部只读”部署声明**，不阻塞无关本地 CRUD。

### MBR-002 / P1 — token 身份验证端点与每次账户复验不足

- **源码/行为**：backend/src/otakuneko_services/account_sync.py:303–320,378–402,482–495,956–978；backend/src/otakuneko_infrastructure/providers/bangumi/account_connector.py:70–96。注册用 /v0/users/- 且回退 username；后续导入/query不复验当次token账户。
- **目标/影响**：新原则§1.3、ADR-0008/0011、官方 /v0/me；错token混淆读取身份/来源归属。不声称可读未持有凭据账户的任意私有数据。
- **验证**：Confirmed，R1/R2；官方合同Static；真实端点行为 NOT RUN。
- **最小整改/阻塞**：每次私有读取证明稳定ID与binding一致；失败不读取/不导入，无ID不回退昵称。**阻塞私有读取/账户导入**。

### MBR-003 / P1 — 多媒体拉取键碰撞，效果与基线非原子

- **源码/行为**：backend/src/otakuneko_services/account_sync.py:783–827,603–627；正确参考 backend/src/otakuneko_services/library.py:438–484。子键仅 request_key+field；领域Service提交后另写baseline。
- **目标/影响**：ADR-0007§3/5.4、ADR-0009、本次Local Commit；第二媒体同字段报 request_key_reused，留下半完成；baseline失败后本地已改变。
- **验证**：Confirmed，R3得到[7,8]，R8 local=7/base=8。
- **最小整改/阻塞**：子键绑定资源/身份/预览；现有领域规则消费同一tx，效果/决定/基线/receipt同提交。**阻塞pull/Merge Commit**。

### MBR-004 / P1 — 旧计划拿最新revision覆盖计划后的编辑

- **源码/行为**：backend/src/otakuneko_services/account_sync.py:719–728,777–790,805–817。FieldDiff无revision；应用重读item并用最新revision写旧计划。
- **目标/影响**：新原则§5.2–5.3、ADR-0007应用前复核；计划8→7后用户改9，旧计划仍写7。CAS存在但不绑定用户所见版本。
- **验证**：Confirmed，R7在plan与消费之间插入真实本地编辑。
- **最小整改/阻塞**：Preview保存预期revision，同事务核验再写；漂移返回stale preview。**阻塞已有条目Merge/自动pull**。

### MBR-005 / P2 — 冲突ID、解决状态与持久事实不一致

- **源码/行为**：backend/src/otakuneko_services/account_sync.py:730–755,1017–1050；backend/src/otakuneko_infrastructure/account_sync_repository.py:241–260,307–324。Repository复用旧ID但Service返回新UUID；remote只改状态，local解决后同事实重开；无版本/snapshot绑定或原子业务审计。
- **目标/影响**：service-contracts.md§7.8及用户选择要求；展示ID无法解决、错误成功、反复确认、无法重建选择依据。
- **验证**：Confirmed，R4/R10。
- **最小整改/阻塞**：返回持久ID，效果完成前不标resolved_remote；保存稳定决定并在重比较中消费。**阻塞冲突UI/API与Merge工具**。

### MBR-006 / P2 — 初始进度导入写入已有收藏

- **源码/行为**：backend/src/otakuneko_services/account_sync.py:448–471,552–600。已有item也进入_import_progress，缺进度就创建。
- **目标/影响**：ADR-0007§5.3、service-contracts.md:422只限本轮新建；不创建Library的请求仍改变已有Progress。不是跨owner漏洞。
- **验证**：Confirmed，R5 created_library_items=0，已有项新增watched_count=3。
- **最小整改/阻塞**：消费本轮created事实，已有项纳入单独选择。**阻塞现有导入的初始进度选项**。

### MBR-007 / P1 — 原始异常进入SQL和返回结果，可携带秘密

- **源码/行为**：backend/src/otakuneko_services/account_sync.py:921–922,933–949；backend/src/otakuneko_infrastructure/account_sync_repository.py:389–405；含credential的dataclass位于backend/src/otakuneko_services/account_sync.py:62–95。任意Connector异常str(error)写result_json.error并返回；默认repr也含credential。
- **目标/影响**：Architecture§四.7、Contracts隐私、ADR-0011；Connector/SDK异常若含token即可持久泄漏。常规Bangumi ProviderError已有安全归一，不能说所有HTTP错误都泄密。
- **验证**：Confirmed，R6假密钥写SQL/DTO、进入请求repr；没有使用或发现真实秘密。
- **最小整改/阻塞**：仅保存allowlisted error code，未知异常固定安全码；保留unknown事实；credential隐藏repr，禁止敏感请求调试日志。删除Push会消除该具体出口，新Preview/Commit仍须canary验证。**阻塞相关秘密承载路径**。

### MBR-008 / P1 — 缺具体预览的可信确认与完整导入receipt

- **源码/行为**：backend/src/otakuneko_services/account_sync.py:133–161,378–387,456,759–777,1017–1043；backend/migrations/sqlite/0003_account_sync.sql。sticky pull/布尔flag/request_key不绑定snapshot、精确选择与预览版本；import request_key未形成整体receipt，没有可信一次确认入口。
- **目标/影响**：新原则§1.5/5/7.4、既有mcp-contract§4；修键碰撞后也不能直接包装为MCP Merge Commit，中途失败缺批次完成解释。
- **验证**：Gap+Static；R7支持版本风险。当前无MCP handler，不描述为已存在MCP绕过。
- **最小整改/阻塞**：实现§7合同；首次创建可批量确认，已有项需字段选择。**阻塞受控Merge/MCP Phase2**；普通HTTP直接编辑仍按自身合同。

### MBR-009 / P2 — 只读Connector与Provider能力消费分离

- **源码/行为**：backend/src/otakuneko_services/provider_contracts.py:207–254；backend/src/otakuneko_infrastructure/provider_registry.py:100–128；backend/src/otakuneko_backend/composition.py:76–83；backend/src/otakuneko_services/account_sync.py:21–30,38–43,105–116,552–586。Account槽未统一消费、factory硬编码、协议强制push/query、通用层解释数字状态和episodic字段。
- **目标/影响**：ADR-0006可选能力、只读来源无需写接口；公共查询扩展可行，账户来源仍需接线/规范化。替换同名Fake实例不是独立来源完整证明。
- **验证**：Static；R9证明独立公共查询来源；第二ID账户预览全链 NOT RUN。
- **最小整改/阻塞**：调整现有注册/消费、移除强制写方法、Adapter输出规范类型。**阻塞账户层即插即用承诺**，不阻塞本地库/公共查询。

### MBR-010 / P2 — 标题选择与provenance依赖最后刷新者

- **源码/行为**：backend/src/otakuneko_services/catalog.py:895–914；backend/src/otakuneko_infrastructure/catalog_repository.py:145–177；backend/migrations/sqlite/0002_catalog.sql:4–17。当次来源改canonical title；相同title/type/language冲突可改source，TitleView查询不返回source。
- **目标/影响**：ADR-0005来源标记、用户要求明确优先级；多源展示随刷新顺序变化，同值来源依据丢失。不代表media_id误合并或Library被覆盖。
- **验证**：Static，未另加运行探针。
- **最小整改/阻塞**：冻结简单确定的canonical选择规则，保留各来源依据或明确选中来源并返回provenance。**多源详情完整验收前处理**，不引入综合评分/复杂优先级框架。

### MBR-011 / P2 — 当前门禁不足以证明C/D真实双方言Service验收

- **源码/行为**：backend/scripts/check_backend.py:223–233；backend/tests/backend/conftest.py的SQLite fixtures。PG必需case核查只在B分支；C/D多数Service测试只用SQLite；D exit0可含3个PG skip。
- **目标/影响**：ADR-0009及E真实双方言合同；忽略skip/测试面会误报完整支持，打包PG SQL不等于运行正确。
- **验证**：Confirmed（本轮输出）+Static（分支/fixtures）；真实PG本轮NOT RUN。
- **最小整改/阻塞**：E增加C/D必跑case执行核查，参数化Merge/回滚/CAS矩阵，记录DB版本。**阻塞双方言完整承诺**，不否定SQLite范围PASS。

### MBR-012 / P1 — Catalog Lookup仍有共享凭据和URL key路径

- **源码/行为**：backend/src/otakuneko_infrastructure/provider_registry.py:15–24；backend/src/otakuneko_infrastructure/providers/bangumi/registration.py:43–48；backend/src/otakuneko_infrastructure/providers/bangumi/lookup.py:43–59；backend/src/otakuneko_infrastructure/providers/tmdb/lookup.py:24–53。配置与Lookup长期持有token/key，配置有默认repr；TMDB key可进query。
- **目标/影响**：已接受ADR-0011 request-only/no-URL；跨请求生命周期与URL日志风险。无本轮SQL保存token证据，D账户BYOK不代表Catalog已迁移。
- **验证**：Static；未加载真实凭据，既有C/D报告亦披露此缺项。
- **最小整改/阻塞**：受信请求作用域注入、来源支持时header鉴权、缺凭据fail closed、不共享回退；App Secret另按§4管理。**阻塞这些来源的正式多用户凭据能力**，公共无凭据查询可独立验收。

### MBR-013 / P3 — 局部SQL越过Repository方法边界

- **源码/行为**：backend/src/otakuneko_services/library.py:513–516,553–556；backend/src/otakuneko_services/ports.py:9–12。Service访问SQL/私有方言helper，Any掩盖消费者依赖。
- **目标/影响**：ADR-0003分层；事务组合与替换难以仅按Port检查。不据此推断SQL注入或数据损坏。
- **验证**：Static。
- **最小整改/阻塞**：把现有删除CAS封为Repository方法，按真实消费者补最少类型；**非阻塞建议**，不重写全部Repository。

## 10. Existing Design Conflict

以下是**待批准修订**；本报告没有修改任何Accepted ADR、正式合同或历史状态。

| 现有文件/条款 | 冲突 | 最小修订建议 |
|---|---|---|
| Architecture Backend、ADR-0003§9、ADR-0006 Account、ADR-0007§2/3/5/6 | 明确允许选择性双向同步/Push | 新ADR取代云端写决策，保留本地/镜像分离 |
| service-contracts§7、mcp-contract§3/5 | push_fields、外部MCP写、自动pull仍在活动合同 | 新业务合同版本/显式拒绝旧接口；仅读与受控本地写 |
| ADR-0011§2/5、account-sync runbook | per-request push/query仍是活动设计 | 保留BYOK；旧操作仅核对，新增应用OAuth Secret可信配置边界 |
| ADR-0008 Remote PKCE 与Bangumi支持依据 | 不能假设全部OAuth来源有同一PKCE/OIDC能力 | 登录IdP与数据连接分开；不满足要求的登录关闭，例外另立ADR |
| backend-schema§6 | 原位mirror、baseline/conflict缺preview/selection/confirmation | 新增双方言迁移，不改旧迁移；保留历史审计 |
| 主计划D/E、12/13、15 | 仍验收回写/未来外部写工具 | 改为只读导入+本地Merge，逐能力准入；历史PASS不重写 |
| service-ownership部分旧“凭据存储” | 与BYOK末尾修订有残留矛盾 | 正式补录统一元数据/请求作用域，不恢复Secret Store |
| ADR-0003/0005旧SQLite-only段与ADR-0009 | 历史文本并存 | 以ADR-0009双DB为准，不借本次回退或重建数据库 |

建议新ADR题为“外部媒体来源只读与用户确认的本地合并”，状态 **Proposed**，条款至少包括：

1. 所有来源Connector禁止业务修改；认证、状态查询、搜索按端点语义允许。
2. 来源刷新、重复导入、远端删除不默认改变本地用户状态。
3. Snapshot→Preview→Selection→Local Commit；已有记录逐字段确认并绑定版本。
4. 用户凭据仅请求作用域；每次私有读取验证账户；应用Secret是独立可信配置。
5. 效果、决定、基线、确认消费、receipt在一个本地业务事务内；批量部分完成可解释。
6. HTTP/MCP/Harness共用用例；MCP不接受Bangumi token认证；Core/Journal数据库决定不变。
7. 旧Push明确拒绝；unknown保留核对，禁止重投/假回滚；旧resolved/baseline不可升级为用户确认。

方案比较：①只隐藏按钮/工具，内部仍可写，**不满足**；②保留领域/Repository，移除远端写、补Merge事实，**推荐**；③重写成每来源MCP/业务服务，复制ACL/事务且无必要收益，**不采用**。

## 11. Target Architecture

~~~mermaid
flowchart TB
    Frontend["Frontend HTTP"] --> Auth["可信Auth：actor / subject / delegation"]
    MCP["独立MCP Adapter"] --> Auth
    Harness["Core外Harness Adapter"] --> MCP
    Auth --> UC["共享Application Use Cases / 现有Service"]
    UC --> Catalog["Catalog / Identity Resolution"]
    UC --> Local["Library / Progress / Plans / Calendar / Activity"]
    UC --> Preview["Read Snapshot / Compare / Preview"]
    UC --> Commit["Confirmed Local Merge"]
    Preview --> Source["可选Source Search / Detail / Account Read"]
    Catalog --> Source
    Source --> Outbound["可信Connector出站允许列表"]
    Outbound --> Provider["外部Provider：业务只读"]
    UC --> UOW["现有Repository / Unit of Work"]
    Commit --> UOW
    UOW --> DB["一个活动Business DB：SQLite或PostgreSQL"]
    User["已认证用户"] --> Confirmation["绑定预览/选择/版本的可信确认"]
    Confirmation --> Commit
~~~

Application Use Cases可由现有Service公开方法与必要的薄编排承担，不要求新建全是转发函数的层。只有来源确有复杂账户/映射编排时才引入独立Source Service；简单Search/Detail保留Adapter。Repository不作为MCP工具暴露。

~~~mermaid
sequenceDiagram
    participant U as 用户/受信客户端
    participant A as HTTP或MCP认证入口
    participant S as 共享业务用例
    participant B as 只读Connector
    participant R as Repository/业务DB
    U->>A: 请求预览与独立请求作用域凭据
    A->>S: 可信身份
    S->>B: 验证token账户并只读查询
    B-->>S: 规范化事实与完整性
    S->>R: 保存快照/预览，不改已有业务字段
    S-->>U: 差异与预览版本
    U->>A: 选择字段并确认
    A->>S: 可信确认引用
    S->>R: 一笔事务复验ACL/版本/确认，提交效果/决定/receipt
    R-->>S: 可查询结果
    S-->>U: 结果与新revision
~~~

## 12. Migration Plan

本节仅为后续建议；未进入E、改现有计划、执行数据修复或删除数据库。

### A：先调整设计合同

正式评审§10 Proposed ADR与业务合同版本；同步Architecture/相关ADR的活动条款、service/mcp contracts、schema/ownership、来源矩阵、计划、运行手册。保留历史B/C/D报告，新增补录区分旧门禁PASS与新目标未验收。冻结只读出站、账户验证、Preview/Selection/Confirmation/Receipt、旧接口拒绝及BYOK传输合同。

### B：认证与可信只读边界

移除/拒绝push_fields、push_patch、全部写白名单，不提供用户开启云端写的配置。出站固定origin/path/method/operation类别；允许搜索/OAuth POST，拒绝collection/episode业务修改。默认不跟随敏感重定向，测试注入client也不能绕过。

修/v0/me与每次账户一致性；实现state/callback/exchange；无token重新授权。消除异常/repr秘密出口；Catalog Lookup同步迁移请求作用域BYOK。

### C：单向导入与本地Merge

将import拆为Snapshot/Preview与确认创建；已有项不由flags自动覆盖。修键/事务/版本/冲突/初始进度；复用领域规则与同一tx保存效果/决定/基线/receipt。

只增加后续迁移，不改0001–0003校验和。旧mirror可标历史observation，完整性未知明确记录；旧baseline/resolved_remote重新核验，不能变成新确认。旧Push pending/delivered/unknown保留审计、禁止投递；结果不明维持核对，不假定回滚。

当前无真实数据来源/操作授权证据，不扫描现有用户库或旧测试库。真实修复前备份/dry-run、单独授权；本地恢复不撤销云端既有事实。

### D：Provider扩展

统一现有注册的账户可选能力消费；Adapter输出规范状态/单位；第二独立provider ID覆盖查询→规范Subject→预览→确认保存。冻结简单标题优先级/provenance；不改Core、不建每来源User表、不重建Schema。

### E：调整Batch11-E

建议在E内部按三个验收分组推进，不改历史Batch编号：

- **E1 本地/公共HTTP与独立部署**：可继续，不等全部账户能力；复用身份/领域Service，无Core/模型/前端/旧库依赖。
- **E2 账户只读认证/预览**：MBR-001/002/007/012为开放门槛，未完成不接通私有账户接口。
- **E3 受控本地Merge**：MBR-003/004/005/006/008为门槛，不直接包装旧pull/resolve。
- 双方言空库/升级/Repository/Merge故障矩阵、仓库外wheel启动、备份恢复、规定并发/容量需真实证据。全局Archive维护不进普通Agent工具。
- 真实Bangumi OAuth/API只读smoke需后续明确授权/隔离账户；缺条件NOT RUN。云端写smoke从目标移除，不是等待补测后再启用。

F仍是另行核实真实快照的一次性importer，不与普通账户Merge混用；未指定快照不读旧测试库。Batch14直接迁移新API和预览选择UI，不建长期兼容API。

### F：MCP准备与实际实施

- **Phase1 / Batch12服务端**：锁SDK/协议；Search/Detail/Library Query；账户Import Preview只在BYOK/身份/预览门槛通过后加入。可先仅开公共/本地读。SDK Client、Claude Code、Cursor固定版本分别实测。
- **Phase2 / Batch13**：Merge Preview、可信确认、Merge Commit、Local Library Update；不含云端写。Memory生命周期仍按原Batch13范围验收。
- **Phase3 / 后续独立能力**：统一多Provider查询、Agent差异解释、必要业务事件/Resources、额外媒体类型。模型解释不决定权限或代替用户选择。
- G2-S仍独立于G1；G2-H等待G1/G2-S/相关Harness安全证据，再验审批/receipt/unknown/安全投影。既有HCR-001/002/009/010属于Core另项，本次不修、不据此宣称G2-H通过。

## 13. Acceptance Criteria

### 13.1 本轮实际验证

Python实际cwd为 backend，解释器为其.venv\Scripts\python.exe。沙盒拒绝进入E盘工作区，读取/写报告/验证经工具授权非沙盒进程完成，不沿用历史DLL故障推断。

| 命令/检查 | 退出码 | 本轮结果 |
|---|---:|---|
| uv sync --locked | 0 | PASS，Resolved34/Checked32，依赖同步单独记录 |
| uv run --locked python -c "import sys,pathlib; print(sys.executable); print(pathlib.Path.cwd())" | 0 | PASS，项目venv/backend cwd |
| 清除本进程PG DSN后：uv run --locked python scripts/check_backend.py --work-package Batch11-D | 0 | PASS（SQLite/Fake）：Ruff、63文件格式、mypy37源码、78 passed/3 skipped/1 warning、wheel构建/内容 |
| uv run --locked python -m pytest tests/harness/architecture -q --basetemp=.artifacts/media-audit-core-architecture | 0 | PASS，3 passed/1 warning，无全量Harness功能声明 |
| uv run --locked python ../docs/reports/media-business-backend-audit-2026-11-04-probes.py | 0（最终运行） | 10组观察确认；目标符合性FAIL，不是10项功能验收PASS |
| 真实PostgreSQL/性能/备份恢复 | — | NOT RUN，未连接现有DB |
| 真实Bangumi OAuth/API/Archive、TMDB/OpenLibrary smoke | — | NOT RUN，官方文档读取不等于业务API smoke |
| HTTP/MCP/浏览器真实客户端 | — | NOT RUN，入口尚未实现 |
| Git commit/数据导入/云端业务写 | — | 未执行 |

首次探针exit1：R1–R8完成后脚本误用了不存在的CatalogSearchResult.candidates。核对实际DTO后改检查items，复跑完成；只改审计脚本。pytest有缓存目录权限warning，不影响实际测试exit0；探针临时SQLite位于.artifacts，由TemporaryDirectory自动清理。

可执行留档：[审计探针](media-business-backend-audit-2026-11-04-probes.py)。断言用于证明当前观察；未来修复后应改为目标回归，不能把缺陷期望直接纳入CI。

| 探针 | 已确认观察 |
|---|---|
| R1 | 绑定A后用B凭据仍派发读取，只有注册验证身份 |
| R2 | MockTransport收到GET /v0/users/-、PATCH collection；volume仍writable |
| R3 | 两媒体rating拉取键冲突，留下[7,8] |
| R4 | 重复预览ID not_found；remote解决未改本地；已识别冲突仍可Push |
| R5 | 无新建Library，已有项仍新增进度3 |
| R6 | 假密钥经异常进入SQL/DTO，请求repr也含秘密 |
| R7 | 计划后local从8改9，旧计划仍写7 |
| R8 | baseline故障后本地7/基线8分离 |
| R9 | 独立readonly Provider查询不落库；身份解析保存UUID；零Core/Schema修改，专门导入预览仍缺 |
| R10 | Keep Local后同事实重新产生open conflict |

### 13.2 后续可运行验收

下列拟新增测试/脚本须在后续工作包实现后运行；当前check_backend只支持B/C/D，不能声称E/Batch12-server入口已可用。

| 阶段 | 必须执行的验证与最小通过条件 |
|---|---|
| A合同 | 批准新ADR后才改正式语义；fixture验证版本/绑定/大小/错误；活动合同不再允许Push，历史报告不改 |
| B只读 | MockTransport收集全部请求：内部直调旧Push也拒绝，业务创建/修改/删除零发送；搜索/OAuth POST可用；重定向不携秘密越域；SQL/DTO/log/trace/journal秘密canary无泄漏 |
| B认证 | Fake OAuth覆盖state缺失/过期/重放、callback/session错配、code重用、401/403；/v0/me稳定ID；B token用于A binding时读取/镜像写次数为0；重启无凭据要求重授权 |
| C预览/导入 | 预览前后已有Library/Progress/Plan/Event值与revision一致；重复import不覆盖；初始进度仅本轮created；映射缺失/本地独有/远端独有/partial/unsupported区分 |
| C提交 | Keep/Remote/Skip逐字段；未选择字段不变；旧revision/snapshot/选择篡改/跨主体/确认重放拒绝；效果/决定/基线/receipt/确认消费一笔事务，故障不留部分事实 |
| C幂等/恢复 | 两媒体同字段无子键冲突；同key同摘要返旧receipt，异摘要拒绝；断连查原key；批次完成面可解释；Keep Local不伪造远端/不重复开同一冲突 |
| D扩展 | 第二独立provider ID完成查询→规范Subject→预览→可信选择→Repository保存；search-only无需账户/Import；不改Core/Schema/Library分支；同名不合并、三元组无碰撞、未知进度unsupported |
| E双DB/HTTP/部署 | 相同合同分别跑真实SQLite文件/隔离PG；Merge成功/回滚/CAS/唯一性/幂等/迁移恢复；PG必需case不得skip；无Core环境仓库外启动wheel/HTTP；断网本地库可用 |
| E容量/恢复 | ADR-0009的1writer+5query、2writer+5query各60秒；10k/100k/1m、10万导入；P50/P95/P99、错误/锁等待/事务时长；备份恢复关系/计数/固定查询一致 |
| MCP Phase1 | 锁SDK/协议；initialize、tools/list分页、tools/call、Schema、JSON/SSE、Origin/认证/取消/超时；clientInfo/owner/subject伪造拒绝；第三方token不能认证本地MCP；独立客户端留证 |
| MCP Phase2 | 未确认/伪造approved/过期确认/跨主体/字段篡改/旧revision拒绝；Service独立验证；HTTP/MCP结果一致；断连按receipt核对，零Provider业务写 |
| Phase3/G2-H | 新Provider不改Core；解释只是数据；Registry/Policy/Approval/Journal/Executor与业务确认桥接；secret/reasoning不进模型上下文/安全事件；G2-S/G2-H分别记实测 |

建议后续定向入口（文件为建议新增，当前不可声称已经存在）：

~~~powershell
Set-Location -LiteralPath 'backend'
uv sync --locked
uv run --locked python -c "import sys,pathlib; print(sys.executable); print(pathlib.Path.cwd())"
uv run --locked python -m pytest tests/backend/security/test_bangumi_readonly.py tests/backend/security/test_bangumi_oauth.py tests/backend/contracts/test_merge_contract.py tests/backend/integration/test_merge_commit.py --basetemp=.artifacts/merge-target-tests
~~~

PG另按锁文件安装extra，在明确隔离的新测试数据库上验证，不从文档推断已授权使用旧库。定向测试后所属门禁汇总功能/合同/安全/依赖，必要测试不得静默跳过。

### 13.3 十二个必答问题

1. **当前Bangumi Service符合外部只读、本地独立吗？** 本地独立基础符合；外部只读不符合，有PATCH，导入/合并也有缺陷。
2. **OAuth与本地身份正确隔离吗？** 数据模型/本地认证边界已分开；完整Bangumi OAuth未实现，端点/当次账户复验不足，不能端到端肯定。
3. **是否有云端业务修改可达路径？** 有，启用配置后的进程内Service→Connector→PATCH；无已实现HTTP/MCP入口，不声称部署远程可达。
4. **Collection/Subject/User/Progress独立吗？** 主键/owner/生命周期已独立；AccountSync固定字段/类型与合并消费仍需修，Mirror不是本地权威。
5. **Sync/Conflict怎样改单向Merge？** 保留镜像/比较，删Push；补snapshot、字段选择、可信确认、预览版本、原子提交/receipt。
6. **有重复规则、错误所有权/事务吗？** ACL/本地规则可共享；事务分离、Provider编码泄漏、冲突假完成是真实问题；私有媒体创建位置与文档需对齐。
7. **加第二只读Provider改哪里？** Adapter/registration/test及可信factory接线；公共查询不改Core/Schema；账户消费/通用预览需补，详见§5。
8. **B/C/D保留什么？** B身份/ACL/本地领域/幂等；C内部身份/三元组/候选/来源值/Registry/Repo/迁移；D元数据绑定、镜像、比较思路、撤销/删除不毁本地、可迁移审计事实。
9. **删除/禁用/重构什么？** 删除Push/写白名单/回写工具；旧pull/resolve未修前不开放；重构原子Merge、账户复验、秘密出口、Provider标准化、Catalog BYOK，不删库重来。
10. **能独立MCP复用同服务吗？** 能，先补认证Transport、SDK/Schema映射、目标Merge合同，不复制领域/Repository。
11. **优先三个问题？** ①关闭可信出站云端写并修秘密出口；②核实token身份且每次读取账户一致；③修版本绑定/原子本地Merge，含键/冲突/初始进度。排序不豁免其他相关门槛。
12. **怎样调E与后续？** E按本地/公共HTTP、账户只读预览、受控Merge验收，双DB/独立部署不等Core；12先读，13只开放合格本地写及Memory；F独立指定快照；14迁移新API/选择UI。先批准只读ADR，不重写历史PASS。

交付到此为审计与建议；没有实施整改，也没有把任何旧Finding标记为已修复。
