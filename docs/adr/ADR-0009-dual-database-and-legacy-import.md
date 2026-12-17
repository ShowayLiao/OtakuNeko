# ADR-0009：SQLite / PostgreSQL 双支持与一次性旧数据导入

- 日期：2026-10-30
- 状态：Accepted（架构与验收决策；尚未实现）
- 适用范围：Business Service / Repository / Infrastructure / 部署与 Batch11 数据迁移

## 背景

当前 `backend-schema.md` 将 SQLite 写成唯一正式数据库，并将 PostgreSQL 仅列为未来替换选项；迁移规范也禁止所有旧数据导入。最新产品决策要求 SQLite 与 PostgreSQL 均是正式支持目标，并保留针对经确认的真实旧数据快照的一次性迁移能力。当前可读取的旧 worktree/数据库仍被标记为测试数据，本 ADR 不授权读取、迁移、修改或删除它。

## 决策

### 1. 正式数据库支持与配置

- SQLite 和 PostgreSQL 都是正式支持的业务数据库。部署通过 `OTAKUNEKO_DB_BACKEND=sqlite|postgresql` 显式选择一个活动后端；连接参数单独配置。无效/缺失的生产配置必须启动失败，不静默降级、切换或创建另一份数据库。
- 同一实例只写一个后端；不做双写。改配置不会迁移数据。跨数据库切换必须先停写、备份、执行显式导出/导入、校验行数/关系/不变量/关键查询并批准切换。
- Domain、Service DTO、Repository Protocol 不依赖数据库 SDK 或方言。Infrastructure 按数据库提供独立 Repository 实现、初始化脚本、迁移序列和集成测试；HTTP/MCP 仍共用同一 Service。
- Harness Journal 的当前 SQLite 决策独立于业务库双数据库支持，不随本 ADR 自动改造。

### 2. 方言隔离与迁移

逻辑契约统一 UUID、JSON、UTC 时间、唯一性、事务与乐观版本语义。SQLite 映射使用 `TEXT` UUID/JSON（JSON 字段加 `json_valid`）、规范 UTC ISO 文本、`STRICT` 表、外键、WAL 与受控写事务；PostgreSQL 使用 `UUID`、`JSONB`、`TIMESTAMPTZ`、原生约束和事务。token-oriented 全文检索分别封装 SQLite FTS5 与 PostgreSQL `tsvector`/GIN；现有 Catalog 标题搜索保留 literal substring 语义，SQLite 用 FTS5 trigram，PostgreSQL 用受信 `pg_trgm` 扩展与 GIN `gin_trgm_ops` 加速 `LIKE`。不足 3 个 Unicode 字符的子串不具备 trigram，继续走 `LIKE` 路径。`ON CONFLICT`、部分索引、并发写入和 JSON 查询差异只存在 Repository/迁移实现中，不能泄漏到 Service Contract。

每个方言拥有按版本排序、不可改写的 migration set 和独立 schema version。Migration Runner 按配置连接目标库，检查产品/当前版本，逐版应用并记录校验和；失败回滚并拒绝服务启动。SQLite 与 PostgreSQL 都必须运行真实数据库迁移和 Repository Contract Suite。SQLite 使用真实本地文件验证并发/容量，PostgreSQL 使用可复现的真实服务实例验证核心 Repository/升级路径。Mock Repository 不能替代这些证据。

事务由 Service Unit-of-Work/Repository Session 边界拥有；跨 Repository 的一个本地业务操作在单个数据库事务内提交幂等记录与业务行。事务不跨 Provider 网络请求。批量导入使用可恢复 staging，批次幂等并在校验后分批提交，不持有长事务；导入失败保留上一个可用 Catalog/用户状态。

备份/恢复按各后端官方一致性方式执行。SQLite WAL 活跃库须用 backup API 或停机快照，不可只复制主文件；PostgreSQL 使用受支持的逻辑/物理备份工具并记录版本/恢复点。两者都需真实恢复演练、完整性检查、关键计数/关系/查询对照。备份恢复不能撤销远端 Provider 副作用。

### 3. 初始性能与容量验收目标

以下是待实测目标，不是现状承诺：

| 场景 | 初始通过目标 |
|---|---|
| 1 个持续写入任务 + 5 个查询，持续 60 秒 | 无最终暴露的锁错误；所有结果满足一致性约束 |
| 2 个并发写入任务 + 5 个查询，持续 60 秒 | 无数据丢失、唯一性破坏或不可恢复事务错误 |
| 常用索引查询 | P95 ≤ 300 ms |
| 10 万条导入期间的常用查询 | P95 ≤ 1 s |
| 数据规模 | 10,000 / 100,000 / 1,000,000 条代表性记录 |
| 备份恢复 | integrity/约束、关键记录数、关联完整性和预先固定查询结果一致 |

每次性能报告记录数据库/驱动版本、硬件、OS、配置、数据分布与数据规模、并发模型、P50/P95/P99、错误率、锁等待和事务时长。未满足指标时先说明瓶颈与可复现数据，再提出有证据的目标调整，不通过降低测试覆盖规避。

### 4. 一次性旧数据导入边界

- 保留独立命令/包作为一次性 importer，可读取经项目 Owner 指定并确认来源、版本、备份和数据用途的只读旧数据库快照；不得把旧 Schema 或旧 ORM 引入运行时 Service。
- 当前已知旧 worktree 与旧数据库仍是测试数据，禁止本轮或未来自动流程直接迁入。只有另行指定并验证的真实生产快照才进入 importer dry-run；实际生产导入须有数据所有权与操作授权证据，不能由计划或本 ADR 推断已获授权。
- 导入流程为只读源 → 只读采集/规范化 → staging → 身份/引用解析 → 冲突与语义隔离 → dry-run 报告 → 审核确认 → 目标后端批次提交 → 完整性核对。每一步可从源版本、目标 schema、映射版本及 batch cursor 重放；导入记录具备稳定 source key 与幂等键。
- 临时旧 ID crosswalk 只可存在于受限迁移 staging/审计产物，用于本次校验与续跑；成功验收后按保留策略归档或销毁，不进入运行时业务 Schema，不成为长期兼容 API，不双写，不做在线同步。
- 缺少可靠 Owner 映射的行不得猜测归属；缺少媒体身份的行可先导入隔离候选；无法判定语义的数据进入 quarantine 并保留源引用/原因，不静默丢弃。旧用户不得按 username/display name 自动合并。
- 迁移前取得源快照与目标空库备份；提交阶段按批次可停止。失败时保持已导入批次可幂等续跑；最终切换前可丢弃目标并从备份重建。切换后如新系统已接受写入，只能通过维护窗口、目标备份恢复或有审核的前向修复回滚，不能假设旧系统可接收新数据。

### 5. 旧 Schedule 数据语义

旧代码存在可核实的冲突：`backend/app/models/schedule.py` 注释将 `day_of_week` 记为来源播出星期（1–7），旧 Schema 又将其记为 0–6；旧前端日历按 Monday=0 解释 `watch_day`。`start_time` 表示播出时间，`watch_time`/`watch_day` 是用户观看安排；`watch_type` 代码定义为 1=MEAL、2=LEISURE、3=LONG_GRASS、4=NEW，旧 CalendarService 对类型 4 生成周重复、类型 1 生成每日时段、类型 2/3 生成整日块。`duration` 的旧用法与单一新字段无可靠等价关系。旧 API 前端还曾将 watch 字段重复写入 day/start 字段。

因此新领域拆为 `SourceAiring/Release`、`UserMediaPlan`、`CalendarEvent`、`ConsumptionActivity`。导入时按字段来源、写入路径、关联行和可验证的旧代码语义逐行分类；只有证据完整且无冲突时自动映射。星期制、时区或字段来源不明时进入 quarantine，由用户/数据治理流程确认；不可根据列名或类型码单独猜测。累计 Progress 可映射到类型化进度，但不可合成 ConsumptionActivity 历史。

## 后果

- 更新 [backend-schema.md](../migration/backend-schema.md)、[service-contracts.md](../compatibility/service-contracts.md)、[service-ownership.md](../compatibility/service-ownership.md) 和 Batch11 工作包；Batch11-A2 冻结双方言/Identity/导入契约，B/E 实现双后端，F 实现一次性导入与验证。
- 将旧数据库“全不迁移”修订为“当前已知测试数据不导入；提供未来针对单独确认真实快照的迁移流程”。历史 Batch11-A 报告仍保留其当时决策和证据。
- 不声称 PostgreSQL、导入器、性能目标或迁移已经实现/验证；每个结论都由后续实际报告确认。
