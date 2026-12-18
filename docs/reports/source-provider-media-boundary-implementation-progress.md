# Source Provider / Media Boundary 实施进度

更新时间：2026-11-26 12:55（Asia/Shanghai）
任务依据：`docs/plans/source-provider-media-boundary-implementation-contract.md`、`docs/reports/source-provider-media-boundary-architecture-audit.md`、`docs/adr/ADR-0029-source-provider-and-media-business-boundaries.md`

## 1. 当前状态

| 阶段 | 状态 | 说明 |
|---|---|---|
| P0 契约与基线 | PASS | 契约、ADR-0029、停用语义、工作树与测试基线已记录 |
| P1 配置/并发/快照/gate | PASS | R1/R2/R5/R6 修复并有定向测试 |
| P2 Bangumi 受管访问 | PASS | R3：REST 32 endpoints + 社区 HTML 均经 `BangumiLookup` 受管 transport；新增观测日志 |
| P3 Bangumi Service + MCP | PASS（生产装配已补） | 独立 `otakuneko-bangumi` 真实注册/发现/停用；Native 默认工具收敛为 6 个；启动脚本与内部 API 身份边界已接入（见 §3.1） |
| P4 Media 收缩 | PASS | R4：Media MCP 10 工具全部本地读取；`media_search` 2.0.0 local-only（public-only，私有经 library） |
| P5 前端与 Business API | PASS | 本地/Bangumi 在线/Archive 分来源；候选加入收藏；前端不再调用旧联合搜索 |
| P6 动态能力发现与权限 | PASS（生产装配已补） | 四状态分离；`source_dependencies` 后端生成 + 测试；Run 内每次调用重查；两个 sidecar 的 service/caller audience 分离并有测试 |
| P7 清理与门禁 | PASS | 旧 Native HTTP 实现删除；新增 Provider/Repository 依赖门禁；Fake Provider 扩展验证已有 |
| P8 回归与报告 | PASS（有如实限制） | 后端 1067 passed；装配补正前全量 1 failed（既有）/25 skipped；补正后全量 5 failed（1 既有 + 4 并行工作流并发改动）/1067 passed；前端 434 passed；typecheck/lint/build 通过 |

最终报告：`docs/reports/source-provider-media-boundary-implementation-report.md`。

## 2. 实施起点（P0 记录）

- 仓库：`.`；分支 `refactor/unified-tool-registration`；HEAD `6493055 test(harness): add G2-H runtime acceptance and close plan docs`。
- 工作树含 500+ 尚未提交/未跟踪条目，混合本任务与并行工作流（session/title、business jobs、archive、features、checkpoint 2.6 等）。未执行 `git reset`/`git clean`，未丢弃用户成果。
- 测试环境：`backend/` 下 `uv sync --locked`；解释器 `backend/.venv/Scripts/python.exe`（Python 3.13.5）。前端 `frontend/`，`pnpm`（本机 11.0.9；`package.json` 声明 10.15.1，corepack 锁定版本因网络失败未验证）。
- PostgreSQL：`OTAKUNEKO_TEST_POSTGRES_DSN` 未配置，相关用例 SKIP / NOT RUN；不得把 SQLite 通过表述为两种数据库通过。

## 3. 已完成事项与主要改动

### P0

- 新增 `docs/plans/source-provider-media-boundary-implementation-contract.md`、本进度文档；新增 `docs/adr/ADR-0029-source-provider-and-media-business-boundaries.md`。
- 更新 `ARCHITECTURE.md`：Provider/Source 分离、动态配置快照与串行发布、单次查询快照、Media 搜索与平台查询分离、Bangumi 平台边界、Feature 不依赖外部状态。
- 基线测试：20 个相关文件 138 passed / 1 failed（既有 approval transition）/ 2 skipped；前端 2 文件 13 tests PASS。

### P1（R1/R2/R5/R6）

- `SourceSettingsService` 的持久化配置经 schema 校验后进入候选 `ProviderConfig`；部署锁定项优先；`base_url` 仍受固定 origin 校验（Fake transport 验证）。
- `ProviderRegistry` 发布路径在进程内串行：读取 → 校验 → 构建候选 → revision CAS 持久化 → 原子发布；候选构建/持久化失败不发布；发布异常从持久化状态重建。
- 单次业务查询固定一个 `RegistrySnapshot`；每个尚未派发的外部调用仍检查当前 Source gate（快照不是权限快照）。
- `bangumi.account` 有独立 gate：`AccountSyncService` 不再仅按 `provider_id=bangumi` 判断；每页请求前重查；停用不等同解绑/删除本地状态。
- 定向测试：`test_provider_registry_sources.py`、`test_provider_settings.py`、`test_provider_api_source_settings.py`、`test_bangumi_source_split.py`、`test_data_source_switch.py`、`test_account_credentials.py`。

### P2（R3）

- `bangumi.api` 迁入受管 `BangumiLookup.request_readonly_endpoint`（32-endpoint allowlist、method/参数/大小/超时/固定 origin 约束）；`bangumi.reviews` 迁入 `request_community_page`（固定 bgm.tv origin、HTML 解析、页数/长度限制）。
- 旧 `BangumiApiAdapter`、`BangumiReviewsAdapter`、`bangumi_agent_tools.py` 已删除；`backend/src` 中不再存在自建公网 HTTP Client 的 Native 路径。
- 新增观测：`otakuneko.provider_access` logger 记录 `source_id/operation/outcome/duration_ms/response_bytes/error_code`，不记录 header/body/凭据；`test_provider_access_observability.py` 3 项通过。

### P3

- `otakuneko_services/bangumi.py`（`BangumiService`）：source 状态、在线/Archive 搜索、详情、32-endpoint API 与社区评论；显式来源、实时 gate、真实 freshness/dataset_version。
- 独立 `otakuneko-bangumi` MCP：`bangumi_api` (`bangumi.api` 1.0.0) + `bangumi_reviews` (`bangumi.reviews` 1.1.0)，经 trusted internal Business API → Bangumi Service；独立 server id、目录发现、启停、owner/scope、每次 dispatch 重查。
- Native 默认 bundle 收敛为 6 个通用能力；旧 Native Bangumi 默认注册移除。

### P4（R4）

- Media MCP 10 工具保持只读；`media_search` capability 2.0.0：移除 `policy`，只查本地 Catalog。
- 本地搜索可见性维持 HEAD 契约：目录搜索 public 本地条目，私有经 `library_list`/`library_history`（`MediaReadService.search(include_private=False)`）。
- 保留 `MediaCollectionService.collect`、`CatalogService.materialize_external_ref`、`refresh_media_if_stale`；同步/合并不依赖 MCP。
- 旧 `/api/v2/catalog/search` 仅作为有界兼容入口保留，Media MCP 与新前端不再调用。

### P5

- 前端查询分工：本地 `GET /api/v2/catalog/local-search`、Bangumi `GET /api/v2/bangumi/search` / `/api/v2/bangumi/subjects/{external_id}` / `/api/v2/bangumi/sources`、候选加入收藏 `POST /api/v2/library/collect`。
- Collections「查找作品」提供「本地目录 / Bangumi 在线 / Bangumi Archive」来源选择，各来源独立 loading/empty/error/partial，旧请求迟到响应不覆盖新结果；外部候选用稳定外部身份查看详情，服务端确认物化后才切换到本地 `media_id`。
- 数据源页面按 provider 分组展示公开 API / 账户 API / Archive 的启停、连接检测、授权、数据集状态；MCP 页面展示实际注册的第一方/第三方服务。

### P6

- 四状态分离（Provider Registration / Source Availability / Account Authorization / MCP Exposure）。
- `GET /api/v2/mcp/servers` 对 `otakuneko-bangumi` 返回只读 `source_dependencies`：注册、启停、数据集就绪、每工具可用性（`available|partial|unavailable`）与原因。
- 两个在线 MCP 工具只依赖 `bangumi.public`；Archive-only 时显示不可用（Archive 离线能力由 Business API 明确表达，不伪装为 MCP 在线查询）。
- 已运行 Run 的后续调用重查 MCP/Source/授权状态；停用返回结构化错误而非历史目录放行。

### P7

- 清理旧 Native Bangumi HTTP 路径（见 P2），旧联合搜索降为兼容入口。
- 新增架构门禁：`providers/**` 只依赖业务 Port 模块；`repositories.py`/`*_repository.py` 不得 import 外部 HTTP 客户端。
- 依赖测试 `pytest tests/backend/architecture/test_dependencies.py tests/harness/architecture/test_core_dependencies.py` → 10 passed。
- 显式代码注册维持（R7 非缺陷）；未引入第二 Registry/凭据库/万能 Provider 接口。

### P8

- 文档：`ARCHITECTURE.md`；`docs/compatibility/mcp-capabilities.md`、`mcp-contract.md`、`service-contracts.md`、`frontend-protocol.md`；`docs/runbooks/mcp.md`、`catalog.md` 均按实际实现补充 local-only 搜索、Bangumi MCP、Source 依赖与 API 分工。
- 前端：`frontend/eslint.config.mjs` 忽略本地临时目录 `.tmp/**`（此前 lint 失败来源为 git-ignored 的 scratch 脚本，非产品代码）。
- 报告：`docs/reports/source-provider-media-boundary-implementation-report.md`（23 节，含实际命令与限制）。

### P3/P6 生产装配补正（2026-11-26 12:55）

复查「插件与 MCP」页面时发现一个真实缺口：Bangumi MCP 的代码、能力定义、in-process 测试都存在，但**生产/本地启动从未装配它**，且内部 API 只放行 Media MCP 身份。补齐内容：

- `backend/src/otakuneko_backend/mcp/business_client.py`：新增 `BANGUMI_MCP_SERVICE_ID = "otakuneko-bangumi-mcp"`，`mcp/server.py` 按 `OTAKUNEKO_MCP_CATALOG=bangumi` 选用该服务身份。
- `backend/src/otakuneko_backend/http_api.py` `_build_internal_routes`：按 sidecar 建立 service→caller audience 映射（Media→`OTAKUNEKO_MCP_INTERNAL_URL`，Bangumi→`OTAKUNEKO_MCP_BANGUMI_URL`）；未知服务身份 403；Bangumi 服务身份只可访问 `/internal/v1/bangumi/*`（最小权限）；caller token 必须属于对应 sidecar 的 audience。
- `start_all.ps1`：新增 `$bangumiMcpUrl`/`$bangumiMcpPort`（默认 `http://127.0.0.1:8002/mcp` / `8002`，可由 `OTAKUNEKO_MCP_BANGUMI_URL`/`OTAKUNEKO_MCP_BANGUMI_PORT` 覆盖）、Bangumi 端口检查、导出 `OTAKUNEKO_MCP_BANGUMI_URL`、步骤号改为 `[0/6]`–`[6/6]`、新增 `[5/6]` Bangumi MCP 启动窗口（`OTAKUNEKO_MCP_CATALOG=bangumi`）与 TCP 等待、完成提示列出两个 MCP。脚本为 UTF-8 BOM，PowerShell 语法解析 0 错误。
- 新增测试 `backend/tests/backend/integration/test_mcp_bangumi_production_wiring.py`：内部 API 身份矩阵（Media 正常读取；Bangumi 通过认证后在 Bangumi 路由得到参数错误；跨 sidecar caller audience → 401；Bangumi 访问本地 media 路由 → 403；缺少 service identity → 401）与目录发现（配置 `OTAKUNEKO_MCP_BANGUMI_URL` 时 `GET /api/v2/mcp/servers` 出现 `otakuneko-bangumi` 且带 `source_dependencies`；未配置时不出现）。
- 文档：`docs/runbooks/mcp.md` 补充第二 sidecar 的配置、启动顺序与内部 API 双凭据/最小权限说明。

说明：此前 progress/report 中「Bangumi MCP 真实注册可调用」指 in-process 装配与测试路径；生产启动装配自本次补正后才成立。真实进程级启动验证因本机前端端口被 winnat 保留段占用（3000/3100 EACCES）未执行，记为 NOT RUN。

## 4. 实际测试结果（真实执行）

后端（`backend/`，`uv run --locked`）：

| 命令 | 结果 |
|---|---|
| 全量（生产装配补正前）`pytest -q -p no:cacheprovider --basetemp=.artifacts/pytest-p8-final2 tests/backend` | **1 failed, 1067 passed, 25 skipped, 1 warning in 440.42s**，exit 1。唯一失败为既有 `test_mcp_dynamic_agent_flow.py::test_registered_mcp_tool_runs_end_to_end_with_approval_and_persists`（approval `approved -> pending` 既有基线失败，任务开始前即存在）。25 skipped = PostgreSQL 未配置 + SQLite 性能 gate |
| 全量（生产装配补正后，并发工作流同时改动 harness）`pytest -q -p no:cacheprovider --basetemp=.artifacts/pytest-p8-sidecar-final tests/backend` | **5 failed, 1067 passed, 25 skipped, 1 warning in 468.85s**，exit 1。分诊：1 项为上述既有 approval 基线失败；4 项来自并行 personal-memory/browser-agent 工作流在运行窗口内的未提交改动（`browser_agent.py` 于 12:38 新增第 7 个原生 capability `personal.memory.propose`，导致 `test_browser_agent_bangumi_tools.py` 的六项断言失败；同批改动涉及 tool 事件 payload 与 `personal_memory_tools.py`，导致另外 3 项 session/tool 测试失败）。本任务文件在该轮未被这些测试触达；本任务定向套件全部通过（见下行） |
| 定向（mypy 修复后）13 个相关文件 | 130 passed，exit 0 |
| `test_data_source_consistency.py` + `test_mcp_internal_harness.py` | 3 passed，exit 0 |
| `test_provider_access_observability.py` + `test_bangumi_readonly.py` + `test_account_credentials.py` | 35 passed，exit 0 |
| `test_mcp_bangumi_production_wiring.py` | 2 passed，11.44s，exit 0（新增；内部 API 身份矩阵 + 目录发现） |
| `test_mcp_bangumi_production_wiring.py` + `test_mcp_internal_harness.py` + `test_mcp_production_path.py` + `test_mcp_directory_api.py` | 18 passed，45.01s，exit 0 |
| architecture + harness architecture | 10 passed，0.87s |
| `ruff check src` | All checks passed，exit 0 |
| `mypy src` | 22 errors / 8 files，全部在并行工作流既有文件（business_jobs/archive/repositories 等，mtime 早于本任务）；本任务文件 0 errors |

前端（`frontend/`）：

| 命令 | 结果 |
|---|---|
| `pnpm exec vitest run` | 49 files / 434 tests PASS，28.25s |
| `pnpm run typecheck` | exit 0 |
| `pnpm run lint` | exit 0（5 warnings，0 errors） |
| `pnpm run build` | exit 0 |

## 5. 技术决策

1. **`source_dependencies` 两工具只依赖 `bangumi.public`**：`bangumi_api` 是在线 REST、`bangumi_reviews` 是社区 HTML；Archive 离线查询由 Business API 的 `BangumiService.search/get_detail` 提供并显式标注来源，不由 MCP 工具伪装。补充单元测试固化该映射。
2. **Media MCP `media_search` 保持 public-only**：HEAD 既有 tracked 测试 `test_mcp_internal_harness.py` 明确「私有媒体经 library_list，catalog 搜索为空是契约」；新写的 consistency 测试原断言与既有契约冲突，已按实际契约修正（HTTP owner 搜索含私有，MCP 搜索 public-only、私有经 library_list）。
3. **旧联合搜索保留为有界兼容入口**：前端与 Media MCP 均不再调用，P7 复查确认无新代码依赖；不提前删除可能仍被仓库内既有调用使用的 API。
4. **观测不记录敏感内容**：只记录来源、操作、结果、耗时、响应字节与错误类别，不记录 header/body/token。
5. **并行工作流失败不归入本任务**：approval transition、session title 波动、mypy 既有错误均按证据分类记录，不在本任务范围修改。

## 6. 已知限制与未验证事项

- 真实 Bangumi API / OAuth / Archive 下载未对真实网络运行（沿用 Fake transport/隔离数据库；真实 smoke NOT RUN）。
- PostgreSQL 未配置：相关契约/迁移用例 SKIP，不得宣称已验证。
- 1 个既有失败用例（approval transition）未修，属 Core 并行工作流。
- `mypy src` 的 22 个既有错误未修（非本任务文件）。
- 浏览器真实 E2E 未运行；前端以 vitest/typecheck/lint/build 验证。
- `pnpm` 声明版本 10.15.1 未通过 corepack 验证（网络失败），本机 11.0.9 执行。

## 7. 下一阶段入口

- 若继续：修复既有 approval transition 失败与并行工作流的 mypy 错误；配置 PostgreSQL 与真实 Provider smoke；运行浏览器 E2E；清理 `backend/.artifacts` 与 `backend/otakuneko-agent-e2e-*` 等测试残留目录。
- 本任务不再新增功能；最终报告已生成。

## 8. 增量：搜索入口默认接入新数据源（A 方案，2026-12-03）

用户确认「先 A 后 B、Agent 工具面暂不动」后实现 A：新增/启用的在线来源在「查找作品」来源下拉与聊天「搜索动画」兜底中自动出现，不再逐源硬编码。

- 后端（`CatalogService`）：新增 `GET /api/v2/catalog/lookup-sources`（`lookup_sources`）与 `GET /api/v2/catalog/lookup-sources/{source_id}/search`（`search_source`）。目录由 Provider Registry 动态投影 `kind=online_api` 且含 `lookup_search` 的已启用源（`source_id`/`provider_id`/`label`/`priority`/`media_types`/`entity_kinds`/`catalog_persistence_allowed`/署名）；检索把 `ProviderSearchRequest`/`ProviderSearchPage` 无损投影为统一 DTO，**不做多源合并、不做服务端联合搜索**（ADR-0029），`query` 1–200、`limit` 1–50，未知/无能力/停用源分别返回 `unknown_source`/`provider_capability_unavailable`/`provider_disabled`。
- 前端：`frontend/src/services/v2/catalog.ts` 增加目录与检索服务方法及类型；`FindWorksPanel` 保留 local/bangumi/tmdb 富分支，目录中未被覆盖的在线源以 `external:<source_id>` 动态追加并渲染通用结果（只读源不提供收藏）；`SearchBar` 兜底源改为目录首个 `catalog_persistence_allowed` 在线源（Bangumi 保留 `bangumi/search` 与 `freshness`，其它源走通用检索，聊天引用仍先 `materialize`）。
- 验证：新增 `backend/tests/backend/contracts/test_lookup_sources.py` 6 用例 → **6 passed**；`tests/backend/contracts` 全量 → **182 passed / 1 pre-existing failed / 7 skipped**（`test_user_settings.py::test_agent_mcp_toggle_updates_only_the_selected_first_party_service` 的期望值未包含既有 worktree 引入的 `otakuneko-personal`/`otakuneko-tmdb`，与本次改动无关）；`ruff check`/`ruff format --check` → exit 0；前端 `tsc --noEmit`、`eslint` → exit 0。`vitest` 在本沙箱因 Vite `spawn EPERM` 未能运行（NOT RUN）；本地运行栈当前不可用（09:24:55 整栈重启后端口无监听），HTTP 端点 smoke 与浏览器验收为 NOT RUN。
- 已知限制：B（服务端聚合搜索）未实施，需新契约/ADR 与产品确认（含 TMDB 署名/只读、Bangumi archive 差异、去重排序、限流与 token 预算）；前端来源展示文案沿用目录 `label`，未标注 label 的未来 Provider 回退显示 `provider_id`。
