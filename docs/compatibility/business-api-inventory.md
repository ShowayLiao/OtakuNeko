# 旧后端 API 行为清盘与重建处置（Batch11-A）

日期：2026-10-30（旧代码观察仍以 2026-10-29 审计为准）。参考对象：OtakuNeko worktree `<LEGACY_WORKSPACE>`，分支 `feature-harness`，commit **`bc1cb8546873e1b59bc9cec118cd04b85e6de92d`**。审计只读读取 `backend/app` 与 `frontend/src`，未启动旧应用、未读取/写入旧数据库、未使用 `.env`、未调用真实 Provider。当前已知旧库仍视为测试数据，不打开、不迁移、不修改、不删除。另有 ADR-0009 定义的独立一次性 importer，只对另行指定并验证的真实快照开放；本清单记录的是旧行为观察，不是新 API 兼容承诺。

处置分类：

| 标记 | 含义 |
|---|---|
| **REBUILD** | 由新 Service 按 [service-contracts](service-contracts.md) 重建行为，入口在 Batch11-E/12 |
| **ADAPT** | 旧行为不进入 Domain；新前端可组合现有 Service 实现等价用户目标，不保证旧路径/DTO/状态码 |
| **DEFER** | 有需求但目前无消费者或不在 Batch11 范围，保持未实现 |
| **REJECT** | 不复刻该行为（安全缺陷、错误语义、无官方依据或与新模型冲突） |
| **HARNESS** | 属于 Harness/Agent 运行、观测或外部胶水，不是业务 Service |

## 1. 结论摘要

1. **旧接口不能直接作为新 API 契约**：旧实现存在 commit 后报错、`response_model` 误配、`total=页长`、全局 subject 无权限写、全量覆盖清空字段、无 FK 孤儿、幂等记录写入 Agent 表等缺陷。新系统按 ADR-0005–0010 与 service-contracts 重写，不复制；Batch14 修改前端调用，不在后端复制旧 wire contract。
2. **旧认证整体废弃**：`POST /auth/login` 仅凭用户名注册/登录，无密码校验，且登录会用 `None` 覆盖未提交资料；不得复刻。新 Local Single User/Remote 认证方案已由 ADR-0008 固定，Batch14 前端直接接新认证 API。
3. **旧 Schedule 混合了来源播出与用户安排**：Model 注释称 `day_of_week/start_time` 为来源播出星期/时间（1–7），旧 Schema 却约定 0–6；前端按 Monday=0 处理 `watch_day`。`watch_time` 是用户观看时段；`watch_type` 代码为 1=MEAL、2=LEISURE、3=LONG_GRASS、4=NEW，CalendarService 对不同值生成不同提醒形态。不能把所有行概括成普通周计划；新模型拆为 SourceAiring/Release、UserMediaPlan、CalendarEvent、ConsumptionActivity 和 ProgressRecord，不确定行进 quarantine。
4. **幂等边界仍需保留**：新业务幂等使用独立 `idempotency_records`，并绑定 actor/subject/delegation。旧前端没有 `Idempotency-Key` 是旧实现观察；Batch14 新 UI 必须按新 API 为所有写入提供 key，不再由兼容层代造。
5. **统计与计数**：旧 `sync_count/import_count` 是 subject+collection 之和，非收藏条数；`total` 是当前页长度。新 UI 只展示新 Service 可准确计算的计数；不保留旧虚假字段语义。
6. **旧前端数据投影只作迁移输入**：旧嵌套返回、尾斜杠、`detail` 错误体、localStorage bearer 与旧 SSE 命名不是新契约。Batch14 改前端请求与 UI 数据模型，不提供长期 Legacy API Adapter。
7. **旧数据来源区分**：当前已知旧库仍不导入；若 Owner 另行指定真实生产快照，Batch11-F 使用一次性 importer。旧登录 token、会话、Thread/Run 不迁移；用户业务行只在能核实 owner/身份映射后导入，不能确认的隔离。

## 2. 端点清盘

前缀：`/api`+`/v1`（`backend/app/api/__init__.py:8`、`backend/app/api/v1/__init__.py:17`、`backend/app/main.py:172`）。

### 2.1 Collections（9）

| 旧端点 | 旧行为/权限要点 | 处置 | 新归属/说明 |
|---|---|---|---|
| `GET /api/v1/collections`（+`/`） | JWT；仅当前用户；`subject_type/status/keyword/limit/offset/sort_by`；join subject；`total=len(page)`；`private` 不过滤但只返回本人 | REBUILD | 新前端调用 `MediaLibraryService.list_items`；使用稳定 cursor 与新 DTO，不投影旧嵌套结构 |
| `POST /api/v1/collections/` | JWT + `Idempotency-Key`（1–128）；`sid` 是旧 Subject 内部 PK；upsert by `(user,source,source_id)`；body `user_id` 被替换为 trusted；**commit 后读回失败返回 400 但已写入** | REBUILD | 新 UI 使用 `add_item(media_id)`；重复返回 conflict；不保留旧 sid/source upsert wire contract |
| `GET /api/v1/collections/{source}/{source_id}` | JWT；路由 `response_model=CollectionRead` 但服务返回 Unified → 存在记录时疑似恒定 500；无直接测试 | REBUILD | 新 UI 使用 Library item ID 或内部 `media_id`；Catalog 外部 identity lookup 是独立新路由，不保留旧路径 |
| `PUT /api/v1/collections/{source}/{source_id}` | JWT + key；只更新显式字段；不存在 404；读回 subject 失败 500（已 commit） | REBUILD | 新 UI 以新 Library item ID 调 `update_item(expected_revision)`；不解析旧 URL |
| `DELETE /api/v1/collections/{source}/{source_id}` | JWT + key；只删 collection；cache 失败仍 200 | REBUILD | `remove_item`；不删媒体/进度 |
| `POST /api/v1/collections/batch` | JWT + key；≤100；不检查 subject；返回 success_count=请求条数；孤儿收藏 | ADAPT | 旧批量端点下线；新 UI 逐项调用受限 Service 写入，复用各自幂等键；不新增无消费者的通用批量 Service |
| `POST /api/v1/collections/sync/bgm` | JWT + key；按当前用户 `bangumi_name`/username 读公开收藏并 upsert subject+collection；分页 + 0.5s sleep；无 429 处理；计数翻倍 | REBUILD（D） | `AccountSyncService` 需**用户显式 Provider Connection 授权**；不按用户名静默导入；新 UI 使用专用绑定/导入流程，不保留旧端点 |
| `POST /api/v1/collections/upload/douban` | JWT + key；浏览器上传 JSON；source=douban；无官方 API | DEFER/REJECT | 豆瓣不列首批、默认禁用；不建立自动抓取/导入路径；如未来支持只做用户提供数据的受控导入 |
| `POST /api/v1/collections/sync/manual` | JWT + key；手工 JSON 按 Bangumi 形状导入 | DEFER | 新系统用本地媒体/候选确认；不新增无消费者导入 |

### 2.2 Subjects / Catalog（6）

| 旧端点 | 旧行为/权限要点 | 处置 | 新归属/说明 |
|---|---|---|---|
| `GET /api/v1/subjects/` | JWT；local+remote 合并；`q/type/limit/offset`；非法 type→500；remote 失败降级空；`total=len(merged)`；缓存 key 实际不命中 | REBUILD | 新 UI 调 `MediaCatalogService.search`；使用新 media type/filter/cursor，旧 offset 投影不保留 |
| `GET /api/v1/subjects/{subject_id}` | JWT；`subject_id` 是 **DB 自增 PK**，按 `source`+`source_id=str(id)` 查；不远程同步；404 覆盖 | REBUILD | 新 UI 使用 opaque 内部 `media_id`；需打开来源页面时单独使用 provider external reference，不复用旧 subject ID |
| `PUT /api/v1/subjects/{subject_id}` | JWT；**任何登录用户可改全局 subject**；body 强制 source/source_id；可写 `last_sync/air_time/air_weekday` | REJECT | 公共 Catalog 只由受控刷新/维护任务写（`catalog.maintain`）；不提供用户级全局写 HTTP |
| `POST /api/v1/subjects/` | JWT；任何用户可 upsert 全局 subject；`model_dump()` 全量覆盖，**未提供字段清空 air_time 等** | REJECT | 同上；本地用户内容走私有 local media，不写公共实体 |
| `DELETE /api/v1/subjects/{subject_id}` | JWT；任何用户可删全局 subject；不级联 collection，产生孤儿 | REJECT | 公共实体不物理删除；生命周期标记；不提供用户级删除 |
| `POST /api/v1/subjects/{id}/sync` | JWT；下载 bangumi-data，更新 `air_time/air_weekday/last_sync`；parse 失败仍 200 | ADAPT | 来源播出由 Catalog/Provider 刷新；若新产品保留用户触发刷新按钮，直接调用受 `catalog.maintain` 约束的新路由，不保留旧 endpoint |

### 2.3 Bangumi / Dashboard（4）

| 旧端点 | 旧行为/权限要点 | 处置 | 新归属/说明 |
|---|---|---|---|
| `GET /api/v1/bangumi/user/{username}` | 无认证；代理 Bangumi 用户信息；异常 500 含 `str(e)` | DEFER | 登录预填是旧认证流程的一部分；Batch14 认证方案确定后再定是否经 Provider 查询 |
| `GET /api/v1/bangumi/calendar` | 无认证；API+网页 fallback；7 天；缓存 1 天；前端当前未使用 | DEFER | 新目录用 `broadcast_slots`；不提供网页抓取路径 |
| `GET /api/v1/dashboard/stats` | JWT；inner join subject；按 Subject.type 统计；10 分钟 per-user cache | ADAPT | 不保留旧统计端点；新 UI 仅用已定义 Service 查询结果计算需要的摘要，或删去无消费者面板 |
| `GET /api/v1/dashboard/collection-statistics` | JWT；outer join；status/genre 统计；前端未消费 | DEFER | 无消费者；如未来需要，用 Library/Catalog 聚合，不进入 Batch11 |

### 2.4 Schedules / Calendar（9）

| 旧端点 | 旧行为/权限要点 | 处置 | 新归属/说明 |
|---|---|---|---|
| `GET /api/v1/schedules/` | JWT；`UnifiedScheduleList`；order by day,start；无分页；subject 缺失/空名过滤 | REBUILD | 新 UI 分别读取 SourceAiring/Release、MediaPlans 和 CalendarEvents；不合并旧 `{schedule,subject,collection}` 投影 |
| `GET /api/v1/schedules/by-day/{day}` | JWT；day 0–6；返回 ScheduleRead 列表 | REBUILD | 新 Calendar 查询使用明确时区与时间范围；旧整数星期 API 下线 |
| `POST /api/v1/schedules/` | JWT + key；body `user_id` 必填但忽略；查重键是 `(user,day,start)`，唯一约束却是 `(user,source,source_id)`；同槽位静默返回已有记录 | REBUILD | `create_entry` 用户事件/每周重复；重复语义冲突返回明确错误 |
| `PUT /api/v1/schedules/{id}` | JWT + key；exclude_none，显式 null 不能清空可选字段 | REBUILD | `update_entry` 显式 patch 语义 + revision |
| `DELETE /api/v1/schedules/all` | JWT + key；删除当前用户全部 schedule；message 固定 | ADAPT | 旧全删端点下线；新 UI 逐项取消/删除并提供确认，不提供隐式批量清空 |
| `DELETE /api/v1/schedules/{id}` | JWT + key；他人/不存在 404 | REBUILD | `cancel_entry`/删除（新契约以 cancel 为主） |
| `POST /api/v1/schedules/upsert` | JWT + key；按 `(user,source,source_id)` upsert；id 不是选择器 | ADAPT | 新 UI 分别 create/update MediaPlan 或 CalendarEvent；不解析旧 upsert payload |
| `POST /api/v1/schedules/bulk-upsert` | JWT + key；无 100 条上限；返回全部 schedules；重复行为依赖方言 | ADAPT | 旧无界批写端点下线；新 UI 有界逐条提交，复用 per-item revision/idempotency |
| `POST /api/v1/schedules/sync-bangumi` | JWT + key；**不写 schedules**，只全局 upsert subjects + 刷新 `anime_broadcast_metadata`；返回 UnifiedList，subject.id=0 | REJECT（旧语义） | 来源播出刷新归 Catalog 维护；用户计划/日历不被隐式修改；旧 endpoint 与投影均下线 |

### 2.5 Users / Auth（6）

| 旧端点 | 旧行为/权限要点 | 处置 | 新归属/说明 |
|---|---|---|---|
| `POST /api/v1/auth/login` | 无认证；**用户名即登录**，无密码；不存在则创建；7 天 HS256 JWT；未提交资料被置 NULL | **REJECT** | 不复刻；新 Local Single User/Remote Auth 由 ADR-0008 固定并由 Batch14 前端直接接入；旧 endpoint 下线 |
| `GET /api/v1/users/me` | JWT；返回当前用户；401 清 token | REBUILD | 新 UI 使用 `/api/v1/me` + Session cookie；不保留旧 Bearer projection |
| `PUT /api/v1/users/me` | JWT；部分更新；改名冲突 500；前端未调用 | DEFER | 用户资料更新不在 Batch11；如需要再设计 |
| `DELETE /api/v1/users/me` | JWT；只删 users 行；无级联 | DEFER/REJECT | 不做隐式级联删除；用户停用/删除需独立设计 |
| `GET /api/v1/users/username/{username}` | **无认证**；公开读任意用户资料；404 `{detail:"用户不存在"}` | DEFER | 新系统无公开用户目录；不接受用户名枚举，Remote 登录由可信 IdP callback 完成 |
| `GET /api/v1/users/check-user?username=` | 无认证；exists/avatar | DEFER/REJECT | 用户枚举；不进入新 API |

### 2.6 Memory / RSS / Proactive / Trace（19）

| 旧端点组 | 旧行为/权限要点 | 处置 | 新归属/说明 |
|---|---|---|---|
| `DELETE /api/v1/memory?kind=` | JWT；按 user 删除记忆；无读写 REST、无用户开关 | HARNESS（Batch13） | Memory 生命周期归独立 Memory Service；Batch13 认证后实现，不属 Batch11 |
| `/api/v1/rss/*`（7） | JWT + qB ACL；全局共享 qB feeds/rules，无 per-user 隔离；写幂等 key 在 body；外部胶水 | DEFER | 多媒体 Backend 不含 qB 集成；不迁移；如未来需要单独能力包与 ACL |
| `/api/v1/proactive/*`（8） | JWT；任务定义/运行；创建不校验 task_type、不幂等；`confirm_side_effects` 不落库；删除他人 204 | HARNESS | Agent 调度/执行属 Harness 线；不在业务 Service |
| `/api/v1/trace/*`（2） | JWT；按 token user 过滤；cursor keyset；`total` 仅页长 | HARNESS | 观测属 Harness；业务不实现 Trace |
| `/api/v1/models/check` | 前端不带 Authorization，后端要求 JWT 且 provider 白名单不符 | HARNESS/DEFER | Provider 连接检查属模型适配/Host；旧前端功能视为已知破损，不列为业务兼容要求 |

## 3. 一次性导入候选映射与旧 DTO 语义

| 旧字段 | 新模型 | 说明 |
|---|---|---|
| `collection.(user_id, source, source_id)` | `library_items(tenant_id, owner_id, media_id)` | source_id 先按 `provider+entity_type+external_id` 解析为内部 media_id；解析失败不创建收藏 |
| `collection.type` 1–5 | Library status：1→`planned`、2→`completed`、3→`in_progress`、4→`on_hold`、5→`dropped` | 仅供一次性 importer 的候选映射；需按源版本核验，不做运行时双向转换 |
| `collection.rate` 0–10 | `library_items.rating` 0–10 / NULL | 尺度一致；NULL 未评分 |
| `collection.comment` | `library_items.notes` | 上限从 500 提升到 16 KiB；真实快照 importer 不截断，超过目标限制的记录进入 quarantine，不阻止其他记录导入 |
| `collection.private` | 无直接字段 | 新 Library 始终 owner-scoped；旧字段不保留，不声称公开资料 |
| `collection.tags` | `library_tags`/`library_item_tags` | `tag-norm-v1`；保留显示名 |
| `collection.vol_status` / `ep_status` | `progress_records`：`episodic/volume`、`episodic/episode`（或阅读单位） | 单位明确；未知总量为 null；不再用两个无单位整数 |
| `collection.subject_type` | `media_items.media_type` | 旧缓存值不迁移；以内部媒体类型为准 |
| `subject.id`（DB 自增 PK） | `media_items.media_id`（UUIDv4 opaque） | **不保留旧 ID**；旧前端外部链接/上传负载中的 id 语义在 §5.2 决策 |
| `subject.(source, source_id)` | `media_external_refs(provider, entity_type, external_id)` | 至少三元组唯一；`source` 映射 provider id，entity_type 由 Adapter 固定 |
| `subject.name/name_cn` | `media_titles` + `media_items.canonical_title` | primary/original/translated；不按标题合并 |
| `subject.summary/date/platform/eps/volumes/images/tags/meta_tags/infobox/rating/collection/series/locked/nsfw` | `media_source_values`/`media_images`/`media_ratings`/类型详情 | 逐来源、有界、策略允许才持久化；不设全媒体宽表 |
| `subject.air_time/air_weekday` | `broadcast_slots`（来源播出） | 只有确认源星期制和时区时映射；1–7/0–6 冲突行 quarantine，不写用户日程 |
| `subject.last_sync` | `media_external_refs.observed_at` / 来源值 `fetched_at` | 不保留全表 last_sync 语义 |
| `schedule.(source, source_id)` | Catalog 外部三元组解析到内部 `media_id`；只有关联证据一致时迁移 | 旧键不能成为新业务主键；不确定归属/媒体身份进入 quarantine |
| `schedule.day_of_week/start_time` | 可能为 SourceAiring 的 weekday/time，或因旧前端双写而包含用户安排 | Model 与 Schema 的星期编号冲突；确认数据写入来源、时区和具体星期制前不得自动映射 |
| `schedule.watch_day/watch_time` | 候选为 UserMediaPlan 的优先日期/时间；只有明确的具体事件证据才可生成 CalendarEvent | 前端按 Monday=0 使用 watch_day；仍需行级来源验证与时区确认 |
| `schedule.watch_type` | 不直接映射新枚举；仅作为迁移证据 | 旧值：1=MEAL、2=LEISURE、3=LONG_GRASS、4=NEW；CalendarService 对 1/2/3/4 有不同展开逻辑，须经业务确认 |
| `schedule.duration` | 暂无无损字段映射 | 旧 Model/API/前端消费者含义不一致；未能证明是持续天数、提醒跨度还是其他含义时进入 quarantine |
| `users.(id, username, avatar_url, bangumi_id/name, sign)` | 新本地 `users.user_id` + `external_identities` / `provider_profile_snapshots` | 只读快照 + 经确认的 owner crosswalk；旧认证/令牌不保留，不能按用户名合并 |
| `dashboard` 六键计数 | 由新 UI 按需组合 Service 结果 | 不保留旧六键兼容响应，不建立统计表 |
| qB RSS 规则 | 不在新 Schema | 不迁移、不建表；外部胶水另案 |
| agent memory / proactive / trace | 不在业务 Schema | Batch13/Harness；不与媒体库混用 |

## 4. 旧实现中**不得复刻**的行为

1. **认证**：用户名即登录、无密码、JWT 7 天、登录清空资料、公开用户查询/枚举；全部拒绝。新认证必须由认证适配器构造可信主体，且不存明文凭据。
2. **幂等存储**：旧收藏/日程写幂等落在 `agent_run`/`agent_run_event`，业务 HTTP 依赖 Harness 表；新实现用独立 `idempotency_records`，业务不导入 Core。
3. **先提交后报错**：旧 POST/PUT 在 commit 后读回失败返回 400/500，数据已落库；新 Service 在同一事务内完成写+读+幂等记录，失败整体回滚。
4. **全量覆盖**：旧 `POST /subjects` 用 `model_dump()` 覆盖全部字段并清空未提供值；新公共目录写入只做字段级 upsert，未返回值不冒充删除。
5. **无权限全局写/删**：任何登录用户可改/删公共 subject 且不级联收藏；新目录仅维护 scope 写、生命周期标记、不提供用户级全局删改。
6. **页长当总数**：`total=len(items)`、嵌套列表无真实 total；新分页返回 `next_cursor`/真实分页语义，前端使用新分页契约。
7. **计数翻倍**：`sync_count=subject_count+collection_count`；新导入报告分开 `mirrored/resolved/created_library_items/conflicts`。
8. **唯一性/校验不一致**：旧 schedule 查重键与唯一约束不同、upsert 语义未定；新 Calendar/Progress 用明确唯一键 + revision。
9. **两套星期/时区**：旧 subject `air_weekday` 1–7、broadcast metadata 0–6、前端 Monday=0、无 DST；新系统统一 UTC + IANA 时区，重复规则显式；历史歧义行由 importer quarantine，UI 只消费新时区契约。
10. **网页抓取/非官方接口**：旧 Bangumi calendar 网页 fallback、豆瓣非官方路径；新 Provider 只用官方 API/Archive（见 [provider-matrix](provider-matrix.md)），无官方依据默认禁用。
11. **外部共享状态**：旧 RSS/qB 全局共享、无 per-user 隔离；即使未来做外部胶水也必须按用户授权隔离。
12. **错误泄漏**：旧多处 500 返回 `str(e)`；新错误只返回安全 category/code/message，不返回堆栈/上游原文。

## 5. 旧前端调用观察（Batch14 直接迁移的审计输入）

来源：同一 commit 的 `frontend/src` 只读审计。以下只说明当前前端做了什么；Batch14 将迁移前端源码调用点到新 API，不以旧格式为后端兼容要求。

### 5.1 传输与投影

- 前端经 Next rewrite 调 `/api/v1/*`（`frontend/next.config.ts:43-53`）；业务请求用相对路径，搜索硬编码 `http://localhost:8000`（`services/search.ts:61,73`）。
- 认证：localStorage `token` + `Authorization: Bearer`；无 cookie/CSRF/tenant 头。
- 旧写请求没有 `Idempotency-Key`；新前端必须按新 API 约定发送该头，新后端可以拒绝缺少 key 的写请求。
- `/schedules` 与 `/subjects` 需要同时接受有/无尾斜杠，避免带 Authorization 的跨源 307。
- 错误体期望 `{detail: string}`；非 204 的成功响应必须返回 JSON（`/runs/{id}/cancel` 无条件 `.json()`）。
- 收藏列表必须返回 `{total, items:[{collection, subject}]}`，日程列表返回 `{total, items:[{schedule, subject, collection}]}`；条目详情弹窗依赖列表内嵌完整 subject，**没有 detail GET**。
- 收藏筛选：`subject_type ∈ {1,2,4,6}`、`status ∈ {1,2,3,4}`、`keyword`、`sort_by ∈ {updated_at,rate,score,date}`、`limit≤100`、`offset`；空列表 200 + `items: []`。
- 日程条目：前端只读嵌套 `schedule.{day_of_week,start_time,duration,watch_type}`；**subject 必须带非空 `air_time` 与 `air_weekday`，否则静默丢弃**；UI 的 `day_of_week` 约定 Monday=0…Sunday=6；`start_time` 可为 `"HH:MM"`/`"HH:MM:SS"`；`air_time` 被当作 UTC（追加 `Z`）。
- Dashboard 六键：`anime/books/music/games/real/total`（UI 读四个）。
- 搜索：`GET /subjects?q=&limit=10&offset=N`，读 `{items:[{subject, collection}]}`，页长 <10 停止；绝对 localhost 需要可达/CORS。
- SSE（Harness 线）：`POST /api/v1/chat`，事件含 `message_start/chunk/end`、`thinking_*`/`reasoning_chunk`、`tool_call_*`、`plan_update`、`error`、`run_completed|run.succeeded` 等；`run_id`/`durable`/`sequence`；EOF 无终态时 durable 走 `GET /runs/{id}/events?after=N` JSON replay；`POST /runs/{id}/cancel` 必须 200 JSON；history 仅 `{messages:[{role,content}]}`；threads `{threads:[...]}`；无审批/记忆 UI。

### 5.2 新 API 迁移事项与 Batch14 固定处理

| # | 迁移事项 | 影响 | Batch14 的固定处理 |
|---|---|---|---|
| 1 | 旧登录无密码、字段清空 | 旧调用不安全 | 前端接 Local Single User 或 Remote Auth；旧 `/auth/login` 下线 |
| 2 | `subject.id` 同时作行 ID 与来源外链 | 身份混淆 | 新 UI 使用 opaque `media_id`；来源链接使用外部三元组/Provider URL |
| 3 | 旧计划字段混合播出与用户意图 | 误建日历/丢失信息 | 使用 Plan、CalendarEvent、SourceAiring/Release、ConsumptionActivity 独立模型；无法证明语义的旧行 quarantine |
| 4 | 时区/星期制不一致 | 时间错位 | 新 API 保存 UTC + IANA TZ；迁移需证实源星期制和时区，歧义不自动换算 |
| 5 | 旧前端无幂等 key | 重放风险 | 新 UI 写入带 `Idempotency-Key`；无 key 由新 Service 拒绝 |
| 6 | 搜索硬编码 `localhost:8000` | 远程部署搜索失效 | Batch14 修改为配置/同源 API base URL |
| 7 | RSS/models-check 旧行为破损 | 功能不属于新 API 主契约 | 仅在仍有明确产品需求时单列，不为兼容而迁入 |
| 8 | Bangumi 同步旧路径无 OAuth | 越权读取风险 | 新流程要求明确 Provider Connection 授权；Bangumi 登录身份可选且不等同绑定 |
| 9 | 已知旧库为测试数据、其他真实历史未指定 | 无法做真实数据迁移验收 | 当前库不读；Owner 指定真实快照后由 Batch11-F dry-run/import/核对 |
| 10 | 来源条款（TMDB/Open Library） | 数据不可用/合规风险 | 见 provider-matrix；未确认来源保持禁用 |

## 6. 测试与证据现状

| 项 | 状态 |
|---|---|
| 旧代码只读审计（后端 + 前端） | 完成（本文件、commit 固定） |
| 旧应用/旧数据库运行 | 未运行；不读取、不访问 |
| 新 Service/HTTP/MCP 实现 | 未实现（Batch11-B 起） |
| 新功能/合同/安全/架构测试 | **NOT RUN**（无运行实现） |
| 新 API 前端迁移/浏览器 E2E | 未执行（Batch14） |
| 真实 Provider/账户 smoke | NOT RUN（见 provider-matrix） |

审计限制：旧 HTTP 的 500/400 结论主要来自路由/服务代码静态推断（如 `GET /collections/{source}/{source_id}` 的 `response_model` 不匹配、commit 后读回失败），未启动旧应用验证；旧前端事件命名与状态码为静态契约，未做浏览器/接口实测。新报告不得把本文件当作旧系统运行证据，也不得据此声称新系统兼容已通过。

## 7. 处置统计

| 处置 | 数量（端点/组） | 代表 |
|---|---|---|
| REBUILD | 14 | Collections 列表/单条读写、Subjects 搜索/详情、Schedules 列表/单条写、Users/me |
| ADAPT | 6 | 有界 UI 组合、Provider 维护刷新、用户可见统计组合；旧端点仍下线，不保留兼容投影 |
| DEFER | 16 | 豆瓣/manual 导入、bangumi public 查询、user 更新/删除/公开查询、collection-statistics、RSS |
| REJECT | 5 | 旧登录、全局 subject 用户写/改/删、旧 sync-bangumi 语义 |
| HARNESS | 12 | memory、proactive、trace、models/check（chat/SSE 契约另见 §5.1，未计入端点清盘） |

统计按端点归类（合计 53）；同一端点只计一次。实现与测试归属见 [service-ownership](service-ownership.md#6-测试与证据归属)。

## 8. Batch11-E New HTTP Projection

Batch11-E adds a new `/api/v2` HTTP projection that calls the Identity, Catalog, Library, Progress, Plan, Calendar, Activity, Settings, AccountSync and Local Merge services. Auth routes, request headers, idempotency keys and the read-only Snapshot/local Merge routes are specified in [Service Contracts §10](service-contracts.md#10-http--mcp-projection-contract-v2-batch11-e--batch12). This projection does not restore the `/api/v1` routes listed above and does not promise compatibility with the old frontend; Batch14 migrates the frontend directly. Batch11-E implementation and acceptance status are recorded only in [the Batch11-E report](../reports/Batch11-E.md).