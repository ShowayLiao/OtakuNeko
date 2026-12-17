# Structured Message Input — P0 端到端审计报告

## 0. 快照、方法与边界

| 项 | 值 |
|---|---|
| 审计对象 | `docs/superpowers/plans/2026-11-29-structured-message-composer.md` P0（计划 L62–73） |
| 审计时间 | 2026-11-29 19:28–19:56（Asia/Shanghai）；报告成稿快照 **19:50** |
| 仓库 / 分支 / HEAD | `.`；`refactor/unified-tool-registration`；`bcade8b584693056b3ca6504f6d81509474834ed` |
| 工作区 | 大量未提交（约 195 文件、+22109/−5785）；审计期间 P1/P2/P3 正在并发落地（19:36 新增 `message_input.py`，19:39–19:50 HTTP/transcript/runtime/context 同步改动） |
| 方法 | 只读 `read`/`grep`/`git show`/`git status`/`git diff`；未运行新测试；测试结果引用 `docs/reports/structured-message-test-baseline-notes.md` 与窗口内验证记录 |
| 边界 | 本报告只记录事实与风险，不给出实现建议。行号均为上述快照；并发实现继续推进会导致漂移。HEAD 与工作区差异处单独标注。 |

P0 要求的三份交付物在本任务中落盘：本文、`docs/contracts/structured-message-input-v1.md`、`docs/adr/ADR-0031-structured-message-references.md`。纵深证据见 `docs/reports/structured-message-backend-audit-notes.md`、`docs/reports/structured-message-frontend-audit-notes.md`。

## 1. 结论摘要

1. **HEAD 端到端只有纯文本**：`ChatInput.onSend(text, contextItems)`（`frontend/src/components/chat/ChatInput.tsx:57`）→ ChatPage 把媒体 chip 标题拼成 `参考媒体：…` 正文（`frontend/src/components/chat/index.tsx:1735–1745`）→ `agentClient.acceptRun` 只发 `input:{text}`（HEAD `frontend/src/services/agent/client.ts`）→ 后端 HEAD 强制 `set(data["input"]) != {"text"}` 拒绝其他字段（HEAD `backend/src/otakuneko_backend/agent_http_api.py:855`）。
2. **工作区 P1 已实现结构化协议**（未提交）：`backend/src/harness_core/contracts/message_input.py`（352 行）定义 `ReferenceType/ReferenceTarget/ReferenceItem` 与上限；`contracts/execution.py:276–322` 的 `UserInput` 增加 `references`；`agent_http_api.py:836–871` 接受 `input:{text,references}`，对 image/file 返回 `reference_type_unavailable`；前端 `client.ts:36–75,558–588` 增加 `AgentReferenceItem` 与 `references` 参数。
3. **媒体引用身份仍会在发送链路丢失（HEAD 与工作区同）**：chip 携带 `id/title/source/sourceId/entityType`（`frontend/src/features/MediaAssist/chatReference.ts:13–23`），ChatPage 只保留 title（`index.tsx:1737–1739`），写入 transcript/乐观消息/重试的都是拼接字符串。P1 只提供协议能力，P4/P5 尚未接 UI。
4. **P2 持久化已部分落地（未提交）**：transcript 行新增 `references_json`/`display_json`（`backend/src/harness_application/sessions/sqlite_transcript.py:50,187–188,389–396`），`TranscriptEntry.references/display` 与 `TranscriptReferenceDisplay` 已存在（`transcript.py:41–121`），`source_version`/`content_digest` 已把引用规范 JSON 纳入摘要（`transcript.py:1228–1234`、`:159–164`）；但 **SessionService 写 user entry 仍只写 content**（`sessions/service.py:585–597`），HTTP transcript 行仍不返回 references/display（`agent_http_api.py:789–830`）。
5. **P3 模型投影已部分落地（未提交）**：`InputReferenceProjection`（`message_input.py:293–327`）、`REFERENCE_ONLY_INPUT_TEXT`（`:282–290`）已加入；Runtime 接受 `input_references`（`harness_core/runtime/engine.py:413,642–678,2053–2074`）；ContextBuilder 将其渲染为 user/untrusted 文本块（`harness_core/context/builder.py:48–58,482–502`）。应用层解析/授权/display 生成尚不存在（全仓 grep 无 resolution 模块）。
6. **准入/幂等指纹自动覆盖引用**：`admission_request_fingerprint = digest_json(RunRequest.to_dict())`（`harness_core/runtime/admission.py:29`）；`UserInput.to_dict` 仅在引用非空时加键（`execution.py:303–307`），因此旧纯文本请求字节与指纹不变。`run_admissions.request_json` 自 Journal v14 起持久化完整请求（`state/sqlite.py:2179`，回读 `:2526–2561`），`recover_admission` 从该处恢复（`service.py:1068`）。
7. **重试仍只比较纯文本**：`service.py:2396–2429` 的 `_retry_attempt` 用 `request.input.text != attempt.content` 判 `input_mismatch`（`:2425`）；结构化 retry 需在 P2 升级为完整规范输入比较，否则引用被静默丢弃或误判。
8. **标题与证据摄取继续消费拼接文本**：标题取首条 user/assistant content（`sessions/titles.py:561–576`），Personal 证据按 `source_version` 校验（`otakuneko_personal/ingestion.py:693–727`）；`参考媒体：…` 行会进入这些读者。
9. **消息编辑不存在**：Agent API 无 PATCH/PUT、无消息端点；前端 `editText/onEditCancel` 仅存在于 ChatInput（`ChatInput.tsx:69–70,95–96,127,231–242`），ChatPage 从未传入（`index.tsx:2771–2785`）。P2/P5 的“编辑”是新端点+迁移。
10. **附件与多模态设施不存在**：`backend/src` 对 `upload|attachment|multipart|UploadFile` 零命中；`ProviderCapabilities` 无 vision/image（`contracts/models.py:296–320`）；`chat_completions.py:521–620` 只发 `{"role","content":str}`；能力端点仅 POST 且只描述 reasoning（`agent_http_api.py:618–645,1401`）。P6/P7 为全新能力。

## 2. 主链逐层审计（快照 2026-11-29 19:50）

| 层 | 位置（file:line） | 当前字段/形状 | 对结构化输入的变更风险 | 已有测试 |
|---|---|---|---|---|
| ChatInput | `frontend/src/components/chat/ChatInput.tsx:57`（onSend）、`:126–129`（text/contextItems）、`:134–159`（媒体引用事件）、`:168–175`（发送守卫）、`:284–330`（TextArea/IME）、`:394–433`（模型/权限/取消） | `onSend(text: string, contextItems: SearchResultItem[])`；草稿只存 text；chip 仅 id/title/source | 签名需改；chip-only 消息与后端 `text+refs` 语义要对齐；IME/Enter/草稿行为已有测试需保持 | `ChatInput.test.tsx`（11 用例） |
| ChatPage | `frontend/src/components/chat/index.tsx:194–239`（transcriptMessages）、`:409–435`（appendDraft）、`:1731–1872`（handleSend）、`:1880–1999`（handleRetry）、`:2771–2785`（props） | 用户消息 `{id,content,runId,turnId,attemptNo}`；`inputText=[text.trim(),"参考媒体："+titles].join("\n\n")`；乐观消息无 extra；retry 重发 `userMessage.content` | 发送/乐观/历史/重试/恢复都要携带同一 structured payload；错误与未知结果路径不能回退纯文本 | `index.test.tsx`（54 用例） |
| Agent SDK | `frontend/src/services/agent/client.ts:36–75`（AgentReferenceItem 类型，工作区）、`:558–588`（acceptRun references 参数与 input 构造）；HEAD `:19–33` TranscriptEntry 无引用 | 工作区 `acceptRun(sessionId, text, clientRequestId, {…, references?})` → `input: references?.length ? {text,references} : {text}`；HEAD 只 `{text}` | 前端历史 DTO 尚无 references/display，刷新后仍只能显示拼接文本（P2 后需扩 `TranscriptEntry`） | `client.test.ts`（11 用例；新增 `:123` 结构化引用用例） |
| Agent HTTP | `backend/src/otakuneko_backend/agent_http_api.py:836–871`（accept_run）、`:789–830`（transcript）、`:1352–1416`（路由表） | 工作区输入键仅 `{text,references}`（`:859–861`）；解析 `:867`；`reference_type_unavailable` `:869–871`；幂等头与顶层白名单在同函数前段 | transcript 行仍未返回 references/display（P2）；路由表无 PATCH/PUT、无编辑/重新生成端点 | `tests/backend/integration/test_http_agent_api.py`（含 5 个新增结构化用例）、`test_structured_message_input.py`（306 行） |
| SessionService | `backend/src/harness_application/sessions/service.py:585–597`（写 user entry）、`:1791–1803`（get_transcript）、`:2396–2429`（retry） | 写 entry 用 `content=request.input.text`，**未传 references/display**；retry 只比 text（`:2425`） | 结构化引用不落 transcript 则历史/恢复/引用回读全断；retry 比较必须升级为完整规范输入 | `tests/harness/integration/test_chat_retry_attempts.py`；新增 `test_transcript_reference_persistence.py`（222 行） |
| RunAdmission / Journal | `harness_core/runtime/admission.py:29`；`harness_adapters/state/sqlite.py:2062,2179,2526–2561`；`state/schema.py:3`（18）、`run_admissions.request_json`（v14 起） | 指纹对 `RunRequest.to_dict()` 做 canonical digest；`request_json` 持久化完整请求；删除 Session 不删 run_admissions | 引用进入指纹后改变请求身份（符合预期）；`request_json` 永久保留会保留引用文本/annotation（隐私） | `test_batch202` 准入/恢复套件 |
| Runtime | `harness_core/runtime/engine.py:400–413`（input_text/input_references）、`:642–678`（run 接受 projections、仅引用时用占位文本）、`:2053–2074`（resume 同规则） | `_RunSession.input_text: str` + `input_references: tuple[InputReferenceProjection,...]`；`REFERENCE_ONLY_INPUT_TEXT` 只作用于模型输入 | 应用层尚未解析/授权引用并调用 run(input_references=…)；恢复时需重新解析与重新授权 | 现有 engine 套件；**无**引用投影集成测试 |
| ContextBuilder | `harness_core/context/builder.py:48–58`（渲染）、`:209,278,409`（参数）、`:482–502`（untrusted user 块） | 每个引用渲染为 `[referenced {type}: {id}] {title?}\n{text}`，`trust=UNTRUSTED_DATA`，source ref `{user_ref}:reference:{id}` | 压缩/预算尚未验证引用块的保留；history 投影不伪造正文 | `tests/harness/contracts/test_context_structured_compaction.py`（无引用场景） |
| Model Gateway | `harness_adapters/model/chat_completions.py:521–620`；`contracts/models.py:296–320` | 消息体 `{"role","content":str}`；`ProviderCapabilities` 无 vision/image/audio；能力端点仅 POST reasoning（`agent_http_api.py:618–645,1401`） | image/file 引用当前无法进入模型；P6/P7 前 HTTP 明确 400 `reference_type_unavailable` | 现有 adapter 套件 |
| Transcript | `sessions/transcript.py:41–121`（display/entry 字段）、`:1185–1219`（content/display 规则）、`:1228–1234`（source_version）；`sqlite_transcript.py:50`（v13）、`:187–188`（列）、`:389–396`（迁移）、`:711–712,779–780`（序列化） | entry 增加 `references/display`；`display` 必须是 references 子集；`source_version`/`content_digest` 将引用规范 JSON 追加进摘要；空引用旧行摘要逐字节不变 | quote 的 revision 校验、display 生成与 available=false 遮蔽尚未实现；API/前端回读在 P2 | `test_transcript_reference_persistence.py`（往返/v12→v13 迁移/版本敏感） |

## 3. 补充入口

| 入口 | 位置（file:line） | 当前事实 | 风险 |
|---|---|---|---|
| Control API（Harness v1） | `backend/src/harness_host/control_api.py:149–157,380–393` | `POST /v1/runs` 要求 `{session_id,client_request_id,input}`，但 `input` 是**裸字符串**：`text=_string(body["input"])`，`input_ref=f"input:{request_id}"` | 与 Agent API 的 `input:{text,references}` 形状不一致；结构化输入需单独修订该入口 |
| Benchmark / Eval 输入 | `backend/benchmark/`、`backend/evals/` 无命中；`benchmarks/concurrency/fakes.py:18–19,123–148`；`scripts/provider_smoke.py:81–83`、`scripts/harness_profile.py:629–631` | 均构造 `RunRequest(input=UserInput(text=...))`，纯文本 | DTO 升级后这些离线入口需保持可构造；无生产风险 |
| Session 标题 | `sessions/titles.py:91,561–576,601–614` | `read_source` 取首条 user + 首条 assistant 的 content；生成条件不足时 `TitleNotReady` | `参考媒体：…` 拼接行污染标题输入；结构化引用对标题不可见 |
| Personal transcript / 证据摄取 | `otakuneko_personal/ingestion.py:70,237,693–727`；`otakuneko_personal_infrastructure/source_clients.py:46–96,130–179`；`harness_adapters/personal_task_query.py:105–110,191,195`；`harness_adapters/memory/personal_client.py:306` | 证据读 transcript content 并绑定 `source_version`；Session read scope 必需 | 引用文本/annotation 不进入证据；source_version 公式已含引用，证据过期判断会自动收紧 |
| 删除 | `agent_http_api.py:1366–1370`（路由）、`sessions/service.py:400–424`、`sqlite.py:2197–2231` | 有活跃 Run/非终态准入时 `SessionBusy`；只删 transcript+artifacts；`run_admissions` 无删除路径 | 引用与请求正文永久保留（隐私/保留风险，P0 决策见 §7） |
| 取消 | `agent_http_api.py:1384–1388`、`sessions/service.py:1478` | 命令幂等（command_id+expected_state_version） | 无结构化输入影响 |
| 编辑 | **不存在** | Agent API 无 PATCH/PUT、无消息端点；前端编辑态为死 UI（`ChatInput.tsx:69–70,95–96,127,231–242`；`index.tsx:2771–2785` 未传） | P2/P5 需新端点+迁移，不是接线 |
| Retry | `agent_http_api.py:1378`（POST runs + retry_of_run_id）、`service.py:2396–2429`；前端 `index.tsx:1880–1999`、`client.ts` retryOfRunId | 服务端校验 unknown_run/not_failed/missing_turn/stale_attempt/input_mismatch；`input_mismatch` 只比 text；前端重发存下来的拼接 content | 结构化 retry 必须比较完整规范输入（text+references 顺序/id/target/annotation），否则引用丢失或误判 |
| 恢复/Resume | `agent_http_api.py:1393–1397`；`service.py:717,811,1068`（recover_admission 从 `request_json` 重建） | 审批恢复不重发 Run input；恢复读取 admission 请求而非 transcript | 结构化输入恢复天然来自 `request_json`；引用解析/授权需在 P2 重新执行 |
| 媒体讨论入口 | `frontend/src/components/media/MediaActionMenu.tsx:52,169–173`；`features/MediaAssist/index.tsx:50–107`；`features/MediaAssist/chatReference.ts:3–10,13–23,30–73`；`ChatInput.tsx:134–159`；`index.tsx:1735–1745` | 至少 4 个入口（详情菜单/详情弹窗/网格/快捷操作）→ `queueNewChatIntent`+`queueMediaChatPrompt`+`queueMediaChatReference` → 新对话 → chip → 发送时拼 `参考媒体：标题` | 纯文本桥；后端无 media-discuss 端点；P5 要求统一生成 ReferenceItem 且只消费一次 |

## 4. 附件设施盘点（结论：不存在）

| 断言 | 证据 |
|---|---|
| 上传/附件/文件端点、multipart、blob 存储**不存在** | `backend/src` grep `upload|attachment|Attachment|multipart|UploadFile` = 0 命中；`frontend/src` 命中均为无关项（`WeeklyPlanHeader.tsx:4,63` 导出占位图标、`SmartSubscriptionModal.tsx:163,187` torrent `upload_limit`、`AddMcpPage.tsx:61` 明确不自动上传）；`composer-attachments` 只是 chip 容器 testid（`ChatInput.tsx:266`） |
| 本地媒体身份 DTO 存在 | `otakuneko_services/catalog.py:71–80` `MediaSummary{media_id,entity_kind,title}`；`MediaDetails.media_id` `:196` |
| 外部三元组 DTO 存在 | `catalog.py:116–121` `ExternalRefView{provider,entity_type,external_id,url}`；组装 `:1217–1221`；`find_by_external_ref` `:685,732–742`；字段上限 `:1525–1526` |
| 结构化 media target 已定义（工作区） | `message_input.py:67–98` `LocalMediaTarget{media_id}` / `ExternalMediaTarget{provider,entity_type,external_id}`；HTTP 已接受（`agent_http_api.py:867`） |
| 图片/文件 target 已定义但不可用（工作区） | `message_input.py:143–152` `AttachmentTarget{attachment_id}`；HTTP 明确 400 `reference_type_unavailable`（`agent_http_api.py:869–871`）；fixture `launch_scope.explicitly_unavailable` |
| 模型多模态能力**不存在** | `contracts/models.py:296–320` 无 vision/image/audio；`chat_completions.py:521–620` 只发字符串 content；能力端点仅 POST reasoning，无 GET |
| 现有结构化载荷先例（非聊天） | `docs/compatibility/frontend-protocol.md:184–190`：`/api/v2/agent/infer`、`/agent/tasks` 的 `input` 是对象（`{media_id}` 等）；聊天 Run 仍是文本（同文件 `:42,49,66`） |

## 5. 计划假设 vs 代码

| # | 计划假设 | 代码事实 | 结论 |
|---|---|---|---|
| 1 | Agent HTTP 严格 `input=={text}`（计划 L25–28） | HEAD `agent_http_api.py:855` 成立；工作区已放宽为 `{text,references}`（`:859–861`） | 成立（按 HEAD）；P0 报告须区分 HEAD 与工作区 |
| 2 | ChatInput 文本+胶囊 | `ChatInput.tsx:57,126–129` 成立 | 成立；但胶囊不是结构化引用，下游只保留 title |
| 3 | ChatPage 发送时拼接“参考媒体” | `index.tsx:1735–1745` 成立 | 成立；这是纯文本 hack，P4/P5 需删除 |
| 4 | 草稿按页面生命周期/身份隔离 | `sessionResume.ts:41–45,47–50,69–78` 成立 | 成立；但单页单槽仅 text，无 Session 维度（P4 差距） |
| 5 | media_id 本地 vs provider+entity_type+external_id 外部 | `catalog.py:71–80,116–121` DTO 存在；工作区 `message_input.py` 新增对应 ReferenceTarget | 部分成立：DTO 存在但聊天/前端此前无载荷 |
| 6 | ProviderCapabilities / chat_completions / 能力端点存在 | 均存在但纯文本（`contracts/models.py:296–320`；`chat_completions.py:521–620`；`agent_http_api.py:618–645`） | 成立但不足以支撑 P7 多模态 |
| 7 | 依赖编辑/重新生成（P2/P5） | 编辑完全不存在；无 regenerate 端点，只有 `retry_of_run_id` + `recover_run` | 不符：属全新端点 |
| 8 | 引用落 transcript 后可回读 | `TranscriptEntry`/sqlite v13 已有 references/display，但 service 写 entry 未传、HTTP transcript 行未返回（P2 进行中） | 部分实现 |
| 9 | 压缩使用 C1–C5 等标签 | `contracts/compaction.py:27–88` 实际为 `extractive-v1`/`llm-summary-v1` | 不符（术语） |
| 10 | `sessions/run_admission.py` 是 fingerprint 模块 | 实为容量控制 `RunAdmissionController`；fingerprint 在 `harness_core/runtime/admission.py:29` | 不符（模块归属） |
| 11 | `resolved_turn_id` 是字段 | 实为 `transcript.py:143–145` 的 property | 不符（细节） |
| 12 | 计划行数为文件行数 | 计划行数多为无空行计数（如 engine.py 全量 10267 行） | 不符（统计口径） |

## 6. 测试基线结果

后端基线（`docs/reports/structured-message-test-baseline-notes.md`，命令与退出码为实测）：

| 运行 | 命令 | 退出码 | 结果 |
|---|---|---|---|
| A（19:29） | `uv run --locked python -m pytest tests/backend/integration/test_http_agent_api.py tests/harness/integration/test_chat_retry_attempts.py tests/harness/contracts/test_context_structured_compaction.py -q` | 1 | 1 failed, 52 passed, 64.63s |
| B（19:33） | 同上全量复跑 | 0 | **53 passed**, 68.78s |
| C（19:32） | 仅失败 nodeid 单跑 | 0 | PASS |

失败细节：`test_http_agent_api.py::test_authenticated_agent_run_reads_personal_memory_from_another_session`，`AssertionError: assert 2 == 3`（`test_http_agent_api.py:1902`，2s deadline 内 Fake Model 调用计数 2）→ **时序敏感 flaky，非稳定回归**。

前端基线：原命令（4 个定向文件）因沙箱 `spawn EPERM`（vite config 加载）**NOT RUN**；使用既有 realpath shim + `--pool=threads` workaround 后 exit 0：**94 passed**（`client.test.ts` 11、`ChatInput.test.tsx` 11、`MessageList.test.tsx` 18、`index.test.tsx` 54）。审计窗口内 P1 验证记录另报：contracts 套件 600 passed / 2 skipped；`test_http_agent_api.py` 5 个新增结构化用例 PASS（已知 flaky 仍偶发）；Ruff 在 P1 改动文件报 3 个未修复问题（`__init__.py` I001、`message_input.py:186` E501、`:258` SIM108）。

## 7. P0 结论与决策

1. **P0 审计结论**：计划对 HEAD 现状的判断基本准确（纯文本全链、媒体拼正文、草稿文本单槽、无附件/编辑/多模态）；工作区 P1 已提前实现结构化契约，P2/P3 正在实现，P2 的 transcript 持久化与 P3 的 Runtime/ContextBuilder 投影已部分落盘但未接线到 Session/HTTP/前端。
2. **冻结版本**：API `schema_version` 1.0 的向后兼容增量（contract version 1.0，见 `structured-message-input-v1.md`）；Journal schema **18**（不变，`run_admissions.request_json` 自 v14 起已存在）；Transcript schema **13**（本轮 12→13，新增 `references_json`/`display_json`，迁移已存在）。
3. **保留语义决策**：**保留 `run_admissions.request_json` 现有保留语义**——结构化输入随 `RunRequest.to_dict()` 持久化，Session 删除不级联删除 `run_admissions`，恢复以该 JSON 为准。本阶段**不新增级联删除**；据此接受并记录风险：被删除 Session 的正文、引用目标、annotation、quote selected_text 仍长期保留在 Journal，需由后续隐私/保留策略（R3/Q1）处理。
4. **冻结错误码**：`invalid_request`（400）、`reference_type_unavailable`（400）、`idempotency_conflict`（409）、`retry_conflict`（409，reason 含 `input_mismatch` 等既有枚举）。
5. **P0 退出条件**：契约 + fixture + 契约测试已冻结（`backend/tests/harness/fixtures/contracts/structured_message_input_v1.json`、`backend/tests/harness/contracts/test_structured_message_input.py`）；P2/P3 剩余项（transcript API 回读、retry 完整规范比较、display 生成/available 遮蔽、应用层引用解析、模型投影集成测试、前端类型/UI）在契约 §9 标注为 in-progress/planned，不属 P0 完成判据。
