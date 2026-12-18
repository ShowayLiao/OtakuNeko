# 统一 Runtime 与通用执行能力实施计划（Core）

> **面向实施者：** 按工作包逐项实施并记录真实验收；每包开始前重读仓库基线，未经用户指定不自动进入下一工作包或提交 Git commit。

**目标：** 复用现有 AgentRuntime，交付通用 Task Query、同一 Run/Loop 的独立任务与子 Run、可信上下文来源和可测量的缓存适配。

**架构：** Core 独占执行控制与 Journal；Application 提供可信身份、Session 与 Profile；Personal Service 仅通过受信接口提交任务、读取结果和提供领域能力。

**技术栈：** Python 3.12、uv、SQLite Harness Journal、pytest、Ruff、mypy；Provider 与 MCP 由现有外层 Adapter 接入。

---

**日期：** 2026-11-16
**状态：** P1–P6 实现与验收已完成（截至 2026-11-23，G2-H 定向验收 PASS；G2-H 批次门禁仅被并发在途改动阻塞）。验收以 `docs/reports/Core-P1.md` … `Core-P6b.md`、`G2-H.md` 为准；本文不是 Batch01–16 或 Core v2 W0–W9 的验收报告。
**配套计划：** [Personal Agent Service](2026-11-16-personal-agent-service.md)。

## 1. 依据、范围与当前差距

实施每个新工作包前重新读取 [ARCHITECTURE.md](../../../ARCHITECTURE.md)、[CONTRACTS.md](../../../CONTRACTS.md)、[ADR-0001](../../adr/ADR-0001.md) 和 [MIGRATION.md](../../migration/MIGRATION.md)；新增目标以 [ADR-0019](../../adr/ADR-0019-unified-runtime-task-query-and-context.md)、`CONTRACTS.md §8`、[ADR-0017](../../adr/ADR-0017-personal-memory-learning-and-subagent.md) 为准。业务身份与双数据库边界仍按 ADR-0008/0009；原 [Batch01–16 计划](2026-10-28-harness-rebuild-batch01-16.md) 和历史报告保持原有状态。用户提供的《架构设计原则与指南 v2》是设计参考，其示例类型、工作步骤不是仓库实现指令。

| 能力 | 当前代码或验收证据 | 本计划的增量 |
|---|---|---|
| Run 与 Loop | `backend/src/harness_core/runtime/engine.py` 的 `AgentRuntime` 处理会话 `RunRequest`；Loop、Journal、审批和工具链已有。Core v2 W9 的验收见 [Batch211 报告](../../reports/CoreV2-W9-Batch211.md) | 同一逻辑 MainRuntime 执行对话、独立任务及子 Run；保持原 Run 行为与 Journal 兼容 |
| 准入与队列 | `harness_application/sessions/service.py` 负责对话准入；`harness_core/tools/scheduler.py` 只调度工具租约 | 通用 Task Query 持久接纳、依赖/互斥/有界派发、Query→唯一 Root Run 绑定与可重放 RunOutcome |
| 上下文 | `harness_core/context/builder.py` 与 `contracts/context.py` 已有 Snapshot、来源清单和压缩；`ports/memory.py` 有 MemoryReader | 通用只读 ContextProvider、Run 基线、Session/Journal 来源游标、失效时重建；保留 MemoryReader |
| 模型适配 | `harness_adapters/model/chat_completions.py` 已有模型调用与基础 usage | 稳定且合规的可缓存前缀、Provider 特定缓存参数与可得使用量；真实性能评估另设准入 |
| 业务集成 | [Batch12 报告](../../reports/Batch12.md) 验收四个只读 MCP 工具；Batch13 Memory 尚未实施 | Core 只提供通用 Port/控制；Personal 的任务、记忆和业务 Receipt 在配套计划中交付 |

**边界。** `harness_core` 不导入 Web、ORM、模型厂商 SDK、MCP transport、`harness_adapters` 或 OtakuNeko 业务包。Profile 由可信 Application 注册；MainRuntime 是确定性控制程序，Main Agent 只是一个对话 Profile。初期一个 composition/process 独占同一 Harness Journal 的派发权，可以有多个受限并发 Run；不承诺跨进程接管或 exactly-once。业务数据库不进入 Core，MemoryReader 和 ContextProvider 只读，模型主动业务操作仍经 Registry → Schema → Policy → Approval → 持久 Intent → Executor → MCP。

## 2. 跨边界契约与落地次序

```mermaid
flowchart LR
    S[SessionService: 对话准入和 Transcript] --> R[同一 MainRuntime / AgentRuntime]
    P[受信生产者] --> Q[Core Task Query]
    Q --> R
    R --> J[(Harness Journal + Query Store)]
    R --> C[ContextBuilder + ContextProvider]
    R --> T[Tool Executor / MCP]
    C --> M[MemoryReader 或受信 Fragment Adapter]
    R --> O[可查询 RunOutcome]
```

| 接口 | 最小可执行语义 | 版本与事务边界 |
|---|---|---|
| `TaskQuery` / `TaskQueryReceipt` | 稳定生产者提交键、actor/subject/delegation、Profile 与输入版本、预算/deadline、可选依赖/互斥/优先级；同键同规范摘要返回原结果，异摘要冲突 | Query 数据与 Run Journal 同属 Harness 自有 SQLite 事务；未来第二执行进程先另立 lease/fencing 契约 |
| `ProfileRef` / `RunStart` | 可信注册、版本固定；对话入口与独立任务入口映射到相同 Run/Loop，独立任务无需伪造 Session | 运行中 Profile 不可用时受控停机；新 DTO 和 fixture 用 `schema_version` |
| `RunOutcome` | 一个 Query 至多一个 Root Run；终态结果可查询、可重复消费，等待审批/核对仍是非终态 | 绑定与初始 RunState/Checkpoint/event 同事务；Run 终态与 Query 关闭同事务 |
| `ChildRunIntent` | 父 Run 持久委派，权限、预算、来源和 deadline 取交集；父 Run 等待、取消、恢复均可重放 | 不通过 PersonalTask 或后台 Task Query；不得用进程内对象承载唯一关系 |
| `ContextFragment` | 受信只读 Provider 按当前身份/来源策略/预算返回有界内容、稳定来源/版本、信任标签、有效期 | 每次模型调用重新核验；MemoryReader 可适配，但同一来源只注入一次 |

Core 先以 Fake Producer、Fake Profile、Fake ContextProvider 和 Scripted Fake Model 验证这些接口；Personal Service 之后仅通过受信服务协议/装配 Adapter 接入。跨 Service 提交不是数据库分布式事务：生产者用稳定键保存待提交记录，确认丢失时查原 Query。

## 3. 工作包、依赖与验收

以下 `Core-P1`–`Core-P6` 是**拟新增**工作包 ID；开始每包时才在 `backend/scripts/batches.json` 注册真实 required files/tests，并在 `docs/reports/Core-Px.md` 写实际命令、退出码及 PASS/FAIL/NOT RUN。不得把这些名称当作现有 `check.py` 已支持的批次。每包先写失败的合同/安全用例，再写最小消费者和实现，最后才接入 Adapter。

### Core-P1：通用 Task Query 垂直切片

**依赖：** 已接受的 `CONTRACTS.md §8`；不依赖 Personal Service。
**拟修改：** `backend/src/harness_core/contracts/task_query.py`、`ports/task_query.py`、`runtime/task_query.py`、`harness_adapters/state/inmemory.py`；`backend/tests/harness/fixtures/contracts/task_query_v1.json`、`contracts/test_task_query.py`、`security/test_task_query_authority.py`。

- [x] 冻结 `schema_version`、规范摘要、接纳状态、受信 producer 与授权主体、结果引用的 Fixture；拒绝身份字段污染、自身/未知/跨域依赖和环。
- [x] 以 Fake Producer 调用实际 Core 准入消费者；同键同内容返回同 `query_id`，同键异内容冲突，接纳后确认丢失可按键核对。
- [x] 交付可替换的 InMemory 实现供合同测试，但仅声称单进程原子性，不声称崩溃恢复。

**验收：** 非 Personal 生产方能提交；无 Session、无 system 冒用；合同 Fixture、授权与幂等测试通过。

### Core-P2：持久队列、唯一 Run 绑定和调度

**依赖：** Core-P1 与本计划所修订的 `CONTRACTS.md §8.1/§8.2/§8.5`。
**拟修改：** `CONTRACTS.md`、`backend/src/harness_core/contracts/{execution,task_query,session,approval}.py`、`backend/src/harness_core/ports/{task_query,journal}.py`、`backend/src/harness_core/runtime/{task_query,dispatch}.py`、`backend/src/harness_adapters/state/{schema,migrations,sqlite}.py`、`backend/scripts/batches.json`；相应的 Contract/Security tests 和 `test_task_query_restart.py`、`test_task_query_dispatch.py`。

  - [x] 扩展 sessionless Task 合同：定义版本化 `TaskRunStart` 与显式 `run_kind`；Conversation 的 `RunRequest`、`ExecutionContext`、`CommandActor` 和审批继续要求有效 Session，Task 以 `task_query_id` 与已验证 `TaskQueryAuthority` 绑定身份和审批。
  - [x] 扩展 SQLite Journal：保留 v6/v7 Journal 读取并迁移到 v8；持久化 Query 状态/accepted sequence/authority、TaskRunStart、队列调度字段及唯一 `query_id → run_id`。
  - [x] 完成确定性 admission/dispatch：有界容量、priority 降序 + accepted sequence FIFO、受信并发上限、mutex 单活动约束、同授权域依赖校验；依赖失败/取消拒绝未派发下游 Query，deadline/授权失效不创建 Run，审批/核对等待释放活动槽位但保留绑定。
  - [x] 以 SQLite 单事务提交 reservation（Query→Run、QUEUED RunState、Checkpoint、durable event）；分别注入 Run、event、checkpoint、Query 写入失败验证整体回滚，模拟提交后回执丢失并重启确认原 Run ID 不变。
  - [x] 以 SQLite 单事务提交终态 RunResult、终态 RunState/event 与 Query CLOSED/result reference；注入失败验证无半终态，模拟终态回执丢失后重启读取同一结果。P2 只交付储存和 reservation，不在该 Run 上调用 Model/Tool；P3 负责 Profile 解析和实际执行。
  - [x] 验证升级后旧 Run 与 v7 Query 可读取、Query 状态/结果重启可核对、单进程并发/互斥约束成立；未增加跨进程接管，也不声称 exactly-once。

**验收：** 合同与安全测试证明 Task 身份不可由 payload 提供、Conversation 仍为 Session-bound、Task Command/Approval 绑定 actor/subject/delegation/tenant/query/run；重启恢复、失败原子性、queue 顺序/容量/依赖/mutex/并发均通过。Core-P2 不调用实际模型/工具；完整 Task Root Run 执行属于 Core-P3。

### Core-P3：可信 Profile、统一入口与父子 Run

**依赖：** P2。
**拟修改：** `backend/src/harness_core/contracts/profile.py`、`contracts/child_run.py`、`runtime/engine.py`、`runtime/recovery.py`、`loop/intents.py`、`harness_application/sessions/service.py`、`harness_host/` 的装配入口；`backend/tests/harness/contracts/test_profile_and_child_run.py`、`integration/test_child_run_recovery.py`、`security/test_child_run_scope.py`。

- [x] Application 可信注册 Profile 版本、输入/输出 Schema、上下文策略和工具需求；在准入时冻结版本。原会话 `RunRequest` 行为不回归，独立 Task Run 由 Runtime 创建，不伪造 Session。
- [x] 添加父 Run 的 durable ChildRunIntent、`waiting_child` 和结果 Observation；子权限/来源/预算/deadline 逐项取交集，默认禁止递归派生。
- [x] 覆盖子 Run 完成、失败、取消、父取消、审批等待和重启恢复；同 intent 不产生第二子 Run，原未知工具效果继续核对。

**验收：** Conversation、Independent、Child 三种 Run 用同一 Runtime/Loop/Journal；主对话不必先推理才能执行后台任务；模型文本不能注册 Profile 或委派扩权。

### Core-P4：通用上下文来源与 Run 基线

**依赖：** P3；可用 Fake Personal 来源。
**拟修改：** `backend/src/harness_core/contracts/context.py`、`ports/context_provider.py`、`context/builder.py`、`runtime/model_calls.py`、`harness_application/sessions/history_reader.py`、`harness_application/sessions/context_projection.py`；`backend/tests/harness/contracts/test_context_provider.py`、`integration/test_context_baseline.py`、`security/test_context_revocation.py`。

- [x] Provider 接口由受信执行上下文、Profile 与预算导出请求；校验来源 ID/版本、有效期、截断和信任标签，禁止 Provider 写状态或提升指令。MemoryReader 保留；装配时同源在两条路径中只选一条。
- [x] Run 基线固定 Profile/合法工具定义及稳定来源版本；Snapshot 分别记录 Session 已授权 entry 顺序版本、Journal 已提交事实游标和 Fragment 版本。独立 Run 无默认会话历史；子 Run 只接收显式授权父上下文。
- [x] 遗忘/撤销/ACL 收缩、过期、删除或来源更正时，在**下一次模型请求前**重建并移除失效内容；无法安全移除则受控停止，不把旧原文连同“忽略”指令送给模型。Compaction 不产生新的权威来源。

**验收：** Fake Provider 与 Fake Memory 能证明正常读取、去重、版本变更、敏感源失效、重启与快照重建；原始 reasoning/密钥不出 SSE/Event/Trace。

### Core-P5：Provider 缓存适配与效率指标

**依赖：** P4。
**拟修改：** `backend/src/harness_core/contracts/models.py`、`harness_adapters/model/chat_completions.py`、`harness_adapters/model/features.py`、`runtime/model_calls.py`、`backend/evals/harness/`；`backend/tests/harness/contracts/test_model_cache_usage.py`、`integration/test_cache_prefix_serialization.py`。

- [x] 用请求捕获 Fixture 核对稳定前缀、工具调用关联和消息顺序；仅在 Provider 实际支持时传缓存参数。Provider 请求序列化由 Adapter 拥有，Snapshot 指纹不冒充精确原始请求。
- [x] 归一化 input/output、可得的 cache read/write/miss、模型次数、延迟、压缩次数及成本；不可得为 `null`，缓存写入不重复累加输入。
- [x] 离线对照先验证语义和权限无回归；真实 Provider 的小规模成本/延迟/质量评估需单独获得模型调用与费用授权，未执行时明确 NOT RUN，不声称命中或节省。

**验收：** 序列化与指标合同通过；上下文失效时不复用无权内容；无真实评估不作真实收益结论。

### Core-P6：跨边界集成与交付门禁

**依赖：** P1–P5；对真实 Personal 集成还依赖配套计划的 Personal-P4/P5。
**拟修改：** `backend/src/harness_adapters/memory/`、`harness_adapters/context/`、`harness_host/` 装配；`backend/tests/harness/integration/test_personal_boundary.py`、`acceptance/test_unified_runtime.py`、`architecture/test_core_dependencies.py`；`backend/scripts/batches.json`。

- [x] 使用版本化服务客户端/Adapter 接入 Personal 的只读 MemoryReader、ContextProvider、MCP 和 Task Query Producer；Core 包不导入 Personal Python 类型。先用 Fake Service 做离线端到端，再用隔离服务实例做开发联调；正式 G2-H 仅在 Personal-P8 的 G2-S 与本包安全门禁通过后验收。
- [x] 覆盖授权撤销、遗忘、任务确认丢失、重启、重复 Outcome、审批、unknown effect 与 No-op Memory 替换；业务 Receipt 仍由业务侧解释。
- [x] 统一检查功能、合同、安全、依赖方向、wheel 隔离安装和旧会话/Run 回归；只把本包实际通过的检查写入新报告。

**验收：** 原对话路径不退化；无 Personal 服务时 Core 可用 Fake/No-op 运行；独立任务和父子 Run 不建立第二 Runtime。

## 4. 实施顺序、验证与停止条件

`Core-P1 → P2 → P3 → P4 → P5`；P4 可在 Personal Service 真实实现前以 Fake 开发；P6 的真实集成等待 Personal-P4/P5。P1/P2 的交付不要求先完成 Batch13；但旧 Batch13 的 Memory Reader/MCP 验收只能按原范围报告，不能替代本计划任一工作包。每包先检查工作区改动和四份基线，不修改历史 PASS/INCOMPLETE 记录。

在 `backend/` 执行；开始验证时确认 `Get-Location` 为该目录，且 `sys.executable` 指向 `backend/.venv`：

```powershell
uv sync --locked
uv run --locked python -c "import sys; print(sys.executable)"
uv run --locked python -m pytest tests/harness/contracts tests/harness/security tests/harness/integration -q
uv run --locked python -m ruff check src/harness_core src/harness_adapters src/harness_application tests/harness
uv run --locked python -m mypy src
# 注册对应 ID 与 required files/tests 后才运行：
uv run --locked python scripts/check.py --batch Core-P1
```

后续工作包将命令末尾 ID 换成实际注册值；统一门禁处理 `.artifacts` 临时目录和 wheel 检查。SQLite 迁移/恢复在 P2 必跑；真实 PostgreSQL 是 Personal 业务数据验证，不把 Harness Journal 随业务双数据库决策自动改为 PostgreSQL。任何跨进程第二执行者、真实外部写入或未经授权的收费模型调用均不在本计划的默认验收内。收尾做一次统一 Review，集中修复真实阻塞项，定向复验，按工作包报告保留 NOT RUN 项。
