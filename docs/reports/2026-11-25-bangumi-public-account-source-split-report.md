# Bangumi 公开数据源与账户数据源独立化改造 — 实施报告

日期：2026-11-25
规格：用户提供的 P0–P6 计划（`docs/plans/2026-11-25-bangumi-public-account-source-split-contract.md` 为实现契约）
状态：P0–P6 已实施；独立 QA 验收 15/15 PASS；0 个阻塞缺陷。

---

## 1. 修改前后架构差异

### 改造前

```text
Provider "bangumi"（单一注册）
├── Source bangumi.api   ← 同一个数据源里混合了：匿名作品检索 + 账户 OAuth/Token 认证 + 收藏绑定/同步
└── Source bangumi.archive

AccountConnector / OAuth / 收藏同步 挂在 "bangumi.api" 这个数据源上；
前端把账户区块（BangumiAccountSection，705 行）嵌在同一个详情页，
Token 只存在于页面组件内存，后台任务无法稳定复用。
```

问题：公开能力与账户能力共享同一个数据源状态；关闭/停用公开源、凭据过期、账户解绑都会与公开检索的可用性相互纠缠；认证状态（是否已授权、凭据是否过期、最近测试结果）没有独立的、后端持久化的事实来源。

### 改造后

```text
Provider "bangumi"（身份命名空间不变）
├── Source bangumi.public   ← 匿名公开 API：lookup_search / lookup_detail，auth_kind=none
├── Source bangumi.account  ← 账户 API：account_connector only，auth_kind=account，
│                              account_capabilities（identity/collection/progress read + collection.write 声明为未实现）
└── Source bangumi.archive  ← 本地离线数据集（沿用既有安装/导入/生命周期）

共享：同一 BangumiHttpClient / Endpoint 定义 / 错误映射 / 超时；
隔离：认证上下文（逐请求 Authorization）、凭据生命周期、启用状态、
      连接测试记录（按 tenant+owner+source 持久化）、能力可用性、身份缓存。

Frontend → Application API → ProviderManager(DataSource Service) → Registry
Agent Core/Runtime → Media MCP → Catalog / Personal Library → DataSource Service
```

- `id == source_id`；列表只返回后端真实注册结果（`bangumi.public`、`bangumi.account`、`bangumi.archive`）。
- 明细/`authenticate`/`disconnect` 返回裸 `ProviderView`；列表返回 `{"items": [...]}`。
- `GET` 只读已记录状态，不做上游探测；`test_connection` 是唯一手动探测入口。

---

## 2. 实际修改模块及文件

> 说明：本工作区中该 DataSource 子系统整体仍为未提交新文件（`??`），因此"新增/修改"按功能归属列出，而非 Git tracked 状态。

### 后端 — 新增

| 文件 | 作用 |
|---|---|
| `backend/migrations/sqlite/0017_bangumi_source_split.sql` | 旧源重命名 `bangumi.api`→`bangumi.public`（幂等）；新建 `source_connection_tests`；`account_bindings.profile_json` |
| `backend/migrations/postgresql/0016_bangumi_source_split.sql` | 同上的 PostgreSQL 版本 |
| `backend/src/otakuneko_services/account_state.py` | 同步读模型：binding + 加密凭据引用 → `AccountBindingState`（连接状态/凭据状态/身份/方式/有效期），绝不返回 Token |
| `backend/src/otakuneko_services/source_connection_tests.py` | 连接测试记录模型（`untested/testing` 派生，`success/failed` 持久化） |
| `backend/src/otakuneko_infrastructure/source_connection_test_repository.py` | 按 `(tenant_id, owner_id, source_id)` 读写测试记录 |
| `backend/tests/backend/integration/test_bangumi_source_split.py` | 本次拆分的端到端验收测试（含 QA 补充的 timeout→504 用例） |

### 后端 — 修改

- `provider_contracts.py`：`SourceDescriptor` 增加 `auth_kind: none|account`、`account_capabilities`。
- `providers/bangumi/registration.py`：一次注册产出 `bangumi.public`（lookup，无凭据）与 `bangumi.account`（connector，无 lookup/importer）。
- `providers/bangumi/account_connector.py`：认证上下文逐请求构造；身份/档案读取；不持有全局 Authorization。
- `provider_settings.py`：`BANGUMI_PUBLIC_SCHEMA`（base_url/language）、`BANGUMI_ACCOUNT_SCHEMA`（空）；`BUILTIN_SOURCE_IDS` = public→account→archive。
- `provider_management.py`：ProviderManager 改为 source 中心；三个 view；`auth` 对象仅账户源；`last_test` 来自持久化记录；新增 `test_connection`/`authorize`/`authenticate`/`disconnect` 动作；能力清单真实标注（`collection.write` = `not_implemented`）。
- `account_sync.py`：`register_binding` 保持"先真实验证、后落库"；同一 binding 原地重授权；身份档案持久化。
- `catalog.py`：公开检索回退源改为 `bangumi.public`。
- `composition.py`：三个 source 默认值（public 跟随 `bangumi_enabled`，account 恒可用，archive 跟随既有开关）；OAuth/凭据库/账户状态读取装配。
- `provider_api.py`：新增动作路由与凭据头 `x-provider-credential`；错误映射补齐 `timeout/provider_timeout → 504`（QA 发现并修复）。
- `http_api.py`：`_bangumi_public_tool_gate` 改指 `bangumi.public`；OAuth 回调返回路径 `/console/settings/data-sources/bangumi.account`。
- 测试同步更新：`test_provider_api.py`、`test_provider_management.py`、`test_provider_management_http.py`、`test_provider_api_source_settings.py`、`test_data_source_switch.py`、`test_data_source_consistency.py`、`test_source_settings_*`、`test_bangumi_readonly.py`、`test_browser_agent_bangumi_tools.py`、`test_bangumi_agent_tools.py`、`test_stage04_provider_provenance.py`、`support/fake_account_sync.py` 等。

### 前端 — 新增

| 文件 | 作用 |
|---|---|
| `frontend/src/features/Integrations/BangumiPublicSourceDetail.tsx` | 公开 API 详情页：启用开关、手动"检查连接"、折叠高级配置；无任何账户内容 |
| `frontend/src/features/Integrations/BangumiAccountSourceDetail.tsx` | 账户 API 详情页：OAuth / Access Token 双模式、已连接身份与凭据状态、检查/重授权/解绑、账户能力 |
| `frontend/src/features/Integrations/BangumiCollectionSync.tsx` | 从旧 705 行组件拆出的收藏快照/预览/合并流程，折叠显示且仅在已连接时可用 |
| `frontend/src/features/Integrations/ProviderConfigurationForm.tsx` | schema 驱动的配置表单（secret 留空 = 不修改） |
| `frontend/src/app/console/settings/data-sources/bangumi.api/page.tsx` | 旧深链 → `bangumi.public` 客户端重定向 |

### 前端 — 修改 / 删除

- `DataSourceListPage.tsx`：仅渲染 `providerService.list()`；去掉"刷新"按钮与硬编码卡片；状态文案由后端 `auth.status`/资源状态驱动。
- `DataSourceDetailPage.tsx`：按 view 分派（`auth` → 账户页；`local_archive` → 原 Archive UI；其余 → 公开页）。
- `services/v2/providers.ts`：`last_test`、`auth` 类型与 `authenticate`/`disconnect`/`startAuthorization`；明细按裸 view 解析。
- `services/v2/accountSync.ts`：快照创建不再携带前端 Token（走后端已存凭据）。
- `dataSourceData.ts`：状态/凭据/方式/能力文案映射与路径常量。
- 删除 `BangumiAccountSection.tsx` 及其测试；旧 `/console/data`、`/console/settings/accounts`、`/console/integrations/mcp/media/providers/bangumi` 均重定向到 `bangumi.account`。

---

## 3. 数据源注册与认证契约

### 注册

| source_id | 名称 | kind | 能力 | 认证 |
|---|---|---|---|---|
| `bangumi.public` | Bangumi 公开 API | `online_api` | `lookup_search`、`lookup_detail` | 无（不读取/不发送凭据） |
| `bangumi.account` | Bangumi 账户 API | `online_api` | `account_connector`；声明 `account_capabilities` | `auth_kind="account"` |
| `bangumi.archive` | Bangumi Archive | `offline_archive` | 既有 dataset/local_search/media_lookup | 无 |

`ProviderView`（列表项/明细同形，明细为裸对象）：

```text
id == source_id, provider_id="bangumi", name, kind, builtin, registered,
enabled, configured, availability, summary, capabilities[], available_actions[], actions[],
detail_path, configuration_schema[], configuration{}, revision, last_test, description
last_test = {state: untested|success|failed, ok, error_code, message, checked_at}
账户源额外 auth = {
  required, status: disconnected|authorizing|connected|expired|invalid,
  methods[oauth|access_token], method, oauth_available, oauth_hint,
  binding_id, identity{display_name,username,avatar_url,external_account_id},
  credential_status: valid|expired|missing, credential_expires_at, last_checked_at,
  capabilities[{id,label,state: available|pending_authorization|requires_approval|not_implemented, note}]
}
```

### HTTP 动作（`POST /api/v2/catalog/providers/{id}/actions/{action}`）

- `enable`/`disable`/`configure`/`apply`：沿用原有 `SourceSettingsService`（MANAGE_SCOPE + revision CAS）。
- `test_connection`：public 用匿名低成本请求；account 用已存凭据 `verify_credential`。返回 `{ok,state,error_code,message,checked_at}` 并按 owner 持久化。超时/网络失败**不清除**有效凭据；明确 unauthorized 才把绑定标记为需重授权（显示"授权已过期"）。
- `authorize`：仅 `bangumi.account`。OAuth 三项配置齐全时返回 `{authorize_url}`；未配置返回 `409 action_unavailable` + "尚未配置 OAuth 应用"。
- `authenticate`：凭据经 `x-provider-credential` 头传入，body 可带 `expected_revision`。后端先调官方 `/v0/me` 验证真实身份，成功后才在同一 binding 上落库（`binding_id` 不变），响应与日志均不回显 Token；失败返回 `400 invalid_credential` / `502 provider_unavailable` / `504 timeout`，旧凭据保持有效。
- `disconnect`：撤销绑定、删除加密凭据、清除身份档案；不动本地收藏/媒体目录/Archive/本机登录。

---

## 4. 旧配置迁移方式

- sqlite `0017` / postgresql `0016`：把 `source_settings` 中 `bangumi.api` 行**重命名**为 `bangumi.public`（仅当目标不存在），随后删除残留的 `bangumi.api` 行 → 幂等，重复执行不产生重复记录。
- 公开检索配置（base_url/language）随行迁移；`bangumi.account` 使用新的空配置行。
- 旧页面内存中的 Token 不去恢复（无法安全迁移），用户需重新认证；已加密持久化的凭据与绑定保留，重启后账户连接状态可恢复（由 `account_bindings.profile_json` + `account_credentials` 恢复，无需请求上游）。
- 媒体条目身份与外部 Bangumi ID 不变（provider 命名空间仍为 `bangumi`，未改 `media_external_refs`）。
- 本地收藏、媒体目录、Archive 索引不受迁移影响（迁移只触达 `source_settings` / `source_connection_tests` / `account_bindings`）。
- 旧数据源入口与旧认证调用路径已删除，不保留双轨。

QA 在临时 SQLite 库上做了两次迁移重放验证：0001–0016 + 旧 `bangumi.api` 行 → 全量 migrate → 行被改名且 revision/配置保留、新表列/PK/CHECK 正确、`integrity_check` 通过；再次 migrate 为无操作；"两行同时存在"时保留 `bangumi.public` 并删除 `bangumi.api`。

---

## 5. 公开与授权请求的隔离机制

- `BangumiLookup`（public）不读取凭据、不注入 `Authorization`/`Cookie`；账户失效/停用/解绑都不影响匿名检索（有测试覆盖：无绑定、Token 过期、解绑后、公开源停用四种场景）。
- `BangumiAccountConnector` 在**每次请求**上构造 `Authorization: Bearer <credential>`，凭据是方法级临时参数，不做全局默认头 → 并发匿名+授权、不同 owner 并发均不串用（有并发双 Token 测试）。
- 账户状态按 `(tenant_id, owner_id)` 读取；凭据库为 AES-256-GCM 加密表，视图只暴露 `credential_status`/`credential_expires_at` 等脱敏字段。
- 账户源不依赖公开源启用状态，公开源也不依赖账户连接（`ProviderRegistry.is_enabled` 与 `account_connector` 保持源级独立）。
- Agent 侧：`bangumi.api` 工具仍为只读低风险；账户授权不改变任何工具审批策略；`collection.write` 目前无实现，动作入口直接拒绝（409 `action_unavailable`），未绕过审批。

---

## 6. OAuth 实际完成程度

已实现（代码级完整、可测试）：

- 后端授权事务：`/api/v2/auth/bangumi/start` 创建事务（owner 绑定、一次性、有效期），回调 `/api/v2/auth/bangumi/callback` 校验 state/事务并交换 code，获取 access/refresh token，验证身份后保存绑定；回调后返回 `/console/settings/data-sources/bangumi.account`。
- 刷新：`TokenRefresherPort` + 按账户加锁，刷新失败只更新该账户状态，不影响公开源。
- 入口可用性完全由后端配置决定：`oauth_available` 仅当 client_id/client_secret/redirect_uri 全部配置时为 true，否则前端主按钮禁用并提示"尚未配置 OAuth 应用"；`authorize` 动作返回 409，不做任何模拟。
- CSRF/state 不匹配、回调重放均有测试覆盖。

未完成（受外部配置限制）：**从未执行过真实 Bangumi OAuth 授权**——本机没有真实 OAuth 应用注册信息，未生成任何虚假 Client ID/Secret。真实授权链路属于"已实现但未验证"，见第 9 节风险。

---

## 7. 前端页面改造结果

- **数据源列表**：标题/副标题按规格；三行由后端注册结果生成，仅"名称 + 一行描述 + 关键状态 + 配置"；无"刷新"按钮、无硬编码卡片、不依赖颜色单独表达状态；账户已连接时显示 `已连接 @username`。
- **公开 API 详情**：`← 数据源` → 标题 + "提供在线作品检索及公开媒体信息。"；启用开关；分隔线；"连接状态"（默认"尚未进行连接测试"，手动"检查连接"，loading/成功/失败与最近检查时间）；分隔线；折叠"高级配置"（API 地址/语言，仅在展开且改动时出现保存/撤销）。页面不含任何账户/Token/OAuth/收藏绑定内容；加载时不会自动探测上游。
- **账户 API 详情（未连接）**："未连接账户 · 授权后可访问个人收藏及相关账户功能。"；`OAuth 授权` / `Access Token` 分段切换；OAuth 模式为官方授权跳转说明 + 主按钮（未配置时禁用 + 提示，无密码输入）；Access Token 模式为密码框（显示/隐藏）+ 官方获取链接 + "验证并连接"，错误就近展示，成功后清空输入；账户能力列表全部来自后端（未授权为"待授权"，未实现为"尚未实现"）。
- **账户 API 详情（已连接）**：头像/昵称/`@username · 已连接`；认证方式、凭据状态、授权有效期、最近检查时间；`检查连接` `重新授权` + 右对齐危险色`解除连接`（二次确认，文案明确不影响本地收藏/Archive/本机登录）；凭据过期显示"授权已过期"与重授权入口；能力状态徽标来自后端。
- **边界状态**：加载轻量提示、失败可重试；无测试记录显示"尚未检查"；无绑定显示"未连接账户"；网络失败与认证失效分别呈现；无静态假数据。
- **清理**：旧混合页面组件与测试删除；4 个旧深链重定向；列表/详情不再假设 `bangumi.api`。

---

## 8. 测试结果

环境：Windows；后端仅用 `backend/` 的 uv 环境（`uv run --locked`）；前端 pnpm。

| 检查 | 命令 | 结果 |
|---|---|---|
| 后端定向套件（QA 17 个文件） | `uv run --locked python -m pytest <provider/data-source/account 相关 17 文件> -q` | **EXIT 0**，213 passed，1 skipped（Postgres DSN 未设置） |
| 后端定向套件（Lead 复核 11 个文件） | 同上范围 `test_bangumi_source_split / test_provider_api / test_provider_management / test_provider_management_http / test_data_source_switch / test_data_source_consistency / test_account_credentials / contracts/test_providers / contracts/test_provider_registry_sources / unit/test_provider_settings / unit/test_provider_directory` | **EXIT 0**，91 passed |
| 新增拆分验收文件 | `pytest tests/backend/integration/test_bangumi_source_split.py` | **EXIT 0**，17 passed |
| Ruff（源码） | `uv run --locked python -m ruff check src` | **EXIT 0**，All checks passed |
| Ruff（src+tests） | `uv run --locked python -m ruff check src tests` | EXIT 1，2 项均为**未触碰的** harness 测试历史问题（`tests/harness/integration/test_p2_nonblocking.py:8` I001、`tests/harness/test_benchmark_harness.py:98` E501） |
| mypy | `uv run --locked python -m mypy src` | EXIT 1，23 errors / 9 files，全部既有基线（`repositories.py`、`business_jobs*`、`archive_*` 等），本次改动文件 0 新增 |
| 前端 Integrations | `pnpm test -- --run src/features/Integrations --pool=threads` | **EXIT 0**，8 files / 73 tests passed |
| 前端类型检查 | `pnpm exec tsc --noEmit` | EXIT 2 —— **唯一错误**在 `frontend/src/stores/useRunExecutionStore.bench.test.ts:34`，该文件为 14:41 由**并行无关工作**新建的未跟踪文件（本次改动前同一命令为 EXIT 0）；本次改动文件无类型错误 |
| SQLite 迁移重放 | 临时库应用 0001–0016 + 旧行 → migrate 两次 | PASS（改名、建表、profile_json、无重复、integrity_check ok） |

验收结论：用户 P0–P6 §七 的 15 条最终验收标准 **15/15 PASS**（独立 QA 逐条取证），0 个阻塞缺陷。QA 期间发现并修复 1 个契约偏差：`authenticate` 上游超时原返回 400，契约要求 504 —— 已补 `_status_for` 映射并新增测试 `test_authenticate_upstream_timeout_maps_to_504_and_keeps_existing_credential`。

### 未通过 / 未运行（NOT RUN）

- PostgreSQL 迁移执行：本机无 `OTAKUNEKO_TEST_POSTGRES_DSN`，只做了 SQL 与 SQLite 的对等审查。
- 真实 Bangumi OAuth 授权：无真实 OAuth 应用配置，禁止模拟。
- 任何真实 Bangumi 上游网络调用（公开检索/身份查询的实网验证）。
- 浏览器像素级视觉检查（无浏览器会话）；布局仅经组件测试与代码审查。

---

## 9. 尚未实现的能力、外部配置依赖与剩余风险

### 尚未实现（明确标注，不伪装为可用）

- **远程收藏/评分/观看进度写入**：本仓库不存在任何 Bangumi 远程写实现。账户能力 `collection.write` 在视图中为 `state=not_implemented`、文案"尚未实现"，前端显示为灰色；对应动作被拒（409 `action_unavailable`），不会向网络发送请求。截图中的"Agent 操作需审批"在该能力真正实现后才会出现。
- 账户能力列表额外包含一条 `account.identity.read`（"读取账户身份"）——它是已实现能力（`/v0/me`），因此比参考截图多一行，属有意保留。

### 外部配置依赖

- OAuth 需要 `OTAKUNEKO_BANGUMI_CLIENT_ID` / `OTAKUNEKO_BANGUMI_CLIENT_SECRET` / `OTAKUNEKO_BANGUMI_REDIRECT_URI`（三者同时配置且 redirect 为 HTTPS 或 loopback）；未配置时 OAuth 入口显式不可用。
- 账户凭据加密密钥：`OTAKUNEKO_ACCOUNT_CREDENTIAL_KEY` 或数据目录下 `credentials/account-credential.key`；缺失时账户功能返回 `credential_unavailable`（不会以明文降级）。

### 剩余风险

1. 账户 Token 由用户手动提供时无法验证其 scope，能力可用性以官方接口实测为界；仅声明已实现能力。
2. Postgres 迁移未执行（无 DSN），需在有 Postgres 的环境跑一次 `0016`。
3. 真实 OAuth 全链路未验证（无应用凭据）；协议流程仅由受控 mock 测试覆盖。
4. 后端 Agent 曾用编码不安全的批量替换损坏 10 个未跟踪测试文件的中文，已通过反解 CP936/UTF-8 双重编码 + 上下文修复恢复；QA 复核 82 个未跟踪 + 37 个修改的测试文件均为合法 UTF-8、无 U+FFFD、可编译，断言自洽。残留风险：极少数 mock 中文字符串为上下文重建而非字节级原文（仅用于自洽的假数据）。
5. 前端 `tsc` 当前因并行无关工作新建的未跟踪 bench 测试文件报错；那不是本次改动引入，也不建议由本次任务修改他人未完成的工作。
6. 契约文档 §5 的列表文案原为"作品检索与公开媒体信息"，按用户 P5.2 原文实现为"作品检索、公开作品信息"，并已同步修正契约文档该行。
