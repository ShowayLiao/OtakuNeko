# ADR-0035 Harness Run Inspector 的只读观测边界

- 状态：Accepted（2026-12-07）；RI0–RI10 已实现并验收（后端 `harness_host/run_inspector*.py`、`otakuneko_backend/agent_inspector_api.py` 与独立 `run-inspector/` 前端）。RI1 候选 DTO 已按 [Inspector Trace Contract v1](../contracts/harness-run-inspector-trace-v1.md) 冻结；词表经 FIX-A1 统一（`RunSummary.execution_state` 取 Journal RunStatus 原值，`TraceOperation.execution_state` 使用操作词表），契约 L16/L62 与之一致。
- 日期 2026-12-01。
- 依据 [ADR-0001](ADR-0001.md)、[ADR-0030](ADR-0030-harness-lifecycle-extensions.md)、[Lifecycle Contract v1 §6](../contracts/harness-lifecycle-extensions-v1.md#6-observability)、[ADR-0033](ADR-0033-unified-context-contribution.md)、[RI0 观测审计](../reports/Harness-Run-Inspector-RI0.md)。
- 交付接口 [Inspector Trace Contract v1](../contracts/harness-run-inspector-trace-v1.md)，实施顺序见 [RI0–RI10](../superpowers/plans/2026-12-01-harness-run-inspector.md)。

## 背景

生产 Browser Agent 已将 Run 状态、Step、事件和部分因果标识持久化到 SQLite Journal。聊天 SSE 同时发布耐久事件、文本或进度预览，并面向聊天客户端投影正文。Application Outbox 服务运行状态和结果可读性。P8 提供通用 Host 可注入的 Observer 和 Debug Capture，浏览器生产装配未启用两者。现有 Observer 缓存和 Hook 诊断会被淘汰，现有模型请求样本取自 Runtime 内部消息，均不足以支撑长期回放或证明传输。

## 决策

1. Host Inspector Service 以 Journal 的已提交 RunState、Step、事件和显式关联为准，通过只读 reader 一致切面读取，再投影为 Inspector DTO。Core 保留状态机、预算、授权、调度、Journal 和恢复所有权。Inspector 在 Host/Application 边界装配；执行状态读取路径避开可能触发 Transcript repair 的入口。API 只提供 GET，并复用 Browser Agent 身份与 Run 所有权规则。
2. 复用 EventProjector 和已有事件语义作为输入，加一层 Inspector 字段白名单。已知事件投影成可审计的安全元数据。未知事件仍占据游标位置，只携带最小安全外壳。Graph、Sequence 和 Trace 使用同一证据映射。共享 trace_id 和时间相邻只用于分组或排列。可证实的调用与回应方向来自实际边界及类型化关联字段。
3. Run 列表可借 Application Outbox 接收失效提示，全量和增量分别保持各自的游标域。选中 Run 使用 Journal 一致切面、带界限的分批读取及 per-Run SSE 追赶。优先复用轮询框架。Observer 信号可作为低延迟唤醒，掉信号后仍能从 Journal 补齐。Inspector 不依赖或改造 Runtime 的提交后同步观察者扇出。
4. RI2 优先交付 durable-only 投影和健康检查。独立 Hook 调用、实际传输阶段和每个工具 attempt 只有拿到明确的稳定身份和边界证据后才开放完整展示。新增安全元数据优先挂在最接近边界的既有生产代码上，随现有权威事实提交。仅用于在线的信号标注非耐久；对必需的历史细粒度盲区，先修订事件映射和兼容规则，再引入由现有 owner 提交的最小 Journal 元数据。额外的诊断缓冲、内容保留或传输通道不得授予执行权或参与恢复。
5. Debug Capture 独立于执行事实。可信 Host 设定是否启用、Run 范围和保留策略。详情逐请求验证当前身份、环境、独立调试权限、租户、Run/Session 和来源 ACL，对自由文本及附件默认采取字段级最小披露。实际模型请求在 Adapter 构造供应商载荷并交给传输层的边界采集，响应取自验证过的终结结果。传输交接、流确认、请求失败和调用终结分别表述。若没有可用于捕获的授权、格式或关联，保留可诊断状态。载荷访问只写安全审计记录，运行状态与控制流程保持只读。
6. RI1 以 [Trace Contract](../contracts/harness-run-inspector-trace-v1.md) 冻结 DTO、关键状态、授权及传输语义。现阶段面向 Browser Agent 中可按 Session 授权的 Run。子 Run 详情需要可验证的读取授权；无 Session 的任务、独立推理、后台标题生成由后续专门定义 owner 与模型边界。旧历史采用能力降级，回放仅渲染已有证据。
7. Inspector UI 位于仓库根目录 `run-inspector/`，与 `frontend/`、`backend/` 并列，独立开发、测试和构建。浏览器入口为 `/run-inspector/`，由受信任的同源入口提供静态资源，数据走现有身份边界下的 Inspector API。应用自有布局、主题映射、SSE 客户端和 Trace Store，沿用 OtakuNeko 的视觉基准。RI9 的聊天深链仅携带 Run 和 Session 定位信息，访问权限由后端重新校验。

## 取舍

| 方案 | 结果 |
| --- | --- |
| Journal 读侧投影 + 独立受控载荷 | 采用。现有 Journal 提供历史、事务提交与稳定 per-Run 序列。Host 负责一致切面、隐私、补齐与限额。 |
| 把聊天 SSE 或 Application Outbox 直接作为 Inspector 事件源 | 聊天流包含预览与正文，Outbox 缺少操作事实且过滤后序号稀疏。复用身份、解析和轮询机制，保持各自的数据契约。 |
| 把 Observer 缓存或新 Trace 存储作为事件源 | 无法覆盖进程中断、提交与投递之间的间隙，额外持久源会增加一致性责任。Observer 保持可选的诊断消费者。 |

## 验收与后续约束

- 生产入口集成使用隔离存储与合成依赖。Graph 的每条边、Sequence 的每个可点击消息、Trace 的每个时间端点均能定位证据。
- 证实无 Journal/Transcript/Run 状态写入、无 Hook 或工具重新执行，验证事务回滚、断流补齐、切换身份、历史脱敏及授权撤销。
- 最小事件修订限于实际缺口，并为旧历史、并发恢复和性能给出证据。独立 launch gate 记录 RI10 故障注入与测量结果。

## V2 修订（2026-12-04）

- 回放/冻结前缀是 Host 从授权 Journal 前缀做的只读重算，绝不读取当前 RunState；重算窗口有界（当前 10 000 事件），无法证明时以 `409 snapshot_required` 失败关闭，不返回截断投影。
- Run 列表搜索为 owner 作用域内的 keyset 分页，过滤条件规范化后绑定进游标；`q` 仅匹配 run_id/session_id 子串，直到存在受信 summary 索引。正文、原始输入与未授权字段永不进入列表索引或 URL。
- Capture 正文不得伪造：失败采集无正文并返回 `capture_unavailable`；策略关闭的采集点只产生宿主聚合计数，不生成 Run fact 或可枚举 descriptor。
- 子 Run 生命周期当前只有耐久的 parent/child 引用；`child_run_requested/completed` 未进入安全事件白名单，因此 Graph/Sequence 暂不生成子 Run 操作或关系。后续最小 Contract 修订只增加 `child_run_id`、状态枚举与深度等安全字段，并沿用既有子 Run ACL。
- 词表修订（2026-12-07，FIX-A1）：`RunSummary.execution_state` 固定取 Journal RunStatus 原值（`run_inspector.py` 的 RunSummary 与 `RunList` 筛选同源；契约 L16/L62），`TraceOperation.execution_state` 使用操作词表（`intent_recorded/started/…`；契约 L24），两套词表不互换。`quality` 等归因字段沿用契约 `attribution` 扩展的临时兼容（B03-4，待 Contract 正式扩展收敛）。
