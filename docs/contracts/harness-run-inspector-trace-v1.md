# Harness Run Inspector Trace Contract v1

RI1 候选冻结版本。依据 [Inspector ADR](../adr/ADR-0035-harness-run-inspector.md)、[Lifecycle Contract v1 §6](harness-lifecycle-extensions-v1.md#6-observability)、[Core 契约](../../CONTRACTS.md) 和 [RI0 覆盖矩阵](../reports/Harness-Run-Inspector-RI0.md)。

## 通用编码

- JSON 使用 UTF-8。顶层 `schema_version: "1.0"`。时间为 UTC RFC 3339，时长为非负整数毫秒；缺失为 `null`。序号为不丢精度的十进制字符串，比较与加一使用整数语义。Opaque ID 区分大小写，浏览器按字符串处理。下表 `?` 表示可省略，`| null` 表示字段存在且值未知或不适用。
- 复用 `run_id`、`session_id`、`event_id`、`step_id`、`model_call_id`、`invocation_id`、`review_id`、`approval_id`、`question_id`、`snapshot_id`、`operation_id`（已有领域 ID）及 `extension_id/version`。整型 `state_version` 按既有契约。对客户端显示的证据 ID 先经字段白名单和 ACL。
- `EvidenceRef` 是 `{source:"journal_event",run_id,event_id,sequence}`，或 `{source:"journal_step",run_id,step_id,through_sequence}`，或 `{source:"journal_state",run_id,state_version,through_sequence}`。即时诊断另用 `{source:"host_observation",run_id,observation_id,observed_at}`，无耐久序号。关联引用跨 Run 时，客户端只收到当前授权披露的引用。
- 所有顶层集合有界。已知事件类别只使用下文映射。未知事件版本保留 `event_id` 及序号占位，UI 显示「未支持的事件」，其余不透明。DTO 不接受由客户端提交的执行身份或事实。

## 七个 DTO

| DTO | 字段及约束 |
| --- | --- |
| **RunSummary** | `run_id, session_id, run_kind, state_version, execution_state, created_at, updated_at, started_at: time\|null, ended_at: time\|null, last_durable_sequence, safe_error_code?, usage?, evidence[]`。`execution_state` 使用 Journal RunStatus 原值；缺少状态仅可标为 `unknown`。开始/结束来自显式事件，usage 区分实报、估算和预留，缺失为 null。列表不返回会话标题、正文或内部身份。 |
| **TraceOperation** | `operation_id, run_id, kind, role?, ids, execution_state, evidence[], timing, extension?, safe_code?, facts?, payload_slots[]`。kind 为 `run, context, compaction, model, tool, hook, approval_wait, user_input_wait, child_wait, pause_wait, reconciliation_wait`。role 区分主模型、评审模型、摘要模型，取显式证据。ids 提供适用的既有领域 ID，facts 只允许事件映射表内的枚举、存在性标记、有界数值及有界嵌套对象（例如模型 `usage` 的 input/output/total token 计数；白名单由服务端投影负责，客户端只按文档键防御式读取）。模型操作的 facts 键固定为 `call_kind?`、`attempt?`、`decision_kind?`、`finish_reason?`、`first_token_latency_ms?`、`usage?`（`input_tokens/output_tokens/total_tokens/cache_read_tokens/cache_write_tokens/cache_miss_tokens/reasoning_tokens` 的非负整数子集）与 `provider_usage?`（扁平 dotted token/reasoning 计数，见下文白名单）。timing 为 `{start_at,end_at,duration_ms,basis,start_evidence?,end_evidence?}`，basis 为 `committed_lifecycle, step_lifecycle, measured_boundary, unknown`。可只含一端；duration 不跨时钟类型混算。hook extension 含 point、id、version，以及可证明时的 `returned_code?`、`applied_code?`。 |
| **TraceRelation** | `relation_id, run_id, from_operation_id, to_operation_id, kind, evidence[], occurred_at:time\|null, message_phase?, boundary?`。kind 为 `caused, contains, context_input, model_proposed, reviewed, requested_wait, resolved_wait, reconciles, resumes, continues, child_of, exchange`。exchange 必须有真实方向和边界；message_phase 为 `request_handoff, response_opened, response_terminal`，boundary 为 `provider_adapter, executor, domain_port`。每条边至少一条可核验的来源；缺少可见端点或明确因果时只在详情保留观察信息。UI 将关系分为数据流（`context_input, model_proposed, exchange`）与控制流（其余）两类，并区分 observed（`evidence[]` 非空）与 derived（无直接证据、由固定规则从已发布事实推导，例如由模型操作的 request_handoff/response_terminal 阶段推导的「请求/响应」交互）。derived 关系必须有可追溯输入、固定规则和稳定 ID，不得由相邻序号、同名操作或时间接近推断并发或数据流。 |
| **TraceEvent** | `event_id, run_id, sequence, occurred_at, event_type, source_schema_version, ids, data, durability:"durable_fact"`。event_type 优先沿用 `EventType`；未知版本或不具备发布白名单时使用 `unmapped` 占位。ids 可含源 `causation_id`、`correlation_id` 及其类型化关联标识。data 是由事件类型决定的白名单对象，默认空对象。预览只可使用独立的 SSE control frame。 |
| **PayloadDescriptor** | `slot_id, run_id, operation_id, kind, boundary, capture_state, quality, captured_at:time\|null, expires_at:time\|null, safe_code?, byte_count?`。`kind` 为 `model_request, model_response, context_fragment, tool_arguments, tool_result, approval_detail, exception_summary`。`quality` 为 `{redacted:bool\|null,truncated:bool\|null}`，可同时为真。稳定 slot 从已授权 Run、操作和采集阶段映射，一个 slot 可被一次真实边界结果填充；重试通过独立 attempt slot。slug 与 opaque slot 都不携带存储键或下载地址。 |
| **TraceHealth** | `run_id, through_sequence, checked_at, phase, coverage, checked_range, issues[]`。`phase = not_checked\|ok\|degraded\|incomplete`。`coverage = durable_only\|durable_and_authorized_capture`。issue 为 `{code,severity:"info"\|"warning"\|"error",range?,evidence[]}`，code 使用下文固定枚举。checked_range 是已查的 Journal 起止位置，空 Run 可为 null。 |
| **ReplayCursor** | `{token, run_id, after_sequence, schema_version:"1.0"}`。token 由服务端签发并绑定 scope、Journal generation、wire 版本和耐久位置。作用域包含租户/授权数据集与 Run；token 完全独立于读权限检查。Journal generation 在正常进程重启时稳定，存储替换或无法证明原事件前缀时失效。分页另用 `page_token` 锁定 `through_sequence` 与查询区间。Application Outbox 游标和运行内部 Loop fact 序号各自独立。 |

`TraceOperation.execution_state` 由既有事实译为 `unknown, intent_recorded, started, waiting, completed, failed, cancelled, timed_out, rejected, resolved, interrupted, unknown_outcome`。通用 Step 的状态仅能证明其声明的阶段。Hook 的「返回」和 Runtime 的「实际采纳」各有证据，能够独立缺失。对未知写结果、间接拒绝以及成功但无详情的操作，保留这些差别。

## 三个独立状态

| 状态 | v1 值和来源 |
| --- | --- |
| **Execution State** | RunSummary/TraceOperation 的 Journal 状态。批准、取消、失败、等待、恢复及预算结算只由当前或相应历史的已提交事实确认。传输阶段由明确的 Adapter 观测提供界面标记，不能改写执行状态。 |
| **Observation State** | 读侧/Trace Store 的 `loading, catching_up, live, stale, replay, unobservable`，携带 `confirmed_through: sequence\|null` 及 `last_verified_at:time\|null`。只有已续接连续前缀至服务端验证水位才进入 live。断线、超时或缺口使状态变 stale/catching_up，冻结开放时间条及传输动画；已提交结果保留为最后确认。仅当服务器确认最终水位已应用才可平静关闭，随后视为 replay。 |
| **Capture State** | PayloadDescriptor 的 `disabled, not_captured, available, expired, revoked, failed, unavailable, restricted, unknown`。分别要求明确策略、明确未执行/不支持该采集点、仍可读、到期证据、撤销证据、采集故障码、记录已知但缺正文、当前身份无权或历史证据不足。可访问性每次重查。已丢失的进程缓存无法证实原因时显示 unknown/unavailable，不能归为 expired 或 failed。 |

## 事件、关系和时间映射

| 输入 | 支持的表达 |
| --- | --- |
| `run.reserved / started / completed / failed / timed_out / cancelled / interrupted / recovering / resumed / paused / continued` | 使用 Run 事件及显式状态快照出具 Run 与恢复时间点。终态不关闭每个未终结操作。只有同一已验证暂停或恢复身份才能配对。既有 `run.continued` 证明 Runtime 采纳继续；后续模型关系需要明确的消费关联。 |
| `model.started / completed / failed` | 同一 `model_call_id` 配对；整个 Runtime 模型调用区间含本地阶段。Snapshot ID 与 model_call_id 支撑 context_input；没有 ContextBuilder 开始/结束时只显示快照事实。已验证 usage、finish_reason、call_kind、attempt、状态码和延迟可发布；completed/failed 事件内嵌的 provider usage 只按 token-only 白名单发布（见下）。模型调用开始不代表已发送。 |
| `tool.intent / completed / failed / unknown_outcome / reconciled` | 以 invocation_id 与已有明确的 model_call_id、Step 或 attempt 关联。已持久化意图和拒绝可做标记，真实执行时间需有明确派发及结算证据。tool.failed 的 status 继续区分拒绝、取消、超时和执行失败；未知结果可由明确的核对事实改变。 |
| `approval.review.started / resolved / applied` | review_id 组成 Reviewer Hook，使用 reviewer model_call_id、invocation_id 和明确绑定。结果、应用、等待真人三段独立。Hook 内真正的 Provider 交换需要额外 Adapter 证据。 |
| `approval.requested / resolved`、`user_input.requested / answered`、`child.run.requested / completed` | 仅由 approval_id、question_id、child intent ID 等明确标识绑定。取消或超时只有特定等待的已提交处置证据才结束其区间；详情中可另显示 Run 终态。子 Run 的内部拓扑需对该子 Run 另行验证访问权。 |
| `context.compaction.started / completed / failed` 与明确的 operation/model 绑定 | 以明确 compaction operation ID 连接，保留提取式/模型摘要式原因与允许的 token 统计。已有 progress 仅用于在线预览。 |
| Lifecycle 内核/Adapter 新增观测 | 最小安全事件扩展须经现有执行 owner 持久化，或作为 Host 即时诊断单独交付。内核 `occurred_at`、`elapsed_ms` 只用于有可信调用子流程的有界诊断。Observer 投递按被观测 event ID 加注册 ID 与投递操作身份区分，禁止观察事件递归产生同类事件。 |

- `operation_id` 按 Run、kind、领域 ID 与明确 attempt 确定性编码。已有领域 ID 缺失时，允许以来源事件 ID 标识独立里程碑。跨版本回放不靠名称或时间重配同名操作。`relation_id` 由种类、端点及稳定边界证据确定性编码。排序由 durable sequence 和同帧稳定 ID 完成。时间只用于位置与真实跨度。
- 原始 `causation_id` 可能引用事件以外的 proposal/intent。仅按明确的事件类型解释并核实目标。无法解析的端点在 Health 中按范围和能力给出诊断。共享 `correlation_id` 可用于分组，不能生成因果边。
- 允许白名单值包括受信枚举、可信 ID/版本、非负 token/耗时、时间、明确的操作关系。自由文本、对话、工具参数/正文输出、记忆内容、审批理由、异常堆栈、附件内容/URL、凭据、原始 provider 数据、reasoning、private continuation 不经默认流、快照、导出、日志或错误响应发布。兼容事件遵循当前白名单；未经注册或可能带用户内容的 provider/model 标签降级为固定显示值。
- 模型操作的 `provider_usage` 只允许以下扁平 dotted 计数键（非负整数；嵌套对象按相同白名单路径展平，最多两层）：`prompt_tokens`、`completion_tokens`、`total_tokens`、`prompt_tokens_details.cached_tokens`、`prompt_tokens_details.cache_write_tokens`、`prompt_tokens_details.cache_miss_tokens`、`prompt_cache_hit_tokens`、`prompt_cache_miss_tokens`、`completion_tokens_details.reasoning_tokens`。非白名单键、非整数值、负数、自由文本、成本/计价字段、请求头、原始响应体与错误体一律丢弃。操作 `usage` 字段沿用既有非负整数计数（input/output/cache/reasoning token 与 `cost_usd_micros` 计价计数）；原始 provider 成本明细、货币/文本字段与自由文本仍不放行。任一层未通过白名单即更少输出，不得以默认值补齐或伪造 100% 缓存命中。
- 只有 Adapter 在实际传输调用边界报告的阶段才允许发光。交给传输层可标「已交给传输层」，收到合法响应头可标「连接已确认」，接受模型终结可标「结果已接收」。不能用 `model.started`、正文 token 或 socket 断开推测包正在发送/等待提供方。无 transport 信号时显示已提交的调用区间和状态。秒表轴用证据时间，开放区间停止在已验证 observation 水位。时钟回拨记 `clock_skew`，缺端点画里程碑或开放端。

## 只读 HTTP 与 SSE

独立 Inspector 应用从 `/run-inspector/` 使用同源 API；初始定位可通过 `session_id` 和 `run_id` 查询参数传递。定位参数不赋予权限，页面 URL 不携带凭据、续传 token 或正文。页面直接打开、刷新与从聊天跳转均调用相同的授权读路径。

统一 Browser Agent 身份。RI3 推荐路径为 `/api/v2/agent/inspector/runs`；Run 详情用 `/api/v2/agent/sessions/{session_id}/runs/{run_id}/inspector/{resource}`。所有响应 `Cache-Control: no-store`。不可见或不存在的对象以同一 `404` 处理；未认证 `401`；已验证 owner 上的无效语法、冲突的 query/header 游标为 `400 invalid_cursor`；无效 `through` 为 `400 invalid_through`；`through` 早于最早保留序号为 `400 through_out_of_retention`（不伪造空历史）。策略隐藏受限 slot 时不暴露其存在。

### 回放前缀（through）

`snapshot`、`events` 与 `export` 接受可选的 1-based 含端 `through` 查询参数，省略时取服务端确认的耐久水位。`through` 大于确认水位时钳制到水位，响应中的 `through_sequence` 为生效值，未来事实不得出现。服务端必须用与实时投影相同的 projector 从授权前缀重算 RunSummary、operations、relations 与 Health：前缀内没有终态事实时 `run.ended_at=null`、`run.execution_state` 取前缀内最后生命周期事实；`through` 小于当前 `last_durable_sequence` 时 `run.state_version=0` 表示「历史版本不可证明」，`run.last_durable_sequence=through`，客户端显示 unknown 而非伪造版本。Health 的 `checked_range.through_sequence` 等于生效 `through`；仅当前缀到达头部且完整时才可报告 `missing_terminal`。分页 token 绑定生效 `through`、generation 与访问域，复用 token 时显式 `through` 不同为 `invalid_cursor`；晚到事件不得改写已冻结页。导出在 `through` 处使用同一冻结投影并附带 `through_sequence, earliest_sequence, truncated_events` 覆盖标记。回放/冻结读取无副作用：不执行 Run 命令、模型调用、工具派发或 Journal 写入。

- `GET .../inspector/runs?limit&cursor&state&q&since&until` 只读列出当前身份可见的 Browser Agent Run；以不可变 `(created_at,run_id)` 倒序 keyset 分页，首批 50、最大 100；active/waiting 按真实状态标签呈现。`state` 取 RunSummary.execution_state 的 Journal RunStatus 原值（`queued, running, succeeded, failed, cancelled, timed_out, waiting_approval, waiting_input, waiting_reconciliation, waiting_child, waiting_pause, interrupted, recovering`），不接受 `intent_recorded`/`started`/`completed`/`waiting` 等操作词表或旧聚合标签（`400 invalid_request`）；`q` 为对 run_id 与 session_id 的 trim 子串匹配（不含正文、原始输入或未受信的会话标题；服务端尚无受信 summary 索引时只做 ID 搜索并在实现报告说明），`since/until` 为对 `created_at` 的含端 ISO-8601 过滤（`since<=until`，否则 `400 invalid_request`）。过滤在 keyset 绑定前应用并以规范化形式绑定进不透明游标，复用游标时过滤不同为 `invalid_cursor`；owner/授权 scope 始终先于过滤与排序，防止通过排序、过滤或游标泄漏不可见 Run。Outbox 更新后失效重拉当前页或接受更高 state_version，列表顺序保持稳定。会话 owner、当前授权和委托过滤在服务端完成。
- `GET .../inspector/snapshot` 在同一 Journal 读事务/连接读取 owner、RunState、Step/必要元数据和水位 C，元数据只引用不晚于 C 的事实。返回 `{schema_version, run, through_sequence, resume_cursor, earliest_sequence, events, operations, relations, health, next_page_token}`。首屏最多 200 条连续事件，按从 earliest 向 C 的顺序分批组装；首包是有明确范围的初始片段。operations / relations 只含当页起效的改动，首包另含 Run 根节点，后续页与实时批次保证同一 projection。分页重读的证据限制在原水位，旧 Step 当前行若已被推进，只能使用不晚于 C 的不可变事件重建；必要的当前 Step 证据在初始切面读取。分页中保留出现变化且原前缀不可验证时要求新快照。可以在扫描 C 对应的前缀期间排队 C 之后的 SSE，队列有界，溢出则重新取快照。客户端整体水位在首段到 C 完整连续或确认受保留限制后才就绪。旧前缀已截断时返回 earliest、覆盖范围、健康问题而非伪造旧事实。
- `GET .../inspector/events?after&through&limit&page_token` JSON 返回 `{schema_version,events,operation_upserts,relation_upserts,through_sequence,next_cursor,next_page_token}`；排序、范围和鉴权与快照一致。分页 token 固定上界且同访问域。一次响应内 operation/relation 变更由事件映射的投影服务计算，增量帧可携带 `operation_upserts`、`relation_upserts`，其定义与快照相同并可幂等应用。晚到端点可追加关系。相同操作 ID 可以随新证据更新；同一游标下相同 ID 异内容为投影冲突，重复事件键与不同不可变内容为数据损坏。当前 state_version 比事件变化更快时，通过已授权的 `trace.watermark` 传递同一次只读切面中的 RunSummary，客户端在该耐久序号连续应用后再采纳更高版本。历史回放不借当前 watermark 填补历史状态。
- `GET .../inspector/events` 带 `Accept: text/event-stream` 使用 `?after=<token>` 或 `Last-Event-ID`；两者同在必须一致。每个 `trace.event` 有一条 durable 事件，SSE id 为该事件之后的签发 token；以 `(run_id, sequence, event_id)` 幂等。无内容的已保留事件也占序号。连接和每批投递前重验权限。断线从最后**连续且已应用**的位置续传；遇缺口缓冲并用同范围 JSON 补齐，失败则取新快照。不能取最大已收事件充当确认位置。
- `trace.watermark` 确认服务端水位、切面时间和终态完成标志；preview 若启用使用 `trace.preview`，两者无 SSE id、不推进 durable cursor。终态关闭前发送所有截止该水位的事件与完成标志。无心跳时按契约超时转 stale；服务端 15 秒内至少一条心跳，客户端 45 秒无验证帧标 stale。过期、未来、Run/版本/generation 不匹配或保留位置回退的游标使用 `snapshot_required`（HTTP 409 JSON 或 SSE control frame 后结束）。无授权的目标先走统一不可见响应。未知事件和重复投递不等于缺口。
- `GET .../inspector/payloads/{slot_id}` 按需返回 descriptor 和允许的只读正文。禁止用旧存储 ID 作为授权；先核 scope，再查 expiry/revocation 与来源 ACL。已知 slot 到期/撤销仅向仍有元数据权限的读者返回相应状态。详情审计只记录访问结果、身份引用、目标与原因码。payload/诊断更新有独立观测时间，通过受授权的详情读取刷新，不推进 replay cursor。`not_captured` 的 slot 不可枚举：采集策略关闭时只产生宿主聚合计数，不生成 Run fact 或占位 descriptor；详情只能显示「未记录」，不得伪造空正文。可枚举的采集状态限于 `available, empty, expired, revoked, failed, unavailable`，其中 `empty` 表示采集成功但正文为空。正文错误语义：`available` 仅在具备独立 debug 读权限时返回 200 正文；`expired` → `410 capture_expired`，`revoked` → `410 capture_revoked`，`failed` → `410 capture_unavailable`，未知 slot → `404 capture_not_found`，非 owner principal → `403 capture_source_acl_denied`，跨 Run/Session → 统一 `404 not_found`（不可区分）。`quality.redacted/truncated` 与正文同时返回且可同时为真。
- 冻结前缀超出有界重放窗口（当前 10 000 事件）时以 `409 snapshot_required` 失败关闭，不返回截断投影；`events` 显式 `through` 与 `snapshot` 使用同一钳制与保留错误语义。`through` 早于最早保留序号为 `400 through_out_of_retention`，非十进制或小于 1 为 `400 invalid_through`。

## Trace Health、回放和导出

- 健康 issue 固定码 `sequence_gap, conflicting_duplicate, missing_terminal, incomplete_operation, unresolved_relation, retained_history_partial, unsupported_event, capture_failed, capture_unavailable, clock_skew, observation_stale, unknown_effect`。范围前、权限范围外及未完整读到的事实不得当作数据库丢失。按 Run 隔离同号事件；按类型核对目标；同一事件的重复网络投递正常。无 Run 终态时，正常进行中的操作开放，终态后需有明确恢复或处置证据才能关闭。
- 回放从授权范围内的 Journal 已提交前缀归约，历史光标由用户操作暂停、步进或跳至证据事件。粒度限于已有事实，缺少历史状态快照时该时点状态为 unknown。回放消耗读请求，无副作用，载荷可用性始终依据当前授权与保留；即时诊断或进度默认不参与历史。
- 导出固定为当前授权范围内的 v1 安全 Trace、证据及 Health，附覆盖区间和生成时间。由服务端按相同白名单重新投影，取数限额与范围页一致，无持久下载地址。受控正文、Capture 访问 token、内部 Actor/授权信息与瞬时信号均排除。`export?through=<int>` 使用与快照相同的冻结投影与钳制/保留错误语义，响应携带 `through_sequence, earliest_sequence, truncated_events`。
