# Harness Core 累计架构审查：截至 Batch11-D

日期：2026-11-04（Asia/Shanghai）

模式：仅审查；未修复生产代码、改写测试、修改正式 ADR/计划、提交或部署。

审查对象：重建 worktree 的**当前工作区**；HEAD `5e765d7f57e15a02683ae5d8c1c4e14bf445b090`，包含既有未提交的 Batch11-C/D、ADR-0011 和模型注入改动。结论不能归属于 HEAD 单独一个 commit。
执行证据：[定向复现与命令输出](harness-core-review-batch11d-evidence.md)。

## 1. Executive Summary

**总体结论：NEEDS REWORK。架构分层方向正确，已经建立可独立运行、可替换、可测试的 Core；但当前取消与终态提交存在已复现的正确性缺陷，不能认定其控制状态已经充分可靠。业务同步还存在账户绑定、冲突保护和本地提交边界缺陷。**

共 **10 个 Finding：P0 0、P1 5、P2 5、P3 0**。没有证据证明目前有严重的跨用户权限利用，因此不将这些问题升级为 P0。既有完整测试通过与这些结论并不矛盾：缺陷发生在测试尚未覆盖的跨模块组合上。

主要肯定：

- Runtime 协调所有 Run 状态提交；Loop 是无 I/O 的意图状态机。Model、Tool、Memory、Journal 的具体技术实现由组合根注入。
- Core 没有导入业务、Web、ORM、厂商或 MCP Transport SDK。业务服务也独立于 Core；新增 Provider 不要求改 Loop。
- SQLite Journal 将状态、预算、Step、Invocation、Checkpoint、事件和终态结果放入同一事务；应用 Transcript 独立保存并可修复终态回答。
- 审批绑定规范参数与主体，实际执行再次授权；未知副作用保留事实并停止盲目重投。单 Worker 与非 exactly-once 的限制表述诚实。
- Context 每次调用重建，压缩保留原历史、必要约束与工具关联；Memory 生命周期没有被塞入 Core。

最重要的三个发现是 **HCR-001（重启后取消没有约束恢复）、HCR-002（事件载荷异常阻断终态提交）、HCR-003（当次 BYOK token 未绑定已授权外部账户）**。

**Batch11-E：不建议按“B–D 基础已经可靠”的前提无条件推进完整集成或验收。可以继续与缺陷无关的本地 HTTP、双方言迁移/备份、性能与部署开发；同步写/拉取/冲突入口须先完成对应整改，或明确关闭。Core 的 HCR-001/002 应在依赖其执行控制的下一次集成前解决。** 11-E 本来独立于 G1，Core 问题不应阻止业务线的无关工作。

覆盖限制：本轮没有调用收费模型、真实 Provider、账户写接口、生产库或旧数据库；PostgreSQL 本轮没有配置 DSN，3 个用例跳过。旧实现仅作已提交源码的静态对照；没有运行旧系统。HTTP/MCP 全业务集成、浏览器 SSE、正式多用户 BYOK、业务 Memory、规模/备份与 importer 属后续或未验收范围，未以缺失本身判为当前 Bug。现代 Harness 原则依据状态权威、信任边界、受控副作用及实际故障语义判断，不宣称对任一外部框架完成兼容认证。

## 2. Architecture Baseline

### 2.1 有效规范与实际范围

四份必读文件实际存在且已读取：

| 文件 | 本次适用条款 |
|---|---|
| [ARCHITECTURE.md](../../ARCHITECTURE.md) | 三/四：所有权、依赖向内、可信身份、受控工具；六：Context/Memory；七：事务事实、Checkpoint 与单 Worker |
| [CONTRACTS.md](../../CONTRACTS.md) | 1.1–1.6 执行/取消/审批/持久化；2–3 来源与 Memory；5 跨协议不变量；A.6–A.8 绑定/核对/压缩；A.9 待落地的 actor/subject/delegation |
| [ADR-0001](../adr/ADR-0001.md) | D02–D14：纯 Core、单 Agent/Worker、Runtime 权威、默认拒绝、持久化后开放写入、快照与离线门禁；D15–16 业务入口及 owner 切换 |
| [MIGRATION.md](../migration/MIGRATION.md) | 三阶段、G1/G2-S/G2-H 分离；以 reports 判实际完成；业务开发不等待 G1；前端直接迁移新 API |

同时核对当前 [Batch01–16 计划](../superpowers/plans/2026-10-28-harness-rebuild-batch01-16.md)、[设计说明](../superpowers/specs/2026-10-28-harness-core-design.md)、ADR-0002/0003/0005–0011、[Backend 执行规范](../migration/backend-migration.md)、Service ownership/contracts、Provider matrix 与 [MCP 契约](../compatibility/mcp-contract.md)。ADR-0004 已被取代；归档 B00–B18 不作当前实施依据。

规范采用已接受 ADR/Contract 优先于基线、计划及旧实现；ADR-0011 的 BYOK 修订覆盖旧凭据托管描述。A.9 的新增 Harness 身份字段仍有待实现声明，不能因业务 B 已实现委托就声称 Core 也支持委托。

| 批次 | 从实际报告确定的范围与限制 |
|---|---|
| 01–03 | 契约/Fake/架构门禁、Runtime/Loop、Session/Transcript/准入；02/03 早期环境 FAIL 已由 2026-11-03 附加复跑 PASS 更新 |
| 04–07 | SQLite 事务 Journal、Checkpoint/单 Worker 恢复、审批、合成副作用/unknown 核对；本地 PASS，非分布式保证 |
| 08 | 确定性历史选择、工具压缩、MemoryReader 注入及故障边界；PASS，不等于真实 Memory 服务完成 |
| 09–10 | Chat Completions Adapter、通用 Host、安全观测、离线 Eval；报告及 G1 汇总 PASS；历史真实 smoke 与本次离线证据分开 |
| 11-A/A2 | 设计与契约冻结 PASS，不能代替业务实现验收 |
| 11-B | Identity/Auth、Library/typed Progress、Plan/Activity/Calendar、Settings、SQLite/PG Repository；报告 PASS |
| 11-C/D | Catalog/Provider、账户镜像/基线/冲突/选择性同步；报告仅标实现/门禁范围 PASS，真实来源和账户仍 NOT RUN；本轮发现其未覆盖缺陷 |
| 11-E/F、12–16 | 尚未完成：独立业务 HTTP/部署与完整双库验收、指定快照 importer、MCP/业务写工具/Memory、前端/SSE、owner 切换及交付 |

状态来源：`docs/reports/Batch01.md` 至 `Batch10.md`、`PHASE1-ACCEPTANCE.md`、`Batch11-A.md`、`Batch11-A2.md`、`Batch11-B.md`、`Batch11-C.md`、`Batch11-D.md` 与 `Model-BYOK-External-Injection.md`。未覆盖或改写这些既有报告。

### 2.2 模块、权威与依赖

```mermaid
flowchart LR
    H[Host / Transport] --> A[SessionService / Identity]
    A --> R[Runtime]
    R --> L[纯 Loop]
    R --> C[Context Builder]
    R --> X[Registry / Policy / Executor]
    R --> J[Journal Port]
    R --> M[ModelGateway Port]
    C --> MR[MemoryReader Port]
    SA[SQLite Adapter] -.实现.-> J
    MA[HTTP Model Adapter] -.实现.-> M
    X --> TP[ToolExecutionPort]
    TA[后续 MCP Tool Adapter] -.实现.-> TP
    TA --> B[业务 Service / Provider / 双库]
```

| 领域 | 实际模块及权威状态 | 决策权与非权威投影 |
|---|---|---|
| ① | `harness_core/runtime`、`loop`；RunState/预算由 Runtime 提交 | LoopState 只控制下一意图；Checkpoint 是派生控制快照 |
| ② | `context/*`、`ports/memory.py`；Session 原文由应用 Transcript 拥有 | Builder 选择本轮数据与容量，不授予权限、不拥有长期知识 |
| ③ | `tools/{registry,validation,executor,reconciliation}.py` | Registry 固定定义；Executor 验证/投递，Runtime 先记 Intent、后记结果 |
| ④ | 应用 Identity、Core Policy/Approval、业务 `check_context_access` | 认证层给 actor；Policy 给能力许可；Approval 仅确认意图；Service 最终校验资源 |
| ⑤ | `harness_adapters/state/sqlite.py`、应用 Session/Transcript | Journal 是执行事实；Transcript 是对话原文；事件/Trace 不控制状态 |
| ⑥ | Core Ports、`harness_adapters/*`、`harness_host/composition.py`、业务组合根 | Provider/DB/业务实现在外；单独 wheel 验证不存在业务包 |
| ⑦ | `harness_host/control_api.py`、Core Projector/observability | Host 只提交命令和读事实；安全事件是显示投影；浏览器 SSE 后续实现 |

### 2.3 已批准边界

首发单 Agent/Loop/Worker、Run 内工具顺序执行；不同 Session 可并发，但不是多 Worker。SQLite 是 Harness Journal 的当前已接受选择；业务 SQLite/PostgreSQL 双支持不改变 Journal。Memory 首阶段 Fake/No-op，Query-first；自动提取、合并、索引由外部服务负责。正式 BYOK 与本地 env 注入过渡形态分开；后者不能用于多用户隔离。ToolResult Journal 敏感键投影可能使恢复后的正文不同，这是已经明确接受的语义，未另判漂移。

## 3. Seven-Domain Assessment

| 领域 | 职责边界 | 状态所有权 | 契约一致性 | 失败模式覆盖 | 总体结论 |
|---|---|---|---|---|---|
| ① 循环与调度 | 符合 | 符合 | 部分符合 | 部分符合 | 部分符合：HCR-001/002 |
| ② 上下文 | 符合 | 符合 | 部分符合 | 部分符合 | 部分符合：HCR-010 |
| ③ 工具面 | 符合 | 符合 | 部分符合 | 部分符合 | 部分符合：HCR-009；业务同步 HCR-004/005 |
| ④ 策略与安全 | 符合 | 符合 | 部分符合 | 部分符合 | 部分符合：HCR-003/007/008 |
| ⑤ 会话与状态 | 符合 | 符合 | 部分符合 | 部分符合 | 部分符合：HCR-001/005/006 |
| ⑥ 扩展点 | 符合 | 符合 | 符合 | 符合（当前范围） | 符合；尚未验证真实 MCP/Memory 集成 |
| ⑦ 表现与入口 | 符合 | 符合 | 部分符合 | 部分符合 | 部分符合：HCR-002；浏览器 SSE 未验证 |

① **调度**：`SessionService.run → Runtime.run/_drive → Loop.next_intent`，模型决策只产生 `CallModel/InvokeTool/Finish/Fail`。模型/工具次数和步骤有界；完整工具提案顺序处理，没有未完成流参数提前派发。运行中取消、deadline、能力超时、预算、模型错误与 unknown 均有测试；跨重启取消遗漏见 HCR-001。`Runtime._resume_locks`、活动 token、Session admission/CAS 约束本进程执行权，不被解读为跨 Worker fencing。

② **Context**：`SessionHistoryReader → ContextBuilder.build → ModelRequest`；历史先校验 owner 和终态 Run，按整轮选择，当前输入和必要引用保留，工具结果用自包含数据 envelope，压缩不改原文。每次调用经 MemoryReader 获取候选；读取异常在调用模型前安全失败。重建 Observation 来自 Journal 的 Invocation/Result，不接受 Checkpoint 中的正文。真实 Adapter 丢失 Memory 数据身份见 HCR-010。

③ **工具面**：`Registry → 参数归一/Schema/大小 → Policy → Approval → Runtime Intent/预算 → Executor 再授权 → Adapter → Result/Observation`。能力版本固定，静态 Registry 重复键拒绝；副作用错误/取消不被解释为回滚。未发现业务逻辑进入 Core Executor。只读输出的 Schema 漏检见 HCR-009；业务同步的另一侧必须自己维护 ACL、幂等与冲突，Core 无法替其补救。

④ **安全**：Host 配置/认证主体经 `AuthenticatedIdentity.execution_context` 注入；请求 DTO、模型参数和工具输出不能签发权限。空 allowlist 拒绝全部，审批绑定参数/资源摘要、身份、Run/Invocation、policy/version/expiry，恢复后再次授权。业务 `Identity.context_from_session → check_context_access` 每次检查 Session/grant/tenant/subject/owner。未证明普通请求能伪造身份；但 BYOK 外部账户与字段可写性检查有具体缺口。

⑤ **状态**：`SQLiteRunJournal.commit` 的 `BEGIN IMMEDIATE`、CAS、写入与 rollback 范围明确；Checkpoint/结果/事件随状态提交。Transcript 另存，`SessionService._repair_assistant_entries` 从终态 FinalAnswer 幂等修复。故障矩阵覆盖进程 kill/restart 与未知效果，默认不重试未知模型费用。没有发现 InMemory 被宣称跨进程恢复；同步本地值/基线的事务边界不满足对应业务承诺。

⑥ **扩展**：两个 Fake 模型与 HTTP Adapter 共用 Gateway；业务 Registry、Connector、Repository 从组合根装配。Core 没有业务 Provider 枚举或 ORM/Transport 类型，外部 MemoryReader 可替换。策略和 capability fingerprints 已有恢复消费者，不属于空预留抽象。未实现动态 Skills/Subagent/Workflow 符合非目标。当前 Harness 尚不消费业务委托，不声称 A.9 全链路已完成。

⑦ **入口/事件**：通用 Host 为 loopback、固定身份控制入口；create/cancel/approve/resume 走 SessionService/Runtime，未发现 Host 直接写 RunState。`asyncio.shield` 将请求等待与 Run 取消分开；公开 durable 事实从 Journal 读取，有界事件页与游标不启动新 Run。Trace 不复制原始 payload，Metrics 缺 usage 保持 null。真实浏览器 SSE/Last-Event-ID、CSRF/Cookie 及前端断线交互属于 Batch14，当前未验收；终态事件尺寸失败是已实现路径的缺陷。

## 4. Cross-Domain Invariants

| 不变量 / 预期 | 实际实现与证据 | 结论 |
|---|---|---|
| 一 Run 一执行权；终态不再推进 | Session 活动槽、Runtime token/resume lock、Journal CAS；`test_batch03_sessions`、`test_batch05_restart`、模型并发验收 | 当前单 Worker 范围成立；多 Worker 不适用 |
| 接受取消后不再调度新步骤 | 活动 Run token 有效；无 token 的重启 Run 取消只留 receipt，resume 不读取它；证据 E1 | 不成立，HCR-001 |
| 普通模型结果能形成一致终态与事件 | Model 完成先落事实，终态事件按字符裁剪仍可能超 JSON 字节上限；E2 | 不成立，HCR-002 |
| 身份/许可由可信层注入 | authority-field 拒绝、owner/tenant 测试、Policy 再授权和业务 ACL | 当前已接线路径成立；委托到 Core 的集成未验证 |
| Approval 只批准绑定意图 | A.6 摘要、原 Invocation 恢复、时效/版本/资源复验；Batch06 tampering/workflow | 当前合成范围成立 |
| Intent 在效果前，未知效果不盲重试 | `_dispatch_prepared_tool` 先提交 Intent；异常写结果→waiting_reconciliation；Batch07 kill 矩阵/同 key 核对 | 当前合成范围成立，不等于真实平台已认证 |
| BYOK token 与被授权目标账户一致 | 注册验证一次，push 仅检查绑定账户非空，实际用当次 token 调 `/users/-`；E4 | 不成立，HCR-003 |
| 双边变化不被自动覆盖 | plan 能标 both_changed，但 push 不检查冲突/当前远端，Connector 忽略 expected_remote；E3 | 不成立，HCR-004 |
| 本地效果、幂等结果、基线一致 | pull 子键未含媒体，且 update 与 baseline 分事务；E3 | 不成立，HCR-005 |
| 冲突返回 ID/结果对应持久事实 | 重复 plan 返回未存 ID；remote resolved 没应用值；E3 | 不成立，HCR-006 |
| 导入和 Provider 写字段限于已批准范围 | 已有 item 仍导初始进度；未核实 volume 仍 writable；E3/E4 | 不成立，HCR-007/008 |
| ToolResult 满足能力声明再进入后续 Context | READ 跳过 output schema；E5 | 不成立，HCR-009 |
| 模型实际输入保留数据来源/信任身份 | Snapshot 标签存在；Memory wire 只余裸 user 文本；HCR-010 调用链 | 部分成立；未证明权限绕过 |
| Compaction 不改原文，恢复不凭摘要授信 | A.8 Builder/hash/必要来源测试；Journal Observation 重建与跨 Run 引用拒绝 | 当前范围成立 |
| 更换模型/工具/DB不改变核心决策语义 | Fake A/B、HTTP MockTransport、Core/业务依赖扫描、独立 wheel | 当前实现成立；真实业务 MCP/Memory 未验证 |

端到端路径核对：

| 路径 | 追踪与验证 |
|---|---|
| A 普通对话 | Host → SessionService → Runtime → Builder → Model → Final → Journal/Projector；现有测试/Host smoke PASS；E2 补出失败窗口 |
| B 工具对话 | Runtime → Model invoke → Registry/Schema/Policy → Intent → Executor → Result → Observation → 下一 Snapshot/Final；现有多工具/拒绝/失败覆盖；E5 补出输出漏检 |
| C 审批 | Policy → waiting_approval/Invocation/Checkpoint 同提交 → 已认证决定 → 原 Invocation 复验 → 消费审批/dispatch；重启 Host smoke 与 Batch06 PASS |
| D 取消与异常 | controlled await → 停新操作 → 状态/预算/事件；模型错误、超时/运行中取消有覆盖；E1 显示重启后的命令链遗漏 |
| E 恢复 | 持久 Session/Journal → owner/request 核对 → Checkpoint/较新事实 → Runtime/Loop/Context；现有 kill/restart PASS；不将取消 receipt 的存在视为已消费 |
| F 扩展 | 注入 ModelGateway/ToolExecutionPort/MemoryReader/业务 Connector → 既有契约；架构和 conformance PASS；MCP 与真实 Memory 接入尚未完成 |

## 5. Findings

### HCR-001 — 重启后取消命令未被恢复流程消费

- **Severity / Domain：** P1；①循环与调度，关联⑤状态、⑦入口。
- **Evidence：** `backend/src/harness_core/runtime/commands.py:104` 保存取消回执后在 `:116` 调 Runtime；`runtime/engine.py:261` 只对活动 token 或两个等待状态执行取消，其余直接返回；`:631` 恢复创建全新 token。证据 E1 使用关闭/重开 SQLite 的 Session 入口复现。
- **Expected：** 已接纳的取消请求在重启/恢复后仍约束新调度；未知外部效果保留核对事实。
- **Actual：** 持久 running Run 没有内存 token，cancel 返回 running；receipt 已存，但 resume 不读取，仍执行待处理工具并 succeeded。
- **Impact：** 用户在重启后停止任务无效；明确取消后仍可开始后续操作。本次用只读 Fake 证明新工具确实启动，不声称已造成真实写损害。
- **Root Cause：** 取消回执与临时控制 token 分离后，没有持久取消事实的恢复消费者。
- **Recommendation：** Runtime 在无活动 runner 的取消及恢复调度前消费持久取消请求，禁止新 dispatch；保持 unknown 事实，不把取消当回滚。需要新增 interrupted/recovering 取消转移时先补 Contract/状态测试。
- **Verification：** Confirmed；E1：receipt 存在、cancel 后 running、resume 后 succeeded、工具调用 1。
- **Timing / Affected Batch：** 下一次依赖 Core 执行控制的集成前；Batch03 取消与 Batch05 恢复的交互，影响 Batch12–14。不能准确归因到单个后续 commit。

### HCR-002 — 终态事件字符裁剪不能保证 JSON 字节上限

- **Severity / Domain：** P1；⑦表现与入口，关联①/⑤。
- **Evidence：** `events/projector.py:357` 按 6,000 字符截断；`contracts/events.py:173` 检查 32 KiB；`runtime/engine.py:2132` 构造事件早于终态提交；`contracts/models.py:137` 的 FinalAnswer 无通用载荷上限。路径均位于 `backend/src/harness_core/`。E2 经真实 HTTP Model Adapter + MockTransport 复现。
- **Expected：** 模型回答被有界归一化；安全投影无法容纳时仍可形成明确失败或有界答复，不遗留假运行状态。
- **Actual：** `chr(1) * 6000` 经 JSON 转义产生 36,040 字节事件，抛 PayloadTooLargeError；Journal 仍 running，没有 RunResult。普通 300,000 字符 FinalAnswer 则仍可成功进入内存 Journal。
- **Impact：** 一个异常模型回答即可破坏完成链，Session 后续请求 busy，需要额外恢复；并非仅 UI 显示截断。
- **Root Cause：** 字符限额与 canonical JSON 字节契约不一致，完整 FinalAnswer 边界也未落实。
- **Recommendation：** 根据包含包装字段的最终 UTF-8 JSON 预算生成事件；落实完整答案上限，并将超限转为 Runtime 可提交的安全失败。无需增加重试框架。
- **Verification：** Confirmed；E2 为正常/异常两种载荷的实际运行输出。
- **Timing / Affected Batch：** 下一次 Core 集成前；首次来源为 Batch02 投影/终态路径，Batch09 的真实响应消费者可触发。

### HCR-003 — 当次 BYOK 凭据没有绑定已授权外部账户

- **Severity / Domain：** P1；④策略与安全，关联③/⑤业务同步。
- **Evidence：** `otakuneko_services/account_sync.py:304` 注册时验证凭据；`:910` push 直接传入本次 credential；`otakuneko_infrastructure/providers/bangumi/account_connector.py:147` 仅检查 external_account_id 非空，`:166` 使用 `/v0/users/-/collections/...`，不复验 token 账户。均相对 `backend/src/`。
- **Expected：** 每次请求凭据与绑定目标账户匹配；绑定 A 不能借当次 B token 将 A 的同步操作记到错误账户效果上。
- **Actual：** E4 在绑定账号 A 的请求中传入合成 B token，Connector 仍接受并发送 PATCH，没有读取当前 token 所属账户。
- **Impact：** 换错 token 的正常客户端或恶意参数组合可写错外部账户并记为 A 的 delivered；本地 owner ACL 不解决外部账户一致性。没有证明客户端能写入其不持有凭据的任意账户。
- **Root Cause：** 从服务端凭据引用改为 per-request BYOK 后，只替换了传输参数，没有补每次身份绑定复验。
- **Recommendation：** 对 import/push/query 的当次 credential 验证账户与绑定一致，失败不投递；不持久化 token，不用元数据绑定代替授权。
- **Verification：** Confirmed（缺失检查与 MockTransport 请求）；真实 Bangumi 效果 NOT RUN。
- **Timing / Affected Batch：** 真实账户写路径开放前；Batch11-D/ADR-0011，影响 11-E、12–14。相关路径保持关闭时不阻断无关 E 工作。

### HCR-004 — 已识别同步冲突仍可直接回写

- **Severity / Domain：** P1；③工具/副作用，关联④/⑤。
- **Evidence：** `backend/src/otakuneko_services/account_sync.py:864` 只检查 baseline 存在，`:910` 投递；Bangumi `account_connector.py:147` 的 push 不读取 AccountPushRequest.expected_remote。ADR-0007 §2.3/2.5/5.4、当前计划 Batch11-D 要求投递前核对冲突和基线。
- **Expected：** local/remote/base 均不一致时默认待确认；未解决冲突不能直接覆盖远端。
- **Actual：** E3 local=9、remote=7、base=8，plan 已报告 both_changed/open；push_fields 仍调用 Connector，返回 delivered。
- **Impact：** 会静默覆盖远端修改；即使事先调用 plan 发现冲突，写入口也未执行保护。传递 expected_remote 本身不等于消费它。
- **Root Cause：** 计划/冲突查询与实际 dispatch 的安全前提脱节，Adapter 也未实现期望值核对。
- **Recommendation：** dispatch 前拒绝未解决冲突并核对当前远端/预期基线。平台不能原子条件写时明确剩余竞态；无法满足当前承诺的字段保持关闭，不虚构 CAS/exactly-once。
- **Verification：** Confirmed（Fake 实际投递）；真实平台并发窗口未验证。
- **Timing / Affected Batch：** 真实回写开放前；Batch11-D，影响 11-E/13 写入认证。

### HCR-005 — 批量拉取子键碰撞且本地效果与基线分事务

- **Severity / Domain：** P1；⑤状态，关联③业务执行。
- **Evidence：** `backend/src/otakuneko_services/account_sync.py:790`、`:817` 使用 `{request_key}-{field}`；`:792`、`:819` 在业务 Service 更新完成后另调 `_write_baseline`（`:603`）。ADR-0007 §3、§5.4 要求本地值/基线同事务。
- **Expected：** 同一请求可对多个媒体应用同名字段，稳定键区分资源；每个本地效果与基线及 receipt 具有可解释的提交边界。
- **Actual：** 两媒体 rating 均 remote_changed 时首个更新，第二个必 request_key_reused；E3 实际留下 `[7,8]` 的半完成结果。两次事务间还可留下已变本地值与旧基线。
- **Impact：** 一般多媒体拉取失败、可重复卡住，并可能把上次半完成误识别为后续冲突。
- **Root Cause：** 把多个资源的工作映射到同一幂等键；同步消费者在 Service 已提交后才保存自己的关联事实。
- **Recommendation：** 子键绑定 binding/media/field；在既有业务事务机制内原子提交本地变更、对应 baseline 和稳定结果。不要求整个外部/整批网络操作跨服务事务。
- **Verification：** Confirmed（子键碰撞与部分提交）；Strong Evidence（两事务间故障窗口，未额外注入崩溃）。
- **Timing / Affected Batch：** 11-E 暴露 pull API 前；Batch11-D。

### HCR-006 — 冲突接口返回的 ID 和解决状态不对应实际事实

- **Severity / Domain：** P2；⑤状态，关联⑦业务入口。
- **Evidence：** `account_sync.py:734` 忽略 Repository.upsert_conflict 返回 ID，`:747` 返回新 UUID；`account_sync_repository.py:245` 起复用已有 ID；`account_sync.py:1039` 仅更新冲突状态。路径分别在 `backend/src/otakuneko_services/` 与 `otakuneko_infrastructure/`。
- **Expected：** 重复 plan 返回同一持久冲突；resolved_remote 意味着受控本地应用、基线与审计已完成，未支持时明确拒绝。
- **Actual：** E3 第二次 plan 的 ID resolve 返回 not_found；使用真实 ID 选择 remote 返回 resolved_remote，但本地 rating 仍 9，远端值为 7。
- **Impact：** 用户无法稳定解决所见冲突，且成功状态会误导后续操作。D 报告已披露 remote 应用未实现，但接口仍返回成功；披露不消除该行为缺陷。
- **Root Cause：** 冲突消费者生成展示对象时未以存储事实为准，解决分支把决定记录当成效果完成。
- **Recommendation：** 返回 upsert 的真实 ID；remote 应用/基线成功后才关闭冲突，暂不支持则返回明确 unsupported。
- **Verification：** Confirmed，E3 两条行为均实际复现。
- **Timing / Affected Batch：** 11-E 接入冲突 UI/API 前；Batch11-D。P2 不表示可将错误成功状态直接暴露。

### HCR-007 — 初始进度导入越过“仅新建 Library item”范围

- **Severity / Domain：** P2；④字段授权，关联⑤Progress。
- **Evidence：** `backend/src/otakuneko_services/account_sync.py:470` 对所有 item 调 `_import_progress`，`:579` 后在缺记录时直接创建；ADR-0007 §5.3 限定 import_initial_progress 仅新建 item。
- **Expected：** 已有 item 的进度只通过独立的明确同步/进度操作变更。
- **Actual：** E3 使用 create_missing_library_items=False、import_initial_progress=True，created_library_items=0，已有 item 仍新增 watched_count=3。
- **Impact：** 初始导入选项改变了不属于本次新建范围的本地状态；不是跨 owner ACL 绕过。
- **Root Cause：** 进度分支没有消费本轮 item 是否新建的事实。
- **Recommendation：** 用本轮 created 标记限定初始进度；已有记录交给显式字段同步，不扩大默认填充语义。
- **Verification：** Confirmed，E3。
- **Timing / Affected Batch：** 本地导入入口正式开放前；Batch11-D/11-E。

### HCR-008 — 未核实的 Bangumi volume 字段已被声明可写

- **Severity / Domain：** P2；④能力准入，关联③Provider。
- **Evidence：** `backend/src/otakuneko_infrastructure/providers/bangumi/account_connector.py:58` writable_fields 含 volume_progress，`:160` 映射 vol_status；ADR-0007 §5.6 明确官方核实前应 unsupported；D 报告真实 API 为 NOT RUN。E4 读取 descriptor 确认字段开放。
- **Expected：** 未完成冻结准入条件的字段不能由能力元数据放行为可写。
- **Actual：** 客户端满足本地 scope/baseline 后即可选择该字段，Connector 有发送分支。
- **Impact：** 未来真实调用会越过已批准的开放门槛。此处不推断平台是否支持或如何解释 vol_status，平台兼容性仍未验证。
- **Root Cause：** 候选映射被提前当成已验证能力白名单。
- **Recommendation：** 当前从 writable_fields 移除并明确 unsupported；有授权的官方契约/真实隔离验证完成后再按版本启用。
- **Verification：** Confirmed（白名单违反冻结条件）；真实平台字段语义 NOT RUN。
- **Timing / Affected Batch：** 真实账户写入前；Batch11-D，影响 11-E/13。

### HCR-009 — 只读工具结果跳过输出 Schema

- **Severity / Domain：** P2；③工具面，关联②Context。
- **Evidence：** `backend/src/harness_core/tools/executor.py:239` 仅在非 READ 时执行 validate_arguments(output_schema, output)；Fake search 声明 query/items required（`harness_adapters/fakes/tools.py:50`）。
- **Expected：** 无论 effect class，成功结果都应符合注册的输出契约后再成为成功 Observation。
- **Actual：** E5 只读 Adapter 返回 `{'unexpected': True}`，Run 与 Observation 仍 succeeded，Journal 保留违反 required 的结果。
- **Impact：** 替换只读 Adapter 时类型错误会被掩盖为业务成功并污染后续模型输入；没有证明因此获得权限。
- **Root Cause：** effect class 被误用来决定是否执行结构合同校验。
- **Recommendation：** 对全部成功 output 执行既有 schema/大小校验；只在失败后的 unknown 与普通 failed 归类上区分副作用。
- **Verification：** Confirmed，E5。
- **Timing / Affected Batch：** 新增真实只读 Tool/MCP Adapter 前；当前 Executor 条件已存在，精确引入批次 Unknown；影响 Batch12。

### HCR-010 — Memory 数据身份未落实到真实模型消息

- **Severity / Domain：** P2；②上下文，关联⑥模型 Adapter。
- **Evidence：** `runtime/engine.py:1462` 将 Memory 内容映射为裸 USER 消息并附 typed 标签；`context/builder.py:109` 将它放在当前输入/工具结果后；`harness_adapters/model/chat_completions.py:319` 和 `:348` 最终仅发送 role/content。前三个 Core 路径相对 `backend/src/harness_core/`，Adapter 相对 `backend/src/`。
- **Expected：** 实际模型输入仍能辨别检索 Memory 是带来源的数据；typed 元数据不能成为仅内部存在的安全标记。
- **Actual：** 非空 MemoryReader + ChatCompletions 时，Memory 变成当前用户输入之后另一条无来源说明的 user 消息。工具 Observation 有 envelope，但 Memory 没有。
- **Impact：** 旧任务/注入文本容易被表现为新的用户指令；Registry/Policy/业务 ACL 仍独立有效，未证明权限绕过。默认 Host 空 Fake Memory 没有非空触发数据。
- **Root Cause：** Snapshot 的来源/信任语义没有被模型 wire 投影消费。
- **Recommendation：** 在 Context 层生成含来源/引用的数据 envelope，使最终文本同时进入 token 计量、hash 与 HTTP payload；补 Memory→Runtime→MockTransport 合同断言，不在 Adapter 临时加未计量文本。
- **Verification：** Strong Evidence（确定调用链，无单独动态 wire 复现）；现有 Batch08 只断言 typed blocks，Batch09 固定裸 role/content。
- **Timing / Affected Batch：** 真实 Memory 与模型联调前；Batch08/09 集成交互，影响 Batch13。

## 6. Architecture Drift

| 分类 | 差异与判断 |
|---|---|
| 已批准演进 | 三阶段重排、业务并行于 Core、ADR-0004 被多媒体决策取代、业务双 DB、方案 C、指定快照 importer、前端直接迁移；不要求恢复旧 DTO/旧登录/长期兼容层 |
| 已批准演进 | ADR-0011 取消服务端凭据托管；§3.1 明确允许本地注入过渡。不能将其误报为当前已启用的远程认证绕过 |
| 已批准的表现差异 | 工具结果转自包含 user 数据 envelope；压缩有损且显式标记；Journal 敏感键投影使恢复正文不同；均有 Contract 说明 |
| 需要整改的偏移 | HCR-001–009：取消、载荷、输出合同及同步事实/授权没有满足已有语义；HCR-010：来源标签只在内部生效 |
| 文档同步事项（Documentation Gap，不计独立缺陷） | 主计划 `:761` 仍写 Batch10 NOT STARTED，与报告/G1 PASS 不同；CONTRACTS A.9 尾注“尚未实现”没有细分业务端已落地与 Harness 待接入。后续维护时同步，不反向改写历史报告 |
| 尚未完成的边界，未判漂移 | Harness actor/subject/delegation、前端 per-Run BYOK、C 的 ProviderConfig key 迁移、真实 Provider/PG D 完整矩阵、MCP/SSE 等已有明确后续范围；不能声称完成，也不能仅因未实现而判当前功能失败 |

若为 HCR-001 增加状态转移，应先提供最小 Contract 修订；其余主要是在已有 Contract 下补齐消费者。不需要改变 Core/业务分层或引入新的总架构。本次没有改动正式设计。

## 7. Legacy Behavior Compatibility

按 `git worktree list --porcelain` 确认当前重建目录及原 `<LEGACY_WORKSPACE>` 的 `feature-harness`，参考 commit 固定为 `bc1cb8546873e1b59bc9cec118cd04b85e6de92d`。仅用 `git ls-tree/git grep/git show` 读已提交源码，没有读取旧 worktree 的未提交内容或任何旧数据库。

| 应保留行为 | 旧源码依据 | 新路径与判断 |
|---|---|---|
| 普通答复/多轮工具反馈 | `backend/app/harness/runtime.py:2263` 循环、`:2305` infer、`:2532` dispatcher | 新纯 Loop/Runtime、Fake A/B、Snapshot/Observation 测试证明基本语义；不声称旧 prompt/答复逐字兼容 |
| 工具定义/参数/Policy/副作用约束 | 旧 `dispatcher.py:120` 后版本/Schema/Policy/幂等分支 | 新 Registry/Executor/Approval/Journal 重建，默认空 allowlist 拒绝更严格；输出漏检见 HCR-009 |
| Context/Memory 数据身份 | 旧 `context_manager.py:16` 固定数据策略、`:28` provenance/trust 对象 | 新类型/压缩边界更清晰，但真实 Memory wire 仍需 HCR-010；未声称实际旧 Memory 数据迁移 |
| Session/状态投影 | 旧 Runtime/checkpoint/run/event persistence 的静态路径 | 新 Session/Transcript/Journal 的可重复测试证明新语义；旧 Thread/Session/Run 不导入，不承诺旧 ID/API 兼容 |
| 取消与恢复 | 旧 `runtime.py:503` 读取持久取消、`:523` 保存 checkpoint；旧 dispatcher controlled invoke | 新运行中取消及恢复已有测试，但 HCR-001 说明跨重启取消仍不完整 |
| reasoning/stream 展示 | 旧 `runtime.py:2293`、`:2352` 生成 thinking_chunk | 新默认不输出原始 reasoning 属明确安全改进，不恢复旧事件；完整浏览器 streaming 迁移待 Batch14 |

旧 specialist/router/scheduler、多 Agent 和旧登录兼容不在本阶段既定承诺内；没有因新实现暂未复制而列缺陷。旧代码只提供行为证据，不拥有架构决定权。旧端点与浏览器操作尚未端到端兼容验证。

## 8. Engineering Complexity & Technical Debt

没有发现需要阻止迁移的无消费者 Port、大型多 Agent 调度、数据库替换或复杂兼容层。Runtime/Executor 的两次 Policy 检查分别覆盖准备与真实执行，审批恢复再核对也有明确安全收益；不建议以“重复验证”为由删除。RunState/LoopState/Checkpoint/Event 各自是控制、决策、恢复和投影，不因字段相似就合并。

`runtime/engine.py` 已超过 2,300 行，协调取消、审批、恢复与核对，存在集中维护成本；已有 `runtime/approval.py`、`reconciliation.py`、`state/recovery.py` 等纯规则模块。当前真实问题是特定消费者遗漏，修复这些路径即可；没有证据要求为本次审查全面拆分 Runtime。

更有收益的测试补足是跨层消费者测试：持久 cancel→resume、异常答复→终态提交、跨资源 pull、重复 plan→resolve、冲突→push，以及 Memory→真实 wire。现有大量 Fake 不是问题本身；问题在 Fake/fixture 没覆盖这些组合。无需为理论极端状态扩建框架。

同步 Service 的独立事务调用、错误成功状态和字段准入欠项是 HCR-003–008 的具体技术债务，不另重复计数。不建议换 Harness 数据库、引入消息队列、多 Worker 或长期旧 API 适配器。

## 9. Verification Results

所有 Python 命令实际在 `backend/` 执行。解释器输出为 `backend/.venv/Scripts/python.exe`，工作目录也由 Python/PowerShell 核实。当前受限沙盒拒绝进入指定 E 盘目录；验证经工具授权在非沙盒进程执行，不沿用历史 DLL 故障推断当前结果。初始 PowerShell 捕获 uv stderr 的日志尝试退出 1；改为直接执行后以下同步/验证取得真实退出码，没有把失败尝试计为 PASS。

| 实际命令（backend 相对路径） | 退出码 | 本轮结果与边界 |
|---|---:|---|
| `uv sync --locked` | 0 | PASS；Resolved 34，Checked 32 packages；依赖同步与离线测试分开 |
| `uv run --locked python -c 'import sys, pathlib; print(sys.executable); print(pathlib.Path.cwd())'` | 0 | PASS；项目 venv 与 backend cwd 均确认 |
| `uv run --locked python scripts/check.py --batch Batch10` | 0 | PASS；Ruff、165 文件格式、mypy 96 源文件、**452 passed / 2 既定 skip**、必需测试执行、sdist/wheel、无业务包、无索引隔离安装、仓库外导入 |
| 清除本进程 `OTAKUNEKO_TEST_POSTGRES_DSN` 后 `uv run --locked python scripts/check_backend.py --work-package Batch11-D` | 0 | PASS（SQLite/Fake 范围）；Ruff/63 文件格式、mypy 37 源文件、**78 passed / 3 PG skipped / 1 warning**、业务 wheel/双方言迁移文件打包；不等于 PG 本轮通过 |
| `uv run --locked python scripts/core_smoke.py --scenario full --workdir .artifacts/cumulative-review-20261104/host-smoke` | 0 | PASS；Fake read、审批等待/Host 重启/批准恢复，独立合成账本 effect_count=1；不泛化为 exactly-once |
| `uv run --locked python scripts/evaluate.py --suite offline --baseline evals/harness/baselines/offline-v1.json --output .artifacts/cumulative-review-20261104/eval --diff .artifacts/cumulative-review-20261104/eval-diff.json --fail-on-regression` | 0 | PASS；10/10，未发现既有 baseline 回归；不覆盖本轮新缺陷场景 |
| `uv run --locked python scripts/check_phase.py --phase 1 --reports docs/reports --output backend/.artifacts/cumulative-review-20261104/phase1-summary.md` | 0 | PASS（报告汇总）；未覆盖原 PHASE1-ACCEPTANCE，不把报告解析器当新增安全验收 |
| E1–E5 的五次 `uv run --locked python -` | 均 0 | 审计脚本正常完成并**复现缺陷**，不是功能验收 PASS；E3 内含 3 个业务场景，E2 含 2 种载荷 |
| `git diff --check`（repo root） | 0 | PASS；既有 CRLF 提示不构成检查失败 |

Harness 的 2 个 skip 是 RunBudget 无 schema_version 的既定参数化项，门禁精确 allowlist 已核对。业务的 3 个 skip 是 Repository、Catalog routing、migration/service slice 的 PostgreSQL 用例，均因 DSN 未配置。功能/合同/安全/架构测试在上述完整 suites 中实际执行；不是仅检查文件存在。远端 Actions 配置已审阅，但本轮未触发。

**NOT RUN：** 本轮真实 PostgreSQL（不连接用户已有库）、D 的 PG 全服务矩阵、真实模型/Provider/Archive/账户读写、真实远端并发控制、浏览器 SSE/前端/客户端 MCP 互操作、真实 Memory 生命周期、规模/备份/恢复部署与数据 importer。C/D 既有报告中的历史 PG/真实模型证据保留，未冒充本轮运行。

## 10. Remediation Plan

### Group A：受影响的下一集成或能力开放前

| Finding | 目标与最小方案 | 影响模块 | 最小验收 | 时机 |
|---|---|---|---|---|
| 001 | 持久取消有 Runtime 消费者，恢复前停止新调度 | commands/engine/Journal、必要状态 Contract | 关闭重开 SQLite 后取消，再 resume；新 model/tool 为 0；unknown 效果事实仍可审计 | Core 下一次集成前 |
| 002 | UTF-8 JSON 字节有界、超限有明确终态 | models/Projector/Runtime | 控制字符、多字节及完整答案边界；无逃逸异常和遗留 busy；终态/事件/预算一致 | Core 下一次集成前 |
| 003/004/008 | 外部账户、当前冲突/基线与可写字段满足准入 | AccountSyncService/Connector | A 绑定+B token 零 PATCH；both_changed 零 PATCH；未核实字段 unsupported；核对不发新写 | 真实 sync push 开放前 |
| 005 | 每资源子键稳定且本地值/基线原子 | AccountSync/业务事务与 receipt | 两媒体同字段成功；同 key 重放幂等；在本地更新/基线间注入失败后全回滚或有明确逐项结果 | E 的 pull API 前 |
| 006/007 | 冲突响应对应事实；导入范围受控 | AccountSync/Library/Progress | 重复 plan ID 稳定可 resolve；remote 未支持明确拒绝或正确应用；已有 item 的初始导入不写进度 | E 对应入口前 |

Group A 不等于要求暂停所有 E 开发。若某路径明确关闭、无调用消费者，可先完成不依赖它的本地服务、部署/双库工作；必须在 E 报告中保留关闭范围，不能因此标相关能力 PASS。

### Group B：后续相关 Batch

| Finding/事项 | 目标与最小方案 | 影响模块/验收 | 阶段 |
|---|---|---|---|
| 009 | 只读结果也实施已有 output schema | Executor；非法成功结果变 failed，不计作正常业务结果 | Batch12 真实只读 Adapter 前 |
| 010 | Memory 数据 envelope 进入实际 wire | Context/Model Adapter；Runtime→MockTransport 断言来源/内容/hash/预算一致，恶意文本不提升角色 | Batch13 Memory 联调前 |
| 已有后续范围 | A.9 actor/subject/delegation、per-Run BYOK 无共享回退与恢复重新供凭据、C Provider key 迁移 | 对应 Contract/身份隔离/隐私测试；不提前声称已完成 | 12–14/对应 Provider 开放前 |
| 未运行验收 | 真实 PG D 服务矩阵、双库迁移/备份/规模、来源策略与授权 smoke | 使用明确隔离环境；缺外部条件继续 NOT RUN | 11-E/后续能力验收 |

### Group C：可选优化

后续维护时同步主计划状态表和 Contract 的实现状态说明；保持实际状态以 reports 为准。没有发现需要本次立即实施的通用重构。Runtime 的规模仅在继续增加协调分支时观察，不以行数设重构门禁；P3 缺陷计数为 0。

## 11. Final Recommendation

1. **是否具备继续 Batch11-E 的条件？** 具备继续独立业务开发的架构骨架；**不具备无条件承接同步写/拉取/冲突能力并宣告 E 完整验收的条件**。本次总体 NEEDS REWORK；先修对应 Group A，或对尚未消费的路径明确关闭。Core 001/002 不阻断无关业务工作，但阻断依赖其可靠性的集成结论。
2. **最少先解决什么？** Core 的持久取消和有界终态提交；E 实际暴露的同步入口对应 003–008。真实 push 至少需要账户绑定、冲突/基线保护和字段准入全部成立，不能只修一个。
3. **是否必须调整总设计/Core Contracts？** 不需要推翻架构或更换存储。持久取消的恢复消费/中间状态转移与 FinalAnswer 的载荷边界应补成精确可执行 Contract；若新增状态转移先提最小修订。其余多数是既有业务/工具 Contract 未落实。
4. **不应继续沿用哪些旧模式？** 不恢复旧 Runtime 与 Web/ORM/业务混合职责、由模型/请求设置权限、默认空 allowlist 放行、raw thinking 事件及长生命周期旧 DTO 兼容。也不因旧代码含 lease/router 就提前引入多 Worker/多 Agent。
5. **哪些应保持稳定？** Runtime 唯一权威、纯 Loop、Ports 注入、事务 Journal、Transcript 分离、审批与执行授权分离、unknown 核对、Context 每调用快照和原历史保留、业务独立 ACL/双库与方案 C 所有权。
6. **只能优先解决三个问题时？** HCR-001、HCR-002、HCR-003；前两项影响通用执行控制，第三项是 BYOK 启用后的外部写目标正确性。HCR-004/005 仍是对应同步功能开放门槛，不因前三项排序而被豁免。
7. **下一轮审查重点？** 用上述最小验收做一次集中回归；核查 E 的真实双库服务事务、HTTP 认证/字段权限与缺陷路径关闭证据，然后审 MCP/业务身份映射、真实 Memory wire 和 per-Run BYOK。生产/真实账户验收仍须独立授权，不能以本轮 Fake PASS 抵消。

核心答案：**截至 Batch11-D，OtakuNeko 已建立职责与依赖合理、业务无关且有演进空间的 Harness Core，但尚不能对“状态可靠、受控取消及业务副作用边界完整”给出无保留肯定。应修复具体边界消费者，保留现有总体架构。**
