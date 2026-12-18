# Domain H：数据库与迁移边界审计（SQLite / PostgreSQL）

> 审计方式：只读静态 read/grep。**未运行** pytest、迁移、psql、DB 或网络；不能证明运行时行为，相关事项见 §8。
> 基线：工作区当前内容（HEAD 未提交差异未核对 git）。
> 证据格式：`文件:行号`，路径相对仓库根。

## 0. 范围与对象

- 迁移：`backend/migrations/sqlite/*.sql`（12 个）与 `backend/migrations/postgresql/*.sql`（11 个）。
- 仓储：`backend/src/otakuneko_infrastructure/{database.py,repositories.py,repository_sets.py,catalog_repository.py,account_sync_repository.py,media_merge_repository.py,provider_registry.py}`。
- 个人域：`backend/src/otakuneko_personal_infrastructure/{repository.py,memory_repository.py}`、`backend/src/otakuneko_personal/{ingestion.py,memory.py,projection.py,proposals.py,retrieval.py,service.py}`。
- 服务：`backend/src/otakuneko_services/{identity,catalog,library,progress,calendar,users,settings,account_sync,media_merge,context,provider_contracts}.py`。
- 测试（只读源码）：`backend/tests/backend/{integration,contracts,architecture}/test_*.py`。
- 规模：两库最终 61 张业务表；sqlite 迁移文件中出现 64 个唯一表名（多 3 张迁移期临时表 `library_items_v0004`、`library_item_tags_v0004`、`media_titles_v0005`），另加 1 张 FTS5 虚表 `media_title_search`（仅 sqlite）。pg：UUID 191 处、TIMESTAMPTZ 96 处、JSONB 54 处、BOOLEAN 7 处、STRICT 0 处；sqlite：STRICT 65 处。

---

## 1. 结论速览

1. 【已实现】双库最终 schema 收敛：最新版本两库同为 61 张业务表，personal 域逐表同构，差异集中在类型系统与 DDL 组织方式（SQLite `STRICT`/TEXT/`json_valid` vs pg 原生 UUID/TIMESTAMPTZ/JSONB/BOOLEAN）。
2. 【已实现】迁移执行器强制版本从 0001 连续、sha256 校验、拒绝"库比代码新"：`backend/src/otakuneko_infrastructure/repository_sets.py:32-84`（连续性 58-61、checksum 63-68、降级拒绝 55-57）。**无 down migration**。
3. 【已实现】全局幂等基石：`idempotency_records` 六元组唯一 + `in_progress/completed` 状态机（`backend/migrations/sqlite/0001_business_core.sql:239-256`）+ 服务层 claim/finish 协议（`backend/src/otakuneko_services/context.py:80-147`）。
4. 【未实现】**无 provider/source 注册表**：provider 只是各表裸 TEXT 列、无 FK；唯一定义在进程内 `provider_registry.py:17-113` 与 `provider_contracts.py:38-63`，`composition.py:110` 默认只启 bangumi。
5. 【部分实现】**无独立 source 维度、字段级 provenance 只有当前值**：`media_source_values` PK(media_id, provider, field_name)（`sqlite/0002_catalog.sql:34-45`）——同 provider 同字段只有一行且覆盖写无历史（`catalog_repository.py:267-298`）；`media_external_refs` PK(provider, entity_type, external_id)（`:21-32`）。字段冲突历史仅存在于 merge 域 `merge_decisions`（baseline/override/occurred_at，`0004_media_merge.sql:211-231`）。
6. 【未实现】导入批次缺血缘与约束：`_persist_entity(import_id=…)` 的 `import_id` 在函数体内完全不使用（`backend/src/otakuneko_services/catalog.py:913-1042`）；`catalog_imports` 无 UNIQUE(provider, snapshot_version)（`0002:87-99`）；`catalog_import_staging` 无记录级状态/错误/抓取时间（`:101-107`）。
7. 【部分实现】Freshness 只有列级时间戳：`media_source_values.fetched_at/source_updated_at`（`0002:34-45`）、`media_external_refs.observed_at`（`:21-31`）、`catalog_imports.activated_at`（`:87-99`）、`external_collection_items.observed_at`（`0003:21-35`）、`remote_snapshots.observed_at`（`0004:63-80`）。无采集失败、无下次刷新、无调度状态。
8. 【未实现/遗留】Collection Sync 4 表服务层零调用：`external_collection_items`、`sync_baselines`、`sync_conflicts`、`sync_operations`（`0003_account_sync.sql:21-87`），仓储方法在 `account_sync_repository.py:130-441`，但 account_sync 服务已把 import/apply/push/conflict 全部退役（`backend/src/otakuneko_services/account_sync.py:655-674`）；merge 的 baseline 实际取 `merge_decisions.baseline_value_json`（`backend/src/otakuneko_services/media_merge.py:576`）。
9. 【已实现 + 部分实现】merge 审计链完整但 commit 非单事务：snapshot→preview→selection→confirmation→operation→receipt→decision（`0004:63-231`），阶段1/逐 item 独立事务/阶段3汇总 completed/partial（`backend/src/otakuneko_services/media_merge.py:830-1091`），有 pg 测试覆盖回滚/重放/并发/partial（`test_postgres_gate04.py:162-383`）；`import_entities` 同样两事务 + 失败第三事务标 failed（`catalog.py:738-818`）。
10. 【已实现】personal 事件摄取是全库最强幂等设计：单事务写 sources+evidence+event_progress+cursors，subject_sequence 连续校验、不可变重放（`backend/src/otakuneko_personal_infrastructure/repository.py:460-585`）。
11. 【未实现/未接线】personal 写入路径与 goals/schedules：`composition.py:149` 只构造 `PersonalSearchStore` 读路径，HTTP 无 personal 路由，MCP 仅 search/expand（`backend/src/otakuneko_backend/mcp/personal_memory.py:57-90`）；goals/schedules 两库迁移均空壳注释（`sqlite/0012:1-2`、`postgresql/0011:1-2`）。
12. 【部分实现】媒体实体合并只有读逻辑：`media_items.lifecycle='merged'` / `merged_into_media_id` 仅被 `catalog_repository.py:32-33`、`catalog.py:594` 跟随读取，**无任何写入方**——merge 域做的是"收藏数据合并"，不是媒体实体去重。
13. 【已实现/差异】双库兼容靠执行器适配而非 ORM：`?`→`%s`、JSON/date/UUID 双向转换（`backend/src/otakuneko_infrastructure/database.py:12-56`），方言分支仅 6 处（§5.1），契约测试两方言同套（`test_repository_contract.py:10-74`）。全文检索双实现：sqlite FTS5 trigram 虚表由仓储双写维护、无触发器（`sqlite/0006:10-29`；`catalog_repository.py:177-252`）vs pg pg_trgm GIN（`postgresql/0006:1-11`，需 `CREATE EXTENSION … WITH SCHEMA public`）。sqlite 独有 `media_items_recent_active`（`sqlite/0007:1-3`），pg 目录 grep `recent` 零命中。
14. 【部分实现/限制】事务封装只提供单连接单事务，**无嵌套/savepoint/重试/跨库事务**（`database.py:66-125`）；跨聚合必须按"单事务单聚合 + 显式状态机重放"设计（现有多事务编排 3 处见 §6.2）。
15. 【部分实现/缺口】幂等键覆盖写请求但**无过期/接管**：`idempotency_records` 无 expires_at/lease（`0001:239-256`），进程崩溃留下的 in_progress 永久阻塞同 request_key 重试；`consumption_activities` 的重复保护依赖上层 `idempotency_records`（六元组+digest）与 `request_key_reused` 检查，活动表自身无 digest 兜底（`calendar.py:1096-1103`）。

---

## 2. H1 现有模型：表清单与约束摘要

行内"迁移行"指 sqlite 文件；未特别标注时 pg 同名表在对应编号（pg 0001–0006 同名，personal 域 pg 编号 = sqlite − 1）。所有 sqlite 表均 `STRICT`；所有 UUID 类主键在 sqlite 为 `TEXT CHECK(length=36)`、pg 为原生 `UUID`。

### 2.1 Provider 与身份

| 表（sqlite 行） | 主键 / 唯一 / 索引 | FK 与关键 CHECK | 写入方与事务边界 |
|---|---|---|---|
| `users`（0001:1-8） | PK `user_id`(36)；UNIQUE(tenant_id,user_id) | `display_name` 1..128、`status active/disabled`；tenant+user 组合被下游 FK 引用 | `IdentityService.initialize_local_owner`（单事务，`identity.py:59-73`）、`register_external_user`（单事务，`:82-109`） |
| `local_owner_setup`（0001:10-15） | PK `singleton` CHECK=1；`user_id` UNIQUE | 复合 FK(tenant_id,user_id)→users；单例表 | `repositories.create_local_owner`（users+本表同事务，`repositories.py:65-71`） |
| `external_identities`（0001:17-23） | PK(36)；UNIQUE(issuer,stable_subject) | `user_id` FK ON DELETE CASCADE | `identity.register_external_user`（同事务插 users，`:99-108`） |
| `auth_sessions`（0001:25-34；INDEX :35） | PK(36)；`token_digest` UNIQUE(64)；INDEX(user_id,revoked_at) | `expires_at` NOT NULL（本表唯一过期列之一） | `identity.issue_*_session`（单事务，`identity.py:177`） |
| `delegation_grants`（0001:36-48；INDEX :49） | PK(36)；`audit_id` UNIQUE(36)；INDEX(tenant,delegate_principal,revoked_at) | `scopes_json` json_valid；`expires_at` NOT NULL | `identity.create_delegation`（单事务，`identity.py:414`）；context 校验使用（`context.py:66`） |
| `user_profiles`（0001:50-59） | PK(tenant_id,owner_id) | 复合 FK→users；revision CAS | `UserService.update_profile`（`users.py:106-123`，单事务） |
| `provider_profile_snapshots`（0001:61-70） | PK(36) | 复合 FK→users；`profile_json` json_valid | `users.py:175` 创建（provider 用户资料快照，非注册表） |
| `user_settings`（0001:72-80） | PK(tenant,owner,setting_key) | 复合 FK→users；`value_json` json_valid | `SettingsService`（`settings.py:126` 读，写以 repo 方法为准） |

### 2.2 维度种子表（只读字典）

| 表（sqlite 行） | 主键 | 关键约束 |
|---|---|---|
| `media_types`（0001:82） | `code` | 8 行种子：anime/manga/movie/tv/book/game/music/other（`:92`） |
| `entity_kinds`（0001:83） | `code` | 8 行：work/series/season/episode/edition/volume/chapter/track（`:93`） |
| `relation_types`（0001:84） | `code` | `acyclic` CHECK IN(0,1)；7 行种子（`:94`） |
| `relation_type_rules`（0001:85-90） | (relation_type, source_kind, target_kind) | 双 FK→relation_types/entity_kinds；16 条合法组合（`:95`） |
| `progress_kinds`（0001:91） | `code` | `payload_version`、`status active/reserved`；episodic/completion/reading active，playback/duration/custom reserved（`:96`） |

### 2.3 Media Catalog（含 External Refs / Source Values / 导入）

| 表（迁移行） | 主键 / 唯一 / 索引 | FK 与关键 CHECK | 写入方与事务边界 |
|---|---|---|---|
| `media_items`（0001:97-113；ALTER 0002:1-2；0005:1-2） | PK(36)；FK media_types、entity_kinds、自引用 merged_into | visibility public/private；CHECK `0001:110` public⇔tenant/owner 双 NULL；CHECK `:111` lifecycle='merged'⇔merged_into 非空且≠self；`lifecycle` 默认 active；`canonical_title_source` 0005 加入 | `LibraryService.create_local_media`、`CatalogService._persist_entity`；均单事务 |
| `media_relations`（0001:114-126） | PK(36)；UNIQUE(relation_type,source,target)；INDEX :126 | source≠target；三 FK（type/source/target） | `catalog._persist_relations`（`catalog.py:1044-1077`，重复 ValueError 跳过） |
| `media_titles`（0002:4-16；重建 0005:20-43） | PK(36)；UNIQUE(media_id,source,title_type,language,title)（0005 后）；部分唯一 INDEX `(media_id,source) WHERE is_primary=1`；INDEX normalized/media | `title_type` 5 值；`is_primary` 0/1；`source`/`source_updated_at`（0005） | `catalog_repository.upsert_title`（单 SQL + FTS 双写，`catalog_repository.py:177-252`）；`clear_primary_titles` 维护唯一 primary |
| `media_external_refs`（0002:21-32） | **PK(provider,entity_type,external_id)**；INDEX media、provider+external_id | `media_id` FK；`observed_at` NOT NULL；长度 CHECK 1..64/1..64/1..256 | `CatalogService.link_external_ref`（单事务，`catalog.py:648-681`）、`_persist_entity` attach |
| `media_source_values`（0002:34-45） | **PK(media_id,provider,field_name)** | `value_json` json_valid；`value_type` 6 值；`fetched_at` NOT NULL；`source_updated_at` NULL；`storage_policy_ref` NOT NULL；`completeness complete/partial` | `catalog_repository.upsert_source_value`（覆盖写，`catalog_repository.py:267-298`） |
| `media_ratings`（0002:47-58） | PK(media,provider) | score/scale REAL NOT NULL；vote_count NULL 或≥0；`storage_policy_ref` NOT NULL | `upsert_rating`（覆盖写，`:313-345`） |
| `media_images`（0002:60-68） | PK(media,provider,image_kind) | image_kind ∈ poster/backdrop/cover/thumbnail；url 1..2048；`storage_policy_ref` NOT NULL | `upsert_image`（覆盖写，`:355-378`） |
| `broadcast_slots`（0002:70-85） | PK(36)；UNIQUE(provider,external_slot_id) WHERE 非空；INDEX media+starts_at | 外部排期唯一性部分索引 | `catalog._persist_airings`（替换式，`catalog.py:1079-1115`） |
| `catalog_imports`（0002:87-99） | PK(36)；**UNIQUE(provider) WHERE status='active'**；INDEX(provider,status) | snapshot_version 1..128；status staging/active/superseded/failed；record_count≥0；checksum/error_code/activated_at 均可 NULL | `CatalogService.import_entities`：tx1 创建，tx2 置 active，失败 tx3 标 failed（`catalog.py:738-818`） |
| `catalog_import_staging`（0002:101-107） | PK(import_id,record_kind,external_id) | FK import_id ON DELETE CASCADE；payload_json json_valid；**无记录级状态/错误/时间** | 与 import 同事务批量写；应用阶段只读（`catalog.py:795-810`） |

### 2.4 Personal Library（收藏 / 进度 / 日程 / 活动 / 幂等）

| 表（迁移行） | 主键 / 唯一 / 索引 | FK 与关键 CHECK | 写入方与事务边界 |
|---|---|---|---|
| `library_items`（0001:127-142；**重建** 0004:1-35；ALTER 0005:3-4） | PK(36)；UNIQUE(tenant,owner,media_id)；INDEX(tenant,owner,status) | status 5 值（planned/in_progress/completed/on_hold/dropped）；rating 0..10；notes≤16384；source ∈ local/import/agent（0004 起加 merge）；revision≥1；复合 FK→users；`custom_title`（0005） | `LibraryService.add/update_item/remove_item`；`MediaMergeService.commit._apply_item`（create 1203 / update 1225） |
| `library_tags`（0001:143-152） | PK(36)；UNIQUE(tenant,owner,normalized_name) | name 1..64；normalized 1..256 | `LibraryService.add`（同事务 replace tags） |
| `library_item_tags`（0001:153-158；重建 0004:16-31） | PK(library_item_id,tag_id) | **双 FK ON DELETE CASCADE**；ordinal≥0 | 与 library_items 同事务写（0004 重建时同步 copy，避免 FK 断裂） |
| `progress_records`（0001:159-174；重建 0004:38-61） | PK(36)；UNIQUE(tenant,owner,media,kind,unit_kind) | kind FK progress_kinds；payload_json json_valid；last_source ∈ local/import/agent/sync（0004 起加 merge）；revision≥1 | `ProgressService.put/set_unit_states/delete_record`；merge `_apply_item`（1265/1282） |
| `progress_unit_states`（0001:175-187） | PK(tenant,owner,media,unit_kind,unit_media_id)；INDEX :187 | unit_kind ∈ episode/volume/chapter；state ∈ watched/read/played/skipped；unit_media_id FK | `ProgressService.set_unit_states`（单事务，`progress.py:320-450`） |
| `media_plans`（0001:188-200） | PK(36) | plan_kind 1..64；payload json_valid；status 5 值；revision | `MediaPlanService`（`calendar.py:237`） |
| `calendar_entries`（0001:201-222） | PK(36)；INDEX(tenant,owner,starts_at) | 三态 CHECK `:219` 强耦合 event_kind/title/status/confirmed_at | `CalendarService`（13 处事务） |
| `consumption_activities`（0001:223-238） | PK(36)；**UNIQUE(tenant_id,owner_id,request_key)**；`request_digest` NOT NULL | activity_kind **自由文本无 CHECK**；quantity REAL≥0；source 4 值；media_id FK | **唯一写入点** `CalendarService.record_activity`（单事务，`calendar.py:1076-1144`） |
| `idempotency_records`（0001:239-256） | PK(36)；**UNIQUE(tenant,actor,authorization_subject_key,delegation_key,action,request_key)** | `authorization_subject_key`/`delegation_key` **NOT NULL**（ref 列可 NULL）；status in_progress/completed；result_json NULL 或 json_valid；**无 expires_at/lease** | `repositories.claim_idempotency/complete_idempotency`（`repositories.py:1112-1176`），被所有写服务通过 `context.begin_idempotent_write` 使用 |

### 2.5 Collection Sync（**当前服务层未使用/遗留**）

| 表（迁移行） | 主键 / 唯一 / 索引 | FK 与关键 CHECK | 现状 |
|---|---|---|---|
| `account_bindings`（0003:1-19） | PK(36)；**部分 UNIQUE(tenant,owner,provider,external_account_id) WHERE 非空 AND status='active'**；INDEX owner | `credential_ref`/`authorization_state_ref` 均 NULL 可空（只存引用字符串）；granted_scopes/pull_fields json；status 4 值 | `AccountSyncService.register_binding/revoke_binding` 使用（`account_sync.py:297-429`） |
| `external_collection_items`（0003:21-36） | PK(36)；UNIQUE(binding,provider,entity_type,external_id)；INDEX(binding,mirror_status) | FK binding CASCADE；resolved_media_id 可 NULL；remote_state_json json_valid；mirror_status 4 值 | **服务层零调用**；`account_sync_repository.py:130-195` 仅自引用 |
| `sync_baselines`（0003:38-50） | PK(36)；UNIQUE(binding,media,field) | FK binding CASCADE；local_record_type library_item/progress_record；local_revision≥1 | **服务层零调用**；baseline 实际来自 `merge_decisions.baseline_value_json`（`media_merge.py:576`） |
| `sync_conflicts`（0003:52-68） | PK(36)；部分 UNIQUE(binding,media,field) WHERE status='open'；INDEX | local/remote/base value json；status 5 值 | **服务层零调用**（`account_sync.py:655-674` 已退役 conflict 操作） |
| `sync_operations`（0003:70-87） | PK(36)；**UNIQUE(binding_id,op_key)**；INDEX(binding,status) | request_digest、field_patches_json、expected_baseline_json、status 6 值、attempt≥1 | **服务层零调用** |

### 2.6 Merge / Conflict（媒体收藏合并）

| 表（迁移行） | 主键 / 唯一 / 索引 | FK 与关键 CHECK | 写入方 |
|---|---|---|---|
| `remote_snapshots`（0004:63-80） | PK(36)；**UNIQUE(binding_id,request_key)**；INDEX(binding, observed_at DESC) | FK binding CASCADE；content_digest(64)、completeness、mapping_version、entry_count 0..5000 | `AccountSyncService.create_remote_snapshot`（单事务，`account_sync.py:433-616`） |
| `remote_snapshot_items`（0004:82-95） | PK(36)；UNIQUE(snapshot,provider,entity_type,external_id)；INDEX external | FK snapshot CASCADE；remote_item_digest(64) | 同上（同事务批量） |
| `merge_previews`（0004:97-115） | PK(36)；INDEX(owner, created DESC) | FK binding/snapshot；snapshot_digest/preview_digest(64)；status active/expired | `MediaMergeService.create_preview`（**单事务**，`media_merge.py:249-480`） |
| `merge_preview_fields`（0004:117-134） | PK(36)；UNIQUE(preview,snapshot_item,field)；INDEX item | FK preview CASCADE + snapshot_item；classification 11 值；permitted_choices_json；local_record_type 含 library_item_control | 同上（一次写 preview+fields） |
| `merge_selections`（0004:136-153） | PK(36)；UNIQUE(preview,snapshot_item,field,request_key)；INDEX preview | choice keep_local/use_remote/skip；request_digest(64)；FK 复合(tenant,authorization_subject_ref)→users | `save_selection`（`media_merge.py:617`+） |
| `merge_confirmations`（0004:155-172） | PK(36)；**confirmation_digest UNIQUE**；UNIQUE(preview,selection_digest,operation_key)；INDEX preview | consumed_at/consumed_by_operation_id 单次消费 | `issue_confirmation`（`:743`+）、commit 阶段2 原子消费 |
| `merge_operations`（0004:174-194） | PK(36)；**UNIQUE(tenant,actor,authorization_subject_key,delegation_key,request_key)**；INDEX owner | FK preview/confirmation；status pending/completed/**partial** | commit 阶段1 创建（`media_merge.py:830-991`）、阶段3 汇总 |
| `merge_item_receipts`（0004:196-209） | PK(36)；UNIQUE(operation,snapshot_item)；INDEX operation | FK operation CASCADE；status pending/completed/failed | commit 阶段1 建 pending、阶段2 finish/completion、失败补偿标 failed（`:1064-1077`） |
| `merge_decisions`（0004:211-231） | PK(36)；UNIQUE(operation,snapshot_item,field)；INDEX(binding,media,field,occurred DESC) | FK operation CASCADE、item_receipt、binding、snapshot、snapshot_item；choice 3 值；`baseline_value_json`/`override_value_json`；local_revision_before/after；occurred_at | `_apply_item` 内 create_merge_decision（`:1329`） |

### 2.7 Personal Memory（个人域，含事件摄取与学习任务）

| 表（迁移行） | 主键 / 唯一 / 索引 | FK 与关键 CHECK | 现状 |
|---|---|---|---|
| `personal_information_types`（0008:1-16） | PK(type_id,type_version) | owner_service ∈ memory/goal/schedule；payload_schema/allowed_operations json_valid；schema_version='1.0' | personal 检索/投影读 |
| `personal_sources`（0008:17-34） | PK(tenant,subject,source_ref_id)；UNIQUE(tenant,subject,owner_service,source_kind,source_id,source_version) | 时间/来源来源版本 | 仅 `commit_source_event_progress` 内写 |
| `personal_evidence`（0008:35-53） | PK(tenant,subject,evidence_id)；UNIQUE(tenant,subject,source_ref_id,source_span_ref) | FK source；relation support/contradict/context；valid_status 3 值 | 摄取单事务写；可被 invalidate 更新 |
| `personal_memories`（0008:54-75；ALTER 0010:1-7） | PK(tenant,subject,memory_id) | FK(type_id,type_version)；verification_state 4 值、status 4 值；assertion_origin/validity_json（0010） | 未接线（无服务构造） |
| `personal_memory_versions`（0008:76-104；ALTER 0010:9-15） | PK(tenant,subject,memory_id,version)；**UNIQUE(tenant,subject,operation_key)** | 双 FK；assertion_origin/validity_json（0010） | 未接线 |
| `personal_tasks`（0008:105-131） | PK(tenant,subject,task_id) | trigger_source user/event/schedule；status 8 值 | `add_task` 单事务（repository.py:587+）；未接线 |
| `personal_operation_receipts`（0008:132-153；ALTER 0010:17-19） | PK；**UNIQUE(tenant,subject,operation_key)** | request_hash(64)；CHECK `:150-151` pending⇔双 NULL / committed⇔均非空；evidence_refs_json（0010） | 未接线 |
| `personal_forget_constraints`（0008:154-174） | PK；UNIQUE(operation_key)；UNIQUE(target_kind,target_id,target_version,scope) | 遗忘约束 | 未接线 |
| `personal_source_event_progress`（0009:1-30） | PK(tenant,subject,owner_service,event_id)；UNIQUE(...,subject_sequence) | FK evidence；event_status 固定 'consumed'；evidence_status 6 值；CHECK `:25-28` registered⇔evidence_id 非空；**不可变** | `commit_source_event_progress` 单事务（repository.py:460-585） |
| `personal_source_event_cursors`（0009:31-44） | PK(tenant,subject,owner_service) | CHECK `:42-43` 全 0 或全正耦合；outbox/subject 双水位 | 同上 ON CONFLICT upsert |
| `personal_learning_settings`（0011:3-19） | PK(tenant,subject) | 5 个布尔 INTEGER CHECK IN(0,1)；background_budget_json object | 未接线 |
| `personal_learning_setting_receipts`（0011:20-35） | PK；UNIQUE(tenant,subject,operation_key) | FK settings | 未接线 |
| `personal_task_query_submissions`（0011:36-49） | PK(tenant,subject,query_key) | FK task | 未接线 |
| `personal_run_outcomes`（0011:50-63） | PK(tenant,subject,run_id) | status terminal/waiting/unknown；FK task | 未接线 |
| `personal_evidence_progress`（0011:64-79） | PK；UNIQUE(tenant,subject,task_id,evidence_id) | 双 FK task/evidence | 未接线 |
| `media_title_search`（sqlite 0006:10） | FTS5 虚表 `content='media_titles'`, `tokenize='trigram'` | 无触发器；由 `catalog_repository.upsert_title` 双写、迁移 `_normalize_search_titles` rebuild（`repository_sets.py:110`） | 仅 sqlite；pg 用 pg_trgm GIN |

**幂等/事务补充证据**：`merge` 域唯一键覆盖 request_key 级重试（preview/selection/confirmation/operation 各自 UNIQUE）；`consumption_activities` 以 request_key 幂等；`idempotency_records` 覆盖业务写操作；personal 域用 operation_key/sequence 双重去重。未见 `sync_operations` 的服务层使用（§2.5）。

---

## 3. SQLite vs PostgreSQL 差异清单（逐条）

1. **文件/编号**：sqlite 12 个迁移、pg 11 个。sqlite 独有 `0007_catalog_recent_search.sql`（`sqlite/0007:1-3`）；personal 域 sqlite 为 `0008–0012`、pg 为 `0007–0011`（sqlite 编号 = pg + 1）。`sqlite/0012_personal_goals_schedules.sql` 与 `postgresql/0011_personal_goals_schedules.sql` 均为 2 行注释、无 DDL（两库均未实现 goals/schedules）。迁移目录按方言独立解析（`repository_sets.py:21-25`），编号偏移不影响执行。
2. **类型系统整体**：sqlite 全部 65 张表 `STRICT`，主键用 `TEXT CHECK(length(x)=36)`，时间 `TEXT`，JSON 用 `TEXT CHECK(json_valid(...))`，布尔 `INTEGER CHECK(IN(0,1))`；pg 用原生 `UUID`（191 处）、`TIMESTAMPTZ`（96）、`JSONB`（54）、`BOOLEAN`（7），**无 STRICT**。
3. **personal 域 id 类型**：sqlite `TEXT`（`0008:7,19-20`），pg `UUID`（`0007:7,19-20`）；pg `personal_operation_receipts.request_hash` 为 `CHAR(64)`。→ 同一 SQL 在 sqlite 传 36 字符串、pg 传 UUID，需 `executor.id_value` 转换（`database.py:40-45`）。
4. **枚举扩展方式**：新增 `library_items.source='merge'`、`progress_records.last_source='merge'` 时，sqlite 因 CHECK 不能原地改，采用整表重建 copy→DROP→RENAME（`sqlite/0004:1,22,32-33,37,61`，并同步重建 `library_item_tags` 0004:16-31）；pg 用 `ALTER TABLE … DROP CONSTRAINT … / ADD CONSTRAINT …`（`postgresql/0004:1-6`）。→ **同一语义变更，两库迁移形态完全不同**。
5. **0005 标题 provenance**：sqlite 重建 `media_titles`（`sqlite/0005:20-43`：DROP INDEX→CREATE TABLE media_titles_v0005→copy→RENAME→重建 one_primary 部分索引，唯一键改为 `(media_id,source,title_type,language,title)`）；pg 原地 `ALTER TABLE ADD COLUMN source_updated_at` + `DROP CONSTRAINT media_titles_media_id_title_type_language_title_key` + `CREATE UNIQUE INDEX media_titles_source_title_unique` + 重建 one_primary（`postgresql/0005:1-25`）。
6. **全文检索实现**：sqlite 用 FTS5 虚表 `media_title_search(content='media_titles', tokenize='trigram')`（`sqlite/0006:10-29`），**无触发器**、由仓储双写（`catalog_repository.py:177-252`）；pg 用 `pg_trgm` GIN（`normalized_title public.gin_trgm_ops`，`postgresql/0006:6-11`）。pg 迁移含 `CREATE EXTENSION IF NOT EXISTS pg_trgm WITH SCHEMA public`（`:1`）→ **依赖 DB 扩展权限，且固定 schema=public**；pg 目录无 `media_title_search` 虚表。
7. **0006 私有媒体补标题**：sqlite 用 `randomblob` 拼 UUID 的无 `ON CONFLICT` INSERT（`sqlite/0006:5-8`）；pg 用 `gen_random_uuid()` + `ON CONFLICT DO NOTHING`（`postgresql/0006:2-5`）。
8. **最近活跃索引**：sqlite `0007:1-3` 建 `media_items_recent_active(updated_at DESC, media_id DESC) WHERE lifecycle='active'`；pg 目录 grep `recent` 零命中 → **pg 缺该索引**（对"最近活跃"分页的顺序/覆盖在两库不同）。
9. **JSON CHECK 差异**：sqlite 用 `json_valid`/`json_type(...)`（`sqlite/0010:6-7`），pg 用 `JSONB` + `jsonb_typeof`（`postgresql/0009:4-5`）；pg `NOT NULL DEFAULT '{}'::jsonb`。非法 JSON 在 pg 由类型系统拒绝、sqlite 由 CHECK 拒绝（错误码/时点不同）。
10. **personal 0010/0009 组织方式**：sqlite 5 条独立 `ALTER TABLE`（`0010:1-19`）；pg 3 条（把同一表的两个 ADD COLUMN 合并，`postgresql/0009:1-15`）。
11. **部分索引谓词**：布尔列谓词写法不同——sqlite `WHERE is_primary = 1`（`sqlite/0002:17`），pg `WHERE is_primary`；时间/状态谓词两库相同（如 `WHERE status='active'`）。语义等价。
12. **迁移 ledger 与执行器**：同一 `BaseRepositorySet.migrate()` 处理两方言（`repository_sets.py:32-84`），ledger 表 sqlite 为 STRICT（`:39-42`）、pg 用 `TIMESTAMPTZ`（`:44-48`）；两者都 `sql.split(";")` 逐条执行（`:70-72`）→ **迁移 SQL 不能包含字符串字面量中的分号**（两库同样受限；当前无 PL/pgSQL/触发器体）。
13. **重建期间依赖顺序**：sqlite 0004/0005 通过临时表重建被 FK 引用的表（`library_items`、`media_titles`），必须同步处理引用方（`library_item_tags` 0004:16-31）；pg 原地 ALTER 无此约束。→ 后续 sqlite 迁移若改核心表 CHECK 需复制这套重建模板。
14. **测试设施差异**：sqlite 走备份/恢复 + `PRAGMA integrity_check/foreign_key_check`（`test_schema_lifecycle.py:46-89`）；pg 走 `search_path` schema 隔离 `gate04_[0-9a-f]{32}`（`test_postgres_migrations.py:64`）且缺 `pg_dump/pg_restore` 时 skip（`:53-57`）。pg 迁移测试对 `CREATE EXTENSION` 的 schema=public 有隐含依赖。

---

## 4. H2 目标方案的数据结构差距（逐概念结论）

总原则：8 个候选概念中 **0 个必须新建业务表**；建议 2 处"扩展列/约束"，其余复用现有表或保持代码配置。理由：现库已覆盖 provider 字符串维度、导入批次、字段当前值、merge 审计链与事件幂等；在只有单一启用 provider（bangumi，`composition.py:110`）的当前阶段，新增独立 registry/history 表的写入方与读路径都不存在，属过度设计。

### 4.1 Source Registry — 结论：**复用（代码配置），不建表**
- 现有事实：无 `providers`/`sources` 表（两库 grep 仅 `provider_profile_snapshots`）；provider 身份散落在 `media_external_refs.provider`、`media_source_values.provider`、`catalog_imports.provider`、`account_bindings.provider`、`broadcast_slots.provider`、`remote_snapshots`/`merge_*` 的 provider 列，均无 FK。
- 代码侧已有注册与校验：`ProviderConfig`/`ProviderRegistry`（`provider_registry.py:17-113`）校验 provider_id 1..64、重复、enabled 未知集合报错；`ProviderRegistration` 校验声明 capabilities 必须有实现（`provider_contracts.py:207-236`）。
- 结论：**暂不建表**。若未来需要运行时开关/多实例外置配置，再落 `providers(provider_id PK, display_name, enabled, capabilities_json, storage_policy_json, updated_at)`，并把现有裸列保留为字符串（避免全表 FK 回填）。过度设计风险：现在建表 → 无写入方、需双写、需回填历史行。

### 4.2 Source State / Source Health — 结论：**需新表（轻量），但延后**
- 现有事实：无任何 provider/source 状态表；`media_source_values.fetched_at` 只能表达"最近一次成功写值"，无法表达失败/连续失败/下次重试。`catalog_imports.error_code` 仅失败导入批次级别（`0002:87-99`）。
- 结论：**需新表但非当前必要**：`source_health(provider, scope_key, last_attempt_at, last_success_at, last_error_code, consecutive_failures, next_due_at)`。前提是出现调度/重试器（当前无调度代码，只有按需 `refresh_media`/`ensure_external_entity`）。**过度设计风险高**：没有调度器时该表无写入方。
- 若只求可观测性：在 `media_source_values` 增 `last_attempt_at`/`last_error_code` 两列即可（可空、可回填 NULL），成本远低于新表。

### 4.3 Source Snapshot / Dataset Version — 结论：**复用 `catalog_imports`+`staging`，需补约束/血缘**
- 已有：导入批次（`catalog_imports`，`snapshot_version`、`checksum`、`record_count`、`activated_at`、每 provider 一个 active，`0002:87-99`）+ 记录暂存（`catalog_import_staging` PK(import_id,record_kind,external_id)，`payload_json`，`:101-107`）+ 发布流程（`import_entities`，`catalog.py:738-818`）。这正是"staging dataset → active dataset"的雏形。
- 缺：①`UNIQUE(provider,snapshot_version)`（同版本可重复导入）；②**实体/值到 import 的血缘**（`_persist_entity` 的 `import_id` 未使用，`catalog.py:913-1042`）；③记录级结果（哪些 staging 记录成功/失败/跳过，现只有整批 status）；④staging 的生命周期/清理（FK CASCADE 只在 import 删除时级联）。
- 结论：**复用 + 扩展**：加 `UNIQUE(provider,snapshot_version)`（注意历史重复行需先清理，见 §5.3），新增 `catalog_import_record_results(import_id,record_kind,external_id,media_id,status,error_code)`（PK 复用 staging 键，FK→staging CASCADE），`media_source_values` 增可空 `import_id` 列表达值级版本。**无需新 snapshot 实体表**。
- 另注意：collection 域的 `remote_snapshots`（`0004:63-80`）已是"带 content_digest/request_key 的数据集快照"，但它绑定 `account_bindings`，用于 merge preview，**不能**当 catalog dataset version 复用（语义不同）。

### 4.4 Source Freshness Metadata — 结论：**复用现有列，不建表**
- 已有列（见 §1 第7条）：`media_source_values.fetched_at`/`source_updated_at`、`media_external_refs.observed_at`、`media_ratings`/`media_images.fetched_at`、`broadcast_slots` 无抓取时间（`0002:70-85`）、`catalog_imports.activated_at`、`external_collection_items.observed_at`、`remote_snapshots.observed_at`。
- 缺：失败/重试/调度（同 4.2）；`broadcast_slots` 无 `observed_at`（排期抓取新鲜度不可见）；`media_titles` 无 per-source fetched_at（仅 `source_updated_at`，`0002`/`0005`）。
- 结论：**复用列**；若需要"排期新鲜度"可给 `broadcast_slots` 加可空 `observed_at`（低风险 ADD COLUMN，不重建表）。

### 4.5 Media Field Provenance — 结论：**复用当前值 + merge 冲突审计；历史表暂不建**
- 已有：`media_source_values` 的 `(provider, field_name, value_type, fetched_at, source_updated_at, storage_policy_ref, completeness)`（`0002:34-45`）表达"值来自谁、何时、按什么策略、完整度"；`media_titles.source`+`source_updated_at` 表达标题来源；`media_items.canonical_title_source`（0005）表达主标题来源；**字段级冲突/决策历史**在 `merge_decisions`（baseline/local/remote/override + 选择 + occurred_at，`0004:211-231`）与 `merge_preview_fields`（classification/permitted_choices，`:117-134`）。
- 缺：①同一 provider 的**值历史**（upsert 覆盖，`catalog_repository.py:267-298`）；②**字段级 source 版本/冲突状态**（非 merge 场景无冲突表）；③`storage_policy_ref` 只存字符串、无策略内容快照。
- 结论：**复用**。只有产品需要"字段值时间线"时才建 `media_source_value_history`（append-only），且需同时定义读路径与保留策略；当前单 provider，ROI 低。过度设计风险：历史表会让 upsert 变双写并放大存储。

### 4.6 Collection History / Personal Activity Events — 结论：**部分复用，不建通用事件表**
- 已有：`merge_decisions` 是收藏变更的"决策级历史"（`0004:211-231`，含 binding/media/receipt/occurred_at）；`library_items.updated_at`+`revision` 只能做 CAS 不能回溯；`consumption_activities` 是消费活动流（`0001:223-238`，request_key 幂等，唯一写入点 `calendar.py:1076-1144`），但**不是收藏历史**（无收藏 add/remove/update 事件、无 before/after、无 provider 维度）。
- `personal_source_event_progress`/`cursors`（`0009:1-44`）是"事件消费水位"（幂等消费 + 顺序），不是对外的活动事件流。
- 结论：**Collection History 可复用 `merge_decisions` 覆盖合并场景；通用收藏事件流需新表** `collection_events(tenant,owner,media_id,event_kind,before_json,after_json,source,occurred_at,request_key)`——但当前无消费方（前端/报告），**建议延后**。Personal Activity Events 直接扩展 `consumption_activities`（加可空 `external_id`/`payload_digest`/`supercedes_activity_id`），**不建新表**；需注意 `activity_kind` 现为自由文本、无字典（`0001:228`），扩展前应先定枚举或引入 kinds 表（现有 `progress_kinds` 可类比）。

### 4.7 Source Query Policy — 结论：**不需要表（配置/代码即可）**
- 已有：`StoragePolicy`（policy_id、persist_ratings、persist_images、`allows_field`，`provider_contracts.py:38-53`）+ `ProviderDescriptor`（capabilities、storage_policy、default_timeout_ms，`:54-63`）+ `ProviderRegistration` 校验（`:207-236`）；按用户/绑定覆盖的抓取字段已有 `account_bindings.pull_fields_json`（`0003:9`）。
- 结论：**不建表**。若未来策略需租户级运行时编辑，再考虑 `source_query_policies` 或复用 `user_settings`（`0001:72-80`，键值+JSON）；当前无写入口。

### 4.8 汇总表

| 概念 | 结论 | 工作量 | 过度设计风险 |
|---|---|---|---|
| Source Registry | 复用代码配置，不建表 | 0 | 建表→无写入方/需回填 |
| Source State/Health | 新表（轻量）但延后；可先加 2 列 | 小（列）/中（表） | 无调度器时表空转 |
| Source Snapshot/Dataset Version | 复用 `catalog_imports`+staging；补唯一约束与记录结果表 | 中 | 建"snapshot 实体表"重复现有批次 |
| Source Freshness | 复用列；最多给 broadcast_slots 加 observed_at | 小 | 建独立 freshness 表重复列 |
| Media Field Provenance | 复用当前值 + merge_decisions；历史表延后 | 0–小 | 历史表双写/存储膨胀 |
| Collection History | merge_decisions 部分复用；通用事件表延后 | 中 | 无消费方的事件流 |
| Personal Activity Events | 扩展 `consumption_activities` | 小 | 新建事件表与 personal 域重复 |
| Source Query Policy | 不建表（代码配置） | 0 | 无写入方的策略表 |

---

## 5. H3 双数据库兼容性与迁移风险

### 5.1 方言差异如何在仓储代码中兼容？
- **执行器适配**（主机制）：`SqlExecutor.execute` 在 pg 下把 `?` 全量替换为 `%s`（`database.py:18-20`）；`json_value` pg→`Jsonb`/sqlite→`json.dumps`（`:23-31`）；`date_value` pg→datetime/sqlite→字符串（`:33-38`）；`id_value` pg→UUID/sqlite→原样（`:40-45`）；`json_result` 反向（`:47-56`）。所有仓储统一写 `?` 占位 + `ON CONFLICT`。
- **显式方言分支仅 6 处**：`catalog_repository.py:193`、`:237`、`:423`（sqlite 且 len>=3 且 offset<512 走 FTS5）、`:439`（FTS5 查询）；`repositories.py:114`（pg `SELECT … FOR UPDATE` / sqlite no-op `UPDATE`）；`media_merge_repository.py:489`。
- 迁移目录按方言拆分（`repository_sets.py:21-25`）；`SqliteRepositorySet`/`PostgresRepositorySet` 只设 dialect（`:113-124`）。
- 契约测试同一套用例两方言各跑（`test_repository_contract.py:10-74`），并有 `test_postgres_gate04.py` 覆盖 pg 专有路径。
- **限制**：`?` 替换是字符串级、无转义（SQL 字面量含 `?` 会被误替换）——现有 SQL 未见此情况，但新代码需避免。

### 5.2 新设计是否受事务封装限制？
- 封装只提供**单连接、单事务、无嵌套/savepoint、无自动重试、无跨库事务**：sqlite 每个 `transaction()` 新建连接并设 `PRAGMA foreign_keys=ON/WAL/synchronous=FULL`（`database.py:66-82`）；pg 每事务一个连接 + `BoundedSemaphore(max_connections)` + `SET LOCAL statement_timeout` + `idle_in_transaction_session_timeout` + 墙钟超时抛 TimeoutError（`:85-125`）。
- 服务层模式：每个写方法一个 `with repositories.transaction() as tx`（identity 14 处、catalog 15 处、library 8 处、progress 5 处、media_merge 10 处、account_sync 9 处、calendar 13 处、settings/users 各 4 处）；**跨事务编排已存在 3 例**：`import_entities`（tx1 staging / tx2 应用 / tx3 失败标记，`catalog.py:738-818`）、`register_binding`（tx1 权限 / 网络校验 / tx3 写入，`account_sync.py:297-386`）、`merge.commit`（阶段1/逐 item/阶段3，`media_merge.py:830-1091`）。
- 结论：新设计必须按"**单事务单聚合、跨聚合用显式状态机 + 可重放**"设计；不能假设多步原子。若需要 savepoint/重试，须先扩展 `database.py`（当前无此能力）。
- 迁移执行器限制：`split(";")` 逐条（`repository_sets.py:70-72`）、版本必须连续、无 down、无事务包裹整文件（逐条 autocommit/隐式事务）→ **多语句迁移中途失败会留部分 DDL**（sqlite 0004/0005 重建式迁移尤其危险，见 §5.5）。

### 5.3 是否存在不能安全回填的字段？
- **NOT NULL 无默认的既有列**：`media_items.canonical_title`/`media_type`/`entity_kind`/`visibility`/`created_at`、`library_items.tenant_id/owner_id/media_id/status/source/created_at`、`progress_records.payload_json`、`media_source_values.storage_policy_ref`、`catalog_imports.snapshot_version/status/created_at`、`merge_*` 的各类 digest/status 等。给旧表加 NOT NULL 列必须带 DEFAULT（SQLite 允许 `ADD COLUMN … NOT NULL DEFAULT`，0010 即示范，`sqlite/0010:1-3`）或整表重建。
- **UNIQUE 约束回填**：`media_titles` 每 `(media_id,source)` 仅一个 primary（`0005:43-45`）——回填 canonical 标题若与既有 primary 冲突会失败（0005 已用"取 is_primary 值、private 兜底 local"的回填规避，`sqlite/0005:6-17`）；`catalog_imports` 每 provider 一个 active、`account_bindings` 每外部账号一个 active、`sync_conflicts` 每 (binding,media,field) 一个 open 均为部分唯一索引，**不能批量插入并行 active/open 行**。
- **FK 回填**：`media_external_refs.media_id`、`catalog_import_staging.import_id`、`library_item_tags` 双 FK、merge 域 5 个 FK；新增引用列若 NOT NULL 必须先保证目标存在（可空列更安全）。
- **JSON 约束**：sqlite `json_valid`/`json_type` CHECK 与 pg `JSONB` 类型在写入时校验；回填非法 JSON 会整行失败，且 sqlite 的 `json_type`（0010）在旧版本 SQLite 可能不可用（见 §8）。
- 结论：安全回填策略 = 新增列可空或带 DEFAULT；唯一约束类改动需数据清理脚本 + 先建"非唯一索引→清理→建唯一"的顺序；涉及 CHECK 枚举扩展在 sqlite 必须重建表。

### 5.4 是否存在需维持的外部身份唯一性？
- `media_external_refs` **PK(provider, entity_type, external_id)**（`0002:21-32`）：一个外部实体只能映射一个 media；provider 是字符串，改名/合并 provider 需全表 UPDATE（无 provider 表可级联）。
- `account_bindings` 部分唯一（tenant,owner,provider,external_account_id）WHERE active（`0003:18`）：同一外部账号同时只能有一个 active binding；re-bind 需先 revoke。
- `media_titles` 唯一 `(media_id,source,title_type,language,title)` + 每 `(media_id,source)` 一个 primary（`0005:43-45`）：标题写入必须遵守"先清 primary 再插"（`catalog_repository.clear_primary_titles`）。
- `external_collection_items` UNIQUE(binding,provider,entity_type,external_id)（`0003:34`）、`remote_snapshot_items` UNIQUE(snapshot,provider,entity_type,external_id)（`0004:94`）。
- 幂等/操作唯一键：`consumption_activities` (tenant,owner,request_key)、`idempotency_records` 六元组、`sync_operations` (binding,op_key)、merge 域 request_key/operation_key、personal `(tenant,subject,operation_key)` 与 `subject_sequence`。
- 结论：新增"source/source_id"维度时**不能破坏** `media_external_refs` PK 与 `media_titles` 唯一性；若要支持同一 provider 多 source 身份，需扩展 PK 或新增映射表（高风险，非必要）。

### 5.5 是否存在可能破坏已有用户收藏的迁移风险？
- **表重建**：sqlite 0004 重建 `library_items`/`library_item_tags`/`progress_records`，0005 重建 `media_titles`（`sqlite/0004:1-61`、`0005:19-43`）。风险点：①重建时未同步的引用表会触发 FK 失败/数据丢失（0004 已同步重建 tags，`:16-31`）；②重建期间若进程中断，runner 无整文件事务（§5.2）→ 可能留下 `_v0004` 临时表与缺失主表；③`media_id` 稳定性依赖 copy 不重算（`test_media_merge_migrations.py:151-168` 断言 library 行保留）。
- **合并重映射**：`merge.commit` 会 create/update `library_items`/`progress_records` 并写 `merge_decisions`，不改 `media_items.media_id`；媒体实体合并（`lifecycle='merged'`）无写入方（§1 第12条）→ 当前不存在"收藏指向被合并实体"的迁移路径。
- **FK 级联**：`account_bindings` 删除会级联删 `external_collection_items`/`sync_*`/`remote_snapshots`（`0003:23,40,54,72`；`0004:67`）；但 `merge_previews.binding_id` 无 CASCADE（`0004:104`）→ 存在 preview 时删 binding 会被 FK 拒绝而非级联。当前 `revoke_binding` 是 UPDATE（`account_sync.py:394-429`），安全。
- **失败导入**：`import_entities` tx1 成功后 tx2 失败只标 failed（`catalog.py:800-818`），staging 行保留（无清理），重跑同 provider 会与 active 唯一索引交互（`supersede_active_imports`）。
- 结论：收藏数据本身未见可被破坏的路径（`media_id` 稳定、无实体重映射写者）；主要风险在**迁移中途失败**与**sqlite 重建依赖顺序**，需运行验证（§8）。

---

## 6. 事务边界与幂等专项（仅写有证据的）

### 6.1 单事务内多表写入
| 服务方法 | 事务内写入 | 证据 |
|---|---|---|
| `IdentityService.initialize_local_owner` | users + local_owner_setup | `identity.py:69-73` → `repositories.py:65-71` |
| `IdentityService.register_external_user` | users + external_identities（unique 冲突→ServiceError） | `identity.py:99-108` |
| `LibraryService.create_local_media` | media_items + media_titles（+ FTS 行） | `library.py:146-216` |
| `LibraryService.add` | library_items + library_item_tags（+ tags 建/查） | `library.py:218-300` |
| `ProgressService.set_unit_states` | progress_unit_states（replace）+ progress_records（create/update） | `progress.py:405-422` |
| `ProgressService.delete_record` | progress_records + progress_unit_states | `progress.py:451-483` |
| `CalendarService.record_activity` | consumption_activities 单行 + 回读 | `calendar.py:1076-1144` |
| `CatalogService.link_external_ref` | media_external_refs 单行（读校验后） | `catalog.py:648-681` |
| `CatalogService.import_entities` tx1 | catalog_imports + N×catalog_import_staging | `catalog.py:756-795` |
| `CatalogService.import_entities` tx2 | N×(media_items+media_titles+media_external_refs+media_source_values+media_ratings+media_images) + relations + broadcast_slots + catalog_imports 状态 | `catalog.py:795-810`、`913-1115` |
| `AccountSyncService.register_binding` tx3 | account_bindings + idempotency_records（begin/finish） | `account_sync.py:341-386` |
| `AccountSyncService.create_remote_snapshot` | remote_snapshots + N×remote_snapshot_items | `account_sync.py:433-616` |
| `MediaMergeService.create_preview` | merge_previews + N×merge_preview_fields + idempotency_records | `media_merge.py:249-480` |
| `MediaMergeService.save_selection` | merge_selections（+ preview 校验） | `media_merge.py:617-743` |
| `PersonalRepository.commit_source_event_progress` | personal_sources + personal_evidence + personal_source_event_progress + personal_source_event_cursors（+ invalidate 旧 evidence） | `personal_infrastructure/repository.py:460-585` |

### 6.2 多事务流程（存在部分提交窗口）
1. `catalog.import_entities`：tx1 写 staging → **提交** → tx2 应用/发布 → 失败则 tx3 标 failed。窗口：tx1 与 tx2 之间崩溃 → staging 导入永久停留 staging（无清理/无重试器），且 active 未切换。证据 `catalog.py:738-818`。
2. `account_sync.register_binding`：tx1 权限检查 → **事务外网络校验**（`account_sync.py:312`）→ tx3 写入。窗口：校验通过但写入失败无补偿（幂等重放可补，唯一冲突转 duplicate_binding）。设计上网络调用避免长事务（合理），但**校验与写入非原子**。
3. `media_merge.commit`：阶段1（建 operation+receipts）→ 阶段2 每 item 独立事务（apply + decision + receipt completed）→ 阶段3 汇总 completed/partial。窗口：阶段2 部分 item 成功、进程崩溃 → operation 保持 pending、receipts 部分 completed/pending，重试按 receipt 重放（gate04 覆盖回滚与重放，`test_postgres_gate04.py:162-264`）。**partial 是显式状态**（`:321-324`）。
4. personal 域：仓储**每个方法各自开事务**（repository.py 25 处），personal service 若需跨方法原子（如内存写 + 任务绑定）当前做不到；需在服务层合并事务。

### 6.3 幂等键覆盖矩阵
| 路径 | 幂等键 | 重试语义 | 缺口 |
|---|---|---|---|
| 通用业务写（identity/library/progress/calendar/catalog 等） | `idempotency_records` 六元组（0001:255） | 抢到→执行；未抢到→比对 request_digest，一致且 completed 则回放 result_json，否则 `request_in_progress`/`request_key_reused`（`context.py:80-124`） | **无 expires_at/lease/接管**（0001:239-256 无该列）→ 进程崩溃留下的 in_progress 永久阻塞同 key 重试 |
| 消费活动 | `consumption_activities` UNIQUE(tenant,owner,request_key)（0001:236） | 先经 `begin_idempotent_write(action="activity.record")` 用六元组+digest 校验并回放；若活动已存在但无幂等记录→`request_key_reused`，不会静默复用（`calendar.py:1096-1103`） | 活动表自身无 digest 列校验兜底 |
| 收藏合并 | preview/selection/confirmation/operation 各自 request_key/operation_key + digest（0004:97-194） | operation 完全一致→replay receipt；request_key 复用不同 selection→`request_key_reused`（`media_merge.py:860-940`、gate04:255-264） | 阶段2 逐 item 事务，无全局原子 |
| 账户同步 | `sync_operations` UNIQUE(binding_id,op_key)（0003:85） | 设计为 pending/delivered/unknown 状态机 + request_digest | **服务层零调用（遗留）** |
| 个人记忆/任务 | `personal_operation_receipts` UNIQUE(tenant,subject,operation_key) + request_hash（0008:132-153） | pending/committed 状态 + effect_id | 未接线 |
| 个人事件摄取 | `personal_source_event_progress` 自然键 + 不可变比对；`subject_sequence`/`outbox_sequence` 水位（0009:1-44） | 重复事件完全一致→回放 evidence；不一致→SourceEventConflict；乱序→OutOfOrderSourceEvent（`repository.py:485-527`） | 写入路径未接线到服务/API |
| 目录导入 | 无 per-record 幂等 | 重跑 import 生成新批次；`_persist_entity` 按 external ref upsert | staging 无记录级状态，失败重试语义不明确 |

### 6.4 事务/幂等结论
- 单事务多表写入在 sqlite 下是**真原子**（同一连接、外键开启、异常 rollback，`database.py:66-82`）；pg 同样单事务（`:85-125`）。两库行为一致。
- 部分提交仅存在于上述 3 处显式多事务编排；其中只有 merge 有完整重放测试（gate04），catalog import 与 register_binding 的窗口无自动化补偿测试（未运行验证，见 §8）。
- 幂等设计总体覆盖"写请求"，但**缺少过期/接管机制**，长事务或崩溃后同 request_key 无法重试，这是最实际的可靠性缺口。

---

## 7. 报告第 4 节可直接使用的结构矩阵

> 缺失能力仅写有代码/DDL 证据的项；"相关 Service"按当前实际调用者标注。

| 表名 | 职责 | 关键约束 | 相关 Service | 缺失能力 |
|---|---|---|---|---|
| `users` | 租户/用户主体 | PK user_id；UNIQUE(tenant,user)；status 枚举 | IdentityService | 无软删除/合并用户（status 仅 active/disabled） |
| `local_owner_setup` | 单例本机 owner | singleton CHECK=1；user UNIQUE；复合 FK | IdentityService | 无（单机模式够用） |
| `external_identities` | 外部身份映射 | UNIQUE(issuer,stable_subject)；FK CASCADE | IdentityService | 无 issuer 注册/元数据表 |
| `auth_sessions` | 会话 | token_digest UNIQUE；expires_at | IdentityService | 无设备/IP 审计列 |
| `delegation_grants` | 委托授权 | scopes_json；expires_at；audit_id UNIQUE | IdentityService/context | 无撤销审计表（仅 revoked_at 列） |
| `user_profiles` / `user_settings` | 用户资料/设置 | PK 复合；JSON CHECK | UserService/SettingsService | 无设置版本历史 |
| `provider_profile_snapshots` | provider 用户资料快照 | PK36；JSON CHECK | UserService | 无 provider 注册表可引用 |
| 维度表 5 张 | media/entity/relation/progress 字典 | 种子 INSERT；relation 规则表 | CatalogService（读） | 新增类型需迁移（无运行时可扩展） |
| `media_items` | 媒体实体 | visibility/lifecycle CHECK；merged 自引用；canonical_title_source | Catalog/Library/MediaMerge | `lifecycle='merged'` 无写入方；无 source 维/无最近活跃 pg 索引 |
| `media_relations` | 实体关系 | UNIQUE(type,src,tgt)；src≠tgt；规则表校验在服务层 | CatalogService | 无软删除/关系来源列（source 有，无 provider） |
| `media_titles` | 标题 + 来源 | 唯一(media,source,type,lang,title)；每源一 primary；FTS 同步 | CatalogService | FTS 双写无触发器兜底；无 per-source fetched_at |
| `media_external_refs` | 外部身份映射 | **PK(provider,entity_type,external_id)**；observed_at | CatalogService | 无失效/删除状态列；provider 无 FK |
| `media_source_values` | 字段级来源值 | PK(media,provider,field)；storage_policy_ref/completeness/fetched_at | CatalogService | 覆盖写无历史；无 import 血缘；无冲突标记 |
| `media_ratings` / `media_images` | 评分/图片 | PK(media,provider[+kind])；覆盖写 | CatalogService | 无历史；无策略内容快照 |
| `broadcast_slots` | 外部排期 | UNIQUE(provider,external_slot_id) WHERE 非空 | CatalogService | 无 observed_at（抓取新鲜度不可见） |
| `catalog_imports` | 导入批次/数据集版本 | 每 provider 一个 active；snapshot_version 无唯一 | CatalogService | 无 UNIQUE(provider,snapshot_version)；无记录级结果/回滚 |
| `catalog_import_staging` | 批次暂存记录 | PK(import,kind,external_id)；FK CASCADE | CatalogService | 无记录级状态/错误/抓取时间/清理 |
| `library_items` | 收藏 | UNIQUE(tenant,owner,media)；status/rating/source；revision CAS | Library/MediaMerge | 无软删除；无收藏事件历史；`source='merge'` 已扩 |
| `library_tags` / `library_item_tags` | 标签/关联 | UNIQUE(tenant,owner,normalized)；双 FK CASCADE | LibraryService | 无标签来源/合并历史 |
| `progress_records` | 进度 | UNIQUE(tenant,owner,media,kind,unit_kind)；JSON payload；last_source | Progress/MediaMerge | 无进度事件历史；payload schema 演进无 registry |
| `progress_unit_states` | 单元级状态 | PK 复合；state/unit_kind CHECK | ProgressService | 无 revision/updated_by |
| `media_plans` | 观看/阅读计划 | plan_kind 1..64；status 枚举 | MediaPlanService | 无 plan 事件历史 |
| `calendar_entries` | 日历条目 | 三态 CHECK 强耦合；starts_at 索引 | CalendarService | 无外部日历同步身份列 |
| `consumption_activities` | 消费活动流 | UNIQUE(tenant,owner,request_key)；digest；自由文本 kind | CalendarService | 无 provider/external_id/payload；kind 无字典；无更正/删除语义 |
| `idempotency_records` | 写请求幂等 | 六元组 UNIQUE；status 2 态；result_json | 所有写服务（context） | **无 expires_at/lease**；无清理/TTL |
| `account_bindings` | 外部账号绑定 | 部分 UNIQUE(active)；scopes/pull_fields JSON；credential_ref 字符串 | AccountSyncService | 无凭据表/加密存储；无 refresh token 生命周期列 |
| `external_collection_items` | 远程收藏镜像 | UNIQUE(binding,provider,entity,external)；mirror_status | **无（遗留）** | 无服务写入/读取；无 observed 历史 |
| `sync_baselines` / `sync_conflicts` / `sync_operations` | 同步基线/冲突/操作 | 部分唯一 open；UNIQUE(binding,op_key) | **无（遗留）** | 服务层已退役（account_sync.py:655-674）；baseline 改由 merge_decisions 承担 |
| `remote_snapshots` / `remote_snapshot_items` | 远程收藏快照 | UNIQUE(binding,request_key)；digest/completeness；items 唯一 | AccountSyncService | 无清理/保留策略；无 source 身份版本 |
| `merge_previews` / `merge_preview_fields` | 合并预览 | PK36；UNIQUE(preview,item,field)；classification 11 值 | MediaMergeService | preview 过期无清理（status=expired 仅状态） |
| `merge_selections` / `merge_confirmations` | 选择/确认 | request_key 唯一；confirmation_digest UNIQUE；单次消费 | MediaMergeService | 无撤销已消费 confirmation 的路径 |
| `merge_operations` / `merge_item_receipts` | 操作/回执 | request_key 唯一；receipt 唯一(operation,item)；partial 状态 | MediaMergeService | 无后台重试器；partial 需调用方重放 |
| `merge_decisions` | 合并决策（字段级冲突历史） | UNIQUE(operation,item,field)；baseline/override；occurred_at | MediaMergeService | 只覆盖 merge 场景；无通用字段历史 |
| personal 域 15 表 | 个人记忆/事件/学习 | operation_key/sequence 幂等；JSON CHECK | **仅读路径 MCP**（`personal_memory.py:57-90`） | 写入未接线；goals/schedules 无表 |
| `media_title_search`（sqlite only） | FTS5 标题索引 | 虚表 content=media_titles；trigram | CatalogService（sqlite 搜索） | 无触发器；pg 无对应（用 trgm） |

---

## 8. 无法确认 / 需运行验证事项

1. **未运行任何迁移或测试**：两库迁移在空库、v5 既有库、生产 DSN 上的真实行为（错误码、DDL 中途失败行为、SQLite 版本对 `STRICT`/FTS5/`json_type` 的支持）均未验证。
2. **pg 扩展权限**：`CREATE EXTENSION pg_trgm WITH SCHEMA public`（`postgresql/0006:1`）在受限权限 DSN 上是否成功未知；且固定 schema=public 与非 public search_path 部署的兼容性未验证。
3. **迁移中途失败**：runner 逐条执行而非整文件事务（`repository_sets.py:70-72`），sqlite 0004/0005 重建式迁移若在 copy 与 rename 之间失败会留下什么状态，未运行验证。
4. **pg 缺 `media_items_recent_active` 是否有意**：可能是遗漏也可能 pg 侧另有排序策略，源码中无法确认意图（需 git 历史/作者确认）。
5. **`import_id` 未用于血缘是否有意**：`_persist_entity` 接收但完全不使用（`catalog.py:913-1042`），无法从代码确认是未完成实现还是设计上不需要。
6. **personal 摄取服务的调用方**：`PersonalIngestionService`/`PersonalMemoryRepository` 在 `backend/src` 中无构造点（grep 零命中），只有 `PersonalSearchStore` 被 composition 构造（`composition.py:149`）→ 个人域写路径是否计划由外部服务调用，无法确认。
7. **`sync_*` 残留表的未来计划**：服务层退役（`account_sync.py:655-674`）与仓储方法保留并存，无法确认是保留兼容还是待删除。
8. **FTS5 一致性**：`upsert_title` 双写依赖代码路径；异常中断可能造成 `media_title_search` 漂移，修复命令仅迁移期调用（`repository_sets.py:110`），是否有运维 rebuild 入口未确认。
9. **幂等留存**：`idempotency_records` 无 TTL/清理逻辑（grep 无 DELETE），长期增长与 in_progress 卡死的影响未做运行评估。
10. **金额/并发边界**：`PostgresDatabase` 的 `BoundedSemaphore(max_connections)` 与 `statement_timeout` 实际取值来自配置（`config.py`），未运行验证候选默认值是否适合 merge 长事务。
