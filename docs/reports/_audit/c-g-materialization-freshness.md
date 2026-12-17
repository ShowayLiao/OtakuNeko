# C/G 域审计：Media Catalog 物化、来源字段与 Archive/API 新鲜度

- 审计方式：只读静态代码审计（grep/read），未运行 pytest、脚本、数据库或网络；除本笔记外未修改任何文件。
- 审计对象：`backend/src/`（otakuneko_services / otakuneko_infrastructure / otakuneko_backend / otakuneko_migration）、`backend/migrations/{sqlite,postgresql}/`、`backend/tests/backend/`、`backend/scripts/`。`docs/adr/` 只作为设计意图参考，不作为实现证据；测试只作为行为旁证，并区分契约测试与真实产品路径。
- 审计目标（用户定义，**非现状**）：公共检索与 Media Catalog 持久化分离；Archive 为可安装/可替换的独立只读索引（不直接写 media_items）；Catalog 只物化实际需要长期管理的作品（尤其已进入 Personal Library 的）；数据源有独立新鲜度/版本/来源优先级；字段级 provenance。

## 1. 结论速览

1. 【已实现】`CatalogService.search` 全程只读、不物化：只读本地库并构造候选，无任何 DB 写（`backend/src/otakuneko_services/catalog.py:391-407,522-551,568-579`）。
2. 【未实现】"搜索候选 → 身份解析 → Media 物化 → 收藏"没有产品通路：HTTP/MCP 无 materialize/link/refresh 路由，`library.add` 要求 `media_id` 已存在（`backend/src/otakuneko_backend/http_api.py:838-861`；`backend/src/otakuneko_services/library.py:253-255`）。
3. 【未实现，阻断】生产身份无法获得 `catalog.maintain`（`backend/src/otakuneko_services/contracts.py:202-236`；`identity.py:206,218,393`），而所有 public Media 创建/刷新入口都 require 它（`catalog.py:657,687,705,711,734,757,775,796,803`）；测试与 smoke 脚本靠伪造 scope 绕过（`tests/backend/integration/test_archive.py:20-21`、`contracts/test_media_identity.py:30-31`、`scripts/catalog_smoke.py:82`）。
4. 【未实现】Archive 导入只有脚本入口：`catalog.import_entities` 唯一调用方是 `backend/scripts/catalog_smoke.py:93-100`（`--import-archive`），无 HTTP/Worker/MCP 接线；生产组合根也不注入 `archive_paths`（`backend/src/otakuneko_backend/composition.py:108-115`）。
5. 【已实现】单一外部身份映射：Archive 与在线 API 共用 `(provider, entity_type, external_id)` 与 `media_external_refs`（`providers/bangumi/archive.py:162-165,196`；`providers/bangumi/lookup.py:124-126,183-186`；`backend/migrations/sqlite/0002_catalog.sql:21-32`）。
6. 【已实现】Media 稳定 ID：`uuid4` 新建 + 按 external ref 复用；重导不重建 `media_id`，迁移 0001-0012 不重建 `media_items`（`catalog.py:927-956`；`0005_media_title_provenance.sql` 仅重建 `media_titles`）。
7. 【已实现】标题级 provenance：每来源独立标题行 + `canonical_title_source` + `preferred_title` 确定性排序（`0005_media_title_provenance.sql:1-2,20-44`；`backend/src/otakuneko_infrastructure/catalog_repository.py:163-169`；`catalog.py:957-1000`）。
8. 【部分实现】字段 provenance 存储存在但不可用：`source_updated_at` 列齐全而所有 Provider/Importer 从不赋值（`backend/src/otakuneko_services/provider_contracts.py:93-106,145`；grep providers 无赋值），`completeness` 恒默认 `'complete'`（`:146`）；故 DB 中这些列实际全为 NULL。
9. 【已实现（缺陷形态）】字段/评分/图片/标题均为无条件 upsert，无新旧时间或版本比较；缺失字段不删除 → 旧 Archive 重导可覆盖较新 API 值，而 API 缺失字段不会清空旧值（`catalog_repository.py:177-252,267-298,313-345,355-378`；`catalog.py:958-1015`）。
10. 【已实现】个人数据隔离：Catalog 写路径只写 `media_*` 表，不写 `library_items/progress_records`；`library_items.custom_title` 覆盖仅对本人 Library 显示且刷新不清除（`0001_business_core.sql:127-139`；`repositories.py:389-405`；`tests/backend/integration/test_stage04_provider_provenance.py:295-394`）。
11. 【未实现】跨 Provider 同作品不自动合并、无人工目录合并：同名不同 Provider 得到两个 media 与两条 library_items；`MediaMergeService` 只合并账号快照的 Library/Progress 字段（`tests/backend/contracts/test_media_identity.py:117-160`；`0004_media_merge.sql`；`services/media_merge.py:812+`）。
12. 【部分实现】Archive 数据集版本只落在 `catalog_imports` 行（`snapshot_version/checksum/status/activated_at`），未与 media/字段绑定；每 provider 仅一个 active，无安装/激活/回滚 API（`0002_catalog.sql:87-99`；`catalog.py:756-793`；`catalog_repository.py:615-629`）。
13. 【未实现】Archive 不是独立只读索引：Importer 经 `import_entities → _persist_entity` 直接写 `media_items/media_titles/media_external_refs/media_source_values/media_ratings/media_relations/broadcast_slots`（`catalog.py:781-793,913-1113`）。
14. 【未实现】数据 TTL / 字段级过期 / staleness / stale-while-revalidate 全无：`StoragePolicy.cache_ttl_seconds/max_retention_days` 无消费者（`provider_contracts.py:44-45`），搜索每次实时调用 Provider，无缓存与条件请求。
15. 【部分实现】Schema 有可复用底座（`media_source_values` 的 `(media_id,provider,field)`、`catalog_imports` 快照、`source_updated_at` 列），可扩展独立 Source Index，但现有键无法表达 dataset/多源共存（详见 G12）。

## 2. C1 逐问：Media 实体创建过程

### C1-1 哪些操作会创建 Media Entity（完整入口清单）

| 入口 | 代码位置 | 可达性 |
|---|---|---|
| `CatalogService.import_entities`（批量）→ `_persist_entity` | `catalog.py:738-818`（persist `781-789`；`_persist_entity 913-1042`） | 仅脚本/测试；需 `catalog.maintain`；`scripts/catalog_smoke.py:93-100` |
| `CatalogService.ensure_external_entity`（按 ref 实时物化） | `catalog.py:683-707`（persist `704-706`） | 无生产调用者，仅测试（`test_stage04...py:152,332` 等）；需 maintain |
| `CatalogService.refresh_media`（已有 Media 刷新，走 `_persist_entity(existing_media_id)`） | `catalog.py:709-736` | 无生产调用者；需 maintain |
| Legacy 一次性离线导入器 | `backend/src/otakuneko_migration/legacy_import/importer.py:975,985,1000`；`backend/scripts/import_legacy.py:20` | 离线 CLI，非运行时服务 |
| `LibraryService.create_local_media`（**私有** Media + local 标题） | `library.py:146-216` → `repositories.py:330-356`；HTTP `POST /api/v2/library/media`（`http_api.py:813-823,1341`） | 唯一产品可达的 Media 创建路径，但无 external ref |
| （非创建）`AccountSyncService.create_remote_snapshot` 只解析 `resolved_media_id`，未命中留空 | `backend/src/otakuneko_services/account_sync.py:585-606`；其余同步方法为占位 `655-673` | 不创建 Media |

- 全仓写 `media_items` 的 SQL 只有两处：`catalog_repository.py:113`（create_public_media）与 `repositories.py:341-345`（create_local_media）。因此不存在第三条创建路径。
- 结论：产品运行时没有创建/物化 public Media 的入口；维护类方法都存在但未接线。

### C1-2 搜索是否可能触发自动物化

不会。`search` 只读本地（`catalog.py:391-407`），对 Provider 结果先按 ref 查库（`522-528`），命中则返回本地摘要（`530-537`），未命中只构造 `MediaCandidate`（`538-551`），响应 `fetched_at=utc_now()` 不落库（`568-579`）；搜索路径无任何写调用，命中也不会更新 external ref 的 `observed_at`（仅创建时写，见 `946-954`）。`ProviderSearchPage.fetched_at`（`provider_contracts.py:171-177`）未被消费。

### C1-3 用户收藏时是否保证创建本地 Media

不保证，且恰恰相反：`library.add` 先 `tx.get_visible_media`，不存在直接 `not_found`（`library.py:253-255`），重复收藏报 `duplicate_library_item`（`261-264`），然后只建 `library_items`（`267-285`）；HTTP `library_add` 也只收 `media_id`（`http_api.py:838-861`）。Account Sync 路径无创建 Media 逻辑（占位 `account_sync.py:655-673`）。唯一"收藏即创建"是 `create_local_media` + `add` 的组合，但它产生的是**私有、无外部身份**的 Media（`library.py:177-207`）。

### C1-4 Online Lookup 与 Archive Import 是否共享身份映射

是。两者都是 `provider="bangumi"`、`entity_type="subject"`、同一 external id 命名空间：Archive `archive.py:162-165` vs 在线 `lookup.py:124-126,183-186`；落同一 `media_external_refs` 表且 PK 为 `(provider,entity_type,external_id)`（`0002_catalog.sql:21-32`）。衍生后果：
- 同一 subject 的 Archive 与 API 数据争用同一 ref 行、同一 `media_source_values` 行、同一 provider 的标题 primary（见 C2 场景 1/2）。
- Episode 只有 Archive 能导入（`archive.py:185-203`，`entity_type="episode"`），在线 lookup 对非 subject 直接 `ProviderError("unsupported")`（`lookup.py:94-108`），因此在线 API 无法刷新 Episode Media。
- `link_external_ref` 可把第二 Provider ref 挂到同一 public Media（`catalog.py:648-681`），但需 maintain、且是人工操作，不是自动合并。

### C1-5 已存在 Media 如何更新（upsert 语义、revision、updated_at、字段覆盖）

创建：`create_public_media`（revision=1、lifecycle='active'、`catalog_repository.py:100-128`）。
更新（`_persist_entity`，`catalog.py:913-1042`）：
- 身份：优先 `existing_media_id`，否则 `find_by_external_ref` 复用 `media_id`（`927-956`）；external ref **不更新**（`946-954` 只在创建时写 `observed_at`、`source_updated_at`）。
- 标题：先 `clear_primary_titles(media_id, provider)` 把该 provider 旧 primary 降级（`957`；`catalog_repository.py:171-175`），再逐条 `upsert_title`，首条或声明为 primary 的成为 primary（`958-970`）；`UNIQUE(media_id,source,title_type,language,title)` 冲突时**无条件**覆盖文本/时间戳（`catalog_repository.py:177-252`，冲突更新 `219-222`），旧标题不删除。
- canonical：`preferred_title` 取 `is_primary=1 ORDER BY updated_at DESC, source, ... LIMIT 1`（`catalog_repository.py:163-169`）→ **最后写入者获胜**，同刻按 source 字典序；写 `canonical_title/canonical_title_source`（`catalog.py:971-985`）。
- 行版本：`update_media` 仅在 `existing_media_id` 或 canonical 等值变化时调用，`revision+1`、`updated_at=now`（`986-1000`；`catalog_repository.py:130-152`）。
- 字段：仅 `policy.allows_field` 才 `upsert_source_value`，`ON CONFLICT(media_id,provider,field_name)` **无条件覆盖** value/type/`fetched_at`/`source_updated_at`/policy/completeness（`catalog.py:1001-1015`；`catalog_repository.py:267-298`）。
- ratings/images：按 policy 无条件 upsert（`1016-1038`；`catalog_repository.py:313-345,355-378`）。
- 不删除：缺失的字段/评分/图片/旧标题/旧 relation/旧 broadcast slot 均保留（`_persist_relations 1044-1077`、`_persist_airings 1079-1115`）。

### C1-6 是否允许只创建部分资料的 Media（completeness/partial）

- Schema 有 `media_source_values.completeness` 与 `ProviderEntity.completeness`（默认 `'complete'`，`provider_contracts.py:134-146`），但**所有 Provider/Importer 从不赋值**（grep `completeness` 在 providers 无命中），因此导入的 Media 一律标注 complete。
- 规范化要求 Provider 实体至少 1 个标题（`provider_contracts.py:257-293`，标题非空校验 `265-266`），但可不含字段/评分/图片/关系 —— 即"结构上可部分"，但没有任何完整性判定、补全触发或部分状态存储/展示。
- 私有 local Media 可只有标题（`create_local_media` 必填 title），`completeness` 与它无关。
- 结论：部分实现（schema 占位，行为上不可用）。

### C1-7 Media 稳定 ID 是否可能因导入/同步被重建

- 生成方式：创建时 `uuid4`（`catalog.py:935`），无自然键（`media_items.media_id TEXT PK`，`0001_business_core.sql`）。
- 复用：同一 `(provider,entity_type,external_id)` 重导时 `find_by_external_ref` 命中并复用 `media_id`（`catalog.py:927-956`；`catalog_repository.py:36-51`），迁移 0005 只重建标题表、不动 media 行；重导不会删除/重建 media。
- 风险：Provider 更换 ID 会生成新 Media；跨 Provider 同作品天然多 Media；并发创建同一 ref 时两事务都可能未命中并各自插入，`attach_external_ref` 是纯 INSERT（`catalog_repository.py:75-98`），后提交者 `IntegrityError` 且无业务级捕获/重试（需运行验证竞态，见第 8 节）。

### C1-8 删除/替换 Archive 是否影响已收藏 Media

- 版本替换：`import_entities` 在 persist 事务末尾 `supersede_active_imports` 与 `set_import_status(active)`（`catalog.py:792-793`；`catalog_repository.py:615-629`），靠 `UNIQUE(provider) WHERE status='active'` 保证每 Provider 一份 active（`0002_catalog.sql:87-99`）。
- 但"替换"只改 `catalog_imports` 行状态：不删除 Media、不删除 external ref、不删除字段/标题/评分、不删除新快照中缺失的 entity（无任何 DELETE 或 lifecycle 更新；`catalog.py:913-1113` 只 upsert）。
- 卸载 Archive 只影响启动时能力注册（`providers/bangumi/registration.py:43-71`：无 `archive_paths` 则移除 `catalog_import`），已写入数据仍留在 `media_items` 且可被本地搜索（`search_local` 按 lifecycle='active'，`catalog_repository.py:380-460`），不会失效或标记 stale。
- 收藏侧不受影响：`library_items/progress_records` 与 catalog 表无级联删除（FK 只在 media_items 引用其他表；见 `0001_business_core.sql`、`0002_catalog.sql`）。
- 结论：替换是"增量叠加"，supersede 仅改 `catalog_imports` 元数据；旧快照实体成为不可识别的孤儿数据。

### C1-9 是否有孤儿/重复 Media 清理机制

没有。grep `orphan|dedup|merge|cleanup` 在 catalog 相关代码无实现；`media_items.lifecycle='merged'` 只有读取（`catalog.py:587-595`、`catalog_repository.py:32-33`），全仓无写入 `merged` 的代码；`media_merge` 只写 library/progress（见 0004 schema 与 `media_merge.py` tx 调用）；`get_import`（`catalog_repository.py:631-638`）无调用者，没有任何 maintenance/诊断 API。

## 3. C2 来源字段管理（逐问 + 四场景实际行为）

### 3.1 逐问

- **同字段多 Source 存储**：`media_source_values` PK `(media_id, provider, field_name)`（`0002_catalog.sql:34-45`）→ 不同 Provider 可并存同一字段的多行；**同一 Provider 只有一行**，所以 Bangumi 的 Archive 与在线 API 不能作为两个"来源"并存（同 provider id 冲突）。
- **是否保留原始来源**：保留 `value_json/value_type` 与 `storage_policy_ref`（写入 `catalog.py:1005-1014`，列定义 `0002_catalog.sql:34-45`），但对外视图 `SourceValueView` 不含 `storage_policy_ref`（`catalog.py:119-127`），MCP `project_details` 根本不返回 `source_values`（`backend/src/otakuneko_backend/mcp/catalog.py:190-221` 附近）。
- **来源更新时间（source_updated_at）**：schema 在各表都有（`0002_catalog.sql:21-45` 的 refs/source_values/ratings/images 区间；`0005_media_title_provenance.sql:28`），但**所有 Provider 与 Importer 从不赋值**（`providers/bangumi/lookup.py:146-182`、`archive.py:120-160` 构造 ProviderField/Rating 均不传；grep providers 无 `source_updated_at=`），旧迁移还把既有标题该列置 NULL（`0005:34-40`）。实际值恒 NULL，字段级新鲜度不可判定。
- **本地获取时间**：每次 upsert 写 `fetched_at=now`（字段 `catalog.py:1005-1014`，评分 `1016-1028`，图片 `1029-1038`），标题写 `updated_at`，external ref 只在创建时写 `observed_at=now`（`946-954`，复用分支 `956` 不更新）——因此 ref 的 `observed_at` 语义是"首次观测"，不是"最近观测"。
- **字段优先级**：无。全仓无 provider/field priority 代码（grep `priority` 无业务命中）；canonical 标题的"优先级"只是 `preferred_title` 的最近写入 + source 字典序 tie-break（`catalog_repository.py:163-169`，ADR-0013 意图见 `docs/adr/ADR-0013-provider-registry-and-title-provenance.md:15-19`），字段值没有任何优先来源选择。
- **用户覆盖公共字段**：仅 `library_items.custom_title`（`0005:3-4`；显示合并 `repositories.py:389-405`），且测试证明 catalog 刷新不覆盖（`test_stage04_provider_provenance.py:295-394`）；summary/date/rating 等无用户覆盖机制。
- **Archive 重导是否覆盖较新 API 数据**：会。同 provider 同字段 `upsert_source_value` 无条件覆盖且无时间比较（`catalog_repository.py:267-298`），标题同类（`177-252`）。
- **API 缺失字段是否清空已有**：不会。`_persist_entity` 只 upsert 出现过的字段，全仓无删除字段/评分/图片/标题 SQL；因此"旧值残留"是默认行为。
- **来源更新是否误覆盖个人状态**：不会。catalog 写路径不触 `library_items/progress_records`（`catalog.py:913-1113` 只写 media 相关表）；个人状态只在 library/media_merge 服务写，且 `custom_title` 优先显示（`repositories.py:389-405`）。

### 3.2 场景 1：Archive 作品名 A、在线 API 返回名 B → 最终保存哪个？

代码路径：两者同 provider `bangumi`、同 subject id → 同一 Media、同一 `media_titles` 来源命名空间。
1. Archive 导入：`clear_primary_titles(media_id,'bangumi')`（`catalog.py:957`）→ `upsert_title(name='A', source='bangumi', is_primary=True)`（`958-970`）→ `preferred_title` 返回 A（`catalog_repository.py:163-169`）→ `canonical_title='A'`, `canonical_title_source='bangumi'`（`catalog.py:971-985`）。
2. 在线 API ensure/refresh（若可达）：再次 `clear_primary_titles` 把 A 降级 → `upsert_title(name='B', is_primary=True)` → canonical 变 B。
3. 之后 Archive 再重导：A 重新成为 primary，canonical 回 A。
最终结果：**最后一次成功写入的 primary 获胜**；两份标题行都保留（唯一键含 title 文本，`0005:32`），但只有一份 `is_primary=1`；`FTS` 会同时索引旧标题（`catalog_repository.py:193-208,237-252` 同步 FTS，且不删除旧行）→ 搜索可能命中已非 primary 的旧名。
注意：这里没有"API 名 B 优先于 Archive 名 A"的规则；同 provider 的 Archive/API 无法区分，故名字随最后写入者翻转。不同 Provider 时两行并存、canonical 取最近写入（同刻按 source 字典序），测试 `test_stage04_provider_provenance.py:295-394` 已实证翻转与 tie-break。

### 3.3 场景 2：API 更新简介后重导较旧 Archive → 新简介是否回退？

- API 更新简介只可能经 `ensure_external_entity/refresh_media`（生产不可达，见结论 3/4）→ `upsert_source_value(field='summary', ..., fetched_at=now, source_updated_at=None)`。
- 旧 Archive 重导同一 subject：`_persist_entity` 再次 `upsert_source_value(summary=archive 值)` → `ON CONFLICT DO UPDATE` **无条件覆盖** value 与 `fetched_at`（`catalog_repository.py:267-298`；`catalog.py:1001-1015`）。
- 判定：**简介会回退到旧 Archive 值**，且 `fetched_at` 被改写为本次导入时间，看起来反而"更新"；`source_updated_at` 双方均 NULL，无法判断新旧；`catalog_imports.created_at/activated_at` 虽记录（`0002:87-99`）但服务端从不用于比较（`import_entities` 不读历史 import）。
- 反向（新 API 回来）同样会覆盖 Archive 值；结果完全取决于写入顺序，无优先级/版本仲裁。

### 3.4 场景 3：用户已收藏作品，Archive 新版本重建 → Media ID、评分、个人点评是否稳定？

- Media ID：稳定。同 provider 同 external id → `find_by_external_ref` 复用 `media_id`（`catalog.py:927-956`），重导不重建 media 表；迁移 0005 只重建标题表。
- 用户评分/点评/状态：在 `library_items`（`0001_business_core.sql:127-139`），catalog 写路径不触碰；`custom_title` 保护有测试（`test_stage04_provider_provenance.py:295-394`）。
- 可能变化：`canonical_title` 会随最后导入变化（显示名变化，若用户设了 custom_title 则显示不受影响）；新版本缺失的作品不会被删除；新版本若改变 external id → 生成新 Media（旧 Media 及收藏仍指向旧 Media）。
- 无 regression：Archive 导入失败时事务回滚，旧 active import 保留（`tests/backend/integration/test_archive.py:109` 用例、`catalog.py:794-807` 只标 failed、`backend/src/otakuneko_infrastructure/database.py:67-79` 异常 rollback）。

### 3.5 场景 4：不同 Provider 同作品 → 自动合并/两个实体/人工确认？

- **两个实体，不自动合并**：`test_media_identity.py:117-160` 实证同名不同 Provider 得到两个 media、两条 library_items；搜索对每个 provider 结果分别按各自 ref 回查（`catalog.py:522-537`）。
- **人工确认合并不存在目录级工具**：`link_external_ref` 可把第二 Provider ref 挂到同一 public Media（`catalog.py:648-681`，需 maintain，且 ref 已属他 Media 时报 `external_ref_conflict 664-667`），这是"手工认亲"而非合并，且不会迁移标题/字段/关系/收藏。
- `MediaMergeService` 不是目录合并：它针对远端账号快照的 Library/Progress 字段做预览-选择-确认-提交（`0004_media_merge.sql:63-231`；`services/media_merge.py:249-1000`），`_apply_item`/commit 只写 `library_items/progress_records/merge_*`（`media_merge.py:1178+`）；`remote_snapshot_items.resolved_media_id` 解析不到时分类 `mapping_missing`（`0004:117-134`），不会创建 Media（`account_sync.py:585-606`；`test_media_merge.py:523`）。
- 结论：未实现跨 Provider 作品识别/合并；也没有面向用户的冲突确认流程。

## 4. G 域：Archive 与 API 新鲜度（1-12）

1. **Archive 是否独立数据版本**：部分。每次导入建 `catalog_imports` 行，含 `snapshot_version/checksum/status/record_count/activated_at`（`0002_catalog.sql:87-99`；`catalog.py:754-765,811`；`catalog_repository.py:569-590,615-622`），每 provider 只一份 active（`0002:98`，supersede `624-629`）。但版本信息只存在于 import 行，未与 media/字段/标题绑定；无安装/激活/回滚 API。
2. **在线 API 结果是否保存获取时间**：搜索不持久化（`catalog.py:568-579` 仅响应 `fetched_at=utc_now()`）；物化时每个字段/评分/图片写 `fetched_at=now`（`catalog.py:1005-1038`）；external ref 只在创建时写 `observed_at`，刷新不更新（`946-954,956`）。
3. **Archive 是否保存 snapshot_version**：是，`manifest` 由 sha256 生成 `snapshot_version=checksum[:16]`、`checksum`（`providers/bangumi/archive.py:50-63`），`import_entities` 写入 import 行（`catalog.py:743,758-765,811`）；staging 行不存版本（`0002:101-107`）。
4. **同一作品能否同时保留 Archive 与 API 来源信息**：仅当 Provider 不同时（`media_source_values` PK 到 provider，`0002:34-45`）。Bangumi 的 Archive/API 同 provider，共用 `media_external_refs` 与 `media_source_values` 行 → 后写覆盖，无法并存；标题也因 `source=provider` 相同而竞争同一 primary（`0005:32,43-44`）。
5. **是否有数据 TTL**：声明有、行为无。`StoragePolicy.cache_ttl_seconds/max_retention_days` 定义于 `provider_contracts.py:44-45`，注册值 bangumi `86_400/None`、tmdb `2_592_000/180`、openlibrary `0/0`（`providers/*/registration.py`），全仓无任何读取/清理逻辑。
6. **字段级过期判断**：无。`fetched_at` 只是展示字段（`catalog.py:852-863`；MCP `:211-212,221`），无过期阈值、无 stale 标记、无刷新触发。
7. **按需刷新（refresh_media 实际行为）**：方法存在但不可达（无路由/MCP，需 maintain，`catalog.py:709-736`）；只用 `refs[0]`（`719-721`），不刷新关系/播出信息，不更新 external ref 时间戳；对 episode 实体会失败（`lookup.py:94-108` 只支持 subject）；ProviderError 转为 ServiceError（`730-731`）。
8. **stale-while-revalidate 类似机制**：无。搜索每请求实时调用 Provider，无缓存/条件请求（grep 无 `ETag/If-None-Match/Last-Modified`）；失败时只返回 `ProviderStatus`+`partial`，不回退本地旧数据或 Archive（`catalog.py:437-449,486-520`）。
9. **API 失败能否回退 Archive**：不能。`search` 的异常路径仅记录 provider 状态（`437-449`）；`refresh_media` 直接报错（`730-731`）；没有任何 importer 读取回退。
10. **Archive 重导是否可能覆盖更新的 API 资料**：会，且无仲裁（字段/标题/评分/图片均无条件 upsert；详见场景 2 与 C2 逐问）。
11. **Archive 能否作为独立只读搜索索引而不直接写 media_items**：不能。`import_entities` 逐条 `_persist_entity` 写 `media_items/media_titles/media_external_refs/media_source_values/media_ratings/media_relations/broadcast_slots`（`catalog.py:781-793,913-1113`）；不存在独立 archive/index 表或只读搜索路径（搜索只查本地 catalog 表，`catalog_repository.py:380-460`）。
12. **现有 schema 是否允许未来新增独立 Source Index**：可以扩展但需新迁移：`media_source_values`/`media_external_refs` 的键只到 provider（`0002:29,44`），无法表达 `dataset/source_id`；`catalog_imports` 只能记录 provider 级快照，不能把某条记录/字段绑定到某数据集版本；`media_titles.source` 实际存 provider id（`catalog.py:958-970`；`0005:32`）。新增 `source_index/source_entries/source_field_versions` 等表可不动 `media_items` 主键，但 ref 映射与标题唯一键需扩展，且要新增按 source 的查询路径。

## 5. 场景 C / D 追踪

### 场景 C：搜索结果未物化 Candidate → 身份解析 → Media 物化 → Personal Library 收藏

- 现状路径：`search` 返回 `MediaCandidate`（`catalog.py:538-551`），但 **API 无把 Candidate 变成 Media 的入口**：`ensure_external_entity` 无 HTTP/MCP 路由且需 maintain（无生产调用者，grep 仅测试命中）；`import_entities` 只由 smoke 脚本调用；`library.add` 要求已存在 `media_id`（`http_api.py:838-861`；`library.py:253-255`）。
- 因此前端若要收藏搜索结果，只能：a) 先 `POST /api/v2/library/media` 建私有 local Media（`http_api.py:813-823,1341`），再 `POST /api/v2/library/items`（`838-861`）——丢失外部身份/在线元数据；或 b) 预先用脚本导入 Archive 后按 media_id 收藏。
- 一致性/幂等：service 层 `add` 有重复收藏保护（`library.py:261-264`），导入有 ref 复用（`catalog.py:927-956`）；但跨"候选→物化→收藏"无幂等键（无 request_key/operation key 贯穿），HTTP 层也没有 `Idempotency-Key` 语义（`http_api.py:838-861` 只收字段）。
- 稳定 ID：成立，但依赖 provider ref；local Media 无外部身份，后续无法与在线/Archive 数据对齐（`link_external_ref` 只允许 public media 且需 maintain，`catalog.py:662-663`）。
- 结论：场景 C **链路断裂于"物化"一步**，当前产品不可达。

### 场景 D：已有本地 Archive 信息 → API 查询更新 → Archive 重新导入

- API 查询更新：`search` 只展示不持久化（`catalog.py:362-579`）；真正的"更新"只能 `refresh_media/ensure_external_entity`（不可达，需 maintain）。
- 假设执行 refresh：同 provider 字段/标题/评分被覆盖为 API 值（`catalog.py:1001-1038`；`catalog_repository.py:267-298`），`fetched_at=now`，`source_updated_at=NULL`。
- 再重导 Archive：同 provider 同字段再次无条件覆盖（`267-298`），标题 primary 翻回 Archive（`957-970`）；关系/播出只增不删（`1044-1115`）；`catalog_imports` 旧行标 superseded（`792`；`catalog_repository.py:624-629`），但 media/字段无版本标记。
- 判定：无冲突检测、无来源优先级、无回退；最终值取决于最后一次写入顺序，可观测的只有 `fetched_at`（且会被重导刷新，无法追溯内容时间）。

## 6. 关键缺陷候选

### P0（阻断目标或多个核心流程）

- **P0-1 Archive 功能整体不可达**：无产品数据路径（HTTP/MCP/Worker 无 import 路由）、生产组合根不注入 archive_paths（`composition.py:108-115`）、唯一入口脚本伪造 `catalog.maintain`（`scripts/catalog_smoke.py:82`）。"可安装/可替换数据集"目标为零实现。
- **P0-2 Archive/API 身份命名空间冲突**：同一 `provider="bangumi"` 共用 ref/字段/标题行（`0002:29,44`；`0005:32`），加上无 `source_updated_at`/无版本比较（`catalog_repository.py:267-298`），导致旧数据可覆盖新数据且不可检测；字段级 provenance 名义存在、实际不可用。
- **P0-3 场景 C 断链**：无 Candidate→Media 通道，`library.add` 要求 Media 已存在（`http_api.py:838-861`；`library.py:253-255`）；核心"搜索-收藏"用户流程不可用。

### P1（数据正确性/新鲜度/可用性）

- **P1-1 无条件 upsert**：字段/标题/评分/图片均无新旧比较（`catalog_repository.py:177-252,267-298,313-345,355-378`），旧 Archive 重导可回退较新 API 数据；`fetched_at` 被重写为导入时间，误导新鲜度。
- **P1-2 导入无范围控制/无清理**：`import_entities` 物化全部 staging 实体（`catalog.py:781-789`），无"仅长期管理作品"过滤；新快照缺失的 entity/关系/slot 不删除（`1044-1115`）；无 orphan/dedup/cleanup（C1-9）。Catalog 会随导入无界膨胀并漂移。
- **P1-3 新鲜度/优先级/TTL 全缺**：`StoragePolicy` 的 TTL/retention 无消费者（`provider_contracts.py:44-45`）、无 provider 优先级、无 SWR、无字段级过期、API 失败无本地/Archive 回退；离线可用性目标未实现。
- **P1-4 目录合并与账号合并概念混淆**：跨 Provider 同作品不合并（`test_media_identity.py:117-160`），`media_merge` 只处理账号 Library/Progress（`0004_media_merge.sql`；`media_merge.py:812-1000`）；用户会看到重复作品/重复收藏。
- **P1-5 迁移丢失既有标题时间戳**：`0005_media_title_provenance.sql:34-40` 把旧行 `source_updated_at` 全置 NULL，即使未来 Provider 开始提供时间戳，历史数据也无法追溯。
- **P1-6 Archive 导入对 media_types 的校验不可用**：`BANGUMI_DESCRIPTOR.media_types` 不含 music/game（`providers/bangumi/registration.py:26-40`），而 Archive 映射 type=3/4 为 music/game（`archive.py:30-36`），`normalize_provider_entity` 强制校验（`provider_contracts.py:263-264`）→ 真实完整 Archive 导入可能整体失败（需运行验证；与 A/B 域记录一致）。

### P2（可观测性/一致性/死代码）

- **P2-1 refresh 能力残缺**：只用 `refs[0]`、不刷关系/播出、不更新 ref `observed_at`、episode 不可刷（`catalog.py:709-736`；`lookup.py:94-108`）。
- **P2-2 provenance 对外暴露不全**：`ExternalRefView` 无 `observed_at`（`catalog.py:111-115`）、`SourceValueView` 无 `storage_policy_ref`（`119-127`）、MCP `project_details` 无 `source_values`（`mcp/catalog.py:190-221` 附近）。
- **P2-3 import 记录无清理/无查询 API**：staging 行永久保留（`0002:101-107`，无 DELETE），`get_import` 无调用者（`catalog_repository.py:631-638`）；failed/superseded 行无限累积。
- **P2-4 Provider 选择无显式优先级**：`select` 按 id 排序/请求顺序（`provider_registry.py:71-75`），无 priority 字段；配额轮转（`catalog.py:451-475`）同样无业务优先级。
- **P2-5 死 schema**：`lifecycle='merged'` 无写入者（`catalog.py:587-595` 仅读）；`completeness` 列无实际语义（见 C1-6）。

## 7. 可复用能力

- **外部身份映射 + 稳定 ID**：`media_external_refs` PK 与 `find_by_external_ref`，重复导入复用 `media_id`（`catalog_repository.py:36-51,75-98`；`catalog.py:927-956`）——可直接作为未来"物化入口"的幂等基础。
- **标题 provenance**：每来源独立标题行、`canonical_title_source`、`preferred_title` 确定性排序（`0005:1-2,20-44`；`catalog_repository.py:163-169`；`catalog.py:957-1000`），并有行为测试（`test_stage04_provider_provenance.py:295-394`）。
- **字段 provenance 底座**：`media_source_values` + `StoragePolicy.allows_field` + `fetched_at/source_updated_at/completeness/storage_policy_ref`（`provider_contracts.py:37-50`；`catalog.py:1001-1015`；`catalog_repository.py:254-298`），只缺 Provider 时间戳与读取侧优先级。
- **导入事务与快照元数据**：staging → 单事务 persist → supersede/active 标记，失败回滚且旧 active 保留（`catalog.py:738-818`；`0002:87-107`；`database.py:67-79`），可作为"可安装数据集"的骨架。
- **Provider Registry 能力过滤**：capability/descriptor/storage policy 分层（`provider_registry.py:29-113`；`provider_contracts.py:53-71`），支持按能力（lookup/catalog_import/account_connector）路由。
- **冲突归类/确认/回执框架**（media_merge）：`equal/remote_changed/local_changed/both_changed/...` 分类、preview/selection/confirmation/receipt 状态机（`0004_media_merge.sql:97-231`；`media_merge.py:249-1000`），可借鉴到"目录去重合并"设计，但当前不处理 catalog identity。
- **Legacy 离线导入器**：一次性迁移模式（`backend/scripts/import_legacy.py:20`；`legacy_import/importer.py:975-1000`），可用于未来 Archive 离线索引构建参考。

## 8. 无法确认 / 需运行验证

- `archive_paths` 在生产环境是否会被配置：静态看组合根无入口（`composition.py:108-115`，`config.py` 仅 `bangumi_enabled`）；需运行 `check.py`/配置检查确认。
- 真实完整 Bangumi Archive（含 type=3/4 music/game）导入是否整体失败（P1-6）：需运行导入验证。
- 并发 `ensure_external_entity/import_entities` 同一 ref 的竞态结果（无锁；`attach_external_ref` 纯 INSERT，`IntegrityError` 未被转成业务错误）：需并发测试。
- PostgreSQL 迁移 0005/0006 真实执行（pg_trgm 扩展、重建 `media_titles` 与索引、回填行为）：需隔离实例验证。
- `providers/bangumi/lookup.py:86-91` 读取 `data.get("fetched_at")` 是否为真实 API 字段/用途：需网络/文档核实（本审计未联网，且该值本来就未被消费）。
- 前端是否存在绕过 HTTP API 直接展示在线数据/本地缓存的路径：本任务禁扫 `frontend` 产物，未审计前端。
- `catalog.maintain` 是否被设计为内部系统 scope（当前无管理端/无授予 API，任何生产身份都拿不到）：需设计文档确认；代码上不可达。
- `media_merge` 的 `mapping_version/completeness` 在真实账号数据下的覆盖度与 partial 行为：需运行集成验证（现有测试均为契约/场景测试）。
