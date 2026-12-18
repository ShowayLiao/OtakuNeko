# ADR-0046：网页检索引用的读时投影、Inspector 事实与安全展示边界

- 状态：Accepted（2026-12-13）
- 日期：2026-12-13
- 关联：[ADR-0040](ADR-0040-web-retrieval-capability-boundary.md)（能力边界与“默认关闭、网页不可信、人工确认、未知不重派”）、[ADR-0043](ADR-0043-web-retrieval-consent-and-budget.md)（服务端同意、逐 Run 收窄与额度）、[ADR-0045](ADR-0045-web-retrieval-gui-projection.md)（P3 GUI 投影）、[ADR-0033](ADR-0033-unified-context-contribution.md)（统一工具注册）、[ADR-0025](ADR-0025-tool-result-artifacts-and-retrieval.md)（Tool Result Artifact 与回读）
- 施工计划：[Web Retrieval](../superpowers/plans/2026-12-13-web-retrieval.md) §4（WEB-P4）
- 契约：[Web Retrieval v1](../contracts/web-retrieval-v1.md) §5、§8、§10、§12

## 背景

P1 的搜索结果与抓取结果已经带上 `source_id`（`web-<16 位十六进制>`），P2 的额度与恢复也已稳定，但模型文本里的引用标记仍只是**不可信字符串**：它可能指向不存在的来源、其他 Run 的来源，或把“只在搜索摘要里出现过”的页面说成“已读正文”。GUI 与 Inspector 又分别需要“可点击的来源”和“可追溯的事实”，而两者都不能直接相信模型输出。

同时，`FinalAnswer` 是冻结契约，前端刷新后依赖持久化 transcript 重建消息；如果把引用写进 `FinalAnswer` 或只发在流式 SSE 里，会造成契约变更、刷新前后不一致和历史消息跨会话失效（`source_id` 仅 Run 内有效）。

## 决策

1. **引用在读取时从已提交结果派生，不写进 `FinalAnswer`。** `GET .../transcript` 与 Run 结算路径把模型回答中的 token 与服务端已提交的 `ToolResult` 逐一比对：token 只能“点名”，URL/标题/是否已读正文全部来自持久化结果。模型文本原样保留（不删改），伪造与跨 Run 的 token 进入 `unresolved`，绝不渲染为已验证来源。
2. **`source_id` 绑定 Run + invocation + 序号。** 派生使用 `web_source_id(invocation_id, ordinal)`，只在同一 Run 的已提交结果集合内解析；跨 Run 重放、未提交 invocation 或伪造 token 一律未解析。投影上限 64 条，URL 仅接受 `http`/`https` 且 ≤2048 字符。
3. **transcript 只做增量投影。** assistant 行新增可选 `citations`（`web-source-reference-v1`：`source_id`、`url`、`title`、`read`、`available`）；无引用时字段省略，旧客户端忽略未知字段即行为不变。`read=true` 只在抓取过正文（`fetch` 成功或 `tool_result.read` 回读）时成立，搜索摘要不能标为已读。
4. **展示失败降级，不阻断会话。** 引用投影是附加显示层：Journal 读取失败或数据缺失时按“无来源”渲染，不阻塞 transcript、不影响 Run 状态，也不写入新的持久事实。
5. **Inspector 事实在事件投影时生成、在 Host 契约层白名单。** `tool.completed` 的 payload 追加有界 `web_facts`（`source_count`、`truncated`、`read_back`、`artifact_ref`、`source_ids`、`domains`），由 `safe_event_data` 只放行这些白名单键与长度上限；全文、query、snippet、完整 URL 不进入安全投影，SSE 与 Trace 不泄漏网页正文。
6. **长文抓取复用既有 Artifact 通道。** 超过投影上限的正文由 Adapter 写入既有 Tool Result Artifact，结果里带 `artifact_ref` 与 `read_back`（`tool_result.read`），不新增 API、不把全文塞进事件或 transcript；引用投影把该来源标为已读。
7. **前端只展示服务端结论。** 前端不解析回答文本、不按 `source_id` 重新解析、不拼接 URL；来源卡片展示标题、域名、“已读正文/仅搜索摘要”与不可用文案。正文 Markdown 的链接统一走自定义安全渲染：仅 `http`/`https`、长度上限、拒绝凭据与危险协议，`target="_blank" rel="noopener noreferrer"`，不引入 `@lobehub/ui` 内建 citations（其 popover 会请求第三方 favicon 且 `window.open` 不带 `noopener`）。
8. **测试离线、可重复。** 合同测试用固定 `EventEnvelope`/`ToolResult` 验证投影与白名单；集成测试用真实 Runtime + SQLite Journal + 脚本模型 + `httpx.MockTransport` 完成“搜索→抓取→引用→回答”，并覆盖伪造/跨 Run 引用、Artifact 回读、压缩后重算；前端测试 mock transcript/SSE，不访问真实网络。

## 备选方案

- **把 sources 写进 `FinalAnswer` 契约**：`FinalAnswer` 已冻结，且引用是“对已提交结果的读时解释”，写进终态会产生版本迁移与历史消息失效问题，拒绝。
- **只发在流式 SSE delta**：刷新/追赶后无法重建、易重复渲染，且与“持久化终态为准”冲突，拒绝。
- **前端按 `source_id` 自行拼接/解析 URL**：等于把未校验的模型文本变成可点击链接，还会让仅搜索的页面被当作已读，拒绝。
- **使用 `@lobehub/ui` 内建 citations**：自动请求 `icons.duckduckgo.com` favicon、`window.open` 缺 `noopener`，违反“不自动加载第三方资源”，拒绝。
- **在 transcript/Inspector 投影完整搜索词或正文**：扩大敏感面与存储成本，且计划要求默认不记录完整搜索词/正文，拒绝；只给有界事实与已验证来源。
- **新建独立 Artifact API 或 Web 来源表**：`tool_result.read` 与 Tool Result Artifact 已能回读，新增表会引入第二套真相与迁移成本，拒绝。

## 后果

- 正面：引用永远来自已提交事实，伪造/跨 Run/仅搜索的引用不会变成已验证来源；`FinalAnswer` 与旧客户端契约不变；刷新、恢复、重试后引用由 transcript 一次性重建，不重复渲染；Inspector 可追溯但只看到有界事实；长文通过既有 Artifact 通道回读，不膨胀事件与消息。
- 代价：transcript 读取增加一次有界 Journal 扫描（最多 64 条引用、单 Run 事件）；引用只对 Journal 仍有结果的 Run 有效，历史 Run 若结果被清理则降级为无来源；前端需要新增来源组件与安全外链层，并维护“流式中不显示来源”的状态判断。
- 边界：P4 不实现真实 Provider 验证、SSRF/速率运营化与灰度（P5）；真实网络、真实计费记为 NOT RUN，需 Owner 单独授权。Inspector 不新增专用 UI，现有 facts 视图可展示白名单字段；前端测试不替代 backend 合同门禁。
