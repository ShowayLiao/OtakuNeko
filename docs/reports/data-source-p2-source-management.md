# 数据源独立性 P2 — Source 管理（持久化 / 注册表 / 管理服务 / API）

- 分支：`refactor/unified-tool-registration`
- 工作区：`.`
- 实施者：P2（teammate `p2-source`），任务 `task-1`
- 权威契约：`docs/plans/data-source-independence-implementation-contract.md` §2、§3、§4、§8、§12.3
- 架构审计：`docs/reports/data-source-independence-architecture-audit.md`

## 1. 目标与范围

P2 负责把「数据源启停 + 非敏感配置」从进程内常量投影成**可持久化、可校验、可原子热更新**的应用级状态，并让管理视图只做真实投影：

1. `source_settings` 表（SQLite / PostgreSQL 语义一致）。
2. `provider_settings.py`：不可变 `SourceSettings`、`SourceSettingsStore` Protocol、每个内置 Source 的配置 Schema、`SourceSettingsService`（CAS + 校验 + 构建快照 + 原子发布）。
3. `provider_registry.py`：显式 `enabled_source_ids` 作为唯一启停事实；`ProviderRegistryHolder` 原子替换；在线 lookup 与离线 archive 相互独立；`account_connector` 不再受公共 Source 启停影响。
4. `provider_management.py`：`registered/enabled/configured/availability/actions/resource/job` 全部来自真实状态；新增 `enable/disable/apply` 动作。
5. `provider_api.py`：保留既有路由与响应字段，写接口复用 `catalog.manage` 校验。
6. 测试与本文档。

不在 P2 范围（由 Lead/P3 接线）：`composition.py`、`http_api.py`、`catalog.py`、`mcp/**`、`archive_datasets.py`、`account_sync*.py`、`repository_sets.py`、`database.py`、`frontend/**`。P2 未修改这些文件。

## 2. 交付物清单

| 文件 | 类型 | 职责 |
| --- | --- | --- |
| `backend/migrations/sqlite/0015_source_settings.sql` | 新增 | SQLite `source_settings` 表 |
| `backend/migrations/postgresql/0014_source_settings.sql` | 新增 | PostgreSQL `source_settings` 表 |
| `backend/src/otakuneko_services/provider_settings.py` | 新增 | 配置 Schema、`SourceSettings`、`SourceSettingsStore`、`SourceSettingsService` |
| `backend/src/otakuneko_infrastructure/source_settings_repository.py` | 新增 | CAS 仓储与 `RepositorySourceSettingsStore` 适配器 |
| `backend/src/otakuneko_infrastructure/provider_registry.py` | 修改 | 显式启停集合、Holder、account_connector 解耦 |
| `backend/src/otakuneko_services/provider_management.py` | 修改 | 真实投影 + enable/disable/apply/test_connection |
| `backend/src/otakuneko_backend/provider_api.py` | 修改 | action 路由白名单、409/`current_revision` 错误体 |
| `backend/tests/backend/support/source_settings_store.py` | 新增 | 内存 Store（测试替身） |
| `backend/tests/backend/unit/test_provider_settings.py` | 新增 | Schema/Service 单测（16） |
| `backend/tests/backend/contracts/test_provider_registry_sources.py` | 新增 | 注册表契约（9） |
| `backend/tests/backend/integration/test_source_settings_management.py` | 新增 | 真实 SQLite + Manager 行为（9） |
| `backend/tests/backend/integration/test_source_settings_migrations.py` | 新增 | 迁移升级（SQLite 2 + PostgreSQL 1，无 DSN 跳过） |
| `backend/tests/backend/integration/test_provider_api_source_settings.py` | 新增 | HTTP 写接口契约（9） |

## 3. 持久化层

两库表结构语义一致（`source_settings` 为**应用级全局表**，无 tenant/owner 列，符合契约 §4.1）：

| 列 | SQLite | PostgreSQL | 约束 |
| --- | --- | --- | --- |
| `source_id` | `TEXT PRIMARY KEY` | `TEXT PRIMARY KEY` | `length` 1..128 |
| `enabled` | `INTEGER` | `BOOLEAN` | SQLite `IN (0,1)` |
| `configuration` | `TEXT` | `JSONB` | `json_valid` + `json_type='object'` / `jsonb_typeof='object'` |
| `revision` | `INTEGER` | `INTEGER` | `>= 1` |
| `updated_at` | `TEXT` | `TIMESTAMPTZ` | `NOT NULL` |

- SQLite 表为 `STRICT`，沿用既有迁移风格（版本号 `0015`，PostgreSQL `0014`）。
- 未修改任何历史迁移。
- **教训**：仓库迁移器用 `sql.split(";")` 切分语句，迁移文件注释内不得出现分号，否则会把注释片段当语句执行。
- 仓储：`SourceSettingsRepository(BusinessRepositories)` + `RepositorySourceSettingsStore(repositories)`。
  - `upsert(settings, *, expected_revision)` 使用单条 `INSERT ... ON CONFLICT(source_id) DO UPDATE ... WHERE source_settings.revision = ?`；受影响行数不为 1 时抛 `SourceSettingsConflict(source_id, current_revision)`。
  - `revision` 必须严格 `expected + 1`，防止调用方跳过版本。
  - 缺省 `updated_at` 由仓储写入当前 UTC 时间。

## 4. 服务层 `provider_settings.py`

公开签名：

```python
SourceConfigurationField(
    key: str, label: str,
    type: Literal["string", "secret", "boolean", "integer", "enum"],
    *, required: bool = False, default: Any = None, description: str = "",
    choices: Sequence[str] = (), locked: bool = False,
    validator: Callable[[Any], Any] | None = None,
)
SourceConfigurationSchema(source_id: str, fields: Sequence[SourceConfigurationField])
    .validate(configuration, current=None) -> Mapping[str, Any]
    .public_fields(values) -> list[dict[str, Any]]

@dataclass(frozen=True, slots=True)
class SourceSettings:
    source_id: str; enabled: bool
    configuration: Mapping[str, Any] = MappingProxyType({})
    revision: int = 0          # 0 表示尚未持久化
    updated_at: str | None = None

class SourceSettingsStore(Protocol):
    def list_all(self) -> tuple[SourceSettings, ...]: ...
    def get(self, source_id: str) -> SourceSettings | None: ...
    def upsert(self, settings, *, expected_revision: int | None = None) -> SourceSettings: ...

class SourceSettingsService:
    def __init__(self, *, store, holder: RegistryPublisher, build_snapshot,
                 defaults=(), schemas=None,
                 forced_disabled_source_ids: frozenset[str] = frozenset(),
                 now: Callable[[], datetime] = utc_now) -> None: ...
    def list_all(self) -> tuple[SourceSettings, ...]: ...
    def get(self, source_id: str) -> SourceSettings | None: ...
    def schema(self, source_id: str) -> SourceConfigurationSchema | None: ...
    def source_ids(self) -> tuple[str, ...]: ...
    def current_registry(self): ...  # holder.snapshot()
    def update(self, *, context, source_id: str, enabled: bool | None = None,
               configuration: Mapping[str, Any] | None = None,
               expected_revision: int | None = None) -> SourceSettings: ...
    def apply_persisted(self) -> SourceSettings: ...  # 启动恢复：按持久化状态构建并发布
```

内置 Schema：

- `bangumi.api`：`base_url`（可选 string，默认 `https://api.bgm.tv`；仅 `https`、无 userinfo、端口 443、可信主机 `api.bgm.tv`、无 fragment）、`language`（可选 string，BCP-47 正则）。
- `bangumi.archive`：`archive_url`（可选 string，复用 `archive_datasets._validate_archive_url` 的可信主机集合，避免重复安全规则）。
- 字段之外的一切（`provider_id`/`source_id`/`kind`/`auth_kind`/能力/身份规则）都不是用户可写字段；未知字段直接 `invalid_request`。
- `secret` 字段永不回传值；`locked` 字段只允许提交与当前值相同的值（部署锁定）。
- 可选字段提交空字符串表示「取消设置」，回落默认值。

`update` 的执行顺序（契约 §4.3）：

1. `require_scope(context, catalog.manage)`。
2. 读取当前持久化状态；不存在返回默认 + `not_found` 语义由调用方决定。
3. `expected_revision` 预检，-1 或与当前不符 → `ServiceError("conflict", current_revision=...)`。
4. 部署强制禁用源 → `ServiceError("deployment_locked")`。
5. Schema 校验 → `ServiceError("invalid_request")`。
6. **先构建新快照**（失败则不写库）。
7. `store.upsert(..., expected_revision=current.revision)`；CAS 竞争失败转 `conflict`。
8. `holder.publish(snapshot)` 原子替换；发布异常时按持久化状态重建并重新发布，避免 DB 与运行时永久失配。

`apply_persisted()` 在启动时用持久化值覆盖部署默认值；未持久化的源使用 `defaults`（部署初始默认），仍未配置则用 Schema 默认。旧环境变量只在首次持久化前作为初始默认，不会覆盖已有持久化配置。

## 5. 注册表与 `ProviderRegistryHolder`

- `ProviderRegistry(..., enabled_source_ids: frozenset[str] | None = None)`：
  - 传入时它是**唯一**启停事实，`enabled_by_default` / `enabled_provider_ids` 不再影响 Source 集合；未注册 id → `ValueError`。
  - `lookup(provider_id)`：至少一个 lookup Source 启用时返回其 lookup（按 priority/source_id 稳定排序）。
  - `lookup_source(source_id)`：该 Source 启用时才返回。
  - `importer` 同样按 Source 启停过滤。
  - `account_connector(provider_id)`：只看注册与能力声明，**不受**公共 Source 启停影响（账号同步维持独立可用）。
  - `sources()` 返回**全部已注册** Source（含未启用），供管理视图使用。
  - 未传 `enabled_source_ids` 时保持旧语义（`enabled_by_default & !disabled & provider enabled`），旧测试全部兼容。
- `ProviderConfig` 增加可选 `enabled_source_ids: tuple[str, ...] | None`；`build_registry(configs, *, http_client=None, additional_sources=(), enabled_source_ids=None)` 兼容旧调用，关键字未显式给出时合并各 `ProviderConfig.enabled_source_ids`。
- `ProviderRegistry.snapshot()` 返回 `self`；`ProviderRegistryHolder(registry)`：
  - `snapshot() -> ProviderRegistry` 读出当前不可变快照；
  - `publish(registry)` 在 `threading.Lock` 下原子替换；
  - 其余 `ProviderRegistryPort` 读方法全部委托「当次调用开始时」的快照，满足「一个请求一个快照」。

## 6. 管理服务 `ProviderManager`

```python
ProviderManager(*, registry, archive_datasets,
                authorizable: frozenset[str] = frozenset(),
                settings: SourceSettingsService | None = None,
                now: Callable[[], datetime] = utc_now)
```

- `registry` 可传 `ProviderRegistry` 或 `ProviderRegistryHolder`（旧构造调用保持可用）。
- 视图 `id` 兼容（在线 `bangumi`、Archive `bangumi.archive`），新增 `provider_id`/`source_id`。
- `enabled` 来自持久化 `SourceSettings.enabled`（无 settings 服务时回退注册表真实状态，绝不恒 `True`）。
- `registered` 来自注册表投影；Archive 未启用/未安装仍然 `registered: true`。
- `configured` 与 `availability` 只由**该 Source 自身**的启停 + 配置有效性决定，**不再**因为用户未授权 Bangumi 账户而显示 `needs_configuration`（P4.1 + P2.7 语义）：公共媒体检索不依赖个人账户授权。`availability` 新增 `disabled`（禁用）并保留 `available`/`needs_configuration`（仅当持久化配置校验失败）/`not_ready`/`error`。
- 账户授权状态只出现在两处：`/api/v2/account-bindings` 的 `authorization_status`，以及 `GET .../configuration` 的 `configuration.auth`（`kind`/`configured`/`authorized`）。`auth_kind` 只描述账户连接器，不参与公共检索可用性判断。
- `available_actions` 不再包含 `authorize`；`test_connection` 仅对 `auth_kind == "none"` 且具备 lookup 能力且已启用的在线源提供。
- 真实字段：`configuration_schema`、`configuration`（仅非敏感值）、`revision`、`actions`、`last_test`（进程内最近一次连接测试；未测试为 `{ok: None, error_code: None, checked_at: None}`）。
- 能力词汇统一为 `media_lookup` / `dataset_manage` / `account_connector`；Archive 仍附带旧 `local_search` 以兼容。
- 旧字段 `available_actions`、`resource`、`job`、`detail_path` 语义保留；`detail_path` 改为 `/console/settings/data-sources/{id}`（P5 已确认）。
- 动作：
  - `enable` / `disable`（body `expected_revision` 可选）：持久化 → 重建快照 → 原子发布，返回最新视图。
  - `apply`（body `configuration`、`expected_revision`）：校验 + CAS + 发布；冲突返回 409 与 `current_revision`。
  - `test_connection`：保留原行为与响应 `{ok, error_code}`，并记录 `checked_at`。
  - archive 的 `download/import/cancel/retry/update/check_update` 保持原语义。
  - `authorize` 不再出现在任何视图动作中；`POST .../actions/authorize` 仍保留为**账户页跳转兼容入口**（仅当 `http_api` 注入了 OAuth 回调时可用，由 `_authorize_provider` 校验 provider/flow），不再要求它出现在 `available_actions` 里。
- 写路径失败时不会写入半成品：先校验/构建快照，后持久化，最后发布；CAS 失败返回冲突且旧配置仍可用。

## 7. HTTP API

`create_provider_routes(*, context_factory, manager, bindings=None, authorize=None)` 签名未变，路由未变：

- `GET /api/v2/catalog/providers`
- `GET /api/v2/catalog/providers/{provider_id}`
- `GET /api/v2/catalog/providers/{provider_id}/configuration`
- `POST /api/v2/catalog/providers/{provider_id}/actions/{action}`（含 `enable`/`disable`/`apply`/`test_connection`/`authorize` 与 archive 动作）

写接口经 `context_factory` 得到的 context 统一 `require_scope(catalog.manage)`；本地 owner 以外主体返回 403 `permission_denied`。错误映射新增：`deployment_locked` → 409；`conflict` 错误体在 `error` 内附 `current_revision`（其他错误体形状不变）。请求体字段白名单加入 `configuration`、`expected_revision`，未知字段 400。HTTP 接线无需修改（`http_api.py` 现有 `dataset_context` 已对本地 owner 授予 `catalog.manage`）。

## 8. 行为验证（新增测试覆盖）

- 禁用 `bangumi.api` 后 Archive 仍 registered/enabled 且 `lookup_source("bangumi.archive")` 可用；反向禁用 Archive 后在线 lookup 仍可用。
- 配置持久化 + 模拟重启（新建 Holder 并 `apply_persisted()`）恢复语言/URL 与禁用状态。
- 并发更新：旧 `expected_revision` 返回冲突并携带当前 revision；SQL 层 CAS 在行数不匹配时抛冲突（无丢失更新）。
- 未授权（无 `catalog.manage`）用户写 enable/disable/apply 均 403。
- 非法配置（如 `http://evil.example`）返回 `invalid_request`，注册表快照身份不变、revision 不变。
- `ProviderManager` 不再返回假 `enabled=True`；禁用后 `availability="disabled"` 且不再提供连接测试动作。
- 公共检索与账户授权解耦：未绑定账户（或凭据不可用导致 binding 为 unauthorized）时，`bangumi.api` 仍 `configured: true` / `availability: "available"`，视图 `available_actions` 不出现 `authorize`；授权状态只体现在 `configuration.auth` 与 `/api/v2/account-bindings`。
- 视图双入口：`get_provider`/`configuration`/`perform_action` 同时接受 `id`（`bangumi`/`bangumi.archive`）与 `source_id`（`bangumi.api`/`bangumi.archive`）；`detail_path` 使用 `source_id`。
- SQLite 迁移：从 0014 升级到 0015、`PRAGMA integrity_check`/`foreign_key_check`、CHECK 约束违规被拒绝、重复 migrate 幂等。
- PostgreSQL 迁移：有 `OTAKUNEKO_TEST_POSTGRES_DSN` 时执行升级与仓储往返；无 DSN 按仓库惯例 skip（skip 原因明确，不是假通过）。

## 9. 测试与门禁（真实命令与结果）

工作目录 `backend/`，统一前缀 `$env:UV_CACHE_DIR="$PWD\.artifacts\uvcache"`。

| 命令 | 结果 |
| --- | --- |
| `uv run --locked python -m pytest tests/backend/unit/test_provider_settings.py -q` | 16 passed |
| `uv run --locked python -m pytest tests/backend/contracts/test_provider_registry_sources.py -q` | 9 passed |
| `uv run --locked python -m pytest tests/backend/integration/test_source_settings_management.py -q` | 10 passed |
| `uv run --locked python -m pytest tests/backend/integration/test_source_settings_migrations.py -q` | 2 passed, 1 skipped（PostgreSQL 无 DSN） |
| `uv run --locked python -m pytest tests/backend/integration/test_provider_api_source_settings.py tests/backend/integration/test_provider_api.py -q` | 17 passed |
| 上述 P2 新增/相关测试文件合跑（7 个文件） | **61 passed, 1 skipped**（skip=PostgreSQL DSN 未配置） |
| `uv run --locked python -m pytest tests/backend/unit tests/backend/contracts tests/backend/security tests/backend/architecture -q` | **607 passed, 7 skipped**（41.15s） |
| `uv run --locked python -m ruff check <P2 变更文件>` | All checks passed |
| `uv run --locked python -m mypy --strict <P2 五个源文件>` | Success: no issues found in 5 source files |
| `uv run --locked python -m mypy --strict src/otakuneko_services src/otakuneko_infrastructure src/otakuneko_backend` | 32 errors in 11 files，全部位于 P2 未修改文件（archive/catalog/business_jobs/mcp 等既有告警） |

集成套件（`tests/backend/integration`）以**逐文件独立进程**方式执行（本环境下单进程整目录运行会在 MCP/HTTP 测试段停滞，见下）：61 个文件，**438 passed, 3 failed, 9 skipped**；3 个失败全部是 `test_http_agent_api.py` 的 SSE/组合测试，原因是**并行改动中的 `agent_http_api.py` 给 `list_events` 增加了 `after` 参数而测试替身尚未同步**（P2 未修改这些文件），单独复跑同样失败，与 P2 变更无关。跳过 9 项均为 PostgreSQL DSN 未配置。

单进程整目录运行停滞证据：`pytest tests/backend/integration -v` 在 `test_mcp_directory_api.py` 最后一个通过用例之后不再推进（日志 `.artifacts/p2-integration-v.log` 最后写入 20:18，36+ 分钟无输出）；该文件单独运行 11 passed / 33s，其它文件单独运行亦通过。因此采用逐文件聚合作为集成套件真实结果，未跳过任何 P2 相关文件。

全量业务套件结果：非集成套件 607 passed / 7 skipped；集成套件 438 passed / 3 failed（均为上述并行的非 P2 文件）/ 9 skipped；P2 自身新增与相关测试合跑 61 passed / 1 skipped。没有删除、放宽或无故 skip 任何测试。

## 10. 接线状态（Lead 已完成，P2 复核）

P2 未修改 `composition.py` / `http_api.py`。Lead 已按本报告初版补丁在 `backend/src/otakuneko_backend/composition.py` 完成接线，P2 复核当前实现如下（供 P6 报告引用）：

```python
# composition.py build_services()
archive_sources = _archive_source_registrations(archive_lookup)  # 不再依赖 bangumi_enabled

def _build_snapshot(effective: Sequence[SourceSettings]) -> ProviderRegistry:
    return build_registry(
        provider_configs,
        http_client=provider_http_client,
        additional_sources=archive_sources,
        enabled_source_ids=frozenset(s.source_id for s in effective if s.enabled),
    )

source_defaults = (
    SourceSettings("bangumi.api", enabled=config.bangumi_enabled),
    SourceSettings("bangumi.archive", enabled=config.bangumi_enabled),
)
forced_disabled_sources = frozenset(
    source_id
    for provider_config in provider_configs
    for source_id in provider_config.disabled_source_ids
)
providers = ProviderRegistryHolder(_build_snapshot(source_defaults))   # 启动快照
source_settings = SourceSettingsService(
    store=RepositorySourceSettingsStore(repositories),
    holder=providers,
    build_snapshot=_build_snapshot,
    defaults=source_defaults,
    forced_disabled_source_ids=forced_disabled_sources,
)
source_settings.apply_persisted()      # 持久化配置覆盖部署默认并原子发布

catalog = CatalogService(repositories, providers)
# BackendServices.providers: ProviderRegistryPort = providers
# AccountSyncService(..., providers=providers)
provider_manager = ProviderManager(
    registry=providers,
    archive_datasets=archive_datasets,
    authorizable=authorizable,
    settings=source_settings,
)
```

注意事项（P6/后续维护）：

1. **HTTP 路由无需改动**：`create_provider_routes(...)` 已支持 enable/disable/apply；`dataset_context` 已给本地 owner `catalog.manage`。
2. `build_snapshot` 每次配置变更都会新建 `ProviderRegistry`；旧快照的 provider httpx client 目前不关闭（见 §11.1，Lead 已确认按已知限制记录）。
3. `defaults` 只用于「首次持久化前」；`OTAKUNEKO_BANGUMI_ENABLED` 是初始默认，升级后不会覆盖已持久化配置。
4. `repository_sets.py`/`database.py` 无需修改：新迁移按 `[0-9]{4}_*.sql` 顺序自动纳入校验账本。
5. `http_api.py` 中 `_provider_directory(runtime_services.providers)` 的静态注解可放宽为 `ProviderRegistryPort`（运行期已传入 holder，非阻塞项）。

## 11. 风险与未决事项

1. **旧 HTTP 客户端回收（已决定：接受 GC）**：`build_snapshot` 每次生成新 `ProviderRegistry`，其中 provider 注册可能持有 httpx 客户端；本轮**不新增** `ProviderRegistry.close()` 契约，`ProviderRegistryHolder.publish` 不关闭被替换的快照，旧客户端由 GC 回收。配置变更频率低，被视为已知限制；若后续需要确定性释放，可在 P6 之后增加 `ProviderRegistry.close()`/`ProviderRegistryHolder.publish` 释放旧快照的契约（会同时影响 CatalogService/AccountSyncService 读路径，需要单独评审）。
2. **`last_test` 为进程内状态**：重启后清空，符合 P5 约定（不触发真实探测、不持久化凭据/结果）。
3. **`test_connection` 对在线源仍会发起真实 lookup**：仅在显式动作时发生，沿用既有行为；离线 Archive 不参与。
4. **部署锁定**：`forced_disabled_source_ids` 只阻止「启用」，允许读配置与关闭；字段级 `locked` 只允许提交原值。
5. **并发写入**：CAS 在单条 SQL 上完成；同一进程的发布由 `threading.Lock` 串行。跨进程多实例共享 DB 时，最后发布者胜出，其他实例需重启或后续增加通知机制（当前契约未要求）。
6. **Archive 注册与启用的历史语义变化**：过去 `OTAKUNEKO_BANGUMI_ENABLED=false` 时 Archive 完全不注册；新接线后 Archive 始终注册、初始默认跟随开关。管理视图会显示「已注册但禁用」，这是契约 §8 要求，旧测试断言已相应更新。
7. **`last_test` 为进程内状态**：重启后清空，符合 P5 约定；本轮有意不持久化（不写凭据/探测结果），P6 报告中作为遗留项记录。
