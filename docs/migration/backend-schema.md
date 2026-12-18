# Backend Schema（Batch11-A 基线，经 Batch11-A2 / ADR-0012 修订；设计基线）

日期：2026-11-04。状态：**Batch11-A2 设计基线，经 ADR-0012 修订；Batch11-B/C/D 已实现范围以各自 [批次报告](../reports/) 为准，本文新增 Merge 表仍是设计，直到 Pre-E 迁移与报告落地**。本文是新业务库的逻辑/方言映射权威；旧 Batch11-A 记录的 SQLite-only 与“不迁移任何旧数据”决定由 ADR-0009 取代。实现包按本表建立两套方言迁移，不引入旧 ORM 或运行时旧 Schema。依据 [ADR-0003](../adr/ADR-0003-business-service-boundary.md)、[ADR-0005](../adr/ADR-0005-media-identity-and-progress.md)、[ADR-0007](../adr/ADR-0007-media-library-and-sync.md)、[ADR-0008](../adr/ADR-0008-identity-authentication-and-delegation.md)、[ADR-0009](../adr/ADR-0009-dual-database-and-legacy-import.md)、[ADR-0010](../adr/ADR-0010-media-plans-calendar-and-legacy-schedule-import.md) 和 [ADR-0012](../adr/ADR-0012-external-media-readonly-and-local-merge.md)。当前已知旧 worktree/数据库仍是测试数据，不导入、不修改、不删除；仅另行指定并核实的真实快照可由一次性 importer 处理。

## 1. 已固定的存储决策

| 决策 | 结论 | 理由与验证义务 |
|---|---|---|
| 数据库 | **SQLite 3.45+ 与受支持 PostgreSQL 版本均为正式目标**；`OTAKUNEKO_DB_BACKEND=sqlite|postgresql` 显式选一个活动后端 | 11-B/E/F 必须覆盖真实 SQLite 文件和真实 PostgreSQL 服务；不双写、不静默 fallback，改配置不迁移数据；Harness Journal 的 SQLite 是独立决策 |
| 方言类型 | 逻辑 UUID/JSON/UTC Instant/日期映射保持一致；SQLite 使用 TEXT UUID/JSON + `json_valid`、UTC ISO 文本与 STRICT；PostgreSQL 使用 UUID/JSONB/TIMESTAMPTZ/原生约束 | 方言只由 Repository、Migration 与数据库测试封装，不进入 Service/DTO |
| 连接参数 | SQLite 每连接 `foreign_keys=ON`、WAL、`synchronous=FULL`、`busy_timeout`；PostgreSQL 显式连接池上限、statement/transaction timeout 与事务隔离级别 | 各自参数由配置 Schema 校验；绝不把 SQLite 单 Worker 限制当作 PostgreSQL 限制 |
| 索引/全文检索 | 逻辑搜索契约一致；SQLite FTS5、PostgreSQL `tsvector`/GIN 由 Repository 实现 | SQL、JSON 查询、UPSERT、部分索引/并发冲突差异不能泄漏给调用方 |
| 时间 | UTC ISO-8601；SQLite 用规范文本，PostgreSQL 用 `TIMESTAMPTZ`；纯日期与 IANA 时区分列保存 | 不用本地时区时间；计算与展示分离 |
| ID | 服务端生成 UUIDv4；SQLite 用规范小写 TEXT，PostgreSQL 原生 UUID，对外不透明 | 禁用 Provider ID 作内部主键；不解析 ID 语义（ADR-0005 §1） |
| 修订 | 可并发修改的本地行带 `revision INTEGER`，`1` 起递增；更新要求 `expected_revision` | 乐观并发；冲突返回 `conflict`，不静默覆盖 |
| 外部引用唯一性 | `PRIMARY KEY (provider, entity_type, external_id)` | 至少三元组唯一；不同 Provider/entity_type 的同名 ID 不冲突 |
| 归属 | 公共 Catalog 行 `visibility='public'` 且无 owner；本地媒体/Library/Progress/Calendar/Settings 全部 `(tenant_id, owner_id)` scoped | 私有行永不进入公共查询；跨租户/跨用户必须在 Service 和 SQL 双重过滤 |
| 删除 | Catalog 行使用 `lifecycle` 标记，不物理删除；用户数据仅在所有者明确删除 Library item 时删除对应行 | 公共资料更新/来源下架不级联删除本地状态 |
| Schema 版本 | `schema_migrations` 表 + 嵌入式顺序迁移；启动时校验，不自动降级 | 正式初始化/升级/备份恢复见 §9 |

## 2. 受控词表（可扩展代码）

代码值由 Service 校验，DB 用引用表保证已知值；新增媒体类型/关系只需插入词表行，**不改 Core Contract、不改 Service 主流程、不改 Library 分支**。

| 表 | 初始内容 |
|---|---|
| `media_types(code, description, sort_order)` | `anime`、`manga`、`movie`、`tv`、`book`、`game`、`music`、`other` |
| `entity_kinds(code, description)` | `work`、`series`、`season`、`episode`、`edition`、`volume`、`chapter`、`track` |
| `relation_types(code, description, acyclic)` | `contains`、`edition_of`、`adaptation_of`、`sequel_of`、`prequel_of`、`side_story_of`、`alternative_version_of` |
| `relation_type_rules(relation_type, source_kind, target_kind)` | `contains`: series→season、season→episode、work→volume、volume→chapter、work→chapter；`edition_of`: edition→work；`adaptation_of`: work→work、series→work；`sequel_of`/`prequel_of`/`side_story_of`: work→work、series→series；`alternative_version_of`: work→work、edition→edition |
| `progress_kinds(code, payload_version, status)` | `episodic`、`completion`、`reading` 为 `active`；`playback`、`duration`、`custom` 为 `reserved`（可保存但更新返回 `unsupported_progress_kind`，除非后续注册） |

关系方向按 `source → target` 语义解释：`series contains season`、`edition edition_of work`、`anime work adaptation_of manga work`。`acyclic=1` 的关系（除 `contains` 外全部）在写入时由 Service 检查传递闭包，禁止出现环；`contains` 允许层次结构但禁止自引用与跨实体重复。

## 3. Catalog 表

### 3.1 `media_items`

| 列 | 类型 | 约束 |
|---|---|---|
| `media_id` | TEXT | PK；`length(media_id)=36` |
| `media_type` | TEXT | NOT NULL，FK `media_types(code)` |
| `entity_kind` | TEXT | NOT NULL，FK `entity_kinds(code)` |
| `visibility` | TEXT | NOT NULL，`CHECK IN ('public','private')` |
| `tenant_id` | TEXT | 私有行必填；公共行为 NULL |
| `owner_id` | TEXT | 私有行必填；公共行为 NULL |
| `canonical_title` | TEXT | NOT NULL，1–512 字符；展示/索引冗余，事务内与主标题同步 |
| `canonical_title_source` | TEXT | NULL；当前主标题来源 Provider ID，无来源的本地实体为 `local` |
| `original_language` | TEXT | NULL；BCP-47 风格代码，未知保持 NULL |
| `release_year` | INTEGER | NULL，1800–2200 |
| `lifecycle` | TEXT | NOT NULL DEFAULT `'active'`，`CHECK IN ('active','merged')` |
| `merged_into_media_id` | TEXT | NULL，FK `media_items(media_id)` |
| `revision` | INTEGER | NOT NULL DEFAULT 1，`>=1` |
| `created_at` / `updated_at` | TEXT | NOT NULL |

`CHECK`：

- 公共：`tenant_id IS NULL AND owner_id IS NULL`；私有：两者非 NULL，且复合 FK `(tenant_id, owner_id) → users(tenant_id, user_id)`。
- `(lifecycle='active') = (merged_into_media_id IS NULL)`。
- `merged_into_media_id <> media_id`。

迁移顺序要求 `users` 先于 `media_items` 创建；公共行因 tenant/owner 为 NULL 不被该复合 FK 约束。公共/私有都由同一服务管理，但 ACL 不同：私有媒体只有 `(tenant_id, owner_id)` 所有者可读；公共 Catalog 可由任意已认证主体按类型/语言查询。

### 3.2 `media_external_refs`

| 列 | 类型 | 约束 |
|---|---|---|
| `provider` | TEXT | NOT NULL，非空；Provider Registry 中的 id |
| `entity_type` | TEXT | NOT NULL，Provider 自己的实体类型（如 `subject`、`movie`、`tv`、`work`、`edition`） |
| `external_id` | TEXT | NOT NULL，1–256 字符；保留 Provider 返回的规范原值，**不做通用大小写折叠** |
| `media_id` | TEXT | NOT NULL，FK `media_items(media_id)` |
| `external_url` | TEXT | NULL |
| `observed_at` | TEXT | NOT NULL |
| `source_updated_at` | TEXT | NULL，源真实修改时间，未知为 NULL |

`PRIMARY KEY (provider, entity_type, external_id)`；索引 `(media_id)`、`(provider, external_id)`。Provider Adapter 负责按官方规则规范化（去首尾空白、数字转十进制字符串等）；DB 只按原值唯一。

### 3.3 标题、候选与关系

`media_titles`：

| 列 | 类型 / 约束 |
|---|---|
| `media_title_id` | TEXT PK |
| `media_id` | TEXT NOT NULL FK `media_items` |
| `title` | TEXT NOT NULL，1–512 |
| `title_type` | TEXT NOT NULL，`CHECK IN ('primary','original','translated','alias','short')` |
| `language` | TEXT NOT NULL DEFAULT `''`（空串表示未知，避免 NULL 破坏唯一性） |
| `normalized_title` | TEXT NOT NULL；`title-norm-v1` = NFKC + casefold + 压缩空白，仅用于检索，不参与身份 |
| `source` | TEXT NOT NULL；Provider id、`local` 或 `user` |
| `source_updated_at` | TEXT NULL；Provider 报告的标题更新时间，未知为 NULL |
| `is_primary` | INTEGER NOT NULL DEFAULT 0 |
| `created_at` / `updated_at` | TEXT NOT NULL |

`UNIQUE (media_id, source, title_type, language, title)`；部分唯一索引保证每个 `(media_id, source)` 至多一个 `is_primary=1`。Canonical Title 由最近一次成功观测的来源主标题决定；并列时按 Provider ID 字典序升序。`updated_at` 是本地观察时间，`source_updated_at` 保留远端原始更新时间。

`media_match_candidates`：`candidate_id` PK、`media_id` FK、`scope CHECK IN ('catalog','owner')`、`tenant_id`/`owner_id`（scope 一致性 CHECK）、`provider`、`entity_type`、`external_id`、`media_type`、`entity_kind`、`title TEXT NOT NULL`、`language NULL`、`evidence_json CHECK json_valid`、`score REAL NULL`、`status CHECK IN ('open','accepted','rejected','expired')`、`created_at`、`resolved_at`、`resolved_by`；`UNIQUE (media_id, provider, entity_type, external_id)`。候选不是实体，不授予权限；`accepted` 必须在同一事务内写入 `media_external_refs`。`media_type`/`entity_kind`/`title` 用于 search-only Provider 的候选确认（只凭搜索响应即可创建公共实体），不得由客户端任意提供。

`media_relations`：`relation_id` PK、`relation_type` FK、`source_media_id` FK、`target_media_id` FK、`ordinal INTEGER NULL`、`source TEXT NOT NULL`、`created_at`、`updated_at`；`UNIQUE (relation_type, source_media_id, target_media_id)`；`CHECK (source_media_id <> target_media_id)`。合法种类由 `relation_type_rules` + Service 校验；跨私有实体的关系只在所有者查询中返回。

### 3.4 类型详情与来源值

| 表 | 字段 | 适用 |
|---|---|---|
| `media_movie_details` | `media_id` PK/FK、`runtime_minutes INTEGER NULL CHECK (>0)`、`release_date TEXT NULL`、`origin_countries_json TEXT NULL CHECK json_valid`、`updated_at` | 电影 work/edition |
| `media_tv_details` | `media_id` PK/FK、`first_air_date`、`last_air_date`、`airing_status CHECK IN ('upcoming','airing','ended','cancelled','unknown')`、`updated_at` | 电视剧 series/work |
| `media_book_edition_details` | `media_id` PK/FK、`page_count INTEGER NULL CHECK (>0)`、`publication_date`、`publisher TEXT NULL`、`isbn13 TEXT NULL CHECK(length IN (13,17))`、`updated_at` | 图书 `edition`；书籍 Work 不放页数/ISBN |
| `media_source_values` | `media_id`、`provider`、`field_name`、`value_json CHECK json_valid`、`value_type CHECK IN ('string','integer','number','boolean','date','string_list')`、`fetched_at`、`source_updated_at NULL`、`storage_policy_ref TEXT NOT NULL`、`completeness CHECK IN ('complete','partial')`；PK `(media_id, provider, field_name)` | 有界归一化字段；**禁止整包原始 payload** |
| `media_ratings` | `media_id`、`provider`、`score REAL NOT NULL`、`scale_min REAL NOT NULL`、`scale_max REAL NOT NULL`、`vote_count INTEGER NULL CHECK (>=0)`、`fetched_at`、`source_updated_at NULL`、`storage_policy_ref`；PK `(media_id, provider)` | 分源评分；不合成统一分数 |
| `media_images` | `media_id`、`provider`、`image_kind CHECK IN ('poster','backdrop','cover','thumbnail')`、`url TEXT NOT NULL CHECK(length<=2048)`、`fetched_at`、`storage_policy_ref`；PK `(media_id, provider, image_kind)` | 只存来源 URL，不下载/存储图片字节；保留期与署名按来源策略 |

`media_source_values`/`media_ratings`/`media_images` 的写入由 Provider 的 `StoragePolicy` 允许字段/类型集合强制；不允许持久化的字段只在当前响应中返回并标记 `persisted=false`（见 [service-contracts §4](../compatibility/service-contracts.md#4-provider-能力registry-与存储策略)）。来源字段只按字段粒度覆盖；某来源缺失某字段不等于删除其他来源的值。图片不进入公共导出、不批量转存；TMDB 图片 URL 按 6 个月上限保留，Open Library 未核实前不持久化。

## 4. Library、Progress 与 Calendar

### 4.1 `library_items` / 标签

| 列 | 类型 / 约束 |
|---|---|
| `library_item_id` | TEXT PK |
| `tenant_id` / `owner_id` | TEXT NOT NULL，复合 FK `(tenant_id, owner_id) → users(tenant_id, user_id)` |
| `media_id` | TEXT NOT NULL FK `media_items(media_id)` |
| `status` | TEXT NOT NULL，`CHECK IN ('planned','in_progress','completed','on_hold','dropped')` |
| `rating` | INTEGER NULL，`CHECK (rating BETWEEN 0 AND 10)`；NULL=未评分，个人尺度固定 0–10 |
| `notes` | TEXT NULL，`CHECK (length(notes) <= 16384)` |
| `custom_title` | TEXT NULL，1–512 字符；仅覆盖此 owner 的 Library 显示标题 |
| `pinned` | INTEGER NOT NULL DEFAULT 0，`CHECK(pinned IN (0,1))`；owner 本地 UI 偏好（收藏置顶），只影响该 owner 的展示顺序，不改变 Library 归属、不产生事件 |
| `source` | TEXT NOT NULL，`CHECK IN ('local','import','agent','merge')`；记录初始来源，不随同步改写；0004 扩展枚举 |
| `revision` | INTEGER NOT NULL DEFAULT 1 |
| `created_at` / `updated_at` | TEXT NOT NULL |

`UNIQUE (tenant_id, owner_id, media_id)`：同一所有者对同一内部媒体只能有一条收藏；不同 Edition/Season/改编实体是不同 `media_id`，不自动视为重复。重复 `Add` 返回 `conflict/duplicate_library_item`，不静默合并。

`library_tags(tag_id PK, tenant_id, owner_id, name TEXT 1–64, normalized_name TEXT, created_at)`，复合 FK → users，`UNIQUE (tenant_id, owner_id, normalized_name)`；`library_item_tags(library_item_id, tag_id, PRIMARY KEY)`，两侧 `ON DELETE CASCADE`。标签归一化 `tag-norm-v1` = NFKC + casefold + 压缩空白；显示保留原名。

### 4.2 `progress_records` / `progress_unit_states`

`progress_records`：

| 列 | 类型 / 约束 |
|---|---|
| `progress_id` | TEXT PK |
| `tenant_id` / `owner_id` | NOT NULL，复合 FK → users |
| `media_id` | FK `media_items` |
| `kind` | TEXT NOT NULL，FK `progress_kinds(code)` |
| `unit_kind` | TEXT NOT NULL DEFAULT `''`；`episodic` 必须为 `episode`/`volume`/`chapter`，其他 kind 为空串 |
| `payload_version` | INTEGER NOT NULL DEFAULT 1 |
| `payload_json` | TEXT NOT NULL，`CHECK json_valid`；按 kind 的 JSON Schema 校验 |
| `revision` | INTEGER NOT NULL DEFAULT 1 |
| `last_source` | TEXT NOT NULL，`CHECK IN ('local','import','agent','sync','merge')`；`sync` 仅保留历史来源标记，ADR-0012 新本地合并写入 `merge`（0004 扩展约束，不改 0002） |
| `created_at` / `updated_at` | TEXT NOT NULL |

`UNIQUE (tenant_id, owner_id, media_id, kind, unit_kind)`（空串避免 SQLite NULL 唯一性歧义）。同一媒体可同时保存 `episodic/episode` 与 `episodic/volume`（漫画话数/卷数），但同一 `(kind, unit_kind)` 只有一行。首版 payload（`payload_version=1`）：

```json
{"kind":"episodic","payload_version":1,"watched_count":12,"total_units":null}
{"kind":"completion","payload_version":1,"completed":true}
{"kind":"reading","payload_version":1,"unit":"page","position":42,"total":null}
```

- `episodic` 的计数单位由行的 `unit_kind` 决定；`watched_count >= 0`、`total_units` 为正整数或 NULL；计数是派生值，单集/单卷状态在 `progress_unit_states`。同一作品的 `episodic/episode` 与 `episodic/volume` 是两行。
- `completion.completed` 为布尔；电影/单本作品用它，不伪造集数。
- `reading.unit ∈ {page, chapter, percent}`；`page/chapter.position >= 0`，`percent ∈ [0,100]`；`total` 仅对 page/chapter 允许，未知保持 NULL；页数只属于 Edition，不跨版本比较。
- 未注册 kind 返回 `unsupported_progress_kind`；允许保存媒体与 Library，但不写该 kind 的进度行。
- 任一 `progress` 写入必须更新 `revision`；`expected_revision=0` 表示创建，否则必须与当前一致。

`progress_unit_states(tenant_id, owner_id, media_id, unit_kind, unit_media_id, state CHECK IN ('watched','read','played','skipped'), position_json TEXT NULL CHECK json_valid, updated_at)`，主键 `(tenant_id, owner_id, media_id, unit_kind, unit_media_id)`；`media_id` 与 `unit_media_id` 均 FK `media_items`。写入前 Service 必须验证 `media contains unit` 关系存在且 `unit_kind` 与单元 `entity_kind` 一致；未知总量不生成虚构单元。删除收藏不自动删除进度（由显式删除操作决定），同步也不删除。

### 4.3 Calendar

`broadcast_slots`（Catalog 拥有，公共）：

| 列 | 约束 |
|---|---|
| `broadcast_id` | TEXT PK |
| `media_id` | FK `media_items` |
| `episode_media_id` | NULL，FK `media_items` |
| `provider` / `external_slot_id` | NOT NULL / NULL |
| `slot_kind` | `CHECK IN ('airing','release')` |
| `starts_at` / `ends_at` | TEXT NOT NULL / NULL；UTC 绝对时间 |
| `timezone` | TEXT NULL；源声明时区 |
| `status` | `CHECK IN ('scheduled','aired','cancelled')` |
| `fetched_at` / `source_updated_at` | TEXT NOT NULL / NULL |

部分唯一索引 `(provider, external_slot_id) WHERE external_slot_id IS NOT NULL`。来源刷新只更新/取消 broadcast 行，**永不写入** `calendar_entries`。

`calendar_entries`（用户/Agent 拥有）：

| 列 | 约束 |
|---|---|
| `entry_id` | TEXT PK |
| `tenant_id` / `owner_id` | NOT NULL，复合 FK → users |
| `media_id` | NULL FK `media_items` |
| `media_plan_id` | NULL FK `media_plans ON DELETE SET NULL`；关联用户计划但生命周期独立 |
| `event_kind` | `CHECK IN ('user_event','agent_proposal','agent_confirmed')` |
| `title` | TEXT NULL；`user_event` 必填，媒体事件可空 |
| `starts_at` / `ends_at` | TEXT NOT NULL / NULL；UTC 绝对时间 |
| `timezone` | TEXT NOT NULL |
| `recurrence_rule` | TEXT NULL；首版只接受 `FREQ=WEEKLY` 子集（`BYDAY`、`UNTIL` 或 `COUNT`），Service 解析并返回展开结果 |
| `status` | `CHECK IN ('proposed','confirmed','cancelled')` |
| `proposal_ref` | TEXT NULL；Agent/Run 侧不透明引用，不进入 Core 类型 |
| `revision` | INTEGER NOT NULL DEFAULT 1 |
| `created_at` / `updated_at` / `confirmed_at` | TEXT NOT NULL / NULL |

状态组合 CHECK：`agent_proposal` 只能 `proposed` 或 `cancelled`（拒绝/撤回提议保留行）且 `confirmed_at IS NULL`；`user_event`/`agent_confirmed` 只能 `confirmed`/`cancelled`，且 `confirmed_at IS NOT NULL`。只有用户确认动作能把 proposal 转为 `agent_confirmed`；外部来源更新、来源删除、同步失败均不修改本表。查询时 `calendar_entries` 与 `broadcast_slots` 由 Service 合并投影，二者 ID 空间不同，不互相覆盖。

`media_plans`（用户拥有）表达意图/偏好/追更计划，而不是已发生行为或日历事实：`plan_id PK`、`tenant_id`、`owner_id`、`media_id FK`、`plan_kind`、受版本化 Schema 校验的 `plan_payload_json`、`status`、`revision`、时间戳；唯一性与 payload 按业务约束由 Service/DB 校验。Plan 的删除不得级联删除 CalendarEvent；事件删除 Plan 引用后保留事件本身。

`consumption_activities` 是追加式实际观看/阅读/播放活动：`activity_id PK`、owner scope、`media_id`、可空 `unit_media_id`、受词表约束的 `activity_kind`、`occurred_at`、明确的 `quantity` / `unit`（允许未知时为 NULL）、`source`、`request_key`、`created_at`。唯一键按 `(tenant_id, owner_id, request_key)` 幂等；修改/删除通过显式审计服务完成。不得将进度快照更新自动解释为活动。

## 5. Users、Settings 与本地写入幂等

`users(user_id PK, tenant_id NOT NULL, display_name 1–128, status CHECK IN ('active','disabled'), created_at, updated_at, UNIQUE(tenant_id, user_id))`。`user_id` 为服务端生成的稳定 UUID；用户名、昵称、邮箱不作凭据或唯一身份主键。

`external_identities(identity_id PK, user_id FK users ON DELETE CASCADE, issuer TEXT NOT NULL, stable_subject TEXT NOT NULL, created_at, UNIQUE(issuer, stable_subject))`。只能由完成 issuer/audience/签名等验证的 Application/Auth 入口创建；用户名和昵称不作为 subject。同一 identity 不能映射多个本地用户。删除/解绑身份不删除用户业务数据。

`auth_sessions(session_id PK, user_id FK users, token_digest UNIQUE, auth_method, issued_at, expires_at, revoked_at NULL, last_seen_at NULL)`。仅保存随机会话 token 的不可逆摘要，不保存 OAuth access/refresh token；Session 撤销即时生效。

`user_profiles(tenant_id, owner_id, display_name, locale, timezone, revision, updated_at)` 保存本地资料权威；`provider_profile_snapshots(snapshot_id PK, tenant_id, owner_id, provider, external_account_id, profile_json, observed_at, source_version NULL)` 保存来源快照，不覆盖本地 profile。

`user_settings(tenant_id, owner_id, setting_key TEXT NOT NULL, value_json TEXT NOT NULL CHECK json_valid, schema_version TEXT NOT NULL, updated_at TEXT NOT NULL, PRIMARY KEY(tenant_id, owner_id, setting_key))`，复合 FK → users。允许键由 SettingsService 的注册表固定（语言、时区、起始周、主题、Provider 启用偏好、隐私开关、默认媒体类型等）；未知键拒绝。

`idempotency_records(record_id PK, tenant_id, actor_principal_id, authorization_subject_ref NULL, delegation_ref NULL, owner_id NULL, action, request_key, request_digest, status, result_json NULL, created_at, completed_at)`；另存 `authorization_subject_key` 与 `delegation_key` 两个非空归一化键，与可空引用列保持一致：无 subject/delegation 时为空字符串，有值时为对应稳定 ID，空字符串不得作为有效 ID。唯一范围为 `(tenant_id, actor_principal_id, authorization_subject_key, delegation_key, action, request_key)`，避免 SQLite/PostgreSQL 对唯一约束中的 NULL 允许重复的差异；授权 subject/owner 的外键约束按 nullability 分别校验。业务效果与记录同事务提交；结果最多 64 KiB，不含凭据/原始 payload。同主体同摘要返回原结果，同 key 改参或跨主体重放拒绝。

## 6. Batch11-D 历史账户镜像与操作表

本节定义的 0003-era `account_bindings`、`external_collection_items`、`sync_baselines`、`sync_conflicts` 与 `sync_operations` 是已应用迁移的历史数据结构。保持 migration 文件与 checksum 不变；ADR-0012 生效后它们不再授权远端业务写入，也不作为新 Merge 流程的可变事实来源。历史 operation 只读保留；pending/delivered/unknown 状态不重放，`resolved_remote` 不等于本地已变更。新业务仅经 §13 的版本化 Snapshot/Merge 记录提交。

| 表 | 关键列与约束 |
|---|---|
| `account_bindings` | `binding_id` PK；`tenant_id`/`owner_id` FK users；`provider`；`external_account_id TEXT NULL`；`credential_ref TEXT NULL`（历史列；新流程恒为 NULL）；`granted_scopes_json`；`pull_fields_json TEXT NOT NULL DEFAULT '[]' CHECK json_valid`（历史偏好；新流程忽略且不得启用自动拉取）；`status CHECK IN ('pending','active','revoked','expired')`；`revision INTEGER NOT NULL DEFAULT 1`；时间戳；活动账户部分唯一索引 |
| `external_collection_items` | `mirror_id` PK；`binding_id` FK；`provider`/`entity_type`/`external_id`；`resolved_media_id TEXT NULL` FK；`resolution_status CHECK IN ('resolved','unresolved','ignored')`；`remote_state_json CHECK json_valid`；`remote_version TEXT NULL`；`observed_at`；`mirror_status CHECK IN ('present','absent_unconfirmed','remote_deleted','stale')`；`UNIQUE(binding_id, provider, entity_type, external_id)` |
| `sync_baselines` | 历史基线记录，仅作审计；新流程的确认基线/本地 override 由 §13 Merge Decision 独立记录。旧行不得迁移为确认成功的 Merge |
| `sync_conflicts` | 历史冲突与处理状态，只读保留；新 Preview classification 和用户选择使用 §13 的独立事实 |
| `sync_operations` | 历史外部操作账本，只读保留；新 Merge 不写入 Provider 操作，也不将旧 operation 当成本地副作用 |
| `business_audit_events` | `audit_id` PK；`tenant_id`/`owner_id NULL`；`actor_principal_id`/`actor_kind`；`authorization_subject_ref NULL`/`delegation_ref NULL`；`action`；`target_type`/`target_id`；`detail_json CHECK json_valid`；`occurred_at`；只追加，不提供更新/删除 API；`detail_json` 不含凭据、完整笔记或上游原始 payload，只存 ID/策略/字段名/结果摘要 |

旧表结构仅用于说明历史迁移与读取旧账本；现行权限、只读 Snapshot 和本地 Merge 语义见 [ADR-0012](../adr/ADR-0012-external-media-readonly-and-local-merge.md) 与 [Service Contract §7](../compatibility/service-contracts.md#7-read-only-account-connection-and-local-merge-service-v2)。

## 7. 可见性、权限与级联不变量

1. **公共/私有隔离**：任何返回 `media_items` 的查询必须在 SQL 层包含 `visibility='public' OR (tenant_id=? AND owner_id=?)`；私有媒体的标题、来源值、关系、Calendar 引用不得出现在他人响应中。Service 仍需独立检查 owner/tenant（HTTP/MCP 参数不能授予权限）。
2. **本地状态独立**：`library_items`、`progress_records`、`calendar_entries`、`user_settings` 只引用内部 `media_id`，不引用 Provider ID；Provider 全部禁用/离线时仍可读写。
3. **无级联删除**：`media_items`、`media_source_values`、`broadcast_slots` 的更新/失效不删除用户行；删除 Library item 只删该 item 与其标签关联，不删除媒体、进度或日程（进度由显式删除操作处理）。
4. **合并**：`media_items.lifecycle='merged'` + `merged_into_media_id` 形成有界别名链（最大 8 跳）；合并必须在事务内重指向 Library/Progress/Calendar 引用并处理唯一约束冲突，详见 [service-contracts §3](../compatibility/service-contracts.md#3-mediacatalogservice)。来源引用、标题、来源值不复制到目标公共实体。
5. **未知不伪造**：没有 `total_units` 时进度不写百分比；没有 Edition 的页数时不写 `reading` 总数；没有来源修改时间时保留 NULL；来源失败不回填 0/成功。
6. **事务边界**：本地 Library/Progress/Plan/Activity/Calendar/Settings/幂等记录各在所选数据库的单事务内提交；外部网络只读操作在事务外。Merge 的字段效果、Decision/Override、Confirmation 消费与 per-item Receipt 原子提交。

## 8. 索引与容量

| 索引 | 目的 |
|---|---|
| `media_items(media_type, entity_kind, lifecycle)` | 类型筛选与本地库关联 |
| `media_titles(normalized_title)`、`media_titles(media_id)` | 标题/别名检索；SQLite FTS5 或 PostgreSQL `tsvector` 索引由 Repository 适配，不改变身份 |
| `media_external_refs(provider, external_id)` | 精确引用解析 |
| `library_items(tenant_id, owner_id, status)`、`library_items(media_id)` | 库列表/媒体反查 |
| `progress_records(tenant_id, owner_id, media_id)` | 进度读取 |
| `progress_unit_states(tenant_id, owner_id, media_id)` | 单元状态读取 |
| `calendar_entries(tenant_id, owner_id, starts_at)` | 范围查询 |
| `broadcast_slots(media_id, starts_at)`、`broadcast_slots(starts_at)` | 播出视图 |
| `sync_operations(binding_id, status)`、`sync_conflicts(binding_id, status)` | 查询历史操作/冲突事实；新 Merge queue 用 §13 表 |

容量目标与压测矩阵见 [ADR-0009](../adr/ADR-0009-dual-database-and-legacy-import.md)：10k/100k/1m 数据集、两类并发写读负载、查询 P95、导入期间查询与恢复验证。11-B/E/F 使用真实 SQLite 文件；11-E 使用真实 PostgreSQL 服务执行核心 Repository、迁移和恢复验证。Bangumi Archive staging 与旧数据一次性 importer 是不同管线，彼此独立。

## 9. 初始化、迁移与备份恢复

**初始化**：空文件 → 打开连接 pragmas → 创建 `schema_migrations` → 按版本顺序应用嵌入式迁移（每个迁移一个文件，`version` 单调、校验和记录）→ 种子词表/设置注册表。迁移在单事务内应用，失败回滚并拒绝启动。版本大于代码支持的最大版本必须拒绝启动（不静默降级）。

**迁移命名/归属**：SQLite 与 PostgreSQL 各有版本化 migration set 与 schema ledger；逻辑版本/约束一致但 DDL 可不同。`0001–0099` 属 11-B；`0100–0199` 属 11-C；`0200–0299` 属 11-D；其余新增项由 A2 明确 owner。每个迁移文件单 owner；新增迁移必须追加，禁止改写已发布迁移。启动只能连接显式配置的后端，版本不支持或 migration 失败则拒绝启动。

**备份/恢复**：SQLite 使用 `Connection.backup()`/`VACUUM INTO` 或停机快照；PostgreSQL 使用受支持的逻辑/物理备份与恢复。两者均验证数据库完整性、关系约束、关键行数与固定查询结果。BYOK 下凭据不在数据库/备份中；恢复本地备份**不**等于撤销远端写入或恢复 Provider 快照；两者分别演练（11-E）。

**测试**：11-B/E 对 SQLite 真实文件和 PostgreSQL 真实服务运行同一 Repository Contract Suite 与迁移/升级测试；SQLite 另覆盖并发/容量目标。11-C 验证跨来源身份；11-D 验证同步账本恢复；11-E 验证双方言备份/恢复与独立部署。测试只使用合成数据，不得读取已知旧测试库；只有 Batch11-F 使用单独指定/确认的只读旧快照。

## 10. 明确不建的表

- 旧 `subjects`/`collections`/`schedules`/`users`/`agent_memory` 等表不进入运行时 Schema；永久旧 ID 映射、在线兼容表和双写表不建。Batch11-F 可在受限、可清理的迁移 staging 中短期使用 crosswalk/quarantine。
- 用户密码/令牌明文、Provider 原始响应整包、MCP 会话、Harness Run/Invocation/Approval/Checkpoint。
- 向量索引、消息队列、插件注册表、动态 Schema 的任意 payload 表。
- Memory 业务表（归 Batch13 Memory Service，不与本库混用）。
- Legacy API 投影表或旧 DTO 双写表；Batch14 前端直接迁移到新 API。

## 11. 实现分配（编码准入）

| 内容 | 实现包 | 必须证明 |
|---|---|---|
| §3.1–3.4 通用身份/标题/引用/候选/关系/详情/来源值 | 11-C，其中本地创建与读取切片由 11-B 提供最小 Fake 实现 | 本地媒体、来源多引用、同名不合并、新类型可保存 |
| §4.1–4.2 Library/Progress | 11-B | 无 Provider 可读写、类型化进度、revision/单位/未知总量、跨用户拒绝 |
| §4.3 Calendar | 11-B（本地用户/Agent 计划）；11-C/D 提供 broadcast 来源 | 来源刷新不覆盖确认计划；用户确认前 proposal 不可见为已确认 |
| §5 Users/Settings/幂等 | 11-B | 认证适配器 principal 注入、未知设置键拒绝、同 key 重放 |
| §6 历史 Account Sync / §13 Local Merge | Pre-E | 旧账本只读保留；只读 Snapshot、Preview、Confirmation、Merge 与 Receipt 在新 migration/双方言 Repository 中验证 |
| §9 迁移/备份 | 11-B 建立机制；11-E 验收 | 空库初始化、升级、备份恢复、版本拒绝 |
| 独立门禁 `check_backend.py` | 11-B | 只依赖业务包、uv 环境与 `.artifacts`；不以 Core 完成度作准入 |

本文件不含可执行代码；已实现表的状态以对应批次报告为准；§13 在 Pre-E 迁移通过并有阶段报告之前仅为设计，不得据此声称数据库已存在或测试已通过。

## 12. Batch11-A2 补充：方言迁移、Identity 与一次性 Import

本节与 ADR-0008–0010 一同取代本文件中任何 SQLite-only、旧数据一概不迁移或旧前端适配器的表述；本节仍是设计，尚无运行实现。

### 12.1 双数据库交付契约

Infrastructure 提供 `SqliteRepositorySet` 和 `PostgresRepositorySet`，二者实现相同 Service Repository Protocol。配置含显式 backend discriminator 与独立连接配置；生产缺配置/无效配置失败关闭。每个数据库分别提供 `migrations/sqlite/`、`migrations/postgresql/` 版本目录及 schema ledger，migration id/语义一致、DDL 独立。测试目录共享 repository contract cases，并分别由 SQLite 文件 fixture 与真实 PostgreSQL fixture 执行；PostgreSQL contract test 不能使用 SQLite 替代。

### 12.2 Identity 关系

`users.user_id` 是稳定本地身份。`external_identities(issuer, stable_subject)` 仅表达登录认证关系；`account_bindings` 是 Provider Connection，只保存单独授权状态与账户元数据；BYOK 下不保存凭据/`credential_ref`；`user_profiles` 与 `provider_profile_snapshots` 分离；`auth_sessions` 只存 token digest。身份解绑不级联用户业务资料或资源。每个用户资源仍按 `(tenant_id, owner_id)` 约束。服务请求审计持久化 actor、subject 与 delegation ref；它们不是资源 Owner 的替代列。

`delegation_grants` 持久化授权人 `owner_id`、被授权主体 `delegate_principal_id`、`scopes_json`、`authorization_source`、唯一 `audit_id`、签发时间 `created_at`、到期时间与撤销状态。每次受委托请求都重新读取 Grant 并校验主体、租户、scope、到期与撤销状态；持久化用户 ID 本身不构成有效授权。

### 12.3 媒体计划与活动

`broadcast_slots` 表示来源 Airing/Release；`media_plans` 表示用户意图；`calendar_entries` 表示确认事件或 Agent Proposal，允许引用 Plan 但生命周期独立；`consumption_activities` 追加已发生行为。`progress_records` 始终表示当前累计/单元状态。用户媒体计划不是 CalendarEvent，CalendarEvent 不是 ConsumptionActivity，ProgressRecord 也不是历史活动日志。

### 12.4 一次性旧数据 importer

Importer 置于独立维护包/命令，不挂到普通 HTTP/MCP/Agent 工具目录。只允许打开 Owner 明确指定的源快照只读连接；具备 source/schema fingerprint、可版本化 mapping、批次 cursor、stable source key、dry-run、审查清单、quarantine 与重放。Importer 不把来源行写进普通在线 API，不接管运行时 Repository。

允许的迁移 staging 集合为临时 source crosswalk、owner resolution、media identity candidates、field mapping results、quarantine、batch ledger。每条拒绝/隔离保存 source table/key、映射版本及机器可读原因，不复制不必要的敏感内容。Batch11-F 报告记录迁移输入 fingerprint 与脱敏计数，不附原始数据库。受限 staging 按批准期限清理或归档；长期运行 Schema 不保留 legacy ID 映射。

Schedule 行由 importer 按 ADR-0009 §5 检查写入源、版本、API/前端消费者、周制和可恢复时区。不能证明语义时保留在 quarantine 并计入未决数；不得将旧累计进度伪造为 `consumption_activities`。切换前要求无未解释的用户/媒体关联缺失，所有 quarantine 由数据 Owner 接受为待处理或明确排除。

## 13. Pre-Batch11-E：只读 Snapshot 与本地 Merge Schema

本节为 ADR-0012 的新增设计，逻辑 migration 版本为 `0004`，SQLite 与 PostgreSQL 分别实现同一约束；0001–0003 文件与 checksum 不修改。Pre-E 的真实实现/列名以 `backend/migrations/{sqlite,postgresql}/0004_media_merge.sql` 和阶段报告为准。

## 14. Pre-Batch11-E：Provider 注册与标题来源

ADR-0013 将 Provider 账户 Connector 并入同一 Registry：descriptor 声明 `account_connector` 时必须绑定 Provider ID 相同的实现；Search/Detail-only Provider 允许没有账户 Connector，账户请求明确返回 Unsupported。

逻辑 migration `0005_media_title_provenance` 在 SQLite 与 PostgreSQL 增加 `media_items.canonical_title_source`、`media_titles.source_updated_at` 和 `library_items.custom_title`，并将来源标题唯一键调整为包含 Provider。它不改写 0001–0004。历史 Canonical Title 来源由迁移时已有 primary title 回填；旧私有本地媒体无来源标题时标记为 `local`。本地自定义标题属于 Library owner，不改写共享 Catalog。真实 PostgreSQL 验收结果仅由 Stage04 报告记录。

| 表 | 关键字段与不变量 |
|---|---|
| `remote_snapshots` | `snapshot_id` PK；binding/provider/stable external account；`observed_at`、canonical `content_digest`、`completeness`、`mapping_version`、optional remote revision/cursor、entry count；无用户 token、原始响应或本地字段副作用。Snapshot 不可变；仅完整成功读取可证明 absence |
| `remote_snapshot_items` | `snapshot_id` FK；provider/entity_type/external_id 唯一；可选 `resolved_media_id`；规范化受限 remote fields JSON、`remote_item_digest` 与 source version；不可变，partial page 不生成“缺失”记录 |
| `merge_previews` | `preview_id` PK；binding/snapshot FK；actor、authorization subject/delegation、tenant、snapshot digest、mapping version、preview digest、created/expiry、status；preview 绑定生成时的本地事实版本，过期不能创建新操作或重新解释；已创建的同摘要操作可按回执重放/恢复 |
| `merge_preview_fields` | preview/item/media/external-ref、field、local record type/id/revision/value digest、remote value、last confirmed remote baseline/override、classification、permitted actions；只读投影，不更新 Library/Progress |
| `merge_selections` | preview FK；稳定 selection id、exact item/field、captured local revision、choice (`keep_local`/`use_remote`/`skip`)、canonical digest、request key；remote value 只能来自绑定 Preview，不接受客户端自由值 |
| `merge_confirmations` | one-use confirmation id/digest、actor/subject/tenant、preview + selection digest + operation key、expiry、consumed timestamp；不存可重放 bearer secret，消费与本地效果同一提交事务 |
| `merge_decisions` | 每 field 的实际选择、观测远端值 digest、结果 local revision、decision kind、occurred_at；Keep Local 保存 override 与事实差异，不伪造远端已更新；Skip 不推进确认 baseline |
| `merge_operations` / `merge_item_receipts` | 父 request key/digest/context/status 与逐 media item 状态、decision ids、effect revision、安全错误码及时间；每 item 的 Library/Progress 效果、Decision、baseline/override、confirmation 消费和 receipt 原子提交；同 key 不同 digest 拒绝 |

所有本地 Merge 写使用所选 Repository Set 的 Unit of Work 与乐观 revision 检查；`stale_preview` 不做 rebase。批量按媒体逐项事务，父收据只汇总进度。HTTP/MCP 只读 Receipt，不直接改表。外部 HTTP 请求始终在数据库事务外；本 schema 不存在 Provider write operation。
