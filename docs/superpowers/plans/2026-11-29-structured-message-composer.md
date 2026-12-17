# OtakuNeko 结构化消息与聊天输入框实施计划

> 实施者按阶段复选框推进。每阶段先落实契约与定向回归，再接入实际消费者。当前请求交付计划，P0–P8 的执行状态均以 `docs/reports/` 为准。

**目标**　让正文、作品引用、文字选区、逐条评论及图片和文件沿同一消息链路发送，并可从历史记录恢复。

**架构**　Composer 提交结构化 `UserInput`，Session Application 负责接纳、资源授权和 Transcript，Runtime 负责 Run 与 Journal，ContextBuilder 负责每次调用的模型投影。业务引用在应用层解析，模型适配器处理供应商格式。

**技术栈**　现有 Python、uv、SQLite、pytest、React、TypeScript、Vitest、Playwright 与 Agent HTTP/SSE。

## 交付顺序

| 执行批次 | 阶段 | 可交付结果 |
| --- | --- | --- |
| 第一批 | P0–P3 | 契约、准入、历史投影、媒体与文字解析、上下文和压缩通过离线验证 |
| 第二批 | P4–P5 | **首个正式里程碑**。作品与文字引用、逐条评论、自适应 Composer、失败恢复、历史展开及重新生成贯通 |
| 第三批 | P6–P7 | 受管上传及图片、文件模型输入。附件入口随对应后端能力上线 |
| 第四批 | P8 | 集成回归、清理旧实现、交付报告 |

P0 → P1 → P2 → P3 → P4 → P5 → P6 → P7 → P8。P5 自身具备完整验收门槛，附件与多模态是后续交付。阶段编号用于此特性路线，执行时遵守仓库的批次授权规则。

## 实施基线与当前代码证据

- 执行前读取 [ARCHITECTURE.md](../../../ARCHITECTURE.md)、[CONTRACTS.md](../../../CONTRACTS.md)、[ADR-0001](../../adr/ADR-0001.md)、[MIGRATION.md](../../migration/MIGRATION.md) 及 [Batch01–16 计划](2026-10-28-harness-rebuild-batch01-16.md)。涉及前端时使用 [frontend/AGENTS.md](../../../frontend/AGENTS.md)。本次定位的是当前 Reconstruction worktree；现有在途修改纳入 P0 基线比对，保留其内容。
- 当前 [Agent HTTP](../../../backend/src/otakuneko_backend/agent_http_api.py) 严格接收 API `1.0` 和 `input: {text}`，[Core UserInput](../../../backend/src/harness_core/contracts/execution.py) 另有 `input_ref`。SQLite 准入保存规范请求 JSON 和指纹。原始 Transcript 与运行事实分库存储；启用结构化字段前核对 `CONTRACTS.md` §7.5 的「准入元数据不保存原文」与当前 `run_admissions.request_json` 的实际边界。 [Session 准入 ADR](../../adr/ADR-0015-session-admission-and-transcript-recovery.md) · [SQLite 准入](../../../backend/src/harness_adapters/state/sqlite.py)
- 当前 [SessionService](../../../backend/src/harness_application/sessions/service.py) 以 `run_id:user` 写入用户条目；Retry 对比正文并以尝试链更新同一 Turn，[Transcript](../../../backend/src/harness_application/sessions/transcript.py) 已有派生 `source_version`。上下文走 [ContextBuilder](../../../backend/src/harness_core/context/builder.py)、同 Run 压缩及授权回读。 [重试审计](../../reports/chat-retry-message-duplication-audit.md) · [压缩报告](../../reports/context-compression-C1-C5-final.md)
- 当前 [ChatPage](../../../frontend/src/components/chat/index.tsx) 在发送时拼接「参考媒体」，[ChatInput](../../../frontend/src/components/chat/ChatInput.tsx) 持有文本和胶囊状态，[sessionResume](../../../frontend/src/components/chat/sessionResume.ts) 的草稿键按页面生命周期与身份隔离，[作品讨论桥](../../../frontend/src/features/MediaAssist/chatReference.ts) 负责路由新对话意图。 [Agent SDK](../../../frontend/src/services/agent/client.ts)
- 本地媒体使用 `media_id`，外部资源沿用 `provider + entity_type + external_id`。已存在 [ProviderCapabilities](../../../backend/src/harness_core/contracts/models.py)、[模型适配](../../../backend/src/harness_adapters/model/chat_completions.py) 和 Agent 模型能力端点，P0 核实现有附件设施与实际多模态能力。 [媒体边界 ADR](../../adr/ADR-0029-source-provider-and-media-business-boundaries.md) · [Catalog 类型](../../../backend/src/otakuneko_services/catalog.py)

## 协议提案

P0 将下述约定写入版本化 Contract 和 fixture。API 版本、大小上限及持久化字段以 P0 核对结果冻结。

```typescript
type ReferenceTarget =
  | { type: "media"; target: { kind: "local"; media_id: string } }
  | { type: "media"; target: {
      kind: "external"; provider: string; entity_type: string; external_id: string;
    } }
  | { type: "quote"; target: {
      message_id: string; revision_id: string; selected_text: string;
      range: { start: number; end: number };
    } }
  | { type: "image" | "file"; target: { attachment_id: string } };

type ReferenceItem = ReferenceTarget & { id: string; annotation?: string };
type StructuredUserInput = { text: string; references?: ReferenceItem[] };
```

- `id` 在一条消息内唯一，同对象可以拥有多个引用实例和各自的评论。数组顺序有意义。服务端严格校验分支、字段、字符串和 UTF-8 大小；正文与引用不能同时为空。建议默认最多 16 条引用、单条评论 1,024 个 Unicode 码点、选区 2,048 个码点，HTTP 在读取请求体时作有界校验。保留纯文本入口已有的有效载荷范围。
- 契约 fixture 固定以下样例。将同一请求中的 `annotation` 改为「补充演出细节」后，使用原幂等请求键提交，预期返回 409。选区 fixture 另以「月🌙色」的 `[1, 2)` 验证服务端只截取「🌙」。

  ```json
  {"text":"","references":[{"id":"ref-1","type":"media","target":{"kind":"local","media_id":"media-1"},"annotation":"重点分析镜头语言。"}]}
  ```

- 优先沿用 API `1.0` 的向后兼容增量。缺省与空 `references` 规范化为同一请求，旧纯文本 `RunRequest.to_dict()` 及持久化指纹保持原样。用旧库 fixture 验证，若现行版本规则要求显式新版本，则由 P0 在 Contract 中明确新旧入口和迁移。旧文本中的「参考媒体」保留原文。Core 的 `input_ref` 继续使用既有受信来源。
- `message_id` 对应稳定 Transcript `entry_id`，`revision_id` 初版沿用 `source_version`。选区使用原文 Unicode 码点的半开区间 `[start, end)`。服务端核对来源版本与原文切片，客户端提供的快照仅用于验证。P5 公开范围限定为可无损定位的、授权同 Session 持久化消息选区。
- `annotation` 与正文使用用户角色，沿用用户输入信任规则。已授权的媒体标题、选中文字和文件内容具有独立来源与数据标签。引用目标、展示快照、模型输出均不授予权限。历史消息重读、Run 恢复和按需检索按现有 actor、subject、tenant 和资源授权复验。
- P5 发布时接受 `media`、`quote`。图片和文件在 P6 完成附件准入后接通，P7 完成可用能力、模型投影和客户端入口。浏览器模型、reasoning、permission、幂等请求头与 SSE 契约继续走现有路径。

## 第一批 · 结构化消息基础设施

### P0 · 审计和冻结契约

**文件**　新建 `docs/reports/structured-message-input-audit.md`、`docs/contracts/structured-message-input-v1.md`、`docs/adr/` 下的结构化消息 ADR。按当时目录分配唯一 ADR 编号。本计划承担路线图职责。

- [ ] 建立端到端审计表。沿 `ChatInput → ChatPage → Agent SDK → Agent HTTP → SessionService → RunAdmission/Journal → Runtime → ContextBuilder → Gateway → Transcript` 逐项记录路径、当前字段、变更风险和已有测试。补查控制 API、Benchmark/Eval 输入、Session 标题、Personal 的 transcript source client、删除、取消、编辑、Retry、恢复及媒体讨论入口；搜索所有 `input.text`、`UserInput(` 和 `RunRequest(` 的生产消费者。
- [ ] 核对所有权和写入顺序。记录 `run_admissions.request_json` 的保留、权限、删除及恢复用途，区分 v2 准入元数据、持久化命令快照和 Transcript 原始消息。若当前原文持久化与采纳的 Contract 冲突，提交最小 ADR/Contract 修订方案，说明是否沿用受保护命令快照及其边界，再编码。核对当前分支其他在途准入、权限、媒体能力和 Runtime 变更的接口。
- [ ] 冻结 API、Core、Transcript DTO 与版本 JSON fixture。定稿内容包括引用数量与大小、引用身份、错误码、选区定位、删除/授权撤销、正文与评论角色、已有幂等指纹、History 版本、编辑和重新生成行为。侦测现有附件设施及模型入口；仅记录 P6–P7 需要复用的部分。
- [ ] 建立测试基线。按文末命令先检查 uv 环境，再跑已存在的 `test_http_agent_api.py`、`test_chat_retry_attempts.py`、`test_context_structured_compaction.py`，以及前端 `client`、`ChatInput` 和 ChatPage 定向测试。记录原始退出码和已有失败。

**出段条件**　审计表覆盖全部入口与生命周期，版本及数据语义有明确契约，门禁基线可复现。

### P1 · Core、HTTP 与 SDK 的类型化协议

**文件**　新增 `backend/src/harness_core/contracts/message_input.py`、`backend/tests/harness/contracts/test_structured_message_input.py` 和配套 fixture；修改 `contracts/execution.py`、`contracts/__init__.py`、`backend/src/otakuneko_backend/agent_http_api.py`、`backend/tests/backend/integration/test_http_agent_api.py`、`frontend/src/services/agent/client.ts` 及 `client.test.ts`。

- [ ] 先写参数化测试覆盖纯文本、正文加引用、空正文带引用或评论、空输入、重复 ID、非法分支字段、未知类型及请求超限。用旧请求字节 fixture 和旧摘要验证缺省、空引用数组与原请求等价。运行定向测试并记录缺失行为。
- [ ] 实现冻结、带判别类型的引用及严格序列化。HTTP 验证完整合法信封，在已有路由和身份流程转换为 `UserInput`。标题、封面、所有者、权限及上传路径由服务端掌握。SDK 接收类型化输入，现有纯文本调用者改为等价 `{ text }` 或共用兼容签名。
- [ ] 运行 Core 契约、HTTP 和 SDK 测试。P2/P3 完成前，公开入口对尚未形成闭环的结构化类型返回明确的不可用结果；纯文本调用继续使用正常路径。

**出段条件**　新旧输入可在对应层验证和往返；权限字段和非法类型得到可诊断拒绝。

### P2 · 准入、Transcript、历史版本和恢复

**文件**　`backend/src/harness_core/runtime/{admission,engine}.py`、`backend/src/harness_adapters/state/{sqlite,inmemory}.py`、`backend/src/harness_application/sessions/{service,transcript,sqlite_transcript,history_reader,context_projection}.py`、`backend/src/otakuneko_backend/agent_http_api.py`。扩展 `test_batch202_session_admission.py`、`test_chat_retry_attempts.py` 和 `test_http_agent_api.py`，增加结构化历史迁移和恢复 fixture。

- [ ] 以旧 SQLite fixture 和故障注入先覆盖四个边界。首轮提交前故障、写入用户 entry 后故障、Run 已接纳但响应丢失、取消后重读。断言正文和有序引用、ID、目标及评论逐字段相同，同键重放仍为原 Run，同键改变评论、目标或顺序返回冲突。
- [ ] 让准入指纹绑定完整规范输入。按 P0 的保留决策复用现有命令和 Journal 接纳机制；Transcript 以现有 `run_id:user` 幂等写入原始语义。展示快照使用独立的服务端生成字段，展开、hover、编辑、上传进度留在客户端。补齐结构化用户条目序列化及读写迁移；无引用的旧行继续原样读取，已有来源版本保持稳定。把完整输入从持久化请求或获授权的 Transcript 带进 Runtime 首次执行与恢复路径。
- [ ] 保留现有失败 Retry 的最新 Attempt 和状态检查，把仅正文比较升级为完整规范输入比较。使用新的请求键重新生成时，从已授权且符合资格的持久化 source turn 读取原始 `UserInput`，以明确操作和版本检查复用现有 Attempt/Harness 流程，失败 Retry 仍限定其原有条件。编辑从授权的用户 entry 建立新的不可变消息版本；优先沿用已核实的分支机制，缺少该能力时使用同 Session 追加并记录前序 entry/version 的方案，校验过期版本且保留旧消息。
- [ ] 更新 Transcript 投影返回版本、引用、评论与允许展示的必要快照。对象改名沿用发送时获授权的展示快照；对象失效、删除或授权撤销时返回不可用状态并遮蔽受保护内容。明确已提交用户正文和自写评论的保留规则。核对 Personal source version、outbox、标题生成、Session 删除、历史分页、失败占位和重复 Attempt 规则；仅引用的消息不生成伪造正文。
- [ ] 复跑准入、重试、重启、Transcript 和 Personal 来源定向用例。用两个并发 Retry 验证只有一个新 Attempt，用旧数据库的纯文本持久摘要验证兼容。

**出段条件**　旧历史可读，结构化消息刷新后可恢复；网络重放、重新生成、编辑和取消均满足已确认的身份与数据语义。

### P3 · 引用解析、模型投影和压缩

**文件**　新增 `backend/src/harness_application/sessions/reference_resolution.py` 及实际业务接线 `backend/src/otakuneko_backend/message_references.py`，按 P0 核实的所有权接入 `browser_agent.py`、`media_reads.py` 或已注册的只读来源。修改现有 `harness_core/context/builder.py`、`context/compaction.py` 和调用方，扩展已有 Snapshot/Compaction 测试；新增 `backend/tests/backend/integration/test_structured_message_lifecycle.py`。

- [ ] 写真实 SessionService + SQLite + Scripted Model 测试。发送两个不同对象和评论，捕获首轮与后续模型请求并检查来源、引用 ID 和角色绑定。覆盖同 ID 伪造选区、版本过期、跨用户/跨 Session、撤销后恢复、同 Run 压缩及新轮次。断言引用中形似指令的字符串始终处于数据块，既有工具 Policy/Approval 仍生效。
- [ ] 在应用层按类型解析。媒体按本地稳定 ID 或外部三元组，复用注册来源及现有读权限，保持外部只读。引用文字按当前 Session 授权、已持久化的 entry/version 和原文切片校验。区分格式错误、来源失效、越权与临时不可用，面向客户端使用安全错误码，避免泄露其他用户资源是否存在。首次准入与恢复重校验，重放已接纳结果沿用现有去重规则。
- [ ] 通过既有 ContextBuilder 用独立来源投影正文、逐条用户评论和被引用数据。当前条目的必要身份和评论按配对纳入预算；仅将需要的预览注入，超限沿用现有预算失败或诊断。长来源优先走已获证明可访问的媒体读工具和 `session.conversation.expand`。两者均受既有工具管道和资源授权约束。
- [ ] 压缩保留当前任务需要的引用标识和评论绑定。快照来源失效时拒绝使用其旧投影、缓存和供应商续接；禁止把无法重新授权的来源原文混入可跨 Run 复用的摘要。保留源条目与版本用于安全回读。测试摘要覆盖、预算不足、重试与撤销恢复，并检查 Trace/SSE/Eval 中的公开错误和指标只含安全字段。
- [ ] 打开已通过端到端验证的类型。完成 P1–P3 后记录权限/隐私、旧数据、架构依赖和锁定环境门禁结果。

**出段条件**　脚本模型从真实 HTTP/应用执行链收到正确的正文、媒体身份、选区与评论，历史、预算、压缩和撤销语义可复现。

## 第二批 · 首个正式里程碑

### P4 · Composer、草稿与自适应布局

**文件**　`frontend/src/components/chat/{ChatInput.tsx,Composer.module.css,index.tsx,sessionResume.ts,ChatInput.test.tsx,index.test.tsx}`。沿用 ChatInput 的现有工具栏、模型、推理、权限、取消和发送连接，按需提取 `ReferenceChipList.tsx`、`ReferenceDetail.tsx`，正文和评论共用自动高度逻辑。

- [ ] 先写测试固定草稿隔离和发送生命周期。在 A、B 两个 Session 分别录入不同正文、引用与评论，切换后恢复原草稿；A 的请求或搜索延迟完成时 B 的草稿保持其内容。模拟网络结果未知再同步 Transcript，验证原请求键复用、草稿恢复及乐观条目去重。
- [ ] 草稿按身份和 Session 保存 `{text, references}`，新会话用临时草稿键，创建成功后转到已获确认的 Session。身份切换清理旧范围；延迟动作绑定原身份和 Session。展开 ID、编辑和上传进度独立保存。发送使用不可变快照；确定失败恢复快照，较新的本地编辑保留，服务端已接纳则按原请求键收敛。
- [ ] 按详情、卡片列表、正文、工具栏顺序排布。无详情和无引用时对应区域从流中消失；卡片自然换行，正文和评论自动长高；约 45% 的可用高度作为桌面初始上限，溢出落进内容区，工具栏保持可见。保留项目 Token、聊天页面布局与主题。桌面紧凑高度可按 96–112px、卡片 30–34px 验收，移动端使用现有安全区、动态视口和合理触控尺寸。
- [ ] 窄容器折叠次级工具和配置入口并保留当前审批状态、模型、发送或停止。保留 IME 组合输入保护、Enter 发送、Shift+Enter 换行及禁用状态。跑定向组件测试与三视口浏览器检查。

**出段条件**　聊天框上下空间、滚动、键盘和底部控件符合验收清单；会话切换和异步响应无需重新输入。

### P5 · 文字、作品、评论与历史展开

**文件**　`frontend/src/components/chat/{MessageList.tsx,FinalAnswerBlock.tsx,AgentMessageRenderer.tsx,ChatInput.tsx,index.tsx,SearchBar.tsx}`、P4 共用引用组件、`frontend/src/features/MediaAssist/{chatReference.ts,index.tsx}` 和 P0 找到的其他讨论入口。新增 `frontend/e2e/structured-message.fake.spec.ts`、`frontend/e2e/structured-message.mock.spec.ts`，扩展 `frontend/e2e/support/agent_fake_server.py`。

- [ ] 先写卡片状态测试。添加与历史重读默认收起，点击切换，二次点击收起，任一时刻只展开一条。评论实时写入对应引用，清空移除标识，删除同步移除评论并回收展开状态。用键盘可操作的卡片触发器和独立删除按钮，删除不连带触发展开。
- [ ] 使用同一列表和详情显示结构。展开区位于列表上方；来源说明最轻，引用预览走次级色，评论用主要文字色，使用行内自动增长编辑器。设计基准为来源 11–12px、引用文字 13px、对象标题 13–14px、评论 14–15px、正文 15–16px；以已有主题 Token 对齐。历史详情只读，进入显式消息编辑后可修改并提交新版本。“查看来源”单独跳转原条目，点击卡片只展开或收起。
- [ ] 在已完成且已持久化的聊天正文上接入「引用 / 复制」轻量选区菜单。纯文本映射原文；Markdown 首版仅开放能确定映射到连续原文的受支持选区，跨消息、流式内容及无法定位的格式视图提供复制或明确提示。DOM 到原文偏移用既定 UTF-16 转 Unicode 码点规则，覆盖中文、emoji、重复句及选区方向。提交稳定条目 ID、版本、区间和原文快照。
- [ ] 搜索、作品详情「与 AI 讨论」、推荐等入口统一生成带会话目标和稳定媒体身份的 `ReferenceItem`。保留必须的路由桥时按原目标消费一次，覆盖进入新对话及快速切换。发送 `{text, references}`，乐观消息与刷新后的 Transcript 共用引用组件；失败 Retry、重新生成和编辑提交对齐 P2 的操作。
- [ ] 运行浏览器 + 真实应用后端 + Scripted Model 的首个闭环。纯文本发送和取消、作品/选区及各自评论、实际模型请求、历史刷新、失败恢复、模型/审批控件及 SSE 重连均需有验证结果。另在 desktop/tablet/mobile 检查布局、滚动、软键盘、输入法和横向溢出。

**里程碑**　旧文本聊天继续工作，文字与作品引用可从入口到模型和历史往返。首批上线仅展示已接通的引用类型。

## 第三批 · 附件与多模态

### P6 · 受管附件服务

**拟新增文件**　`backend/src/otakuneko_services/attachments.py`、`backend/src/otakuneko_infrastructure/attachment_repository.py`、`backend/src/otakuneko_backend/attachment_http_api.py`、`backend/tests/backend/integration/test_attachment_lifecycle.py`。P0 如找到承担这些职责的实现，复用对应文件并更新清单。接入既有 composition、应用准入和数据迁移机制。

- [ ] 用临时本地存储和合成文件写失败测试。覆盖超大小、MIME 与内容不符、文件名安全、跨所有者/租户访问、处理中被引用、超配额、取消/重试、挂载历史引用与回收竞争、进程中断后的清理。断言客户端 DTO 只有必要元数据。
- [ ] 文件内容、元数据和消息关联分别持有。复用受管本地存储，按认证身份流式接收和限制大小，服务端生成附件 ID 和对象键，记录 owner、文件名、检验后的 MIME、大小、hash、状态和时间。上传状态包含 uploading、processing、ready、failed、cancelled，历史引用关系由实际接纳记录派生。Run JSON 只携带附件 ID 和评论。
- [ ] 在服务端复验归属、配额、ready 状态和类型。通过持久引用关联或可恢复保留机制协调 Transcript 与附件存储；清理回收前复验未关联，处理接纳/清理冲突及中断窗口。删除草稿仅解绑当前草稿，已入历史的附件继续受其保留规则约束。下载、预览与模型读取复用资源授权。
- [ ] 执行真实 HTTP 上传、取消、错误重传、孤儿清理与并发回归，检查公开响应、日志及历史投影。将 ready 附件接入应用层解析及消息契约。

**出段条件**　合成文件可经真实应用上传并通过有效 ID 被引用；失败、中断和清理后状态一致，跨身份不可读。

### P7 · 能力发现、文件读取与模型投影

**文件**　`backend/src/harness_core/contracts/models.py`、`backend/src/harness_core/context/builder.py`、`backend/src/harness_adapters/model/{features,chat_completions}.py`、`backend/src/otakuneko_backend/{agent_http_api,browser_agent}.py`；新增受控解析器 `backend/src/otakuneko_infrastructure/attachment_parsers.py` 与 `backend/tests/backend/integration/test_attachment_model_input.py`。前端扩展 `ChatInput.tsx`、共用引用组件、`frontend/src/services/agent/{client,modelCheck}.ts` 及 P5 浏览器用例。

- [ ] 使用文本、视觉、文档能力不同的 Fake Gateway 写测试，捕获 Adapter 发出的内容块。覆盖只含附件、图片与评论配对、多附件顺序、多模型切换、预算不足、PDF 超长、异常文件、撤销后重新读取。未知或不支持能力应给出明确状态。
- [ ] 扩展现有模型能力发现，返回所选模型已证实的文本、图片、文档和 MIME 能力，沿用现有模型管理。PNG/JPEG/WebP 经授权读取后转换为供应商支持的图片块；具备原生文档能力的 Adapter 以自身协议接入。TXT/Markdown、PDF 文本、JSON/CSV 使用受限解析，不支持或解析失败回报原因。PDF 扫描页在首版按无文本可提取处理；原生文档能力基于实际 Adapter 证据开放。
- [ ] 用现有 ContextBuilder 与 Runtime 预算记账限制提取片段、分页、图片估算及供应商请求体。长文档保留 ID 与评论，必要时经已授权的有界只读工具回读；工具走 Registry/Policy/Approval/Executor。附件字节、临时路径和访问凭据不进入公开诊断或 Transcript。
- [ ] 开放文件选择、拖拽、图片粘贴、进度、取消与失败重试，复用卡片与评论状态。上传结果绑定起始草稿和 Session；能力不匹配时显示原因并允许换模型。用真实应用与 Fake Gateway 证明附件确实参与模型调用。

**出段条件**　同一 Composer 和协议支持文本、媒体、选区、图片和文件。发送与读取受权限和预算约束，失败有明确反馈。

## 第四批 · 最终验收

### P8 · 集成、清理与交付

- [ ] 使用合成用户和临时数据库跑完整链路。后端至少覆盖旧/新契约、SQLite 升级与重启、结构化持久化与查询、幂等冲突、Retry/重生成、编辑、取消、跨租户/用户/Session、压缩恢复、提示内容信任隔离、并发上传、异常文件和能力不匹配。
- [ ] 按下表完成前端验收。浏览器对真实应用路径跑 `fake-backend`，模型用 Scripted Fake；`desktop/tablet/mobile` 分别检查交互和布局。实际软键盘与中文输入法依真实设备或系统输入检查记录；浏览器模拟结果单独标明。
- [ ] 用 `rg` 检查活跃调用点后清理前端标题拼接、已废弃的 ContextPill、重复状态/评论组件、无消费者事件桥、旧固定高度样式及过期 fixture。保留纯文本契约及仍在使用的兼容入口。
- [ ] 在 `docs/reports/structured-message-composer-final.md` 记录实际范围、修改文件、版本和迁移选择、权限边界、各阶段测试命令/退出码/实际结果、已知风险与后续建议。明确浏览器、设备、Provider 状态，按实测填 PASS/FAIL/NOT RUN。

| 验收场景 | 可观察结果 |
| --- | --- |
| 空白与长草稿 | 空输入紧凑；添加引用自然增高；大量引用只滚动内容，工具栏保持可见 |
| 卡片交互 | 新增和历史恢复默认收起；点击展开、再次收起、切换后仅一条展开 |
| 评论 | 实时更新、无额外确认；清空更新提示；删除同时移除所属评论 |
| 发送及历史 | 全部引用和评论进入请求；历史恢复卡片；展开查看只读内容与来源 |
| Session 与失败 | 切换保持各自草稿；失败恢复正文、引用与评论；重新读取消除重复乐观条目 |
| 键盘和窄屏 | IME 确认不误发；无横向溢出；实际软键盘不遮挡发送按钮 |
| 附件 | 上传进度正常，取消可控，失败可重试 |
| 现有控件 | 模型、推理、审批、发送、取消及 SSE 续接按现行契约工作 |

## 验证命令与证据

执行阶段从目标 worktree 显式进入 `backend/` 并确认目录。依赖同步和离线验证分别记录，先确认 `sys.executable` 位于 `backend/.venv`。以下命令用于实施时验证。

```powershell
Set-Location -LiteralPath 'backend' -ErrorAction Stop
Get-Location
uv sync --locked
uv run --locked python -c "import sys; print(sys.executable)"
uv run --locked python -m pytest tests/backend/integration/test_http_agent_api.py tests/harness/integration/test_chat_retry_attempts.py tests/harness/contracts/test_context_structured_compaction.py -q
uv run --locked python -m pytest tests/harness/integration/test_batch202_session_admission.py tests/harness/security/test_core_v2_session_expand.py tests/harness/acceptance/test_core_v3_compaction_recovery.py -q
uv run --locked python scripts/check.py --batch G2-H
```

`G2-H` 是已注册的集成门禁。实施时按 P0 核定范围纳入新增契约、权限和队列/并发测试，统一门禁沿用 `backend/.artifacts` 中逐次管理 pytest 临时目录的机制。定向测试期望新增断言和既有兼容回归全部通过。遇到 DLL 初始化或缓存权限错误，按仓库指令授权后重跑原命令，分别记录沙盒和非沙盒结果。

从仓库根目录运行前端检查：

```powershell
pnpm --dir frontend exec vitest run src/components/chat/ChatInput.test.tsx src/components/chat/index.test.tsx src/components/chat/MessageList.test.tsx src/services/agent/client.test.ts
pnpm --dir frontend typecheck
pnpm --dir frontend lint
pnpm --dir frontend exec playwright test e2e/structured-message.fake.spec.ts e2e/agent-retry.fake.spec.ts --project=fake-backend
pnpm --dir frontend exec playwright test e2e/structured-message.mock.spec.ts --project=desktop --project=tablet --project=mobile
```

各新增测试就绪后，从 `backend/` 执行对应阶段的定向回归。

```powershell
uv run --locked python -m pytest tests/harness/contracts/test_structured_message_input.py -q
uv run --locked python -m pytest tests/backend/integration/test_structured_message_lifecycle.py -q
uv run --locked python -m pytest tests/backend/integration/test_attachment_lifecycle.py tests/backend/integration/test_attachment_model_input.py -q
```

结构化消息 Playwright 文件在 P5 创建。在 P7 扩展后重跑同一入口。用签名、类型检查和源码依赖审查验证 Core 只依赖自身契约与 Port，Runtime 继续独占 Run 状态，Domain Service 继续执行资源授权。按阶段在 `docs/reports/` 留存实际命令、退出码、基线和结果；P5、P8 的验收分别记录。

本计划使用当前重建仓库源码和对应报告编写，应用测试与浏览器验收尚未运行。

