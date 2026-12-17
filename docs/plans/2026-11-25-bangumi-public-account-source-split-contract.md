# Bangumi 公开数据源 / 账户数据源拆分：实施契约

状态：实施中（2026-11-25）。本文件是本次改造的唯一接口契约，实现方不得自行改变 §5/§6 的字段语义；需要变更时先报告 Lead。
相关文档：`docs/plans/data-source-independence-implementation-contract.md`（上一轮数据源独立化，已实现）、`docs/plans/2026-11-23-data-source-management-contract.md`。
用户验收基线：4 张目标界面截图（数据源列表 / Bangumi 公开 API / Bangumi 账户 API 未连接 / 已连接）。

## 0. 目标

把当前单一混合数据源 `bangumi.api`（公开检索 + 账户 OAuth/Token + 个人收藏同步）拆成两个独立注册的在线数据源，保留 `bangumi.archive`：

```text
Provider: bangumi                       # 作品身份命名空间不变
├── Source: bangumi.public   priority 100  auth none     lookup_search + lookup_detail
├── Source: bangumi.account  priority 110  auth account  account_connector（独立认证状态）
└── Source: bangumi.archive  priority 200  auth none     现有 Archive 生命周期不变
```

硬约束（用户计划 P0–P6）：后端是注册/能力/配置/认证状态的唯一事实来源；前端不硬编码卡片或能力；公开源不读凭据、不带 Authorization、不因账户失效而不可用；两个在线 Source 共用底层 HTTP client，但认证上下文、启用状态、连接测试记录、能力可用性、身份缓存完全隔离；禁止用全局默认 Authorization Header 实现认证（凭据仅按请求传入）；不新增未实现的能力为「可用」；不长期保留新旧双轨；不修改无关 Core/Runtime/Journal。

## 1. SourceDescriptor 与注册模型扩展

`backend/src/otakuneko_services/provider_contracts.py`：

- `SourceDescriptor` 增加两个可选字段：
  - `auth_kind: Literal["none", "account"] = "none"`
  - `account_capabilities: tuple[str, ...] = ()`
- 校验：`auth_kind == "account"` 时 `account_capabilities` 非空；非 account 时为空；`source_id` 仍以 `provider_id + "."` 开头；`auth_kind == "account"` 的 source 必须注册 `account_connector` 实现。
- `account_capabilities` 允许值（Literal）：`"account.identity.read"`, `"collection.read"`, `"progress.read"`, `"collection.write"`。本期只声明：identity.read / collection.read / progress.read / collection.write（write 由后端标记为未实现）。
- 现有 `SourceCapability`（lookup_search/lookup_detail/catalog_import）语义不变；provider 级 `ProviderCapability` 不变（`account_connector` 仍在 provider 级声明与实现校验）。

`backend/src/otakuneko_infrastructure/providers/bangumi/registration.py`：

- 常量 `PUBLIC_SOURCE_ID = "bangumi.public"`、`ACCOUNT_SOURCE_ID = "bangumi.account"`。
- `register()` 返回 `ProviderRegistration(descriptor, lookup=..., account_connector=..., sources=(public, account))`：
  - public：`SourceDescriptor(source_id="bangumi.public", provider_id="bangumi", kind="online_api", capabilities=("lookup_search","lookup_detail"), priority=100, label="Bangumi 公开 API", auth_kind="none")`，绑 `BangumiLookup`。
  - account：`SourceDescriptor(source_id="bangumi.account", provider_id="bangumi", kind="online_api", capabilities=(), priority=110, label="Bangumi 账户 API", auth_kind="account", account_capabilities=(...四人))`，只绑 `BangumiAccountConnector`，不得绑定 lookup/importer。
- Archive 仍由 `composition._archive_source_registrations()` 追加，`bangumi.archive` 的 id/生命周期/下载索引逻辑不变（priority 200）。
- `BangumiLookup` 保持零凭据（现状已满足：只发 User-Agent/Accept）。`BangumiAccountConnector` 保持按请求构造 `Authorization: Bearer`，不得写入共享 client 默认 header。

## 2. 配置、启用状态与迁移

`backend/src/otakuneko_services/provider_settings.py`：

- Schema：
  - `BANGUMI_PUBLIC_SCHEMA`：`source_id="bangumi.public"`，字段沿用旧 `bangumi.api`（`base_url` https 且 host `api.bgm.tv`，默认 `https://api.bgm.tv`；`language` 可选）。
  - `BANGUMI_ACCOUNT_SCHEMA`：`source_id="bangumi.account"`，无用户可配置字段（账户源复用部署级 base_url），仍提供 schema（空字段列表）。
  - `BANGUMI_ARCHIVE_SCHEMA` 不变。
- `BUILTIN_SOURCE_IDS` / `BUILTIN_SOURCE_SCHEMAS` 更新为三者；顺序 public → account → archive。
- composition `source_defaults`：`bangumi.public` enabled=`config.bangumi_enabled`；`bangumi.account` enabled=True；`bangumi.archive` enabled=`config.bangumi_enabled`。
- 迁移（SQL migration，幂等）：
  - `source_settings` 行 `bangumi.api` → `bangumi.public`（保留 enabled/configuration/revision/updated_at；若两行同时存在以既有行优先并删除旧行）。新 migration 编号 = 当前 sqlite 0016 / postgres 对应最大号 +1。
  - 旧 `bangumi.api` 的 token 从未持久化，无需迁移；`account_bindings` 以 provider=`bangumi` 为键，保持不变即可继续使用。

## 3. 注册表与组合根

- `ProviderRegistry`：`enabled_source_ids` 由 settings 计算，包含三个 source id；保留现有语义（显式模式；disabled source 不出现在 `enabled_sources()`；`is_enabled(provider_id)` 对声明 account_connector 的 provider 保持可用，以便公开源停用后账户源仍可工作）。
- `composition._build_snapshot()` / `build_services()`：注入 public/account/archive 三个 source；`authorizable` 仍为 `{"bangumi"}`（仅当 OAuth 客户端配置齐全时）。
- `ProviderManager` 新增依赖（由 composition 注入）：`oauth_configured: bool`、账户状态读取（绑定/身份）、连接测试记录存储。不得让 `otakuneko_services` 依赖 MCP/Agent。
- `catalog.py` 中 `_source_for()` 的 fallback 字符串 `f"{provider_id}.api"` 改为 `"bangumi.public"`（或按 source 注册信息推导）；`_searchable_sources()` 仍只使用 `capability="lookup_search"` 的 enabled source，账户源不具备该能力，天然不参与普通检索。
- `http_api.py` `_bangumi_public_tool_gate` 的 `registry.source("bangumi.api")` 改为 `"bangumi.public"`。
- `bangumi_agent_tools` 的 `bangumi.api` capability 仍为公开只读工具，行为不变。

## 4. 账户认证 / 凭据 / 身份（复用现有基础设施）

现有能力已具备，本期只做拆源与状态暴露，不重建：
- 凭据：`AccountCredential` + `AccountCredentialStore`（AES-256-GCM，`account_credentials` 表）+ `AccountSyncService`（verify→persist、绑定、刷新锁、撤销）。
- 契约要求：
  1. Token 认证必须调用官方身份接口验证（现有 `connector.verify_credential`），失败不得覆盖既有有效凭据；成功才持久化；后端任何响应都不回传完整 Token；Token 不入 URL/日志/Journal。
  2. `authenticate` 重复调用（重新授权）在**同一 binding** 上原地更新凭据与身份档案，binding_id 不变；凭据保存失败时旧凭据保持有效。
  3. OAuth 可用性由后端配置决定：`OAuthClient` 齐全 → `oauth_available=true`；否则 `false`，并在详情返回 `oauth_hint="尚未配置 OAuth 应用"`。禁止模拟 OAuth 成功。
  4. 解除连接：撤销绑定（`revoke_binding`）+ 删除凭据 + 清除身份档案；本地收藏/媒体库/Archive/本机登录不受影响。
  5. 账户身份（昵称/用户名/头像）在授权成功时从官方 `/v0/me` 取得并**持久化到绑定行**（新增 `profile_json` 列或等价实现），详情查询不实时访问上游。
- 新增持久化（SQL migration，与 §2 同一或相邻编号，sqlite + postgres 双份）：
  - `source_connection_tests(tenant_id, owner_id, source_id, state, error_code, message, checked_at)` 主键 `(tenant_id, owner_id, source_id)`；state ∈ `success|failed`（`untested/testing` 是读取时派生，不落库）。
  - `account_bindings` 增加 `profile_json TEXT NULL`（JSON object 或 NULL）。

## 5. Provider 视图（列表 / 详情）

现有字段全部保留（`id,name,provider_id,source_id,kind,builtin,registered,enabled,configured,availability,summary,capabilities,available_actions,actions,resource,job,detail_path,configuration_schema,configuration,revision,last_test,description`）。要点：

- 列表按 source 返回三条（顺序 public → account → archive，按 priority 排序），`id == source_id`，`detail_path = "/console/settings/data-sources/{source_id}"`。
- `name`：`Bangumi 公开 API` / `Bangumi 账户 API` / `Bangumi Archive`。
- `summary`：公开 = `作品检索、公开作品信息`；账户 = `个人收藏、观看进度及账户授权访问`；Archive 沿用现值。（文案以用户 P5.2 原文为准。）
- `last_test` 扩展为：
  ```json
  {"state": "untested|testing|success|failed", "ok": true, "error_code": null, "message": null, "checked_at": "2026-11-25T05:00:00Z"}
  ```
  首次访问无记录时 `state="untested", ok=null, checked_at=null`。`testing` 仅在后端测试进行中可能出现（可只在 POST 响应使用）。GET 绝不探测上游。
- 账户源额外字段（其他源为 `null`）：
  ```json
  "auth": {
    "required": true,
    "status": "disconnected|authorizing|connected|expired|invalid",
    "methods": ["oauth", "access_token"],
    "oauth_available": false,
    "oauth_hint": "尚未配置 OAuth 应用",
    "binding_id": "acctbind_...",
    "identity": {"display_name": "Bangumi 用户", "username": "username", "avatar_url": null, "external_account_id": "12345"},
    "method": "oauth|access_token",
    "credential_status": "valid|expired|missing",
    "credential_expires_at": "2026-12-01T00:00:00Z",
    "last_checked_at": "2026-11-25T05:00:00Z",
    "capabilities": [
      {"id": "collection.read", "label": "读取个人收藏", "state": "available|pending_authorization|requires_approval|not_implemented", "note": null},
      {"id": "progress.read", "label": "读取观看进度", "state": "...", "note": null},
      {"id": "collection.write", "label": "修改收藏及评分", "state": "not_implemented", "note": "尚未实现"}
    ]
  }
  ```
  - status 派生：无活动绑定 → `disconnected`；绑定 authorized → `connected`；`reauth_required` 或凭据过期 → `expired`；revoked/unauthorized → `invalid`。
  - 能力 state：已连接且已实现 → `available`；未连接 → `pending_authorization`；未实现 → `not_implemented`（note `尚未实现`）。`collection.write` 本期恒为 `not_implemented`（后端无远程写入实现，不得声明可用）。
  - `identity` 为用户本人数据（非凭据），可为 `null`。
- `capabilities`（旧字段）保持兼容：公开源 `["media_lookup"]`，账户源 `[]`（账户能力只在 `auth.capabilities` 中表达），Archive 不变。
- `configuration`/`configuration_schema`：公开源返回 base_url/language schema；账户源空 schema；Archive 不变。

## 6. HTTP API（`/api/v2/catalog/providers`，均要求 Manage scope；id 参数为 source_id）

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/v2/catalog/providers` | `{"items":[view…]}` |
| GET | `/api/v2/catalog/providers/{source_id}` | view 本体（保持现有裸对象形状，不新增包装） |
| GET | `/api/v2/catalog/providers/{source_id}/configuration` | 现有形状保留 |
| POST | `/api/v2/catalog/providers/{source_id}/actions/{action}` | 统一动作入口 |

允许的 action：
- `enable` / `disable` / `configure` / `apply`：现有字段与 revision 语义不变（`expected_revision` 乐观锁）。
- `test_connection`：无 body。public 用匿名真实公开接口探测（不带凭据、不写远端）；account 用当前 owner 有效凭据调用身份接口校验。返回 `{"ok":bool,"state":"success|failed","error_code":null|str,"message":null|str,"checked_at":iso}`，并持久化测试记录；GET 不触发。
- `authorize`（仅 `bangumi.account`，且 `oauth_available=true`）：返回 `{"authorize_url": "https://..."}`；不可用时 `409 action_unavailable`，message 明确 `尚未配置 OAuth 应用`。
- `authenticate`（仅 `bangumi.account`）：凭据经 `x-provider-credential` 请求头传入（与现有 account-bindings 约定一致），body 可为 `{}` 或 `{"expected_revision": n}`。成功返回 view 本体（含真实 identity，status=connected，与 GET detail 同形），失败：`400 invalid_credential` / `502 provider_unavailable` / `504 timeout`，且不改变既有有效凭据。响应与日志绝不回显 Token。
- `disconnect`（仅 `bangumi.account`）：无 body，撤销当前 owner 活动绑定。返回 view 本体（status=disconnected）。

错误映射沿用 `provider_api._status_for`；新增错误码需在其中登记（409：`oauth_unavailable`/`action_unavailable`；401：认证失败用 400+`invalid_credential` 以避免前端误判登录态）。

现有 `/api/v2/account-bindings*` 与 `/api/v2/auth/bangumi/start|callback` 保留（内部仍被 Agent/同步使用）；前端数据源页面认证一律走 §6 动作，不再用 account-bindings 做绑定/撤销。例外：个人收藏同步（快照/合并）继续调用 `/api/v2/account-bindings/{binding_id}/snapshots`，且必须省略 `x-provider-credential`（使用后端已存凭据）。OAuth 回调返回页改为 `/console/settings/data-sources/bangumi.account`。

## 7. 连接测试语义

- public：`lookup_source("bangumi.public").search(query="")` 类低成本真实请求；失败区分 `unavailable|timeout|rate_limited|invalid_response`；不修改远端数据。
- account：`connector.verify_credential` + 身份校验；`unauthorized` → 记录 failed 并把绑定标记 `reauth_required`（状态变 expired）；`timeout|unavailable|rate_limited` → 仅记录 failed，**不得**清除/降级有效凭据。
- 记录键 `(tenant_id, owner_id, source_id)`；页面 GET 只读记录。

## 8. 前端契约

路由不变：`/console/settings/data-sources`、`/console/settings/data-sources/[id]`。

### 8.1 列表页
- 标题 `数据源`，副标题 `管理作品检索、个人收藏及外部数据连接。`
- 仅渲染后端返回的三条（不硬编码）。每行：名称 + 一行描述（后端 summary）+ 状态文本 + `配置` 按钮（跳 detail_path）。
- 状态文本：public —— `已启用`/`已停用`；account —— `已连接`（可附 `@username`）/`未连接账户`/`授权已过期`/`授权无效`；archive —— 沿用现有 `resourceStatusLabel` 语义（未安装/已启用…按实际）。
- 不使用仅靠颜色表达状态；不显示冗长 API 说明；不新增独立 Bangumi 登录入口；无数据源时显示正常空状态；移除顶部 `刷新` 按钮。

### 8.2 Bangumi 公开 API 详情页
- `← 数据源` 返回；标题 `Bangumi 公开 API`；描述 `提供在线作品检索及公开媒体信息。`
- 「启用数据源」区块：开关 + `允许通过 Bangumi 检索作品信息`（Toggle 立即生效）。
- 分隔线；「连接状态」区块：`检查连接` 按钮 + 状态文案（未测试：`尚未进行连接测试`；成功：`连接正常`+最近检查时间；失败：`连接失败：{message}`）；按钮加载态 `检查中…`；点击后显示结果与时间；页面加载绝不自动探测。
- 分隔线；「高级配置」折叠区（默认收起）：展开后显示配置表单（base_url/language）+ 保存/撤销（仅展开且修改时才出现保存/撤销），沿用现有 AdvancedSettingsDisclosure 与 providerService.applyConfiguration 语义。
- 页面完全不出现账户/Token/OAuth/收藏绑定内容；移除原顶部 `刷新`。

### 8.3 Bangumi 账户 API 详情页
- 标题 `Bangumi 账户 API`；描述 `连接账户，管理个人收藏及观看进度。`（未连接）或 `连接账户，管理个人收藏及观看进度。`
- 「账户连接」区块：
  - 未连接：`未连接账户` + `授权后可访问个人收藏及相关账户功能。`；认证方式分段控件 `OAuth 授权` / `Access Token`（默认 OAuth；OAuth 不可用时默认 Access Token）。
    - OAuth：说明 `前往 Bangumi 完成账户授权，无需在 OtakuNeko 中输入账户密码。` + 主按钮 `连接 Bangumi 账户`（跳 authorize_url）；不可用时按钮禁用并显示 `尚未配置 OAuth 应用`。
    - Access Token：密码输入框（显示/隐藏切换）、官方 Token 页链接（`https://next.bgm.tv/demo/access-token`）、主按钮 `验证并连接`；错误在输入区附近展示；成功后清空输入且永不回显历史 Token。
  - 已连接：头像（无头像用占位图标）+ 真实昵称 + `@username` + `已连接`；信息行 `认证方式`（OAuth 2.0 / Access Token）、`凭据状态`（有效/已过期）、`授权有效期`（有 expires_at 显示实际值，否则 `根据实际凭据显示`）、`最近检查时间`（无则 `尚未进行连接测试`）；按钮 `检查连接`、`重新授权`，危险操作 `解除连接` 右对齐并二次确认（简单确认，可用原生 confirm 或轻量内联确认）。
  - 凭据过期/失效：卡片顶部显示 `授权已过期`/`授权无效`，主入口变为 `重新授权`（重新进入认证方式选择）。
- 「账户能力」区块：完全由 `auth.capabilities` 渲染（label + state 文案：available→`可用`，pending_authorization→`待授权`，requires_approval→`Agent 操作需审批`，not_implemented→`尚未实现`）；未实现能力不得显示为可用。
- 底部提示（未连接时）：`连接 Bangumi 账户不会改变 OtakuNeko 的本机登录状态。`
- 已连接时保留现有「个人收藏同步/快照/合并」功能入口：以折叠区 `个人收藏同步` 形式置于账户能力之后（默认收起，功能与现有 BangumiAccountSection 一致，但凭据来自后端绑定，不再要求页面内输入 Token）。删除 705 行旧组件中与「凭据仅在页面内存」相关的说明与实现。
- 加载/异常：骨架或轻量 loading；请求失败普通错误态 + `重试`；网络失败与授权失效文案区分；禁止静态 fixture 伪造成功；每种边缘状态不单独建页。

### 8.4 服务层
`frontend/src/services/v2/providers.ts`：保留现有方法；新增
- `testConnection(id)` 返回值扩展 `{ok,state,error_code,message,checked_at}`；
- `authenticate(id, token)` → POST actions/authenticate（header `x-provider-credential`）；
- `disconnect(id)` → POST actions/disconnect；
- `startAuthorization(id)` → POST actions/authorize → `{authorize_url}`。
`types.ts`/`dataSourceData.ts` 同步扩展类型与 label 映射；`supportsAccountConnection`/`BANGUMI_API_PATH` 等旧硬编码常量按新 source_id 修正或删除。

### 8.5 视觉
沿用现有 Settings/MCP 页面：主题变量、标题+返回、统一字号/按钮高度/圆角/边框；页面背景干净，不大面积灰卡；不堆叠卡片；普通按钮轻边框、主认证按钮主题主色、仅解除连接用危险色；不改全局主题。

## 9. 文件所有权（并行开发）

- Backend 负责人：`backend/src/**`（`harness_core`/`harness_application`/`harness_adapters`/`harness_host` 只允许 `http_api` 相关既有改动之外的最小必要修改）、`backend/migrations/**`、`backend/tests/backend/**`。
- Frontend 负责人：`frontend/src/**`（`services/v2`、`features/Integrations`、相关 app 路由页、测试）。
- Lead：`docs/plans/**`、`docs/reports/**`、最终 Review 与集成验证。
- 双方不得修改对方范围；共享文件冲突时先报告 Lead。禁止 `git commit`/`git checkout`/删除用户未提交改动。

## 10. 验证

Backend（在 `backend/`，仅 uv 环境）：
```powershell
uv sync --locked
uv run --locked python -m pytest tests/backend/integration/test_provider_api.py tests/backend/integration/test_provider_management.py tests/backend/integration/test_data_source_switch.py tests/backend/contracts/test_providers.py tests/backend/contracts/test_provider_registry_sources.py tests/backend/unit/test_provider_settings.py -q
uv run --locked python -m ruff check src tests
uv run --locked python -m mypy src
```
Frontend（在 `frontend/`）：`pnpm test -- --run src/features/Integrations`（或等价 vitest 命令）+ `pnpm exec tsc --noEmit`（以仓库脚本为准）。

必须覆盖的新/改测试（见用户计划 6.2 表，至少）：未绑定/过期/解除连接后公开检索正常；匿名请求无 Authorization；授权请求用 owner 自己的凭据；并发匿名+授权无串用；Token 验证失败不落库不覆盖；账户测试超时不清凭据；OAuth 未配置时 authorize 返回 409；未授权写操作拒绝（无写接口时断言 404/unsupported 并说明）；停用公开源不影响账户源；解除连接保留本地收藏；迁移幂等（重复执行不重复行）；列表/详情 GET 不触发上游。

## 11. 非目标（本期明确不做）

- 不实现 Bangumi 远程收藏/评分/进度写入（无官方写入实现，`collection.write` 标记未实现；Agent 审批机制不因本改造放开）。
- 不实现完整 OAuth 应用注册；无配置时只提供明确不可用状态与后端完整结构（ticket/TTL/state 复用现有 bangumi_oauth）。
- 不重构 Archive 生命周期、不重构 Catalog 归一化/合并、不改全局主题、不动 Agent Core/Media MCP 架构。
- 不删除 `/api/v2/account-bindings`、`/api/v2/auth/bangumi/*` 后端路由（Agent 与后台同步仍使用）；前端不再直接使用它们。
