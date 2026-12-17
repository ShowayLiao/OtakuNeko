# ADR-0034：Agent 受控收藏外部媒体候选（Media Collect v1）

- 状态：Accepted（2026-12-01；risk=MEDIUM、先只读确认候选、v1 不支持离线候选、“已收藏且新 key”返回 `conflict` 均已确认）；实现状态 **Implemented（2026-12-04；代码、契约测试与内部路由已落地，验收记录见 `docs/reports/ADR-0034-library-collect.md`）**
- 日期：2026-11-30（草案）；Accepted：2026-12-01
- 依据：[ADR-0024](ADR-0024-media-source-separation-and-personal-history.md) 决策 6（可信物化入口与 `MediaCollectionService.collect`）、[ADR-0029](ADR-0029-source-provider-and-media-business-boundaries.md) 决策 5/影响（Media MCP 搜索只读本地；外部候选由用户显式物化/收藏流程导入）、[Media MCP 契约 §9.2/§10](../compatibility/mcp-contract.md)、[业务服务契约 §16.3/§16.8](../compatibility/service-contracts.md)、[Agent Media Collect Contract v1](../contracts/agent-media-collect-v1.md)（本 ADR 的接口冻结稿）
- 关联修订：`docs/compatibility/mcp-contract.md` §7（`:64` 的 “never call a provider” 限定为十二个纯本地写工具）、§9.2（`:170-173` 同限定，并加入第 13 个工具、`library.collect` grant 与 `library-collect-v1` 审批 ref）、§10（计数与边界说明）；`docs/compatibility/service-contracts.md` §16.6/§16.8；新增 `docs/contracts/agent-media-collect-v1.md`。ADR-0029 不改：其决策 5 只约束 `media_search`，本工具是决策 5 所述“用户显式物化/收藏流程”在 Agent 侧的受控实现（Harness Approval 即“显式”），不改变“search 不物化”边界。

## 背景

- 用户实测：在线 Bangumi 候选（《生徒会にも穴はある！》，Bangumi ID 554779）在 Agent 会话中直接“加入收藏”失败。Agent 只有 `library_add(media_id)`，而 `media_id` 必须是已物化的本地 Catalog id；`media_search` 只检索本地、`media_get_detail` 对非本地 `media_id` 返回 `not_found`、`library_query` 只列本地收藏；三者都不做 Provider 查询、不物化。Agent 在多次 Bangumi 资料查询与本地收藏核对后仍无法完成，只能把用户引到“应用内导入或同步”。同一候选在聊天搜索框走“在线候选 → 加入引用”时成功：前端由浏览器会话调用 `POST /api/v2/catalog/external-refs/materialize`，把候选物化为真实本地 `media_id` 后再作为引用发送，Agent 拿到的已经是本地 id，`library_add` 因而成功。
- 这不是模型能力问题：业务服务已有完整的可信“物化 + 收藏”用例 `MediaCollectionService.collect`（`backend/src/otakuneko_services/media_collection.py:46-91`，HTTP `POST /api/v2/library/collect`，`backend/src/otakuneko_backend/http_api.py:3397-3421`），但 Agent 侧没有对应工具。Media MCP 的 24 个工具中，12 个受控写工具全部只操作已有本地对象：6 个 Library/Progress 工具以已物化的本地 `media_id`/已收藏媒体为输入，6 个 Plan/Calendar 工具以本地 `plan_id`/`entry_id` 为输入（`backend/src/harness_adapters/business/definitions.py:501-1006`）；ADR-0024 决策 6 只把 collect 定义为应用层用例，ADR-0029 决策 5 把外部候选的显式物化留给用户流程，二者都没有面向 Agent 的入口，形成“用户能引用收藏、Agent 不能”的能力断层。
- 直接放开 `library_add` 接受外部三元组、或给 Agent 开放 `catalog.local.write`/`catalog.maintain`，会破坏“`media_id` 不是 provider id”的既有工具契约，把“受信物化”与“个人写”两种幂等、错误与审批语义混进同一个工具，并绕开 ADR-0029 的平台边界。因此需要一份独立契约，而不是在既有写工具上做隐式扩权。

## 决策

1. **新增第 13 个受控写工具 `library_collect`**（capability `otakuneko.library_collect` v1.0.0）。输入严格限定为外部身份 `(provider, entity_type, external_id)`、可选个人字段（`status`/`rating`/`notes`/`tags`）与 `request_key`；服务端复用同一个 `MediaCollectionService.collect` 用例（`materialize_external_ref` → `LibraryService.add`），与浏览器 `POST /api/v2/library/collect` 共用物化器、幂等 receipts 与错误语义，不新增第二条物化通路、不新增 catalog 管理能力。
2. **新增专属内部 Harness grant `library.collect`**。Media MCP identity 层把该 grant 映射到业务 scope `library.read` + `library.write`，并作为 `begin_idempotent_write` 的 `internal_scope`；该 grant 不属于 `USER_SCOPES`，不授予外部 OAuth 调用方，也不扩宽 `library.item.write`。工具只接受 `library.collect`：没有该 grant 的 token 在 MCP 工具层直接返回 `permission_denied`，executor 再按 `permission_requirements` 独立校验一次。
3. **Harness Policy 强制人工审批**：`WRITE` / risk `MEDIUM` / `NO_RETRY` / idempotency `REQUIRED` / `SERIAL` / `approval_policy_ref = library-collect-v1` / `timeout_seconds = 60`。每次调用都需用户批准，MCP 调用方不能自行批准或绕过。选 `MEDIUM` 的理由：单次只物化一个候选并写一条 owner-scoped Library item，非破坏、非批量；但它会创建可公开可见的 Catalog 行，因此仍保留独立 grant 与独立审批 ref。用户已于 2026-11-30 确认采用 `MEDIUM`（`HIGH` 更保守但影响不匹配，见备选方案）。
4. **信任边界不变**：模型只提供外部身份与个人备注字段；不接受标题、封面、来源元数据、客户端 URL、`source_id`、`fallback_title`、owner/tenant/权限事实。物化在事务外经服务端 Provider/Source Registry 查询，Source enabled gate 仍在每次派发前检查；owner 来自可信 `ExecutionContext`（`authorization_subject_ref`），越权由业务服务内 `library.write` 校验拒绝。工具不写 Provider、不改远端账户、不调用 Account Sync。工具输出按 `library_add` 的最小投影裁剪，不原样透出 HTTP collect `item` 中的 `tenant_id`/`owner_id`/`notes`/`source` 等内部或私有字段。工具描述要求 Agent 先经 `bangumi_api` 等只读平台搜索确认候选身份（用户 2026-11-30 确认；这是使用约定，不作为服务端强制校验）。
5. **幂等语义与 HTTP 契约一致**：materialize 按 `(provider, entity_type, external_id)` 幂等；Library 写入以 `request_key` 持久化 receipt，与 HTTP collect 使用同一 use case 与 digest 规则（忽略服务端计算的 `expected_revision`）。同 key 重放返回已存结果（`reused_media=true`，`materialization="existing"`）；同 key 不同 digest → `request_key_reused`；同一候选已被收藏且使用新 key → `duplicate_library_item`（工具层映射为 `conflict`，提示改用 `library_update`；用户已确认采用该语义，与 HTTP collect 一致）。物化成功但 Library 写入失败会留下合法 Catalog 行——这是 HTTP collect 的既有语义，重试同 key 完成，不回滚 Catalog。
6. **错误码收敛到 Harness 既有白名单**：不新增 error category；业务错误在 MCP 工具层映射为 `invalid_arguments` / `not_found` / `upstream_unavailable` / `conflict` / `permission_denied` / `authentication_required` 等（细节见契约 §6），`executor._safe_error_code` 白名单不必扩展即可安全透出可诊断码。实现（2026-12-04）：MCP 写工具包装层在构造 `MCPBusinessToolFailure` 前做业务码归一化（`_normalize_write_error_code`，两处 `call_tool`），本轮补齐 `unsupported`/`storage_policy_blocked` → `invalid_arguments` 与 `conflict` 稳定码透传；`read_errors.safe_error_code` 仅新增 `storage_policy_blocked → unsupported` 别名，使远端 `MediaReadError` 路径保留 declared no-effect 语义，读路径基线不变。同轮修复：TMDB 读工具的内部 wire payload 必须输出 Provider 外部类型（`movie`/`tv`）而非 catalog 实体种类（`work`/`series`），否则 Agent 会把不可物化的身份传给 `library_collect`，触发 Provider `unsupported` 并被 Controller 误升级为伪 `unknown_outcome`（实现见 `backend/src/otakuneko_backend/internal_api.py::_tmdb_payload` 的递归归一化，含 tuple 容器）。业务码与 Provider 细节不得越过 MCP 边界进入 Core 事件/日志。
7. **边界与已知限制（v1 明确接受）**：仍需在线 Provider 可用，离线/archive-only 部署下返回 `upstream_unavailable`（HTTP collect 同样不传 `fallback_title`，见 B3 商业数据评审记录）；不支持 refresh、批量导入、账户同步、`catalog.maintain`、任意本地 media 创建；`media_search` 仍不物化；工具不改变 Run、审批、Journal 语义。若后续要支持离线候选，需另立 v2 契约（可信快照标题来源与 `source_id` 固定），不在本 ADR 范围内（用户 2026-11-30 确认 v1 不做离线候选，留待 v2）。

## 备选方案

- **扩展 `library_add` 接受 external ref 分支**：schema 变体与错误/幂等语义分裂，破坏“`media_id` 不是 provider id”的稳定工具描述，并让既有 `library-item-write-v1` 审批隐含覆盖网络查询与 Catalog 写入；在 Business SDK client 的 tool-directory/schema pinning 下还属于破坏性 schema 变更。拒绝。
- **恢复 deferred 的 `local_media_create`**：接受客户端元数据，污染 Catalog 且无外部身份约束，与 `mcp-contract` §9.3 的 deferred 理由（客户端元数据不可信、无 `internal_scope` 路径）冲突。拒绝。
- **让 Agent 直接走 HTTP `POST /api/v2/library/collect`**：该路由是浏览器 session 认证面；Agent 无 cookie，internal API 的 dual-credential（caller token + `X-Otakuneko-Service`）要求专用内部路由与受控用例。绕开 MCP 受控写目录只会引入第二套服务间认证与审计旁路。拒绝。
- **复用 `library.item.write` grant 承载 collect**：静默扩权，审批无法区分“收藏已有本地媒体”与“物化外部候选”，违反 per-tool grant 原则。拒绝。
- **risk 取 `HIGH`**：更保守，但和“单条、可重放、可审批”的实际影响不匹配；用户已于 2026-11-30 确认采用 `MEDIUM`，故不采用 `HIGH`。

## 影响

- Media MCP 工具目录 24 → 25（写工具 12 → 13）；`docs/compatibility/mcp-contract.md` §9.2 增加第 13 个工具、`library.collect` grant 与 `library-collect-v1` 审批 ref，§10 更新计数；并修订 §7（`:64`）与 §9.2（`:170-173`）的 “never contact a provider” 绝对句，限定为“十二个纯本地写工具”，同时明确 `library_collect` 只做只读 Provider 查询、绝不写 Provider；不改变“search 不物化”边界。
- 适配层（2026-12-04 已实现，验收记录见 `docs/reports/ADR-0034-library-collect.md`）：`backend/src/harness_adapters/business/definitions.py`（capability 定义、wire schema pair、`MEDIA_MCP_CAPABILITIES`/`WIRE_INPUT_SCHEMAS_BY_CAPABILITY`/`CAPABILITIES_BY_ID`/`TOOL_NAME_BY_CAPABILITY`/`__all__`）、`identity_mapping.py`（`WRITE_SCOPE_BY_CAPABILITY` 增加 `otakuneko.library_collect → library.collect`）、`backend/src/otakuneko_backend/mcp/identity.py`（`WRITE_SCOPE_GRANTS` 增加 `library.collect → {library.read, library.write}`）、`backend/src/otakuneko_backend/mcp/write_tools.py`（`LibraryWrites.collect` + 工具注册 + 两处 `call_tool` 的业务码归一化）、`backend/src/otakuneko_backend/internal_api.py`（`POST /internal/v1/library/collect`）、`backend/src/otakuneko_services/contracts.py`（新增 `LIBRARY_COLLECT_SCOPE = "library.collect"` 常量并导出，供 write_tools/identity 层导入）、`backend/src/otakuneko_services/local_writes.py`（`collect_library_item`，传 `internal_scope`）、`backend/src/otakuneko_services/media_collection.py`（`collect(..., internal_scope=...)` 透传给 `library.add`）、`backend/src/otakuneko_backend/mcp/server.py`（in-process/remote adapter 装配）。
- 测试与契约 fixture：`backend/tests/harness/contracts/test_batch12_mcp.py` 的目录/身份映射断言、`backend/tests/backend/integration/test_internal_local_writes.py`、`backend/tests/backend/integration/test_media_collection.py` 扩展；新增 tool schema fixture 与离线 fake provider e2e。
- 不涉及数据库 migration；不改 Run/Journal/审批 schema；前端无改动（HTTP collect 已存在）。

## 验收

2026-12-04 实施阶段已执行定向验证（离线 fake provider，未调用真实外部网络；命令、退出码与 PASS/FAIL 见 `docs/reports/ADR-0034-library-collect.md`）。以下为验收条款与结果：

- 契约：工具 schema/描述固定；`MEDIA_MCP_CAPABILITIES` 为 25；tool-directory/schema pinning fail-closed；缺 `library.collect` 的 token 在 MCP 工具层与 executor 层分别得到一次 `permission_denied`；外部 OAuth token 不可用。
- 身份：`internal_user` + `library.collect` 映射出 `{library.read, library.write}` 且 `internal_scope` 校验通过；跨 tenant/owner 拒绝。
- 行为（fake provider）：已知候选 → 物化 + Library item；同 ref 已有可见媒体 → `reused_media=true`；同 key 重放无重复 media/library 行；不同 key 重复收藏 → `conflict`；provider 不可用/来源停用 → `upstream_unavailable`；非法 ref/未知 provider → `invalid_arguments`；同 key 不同 digest → `conflict`；已收藏且新 key → `conflict`；错误归一化单测覆盖 `invalid_external_ref`/`unknown_provider`/`media_materialization_failed`/`duplicate_library_item`/`source_disabled`；输入含标题/URL/metadata → schema 拒绝。
- 审批：每次 collect 产生审批请求；拒绝审批时无 Provider 查询、无 Catalog 行、无 Library 行；MCP 调用方无法自批。
- 安全：模型输入不能指定 owner；工具输出不含 Provider 凭据、内部错误细节或未投影字段。

## 决议记录（原未决问题，2026-12-01 已全部关闭）

1. 已收藏且新 key：返回 `conflict`（用户 2026-12-01 确认；与 HTTP collect 一致，提示改用 `library_update`）。
2. risk 取值：`MEDIUM`（2026-11-30 用户确认）。
3. 工具描述要求先经 `bangumi_api` 等只读平台搜索确认候选：采用为软约束（2026-11-30 用户确认），服务端不强制。
4. v1 不支持 `source_id` 固定的离线候选：接受，留待 v2（2026-11-30 用户确认）。
