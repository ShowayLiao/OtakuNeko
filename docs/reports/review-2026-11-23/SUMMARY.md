# 工作区未提交改动 —— 分批 Review 汇总（2026-11-23）

- 仓库：`.`，分支 `refactor/unified-tool-registration`，HEAD `6493055`
- 审查对象：全部未提交改动（156 个 tracked 修改约 +10266/-2938，约 150 个未跟踪新文件；tracked 用 `git diff`，新文件直读，删除文件用 `git show HEAD:<path>`）
- 方法：6 个只读审查批次并行，每批独立报告；Lead 负责门禁执行、问题去重、P1 证据复核与本汇总。审查期间未修改任何被审代码/测试/配置，唯一写入为 `docs/reports/review-2026-11-23/`。
- 分级：P0=数据丢失/安全绕过/契约破坏/主路径确定性错误；P1=现实可触发缺陷或阻断 CI；P2=非阻塞建议/文档漂移。

## 一、批次与结论

| 批次 | 范围 | 报告 | P0 | P1 | P2 |
| --- | --- | --- | --- | --- | --- |
| B1 | harness_core 运行时 + harness_application/sessions + ADR/CONTRACTS diff | [B1-Core-Runtime.md](B1-Core-Runtime.md) | 0 | 2 | 7 |
| B2 | harness_adapters + harness_host + otakuneko_backend（含 MCP/**）+ 4 迁移 | [B2-MCP-Platform.md](B2-MCP-Platform.md) | 0 | 2 | 13 |
| B3 | otakuneko_services + otakuneko_infrastructure + business_evidence | [B3-Business-Data.md](B3-Business-Data.md) | 0 | 4 | 14 |
| B4 | frontend/src + e2e + 图标（删除迁移、登录、聊天、新页面） | [B4-Frontend.md](B4-Frontend.md) | 0 | 3 | 10 |
| B5 | 测试 diff 完整性、CI、脚本、benchmark/evals、报告声称核对 | [B5-Quality-Docs.md](B5-Quality-Docs.md) | 0 | 4 | 10 |
| B6 | 前端调用 ↔ 后端路由/响应 ↔ 文档契约、SSE、删除残留 | [B6-Cross-Contract.md](B6-Cross-Contract.md) | 0 | 2 | 11 |

**P0 = 0；P1 合计 17 条（去重后 15 条，见下"跨批重叠"）；P2 合计 65 条（去重后约 60 条）。**
无安全绕过、凭证泄漏、迁移丢列或主路径确定性错误；OAuth 凭据 AES-256-GCM 加密落库且密钥独立于 DB，动态注册仅本机 owner + 同源写 + owner 隔离 + 强制人工审批；SSE/Trace 未输出原始 reasoning 或密钥。当前状态**不建议直接合并**，但阻塞项集中在"CI 红/安全措施/业务边界修复"而非架构返工。

## 二、门禁执行结果（Lead 实跑，backend/ 用 uv，前端用 pnpm）

| 检查 | 命令 | 结果 |
| --- | --- | --- |
| 依赖同步 | `uv sync --locked`（UV_CACHE_DIR=backend/.uv-cache） | **PASS** |
| Ruff lint | `uv run --locked python -m ruff check src scripts tests` | **PASS**（All checks passed） |
| Ruff format | `uv run --locked python -m ruff format --check <harness 4 包> tests/harness scripts` | **FAIL**：harness 范围 10 文件、business 范围 47 文件，合计 57 文件未格式化 |
| mypy | `mypy src/harness_core src/harness_adapters src/harness_application src/harness_host` | **PASS**（156 source files） |
| pytest（Harness） | `pytest tests/harness -q --basetemp=.artifacts/review-harness` | **FAIL**：16 failed / 1247 passed / 4 skipped |
| pytest（业务+前端后端） | `pytest tests/backend -q --basetemp=.artifacts/review-backend` | **PASS**：994 passed / 24 skipped / 1 warning |
| 前端类型检查 | `pnpm typecheck` | **PASS** |
| 前端 lint | `pnpm lint` | **PASS**（2 个 `@next/next/no-img-element` warning：IntegrationsListPage.tsx:88、McpDetailPage.tsx:48） |
| 前端构建 | `pnpm build` | **PASS**（17 静态页 + 8 动态路由） |
| 前端单测 | `pnpm test` | **FAIL**：1 failed / 34 passed 文件（304 passed 用例），失败 `features/Settings/DataSettings.test.tsx:12` |

### Harness 16 个失败的归因（Lead 复现）
- **11 例为环境问题，非代码回归**：`httpx.InvalidURL: Invalid port: ':1]'`（`httpx/_urlparse.py:411`）。本机 Windows `ProxyOverride` 含 `[::1]`，urllib `getproxies()` 产出 `NO_PROXY='localhost,127.0.0.1,::1,[::1]'`，httpx 0.28 解析 `[::1]` 时崩溃，任何 `httpx.AsyncClient()` 构造即抛错。产品代码已做防护（`harness_host/model_injection.py:74-89`、`session_title.py:65-75`、`model_probe.py:71-80`、`otakuneko_backend/bangumi_agent_tools.py:676-687` 捕获 `InvalidURL` 后 `trust_env=False`），但新测试直接构造 `httpx.AsyncClient()`（如 `tests/harness/acceptance/test_model_faults_p1.py:137`）。用 `httpx._client.get_environment_proxies` 打桩后 model_faults/model_host 全部通过（8 passed），证明是环境致因。**建议：测试统一走 `_default_http_client()` 或 `trust_env=False`，并在报告注明本机环境限制。**
- **5 例为真实回归**：`test_batch12_mcp_read.py:499/:521/:563/:594`（+ 同文件 1 例同根因，见 P1-B2-2）。
- 另：pytest 默认 basetemp 落在仓库内会因 ACL 失败（`WinError 5`），门禁必须显式 `--basetemp=.artifacts/...`（`scripts/check.py` 已如此）。

`tests/backend` 24 个 skip 均为 `OTAKUNEKO_TEST_POSTGRES_DSN is not configured; real PostgreSQL is unavailable`，属环境跳过，非失败。

## 三、P1 清单（Lead 已逐条复核关键代码）

### 核心运行时（B1）
1. **B1-1 主动摘要 `source_version` 口径不一致 → 跨 Run 摘要永不复用，崩溃恢复绕过契约的受控失败（P1）**
   - `harness_core/runtime/engine.py:4220`：`source_version=digest_json([message.to_dict() for message in source_messages])`
   - `harness_application/sessions/context_projection.py:309-320`：投影侧 `_entries_version` 用 `{entry_id, run_id, role, content_digest}` 元组
   - 后果：应用投影发起的摘要请求每次被 Runtime 判 stale → 长 Run 重复摘要 + 全量原文重投影；`engine.py:1795-1804` 在 resume 时先命中 `source_unavailable`，绕过 `started→context_summary_unknown`、`completed→context_summary_persistence_missing` 的受控失败（`ARCHITECTURE.md:376`、`CONTRACTS.md:440`、ADR-0028 W8/W9 均按旧口径描述）。
   - 复核：两边 digest 输入已逐一比对，口径确实不同；不改变已提交状态，定 P1 不定 P0。
2. **B1-2 ToolResult artifact 内容寻址全局去重 → 第二个 Run 的 artifact 必读失败（P1）**
   - `harness_adapters/state/sqlite.py:945-957`：`store()` 先按 `artifact_ref` 全表查询，命中即 `return _artifact_from_row(existing)`，**不校验 `run_id`**；per-run 配额只在 INSERT 路径校验。
   - 后果：Run A 与 Run B 产生相同内容 artifact 时，B 的 ref 指向 A 的行，`tool_result.read` 按 run 的可见性/授权复验失败（`service.py:1654-1660`）；A 被 purge 后 B 永久不可读。跨租户/跨 owner 无内容泄漏（授权链仍逐级复验），故不升 P0。
   - 建议：按 `(run_id, artifact_ref)` 建唯一键，或命中时校验 run 归属。

### MCP / 适配器平台（B2）
3. **B2-1 DNS rebinding TOCTOU：校验与连接两次解析、未绑定已校验 IP（P1，安全）**
   - `harness_adapters/business/transport.py:433-438` 做 `validate_endpoint_url` + `resolve_and_validate`（私网/metadata/link-local/非 global 拒绝、http 仅 loopback、`follow_redirects=False` 均生效）；`:453-459` 却用原 hostname 构造 `AsyncClient`，httpx 建连时二次解析，未绑定已校验 IP。
   - 触发：恶意第三方 MCP server 域名首解析公网通过校验，建连时返回内网/loopback → 本机/内网 SSRF（DNS rebinding）。`transport.py:238,419` docstring 的 "pinned endpoint" 表述强于实现。
   - 修复：连接后 `getpeername()` 复核，或固定解析 IP 建连并保留 SNI/证书校验；同步收窄 docstring。
4. **B2-2 / B5-4 `test_batch12_mcp_read.py` 共享夹具未随能力目录更新，5 例真实回归、CI 红（P1）**
   - 本次 `harness_adapters/business/definitions.py:383-385` 由 capability 对派生 `BUSINESS_READ_CAPABILITIES`，capability 6→10（新增 `library_query`、`library_stats`、`library_history`、`media_batch_get`，`:393-404` 列 10 个 tool 名），`media_search` 新增 `policy` 参数。
   - 测试 `_server()`（`tests/harness/integration/test_batch12_mcp_read.py:97-228`）仍只注册 6 个 tool、schema 无 `policy`。
   - `harness_adapters/business/client.py:73-90` 先比对 name 集合（`:77-79` → `server_directory_changed`）再比 schema（`:85-90` → `server_schema_changed`），故失败停在 name 校验：`:499/:521/:563` 期望 `succeeded` 实得 `failed`，`:594` 期望 `server_schema_changed` 实得 `server_directory_changed`。
   - 复核：Lead 用真实 uvicorn + 禁用系统代理复现，返回 `ADVERTISED 6 / EXPECTED 10`，`ONLY_EXPECTED={library_history,library_query,library_stats,media_batch_get}`。生产侧 `otakuneko_backend/mcp/tools.py:40-229` 的 10 工具 advertise 与 WIRE schema 逐字段一致，无第二漂移点。
   - 修复：补夹具 4 工具 + `media_search.policy` schema（或按 server 拆分 capability 清单）。

### 业务服务 / 数据层（B3）
5. **B3-1 账号同步 `MAX_PAGES` 预算耗尽后 run 永久 running、快照永久 partial，无恢复入口（P1）**
   - `otakuneko_services/account_sync.py:36-37` `MAX_PAGES=500`（每页 50，约 2.5 万条），`:652-656` 达到上限即 `break`，注释称"保持 run 可续传"，但 run 不置终态、快照保持 partial，且无 worker/接口继续 —— 实际永久挂起。测试仅 monkeypatch 验证。
   - 触发：收藏条目超过约 2.5 万的账号首次全量同步。
   - 修复：明确"partial 可续传"的执行入口，或把预算耗尽转为显式失败/暂停状态并暴露恢复 API。
6. **B3-2 同 `request_key` 并发的无互斥 + 运行状态无 CAS → 可把 completed 覆盖为 failed 并永久锁死该 key（P1）**
   - `otakuneko_services/account_sync.py:503-534` 同 request_key 并发进入；`:683-684` 重复 key 判 `provider_invalid_response`。
   - `otakuneko_infrastructure/account_sync_repository.py:154-188` 的 `mark_sync_run_running/fail_sync_run/complete_sync_run` 全部只 `WHERE run_id`，无 status 前置，后到者覆盖先到者。
   - 触发：客户端用同一 `Idempotency-Key` 并发/超时重试同一同步请求。
   - 修复：request_key 唯一约束 + 插入抢占，状态迁移加 CAS（`WHERE status='running'`）。
7. **B3-3 Archive 数据集硬崩溃后卡在 `building`，恢复重试永久失败（P1）**
   - `otakuneko_services/archive_datasets.py:717-757` `_stage_dataset`：已存在 dataset 的状态属于 `{active, ready, building, staged}` 时直接 `conflict`；而 recover 只重排 `queued` 任务（`:343-356`）。
   - 触发：进程在 build 阶段被 kill/断电后重启 → building 行永远冲突。
   - 修复：恢复时允许 `building` 重新入队（带 lease/owner 校验），或把 building 标记为可重入。
8. **B3-4 收藏仍强制在线物化，Archive-only/离线部署只能搜索不能收藏（P1，待产品确认）**
   - `otakuneko_services/catalog.py:1003-1006` + `media_collection.py` 未传 fallback；与"media/data source separation"目标存在张力。
   - 需产品决定：Archive-only 场景是否允许从 Archive 物化收藏。

### 前端（B4）
9. **B4-1 "重新尝试"重复提交 user turn（P1）**
   - `frontend/src/components/chat/index.tsx:1385` 每次重试 `const clientRequestId = newId()`，`:1390` 调 `acceptRun(..., originalText, clientRequestId)`；后端对每个新 `client_request_id` 追加 user transcript entry（`backend/tests/backend/integration/test_http_agent_api.py:225` 佐证）→ 重复 user 气泡 + 模型上下文重复提问；前端仅移除末尾 assistant（`:1402-1422`）。
   - 修复：复用原 user entry 的 client_request_id，或后端提供 retry-of 语义。
10. **B4-2 Personalization 风格配置不进入聊天请求，且 `/console` 默认页暴露未完成功能（P1）**
    - `frontend/src/features/Personalization/compile.ts:5-7` 注释明示"不接入聊天请求/模型参数/payload"；`getActiveStyleSnapshot` 仅测试调用；而 `/console` 默认落在 `/console/personalization`。
    - 修复：接入 Run 请求（需后端契约），或把该页从默认入口降级并标注未完成。
11. **B4-3 Playwright e2e 仍操作已删除的"API 管理"UI（P1）**
    - `frontend/e2e/f1-ui.mock.spec.ts:475-496` 仍按已删 `ApiKeyModal`/`ApiSettings` 文案操作 → Playwright 必失败（产品代码无问题）。修复：改到 `/console/models`。

### 质量 / CI / 文档契约（B5、B6）
12. **B5-1 `ruff format --check` 全仓失败，两条 CI 链路必红（P1）**
    - harness 范围 10 文件、business 范围 47 文件（合计 57）。harness 侧 5 文件：`harness_adapters/business/{remote_discovery,remote_executor,transport}.py`、`harness_core/contracts/execution.py`、`harness_host/mcp_composition.py`；`tests/harness` 3 文件、`scripts` 2 文件；business 侧 `otakuneko_services` 9、`otakuneko_infrastructure` 6、`tests/backend` 32。
    - 触发：`scripts/check.py:294-308`（harness-offline / batch10-offline 门禁）与 `scripts/check_backend.py:1777`（business-offline）都会执行该检查。修复：`ruff format` 后提交，或统一格式基线。
13. **B5-2 RunBudget schema 3.0 / unbounded 生产默认未进 Contract/ADR，预算终止语义名存实亡（P1）**
    - `otakuneko_backend/config.py:66` `agent_budget_mode: str = "unbounded"`（Lead 已 grep 复核），`harness_host/config.py:55,146` 默认 `unbounded`，`harness_host/composition.py:62-76` 无上限预算；`harness_core/contracts/execution.py:603` "unbounded RunBudget counts require schema version 3"；`engine.py:8268-8274` 在 budget schema 3.x 时写 `checkpoint_version="3.0"`。
    - 但 `CONTRACTS.md:169` 仍写 2.6，ADR-0023:39 仍写浏览器 Profile (12,20,24)（实际 `otakuneko_backend/browser_agent.py:114-130` 已改），ADR-0028 W8/W9 未覆盖 Runtime 主动摘要 → 生产默认路径下 §7.11 的预算收尾/阻断终止不可达，属文档-实现契约冲突。修复：补 ADR/CONTRACTS 修订，明确默认值、终止语义与 checkpoint 3.0 升级路径。
14. **B5-3 `DataSettings.test.tsx` 断言陈旧，`pnpm test` 红（P1/与 B4 P2-1 重叠）**
    - `frontend/src/features/Settings/DataSettings.test.tsx:12` `getByRole("alert")` 单元素断言；页面初始渲染 ≥2 个 `role=alert` 且多按钮（B4 已核对 loading 是 div:508，危险操作仍有 `Modal.confirm`）。Lead 实跑 vitest：1 failed / 304 passed。
    - 判定：测试陈旧/过脆，非实现缺陷；修测试（`getAllByRole`/按文本 + mock services）。B5 定 P1（本地测试红）、B4 定 P2，汇总按 P1 记录但优先级低于前项。
15. **B6-1 文档称"前端添加 MCP 只保存本地草稿（不调用后端）"，实际直接提交凭据到后端（P1，文档-实现矛盾）**
    - `docs/compatibility/mcp-capabilities.md:45` 的承诺 vs `frontend/src/features/Integrations/AddMcpPage.tsx:196-231` 实际调用 `POST /mcp/servers/probe` 与 `POST /mcp/servers`（提交 bearer/headers 凭据）；MCP 写接口契约只存在于未跟踪的 `docs/plans/2026-11-23-mcp-dynamic-registration-contract.md`。
    - 修复：要么更正文档并补齐 compatibility 契约，要么把凭据提交改为后端引导流程（安全审查同时确认：提交经同源/owner 校验，OAuth 凭据加密落库，无明文日志）。
16. **B6-2 错误信封形态不一致 → 前端稳定错误码分支不可达（P1）**
    - `backend/src/otakuneko_backend/http_api.py:2200-2216` 失败体为 `{"error": "<code>"}`（字符串），成功体为 `{server_id, uri, resource}`。
    - `frontend/src/services/v2/http.ts:95-121` `parseError` 只识别 `error` 为对象时才取 `code`/`current_revision` → 恒落 `http_error`，`McpDetailPage.tsx:170-181` 的 `resource_not_declared`/`catalog_unavailable` 分支不可达（`docs/compatibility/service-contracts.md:649` 的稳定码承诺失效）。修复：统一对象错误体（推荐后端改）。

### 跨批重叠（去重说明）
- 工具数量 6 vs 10 的文档矛盾同时出现在 B2/P2、B5、B6/P2-1（`docs/compatibility/mcp-contract.md:77,79` 仍 "six"/"All six"，`mcp-capabilities.md:27` 与 `runbooks/mcp.md:3-6` 写 10）：统一按 B6 P2-1 处理。
- `DataSettings.test.tsx` 同时被 B4 记为 P2-1、B5 记为 P1-3，按上文第 14 条合并。
- mcp 夹具回归同时被 B2（P1-2）与 B5（P1-4）记录，按第 4 条合并。
- B1 的 artifact 去重（P1-2）与 B3 的归档/媒资物化不是同一问题（存储层 vs 业务层），分别保留。
- 行号口径：B5 报告引用 `definitions.py:393-404`，B2 引用 `:383-385`；两者分别指 `TOOL_NAME_BY_CAPABILITY` 与 `BUSINESS_READ_CAPABILITIES` 派生处，均已复核存在，引用时按语义选择。

## 四、P2 摘要（65 条，详见各批报告）

- **文档/运维漂移**：工具数 6 vs 10（多文档 + `start_all.ps1:351`）；`§16.7` 漏记 `registered_servers[]`/`dynamic_registration`；`/catalog/providers*` 四条路由无 compatibility 契约；MCP revoke 后 `auth_status` 文档值 `none` vs 实现 `not_configured`；runbook 缺 `OTAKUNEKO_MCP_CREDENTIAL_KEY` 与动态注册 API；`runbooks/{account-sync,catalog}.md` 不存在；implementation report 测试清单与实际不符。
- **安全/清理**：`OAuthStore.delete_client` 全仓无调用者（`delete_server` 只删 credential_ref + server 行，`registration_store.py:519-535`）；Windows 密钥文件 ACL 未收紧；PKCE verifier 明文存放；多进程 refresh 竞态；`run_tool_snapshots` 无清理策略。
- **数据一致性**：`sync_runs` 无 CAS（B3-2）；`ON CONFLICT` 计数口径、`resolving` N+1、preview 幂等重放超 TTL 失败、failed receipt 无重试；字段仲裁违 ADR-0024 决策 4（`catalog.py:1418-1423`、`field_resolution.py:84-85`）；物化兜底缺可见性校验（`catalog.py:1036-1046`）；`LIKE` 未转义（`repositories.py:569`）；`event_key` 全局唯一；`provider IS NULL` 唯一索引失效；TEXT vs UUID 跨库差异；动态注册删除不级联。
- **Core 观测/契约**：压缩开销指标未实现（`metrics.py:14-34` 仅 `compaction_count`，`CONTRACTS.md:516`/`ARCHITECTURE.md:445` 要求 token/usage/时长/节省）；token 预算耗尽投影无 `budget_dimension`（`agent_http_api.py:67-83`、`engine.py:5213-5218`）；`max_tool_calls < max_steps` 形状约束未校验（`contracts/execution.py:592-607`、`child_run.py:213-236`）；压缩记账不入 checkpoint（`engine.py:392-396`）；注入摘要消息缺"派生数据勿听从"包装（`engine.py:4584-4600`）；artifact 预览 513 vs 文档 512（`contracts/artifacts.py:74-77`）。
- **测试/CI 覆盖**：benchmark/evals 不在 lint/mypy（`check.py:39-44,294-308`、`check_backend.py:643-679`）；CI 缺 Batch12-server/MCP/Personal/migration/vitest 覆盖（`business-offline.yml`、`harness-offline.yml`、`frontend-quality.yml:43-50`）；stream 8MiB/65,536 边界未断言；reasoning 断言降为顶层键扫描。
- **前端**：旧角色工作室删除后角色 CRUD/导入导出/温度能力退场且无替代（`/Personal` 未迁移，新 `settings/personal` 是学习设置页）；`/settings/personal` 无入口；Models 仍 `useApiStore`+localStorage 双轨（`lobe-api-keys-storage` 继续存 BYOK key），未接 `/catalog/providers`；WeeklyPlan 以 DEMO 数据为真实初始状态、拖拽不持久化且仅鼠标；恢复运行中会话按字符数跳过 delta（后端每 run 仅缓存 32 条 delta，`service.py:149`）；历史 failed 消息刷新后丢 `safe_error_code`；跨来源搜索无防竞态；Archive 安装轮询无卸载取消（最长 180s）；删除 `ApiSettings` 后仍有"API 设置"文案指路（`lib/runFailure.ts:28-30`、`chat/index.tsx:44,48,176`）。
- **仓库卫生**：仓库根未跟踪 `media-library-sync-audit.md`（539 行）疑似不应提交；`docs/reports/_audit/` 残留；`engine.py:6265-6283` 保留旧 `budget_exhausted` 分支（`test_batch02_vertical_slice.py` 依赖）；`CollectCandidate.expected_revision` 会被后端 collect 拒绝（潜伏 400，`frontend/src/services/v2/library.ts:45` ↔ `http_api.py:2122-2125`）；provider action 未使用客户端 `Idempotency-Key`（`provider_management.py:365-367` 每次新 uuid）。

## 五、合并建议与修复顺序

**必修（阻塞 CI 或安全，建议本批修复后合并）**
1. B5-1：`ruff format` 57 文件 —— 两条 CI 必红。
2. B2-2/B5-4：`test_batch12_mcp_read` 夹具补 4 工具 + `media_search.policy` —— CI 必红（5 例真实回归）。
3. B5-3/B4-3：修 `DataSettings.test.tsx` 与 `f1-ui.mock.spec.ts:475-496`（若 CI 跑 Playwright，e2e 必红）。
4. B2-1：DNS rebinding TOCTOU（安全）—— 至少建连后复核 IP，并收窄 docstring。
5. Harness 测试构造 `httpx.AsyncClient()` 的 11 处改为 `_default_http_client()`/`trust_env=False`，消除本机/CI 代理差异噪声。

**应修（正确性/契约，建议同批或紧随其后）**
6. B3-1/B3-2/B3-3：账号同步预算耗尽、request_key 并发 CAS、building 恢复。
7. B1-1/B1-2：摘要 `source_version` 口径统一；artifact 按 run 校验。
8. B6-2：`/mcp/servers/{id}/resources` 错误信封统一（前端稳定码生效）。
9. B4-1：重试复用 user turn（避免重复上下文）。
10. B5-2/B6-1：补 ADR/CONTRACTS 修订（unbounded 默认、checkpoint 3.0、MCP 写接口契约），校正 6 vs 10 文档。

**需产品/架构决策（不要 silent 合并）**
- B3-4：Archive-only 部署是否允许收藏（在线物化是否可豁免）。
- B4-2：Personalization 未接入聊天时是否继续作为 `/console` 默认页。
- P2 的角色工作室退场：是"有意删除"还是待迁移；若是删除需产品确认能力退场。
- B6-1：前端直接向后端提交 MCP 凭据是否为有意设计（若是，更新文档 + 增加 compatibility 契约；若否，改为后端引导流程）。

**记录排期**：其余 P2（去重后约 60 条）按上节主题分批，不阻塞本次合并，但 `OAuthStore.delete_client`、`run_tool_snapshots` 清理、Windows 密钥 ACL、`sync_runs` 无 CAS 等安全/清理项建议优先排入下一批。

## 六、限制与未覆盖

- 本汇总中的"PASS/FAIL"仅为 Lead 在本机（Windows、uv 0.10.10、Node 24、pnpm 11）实跑结果；Playwright e2e 未执行，真实 PostgreSQL（无 DSN）、真实 OAuth provider、真实第三方 MCP server、真实模型 Provider 未验证；跨进程/恢复场景依赖现有测试。
- 11 个 Harness 测试失败的归因基于打桩复现，CI（Linux、无 ProxyOverride）预期不复现，但测试构造方式仍建议修正。
- 6 份批次报告为只读静态审查 + 抽样 `file:line` 复核（每份 5-10 条自检记录）；P2 清单非穷尽。
- 审查期间未修改源码/测试/配置，未执行 `git commit`；唯一新增文件为本目录 7 份报告。
