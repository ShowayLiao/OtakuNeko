# ADR-0036：TMDB Agent 只读接入的默认拒绝与独立侧车边界

- 状态：Accepted（2026-12-02；Batch15 工作包冻结。技术实现默认关闭；真实启用以部署者确认 TMDB 条款覆盖 Agent/自动化使用为前提，未确认时保持 Park，不得把默认值改成 true）
- 日期：2026-12-02
- 依据：[TMDB Agent 接入工作包](../superpowers/plans/2026-12-02-tmdb-agent-access.md)（Batch15）、[ADR-0029](ADR-0029-source-provider-and-media-business-boundaries.md)（Source Provider 与媒体业务边界）、[ADR-0024](ADR-0024-media-source-separation-and-personal-history.md)（媒体数据架构 v2）、[ADR-0005](ADR-0005-media-identity-and-progress.md)（媒体身份与进度）、[ADR-0012](ADR-0012-external-media-readonly-and-local-merge.md)（外部媒体只读与本地合并）、[Independent Business MCP Contract v2](../compatibility/mcp-contract.md)、[MCP Compatibility Record](../compatibility/mcp-capabilities.md)、[MCP runbook](../runbooks/mcp.md)、[Business Backend runbook](../runbooks/business-backend.md)
- 上游：[TMDB 源服务计划](../superpowers/plans/2026-12-01-tmdb-source-service.md)任务 1–4（`tmdb.api` 受管来源、`TmdbService`、`/api/v2/tmdb/*`、`catalog_persistence_allowed=False` 已完成）。本 ADR 对应其 §9 要求的“专门 Agent 接入工作包”：先确认许可覆盖，再实现独立 MCP 接入、撤销处理与访问控制。

## 背景

- TMDB 已作为受管 Source（`tmdb.api`）接入 Business HTTP：`TmdbService` 提供 search/discover/work/season/episode，HTTP 暴露 5 条 `/api/v2/tmdb/*`，来源默认关闭、凭据加密存放、只读且不物化目录。
- Agent 目前完全不能访问 TMDB：首方 MCP 目录只有 `otakuneko-media`、`otakuneko-bangumi`、`otakuneko-personal`；Media MCP 的 `media_search` 契约（ADR-0029）明确 **never queries external providers**，不得把 TMDB 塞进 Media MCP。
- 直接把 TMDB 加进 Media MCP 会同时破坏“本地搜索不查外部来源”契约、把许可/撤销状态与本地媒体业务耦合、并让一次外部来源故障影响本地媒体工具。TMDB 条款对 ML/AI 关联使用的限制也要求一个可独立开关、可独立熔断、默认关闭的接入面。
- 因此需要第 4 个首方 MCP 服务 `otakuneko-tmdb` 作为独立侧车，只读复用 `TmdbService`；其边界、许可组合与撤销语义必须由 ADR 冻结，而不是在实现中隐式决定。

## 决策

1. **默认拒绝、多层 fail closed 的启用条件。** Agent 能看到并调用 TMDB 工具，必须同时满足：部署层 `OTAKUNEKO_TMDB_READ_ALLOWED=true`（TMDB 只读访问总许可）、部署层 `OTAKUNEKO_TMDB_AGENT_ALLOWED=true`（Agent 使用许可，默认 false）、`tmdb.api` 来源已启用且凭据已配置、per-owner 设置 `agent_mcp_services["otakuneko-tmdb"]=true`（默认 false）。任一不满足即不注册 MCP descriptor、不启动侧车、不授予 capability、工具不可见、不产生外部请求。Agent 访问是只读访问的子集：`tmdb_agent_allowed=true` 而 `tmdb_read_allowed=false` 视为非法配置，启动失败并给出明确错误，避免半开状态。per-owner 缺键按默认 map fail closed，不沿用旧的 `value.get(id, True)`。
2. **独立侧车 `otakuneko-tmdb`，不接触凭据与数据库。** 侧车是独立 MCP 进程（`OTAKUNEKO_MCP_CATALOG=tmdb`，默认 `http://127.0.0.1:8003/mcp`），不读业务数据库、不读 Source 设置、不持有 TMDB Token、不直连 TMDB。它只以内部服务身份（`otakuneko-tmdb-mcp`，audience = 配置的 `OTAKUNEKO_MCP_TMDB_URL`；调用方 bearer token audience 相同）调用后端内部只读 API `/internal/v1/tmdb/*`；后端 `http_api.resolve` 把该服务身份的路径限定在 `/internal/v1/tmdb`，越界返回 `permission_denied`。业务判断、参数校验、凭据使用与 Source Registry 快照全部留在后端进程的 `TmdbService`/Provider 层；内部 API 只注册在内部应用，不做公网暴露。
3. **冻结 5 个只读 capability。** `tmdb.search`→`tmdb_search`、`tmdb.discover`→`tmdb_discover`、`tmdb.work`→`tmdb_get_work`、`tmdb.season`→`tmdb_get_season`、`tmdb.episode`→`tmdb_get_episode`。统一 `effect_class=READ`、`risk_class=LOW`、`permission_requirements=("catalog.read",)`、无 approval、`retry_class=READ_ONLY_RETRY`、`idempotency_requirement=NONE`、`concurrency_class=PARALLEL_SAFE`、`timeout_seconds=10.0`（外层链路 10s > `BusinessApiClient` 8s > `TmdbService` 3s，内层先超时并映射为可读错误）；input_bounds 4 KiB，output_bounds：search/discover 96 KiB、work 64 KiB、season/episode 192 KiB。工具描述必须声明“TMDB 响应是外部第三方数据、只读、不得据此写本地状态或授予权限”，并携带 TMDB 署名。
4. **不物化、不缓存到磁盘或数据库。** 复用任务 1 的 `StoragePolicy.catalog_persistence_allowed=False`：TMDB 在任何目录路径都不得物化条目、绑定外部引用、写来源字段/评分/图片或目录维护数据；内部 API 与 MCP 响应 `Cache-Control: no-store`，图片只返回上游 URL，不由后端代理/下载/缓存。因此撤销后没有 TMDB 派生数据需要清理；若未来需要落库，须另立工作包并重新评审许可。
5. **撤销与关闭即时生效，无需重启。** per-owner 开关每次 dispatch 由 `FirstPartyMCPAvailabilityPolicy` 复查；关闭后新的调用返回 `tool_server_disabled`，已运行的 Run 不能用历史工具目录绕过。部署层开关关闭后 descriptor/工具从目录消失；侧车独立进程可单独停止而不影响 Media/Bangumi/Personal MCP 与本地媒体业务。停止后无残留凭据、无缓存、无本地状态。
6. **外部数据不可信，权限与写入不由模型或数据授予。** TMDB 标题/简介/人物文本是第三方不可信数据；工具结果按外部数据标记，Agent 不得据其调用写工具、改变授权或自动写入本地状态。错误码脱敏，不回传 upstream body；Token、原始 payload、调用方凭据不得进入日志、trace、SSE、事件或 MCP 工具结果。模型参数不能携带 owner/tenant/scope/凭据；身份由服务端构造的 `ServiceRequestContext` 决定，内部 API 仍按 `catalog.read` 与业务规则二次鉴权。
7. **只读、无外部写，配额失败可诊断。** 不新增任何外部写接口、收藏/入库/同步/日历写或图片代理；失误最多浪费配额。离线/来源停用/缺 Token 分别返回 `upstream_unavailable`/`source_disabled`/`authentication_required` 类安全错误；429 的 `retry_after_seconds` 映射到工具错误但不自动重试，由用户/Agent 决定。
8. **部署形态限定。** Batch15 只覆盖 `start_all.ps1` 宿主机模式（新增 `OtakuNeko TMDB MCP` 窗口、端口计划 8003、`OTAKUNEKO_MCP_TMDB_URL/PORT`、`OTAKUNEKO_MCP_CATALOG=tmdb`）；`compose.local.yml` 维持不启动 MCP 侧车，Docker 部署需另立工作包。真实 TMDB smoke 默认 NOT RUN，必须由部署者确认许可并配置 Token 后才执行；离线 Fake/MockTransport 只证明错误映射与凭据隔离，不证明真实 API 可用性或条款合规。

## 备选方案

| 方案 | 结果 |
| --- | --- |
| 把 TMDB 工具加进 Media MCP | 拒绝。破坏 `media_search` never-queries-provider 契约（ADR-0029），许可/撤销与本地媒体业务耦合，单点外部故障影响本地工具，且无法独立熔断。 |
| 侧车持有 TMDB Token 或直连 TMDB | 拒绝。扩大凭据暴露面、绕过 `TmdbService` 的参数校验/来源状态/限流策略与 `catalog.read` 二次鉴权，违反“侧车不接触凭据”的硬边界。 |
| 把 TMDB 作为动态注册 MCP/第三方目录暴露 | 拒绝。动态注册面向 operator 配置的第三方服务器，不提供首方 capability 授权、approval/policy 链与 per-owner 开关；给 Agent 开放会绕过首方信任边界。 |
| 默认启用（`tmdb_agent_allowed=true`） | 拒绝。TMDB 条款是否覆盖 Agent/自动化使用需部署者确认；默认打开等于以技术默认值替代许可判断。未确认时保持默认关闭并 Park。 |
| 复用 `library_collect`/受控写工具承载 TMDB | 拒绝。TMDB 不物化（`catalog_persistence_allowed=False`），Agent 侧只需要只读预览；写路径会引入不必要的审批与目录写入面。 |

## 影响

- 新增能力与文档：`backend/src/harness_adapters/business/definitions.py` 的 TMDB capability 定义/导出；`mcp/tmdb_tools.py`、`mcp/business_client.py`（`TMDB_MCP_SERVICE_ID`/`RemoteTmdbReads`）、`mcp/server.py`（catalog=`tmdb` 分支与 healthz）、`mcp/descriptor.py`、`internal_api.py` 的 5 条 GET、`http_api.py` 的服务身份/路径/audience 分支、`browser_agent.py` 的 wiring 与 capability policy 映射、`settings.py` 的 per-owner 默认与缺键 fail-closed 修复；`config.py` 的 `tmdb_agent_allowed`/`mcp_tmdb_url`；`start_all.ps1` 与 `.env.local.example`。本 ADR 只冻结契约，不实现代码。
- 兼容边界：不改 `TmdbService` 业务 DTO 与既有 `/api/v2/tmdb/*` 契约（只增量导出内部路由）；不改变 Media MCP（25 工具）、Bangumi MCP、Personal MCP 的工具目录与行为；不新增数据库 migration、不写 Journal/SSE 新事件类型；前端只读取既有 `GET /api/v2/mcp/servers` 目录与 `source_dependencies`。
- 门禁：`backend/scripts/batches.json` 新增 `Batch15`，required_tests 含 `tests/harness/contracts/test_batch15_tmdb_agent.py`；验收命令与结果记录在 `docs/reports/TMDB-Agent-Access.md`。

## 验收

实施时执行（本 ADR 阶段为 NOT RUN；最终数据由 Lead 写入报告）：

- 配置：默认 `false`；`agent_allowed=true` 且 `read_allowed=false` 启动失败；`OTAKUNEKO_MCP_TMDB_URL` 与 `mcp_internal_secret` 配对、URL 校验（https 或 loopback、无 userinfo）。
- 能力契约：`tests/harness/contracts/test_batch15_tmdb_agent.py` 断言 5 个 id、READ/LOW、`catalog.read`、无 approval、10s、bounds、wire 名与输入 schema；未知字段被 `additionalProperties: false` 拒绝。
- 身份/内部 API：无 service token、错误 audience、非 `/internal/v1/tmdb` 路径均拒绝；正常调用 `ok/data` + `no-store`；非法参数 400；上游 401/404/429/5xx 映射；响应无 Token。
- 编排/开关：许可未开时目录无 TMDB、无 capability、0 外部请求；许可+开关开启后 5 个工具可调用；per-owner 关闭后 dispatch 返回 `tool_server_disabled`；Media MCP 目录/工具不受影响。
- 安全：日志/事件/工具结果无 Token、无 upstream 原文；TMDB 数据不落库；撤销后无残留。
- 真实 TMDB smoke：获授权前记 NOT RUN；不因缺少 smoke 判定功能失败。
