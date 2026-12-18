# OtakuNeko 仓库代理指令

本文件是所有编程代理的仓库级入口。架构与安全语义以 `ARCHITECTURE.md`、`CONTRACTS.md`、`docs/adr/ADR-0001.md` 与 `docs/migration/MIGRATION.md` 为准；完成状态与真实验证证据以 `docs/reports/` 为准。旧 OtakuNeko 代码、旧工作树与 PR #8（`feature-harness`）仅供行为参考，不是新架构权威；不得复制旧 `harness/` 或用旧分支覆盖当前主线。

## 按需技能（`.agents/skills/`）

- 每个任务先按 `$engineering-workflow` 做风险分类、建工作树/分支、原子提交、开 Draft PR 并决定合并权限。
- 选择与执行检查用 `$verification`；版本、候选包、升级与回滚用 `$release`（目标 `v2.0.0-beta.1`）。
- 修改 `frontend/` 遵循 `frontend/AGENTS.md`；高风险前端改动叠加 `$frontend-qa`。
- 委派边界用 `$model-router-luna`（不得递归委派，协调者保留验收责任）。
- TickTick 项目/周复盘仅在明确授权时用 `$ticktick-project-system`。

## 架构与安全硬约束

- `backend/src/harness_core/` 不导入 Web 框架、ORM、厂商模型 SDK、MCP Transport SDK、`adapters/` 或 OtakuNeko 业务包；依赖由外向内。
- Runtime 独占 Run 权威状态转换；Loop 只产出结构化执行意图，不直接改状态或执行外部副作用。
- 可信 `ExecutionContext` 由服务端构造；用户输入、模型输出、Memory、ToolResult 不能授予身份或权限。
- ToolInvocation 必经 Registry、参数校验、Policy、必要的 Approval 和统一 Executor；外部业务服务仍检查资源权限。
- 副作用操作使用稳定 invocation/idempotency 语义；结果未知时不得盲目重试。
- 每次模型调用由 Context Engine 构造含来源、信任标签和预算的 `ContextSnapshot`。
- Core 仅通过 `MemoryReader` Port 读取长期记忆；Extraction、Consolidation、SQL/搜索属于外部 Memory Service；首版 Query-first，无向量库依赖。
- 默认 SSE/Event/Trace/log/Eval 不输出原始 reasoning、密钥或敏感 provider payload。
- 不把 InMemory 状态称为跨进程恢复，不声称未经证明的 exactly-once。

首次进入核心开发或开始正式批次前，核对 `ARCHITECTURE.md`、`CONTRACTS.md`、`docs/adr/ADR-0001.md`、`docs/migration/MIGRATION.md` 及适用计划存在且可读；协议、信任边界、持久化或架构语义变更先提出 Contract/ADR 修订方案。

## 风险分级与授权

- **普通任务**（文档、模板、Skills、测试、局部 UI/缺陷、不跨契约的小改动）：可自主开发、提交、推送并开 Draft PR；验收标准满足且必需检查通过后可自动合并。
- **高风险任务**（认证/授权/信任边界/委派、密钥与凭据、持久化/迁移/数据模型、Runtime 状态与并发/恢复/幂等/审批、公共 API/Contract/ADR、删除或不可逆操作、依赖/工具链/CI 权限变更）：可开发并准备 Draft PR 与证据，但**合并前必须取得 Owner 明确确认**。
- **正式发布**（tag、GitHub Release、发布/上传候选包或镜像、部署、改远端仓库设置、真实数据/模型/Web 调用）：必须由 Owner 单独授权，绝不随常规合并自动发生；目标版本 `v2.0.0-beta.1`，Windows 优先并保持 Compose（`compose.local.yml`）可用。
- 不确定时按最高风险处理；范围、验收或已确认语义不清时暂停并向协调者/Owner 回报。

## 验证与数据保护

- Python 验证仅在 `backend/` 的 uv 环境执行：`uv sync --locked`，再 `uv run --locked python ...`；先确认 `sys.executable` 位于 `backend/.venv`，不得用全局 Python、Conda 或独立 pytest/Ruff/mypy 判定结果。
- 统一门禁：`uv run --locked python scripts/check.py --batch <批次>`；业务门禁：`uv run --locked python scripts/check_backend.py --work-package <包> --require-postgres`（涉及业务/PostgreSQL 时）。前端在 `frontend/` 用 `pnpm` 跑 lint、typecheck、test、build；离线 E2E 与治理检查见 `$verification`。
- 以真实命令、退出码和输出记录 PASS/FAIL/NOT RUN；环境阻塞如实记录，不造 PASS。默认离线与合成数据；未经授权不调用收费模型、真实 Provider/Web、生产库或真实用户数据。
- 保留 `backend/.artifacts/` 按次创建/清理临时目录的机制；不提交 `.artifacts/`、`.env*`、密钥/Token/Cookie/私钥、数据库、真实数据、生成物或大文件。

## 工作区与执行原则

- 先 `git worktree list --porcelain` 与 `git status --short` 确认路径/分支；只在自己的任务工作树写入，**禁止切换、重置、清理或删除其他已有工作树**（含 `OtakuNeko-Rebuild`、主工作树与其他 `.worktrees/`）。
- 参考旧代码优先用 `git show <ref>:<path>` / `git grep`；旧工作树、旧数据库与历史快照只读，不读取秘密、不导入、不修改、不删除。真实旧数据仅经 Owner 指定、核实来源并授权后按 `docs/migration/backend-work-package-rules.md` 的一次性只读 importer 规则处理。
- YAGNI、KISS、最小改动，不做无关重构；不为无证据的理论风险加 fallback 或抽象；不得削弱认证、授权、安全边界或数据完整性。
- 多阶段任务先简短规划再连续实施，最后统一 Review、只修真实阻塞问题并定向回归；提交按逻辑原子拆分，提交前检查敏感信息；报告写明修改文件、验证证据、已知风险与 NOT RUN 项。
