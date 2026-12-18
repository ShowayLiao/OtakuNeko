# TODO：本地私有媒体确认/合并到公共媒体

- 状态：Proposed（未排期；Batch11-C 明确延后）
- 来源：2026-11-03 Batch11-C 报告 §4/§5；ADR-0005 私有媒体/合并规则；A 设计中的 `confirm_local_media` 仍未实现
- 目标：允许用户把无来源/私有本地媒体确认到已有或可解析的公共媒体，同时保留私有标签/笔记/进度，并按明确策略处理 Library/Progress/Calendar 冲突
- 非目标：不实现公共→公共媒体合并；不迁移旧数据；不把私有标题/来源值复制到公共实体；不自动按标题合并

## 当前状态

- `MediaCatalogService` 已支持公共媒体搜索/详情、外部引用、Provider 导入与 `link_external_ref`。
- `link_external_ref` 只允许公共媒体；私有本地媒体（`LibraryService.create_local_media`）返回 `private_media_cannot_hold_external_ref`。
- A 设计的 `confirm_local_media`（私有→公共合并、`fail_on_conflict`/`prefer_target`/`prefer_local`、审计、别名）尚未实现。
- 因此当前用户只能在“直接收藏已有公共媒体”或“保留私有记录”之间选择，不能把已有私有记录升级/关联到公共身份。

## 待实现语义

- [ ] 固定入口：`confirm_local_media(local_media_id, external_ref, merge_policy, request_key)`（名称/签名以 Contract 修订为准）。
- [ ] 解析外部引用：已绑定公共实体则复用；未绑定且 Provider 具备 Lookup Detail/Archive 能力时创建公共实体；search-only/无 detail 不得凭客户端字段创建半实体。
- [ ] 合并事务：本地媒体 `lifecycle='merged'`、`merged_into_media_id=target`；旧 `media_id` 可解析到目标（≤8 跳）；私有标题/来源值不复制到公共实体。
- [ ] 重指向：Library item、ProgressRecord/ProgressUnitState、CalendarEntry 的 `media_id` 在单事务内重指向；唯一约束冲突必须显式处理。
- [ ] Library 冲突策略：
  - 默认 `fail_on_conflict`：两侧都有 Library item 时返回 `merge_conflict`，不静默丢标签/笔记/进度；
  - `prefer_target`/`prefer_local`：保留标签并集；notes 冲突按策略选择，不静默覆盖；
  - 进度按 kind/unit_kind 处理，无法无损映射时返回冲突/unsupported，不伪造。
- [ ] 权限/身份：只允许资源 owner；需要 `catalog.local.write`（自有本地记录）与必要维护 scope；不接受请求体/模型授予身份；跨用户/tenant 拒绝。
- [ ] 幂等/审计：`request_key` 重放返回原结果；写 `business_audit_events`（不含凭据/完整笔记/原始 payload）；并发下外部引用唯一冲突可恢复。
- [ ] 合并后读取旧 ID 返回目标详情并带 `resolved_from`；对旧 ID 写入明确 `not_found`，客户端刷新到目标。
- [ ] 私有媒体 ACL 保持：合并前私有记录不对其他用户可见；合并后公共实体按公共规则可见，用户私有 notes/tags 仍只属于 Library。

## 测试

- [ ] 私有本地媒体 → 已有公共实体：Library/Progress/Calendar 全部重指向，行为一致。
- [ ] 私有本地媒体 → 新建公共实体（Provider detail）：公共实体成功创建，私有标题不泄漏。
- [ ] 两侧都有 Library item：默认 `merge_conflict`；`prefer_target`/`prefer_local` 的字段/标签/notes 结果明确。
- [ ] 两侧都有同 kind Progress / 不同 unit_kind：冲突/保留策略明确，不静默丢失。
- [ ] 旧 media_id 解析别名；合并链上限 8；循环/自引用拒绝。
- [ ] 外部引用已被其他公共实体占用 → 冲突；同 request_key 重放幂等；并发重复确认只产生一次合并。
- [ ] 跨用户/tenant、缺 scope、伪造 owner、私有媒体越权读取均拒绝。
- [ ] SQLite + 真实 PostgreSQL 合同/集成测试；架构依赖检查；不导入 Core/ORM/Transport。
- [ ] 搜索/Provider 路由不因合并实现而按 provider_id 增加 Library 分支。

## 验收标准

- [ ] 私有→公共合并只在明确用户操作下发生；默认不丢 Library/Progress/Calendar 数据。
- [ ] 冲突可诊断（返回冲突字段/记录），不静默覆盖；标签并集与 notes 策略符合 Contract。
- [ ] 旧 ID 读取/写入语义固定；合并审计可追溯；外部引用唯一性在并发下成立。
- [ ] 公共实体不吸收私有标题/来源值；私有数据 ACL 不泄漏。
- [ ] SQLite/PostgreSQL 双方言测试通过；Batch11-C 报告的限制项关闭并更新报告。

## 涉及文件

- `backend/src/otakuneko_services/catalog.py`
- `backend/src/otakuneko_services/library.py`
- `backend/src/otakuneko_services/progress.py`
- `backend/src/otakuneko_services/calendar.py`
- `backend/src/otakuneko_infrastructure/catalog_repository.py`
- `backend/src/otakuneko_services/provider_contracts.py`（如需 Lookup 能力约束）
- `backend/tests/backend/contracts/test_media_identity.py`
- `backend/tests/backend/integration/test_catalog_routing.py`
- `backend/tests/backend/security/test_catalog_scope.py`
- `docs/compatibility/service-contracts.md`、`docs/adr/ADR-0005-media-identity-and-progress.md`、`docs/reports/Batch11-C.md`（实施时更新）

## 前置条件

- [ ] 先确认 Contract 是否沿用 A 设计的 `confirm_local_media` 与三种 merge policy，或需 ADR/契约最小修订。
- [ ] 明确 `catalog.local.write` 与 `catalog.maintain` 在本操作中的权限边界。
- [ ] 设计 Library/Progress/Calendar 重指向的事务/唯一约束冲突矩阵，并先写失败测试。
- [ ] 保持现有 B/C 门禁与 PG 测试不回归。

## 安全约束

- 私有记录永远 owner-only；合并不能提升可见性，也不能把私有 notes 写入公共目录。
- 模型/请求参数不能授予身份；所有资源 ACL 每次重检。
- 不读取/迁移旧数据库，不做旧 ID 映射或双写；不自动按标题/相似度合并。
- 审计不包含凭据、完整笔记或 Provider 原始 payload。
