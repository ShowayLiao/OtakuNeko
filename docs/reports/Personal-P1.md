# Personal-P1 实施报告

日期：2026-11-16

范围：领域边界、受信类型注册与 SQLite/PostgreSQL 基础。仅完成 Personal-P1。

## 规范基线

本包遵循 [ARCHITECTURE.md](../../ARCHITECTURE.md) 的依赖方向与信任边界、[CONTRACTS.md](../../CONTRACTS.md) §A.1 的 `major.minor` schema 版本格式，以及 [ADR-0001](../adr/ADR-0001.md)、[ADR-0017](../adr/ADR-0017-personal-memory-learning-and-subagent.md)、[ADR-0018](../adr/ADR-0018-personal-memory-continuous-learning.md)、[ADR-0019](../adr/ADR-0019-unified-runtime-task-query-and-context.md) 与 [Personal Memory v2](../contracts/personal-memory-learning-v2.md)。Personal Domain 不依赖 Core、Web/MCP、SQL driver 或 OtakuNeko 服务包；写入身份来自 Host 构造的 `TrustedPersonalContext`，模型提案不含 tenant、subject、schema、status 或 verification state。双数据库沿各自不可变迁移序列前进，运行时仍显式选择单一数据库。

批次入口遵循 [MIGRATION.md](../migration/MIGRATION.md)；本次范围限定为[个人服务计划 §3 的 Personal-P1](../superpowers/plans/2026-11-16-personal-agent-service.md)，实际状态只以本报告记录的门禁证据为准，不改变其他批次的完成状态。

本次审查修正遵循 Memory v2 §8.2：Forget 请求必须绑定目标版本，持久审计身份由受信上下文提供；本包只建立可审计持久契约，不执行完整 Forget 状态迁移或重新学习阻断流程。

## 实施结果

- 新增纯领域包 `otakuneko_personal` 和 SQL 基础设施包 `otakuneko_personal_infrastructure`。`PersonalMemoryService` 通过 Repository Port 校验受信类型并读写持久对象。
- 新增版本化 Source、Evidence、Memory、AnalysisTask、Receipt、Forget Fixture；用户数据记录以 tenant 与 subject 复合键隔离，类型定义按受信管理 scope 注册并以 `(type_id, type_version)` 不可变持久化。
- `MemoryChangeProposal` 不接受用户身份、类型 schema、审核状态或授权状态。新记忆状态由 Service 固定为 `active/unverified`；更新使用 CAS，并在同一事务保留不可变版本快照及 actor、authorization、audit、operation key。
- `PersonalInformationTypeRegistry` 可注册 memory、goal、schedule 所属的受信版本类型；`PersonalMemoryService.apply` 只接受 memory 所有的类型，Goal/Schedule 类型由后续对应 Service 提交。
- 内置类型通过 `register_builtin_types(context)` 在受信启动步骤中持久化，要求 `personal.types.manage`。`apply` 始终先核对数据库中的类型定义，即使内存 registry 已有该类型；未持久化时在写入前拒绝，内存与持久定义不一致时报告冲突。
- Source/Evidence 按稳定自然身份处理重放：新生成的内部 ID、观察/登记时间与 audit 引用不同仍返回首次持久记录；访问范围、事件时间、证据内容等语义字段改变时报告冲突。
- `ForgetConstraint` 请求值只包含目标、目标版本（非空字符串）、作用范围与 operation key，不含 tenant、subject、actor、authorization、delegation、audit 或时间。`PersonalMemoryService.record_forget_constraint` 检查 `personal.memory.forget` scope；Repository 从 `TrustedPersonalContext` 注入完整身份和审计字段。相同 tenant/subject、operation key 与请求内容的重放返回首次持久记录，内容不同则冲突。
- AnalysisTask 固定 workflow/profile 版本、授权版本、来源与证据的精确版本、budget snapshot、Query/Run 关联和 Receipt 引用。`interest_hypothesis.confidence_level` 仅接受五个契约值。
- SQLite 迁移为 `0008_personal_memory.sql`，PostgreSQL 迁移为 `0007_personal_memory.sql`；两者均保留 Forget 的 target_version、actor/authorization 版本、nullable delegation 与相同唯一键。业务 wheel 纳入两个 Personal 包和两份迁移。Core 累计门禁与 `batches.json` 未改动。

## 验证证据

依赖同步与离线验证分开记录。授权非沙盒进程在 `backend/` 执行：

| 命令 | 退出码 | 结果 |
|---|---:|---|
| `uv sync --locked` | 0 | PASS；锁文件依赖已同步 |
| `uv run --locked python -c "import os,sys; print(os.getcwd()); print(sys.executable)"` | 0 | PASS；cwd 为 `backend/`，解释器为 `backend/.venv/Scripts/python.exe` |
| `uv sync --locked --extra postgresql` | 0 | PASS；按 lock 安装 PostgreSQL 验证所需 `psycopg==3.3.6` |
| `uv run --locked --extra postgresql python -c "import sys, psycopg; print(sys.executable); print(psycopg.__version__)"` | 0 | PASS；解释器为 `backend/.venv/Scripts/python.exe`，驱动版本 `3.3.6` |
| 首次配置 DSN 后运行 `uv run --locked python scripts/check_backend.py --work-package Personal-P1` | 1 | FAIL；默认环境未启用 PostgreSQL extra，测试在导入 `psycopg` 时终止，尚未连接或创建测试 schema |
| 最终 `uv run --locked --extra postgresql python scripts/check_backend.py --work-package Personal-P1` | 0 | PASS；完整 Personal-P1 门禁通过，22 passed、0 skipped、1 warning |

PostgreSQL DSN 从本地 Docker `otakuneko-db` 的配置在当前验证进程中构造，凭据未打印或写入项目/持久环境。PostgreSQL fixture 在目标数据库创建 UUID 随机 schema，设置独立 `search_path`，仅写入合成合同数据，并在 `finally` 中删除该 schema。完整门禁执行了 Ruff lint/format、严格 mypy、合同与架构测试、SQLite 和 PostgreSQL 迁移/重启/唯一约束/并发 CAS、业务 wheel 构建，以及隔离 venv 的离线安装与仓库外导入。Wheel 内容检查确认包含 Personal 包与迁移，且不包含 Harness 包；导入检查确认 Personal 业务包不需要 Core。

| 检查 | 结果 |
|---|---|
| TDD RED：新增受信 Forget 投影合同测试 | PASS（预期失败）；exit 1，因 `PersistedForgetConstraint` 尚未实现 |
| TDD RED：新增 Forget 授权与稳定重放测试 | PASS（预期失败）；exit 1，因 Service 写入口尚未实现 |
| TDD RED：SQLite 自定义类型服务重启回归 | PASS（预期失败）；exit 1，Service B 未从 Repository 恢复已持久化的自定义类型 |
| TDD RED：内置类型持久化启动与 Source/Evidence 重放回归 | PASS（预期失败）；exit 1，分别复现 SQLite 外键错误和重复来源 `SourceConflict` |
| TDD GREEN：本轮定向回归 | PASS；2 passed，受信启动后写入成功，稳定重放返回首次持久记录 |
| 首次最终 gate 尝试 | FAIL；exit 1，Ruff 报告导入顺序与格式问题，已修正后重跑 |
| 首次 PostgreSQL-enabled gate 尝试 | FAIL；exit 1，缺少 `psycopg`，失败发生在连接数据库和创建随机 schema 之前；启用锁定 extra 后重跑 |
| 最终 Personal-P1 gate | PASS；exit 0 |
| SQLite/PostgreSQL 合同、服务重启类型恢复、Source/Evidence 稳定重放、唯一约束、版本历史、并发 CAS、Forget 授权/审计/重放及迁移字段一致性 | PASS；含于最终 gate 的 22 passed |
| wheel 隔离安装与无 Core 导入 | PASS；含于最终 gate |
| PostgreSQL 真实迁移与合同 | PASS；使用本机 Docker PostgreSQL 15 执行真实迁移、重启、稳定重放、唯一约束与并发 CAS；无 skip，未用 mock 替代 |

## 限制与下一步

SQLite 与 PostgreSQL 验证均通过。当前没有 HTTP Host 构造 `TrustedPersonalContext` 的集成路径；后续 Host/API 接入应从 authenticated state 构造该上下文，并在接受写入前用具备 `personal.types.manage` scope 的可信上下文调用 `register_builtin_types`。未完成启动注册时，`apply` 会安全拒绝写入。Forget 当前只持久化可审计请求，不执行状态迁移或重新学习阻断。未读取旧 worktree 或已有应用数据；PostgreSQL 测试只在 `otakuneko-db` 的临时随机 schema 中执行，并由 fixture 清理。DSN 未持久化。未提交 Git commit，也未进入后续 Personal 工作包。
