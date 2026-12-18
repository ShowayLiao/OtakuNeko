# Harness Core 重建设计

日期：2026-10-28

状态：设计文档，实际实现以 docs/reports 为准。2026-10-29 用户确认第一、二阶段按独立 MCP 接口约定并行开发，集成验收按依赖汇合。

## 1. 设计依据与范围

以本轮用户提供的架构图为设计方向。用户已明确不再以原始四份基线约束此次重建设计；历史文档保留，不能据其声称新实现已完成。实施顺序以三阶段 Batch01–16 计划为准；原 ARCHITECTURE、CONTRACTS、ADR、AGENTS 的对应条款将在 Batch01 同步。

上述为初始设计背景；当前开发遵循已同步的 ARCHITECTURE.md、CONTRACTS.md、ADR 与 MIGRATION.md。2026-10-29 调整只解除业务/MCP 独立开发对 Core 进度的依赖，不改变 Core 状态、权限或恢复协议。

保留现有前端工程与产品流，由 Batch14 修改其 API client、认证和数据模型以直接使用新 Application API。Application 提供新 Auth/HTTP/SSE，不长期兼容旧业务 DTO。Core 业务无关，使用 Python 实现。原 OtakuNeko 工作目录只读；不复制旧 Harness，不自动提交 Git，不清理现有改动。

## 2. 用户选定的目标结构

```mermaid
flowchart TB
    UI["OtakuNeko Frontend<br/>保持现有代码不变"]
    API["Application / API Adapter<br/>认证 · HTTP/SSE · 前端兼容"]
    BS["OtakuNeko Business Services<br/>Media Catalog · Library · Progress · Calendar"]

    subgraph HC["Harness Core — 业务无关"]
        RT["Runtime<br/>Run 状态与执行控制"]
        LP["Loop<br/>纯决策状态机"]
        CT["Context Engine<br/>Snapshot · Budget · Compaction"]
        MG["Model Gateway Port"]
        TR["Tool Registry<br/>Schema · Metadata"]
        PL["Policy / Approval"]
        EX["Tool Invocation Executor"]
        JR["Journal Port<br/>State · Intent · Result · Checkpoint"]
        MP["Memory Reader Port"]
        EV["Public Event Projector"]
        EC["Contracts<br/>Execution · Context · Memory"]
    end

    UI --> API
    API --> RT
    RT <--> LP
    RT --> CT
    RT --> MG
    RT --> TR
    RT --> PL
    RT --> EX
    RT --> JR
    RT --> EV
    CT --> MP
    EX --> PL

    subgraph AD["External Adapters"]
        MODEL["Fake / Real Model Adapter"]
        TOOL["Fake / Business Tool Adapter"]
        STORE["InMemory / SQL Journal Adapter"]
        MEM["No-op / Memory Service Adapter"]
    end

    MG --> MODEL
    EX --> TOOL
    JR --> STORE
    MP --> MEM
    TOOL --> BS
    MEM --> BS
    EV --> API
    EC -.-> RT
    EC -.-> LP
    EC -.-> CT
```

图表示运行时协作。源码依赖方向为具体 Adapter 实现 Core Port；Core 不导入 Adapter、Web 框架、ORM、厂商 SDK、MCP Transport SDK 或 OtakuNeko 业务包。应用组合入口注入实现。

## 3. Session / Run / Step

- Session 表示会话连续性和归属，由外部会话服务管理；Core 使用 SessionRef，启动前必须验证会话访问权限。
- Run 表示一次受管理执行，拥有独立状态、预算、截止时间和执行身份。Runtime 独占状态转换。
- Step 表示 Run 内一次 context/model/tool/approval 操作，具有稳定 ID、类型、状态和关联结果；一个 Step 可以产生多个事件。
- 第一版由应用按 Session 串行接纳 Run，后续请求收到明确 busy 响应，不隐式排队。不同 Session 的执行数据互相隔离。
- 每个 Run 固定历史读取边界；取消一个 Run 不删除 Session，不改变已完成 Run。
- 创建请求按 tenant/principal/session/client_request_id 去重；同 key 同请求返回已有 Run，不同请求拒绝为冲突。InMemory 去重仅限当前进程生命周期。

## 4. 组件职责与边界

| 组件 | 职责 |
|---|---|
| Runtime | admission、Run/Step 生命周期、预算预留与结算、取消/超时、组件调用、恢复协调 |
| Loop | 输入当前控制状态及标准 Observation，输出 RequestModel / RequestInvocation / ReturnFinal / Abort；不做 I/O、读时钟或创建随机 ID |
| Context Engine | 按可信作用域获取来源，为每次模型调用构造完整、不可变 Snapshot；统一输入 token 预算、来源标签、裁剪及后续 compaction |
| Model Gateway Port | 接收 Snapshot 和执行限制，返回标准 Decision/流事件/错误；不执行工具，不推进 Run |
| Registry | 版本化工具纯数据定义、Schema、effect/risk 元数据、可见工具投影；不是授权机关 |
| Policy / Approval | 可信授权判断、审批绑定及复验；授权和人工审批是不同步骤 |
| Executor | 工具解析、参数及大小校验、执行时授权、审批门禁、调用适配器、校验和归一结果 |
| Journal Port | 状态 CAS、预算、调用 Intent/Result、durable event 的原子提交及读取；Checkpoint 保存恢复投影 |
| Memory Reader Port | 查询有界、按可信作用域过滤的长期记忆；内容始终作为数据 |
| Public Event Projector | 将已提交事实及允许的临时增量投影为公开事件；HTTP/SSE 编码和旧协议映射在 API Adapter |
| Contracts | 版本化、JSON-safe 数据类型、错误语义、状态规则及 Port 输入/输出，不是额外运行服务 |

Runtime → Policy 用于 admission、审批命令和恢复协调；Executor → Policy 是每次实际投递的最终授权检查，前者不能替代后者。执行允许凭证只能在 Core 内部产生，不接受外部伪造。

Runtime 是唯一 Journal 写入协调者。Executor 分为准备与投递阶段：准备执行时校验及审批要求，Runtime 原子提交 Intent 和预算预留，再进入 Executor 投递。等待或恢复后须重新检查授权，检查失败时记录拒绝结果，不调用业务工具。

## 5. 执行与失败语义

1. API Adapter 认证 actor；Runtime 验证 Session、去重和执行配置，创建 Run 及可信 ExecutionContext。
2. Runtime 驱动 Loop，收到 RequestModel 后调用 Context Engine，生成覆盖全部实际模型输入的 Snapshot。
3. Runtime 预留模型预算后调用 Gateway；校验完整 Decision，不投递未完成的流式工具参数。
4. RequestInvocation 经 Registry、参数及大小校验、Policy、必要 Approval，形成固定工具版本、规范参数及摘要的调用。
5. Runtime 提交稳定 invocation ID、幂等键、Intent 与预算；Executor 在截止时间和取消边界检查后投递工具。
6. 校验有界 ToolResult，Runtime 提交 Result 并反馈不可信 Observation；下一次模型调用必须重新构建 Snapshot。
7. 最终回答或错误由 Runtime 提交终态，Projector 输出安全事件。

首版单 Loop、每 Run 顺序执行工具。空 capability allowlist 表示全部拒绝。未知工具、非法参数、身份缺失、权限拒绝均不得调用 Adapter。

Run 预算与 Context 输入 token 预算分别管理。模型 usage 不可获得时保留 unknown，不伪造为零；Runtime 仍执行调用次数、deadline 和已知 token 限制。初版不自动重试；重试增加前必须定义 attempt、预算及错误分类。

取消请求不等于已取消；停止新操作并处理已启动操作后才可确认。外部副作用结果未知时记录 unknown_outcome 并等待核对，不伪装为失败重试或已回滚。

审批绑定 actor/tenant/run/invocation、工具版本、参数及资源摘要、策略版本和有效期。批准后再次授权。副作用调用的稳定幂等键由可信执行层生成，不能由模型替换；同 key 不同规范参数拒绝。规范化算法须有版本及固定测试样例。

## 6. Journal、Checkpoint 与公开事件

相互依赖的 RunState/Step/预算/Intent 或 Result/durable events 通过一个原子提交 API 写入，并检查 expected state_version。事实提交成功后才发布对应 durable 公开事件。

Checkpoint 是从事实生成的恢复快照，可落后，不能覆盖较新的 Journal 事实。外部业务效果不参与本地事务；使用稳定幂等键、结果查询及显式人工核对处理提交窗口，不承诺未经证明的 exactly-once。

公开事件采用字段白名单，具有稳定 ID、Run 归属和 durable sequence；临时增量不承诺逐 token 回放。Projector 不写状态。API Adapter 校验读取者权限，负责旧事件名称、SSE 游标与终态兼容映射。断线重连不能重新创建 Run 或重复执行工具。

原始 reasoning、密钥和完整厂商 payload 不进入公开事件、默认日志、Trace 和 Eval。Transcript 与事件、Checkpoint 分开，compaction 不覆盖原历史。

## 7. Memory 与业务边界

Memory Adapter 访问外部 Memory Service；提取、合并、纠正、删除及检索存储归该服务。图中 MEM → BS 表示需要业务事实时经业务服务的授权接口查询，不表示 Core 直接访问 ORM，也不要求 No-op Memory 访问业务服务。

收藏、评分、日历和设置以业务服务为权威；记忆不能覆盖业务事实或授予权限。读取授权、事实可信程度与指令优先级分别表达。外部业务服务在执行工具时继续独立验证资源权限。

### 7.1 多媒体、统一身份、双数据库与 Clean-Slate Backend（2026-10-30 修订）

采用 ADR-0003、ADR-0005–0010、CONTRACTS A.9 与 [执行规范](../../migration/backend-migration.md)。ADR-0004 保留为已被取代的历史决定，不再指导 Anime-only 模型。Identity/User Service 是唯一本地 User/Auth；Harness 只接受服务端构造的 actor/subject/delegation refs。

MediaCatalogService 以稳定内部 ID、外部 (provider, entity_type, external_id)、多语言名称/别名、类型/粒度和关系提供统一公共查询。Work/Edition、Series/Season/Episode、改编分开，未确认跨源身份保留候选，不按相似标题自动合并。用户可创建无外部来源的私有媒体记录。

MediaLibraryService 拥有本地独立收藏状态/个人评分/标签，ProgressService 提供版本化 typed progress（episodic/completion/reading 首批）。SourceAiring/Release、UserMediaPlan、CalendarEvent、ConsumptionActivity 与 ProgressRecord 是独立实体，Calendar 可引用 Plan 但生命周期分开。Memory 不成为公共事实或 Library 的 owner。逻辑服务可合并实现，边界与 ACL 不合并。

Provider Registry 在 Backend，Import/Lookup（Search/Detail 可选）/Account Connector 显式注册配置。首批 Bangumi Archive+API、TMDB 在线电影/电视、Open Library 在线 Work/Edition 按各自鉴权/使用/存储/缓存/署名策略接入；其他 Provider 为预留或需核实状态，不要求全体上线。新增来源/类型不修改 Core，不强制增加来源专用 MCP 工具。

方案 C = 外部镜像 + 本地独立状态 + 授权选择性双向同步。Bangumi 首版支持首次导入/字段回写，local/remote/base 冲突默认待确认，远端删除/失败不删本地状态，unknown 先核对且不换 key 重做；其他首批来源无需账户 Connector。

SQLite 与 PostgreSQL 是正式业务后端，由配置显式单选；分别维护 migration set 与真实 Repository Contract/集成验证，不双写，也不因切换配置自动迁移。当前已知旧 worktree/数据库仍属测试数据，不读取、不导入、不改动；Batch11-F 为另行指定/核实的真实快照提供一次性只读 importer，临时 crosswalk/quarantine 不进入 runtime。A2 冻结身份/双方言/导入/日历契约，B/C 可并行，D 实现镜像/同步，E 验双方言服务部署，F 执行经授权的一次性迁移。

## 8. 三阶段实施与验收

完整工作包、文件、命令和门禁见 [Batch01–16 计划](../plans/2026-10-28-harness-rebuild-batch01-16.md)。

| 阶段 | 批次 | 目标 | 完成标准 |
|---|---|---|---|
| 第一阶段 | Batch01–Batch10 | 完整、独立可运行的 Harness | 不安装 OtakuNeko 或前端，通用 CLI/API 能运行合成读写、审批、恢复、事件和模型任务，G1 通过 |
| 第二阶段 | Batch11–Batch13 | 原后端 Service / Infrastructure 整理及标准 MCP | G2-S：无 Core/前端，业务 HTTP/MCP 独立验收；G2-H：Harness 集成验收；两者通过为完整 G2 |
| 第三阶段 | Batch14–Batch16 | 前端直接迁移新 API、部署切换和交接 | Local/Remote Auth 与新业务闭环、旧端点下线、回滚及双方言/迁移矩阵通过，G3 通过 |

第一阶段必须完成持久化、恢复、审批、幂等、unknown_outcome、完整 Context/Compaction、真实模型 Adapter、安全观测和通用运行入口。初始离线闭环只是中间 Batch，不能当成第一阶段全部完成。合成写工具提供独立效果账本和故障注入，无需实际业务。

Session/Transcript 与可信身份装配使用通用应用服务；Host 负责配置、CLI 和控制 API，不依赖业务登录或旧前端事件格式。所有业务实例、业务工具和前端特定兼容放在第二、三阶段。Memory Reader 的 Fake/No-op 满足第一阶段边界验证，外部 Memory Service 生命周期不阻塞内核完成。

第二阶段在当前重建 worktree 按多媒体目标重建 Service/Infrastructure，以旧代码行为/API/权限为参考，采用全新 Schema；DTO、资源授权及所有权独立。HTTP/MCP 复用同一 Service，Infrastructure 容纳 Repository/Provider/缓存/认证/任务，不直接暴露私有表、SQL 或 Repository 为模型工具。

第一、二阶段可并行：业务服务与 MCP Server 以[独立业务 MCP 接口约定](../../compatibility/mcp-contract.md)为边界，直接支持标准客户端，不依赖 Harness 的 Run/Invocation/Approval 类型。Batch11 及 Batch12/13 业务部分不等待 G1；Batch12/13 的 Harness Adapter、Memory Reader、Host 联调在 G1 与 G2-S 就绪后汇合。G2-S 可单独交付，完整 G2 仍需 G2-H，不把独立服务的验收当成 Core 集成证据。

独立 MCP 与后续 Harness 接入路径：
~~~text
Claude Code / Cursor / SDK Client → OtakuNeko MCP Server → Business Service → Infrastructure
Harness Executor → 外部 MCP Tool Adapter → 同一 MCP Server
~~~

MCP SDK 只在 Core 外，工具目录与 effect/risk 元数据由可信配置审核固定，远端工具描述及提示不授予权限。服务端认证和资源 ACL 独立执行。MCP 传输不改变审批/幂等/未知结果语义，取消不能假定已回滚业务效果。原架构图的 Tool Adapter 节点包含这一实现。

协议采用标准 Streamable HTTP、版本/能力协商与 Tools，兼容目标及认证/工具契约在独立约定中维护。业务端不要求 Core 审批凭据；需人工批准的工具在缺少独立可信批准机制时保持关闭。Harness 接入保留自身 Policy/Approval、Journal Intent 和 Batch06–07 门禁。

业务 Memory 置于第二阶段 Service/Infrastructure，Core 仅经 Reader 查询；显式记忆纠正/删除、scope 过滤和业务事实归属有集成验收，自动提取默认关闭，独立 Worker 不阻塞 Loop。

第三阶段的两条应用路径：
~~~text
普通 UI CRUD → HTTP API → Business Service → Infrastructure
Agent 任务 → Application/API → Harness → MCP → Business Service → Infrastructure
~~~

Batch14 修改前端认证、数据模型和 API Client，直接接入 Local Single User/Remote Auth、Session、Identity、Media/Library/Progress/Plan/Calendar、SSE、结果卡片、审批交互、新系统历史、取消/重连及普通 API 路由。Event Projector 输出通用安全事件；前端迁移新契约，不建设 Legacy API Adapter。旧 Token/Session/Thread/Run 不导入。

旧 API/前端调用清单只用于审计用户意图与字段语义，不形成服务端兼容承诺。新 UI 使用内部 `media_id`；源链接使用 provider 三元组。Batch14 在新 API cutover release 下线旧 `/auth/login`、旧 Schedule DTO/路由和旧 SSE 投影；不提供延长期兼容窗口。Batch15/16 分别核对来源策略、双方言 Schema 升级/备份、一次性 snapshot importer/quarantine、同步核对和 Harness owner。

每批记录实际命令、退出码及功能/合同/安全/架构 PASS/FAIL/NOT RUN。真实模型和实际隔离业务实例有单独验收；缺少外部条件不能用 Fake 结果宣称完成。首发单 Worker，不承诺分布式或未经证明的 exactly-once；生产操作需另外明确授权。

## 9. 设计核对

用户图保留，Port 协作箭头不等于源码依赖；Session 实体层级与 Runtime/Loop 职责分开；Observation 与公开事件分别服务模型决策及外部消费者。第一阶段独立 Harness、第二阶段业务与 MCP、第三阶段前端的界限明确，实际实现状态以批次报告为准。

本轮同步设计、计划及迁移入口，历史版本只读归档；未实施代码、修改前端或原工作区、提交 Git 或部署生产。
