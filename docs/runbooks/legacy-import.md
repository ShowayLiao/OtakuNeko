# 一次性旧数据导入操作手册

此工具只用于 Owner 单独指定并授权的旧数据快照。它是离线维护脚本，不属于 HTTP、MCP、Harness 或 Business runtime，也不提供长期旧 API、双写或后台同步。

## 输入与边界

- 支持当前已核对的旧模型快照：`users`、`subject`、`collection`，以及可选 `schedules`。不匹配的 Schema 必须停止；先审查映射并提升 `mapping_version`。
- SQLite 输入必须是独立、已合并 WAL 的快照。PostgreSQL 输入必须是从指定 `pg_dump` 恢复出的隔离实例，连接只读；manifest 同时记录 dump 校验值和恢复证据。
- Owner crosswalk 必须逐个用旧用户主键映射到已存在的目标 `(tenant_id, user_id)`。不得使用用户名、Bangumi ID、展示名或头像推断身份，也不由导入器创建用户。
- 媒体只按 `(provider, entity_type, external_id)` 精确解析。同名作品保持不同媒体身份；不按标题合并。
- 旧类型 `6` 表示三次元，但不足以区分电影、剧集等目标媒体类型，因此 quarantine；不映射成 `tv`。
- 收藏状态和已有集数/卷数分别映射到 Library 与有明确单位的 Progress。累计进度不会生成 ConsumptionActivity。
- 旧 Schedule 的星期语义在旧模型、API Schema 和前端解释之间不一致；只有星期/时区/意图经过 Owner 单独确认后才能修订映射。本版本将所有旧 Schedule 放入 quarantine，不生成 MediaPlan、CalendarEvent 或 SourceAiring。
- 用户评论和标签只在本地导入到 owner-scoped Library。报告与 quarantine 导出不包含标题、评论、标签、用户名、token 或连接串。

## 生成并核对快照指纹

所有命令从 `backend/` 执行，使用锁定的 uv 环境。不要把活动生产连接交给 importer。

SQLite 快照使用 SQLite Backup API 生成后，再校验并计算指纹：

```powershell
uv run --locked python scripts/import_legacy.py fingerprint --source-sqlite .artifacts/legacy-import/source.sqlite3
```

PostgreSQL 先生成自定义格式 dump，将它恢复到隔离数据库，并将源 DSN 放入本机环境变量。指纹命令只连接该只读恢复副本：

```powershell
$env:OTAKUNEKO_IMPORT_SOURCE_POSTGRES_DSN = 'host=127.0.0.1 dbname=legacy_snapshot user=legacy_reader password=...'
uv run --locked --extra postgresql python scripts/import_legacy.py fingerprint --source-postgresql-env OTAKUNEKO_IMPORT_SOURCE_POSTGRES_DSN
Get-FileHash .artifacts/legacy-import/source.dump -Algorithm SHA256
```

PostgreSQL 的 manifest `source.fingerprint` 是受支持业务表的规范化行指纹；`source.snapshot_archive.sha256` 是 dump 文件 SHA-256。恢复证据必须指向该 dump 的实际隔离恢复记录。

## Manifest

将下面模板保存为本机受限目录中的 `manifest.json`。SQLite `source.fingerprint` 填入 `fingerprint` 命令结果。Owner crosswalk、审批引用、备份路径不得写入公开报告或提交到 Git。

```json
{
  "manifest_version": 1,
  "mapping_version": "batch11-f-mapping-v1",
  "source": {
    "kind": "sqlite",
    "path": "source.sqlite3",
    "fingerprint": "<64-hex-sha256>",
    "snapshot_reference": "<owner-designated-snapshot-record>",
    "schema_version": "otakuneko-legacy-model-v1"
  },
  "owner_crosswalk": {
    "<legacy-user-primary-key>": {
      "tenant_id": "<existing-target-tenant-uuid>",
      "user_id": "<existing-target-user-uuid>"
    }
  }
}
```

PostgreSQL `source` 示例：

```json
{
  "kind": "postgresql",
  "dsn_env": "OTAKUNEKO_IMPORT_SOURCE_POSTGRES_DSN",
  "fingerprint": "<canonical-row-fingerprint>",
  "schema_version": "otakuneko-legacy-model-v1",
  "snapshot_archive": {
    "path": "source.dump",
    "sha256": "<dump-sha256>",
    "restore_verification_reference": "<isolated-restore-record>"
  }
}
```

## Dry-run 与审查

先完成目标库迁移、服务维护窗口和已验证可恢复的目标备份。SQLite dry-run 目标以只读方式打开；PostgreSQL 使用只读、可重复读事务。dry-run 不修改目标业务库。

```powershell
uv run --locked python scripts/import_legacy.py run --manifest .artifacts/legacy-import/manifest.json --target-sqlite .artifacts/business.sqlite3
```

PostgreSQL 目标使用：

```powershell
$env:OTAKUNEKO_IMPORT_TARGET_POSTGRES_DSN = 'host=127.0.0.1 dbname=otakuneko user=import_operator password=...'
uv run --locked --extra postgresql python scripts/import_legacy.py run --manifest .artifacts/legacy-import/manifest.json --target-postgresql-env OTAKUNEKO_IMPORT_TARGET_POSTGRES_DSN
```

默认输出位于 `backend/.artifacts/legacy-import/`：

- `report.json`：按实体分类的 dry-run 计数和 quarantine reason 计数。
- `report.quarantine.jsonl`：批次号、旧表名、旧行主键和原因码，不带原始行内容。
- `staging.sqlite3`：临时 crosswalk、稳定 source key、字段映射结果、quarantine 标记和批次账本；只按需保存预检去重索引，不存媒体标题、评论或标签内容。

Importer 以最多 250 条旧 collection 记录为一批流式读取；PostgreSQL source 使用只读 repeatable-read 快照，SQLite source 在只读事务中读取。预检完整扫描 source 并核对 quarantine 审批后才开始写目标库。Apply 为每个 source 批次单独提交一个目标事务，因此单个失败批次会回滚，先前批次仍保留并可安全复放；staging ledger 记录已提交批次。复跑时 importer 重新扫描 source，并依靠稳定 ID 与目标唯一约束跳过已提交记录。

审查全部计数与 quarantine 行数，并从 dry-run 报告复制 `mapping_fingerprint`、`quarantine_fingerprint`、`target_fingerprint` 到审批 manifest 和目标备份证据。Apply 会校验这些指纹，确保 crosswalk、quarantine 集合和 CLI 指定的数据库目标与审核时一致。更换目标数据库路径或连接后，必须重新 dry-run、备份并审批。需要保留该目录期间，应使用仅限维护人员的本机 ACL；脚本只尽力设置 POSIX 文件权限，不替代 Windows ACL。错误映射或无法核实的记录留在 quarantine，不得通过放宽校验强行导入。

## Owner 批准后的 apply

Apply 需要一份新鲜目标备份、已验证的恢复记录、Owner 对映射的批准，以及对 quarantine 列表的审查引用。把证据写入 manifest：

```json
{
  "approval": {
    "reference": "<owner-approval-record>",
    "quarantine_review_reference": "<quarantine-review-record>",
    "mapping_fingerprint": "<dry-run-mapping-fingerprint>",
    "quarantine_fingerprint": "<dry-run-quarantine-fingerprint>",
    "target_fingerprint": "<dry-run-target-fingerprint>"
  },
  "target_backup": {
    "path": "target-before-import.dump",
    "sha256": "<target-backup-sha256>",
    "restore_verification_reference": "<target-restore-check-record>",
    "target_fingerprint": "<dry-run-target-fingerprint>"
  }
}
```

只有在审批引用与 manifest 一致时显式传入 `--apply`：

```powershell
uv run --locked python scripts/import_legacy.py run --manifest .artifacts/legacy-import/manifest.json --target-sqlite .artifacts/business.sqlite3 --apply --approval-ref <owner-approval-record>
```

脚本不执行 schema migration。Apply 每批最多处理 250 条 source collection 记录，并在独立目标事务中写入。稳定 UUID、外部身份唯一约束和已有 Library/Progress 检查支持相同 snapshot 的安全复放：已存在内容会被计为 skipped，不覆盖用户后续状态。Apply 后核对报告与目标实体计数，并保留批次账本和 quarantine 审查记录。不要在核实当前目标批次事务状态前自动重试。

真实数据导入结束并完成保留审查后，按 Owner 的数据保留要求处理临时 staging；工具不会自动删除输入快照、备份或 staging。
