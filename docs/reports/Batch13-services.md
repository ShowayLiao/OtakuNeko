# Batch13-services: Media MCP 受控本地写与 Personal MCP Agent 接入（Phase 1–4）

Date: 2026-11-30. Status: targeted validation PASS; full Batch13 gate NOT RUN.
Scope: ① 把本地 Library / Progress / Media Plan / Calendar 的增删改写操作作为
受控 MCP 工具开放给 Harness / Browser Agent；② 把一方 Personal MCP 的目标与日程
能力接入 Browser Agent。两者都复用现有 Business Service 的 ACL、revision、
owner 与幂等机制，不新增云端写入、不修改外部 Provider。

## 1. 结论

- Media MCP 新增 12 个受控本地写工具（Library/Progress 6 个 + Media Plan/Calendar
  6 个），目录从 12 个工具扩展到 24 个（10 读 + 2 sync + 12 写）。
- Media 写工具仅接受内部 Harness 写 grant（`library.item.write` /
  `progress.record.write` / `calendar.plan.write` / `calendar.event.write`），
  外部 OAuth 调用者保持只读。
- Personal MCP（`server_id = otakuneko-personal`）暴露 11 个目标/日程工具
  （6 读 + 5 写）。只有配置 `OTAKUNEKO_MCP_PERSONAL_URL` 与
  `OTAKUNEKO_MCP_INTERNAL_SECRET` 时，Browser Agent 才获得这些能力；每次派发
  前重新检查该一方 MCP 的启停状态。
- 写操作仍由业务 Service 执行 ACL、资源可见性、owner、revision 检查与幂等；
  MCP 层不持有业务状态，模型不能替换 principal、tenant 或 authorization scope。
- 无任何远端/云端写能力；`local_media_create` 仍为 deferred。

## 2. 主要变更

### Phase 1+2：Library / Progress 写工具

- `backend/src/otakuneko_services/contracts.py`：新增
  `LIBRARY_ITEM_WRITE_SCOPE`、`PROGRESS_RECORD_WRITE_SCOPE`（不属于
  `USER_SCOPES`，仅内部 Harness 写 grant 加入）。
- `backend/src/otakuneko_services/context.py`：`begin_idempotent_write`
  以 `internal_scope` 作为内部身份的会话替代；新增
  `_stable_idempotency_arguments`，在内部写路径中排除服务端计算的
  `expected_revision`，使读改写的重放识别为同一请求。
- `backend/src/otakuneko_services/library.py`、`progress.py`：写方法增加
  `internal_scope` 参数并传入幂等写入。
- `backend/src/otakuneko_services/local_writes.py`（新增）：共享用例，
  内部读改写（读取当前 revision、校验已有收藏、构造 patch/进度 payload）。
- `backend/src/otakuneko_services/media_reads.py`：新增
  `library_item_payload`、`progress_record_payload` 供 internal API 与 MCP 共用。
- `backend/src/otakuneko_services/media_merge.py`：sync 幂等写入传入
  `internal_scope`，与本地写路径共用稳定摘要规则。
- `backend/src/otakuneko_services/progress.py`：修复幂等重放结果缺少
  `kind` 判别字段导致的 `unsupported_progress_kind`。
- `backend/src/harness_adapters/business/definitions.py`：新增
  `BUSINESS_WRITE_CAPABILITIES`、六个能力定义与 wire schema；写能力为
  `WRITE`、`NO_RETRY`、`Idempotency.REQUIRED`、`SERIAL`，声明 approval
  policy ref（`library-item-write-v1`、`library-item-remove-v1`、
  `progress-record-write-v1`、`progress-record-delete-v1`）。
- `backend/src/harness_adapters/business/identity_mapping.py`：写能力只转发
  自身 grant；无委托写 scope 时拒绝。
- `backend/src/harness_adapters/business/bundles.py`：bundle 纳入写能力。
- `backend/src/otakuneko_backend/mcp/write_tools.py`（新增）：六个 MCP 工具
  与 scope 检查。
- `backend/src/otakuneko_backend/mcp/identity.py`：`WRITE_SCOPE_GRANTS`
  将工具 grant 映射为业务读/写 scope。
- `backend/src/otakuneko_backend/mcp/server.py`：`LocalLibraryWrites` 适配器、
  `create_mcp_app(..., writes=...)`、Local/Remote 装配。
- `backend/src/otakuneko_backend/mcp/business_client.py`：`RemoteLibraryWrites`。
- `backend/src/otakuneko_backend/internal_api.py`：六条内部写路由
  （`POST /library/items`、`/library/update`、`/library/remove`、
  `/progress/record`、`/progress/units`、`/progress/delete`）。
- `backend/src/otakuneko_backend/http_api.py`：内部路由按 HTTP 方法与路径映射
  工具 grant，并传入对应 `scope_grants`；GET 读路由不受影响。

### Phase 3：Media Plan / Calendar 写工具

- `backend/src/otakuneko_services/contracts.py`：新增
  `PLAN_WRITE_SCOPE = "calendar.plan.write"`、
  `CALENDAR_EVENT_WRITE_SCOPE = "calendar.event.write"`。
- `backend/src/otakuneko_services/calendar.py`：`MediaPlanService.create/update/
  delete`、`CalendarService.create_plan/update_plan/delete_plan`、
  `create_user_event/update_entry/cancel_entry` 增加 `internal_scope` 并传入
  幂等写入；`agent_proposal` / `confirm_proposal` 路径未改。
- `backend/src/otakuneko_services/local_writes.py`：新增
  `create_media_plan`、`update_media_plan`、`delete_media_plan`、
  `create_calendar_event`、`update_calendar_event`、`cancel_calendar_event`
  （读改写：先取当前 revision，再写入）。
- `backend/src/otakuneko_services/media_reads.py`：新增
  `media_plan_payload`、`calendar_entry_payload`。
- `backend/src/harness_adapters/business/definitions.py`：新增 6 个写能力
  （`plan_create/update/delete`、`calendar_create/update/cancel`）；approval
  refs 为 `media-plan-write-v1`、`media-plan-delete-v1`、
  `calendar-event-write-v1`、`calendar-event-cancel-v1`。
- `backend/src/otakuneko_backend/mcp/identity.py`：`WRITE_SCOPE_GRANTS` 增加
  calendar plan/event 两项（映射为 `calendar.read` + `calendar.write`）。
- `backend/src/otakuneko_backend/mcp/write_tools.py`：新增 `CalendarWrites`
  Protocol、`MCPCalendarWriteTools`、`register_calendar_write_tools`。
- `backend/src/otakuneko_backend/mcp/server.py`：`LocalCalendarWrites` 适配器、
  `create_mcp_app(..., calendar_writes=...)`、Local/Remote 装配；instructions
  更新为 catalog / Library / Media Plans / Calendar。
- `backend/src/otakuneko_backend/mcp/business_client.py`：`RemoteCalendarWrites`。
- `backend/src/otakuneko_backend/internal_api.py`：六条内部写路由
  （`POST /plans`、`/plans/update`、`/plans/delete`、`/calendar/events`、
  `/calendar/update`、`/calendar/cancel`）。
- `backend/src/otakuneko_backend/http_api.py`：POST path → calendar plan/event
  tool scope 映射与 `WRITE_SCOPE_GRANTS`。

### Phase 4：Personal MCP 接入 Browser Agent

- `backend/src/harness_adapters/personal_definitions.py`（新增，生成文件）：
  11 个 `CapabilityDefinition` 与 wire schema（6 读 + 5 写）。读能力
  `READ`/LOW/8 s/`READ_ONLY_RETRY`/`Idempotency.NONE`，scope 为
  `personal.goal.read` / `personal.schedule.read`；写能力
  `WRITE`/15 s/`NO_RETRY`/`Idempotency.REQUIRED`/`SERIAL`，scope 为
  `personal.goal.write` / `personal.schedule.write`，approval refs 为
  `personal-goal-write-v1`、`personal-schedule-write-v1`、
  `personal-schedule-cancel-v1`（取消 HIGH）。
- `backend/src/harness_adapters/mcp/provider.py`：修复 `_project_schema`，
  仅剥离 schema 注记而保留名为 `title` 等合法属性名。
- `backend/src/otakuneko_backend/config.py`：新增 `mcp_personal_url`
  与 `OTAKUNEKO_MCP_PERSONAL_URL` 校验（与内部 secret 成对配置，URL 规则沿用
  Media/Bangumi MCP）。
- `backend/src/otakuneko_backend/browser_agent.py`：新增
  `PERSONAL_MCP_SERVER_ID = "otakuneko-personal"`、`personal_mcp_descriptor`、
  `_personal_mcp_wiring`、写/读工具 grants、`FirstPartyMCPAvailabilityPolicy`
  映射与 `declared_mcp_bundles` 追加。
- `backend/src/otakuneko_backend/http_api.py`：`_FIRST_PARTY_MCP_IDS` 加入
  personal；`_build_mcp_catalog` 注册 personal descriptor 与内部 token；
  `resolved_agent_capabilities` 按启停剔除 personal 能力；
  `GET /api/v2/mcp/servers` 的 core 增加 personal 配置/服务 ID 字段。
- `backend/src/otakuneko_services/settings.py`：`agent_mcp_services` 默认值
  与允许的 f 方服务 ID 加入 `otakuneko-personal`。

### 测试与文档

- Phase 1+2 测试：`test_internal_local_writes.py`（新增）、
  `test_batch12_mcp.py` 写能力示例与写 grant、`test_mcp_transport_policy.py`
  timeout、`test_browser_agent_media_tools.py` 注入 `LocalLibraryWrites`。
- Phase 3 测试：`test_batch12_mcp.py` 增 6 个示例、
  `test_mcp_transport_policy.py` 增 6 项、`test_browser_agent_media_tools.py`
  注入 `LocalCalendarWrites`、`test_internal_local_writes.py` 新增
  plan/calendar 全链路测试。
- Phase 4 测试：`tests/harness/contracts/test_personal_mcp_capabilities.py`
  （live MCP 目录 pin + 11 能力 core 校验 + 元数据）与
  `tests/backend/unit/test_personal_mcp_wiring.py`（grants、descriptor、
  catalog）。
- 文档：`docs/compatibility/mcp-contract.md` §3/§7/§9.2/§10 与本报告新增
  §11（Personal MCP）；`ARCHITECTURE.md` Media MCP 语义与 Personal MCP 边界。

## 3. 验证记录

环境：`backend/.venv`，Python 由 `uv run --locked` 启动；HEAD 基线
`bcade8b`，工作树包含本次及既有未提交改动。受限沙盒下 `uv sync --locked`
因 uv 缓存权限失败，已用完整访问权限重跑成功（Resolved 55 / Checked 52）；
本记录中的 Python 验证均来自 `backend/.venv`。

| 命令 | 结果 |
|---|---|
| ruff（Phase 1+2：20 个改动文件；Phase 3：16 个文件；Phase 4：6 个源文件 + 测试） | PASS（All checks passed） |
| mypy（Phase 1+2：16 个源文件；Phase 3：12 个源文件；Phase 4：6 个源文件） | PASS（no issues in 12/16/6 files） |
| `pytest tests/backend/integration/test_internal_local_writes.py`（Phase 1+2） | PASS（3 passed, 1.21s） |
| `pytest tests/harness/contracts/test_batch12_mcp.py tests/harness/contracts/test_native_tool_bundles.py tests/backend/unit/test_mcp_transport_policy.py tests/backend/contracts/test_internal_mcp_identity.py` | PASS（52 passed, 1.43s） |
| `pytest tests/backend/integration/test_browser_agent_media_tools.py` | PASS（2 passed, 10.41s，真实 loopback MCP 全链路） |
| `pytest tests/backend/contracts/test_library_progress.py tests/backend/integration/test_media_merge.py` | PASS（24 passed, 7.65s） |
| `pytest tests/backend/integration/test_collection_sync_batch_import.py tests/backend/unit/test_collection_sync.py` | PASS（12 passed, 61.95s） |
| `pytest test_internal_local_writes.py test_batch12_mcp.py test_mcp_transport_policy.py`（Phase 3） | PASS（44 passed, 1.57s） |
| `pytest tests/backend/integration/test_browser_agent_media_tools.py`（Phase 3 后） | PASS（2 passed, 9.75s） |
| `pytest tests/harness/contracts/test_personal_mcp_capabilities.py tests/backend/contracts/test_mcp_projection.py tests/harness/contracts/test_batch12_mcp.py` | PASS（19 passed, 0.80s） |
| `pytest tests/backend/unit/test_personal_mcp_wiring.py` | PASS（3 passed, 0.82s） |
| `pytest tests/backend/integration/test_browser_agent_bangumi_tools.py ... test_browser_agent_media_tools.py ... test_mcp_catalog.py ... test_provider_settings.py` | PASS（39 passed, 35.06s） |
| `pytest tests/backend/integration/test_mcp_directory_api.py tests/backend/integration/test_mcp_production_path.py` | PASS（14 passed, 33.78s；修复 Phase 4 新增 core 字段与 create_mcp_app 假签名后） |
| 最终 ruff（本轮全部改动 30 个文件，含测试） | PASS（All checks passed） |
| 最终 mypy（22 个改动源文件） | PASS（no issues found in 22 source files） |
| 最终关键测试组（personal capabilities + personal wiring + internal local writes + batch12 mcp + mcp directory + mcp production path） | PASS（33 passed, 35.15s） |
| `pytest tests/backend/integration/test_mcp_catalog_service.py tests/backend/integration/test_mcp_production_path.py tests/backend/integration/test_mcp_internal_harness.py tests/backend/acceptance/test_personal_standalone.py` 等 | 部分 PASS；真实 PostgreSQL 用例 SKIP；含 3 个 Phase 4 签名/字段断言失败，修复后定向重跑 PASS |
| `uv run --locked python -m mypy src`（全量） | FAIL：23 errors / 9 files，均位于未改动文件（repositories.py、business_job_repository.py、archive_dataset_repository.py、repository_sets.py、archive_index.py、business_jobs.py、archive_datasets.py、interest_foundation.py），为既有基线问题 |
| `uv run --locked python scripts/check_backend.py --work-package Batch13-services` | NOT RUN：脚本尚无 Batch13-services 工作包注册 |
| `uv run --locked python scripts/check.py --batch Batch13` | NOT RUN：计划文件中的 Batch13 门禁尚未接入本切片 |

补充说明：测试临时目录使用 `-p no:cacheprovider --basetemp=.artifacts/...`
是因为工作区存在权限拒绝的既有 pytest 目录（`backend/pytest-of-<USER>`）。

## 4. 安全与契约决策

- 内部身份写幂等：`begin_idempotent_write` 要求 user principal 具备
  session_ref，否则必须 `auth_method=="internal_harness"` 且
  `internal_scope` 属于可信 context scopes。写工具使用专属
  `internal_scope`，不新造确认协议，也不绕过 Service ACL。
- 审批：写工具非 READ，Harness Policy 默认要求用户审批；缺少
  `approval_policy_ref` 会被拒绝。MCP 参数不携带审批事实。
- 读改写：`expected_revision` 由服务端内部读取，模型不可传入；冲突返回
  `revision_mismatch` 与当前 revision。
- 幂等：同 key 同 digest 返回已存 receipt；不同 digest 拒绝
  （`request_key_reused`）。内部写路径摘要忽略服务端计算的
  `expected_revision`，避免重放被误判。
- 外部边界：写 grant 只发给内部 Harness token；外部 OAuth 调用者只读；
  MCP 目录/输入 schema 在每次调用前由客户端 pinning 校验。
- 计划/日历语义：只暴露「已确认 user_event / plan」的受控写；Agent 提议
  （`agent_proposal` + `confirm_proposal`）路径要求 delegation，本轮不开放；
  Harness 审批视作用户对写操作的确认。
- Personal MCP：11 个能力按目标/日程、读/写拆分；写能力是逐次审批的本地
  owner 写入，`operation_key`/`expected_version` 由工具 schema 强制；
  内部 token 的 audience 为 Personal MCP URL，TTL ≤ 300 s；目录和 schema
  由 `harness_adapters/personal_definitions.py` 静态 pin。

## 5. 已知限制与后续

- `local_media_create` 仍 deferred（`create_local_media` 尚无
  `internal_scope` 路径）；HTTP `POST /api/v2/library/media` 仍是其可信
  写入口。
- Personal MCP 本轮只接入 Browser Agent 与 MCP 目录（含独立启停），**未新增**
  目标/日程管理页面；如需要，另行实现 `frontend/src/services/v2/personal.ts`
  的目标/日程 API 与设置页 tab。
- 计划/日历的 Agent 提议（`agent_proposal`）与用户确认链尚未开放为工具。
- 全量 `mypy src` 的既有基线错误未在本切片处理。
- 未运行真实外部 Provider 写（本切片无此类能力）；未验证真实 OAuth
  客户端兼容性（沿用 Batch12 结论）。
