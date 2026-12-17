# Harness Run Inspector RI0–RI10 实施计划

**目标**　构建独立的 Harness Run Inspector，支持真实执行证据的 Graph、Sequence、Trace、详情和回放。

**依据**　[RI0 审计](../../reports/Harness-Run-Inspector-RI0.md)、[Inspector ADR](../../adr/ADR-0035-harness-run-inspector.md)、[Trace Contract v1](../../contracts/harness-run-inspector-trace-v1.md)。RI0 已完成定向审计并记录 241 项离线回归。RI1 已交付候选冻结稿。RI2–RI10 为实施范围，功能验收以 `docs/reports/` 的实测结果为准。

## 首发范围与完成定义

- 交付仓库根目录的 `run-inspector/` 独立应用，通过 `/run-inspector/` 直接访问。用户能从可见 Run 列表打开任一有 Session 读权的 Browser Agent Run，查看实时证据、历史、三视图、授权详情和脱敏导出。
- 对受支持的 Run，覆盖准入、Context/Memory、模型、Hook、权限和审批、工具尝试、各类等待、未知副作用核对、取消/恢复与终态。操作和关系都有可定位的来源，缺失的输入、结束、关联或正文有明确状态。老 Run 使用当时留下的已提交事实。无 Session 的后台任务及独立推理留在 v1 范围外。
- Core 继续独占执行、授权、Journal 和恢复。Inspector 的 GET 只读取已提交事实或授权载荷；正文访问审计与执行存储分开。UI 能筛选、定位和回放，执行命令始终由原有业务入口处理。

## 交付顺序

RI1 确认后按 **RI2 → RI3 → RI4 → RI5 → RI6 → RI7 → RI8 → RI9 → RI10** 串行推进。每批先落合同或回归用例，再接生产路径、运行定向校验并写批次报告。可以自行修复的阻塞当批修复和复验。RI1 观察语义、授权或数据边界出现需要裁决的变化时，先给出最小契约修订；项目范围内的常规实现选择继续推进。

```mermaid
flowchart LR
    R0["RI0 观测审计"] --> R1["RI1 契约"]
    R1 --> R2["RI2 Journal 读侧"]
    R2 --> R3["RI3 只读 API / SSE"]
    R3 --> R4["RI4 独立应用 / Trace Store"]
    R4 --> R5["RI5 Graph"]
    R4 --> R6["RI6 Sequence"]
    R4 --> R7["RI7 Trace"]
    R3 --> R8["RI8 授权详情与补充观测"]
    R4 --> R8
    R5 --> R9["RI9 回放 / 异常诊断"]
    R6 --> R9
    R7 --> R9
    R8 --> R9
    R9 --> R10["RI10 生产路径验收"]
```

RI5–RI7 先验证同一 durable-only 数据模型。RI8 后新增观测由各视图消费同一 DTO。RI0 发现独立的 Hook 返回、真实传输和 Executor 实际派发证据不足，分配给 RI8 的三个定向工作包。Graph/Sequence/Trace 可在 RI5–RI7 用明确的意图和历史事实交付，发布包含细粒度时序与正文的能力须通过对应 RI8 验收。

## 技术选型

| 范围 | 选择与验证 |
| --- | --- |
| Journal 读侧 | 在 `harness_adapters/state/sqlite.py` 加受界 SQLite 读取，Host 拥有 Inspector 的领域 DTO、mapper、trace health。Run 状态/事件/Step 取同一只读事务。Application Outbox 用于列表刷新。先用真实 Journal 轮询提供增量；以连接数和 SQLite 开销决定是否加唤醒。 |
| 前端入口 | 仓库根目录 `run-inspector/`，应用入口 `/run-inspector/`。React / TypeScript / Vite / Zustand / pnpm，独立 manifest、锁文件、开发服务器和静态产物。沿用 OtakuNeko 的 Ant Design Tokens 与组件风格，由 Inspector 自己提供主题和三栏布局。大屏画布占满内容区，小屏用 Run/详情抽屉。[Vite 静态构建与资源路径](https://vite.dev/guide/build.html#public-base-path) |
| Graph | `@xyflow/react` React Flow + `elkjs` layered。布局输入仅为已经归约的只读节点、分组和边；ELK 坐标只影响排布。关闭节点拖动、连接、边重接、删除快捷键和连接手柄。仍支持 pan、zoom、fit、悬浮和可访问选中。按拓扑变化批量布局、保留稳定位置和视口；先记录大图测量，超出布局预算时引入单个布局 Worker。依据 [React Flow API](https://reactflow.dev/api-reference/react-flow) 与 [ELK.js 官方仓库](https://github.com/kieler/elkjs)。 |
| Sequence / Trace | React + HTML/SVG/CSS。Sequence lifeline 按观察到的实际边界，箭头携带来源 evidence，不用时长或列表顺序推导因果。Trace 用 UTC 证据时间比例和显式范围，展示并发、审批等待、核对和未知端点。行/标签过多时据实测做窗口化；不预装虚拟化库。 |
| 详情和响应体 | 先沿用现有只读文本样式及受控工具输出阅读模式，JSON 用结构化折叠/等宽 `pre`，不解释 HTML，不自动加载外链。只有字段规模或搜索需求经样本证明当前组件不足时再评估 CodeMirror 6，只读与无编辑扩展。 |
| 依赖验证 | RI0 已查 `frontend/package.json` 和 `frontend/pnpm-lock.yaml`，作为 React、TypeScript、组件和测试兼容基线。RI4 在独立应用核对 Node 版本、Vite/React 兼容性及 `/run-inspector/` 静态资源路径，锁定依赖。RI5 在 Inspector 自有锁文件中追加经 React peer、客户端打包、CSS 与 Worker 路径验证的 React Flow、ELK.js。验证生产构建、入口直达、尺寸变化、键盘无写操作。RI0/RI1 无安装与构建实测。 |

## 生产接线与独立构建

| 部分 | 归属和接线 |
| --- | --- |
| 执行与数据 | Browser Agent 继续使用当前 Runtime、SQLite Journal、EventProjector 与 Outbox。读侧查询在 SQLite Adapter 对 owner、Run/Step、事件和水位取一致切面。Host 服务用白名单生成 DTO 和 evidence。 |
| API 与授权 | 在 `agent_http_api.py` 装配 Inspector 路由，由现有身份解析器与非修复的 Run 读取授权入口校验。Run 列表使用 `/api/v2/agent/inspector/runs`，选中 Run 的 `snapshot`、`events`、`payloads/{slot_id}` 和 `export` 在 Session/Run 的 `/inspector/` 命名空间。相关资源的授权在读取和每轮流投递时生效。 |
| 独立应用 | `run-inspector/` 自有 manifest、锁文件、Vite 配置、主题、Store、静态产物和测试。通过现有受信任的同源 HTTPS 入口挂载其独立构建产物。在当前本地启动方式下，`frontend/server.mjs` 的接线限于 `/run-inspector/` 的静态入口和资源，其 `/api/v2` 代理继续走原认证链。Vite 开发服务可先单独验证布局，真实联调和验收均通过可信同源入口。 |
| URI 和集成 | 静态构建的 base 为 `/run-inspector/`。HTML 入口和资源刷新可直接访问。会话定位仅使用 `session_id` 与 `run_id`。现有页面只在 RI9 加普通链接，构建继续独立。若 Inspector 产物未挂载，原应用仍可正常工作。 |

接入前检查本地 HTTPS/Compose 信任规则。部署验证使用独立产物、路径范围限制和同源认证，覆盖浏览器手工访问、硬刷新、SSE 断开续传以及应用回退。 [现有本地入口与代理规则](../../runbooks/local-compose.md)

## 各批次落点及验收

### RI0 定向审计

- [x] 读取全局基线、Lifecycle 与迁移资料，核对用户未提交路径和 HEAD 关系。
- [x] 输出生产调用路径、事件、关联、反例、权限、历史和实时覆盖矩阵，并复跑定向用例。[实际 RI0 报告](../../reports/Harness-Run-Inspector-RI0.md)

### RI1 契约与设计

- [x] 提交独立 ADR、七个 DTO、状态、权限、游标域、历史兼容和本路线的候选冻结版本。
- [x] 将参考图中的「正在发送」「流动连线」「完成 Hook 已应用」「人工审批等待」分别绑定可验证证据及缺失显示。项目确认 RI1 后实施 RI2。

### RI2 Host Inspector Service

- [x] 创建 `backend/src/harness_host/run_inspector.py`、`run_inspector_contract.py`（wire DTO 与安全投影）。在现有 Journal Adapter 增只读聚合切面和 owner-scoped keyset 查询。走 `SessionService` 的非 repair 授权，授权后再次在事务验证 Run owner。
- [x] 使用真实 SQLite 与 `EventProjector` 产生的合成 Run，测试稳定 ID、版本、同一次提交多事件、同一模型下并发工具、审批和未知效果、旧事件缺字段、新事件占位、相同名称不能混为一节点、cause 明示/缺失。用提交间同步点验证多查询快照无撕裂，并断言无 Journal/Transcript 写操作。
- [x] 接 `harness_host/trace_integrity.py`，测试分页起止、同号跨 Run、未知 cause 模型、终态未结操作和对账等待。验收 `tests/harness/integration/test_run_inspector.py` 及现有 architecture 测试，变更仅在读侧、Adapter 和既有授权查询。

### RI3 只读 API 与实时续传

- [x] 以 `backend/src/otakuneko_backend/agent_http_api.py` 及 `browser_agent.py` 装配，只读路由可拆在 `agent_inspector_api.py`。实现列表、快照、JSON 分页及只发安全 Trace 的 per-Run SSE。复用轮询、身份重验、限速和连接关闭模式；使用已授权 Run 的读切面发出 watermark、expiry/reset 处理及终态补齐。
- [x] 创建 `backend/tests/backend/integration/test_http_run_inspector.py`。通过真实认证入口和隔离 Journal 交错提交、首屏分页期间插入、断线、旧/未来/跨 Run 游标、重复/乱序、终态发生在最后一轮读取后、会话删除、撤销权限、不同 actor/session/tenant 和旧正文 canary。客户端只能从已连续应用的位置确认。
- [x] 验收 GET 对同一已授权范围，完整历史与快照+增量重建结果相同；Observer 缓存丢失及服务重启后仍可从 Journal 补齐。游标回退后验证必须先取新快照。单个客户端阻塞或退出后释放连接和读事务。修复事件源或权限问题后再进入 RI4。

### RI4 独立 Inspector 应用与共享 Trace Store

- [x] 在根目录新增 `run-inspector/`，以自己的 `package.json`、`pnpm-lock.yaml`、`index.html`、`vite.config.ts` 和 `src/App.tsx` 独立开发和构建。布局及 Graph、Sequence、Trace 组件放 `run-inspector/src/`，`src/api/inspector.ts` 接 RI3 GET/SSE，`src/stores/useInspectorTraceStore.ts` 统一选中 operation/relation/event，保存证据、版本、游标及 observation 状态。只为选中 Run 开详细连接，列表可消费已授权的 Outbox 更新通知；身份切换、Run 切换、离开页面中止旧请求并拒绝旧响应。
- [x] 由可信同源入口提供 `/run-inspector/` 静态资源及现有 `/api/v2` 代理。部署验收核对实际 Host/Origin、现有 Cookie 会话及代理信任边界、SSE 流不被缓冲。Inspector 本身交付可独立构建和部署的静态产物，应用代码无 `frontend/src` 导入。
- [x] 桌面三栏 Run 列表/画布/详情，支持面板折叠、键盘及指针调宽、窄屏抽屉、全屏和实时跟随。RI4 先交付可用的事件列表和详情，提供来源、状态、序号与健康摘要。RI5–RI7 各自接入后开放对应标签，切换保持选择。断开后保留最后确认水位，停止实时态与动画。
- [x] 由 Store 单测覆盖 gap、重复/冲突、终态验证、重新订阅、过期回调及身份清空。运行 `pnpm --dir run-inspector typecheck` 和定向 Vitest。浏览器走独立入口与隔离后端，验收直接打开、刷新、键盘/指针、桌面/窄屏、断线及权限。

### RI5 Graph

- [x] 创建 `run-inspector/src/GraphView.tsx` 和 `run-inspector/src/graphLayout.ts`。接 React Flow/ELK，经 operation/relation 映射显示模型、Context、工具、等待等。只接受 evidence-supported 边。分组依据显式领域 ID 或图例类型，组外标签不生成执行事实。悬浮和点击回到共享 inspection selection。
- [x] 用真实投影的分支、并发、部分缺失、重试和 legacy fixture 验收：图稳定、能缩放/拖动画布/全屏、增量不会自动抢走手动视角。键盘或鼠标无法改变节点、连接和执行。生产 build、真实页面路由冒烟和布局性能记录。

### RI6 Sequence

- [x] 创建 `run-inspector/src/SequenceView.tsx`，参与者来自已观测 operation role 或真实 Provider/Executor/领域 port 边界。已体现在 Journal 的等待、评审和核对可以标为类型化消息或里程碑。主模型 stream 的正文增量不产生真实请求/响应箭头。
- [x] 验收已发生与未派发工具、人工等待、多 attempt、旧边缺失、断线及并发 Run。每个箭头能点击证据下钻，切 Graph/Trace 仍选中同一关系。RI8 增加边界信号后再启用该类消息/动画。

### RI7 Trace 瀑布

- [x] 创建 `run-inspector/src/TraceWaterfall.tsx`，用证据时间绘制真实比例，支持缩放/平移、并发横条、可点击事件/区间、省略缺失端点、秒表及回放指针。Run 终态和操作未终结同时保留；断线时停在已验证快照时间。
- [x] 用已知 200 ms 工具、并行模型/工具、人工等待、无开始、无结束、终态未结核对和时钟偏差的权威事实验证像素比例与详情。区分等待、意图、调用和已测真实执行时长。

### RI8 Payload Viewer、Context Diff、Hook、Memory 和最小观测

- [x] **RI8a 受控载荷。** 在 `harness_host/debug_capture.py` 和实际生产装配接入可信策略、短 TTL、每 Run/全 Host 容量、安全 descriptor 与访问审计。默认关闭。正文写入失败时允许返回独立的安全失败标记；连标记也无法落入元数据时显示 unknown。以 `agent_inspector_api.py` 的 GET 详情返回经租户、当前 Session/Run、独立调试权限、来源 ACL 验证的正文。复用现有审批/工具授权读取机制；一般 Run 读权只允许安全元数据。
- [x] **RI8b 真实传输与执行。** 在 `harness_adapters/model/chat_completions.py` 的最终载荷到 httpx 交接，以及已验证的 stream/infer 终结处采集允许字段，通过 Host 注入安全相关身份。覆盖主模型、Reviewer、压缩及经真实模型边界的运行类型。ToolExecutor 边界应在实际 scheduler permit、审批复验后定位派发证据，输出取实际执行与已经存在的受控 artifact，分别核对普通、流式和已证实重投的 attempt。只发明确阶段。传输交接事件只证明交接，不代表 Provider 已收到。
- [x] **RI8c Hook 和来源。** 复用 `LifecycleCallRecord` 和领域 owner，给可确认的具体 Hook 调用分配稳定 ID，记录时限、返回、异常分类与是否应用。增加耐久数据时利用已存在的领域提交并先声明事件白名单、版本与旧读行为。Observer 自身失败只作诊断，避免递归投递；Contributor/Memory 从真实来源 owner 记录候选、来源、排除、裁剪和选入快照映射。Context Diff 以授权可读且同类的实际样本比较。
- [x] 本批所需盲区由 RI0 的证据逐条约束。授权失败、版本变化、敏感 canary、独立的 redacted/truncated、过期、撤销、淘汰、采集异常、进程重启、Journal rollback、同 invocation 多 attempt 用合成实际调用测全。用 HTTP Adapter 的 mock transport 实际接收的已审核子集与 Payload Viewer 样本对比。故障只影响可见性，不能改 Run 状态、权限、重试和恢复。Capture 先保留进程内供在线诊断，旧回放能否读到正文按 TTL/重启如实显示。

### RI9 回放、异常定位、Trace Health、导出、聊天跳转

- [x] 以 RI2/RI3 完整性结果和归约规则实现前缀回放、步进、按异常证据跳转、受保留范围提示和「最后确认」标记。把 `TraceHealth` issue 跳到 operation/relation 或事件位置。回放只用已提交历史和明确的当前授权载荷状态。
- [x] 在 `agent_inspector_api.py` 添加安全 GET export，固定安全 DTO、范围与大小，只用同一 projection。在聊天 `frontend/src/components/chat/ActivityTimeline.tsx` 或 Run 宿主添加普通跨应用链接，指向 `/run-inspector/?session_id=…&run_id=…`。Inspector 可直接打开，后端按访问时身份重新校验该 Run。页面、构建与客户端状态分别由各自应用拥有。
- [x] 验收回放前缀冻结在用户选择的位置，实时连接的状态与游标单独处理；退出回放重新验证水位后恢复跟随。覆盖导出与默认流 canary、越权深链、历史部分可用、过期、暂停/结束后仍存在未决事实、导出响应字段白名单、操作全程零执行写动作。

### RI10 故障、架构和性能门禁

- [x] 在真实 Browser Agent 装配中使用 Fake Model/Tool/Memory 与隔离 SQLite 验收。合成依赖只注册在测试中，独立应用的常规入口直接连接实际 Inspector API。按生产协议走认证、Runtime、Journal/Outbox、Inspector HTTP/SSE、共享 Store 三视图，验证请求结束/流终结不同、权限拒绝、Hook 错误、超时、取消及未知效果。故障窗口同时检查「执行副作用未发生」「恢复继续」「结果不确定」三条路径各自可观测。
- [x] 注入事务提交失败、外部调用前/后停止独立进程、Capture 写失败、迟到与重复通知、SSE 在快照后/最后一条增量前断开、多个浏览器订阅、身份撤销和 Run/Session 清理。以只读 DB 状态、合成副作用账本、抓取的 SSE bytes 及关系证据核对。复跑现有 Core import boundary、Lifecycle 及 Browser Agent ACL/隐私回归。
- [x] 性能用固定新 Run 数据集，建议每 Run 200/2,000/10,000 durable events，1/4/16 并发 Run 或订阅，独立样本含长等待、并行工具及 Hook/capture。记录环境、版本/dirty 指纹、seed、warmup/repeat、p50/p95/p99、样本数、peak memory、Journal 读次数/提交 p95、SSE 首包与事件延迟、补齐吞吐、ELK/主线程和浏览器内存。对同一 checkout 做无订阅/有订阅、采集关闭/开启交错对比。B02/B07 历史限制参考 P10；本次基线从实际测量建立。
- [x] 发布门禁建议 RI3/RI5 首测后核准预算。作为初始目标，隔离环境 2,000 事件首个快照页 p95 ≤ 500 ms，正常增量从提交至客户端 p95 ≤ 1 s，16 订阅无丢失、无错误边、无跨域曝光；开启 Inspector 后 Journal commit p95 增量 ≤ 10% 且 ≤ 5 ms，2,000 节点布局不允许单次主线程任务超过 50 ms。10,000 事件以分页上限和可达性验证；数字仅为待测目标。
- [x] 记录 `uv sync --locked`、`uv run --locked python -c "import sys; print(sys.executable)"`、`uv run --locked python -m pytest ...`、`uv run --locked python -m ruff check ...`、`uv run --locked python -m mypy src` 和适用的锁定构建/架构命令。Inspector 记录 `pnpm --dir run-inspector typecheck`、相关 Vitest、`pnpm --dir run-inspector build`、实际浏览器/E2E 与基准；聊天侧只验证 RI9 引入的链接。每项明确退出码、PASS/FAIL/SKIPPED/NOT RUN；已有 P10 性能和本轮 RI0 测试不替代 RI10 验收。

## 验收场景与阶段复测

| 场景 | 注入入口与关键断言 |
| --- | --- |
| 正常主路径 | 由现有 Browser Agent HTTP 入口接纳合成 Run，经过 Context/Memory、模型、自动评审、真人审批、工具与最终回答。通过 Inspector 打开同一 Run，核对节点、边、时序和瀑布时间点都能返回 Journal 或合法观测证据。使用现有业务入口提供审批和答复。 |
| 安全拒绝和 Hook 失败 | 令 Registry/授权拒绝或 Hook 超时、抛异常、返回非法结果。对照执行账本与 Journal 验证未派发的工具保持未派发，Hook 失败与 Run 终态各有证据。 |
| 超时和取消 | 在模型或工具在途、等待真人、以及外部结果未确定时触发超时/取消。只显示该领域已提交的处置。同一 Run 有未结操作时确认区间仍开放。 |
| Journal 失败、进程中断和恢复 | 分别在提交前、提交后、真实外部效果后且结算前注入失败。核对回滚只读不可见，恢复后已提交事件可补齐，未知效果进入既有核对，原 Invocation ID 与执行账本一致。 |
| Capture 与隐私 | 覆盖默认关闭、授权开启、被脱敏且截断、失败、过期、重启、撤销等状态。对 API、SSE、导出、错误和日志放入合成 canary，验证正文访问及读审计规则。 |
| 实时与并发 | 在快照、分批加载、终态和断线窗口交错提交；检查已应用的连续位置、重复、过期及存储重置。多个 Run/身份间验证列表、订阅、缓存清除和链路隔离。 |
| 独立 UI 与发布 | 独立构建产物经同源入口打开及硬刷新。浏览器验证三栏、窄屏、键盘、视图共享选择、连接状态、深链、回放、导出，同时核对 Inspector 请求只有读操作。 |

### 命令与证据

下列为实施后执行的命令，新增测试路径由对应批次落地。每批在 `docs/reports/Harness-Run-Inspector-RIxx.md` 记录基线与代码指纹、修改路径、命令与退出码、PASS/FAIL/SKIPPED/NOT RUN、涉及的限制与下一阶段。先跑当前阶段最小集合，RI10 做一次集成与性能复核。

| 阶段 | 定向验证 |
| --- | --- |
| RI2 | 在 `backend/` 执行 `uv run --locked python -m pytest tests/harness/integration/test_run_inspector.py tests/harness/architecture -q`。 |
| RI3 | 在 `backend/` 执行 `uv run --locked python -m pytest tests/backend/integration/test_http_run_inspector.py tests/backend/integration/test_http_agent_events.py -q`。 |
| RI4–RI7 | 从根目录执行 `pnpm --dir run-inspector install --frozen-lockfile`、`pnpm --dir run-inspector typecheck`、`pnpm --dir run-inspector test`、`pnpm --dir run-inspector build`。首次生成锁文件在 RI4，由同一 pnpm 版本验证；后续依赖变更先检视锁文件差异。 |
| RI8–RI9 | 复跑 RI2/RI3 用例和 `tests/harness/integration/test_p8_debug_capture.py`、`tests/harness/integration/test_p8_trace_integrity.py`；新增载荷、导出、深链用例进入同一 Inspector 测试集。复跑独立应用 test 和构建。 |
| RI10 | 后端在 `backend/` 复跑 Inspector、Lifecycle、架构、Journal 恢复及 Agent HTTP 回归，执行 `uv run --locked python -m ruff check src tests`、`uv run --locked python -m mypy src` 和适用的仓库 gate；浏览器通过 `pnpm --dir run-inspector test:e2e` 运行隔离后端用例。单列基准、原始样本和报告位置。 |

后端验证前显式切到 `backend/`，执行 `uv sync --locked`，通过 `uv run --locked python -c "import sys; print(sys.executable)"` 确认解释器位于 `backend/.venv`。定向 pytest 使用本批独有的 `backend/.artifacts/` 临时目录，现有统一门禁的目录创建和清理机制继续使用。登记的批次按真实 ID 运行 `scripts/check.py`；独立 RI 测试记录实际定向命令。

## 实时切面与补齐

```mermaid
sequenceDiagram
    participant UI as Inspector
    participant API as Inspector Host API
    participant J as Journal
    participant R as Runtime
    UI->>API: 读取快照
    API->>J: 同一只读切面中的 Run / Step / 水位 C
    J-->>API: 已提交事实
    API-->>UI: 有界快照页和 C 的续传位置
    UI->>API: 分页补齐至 C 并订阅 C 之后
    R->>J: 提交下一批执行事实
    API->>J: 从 per-Run 游标查询已提交事件
    API-->>UI: 连续事件及验证水位
    Note over UI: 断线时冻结已确认视图
    UI->>API: 从最后连续应用的位置补齐
    API-->>UI: 增量或 snapshot_required
```

匹配参考图的视觉结构，Execution State、Observation State、Capture State 各用独立标签。Graph 中的点和 SVG 消息均携带 Host 服务生成的证据引用；相同选择可在全文/事件/数据边界上下文之间切换。
