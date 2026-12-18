# ADR-0005：媒体身份、关系与类型化进度

- **状态：** Accepted（Batch11-A 已冻结逻辑模型与物理决策；实现与测试尚未运行）
- **日期：** 2026-10-29
- **取代：** [ADR-0004](ADR-0004-anime-catalog.md) 的 Anime 顶层抽象、单一来源 ID 及旧数据映射规划
- **关联：** [业务边界](ADR-0003-business-service-boundary.md)、[Provider 与存储](ADR-0006-provider-capabilities-and-storage.md)、[媒体库与同步](ADR-0007-media-library-and-sync.md)、[主计划](../superpowers/plans/2026-10-28-harness-rebuild-batch01-16.md)

## 1. 身份与逻辑实体

所有持久媒体实体使用 OtakuNeko 自己生成的稳定、不透明 `media_id`；Provider ID 只能作为外部引用，不能成为 Library/Progress/Calendar 的业务主键。禁用 Provider 不改变内部 ID。本地媒体记录可没有任何外部引用，默认 owner-only；公共 Catalog 查询不得泄漏用户自建内容。

| 逻辑模型 | 必须表达的内容与约束 |
|---|---|
| `media_items` | 内部 media_id、可扩展 media_type、entity_kind、可见性/归属、版本；只放公共基础字段，不建全媒体巨型宽表 |
| `media_external_refs` | `(provider, entity_type, external_id)` 唯一指向一个已确认实体；标识按 Provider 规则规范化并保留原值，不把大小写统一当通用规则 |
| `media_titles` | 多语言名称、别名、类型与来源；同标题不构成作品唯一性，检索归一化不改身份 |
| `media_relations` | 内部实体间有方向/类型的系列、组成、季度、版本、改编等关系；不把关系视为实体相等 |
| 类型专属详情 | 有消费者的影视、书籍等字段独立表或版本化有界扩展；不让所有媒体必须有 episode/season |
| 来源值/评分 | provider、字段值/评分尺度、获取时间、源更新时间（可未知）、保留/新鲜度规则；各来源评分单列，不直接求统一综合评分 |

外部引用示例：`bangumi/subject/123`、`tmdb/movie/456`、`tmdb/tv/789`、`openlibrary/work/OL123W`。它们是命名空间示例，不是已导入记录。相同数字在不同 Provider/entity_type 中不冲突。

## 2. 实体粒度与确认关联

- `media_type` 与 `entity_kind` 分开：媒体类型可新增；实体粒度区分 work/series/season/episode/edition，按实际来源映射，不能假设 Bangumi Subject 与 TMDB TV/Season 一一对应。
- 图书 Work 与 Edition 保留不同内部实体/关系；系列、季度、单集、版本和改编作品亦不同。小说与同名电影/电视剧不能按标题合并。
- 一个内部实体可绑定多个已确认的外部引用。查找已有精确引用必须复用内部 ID；不同来源只有可靠身份依据或用户/受信维护确认后才能关联。
- 无法确认时保留独立实体和 scoped 匹配候选，记录依据；候选不授予权限，不自动合并。确认附加外部引用须事务检查唯一性、类型/粒度及现有引用冲突。
- 合并既有实体必须是明确、受审计的业务操作，原子核对 Library/Progress/Calendar 引用和重复收藏冲突；不由搜索请求隐式触发。本地私有记录确认关联公共实体时保留私有标签/笔记，不能提升其公开可见性。
- 搜索可先返回带来源引用的候选或短期结果句柄；候选不是持久媒体实体。收藏前经 Service 解析/创建稳定内部 ID，不把第三方 ID 伪装成 media_id。来源策略不允许保留必要身份/用户引用时，不启用依赖该能力的导入/收藏路径。

## 3. Progress 与媒体库生命周期

Media Library 采用 planned / in_progress / completed / on_hold / dropped 的统一状态。ProgressService 拥有 owner scoped 的类型化进度，引用内部媒体及必要的内部单元 ID，与本地 Library 在业务事务边界协调；公开 Catalog 不拥有个人进度。

进度 Contract 为版本化的有标识联合：`kind` + 对应 payload + 当前 revision/更新时间。未知 kind 可保存基础媒体/收藏，但不伪造已支持进度；未实现更新策略时明确返回 unsupported_progress_kind。新增策略按显式注册与 conformance test 接入，不修改所有既有业务分支。

| 策略 | 语义 | 首版范围 |
|---|---|---|
| episodic | 作品/季度/单元引用及观看状态，正篇/特别篇分开；计数是派生值 | 动漫、电视剧的实际消费者 |
| completion / playback | 完成状态；有需求时增加带单位的播放位置 | 电影先实现完成状态，播放位置按消费者增加 |
| reading | 页码、章节或百分比明确单位/范围；页数依赖 edition，不跨版本直接比较 | 图书/小说的实际消费者 |
| duration / custom | 带单位的时长或有 Schema 的自定义进度 | 游戏/其他类型先保留契约，不预建完整功能 |

进度不能用单个无语义整数跨类型互换；未知总量保持 unknown，不按百分比补造完成。无单元信息时允许保存基础状态，不伪造章节。

Calendar 引用内部媒体 ID，区分来源播出/发行信息、用户自建日程和 Agent 提议/已确认计划。来源刷新不得静默覆盖用户确认内容；更新个人计划仍经业务授权。Memory 仅保存允许的用户偏好/记忆和来源引用，不成为媒体客观事实、Library 或进度的权威。

## 4. A 的物理决策范围（已裁决）

稳定内部 ID、外部三元组、独立 Library 与类型化进度已确定，不再讨论第三方 ID 直接作业务主键。Batch11-A 裁决以下项，结论见 §5 与 [backend-schema](../migration/backend-schema.md)；实现前不得再以“待定”绕过。

推荐默认：服务端生成 UUID；关系 DB 的窄基础表 + 必要详情表；media_type/entity_kind 使用受控可扩展代码；来源字段只缓存策略允许的值。替代 ULID、版本化 JSON 详情和不同本地索引方案的收益与代价在 [迁移规范的决策表](../migration/backend-migration.md#8-尚未实现的实现选择与明确排除项)中列明；不需要为本次规划编写数据库代码。

验证分配：11-B 验本地媒体/Library/Progress/Calendar；11-C 验多来源身份、同名不同实体、新类型/Fake Provider；11-D 验同步引用及冲突；11-E 验空库和独立部署；12 验统一 HTTP/MCP 映射。Core Contract 与历史验收不变。

## 5. Batch11-A 冻结的物理决策（2026-10-29）

1. **内部 ID**：服务端生成 UUIDv4 规范小写字符串，对外 opaque；所有实体（媒体、标题、关系、Library、进度、日程、绑定、操作）均用服务端 ID。合并后旧 `media_id` 通过 `media_items.lifecycle='merged'`/`merged_into_media_id` 解析，链深 ≤ 8；不复制私有标题/来源值到公共目标。
2. **存储**：v1 为 SQLite 3.45+ 单文件、`STRICT` 表、`PRAGMA foreign_keys=ON`/WAL/`synchronous=FULL`，标准库 `sqlite3`，无 ORM；版本化迁移与备份恢复见 schema §9。Repository 可替换为 PostgreSQL，不改 Service/DTO，本轮不承诺。
3. **外部引用**：`PRIMARY KEY (provider, entity_type, external_id)`，保留 Provider 规范原值，不做通用大小写折叠；引用只挂在**公共**媒体上。私有本地媒体不持有外部引用，确认时与已解析公共实体合并。同一内部实体可绑定多个已确认引用；未确认搜索结果只是候选，不持久化为实体。
4. **标题/关系**：标题按语言/类型存储，`title-norm-v1` 只用于检索；`media_relations` 用有方向类型 + `relation_type_rules` 约束合法实体粒度（series→season、season→episode、edition→work、work→work 改编/续作等），禁止自引用，除 `contains` 外禁止环。同名/相似标题不构成合并依据。
5. **私有本地媒体与合并**：私有行必须带 `(tenant_id, owner_id)`，公共行没有 owner；公共查询不返回私有实体。首次确认外部身份时只支持**私有→公共**合并：默认 `fail_on_conflict`，可选 `prefer_target`/`prefer_local`；两侧 Library/Progress 冲突必须显式选择，标签并集，notes 不静默丢失，写 `business_audit_events`。公共→公共合并契约保留但本轮无消费者、不实现。
6. **Progress**：行键为 `(tenant, owner, media_id, kind, unit_kind)`；首版 active kind 为 `episodic`（unit_kind=episode/volume/chapter，计数派生）、`completion`、`reading`（page/chapter/percent，页数只属于 edition，未知 total 保持 null）。`playback`/`duration`/`custom` 保留为 reserved，未知 kind 返回 `unsupported_progress_kind`，可保存媒体/收藏但不伪造进度。单元状态必须引用已存在的 `contains` 单元；一旦存在单元状态，计数由状态派生，手工计数冲突拒绝。
7. **Library 状态**：planned/in_progress/completed/on_hold/dropped；个人评分固定 0–10 整数（NULL 未评分）；notes ≤16 KiB、标签 ≤32 且按 `tag-norm-v1` 去重；同一 owner/media 唯一。进度写入要求 Library item 存在，但不自动改 Library 状态。
8. **Calendar**：来源播出/发行（`broadcast_slots`，Catalog 拥有）与用户/Agent 日程（`calendar_entries`，owner 拥有）分表；Agent 提议必须经用户确认才成为 `agent_confirmed`；重复仅支持 `FREQ=WEEKLY` 子集，范围展开 ≤366 次；外部刷新/远端删除不修改用户条目。时区用 IANA，存 UTC 绝对时间。
9. **Schema 权威**：[backend-schema](../migration/backend-schema.md) 是表/列/约束/迁移/备份的唯一权威；实现若发现必须偏离，先写最小修订并更新本 ADR，不得在代码中静默改变身份、唯一性或 ACL 语义。
