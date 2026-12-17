# ADR-0029：Source Provider 接入、Bangumi 平台边界与本地 Media 搜索

- 状态：Accepted
- 日期：2026-11-25
- 关联：[Source Provider 与 Media 业务边界实施契约](../plans/source-provider-media-boundary-implementation-contract.md)、[ADR-0024](ADR-0024-media-source-separation-and-personal-history.md)

## 背景

ADR-0024 建立了稳定的 Media 身份、Provider/Source 分离、来源级 provenance、Archive 数据集、显式物化、账户只读快照和本地确认 Merge。其决策 5 当时把跨 Source 联合搜索定义为通用 `CatalogService.search` / Media MCP 行为。当前产品需要将本地 Media 业务与平台目录查询分开：Media 工具只查询当前调用者可见的本地实体；Bangumi REST、社区评论和 Archive 查询归 Bangumi 平台能力；其他 Provider 搜索由前端按各自 Source 明确发起。

当前 Bangumi 平台 REST 工具仍由 Backend Adapter 自建 HTTP Client，Media MCP 的搜索会调用 Provider/Archive，且 Bangumi MCP 尚未成为独立的一方 Server。这导致协议边界、Provider 管理状态和 Source 启停不能统一控制实际网络调用。

## 决策

1. **Source 配置驱动受管 Client。** 注册 Source 的配置 Schema 是非敏感设置的唯一验证入口；部署配置作为 schema 缺省值，持久化 Source Settings 覆盖普通缺省值，强制部署约束优先。Source Settings 更新在当前进程内串行执行 read、validate、build、revision CAS persist 和 snapshot publish。一次业务查询捕获单个不可变 Registry snapshot；每次尚未派发的外部调用仍检查当前 Source enabled 状态。
2. **Source 开关独立。** `bangumi.public`、`bangumi.account`、`bangumi.archive` 分别控制公开 REST/Community、账户校验与同步、Archive 新查询。停用不会解绑账户、删除凭据/数据集/快照或清除本地 Library；账户同步停用时保留 partial 状态并停止继续发起分页请求。已派发的请求不承诺取消。
3. **Bangumi 是显式平台业务。** Bangumi Service 为 HTTP 与 Bangumi MCP 共用的应用服务，REST route/method/参数及 Community Reviews transport 继续使用固定 origin、route allowlist、大小和超时限制。所有公共外呼经过 Source 管理的 Client，不携带账户 Token。平台查询返回 Source、freshness、分页和 partial/error 元数据，不隐式物化到本地 Media。
4. **Bangumi MCP 是独立的一方 Server。** 它有自己的 Server identity、工具目录、启停和 Run 授权；不作为用户注册的第三方 MCP，不使用 Media MCP identity，也不借 MCP 授权账户凭据。前端直接调用受信 Business API，不经 MCP。
5. **Media MCP 搜索只读本地。** `media_search` 仅检索调用者当前可见且已持久化的 `media_id`。它不调用 Provider 或 Archive、不隐式物化/刷新。外部平台候选通过平台搜索返回稳定 external identity，并由用户显式物化/收藏流程导入。旧联合搜索 HTTP API 仅为迁移期兼容入口，待真实调用方迁移后移除。
6. **Source 注册仍为静态显式代码。** 不新增运行时 Provider 插件或第二套 Registry。Source availability、用户账户授权、MCP Server 暴露及每个 Run 的授权仍是相互独立的状态。

## 影响

- ADR-0024 决策 5 仅在通用 Catalog/Media MCP 搜索范围内由本 ADR 替代；其媒体身份、Source provenance、Archive、显式物化、账户同步快照和本地 Merge 决策保持有效。Batch11-C 的原验收记录作为历史事实保留。
- 不新增数据库 migration；实现复用现有 Source Settings、Provider Registry、Media Repository、AccountSync、Archive 和 MCP 管理机制。
- 现有 `bangumi.api` / `bangumi.reviews` capability identity 在迁移期间保持稳定，以维护已持久化的 ToolResult/Journal 可读性；新工具属于 Bangumi MCP Server，需定义稳定且有版本的 capability ID。
- Source disable 不撤销已经派发的网络请求。运行中的分页在每次下一页前重查开关，若关闭则以 partial 状态结束，不能将其解释为远端删除。

## 验收约束

- Fake HTTP/Provider 验证 public/account/archive 的互相隔离、超时/重定向/大小限制、停用后不派发新请求、并发设置写入与单快照查询。
- Media MCP 搜索不得调用 Provider/Archive；Bangumi MCP 不得读取或改写 Media Library；普通平台搜索不得携带 Token/Cookie 或物化数据。
- SQLite 与 PostgreSQL 现有 schema 均复用；未运行的数据库验证必须如实报告。
