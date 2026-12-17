# B3 业务服务 / 数据层 Review（2026-11-23）

- 仓库：`.`；分支 `refactor/unified-tool-registration`；HEAD `6493055`
- 审查对象：全部未提交工作区改动中的业务服务、数据层、迁移与对应测试；已跟踪文件用 `git diff -- <path>`，未跟踪文件直接读
- 审查方式：**只读静态审查**（read/grep/glob/git 只读），未运行 pytest / uv sync / 构建（统一由 Lead 跑门禁）
- 契约依据：`docs/adr/ADR-0024.md`、`docs/plans/2026-11-23-data-source-management-contract.md`、`docs/reports/media-data-architecture-implementation.md`、`docs/reports/_audit/{a-b,c-g,d,e-f,h}*.md`
- 范围说明：任务描述中的 `docs/runbooks/{account-sync,catalog}.md` **实际不存在**（`docs/runbooks/` 下无 md 文件），相关契约改以上述 ADR/计划/实现报告核对（见“文档/契约不一致” D4）

## 总体结论

**未发现 P0**（没有可复现证据表明存在数据丢失、跨 owner 越权、主路径契约破坏或不可逆数据不一致）。本批业务数据层整体设计质量较好：个人数据（Library/Progress/业务事件/读模型）owner 隔离完整；merge 的 CAS 与单条原子性成立；`catalog.manage/catalog.maintain` 只可从服务端本地 owner 路径获得；业务层没有 InMemory 并行实现，测试使用真实临时 SQLite。

**发现 P1 × 4、P2 × 14**。风险集中在两处：

1. **账号同步的边界语义**：预算型中断（`MAX_PAGES`）无恢复入口；同一 `request_key` 的并发调用没有互斥，且并发失败写入会覆盖已完成的 run 状态并永久锁死该 key。
2. **Archive 数据集恢复与闭环**：硬崩溃后数据集可能卡在 `building` 且无法重试；Archive 候选的“收藏”仍强制走在线物化，纯离线/Archive-only 部署只能搜索不能收藏（后者待产品确认）。

四问结论：

| 问题 | 判断 | 说明 |
| --- | --- | --- |
| (1) 账号同步断点续传与幂等 | **部分成立** | 单进程顺序重试可续传、可幂等重放（有真实 SQLite 测试）；>25,000 条收藏时永久 partial，同 key 并发会破坏幂等并可能把 completed 覆盖成 failed |
| (2) media merge 的 CAS/事务/重放与跨 owner 隔离 | **成立（无 P0/P1）** | 单条 receipt 事务内 library/progress 写、decision、事件、receipt CAS 原子；confirmation 单次消费 CAS；跨 item 非原子是 ADR-0024 决策 6 的显式设计；owner/actor/subject/delegation 校验完整 |
| (3) official 与 personal 数据源分离 | **主路径成立** | `USER_SCOPES` 不含 `catalog.manage/maintain`；manage 仅服务端本地 owner 注入；MCP 只能获得只读/个人 scope 交集；个人读模型全部 owner+tenant 过滤；仅剩物化兜底路径的可见性加固项 |
| (4) 新增 SQL 的事务边界与 InMemory/SQLite 语义差异 | **基本一致，覆盖不足** | 每个 service 方法一个事务、网络/文件 IO 在事务外、无嵌套事务；业务层不存在 InMemory 仓储（问题前提不适用）；PG 方言实现完整但新增表/查询的 PG 用例缺失或依赖 DSN 才运行 |

---

## P0

无。以下情况经核查**不构成** P0：merge 跨 item 失败（ADR 显式设计为 per-item receipt）；个人数据单条写入失败（事务回滚 + 事件同事务）；sync 快照 content_digest 不一致（preview 侧会 `stale_preview` fail-safe）。

---

## P1

### P1-1 账号同步：`MAX_PAGES` 预算耗尽后 run 永久 running、快照永久 partial，且没有任何恢复入口

- **证据**
  - `backend/src/otakuneko_services/account_sync.py:36-37`：`PAGE_LIMIT = 50`、`MAX_PAGES = 500`（即最多 25,000 条）
  - `backend/src/otakuneko_services/account_sync.py:652-656`：`if page_count >= MAX_PAGES: break`，注释声称“keep the persisted run resumable and return the staged partial snapshot without marking the run terminal”
  - `backend/src/otakuneko_services/account_sync.py:762-768`：phase 仍为 `fetching` 时直接返回 staging snapshot（partial），run 保持 `running`
  - `backend/src/otakuneko_services/account_sync.py:521-534`：重放只在 run 状态 ∈ `TERMINAL_RUN_STATUSES`（`completed/partial`，见 39 行）时短路返回快照；`running` 的 run 会再次进入抓取循环，于是**下一次同 key 调用立刻再次 break**，返回同一个 partial 快照
- **触发序列**：某账号收藏 > 25,000 条（或并发/异常导致 `page_count` 先到达 500）→ `POST /api/v2/account-bindings/{id}/snapshots`（`backend/src/otakuneko_backend/http_api.py:1574-1592`）→ 每次返回 201 + partial 快照，run 永远 `running`；不存在任何 API/参数可以提高预算或标记该 run 为 partial 终态。
- **影响**：该用户永远得不到 `complete` 快照；`remote_missing → keep_local/remove_local/skip`（ADR-0024 决策 8）只在“上一份完整快照”基础上产生（`media_merge.py:457-496`），因此远程删除/本地清理功能对该用户永久不可用；无错误码、无提示，属于静默功能缺失。不丢已有数据。
- **测试反证**：`backend/tests/backend/integration/test_collection_sync_resume.py:281-319`（`test_page_budget_is_persisted_and_resumable`）先 monkeypatch `account_sync_module.MAX_PAGES = 1`，再把预算还原为 500 后验证“续传”——它证明的是“运行中提高模块常量可续传”，而生产环境不存在提高预算的入口；真实 500 耗尽场景没有测试，也没有恢复设计。
- **建议**：把预算耗尽设计成显式可恢复状态（例如返回 `partial` 终态 + 明确 `retry/resume` 语义，或允许同一 binding 以新的 request_key 复用未完成 run，或在响应中返回 `next_cursor`/`retry_after`）；补充真实 500 页边界测试。

### P1-2 账号同步：同一 `request_key` 并发无互斥；竞态可把 completed 覆盖为 failed 并永久锁死该 key

- **证据**
  - `backend/src/otakuneko_services/account_sync.py:503-534`：事务 1 只 `get_sync_run_by_key` 读取 run，**未加任何行锁/状态 CAS**；run 存在且非终态时直接放行进入抓取
  - `backend/src/otakuneko_infrastructure/account_sync_repository.py:66-92`：`INSERT ... ON CONFLICT(tenant_id,owner_id,binding_id,request_key) DO NOTHING`（并发创建不报错，两个调用共享同一 run）
  - `backend/src/otakuneko_services/account_sync.py:648-656`：恢复时先 `list_remote_snapshot_items` 重建 `staged_keys`
  - `backend/src/otakuneko_services/account_sync.py:683-684`：`if key in staged_keys: raise ServiceError("provider_invalid_response")`（把“该页出现已暂存条目”当作 provider 协议错误，整次 run 失败）
  - `backend/src/otakuneko_services/account_sync.py:838-848` + `backend/src/otakuneko_infrastructure/account_sync_repository.py:160-164`：`_fail_sync_run` 无条件 `UPDATE sync_runs SET status='failed'`；`backend/src/otakuneko_infrastructure/account_sync_repository.py:166-188` 的 `complete_sync_run` 同样无状态条件
  - `backend/src/otakuneko_backend/http_api.py:757-761`：`Idempotency-Key` 头必填（1..128），客户端超时重试理应复用同一 key → 触发条件现实存在
- **触发序列**：客户端 POST 超时（或用户双击/双标签）后复用同一 `Idempotency-Key` 重发。请求 A 创建 run 并开始抓取；请求 B 的事务 1 读到 `status=running` 的同一 run（非终态 → 不短路）→ 也进入抓取。若 B 在 A 已持久化若干页之后才加载 `staged_keys`（641-648），B 从同一持久化 cursor 读到的页会命中 `683-684` → `provider_invalid_response` → `_fail_sync_run`。该 fail 事务若晚于 A 的 `complete_sync_run`（822 行）提交，就把 `completed` 覆盖为 `failed`。
- **影响**：(a) 成功快照的 run 被标记 failed，调用方收到错误码 `provider_invalid_response`（与真实原因“并发”不符）；(b) 之后同一 key 再调用：run `failed` → `mark_sync_run_running`（611-624）→ 从持久化 cursor 继续 → 再次命中重复 key → 再次失败；`521-534` 只对 `completed/partial` 短路，所以该 `(binding, request_key)` 永久不可用。快照数据本身已 finalize、没有丢失，但幂等/重试语义被破坏，只能更换 request_key 全量重抓；对用户表现为“重试一直失败”。
- **建议**：事务 1 内对属主行或 run 行加锁（基础设施已有 `lock_user_for_update`，`backend/src/otakuneko_infrastructure/repositories.py:143`，但 account_sync 全文件未使用）；或用 `UPDATE sync_runs SET status='running', updated_at=? WHERE run_id=? AND status<>'running'` 抢占并在失败时返回 `request_in_progress`；并发场景下应把“重复 key”从 `provider_invalid_response` 改为可恢复的并发冲突错误。补充两个协程/两个 PG 连接同 key 并发测试。

### P1-3 Archive 数据集硬崩溃后卡在 `building`，恢复重试永久失败

- **证据**
  - `backend/src/otakuneko_services/archive_datasets.py:624-651`：`_run_job` 只捕获 Python 异常/`CancelledError`；进程被 kill -9、OOM、断电时不会执行 `_mark_failed`
  - `backend/src/otakuneko_services/archive_datasets.py:759-821`：`_build_index` 先把数据集置为 `building` 再构建（失败路径由 `_execute` 的 `BaseException` 分支处理，但硬崩溃不经过 Python 代码）
  - `backend/src/otakuneko_services/archive_datasets.py:717-757`：`_stage_dataset` 对同 version 已存在的行，`status ∈ {active, ready, building, staged}` 一律 `raise ServiceError("conflict")`（729-732）
  - `backend/src/otakuneko_services/archive_datasets.py:343-356`：`recover()` 只对 `queued` 的 stale job 重新调度，不修正数据集状态
- **触发序列**：Archive 下载/构建进行中进程被硬杀（部署重启、容器 OOM）→ `catalog_datasets.status='building'`、job 停留在 `running`（租约过期）→ 重启后 `recover()` 把 job requeue → `_run_job` → `_execute` → `_stage_dataset` 发现同 version `building` → `ServiceError("conflict")` → job failed，数据集仍是 `building`。之后 `download`/`import`/`retry` 同 version 都会在 `_stage_dataset` 得到 conflict（同一归档文件 checksum 相同 → version 相同），无任何 API 能重置该行。
- **影响**：该 Archive 版本永久不可导入；管理页显示 `not_ready`（`provider_management.py` 的 `_archive_view` 只在 status=="failed" 时给 error，`building` 没有 failed 标记）；旧 active 版本不受影响（符合“构建失败保留旧 active”），但“重试”能力失效，需要手工 SQL 修复。硬崩溃是现实运维事件，故列为 P1。
- **建议**：启动恢复时把“无活跃 job/租约已过期”的 `building` 行转为 `failed`（或 `staged`）；或 `_stage_dataset` 在 `building/ready` 时先检查对应 job 是否仍活跃，非活跃则复用该行重新走 build；为 job 增加“从 staged 继续”的幂等恢复。

### P1-4 Archive 候选的“收藏”仍强制在线物化：Archive-only/离线部署只能搜索、不能收藏（待产品确认）

- **证据**
  - `backend/src/otakuneko_backend/composition.py:206-229`：注册 `bangumi.archive` SourceRegistration（`lookup_search` + `lookup_detail`，priority 200，lookup=`ArchiveIndexLookup`）
  - `backend/src/otakuneko_services/catalog.py:960-1049`：`materialize_external_ref` 使用 `lookup = self.registry.lookup(ref.provider)`（provider 级 lookup）以及 **provider descriptor** 的 capability 判定（1003-1006），完全不使用 source 注册 / archive lookup，也不接收 `source_id`
  - `backend/src/otakuneko_services/media_collection.py:46-66`：`collect` 调 `materialize_external_ref(context, ref)` 时不传 `fallback_title`；`ProviderError` 且无 fallback 时直接 `ServiceError`
- **触发序列**：安装并激活 Archive 数据集（`catalog_datasets=active`，`ArchiveIndexLookup.set_active`）→ 搜索命中 archive 候选（`source_id="bangumi.archive"`，`catalog.py` 的 `_search` 通过 `registry.lookup_source` 查询 Archive）→ 用户点击收藏 `POST /api/v2/library/collect` → `collect → materialize_external_ref` 走 bangumi 在线 API；断网/纯离线部署下 `ProviderError` 且没有 fallback title → 收藏失败。即使在线，也不会使用本地 Archive 中已有的标题/详情。
- **影响**：ADR-0024 决策 9 的 Archive 索引在“搜索”闭环可用，但“收藏”闭环仍依赖网络；对以 Archive 为主数据源的离线部署，主功能（收藏入库）不可用，且用户看到的是 `provider_unavailable` 而非“离线可用”降级。**若产品明确 Archive 仅用于搜索，可降为 P2；若 Archive 被定位为离线可用数据源，则为 P1**。当前文档没有明确这一点（见 D5）。
- **建议**：`materialize_external_ref` 增加可选 `source_id`（候选携带），优先 `registry.lookup_source(source_id)`，Archive 失败再回退在线；`collect` 可传候选标题作为 fallback title 建 minimal media；同时在 ADR/实现报告中明确离线收藏的预期行为。

---

## P2

1. **`sync_runs` 进度/状态更新无 CAS 或 owner 条件**（`backend/src/otakuneko_infrastructure/account_sync_repository.py:131-188`）：`update_sync_run_progress`、`set_sync_run_phase`、`fail_sync_run`、`complete_sync_run` 均只按 `run_id` 更新；并发/重放时 completed 可被 fail 覆盖（P1-2 的另一半），或重复 complete。建议加 `AND status IN (...)` 条件并让调用方处理 0 行。
2. **`append_remote_snapshot_items` 的 `ON CONFLICT DO NOTHING` 与 `entry_count += len(new_items)` 不自洽**（`backend/src/otakuneko_services/account_sync.py:721-742`；`backend/src/otakuneko_infrastructure/media_merge_repository.py:107-131`）：被静默跳过的条目仍被计入进度，失败/并发路径下 staging `entry_count` 可能虚高；resolving 阶段用 `len(rows)` 重算（`account_sync.py:777`）会纠正最终值，但失败快照/进度读取值可能不一致。建议 INSERT 返回 rowcount 或用 `RETURNING` 计数。
3. **resolving 阶段全量内存 + N+1 查询 + 长写事务**（`backend/src/otakuneko_services/account_sync.py:770-836`，返回前 `_snapshot_view` 又全量加载一次 `867-885`）：25,000 条快照在单个事务中加载全部行并逐条 `find_by_external_ref`，SQLite 下持写锁时间被放大，PG 下是大量往返；建议批量映射查询或按 cursor 分批 resolve。
4. **`create_preview` 幂等重放未允许过期**（`backend/src/otakuneko_services/media_merge.py:342-352`）：重放分支调用 `self._preview(tx, context, replay_preview_id)` 未传 `allow_expired=True`（对比 commit 的 918 行与逐条事务的 1142 行）；同一 `request_key` 在 preview 超过 30 分钟（`media_merge.py:28`）或状态非 `active` 后重试会得到 `stale_preview`，而不是返回原来的预览结果，破坏 `begin_idempotent_write` 的幂等承诺。建议重放时允许过期返回原 preview，或返回明确的“已过期”错误码。
5. **merge commit 部分失败后没有 failed receipt 的重试入口**（`backend/src/otakuneko_services/media_merge.py:1208-1222` 写 failed；`970-971` 对同一 operation 直接返回 receipt）：按 ADR-0024 决策 6 每条 item 独立 receipt 是预期设计，但协议未定义失败项如何重试；用户必须重新 preview + 新 confirmation + 新 request_key，且旧 operation 中的 completed/failed 混合状态无法合并重试。建议在契约中明确重试语义（例如允许 failed receipt 的幂等 retry，或在 receipt 中返回可重试标记）。
6. **`update_merge_operation_status` 无 CAS**（`backend/src/otakuneko_infrastructure/media_merge_repository.py:655`；调用 `backend/src/otakuneko_services/media_merge.py:1224-1237`）：最终汇总事务与逐条 item 事务分离，并发重放时后写覆盖前写；两值通常一致，风险低，但建议加状态条件。
7. **物化/持久化兜底路径缺可见性校验**：`backend/src/otakuneko_services/catalog.py:1036-1046`（`except Exception` 后并发重查 `find_by_external_ref` 并直接 `_summary_from_row(concurrent)`，未再 `get_visible_media`）；`catalog.py:1288-1306`（`_persist_entity` 用 `find_by_external_ref` 查 existing 无 visibility/owner 过滤，仅 `catalog.maintain` 可达）。需要已知外部身份 + 并发窗口，且当前服务层没有“私有 media 绑定 external ref”的写通道（`repositories.py:361-387` 的 `create_local_media` 不绑定 ref），故为加固项；建议统一从 `get_visible_media` 取摘要。
8. **字段仲裁与 ADR-0024 决策 4 不一致**：`backend/src/otakuneko_services/field_resolution.py:84-104` 的 `resolve_title` 先按 `is_primary==1` 过滤再比较 source priority（低优先级 source 的 primary 标题可压过高优先级 source 标题）；`backend/src/otakuneko_services/catalog.py:1418-1423` 的 `_recompute_display` 用本次持久化 source 的 `original_language_hint/release_year_hint` 直接覆盖旧值，不按 source priority/source_updated_at 仲裁。当前 registry 只有 `bangumi.api(100)` 与 `bangumi.archive(200)`，而 `import_entities`（`catalog.py:1103`）在 `backend/src` 中**没有调用方**，故现阶段多为契约/测试缺口；一旦 Archive/source 物化入口接通，会立即出现 Archive 覆盖在线 API canonical 字段的行为。建议按决策 4 的顺序修正，并补多 source 仲裁测试。
9. **`library_query` 的 LIKE 未转义 `%/_`**（`backend/src/otakuneko_infrastructure/repositories.py:569`）：查询串直接 `%{query.lower()}%`，用户输入 `%`/`_` 会扩大匹配范围（非 SQL 注入，参数仍绑定）；`catalog._like`（`backend/src/otakuneko_services/catalog.py:237-239`）已经做了转义，建议复用。
10. **`business_events.event_key` 全局唯一但不含 owner**（`backend/src/otakuneko_services/business_events.py:64-76`；`backend/src/otakuneko_infrastructure/repositories.py:1374-1430`）：`f"{request_key}:{event_type}:{entity_id or '-'}"` 是跨租户全局唯一键；理论上两个 owner 用相同 request_key + 相同 entity_id 会让第二个 owner 的事件被静默去重丢弃（entity_id 实为 UUID，实际不可达）。`get_business_event_by_key`（`repositories.py:1432-1438`）无 owner 条件、仅供刚插入后取回；建议在键中加入 owner/tenant 或至少注释其全局唯一前提。
11. **`account_connector._identity_cache` 无界且无失效**（`backend/src/otakuneko_infrastructure/providers/bangumi/account_connector.py:99,127,158,167`）：凭据轮换/多账号时旧凭据 sha256 条目永久驻留（每个条目只含 numeric_id/username，内存风险小但语义陈旧）；建议加容量上限/TTL。
12. **`business_job_repository` 的 stale 恢复无 lease 归属校验**（`backend/src/otakuneko_infrastructure/business_job_repository.py:279-311`：`stale_running_jobs/requeue_stale_job/fail_stale_job` 只按 job_id + status 更新）：目前只由 Archive 管理路径调用，但任何拿到 job_id 的恢复调用者可 requeue/fail 他人租约；建议 `WHERE lease_owner = ?` 或至少校验租约。
13. **`context_for_internal_principal` 可冒充任意 active principal**（`backend/src/otakuneko_services/identity.py:273-319`）：持有 internal bearer 的进程可为任意 `principal_id/tenant_id` 构造 `principal_kind="user"` 的上下文（`session_ref=None`），安全边界完全依赖 Media MCP server 对 internal bearer 的校验。建议绑定 tenant + 显式 allowlist + 审计日志（P2 安全设计边界）。
14. **`register_binding` 用异常文本判重**（`backend/src/otakuneko_services/account_sync.py:430-431`：`"unique" in str(error).lower() or "duplicate"`）：依赖 SQLite/PG 错误消息文本，驱动变化即失效；建议按异常类型/sqlstate/constraint 名判断。

---

## 文档 / 契约不一致

- **D1（与 P1-1 对应）**：`docs/reports/media-data-architecture-implementation.md:13` 声称“失败保 cursor；complete 仅游标耗尽”，但未描述 `MAX_PAGES=500` 预算耗尽的行为；实现中该场景 run 永远不终态、快照永久 partial。`docs/adr/ADR-0024.md` 决策 8 同样只提“complete 仅在游标耗尽时成立”，没有说明“预算耗尽”这一第三态。建议在 ADR/实现报告中明确：预算耗尽 = 部分快照 + 用户可继续（或明确不可继续）。
- **D2（与 P2-8 对应）**：ADR-0024 决策 4 规定优先级顺序为“Source priority → 可信上游时间 → 上游时间倒序 → 本地观察时间倒序”，但 `field_resolution.resolve_title` 先做 `is_primary` 过滤、`_recompute_display` 用本次 source 的 hint 无条件覆盖 `release_year/original_language`。需要修订代码或修订 ADR，不能两者并存。
- **D3**：`docs/reports/media-data-architecture-implementation.md:12-15` 与 `:126` 列出的测试名与实际文件不一致：报告称续传由 `test_sync_recovery.py` 覆盖，但该文件只有 1 个测试 `test_retired_provider_operations_cannot_be_replayed_or_queried`；真正的新增续传测试在 `backend/tests/backend/integration/test_collection_sync_resume.py`（5 个）。建议更新报告与门禁清单，避免“有测试”的误判。
- **D4**：任务描述引用的 `docs/runbooks/account-sync.md`、`docs/runbooks/catalog.md` 不存在（`docs/runbooks/*.md` glob 无结果），本报告无法核对 runbook 与实现的差异；建议补 runbook 或修订任务/门禁文档的路径。
- **D5（与 P1-4 对应）**：ADR-0024 决策 9 写“ArchiveIndexLookup 作为 bangumi.archive Source 接入 CatalogService，查询与物化分离”，实现确实只在“查询”使用了 source；但“收藏”物化不看 source、始终走在线 provider lookup，导致离线 Archive 无法完成收藏闭环。决策文本没有明确“物化必须在线”，属于语义空白，建议补充。
- 一致项（核对通过，未发现不一致）：`media_source_values/media_ratings/media_images` 的 `source_id` 主键与回填 `<provider>.legacy`（迁移 0013/0012 与 `catalog.py` 写入、`field_resolution.py` 读取一致）；`remote_snapshots.entry_count` 上限已移除（0013 重建，ADR 决策 8）；业务事件 append-only 且写路径与业务状态同事务（`library.py`、`progress.py`、`media_merge.py` 均在同事务 `append_event`）；`catalog.manage` 仅本地 owner 服务端注入（`http_api.py:776-796` + `2402-2413`）；MCP 上下文不包含 `catalog.manage/maintain`（`mcp/identity.py:143-209`）。

---

## 未覆盖区域 / 验证建议

- **未运行任何测试/门禁**（本 review 纪律要求），结论均为静态代码/文档审查；P1-2 的并发行为是代码推理，建议补两个协程或两条 PG 连接的并发用例实测。
- **PostgreSQL 路径**：测试由 `OTAKUNEKO_TEST_POSTGRES_DSN` 控制、未配置时 skip（`backend/tests/backend/conftest.py:115-153`）；本环境未确认 DSN。新增的 `sync_runs`、`personal_business_events`、`business_jobs`、`catalog_datasets`、archive 索引相关 PG 语义没有专门用例（`test_postgres_gate04.py` 只覆盖 merge 旧表）。建议 Lead 门禁确认 PG 是否实际运行，并补新增表的 PG contract 测试。
- **`backend/src/otakuneko_infrastructure/archive_index.py`（约 1000 行）**：仅审查接口/关键分支（构建、reader、lookup、ZIP 成员校验 `_is_safe_member/_validate_members`），未逐行核对 FTS 表达式、Reader 线程安全/连接生命周期、大文件性能与路径穿越边界。
- **`provider_management.py` 状态映射**：与契约表抽查一致，但 `available_actions` 的组合矩阵与失败态（job failed + 旧 ready + update_available 同时存在）未逐项穷举。
- **`catalog.py` 搜索配额/turn 轮转**：`_search` 的 `MAX_SOURCES/quota/turn` 细节只做了片段核对，未逐条对照契约（如 `partial` 在 local_preferred 本地已满时仍为 True 的语义、quota=0 source 不进 `skipped_sources`）。
- **前端 / MCP 工具 schema / harness 层**不在本 scope；`provider_directory.py`、`archive_url` 下载安全（重定向/大小/落盘）只做了接口级阅读。
- **旧迁移 0001-0012 全量列**与模型的一致性未审；本报告只核对了本批新增/重建表列（0013/0012）与 repository 消费字段。

---

## 自检记录（抽样文件:行 复核）

以下引用为本次审查中实际读取/检索确认过的位置（用于避免幻觉引用）：

1. `backend/src/otakuneko_services/account_sync.py:36-37,652-656,683-684` — 读取 640-704 段确认 `MAX_PAGES`、break 注释、重复 key 抛错
2. `backend/src/otakuneko_services/account_sync.py:762-768,770-836` — 读取 760-839 段确认 partial 返回、resolving 全量加载、finalize/complete
3. `backend/src/otakuneko_services/account_sync.py:503-534` — 读取 491-545 段确认事务 1 无锁、仅终态短路
4. `backend/src/otakuneko_services/media_merge.py:918,949-971` — 读取 900-1004 段确认 `allow_expired=operation is not None`、终态直接返回 receipt
5. `backend/src/otakuneko_services/archive_datasets.py:624-651,717-757` — 读取确认 `_run_job` 异常边界、`building` 视为 conflict；`343-356` 确认 `recover` 只重排 queued
6. `backend/src/otakuneko_infrastructure/repositories.py:569` — grep 确认 `LOWER(m.canonical_title) LIKE ?` 与未转义的 `%query%`
7. `backend/src/otakuneko_infrastructure/account_sync_repository.py:66-92,72,131-188` — grep/读取确认 `ON CONFLICT DO NOTHING` 与无状态条件更新
8. `backend/src/otakuneko_backend/http_api.py:757-761,776-796,1574-1592,2402-2413` — 读取确认 Idempotency-Key、本地 owner scope 注入、快照路由上下文
9. `backend/tests/backend/conftest.py:115-153` — 读取确认 PG fixture 无 DSN 时 skip
10. `backend/tests/backend/integration/test_collection_sync_resume.py:281-319` — grep 确认 `MAX_PAGES=1→还原` 的续传测试写法
