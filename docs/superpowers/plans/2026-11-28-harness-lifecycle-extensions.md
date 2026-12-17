# Harness 生命周期扩展实施路线

沿用 P0–P10 编号和现有定向基线。以 [ADR-0030](../../adr/ADR-0030-harness-lifecycle-extensions.md)、[Lifecycle Extension Contract v1](../../contracts/harness-lifecycle-extensions-v1.md) 和 [迁移与删除清单](../../migration/harness-lifecycle-extensions-migration.md) 为实施输入。P1 冻结后，按以下依赖进入代码批次。

| 阶段 | 生产接入与交付 | 通过条件 |
|---|---|---|
| P0 审计 | 复用 [P0 审计](../../reports/Harness-Lifecycle-Extension-Audit-2026-11-28.md)。 | 保留 119 项定向回归和三个离线探针的历史证据。 |
| P1 设计 | 更新 ADR、契约、本路线、迁移入口及清单。 | 显式记录与权限模式、Context、Stop Hook、事件、恢复的契约变更边界。 |
| P2 生命周期内核 | 在 `backend/src/harness_core/lifecycle/` 提供可信静态注册、匹配与类型化调用；真实 Host Reviewer 装配通过该内核进入 Runtime。 | P2 前采集性能基线。验证作用域、顺序、单例/多实例、超时、取消、隔离、非法注册、重入、版本和观测。替换旧直接调用。 |
| P3 权限与审批 | 在 Registry、Schema、确定性授权后接入 `approval.policy`。复用 `ApprovalReviewer`，改造审批持久化、预算结算、授权详情和安全投影。 | 两种有效 Host 策略证明无需变更主循环。验证冲突、三种权限模式、复验、恢复、预算三态、历史 replay 以及审批面板。 |
| P4 Auto 流式 | 在 `runtime/engine.py` 的真实流协调路径恢复 Auto。READY 提案按权限与持久化终结边界进入评审。 | Auto/Manual 实时文本，主模型提交后才评审；流失败、取消、协议错误、超时、恢复和未知外部效果按既有 owner 处理。移除 Auto 全局关闭流式路径。 |
| P5 Context Contributor | 真实 Host 装配版本化项目背景 Contributor，经过 P2、已有 Context 装配和实际 ModelGateway 入参。 | 验证来源、时效、去重、预算、裁剪和最终请求，覆盖同一调用评估/构建、重放与压缩。现有 ContextProvider、Memory 单次获取。 |
| P6 Pause / Wait / Resume | 已鉴权用户命令与类型化 Hook 建议进入 Runtime 控制路径。抽取 ownership、暂停与等待提交、Checkpoint/恢复编排。 | 区分主动暂停、Hook 暂停及审批、Ask User、子 Run、效果核对。验证各自授权、信号、过期、取消和在途效果。 |
| P7 Completion | 先评审 [ADR-0014](../../adr/ADR-0014-runtime-loop-streaming-control.md) 更新，并接入成功候选提交前触发。 | 通过共享内核返回类型化继续意图，覆盖取消、预算、最大续跑次数、重复候选、恢复、在途效果和终态幂等。 |
| P8 Observability | 在真实调用入口接入 Standard Trace、Debug Payload Capture 和 Trace Integrity。 | 三项子验收全部通过，详见本路线 P8 清单。使用真实边界采集，不以增量拼接冒充完整响应。 |
| P9 Runtime 收敛 | 对照 P1 清单扫生产接线、重复授权/策略逻辑、旧投影、双消费者和临时桥接。 | P2–P8 替换项都已有等价验证和删除证据。版本化旧记录仍可读，同一操作只有一条权威执行路径。 |
| P10 全链路 | 采用真实 Host 装配验证四类新增扩展与合成故障、隐私、恢复及同负载性能。 | 不改 Core 主循环或核心算法；各阶段报告、全链路门禁和性能对照记录齐全。 |

## P2 前性能基线

在 P2 修改生产代码前，从 `backend/` 使用既有 [离线并发基准](../../../backend/benchmarks/concurrency/README.md)。版本标签目录不可覆盖。固定 Fake 负载 B01、B02、B04、B07，覆盖单/多 Run、工具及 SSE。保存 manifest、原始样本、正确性和环境到 `backend/.artifacts/benchmarks/harness-lifecycle`，在 P2 报告登记路径、工作树标识、种子、参数及退出码。

```powershell
uv run --locked python -m benchmarks.concurrency.runner --scenario B01 B02 B04 B07 --concurrency 1 4 16 --warmup 2 --repeat 5 --seed 20261028 --artifacts-root .artifacts/benchmarks/harness-lifecycle --version-tag LifecyclePreP2
uv run --locked python -m benchmarks.concurrency.runner --scenario B01 B02 B04 B07 --concurrency 1 4 16 --warmup 2 --repeat 5 --seed 20261028 --artifacts-root .artifacts/benchmarks/harness-lifecycle --version-tag LifecycleP10
uv run --locked python -m benchmarks.concurrency.runner --artifacts-root .artifacts/benchmarks/harness-lifecycle --compare LifecyclePreP2 LifecycleP10
```

第二、第三条在 P10 执行，报告 p50/p95、错误和隔离计数、调用/事件数量、环境差异与性能退化的解释。基线默认使用无调试正文采集的产品配置；P8 单测启用 Debug Capture 对时延和存储的影响。

## 分阶段实施清单

### P2 生命周期调用

- [x] 以真实 Host 组合为入口，给具体触发点定义不可变注册、类型化调用和可诊断结果。用同一内核验证多匹配排序和单例重叠、配置隔离、重入、权限接口、扩展版本与超时取消。首个实用消费者是当前 Reviewer。（2026-11-29 完成，见 [P2 报告](../../reports/Harness-Lifecycle-Extension-P2.md)）
- [x] 用统一调用替换 Reviewer 的直接等待，保持既有领域审批和持久化行为。移除旧调用分支及装配中同时运行两条路径的可能。
- [x] 跑 `uv run --locked python -m pytest tests/harness/architecture tests/harness/security/test_batch02_dispatch.py tests/harness/contracts/test_context_provider.py -q` 及本批新增注册与路由测试。

### P3–P4 权限、恢复、隐私和流式

- [x] P3 接入 `approval.policy` 与 `approval.review`。为同一 Host 的两种权限策略构造实际调用，验证 `Deny`、强制人工和弃权优先级。复验规范参数摘要、授权、资源、策略/Reviewer 版本和时效；默认不改变旧装配的模式。见 [P3 报告](../../reports/Harness-Lifecycle-Extension-P3.md)。
- [x] P3 用 SQLite 在开始事务前后、Reviewer 实际返回后、结果提交后和工具派发后注入故障。分别验证实际用量、未报告用量的估算和未知调用结果。旧 Checkpoint、旧批准和既有未知效果路径都要回归。
- [x] P3 走 SSE、分页、CLI、恢复及 UI 对应的真实投影做 canary。旧事件重放去除理由，授权审批详情继续给可解释的安全结果。按前端 AGENTS 复跑审批面板测试，删除事件正文回退。
- [x] P4 用支持明确工具块闭合的 Fake Model，验证文本增量早于终结、评审晚于终结和预算提交。模拟流失败、Deadline、取消及重启，验证只有合法进入派发的工具可执行或核对，删除 `auto` 强制非流式分支。（2026-11-29 完成，见 [P4 报告](../../reports/Harness-Lifecycle-Extension-P4.md)）
- [x] 跑 `uv run --locked python -m pytest tests/harness/integration/test_batch05_restart.py tests/harness/security/test_batch02_dispatch.py tests/harness/contracts/test_approval_reviewer_contract.py tests/backend/integration/test_agent_permission_modes.py tests/harness/integration/test_core_v2_early_dispatch.py tests/harness/integration/test_core_v2_inflight_restart.py tests/harness/integration/test_core_v2_budget_restart.py -q` 及本批新增测试。（56 passed）

### P5–P7 Context、暂停与继续执行

- [x] P5 通过真实 Host 为已授权 Profile 注入一个动态项目上下文来源，调用现有 ContextProvider 后通过 P2 未重复调用地获得贡献。以实际 ModelGateway 输入做断言，记录候选、选入、排除、裁剪和请求关联。模拟来源撤销、重复调用、重放和压缩。（2026-11-29 完成，见 [P5 报告](../../reports/Harness-Lifecycle-Extension-P5.md)）
- [x] P6 先提交安全暂停/恢复专项契约，再把真实控制命令和已装配 `run.pause` Hook 接入 Runtime。编排复用覆盖各种等待类型，命令凭证、结果对象与恢复条件各自验证。覆盖取消竞争、在途工具、重复恢复和旧 Checkpoint。（2026-11-29 完成，见 [P6 报告](../../reports/Harness-Lifecycle-Extension-P6.md)）
- [x] P7 先提交 ADR-0014 专项修订，再接入由真实 Host 装配的完成策略。用一次受控续跑和一次正常终态证明触发发生在终态前，覆盖预算、取消、重复检测、限次和故障恢复。（2026-11-29 完成，见 [P7 报告](../../reports/Harness-Lifecycle-Extension-P7.md)）
- [x] 各阶段运行相关 Context、Ask User、Child Run、恢复、预算和架构测试。断言新增实现经 P2 内核执行，并逐项清理已被替换路径。（2026-11-29 由 P9 汇总复核，见 [P9 报告](../../reports/Harness-Lifecycle-Extension-P9.md)）

### P8 观测三项子验收

| 子项 | 生产验证 |
|---|---|
| **Standard Trace** | 在 Host 注册真正的 Journal 诊断 Observer，经 P2 内核从已提交事实消费。断言调用、返回、采纳、拒绝、异常、恢复及因果关系可追踪，重放有去重，消费异常与 Run 状态隔离。 |
| **Debug Payload Capture** | 从实际模型发送、终结响应、Contributor 和工具派发/结算处采集，经显式 Run 启用和受控存储供授权详情读取。分别测试原始 reasoning/凭据 canary、跨租户、权限撤销、过期、大小、失败和保留。可验证截断、脱敏及缺失状态，SSE 继续发布安全元数据。 |
| **Trace Integrity** | 用 Journal、终结事实和受限采集状态验证事件缺口、重复、无终结或恢复事实的操作、关联错误、未获捕获和已到期。损坏注入应输出真实诊断，零 Runtime 状态回写。 |

P8 三项子验收于 2026-11-29 完成，见 [P8 报告](../../reports/Harness-Lifecycle-Extension-P8.md)。

### P9–P10 收敛与验收

- [x] 在 [迁移清单](../../migration/harness-lifecycle-extensions-migration.md) 逐项记录生产路径证据、等价测试、删除证据和历史兼容测试。（2026-11-29 复核，见 [P9 报告](../../reports/Harness-Lifecycle-Extension-P9.md)）
- [x] 在已接入生产路径的 Host 测试装配中追加 Approval Policy、Context Contributor、Completion Hook、Observer。通过同一套内核走认证、路由、调度和投影。保持 Core 主循环、ContextBuilder 选择算法、既有 Runtime 状态机与事务路径的实现无需额外修改。（2026-11-29 完成，见 [P9 报告](../../reports/Harness-Lifecycle-Extension-P9.md)）
- [x] 覆盖非法注册、结果冲突、异常、超时、取消、递归、配置隔离、版本变化、恢复、权限撤销和持久化故障。架构测试约束 Hook 对 Runtime、私有 Journal 及其他 Run 上下文的依赖或访问。（2026-11-29 完成，见 [P9 报告](../../reports/Harness-Lifecycle-Extension-P9.md)）
- [x] 按 P2 前的冻结负载完成 P10 基准及比较，保存阶段实测报告。（2026-11-29 完成，见 [P10 报告](../../reports/Harness-Lifecycle-Extension-P10.md)）

## 每阶段门禁

在 `backend/` 显式确认当前目录，先 `uv sync --locked`，用 `uv run --locked python` 确认解释器位于 `backend/.venv`。定向 pytest 使用 `backend/.artifacts` 逐次独立临时目录，运行功能、合同、安全、架构及适用的 Ruff、mypy、构建和统一兼容门禁。阶段报告记录命令、退出码和 PASS/FAIL/NOT RUN。

离线用 Fake Provider、Tool、Memory 和故障注入验证真实 Runtime、Host composition 和应用入口。只有接口、未接线实现或独立 Fake 通过的阶段不能验收。P2–P8 当批提交等价证据和对应路径清理，P9 执行跨阶段复核，历史记录通过兼容读取或明确迁移处理。Inspector UI、外部脚本 Hook、动态插件发现和第三方生态另行立项。
