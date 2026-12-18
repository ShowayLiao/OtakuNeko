# 工程治理升级 #11 — Phase 0 基线隔离报告

- 日期：2026-12-18
- 范围：Phase 0 只读基线核实、PR #8 独有功能分类、既有工作区风险盘点
- 公开说明：本报告只使用角色与风险类别，不记录本机绝对路径、本机用户名或敏感文件定位；未读取秘密/真实数据，未改动 #8 或其他工作区。

## 1. 基线核实

| 项目 | 结果 |
| --- | --- |
| 远端 `main` | `cd0a1634bcb41fc2d74bc63240fef609ef79ead0`（经 GitHub API 读取 `refs/heads/main`） |
| `origin/main` | 同为 `cd0a1634bcb41fc2d74bc63240fef609ef79ead0`（`Rebuild OtakuNeko (#9)`，2026-12-18） |
| 本地 `main` | `b595f03239f380aa2f534eab18022eecb78302e6`（2026-05-20，旧 V2，落后 origin/main 1 个提交） |
| 任务分支 | `infra/11-engineering-workflow`（独立任务工作树，从 `origin/main` 创建） |
| 任务基线 | 创建后 `HEAD = cd0a1634bcb41fc2d74bc63240fef609ef79ead0`，工作树干净 |

说明：本仓库为多工作树仓库；新任务工作树独立于主工作树与其他并行任务工作树，未切换、重置或清理任何既有工作树。

## 2. PR #8（`feature-harness`）只读分类

- PR #8：`OPEN`，head `bc1cb8546873e1b59bc9cec118cd04b85e6de92d`（分支 `feature-harness`），base `b595f032`（旧本地 main），`mergeable = CONFLICTING`。
- 与 `origin/main` 的关系：merge-base 为 `b595f032`；#8 独有 147 个提交、612 个文件路径；`origin/main` 独有 2860 个文件路径。
- 结论：**不得直接合并或 cherry-pick 整分支**。合并会回退当前重建主线的大量文件并产生冲突；保留 #8 原样，按需再评估其中仍有效的资产。

### 2.1 已被当前主线取代（仅参考，不迁移）

- 旧 `backend/app/**`（agents、capabilities、harness、memory、trace、api、services、repositories、schemas、models、worker 等旧分层与 LangGraph 兼容实现）。
- 旧 `backend/tests/{capabilities,acceptance,evaluation,harness,api,agents,memory,services,trace,mcp,proactive,repositories}` 旧测试布局。
- 旧 `backend/alembic/**` 与旧迁移版本；当前主线已使用 `backend/migrations/{sqlite,postgresql}` + `repository_sets.py` 自管迁移账本。
- 旧 `backend/Dockerfile`、旧环境变量模板变量、旧前端组件/服务实现、旧根 `tests/` 等。
- 与 #8 共有的共享文件也存在实质差异（如 `AGENTS.md`、`README.md`、`pyproject.toml`、`.env.example`、`.gitignore` 等）；后续若需参考其中条目，应逐项移植而非合并分支。

### 2.2 #8 独有、主线上暂无对应物的候选资产（后续评估）

- `.codex/`：`agents/luna_worker.toml`、`hooks.json`、`hooks/task_log.py`、`hooks/test_task_log.py`（Codex 任务日志与受限 worker 配置）。
- 4 个独立 workflow：`.github/workflows/{ci,evaluation,frontend-qa,l6-trend}.yml`（含仓库质量汇总、定时 evaluation/live trend、mock E2E；当前主线只有 `frontend-quality`、`business-offline`、`harness-offline` 三个 workflow）。
- 评测资产：`backend/evals/**`（配置文件、JSONL 数据集、基线、review 样本）与 `backend/app/evaluation/**`（旧评测实现；主线已有不同的 `backend/benchmark/` 与 `backend/evals/harness/`，迁移前必须避免重复体系）。
- 治理/脚本类：`backend/scripts/{capability_ci_summary,check_configuration,check_configuration_coverage,check_type_baseline}.py`。
- 文档类：`docs/architecture/*.md`（7 篇旧架构/评测/审查参考）、`docs/changelog/archive.md`、`frontend/FORMAT_CHECK_DECISION.md`；旧 `AGENTS.md` 中的项目管理/TickTick 章节与 #11 按需技能目标重叠，应在本轮以 Skills 形式重新组织。

## 3. 既有工作区与数据风险（只读盘点）

| 角色 | 状态 | 风险/处理 |
| --- | --- | --- |
| 主工作树（PR #8 head，`feature-harness`） | 干净，`bc1cb854` | 保留原样；不作 #11 基线（base 陈旧） |
| 既有重构工作树（`refactor/unified-tool-registration @ 03c54d77`） | 脏：219 条（104 tracked 修改/删除 + 164 未跟踪） | 禁止切换/清理/重置；含大量在途改动与未跟踪资料 |
| 同上：本地敏感/环境风险类别 | 未跟踪或忽略的本地环境配置、凭据/密钥缓存、数据库、Cookie、授权缓存等（不列具体文件/位置，未读取内容） | 视为秘密/真实数据风险：不读取、不复制、不提交、不外传 |
| 其他并行任务工作树（角色 A/B/C） | 分别脏 32 / 18 / 6 条，HEAD 分别为 `bb8df1b9` / `5b02b73b` / `bb8df1b9` | 保留原样，不触碰、不清理 |
| `.gitignore` 与 `.agents/` | `.gitignore` 以 `.agents/` 整目录忽略，但 `origin/main` 已跟踪其中 10 个 skill 文件；非跟踪分支的磁盘副本会被静默忽略 | 任务分支改为精确跟踪 `.agents/skills/`；不清理既有工作树里的副本 |

其它基线风险：

- 本地 `main` 停在旧提交，任何“按本地 main 盘点”的结论都会过时；后续统一以已核实的 `origin/main` 为准。
- 既有重构工作树中的历史数据库迁移审计基于更早版本，迁移数量/表数量已变化，不作为当前基线。
- 既有旧引用和主工作树旧分支仅作参考，不作为实现或验收依据。
- **可审查的无密钥模板**（`.env.example`、`.env.local.example`，仅占位值、可随仓库评审）与**真实环境文件**（本机实际使用的 `.env*` 配置，仅本机存在）不同：后者属于秘密/真实配置，不读取、不复制、不提交。

## 4. Phase 0 验收

- [x] 远端/main 基线完整 SHA 已核实并记录。
- [x] 新任务工作树从 `origin/main` 创建且初始干净。
- [x] PR #8 独有资产与旧架构已分类，未合并/未改动 #8。
- [x] 既有工作区脏状态与敏感风险类别已记录，未读取秘密、未清理任何既有工作树。
- [x] 未触发工作流、未改远端设置、未对外发布。

## 5. 工程治理边界（本轮同步）

- **环境文件边界**：可审查的 `.env.example`/`.env.local.example` 仅含占位值、不含真实密钥；真实环境文件不读取、不复制、不提交。
- **自动候选产物 vs 对外发布**：CI 或本地按授权自动构建并保存不含秘密/真实数据的候选产物（工作流 artifacts、wheel、报告）不属于对外发布；对外发布（tag、GitHub Release、向外部上传/发布候选包或镜像、部署、修改远端设置）须 Owner 单独授权，且按每次对外发布单次确认。
- **独立复核绑定**：复核记录必须绑定 `base_sha` 与 `head_sha` 的完整 40 位 SHA；换头失效（HEAD 变化即须重新复核并重跑受影响检查）；主线前移须重验；必需检查/审查/保护规则未配置时不得按空集通过（记录 `NOT CONFIGURED` / `NOT VERIFIED` 并阻塞）。
- **高风险扩展**：削弱或绕过门禁/测试、修改 Agent 权限/指令/委派边界、修改发布入口（release/publish/tag/部署脚本或 workflow）按高风险处理，合并前须 Owner 明确确认。
- **工作模式与授权边界**：只读任务仅读取、不写文件、不改变状态；实施授权限定批次与范围，不得越权扩大；破坏性动作执行前另批单独授权；旧工作树仅读已提交引用，未提交内容须单独只读许可；旧数据默认禁读；禁止新规则自授权。
- **批次验证恢复**：每批执行功能、契约（合同）、安全测试及架构依赖审查，记录实际命令、退出码与 PASS/FAIL/NOT RUN，只以 `docs/reports/` 判断完成状态；仅执行指定批次，不自动进入下一 Batch；Batch11–13 先读 `docs/migration/backend-work-package-rules.md` 的业务门禁补充。
- **验证证据分层**：`tests/harness/governance` 等模板/自然语言场景检查属于静态一致性检查，静态规则/表格校验不构成对自然语言语义的完全证明，不等同于实际端到端流程；端到端证据来自真实命令输出、CI 实际运行与授权范围内的流程记录，未运行项如实标记 `NOT RUN`。Compose 隔离只做静态结构与静态负例核对，不启动 Docker；实际 `build`/`up -d`/`ps`/`down` 冒烟为 `NOT RUN`。

Phase 1 交付（精简 AGENTS、Skills 精确跟踪与新增按需技能、CONTRIBUTING、Issue 表单与 PR 模板、模板与自然语言流程静态测试）见本分支后续提交与 PR。
