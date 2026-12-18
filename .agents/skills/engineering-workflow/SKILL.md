---
name: engineering-workflow
description: "Use for every repository task to classify risk, choose an isolated branch and worktree, make logical atomic commits, open Draft PRs, follow CI and review, and decide merge or owner-confirmation authority."
---

# 工程工作流（按需）

本技能适用于本仓库的每一个任务，包括文档、治理和发布准备。开始前先读 `AGENTS.md` 及其指向的架构/Contract 基线。

## 1. 开始前检查

1. 阅读 `AGENTS.md`、相关 Contract/ADR 与适用计划；确认任务目的与验收标准。
2. 运行 `git worktree list --porcelain`、`git status --short` 与 `git rev-parse origin/main`，确认当前工作树归属和基线。只在自己的任务工作树写入；**禁止切换、重置、清理或删除其他已有工作树**。
3. 从已核实的 `origin/main` 创建独立分支/工作树，例如：
   `git worktree add <path> -b <area>/<issue>-<slug> origin/main`
4. 不覆盖已有改动，不读取或复制 `.env*`、密钥、Cookie、数据库、真实用户数据；需要参考旧代码时优先 `git show <ref>:<path>` / `git grep`。

## 2. 风险分级与权限

| 类别 | 典型变更 | 允许动作 | 合并/发布权限 |
| --- | --- | --- | --- |
| **普通任务** | 文档、模板、Skills、测试、局部 UI/缺陷、不跨公共契约的小重构 | 开发、逻辑原子提交、推送、开 Draft PR、按 `$verification` 验证 | 验收标准满足且必需检查通过后可自动合并 |
| **高风险任务** | 认证/授权/信任边界/委派；密钥/凭据/加密；持久化/迁移/数据模型；Runtime 状态/并发/恢复/幂等/审批；公共 API/Contract/ADR；删除或不可逆操作；依赖/工具链/CI 权限变更 | 可开发、开 Draft PR、准备完整证据 | **合并前必须取得 Owner 明确确认**；未确认前保持 Draft，不合并 |
| **正式发布** | tag、GitHub Release、发布/上传候选包或镜像、部署、修改远端仓库设置、真实数据/模型/Web 调用 | 仅按授权准备与验证候选 | **必须由 Owner 单独授权**，不随常规合并自动发生 |

- 同时命中多类时按最高风险处理；不确定时按高风险并停止向协调者/Owner 确认。
- 需求冲突、验收不可验证、必须扩大范围或改变已确认语义时停止并回报；不要自行重新设计架构、公共 API、schema 或安全边界。
- 合并只允许由完成任务者执行且只合并自己的任务分支；不得修改远端保护规则/设置。
- 正式发布目标版本 `v2.0.0-beta.1`：Windows 优先，同时保持 `compose.local.yml`（Compose）可用；正式发布另走 `$release` 的授权流程。

## 3. 原子提交与敏感信息检查

- 每个提交只解决一个逻辑问题，不夹带无关重构；消息使用 `<type>(<scope>): <summary>`（`feat`、`fix`、`docs`、`test`、`chore`、`refactor`、`ci`），正文写动机、影响范围与验证结果，分阶段任务使用 `Refs #<issue>`。
- 提交前逐项审阅 `git diff --cached`，并检查：
  - 无 `.env*`、API Key/Token/密码/私钥/证书私钥、Cookie、凭据文件；
  - 无真实用户数据、真实数据库/SQLite、真实账号截图或未脱敏日志；
  - 无 `.artifacts/`、`.local/`、构建产物、缓存、大体积二进制或临时脚本。
- 若已误提交秘密：停止扩散并上报 Owner；未经授权不重写共享历史或强推。
- 不同逻辑改动拆分为多个提交；每个提交都应可独立理解与回滚。

## 4. Draft PR、CI 与审查

1. 推送任务分支后先开 **Draft PR**，使用 `.github/PULL_REQUEST_TEMPLATE.md`；在正文写明摘要、关联（`Refs #<issue>`，仅确有关闭关系才用 `Closes`）、变更范围、验证证据、风险与审批状态、回滚/兼容说明。
2. 按 `$verification` 执行本地检查并在 PR 中如实记录命令与 PASS/FAIL/NOT RUN；不要把未运行或失败项写成通过。
3. 推送后跟进远端 CI（`gh pr checks <pr>`）与审查意见，修复失败并复验，直到可合并。
4. 合并前确认：
   - 验收标准满足；
   - 必需检查通过且无未解决阻塞审查；
   - 普通任务符合自动合并条件；高风险任务已有 Owner 明确确认；发布动作另有单独授权；
   - 未改变不属于本任务范围的文件或其他工作树状态。
5. 合并后如需清理，只移除自己的任务工作树（`git worktree remove <自己的 path>`）和自己创建的临时分支；**不得触碰其他工作树、分支或数据**。

## 5. 场景判定示例

具体自然语言场景及判定见 [场景判定示例](references/scenarios.md)；模板变更时同步维护并运行：

```powershell
cd backend
uv run --locked python -m pytest tests/harness/governance -q
```

## 6. 回传格式

完成或阻塞时向协调者回传：

- status：`completed` / `blocked` / `failed`；
- 工作树路径、分支、完整 HEAD SHA、PR 链接；
- 修改文件清单与逻辑提交；
- 实际执行的验证命令、结果（含 NOT RUN 项与原因）；
- 风险分类、是否需要 Owner 确认、未解决问题或需决策事项。
