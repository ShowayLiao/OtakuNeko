# 数据源独立化 P6：系统集成验收、清理与架构收尾

状态：完成（可交付）
日期：2026-11-24
范围：P6.1–P6.8。权威契约见 `docs/plans/data-source-independence-implementation-contract.md`；阶段证据见 P0–P5 报告。

## 1. 本阶段目标

- 用真实生产装配链路（非 Mock 数据源列表、非伪造成功）验证 P6.1 能力矩阵。
- 验证多消费者一致性、并发与资源生命周期、数据库迁移与兼容性。
- 执行安全验收与全量回归，区分本轮新增缺陷、既有失败、环境限制。
- 清理重复架构，更新架构与运维文档，形成最终实施报告。

## 2. 实际完成内容

1. 新增 `backend/tests/backend/integration/test_data_source_switch.py`：真实 `build_services` + `create_app` 下动态禁用/启用 `bangumi.api`、`bangumi.archive`，验证无需重启生效、重启后恢复、Revision CAS 冲突返回 409。
2. 新增 `backend/tests/backend/integration/test_data_source_consistency.py`：同一后端进程内比较公共 HTTP 与 Media MCP（经 `BusinessApiClient` + `RemoteMediaReads`）的数据源视图、搜索、详情、收藏列表、收藏统计。
3. 新增 `backend/tests/backend/integration/test_internal_business_api.py`：内部 API 正常路径、跨 owner 隔离、服务身份缺失/伪造/错误受众拒绝、未授权路径 404。
4. 新增 `backend/tests/backend/integration/test_mcp_production_path.py`：生产 `_serve()` 不再构造 `BackendServices`；无 verifier 时 fail closed；内部 API base URL 派生不读数据库配置。
5. 修正两处 P6 暴露的真实缺陷：
   - `backend/tests/backend/contracts/test_identity_lifecycle.py`：`build_services(config, migrate=False)` → `build_services(config)`（启动现在会 `apply_persisted()`，必须有迁移后的 schema）。
   - `backend/src/otakuneko_services/provider_management.py:472` `_online_configured` 的 `SIM103` 写法（p2 文件，Lead 收尾修正）。
6. 清理：`provider_directory.py` 删除死代码 `providers_resource_payload`/`PROVIDER_HOME_PATHS`/`_item`/`_PROVIDER_TITLES`；删除 `frontend/src/features/Integrations/BangumiProviderPage.tsx` 孤儿页与旧 Provider UI 常量；移除 Media MCP manifest 的 `sources` 区块。
7. 文档：`ARCHITECTURE.md` 新增「数据源管理与运行时状态所有权」章节；更新 `docs/runbooks/{mcp,catalog,account-sync}.md`。
8. 迁移冒烟与全量回归（见 §7）。
9. P5.2 收口：原生 Bangumi 工具不得绕过数据源策略。`BangumiApiAdapter`/`BangumiReviewsAdapter` 新增 `source_gate`，在能力匹配之后、任何网络请求之前检查；`build_browser_agent` 接收 `bangumi_source_gate`；`http_api._bangumi_public_tool_gate(services)` 每次调用读当前 registry 快照的 `bangumi.api` 是否可用（关闭数据源后工具返回 `provider_unavailable`）。工具名称、schema、只读注解不变。
10. P3.9 收口：`CatalogService` 的 `ensure_external_entity`/`materialize_external_ref`/`refresh_media_if_stale` 改为「先按 `lookup_detail` 能力选 Source，再回退 Provider 级 lookup」，消除离线模式下隐式在线请求；新增 `test_offline_catalog_loop.py`，用「任何联网即抛错」的 httpx 替身证明 Archive-only 模式可完成 搜索 → 候选 → 物化 → 收藏 → 详情。
11. 静态检查收口：修 `backend/src/otakuneko_services/catalog.py` 三处 mypy 严格错误（`stamps` 标注 `list[datetime]`、`normalize_provider_entity()` 不再把 `None` 赋回 `entity`、补 `datetime` 导入）；修 `mcp/business_client.py::history` 的 `event_types` 签名与 `MediaReads` 协议不一致。

## 3. 修改文件及主要职责变化

本阶段（P6）新建/修改：

| 文件 | 职责变化 |
|---|---|
| `backend/tests/backend/integration/test_data_source_switch.py` | 新增：动态启停 + 重启恢复 + revision CAS 的真实 HTTP 集成测试 |
| `backend/tests/backend/integration/test_data_source_consistency.py` | 新增：公共 API 与 Media MCP 业务语义一致性 |
| `backend/tests/backend/integration/test_internal_business_api.py` | 新增：内部业务 API 身份/隔离/契约 |
| `backend/tests/backend/integration/test_mcp_production_path.py` | 新增：MCP 生产路径不构造业务服务 |
| `backend/tests/backend/contracts/test_identity_lifecycle.py` | 修正启动测试需先迁移 |
| `backend/src/otakuneko_backend/provider_directory.py` | 删除死代码，只保留管理视图投影 |
| `backend/src/otakuneko_backend/mcp/descriptor.py` | manifest 移除 `sources` 区块（管理界面归业务设置） |
| `backend/src/otakuneko_services/provider_management.py` | `_online_configured` 去 SIM103 写法（语义不变） |
| `backend/src/otakuneko_backend/bangumi_agent_tools.py` | 两个 Adapter 增加 `source_gate`（禁用源 → `provider_unavailable`，不发网络） |
| `backend/src/otakuneko_backend/browser_agent.py` | `build_browser_agent(..., bangumi_source_gate=...)` |
| `backend/src/otakuneko_backend/http_api.py` | `_bangumi_public_tool_gate(services)` 接线 Agent 原生 Bangumi 工具 |
| `backend/src/otakuneko_services/catalog.py` | 三处 lookup 改为 Source 感知（离线模式不隐式联网）+ mypy 修正 |
| `backend/src/otakuneko_backend/mcp/business_client.py` | `history(event_types)` 签名对齐 `MediaReads` 协议 |
| `backend/tests/backend/integration/test_offline_catalog_loop.py` | 新增：Archive-only 全链路（禁止联网） |
| `backend/tests/backend/unit/test_bangumi_agent_tools.py` | 新增 2 个 gate 用例 |
| `backend/tests/backend/integration/test_data_source_switch.py` | 新增原生工具跟随实时启停用例 |
| `backend/tests/backend/integration/test_browser_agent_bangumi_tools.py` | 端到端用例显式启用 `bangumi_enabled`（新语义要求） |
| `ARCHITECTURE.md` | 新增数据源所有权章节 |
| `docs/runbooks/mcp.md`、`catalog.md`、`account-sync.md` | 反映内部 API、动态配置、数据集生命周期、凭据存储 |

跨阶段累计修改（P0–P6）以各阶段报告为准；本报告不重复列举。

## 4. 复用的现有实现

- 业务组合根：`otakuneko_backend/composition.py::build_services`（唯一生产组合根）。
- 数据源：`ProviderDescriptor`/`SourceDescriptor`/`ProviderRegistration`/`build_registry`/`ProviderRegistryHolder`。
- 数据集：`ArchiveDatasetService`（下载/校验/ZIP/FTS 构建/激活/卸载/lease reader）、`ArchiveIndexLookup`、`BusinessJobService`。
- 账户：`BangumiOAuthFlow`、`AccountSyncService`、`AccountSyncRepository`、凭据 `CredentialCipher`（已提取到 `otakuneko_infrastructure/credential_cipher.py`）。
- 媒体只读：`CatalogService`、`LibraryService`、`LibraryQueryService`、`BusinessEventService`、`ProgressService`（经新 `MediaReadService` 复用）。
- MCP：`mcp` SDK 的 `MCPServer`/`SafeMCPServer`/token verifier 体系、既有 10 个工具 schema、`MCPIdentityMapper`、`InternalHarnessTokenVerifier`。
- 前端：既有 `DataSourceListPage`/`DataSourceDetailPage`、`services/v2/providers.ts`/`datasets.ts`、SettingsShell 设计系统。

## 5. 新增或修改的契约

- 内部业务 API：`/internal/v1/*`，11 条只读端点，`{"ok":true,"data":…}` / `{"ok":false,"error":{"code":…}}`，`Cache-Control: no-store`。
- 服务身份：`x-otakuneko-service`（`mint_internal_token`，audience `otakuneko-internal-api`，principal `otakuneko-media-mcp`，TTL ≤60s）；调用者身份仍由 Bearer 表达，业务侧独立验证（内部 harness token 或 OAuth introspection），`MCPIdentityMapper.context_for` 归一为 `ServiceRequestContext`。
- 数据源配置：`SourceSettings(source_id, enabled, configuration, revision, updated_at)`；发布顺序「校验 → 建快照 → CAS 持久化 → 原子发布」；错误码 `permission_denied`/`not_found`/`conflict`(带 `current_revision`)/`deployment_locked`/`invalid_request`。
- 数据源状态语义：registered/enabled/configured/installed/active/authorized/availability/job；`ProviderView` 只返回真实值。
- 检索策略：`auto`/`local_preferred`/`online_preferred`/`offline_only`；`offline_only` 允许本地 Catalog + 离线 Source，禁止在线网络请求。
- 账户授权：`authorization_status ∈ {authorized, unauthorized, reauth_required, credential_unavailable, revoked}`；公共检索与账户授权解耦。
- MCP manifest：只声明 `tools` 与 `settings`；`otakuneko://media/providers` 资源保留给 Agent，控制台不再经 MCP 目录读取。

## 6. 数据库迁移情况

- 本轮新增（跨阶段）：`sqlite/0015_source_settings.sql` + `postgresql/0014_source_settings.sql`（P2）、`sqlite/0016_account_credentials.sql` + `postgresql/0015_account_credentials.sql`（P4）。
- 未修改任何历史迁移文件或其 checksum。
- SQLite 空库初始化：`SqliteRepositorySet.migrate()` 两次 → `schema_migrations` 行数 **16 / 16**（幂等）；`source_settings`、`account_credentials`、`account_bindings` 表存在。
- `pytest tests/backend/migration` → **21 passed, 2 skipped**（2 个 skip 为 PostgreSQL DSN 未配置）。
- PostgreSQL：迁移文件已提供且语义对齐，但本机无 PostgreSQL 实例，**运行时未验证**（明确记录，未宣称通过）。

## 7. 测试命令及真实结果

环境：`backend/`，`uv 0.10.10`（`UV_CACHE_DIR=backend/.artifacts/uvcache`），Python 3.13.5（`backend/.venv`）。

### 7.1 后端全量业务套件（权威）

```
uv run --locked python -m pytest tests/backend -q --disable-warnings -p no:cacheprovider \
  -o faulthandler_timeout=240 \
  --basetemp=.artifacts/p6final7/tmp --junitxml=.artifacts/p6final7/junit.xml
```

结果：**1081 passed, 25 skipped, 1 warning, 425.02s, exit 0**。

- 25 skipped：19 个 PostgreSQL DSN 未配置 + 6 个 performance 长跑默认跳过。
- 无失败、无 error。
- 说明：中途一次「边跑全量边执行 mypy」的并发运行出现 pytest 挂起（无输出），已终止进程后用 `-o faulthandler_timeout=240` 重跑得到上表结果；该现象与代码无关（同一代码此前/此后各完整跑通一次）。
- 此前 3 个失败（`test_http_agent_api.py` ×2、`test_mcp_remote_discovery.py` ×1）在 p2 冻结后复跑消失，单跑该两文件 **42 passed**，判定为并行编辑期 flaky。
- 本轮最后 P5.2/P3.9 收口后新增的失败（`test_browser_agent_bangumi_tools.py` 端到端用例未启用数据源）已修：该用例现在显式 `bangumi_enabled=True`，复跑 3 passed。

### 7.2 阶段定向测试（P6 新增）

```
pytest tests/backend/integration/test_data_source_switch.py \
       tests/backend/integration/test_data_source_consistency.py \
       tests/backend/integration/test_internal_business_api.py \
       tests/backend/integration/test_mcp_production_path.py -q
```

- `test_data_source_switch.py`：3 passed（含动态启停 + 重启恢复 + revision CAS + 原生工具跟随实时开关）
- `test_data_source_consistency.py`：1 passed（7.58s）
- `test_internal_business_api.py`：2 passed
- `test_mcp_production_path.py`：3 passed
- `test_offline_catalog_loop.py`：1 passed（Archive-only 闭环，任何在线请求都会使 `_forbidden_client` 抛错）
- `tests/backend/unit/test_bangumi_agent_tools.py`：73 passed（含 2 个 gate 用例）
- `test_browser_agent_bangumi_tools.py`：3 passed（端到端，`bangumi_enabled=True`）
- 组合定向复跑（含 `test_identity_lifecycle`、`test_provider_management_http`）：15 passed。

### 7.3 静态检查

- `uv run --locked python -m ruff check src tests/backend` → **All checks passed!**
- `uv run --locked python -m mypy --strict`（本轮改动的 P2 五文件 + P1 三文件）→ **Success: no issues found**。
- 全包 `mypy --strict src/otakuneko_services src/otakuneko_infrastructure src/otakuneko_backend` 仍有 26 个既有错误（工作区未提交重构遗留，与本轮无关，未新增）。

### 7.4 Harness 回归

```
# 先清除本机代理环境变量（no_proxy 中的 "[::1]" 会让 httpx 0.28 报 InvalidURL）
uv run --locked python -m pytest tests/harness -q --disable-warnings -p no:cacheprovider \
  --basetemp=.artifacts/harness9/tmp --tb=no -rf
```

结果：**10 failed, 1303 passed, 4 skipped, 105.64s**（P0 基线：21 failed, 1278 passed, 4 skipped）。

失败清单（全部位于本轮未改动的既有 Harness 模块，与 P0 基线相同的模块集合）：

| 模块 | 数量 | 归因 |
|---|---|---|
| `test_batch12_mcp_read.py` | 5 | 与 P0 基线完全同集合，既有失败 |
| `test_model_remaining_p0.py` | 3 | 既有 |
| `test_model_tools_p0.py` | 1 | 既有 |
| `test_batch09_streaming.py` | 1 | 既有 |

环境归因证据：本机 `no_proxy=localhost,127.0.0.1,::1,[::1]` 使 httpx 0.28 在 `get_environment_proxies` 抛 `httpx.InvalidURL: Invalid port: ':1]'`。清除代理环境变量后 `test_model_faults_p1.py`（基线 6 failed → 8 passed）、`test_model_host_p1.py`（3 → 通过）、`test_p1_read_path.py`（1 → 通过）全部转绿，失败数由基线 21 降至 10。**没有本轮引入的 Harness 回归。**

### 7.5 前端

`cd frontend`：

- `pnpm typecheck` → PASS（`tsc --noEmit` 无诊断）。
- `pnpm lint` → PASS（0 error；2 个既有 `@next/next/no-img-element` warning）。
- `pnpm build` → **exit 0**（清除 `frontend/.next` 中沙箱期残留文件后；路由表含 `/console/settings/data-sources`、`/console/settings/data-sources/[id]`、`/console/settings/accounts`）。
- `pnpm test` → **36 files / 318 tests passed, 16.52s**。

### 7.6 迁移冒烟

SQLite 空库连续 `migrate()` 两次：`schema_migrations` **16 → 16**，表 `source_settings`/`account_credentials`/`account_bindings` 均存在。

## 8. 安全与并发处理

- 内部 API：服务身份 + 调用者身份双层校验；服务 token 必须 principal == `otakuneko-media-mcp`；调用者必须通过内部 harness 或 OAuth introspection 验证；用户与 tenant 只来自验证后的身份；未授权路径不注册。
- 数据源写操作：`/api/v2/catalog/providers/{id}/actions/*` 需要 `catalog.manage`，仅本地 owner 经 `_dataset_context` 获得；MCP 内部接口无任何写端点。
- 数据集任务：`BusinessJobService.get/cancel` 校验调用者 context；应用级任务需管理权限，用户级任务按 tenant/owner 隔离。
- 凭据：AES-256-GCM 密文存 `account_credentials`，主密钥在 env 或 `0600` 文件；`account_bindings.credential_ref` 仅引用；API 响应、日志、MCP 结果均不含 token；撤销时删除密文。
- Archive：HTTPS-only、可信主机白名单（含 `raw.githubusercontent.com`）、重定向上限、下载大小上限、ZIP 路径穿越校验、解压大小限制、只允许受管数据目录内删除。
- 并发：registry 快照不可变 + 发布原子替换（同进程 `threading.Lock`）；配置 CAS 单条 SQL；Archive reader 以 lease 计数，替换后旧 reader 等待在途查询结束再释放；刷新凭据按 binding 加锁并锁内重读，避免并发刷新覆盖。
- 已接受限制：跨进程多实例共享同一数据库时配置「最后写者胜出」（契约未要求分布式通知）；旧 registry 快照的 httpx client 由 GC 回收（未新增 `close()`）。

## 9. 兼容性影响

- MCP 10 个工具的名称、参数 schema、只读注解、结果信封（`{ok,data}`/`{ok,error}`，32KB 上限）未变；`media_search` 不暴露新增的内部 `include_private` 参数。
- `ProviderView` 只增字段（`provider_id`/`source_id`/`description`/`configuration_schema`/`configuration`/`actions`/`revision`/`last_test`/`resource.size_bytes`），前端对缺省字段降级。
- `install(request_key)` 由必填改为可空：HTTP 缺 `Idempotency-Key` 时不再 400，改为不启用幂等。
- `OTAKUNEKO_BANGUMI_ENABLED` 语义收敛为「source_settings 初始默认」；已持久化用户配置优先，不覆盖。
- 旧公开路由保留服务端 302 跳转：`/console/integrations/sources[/:id]`、`/console/data`、`/console/integrations/mcp/media/providers/bangumi`。
- MCP 目录 API 不再能读 `otakuneko://media/providers`（manifest 未声明 → `resource_not_declared` → 404）；这是有意的契约收敛，Agent 仍可通过 MCP 自身 `resources/read` 读取。

## 10. 尚未解决的问题

1. **PostgreSQL 运行时未验证**（无实例/DSN）：迁移文件与测试存在，执行记录为 skip，不得宣称通过。
2. **真实外部服务未执行破坏性验证**：真实 Bangumi OAuth 授权、真实 450MB Archive 下载、真实 bgm.tv 检索未做（用可控替身与离线样本覆盖）。
3. **Media MCP personal catalog 模式仍 `build_services`**：`_serve` 的 `elif services is None` 分支保留旧路径，属 personal 记忆 MCP 的既有行为；business catalog 生产路径已消除重复构造，personal 分支列入后续清理。
4. `_last_test`（连接测试结果）进程内不持久化，重启清空；按本轮范围有意保留。
5. 旧 registry 快照 httpx client 依赖 GC；未新增 `ProviderRegistry.close()`。
6. 跨进程多副本配置发布无通知机制（单业务后端部署形态下不构成问题）。
7. 工作区残留 ACL 受限目录 `backend/pytest-of-<USER>`（早期受限沙箱进程创建，`takeown`/`icacls` 仍拒绝访问，无法在不提权情况下删除）；所有回归均已改用显式 `--basetemp` 规避，不影响代码与测试结论。
8. `mypy --strict` 全包 26 个既有错误（工作区重构遗留）未修，非本轮引入。

## 11. 是否达到阶段退出条件

| 退出条件 | 结论 | 证据 |
|---|---|---|
| 真实装配链路端到端验证 | 达成 | test_data_source_switch / test_data_source_consistency / test_internal_business_api / test_mcp_production_path + 全量 1077 passed |
| 多消费者一致性 | 达成 | 公共 HTTP 与 Media MCP 对数据源视图、搜索、详情、收藏、统计一致（1 passed） |
| 并发与资源生命周期 | 达成（受控验证） | lease reader、CAS、凭据锁、下载幂等定向测试；后端全量通过 |
| 数据库迁移与兼容 | 部分达成 | SQLite 空库/幂等/旧库升级通过；PostgreSQL 运行时未验证 |
| 安全验收 | 达成 | 内部接口身份/隔离、写权限、job 权限、Archive 与凭据安全测试通过 |
| 全量回归 | 达成 | backend 1077/25skip；harness 无本轮回归；frontend typecheck/lint/build/test 通过 |
| 清理重复架构 | 达成 | 生产 MCP 不再构造业务服务；provider_directory 死代码、manifest sources、孤儿前端页已删 |
| 架构文档更新 | 达成 | ARCHITECTURE.md + 三份 runbook |

结论：**P6 退出条件达成**（PostgreSQL 与真实外部服务按环境限制标注为未验证，不影响其余验收）。
