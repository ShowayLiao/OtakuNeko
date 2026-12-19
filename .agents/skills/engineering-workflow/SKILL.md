---
name: engineering-workflow
description: "Use for every repository task to classify risk, choose an isolated branch and worktree, make logical atomic commits, open Draft PRs, follow CI and review, and decide merge or owner-confirmation authority."
---

# 工程工作流（按需）

本技能适用于本仓库的每一个任务，包括文档、治理和发布准备。开始前先读 `AGENTS.md` 及其指向的架构/Contract 基线。

授权边界：只读任务仅读取、不写文件、不改变状态；实施授权限定批次与范围，不得越权扩大；破坏性动作执行前另批单独授权；旧工作树仅读已提交引用，未提交内容须单独只读许可；旧数据默认禁读；禁止新规则自授权。

批次约束：每批执行功能、契约（合同）、安全测试及架构依赖审查，记录实际命令、退出码与 PASS/FAIL/NOT RUN，只以 docs/reports/ 判断完成状态；仅执行指定批次，不自动进入下一 Batch；Batch11–13 先读 docs/migration/backend-work-package-rules.md 的业务门禁补充。

## 1. 开始前检查

1. 阅读 `AGENTS.md`、相关 Contract/ADR 与适用计划；确认任务目的与验收标准。
2. 运行 `git worktree list --porcelain`、`git status --short` 与 `git rev-parse origin/main`，确认当前工作树归属和基线。只在自己的任务工作树写入；**禁止切换、重置、清理或删除其他已有工作树**。
3. 仅在获得明确实施授权且属于授权批次/范围时，才可从已核实的 `origin/main` 创建独立分支/工作树，例如：
   `git worktree add <path> -b <area>/<slug> origin/main`（`<slug>` 可含 Issue 编号；获准**免 Issue** 的轻量任务可用无编号 slug，例如 `docs/typo`，不强制创建无意义 Issue）；**只读任务不得建树/分支或写入**。
4. 不覆盖已有改动；**区分可审查的无密钥模板**（`.env.example`、`.env.local.example`，仅占位值）与**真实环境文件**（本机实际 `.env`/`.env.local` 等配置，不读取、不复制、不提交）；不读取密钥、Cookie、数据库或真实用户数据；需要参考旧代码时优先 `git show <ref>:<path>` / `git grep`。

## 2. 风险分级与权限

| 类别 | 典型变更 | 允许动作 | 合并/发布权限 |
| --- | --- | --- | --- |
| **普通任务** | 文档、模板、测试、局部 UI/缺陷、不跨公共契约且不改变 Agent 权限/门禁/发布入口的小改动 | 开发、逻辑原子提交、推送、开 Draft PR、按 `$verification` 验证 | 无需审批；验收标准满足且必需检查通过后可自动合并 |
| **高风险任务** | 认证/授权/信任边界/委派；密钥/凭据/加密；持久化/迁移/数据模型；Runtime 状态/并发/恢复/幂等/审批；公共 API/Contract/ADR；删除或不可逆操作；破坏性动作；依赖/工具链/CI 权限变更；**削弱/绕过门禁或测试**；**修改 Agent 权限/指令/委派边界与授权规则本身**；**修改发布入口（release/publish/tag/部署脚本或 workflow）** | 可开发、开 Draft PR、准备完整证据 | **合并前必须取得 Owner 明确确认**；未确认前保持 Draft，不合并；**禁止新规则自授权** |
| **对外发布（正式发布）** | tag、GitHub Release、向外部上传/发布候选包或镜像、部署、修改远端仓库设置、真实数据/模型/Web 调用 | 仅按 Owner 授权准备与执行 | **必须由 Owner 单独授权**（每次对外发布单次确认），不随常规合并自动发生 |

- 同时命中多类时按最高风险处理；不确定时按高风险并停止向协调者/Owner 确认。
- **禁止新规则自授权**：修改授权规则、合并权限或发布入口的变更本身属于高风险，必须由 Owner 最终确认；新规则不得追溯或即刻授权其自身变更自动合并，也不得由代理自行判定生效。
- 需求冲突、验收不可验证、必须扩大范围或改变已确认语义时停止并回报；不要自行重新设计架构、公共 API、schema 或安全边界。
- **自动候选产物**：CI 或本地按授权自动构建并保存不含秘密/真实数据的候选产物（CI artifacts、wheel、报告）不属于对外发布，可按授权自动执行；产物不得包含秘密或真实数据。
- 合并只允许由完成任务者执行且只合并自己的任务分支；不得修改远端保护规则/设置。
- 正式发布目标版本 `v2.0.0-beta.1`：Windows 优先，同时保持 `compose.local.yml`（Compose）可用；对外发布另走 `$release` 的授权流程。

## 3. 原子提交与敏感信息检查

- 每个提交只解决一个逻辑问题，不夹带无关重构；消息使用 `<type>(<scope>): <summary>`（`feat`、`fix`、`docs`、`test`、`chore`、`refactor`、`ci`、`revert`），摘要须为中文（Conventional Commits 中文；可用 `--message`/`--message-file` 校验），正文写动机、影响范围与验证结果，分阶段任务使用 `Refs #<issue>`。
- 提交前逐项审阅 `git diff --cached`，并检查：
  - 无真实环境文件内容、API Key/Token/密码/私钥/证书私钥、Cookie、凭据文件；
  - 无真实用户数据、真实数据库/SQLite、真实账号截图或未脱敏日志；
  - 无 `.artifacts/`、`.local/`、构建产物、缓存、大体积二进制或临时脚本；
  - 仅允许可审查的无密钥模板（`.env.example`、`.env.local.example`）使用占位值，不得含真实密钥。
- 若已误提交秘密：停止扩散并上报 Owner；未经授权不重写共享历史或强推。
- 不同逻辑改动拆分为多个提交；每个提交都应可独立理解与回滚。
- 最小可验证修改单独原子提交；相关提交组先按 `$verification` 验证，验证后成组推送，不把未验证或失败中间状态当作完成证据；同目标追加原 PR（不另开新 PR，不重写共享历史或强推）。

### 轻量提交前检查入口（不自动安装钩子）

- 提交前显式运行 `scripts/check_commit.py`（在 `backend/` 使用 uv 环境：`cd backend && uv run --locked python ../scripts/check_commit.py --scope <path> --message "docs(governance): 中文摘要"`；`--scope` 必填、可重复，也可用 `--message-file` 手动传入 commit-msg 文件）。入口**不自动安装钩子**，不修改 `.git/hooks` 或 `core.hooksPath`；是否手动接入钩子由贡献者自行决定。
- 只读暂存区：校验任务分支与基线（禁止 main/detached；分支须为 `<area>/<slug>`，`<slug>` 可含 Issue 编号，获准**免 Issue** 的轻量任务可用无编号 slug，不强制创建无意义 Issue；基线未落后）；要求**显式暂存**范围（必须显式提供 `--scope`，**显式范围不可缺省**放行；`--no-renames` 下**重命名**同时检查源和目标路径，**删除**也按作用域校验）；**保护已有修改**（不执行 `git add -A`/reset/checkout，不包含未暂存或未跟踪内容，未暂存业务内容不主动比较（不执行工作区 git diff 内容比较）、未跟踪仅路径提示，只给准确提示并保持原样）。
- 提交信息校验：Conventional Commits 中文（允许 `revert`；摘要须含中文，非法标题拒绝）。
- 敏感信息与大文件：路径与大小检查前仅生成不读取内容的**暂存元数据清单**摘要（不读取被拒内容，不使用全量 `--binary` diff），Git 读取失败时**失败时闭锁**；仅在路径和大小检查通过后读取暂存内容，真实环境/凭据/数据库文件与超过默认 1 MiB 的**大文件**会被拒绝；**不输出秘密**（发现仅显示路径、行号与规则名，内容已隐去；被禁止的真实环境文件不读取内容）。
- 通过或失败时输出**按模块验证**建议与**阶段 SHA 恢复**说明（`base_sha`、`head_sha`、暂存元数据清单 SHA256；仅撤回暂存用 `git restore --staged` 且保留工作区修改，回退已提交阶段优先 `git revert` 且不改写共享历史）。
- 入口补充约束：基线固定本地 `refs/remotes/origin/main`（离线边界：不查询远端，禁止降级 main、同名 tag 或 HEAD 伪造）；`--scope` 必填且 `*` 不跨目录、递归显式 `**`；`--message`/`--message-file` 必须提供（无消息不得完整 PASS），消息文件仅可信普通文件、拒绝链接及环境文件；路径与大小检查前仅生成不读取内容的元数据清单摘要（失败时闭锁）；拒绝冲突、gitlink、未知状态及有损路径，仅明确 D 可无新 blob；模板同样查赋值（含 SERVICE_API_KEY），仅精确占位值放行；独立固定本地 refs/remotes/origin/main 并末检，显式全限定 ref/完整 SHA 基线仍需通过固定主线祖先检查（旧祖先如旧 SHA/旧远端不得掩盖落后于固定主线；缺失或中途漂移均拒绝）；不主动比较未暂存业务内容（不执行工作区 git diff 内容比较），仅校验暂存清单并准确提示未暂存/未跟踪内容保持原样且不作为暂存校验输入；TS/Python 纯类型声明按语法排除泛化赋值误报（TS 仅掩蔽实际类型段，跟踪嵌套括号并忽略字符串/注释内括号，类型段结束后继续扫描同行余语句）；带值配置/注解赋值、模板与高置信规则仍检查。

## 4. Draft PR、CI、独立复核与审查

- PR 按可独立验收与回滚的交付单元拆分：相关文档可合批；独立缺陷、权限安全、迁移、紧急修复各自单列；CI 去重单独 PR，不混入文档/功能 PR；不夹带无关重构或未验证中间态。上述规范仅明确低风险场景适用普通规则；混合任务按最高风险保留 Draft 与 Owner 审批，拒绝降级。

1. 推送任务分支后先开 **Draft PR**，使用 `.github/PULL_REQUEST_TEMPLATE.md`；在正文写明摘要、关联（`Refs #<issue>`，仅确有关闭关系才用 `Closes`）、变更范围、验证证据、风险与审批状态、回滚/兼容说明。
2. 按 `$verification` 执行本地检查并在 PR 中如实记录命令与 PASS/FAIL/NOT RUN；不要把未运行或失败项写成通过。
3. 推送后跟进远端 CI（`gh pr checks <pr>`）与审查意见，修复失败并复验，直到可合并。
4. **独立复核绑定**：复核记录必须写明 `base_sha` 与 `head_sha` 的**完整 40 位 SHA**、复核角色、范围、时间与证据；不得只写短 SHA、“最新提交”或模糊引用。
   - **换头失效**：head 发生任何变化（追加/重写提交、rebase、合并他人分支等）后，旧复核与验证结论失效，必须重新复核并重跑受影响检查，不能沿用旧结论。
   - **主线前移**重验：`origin/main` 前移后，必须核对新基线、同步/整合变更并重跑相关必需检查与复核，不得用旧基线证据直接合并。
   - **未配置不得空集通过**：必需检查、必需审查或保护规则未配置/无法读取时，记录 `NOT CONFIGURED` / `NOT VERIFIED` 并阻塞合并或请 Owner 配置，不得把空集合视为满足条件（不得空集通过）。
   - **静态与端到端区分**：`tests/harness/governance` 与 `references/scenarios.md` 是静态一致性检查，不替代实际端到端流程；静态规则/表格校验不构成对自然语言语义的完全证明；端到端证据以真实命令输出、CI 运行与授权流程记录为准。
5. 合并前确认：
   - 验收标准满足；
   - 必需检查通过且无未解决阻塞审查；必需项已配置（未配置按上条处理）；
   - 普通任务符合自动合并条件；高风险任务已有 Owner 明确确认；对外发布动作另有 Owner 单独授权（单次确认）；
   - `base_sha`/`head_sha` 与独立复核记录一致，且 head 未变化、`origin/main` 未前移（或已重验）；
   - 未改变不属于本任务范围的文件或其他工作树状态。
6. 合并后如需清理，只移除自己的任务工作树（`git worktree remove <自己的 path>`）和自己创建的临时分支；**不得触碰其他工作树、分支或数据**。

## 5. 场景判定示例

具体自然语言场景及判定见 [场景判定示例](references/scenarios.md)；模板变更时同步维护并运行：

```powershell
cd backend
uv run --locked python -m pytest tests/harness/governance -q
```

注意：场景表与上述测试是静态文档/结构一致性检查，不代表实际端到端流程已经执行；实际端到端以真实 CI、命令输出与授权流程记录为证据。

## 6. 回传格式

完成或阻塞时向协调者回传：

- status：`completed` / `blocked` / `failed`；
- 工作树角色/分支、完整 HEAD SHA、PR 链接；
- 修改文件清单与逻辑提交；
- 实际执行的验证命令、结果（含静态检查与端到端证据区分、NOT RUN 项与原因）；
- 风险分类、是否需要 Owner 确认、未解决问题或需决策事项。
