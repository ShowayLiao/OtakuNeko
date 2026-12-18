# Structured Message Composer — P0 后端只读审计笔记

- 审计对象：`docs/superpowers/plans/2026-11-29-structured-message-composer.md` P0–P3（计划第 62–107 行）。
- 基线：工作目录 `.`，审计时工作树**含大量未提交改动**（见 §8 R10），不是干净 HEAD。
- 方法：只读 `read`/`grep`；未执行测试或构建（本任务约束）。**验证状态：NOT RUN**，下文“已有测试”均为已存在测试的静态映射，不代表本审计运行过。
- 行号均为当前工作树实际行号（2026-11-29 本地时间）；注意计划中的“N 行”是**去空行数**（如 engine.py 全文 10230 行、计划写 9847），计划内行号锚点会漂移，必须重新 grep。
- 唯一写入文件：本文件。未修改任何源码。

## 0. 结论摘要

1. 计划关于“`input` 严格 `== {"text"}`”的判断**成立**：`backend/src/otakuneko_backend/agent_http_api.py:855-856` 用 `set(data["input"]) != {"text"}` 硬校验，顶层还另有一层白名单 `:839-849`。
2. 准入指纹唯一输入是 `RunRequest.to_dict()`：`backend/src/harness_core/runtime/admission.py:29` / `:34-39`；`RunRequest.to_dict` 在 `backend/src/harness_core/contracts/execution.py:322-336`，`UserInput` 在 `:269-287`（`reject_unknown_fields({"text","input_ref"})`）。新增结构化 references 必须同时改 API、DTO、`to_dict`、SQLite `request_json` 与指纹测试。
3. `run_admissions.request_json` 确实存在（Journal v14 `ALTER TABLE` 追加，可空），写入 `sqlite.py:2169-2181`，读取 `sqlite.py:2526-2535`，用于 `recover_run`/`recover_admission`/`verify_request`；**代码中没有任何删除 `run_admissions` 的路径**，session 删除只删 transcript 与 artifacts（`service.py:400-423`、`:2200-2220`）。
4. Transcript 当前 `_SCHEMA_VERSION = 12`，Journal `SCHEMA_VERSION = 18`；`TranscriptEntry` **没有** `resolved_turn_id`/`source_version` 字段，二者是 property 或 API 映射（`transcript.py:60,72`、`agent_http_api.py:802`）。
5. 上下文体裁仍是纯字符串：`ContextMessage.content: str`（`contracts/context.py:236`）、`ContextBuilder.build(user_text: str)`（`builder.py:188`）、`chat_completions._render_message` 只发 `{"role","content":str}`（`chat_completions.py:521-620`）；`ProviderCapabilities` 无 vision/image 能力位（`contracts/models.py:297-301`）。
6. 现存“引用媒体”只是前端文本 hack：`frontend/src/components/chat/index.tsx:1731-1745` 把标题拼成 `参考媒体：A、B` 追加到 prompt；**没有** upload/attachment/blob/quota 设施（见 §6）。
7. `backend/src/harness_application/sessions/run_admission.py` 是**容量控制**（`RunAdmissionController`，`:74`），不是幂等指纹模块；幂等准入在 `harness_core/runtime/admission.py` + `adapters/state/sqlite.py`。计划 P2 的“runtime/{admission,engine}.py、state/{sqlite,inmemory}.py”路径命名与实际结构不符（§9）。

## 1. 准入链

| 环节 | file:line | 关键签名/字段 | 当前行为 | 改动风险 | 已有测试 |
|---|---|---|---|---|---|
| HTTP 创建 Run | `agent_http_api.py:1363`（路由）、`:832` | `POST /api/v2/agent/sessions/{session_id}/runs`；handler `async def accept_run(request)` | 校验后调 `service.accept_run`，202/409，body 见 `:879-891` | 端点/dto/指纹同步改 | `tests/backend/integration/test_http_agent_api.py:141` |
| 顶层白名单 | `agent_http_api.py:839-849` | 允许 `reasoning`/`retry_of_run_id`/`permission_mode` 之外的 exact set：`{schema_version, client_request_id, input, model}` | 多余字段直接 400 | 新字段必须在此显式加入，且保持拒绝未知键 | `test_http_agent_api.py:1570`、`:1611` |
| Idempotency 头 | `agent_http_api.py:850-852` | `idempotency-key == data["client_request_id"]` | 不等即 400 | 无 | `test_http_agent_api.py:1611` |
| input 校验 | `agent_http_api.py:853-856` | `schema_version=="1.0"`、`input` 为 Mapping、`set(input)=={"text"}`、`text: str` | 严格等值 | **改为“允许可选键+拒绝未知键”后，旧请求字节/摘要必须不变** | 同上 + `test_agent_post_enforces_shared_json_content_type_and_size_limit:542` |
| RunRequest 构造 | `agent_http_api.py:868-878` | `RunRequest(session_id, input=UserInput(text=...), agent_profile_ref=BROWSER_AGENT_PROFILE_ID, client_request_id, reasoning, permission_mode, run_options={"retry_of_run_id"})` | 无结构化输入 | 需保留 run_options 语义 | — |
| Service 准入 | `service.py:426/436` → `_run:448` | `input: RunRequest`；`accept_run(identity, request)` | 原始流程：`_repair_session_state`→`_create_command`→`admission.reserve:469`→`freeze_history:565-582`→写 user entry `:585-597`→`_execute:606-613` | 指纹、user entry 内容、recover 路径都以 `request.input` 为源 | `tests/harness/integration/test_batch202_session_admission.py:102,264,376` |
| 用户 entry 写入 | `service.py:585-597` | `TranscriptEntry(entry_id=f"{run_id}:user", run_id, role=USER, content=request.input.text, turn_id=retry_turn_id, retry_of_run_id)`；`append_committed_async(..., expected_previous_run_id=retry_of_run_id)` | 只存 `text` | 结构化输入要么编码进 content（影响 `source_version`），要么新增列（Transcript v13） | `test_chat_retry_attempts.py:182` |
| 指纹计算 | `harness_core/runtime/admission.py:29-52` | `admission_request_fingerprint(request, actor)`；直接用户 `digest_json(request.to_dict())`，委托 actor 额外混入 identity 6 字段 | 规范化 JSON 摘要 | references 必须进入 `to_dict` 且稳定排序/空值省略 | `test_batch202_session_admission.py:102,264` |
| SQLite 幂等准入 | `adapters/state/sqlite.py:2052-2195` | `_sync_reserve(command, *, run_id)`；指纹 `:2062`；冲突 `:2079-2084`；legacy 保护 `:2092-2095`；写 `request_json` `:2179` | 同 key 同指纹复用 run；不同指纹 `IdempotencyConflict` | 指纹变更=所有旧 client_request_id 重放失效，需兼容策略 | `test_batch202_session_admission.py:102`、`test_chat_retry_attempts.py:311` |
| 请求回读 | `sqlite.py:2526-2535` | `request_for_run(run_id) -> RunRequest|None`（`request_json` 反序列化）；旧行 NULL → None | 恢复/恢复准入依赖 | 新字段若不在 `from_dict` 白名单会抛错 | `test_batch202_session_admission.py:376` |
| 请求校验 | `sqlite.py:2537-2561` | `verify_request(run_id, request, actor)`：`owner.same_execution_identity` + `request_digest == fingerprint(request)` | resume/recover 强校验 | 指纹规范化差异会导致合法 resume 被拒 | `test_batch202_session_admission.py:526` |
| 恢复路径 | `service.py:717`（resume）`:811`（recover）`:1068`（recover_admission） | 用户输入来自 `admission.request_for_run(run_id)`；要求 transcript 有 `run_id:user` | **恢复不读 Transcript 正文** | 结构化输入必须持久化在 `request_json`，否则恢复丢引用 | `test_batch202_session_admission.py:337` |
| Retry | `service.py:2387` `_retry_target`、`:2396` `_retry_attempt`、`:2425` | `request.input.text != attempt.content` → `RetryRejected(reason="input_mismatch")` | **只比较正文**（P2 升级点） | 需比较完整规范输入；旧 retry 请求要兼容 | `test_chat_retry_attempts.py:278,295` |
| Cancel | `service.py:1478` | `cancel_run(identity, run_id, *, session_id, command_id, expected_state_version)` | 只改 Journal/命令，不写 Transcript | 低 | `test_http_agent_api.py:701` |
| Delete session | `service.py:400`；`sqlite.py:2197-2231` | `delete_session(identity, session_id)`；`begin_session_delete` 先占 slot | 有非终态 run/`RESERVED`/`USER_RECORDED` → `SessionBusy`；只删 transcript + artifacts | **`run_admissions`/`request_json` 永久保留**（含结构化引用），P0 需明确留存策略 | `test_http_agent_api.py:1188,1240`、`test_batch202_session_admission.py:187` |
| Transcript 查询 | `service.py:1791`；`agent_http_api.py:785` | `get_transcript` → `_repair_session_state:2349` → `transcript.snapshot` | API 行字段 `:796-811`（`content` 为 str，`turn_id` 用 `resolved_turn_id`） | 冻结 DTO 时必须决定是否加 `references`；旧响应向后兼容 | `test_http_agent_api.py:141` |
| client_request_id 回查 | `service.py:2018` | 需该 run 有 USER entry，否则 `SessionAccessDenied`；返回 `admission.client_request_id_for_run` | 前端重连去重依赖 | 无 | `test_http_agent_api.py:141` |
| 标题 | `service.py:387` | `generate_session_title(identity, session_id)`（`SessionTitleService.generate_now`） | 与结构化输入无关 | 低 | `test_http_agent_api.py:1093,1154` |
| 内存准入 | `harness_core/runtime/admission.py:55` | `InMemoryRunAdmission`；`request_for_run:191`、`verify_request:194` | 仅测试/内存宿主；**不在 `state/inmemory.py`** | P2 必须两处实现对称 | `test_p4_admission.py`（容量侧） |
| 容量准入 | `sessions/run_admission.py:23,74,115-137` | `RunCapacityExceeded(code="run_capacity_exceeded")`、`RunAdmissionController.admit/reserve/release` | root/interactive/background 上限 | 与幂等准入无关，勿混改 | `tests/harness/integration/test_p4_admission.py:102,122,144,169` |

## 2. 持久化

| 对象 | file:line | 字段/版本 | 现状与风险 |
|---|---|---|---|
| Journal 版本 | `adapters/state/schema.py:3`；`migrations.py:36-45,273` | `SCHEMA_VERSION = 18`；内联迁移链每步 `PRAGMA user_version=N` | 新列 → 新增 `SCHEMA_V19` 并递增 19；`version > SCHEMA_VERSION` 直接拒绝打开（`migrations.py:37-40`） |
| `run_admissions` | `schema.py:53-60`；`schema.py:227` | `(tenant_id, principal_id, session_id, request_id, request_digest, run_id)` PK 前三者+request_id；v14 `SCHEMA_V14` 加 `request_json TEXT`（**可空**） | 旧行 `request_json IS NULL` → `request_for_run` 返回 None → 恢复被拒（`sqlite.py:2092-2095` 的 legacy 分支） |
| `session_admissions_v2` | `schema.py:104-117` | `(run_id PK, phase, history_version, history_refs_json, failure_code)`；phase ∈ `reserved/user_recorded/run_created/admission_failed`（`ports/admission.py:19-23`）；CHECK：`history_version` 与 `history_refs_json` 同 NULL/同非 NULL | `history_refs` = entry_id 字符串数组；`history_version` = `len(entries)`（`history_reader.py:65`）→ 增删 entry 才变，**引用内容变化不使其失效** |
| `session_slots` | `schema.py:62-70`；`sqlite.py:2044-2195` | `(tenant_id, principal_id, session_id) → active_run_id` | 双写：`session_slots` 与 admission 行同事务；P2 新写入不得绕过 slot 事务 |
| 请求 JSON 内容 | `sqlite.py:2179` | `json.dumps(command.request.to_dict(), separators=(",", ":"))` | 与指纹同源；新增字段即自动进入落库，但**旧行无该字段**，`RunRequest.from_dict` 不得强制必填 |
| 删除/保留 | grep `DELETE FROM` 于 `sqlite.py` 无 `run_admissions` 命中 | — | `run_admissions`、`run_owners`、`runs` 在 session 删除后仍保留；`request_json` 中的媒体引用/正文永久驻留（隐私/留存决策项） |
| Transcript 版本 | `sessions/sqlite_transcript.py:40` | `_SCHEMA_VERSION = 12`；`:146-149` 拒绝更高版本 | 结构化输入若需新列 → v13；`:327-350` 是既有加列迁移范式（`turn_id/attempt_no/retry_of_run_id` + 索引） |
| `transcript_entries` | `sqlite_transcript.py:168-181` | `session_id TEXT NOT NULL REFERENCES application_sessions ON DELETE CASCADE`；`PRIMARY KEY (session_id, entry_id)`；`UNIQUE (session_id, position)`；`position > 0`；列含 `run_id, role, content, schema_version`（v? 迁移后追加 `turn_id, attempt_no, retry_of_run_id`，`sqlite_transcript.py:327-350`） | content 只有 str；无 JSON 列；无 `resolved_turn_id` 列 |
| `transcript_outbox` | `sqlite_transcript.py:215-235,271-301` | `event_id,event_type,tenant_id,subject_ref,source_kind,source_id,source_version,committed_at` | `source_version` 派生规则见 §3 |
| 幂等写入 | `sqlite_transcript.py:644-690`（append）、`:692-767`（append_committed） | 先按 `(session_id, entry_id)` 查，`stored != replace(entry, position=stored.position)` → `TranscriptConflict`；position=`MAX+1` | 新增字段会改变等值比较 → 旧 entry 重放会被判冲突（需明确“缺省=空”语义） |
| attempt 规则 | `sqlite_transcript.py:769-810` | `turn_id` 必填；`retry_of_run_id != expected_previous_run_id` 拒绝；`latest_attempt` 必须是该 turn 最新；同 run_id 复用拒绝；`attempt_no = latest+1` | P2 “完整输入比较”要与 attempt 规则协同 |
| 幂等测试 | — | — | `test_chat_retry_attempts.py:349,410,456`；`test_batch202_session_admission.py:579`（journal v6 迁移保 v4 数据） |

## 3. Transcript DTO 与历史投影

| 项 | file:line | 事实 | 风险 / 备注 |
|---|---|---|---|
| `TranscriptEntry` 字段 | `transcript.py:29-43` | `entry_id, run_id, role, content:str, schema_version="1.0", turn_id:str|None=None, attempt_no:int=1, retry_of_run_id:str|None=None, position:int=0` | 计划中的 `resolved_turn_id` **不是字段**，是 property `:60`（`turn_id or run_id`） |
| 校验 | `transcript.py:45-58` | role∈{user,assistant}；`attempt_no>=1`；`retry_of_run_id != run_id` | 加字段需同步 `__post_init__` |
| 投影 | `transcript.py:64` | `as_context_message()` → `ContextMessage(role, content, trust=UNTRUSTED_DATA, source=SourceRef(SESSION_HISTORY, entry_id))` | 引用若只在元数据，模型看不到 |
| source_version | `transcript.py:72,1092-1094` | `sha256"{schema_version}\0{role}\0{content}"` | **content 是唯一内容输入**；引用编码进 content 才会使版本变化 |
| content_digest | `transcript.py:76` | `sha256(content)` | 与上同 |
| 历史版本 | `history_reader.py:50-109` | `snapshot(version=len(entries))`；`refs=tuple(entry_id)`；`_logical_turns` 按 run 配对；委托 actor 无 `session:read` 返回空 | 版本不反映引用内容 |
| 投影工程 | `context_projection.py:68-118,267-320` | summary current 判定 `:80-85`；`expand` 从调用方 entries 取片、返回 `source_version/content_digest`；`_entries_version :309 = digest([{entry_id, role, content_digest}])` | 与 engine `_summary_entry_version`（`engine.py:4844-4854`）**必须一致**，否则 resume 丢 summary |
| API 映射 | `agent_http_api.py:796-811` | 行含 `entry_id,run_id,role,content,turn_id(←resolved_turn_id),attempt_no,retry_of_run_id,position,client_request_id` | P0 冻结 DTO 的现网真实形状 |
| 修复 | `service.py:2349` `_repair_session_state`、`:2385` `_repair_assistant_entries`；`service.py:1034` `resolve_admission` | `get_transcript:1791` 显式触发修复；启动/恢复另有 reconcile | 名称是 `_repair_session_state`，仓库无 `repair_transcripts` 符号（计划假设不符） |
| 失效事件 | `sqlite_transcript.py:844-877` | `invalidate_source` 用 `_transcript_source_version(entry) != source_version` 判定 | 引用内容不进入 source_version 时，引用过期无法触发失效 |
| 历史回放测试 | — | — | `tests/harness/integration/test_context_baseline.py:592`、`test_reasoning_history_replay.py:404,434`、`test_core_v3_compaction_runtime.py:308`、`test_core_v2_summary_persistence.py:102`、`test_forgotten_context.py:83` |

## 4. Runtime / Context

| 环节 | file:line | 现状 | 风险 |
|---|---|---|---|
| 首轮输入 | `harness_core/runtime/engine.py:641` | `input_text=request.input.text` 穿过 Run 生命周期（`_RunSession.input_text` `:400`） | 结构化输入必须在 Runtime 前被规范化；Runtime 只认 `str` |
| 恢复输入 | `engine.py:2013-2039,2134` | resume 用 trusted `input_text`，否则 `request.input.text`；空则 `ValueError` | 与 `service.recover_run` 的 `request_for_run` 联动 |
| ContextBuilder | `context/builder.py:170-188,349` | `build(**execution_context, model_call_id, user_text:str, user_ref, history, ...)`；`evaluate` 同参 | **无 content-blocks 参数**；P3 需改签名或编码进 user_text |
| 上下文 DTO | `contracts/context.py:236,391,686` | `ContextMessage.content:str`；`ContextSourceManifest(session_history_version...)`；`ContextSnapshot(...)` | 若引入 image parts，需同时改 manifest 版本语义 |
| manifest 版本 | `engine.py:6529-6588` | `session_history_version = digest_json([message.to_dict() ...])`（全量 ContextMessage） | 与 `_entries_version` 不同源（一个是 entry 三元组、一个是消息 JSON）；P3 改 user 消息形态会影响两者 |
| 压缩 | `context/compaction.py:85-89`；`contracts/compaction.py:27-88`；事件 `contracts/events.py:130-133`、`events/projector.py:560-671` | `DeterministicCompactor(policy_version="extractive-v1")`；结构化摘要仅长 JSON；C1–C5 标签在代码中**不存在** | 大引用/base64 会被当字符串截断；需限定引用体积与渲染方式 |
| summary 工具 | `builder.py`（`session.conversation.expand` 相关工具定义在 `harness_adapters/conversation_search.py:174-231`） | `session_expand_definition` input `{entry_ref,offset,limit}`，`set(arguments) != {…}` 硬校验 `:254`；permission `session:read` | P3 增参数会破坏严格键校验及既有测试 |

## 5. 模型侧 / 媒体读取

| 项 | file:line | 事实 |
|---|---|---|
| 能力位 | `contracts/models.py:297-301` | `ProviderCapabilities`: `supports_tools/supports_stream/supports_structured_output/supports_parallel_tool_calls`；**无 vision/image/content-block** 位（`:323 supported_features` 为自由集合） |
| 模型请求 | `contracts/models.py:382-386` | `ModelRequest(messages: tuple[ContextMessage,...])` |
| 序列化 | `adapters/model/chat_completions.py:521-620` | `_render_message` 逐条发 `{"role": ..., "content": str}`；tool 附 `tool_call_id`；其他 role 抛 `ProviderProtocolError`；**grep `image|vision` 无命中** |
| Continuation | `chat_completions.py:94,610` | replay 只允许 `content/reasoning_content/tool_calls` |
| ToolResult artifact | `harness_core/contracts/artifacts.py:21-34` | `MAX_TOOL_ARTIFACT_BYTES=1MiB`、`MAX_RUN_ARTIFACT_BYTES=8MiB`、`MAX_ARTIFACT_READ_CHARS=4000`；`TOOL_RESULT_READ_CAPABILITY_ID="tool_result.read"`、`SESSION_EXPAND_CAPABILITY_ID="session.conversation.expand"` |
| 读取适配器 | `harness_adapters/tool_result_read.py:42-110`；`harness_adapters/conversation_search.py:24-50,99-120` | 严格 input schema + `permission_requirements=("session:read",)`；实际 ACL 在 `service.py:2044-2138`（`context.scopes` + `_require_delegated_read`） |
| 媒体 DTO | `otakuneko_services/catalog.py:71`（`MediaSummary.media_id/media_type/...`）、`:116-121`（`ExternalRefView(provider, entity_type, external_id, url)`）、`:148`（`ImageView`）、`:177`（`MediaDetails`） | 计划所述 `provider+entity_type+external_id` = `ExternalRefView` |
| 媒体读取服务 | `otakuneko_services/media_reads.py:400-535` | `MediaReadService.get_detail/relations/broadcasts/...`；docstring `:403-405`：调用方负责认证，服务只做域规则 |
| 媒体 ACL 入口 | `otakuneko_backend/internal_api.py:302-329`（`context_resolver` 前置；`_media_id` `:285` 仅长度）；`otakuneko_backend/http_api.py:1335-1395,1587`（mint internal token + `context_resolver=resolve`）；`mcp/catalog.py:136,169`（`LocalMediaReads`）；`mcp/internal_identity.py:38,63,239,248` | media 读取按 `ServiceRequestContext` 走 internal token；**逐资源可见性/私有库判定在 CatalogService 侧，本次未逐行核实（待 P3 补）** |
| 浏览器 Agent | `otakuneko_backend/browser_agent.py:190-206,211-265` | 能力从工具定义 permission 推导；系统指令把用户输入/历史/tool result 当不可信数据 |

## 6. 附件设施（P6/P7 记录）

- `backend/src` 全量 grep `upload|attachment` 仅命中 3 处且无关：`otakuneko_personal/retrieval.py:320,1082`（注释 quota）、`contracts/artifacts.py:32`（`ARTIFACT_ERROR_RUN_QUOTA_EXCEEDED`）。
- **不存在** upload 端点、attachment 表/DTO、attachment_id、配额表或媒体读取"附件"抽象。P6/P7 的附件设计需从零定义，不能假设现有落点。
- 唯一近似能力：ToolResult artifact 捕获/读取（`contracts/artifacts.py` + `adapters/tool_result_read.py`）与前端媒体选择（`frontend/src/components/chat/index.tsx:1731-1745` 拼文本）。

## 7. 测试映射

| 模块 | 测试文件 | 关键函数 |
|---|---|---|
| HTTP 准入/指纹 | `backend/tests/backend/integration/test_http_agent_api.py` | `:141` accepts_run/reconnect、`:542` content-type/size、`:1536` reasoning persisted、`:1570` invalid reasoning、`:1611` **fingerprint covers reasoning**、`:1188/:1240` delete_session、`:701` disconnect、`:753` revalidate、`:804` SSE canary |
| 幂等准入/恢复 | `backend/tests/harness/integration/test_batch202_session_admission.py` | `:102` user_entry_survives_missing_run、`:187` delete marker、`:264` same_key_retry_frozen_history、`:337` startup_reconcile、`:376` reserved_without_user_entry、`:417` fail+release、`:488` no race、`:526` revoked delegation、`:579` **journal v6 migration** |
| 容量准入 | `backend/tests/harness/integration/test_p4_admission.py` | `:102,:122,:136,:144,:169,:184,:243,:263,:278` |
| retry/attempt | `backend/tests/harness/integration/test_chat_retry_attempts.py` | `:182,:224,:249,:278,:295`（仅正文比较现状）、`:311` idempotent replay、`:328` concurrent、`:349` store rejects、`:391`、`:410` **v10 migration**、`:456` legacy entries、`:493` session_busy |
| Session expand 安全 | `backend/tests/harness/security/test_core_v2_session_expand.py` | `:58` provenance、`:171` search→expand、`:245` **invalidated unreadable** |
| 对话搜索安全 | `backend/tests/harness/security/test_core_v2_conversation_search.py:334-365`；`test_batch08_injection.py:55` | owner 校验、搜索边界 |
| 历史/投影版本 | `backend/tests/harness/integration/test_context_baseline.py:592`；`test_reasoning_history_replay.py:248,259,404,434`；`tests/harness/acceptance/test_core_v3_compaction_runtime.py:308`；`test_core_v2_autocompact.py:127,191,451,525,535`；`test_core_v2_summary_persistence.py:102`；`test_forgotten_context.py:83`；`test_core_v3_long_run_context.py:169,263` | `_entries_version`/summary 当前性/压缩恢复 |
| 压缩契约 | `backend/tests/harness/contracts/test_context_structured_compaction.py` | `:12,:32,:47,:57,:63` |

## 8. 关键风险表

| # | 风险 | 位置 | 影响 | 建议验证 |
|---|---|---|---|---|
| R1 | 严格 `set(input)=={"text"}` + 顶层 exact set + `UserInput.from_dict` 的 `reject_unknown_fields` 三处独立校验 | `agent_http_api.py:839-856`；`execution.py:284-287` | 漏改任一 → 400 或指纹不变 | 参数化 API 测试 + 旧纯文本请求字节/摘要等价 fixture |
| R2 | 指纹只覆盖 `request.to_dict()`，规范化未定义（顺序/空数组/缺省） | `admission.py:29-52`；`sqlite.py:2062,2179` | 同 key 合法重发被误判 `IdempotencyConflict`（409）；旧客户端重放失效 | 旧请求摘要 fixture；缺省 references 必须与不加字段的摘要一致（参照 `execution.py:331-336` 的“只在显式提供时入 to_dict”范式） |
| R3 | `request_json` 无删除路径，session 删除后仍保留结构化引用与正文 | `sqlite.py:2169-2181,2529-2535`；`service.py:400-423` | 隐私留存/删号不彻底 | P0 明确保留 vs 级联删除；补测试 |
| R4 | Journal 新列/新表需 v19 迁移；Transcript 结构化 user 输入需 v13 | `schema.py:3,227`；`migrations.py:36-45`；`sqlite_transcript.py:40,144-370` | 旧库升级失败或旧行不可读 | 现有迁移测试模式：`test_batch202_session_admission.py:579`、`test_chat_retry_attempts.py:410` |
| R5 | Transcript 幂等等值比较含全部字段 | `sqlite_transcript.py:644-690,714-725` | 新增字段后旧 entry 重放被判 `TranscriptConflict` | 定义“缺省等价”并加回放测试 |
| R6 | 历史版本只看 `(entry_id, role, content_digest)` | `transcript.py:1092`；`context_projection.py:309`；`engine.py:4844-4854` | 引用变更不使 summary/source_version/outbox invalidation 更新 → 模型看到过期引用 | 三处公式同步改；`test_core_v3_compaction_*`/`test_core_v2_session_expand.py:245` |
| R7 | retry 只比较正文 | `service.py:2425` | 结构化输入变更可绕过校验 | 升级为规范输入比较；`test_chat_retry_attempts.py:295` |
| R8 | 模型/上下文纯字符串，无 image/content-block 能力 | `contracts/context.py:236`；`chat_completions.py:521-620`；`models.py:297-301` | 无法把图片/引用块发给模型；若强行走文本，预算与压缩会失真 | P3 需先冻结“引用只作为文本提示”还是“真正 media content”；若后者改 4 层契约 |
| R9 | `session.conversation.expand` 严格键校验与 `source_version` 输出 | `conversation_search.py:174-231,254`；`agent_http_api.py` 工具链 | 增参数破坏既有工具契约与测试 | 保持 1.0.0 或升版本；`test_core_v2_session_expand.py` |
| R10 | 在途未提交改动覆盖全部核心文件 | `git status --porcelain`：engine +1752、service +192、agent_http_api +271、sqlite +56、schema +17、migrations +16、builder +72、execution.py +61；`transcript.py/sqlite_transcript.py/history_reader.py/context_projection.py/runtime/admission.py/chat_completions.py` 干净 | 计划行号/行为基线漂移；测试基线不可当干净 HEAD | P0 文档记录 worktree + `git diff` 摘要，冻结契约以当前文件为准；实现前 rebase 协调 |
| R11 | `request.input.text` 被 Runtime 独占消费，恢复依赖 `request_for_run` | `engine.py:641,2013-2039`；`service.py:811` | 引用解析若发生在 runtime 之外，恢复路径会丢引用语义 | P3 reference_resolution 必须在 service 层前置并把结果持久化 |

## 9. 计划假设与代码不符（必须回写计划）

| # | 计划表述 | 代码事实 |
|---|---|---|
| M1 | `resolved_turn_id` 是 Transcript entry 字段 | 不是；property `transcript.py:60`，API 层映射 `agent_http_api.py:802` |
| M2 | `sessions/run_admission.py` 是准入/指纹模块 | 是 Host 容量控制 `RunAdmissionController`（`:74`）；指纹/幂等在 `harness_core/runtime/admission.py` |
| M3 | P2 修改 `state/inmemory.py` 实现 admission | `state/inmemory.py` 无 admission 代码；内存准入类在 `harness_core/runtime/admission.py:55`，SQLite 版在 `adapters/state/sqlite.py:2052` |
| M4 | 存在 regeneration 流程，“从已授权持久化 source turn 读取原始 UserInput” | 无 `regeneration` 方法/端点；只有 `retry_of_run_id`（`service.py:2387`）与 `recover_run`（`:811`）读 `request_for_run`；无“source turn”读取 API |
| M5 | P6/P7 已有附件/upload 设施可接入 | 不存在（§6）；仅 ToolResult artifact 与前端文本拼接 |
| M6 | 压缩操作 C1–C5 | 代码中无 C1–C5 标识；实际为 `extractive-v1`/`llm-summary-v1`（`contracts/compaction.py:58`）与 `context.compaction.*` 事件 |
| M7 | 计划内 file 行数（如 engine.py 9847 行） | 为去空行计数；全文行数更大（engine 10230、sqlite.py 2813、transcript.py 1099、sqlite_transcript.py 1291、builder.py 927、service.py 3164、chat_completions.py 1117、agent_http_api.py 1345、history_reader.py 179、context_projection.py 397）。行号锚点需重新 grep |
| M8 | `provider+entity_type+external_id` 是某 DTO 定义 | 是 `ExternalRefView`（`catalog.py:116-121`），但媒体读取 ACL 未逐行核实，P3 需补 |
| M9 | 计划称 `input` 严格 `== {"text"}` | 正确（`agent_http_api.py:855-856`），本项成立 |

## 10. 未决问题 / 后续审计动作

- Q1：`request_json` 留存策略（随 session 删除级联？加密？P0 必须裁决）。
- Q2：结构化引用应存入 `content` 文本还是新 Transcript 列？前者零迁移但污染正文与历史版本；后者需 Transcript v13 + DTO 扩展。
- Q3：媒体引用是否需要 Runtime 侧可见性/ACL（跨用户、撤销、`is_private`），当前 media ACL 只在 internal token/ServiceRequestContext；未逐行核实 CatalogService 的资源级校验。
- Q4：是否需要 provider vision 能力路径；若不需要，P3 应把 references 限定为“可信文本提示”，避免触碰模型层契约。
- Q5：`session_history_version`（全量消息 JSON）与 `_entries_version`（entry 三元组）两套版本必须同时演化，P3 需在一个 ADR/契约变更里说明。
