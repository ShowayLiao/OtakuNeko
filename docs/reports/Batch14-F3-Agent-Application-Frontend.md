# Batch14 F3 — Agent Application API 与前端聊天

**状态：F3 定向验收 PASS；Batch14 整体验收仍未完成。** 本次完成 F3 的隔离 Fake Model/Tool 浏览器联调和定向检查。Batch14 F5 统一门禁及全量迁移验收没有执行。

## 范围与规范

本次仅执行 [frontend-worktree-migration.md](../superpowers/plans/2026-11-16-frontend-worktree-migration.md) 的 F3（第 55–61 行），不进入 F4/F5。实施前核对：

- `ARCHITECTURE.md`
- `CONTRACTS.md`
- `docs/adr/ADR-0001.md`
- `docs/migration/MIGRATION.md`
- `docs/superpowers/plans/2026-10-28-harness-rebuild-batch01-16.md`
- `docs/superpowers/plans/2026-11-16-frontend-worktree-migration.md`（F3）
- `docs/compatibility/frontend-protocol.md`
- `frontend/AGENTS.md`

用户确认迁移前且无法追溯创建时间的 Session 可以返回 `created_at: null`。未读取或修改旧 worktree、旧数据库、真实用户数据；未调用收费模型或生产写接口；未提交 commit。

## 实现内容

- 实现受业务 Cookie 身份保护的 Agent Session 列表、分页 Transcript、异步 Run 接纳/状态、cancel、approval、resume 与安全 SSE。SQLite 持久化新 Session 创建时间；旧 Session 返回 `null`。
- Transcript 的 user entry 暴露其持久 Admission 对应的 `client_request_id`；缺少 Admission 的历史记录返回 `null`。未知 POST 结果只按本次请求 ID 唯一匹配 Transcript，匹配成功后查询该 Run；缺少/重复匹配或状态查询失败时保留本地消息并显示未知状态，不重发 POST。
- 前端以服务端 Session/Transcript/Run 状态为准，加入 GET-only SSE 重连、durable sequence 去重/缺口补拉、身份切换隔离和旧 Run watcher 清理；移除旧 `/api/v1/chat` 请求入口与相关 history fetcher，隐藏无服务端契约的 rename/delete 操作。
- Playwright 通过真实 ASGI Agent API、隔离 SQLite、Fake Model/Tool 和合成登录验证聊天、重连、刷新恢复、cancel 与 approval/resume。生产 `create_app` 默认仍不注入 Agent SessionService，writes/capabilities 保持关闭；E2E 显式注入测试服务与合成 capability。

## 验证记录

Python 命令在 `backend/` 执行，并使用其 uv 锁定环境。此前已确认 `uv run --locked python` 使用 `backend/.venv/Scripts/python.exe`。前端命令在 `frontend/` 执行。pnpm 在默认沙盒下遇到 `EPERM lstat <USER_DOCUMENTS_DIR>`；按工具授权流程重跑后取得下列退出码。

| 命令/检查 | 退出码 | 结果 |
| --- | ---: | --- |
| `uv sync --locked` | 0 | PASS；锁定依赖同步完成。 |
| `uv run --locked python -c "import sys; print(sys.executable)"` | 0 | PASS；输出 `backend/.venv/Scripts/python.exe`。 |
| `uv run --locked python -m pytest -p no:cacheprovider --basetemp .artifacts/agent-api-client-request-verified tests/backend/integration/test_http_agent_api.py tests/harness/contracts/test_frontend_protocol_v1_fixtures.py tests/harness/security/test_frontend_protocol_v1_security_vectors.py -q` | 0 | PASS；14 passed。 |
| `uv run --locked python -m ruff check src/harness_application/sessions/service.py src/otakuneko_backend/agent_http_api.py tests/backend/integration/test_http_agent_api.py tests/harness/contracts/test_frontend_protocol_v1_fixtures.py` | 0 | PASS。 |
| `uv run --locked python -m mypy src` | 1 | FAIL；4 个既有错误位于 F3 未修改的业务账户同步与 Personal retrieval 文件。 |
| `uv run --locked python scripts/check.py --batch Batch14` | — | NOT RUN；本次只执行 F3，Batch14 F5 统一门禁留待整批验收。 |
| `pnpm.cmd exec vitest run src/services/agent/client.test.ts src/services/agent/sse.test.ts src/components/chat/index.test.tsx src/components/chat/ChatInput.test.tsx src/components/chat/SessionPanel.test.tsx src/components/chat/MessageList.test.tsx` | 0 | PASS；6 files / 46 tests。 |
| `pnpm.cmd exec vitest run src/components/chat/index.test.tsx` | 0 | PASS；21 tests，包含最终 unknown-outcome 文案回归。 |
| `pnpm.cmd exec tsc --noEmit` | 0 | PASS。 |
| `pnpm.cmd exec eslint src/services/agent/client.ts src/components/chat/index.tsx src/components/chat/index.test.tsx` | 0 | PASS。 |
| `pnpm.cmd exec playwright test e2e/f1-ui.mock.spec.ts e2e/agent.fake.spec.ts` | 0 | PASS；27 tests：24 项 desktop/tablet/mobile Mock 与 3 项 Fake ASGI 浏览器流程。 |
| `git diff --check -- frontend` | 0 | PASS；无 whitespace error，Git 提示部分 LF 文件下次会转为 CRLF。 |

此前全量 Vitest 执行结果为 22 files 通过、2 项失败（136/138 tests）：`DataSettings.test.tsx` 期待当前页面未提供的“导入数据”按钮；`services/v2/business.test.ts` 期待不带 `?limit=100` 的 merge-preview 路径。两处不在本次 F3 修改范围；F3 定向测试均通过。

## Review、边界与后续

前端规格复核与质量复核均 PASS。生产默认 Agent service/capability 仍关闭；启用生产 Run 写入前需在 Batch14/F5 完成可信 Runtime/SessionService 组合、门禁和统一验收。全量 mypy 的 4 个非 F3 错误、全量 Vitest 的 2 个非 F3 失败也仍需各自归属工作包处理。

Batch14 F5（统一门禁、SQLite/PostgreSQL 全迁移浏览器验收与切换判定）未执行，因此本报告只判定 F3，不代表 Batch14 或后续批次完成。工作区另有并行 Personal P3/Core P5 改动；本次未修改这些文件。

## F3 定向 Review 修复（2026-11-19）

修复 Review 提出的五项问题：SSE 每轮重新解析浏览器身份并拒绝不符合 Event 合同的事件；审批使用按钮显示的 approval ID/version，状态变化时不误批新请求；批准和拒绝均在仍等待同一审批时发送 resume；watcher 等待期间释放操作锁；安全 canary 注入合法合成工具结果，并分别检查 SSE 与 Trace 投影不泄露。

| 命令/检查 | 退出码 | 结果 |
| --- | ---: | --- |
| `uv run --locked python -c "import sys; print(sys.executable)"` | 0 | PASS；输出 `backend/.venv/Scripts/python.exe`。 |
| `uv run --locked python -m pytest -p no:cacheprovider --basetemp .artifacts/git-review-http-api-final-20261119 tests/backend/integration/test_http_agent_api.py -q` | 0 | PASS；10 passed。 |
| `uv run --locked python -m ruff check src/otakuneko_backend/agent_http_api.py tests/backend/integration/test_http_agent_api.py` | 0 | PASS。 |
| `pnpm.cmd exec vitest run src/components/chat/index.test.tsx` | 0 | PASS；24 tests。 |
| `pnpm.cmd exec playwright test --project=fake-backend --reporter=line --output=.runtime/frontend-qa/git-review-fake-final-20261119 e2e/agent.fake.spec.ts` | 0 | PASS；3 Fake ASGI 流程。 |
| `pnpm.cmd exec tsc --noEmit` | 0 | PASS。 |
| `pnpm.cmd exec eslint src/components/chat/index.tsx src/components/chat/index.test.tsx e2e/agent.fake.spec.ts` | 0 | PASS。 |
| `git diff --check -- frontend/src/components/chat/index.tsx` | 0 | PASS；无 whitespace error；Git 提示 `index.tsx` 下次触碰时会从 LF 转为 CRLF。 |

完整 Batch14/F5 门禁仍未执行；本节仅记录 F3 Review 修复与定向回归，不改变整批验收状态。
