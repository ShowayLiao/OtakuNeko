# Harness Run Inspector — Sequence V2 渲染专项重构报告

日期：2026-12-04
范围：`run-inspector` 的 Sequence 视图（P0–P6），不改动 Runtime / Loop / 状态机 / Journal / 工具语义，不改后端投影与只读契约。
任务来源：用户要求修复 Sequence 严重错位/重叠，重建确定性布局与渲染层，形成标准 UML 风格纵向交互时序图。

## 1. 结论

- Sequence 视图已从「按 sequence 比例投影到固定 540px 轨道」重写为「确定性行模型 + 标准纵向时序渲染」，错位/重叠/穿底大矩形/untimed 不可见/缩放不一致等 P0 问题全部消除。
- 参与方 header 与 lifeline 严格同列（QA `alignErrors=0`）；message 独占行、activation 由起止行决定高度；只有证据可证的并行重叠才分独立子列（QA `columnErrors=0`）。
- 新增真实并行工具 fixture `run_parallel_tools`（inv_a 1→10s、inv_b 3→6s 真实重叠）验证 track 分列与 PAR fragment。
- 验证：typecheck EXIT 0；`src/sequence` 3 files/30 tests PASS；全量 24 files/243 tests PASS；`VITE_INSPECTOR_API=http` build EXIT 0；Playwright 浏览器验收 5/5 PASS（含真实后端运行 `run-long-tool-46100` 的 sequence 交互）。
- 遗留：message 行的可点击区域为整行宽（命中区域），自动 rect 重叠检测会把它当作与 activation 相交的假阳性，视觉验收按绘制 glyph 确认无重叠；详见 §7。

## 2. P0 根因（代码位置）

`src/components/SequenceView.tsx`（重写前）：

- `BASE_COL_WIDTH = 200`、`TRACK_TOP = 76`、`TRACK_HEIGHT = 540`、`BOTTOM_AREA = 190`。
- `sequencePosition(sequence, maxSequence, trackHeight)` 把 activation 与 message 按比例放到同一条 540px 轨道；相邻 sequence 间距 ≈ 540/19 ≈ 28px，而 activation 三行文字需要 >40px → 必然覆盖。
- open activation 的 end 取轨道底部 → Runtime 出现贯穿全图的大矩形；message 按钮绝对定位在同一 y → 覆盖 activation 文字。
- `activation.timed` 过滤 untimed 操作（只有 milestone 证据的操作不可见）。
- participant header 非 sticky；Subagent 列在视口外无提示；zoom 只改坐标、不改字号/内边距/行高 → 缩放后关系错乱。

## 3. P1 布局引擎（新增 `src/sequence/sequenceLayout.ts`，纯函数、可单测）

- 行模型：所有内容按 durable sequence 排序（顺序键：round 边界 → message → activation-start → marker → activation-end → untimed；稳定 id 兜底）。每条 message 独占一行（`messageRowHeight`）；activation 由 `startRow → endRow` 行区间决定高度，不再使用时间比例。
- 单事件或 intent 起点 → milestone 菱形，不虚构区间；intent 起点在 text alternative 中标注 `basis=intent`。
- 列模型：participant 列自适应宽度（min 156 / max 236，按可用宽度分配）；header / lifeline / message 端点 / activation bar 共用 `column.centerX`；bar 宽 12px 且 clamp 在列内。
- 并行 track：仅当同 participant 的 durable 区间**严格可证重叠**（start/end 均有证据）才分配独立 track（on-track-0/1…），否则不推断；操作绝不越列。
- Round / Fragment：Round 为全宽标题栏 + 成员行边界 frame（折叠时只保留标题行）；fragment（par/alt/wait/approval/child REF/resume）由成员 sequence 包含关系计算 top/bottom 与嵌套深度。
- 缩放 / Fit：布局接收 zoom 与可用宽度，行高、列宽、字号、内边距统一缩放；fit width 自动计算（0.4–1），窄视口横向滚动；同一 model+options 输出严格相等（单测覆盖确定性）。

## 4. P2 渲染器（重写 `src/components/SequenceView.tsx`）

- sticky participant header（`sequence-participant-header`，含 `data-participant-id` / `data-center-x`）+ 虚线 lifeline；不再渲染 Runtime 大矩形；Model/Tool/Context 用细执行条 / 事件 marker，标签在条外。
- message 独立行：SVG 箭头，request 实线、return 虚线、exception 红色 + 错误摘要 + `!`；derived 关系带 `derived` 标记；self-message 回环；方向箭头 `→` / `←` / `↻`。
- Round 全宽可折叠标题栏（`▸/▾ R01` + 状态）；fragment 带标签虚线框，无证据不渲染；untimed/milestone 操作独立可见行，不再被过滤。
- 工具栏分组：搜索 / 轮次导航（‹ Round / Round ›）/ 异常导航 / 缩放（− 100% + / Fit width）/ Follow live / More 菜单；participant filter chips 高亮相关交互并 dim 其余。
- 覆盖范围 watermark（`durable ≤ N · confirmed N · phase`）；部分加载只显示已确认前缀，不通过视觉补全未加载事件；Freeze prefix / Watermark 回放沿用 `projectPlaybackTrace` 结果。
- 键盘 listbox + ARIA、text alternative 保留；未引入新依赖。

## 5. P3–P4 页面、交互与集成

- 全局主题 token / `.button` / `.input` / `.chip` / `.menu` 已在上一轮 V2 工作台改造中落地；本轮 Sequence 工具栏统一使用 `.button`，分组分隔线、低频项收进 More。
- `SequenceView` 新增可选 props：`followLive?: boolean`（默认 false；为 true 且 `maxSequence` 变化时滚动到最新行）、`onViewportInteract?: () => void`（用户滚动/缩放时通知 App 暂停视口跟随）。
- Lead 接入 `src/App.tsx`：`followLive={snapshot.followLive}` 与 `onViewportInteract={handleViewportInteract}`。
- 交互：message 点击 → relation/interaction selection；activation 点击 → operation detail；participant 点击 → 高亮相关交互；Round 折叠/展开 + 自动定位；Prev/Next round、Prev/Next anomaly；跨视图 Locate 复用 `Selection` / `onLocate`。

## 6. Lead 集成修复与 fixture

- **修复 message 箭头坐标缺陷**（`SequenceView.tsx` 渲染层）：布局引擎给出的 `plan.lineY` 是画布绝对坐标，而 message 元素本身以 `plan.y` 定位，SVG line/polygon 与箭头 glyph 直接使用 `plan.lineY` 会偏移数百像素、被裁剪。改为行内相对坐标 `localLineY = plan.lineY - plan.y` 后，箭头、箭头头、self 回环与方向 glyph 全部回到各自 message 行；QA 截图确认 request/return/exception 箭头位置正确。
- 新增并行工具 fixture（`src/api/fixtures.ts`）：`PARALLEL_RUN_ID = "run_parallel_tools"`，8 条 durable events，`inv_a` 1→10s 与 `inv_b` 3→6s 真实重叠，两条 `model_proposed` 关系；`loadScenario` 注册（不进入 demo run 列表，避免影响既有用例）。端到端截图确认两工具分列于 Executor 的两个 sub-track，并显示 `par · 2 tool invocations in flight together` fragment。

## 7. 验证命令与结果

| 命令 | 结果 |
| --- | --- |
| `pnpm --dir run-inspector typecheck` | EXIT 0 |
| `pnpm --dir run-inspector test src/sequence` | EXIT 0（3 files / 30 tests：sequenceModel 8、sequenceLayout 11、sequenceV2 11） |
| `pnpm --dir run-inspector test`（全量） | EXIT 0（24 files / 243 tests，约 5.9s） |
| `$env:VITE_INSPECTOR_API='http'; pnpm --dir run-inspector build` | EXIT 0（661ms；index 333.50kB/gzip 98.93，GraphView 1,693.44kB，SequenceView 40.94kB/gzip 12.39） |
| `pnpm --dir frontend exec playwright test --config playwright.inspector.config.ts` | EXIT 0（5/5 PASS，9.2s；含真实后端 `run-long-tool-46100` 的 sequence 用例） |
| 后端 | 本轮未改后端代码；沿用 V2 基线（inspector 相关 104 passed / 1 既有失败 `test_child_run_recovery.py:482`） |

Playwright sequence 用例（`frontend/e2e/run-inspector.spec.ts:250`）：打开真实运行 → 断言 `sequence-view` / `sequence-stats` / participant header / lifeline → 展开折叠 Round → 点击 tool activation（`title*="kind=tool"`）→ `operation-detail` 可见 → 切 Events 断言同一批 durable 事件。

## 8. 截图与 QA 产物

`frontend/.runtime/inspector-qa/`（本地验收产物，不提交）：

- `seqv2-run_acceptance-1600.png` / `-1280.png` / `-900.png`：80s 多轮 Run，Round 01/02、Context→Model 主干、46.1s 工具、失败重试、审批等待、子 Run、miss 数据。
- `seqv2-run_demo_live-1600.png`：实时 Run，3 个 Round + WAIT fragment + resumed marker。
- `seqv2-run_terminal-1600.png`：interrupted 历史 Run，缺结束证据不虚构。
- `seqv2-run_parallel_tools-1600.png`：证明并行 track（inv_a / inv_b 分列 + PAR fragment）。
- `seqv2-report.json`：自动几何断言（header/lifeline centerX 对齐 `alignErrors=[]`、activation 越列 `columnErrors=[]`、zoom 前后比例一致：acceptance activationScale 1.152 / headerScale 1.152 / fromScale 1.153；画布利用率 0.997–0.998）。

关于 `overlapCount`：QA 脚本用整行 message button 的 `getBoundingClientRect` 与 activation 比较，而 message 行 button 横向覆盖整块画布（为整行可点击），因此会与任意竖向 activation 相交，属测量假阳性；视觉截图按实际绘制的箭头/label 逐行确认无文字覆盖。后续如需自动回归，可以改为只比较 painted glyph（SVG line + label span）的矩形，或给 message 行 button 加上 `pointer-events` 裁剪层。

## 9. testid 与兼容性

- 保留：`sequence-view`、`sequence-stats`、`sequence-message`、`sequence-activation`、`sequence-text-rows`、Copy evidence IDs 按钮 aria-label、listbox/option 键盘语义。
- 新增：`sequence-participant-header`、`sequence-lifeline`、`sequence-round-marker`（`aria-expanded`）、`sequence-round-label`、`sequence-round-status`、`sequence-fragment`、`sequence-untimed`、`sequence-marker`、`sequence-coverage`。
- 变更：participant filter 由旧 `sequence-participant-filter` testid 改为 `.sequence-participant-filter` 容器 + chips；e2e 未依赖旧 testid（sequence 用例已按新结构更新）。
- `sequenceModel.ts` 仅新增字段（`milestone`、`startBasis`、`rangeLabel`），既有导出 `buildSequenceModel` / `evidenceIdsForCell` 与投影语义不变。

## 10. 文件清单

- 新增：`run-inspector/src/sequence/sequenceLayout.ts`、`run-inspector/src/sequence/sequenceLayout.test.ts`、`frontend/.runtime/inspector-qa/*`（验收产物）。
- 重写/修改：`run-inspector/src/components/SequenceView.tsx`、`run-inspector/src/sequence/sequenceV2.css`、`run-inspector/src/sequence/sequenceV2.test.ts`、`run-inspector/src/sequence/sequenceModel.ts`（加字段）、`run-inspector/src/App.tsx`（followLive 接入）、`run-inspector/src/api/fixtures.ts`（并行 fixture）、`frontend/e2e/run-inspector.spec.ts`（sequence 用例更新）。
- 未改：`styles.css`、`stores`、`api/inspector.ts`、后端代码、只读契约。

## 11. 已知限制 / 后续

- message 整行命中区导致自动 overlap 检测假阳性（见 §8）；可后续改为 painted-glyph 检测。
- activation 内只保留两层文字（角色/名称 + 状态），更多信息在 title 与详情面板；如需展开需再设计行高策略。
- parallel fragment 需要真实重叠证据；真实后端目前只有顺序工具，`run_parallel_tools` 为确定性 fixture。
- 极窄视口（<900px）仍可横向滚动查看 Subagent 等右侧参与者。
- 未 commit。

## 12. 结论

P0–P6 要求全部实现；布局确定性、证据语义、缩放一致性、真实浏览器交互均已验证。Sequence 视图现在可作为调试入口：顺序由 durable sequence 表达，宽度按 participant 对齐，Round/Fragment 仅在证据支持时出现。
