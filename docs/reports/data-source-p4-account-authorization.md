# P4 — 外部账户授权及收藏同步闭环

日期：2026-11-24
阶段：P4（用户计划 §P4）
状态：代码与测试完成，1 项跨阶段语义（ProviderView.configured）待 P2 同步

## 1. 本阶段目标

1. 公共数据源启停与个人账户授权彻底解耦：公共检索不需要账户授权，账户授权也不需要公共检索 Source 处于启用状态。
2. 建立账户凭据的安全持久化：OAuth 回调后凭据落库，之后拉取远端收藏无需用户再次粘贴 token。
3. 凭据生命周期闭环：过期刷新、刷新失败、凭据丢失、用户撤销，都映射为明确的授权状态。
4. 授权状态展示不再只看 `binding.status == "active"`。

## 2. 实际完成内容

### 2.1 解耦公共数据源与账户授权

- `composition.build_services()` 的 `authorizable` 不再由 `bangumi_enabled` 决定：只要 `BangumiOAuthFlow` 构造成功（client_id/client_secret/redirect_uri 齐备），账户连接器就受支持。
- `http_api` 的 `oauth_start` / `oauth_callback` / `_authorize_provider` 去掉 `runtime_config.bangumi_enabled` 条件；账户流程与公共 Source 启停互不影响。
- `AccountSyncService._connector()` 删除 `providers.is_enabled(provider)` 门，只依据 `ProviderDescriptor.capabilities` 中是否存在 `account_connector` 与实际注册的连接器（与 P2 已改的 registry 语义一致）。
- `_authorized_providers()` 改用 `binding.authorization_status == "authorized"`，不再把「存在 active 绑定」当作「有可用凭据」。

### 2.2 凭据安全存储

- 从第三方 MCP 模块中抽取通用加密基础设施 `otakuneko_infrastructure/credential_cipher.py`（AES-256-GCM、随机 nonce、`v1.<key_version>.<b64>`、表名白名单、单条密文长度上限），业务侧（`otakuneko_services`）不依赖 `otakuneko_backend.mcp`。
- `mcp/credentials.py` 收敛为薄封装（表 `mcp_credentials`、前缀 `mcpcred_`），保留原有公开名与 `CredentialCipher.load(config)`，既有 MCP 注册/凭据测试零改动通过。
- 新增 `account_credentials` 表 + `AccountCredentialStore`（表 `account_credentials`、前缀 `acctcred_`）。密钥不在数据库中：优先环境变量 `OTAKUNEKO_ACCOUNT_CREDENTIAL_KEY`，否则惰性生成 `<data_dir>/credentials/account-credential.key`（`0o600`，目录 `0o700`）。
- 凭据载荷 `AccountCredential`：access token、过期时间、refresh token（可选）、scope、外部账户身份；`repr` 不输出 token。

### 2.3 OAuth 回调闭环

- `BangumiAccessTokenGrant` 现保留 `refresh_token` 与 `scopes`（此前被显式丢弃）。
- `AccountSyncService.register_binding()` 接受 `authorization: AccountCredential`；`http_api.oauth_callback` 把 OAuth 交换结果作为 `authorization` 传入，同一事务内 `credentials.save(..., executor=tx)` 后写入 `account_bindings.credential_ref`。
- 绑定与凭据在同一事务提交：凭据保存失败不会留下「已绑定但无凭据」的半完成状态。
- 回调重定向与日志不含 token；`duplicate_binding` 仍按「已存在绑定」处理。

### 2.4 收藏拉取不再需要手动 token

- `create_remote_snapshot(..., credential=None)`：`credential` 为空时从 vault 解析绑定凭据。
- 解析顺序：无 vault / 无 `credential_ref` → `reauth_required`；未过期 → 直接使用；已过期且存在 refresh token 与刷新器 → 受控刷新后使用；否则 `reauth_required`。
- 刷新用「按 binding_id 的 asyncio 锁 + 加锁后重读」避免并发刷新互相覆盖；刷新成功后在同一事务内更新密文与 `credential_ref`。
- `http_api` 的 `POST /api/v2/account-bindings/{id}/snapshots` 不再要求 `X-Provider-Credential`；该头仅作为无 vault 部署的高级入口保留。
- 远端读取、快照持久化、差异比较与合并完全复用既有实现，未新增远端写入。

### 2.5 凭据失效与撤销

- 授权状态枚举：`authorized` / `unauthorized` / `reauth_required` / `revoked` / `credential_unavailable`，由 `_authorization_status()` 依据绑定行与存储凭据计算。
- 撤销绑定：更新绑定状态后在同一事务删除密文并清空 `credential_ref`；失败被 `suppress` 记录但不阻断撤销，凭据读取会自然退化。
- 不解绑即不触碰本地收藏、媒体、评分与进度表。

## 3. 修改文件及主要职责变化

| 文件 | 变化 |
| --- | --- |
| `backend/src/otakuneko_infrastructure/credential_cipher.py` | 新增。通用 AES-GCM 凭据加密、密钥加载、通用加密凭据表访问 |
| `backend/src/otakuneko_backend/mcp/credentials.py` | 改为薄封装，复用通用基础设施，保留原公开名与行为 |
| `backend/src/otakuneko_infrastructure/account_credential_store.py` | 新增。账户凭据表访问、惰性密钥、错误映射为 `credential_unavailable` |
| `backend/src/otakuneko_services/account_credentials.py` | 新增。`AccountCredential` 载荷、过期判断、`CredentialVaultPort`、`credential_expiry` |
| `backend/src/otakuneko_services/account_sync.py` | 授权状态、凭据解析、刷新、撤销清理；删除 `is_enabled` 门 |
| `backend/src/otakuneko_infrastructure/account_sync_repository.py` | `create_active_binding` 支持 `credential_ref`/`authorization_state_ref`；新增 `set_binding_credential` / `clear_binding_credential` |
| `backend/src/otakuneko_backend/bangumi_oauth.py` | 保留 refresh token / scope；新增 `refresh()` |
| `backend/src/otakuneko_backend/composition.py` | 注入 `AccountCredentialStore` 与 refresher；`authorizable` 与 `bangumi_enabled` 解耦 |
| `backend/src/otakuneko_backend/http_api.py` | OAuth 入口与公共 Source 解耦；快照拉取凭据头可选 |
| `backend/migrations/sqlite/0016_account_credentials.sql`、`backend/migrations/postgresql/0015_account_credentials.sql` | 新增 `account_credentials` 表 |
| `backend/tests/backend/integration/test_account_credentials.py` | 新增 8 个 P4 契约测试 |
| `backend/tests/backend/integration/test_http_media.py` | 新增 OAuth 后无手动 token 的端到端用例 |
| `backend/tests/backend/security/test_bangumi_readonly.py` | 更新为「refresh token 保留但不外泄」的断言 |
| `backend/tests/backend/support/fake_account_sync.py` | 支持注入 vault / refresher |

## 4. 复用的现有实现

- `mcp/credentials.py` 的加密算法、密钥文件语义与 `CredentialStore` 表结构（抽取而非重写）。
- `AccountSyncService` 的幂等写入、所有权校验、快照/差异/合并链路。
- `BangumiOAuthFlow` 的 state 绑定、code 防重放、单次交换与安全重定向。
- `CatalogRepository`/`AccountSyncRepository` 的事务执行器（凭据写入加入调用方事务）。
- `BindingView` 序列化：`_json_value` 对 dataclass 递归序列化，新字段自动出现在 HTTP 响应。

## 5. 新增或修改的契约

- `BangumiAccessTokenGrant(access_token, expires_in, refresh_token=None, scopes=())`：refresh token 与 scope 保留。
- `BangumiOAuthFlow.refresh(refresh_token) -> BangumiAccessTokenGrant`：单次尝试；无效 refresh token → `reauth_required`，其它失败 → `oauth_refresh_failed`。
- `AccountSyncService(store, *, providers, credentials=None, refresher=None)`。
- `register_binding(..., credential=None, authorization=None)`。
- `create_remote_snapshot(..., credential=None)`。
- `BindingView` 末尾新增 `authorization_status: str`、`credential_expires_at: str | None`。
- 新增错误码：`credential_unavailable`、`reauth_required`、`oauth_refresh_failed`。
- 新增端口：`CredentialVaultPort`（save/load/delete，均支持 `executor`）、`TokenRefresherPort`（属性为只读 `property`，以兼容 frozen dataclass 授权对象）。

## 6. 数据库迁移

- SQLite `0016_account_credentials.sql`，PostgreSQL `0015_account_credentials.sql`：`account_credentials(credential_id, ciphertext, key_version, created_at, updated_at)`。
- 未修改任何历史迁移与 checksum；不要求清库。
- 迁移文件注释中不得出现分号（迁移器按 `;` 切分），两套文件已按此约束编写。

## 7. 测试命令及真实结果

均从 `backend/` 执行，`UV_CACHE_DIR=backend/.artifacts/uvcache`，`uv run --locked python -m pytest ...`。

| 命令范围 | 结果 |
| --- | --- |
| `tests/backend/integration/test_account_credentials.py` | 8 passed |
| `tests/backend/migration` | 21 passed, 2 skipped（PostgreSQL DSN 未配置） |
| `tests/backend/{unit/test_mcp_credentials.py,security/test_mcp_registration_api.py,integration/test_mcp_registration_service.py}` | 114 passed |
| P4 回归批（`test_http_media`、`test_account_credentials`、`test_account_connectors`、`test_collection_sync_resume`、`test_sync_conflicts`、`test_sync_recovery`、`test_media_merge`、`security/test_account_scope`、`security/test_bangumi_readonly`、`unit/test_mcp_credentials`、`unit/test_mcp_oauth_store`、`integration/test_mcp_oauth_flow`、`integration/test_mcp_oauth_registration`、`security/test_mcp_oauth_security`、`security/test_mcp_registration_api`、`migration`） | 200 passed, 2 skipped（skip 均为 PostgreSQL DSN 未配置） |
| `ruff check`（P4 全部改动文件） | All checks passed |
| `mypy --strict`（credential_cipher / account_credential_store / account_sync_repository / account_credentials / account_sync / bangumi_oauth / mcp.credentials） | Success |
| `mypy --strict`（http_api / composition） | Success |

P4 期间唯一的失败（`test_http_media.py::test_http_bangumi_oauth_callback_binds_account_and_returns_to_console` 断言 `ProviderView.configured is True`）已在 P2 落地「公共 Source 可用性不依赖账户授权」后修复：`provider_management._online_configured()` 不再接收 `authorized`，该用例与同批 OAuth 用例改为走 `POST /api/v2/auth/bangumi/start`，断言 `configured is True`、`availability == "available"`、`"authorize" not in available_actions`，最终 P4 回归批全绿（200 passed / 2 skipped，80.14s）。

## 8. 安全与并发处理

- 密文入库，密钥不入库；日志与 API 响应通过 `repr=False` 与显式断言保证不含 token。
- 凭据读写与绑定更新在同一事务内完成；失败不会留下半完成绑定。
- 并发刷新：按 binding 的 asyncio 锁 + 加锁后重读，避免后写覆盖先写。
- 撤销与读取竞争：撤销在同一事务清理 `credential_ref`，读取侧在事务外解析，最坏返回 `reauth_required`。
- 未新增任何凭据输出面；MCP 工具与资源不暴露账户凭据。

## 9. 兼容性影响

- `BangumiAccessTokenGrant` 由「丢弃 refresh token」改为「保留」，对应安全测试断言已更新为「保留但不可外泄」。
- `snapshot` 接口不再强制 `X-Provider-Credential`：旧客户端继续可用，新客户端无需该头。
- `mcp/credentials.py` 的所有公开名保持不变；MCP 凭据表与密钥语义不变。
- 迁移只新增表，不改变既有数据；历史绑定 `credential_ref` 为 NULL 时显示 `unauthorized` 并要求重新授权。

## 10. 尚未解决的问题

1. ~~ProviderView `configured` 与账户授权的耦合待 P2 落地~~（已由 P2 修复：公共 Source 可用性不依赖账户授权）。
2. 账户同步页的「同步进度」仍缺后端 job 接口（P5 需求），本轮未新增 job 化同步；不伪造进度。
3. OAuth 回调成功后的跳转仍指向旧路径 `/console/integrations/sources/bangumi`（前端已保留 redirect），未改为新路由以保持兼容。
4. 真实 Bangumi 账户授权与真实收藏拉取未在自动化测试中执行（按约束不使用真实账户）；使用 HTTP 测试替身覆盖 token 交换、连接器与快照链路。
5. PostgreSQL 运行时迁移未验证（环境无实例）。

## 11. 是否达到阶段退出条件

| 退出条件 | 结论 |
| --- | --- |
| OAuth 回调后凭据安全持久化 | 达成（HTTP + 服务层测试） |
| 无需再次输入 token 即可读取远端收藏 | 达成 |
| 服务重启后授权可恢复 | 达成（新服务实例复用同一 DB/vault 的测试） |
| 凭据不出现在 API 响应及日志 | 达成（断言 + `repr=False`） |
| Token 失效返回明确状态 | 达成（过期/刷新失败/凭据丢失三种路径） |
| 撤销授权不影响本地业务数据 | 达成（仅清理绑定额度与凭据行） |
| 关闭公共 Bangumi API 不解除账户授权 | 代码路径已解耦；端到端断言待 P2 的 ProviderView 语义落地后一并验证 |
| 关闭 Media MCP 不影响收藏拉取 | 达成（账户服务不依赖 MCP，仅依赖业务服务） |
| 既有差异确认与合并逻辑不变 | 达成（`test_media_merge`、`test_sync_conflicts`、`test_sync_recovery` 全通过） |

结论：P4 主体完成；仅剩 ProviderView 语义一致性一项依赖 P2 收尾，遗留项已记录。
