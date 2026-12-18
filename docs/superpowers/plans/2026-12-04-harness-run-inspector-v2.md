# Harness Run Inspector V2 实施计划

> 从现有 RI0–RI10 基线上增量实施。V2-0 至 V2-9 是本计划的工作包。复选框记录实施进度，验收结果写入 `docs/reports/`。本文件仅定义实施工作，批准实施后按顺序推进到 V2-9。

**目标**　交付一个可用于真实 Run 排障的只读工作台。用户能从慢调用或失败入手，查看详情、定位上下游和实际交互、打开 Journal 证据，并逐步回放到当时的状态。

**架构**　保留独立 `run-inspector/`、既有同源入口、Journal、鉴权、SSE 和 Host 读侧投影。四个视图共享运行切面和选择状态，每个视图管理自己的视口。只有当前事实无法满足验收时才增加观测字段，授权与采集政策继续由可信 Host 管理。

**技术栈**　React、TypeScript、Vite、Zustand、React Flow、ELK、现有 Python Host 与 SQLite Journal。Sequence 和 Trace 使用现有 frontend 技术栈实现。

## 基线与取舍

- 执行每个工作包前核对 [ARCHITECTURE.md](../../../ARCHITECTURE.md)、[CONTRACTS.md](../../../CONTRACTS.md)、[ADR-0001](../../adr/ADR-0001.md)、[MIGRATION.md](../../migration/MIGRATION.md) 和本节适用任务。仓库迁移批次沿用 [Batch01–16](2026-10-28-harness-rebuild-batch01-16.md)。Inspector 依据 [RI0–RI10 计划](2026-12-01-harness-run-inspector.md)、[RI10 报告](../../reports/Harness-Run-Inspector-RI10.md)、[Trace Contract v1](../../contracts/harness-run-inspector-trace-v1.md) 及候选 [ADR-0035](../../adr/ADR-0035-harness-run-inspector.md)。
- V2-1 至 V2-3 先修时间域、回放前缀和关系，V2-4 至 V2-7 交付可用工作台。V2-8 补齐高级观测与读取，V2-9 验收全部承诺。演示 UI 使用合成数据，发布产物使用真实同源 API。交付 V2 时主入口保持 `/run-inspector/`。
- 涉及回放语义、证据字段、摘要披露、正文保留或子 Run 读取规则时，先提出最小 Contract/ADR 修订与兼容样例。普通 UI 和已契约化的修复继续推进。现场发现可恢复问题时当批修复并定向回归。执行权、审批语义、工具调度和 Journal 权威事实由原所有者管理。
- 原方案中的 Critical Path、旧横向 Sequence、Run 列表父子树和 Graph 下方可选 Events 抽屉列为增强项。首版包含 Events 主视图、授权子 Run 入口和纵向 Sequence。分享使用授权深链，访客仍需现有身份和资源权限。旧 Run 按已有证据显示，缺失字段有明确状态。
- 本计划使用 80 秒 Run、46.1 秒工具、失败工具及缺失时间 Context 作回归样本。示意图中的操作名、调用计数、用户请求和摘要仅用于测试。

## 文件落点

| 位置 | 职责 |
| --- | --- |
| `run-inspector/src/App.tsx`、`styles.css`、`components/{Toolbar,RunList,ReplayBar,HealthPanel}.tsx` | 工作台布局、Run 摘要、运行列表、技术详情、回放与健康提示 |
| `run-inspector/src/types.ts`、`urlState.ts`、`stores/{inspectorStore,traceReducer}.ts`、`lib/healthJump.ts` | 选择、可见切面、SSE 接续、导航、视口、深链 |
| `run-inspector/src/graph/{graphProjection,layout}.ts`、`components/{GraphView,GraphTextView}.tsx` | 有证据的关系、Round 布局和文本等价内容 |
| `run-inspector/src/sequence/sequenceModel.ts`、`components/SequenceView.tsx` | 按 Journal 顺序生成交互并呈现纵向 UML 图 |
| `run-inspector/src/trace/traceModel.ts`、`components/TraceWaterfall.tsx` | 真实时间域、区间和统计、瀑布图与表格 |
| `run-inspector/src/components/{EventsView,EvidencePanel}.tsx` | 事件检查、统一详情、按需正文。V2-6 新增 `components/PayloadViewer.tsx` |
| `run-inspector/src/api/{contract,inspector,fixtures,defaultApi}.ts` | DTO、只读读取及 SSE、隔离测试数据和生产模式 |
| `backend/src/harness_host/{run_inspector,run_inspector_contract,debug_capture}.py`、`backend/src/harness_adapters/state/inspector_reads.py`、`backend/src/otakuneko_backend/agent_inspector_api.py` | 授权切面、版本化只读投影、受控 Payload、读取接口 |
| `backend/tests/backend/integration/test_http_run_inspector*.py`、`test_http_inspector_faults.py`、`backend/tests/harness/integration/test_run_inspector*.py` | 已有合同、故障、鉴权和导出用例的扩展位置 |
| `frontend/e2e/run-inspector.spec.ts`、`frontend/playwright.inspector.config.ts`、`backend/tests/backend/support/inspector_browser_app.py` | V2-9 新增的隔离浏览器用例、独立配置及测试后端入口。使用 `frontend/server.mjs` 的现有同源静态和 API 代理接线 |
| `docs/contracts/harness-run-inspector-trace-v1.md`、`docs/adr/ADR-0035-harness-run-inspector.md`、`docs/reports/Harness-Run-Inspector-V2.md` | 契约修订和最终报告。每个工作包的实际命令、退出码、证据、遗留问题均附在报告中 |

## V2-0 固化基线与验收数据

- [ ] 核对当前工作树、Inspector 入口、API DTO、测试和 RI10 报告，保存一份工作区版本与实际测试清单。记录相关未提交文件的归属，保留现有工作。用下面的命令重新核对类型和全部现有前端用例。
- [ ] 在 `run-inspector/src/test/factories.ts` 和 `src/api/fixtures.ts` 补最小确定性样本。覆盖短调用、46.1 秒工具、80 秒终态、缺起止时间、晚到终态/正文、跨页与 SSE 重复/缺口、失败与重试、并发与同批串行、等待与恢复、压缩、授权和未授权子 Run。
- [ ] 在 V2 报告记录数据支持矩阵。逐项标明 Run 标题、Token、上下文来源、实际请求/响应、工具调用、并发、重试、Hook、子 Run 的生产者、关联 ID、授权、时间口径和回放能力。相邻事件仅可排序。运行中的浏览器验收使用本地隔离后端和合成依赖。

```powershell
pnpm --dir run-inspector typecheck
pnpm --dir run-inspector test
```

**验收**　每项都能指向生产代码、契约或可重放的合成证据。旧报告与当前实现的差异已记录。前一轮评估的 114 项仅作比较基线。

## V2-1 修复时间域与时间证据

- [ ] 扩展 `run-inspector/src/trace/traceModel.test.ts`。案例断言同一个 80 秒终态 Run 在 80 秒、1 小时后读取时横轴一致。无填充的逻辑轴上 46.1 秒占 57.625%。无时点的 Context 无横轴坐标。异常反向端点有可定位的 clock-skew 提示，缺端点的终态操作不会被延长到观察时点。
- [ ] 在 `traceModel.ts` 给行明确的区间、开放区间、里程碑、不完整区间、Untimed 分类。终态使用有证据的 Run 开始/结束。缺 Run 边界时取可见事实范围并注明范围不完整。实时开放区间以服务端确认的可见时点为界，断线保持最后确认位置。单个真实点的视觉宽度和时长分开计算。
- [ ] 在 `TraceWaterfall.tsx` 消费同一时间模型的坐标与时间单位。主轴相对 Run 开始，绝对时间进 tooltip、详情和文本表格。工具 intent→settlement 的 Journal 区间与执行器 `latency_ms` 分别标注。V2-7 在这个模型上加性能交互。

```powershell
pnpm --dir run-inspector test src/trace/traceModel.test.ts src/components/views.test.tsx
```

**验收**　断言先复现失真，再通过。终态横轴稳定、相同轨道和刻度、真实比例、无时间操作独立展示。

## V2-2 修复冻结与回放的一致切面

- [ ] 扩展 `run-inspector/src/stores/traceReducer.test.ts`、`src/components/ri9.test.tsx`、`backend/tests/backend/integration/test_http_inspector_faults.py` 和 `test_http_run_inspector_export.py`。构造 `#1` 工具开始、`#2` 工具失败及受控正文到达、`#3` Run 终态。断言冻结在 `#1` 时该工具保持开始状态，未来事件、关系、错误、结束时点、Payload slot、统计与 Health issue 均不可见，且冻结中收到 `#2`/`#3` 仍成立。
- [ ] 先修订 Trace Contract 的历史切面、导出、保留缺口和迟到正文语义。使用 Host 的同一投影器从授权前缀重算，并为 snapshot/export 定义可选十进制 `through`，沿用既有分页 token 固定上界与身份绑定。历史读侧只采纳前缀内不可变事实，当前 RunState 或 Step 无历史证明时显示 unknown。超范围、保留变化、过期 token 与撤权按契约返回。以下接口形状为实施目标。

```text
GET …/inspector/snapshot?through=1
GET …/inspector/export?through=1
可见 Event.sequence、EvidenceRef.sequence 和 EvidenceRef.through_sequence 均 ≤ 1
只有能够证明在该前缀可见、且当前仍获授权的正文引用可以进入详情
```

- [ ] 在 `inspectorStore.ts` 单独维护实时摄入与当前可见切面，按身份、Session、Run、前缀和请求代次丢弃过期响应。首次 Freeze 固定最后连续已应用的位置。步进、首尾和滑块只选耐久序号并限制在可验证覆盖范围。断线仍以连续已应用 cursor 接续。退出回放先复核服务端水位再切回实时。Health 与跨视图定位保持冻结，越界目标提示并提供显式返回最新位置。
- [ ] 让四视图、Run Header、详情、筛选、Health 和导出同用可见切面。实时连接及最新水位可作为独立连接提示。冻结与 Follow live 分开，切换视图不会改变两者。服务端导出统一清除受控正文、访问令牌、内部身份字段和瞬时信号，并附实际覆盖与截断标记。

```powershell
pnpm --dir run-inspector test src/stores/traceReducer.test.ts src/stores/inspectorStore.test.ts src/components/ri9.test.tsx src/api/httpInspector.test.ts
# 后端在完成下方 uv 环境检查后执行
uv run --locked python -m pytest tests/backend/integration/test_http_inspector_faults.py tests/backend/integration/test_http_run_inspector_export.py -q
```

**验收**　冻结、实时接续、保留截断、会话删除、权限撤销、身份切换及授权范围导出均有可重复用例。API 回放不产生 Runtime 命令、模型调用、工具派发或 Journal 写入。

## V2-3 统一关系、Round 身份和跨视图目标

- [ ] 在 `graph/graph.test.ts`、`sequence/sequenceModel.test.ts` 和 Host 投影用例写回归。同轮两个工具的顺序或相邻轮次不能推出并发或数据流。同名工具不同 invocation 保持独立。缺端点或证据时不生成箭头。已有 `context_input` 的服务端引用方向与 UI 数据流箭头方向分别测试。
- [ ] 移除 `GraphView.tsx` 的 `contextCarryEdges`。由 `graphProjection.ts` 和 `sequenceModel.ts` 读取统一的关系类别映射与证据依据。关系类别为 Data flow 或 Control flow，依据为 observed 或 derived。每条派生关系需要可追溯输入、固定推导规则和独立标识。已有模型提议、结果、Context 纳入和传输交接按各自证据显示。若需在线路层新增字段，在契约中定义旧字段和无法确定状态的兼容规则。
- [ ] 在 `types.ts` 为 operation、relation、interaction、event、payload 定义稳定选择目标。选择身份包含 Run 作用域，保留现有深链兼容。以有证据的模型调用或 Step 作为 Round 锚点。模型调用、Invocation、子 Run 引用分别保留各自 ID，审批、等待、压缩、Hook 只在有可验证归属时加入该组。
- [ ] 修改 `lib/healthJump.ts` 和 Store，统一计算目标在 Graph、Sequence、Trace、Events 中的定位。支持定位到唯一证据或列出多个可验证候选。目标被折叠时展开所在组，被筛选时提示如何显示，目标缺失时保留 Selection 并说明原因。

```powershell
pnpm --dir run-inspector test src/graph/graph.test.ts src/sequence/sequenceModel.test.ts src/lib/healthJump.test.ts src/urlState.test.ts
```

**验收**　关系详情显示 Source、Target、Kind、Category、Basis、关联 ID 和 Evidence。选择关系可定位端点。相邻、同名、同 trace_id 的事实均通过反例测试。

## V2-4 三栏工作台与视口交互

- [ ] 改造 `App.tsx`、`styles.css`、`Toolbar.tsx` 和 `RunList.tsx`。顶部放连接和 Health、导出、分享。Run Header 集中状态、当前 Round、耗时、模型/工具次数和异常数。覆盖不完整时统计标注范围。高级详情折叠完整 ID、Cursor、Snapshot Version 与 Watermark，支持查看和复制。Workspace 默认打开 Graph，显式深链和已保存的当前视图继续生效。
- [ ] 宽屏左右栏可用指针和键盘拖调、折叠和恢复，初始建议左 240 px、右 360 px，保留中央画布最小空间。窄屏使用抽屉，具备关闭、焦点回收和可滚动正文。全屏聚焦当前视图。移除左栏常驻 Events 的挂载，将事件交互归入主视图。复用深色主题 Token，类型色和状态色独立，同时保留图标与文本。
- [ ] Run Sidebar 增加刷新、状态/时间筛选及 Run ID、Session ID、已授权摘要搜索。V2-4 支持列表游标“加载更多”和已加载范围提示。只有服务端全量筛选可用时才承诺全量搜索。无可信标题时显示短 ID。
- [ ] 在现有 Store 分开保存观察连接、冻结前缀、Follow live、Selection、每个视图的缩放/展开/滚动。用户拖画布、查看历史、跳转错误时暂停视口跟随，实时摄入继续。恢复跟随由明确操作触发，同时有多个活动目标时定位一组。视图切换保持原选中目标与视口，显式定位或深链在视图和异步布局就绪后执行。切换 Run 或身份后清除旧选择、请求和数据。
- [ ] 在 `src/components/views.test.tsx`、`src/components/ri9.test.tsx` 和 Store 测试覆盖视口恢复、折叠状态、统计不串 Run、键盘操作、跟随暂停和继续、慢请求返回时切 Run。

```powershell
pnpm --dir run-inspector test src/components/views.test.tsx src/components/ri9.test.tsx src/stores/inspectorStore.test.ts src/urlState.test.ts
```

**验收**　桌面三栏与窄屏抽屉可操作。脱离跟随后仍接收 SSE，恢复跟随按活动组定位。History、Freeze、Follow live、Selection 各自保留正确状态。

## V2-5 Graph 与纵向 Sequence

- [ ] 在 `graphProjection.ts`、`layout.ts` 和 `GraphView.tsx` 继续复用 React Flow 与 ELK。Round 纵向按事实排序，Context→Model 位于主干，工具按容量横向排列或折行。用明确关系安放审批、等待、压缩、Hook、子 Run。历史 Round 默认折叠，活跃和异常 Round 展开。增量按拓扑及布局尺寸变化重新布局，非布局更新保留历史位置和视口。保留文本与布局失败回退。
- [ ] Graph 提供 Compact、Standard、Detailed，逐级展示状态、耗时、Token、调用数量、允许的输入输出和错误摘要。提供缩放、Fit、Minimap、关系过滤、重新布局、展开/折叠全部、按 Round 和异常跳转、聚焦选中和最新节点。节点高亮直接上下游，选中关系高亮端点。观察关系和派生关系按图例区分，边可用键盘与点击检查。
- [ ] 用 `sequenceModel.ts` 从 durable sequence 生成横向参与者、纵向消息、激活条和 Round；`SequenceView.tsx` 渲染固定参与者标题、横向滚动和可伸缩的消息层。参与者按有证据的 Runtime、Context、Model、Executor、自动 Reviewer、User、Hook、Subagent 动态出现。多个同名 invocation 可拆临时轨道，大批工具可折叠成批次组。
- [ ] Sequence 支持请求实线、返回虚线、异常返回，另用文本/图标标记依据。依据足够时渲染 PAR、审批、WAIT、Resume、LOOP/Round、实际 ALT 分支及授权子 Run REF。重试使用各自 attempt 标识。提供搜索、参与者过滤、适应宽度、缩放、Round 折叠、上一条/下一条交互与异常导航。箭头选 relation/interaction，激活条选 operation，事件标记选 event。
- [ ] 定向测试同轮串行与证实并发、箭头方向、重复工具、失败返回、无时间交互、有权/无权 REF、筛选后定位和 240 节点图。浏览器检查参与者标题与轨道对齐，长标签和横向滚动下保持可读。

```powershell
pnpm --dir run-inspector test src/graph/graph.test.ts src/sequence/sequenceModel.test.ts src/components/views.test.tsx
```

**验收**　不手动移动节点即可阅读完整关系。纵向图明确展示调用、返回、等待和实际并发，箭头可进入详情和原始安全证据。未得到证据的高级内容按 V2-8 补齐或在旧历史明确降级。

## V2-6 统一详情、Payload 和 Events

- [ ] 复用 `EvidencePanel.tsx` 为统一详情入口。Operation 提供 Overview/Input/Output/Error/Evidence，显示适用的时间、状态、调用/尝试 ID。模型输入按来源分类，Context 显示来源、预算、Token、截断与压缩依据，Tool 显示参数、结果、错误和真实重试。Relation/Interaction 显示端点、依据、请求或返回及证据。Event 提供 Overview、安全事件 JSON 和 Evidence。各详情提供可验证的跨视图定位。
- [ ] 在 `PayloadViewer.tsx` 使用权威 descriptor 和正文响应，按进入具体标签或明确点击加载正文。用状态模型分别显示 Available、Empty、Not recorded、Unavailable、Loading，以及可同时存在的 Redacted/Truncated。Expired、Revoked 与 Forbidden 使用服务端安全错误语义。删除为未知 slot 预填 available/kind 的逻辑。解析后的 JSON 支持树、展开/折叠、格式化、原样文本、内容搜索和复制。Markdown 按安全渲染规则禁用原始 HTML 和自动远程请求。大正文支持扩展与全屏。切 Run、身份、前缀或离开正文时中止并清除旧正文。
- [ ] 在 `EventsView.tsx` 用 Journal 序号排序，保留服务端安全投影的名称和数据。支持名称、允许字段和关联 ID 搜索，类型、异常、操作、Round、序号范围过滤，实时跟随，复制安全 JSON、已授权范围导出及定位。采用现有事件分页配合窗口化或分页渲染。显示覆盖范围与保留缺口，尚未加载的证据支持在当前授权前缀内读取。
- [ ] 修改 `src/components/views.test.tsx`、`src/api/httpInspector.test.ts` 与 `test_http_run_inspector_payloads.py`，覆盖空内容和缺记录、脱敏与截断同时出现、授权撤销或到期、作用域跨读、旧异步返回、长 JSON、未知事件及安全序号顺序。检查正文仅在授权端点获取，导出与事件查看的正文策略一致。

```powershell
pnpm --dir run-inspector test src/components/views.test.tsx src/api/httpInspector.test.ts
uv run --locked python -m pytest tests/backend/integration/test_http_run_inspector_payloads.py tests/harness/integration/test_run_inspector_payloads.py -q
```

**验收**　四视图共享一套详情。在低权限/旧数据下仍可沿安全元数据定位证据。搜索只匹配已披露数据，长 Run 的事件行有渲染上界。

## V2-7 Trace 性能分析交互

- [ ] 在 `TraceWaterfall.tsx` 建立同一比例轴上的刻度、总览和活动范围。支持全程、慢调用、最后 10 秒、滚轮缩放、横向拖动、框选、双击 span 聚焦、操作类型过滤、执行顺序/耗时排序、最慢操作导航和表格模式。时间条可通过指针和键盘选择。搜索与交互后的范围按当前 Run 保存。
- [ ] 在 `traceModel.ts` 输出 Wall time、Model duration、Tool duration、Approval wait、Longest operation、Token usage、Failed 和 Untimed。只在已记录边界和覆盖范围内聚合，标识部分统计。失败按唯一 operation 计数，耗时累计与 Wall time 分开，最慢操作排除 Run 根跨度，Token 不重复累计 Run 总计与各模型用量。
- [ ] 扩展 `traceModel.test.ts` 和 `views.test.tsx`，校验起止比例、极短标记的可见性、实时/历史/冻结分段、审批与并发累计、排序、范围裁剪、缩放后定位及未定时行选择。

```powershell
pnpm --dir run-inspector test src/trace/traceModel.test.ts src/components/views.test.tsx src/components/ri9.test.tsx
```

**验收**　慢工具在正确时间范围内可选中，并通过共享详情定位到 Graph、Sequence 与 Events。切到历史前缀后，统计、排序和时间范围随前缀更新。

## V2-8 补齐高级观测与查询

- [ ] 依据 V2-0 的矩阵逐项验证实际来源。模型请求的 Runtime 样本、Adapter 传输元数据与归一化响应各自标记采集边界。复用已存在的 Debug Capture、Context Diff、生命周期诊断和 ToolResult Artifact。对新采集确定安全字段、来源 ACL、默认关闭、短 TTL、容量、撤销、审计和 body 大小限额。原始 reasoning、凭据、敏感 provider payload、未授权正文始终排除。历史缺证据标明未记录或不可确认。
- [ ] 对并行、重试、Hook、Compaction 和子 Run 分别跑真实装配的合成用例。PAR 使用调度边界或可证明的实际执行重叠，同批本身只可分组。逐次重试显示 attempt 身份、派发/结算和归属 Invocation。Hook 的在线诊断明确标注非耐久，要求历史可查的 Hook 需要稳定 ID 和经批准的耐久观测字段。Compaction 使用真实触发与操作标识。子 Run 用父子引用和现有子 Run ACL 验证，两侧均有相应授权后才支持进入子图或子 Run。若来源缺失，先提交最小 Contract/ADR 修订与兼容 fixture，再在已有边界补元数据和读侧映射，不改变 Runtime 的状态判断与外部调用顺序。
- [ ] 完整 Run 搜索需要 Host 以现有 owner 范围执行状态、时间、ID 和授权摘要过滤，并把规范化筛选条件绑定列表游标。正文和原始用户输入不进入列表搜索索引或 URL。摘要复用已有可信来源且通过 ACL，缺失则使用 ID。用超一页的 Run、同名标题、跨租户及会话撤权测试排序、过滤、游标重复和不可见性。
- [ ] 将新增证据接入 Graph/Sequence、详情和可见切面。对每个必选高级场景分别记录新 Run 的 PASS/FAIL。对旧记录用例验证降级。当前运行只能证明真实观测时，UI 使用相应标记并保持安全回放。

```powershell
uv run --locked python -m pytest tests/backend/integration/test_http_run_inspector.py tests/backend/integration/test_http_run_inspector_payloads.py tests/harness/integration/test_ri8_lifecycle_diagnostics.py tests/harness/integration/test_ri8_transport_boundary.py tests/harness/integration/test_child_run_recovery.py tests/harness/security/test_child_run_scope.py -q
pnpm --dir run-inspector test src/graph/graph.test.ts src/sequence/sequenceModel.test.ts src/api/httpInspector.test.ts
```

**验收**　每项新增功能都有真实装配下的合成样本和旧历史兼容用例。逐项验收高级语义，权限受限、过期、未知效果及缺证据可通过界面区分。

## V2-9 综合验收、发布构建与收尾

- [ ] 在 `frontend/e2e/run-inspector.spec.ts` 与 `frontend/playwright.inspector.config.ts` 接通浏览器测试。在隔离临时目录用 `backend/tests/backend/support/inspector_browser_app.py` 启动真实 HTTP/Auth/Inspector/SQLite 路由，使用 Scripted Fake Model、Fake Memory、Fake Tool。沿 `frontend/server.mjs` 的可信同源入口服务 HTTP 模式构建和 `/api/v2`，测试 Cookie、代理流式传输和静态资源刷新。浏览器配置复用现有 desktop、tablet、mobile 视口，覆盖 Tab、Escape、调整宽度、抽屉、滚动、缩放和全屏。合成数据、截图与性能产物存到本地验收目录。
- [ ] 浏览器从 Trace 选中 46.1 秒工具，依次查看详情、定位 Graph 上下游、查看 Sequence 请求与返回、跳到 Events 证据并冻结到调用开始。核对四视图的状态和当前导出范围。用长 Run、并行工具、失败重试、审批等待与恢复、Hook、Compaction、子 Run、旧历史、断线补齐、暂停跟随、权限失效和身份切换检查四视图及共享面板。查 Console 和网络请求，检查运行命令和 Journal 写入从只读页面均未发生。业务验收通过真实后端路由和隔离数据，使用已有合成依赖。
- [ ] 以 200、2,000、10,000 durable 事件及现有 240 节点图运行性能验收。复测 RI10 的 API 预算，快照 p95 ≤ 500 ms、首包 ≤ 2 MB、增量 p95 ≤ 1 s、16 并发无丢失、Journal 单事件提交 p95 ≤ 5 ms 且观察增量 ≤ 10%。前端初始建议门槛为同一环境下 2,000 事件的跨视图定位 p95 ≤ 300 ms、10,000 事件场景的 Events 挂载行 ≤ 250、240 节点首个可交互图 p95 ≤ 2.5 s。记录测量定义、环境、迭代次数、样本和退出码，比较加载增量时的视口漂移与 DOM 数量。
- [ ] 删除被替换的常驻 Events、虚假连线和旧默认 Sequence 代码及已失效样式。保留文本等价视图和使用中的测试。复核改动范围、依赖方向、授权与覆盖范围。按下面的命令执行前后端门禁，针对真实阻塞修复并复验。
- [ ] 写入 `docs/reports/Harness-Run-Inspector-V2.md`。记录改动、验收、版本、命令、退出码和 PASS/FAIL/NOT RUN，附桌面与窄屏截图、时间域复现前后数据、长 Run 报告和遗留项。所有必选项均通过才标记 V2 完成。环境阻塞应持续尝试可用的隔离替代方案，仍无法运行则记录阻塞和未验证范围。Git 提交与发布由明确授权触发。

### 前端和浏览器门禁

```powershell
pnpm --dir run-inspector typecheck
pnpm --dir run-inspector test
$previousInspectorApiMode = $env:VITE_INSPECTOR_API
$env:VITE_INSPECTOR_API = 'http'
try {
  pnpm --dir run-inspector build
  if ($LASTEXITCODE -ne 0) { throw 'Inspector build failed' }
} finally {
  if ($null -eq $previousInspectorApiMode) {
    Remove-Item Env:VITE_INSPECTOR_API
  } else {
    $env:VITE_INSPECTOR_API = $previousInspectorApiMode
  }
}
# V2-9 创建配置并接好隔离同源环境后执行
pnpm --dir frontend exec playwright test --config playwright.inspector.config.ts
```

### 后端门禁

以下命令从仓库根目录进入 `backend/` 后逐条执行并记录退出码。先验明解释器，再运行同一个锁定环境下的测试和基准。

```powershell
Set-Location -LiteralPath 'backend'
Get-Location
uv sync --locked
uv run --locked python -c "import pathlib, sys; p = pathlib.Path(sys.executable).resolve(); print(p); assert p.is_relative_to(pathlib.Path('.venv').resolve())"
uv run --locked python -m pytest tests/backend/integration/test_http_run_inspector.py tests/backend/integration/test_http_inspector_faults.py tests/backend/integration/test_http_run_inspector_export.py tests/backend/integration/test_http_run_inspector_payloads.py tests/backend/integration/test_http_agent_events.py tests/harness/integration/test_run_inspector.py tests/harness/integration/test_run_inspector_health_export.py tests/harness/integration/test_run_inspector_payloads.py tests/harness/integration/test_ri8_lifecycle_diagnostics.py tests/harness/integration/test_ri8_transport_boundary.py tests/harness/integration/test_child_run_recovery.py tests/harness/security/test_child_run_scope.py tests/harness/architecture -q
uv run --locked python -m ruff check src tests
uv run --locked python -m mypy src
uv run --locked python scripts/ri10_inspector_benchmark.py
```

统一门禁继续使用 `backend/.artifacts` 的逐次 pytest 临时目录机制。定向运行时使用各次独立的 `--basetemp` 路径。沙盒发生仓库指令列明的 Ruff、DLL 或 uv 缓存错误时按现有权限流程重新运行原命令，记录两次结果。RI10 的 mypy 既有错误仅作对照，以实际文件和诊断核对是否新增。若全量未通过，仍记录对应 FAIL。

## 最终 27 项验收

| 类别 | 编号与必选验收 | 对应工作包 |
| --- | --- | --- |
| 工作台 | 01 三栏拖调、折叠、恢复和窄屏抽屉。02 Run 搜索与状态、时间和身份字段筛选。03 完整 ID/Cursor/Watermark 收纳且可复制。04 语义颜色、字体、图标和文字一致。 | V2-4、V2-8、V2-9 |
| Graph | 05 Round 自动布局。06 节点可检查 Input/Output/Error。07 连线可选并检查 Payload/Evidence。08 上下游高亮、异常导航和活动组聚焦。09 查看历史时实时摄入继续且视口保持。 | V2-3 至 V2-6、V2-8、V2-9 |
| Sequence | 10 默认纵向 UML。11 固定参与者且轨道无重叠。12 有证据的请求、返回、并发、审批、暂停、恢复和子 Run。13 Round 折叠、过滤、缩放和交互定位。 | V2-3、V2-5、V2-8、V2-9 |
| Trace | 14 真实时间比例。15 历史 Run 轴固定。16 缺时信息正确进入 Untimed 或真实时点。17 范围缩放、排序与慢操作定位。 | V2-1、V2-7、V2-9 |
| Events 与详情 | 18 事件搜索、过滤、安全 JSON。19 四视图共享详情。20 切换保留选择并可精确定位。21 空、缺失、不可读、脱敏、截断及加载状态明确。 | V2-3、V2-4、V2-6、V2-9 |
| 架构与安全 | 22 Inspector 只读。23 Runtime 权威行为不变。24 observed/derived 独立且有证据。25 冻结前缀不显示未来。26 Payload 权限、脱敏和导出通过真实路由验证。27 同源真实装配合成长 Run、故障与性能验收通过。 | V2-0 至 V2-9 |

最终报告补齐 01–27 的证据指针、命令和结果。跨视图路径的验收对象使用同一个工具 Invocation 和同一个可见前缀。历史覆盖受限的降级行为也应具备通过的测试。

