# Source Provider / Media Boundary 实施报告

日期：2026-11-26
依据：`docs/plans/source-provider-media-boundary-implementation-contract.md`、`docs/reports/source-provider-media-boundary-architecture-audit.md`（实施时已核对代码现状）、`docs/adr/ADR-0029-source-provider-and-media-business-boundaries.md`
进度记录：`docs/reports/source-provider-media-boundary-implementation-progress.md`

## 1. Executive Summary

本任务按 P0–P8 完成 Source Provider 统一接入、独立 Bangumi MCP 与本地媒体业务边界重构，并解决审计报告 R1–R7：

- Source 配置真正进入运行快照；多个 Source 的更新在进程内串行发布，不再被旧候选覆盖；单次查询固定一个 Registry 快照，同时对每次尚未派发的外部访问重查实时 Source gate。
- 两个 Bangumi Native 工具的直连 HTTP 旁路已消除：REST（32 endpoints）与社区评论/长评均经 `BangumiService` → `BangumiLookup` → 固定 origin/route/method allowlist 的受管 transport 执行，旧 Adapter 与 `bangumi_agent_tools.py` 已删除。
- Bangumi Service 与独立 `otakuneko-bangumi` MCP 真实注册、可发现、可调用、可独立停用；生产启动（`start_all.ps1` 第二 sidecar + `OTAKUNEKO_MCP_BANGUMI_URL`）与内部 API 双身份边界已补正（见 §9）。工具目录中 `bangumi_api`/`bangumi_reviews` 只依赖 `bangumi.public`，Archive 离线能力由 Business API 显式提供，不伪装成在线 MCP 查询。
- Media MCP 的 10 个只读工具全部收敛为本地业务读取；`media_search` 升级为 `otakuneko.media_search` 2.0.0，移除跨来源 `policy`，只查本地 Catalog，不访问 Provider、不物化、不写库。
- 前端 Collections 按「本地目录 / Bangumi 在线 / Bangumi Archive」分来源查询，候选经 `POST /api/v2/library/collect` 物化加入收藏；数据源页与 MCP 页分别展示实际注册状态，普通页面不依赖 MCP。
- 后端最终全量：装配补正前 **1067 passed / 1 failed（既有 approval transition，非本任务）/ 25 skipped（PostgreSQL 未配置等）**；生产装配补正后同一时刻并行 personal-memory/browser-agent 工作流正在改动 harness，全量变为 **1067 passed / 5 failed / 25 skipped**，其中 4 项由并行工作流的未提交改动（`browser_agent.py` 新增第 7 个原生 capability、tool 事件 payload 与 personal memory 测试）引起、1 项为既有 approval 失败，本任务定向套件全部通过（见 §18）。前端 **434 passed**，typecheck/lint/build 通过。
- 剩余限制：真实 Bangumi 网络 smoke、PostgreSQL、浏览器 E2E、真实进程级启动未运行；`mypy src` 22 个既有错误在并行工作流文件中，未修。

## 2. 实施起点与实际工作树状态

- 仓库：`.`
- 分支：`refactor/unified-tool-registration`；HEAD：`6493055 test(harness): add G2-H runtime acceptance and close plan docs`
- 工作树：500+ dirty/untracked 条目，混合本任务与并行工作流（session/title、business jobs、archive、features、checkpoint 2.6、public/account split 等）。未执行 `git reset`/`git clean`，未丢弃用户成果。
- 相关既有实现：`ProviderRegistry`/`SourceSettingsService`/`ProviderRegistryHolder`/`BangumiLookup`/`BangumiAccountConnector`/`AccountCredentialStore`/`ArchiveDatasetService`/`MediaCollectionService`/`AccountSyncService`/`MediaMergeService`/既有 Media MCP 与 trusted internal Business API 均复用，未重建。
- 测试环境：`backend/` 的 `uv --locked` 环境（`backend/.venv/Scripts/python.exe`，Python 3.13.5）；前端 pnpm（本机 11.0.9，`package.json` 声明 10.15.1，corepack 锁定验证因网络失败未完成）。
- PostgreSQL：`OTAKUNEKO_TEST_POSTGRES_DSN` 未配置，相关用例 SKIP；本报告不宣称 PostgreSQL 已验证。

## 3. P0–P8 完成状态

| 阶段 | 状态 | 证据 |
|---|---|---|
| P0 契约/基线/停用语义 | PASS | implementation-contract、ADR-0029、进度文档；基线 20 文件 138 passed/1 failed(既有)/2 skipped |
| P1 配置/并发/快照/gate | PASS | `test_provider_registry_sources.py`、`test_provider_settings.py`、`test_provider_api_source_settings.py`、`test_data_source_switch.py`、`test_bangumi_source_split.py` |
| P2 受管 Bangumi 访问 | PASS | `unit/test_bangumi_service.py`、`security/test_bangumi_readonly.py`、`unit/test_provider_access_observability.py` |
| P3 Bangumi Service + MCP | PASS（生产装配已补） | `test_browser_agent_bangumi_tools.py`、`test_http_media.py`、`unit/test_bangumi_capabilities.py`、`test_mcp_production_path.py`、`test_mcp_bangumi_production_wiring.py` |
| P4 Media 收缩 | PASS | `contracts/test_mcp_projection.py`、`unit/test_media_search.py`、`integration/test_mcp_internal_harness.py`、`integration/test_offline_catalog_loop.py` |
| P5 前端/Business API | PASS | 前端 434 tests、`FindWorksPanel.test.tsx`、`Integrations/*` tests、`business.test.ts` |
| P6 动态发现/权限 | PASS（生产装配已补） | `unit/test_bangumi_mcp_source_dependencies.py`、`test_mcp_directory_api.py`、`test_mcp_bangumi_production_wiring.py`、`test_data_source_consistency.py` |
| P7 清理/门禁/扩展 | PASS | 旧文件删除；`architecture/test_dependencies.py` 10 passed；`test_stage04_provider_provenance.py` 第二 Provider |
| P8 回归/文档/报告 | PASS（有限制） | 装配补正前 1067 passed/1 failed（既有）；补正后并行工作流干扰下 1067 passed/5 failed（1 既有 + 4 并行）；前端 typecheck/lint/build 通过；文档与报告已更新 |

## 4. R1–R7 处理结果

- **R1 Source configuration 未进运行快照 — 已解决。** `SourceSettingsService` 持久化的 configuration 经 schema 校验后映射进候选 `ProviderConfig`；部署锁定项优先于用户配置；`base_url` 仍受 `validate_api_base_url` 固定 origin 约束。测试覆盖「配置保存后真实请求生效」「重启后重建一致」「锁定不可绕过」「base_url 仅可信 https」。public Source 配置只驱动 public client，account connector 固定自身 base_url，不会把私有凭据发往被 public 配置改变的目标。
- **R2 不同 Source 并发更新旧快照覆盖 — 已解决（单进程范围）。** 发布路径在进程内串行化「读取 → 校验 → 构建候选 → revision CAS 持久化 → 原子发布」；同一 Source 的陈旧 revision 明确冲突；候选构建/持久化失败不发布；发布异常从持久化状态重建。per-source revision CAS 保留。并发测试使用 barrier/可控调度，覆盖两个 Source 同时更新与陈旧 revision。多 worker/多实例的跨进程一致性未宣称。
- **R3 两个 Bangumi Native 工具外部访问旁路 — 已解决。** `bangumi.api` 的 32 endpoint 能力改为 `BangumiService.api_call` → `BangumiLookup.request_readonly_endpoint`；社区评论/长评改为 `BangumiService.reviews` → `request_community_page`。受管 transport 保留固定 origin、GET/POST 语义只读 allowlist、路径/参数白名单、响应大小、超时与错误分类；公共查询不携带账户 Token。`BangumiApiAdapter`、`BangumiReviewsAdapter`、`bangumi_agent_tools.py` 及其测试已删除，无两套并行公网实现。
- **R4 Media MCP 收缩 — 已解决。** Media MCP 10 个工具全部本地读取；`media_search` capability 2.0.0 移除 `policy`，只走 `CatalogService.search_local`，不访问任何外部 Source、不物化、不写库；旧 `/api/v2/catalog/search` 仅作为有界兼容入口，Media MCP 与新前端不调用。
- **R5 account Source 停用语义 — 已解决。** `bangumi.account` 独立 gate 位于注册/连接器访问边界；停用后不再发起新的私有请求或后续分页，但不删除绑定、凭据、本地收藏、进度、评价、历史快照；停用 ≠ 解绑；已持久化快照仍可按既有确认流程用于本地合并；重新启用后凭据有效即可按既有恢复。public 停用不影响 account，account 停用不影响 public。
- **R6 单次查询一致 Registry snapshot — 已解决。** `CatalogService.search`/`BangumiService` 在一次操作内捕获不可变快照，descriptor/enabled/lookup/能力来自同一版本；查询期间新的 publish 不会混合元数据；`queried_sources`/`skipped_sources`/`coverage` 与执行路径一致。快照一致性不等同权限快照：每个尚未派发的外部调用仍检查当前 Source/授权，执行中被停用的 Source 不再接收新调用并返回真实跳过/部分覆盖。
- **R7 显式代码注册 — 维持设计，非缺陷。** 组合根显式调用 `register_bangumi`/`register_tmdb`/`register_openlibrary`，未引入运行时 Provider 插件平台、第二 Registry 或万能 Provider 接口。

## 5. 最终架构（实际实现）

```mermaid
flowchart TB
    Agent[Agent Core] --> Harness[Harness / MCP Runtime]
    Frontend[Frontend] --> BusinessAPI[Business API v2]

    Harness --> Native[Native Tools: 6 generic]
    Harness --> MediaMCP[Media MCP otakuneko-media]
    Harness --> BangumiMCP[Bangumi MCP otakuneko-bangumi]
    Harness --> ThirdParty[Third-party MCP runtime]

    MediaMCP --> MediaServices[Media Services]
    MediaServices --> LocalDB[(Local media DB)]
    MediaServices --> Adapters[Import / Materialization / Sync]
    Adapters --> SourceInfra[Source Provider Infrastructure]

    BangumiMCP --> InternalAPI[Trusted Internal Business API]
    InternalAPI --> BangumiService[Bangumi Service]
    BangumiService --> SourceInfra

    BusinessAPI --> MediaServices
    BusinessAPI --> BangumiService
    BusinessAPI --> AccountSync[AccountSync / Merge]

    SourceInfra --> Registry[Provider Registry + Source Settings + Credentials]
    SourceInfra --> PublicTransport[Restricted API transport]
    SourceInfra --> CommunityTransport[Restricted HTML transport]
    SourceInfra --> ArchiveTransport[Archive dataset infrastructure]
    PublicTransport --> BangumiPublic[Bangumi Public API]
    CommunityTransport --> BangumiCommunity[Bangumi Community]
    ArchiveTransport --> BangumiArchive[Bangumi Archive]
    SourceInfra --> AccountTransport[Account transport]
    AccountTransport --> BangumiAccount[Bangumi Account API]
```

- 逻辑依赖不要求多进程部署；Media/Bangumi MCP 可同进程或独立装配，但都不直接互调。
- 本地媒体数据库不要求任何外部 Source 可用。

## 6. 当前模块依赖

```mermaid
flowchart LR
    Core[harness_core] --> Ports[Contracts / Ports]
    App[harness_application] --> Core
    Host[harness_host / business adapters] --> App
    Backend[otakuneko_backend composition + HTTP + MCP] --> Services
    Backend --> Infra
    Services[otakuneko_services] --> Ports
    Infra[otakuneko_infrastructure] --> Ports
    Providers[providers/*] --> BusinessPorts[business ports: provider_contracts, account_sync]
    Repos[repositories] --> DB[(SQLite / PostgreSQL)]
```

门禁（`backend/tests/backend/architecture/test_dependencies.py`）：

- `providers/**` 只允许依赖 `otakuneko_services.provider_contracts` 与 `otakuneko_services.account_sync` 两个 Port 模块，不反向依赖业务 Service。
- `repositories.py` 与 `*_repository.py` 禁止 import `httpx`/`urllib`/`urllib3`/`aiohttp`/`requests`。
- 既有 `tests/harness/architecture/test_core_dependencies.py` 继续保证 Core 不导入 Web/ORM/MCP/业务包。

## 7. Source Provider 注册与生命周期

- `ProviderDescriptor`/`SourceDescriptor`/`SourceRegistration`/`ProviderRegistration` 保留；`bangumi.public`（online_api）、`bangumi.account`（account，独立 gate）、`bangumi.archive`（offline_archive，`ArchiveIndexLookup`，priority 200）共享 `bangumi` Provider 身份。
- `SourceSettingsService` 持久化 enabled + 非敏感 configuration + revision；部署锁定项优先；配置经 schema 校验后进入候选快照。
- 发布：进程内写锁串行，revision CAS 持久化后原子发布；候选构建失败不写、不发布；发布失败从持久化状态重建，重建仍失败则明确报告运行状态不一致，不吞异常。
- 单次业务操作捕获不可变 `RegistrySnapshot`；外部调用前重新检查 Source gate；重启时按持久化配置重建。
- Client 生命周期：受管 Client 按请求使用/隔离凭据，认证头按请求构造；快照替换不提前关闭在途请求，也不长期泄漏旧 Client。

## 8. 当前 Bangumi 数据访问链路

| 入口 | 链路 | 是否受管 |
|---|---|---|
| Agent `bangumi_api` | Bangumi MCP → internal Business API → `BangumiService.api_call` → `BangumiLookup.request_readonly_endpoint` → `BangumiReadonlyHttpClient`（固定 `https://api.bgm.tv`，32-endpoint allowlist） | 是 |
| Agent `bangumi_reviews` | Bangumi MCP → internal Business API → `BangumiService.reviews` → `BangumiLookup.request_community_page` → 固定 `https://bgm.tv` HTML transport | 是 |
| 前端 Bangumi 在线/离线搜索 | `GET /api/v2/bangumi/search` → `BangumiService.search` → Provider snapshot lookup（`bangumi.public` 或 `bangumi.archive`） | 是（archive 为本地索引） |
| 前端 Bangumi 详情 | `GET /api/v2/bangumi/subjects/{external_id}` → `BangumiService.get_detail`，实时 gate + 真实 freshness | 是 |
| 账户同步 | `AccountSyncService` → `BangumiAccountConnector` → `bangumi.account` gate → account transport（`/v0/me`、`/v0/users/{u}/collections`） | 是 |
| OAuth 授权 | `bangumi_oauth.py` → `BangumiReadonlyHttpClient`（`https://bgm.tv/oauth/*`），一次性、session 绑定 | 是（认证控制面） |
| Archive 数据集 | `ArchiveDatasetService` → 受信主机清单下载/校验/建索引，独立数据集管理路径 | 是（数据集基础设施） |

旧 Native 直连：`backend/src` 中 `BangumiApiAdapter`/`BangumiReviewsAdapter`/`bangumi_agent_tools.py` 已无匹配；`request_readonly_endpoint`/`request_community_page` 仅由受管 `BangumiLookup` 暴露。

## 9. Media MCP 与 Bangumi MCP 工具归属

- **Native（6）**：`ask_user`、`host.clock`、`host.user_timezone`、`session.conversation.search`、`session.conversation.expand`、`tool_result.read`。默认 bundle 不再包含 Bangumi 业务工具。
- **Media MCP（10）**：`media_search`、`media_get_detail`、`media_get_relations`、`media_get_broadcasts`、`media_batch_get`、`library_list`、`library_query`、`library_stats`、`library_history`、`progress_get`。全部本地读取，`server_id = otakuneko-media`。
- **Bangumi MCP（2）**：`bangumi_api`（`bangumi.api` 1.0.0）、`bangumi_reviews`（`bangumi.reviews` 1.1.0）。`server_id = otakuneko-bangumi`；经 trusted internal Business API 调 `BangumiService`。
- 工具启用/停用由 `agent_mcp_services` 等后端权威设置控制；`FirstPartyMCPAvailabilityPolicy` 每次 dispatch 按 capability→server 重查，拒绝码 `tool_server_disabled` / `tool_server_availability_unknown`。工具目录快照不是权限快照。

### 9.1 生产装配（2026-11-26 补正）

复查「插件与 MCP」页面时发现：Bangumi MCP 的代码、能力、in-process 测试已存在，但本地/生产启动从未装配它——`start_all.ps1` 只启动 Media MCP，且内网 API 只接受 Media MCP 的 service identity，因此页面只有 Media MCP。补正如下：

- `backend/src/otakuneko_backend/mcp/business_client.py` 新增 `BANGUMI_MCP_SERVICE_ID = "otakuneko-bangumi-mcp"`；`mcp/server.py` 在 `OTAKUNEKO_MCP_CATALOG=bangumi` 时以该身份向内部 API 出示 service token。
- `backend/src/otakuneko_backend/http_api.py` 的 `_build_internal_routes` 按 sidecar 维护 service→caller audience 映射：Media MCP 的 caller token 必须匹配 `OTAKUNEKO_MCP_INTERNAL_URL`，Bangumi MCP 必须匹配 `OTAKUNEKO_MCP_BANGUMI_URL`；未知 service identity → 403；Bangumi service identity 仅可访问 `/internal/v1/bangumi/*`（最小权限），跨 sidecar 的 caller token → 401。
- `start_all.ps1` 新增 Bangumi sidecar：`OTAKUNEKO_MCP_BANGUMI_URL`（默认 `http://127.0.0.1:8002/mcp`）、端口检查、`OTAKUNEKO_MCP_CATALOG=bangumi` 启动窗口、TCP 等待与完成提示；步骤号改为 `[0/6]`–`[6/6]`。
- 新测试 `backend/tests/backend/integration/test_mcp_bangumi_production_wiring.py` 覆盖身份矩阵与 `GET /api/v2/mcp/servers` 的 `otakuneko-bangumi` 发现（含 `source_dependencies`）；未配置 URL 时不出现该服务。

此前 §1 的「真实注册可调用」指 in-process 装配与测试路径；本补正后生产启动装配才成立。真实进程级启动验证记为 NOT RUN（本机 3000/3100 端口被 Windows winnat 保留段占用，见 §22）。

## 10. Source 设置与快照一致性实现

- 配置优先级：部署锁定 > 持久化合法设置 > 部署默认值。
- 无效/越权 configuration 在进入 Client 前被 schema 拒绝；`base_url` 必须是受信固定 origin，不扩大网络范围。
- 写入串行化 + revision CAS：并发更新不会以旧候选覆盖新状态；陈旧 revision 返回冲突。
- 单查询快照：`CatalogService.search` 与 `BangumiService` 均从一次快照取 descriptor/enabled/lookup；查询中 publish 不导致混合版本；返回的 `queried/skipped/partial` 与真实执行一致。
- 实时 gate：快照内的 Source 若在执行期间被停用，后续外部访问停止并返回真实跳过/部分信息；快照不成为绕过停用的理由。

## 11. 账户 Source 停用语义（实现）

- account 停用：`bangumi.account` gate 在连接器访问边界集中校验；停止新的私有请求（身份验证/收藏拉取/运行中同步的下一页）。
- 保留：账号绑定、加密凭据（AES-GCM）、本地收藏/进度/评价、历史同步记录与已持久化快照。
- 已持久化快照仍可按既有权限与确认流程用于本地合并（该过程不再访问外部）。
- 在途请求不承诺立即撤销，但停用后不再发起新的业务访问。
- 停用 ≠ 解绑：控制面（连接测试/解除绑定/凭据删除/授权）有独立权限与状态语义，不被停用错误阻塞。
- 重新启用：凭据有效且权限正确时按既有 SyncRun/cursor/partial snapshot 恢复。

## 12. 本地媒体身份与数据所有权

- 本地媒体身份仍为 `media_id`；外部身份唯一键 `(provider, entity_type, external_id)`（`media_external_refs`）；Source 只影响来源值维度（`media_source_values`/`media_ratings`/`media_images`），不进入作品身份。
- 同一 Bangumi subject 经 API 或 Archive 导入映射到相同本地媒体；不按标题自动合并跨平台作品；不新增重复身份。
- 用户本地修改优先；来源追踪与 freshness 保留；外部访问在本地写事务之外。

## 13. 导入、物化与同步路径

- 候选加入收藏：`POST /api/v2/library/collect`（`MediaCollectionService.collect`）→ 稳定外部身份 → 受管 Provider 物化 → 本地 Media + Library；重复提交幂等；仅物化成功后才存在本地 `media_id`。
- 显式刷新：`CatalogService.refresh_media_if_stale` 经受管 Provider；`offline_only`/Archive 场景不触发在线请求。
- 账户同步：`AccountSyncService` → 受管 AccountConnector → 远程快照 → 用户确认预览 → 本地合并；不依赖任何 MCP；不新增 remote push，不伪造远程写入成功。
- Archive：数据集安装/更新/激活由 `ArchiveDatasetService` 管理，失败保留旧 active，不删除已物化媒体。

## 14. 前端/API 迁移结果

- Collections「查找作品」按来源选择：本地目录（默认）/ Bangumi 在线 / Bangumi Archive；外部来源由后端实际注册能力驱动，未注册/未启用显示具体原因，且不显示虚假入口。
- 各来源独立 loading/empty/error/partial；切换来源后旧请求迟到响应被忽略；一个平台失败不影响本地收藏展示；不混合跨平台评分排序。
- 外部候选用稳定外部身份查看详情；经 `collectCandidate` 加入，服务端确认物化后才切换到本地 `media_id`。
- 前端不再调用 `GET /api/v2/catalog/search`，无 `policy=auto`；仅 `services/v2/bangumi.ts` 调 `/bangumi/search`。
- 数据源页按 `provider_id` 分组展示「公开 API / 账户 API / Archive」的启停、连接检测、授权、数据集状态；MCP 页展示实际注册的第一方/第三方服务与真实工具目录，发现失败显示未知、真实空目录显示 0。
- 关闭 Bangumi MCP 不影响前端 Bangumi 查询与账户同步；关闭全部外部 Source 或 Media MCP 后，本地搜索/收藏/评分/评价/进度/日程仍可用。

## 15. 实际删除或收缩的遗留实现

- 删除：`backend/src/otakuneko_backend/bangumi_agent_tools.py`、`backend/tests/backend/unit/test_bangumi_agent_tools.py`；`BangumiApiAdapter`、`BangumiReviewsAdapter` 不再存在。
- 收缩：`media_search`（移除跨来源 policy，local-only）；`CatalogService.search` 联邦职责降为有界兼容入口（Media MCP/新前端不再调用）；Bangumi 业务默认不再进入 Native bundle。
- 未删除：Provider Lookup、详情、物化、元数据刷新、Archive 查询等仍被新链路使用的基础能力。

## 16. 新平台扩展性验证

- 显式代码注册：组合根调用 `register_bangumi`/`register_tmdb`/`register_openlibrary`；新增平台只需新增自身 `register_*` 与装配，不改 Core 或 Bangumi 专属模块。
- 既有测试证据：`test_stage04_provider_provenance.py` 使用第二 Fake read-only Provider 验证共享服务与 search-only Provider；TMDB/OpenLibrary 注册保持显式、不新增 TMDB MCP。
- Level 1（仅平台检索）/Level 2（检索 + 稳定外部身份导入）由 Fake Provider 与受管物化路径覆盖；Level 3 账户同步仅为复用骨架，未实现、未声称 TMDB 与 Bangumi 同语义。

## 17. 全部新增和修改测试

后端新增/修改（本任务相关）：

- `tests/backend/contracts/test_provider_registry_sources.py`
- `tests/backend/unit/test_provider_settings.py`、`unit/test_provider_access_observability.py`、`unit/test_bangumi_service.py`、`unit/test_bangumi_capabilities.py`、`unit/test_bangumi_mcp_source_dependencies.py`
- `tests/backend/integration/test_bangumi_source_split.py`、`test_provider_api_source_settings.py`、`test_provider_management.py`、`test_provider_management_http.py`、`test_data_source_consistency.py`、`test_data_source_switch.py`、`test_browser_agent_bangumi_tools.py`、`test_browser_agent_media_tools.py`、`test_mcp_internal_harness.py`、`test_mcp_bangumi_production_wiring.py`、`test_offline_catalog_loop.py`
- `tests/backend/security/test_bangumi_readonly.py`
- `tests/backend/architecture/test_dependencies.py`（新增 Provider/Repository 门禁）

前端新增/修改：

- `src/components/collection/FindWorksPanel.tsx` + `.test.tsx`
- `src/features/Integrations/**`（数据源/MCP 列表与详情、FirstParty 开关、Provider 配置表单及 tests）
- `src/services/v2/bangumi.ts`、`mcp.ts`、`providers.ts`、`library.ts`、`business.test.ts`
- `src/app/collections/page.tsx` + `.test.tsx`、`eslint.config.mjs`

## 18. 真实执行的测试命令及 PASS/FAIL/SKIP

| 命令 | 结果 | 退出码 |
|---|---|---|
| `uv run --locked python -m pytest -q -p no:cacheprovider --basetemp=.artifacts/pytest-p8-final2 tests/backend` | 1 failed, 1067 passed, 25 skipped, 440.42s；失败为既有 `test_mcp_dynamic_agent_flow.py::...approval_and_persists` | 1 |
| `uv run --locked python -m pytest -q -p no:cacheprovider --basetemp=.artifacts/pytest-p8-sidecar-final tests/backend` | 5 failed, 1067 passed, 25 skipped, 468.85s；1 项既有 approval，4 项由并行 personal-memory/browser-agent 工作流在运行期间的未提交改动引起（`browser_agent.py` 12:38 新增 `personal.memory.propose` 与 tool 事件 payload 变化） | 1 |
| 定向 13 个相关测试文件 | 130 passed | 0 |
| `test_data_source_consistency.py` + `test_mcp_internal_harness.py` | 3 passed | 0 |
| `unit/test_provider_access_observability.py` + `security/test_bangumi_readonly.py` + `test_account_credentials.py` | 35 passed | 0 |
| `integration/test_mcp_bangumi_production_wiring.py` | 2 passed，11.44s（内部 API 身份矩阵 + 目录发现） | 0 |
| `test_mcp_bangumi_production_wiring.py` + `test_mcp_internal_harness.py` + `test_mcp_production_path.py` + `test_mcp_directory_api.py` | 18 passed，45.01s | 0 |
| `pytest tests/backend/architecture/test_dependencies.py tests/harness/architecture/test_core_dependencies.py` | 10 passed | 0 |
| `uv run --locked python -m ruff check src` | All checks passed | 0 |
| `uv run --locked python -m mypy src` | 22 errors / 8 files，均在并行工作流既有文件 | 1 |
| `pnpm exec vitest run`（frontend） | 49 files / 434 tests passed | 0 |
| `pnpm run typecheck` | 通过 | 0 |
| `pnpm run lint` | 0 errors / 5 warnings | 0 |
| `pnpm run build` | 通过 | 0 |

SKIP：25 项 = 18 项 PostgreSQL 未配置 + 6 项 SQLite 性能 gate + 1 项 Postgres 迁移用例；未运行的真实网络/Browser E2E 记为 NOT RUN，不以历史数字冒充。

## 19. 安全与并发验证结果

- 公共查询与社区抓取不携带账户 Token/Cookie；受管 client 拒绝 `Authorization`/`Cookie`/`Proxy-Authorization` 头注入（`test_bangumi_readonly.py`）。
- 账户身份与凭据按 owner 隔离；不同用户同步不串号；凭据日志 redact 通过。
- 并发：两个 Source 同时更新发布两者、同 Source 陈旧 revision 冲突、候选构建/持久化失败不发布（barrier/event 驱动，不用 sleep 猜顺序）。
- Source 停用后不继续新的私有请求；已运行 Run 每次调用重查 MCP/Source/授权，不能用历史目录绕过。
- 第三方 MCP 不能伪造 trusted internal caller（`test_internal_mcp_identity.py` / trusted internal token 验证）。
- 错误日志只记来源/操作/结果/耗时/字节/错误码，不记 header/body/凭据（`test_provider_access_observability.py`）。

## 20. 当前实际 ToolCatalogSnapshot

| 类型 | 数量 | Stable capability / 注册名 | Scope |
|---|---:|---|---|
| Native | 6 | `ask_user`、`host.clock`、`host.user_timezone`、`session.conversation.search`、`session.conversation.expand`、`tool_result.read` | interaction / session |
| Media MCP | 10 | `otakuneko.media_search` 2.0.0、`media_get_detail`、`media_get_relations`、`media_get_broadcasts`、`media_batch_get`、`library_list`、`library_query`、`library_stats`、`library_history`、`progress_get` | `catalog.read` / `library.read` / `progress.read` |
| Bangumi MCP | 2 | `bangumi.api` 1.0.0、`bangumi.reviews` 1.1.0 | `catalog.read` |

- 所有工具 Read/Low、有界输出（Media 8s/32KB；Bangumi 15s/262144B 与 65536B）、retry 仅 READ_ONLY_RETRY、并发 PARALLEL_SAFE。
- Server identity：`otakuneko-media`、`otakuneko-bangumi`；工具目录与 `harness_adapters/business/definitions.py` 的 capability/wire 映射一致（`test_mcp_projection.py` 验证 10 工具、`media_search` 2.0.0 且无 policy）。
- 未为凑数注册能力；实际默认数为 6/10/2。

## 21. 与原审计报告的差异

- 审计将「两个 Bangumi Native 工具直连公网」列为 R3；本任务已删除旧 Adapter，改为受管 transport，审计描述不再适用。
- 审计的 `CatalogService.search` 外部联合检索被拆分；本轮保留有界兼容入口而非立即删除，因为仓库内仍可能存在既有调用者（新前端与 Media MCP 已不使用）。已在文档标记退役路径。
- 审计提到 `media_search` policy；实现已升级 2.0.0 并移除该参数（严格 schema 拒绝旧参数，不静默解释）。
- tool_N 是单次请求序号映射，本轮未将其当作缺陷。
- 新增观测日志（P2.4）为审计未细化但任务要求的工作。

## 22. 剩余风险与未验证事项

- 真实 Bangumi API/OAuth/社区 HTML/Archive 下载未对真实网络运行：使用 Fake transport 与隔离数据；真实 smoke NOT RUN。
- PostgreSQL 未配置：迁移、并发与性能门禁中的 PG 分支 SKIP，不得宣称两种存储后端均通过。
- 1 个既有失败（Core approval transition `approved -> pending`）不属于本任务范围，未修。
- `mypy src` 22 个既有错误位于并行工作流文件（business_jobs/archive/repositories 等），本任务文件 0 errors。
- 浏览器 E2E 未运行；前端以 vitest/typecheck/lint/build 验证。
- 真实进程级启动（Business Backend + Media MCP + Bangumi MCP 三进程联调）NOT RUN：本机 `127.0.0.1:3000`/`3100` 落在 Windows winnat 保留段（`netsh interface ipv4 show excludedportrange`），前端监听失败；生产装配改由 `test_mcp_bangumi_production_wiring.py` 在应用内验证。管理员可执行 `net stop winnat`、`netsh int ipv4 set dynamicport tcp start=49152 num=16384`、`net start winnat` 后重试 `start_all.ps1`。
- pnpm 10.15.1 锁定未通过 corepack 验证（网络失败），本机 11.0.9 执行。
- 多 worker/多实例跨进程一致性未实现、未宣称；当前一致性保证限于单进程。
- 全量回归期间有并行 personal-memory/browser-agent 工作流在同一 worktree 未提交改动（`browser_agent.py` 12:38 新增第 7 个原生 capability、`personal_memory_tools.py`/`otakuneko_personal/`、tool 事件 payload 调整），使装配补正后的全量出现 4 个与本任务无关的失败；本任务定向套件（含新增 wiring 测试）在改动前后均通过。若在同一工作树串行复跑，应先让该并行工作流提交或暂停，再执行全量；报告不把这 4 项算作本任务回归。

## 23. 本次改动范围及最终文件清单

本任务直接创建/修改（不含并行工作流文件；worktree 中其他 dirty 条目不属于本任务）：

后端实现：

- `backend/src/otakuneko_infrastructure/provider_registry.py`
- `backend/src/otakuneko_infrastructure/providers/http.py`
- `backend/src/otakuneko_infrastructure/providers/bangumi/registration.py`
- `backend/src/otakuneko_infrastructure/providers/bangumi/lookup.py`
- `backend/src/otakuneko_infrastructure/providers/bangumi/account_connector.py`
- `backend/src/otakuneko_backend/composition.py`
- `backend/src/otakuneko_backend/http_api.py`
- `backend/src/otakuneko_backend/browser_agent.py`
- `backend/src/otakuneko_backend/bangumi_oauth.py`
- `backend/src/otakuneko_backend/internal_api.py`
- `backend/src/otakuneko_backend/provider_api.py`
- `backend/src/otakuneko_backend/provider_directory.py`
- `backend/src/otakuneko_backend/mcp/catalog.py`
- `backend/src/otakuneko_backend/mcp/catalog_service.py`
- `backend/src/otakuneko_backend/mcp/bangumi_capabilities.py`
- `backend/src/otakuneko_backend/mcp/bangumi_tools.py`
- `backend/src/otakuneko_backend/mcp/business_client.py`
- `backend/src/otakuneko_backend/mcp/descriptor.py`
- `backend/src/otakuneko_backend/mcp/server.py`
- `backend/src/otakuneko_backend/mcp/tools.py`
- `backend/src/otakuneko_services/catalog.py`
- `backend/src/otakuneko_services/media_reads.py`
- `backend/src/otakuneko_services/bangumi.py`
- `backend/src/otakuneko_services/bangumi_readonly.py`
- `backend/src/otakuneko_services/account_sync.py`
- `backend/src/otakuneko_services/provider_contracts.py`
- `backend/src/otakuneko_services/provider_settings.py`
- `backend/src/otakuneko_services/provider_management.py`
- `backend/src/otakuneko_services/settings.py`
- `backend/src/harness_adapters/business/definitions.py`
- 删除：`backend/src/otakuneko_backend/bangumi_agent_tools.py`
- 生产装配：`start_all.ps1`（新增 Bangumi MCP sidecar 启动与 `OTAKUNEKO_MCP_BANGUMI_URL`）
- 说明：`browser_agent.py` 同时被并行 personal-memory 工作流改动（第 7 个原生 capability 等），本任务只对其中的 Bangumi MCP 装配/可用性策略负责，最终 diff 需在合并时区分。

前端：

- `frontend/src/components/collection/FindWorksPanel.tsx` 与测试
- `frontend/src/features/Integrations/**`
- `frontend/src/services/v2/bangumi.ts`、`mcp.ts`、`providers.ts`、`library.ts`、`catalog.ts`、`business.test.ts`
- `frontend/src/app/collections/page.tsx` 与测试
- `frontend/eslint.config.mjs`

文档：

- `ARCHITECTURE.md`
- `docs/adr/ADR-0029-source-provider-and-media-business-boundaries.md`
- `docs/plans/source-provider-media-boundary-implementation-contract.md`
- `docs/reports/source-provider-media-boundary-implementation-progress.md`
- `docs/reports/source-provider-media-boundary-implementation-report.md`（本文件）
- `docs/compatibility/mcp-capabilities.md`、`mcp-contract.md`、`service-contracts.md`、`frontend-protocol.md`
- `docs/runbooks/mcp.md`、`catalog.md`

测试：

- 见 §17 列表。

数据库：本任务未新增 migration。`backend/migrations/{sqlite/0017,postgresql/0016}_bangumi_source_split.sql` 属前序 Bangumi Public/Account Source Split 工作流，不是本任务产物。
