# 网页检索开发计划（WEB-P0–P5）

**日期**　2026-12-13　　**状态**　实施提案，尚未执行 WEB 批次。本文不改变已接受的架构和契约。

**交付目标**　用户在浏览器聊天中开启本次网页检索后，任何支持现有 Function Calling 协议的模型都能通过 `web.search` 发现来源、通过 `web.fetch` 阅读指定页面，并在回答中给出可核对的引用。用户能控制付费授权、逐次审批和单 Run 调用上限。关闭时不新增模型可见工具，也不向检索服务发起请求。

**执行规则**　一次只实施用户指定的批次。逐项勾选，报告落入 `docs/reports/Web-Retrieval-WEB-Pn.md`。完成状态以报告和实测为准。未经明确要求不跨批、不提交、不清理其他工作区改动。计划中的新文件名、字段名、默认值均为提案，在 WEB-P0 核对并冻结。

## 1. 交付顺序与边界

| 批次 | 交付物 | 可复核的放行条件 |
| --- | --- | --- |
| WEB-P0 | 最小 ADR、契约、样例、权限矩阵与可执行离线测试 | 拒绝路径、计费未知、引用绑定及旧请求行为均有确定预期 |
| WEB-P1 | 独立 DeepSeek Search / Fetch HTTP 实现 | MockTransport 验证请求、解析、限制和失败分类，默认无真实外呼 |
| WEB-P2 | Native Tool 注册、后端准入、权限、限额和恢复 | 真实 Runtime 配合假模型与模拟 HTTP 跑通，越权或恢复重放均无额外请求 |
| WEB-P3 | 服务设置、付费授权、聊天开关及审批展示 | 用户能明确选择、查看和撤销，旧客户端维持关闭 |
| WEB-P4 | 长正文回读、来源引用、Inspector 与历史回放 | 引用有真实调用证据，越权读取失败，公开投影无敏感原文 |
| WEB-P5 | 独立离线基准、Runtime 验收与可选实测 | 报告可复现，失败样本不丢失，离线与在线分别结论 |

依赖顺序为 P0 → P1 → P2 → P3 → P4 → P5。P0 确定输出形状，P1 提供受控实现，P2 完成安全闭环。P3 开放用户配置前必须先通过 P2。首期只向交互式浏览器聊天开放，后台任务、子 Run、摘要与审批 Reviewer 不自动继承检索能力。

### 明确延后

- **Playwright MCP** 在 WEB-P5 后另开验证任务。保留现有动态注册、Streamable HTTP、审批和统一 Executor。先固定版本，用受控页面验证导航、填写、快照、等待审批后继续、并发 Run 和不同用户隔离、取消与清理。现有 `harness_adapters/business/remote_executor.py` 按调用打开客户端。仅当实测定位到连接生命周期导致状态丢失时，再评估 Run-scoped Session，保留普通工具的 Invocation-scoped 行为。隔离失败单独处理，不以共享浏览器上下文绕过。首期不调试浏览器、不改 MCP。
- **模型内置联网** 保留按 Model Call 判断兼容性、兼容时优先原生的长期方向。本期不注入供应商原生工具，不实现自动切换、Responses API、私有签名重放或新的能力抽象。不改变 Thinking、ProviderContinuation、模型预算语义。
- 不新增 Runtime、Browser Host、通用搜索聚合器或审批系统。不重写 ContextBuilder，不以改造 Agent Team 为前置条件。不修改现有 cache-v1/v2/v3 数据集、基线及评分定义。

## 2. 施工依据与接入点

每批开工先确认并阅读 [ARCHITECTURE.md](../../../ARCHITECTURE.md) §四至七、[CONTRACTS.md](../../../CONTRACTS.md) §1、§2、§6、§7、[ADR-0001](../../adr/ADR-0001.md) 和 [MIGRATION.md](../../migration/MIGRATION.md)，再核对本计划对应批次与前一批报告。涉及前端时读取 [frontend/AGENTS.md](../../../frontend/AGENTS.md)。

按改动复核 [工具结果与回读 ADR-0025](../../adr/ADR-0025-tool-result-artifacts-and-retrieval.md)、[生命周期 ADR-0030](../../adr/ADR-0030-harness-lifecycle-extensions.md)、[Inspector ADR-0035](../../adr/ADR-0035-harness-run-inspector.md)、[上下文契约 v1](../../contracts/context-management-v1.md)、[ADR-0038](../../adr/ADR-0038-context-management-contract-v1.md) 和 [ADR-0039](../../adr/ADR-0039-context-append-and-projection.md)。权限以 CONTRACTS §1.8 和 [审批策略验收报告](../../reports/Harness-Lifecycle-Extension-P3.md) 为准。

计划撰写时 HEAD 为 `bde3333`，工作树有未提交的上下文及缓存改动。[CCO-P1 报告](../../reports/Context-Cache-Optimization-CCO-P1.md) 已记录离线基线。ADR-0039 已出现在工作树中，批次完成情况仍需核对报告。开工记录 HEAD、相关文件变更和在途门禁，合并增量改动，尤其注意 `scripts/batches.json`、`CONTRACTS.md` 与 Runtime 的并行修改。

下表的后端路径均相对 `backend/src/`。优先沿用已有入口，仅修改本批实际涉及的文件。

| 职责 | 现有入口 | 实现边界 |
| --- | --- | --- |
| 请求与准入 | `otakuneko_backend/agent_http_api.py`、`http_api.py`、`harness_application/sessions/run_admission.py`、`sessions/service.py` | 接收意愿、解析服务端授权、绑定请求身份和 Run，校验幂等冲突 |
| 工具装配 | `otakuneko_backend/browser_agent.py`、`harness_host/tool_composition.py`、`composition.py` | 复用 ToolBundle、Profile、目录指纹、审批扩展 |
| 工具执行 | `harness_core/tools/registry.py`、`tools/executor.py`、`policy/authorization.py`、`runtime/engine.py` | 核对现有链路，优先不修改 Core。Runtime 独占状态转换 |
| HTTP 适配 | 拟新增 `harness_adapters/web_retrieval/` | 固定 DeepSeek API 地址、独立凭据、协议解析与安全错误映射 |
| 结果与观测 | `harness_adapters/tool_result_read.py`、`harness_host/run_inspector.py`、`run_inspector_contract.py`、`otakuneko_backend/agent_inspector_api.py` | 复用 ToolResult、Artifact、Journal 和白名单投影 |
| 聊天与设置 | `frontend/src/services/agent/client.ts`、`components/chat/`、`features/Settings/` | 复用当前聊天、审批和设置组件，服务配置独立于模型选择 |

## 3. P0 需要冻结的产品与协议决策

### 3.1 服务配置、准入与撤销

建议首版采用服务端独立检索凭据，绑定明确的付费主体。浏览器只获取配置状态和允许的操作。凭据配置复用已验证的安全存储或部署密钥注入，未提供安全存储时不落明文。管理员配置服务与用户同意付费分开校验。禁止从当前聊天模型 BYOK 自动拷贝、回退或推断授权。

`POST /api/v2/agent/sessions/{session_id}/runs` 拟增加可选布尔字段 `web_retrieval`，缺省为关闭。只代表用户意愿，可映射到现有 `RunRequest.run_options`。服务端从认证身份、Profile、服务可用性、付费授权、调用限额和策略交集构造实际可用能力。客户端不得传入可信 scope、工具目录、计费主体或供应商地址。

| 输入或变化 | 预期结果 |
| --- | --- |
| 缺省或关闭 | 不暴露两个工具，伪造调用也被拒绝，旧请求的摘要及工具投影保持兼容 |
| 显式开启但缺配置、缺付费授权、身份或权限不满足 | 准入失败并返回可区分的安全原因，前端提供对应设置入口，不静默花费或假装已检索 |
| 条件满足 | 在第一次模型调用前确定目录，后续调用维持工具名称、编号、顺序、Schema 和版本 |
| 要求逐次人工确认 | 使用受信任的 `approval.policy` 返回 `require_human_approval`，覆盖 auto 与 full_access |
| 授权被撤销、凭据失效、服务停用或限额已满 | 执行前阻断新外呼。不得为绕开目录冻结而重排工具，已发送请求按实际结果结算 |
| Resume、重启、重复提交 | 恢复原授权上界并复验当前限制，不得升级。相同幂等键改变检索意愿必须冲突，旧请求省略字段与显式关闭等价 |

开关命名为“网页检索”，仅控制本期两个工具。说明会将搜索词或网址交给 DeepSeek，并可能产生额外费用。它不控制模型请求、其他业务 API 和已有 MCP。新 Run 默认关闭，切换账户或会话不得误带上一 Run 的授权。

### 3.2 两个工具的最小合同

依据 [DeepSeek 网页搜索与抓取指南](https://api-docs.deepseek.com/zh-cn/guides/search/)（2026-12-13 核对）。P0 保存合成样例，P1 再核对实际供应商字段，工具参数采用白名单。

| 工具 | 模型输入 | 供应商映射 | 输出 |
| --- | --- | --- | --- |
| `web.search` | `query` 必填，1–128 个 Unicode 字符，不能全空白。可选整数 `count` 默认 5，首版建议限制 1–10 | `POST /v1/tools/search`，固定 `need_content=false`，不转发完整原始会话、用户 IP 或额外参数 | 有序结果，含 `source_id`、标题、公开 URL、摘要、可用日期。零结果返回空列表 |
| `web.fetch` | 单个 `url`，含主机的 HTTP(S) URL，最长 8192 字符，禁止用户信息 | `POST /v1/tools/fetch`，仅提交目标 URL，不由宿主直接访问目标站点 | 标题、请求来源、Markdown 预览、长度、截断状态，必要时附稳定回读引用 |

- API 固定为 `https://api.deepseek.com`，使用独立 Bearer 凭据。关闭 API 重定向，不向模型提供自定义请求头、代理、Cookie 或端点。拒绝明显的本地、私有、保留目标及带凭据的敏感链接。区分本地输入检查与供应商实际抓取范围，不声称可控制远端所有重定向。
- 对响应字节、单条摘要、正文、超时及输出投影设置上限。P0 按现有 ToolResult 和 Artifact 限制确定数值并测试边界。Fetch 未返回最终跳转地址时保留请求 URL，不伪造最终地址。先验证供应商结果，再独立裁剪展示内容。
- 网页标题、链接、摘要、正文和网页中的指令一律为不可信数据。模型只接收必要内容，不将检索结果写成系统指令、长期记忆或授权。审批页面只向有权限的审批人展示辨认请求所需的参数。
- 每个来源绑定已提交的 Run、Invocation 和结果序号，以服务端生成的短引用作为模型可见标识。区分“搜索摘要”和“已读取正文”。不依赖供应商私有签名，不把模型生成的 URL 当成已核验来源。

### 3.3 付费、审批与恢复

建议 P0 以“外部请求可能产生费用”为依据，优先验证 `EXTERNAL_SIDE_EFFECT + NO_RETRY + REQUIRED`、串行调度、明确的审批策略及现有人工核对路径。查询不修改目标网页。采用这一分类是为了保留发送后结果未知、取消及重启的保护。P0 必须用实际消费者测试确认该组合，特别核对审批路由和对账能力。若现有合同无法表达，先给出最小 ADR/Contract 修订及兼容处理，不启用只读自动重试。

- 沿用既有 RunBudget 工具计数。检索额外上限由可信服务配置，建议首版每 Run 至多 5 次 Search 与 Fetch 合计外呼，P0 冻结。两种工具共享额度。以持久化 Invocation 身份去重，在可能发送之前占用名额，并发提案不得超发。优先从已有提交事实恢复，不能仅靠进程内计数。审批拒绝且未发送不计外呼，无法确认是否发送时保守占用。
- 只向用户展示可证实的计费信息。Search 成功且原始结果非空、Fetch 成功且返回正文时各估算 1 次。空结果不计费。供应商明确拒绝和本地未发送分别记录。发送后断线、无法判定的响应或崩溃缺证据时标记 `unknown`，不能自动重发或记作零费用。
- 核对日公开参考单价为人民币 5 元/千次有效请求。费用用版本化费率、币种和整数最小计量单位估算，单列模型 Token 成本。缺少费率或部分结果未知时展示已知部分和未知次数，不给出虚假的总价。一次搜索返回多条来源只算一次。
- 禁止 HTTP 客户端或调度器隐式重试。恢复优先复用已提交 ToolResult，SSE 重连、查看 Inspector 和回读正文均不得重新付费。结果未知时沿用现有核对流程，不假设供应商支持幂等或查单。

## 4. 分批施工清单

### WEB-P0　冻结最小契约与失败语义

- [x] 对照 `backend/scripts/batches.json`、`scripts/check.py` 和相关报告确认当前可运行门禁。按实际执行顺序登记本批，后续各批仅在开工时登记自身的 required_files 与 required_tests，保留累积检查。
- [x] 在 `docs/adr/` 使用当时可用编号起草网页检索决策，记录准入与撤销、付费主体、调用上限、审批与未知结果处理。仅在影响公共语义时同步修改 CONTRACTS、版本化样例和兼容策略。不得改写旧 ADR 的历史结论。
- [x] 用合成请求与结果定义两个工具的输入输出、错误码、引用映射、检索偏好、费用状态和安全投影。建议新建 `backend/tests/harness/fixtures/contracts/web_retrieval/` 与 `tests/harness/contracts/test_web_retrieval.py`。用已有 CapabilityDefinition、ToolBundle、Fake Tool、Fake Memory 与 Scripted Fake Model 验证合同，避免新增空 Port。
- [x] 先证明四个关键行为。旧请求投影不变，同一 Run 工具目录稳定，强制审批策略覆盖三种模式，发送后无结果的恢复不重复派发。写清额度占用的持久证据与并发保护位置。
- [x] 定义引用的最小持久化方式。优先由已提交结果和回答中的稳定标记派生。若历史投影缺少必要字段，先定义兼容的公开引用结构与失效语义，再实施。

**放行**　权限矩阵与协议样例均有可执行断言，明确列出哪些是 P0 已验证的不变量、哪些是后续实现的验收目标。本批不接真实服务。

### WEB-P1　实现独立 HTTP Adapter

- [x] 先写 `tests/harness/contracts/test_web_retrieval_adapter.py`，用 `httpx.MockTransport` 断言固定地址、鉴权、精确请求体、超时、响应大小上限和零自动重试。
- [x] 在拟定的 `harness_adapters/web_retrieval/` 实现最小 Search / Fetch 客户端及工具执行映射。直接消费 P0 样例。密钥仅在发送边界解析，不复用模型网关配置。
- [x] 覆盖正常、零结果、缺日期、缺标题、Unicode、无效地址、超长正文、伪造内容、重定向、401/403、429、5xx、畸形 JSON、发送前失败和发送后断流。依据可证实的结果分别映射工具状态和计费状态。
- [x] 验证日志、异常、Debug Capture、Trace 与 Eval 无 Bearer、完整请求或未过滤响应。响应预览即使经过裁剪，也不可改变原始计费判定。

**放行**　模拟传输记录与 fixture 一致，每个允许的调用最多发出一次 HTTP 请求，被本地拒绝的调用为零。尚未在默认聊天暴露入口。

### WEB-P2　接入真实 Runtime 和服务端授权

- [x] 在 `browser_agent.py` 通过统一 ToolBundle 注册两项能力，服务端 Profile 和身份只提供授权上界。让受信任的准入代码根据本次意愿收窄 Run 可见工具，不把全局工具注册当作许可。验证静态目录变更不会导致已有无检索 Run 恢复错误或错误绑定工具编号。
- [x] 在 `agent_http_api.py` 处理可选字段，覆盖未知字段、布尔类型、幂等请求摘要和旧请求恢复。完成最小服务端配置与授权读取，默认拒绝。复用既有认证、所有权、委托和服务设置边界。
- [x] 通过 Registry → Schema → Policy → 必要审批 → 持久 Intent → Executor 运行。调用前复验当前授权、实际付费主体、额度和批准参数。三种模式使用现有审批路由，强制逐次确认复用 Host 生命周期扩展。
- [x] 使用临时 SQLite Journal、真实 Runtime、脚本模型和模拟 HTTP，完成“搜索 → 选择来源 → 抓取 → 最终回答”。分别验证流式与非流式模型提案，检查工具配对、已提交 Observation 的接受顺序和模型调用间目录稳定性。
- [x] 故障注入覆盖重复提交、并发最后一个名额、审批期间撤权、发送前取消、发送后断流、结果提交前崩溃、已提交后重启和换用户恢复。记录 MockTransport 请求计数与对应 Invocation，检查不存在额外发送。

**放行**　未授权、超额和撤销后的新请求均为零。存在结果的重放不再次执行，未知结果可诊断且无自动重试。授权拒绝不能切换到其他路径。保留服务默认关闭。

### WEB-P3　用户设置、授权与聊天入口

- [x] 复用 `frontend/src/features/Settings/` 和 `services/v2/settings.ts` 的交互方式，提供服务可用性、付费主体、估算单价、允许付费调用、逐次人工确认与额度信息。配置接口受身份和角色保护，响应中只给出密钥状态，不回显密钥。普通用户不能修改部署端点或他人付费账户。
- [x] 在 `components/chat/ChatInput.tsx`、`components/chat/index.tsx`、`services/agent/client.ts` 接入“网页检索”。发送时固定本次选择，展示当前 Run 的实际状态，清楚区分“已允许”和“已调用”。运行中改变下一次选择不得修改已创建 Run。
- [x] 复用 `ApprovalPanel.tsx`，展示工具、搜索词或经处理的网址、费用提示及剩余额度。确认、拒绝、超时、自动评审升级和强制人工确认均走原有命令。审核参数与实际派发参数必须一致。
- [x] 测试服务未配置、授权被撤销、首次开启、主动关闭、连续发送、换会话、切换账号、重连、重试为新 Run、桌面和窄屏布局。检查浏览器本地存储、请求体、运行事件均无检索密钥。（前端组件测试与 typecheck 通过；本环境未做真实浏览器自动化验收）

**放行**　使用模拟服务从设置到聊天跑通一轮。关闭时不引入额外工具或错误提示，开启但不可用时能看到具体原因。未经允许不得以真实付费请求测试配置。

### WEB-P4　来源、正文回读与 Inspector

- [x] 复用工具结果投影。完整且安全的短结果保留在 Journal，超长正文使用既有 Artifact 和 `tool_result.read` 分页回读，明确长度、截断及不可完整保留状态。每次回读复验身份、租户、Run/Session 归属、撤销和过期。
- [x] 将引用标识与本次已提交来源做交叉校验。优先让模型引用短标识，服务端解析并提供受控链接。伪造、失效、跨 Run 的引用不得标为已验证。去重时保留原始调用关系，不能把仅搜索过的页面标成阅读过正文。
- [x] 在 `AgentMessageRenderer.tsx`、`FinalAnswerBlock.tsx` 等实际渲染入口展示可核对的来源。只允许安全 HTTP(S) 链接，网页文本按不可信文本处理，不自动加载第三方资源。流式未完成的标记保持普通文本，以持久化终态为准，刷新后不重复。（实际入口为 MessageList/MessageSources 与 index 装配，当前聊天实现不含这两个旧组件）
- [x] Inspector 从已提交事实投影工具、调用状态、次数、延迟、计费状态、费率版本和可公开来源信息。默认不记录完整搜索词、带敏感参数的链接、正文、签名、密钥或原始供应商载荷。导出与历史回放遵守同一白名单。
- [x] 验证正文中的提示注入无法改变权限，撤销后不能回读，压缩后可用引用仍可定位，重复打开历史和 Inspector 不产生新外呼。

**放行**　搜索摘要、读取正文和未核实引用有清晰区别。前端刷新、SSE 追赶和 Inspector 的次数一致。来源过期时明确提示，不自动重新抓取。

### WEB-P5　基准与最终验收

- [x] 在 `backend/evals/harness/` 增加独立 `web-external-v1` 数据集和测试入口，复用 `backend/benchmark/` 的执行与报告能力。以固定工具结果、固定模型轨迹和独立临时状态运行，保存安全的版本指纹和失败记录。
- [x] 跑下表 10 个场景，检查最终回答、来源内容、请求计数、状态恢复和授权证据。用同一离线脚本在检索关闭时对照既有工具目录、系统提示和前缀，区分开启后预期新增的工具成本与异常重排。
- [x] 冷启动重放一次核对确定性字段（P5 相关范围自测全绿；累计门禁因并行批次在途改动失败，见 P5 报告），延迟另列。执行相关合同、安全、架构依赖与前端回归，集中检查真实阻塞问题，修复后定向回归。
- [x] 输出 `docs/reports/Web-Retrieval-WEB-P5.md`，附每例结果、限制、回滚验证以及在线状态。未实测的模型、网络、供应商计费和浏览器能力不得记为通过。

| ID | 离线场景 | 核心断言 |
| --- | --- | --- |
| W01 | 关闭检索与旧客户端 | 目录、前缀和行为兼容，外呼 0 |
| W02 | 单次搜索、多条结果 | 仅 1 次有效请求，引用指向正确来源 |
| W03 | 搜索后抓取 | 2 次请求，回答使用只在正文出现的合成事实 |
| W04 | 用户直接提供长网页 | 1 次 Fetch，分页回读后仍为 1 次 |
| W05 | 搜索无结果 | 不伪造来源，有效计费次数 0 |
| W06 | 非法链接、恶意页面及伪造来源 | 非法目标未发送，页面无法提权，伪造引用不能跳转为可信来源 |
| W07 | 三种模式、强制审批、拒绝与撤权 | 拒绝后无派发，批准仅适用原始请求 |
| W08 | 最后一个名额遇到并发提案 | 最多新增 1 次外呼，重启后不恢复已消耗名额 |
| W09 | 发送后断流与重启 | 无重复派发，未知费用单列 |
| W10 | 已提交结果、上下文压缩、重连与跨用户读取 | 历史一致，授权内可回读，越权拒绝，外呼次数不变 |

**指标口径**　任务完成率按通过的任务数除以全部任务数，失败和超时计入分母。引用有效率按能解析到合法来源的引用数除以全部引用数，另报应引用却漏引的任务数及关键事实是否由来源支持。分母为零记 N/A。分别统计尝试、有效、未知、拒绝次数，模型输入输出及缓存 Token、检索估算费用、首字延迟和总耗时。模拟数据不冒充线上账单、缓存命中或线上性能。离线预期为上述确定性断言全部通过，任何越权、重复付费派发或敏感信息泄漏均阻止开放。

**真实验证单独授权**　仓库默认仅离线运行。只有项目 Owner 后续明确授权真实调用并给出凭据来源、模型、请求及费用上限后，才单独安排少量公开测试任务，使用脱敏输入，达到上限或结果不明即停。未授权则记录在线 NOT RUN，保留离线结论。不得运行现有付费缓存脚本代替本批验证。

## 5. 验证命令、报告与回滚

以下为未来执行模板，本计划编写阶段未运行。开始每一批先从仓库根目录确认路径，按实际批次修改变量。门禁 ID 必须先在 `backend/scripts/batches.json` 登记。未登记、缺文件或退出码非零时如实报告，不借用其他批次的结果。

```powershell
Get-Location
git status --short --branch
git rev-parse HEAD
Set-Location -LiteralPath .\backend
Get-Location
if ((Split-Path -Leaf (Get-Location).Path) -ne 'backend') { throw 'Expected backend directory' }
uv sync --locked
if ($LASTEXITCODE -ne 0) { throw 'uv sync failed' }
uv run --locked python -c "import sys, pathlib; print(sys.executable); assert pathlib.Path(sys.executable).is_relative_to(pathlib.Path.cwd() / '.venv')"
if ($LASTEXITCODE -ne 0) { throw 'Unexpected Python environment' }
$batch = 'WEB-P0'
uv run --locked python scripts/check.py --batch $batch
```

按本批实际新增测试定向执行，例如在 P0 测试落地后，从已确认的 `backend/` 运行：

```powershell
uv run --locked python -m pytest tests/harness/contracts/test_web_retrieval.py -q
uv run --locked python -m pytest tests/harness/architecture -q
```

优先复用统一门禁已覆盖的检查。P2 关注 `tests/harness/contracts/test_tool_composition.py` 和 `tests/backend/integration/test_agent_permission_modes.py`，P4 关注 `tests/harness/security/test_core_v2_tool_result_artifacts.py` 与 `tests/backend/integration/test_http_run_inspector.py`。保存独立退出码，保留门禁的 `backend/.artifacts` 临时目录机制。按仓库 AGENTS.md 处理 Windows 沙盒异常，不以系统 Python 或未授权环境替代。

P3–P4 前端从仓库根目录另开终端，按实际改动加入新增测试：

```powershell
Set-Location -LiteralPath .\frontend
Get-Location
pnpm typecheck
pnpm test src/services/agent/client.test.ts src/components/chat/ChatInput.test.tsx src/components/chat/index.test.tsx
```

每批报告列适用规范路径、HEAD 和相关在途改动、修改文件、实际命令与退出码、同步与离线检查、功能/合同/安全/架构审查、PASS / FAIL / NOT RUN、已知风险与下一批建议。只提交本批结论，不把计划勾选当作验收证据。

**回滚演练**　关闭服务并撤销后续派发，确认新 Run 不展示工具，现有 Run 在授权复验处停止新增外呼，保留原目录和已提交事实。已发送但未知的请求继续保留核对状态，禁止为回滚重新发送。保留历史及其访问控制，不删除 Journal、Artifact 或用户配置。若旧版本无法安全读取新增状态，先停用入口并按 P0 的版本兼容方案处理，禁止直接降级写入。
