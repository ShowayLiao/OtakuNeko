# Git Review 修复记录

日期：2026-11-09

状态：**修复完成；定向与 Batch12 门禁通过**

## 范围与基线

本次仅处理 Git review 指出的四项可复现问题，不推进下一批次，不提交 Git commit。适用边界见 `ARCHITECTURE.md` §3–4、`CONTRACTS.md` §1.4、`docs/adr/ADR-0001.md`、`docs/migration/MIGRATION.md`；Batch11 importer 另遵循 ADR-0003、ADR-0005 至 ADR-0010、`docs/migration/backend-migration.md` 与 `docs/compatibility/mcp-contract.md`。相关基线及其批次报告已在本轮 Batch11-F/Batch12 工作中核对。

## 修复

1. **MCP schema 与 Harness Core 子集不兼容**：能力定义现在投影为 Core 支持的 JSON Schema 子集；MCP 远端目录校验继续使用单独保留的完整 wire schema。成功输出契约只描述实际成功 envelope（`data` 为对象、`error` 为 null），失败结果继续走 `ToolStatus.FAILED`。
2. **PostgreSQL 目标指纹忽略环境默认值**：使用目标连接的 `Connection.info.get_parameters()` 对 host、port、database 等非凭证身份字段计算指纹，避免同一显式 DSN 因 `PGHOST` 等环境值不同而共用审批指纹。
3. **SQLite 侧车文件路径未防重叠**：source、target 和 SQLite target backup 的 `-wal`、`-shm`、`-journal` 路径均纳入输出别名检查，即使文件当前不存在也会拒绝覆盖。
4. **分页游标密钥随进程变化**：移除进程随机密钥，HTTP app 必须配置至少 32 UTF-8 字节的 `OTAKUNEKO_HTTP_CURSOR_SECRET`，并使用域隔离 HMAC 派生游标签名密钥。多个 worker 与重启需共用同一部署密钥；配置示例已更新至 `docs/runbooks/business-backend.md`。

## 验证

所有 Python 验证均通过 `backend/.venv/Scripts/python.exe` 执行。uv 锁定依赖同步成功，包含 `business-mcp` 与 `postgresql` extras。

| 检查 | 命令 / 结果 |
|---|---|
| 解释器 | `uv run --locked --extra business-mcp --extra postgresql python -c "import sys; print(sys.executable)"`：PASS，`backend/.venv/Scripts/python.exe` |
| 定向回归 | MCP、legacy importer、identity config、HTTP media 四个测试文件：PASS，46 passed、2 skipped |
| Harness Batch12 | `uv run --locked --extra business-mcp --extra postgresql python scripts/check.py --batch Batch12`：PASS，607 passed、2 skipped；Ruff、format、mypy、wheel、隔离安装和仓库外导入通过 |
| Business Backend Batch12-server（未配置 PostgreSQL） | `uv run --locked --extra business-mcp --extra postgresql python scripts/check_backend.py --work-package Batch12-server`：PASS，182 passed、17 skipped；wheel、Ruff、format、strict mypy、MCP 必需测试通过 |
| Business Backend Batch12-server（启用 PostgreSQL） | `uv run --locked --extra business-mcp --extra postgresql python scripts/check_backend.py --work-package Batch12-server --require-postgres`：PASS，192 passed、7 skipped；PostgreSQL required tests 与 PostgreSQL importer 集成用例均执行通过 |
| PostgreSQL 环境 | 使用 PostgreSQL 16 新建临时测试容器，绑定 `127.0.0.1:55432` 且未挂载持久数据；门禁后容器停止并移除。一个备份/恢复测试因宿主机缺少 `pg_dump` / `pg_restore` 跳过，另有 6 个长时性能测试按门禁设计跳过 |
| 真实旧数据 | NOT RUN；本次未读取、导入或修改旧数据库及旧 worktree |

回归测试的第一次默认 `tmp_path` 执行被仓库外 pytest 临时目录权限阻断；随后按项目规定将临时目录放在 `backend/.artifacts` 重跑，定向用例与完整门禁均通过。工作区已有 Batch11-F/Batch12 未提交修改均保留；只清理了本次生成的两个 pytest 临时目录，未做仓库清理或 Git 提交。
