# Harness Core 重建设计

日期：2026-10-28

状态：用户已选定架构图；本文将其整理为可审查设计，新增语义待用户审阅。尚未实现。

## 1. 设计依据与范围

以本轮用户提供的架构图为设计方向。用户已明确不再以原始四份基线约束此次重建设计；历史文档保留，不能据其声称新实现已完成。本文不自动更新原 ARCHITECTURE、CONTRACTS、ADR 或迁移批次。

保留现有前端代码，由 Application / API Adapter 承担认证、HTTP/SSE 和现有前端协议兼容。Core 业务无关，使用 Python 实现。原 OtakuNeko 工作目录只读；不复制旧 Harness，不自动提交 Git，不清理现有改动。

## 2. 用户选定的目标结构

```mermaid
flowchart TB
    UI["OtakuNeko Frontend<br/>保持现有代码不变"]
    API["Application / API Adapter<br/>认证 · HTTP/SSE · 前端兼容"]
    BS["OtakuNeko Business Services<br/>动漫 · 收藏 · 日历 · 设置"]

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

## 8. 实现顺序与验收

第一阶段：最小包、Contracts、实际消费者和 Fakes；实现 Runtime + Loop + Context + Gateway + Registry/Policy/Executor + InMemory Journal/Projector 的离线闭环。No-op/Fake Memory，不实现自动压缩、真实审批或外部写入；遇到超限显式拒绝，要求审批的调用返回明确不支持，不允许绕过。

第二阶段：事务 Journal、Checkpoint 恢复、审批、未知结果核对、compaction 和 Memory Service Adapter；通过崩溃、重启、重复恢复与越权测试后才可接真实写工具。

第三阶段：真实模型和只读业务工具、API 前端兼容，随后逐能力开放写工具。现有前端协议的具体事件映射必须通过只读 characterization 和合成数据合同测试确定，不能据图假设已兼容。

每阶段报告实际命令和退出码；功能、合同、安全及依赖边界分别记录 PASS/FAIL/NOT RUN。离线测试禁止真实网络、付费模型、生产数据库和真实用户数据。InMemory 不宣称跨进程恢复。

## 9. 本文自检

用户图完整保留；Session 层级与组件职责分开；Port 协作箭头与源码依赖分开；授权双入口的责任明确；Context 与 Run 预算分开；Checkpoint 不作为外部效果证明；前端兼容由 Adapter 验证。本文仅新增设计文件，不变更源代码、旧文档、Git index 或原工作区。