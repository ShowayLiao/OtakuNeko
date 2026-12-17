# Batch14 F2 — 前端认证与业务 API 迁移

**状态：PARTIAL；本机代理、认证与幂等实现已完成定向检查，但 Docker Compose/浏览器及 PostgreSQL 联调未完成，统一 Batch14 门禁也没有对应配置。**

## 范围与规范

本次按用户确认仅实现本机单用户登录，不接入远端 IdP/OAuth。实施 F2 前核对并阅读以下基线：

- `ARCHITECTURE.md`
- `CONTRACTS.md`
- `docs/adr/ADR-0001.md`
- `docs/migration/MIGRATION.md`
- `docs/superpowers/plans/2026-10-28-harness-rebuild-batch01-16.md`
- `docs/superpowers/plans/2026-11-16-frontend-worktree-migration.md`（F2，第 47–53 行）
- `frontend/AGENTS.md`
- `docs/adr/ADR-0008-identity-authentication-and-delegation.md`
- `docs/compatibility/frontend-protocol.md`
- `docs/compatibility/service-contracts.md`
- `docs/superpowers/specs/2026-11-18-f2-local-compose-trust-and-idempotency.md`
- `docs/superpowers/plans/2026-11-18-f2-local-compose-trust-and-idempotency.md`

不读取或修改旧 worktree、旧数据库或真实账户数据；没有导入旧快照。F3 聊天 API、F4 Personal/AskUser、远端身份认证不属于本次实现。

## 实现内容

- 增加同源 `/api/v2` 代理及 Next 自定义 Node 入口，校验本地请求来源，保留 Cookie、原始 Host/Origin 和响应 `Set-Cookie`；拒绝远端 Auth session 路径。
- 增加 v2 HTTP 与业务服务，迁移本机 setup/login/logout、`/me`、搜索、Library、Progress、Plan、Calendar、Activity、Settings 和 Bangumi 数据快照/合并调用；移除旧 auth、collection、search 服务及旧 collections API route。
- 更新登录、身份、搜索、媒体详情、进度、日程、外观和数据设置 UI。Bangumi 数据凭据与 OtakuNeko 本机登录凭据分开处理。
- 增加集合详情竞态、筛选、外观未知结果重试及 API 代理测试；列表/详情切换丢弃迟到响应，外观重试复用原幂等键。
- 运行时 `/api/v1` 只剩 `fetcher.ts` 的 chat/history 请求，留待 F3；README 中的 `/api/v1` 命中是历史说明。

主要变更位于 `frontend/src/services/v2/`、`frontend/src/lib/apiProxy*`、`frontend/src/app/api/[...path]/route.ts`、`frontend/server.mjs`、`frontend/src/app/collections/page.tsx`、`frontend/src/features/Settings/` 及其相关前端组件。旧 `frontend/src/services/auth.ts`、`collections.ts`、`search.ts` 和 `frontend/src/app/api/collections/route.ts` 已删除。

## 验证记录

Python/backend 命令未运行：本次仅修改前端，没有改动 Python 源码。以下前端命令均在 `frontend/` 执行，并打印了实际目录。Node/pnpm 在默认沙盒下无法对 `<USER_DOCUMENTS_DIR>` 做 `lstat`（EPERM），按工具授权流程在非沙盒权限下重跑。

| 命令 | 退出码 | 结果 |
| --- | ---: | --- |
| `corepack pnpm@10.15.1 exec next typegen` | 0 | PASS，Next 路由类型生成成功 |
| `corepack pnpm@10.15.1 exec tsc --noEmit` | 0 | PASS |
| `corepack pnpm@10.15.1 exec vitest run src/app/collections/page.test.tsx src/lib/apiProxy.test.ts src/lib/apiProxy.integration.test.ts src/services/v2/auth.test.ts src/services/v2/business.test.ts src/services/v2/progressInput.test.ts src/services/v2/mergeChoices.test.ts src/components/header/identityPresentation.test.ts src/features/Settings/AppearanceSettings.test.tsx` | 0 | PASS，9 个文件、44 个测试 |
| `corepack pnpm@10.15.1 exec eslint src/app/collections/page.tsx src/app/collections/page.test.tsx src/features/Settings/AppearanceSettings.tsx src/features/Settings/AppearanceSettings.test.tsx` | 0 | PASS |
| `git diff --check -- frontend` | 0 | PASS；Git 提示部分文件 LF 将转为 CRLF，无 whitespace error |
| `rg -n --fixed-strings /api/v1 frontend/src` | 0 | PASS；运行时仅 F3 chat/history，另有两处 README 历史说明 |
| `corepack pnpm@10.15.1 test:e2e` | 1 | FAIL（浏览器断言未开始）；Next webServer 未能获取 `frontend/.next/dev/lock`。未删除锁文件或终止未知进程 |
| 前端 production build | — | NOT RUN；现有 Next dev lock 未能获取，避免覆盖可能正在使用的 `.next` 目录 |
| SQLite/PostgreSQL 隔离后端浏览器联调、Cookie/Origin/Host/CSRF 与身份隔离验收 | — | NOT RUN |
| Docker image build / Compose 登录联调 | — | NOT RUN |

## Review 结论与未完成项

独立代码审查未发现 Critical，发现以下阻塞完整验收的 Important：

1. **当前 Docker Compose 拓扑不能完成本机 setup/login。** 前端容器看到的浏览器连接来源可能是 Docker bridge 地址，前端本地来源门禁会拒绝；即使放行，后端看到的也是前端容器地址，仍会被后端 loopback 检查拒绝。宿主机直接运行前后端的 loopback 拓扑可能不受此问题影响，但尚未实测。修复需要定义受信代理如何证明原始本机客户端，不能由浏览器提供可伪造的来源头。
2. **HTTPS 终止代理后以 HTTP 连接后端时，Origin scheme 与后端请求 scheme 不匹配。** 后端会拒绝 unsafe/CSRF 请求，登录 Cookie 也不会带 `Secure`。本机 HTTP 使用不触发；支持 HTTPS 代理需先确定受信 scheme 传递或 HTTPS upstream 合同。
3. **Compose 的 Bangumi 凭据通道不满足后端安全传输条件。** Next 通过 `http://backend:8000` 连接时，后端看到 bridge peer 和 HTTP；账户绑定/快照可能返回 `secure_transport_required`。
4. **部分后端写端点没有消费幂等键。** 账户绑定创建/解除及 merge preview handler 未实现按 `Idempotency-Key` 重放；重复 preview 可能新增临时记录。绑定唯一约束及解除状态幂等只能限制部分重复影响，不能替代合同幂等。

另有一项低影响限制：local-session handler 未消费客户端传入的幂等键；未知结果重试可能再创建一个本机会话。外观设置的客户端重试复用同一键问题已修复。

以上涉及后端信任边界、传输安全和副作用语义；按仓库要求，应先提出 Contract/ADR 修订再改后端。本次未扩大到后端语义修改，也没有把客户端传键当作服务端已保证幂等。

旧 Douban JSON 导入未接入。没有运行真实浏览器、隔离 SQLite/PostgreSQL 或 Compose 联调，因此不能声称 F2 完整验收；远端登录则按用户选择从范围中排除。未提交 commit，未切换到 F3。

## 下一步

先修订 trusted-proxy / HTTPS scheme 与后端幂等合同，再实施后端适配和定向合同/安全测试；随后修复浏览器 E2E 的 Next 锁环境，分别完成本机直连及 Compose、隔离 SQLite/PostgreSQL 验收。完成这些证据前，F2 和 Batch14 均保持 PARTIAL。

## 2026-11-18 F2 修复补充

本节更新并取代上方“Review 结论”与“下一步”中关于 proxy、HTTPS 和三类幂等写入尚未实现的描述；早期验收记录保留作历史。

### 已完成的实现

- 新增 `compose.local.yml`、`backend/business/Dockerfile`、独立 `backend/business/uv.lock`、无可用密钥的 `.env.local.example` 和 [本机 Compose 运行说明](../runbooks/local-compose.md)。前端宿主端口仅绑定 `127.0.0.1`，后端没有宿主机端口，SQLite 使用项目独立的命名卷；旧 `docker-compose.yml` 未修改。
- 后端现在要求配置的前端共享密钥访问业务 API；Host、Origin、Cookie `Secure` 和 Provider credential 通道按单一 `OTAKUNEKO_PUBLIC_ORIGIN` 判断，不读取 `X-Forwarded-Proto`。本机代理 setup、local login 和 logout 由显式代理开关控制。
- 账户绑定创建、解绑、merge preview 创建在 Service 数据库事务内保存幂等结果。相同 key 和参数重放同一资源，不同参数复用 key 返回 `request_key_reused`；绑定 credential 不进入幂等参数或结果。
- 前端 Compose local-only 模式只放宽容器 socket peer 地址判断，仍要求 Host/Origin 为 loopback 且精确同源。Node 入口删除浏览器提供的 `x-otakuneko-*`，API route 过滤后才从服务端环境注入共享密钥。
- 在 ADR-0008、service-contracts 和 frontend-protocol 中增补了本机部署信任边界、scheme/Cookie 与幂等契约。

### 实际验证记录

Python 命令在 `backend/` 执行，并确认当前目录为仓库的 `backend/`：

- `uv sync --locked`：退出码 0，PASS。
- `uv run --locked python -c "import sys; print(sys.executable)"`：退出码 0，输出 `backend/.venv/Scripts/python.exe`。
- uv 缓存无法在默认沙盒读取，相关命令通过获准的非沙盒重跑执行。

| 命令/检查 | 退出码 | 结果 |
| --- | ---: | --- |
| `uv sync --locked`；`uv run --locked python -c "import sys; print(sys.executable)"` | 0 / 0 | PASS；解释器位于 `backend/.venv`。 |
| `uv run --locked python -m pytest -p no:cacheprovider --basetemp=.artifacts/pytest-f2-backend-final2-20261118 tests/backend/integration/test_http_trusted_frontend.py tests/backend/contracts/test_account_connectors.py tests/backend/integration/test_media_merge.py tests/backend/integration/test_http_media.py tests/backend/contracts/test_identity_lifecycle.py tests/backend/security/test_account_scope.py tests/backend/integration/test_stage04_provider_provenance.py tests/backend/contracts/test_adapter_readiness.py::test_mcp_credential_and_merge_confirmation_use_separate_trusted_channels -q` | 0 | PASS；61 passed，1 条 Starlette 弃用警告。 |
| `uv run --locked python -m pytest -p no:cacheprovider --basetemp=.artifacts/pytest-f2-contract-gates-20261118 tests/backend/contracts/test_account_connectors.py::test_binding_create_and_revoke_are_idempotent tests/backend/integration/test_media_merge.py::test_preview_creation_is_idempotent_and_conflicts_on_another_snapshot tests/backend/integration/test_http_trusted_frontend.py::test_business_api_requires_the_frontend_proxy_secret tests/backend/integration/test_postgres_gate04.py -q` | 0 | PASS；3 passed、4 PostgreSQL cases skipped、1 条 Starlette 弃用警告。跳过原因是未配置 `OTAKUNEKO_TEST_POSTGRES_DSN`。 |
| `uv run --locked python -m ruff check src/otakuneko_backend/config.py src/otakuneko_backend/http_api.py src/otakuneko_services/account_sync.py src/otakuneko_services/media_merge.py tests/backend/integration/test_http_trusted_frontend.py tests/backend/contracts/test_account_connectors.py tests/backend/integration/test_media_merge.py tests/backend/integration/test_http_media.py tests/backend/contracts/test_identity_lifecycle.py tests/backend/security/test_account_scope.py tests/backend/integration/test_stage04_provider_provenance.py tests/backend/contracts/test_adapter_readiness.py tests/backend/integration/test_postgres_gate04.py` | 0 | PASS；All checks passed。 |
| `uv run --locked python -m mypy src/otakuneko_backend/config.py src/otakuneko_backend/http_api.py src/otakuneko_services/account_sync.py src/otakuneko_services/media_merge.py` | 0 | PASS；4 source files 无问题。 |
| `uv run --locked python -m mypy src` | 1 | FAIL；剩余 33 个错误在 Harness business adapter、MCP 可选依赖和 Personal retrieval 等非 F2 文件，包括缺少 `mcp`/`pydantic`、`httpx2` 导入及 `memory_id` 参数；本次 F2 文件无 mypy 错误。 |
| `uv run --locked python -m build --no-isolation --wheel --outdir .artifacts/f2-business-wheel business` | 0 | PASS；构建 `otakuneko_backend-0.1.0-py3-none-any.whl`。 |
| `scripts/check.py --batch Batch14` | 1 | FAIL；当前已修改的 `backend/scripts/batches.json` 未登记 `Batch14`，门禁在执行检查前报 `unknown batch`。未擅自改动批次映射或改跑其他 Batch。 |
| 前端 `pnpm.cmd --dir frontend exec vitest run src/lib/apiProxy.test.ts src/lib/apiProxy.integration.test.ts` | 0 | PASS；2 files / 17 tests passed。 |
| `pnpm.cmd --dir frontend exec eslint src/lib/apiProxy.ts 'src/app/api/[...path]/route.ts' server.mjs` | 0 | PASS。 |
| `pnpm.cmd --dir frontend typecheck` | 0 | PASS；`tsc --noEmit`。 |
| `docker compose --env-file backend/.artifacts/f2-compose-config.env -f compose.local.yml config --format json`（合成密钥、非默认端口 3187） | 0 | PASS；输出确认前端 `127.0.0.1:3187:3000`、后端无宿主机端口、后端 upstream 为 `http://backend:8000`、独立卷为 `otakuneko-local_business-data`。Docker 客户端有读取用户 Docker config 的权限警告，但配置展开成功；临时 env 文件已删除。 |
| Docker image build、Compose startup 与真实浏览器 Auth smoke | — | NOT RUN；当前环境的 Docker Engine pipe `//./pipe/docker_engine` 不存在，无法启动容器。 |

额外整文件检查 `test_adapter_readiness.py` 时，旧用例 `test_legacy_execution_context_defaults_to_authenticated_user_scope` 仍因当前工作区已有的 Harness `ExecutionContext` 新增 `run_kind`/`task_query_id` 字段而失败；本次对该测试文件只增加了受影响 Service 调用所需的幂等键，没有修改该断言。该用例不在上面的 F2 定向通过清单内。

**当前结论：** F2 代理、认证和幂等代码及定向检查完成；Docker Engine 不可用、PostgreSQL DSN 缺失、Batch14 门禁元数据缺失以及全量 mypy 的既有错误仍阻止完整验收。没有提交 commit，没有进入 F3，也没有清理旧数据或工作区改动。

## 2026-11-18 Review 修复补充

按修改类别处理了后续分批 Review 中确认的问题：

- **容器打包：** `backend/business/Dockerfile` 改为非 editable 安装，runtime stage 只复制 `.venv` 时仍包含业务模块。
- **前端筛选与合并：** `frontend/src/app/collections/page.tsx` 在每页结果中同时筛选 `book` 和 `manga`，并更新现有筛选用例；`frontend/src/services/v2/merge.ts` 预览页面请求使用 100 条上限；`frontend/src/features/Settings/DataSettings.tsx` 将大量选择以 250 条为一批顺序提交，每批使用稳定幂等键，失败后相同选择可重试，未确认时阻止同一预览提交不同选择；预览续页失败时保留创建幂等键。
- **账户绑定幂等：** `backend/src/otakuneko_services/account_sync.py` 在 Provider 验证失败时，只在同一授权范围已有完成记录且其绑定属于当前 owner/tenant、Provider 相同时返回原结果，不创建新绑定；验证成功时仍核对 Provider 与外部账号 ID。相关语义同步到 F2 spec 与 `docs/compatibility/service-contracts.md`。
- **Core 来源范围：** `backend/src/harness_core/contracts/child_run.py` 在根 Run 的可信 Context 未设置显式来源集合时，从父 Profile 的来源策略开始求交集；Child Run 的空集合仍表示无来源权限。同步更新 `CONTRACTS.md` 和现有来源范围用例。

本补充仅记录修复内容。**本轮未运行测试、类型检查、构建或 Compose 联调**；以上变更的验证状态为 NOT RUN，F2/Batch14 仍保持 PARTIAL。
