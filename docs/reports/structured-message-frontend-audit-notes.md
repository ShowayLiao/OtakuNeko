# Structured Message Composer P0 — 前端链路与其他入口只读审计笔记

- 审计对象：`docs/superpowers/plans/2026-11-29-structured-message-composer.md` P0（计划 L64–73）及前端消息链路。
- 审计快照：2026-11-29 19:37（Asia/Shanghai），工作目录 `.`，分支 `refactor/unified-tool-registration`。
- 方法：只读 `read`/`grep`/`git show`/`git status`/`git diff`；**未运行任何测试或构建**（NOT RUN；行为结论均为静态代码映射）。
- 约束：本文件是本次唯一写入；未修改任何源码。基线测试执行记录见 `docs/reports/structured-message-test-baseline-notes.md`，后端纵深见 `docs/reports/structured-message-backend-audit-notes.md`。
- 重要前提：审计期间工作区**正在被并发修改**（19:36 新增 `backend/src/harness_core/contracts/message_input.py`，`execution.py` 同分钟被改），且工作区本身含大量未提交改动。下列行号均为该时刻工作区快照；HEAD 与工作区不一致处单独标注。

## 0. 结论摘要

1. **端到端只有纯文本**：`ChatInput.onSend(text, contextItems)`（`ChatInput.tsx:57`）→ ChatPage 把 chip 标题拼成 `参考媒体：…` 正文（`index.tsx:1735–1745`）→ `agentClient.acceptRun` 只发 `input:{text}`（`client.ts:539`）→ 后端强制 `set(data["input"]) != {"text"}` 拒绝其他字段（`agent_http_api.py:855`）。前端不存在结构化引用类型、传输字段或历史展示。
2. **媒体引用身份在发送时丢失**：chip 携带 `id/title/source/sourceId/entityType`（`chatReference.ts:13–23`），ChatPage 只保留 `item.title`（`index.tsx:1737–1739`）；写入 transcript / 乐观消息 / 重试的都是拼接后的字符串。
3. **计划 P0 的前端现状判断基本成立但需修正**：文本+chip、草稿按页面生命周期+身份隔离、`参考媒体` 正文拼接均存在；但 chip 不是“已结构化”、草稿只有单槽 text、无引用持久化、编辑 UI 未接线。
4. **会话草稿只有文本单槽**：`sessionResume.ts` 的 scope = 每次页面加载随机 + principalEpoch（`L41,43–44`），存储 `{scope,text}`（`L47–50,69–78`）；没有 Session 维度、没有 references/annotation、全页只有一个草稿。计划 P4 要求按“身份+Session 保存 `{text,references}`”与现状差距大。
5. **消息编辑是死 UI**：`ChatInput.tsx` 有 `editText/onEditCancel`、`正在编辑消息`、受控初始化与编辑态草稿跳过（L69–70,95–96,127,231–242,290），但 ChatPage 从未传入（`index.tsx:2771–2785` 只传 onRetry/onSend/draftScope）；后端也无任何编辑端点。
6. **不存在附件/上传设施**：`backend/src` 对 `upload|attachment|Attachment|multipart|UploadFile` 零命中；前端 `+` 菜单“上传文件/日程工具/更多工具”均 disabled（`ChatInput.tsx:177–226`）；ChatInput 的 `composer-attachments` 只是 chip 列表 testid。P6/P7 属全新能力。
7. **模型侧纯文本**：`ProviderCapabilities` 无 vision/image/audio 字段（`contracts/models.py:296–320`）；`chat_completions.py` 消息体为 `{"role","content":str}`（L587–614）；能力端点只有 POST `/agent/models/capabilities` 且仅返回 reasoning（`agent_http_api.py:618–645,1401`），无 GET。图片/文件引用当前无法进入模型。
8. **引用的 message_id/revision_id 语义有现成锚点**：transcript `entry_id` + `source_version` property（`transcript.py:73–74`，`_transcript_source_version` L1092）；Personal 证据摄取已按 source_version 做过期校验（`otakuneko_personal/ingestion.py:693–727`）。计划里的 quote 目标可映射，但需要 transcript 存储/DTO 扩展才能回读引用。
9. **重试/幂等仍以纯文本为准**：前端 retry 重发存下来的 `content`（`index.tsx:1899,1919`）；后端重试比较 `request.input.text != attempt.content`（`service.py:2425`）；准入指纹来自 `RunRequest.to_dict()`（`admission.py:29`）。结构化引用必须同时升级这三处，否则引用在 retry/幂等/恢复中被静默丢弃。
10. **本次审计窗口内出现了契约层半成品（未提交、无测试、未接线）**：`message_input.py`（新建，含 `ReferenceItem/ReferenceTarget` 与 16 条/1024/2048/64KiB 上限）与 `UserInput.references` 已存在（`execution.py:284–322`），但 HTTP、SessionService、Runtime、Transcript、前端均未消费 `references`。见 §3。

## A. 前端消息链路（含当前字段/变更风险/已有测试）

### A1. `frontend/src/components/chat/ChatInput.tsx`（441 行）

| 位置 | 当前事实（字段/行为） | 变更风险 |
|---|---|---|
| `:57` | `onSend: (text: string, contextItems: SearchResultItem[]) => void` | 结构化输入需改签名（如 `onSend(input: StructuredInput)`），影响 ChatPage 与 4 处测试 |
| `:69–70,:95–96` | `editText?: string|null`、`onEditCancel?`；编辑态有提示条（`:231–242`） | ChatPage 从不传值→死代码；P5 若做编辑需真正接线 |
| `:80,:121–129` | `draftScope?`；初值 `editText ?? (draftScope ? readChatDraft(draftScope) : "")`（text `:126–127`，contextItems `:129`） | 引用/评论无恢复入口 |
| `:129,:135–161,:264–282` | `contextItems: SearchResultItem[]`；chip 追加/去重/移除；testid `composer-attachments` | chip 与正文分离但下游只取 title；无 annotation/顺序持久化 |
| `:134–159` | 监听 `MEDIA_REFERENCE_EVENT`；`consumeQueuedMediaChatReference()`（`:145`）与 `readMediaChatReferenceEvent`（`:151`）；prompt 经 `applyPrompt` 写入正文+草稿 | 事件桥无 Session/身份参数；并发多引用只按 id 去重，刷新即丢 |
| `:168–175` | `handleSend`：`!ready||loading||cancelling||sendPaused` 拦截；`!text.trim() && !contextItems.length` 不发；调用后清空并 `rememberChatDraft(scope,"")` | 引用消息可无正文（现在允许 chip-only），后端 `UserInput` 要求 text 非空 |
| `:284–330` | 受控 `Input.TextArea`；onChange 仅在 `editText==null && draftScope` 写草稿（`:288–292`）；IME 保护 `composing`+`isComposing`+keyCode 229（`:306–317`）；Enter/Shift+Enter 发送/换行含移动端反转（`:312–329`）；autoSize 上限来自 visualViewport（`:117–120`） | 若改受控结构需保持 IME/Enter/草稿测试 |
| `:177–226,:332–393` | `+` 菜单：上传文件/日程工具/更多工具 disabled（“即将支持”），搜索动画打开 `SearchTrigger`（`:358–362`） | P4/P6 新增引用入口需替换 disabled 项 |
| `:394–433` | agentMode 下 PermissionSelector/ModelSelector/ReasoningSelector；发送/停止按钮 | 现有控件即计划“沿用的 UI 连接点” |

### A2. `frontend/src/components/chat/index.tsx`（ChatPage，2875 行）

| 位置 | 当前事实 | 变更风险 |
|---|---|---|
| `:194–239` | `transcriptMessages`：user 取 `turn.user.{entry_id,content}`；assistant 用 `entry_id` 或 `assistant-${latestRunId}` 占位；`Message` 无引用字段 | 历史 DTO 无 references→刷新后只能显示拼接文本 |
| `:409–435` | `appendDraft`：用户消息 `{id:'user-'+runId, content:text, runId, turnId, attemptNo:1}`，不写 `extra/contextItems` | 乐观消息与历史不一致；P5 需引用快照 |
| `:1731–1872` | `handleSend(text, contextItems=[])`：注释“Run protocol only carries plain text”（`:1735–1736`）；`inputText=[text.trim(), '参考媒体：'+titles.join('、')].join('\n\n')`（`:1740–1745`）；创建 session（`:1765–1782`）；`appendDraft(inputText)`（`:1787–1791`）；`acceptRun(inputText, clientRequestId)`（`:1793–1803`）；成功后重映射 id（`:1806–1819`）、`watchRun`（`:1823`）、标题刷新（`:1830`）；未知结果只 GET 对账（`:1856–1867`） | 需改为发送结构化对象；chip-only 需后端配合；错误/恢复路径要传同一 structured payload |
| `:1880–1999` | `handleRetry`：仅 failed activeRun；从最后 assistant 找 user，`originalText=userMessage?.content?.trim()`（`:1899`），`acceptRun(originalText, newId, retryOfRunId)`（约 `:1917–1927`），原地替换 attemptNo+1；409 走 adopt/loadTranscript | 重发的是字符串，含“参考媒体”行；结构化引用无法重放；需服务端 canonical input 支持 |
| `:1156–1178,:1223,:1277` | Session 切换：取消旧 watcher、`loadTranscript`、`watchRun` | 会话级草稿/引用需同样隔离 |
| `:829–846,:868–921,:1008–1011` | 历史加载 `getTranscript`；SSE `watchRun` 包装、终态可读后重载 | SSE/Transcript 事件无引用载荷 |
| `:1417–1438` | 挂载时清空，`consumeNewChatIntent()`（`:1437–1438`）决定是否新建对话 | 与引用桥“进入新对话”耦合，需保证只消费一次 |
| `:1573–1617` | `handleDeleteSession`→`agentClient.deleteSession`（`:1591`） | 删除会清 transcript，引用/引用回读需考虑悬挂 |
| `:1681–1729` | `recoverUnknownRun` 按 transcript user 的 `client_request_id` 匹配（`:1693`）后只 GET+watchRun | 结构化输入恢复需能读回原 payload |
| `:2126`（约） | `handleStop`→`cancelRun` | 取消无变更 |
| `:2771–2785` | 传给 ChatInput：`onSend=handleSend`、`draftScope=chatDraftScope(principalEpochRef.current)`；未传 `editText/onEditCancel` | 编辑入口缺口；草稿 scope 不含 Session |

### A3. `frontend/src/services/agent/client.ts`（915 行）

| 位置 | 当前事实 | 变更风险 |
|---|---|---|
| `:19–33` | `TranscriptEntry {entry_id, run_id, role, content, turn_id, attempt_no, retry_of_run_id?, client_request_id?, position?}`；无引用/版本字段 | 前端历史/引用回读需扩 DTO |
| `:514–548` | `acceptRun(sessionId, text, clientRequestId, {modelCredential, model, reasoning?, retryOfRunId?, permissionMode, signal})`；body `{schema_version:'1.0', client_request_id, input:{text}, model, permission_mode, reasoning?, retry_of_run_id?}`，`idempotencyKey=clientRequestId`（`:535,539`） | 新增 references 需改方法签名/body/幂等头语义与测试 |
| `:469–500` | `createSession`、`deleteSession`、`generateSessionTitle`（X-Model-Credential） | 标题仍只看纯文本 |
| `:504–512` | `getTranscript` 分页（`entries`,limit 100） | 历史引用回读入口 |
| `:550–592` | `getRunStatus/getActiveRuns/getRunStatuses` | run 视图无引用 |
| `:619–703` | `cancelRun`（command_id+expected_state_version）、approve、`resumeRun` | 恢复时重发 input 的现状需核查（resume body 只传 model） |
| `:736–914` | `watchApplicationEvents` / `watchRun` SSE，序列/断线处理 | 事件无引用字段 |
| `:242–312` | `SAFE_MODEL_COMMAND_ERROR_CODES` 与 `postModelCommand`（https+X-Model-Credential） | 结构化字段不在安全错误白名单内需同步 |
| 全文 | 无 upload/attachment 方法 | P6/P7 前端需全新 API 客户端 |

### A4. 渲染组件与 store

| 位置 | 当前事实 | 变更风险 |
|---|---|---|
| `MessageList.tsx:9–23` | props `messages/loading/activeRun/onRetry/retryPending/onReconcile/...` | 无编辑/引用渲染 props |
| `MessageList.tsx:25–43,:210–223` | 复制按钮只 `navigator.clipboard.writeText(content)`（`:38`） | 无“引用/选区”操作；P5 需新增轻量选区菜单 |
| `MessageList.tsx:187–208` | 用户消息 `whitespace-pre-wrap` 纯文本；若 `message.extra?.contextItems` 存在则显示 chip（`:192–208`） | 但 ChatPage 从不写 `extra` → 历史 chip 无生产者 |
| `FinalAnswerBlock.tsx:82–102` | “重新尝试”仅在 `onRetry && terminalStatus==='failed' && !isStreaming` | retry 语义变化会影响按钮条件 |
| `AgentMessageRenderer.tsx:127–151` | 组装 `ActivityTimeline`+`FinalAnswerBlock`；`:52–105` 状态推导 | 无引用展示 |
| `SearchBar.tsx:10–21,46–59,86–90,112` | `SearchResultItem {id,title,cover,score,tags,hasCollection,source,sourceId,entityType?,catalogItem?}`；`toSearchContextItem` 用 `MediaSummary.media_id`→id；搜索 catalog 后 onSelect 加 chip | 这是媒体引用唯一选择器；需扩为 ReferenceItem 并保留 media_id 语义 |
| `stores/useChatStore.ts:17–38` | `MessageExtra {contextItems?: {id,title}[]; [key:string]:unknown}`；`Message {id,role,content,createdAt,runId?,turnId?,attemptNo?,extra?,toolCalls?,activities?,activityTerminalStatus?}` | `extra.contextItems` 是“假结构化”：只有 id/title，无 target 类型 |
| `stores/useRunExecutionStore.ts:56–60,:166` | `SessionViewState {messages, draft: string}`；`setSessionDraft(sessionId, draft)` | 每 Session 只有文字草稿；引用/评论无处放 |

### A5. 草稿与媒体引用桥

| 位置 | 当前事实 | 变更风险 |
|---|---|---|
| `sessionResume.ts:6,16–33` | active session key `otakuneko:chat:active-session`（sessionStorage） | 无关 |
| `sessionResume.ts:35,41–44` | `DRAFT_STORAGE_KEY`；`PAGE_SCOPE=Math.random()`；`chatDraftScope(principalEpoch)=`${PAGE_SCOPE}:${principalEpoch}`` | 身份+页面隔离成立；但刷新即丢、无 Session 维度 |
| `sessionResume.ts:47–50,56–78` | `StoredDraft {scope,text}`；空文本清除；单槽单页 | P4 要求 `{text,references}`/Session → 需重写存储 schema |
| `features/MediaAssist/chatReference.ts:3–10` | 注释明说 Run 协议只有 `input:{text}`，因此只把“可信媒体身份”做成 chip，发送时追加 `参考媒体：标题` | 这是被 P0 审计证实的纯文本 hack，不是结构化通道 |
| `chatReference.ts:13–23,30–45` | `MediaChatReference {id,title,cover,score,tags,hasCollection,source,sourceId,entityType?}`；`queueMediaChatReference`/`consumeQueuedMediaChatReference`（模块级单槽） | 无目标类型/身份/annotation；多引用并发队列会覆盖 |
| `chatReference.ts:50–59,64–73,76–104` | 新对话意图与预填 prompt 队列；CustomEvent 校验 id/title | 无 Session 目标；与 ChatPage `consumeNewChatIntent` 只消费一次 |
| 消费者 | `MediaAssist/index.tsx:30–34,76–79,91–107`：`discuss` 先 close→`queueNewChatIntent`/`queueMediaChatPrompt`/`queueMediaChatReference`→`router.push("/")`；`MediaActionMenu.tsx:52,169–173` 菜单“与 AI 讨论作品”；`MediaAssistActions`（`MediaAssist/index.tsx:118–147`，按钮 `:132`）；`MediaDetailModal.tsx:432,500` 同时挂两者 | 入口至少 4 个但全部汇入纯文本桥；P5 要求统一生成 ReferenceItem 并稳定消费一次 |

### A6. 已有测试（静态映射，本次未运行）

| 文件 | 覆盖点（行号） |
|---|---|
| `ChatInput.test.tsx` | 身份 key 变化清草稿 `:89`；无正文但有 chip 发送并清空 `:107`；未 ready 保留草稿 `:134`；停止/取消位置 `:155`；Run 中改权限 `:187`；IME 后 Enter `:210`；工具栏 `:232`；禁用菜单 `:250`；媒体引用 chip 可移除（Agent 模式）`:272`；`:308` topSlot/pause |
| `index.test.tsx` | 发送/重试核心：发送后清空、失败 banner `:555`、原地重试不重复 user `:608`、retry conflict 重绑 `:654`、未知 POST 恢复 `:884`、媒体引用新对话意图 `:1998–2028`、删除最后会话 `:2076`、身份切换清草稿 `:2106`、多会话并发 `:2664`、取消 `:2749` 等（共约 49 个用例） |
| `MessageList.test.tsx` | 用户/助手渲染 `:23,187`；历史 terminal `:192`；重试仅 latest failed `:416–499` |
| `client.test.ts` | `:73` body 与 header 使用同一 client_request_id；`:362` 未知 POST 不自动重试；`:376` 非 https 拒绝；`:453` SSE 断线恢复；无结构化输入用例 |
| e2e | `frontend/e2e/agent.fake.spec.ts`（同源 Fake、取消、审批、AskUser）；`agent-retry.fake.spec.ts`（一个 user 消息+最新 attempt）；`f1-ui.mock.spec.ts`（草稿、刷新恢复、失败重试、未知 POST 不复提交）；`console.mock.spec.ts`（非聊天）；`support/agent_fake_server.py:71` 模型只读 `request.messages[-1].content` |

缺口：前端**没有**任何 `references/annotation/quote/attachment` 测试；`chatReference` 仅有 `MediaAssistInline.test.tsx:220–227` 断言入队。

## B. 全仓消费者与其他入口

### B1. `input.text` / `UserInput(` / `RunRequest(` 生产消费者

| 位置 | 当前事实 | 风险 |
|---|---|---|
| `backend/src/otakuneko_backend/agent_http_api.py:855` | `if set(data["input"]) != {"text"} or not isinstance(data["input"]["text"], str): 400` | 严格白名单；references 现在必被 400 |
| `agent_http_api.py:839–849,850–852,853–893` | 顶层 allowed keys、Idempotency-Key==client_request_id、schema 1.0、重试/权限校验；`:868–870` 构造 `RunRequest(input=UserInput(text=data["input"]["text"]))`；路由 `:1363` | 新字段需进白名单+Din告；`:141` 测试为既有基线 |
| `backend/src/harness_host/control_api.py:149–157,380–393` | `POST /v1/runs` 要求 `{session_id, client_request_id, input}`，但 `input` 是**裸字符串**：`text=_string(body["input"])`，`UserInput(text=text, input_ref=f"input:{request_id}")` | 与 Agent API 形状不一致；结构化输入需改 control API |
| `backend/src/harness_application/sessions/service.py:591` | 写 user transcript entry `content=request.input.text` | 引用不落 transcript |
| `service.py:2425` | 重试比较 `if request.input.text != attempt.content` | 引用不参与相等判定→retry 静默丢引用 |
| `backend/src/harness_core/runtime/engine.py:400,641,2030–2039` | `RunSessionState.input_text: str`；准入 `input_text=request.input.text`；resume 用 admitted request text | Runtime 无引用通道 |
| `backend/src/harness_core/context/builder.py:193–260,455–456` | `user_text: str` 参数，生成 `ContextMessage(role=USER, content=user_text)` | 模型可见用户轮仍纯字符串 |
| `backend/src/harness_core/contracts/execution.py:284–322`（工作区） | `UserInput {text, input_ref, references}`；空引用序列化时省略；`to_dict` 仅非空时加 `references` | **工作区新改**；HEAD 仅 `{text,input_ref}`；需检查所有 `from_dict` 消费者 |
| `backend/scripts/provider_smoke.py:81–83`、`harness_profile.py:629–631`、`benchmarks/concurrency/fakes.py:18–19,123–148` | 脚本/基准构造 `RunRequest(input=UserInput(text=...))`；`backend/benchmark/`、`backend/evals/` 无命中 | 非生产但升级 DTO 后仍需维护 |
| `frontend/src/components/chat/index.tsx:1740–1745`、`client.ts:539` | 前端唯一 Run input 载荷：拼接文本 / `{text}` | 见 §A |

### B2. 准入/Journal 幂等与持久化

| 位置 | 当前事实 | 风险 |
|---|---|---|
| `harness_core/runtime/admission.py:29`（及 `:88–104,200–206`） | `admission_request_fingerprint` 对 `RunRequest.to_dict()` 做 canonical digest | references 若进 to_dict 则改变指纹；空引用省略可保持旧请求字节/指纹不变 |
| `harness_adapters/state/schema.py:146,227` | `run_admissions.request_json TEXT NOT NULL`，v14 `ALTER TABLE ... ADD COLUMN request_json TEXT` | 旧行可为空；新请求含 references 后恢复可读 |
| `harness_adapters/state/sqlite.py:297,2062,2080,2172–2177,2531–2535,2559` | 读写 `request_json`；插入/冲突；`RunRequest.from_dict`；重验 fingerprint | 结构化字段若未进 `from_dict` 白名单会导致恢复失败 |
| `harness_core/runtime/commands.py:120,147,175,200` | command digest = `digest_json(command.to_dict())` | 命令层指纹也需同步 |

### B3. Transcript / 标题 / 删除 / 取消 / 重试 / 恢复 / 编辑

| 位置 | 当前事实 | 风险 |
|---|---|---|
| `harness_application/sessions/transcript.py:40–75` | `TranscriptEntry` 含 role/turn_id/attempt_no/retry_of_run_id 等；`source_version` property `:73–74`；`_transcript_source_version` `:1092` | 无 references/annotation 列；quote 回读前提是新增列或 content 编码 |
| `sqlite_transcript.py:168,327–367` | `CREATE TABLE transcript_entries(...)` 及迁移（turn_id/attempt_no/retry_of_run_id） | 结构化历史需新迁移 |
| `service.py:585–597,1791–1803,2222,2259,2286,2318` | 写 user entry；`get_transcript`；授权检索/读取/版本 API | 读视图 content 为纯文本 |
| `agent_http_api.py:785–830` | transcript GET 返回 entry_id/run_id/role/content/turn_id/attempt_no/retry_of_run_id/position；仅 user 带 `client_request_id`；limit 100 | 前端回读无引用；`client_request_id` 仅 user |
| `agent_http_api.py:895–917` | run success 时从 transcript assistant 取 `final_answer` | 无影响 |
| `harness_application/sessions/titles.py:91,561–576,601–614` | `TitleSource`；`read_source` 取**首条 user + 首条 assistant 的 content**；不满足则 `TitleNotReady` | `参考媒体：…` 行进入标题输入；结构化引用不可见 |
| `agent_http_api.py:1352–1356` / `service.py:400–424` | Session DELETE；有活跃 Run/非终态准入时 `SessionBusy`；删 transcript+artifacts | 引用快照/回读需考虑删除后失效 |
| `agent_http_api.py:1374–1378` / `service.py:1478` | POST cancel（命令幂等） | 无影响 |
| `agent_http_api.py:1389–1393` / `service.py:717,1160` | POST resume（审批恢复） | P2 恢复若需重放结构化输入需改 |
| `agent_http_api.py:1363` + `service.py:2387–2429` | 重试复用 POST runs + `retry_of_run_id`；`_retry_attempt` 有 unknown_run/not_failed/missing_turn/stale_attempt/input_mismatch | 见 B1：`input_mismatch` 只比 text |
| 消息编辑 | **不存在**：Agent API 无 PATCH/PUT、无 `/messages`；前端 `editText/onEditCancel` 仅 ChatInput 内部（`ChatInput.tsx:69–70,95–96,127,231–242,290`），ChatPage 未传 | 计划 P2/P5 “编辑”是全新端点+迁移，不是接线 |

### B4. Personal transcript / 证据摄取

| 位置 | 当前事实 | 风险 |
|---|---|---|
| `otakuneko_personal/ingestion.py:70,237,693–727` | `EvidenceIngestionService`；`from_transcript_outbox`；`source_invalidated`/`source_version_changed` 校验 | 已按 source_version 过期；quote revision_id 可复用该心智 |
| `otakuneko_personal_infrastructure/source_clients.py:46–96,130–155,159–179,185–193` | `TranscriptSourceClient`（session:read scope）、Outbox、history、adapter | 证据只读 entry content 纯文本 |
| `harness_adapters/personal_task_query.py:105–110,191,195`；`memory/personal_client.py:306` | `PersonalTaskTranscriptReader`、current_source_version/read_authorized_source；Session read scope 必需 | 结构化引用不进入 Personal 证据 |
| `otakuneko_backend/http_api.py:3922–3983,4051–4063,4270–4289`；`personal_memory_tools.py:148,189`；`service.py:2222–2318` | 装配与授权读取链 | 无引用载荷 |

### B5. 附件与多模态设施盘点（P6/P7 事实基线）

| 断言 | 证据 |
|---|---|
| 上传/附件端点、存储、multipart、blob 均**不存在** | `backend/src` grep `upload|attachment|Attachment|multipart|UploadFile` = 0 命中；`frontend/src` 命中仅为无关项：`WeeklyPlanHeader.tsx:4,63`（导出占位，Upload 图标）、`SmartSubscriptionModal.tsx:163,187`（torrent `upload_limit` 字段）、`AddMcpPage.tsx:61`（明确“不会自动上传”）；`composer-attachments` 是 chip 容器 CSS/testid（`ChatInput.tsx:266`） |
| 本地 media_id DTO 存在 | `otakuneko_services/catalog.py:71–80`：`MediaSummary {media_id,:73, entity_kind,:75, title,:76}`；`MediaDetails.media_id :196` |
| 外部三元组 DTO 存在 | `catalog.py:116–121`：`ExternalRefView {provider:118, entity_type:119, external_id:120, url:121}`；组装 `:1217–1221`；`find_by_external_ref` `:685,732–742`；校验 entity_type 1–64/external_id 1–256 `:1525–1526` |
| 模型多模态能力**不存在** | `harness_core/contracts/models.py:296–320` `ProviderCapabilities` 字段仅 tools/stream/structured_output/parallel_tool_calls/usage/max_context_tokens/reasoning；`supported_features` `:322–333`；`chat_completions.py:587–614` 消息体是 `{"role","content":str}` 无 content parts |
| 能力端点仅 POST 且仅 reasoning | `agent_http_api.py:618–645`（返回 `{schema_version, reasoning:{supported,selections,default}}`）、路由 `:1401`；**无 GET**；前端 `modelCheck.ts:115–126` POST、`ReasoningSelector.tsx:64–68` 消费 |
| 现有结构化载荷先例（非聊天） | `docs/compatibility/frontend-protocol.md:184–190`：`POST /api/v2/agent/infer`、`/agent/tasks` 的 `input` 是对象（`{media_id}`、`{media_id,style?}`）；聊天 Run 仍是 `{text}`（同文件 `:49,:66`） |

### B6. Control API / benchmark / eval / 文档契约

| 位置 | 事实 |
|---|---|
| `harness_host/control_api.py:108–353` | v1 命令分发；`POST /v1/runs` `:149–157`；`_make_run_request` `:380–393`（input 裸字符串）；cancel/approve/resume/recover 分支 `:222,241,260,293,311` |
| `backend/benchmark/`、`backend/evals/` | 无 `RunRequest/UserInput/input=` 命中 |
| `backend/benchmarks/concurrency/fakes.py:18–19,123–148` | 复用 `tests.harness.batch02_support.make_run_request`，纯文本 |
| `docs/compatibility/frontend-protocol.md:42,49,66` | 现状契约：browser Profile 仅文本对话+ask_user；runs body `input`；retry 需 `input.text` 与原始 turn canonical input 相等，409 reason 枚举 unknown_run/not_failed/missing_turn/stale_attempt/input_mismatch |

## C. 未提交改动（审计时工作区）风险

- 分支 `refactor/unified-tool-registration`；整工作区 **195 个文件、+22109/−5785**。本次涉及的文件 16 个、+2977/−364：`engine.py +1752`、`index.tsx +544`、`agent_http_api.py +271`、`service.py +192`、`client.ts +146`、`ChatInput.tsx +109`、`client.test.ts +71`、`sqlite.py +56`、`control_api.py +34`、`MessageList.tsx +19`、`AgentMessageRenderer.tsx +16`、`index.test.tsx`、`ChatInput.test.tsx`、`agent.fake.spec.ts 64 行`、`agent_fake_server.py +3`、`useRunExecutionStore.ts +1`。
- **HEAD 与工作区差异（关键）**：`git show HEAD` 的 `ChatInput.tsx` 有 `editText` 但**没有** `MEDIA_REFERENCE/chatReference`；媒体引用桥（`chatReference.ts`、ChatInput `:134–159`、ChatPage `:1735–1745`）全部未提交。P0 现状审计若基于 HEAD 会得出相反结论。
- **审计窗口内新增**（19:36:05–19:36:23）：`backend/src/harness_core/contracts/message_input.py`（untracked，303 行，含 `ReferenceType/ReferenceTarget/ReferenceItem`、上限 16/1024/2048/64KiB、幂等规范化）与 `contracts/execution.py` 的 `UserInput.references`（`:284–322`）；`contracts/__init__.py:84–93,180,206,275` 已导出。**但无任何测试**（`backend/tests` 对 `message_input|ReferenceItem` 零命中），且 HTTP/Service/Runtime/Transcript/前端均未消费。→ P1 契约层可能已被并发开始，正式审计需锁定提交/时间点，否则会与 `structured-message-backend-audit-notes.md`（19:36:06）中“`UserInput` 仅 text/input_ref”的锚点冲突。
- `docs/superpowers/plans/2026-11-29-structured-message-composer.md` 自身 untracked；`docs/reports/structured-message-backend-audit-notes.md`、`...-test-baseline-notes.md` untracked（并发审计产出）；`docs/contracts/structured-message-input-v1.md` 与 structured-message ADR **均不存在**（P0 计划要求的契约/ADR 尚未落盘）。
- 主要风险：①审计基于移动工作区，行号/现状说服力依赖快照时刻；②并发写同一批文件（`execution.py` 刚被改）可能让 P0 报告与实现漂移；③若直接以新契约文件作为 P0 结论，会误报“已实现”（实际仅类型层且无测试）；④未提交的媒体引用桥若被 P4/P5 重写，`index.tsx:1735–1745` 的文本 hack 需同步删除，否则标题/transcript 继续污染。

## 未找到 / 不存在（明确结论）

- 前端与后端均无结构化消息字段：`TranscriptEntry`、`Message`、`agentClient.acceptRun` body、SSE 事件、transcript HTTP DTO 均无 `references/annotations`。
- 无消息编辑端点或前端接线；`editText` 为死 UI（唯一后端 PATCH/PUT 搜索亦为空）。
- 无上传/附件端点、存储、DTO、multipart、本地文件/blob、quota；P6/P7 全新。
- 无 GET `/agent/models/capabilities`；能力端点仅 POST 且只描述 reasoning；无 vision/image/audio 能力位与 content parts。
- 无按 Session/对话保存的草稿：单页单槽、仅 text；无 references/annotation/展开状态恢复。
- 无“引用/选区”前端 UI；仅复制整条消息。
- 无媒体讨论后端端点：所有入口最终只是“新对话 + 拼接 `参考媒体：标题` 正文”。
- 无结构化引用测试（前端/后端）；P0 指定的 `docs/reports/structured-message-input-audit.md`、`docs/contracts/structured-message-input-v1.md`、structured-message ADR 均未创建（并发新增的 `message_input.py` 是未提交、未接线的契约草稿，不等同于完成品）。

## 计划假设 vs 代码（不符/需修正）

1. 计划 L25–28 “Agent HTTP 严格 `input=={text}`”：**成立**（`agent_http_api.py:855`，HEAD 亦然）；但核心契约已出现未提交 `UserInput.references`，P0 的“现状”表必须区分 HEAD 与工作区。
2. “ChatInput 文本+胶囊、发送回调、IME、工具栏、模型/推理/权限/取消”**成立**；“胶囊即结构化引用”不成立：chip 只到 `onSend`，下游只留 title。
3. “ChatPage 发送时构造消息、拼接参考媒体、乐观消息”**成立**，但乐观/历史/重试都无引用快照；标题与证据摄取会读到拼接文本。
4. “草稿键按页面生命周期/身份隔离”**成立**（`sessionResume.ts:41–45`），但不是按 Session；P4 的 `{text,references}` Session 级草稿需重写存储。
5. “media_id 本地 vs provider+entity_type+external_id 外部”DTO **存在**（`catalog.py`），但聊天/前端无对应 ReferenceTarget 载荷；`message_input.py` 的契约尚未接线。
6. “ProviderCapabilities/chat_completions/能力端点存在”**成立但纯文本**；P7 多模态（image/file）需新增能力位、content parts 与 GET/POST 端点，不能复用现状。
7. “编辑/重新生成”在 P2/P5 被依赖：编辑**完全不存在**；重试是“重发存文本 + 服务端 text 相等校验”，不是 editable canonical input。
8. 计划 P0 要求“审计并冻结当前字段/测试基线”：当前工作区未提交且仍在变更，正式报告需注明审计快照 commit/时间；`message_input.py` 的出现应在 P0 报告里作为“P1 已提前开始/未提交”事实记录。
