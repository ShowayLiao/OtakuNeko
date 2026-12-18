---
name: verification
description: "Use when selecting and running repository checks for a change and recording PASS, FAIL or NOT RUN evidence."
---

# 验证（按需）

## 原则

- 先看改动范围，再选择最少但充分的检查；高风险改动在关键节点定向验证，不省略权限、迁移、数据完整性、恢复与并发检查。
- 以真实命令、退出码和输出为证据；明确区分 `PASS`、`FAIL`、`NOT RUN`，没有输出支持不得记通过。环境阻塞时如实记录。
- 默认离线与合成数据；不调用收费模型、真实 Provider/Web、生产数据库、真实用户数据。真实模型/外部服务调用未经 Owner 授权一律 `NOT RUN`。
- 已通过且未受本次改动影响的检查可以复用；改动后重新运行受影响部分。最终在 PR 里给出原始命令与结果表。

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
- 远端 CI（`.github/workflows`）：`frontend-quality`（前端 lint/typecheck/test/build、离线 Playwright、Inspector）、`business-offline`（PostgreSQL 16 + `Batch11-B --require-postgres`）、`harness-offline`（`CCO-R1.2` 累计门禁 + C5 context quality）。推送/PR 触发；用 `gh pr checks <pr>` 查看状态。CI 通过不能替代针对本次改动的本地定向证据。

## 环境注意事项

- Python 只在 `backend/` 的 uv 环境运行：先打印 `sys.executable` 确认位于 `backend/.venv`；不得用全局 Python、Conda base 或独立 pytest/Ruff/mypy 判定结果。显式确认当前目录。
- Windows 受限沙盒若出现 Ruff `3221225794` / `0xC0000142`、`_ctypes` DLL 初始化或 uv 缓存权限错误：按工具流程申请非沙盒重跑原命令并记录方式；不要重建 venv 或断言依赖缺失。
- 统一门禁在 `backend/.artifacts/` 按次创建并清理 pytest 临时目录，保留该机制；不要把 `.artifacts/` 提交进仓库。
- 模板/Skills 中的 YAML frontmatter 与 Issue 表单需保持可解析；`tests/harness/governance` 是这些自然语言流程与模板的回归入口。

## 记录格式

PR 与回传中给出：

- 基线：`origin/main` 的完整 SHA、当前工作树/分支与 HEAD SHA；
- 表格：`| 命令 | 结果（PASS/FAIL/NOT RUN） | 证据/备注 |`；
- 未运行项及原因（例如真实模型、真实 Web Provider、缺少 Docker/PostgreSQL、浏览器未测）；
- 若复用先前已通过的检查，注明是哪次运行及其为何未受影响。
