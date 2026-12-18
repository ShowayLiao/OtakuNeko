# TMDB 数据源与 Service 设计实施计划

**目标**  
让用户从现有「查找作品」入口搜索和预览 TMDB 的电影、电视剧和综艺，查看海报与按季分集，并通过地区和类型发现作品。数据源管理页提供启停、语言设置和连接测试。

**架构**  
前端通过受信 Business HTTP 调用 `TmdbService`。Service 通过现有 Source Registry 快照取得 `tmdb.api` 的受管 Provider，并投影为明确的查询 DTO。OtakuNeko 的 Catalog、Library、Progress 继续拥有本地媒体业务。首版范围为站内只读查询与预览，收藏、观看进度、账户同步、MCP 和 Agent 集成各有独立的后续准入条件。

**技术栈**  
现有 Python 业务服务、HTTPX、Provider Registry、Source Settings、React/Next.js、pytest 和 Vitest。

## 1. 基线与设计决策

- [ARCHITECTURE.md](../../../ARCHITECTURE.md)、[CONTRACTS.md](../../../CONTRACTS.md)、[ADR-0001](../../adr/ADR-0001.md) 与 [MIGRATION.md](../../migration/MIGRATION.md) 约束分层、服务端身份、离线验证和验收记录。本计划是 TMDB 扩展工作包。
- [ADR-0005](../../adr/ADR-0005-media-identity-and-progress.md)、[ADR-0006](../../adr/ADR-0006-provider-capabilities-and-storage.md)、[ADR-0029](../../adr/ADR-0029-source-provider-and-media-business-boundaries.md)、[Backend 工作包规则](../../migration/backend-work-package-rules.md) 约束外部身份、存储策略和来源管理。[Batch11-C 报告](../../reports/Batch11-C.md) 记录已有适配器的验证范围。
- [来源合规矩阵](../../compatibility/provider-matrix.md) 记录真实启用条件。部署者确认许可覆盖站内用途并完成署名前，默认用 MockTransport 开发。TMDB 的 API Token 与部署授权开关是两个条件。官方 [API 条款](https://www.themoviedb.org/api-terms-of-use)、[FAQ](https://developer.themoviedb.org/docs/faq) 是上线时的核验依据。
- 方案比较：只配置现有 `CatalogLookup` 改动小，但现有返回模型无法表达原生发现筛选和季/集结构。推荐给现有适配器增加平台读方法，由独立 Service 消费。同步开放收藏和 Agent 会同时扩大许可、数据留存和权限验证范围，作为独立后续工作包评估。

## 2. API 与数据契约

所有接口复用服务端认证与 `catalog.read`。来源固定为 `tmdb.api`，默认语言为 `zh-CN`，支持 `zh-CN`、`en-US`。部署源语言、HTTP 请求参数和响应中的请求语言使用同一个有效值。本地化字段可为空，原名单独返回。

| Business GET | 参数 | 上游与输出 |
| --- | --- | --- |
| `/api/v2/tmdb/search` | `query` 必填，trim 后 1–200 字符。 `media_type=all\|movie\|tv`，默认 `all`。 `page=1..500`，默认 1 | `/search/multi` 或指定类型的 `/search/{type}`。综合搜索只投影 movie 和 tv，沿用上游页码，即使当页过滤人物后为空也保留下页信息。 |
| `/api/v2/tmdb/works/{media_type}/{external_id}` | `media_type` 为 movie 或 tv，ID 为正整数 | `/movie/{id}` 或 `/tv/{id}`。TV 详情含季摘要。 |
| `/api/v2/tmdb/tv/{external_id}/seasons/{season_number}` | ID 为正整数，季编号为非负整数 | `/tv/{id}/season/{season_number}`。返回该季的分集列表，季 0 用于上游标记的特别篇。 |
| `/api/v2/tmdb/tv/{external_id}/seasons/{season_number}/episodes/{episode_number}` | 同上，集编号为非负整数 | `/tv/{id}/season/{season_number}/episode/{episode_number}`。按需返回单集详情。 |
| `/api/v2/tmdb/discover` | `media_type=movie\|tv` 必填。可选 `country` 为 ISO 两字母国家代码，`category=variety` 仅适用 TV。 `page=1..500`，默认 1 | `/discover/{type}`，使用 `popularity.desc` 与 `with_origin_country`。综艺预设映射到 `with_genres=10764\|10767`，界面标为按 TMDB 类型筛选。 |

查询和发现显式发送 `include_adult=false`。季详情提供完整列表的能力以实际响应为准，UI 如实表示缺失字段和空列表。上游文档见 [Search Multi](https://developer.themoviedb.org/reference/search-multi)、[TV Discover](https://developer.themoviedb.org/reference/discover-tv)、[季度详情](https://developer.themoviedb.org/reference/tv-season-details) 与 [单集详情](https://developer.themoviedb.org/reference/tv-episode-details)。

- **列表与身份。** 统一列表 DTO 字段为 `source_id`、`language`、`page`、`next_page`、`items`。作品候选含 `provider_id`、`entity_type`、字符串 `external_id`、标题、原名、简介、首发日期、海报 URL、`genre_ids`，以及可用的评分和投票数。候选使用外部三元组作界面 key。季和单集保留上游 ID 与父级、季号、集号，按该父级路径查询。
- **详情。** 在候选字段基础上增加 `genre_names`、`origin_countries`、`show_type`、时长、季摘要等已知字段。海报与剧照通过 `/configuration` 提供的 HTTPS 图片地址和类型对应尺寸组合。作品详情的缺失字段返回 `null` 或空列表，区分无评分和实际评分。
- **错误。** 输入无效返回 400。上游条目不存在返回 404。部署未允许、来源关闭、Token 缺失统一使用 503，错误码分别为 `source_deployment_locked`、`source_disabled`、`source_needs_configuration`。上游 401/403 返回 502 `upstream_auth_failed`，429 返回 `rate_limited` 和有效时的 `Retry-After`，超时返回 504 `upstream_timeout`，5xx 和格式错误返回 502 `upstream_unavailable`。沿用 Business API 错误信封，成功的空列表与错误响应使用不同 UI 状态。资料响应使用 `Cache-Control: no-store`。

## 3. 实施顺序

每阶段先补行为断言并确认失败，再实现并定向回归。文件路径为仓库相对路径。

### 任务 1 · 目录存储规则与外部身份隔离

- [ ] 在 `backend/src/otakuneko_services/provider_contracts.py` 和 `docs/compatibility/provider-matrix.md` 先定义 `StoragePolicy.catalog_persistence_allowed: bool = True`。其含义覆盖外部引用、标题、来源字段和关联数据。现有来源沿用默认值，TMDB 的 `registration.py` 将此项设为 `False`，首版策略关闭内容、评分、图片的持久化。
- [ ] 修改 `backend/src/otakuneko_services/catalog.py`。通用物化、外部引用绑定和维护写入使用该策略，在可判断时于发起 Provider 查询前返回 `storage_policy_blocked`。显式刷新与封面补全对禁用持久化的来源拒绝写入，自动刷新保留已有结果。共用持久化入口在首个目录写入前检查策略。HTTP 错误投影使用 `backend/src/otakuneko_backend/http_api.py` 的既有错误边界。
- [ ] 在 `backend/tests/backend/integration/test_catalog_routing.py` 增加契约回归。TMDB 来源已启用时，直接物化、收藏、引用绑定与目录维护均无法写入该来源资料，关键路径记录 Provider 调用和目录状态。验证其他来源的正常物化继续通过。检查 Media MCP 本地搜索的出站调用数为零。

### 任务 2 · Source、凭据和 Provider

- [ ] 修改 `backend/src/otakuneko_backend/config.py` 与 `composition.py`、`backend/src/otakuneko_services/provider_settings.py` 与 `provider_management.py`、`backend/src/otakuneko_infrastructure/provider_registry.py`。注册默认关闭的 `tmdb.api`，复用设置 CAS 和快照发布。部署使用 `OTAKUNEKO_TMDB_READ_ALLOWED` 控制许可开关，使用 `OTAKUNEKO_TMDB_READ_ACCESS_TOKEN` 注入应用凭据。设置 JSON 只存语言等非敏感字段。管理页显示禁用、缺配置、就绪以及最后一次探测结果。
- [ ] 扩展 `backend/src/otakuneko_infrastructure/providers/tmdb/registration.py` 与 `lookup.py`。使用部署固定 HTTPS origin、Bearer header、有限超时和有界响应读取。按上游类型拆分路径，ID、季号和集号验证后再拼路径。保留既有 `CatalogLookup` 签名，Service 使用带真实页码的原生方法。每次外呼前查询最新来源开关，同一个业务请求从同一 Registry 快照取有效配置。首版将限流和超时交给调用方展示。
- [ ] 管理页的连接测试复用现有 action，调用 Provider 的 `GET /configuration`。仅在部署允许、已启用且凭据已配置时发起探测。配置读取结果在进程内用于图片 URL，作品、分集及原始响应走请求内处理。使用 [应用认证](https://developer.themoviedb.org/docs/authentication-application)、[连接配置](https://developer.themoviedb.org/reference/configuration-details)、[图片 URL](https://developer.themoviedb.org/docs/image-basics) 与 [限流](https://developer.themoviedb.org/docs/rate-limiting) 官方契约。
- [ ] 扩充 `backend/tests/backend/contracts/test_providers.py`、`backend/tests/backend/integration/test_provider_management_http.py` 与 `test_source_settings_management.py`。覆盖未授权、缺 Token、已停用时零外呼，授权后用 Bearer 探测固定路径，查询分页和中文参数正确，旧快照在停用后零新增外呼，以及日志、响应、查询字符串和设置表中均无凭据。

### 任务 3 · TmdbService 与 Business HTTP

- [ ] 新建 `backend/src/otakuneko_services/tmdb.py`，定义 DTO、由 Service 消费的 TMDB 读端口和 `search`、`get_work`、`get_season`、`get_episode`、`discover` 用例。Service 验证 scope、查询参数和来源状态。Provider 处理 HTTP 和上游字段解码，Service 负责产品 DTO 与错误投影。从现有 Registry 快照取得来源，组合根在 `composition.py` 注入 Service。
- [ ] 在 `backend/src/otakuneko_backend/http_api.py` 接入上述五条路由，将受信请求上下文传给 Service。前端可通过现有数据源 API 获取 `tmdb.api` 状态。MCP 工具目录与通用 Media 搜索保留各自既有边界。
- [ ] 新建 `backend/tests/backend/unit/test_tmdb_service.py` 和 `backend/tests/backend/integration/test_http_tmdb.py`。用 MockTransport 覆盖 movie/tv 同号、综合页含人物、过滤后空页仍可翻页、缺简介/海报/日期、季 0、单集路径、综艺预设、无 scope、401/404/429/5xx、超时和未授权时零外呼。对比查询前后的目录、收藏和进度状态。

### 任务 4 · 数据源管理、查找作品与预览

- [ ] 新建 `frontend/src/services/v2/tmdb.ts`。在 `frontend/src/features/Integrations/DataSourceDetailPage.tsx` 复用现有表单，显示语言、状态、探测结果和部署管理凭据的说明。根据状态区分缺配置、禁用、可用。
- [ ] 在 `frontend/src/components/collection/FindWorksPanel.tsx` 增加 TMDB 来源选项和分页，保留现有本地、Bangumi 在线与 Archive 调用分支。复用作品结果行及全局 `MediaDetailHost`。在 `frontend/src/services/media/detailController.ts` 的预览输入中接入 TMDB 候选，由 `MediaDetailModal.tsx` 渲染 `frontend/src/components/media/TmdbCandidatePreview.tsx` 的按需季/集选择与来源署名。署名使用官方批准 Logo 与适用声明，About/Credits 位置随前端验收确认。
- [ ] 扩充 `frontend/src/features/Integrations/DataSourceDetailPage.test.tsx` 与 `frontend/src/components/collection/FindWorksPanel.test.tsx`。覆盖源切换竞态、页码、禁用提示、上游 429、季 0、缺数据，以及 TMDB 候选只生成预览操作。用浏览器验收数据源页与「查找作品」在桌面和窄视口的主流程。

## 4. 验收与上线条件

后端从仓库根进入 `backend/`，打印实际目录并确认 Python 在 `backend/.venv`。先锁定同步，再做离线功能、合同、安全与架构验证。

```powershell
Set-Location -LiteralPath .\backend
Get-Location
uv sync --locked
uv run --locked python -c "import sys; print(sys.executable)"
uv run --locked python -m pytest tests/backend/contracts/test_providers.py tests/backend/integration/test_catalog_routing.py tests/backend/integration/test_provider_management_http.py tests/backend/integration/test_source_settings_management.py tests/backend/unit/test_tmdb_service.py tests/backend/integration/test_http_tmdb.py
uv run --locked python scripts/check.py --batch Batch12
```

前端从仓库根进入 `frontend/` 后运行。

```powershell
Set-Location -LiteralPath .\frontend
pnpm test src/features/Integrations/DataSourceDetailPage.test.tsx src/components/collection/FindWorksPanel.test.tsx
pnpm typecheck
```

- [ ] 离线交付。Provider 和 Service 覆盖完整主路径，来源关闭和无授权时零外呼，查询零媒体资料落库，通用收藏、目录写入和 Media MCP 回归通过。连接探测可以保存现有契约规定的最小健康记录。按实际命令和退出码记录 PASS、FAIL 或 NOT RUN。
- [ ] 真实启用。部署者核实当前许可、用途与署名后，使用授权的服务端凭据做只读 smoke。验证配置请求及图片 CDN，按标题查附件中的五条节目候选，核对作品身份、中文标题/简介、季/集结构与最新播出日期。记录找到的条目和缺字段，区分条目缺失、缺译文和网络问题。未满足启用条件时，保持默认关闭，真实 smoke 记 NOT RUN。
- [ ] 收藏和 Agent 后续准入。先确认许可分别覆盖本地留存与 Agent 使用，再通过专门工作包实现按来源到期清理、撤销处理和访问控制，证明清理过程保留用户自有观看状态。Agent 有明确授权后可复用同一 `TmdbService`，由独立 MCP 接入消费。
