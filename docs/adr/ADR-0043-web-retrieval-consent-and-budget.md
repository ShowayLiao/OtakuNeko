# ADR-0043：网页检索的服务端同意、逐 Run 收窄与额度记账

- 状态：Accepted（2026-12-13）
- 日期：2026-12-13
- 关联：[ADR-0040](ADR-0040-web-retrieval-capability-boundary.md)（网页检索能力边界：默认关闭、网页不可信、人工确认、未知不重派）、[ADR-0001](ADR-0001.md)；[ADR-0033](ADR-0033-unified-context-contribution.md)（统一工具注册与组合）、[ADR-0035](ADR-0035-harness-run-inspector.md)（Run 追溯）、[ADR-0036](ADR-0036-tmdb-agent-access.md)（受控外部能力接入先例）
- 施工计划：[Web Retrieval](../superpowers/plans/2026-12-13-web-retrieval.md) §4（WEB-P2）
- 契约：[Web Retrieval v1](../contracts/web-retrieval-v1.md) §6–§9、§11

## 背景

WEB-P0 已固定契约边界（`web.search` / `web.fetch` 的能力、投影、审批判定与错误码），但能力如何进入真实 Runtime 尚未闭合：全局工具注册不等于某次 Run 被允许使用；服务端 Profile 与身份只应表达授权上界；一次 Run 的检索意愿必须在创建时冻结，并在消费任一额度前由受信任的服务端代码复验。

WEB-P1 已提供离线的搜索/抓取 Adapter（固定地址、严格请求体、零自动重试、超时/大小上限、Secret 边界）。WEB-P2 负责把两条能力经统一 ToolBundle 接入 Host 组合，并在 HTTP 入口、Runtime、Journal 与审批路由之间完成“默认关闭 + 逐 Run 同意 + 额度 + 恢复”的接缝。外部副作用必须可诊断、可对账，不得因重启或重放重复付费。

## 决策

1. **双闸门，默认关闭。** 部署配置 `OTAKUNEKO_WEB_RETRIEVAL_ALLOWED`（默认关闭）决定本部署是否提供网页检索；每个 Run 必须通过 `RunRequest.run_options["web_retrieval"]` 显式给出本次意愿。两者同时满足才在本次 Run 可见检索工具；任一缺失即在 Run 创建边界以 403 冻结（`web_retrieval_disabled` / `web_retrieval_not_authorized` / `web_retrieval_unconfigured`），不切换到其他路径。
2. **意愿在 Run 创建时冻结。** `web_retrieval{enabled: true, confirm_each_call?: bool (缺省 true)}` 经 HTTP 入口严格解析（未知字段、`enabled` 非 `true`、非布尔值一律 400），规范化后写入 `run_options["web_retrieval"]`。`RunRequest` 顶层字段与 `to_dict()` 字节形状不变；新客户端只新增 `run_options` 键，旧客户端请求恢复不受影响。计费主体只能是本次认证主体（调用方不能为他人计费：没有该字段，任何指定他人的尝试按未知字段拒绝）。
3. **服务端收窄，而非扩权。** 两项能力通过统一 `ToolBundle` 注册进 Host 的静态目录；部署开启时 `browser_agent_tool_grants` 把 `web-retrieval` 与 `web.execute` / `web.confirm` 加入 Profile 与身份 `capability_allowlist` / scope 上界（条件授予，与既有 media/bangumi 先例一致）。Run 创建或恢复时由受信任的准入代码（`SessionService` 的 `run_scope_resolver`）依据已冻结意愿对本次 `ExecutionContext` 做交集收窄：无同意、未授权、部署关闭或上界不含该能力时移除 web 能力与 scope；有效同意时按 `confirm_each_call` 保留 `web.execute`（必要时连 `web.confirm`）。resolver 从不向上界之外添加能力，绝不修改身份或 Profile，也不在全局 `BROWSER_AGENT_CAPABILITIES` 中静态加入检索能力。
4. **目录稳定。** 检索 Bundle 仅在构造期按配置条件组合，Run 内的工具目录与 digest 由既有 `ToolCatalogSnapshot` 机制冻结；开关变化只影响新 Run，不重写已提交 Run 的目录、系统提示或前缀，不影响无检索 Run 的恢复。
5. **额度在派发边界记账。** 每 Run 外呼上限为 `min(配置值, MAX_RUN_EXTERNAL_CALLS=8)`，由 Host 的 `WebRetrievalToolExecutionPort` 在统一 Executor 之后、HTTP 发送之前以 SQLite 条件 UPSERT（`external_calls < limit` 预留）执行，并在结果提交时记账；被本地拒绝的候选不占额度；发送后断流/崩溃的未知结果保守计入并单列对账，重放不重复消耗。
6. **批准参数与派发参数一致。** `web.confirm` 与部署放行、角色白名单、撤销状态必须同时成立，逐次确认由 ApprovalPolicy 路由（策略标识 `web-retrieval.confirmation`，`require_human_approval=true`）强制执行；该路由位于权限模式分派之前，因此 auto/full_access 也不能跳过人工确认。批准摘要覆盖本次 query/url，批准后参数变化必须重新确认；拒绝、超时、撤权与批准参数不一致均不派发。
7. **派发前复验。** 每次调用前复验当前配置、授权上界、已冻结的同意快照、实际付费主体、剩余额度与批准参数；任一变化（审批期间撤权、额度耗尽、配置关闭、主体不可计费）在发送前拒绝，不发送请求。
8. **恢复语义复用既有 Journal。** 派发前持久 Invocation intent，结果按既有 `ToolResult` / `unknown_outcome` / `WAITING_RECONCILIATION` 语义记录；已提交结果恢复不重复派发，未知结果不自动重试且可诊断；恢复的 Run 若已无检索授权，仍以已提交快照与 Journal 为准，不因当前配置变化改写历史。
9. **计费主体显式且受控。** 只允许按本次认证主体计费；`web_retrieval` 不提供指定他人账户的字段，HTTP 解析拒绝任何此类尝试。真实请求使用服务端配置的密钥（发送边界解析，不进入 RunRequest、事件、日志、Debug Capture、Trace 或 Eval）；未配置密钥即不可用（`web_retrieval_unconfigured`），离线测试只使用模拟传输。

## 备选方案

- **把检索能力静态加入全局 Profile/能力清单**：无法逐 Run 关闭，且让“未同意”的 Run 也可见，违反默认关闭，拒绝。
- **为每个 Run 动态派生新 Profile 表达开关**：Profile 是稳定身份上界，动态派生会破坏 Run 恢复时的目录与基线稳定，拒绝。
- **在 `RunRequest` 顶层新增字段**：破坏旧客户端字节兼容与已冻结契约，拒绝；`run_options` 是既有扩展点。
- **把额度记进 Run 状态而非 SQLite**：重启后丢失或重复抵扣，且无法对账，拒绝。
- **允许调用方指定任意计费账户**：越权计费，拒绝。
- **在 Runtime/Core 内写检索专用分支**：破坏 Core 通用性；用 Bundle/Policy/Port 扩展点即可，拒绝。

## 后果

- 正面：默认关闭且逐 Run 冻结；未授权、超额与撤销后的新请求在发出前拒绝；存在结果的恢复不重复派发，未知结果单列；旧客户端与无检索 Run 行为不变；密钥、完整请求与未过滤响应不进入事件、日志与评估。
- 代价：部署需显式配置开关、主体白名单与服务器密钥；`browser_agent` 组合新增条件 Bundle、审批策略与执行端口链；额度记账依赖 SQLite Journal（InMemory 实现仅承诺进程内且有测试覆盖）；真实网络请求在 P2 仍不执行。
- 边界：P3 的设置界面/聊天入口、P4 的来源与正文回读/Inspector、P5 的基准与真实供应商验证不在本 ADR；真实 Provider 计费、SSRF 与速率限制的外部验证记为 NOT RUN，需 Owner 单独授权。
