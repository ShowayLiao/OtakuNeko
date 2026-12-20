---
name: verification
description: "Use when selecting and running repository checks for a change and recording PASS, FAIL or NOT RUN evidence."
---

# 验证（按需）

授权边界：只读任务仅读取、不写文件、不改变状态；实施授权限定批次与范围，不得越权扩大；破坏性动作执行前另批单独授权；旧工作树仅读已提交引用，未提交内容须单独只读许可；旧数据默认禁读；禁止新规则自授权。

批次约束：每批执行功能、契约（合同）、安全测试及架构依赖审查，记录实际命令、退出码与 PASS/FAIL/NOT RUN，只以 docs/reports/ 判断完成状态；仅执行指定批次，不自动进入下一 Batch；Batch11–13 先读 docs/migration/backend-work-package-rules.md 的业务门禁补充。

普通任务无需审批，验收标准满足且必需检查通过后可自动合并；高风险任务合并前须 Owner 明确确认；对外发布须 Owner 单独授权（每次对外发布单次确认）。

## 原则

- 先看改动范围，再选择最少但充分的检查；高风险改动在关键节点定向验证，不省略权限、迁移、数据完整性、恢复与并发检查。
- 以真实命令、退出码和输出为证据；明确区分 `PASS`、`FAIL`、`NOT RUN`，没有输出支持不得记通过。环境阻塞时如实记录。
- 默认离线与合成数据；不调用收费模型、真实 Provider/Web、生产数据库、真实用户数据。真实模型/外部服务调用未经 Owner 授权一律 `NOT RUN`。
- 已通过且未受本次改动影响的检查可以复用；改动后重新运行受影响部分。最终在 PR 里给出原始命令与结果表。
- 提交与 PR 拆分验证：最小可验证修改单独原子提交；相关提交组先按本技能最小充分检查验证，验证后成组推送，不把未验证或失败中间状态记为 PASS；同目标追加原 PR（不另开新 PR）后重跑受影响检查并更新换头绑定复核。PR 按可独立验收与回滚的交付单元收集/呈现证据：相关文档可合批；独立缺陷、权限安全、迁移、紧急修复各自单列；CI 去重单独 PR，不混入文档/功能 PR。上述规范仅明确低风险场景适用普通规则；混合任务按最高风险保留 Draft 与 Owner 审批，拒绝降级。
- **静态检查与端到端区分**：`tests/harness/governance` 等对模板、Skills、自然语言场景的检查属于**静态**一致性检查，只证明结构/文本一致，不等同于实际**端到端**流程；静态规则/表格校验不构成对自然语言语义的完全证明；端到端证据来自实际运行的命令输出、CI 运行与授权范围内的流程记录，未运行项记 `NOT RUN`。
- 可审查的无密钥模板（`.env.example`、`.env.local.example`，仅占位值）与**真实环境文件**（本机实际 `.env`/`.env.local` 等）不同：不读取、不复制、不提交真实环境文件；验证不得包含秘密或真实数据。
- 验证本身不执行对外发布；CI 或本地自动构建并保存不含秘密/真实数据的候选产物（artifacts/wheel/报告）不属于对外发布，可按授权自动执行；对外发布（tag、GitHub Release、外部上传/发布、部署）须 Owner 单独授权（每次对外发布单次确认）。
- 高风险改动（含削弱或绕过门禁/测试、修改 Agent 权限/指令/委派边界、修改发布入口）须按高风险流程取得 Owner 明确确认后才能合并；验证记录不得掩盖这些变更。

### 证据复用

复用前核对测试对象（含未提交差异）、命令、依赖、配置与运行环境。已有通过记录可追溯且这些输入未变时，直接引用原结果。无法确定影响面时执行适用检查。失败、未运行或缺失的记录不能充当通过证据。独立复核绑定、主线同步重验、各事件的必需 CI 及明确要求的重复性试验仍按原规则执行。

## 变更范围 → 必需检查

| 变更范围 | 命令 |
| --- | --- |
| 文档、模板、Skills、治理文件 | `cd backend && uv run --locked python -m pytest tests/harness/governance -q`；另做 YAML/frontmatter/链接校验（可随该测试覆盖） |
| Harness（`backend/src/harness_*`、`backend/tests/harness/`） | `cd backend`；`uv sync --locked`；`uv run --locked python -c "import sys; print(sys.executable)"`；`uv run --locked python scripts/check.py --batch <最近相关批次>`；定向 `uv run --locked python -m pytest ...`、`uv run --locked python -m ruff check ...`、`uv run --locked python -m ruff format --check ...`、`uv run --locked python -m mypy src` |
| 业务后端（`backend/src/otakuneko_*`、`backend/business/`、`backend/migrations/`） | 同上先同步；`uv run --locked python scripts/check_backend.py --work-package <如 Batch11-B> --require-postgres`；无 PostgreSQL 环境时记录相关测试 `NOT RUN`/skip 原因，不伪报 |
| 前端（`frontend/**`） | `cd frontend`；`pnpm install --frozen-lockfile`；`pnpm lint`；`pnpm typecheck`；`pnpm test`；`pnpm build`；相关离线 E2E：`pnpm exec playwright test --config=offline.config.ts --reporter=line`（Linux/CI 设 `E2E_OPENSSL=/usr/bin/openssl`） |
| Run Inspector（`run-inspector/**` 与 Inspector 浏览器测试） | `cd run-inspector`；`pnpm install --frozen-lockfile`；`pnpm build`；`pnpm typecheck`；`pnpm test`；前端 `pnpm exec playwright test --config=offline-inspector.config.ts --reporter=line` |
| Windows 启动器、Compose、升级/回滚 | 见 `$release`；至少 `start_all.bat check`（可用时）、Compose 配置校验/构建与合成数据冒烟；证据必须标明是否实际执行 |

说明：

- `scripts/check.py` 依次执行 required files、`ruff check`、`ruff format --check`、`mypy`、`pytest tests/harness`（含 JUnit `required_tests` 校验与 2 个既有 allowed skip）、构建 wheel、隔离 venv `--no-index --no-deps` 安装与仓库外 import 验证。
- `scripts/check_backend.py` 依次执行 wheel 构建与内容/entry point 校验、wheel 入口导入校验、ruff、格式、mypy、`pytest tests/backend`（含 JUnit 校验）与要求的 PostgreSQL 测试。
- 远端 CI（`.github/workflows`）：由 `ci` 编排统一触发并去重；`frontend-quality`（前端 lint/typecheck/test/build、离线 Playwright、Inspector）、`business-offline`（PostgreSQL 16 + `Batch11-B --require-postgres`）、`harness-offline`（`CCO-R1.2` 累计门禁 + C5 context quality）为可复用门禁工作流。功能分支 push 仅跑治理静态检查（`pytest tests/harness/governance -q`）并上报 `CI lightweight summary`；Draft PR 按变更范围检查（未知范围与未映射路径全量）并上报 `CI draft scope summary`；Ready PR（覆盖 `ready_for_review` 与就绪后 `synchronize`）与 `merge_group` 跑全量六项 job 并上报固定必需汇总 `CI required summary`；`main` push、tag 与 `workflow_dispatch` 同样跑全量六项 job 并执行逐项失败阻断，但分别使用 `CI main summary`、`CI release summary`、`CI manual summary` 独立汇总名（手动运行不占用固定必需检查名）；汇总逐项核对六个 job，必跑项缺失、意外跳过、失败或取消均阻断。用 `gh pr checks <pr>` 查看状态；事件矩阵与覆盖清单见 `docs/internal/ci-workflow-matrix.md`。CI 通过不能替代针对本次改动的本地定向证据。
- `tests/harness/governance` 是**静态**模板/规则回归入口，不替代实际端到端流程。
- 提交前轻量检查入口：`scripts/check_commit.py`（不自动安装钩子；`--scope` 必填且**显式范围不可缺省**，`--no-renames` 下**重命名**检查源/目标、**删除**按作用域校验；路径与大小检查前只生成不读取内容的**暂存元数据清单**摘要，Git 读取失败时**失败时闭锁**）只读暂存区校验任务分支与基线、显式暂存范围、保护已有修改、Conventional Commits 中文、敏感信息与大文件（不输出秘密；被禁止的真实环境文件不读取内容），并输出按模块验证建议与阶段 SHA 恢复说明；获准**免 Issue** 的轻量任务可用无编号分支（不强制创建无意义 Issue）；临时仓库正负测试位于 `tests/harness/governance/test_commit_guard.py`。
- 入口补充约束：基线固定本地 `refs/remotes/origin/main`（离线边界：不查询远端，禁止降级 main、同名 tag 或 HEAD 伪造）；`--scope` 必填且 `*` 不跨目录、递归显式 `**`；`--message`/`--message-file` 必须提供（无消息不得完整 PASS），消息文件仅可信普通文件、拒绝链接及环境文件；路径与大小检查前仅生成不读取内容的元数据清单摘要（失败时闭锁）；拒绝冲突、gitlink、未知状态及有损路径，仅明确 D 可无新 blob；模板同样查赋值（含 SERVICE_API_KEY），仅精确占位值放行；独立固定本地 refs/remotes/origin/main 并末检，显式全限定 ref/完整 SHA 基线仍需通过固定主线祖先检查（旧祖先如旧 SHA/旧远端不得掩盖落后于固定主线；缺失或中途漂移均拒绝）；不主动比较未暂存业务内容（不执行工作区 git diff 内容比较），仅校验暂存清单并准确提示未暂存/未跟踪内容保持原样且不作为暂存校验输入；TS/Python 纯类型声明按语法排除泛化赋值误报（TS 仅掩蔽实际类型段，跟踪嵌套括号并忽略字符串/注释内括号，类型段结束后继续扫描同行余语句）；带值配置/注解赋值、模板与高置信规则仍检查。

## 独立复核与必需项绑定

- 验证与独立复核证据必须绑定 `base_sha` 与 `head_sha` 的**完整 40 位 SHA**、复核角色、范围、时间与证据；不得只写短 SHA 或“最新提交”。
- **换头失效**：head 发生任何变化（追加/重写提交、rebase、合并他人分支等）后，旧复核/验证结论失效，必须重新复核并重跑受影响检查。
- **主线前移**重验：`origin/main` 前移后，必须核对新基线、同步变更并重跑相关必需检查与复核，不得用旧基线证据直接合并。
- **未配置不得空集通过**：必需检查、必需审查或保护规则未配置/无法读取时，不得把空集合视为满足条件（不得空集通过）；记录 `NOT CONFIGURED` / `NOT VERIFIED` 并阻塞合并或请 Owner 配置。

## 环境注意事项

- Python 只在 `backend/` 的 uv 环境运行：先打印 `sys.executable` 确认位于 `backend/.venv`；不得用全局 Python、Conda base 或独立 pytest/Ruff/mypy 判定结果。显式确认当前目录。
- Windows 受限沙盒若出现 Ruff `3221225794` / `0xC0000142`、`_ctypes` DLL 初始化或 uv 缓存权限错误：按工具流程申请非沙盒重跑原命令并记录方式；不要重建 venv 或断言依赖缺失。
- 统一门禁在 `backend/.artifacts/` 按次创建并清理 pytest 临时目录，保留该机制；不要把 `.artifacts/` 提交进仓库。
- 模板/Skills 中的 YAML frontmatter 与 Issue 表单需保持可解析；`tests/harness/governance` 是这些模板与自然语言规则的静态回归入口。

## 记录格式

PR 与回传中给出：

- 基线：`base_sha`/`head_sha`（完整 40 位 SHA）、`origin/main` SHA、工作树角色/分支；
- 表格：`| 命令 | 结果（PASS/FAIL/NOT RUN） | 证据/备注 |`，并区分静态检查与端到端证据；
- 未运行项及原因（例如真实模型、真实 Web Provider、缺少 Docker/PostgreSQL、浏览器未测）；
- 若复用先前已通过的检查，注明是哪次运行、绑定的 `base_sha`/`head_sha` 及其为何未受影响（换头后失效）。
