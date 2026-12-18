# ADR-0048：GenUI 交互式输出 v1（回答内交互卡片）与 `ui_selection` 引用

- 状态：Proposed（2026-12-14 提案；本 ADR 未接受前不得宣称已批准。V2.0–V2.2 按此提案实现并验证，接受与否由 Owner/Codex 复审决定）
- 日期：2026-12-14
- 依据：[RUN-V2 任务书](../frontend-qa/deepseek/RUN-V2.md)、[V2 契约提案](../frontend-qa/deepseek/v2/CONTRACT-PROPOSAL.md)
- 契约：[GenUI Interactive Output Contract v1](../contracts/genui-interactive-output-v1.md)
- 前置契约：[Structured Message Input Contract v1](../contracts/structured-message-input-v1.md)、ADR-0031、ADR-0033、ADR-0038/0039、ADR-0022（引用与上下文投影）
- 迁移：Journal schema 18 不变（能力事实随 `run_admissions.request_json.run_options` 持久化）；Transcript schema 14→15（新增 `interactive_ui_version`，可空，旧行不变）

## 背景

现有主聊天只能输出 Markdown 文本，用户需要多选、日期、有限选项等交互时 JSON 与拼装成本高、易误解。前端 `frontend/lab/genui` 已有 L2 原型（白名单原语、校验、流式、草稿、持久化），但只存在独立实验页，未接入正式聊天。V2 目标是在正常聊天首页直接出现 AI 生成的交互卡片，用户选择进入现有输入框引用草稿，确认后走既有结构化引用发送链路，下一轮模型能读到可读的选择与备注；同时保持纯文本、旧协议、旧引用、历史/压缩/恢复语义和 F1 性能收益不变。

## 决策

1. **能力协商与 Run 级启用**：POST `/api/v2/runs` 顶层新增可选 `genui: {spec_version: 1}`（不进入 `input`，旧请求字节不变）；仅当部署开关启用且版本受支持时接受，缺失即普通 Run。能力经既有 `POST /api/v2/agent/models/capabilities`（body `{"schema_version":"1.0","model":…}`）响应新增的顶层 `genui.spec_versions` 公布，客户端只在看到 `1` 时携带该字段；不得用用户正文/关键词在服务端猜测或触发。启用事实写入该 Run 的 `RunRequest.run_options["genui"]`（沿用 `run_admissions.request_json` 持久化，准入指纹自动覆盖），重试/恢复以规范请求为准。
2. **输出复用公开回答文本通道**：启用 Run 的模型指令追加一节稳定的“交互卡片输出规则”（`InstructionComponent` kind=`EXTENSION_PROTOCOL`，component id=`genui-output-v1`，version 1）。回答正文中，顶层独占一行以 `:::otaku-ui-v1 `（前缀后一个 ASCII 空格）开头、后接单行紧凑 JSON `{"specVersion":1,"root":...}`；该行终止于换行。普通 Markdown、代码围栏、引用块、用户正文与工具/活动内容不解析。单行上限 16 KiB、单条回答最多 6 块，超限只忽略该行并继续后续文本。模型不配合时不产生卡片，对话继续，不重试不纠偏。
3. **解析与展示只在正式前端生产组件内**：`frontend/src/components/genui/` 提供 schema/validate/parse/registry/渲染，禁止 import `@/lab/*`；lab 保留为回归入口。解析按行增量进行，完整合法块立即展示并可交互，其余文本继续流式；历史恢复/结算/重连用同一解析器幂等收敛。非法块降级为可读静态提示，不显示原始 JSON、不执行、不影响相邻块。卡片仅在有 `interactive_ui_version` 的 assistant 消息上渲染（历史未启用能力的相同字符串不得激活）。
4. **提交只写本地草稿，用户确认才发送**：卡片按钮 action 固定为 `addSelectionToComposer`；点击只向现有 Composer 引用区加入 `ui_selection` 引用（同来源替换、跨块/跨回答可合并、删除后不复活），不创建 Run、不调用工具、不自动发送。发送继续复用现有 `input:{text,references}` 路径；失败恢复沿用现有草稿快照。
5. **服务端重新授权，客户端不可信**：`ui_selection` 引用只在应用层解析：以 `message_id` 取当前身份/会话内已提交 assistant 条目，要求 `revision_id` 等于其 `source_version`、条目 `interactive_ui_version=1`；用与展示同源的解析器重算块序号，要求该块为合法 spec、包含被声明为非只读的 `ChoiceGroup`/`DatePicker` 控件与来源覆盖该控件的 `addSelectionToComposer` 按钮；逐值校验选项唯一/多选规则/真实日历与声明 min/max。任一失败整条请求拒绝（沿用 `reference_rejected:<安全原因>`），不静默剔除后发送，不新增模型调用。引用不授予权限/审批/工具调用能力。
6. **对象与上下文投影**：`ui_selection` target 为 `{message_id, revision_id, block_index, control_id, values[]}`，沿用 16 条上限、65,536 字节与规范 JSON。展示快照由服务端生成并冻结（控件名 + 已选标签/日期），不参与语义版本。模型输入投影为确定性可读文本（控件名/选项名/日期/用户备注），不收原始 JSON。历史上下文对启用条目的协议行以确定性摘要替换（控件种类/标签/选项名，无整段 JSON）；正文、`source_version`、`content_digest`、引用/引用快照与旧引用语义不变。
7. **兼容与回退**：旧客户端不携带 `genui` 字段 → 不注入指令、不接受新引用、行为字节不变；旧服务器遇新字段返回明确不支持错误（客户端仅对受支持版本携带）。旧 Transcript 行 `interactive_ui_version` 为空。部署关闭开关 = 无指令、无新引用、历史卡片只读降级，一个开关回退；不新增破坏性迁移。
8. **顺序与边界**：先契约/校验/模型注入/准入，再正式前端渲染与流式，再发送与下一轮端到端；正式入口必须同时通过离线测试替身与真实前端-后端请求链路。不改变 Runtime 的 Run 状态权威、Session 归属、审批与权限边界；不做独立仪式台/固定演示数据/关键词触发；不进入 V2.3。

## 现有契约与生效条件

| 基线 | 修订及生效阶段 |
|---|---|
| Agent HTTP `/api/v2/runs` 顶层严格白名单，`schema_version:"1.0"` | 新增可选 `genui` 键；缺省请求逐字节不变；无效/未支持版本返回既有错误封装（400/403） |
| `RunRequest.run_options`（web_retrieval 等既有扩展） | 新增 `genui={spec_version}`；参与准入指纹与恢复；不进 `input` |
| `InstructionComponent` 静态顺序 base→profile→trust_boundary→extension_protocol→configured（`context/builder.py`） | `EXTENSION_PROTOCOL` 首次启用：仅启用 Run 注入 `genui-output-v1`；普通 Run 快照/字节不变 |
| Transcript schema 14 / `TranscriptEntry` | schema 15：assistant 条目新增 `interactive_ui_version`（可空）；旧行 NULL；`source_version` 公式不变 |
| Context 历史投影（`TranscriptEntry.as_context_message`） | 启用条目协议行替换为确定性控件摘要；普通条目不变；压缩使用同一投影 |
| Structured Message Input v1（引用四类型） | 新增 `ui_selection` 判别与 target；旧四类型字节/指纹不变；展示/投影/失败语义与既有引用一致 |
| 前端纯文本 Markdown 回答 | 仅当消息带能力标记时按行解析并渲染卡片；否则走原 Markdown 快路径；F1 memo/滚动/选区行为不变 |

## 后果

- 正向：正式聊天内可直接生成并使用交互卡片；选择进入既有引用链路，模型下一轮获得可读标签与备注，token 远低于 JSON；旧协议/旧客户端/旧历史兼容；UI 与校验同源，服务端重新授权避免伪造与陈旧选择；能力可按部署开关回退。
- 负向/风险：①模型输出协议不合规时卡片降级但正文 JSON 行可能在旧客户端直接显示（新客户端降级为提示），不宣称模型合规率；②卡片样式/交互需人工与浏览器验收（键盘、暗色、窄屏、滚动跟随）；③`run_admissions` 中启用事实与正文长期保留，沿用现有保留语义；④服务端解析与前端解析必须由同一 fixture 约束一致，否则块序号/选项可能错位（F5 一致性测试缓解）；⑤历史恢复后卡片可再次生成草稿，需依赖条目仍可解析与能力标记，未跨设备草稿承诺。
- 未决：`ChoiceGroup` 之外的未来原语（仅九原语范围内）；卡片在窄屏/展开态的最终交互由浏览器验收确认；真实模型合规率、延迟与 token 增幅仅能给可复现离线测量。

## 替代方案

1. **前端关键词/意图触发卡片**：实现省事，但绕过信任边界、无法覆盖非演示问题，已由 F5「禁止固定演示/关键词触发」排除。
2. **独立 SSE 事件或 tool call 通道传卡片**：协议/Provider 改动大，且卡片不应拥有工具副作用；复用公开回答文本通道更小、可历史化。
3. **每轮历史重灌完整卡片 JSON**：token 浪费且放大历史噪声；改为确定性控件摘要。
4. **客户端提交展示值/标题**：客户端不可信，无法可靠恢复与授权；由服务端按已提交正文重算。

## 验收

- 契约/单测：`backend/tests/harness/contracts/test_genui_interactive_output.py`、`test_structured_message_input.py`、前端 `src/components/genui/*.test.ts(x)`、`references.test.ts`；F5 一致性 fixture（`docs/frontend-qa/deepseek/v2/fixtures/genui-primitives.json`）由 TS/Python 双方校验。
- 链路：V2.0 正式聊天首页渲染/交互；V2.1 启用 Run 的首轮模型输入含稳定指令与示例、普通 Run 不含；V2.2 真实 `RunRequest → 后端 Session/Runtime/Context → 引用解析 → 下一轮模型输入` 跨端链路，断言可读标签/备注/来源与已删除项不出现。
- 证据：`docs/frontend-qa/deepseek/v2/acceptance.json`（只读）通过；G1–G7；GitHub 式 `docs/reports/GenUI-V2.md`；浏览器截图（1440/390、明暗、键盘、滚动/展开/刷新）到 `frontend/.artifacts/genui-v2/screenshots/`。
- 回退：部署开关关闭 + 契约/前端回退；不声称 exactly-once；旧四类引用与纯文本不变由回归测试证明。
