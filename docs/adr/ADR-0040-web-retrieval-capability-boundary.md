# ADR-0040：Web Retrieval 能力边界与默认关闭策略

- 状态：Accepted（2026-12-13，仅 WEB-P0 契约面；真实联网实现见后续批次）
- 日期：2026-12-13
- 关联：[ADR-0001](ADR-0001.md)（Core 边界与依赖方向）、[ADR-0033](ADR-0033-unified-context-contribution.md)（统一能力贡献）、[ADR-0022](ADR-0022-run-permission-modes.md)（Run 权限模式与注册式审批策略）、[ADR-0038](ADR-0038-context-management-contract-v1.md)（位置与持久化边界，仅作参考）
- 施工计划：[Web Retrieval 实施计划](../superpowers/plans/2026-12-13-web-retrieval.md)（WEB-P0–P5）
- 契约：[Web Retrieval Capability v1](../contracts/web-retrieval-v1.md)；`CONTRACTS.md` §1.10

## 背景

需求要求模型在用户同意后检索公开网页并读取单页内容，用于回答时效性问题。风险集中在四处：模型自主发起外呼、网页内容被当指令/记忆、费用与配额失控、结果未知时重复执行副作用。仓库现有 ToolBundle/Registry/ToolPolicy/Approval/Executor 旋转已能承载外部副作用能力与人工确认（ADR-0022、Batch07 effect windows、统一能力投影），但尚无 web 能力契约；直接照旧 OtakuNeko 代码实现会把 Core 与网络、业务耦合，违反依赖方向与信任边界。需要先用一份契约固定默认关闭、作用域、工具接口、审批矩阵、错误与未知结果语义，再分批判定实现。

## 决策

1. **能力定位。** `web-retrieval` 是 Core 通用 Capability（`capability_id="web-retrieval"`，version `1.0.0`，actions `search|fetch`），不是 OtakuNeko 业务包功能。Core 只提供契约、工具定义、确定性的审批判定与错误投影；网络客户端、搜索/抓取 SDK、API 密钥全部留在 `WEB-P1` 的 Adapter。
2. **默认关闭。** 只有 Run 显式携带 `run_options["web_retrieval"]` 且 Host 为该 Run 派生作用域时，Registry 才投影 web 工具；否则不出现工具、不出现“不可用”提示、行为与接入前逐字节一致。关闭语义是省略键，不接受 `enabled:false`。
3. **Run 级同意，提交时冻结。** 开关随 `UserInput.run_options` 持久化；`confirm_each_call` 默认 `true`（严格一侧）。用户取消、换会话、切换账号后新 Run 不继承授权；完整浏览器授权模型留给 `WEB-P5`。
4. **服务端派生作用域。** 作用域 `web.execute`/`web.confirm` 只由 Host/Application 从可信侧计算，经既有 Registry allowlist + `required_scopes` 门禁生效；模型参数、网页内容、Memory、ToolResult 不得授予或扩大作用域；派生函数 fail-closed。
5. **复用既有执行旋转。** 能力经 `ToolBundle` 组合进 Registry→Schema→ToolPolicy→Approval→InvocationIntent→Executor，不新增旁路、不新增专用 Run 类型、不新增持久化表；开关存既有 `run_options`，引用解析复用既有 ToolResult。
6. **注册式确定性审批策略。** 策略 `web-retrieval-approval-v1` 以既有 `approval.policy` 注册，只做收窄：版本不符/非法可信事实/作用域缺失 → `DENY`；含 `web.confirm` → `REQUIRE_HUMAN_APPROVAL`；否则 `ABSTAIN`。`DENY` 优先于任何模式与用户点击。
7. **强制人工确认。** `EXTERNAL_SIDE_EFFECT` + 非空 `approval_policy_ref` 使 web 能力在 `manual`/`auto`/`full_access` 三模式都进入人工确认；确认覆盖被展示的 `(capability, action, arguments)`，参数变化重新确认；不存在“自动模式静默外呼”。
8. **只读公开网页。** 仅 http(s) GET、无 Cookie/Authorization、禁 localhost/私网/链路本地/云元数据、重定向逐跳复验；响应只投影为有界纯文本（标题 300、摘要 500、正文 20000、URL 2048）。二进制/超大响应拒绝。
9. **错误宇宙冻结。** 所有失败映射为 `web.*` 码与协议分类（见契约 §4.4），`retryable` 恒 false；未登记错误码视为 Adapter 缺陷。异常文本不得直接注入对话。
10. **未知结果不重派。** 调用破坏性外部副作用：`idempotency_requirement=REQUIRED`、`retry_class=NO_RETRY`、`reconciliation_mode=QUERY`。结果未知 → `unknown_outcome` → Run `WAITING_RECONCILIATION`，保留 `pending_invocation_ref` 并先对账/人工核对；不自动重试、不新建 invocation。用户拒绝审批不是失败，不计费、不重试。
11. **额度与费用是服务端事实。** 每 Run ≤8 次外呼、≤4 个不同 fetch URL、两次外呼间隔 ≥30s、搜索/读取超时 20s/30s；额度用尽返回 `web_quota_exhausted`（`budget`），不使 Run 失败；费用未知不得记 0 或“免费”；Provider 未配置时在运行前拒绝启用，不回退到假搜索。
12. **网页内容不可信，引用单向。** 标题/摘要/正文/链接只作数据，禁止成为系统指令、记忆、授权或审批依据；`WebSourceReference` 只由已提交的 Run/Invocation/结果序号派生，伪造引用不获得验证；持久化解析属 `WEB-P4`。
13. **Core 不联网。** `harness_core` 不导入 HTTP/网络/供应商 SDK，架构检查覆盖；密钥仅 Adapter 在发送边界解析，不进入事件、日志、Trace、ContextSnapshot。
14. **兼容优先。** 无开关时 `RunRequest.to_dict()` 不新增键；旧客户端字节兼容；旧 Run 恢复、切换模式、关闭功能不改变既有能力可见性；HTTP 白名单新增在 `WEB-P2` 完成，不提前破坏旧请求。
15. **分批实施、真实联网另授权。** P0–P5 按计划顺序推进；真实 Provider/联网/付费调用只允许在 Owner 单独授权的环境执行，未实现项不得宣称可用。

## 备选方案

- **Core 内置通用 HTTP 工具/网络客户端**：违反“Core 不联网、不持密钥”与依赖方向，且无法在不引入供应商依赖的前提下定义抓取语义，拒绝。
- **每 Run 默认开启、仅靠 Prompt 约束**：无用户同意、无代码权限，网页内容可诱导外呼与越权，拒绝。
- **复用旧 OtakuNeko 检索实现**：旧代码非新架构权威、含业务与网络耦合，作为行为参考可以，作为直接实现拒绝。
- **新增专用 Run 类型或专用执行器旁路**：绕过统一 Registry/Policy/Approval/幂等与 Journal，破坏审计与恢复语义，拒绝。
- **auto/full_access 跳过确认**：用户不可见外呼与费用，违反最小暴露；由策略在三种模式强制人工确认，拒绝跳过。
- **把引用/费用另建存储或表**：违反 ADR-0001 数据所有权与“不新增持久化”约束，复用既有 ToolResult/Event/`run_options` 即可，拒绝。

## 后果

- 正面：默认零暴露；外呼只有用户显式同意且每次可见确认才发生；网页内容与来源始终是数据；未知结果不会被重复执行；实现完全复用既有旋转，可离线测试与回放。
- 代价：默认 `confirm_each_call=true` 使每 Run 多次确认，交互成本高（后续 UI 提供一次或每次的取舍，但仍保持人工可见）；auto/full_access 用户会感知 web 能力“例外”地要求确认；真实 Provider、网络与费用仍是 NOT RUN，`WEB-P1+` 才可验收。
- 兼容与边界：关闭时与旧行为逐字节一致；`RunRequest.to_dict()` 保持旧客户端兼容；P0 仅 Core 契约与离线测试，HTTP 白名单、前端、引用持久化、真实联网分别属 P2–P5；Provider 缓存/计费与运营化（密钥轮换、SSRF 全量审计、灰度回滚）属 `WEB-P5`，不在本 ADR 范围。
