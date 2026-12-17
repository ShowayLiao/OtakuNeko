# 数据源独立化与业务状态收敛：实施契约（P0—P6）

状态：已按 P0—P6 实施结果校准（2026-11-24）。§13「实施终态」为当前权威口径，与前文冲突时以 §13 和代码为准；阶段差异见 `docs/reports/data-source-p{0..6}-*.md`。
适用范围：OtakuNeko Rebuild 工作区 `backend/`、`frontend/`
相关文档：`docs/reports/data-source-independence-architecture-audit.md`（静态审计）、`ARCHITECTURE.md`、`docs/plans/2026-11-23-data-source-management-contract.md`（已实现的 Provider 管理切片）

本文件把实施计划的核心契约固化为工程约束。后续阶段不得在不更新本文件的情况下改变下列语义。

---

## 1. 所有权与依赖方向

### 1.1 唯一业务组合根

`backend/src/otakuneko_backend/composition.py::build_services()` 是**唯一**的生产业务组合根。业务 HTTP 进程（`http_api.create_app` / `main`）持有它，并负责构造、初始化、恢复和关闭：

ProviderRegistry（快照）、ProviderManager、ArchiveDatasetService、ArchiveIndexLookup、CatalogService、LibraryService、LibraryQueryService、ProgressService、AccountSyncService、BusinessJobService、MediaMergeService 及其他现有业务服务。

`http_api` 的 lifespan 是数据集恢复与资源释放的唯一入口：

```text
archive_datasets.load_active()   # 从持久化数据集重建 active reader
await archive_datasets.recover() # 收敛中断任务
...
archive_datasets.aclose() / composition.aclose()
```

### 1.2 Media MCP 是协议适配进程，不是业务宿主

Media MCP 独立进程保留，但生产启动路径**不得**调用 `build_services()`，不得持有 Provider、Archive Reader、数据库连接或业务任务。它只负责：MCP 协议处理、工具注册/发现、输入校验、调用者身份验证、业务请求转发、结果投影与裁剪、错误转换、MCP Resources 暴露。

生产路径（`mcp/server.py::_serve` 未注入依赖时）必须使用受信业务 HTTP 客户端；后端不可用时返回明确的 `business_unavailable` 类错误，**不得**回退为本地业务构造或直连数据库。

测试环境允许注入业务客户端替身（in-process fake client），但不得保留第二条可相互分叉的生产业务路径。

### 1.3 禁止的反向依赖

```text
Business Services  → Media MCP
CatalogService     → Agent Runtime / Harness Core
ProviderRegistry   → Harness Core
Personal Library   → MCP Client
Source Management  → Agent Tool Registry
```

`otakuneko_*` 包不得导入 `harness_core` / `harness_application`（现有 `composition.__getattr__` 懒加载 `browser_agent` 的兼容做法保持不变）。

---

## 2. 身份命名空间

```text
Provider: bangumi                # 作品身份命名空间，不因启停而分裂
├── Source: bangumi.api          # 在线公共数据（online_api）
├── Source: bangumi.archive      # 离线公共数据（offline_archive）+ Dataset 生命周期
└── Account Connector            # OAuth / 凭据 / 账户绑定 / 远端收藏读取
```

- `provider_id` 恒为 `bangumi`；Source 通过 `source_id` 区分，格式 `{provider_id}.{kind}`。
- 外部作品身份恒为 `(provider_id, entity_type, external_id)`，落库于 `media_external_refs`。同一作品经 API 或 Archive 取得时必须解析到同一内部 `media_id`（`CatalogService.absorb_page` 的 `find_by_external_ref` 去重路径）。
- 禁止为独立启停把 Archive 变成新的 Provider 身份。
- 本地业务数据库（`media_items`、`library_items` 等）是已持久化的业务数据，不建模为外部 Source。

---

## 3. 状态语义

| 状态 | 含义 | 事实来源 |
|---|---|---|
| registered | 后端确实注册了该 Source | Registry 注册描述（`ProviderRegistration.sources`） |
| enabled | 允许该 Source 参与业务访问 | `source_settings.enabled`（应用级） |
| configured | 具备运行所需配置 | 配置 Schema 校验结果 |
| installed | 离线资源已下载并解压 | `catalog_datasets` + 数据目录 |
| active | 存在当前激活的数据集版本 | `catalog_datasets.is_active` + `ArchiveIndexLookup` |
| authorized | 外部账户具备授权 | `account_bindings` + 凭据存储 |
| available | 依据已知运行条件可提供能力 | 后端计算（非实时探测） |
| job | 当前后台任务及进度 | `business_jobs` |

- 不得使用恒为 true 的字段伪装运行状态（当前 `_online_view()` 的 `enabled: True`、`_archive_view()` 的 `registered: True` 必须改为真实值）。
- `available` 与「最近一次连接测试结果」分离表达，不因列表请求触发网络探测。
- 未安装的 Archive 仍应 `registered`；`enabled` 与 `installed` 相互独立。
- 在线公共数据源无 `installed`；无账户能力的 Source 无 `authorized`。
- 不引入通用状态机框架；扩展现有数据结构。

---

## 4. 配置持久化、优先级与动态快照

### 4.1 持久化

新增应用级表 `source_settings`（无 tenant/owner，与 `catalog_datasets` 同级；SQLite 迁移 `0015_source_settings.sql`，PostgreSQL 迁移 `0014_source_settings.sql`，语义一致）：

```text
source_settings
    source_id      TEXT PK          # 形如 bangumi.api / bangumi.archive
    enabled        INTEGER/BOOLEAN  # 用户管理配置
    configuration  TEXT/JSONB       # 经 Source 配置 Schema 校验的非敏感字段
    revision       INTEGER >= 1     # 乐观并发控制
    updated_at     TEXT/ISO8601
```

- 仅存储 Source 配置 Schema 声明的非敏感字段；`provider_id`、`source_id`、Source 类型、`auth_kind`、能力描述、作品身份规则属于**后端注册契约**，不可由用户修改。
- 凭据不入此表，走独立加密存储（见 §6）。
- `user_settings.provider_preferences` 保留为用户级检索偏好语义，**不得**作为数据源启停的第二份事实来源。

### 4.2 优先级

```text
部署强制约束（如 OTAKUNEKO_*_DISABLED，管理员强制禁用，不可被前端覆盖）
    > 已持久化用户管理配置（source_settings）
    > 部署初始默认（环境变量作为初始默认，仅在该 Source 首次落库前生效）
    > 后端内置默认（SourceDescriptor.enabled_by_default / 内置配置默认值）
```

- `OTAKUNEKO_BANGUMI_ENABLED` 必须收敛为明确的单一语义（建议：仅作为 `bangumi.api` / `bangumi.archive` 首次落库的初始默认值），不得再隐式同时控制在线 Source、Archive 与账户授权。升级后老用户已持久化配置不得被环境默认覆盖。

### 4.3 运行期快照发布

```text
Immutable Registry Snapshot
    → Validate New Configuration（Schema + URL/SSRF 校验）
    → Prepare New Runtime Snapshot（build_registry，复用现有 provider registration）
    → Persist Configuration（revision CAS）
    → Atomically Publish New Snapshot（单次引用赋值）
    → 释放被替换的客户端资源（安全时机）
```

接口约定（P2 施工）：

```python
# otakuneko_infrastructure/provider_registry.py
class ProviderRegistryHolder:            # 实现 ProviderRegistryPort
    def snapshot(self) -> ProviderRegistry          # 当前完整快照
    def publish(self, registry: ProviderRegistry)   # 原子替换
    # 其余 ProviderRegistryPort 方法委托给当前快照

# otakuneko_services/provider_settings.py（新增）
@dataclass(frozen=True, slots=True)
class SourceSettings:
    source_id: str
    enabled: bool
    configuration: Mapping[str, object]
    revision: int
    updated_at: datetime

class SourceSettingsStore(Protocol):
    def list_all(self) -> tuple[SourceSettings, ...]: ...
    def get(self, source_id: str) -> SourceSettings | None: ...
    def upsert(self, settings: SourceSettings, *, expected_revision: int | None) -> SourceSettings: ...
```

- 一个查询必须使用一个一致快照：`CatalogService` 在查询入口捕获 `registry = self._providers.snapshot()` 并贯穿该次查询；已开始的查询可在旧快照上正常结束。
- 被禁用的 Source 不再接受新的业务调用；已开始的查询不受影响。
- 配置更新失败（校验/持久化任一步）不得留下 DB 与运行状态永久不一致：先校验、再持久化、最后发布；发布失败时以持久化状态重建。
- 进程重启后由持久化配置重建快照（`composition.build_services` 读取 `source_settings`）。
- 每次请求重建全部 Provider 属禁止做法。

### 4.4 Registry 启停语义调整（P2）

现有 `enabled_provider_ids` 与 `disabled_source_ids` 无法表达「在线 API 关闭但 Archive 开启」：

- `ProviderRegistry` 新增显式 `enabled_source_ids: frozenset[str] | None`；提供时以其为唯一启停事实，`enabled_by_default` 不再参与。
- `lookup(provider_id)`：该 Provider 至少一个 `lookup_*` Source 启用时返回实现。
- `lookup_source(source_id)`：仅该 Source 启用时返回实现。
- `importer(provider_id)` / `enabled_sources(...)`：按 Source 启停与能力过滤。
- `account_connector(provider_id)`：**不再**受公共 Source 启停影响（仅要求 Provider 已注册且声明 `account_connector` 能力）；系统级可用性由 `authorizable` / 部署开关单独表达。

---

## 5. Dataset 生命周期

状态：`未安装 → 下载中 → 校验中 → 构建索引中 → 等待激活 → 已激活`。下载完成 ≠ 已激活。

- 复用现有 `ArchiveDatasetService` 的下载限额、URL 校验、文件安全检查、ZIP 读取、FTS 索引构建、`BusinessJobService`、版本记录与激活逻辑。
- 内置 Archive 必须提供开箱可用的可信默认数据发现（后端维护下载地址/版本规则/可信主机；前端不得硬编码）。外部来源不可达时返回明确错误，不得伪造版本或成功状态。
- 版本契约区分：外部发布版本、数据内容摘要（checksum）、本地索引格式版本、激活时间。不得把 checksum 前缀伪装成官方发布版本；无可信 checksum 时明确标注完整性能力限制。
- 更新采用旁路构建：旧版本持续可用 → 下载 → 构建 → 校验 → 发布新版本 → 等待旧 Reader 释放 → 清理旧版本。更新失败不得破坏旧 active。
- Reader 并发安全：查询期间其 reader 保持有效；新请求使用新 active；旧 reader 在已有查询结束后释放；不持全局写锁跨越检索；Windows 文件句柄未释放时不得强删，清理失败留下明确待清理状态。
- 卸载能力新增，且必须区分「禁用 Source / 解除激活 / 删除指定版本 / 删除全部本地数据」。卸载 active：阻止新查询获取被卸载 reader → 解除指针 → 等待在途查询 → 释放 reader → 清理文件与记录 → 返回真实结果。存在冲突安装/更新任务时拒绝。**严禁**影响 `media_items`、`media_external_refs`、`library_items`、`progress_records`、个人评分/评价/收藏历史/同步历史。
- 后台任务（`GET /api/v2/catalog/jobs/{id}`、`POST .../cancel`、ProviderManager job 动作）必须做作用域校验：应用级数据集任务仅限具备 `catalog.manage` 的管理 principal；用户级任务遵守 tenant/owner 隔离；MCP/Agent 无任务管理权限。

---

## 6. 外部账户授权边界

- 公共检索不要求账户授权；账户授权不要求公共检索 Source 启用。二者分别有管理状态。
- 凭据存储复用现有安全基础设施的加密/密钥/引用模式；只提取必要的通用能力，不得让 `AccountSyncService` 依赖 MCP 注册管理模块。实施终态：通用能力下沉为 `otakuneko_infrastructure/credential_cipher.py`（`CredentialCipher`、`EncryptedCredentialStore` 表白名单）与 `otakuneko_infrastructure/account_credential_store.py`（`account_credentials` 表），`mcp/credentials.py` 仅保留 MCP 专属薄封装。
- 凭据结构至少表达：access token、过期时间、refresh token（Provider 支持时）、授权范围、外部账户身份；与 tenant/owner/binding 关联；禁止明文与普通接口回传；加密主密钥不得与密文同记录保存。
- OAuth：state 与发起用户绑定、校验回调目标与会话、防重放、防错绑 tenant/owner、避免「绑定成功但凭据保存失败」的半完成状态、日志/异常/跳转 URL 不含 token。
- 拉取收藏：`create_remote_snapshot()` 通过绑定解析已保存凭据，普通用户无需再次粘贴 token。继续复用现有快照/续跑/差异比较/用户确认合并机制；本轮不新增远端写入。
- 失效与撤销：过期、被撤销、刷新失败、解除绑定、重新授权、凭据不可解密均需明确状态（未授权/已授权/需要重新授权/凭据不可用/已撤销）。撤销不得删除本地个人收藏，不影响公共检索与 Archive。
- 手工 token 入口仅作兼容期高级入口，不是 OAuth 正常流程的必要步骤。

---

## 7. 权限与隔离

- 公共数据源配置、启停、安装、卸载：应用级共享资源，仅受信本地 owner（`_dataset_context` 的本地 owner 判定）可写。
- 外部账户、凭据、个人收藏、同步记录：按 tenant + owner 隔离。
- 后台任务按实际作用域校验。
- 用户级检索偏好 ≠ 应用级数据源启停。
- 内部业务调用（§10）权限 = 用户权限 ∩ 委派权限 ∩ 工具权限，且仅授予只读业务权限（media/library/progress 读）。不授予数据集管理、Source 配置、凭据管理。

---

## 8. 前后端自描述契约

统一管理视图（兼容现有 `ProviderView` 字段，不破坏前端）：

```text
DataSourceView
    id                  # 兼容资源 ID：在线 = provider_id，Archive = bangumi.archive
    provider_id
    source_id           # bangumi.api / bangumi.archive
    name, description, kind          # online_api | local_archive
    registered, enabled, configured  # 真实值
    availability                     # available | not_ready | needs_configuration | unavailable | error
    capabilities                     # 统一词汇
    configuration_schema             # 可配置字段（类型/必填/默认/约束/是否部署锁定）
    configuration                    # 当前非敏感值
    actions                          # 可执行动作（真实可执行）
    resource                         # 数据集/版本/记录数/新鲜度（离线）
    job                              # 当前任务
    revision
    detail_path
```

能力词汇统一为三类：`media_lookup`（公共媒体检索）、`dataset_manage`（离线数据集管理）、`account_connector`（账户连接）。不得用 `auth_kind` 判断公共检索是否可用。

- 后端注册目录是唯一事实来源：已注册未启用也显示；Archive 已注册未安装显示安装入口；未注册不得由前端补造；空列表显示真实空状态；请求失败显示错误与重试。
- TMDB / OpenLibrary 等现有注册代码若未接入管理链路，不得伪装为可配置数据源（可在注册描述中标注为预留且不暴露动作）。

---

## 9. 检索策略

复用现有四种策略，不新增策略引擎：

| 策略 | 行为 |
|---|---|
| auto | 按查询需求、数据新鲜度、Source 状态选择本地/在线 |
| local_preferred | 本地业务目录与 Archive 优先，必要时在线 |
| online_preferred | 在线优先，必要时回退本地 |
| offline_only | 仅本地业务目录与离线 Source，**禁止任何在线网络请求** |

`offline_only` 必须允许 Archive（当前实现错误地过滤掉所有 Source，仅查本地 DB）。检索失败保留可用 Source 的部分结果，不因单一 Source 失败使整次查询失败。

---

## 10. Media MCP 内部业务调用契约（P1）

### 10.1 分层

```text
Agent Host → Media MCP（OAuth/内部 token 验证、工具 schema、投影、裁剪）
           → POST /internal/v1/...（服务身份 + 转发调用者凭据）
           → 业务用例（复用现有 Service，不重写业务逻辑）
```

### 10.2 身份

请求携带两部分凭据，业务后端**独立**验证二者：

```text
Authorization: Bearer <调用者凭据，由 MCP 原样转发，不自行构造用户身份>
X-Otakuneko-Service: <服务身份令牌：HMAC 签名，audience=业务内部接口，短 TTL>
```

- 业务后端用自身 token 验证器（`otakuneko_backend.mcp.identity` 中现有 verifier）验证调用者凭据，得到 principal/tenant/委派上下文。
- 服务令牌仅证明「调用方是 Media MCP 服务」，**不**授予任何用户身份；业务后端不信任请求体中的 owner_id/tenant_id/scope。
- 复用 `mcp/internal_identity.py` 的签名/校验机制（`mint_internal_token` / `InternalHarnessTokenVerifier`），新增业务内部 audience 常量；不新增第二套身份系统。
- 内部接口只读：`media.search/detail/relations/broadcasts/batch_get`、`library.list/query/stats/history`、`progress.get`、`providers` 资源。显式端点 + 结构化输入输出 + 稳定错误码；禁止通用反射 RPC 与数据库直通。
- 凭据不得进入 MCP 工具结果、日志或 Agent 上下文。

### 10.3 生命周期

- MCP 初始化失败不阻断业务后端启动；后端停止时 MCP 返回明确 `upstream_unavailable`（MCP tool error，schema 不变）。
- 内部 HTTP 客户端复用连接池，具备连接/读取超时；无边界自动重试禁止；不在持有数据库事务或全局锁时等待跨进程调用；业务后端不得在同一调用链反向调用 Media MCP。
- 健康检查区分：业务后端就绪（`/readyz`）与 MCP 协议存活。启动顺序：业务后端就绪 → MCP 可用 → Agent 发现工具。

---

## 11. API 兼容性

- 保留现有路由与响应字段（`/api/v2/catalog/providers*`、`/api/v2/catalog/datasets*`、`/api/v2/catalog/jobs*`）与现有 `ProviderView` 字段语义；新增字段只增不改。
- 现有 CSRF / same-origin / 幂等请求 / 错误处理规则保持不变。
- 前端旧路由若有真实调用者，先提供兼容跳转再迁移。
- 不修改历史迁移文件及其 checksum；SQLite 与 PostgreSQL 迁移语义同步。
- 现有 10 个 MCP 工具名称、schema、只读属性、结果信封保持兼容。

---

## 12. P0 回归基线与已知缺陷（P0.3 / P0.4）

### 12.1 测试入口基线

| 套件 | 命令 | 基线结果 |
|---|---|---|
| Backend 业务（unit/contracts/integration/security/architecture） | 见下 | 975 passed, 15 skipped, 330.68s, exit 0 |
| Harness（默认 pytest testpaths） | `pytest tests/harness` | 见阶段报告（默认入口只覆盖 harness） |
| Frontend typecheck | `cd frontend; pnpm typecheck` | PASS |
| Frontend unit（vitest） | `cd frontend; pnpm test` | 沙箱 `spawn EPERM`（vite `optimizeSafeRealPathSync`），需放宽沙箱重跑 |
| SQLite 迁移 | 包含在业务测试中 | 通过 |
| PostgreSQL 迁移 | 需 `OTAKUNEKO_TEST_POSTGRES_DSN` | 15 skipped，本环境未验证 |

Backend 业务命令（在 `backend/` 下，`UV_CACHE_DIR` 指向工作区内可写目录）：

```powershell
$env:UV_CACHE_DIR="$PWD\.artifacts\uvcache"
uv run --locked python -m pytest tests/backend/unit tests/backend/contracts tests/backend/integration tests/backend/security tests/backend/architecture -q --disable-warnings -p no:cacheprovider
```

### 12.2 待修复缺陷（由 P1—P5 各自复现并修复）

1. Web 可查 Archive，Media MCP 无法查（MCP 进程不执行 `load_active()`，且重复构造 BackendServices）。
2. 禁用 Bangumi 在线 API 后 Archive 检索源被移除（`composition._archive_source_registrations` 依赖 `bangumi_enabled`）。
3. Archive 管理状态与真实检索状态不一致（`ProviderManager` 合成恒定状态）。
4. `offline_only` 不查询 Archive（`catalog.py` 过滤掉全部 Source）。
5. 未配置 Archive URL 时下载动作失败（`default_archive_url=None` + 前端空 body）。
6. OAuth 完成后仍需手动输入 token（凭据未持久化，`create_remote_snapshot` 要求 credential）。
7. 数据源禁用后 Agent 原生 Bangumi 工具仍直连外部接口（`browser_agent.py` 无条件挂载 `bangumi.api`/`bangumi.reviews`）。
8. MCP 初始化异常可能阻断业务启动（生产路径 `build_services()` 失败即退出）。
9. 后台任务查询/取消缺少作用域校验（`dataset_api` job 路由、`business_jobs`）。
10. Archive 更新时旧 reader 并发访问安全（`_cleanup_superseded` 抑制删除失败、无 reader 生命周期约束）。

### 12.3 施工文件所有权（并行施工，避免写冲突）

| 范围 | 所有者 |
|---|---|
| `composition.py`、`http_api.py`、`catalog.py`、`mcp/*`、`config.py`、新增内部 API/客户端 | Lead |
| `provider_registry.py`、`provider_management.py`、`provider_api.py`、`provider_settings.py`、`source_settings_repository.py`、migration 0015/0014 | P2 施工方 |
| `archive_datasets.py`、`archive_index.py`、`business_jobs.py`、`dataset_api.py`、migration（如需） | P3 施工方 |
| `account_sync.py`、`account_sync_repository.py`、`bangumi_oauth.py`、`providers/bangumi/account_connector.py`、凭据存储、migration 0016/0015 | P4 施工方 |
| `frontend/**` | P5 施工方 |

跨范围接线由 Lead 统一完成；施工方在阶段报告中列出所需接线点。

---

## 13. 实施终态（P6 收口，以代码为准）

本节记录 P0—P6 实施完成后的真实契约；与前文冲突时以本节与代码为准。

### 13.1 业务状态所有权（P1）

- 业务 HTTP 进程是唯一组合根：`composition.build_services()` 构造 `ProviderRegistryHolder`、`SourceSettingsService`、`ArchiveDatasetService`、`CatalogService`、`AccountSyncService`、`BusinessJobService` 等；lifespan 执行 `archive_datasets.load_active()` 后 `recover()`。
- Media MCP 生产入口（`otakuneko_backend/mcp/server.py::_serve`，catalog 为 business）不再调用 `build_services()`：只读 `MCPHTTPSettings` 与 `internal_api_base_url_from_env()`，构造 `BusinessApiClient` + `RemoteMediaReads`。测试可通过 `create_mcp_app(..., reads=...)` 注入替身。
- 业务侧内部接口：`/internal/v1/*`（`otakuneko_backend/internal_api.py`），显式只读端点（search / media / relations / broadcasts / library items / query / stats / media-batch / history / progress / providers），响应 `{"ok":true,"data":...}` 或 `{"ok":false,"error":{"code":...}}`。
- 身份三层：`x-otakuneko-service`（HMAC 服务令牌，audience=`otakuneko-internal-api`，principal_id 必须为 `otakuneko-media-mcp`）+ 转发的 `Authorization: Bearer <调用者凭据>`（业务后端用 `InternalHarnessTokenVerifier` 与可选 OAuth introspection 独立验证）+ `MCPIdentityMapper` 派生的 `ServiceRequestContext`。内部接口不授予写权限。
- 故障语义：MCP 未启动不影响业务；业务不可用时 MCP 工具返回 `upstream_unavailable`，不回退本地服务。MCP 自身 `/healthz` 只表达协议存活。

### 13.2 数据源注册与动态配置（P2）

- 事实来源：`ProviderManager` 的 provider views 由 `ProviderRegistryHolder.snapshot()` + `SourceSettingsService.list_all()` + Archive 数据集状态投影；`ArchiveDatasetService` 不再自建 Source 注册事实，`composition._archive_source_registrations(lookup)` 无条件注册 `bangumi.archive`。
- 持久化：`source_settings(source_id PK, enabled, configuration JSON, revision, updated_at)`（SQLite `0015`、PostgreSQL `0014`）。只存 Schema 声明的非敏感字段。
- 发布顺序：校验 → `build_snapshot(effective)` → 持久化（revision CAS）→ `holder.publish()`；发布失败回滚重建为持久化状态。启动时 `apply_persisted()`。
- `OTAKUNEKO_BANGUMI_ENABLED` 仅作 `bangumi.api` / `bangumi.archive` 首次落库前的初始默认；已持久化配置不被覆盖；账户授权不受其影响。
- 资源 ID：在线数据源 `id = provider_id`（如 `bangumi`），Archive `id = source_id`（`bangumi.archive`）；`provider_id` / `source_id` 字段同时返回；`detail_path = /console/settings/data-sources/{id}`。
- 写接口：`/api/v2/catalog/providers/{id}/actions/{action}`（`enable` / `disable` / `apply` / `download` / `update` / `import` / `cancel` / `check_update` / `test_connection`），要求本地 owner 的 `catalog.manage`；`apply` 带 `expected_revision`，冲突返回 409 + `current_revision`；部署强制禁用返回 `deployment_locked`。

### 13.3 Archive 生命周期（P3）

- 默认发布发现：`https://raw.githubusercontent.com/bangumi/Archive/master/aux/latest.json`（官方仓库指示的 `aux/latest.json`），含 asset 与 sha256；可信主机默认含 `raw.githubusercontent.com`。`OTAKUNEKO_CATALOG_ARCHIVE_URL` 仅作高级覆盖。
- 状态机：未安装 → 下载中 → 校验中 → 构建索引中 → 等待激活 → 已激活；`import` 语义是激活已构建索引，不复制数据到业务库。
- 卸载：`POST /api/v2/catalog/datasets/uninstall`，`mode ∈ deactivate|delete_version|delete_all`；只清理受管数据目录，不影响媒体 / 收藏 / 进度；存在冲突任务时拒绝。
- Reader 生命周期：`ArchiveIndexLookup.acquire()` / `release(path)` lease + retired reader；新查询用新 active，旧 reader 在其查询结束后释放；删除失败留下 `pending_cleanup`。
- 任务权限：job 查询 / 取消按 owner / tenant 与 `catalog.manage` 校验；MCP / Agent 无任务权限。

### 13.4 账户授权与收藏同步（P4）

- 凭据：`account_credentials(credential_id, ciphertext, key_version, created_at, updated_at)`（SQLite `0016`、PostgreSQL `0015`），AES-256-GCM；主密钥在库外（`OTAKUNEKO_ACCOUNT_CREDENTIAL_KEY` 或 `<data_dir>/credentials/account-credential.key`）。`account_bindings.credential_ref` 仅引用。
- OAuth：`POST /api/v2/auth/bangumi/start` 为唯一启动入口；回调用授权码换取 access / refresh token、校验 `/v0/me`、加密入库并建绑定。`actions/authorize` 仅作导航。
- 拉取：`create_remote_snapshot` 的 `credential` 参数可选；缺省时从绑定解析凭据，过期且有 refresh token 则受控刷新（按 binding 加锁，锁内重读），否则 `reauth_required`。
- 状态：`authorization_status ∈ authorized|unauthorized|reauth_required|credential_unavailable|revoked` + `credential_expires_at`；撤销绑定删除密文并清 `credential_ref`。
- 公共检索与授权解耦：`ProviderManager._online_configured` 不再接收 `authorized`；`bangumi_enabled` 不再是 OAuth 前置条件。

### 13.5 检索策略（P3）

- `offline_only` 禁止在线网络（含 refresh），但保留本地 Catalog 与离线 Source；在线 Source 进 `skipped_sources`。被 registry 禁用的 Source 完全不参与，不出现在 `queried_sources` / `skipped_sources`。
- 单 Source 失败仍返回其余结果并标记 `partial`，Provider 级 `status` / `error_code` 如实表达。

### 13.6 前端（P5）

- 设置中心一级分组「数据与服务」：数据源（`/console/settings/data-sources`）、账户与同步（`/console/settings/accounts`）、存储管理（禁用态）。旧路由服务端 redirect 保留兼容。
- 列表 / 详情完全由 `ProviderView` 与 `configuration_schema` / `actions` 渲染；无静态条目、无假成功；Archive 五状态由 `resource` + `job` 推导，轮询沿用 `datasetService.getJob`。
- Media MCP manifest 移除 `sources` 区块（`otakuneko://media/providers` 资源保留给 Agent）；控制台数据源改由业务 API 管理。

### 13.7 明确遗留（不在本轮范围）

- `personal` catalog 的 MCP 入口在无注入时仍会构造 `build_services()`（个人记忆工具，与数据源无关）。
- `ProviderManager` 的 `last_test` 与 `check_update` 结果保存在进程内，重启丢失。
- 被替换 registry 快照持有的 httpx client 由 GC 回收，未显式 close。
- PostgreSQL 运行时验证未执行（本环境无 `OTAKUNEKO_TEST_POSTGRES_DSN`），仅验证迁移文件与 SQLite 迁移序列。
- 前端不提供自定义 Provider 新建；TMDB / OpenLibrary 未接入管理链路。


