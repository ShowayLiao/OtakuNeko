# 体验模型限流与上游 404 排查

分支 `fix/trial-404`。本地基线与 HEAD 均为 `aa9a6c493748de9e7a8d1dfb88c336dd42337eb4`，以下证据覆盖未提交差异。

## 复现与修复

- 修复前，启用限流的合成账号在 6 次能力查询后第一次模型检查即收到 429。能力查询现在独立限流，每账号每 60 秒 6 次。聊天、重试和连接检查共用的原限额、并发保护、授权和计费不变。超过能力查询上限时，已有前端降级逻辑仍可能暂时关闭互动卡片。
- 连接测试通过 ModelTarget 补全 `/chat/completions`，聊天网关直接向原始地址 POST。使用仅在完整路径接受请求的模拟服务，修复前基础地址可通过探测，流式聊天却返回 `provider_http_404`。网关现在复用 `normalize_model_endpoint`，保留路径前缀且不重复拼接。自定义基础路径也遵循相同规则。模型选择与额度结算不变。
- 模拟上游仍返回 404 时，网关仅请求一次，保留安全码 `provider_http_404`。Run 状态原先降级成 `run_failed`，现在映射到已有的 `model_not_available`。
- 前端保留 429 的重试秒数，显示模型或接口不可用的处理建议。浏览器用例验证模拟限流后仍有草稿且仅提交一次。

## 离线验证

| 目录与命令 | 退出码与结果 |
| --- | --- |
| backend · `uv sync --locked` 和 `uv run --locked python -c "import sys; print(sys.executable)"` | 0 PASS，独立工作树 backend/.venv |
| backend · `uv run --locked python -m pytest tests/backend/integration/test_cloud_trial_http.py tests/backend/unit/test_agent_status_budget_projection.py -k "separate_bounded or provider_404" -q --tb=short` | 修复前 1 FAIL，共 2 项，修复后包含在下行 |
| backend · `uv run --locked python -m pytest tests/backend/integration/test_cloud_trial_http.py tests/backend/unit/test_agent_status_budget_projection.py tests/backend/unit/test_cloud_rfc03_04_completions.py tests/backend/unit/test_cloud_foundations.py tests/harness/integration/test_cloud_run_lease_http.py -q --tb=short` | 0 PASS，42 项 |
| backend · `uv run --locked python -m pytest tests/backend/architecture tests/harness/architecture -q --tb=short` | 0 PASS，16 项 |
| backend · `uv run --locked python -m pytest tests/backend/unit/test_cloud_rfc03_04_completions.py -k same_chat_endpoint -q --tb=short` | 修复前 1 FAIL，官方基础地址两例在探测后聊天失败。另两例自定义路径的预期按 ModelTarget 契约更正后纳入下行 |
| backend · `uv run --locked python -m pytest tests/backend/integration/test_cloud_trial_http.py tests/backend/unit/test_agent_status_budget_projection.py tests/backend/unit/test_cloud_rfc03_04_completions.py tests/backend/unit/test_cloud_foundations.py tests/harness/integration/test_cloud_run_lease_http.py tests/backend/contracts/test_trial_service.py tests/backend/unit/test_trial_invite.py tests/backend/architecture tests/harness/architecture -q --tb=short` | 0 PASS，107 项，含上述用例与架构检查 |
| backend · `uv run --locked python -m pytest tests/harness/governance -q --tb=short` | 默认临时路径过长退出 1，使用 `--basetemp` 指定 .artifacts 下独立短目录重跑，0 PASS，215 项静态治理回归 |
| backend · `uv run --locked python -m ruff check` 和 `uv run --locked python -m ruff format --check`，两者均追加下方路径 | 0 PASS |
| backend · `uv run --locked python -m mypy src` | 0 PASS，385 个源文件 |
| backend · `uv run --locked python scripts/check_backend.py --work-package Batch12-server --require-postgres` | 1 FAIL，缺少测试 PostgreSQL DSN，数据库验证 NOT RUN |
| frontend · `pnpm install --frozen-lockfile`、`pnpm lint`、`pnpm typecheck`、`pnpm build` | 均为 0 PASS，lint 有 9 条警告，构建有多锁文件提示 |
| frontend · `pnpm exec vitest run src/services/agent/client.test.ts src/components/chat/index.test.tsx src/components/chat/MessageList.test.tsx src/lib/runFailure.test.ts src/services/v2/http.test.ts --reporter=dot` | 0 PASS，151 项 |
| frontend · `pnpm test --reporter=dot --maxWorkers=4` | 0 PASS，1542 项 |
| frontend · `pnpm exec playwright test --config=offline.config.ts --project=fake-backend --reporter=line agent.fake.spec.ts -g "throttled chat"` | 0 PASS，1 项，使用 Git for Windows OpenSSL 和本机合成后端。模拟服务另报全局事件不可用，该功能未覆盖 |
| frontend · `pnpm exec eslint e2e/agent.fake.spec.ts` 和 `pnpm typecheck` | 0 PASS，补测浏览器用例后复核，已有 1 条未使用变量警告 |

Ruff 参数为 `src/otakuneko_backend/agent_http_api.py tests/backend/integration/test_cloud_trial_http.py tests/backend/unit/test_agent_status_budget_projection.py tests/backend/unit/test_cloud_rfc03_04_completions.py src/otakuneko_backend/trial_model.py`。因沙盒缓存访问受限，依赖安装和 pnpm 使用获批的外部执行环境，后端检查使用工作树内的 uv 缓存。浏览器测试首次因系统 OpenSSL 无法生成证书退出 1，指定 Git OpenSSL 后发现首次使用提示拦截发送，改用已有的回访合成账号设置后通过。

真实模型、外部服务端到端测试和发布均为 NOT RUN。若需撤回，可恢复原有网关地址处理、限流分组与错误提示，无数据迁移。
