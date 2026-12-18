# 业务 Service 契约 v2（ADR-0012 冻结）

日期：2026-11-04。状态：**Service Contract v2，按 ADR-0012 冻结；Pre-E 实现与阶段证据见 `docs/reports/Pre11E-*.md`**。本文是 Media Catalog / Library / Progress / Calendar / Identity / Users / Settings / Account Connection / Local Merge 的 DTO、Port、错误、权限、事务与行为权威；HTTP/MCP 入口只映射认证结果与业务调用。身份见 [ADR-0008](../adr/ADR-0008-identity-authentication-and-delegation.md)，数据库/导入见 [ADR-0009](../adr/ADR-0009-dual-database-and-legacy-import.md)，日历模型见 [ADR-0010](../adr/ADR-0010-media-plans-calendar-and-legacy-schedule-import.md)，外部只读与本地 Merge 见 [ADR-0012](../adr/ADR-0012-external-media-readonly-and-local-merge.md)。物理/方言表见 [backend-schema](../migration/backend-schema.md)，所有权见 [service-ownership](service-ownership.md)。

## 1. 通用约定

### 1.1 版本、编码与时间

- 所有对外业务结果带 `schema_version`，首版 `"1.0"`；不兼容的破坏性变更新主版本并拒绝旧调用。新增可选字段为兼容变更。
- DTO 字段使用 `snake_case`；JSON-safe，不包含 ORM 行、SDK 对象、数据库连接或原始 Provider payload。
- 时间：UTC ISO-8601 `YYYY-MM-DDTHH:MM:SS.sssZ`；纯日期 `YYYY-MM-DD`；时区使用 IANA 名称；本地日历展开由 Service 使用 `zoneinfo` 完成。**HTTP v2 投影例外：** 已实现的 `http_api.py` 直接返回 Service DTO 的 Python `datetime.isoformat()` 序列化（`+00:00`、保留微秒），不重写为毫秒 `Z`；见 §10。
- 未知值用 `null` 或 `unknown`，不得用 `0`/空字符串冒充已知；缺失来源时间保持 `null`。
- 载荷上限：notes 16 KiB、单条来源字段值 16 KiB、单响应业务数据 ≤ 256 KiB（分页强制）、错误 details ≤ 8 KiB。超限返回 `invalid_arguments` 或截断并标记 `partial`，不得静默丢字段。

### 1.2 `ServiceRequestContext`

由 HTTP/MCP 入口在认证后构造，Service 只接受它，不从 DTO/模型/Provider 响应中读取身份：

```python
@dataclass(frozen=True, slots=True)
class ServiceRequestContext:
    schema_version: str          # "1.0"
    principal_id: str            # 已认证 actor（本地 user_id 或 system principal）
    principal_kind: Literal["user", "system"]
    authorization_subject_ref: str | None  # 被授权访问的用户数据主体；普通用户默认等于 actor
    delegation_ref: str | None   # 经服务端验证的有效委托记录；用户不得传入
    tenant_id: str               # 当前租户；服务端构造
    scopes: frozenset[str]       # 由认证/授权适配器配置，不来自请求参数
    request_id: str              # 追踪用；不授予权限
    auth_method: Literal["local_session", "oauth", "mcp_oauth2", "trusted_proxy", "service_credential", "test"]
    deadline: datetime | None = None   # 请求级绝对 deadline（UTC），可选
```

固定 scope：

| Scope | 允许 |
|---|---|
| `catalog.read` | 读取公共目录与本主体私有媒体 |
| `catalog.local.write` | 创建私有本地媒体、确认本主体本地媒体的外部身份/合并 |
| `catalog.maintain` | 刷新/附加外部引用、公共实体合并、候选处理、目录维护 |
| `library.read` / `library.write` | 本主体收藏读取 / 写入 |
| `progress.read` / `progress.write` | 本主体进度读取 / 写入 |
| `calendar.read` / `calendar.write` | 本主体日程读取 / 用户确认与修改 |
| `calendar.propose` | 仅创建/修改 Agent 提议，不能确认 |
| `settings.read` / `settings.write` | 本主体设置 |
| `sync.read` | 查看绑定、远端快照、Merge Preview 和回执；外部读取仍须当次 Token 与账户复验 |
| `sync.authorize` | 建立/撤销不含凭据的外部账户元数据绑定 |
| `identity.read` / `identity.manage` | 读取当前登录身份 / 经重新认证关联或解绑 ExternalIdentity；不暴露为一般 Agent 工具 |

未知 scope 忽略（不提升权限）；空 scopes 拒绝一切。`principal_id` 是 actor，不等于资源 Owner；`authorization_subject_ref` 只表达本次有效授权主体，普通用户请求默认等于该 actor，system actor 默认 NULL。`delegation_ref` 只能由可信 Application/Auth 解析并绑定。资源 ACL 必须读取资源行中的 owner，再检查 tenant/owner 与授权 subject、scope 和当前 delegation 是否匹配；任何请求参数中的 user/owner/tenant 都不能指定身份。公共媒体读取还要求 `catalog.read`，公共写要求 `catalog.maintain`。不可见资源返回 `not_found`，可见但无权操作返回 `permission_denied`。系统任务没有用户委托时不得读取用户私有资源。

### 1.3 错误模型

```python
@dataclass(frozen=True, slots=True)
class BusinessErrorDTO:
    category: Literal["invalid_arguments", "permission_denied", "not_found", "conflict",
                      "unsupported", "rate_limited", "upstream_unavailable",
                      "unknown_outcome", "internal"]
    code: str                    # 稳定 machine code
    message: str                 # 安全、可展示；不回显上游 payload/堆栈
    retryable: bool
    details: Mapping[str, JsonValue] | None
    retry_after_seconds: float | None  # 仅 rate_limited
```

固定 `category → code` 清单：

| Category | Codes |
|---|---|
| `invalid_arguments` | `invalid_cursor`、`invalid_media_type`、`invalid_entity_kind`、`invalid_relation`、`invalid_progress_payload`、`invalid_recurrence`、`invalid_setting`、`invalid_provider_filter`、`payload_too_large`、`invalid_request_key` |
| `permission_denied` | `insufficient_scope`、`not_resource_owner`、`account_not_authorized`、`binding_revoked` |
| `not_found` | `media_not_found`、`library_item_not_found`、`library_item_required`、`progress_not_found`、`entry_not_found`、`binding_not_found`、`operation_not_found`、`candidate_not_found` |
| `conflict` | `duplicate_library_item`、`revision_mismatch`、`external_ref_conflict`、`merge_conflict`、`duplicate_binding`、`request_key_reused`、`open_sync_conflict`、`inconsistent_progress` |
| `unsupported` | `unsupported_media_type`、`unsupported_entity_kind`、`unsupported_progress_kind`、`provider_capability_unavailable`、`provider_disabled`、`unsupported_field` |
| `rate_limited` | `provider_rate_limited` |
| `upstream_unavailable` | `provider_unavailable`、`provider_timeout`、`provider_invalid_response` |
| `unknown_outcome` | `sync_operation_unknown` |
| `internal` | `storage_unavailable`、`internal_error` |

`retryable=true` 只用于已证明无副作用的读取类上游瞬时错误与 `rate_limited`；`unknown_outcome` 永远 `retryable=false`，客户端必须用原 `request_key`/`operation_id` 查询，不得换 key 重做。

### 1.4 结果包与分页

Service 层与 MCP 的业务结果共用：

```json
{"schema_version":"1.0","status":"succeeded","data":{},"error":null,"next_cursor":null,"request_id":"..."}
```

**HTTP v2 投影边界（Batch14 F2 决定，见 §10）：** 已实现的 `/api/v2` HTTP 端点不返回上述 envelope，而是直接返回 §2–§9 定义的 endpoint DTO（如 `GET /api/v2/me` 返回 `UserDTO`，`GET /api/v2/library/items` 返回 `{items,next_cursor}`）。前端只能按 endpoint DTO 消费，不得假定 envelope 或第二套转换 DTO。错误体统一为 `{error:{code,current_revision?}}`。

失败时 `status="failed"`，`data=null`，`error` 为 `BusinessErrorDTO`；未知外部结果使用 `status="unknown_outcome"` 且 `error.category="unknown_outcome"`（MCP `isError=true`）。`status` 与 error 必须一致。

分页：`limit` 默认 20、最大 100；`cursor` 不透明、与查询摘要绑定、带过期时间（默认 10 分钟）。本地列表用稳定 keyset（如 `created_at DESC, id DESC`），在线搜索用 Provider 续页 token + 查询摘要；游标篡改/过期/查询变化返回 `invalid_arguments/invalid_cursor`，不静默重开第一页。每次响应最多 100 条，Provider 单源结果最多 `min(limit, 50)`。

### 1.5 写入、幂等与事务

- 所有本地写 DTO 带 `request_key`（1–128 字符，opaque）。业务唯一范围为 `(tenant_id, actor principal_id, authorization_subject_ref, delegation_ref, action, request_key)`；Service 绑定规范化参数摘要：同 key 同摘要返回原结果，同 key 改摘要或跨主体复用返回 `conflict/request_key_reused`。绑定创建在 Provider 验证不可完成时可按 §7.1 重放已完成的同 Provider 结果；此例外不创建写入。`request_key` 不是权限凭据。
- 本地写（Library/Progress/Plan/Activity/Calendar/Settings/本地媒体/合并/同步账本状态）与 `idempotency_records` 在所选 SQLite 或 PostgreSQL 后端的一笔事务中提交。
- Service 是事务边界：Repository 不自行提交；一个公开 Service 方法最多开启一个本地事务。**事务内不得发起外部网络请求**；Provider 搜索/详情与账户投递在事务外完成，再以新事务持久化结果。
- 乐观并发：可更新行带 `revision`；请求必须带 `expected_revision`（创建用 `0`）。不一致返回 `conflict/revision_mismatch`，附当前 revision，不覆盖。
- Service 方法为 `async`，Repository Port 为同步、短事务；长导入/备份使用线程或独立维护进程，不阻塞请求循环，不持有事务等待网络。

### 1.6 Repository / Port 边界

Service 只依赖业务 Port；实现位于 `otakuneko_infrastructure`，通过组合根注入。接口最小集（签名级）：

```pythoclass BangumiOAuthApplication(Protocol):    # Application/Auth; no token persistence
    async def start(self, principal, callback_uri) -> AuthorizationStart: ...
    async def callback(self, principal, state, code) -> OneTimeClientCredential: ...

class AccountConnectorPort(Protocol):     # Provider adapter; reads only
    def descriptor(self) -> ConnectorDescriptor: ...
    async def verify_credential(self, credential) -> VerifiedExternalAccount: ...
    async def read_collection_page(self, request) -> RemoteCollectionPage: ...

class SyncRepository(Protocol):           # account metadata / immutable snapshots / merge facts
    ...```

`MediaRow`/`LibraryItemRow` 等是 Infrastructure 内部行类型，**不是**公开 DTO；Service 负责行↔DTO 映射与版本检查。实现不得让公开 DTO 继承 ORM 基类或携带懒加载关系。

## 2. Media Catalog DTO 与查询

```python
MediaSummaryDTO = {
  "media_id": str, "media_type": str, "entity_kind": str,
  "title": str, "original_language": str | None, "release_year": int | None,
  "is_private": bool, "title_source": str | None,
  # title_source 是 Provider ID；无 Provider 的本地媒体为 "local"
  # 以下为可选搜索投影，仅 GET /catalog/local-search 的 items[] 填充；
  # 详情/关联等其它 MediaSummary 场景不设置（JSON 中为 null）。
  "cover_url": str | None, "display_title": str | None,
  "community_rating": RatingDTO | None, "bangumi_id": str | None,
}
TitleDTO = {"title": str, "language": str | None, "title_type": str, "is_primary": bool,
            "source": str, "source_updated_at": str | None, "observed_at": str}
ExternalRefDTO = {"provider": str, "entity_type": str, "external_id": str, "url": str | None}
SourceValueDTO = {"provider": str, "field": str, "value": JsonValue, "value_type": str,
                  "fetched_at": str, "source_updated_at": str | None,
                  "persisted": bool, "freshness": Literal["fresh","stale","unknown"]}
ImageDTO = {"provider": str, "image_kind": Literal["poster","backdrop","cover","thumbnail"],
            "url": str, "fetched_at": str, "persisted": bool}
RatingDTO = {"provider": str, "score": float, "scale_min": float, "scale_max": float,
             "vote_count": int | None, "fetched_at": str, "source_updated_at": str | None,
             "freshness": ...}
RelationDTO = {"relation_type": str, "direction": Literal["outgoing","incoming"],
               "ordinal": int | None, "media": MediaSummaryDTO}
ProviderStatusDTO = {"provider": str,
                     "status": Literal["ok","partial","unavailable","rate_limited","timeout","unsupported"],
                     "error_category": str | None, "error_code": str | None,
                     "retry_after_seconds": float | None}
MediaCandidateDTO = {"candidate_kind": "provider_candidate", "provider": str,
                     "entity_type": str, "external_id": str, "media_type": str,
                     "entity_kind": str, "title": str, "language": str | None,
                     "release_year": int | None, "score": float | None}
SearchItem = {"kind": "media", "media": MediaSummaryDTO} | MediaCandidateDTO
SearchResultDTO = {"query": str, "items": list[SearchItem], "next_cursor": str | None,
                   "providers": list[ProviderStatusDTO], "partial": bool, "fetched_at": str}
MediaDetailsDTO = {"media": MediaSummaryDTO, "resolved_from_media_id": str | None,
                   "titles": list[TitleDTO], "external_refs": list[ExternalRefDTO],
                   "source_values": list[SourceValueDTO], "ratings": list[RatingDTO],
                   "images": list[ImageDTO], "relations": list[RelationDTO],
                   "library_item_id": str | None}
```

Catalog 为每个 Provider 保留其来源标题和主标题更新时间。`canonical_title` 选择最近一次成功观测到的 Provider 主标题；同一观测时间按 `provider_id` 字典序升序选择。`title_source` 表示当前 Canonical Title 的来源，`TitleDTO.observed_at` 表示本地观测时间，`source_updated_at` 表示 Provider 报告的更新时间（可能未知）。来源标题不参与媒体身份合并。

`SearchRequestDTO`：`query`（1–200 非空）、`media_types`/`entity_kinds`/`languages`（各 ≤8，空集=不限）、`providers`（≤5；显式未知 provider → `invalid_arguments/invalid_provider_filter`，显式禁用 → `unsupported/provider_disabled`）、`include_private`（默认 `false`，仅含调用者私有）、`limit`、`cursor`。

`GetMediaRequest`：`media_id`、`include`（`images`/`titles`/`relations`/`sources`/`ratings`，默认 `images`+`titles`）、`language`（仅影响标题返回，不改变身份）。`library_item_id` 仅当所有者已有收藏时返回。

## 3. MediaCatalogService

```python
class MediaCatalogService:
    async def search(self, ctx, request: SearchRequestDTO) -> SearchResultDTO: ...
    async def get_media(self, ctx, request: GetMediaRequest) -> MediaDetailsDTO: ...
    async def get_relations(self, ctx, media_id: str) -> list[RelationDTO]: ...
    async def create_local_media(self, ctx, request: CreateLocalMediaRequest) -> MediaDetailsDTO: ...
    async def confirm_local_media(self, ctx, request: ConfirmLocalMediaRequest) -> MediaDetailsDTO: ...
    async def resolve_candidate(self, ctx, request: ResolveCandidateRequest) -> MediaDetailsDTO: ...
    async def refresh_media(self, ctx, request: RefreshMediaRequest) -> MediaDetailsDTO: ...
```

`CreateLocalMediaRequest`：`media_type`、`entity_kind`（默认 `work`）、`title`（1–512）、`original_language`、`release_year`、`request_key`。仅 `catalog.local.write`；创建 `visibility='private'`、owner-only 的媒体，**不允许携带外部引用**；媒体类型/实体粒度必须在词表中。

`ConfirmLocalMediaRequest`：`local_media_id`、`external_ref`（`provider/entity_type/external_id`）、`merge_policy`（`fail_on_conflict` | `prefer_target` | `prefer_local`，默认 `fail_on_conflict`）、`request_key`。行为：

1. 解析外部引用：已绑定 → 得公共实体；未绑定 → 必须由该 Provider 的 **Lookup Detail / Archive Import** 提供规范化 `media_type/entity_kind/titles` 才能创建公共实体并绑定引用；search-only 结果仅用于展示/候选，未绑定引用返回 `unsupported/provider_capability_unavailable`，不凭客户端或搜索摘要字段创建半实体。Provider 不具备所需能力 → 不伪造实体。
2. 目标与本地媒体不同时执行**私有→公共合并**：本地媒体 `lifecycle='merged'`、`merged_into_media_id=target`；Library/Progress/Calendar 引用重指向目标。两侧都有 Library/Progress 时：默认 `fail_on_conflict` 返回 `conflict/merge_conflict` 并在 details 列出冲突字段；`prefer_target` 保留目标值并保留本地标签的并集、保留本地 notes 仅在目标为空时；`prefer_local` 用本地值覆盖目标（仅限所有者自己的 Library/Progress，不修改公共目录字段）。任何策略都不静默丢标签；notes 两侧不同时按策略选择并写审计事件。
3. 合并必须在单事务内完成并记录 `business_audit_events`；成功后可经旧 `media_id` 解析到目标（最多 8 跳）。私有媒体的标题/来源值不复制到公共实体。
4. 合并后再对旧 ID 调用读取：返回目标详情并带 `resolved_from_media_id`；对旧 ID 写入返回 `media_not_found`（客户端刷新到目标）。

`ResolveCandidateRequest`：`candidate_id`、`decision`（`accept`/`reject`）、`target_media_id`（accept 时可选；缺省用同类型新建公共实体）、`request_key`；要求 `catalog.maintain`。候选 `accepted` 与外部引用写入同事务；重复接受/拒绝幂等。

`RefreshMediaRequest`：`media_id`、`providers`（可选）、`request_key`；要求 `catalog.maintain`。只刷新可持久化字段与评分；失败保留旧值并返回 ProviderStatus；不删除用户数据。

### 3.1 搜索与跨来源行为

`SearchRequestDTO.query` 经 NFKC、casefold 与空白折叠后，对规范化主标题及别名做 literal substring 匹配；`%`、`_`、引号等字符按普通输入处理，不解释为 SQL/全文查询语法。查询短于三个 Unicode 字符仍受支持。

1. 先查本地索引：公共媒体 +（`include_private` 时）调用者私有媒体；精确外部引用命中的 Provider 结果映射为已确认 `media` 项，不重复候选。
2. 本地结果先分页；本页未满时，按剩余容量为 `registry.select(...)` 选出的已启用 Provider 轮转分配配额，本页获得配额的 Provider 并发查询，最多 5 个。小 `limit` 下未获配额的 Provider 保留原游标，后续页继续轮转；只有已返回给调用方的来源页才推进游标，不丢弃超出本页容量的候选。总 deadline 默认 3000 ms（配置 500–10000），单源超时 `min(剩余, 2000ms)`；每个 Provider 每页最多 1 次请求、不自动重试除 429 按 `Retry-After`（且不超总 deadline）外的瞬时失败。
3. 排序稳定：已确认内部结果按（标题精确/前缀/其它匹配等级、媒体 ID）在前；候选按（配置的 provider priority、Provider score 降序、provider_id、external_id）。不按“标题相似”自动合并或去重不同 Provider 的候选。
4. 某来源失败只影响该来源：其 `ProviderStatusDTO` 标记 `unavailable`/`rate_limited`/`timeout`，`partial=true`；不得把 partial 当全覆盖，不得让失败阻塞本地结果。显式请求的 Provider 全部失败仍返回本地结果 + 状态。
5. Provider 返回的字段/摘要必须归一化且有界；原始 payload、内部 API URL、凭据不进入 DTO/日志/事件。超出 StoragePolicy 允许持久化的字段只在本次响应可见（`persisted=false`），不落库。
6. 搜索不自动持久化候选；`media_match_candidates` 仅在显式确认/维护动作或同步解析时写入。

### 3.2 本地媒体与公共可见性

- 私有媒体默认 owner-only；任何公共查询/关系展开都不得返回私有实体的 ID/标题/来源值。私有实体与公共实体的关系仅所有者可见。
- 本地媒体不因刷新、Provider 禁用、来源删除而消失；可随时读取/收藏/写进度。
- 公共媒体合并（`merge_media`）在上述冲突规则下可跨所有者重指向；本轮**没有实际消费者**，不在 Batch11 实现，契约保留但不得提供未测试的维护 API。私有→公共合并在 11-C 实现（依赖 11-B 的 Library/Progress/Calendar 能力就绪）。

## 4. Provider 能力、Registry 与存储策略

### 4.1 描述符与注册

```python
@dataclass(frozen=True, slots=True)
class StoragePolicy:
    policy_id: str
    persist_normalized_fields: bool          # false = 只能用于当前响应
    allowed_field_names: frozenset[str]      # 空集且 persist_ratings=false 表示不持久化
    persist_ratings: bool
    cache_ttl_seconds: int                   # 0 = 不缓存
    max_retention_days: int | None           # None = 仅受策略版本约束
    attribution_text: str
    attribution_url: str | None

@dataclass(frozen=True, slots=True)
class ProviderDescriptor:
    provider_id: str
    provider_version: str
    media_types: frozenset[str]
    entity_kinds: frozenset[str]
    languages: frozenset[str]                # 空集 = 不按语言限制
    capabilities: frozenset[Literal["lookup_search","lookup_detail","catalog_import","account_connector"]]
    auth_kind: Literal["none","api_key","oauth_user"]
    min_account_scopes: tuple[str, ...]
    storage_policy: StoragePolicy
    default_timeout_ms: int                  # 500–5000
    max_results_per_page: int                # <= 50
    enabled_by_default: bool = False         # 固定 false；仅可信配置可启用
```

Registry：显式代码注册 + 可信配置。启动时校验：`provider_id` 唯一、descriptor 声明的能力与实际绑定的对象一致（声明 `catalog_import` 就必须提供 importer，不允许空方法）、启用项具备所需凭据配置、存储策略/限流存在。失败拒绝启动，不回退为“部分可用”。

### 4.2 能力 Protocol

```python
class CatalogLookup(Protocol):
    async def search(self, request: ProviderSearchRequest) -> ProviderSearchResult: ...
    async def get_entity(self, request: ProviderDetailRequest) -> ProviderEntity: ...

class CatalogImport(Protocol):
    async def open_import(self, request: ProviderImportRequest) -> ProviderImportSession: ...

class AccountConnector(Protocol):
    def descriptor(self) -> ConnectorDescriptor: ...
    async def verify_credential(self, credential) -> VerifiedExternalAccount: ...
    async def read_collection_page(self, request: CollectionPageRequest) -> CollectionPage: ...
```

- Bangumi OAuth and local Session binding belong to the trusted Application/Auth adapter, not the provider-neutral Business Core. The application client secret is trusted configuration; the exchanged user access token is returned once to the authenticated client and supplied only in a protected per-request channel. Refresh tokens are discarded. See ADR-0012.
- ConnectorDescriptor declares provider, provider/mapping versions, readable field names, required read scopes and storage policy. There is no writable_fields property and no write/remote-operation query method.
- CollectionPageRequest includes binding_ref, a transient credential excluded from repr, cursor and bounded limit. CollectionPage includes normalized entries, cursor and completeness. Snapshot and preview persistence are owned by the business service/repository, not the provider adapter.
- Public application-level keys are separate trusted configuration and may be used only for public read capabilities. They cannot satisfy account identity verification or private reads.

All Provider errors are normalized to safe ProviderError codes. Adapters do not return raw JSON or raw SDK exceptions. Secret canaries must remain absent from DTO, repr, SQL, logs, Trace and model projections.
### 4.3 存储执行

MediaCatalogService/Repository 写入来源值前必须校验 `StoragePolicy`：字段名在 `allowed_field_names` 且 `persist_normalized_fields=true`，评分需 `persist_ratings=true`，否则拒绝持久化（响应仍可返回，标记 `persisted=false`）；已有值在策略收紧时由维护任务按保留规则移除该来源值，但保留身份引用与用户数据。`freshness` 按 `fetched_at + cache_ttl_seconds` 计算；没有 `fetched_at` 为 `unknown`。

## 5. MediaLibraryService

```python
class MediaLibraryService:
    async def list_items(self, ctx, request: ListLibraryRequest) -> LibraryPage: ...
    async def get_item(self, ctx, library_item_id: str) -> LibraryItemDTO: ...
    async def add_item(self, ctx, request: AddLibraryItemRequest) -> LibraryItemDTO: ...
    async def update_item(self, ctx, request: UpdateLibraryItemRequest) -> LibraryItemDTO: ...
    async def remove_item(self, ctx, request: RemoveLibraryItemRequest) -> None: ...
```

DTO：

```python
LibraryItemDTO = {"library_item_id": str, "media": MediaSummaryDTO,
                  "status": Literal["planned","in_progress","completed","on_hold","dropped"],
                  "rating": int | None, "notes": str | None, "tags": list[str],
                  "source": Literal["local","import","agent","merge"], "revision": int,
                  "created_at": str, "updated_at": str, "media_title": str,
                  "custom_title": str | None, "media_title_source": str | None,
                  "pinned": bool}
```

规则：

- `add_item`：`media_id` 必须对当前主体可见（公共或自有私有）；`status` 默认 `planned`；`rating ∈ [0,10]` 或 NULL；notes ≤16 KiB；tags ≤32、每个 1–64 字符，按 `tag-norm-v1` 去重并保留显示名。已存在同 `(tenant, owner, media_id)` → `conflict/duplicate_library_item`（同 request_key 重放返回原结果）。`source` 由 Service 按可信写入路径设置：直接 HTTP/MCP 用户写为 `local`，Account Sync 用户确认的本地合并为 `merge`，受信 Agent Adapter 写为 `agent`；公开 DTO 不接受客户端指定。
- `update_item`：必须带 `expected_revision`；只有请求中出现的字段被修改；`rating`/`notes` 显式 `null` 清除；`status` 不可为 null；tags 全量替换；返回新 revision。冲突不自动重试。
- `custom_title` 是当前用户 Library 项目的可选标题；非空值覆盖该用户的显示标题，`null` 清除覆盖并回退到 Catalog Canonical Title。来源刷新只更新 Catalog，不覆盖本地标题；使用覆盖时 `media_title_source` 为 `local`。
- `pinned` 是当前用户 Library 项目的本地 UI 偏好（收藏置顶），默认 `false`；`update_item` 只接受布尔值，切换会使 revision+1，但不产生新事件类型，也不影响 Library 归属或其他用户。
- `remove_item`：必须带 `expected_revision`；删除 item 与标签关联，不删除媒体、进度、日历（进度由 ProgressService 显式删除）。
- `list_items`：可按 status/tag/media_type/媒体标题关键词过滤，按 `created_at DESC, library_item_id DESC` keyset；仅返回当前主体数据；跨用户/租户一律 `not_found`（即使 ID 已知）。
- 收藏来源不随快照读取改写；外部条目只能在用户对绑定 Preview 的具体 selection 完成可信确认后，由 §7 的本地 commit 创建或更新。

## 6. ProgressService

```python
class ProgressService:
    async def get_progress(self, ctx, media_id: str) -> ProgressViewDTO: ...
    async def set_record(self, ctx, request: SetProgressRequest) -> ProgressRecordDTO: ...
    async def set_unit_states(self, ctx, request: SetUnitStatesRequest) -> ProgressRecordDTO: ...
    async def delete_record(self, ctx, request: DeleteProgressRequest) -> None: ...
```

```python
ProgressRecordDTO = {"progress_id": str, "media_id": str, "kind": str, "unit_kind": str | None,
                     "payload": dict, "revision": int,
                     "last_source": Literal["local","import","agent","merge"], "updated_at": str}
ProgressViewDTO = {"media_id": str, "records": list[ProgressRecordDTO],
                   "unit_states": list[{"unit_media_id": str, "unit_kind": str,
                                        "state": str, "position": dict | None, "updated_at": str}],
                   "derived": {"episodic_episode_watched": int | None,
                               "episodic_volume_watched": int | None}}
```

- 进度写入要求当前主体已有该媒体的 Library item，否则 `not_found/library_item_required`；同一事务不隐式修改 Library 状态（完成与否由用户/上层决定）。
- `set_record`：`kind` 必须为已注册且 active；`episodic` 必须带 `unit_kind ∈ {episode,volume,chapter}`，其他 kind 的 `unit_kind=null`；`expected_revision=0` 创建，缺行时非 0 → `not_found`，行存在而 0 → `conflict/revision_mismatch`。
- payload 按 `payload_version=1` 的 JSON Schema 校验：`episodic` 为 `{"watched_count": int>=0, "total_units": int>0 | null}`；`completion` 为 `{"completed": bool}`；`reading` 为 `{"unit": "page"|"chapter"|"percent", "position": number>=0, "total": number>0 | null}`，percent 的 position ∈ [0,100] 且 total 必须 null。非法 → `invalid_arguments/invalid_progress_payload`；`reserved`/未知 kind → `unsupported/unsupported_progress_kind`。
- 单元状态：`units` ≤ 200 条；每个 `unit_media_id` 必须通过 `media_items` 的 `contains` 关系属于该媒体，`unit_kind` 与单元 `entity_kind` 一致，否则 `invalid_arguments/invalid_relation`；只接受已存在单元，不创建虚构 episode/chapter。
- 一旦某 `(media, unit_kind)` 存在单元状态，`episodic.watched_count` 为派生值：以 `state='watched'/'read'` 计数覆盖；请求 payload 中不同值 → `conflict/inconsistent_progress`。无单元状态时允许手工计数。`set_unit_states` 在同事务重算并写回计数。
- 未知总量保持 `total_units=null`，不写百分比；`reading.total` 只对 edition 的已知页/章数有效，跨版本不比较。
- `delete_record` 必须带 `expected_revision`；删除记录与对应 `unit_kind` 的单元状态（同一事务），不影响 Library。
- 被确认的本地合并写进度时 `last_source='merge'`，遵循同一 payload/单位规则；无法无损映射或未选择的远端字段不写。

## 7. Read-only Account Connection and Local Merge Service (v2)

The provider connection service verifies and reads an external account. Merge Service owns local preview, selection, trusted confirmation and local commit. Provider read and local writes are separate operations. No contract below permits a provider business write.

```python
class AccountSyncService:
    async def register_binding(self, ctx, provider, credential) -> BindingDTO: ...
    async def list_bindings(self, ctx) -> list[BindingDTO]: ...
    async def revoke_binding(self, ctx, binding_id) -> BindingDTO: ...
    async def create_remote_snapshot(self, ctx, binding_id, credential, request_key) -> RemoteSnapshotDTO: ...
    async def get_remote_snapshot(self, ctx, snapshot_id) -> RemoteSnapshotDTO: ...

class MediaMergeService:
    async def create_preview(self, ctx, snapshot_id) -> MergePreviewDTO: ...
    async def get_preview(self, ctx, preview_id) -> MergePreviewDTO: ...
    async def save_selection(self, ctx, request) -> MergeSelectionDTO: ...
    async def issue_confirmation(self, ctx, preview_id, selection_ids, operation_key) -> str: ...
    async def commit(self, ctx, preview_id, selection_ids, confirmation_ref, request_key) -> MergeReceiptDTO: ...
    async def get_receipt(self, ctx, operation_id) -> MergeReceiptDTO: ...
    async def get_receipt_by_key(self, ctx, request_key) -> MergeReceiptDTO: ...
```

### 7.1 Credential and binding contract

- Binding stores local tenant/owner, provider, stable external account ID, status, declared read scope and timestamps only. No credential reference, access token, refresh token or username identity fallback is persisted.
- Binding creation requires Provider identity verification before the first write. A completed request may replay the referenced binding without Provider verification only when the current authenticated actor/subject/delegation resolves the same action and key, and the binding remains owned by the current tenant/owner and has the same provider. Provider verification success still compares the normalized external account ID and rejects key reuse for another account; without verification, the service cannot distinguish another account credential, so it may only return the already existing same-provider binding and performs no write.
- OAuth state belongs to the authenticated local Session, is random, one-use and short-lived. The trusted Application exchanges the authorization code with the configured Provider application credential. It either returns the access token once to the client over the protected callback response or, for the console data-source authorization flow, registers the account binding server-side without exposing the token to the browser; the refresh token is always discarded. The client keeps the access token in volatile memory and supplies it only through a dedicated redacted per-request channel; no normal service DTO, URL, MCP argument or model field carries it.
- Every private read verifies local authentication, binding owner/tenant/status, active delegation and scope, transient credential presence, and the stable account ID returned by the Provider's current-token identity endpoint. Any mismatch fails before snapshot persistence. A username may be used only as an ephemeral Provider route value after the stable ID check succeeds.
- Public Provider API keys are separate trusted deployment configuration. They may authorize public lookup only when the Provider permits it. They never establish a user identity or substitute for a missing user token. Credential-bearing objects suppress values in repr; safe errors use stable codes and exclude exception text, headers and response bodies.
- Private account reads are user-initiated. No background or scheduled private sync exists. Missing/expired credentials require a new authorization flow; there is no shared credential fallback.

### 7.2 RemoteSnapshot

RemoteSnapshotDTO contains snapshot_id, provider, binding_id, external_account_id, observed_at, content_digest, completeness, mapping_version, optional remote_revision/cursor and normalized entries. Snapshot rows are immutable after creation. HTTP snapshot creation and retrieval page `items` with `limit` (default 20, max 100) and a ten-minute opaque `next_cursor` bound to the snapshot; the response body stays within 256 KiB. A failure, incomplete page or unknown cursor never creates a complete snapshot and never implies remote deletion. Snapshot creation updates remote-observation storage only; it cannot change Library, Progress, Plan, Calendar or Activity.

### 7.3 MergePreview and field classifications

MergePreviewDTO binds preview_id/digest, snapshot_id/digest, binding, mapping version, actor/subject/tenant, creation/expiry and per-item field rows. Each row includes internal media_id or unresolved external ref, field, local record ID/type/revision/value, remote value, last confirmed remote baseline, classification and supported action set.

HTTP preview creation and retrieval page `fields` with the same `limit` and cursor rules. Retrieval rechecks the preview owner, tenant, active binding, delegation and expiry. A paged view does not change the preview digest or the set of fields eligible for selection.

Classification is one of equal, remote_changed, local_changed, both_changed, no_baseline, unsupported, local_only, remote_only, mapping_missing, remote_missing, partial_unknown. The planner distinguishes unilateral changes from three-way conflicts. It does not mutate existing business fields. Only a complete snapshot may classify absence; partial snapshots report absence as unknown.

A public snapshot can be saved as remote observation metadata, but creating a preview never updates an existing Library/Progress/Plan field. An unmapped external entry remains mapping_missing until a trusted identity-resolution action provides an internal subject. Titles alone never create identity matches.

### 7.4 MergeSelection and Confirmation

MergeSelection binds actor, authorization subject, tenant, binding, preview/snapshot digests, internal media or exact external reference, field, original local record/revision, permitted choice and request key/digest. Choices are keep_local, use_remote or skip/defer. The caller cannot submit a remote field value; the value is loaded from the bound preview. Same key/same digest replays; same key/different digest returns conflict/request_key_reused.

A trusted UI/approval adapter issues a one-use confirmation fact for the exact selection digest, principal/subject/tenant, preview, local revisions, expiry and operation key. Business Service validates and consumes it. A boolean, client annotation, model response or free-text confirmation is not a confirmation fact. MCP tools do not accept the token or third-party credentials in their arguments; a trusted adapter may pass a server-verified confirmation reference through a protected channel. If that channel is unavailable, merge commit is unsupported for that client.

The confirmation issuer accepts only a direct authenticated user context whose principal equals the authorization subject and has no delegation. The HTTP confirmation route is reserved for the trusted user UI/approval interaction; Harness/MCP does not expose the issuer.

### 7.5 Local commit, decisions and receipts

Commit performs no Provider call. It checks identity/ACL, active binding, preview and snapshot digests, mapping version, trusted confirmation, idempotency digest and every captured local revision. It never rereads a newer revision to approve an old preview; mismatch returns stale_preview.

A short local transaction applies only selected fields and atomically stores the resulting local revision, MergeDecision, confirmed remote baseline/override, per-item receipt and confirmation consumption. Network reads always happen outside this transaction. Batches process each media item atomically and expose parent receipt progress; retries query/resume from receipts without repeating committed items. No distributed transaction or cross-provider exactly-once guarantee is made.

- keep_local leaves the local field unchanged, preserves the actual observed remote value, records the override/decision and does not reopen the same unchanged fact. A later remote change is evaluated against the recorded override.
- use_remote changes only the selected local field and records the resulting revision. It never makes a Provider request.
- skip/defer records the selection/receipt but does not change local data or advance the confirmed baseline; the difference remains eligible for a later preview.
- Initial Progress values may be selected only for a Library item actually created by the same confirmed commit. Existing Progress requires its own explicit selection.
- A lost response is resolved by querying the same operation key or replaying the same request. Do not choose a new key to guess whether a local effect committed.

### 7.6 Retired v1 Account Sync operations

The v1 push_fields, push_patch, apply_remote_changes, automatic pull preferences and provider-side query_operation behaviors are retired. New callers receive unsupported/retired_operation or the method is absent; they never receive a successful no-op. Historical sync operation rows remain read-only audit facts. Pending/unknown historical writes are not resent; old resolved_remote is not proof of a local effect. New callers use create_remote_snapshot, create_preview, save_selection, commit, get_receipt and get_receipt_by_key.

### 7.7 Provider registration

A provider may declare public search/detail, account verification and read-only account snapshot capability independently. Search-only providers need no account API. Unsupported capability returns unsupported/provider_capability_unavailable. Registry is the single trusted source for the descriptor and optional adapter; AccountSyncService does not keep a conflicting provider map. Provider-specific source mapping stays in its adapter.
## 8. CalendarService

```python
class CalendarService:
    async def list_entries(self, ctx, request: ListCalendarRequest) -> CalendarPage: ...
    async def list_broadcasts(self, ctx, request: ListBroadcastRequest) -> BroadcastPage: ...
    async def create_plan(self, ctx, request: CreateMediaPlanRequest) -> MediaPlanDTO: ...
    async def update_plan(self, ctx, request: UpdateMediaPlanRequest) -> MediaPlanDTO: ...
    async def list_plans(self, ctx, request: ListMediaPlansRequest) -> MediaPlanPage: ...
    async def record_activity(self, ctx, request: RecordConsumptionActivityRequest) -> ConsumptionActivityDTO: ...
    async def list_activities(self, ctx, request: ListConsumptionActivitiesRequest) -> ConsumptionActivityPage: ...
    async def create_entry(self, ctx, request: CreateCalendarEntryRequest) -> CalendarEntryDTO: ...
    async def update_entry(self, ctx, request: UpdateCalendarEntryRequest) -> CalendarEntryDTO: ...
    async def confirm_entry(self, ctx, request: EntryDecisionRequest) -> CalendarEntryDTO: ...
    async def cancel_entry(self, ctx, request: EntryDecisionRequest) -> CalendarEntryDTO: ...
```

DTO：`CalendarEntryDTO`（entry_id/media/event_kind/title/starts_at/ends_at/timezone/recurrence_rule/status/revision/confirmed_at/occurrences）、`OccurrenceDTO`（starts_at/ends_at）、`BroadcastSlotDTO`（broadcast_id/media/episode_media/starts_at/ends_at/timezone/kind/status/source_provider/fetched_at）。

规则：

- `list_entries` 查询范围 ≤366 天；默认返回本人 `proposed` 与 `confirmed` 条目，`include_proposals=false` 可只取已确认；跨主体永不返回；`cancelled` 默认不返回。重复规则展开最多 366 次，超出 `invalid_arguments`。
- `list_broadcasts` 只读公共 `broadcast_slots`，来源刷新不改用户条目；广播与用户日程分开返回，ID 空间不同。
- `create_entry`：`user_event` 要求 `calendar.write`；`agent_proposal` 要求 `calendar.propose`（可无 `calendar.write`）；`agent_confirmed` 不可直接创建。`starts_at`/`timezone` 必填；无 `media_id` 时 `title` 必填；`recurrence_rule` 仅接受 `FREQ=WEEKLY` 子集并校验 `BYDAY`/`UNTIL`/`COUNT`。
- `confirm_entry`：只允许 `agent_proposal → agent_confirmed`，要求 `calendar.write` + owner；请求可为 `accept`/`reject`（reject → `cancelled`）并带 `expected_revision`；重复确认同状态幂等，异状态返回 `conflict`。
- `update_entry`：用户事件/提案可按 owner + 对应 scope 更新标题、时间、媒体引用（提议不可改成已确认）；不能通过更新把 `proposed` 变为 `confirmed`。`expected_revision` 必填。
- `cancel_entry`：`confirmed`/`proposed → cancelled`；不删除行；重复取消幂等。
- 外部元数据（Source Airing/Release）不得覆盖 `calendar_entries` 或用户计划；同步、Provider 刷新、远端删除均不修改它们。时区/DST 由 Service 展开，存 UTC 绝对时间；未知时区 → `invalid_arguments`。
- `MediaPlanDTO` 表示用户计划/偏好，不是 CalendarEvent；包含 owner、内部 `media_id`、计划种类、版本化偏好 payload、状态、revision、时间戳。计划 scope 为 `calendar.read`/`calendar.write`；计划可以关联 0..N 日历事件。
- `list_plans` 可选 `media_id`/`status`/`plan_kind`/`limit`；另支持 `scheduled_from`/`scheduled_to`（`YYYY-MM-DD`，含端点，按 `payload.scheduled_date` 过滤）。非法日期、`scheduled_from > scheduled_to` 或 `plan_kind` 长度不在 1..64 → `invalid_media_plan`。
- `create_plan`/`update_plan` 的 `plan_kind="watch"` 计划必须携带合法的 `payload.scheduled_date`（`YYYY-MM-DD`）；缺少或非法 → `invalid_media_plan`。否则该计划会落库但被周视图过滤，无法展示。其他 `plan_kind` 的 payload 形状由各自消费者约定。
- `CalendarEntryDTO` 可选 `media_plan_id`。创建/删除/更新计划不自动删除、移动或确认 Calendar Event；已确认 Event 独立保留。Provider 只写公共播出/发行实体。
- `record_activity` 写入 append-only `ConsumptionActivityDTO`，要求明确 `occurred_at`、媒体/可选单元、activity kind 与单位；request_key 幂等。`ProgressRecordDTO` 是当前进度投影，不会自动回填活动历史。修订/删除已记录活动需独立审计请求。
- 旧 `watch_type`/`watch_day`/`duration` 不直接映射到新 Plan/Event；由一次性 importer 按 ADR-0009 §5 的证据规则映射，不确定行进入 quarantine。

## 9. Users / Settings Service

```python
class UserService:
    async def get_me(self, ctx) -> UserDTO: ...
class SettingsService:
    async def get_settings(self, ctx) -> SettingsDTO: ...
    async def update_settings(self, ctx, request: UpdateSettingsRequest) -> SettingsDTO: ...
```

- `UserDTO`：user_id、display_name、tenant_id、status；不返回凭据、密码哈希或 `ExternalIdentity` 内部安全字段。`user_id` 为稳定本地 UUID；外部登录关系在 `external_identities`，Provider Connection 在独立 `account_bindings`。
- `SettingsDTO`：`settings`（已知键的当前值 + 默认值）、`revisions`（每键 updated_at 或 version）。首版键：`language`、`timezone`、`week_start`、`theme`、`default_media_type`、`provider_preferences`（启用显示偏好，不授予 Provider 访问）、`privacy`（记忆/统计开关，具体语义在 Batch13 由 Memory Service 消费）。未知键/非法值 → `invalid_arguments/invalid_setting`；值有界。
- `update_settings`：patch 只改出现的键；`request_key`；不保存任意 JSON。设置是用户偏好，不是权限/授权来源。

## 10. HTTP / MCP Projection Contract v2 (Batch11-E / Batch12)

HTTP and MCP authenticate at their transport boundary, construct the same trusted ServiceRequestContext and call the same service methods/DTOs. Adapters do not repeat Provider mapping, field comparisons, confirmation or ACL logic. API v2 is a breaking retirement of the v1 remote-write and automatic-pull routes; no compatibility adapter remains.

**HTTP projection (Batch14 F2, binding for the frontend):** the existing `http_api.py` implementation returns the endpoint DTO itself on success — it does not wrap the §1.4 result envelope, and `data`/`status`/`request_id` fields are absent. Successful bodies are exactly the DTOs in §2–§9: `GET /api/v2/me` → `UserDTO`; `GET /api/v2/library/items` → `{items:[LibraryItemDTO], next_cursor}`; `GET /api/v2/catalog/search` → `SearchResultDTO`; `GET /api/v2/settings` → `SettingsDTO`; etc. Timestamps are Python `datetime.isoformat()` strings with `+00:00` and microseconds (not the §1.1 millisecond `Z` form). Pagination cursors stay inside each DTO as `next_cursor`. Failures return `{"error":{"code":...,"current_revision":...}}` and never the `BusinessErrorDTO` envelope; HTTP status codes carry the category. The frontend must consume these shapes directly (no runtime conversion layer) and must not infer session/auth data from bodies. This paragraph records the decided projection boundary; changing it later is a breaking contract change.

For the Batch12 OAuth resource-server path, `mcp_oauth2` is a trusted
sessionless context created only after bearer-token verification and local
Identity Service mapping. Identity mapping is repeated for each tool call;
`check_context_access` also confirms that the local user remains active before
checking resource ownership. This path does not create or reuse a browser
session. Delegated system identities continue through the ordinary live grant
lookup.

| Method + path | Business Service / operation |
|---|---|
| GET /api/v2/catalog/search | MediaCatalogService.search |
| GET /api/v2/catalog/media/{media_id} | MediaCatalogService.get_media |
| GET /api/v2/catalog/media/{media_id}/broadcasts | MediaCatalogService.list_source_airings |
| POST /api/v2/library/media | LibraryService.create_local_media |
| GET /api/v2/library/items | LibraryService.list_items |
| POST /api/v2/library/items | LibraryService.add_item |
| POST /api/v2/library/lookup | LibraryService.lookup_media |
| POST /api/v2/catalog/external-refs/materialize | CatalogService.materialize_external_ref (explicit user action; no library item) |
| PATCH /api/v2/library/items/{id} | LibraryService.update_item |
| DELETE /api/v2/library/items/{id} | LibraryService.remove_item |
| GET /api/v2/progress/{media_id} | ProgressService.get_progress |
| PUT /api/v2/progress/{media_id} | ProgressService.set_record |
| POST /api/v2/progress/{media_id}/units/{unit_kind} | ProgressService.set_unit_states |
| DELETE /api/v2/progress/{media_id}/records/{progress_id} | ProgressService.delete_record |
| GET/POST /api/v2/plans | MediaPlanService.list_plans / create |
| GET/PATCH/DELETE /api/v2/plans/{plan_id} | MediaPlanService.get / update / delete |
| GET/POST /api/v2/calendar/entries | CalendarService.list_entries / create_entry |
| PATCH /api/v2/calendar/entries/{entry_id} | CalendarService.update_entry |
| POST /api/v2/calendar/entries/{entry_id}/confirm | CalendarService.confirm_entry |
| POST /api/v2/calendar/entries/{entry_id}/cancel | CalendarService.cancel_entry |
| POST /api/v2/activities | CalendarService.record_activity |
| GET /api/v2/media/{media_id}/activities | CalendarService.list_activities |
| GET/PATCH /api/v2/settings | SettingsService.get_settings / update_settings |
| GET /api/v2/me | UserService.get_me |
| GET /api/v2/account-bindings | AccountSyncService.list_bindings |
| POST /api/v2/account-bindings | AccountSyncService.register_binding (credential only via protected channel) |
| POST /api/v2/account-bindings/{id}/revoke | AccountSyncService.revoke_binding |
| POST /api/v2/account-bindings/{id}/snapshots | AccountSyncService.create_remote_snapshot |
| GET /api/v2/snapshots/{snapshot_id} | AccountSyncService.get_remote_snapshot |
| POST /api/v2/merge-previews | MediaMergeService.create_preview |
| GET /api/v2/merge-previews/{id} | MediaMergeService.get_preview |
| PUT /api/v2/merge-previews/{id}/selections | MediaMergeService.save_selection |
| POST /api/v2/merge-previews/{id}/confirmations | MediaMergeService.issue_confirmation; trusted user interaction only |
| POST /api/v2/merge-previews/{id}/commit | MediaMergeService.commit; confirmation reference only via trusted channel |
| GET /api/v2/operations/{id} | MediaMergeService.get_receipt |
| GET /api/v2/operations/by-key/{request_key} | MediaMergeService.get_receipt_by_key |

Application/Auth endpoints are `POST /api/v2/auth/setup` (loopback only, one-time setup-secret header), `POST /api/v2/auth/sessions/local` (loopback only), `POST /api/v2/auth/sessions` (verified external identity), and `DELETE /api/v2/auth/session` (revoke current session). Browser sessions use a server-side session referenced by an HttpOnly, SameSite=Lax cookie; the cookie is Secure on HTTPS. Unsafe browser requests require exact Host/Origin agreement and CSRF protection. Bearer authorization headers are not accepted by this browser API. An optional `X-Delegation-Ref` is accepted only after IdentityService revalidates the grant. Owner, actor, subject and scopes are never accepted from a request body or query. Non-loopback deployments require direct TLS; local readiness is exposed separately at `/readyz` and does not probe external providers.

Bangumi OAuth uses `POST /api/v2/auth/bangumi/start` and `GET /api/v2/auth/bangumi/callback`. Both require an authenticated local Session, a one-use Session-bound state and a trusted server OAuth client. The standard authorization callback carries its one-use authorization code and state in the callback query; access tokens and application secrets are never URL parameters. The callback exchanges the code server-side, registers the account binding (idempotent for the same provider/account) and answers with a `302` to the console data-source page carrying only a result marker (`provider_authorization=success` or `error_code=...`) under `Cache-Control: no-store` and `Referrer-Policy: no-referrer`; neither the access token nor the refresh token reaches the browser, and the refresh token is discarded. Manually supplied credentials still use the per-request `X-Provider-Credential` channel. Uvicorn access logging is disabled so callback query values are not written to its default access log.

Provider credentials are supplied per request in `X-Provider-Credential` over loopback or TLS; they are not body fields, query values, persistent state or response DTOs. Merge confirmation references use `X-Merge-Confirmation`, not a body boolean. JSON request and response bodies are limited to 256 KiB. Writes use `Idempotency-Key` and canonical request digests. Errors return safe stable codes without stack traces or upstream payloads. No v2 route modifies any remote provider account. OAuth exchange and read-only search may use POST according to endpoint semantics.

Write requests use Idempotency-Key and canonical request digests. Commit confirmation is not a request-body boolean. Errors map to stable HTTP/MCP codes, including stale_preview and confirmation_invalid; no stack or raw upstream error is returned. No v2 route modifies any remote provider account. OAuth exchange and read-only search may use POST according to endpoint semantics.
## 11. 契约示例推演（Batch11-A 设计证据）

以下示例是准入推演，不是已实现/已测试。

### 11.1 无来源本地媒体（11-B）

1. `create_local_media`：`media_type=book, entity_kind=work, title="某自出版小说"` → 私有 `media_id`，无外部引用。
2. `add_library_item(media_id, status=in_progress, rating=8, tags=["2026"])` → Library item；`set_progress(kind=reading, unit=page, position=42, total=null)` → 合法，`total=null` 不伪造百分比。
3. Provider 全部禁用/断网时重复读取 → 仍返回；搜索 `include_private=true` 能命中，`false` 不命中。
4. 另一 owner 用同一 `media_id` 读取/收藏 → `not_found`；不泄漏标题。

### 11.2 新媒体类型（11-C）

词表插入 `podcast` + `entity_kind=work/episode`；Provider 注册一个 search-only Fake（`media_types={"podcast"}`）。`search` 只路由到该 Fake；`create_local_media` 保存成功；`add_library_item` 正常；`set_progress(episodic, unit_kind=episode)` 需先有单元或允许无单元计数。无需修改 Library/Progress/Catalog 分支，无需修改 Core。

### 11.3 Search-only Provider（11-C）

Descriptor 只声明 `lookup_search`。搜索正常工作；但未绑定引用不能创建公共实体：`confirm_local_media` 返回 `unsupported/provider_capability_unavailable`，不凭客户端/搜索摘要字段创建半实体；已绑定的引用仍可关联。`catalog_import` 不可用返回 `unsupported`，不伪造导入成功。

### 11.4 第二 Fake read-only Connector (Pre-E)

注册第二个只读 `AccountConnector`，通过统一 Registry 提供账户验证/快照读取；生成 Snapshot、Preview 并经可信确认修改本地 Library。Search-only Provider 无需账户能力；远端不存在只形成可审阅差异，本地记录保留。

### 11.5 Work / Edition / Season / Episode

图书 Work 与 Edition 是两个内部实体，`edition_of` 关系；页数在 Edition 详情，`reading.total` 只对其有效。动画 Series→Season→Episode 用 `contains`；Library 通常引用 Work/Series，Progress 引用单元。同名小说/电影/电视是不同类型/实体，不按标题合并；跨来源只有确认外部引用后关联。

### 11.6 账户撤销与历史 unknown 写入

旧 Batch11-D 的 push operation 仅保留历史审计；不得按旧状态重投或称为本地合并。新只读快照失败不修改本地状态；本地提交响应未知时使用同一 merge operation receipt 核对，不调用远端写端点。

### 11.7 重复收藏与合并冲突（11-C）

用户先有私有本地条目并收藏，再确认它等于已存在的公共实体；两侧都有 Library item → 默认 `merge_conflict`（列出两个 library_item_id）；`prefer_local` 时保留本地 Library 值、标签并集、目标 notes 为空才取本地 notes；旧 media_id 解析到目标；审计事件记录。`prefer_target` 不丢本地标签。

## 12. 跨服务不变量

1. **身份**：Library/Progress/Calendar/Settings 只引用内部 `media_id`；外部引用只挂在公共媒体上；任何 DTO 不出现 Provider ID 作为业务主键。
2. **权限**：每个 owner-scoped 方法都验证 `(tenant, owner)`；scope 检查与资源 ACL 独立；公共写要求 `catalog.maintain`；`calendar.propose` 不能确认。
3. **幂等**：本地写 + 幂等记录同事务；同 key 改参 `request_key_reused`；外部未知结果不换 key、不自动重投。
4. **一致性**：合并/重指向在单事务内完成；Library item 删除不删除媒体/进度/日程；Provider 刷新/失败不删用户数据。
5. **版本**：所有更新带 `expected_revision`；`0` 仅用于创建；冲突不静默覆盖。
6. **未知语义**：无 total 不写百分比；无来源时间不填时间；部分结果标 `partial`；不把 Mock/搜索摘要当完整来源验收。
7. **依赖方向**：`otakuneko_services` 不导入 FastAPI/ORM/MCP SDK/Harness Core/harness_host/adapters；HTTP/MCP 只调用 Service。架构测试在 11-B 建立，11-C/D 复用。

## 13. 未决与延后（不阻塞编码）

- 公共→公共媒体合并的维护 API：契约保留，本轮无消费者，不实现、不测试，不对外宣称可用。
- Memory 写入/读取生命周期：Batch13 的独立 Memory Service；本文件只固定“设置/权限/来源”边界。
- 旧 Schedule 行的具体归类：代码层已发现星期制度及字段写入路径冲突，不能对所有历史行自动判定。Batch11-F 对指定快照逐行 dry-run；证据不足的行进入 quarantine，最终归类需数据 Owner 审核。
- 真实 Provider 的账户只读端点/身份字段、限流数值与缓存期限：以 Pre-E/11-E 官方核实与实测为准；缺条件记 NOT RUN，不用 Fake 冒充。

## 14. Identity / Authentication Application Contract（Batch11-A2）

业务 Service 不验证密码、OAuth 协议或浏览器 Cookie。Application/Auth 提供 `IdentityService`/认证适配器，把已验证的 `(issuer, stable_subject)` 映射到唯一本地 UUID `user_id`，并在认证后构造 `AuthenticatedPrincipal`。Identity Port 至少表达 `resolve_external_identity`、`create_local_user`、`link_external_identity`、`unlink_external_identity`、`issue_session`、`revoke_session`、`revoke_user_sessions`、`disable_user`；Session 查询只能由服务端 token digest 解析。

`AuthenticatedPrincipal` 的可信字段为 `principal_id`、`principal_kind`、`tenant_id`、`scopes`、`auth_method`、`session_ref` 与可选 `authorization_subject_ref`/`delegation_ref`。普通用户主体默认映射本地 User；系统主体由配置/密钥注册，不能通过 `user_id` 字段伪装。Auth Service 在创建上下文时计算 actor、授权 grant 与目标 service scope 交集；Service 对资源 ACL/授权有效期再次核验。

**Local Single User** 的 Owner 通过本机一次性 setup command/secret 初始化，写入稳定本地 User；默认 loopback-only。受信代理必须显式 allowlist。Browser 使用服务端会话 Cookie（HttpOnly、SameSite，HTTPS 时 Secure）、精确 Host/Origin、CSRF 防护；无任意用户名登录。**Remote** 只信任配置的 IdP/OAuth Provider，执行授权码+PKCE/state/nonce/issuer/audience/redirect 验证。Bangumi OAuth 是可选 ExternalIdentity；不要求每个用户拥有 Bangumi。

`ExternalIdentity(issuer, stable_subject)` 与 `ProviderConnection(provider, external_account_id)` 永远分开。账号 linking 需要当前有效 User Session + 对新身份的验证；重复身份冲突不得自动合并。解绑 ExternalIdentity 不删本地 User/数据；解绑最后一个登录身份前要求替代登录/恢复凭据。Provider profile 快照不能覆盖用户明确更改的 profile。Bangumi 用户 OAuth 按 ADR-0012 由客户端短时内存持有并按请求传入；不保存 Access/Refresh Token。公共查询的 Provider 应用级密钥可作为独立可信配置，不代表用户身份。所有凭据绝不进入 Session、普通业务 DTO、Journal/Event、Trace 或日志（[ADR-0011](../adr/ADR-0011-frontend-held-credentials-byok.md)、[ADR-0012](../adr/ADR-0012-external-media-readonly-and-local-merge.md)）。

建议 Application 路由：`GET /api/v1/auth/providers`、`GET /api/v1/auth/{provider}/start`、精确 redirect callback、`GET /api/v1/auth/session`、`POST /api/v1/auth/logout`、`POST /api/v1/me/identities/{identity_id}/unlink`、受限首启 `POST /api/v1/local-owner/initialize`。首启端点仅在 loopback/setup token/尚无 Owner 三条件同时满足时可调用；初始化后永久关闭。新 API 不提供旧 `/auth/login` 兼容行为。

## 15. Trusted actor / subject / delegation 与后台任务

```text
HTTP/MCP credential -> AuthenticatedPrincipal(actor)
                   -> optional verified DelegationGrant(subject, scope, expiry)
                   -> ServiceRequestContext(actor, subject, delegation, effective scopes)
Harness Tool: Application constructs ExecutionContext with the same trusted refs
                   -> Runtime binds refs into Invocation/Approval/Journal
                   -> Business Service reloads resource owner and revalidates grant
```

委托 grant 必须绑定授权人、subject user、scope 白名单、资源限制（如适用）、签发/到期时间、撤销状态、授权来源与审计 ID。后台 job 保存 grant 引用与初始授权快照；每次派发/恢复重新加载当前 grant。到期/撤销后停止新副作用，existing unknown 只能只读核对或等待人工处置。不能把持久化的 user ID 当作仍有效的授权。

Harness Core 不导入 Identity/User Service、OAuth SDK 或数据库对象。Harness Application 从 `AuthenticatedPrincipal` 创建 Core Contract 的 `ExecutionContext`；`principal_id` 是 actor，`authorization_subject_ref` 与 `delegation_ref` 分别传递。`SessionRef.owner_ref`/Memory reader scope 按授权 subject；Run/Approval/Invocation/Journal 保留 actor 与委托审计。匿名请求不能创建 Run；system actor 仅能调用明确 allowlisted 的系统维护 capability。详细 Core 语义见 [CONTRACTS.md A.9](../../CONTRACTS.md#a9-batch11-身份主体与委托执行)。

## 15. F2 本机 Compose 代理与写操作幂等

本机 Compose 的后端仅接受带前端服务端共享密钥的业务 API 请求。Host allowlist 取自单一 `OTAKUNEKO_PUBLIC_ORIGIN`，该值同时决定 Origin/scheme 校验与 Cookie `Secure` 属性；不读取 `X-Forwarded-Proto`。Provider credential 只允许通过受信本机 loopback 或配置好的本机 HTTPS public origin 代理通道提交。

以下写操作必须提供 `Idempotency-Key`：

- `POST /api/v2/account-bindings`：先只读验证 Provider credential，幂等参数为 `{provider, external_account_id}`，credential 不存入幂等记录；同一 key 和账号返回同一 binding。
- `POST /api/v2/account-bindings/{binding_id}/revoke`：幂等参数为 binding ID；重放不再次修改 revision 或时间戳。
- `POST /api/v2/merge-previews`：幂等参数为 snapshot ID；重放返回原 preview 及 fields，不重新计算或新增记录。

身份授权、幂等记录和对应业务写入在一个数据库事务中完成。同一授权范围、action、key 与规范化参数重放返回同一资源；同 key 配不同参数返回 `409 request_key_reused`。缺失或无效 key 返回 `400 invalid_request_key`。这些语义降低未知结果后的重复写入风险，不代表 exactly-once。

## 16. 媒体数据架构 v2（ADR-0024，2026-11-22）

### 16.1 Provider / Source

- Provider 表示外部身份与领域能力；Source 表示获取方式。`SourceDescriptor(source_id, provider_id, kind: online_api|offline_archive, capabilities, media_types, entity_kinds, priority, default_ttl_seconds, enabled_by_default, label)`；`SourceRegistration(source, lookup, importer)`。
- `source_id` 必须形如 `<provider_id>.<suffix>`；外部身份仍为 `(provider, entity_type, external_id)`，Source 不进入 `media_external_refs` 唯一性。
- `ProviderConfig.disabled_source_ids` 可禁用单个 Source；`build_registry(additional_sources=...)` 注入离线 Archive lookup。

### 16.2 Catalog 查询契约

`CatalogSearchRequest` 新增 `policy: auto|local_preferred|online_preferred|offline_only`（默认 `auto`）；`CatalogSearchResult` 新增 `policy`、`queried_sources`、`skipped_sources`、`partial`、`freshness: fresh|stale|unknown`。`MediaCandidate` 新增 `source_id`。cursor digest 绑定查询条件与策略，跨策略重放返回 `invalid_cursor`。`offline_only` 不产生任何远程请求。

> 2026-11-26（ADR-0029）：跨来源联合搜索不再是 Media 服务对前端/Agent 的核心查询职责；此节保留为内部实现历史与 `GET /api/v2/catalog/search` 有界兼容入口的说明。实际前端与 Agent 入口见 §16.8。

### 16.3 物化与收藏

- `CatalogService.materialize_external_ref(context, ref, *, fallback_title, fallback_media_type, fallback_entity_kind, language) -> MaterializationResult`：以 `library.write` 校验所有权，网络查询在事务外，`(provider, entity_type, external_id)` 唯一；返回 `media`、`source_id`、`created`、`minimal`、`completeness`。
- `MediaCollectionService.collect(...) -> CollectedMedia(media_id, library_item_id, reused_media, materialization, completeness, item)`；对应 `POST /api/v2/library/collect`。
- Agent 侧仅通过 Media MCP `library_collect`（ADR-0034）使用同一用例：需专属 `library.collect` grant、`library-collect-v1` 审批，输出按 `library_add` 最小投影裁剪。
- Merge 的 `mapping_missing` 支持 `use_remote`：commit 前用同一物化器物化，再由逐条事务创建 Library；`remote_missing`（完整快照）支持 `keep_local|remove_local|skip`。

### 16.4 来源值与仲裁

`media_titles.source` 语义为 `source_id`；`media_source_values`/`media_ratings`/`media_images` 主键含 `source_id`。`MediaDetails` 新增 `resolved_fields: ResolvedFieldView(field, value, value_type, source_id, provider, source_updated_at, fetched_at, freshness)`，并按 `field_resolution` 规则确定展示值；`MediaDetails` 各值视图新增 `source_id`。

### 16.5 业务历史

- `BusinessEventService.list_events(context, *, after_sequence, limit≤200, media_id, event_types, recorded_from, recorded_to) -> BusinessEventPage(events, next_sequence)`（owner 隔离）；`list_history(context, media_id, ...)`。
- 事件类型：`library.added|removed|status_changed|rating_changed|tags_changed|notes_changed|custom_title_changed|progress.updated|library.imported`；`source ∈ local|import|merge|agent|sync`；`event_key` 幂等；首次导入 `occurred_at=None`。
- `POST /api/v2/library/collect`、`GET /api/v2/library/history` 与 MCP `library_history` 均以 owner 上下文为唯一边界。

### 16.6 新增服务与权限

| Service | 位置 | 权限 |
|---|---|---|
| `MediaCollectionService` | `otakuneko_services/media_collection.py` | `library.write`；Agent MCP 入口 `library_collect`（ADR-0034）需专属 `library.collect` grant + `library-collect-v1` 审批 |
| `BusinessEventService` | `otakuneko_services/business_events.py` | `library.read`（owner 隔离） |
| `LibraryQueryService` | `otakuneko_services/library_query.py` | `library.read` |
| `InterestFoundationService` | `otakuneko_services/interest_foundation.py` | 复用 `LibraryQueryService` / `BusinessEventService` / `CatalogService` 的读取权限；不调用 LLM |
| `BusinessJobService` / `ArchiveDatasetService` | `otakuneko_services/business_jobs.py` / `archive_datasets.py` | `catalog.manage`（仅本地 owner 服务端；MCP/Agent 不获得） |
| `ArchiveIndexLookup` | `otakuneko_infrastructure/archive_index.py` | Source `bangumi.archive`，无用户凭据 |

普通用户不获得 `catalog.maintain`；受信物化只通过上述应用层用例执行。

### 16.7 MCP 目录投影

`GET /api/v2/mcp/servers`（登录会话；无写能力）返回后端可信 Registry 的实时发现结果：

- `core`：`available`（Harness 适配层可导入）、`business_mcp_configured`（部署是否配置内置 Media MCP：`OTAKUNEKO_MCP_INTERNAL_URL` 与 `OTAKUNEKO_MCP_INTERNAL_SECRET` 同时存在）、`server_id`（内置 Media MCP 的 id，未配置时为 `null`）。
- `servers[]`：`server_id`、`origin ∈ builtin|third_party`、`status ∈ connected|connecting|disconnected|error`、`name`、`description`、`version`、`icon`、`tools`（`null` 表示未知，否则为 `{name, title, description, read_only}[]`）、`tool_count`（`null` 或真实数量，`tools/list` 为空数组时为 `0`）、`sections`（来自 MCP 自身的 `otakuneko://ui/manifest`，未提供时为 `null`）、`manifest_invalid`、`error_code`、`last_success_at`。
- `providers[]`：`provider`、`version`、`enabled`、`capabilities`、`sources[]`（`source_id`、`label`、`kind`、`capabilities`、`priority`、`default_ttl_seconds`）。
- `GET /api/v2/mcp/servers/{server_id}/resources?uri=`（登录会话）代理读取该服务 manifest 中声明的 MCP Resource；未声明返回 404 `resource_not_declared`，目录不可用返回 503 `catalog_unavailable`，成功返回 `{server_id, uri, resource}`。

服务身份、连接配置、来源类型与凭据只来自后端可信 Registry（内置 Media MCP 配置或 `OTAKUNEKO_MCP_SERVERS_FILE`）；名称、描述、版本、工具与页面声明来自 MCP 自身发现。发现受超时与 TTL 缓存约束（5s/30s），失败时 `tools`/`tool_count` 为 `null`，历史缓存不会作为当前可调用工具展示。该接口不返回内部 MCP URL、secret 或第三方 bearer token，也不提供运行时写配置；Core 能否实际调用由服务端 grant 决定，前端只展示目录。

### 16.8 前端查询分工与 Source 依赖投影（2026-11-26，ADR-0029）

跨来源职责拆分后，前端与 Agent 的实际入口与职责：

| 流程 | 入口 | 语义 |
|---|---|---|
| 本地目录搜索 | `GET /api/v2/catalog/local-search`（`CatalogService.search_local`） | 只查本地 Catalog；HTTP owner 请求含本人私有条目，不访问任何外部 Source、不隐式物化、不写本地。`items[]` 在基础 `MediaSummary` 上附带批次投影字段 `cover_url`、`display_title`、`community_rating`（含 `provider`/`vote_count`）、`bangumi_id`；字段为可选，未命中时为 `null`，同一 `MediaSummary` 在详情/关联接口中不填充这些字段。Media MCP 的 `media_search` 复用同一本地搜索但保持 public-only（私有经 `library_list`），且 MCP 投影为显式字段集，不受新增字段影响。 |
| Bangumi 在线/离线搜索 | `GET /api/v2/bangumi/search?source_id=...`（`BangumiService.search`） | 显式 `source_id ∈ bangumi.public|bangumi.archive`；返回 `status`、`reason`、`items`（含可空 `cover_url`，来自上游 images 的首选 http(s) URL；archive 候选为 `null`）、`partial`、`next_cursor`、`freshness`、`dataset_version`、`source_updated_at`。Archive 不静默回退在线，在线也不返回过期 Archive；不可用时返回空结果与真实 `status/reason`。 |
| Bangumi 候选详情 | `GET /api/v2/bangumi/subjects/{external_id}`（`BangumiService.get_detail`） | 使用稳定外部身份，返回真实来源与 `freshness`；不伪造本地 `media_id`，不显示不存在的本地记录，也不创建本地媒体。 |
| 在线检索来源目录（动态） | `GET /api/v2/catalog/lookup-sources`（`CatalogService.lookup_sources`） | 由 Provider Registry 动态投影 `kind=online_api` 且含 `lookup_search` 的已启用源：`source_id`、`provider_id`、`label`、`priority`、`media_types`、`entity_kinds`、`catalog_persistence_allowed`、`attribution_text`/`attribution_url`；来源启停即时变化，前端不硬编码 Provider 名单。 |
| 通用单平台检索 | `GET /api/v2/catalog/lookup-sources/{source_id}/search?query&limit&language`（`CatalogService.search_source`） | 对任意已启用 `lookup_search` 源执行一次忠实单源查询，把 `ProviderSearchRequest`/`ProviderSearchPage` 无损投影为 `{source_id, provider_id, items[{source_id, provider_id, external_id, entity_type, media_type, entity_kind, title, original_title, language, release_year, score, cover_url}], next_cursor, partial, fetched_at, source_updated_at, catalog_persistence_allowed, attribution_text, attribution_url}`；不合并多源、不做服务端联合搜索（ADR-0029）。`query` 1–200、`limit` 1–50（默认取 Provider `max_results_per_page`）；未知/无能力源返回 `unknown_source`/`provider_capability_unavailable`，停用源返回 `provider_disabled`，Provider 错误按原 kind 上抛。 |
| Source 状态 | `GET /api/v2/bangumi/sources`（`BangumiService.source_states`） | 每个 Source 返回 `registered/enabled/available/status/reason/capabilities/dataset_version/updated_at/freshness_seconds`，驱动前端来源选项与不可用原因。 |
| 候选加入收藏 | `POST /api/v2/library/collect`（`MediaCollectionService.collect`） | 经受管 Provider 物化后返回本地 `media_id`；重复提交幂等；搜索后 Source 被停用则按当前 gate 拒绝，不使用已失效候选权限。 |
| Agent 收藏在线候选 | Media MCP `library_collect`（`otakuneko.library_collect` 1.0.0，ADR-0034） | 复用 `MediaCollectionService.collect`：先只读 Provider 物化、再写本地 Library；`WRITE` + `library.collect` grant + `library-collect-v1` 审批；语义同 `POST /api/v2/library/collect`（幂等、Source gate、已收藏且新 key 返回 `conflict`）；不接受客户端标题/URL/`source_id`/owner 事实。 |
| 搜索结果收藏态 | `POST /api/v2/library/lookup`（`LibraryService.lookup_media`） | body `{media_ids:[string,...]}`，1–50 个、自动去重；只返回当前 owner 已收藏的条目 `{media_id, library_item_id, status}`，未收藏的 `media_id` 静默忽略；用于搜索卡片「已收藏」徽标，避免逐条请求。 |
| 平台候选显式物化（仅媒体） | `POST /api/v2/catalog/external-refs/materialize`（`CatalogService.materialize_external_ref`） | body `{provider, entity_type, external_id, language?}`；按外部身份 `(provider,entity_type,external_id)` 幂等，已有本地媒体时返回 `created=false`；返回 `{media, source_id, created, minimal, completeness}`；需要 `library.write`；只创建/复用本地媒体，不创建收藏项（收藏仍走 `/library/collect`）；不接受客户端提供的标题等展示信息，展示元数据只来自受管 Provider 或既有快照。 |
| 旧联合搜索（兼容弃用） | `GET /api/v2/catalog/search` | 仅为既有调用保留的有界兼容入口；Media MCP 与新前端不调用，新代码不得依赖；退役计划见实施进度报告。 |

`GET /api/v2/mcp/servers` 的 `otakuneko-bangumi` 项新增只读 `source_dependencies`：

- `provider_id`/`provider_name`、`sources[]`（`source_id`、`name`、`registered`、`enabled`、`available`、`status`、`reason ∈ source_disabled|archive_not_imported|source_needs_configuration|provider_not_registered`、`capabilities`、`detail_path`、`version`、`freshness_seconds`）、`tools[]`（`tool_name`、`source_ids`、`available_source_ids`、`availability ∈ available|partial|unavailable`）。
- 声明依赖 `bangumi.public` 的两个在线工具（`bangumi_api`、`bangumi_reviews`）在仅 Archive 可用时显示不可用；离线能力由 Business API 明确表达，不通过 MCP 工具伪装成在线可用。
