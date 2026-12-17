# Harness Core — Codex 仓库指令

## 项目与规范

本仓库从零建立独立、通用、可测试的 Agent Harness Core。旧 OtakuNeko 代码仅供实现和行为测试参考，不是新架构的权威；不得复制旧 `harness/` 目录作为新 Core。

普通维护、只读分析、文档整理和局部 UI 调整按影响范围查阅规范。涉及协议、信任边界、持久化或架构决策时核对相关 Contract、架构条款和 ADR。

首次进入 Harness 核心开发或开始新的正式 Batch 时，实际核对并阅读以下四份文件及适用计划：

1. `ARCHITECTURE.md`：模块所有权、依赖、信任边界、安全不变量。
2. `CONTRACTS.md`：Execution / Context / Memory 协议及数据契约。
3. `docs/adr/ADR-0001.md`：已接受的架构决策。
4. `docs/migration/MIGRATION.md`：迁移入口。当前 Batch01–16 以 `docs/superpowers/plans/2026-10-28-harness-rebuild-batch01-16.md` 为准；原 B00–B18 已归档。

上述开发与 Batch 开始前先确认四份文件存在且可读，批次报告列出适用的规范及路径。缺失、冲突、协议不完整或旧代码与新基线矛盾时，说明冲突并提出最小修订及理由；重要语义变更先提出 Contract/ADR 修订方案。

## 架构与安全硬约束

- `backend/src/harness_core/` 不导入 Web 框架、ORM、厂商模型 SDK、MCP Transport SDK、`adapters/` 或 OtakuNeko 业务包；依赖由外向内。
- Runtime 独占 Run 权威状态转换；Loop 只产出结构化执行意图，不直接改状态或执行外部副作用。
- 可信 `ExecutionContext` 由服务端构造；用户输入、模型输出、Memory、ToolResult 不能授予身份或权限。
- ToolInvocation 必经 Registry、参数校验、Policy、必要的 Approval 和统一 Executor；外部业务服务仍检查资源权限。
- 副作用操作使用稳定 invocation/idempotency 语义；结果未知时不得盲目重试。
- 每次模型调用由 Context Engine 构造含来源、信任标签和预算的 `ContextSnapshot`。
- Core 仅通过 `MemoryReader` Port 读取长期记忆；Extraction、Consolidation、SQL/搜索属于外部 Memory Service。首版 Query-first，无向量库依赖。
- 默认 SSE/Event/Trace/log/Eval 不输出原始 reasoning、密钥或敏感 provider payload。
- 不把 InMemory 状态称为跨进程恢复，不声称未经证明的 exactly-once。

## Batch 执行与验收

1. 读取四份基线及本 Batch 计划，确定验收标准，给出简短计划。先实现 Contract/Port 与实际消费者，再引入 Adapter；不造无使用者的抽象。
2. 先用 Scripted Fake Model、Fake Memory、Fake Tool 完成可重复离线测试；不调用收费模型、生产数据库、真实用户数据或网络写接口。
3. 每个 Batch 执行功能、合同、安全测试及架构依赖审查，记录实际命令、退出码和 PASS/FAIL/NOT RUN。只以 `docs/reports/` 判断完成状态，不凭计划或历史环境故障断言结果。
4. 仅执行用户指定 Batch。报告修改文件、验收结果、已知风险和下一批次建议；未经明确要求不自动进入下一 Batch、不提交 commit 或破坏性清理。若原仓库不可读，明确说未参考其源码；B00–B02 无须访问旧仓库。
5. Batch11–13 还须先读 `docs/migration/backend-work-package-rules.md` 中的 ADR、业务边界、数据及门禁补充。Batch14 直接迁移前端到新 API，不建立长期旧 API 适配器。

## Python 验证：仅用 backend/ 的 uv 环境

所有 Python 验证在 `backend/` 中执行；先 `uv sync --locked`，再用 `uv run --locked python ...` 运行门禁、pytest、Ruff、mypy 和构建。分别记录同步与离线验证结果。开始时打印 `sys.executable` 并确认其位于 `backend/.venv`；不得以全局 Python、Conda base 或独立的 pytest/Ruff/mypy 命令判定结果。显式确认当前目录，不能只依赖工具的 `workdir` 参数。

```powershell
uv sync --locked
uv run --locked python -c "import sys; print(sys.executable)"
uv run --locked python scripts/check.py --batch Batch05  # 替换为本次 Batch
```

定向验证同样使用 `uv run --locked python -m pytest ...`、`uv run --locked python -m ruff check ...`、`uv run --locked python -m mypy src`。统一门禁在 `backend/.artifacts` 逐次创建并清理 pytest 临时目录，保留此机制。只有实际退出码和完整输出支持时才能记 PASS；环境阻塞时如实记 FAIL/NOT RUN。

若受限沙盒出现 Ruff `3221225794`/`0xC0000142`、`_ctypes` DLL 初始化或 uv 缓存权限错误，按工具流程授权非沙盒重跑原命令并记录方式；不要直接判定依赖缺失或重建 venv。

## 旧实现参考与工作区安全

需要参考旧源码时，先用 `git worktree list --porcelain` 确认真实路径和分支；优先用 `git show <reference>:<path>`、`git grep` 读取已提交内容。未提交内容仅在获得只读权限后读取；无法确认目录时不猜测。旧工作目录只读，禁止修改、删除、格式化或执行改变其 Git 状态的命令；只在当前 Reconstruction Worktree 改代码。

已知旧 worktree/数据库继续视为测试数据：不读取、不导入、不修改、不删除。真实旧数据仅在项目 Owner 单独指定、核实来源并授权后，按一次性只读 importer 规则处理；详见 `docs/migration/backend-work-package-rules.md`。

实现新 Harness 模块时，先读新规范和 Contract，再分析旧算法、安全约束与测试行为，按新架构重写并执行 Contract Tests 和 Architecture Compliance Review。冲突时以新架构为准。

## 按需规则与执行方式

- TickTick 项目创建、同步、分析或周复盘：使用 `$ticktick-project-system` 及其按需引用文档；周复盘遵循其中的 Weekly Review 模板。不要将 TickTick 项目规则用于普通代码任务。
- 修改 `frontend/` 时遵循 `frontend/AGENTS.md`；普通 UI 工作按其中的轻量流程执行，认证、权限、隐私、数据和 API 契约仍按全局风险要求验证。
- 默认以 YAGNI、KISS、最小改动和风险分级验证推进。不要为无证据的理论风险加入 fallback、重复校验、未来抽象或无关重构；不得削弱认证、授权、安全边界或数据完整性。
- 多阶段任务先简短规划，再连续实施；各阶段只做必要的轻量检查，最后统一 Review、集中修复真实阻塞问题并定向回归。不自动进入反复完整 Review 循环。
- 低风险改动做必要检查；一般业务逻辑做相关测试或类型检查；Runtime、权限、迁移、持久化、并发与恢复等高风险改动在关键节点定向验证，最终完成相关测试与 Review。不要仅为省 Token 忽略数据丢失、权限绕过或不可逆副作用。
- Review 聚焦目标、逻辑、契约、安全、数据一致性和明显复杂度；区分阻塞问题与风格或理论建议。复用已读上下文和已通过且未受影响的检查，避免重复报告。目标明确时自主推进，最终简报变更、验证、真实风险。
