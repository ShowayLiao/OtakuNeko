## 摘要

<!-- 这个 PR 改了什么、为什么。关联分阶段任务请使用 Refs；仅确有关闭关系才用 Closes。 -->

## 关联

- Refs #11

## 变更范围

- 主要变更：
- 涉及目录/模块：
- 是否涉及 Contract / ADR / 数据库迁移（如涉及请说明）：

## 验证证据

| 命令 | 结果（PASS/FAIL/NOT RUN） | 说明 |
| --- | --- | --- |
|  |  |  |

- 基线：`origin/main` @ `<完整 SHA>`；工作树/分支：`<路径>` / `<分支>`；当前 HEAD：`<完整 SHA>`
- 未运行项及原因：

## 风险与审批

- [ ] **普通任务**：验收标准已满足，必需检查通过，可自动合并
- [ ] **高风险**：已取得 Owner 明确确认（附确认位置/引用）；未确认前保持 Draft 且不合并
- [ ] 仅准备候选/文档，不涉及正式发布
- [ ] 本 PR 不包含 tag、GitHub Release、发布上传、部署或远端设置修改（如需执行须 Owner 单独授权）
- 风险说明与回滚/兼容方式：

## 检查清单

- [ ] 已阅读 `AGENTS.md`、相关 Contract/ADR 与 `.agents/skills/engineering-workflow`
- [ ] 提交按逻辑拆分为原子提交，提交信息清晰
- [ ] 已完成敏感信息检查：无密钥/API Key/Token/Cookie/密码/私钥、无 `.env*`、无真实用户数据或数据库、无生成物/大文件
- [ ] 模板 / Skills / 自然语言流程变更已运行 `cd backend && uv run --locked python -m pytest tests/harness/governance -q`
- [ ] 只修改自己的任务工作树；未切换或清理其他工作树，未改动 #8，未触碰真实数据
- [ ] 验证结果如实记录（含 `NOT RUN` 与原因）
