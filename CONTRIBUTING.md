# 贡献指南

本指南适用于人类贡献者与自动化代理。仓库级架构、安全与工作区规则见 [AGENTS.md](AGENTS.md)；按需流程位于 `.agents/skills/`。

## 先读

- [AGENTS.md](AGENTS.md)：架构安全约束、风险授权、验证与旧工作区规则。
- 基线与规范：`ARCHITECTURE.md`、`CONTRACTS.md`、`docs/adr/ADR-0001.md`、`docs/migration/MIGRATION.md`。
- 按需技能：
  - `$engineering-workflow`：每个任务的风险分级、分支/工作树、提交、Draft PR、CI/审查与合并权限；
  - `$verification`：按变更范围选择检查并记录 PASS/FAIL/NOT RUN；
  - `$release`：版本、候选包、升级与回滚（目标 `v2.0.0-beta.1`，Windows 优先兼顾 Compose）；
  - `$frontend-qa`（高风险前端）、`$model-router-luna`（委派边界）、`$ticktick-project-system`（TickTick，仅在授权写入任务中）。
- 修改前端同时遵循 [frontend/AGENTS.md](frontend/AGENTS.md)。

当前目标版本为 **`v2.0.0-beta.1`**：Windows 优先，同时兼容 `compose.local.yml`。CI 或本地自动构建并保存不含秘密/真实数据的候选产物（artifacts/wheel/报告）不属于对外发布；**对外发布（正式发布：tag、GitHub Release、向外部上传/发布候选包或镜像、部署、修改远端设置）须 Owner 单独授权且按每次对外发布单次确认**，不随常规合并自动发生。

## 工作模式与授权边界

授权边界：只读任务仅读取、不写文件、不改变状态；实施授权限定批次与范围，不得越权扩大；破坏性动作执行前另批单独授权；旧工作树仅读已提交引用，未提交内容须单独只读许可；旧数据默认禁读；禁止新规则自授权。

批次约束：每批执行功能、契约（合同）、安全测试及架构依赖审查，记录实际命令、退出码与 PASS/FAIL/NOT RUN，只以 docs/reports/ 判断完成状态；仅执行指定批次，不自动进入下一 Batch；Batch11–13 先读 docs/migration/backend-work-package-rules.md 的业务门禁补充。

## 开发环境

- Windows 优先：仓库根运行 `start_all.bat check` 检查环境，`start_all.bat local` 启动裸机模式，`start_all.bat docker` 使用 `compose.local.yml` 启动 Docker Compose。仓库跟踪的 `.env.example`/`.env.local.example` 是可审查的无密钥占位模板；真实环境文件与 TLS 证书、数据目录由启动器/本机生成并被 Git 忽略，不读取、不复制、不提交其内容。
- 后端 Python（仅在 `backend/` 的 uv 环境验证）：

```powershell
cd backend
uv sync --locked
uv run --locked python -c "import sys; print(sys.executable)"  # 必须在 backend/.venv
uv run --locked python scripts/check.py --batch CCO-R1.2
```

- 业务后端/数据库改动另跑业务门禁（环境具备 PostgreSQL 时）：

```powershell
cd backend
uv run --locked python scripts/check_backend.py --work-package Batch11-B --require-postgres
```

- 前端（`frontend/`，Node 24.12.0 / pnpm 10.15.1 与 CI 对齐）：

```powershell
cd frontend
pnpm install --frozen-lockfile
pnpm lint
pnpm typecheck
pnpm test
pnpm build
```

- Run Inspector：在 `run-inspector/` 运行 `pnpm build`、`pnpm typecheck`、`pnpm test`；Inspector 离线浏览器测试见 `$verification`。
- 测试默认离线并使用合成数据/Fake/MockTransport；不要调用收费模型、真实 Provider/Web、生产数据库或真实用户数据（未经 Owner 授权时记为 `NOT RUN`）。

## 分支与工作树

- 仅在获得明确实施授权且属于授权批次/范围时，才可从已核实的 `origin/main` 创建独立任务分支与工作树，例如：

```powershell
git worktree add <path> -b <area>/<slug> origin/main
```

- 分支名使用 `<area>/<slug>`（`<slug>` 可含 Issue 编号；获准**免 Issue** 的轻量任务可用无编号 slug，例如 `docs/typo`，不强制创建无意义 Issue）。
- **只读任务不得建树/分支或写入**，只读取并报告。

- **禁止切换、重置、清理或删除其他已有工作树**（主工作树、既有重构工作树、其他并行任务工作树）。每个任务只在自己的工作树写入。
- 参考旧代码优先用 `git show <ref>:<path>` / `git grep`；旧工作树、旧数据库与历史快照只读，不读取秘密、不导入、不修改、不删除。
- 每个 PR 聚焦一个议题，不混入无关重构或顺手清理。

## 提交

- 使用逻辑原子提交：每个提交解决一个独立问题，消息格式 `<type>(<scope>): <summary>`（`feat`/`fix`/`docs`/`test`/`chore`/`refactor`/`ci`/`revert`；摘要须为中文，Conventional Commits 中文），正文说明动机、影响范围与验证结果；分阶段任务使用 `Refs #<issue>`。
- 最小可验证修改单独原子提交；相关提交组先按对应范围检查验证，验证后成组推送，不把未验证或失败中间状态当作完成证据；同目标追加原 PR（不另开新 PR，不重写共享历史或强推）。
- 提交前逐项检查 `git diff --cached`，确保不含：
  - 真实环境文件内容、API Key/Token/密码/私钥/证书私钥、Cookie、凭据文件；
  - 真实用户数据、真实数据库/SQLite、未脱敏日志或截图；
  - `.artifacts/`、`.local/`、构建产物/缓存、大体积二进制或临时文件。
- 可审查的无密钥模板（`.env.example`、`.env.local.example`）允许提交评审，但只能使用占位值，不含真实密钥。
- 轻量提交前检查入口：显式运行 `scripts/check_commit.py`（例如 `cd backend && uv run --locked python ../scripts/check_commit.py --scope <path> --message "docs(governance): 中文摘要"`；`--scope` 必填、可重复；`--message-file` 供手动 commit-msg 文件校验）。**不自动安装钩子**，不修改 `.git/hooks` 或 `core.hooksPath`；需要钩子时由贡献者手动配置。
- 入口只读暂存区：校验任务分支与基线、显式暂存范围（`--scope` 必填，**显式范围不可缺省**，缺省拒绝；`--no-renames` 下**重命名**同时检查源和目标路径，**删除**按作用域校验）、保护已有修改（不暂存/重置/清理未暂存或未跟踪改动；不主动比较未暂存业务内容（不执行工作区 git diff 内容比较），未暂存/未跟踪仅提示并保持原样）、Conventional Commits 中文、敏感信息与大文件检测；不输出秘密（仅路径/行号/规则名，内容已隐去；被禁止的真实环境文件不读取内容）。
- 路径与大小检查前仅生成不读取内容的**暂存元数据清单**摘要（不读取被拒内容，不使用全量 `--binary` diff），Git 读取失败时**失败时闭锁**；入口输出按模块验证建议与阶段 SHA 恢复说明（`base_sha`/`head_sha`/暂存元数据清单 SHA256；仅撤回暂存用 `git restore --staged` 保留工作区，回退已提交阶段优先 `git revert` 不改写共享历史）。入口补充约束：基线固定本地 `refs/remotes/origin/main`（离线边界：不查询远端，禁止降级 main、同名 tag 或 HEAD 伪造）；`--scope` 必填且 `*` 不跨目录、递归显式 `**`；`--message`/`--message-file` 必须提供（无消息不得完整 PASS），消息文件仅可信普通文件、拒绝链接及环境文件；路径与大小检查前仅生成不读取内容的元数据清单摘要（失败时闭锁）；拒绝冲突、gitlink、未知状态及有损路径，仅明确 D 可无新 blob；模板同样查赋值（含 SERVICE_API_KEY），仅精确占位值放行；独立固定本地 refs/remotes/origin/main 并末检，显式全限定 ref/完整 SHA 基线仍需通过固定主线祖先检查（旧祖先如旧 SHA/旧远端不得掩盖落后于固定主线；缺失或中途漂移均拒绝）；不主动比较未暂存业务内容（不执行工作区 git diff 内容比较），仅校验暂存清单并准确提示未暂存/未跟踪内容保持原样且不作为暂存校验输入；TS/Python 纯类型声明按语法排除泛化赋值误报（TS 仅掩蔽实际类型段，跟踪嵌套括号并忽略字符串/注释内括号，类型段结束后继续扫描同行余语句）；带值配置/注解赋值、模板与高置信规则仍检查。
- 若误提交秘密：停止扩散并通知 Owner；未经授权不重写共享历史或强推。

## Issue 与 PR

- 新缺陷、功能诉求或工程任务使用 `.github/ISSUE_TEMPLATE/` 中的 Issue 表单（Bug 报告 / 功能诉求 / 工程任务）；不要在 Issue 中粘贴敏感信息。
- PR 使用 `.github/PULL_REQUEST_TEMPLATE.md`。默认先开 **Draft PR**，写清摘要、关联 Issue（`Refs #<issue>`，仅确有关闭关系才用 `Closes`）、变更范围、验证命令与结果、风险分级与审批状态、回滚/兼容说明。
- PR 按可独立验收与回滚的交付单元拆分：相关文档可合批；独立缺陷、权限安全、迁移、紧急修复各自单列；CI 去重单独 PR，不混入文档/功能 PR；不夹带无关重构或未验证中间态。上述规范仅明确低风险场景适用普通规则；混合任务按最高风险保留 Draft 与 Owner 审批，拒绝降级。
- 独立复核记录必须绑定 `base_sha` 与 `head_sha` 的**完整 40 位 SHA**、复核角色、范围与证据；**换头失效**（head 变化须重新复核并重跑受影响检查）；**主线前移**须核对新基线并重验；必需检查/审查/保护规则未配置时记 `NOT CONFIGURED` / `NOT VERIFIED`，不得按空集通过。
- 模板、Skills、自然语言规则与场景表由以下测试回归（同时随 `scripts/check.py` 的 `pytest tests/harness` 执行）：

```powershell
cd backend
uv run --locked python -m pytest tests/harness/governance -q
```

- 注意：上述模板/场景测试属于**静态**文档与结构一致性检查，不等同于实际**端到端**流程验证；静态规则/表格校验不构成对自然语言语义的完全证明；端到端证据来自实际运行的命令、CI 执行与授权范围内的流程记录。
- 推送后跟进远端 CI（`gh pr checks <pr>`）与审查意见，修复到满足合并条件；具体门禁映射见 `$verification`。

## 风险分级与合并权限

| 类别 | 典型变更 | 合并 / 发布权限 |
| --- | --- | --- |
| **普通任务** | 文档、模板、测试、局部 UI/缺陷、不跨公共契约且不改变 Agent 权限/门禁/发布入口的小改动 | 无需审批；验收标准满足且必需检查通过后可自动合并 |
| **高风险任务** | 认证/授权/信任边界/委派；密钥/凭据/加密；持久化/迁移/数据模型；Runtime 状态/并发/恢复/幂等/审批；公共 API/Contract/ADR；删除或不可逆操作；依赖/工具链/CI 权限变更；破坏性动作；**削弱或绕过门禁/测试**；**修改 Agent 权限/指令/委派边界与授权规则本身**；**修改发布入口（release/publish/tag/部署脚本或 workflow）** | 合并前必须取得 **Owner 明确确认**；未确认前保持 Draft PR 并准备证据；禁止新规则自授权 |
| **对外发布（正式发布）** | tag、GitHub Release、向外部上传/发布候选包或镜像、部署、修改远端设置、真实数据/模型/Web 调用 | 必须由 **Owner 单独授权**（按每次对外发布单次确认）；CI 自动构建并保存无秘密候选产物不属于对外发布，可按授权自动执行 |

不确定时按最高风险处理并向协调者/Owner 确认。具体自然语言场景见 `.agents/skills/engineering-workflow/references/scenarios.md`。

## 独立复核与合并有效性

- 独立复核必须绑定 `base_sha` 与 `head_sha` 的**完整 40 位 SHA**、复核角色、范围、时间与证据；不得只写短 SHA。
- **换头失效**：head 发生任何变化后旧复核/验证结论失效，必须重新复核并重跑受影响检查。
- **主线前移**重验：`origin/main` 前移后必须核对新基线、同步变更并重跑相关必需检查与复核，不得用旧基线证据直接合并。
- **未配置不得空集通过**：必需检查、必需审查或保护规则未配置/无法读取时，记录 `NOT CONFIGURED` / `NOT VERIFIED` 并阻塞合并，不得按空集通过。
- 合并前确认 `base_sha`/`head_sha` 与复核记录一致、全部阻塞审查已解决、风险对应授权有效。

## 发布与升级

- 目标版本 `v2.0.0-beta.1`，Windows 优先兼顾 Compose；候选包构建、Windows/Compose 冒烟、升级前备份、迁移只向前与恢复验证见 `$release`。
- **自动候选产物与对外发布分离**：CI/本地可自动构建并保存无秘密、无真实数据的候选产物（artifacts/wheel/报告）；**对外发布**仅在 Owner 单独授权（每次对外发布单次确认）范围内执行。修改发布入口（release/publish/tag/部署脚本或 workflow）属于高风险，须先取得 Owner 确认。
- 业务迁移位于 `backend/migrations/{sqlite,postgresql}`，由 `schema_migrations` 做版本连续性与 sha256 校验且**无 down migration**；回滚依赖备份恢复与部署回退，升级前务必保留备份。真实旧数据迁移仅按 `docs/runbooks/legacy-import.md` 与 Owner 单独授权执行。
- 正式发布（tag/GitHub Release/发布物/部署/远端设置）只在 Owner 当次明确授权范围内执行；当前不提供未授权的自动对外发布流程。

## 安全与数据

- 区分可审查的无密钥模板（`.env.example`、`.env.local.example`，仅占位值）与真实环境文件（本机实际 `.env`/`.env.local` 等配置，不读取、不复制、不提交）。
- 默认使用合成数据、Fake 与 MockTransport；不读取、不复制、不提交秘密或真实数据。
- 发现敏感信息或真实数据泄露风险时立即停止并向 Owner 上报，不在公开 Issue/PR 中扩散内容。
