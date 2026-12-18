# B2 — MCP / 适配器平台批次 Review

- 日期：2026-11-23
- 审查人：b2-mcp-platform（team task-2）
- 分支：`refactor/unified-tool-registration`，HEAD=`6493055`，审查对象为全部未提交工作区改动（tracked 用 `git diff -- <path>`，未跟踪新文件直接读，删除文件用 `git show HEAD:<path>`）
- 范围：`backend/src/harness_adapters/**`、`backend/src/harness_host/**`、`backend/src/otakuneko_backend/**`（含 `mcp/**` 动态注册子模块）、`backend/migrations/{sqlite,postgresql}` 新增迁移、`backend/tests/**` 新增测试、`docs/**` 本次变更、`backend/scripts/mcp_*_fixture.py`
- 方法：只读审查（read/grep/glob/`git diff`/`git status`）。按纪律**未**运行完整 pytest / `uv sync` / 构建；门禁结论以 Lead 实际运行为准，本报告给出静态根因与可复核证据。
- 级别定义：P0=安全绕过/数据丢失/契约破坏/主路径错误；P1=现实可触发缺陷（含阻断 CI 的真实回归）；P2=非阻塞问题与建议。

## 总体结论

**P0 = 0，P1 = 2，P2 = 13。**

本批次的 MCP 动态注册主干实现质量较高，核心信任边界成立：

- 第三方 MCP 注册只允许**本机 owner**通过浏览器 API 触发，写路由强制同源检查（`require_write`），读路由也必须通过 owner 归属校验；响应一律 `Cache-Control: no-store`，错误体只含稳定错误码，不回显请求数据、不返回凭证。
- bearer token / 自定义 header / OAuth client secret / OAuth access·refresh token 全部经 AES-256-GCM 加密后写入 `mcp_credentials`，密钥来自 `OTAKUNEKO_MCP_CREDENTIAL_KEY` 或独立密钥文件；日志中只出现脱敏后的错误码（未发现任何明文 token 日志路径）。
- 出站连接对 endpoint 做 scheme/host/port/路径校验与 DNS 解析后地址分类（metadata/私网/link-local/loopback/非 global 拒绝，`follow_redirects=False`），**allowlist 层面的 SSRF 防护实际生效**；但"解析后校验"与"httpx 自行二次解析"之间存在 DNS rebinding TOCTOU（P1-1）。
- 动态工具与静态/operator MCP 使用不同命名空间（动态 `mcp_`、静态 provider `mcp.`），合并注册表静态优先、动态仅在 `mcp_` 前缀时兜底；动态工具一律 `EXTERNAL_SIDE_EFFECT / HIGH risk / approval_policy_ref`，策略层必然要求人工审批，未发现可静默执行或越权路径。
- 四份新迁移（sqlite 0013/0014、postgresql 0012/0013）语义对应一致，采用"追加新版本号"方式，已有库可顺序升级；未发现列丢失或升级断链。主要遗留是展示层/文档层的工具数量漂移与少量跨库类型差异（P2）。

合并前建议修复 **P1-1**（安全）与 **P1-2**（CI 红），其余 P2 可记录后排期。

## 关键问题逐条判断

### (1) OAuth token / client secret 存放与日志泄漏

**结论：未发现 P0/P1 级泄漏。** 加密与访问控制设计成立，遗留为清理与运维类 P2。

- 加密：`backend/src/otakuneko_backend/mcp/credentials.py:205-257`（encrypt/decrypt，AES-256-GCM，带 key_version 与 nonce）；`oauth_store.py:127-134` 中 client secret/token 的凭证 ref 均为 `mcpoauthsec_/mcpoauthcred_ + sha256(server_id)[:20]`，payload 加密落库。
- 密钥：`credentials.py:74-85` 优先 `OTAKUNEKO_MCP_CREDENTIAL_KEY`，否则 `<agent_data_dir>/browser-agent/mcp-credential.key`（`credentials.py:142` 以 `os.open(..., 0o600)` 创建）。
- API/日志脱敏：`mcp/api.py` 所有错误响应只回稳定码；`oauth_flow.py`/`remote_discovery.py` 抛出的 `message/detail` 不含 token/header 值；未发现记录 Authorization/access_token 的日志语句。
- P2：删除 OAuth server 时 client secret 密文残留；Windows 下 `0o600` 仅置只读位；PKCE `code_verifier` 明文入库；多进程 refresh 竞态。

### (2) remote discovery/executor 的 SSRF 与 allowlist 是否真的生效

**结论：allowlist/私网拒绝在代码路径上实际生效，但不能称为"完整 SSRF 防护"——存在 DNS rebinding TOCTOU（P1-1）。**

生效部分（可复核）：

- `backend/src/harness_adapters/business/transport.py:242-290`：非空、≤2048、无控制字符/空白、仅 http/https、拒绝 userinfo（`credentials_in_url`）、拒绝 query/fragment、端口范围；**明文 http 仅 loopback**；IP 字面量直接分类。
- `transport.py:340-389 resolve_and_validate`：`getaddrinfo` 后对**所有**返回地址分类；非 loopback 目标走 `_validate_public_address`（`transport.py:191-229`：云 metadata、unspecified、loopback、link_local、multicast、reserved、private 默认拒绝、非 global 拒绝）。
- `transport.py:433-438`：连接前先 `validate_endpoint_url` + `await resolve_and_validate`；`transport.py:453-458` `AsyncClient(..., follow_redirects=False)`，杜绝 3xx 跳转到内网。
- `remote_discovery.py:348-359`：发现阶段 `asyncio.timeout` + 工具数/schema 字节/描述集字节上限；错误只映射稳定码。
- 生产默认不允许私网：`backend/src/otakuneko_backend/http_api.py:903-920` 调用 `build_mcp_runtime(config=..., database=...)` 未开 `allow_private_network`，`runtime.py` 默认 False（全仓 grep `allow_private_network` 无 HTTP/env 开关）。

缺口（P1-1，详见下节）：校验与实际 TCP 连接使用同一 hostname 的**两次** DNS 解析，httpx 未绑定到已校验 IP。

### (3) 动态注册与静态工具注册的冲突 / 覆盖 / 越权

**结论：未发现冲突覆盖或越权。** 命名空间隔离 + 静态优先 + 强制审批 + owner/namespace 双重校验成立。

- 命名空间：动态 capability id 一律 `mcp_` 前缀（`harness_host/mcp_composition.py:25-34`、`otakuneko_backend/mcp/ids.py:26,41-62`）；静态/operator MCP 走 `mcp.`（`harness_adapters/mcp/provider.py`）。`mcp_*` 尾部通配授权（`harness_core/contracts/execution.py:439-452`）只匹配动态 id。
- 合并：`mcp_composition.py:85-111` 静态优先、动态兜底，两者 capability id 不重叠；`server.py` 注册的 10 个业务只读工具与动态工具分属不同 server，不存在同名覆盖。
- 越权：`catalog_service.py:229-262` 对每个动态工具校验 `server.owner_id != context.authorization_subject_ref/principal_id` → `tool_registration_unknown`；`resolve_mcp_call`（`:281-314`）在执行前重查 revision/enabled/status/descriptor hash。
- 审批：`catalog_service.py:152-167` 动态定义固定 `EffectClass.EXTERNAL_SIDE_EFFECT / RiskClass.HIGH / approval_policy_ref="mcp.third_party.default.v1"`；`harness_core/policy/approval.py:14-24` 与 `policy/authorization.py:39-61` 决定了这类定义**必然**进入 `require_approval`，`tools/executor.py:133-166` 在未获批时不会执行。审批 API 存在（`agent_http_api.py:730,875`；`http_api.py:2509-2583`）。
- 授予：`browser_agent.build_browser_agent` 仅在存在动态工具时把 `mcp_*` 加入 `capability_allowlist`（`browser_agent.py:388-393`），非默认 composition 不授予（`http_api.py:1007-1021`）。
- 仅 P2 设计取舍：动态工具 `permission_requirements=()`（`catalog_service.py:161`），委托运行的 scopes 不会进一步限制动态工具，只靠审批与 owner 归属（建议文档写明）。

### (4) sqlite / postgres 两份新迁移是否语义一致、能否升级已有库

**结论：一致，可升级。** 详见"迁移与文档一致性"；无 P0/P1，仅 P2 类型差异与保留策略问题。

- sqlite `0013_sources_events_jobs.sql` ↔ postgresql `0012_sources_events_jobs.sql`：同一批表/列/CHECK/索引，仅方言类型不同（JSON/TIMESTAMPTZ/BOOLEAN/UUID vs TEXT/INTEGER）。
- sqlite `0014_mcp_dynamic_registration.sql` ↔ postgresql `0013_mcp_dynamic_registration.sql`：7 张 MCP 表同构。
- 升级路径：`repository_sets.migrate()` 要求版本从 0001 连续、校验 name+sha256、按序执行；本次新增文件位于两方言**各自序列尾部**（sqlite 0001..0014、pg 0001..0013），未插入旧版本号中间；已有库（sqlite user_version 12、pg 12）追加 0013/0014（0012/0013）即可。
- 迁移文件内注释无分号（`^\s*--.*;` 无命中），与 `sql.split(";")` 执行器兼容。

## P0

无。

判定依据：未发现可绕过认证/授权/审批的路径，未发现凭证/令牌明文外泄，未发现迁移丢列或不可逆升级错误，未发现主路径逻辑错误。

## P1

### P1-1 DNS rebinding TOCTOU：连接未绑定已校验 IP（安全）

- 位置：`backend/src/harness_adapters/business/transport.py:436-438`（解析校验）→ `:453-459`（httpx 自行按 URL hostname 再解析并连接）
- 证据：

```python
# transport.py:433-438
    endpoint = validate_endpoint_url(url, allow_private_network=allow_private_network)
    ...
    await resolve_and_validate(
        endpoint.host, endpoint.port, allow_private_network=allow_private_network
    )
# transport.py:453-459
    async with AsyncClient(
        headers=request_headers,
        timeout=timeout,
        follow_redirects=follow_redirects,
        ...
    ) as http_client:
        transport = streamable_http_client(url, http_client=http_client)
```

  校验用 `getaddrinfo` 一次性解析，而实际连接由 httpx/httpcore 按原始 URL 再解析一次；两次解析之间攻击者权威 DNS 可返回不同地址。docstring `transport.py:238`（"DNS-classified ... right before the socket is opened"）与 `transport.py:419`（"against a pinned endpoint"）宣称的语义强于实现。
- 攻击路径（谁能发什么请求、越过什么校验、得到什么）：
  1. 攻击者提供一个公网 HTTPS MCP 服务（或诱导用户注册其域名），并控制该域名的权威 DNS，TTL 设为 0。
  2. 本机 owner 在集成页执行 `POST /api/v2/mcp/servers/probe` 或 `POST /api/v2/mcp/servers`（`http_api.py:2225-2253` 的 owner/same-origin 校验通过，因为请求确由本机 owner 发起）。
  3. 第一次解析返回攻击者公网 IP，`_validate_public_address` 通过；随后 httpx 第二次解析返回 `127.0.0.1`、`10.x`、`169.254.169.254` 等地址，服务端把 MCP `initialize`/`tools/list`（含路径由注册者任意指定的 URL path，`validate_endpoint_url` 不限制 path、端口任意）POST 到内网/本机服务。
  4. `follow_redirects=False` 只防 3xx，不防 DNS 层重绑定。攻击者可借此做内网可达性探测/向无 Host 校验的内网端点写入请求头与 JSON-RPC body；探测/发现结果可经工具目录或错误码回显给攻击者（部分响应还能进入 `tools/list` 结果）。
  5. 该路径与业务内部 Media MCP 共用 `open_mcp_client`，但 loopback 目标本身允许，故修复不能简单收紧 loopback。
- 影响：本机/内网 SSRF 原语；在"用户主动注册第三方 MCP server"这一现实场景下可被恶意 MCP 服务利用。缓解因素：需要本地 owner 主动注册攻击者域名，且出站 https 能解析该域名；不构成免交互远程攻击。
- 级别理由：现实可触发、绕过"已校验地址"这一安全不变量，定 P1（未直接造成凭据外泄/远程代码执行，故未定 P0）。
- 建议修复：把连接钉在 `resolve_and_validate` 返回的 IP 上（自定义 httpx transport 以 IP 建连，同时保留 `Host` 与 TLS `server_hostname`/SNI），或在连接建立后读取 `getpeername()` 复核其属于已校验集合；同步把 `transport.py:238/419` 的 docstring 措辞改为与实现一致。

### P1-2 测试共享夹具未随能力目录扩张更新，4 个 Batch12 in-process MCP 测试真实回归（阻断 CI）

- 位置：
  - 生产期望：`backend/src/harness_adapters/business/definitions.py:383-385`（`BUSINESS_READ_CAPABILITIES` 由 `_CAPABILITY_WIRE_SCHEMA_PAIRS` 派生，本次新增 `otakuneko.library_query`/`library_stats`/`library_history`/`media_batch_get` 四个 capability，总数 6→10；`media_search` 增加 `policy` 参数，见 `definitions.py:120-123`）。
  - 生产校验顺序：`backend/src/harness_adapters/business/client.py:73-90`——先 name 集合相等（`:77-79` → `server_directory_changed`），后 schema 比对（`:85-90` → `server_schema_changed`）。
  - 测试夹具漂移：`backend/tests/harness/integration/test_batch12_mcp_read.py:97-228 _server()` 仍只注册 6 个工具（`media_search` 在 `:121-146`，且**未加 `policy` 参数**；缺 `library_query`/`library_stats`/`library_history`/`media_batch_get`）。
  - 断言位置：`test_batch12_mcp_read.py:499`、`:521`、`:563` 期望 `ToolStatus.SUCCEEDED`，`:594` 期望 `error_code == "server_schema_changed"`。
- 证据（Lead 复现 + 静态确认）：`_check_tool_directory` 第一步就因 6≠10 抛 `server_directory_changed`，因此前三例实际得到 `FAILED`；第四例 `schema_drift=True` 也只改 `library_list.status.max_length`，name 校验先失败，仍返回 `server_directory_changed`，无法到达 schema 分支。
- 影响：`tests/harness` 全量 16 failed 中这 4 个是真实回归（非环境；其余 11 个为 `NO_PROXY`/`[::1]` 环境问题），使 CI 门禁为红；同时本次新增 4 个 capability 的 in-process 路径零覆盖。生产实现本身一致，不影响生产运行时正确性。
- 修复（二选一）：
  1. 在 `test_batch12_mcp_read.py:_server()` 补注册 4 个新工具，并给 `media_search` 增加 `policy: Annotated[str | None, Field(max_length=32)] = None`（形状照 `otakuneko_backend/mcp/tools.py:47-64`）；`schema_drift` 用例保持只改 `library_list` schema。
  2. 若这 4 个 capability 实际由其它 server 提供，则从 `BUSINESS_READ_CAPABILITIES`/`_CAPABILITY_WIRE_SCHEMA_PAIRS` 移除并同步 `tools.py`。
- 生产侧一致性已核对（见"迁移与文档一致性"末节）：`otakuneko_backend/mcp/tools.py` advertise 的 10 工具 schema 与 `definitions.py` WIRE 映射逐字段一致，未发现第二个漂移点；前端（`frontend/src/lib/activityTimeline.ts:76`）与 `mcp_dynamic_fixture.py` 等演示夹具使用合成工具，无需同步 `media_search.policy`。

## P2

1. **删除 OAuth server 遗留 client secret 密文。** `backend/src/otakuneko_backend/mcp/registration_store.py:519-535` 只删 `record.credential_ref` 对应凭证与 server 行；`mcp_oauth_clients` 行由 FK 级联删除，但 `OAuthStore.save_client` 另存的 `mcpoauthsec_<sha256(server_id)[:20]>` 凭证（`oauth_store.py:127-134`）无 FK，清理函数 `OAuthStore.delete_client`（`oauth_store.py:282-287`）全仓无调用者。影响：删除/重建 OAuth server 后密文残留（需 DB+密钥才能利用，但违背"删除即清理"预期）。建议在 `McpRegistrationService.delete_server` 中调用 `oauth.delete_client(server_id)`。
2. **Windows 下密钥文件权限语义弱于注释。** `backend/src/otakuneko_backend/mcp/credentials.py:142` 创建时 `0o600`，但 `:161-165` 注释承认 Windows `chmod` 只切换只读位、ACL 由父目录决定；密钥文件位于 `<agent_data_dir>/browser-agent/`（`credentials.py:84`），与业务 DB 同目录树。影响：同机其它用户若可读该目录即可同时获取密钥与 DB 密文。建议文档/启动检查明确要求数据目录 ACL 收紧。
3. **PKCE `code_verifier` 明文入库。** `backend/migrations/sqlite/0014_mcp_dynamic_registration.sql:135,152`、`postgresql/0013_mcp_dynamic_registration.sql:132,149` 中 `code_verifier` 为 TEXT 且仅校验长度；`oauth_store.get_transaction` 原样返回。影响：短 TTL（600s）内 DB 读取者可获得 verifier，但仍需同事务里的 authorization code 才能兑换，风险有限。建议评估是否需要与 client secret 同级的加密处理，或在文档中说明该取舍。
4. **OAuth refresh 多进程竞态。** `oauth_flow.py:180,510-544` 使用进程内 `dict[str, asyncio.Lock]` 串行化刷新；多 worker/多进程部署时同一 refresh token 可能被并发轮换、互相失效。影响：单进程当前部署不受影响，多 worker 下会出现 `oauth_reauth_required`。建议文档标注单进程约束，或改为 DB 行锁/单飞。
5. **`mcp_run_tool_snapshots` 无保留策略。** `catalog_service.py:402-428` 每个 run 首次可见性计算即保存一行；`registration_store.py:653 prune_run_snapshots` 全仓无调用者，且表无过期列（sqlite 0014 / pg 0013）。影响：长期运行无界增长。建议由启动/定时任务按 `keep_after` 调用 `prune_run_snapshots`。
6. **sqlite/postgres 迁移 TEXT vs UUID 语义差异（潜在）。** sqlite `0013` 中 `personal_business_events.entity_id/operation_id`、`sync_runs.run_id`、`business_jobs.job_id`、`catalog_datasets.dataset_id` 为 TEXT；pg `0012` 为 UUID，代码经 `otakuneko_infrastructure/database.py` 的 `id_value` 转换（PG 侧对非 UUID 会正则提取嵌入 UUID）。当前唯一写入方均使用 uuid4 字符串（`otakuneko_services/business_events.py:139` 等），不触发；但跨库测试若传入非 UUID 字符串会出现 SQLite 接受、PG `DataError` 的分歧。建议在 repository 层统一要求 UUID 或在迁移文档中明确。
7. **`(job_kind, provider)` 部分唯一索引对 NULL provider 不生效。** `backend/migrations/sqlite/0013_sources_events_jobs.sql` 与 pg `0012` 中该唯一索引为 `WHERE status IN ('queued','running')`，但 `business_jobs.find_active_job(job_kind, provider)`（`backend/src/otakuneko_infrastructure/business_job_repository.py`）允许 `provider=None`；SQL 唯一索引对 NULL 不约束。影响：provider 为空的任务可并发创建多个 active job（两库行为一致但约束语义弱）。建议改用 `COALESCE(provider,'')` 生成列/表达式索引或应用层加锁。
8. **两份兼容文档的工具数量自相矛盾。** `docs/compatibility/mcp-contract.md:77,79` 仍写 "six read-only media tools"/"All six"；同批 `docs/compatibility/mcp-capabilities.md:27` 已写 "现暴露 10 个只读工具" 并列出新增工具。影响：读者/调用方对目录预期不一致。建议更新 mcp-contract §9 为 10 工具并补 relations/broadcasts 之外新增的 4 个工具。
9. **动态注册与凭据密钥的运维/契约文档缺失。** `docs/runbooks/mcp.md` 全文无 `OTAKUNEKO_MCP_CREDENTIAL_KEY`（仅 `docs/plans/2026-11-23-mcp-dynamic-registration-contract.md:87,99` 出现）、无动态注册 API（probe/create/update/delete/refresh/authorize/revoke）说明；`docs/compatibility/service-contracts.md:644,649` 与 `docs/compatibility/mcp-capabilities.md:43` 只描述既有 `GET /api/v2/mcp/servers` 与 resources 代理。影响：运维无法按文档生成/轮换/恢复凭据密钥，前端/第三方也不知道新增写接口。建议补 runbook 小节与 service-contracts 的 MCP 动态注册端点表（含 owner 限定、同源要求、审批语义）。
10. **OAuth 类型下 probe/create 的"空工具成功"语义。** `registration_service.py:356-385 probe_candidate`：auth_type=oauth 时只做匿名发现，即便端点无需认证也返回 `tools=()` 的成功结果；`:389-418 create_server` 对 OAuth 一律持久化 `status="reauth_required"`/空工具/`last_error_code="authentication_required"`。影响：用户选 OAuth 但服务端本不要求认证时会得到误导性状态。建议 probe 返回 `auth_required` 标记并区分"需要 OAuth"与"发现成功但未授权"。
11. **`expected_descriptor_hash` 为死字段，执行前不向远端复核 schema。** `backend/src/harness_adapters/business/remote_executor.py:75-85` 定义并在 `catalog_service.resolve_mcp_call` 填充，但执行器从未使用（全文件无第二处引用）。影响：与"远端工具定义变更后拒绝执行"的契约意图不完全一致（目前只靠调用方传入的 registry hash 与本地记录比对）。建议要么在 call 前比对远端 `tools/list` hash，要么删除字段并明确契约。
12. **委托运行 scopes 不限制动态工具。** `catalog_service.py:152-167` 动态定义 `permission_requirements=()`，`authorization.py` 的 missing_scope 检查因此对该类工具恒通过；委托运行只要拿到 `mcp_*` 授予即可调用 owner 注册的外部 MCP（仍需审批）。属设计取舍，但建议在 ADR/契约中写明"动态第三方工具仅由审批与 owner 归属约束，不受委托 scopes 限制"。
13. **`allow_private_network` 生产不可达，内网 MCP 无开启方式。** `http_api.py:903-920` 未传该参数，`runtime.py` 默认 False，全仓无 config/env 开关；契约文档 `docs/plans/2026-11-23-mcp-dynamic-registration-contract.md:258` 只把它写成"扩展点"。影响：内网/loopback（非本机）MCP server 无法注册，用户无自助路径；功能边界未文档化。建议补显式配置项（默认关闭+启动警告）或文档明确"仅支持公网 HTTPS 与 loopback"。

## 迁移与文档一致性

### 迁移映射与升级路径

| 方言 | 文件 | 内容 | 状态 |
| --- | --- | --- | --- |
| sqlite | `backend/migrations/sqlite/0013_sources_events_jobs.sql` | 重建 media_source_values/media_ratings/media_images/remote_snapshots/merge_selections/merge_decisions；remote_snapshot_items 加列；新建 personal_business_events/sync_runs/business_jobs/catalog_datasets + 索引 | 未跟踪新文件，追加在 0012 之后 |
| sqlite | `backend/migrations/sqlite/0014_mcp_dynamic_registration.sql` | 7 张 MCP 动态注册表（servers/credentials/server_tools/catalog_state/run_tool_snapshots/oauth_clients/oauth_transactions）+ 部分唯一索引 | 未跟踪新文件，序列尾部 |
| postgresql | `backend/migrations/postgresql/0012_sources_events_jobs.sql` | 与 sqlite 0013 同语义（PG 类型/单表 ALTER 代替重建） | 未跟踪新文件，追加在 0011 之后 |
| postgresql | `backend/migrations/postgresql/0013_mcp_dynamic_registration.sql` | 与 sqlite 0014 同构 7 表 | 未跟踪新文件，序列尾部 |

- `backend/src/otakuneko_infrastructure/repository_sets.py:21-24` 优先读源码树 `backend/migrations/<dialect>`，否则读包内目录；`:33-35` 无迁移即报错；`:59-63` 禁止"数据库版本高于应用支持"并校验已应用版本的 name+sha256。四份新文件均在序列尾部，不存在插入旧版本号导致的 checksum 冲突；已有库按序追加执行即可升级。
- sqlite 重建表使用 `foreign_keys=False` 事务 + 结束后 `PRAGMA foreign_key_check`，无外键悬挂；PG 侧改用 `DROP/ADD CONSTRAINT` 与 `ALTER`，语义等价。
- 迁移文件内注释无分号（grep `^\s*--.*;` 无命中），与 `sql.split(";")` 逐语句执行兼容。

### 语义差异（均为 P2 级，不阻塞升级）

- JSON/TIMESTAMPTZ/BOOLEAN/UUID 与 TEXT/INTEGER 的方言映射由 `backend/src/otakuneko_infrastructure/database.py` 的 `json_value/date_value/id_value/_bool(dialect)` 适配；`date_value` 在 PG 返回 datetime、sqlite 返回字符串，比较逻辑依赖统一 ISO 格式（`oauth_store._format_instant` 保证微秒定宽，字典序=时间序），当前使用点一致。
- UUID vs TEXT 的潜在写入差异见 P2-6；`provider IS NULL` 唯一索引缺陷见 P2-7。

### 文档一致性

- 工具数量：`docs/compatibility/mcp-contract.md:77,79`（"six"/"All six"）与 `docs/compatibility/mcp-capabilities.md:27`（"10 个"）矛盾，也与 `otakuneko_backend/mcp/tools.py` 实际 10 工具不一致 → P2-8。
- 运维：`docs/runbooks/mcp.md` 已更新 10 工具与 `OTAKUNEKO_MCP_INTERNAL_SECRET`，但缺 `OTAKUNEKO_MCP_CREDENTIAL_KEY` 与动态注册 API → P2-9。
- 契约宣称：`transport.py:238,419` docstring 的 DNS/`pinned endpoint` 表述强于实现 → 与 P1-1 一并修正。
- 生产 advertise 一致性（本报告新增核对）：`backend/src/otakuneko_backend/mcp/tools.py:40-229` 中 10 个工具的名称与参数边界（`media_search.policy` ≤32、`library_query` statuses≤5/tags≤32/rating 0..10/media_types≤8/时间≤64/limit 1..100/after≤512、`library_history` media_id≤128/after_sequence≥0/limit 1..100/event_types≤16、`media_batch_get` 1..50×1..64）与 `harness_adapters/business/definitions.py:100-340` 的 WIRE schema 逐字段一致，未发现第二个漂移点；唯一不一致是测试夹具（P1-2）。前端与演示夹具无需同步 `media_search.policy`。

### 门禁/测试 triage 记录（Lead 要求，写入本报告）

`tests/harness` 16 failed 中，11 个为 `NO_PROXY` 下 `[::1]` 代理解析环境问题（非本批实现缺陷）；**4 个 in-process MCP 失败为真实回归，判定 P1**（见 P1-2），根因是 `test_batch12_mcp_read.py:97-228` 的共享夹具未随 `definitions.py` 能力目录扩张而更新，而非生产实现错误；另 1 个失败属其它批次/其它原因，不在 B2 判定范围。修复 P1-2 后该 4 例应在不改变生产代码的前提下转绿。

## 未覆盖区域

- **前端**：`frontend/` 的动态注册/授权 UI（添加 MCP、OAuth 跳转、状态展示、审批交互）未做代码审查，仅核对了 `activityTimeline.ts` 标签无需同步。
- **真实第三方 OAuth provider 互通**：只用 `backend/scripts/mcp_oauth_fixture.py` 与测试夹具验证，未对真实 provider（issuer 严格相等、`resource` 参数、token_endpoint_auth_method 兼容性、远端 refresh 轮换行为）做实测。
- **PostgreSQL 实库升级**：迁移语义为静态比对 + 执行器代码审查，未在真实 PG 实例上执行 0012/0013；`DataError`/部分索引行为需门禁环境验证。
- **动态 MCP 工具端到端运行时**：未实际启动后端跑通"注册→发现→run 内审批→tools/call→结果截断/artifact"全链路（Lead 统一门禁覆盖）。
- **`backend/src/otakuneko_backend/dataset_api.py`、`provider_api.py`、`provider_directory.py`**（本次新增/修改的数据源管理 API）：只 grep 了 `permission_denied→HTTP` 映射，未做鉴权/所有权/输入校验专项审查。
- **通知 watcher 运行时**（`notifications.py`）：仅代码审查，未验证真实 server 的 `tools/list_changed` 推送、退避与连接清理。
- **静态 operator MCP registry**（`OTAKUNEKO_MCP_SERVERS_FILE`）与动态注册的同进程共存/热加载未运行验证。
- **门禁命令本身**（pytest/ruff/mypy）未由本 review 执行，见总体结论的说明。
- **范围 F 未做同深度专项审查**：`harness_adapters/model/chat_completions.py`（流式/缓存/错误映射与重试）、`conversation_search.py`（权限范围）、`state/{inmemory,sqlite}.py`（一致性）只做了 diff 级阅读，未发现本次改动新增的越权/契约破坏迹象，但未逐路径验证；本批重点为 A–D（OAuth/SSRF/注册冲突/迁移）与 E（HTTP 面）。若需覆盖 F，建议另开定向 review 或由门禁测试补齐。

## 自检记录（随机抽 5 条 file:line 复核）

以下引用均已用 read 复核原文，非凭记忆：

1. `backend/src/harness_adapters/business/transport.py:433-459` — 确认 `resolve_and_validate` 后以 `url` 构造 `AsyncClient`/`streamable_http_client`，未绑定 IP（P1-1）。
2. `backend/src/harness_adapters/business/client.py:73-90` — 确认先 name 集合校验（`:77-79` `server_directory_changed`）再 schema 比对（`:87-90` `server_schema_changed`）（P1-2）。
3. `backend/src/otakuneko_backend/mcp/registration_store.py:519-535` — 确认 `delete_server` 只删 `credential_ref` 对应凭证与 server 行（P2-1）。
4. `backend/src/harness_adapters/business/definitions.py:383-385` — 确认 `BUSINESS_READ_CAPABILITIES` 由 capability 对派生（本次 6→10）（P1-2）。
5. `backend/src/otakuneko_backend/mcp/catalog_service.py:152-167` — 确认动态工具 `concurrency_class=SERIAL`、`permission_requirements=()`、`approval_policy_ref=MCP_APPROVAL_POLICY_REF`（P2-12 与审批判断）。
6. 补充复核：`backend/tests/harness/integration/test_batch12_mcp_read.py:121-146`（media_search 无 `policy`）与 `:499/:521/:563/:594` 断言（P1-2）；`docs/compatibility/mcp-contract.md:77,79` 与 `mcp-capabilities.md:27`（P2-8）。
