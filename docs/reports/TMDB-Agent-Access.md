# TMDB Agent 接入验收报告（Batch15）

- 状态：**已完成离线验收**（2026-12-02）。真实 TMDB smoke 未执行（NOT RUN），部署许可由部署者确认。
- 计划：[TMDB Agent 接入工作包](../superpowers/plans/2026-12-02-tmdb-agent-access.md)（Batch15）。
- 决策：[ADR-0036](../adr/ADR-0036-tmdb-agent-access.md)。
- 契约：[MCP Contract §12](../compatibility/mcp-contract.md)、[MCP Compatibility Record](../compatibility/mcp-capabilities.md)、[Service Ownership §11](../compatibility/service-ownership.md)。
- 运行手册：[MCP runbook](../runbooks/mcp.md)、[Business Backend runbook](../runbooks/business-backend.md)。

## 1. 范围与前提

本工作包只做 **Agent 只读接入**：新增第 4 个首方 MCP 侧车 `otakuneko-tmdb`（catalog 模式 `tmdb`，默认端口 8003），经后端内部只读 API 复用 `TmdbService`；5 个只读能力 `tmdb.search`/`tmdb.discover`/`tmdb.work`/`tmdb.season`/`tmdb.episode`。不改变现有 Business HTTP 的 TMDB 行为，不做物化/收藏/同步/日历写/图片代理。

许可前提（阻塞项，部署者确认）：

- [ ] TMDB 官方条款是否覆盖 Agent/自动化使用：**部署者需自行确认**；未确认时保持默认关闭（本实现即默认关闭）。`docs/compatibility/provider-matrix.md` 的 TMDB 段已记录技术边界，商业许可结论待部署者补充。
- [x] `OTAKUNEKO_TMDB_READ_ALLOWED`（只读总许可）为部署级开关，本机 `.env.local` 已置 `true`。
- [x] `OTAKUNEKO_TMDB_AGENT_ALLOWED`（Agent 许可；依赖只读许可，半开配置启动失败）默认 `false`。
- [x] `tmdb.api` 来源默认禁用；凭据由用户在 Web「数据源 → TMDB」填写（加密保存，不回显），或部署注入 `OTAKUNEKO_TMDB_READ_ACCESS_TOKEN` 兜底。
- [x] `OTAKUNEKO_MCP_TMDB_URL` 与 `OTAKUNEKO_MCP_INTERNAL_SECRET` 配对校验（config 启动失败语义）；per-owner `agent_mcp_services["otakuneko-tmdb"]` 默认 false。

## 2. 环境

| 项 | 值 |
|---|---|
| 日期/时间 | 2026-12-02 22:10–23:10（Asia/Shanghai） |
| 解释器 | `backend/.venv/Scripts/python.exe`（Python 3.13.5） |
| `uv sync --locked` 结果 | exit 0（Resolved 55 packages；`UV_CACHE_DIR=backend\.artifacts\uv-cache`） |
| 数据库 | SQLite（测试临时库）；PostgreSQL 测试因 `OTAKUNEKO_TEST_POSTGRES_DSN` 未配置 SKIP |
| 真实 TMDB 访问 | **NOT RUN**（未使用真实 Token/网络） |

## 3. 验收命令与结果

以下命令均在 `backend/` 目录执行；pytest 均带显式 basetemp（本机 `backend/pytest-of-<USER>` ACL 损坏，见 §5）。

### 3.1 后端

| # | 命令 | 退出码 | 结果 | 证据/备注 |
|---|---|---|---|---|
| 1 | `uv sync --locked` | 0 | PASS | Resolved 55 packages in 1ms |
| 2 | `uv run --locked python -c "import sys; print(sys.executable)"` | 0 | PASS | 输出位于 `backend/.venv` |
| 3 | 六文件定向：`unit/test_tmdb_mcp_capabilities.py`、`unit/test_tmdb_mcp_source_dependencies.py`、`integration/test_internal_tmdb_api.py`、`integration/test_mcp_tmdb_server.py`、`integration/test_browser_agent_tmdb_tools.py`、`integration/test_http_tmdb_agent_access.py`（`-q --basetemp=.artifacts\pytest-batch15 -p no:cacheprovider`） | 0 | PASS | **20 passed** |
| 4 | `pytest tests/harness/contracts/test_batch15_tmdb_agent.py -q --basetemp=.artifacts\pytest-p6` | 0 | PASS | **3 passed** |
| 5 | `pytest tests/backend -q --basetemp=.artifacts\pytest-lead-full15b -p no:cacheprovider` | 1 | FAIL（全局既有失败） | **4 failed / 1422 passed / 25 skipped**；4 个失败均为前序工作树既有漂移，非本批引入（见下） |
| 6 | `ruff check src/harness_adapters/business/definitions.py src/otakuneko_backend src/otakuneko_services/settings.py tests/backend` | 0 | PASS | All checks passed |
| 7 | `mypy src/harness_adapters/business/definitions.py src/otakuneko_backend/config.py src/otakuneko_backend/internal_api.py src/otakuneko_backend/mcp src/otakuneko_backend/browser_agent.py` | 0 | PASS | Success: no issues found in 31 source files |
| 8 | `scripts/check.py --batch Batch15` | 1 | FAIL（全局既有失败；Batch15 项 PASS） | required files PASS；mypy PASS；Batch15 定向/契约测试全 PASS；全局 ruff/format/pytest 失败均为既有（见 §5） |

第 5 行 4 个失败归因（均在本批开始前已存在，未修改对应文件）：

| 测试 | 归因 |
|---|---|
| `contracts/test_user_settings.py::test_agent_mcp_toggle_updates_only_the_selected_first_party_service` | 前序 personal MCP 工作导致 `agent_mcp_services` 期望值未同步（Batch12 全量时已失败） |
| `integration/test_http_agent_api.py::test_authenticated_agent_run_reads_personal_memory_from_another_session` | 前序 personal memory 功能漂移（Batch12 全量时已失败） |
| `integration/test_http_media.py::test_local_catalog_search_and_first_party_mcp_toggle_use_v2_business_routes` | 同上，`otakuneko-personal` 默认键未更新（Batch12 全量时已失败） |
| `unit/test_model_targets.py::test_injected_gateway_resolves_the_run_scoped_target_on_every_call` | 前序未提交改动 `harness_host/model_injection.py` 增加 `observer` kwarg，测试 fake 未更新；该文件不在 Batch15 写域 |

### 3.2 前端（`frontend/`）

| # | 命令 | 退出码 | 结果 | 证据/备注 |
|---|---|---|---|---|
| 9 | `pnpm test src/features/Integrations/IntegrationsListPage.test.tsx src/features/Integrations/McpDetailPage.test.tsx` | 0 | PASS | **15 passed**（2 files） |
| 9b | `pnpm test src/features/Integrations/DataSourceDetailPage.test.tsx src/components/collection/FindWorksPanel.test.tsx` | 0 | PASS | **26 passed**（2 files，含先前 TMDB 数据源/预览用例） |
| 10 | `pnpm typecheck` | 0 | PASS | `tsc --noEmit` |

### 3.3 真实启用 smoke（默认 NOT RUN）

| # | 操作 | 结果 |
|---|---|---|
| 11 | `.\start_all.bat restart` 后：数据源页启用 TMDB 并确认 Token → MCP 目录页开启 TMDB Agent 开关 → Agent 跑一次 `search → work → season` 预览 | **NOT RUN**（需部署者确认许可并显式启用；不因缺少 smoke 判定离线功能失败） |

## 4. 关键验收断言（实施测试覆盖）

| 层面 | 测试 | 关键断言 | 结果 |
|---|---|---|---|
| 配置 | `test_browser_agent_tmdb_tools.py`、config 相关断言 | `tmdb_agent_allowed` 默认 false；AGENT_ALLOWED 未搭配 READ_ALLOWED 启动失败；`mcp_tmdb_url`/secret 配对与 URL 校验 | PASS |
| 能力契约 | `tests/harness/contracts/test_batch15_tmdb_agent.py` | 5 个 id；READ/LOW；`catalog.read`；无 approval；10s；输入 bounds 4 KiB 与输出 bounds（96/96/64/192/192 KiB）；wire 名与输入 schema 一致；`additionalProperties: false` | PASS（3 passed） |
| 内部 API | `integration/test_internal_tmdb_api.py` | 无 service token/错误 audience/非 `/internal/v1/tmdb` 路径均拒绝；`ok/data`；no-store；参数 400；上游 401/404/429/5xx 映射；响应无 Token | PASS |
| 侧车 | `integration/test_mcp_tmdb_server.py`、`test_mcp_tmdb_production_wiring.py` | 5 工具目录；认证；remote 请求路径与双层头；healthz `tmdb-mcp`；生产 wiring 不破坏既有 fake | PASS |
| 目录/编排 | `test_browser_agent_tmdb_tools.py`、`test_mcp_directory_api.py` | 许可未开时目录无 TMDB、无 capability、0 外部请求；开启后 5 工具可调用；per-owner 关闭后 `tool_server_disabled`；Media MCP 不受影响 | PASS（含既有目录测试更新 exact core 断言） |
| 设置/开关 | `test_http_tmdb_agent_access.py`、`unit/test_tmdb_mcp_source_dependencies.py` | 默认关闭；缺键 fail closed；开启后目录 `agent_enabled=true`；`source_dependencies` 三态；per-owner 开关 PASS | PASS |
| 安全 | 同上（并入断言） | 日志/响应/事件无 Token 与 upstream 原文；错误码脱敏；TMDB 不落库 | PASS |
| 前端 | §3.2 两行测试 + typecheck | 开关、状态、attribution、无 Token 明文 | PASS |
| 回归 | `tests/backend` 全量 + `tests/harness`（check.py） | 除既有已知失败外无新增失败；MCP 相关 112+ passed | PASS（归因见 §5） |

## 5. 已知环境限制（非本工作包引入）

- 全仓 `ruff check` 既有失败集中在 `scripts/ri10_inspector_benchmark.py`（4×E501）；`ruff format --check` 有 11 个既有未格式化文件（harness/scripts，不在本批写域）。本批改动文件 ruff/mypy 0 error。
- `tests/harness` 存在代理环境与既有功能漂移导致的 15 个失败（如 `httpx.InvalidURL: Invalid port: ':1]'`、run inspector cursor、model faults 等），与本批无关；check.py 的 pytest 步骤因此非 0。
- 本机 `backend/pytest-of-<USER>` ACL 损坏（WinError 5/拒绝访问），pytest 必须显式 `--basetemp=<repo>/backend/.artifacts/pytest-<name> -p no:cacheprovider`。
- 本机 uv 默认缓存目录曾被沙盒拒绝（os error 5），本次使用 `$env:UV_CACHE_DIR=<repo>/backend/.artifacts/uv-cache`。
- 真实 TMDB 网络、PostgreSQL 未执行：记 NOT RUN/SKIP，不伪造 PASS。
- `test_model_targets.py` 失败属前序未提交 `harness_host/model_injection.py` 改动，不在 Batch15 范围。

## 6. 安全与边界核对

- [x] 侧车不读 TMDB 凭据/不读数据库/不直连 TMDB；只经 `/internal/v1/tmdb/*` → `TmdbService`（`internal_api.py`；sidecar `RemoteTmdbReads` 仅 HTTP）。
- [x] 双层许可 fail closed：未开 `OTAKUNEKO_TMDB_AGENT_ALLOWED` 时 `_tmdb_mcp_configured`=false → 不注册 descriptor、不构建 wiring、不授予 capability；侧车未配置 URL 不启动、`OTAKUNEKO_MCP_CATALOG=tmdb` 无 reads 时报错。
- [x] per-owner 关闭即时生效：`FirstPartyMCPAvailabilityPolicy` 每次 dispatch 复查 `agent_mcp_services`；关闭后 `tool_server_disabled`（测试覆盖）。
- [x] 不物化/不缓存：`catalog_persistence_allowed=false`（Batch12 起）、内部 API 与业务路由 `Cache-Control: no-store`、图片仅上游 URL。
- [x] 工具结果与日志无 Token/原始 upstream payload：`_tmdb_mcp_source_dependencies` 只读 provider 视图；`RemoteTmdbReads` 错误 `MediaReadError→ServiceError(code)`；测试断言响应不含 token。
- [x] 工具描述声明 TMDB 为外部不可信数据、只读、不得据此写本地状态或授予权限（`tmdb_tools.py` 工具描述 + 侧车 instructions）。
- [x] 未新增外部写接口；Media/Bangumi/Personal MCP 目录与行为保持（既有 112+ MCP 回归通过；目录 exact core 断言更新为含 tmdb 键）。

## 7. 风险与未决问题

1. **许可（阻塞）**：TMDB 条款是否允许 Agent/自动化使用需部署者确认；未确认保持默认关闭并 Park。状态：**待部署者确认**。
2. **提示注入**：TMDB 标题/简介为第三方文本；工具描述与系统提示已声明外部数据不可信，但模型行为仍需人工观察。状态：默认关闭可降低暴露面。
3. **超时链**：Capability 10s > `BusinessApiClient` 8s > `TmdbService` 3s；内层先超时并映射为可读 `upstream_timeout`（测试覆盖 504）。状态：已确认。
4. **429/配额**：只回传 `retry_after_seconds`，不自动重试（READ_ONLY_RETRY 仅限安全读重试范围）。状态：已确认。
5. **开关缺键迁移**：`agent_mcp_services` 缺键时 TMDB fail closed，既有三服务保持默认 True（unit test 覆盖）。状态：已确认。
6. **侧车部署形态**：仅覆盖 `start_all.ps1` 主机模式；`compose.local.yml` 不启动 MCP，Docker 需另立工作包。状态：已知限制。
7. **目录一致性**：Agent 与前端 TMDB 预览同源同参数（同一 `TmdbService`）。状态：已确认。
8. **既有工作树**：大量未提交改动，仅增量修改、未 commit、未清理。状态：保持。

## 8. 交付物清单

- [x] `backend/src/otakuneko_backend/mcp/tmdb_tools.py`
- [x] `backend/tests/harness/contracts/test_batch15_tmdb_agent.py`
- [x] `backend/tests/backend/unit/test_tmdb_mcp_capabilities.py`
- [x] `backend/tests/backend/unit/test_tmdb_mcp_source_dependencies.py`
- [x] `backend/tests/backend/integration/test_internal_tmdb_api.py`
- [x] `backend/tests/backend/integration/test_mcp_tmdb_server.py`
- [x] `backend/tests/backend/integration/test_browser_agent_tmdb_tools.py`
- [x] `backend/tests/backend/integration/test_http_tmdb_agent_access.py`
- [x] `docs/adr/ADR-0036-tmdb-agent-access.md`
- [x] `docs/reports/TMDB-Agent-Access.md`（本文件）
- [x] `docs/superpowers/plans/2026-12-02-tmdb-agent-access.md`
- [x] `backend/scripts/batches.json` 的 `Batch15`
- [x] 修改：`definitions.py`、`config.py`、`internal_api.py`、`http_api.py`、`browser_agent.py`、`mcp/{server,business_client,descriptor}.py`、`settings.py`、`start_all.ps1`、`.env.local.example`、前端 `mcp.ts` 与两个 Integrations 页面/测试、docs compatibility/runbooks
- [x] 未提交 commit、未清理既有未提交改动

## 9. 结论

- 功能：**完成**。5 个只读能力（search/discover/work/season/episode）经独立侧车 `otakuneko-tmdb` 提供；默认拒绝（双层许可 + 来源启用 + Token 配置 + per-owner 开关）；侧车无凭据/无 DB、只经内部只读 API；撤销与关闭每次 dispatch 即时生效。
- 验收：后端定向 20 passed、契约 3 passed、MCP 回归 112+ passed、全量 backend 1422 passed（4 个既有失败已归因）；前端 15+26 passed、typecheck 0；Batch15 门禁 required files/mypy/本批测试 PASS，全局 ruff/format/pytest 因既有债 FAIL。真实 smoke NOT RUN。
- 残留风险：TMDB 条款对 Agent 使用的许可需部署者确认；真实网络 smoke 未执行；Docker/`compose.local.yml` 不覆盖 TMDB MCP。
- 决策：**Accept（条件：部署者确认许可后才可在生产启用 Agent 开关；默认保持关闭）**。

## 10. 交付后修复（真实启用时发现）

- 现象：部署者启用后 Agent 首次调用 `tmdb.search` 失败，Run Inspector 显示 `server_schema_changed`。
- 根因：`Harness` 在调用工具前会校验 sidecar 实际广告的 input schema 与 `TMDB_WIRE_INPUT_SCHEMAS_BY_CAPABILITY` 完全一致；手工 pin 的 schema 与 MCP SDK（pydantic）实际生成的 schema 存在三处差异：
  1. `language` 的 `anyOf` 分支缺少 `enum ["zh-CN", "en-US"]`（函数签名为 `Literal[...] | None`，SDK 会生成 enum）；
  2. `tmdb_discover.country` pin 为 `pattern ^[A-Z]{2}$`，而函数用 `Field(min_length=2,max_length=2)` 生成 `minLength/maxLength`；
  3. `tmdb_discover.category` pin 为 `enum ["variety"]`，而 `Literal["variety"] | None` 生成 `const: "variety"`。
- 修复（三文件）：
  1. `backend/src/otakuneko_backend/mcp/tmdb_tools.py`：`country` 改为 `Field(pattern=r"^[A-Z]{2}$")`、`category` 改为 `Field(json_schema_extra={"enum": ["variety"]})`，使 SDK 生成的 wire schema 与 pin 一致；
  2. `backend/src/harness_adapters/business/definitions.py`：`_TMDB_LANGUAGE_SCHEMA` 的 `anyOf` 分支补 `enum ["zh-CN", "en-US"]`（MCP SDK 的实际投影，同时让 Harness 核心 schema 也保留语言约束）；
  3. `backend/tests/backend/integration/test_browser_agent_tmdb_tools.py` 新增回归 `test_tmdb_wire_input_pins_match_the_served_mcp_directory`：用 `SafeMCPServer` 注册真实工具、`asyncio.run(list_tools())` 取服务端 schema，逐一与 `TMDB_WIRE_INPUT_SCHEMAS_BY_CAPABILITY` 的 `_schema_projection` 比对，防止再次漂移。
- 复验：`tests/backend/integration/test_browser_agent_tmdb_tools.py` → 5 passed；Batch15 TMDB 相关 6 文件 → 23 passed；`ruff check`/`ruff format --check` 通过；`mypy` 两文件 `Success`。需重启 `start_all.bat restart` 后重新验证真实 Agent 调用（sidecar 与 backend 都读取新代码）。

### 10.2 第二次真实启用：`invalid_tool_result`

- 现象：重启后 Agent 调用 5 个 TMDB 工具全部失败，Run Inspector 显示 `invalid_tool_result`（`tmdb.search` 工具行「操作 read / 错误 invalid_tool_result / 状态 失败」；Bangumi 工具仍正常）。
- 根因：`browser_agent._tmdb_mcp_wiring` 设置了 `unwrap_result_data=True`，Harness 执行器会把 MCP 工具 envelope 解包成 `envelope["data"]`；但 5 个 TMDB capability 的 `output_schema` 是共享的 `_OUTPUT_SCHEMA`（`{ok, data, error}`，`additionalProperties: false`），解包后的 data 无法通过 `harness_core.tools.executor` 的输出校验（`validate_arguments` → `invalid_tool_result`）。Media 读能力使用同一 `_OUTPUT_SCHEMA` 但保持 envelope 不拆包；Bangumi 则使用自定义 output schema 才允许拆包。
- 修复：
  1. `backend/src/otakuneko_backend/browser_agent.py`：`_tmdb_mcp_wiring` 改为 `unwrap_result_data=False`（保留 envelope，与 Media 能力契约一致）；
  2. `backend/tests/backend/integration/test_browser_agent_tmdb_tools.py`：断言改为 `server.unwrap_result_data is False`，并新增回归 `test_tmdb_capability_output_contract_accepts_the_mcp_envelope`（envelope 通过 `validate_arguments`，解包后的 data 必须被拒）。
- 复验：`test_browser_agent_tmdb_tools.py` → **6 passed**；Batch15 TMDB 相关 7 文件（capabilities/source_dependencies/mcp_tmdb_server/production_wiring/browser_agent/internal/contract）→ **25 passed**；`ruff check`/`ruff format --check`/`mypy` 三文件全部通过。
- 端到端复现（只读，不重启服务）：`backend/.artifacts/probe_harness_tmdb.py` 用线上 `.env.local` 的 internal secret + 真实 owner/tenant 铸造双层 token，走与 Agent 完全相同的 `call_business_tool` → `decode_tool_envelope` → `validate_arguments` 路径，对运行中的 TMDB sidecar 调用 5 个工具全部通过（search/discover/work/season 0/episode 均返回真实 TMDB 数据并通过输出契约校验）。需重启 backend（`.\start_all.bat restart`）加载 `browser_agent.py` 修复后由 Agent 复测；TMDB sidecar 无需改动。

### 10.3 重启后复测核对（部署者反馈「还是报错」）

- 部署者截图对应的失败运行是 `run-5f67f4a0dbe345dfa2741d2f669ca146`（2026-12-02T16:01:36Z–16:02:53Z），早于 00:05 的修复与 00:12 的服务重启，属修复前旧运行；`run-journal.sqlite3` 与 `session-transcript.sqlite3` 中 16:12 之后无新 run/session 记录，说明该反馈并非重启后的新调用。
- 运行栈核验：backend/media/bangumi/tmdb sidecar/frontend 进程全部于 2026-12-02T16:12:10Z–16:12:20Z 启动（晚于 `browser_agent.py` mtime 16:05:18Z），加载的是修复后代码；`:18000` backend → `:8003/mcp` TMDB sidecar 链路健康（`/healthz` 200）。
- 只读探针复测（live sidecar，3 轮）：5 个工具 × 3 轮共 15 次调用全部 `ok=true` 且通过 `_OUTPUT_SCHEMA` 校验（含首轮曾偶发 `upstream_unavailable` 的 discover），确认 `invalid_tool_result` 不复现。
- 失败运行中另有 2 次 `tool_result.read` → `tool_result_not_found`：模型把 `artifact:sha256:...` 引用传入 `invocation_id` 槽；属输出无效被捕获后的模型恢复路径问题，非本次根因，未修改。
- 结论：`invalid_tool_result` 主问题已修复且有 live 侧车证据；最终 UI 复测需部署者在前端重发问题（未调用付费模型做自动化端到端）。TMDB 上游偶发不可用仍会以 `upstream_unavailable` 红行出现，属外部依赖。

### 10.4 第三次真实启用：`tmdb.discover` 参数组合被拒（`invalid_arguments`）

- 现象：部署者重启后在 UI 重发「调用tmdb」的运行 `run-31b324fa52cd4ec999b4f2474f4c6c80`（2026-12-03T00:36:22Z 创建）中，`tmdb.search`、`tmdb.work` 成功，但 `tmdb.discover` 失败 8 次（`invalid_arguments`，状态失败）；失败参数全部是 `category="variety"` + `media_type="movie"` 组合，成功调用均为 `variety` + `tv` 或省略 `category`。模型无法从错误中学习，反复重试同一非法组合，最终运行卡在一次模型调用上，由部署者手动取消。
- 根因：
  1. 模型可见描述未说明约束。`backend/src/harness_adapters/business/definitions.py` 的 `_tmdb_capability` 把 `summary` 直接拼入 description，`tmdb.discover` 原 summary 仅为「Discover TMDB movies and TV shows by country and category.」；sidecar `backend/src/otakuneko_backend/mcp/tmdb_tools.py` 的工具描述同样未说明。
  2. 服务端语义本应拒绝：`backend/src/otakuneko_services/tmdb.py:224-230` 对 `category` 除 `variety` 或 `media_type != "tv"` 的情况 `raise _invalid("invalid_category")`；该错误经 internal API 400 → `mcp/business_client.py:155` 映射为 `invalid_arguments`，再经 `harness_adapters/business/executor._safe_error_code` 归一化，模型只看到「The request arguments are invalid.」，拿不到字段级原因。
- 修复（2 处，均为描述文案；不改 schema 或校验语义，避免触发 `server_schema_changed`）：
  1. `backend/src/harness_adapters/business/definitions.py`：`tmdb.discover` summary 改为说明「`category: variety` 仅可与 `media_type: tv` 组合；movie 发现须省略 category」，并拼入模型可见 capability description；
  2. `backend/src/otakuneko_backend/mcp/tmdb_tools.py`：`tmdb_discover` 工具描述同步该约束（sidecar `tools/list` 可见）。
- 复验：
  - `backend/.artifacts/verify_tmdb_discover_guidance.py`（对 live sidecar，只读）：`tmdb_discover` + `tv`/`variety` → `ok=true`；+ `movie`/`variety` → `ok=false`（仍以 `invalid_arguments` 拒绝，契约与安全边界未削弱）；live `tools/list` 描述与 harness capability description 均含新约束。
  - 定向回归：`test_browser_agent_tmdb_tools.py` + `test_tmdb_mcp_capabilities.py` + `test_batch15_tmdb_agent.py` + `test_mcp_tmdb_server.py` → **17 passed**；`ruff check`/`ruff format --check` 两文件通过（纯文案变更，未重跑 mypy）。
  - 热重载：`OTAKUNEKO_DEV_RELOAD=1` 下保存即自动替换 backend 与 3 个 MCP sidecar 工作进程（`:18000`/`:8003`/`:8002`/`:18001` 监听 PID 均变化），live 服务无需手动重启。
- 待部署者确认：在 UI 重新让 Agent 调用 `tmdb.discover`；TMDB 上游偶发不可用仍可能以 `upstream_unavailable` 出现（外部依赖）。遗留改进项（非阻塞）：工具错误详情未透传给模型，模型只能看到归一的 `invalid_arguments`，重新决策能力弱；若要改进需调整 `_safe_error_code`/internal API 错误码映射，涉及错误语义变更，本次未做。

### 10.5 TMDB 封面「封面加载失败」：本机图床域名不可达与展示层兜底

- 工具链闭环：[10.4] 之后的真实运行 `run-4deacb03092349faba6f913165404d42`（session `session-8958c8c3e8a34df28a840f7716e19dc8`，2026-12-03T01:07:43Z 成功）4 次工具调用（tmdb.search、bangumi search_subjects、bangumi get_subject、本地媒体搜索）全部成功，回答引用 TMDB 评分，确认 `invalid_tool_result`/`invalid_arguments` 两轮问题均已修复。
- 现象：部署者反馈「现在 tmdb 源的图床渲染有点问题」，并确认界面表现为 TMDB 封面显示「封面加载失败」或空白占位。
- 根因（网络环境，非应用缺陷）：后端返回的 `poster_url` 全部为合规 `https://image.tmdb.org/t/p/w500/<path>.jpg`（run journal 中 664 个唯一 URL 均符合）；但该域在本机不可达——经 Clash 代理报 `SSL: UNEXPECTED_EOF_WHILE_READING`，直连 `WinError 10054`；DNS 解析为 `image.tmdb.org` CNAME → `tmdb-image-prod.b-cdn.net`（A 143.244.50.210），同一路径经 CDN 主机名可正常下载（HTTP 200，79660 字节）。Clash 规则有 `DOMAIN-SUFFIX,themoviedb.org,🔰 选择节点`，但没有 `tmdb.org`，`image.tmdb.org` 落入 `🐟 漏网之鱼`（当前为 DIRECT），故 TLS 握手被重置。
- 修复（展示层兜底，最小改动）：`frontend/src/components/media/MediaPoster.tsx` 在 TMDB 官方图床首次加载失败时，用同一 CDN 主机名 `https://tmdb-image-prod.b-cdn.net/<path>` 重试一次；若仍失败则维持原有「封面加载失败 + 重试」状态。不改后端 URL、响应契约或校验语义。
- 复验：`frontend` 下 `tsc --noEmit` exit 0、`eslint src/components/media/MediaPoster.tsx` exit 0；vitest 在当前沙箱因 Vite 配置加载触发 `spawn EPERM`（child_process 边界）无法启动，未新增/未运行单测，属环境限制而非代码失败；前端以 `NODE_ENV=development` + `pnpm dev` 运行，文件改动热更新，刷新页面即生效。
- 部署者侧可选根治：Clash 增加规则 `DOMAIN-SUFFIX,tmdb.org,🔰 选择节点`，或把「🐟 漏网之鱼」切换到节点；应用侧兜底不依赖该改动。

### 10.6 并行调用 `upstream_unavailable`：provider 每请求新建连接 + 3s 超时

- 现象：部署者在同一轮 Agent 中同时发起多个 TMDB/Bangumi 工具调用时，部分调用（尤其 `tmdb.discover`）在 3–5s 后失败 `upstream_unavailable`；单个调用则成功。
- 复现与根因：
  1. 直接并发访问运行中的内部 API：8 并发 `GET /internal/v1/tmdb/search` → 6/8 返回 `504 upstream_timeout`，并发 2 时全部 200，定位到 `TmdbService` 的 3.0s `wait_for` 超时；
  2. `backend/src/otakuneko_infrastructure/providers/http.py` 在未注入共享 client 时**每个请求都新建 `httpx.AsyncClient`**，并发时批量新建 TLS 连接（经本机 egress 代理）；用真实 Token 实测同一批 8 并发 `search_works`：per-request 模式耗时 4.5–9.2s（部分直接超时），共享连接池模式 0.7–1.2s 全部成功。
- 修复（三处，最小改动）：
  1. `backend/src/otakuneko_infrastructure/providers/http.py`：新增 `create_provider_http_client()`（统一 timeout/proxy/trust_env 配置并复用连接），`JsonHttpClient._send` 的兜底路径也使用该工厂；
  2. `backend/src/otakuneko_backend/http_api.py`：`create_app` 自行构建 services 时创建一个共享 provider client 注入 `build_services(provider_http_client=...)`，并在 lifespan 退出时 `aclose()`；
  3. `backend/src/otakuneko_backend/composition.py`：`TmdbService(timeout_seconds=5.0)`，使超时链为 capability 10s > sidecar read 8s > provider 5s。
- 回归：新增 `backend/tests/backend/integration/test_http_provider_client.py`（断言共享 client 注入且随 app 关闭）；`test_http_provider_client.py + test_http_tmdb.py + test_http_tmdb_agent_access.py` → 12 passed；`ruff check`/`ruff format --check` 四个文件通过；`mypy` http.py/composition.py/http_api.py 通过。
- 待部署者 `.\start_all.bat restart` 后复测 Agent 并行调用；Bangumi 等其它 provider 同样受益于共享连接池。



