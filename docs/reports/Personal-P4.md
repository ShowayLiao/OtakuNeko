# Personal-P4：有界检索与只读 Fragment

## 规范与范围

用户请求“做这个”按引用段落解释为只执行 Personal-P4；其他文档作为仓库约束，不扩展为其他批次。已核对以下基线及 P4 适用规范：

- [ARCHITECTURE.md](../../ARCHITECTURE.md)、[CONTRACTS.md](../../CONTRACTS.md)、[ADR-0001](../adr/ADR-0001.md)、[MIGRATION.md](../migration/MIGRATION.md)
- [Batch01–16 计划](../superpowers/plans/2026-10-28-harness-rebuild-batch01-16.md)、[Personal Agent Service 计划](../superpowers/plans/2026-11-16-personal-agent-service.md) 的 Personal-P4 段落
- P4 计划引用的 [ADR-0003](../adr/ADR-0003-business-service-boundary.md)、[ADR-0005](../adr/ADR-0005-media-identity-and-progress.md)、[ADR-0006](../adr/ADR-0006-provider-capabilities-and-storage.md)、[ADR-0007](../adr/ADR-0007-media-library-and-sync.md)、[ADR-0008](../adr/ADR-0008-identity-authentication-and-delegation.md)、[ADR-0009](../adr/ADR-0009-dual-database-and-legacy-import.md)、[ADR-0010](../adr/ADR-0010-media-plans-calendar-and-legacy-schedule-import.md)、[ADR-0017](../adr/ADR-0017-personal-memory-learning-and-subagent.md)、[ADR-0018](../adr/ADR-0018-personal-memory-continuous-learning.md)、[ADR-0019](../adr/ADR-0019-unified-runtime-task-query-and-context.md)、[backend migration](../migration/backend-migration.md)、[MCP contract](../compatibility/mcp-contract.md) 和 [Personal Memory v2 Contract](../contracts/personal-memory-learning-v2.md)

这些文件均存在且可读。P4 的内部检索分页没有改变持久化数据语义或 Core Contract；未发现需要修改 Contract 或 ADR 的冲突。本批次未读取旧仓库源码。

## 实现

- 增加有界 L0 Reader、L1/L2 memory 与 evidence 搜索、稳定 ref 展开，并在读取时复核主体、ACL、来源版本、有效期及 evidence 状态。
- Evidence 使用稳定 keyset 分页；固定候选扫描预算耗尽或结果被截断时返回 `truncated`，失效候选不会阻止后续有效证据被检索。
- Session 提供 owner-authorized 历史消息搜索与读取。SQLite 先限制会话和每会话消息行数；InMemory 使用预排序 owner 索引及有界切片。检索结果报告窗口截断。
- Session 搜索在无命中时也复验当前委托，命中项仍逐项复验 owner 与委托。来源查找增加 owner/entry 索引，SQLite Transcript schema v7 以非破坏迁移增加索引。
- Core Reader/ContextProvider 客户端将返回值标为不可信，不映射 Personal 数值置信度。MCP search/expand 是只读工具，检索不会创建学习任务或 proposal。
- `build_services()` 可显式注入受信 Session transcript client 与 source authority；`create_mcp_app()` 使用该组装结果。缺少依赖时来源绑定结果保持 fail closed。

## 验证

- PASS（退出码 0）：`uv --directory 'backend' sync --locked`
- PASS（退出码 0）：`uv --directory 'backend' run --locked python -c "import os,sys; print(os.getcwd()); print(sys.executable)"`；输出 cwd 为 `backend/`，解释器为 `backend/.venv/Scripts/python.exe`。
- PASS（退出码 0，24 passed、1 skipped）：`uv --directory 'backend' run --locked python -m pytest 'backend/tests/backend/contracts/test_memory_retrieval.py' 'backend/tests/backend/integration/test_memory_search_expand.py' 'backend/tests/backend/integration/test_mcp_server.py' --basetemp 'backend/.artifacts/personal-p4-final-targeted'`
- PASS（退出码 0，1 passed）：`uv --directory 'backend' run --locked python -m pytest 'backend/tests/backend/integration/test_memory_search_expand.py::test_sqlite_transcript_v6_migration_adds_entry_lookup_index' --basetemp 'backend/.artifacts/personal-p4-transcript-v6-migration'`
- PASS（退出码 0）：`uv --directory 'backend' run --locked python 'backend/scripts/check_backend.py' --work-package Personal-P4`；P2 为 31 passed/1 skipped，P3 为 19 passed/1 skipped，P4 为 80 passed/3 skipped。门禁中的 Ruff、格式、strict mypy（22 个源码文件及独立测试支持模块）、business wheel、架构和合同测试均 PASS。
- NOT RUN：PostgreSQL P2/P3/P4 合同用例；`OTAKUNEKO_TEST_POSTGRES_DSN` 未配置，门禁跳过 3 个 PostgreSQL 用例。
- PASS（退出码 0）：`git -C '.' diff --check`；无空白错误。

验证均通过 `backend/.venv` 中的 locked uv 环境执行。pytest 输出包含 `.pytest_cache` 写入被拒绝的非阻塞 warning；门禁临时目录位于 `backend/.artifacts`，测试结果仍由实际退出码和完整输出确认。

## 风险与限制

- 独立 MCP `_serve()` 与默认 HTTP `create_app()` 目前调用 `build_services(config)` 时没有注入 Session client 和 source authority。因此这些默认入口对旧会话不可检索，对绑定来源的 evidence 会 fail closed。需要同时运行 Session 的宿主应将受信依赖传入 `build_services()` 后交给 `create_mcp_app()`；MCP 集成用例覆盖了该注入路径。这是部署可用性限制，不是授权绕过。
- PostgreSQL 实际合同尚未运行；SQLite 与离线 Fake 结果不能替代 PostgreSQL 验收。

## 结论

Personal-P4 的离线合同、SQLite、Session ACL、Core Reader、MCP 注入路径、依赖审查、类型检查及 wheel 验收通过。P4 计划对应的三项实现勾选已完成；默认独立服务入口仍需宿主提供 Session/source 授权依赖后才能检索旧会话。
