# Domain E + F 审计：Personal Library 数据模型、历史可分析性、Personal Agent / Interest Engine 数据接入

> 审计对象：OtakuNeko-Rebuild 后端业务库（`backend/migrations/{sqlite,postgresql}`、`backend/src/otakuneko_*`）与 Personal 记忆/检索域。
> 方法：只读静态审计（迁移、源码、测试源码）。**未运行 pytest / 脚本 / DB / 网络**。判断以实际源码与迁移为准；`docs/adr`、`docs/contracts`、`docs/reports/Personal-P*.md` 仅作意图补充、不作实现证据。
> 证据格式：`相对仓库根路径:行号`。审计日期：2026-11-22。

## 1. 结论速览

1. 【已实现】收藏当前状态持久化完整：`library_items` 单行保存 `status/rating/notes/source/revision/created_at/updated_at`，`UNIQUE(tenant_id,owner_id,media_id)` 保证"一媒体一行当前状态"。`backend/migrations/sqlite/0001_business_core.sql:127-141`；`backend/src/otakuneko_services/library.py:218-300,413-512`。
2. 【已实现】标签多对多持久化，收藏删除时标签关联随 FK 级联删除、标签词条保留。`backend/migrations/sqlite/0001_business_core.sql:143-158`；`backend/src/otakuneko_infrastructure/repositories.py:463-497`。
3. 【已实现】观看/阅读进度当前状态：`progress_records`（`payload_json`、`revision`、`last_source`）与 `progress_unit_states`（逐 episode/volume/chapter 单元）。`backend/migrations/sqlite/0001_business_core.sql:159-187`；`backend/src/otakuneko_services/progress.py:122-236,320-449`。
4. 【已实现】消费活动日志：`consumption_activities` 记录 `media_id/activity_kind/occurred_at/quantity/unit/source`，可由 `activity.record` 显式写入并按单媒体读取。`backend/migrations/sqlite/0001_business_core.sql:223-238`；`backend/src/otakuneko_services/calendar.py:1066-1142,1144-1157`。
5. 【未实现】收藏/评分/状态**历史**：全库无 `collection_events`、`rating_history`、`watch_status_history`、`personal_activity_events`、`audit_log`、业务 `outbox` 表；评分/状态更新是原地覆盖（`backend/src/otakuneko_infrastructure/repositories.py:407-435`）。2025 年评 8 分、2026 年改为 10 分时，只能查到 10，查不到 8 及两次发生时间。
6. 【部分实现】唯一的字段级变更审计是 `merge_decisions`（远端冲突经用户确认后逐字段记 `local/remote/baseline/local_revision_before/after/occurred_at`），但只覆盖 merge 提交路径；且只有内部 `get_latest_merge_decision`，无 HTTP/MCP 查询接口。`backend/migrations/sqlite/0004_media_merge.sql:211-231`；`backend/src/otakuneko_services/media_merge.py:1298-1345`；`backend/src/otakuneko_infrastructure/media_merge_repository.py:276-281`。
7. 【部分实现】本地编辑与远端数据分离：`source` 枚举 `local/import/agent/merge`，`custom_title` 本地覆盖不丢；但远端→本地自动同步的 Service 操作全部 retired，Bangumi 数据只落只读快照。`backend/migrations/sqlite/0004_media_merge.sql:1-7`；`backend/src/otakuneko_services/account_sync.py:655-674`。
8. 【已实现】删除收藏只删 `library_items` 行（标签关联级联），不删 `media_items`，也不清理该媒体的 `progress_records/progress_unit_states/consumption_activities`。`backend/src/otakuneko_services/library.py:514-552`；`backend/migrations/sqlite/0001_business_core.sql:131,153-158,159-187,223-238`。
9. 【部分实现】Personal 记忆域可运行：L1 记忆 + 版本历史 + 来源/证据 + 提案回执 + L0 内存投影 + 有界检索 MCP；但默认不接入 browser Agent（`memory_reader=None`、能力集无 personal 工具），且证据来源仅会话转录。`backend/src/otakuneko_backend/browser_agent.py:81-90,362-375`；`backend/src/otakuneko_personal/ingestion.py:50,62-77,80`。
10. 【未实现】Interest Engine 无源码模块；仅 `interest_hypothesis` 记忆类型与文档描述。`backend/src/otakuneko_personal/types.py:113-125`；`backend/src/otakuneko_personal/memory.py:82-110`；`docs/contracts/personal-memory-learning-v1.md:21`；`docs/adr/ADR-0017-personal-memory-learning-and-subagent.md:19`。
11. 【部分实现】Personal Agent 的本地业务读能力只有 6 个只读 MCP 工具，且仅在部署配置 `mcp_internal_url`+`mcp_internal_secret` 时装配；`library_list` 无 tag/时间范围/评分过滤、`limit≤20`，`progress_get` 仅单媒体。`backend/src/otakuneko_backend/browser_agent.py:146-148,166-178,291-302`；`backend/src/harness_adapters/business/definitions.py:153-189`。
12. 【未实现】"业务收藏 → Interest Evidence"链路：`personal_evidence` 只接受会话事件，业务事件在构造时即报 `unsupported source event type`；无业务 outbox、无事件发布；merge 完成不入队。`backend/src/otakuneko_personal/ingestion.py:50,71,80`；`backend/tests/backend/integration/test_evidence_ingestion.py:385-402`。
13. 【部分实现】场景 E 只能做"当前收藏快照"级分析：可分页拉 `library_list`（需配置）、逐媒体取 `media_get_detail`/`progress_get`；"最近两年"只能按 `created_at` 近似，且 `created_at` 语义随来源不同（import 沿用旧 `updated_at`，local 为本地写入时间）。`backend/src/otakuneko_migration/legacy_import/importer.py:1000-1034`；`backend/src/otakuneko_backend/mcp/catalog.py:285-305`。
14. 【未实现】增量分析：业务侧无 `updated_at` 变更流/游标，只有分页 cursor（`created_at`+id）；Personal 增量游标仅覆盖会话事件；learning 任务表无代码引用、goals/schedules 迁移为空。`backend/src/otakuneko_infrastructure/repositories.py:499-547`；`backend/migrations/sqlite/0009_personal_event_ingestion.sql:31-44`；`backend/migrations/sqlite/0011_personal_learning_tasks.sql:3-18`；`backend/migrations/sqlite/0012_personal_goals_schedules.sql:1-2`。
15. 【无法确认】`media_items.lifecycle='merged'` 后 `library_items.media_id` 是否/如何被重指向（未找到写入代码）；Harness Journal 是否能作为会话旁证（本次未审 Journal，且不得据此认定业务历史已实现）；测试是否通过未运行验证。

## 2. E1 当前个人业务实体（逐问）

### E1-1 真实数据模型（表/字段/关系）

业务库 sqlite 结构（PostgreSQL 同构，`source/last_source` 枚举由 ALTER 扩展）：

```
users
 ├─ library_items (media_id → media_items, UNIQUE tenant+owner+media, revision 乐观锁)
 │    └─ library_item_tags >── library_tags (词条按 owner 唯一)
 ├─ progress_records (media_id, kind, unit_kind；UNIQUE 每媒体每 kind/unit)
 │    └─ (payload_json)
 ├─ progress_unit_states (media_id + unit_media_id, episode/volume/chapter 状态)
 ├─ media_plans (media_id, plan_kind/status/revision)
 ├─ calendar_entries (media_id 可空, event_kind/status)
 └─ consumption_activities (media_id, activity_kind/occurred_at/quantity/source)
```

- `library_items`：`backend/migrations/sqlite/0001_business_core.sql:127-141`（`status` 枚举 `planned/in_progress/completed/on_hold/dropped` L132；`rating` 0..10 可空 L133；`notes`≤16384 L134；`source` L135；`revision` L136；`created_at/updated_at` L137-138；唯一约束 L139）。
- `library_tags`/`library_item_tags`：`0001:143-158`（`normalized_name` 唯一 L150；关联表 PK 与双 FK `ON DELETE CASCADE` L153-158）。
- `progress_records`：`0001:159-174`（`kind` FK `progress_kinds` L164；`payload_json` JSON L167；`last_source` L169；`UNIQUE(tenant,owner,media,kind,unit_kind)` L172）。
- `progress_unit_states`：`0001:175-187`（PK 含 `unit_kind/unit_media_id` L184；`position_json` L182）。
- `media_plans`：`0001:188-200`；`calendar_entries`：`0001:201-222`；`consumption_activities`：`0001:223-238`；`idempotency_records`：`0001:239+`。
- 扩展：`0004_media_merge.sql` 重建 `library_items` 与 `progress_records` 仅扩展 source 枚举（sqlite L1-15/L38-53；PostgreSQL 用 ALTER 实现 `backend/migrations/postgresql/0004_media_merge.sql:1-7`）；`0005` 增 `custom_title`（`backend/migrations/sqlite/0005_media_title_provenance.sql:3-4`）。
- 服务层：`backend/src/otakuneko_services/library.py:146-594`；进度 `backend/src/otakuneko_services/progress.py:122-490`；活动/日历 `backend/src/otakuneko_services/calendar.py:1066-1157`。

### E1-2 哪些个人数据与 Media ID 关联

- 收藏与标签：`library_items.media_id`（`0001:131`）、`library_item_tags.library_item_id`（`0001:153-158`）。
- 进度：`progress_records.media_id`（`0001:163`）、`progress_unit_states.media_id`/`unit_media_id`（`0001:178-180`）。
- 计划/日历：`media_plans.media_id`（`0001:192`）；`calendar_entries.media_id` 可空（`0001:205`）。
- 消费活动：`consumption_activities.media_id`（`0001:227`）。
- 外部身份映射：`media_external_refs(provider, external_id → media_id)`（`backend/migrations/sqlite/0002_catalog.sql:21-32`）；`external_collection_items`（`backend/migrations/sqlite/0003_account_sync.sql:21-36`）。
- 账号级而非媒体级：`user_profiles`（`0001:50-60`）、`provider_profile_snapshots`（`0001:61-71`）、`user_settings`（`0001:72-81`）。

### E1-3 评分与收藏状态是否独立管理

**不独立。** 评分是收藏行内字段：`backend/migrations/sqlite/0001_business_core.sql:132-133`；每媒体每 owner 仅一行（唯一约束 `0001:139`）；更新路径直接覆盖 `library_items.rating`（`backend/src/otakuneko_infrastructure/repositories.py:407-435`，`UPDATE library_items SET status=?,rating=?,notes=? ...`）。
不存在用户评分表；`media_ratings` 是 provider 社区评分聚合（PK `media_id+provider`，`score/scale_min/scale_max/vote_count`），不是个人评分：`backend/migrations/sqlite/0002_catalog.sql:47-58`。

### E1-4 用户自定义点评是否支持

- 支持"自由文本笔记"，不支持结构化 review 实体：`library_items.notes`（≤16384，`0001:134`），`create/update` 均可写（`backend/src/otakuneko_services/library.py:218-300,413-512`，patch 白名单含 `notes` L422；HTTP `backend/src/otakuneko_backend/http_api.py:838-861,863-877`）。
- 无 `reviews` 表/服务；`backend/src/otakuneko_services`、`backend/src/otakuneko_infrastructure` 中 "review" 只命中 merge preview（如 `backend/src/otakuneko_services/media_merge.py:25,41,59`），用户点评没有独立概念。
- 点评不会进入 Agent 投影：MCP `library_list` 输出不含 `notes`（`backend/src/otakuneko_backend/mcp/catalog.py:285-305`）。
- 可通过 Bangumi reviews 工具读外部评论，但不落库：`backend/src/otakuneko_backend/bangumi_agent_tools.py:545+`。
- 本地标题覆盖：`custom_title`（`backend/migrations/sqlite/0005_media_title_provenance.sql:3-4`），读取时 `COALESCE(li.custom_title, m.canonical_title)`（`backend/src/otakuneko_infrastructure/repositories.py:389-405`）。

### E1-5 观看进度与章节如何表示

- 记录级：`progress_records.payload_json` + `payload_version`（`0001:166-167`），`kind` 为 `episodic/completion/reading`（`progress_kinds` 表值，`0001:91-96`），`unit_kind` 区分 episode/volume/chapter；服务层 typed payload 校验见 `backend/src/otakuneko_services/progress.py:41-68,122-236`。
- 单元级：`progress_unit_states` 保存每个单元状态 `watched/read/played/skipped` 与 `position_json`（`0001:175-187`）；写入是全量替换（`backend/src/otakuneko_services/progress.py:405-407`）。
- 查询：`progress.get_progress` 同时返回 records、unit_states 与派生集数计数（`backend/src/otakuneko_services/progress.py:272-318`；MCP 投影 `backend/src/otakuneko_backend/mcp/catalog.py:308-350`）。
- 删除进度会删对应 unit states（`backend/src/otakuneko_services/progress.py:451-490`）。

### E1-6 本地编辑与 Bangumi 同步数据是否分离（source/mapping）

- 收藏 `source`：`local`（principal==owner 时，`backend/src/otakuneko_services/library.py:268`）、`agent`（否则，同处）、`import`（legacy importer，`backend/src/otakuneko_migration/legacy_import/importer.py:1000-1010`）、`merge`（人工确认合并，`backend/src/otakuneko_services/media_merge.py:1203-1213`）。
- 进度 `last_source`：允许 `local/import/agent/sync/merge`（`0001:169`；`backend/migrations/postgresql/0004_media_merge.sql:5-7`），代码只写 `local/agent`（`backend/src/otakuneko_services/progress.py:185`）、`import`（`importer.py:1032`）、`merge`（`backend/src/otakuneko_services/media_merge.py:1261-1296`）；**未发现把 `sync` 作为 `source/last_source` 值写入的代码**（`backend/src` 中 `sync` 只出现在 `sync.read/write/authorize` 权限 scope 与服务名：`backend/src/otakuneko_services/contracts.py:208-210`）。
- 远端映射：`media_external_refs`（`0002:21-32`）、`external_collection_items`（`0003:21-36`，含 `resolved_media_id/resolution_status`，仓储 `backend/src/otakuneko_infrastructure/account_sync_repository.py:130-187`）。
- 但同步服务已退役：`update_preferences/import_collection/plan_sync/apply_remote_changes/resolve_conflict/push_fields/query_operation` 全部 `ServiceError("unsupported/retired_operation")`（`backend/src/otakuneko_services/account_sync.py:655-674`），只保留绑定、远端快照创建/读取（L297/388/394/433-633）。故当前实际是"本地权威 + 远端只读快照"，不是双向同步。

### E1-7 删除收藏是否删除 Media 数据

**不删除 Media。** `remove` 直接 `DELETE FROM library_items ... AND revision=?`（`backend/src/otakuneko_services/library.py:514-552`，SQL L540-544），仅 `library_item_tags` 因 FK CASCADE 被删（`0001:153-158`）；`media_items` 无删除逻辑，`library_tags` 词条保留（`0001:143-152`）。
残留：该媒体已有的 `progress_records/progress_unit_states/consumption_activities` 不会清理（这些表只 FK `media_items`，不 FK `library_items`：`0001:163,178,227`）。之后重新添加收藏会看到旧进度；再次 `progress.put` 需要库成员校验（`backend/src/otakuneko_services/progress.py:167-168` 要求存在 `library_item`）。

### E1-8 本地个人状态是否可能受 Provider 更新影响

- 唯一的覆盖路径是 **merge 人工确认流程**：用户选择 `use_remote` 时，`_apply_item` 会用远端值 `create_library_item(source="merge")` 或 `update_library_item(status/rating/notes)`（保留 `custom_title`），并以 `source="merge"` 写进度；只有经 `merge_confirmation` 后的 commit 才执行。`backend/src/otakuneko_services/media_merge.py:1178-1240,1261-1296,1298-1345`。
- 无自动同步/自动 pull 覆盖：远端拉取只生成快照（`backend/src/otakuneko_services/account_sync.py:433-633`），`sync_conflicts`/`sync_operations` 仓储方法虽存在（`backend/src/otakuneko_infrastructure/account_sync_repository.py:256-350`），但无 Service 调用方（相关服务操作 retired，`account_sync.py:655-674`）。
- `media_items.lifecycle='merged'` 的目录合并只在详情读取时重定向到目标媒体（`backend/src/otakuneko_services/catalog.py:590-594`），未见 `library_items.media_id` 重指向代码（见第 8 节）。
- 结论：本地个人状态不会在无用户确认的情况下被 Provider 更新覆盖；但一旦用户确认 `use_remote`，旧本地值只留在 `merge_decisions`（若该字段属于本次 merge 字段集），不是通用历史。

## 3. E2 历史数据与可分析性（逐问 + 表清单）

### 3.1 表清单核查结果

全迁移 `CREATE TABLE` 清单（见审计原始 grep，sqlite 0001-0012 / pg 0001-0011）中，与"个人历史"相关的**存在**项：

| 表 | 性质 | 证据 |
| --- | --- | --- |
| `merge_decisions` | merge 提交的逐字段决策审计（old/new/baseline/revision/occurred_at） | `backend/migrations/sqlite/0004_media_merge.sql:211-231` |
| `merge_previews`/`merge_preview_fields` | merge 预览（30 分钟 TTL 的临时对照） | `0004:97-133`；`backend/src/otakuneko_services/media_merge.py:25` |
| `remote_snapshots`/`remote_snapshot_items` | 每次拉取的远端收藏快照（多份可存） | `0004:63-94` |
| `consumption_activities` | 通用消费活动日志（无 old/new，无 rating/status 字段） | `0001:223-238` |
| `calendar_entries` | 日历事件（计划/确认），非观看历史 | `0001:201-222` |
| `idempotency_records` | 写请求幂等回执（非审计日志） | `0001:239-256` |
| `sync_conflicts` | 字段级 local/remote/base 冲突（open/resolved），但服务退役 | `backend/migrations/sqlite/0003_account_sync.sql:52-68`；`account_sync.py:655-674` |
| `sync_baselines`/`sync_operations` | 同步基线与操作队列，服务退役 | `0003:38-51,70-87` |
| `external_collection_items` | 远端收藏镜像 | `0003:21-36` |
| `personal_sources`/`personal_evidence`/`personal_memories`/`personal_memory_versions` | 个人记忆 L1 + 版本 + 来源/证据（记忆域历史，非收藏历史） | `backend/migrations/sqlite/0008_personal_memory.sql:17-103` |
| `personal_source_event_progress`/`personal_source_event_cursors` | 事件幂等消费与游标（消费源仅 session） | `0009:1-44` |

**不存在**（全迁移 grep 无 CREATE TABLE，亦无代码写入）：`collection_events`、`rating_history`、`watch_status_history`、`personal_activity_events`、`audit_log`、业务 `outbox`、`library_item_versions`、`media_status_history`、`interest_signals`/`interest_evidence`。

关键区分：
- `consumption_activities` 是**行为流水**（用户显式 record），既不是收藏状态变更事件，也不在 `library.update/progress.put` 时自动产生；它没有 old/new 值（`0001:223-238`；写入仅 `backend/src/otakuneko_services/calendar.py:1066-1142`，HTTP `http_api.py:1119-1138`）。
- Personal `*_versions/evidence` 是**记忆/证据版本**，证明的是"记忆如何演变"，不是"评分/状态如何演变"；来源类型只有会话（`backend/src/otakuneko_personal/ingestion.py:50,71`）。
- `merge_decisions` 只在 merge commit 时写（`media_merge.py:1298-1345`），无任何读取 API（仅 `get_latest_merge_decision`，`media_merge_repository.py:276-281`）。
- `provider_profile_snapshots` 是账号资料快照（`0001:61-71`），与收藏历史无关。
- Harness Journal / session transcript 属 Harness 域运行记录，不是业务历史；本次只确认其不能作为业务历史证据来源（Personal ingestion 只接受 `conversation.message_committed`，`ingestion.py:50`）。

### E2-1 当前能否查询完整历史（评分 8 → 改 10）

**不能。**
- 收藏更新原地覆盖旧值：`backend/src/otakuneko_infrastructure/repositories.py:407-435`（`UPDATE library_items SET status=?,rating=?,notes=?,custom_title=?,revision=revision+1,updated_at=?`），`revision` 只用于并发控制（`library.py:476-493`），旧值不落盘。
- 示例：2025 年评 8、2026 年改 10 → 行内只剩 `rating=10`、`updated_at=2026...`；无 8、无两次时间、无操作者。
- 唯一可能的旁证：若某次改动正好由 merge 的 `use_remote` 产生，`merge_decisions` 会留下该字段一条决策（`field_name/choice/local_value/baseline/remote/occurred_at`，`0004:211-231`）。但那只是"一次"决策记录、覆盖字段集有限，且无法证明两次本地编辑；两次本地 `library.update` 完全无痕。故不能回答"两次及时间"。
- 另一类旁证是 `remote_snapshots/remote_snapshot_items`：每次显式拉取可保留一份远端收藏观察（`backend/src/otakuneko_services/account_sync.py:433-616`），多次快照理论上可对比远端状态变化；但只能按已知 `snapshot_id` 读取、无列举/按时间查询接口（`account_sync.py:618-633`），只能手动创建，且记录的是 Bangumi 侧而非本地评分历史。故也不能作为 Interest Engine 可查询的历史。

### E2-2 历史记录是否有稳定事件 ID

**没有业务事件 ID。** 不存在收藏/评分/状态变更事件行，故无 `event_id`。
存在但不同语义的 ID：`consumption_activities.activity_id`（`0001:224`）、`merge_decisions.decision_id`（`0004:212`）、`personal_evidence.evidence_id`（`0008:35-52`）、`personal_source_event_progress.event_id`（`0009:1-29`，会话事件）。均不可替代"收藏变更事件 ID"。

### E2-3 是否含发生时间/记录时间/来源

- 当前状态行只有 `created_at/updated_at`（`0001:137-138`）和最近一次写者 `source`（`0001:135`）；无每字段 `changed_at`、无"发生时间 vs 记录时间"区分、无操作者。
- 有发生时间的表：`merge_decisions.occurred_at`（`0004:228`）、`consumption_activities.occurred_at/source/created_at`（`0001:229,232,235`）、`calendar_entries.starts_at`（`0001:209`）、`sync_conflicts.created_at/resolved_at`（`0003:64-65`）、`personal_sources.occurred_at/observed_at/source_updated_at`（`0008:17-33`）。
- 结论：业务变更无来源/时间三元组；只有当前行的 `updated_at` 与 `source`（代表最后一次写入路径）。

### E2-4 同步重试是否可能重复生成事件（幂等键）

- **当前没有业务事件，因此不存在"重复生成事件"的现实现象**；但也没有为未来事件设计的去重键。
- 现有幂等只覆盖"写请求"：`idempotency_records`（`0001:239-256`）+ `begin_idempotent_write/finish_idempotent_write`（`library.py:256-260,468-472`；`progress.py:178-182`；`calendar.py:1096-1100`）；活动另有 `UNIQUE(tenant,owner,request_key)`（`0001:236`）与 `request_key_reused`（`calendar.py:1101-1103`）；merge 决策有 `UNIQUE(operation_id,snapshot_item_id,field_name)`（`0004:229`）。
- Personal 域的事件去重键是 `(tenant,subject_ref,owner_service,event_id)` + `subject_sequence`（`0009:1-29`），仅适用于 session 转录事件。
- 若未来引入业务事件：请求幂等 key 可作事件 `event_id` 来源，但"事件投递/消费"仍需独立幂等，当前无此设计。

### E2-5 是否支持 Interest Engine 按增量读取（游标/sequence/updated_at）

**不支持业务增量读取。**
- 收藏列表只有分页 cursor：`list_library_items` 按 `created_at DESC, library_item_id DESC` 排序，游标为 base64 `{created_at, library_item_id}`（`backend/src/otakuneko_infrastructure/repositories.py:499-547`；`backend/src/otakuneko_services/library.py:359-411`），不是"变更时间"游标。
- 无 `updated_at` 区间参数、无 `since`/`until`、无 `sequence`（`backend/src/harness_adapters/business/definitions.py:153-177`；`backend/src/otakuneko_backend/http_api.py:825-836`）。
- 活动查询必须给 `media_id` 且无分页/时间范围（`backend/src/otakuneko_services/calendar.py:1144-1157`；`backend/src/otakuneko_infrastructure/repositories.py:1080-1092`）。
- Personal 侧有增量游标但只面向会话事件（`0009:31-44`；`backend/src/otakuneko_personal/ingestion.py:214-249`）。`personal_learning_settings` 等增量/ dreaming 配置表存在但无代码引用（`backend/migrations/sqlite/0011_personal_learning_tasks.sql:3-18`）。

### E2-6 历史事件能否作为可追溯兴趣证据（关联 media_id/评分/状态）

- **不能成立为已实现链路。**
- `merge_decisions` 含 `media_id`、字段名、choice、revision、`occurred_at`，具备"某次合并把评分从 X 改为 Y"的局部证据形态（`0004:211-231`），但：仅 merge 路径产生；无查询 API；无证据注册（不能进 `personal_evidence`）。
- `consumption_activities` 含 `media_id/occurred_at`，可作"某时看了某媒体"的行为旁证，但不携带评分/收藏状态值，也没有与评价行为关联（`0001:223-238`）。
- `personal_evidence` 只能引用会话来源（`source_kind` 由 Personal ingestion 构造，`ingestion.py:50,62-77`）；业务事件被显式拒绝（`ingestion.py:80`；测试 `backend/tests/backend/integration/test_evidence_ingestion.py:385-402`）。docs v2 中"业务状态 SourceRef"只是设计（`docs/contracts/personal-memory-learning-v2.md:22-31,61`）。
- 结论：只能"直接 SQL 读取旁证供模型分析"，不能作为可追溯、可审计、可失效管理的兴趣证据。

## 4. F1–F10 Personal Agent / Interest Engine 数据接入（逐问）

**前置事实**：实际 Personal Agent 组合为 `backend/src/otakuneko_backend/browser_agent.py`，默认能力集只有 `session.conversation.search / bangumi.api / bangumi.reviews / host.clock.now / host.user_timezone.get / ask_user`（L81-90），系统指令仅描述这些工具（L103-125）；业务只读工具仅在 `mcp_internal_url` 与 `mcp_internal_secret` 均配置时追加（L146-148,166-178,291-302）；`AgentRuntime` 构造未传 `memory_reader`，context `source_allowlist={"session"}`（L338-342,362-375）。

**F1 用户画像从哪里读数据？**
现状：画像相关数据在 Personal 域（`personal_memories/personal_sources/personal_evidence`，`backend/migrations/sqlite/0008_personal_memory.sql:17-103`），经 `PersonalRetrievalService`（`backend/src/otakuneko_personal/retrieval.py:239-355`）与 L0 内存投影（`backend/src/otakuneko_personal/projection.py:52-106`）读取；MCP 只读工具 `personal_memory_search/expand`（`backend/src/otakuneko_backend/mcp/personal_memory.py:56-86`）。**不读 Personal Library**：Personal 域源码无 library/media 业务引用；browser Agent 也未接 `memory_reader`（`browser_agent.py:362-375`）。

**F2 是否可直接读 Personal Library？**
数据层可以，接口层条件受限：MCP 只读工具 `otakuneko.library_list`（`backend/src/harness_adapters/business/definitions.py:153-177`；`backend/src/otakuneko_backend/mcp/tools.py:100-119`）与 HTTP `GET /api/v2/library/items`（handler `http_api.py:825-836`，路由 `http_api.py:1342`）；但前者依赖部署配置装配，后者不是 Agent 工具；Personal 域无对应 Port（`backend/src/otakuneko_personal/ports.py` 无业务库接口）。

**F3 是否必须调 Bangumi API 才能分析收藏？**
- 分析"当前本地收藏状态"：不需要（若六工具已装配，`library_list` 即本地 SQL）。
- 分析"Bangumi 侧最新收藏/评价/评论"或"本地未导入的收藏"：需要（`backend/src/otakuneko_backend/bangumi_agent_tools.py:390-405` 的 `get_user_collections` 等端点）。
- 分析"历史变化"：Bangumi API 也未必提供（其 `updated_at` 是评价更新时间，docs 明确不能当兴趣形成时间：`docs/contracts/personal-memory-learning-v2.md:55`）；本地无历史，网络取回也不落库（工具为只读、不写本地）。

**F4 是否能批量查询评分/收藏状态/标签？**
部分：`library_list` 返回 rating/status/tags（最多 20 个标签，`backend/src/otakuneko_backend/mcp/catalog.py:285-305`），但每页上限 20（`definitions.py:169`），仅按 status/query 过滤，**无 tag 过滤**；HTTP 有 tag/media_type 过滤且 limit 默认 50（`http_api.py:825-836`），但非 Agent 工具；进度只能逐媒体 `progress_get`（`definitions.py:178-189`），无批量评分/进度接口；MCP 结果还受 `MAX_TOOL_ITEMS` 截断（`mcp/catalog.py:285-350`）。

**F5 是否支持按时间范围查询个人行为？**
不支持。收藏/进度/活动接口均无 `since/until`（见 E2-5）；`created_at` 仅用于排序与分页游标；`consumption_activities` 的查询入口要求 `media_id`（`calendar.py:1144-1157`），无法"列出某时间范围的全部行为"。

**F6 能否获取评分及收藏状态历史变化？**
不能（E2-1/E2-2）。`library_items` 只有当前值（`0001:132-133`），更新原地覆盖（`repositories.py:407-435`）；`merge_decisions` 只覆盖 merge 路径且无读取 API。

**F7 是否有结构化兴趣分析查询接口？**
没有。Interest Engine 无源码模块（全库 grep 仅 docs 与 `interest_hypothesis` 记忆类型）；`interest_hypothesis` 只能作为记忆创建/更新（置信度五级 + `evidence_set_version`，`backend/src/otakuneko_personal/types.py:113-125`；`backend/src/otakuneko_personal/service.py:190-239`；校验 `backend/src/otakuneko_personal/memory.py:82-110`），没有"按兴趣/标签/时间聚合分析"的查询或任务接口。个人学习任务表（0011）无代码引用（`0011:3-18`）。

**F8 是否支持增量分析而非全量扫描？**
不支持。业务侧无变更流/游标（E2-5）；Personal 侧增量配置与任务表未接线（`0011:3-18`，src 无引用）；`personal_source_event_progress/cursors` 只服务会话事件（`0009`）；`personal_evidence_progress` 表存在但无写方（`0011:64+`）。

**F9 能否通过 Media ID 关联公共媒体元数据？**
可以：`library_list` 返回 `media_id` + `media_title/media_type/entity_kind/custom_title`（`mcp/catalog.py:285-305`），并可调 `media_get_detail/media_search`（`definitions.py:86-152`）；本地 SQL 可用 `media_items/media_titles/media_external_refs` JOIN（`0002:4-32`）。这是当前最完整的一环。

**F10 是否有可信业务事件触发后台画像更新？**
没有。业务写路径不发布事件（`library.py`/`progress.py`/`calendar.py` 只写业务表 + `idempotency_records`）；无业务 outbox；merge 提交也不入队（`media_merge.py` 只写 merge 表）。Personal ingestion 只接受 `conversation.message_committed`（`ingestion.py:50,62-77`），`EvidenceIngestionService` 在 `backend/src` 无实例化调用方（仅类定义 `ingestion.py:200`）；`personal_memory_proposal_bundle` 仅在测试中使用（`backend/tests/harness/contracts/test_native_tool_bundles.py:55`），无生产装配。

**目标流程评估**：

| 步骤 | 当前能力 | 状态 |
| --- | --- | --- |
| Personal Library → 个人数据查询接口 | `library_list`（只读，条件装配，分页≤20，无历史/时间范围） | 部分实现 |
| 个人数据查询接口 → Interest Evidence | 无业务 SourceRef/事件入口；`personal_evidence` 仅会话 | 未实现 |
| Interest Evidence → Personal Agent / Interest Engine | 无 Interest Engine 模块；browser Agent 无 personal 工具、无 memory_reader | 未实现 |
| → Memory / Profile | Personal 记忆服务可写 L1/L0 投影，但无业务证据输入、无后台任务触发 | 部分实现 |

## 5. 场景 E：Personal Agent 分析"最近两年收藏"

**目标流程**：查询个人收藏及历史 → 获取关联 Media Metadata → 构建分析输入。

### 5.1 逐步骤追踪

1. **查询最近两年收藏**
   - 受支持工具路径（仅当企业部署配置了 MCP internal URL/secret）：`otakuneko.library_list`，参数只有 `status/query/limit(≤20)/after`（`backend/src/harness_adapters/business/definitions.py:153-177`；`backend/src/otakuneko_backend/mcp/tools.py:100-119`），**无时间范围**，只能分页全量后自行按 `created_at` 截断；20 条/页导致调用次数 = 收藏数/20。
   - HTTP 路径：`GET /api/v2/library/items`（status/tag/media_type/query/limit 默认 50/after，handler `backend/src/otakuneko_backend/http_api.py:825-836`，路由 `http_api.py:1342`），仍无时间范围，且 Agent 未获此能力。
   - 数据层 SQL（本审计未执行）：可对 `library_items.created_at` 过滤 + JOIN `media_items/media_titles`，但 `created_at` 不等于"收藏时间"——`source='import'` 时沿用 legacy `updated_at`（`backend/src/otakuneko_migration/legacy_import/importer.py:1009,1033`），`local` 时为本地插入时间。故"两年"口径只能是近似。
2. **获取关联 Media Metadata**
   - 工具：`media_get_detail(media_id)`（`definitions.py:120-128`），可配合 `media_search`；MCP 投影已带 title/media_type/entity_kind（`mcp/catalog.py:285-305`）。
   - SQL：`JOIN media_items m ON m.media_id=li.media_id`（`backend/src/otakuneko_infrastructure/catalog_repository.py:114` 可印证 `canonical_title/release_year/lifecycle` 等列）、`media_titles`（`0002:4-18`）、`media_external_refs`（`0002:21-32`）。
3. **构建分析输入**
   - 可获得：media_id、status、rating、tags（≤20）、created_at/updated_at、title/type。
   - 缺失：用户点评 `notes`（MCP 投影不含，`mcp/catalog.py:285-305`）、评分/状态变化时间线、追番/完成行为时间线、批量进度（只能逐媒体 `progress_get`，`definitions.py:178-189`）。

### 5.2 可行性结论

- **仅靠本地 SQL 数据层**：可以构建"当前收藏快照 + 公共元数据"的分析输入（rating/status/tags/notes/release_year 均可 JOIN；notes 只能直连 SQL 读取），但"最近两年"只能用 `library_items.created_at` 近似，且无法区分"何时收藏/何时评分/状态如何变化"。→ **能完成快照式分析，不能完成两年行为历史分析**。
- **通过受支持 API/工具**：只能分页拉快照（且 Agent 默认未装配本地工具；已装配时 library_list 无 tag/时间过滤、无 notes、进度逐条），场景 E 需要 O(N) 工具调用，且 quality 受限。→ **部分可行、成本高、证据弱**。
- **通过 Bangumi API**：可取远端当前收藏（`backend/src/otakuneko_backend/bangumi_agent_tools.py:390-405`），但需网络/用户名、数据非本地权威、不提供本地历史、不落库。→ **不能替代本地历史**。

### 5.3 可用 SQL / 工具路径（存在性说明，未执行）

- **数据层 SQL（若直接只读访问 SQLite/PG；本审计未运行）**：

```sql
-- 当前收藏快照（"最近两年"为近似：created_at 语义见 5.1）
SELECT li.library_item_id, li.media_id, li.status, li.rating, li.notes,
       li.created_at, li.updated_at, li.source,
       COALESCE(li.custom_title, m.canonical_title) AS display_title,
       m.release_year
FROM library_items li
JOIN media_items m ON m.media_id = li.media_id
WHERE li.tenant_id = ? AND li.owner_id = ?
  AND li.created_at >= ?
ORDER BY li.created_at DESC;

-- 标签（分析兴趣主题）
SELECT li.media_id, t.normalized_name
FROM library_items li
JOIN library_item_tags lit ON lit.library_item_id = li.library_item_id
JOIN library_tags t ON t.tag_id = lit.tag_id
WHERE li.tenant_id = ? AND li.owner_id = ?;
```

  注意：SQL 直连可读到 `notes`，但没有任何受支持 API 暴露它；且没有可 JOIN 的历史表。
- **工具路径（需部署配置才装配）**：`otakuneko.library_list(status, limit≤20, after)` → 对每项 `otakuneko.media_get_detail(media_id)` → 可选 `otakuneko.progress_get(media_id)`；再结合 `session.conversation.search`（会话）与 `bangumi.api`（外部）。**不存在**"按时间范围/按标签/批量/历史"工具。

## 6. 关键缺陷候选（影响 Interest Engine）

### P0

- **P0-1 无业务变更历史，Interest Engine 无法获得评分/状态/进度的变化事实。**
  证据：`library_items` 单行覆盖（`0001:127-141`；`repositories.py:407-435`），无 `rating_history`/`status_history` 表（E2 表清单）；`progress_records` 也只有当前 payload+revision（`0001:159-174`）。
  影响：只能做"当前偏好快照"；"2025 年评分 8 → 2026 年 10"、"兴趣演化"、"追番节奏变化"等核心长期画像不可做。
- **P0-2 无业务事件发布 / outbox / 可信触发，后台画像无法由收藏变化驱动。**
  证据：业务服务不产生事件（`library.py:218-300,413-512`；`progress.py:122-236` 只写业务表与幂等回执）；无业务 outbox 表（E2）；Personal ingestion 仅会话事件（`ingestion.py:50,62-77,80`）；`EvidenceIngestionService` 生产无调用方（`ingestion.py:200`）。
  影响：F10 不可实现；Memory/Interest 只能被动等用户发消息或显式调用。
- **P0-3 业务收藏与 Personal 证据域之间无 SourceRef 桥接。**
  证据：`personal_evidence` 由会话来源构造（`ingestion.py:62-77`）；docs 的"业务状态 SourceRef"仅为意图（`docs/contracts/personal-memory-learning-v2.md:22-31,61`）；无 library→personal 的适配器（Personal 域无业务引用）。
  影响：即使做了历史，也无法登记为可追溯证据；反之现有 Memory 也无法引用"我收藏了 X 并打了 9 分"。

### P1

- **P1-1 本地评分/状态可被 merge 覆盖，覆盖前的旧值只有 merge_decisions 局部记录，且无查询接口。**
  证据：`media_merge.py:1178-1240`（update status/rating/notes）、`1298-1345`（写 decisions）、`media_merge_repository.py:276-281`（仅取 latest）；无 HTTP/MCP 读取（路由表 `http_api.py:1326-1395`：library L1342-1345、activities L1371-1372、merge L1382-1392、operations L1393-1394，无 merge_decisions 查询）。
  影响：用户本地评价可能被远端覆盖后无法追溯；与 P0-1 叠加导致证据链断裂。
- **P1-2 Agent 本地数据接口能力过弱。**
  证据：`library_list` 无 tag/media_type/时间/评分过滤、limit≤20（`definitions.py:153-177`）；`progress_get` 单媒体（`definitions.py:178-189`）；MCP 投影不含 notes（`mcp/catalog.py:285-305`）；活动查询单媒体且无分页（`calendar.py:1144-1157`；`repositories.py:1080-1092`）。
  影响：场景 E 需 O(N) 调用、缺点评证据、无法做标签/时间切片分析。
- **P1-3 Personal Agent 装配缺口。**
  证据：`AgentRuntime` 无 `memory_reader`、`source_allowlist={"session"}`（`browser_agent.py:338-342,362-375`）；默认能力集无 personal/business 工具（L81-90）；proposal bundle 仅测试使用（`harness_adapters/personal_memory.py:188-197`；`backend/tests/harness/contracts/test_native_tool_bundles.py:55`）；L0 投影无持久表（`projection.py:52-106`）。
  影响：Memory/Interest 设计存在但无消费方/写入方；每次分析重建 L0，规模大时成本不可控。

### P2

- **P2-1 设计-实现漂移易被误判为已实现**：`sync_conflicts/sync_operations/external_collection_items` 仓储存在（`account_sync_repository.py:130-350`）但同步服务 retired（`account_sync.py:655-674`）；0011 learning 表无代码引用（`0011:3-18`）；0012 仅注释（`0012:1-2`）。
- **P2-2 删除收藏留下孤儿个人数据**：`remove` 只删 library 行（`library.py:540-544`），进度/活动行保留（`0001:163,178,227` 仅 FK media）。按"当前收藏"分析时必须显式 JOIN 过滤，否则统计口径错。
- **P2-3 `created_at` 语义不一致**：import 沿用 legacy `updated_at`（`importer.py:1009,1033`），local 为写入时间；"最近两年"筛选口径不一致。
- **P2-4 merge_decisions 保留策略与可查询性**：只有 `get_latest_merge_decision`（`media_merge_repository.py:276-281`），无时间范围/全量查询；无清理任务证据。作为唯一"历史旁证"仍不可用。
- **P2-5 `sync` 枚举为死值**：`last_source` 允许 `sync`（`0001:169`；pg `0004:5-7`），但无代码把 `sync` 写入 `source/last_source`（`backend/src` 中该词仅见权限 scope 与服务名，`contracts.py:208-210`），易误导"已支持同步"。

## 7. 可复用能力

1. **当前状态模型干净**：单行 + `revision` 乐观锁 + `UNIQUE(tenant,owner,media)`（`0001:127-141`），可作为"个人状态快照"权威源，未来历史表可基于 `revision`/`updated_at` 派生。
2. **写请求幂等机制**：`idempotency_records`（`0001:239-256`）+ `begin/finish_idempotent_write` 已覆盖 library/progress/activity（`library.py:256-260,468-472`；`progress.py:178-182`；`calendar.py:1096-1100`），可复用于未来业务事件的 `event_id`/去重设计（但事件投递需新增）。
3. **`merge_decisions` 字段级审计结构**（field_name/old/new/baseline/revision/occurred_at，`0004:211-231`）可扩展为通用"个人状态变更历史"表的模板；当前只缺写入点覆盖与查询接口。
4. **Personal 域完整契约与实现**：source/evidence/memory/version/receipt/ingestion cursor/L0 投影/有界检索/权限复核（`0008`、`0009`；`backend/src/otakuneko_personal/*`、`backend/src/otakuneko_personal_infrastructure/*`；测试 `backend/tests/backend/contracts/test_personal_repository.py` 等）——可作为"业务事件 → 证据 → 记忆"接入端的现成基座。
5. **MCP 只读工具 + 能力/权限装配**：`definitions.py` 的能力定义与 `mcp/tools.py` 注册方式，便于低风险扩展 library 查询能力（加时间范围、批量、聚合）而无需改动业务写路径。
6. **merge preview/selection/confirmation 范式**：不可变预览 + 用户确认（`0004:97-193`；`media_merge.py:249+`）可作为"远端数据人工确认/导入"模板。
7. **测试基线**：`backend/tests/backend/contracts/test_library_progress.py`（8）、`integration/test_http_media.py`（14）、`test_personal_*` 等覆盖当前行为；任何历史实现都会需要新增契约测试（现有测试不覆盖历史）。

## 8. 无法确认 / 需运行验证事项

1. **`media_items.lifecycle='merged'` 与 `library_items` 的指向关系**：只看到详情读取重定向（`backend/src/otakuneko_services/catalog.py:590-594`）与 `merged_into_media_id` 读取（`backend/src/otakuneko_infrastructure/catalog_repository.py:32-33`），未找到 `library_items.media_id` 重指向代码；需运行/排查迁移作业确认是否存在级联重映射。
2. **是否存在其他直接 SQL 消费者**：本审计仅覆盖 `backend/src`；frontend/运维脚本/外部服务是否直连业务库绕过 API 未审计。
3. **实际部署是否配置 MCP internal URL/secret**：决定 browser Agent 是否具备 `library_list/progress_get` 等六个业务只读工具（`browser_agent.py:146-148,291-302`）；本仓库无部署配置证据。
4. **Harness Journal / session transcript 的 schema 与保留策略**：未审计 Journal 域；但可确认 Personal ingestion 只接会话事件、browser Agent 无 memory 上下文，**不能据此认定业务历史已实现**。
5. **测试未运行**：本笔记的所有测试相关结论来自测试源码阅读；实际通过/失败需按 `backend/` uv 环境运行验证（AGENTS.md 门禁）。
6. **0011/0012 迁移状态**：0012 为空文件但会在所有新库创建 `schema_migrations` 记录（`backend/src/otakuneko_infrastructure/repository_sets.py:58-80`）；未来 P7 若修改该文件会触发 checksum 校验（同文件 L62-68），发布策略需确认。
7. **Personal L0 是否应持久化**：当前只在内存重建（`projection.py:52-106`）；是否为性能需持久化属设计决策，未在源码中体现。
8. **`sync_conflicts` 等未接线表的数据是否存在于生产库**：仓储方法存在但无 Service 调用方（`account_sync.py:655-674`），生产数据状态需运行核对。
