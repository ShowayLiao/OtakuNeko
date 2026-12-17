# ADR-0045：网页检索的 GUI 配置投影、逐 Run 同意入口与人工确认呈现

- 状态：Accepted（2026-12-13）
- 日期：2026-12-13
- 关联：[ADR-0040](ADR-0040-web-retrieval-capability-boundary.md)（能力边界与“默认关闭、网页不可信、人工确认、未知不重派”）、[ADR-0043](ADR-0043-web-retrieval-consent-and-budget.md)（服务端同意、逐 Run 收窄与额度）、[ADR-0022](ADR-0022-registered-approval-policy.md)（注册式审批策略）；[ADR-0033](ADR-0033-unified-context-contribution.md)（统一工具注册）
- 施工计划：[Web Retrieval](../superpowers/plans/2026-12-13-web-retrieval.md) §4（WEB-P3）
- 契约：[Web Retrieval v1](../contracts/web-retrieval-v1.md) §2、§5、§11.7–§11.8

## 背景

WEB-P0 冻结了能力、投影与审批判定，WEB-P1 提供了离线 Adapter，WEB-P2 完成了服务端双闸门、逐 Run 同意、收窄、额度与恢复。但 GUI 还没有任何入口表达“本次 Run 是否愿意使用网页检索”，也没有地方展示部署是否提供该能力、谁承担费用、额度上限是多少，人工确认面板也不会提示网页检索的特殊后果。

P3 的约束是：GUI 只是**意愿与事实的呈现层**，不能成为授权来源。开关、计费主体、额度与密钥状态必须由服务端裁决；客户端只能请求“更少”而不能请求“更多”；关闭部署必须用稳定原因码解释，而不是静默隐藏。

## 决策

1. **单向只读配置投影。** 新增 `GET /api/v2/agent/web-retrieval/config`，返回 `schema_version`、`deployment`（`available`、`unavailable_reason`、`billed_principal`、`estimated_unit_price`、`key_configured`、`max_calls_per_run`、`max_fetch_urls_per_run`、`max_search_results`）与调用者自己的 `preferences`。该投影不包含 Provider 密钥、Endpoint、其他主体的配置，也不包含任何可写字段；金额是部署声明的展示字符串，后端不把自由文本当作计费真相。
2. **两个偏好与一个 Run 意愿分离。** 用户的“允许付费调用”与“逐次确认”偏好存于既有设置服务的新 key `web_retrieval`（`{"allow_paid_calls": bool, "confirm_each_call": bool}`，默认 `false` / `true`）；它们只作为 GUI 默认值。真正的 Run 意愿在发送时冻结到 `RunRequest.run_options["web_retrieval"]`，运行中再改偏好不影响当前 Run，也不会重写已提交目录。
3. **发送时冻结，客户端只能收窄。** 聊天输入区的开关在发送时取值并冻结；关闭部署、未授权或未配置时开关不出现/禁用并展示对应原因码，不发送 `web_retrieval`。服务端仍按 §11.2/§11.3 复验，GUI 不是授权来源。
4. **审批面板只做呈现增强。** `capability_id === "web-retrieval"` 的审批复用既有 `display_arguments` 展示工具名、query/url、估算单价（部署声明）与单 Run 上限，并明确“网页内容不可信、批准只对本次参数有效”；不新增 RPC 字段、不改变其他能力的审批 UI 与行为。确认策略仍由 Host 的注册式 ApprovalPolicy 裁决。
5. **费用/额度状态只读展示。** 当前 Run 是否“已允许”、是否“已调用 N 次”由既有活动事件按 `capability_id` 派生，不新增持久化；费用未知时显示“未知”，不写 0。
6. **设置页只写两个开关。** 可用性、付费主体、估算单价、密钥状态与额度上限只读；只有 `allow_paid_calls` 与 `confirm_each_call` 可写，并走既有 `PATCH /api/v2/settings` 幂等写入。关闭部署时两个开关禁用但保留当前值展示。
7. **测试离线。** 前端测试 mock 配置接口与聊天 API，覆盖可用/不可用/未授权三种状态、发送时冻结、审批面板增强、设置持久化；不访问真实网络，不使用真实密钥。

## 备选方案

- **把 Run 意愿也存进设置**：设置是长期偏好而非本次 Run 意图，容易在恢复的 Run 上产生歧义，拒绝；Run 意图留在 `run_options`。
- **由前端决定是否展示工具/审批**：工具可见性由服务端收窄与目录决定；前端展示只决定“输入框能否携带开关”，拒绝把授权判断放到客户端。
- **在配置投影中返回真实密钥状态细节或 Endpoint**：扩大秘密面，违反 ADR-0040 的 Secret 边界，拒绝；只返回 `key_configured` 布尔。
- **为用户新增强制确认策略或费率表**：费率与策略由部署与服务端契约固定，GUI 只展示声明值，拒绝在前端引入第二套真相。
- **在审批 payload 中增加网页专用字段**：需要新的协议版本与旧客户端兼容成本，且 `display_arguments` 已足够，拒绝。

## 后果

- 正面：GUI 有明确的逐 Run 同意入口与关闭态解释；配置/费用/额度事实集中在一个只读投影；审批呈现提示网页内容不可信；偏好与本次意愿分离，运行中切换不影响当前 Run；旧客户端与无检索 Run 行为不变。
- 代价：新增一个 HTTP 读接口与一个设置 key；前端需要维护三态（可用/不可用/未授权）与发送冻结语义；费用与密钥状态只读展示需要部署显式配置。
- 边界：P3 不实现来源卡回读（P4）、真实 Provider 验证与 SSRF/速率运营化（P5）；真实网络、真实计费记为 NOT RUN，需 Owner 单独授权。前端测试不替代 backend 合同门禁。
