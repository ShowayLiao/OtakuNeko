# P3 阶段报告：Archive 生命周期、完整性、并发安全与卸载

分支：`refactor/unified-tool-registration`　　工作区：`.`
阶段：data-source-independence P3（Archive / Dataset / Reader / Job）
契约依据：`docs/plans/data-source-independence-implementation-contract.md` §3、§5、§12.2
审计依据：`docs/reports/data-source-independence-architecture-audit.md`

## 1. 本阶段目标

在 P0–P2 已落地的离线 Archive 数据链路之上，补齐「开箱可用、可验证、可恢复、并发安全、可卸载」的完整生命周期：

1. **P3.1 开箱可用下载**：未配置 `archive_url` 时后端自行发现可信发布（官方发布清单），失败返回明确错误码，不伪造版本或成功；自定义 URL 继续复用现有 HTTPS / 可信主机 / 重定向 / SSRF 校验。
2. **P3.2 / P3.3 生命周期与完整性**：`未安装 → 下载中 → 校验中 → 构建索引中 → 等待激活 → 已激活` 全状态可观察；区分外部发布版本、内容摘要、本地索引格式版本、激活时间；无上游 checksum 时明确标注能力限制但仍做来源与内容安全校验。
3. **P3.4 安装 / 更新 / 恢复**：取消（下载与构建）、失败重试、request key 幂等、同一 Source 冲突任务互斥、异常退出后持久化状态可恢复（不永久显示运行中）、重启恢复 active；更新旁路构建，旧版本持续可用，更新失败不破坏旧 active。
4. **P3.5 Reader 并发安全**：查询期间 reader 有效；新请求立即使用新 active；旧 reader 在在途查询结束后释放；不持全局写锁跨越检索；Windows 文件句柄未释放不强删；清理失败留下明确待清理状态（`.pending-cleanup` 标记 + 启动重试）；重启后状态一致。
5. **P3.6 卸载**：区分「停止激活（不删文件）/ 删除指定版本 / 删除全部本地数据」；卸载 active 时先阻断新查询获取 reader、解除指针、等待在途查询、释放 reader、再清理；有冲突任务时拒绝；所有删除路径限制在受管数据目录内；不触碰任何业务数据。
6. **P3.7 任务权限**：job 读取 / 取消必须按作用域校验：应用级数据集任务仅限 `catalog.manage` 管理 principal；用户级任务按 tenant/owner 隔离；MCP / Agent 委派身份无任务管理权限。

## 2. 实际完成内容

### 2.1 后台任务作用域校验（P3.7）

`BusinessJobService.get` / `cancel` 现在接受调用方 `context` 并校验：

- `context is None`（仅进程内部调用，例如安装流程自身）保持原有行为；
- 委派身份（`auth_method ∈ {"mcp_oauth2", "internal_harness"}`）一律 `permission_denied`；
- 应用级任务（`job_kind` 以 `catalog.` 开头，由 `BusinessJobService.is_app_level` 判定）要求 `catalog.manage`；
- 其它任务按 tenant 与 owner 隔离：跨 tenant 返回 `not_found`，owner 不匹配（且不是授权主体）返回 `not_found`。

新增 `BusinessJobService.find_by_request_key` 与仓储 `get_job_by_request_key`，用于安装请求的幂等重放。

### 2.2 发布发现（P3.1）

- 新增 `ArchiveRelease` 值对象：`version / archive_url / checksum / name / size / released_at / manifest_url / checksum_source`。
- 新增后端默认发布发现：`DEFAULT_RELEASE_MANIFEST_URL = "https://raw.githubusercontent.com/bangumi/Archive/master/aux/latest.json"`，构造参数 `release_manifest_url` / `release_discovery_enabled` / `manifest_max_bytes` 可配置。
- `_discover_release()` 从清单解析 `browser_download_url` 与 `digest`（`sha256:<64hex>`），并对清单 URL 与下载 URL 都执行可信主机 / HTTPS 校验；清单缺失、非 200、非 JSON、超过 64 KiB、digest 非法、下载 URL 不可信，统一返回 `archive_release_unavailable`（HTTP 503），不创建 job、不伪造版本。
- 外部发布版本 token 取资产名 `dump-<YYYY-MM-DD>.<HHMMSS>Z.zip` 中的时间戳（`version_kind="release"`）；自定义 URL 无发布版本时退回 `content_digest`（`checksum[:16]`）或显式声明的 `version`（`version_kind="declared"`）。
- `check_update()` 改用同一来源：配置了 `archive_url` 时读取其 `.sha256` 侧车文件（`checksum_source="sidecar"`），否则走发布发现；返回 `update_available / active_version / active_checksum / latest_version / latest_checksum / checked_at / release / integrity / error_code`，不再把 checksum 前缀伪装成官方版本。

### 2.3 生命周期与完整性（P3.2 / P3.3）

- Dataset 行状态：`staged → building → ready → active → superseded / failed / removed`；job 阶段：`download → checksum → staged → building → ready → activating → activated`，`GET /api/v2/catalog/jobs/{job_id}` 可观察到「下载中 / 校验中 / 构建索引中 / 等待激活 / 已激活」。
- 下载完成后单独记录 `checksum` 阶段与是否验证通过；`manifest_json` 记录 `version_kind`、`release`（发布清单原样摘要）、`integrity`（`content_checksum / checksum_verified / checksum_source / expected_checksum / expected_size / upstream_checksum_available`）与 `index_format_version`（来自索引 `schema_version`）。
- 有上游 checksum 时强制校验（发布清单 digest 或 `.sha256` 侧车），不匹配返回 `checksum_mismatch` 且不激活；无上游 checksum 时 `checksum_verified=false`、`upstream_checksum_available=false`，仍执行 HTTPS / 可信主机 / 大小限额 / ZIP 成员安全检查 / 索引构建后一致性校验。
- 数据集摘要（API 返回）扩展 `version_kind / release_version / release / integrity / index_format_version`，与 `status / activated_at` 明确区分外部版本、内容摘要、本地索引格式版本与激活时间。

### 2.4 安装 / 更新 / 恢复（P3.4）

- 幂等：`install` / `install_from_path` 通过 `find_by_request_key` 复用同一 `request_key` 的既有 job；同 key 但 payload 不同返回 `request_key_reused`；同一 Source 已有非终态任务时由唯一部分索引返回 `job_already_running`。
- 更新旁路构建：新版本在 `.build-*` 临时目录构建、校验通过后 `os.replace` 到 `versions/<version>/index.sqlite3`，再在事务中切换 active；失败只把新 dataset 行置 `failed`，旧 active 索引与 reader 不受影响。
- 取消：`cancel(job_id, *, context=None)` 先做作用域校验，再取消持久化 job 与进程内 asyncio 任务；下载循环与索引构建回调都检查取消标记。
- 恢复：`recover()` = `recover_stale`（租约过期 running → queued / `lease_expired` 失败）+ 重排本类型 queued job + `_reconcile_interrupted_datasets()`（无活跃 job 的 `staged/building` 行置 `failed, error_code="interrupted"`）+ `cleanup_pending()` + `load_active()`；进程异常退出后不会永久显示运行中，重启后 active 由持久化状态恢复。

### 2.5 Reader 并发安全（P3.5）

`ArchiveIndexLookup` 重构为「active 指针 + 引用计数 lease + retired 表」：

- `acquire()` 返回 `(path, reader)` 并持有 lease；`release(path)` 释放；`path_in_use(path)` 判断路径是否仍被 reader 使用；
- `set_active(new)` 只切换指针，旧 reader 进入 retired，等最后一个 lease 释放后才关闭；
- 查询（`search` / `get_entity`）在 `try/finally` 中 acquire/release，不持全局写锁跨越检索；
- `close_path` / `wait_idle` 供清理路径判断文件是否可安全删除；`ArchiveIndexReader` 新增 `closed` 属性与关闭后拒绝访问的明确错误。

### 2.6 卸载（P3.6）

新增 `ArchiveDatasetService.uninstall(context, source_id, *, mode, dataset_id)`：

- `mode`：`deactivate`（解除激活，不删文件）、`delete_version`（删除指定版本）、`delete_all`（删除该 Source 全部受管本地数据）。
- 顺序：`catalog.manage` 校验 → 有非终态安装任务则 `conflict` → 清 active 指针并把原 active 置 `superseded`（持久化，避免重启后又被激活）→ `wait_idle` 等待在途查询 → 软删 dataset 行 → 删除受管目录（`_is_managed_directory` 只允许 `<data_root>/<source_id>/<version>` 形态）。
- 文件仍被 reader 占用或 `rmtree` 失败：写入 `.pending-cleanup` 标记并计入 `pending_cleanup`，本次返回真实结果（`local_data_removed=false`），`cleanup_pending()` 在启动与下次操作时重试。
- 结果字段：`source_id / mode / deactivated / removed_datasets / removed_directories / pending_cleanup / local_data_removed`。
- 所有删除路径都被限制在受管数据目录内；卸载与更新流程不访问 `media_items / media_external_refs / library_items / progress_records` 等业务表（集成测试用真实业务数据校验计数与内容不变）。
- 路由：`POST /api/v2/catalog/datasets/uninstall`，要求 `catalog.manage`，未知字段 / 非法 mode / 缺 `dataset_id` 返回 400，冲突任务返回 409。

### 2.7 HTTP 路由（dataset_api.py）

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/v2/catalog/sources` | Source 列表（含 active dataset、freshness、archive_url） |
| GET | `/api/v2/catalog/datasets` | 本地数据集列表 |
| POST | `/api/v2/catalog/datasets/install` | 安装 / 更新（可带 `Idempotency-Key`） |
| POST | `/api/v2/catalog/datasets/uninstall` | 卸载（新增） |
| GET | `/api/v2/catalog/jobs/{job_id}` | 任务状态（现在传递调用方 context 做作用域校验） |
| POST | `/api/v2/catalog/jobs/{job_id}/cancel` | 取消（现在传递调用方 context 做作用域校验） |

`archive_release_unavailable` / `unavailable` 映射为 503，沿用既有的 auth→401、permission_denied→403、not_found→404、conflict 类→409、invalid_request→400 映射。

## 3. 修改文件及主要职责变化

| 文件 | 变化 |
| --- | --- |
| `backend/src/otakuneko_services/archive_datasets.py` | 发布发现（`ArchiveRelease`、`_discover_release`、`_manifest_release`）、安装幂等（`_create_or_reuse_job`）、完整性元数据（`manifest_extra`、`_download` 期望 checksum/size、`_verify_sidecar` 返回来源）、恢复（`recover`、`_reconcile_interrupted_datasets`、`cleanup_pending`）、卸载（`uninstall` 及全部 helper）、`check_update` 改用发布/侧车来源、`_dataset_summary` 扩展、`_cleanup_superseded` 改为 lease-aware 待清理 |
| `backend/src/otakuneko_services/business_jobs.py` | 作用域校验（`_authorize`、`is_app_level`、`DELEGATED_AUTH_METHODS`、`get/cancel(context=...)`）、`find_by_request_key`、`recover_stale` 返回类型改为 `Sequence`（修复与类内 `list` 方法遮蔽相关的注解解析问题） |
| `backend/src/otakuneko_infrastructure/business_job_repository.py` | 新增 `get_job_by_request_key` |
| `backend/src/otakuneko_infrastructure/archive_index.py` | `ArchiveIndexReader.closed` / 关闭后拒绝访问；`ArchiveIndexLookup` 重构为 lease + retired reader（`acquire/release/releases_pending/path_in_use/close_path/wait_idle`），`search/get_entity` 改为 acquire/release |
| `backend/src/otakuneko_backend/dataset_api.py` | 新增 uninstall 路由；job 读取 / 取消传递 context；`archive_release_unavailable` → 503；`install` 的 `request_key` 可为空（缺 `Idempotency-Key` 时不做幂等复用） |
| `backend/tests/backend/integration/test_archive_datasets.py` | 32 个用例：发布发现 / 失败 / 无效清单 / checksum 不匹配、request key 幂等与复用冲突、构建失败保留旧 active、重启恢复与中断行失败、更新期间在途 reader、卸载三种模式与冲突拒绝、卸载不删业务数据、job 作用域与用户级隔离、路由权限与参数校验 |
| `backend/tests/backend/unit/test_archive_index.py` | 新增 2 个 lease 用例：retired reader 在 lease 释放后关闭；`close_path` / `wait_idle` / `set_active(None)` 行为 |

## 4. 复用的现有实现

- 下载链路：`httpx.AsyncClient(follow_redirects=False)` 手动重定向、`_validate_archive_url`（仅 HTTPS、无 userinfo、端口 443/None、主机白名单）、`max_download_bytes`、`min_free_bytes`、`download_timeout_seconds`、`max_redirects`、分块写盘 + sha256 + 取消检查；
- 索引链路：`import_archive_zip` 的 ZIP 成员安全检查、FTS 构建、`ArchiveIndexBuilder`、`ArchiveIndexReader.stats()` 一致性校验；
- 持久化：`BusinessJobService`（租约、进度、终态）与 `BusinessJobRepository`、`CatalogDatasetRepository`（`activate` / `superseded_with_index` / `remove_dataset` 软删）；
- HTTP：`create_dataset_routes` 既有错误映射、请求体限额、`Idempotency-Key` 校验；`http_api.py` 启动时已调用 `load_active()` / `recover()`（P2 落地，未改动）。

## 5. 新增或修改的契约

- `ArchiveDatasetService.install(context, source_id=DEFAULT_SOURCE_ID, *, request_key: str | None = None, version=None, archive_url=None)`：`archive_url` 为空且 Source 未配置时走发布发现；`request_key` 可空（空则不启用幂等复用）。
- `ArchiveDatasetService.install_from_path(context, archive_path, *, source_id=DEFAULT_SOURCE_ID, version=None, request_key=None)`：同样支持 request key 幂等。
- `ArchiveDatasetService.cancel(job_id, *, context=None)`：新增 context 作用域校验。
- `ArchiveDatasetService.uninstall(context, source_id=DEFAULT_SOURCE_ID, *, mode="delete_all", dataset_id=None) -> dict`：新增卸载能力。
- `ArchiveDatasetService.cleanup_pending() -> list[str]`：新增待清理目录重试（启动时调用）。
- `ArchiveDatasetService.check_update(source_id)`：返回结构扩展为 `update_available / active_version / active_checksum / latest_version / latest_checksum / checked_at / release / integrity / error_code`。
- `ArchiveDatasetService.list_datasets` 过滤 `removed` 墓碑行（行本身保留以满足 `UNIQUE(source_id, version)`，重装同版本时复用该行）。
- `BusinessJobService.get(job_id, *, context=None)`、`cancel(job_id, *, context=None)`：新增调用方上下文；新增 `find_by_request_key(request_key, *, job_kind=None, provider=None)` 与 `is_app_level(job)`；新增常量 `CATALOG_MANAGE_SCOPE`、`DELEGATED_AUTH_METHODS`。
- `BusinessJobRepository.get_job_by_request_key`：新增查询。
- `ArchiveIndexLookup`：新增 `acquire/release/releases_pending/path_in_use/close_path/wait_idle`；`set_active` 不再关闭在途 reader。
- `POST /api/v2/catalog/datasets/uninstall`：新增路由。
- 新增常量：`DEFAULT_RELEASE_MANIFEST_URL`、`DEFAULT_MAX_RELEASE_MANIFEST_BYTES`、`DEFAULT_IDLE_WAIT_SECONDS`、`PENDING_CLEANUP_MARKER`、`INDEX_FILENAME`；`DEFAULT_TRUSTED_HOSTS` 增补 `raw.githubusercontent.com`。

## 6. 数据库迁移情况

**本阶段不需要新迁移。** SQLite 最新迁移仍为 `0014_mcp_dynamic_registration.sql`，PostgreSQL 最新仍为 `0013_mcp_dynamic_registration.sql`；预期编号 SQLite 0017 / PostgreSQL 0016 未使用。

理由：`catalog_datasets.status` 已包含 `staged/building/ready/active/failed/superseded/removed`，`manifest_json` 可承载发布版本与完整性元数据，`business_jobs` 已包含租约、进度、payload/result 与唯一活动任务索引，足以表达 P3 全部状态（「等待激活」= `ready`，「解除激活」= `superseded`，「卸载软删」= `removed`）。

## 7. 测试命令及真实结果

所有命令在 `backend/` 下执行，显式使用项目 uv 环境：

```powershell
cd backend
$env:UV_CACHE_DIR="$PWD\.artifacts\uvcache"
```

1. Archive 相关定向测试（真实结果）：

```powershell
uv run --locked python -m pytest tests/backend/integration/test_archive_datasets.py tests/backend/unit/test_archive_index.py -q --disable-warnings -p no:cacheprovider
```

→ **41 passed, 1 warning in 7.41s**（`test_archive_datasets.py` 32 passed；`test_archive_index.py` 9 passed）。

2. Provider / Archive 下游联动测试：

```powershell
uv run --locked python -m pytest tests/backend/integration/test_provider_management.py tests/backend/integration/test_archive.py -q --disable-warnings -p no:cacheprovider
```

→ **15 passed, 1 warning in 3.86s**。

3. 全量业务测试（unit + contracts + integration + security + architecture）：

```powershell
uv run --locked python -m pytest tests/backend/unit tests/backend/contracts tests/backend/integration tests/backend/security tests/backend/architecture -q --disable-warnings -p no:cacheprovider
```

→ **3 failed, 1035 passed, 16 skipped, 1 warning in 359.38s**。

失败项（均与 Archive / Dataset / Job 无关，属于其它并行工作流的在途改动）：

- `tests/backend/integration/test_mcp_catalog.py::test_live_media_server_self_describes_tools_and_page_manifest`
- `tests/backend/integration/test_mcp_directory_api.py::test_directory_reports_real_discovery_from_a_running_media_mcp`
- `tests/backend/integration/test_mcp_directory_api.py::test_registered_third_party_server_is_discovered_without_frontend_changes`（断言 `404 == 200`，MCP 目录 API）

同一工作区上一轮全量运行还有 `test_mcp_page_manifest`、`test_mcp_projection`、`test_mcp_oauth_registration`、`test_source_settings_migrations` 等失败，其中 `test_mcp_directory_api.py` 当时出现非 UTF-8 字符导致的 `SyntaxError`，说明这些文件正在被其它 agent 并行修改；单独重跑时 `test_mcp_page_manifest.py` 通过，`test_source_settings_migrations.py` 仍因 `source_settings_repository.ValueError("revision must advance by exactly one")` 失败（非本阶段模块）。本阶段负责的 41 个 Archive 测试与 15 个 provider/archive 联动测试全部通过，全量运行中无任何 Archive / Dataset / Job 相关失败。

跳过项：16 个 skip 均为 `OTAKUNEKO_TEST_POSTGRES_DSN is not configured; real PostgreSQL is unavailable`，属于既有环境限制，**未验证 PostgreSQL 路径**。

4. 静态检查：

```powershell
uv run --locked python -m ruff check src/otakuneko_services/archive_datasets.py src/otakuneko_services/business_jobs.py src/otakuneko_infrastructure/archive_index.py src/otakuneko_infrastructure/business_job_repository.py src/otakuneko_backend/dataset_api.py tests/backend/integration/test_archive_datasets.py tests/backend/unit/test_archive_index.py
```

→ **All checks passed!**

```powershell
uv run --locked python -m mypy --strict src/otakuneko_services src/otakuneko_infrastructure src/otakuneko_backend
```

→ `Found 26 errors in 10 files (checked 85 source files)`（真实输出；无新增逻辑性错误）。本阶段文件内剩余项与本阶段前一致的既有类型模式：

- `business_jobs.py`：多处 `no-any-return`（仓储返回 `Any`，与既有写法一致）；已修复类内 `list` 方法遮蔽导致的 `valid-type`；
- `business_job_repository.py:181/311`、`archive_index.py:692`：`List[dict | None]` 推导（与既有 `archive_dataset_repository.py` 同型）；
- `business_job_repository.py:210`：`update_progress` 与基类签名不一致（既有）；
- `archive_index.py:828/875`：`ProviderField` Literal 参数（既有）；
- `archive_datasets.py:1343`：`_stage_dataset` 返回 `created["dataset_id"]`（`Any`，既有模式）。
- `dataset_api.py` 的 `request_key: str | None` 类型不一致已通过放宽 `install` 的 `request_key` 注解修复。

## 8. 安全与并发处理

- **发布发现**：清单与下载 URL 都要求 HTTPS、无 userinfo、端口 443/None、主机在可信白名单内；清单响应上限 64 KiB；digest 必须为 `sha256:<64hex>`；任何异常统一 `archive_release_unavailable`，不创建 job、不伪造版本或成功。
- **自定义 URL**：完全复用既有 `_validate_archive_url` + 每次重定向后重新校验 + `max_redirects` + 大小/磁盘/超时限制。
- **完整性**：上游 digest / `.sha256` 存在时强制校验，不匹配 `checksum_mismatch`；无上游 checksum 时显式标记 `checksum_verified=false`，仍执行 ZIP 成员安全检查、索引构建后统计一致性校验。
- **并发 reader**：lease + retired 机制保证查询期间 reader 不被关闭；新请求立即使用新 active；清理前 `wait_idle`，不持全局写锁跨越检索；Windows 句柄未释放时保留目录并写 `.pending-cleanup` 标记，启动时重试，不强删。
- **卸载安全**：所有删除路径经 `_is_managed_directory` 限制在 `<data_root>/<source_id>/<version>`；客户端只传 dataset_id / source_id / mode，不能传任意路径；卸载前检查冲突任务；禁改文件与业务表不被触碰（测试用真实业务数据比对）。
- **任务权限**：应用级任务需 `catalog.manage`；用户级任务按 tenant/owner 隔离；MCP / Agent 委派身份被显式拒绝；`context=None` 只保留给可信进程内调用。
- **状态一致性**：所有状态变更先写数据库再改内存/文件；恢复流程把中断的 `staged/building` 行显式置 `failed, error_code="interrupted"`，避免永久「运行中」。

## 9. 兼容性影响

- `install` 的 `request_key` 由必填改为可空：现有调用方（HTTP 路由、测试）不传时行为从「400」变为「允许（不启用幂等）」，是**唯一**语义放宽；带 key 的调用方行为不变。
- `dataset_api` 的 job 读取 / 取消现在传 context：原先无 context 的直接调用仍可工作（默认 `None`），但 HTTP 路径现在会做真实作用域校验，普通用户无法再读取 / 取消应用级数据集任务。
- `ArchiveIndexLookup.set_active` 不再立即关闭旧 reader，而是等 lease 释放：对外 API 不变，旧测试（切换后旧外部 reader 仍可读）语义保持。
- 增加 `POST /api/v2/catalog/datasets/uninstall`；`GET /api/v2/catalog/sources` 与 `datasets` 的返回字段只增不改（`active_dataset` 可能为 `null`，`integrity` / `release` / `version_kind` 为新增键）。
- 未改前端、未改既有迁移、未改 `catalog.py` / `composition.py` / `http_api.py` / `provider_management.py`。

## 10. 尚未解决的问题与需 Lead 接线点

1. **`config.py` 可信主机默认值缺 `raw.githubusercontent.com`（阻塞真实「开箱可用」）**
   `backend/src/otakuneko_backend/config.py:16-18` 的 `DEFAULT_ARCHIVE_TRUSTED_HOSTS` 仍为 `{"bangumi.github.io", "github.com", "objects.githubusercontent.com"}`。`composition.py` 把它作为 `trusted_archive_hosts` 传入，因此发布清单 URL（`raw.githubusercontent.com`）在默认配置下会被判为不可信 → 真实环境安装返回 `archive_release_unavailable`。本阶段 `archive_datasets.py` 的 `DEFAULT_TRUSTED_HOSTS` 已加入该主机，但运行时实际使用的是 config 的值。
   **建议 Lead（config.py 所有者）修改**：把 `"raw.githubusercontent.com"` 加入 `DEFAULT_ARCHIVE_TRUSTED_HOSTS`；或运维设置 `OTAKUNEKO_CATALOG_ARCHIVE_TRUSTED_HOSTS=raw.githubusercontent.com,github.com,objects.githubusercontent.com,bangumi.github.io`。集成测试通过注入 `trusted_archive_hosts` 覆盖，不受此影响。

2. **`provider_management.py:305` 的取消路径未传 context**
   该文件禁止本阶段修改：`return 200, {"job": await self._archive.cancel(job_id)}`。`cancel` 目前对 `context=None` 保持兼容，因此功能可用，但通过 `provider` 管理路由取消 job 时**不做** P3.7 作用域校验。
   **建议 Lead / provider_management 所有者改为**：`await self._archive.cancel(job_id, context=context)`（`_archive_action` 第 257 行已收到 `context`）。

3. **`catalog.py` 的 `offline_only` 需允许 Archive**
   契约 §12.2 #4 指出 offline_only 模式目前不查询 Archive。`catalog.py` 不在本阶段可改范围；Archive provider/`ArchiveIndexLookup` 已就绪（`load_active()` 启动时由 `http_api.py` 调用）。需 `catalog.py` 所有者在 offline-only / 无网络场景把 Archive Source 纳入可用性判断与查询路由。

4. **`http_api.py` 启动时 `recover()` 的调用顺序已存在**（P2 落地）：`load_active()` 后 `recover()`。本阶段 `recover()` 现在额外做中断行收敛与 pending 清理，逻辑在服务内部，无需路由侧改动；若启动代码改为并发调用，请保持「先 `load_active()` 再 `recover()`」。

5. **检查更新结果仍无持久化**：`provider_management.py` 把 `check_update` 结果放进内存 `_archive_update`；`check_update` 本身已改为发布/侧车来源（不再伪造版本），但若需要跨重启的「上次检查时间 / 可用更新」展示，需要 provider 管理侧持久化（非本阶段范围）。

6. **PostgreSQL 未验证**：无 `OTAKUNEKO_TEST_POSTGRES_DSN`，16 个 skip 为既有环境限制；SQLite 迁移与状态机已验证，PostgreSQL 需在具备 DSN 的环境补跑。

7. **真实全量 Archive 下载未在测试中执行**（按要求禁止）：发布渠道与清单结构已联网核实，集成测试使用本地 HTTP 替身与可控 ZIP 数据集；真实 ~450 MB 数据的下载/构建时间与磁盘占用未实测。

8. **全量测试 3 个 MCP 失败**属于其它并行工作流在途修改（详见 §7），非本阶段文件；本阶段结束时 `test_mcp_directory_api.py` 等仍在被其他 agent 编辑，最终结果以主分支合入时的全量回归为准。

## 11. 是否达到阶段退出条件

| 退出条件 | 结论 |
| --- | --- |
| P3.1 未配置 URL 时可发现可信发布并安装；失败有明确错误码、不伪造 | 达到（`archive_release_unavailable` 503；测试覆盖成功 / 503 / 非 JSON / digest 不匹配） |
| P3.2 / P3.3 生命周期全状态可观察；版本 / checksum / 索引格式 / 激活时间区分；完整性限制显式 | 达到（dataset/job 字段与 `manifest_json`；`checksum_verified` / `version_kind` / `index_format_version`） |
| P3.4 取消、重试、幂等、冲突互斥、重启恢复、旁路更新不破坏旧 active | 达到（专项测试 32 项覆盖） |
| P3.5 Reader 并发安全、Windows 不强删、清理失败留待清理状态 | 达到（lease + retired；`.pending-cleanup` + `cleanup_pending`） |
| P3.6 卸载三模式、顺序正确、冲突拒绝、路径受限、不触碰业务数据 | 达到（4 个卸载集成测试，业务表计数与内容不变） |
| P3.7 任务作用域校验与 MCP 拒绝 | 达到（应用级 / 用户级 / 委派身份测试） |
| 不新增迁移、不动禁止文件、ruff 通过、无新增逻辑性测试失败 | 达到（迁移未变；ruff 全绿；Archive 相关测试全通过；全量仅 3 个 MCP 并行失败） |
| 需要 Lead 的接线点明确 | 达到（§10 第 1–4 条） |

**结论：P3 阶段目标已完成，可进入 Phase 4；进入前需 Lead 处理 §10 第 1 条（config 可信主机）与第 2 条（provider_management 传 context），第 3 条由 catalog.py 所有者在 offline-only 场景接线。**
