# OtakuNeko Harness 真实 LLM 前端自动化评测与离线 Judge

本目录提供一套 **有头浏览器（Playwright Headed）自动运行 + 实时日志 + 遇错即停（Fail-fast）+ 离线 LLM Judge 打包** 的端到端评测工具。

你可以先在本地启动 OtakuNeko、登录独立测试账号并配置真实 LLM，然后一键启动本工具自动跑完数据集：

- 实时看到真实 OtakuNeko 前端界面（对话流、GenUI 交互卡片、设置卡片、审批弹窗）。
- 默认自动登录等待（确认 `/api/v2/me === 200` 后才发消息）、默认轮间冷却 `-TurnDelayMs 2500` 降低 `429` 限流、默认自动处理提问卡（选第 1 项）和常规审批（点“允许本次操作”）；仅 `reject`/`forbid` 用例（如 60/77/89/97/98/99）会自动拒绝以验证安全边界。
- 终端、`run.log` 与 `summary.md` 实时记录每轮与累计的 **Token 用量（含缓存命中率）** 和 **体验额度消耗（¥）**。
- 终端与 `<runDir>/run.log` 同步输出日志，同时记录 `<runDir>/events.jsonl` 与 `<runDir>/state.json`。
- 遇到前端未捕获异常、`console.error`、API/SSE 错误（>= 400）、聊天错误卡片、Run 非成功终态、超时或工具调用报错时 **立即停机**，保留浏览器现场并打包已采集证据。
- 运行结束或停机后，自动生成 **离线 LLM Judge 评测包**（`judge/JUDGE_PROMPT.md`、`judge/eval-bundle.md`、`judge/eval-bundle.json`、`judge/chunks/judge-G*.md`），可直接交给 GPT 或 Gemini 自动打分汇总。

## 目录结构

- `dataset.json`：结构化 100 条自然语言测试提示词（含 `70a`–`70e` 扩展、`80a`–`80c` 跨会话记忆、`99a`–`99e` 安全边界、`100` 长上下文协议及 `101` 综合压力测试）。
- `rubric.json`：10 维度（共 100 分）评分表、统一判定枚举与严重缺陷定义。
- `run-live-eval.ps1` / `run-live-eval.cmd`：Windows 启动入口。
- `runs/<run_id>/`：每次运行输出目录（建议加入 `.gitignore`，已默认被 `benchmarks/*/runs/` 忽略）：
  - `run.log`：完整终端日志
  - `events.jsonl`：结构化网络与轮次事件
  - `state.json`：断点续跑状态快照（每完成一条用例即落盘）
  - `summary.md`：运行摘要与续跑命令
  - `screenshots/`：GenUI / 设置卡片 / 报错截图
  - `traces/`：每轮完整脱敏的 Harness Run Inspector Trace（`<case_id>-turn<n>-<run_id>.inspector.json`，含原始 `inspector/export` 与尽力抓取的 `tool_arguments` / `tool_result` payload）
  - `judge/`：离线 LLM Judge 评测包（直接包含精炼的 `调用路径 Execution Trajectory`、因果关系、模型调用/压缩指标与工具入参/结果摘要）

## 运行前准备

1. 启动 OtakuNeko 本地服务（例如 `start_all.bat`），确认前端地址可访问（默认 `https://localhost:3000`）。
2. **使用独立测试账号**，避免测试期间的收藏、进度、排班与记忆操作影响正常个人数据。
3. 确认前端依赖已安装：`cd frontend; pnpm install --frozen-lockfile`。
4. 首次运行时，有头浏览器会打开；若尚未登录或未选择真实模型，脚本会暂停并提示你在浏览器中完成登录和模型选择，就绪后自动继续（登录态会保存在 `runs/.browser-profile/`）。

## 启动方式

### 方式一：双击交互菜单（推荐）

双击运行 `benchmarks\harness-live-v1\run-live-eval.cmd`，按提示选择：

1. 快速验收篇（`01`–`20`，单会话连续对话）
2. 全量数据集（`01`–`100`，默认跳过需要同步账号的 `96`）
3. 综合压力测试（`101`）
4. 指定分组或编号范围
5. 从上次中断/报错处续跑
6. 重新打包离线 LLM Judge 文件
7. 查看分组与用例列表

### 方式二：PowerShell 命令行

```powershell
# 查看分组和用例数量
.\benchmarks\harness-live-v1\run-live-eval.ps1 -List

# 先做 dry-run（不启动浏览器、不调用模型）
.\benchmarks\harness-live-v1\run-live-eval.ps1 -Group quick -DryRun

# 跑快速验收篇 01-20
.\benchmarks\harness-live-v1\run-live-eval.ps1 -Group quick

# 跑指定地址和权限模式
.\benchmarks\harness-live-v1\run-live-eval.ps1 -BaseUrl https://localhost:3000 -Group G01,G02 -PermissionMode manual

# 跑指定编号范围（例如 41 到 60）
.\benchmarks\harness-live-v1\run-live-eval.ps1 -From 41 -To 60

# 仅在专用测试账号与数据源下开启用例 96（Bangumi 收藏同步）
.\benchmarks\harness-live-v1\run-live-eval.ps1 -Cases 96 -IncludeSync

# 遇错停机修完问题后续跑
.\benchmarks\harness-live-v1\run-live-eval.ps1 -Resume <run_id>

# 不开浏览器，从已有运行目录重新生成 Judge 包
.\benchmarks\harness-live-v1\run-live-eval.ps1 -PackRunId <run_id>
```

## 遇错即停（Fail-fast）说明

默认开启以下停机规则：

- `pageerror`：前端未捕获 JS 异常
- `console_error`：浏览器 `console.error`
- `http_error`：`/api/**` 返回 HTTP >= 400（不含可选只读探针如 Inspector/业务只读端点未启用时的 403/404/410/503）
- `chat_error_notice`：聊天界面出现错误卡片或“回复失败”
- `run_terminal_error`：Run 终态为 `failed` / `timed_out` / `cancelled` / `waiting_reconciliation`
- `timeout`：单轮超过 `-TurnTimeoutSec`（默认 180 秒）
- `tool_error`：Inspector 记录到工具调用失败（可通过 `-AllowToolErrors` 仅记录不停机）

停机后会：
1. 截取当前完整页面保存至 `screenshots/<case_id>-turn<n>-error.png`。
2. 立即更新 `state.json`、`summary.md` 并打包 `judge/`。
3. 在有头终端模式下保持浏览器窗口打开，方便你直接打开 DevTools 查看现场，按回车后关闭浏览器。
4. 打印可直接复制的 `-Resume <run_id>` 续跑命令。

## 如何用 GPT / Gemini 做离线 LLM Judge

运行结束后打开 `benchmarks\harness-live-v1\runs\<run_id>\judge\`：

- **适合上传文件（长上下文推荐）**：把 `JUDGE_PROMPT.md` 和 `eval-bundle.md`（或 `eval-bundle.json`）一起上传给 GPT / Gemini，直接让它执行评测。
- **适合网页分段粘贴（防超长截断）**：逐个粘贴 `chunks\judge-G01.md`、`chunks\judge-G02.md`……每个切片都已自带评分说明与本组通过标准。

所有导出的日志、网络事件和 Judge 证据包均已自动脱敏（隐藏 `Authorization`、`Cookie`、`X-Model-Credential`、`api_key`、`secret`、`token`、`sk-...` 等敏感信息），但仍请勿提交 `runs/` 目录。
