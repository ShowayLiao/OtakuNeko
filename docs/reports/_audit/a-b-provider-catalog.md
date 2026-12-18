# A/B 域审计：Provider/Source 现有模型与 CatalogService 查询流程

- 审计方式：只读静态代码审计（grep/read），未运行 pytest、脚本、数据库或网络调用；未修改任何业务代码。
- 审计对象：`backend/src/`（services / infrastructure / backend）、`backend/migrations/{sqlite,postgresql}/`、`backend/tests/backend/`；`docs/adr/` 仅作为设计意图参考，不作为实现证据。
- 目标架构（用户定义，非现状）：Bangumi 在线 API 与 Bangumi Archive 作为 Bangumi Provider 下两个独立数据源；CatalogService 统一路由/身份解析/归一化/物化；公共检索与 Catalog 持久化分离；Source 级配置、健康、启停、新鲜度、优先级；可扩展 TMDB/豆瓣/离线 Provider。

## 1. 结论速览

1. 【部分实现】Provider 注册是**显式静态注册**：`build_registry` 硬编码 3 个 Provider，无发现机制、无热加载、无隐式启用（`backend/src/otakuneko_infrastructure/provider_registry.py:30,116-144`）。
2. 【未实现】不存在独立 **Source 概念**：全仓无 `SourceDescriptor`/Source 注册表/`source_id`/`dataset_id` 类型；离线数据源仅由 `ProviderConfig.archive_paths` 表达（`provider_registry.py:17-26`）。
3. 【部分实现】`ProviderRegistration` 把"数据源身份（descriptor）+ 访问方式（lookup/importer/account_connector）"组装进一个对象（`backend/src/otakuneko_services/provider_contracts.py:207-235`），三种概念耦合，Adapter 无法脱离 Provider 单独注册。
4. 【已实现】同一 Provider 只能有一个 lookup 与一个 importer；`archive_paths: tuple[str,...]` 可聚合多个 Archive 文件，但仍只是一个逻辑导入源（`provider_registry.py:26`；`providers/bangumi/archive.py:42-63`）。
5. 【部分实现】Bangumi API 与 Archive 技术上可在同一 `ProviderRegistration` 中并存（`providers/bangumi/registration.py:50-70`），但生产组合根从不传 `archive_paths`（`backend/src/otakuneko_backend/composition.py:108-115`；`config.py` 只有 `bangumi_enabled`），Archive 无产品启用路径。
6. 【已实现】两者复用统一外部身份 `ProviderEntityRef("bangumi", "subject"|"episode", external_id)`（`providers/bangumi/lookup.py:123-133`、`archive.py:162-172,195-203`），写入同一 `media_external_refs` 命名空间（`backend/migrations/sqlite/0002_catalog.sql:21-32`）。
7. 【部分实现，含阻断性缺陷】`BANGUMI_DESCRIPTOR.media_types` 不含 music/game（`registration.py:29`），而 Archive 会把 type=3/4 映射为 music/game（`archive.py:30-36,206-210`）；`normalize_provider_entity` 强制校验（`provider_contracts.py:263`），真实完整 Archive 导入按代码推断会整体失败（需运行验证）。
8. 【未实现】无 Source 级配置/健康/启停/新鲜度/优先级：健康仅搜索响应中的瞬时 `ProviderStatus`（`catalog.py:81-86,503-505`），不落库、无聚合；`/readyz` 只报告 bangumi enabled/disabled（`http_api.py:745-756`）；`ProviderDescriptor.enabled_by_default` 零消费者（`provider_contracts.py:65`）。
9. 【部分实现】扩展新 Provider 需新增 Adapter 模块并手工改中央字典（`provider_registry.py:132-136`）；TMDB/OpenLibrary 已有注册代码但生产不可启用（`composition.py:108-111` 无对应 env）。
10. 【已实现】`CatalogService.search` 全程只读、不物化：无 `_persist_entity`/`attach_external_ref` 调用；未命中的外部结果只构造 `MediaCandidate` 返回（`catalog.py:362-579,526-551`）。
11. 【已实现】多 Provider 并行查询（`asyncio.gather`，`catalog.py:486-488`），共享 3s 总 deadline（`:35-37,413-421`）；单 Provider 失败降级为 `ProviderStatus` + `partial`，不抛异常（`:437-449,491-520`）。
12. 【未实现】无查询策略抽象：`CatalogSearchRequest` 无 local_only/force_online/fresh/source 字段（`:44-53`），HTTP 无对应参数（`http_api.py:779-797`），MCP 参数更窄（`mcp/tools.py:40-62`）；"本地优先"实际是"本地先填满 limit，剩余 slot 才查远程"（`catalog.py:451-453`）。
13. 【未实现】结果无来源新鲜度：`MediaCandidate` 无 fetched_at/source_updated_at（`catalog.py:68-78`）；`ProviderSearchPage.fetched_at/source_updated_at` 未被 search 采用（`:171-177` 定义 vs `:503-521` 只用 partial/next_cursor）；`StoragePolicy.cache_ttl_seconds/max_retention_days` 无消费者（`provider_contracts.py:44-45`，grep 仅注册处赋值）。
14. 【未实现】无跨 Provider 作品识别：仅按 `(provider, entity_type, external_id)` 精确回查本地 media（`catalog.py:526-537`）；不同 Provider 的同一作品是多个并列 Candidate；`MediaMergeService` 是账号快照合并（`services/media_merge.py:249-812`），不参与搜索。
15. 【已实现】场景 B（搜索未收藏作品）**不产生 Catalog 业务写入**；但每次搜索会新建只读事务/连接（sqlite 还会执行 `PRAGMA journal_mode=WAL`）并实时调用在线 API（无缓存），`observed_at` 也不会因搜索命中而更新（`catalog.py:522-537`；`database.py:66-82`）。

## 2. A 域逐问回答

### A0 当前实际类型关系（含缺失概念）

```
ProviderDescriptor(provider_id, provider_version, media_types, entity_kinds, languages,
                   capabilities, auth_kind, storage_policy, default_timeout_ms,
                   max_results_per_page, enabled_by_default, min_account_scopes)
        │  1:1 —— 同时承载"数据源身份/能力"与"超时/分页/认证/存储策略"
ProviderRegistration(descriptor, lookup?, importer?, account_connector?)      # provider_contracts.py:207-235
        │  ← 注册即装配 Adapter；一个 Provider 仅一套 lookup + 一套 importer
ProviderRegistry(registrations, enabled_provider_ids)                        # provider_registry.py:29-113
        │  ProviderConfig(provider_id, enabled, base_url, api_key, access_token,
        │                 user_agent, language, archive_paths)                  # :17-26
        │  ← 在线访问参数与离线 Archive 路径共用同一个 config、同一个 enabled 位
        ├─ lookup(id)  -> CatalogLookup.search/get_entity        (providers/bangumi/lookup.py:57-108)
        ├─ importer(id)-> CatalogImport.manifest/read           (providers/bangumi/archive.py:50-107)
        └─ account_connector(id) -> AccountConnectorPort        (providers/bangumi/account_connector.py)
缺失：Source / SourceDescriptor / SourceConfig / SourceHealth / source priority / freshness policy
```

结论：现状是 **Provider（身份）+ Adapter（访问方式）二元结构，缺少独立 Source 层**；Archive 不是 Source 对象，而是同一 Provider 的可选 importer 字段 + config 中的路径元组。

### A1 Provider 如何注册和发现

- 入口 `build_registry(configs)`：先导入三个 `register` 函数（`provider_registry.py:122-128`），`registers` 字典硬编码 `{"bangumi","tmdb","openlibrary"}`（`:132-136`）；对每个已知 Provider 都执行 register（未配置者用默认 `ProviderConfig(provider_id=...)`、enabled=False，`:137-139`）；config 里出现未知 provider → `ValueError(f"unknown provider config: ...")`（`:140-142`）；enabled 集合来自 `config.enabled`（`:143`）。
- Registry 自身是显式静态表：docstring "Explicit static registry; no discovery, hot loading or implicit enabling"（`provider_registry.py:30`）；构造时校验 provider_id 长度/重复、account_connector 能力声明一致、enabled 必须已注册（`:38-56`）。
- 查询入口只从 `_enabled` 取：`enabled_descriptors()`（`:58-61`）、`select()`（`:63-86`）；`lookup()/importer()/account_connector()` 均先查 enabled（`:95-113`）。
- 配置来源：`BackendConfig.bangumi_enabled`（`backend/src/otakuneko_backend/config.py:33`，env `OTAKUNEKO_BANGUMI_ENABLED` `:64`）→ `ProviderConfig(provider_id="bangumi", enabled=True)`（`composition.py:108-111`）。除此之外生产没有 provider 配置入口；测试/脚本可直接注入 `provider_configs`（`backend/scripts/catalog_smoke.py:45-62`）。
- 无 Provider 管理 API/MCP 工具：HTTP 路由表（`http_api.py:1326-1395`）与 MCP 注册（`mcp/server.py:189`、`mcp/tools.py:22-131`）均无 provider 列表/启停/健康接口。

### A2 Provider 是否同时承担"数据源身份"与"具体访问方式"

是。`ProviderDescriptor` 同时含身份字段（`provider_id/provider_version/media_types/entity_kinds/languages`）、能力字段（`capabilities/auth_kind`）、访问控制字段（`default_timeout_ms/max_results_per_page`）与数据使用策略（`storage_policy`）（`provider_contracts.py:53-71`）；实际访问实现由 `ProviderRegistration.lookup/importer/account_connector` 三个字段承载（`:207-235`）。二者被同一 registry 条目绑定：`descriptor()`、`lookup()`、`importer()` 都以同一个 `provider_id` 取（`provider_registry.py:88-113`）。

后果示例：Bangumi API 与 Archive 必须共享同一个 `provider_version="archive-v1"`、同一组 capabilities、同一 timeout/分页/存储策略（`registration.py:26-40`）；无法表达"API 源与 Archive 源各自超时、各自存储策略、各自启停"。

### A3 是否存在独立 Source 概念

不存在。证据：
- grep `backend/src` 无 `SourceDescriptor`、`SourceRegistry`、`source_id`、`dataset_id`、`search_policy`、`local_first/local_preferred/online_preferred/offline_only` 等类型/常量（仅 personal memory / harness 中出现无关 `source_id`）。
- 离线数据源唯一表达是 `ProviderConfig.archive_paths`（`provider_registry.py:26`）与 `BangumiArchiveImporter(config.archive_paths)`（`registration.py:55`）。
- 存储层键只到 provider：`media_external_refs` PK `(provider, entity_type, external_id)`（`backend/migrations/sqlite/0002_catalog.sql:21-32`）；`media_source_values` PK `(media_id, provider, field_name)`（`:34-45`）；`catalog_imports` 只有 `provider` 且 UNIQUE active per provider（`:87-99`）。
- 结果：两个数据源无法拥有各自 active 快照、无法按 Source 记录观察时间/策略、无法按 Source 启停。

### A4 同一 Provider 能否注册多个 Source

不能（以现有类型）。`ProviderRegistration.__init__` 每类 Adapter 只有一个槽位（`provider_contracts.py:210-217`）；Registry 每个 provider_id 只允许一个 registration（`provider_registry.py:43-44`）。`archive_paths` 是元组，可传多个文件（`scripts/catalog_smoke.py:45-62` 从目录 glob 收集），但被同一 importer 聚合成**一份** snapshot（`archive.py:42-63` manifest 对所有 path 统一 sha256），不是多个独立 Source。

### A5 Bangumi API 与 Archive 能否同时启用

- 技术上：`register()` 总是构造 `BangumiLookup`（`registration.py:50-54`），仅当 `config.archive_paths` 非空时构造 importer（`:55`）；无 importer 时用 `replace` 从 capabilities 去掉 `catalog_import`（`:56-61`），其余仍是一个 registration（`:62-70`）。因此"同时存在"是同一对象内 lookup+importer 并存，不是两个 Source。
- 生产不可达：`composition.py:108-115` 只按 `config.bangumi_enabled` 生成 `ProviderConfig(provider_id="bangumi", enabled=...)`，**从不传 archive_paths**；`BackendConfig` 无 archive 路径字段（`config.py:17-43`，env 仅 `OTAKUNEKO_BANGUMI_ENABLED` `:64`）；`archive_paths` 在 `backend/src` 只命中 `provider_registry.py:26` 与 `registration.py:55`。当前唯一启用 Archive 的路径是显式脚本 `catalog_smoke.py --archive-dir --import-archive`（`scripts/catalog_smoke.py:35-41,83-102`）与测试（`backend/tests/backend/integration/test_archive.py:80` 附近构造 config）。
- 启停粒度：单个 `ProviderConfig.enabled` 同时控制 lookup 与 importer；无法只启 API 或只启 Archive。反向也不严格：`import_entities` 用 `registry.descriptor()` 取 descriptor（`catalog.py:747-753`；`provider_registry.py:88-90` 不检查 enabled），而 `registry.importer()` 才检查 enabled（`:101-105`）——导入路径实际上绕过 enabled 判定（当前无产品入口，风险有限）。

### A6 两者是否复用统一外部身份

是，复用程度很高：lookup 搜索结果与 Archive 记录都用 `ProviderEntityRef("bangumi", "subject", id, "https://bgm.tv/subject/{id}")`（`lookup.py:123-133`；`archive.py:162-172`），episode 用 `entity_type="episode"`（`archive.py:195-203`）。`media_external_refs` 以三元件为 PK（`0002_catalog.sql:21-32`），因此 API 与 Archive 的同一 subject 会落到同一条 external ref / 同一个 media。

但**无法区分来源**：schema 无 source/dataset 列；同一 ref 只有一行 `observed_at/source_updated_at`，后写覆盖；字段值 `media_source_values` PK `(media_id, provider, field_name)`（`:34-45`），API detail 物化与 Archive import 对同一字段会互相覆盖（last-writer-wins）；标题 provenance 的 `source` 只记录到 provider（`:4-19`），不是"api 或 archive"。这直接对应目标架构中"两个独立数据源"的缺失。

### A7 media_types/entity_kinds/capabilities 是否限制 Archive 数据

是，而且是硬限制（非文档性）：
- `ProviderDescriptor.supports()`：`media_type not in media_types or entity_kind not in entity_kinds` 即 False；语言为空集表示不限（`provider_contracts.py:68-71`）。
- 导入路径：`normalize_provider_entity()` 调用 `descriptor.supports(entity.media_type, entity.entity_kind, None)`，不成立即 `ValueError`（`:257-263`）；`CatalogService.import_entities` 在**进入事务前**逐条 normalize，任何一条失败整个导入失败（`catalog.py:752-753`）。
- Archive 侧：`_TYPE_TO_MEDIA={1:book,2:anime,3:music,4:game,6:tv}`，未知返回 `"other"`（`archive.py:30-36,206-210`），且 `read()` 对 subject 记录**不做类型过滤**（`:65-107`），所有 subject 都会产出实体。`BANGUMI_DESCRIPTOR.media_types={anime,manga,book,tv}`（`registration.py:29`）不含 music/game/other → 真实完整 Archive（必然含音乐/游戏条目）导入时会抛 ValueError（测试 `test_archive.py:124-132` 正断言该行为；fixture 只含 `type: 2`，`:32-60`，未覆盖 music/game）。
- entity_kinds：descriptor 声明 `{work,series,season,episode}`（`registration.py:30`），Archive 只产出 work/episode（`archive.py:167,198`），lookup 只产出 work（`lookup.py:128`）→ series/season 声明未被任何 Adapter 使用。
- 附带：`_media_type` 对缺失 type 默认 `"anime"`（`archive.py:206-209`），即无法识别的记录被当作 anime 而非拒绝，属于静默错分类。

### A8 不同 Source 能否有独立配置、健康状态、启停状态

不能：
- 配置：`ProviderConfig` 只有一个 `enabled`；在线参数与 `archive_paths` 同属一个 config（`provider_registry.py:17-26`）。
- 健康：无持久化健康模型；搜索时临时 `ProviderStatus(provider,status,error_code,retry_after_seconds)`（`catalog.py:81-86`），仅在本次 `CatalogSearchResult.providers` 返回（`:568-575`），不写库、不聚合、无后台探测；`/readyz` 只给 `{"bangumi":"enabled|disabled"}`（`http_api.py:745-756`）。
- 启停：单一 enabled；search 路径尊重 enabled（`provider_registry.py:58-86`），import 路径不尊重（见 A5）。
- ADR-0006 设计意图要求 registry 记录"来源与健康信息"（`docs/adr/ADR-0006-provider-capabilities-and-storage.md:22` 附近），实现中未落地（仅 descriptor 静态字段 + 瞬时 status）。

### A9 能否扩展 TMDB API、豆瓣、其他离线数据集

- 已有证据：TMDB 与 OpenLibrary 都按 Adapter 模式实现并注册 descriptor+lookup（`providers/tmdb/registration.py:25-52`；`providers/openlibrary/registration.py:23-34`），但 `composition.py:108-111` 只可能启用 bangumi，且 `BackendConfig` 无对应 env → **已注册但生产不可达**。
- 加新 Provider（豆瓣/TMDB 生产化）需要：①新增 provider 包（registration+lookup+descriptor）②手工改 `provider_registry.py:132-136` 的 `registers` 字典 ③若是可配置凭据，新增 env/配置映射到 `ProviderConfig`。即"可扩展，但扩展点集中在中央注册表 + 组合根"，与 ADR-0006 "只增加 Adapter、注册配置和 conformance tests"（`ADR-0006:22` 附近）仍有差距。
- 加"同一 Provider 的第二 Source"（如 Bangumi API + Archive 并存、TMDB 多镜像/多数据集）：**当前类型不支持**。`ProviderConfig` 的离线路径字段名写死 `archive_paths`（仅 bangumi 用），`catalog_imports` UNIQUE active per provider 也不允许多快照并存。

## 3. B1 完整调用链（函数 + path:line）

1. **HTTP 入口**：`Route("/api/v2/catalog/search", catalog_search, methods=["GET"])`（`backend/src/otakuneko_backend/http_api.py:1336`）→ `catalog_search`（`:779-797`）解析 query/media_types/entity_kinds/languages/providers（逗号分隔）/include_private/limit(默认 20)/cursor，构造 `CatalogSearchRequest` 并 `await runtime_services.catalog.search(_context(...), ...)`；`_context` 由服务端构造可信 `ServiceRequestContext`；响应经 `_json_response`（`:60-71`，借助 `_json_value` 递归展开 dataclass，`:46-57`）。
2. **MCP 入口（更窄）**：tool `media_search`（`backend/src/otakuneko_backend/mcp/tools.py:40-62`，参数仅 query/media_types/limit≤20/cursor）→ `tools.media_search`（`mcp/catalog.py:358-377`）构造 `CatalogSearchRequest(query, media_types, limit, cursor)` → 同一个 `CatalogService.search`；结果经 `project_search` 投影（`:141-162`：items[:20]、providers[:5]、给 `kind="media"|"candidate"`、counts/truncated/partial/fetched_at/next_cursor）。
3. **服务入口校验**：`CatalogService.search`（`backend/src/otakuneko_services/catalog.py:362-389`）：query strip 长度 1-200（`:365-367`）、limit 1..50（`:368-369`）、providers 数量≤5（`:370-371`）、provider 过滤器必须已启用否则 `ServiceError("provider_disabled")`（`:372-376`）。
4. **Provider 选择**：`registry.enabled_descriptors()` → `registry.select(media_types, entity_kinds, language=next(iter(languages),None), provider_ids=providers)` 截断到 MAX_PROVIDERS（`:372-383`；`provider_registry.py:63-86`，媒体类型/粒度按交集非空判定，语言仅在 descriptor 声明语言集时判定）。
5. **游标**：`_digest(request)` 绑定 query/media_types/entity_kinds/languages/providers/include_private/limit 的 sha256（`:224-236`）；有 cursor 时 `_decode_cursor`（`:388-389,250-270`，校验 v==2、digest 相等、offset/turn≥0，失败 `invalid_cursor`）。
6. **本地 SQL**：只读事务（`:391`）→ `check_context_access(tx, context, "catalog.read")`（`catalog.py:352-360` → `services/context.py:20-77`，仅 SELECT 会话/用户/委托校验）→ `normalize_catalog_title`（`services/normalization.py:6-7`，NFKC+casefold+空白折叠）→ `tx.search_local(...)`（`catalog.py:395-406` → `backend/src/otakuneko_infrastructure/catalog_repository.py:380-460`）：固定 `m.lifecycle='active'` + 可见性（public 或 private+owner，`:394-399`），media_types/entity_kinds/languages 过滤（`:403-417`），**ORDER BY `m.updated_at DESC, m.media_id DESC`**（`:422`），sqlite 且关键词≥3 字符时先走 "最近 512 行 MATERIALIZED CTE + LIKE" 分支（`:423-438`），否则 sqlite 走 FTS5 `media_title_search MATCH`（`:439-444`）/ 其他方言走 `media_titles.normalized_title LIKE`（`:445-450`），最后 LIMIT/OFFSET（`:451-459`）。
7. **本地结果转 DTO**：`local_items=[_summary_from_row(row)...]`（`catalog.py:407,211-221`），`confirmed=list(local_items)`、`candidates=[]`、`partial=False`、`deadline=now+3.0s`（`:408-413`）。
8. **远程计划**：`slots = request.limit - len(local_items)`（`:451`），`if slots:` 才构建 available（`:453-467`）：游标已耗尽的 provider 跳过（`:456-460`），无 lookup/无 `lookup_search` capability 的 provider 标 unsupported + partial（`:461-466`）；配额按 `(index-turn) % len(selected)` 轮转（`:469-475`）。
9. **远程执行**：pending 每人 `limit=min(quota, descriptor.max_results_per_page)`（`:477-485`），`asyncio.gather(fetch_provider...)`（`:486-488`）；`fetch_provider`（`:415-449`）：剩余 deadline≤0 → `ProviderStatus("timeout")`；`timeout=min(default_timeout_ms/1000, remaining)`；`asyncio.wait_for(lookup.search(ProviderSearchRequest(query, media_types, entity_kinds, language=next(iter(languages),None), limit, cursor=provider_cursors.get(pid), deadline_ms=...)), timeout)`；`TimeoutError→timeout`、`ProviderError→status(error.kind)`、其它异常→`unavailable/provider_invalid_response`。
10. **响应处理与归一化**：逐 provider（`:489-521`）：page 或 status → `statuses_by_id`；`len(page.items)>limit` 或任一条 `_validate_search_item` 失败（`:1126-1134`：ref.provider 必须一致、`descriptor.supports(media_type,entity_kind,language)` 必须成立、titles 非空且标题≤512）→ **整个 provider 页作废**并标 `unavailable/provider_invalid_response`（`:496-520`）；通过则记录 `provider_cursor_next[pid]=page.next_cursor`（`:521`）。
11. **身份解析 / 去重 / 候选**（`:522-551`）：新只读事务 + `catalog.read`；对每条结果 `tx.find_by_external_ref(provider,entity_type,external_id)`（`catalog_repository.py:36-51`）；命中则 `tx.get_visible_media(tenant,owner,media_id)`（`:530-532`；`infrastructure/repositories.py:268-282`），可见则转 `MediaSummary` 并按 media_id 去重后追加 confirmed（`:533-537`，注意 `confirmed` 初始含本地结果，因此本地/远程同 media 去重）；否则构造 `MediaCandidate`（`:538-551`，无 fetched_at/freshness）。
12. **排序/分页/返回**（`:552-579`）：`confirmed.sort(title.casefold)`、`candidates.sort((-score, provider, external_id))`、`items=confirmed+candidates`（本地与已物化永远在候选前）；`has_more_local = len(local_rows)==limit`；`has_more_provider = any(pid 不在 provider_cursor_next 或 其值非 None)`；任一为真则 `_encode_cursor(digest, offset+len(local_rows), provider_cursor_next, turn)`（`:239-247`，base64url JSON `{v:2,digest,offset,providers,turn}`）；`CatalogSearchResult(fetched_at=utc_now)`（`:568-579`）。

补充（入口差异）：HTTP 暴露 providers/languages/entity_kinds/include_private/limit≤50；MCP 只暴露 query/media_types/limit≤20/cursor，且投影截断 items≤20/providers≤5（`mcp/tools.py:40-62`；`mcp/catalog.py:141-162`）。HTTP 与 MCP 均**没有** catalog import/ensure_external_entity/refresh_media/link_external_ref 入口：HTTP 路由表 `http_api.py:1326-1395` 只有 search/media/broadcasts 三个 catalog 路由；MCP 只注册只读工具（`mcp/server.py:189`、`mcp/tools.py:22-131`）。

## 4. B2 数据源选择（12 问）

1. **本地 SQL vs 远程如何决定**：无条件先查本地（`catalog.py:391-406`），再以 `slots=request.limit-len(local_items)` 决定是否查远程（`:451-453`）。没有"选择来源"的决策函数。
2. **是否有明确查询策略**：无。`CatalogSearchRequest` 无策略字段（`:44-53`）；grep 全仓无 `local_first/local_preferred/online_preferred/offline_only/search_policy/strategy` 实现（仅 ADR/报告类文本）；也没有策略枚举或 policy 参数。
3. **本地结果达 limit 是否直接阻止远程**：是。`slots=0` → `available` 不构建 → pending 为空 → gather 空；测试明确断言本地满页时 `lookup.calls == []`（`backend/tests/backend/unit/test_media_search.py:131-174`，断言在 `:150-153` 附近）。
4. **能否只查本地**：请求层不能。providers 传空字符串会被当 None（"全部"），传未启用 provider 会 `provider_disabled`（`catalog.py:373-376`）；唯一途径是部署组合根不启用任何 provider（`composition.py:108-111`），此时本地检索仍可用（`backend/tests/backend/integration/test_catalog_routing.py:80-98` 覆盖"disabled provider 不影响本地库"）。
5. **能否强制在线**：不能。无参数；且本地结果先占满 limit，远程只能在剩余 slot 且永远排在已确认结果之后（`:554-556`）。
6. **能否要求最新数据**：不能。无 force/fresh/refresh 参数；`refresh_media` 无产品入口（`catalog.py:709-736` 仅服务方法）；`StoragePolicy.cache_ttl_seconds` 未被任何代码读取（grep 仅 `provider_contracts.py:44` 定义与三处 registration 赋值）；也没有本地缓存层，因此每次未被本地填满的搜索都会实时请求在线 API。
7. **能否指定 Provider**：HTTP 可以（`providers` 逗号分隔 → `http_api.py:783-791` → `catalog.py:370-383` → `registry.select(provider_ids=...)`，`provider_registry.py:71-75`）；MCP 不可以（`mcp/tools.py:47-54` 无 providers 参数）。
8. **能否指定 Source**：不能，无 Source 概念（见 A3）。
9. **是否多 Source 并行**：无多 Source；多 **Provider** 并行：`asyncio.gather`（`catalog.py:486-488`），同一 Provider 不会并发多源。
10. **超时/调用预算/失败回退**：总预算 `SEARCH_DEADLINE_SECONDS=3.0`（`:35-37,413`）；每个 provider 实际超时 `min(descriptor.default_timeout_ms/1000, remaining)`（`:421`），`asyncio.wait_for` 包裹（`:423-436`）；配额轮转（`:469-475`）是唯一的"调用量分配"；无重试、无单 provider 独立预算、无缓存/限流器（rate limit 只能由 `ProviderError.retry_after_seconds` 表达为状态，`:439-445`）。
11. **不可用如何降级**：逐 provider 降级为 `ProviderStatus(status ∈ timeout/rate_limited/unauthorized/not_found/unavailable/invalid_response/unsupported)` 且 `partial=True`（`:437-449,491-520`），不抛异常；本地与其它 provider 结果照常返回；但 `providers` 只含被查询过的 provider（`:568-575`），未查询/被跳过者不可见。
12. **是否可能因本地数量充足漏掉更相关在线结果**：会。本地命中数达到 limit 时完全不查在线（`:451-453`）；即使未满，远程也仅填剩余 slot，且 `items` 顺序固定为"本地/已确认在前、候选在后"（`:552-556`），本地结果内部按标题 casefold 排序而非相关性（`:552`；SQL 侧按 `updated_at DESC`，`catalog_repository.py:422`）。

**"本地优先"实际语义判定**：代码上等于 **"限额剩余填充（slot-filling）"**——本地优先是为了减少在线调用/延迟的成本优化，而非召回或一致性策略。分支条件只有 `slots = limit - len(local_items)` 与 `if slots:`（`catalog.py:451-453`）；本地查询不计算相关性分数（FTS/LIKE 仅作为过滤条件，排序用 `updated_at DESC`），因此不存在"本地候选与在线候选统一排序"的机制。副作用：本地满页时的返回 `partial=False` 且 `providers=()`（`:412,568-575`），客户端无法得知"远程本轮未查询"。

## 5. B3 结果类型、物化、去重与分页

- **DTO 模型**（`catalog.py:44-96`）：`CatalogSearchRequest`（`:44-53`，无策略/来源/新鲜度字段）；`MediaSummary`（`:56-65`：media_id/media_type/entity_kind/title/original_language/release_year/is_private/title_source）；`MediaCandidate`（`:68-78`：provider/entity_type/external_id/media_type/entity_kind/title/language/release_year/score，**无 fetched_at/source_updated_at/freshness**）；`ProviderStatus`（`:81-86`）；`CatalogSearchResult`（`:89-96`：query/items/providers/partial/fetched_at/next_cursor）。
- **已物化 vs 未物化如何区分**：服务层靠类型（`MediaSummary` 有 media_id，`MediaCandidate` 只有 provider 三元组）；MCP 投影显式加 `kind`（`mcp/catalog.py:124-138`：`"kind":"candidate"` 或 `"kind":"media"`）；HTTP 无 kind 字段，只能由字段形状推断（`_json_value` 展开 dataclass，`http_api.py:46-57`）。
- **Candidate 是否自动写库**：否。search 中没有 `_persist_entity`/`attach_external_ref`/`upsert_*` 调用；Candidate 仅构造 DTO 返回（`catalog.py:526-551`）。只有 `ensure_external_entity/refresh_media/import_entities/link_external_ref` 会写（`:648-818`），且均无 HTTP/MCP 入口（`http_api.py:1326-1395`；`mcp/tools.py:22-131`），仅脚本/测试调用（`scripts/catalog_smoke.py:83-102`）。
- **结果是否含来源/provider 原始 ID/获取时间/新鲜度**：Candidate 有 provider/entity_type/external_id/score，但无 raw URL、无 fetched_at/source_updated_at；`MediaSummary` 只有 `title_source`（provider provenance）；结果级 `fetched_at` 是搜索响应时刻（`:577`），不是数据观测时间。`ProviderSearchPage` 明明有 `fetched_at/source_updated_at`（`provider_contracts.py:171-177`），search 只使用 `partial/next_cursor`（`catalog.py:503-521`），其余被丢弃。
- **本地与远程如何去重**：外部 ref 精确匹配 `(provider,entity_type,external_id)`（`:526-528`）；命中且当前用户可见 → 转为本地 `MediaSummary`，并按 media_id 与已有 confirmed（含本地）去重（`:533-537`）。无标题/NKF 模糊去重、无跨 Provider 合并。
- **跨 Provider 同作品识别**：无。搜索不做任何身份归并；同一作品通过不同 Provider 搜索会得到多个 `MediaCandidate`（provider 不同即外部键不同）。`MediaMergeService` 处理的是"账号快照 → 本地记录"的用户确认合并（`services/media_merge.py:249-812`，HTTP 路由 `http_api.py:1382-1392`），与搜索候选无关。
- **混合分页是否重复/遗漏/顺序不稳定**：分页由"本地 offset + 每 provider 独立 cursor + turn 轮转"三部分组成（`:451-475,557-567`）：
  - 本地用 `updated_at DESC` 的 offset 分页（`catalog_repository.py:422`），翻页期间若有新 media 写入会导致偏移，出现重复/遗漏（offset 分页固有，digest 只绑定查询参数，不绑定数据版本，`:224-236`）。
  - provider cursor 只在"该 provider 被查询过"后写入 cursor map（`:521`）；未查询的 provider 在下一页才会被轮转查询（配额轮转 `:469-475`，turn 持久化在 cursor 中），设计上有意分摊，但同一查询跨页时各 provider 的出现顺序随 turn 变化，客户端看到的其实是"按页轮转"的拼接而非稳定全局序。
  - 候选之间无去重：两个 Provider 返回同一作品会各出现一次；候选与已确认之间仅按 media_id 去重（`:535`）。
  - 潜在不稳定：`language=next(iter(request.languages), None)` 对 `frozenset` 取任意元素（`:380,429`），同一请求在不同 hash seed 进程下可能选中不同 language，进而影响 provider 选择/请求参数（HTTP 把逗号列表装进 frozenset，`http_api.py:788-791`）。
  - 静默降级：registry.select 对 media_types/entity_kinds 采用"交集非空即保留"（`provider_registry.py:79-84`）。用户只请求 bangumi 不支持的 media_type（如 music）时 selected 为空，返回 `providers=()`、`partial=False`，无任何"未查询/不支持"提示（`catalog.py:412,568-575`）。
- **cursor digest**：`_digest` 覆盖 query/media_types/entity_kinds/languages/providers 原序/include_private/limit（`:224-236`）；`_encode_cursor` 存 `{v:2,digest,offset,providers,turn}`（`:239-247`）；`_decode_cursor` 校验结构/摘要/非负（`:250-270`）。不同 query 或不同 filter 复用 cursor 会 `invalid_cursor`（测试 `test_media_search.py:98-128`）。digest 不包含任何策略维度（现状无策略），也没有数据版本，因此无法防止并发写入导致的页间漂移。

## 6. B4 四种模式改造难度评估（只评估，不实现）

| 模式 | 现状距离 | 关键改造点 | 难度 |
| --- | --- | --- | --- |
| `auto`（当前） | 已存在 | 仅需显式参数/元数据（模式值、是否查询远程、providers 已查询状态） | 低 |
| `local_preferred` | 近似当前但语义不同 | 需明确"本地优先仍查远程以补相关性/新鲜度"：改 `slots` 逻辑、把远程结果带上排名元数据、返回"已查询/未查询"状态（`catalog.py:451-475,552-567`） | 低-中 |
| `online_preferred` | 无 | 需先查远程、再本地补齐；本地/远程统一去重与排序（本地无 score，需引入相关性分数或规则）；双游标分页（本地 offset + provider cursor）与 turn 语义重审（`:451-475,552-567`） | 中-高 |
| `offline_only` | 无（只能靠部署禁用 provider） | 跳过 provider plan，返回明确策略状态/partial 语义；本地不足 limit 时不置 next_cursor（`:451-453,557-567`） | 低 |

- **最合适的策略决策位置**：`CatalogService.search` 中、registry 选择之后、本地查询之前——即 `catalog.py:383` 与 `:391` 之间插入 `_build_plan(request, selected)`，决定：是否查本地、本地取多少、provider 配额/是否查询、排序与去重策略、返回元数据。同时必须改：
  - `CatalogSearchRequest`（`:44-53`）增加 mode/source 维度；
  - `_digest`（`:224-236`）纳入策略，避免跨策略复用 cursor；
  - `http_api.py:779-797` 与 `mcp/tools.py:40-62`/`mcp/catalog.py:358-377` 的参数与投影；
  - `catalog.py:451-475`（配额）、`:552-567`（排序/分页）。
- **可复用既有代码**：`registry.select` 的 media_type/entity_kind/language/provider_ids 过滤；`fetch_provider` 的 deadline+`asyncio.wait_for` 与 `ProviderStatus` 降级；per-provider cursor + `turn` 轮转；`ProviderSearchPage.partial`；`normalize_catalog_title`/`_like`；现有 PagedLookup/并发 barrier 等测试设施（`test_media_search.py:57-260`）。

## 7. 场景 B 行为判定（搜索未收藏动画）

结论：**搜索路径不产生 Catalog 业务写入**。判定依据：
- search 全程无 `_persist_entity`/`attach_external_ref`/`upsert_title`/`upsert_source_value`/`upsert_rating`/`create_import` 调用（`catalog.py:362-579` 对仓储只调用 `search_local`、`find_by_external_ref`、`get_visible_media`，均为 SELECT）；未命中 ref 时只构造 `MediaCandidate` 返回（`:538-551`）。
- 与写路径对比：`ensure_external_entity`（`:683-707`）、`refresh_media`（`:709-736`）、`import_entities`（`:738-818`）、`link_external_ref`（`:648-681`）才会写；这四个方法在 `backend/src` 内除定义外无调用方，HTTP/MCP 也无入口（见 B1 补充），仅 `backend/scripts/catalog_smoke.py:83-102` 与 tests 调用。`get_media` 亦为只读（`:581-598`）。
- 实际副作用（非 Catalog 数据写）：
  - 每次搜索至少 2 类数据库连接/事务：本地查询事务（`:391-406`）+ 每个有返回的 provider 各一个只读事务（`:522-537`）；sqlite 每次 transaction 都会执行 `PRAGMA foreign_keys/journal_mode=WAL/synchronous=FULL` 并 `commit()`（`infrastructure/database.py:66-82`，WAL 模式是库级持久设置，非业务数据）。
  - 每次未被本地填满的搜索都会实时调用在线 Provider（`lookup.py:57-92`，POST `/v0/search/subjects`），无缓存/无 TTL 生效，因此重复搜索产生重复外部请求。
  - 即使 provider 结果命中已有 external ref，也只读 `get_visible_media`，**不更新** `observed_at/source_updated_at`（`catalog.py:526-537`，对比 `attach_external_ref` 的写路径）。
- 因此"用户搜索但不收藏"不会留下 media_items/media_external_refs/media_titles/media_source_values 等行；痕迹仅在外部 API 调用与连接开销。若未来把物化塞进搜索，会违反 ADR-0006 的设计意图"搜索、解析实体、保存本地媒体库是不同业务步骤"（`docs/adr/ADR-0006-provider-capabilities-and-storage.md:20` 附近）。

## 8. 关键缺陷候选（按倾向分级）

- **P0-候选 / 需运行验证：真实 Bangumi Archive 无法完整导入**。Archive 无类型过滤地产出 music/game/other（`archive.py:30-36,65-107,206-210`），而 `BANGUMI_DESCRIPTOR.media_types` 不含这些（`registration.py:29`），`normalize_provider_entity` 在事务前硬拒绝（`provider_contracts.py:263`；`catalog.py:752-753`）→ 整批导入失败而非跳过不支持条目。影响：目标架构中"Archive 作为独立数据源/基础目录"实际不可用；现有测试 fixture 只含 type=2（`test_archive.py:32-60`），未覆盖。需用真实 Archive 验证（本次禁止运行）。
- **P1：Provider/Source 概念耦合**。无 Source 实体，同一 Provider 只能一套 lookup/importer/timeout/存储策略（`provider_contracts.py:207-235`；`provider_registry.py:17-26`）；API 与 Archive 共用 `provider="bangumi"` 命名空间（`0002_catalog.sql:21-32`），字段值按 `(media_id,provider,field_name)` 互相覆盖（`:34-45`），无法独立启停/健康/新鲜度/优先级。目标架构的"独立数据源"当前无落点。
- **P1：Archive 无产品入口**。`composition.py:108-115` 不传 `archive_paths`，`config.py:33` 只有 `bangumi_enabled`；HTTP/MCP 无 import 路由/工具（`http_api.py:1326-1395`；`mcp/tools.py:22-131`）。现状只能靠 `backend/scripts/catalog_smoke.py` 手工导入，属于运维脚本而非产品能力。
- **P1：本地满页即屏蔽在线，且无策略/无提示**。`slots=limit-len(local)` + `if slots:`（`catalog.py:451-453`）使本地占满时零在线调用；`partial=False`、`providers=()`（`:412,568-575`），客户端无法区分"没查"与"查了没结果"，也无法请求强制在线/最新（无参数，`:44-53`）。影响召回与可控性。
- **P1：排序语义不是相关性**。本地 SQL 按 `updated_at DESC`（`catalog_repository.py:422`），服务层 confirmed 按标题 casefold（`catalog.py:552`），候选按 provider score（`:553`），拼接顺序"本地永远在前"（`:554-556`）；无统一 rank、无跨源排序策略。
- **P2：无新鲜度/缓存/观测时间**。`cache_ttl_seconds/max_retention_days` 仅声明未消费（`provider_contracts.py:44-45`）；Candidate 无 fetched_at（`catalog.py:68-78`）；`ProviderSearchPage.fetched_at/source_updated_at` 丢弃（`:171-177,503-521`）；搜索命中不更新 observed_at（`:526-537`）。
- **P2：enablement 语义不一致**。search 尊重 enabled（`provider_registry.py:58-113`），`import_entities` 只用 `descriptor()`（`catalog.py:747-753`；`provider_registry.py:88-90` 不检查 enabled）→ 理论上可对 disabled provider 执行导入（当前无入口，影响有限）。
- **P2：`enabled_by_default` 是死字段**。`provider_contracts.py:65` 定义后无任何读取方；ADR-0006 所述"所有来源 enabled_by_default=false"（`ADR-0006:35` 附近）在实现里靠 ProviderConfig.enabled 默认 False，字段本身无作用。
- **P2：静默降级/不稳定输入**。media_types 交集选择导致请求 music 等类型时无 provider 且无提示（`provider_registry.py:79-84`）；`next(iter(frozenset))` 选 language 可能跨进程不稳定（`catalog.py:380,429`）；`_media_type` 缺 type 默认 anime（`archive.py:206-209`）会静默错分类。
- **P2：分页在并发写入下可重复/遗漏**。本地 offset 分页 + `updated_at DESC`（`catalog_repository.py:422`）且 cursor 不含数据版本（`catalog.py:224-236`）；跨页 turn 轮转让各 provider 出现时机变化（`:469-475`）。
- **P2：入口能力不对称**。HTTP 支持 providers/languages/entity_kinds/include_private/limit≤50；MCP 仅 query/media_types/limit≤20/cursor（`http_api.py:779-797` vs `mcp/tools.py:40-62`）；MCP 无法按 provider 限定，无法表达"指定源"。

## 9. 现有可复用能力

- Provider 选择/过滤：`ProviderRegistry.select` 已支持 media_types/entity_kinds/language/provider_ids（`provider_registry.py:63-86`），可作为未来 Source 路由的输入层。
- 能力声明与校验：`ProviderDescriptor.capabilities` + `ProviderRegistration` 的"声明即实现"校验（`provider_contracts.py:207-235`）；`normalize_provider_entity`（`:257-293`）可直接复用于新 Adapter 输出校验。
- 存储策略：`StoragePolicy` 及 `policy_id` 已持久化到 source_values/ratings/images（`catalog.py:1001-1038`；`catalog_repository.py:267-378`），可作为 Source 级数据使用/保留策略的基础。
- 远程查询基础设施：`fetch_provider` 的剩余时间预算 + `asyncio.wait_for` + `ProviderStatus` 错误映射（`catalog.py:415-449,489-520`）；per-provider cursor + `turn` 配额轮转（`:451-475,557-567`）。
- 身份/去重：`find_by_external_ref`→`get_visible_media`→`MediaSummary` 的确认链路（`catalog.py:522-551`；`catalog_repository.py:36-51`；`repositories.py:268-282`）。
- 导入管线：`create_import/add_staging_record/list_staging_records/supersede_active_imports`（`catalog_repository.py:569-629`；`catalog.py:738-818`），支持 staging→active→superseded/failed 状态与历史快照保留。
- Archive 可移植能力：`manifest()` sha256 快照校验（`archive.py:50-63`）、按文件名分流的 JSONL 读取（`:65-107`）、subject/episode/relation 归一化（`:110-203`）。
- 测试资产可复用：PagedLookup/并发 barrier/本地满页不调远程/provider 页候选不丢/cursor query 绑定等（`backend/tests/backend/unit/test_media_search.py:57-296`）；路由与导入状态测试（`test_catalog_routing.py:33-258`）。
- 双数据库适配：SQL 的 sqlite FTS5 与 postgres 分支（`catalog_repository.py:423-450`）、事务封装（`database.py:66-125`）已具备。

## 10. 无法确认 / 需运行验证事项

1. 真实 Bangumi Archive 中 music/game/other 条目比例，以及导入是否如代码推断在 normalize 阶段整体失败（受本次"禁止运行脚本/数据库"约束，未验证；测试仅覆盖 type=2 fixture，`test_archive.py:32-60,124-132`）。
2. Bangumi `POST /v0/search/subjects` 在请求未传 media_types 时的默认返回类型集合：`lookup.py:58-70` 会显式传全部 5 种 type（含 3/4），若响应含 music/game，则 `_validate_search_item` 会让整个 provider 页判为 `unavailable/provider_invalid_response`（`catalog.py:507-520`）——需网络验证（本次禁止）。
3. 生产部署是否实际通过 `backend/scripts/catalog_smoke.py --import-archive` 手动导入 Archive（脚本存在，但非产品路径）；在线 Bangumi 是否在真实环境中启用（`OTAKUNEKO_BANGUMI_ENABLED`）- 需运维确认。
4. sqlite `search_local` 的"最近 512 行 MATERIALIZED CTE"分支在真实数据量下的命中行为/FTS5 排序，及 `offset>=512` 时的性能/结果差异（`catalog_repository.py:423-450`）——需运行验证。
5. HTTP `fetched_at` 与 Provider 响应时间字段的语义一致性（现在只是 search 响应时刻，非 provider 观测时刻），以及客户端是否依赖该字段——需前端/产品确认。
6. ADR-0006/ADR-0013 的"来源与健康信息记录在 registry"是否另有未合并实现——本次仅按当前工作区代码判断，未核查远端分支（工作区为 Reconstruction Worktree）。
