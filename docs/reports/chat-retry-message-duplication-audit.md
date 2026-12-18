# Chat 重试消息重复与 Run 输出混叠专项审计

- 审计对象：OtakuNeko Agent Chat（`frontend/src/components/chat/*`、`backend/src/otakuneko_backend/agent_http_api.py`、`backend/src/harness_application/sessions/*`、`backend/src/harness_core/*`）
- 触发场景：发送「深度点评一下 fx 久留美战士」→ Run #1 失败 → 点击「重新尝试」一次
- 审计方式：只读代码审计（未修改任何业务代码、未提交 commit、未运行改变 Git 状态的命令）
- 审计结论等级：**代码级证据完整**；浏览器实测未执行（见 §9），结论均可由源码路径与现有单测行为交叉验证

---

## 0. 一句话结论

这是一次**前后端契约错配**（裁决：both / contract mismatch）：

1. **同一条 User Message 渲染两次是后端数据级重复。** 重试被实现为「用新的 `client_request_id` 创建一个全新的 Run」（`frontend/src/components/chat/index.tsx:1420-1434`），而 `accept_run` 对**每一个** Run 都无条件在 accept 阶段写入 `{run_id}:user` transcript entry（`backend/src/harness_application/sessions/service.py:500-509`）。transcript 表没有逻辑消息/轮次/attempt 概念，也没有按文本或 `client_request_id` 的折叠规则，随后前端把整份 transcript 原样投影（`frontend/src/components/chat/index.tsx:77-85`、`:579-589`）。
2. **两条独立 Assistant 消息与两份活动摘要（34 项 / 22 项）是纯前端投影级重复。** 失败 Run 不会产生 assistant transcript entry（`backend/src/harness_core/runtime/engine.py:7773-7912`、`backend/src/harness_application/sessions/service.py:2097-2103`），气泡是前端按 run_id 合成的（`ensureTerminalAssistant`、`mergeRunActivities`、`applyActivityEventToMessages`）。`restoreSession` 还会为最多 20 个历史 Run 逐个 `replayRunActivities`，且按「最新 Run → 更早 Run」的顺序 append（`index.tsx:881-882`、`:903-919`），恰好形成「两个失败气泡各带一份活动摘要、旧 attempt 在下方」的观测结果。
3. **不存在「Run A 的 token delta 写进 Run B 文本缓冲区」。** 前端事件处理按 `run_id` 过滤（`frontend/src/services/agent/client.ts:521`），delta 追加、活动合并、终态写入全部按 runId 定位。真实的「输出叠加」来自三处：后端 retried Run 的上下文里同一句 user 文本出现两次（`backend/src/harness_application/sessions/history_reader.py:82-92`）；`loadTranscript` 在非恢复路径没有 run 守卫，可用旧快照整体覆盖当前视图；`replayRunActivities` 没有 generation/run 守卫且不可中止，旧 Run 的 durable 事件可在任意时刻创建/改写气泡。

---

## 1. 现象与观测路径的对应关系

复现后 UI 可能处于两种投影状态，理解它们是把观测数字（34/22）对上的关键：

### 1.1 未刷新（live）

1. Run #1 accept → 本地 `messages = [user-#1, assistant-#1]`（乐观草稿，`appendDraft` 使用 `user-${clientRequestId}` / `assistant-${clientRequestId}`，`index.tsx:1315-1319`、`:244-266`），成功后 id 改为 `` `${role}-${run_id}` ``（`:1332-1342`）。
2. Run #1 失败：终态 `watchRun` 先 `await loadTranscript`（`:713`），用服务端 transcript（只有 `{R1}:user`）**整表替换**本地 messages，再合并活动 + `ensureTerminalAssistant` 追加 `assistant-R1`（`:715-738`）。此刻 UI：1 条 user、1 条失败 assistant。
3. 点击「重新尝试」：`handleRetry` 以新 `client_request_id` 调 `acceptRun`（`:1420-1434`），本地按**下标**删掉「最后一条 assistant」，追加 `assistant-R2`（`:1437-1457`）。UI 仍只有 1 条 user（**这一步本地没有新增 user 草稿**）。
4. Run #2 失败：终态 `loadTranscript` 再次整表替换，transcript 现在是 `[{R1}:user, {R2}:user]` → **同一文本两条 user 气泡**；随后合并 Run #2 活动生成 `assistant-R2`。UI：2 条 user + 1 条当前 attempt 的失败 assistant。

### 1.2 刷新 / 切换会话 / 重连后（restore）

`restoreSession`（`index.tsx:820-928`，调用点 `:1009` initialize、`:1093` create、`:1121` switch、`:1186` delete）流程：

1. 清空 messages / activeRun / runActivities（`:830-844`）；
2. `loadTranscript(..., restoreGeneration)` 整表替换为 `[{R1}:user, {R2}:user]`；
3. `lastEntry = entries.at(-1)` = `{R2}:user`，`getRunStatus(R2)` → failed；`ensureTerminalAssistant` 追加 `assistant-R2`（`:852-880`）；
4. `isTerminal` → `void replayRunActivities(R2)`（不 await，`:881-882`）→ 22 项活动落到 `assistant-R2`；
5. 再收集最多 20 个更早 runId（倒序遍历，`seen` 去重，`:903-919`），**串行** `replayRunActivities(R1)` → `applyActivityEventToMessages` 找不到 runId=R1 的 assistant，于是**新建** `assistant-R1` 并挂上 34 项活动（`:309-335`、`:783-785`）。

最终数组顺序：

```text
[ {R1}:user, {R2}:user, assistant-R2(22 项), assistant-R1(34 项) ]
```

即：**两条 User、两条独立 Assistant、两份活动摘要，且旧 attempt 气泡排在新 attempt 之后**。34/22 同时可见这一事实本身就是「restore → 逐 Run replay」的指纹：live 路径只保留当前 Run 的活动，旧 Run 的活动桶在 Run 终态时已被删除（`:715-716`）。

### 1.3 由 1.2 派生的两个可观察缺陷

- **重试按钮挂到了错误的 attempt 上**：`MessageList.tsx:58-62` 取 `lastAssistantId = [...messages].reverse().find(...)`，在 1.2 的顺序里是 `assistant-R1`（更早的 attempt），而 `retryActive` 用的是 `activeRun`（R2）；`messageRun` 仅对 `activeRun.runId === message.runId` 生效（`:80-83`），所以 `assistant-R1` 走 `message.activityTerminalStatus` 兜底（`:143-145`）显示失败并显示重试按钮。
- **再次重试会删错气泡**：`handleRetry` 用 `reduce` 找「最后一条 assistant 的下标」再过滤（`:1437-1457`）。1.2 状态下最后一条是 `assistant-R1`，于是删掉旧 attempt、保留仍然失败的 `assistant-R2`，再 append `assistant-R3` → 屏幕上同时出现两个失败气泡（R2 + R3），且 R2 的活动摘要与 R3 并存。

---

## 2. P0：重试入口与真实调用链

全部「重试」入口只有一处业务逻辑：

| 入口 | 位置 | 说明 |
| --- | --- | --- |
| 按钮文案「重新尝试」/「正在重新尝试…」 | `frontend/src/components/chat/FinalAnswerBlock.tsx:82-100` | `onRetry && terminalStatus === "failed" && !isStreaming` 时渲染 |
| 按钮挂载 | `frontend/src/components/chat/MessageList.tsx:147-151` | 仅 `retryActive && message.id === lastAssistantId` 的那条 assistant |
| `retryActive` 判定 | `frontend/src/components/chat/MessageList.tsx:61-62` | `Boolean(onRetry) && activeRun?.terminalStatus === "failed"` |
| props 装配 | `frontend/src/components/chat/index.tsx:1930-1936` | `onRetry={() => void handleRetry()}` / `retryPending={retrying}` |
| 业务实现 | `frontend/src/components/chat/index.tsx:1400-1476` `handleRetry` | 见下 |

### 2.1 handleRetry 调用链（逐行）

```text
MessageList「重新尝试」onClick
  → MessageList.tsx:147-151  onRetry
  → index.tsx:1934          () => void handleRetry()
  → index.tsx:1400          handleRetry()
      1401-1403  failedRun = activeRunRef.current；要求 status === "failed"；
                 守卫 loading / working / workingTokenRef !== null
      1404-1408  originalText = messages 中最后一条 role === "user" 的 content.trim()
      1410-1414  resolveModelCommandTarget()（本地模型配置）
      1415-1418  identity + operationForSession(failedRun.sessionId) 校验
      1420       clientRequestId = newId()        ← 全新幂等键
      1421-1423  acquireWorkingToken(); setRetrying(true)
      1425-1434  agentClient.acceptRun(sessionId, originalText, clientRequestId, {...})
      1437-1457  setMessages：按 reduce 找「最后一条 assistant」下标并删除，
                 append { id: `assistant-${accepted.run_id}`, runId: accepted.run_id }
      1458       updateActiveRun(accepted)
      1461-1466  await watchRun(sessionId, accepted.run_id, accepted.last_durable_sequence, identity)
      1468       refreshTitleWhenReady(...)
      1469-1475  catch 仅 setErrorMessage；finally releaseWorkingToken + setRetrying(false)
  → services/agent/client.ts:332-353 acceptRun()
       POST /agent/sessions/{id}/runs
       headers.idempotencyKey = clientRequestId
       body = { schema_version:"1.0", client_request_id, input:{text}, model, ...(reasoning) }
  → backend/src/otakuneko_backend/agent_http_api.py:563-608 accept_run()
       577-579  要求 idempotency-key header 存在且 === body.client_request_id，否则 400 invalid_request
       587-593  RunRequest(session_id, input=UserInput(text), agent_profile_ref, client_request_id=key, reasoning)
       595      service.accept_run(actor, run_request) → 202 + status body
  → backend/src/harness_application/sessions/service.py:376-386 accept_run → _run(388-554, accept_only=True)
       401      candidate_run_id = _id_factory("run")      ← 与文本无关的随机 run_id
       449-462  admission.reserve / 幂等重放（同 client_request_id 才复用 Run）
       480-491  freeze history：_history_snapshot(..., exclude_run_id=run_id) + freeze_history(...)
       500-509  transcript.append_committed(entry_id=f"{run_id}:user", role=USER, content=request.input.text)
       510      mark_user_recorded(run_id)
       518      asyncio.create_task(_execute(...))
  → backend/.../service.py:2077-2118 _execute()
       2097-2103 仅当 outcome.final_answer 非空才 _commit_assistant_turn(entry_id=f"{run_id}:assistant")
```

### 2.2 六个必答问题的直接答案

1. **重试是否复用普通发送逻辑？** 不复用 `handleSend`（`index.tsx:1263-1392`），而是另写了一套简化版：不插入 user 草稿、不处理 4xx 回滚、未知结果恢复、会话创建等分支。它复用的只有 `acceptRun` 这一层。
2. **是否再次创建 User Message？** 前端**不创建**本地 user 消息（`:1437-1457` 只删/加 assistant）；但后端 `accept_run` **必然创建**一条新的 `{new_run_id}:user` transcript entry（`service.py:500-509`），因此「User Message 存在两条」是数据事实，不是渲染幻觉。
3. **是否错误追加新的 Assistant Message？** 前端会追加一条空正文的 assistant 草稿（`assistant-${accepted.run_id}`），这是 attempt 视图的载体；问题不在这条草稿本身，而在失败 Run 没有 assistant entry，导致每个失败 attempt 都被投影成独立气泡（§4.3）。
4. **重试传入了哪些 ID？** `session_id`（沿用）、新的 `client_request_id`（新 `newId()`，同时作为幂等键与 body 字段）、以及随后由服务端分配的 `run_id`。**没有任何 `message_id` / `retry_of` / `attempt` 字段**；`failedRun.run_id` 只用于本地判断，没有传给后端。
5. **是否存在重复提交 / 重复监听 / 竞态？** 见 §4.4。双击由 `workingTokenRef` 同步拦截（`:1421` 与 `handleSend` 共用 `acquireWorkingToken`，`index.tsx:524-535`），不会重复 POST；但 `handleRetry` **不 abort 在途 watch、不递增 `watchGenerationRef`**，且它调用的 `loadTranscript` 没有 run 守卫，因此存在旧快照覆盖新 attempt 视图的窗口。
6. **重试是新 Turn 还是原 Run 的新 Attempt？** 当前是**新 Turn（新 Run）**：新 `client_request_id` → 新 `run_id` → 新 user entry → 新版 transcript 状态机。后端没有「针对原 Run 创建新 Attempt」的入口（§3）。

---

## 3. P1：消息持久化与身份模型

### 3.1 实体与真实关联字段

| 实体 | 存储/类型 | 关键字段 | 与其它实体的真实关联 |
| --- | --- | --- | --- |
| Session | 会话 ACL + 所有者 | `session_id`、`owner_ref`、`tenant_id` | Run 通过 `run_owners.session_id` 归属 |
| Run | `backend/src/harness_adapters/state/schema.py:6-11` `runs(run_id PK, state_version, status, state_json)` | `run_id`、`status`、`state_version`、`last_durable_sequence`（在 RunState） | 与 transcript entry 仅通过 `run_id` 相关联 |
| Run 准入 | `schema.py:53-61` `run_admissions(tenant_id, principal_id, session_id, request_id, request_digest, run_id, request_json)` | `request_id` = `client_request_id`；`request_json` = 完整 `RunRequest.to_dict()`（V14） | 幂等键 `(tenant, principal, session, client_request_id)` |
| 会话槽位 | `schema.py:62-68` `session_slots(... active_run_id)` | 每个 session 只有一个 active run | 非终态 Run 存在时 accept 会 `SessionBusy` → 409 |
| 准入阶段 | `schema.py:103-117` `session_admissions_v2(run_id PK, phase, history_version, history_refs_json, failure_code)` | `reserved / user_recorded / run_created / admission_failed` | 用于崩溃后修复（`_repair_session_state`） |
| Transcript entry | `backend/src/harness_application/sessions/sqlite_transcript.py:83-95` `PRIMARY KEY(session_id, entry_id)`、`UNIQUE(session_id, position)` | `entry_id`、`run_id`、`role`、`content`、`schema_version` | **只有 `run_id`，没有 message_id / turn_id / attempt_no / retry_of / client_request_id** |
| Journal event | `schema.py:12-19` `runtime_events(run_id, sequence, event_id, event_json)` | `(run_id, sequence)` 主键；`UNIQUE(run_id, event_id)` | **天然按 Run 作用域**；sequence 每 Run 从 1 开始（`engine.py:8068-8074` `_stamp`） |
| 崩溃恢复 Attempt | `schema.py:207-225` `recovery_attempts(run_id PK, attempts, max_attempts, ...)` | 崩溃恢复计数 | **与聊天「重新尝试」无关**（`supervision.py` 使用） |
| 子 Run | `backend/src/harness_core/contracts/execution.py:384-408` `parent_run_id` | 仅 `run_kind == "child"` 且 `child_depth >= 1` | delegation/子代理语义，**不是聊天 attempt** |

### 3.2 一次重试后的真实数据

| 位置 | 重试前 | 重试后（Run #2 失败） |
| --- | --- | --- |
| `runs` | R1(failed) | R1(failed)、R2(failed)，两行互不引用 |
| `run_admissions` | R1 行 | + R2 行；`request_json` 含完整 RunRequest，但**没有 retry_of / parent** 字段 |
| `transcript` | `{R1}:user` | `{R1}:user, {R2}:user`（position 递增，`sqlite_transcript.py:524-530`；snapshot `ORDER BY position`，`:761-782`） |
| assistant entry | 无（R1 失败无 final） | 无（R2 失败无 final） |
| journal | R1 的 sequence 1..N 事件 | R2 独立的 sequence 1..M 事件；两套均可单独 replay |
| 活动/步骤 | R1 的 steps | R2 的 steps；`list_events(run_id)` 按 run 取 |

### 3.3 是否存在稳定的逻辑消息身份？

**不存在。** 现状的身份链是：

```text
一条用户输入 ≡ 一个 Run ≡ 一条 {run_id}:user entry ≡ 一个 journal 序列
```

- `entry_id` 前缀是 `run_id`（`service.py:500-509`、`:2000`），因此两次重试必然两条 entry；`sqlite_transcript.py:501-548` 的冲突检测只按 `entry_id` 去重，**不会**按文本或 `client_request_id` 合并。
- transcript API（`agent_http_api.py:520-561`）把会话内所有 user/assistant entry 无条件返回，仅对 user 行补 `client_request_id`（`service.py:1519-1543`）。`client_request_id` 是 Run 级幂等键，不是消息身份，且前端 `transcriptMessages`（`index.tsx:77-85`）**丢弃了它**。
- 因此刷新后前端没有任何字段可把「两条 user entry」判定为同一逻辑消息；同样无法把「多个失败 Run」判定为同一回复的多次 attempt。

### 3.4 当前模型能否天然支持「一次消息对应多个 Run」？

**不能。** 需要新增的恰恰是一个逻辑轮次/attempt 关系；现有字段、表、API 均无此语义。后端唯一可复用的扩展点：

- `RunRequest`（`backend/src/harness_core/contracts/execution.py:272-331`）是 accept 请求的权威结构，且其 `to_dict()` **已被完整持久化**到 `run_admissions.request_json`（`backend/src/harness_adapters/state/sqlite.py:1537-1549`，读取入口 `request_for_run` `sqlite.py:1774-1780`）。这意味着给 `RunRequest` 增加一个可选字段无需 SQLite 迁移。
- `service.list_runs`（`service.py:1437-1474`）已经能按持有者列出全部 Run 及其状态/steps，只是**没有暴露 HTTP 端点**。
- 综上：最小语义补丁 = 「accept 请求上增加 `retry_of_run_id` + 重试不再写 user entry + transcript 保持一处 user + 暴露 Run 列表用于 attempt 审计」。Journal、Run 状态机、sequence、replay 全部不动。

---

## 4. P2：前端消息投影

ChatPage 使用本地 `useState<Message[]>`（`index.tsx:427`），`frontend/src/stores/useChatStore.ts` 只贡献 `Message` 类型（`:20` 仅 `import type`），其 zustand 逻辑是历史遗留、非当前投影来源。消息类型字段见 `useChatStore.ts:22-33`（`id/role/content/createdAt/runId?/extra?/toolCalls?/activities?/activityTerminalStatus?`）。

### 4.1 messages 的全部写入源

| 来源 | 位置 | 分配的 id / runId | 守卫 |
| --- | --- | --- | --- |
| `appendDraft`（发送乐观插入） | `index.tsx:1315-1319`；定义 `:244-266` | `user-${runId}` / `assistant-${runId}`，runId 暂为 `clientRequestId`；成功后改名为 `user-${run_id}` / `assistant-${run_id}`（`:1332-1342`） | `isCurrentOperation` |
| `loadTranscript` → `transcriptMessages` | `index.tsx:550-593`；投影 `:77-85` | 服务端 `entry_id` / `entry.run_id`，**整表替换** | identity + session；`restoreGeneration` 传入时额外 epoch 校验；**不校验 run** |
| `restoreSession` 清空 + 加载 | `index.tsx:830-849` | 服务端 id | restoreGeneration |
| `watchRun` delta | `index.tsx:651-668`；`appendDelta` `:278-304` | `assistant-${runId}` 或同 runId 的 transcript 气泡；无则新建 | `isCurrentWatch`（generation + abort + isCurrentOperation） |
| `watchRun` 终态 | `:708-738` | `mergeRunActivities` 可能新建 `assistant-${runId}`（`:337-367`）；`ensureTerminalAssistant`（`:121-145`） | 均绑定当前 generation/activeRun |
| `replayRunActivities` | `:761-818` | `applyActivityEventToMessages` 可能为历史 run 新建 `assistant-${runId}` | **仅 identity + session**（`:767-768`） |
| `recoverUnknownRun` | `:1210-1261` | transcript 投影 + `ensureTerminalAssistant` | 按 `client_request_id` 精确匹配 1 条 user entry（`:1227`） |
| `refreshRunAfterConflict` | `:1478-1507` | `await loadTranscript(sessionId, identity)`（`:1491`，无 restoreGeneration） | identity + session |
| `handleRetry` | `:1437-1457` | 删除「最后一条 assistant」，append `assistant-${accepted.run_id}` | isCurrentOperation |

### 4.2 重复 User Message 的机制（数据级 → 投影级）

1. 后端每个 Run 准入即无条件写 user entry：`service.py:500-509`（`entry_id=f"{run_id}:user"`，不区分首轮/重试）。
2. 重试使用新 `client_request_id`（`index.tsx:1420-1434`），服务端因此产生第二个 Run 与第二条 user entry；`sqlite_transcript.py` 只按 `position` 排序，不按文本去重。
3. 前端 `transcriptMessages` 每个 entry 一条 Message（`index.tsx:77-85`），`loadTranscript` 命中即整表替换（`:579-589`）。
4. 触发时机（四条都可独立触发）：Run #2 终态 `watchRun` 的 `loadTranscript`（`:713`）、刷新/切会话 `restoreSession`（`:845`）、提交冲突 `refreshRunAfterConflict`（`:1491`）、5xx 未知结果 `recoverUnknownRun`（`:1238`）。
5. 关键：**点击重试的瞬间不会新增 user 气泡**（`:1437-1457` 不动 user），但 Run #2 一结束（失败也一样）就整表替换 → 立刻出现两条 user 气泡，无需刷新；刷新后仍然存在，因为服务端数据就是这样。

### 4.3 两条 Assistant 消息 + 两份活动摘要的机制（投影级）

失败 Run 的 transcript **零 assistant entry**（证据链）：

- `engine.py:7773-7912` `_finish`：FAILED 分支不传 `final`；即使 SUCCEEDED 但答案空白也改判 FAILED 且 `final=None`（`:7789-7792`）。
- 落库 `run_results` 使用 `INSERT OR IGNORE`（`sqlite.py:663-672`），失败 Run 的 `final_answer` 为 NULL 且之后不能覆盖。
- `service.py:2097-2103`（及 `_restore_outcome`/`_repair_assistant_entries` `:1967-1985`）只在 `final_answer` 非空时提交 `{run_id}:assistant`。

因此每个失败 attempt 的 assistant 气泡都是前端合成，三条通路：

1. `ensureTerminalAssistant`（`index.tsx:121-145`）：终态 failed/cancelled/timed_out 且无同 runId assistant 时追加 `{id: `assistant-${run.run_id}`, content: "", activityTerminalStatus}`。
2. `mergeRunActivities`（`:337-367`）/ `applyActivityEventToMessages`（`:309-335`）：attach 不到就新建空正文气泡。
3. `replayRunActivities`（`:761-818`）：restore 时对每个历史 run 重放 durable 事件，`applyActivityEventToMessages` 为没有气泡的旧 run 新建 `assistant-${runId}`。

`restoreSession` 的 append 顺序（`:881-882` 先 replay 最新 Run 且不 await，`:903-919` 再串行 replay 更早 Run）导致旧 attempt 气泡排在最新 attempt 之后，正是观测到的「两个失败气泡 + 34/22 两份摘要」。

### 4.4 守卫缺口与竞态（真实缺陷）

1. **`loadTranscript` 非恢复路径没有 Run 守卫**（`index.tsx:550-593`）：`restoreGeneration === undefined` 时（`watchRun:713`、`refreshRunAfterConflict:1491`、`recoverUnknownRun:1238`）只校验 identity/session，只要响应回来就整表替换。如果旧 watch / 冲突刷新的 transcript 在 Run #2 流式期间返回，会**丢掉已流出的部分文本**；随后 `appendDelta` 命中同名 transcript 气泡继续写，表现为文本跳变或前缀叠加。
2. **`replayRunActivities` 没有 generation/run 守卫，也不注册可中止 controller**（`:761-818`）：直接 `agentClient.watchRun(..., afterSequence: 0, ...)`，`watchControllerRef` 只由 `watchRun` 管理；`setMessages` 只在 `isCurrentReplay()`（identity + session）下执行。旧 Run 的 durable 事件可以在任何时刻创建/改写气泡，包括在新 loadTranscript 之后把已移除的旧气泡以「只剩活动、没有文本」的形态复活。
3. **`handleRetry` 不 abort 在途 watch、不 bump generation**（`:1400-1421`）：仅用 state `loading/working` 做门禁；旧 watch 的 `loadTranscript` 若在 retry accept 之后返回，无守卫整表替换覆盖新 attempt 视图。
4. **`handleRetry` 按下标删除 assistant**（`:1437-1457`）：在 restore 后的消息顺序里删的是最旧 attempt 而不是失败的那条，产生「两个失败气泡并存」。
5. **`skipAnswerChars` 只按字符数截断**（`:603`、`:651-668`、`:887-901`）：不校验重放缓冲与 transcript 前缀内容；一旦缓冲区与已持久化文本不一致（进程重启后 `list_progress` 丢失、空答案、重放追加）会重复或吞字。当前仅非终态恢复路径使用。

### 4.5 React key 与组件身份

- `MessageList.tsx:107-108` 使用 `key={message.id}`；activity 使用 `key={item.id}`（`:182`），`ActivityTimeline.tsx:186` 同理，**没有数组索引 key**。
- 两套 id 族永不相等：transcript `{run_id}:user` / `{run_id}:assistant` 与合成 `user-${runId}` / `assistant-${runId}`。因此**不存在 key 冲突或 React 身份错乱**；重复 user 气泡 id 不同（`R1:user` vs `R2:user`），React 会如实渲染两条——重复是语义级，不是 key 级。
- 真正的身份问题在「id 漂移 + 位置假设」：run 内气泡在 `loadTranscript` 后 id 从 `assistant-runX` 变为 `runX:assistant`，React 视为新元素（卸载重建，活动展开态/滚动锚丢失）；`latestMessageId`/`lastAssistantId` 的位置假设（`MessageList.tsx:56-62`）在 restore 后把重试按钮和流式态挂到错误的气泡上。

### 4.6 是否存在不同 Run 的 delta 混写？

**不存在。** 证据：

- `frontend/src/services/agent/client.ts:521`：`if (!event || event.run_id !== runId) continue;`（传输层按 run_id 过滤）。
- SSE URL 本身就带 run_id（`client.ts:481`），后端按 `list_events(run_id)` 取事件（`service.py:1476-1492`）。
- 前端所有文本/活动写入函数都按 runId 定位（`appendDelta:278-304`、`applyActivityEventToMessages:309-335`、`mergeRunActivities:337-367`、`applyActivityTerminalStatus:369-389`）。
- 事件去重键：持久事件要求 `frame.id === String(event.sequence)` 且 `sequence > lastSequence`，出现 gap 就断开重放（`client.ts:534-544`）；ephemeral 事件要求 `frame.id === null` 且按 `event_id` 去重（`:523-532`，上限 4096）。

「输出叠加」的真实来源是：后端 retried Run 的**模型上下文**重复（§3.2、`history_reader.py:82-92`），以及 §4.4 的旧快照/旧 replay 覆盖当前视图。二者都不是「delta 串台」。

---

## 5. P3：Run 隔离与流式事件

### 5.1 一次重试的完整生命周期（现状）

```text
Attempt #1
  POST /runs (client_request_id=k1)
    → run_id=R1；transcript += {R1}:user；admission reserved→user_recorded
    → Run 执行 → 终态 failed（无 final_answer，无 assistant entry）
  GET /runs/R1/events?after=0
    → 持久事件 sequence 1..N（SSE id = sequence）
    → ephemeral delta（无 SSE id，进程内 deque）
    → 终态：last_sequence >= state.last_durable_sequence 时关闭
  watchRun 终态 → loadTranscript 整表替换 → merge activities → ensureTerminalAssistant(R1)

用户点击「重新尝试」
  POST /runs (client_request_id=k2≠k1)
    → run_id=R2；transcript += {R2}:user（第二条 user entry）
    → 历史快照：冻结除 R2 外所有 terminal Run 的 entries（含 R1 的 user entry！）
  GET /runs/R2/events?after=0
    → 独立 journal 序列，与 R1 无共享状态
  watchRun 终态 → loadTranscript（两条 user）→ 合成 assistant-R2
刷新/恢复 → restoreSession → 逐历史 run replayRunActivities → 合成 assistant-R1
```

### 5.2 传输层已经做对的部分（不需要改）

| 检查项 | 现状 | 证据 |
| --- | --- | --- |
| 旧 Run 订阅是否终止 | 新 `watchRun` 先 abort 旧 controller 并递增 generation；旧回调因 `isCurrentWatch()` 丢弃 | `index.tsx:595-756`（`watchControllerRef`、`watchGenerationRef`） |
| 新 Run 独立输出缓冲区 | 每个 run 一个 `assistant-${runId}` 消息 + `runActivitiesRef` 按 runId 分桶 | `index.tsx:244-304`、`:391-398` |
| 迟到事件是否污染新 Run | 事件 URL 按 run 隔离，客户端再按 `event.run_id !== runId` 丢弃；`isCurrentOperation` 校验 activeRun | `client.ts:481`、`:521`；`index.tsx:608-619` |
| 事件归属是否依赖可信 run_id | 是。后端 `list_events(run_id)` 就是 Run 作用域；前端双重过滤 | `service.py:1476-1492`；`client.ts:521` |
| reconnect / replay 是否重复消费 | `?after=lastSequence` 是**排他**游标；持久事件要求 SSE id 与 sequence 对应；gap 触发断流重放 | `agent_http_api.py:300-353`（`:322-323`）；`client.ts:534-544` |
| `last_durable_sequence` 是否按 Run 作用域 | 是。`RunState.last_durable_sequence` = 该 Run 最后 durable 事件 sequence；journal commit 强制校验 | `backend/src/harness_core/state/commit.py:97-112`；`schema.py:12-19` |
| 状态更新幂等性 | accept 按 `client_request_id` 幂等（同 key 同 fingerprint 复用 Run；不同 fingerprint → 409）；`updateActiveRun` 按 runId 覆盖，旧 status 不会写进新 Run | `backend/src/harness_core/runtime/admission.py:87-99`；`sqlite.py:1441-1451`；`index.tsx:610-625` |

### 5.3 隔离性缺口

1. **视图层快照不隔离**：`loadTranscript` 与 `replayRunActivities` 的写入不校验 run/generation（§4.4），这是「隔离」在投影层被破坏的唯一位置。
2. **活动重放没有终止语义**：`replayRunActivities` 管理自己的 abort 链条（未注册），会话切换/新 Run 都不会取消它；`restoreSession` 的 earlier-run 循环也只在每次迭代前检查 `isCurrentRestore()`（`:916`）。
3. **历史上下文不隔离 attempt**：retried Run 的 frozen history 包含上一 attempt 的 user entry（`history_reader.py:82-92`），这是数据/契约层污染，直接影响模型输出。

### 5.4 数据重复 vs 投影重复（结论）

| 对象 | 类型 | 结论 |
| --- | --- | --- |
| 第二条 User Message | **数据重复** | 后端 accept 无条件写 `{run_id}:user`；transcript API 原样返回；前端忠实投影 |
| 两条失败 Assistant 气泡 | **投影重复** | 失败 Run 无 assistant entry；由 `ensureTerminalAssistant` / `mergeRunActivities` / `replayRunActivities` 按 run 合成 |
| 两份活动摘要（34/22） | **投影重复** | 每个 Run 的 journal/steps 独立且真实存在；restore 把每个 Run 各自投影成一个气泡 |
| 流式文本 | **非重复** | 传输层 run_id/sequence/event_id 三重隔离 |
| 模型输出「叠加」 | **数据/契约污染 + 视图覆盖** | retried Run 上下文重复 user 文本；旧 snapshot/replay 可覆盖当前气泡 |

---

## 6. 根因与证据汇总

| 症状 | 直接机制 | 层级 | 证据 |
| --- | --- | --- | --- |
| 同一 User Message 两次 | 新 `client_request_id` → 新 Run → 第二次 `{run_id}:user`；transcript 原样返回；前端整表投影 | **后端契约（数据）** | `index.tsx:1420-1434`；`service.py:500-509`；`agent_http_api.py:520-561`；`index.tsx:77-85`、`:579-589` |
| 失败与重试失败各一个 Assistant | 失败 Run 无 assistant entry；前端按 run 合成气泡；restore 逐 run replay | **前端投影（+ 后端缺 attempt 语义）** | `engine.py:7773-7912`；`service.py:2097-2103`；`index.tsx:121-145`、`:337-367`、`:761-818`、`:881-919` |
| 34 项 / 22 项两份活动 | 每 Run 独立 journal；restore 按 run 重建活动摘要 | **前端投影** | `schema.py:12-19`；`index.tsx:761-818`、`:903-919` |
| 旧 attempt 显示在新 attempt 下方、重试按钮错位 | `restoreSession` append 顺序 + `lastAssistantId` 位置假设 | **前端投影** | `index.tsx:881-919`；`MessageList.tsx:56-62`、`:80-83`、`:147-151` |
| 再点重试出现两个失败气泡 | `handleRetry` 按「最后一条 assistant」下标删除 | **前端** | `index.tsx:1437-1457` |
| 刷新/切换/重连后结果不稳定 | `loadTranscript` 无 run 守卫；`replayRunActivities` 无 generation/run 守卫 | **前端** | `index.tsx:550-593`、`:761-818`、`:1491` |
| 模型输出像「接着上次/合并」 | retried Run 的 history 含上一 attempt 的 user entry；同一文本在上下文出现两次 | **后端契约（数据）** | `history_reader.py:82-92`；`service.py:480-491` |
| 刷新后无法判断哪些 Run 属于同一回复 | 无逻辑消息身份、无 retry_of、无 attempt 关联；transcript 不暴露 | **双方契约** | `sqlite_transcript.py:83-95`；`schema.py:6-11`；`agent_http_api.py:520-561` |

**根因层级判定**：契约错配。前端把「重试」当作「替换一条回复」来投影，后端把「重试」当作「新的一次用户输入」来持久化；两侧都没有逻辑轮次/attempt 身份可以对齐。因此：

- 只在**前端**做文本去重或隐藏重复组件 = 掩盖数据重复，且刷新后（restore 从服务端读）无法还原 attempt 关系，不满足预期。
- 只在**后端**改数据而不让前端知道 attempt 结构 = 前端仍会把每个历史 Run 投影成气泡，34/22 问题依旧。
- 必须在契约层补齐「一条逻辑消息 → 多个 Run Attempt」，并在前端按该身份投影。

---

## 7. P4：最小修复方案（不直接改代码）

### 7.1 修复原则

1. **Journal-first 不变**：每个 Run 的事件、steps、终态继续完整保留在 journal；不删除任何历史 Run 数据。
2. **Retry 是「同一逻辑消息的新 Attempt」，不是新 Turn**：复用原 user entry，不产生第二条用户消息；重试 Run 自己仍有独立 run_id / journal / 事件流。
3. **transcript 仍是唯一投影真相**：前端不再凭空合成历史 attempt 气泡；所有 attempt 关系由服务端字段驱动。
4. **新增状态尽量少**：不引入客户端 attempt 状态机（刷新会丢），不使用文本去重/长度去重，不新增第二套消息模型。

### 7.2 唯一需要的契约新增

**在 Run 创建请求上增加可选字段 `retry_of_run_id: str | None`。**

- `backend/src/harness_core/contracts/execution.py:272-331` `RunRequest`：新增字段；`__post_init__` 校验非空字符串、且不等于自身 run_id（自身 ID 由服务端分配，此处只能校验格式）；`to_dict()` **仅在该字段非 None 时输出**（保持旧客户端字节兼容，写法与现有 `reasoning` 相同，`:303-305`）；`from_dict()` 的 `reject_unknown_fields` 白名单（`:310-321`）加入该键。
- `backend/src/otakuneko_backend/agent_http_api.py:563-608`：strict body keys 增加 `retry_of_run_id`（可选，字符串），传入 `RunRequest`。
- 持久化：无需迁移。`run_admissions.request_json` 已经保存 `RunRequest.to_dict()`（`sqlite.py:1537-1549`），`request_for_run` 可读回（`sqlite.py:1774-1780`）。
- 需要同步更新 `docs/CONTRACTS.md`（Execution 协议：Run 创建请求的可选重试语义、Attempt 与 Run 的关系、transcript 投影规则）。

> 备选（不推荐的次优）：把 `retry_of_run_id` 塞进现有 `run_options` 以避免改 Core 契约。缺陷：`run_options` 是自由 JSON，没有类型/校验，且被 `assert_no_authority_fields` 检查（`execution.py:290-292`），语义上不是「请求级关联」；后续审计与验证更容易出错。

### 7.3 后端改动（4 处）

**B1. `backend/src/harness_application/sessions/service.py:388-554` `_run`：实现 retry 语义**

当 `request.retry_of_run_id` 非空时：

1. **校验归属**：`owner = await self._admission.owner_for_run(retry_of)`；要求 `owner.require_session_id() == request.session_id`、owner/tenant 与当前 identity 一致（复用 `list_events` `:1476-1492` 的校验写法），否则按 404/`SessionAccessDenied` 处理，不泄露跨会话存在性。
2. **校验可重试**：`state = await self._journal.load_run(retry_of)` 必须存在且 `state.status in TERMINAL_RUN_STATUSES`（与产品一致：仅失败 Run 提供重试按钮，服务端放宽到终态以支持取消/超时重试；若产品只允许 failed，此处收紧为 `failed`）。
3. **解析逻辑轮次根**：沿 `retry_of_run_id` 链回溯到根 Run（每次读 `request_for_run`，最多 64 跳并做重复检测，防止脏数据成环）→ `root_run_id`。
4. **文本一致性校验**：取根 Run 的 user entry（`self._transcript.snapshot(session_id)` 中 `entry.run_id == root_run_id and entry.role is USER`）；要求 `entry.content == request.input.text`，否则 `ValueError("retry input does not match the original user message")`（HTTP 层映射 400）。**不允许通过 retry 入口注入新文本**，否则「同一条逻辑消息」不成立。
5. **不追加 user entry**：跳过 `service.py:500-509` 的 `append_committed(...)`；保留 `mark_user_recorded(run_id)`（保持 `_repair_session_state:1883-1884` 的阶段修复语义）。
6. **历史冻结排除整个逻辑轮次**：`_history_snapshot(identity, session_id, exclude_run_id=root_run_id)` + `freeze_history(...)`。因为 retry Run 不再拥有自己的 user entry，排除根 Run 即排除上一 attempt 的 user entry；模型上下文 = 更早轮次 + 本次 `request.input.text`（各出现一次）。若担心同一逻辑轮次内存在 `{run_id}:answer:*` 之类的 user-role entry（`service.py:2011-2053`），可把 `SessionHistoryReader.snapshot/read` 的 `exclude_run_id` 扩展为 `exclude_run_ids: tuple[str, ...]`，传入整条 attempt 链（调用点：`service.py:1894-1897`、`:1929-1934`、`:1962-1965`）。
7. 其余流程（创建 Run、admission phase、`_execute`、assistant 提交条件）保持不变。

**B2. `backend/src/harness_application/sessions/service.py:1519-1543` `get_client_request_id`：口径说明（避免引入 403）**

该方法目前对「没有 user entry 的 Run」抛 `SessionAccessDenied`。retry Run 没有自己的 user entry，因此：

- transcript 端点不会为它调用（它只遍历 user 行）；
- 新增的 runs 列表端点**不要**调用它，直接用 `request_for_run().client_request_id` 或 `admission.client_request_id_for_run`。

**B3. 新增只读端点：`GET /api/v2/agent/sessions/{session_id}/runs`（审计与 leaf 判定）**

- 复用已存在的 `service.list_runs`（`service.py:1437-1474`，当前无 HTTP 入口）。
- 响应每项：`run_id`、`status`（`state.status` 或 admission phase）、`last_durable_sequence`、`retry_of_run_id`（从 `request_for_run(run_id)` 读取）、`created` 顺序（`list_run_ids` 按 `run_admissions.rowid`，`sqlite.py:1800-1808`，天然插入序）。
- 用途：前端恢复会话时判定「最新 leaf attempt」；UI 展示历次 attempt 状态（审计）；测试断言 attempt 链。
- 鉴权沿用 `list_runs` 的 `_require_session` + `_require_delegated_read`。

**B4. 不需要改的地方（明确不改，避免过度设计）**

- Run 状态机、`engine.py`、journal/schema、sequence、`_event_stream`、`run_status`。
- `transcript` 响应结构（最小方案下无需新增字段：一条逻辑消息只剩一条 user entry；成功 attempt 的 assistant entry 带自己的 run_id）。
- `_repair_assistant_entries`、`_repair_session_state`（retry Run 的 phase 仍能推进）。

### 7.4 前端改动（5 处）

**F1. `frontend/src/services/agent/client.ts:332-353` `acceptRun`**

- 选项里增加 `retryOfRunId?: string`，写入 body（与 `reasoning` 同样仅在提供时发送）。
- 新增 `listRuns(sessionId, signal)` 调用 B3 端点，返回带 `retry_of_run_id` 的数组。

**F2. `frontend/src/components/chat/index.tsx:1400-1476` `handleRetry`**

- 进入时：`watchControllerRef.current?.abort()`、`watchGenerationRef.current += 1`（与 `restoreSession:839-841` 的写法一致），避免旧 watch 的收尾 `loadTranscript` 覆盖新 attempt。
- `acceptRun(..., { retryOfRunId: failedRun.run_id })`。
- 本地替换不再按「最后一条 assistant」下标：按 `message.runId === failedRun.run_id` 定位失败 attempt 气泡，原位替换为 `{ id: "assistant-" + accepted.run_id, runId: accepted.run_id, role: "assistant", content: "" }`；**不新增 user 消息**（服务端不会再产生第二条）。
- 失败/未知结果分支与 `handleSend` 对齐：4xx 时恢复失败 attempt 气泡（不要让它消失）；5xx 时走 `recoverUnknownRun` 的语义（按 client_request_id 认领），不要盲目重试。
- 若 `originalText` 与失败 attempt 对应的 user entry 不一致（理论上不应发生），放弃重试并提示刷新。

**F3. `frontend/src/components/chat/index.tsx:550-593` `loadTranscript`**

- 增加可选参数 `expectedRunId?: string`（或 `snapshotGuard: () => boolean`）：非 restore 调用方（`watchRun:713`、`refreshRunAfterConflict:1491`、`recoverUnknownRun:1238`）传入当前 activeRun.run_id；响应返回后若 `activeRunRef.current?.run_id !== expectedRunId` 或 generation 已变，则**放弃替换**。
- restore 路径保持 `restoreGeneration` 守卫，并额外校验 `activeSessionRef`。
- 这样可堵住「旧 transcript 覆盖新 attempt」的窗口（§4.4-1）。

**F4. `frontend/src/components/chat/index.tsx:820-928` `restoreSession`**

- 判定 leaf attempt 改用 F1 的 `listRuns`：取最后一项（插入序最新）作为当前 Run，`getRunStatus(leaf.run_id)`；**不再用 `entries.at(-1)?.run_id`**（重试运行中时最后一条 entry 是根 Run 的 user entry，run_id 不等于 leaf）。
- 活动恢复只针对 leaf Run：`replayRunActivities(leaf.run_id)`；更早 attempt 的 activity 不再 replay 成顶层气泡，改由 runs 端点数据渲染为「历次尝试」列表（可选 UI，见 7.6）。
- 若 leaf Run 非终态 → `watchRun(leaf.run_id, 0, identity, restoredAnswer.length)`；`restoredAnswer` 只取 leaf Run 的 assistant entry（若存在）。
- 顺序：先完成 leaf 的投影/活动，再渲染 attempt 历史，避免旧的 append 顺序问题。

**F5. `frontend/src/components/chat/index.tsx` 投影函数与 `MessageList.tsx` 定位**

- `ensureTerminalAssistant`（`:121-145`）/`mergeRunActivities`（`:337-367`）/`applyActivityEventToMessages`（`:309-335`）：只允许为**当前 leaf attempt**（`runId === activeRunRef.current?.run_id` 或在 restore 的 leaf 集合内）创建气泡；历史 attempt 的活动只允许附加到已有的「历次尝试」数据上，**不允许创建顶层 assistant 消息**。这样失败 Run 不再各自生成气泡。
- `replayRunActivities`（`:761-818`）：增加 `isCurrentRestore`/`isCurrentWatch` 级别的 run 守卫；把它的 watch 注册到独立的可 abort 集合（会话切换/新 Run 时统一 abort），避免旧 Run 事件在任意时刻写 messages。
- `MessageList.tsx:56-62`：`retryActive` 改为「存在 leaf 失败 Run」；`:147-151` 的重试按钮条件改为 `activeRun?.terminalStatus === "failed" && message.runId === activeRun.runId`；`:78-83` 的 `isStreaming` 改为 `loading && isAssistant && activeRun?.runId === message.runId`；`lastAssistantId`/`latestMessageId` 不再作为 attempt 判定依据。
- `Message` 类型（`frontend/src/stores/useChatStore.ts:22-33`）可选增加 `attempts?: Array<{ runId: string; status: string; retryOfRunId?: string | null }>`；仅在实现「历次尝试」UI 时需要（7.6 可选阶段）。

### 7.5 修复后的数据与投影语义（before → after）

| 场景 | 现状 | 修复后 |
| --- | --- | --- |
| accept 时的 transcript | 每个 Run 写 `{run_id}:user` | 首轮写 `{root}:user`；retry 复用，不再写 |
| retry 的模型上下文 | 含上一 attempt 的 user entry（重复文本） | 排除整个 attempt 链的根 Run entry；user 文本只出现一次 |
| 失败 attempt 的 assistant | 无 entry，前端合成气泡 | 仍无 entry；前端不建顶层气泡，仅在「历次尝试」中展示状态/活动 |
| 成功 attempt 的 assistant | `{run_id}:assistant` | 不变（leaf attempt 的 entry 就是唯一正文） |
| transcript 投影 | 两条 user + N 条合成 assistant | 一条 user + leaf attempt 一条 assistant（如有） |
| 刷新/恢复 | 逐历史 Run replay 生成气泡、顺序错乱 | 用 runs 端点确定 leaf；只投影 leaf；历史 attempt 只读列出 |
| 连续三次重试 | 三条 user entry + 三个合成气泡 | 一条 user；runs 中三条 attempt（失败链）；leaf 成功则一条正文 |
| 相同文本两次独立发送 | 两条 user（正确） | 两条 user（不变；因为第二次没有 retry_of_run_id） |
| Journal / 事件 / replay | 每 Run 独立 | 不变 |

### 7.6 刷新、恢复、重连与连续重试的处理

- **重试过程中刷新**：`initialize` → `restoreSession` → `listRuns` 得到 leaf（运行中的 retry Run）→ `getRunStatus` 非终态 → transcript 只有一条 user → `watchRun(leaf, 0, ..., restoredAnswer.length)`；UI 一条 user + 一条流式 assistant。旧失败 attempt 的状态从 runs 端点显示为「上次失败」。
- **重试过程中切换会话**：`restoreSession` 使用 `restoreGeneration` 丢弃旧结果；`replayRunActivities` 的 controller 随会话切换 abort；服务端 Run 继续执行，切回时按 leaf 恢复。
- **SSE 断线重连**：传输层本就以 `?after=lastSequence` 续传（`agent_http_api.py:322-323`、`client.ts:534-544`）；修复只需保证 `loadTranscript` 不覆盖当前 attempt，其余不变。
- **连续多次重试**：每次 `retry_of_run_id` 指向上一次 Run，链根稳定；transcript 始终一条 user；每次 attempt 的 journal 完整保留；`listRuns` 返回完整链供审计。
- **旧 Run 迟到事件**：URL 隔离 + `event.run_id` 过滤 + `isCurrentOperation` + 新增的 replay 守卫；旧 Run 事件不触碰 leaf 气泡。

### 7.7 如何保证历史 Run 仍可审计（Journal-first）

- 不删除、不改写任何 Run 的 journal/steps/终态；`GET /runs/{run_id}/events?after=0` 仍可完整重放任意 attempt。
- `GET /sessions/{id}/runs` 提供 attempt 链与状态，前端可渲染「第 1 次失败 / 第 2 次失败 / 第 3 次成功」的只读列表（可选折叠区）。
- transcript 不承担「历史 attempt 正文」的职责：失败 attempt 本就没有正文；若未来允许重试已成功的 Run（当前产品不提供），其 assistant entry 仍在 transcript 中并带 `run_id`，可由 runs 端点与 attempt 链定位，默认只展示 leaf，历史正文不删除（可按需展开）。

### 7.8 明确不采用的「修复」

- ❌ 前端按文本/长度去重 user 消息：会错误合并「相同文本的两次独立发送」，且刷新后 mock 数据与服务端不一致。
- ❌ 前端隐藏重复气泡（filter/CSS）：数据仍重复，刷新/重连/其它入口（冲突恢复、未知结果恢复）仍会出现，且无法审计。
- ❌ 客户端维护 `retryOf` Map（内存态）：刷新即丢，违反「刷新/恢复一致」要求。
- ❌ 把 retry 当作对失败 Run 的 resume：失败 Run 是终态，resume 语义不成立（后端无此入口），且会破坏 journal 的状态机。
- ❌ 取消失败 Run 的 user entry 写入：首轮必须有 user entry，只有 retry 分支需要复用（见 B1）。

---

## 8. 回归测试建议

### 8.1 后端（`backend/`，uv 离线环境，使用现有 Scripted Fake/InMemory 或 SQLite 测试夹具）

| # | 场景 | 断言 |
| --- | --- | --- |
| B-1 | 首次失败 → 重试成功 | transcript 中该逻辑轮次只有 1 条 user entry；Run 数 = 2；leaf Run 的 assistant entry = 1；`retry_of_run_id` 正确 |
| B-2 | 首次失败 → 重试失败 | 仍只有 1 条 user；两条 Run 均 failed；无 assistant entry；`list_events` 对两个 Run 各自完整 |
| B-3 | 连续三次重试 | user entry 恒为 1；attempt 链 R1←R2←R3；链根稳定；历史冻结不包含链内 user entry（模型上下文 user 文本只 1 份） |
| B-4 | 相同文本两次独立发送（非重试） | 生成 2 个独立逻辑轮次、2 条 user entry（**不得**按文本去重） |
| B-5 | retry 输入文本与根 user entry 不一致 | 400 invalid_request；不创建 Run、不写 transcript |
| B-6 | retry 指向其它 session / 不存在 / 非终态 Run | 拒绝且不泄露跨会话存在性；不写数据 |
| B-7 | retry 复用 user entry 后进程重启（SQLite 重开） | `request_for_run` 能读回 `retry_of_run_id`；`_repair_session_state` 不重复写 user entry；transcript 快照稳定 |
| B-8 | `?after=N` 排他回放 + 终态关闭 | 与现状一致（回归保护）；ephemeral 事件不改变 durable 游标 |
| B-9 | 历史 Run 可审计 | 对每个 attempt 调 events/replay 都能得到完整事件序列；attempt 状态可从 runs 端点读取 |

### 8.2 前端（`frontend/`）

| # | 场景 | 断言 |
| --- | --- | --- |
| F-1 | 首次失败 → 重试成功（真实 MessageList，不 mock） | 结束后 DOM 中该轮 user 气泡数 = 1；assistant 气泡数 = 1，正文为 leaf 回答；无旧 attempt 气泡 |
| F-2 | 首次失败 → 重试失败 | user 气泡 = 1；assistant 气泡 = 1（当前 attempt），活动摘要 = 当前 attempt 的条目数；历史 attempt 不生成顶层气泡 |
| F-3 | 连续三次重试 | 每次重试后仍只有 1 条 user；attempt 列表长度递增；旧 attempt 活动不覆盖 leaf |
| F-4 | 重试过程中刷新 | `listRuns` 被调用；恢复后只有 1 条 user + 1 条 leaf assistant；watch 从 leaf 的 `after=0` 续传 |
| F-5 | 重试过程中切换会话再切回 | 旧会话的 restore 不污染新会话；切回后按 leaf 恢复且无重复 |
| F-6 | 旧 Run 迟到 durable 事件 | leaf 气泡正文/状态/活动不变；旧 attempt 数据只进「历次尝试」 |
| F-7 | SSE 断线重连/重放 | 无重复文本（沿用现有 `index.test.tsx:2191-2254` 的 skipAnswerChars 思路，扩展到 retry leaf） |
| F-8 | 相同文本两次独立发送 | DOM 中 2 条 user 气泡（回归保护，防被去重逻辑误合并） |
| F-9 | 刷新后 Journal 多次 Attempt 历史恢复 | 只有 1 条 user + 1 条 leaf assistant；attempt 列表按插入序显示 3 次尝试状态；任何一次 attempt 的活动可展开查看 |

### 8.3 必须调整的现有测试

- `frontend/src/components/chat/index.test.tsx:549-582`「retries a failed Run as a brand-new Run with the original request」：当前在契约层 bless 了「retry = 新 Run 重发原文」，且 `:154-208` 整体 mock 了 MessageList，导致测试看不到气泡重复。修复后应改名/改断言为「retry 复用逻辑轮次」：`acceptRun` 第 4 参数含 `retryOfRunId`；transcript mock 返回单条 user + leaf assistant；断言 `getAllByText(userText)` 只有 1 个。
- `frontend/src/components/chat/MessageList.test.tsx:416-444`（retry 只在最后一条失败 assistant）、`:446-472`（cancelled 不提供 retry）：改为按 `activeRun.runId` 绑定；补充「restore 顺序下重试按钮在 leaf attempt 上」的用例。
- 新增后端测试（会话服务 + HTTP 契约）：需先确认现有测试布局（本次 `glob backend/tests/**` 因 `backend/.pytest_cache`、`backend/pytest-of-<USER>` 权限拒绝失败，属仓库已知现象）；建议放在现有 session service / agent_http_api 的测试模块中，按 8.1 编号组织。

### 8.4 修复验收标准（可执行）

1. 重试前后，transcript 中该逻辑轮次的 user entry 数量不变（=1）。
2. 任意时刻 UI 每个逻辑轮次最多 1 个 assistant 气泡；正文来自 leaf attempt。
3. 刷新/切换/重连/连续 3 次重试后，1/2 仍成立。
4. 每个 attempt 的 journal 事件、steps、终态可独立读取并可 replay。
5. 相同文本的两次独立发送仍产生两个逻辑轮次。
6. `GET /sessions/{id}/runs` 返回的 attempt 链与 `retry_of_run_id` 正确，且不含任何跨会话 Run。

---

## 9. 验证与环境状态

- 本次为**只读审计**：未修改任何业务代码，未运行任何写入性命令，未提交 commit。
- 前端定向测试尝试（一次后停止）：`pnpm --dir frontend exec vitest run src/components/chat/index.test.tsx src/components/chat/MessageList.test.tsx -t "retr"` → **NOT RUN**（exit 1）。失败原文：`failed to load config from frontend/vitest.config.ts` / `[plugin externalize-deps]` / `Error: spawn EPERM`（vite@8.1.5、vitest 4.1.10，沙箱禁止 vitest 解析配置时 spawn 子进程）。未安装依赖、未改动配置。
- 后端测试未运行（只读审计，且无需以测试证明代码路径；所有结论均给出 file:line 证据）。后端 `glob backend/tests/**` 受 `backend/.pytest_cache`、`backend/pytest-of-<USER>` 权限拒绝影响，属已知环境现象。
- 浏览器级复现（真实 SSE + 真实失败 + 点击重试）未执行；本报告对「34/22 双摘要」的解释基于代码路径与 restore 调用时机，可用 §8 的 F-2/F-9 用例在修复前先复现确认。

---

## 10. 未决问题（不阻塞审计结论）

1. 产品是否允许对 `cancelled` / `timed_out` 的 Run 重试？本方案服务端按「终态」放宽，前端按钮当前只对 `failed` 展示；若产品只允许 failed，在 B1 步骤 2 收紧即可。
2. 失败 attempt 的「部分流式文本」当前不持久化（`list_progress` 是进程内 deque，`service.py:1494-1507`），刷新即丢。修复方案不改变这一点；若产品要求「失败 attempt 也保留已生成文本」，需要额外的持久化设计（另立需求，不在最小修复内）。
3. 「历次尝试」UI 是否作为本期交付：数据由 B3 端点提供，UI 可先只做只读列表/折叠，避免把 attempt 状态并入前端状态机。
4. `skipAnswerChars` 的字符数截断在重放缓冲区与 transcript 前缀不一致时仍有风险（§4.4-5）；修复后可改为「按 transcript 已持久化内容的长度 + 内容前缀校验」，或在 leaf 恢复时直接等待 assistant entry 落库后再展示正文。

---

## 附录 A：需要修改的文件与函数清单（供后续实现批次）

| # | 文件 | 函数/位置 | 改动 |
| --- | --- | --- | --- |
| 1 | `backend/src/harness_core/contracts/execution.py` | `RunRequest`（:272-331） | 新增可选 `retry_of_run_id`；to_dict/from_dict 兼容 |
| 2 | `backend/src/otakuneko_backend/agent_http_api.py` | `accept_run`（:563-608） | body 可选 `retry_of_run_id`；新增 `GET /sessions/{id}/runs` 路由 |
| 3 | `backend/src/harness_application/sessions/service.py` | `_run`（:388-554） | retry 分支：校验链/文本、跳过 user entry、history 排除根 Run |
| 4 | `backend/src/harness_application/sessions/service.py` | `_history_snapshot`/`_history`（:1887-1921） | 视需要把 `exclude_run_id` 扩展为链级排除 |
| 5 | `docs/CONTRACTS.md` | Execution 协议 | 记录 retry/attempt 语义、transcript 投影规则 |
| 6 | `frontend/src/services/agent/client.ts` | `acceptRun`（:332-353）/ 新增 `listRuns` | 传 retryOfRunId；读 attempt 列表 |
| 7 | `frontend/src/components/chat/index.tsx` | `handleRetry`（:1400-1476） | 传 retryOfRunId；abort 旧 watch；按 runId 原位替换 |
| 8 | `frontend/src/components/chat/index.tsx` | `loadTranscript`（:550-593） | 非恢复调用增加 run/generation 守卫 |
| 9 | `frontend/src/components/chat/index.tsx` | `restoreSession`（:820-928） | 用 runs 端点定 leaf；只 replay leaf |
| 10 | `frontend/src/components/chat/index.tsx` | `ensureTerminalAssistant`（:121-145）/`mergeRunActivities`（:337-367）/`applyActivityEventToMessages`（:309-335）/`replayRunActivities`（:761-818） | 只允许 leaf 创建气泡；历史 attempt 不建顶层气泡；replay 可中止 |
| 11 | `frontend/src/components/chat/MessageList.tsx` | :56-62 / :78-83 / :147-151 | retry/streaming 目标改为 `activeRun.runId` |
| 12 | `frontend/src/stores/useChatStore.ts` | `Message`（:22-33） | 可选 `attempts`（仅实现历次尝试 UI 时） |
| 13 | `frontend/src/components/chat/index.test.tsx` | :549-582 | 按新契约改断言；补真实 MessageList 集成用例 |
| 14 | `frontend/src/components/chat/MessageList.test.tsx` | :416-444、:446-472 | 按 leaf attempt 绑定重试按钮 |
| 15 | 后端测试（现有 session/HTTP 测试模块） | — | 按 §8.1 B-1~B-9 增补 |

## 附录 B：关键证据速查

- 重试入口：`frontend/src/components/chat/index.tsx:1400-1476`（`handleRetry`）；按钮 `FinalAnswerBlock.tsx:82-100`；挂载 `MessageList.tsx:147-151`。
- 重试 = 新 Run：`index.tsx:1420-1434`（新 `client_request_id`）；`services/agent/client.ts:332-353`。
- user entry 无条件写入：`backend/src/harness_application/sessions/service.py:500-509`；transcript 表无逻辑身份 `backend/src/harness_application/sessions/sqlite_transcript.py:83-95`；排序 `:761-782`。
- 失败 Run 无 assistant entry：`backend/src/harness_core/runtime/engine.py:7773-7912`（FAILED 无 final）；`service.py:2097-2103`（仅非空 final 提交）；`sqlite.py:663-672`（`INSERT OR IGNORE`）。
- 前端合成气泡：`index.tsx:121-145`、`:309-335`、`:337-367`、`:761-818`。
- 整表替换与守卫：`index.tsx:550-593`（`loadTranscript`）、`:579-589`（守卫条件）、`:713`/`:1491`（无 restoreGeneration 的调用）、`:881-919`（restore replay 顺序）。
- 传输隔离：`services/agent/client.ts:481`（URL after）、`:521`（run_id 过滤）、`:523-544`（ephemeral/durable 去重与 gap）；`agent_http_api.py:300-353`（SSE、排他游标、终态关闭）；`schema.py:12-19`（每 run sequence）。
- 历史污染：`backend/src/harness_application/sessions/history_reader.py:82-92`（terminal run 的 entry 全部进入历史）。
- 现有测试：`index.test.tsx:549-582`（bless 新 Run 语义）、`:154-208`（MessageList 被 mock）、`:2186-2188`（单 Run 重放不重复）、`:2191-2254`（skipAnswerChars）；`MessageList.test.tsx:416-444`、`:446-472`。
