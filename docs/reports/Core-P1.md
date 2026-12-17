# Core-P1：通用 Task Query 垂直切片

**状态：** 实现完成；Core-P1 完整批次门禁 PASS。

## 范围与基线

本次执行用户所指计划中的 Core-P1；计划文件作为任务范围与验收依据，不自动扩展到 P2–P6。实现遵循 [ARCHITECTURE.md](../../ARCHITECTURE.md) 的 Core 单向依赖和服务端可信身份边界、[CONTRACTS.md §8.2](../../CONTRACTS.md) 的 scoped key / 规范摘要 / 依赖验证语义、[ADR-0001](../adr/ADR-0001.md) 的 InMemory 单进程限制，以及 [ADR-0019](../adr/ADR-0019-unified-runtime-task-query-and-context.md) 的通用 Task Query 接纳边界。迁移总状态未改写。

## 实现

- 新增版本化 TaskQueryRequest、可信 TaskQueryAuthority、接纳回执/状态、Task Query Port 与 Core 准入消费者。
- 摘要绑定 producer、tenant、actor、subject、delegation、授权版本和请求内容；按 tenant/producer/subject/submission_key 幂等接纳。同键同摘要复用原 Query，同键异摘要冲突。
- receipt 查询要求当前可信 actor、delegation 和授权版本与接纳时一致；不匹配时不返回 Query/run/result 引用。
- 依赖仅接受同一可信作用域中的已接纳 Query；拒绝未知引用和可达依赖环。
- 新增单进程 InMemoryTaskQueryStore，仅承诺进程内事件循环原子性，不声称崩溃恢复。
- 新增固定合同 Fixture、合同/安全测试，登记 Core-P1 门禁；未进入 P2。

## 验证

所有 Python 命令均在 backend/ 执行。

- uv sync --locked：PASS，exit 0。
- uv run --locked python -c "import sys; print(sys.executable)"：PASS，指向 backend/.venv/Scripts/python.exe。
- uv sync --locked --extra business-mcp：PASS，exit 0。当前工作区含 Batch12 MCP 可选依赖，完整验证使用该 extra。
- uv run --locked --extra business-mcp python -c "import sys; print(sys.executable)"：PASS，仍指向 backend/.venv/Scripts/python.exe。
- 新增及相关 Task Query 合同/安全测试：PASS，14 passed。
- Review follow-up 单独隔离授权版本变化，并检查 receipt 查询不可见及同键重提冲突；安全测试文件 PASS，6 passed。该文件 Ruff check 与 format check PASS。
- 修改的 P1 文件 Ruff check 与 format check：PASS。
- 完整门禁命令 uv run --locked --extra business-mcp python scripts/check.py --batch Core-P1：PASS，exit 0。
  - Ruff check、format check：PASS，224 files。
  - mypy：PASS，111 source files。
  - 完整 Harness pytest：PASS，668 passed, 2 skipped；两个 skip 是既有 Batch01 合同 Fixture 缺少 schema_version。
  - 必需测试均执行；wheel 构建、隔离 venv 创建、无网络安装和仓库外导入均 PASS。
- 中间一次完整门禁曾在 backend/scripts/check_backend.py 报 Ruff 错误；随后该文件单独 Ruff check/format 均 PASS，最终完整门禁也 PASS。本次 Core-P1 实现未修改该脚本。

## 结论

Core-P1 验收通过。InMemory 实现仍仅提供单进程语义；后续持久队列与调度属于 P2，不在本次范围内。
