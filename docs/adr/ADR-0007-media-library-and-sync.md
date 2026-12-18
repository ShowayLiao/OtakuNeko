# ADR-0007：本地 Media Library、外部镜像与选择性同步（方案 C）

- **状态：** Accepted（用户已选择方案 C；Batch11-A 已冻结同步表/基线/操作账本与 unknown 语义；实现未运行）
- **日期：** 2026-10-29
- **关联：** [媒体身份/进度](ADR-0005-media-identity-and-progress.md)、[Provider](ADR-0006-provider-capabilities-and-storage.md)、[业务边界](ADR-0003-business-service-boundary.md)、[迁移规范](../migration/backend-migration.md)

> **2026-11-04 supersession:** ADR-0012 replaces external push and automatic pull semantics with immutable remote snapshots and user-confirmed local merge. Local Library, Progress, account binding, remote mirror and audit ownership remain in force. The original decision below is retained as history.

## 1. 所有权与逻辑模型

| 数据 | Owner / 生命周期 |
|---|---|
| 本地 Library item | 用户自己的收藏状态、标签、个人评分/笔记等；引用内部 media_id，与 Provider/账户绑定独立 |
| 本地 Progress | ProgressService 的类型化用户进度，拥有本地 revision；不因同步失败/远程删除丢失 |
| Account binding | 用户与 Provider 账户、授权范围、凭据引用和撤销状态；凭据归 Infrastructure 受限存储，不进 DTO/日志 |
| External collection mirror | 按 tenant/owner/binding/provider/entity_ref 保存最近观测的远端状态/版本/时间；不覆盖本地行 |
| Sync baseline / conflict | 按字段记录上次确认同步的本地 revision、远端值/版本、冲突与解决决定；不把抓取时间当远端修改时间 |
| Sync operation / receipt | 稳定操作 ID、目标账户、字段补丁/摘要、授权/期望版本、投递与结果/unknown/核对；不能借此提升权限 |

本地 item 对 `(tenant, owner, media_id)` 的重复收藏按唯一约束处理；不同 Edition/Season/改编实体不自动视为重复。确认跨源同一身份后复用 media_id；若已经有重复本地项，按明确业务冲突处理，不静默丢标签、进度或笔记。

## 2. 首次导入与字段级同步

1. 用户明确绑定并授权账户读取；Connector 读取受限分页，更新外部镜像，Catalog 将外部引用解析为内部身份。已有作品不逐条拉完整详情，必要缺失条目有界补充。
2. 首次导入经用户选择/明确授权创建缺失的本地 item；已有本地 item 默认保持本地值，差异作为候选/冲突。无外部来源的本地记录不因同步而消失。
3. 同步以字段为单位比较 local 当前值、remote 当前镜像与最后已确认基线：只远端改变且本地未变，按用户启用的 pull 策略应用；只本地改变，仅对已授权/实际支持字段提出 push；两侧都改且不同则保留冲突，默认不覆盖。
4. 首次无基线、远端不支持某字段、值无法无损转换时，不伪造基线或回写；本地与镜像分开保留。远端与本地都改成相同值可按已验证观测确认一致，但不声称证明某次请求恰好执行一次。
5. 每次外部写入检查账户仍绑定、当前主体/资源、授权字段、目标 Provider 能力、参数/基线和必要批准。平台账户绑定不自动授予写 scope；通用 Connector 不暴露原始凭据给工具。
6. remote 删除/404/镜像缺失只改变镜像状态；不完整分页不证明删除，明确远端删除也不自动删除本地 Library/Progress/Calendar。解除绑定停止同步和未来投递，按保留策略清理镜像/凭据，保留用户自有状态。

Bangumi 首版实现收藏导入及经授权的选择性回写，按官方实际字段/状态映射；TMDB/Open Library 首版仅公共查询。新增 Connector 只实现注册能力、字段映射和 conformance，不重写 Library 主流程。状态/页码/章节不能强制跨媒体无损映射。

## 3. 写入可靠性与 Harness 边界

本地业务效果与本地幂等结果能共享事务时原子提交；外部平台不参加本地事务。外部投递前持久化稳定操作 ID、绑定/字段/参数摘要与权限事实，相同 key 改参数拒绝；存在未知效果时不换 key 重做。

平台支持幂等键时沿用同一键；不支持时采用受支持的结果读取/对账，优先明确语义的绝对状态设置，不能把本地 receipt 当远端 exactly-once 保证。无法证明未执行的非幂等动作保持 unknown，禁止自动重投；客户端断连/取消不证明远端回滚。

响应丢失、超时或重启时保留待核对状态，不提前推进同步基线；成功并确认的字段才更新基线。不把远端失败回滚成本地状态丢失。撤销账户后不继续投递，未知操作保留最小安全审计/待核对引用并按当前授权处理，不能借核对继续写。

HTTP/MCP 调用同一 Library/Progress/Sync Service，业务端独立执行授权和上述操作记录。经 Harness 发起的动作还须经过 Core 原有 Registry/Schema/Policy/Approval/Journal/Executor，稳定键由可信 Adapter 映射；Core 无需知道具体 Provider，也不能用模型参数替代授权。

11-D 验证 Connector/同步可靠性；11-E 验直接 HTTP；12 先读，13 按同一业务写语义认证 MCP 写工具和 G2-S。G2-H 仍等 G1 与相关安全门禁。本任务只做规划，不执行任何实际账户授权/同步/外部写入。

## 4. Clean-Slate 与未来持久化

用户确认旧业务库全部为测试数据，旧 Anime/Collection/Calendar/Users/Settings/Memory 不迁入；不做旧数据库 ID/外键映射、数据对照或双写，不实际删除旧库。代码只参考行为/API/权限，按全新 Schema 初始化。

新 Schema 从首版起版本化，后续正式升级、备份恢复和同步账本恢复必须测试。目录快照回退、业务 schema/备份恢复、远端效果核对与 Harness Run owner 回滚独立处理；恢复旧备份不能当作远端写入撤销。旧前端 API 的外部参数/字段映射在兼容层处理，与旧数据搬迁无关。

## 5. Batch11-A 冻结的同步实现决策（2026-10-29）

1. **分离的持久化模型**：`account_bindings`（绑定/授权/凭据引用）、`external_collection_items`（远端镜像）、`sync_baselines`（字段已确认基线）、`sync_conflicts`（开放/已解决冲突）、`sync_operations`（稳定操作账本）、`business_audit_events`（合并/撤销/解决等审计）分表；本地 `library_items`/`progress_records` 不被镜像覆盖。物理 Schema 见 [backend-schema §6](../migration/backend-schema.md#6-account-sync-表batch11-d)。
2. **绑定生命周期（BYOK 修订，见 [ADR-0011](ADR-0011-frontend-held-credentials-byok.md)）**：`pending → active → revoked`（或 `expired`）。正式使用由前端持有凭据并按请求传入；`register_binding(provider, credential)` 用本次凭据验证 external account，只创建/激活**元数据**绑定，不保存 token/`credential_ref`。每次 import/push/query 重新携带 transient 凭据；没有凭据就不执行后台/定时同步。撤销立即停止新投递；未知操作保留最小安全审计/待核对引用，不得借核对继续写。旧“按用户名同步公开收藏”的路径**不复刻**；首版导入必须由用户显式绑定/授权。
3. **镜像与首次导入**：`import_collection` 按 `(binding_id, provider, entity_type, external_id)` 有界分页 upsert 镜像；`resolution_status` 记录 `resolved/unresolved/ignored`。只有请求显式 `create_missing_library_items=true`（用户授权）才为缺失收藏创建本地 Library item；已有 item 不重复拉详情、不覆盖本地字段。新建 item 的远端初始值写入基线；`fill_missing_local_fields=true` 才允许用远端填充已有 item 的空字段并建基线，两侧都有且不同 → `no_baseline` 冲突。`import_initial_progress=true` 只为新建 item 导入可无损映射的初始进度；已有 item 进度不自动写。无法无损映射的字段/进度不写，记 `unsupported_field`；不伪造 Episode/单位。
4. **三方比较**：`plan_sync` 只读比较 local（Library/Progress 当前值）、remote（最新镜像）与 base（`sync_baselines`），分类固定为 `in_sync | remote_changed | local_changed | both_changed | no_baseline | unsupported`。基线/冲突记录 `local_record_type`（`library_item`/`progress_record`）与 `local_record_id`，不凭 media_id+字段名猜行。`both_changed`/`no_baseline` 差异默认写 `sync_conflicts`（open），不自动覆盖。`apply_remote_changes` 只应用该绑定设置启用的 pull 字段（默认全关），应用前重读 revision/冲突，成功才更新基线与本地（同事务）。
5. **操作账本**：外部写前持久化 `sync_operations`（`operation_id`、`op_key`、`request_digest`、字段补丁、期望基线、授权主体）；`op_key` 由业务 `request_key` 稳定映射，同 key 改参数拒绝。状态 `pending → delivered → succeeded | failed | unknown | cancelled`。超时/断连/响应丢失/重启一律 `unknown`，不换 key、不推进基线；`query_operation` 只读核对并可记录 `confirmed_succeeded`/`confirmed_not_applied`，不产生新的外部写。`confirmed_not_applied` 也不自动重投，需新的用户授权请求。平台无幂等键时只承诺结果查询/人工核对，**不声称 exactly-once**。
6. **字段白名单与 Bangumi 首版**：每个 Connector 固定 `writable_fields`、scope 要求与字段映射版本。Bangumi 已核实的写入口为 `POST/PATCH /v0/users/-/collections/{subject_id}`（subject 级状态/评分/评论/私密）与单集收藏端点；subject 级“完成度”写仅书籍。候选白名单：`status`、`rating`、`comment`、`private`、`episode_progress`；`volume_progress` 未经 11-D 官方核实前返回 `unsupported`，不写。OAuth 在 `bgm.tv`、数据 API 在 `api.bgm.tv`，请求必须带识别 User-Agent，token 只走 header。
7. **远端删除/缺失**：镜像 `remote_deleted`/不完整页只改变镜像状态；不删除本地 Library/Progress/Calendar；`plan_sync` 可列出供用户决定，不自动删除。远端失败不把本地状态回滚。
8. **冲突解决**：`resolve_conflict` 仅 owner；`local/remote/manual` 必须字段白名单、类型无损、当前 revision/授权校验；`remote` 成功才更新基线；重复同值幂等，异值 `conflict`；所有解决写审计。
9. **扩展性**：第二个 Fake Connector 只实现 `ConnectorDescriptor` + 协议方法 + conformance；复用同一 `AccountSyncService`/Library/Progress，不按 provider_id 写业务分支、不重写 Library。11-D 必须证明。
10. **范围**：本轮不迁移旧数据库、不读取旧收藏表、不建旧 ID 映射或双写；旧同步/导入的 `sync_count` 翻倍、commit 后报错、无 OAuth 路径均不复刻。真实 Bangumi 账户读写必须在用户明确授权、隔离账户与限额下单独记录；缺条件记 NOT RUN。

## 6. 验证

11-B 验本地状态无 Provider 运行及资源隔离；11-D 验首次导入、重复导入、三方字段冲突、选择性 push、无权写拒绝、远端删除、绑定撤销、失败/重启/响应丢失核对，并以第二个 Fake Connector 证明 Library 无需重写。13 验所有开放 MCP 写工具、Memory 权限及生命周期；外部未授权或未实测部分保持 NOT RUN，不以 Fake 代替真实平台证据。
