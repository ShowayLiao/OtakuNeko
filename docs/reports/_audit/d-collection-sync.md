# Domain D 审计：Bangumi 收藏全量同步 / 字段覆盖 / 本地-远程差异 / 收藏↔Media 稳定关联

- 审计性质：只读静态审计（P0）。未修改业务代码、未运行 pytest/脚本/DB/网络。
- 证据来源：`backend/src` 源码、`backend/migrations/{sqlite,postgresql}`、`backend/tests/backend` 测试源码、`frontend/src` 服务层与设置页。
- 判断口径：仅以实际代码路径、表结构与测试断言为证据；不以 ADR/README 推断实现；测试仅作为行为佐证，不替代生产代码判断。
- 目标契约：每条已提交 Personal Library 收藏必须对应稳定本地 Media ID；用户全部可访问收藏（基础元数据+个人状态）完整持久化；本地/远程不一致时向用户提供差异与选择，而非自动静默覆盖。

## 1. 结论速览

1. 【已实现】Bangumi 账号绑定：`POST /api/v2/account-bindings` 经 `X-Provider-Credential` 传入 token，先调 Bangumi `GET /v0/me` 验证，再落 `account_bindings`；token 不落库（`account_sync.py:297-386`、`0003_account_sync.sql:1-19`）。
2. 【已实现】远程收藏快照（只读镜像）：`create_remote_snapshot` 分页拉取并写 `remote_snapshots` + `remote_snapshot_items`（`account_sync.py:433-616`、`0004_media_merge.sql:63-94`）。
3. 【部分实现】分页完整性：`limit=50` 固定、`offset` 游标、`total` 边界校验、重复/自环游标检测、100 页与 5000 条上限（`account_connector.py:97-185`、`account_sync.py:469-524`）；超限标记 `partial` 并保存 `remote_cursor`，但**无任何按 cursor 续传的 API**。
4. 【部分实现】完整性判定：只依赖“分页自然结束+未触上限”，无独立 total/entry_count 对账，`deleted` 条目被静默跳过且不留 tombstone（`account_sync.py:496-497`、`523-524`）。
5. 【未实现】快照自动物化 Media：`resolved_media_id` 仅由 `find_by_external_ref` 填充，不创建 `media_items`、不写 `media_external_refs`、不写收藏（`account_sync.py:597-605`）。
6. 【已实现】差异预览：逐字段生成 local/remote/baseline/override + `classification` + `permitted_choices`，覆盖 `mapping_missing/remote_only/remote_missing/partial_unknown/local_only/equal/remote_changed/local_changed/both_changed/no_baseline`（`media_merge.py:249-485`、`0004_media_merge.sql:117-134`）。
7. 【已实现】“差异→选择→确认→提交”用户决策链：`create_preview → save_selection → issue_confirmation(TTL 5min 一次性) → commit`；只有 `use_remote` 才写本地，`library_items.source='merge'`、`progress_records.last_source='merge'`，每字段写 `merge_decisions`（`media_merge.py:617-810, 812-1353`）。
8. 【未实现】旧式收藏同步 API：`import_collection/plan_sync/apply_remote_changes/resolve_conflict/push_fields/query_operation` 全部抛 `ServiceError("unsupported/retired_operation")`（`account_sync.py:655-673`；`test_sync_conflicts.py:15-39`、`test_sync_recovery.py:15-32`）。
9. 【未实现/死代码】`sync_baselines/sync_conflicts/sync_operations/external_collection_items` 无任何写入：`account_sync_repository.py:130-436` 的对应方法在 `backend/src` 无调用者；baseline 实际来自上一条 `merge_decisions.baseline_value_json`（`media_merge_repository.py:276-296`、`media_merge.py:575-577`）。
10. 【未实现】远程删除/取消收藏不落地：只有 `__remote_presence__` 提示且 `permitted_choices=("skip",)`，不能移除本地收藏；`mirror_status` 列从未使用（`media_merge.py:389-425`、`0003_account_sync.sql:21-36`）。
11. 【部分实现】字段覆盖：已读 `status/rating/notes/episode_progress/volume_progress/updated_at`；`tags`、收藏 `created_at`、`private`、作品标题/封面等元数据不读取（`account_connector.py:133-185`、`account_sync.py:145-168`）。
12. 【未实现】场景 A 端到端：真实提交链存在，但**首次导入无法物化 Media**——`catalog.import_entities/ensure_external_entity/link_external_ref` 在 `backend/src` 生产代码无调用者，HTTP/Agent 也无导入路由；全新账号所有条目在预览中为 `mapping_missing`（只能 `skip`），提交 0 条（`catalog.py:611,648,683,738`、`http_api.py:1336-1345`、`test_http_media.py:561-649`）。
13. 【已实现】幂等与重放：binding/snapshot/preview/selection/operation 均有 request_key 幂等；confirmation token 哈希存储且一次性消费；operation 已 completed/partial 时重放直接返回回执（`account_sync.py:450-452,606-610`、`media_merge.py:743-810,833-899,989-991`）。
14. 【部分实现】原子性与失败恢复：commit 按 item 独立事务，失败项写 `failed+error_code`、其余项可成功（operation=partial）；失败 receipt 不会被同一 operation 重试，需人工重新预览/选择（`media_merge.py:993-1092`、`test_media_merge.py:846-917`）。
15. 【风险/潜在缺陷】已合并（lifecycle='merged'）的 Media 不会重指 external ref：`find_by_external_ref` 无 lifecycle 过滤、全仓库无 `media_external_refs.media_id` UPDATE 代码，快照可能解析到已 merged 的 media，随后预览全部 `mapping_missing` 且无补救入口（`catalog_repository.py:36-51,75-98`、`repositories.py:268-282`）。

## 2. D1 首次全量同步逐问

### D1.1 如何获取用户 Bangumi 收藏（API/分页参数）
- 运行时入口：`POST /api/v2/account-bindings/{binding_id}/snapshots`，header `X-Provider-Credential` 携带 token，`Idempotency-Key` 提供 request_key（`http_api.py:1195-1213`）。
- 服务：`AccountSyncService.create_remote_snapshot`（`account_sync.py:433-616`），取 registry 中 connector，要求 `"read:collection" in descriptor.account_scopes`（`account_sync.py:457-460`；connector descriptor `account_connector.py:45-52`）。
- 实际 HTTP：`GET {base_url}/v0/users/{quote(username)}/collections`，Bearer 认证，参数 `{"limit": request.limit, "offset": cursor}`（`account_connector.py:103-114,55-59`）。每页前另发 `GET /v0/me` 校验身份与绑定账号一致（`account_connector.py:100-102`）。
- 收藏 owner 的 username 来自 `/v0/me`，不落库；binding 只存 `external_account_id`（`account_connector.py:65-95`、`account_sync.py:362-370`）。

### D1.2 是否支持完整分页（limit/offset/next cursor）
- connector：`limit` 取 `CollectionPageRequest.limit`（默认 50，服务端从未显式传其它值，`account_sync.py:470-477`、`account_sync.py:65-70`）；`cursor` 必须是纯数字 offset，否则 `invalid_response`（`account_connector.py:103-108`）；返回 `next_cursor=str(offset+len(entries))` 当 `next_offset<total`，否则 `None`（`account_connector.py:183-185`）。
- service：`seen_cursors` 防自环/重复（`account_sync.py:518-520`），`next_cursor is None` 正常结束（`:515-517`）。
- HTTP 响应分页与抓取分页是两套：`?limit=100` 只控制快照/预览**返回给前端**的分页（签名 cursor），不改变 connector 每页 50（`test_http_media.py:561-649`、`http_api.py:1206-1213`）。
- 结论：支持完整分页遍历；上限见 D1.4。

### D1.3 是否覆盖全部收藏状态
- BGM `type` 1..5 → `planned/completed/in_progress/on_hold/dropped`（`account_connector.py:152-160`；`account_sync.py:27-34`）。
- `type` 缺失或非 1..5：不写 `status` 字段（不报错），新建收藏时默认 `planned`、已有收藏保持原 status（`media_merge.py:1202-1217` 中 `status or "planned"`）。
- 结论：5 种状态均可映射并持久化；异常 type 值会被静默丢弃 status。

### D1.4 单次拉取上限（服务端/客户端）
- 单页：服务端硬校验 `len(page.entries) > 50` 即 `provider_invalid_response`（`account_sync.py:480-481`）；connector 也校验 `len(entries) <= request.limit`（`account_connector.py:124`）。
- 总量：达到 5000 条立即 `completeness="partial"` + `next_cursor=cursor` 并 break（`account_sync.py:498-501`、`:510-514`）；`remote_snapshots.entry_count` 约束 0..5000（`0004_media_merge.sql:63-79`）。
- 页数：`for _page_number in range(100)`，100 页耗尽仍未结束 → `completeness="partial"`（`account_sync.py:469,523-524`）。
- 结论：单次快照最多 5000 条 / 100 页；超过即部分快照，不报错但不可续传。

### D1.5 分页失败如何处理（异常/partial/事务）
- 任一分页异常 → `ServiceError`/`ProviderError` 映射后抛出（`account_sync.py:525-538`），外层快照写入事务不会执行：**不落任何快照行**（`account_sync.py:592-610` 的持久化在拉取完成之后）。
- 没有“部分持久化 + 标记 partial”路径；partial 只来自 D1.4 的上限截断或 connector 显式返回 partial（后者 Bangumi connector 从不设置，`account_connector.py:185`）。
- 结论：失败=整次失败、需重新全量拉取；无重试、无断点。

### D1.6 重试/恢复机制（游标、request_key、幂等）
- 幂等重放：同 `(binding_id, request_key)` 命中已存快照直接返回（`account_sync.py:450-452`）；重查后校验 `content_digest` 一致，否则 `request_key_reused`（`:606-610`）；repository 侧 `ON CONFLICT(binding_id,request_key) DO NOTHING`（`media_merge_repository.py:47-67`）。
- 无 cursor 续传：`remote_cursor` 只是落库展示（`account_sync.py:573`、`_snapshot_view :635-653`），没有任何 API/服务参数接收 cursor 继续拉取。
- 重试=换 request_key 从 offset=0 重新拉；大账号（>5000）永远只能拿到前 5000（partial）。
- 结论：request_key 保证“同一次请求”幂等，不提供跨失败的恢复/续传。

### D1.7 是否持久保存同步游标或快照（表/字段）
- 是。`remote_snapshots`（binding/provider/external_account_id/request_key/content_digest/completeness/mapping_version/remote_cursor/entry_count/observed_at，`0004_media_merge.sql:63-79`）；`remote_snapshot_items`（snapshot_item_id、resolved_media_id、remote_fields_json、remote_item_digest、remote_version、observed_at，唯一键 `(snapshot_id,provider,entity_type,external_id)`，见迁移 `:82-94`）。
- `content_digest` 覆盖 provider/external_account_id/completeness/mapping_version/items（`account_sync.py:552-561`）；`remote_item_digest` 覆盖单条（`:577-591`）。
- 结论：快照与游标都落库；游标无消费者。

### D1.8 如何判断整个集合完整同步（完整性标记/计数校验/缺页检测）
- 只有 `completeness ∈ {complete,partial}` 单字段；`complete` 的条件是：cursor 自然耗尽（`account_sync.py:515-517`）或 cursor 未耗尽前条数 < 上限；页数耗尽/5000 条截断/connector 显式 partial → `partial`（`:482-483,498-501,510-514,523-524`）。
- 没有任何“远端 total 与本地 entry_count 对账”步骤；`total` 只用于单页边界校验（`account_connector.py:118-128`）。
- `item.deleted` 直接 `continue`（`account_sync.py:496-497`）：既不计入 entry_count 也不留删除信号，无法区分“provider 少返回”与“deleted”。
- 结论：完整性标记是“拉取过程标记”，不是“集合完整性证明”；缺页检测仅有游标重复/自环。

### D1.9 部分请求失败是否可能被误判为成功
- 单次请求内：不会。异常在持久化前抛出，事务回滚（`account_sync.py:592-610`；测试断言退役/只读路径不写业务表 `test_account_connectors.py:26-115`）。
- 存在两类“假完整”风险（当前未实现缓解）：
  1. 信任 provider `total`：若 API 返回的 total 偏小，connector 会提前认为结束并标 `complete`（`account_connector.py:118-128,183-185`）；
  2. 5000/100 页上限只标 `partial` 并返回 201，调用方若不检查 completeness 会当成成功导入（`account_sync.py:498-514`）。
- 结论：本地过程失败不会被误判成功；远端计数/上限场景存在完整性误判可能。

### D1.10 首次同步是否自动物化所有收藏对应 Media（全流程追踪）
- 流程：connector 返回 entry → `_normalized_remote_fields` 白名单过滤（`account_sync.py:145-168`）→ canonical_items 只含 ref/fields/remote_version → 快照行 → items 行（初始 `resolved_media_id=None`，`:577-591`）→ 持久化事务内逐项 `tx.find_by_external_ref(provider, entity_type, external_id)`，命中才把 `resolved_media_id` 设为既有映射的 media（`:597-604`）→ `tx.create_remote_snapshot`（`:605`）。
- 不创建 `media_items`；不写 `media_external_refs`；不写 `library_items`/`progress_records`（实现中无这些调用；测试也断言快照后 library/progress 计数为 0，`test_account_connectors.py:26-82`）。
- 后续 `create_preview` 对无 `resolved_media_id` 的条目只生成 `__mapping__` 字段、`classification="mapping_missing"`、`permitted_choices=("skip",)`（`media_merge.py:293-313`）。
- 结论：**不自动物化，也不提供运行时物化入口**（见 D4/场景 A）。

## 3. D2 字段覆盖表

| 字段 | 是否持久化 | 来源字段（Bangumi→本地） | 数据表/结构 | 证据 |
|---|---|---|---|---|
| Bangumi Subject ID | 是 | `subject_id` 或 `subject.id` → `ProviderEntityRef.external_id`（provider=bangumi, entity_type=subject） | `remote_snapshot_items.external_id`；`merge_preview_fields` 通过 JOIN 暴露 external_id | `account_connector.py:133-151`；`0004_media_merge.sql:82-94`；`media_merge_repository.py:241-274` |
| 收藏状态 | 是（映射后） | `type` 1–5 → `planned/completed/in_progress/on_hold/dropped` | 快照 `remote_fields_json["status"]` → 提交后 `library_items.status` | `account_connector.py:152-160`；`account_sync.py:27-34,145-168`；`media_merge.py:1202-1240` |
| 个人评分 | 是 | `rate`（int 0–10） | `remote_fields_json["rating"]` → `library_items.rating` | `account_connector.py:161-163`；`account_sync.py:156-158`；`media_merge.py:1218-1240` |
| 个人标签 | 否（同步路径未读取） | — | —（`library_item_tags` 仅 LibraryService 写） | `account_connector.py:152-173` 仅解析 5 字段；`account_sync.py:45-52`；`repositories.py:463-498` |
| 个人评论 | 是 | `comment` → `notes`（字符串，≤16384） | `remote_fields_json["notes"]` → `library_items.notes` | `account_connector.py:164-166`；`account_sync.py:159-161`；`0004_media_merge.sql:8` |
| 观看进度 | 是 | `ep_status`→`episode_progress`；`vol_status`→`volume_progress` | `remote_fields_json` → `progress_records.payload_json.watched_count`（kind=episodic，unit=episode/volume，`total_units=None`） | `account_connector.py:167-173`；`media_merge.py:1241-1296` |
| 收藏创建时间 | 否（未读取） | —（connector 不读 `created_at`；API 是否提供未在本仓库验证） | — | `account_connector.py:174-181` 仅取 `updated_at` |
| 收藏更新时间 | 部分（仅字符串版本号） | `updated_at` → `remote_version` 与 `remote_updated_at` | `remote_snapshot_items.remote_version`（无独立时间列；`observed_at` 是本地抓取时间） | `account_connector.py:174-181`；`account_sync.py:540-591`；`0004_media_merge.sql:82-94` |
| 远程快照时间 | 是 | 本地 `utc_now()` | `remote_snapshots.observed_at`、`remote_snapshot_items.observed_at` | `account_sync.py:540,562-576,577-591` |
| 来源账户身份 | 是 | binding.provider + external_account_id | `account_bindings.provider/external_account_id`；快照行冗余 `provider/external_account_id` | `0003_account_sync.sql:1-19`；`account_sync.py:562-576` |
| 私有标记 private | 否（未读取） | — | — | `account_connector.py:133-185` 未解析 |
| 作品基础元数据（标题/封面/类型等） | 否（未读取） | — | 快照不写 `media_items/media_titles/media_source_values` | `account_connector.py:133-151`（subject 只取 id）；`account_sync.py:540-591` |

## 4. D3 本地与远程差异处理（Snapshot/Preview/Merge/Selection/Confirmation/Commit/Receipt）

### D3.1 是否真正保存远程快照（表/JSON/版本）
- 是。`remote_snapshots` + `remote_snapshot_items`，`content_digest`、`mapping_version='normalized-collection-v1'`、`completeness`、`entry_count`、`remote_cursor` 落库（`0004_media_merge.sql:63-94`；`account_sync.py:540-610`；repository `media_merge_repository.py:44-92`）。
- 快照 items 只存白名单字段 JSON + digests，不存原始 provider payload（`account_sync.py:541-550`）。

### D3.2 是否有基线版本（sync_baselines 谁写入）
- `sync_baselines` 表存在但**无写入者**：`account_sync_repository.upsert_baseline/get_baseline/list_baselines`（`:196-254`）在 `backend/src` 无调用；service 层不引用。
- 实际 baseline：最近一次 `merge_decisions` 的 `baseline_value_json`（`media_merge_repository.py:276-296`）；preview 构造时取 `baseline_value_json/override_value_json`（`media_merge.py:575-577`）。`keep_local` 时写 baseline=当前 remote 值，`skip` 保留原 baseline（`media_merge.py:1320-1327`；测试 `test_media_merge.py:645-708`）。

### D3.3 如何识别新增收藏
- 已映射 Media 且本地无收藏：生成 `__library_item__` 字段，`classification="remote_only"`、`local_revision=0`、`remote_value={"create":True}`、choices `("use_remote","skip")`（`media_merge.py:337-355`）。
- 未映射 Media：只有 `__mapping__`、`classification="mapping_missing"`、choices `("skip",)`（`media_merge.py:293-313`）——新增收藏在无映射时不可导入。
- 各字段另有 `remote_only`（`_field_for_remote`，`media_merge.py:578-582`）。

### D3.4 如何识别远程修改
- 有 baseline、本地未变、远程值变 → `remote_changed`（`_classify`，`media_merge.py:176-189`）。
- 测试：remote rating 8→9 且本地未变时 `both_changed`（本地若已不同）/`remote_changed`（本地等于 baseline）（`test_media_merge.py:726-754`）。

### D3.5 如何识别本地修改
- 本地值≠baseline 且远程未变 → `local_changed`（`media_merge.py:176-189`；测试 `test_media_merge.py:726-733`）。
- 远程缺失而本地有值 → `local_only` + choices `("keep_local","skip")`（`media_merge.py:370-387`）。

### D3.6 双方冲突（sync_conflicts 谁创建）
- 双方都变 → `classification="both_changed"`，并给出 `keep_local/use_remote/skip`（当媒体已映射且本地存在；`media_merge.py:176-189,596`）。
- `sync_conflicts` 表**从未被创建/写入**：`upsert_conflict/resolve_conflict/list_conflicts` 仅定义（`account_sync_repository.py:256-352`），service 无调用；测试断言四张旧表计数为 0（`test_sync_conflicts.py:15-39`）。
- 冲突的实际载体是 `merge_preview_fields` + `merge_decisions`。

### D3.7 是否可能未经确认覆盖本地状态
- 不会自动覆盖：`create_preview` 只读（测试证明预览后 library/progress 不变，`test_media_merge.py:107-145`）；`save_selection` 只存选择；`issue_confirmation` 只发 5min 一次性 token；`commit` 校验 token/preview digest/selection digest 后才写，且仅对 `choice=="use_remote"` 的字段落库（`media_merge.py:1196-1199`）。
- 批量静默应用路径不存在：`apply_remote_changes/plan_sync/import_collection` 均退役（`account_sync.py:655-673`；`test_sync_conflicts.py:15-39`）。
- 注意：一旦用户选择 `use_remote` 并提交，就是显式覆盖（设计如此）；无“覆盖前再次确认单个字段”的额外门槛，但 UI 明确提示“预览不会修改 Library”（`DataSettings.tsx:401-406`）。

### D3.8 是否支持用户选择覆盖方向（HTTP 路由/DTO）
- 是。`PUT /api/v2/merge-previews/{id}/selections`，body `{"choices":[{"item_id","field","choice"}]}`，choice ∈ `keep_local|use_remote|skip`（`http_api.py:1256-1279`；`0004_media_merge.sql:136-152`）。
- 每个字段的 `permitted_choices_json` 由服务端下发并强校验（`media_merge.py:668-672`）；`use_remote` 需要 media_id（`:671-672`）；本地无收藏（存在 `__library_item__`）时，库级字段选 `use_remote` 还要求同 item 的 `__library_item__` 也选 `use_remote`（`:675-691`）。
- 前端已实现差异预览与选择：`DataSettings.tsx` 渲染 local/remote 值、classification、下拉选择、保存/确认/提交（`:398-482`），并处理级联（`mergeChoices.ts:29-61`）；默认选择永不为 `use_remote`（`:16-20`）。

### D3.9 是否保存冲突处理记录
- 是（但不在 sync_conflicts）：每个选中字段写 `merge_decisions`（choice、local_record_type/id、local_revision_before/after、remote/baseline/override 值、occurred_at；`0004_media_merge.sql:211-230`；`media_merge.py:1298-1352`）；每个 item 写 `merge_item_receipts`（status/decision_ids/result_revisions/error_code；`:196-208`）；operation 汇总状态（`:174-193`）。
- 测试验证：keep_local 记录 baseline=8/override=2；skip 不推进 baseline；partial 场景有 failed receipt + error_code（`test_media_merge.py:645-708,757-797,846-917`）。

### D3.10 重试是否幂等
- 是（有边界）：binding/snapshot/preview/selection/operation 均以 request_key + request_digest 幂等，重放返回同结果（`account_sync.py:450-452,606-610`；`media_merge.py:267-283,833-899`；`media_merge_repository.py:350-369`）。
- confirmation 一次性：首个 receipt 消费，它 operation 再用 → `confirmation_consumed`；重放同 operation 复用 token（`media_merge.py:1015-1025`）。
- 失败不可重试：operation 已 `completed|partial` 时 commit 直接返回旧回执，failed receipt 不会被重跑（`media_merge.py:989-991`）；失败项需要重新 preview/selection/新 request_key（测试 `test_media_merge.py:846-917` 只验证 pending 状态下的同 key 重试成功）。

### D3.11 远程删除/取消收藏如何识别（mirror_status 取值与实际使用）
- 识别：取上一条 `completeness='complete'` 快照 items，与当前快照 key 对比，缺失的已映射且有本地收藏的条目生成 `__remote_presence__` 字段；当前快照 complete → `remote_missing`，否则 `partial_unknown`（`media_merge.py:389-425`；repository `media_merge_repository.py:153-161`）。
- 处理：`permitted_choices=("skip",)`，**不能删除或取消本地收藏**；用户只能忽略（`media_merge.py:423`；前端无删除选项，`DataSettings.tsx:428-441`）。
- `mirror_status` 枚举 `present/absent_unconfirmed/remote_deleted/stale` 定义在 `external_collection_items`（`0003_account_sync.sql:21-36`），但该表无写入者，**字段从未使用**。

### D3.12 不完整快照是否可能被误用作删除判断
- 有防护：只有当前快照 `completeness=="complete"` 才标 `remote_missing`，否则 `partial_unknown`（`media_merge.py:404-408`）；且比较基准必须是上一条 **complete** 快照（`media_merge_repository.py:153-161`；`media_merge.py:389-391`）。
- 残余风险：即使标记 `complete`，其完整性来自 D1.8 的过程标记（无 total 对账、deleted 静默丢弃），误标 complete 时会生成 `remote_missing` 提示；但该提示不可操作（只能 skip），不会自动删本地数据，故不会造成数据删除，只影响提示准确性。

## 5. D4 完整收藏与 Media 关联契约核查

1. **Collection 已写入但 Media 不存在？** 无此写路径：commit 要求 `get_visible_media` 可见且当前 external ref 映射等于 `media_id`（`media_merge.py:314-336`、`_validate_current_fields :1094-1176`），`library_items.media_id` 有 FK（`0004_media_merge.sql:5`）。潜在破口：若 media 被置为 `lifecycle='merged'`，既有 `library_items` 行仍指向该 media，而 `get_visible_media` 过滤 `lifecycle='active'`（`repositories.py:268-282`），未来同步会判 `mapping_missing`；但当前 `backend/src` 无任何设置 `lifecycle='merged'` 的写入代码（grep 仅读到 `lifecycle='active'` 过滤），属迁移遗留/未来风险。
2. **Media 补齐失败导致整个收藏丢失？** 不存在“补齐尝试”：同步从不创建 Media；无映射条目在预览中为 `mapping_missing`（只能 skip），收藏整体不落库——不是“失败丢数据”，而是“静默不导入”（`media_merge.py:293-313`）；若该 item 有其它字段选择并 commit，receipt 只覆盖被选中字段，无映射时无字段可选。快照分页失败则整次快照回滚（`account_sync.py:592-610`）。
3. **外部 ID 存在但本地 ID 不稳定？** external ref 以 `(provider,entity_type,external_id)` 为主键（`0002_catalog.sql:21-30`），`find_by_external_ref` 确定性 JOIN 返回 media（`catalog_repository.py:36-51`）。快照时把 media_id 固化到 `remote_snapshot_items.resolved_media_id`，commit 前再校验当前映射（`media_merge.py:314-336`、`:1094-1176`）→ 映射变化会 `stale_preview` 失败而非写错。风险仅在 Media 合并（lifecycle）场景：无重指代码（`catalog_repository.py:75-98` 仅 INSERT），ref 仍指向旧 media，导致长期 `mapping_missing`。
4. **同步创建重复 Media？** 不会：同步路径不创建 Media（`account_sync.py:597-605`）；测试断言快照后 `library_items/progress_records` 为 0（`test_account_connectors.py:26-82`）。重复收藏由 `UNIQUE(tenant,owner,media)` 与 `__library_item__` stale 校验阻止（`0004_media_merge.sql:13`、`media_merge.py:1146-1152`）。
5. **Archive 未安装时无法导入收藏？** 部分成立：`BangumiArchiveImporter` 仅在配置了 `archive_paths` 时注册，否则 descriptor 去掉 `catalog_import` 能力（`providers/bangumi/registration.py:55-61`）；collection sync 的 `account_connector` 与 archive 无关、始终注册（`:66-70`）。但即使 Archive 已安装，运行时也没有调用 `catalog.import_entities/ensure_external_entity` 的 HTTP/Agent 入口（仅测试、smoke 脚本与旧库迁移 importer 调用：`catalog.py:611,648,683,738` 无生产调用者；`backend/scripts/catalog_smoke.py:95`；`otakuneko_migration/legacy_import/importer.py:985`）。因此“Archive 未安装”不是唯一阻塞，真正阻塞是缺少运行时物化/映射路径。
6. **作品资料更新导致收藏关联失效？** 当前无此路径：`update_media` 只更新标题/年份/revision，不动 external refs（`catalog_repository.py:130-152`）；无 Media 实体合并服务（`otakuneko_services/` 模块清单无 entity merge；`media_merge.py` 是收藏同步合并）。若未来启用 lifecycle 合并，需同步重指 `media_external_refs.media_id` 与 `library_items.media_id`，否则会触发上一条风险。

## 6. 场景 A：首次导入完整 Bangumi 收藏（端到端）

入口（HTTP）：`POST /api/v2/auth/bangumi/start` → `GET /api/v2/auth/bangumi/callback`（`http_api.py:1333-1334`；`bangumi_oauth.py:98-153`）。Agent/MCP 侧无对应工具（`bangumi_agent_tools.py:503-542` 仅只读 `bangumi_api`，`browser_agent.py:75-80` 注册列表无同步工具）；`bangumi_oauth.py` 不落 token、丢弃 refresh_token（`:166`），且 state 存进程内存、5 分钟 TTL（`:17,89-97`）。

1. 绑定账号：`POST /api/v2/account-bindings`，body `{"provider":"bangumi"}`，header `X-Provider-Credential` + `Idempotency-Key`（`http_api.py:1169-1184`）→ `register_binding`：`sync.authorize` → `connector.verify_credential`（GET /v0/me）→ 单事务写 `account_bindings`（provider/external_account_id/status=active/granted_scopes）→ 幂等记录（`account_sync.py:297-386`；表 `0003_account_sync.sql:1-19`）。token 不落库。
2. 拉取全量快照：`POST /api/v2/account-bindings/{id}/snapshots`（header `X-Provider-Credential`，`Idempotency-Key`）（`http_api.py:1195-1213`）→ `create_remote_snapshot`（`account_sync.py:433-616`）→ connector 循环 `GET /v0/me` + `GET /v0/users/{username}/collections?limit=50&offset=N`（`account_connector.py:97-185`）→ 写 `remote_snapshots` + `remote_snapshot_items`（`media_merge_repository.py:44-92`；表 `0004_media_merge.sql:63-94`）。此步只解析既有映射（`find_by_external_ref`），不创建 Media。
3. 生成差异预览：`POST /api/v2/merge-previews {"snapshot_id":...}`（`http_api.py:1227-1242`）→ `create_preview`：逐 item 构造 `__mapping__`（mapping_missing→skip）、`__library_item__`（remote_only→use_remote/skip）、library/progress 字段 diff 与 `__remote_presence__`（`media_merge.py:249-485`）→ 写 `merge_previews` + `merge_preview_fields`（`0004_media_merge.sql:97-134`）。TTL 30min（`media_merge.py:25`）。
4. 用户选择：`PUT .../selections`（`http_api.py:1256-1279`）→ `save_selection` 强校验 `permitted_choices` 与 `__library_item__` 依赖（`media_merge.py:617-741`）→ 写 `merge_selections`（`0004_media_merge.sql:136-152`）。UI 为每字段下拉（不默认 use_remote），保存后进入确认（`DataSettings.tsx:201-245,428-461`）。
5. 生成确认：`POST .../confirmations {"selection_ids":[...]}`（`http_api.py:1281-1294`）→ `issue_confirmation`：校验 principal=user、无 delegation、TTL≤5min、token 仅存 sha256（`media_merge.py:743-810`；表 `0004_media_merge.sql:155-172`）。
6. 提交合并：`POST .../commit`，header `X-Merge-Confirmation` + body `{"selection_ids":[...]}`（`http_api.py:1296-1310`）→ `commit`：校验 preview/snapshot digest、selection 归属与 digest、confirmation 未被消费；per-item 独立事务 `_validate_current_fields` + `_apply_item`（`media_merge.py:812-1092`）→ 写 `library_items`（source='merge'）、`progress_records`（last_source='merge'，watched_count，total_units=None）、`merge_decisions`、`merge_item_receipts`、`merge_operations`（`media_merge.py:1178-1353`；`0004_media_merge.sql:1-62,174-231`）。
7. 查询结果：`GET /api/v2/operations/{id}` 或 `/by-key/{request_key}`（`http_api.py:1312-1324`；`media_merge.py:1355-1387`）；UI 显示 completed/partial 与条数（`DataSettings.tsx:464-479`）。

- 完整性：快照 `completeness`+`entry_count` 是唯一集合级信号；预览字段数/条目映射状态可观察，但**无“远程总数=已处理数”的自动核对**。UI 对 partial 仅显示黄色告警“合并只会依据已读取的数据”（`DataSettings.tsx:381-389`）。
- 失败恢复：快照失败整次回滚（无部分快照）；commit 失败按 item 记录 `error_code`，operation=partial，失败项不能在同 operation 重试（`media_merge.py:1064-1077,989-991`），需人工重新预览/选择/确认；confirmation 5min 过期需重新生成。
- 重复执行：同 `Idempotency-Key` 重放返回同一 snapshot/preview/operation；换 key 会生成新快照/预览行（同 digest 不合并）；重复 library 插入被 UNIQUE 与 stale 校验阻止（`0004_media_merge.sql:13`、`media_merge.py:1146-1152`）；重复绑定→`duplicate_binding`（`account_sync.py:371-373`）。
- **关键结论：场景 A 的“远程收藏 → Personal Library 提交链”已实现，但仅对“本地已存在 Media 映射”的条目生效。首次导入所需的 Media 物化/映射创建未实现且无运行时入口**：全新账号快照中所有条目 `resolved_media_id=NULL`，预览全部 `mapping_missing`（choices 仅 skip），commit 只能得到空回执/跳过项。测试 `test_http_media.py:561-649` 明确以 800 条未物化收藏验证 preview 全部 `mapping_missing`；而端到端成功用例必须先在测试里调用 `test_catalog.import_public(...)`（`:487-489`，测试专用辅助 `support/fake_account_sync.py:87-108`），生产等价入口不存在。

## 7. 关键缺陷候选

| 等级 | 缺陷 | 数据正确性影响 | 证据 |
|---|---|---|---|
| P0 | 首次导入无 Media 物化/映射路径：同步只读、预览 mapping_missing 只能 skip；`catalog.import_entities/ensure_external_entity/link_external_ref` 在 `backend/src` 无生产调用者，HTTP/Agent 无导入/映射路由 | 全新用户无法把任何 Bangumi 收藏导入 Personal Library；场景 A 不可用；收藏“完整持久化”契约不满足 | `account_sync.py:597-605`；`media_merge.py:293-313`；`catalog.py:611,648,683,738`；`http_api.py:1336-1345`；`test_http_media.py:561-649` |
| P1 | 完整性只有过程标记：无 total/entry_count 对账，`deleted` 静默丢弃且无 tombstone，5000/100 页上限只标 partial | 可能把不完整快照当 complete（影响 remote_missing 提示准确性；不会自动删本地）；大账号只能同步前 5000 条且无续传 | `account_sync.py:469,496-501,510-524`；`account_connector.py:118-128` |
| P1 | 分页中途失败无恢复：整次回滚、无 cursor 续传 API（remote_cursor 存而不用）；每页重复 GET /v0/me（N+1 请求），429/网络抖动导致大账号反复全量重试 | 首次全量同步可靠性低、耗时与限流风险高；失败即重来 | `account_sync.py:450-452,592-610`；`account_connector.py:100-102` |
| P1 | 失败 receipt 不重试：operation 已 completed/partial 时重放直接返回旧回执，failed 项无法在同 operation 恢复 | 部分失败后需人工重建预览/选择，用户可能误以为“重试即修复” | `media_merge.py:989-991`；`test_media_merge.py:846-917` |
| P2 | 远程删除不可操作：仅 `__remote_presence__` + skip，用户无法取消/归档本地收藏；`mirror_status` 死字段 | 收藏与远端长期不一致；用户预期“全量同步”实际只增不减 | `media_merge.py:389-425`；`0003_account_sync.sql:21-36` |
| P2 | 0003 四表（external_collection_items/sync_baselines/sync_conflicts/sync_operations）与 `mirror_status` 为死表/死字段，仓库方法无调用者 | 误导后续开发与审计；迁移成本/维护成本 | `account_sync_repository.py:130-436`；`test_sync_conflicts.py:15-39` |
| P2 | 字段覆盖不足：tags、收藏 created_at、private、作品元数据未读取；收藏更新时间仅 opaque remote_version | 标签/时间维度同步不可用；无法支撑“完整收藏元数据”验收 | `account_connector.py:133-185`；`account_sync.py:145-168` |
| P2 | `library_items.source` 无 'sync'（0004:9），而 `progress_records.last_source` 含 'sync'（0004:48）；当前实际用 'merge' | 语义不一致，未来若引入 sync source 需迁移；审计/统计口径混乱 | `0004_media_merge.sql:9,48`；`media_merge.py:1202-1217,1241-1296` |
| P2 | `lifecycle='merged'` 场景 external ref 无重指代码；`find_by_external_ref` 无 visibility/lifecycle 过滤；`get_visible_media` 过滤 active → 快照可解析到 merged media，预览 mapping_missing 不可修复 | 若发生 Media 实体合并，相关收藏从“可同步”降级为“永久 mapping_missing”（功能失效，非数据丢失） | `catalog_repository.py:36-51,75-98`；`repositories.py:268-282`；`0001_business_core.sql:97-113` |

## 8. 可复用能力

- `AccountConnectorPort` + `ConnectorDescriptor(readable_fields/account_scopes)` + provider registry：新增 Bangumi 字段（tags/created_at/private）只需扩 connector 与 `_normalized_remote_fields` 白名单（`account_sync.py:41-45,145-168`；`account_connector.py:45-52`）。
- 幂等写入框架：`begin_idempotent_write` / `request_key` / `request_digest` / confirmation sha256 一次性 token，可直接复用于未来“Media 物化”或“映射修复”操作（`context.py` 被 `account_sync.py:343-349`、`media_merge.py:267-283,743-810` 使用）。
- 分页安全模板：offset 游标 + total 边界校验 + 重复/自环检测 + 硬上限标记 partial，可扩展为“带续传游标”的通用同步器（`account_connector.py:118-128,183-185`；`account_sync.py:469-524`）。
- 差异模型：11 值 classification + `permitted_choices_json` + local/remote/baseline/override 四值 + per-field digest，可扩展到更多字段而不改提交协议（`0004_media_merge.sql:117-134`；`media_merge.py:176-189,530-597`）。
- `merge_decisions` 作为“baseline + 审计记录”的替代方案，已被测试证明能支撑 local_changed/both_changed 判定（`media_merge_repository.py:276-296`；`test_media_merge.py:645-754`）。
- 前端 `DataSettings` 已具备“绑定→快照→预览→逐字段选择→确认→提交→回执”的完整交互与错误文案映射，可复用为 Media 映射修复/后续同步 UI（`DataSettings.tsx:85-310,398-482`；`mergeChoices.ts`）。

## 9. 无法确认/需运行验证事项

1. Bangumi v0 `/users/{username}/collections` 响应是否实际包含 `tags/private/created_at`：connector 未读取，仓库内无 API 契约文档；需官方文档或真实响应验证（不允许网络，本审计未验证）。
2. Bangumi 收藏总数上限与 5000 条/100 页策略在真实账号上的覆盖率；以及分页时 total 是否稳定（决定 D1.9 误判概率）——需模拟/联调。
3. OAuth `expires_in=604800` 是否与 Bangumi 实际一致、refresh_token 丢弃后 7 天后需重新授权对同步体验的影响（`bangumi_oauth.py:129-166`；测试 `test_http_media.py:440-458` 仅断言本地行为）。
4. `lifecycle='merged'` 在真实迁移数据中是否存在（禁止运行 DB 查询）；是否存在未被 grep 覆盖的脚本/外部工具写 `merged_into_media_id`。
5. 前端设置页在实际路由器中是否可达（`SettingsCenter.tsx:104` 分支存在，但需运行 UI 验证入口与权限）。
6. commit 失败 `error_code` 的完整枚举与用户可读映射（代码中可见 `stale_preview/invalid_selection/invalid_confirmation/confirmation_consumed/...`，但 UI 未全部映射；需针对性测试确认）。
7. `remote_snapshot_items` 的 UNIQUE 键与 `remote_snapshots.remote_cursor` 在 PostgreSQL 迁移中是否与 SQLite 完全一致（本审计主要核对 sqlite 0003/0004；postgresql 迁移未逐行比对）。
8. 旧前端/旧测试（根目录 `tests/test_bgm_sync.py` 等）是否仍指向已退役 API——属历史实现参考，不能作为新架构行为证据（未纳入结论）。
