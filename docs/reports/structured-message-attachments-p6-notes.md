# P6 受管附件服务 — 实现与接口冻结说明

- 日期：2026-11-29
- 计划：`docs/superpowers/plans/2026-11-29-structured-message-composer.md` P6
- 范围：受管附件（内容/元数据/消息关联分离），真实 HTTP 生命周期，fail-closed 存储
- 工作区：`refactor/unified-tool-registration`，保留既有未提交改动；未提交 git

## 接口冻结（供 P7 / Lead 使用）

### Python 服务（`otakuneko_services/attachments.py`）

- `AttachmentStatus(StrEnum)`：`uploading` / `processing` / `ready` / `failed` / `cancelled`
- `AttachmentRecord`（frozen slots）：`attachment_id, owner_ref, tenant_id, filename,
  content_type, size_bytes, sha256, status, created_at, updated_at, failure_reason=None`
  - `to_dict()` 仅返回 `attachment_id, filename, content_type, size_bytes, sha256, status,
    created_at, updated_at, failure_reason`（不含 owner/tenant/对象键/路径）
- 异常（均继承 `AttachmentError`，带安全 `code`）：
  `AttachmentNotFound`=`attachment_not_found`、`AttachmentNotReady`=`attachment_not_ready`、
  `AttachmentQuotaExceeded`=`attachment_quota_exceeded`、`AttachmentTooLarge`=`attachment_too_large`、
  `AttachmentUnsupported`=`attachment_unsupported`、`AttachmentLinked`=`attachment_linked`
- `AttachmentIdentity`：结构 Protocol（`owner_ref`、`tenant_id`），
  `harness_application.identity.AuthenticatedIdentity` 可直接传入；业务包不 import harness 包
- `AttachmentService(repository, storage_root: Path, *, max_bytes: int, quota_bytes: int,
  clock: Callable[[], datetime] = utc_now)`
  - `async upload(identity, *, filename, content_type, declared_size, chunks: AsyncIterator[bytes])
    -> AttachmentRecord`：流式落临时文件、限流、魔数/UTF-8 校验、sha256、配额、原子 rename
    到 `storage_root/objects/att_<uuid4hex>`，最后写库（`ready`）
  - `get(identity, attachment_id) -> AttachmentRecord`：仅 `(tenant_id, owner_ref)` 匹配，
    否则 `AttachmentNotFound`（不泄露存在性）
  - `open_bytes(identity, attachment_id) -> (AttachmentRecord, bytes)`：`failed/cancelled`→
    `AttachmentNotFound`；未 ready→`AttachmentNotReady`；文件缺失→`AttachmentNotFound`
  - `cancel(identity, attachment_id) -> None`：`cancelled` 幂等；`ready/failed` 且未关联时置
    `cancelled` 并删对象；已关联→`AttachmentLinked`
  - `link_to_message(identity, *, attachment_ids: Sequence[str], run_id, entry_id) -> None`：
    逐个校验归属 + ready；重复 link 幂等（主键冲突忽略）
  - `referenced_attachments(identity, *, run_ids) -> dict[str, tuple[str, ...]]`；
    `links_for_run(identity, run_id) -> tuple[str, ...]`
  - `cleanup_orphans(*, older_than_seconds: int) -> int`：删除未关联且早于 cutoff 的
    `ready/failed` 行与对象，并清理 `temporary/*.part`；返回删除行数
- 持久化：`otakuneko_infrastructure/attachment_repository.py`
  - `AttachmentRepository(database: SqliteDatabase | PostgresDatabase)`
  - `create / find(*, tenant_id, owner_ref, attachment_id) / quota_used / linked_message_count
    / mark_cancelled / link_many / links_for_runs / list_orphans(cutoff) / delete_orphan(id,
    cutoff)`；删除时在同一事务内复验未关联（`NOT EXISTS attachment_links`）
- 允许类型：`image/png, image/jpeg, image/webp, application/pdf`（魔数校验）+
  `text/plain, text/markdown, text/csv, application/json`（UTF-8、拒 NUL）；不信任客户端
  `Content-Type`。服务端生成 ID/对象键；文件名只做展示（basename、去控制字符、≤200 字符）。

### HTTP（`otakuneko_backend/attachment_http_api.py`，注册于 `create_app`）

认证/CSRF 复用 `_context` 的既有 session 机制；请求体原始字节流（无 multipart 依赖）；
文件名 URL-encoded 于 `X-OtakuNeko-Filename`，MIME 在 `Content-Type`。

| 方法 | 路径 | 成功 | 主要错误 |
| --- | --- | --- | --- |
| POST | `/api/v2/attachments` | 201 `record.to_dict()` | 400 `invalid_request`；413 `attachment_too_large`；415 `attachment_unsupported`；429 `attachment_quota_exceeded`；503 `attachment_unavailable` |
| GET | `/api/v2/attachments/{id}` | 200 元数据 | 404 `attachment_not_found`；503 |
| GET | `/api/v2/attachments/{id}/content` | 200 原始字节，带 `Content-Type`、`X-Content-Type-Options: nosniff`、`Content-Disposition`、`Cache-Control: private, no-store` | 404 / 409 `attachment_not_ready` / 503 |
| DELETE | `/api/v2/attachments/{id}` | 204 | 404；409 `attachment_linked` 或 `attachment_not_ready`；503 |

错误体统一 `{"error": {"code": "..."}}`；响应不包含存储键、路径、owner/tenant。

### 表结构（新增迁移）

`backend/migrations/sqlite/0021_managed_attachments.sql`（版本 21）与
`backend/migrations/postgresql/0020_managed_attachments.sql`（版本 20）：

- `attachments(attachment_id TEXT/UUID PK, owner_ref, tenant_id, filename, content_type,
  size_bytes, sha256, status CHECK IN (...), failure_reason, created_at, updated_at)` +
  `attachments_owner_status_idx(tenant_id, owner_ref, status)`
- `attachment_links(attachment_id REFERENCES attachments ON DELETE CASCADE, run_id, entry_id,
  owner_ref, tenant_id, created_at, PRIMARY KEY(attachment_id, run_id, entry_id))` +
  `attachment_links_run_idx(tenant_id, owner_ref, run_id)`

### 配置与接线

- `BackendConfig` 新增：`attachment_data_dir: Path | None = None`（`OTAKUNEKO_ATTACHMENT_DATA_DIR`）、
  `attachment_max_bytes`（`OTAKUNEKO_ATTACHMENT_MAX_BYTES`，默认 20 MiB）、
  `attachment_quota_bytes`（`OTAKUNEKO_ATTACHMENT_QUOTA_BYTES`，默认 200 MiB）
- `from_env()`：未显式配置目录时回退 `agent_data_dir / "attachments"`；两者皆无 → `None`
- `BackendServices.attachments: AttachmentService | None`；`build_services` 仅在目录可解析时构造，
  否则路由返回 503 `attachment_unavailable`（fail-closed）
- `create_app` 在既有 routes 之后注册附件路由，复用 `_context` 作为 context factory

## 修改文件

新增：

- `backend/src/otakuneko_services/attachments.py`
- `backend/src/otakuneko_infrastructure/attachment_repository.py`
- `backend/src/otakuneko_backend/attachment_http_api.py`
- `backend/migrations/sqlite/0021_managed_attachments.sql`
- `backend/migrations/postgresql/0020_managed_attachments.sql`
- `backend/tests/backend/integration/test_attachment_lifecycle.py`

修改：

- `backend/src/otakuneko_backend/config.py`（附件目录/上限/配额 + env 解析）
- `backend/src/otakuneko_backend/composition.py`（`attachments` 字段与构造）
- `backend/src/otakuneko_backend/http_api.py`（注册附件路由）

## 与任务假设的偏差

- 仓库不存在 `otakuneko_infrastructure/schema.py` / `migrations.py`；业务 schema 由
  `backend/migrations/{sqlite,postgresql}/NNNN_*.sql` + `BaseRepositorySet.migrate()` 管理，
  因此按现有机制新增 SQL 迁移（sqlite 21 / postgresql 20）。
- 除 `attachment_data_dir` 外补充 `attachment_max_bytes` / `attachment_quota_bytes`
  （任务要求 env 可配，放在统一 config 中比 service 内读 env 更符合现有风格）。
- 迁移注释中曾含分号，被 `migrate()` 的 `sql.split(";")` 误拆导致所有 `create_app` 崩溃；
  已改为无分号注释。验证：`pytest tests/backend/integration/test_http_agent_api.py -q -k
  structured` → 4 passed，exit 0。

## 验证（backend/ 内，`$env:UV_NO_CACHE='1'`，`uv run --locked`）

- `python -c "import sys; print(sys.executable)"` →
  `...\backend\.venv\Scripts\python.exe`（确认使用 backend/.venv）
- `python -m pytest tests/backend/integration/test_attachment_lifecycle.py -q`
  → **11 passed**，exit 0（真实 HTTP：上传/元数据/字节/重启可读、400、413、415、路径穿越清洗、
  跨 owner/tenant 404、429、取消幂等+对象删除、link 后 409、cleanup_orphans+残留 .part、
  未配置存储 503、DTO 字段最小化）
- `python -m pytest tests/backend/integration/test_http_media.py
  tests/backend/integration/test_http_trusted_frontend.py -q` → **33 passed**，exit 0
- `python -m ruff check`（附件三源文件 + config/composition/http_api + 新测试）→
  **All checks passed!**，exit 0
- `python -m mypy src/otakuneko_services/attachments.py
  src/otakuneko_infrastructure/attachment_repository.py
  src/otakuneko_backend/attachment_http_api.py` → **Success: no issues found in 3 source
  files**，exit 0
- `python -m mypy --strict src/otakuneko_backend` → exit 1，但 P6 改动文件无报错；剩余 4 个
  错误位于其他在途改动文件（`message_references.py:303` ×3 union-attr、`browser_agent.py:1032`
  arg-type，均为 AttachmentTarget / AttachmentReferenceLinker 相关，属并行 P7 工作，不在本
  任务写权限内），本任务未修改这两处。

## 与并行工作的集成备注

- `message_references.py` / `browser_agent.py` 工作区已有涉及 `AttachmentTarget`、
  `ManagedAttachmentReferenceResolver`、`AttachmentReferenceLinker` 的在途改动，说明 P7
  消息关联接线正在进行；本 P6 冻结的 `AttachmentService.link_to_message` /
  `referenced_attachments` 即为其调用点。
- `http_api.py`、`composition.py`、`config.py` 在本任务前已有其他在途修改，本次仅做定点追加，
  未回退他人改动。

## 未决 / 风险

- PostgreSQL 迁移与仓库未做集成验证（需要 `OTAKUNEKO_TEST_POSTGRES_DSN` 环境；未运行），
  已按跨方言方式编写 SQL/param，由既有迁移测试覆盖目录与 checksum 约束。
- 配额并发仅在本进程内用锁串行化 check-and-write；多进程部署仍依赖 DB 侧最终一致性，
  属已知限制（P6 未要求分布式锁）。
- P7 待接入：`link_to_message` / `referenced_attachments` 尚未被消息写入路径调用，
  Run JSON 与模型输入的 attachment_id 解析仍待 P7 完成。
