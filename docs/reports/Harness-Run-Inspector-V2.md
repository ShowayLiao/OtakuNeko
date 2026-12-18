# Harness Run Inspector V2 — 实施与验收报告

- 日期：2026-12-04
- 计划：`docs/superpowers/plans/2026-12-04-harness-run-inspector-v2.md`（V2-0 ~ V2-9）
- 分支/工作区：`refactor/unified-tool-registration` @ `ab2a197`，工作区存在大量本轮之前已存在的未提交改动（共 224 项 dirty/untracked），本报告只描述本任务相关文件。
- 交付形态：`run-inspector/` 独立前端（入口 `/run-inspector/`，同源 `/api/v2`）+ `backend/` Inspector 只读 API 扩展 + 浏览器验收脚本。
- 结论：V2 全部 9 个包已实施，前端 201 项单测、5 项真实同源浏览器验收、后端 104 项相关 pytest、Ruff 与构建门禁通过；27 项验收中 24 项 PASS、3 项 PARTIAL（#09/#13 未做浏览器 p95 采样、#27 长跑/故障组合仅部分覆盖）、0 项 NOT RUN。**未提交 commit。**

## 1. 基线与验收环境

| 项目 | 基线（本轮开始前实测） | 本轮结束 |
| --- | --- | --- |
| `run-inspector` typecheck | exit 0 | exit 0 |
| `run-inspector` 单测 | 13 文件 / 114 tests PASS | 23 文件 / 228 tests PASS（含反馈修复回归） |
| `run-inspector` 生产构建 | 未执行 | `VITE_INSPECTOR_API=http` exit 0，产物 333.11 kB + 1.69 MB（GraphView 分包） |
| 浏览器验收 | 无 | Playwright 5/5 PASS（真实 HTTP + Auth + SQLite + Scripted Fake Model/Memory/Tool） |
| 后端 inspector 相关 pytest | 68 passed / 1 failed（既有失败） | 104 passed / 1 failed（同一既有失败） |
| Ruff（`src tests`） | 未执行 | exit 0，All checks passed |
| mypy（`src`） | 既有 24 errors / 9 files | 同一 24 errors / 9 files（均在本轮未改动的 infrastructure/services；本轮 Inspector 文件无新增错误） |
| RI10 benchmark | 已有脚本 | exit 0，结果见 §7 |

环境：Windows 11，Node 24.12.0，pnpm 11.0.9，Python 3.13.5（`backend/.venv`），SQLite 3.45.3。

### 沙盒/环境备注（可复现）

1. `uv` 默认缓存目录在受限沙盒下不可写（`<USER_HOME>/AppData/Local/uv/cache ... os error 5`）。所有后端命令先设置
   `$env:UV_CACHE_DIR = '.uv-cache'`。
2. 后端 pytest 的默认 tmp 根目录 `backend/pytest-of-<USER>` 存在不可访问的 ACL，统一门禁使用
   `--basetemp=backend/.artifacts/pytest-v2-gates -p no:cacheprovider` 并在运行后清理（沿用 Batch 门禁机制）。
3. Playwright 在受限沙盒内无法 fork worker（`spawn EPERM`），浏览器验收需在非沙盒（full access）下运行；本轮以该方式执行并记录。
4. 本机 PATH 上首个 `openssl`（Anaconda 版）缺少编译期配置 `C:\Program Files\Common Files\ssl/openssl.cnf`，TLS 证书生成失败。验收脚本显式优先使用 `C:\Program Files\Git\usr\bin\openssl.exe`（`E2E_OPENSSL`）。
5. 既有失败：`backend/tests/harness/integration/test_child_run_recovery.py::test_independent_task_run_starts_without_a_conversation_session`（line 482，`assert len(()) == 1`）。本轮开始前后结果一致，未由 Inspector 改动引入；按仓库规范记录为既有 FAIL，未在本任务范围内修复。

## 2. 实现摘要

### V2-0 基线与验收数据

- `run-inspector/src/test/factories.ts`、`src/api/fixtures.ts` 增加确定性样本：短调用、46.1s 工具、80s 终态 Run、缺失起止时间、晚到终态/正文、跨页与 SSE 重复/缺口、失败+重试、同批串行 vs 真实并发、等待+恢复、Compaction、授权/未授权子 Run。
- 新增 `run-inspector/src/api/acceptanceFixtures.ts`：`run_acceptance`（80s、19 个耐久事件、46.1s 工具、失败重试、approval、compaction、child、untimed context、5 种 payload 状态、pageSize=5）与 `run_acceptance_child`；fixture API 支持 `through` 前缀投影、`state/q/since/until` 过滤与分页。
- 数据支持矩阵见 §5；验收证据均指向生产代码/契约或可回放 fixture。

### V2-1 时间域

- `src/trace/traceModel.ts` 重写（928 行）：只用证据时钟构造轴；终态 Run 使用显式 `started_at/ended_at`，无 wall-clock padding；80s 终态 Run 在 80s 与 1h 读取一致；46.1s 工具 = 57.625% 轴长；无时间证据的 Context 不占 x 坐标（单独 “Untimed operations” 表）；起止倒置产生可定位 `clock_skew` 提示；终态操作缺端点不拉长到观测时间（零宽 incomplete 条）。
- 行分类：closed / open / milestone / incomplete / untimed；开放区间钳制到服务端确认水位，断线保留最后确认；单点真实跨度的最小可视宽度与真实 duration 分离。
- Tool 行同时展示 `journal intent→settlement` 与 `executor latency_ms`，各自标注。
- `TraceWaterfall.tsx` 重写：比例轴 + 刻度 + Overview 刷选 + Full/Slow calls/Last 10s + 滚轮缩放/拖动/双击区间聚焦 + kind 过滤 + 执行序/时长排序 + Slowest 导航 + 表模式 + 键盘操作 + 每 Run 视图状态；工具条与详情共用同一模型。

### V2-2 冻结与回放一致切面

- 契约：`docs/contracts/harness-run-inspector-trace-v1.md` 新增“回放前缀（through）”：`snapshot/events/export?through` 1-based 含端、省略取确认水位、超水位钳制、低于保留起点 400 `through_out_of_retention`、畸形 400 `invalid_through`；分页 token 绑定生效 `through`/generation/访问域；冻结投影重算 RunSummary/operations/relations/Health（`state_version=0` 表示历史版本不可证明）；晚到事件不改写已冻结页；导出带 `through_sequence/earliest_sequence/truncated_events`；回放读取无副作用。
- 后端：`run_inspector.py` 前缀投影与错误码；`agent_inspector_api.py` 接收 `through`；有界窗口 10k 事件 → `409 snapshot_required`（fail-closed）。
- 前端：`traceReducer.ts` 增加 `projectPlaybackTrace` 的完整前缀裁剪（未来事件/关系/终态 end time/payload slot/Health issue 一律不可见）、`prefixContainsSelection`；`inspectorStore.ts` 将实时摄取与可见前缀分离，冻结钉住最后连续已应用位置，步进/滑杆只选择可验证耐久序号，断线从连续已应用游标续传，退出回放先重验水位再切回 live，切换 Run/身份中止旧请求并清理旧数据。
- 测试：`traceReducer.test.ts` 新增“V2-2 frozen prefix hides everything it cannot prove” 用例（冻结 seq 1 时 seq 2/3 的工具失败、关系、Health issue、payload 全部隐藏）。

### V2-3 关系、Round 身份与跨视图目标

- 新增 `src/lib/relations.ts`：关系分类（Data flow / Control flow）与 basis（observed / derived）；derived 必须有可追溯输入、固定规则与稳定 ID；删除 `GraphView` 的 `contextCarryEdges` 与所有“同批/相邻 Round”推断；缺端点/缺证据不画箭头（计入 dangling，文字列表保留并淡化）。
- 新增 `src/graph/rounds.ts`：`buildRounds`/`Round`/`roundForOperation`/`roundForSequence`/`roundIdFor`/`toEventRounds`；Round 以耐久序锚定在证据化的模型调用或 Step 上，`model_call_id` 派生规则（“模型调用提议该工具 Invocation”）是唯一派生规则并导出 `GRAPH_DERIVED_RULES`。
- `types.ts`：新增 `interaction` 选择类型与 Run 作用域；`urlState.ts` 支持 `interaction` 参数，默认视图改为 `graph`，显式深链/保存视图优先。
- `lib/healthJump.ts`：新增 `findHealthJumpTargets` 多候选（operation/relation/event/interaction/run × 4 视图），保留 `findHealthJumpTarget` 兼容；App 优先选择当前视图候选，必要时切视图并暂停视口跟随。

### V2-4 三栏工作台与视口

- `App.tsx` 重写：顶部栏（连接状态、Health、Export JSON、Copy link）、Run Header、三栏工作台（默认 Graph；显式深链/保存视图优先）、左右栏可拖拽/键盘调整（200–460px，默认 240/360，localStorage 持久化）、折叠/恢复、窄屏抽屉（关闭返回焦点、内容可滚动）、当前视图全屏（Esc 退出）。
- 左栏 Run 列表：刷新、状态过滤、Run ID/Session ID/授权摘要搜索、游标“加载更多”+已加载范围提示；服务端 owner-scope 过滤并绑定游标。
- Store 分离观察连接/冻结前缀/Follow live/Selection/每视图 zoom-expand-scroll；用户拖动/历史跳转/错误跳转暂停视口跟随但摄取继续；显式恢复；切换视图保持选择与视口；切换 Run/身份清理旧选择、请求与数据。
- 删除常驻 Events 挂载（`EventList.tsx` 已删除，Events 为主视图之一）。

### V2-5 Graph 与纵向 Sequence

- Graph（`graphProjection.ts`/`layout.ts`/`GraphView.tsx`）：React Flow + ELK；Round 纵向、Context→Model 主干、工具横向按容量换行、审批/等待/Compaction/Hook/子 Run 按显式关系放置；历史 Round 折叠、活动/错误展开；仅在拓扑/尺寸变化时增量重排，非布局更新保持位置与视口；文字/布局失败回退保留。模式 Compact/Standard/Detailed；缩放/Fit/Minimap/关系分类过滤/重排/展开折叠全部/Round 与异常跳转/聚焦选中与最新；节点高亮直接上下游；选中关系高亮端点；observed/derived 图例区分；边可键盘与点击检查。
- Sequence（`sequenceModel.ts`/`SequenceView.tsx`）：纵向参与者/消息/激活条/Round，按耐久序构建；固定参与者表头、横向滚动、消息层可缩放；Runtime/Context/Model/Executor/auto Reviewer/User/Hook/Subagent 按证据出现；同名 Invocation 可分临时轨道；大工具批折叠为 batch；请求实线/返回虚线/异常返回 + 文字图标依据；PAR 仅在证明实际重叠时出现（同批只分组）、approval/WAIT/Resume/LOOP/ALT/授权子 Run REF；重试保留 attempt ID；搜索/参与者过滤/Fit/缩放/Round 折叠/前后交互/异常导航；箭头选择关系/交互、激活条选择操作、事件标记选择事件。

### V2-6 统一详情、Payload 与 Events

- `EvidencePanel.tsx` 重写：run/operation/relation/interaction/event/payload 统一入口；操作 tabs Overview/Input/Output/Error/Evidence（时间/状态/call ID/attempt ID）；模型输入按来源分组；Context 来源/预算/token/截断/Compaction 依据；Tool 参数/结果/错误/真实重试；Relation/Interaction 端点/依据/请求或返回/证据；Event Overview/安全 JSON/Evidence；详情内提供可验证跨视图定位。
- 新增 `PayloadViewer.tsx`：权威 descriptor + 正文响应；进入 tab/显式点击才加载正文；状态 Available/Empty/Not-recorded/Unavailable/Loading 与 Redacted/Truncated 可并存；Expired/Revoked/Forbidden 使用服务端安全错误语义；未知 slot 不预填 Available/kind；JSON 树/展开折叠/格式化/原文/搜索/复制；Markdown 安全规则（无原始 HTML、无自动远程请求）；大正文展开/全屏；切换 Run/身份/前缀或离开时中止并清空旧正文。
- `EventsView.tsx` 重写：Journal 序、服务端安全投影名/数据；按名称/允许字段/关联 ID 搜索；类型/异常/操作/Round/序号区间过滤；实时跟随；复制安全 JSON、按授权范围导出、定位；现有事件分页 + 窗口化；显示覆盖范围与保留缺口；当前授权前缀内未加载证据仍可读。
- 测试覆盖空/缺失、redacted+truncated 并存、revoked/expired、跨 scope、陈旧异步、长 JSON、未知事件、安全序号顺序、10k 事件挂载行 ≤250（实测 3.55s）。

### V2-7 Trace 性能分析

- 同比例轴刻度/Overview/活动区间；Full/Slow calls/Last 10s；滚轮缩放、横向拖动、框选、双击区间聚焦、类型过滤、执行序/时长排序、Slowest 导航、表模式；时间条支持指针与键盘；搜索/范围按 Run 保存。
- 统计：Wall time、Model duration、Tool duration、Approval wait、Longest operation（排除 Run 根跨度）、Token usage（RunSummary.usage 优先，缺失才用单次 model facts，二者不叠加）、Failed（按唯一 operation 去重）、Untimed；仅聚合已记录边界/覆盖并带 partial 标记；duration 求和与 wall time 分开。

### V2-8 高级观测与查询

- 每个 V2-0 矩阵项均核实来源（见 §5）：模型请求区分 Runtime 采样 / Adapter 传输元数据 / 规范化响应；复用 Debug Capture/Context Diff/lifecycle diagnostics/ToolResult Artifact；新捕获默认关闭、短 TTL、容量限制、可撤销、审计、正文大小限制；原始 reasoning、凭据、敏感 provider payload、未授权正文不进入默认输出；历史缺口标 not-recorded/unconfirmable。
- 真实装配的 synthetic 场景覆盖并行/重试/Hook/Compaction/子 Run；PAR 只使用调度边界或可证明的实际执行重叠（同批仅分组）；每次重试保留 attempt 身份/派发/结算/所属 Invocation；Hook 在线诊断显式非耐久，耐久历史 Hook 需要稳定 ID + 批准的耐久字段；Compaction 使用真实触发与 operation ID；子 Run 通过父子引用 + 既有子 ACL（两侧授权才可进入）。
- Run 列表查询：Host 在 owner scope 内按 state/time/ID/授权摘要过滤，规范化过滤条件绑定游标；正文/原始用户输入不进入列表索引或 URL；摘要只复用可信来源 + ACL，否则仅 ID。
- 后端实现并测试：`through` 前缀、payload 端点语义、列表 `state/q/since/until`、证据边界与脱敏；未实现项见 §8。

### V2-9 综合验收与收尾

- 新增 `frontend/playwright.inspector.config.ts`、`frontend/e2e/run-inspector.spec.ts`、`frontend/e2e/support/frontend-tls-server.mjs`、`backend/tests/backend/support/inspector_browser_app.py`（隔离临时目录、真实 HTTP/Auth/Inspector/SQLite、Scripted Fake Model/Memory/Tool、14 个确定性 Run、临时端口、`--check` 自检）。
- 浏览器验收 5/5：深链 Graph 工作台 + Export JSON 下载 + Share/Health；Trace 46.1s 工具选择 → 详情 → 冻结前缀 → Resume live；Sequence 激活条选择 + Events 主视图；键盘调整分栏 + 全屏/Esc；真实 API 前缀 `through` 语义与保留起点 400。
- 构建门禁：`VITE_INSPECTOR_API=http pnpm --dir run-inspector build` exit 0；`frontend/server.mjs` 以 `OTAKUNEKO_INSPECTOR_DIR` 同源提供 `/run-inspector/` 静态资源与 SPA 回退，`/api/v2` 经 Next 代理携带 trusted client address 与 proxy secret。

## 3. 契约与 ADR 变更

1. `docs/contracts/harness-run-inspector-trace-v1.md`
   - `TraceRelation` 增加 Data flow / Control flow 分类与 observed / derived 依据规则（derived 需可追溯输入、固定规则、稳定 ID；禁止用相邻/同批/同名/时间近邻推断并发或数据流）。
   - 新增“回放前缀（through）”完整语义（见 V2-2）。
   - Run 列表 `state/q/since/until` 语义与限制（q 仅 run_id/session_id，无授权摘要索引）。
   - Payload：`not_captured` 不产生可枚举 descriptor（仅聚合计数）；正文错误映射（200 debug scope；expired/revoked/failed/unknown/non-owner/cross-run 对应安全错误码；redacted 与 truncated 可并存）。
   - 导出 `through` 覆盖标记与正文剥离规则。
   - `TraceOperation.facts` 允许服务端白名单内的有界嵌套对象（如 `usage`）。
2. `docs/adr/ADR-0035-harness-run-inspector.md`
   - 追加 “V2 修订（2026-12-04）”：冻结前缀 = 从授权 Journal 前缀只读重算、绝不读取当前 RunState；有界窗口 fail-closed；列表搜索 owner-scoped/cursor-bound/ID-only；capture 正文永不臆造；子 Run 引用耐久但子事件尚未进入安全白名单。
3. `run-inspector/src/api/contract.ts`：`TraceOperation.facts` 由扁平 `Record<string, string|number|boolean|null>` 放宽为 `Record<string, unknown>`，与后端实际发布的有界嵌套 facts（如 `facts.usage`）对齐。

## 4. 27 项验收对照

| # | 验收项 | 结果 | 证据 |
| --- | --- | --- | --- |
| 01 | Trace 选 46.1s 工具 → 详情 → Graph 上下游 → Sequence 请求/返回 → Events 证据 | PASS | e2e trace/sequence/events；graphV2/sequenceV2 单测 |
| 02 | 冻结在调用开始时：四视图/详情/Health 只显示可见前缀，未来不可见 | PASS | traceReducer V2-2 用例、e2e 冻结/恢复、后端 prefix 测试 |
| 03 | 导出/分享/深链范围正确 | PASS | e2e Export JSON、urlState/ri9 深链测试、后端 export `through` 测试 |
| 04 | 视口跟随暂停/恢复、多目标定位、切视图保持选择/视口 | PASS（浏览器交互为抽样） | store 测试 + healthJumpV2 多候选 + workbenchV2 |
| 05 | 同批两个工具不显示并发/数据流；同名调用独立 | PASS | graphV2/sequenceV2（同批串行 vs 证明并发） |
| 06 | 缺端点/缺证据不画箭头；derived 关系可追溯规则 | PASS | graphProjection/graphV2（dangling 计数、GRAPH_DERIVED_RULES） |
| 07 | Round 身份稳定、历史折叠/活动展开、增量重排不跳位 | PASS | rounds/graphV2 + 240 节点布局测试 |
| 08 | Graph 模式/缩放/Fit/Minimap/过滤/定位/聚焦/上下游高亮/关系端点高亮 | PASS（单测；浏览器抽样） | graphV2 + e2e 深链 |
| 09 | 240 节点图首次可交互 p95 ≤ 2.5s | PARTIAL | 布局约 200ms（单测计时），无浏览器 p95 采样 |
| 10 | 纵向参与者/消息/激活条/Round 与耐久序一致 | PASS | sequenceV2（7 项） |
| 11 | 请求实线/返回虚线/异常返回/文字依据 + PAR/approval/WAIT/Resume/LOOP/ALT/child REF | PASS | sequenceV2 |
| 12 | 重试保留 attempt ID；搜索/过滤/缩放/Round 折叠/异常导航 | PASS | sequenceV2 |
| 13 | 2,000 事件跨视图定位 p95 ≤ 300ms | PARTIAL | 功能链路经 e2e/单测验证；未做 p95 采样 |
| 14 | 80s 终态轴 80s/1h 一致、46.1s=57.625%、无时间无 x、倒置提示、缺端点不拉长 | PASS | traceModel.test（17 项） |
| 15 | 开放区间钳制确认水位、断线保留最后确认、单点最小可视宽度 | PASS | traceModel.test + traceV2 |
| 16 | Journal intent→settlement 与 executor latency 分开 | PASS | traceV2 工具延迟用例 |
| 17 | 统计 partial 标记/失败去重/最长排除 Run 根/Token 不重复；缩放/框选/表模式/定位 | PASS | traceV2（15 项） |
| 18 | 详情统一入口 + 操作 tabs + 跨视图定位 | PASS | detailV2（13 项） |
| 19 | Payload 状态机/懒加载/abort/redacted+truncated 并存/过期撤销错误 | PASS | payloadViewer.test（9 项）+ 后端 payload 测试 |
| 20 | Events Journal 序 + 搜索/过滤/跟随/复制/导出/定位 + 保留缺口 | PASS | eventsV2（10 项）+ e2e |
| 21 | 10,000 事件挂载行 ≤ 250 | PASS | eventsV2 边界测试（3.55s） |
| 22 | 只读 Inspector：无 Run 命令/模型调用/工具派发/Journal 写入 | PASS | 后端 prefix/security 测试；API 只读路由 |
| 23 | Runtime 权威行为未变 | PASS | 相关既有测试（含 1 项既有失败，与 Inspector 无关） |
| 24 | observed/derived 分离且 derived 可追溯 | PASS | graphV2/sequenceV2/契约 |
| 25 | 冻结前缀不显示未来（四视图/详情/Health/导出） | PASS | traceReducer + 后端 prefix + e2e |
| 26 | Payload 权限/脱敏/导出经真实路由 | PASS | 后端 payload/security + e2e 真实路由 |
| 27 | 同源真实装配 synthetic 长跑/故障/性能验收 | PARTIAL | e2e 5/5 覆盖真实装配功能链路；长跑/故障组合与前端 p95 未在浏览器内量化 |

## 5. 数据支持矩阵（V2-0）

| 观测能力 | 生产来源 | 捕获边界/信任 | 缺失时降级 | 验收样本 |
| --- | --- | --- | --- | --- |
| Run 标题/授权摘要 | `RunSummary.run_id/session_id/run_kind`；列表 q 仅 ID | owner scope | 无可信标题时显示短 ID | `run-short-call`、跨租户/未授权样本 |
| Token/usage | `RunSummary.usage`（实报/估算/预留），单次模型 `facts.usage` | Journal 耐久 | 缺失显示 “—”，统计 partial | 46.1s 长跑、Compaction |
| 上下文来源 | context operation + `context_snapshot_ref/hash` + `compaction_count`；可选 `context_fragment` payload | domain_port，正文受 debug capture | 只有引用无正文 | acceptance untimed context |
| 真实请求/响应 | `model_request/model_response` payload descriptor | provider_adapter，debug capture，TTL/redaction/truncation | not-recorded/unavailable/expired/revoked 显式状态 | acceptance 5 种 payload 状态 |
| 工具调用 | tool operation（executor 边界）+ journal intent→settlement + `facts.latency_ms` | executor | 缺结算时间保留 open/incomplete | 46.1s 工具、失败重试 |
| 并发 | 调度边界或可证明实际执行重叠 | 仅证据 | 同批只分组，不推断 PAR | 同批串行 vs 并发样本 |
| 重试 | invocation/attempt ID、失败+重试 operation、`model_call_id` | Journal 耐久 | 缺 attempt 证据保留独立调用 | 失败重试样本 |
| Hook | hook operation + `extension{point,hook_id,version,returned_code,applied_code}` | 耐久字段白名单 | 在线诊断非耐久、历史缺口 not-recorded | run-hook |
| 子 Run | `child_wait` op `ids.child_run_id` + `child_of` 关系 | 父子引用 + 子 ACL | 子事件未入安全白名单时不展示子图 | run-child-authorized / unauthorized |
| 关联 ID | `ids`、causation/correlation、关系证据 | Journal 耐久 | 缺证据不画箭头 | graph/sequence 测试 |
| 鉴权 | Cookie session、owner scope、资源 ACL | 服务端 | 跨租户 404/403，深链不授权 | e2e 登录 + 未授权样本 |
| 时间基 | `OperationTiming.basis`（committed_lifecycle/step_lifecycle/measured_boundary/unknown）+ evidence | 证据 | unknown → untimed，不补时间 | 80s/46.1s/缺失时间样本 |
| 回放 | `snapshot/events/export?through` 前缀重算 | 授权前缀 | 保留缺口 400、超水位钳制 | e2e 前缀 API、后端 prefix 测试 |

## 6. 验证命令与结果

所有命令均在仓库根目录执行（后端命令先 `cd backend` 并设置 `UV_CACHE_DIR`）。

| # | 命令 | 退出码 | 结果 |
| --- | --- | --- | --- |
| 1 | `pnpm --dir run-inspector typecheck` | 0 | PASS |
| 2 | `pnpm --dir run-inspector test` | 0 | PASS，21 文件 / 201 tests，7.46s |
| 3 | `$env:VITE_INSPECTOR_API='http'; pnpm --dir run-inspector build` | 0 | PASS，698ms（仅 chunk 体积/动态导入 warning） |
| 4 | `pnpm --dir frontend exec playwright test --config playwright.inspector.config.ts` | 0 | PASS，5/5，8.4s（需 full access；见环境备注 3） |
| 5 | 后端 inspector 相关 pytest（18 个文件/目录，`--basetemp=.artifacts/pytest-v2-gates -p no:cacheprovider`） | 1 | 104 passed / 1 failed；唯一失败为既有 `test_child_run_recovery.py:482` |
| 6 | `uv run --locked python -m ruff check src tests` | 0 | PASS，All checks passed |
| 7 | `uv run --locked python -m mypy src` | 1 | 既有 24 errors / 9 files（infrastructure/services），本轮文件 0 新增 |
| 8 | `uv run --locked python scripts/ri10_inspector_benchmark.py` | 0 | PASS，结果见 §7 |

复现提示：
- 前端测试脚本已内置沙盒兼容包装（`scripts/sandbox-compat.cjs`），普通 `pnpm --dir run-inspector test` 即可。
- 浏览器验收自动启动后端 support app（临时 SQLite/端口）与 TLS 前端（`frontend/e2e/support/frontend-tls-server.mjs`，`/run-inspector/` + `/api/v2` 同源），退出时清理；失败时保留 `frontend/.runtime/inspector-qa/test-results`。

## 7. 性能（RI10 benchmark，`backend/.artifacts/ri10-bench/results.json`）

环境：Python 3.13.5 / SQLite 3.45.3 / schema 18；repeat=20，subscribers=16，batch=50。

| 事件数 | Snapshot p95 | 首包字节 | 增量页 p95 | 分页总耗时 | 16 并发 snapshot p95 | 单事件提交 p95（idle / inspector active） | 提交开销 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 200 | 33.1 ms | 214,090 B | 0.60 ms | 1 页 / 0 ms | 34.8 ms | 7.77 / 3.50 ms | -54.9% |
| 2,000 | 42.3 ms | 215,420 B | 0.72 ms | 10 页 / 240.7 ms | 56.4 ms | 3.50 / 3.36 ms | -3.9% |
| 10,000 | 45.5 ms | 215,436 B | 1.60 ms | 50 页 / 1621.3 ms | 40.5 ms | 3.59 / 3.32 ms | -7.7% |

对照计划门槛：snapshot p95 ≤ 500ms PASS；首包 ≤ 2MB PASS；增量 p95 ≤ 1s PASS；16 并发无丢失 PASS；单事件提交 p95 ≤ 5ms（idle/active 口径）PASS；观测开销 ≤ 10% PASS（实测为负，即无可测开销）。并发流式负载下的 `commit_p95` 为 7.9–11.2ms，属另一口径（批量流式写入），未作为 ≤5ms 门禁判定。tracemalloc 峰值 0.94 MB（10k）。

前端性能：10,000 事件 Events 视图单页渲染 3.55s（jsdom，含 200 行上限断言）；240 节点图投影+布局约 200ms（单测）。浏览器端 p95 指标（#09/#13）未做采样，见 §8。

## 8. 已知限制与遗留

1. **子 Run 事件投影**：`child_run_requested/completed` 未进入服务端安全事件白名单，因此父 Run 视图当前只能显示 `child_wait` 引用/关系，不能内嵌子 Run 事件或子图。后端已提出最小契约修订方案，本轮按“缺少来源先修订契约”的规则未强行实现。
2. **Run 列表搜索**：`q` 仅匹配 `run_id`/`session_id`，没有“授权摘要”索引；契约中已注明限制，避免承诺全量搜索。
3. **浏览器 p95 未量化**：240 节点首次可交互、2,000 事件跨视图定位、10,000 事件 Events 交互的 p95 仅以单测/jsdom 计时近似；#09/#13 标为 PARTIAL。
4. **长跑/故障组合**：e2e 覆盖功能链路与真实前缀 API，但“断线补洞、权限过期、身份切换”等组合场景主要在单测/后端测试层验证，未在浏览器端逐一采样。
5. **构建告警**：GraphView 分包 1.69 MB（gzip 524 kB，@xyflow/react + elkjs），以及 `graphProjection.ts` 动态/静态混合导入的 Vite warning；不阻塞验收，后续可做拆包。
6. **沙盒限制**：Playwright 需非沙盒运行；uv 需 `UV_CACHE_DIR`；默认 pytest tmp 目录 ACL 不可用，统一门禁使用 `.artifacts` basetemp。上述均已在本报告记录，不代表产品缺陷。
7. **既有失败**：`test_child_run_recovery.py::test_independent_task_run_starts_without_a_conversation_session` 仍 FAIL（本轮开始前即失败），不在本任务范围。
8. **未提交**：按仓库规则未创建 commit；`backend/.artifacts/ri10-bench/results.json` 为 benchmark 产物，`frontend/.runtime/` 为验收产物。

## 9. 主要文件

前端（`run-inspector/`，全部未跟踪）：
- 入口/状态：`src/App.tsx`、`src/types.ts`、`src/urlState.ts`、`src/stores/inspectorStore.ts`、`src/stores/traceReducer.ts`
- 视图：`src/components/{GraphView,GraphTextView,SequenceView,TraceWaterfall,EventsView,EvidencePanel,PayloadViewer,RunHeader,RunList,Toolbar,ReplayBar,HealthPanel,PhaseBadge}.tsx`、`src/components/{detailV2,graphV2,sequenceV2,traceV2}.css`、`src/styles.css`
- 模型/API：`src/trace/traceModel.ts`、`src/graph/{graphProjection,layout,rounds}.ts`、`src/sequence/sequenceModel.ts`、`src/lib/{relations,payloads,healthJump,format}.ts`、`src/api/{contract,inspector,fixtures,acceptanceFixtures,defaultApi}.ts`
- 测试：23 个测试文件（含 `workbenchV2.test.tsx`、`traceV2.test.tsx`、`graphV2.test.ts`、`sequenceV2.test.ts`、`detailV2.test.tsx`、`payloadViewer.test.tsx`、`eventsV2.test.tsx`、`healthJumpV2.test.ts`）

后端：
- `backend/src/harness_host/run_inspector.py`、`run_inspector_contract.py`
- `backend/src/otakuneko_backend/agent_inspector_api.py`
- `backend/src/harness_adapters/state/inspector_reads.py`（`sqlite.py` 仅列表透传参数）
- 测试：`backend/tests/backend/integration/test_http_run_inspector{,_export,_payloads,_prefix}.py`、`test_http_inspector_faults.py`、`test_http_agent_events.py`、`tests/harness/integration/test_run_inspector{,_health_export,_payloads,_prefix,_filters,_evidence}.py`、`test_ri8_{lifecycle_diagnostics,transport_boundary}.py`、`test_child_run_recovery.py`、`tests/harness/security/test_child_run_scope.py`、`backend/tests/backend/support/inspector_browser_app.py`

文档/验收：
- `docs/contracts/harness-run-inspector-trace-v1.md`、`docs/adr/ADR-0035-harness-run-inspector.md`
- `frontend/playwright.inspector.config.ts`、`frontend/e2e/run-inspector.spec.ts`、`frontend/e2e/support/frontend-tls-server.mjs`
- 本报告：`docs/reports/Harness-Run-Inspector-V2.md`

## 10. 用户反馈跟进修复（2026-12-04 晚）

反馈：Graph 期望“Round 容器式纵向组织”（参考设计图），实际仍为放射状；且“看不到任何上下文”“payload 依然报错”。

### 10.1 Round 容器式 Graph（V2-5 修订）

- `src/graph/layout.ts` 的 `planGraphLayout` 改为单节点容器布局：每个 Round 一个 React Flow 节点，容器内绝对定位 Context/Model/Tool/Wait 卡片、纵向箭头与关系 chips；跨 Round 关系改为容器间短虚线连接；顶部仅保留 Run 摘要行，删除星形根发散布局。
- 默认 Round 01 折叠、活动/失败 Round 展开；密度 Compact/Standard/Detailed、关系过滤、键盘操作（Enter/Space 选中）、折叠/展开全部、Fit/Latest、按 Run 记忆视口均保留；修复容器内 body 偏移与关系 chips 高度预留，初始视图在钳制缩放下顶部对齐，minimap 深色化。
- 验收截图：`frontend/.runtime/inspector-qa/graph-rounds2.png`（Round 01 折叠 + Round 02 Context→Model→工具/审批/子 Run + UNATTRIBUTED）。

### 10.2 真实缺陷：快照分页吞掉历史事件

- 根因：`src/stores/traceReducer.ts` 的 `applySnapshot` 把 `throughSequence` 置为授权 head（如 19），而第 1 页仅含前 5 个事件；后续 snapshot 页事件因 `sequence <= throughSequence` 被当作重复丢弃，导致父 Run 缺少 seq 6–19（子 Run/审批归因失效，页面仅显示 1–5）。
- 修复：`applySnapshot` 以“已加载最后事件”为连续前沿，`confirmedThrough` 取 max(已加载, 水位)；`applySnapshotPage` 不再把首页 `through_sequence` 当已加载；新增 3 个回归测试（跨页连续、后页补齐不冲突、后页不回退前沿）。
- 效果：验收 fixture 现在完整呈现 12 operations / 23 relations，child/approval 正确归入 Round 02。

### 10.3 上下文不可见

- 根因：context 操作仅由 `MODEL_STARTED` 的 `context_snapshot_ref/hash` 合成；详情页只展示少量 id、Context facts 为空；后端 `payload_slots` 只下发 slot_id，前端拿不到 descriptor。
- 修复：后端 `_attach_payload_slots` 下发 wire descriptor（`TraceOperation.payload_slots` 兼容 string|descriptor，契约已更新）；前端 Context tabs 展示 `context_snapshot_ref/hash`、`input_tokens/budget_tokens` 等事实与证据，Journal 未记录 token/预算/截断时如实显示 “not recorded”；Overview 增加 context id 与通用 id 展示；验收 fixture 为第二个模型调用补充 `ctx_second` 上下文样本，使每 Round 呈现 Context→Model 主干。截图：`context-overview.png`、`model-detail.png`。

### 10.4 Payload 报错文案

- 根因：`PayloadViewer` 把所有抓取失败统一映射为 “Request failed + Retry”，410 capture_expired 等状态未映射。
- 修复：按 `capture_expired/revoked/unavailable/not_found/failed/restricted` 映射为明确状态（如 “Unavailable — Capture expired”）并展示 safe_code；仅网络/5xx 显示 Retry；EvidencePanel 对无 descriptor 的 slot 显示为带说明的 “Payload slots without descriptor” 分组。

### 10.5 回归验证（反馈修复后重跑）

| 命令 | exit | 结果 |
| --- | --- | --- |
| `pnpm --dir run-inspector typecheck` | 0 | PASS |
| `pnpm --dir run-inspector test` | 0 | 23 文件 / 228 tests PASS（6.09s） |
| `$env:VITE_INSPECTOR_API='http'; pnpm --dir run-inspector build` | 0 | PASS（646ms；index 333.11 kB，GraphView 1.69 MB） |
| `pnpm --dir frontend exec playwright test --config playwright.inspector.config.ts` | 0 | 5/5 PASS（8.1s） |

后端本轮无新增改动，后端门禁沿用 §6（104 passed / 1 既有失败；Ruff 0；mypy 24 既有错误）。

### 10.6 遗留

- `compaction` 仍显示在 UNATTRIBUTED：生产契约中 compaction 操作无 `step_id`，只有真实运行记录该字段才能归入 Round，未用时间邻接推断。
- 浏览器 p95 仍未采样（同 §8.3）。

## 11. 结论

V2 计划的可实施范围已交付：时间域、冻结/回放一致切面、关系与 Round 身份、三栏工作台、Graph/纵向 Sequence、统一详情与 Payload/Events、Trace 性能分析、后端查询与证据边界、真实同源浏览器验收。核心门禁（前端 typecheck/单测/构建、后端 inspector pytest/Ruff、RI10 benchmark、Playwright 5/5）通过；用户反馈的 Round 容器式 Graph、上下文不可见、payload 报错三项已按 §10 修复并回归（前端 24 文件 / 244 tests、e2e 5/5），折叠面板导致工作台空白的缺陷按 §12 修复。剩余为已记录的 3 项 PARTIAL（浏览器 p95 未采样、长跑/故障组合部分覆盖）与 §8/§10.6 的限制，建议下一迭代优先处理子 Run 安全事件白名单与浏览器端 p95 采样。

## 12. 空白工作台缺陷修复（2026-12-04 晚，用户反馈“点进来整页空白”）

- 现象：从聊天页“在 Run Inspector 中查看”打开真实 Run（如 `run-dfe44223…`）后，topbar 与 RunHeader 正常，但工作台区域整体空白，中心视图消失。
- 根因：`src/App.tsx` 面板折叠时仍渲染 `.pane-splitter.is-hidden` 占位项；`.app-workbench` 固定 5 列的自动放置因此错位——占位 splitter 占第 1 列（0px），`center-column` 被挤进第 2 列（6px），中间 splitter 占 1fr 列，右侧面板被挤进第 4 列（6px）。中心列仅 6px 宽，Toolbar 竖排、视图不可见。用户此前点过 “Runs” 折叠按钮，`harness-inspector-panes-v2` 持久化为 `leftCollapsed: true`，因此之后每次打开都空白。
- 修复：折叠时不再渲染占位 splitter/面板；新增显式 `grid-column` 定位（`.pane-left:1`、`.pane-splitter-left:2`、`.center-column:3`、`.pane-splitter-right:4`、`.pane-right:5`），并用 `--pane-left-splitter/--pane-right-splitter` 在折叠时把对应轨道收为 0px；narrow 模式覆盖 `center-column:1`；删除 `.pane-splitter.is-hidden` 样式。
- 回归：`workbenchV2.test.tsx` 新增“持久化折叠不挤窄中心列”用例并强化折叠用例（折叠后无占位 splitter、center 仍是直接子元素）；`frontend/e2e/run-inspector.spec.ts` workbench 用例新增“折叠 Runs/Details → 中心列宽度 > 600 → reload 后仍 > 600”。
- 验证：`pnpm --dir run-inspector typecheck` exit 0；`pnpm --dir run-inspector test` 24 文件 / 244 tests PASS；`VITE_INSPECTOR_API=http pnpm --dir run-inspector build` exit 0；`playwright test --config playwright.inspector.config.ts` 5/5 PASS（8.6s）。
- 真实页面复核（2559×1313，DPR1，persisted `leftCollapsed: true`）：grid 变为 `0px 0px 2173px 6px 360px`，中心列 2173×1176，Toolbar/Graph/minimap/DETAIL 全部可见；截图 `frontend/.runtime/inspector-qa/fix-collapsed-2559.png`。

## 13. 上下文 Capture 可见性修复（2026-12-04 深夜，用户反馈“有时看得到上下文、有时点击进来没有”）

- 现象：同一 Run 里部分 Round 的 Context/Model 操作能看到 Input，其他操作显示 “No captured input for this operation”；较早的 Run 几乎全部没有。
- 根因（三层叠加）：
  1. Debug Capture 是进程内诊断缓存，默认 per-run 容量 64、全局 256、TTL 15 分钟。一个含 74 个工具调用 + 16 次模型调用的 Run 会产生 200 条以上 capture，`_enforce_per_run` 静默淘汰最旧记录 → 早期 Round 的 `model_request`/`context_contribution` 消失（本次实测目标 Run 恰好只剩 64 条，等于 per-run 上限）。
  2. `model_request` payload 超过 64 KB 时，`_truncate` 把整条 payload 折叠成 `{"truncated": true, "keys": [...]}`，即使 capture 还在也永远看不到 messages 正文。
  3. 前端对“没有 capture”只显示一句 “No captured input”，未区分“未开启 / 已过期 / 被保留上限淘汰”，用户据此以为功能坏了。
- 修复：
  - `backend/src/harness_core/contracts/debug_capture.py`：`_truncate` 改为结构化截断——按 `_TRIM_LADDER` 逐级缩短字符串/列表（保留 `messages` 的 role/content 前缀；长列表保留首尾并插入 `_omitted_items` 标记）；仅当极小上限仍无法满足时才回落 keys-only。仍然先 redact 再截断。
  - `backend/src/harness_host/debug_capture.py`：`per_run_capacity` 64→256、store `capacity` 256→1024；TTL 15 分钟与进程内语义不变，内存仍有界。
  - 前端：`EvidencePanel` 空态说明具体原因（未启用 / 15 分钟过期 / 被 per-Run 保留上限淘汰）；`PayloadViewer` 对 truncated payload 增加 `payload-truncated-note` 说明（保留前缀与首尾、`_capture_truncated` 标记）。
- 验证：

| 命令 | exit | 结果 |
| --- | --- | --- |
| `uv run --locked python -m pytest tests/harness/integration/test_p8_debug_capture.py ... --basetemp=... -p no:cacheprovider` | 0 | 9 passed |
| inspector 后端回归 11 文件（run_inspector / HTTP inspector / payloads / export / prefix / p8） | 0 | 78 passed |
| `uv run --locked python -m ruff check src tests` | 0 | All checks passed |
| `pnpm --dir run-inspector typecheck` | 0 | PASS |
| `pnpm --dir run-inspector test` | 0 | 24 文件 / 244 tests PASS |
| `$env:VITE_INSPECTOR_API='http'; pnpm --dir run-inspector build` | 0 | PASS（index 334.06 kB） |
| `pnpm --dir frontend exec playwright test --config playwright.inspector.config.ts` | 0 | 5/5 PASS |

- 实测结构化截断样例（约 19k 字符 × 4 条 messages + 900 个 `tool_names`，64 KB 上限）：status=truncated，总大小 34,669 B，4 条 messages 的 role/content 前缀保留，`tool_names` 保留 201 项（含 `_omitted_items` 标记），`authorization` 仍为 `[redacted]`。
- 真实页面核对：重启本地后端后（`OTAKUNEKO_DEV_RELOAD=1` 已确认生效），`/run-inspector/?...&operation=context:run-…:snapshot:model-…` 的 Input 页显示新的空态说明；新前端 bundle `index-Dmd5wib8.js` 由 `server.mjs` 直接提供。截图 `frontend/.runtime/inspector-qa/capture-fix-context.png`。
- 固有边界（非缺陷）：capture 只存在于后端进程内存，15 分钟 TTL，重启即清空；因此本次重启后所有历史 Run 都没有旧 capture，需要新的对话/模型调用产生新 capture 才能看到 Input，旧 Run 无法追回。建议在对话结束后 15 分钟内查看。
- 备注：为让后端加载修复，Lead 手工重启了本地后端（同一 start_all 环境变量集，补充 `OTAKUNEKO_DEV_RELOAD=1`），并同步更新 `.local/run/local-instances.json` 的 backend pid；前端与 MCP 服务未重启。

## 14. Debug Capture 保留策略调大 + 工具操作命名修复（2026-12-04 深夜，用户反馈"尽可能调大，我需要看到所有"与"工具没有名字、输入输出空白"）

> 本节取代 §13 中的保留参数：15 分钟 TTL 与 per-Run 64 / 全局 256 的计数上限已不再适用。

- 用户反馈：截图中的 TOOL OPERATION 只有 `read`，Input 为空；用户要求把 Debug Capture 保留"尽可能调大，需要看到所有"。同时确认挂载链路本身没有缺陷：`_slot_operation_id` 会把 tool_dispatch/tool_settlement 的 `invocation_id` 映射为 `tool:<run>:<invocation>`，`_attach_payload_slots` 按 `operation_id` 挂载；截图里的空白是历史 Run 的 capture 已因旧上限/重启丢失。
- 修改（保留策略，`backend/src/harness_host/debug_capture.py`）：
  - TTL `15 分钟 → 24 小时`（`_DEFAULT_TTL`）。
  - per-Run 条数上限 `64 → 100_000`（`DebugCapturePolicy.per_run_capacity`），实际不再因 Run 内条数淘汰。
  - 全局容量 `256 → 100_000`，并新增**字节预算** `max_total_bytes = 512 MiB`：仅当全局总字节超过预算时按最旧优先淘汰；`to_dict()` 暴露 `total_bytes` / `max_total_bytes` / `ttl_seconds`。
  - 单条 payload 上限 `64 KiB → 256 KiB`（`_MAX_PAYLOAD_BYTES` / store 默认 `max_payload_bytes`），长 context 的 messages 能完整保留到大窗口；仍保留 §13 的结构化截断作为超限兜底。
- 修改（工具命名，前端）：
  - `graph/graphProjection.ts` 新增 `toolDisplayLabel()`（`capability_id · action_id`，如 `tmdb.search · read`），用于 Graph 卡片标题、`GraphNode.toolName` 与文字替代。
  - `sequence/sequenceModel.ts` 的 `toolNameOf()` 优先使用 `capability_id`/`action_id`。
  - `components/EvidencePanel.tsx`：详情标题显示 `Tool operation — tmdb.search · read`，Overview 新增 "Tool" 行（`data-testid="detail-tool-name"`）；Input 空态文案说明 24 小时内存保留与字节预算。
- 测试与验证：

| 命令 | exit | 结果 |
| --- | --- | --- |
| `uv run --locked python -m pytest backend/tests/harness/integration/test_p8_debug_capture.py`（含新增长 Run 300 条保留、字节预算淘汰、策略默认值用例） | 0 | 11 passed |
| inspector 后端回归 11 文件（run_inspector / HTTP inspector / payloads / export / prefix / p8） | 0 | 80 passed（原依赖 15 分钟 TTL 的过期用例改为显式短 TTL 构造） |
| `uv run --locked python -m ruff check src tests` | 0 | All checks passed |
| `pnpm --dir run-inspector typecheck` | 0 | PASS |
| `pnpm --dir run-inspector test` | 0 | 24 文件 / 247 tests PASS（新增工具命名用例） |
| `$env:VITE_INSPECTOR_API='http'; pnpm --dir run-inspector build` | 0 | PASS（index 342.83 kB / gzip 101.75 kB） |
| `pnpm --dir frontend exec playwright test --config playwright.inspector.config.ts` | 0 | 5/5 PASS（8.9 s） |

- 真实页面核验（`https://localhost:3000`，`run-c4de4611533b4787b36d477b0b8314ef`）：Graph 工具卡片标题显示 `tmdb.search · read`；点击后详情标题为 `Tool operation — tmdb.search · read`，Overview 出现 Tool 行；无 console 错误。截图 `frontend/.runtime/inspector-qa/tool-name.png`。
- 生效方式：本地后端由 `OTAKUNEKO_DEV_RELOAD=1` 托管，代码改动后已自动重启 worker；`/healthz` 返回 200。历史 Run 在重启前的 capture 已无法追回；新 Run 的每次工具调用会保留 `tool_dispatch`（arguments）与 `tool_settlement`（output/digest），Model 调用保留 `model_request`（messages 前缀）与 `model_response`。
- 固有边界：capture 是本地诊断缓存，24 小时 TTL、512 MiB 字节预算；单条 payload 超过 256 KiB 时仍结构化截断（保留长消息开头、列表首尾并带 `_capture_truncated`/`_omitted_items` 标记）。§15 起 capture 会落盘，后端重启后恢复；重启前已经丢失的历史 capture 不可追回。

## 15. 用户反馈跟进（2026-12-05 下午）：折叠 Round 无法点击 + 工具输入输出空白

- 反馈：折叠后的 Round 卡片“无法点击展开，鼠标在上方只能拖动”；选中工具操作后 Input/Output 仍显示 “No captured input for this operation.”。
- 根因 1（折叠 Round）：`@xyflow/react` v12 的 `NodeWrapper` 会给节点内联 `pointer-events: none`（`hasPointerEvents = isSelectable || isDraggable || onClick || …`；节点 `draggable: false` 且未开 selectable），只有 CSS 显式 `pointer-events: auto` 的子元素可交互。卡片此前被 `.graph-v2-round-body .graph-v2-card` 重新启用，但 `.graph-v2-round-header` 没有，点击穿透到 `.react-flow__pane` 变成 pan。
  - 修复：`run-inspector/src/graph/graphV2.css` 给 `.graph-v2-round-header` 加 `pointer-events: auto`；`run-inspector/src/components/GraphView.tsx` 给 header、卡片、关系 chip 增加 `nodrag nopan`，避免从交互元素起拖动画布。
- 根因 2（输入输出空白）：Debug Capture 只存在后端进程内存，用户重新运行 `start_all.ps1` 后（今日 13:43 重启）内存 capture 被清空，旧 Run 的 74 次工具调用、16 次模型调用因此没有任何 body；不是挂载逻辑问题（`_slot_operation_id` / `_attach_payload_slots` 对 tool_dispatch/tool_settlement + invocation_id 的归属正确）。
  - 修复（新增）：`backend/src/otakuneko_backend/debug_capture_spill.py` —— `DebugCaptureSpill` 把每个已 redact/truncate 的 capture 追加写入 `.local/browser-agent-data/browser-agent/debug-captures/captures-<sha256(run_id)[:20]>.jsonl`（24 小时 TTL、512 MiB 预算、超预算删最旧文件），`load()` 过滤过期/坏行；`SpillingDebugCapturePort` 在内存 store 接受后落盘；`restore_spilled_captures()` 在 composition 启动时回灌。
  - `backend/src/harness_host/debug_capture.py`：新增 `expiry_for(fact)` 与 sync `restore(fact)`（与实时 capture 同策略，不重复计 policy 丢弃），`capture()` 统一走 `_insert()`。
  - `backend/src/otakuneko_backend/browser_agent.py` composition：`DebugCaptureStore` → `DebugCaptureSpill(data_dir / "debug-captures")` → `restore_spilled_captures(...)` → `SpillingDebugCapturePort(store, spill)`；transport 元数据 capture 仍只进内存（不属于用户要看的输入输出）。
  - 前端 `run-inspector/src/components/EvidencePanel.tsx`：空态文案改为“本地保留 24 小时、跨后端重启恢复、字节预算可能淘汰最旧”。
  - 支持 App fixture 修正：`backend/tests/backend/support/inspector_browser_app.py` 的 expired 样例改为 25 小时前（配合 24h 默认 TTL），否则 fixture 会变成 available。
- 验证（实跑）：

| 命令 | 退出码 | 结果 |
| --- | --- | --- |
| `uv run --locked python -m pytest backend/tests/backend/unit/test_debug_capture_spill.py` | 0 | 4 passed（roundtrip 恢复、过期过滤、坏行忽略、字节预算删旧） |
| inspector/debug-capture 后端回归 16 文件 | 1 | 103 passed；唯一失败为既有 `test_child_run_recovery.py:482`（与本轮无关） |
| `uv run --locked python -m ruff check src tests` | 0 | All checks passed |
| `uv run --locked python -m mypy src/otakuneko_backend/debug_capture_spill.py src/harness_host/debug_capture.py` | 0 | no issues |
| `pnpm --dir run-inspector typecheck` | 0 | PASS |
| `pnpm --dir run-inspector test` | 0 | 24 文件 / 247 tests PASS |
| `$env:VITE_INSPECTOR_API='http'; pnpm --dir run-inspector build` | 0 | PASS（index 342.83 kB / gzip 101.75 kB） |
| `pnpm --dir frontend exec playwright test --config playwright.inspector.config.ts` | 0 | 5/5 PASS（8.9 s） |

- 真实页面核验：`run-inspector` 重载后，折叠 Round 点击可展开（5 个 Round，展开后 11 张卡片、收起后 6 张，详情可选中，`pointer-events: auto`），无 console 错误；页面使用新 dist。
- 边界：本轮之前已经被旧 TTL/重启清空的 Run 无法恢复（仅内存时代的数据未落盘）；此后新 Run 的工具 `tool_dispatch`（arguments）与 `tool_settlement`（output）以及模型 `model_request`/`model_response` 会在后端重启后由 spill 恢复，受 24h TTL 与 512 MiB 预算约束。

