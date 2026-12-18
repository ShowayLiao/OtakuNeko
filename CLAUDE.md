# OtakuNeko — Claude Code 仓库指令

工程任务遵循仓库 [AGENTS.md](AGENTS.md) 的架构、安全、验证与工作区约束，并按需读取 `.agents/skills/`：

- `$engineering-workflow`：风险分级、独立工作树/分支、逻辑原子提交、Draft PR、CI/审查与合并权限。普通任务无需审批，验收标准满足且必需检查通过后可自动合并；高风险（含破坏性动作、削弱/绕过门禁或测试、修改 Agent 权限/指令/委派边界与授权规则、修改发布入口等）合并前须 Owner 明确确认；对外发布须 Owner 单独授权（每次对外发布单次确认）；**禁止新规则自授权**。
- `$verification`：按变更范围选择门禁并记录 PASS/FAIL/NOT RUN 证据；静态模板/场景检查不等同于实际端到端，静态规则校验不构成对自然语言语义的完全证明。
- `$release`：版本、候选包、升级与回滚（目标 `v2.0.0-beta.1`，Windows 优先兼顾 Compose）；自动构建并保存无秘密候选产物不属于对外发布。
- 修改前端遵循 [frontend/AGENTS.md](frontend/AGENTS.md)；高风险前端检查使用 `$frontend-qa`；TickTick 操作仅在授权任务中使用 `$ticktick-project-system`。

授权边界：只读任务仅读取、不写文件、不改变状态；实施授权限定批次与范围，不得越权扩大；破坏性动作执行前另批单独授权；旧工作树仅读已提交引用，未提交内容须单独只读许可；旧数据默认禁读；禁止新规则自授权。

批次约束：每批执行功能、契约（合同）、安全测试及架构依赖审查，记录实际命令、退出码与 PASS/FAIL/NOT RUN，只以 docs/reports/ 判断完成状态；仅执行指定批次，不自动进入下一 Batch；Batch11–13 先读 docs/migration/backend-work-package-rules.md 的业务门禁补充。

使用当前环境实际可用的工具、技能和权限。建工作树/分支仅在获得明确实施授权且属于授权批次/范围时进行；只读任务不得建树/分支或写入。`.env.example`/`.env.local.example` 是可审查的无密钥模板，真实环境文件不读取、不提交。独立复核须绑定 `base_sha`/`head_sha` 完整 40 位 SHA；换头失效、主线前移须重验；必需项未配置或无法读取时记录 `NOT CONFIGURED` / `NOT VERIFIED`，不得空集通过。只写自己的任务工作树；禁止切换或清理其他工作树，禁止读取秘密或真实用户数据。未经明确授权不提交、推送、对外发布、改远端设置或执行破坏性清理。

提交前显式运行轻量入口 `scripts/check_commit.py`（不自动安装钩子；只读暂存区；校验任务分支与基线、显式暂存范围、保护已有修改、Conventional Commits 中文、敏感信息与大文件，不输出秘密，并输出按模块验证与阶段 SHA 恢复说明）。
