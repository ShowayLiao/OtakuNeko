# 工程治理升级 #11 — Phase 0 基线隔离报告

- 日期：2026-12-18
- 范围：Phase 0 只读基线核实、PR #8 独有功能分类、旧工作区风险盘点
- 本阶段不修改已有工作树、不读取秘密或真实数据、不改动 #8、不触发远端工作流

## 1. 基线核实

| 项目 | 结果 |
| --- | --- |
| 远端 `main` | `cd0a1634bcb41fc2d74bc63240fef609ef79ead0`（`gh api repos/ShowayLiao/OtakuNeko/git/ref/heads/main`） |
| `origin/main` | 同为 `cd0a1634bcb41fc2d74bc63240fef609ef79ead0`（`Rebuild OtakuNeko (#9)`，2026-12-18） |
| 本地 `main` | `b595f03239f380aa2f534eab18022eecb78302e6`（2026-05-20，旧 V2，落后 origin/main 1 个提交） |
| 任务分支/工作树 | `infra/11-engineering-workflow` / `E:/HACCI/Documents/tools/OtakuNeko/.worktrees/infra-11-engineering-workflow` |
| 任务基线 | 从 `origin/main` 创建；创建后 `HEAD = cd0a1634...`、工作树干净 |

说明：本仓库为多工作树仓库，主工作树位于 `E:/HACCI/Documents/tools/OtakuNeko`，`E:/HACCI/Documents/tools/OtakuNeko-Rebuild` 是既有 linked worktree。新任务工作树位于主工作树的 `.worktrees/` 下，未切换、重置或清理任何既有工作树。

## 2. PR #8（`feature-harness`）只读分类

- PR #8：`OPEN`，head `bc1cb8546873e1b59bc9cec118cd04b85e6de92d`（分支 `feature-harness`），base `b595f032`（旧本地 main），`mergeable = CONFLICTING`。
- 与 `origin/main` 的关系：merge-base 为 `b595f032`；#8 独有 147 个提交、612 个文件路径；`origin/main` 独有 2860 个文件路径。
- 结论：**不得直接合并或 cherry-pick 整分支**。合并会回退当前重建主线的大量文件并产生冲突；保留 #8 原样，按需再评估其中仍有效的资产。

### 2.1 已被当前主线取代（仅参考，不迁移）

- 旧 `backend/app/**`（agents、capabilities、harness、memory、trace、api、services、repositories、schemas、models、worker 等旧分层与 LangGraph 兼容实现）。
- 旧 `backend/tests/{capabilities,acceptance,evaluation,harness,api,agents,memory,services,trace,mcp,proactive,repositories}` 旧测试布局。
- 旧 `backend/alembic/**` 与旧迁移版本；当前主线已使用 `backend/migrations/{sqlite,postgresql}` + `repository_sets.py` 自管迁移账本。
- 旧 `backend/Dockerfile`、旧 `.env.example` 变量、旧前端组件/服务实现、旧根 `tests/` 等。
- 与 #8 共有的共享文件也存在实质差异（如 `AGENTS.md`、`README.md`、`pyproject.toml`、`.env.example`、`.gitignore` 等）；后续若需参考其中条目，应逐项移植而非合并分支。

### 2.2 #8 独有、主线上暂无对应物的候选资产（后续评估）

- `.codex/`：`agents/luna_worker.toml`、`hooks.json`、`hooks/task_log.py`、`hooks/test_task_log.py`（Codex 任务日志与受限 worker 配置）。
- 4 个独立 workflow：`.github/workflows/{ci,evaluation,frontend-qa,l6-trend}.yml`（含仓库质量汇总、定时 evaluation/live trend、mock E2E；当前主线只有 `frontend-quality`、`business-offline`、`harness-offline` 三个 workflow）。
- 评测资产：`backend/evals/**`（配置文件、JSONL 数据集、基线、review 样本）与 `backend/app/evaluation/**`（旧评测实现；主线已有不同的 `backend/benchmark/` 与 `backend/evals/harness/`，迁移前必须避免重复体系）。
- 治理/脚本类：`backend/scripts/{capability_ci_summary,check_configuration,check_configuration_coverage,check_type_baseline}.py`。
- 文档类：`docs/architecture/*.md`（7 篇旧架构/评测/审查参考）、`docs/changelog/archive.md`、`frontend/FORMAT_CHECK_DECISION.md`；旧 `AGENTS.md` 中的项目管理/TickTick 章节与 #11 按需技能目标重叠，应在本轮以 Skills 形式重新组织。

## 3. 旧工作区与数据风险（只读盘点）

| 位置 | 状态 | 风险/处理 |
| --- | --- | --- |
| `E:/HACCI/Documents/tools/OtakuNeko`（主工作树） | 干净，`feature-harness @ bc1cb854`（PR #8 head） | 保留原样；不要用它做 #11 基线（其 base 陈旧） |
| `E:/HACCI/Documents/tools/OtakuNeko-Rebuild` | `refactor/unified-tool-registration @ 03c54d77`，脏：219 条（104 tracked 修改/删除 + 164 未跟踪） | 禁止切换/清理/重置；含大量在途改动与未跟踪资料 |
| 同上（敏感文件名线索，未读取内容） | `.env.local`、`.artifacts/debug-mcp/mcp-credential.key`、`.artifacts/debug-mcp/business.sqlite3`、`cookies.txt`、`bangumi-oauth.env.ps1`、`.artifacts/` 历史产物 | 视为秘密/真实数据风险，不读取、不复制、不提交、不外传 |
| `E:/HACCI/Documents/tools/OtakuNeko/.worktrees/chat-agent-interaction-remediation` | `bb8df1b9`，脏 32 条 | 保留原样，不触碰 |
| `E:/HACCI/Documents/tools/OtakuNeko/.worktrees/frontend-agent-contracts` | `5b02b73b`，脏 18 条 | 保留原样，不触碰 |
| `E:/HACCI/Documents/tools/OtakuNeko/.worktrees/remove-langgraph-compatibility` | `bb8df1b9`，脏 6 条 | 保留原样，不触碰 |
| `.gitignore` 与 `.agents/` | `.gitignore` 以 `.agents/` 整目录忽略，但 `origin/main` 已跟踪其中 10 个 skill 文件；非跟踪分支的磁盘副本会被静默忽略 | 本轮在任务分支改为精确跟踪 `.agents/skills/`；不清理旧工作树里的副本 |

其它基线风险：

- 本地 `main` 停在 `b595f032`，任何“按本地 main 盘点”的结论都会过时；后续统一以已核实的 `origin/main` 为准。
- `E:/HACCI/Documents/tools/OtakuNeko-Rebuild` 的 `docs/reports/_audit/h-database-migrations.md` 等历史审计基于更早版本，迁移数量/表数量已变化，不作为当前基线。
- 既有 `archive/pre-harness-main` 等旧引用和主工作树旧分支仅作参考，不作为实现或验收依据。

## 4. Phase 0 验收

- [x] 远端/main 基线完整 SHA 已核实并记录。
- [x] 新任务工作树从 `origin/main` 创建且初始干净。
- [x] PR #8 独有资产与旧架构已分类，未合并/未改动 #8。
- [x] 旧工作区脏状态与敏感文件风险已记录，未读取秘密、未清理任何既有工作树。
- [x] 未触发工作流、未改远端设置、未发布。

Phase 1 交付（精简 AGENTS、Skills 精确跟踪与新增按需技能、CONTRIBUTING、Issue 表单与 PR 模板、模板与自然语言流程测试）见本分支后续提交与 PR。
