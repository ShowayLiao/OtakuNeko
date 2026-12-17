# Source Provider 与 Media 业务边界实施契约

- 日期：2026-11-25
- 范围：本仓库 Source Provider 统一接入、Bangumi 平台查询 / MCP、Media 本地业务边界实施任务 P0–P8。
- 权威性：本契约将本任务附件中明确的目标落为实现验收条件；实际完成状态只由 [实施进度](../reports/source-provider-media-boundary-implementation-progress.md) 与最终实施报告记录。
- 适用基线：ARCHITECTURE.md、CONTRACTS.md、ADR-0001、ADR-0003/0005–0013/0024、docs/migration/MIGRATION.md、backend-work-package-rules.md、Batch01–16 计划及本文件所列的既有兼容契约。

## 1. 目标架构

```mermaid
flowchart LR
  CORE[Harness Core<br/>业务无关] --> HOST[Host / Tool Runtime]
  HOST --> NATIVE[6 个通用 Native Tools]
  HOST --> MMCP[Media MCP<br/>本地业务读]
  HOST --> BMCP[Bangumi MCP<br/>Bangumi 原生查询]
  MMCP --> MAPI[受信 Business API]
  MAPI --> MS[Media Services]
  BMCP --> BAPI[受信 Bangumi Business API]
  BAPI --> BS[Bangumi Service]
  WEB[Frontend] --> MAPI
  WEB --> BAPI
  MS --> REPO[Media Repository]
  MS --> MAT[受管 Import / Materialization / Sync]
  BS --> BPORT[Bangumi-specific Ports]
  BPORT --> REG[Provider / Source Registry]
  MAT --> REG
  REG --> PUBLIC[Bangumi Public API]
  REG --> ACCOUNT[Bangumi Account API]
  REG --> ARCHIVE[Bangumi Archive]
  HOST --> THIRD[Third-party MCP Runtime]
```

逻辑分层不要求拆分部署进程。Core 不认识 Media、Bangumi、TMDB、Provider、Source 或本地数据。HTTP 与 MCP 复用同一 Application Service；前端普通业务调用 Business API，不经 MCP 或平台直连。

| Owner | 责任 | 禁止依赖 |
|---|---|---|
| Harness Core | 通用 Run、Tool、Policy、Approval、Journal 和执行控制 | 媒体业务、平台 SDK、Business Service、MCP Transport |
| Native Tools | ask_user、Host clock/timezone、当前 Session 检索/展开、ToolResult 读取 | 平台查询、媒体业务与用户 Provider 凭据 |
| Media Services / Media MCP | 本地媒体身份、目录、Library、Progress、Schedule、History、候选物化、本地 Merge；Media MCP 仅提供受信只读协议入口 | 平台联合搜索、Bangumi MCP、外部平台直接 HTTP |
| Bangumi Service / Bangumi MCP | Bangumi 原生 API 与社区读取、Bangumi Archive 的显式来源查询、来源/新鲜度投影 | Media Repository、Media MCP、Core、Account Sync 的本地合并决策 |
| Source Provider Infrastructure | 静态 Provider/Source 注册、受限 Client、Source Settings、凭据及 Archive 生命周期 | Media Application Service、MCP 工具身份 |
| AccountSync / MediaMerge | Bangumi account Source 的远端只读快照与用户确认后的本地合并 | Bangumi MCP、远端收藏写入 |
| Repository | 本地业务持久化及租户/Owner 约束 | 外部平台网络 |

## 2. 与既有决策的关系

1. **Core 不变。** ADR-0001、CONTRACTS.md 与 Core 依赖门禁继续生效；本任务不修改 Core 协议、Runtime、Loop 或 Journal。
2. **ADR-0024 局部调整。** 保留 Provider/Source 身份、`media_id`、`media_external_refs`、来源级 provenance/freshness、Archive Dataset、显式物化、Library/Progress/Business History、快照同步和本地 Merge 全部决策。只替代 ADR-0024 决策 5 将跨 Source 联合搜索作为通用 `CatalogService.search` / Media MCP 行为的部分；迁移中允许旧 HTTP API 暂时兼容，P7 以真实消费者决定退役。
3. **历史 Batch 计划和报告不改写。** Batch11-C、ADR-0024 及既有实现契约中的跨 Source Search 记录保留为历史设计/实施证据。本任务的新决定由 ADR-0029 和本契约覆盖其后续产品行为。
4. **ADR-0012 优先。** Provider 外部访问只读；远端数据不直接改写 Library；任何本地导入/合并仍按可信身份、Owner ACL、幂等、版本和用户确认规则执行。

## 3. Provider / Source 状态与配置

### 3.1 状态维度

以下维度独立表达：

- **Provider Registration**：后端是否显式注册平台实现。
- **Source Availability**：具体 public/account/archive 接入渠道是否注册、启用、配置且可用。
- **Account Authorization**：当前用户的账户绑定/凭据/授权是否有效。
- **MCP Exposure**：该第一方 MCP 是否注册、启用并对当前新 Run 授权暴露。

任一状态不得代替另一状态；工具目录快照不是权限快照。Provider 使用代码注册，不增加运行时 Python 插件平台或第二套 Registry。

### 3.2 Bangumi Source 停用

| Source | 停用后必须拒绝的新普通访问 | 不受影响/保留 |
|---|---|---|
| `bangumi.public` | 公开 REST 查询、依赖 public 的 Community/Reviews 查询；Native、Media MCP、Bangumi MCP、Business API 均不得绕过 | account、archive、本地媒体、已保存的公共媒体资料与收藏 |
| `bangumi.account` | 新账户身份验证、账户资料/收藏访问、快照拉取及运行中 SyncRun 后续分页 | public、archive、绑定状态、加密凭据、本地 Library/Progress、已保存快照/历史及不需联网的本地 Merge |
| `bangumi.archive` | 新 Archive 候选查询及导入流程中新发起的 Archive 读取 | 已安装的数据集、其他 Source、本地已物化媒体与收藏 |

禁用不是解绑、删除凭据或删除数据。Source 禁用与解绑/撤权使用各自明确的控制面操作和权限。Owner 有权显式执行连接检测、重新授权或解绑；这些控制面动作不得伪装成普通搜索或同步请求，也不得让禁用 Source 的查询结果进入正常业务路径。

停用前已经发出的网络请求不能承诺即时撤销；已在途响应可按既有幂等/快照语义处理，但不得据此发起下一项请求。账户分页在停用后停止并保留不完整状态/游标；Partial snapshot 不代表远程删除，不可直接用于缺席删除推断。重新启用后只可在当前凭据/授权仍有效时按既有恢复规则继续。

### 3.3 配置与快照

- 配置先由注册 Source 的 schema 校验；非敏感 Source Settings 不承担账户 Token 或 secret 存储。
- 强制部署约束优先于所有应用/用户设置；部署级 Provider 配置只填充 schema 未提供的默认项；已持久化且 schema 合法的非锁定 Source 设置优先于普通默认值；schema default 最后补齐。
- public、account、archive 的启停独立。Public endpoint 配置不能改变账户凭据的目标 origin；公共与账户请求只发往各自明确允许的 HTTPS origin、route 和 method。
- Source Settings 更新在当前受支持的业务进程内串行化完整的 read → validate → build candidate → per-source revision CAS persist → atomic publish 边界。同一 Source stale revision 明确冲突；候选构造/存储失败不发布。发布异常必须显式从持久状态重建；无法恢复时返回可观察错误并标记进程运行状态不一致，不吞异常或声称分布式一致。
- 一次 Service 查询先捕获一个不可变 Registry snapshot；该查询的 descriptor、enabled source set、lookup 与能力过滤均来自此对象。每次尚未派发的外部访问仍检查当前 Source gate；停用后不发新的请求，结果中的 queried/skipped/partial/freshness 与真实派发一致。
- Registry 快照替换不得关闭被在途调用引用的 Client。若 Client 为按请求生命周期则保持按请求释放；若改成长生命周期共享 Client，必须具备引用生命周期/无共享 mutable auth state 的证明和测试。

## 4. 查询、导入与本地数据所有权

### 4.1 Media 业务

- Media MCP 十个只读工具都只访问本地 Media/Library/Progress/Schedule/History 服务；`media_search` 只查已持久化、当前调用者可见的本地 `media_id`，不访问 Provider/Archive、不隐式物化、不写本地状态。
- Media Service 的旧联合搜索 API 可在前端迁移完成前保留为显式兼容入口；新 Media MCP 与新 Collections 代码不依赖它。P7 检查所有实际消费者后退役其联邦搜索职责。
- 外部作品仍通过 stable `(provider_id, entity_type, external_id)` Candidate → 受信物化/显式刷新 → 本地 Library 完成导入。标题不是权限或作品身份。相同 Bangumi subject 经 API/Archive 导入映射到同一 `media_id`；不做跨平台标题自动合并。
- 本地 Library、Progress、Calendar、Personal Rating/Review 与 History 无 Provider 也可用。账户同步与 Merge 不依赖任何 MCP，不增加远端写入。

### 4.2 Bangumi 平台业务

- Bangumi Service 保留现有 32 个公开 REST endpoint 的参数、分页、错误和有界输出语义；`bangumi.api` 的 POST Search 是受限只读查询，不开放写 route。
- Comments/Reviews 是 Bangumi 专属 Community 能力，可使用专用 HTML transport；固定 HTTPS origin、禁止任意 URL 与未授权跨域重定向、不带 Token/Cookie/Internal secret，抽取内容标记为不可信。
- Bangumi Archive 只暴露其实际支持的过滤/详情能力及 dataset version/freshness。显式 `online` 或 `archive` 查询不得静默切换到另一个 Source；不支持的过滤明确拒绝/报告，不可忽略。
- Bangumi MCP 为独立第一方 Server identity、工具目录和启用状态，通过受信 Business API/等价装配调用 Bangumi Service；不得注册成任意用户第三方 Server。平台工具稳定 capability identity 不使用 `tool_N`；前端 Bangumi 查询直接调用 Business API，不经 MCP。
- 普通查询响应返回来源、新鲜度、分页与 partial/error 信息；绝不包含凭据、Authorization Header、原始未裁剪私密响应。

## 5. 前端行为

Collections 明确区分本地结果、Bangumi Online、Bangumi Archive 以及后端实际注册的其他平台。来源 selector/分区来自真实后端注册、Source 状态及能力，不显示不存在或不可查询的平台；各来源 loading/empty/error/partial 独立，本地结果不受 Provider 故障影响，不混合跨平台评分排序。搜索请求带 generation/cancel 语义，旧请求不能覆盖切换后的结果。

外部候选详情以稳定 external identity 查询，不创建伪造 `media_id` 或不存在的本地 Library/Progress 资料；加入收藏仍复用 `collectCandidate`，后端校验候选信任/Source 当前状态/Owner scope，只有物化成功后才引用真实本地媒体。前端不调用平台 API、MCP，也不在浏览器持久化平台凭据。

数据源设置展示实际 Provider/Source 注册、配置、启停、连接检测和授权状态；MCP 管理展示实际 Media/Bangumi/第三方 Server 暴露状态。平台账户授权不要求启用 Bangumi MCP，启用 MCP 也不授予账户凭据。

## 6. 禁止的改造

- 不修改 Harness Core，不将媒体概念加入 Core。
- 不增加数据库 migration，除非静态代码/现有 schema 证据证明不可表达，并按仓库流程先提交最小 ADR 修订建议；本任务优先复用 `media_id`、external refs、provenance、Source Settings、AccountSync、Merge 和现有存储。
- 不重建 Provider/MCP Registry，不建设 Universal Search/Review、万能 URL/method 代理、无类型 Service Locator、微服务、消息队列、第二套凭据库或远端收藏写入。
- 不将实时 Source/授权检查替换为 Run 工具目录 snapshot；不因 Source/MCP 停用改写历史 Journal/ToolResult。

## 7. P0–P8 门禁映射

| 阶段 | 必须达到的结果 |
|---|---|
| P0 | 本契约与 ADR 冻结；记录工作树和锁定环境基线；明确 public/account/archive 停用行为与 ADR-0024 的局部替代 |
| P1 | Source 配置真实影响受管 Client；串行发布；一次查询使用单 Registry snapshot 且保留实时 gate；account Source 独立 gate；资源生命周期有证据 |
| P2 | REST 与 Reviews 均经受管、受限 Source Client；原 32 endpoints 无功能丢失；安全错误/观测不泄露敏感数据 |
| P3 | Bangumi Service、独立可发现/可停用 Bangumi MCP、平台工具迁移完成；移除 Bangumi Native 默认工具且保留历史读取 |
| P4 | Media MCP 十个工具只读本地；保留物化、显式刷新、Sync/Merge |
| P5 | Business API 和 Collections 区分本地/平台结果，候选收藏及详情闭环保持 |
| P6 | Provider/Source/授权/MCP 暴露独立发现与实时校验；停用不影响无关业务 |
| P7 | 移除已无消费者的 Native HTTP/联邦搜索路径；Fake Provider 扩展验证；依赖门禁覆盖 source boundary |
| P8 | 按 backend `uv` locked 环境及前端锁定工具执行回归；报告实际工具目录、调用链、SQLite/PostgreSQL 覆盖及所有 NOT RUN |

## 8. 兼容性、测试与数据约束

- 改变 `media_search` 外部策略参数时升 capability schema version 或在当前 schema 明确拒绝旧外部 policy；旧 cursor 不得被当作新本地搜索 cursor。既有 Run 按 pinned definition 受控拒绝或继续旧的只读历史语义，不重放 Journal。
- 如工具迁移改变 stable capability ID，提供显式映射并验证旧 Journal、历史 ToolResult、审批、恢复 Run 与防止旧审批授权新能力。优先保留现有 `bangumi.api` / `bangumi.reviews` IDs 并迁移工具归属。
- 后端行为修复先添加可控 Fake transport/Provider 的失败测试；并发测试使用 Barrier/Event，不用 sleep 猜调度。运行仓库指定的 Provider/Source/AccountSync/Merge/MCP/Architecture/frontend tests。真实网络/私人用户数据不用于门禁。
- Python 验证只在 `backend/` 使用 `uv sync --locked` 后的 `.venv` 和 `uv run --locked python ...`；pytest 临时目录限于本次运行在 `backend/.artifacts` 中创建并清理。PostgreSQL 未运行的检查记 SKIP/NOT RUN，不以 SQLite 代替。
- 已知旧 worktree/数据库均为测试数据：不得读取、导入、修改或删除。本任务使用 Fake Provider、隔离测试数据库和合成账户。
