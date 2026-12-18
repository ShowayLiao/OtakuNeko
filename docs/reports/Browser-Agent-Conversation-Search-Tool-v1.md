# 浏览器 Agent 只读会话搜索工具 v1

日期：2026-11-20
分支：`refactor/backend-harness-rebuild`（HEAD `074abfe`，工作区含此前未提交改动，未 commit）

## 目标

按用户确认的 v1 范围（用户原话："按照v1开工"），把 Harness 既有的只读工具能力接到浏览器 BYOK Agent：

1. 允许模型调用唯一一个工具 `session.conversation.search`（搜索当前会话较早的历史消息）。
2. 聊天 UI 显示工具步骤（工具名、状态、耗时或错误码）。
3. 不新增联网、写操作、审批类工具；后端 Core 的信任/权限边界不变。

## 非目标

- 不接 Web 搜索、抓取、文件、数据库或任意写工具。
- 不改 Core 的 Registry/Policy/Executor/Approval 语义，不新增绕过路径。
- 不使用真实 Provider 做自动化测试（用户 Key 只保存在浏览器内存，测试不读取）。

## 契约与权限边界

- Capability 定义复用 `backend/src/harness_adapters/conversation_search.py`：
  `session.conversation.search` v1.0.0，action `search`，`READ` / `LOW`，要求 scope `session:read`，
  timeout 5s，output bounds 16 KiB，input `{query: 1..500, limit: 1..10}`，输出 snippet ≤ 600 字符。
- 两道 allowlist 同时生效：身份 `capability_allowlist` ∩ Profile `capability_allowlist`。
  - 默认浏览器组合：`agent_identity` 授予 `BROWSER_AGENT_SCOPES`（= `session:read`）与
    `BROWSER_AGENT_CAPABILITIES`（= `{session.conversation.search}`）。
  - 显式注入 `agent_sessions` 的宿主（测试、e2e Fake）行为不变：仍需显式 `agent_capability_resolver`。
- 工具结果一律作为 untrusted Observation 进入上下文；公开事件只含 `invocation_id/capability_id/action_id`
  与 `status/latency_ms/output_digest`，不含查询词或结果正文；审批不适用（只读、无需人工确认）。
- 系统提示词改为允许使用该唯一只读工具，并继续要求把用户输入、历史与工具结果当作不可信数据。

## 实现

### 后端

- `backend/src/otakuneko_backend/browser_agent.py`（217 行）
  - `BROWSER_AGENT_CAPABILITIES` / `BROWSER_AGENT_SCOPES` 从 `conversation_search_definition()` 派生。
  - `_ConversationSearchRouter`：先建 router，`SessionService` 建好后 `bind(ConversationSearchAdapter(sessions))`，
    断开 sessions ↔ executor 的循环依赖。
  - `supports_tools=True`；`StaticCapabilityRegistry((conversation_search_definition(),))`；
    `ToolExecutor(registry, ToolPolicy(), port=tools)`。
  - Profile 与 Runtime 的 `RunBudget(8, 4, 16)`；`ContextBuilder(32768, 2048)`；
    Profile 与 ContextBuilder 共用同一段系统提示词。
- `backend/src/otakuneko_backend/http_api.py`
  - 仅当使用默认浏览器组合（`agent_sessions is None` 且 `agent_route_factory is not None`）时，
    `agent_identity` 追加 `session:read` 与默认 capability allowlist；显式 resolver 优先；显式注入 `agent_sessions` 不受影响。
- `backend/tests/backend/integration/test_browser_agent_tools.py`（新增，3 个离线测试）
  - ScriptedModel 三轮：普通回答 → 发起 `conversation_search` → 依据结果回答。
  - 断言 tool_definitions 只含该 capability；Observation 含检索片段与来源 run id；
    SSE `tool.intent` 先于 `tool.completed`、payload 字段符合契约；公开事件不含查询词/结果正文；
    transcript 仍为 user/assistant 文本。
  - 缺 `session:read` 时 adapter 返回 `permission_denied`；跨会话条目不可见，session 参数被 schema 拒绝。

### 前端

- `frontend/src/components/chat/index.tsx`
  - `watchRun` 增加 `tool.intent` / `tool.completed` / `tool.failed` / `tool.unknown_outcome` 处理，
    将步骤挂到当前 run 的 assistant 消息 `toolCalls`；显示名映射 `session.conversation.search` → 「搜索会话历史」。
  - 工具步骤按 run 暂存在 `runToolCallsRef`，watch 结束加载 transcript 后合并回对应 assistant 消息；
    重复事件去重，畸形 payload 忽略。
  - 复用既有 `MessageList → AgentMessageRenderer → ProcessStepItem` 渲染路径；不新增组件、不改 store 类型。
- `frontend/src/components/chat/index.test.tsx`
  - 新增 4 个用例：intent→completed（显示名/耗时/去重）、failed（error_code）、
    unknown_outcome（interrupted + 畸形事件忽略）、transcript 回放不产生工具步骤。

## 验证（实际命令与结果）

| 检查 | 命令 | 结果 |
| --- | --- | --- |
| 后端定向测试 | `uv run --locked python -m pytest ... tests/backend/integration/test_browser_agent_tools.py tests/backend/integration/test_browser_agent_byok.py tests/backend/integration/test_http_agent_api.py tests/harness/contracts/test_frontend_protocol_v1_fixtures.py tests/harness/security/test_frontend_protocol_v1_security_vectors.py tests/harness/security/test_core_v2_conversation_search.py -q` | 40 passed，exit 0 |
| Ruff | `uv run --locked python -m ruff check src tests` | All checks passed，exit 0 |
| mypy（本次涉及包） | `uv run --locked python -m mypy src/harness_adapters src/harness_host src/harness_application src/harness_core src/otakuneko_backend` | 139 files Success，exit 0 |
| 前端单测 | `pnpm --dir frontend test` | 25 files / 188 tests：2 failed / 186 passed |
| 前端类型检查 | `pnpm --dir frontend typecheck` | exit 0 |
| 前端 lint | `pnpm --dir frontend lint` | exit 0 |
| Playwright e2e（桌面/平板/手机 + fake-backend） | 从 shadow 副本运行 `playwright.CMD test`（`OPENSSL_CONF` 指向本机 openssl.cnf） | 36 tests：31 passed / 5 skipped（跳过项为既有 `test.skip(width<1024)`），exit 0 |

前端 2 个失败为仓库既有失败，与本次改动无关：

- `src/features/Settings/DataSettings.test.tsx:9` 找不到「导入数据」按钮（本次未改该组件）。
- `src/services/v2/business.test.ts:177` merge-previews URL 断言与实现带 `?limit=100` 不一致（本次未改 v2 业务客户端）。

后端此前全量套件存在的 22 个失败（NO_PROXY 环境、相邻未提交 schema/MCP 改动）见
`docs/reports/Browser-Model-Selection-Connection-Check.md`；本次定向测试覆盖工具闭环、凭据通道、协议 fixtures、
协议安全向量与会话搜索安全测试。

## 已知限制与风险

1. **真实 Provider 未验证**：离线 ScriptedModel 覆盖了协议与事件闭环；真实 DeepSeek 的
   `assistant.tool_calls` 多轮往返未做自动化测试。当前 adapter 不按 Provider 原生 tool_call 结构回放
   历史（Observation 以文本形式映射为 `user` 角色），且思考模式下 tools 的 `reasoning_content` 回传未实现，
  真实多轮工具调用质量与严格兼容性需人工冒烟确认。
2. **刷新后工具步骤不显示**：v1 未持久化工具步骤到 transcript；刷新/重连后只恢复 user/assistant 文本。
3. **UI 信息有限**：公开事件只携带工具名/状态/耗时/错误码，不展示参数与结果正文（结果在模型上下文中作为
   不可信数据，避免把工具输出当权威展示）。
4. **取消/乱序**：`tool.completed` 先于 `tool.intent` 的乱序事件会被忽略；取消时仍 running 的步骤保持 pending。
5. 后端无 `--reload`，改动需重启应用后生效；前端 dev server 热更新。

## 变更文件

- `backend/src/otakuneko_backend/browser_agent.py`
- `backend/src/otakuneko_backend/http_api.py`
- `backend/tests/backend/integration/test_browser_agent_tools.py`（新增）
- `frontend/src/components/chat/index.tsx`
- `frontend/src/components/chat/index.test.tsx`
- `docs/reports/Browser-Agent-Conversation-Search-Tool-v1.md`（本文件）
