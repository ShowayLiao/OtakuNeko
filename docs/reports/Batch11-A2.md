# Batch11-A2 报告：身份、双数据库与迁移边界

日期：2026-10-30
范围：架构、契约、Schema 与 Batch 依赖审查；不包含业务运行实现。
状态：**PASS（设计/契约审查范围）；运行代码、数据库和导入器 NOT RUN。** Batch11 整体仍未完成。

## 基线与审计证据

已实际读取 [`ARCHITECTURE.md`](../../ARCHITECTURE.md)、[`CONTRACTS.md`](../../CONTRACTS.md)、[`ADR-0001`](../../docs/adr/ADR-0001.md)、[`MIGRATION.md`](../../docs/migration/MIGRATION.md)，以及 [`ADR-0003`](../../docs/adr/ADR-0003-business-service-boundary.md)、[`ADR-0005`](../../docs/adr/ADR-0005-media-identity-and-progress.md)、[`ADR-0006`](../../docs/adr/ADR-0006-provider-capabilities-and-storage.md)、[`ADR-0007`](../../docs/adr/ADR-0007-media-library-and-sync.md)、[`backend-migration.md`](../../docs/migration/backend-migration.md)、[`mcp-contract.md`](../../docs/compatibility/mcp-contract.md)。并核对 Batch01–16 计划、Backend Schema/Service 设计、API inventory、Harness Contracts、前端调用和 `docs/reports/`。

旧行为审计只读使用旧 worktree 提交 `bc1cb8546873e1b59bc9cec118cd04b85e6de92d`；未启动旧应用、打开旧数据库、读取 `.env` 或调用真实服务。已知旧 worktree/数据库仍按测试数据保护，没有真实生产快照指定或导入授权。

本次修订完成情况与设计冲突矩阵见 [`Architecture-Revision-2026-10-30.md`](Architecture-Revision-2026-10-30.md)。本报告不取代历史 [`Batch11-A.md`](Batch11-A.md)，也不修改既有 Batch 报告。

## 修订结果

- 新增 [`ADR-0008`](../adr/ADR-0008-identity-authentication-and-delegation.md)：固定唯一本地 UUID User、Local Single User 与 Remote Auth、ExternalIdentity/ProviderConnection/Profile 分离、actor/owner/delegation 和 Harness/MCP/后台任务授权边界。
- 新增 [`ADR-0009`](../adr/ADR-0009-dual-database-and-legacy-import.md)：SQLite/PostgreSQL 均为正式目标、运行时单选、独立方言 Migration/Repository、并发/容量/恢复目标，以及仅对另行指定真实快照开放的一次性 importer。
- 新增 [`ADR-0010`](../adr/ADR-0010-media-plans-calendar-and-legacy-schedule-import.md)：区分来源播出、用户计划、日历事件、消费活动与累计进度；旧 Schedule 歧义按证据映射或 quarantine。
- 更新 `CONTRACTS.md` A.3/A.9、`ARCHITECTURE.md`、`AGENTS.md`、`MIGRATION.md`、`backend-migration.md`、`backend-schema.md`、Service/MCP/API inventory、主计划与 Harness 设计说明。
- Batch14 改为前端直接迁移新 Auth/Media/Calendar/HTTP/SSE API；合成/隔离数据开发不等待真实快照，生产切换要求 F 实际 PASS 或 Owner 明确确认无导入。

## 验收结果

| 检查 | 实际命令/方式 | 结果 |
|---|---|---|
| 四份架构基线与 Backend 补充基线 | 本报告“基线与审计证据”列明文件逐项读取 | PASS；文件均存在且可读 |
| 旧实现/数据库安全边界 | `git worktree list --porcelain` 后按旧提交只读查看代码；未打开旧数据库 | PASS；旧 worktree 未修改，数据库未读取 |
| 修订文件差异检查 | `git -C . diff --check` | PASS；exit 0；有 Git LF→CRLF 提示但无 whitespace error |
| 文档链接/锚点 | PowerShell Markdown 相对路径与标题锚点解析，检查 17 份修订文档（含本报告） | PASS；148 links，0 个失效 |
| 新建 ADR/报告行尾空白 | PowerShell 对 5 份新建 Markdown 扫描 `[ \t]+$` | PASS；0 行 |
| 业务功能、合同、安全、双方言 DB、导入器、MCP、前端 E2E | 未运行；当前尚无对应业务运行实现 | **NOT RUN** |
| Python / Ruff / mypy / build | 本任务仅修订设计文档，未运行 Python 门禁 | **NOT RUN** |

## 状态与后续

- A2 仅在设计/契约准入范围 PASS。该结果不表示 Identity/Auth、SQLite/PostgreSQL Repository、Migration 或 Importer 已实现。
- Batch11-A 历史报告保持原结论；B/C 在 A2 后可以按依赖并行启动，D/E/F 按主计划依赖推进。Batch11 整体、Batch12–14 仍以各自实现报告为准。
- 未决输入：真实历史快照及 owner 映射尚未指定；旧 Schedule 的周制、时区、`watch_type` 意图及 `duration` 仍需真实样本/数据 Owner 判定。无证据的行只能隔离，不能猜测。
- 建议下一步：启动 Batch11-B 与 Batch11-C 的业务实现和双方言合同测试；Importer 仅在真实快照被单独指定并授权后执行。
