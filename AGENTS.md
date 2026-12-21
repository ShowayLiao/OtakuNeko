# OtakuNeko 仓库代理指令

本文件是所有编程代理的仓库级入口。架构与安全语义以 `ARCHITECTURE.md`、`CONTRACTS.md`、`docs/adr/ADR-0001.md` 与 `docs/migration/MIGRATION.md` 为准；完成状态与真实验证证据以 `docs/reports/` 为准。旧 OtakuNeko 代码、旧工作树与 PR #8（`feature-harness`）仅供行为参考，不是新架构权威；不得复制旧 `harness/` 或用旧分支覆盖当前主线。

## 按需技能（`.agents/skills/`）

- 每个任务先按 `$engineering-workflow` 做风险分类；仅在获得明确实施授权且属于授权批次/范围时，才可建工作树/分支、提交、推送、开 Draft PR 并决定合并权限；只读任务不得建树/分支或写入。
- 选择与执行检查用 `$verification`；版本、候选包、升级与回滚用 `$release`（目标 `v2.0.0-beta.1`）。
- 修改 `frontend/` 遵循 `frontend/AGENTS.md`；高风险前端改动叠加 `$frontend-qa`。
- 委派边界用 `$model-router-luna`（不得递归委派，协调者保留验收责任）。
- TickTick 项目/周复盘仅在明确授权时用 `$ticktick-project-system`。

## 执行成本与续接

按 `$engineering-workflow` 分别判定任务规模（L0–L3）与风险。默认单负责人执行，优先读取相关差异，复用仍有效的证据。遇到审批阻塞时按该技能的回传格式记录恢复条件，完成独立工作后停止，等待明确答复。不得用任务规模减免授权、独立复核或必需检查。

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

## 工作模式与授权边界

授权边界：只读任务仅读取、不写文件、不改变状态；实施授权限定批次与范围，不得越权扩大；破坏性动作执行前另批单独授权；旧工作树仅读已提交引用，未提交内容须单独只读许可；旧数据默认禁读；禁止新规则自授权。

## 风险分级与授权

- **普通任务**（文档、模板、测试、局部 UI/缺陷、不跨契约且不改变 Agent 权限/门禁/发布入口的小改动）：可自主开发、提交、推送并开 Draft PR，无需审批；验收标准满足且必需检查通过后可自动合并。
- **高风险任务**（认证/授权/信任边界/委派、密钥与凭据、持久化/迁移/数据模型、Runtime 状态与并发/恢复/幂等/审批、公共 API/Contract/ADR、删除或不可逆操作、依赖/工具链/CI 权限变更、**破坏性动作**、**削弱或绕过门禁/测试**、**修改 Agent 权限/指令/委派边界与授权规则本身**、**修改发布入口（release/publish/tag/部署脚本或 workflow）**）：可开发并准备 Draft PR 与证据，但**合并前必须取得 Owner 明确确认**。
- **对外发布（正式发布）**（tag、GitHub Release、向外部上传/发布候选包或镜像、部署、改远端仓库设置、真实数据/模型/Web 调用）：必须由 Owner **单独授权**（每次对外发布单次确认），不随常规合并自动发生；目标版本 `v2.0.0-beta.1`，Windows 优先并保持 Compose（`compose.local.yml`）可用。
- **自动候选产物**：CI 或本地按授权自动构建并保存不含秘密/真实数据的候选产物（工作流 artifacts、wheel、报告、构建输出）不属于对外发布，可按任务范围自动执行；产物不得包含秘密或真实数据。
- **禁止新规则自授权**：修改 AGENTS/CLAUDE/Skills 或流程中的 Agent 权限、授权规则、合并/发布入口的变更本身属于高风险，必须由 Owner 最终确认；新规则不得追溯或即刻授权其自身变更自动合并，也不得由代理自行判定生效。
- 不确定时按最高风险处理；范围、验收或已确认语义不清时暂停并向协调者/Owner 回报。

## 批次执行与验收（恢复原要求）

- 每批执行功能、契约（合同）、安全测试及架构依赖审查，记录实际命令、退出码与 PASS/FAIL/NOT RUN，只以 `docs/reports/` 判断完成状态，不凭计划或历史环境故障断言结果。
- 仅执行指定批次，不自动进入下一 Batch；未经任务明确授权不提交 commit 或执行破坏性清理。报告修改文件、验收结果、已知风险与下一批次建议；若原仓库不可读，明确说未参考其源码；B00–B02 无须访问旧仓库。
- Batch11–13 先读 `docs/migration/backend-work-package-rules.md` 中的 ADR、业务边界、数据及门禁补充；Batch14 直接迁移前端到新 API，不建立长期旧 API 适配器。

## 验证与数据保护

- Python 验证仅在 `backend/` 的 uv 环境执行：`uv sync --locked`，再 `uv run --locked python ...`；先确认 `sys.executable` 位于 `backend/.venv`，不得用全局 Python、Conda 或独立 pytest/Ruff/mypy 判定结果。
- 统一门禁：`uv run --locked python scripts/check.py --batch <批次>`；业务门禁：`uv run --locked python scripts/check_backend.py --work-package <包> --require-postgres`（涉及业务/PostgreSQL 时）。前端在 `frontend/` 用 `pnpm` 跑 lint、typecheck、test、build；离线 E2E 与治理检查见 `$verification`。
- 以真实命令、退出码和输出记录 PASS/FAIL/NOT RUN；环境阻塞如实记录，不造 PASS。默认离线与合成数据；未经授权不调用收费模型、真实 Provider/Web、生产库或真实用户数据。
- **静态检查与端到端区分**：`tests/harness/governance` 等对模板、Skills 与自然语言场景的检查属于静态一致性检查，只证明文本/结构一致，不等于实际端到端流程；静态规则/表格校验不构成对自然语言语义的完全证明；端到端证据来自实际运行的命令输出、CI 运行与授权范围内的流程记录；未运行项记 `NOT RUN`。
- 保留 `backend/.artifacts/` 按次创建/清理临时目录的机制；**区分可审查的无密钥模板**（`.env.example`、`.env.local.example`，只含占位值、随仓库评审）**与真实环境文件**（本地实际使用的 `.env`/`.env.local` 等配置，仅本机存在，不读取、不复制、不提交）。不提交 `.artifacts/`、密钥/Token/Cookie/私钥、数据库、真实数据、生成物或大文件。
- 提交前使用轻量提交检查入口 `scripts/check_commit.py`（不自动安装钩子；只读暂存区；必须显式 `--scope`，**显式范围不可缺省**；`--no-renames` 下**重命名**检查源和目标、**删除**按作用域校验；路径和大小检查前仅生成不读取内容的**暂存元数据清单**摘要，Git 读取失败时**失败时闭锁**）：校验任务分支与基线、显式暂存范围、保护已有修改、Conventional Commits 中文、敏感信息与大文件（不输出秘密；不读取真实环境文件内容），并输出按模块验证建议与阶段 SHA 恢复说明；获准**免 Issue** 的轻量任务可用无编号分支，不强制创建无意义 Issue。入口补充约束：基线固定本地 `refs/remotes/origin/main`（离线边界：不查询远端，禁止降级 main、同名 tag 或 HEAD 伪造）；`--scope` 必填且 `*` 不跨目录、递归显式 `**`；`--message`/`--message-file` 必须提供（无消息不得完整 PASS），消息文件仅可信普通文件、拒绝链接及环境文件；路径与大小检查前仅生成不读取内容的元数据清单摘要（失败时闭锁）；拒绝冲突、gitlink、未知状态及有损路径，仅明确 D 可无新 blob；模板同样查赋值（含 SERVICE_API_KEY），仅精确占位值放行；独立固定本地 refs/remotes/origin/main 并末检，显式全限定 ref/完整 SHA 基线仍需通过固定主线祖先检查（旧祖先如旧 SHA/旧远端不得掩盖落后于固定主线；缺失或中途漂移均拒绝）；不主动比较未暂存业务内容（不执行工作区 git diff 内容比较），仅校验暂存清单并准确提示未暂存/未跟踪内容保持原样且不作为暂存校验输入；TS/Python 纯类型声明按语法排除泛化赋值误报（TS 仅掩蔽实际类型段，跟踪嵌套括号并忽略字符串/注释内括号，类型段结束后继续扫描同行余语句）；带值配置/注解赋值、模板与高置信规则仍检查。

## 独立复核与合并有效性

- 独立复核记录必须绑定 `base_sha` 与 `head_sha` 的**完整 40 位 SHA**、复核角色、范围、时间与证据；不得只写短 SHA、“最新提交”或模糊引用。
- **换头失效**：被复核分支的 HEAD 发生任何变化（追加提交、重写提交、rebase、合并他人分支等）后，既有复核与验证结论失效，必须重新复核并重跑受影响检查，不能沿用旧结论。
- **主线前移**重验：`origin/main` 前移后，必须核对新基线、同步/整合变更并重跑相关必需检查与复核；不得用旧基线证据直接合并。
- **未配置不得空集通过**：必需检查、必需审查或保护规则未配置/无法读取时，不得把空集合视为满足条件（不得空集通过）；必须记录 `NOT CONFIGURED` / `NOT VERIFIED` 并阻塞合并或请 Owner 配置。
- 合并前核对：验收标准、必需检查结果、全部阻塞审查、对应风险 Owner 确认/发布授权，以及 `base_sha`/`head_sha` 仍与独立复核记录一致。

## 旧实现参考、工作区与执行原则

- 先 `git worktree list --porcelain` 与 `git status --short` 确认角色/分支；只在自己的任务工作树写入，**禁止切换、重置、清理或删除其他已有工作树**（含主工作树、既有重构工作树与其他并行任务工作树）。
- 旧工作树仅读已提交引用（优先 `git show <ref>:<path>` / `git grep <ref>`）；未提交内容须单独只读许可后才能读取；旧工作树、旧数据库与历史快照只读，不导入、不修改、不删除。旧数据默认禁读；真实旧数据仅经 Owner 指定、核实来源并授权后按 `docs/migration/backend-work-package-rules.md` 的一次性只读 importer 规则处理。
- YAGNI、KISS、最小改动，不做无关重构；不为无证据的理论风险加 fallback 或抽象；不得削弱认证、授权、安全边界或数据完整性。
- 多阶段任务先简短规划再连续实施，最后统一 Review、只修真实阻塞问题并定向回归；提交按逻辑原子拆分，提交前检查敏感信息；报告写明修改文件、验证证据、已知风险与 NOT RUN 项。
- 提交与 PR 拆分：最小可验证修改单独原子提交；相关提交组先按 `$verification` 验证，验证后成组推送，不把未验证或失败中间状态当作完成证据；同目标追加原 PR（不另开新 PR，不重写共享历史或强推）。PR 按可独立验收与回滚的交付单元拆分：相关文档可合批；独立缺陷、权限安全、迁移、紧急修复各自单列；CI 去重单独 PR，不混入文档/功能 PR。上述规范仅明确低风险场景适用普通规则；混合任务按最高风险保留 Draft 与 Owner 审批，拒绝降级。
