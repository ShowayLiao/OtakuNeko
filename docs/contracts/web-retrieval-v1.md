# Web Retrieval Capability Contract v1.2

| 版本/路径 | 冻结值 |
| --- | --- |
| 契约版本 | `web-retrieval-v1.2`（`harness_core.contracts.web_retrieval.WEB_RETRIEVAL_CONTRACT_VERSION`） |
| Run 选项 | `UserInput.run_options["web_retrieval"]`，schema `web-retrieval-run-options-v1`（请求体只接受 `enabled:true`；`confirm_each_call` 仅旧客户端兼容解析，**不改变审批**） |
| 部署配置 schema | `web-retrieval-config-v2`（`otakuneko_backend.web_retrieval_deployment.WEB_RETRIEVAL_CONFIG_SCHEMA_VERSION`） |
| GUI 配置投影 | `GET/PATCH /api/v2/agent/web-retrieval/config`，`schema_version="2.0"` |
| 能力 | `web-retrieval` v1.0.0（`search`、`fetch`），Registry 仅在 Run 携带有效选项且服务端授权通过时投影 |
| 契约 fixture | `backend/tests/harness/fixtures/contracts/web_retrieval/` |
| 契约测试 | `backend/tests/harness/contracts/test_web_retrieval.py` |

## R1 修订记录（相对 v1）

1. **配置来自正式前端 + 加密持久化**：API Key 不再要求 `OTAKUNEKO_WEB_RETRIEVAL_API_KEY` 环境变量。用户在设置页提交后由服务端写入加密凭据表（AES-256-GCM），部署状态变更即时生效，无需重启、无需重新登录。
2. 手动模式逐次人工确认，自动模式交给现有审批模型，完全允许模式直接执行已授权操作。拒绝策略优先，保留逐次授权复核和 Run 联网开关。
3. **动态部署状态**：能力可见性与逐 Run 收窄读取部署存储的当前状态（未配置/已暂停/部署禁用/未授权）；恢复 Run 时重新计算，因此撤权、暂停、移除凭据立即生效。
4. **额度按实际外呼计数**：额度消耗绑定“确有外发尝试”的调用（成功或 `effect_started=true`）；Registry/Policy/审批拒绝、本地参数失败、额度拒绝不消耗额度。结果未知的外部调用消耗额度并进入人工对账。
5. **确定失败不进入对账**：发送前可证明未发出的失败（非法 URL、被拒目标、未配置、连接失败、发送前超时）必须携带 `effect_started=false`，保持普通失败；只有发送后不可判定才 `UNKNOWN_OUTCOME`。
6. **引用读取门**：`tool_result.read` 读取 web 结果正文前重新校验部署状态、主体授权与 Run 收窄，撤权后拒绝；空正文结果 `WebSourceCitation.read=false`，前端不得展示为已读取。
7. **GUI 配置投影升级为 v2 并新增 PATCH**：可配置参数暴露真实运行时消费者（默认搜索结果数、搜索/抓取超时、响应上限、单次模型调用的外呼与 URL 上限），保存后立即影响下一次工具调用。

## 1. 范围与安全不变量

1. **默认不通网。** 部署未配置/暂停/禁用/未授权时，Run 不投影 web 工具、不发外部请求、不出现错误文本污染无关行为。
2. **网页内容与模型输出不可信。** 标题、摘要、正文、链接、模型参数、Memory、ToolResult 均不能授予身份、权限或扩大作用域。
3. **Core 不联网、不持有明文凭证。** `harness_core` 只有契约、工具定义、确定性审批判定与错误投影；HTTP/凭据存储只在 Adapter 与 Host 业务层。
4. **统一审批、未知不重派、额度有界、正文凭据不落日志。** 四条底线不因批次或配置放宽。
5. **凭据静态加密。** API Key 只以密文落库，密钥文件自动生成（`<agent_data_dir>/credentials/web-retrieval.key`，0600）；事件、Trace、SSE、日志、Debug Capture、设置包、前端均不出现明文或密文。

## 2. Run 级开关（`run_options["web_retrieval"]`）

```text
web_retrieval = { enabled: true, confirm_each_call?: boolean }  # 旧客户端兼容
```

- 字段严格解析：未知字段、`enabled=false`、非布尔值均 `ContractValidationError`；关闭语义 = 省略该键。
- 服务端只信任 `enabled`。`confirm_each_call` 仍被解析以保持旧客户端字节兼容，但**不授予、不减少**任何 scope，也不改变审批；审批使用服务端核定的 Run 权限模式。
- HTTP `POST .../runs` 顶层白名单与 `run_options` 白名单接受 `web_retrieval`；非法值 400 `invalid_request`。

## 3. 授权与作用域

| scope | 语义 |
| --- | --- |
| `web.execute` | 允许本 Run 提议 `web.search` / `web.fetch` 并消耗额度 |
| `web.confirm` | 兼容既有授权快照，与 `web.execute` 成对存在，审批遵循 Run 权限模式 |

- `web_retrieval_granted_scopes(options, authorized=...)`：有效选项且服务端授权通过时恒返回 `{web.execute, web.confirm}`，否则空集。
- 授权链：部署未禁用（`feature_enabled`）→ 主体在此部署授权范围（`web_retrieval_principals` 为空表示本机 Owner，非空为白名单）→ 部署已配置且未暂停 → Profile/身份 `capability_allowlist` 含 `web-retrieval`。任一步失败即不可用，错误码 `web_retrieval_disabled` / `web_retrieval_not_authorized` / `web_retrieval_unconfigured` / `web_retrieval_paused`。
- 逐 Run 收窄只做交集：以上界（身份/Profile 的 allowlist 与 scopes）为最大集合，有效时才加入 web 能力与 scope；resolver 返回新对象或原对象，从不添加身份上界之外的能力。Run 创建会话、恢复 Run、重启恢复均重新执行收窄。

## 4. 工具契约（`web.search` / `web.fetch`）

- 定义由 `harness_core.tools.web_retrieval` 冻结（id/version/参数 schema/输出 schema/错误码/额度上限/超时上限）。
- 工具标识：`web-retrieval` v1.0.0，action `search`、`fetch`；两 action 同一 bundle，`effect_class=EXTERNAL_SIDE_EFFECT`、风险 `MEDIUM`、approval policy ref `web-retrieval-approval-v1`、reconciliation `MANUAL`、idempotency `REQUIRED`、重试策略 `NO_RETRY`。
- 输出上限：搜索结果 ≤ `MAX_SEARCH_RESULTS`；抓取正文预算由部署参数 `max_response_bytes` 控制（1 KiB–1 MiB）；超出字节上限拒绝响应，正文超过字符上限截断标记 `truncated=true`，完整正文进入 Artifact，模型只见预览，正文通过 `tool_result.read` 分页读取。
- 错误投影：`web.*` 错误码映射到既有 `ToolErrorCategory`（`web_invalid_url`/`web_blocked_target` → `VALIDATION`，`web_not_configured`/`web_quota_exhausted` → `BUDGET`/`AUTHORIZATION`，`web_provider_rejected` → `PROVIDER_ERROR`，`web_timeout` → `TIMEOUT`，`web_unknown_outcome` → ``UNKNOWN_OUTCOME``），retryable 恒 false。
- **`effect_started` 与 `explicit_rejection` 契约（Host ToolResult 通用字段）**：成功结果依通用 ToolResult 契约省略这两个字段，成功即证明已外发。失败或未知的网页调用显式标注是否已可能产生外部效果。`effect_started=false` = 发送前确定未发出（本地校验/策略/审批/额度/预发送连接失败），Host Executor 视作普通失败，不进入 `WAITING_RECONCILIATION`，不消耗额度；`effect_started=true` = 存在外发尝试（含发送后断流），默认按既有未知结果语义处理。供应商对已发送请求明确拒绝（如 HTTP 429）时，可信适配器同时标记 `explicit_rejection=true`：保留具体失败（不进入人工对账），但仍按一次外发尝试消耗额度，`retryable` 仍恒为 false。历史缺省值保守计数。
- 搜索结果的用户可见链接经 `web_fetch_display_url` 脱敏（去除 userinfo、query、fragment；仅 http/https 注册域）；网页标题/摘要/正文一律不可信，不得驱动链接自动加载。

## 5. 审批与权限模式

- 授权有效时网页审批策略返回 `ABSTAIN`，沿用通用审批路由。缺失执行授权或策略版本不匹配则拒绝。
- 批准绑定：approval 绑定 invocation id、arguments digest、Run、状态版本与过期时间；批准后执行前再次走 Registry/Schema/Policy 校验与恢复校验（`validate_checkpoint_authority` + `prepare_existing`）。
- 撤权/暂停/移除/换钥发生在批准之后：恢复或继续执行时重新收窄；已失去授权或工具已不可见的 Invocation **本地拒绝**（`REJECTED`、`error_category=AUTHORIZATION`、`effect_started=false`），旧批准置 `REVOKED`，不产生外部请求；Run 不因“可预期撤权”抛出身份恢复错误。
- 手动模式逐次人工确认，自动模式交给现有审批模型，完全允许模式直接执行已授权操作。拒绝策略优先，保留逐次授权复核和 Run 联网开关。

## 6. 额度与费用状态

| 限制 | 值 |
| --- | --- |
| 每次模型调用 外呼上限 | `min(部署参数 max_calls_per_run, MAX_RUN_EXTERNAL_CALLS=8)` |
| 每次模型调用 抓取 URL 上限 | `min(部署参数 max_fetch_urls_per_run, MAX_RUN_FETCH_URLS=4)` |
| 搜索结果上限 | `min(部署参数 default_search_results, MAX_SEARCH_RESULTS=10)` |
| 搜索超时 | 部署参数 `search_timeout_seconds`（1–30s，默认 10s，上限不超过契约 `MAX_TIMEOUT_SECONDS=30`） |
| 抓取超时 | 部署参数 `fetch_timeout_seconds`（1–30s，默认 20s） |
| 响应上限 | 部署参数 `max_response_bytes`（1 KiB–1 MiB，默认 512 KiB） |

- 计数事实来自持久化的 `ToolInvocation`/`ToolIntent` 与结果：**成功或 `effect_started=true` 的调用消耗额度**；fetch URL 槽位按实际派发的不同 URL 去重计数；额度拒绝返回 `web.quota_exhausted`、`effect_started=false`，不调用 inner。
- 尾随额度在重启后从 Journal 重建，不得多发；按 `(run_id, model_call_id)` 独立计数，保留旧参数名，Run 仍受通用预算约束。
- 计费状态：成功且有非空结果 → `billed`；成功但空结果/空正文/被过滤 → `unknown`（不得宣称未计费）；`effect_started=false` → `not_billed`；发送后断流 → `unknown`。

## 7. 失败语义与恢复

- 发送前确定失败：普通 `FAILED`，`effect_started=false`，无对账。
- 发送后断流/超时/未知：`UNKNOWN_OUTCOME`，`effect_started=true`，Run `WAITING_RECONCILIATION`，仅人工核对后恢复；恢复增量 0，不自动重试，不重复计费。
- 重启恢复：持久审批与 Invocation 按 `validate_checkpoint_authority` 校验可见能力定义；部署状态收窄不构成“能力定义漂移”；撤权后的 Invocation 按 §5 本地拒绝。
- 暂停/移除凭据：下一次 Run 创建返回 `web_retrieval_paused`/`web_retrieval_unconfigured`；进行中 Run 的恢复与本轮后续调用经由收窄与 read guard 即时失效。

## 8. 公开引用结构

- `WebSourceReference` schema `web-source-reference-v1`（`source_id`、`url`、`title`、`fetched_at`、`status`、`excerpt`、`read`）只由已提交 Run/Invocation/结果序号派生，网页内容无法自行构造。
- 展示投影（`project_run_web_citations`）输出 `WebSourceCitation`：`source_id`、`url`（脱敏）、`title`、`fetched_at`、`status`、`excerpt`、`read`；`read=true` 仅当对应抓取结果正文非空且完整提交，截断时还须有可读 Artifact；空正文一律 `read=false`。
- `unresolved_citation_count` 统计最终回答中形如 `web-[0-9a-f]{16}` 但不在已提交结果集合的引用；前端只对已提交来源渲染可点击链接，不使用模型文本构造 URL。

## 9. 契约测试与兼容

- 旧客户端：不带 `web_retrieval` 的 `RunRequest.to_dict()` 不新增键；带旧 `confirm_each_call` 的请求仍可解析，审批仍由 Run 权限模式决定。
- 契约测试覆盖：投影/关闭零投影、授权矩阵、严格解析、审批矩阵（三模式分别路由）、额度按外呼计数、`effect_started` 语义、撤权恢复拒绝、引用 read 规则。
- fixture 与冻结版本：`web-retrieval-v1.2` 与 v1 的差异仅在上表修订项；能力定义版本 `1.0.0` 不变。

## 10. 实施状态

WEB-P0–P5 实现已存在并被 WEB-R1 修订；WEB-R1 新增动态部署配置、加密凭据、PATCH API、实时生效、failed-before-send 与撤权/暂停即时性，并重建离线评测与反证。实现状态以 `docs/reports/` 中带日期的报告为准，不凭计划宣称通过。

## 11. 服务端接缝

### 11.1 部署配置与动态存储

- 正式链路：前端设置页 → `PATCH /api/v2/agent/web-retrieval/config` → 服务端加密存储（`web_retrieval_credentials`，AES-256-GCM，密钥文件自动生成 0600，可被 `OTAKUNEKO_WEB_RETRIEVAL_KEY` 显式覆盖）→ 下一次 Run/工具调用即时读取，无需重启后端、无需重新登录、无需手工环境变量。
- 部署表 `web_retrieval_deployments`：`deployment_id`（确定性 `wrd_`）、`tenant_id`、`owner_id`、`purpose`、`enabled`、`parameters_json`、`revision`、`credential_id`、`last_outcome_json`、`created_at`、`updated_at`；凭据表只存密文与元数据。
- 参数集合：`max_calls_per_run`（1–8）、`max_fetch_urls_per_run`（1–4）、`search_timeout_seconds`（1–30）、`fetch_timeout_seconds`（1–30）、`default_search_results`（1–10）；未知参数、越界、类型错误 400。
- 机密只在校验、解密（发送边界）时短暂存在；错误信息与日志只含对象 id 与安全错误码。
- 环境变量仅为部署级高级控制：`OTAKUNEKO_WEB_RETRIEVAL_ALLOWED`（默认 `true`，可整体禁用）、`OTAKUNEKO_WEB_RETRIEVAL_PRINCIPALS`（可选白名单，空=本机 Owner）、`OTAKUNEKO_WEB_RETRIEVAL_MAX_CALLS_PER_RUN`/`BILLED_PRINCIPAL`/`ESTIMATED_UNIT_PRICE`（无持久配置时的默认值与只读展示）。`OTAKUNEKO_WEB_RETRIEVAL_API_KEY` 不再是必需配置项，正常安装必须无需手工设置任何 WEB 环境变量。

### 11.2 HTTP 配置 API

- `GET /api/v2/agent/web-retrieval/config` 返回 `schema_version="2.0"`：
  `deployment{available, unavailable_reason, feature_enabled, owner_managed, configured, key_configured, enabled, paused, revision, updated_at, parameters{}, parameter_limits{}, max_calls_per_run, max_fetch_urls_per_run, max_search_results, last_outcome{status,error_code}, billed_principal, estimated_unit_price, credential_storage}`。
- `PATCH` 同路径（同源 cookie、本机 Owner `_can_manage_data_sources`、请求体白名单、256 KiB 上限、`_require_secure_credential_channel`）：
  body `{"expected_revision": int|null, "action": "save|pause|resume|replace_key|remove", "api_key": string|null, "parameters": object|null}`。
  语义：首次 `save` 必须带 API Key；已有配置仅更新参数时省略 `api_key`；`replace_key` 必须带新 Key；`pause`/`resume` 切换生效；`remove` 删除凭据并停止使用。成功返回最新视图。
  `expected_revision` 不匹配 → 409 `revision_mismatch`（响应含当前 revision）；未配置时 `resume`/`replace_key` → 409 `unconfigured`；已暂停时 `save`/`replace_key` → 409 `paused`（先 `resume`）；非本机 Owner → 403 `permission_denied`；部署禁用 → 503 `web_retrieval_disabled`；非法字段/值 → 400 `invalid_arguments`。
- 响应、事件、日志、Trace、Debug Capture 均不得包含 API Key 明文或密文；`last_outcome` 只含安全状态码（如 `web_provider_rejected`），不含 provider 响应正文。

### 11.3 Run 入口（`POST /api/v2/agent/sessions/{id}/runs`）

- `run_options` 白名单接受 `web_retrieval`；规范化结果写入 Run 创建时快照，Run 创建后不可变更。
- 携带开关时由服务端授权器依据**当前**部署状态与主体判定；失败 403，错误码为四态之一（含 `web_retrieval_paused`）。服务端不信任前端“可用”判断。
- 前端单次意愿仅作用于本次提交：请求发出后新消息不带旧意愿；重试必须复现同一幂等请求快照（含当时 run_options），不得把旧意愿带到新请求/新会话。

### 11.4 逐 Run 收窄与动态生效

- resolver 在创建会话上下文与恢复 Run 时读取当前部署状态并交集收窄；未通过则不投影能力与 scope。
- 暂停/撤权/换钥/移除后：新 Run 立即拒绝；恢复中的 Run 重新收窄；已批准但未执行的 Invocation 本地拒绝且批准作废；`tool_result.read` 的 web 正文读取同样复核（撤权后 0 字节）。

### 11.5 审批路由与额度

- `web-retrieval-approval-v1` 沿用 Run 审批模式；批准记录绑定 invocation/上下文摘要/过期时间；恢复时二次校验。
- 额度包装器从持久 Journal 读取同一模型调用已成功或 `effect_started=true` 的事实 + 当前调用尝试计数；fetch URL 预算按实际派发 URL 去重；额度拒绝为本地 `web_quota_exhausted`（`effect_started=false`）。
- 计费标签只做只读展示（`billed_principal`/`estimated_unit_price`），不参与真实计费判定。

### 11.6 引用投影与读取门

- transcript/GUI 的 `citations` 与 `unresolved_citation_count` 由已提交事实投影；已验证的 `read=false` 来源只标为摘要，未解析的来源仅显示计数，不生成链接。
- `tool_result.read` 校验 session/run/delegation/ownership/artifact 与 web 授权；跨主体读取拒绝；撤权后拒绝。

### 11.7 前端正式页面

- 设置路径：设置 → AI 与个性化 → 网页检索（`/console/settings/web-retrieval`）。
- 未配置首屏：API Key 输入（`type=password`、不回显、离开清除）+ 参数（高级项可折叠）+「保存并启用」+ 保存中/错误/冲突反馈；保存成功后收起 Key 展示，提供更换密钥、暂停使用、恢复使用、移除密钥、返回聊天；显示最近结果对应的 revision 与安全状态码。
- 聊天：网页检索开关仅在可用时出现；未配置时点击跳到真实设置页并可返回；发送请求只带 `web_retrieval.enabled=true`；会话内不缓存旧意愿。
