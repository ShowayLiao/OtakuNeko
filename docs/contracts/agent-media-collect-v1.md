# Agent Media Collect Contract v1（Proposal）

本契约草案冻结 **Agent 发起的外部媒体候选收藏（Media Collect）contract version 1.0**。它是 [ADR-0034](../adr/ADR-0034-agent-media-collect.md) 的接口冻结稿：为新受控写工具 `library_collect` 固定身份、授权、审批、幂等、错误与验收语义。当前状态为 **Accepted（2026-12-01，契约冻结；ADR-0034 已接受）**，实现状态 **【implemented】**（2026-12-04 落地，见 §9 实现与验收记录）。后续变更需显式修订（v2 或显式字段扩展）；未列入本契约的行为不受保护。

| 版本/路径 | 冻结值（草案） |
|---|---|
| Capability id / version | `otakuneko.library_collect` / `1.0.0` |
| MCP tool name | `library_collect` |
| MCP catalog 组成 | 25 tools = 10 read + 2 internal Library sync + 13 controlled local writes |
| 内部 Harness grant | `library.collect` |
| 映射到的业务 scope | `library.read`、`library.write` |
| `internal_scope` | `library.collect` |
| 审批 policy ref | `library-collect-v1` |
| Effect / Risk | `WRITE` / `MEDIUM`（2026-11-30 用户确认，见 §10） |
| Timeout | `60.0` 秒 |
| Retry / Idempotency / Concurrency | `NO_RETRY` / `REQUIRED` / `SERIAL` |
| 输入 / 输出 schema | 本契约 §3（fixture `backend/tests/harness/fixtures/contracts/agent_media_collect_v1.json`） |
| 契约测试 | `backend/tests/harness/contracts/test_agent_media_collect.py` |
| 实施状态 | 【implemented】2026-12-04：Media MCP 写工具、Harness capability/identity、内部路由与 in-process/remote adapter 已落地 |

依据：[ADR-0034](../adr/ADR-0034-agent-media-collect.md)、[ADR-0024](../adr/ADR-0024-media-source-separation-and-personal-history.md) 决策 6、[ADR-0029](../adr/ADR-0029-source-provider-and-media-business-boundaries.md) 决策 5、[Media MCP 契约](../compatibility/mcp-contract.md) §9.2/§10、[业务服务契约](../compatibility/service-contracts.md) §16.3/§16.8。

## 1. 范围与非目标

**范围。** 定义 Agent 通过 Media MCP 调用“把一条外部平台候选（例如 Bangumi `work`）物化并加入本人 Library”的单一工具契约。语义与浏览器 `POST /api/v2/library/collect` 完全一致，复用同一业务用例：

```
外部身份 (provider, entity_type, external_id)
  → CatalogService.materialize_external_ref(...)      # 服务端 Provider 查询 + 受信物化，按外部 ref 幂等
  → LibraryService.add(media_id, personal fields, request_key)  # 个人 Library 写入，按 request_key 幂等
  → CollectedMedia { media_id, library_item_id, reused_media, materialization, completeness, item }
```

对应实现：`backend/src/otakuneko_services/media_collection.py:46-91`（用例）、`backend/src/otakuneko_services/catalog.py:830-954`（物化）、`backend/src/otakuneko_services/library.py:313-420`（Library 写入）、`backend/src/otakuneko_backend/http_api.py:3397-3421`（HTTP 同一用例）。

**非目标。**

- 不新增物化器、不改变 `materialize_external_ref` 的检索/仲裁/持久化规则，不开放 `catalog.maintain`、`catalog.local.write` 或 `source_id` 固定。
- 不允许模型提供标题、封面、来源元数据、URL 或 `fallback_title`；不创建“无外部身份的本地媒体”（`local_media_create` 继续 deferred）。
- 不做 refresh、批量导入、账户同步、远端写、远端评分/评论；不改 `media_search` 的本地只读语义。
- 不改变 Run、Journal、审批、Identity、预算语义；不新增 error category。
- 前端无改动（HTTP collect 与前端引用物化流程已存在）。

## 2. 术语

| 术语 | 含义 |
|---|---|
| External Entity Ref | `(provider, entity_type, external_id)` 三元组，`media_external_refs` 的唯一身份；`provider` 如 `bangumi`/`tmdb`，`entity_type` 是 **Provider 外部类型**（`bangumi` 用 `subject`，`tmdb` 用 `movie`/`tv`），不是 catalog DTO 的实体种类（如 `work`/`series`）。 |
| Materialization | 以服务端 Provider 查询结果（或可信快照标题）创建/复用本地 Catalog Media 并绑定 external ref；按外部身份幂等，不接受客户端元数据。 |
| Collection | 在物化得到本地 `media_id` 后，把该媒体以指定观看状态写入 owner 的 Library，并写个人业务历史 `library.added`。 |
| Grant | 独立、可审计的内部 Harness 授权字符串，只能由 internal Harness token 携带；映射为业务 scope 并作为 `internal_scope` 参与幂等 reservation。 |
| Replay | 同一 `request_key` 与同一请求 digest 的重放；返回业务服务已持久化的结果，不产生新行。 |

## 3. 工具契约

### 3.1 工具标识

| 项 | 值 |
|---|---|
| tool name | `library_collect` |
| capability id | `otakuneko.library_collect` |
| capability version | `1.0.0` |
| action_id | `write` |
| effect / risk | `WRITE` / `MEDIUM` |
| permission requirement | `("library.collect",)` |
| timeout | `60.0` 秒（物化含事务外 Provider 查询；与 `library_add` 的 15.0s 不同，理由见 ADR-0034） |
| retry / idempotency / concurrency | `NO_RETRY` / `REQUIRED` / `SERIAL` |
| approval policy ref | `library-collect-v1` |
| input / output bounds | `64 KiB` / 默认 `MAX_TOOL_OUTPUT_BYTES` |

描述文本（建议，冻结后作为工具 description）：

> Collect one external media candidate (for example a Bangumi work) into the owner's local Library: the server resolves the external provider identity, materializes the candidate into the local catalog through the trusted provider lookup when it is not present yet, and adds it with the requested watch status. `provider`, `entity_type` and `external_id` come from a read-only platform search tool (for example `bangumi_api`); they are not a local `media_id`. Confirm the candidate through that read-only search before collecting; this is a usage requirement, not a server-side check. `entity_type` is the provider's own external entity type as reported by that search tool (bangumi: `subject`; tmdb: `movie` or `tv`); do not substitute catalog entity kinds such as `work` or `series`. Use `library_add` when a local `media_id` already exists. Every call requires explicit user approval. Generate a new `request_key`; reuse the same key only when retrying this exact collect.

### 3.2 输入 schema（strict，`additionalProperties: false`）

```json
{
  "type": "object",
  "properties": {
    "provider":    {"type": "string", "minLength": 1, "maxLength": 64,
                    "description": "External provider id, for example bangumi."},
    "entity_type": {"type": "string", "minLength": 1, "maxLength": 64,
                    "description": "Provider external entity type, for example subject (bangumi) or movie (tmdb)."},
    "external_id": {"type": "string", "minLength": 1, "maxLength": 256,
                    "description": "Provider-native identity, for example a Bangumi subject id."},
    "status":      {"type": "string", "maxLength": 32, "default": "planned",
                    "description": "planned, in_progress, completed, on_hold or dropped."},
    "rating":      {"anyOf": [{"type": "integer", "minimum": 0, "maximum": 10}, {"type": "null"}]},
    "notes":       {"anyOf": [{"type": "string", "maxLength": 16384}, {"type": "null"}]},
    "tags":        {"anyOf": [{"type": "array", "items": {"type": "string"}}, {"type": "null"}]},
    "request_key": {"type": "string", "minLength": 1, "maxLength": 128,
                    "description": "Caller-generated idempotency key for this collect attempt."}
  },
  "required": ["provider", "entity_type", "external_id", "request_key"],
  "additionalProperties": false
}
```

字段约束与既有实现对齐：`(provider, entity_type, external_id)` 长度上限与 `catalog._valid_ref` 一致（`backend/src/otakuneko_services/catalog.py:1562-1567`：64/64/256）；`status`/`rating`/`notes`/`tags` 与 `library_add` 一致（`backend/src/harness_adapters/business/definitions.py:501-564`）；`request_key` 与全部写工具一致（1..128）。所有字段均为 **model 输入**，不携带权限事实；owner/tenant 只来自可信 `ExecutionContext`。

### 3.3 输出（成功）

复用 `CollectedMedia`（`backend/src/otakuneko_services/media_collection.py:31-39`）的服务层字段，但在 MCP 边界裁剪为下述投影：不原样透出 HTTP 201 `item` 中的 `tenant_id`/`owner_id`/`notes`/`source`/`media_title_source` 等内部或私有字段；`library_item` 使用与 `library_add` 完全相同的 `library_item_payload` 投影（`backend/src/otakuneko_services/media_reads.py:107-110`）。字段固定为：

```json
{
  "media_id": "…",
  "library_item_id": "…",
  "reused_media": false,
  "materialization": "created",
  "completeness": "complete",
  "library_item": { "…": "与 library_add 相同的 library_item 投影" }
}
```

| 字段 | 类型 | 语义 |
|---|---|---|
| `media_id` | string | 物化/复用后的本地 Catalog media id。 |
| `library_item_id` | string | 本次（或重放）的 Library item id。 |
| `reused_media` | bool | `materialization.created` 的反值：本地已有同一外部身份的 Media 时为 `true`。 |
| `materialization` | `"created"` \| `"existing"` \| `"minimal"` | 本次物化结果；`minimal` 表示仅以可信快照标题建的最小 Media（HTTP 缺省不产生，保留兼容）。 |
| `completeness` | string | 上游实体的 completeness，原样投影（如 `complete`/`partial`/缺失）。 |
| `library_item` | object | 与 `library_add` 同一 `library_item_payload` 投影（`backend/src/otakuneko_services/media_reads.py:107-110`），本契约不重复冻结其内部字段；不包含 `tenant_id`/`owner_id`/`notes`/`source`/`media_title_source`。 |

失败时返回统一 `{ok:false, error:{code, message?}}`，`code` 必须属于 §6 映射表左列，message 为固定安全文案、不得含 Provider payload 或内部标识。

### 3.4 与 HTTP collect 的字段映射

| HTTP `POST /api/v2/library/collect` | 本工具 | 说明 |
|---|---|---|
| body `provider` / `entity_type` / `external_id` | 同名参数，required | 同一 `ProviderEntityRef` 构造与 `_valid_ref` 校验。 |
| body `status`（缺省 `planned`） | 同名参数，缺省 `planned` | 同一 `LibraryService.add` 状态校验。 |
| body `rating` / `notes` / `tags` | 同名参数 | 同一个人备注字段集。 |
| `Idempotency-Key` header | `request_key` 参数 | 均由调用方生成；内部 API 复用同一 request_key 语义。 |
| 201 + `CollectedMedia` | `ok:true` + §3.3 投影 | 前 5 个字段一一对应；HTTP `item` 在 MCP 边界裁剪为 `library_item`（与 `library_add` 同投影，去掉内部/私有字段），语义不变。 |

## 4. 授权、审批与信任边界

### 4.1 身份与 grant

- internal Harness token 必须同时满足：带 Media MCP audience/scope（`otakuneko:access`）、`auth_method="internal_harness"`、`principal_kind="internal_user"`；token 的 tool scope 必须含 `library.collect`。
- Harness 侧：capability `permission_requirements=("library.collect",)`；`identity_mapping.WRITE_SCOPE_BY_CAPABILITY` 将 `otakuneko.library_collect` 映射到 `library.collect`；`executor.invoke` 在调用前校验 `permission_requirements ⊆ identity.scopes`（`backend/src/harness_adapters/business/executor.py:60-129`），缺失即 `permission_denied`。
- Media MCP 侧：`write_tools.call_tool` 先校验 `required_scope in token.scopes`（`backend/src/otakuneko_backend/mcp/write_tools.py` 的写工具包装器），缺失即 `permission_denied`，不进入业务调用。
- 业务侧映射：`MCPIdentityMapper.WRITE_SCOPE_GRANTS` 增加 `library.collect → {library.read, library.write}`（`backend/src/otakuneko_backend/mcp/identity.py:66-71`），`internal_user` 同时把 grant 本身加入 effective scopes；`internal_scope="library.collect"` 由 `begin_idempotent_write` 校验（`backend/src/otakuneko_services/context.py:95-148`）。
- `library.collect` 不加入 `USER_SCOPES`（`backend/src/otakuneko_services/contracts.py:274-311`），外部 OAuth 调用方读不到也拿不到该 grant；`library.item.write` 的既有语义不变。
- 业务服务仍执行 `check_context_access`（tenant/owner/ACL）与 `library.write` 校验；任何模型输入都不能指定 owner/tenant。

### 4.2 审批

- Harness 侧声明 `approval_policy_ref="library-collect-v1"`；Policy 对 `WRITE`/有 approval ref 的工具要求人工审批（`backend/src/harness_core/policy/approval.py:14-24`）。
- 审批在产生任何 Provider 查询、Catalog 行或 Library 行之前完成；用户拒绝或审批不可用时工具不执行，返回审批拒绝语义（无副作用）。
- MCP 调用方不能自行批准；审批决定只来自 Host 的 Approval 流程（与既有 12 个写工具一致，`docs/compatibility/mcp-contract.md:195-204`）。
- 重放（同 `request_key`、同 digest）仍视为一次新的工具调用，按同一审批策略处理；批准后的执行结果由业务幂等 receipt 保证不重复。

### 4.3 输入信任与客户端元数据禁令

| 允许 | 禁止 |
|---|---|
| `provider`、`entity_type`、`external_id`（服务端 `_valid_ref` 与非空校验） | 标题、原名、封面 URL、日期、评分来源等一切展示元数据 |
| `status`、`rating`、`notes`、`tags`（个人字段，进入 Library） | `source_id`、`fallback_title`、`fallback_media_type`、`language` 等物化参数 |
| `request_key`（幂等键，非权限） | owner/tenant/principal/scope/delegation 事实；Bearer token、cookie、Provider 凭据 |

物化只接受服务端 Provider/Source Registry 查询到的可信结果；Source enabled gate 在每次派发前生效（`catalog._source_is_enabled`）；Provider 返回的字段仍按 ADR-0024 的确定性仲裁规则持久化。

- 使用要求（软约束，2026-11-30 用户确认）：工具描述要求 Agent 先经 `bangumi_api` 等只读平台搜索确认候选身份；服务端不强制校验。跳过该步骤不改变授权、审批与幂等语义，但身份输入错误时会得到 `not_found`/`invalid_arguments`。

### 4.4 失败语义与不可见性

- 工具不区分“本地不可见”与“不存在”：外部 ref 已存在但对调用者不可见时，业务层返回 `not_found`（`catalog.py` 的可见性检查），工具原样映射为 `not_found`。
- Provider 未注册 → `invalid_arguments`（业务 `unknown_provider` 不暴露“provider 是否存在”的细节差异之外的信息）；Source 停用/不可用 → `upstream_unavailable`。
- 任何失败都不得把 Token、Provider 原始错误、SQL/内部堆栈或 catalog 内部 id 暴露给模型。

## 5. 幂等、并发与未知结果

### 5.1 两段幂等

| 步骤 | 幂等键 | 持久化 | 重放结果 |
|---|---|---|---|
| Materialize | `(provider, entity_type, external_id)` 唯一 | `media_external_refs` + Catalog Media | 返回既有 Media，`created=false`；并发冲突后重读既有行（`catalog.py:943-953`）。 |
| Library add | `request_key` + 服务端计算的 digest（忽略 `expected_revision`） | 业务幂等 receipt + `library_items` + `personal_business_events.library.added` | 同 key 同 digest → 返回已存 `library_item`；同 key 不同 digest → `request_key_reused`。 |

### 5.2 组合语义

| 场景 | 结果 |
|---|---|
| 首次 collect | 物化 + 新增 Library item；`reused_media=false`，`materialization="created"`。 |
| 同 key 重试（同 digest） | 返回 receipt 结果；不新增 media/library 行；`reused_media=true`（media 已存在），`materialization="existing"`。 |
| 同 key、不同参数（digest 不同） | `conflict`（业务 `request_key_reused`）；提示用新 key 或复核参数。 |
| 新 key、同候选、已收藏 | 物化复用；Library 写入命中 `duplicate_library_item` → 工具映射 `conflict`；提示改用 `library_update`（2026-12-01 用户确认；与 HTTP collect 一致）。 |
| 新 key、同候选、不同 owner | 各自独立（Library item 按 owner 唯一），Catalog Media 复用；无跨 owner 影响。 |
| 并发两条不同 key 的 collect | Catalog 侧由外部身份唯一键裁决；Library 侧一条成功、另一条 `conflict`；不产生重复 media 行。 |

### 5.3 未知结果

- 工具超时/连接中断时结果未知：**不得盲目用新 key 重试**；先用同 `request_key` 重试，或通过 `library_query` / `media_search` 核对是否已存在。
- 物化成功、Library 写入失败会留下合法 Catalog 行（HTTP collect 的既有语义）；同 key 重试会复用该行并完成 Library 写入，不回滚 Catalog。Catalog 行是共享实体，不视作脏数据。
- 工具为 `NO_RETRY`：Harness 不自动重试；模型可自行用同 key 重试，且必须复用同一 key。

## 6. 错误契约

业务错误在 MCP 工具层映射为 Harness 既有白名单（`backend/src/harness_adapters/business/executor.py:132-146`），不新增 category：

| 业务/服务错误码 | 工具 code | Harness category | 用户可见语义与建议 |
|---|---|---|---|
| `invalid_external_ref`、`invalid_request`、`invalid_library_item`、`invalid_arguments`、`unknown_provider`、`unsupported`、`storage_policy_blocked` | `invalid_arguments` | validation | 外部身份或参数非法（含 provider 不支持的实体类型、存储策略拒绝显式导入）；核对 `(provider, entity_type, external_id)` 与状态/评分/备注。 |
| `not_found` | `not_found` | not_found | 该外部身份存在但调用者不可见（或已删除）；不要重试，报告用户。 |
| `source_disabled`、`provider_unavailable`、`provider_capability_unavailable`、`media_materialization_failed` | `upstream_unavailable` | provider | 来源停用或在线 Provider 不可用；说明当前无法在线物化，建议稍后重试或改用浏览器导入。 |
| `request_key_reused`、`request_in_progress`、`duplicate_library_item` | `conflict` | validation | 同 key 参数不一致 / 上一次仍在进行 / 已收藏；用同 key 重试或改用 `library_update`。 |
| `permission_denied` | `permission_denied` | authorization | 无 `library.collect` grant 或 owner/ACL 拒绝；不要重试，报告权限问题。 |
| `authentication_required` | `authentication_required` | authorization | 内部 Harness 身份缺失/过期；不重试。 |
| 未列出的业务错误 | `internal_error` | internal | 安全折叠；记录但不向模型暴露细节。 |

实现与现状（2026-12-04 修复轮）。写工具包装层（`backend/src/otakuneko_backend/mcp/write_tools.py` 两处 `call_tool`）已在构造 `MCPBusinessToolFailure` 前按上表 "业务码 → stable 写工具码" 归一化（`_normalize_write_error_code`），并补齐本轮缺陷：`unsupported`、`storage_policy_blocked` → `invalid_arguments`，`conflict` 作为稳定码透传。`safe_error_code`（`backend/src/otakuneko_services/read_errors.py`）新增 `storage_policy_blocked → unsupported` 别名，使远端适配路径（`MediaReadError` 会先经 `safe_error_code` 归一化）也能保留 declared no-effect 语义；否则策略拒绝或已收藏重复会落到 `internal_error`，被 Controller 误升级为伪 `unknown_outcome`。`duplicate_library_item` 经 `safe_error_code` 归一化为 `conflict` 后必须原样透传，才能在工具层呈现 §5.2 的 "已收藏 → conflict"，而不是伪未知结果。不修改读路径基线之外的行为，不扩展 Core `executor._safe_error_code` 白名单。业务码不得越过 MCP 边界进入 Core 事件/日志；`message` 固定取自 `ERROR_MESSAGES`。

## 7. 非目标与已知限制

- **在线 Provider 必需**：`materialize_external_ref` 在 HTTP collect 中不传 `fallback_title`；`library_collect` 也不接受客户端 fallback。离线/archive-only 部署下返回 `upstream_unavailable`（与 HTTP collect 一致；B3 商业数据评审已记录该缺口）。若需离线候选，另立 v2 契约（可信快照标题 + `source_id` 固定），本契约不承诺。
- 不支持强制重建/刷新已有的 Media，不支持批量、账户同步、mapping/merge、`catalog.maintain`。
- 不支持把 collect 结果直接用于进度写入；写入进度前仍按既有 `progress_record`（要求媒体已收藏，本工具返回后自然满足）。
- `completeness="minimal"` 仅在业务层以可信快照标题建最小实体时出现；工具不因 minimal 结果做自动补全。
- 不改变 `media_search` 本地只读语义；本工具是唯一从外部身份创建 Library item 的 Agent 路径。

## 8. 既有文档修订（已于 2026-12-01 执行）

1. `docs/compatibility/mcp-contract.md` §9.2：标题句由 “twelve controlled local-write tools” 改为 “thirteen”；Library/Progress 工具列表加入 `library_collect`；grant 段落加入 `library.collect`（映射 `library.read`/`library.write`，并作为 `internal_scope`）；并注明 “`library_collect` performs a read-only provider lookup through the existing trusted materialization use case before the local write; it never mutates a provider.”
2. **同文件 §7（`:64`）与 §9.2（`:166`/`:170-173`）的绝对句修订**：`mcp-contract.md:64` 的 “Local Library and Progress mutations … they never call a provider” 与 §9.2 “They reuse the same service use cases as the browser API and never contact a provider” 只能限定为“十二个纯本地写工具”；`library_collect` 是第 13 个工具，须补充“只读 Provider 查询（沿用同一受信物化用例）、绝不写 Provider”。否则 §9.2 增加工具后契约自相矛盾。
3. 同文件 §10：`24 tools: 10 read tools, 2 internal Library sync tools and 12 controlled…` 改为 `25 tools … 13 controlled…`；追加一句 “`library_collect` exposes the existing `MediaCollectionService.collect` use case to Agent runs under a dedicated grant and Harness approval; `media_search` still performs no provider request, no materialization and no local write.”
4. 同文件 §9.3：保持 `local_media_create` deferred 不变，并交叉引用本契约以说明“物化+收藏”已由 collect 覆盖，而“无外部身份的本地媒体创建”仍不开放。
5. `docs/compatibility/service-contracts.md` §16.6：MediaCollectionService 行标注 Agent MCP 入口 `library_collect`（grant `library.collect`）；§16.8 入口表新增 “Agent 收藏在线候选 = `library_collect`（WRITE + approval，语义同 `POST /api/v2/library/collect`）”。
6. `docs/adr/ADR-0034`：已转 Accepted（2026-12-01），并记录 risk 最终取值与未决问题结论。

## 9. 验收与契约测试计划（实施阶段）

**Fixture 与单测（离线）。**

- `backend/tests/harness/fixtures/contracts/agent_media_collect_v1.json`：工具名、capability id/version、input/output schema、effect/risk/timeout/retry/idempotency/concurrency/approval ref/grant 的冻结快照；测试断言 `CAPABILITIES_BY_ID`、`WIRE_INPUT_SCHEMAS_BY_CAPABILITY`、`TOOL_NAME_BY_CAPABILITY`、`MEDIA_MCP_CAPABILITIES` 与 fixture 一致，目录总数 25、写工具 13。
- 身份：`otakuneko.library_collect → library.collect` 映射；缺 grant 的 token 在 MCP 层与 executor 层分别 `permission_denied`；外部 OAuth token 拒绝；`internal_scope` 校验通过/失败两条路径。
- 行为（fake provider，禁止真实网络）：物化新候选、复用已存在可见媒体、`not_found`、未知 provider、非法 ref、Source 停用、Provider 异常、同 key replay（无重复行）、不同 digest（`conflict`）、已收藏新 key（`conflict`）、并发同外部身份（唯一 media）。
- 审批：每次调用产生审批请求；拒绝审批时无 Provider 查询与无写入；MCP 调用方无法自批。
- 安全：输入含标题/URL/`source_id`/`fallback_title`/owner 字段 → schema 拒绝；输出仅含 §3.3 字段；日志/事件不含 Provider 凭据与原始错误。
- 错误归一化：in-process 与 remote 两条适配路径分别断言 §6 五类业务码 → stable 写工具码（`invalid_external_ref`/`unknown_provider` → `invalid_arguments`，`media_materialization_failed`/`source_disabled` → `upstream_unavailable`，`duplicate_library_item` → `conflict`，`unsupported`/`storage_policy_blocked` → `invalid_arguments`），`permission_denied`/`not_found` 透传，`conflict` 作为稳定码透传，未知码 → `internal_error`；`message` 来自 `ERROR_MESSAGES`。读工具侧另行断言：TMDB 的 `tmdb_search`/`tmdb_get_work` 必须输出 Provider 外部类型（`movie`/`tv`），不得输出 catalog 实体种类（`work`/`series`）——内部 wire payload（`backend/src/otakuneko_backend/internal_api.py::_tmdb_payload`）对 `dataclasses.asdict` 结果做递归归一化，包含 tuple 容器内的候选。

**集成与回归。**

- 适配层实现补充：`backend/src/otakuneko_services/contracts.py` 新增 `LIBRARY_COLLECT_SCOPE = "library.collect"` 常量（与 `LIBRARY_ITEM_WRITE_SCOPE` 并列，供 write_tools/identity 层导入，避免裸字符串）；`media_collection.collect` 增加 `internal_scope` 参数；internal route 与 `local_writes.collect_library_item` 按 ADR-0034 影响清单实现。
- `backend/tests/backend/integration/test_internal_local_writes.py`、`test_media_collection.py` 扩展 internal route `POST /internal/v1/library/collect` 与 `collect(..., internal_scope=...)`。
- `backend/tests/harness/contracts/test_batch12_mcp.py` 扩展目录/身份断言；HTTP 契约保持 `POST /api/v2/library/collect` 不变。
- 命令（backend/ 的 uv 环境，仅实施阶段执行）：`uv run --locked python scripts/check.py --batch <Batch>`、定向 `uv run --locked python -m pytest backend/tests/... -q`、`uv run --locked python -m ruff check`、`uv run --locked python -m mypy src`；实际退出码与输出记入 `docs/reports/`。

**发布顺序（关键）。** Business SDK client 在每次调用前比对完整 tool directory 与 input schema，任何意外变更 fail-closed（`docs/compatibility/mcp-contract.md:220-223`；实现见 `backend/src/harness_adapters/business/client.py:94-113` 的 `_check_tool_directory`，并在 `:155-162` 每次调用时执行）。因此 Media MCP server 与 Harness adapter 的 capability 目录必须在**同一次发布**中一起上线；不得先加 server 工具再更新 adapter。回滚同样成对进行。

**实现与验收记录（2026-12-04）。** 实现已按本契约落地：`contracts.LIBRARY_COLLECT_SCOPE`、`media_collection.collect(internal_scope=...)`、`local_writes.collect_library_item`、internal route `POST /internal/v1/library/collect`、Media MCP `library_collect`（`definitions.py` 能力/冻结 schema、`identity_mapping.py`、`mcp/identity.py`、`write_tools.py` 错误归一化与工具注册、`mcp/server.py` in-process adapter、`business_client.py` remote adapter、`http_api.py` 内部路由授权映射）均已写入工作树。定向验证：`pytest`（contracts + media collection + internal local writes + browser agent media tools）26 passed；`ruff check src tests` 通过；`mypy src` 仍有 24 个既有错误（均不在本契约改动文件内，详见 `docs/reports/ADR-0034-library-collect.md`）。完整命令与退出码记录在该报告。

**修复轮（2026-12-04，运行时缺陷）。** 首次真实运行暴露：Agent 对 TMDB 候选执行 `library_collect` 后 62ms 得到 `unknown_outcome`，前端 "结果未知"、无法核对。根因链：TMDB 读工具的 wire payload 把 catalog 实体种类 `work` 当作外部身份输出（生产路径为 `internal_api._tmdb_payload` 直出 `asdict`，sidecar 只做代理），Agent 原样把它传给 `library_collect`；`TmdbLookup.get_entity` 的 Provider 引用类型只接受 `movie`/`tv`，立即抛 `ProviderError("unsupported")` → `ServiceError("unsupported")` 在写包装层未映射 → `internal_error`（PROVIDER/INTERNAL category）→ Controller 按写操作把声明性失败升级为伪 `unknown_outcome`；业务侧无任何副作用（无 idempotency receipt、无 catalog/library 行）。修复：①`internal_api._tmdb_payload` 递归归一化 `work`/`series` → `media_type`（含 tuple 容器）；②`write_tools` 增加 `unsupported`/`storage_policy_blocked → invalid_arguments`、`conflict` 透传，`read_errors.safe_error_code` 增加 `storage_policy_blocked → unsupported` 别名，使声明性失败不再被误升级为伪未知；③`LocalWriteReconciler` 增加 `otakuneko.library_collect → library.add_or_update` 的 receipt 重放（完成即可确认 `CONFIRMED_SUCCEEDED`，无 receipt 即 `CONFIRMED_NOT_APPLIED`），消除该能力 "核对结果无法解答" 的死路。验证：定向 `pytest` 34 passed（错误码、reconcile、TMDB payload、MCP 目录/契约），`ruff check`/`ruff format --check` 通过；真实栈（internal HMAC）验证 `tmdb_search`/`tmdb_get_work` 输出 `entity_type="movie"`，从读工具身份 collect 正常解析（已收藏 → `conflict`），旧 `work` 身份 → `invalid_arguments`，新候选成功创建 Library item，全程无 `unknown_outcome`。运行态修复需重启 backend 与 Media MCP（`start_all.bat restart`）。

## 10. 决议记录（原未决问题，2026-12-01 已全部关闭）

1. 已收藏且新 key：返回 `conflict`（用户 2026-12-01 确认；与 HTTP collect 一致，提示改用 `library_update`）。
2. risk 取值：`MEDIUM`（2026-11-30 用户确认）。
3. 工具描述要求先经 `bangumi_api` 等只读平台搜索确认候选：采用为软约束（2026-11-30 用户确认），服务端不强制。
4. v1 不支持 `source_id` 固定的离线候选：接受，留待 v2（2026-11-30 用户确认）。

## 变更记录

| 日期 | 变更 |
|---|---|
| 2026-11-30 | 初稿 Proposal；依据 ADR-0034；无实现。 |
| 2026-11-30 | 用户确认 risk=MEDIUM、要求先经只读平台搜索确认候选、v1 不做离线候选；仅“已收藏且新 key”语义待定。 |
| 2026-12-01 | 用户确认“已收藏且新 key”返回 `conflict`；ADR-0034 转 Accepted；§8 所列既有文档修订已执行。 |
| 2026-12-04 | 实现状态【planned】→【implemented】；契约测试/fixture 落地；写入工具、身份、内部路由与双适配路径已合并到工作树，定向验证通过。 |
| 2026-12-04 | 修复轮：TMDB 读工具实体类型投影（`work`/`series` → `movie`/`tv`，含内部 wire payload 的 tuple 归一化）；写错误映射补齐 `unsupported`/`storage_policy_blocked` → `invalid_arguments` 与 `conflict` 透传；`library_collect` 加入 LocalWriteReconciler receipt 重放。真实栈验证通过，需重启 backend/Media MCP。 |
