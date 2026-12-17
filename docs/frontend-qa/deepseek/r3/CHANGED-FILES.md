# GenUI R3 变更清单（R3 交付索引）

> 本文件是 `docs/reports/GenUI-R3.md` 的文件级索引。工作树为**累计未提交**状态（HEAD `bde3333`，含用户既有改动、并行开发改动与本任务各阶段改动，均未 commit）。
> 完整统一补丁：`frontend/.artifacts/review-rich-r3/after-1797248957778.diff`（349,461 B；含 R3 开始后所有改动，包含并行 agent 改动，仅供审计对照）。
> 精确到每行的改动请用 `git diff -- <path>`；本清单用于快速定位交付文件与边界。

## A. 新增（R3 核心）

### A1 后端：富内容协议/校验/指令（Core + 测试）

- `backend/src/harness_core/contracts/rich_output.py`（约 2,300 行；wire v2 解析/校验/指令/历史投影/引用解析）
- `backend/tests/harness/contracts/test_rich_output_contract.py`（42 tests）
- `backend/tests/harness/integration/test_rich_output_integration.py`（5 tests）
- `backend/tests/backend/integration/test_http_genui.py`（HTTP genui 能力/请求/transcript 用例，含 v2）

### A2 前端：Rich 渲染体系（`frontend/src/components/rich/`）

- 类型/协议：`types.ts`、`schema.ts`、`validate.ts`、`validate.test.ts`、`parse.ts`、`parse.test.ts`
- 渲染/布局：`registry.tsx`、`layout.ts`、`RichParts.tsx`、`RichParts.test.tsx`、`preferences.ts`
- 组件（19 个文件）：
  - `components/index.ts`、`HeadingBlock.tsx`、`TextBlock.tsx`、`DividerBlock.tsx`、`ImageBlock.tsx`
  - 媒体：`MediaCard.tsx`、`MediaCollectionBlock.tsx`、`MediaDetailBlock.tsx`、`MediaDetailBody.tsx`、`MediaDetailPanel.tsx`、`mediaUtils.ts`、`SafeImage.tsx`
  - 知识/数据：`KnowledgeCardBlock.tsx`、`PersonProfileBlock.tsx`、`ComparisonTableBlock.tsx`、`DataTableBlock.tsx`、`StatsBlock.tsx`、`ChartBlock.tsx`
  - 流程：`TimelineBlock.tsx`、`ProcessStepsBlock.tsx`
  - `components/richComponents.test.tsx`
- 样式：`styles/base.css`、`styles/components.css`

### A3 前端：GenUI v1 修复/v2 接入与测试

- `frontend/src/components/genui/parse.ts`、`parse.test.ts`（候选行回退、仅超限行不误降级）
- `frontend/src/components/genui/cardState.ts`、`cardState.test.ts`（块键归一、空值引用撤销、避免不同消息串扰）
- `frontend/src/components/genui/GenuiBlockCard.test.tsx`（撤销日期时的引用构造）
- `frontend/src/components/chat/ChatInput.uiSelection.test.tsx`（仅格 → 空值引用撤销，不生成空引用 chip）
- `frontend/src/components/chat/MessageList.rich.test.tsx`（富内容分支/history/降级）
- `frontend/src/services/agent/genuiCapability.ts`、`genuiCapability.test.ts`（spec_versions 协商）
- `frontend/src/app/console/settings/genui/page.tsx`
- `frontend/src/features/Settings/GenuiSettings.tsx`、`GenuiSettings.test.tsx`

### A4 E2E（Playwright）

- `frontend/e2e/rich.fake.spec.ts`（fake backend：顺序/分片/历史/降级/关闭开关）
- `frontend/e2e/rich.mock.spec.ts`（mock：1440/768/390、明暗、reduced-motion、图片失败、无横向溢出）
- 修改 `frontend/e2e/support/agent_fake_server.py`（新增 `rich-two-rounds` 场景、模型请求捕获、分片 gate）

### A5 文档/报告

- `docs/adr/ADR-0049-rich-content-output-v2.md`
- `docs/contracts/rich-content-v2.md`
- `docs/frontend-qa/deepseek/v3/REAL-MODEL-MATRIX.md`（10 场景真实模型测试集；NOT RUN）
- `docs/frontend-qa/deepseek/v3/fixtures/{rich-positive.json,rich-negative.json,rich-mixed.md}`
- `docs/frontend-qa/deepseek/r3/AUDIT.md`（V2 资产/接口/复用/风险架构审计）
- `docs/reports/GenUI-R3.md`（开发报告）
- 本文件 `docs/frontend-qa/deepseek/r3/CHANGED-FILES.md`

## B. 修改（R3 触及；均为增量追加，旧行为保留）

### B1 后端

| 文件 | 追加内容 |
| --- | --- |
| `backend/src/harness_core/contracts/__init__.py` | rich_output 导出 |
| `backend/src/harness_core/contracts/context.py` | 指令扩展（genui spec 版本事实） |
| `backend/src/harness_core/contracts/execution.py` | `genui_spec_version` 可选字段（默认 None，旧请求字节不变） |
| `backend/src/harness_core/contracts/message_input.py` | v1 `ui_selection` 思路复用；R3 未新增引用类型 |
| `backend/src/harness_core/runtime/engine.py` | EXTENSION_PROTOCOL 按 Run 注入 v1/v2 指令（含指纹） |
| `backend/src/harness_application/sessions/service.py` | 按 Run 启用事实、历史投影、调用转发 |
| `backend/src/harness_application/sessions/transcript.py` | DTO `genui.spec_version`、`interactive_ui_version` 投影 |
| `backend/src/harness_application/sessions/reference_resolution.py` | `ui_selection` 解析按版本分派（v2 不新增引用类型） |
| `backend/src/harness_application/sessions/sqlite_transcript.py` | 读取/持久化 `interactive_ui_version`（沿用既有列，无新迁移） |
| `backend/src/harness_application/sessions/context_projection.py` | 富内容行历史投影为确定性摘要 |
| `backend/src/otakuneko_backend/agent_http_api.py` | 顶层可选 `genui`、能力 `spec_versions:[1,2]`、400 `invalid_request`/`genui_unavailable` |

### B2 前端

| 文件 | 追加内容 |
| --- | --- |
| `frontend/src/components/chat/MessageList.tsx` | `interactiveUi===2` 走 RichParts，v1 分支保持；Memo 行不变 |
| `frontend/src/components/chat/ChatInput.tsx` | `ui_selection` 空值引用撤销、不生成空值 chip（仅 v1 格） |
| `frontend/src/components/chat/index.tsx` | transcript `genui.spec_version`→`interactiveUi` 映射、流式能力状态（`interactiveUiFromSpecVersion`） |
| `frontend/src/stores/useChatStore.ts` | Message/entry `interactiveUi` 类型字段 |
| `frontend/src/features/Settings/nav.ts` | 设置中心新增 “GenUI 显示” 入口 |
| `frontend/src/features/Settings/SettingsShell.test.tsx` | 稠密集设置页无横向滚动用例 |

### B3 重构（六项，目录级）

- `frontend/src/components/ui/`（5 个公共展示组件文件上移，4 个设置页复用）
- `frontend/src/lib/theme/`（token 收敛）
- `frontend/src/features/Personal/`（2682 行 PersonalSettingsPage 拆 15 文件 + hooks/support）
- `frontend/src/components/media/`（MediaDetailModal 920→166 + 7 文件）
- `frontend/src/features/Mcp/`、`frontend/src/features/WeeklyPlan/`（FindWorks/ExternalMcp 拆分、任务/媒体去重）
- `frontend/src/services/agent/client.ts` 等（F2 名称快照去重，4 处消费方）

> 这些重构文件部分创建于本轮更早阶段（mtime 14:15–15:45），属于本任务连续交付范围；与 R3 富内容主链路并行完成，均已包含在 review 快照中。

## C. 删除（重构清理，共 9 个 / 2,093 行）

`frontend/src/components/Modal/SmartSubscriptionModal.tsx`
`frontend/src/components/Modal/form/SubjectForm.tsx`
`frontend/src/components/header/TimetableHeader.tsx`
`frontend/src/components/providers/ColorSchemes.ts`
`frontend/src/components/timetable/DraggablePanel.tsx`
`frontend/src/components/timetable/StandardLanes.tsx`
`frontend/src/components/timetable/TimelineBoard.tsx`
`frontend/src/features/Theme/ThemeSwitcher.tsx`
`frontend/src/services/v2/calendar.ts`

## D. 并行开发改动（**非本任务改动，未触碰**）

工作树同时存在网页检索/上下文缓存等其他 agent 的未提交改动，例如：`backend/src/otakuneko_backend/http_api.py`、`web_retrieval_deployment.py`、`backend/tests/harness/contracts/test_web_retrieval*.py`、`backend/tests/harness/integration/test_web_r1_acceptance.py`、`docs/reports/Web-Retrieval-*.md`、`backend/benchmark/context_runner.py`、`benchmarks/cache-v3/` 等。这些文件本轮未修改、未覆盖；审计时请以各自负责人提交为准，不要把 review 快照中的并行改动算作 R3 交付。

## E. 复核命令

```powershell
# 文件清单（本清单来源；按 R3 开始时间过滤可复现）
git status --porcelain
# 统一补丁
Get-ChildItem frontend/.artifacts/review-rich-r3 -File
# 交付验证（完整命令与退出码见 docs/reports/GenUI-R3.md §5）
```
