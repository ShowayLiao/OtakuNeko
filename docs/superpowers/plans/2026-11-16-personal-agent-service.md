# Personal Agent Service 与持续学习实现计划

> **面向实施者：** 按工作包逐项实施并记录真实验收；每包开始前重读仓库基线，未经用户指定不自动进入下一工作包或提交 Git commit。

**目标：** 独立交付来源证据、个人记忆/目标/日程、持续学习任务、检索和遗忘，并与通用 Core Runtime 形成可恢复闭环。

**架构：** Personal Service 持有个人领域权威状态与业务任务，Core 持有 Run/Task Query/Journal；两个事务域用稳定键、Receipt 和可查询 Outcome 衔接。

**技术栈：** Python 3.12、uv、SQLite/PostgreSQL 业务迁移、现有 HTTP/MCP Host、pytest、Ruff、mypy；离线 Scripted Fake Model。

---

**日期：** 2026-11-16
**状态：** P1–P8 实现与门禁已完成（截至 2026-11-23）；G2-S PASS，G2-H 定向验收 PASS，G2-H 批次门禁仅被并发在途的 Core 改动阻塞。验收以 `docs/reports/Personal-P1.md` … `Personal-P8.md`、`G2-H.md` 为准，不把计划勾选当作验收证据。
**配套计划：** [统一 Runtime Core](2026-11-16-unified-runtime-core.md)。

## 1. 依据、当前实现与服务边界

每个新工作包开始前重新读取 [ARCHITECTURE.md](../../../ARCHITECTURE.md)、[CONTRACTS.md](../../../CONTRACTS.md)、[ADR-0001](../../adr/ADR-0001.md)、[MIGRATION.md](../../migration/MIGRATION.md)，并核对 [ADR-0003](../../adr/ADR-0003-business-service-boundary.md)、[ADR-0005](../../adr/ADR-0005-media-identity-and-progress.md)、[ADR-0006](../../adr/ADR-0006-provider-capabilities-and-storage.md)、[ADR-0007](../../adr/ADR-0007-media-library-and-sync.md)、[ADR-0008](../../adr/ADR-0008-identity-authentication-and-delegation.md)、[ADR-0009](../../adr/ADR-0009-dual-database-and-legacy-import.md)、[ADR-0010](../../adr/ADR-0010-media-plans-calendar-and-legacy-schedule-import.md)、[backend migration](../../migration/backend-migration.md) 与 [MCP contract](../../compatibility/mcp-contract.md)。目标设计依据 [ADR-0017](../../adr/ADR-0017-personal-memory-learning-and-subagent.md)、[ADR-0018](../../adr/ADR-0018-personal-memory-continuous-learning.md)、[ADR-0019](../../adr/ADR-0019-unified-runtime-task-query-and-context.md) 和 [Personal Memory v2](../../contracts/personal-memory-learning-v2.md)。

| 当前代码/状态 | 新增能力 | Owner |
|---|---|---|
| `backend/src/otakuneko_services/` 已有身份、媒体、Library、Progress、MediaPlan/Calendar、Settings；`otakuneko_infrastructure/` 有 SQLite/PostgreSQL；[Batch11 汇总](../../reports/Batch11.md) 有各工作包证据 | 个人记忆、Goal、个人 Schedule 的独立领域状态；不复制媒体 Catalog/Library/Calendar | 各业务 Service |
| `backend/src/harness_application/sessions/` 拥有 Transcript、历史投影与检索 | 消息同事务 Outbox、稳定 SourceRef 和遗忘后的模型可见历史投影 | Session/Transcript owner |
| Core 已有 `MemoryReader` 与 Fake；当前业务代码没有 Memory Service、PersonalTask、AnalysisTask、长期学习设置和忘记约束 | L0–L3、Evidence、Proposal/Receipt、检索、学习任务、遗忘 | Personal Agent Service |
| [Batch12 报告](../../reports/Batch12.md) 只证明四个只读 MCP 工具；[原 Batch13 计划](2026-10-28-harness-rebuild-batch01-16.md) 含基础 Memory/写入，报告尚未把该范围验收为 PASS | 个人读写 MCP、独立业务验收 G2-S 和后续 Harness 集成 G2-H | 分包验收 |

**物理组织。** 新增 `backend/src/otakuneko_personal/`（纯领域契约、规则、Coordinator）、`backend/src/otakuneko_personal_infrastructure/`（SQLite/PostgreSQL、事件消费、来源客户端）；由 `backend/src/otakuneko_backend/` 的 HTTP/MCP 入口装配。首版纳入现有 `backend/business/pyproject.toml` 的**独立业务 wheel**，仍可在无 Harness Core 的环境安装/运行和验证；不为逻辑边界强制拆进程。纯领域包禁止导入 `harness_core`、`harness_application`、Web/MCP SDK、SQL 驱动；业务 Host 与 Adapter 才使用这些外部能力。若未来拆为独立发行物，先有实际部署和版本升级需求，再立新包计划。

**权威分配。** Transcript 原文归 SessionService，业务记录归原业务 Service；Personal 仅持有允许的 SourceRef、Evidence、Memory、Goal、Schedule、PersonalTask、设置和 Receipt。Core 持有 Task Query/Run/Journal，不依赖 Personal Python 类型；Personal 不运行 LLM/Loop，不持有第二套 Agent 队列或审批引擎。媒体 Calendar 与个人 Schedule 是不同领域，前者的日程记录不自动成为后者权威数据。两边可以共处一进程，但仍经版本化契约和受信装配连接。

## 2. 数据、接口与一致性设计

```mermaid
flowchart LR
    T[Transcript / Business owner] -->|已提交 Outbox + SourceRef| E[Evidence Ingestion]
    E --> L2[(L2 Evidence)]
    L2 --> A[PersonalTask / Coordinator]
    A -->|受信 Task Query| C[Core MainRuntime]
    C -->|MCP 受控操作| P[Proposal + CAS + Receipt]
    P --> L1[(L1 Memory / Goal / Schedule)]
    L1 --> L0[(L0 可重建投影)]
    C -->|RunOutcome| A
    L0 --> R[MemoryReader / ContextProvider]
    L2 --> R
    T -->|授权原文检索| R
```

| 接口/状态 | 最小契约 | 原子边界或恢复 |
|---|---|---|
| `SourceRef` / `Evidence` | owner、稳定 source/segment ID、版本、subject、作用域、观察时间；同主体同来源版本片段去重；支持/反驳/背景关系 | 原文不搬入 Memory；来源变更、删除或 ACL 撤销能失效派生物 |
| `MemoryRecord` / `L0` | 类型/版本、明确陈述或推断、证据集合、有效期、复核状态；L0 仅投影当前有效 L1 | L0 是可重建缓存，不是新证据；索引延迟时读取仍检查权威状态 |
| `PersonalInformationTypeRegistry` | 受信注册 type/version、owner、Schema、操作、来源与投影策略；初始 `personal_fact`、`preference`、`habit`、`interest_hypothesis`，临时性为生命周期属性 | 版本持久并审计；模型不能创建类型/表/工具/权限 |
| `MemoryChangeProposal` / `Receipt` | type/version、目标预期版本、证据增减、来源版本、授权依据、稳定幂等键；Receipt 含 effect、版本、实际受理范围 | 各领域自身事务做 Schema/ACL/CAS/幂等；跨 Memory/Goal/Schedule 不造分布式回滚 |
| `AnalysisTask` / `EvidenceProgress` | 冻结精确证据引用/版本、学习设置/委托/预算版本、`query_id?`、`run_id?`、结果和 Receipt；证据进度按来源及范围 | PersonalTask 只持有业务状态；Core Queue/Run 仍归 Core；两库间用待提交记录、稳定键、核对与重复 Outcome 消费 |
| `ForgetConstraint` / `ForgetReceipt` | 已解析 memory/evidence/source/span 或受信类型范围、目标版本、稳定操作键；阻止后续注入、检索和再学习 | Memory 事务先提交约束与失效；L0 异步清理，但所有读路径立即过滤；原始 Transcript/Journal 另由其 owner 管理 |

所有持久对象以 `schema_version`、稳定 ID、UTC 时间、subject/tenant、版本和审计引用为基本字段；先做 Fixture 与迁移，再接入消费者。SQLite/PostgreSQL 均为正式业务数据库，运行实例显式选一个；迁移各自排序，测试须用真实数据库。Harness Journal 的 SQLite 决策独立。个人业务数据不沿用旧测试库，也不把 importer 扩展为持续同步。

**接口方向。** 受信 Application/Host 从 Identity Service 获取 actor、subject、delegation 并映射为 ServiceRequestContext；Personal 每次访问资源重新检查 ACL、授权、来源版本。对模型可见的 `memory.search/expand/create/update/forget`、Goal/Schedule 工具通过现有 MCP → Core Executor 路径；确定性摄取、索引失效、Outbox 消费直接调用 Service 用例。MemoryReader/ContextProvider 通过只读 Adapter 接入 Core，不通过模型文本指定 tenant/owner。`memory.search` 合并 Personal L1/L2 与经授权的 Session 原文候选；`expand` 再向原 owner 复验 L3。无可靠来源时不把推断说成原话。

## 3. 工作包、依赖与验收

`Personal-P1`–`Personal-P8` 是**拟新增**工作包 ID；开始时把真实 required files/tests、命令和报告入口注册到 `backend/scripts/check_backend.py`，并按影响范围扩展 `backend/scripts/check.py`。当前脚本没有这些选择项。报告写 `docs/reports/Personal-Px.md`，只记录实际命令、退出码、PASS/FAIL/NOT RUN。可与原 Batch13 的已规划范围共享实现及测试证据，但不得因新计划存在而把 Batch13、G2-S、G2-H 改为 PASS。

### Personal-P1：领域边界、类型注册与双数据库基础

**依赖：** ADR-0017–0019 和 Memory v2；可独立于 Core-P1 开始。
**拟新增/修改：** `backend/src/otakuneko_personal/contracts.py`、`types.py`、`ports.py`、`backend/src/otakuneko_personal_infrastructure/repository.py`、`backend/migrations/sqlite/0008_personal_memory.sql`、`backend/migrations/postgresql/0007_personal_memory.sql`、`backend/business/pyproject.toml`；`backend/tests/backend/contracts/test_personal_types.py`、`test_personal_repository.py`、`architecture/test_dependencies.py`。迁移编号以实施时现行 ledger 的下一个空号为准，不覆盖并行新增迁移。

- [x] 先冻结版本化 Source/Evidence/Memory/Task/Receipt/Forget Fixture 和最小受信类型注册行为；以一个真实 Service 消费者证明 Port 有用途。
- [x] 在业务 wheel 中加入独立 Personal 纯领域包与基础设施包；SQLite/PostgreSQL 各自迁移，约束 subject、来源唯一性、版本、操作键和审计字段。
- [x] 以合成主体和源测试双数据库迁移、重启、唯一约束、并发 CAS、wheel 隔离安装及无 Core 依赖。

**验收：** 两种正式 DB 同一合同通过；类型/Schema 不能由模型或请求 DTO 注册；Personal 业务包独立于 Core 启动。

### Personal-P2：权威来源事件、Outbox 与证据登记

**依赖：** P1；不依赖 Core Task Query。
**拟修改：** `backend/src/harness_application/sessions/transcript.py`、`sessions/sqlite_transcript.py`、`sessions/service.py` 的消息 Outbox；`backend/src/otakuneko_personal/ingestion.py`、`otakuneko_personal_infrastructure/source_clients.py`；`backend/tests/harness/integration/test_transcript_outbox.py`、`backend/tests/backend/integration/test_evidence_ingestion.py`。

- [x] 用户消息与 `conversation.message_committed` Outbox 同事务；Assistant 仅在 FinalAnswer 已幂等补写 Transcript 后发提交事件，且 Assistant 文本不自动成为用户偏好证据。业务事件只引用已提交业务状态。
- [x] 事件仅携稳定 entry/source/version/subject 及提交时间；消费时重验当前来源 ACL/版本、学习模式与范围；重复事件/显式工具同源重复登记返回同 Evidence。
- [x] 把“事件已消费”“证据已登记”“语义已分析”分开记录；来源更正/删除发失效通知，断线后按 Outbox 游标恢复，不因仅收到事件调用模型。

**验收：** 消息与 Outbox 不出现半提交；重复/乱序事件、来源新版本和撤销授权不越权学习；不复制原始 Transcript。

### Personal-P3：L1 状态、Proposal/Receipt 与 L0 投影

**依赖：** P1/P2；可用 Fake Run 结构化输出。
**拟新增：** `backend/src/otakuneko_personal/memory.py`、`proposals.py`、`projection.py`、`otakuneko_personal_infrastructure/memory_repository.py`；`backend/tests/backend/contracts/test_memory_proposal.py`、`integration/test_memory_projection.py`、`security/test_memory_authority.py`。

- [x] 实现当前类型注册版本下的通用 MemoryRecord 与 InterestHypothesis、TemporaryNote；用户明确陈述、模型推断、用户确认和证据冲突分别记录语义，兴趣五级可信度只在证据集合/来源版本变化时重算。
- [x] Agent 写入走受控工具到 Service，内部 Proposal 校验 Schema、来源/主体 ACL、期限、CAS 和幂等；同键同规范请求返回原 Receipt，异内容冲突；显式写入后的读取不返回旧版本。
- [x] L0 只从有效 L1 可重建投影；确认过的记忆遇矛盾证据进入 `review_required` 并退出无条件投影；便签到期在读取时生效，不等待清理任务。

**验收：** 双数据库 CAS/幂等/冲突/过期合同通过；无证据推断不伪装用户事实；L0 重建不推进 EvidenceProgress。

### Personal-P4：检索、Reader 与只读 Fragment 接入

**依赖：** P2/P3；Core-P4 的真实 ContextProvider 接入可稍后完成。
**拟新增/修改：** `backend/src/otakuneko_personal/retrieval.py`、`otakuneko_personal_infrastructure/search.py`、`otakuneko_backend/mcp/personal_memory.py`、`backend/src/harness_adapters/memory/personal_client.py`；`backend/tests/backend/contracts/test_memory_retrieval.py`、`integration/test_memory_search_expand.py`、`backend/tests/harness/integration/test_personal_memory_reader.py`。

- [x] `MemoryReader` 返回主体内有界 L0/L1 候选与可复验引用；Personal Service 的 `search` 查 L1/L2，并经受信 Session 查询接口查获权原始消息；`expand` 按稳定 ref 和深度预算读 L1/L2/L3 片段，逐次复验 owner ACL、版本和有效期。
- [x] 以版本化只读服务客户端给 Core 装配 Reader/Fragment；Personal 领域包不导入 Core。相同记忆来源在一个 ContextSnapshot 内只走 Reader 或 Provider 一条路径。
- [x] 读时过滤过期、撤销、`review_required` 的无条件 L0 和失效来源；搜索未找到精确来源时返回未核实，不猜测“最喜欢”等强事实。

**验收：** L0 命中可展开；L0 未命中仍能找到 L2/授权旧对话；跨用户、撤销委托和无界查询被拒绝；只读历史搜索不触发后台学习。

### Personal-P5：三种学习模式、PersonalTask 与 Outcome 闭环

**依赖：** P2–P4 与 Core-P1/P2/P3；可先用 Fake Task Query Client 开发。
**拟新增/修改：** `backend/src/otakuneko_personal/settings.py`、`tasks.py`、`coordinator.py`、`outcomes.py`、`otakuneko_personal_infrastructure/task_repository.py`、`otakuneko_backend/http_api.py`、`otakuneko_backend/composition.py`；`backend/tests/backend/contracts/test_learning_settings.py`、`integration/test_personal_task_outcome.py`、`security/test_learning_grants.py`。

- [ ] 独立持久三开关：Online 默认开、Incremental 默认关；Dreaming 只对已知情并记录设置的新用户默认开，旧用户不追溯授权。历史回看、外部账户来源与后台预算分别取授权；关闭后的显式“记住”仍可通过当前 Run 的受控工具提交。
- [ ] 确定性规则先冻结精确 Evidence 版本范围，生成持久 AnalysisTask；Coordinator 在派发前复验来源、委托、设置版本、预算，提交稳定 Task Query。提交确认丢失时按原键核对；不复制 Core 队列/Run 状态。Dreaming 无实际变化可跳过模型。
- [ ] 重复消费可查询 RunOutcome；仅终态且结构化分析范围和领域 Receipt 共同证明完成时推进 EvidenceProgress。审批/核对为等待；no-op 需证明已分析范围；部分成功保留未处理证据，unknown effect 先核对原 Receipt。

**验收：** 增量关而 Dreaming 开仅在 Dreaming 授权范围摄取；重复事件、Query 回执丢失、重启、重复 Outcome、运行中新增证据不重复或越界推进；主 Run 可在已有授权内直接启动子 Run，无须创建 PersonalTask。P6 遗忘与 P7 用户知情/控制入口通过前，自动学习只在合成测试中启用，不对真实用户开放默认开关。

### Personal-P6：遗忘、来源撤销与生命周期

**依赖：** P2–P5；Core-P4 的失效投影验收须联动。
**拟新增/修改：** `backend/src/otakuneko_personal/forget.py`、`otakuneko_personal_infrastructure/memory_repository.py`、`otakuneko_backend/mcp/personal_memory.py`、`backend/src/harness_application/sessions/context_projection.py`；`backend/tests/backend/security/test_memory_forget.py`、`integration/test_memory_forget_restart.py`、`backend/tests/harness/security/test_forgotten_context.py`。

- [ ] 把用户请求解析到稳定 memory/evidence/source/span 或受信类型范围；不明确的自由文本主题先澄清可覆盖范围。Service 同事务提交 ForgetConstraint、目标状态和 Receipt；同键重放安全。
- [ ] 约束提交后 Reader、Provider、search/expand、Evidence Ingestion、Proposal、Task 生成/派发立即过滤；L0/索引可异步失效重建。Session History 与 Journal Facts 的**模型可见投影**按稳定来源/片段裁除；无法安全裁除则整条排除或停止。
- [ ] 待派发 Query 不再消费被忘来源；运行中的 Run 在下一受控边界停止新的受保护 I/O，未知效果继续核对。原 Transcript/Journal/备份的物理删除分别由 owner 政策处理，ForgetReceipt 不冒充全局抹除证明。

**验收：** 双数据库读时过滤和重启有效；旧事件、新来源版本、索引滞后及缓存不能重新学习或注入已识别的遗忘范围；不能识别的语义同义新内容不作虚假保证。

### Personal-P7：Goal / 个人 Schedule 领域能力与用户控制

**依赖：** P1/P5；可与 P6 的独立实现并行。
**拟新增/修改：** `backend/src/otakuneko_personal/goals.py`、`schedule.py`、`otakuneko_personal_infrastructure/goal_repository.py`、`otakuneko_backend/mcp/personal_goals.py`、`otakuneko_backend/http_api.py`；`backend/tests/backend/contracts/test_personal_goal_schedule.py`、`security/test_personal_goal_schedule_acl.py`。前端接入使用 `frontend/src/services/` 的新客户端与 Batch14 的实际页面，不复用旧 API 兼容适配器。

- [ ] Goal 与个人 Schedule 保持各自权威对象、期限/时区/重复规则、CAS/Receipt 与资源 ACL；其类型可被 PersonalInformationTypeRegistry 分类，但不落入 Memory 表充当权威状态。
- [ ] 暴露当前用户查看/纠正/撤销记忆、学习开关、任务进度及遗忘范围的 HTTP/MCP 合同；模型写 Goal/Schedule 仍走 Core 统一工具路径，Service 二次授权。
- [ ] 纯定时通知、到期与清理直接运行确定性 Service 用例；需要智能规划/复核才经 PersonalTask 提交 Task Query。对原媒体 Calendar 的同步或映射必须是显式用户动作和各自 Receipt。

**验收：** 双数据库领域合同、安全和时区用例通过；用户能看到学习/记忆状态并撤销；媒体日历与个人日程无隐式混写。

### Personal-P8：独立业务门禁与 Core 联调

**依赖：** P1–P7、Core-P6；不要求真实旧数据导入。
**拟修改：** `backend/business/pyproject.toml`、`backend/src/otakuneko_backend/composition.py`、`backend/scripts/check_backend.py`、`backend/scripts/batches.json`；`backend/tests/backend/acceptance/test_personal_standalone.py`、`backend/tests/harness/acceptance/test_personal_runtime_e2e.py`。

- [ ] G2-S：在不安装/启动 Core 的隔离业务环境验证 HTTP/MCP 共用 Personal Service、SQLite/PostgreSQL、ACL、撤销、迁移、备份/恢复、标准客户端合同及 wheel 独立运行；所有用户数据使用合成 fixture。
- [ ] G2-H：以 Fake Model、Fake/No-op Memory、实际隔离 MCP Service 验证 Task Query→Run→工具 Proposal/Receipt→RunOutcome→EvidenceProgress，覆盖审批、幂等、unknown、重启、遗忘与来源失效。
- [x] 把用户学习设置与任务/记忆管理入口交由 Batch14 前端直接迁移验收；不以已有旧前端行为代替新 API/UI 证据。统一 Review 后集中修复阻塞问题，定向复验并分别报告 G2-S、G2-H；两者都通过才声明对应新增完整闭环通过。

**验收：** Personal Service 无 Core 仍可运作确定性业务功能；Core 无 Personal 可用 Fake/No-op 运行；完整联调证据覆盖两侧职责而非仅凭协议 Fixture。

## 4. 验证命令、交付判定和限制

顺序：`P1 → P2 → P3 → P4 → P5 → P6/P7 → P8`；P1–P4 与 Core-P1/P2 可独立推进，P5 的真实 Task Query 接入等待 Core-P2，P6 的模型上下文失效验收等待 Core-P4。P5 阶段不开放真实用户的自动学习；只有 P6 遗忘、P7 用户控制与 P8 对应安全门禁通过，才允许按授权设置启用。原 Batch13 的基础 Memory/写工具工作按原验收标准推进；本计划新增的在线/离线学习、遗忘、ContextProvider、Goal/Schedule 和前端均需**单独证据**，不能改写 Batch01–12 或已归档报告。

在 `backend/` 中先同步锁定依赖并检查项目解释器；Personal gate ID 注册前只运行存在的定向命令，注册后才运行新门禁：

```powershell
uv sync --locked
uv run --locked python -c "import sys; print(sys.executable)"
uv run --locked python -m pytest tests/backend/contracts tests/backend/security tests/backend/integration -q
uv run --locked python -m ruff check src/otakuneko_personal src/otakuneko_personal_infrastructure tests/backend
uv run --locked python -m mypy src/otakuneko_personal src/otakuneko_personal_infrastructure
# 注册对应 work-package 后才运行：
uv run --locked python scripts/check_backend.py --work-package Personal-P1
```

真实 PostgreSQL 合同须配置隔离 `OTAKUNEKO_TEST_POSTGRES_DSN` 并以 `--require-postgres` 跑对应门禁；缺失时该项为 NOT RUN，不能用 SQLite 或 mock 顶替。功能、合同、安全、架构依赖和独立安装均须进入最终门禁；旧 worktree/数据库只视为测试数据，不读、不导入、不改。真实用户历史回看、外部账户记忆学习、Provider 写接口和收费模型评估均须另有有效来源/操作授权；默认离线验收只用合成数据与 Fake Model。
