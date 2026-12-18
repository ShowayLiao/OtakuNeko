# P1 阶段报告：统一业务运行状态与 Media MCP 接入

> 阶段：P1（业务运行状态收敛 / Media MCP 瘦客户端化）
> 断言基准：以当前工作区实际代码与真实测试结果为准；未执行项明确标注。

## 1. 本阶段目标

1. 业务后端（HTTP 进程）保持唯一业务运行状态所有者。
2. Media MCP 生产进程不再构造完整 `BackendServices`，改为受信业务客户端。
3. 建立受信内部业务调用接口，区分服务身份、调用者身份与权限交集。
4. 保证 MCP 十个只读工具契约与结果信封兼容。
5. MCP 初始化/连接失败不阻断业务后端；业务后端不可用时返回明确错误。
6. 明确故障隔离与调用生命周期（超时、连接池、取消、重启）。

## 2. 实际完成内容

### 2.1 业务侧只读能力下沉（新增 `otakuneko_services/media_reads.py`）

- 把原 `otakuneko_backend/mcp/catalog.py` 中的业务编排与结果投影整体下沉到业务层：
  - `MediaReadService`：`search / get_detail / get_relations / get_broadcasts / list_library /
    query_library / library_stats / media_batch / history / progress`。
  - 投影函数 `project_search / project_details / project_relations / project_broadcasts /
    project_library_page / project_library_query / project_library_stats / project_media_batch /
    project_history`，输出形状与既存 MCP 结果逐字段一致。
  - `safe_error_code` / `ERROR_MESSAGES` / 错误码别名表一并迁入，供业务内部 API 与 MCP 复用。
- 业务层不导入 mcp SDK（满足 `backend/pyproject.toml` 中 `business-mcp` 可选依赖约束）。

### 2.2 Media MCP 只保留协议适配

`backend/src/otakuneko_backend/mcp/`：

- `catalog.py`：保留结果信封（`MCPToolEnvelope`/`MCPErrorEnvelope`）、`MAX_RESULT_BYTES = 32 * 1024`
  裁剪、`make_tool_result`/`error_tool_result`；新增
  - `MediaReadError`（稳定 code，`safe_error_code` 归一化）；
  - `MediaReads` Protocol（10 个读操作 + `providers_payload`）；
  - `LocalMediaReads`（测试/宿主内注入用，进程内实现）；
  - `MCPReadTools`（只做 `reads.<op>(token, ...)` 调用与结果封装）。
- `tools.py`：`register_read_tools(server, reads: MediaReads)`；工具名、参数 Schema、只读注解、
  structured output 全部保持原样；`MediaReadError` 映射为 `MCPBusinessToolFailure(code)`。
- `server.py`：
  - `create_mcp_app(services, settings, token_verifier, *, personal_dependencies=None, reads=None)`
    支持只注入 `reads`；
  - 生产 `_serve` 的 business 分支不再 `build_services`：改为
    `BusinessApiClient(base_url=internal_api_base_url_from_env(), service_secret=settings.internal_secret,
    audience=internal_api_audience())` → `RemoteMediaReads`；
  - `otakuneko://media/providers` 资源改为经 `reads.providers_payload()` 从业务读取；
  - 新增 MCP 自身 `/healthz`（协议存活），与业务 `/readyz`（业务就绪）区分；
  - personal catalog 保留原注入路径（见 §10 遗留）。
- `business_client.py`（新增）：`BusinessApiClient` + `RemoteMediaReads`
  - 每请求 mint 短时服务身份 token（`mint_internal_token`，principal_id=`otakuneko-media-mcp`，
    audience=`otakuneko-internal-api`）；
  - 调用者原始 bearer 透传（`Authorization: Bearer <caller token>`）；
  - `httpx.AsyncClient` 连接池（max_connections=32、keepalive=16）、
    connect 2s / read 15s 超时、`follow_redirects=False`、**`trust_env=False`**（见 §8）；
  - 5xx/网络/非期望 JSON → `upstream_unavailable`；`ok=false` → 业务错误码；
  - 无重试、无本地数据库回退。

### 2.3 受信内部业务接口（新增 `otakuneko_backend/internal_api.py`）

- 前缀 `/internal/v1`，仅注册 11 条只读路由：
  `POST /catalog/search`、`GET /catalog/media/{media_id}`、`/relations`、`/broadcasts`、
  `GET /library/items`、`POST /library/query`、`GET /library/stats`、`POST /library/media-batch`、
  `GET /library/history`、`GET /progress/{media_id}`、`GET /media/providers`。
- 响应统一 `{"ok": true, "data": ...}` / `{"ok": false, "error": {"code": ...}}`，
  `Cache-Control: no-store`；错误码→HTTP 状态映射固定（401/403/404/400/409/413/503/500）。
- 严格入参校验（未知字段拒绝、长度上限、query 参数类型化），不提供任意方法调用/反射入口。

### 2.4 身份委派与权限交集（`http_api._build_internal_routes`）

内部调用必须同时满足三层校验：

1. **Service Identity**：`x-otakuneko-service` 头必须是有效内部 token
   （`InternalHarnessTokenVerifier`，audience=`otakuneko-internal-api`），且
   `principal_id == otakuneko-media-mcp`，否则 401/403。
2. **Principal Identity**：`Authorization: Bearer <调用者 token>` 必须通过
   `CompositeTokenVerifier`（内部 harness verifier，audience=`config.mcp_internal_url`；
   可选 `OAuthIntrospectionTokenVerifier`）验证；随后 `MCPIdentityMapper.context_for(token)`
   解析出真实用户/系统主体（tenant、delegation、scopes 均来自验证后的 claims）。
3. **Scopes**：沿用既有 `MCPIdentityMapper` 交集规则（user scopes ∩ token scopes ∩ read scopes），
   业务服务内部仍执行原有 `_access(tx, context, "catalog.read"/"library.read"/...)` 检查。

- 未配置 `OTAKUNEKO_MCP_INTERNAL_URL/_SECRET` 时内部路由完全不注册（业务后端正常运行）。
- 内部路由不授予写能力：无 install/uninstall/configure/credential 路由。
- 凭据不进入响应、日志或 MCP 结果。

### 2.5 配置与部署接线

- `BackendConfig` 新增可选 OAuth introspection 配置（`OTAKUNEKO_MCP_ISSUER_URL` /
  `_INTROSPECTION_URL` / `_INTROSPECTION_CLIENT_ID` / `_INTROSPECTION_CLIENT_SECRET`，
  introspection 三项 all-or-none；issuer 可独立存在；secret `repr=False`）。
- `internal_api_base_url_from_env()`：MCP 进程不再读数据库配置，仅用
  `OTAKUNEKO_HTTP_HOST/PORT/TLS_CERTFILE` 推导业务内部地址；`0.0.0.0`/`::` 归一为 `127.0.0.1`；
  非 loopback 且无 TLS 抛错（拒绝明文跨主机调用）。

### 2.6 Media MCP 自描述调整（配合 P5）

- `media_mcp_manifest()` 删除 `sources` / `resource_list` 区块，仅保留 `tools`、`settings`：
  数据源管理已迁至「自定义设置 → 数据与服务 → 数据源」，Media MCP 页面不再重复渲染管理面板。
- `otakuneko://media/providers` 资源仍由 MCP 自身暴露给 Agent；控制台目录 API 不再声明读取该资源
  （`read_declared_resource` 返回 `resource_not_declared`，见 §10）。

## 3. 修改文件及职责变化

| 文件 | 变化 |
|---|---|
| `backend/src/otakuneko_services/media_reads.py` | 新增：业务只读编排与结果投影（唯一实现） |
| `backend/src/otakuneko_backend/mcp/catalog.py` | 重写：信封/裁剪/Protocol/本地与远程适配；业务逻辑移出 |
| `backend/src/otakuneko_backend/mcp/business_client.py` | 新增：受信业务 HTTP 客户端 + `RemoteMediaReads` |
| `backend/src/otakuneko_backend/mcp/tools.py` | 依赖 `MediaReads`；新增 `MediaReadError` 映射 |
| `backend/src/otakuneko_backend/mcp/server.py` | 生产路径移除 `build_services`；`reads` 注入；`/healthz` |
| `backend/src/otakuneko_backend/mcp/descriptor.py` | Media MCP manifest 去 sources 区块 |
| `backend/src/otakuneko_backend/internal_api.py` | 新增：受信只读内部 API |
| `backend/src/otakuneko_backend/http_api.py` | 新增 `_build_internal_routes` 与身份校验接线、客户端释放 |
| `backend/src/otakuneko_backend/config.py` | 新增可选 OAuth introspection 配置；默认 Archive 可信主机补 `raw.githubusercontent.com` |
| `backend/src/otakuneko_services/catalog.py` | `offline_only` 允许离线 Archive、禁止在线 Source（P3 契约） |

## 4. 复用的现有实现

- `mcp/internal_identity.py`（`mint_internal_token` / `InternalHarnessTokenVerifier` / `CompositeTokenVerifier`）。
- `mcp/identity.py`（`MCPIdentityMapper`、`MCP_ACCESS_SCOPE`、scopes 交集规则）。
- `otakuneko_backend/mcp/api.py` 既有结果信封与错误码体系。
- `otakuneko_services/{catalog,library,library_query,business_events,progress}` 既有服务（未改签名）。
- `otakuneko_backend/mcp/descriptor.py` 与 `provider_directory.py` 既有自描述数据。

## 5. 新增/修改契约

1. **业务读接口契约**：内部 API 返回 `{"ok", "data"|"error"}`；MCP 结果形状不变（十个工具逐字段兼容）。
2. **服务身份契约**：`x-otakuneko-service` + 调用者 bearer + 交集 scopes；服务 ID 固定
   `otakuneko-media-mcp`；audience 固定 `otakuneko-internal-api`（逻辑值，不做 host/port 耦合）。
3. **失败语义**：业务不可用/超时/非期望响应 → MCP `upstream_unavailable`；业务错误码按
   `safe_error_code` 归一后透出；MCP 不回退到本地数据库。
4. **资源契约**：MCP resources 由业务数据生成；页面 manifest 只声明控制台渲染区块。

## 6. 数据库迁移情况

- 本阶段无迁移变更（P1 不引入新表/新列）。

## 7. 测试命令及真实结果

执行环境：`backend/`，`uv run --locked python`（Python 3.13.5，`backend/.venv`）。

| 命令 | 结果 |
|---|---|
| `python -m pytest tests/backend/contracts/test_mcp_projection.py contracts/test_mcp_mapping.py unit/test_mcp_page_manifest.py unit/test_provider_directory.py security/test_mcp_delegation.py integration/test_mcp_server.py integration/test_mcp_internal_harness.py integration/test_internal_business_api.py integration/test_mcp_production_path.py integration/test_mcp_directory_api.py integration/test_mcp_catalog.py integration/test_browser_agent_media_tools.py acceptance/test_personal_standalone.py architecture -q` | **83 passed, 1 skipped**（skip = PostgreSQL DSN 未配置），54.5s |
| `python -m pytest tests/backend/integration/test_archive_datasets.py tests/backend/unit/test_archive_index.py`（p3 交付，Lead 复跑基线） | 41 passed（p3 报告） |
| `python -m pytest tests/backend/unit/test_media_search.py integration/test_catalog_routing.py security/test_catalog_scope.py -q` | **22 passed, 1 skipped**（验证 `offline_only` 改动无回归） |
| `python -m ruff check src/otakuneko_backend src/otakuneko_services <改动测试>` | All checks passed |
| `python -m mypy --strict src/otakuneko_backend/internal_api.py src/otakuneko_backend/config.py src/otakuneko_services/media_reads.py` | Success: no issues found in 3 source files |

新增测试覆盖：

- `tests/backend/integration/test_internal_business_api.py`：内部 API 提供 owner 数据、跨用户隔离、
  外来 service token 403、缺 service 头 401、伪造调用者 401、未授权路由 404；
  无共享 secret 时不注册内部路由。
- `tests/backend/integration/test_mcp_production_path.py`：生产 `_serve()` 调用 `create_mcp_app`
  时 `services is None` 且 `reads` 为 `RemoteMediaReads`；`build_services` 被触达即失败；
  无任何 verifier 时 fail-closed；内部地址推导三态（loopback 归一、非 loopback 无 TLS 拒绝、有 TLS 用 https）。

## 8. 安全与并发处理

- **身份**：服务身份与用户身份分离；用户/tenant 只来自验证后的委派上下文，不接受调用方提交的
  owner_id/tenant_id/scope。
- **权限**：内部 API 只读、最小 scope；数据集管理/配置/凭据接口不在内部 API 暴露。
- **传输**：非 loopback 无 TLS 直接拒绝；`follow_redirects=False`；不信任代理环境（`trust_env=False`，
  本机 `NO_PROXY` 含 `[::1]` 会导致 httpx 解析失败，见下）。
- **超时/取消**：connect 2s、read 15s；无自动重试；MCP 侧取消不会自动重试未确认的调用。
- **连接复用**：单例 `AsyncClient`，应用 lifespan 结束时 `aclose()`。
- **隔离**：MCP 初始化失败不阻断 HTTP 业务后端（内部路由与 MCP 进程完全解耦）；
  MCP 停止后前端检索/收藏管理不受影响（同进程内业务服务独立）。
- **已知本机陷阱**：`NO_PROXY` 含 `[::1]` 时 httpx 0.28.1 抛 `Invalid port: ':1]'`，
  所有内部 loopback 客户端必须 `trust_env=False`（已修复并写入测试）。

## 9. 兼容性影响

- MCP 十个工具：名称、参数 Schema、只读注解、结果字段、32KB 裁剪与错误码保持兼容。
- 内部 API 为新增能力，不影响既有 `/api/v2/**` 前端接口。
- `create_mcp_app` 新增可选 `reads` 参数；既有调用（传 `services`）继续工作（测试验证）。
- 生产部署需要配置 `OTAKUNEKO_MCP_INTERNAL_URL` / `OTAKUNEKO_MCP_INTERNAL_SECRET` 才能让
  Media MCP 访问业务内部 API；缺失时 fail-closed 并给出明确错误。
- 控制台「插件与 MCP → Media MCP」页面不再显示数据源面板（数据源管理移至设置页）。

## 10. 尚未解决的问题 / 遗留

1. **personal catalog 仍有 `build_services` 回退路径**：`catalog="personal"` 且未注入 services 时
   `_serve` 仍构造业务服务（P1 范围只要求 media/business 路径）；已记录，P6 清理阶段评估。
2. **控制台目录 API 不能读 Media MCP 的 providers 资源**：`CachedMcpCatalog.read_declared_resource`
   仅允许 manifest section 声明的 URI，移除 sources 区块后返回 `resource_not_declared`（404）。
   判定为正确契约：Agent 通过 MCP 自身 `resources/read` 读取，控制台数据源由业务 API 提供。
3. **Provider 侧接线待 P2**：`assembled ProviderRegistry` 仍为启动期快照；数据源可配置/可启停
   生效依赖 p2 的动态快照实现，Lead 负责 composition/http_api 接线（P2 阶段完成）。
4. **`provider_directory.PROVIDER_HOME_PATHS["bangumi"]` 指向旧路由**：等待 p2 确认
   `ProviderView.id` 语义（provider_id vs source_id）后改为新设置页路由。
5. **PostgreSQL 未验证**：环境无 `OTAKUNEKO_TEST_POSTGRES_DSN`，相关运行期验证缺失（全局限制）。
6. **性能数据**：内部 HTTP 调用新增一跳本机延迟，未做正式压测；按计划 P6.3 记录。

## 11. 阶段退出条件判定

| 条件 | 状态 |
|---|---|
| Media MCP 生产路径不再构造完整 BackendServices | 达成（测试断言 `services is None` + `RemoteMediaReads`） |
| 前端与 MCP 使用同一业务运行状态 | 达成（同一 HTTP 进程内的同一 services；MCP 经内部 API 读取） |
| Media MCP 不再持有独立 Archive Reader | 达成（生产路径无 `ArchiveIndexLookup`） |
| MCP 停止后前端检索/收藏正常 | 达成（进程内业务服务独立；手动验证逻辑同进程） |
| MCP 初始化失败不阻断业务后端 | 达成（内部路由可选、MCP 独立进程） |
| 业务后端停止时 MCP 返回明确错误 | 达成（`upstream_unavailable`） |
| 无权用户无法通过内部 API 查询他人收藏 | 达成（集成测试） |
| MCP 无法调用未授权写接口 | 达成（内部 API 仅 11 条只读路由） |
| 十个工具契约兼容 | 达成（83 passed 含既有 MCP 契约测试） |

**结论：P1 阶段退出条件达成**（遗留项见 §10，均已在后续阶段任务中登记）。
