# GenUI Interactive Output Contract v1（回答内交互卡片与 `ui_selection` 引用）

- 状态：Proposed（配套 ADR-0048，2026-12-14；接受前不得宣称已批准）
- 契约版本：GenUI spec v1；随 Structured Message Input v1 增量；API 仍为 `schema_version: "1.0"`
- 相关：[ADR-0048](../adr/ADR-0048-genui-interactive-output-v1.md)、[Structured Message Input v1](structured-message-input-v1.md)、ADR-0031/0033/0038/0039/0022
- 基线：当前工作区（HEAD bde3333 之后的未提交实现）；本契约实施后 Transcript schema 14→15，Journal 18 不变

## 1. 范围与不变量

1. 正式聊天首页（非 lab/演示页）可出现模型生成的交互卡片；卡片选择进入现有 Composer 引用草稿，用户确认后经既有 `input:{text,references}` 发送；下一轮模型输入包含可读标签/内容/来源与用户备注，并明确不含已删除项。
2. 纯文本回答、旧协议请求/响应、旧四类引用、引用快照、Markdown/代码块/网页来源、Ask User、审批、权限、Run 状态权威、压缩/历史/恢复语义保持不变。
3. 前端生产依赖图不得引用 `frontend/lab/**`；lab 仅作回归入口。
4. 服务端只信任已提交 Transcript 与可信 `ExecutionContext`；模型输出、卡片文本、客户端提交的标题/摘要不授予权限、不触发工具、不绕过审批。
5. 所有新增状态显式版本化；旧数据可读、无破坏性迁移；能力可按部署开关回退。

## 2. HTTP 能力协商

### 2.1 能力公布

`POST /api/v2/agent/models/capabilities`（既有端点，body `{"schema_version":"1.0","model":…}`）响应新增可选顶层字段，仅在部署开关启用时出现：

```json
{"genui": {"spec_versions": [1]}}
```

客户端仅当其中包含 `1` 时才使用本契约；缺失/空 = 不支持，前端不得猜测或尝试。

### 2.2 Run 请求

`POST /api/v2/runs` 顶层新增可选键（不进入 `input`，不与 `schema_version` 混用）：

```json
{"schema_version": "1.0", "client_request_id": "…", "input": {"text": "…", "references": []},
 "agent_profile_ref": "…", "genui": {"spec_version": 1}}
```

规则：

- 缺失 → 该 Run 未启用，逐字节等同旧请求；不得因用户正文/历史/关键词自动启用。
- 字段缺失与显式 `genui: null` 必须区分：缺失 = 未启用；显式 `null`、非对象、含未知键、`spec_version` 不是 JSON 整数（布尔/浮点/字符串均不接受）或不受支持 → 400，沿用既有契约错误封装（安全 code：`invalid_request`）。
- 部署开关关闭 → 400，安全 code：`genui_unavailable`（不泄露实现细节；能力响应中 `genui` 整体缺席）。
- 服务端将可接受的开关归一化为 `RunRequest.run_options["genui"] = {"spec_version": 1}`；该键参与准入指纹、重试、崩溃恢复与 `run_admissions.request_json` 持久化（Journal 不变）。retry 请求必须再次携带 `genui` 才启用（能力是 per-Run 事实）。
- 202 响应可回显 `"genui": {"spec_version": 1}`（启用时）；客户端据此标记该 Run 的 assistant 消息。

## 3. Run 级模型指令（仅启用 Run）

服务端在 `ExecutionContext.genui_spec_version = 1` 时，对该 Run 的模型调用注入一个 `InstructionComponent`：`kind=EXTENSION_PROTOCOL`、`component_id="genui-output-v1"`、`version=1`，位于 base/profile/trust boundary 之后、configured 之前。内容为固定文本（版本化于后端代码，正/负 fixture 与此一致）：

```text
若用户明确需要多选、单选、日期或有限选项，你可以用交互卡片让用户确认；普通解释、计划、事实问答不要生成卡片。

可用原语（仅以下九种，禁止其他类型）：Stack、Row、Grid、Heading、Text、Divider、ChoiceGroup、DatePicker、Button。
约束：根节点必须是 Stack；id 需满足 [A-Za-z][A-Za-z0-9_-]{0,63} 且同块唯一；ChoiceGroup 选项不超过 20 个且 value 唯一；日期必须为真实日历日期并可用 min/max 限定；按钮 action 只能是 addSelectionToComposer，sources 只能引用同块内 ChoiceGroup/DatePicker 的 id；禁止 HTML、脚本、外部 URL、自由 CSS 与自定义属性；嵌套不超过 6 层、单块不超过 60 节点与 16 KiB。

输出：在回答正文中用一个独占行（行首无缩进、不要在代码围栏内）输出紧凑 JSON：
:::otaku-ui-v1 {"specVersion":1,"root":{"type":"Stack","children":[{"type":"Heading","text":"先确认偏好"},{"type":"ChoiceGroup","id":"genre","label":"电影类型","multiple":true,"options":[{"value":"mystery","label":"悬疑"},{"value":"scifi","label":"科幻"}]},{"type":"Button","label":"加入输入框","action":"addSelectionToComposer","sources":["genre"]}]}}
该行之后换行继续普通正文；一条回答最多 6 块。

卡片按钮只把选择加入输入框草稿，用户需自行确认发送；不得声称已发送、已获授权、已批准或代替用户做最终确认。
```

普通 Run 不注入该组件；既有 ContextSnapshot 的指令指纹/字节不变（由测试证明）。

## 4. 输出协议（spec v1）

- 起始前缀：行首（无缩进）`:::otaku-ui-v1` 后一个 ASCII 空格，然后单行紧凑 JSON；行终止为 `\n` 或 `\r\n`。
- JSON 结构：`{"specVersion":1,"root":Node}`；`specVersion !== 1` 视为非法行。JSON 必须单行（不得含换行）；前后不得有额外字符（行尾空白除外）。
- 只解析公开回答正文；普通 Markdown 围栏（反引号/波浪线/缩进代码）、引用块、用户正文、工具/活动输出不解析；不做全文贪婪正则。围栏与 v2 共用同一 CommonMark 风格状态机：开围栏最多 3 个空格缩进 + 3 个及以上反引号/波浪线；关闭必须同字符、长度不短于开围栏且除尾随空白外无其他内容；四空格/Tab 缩进的围栏标记只是普通代码内容。前后端行为一致，块序号/引用解析不受围栏示例干扰。
- 单行 >16 KiB、单条回答 >6 块：忽略该行/该块，正文继续；不得拒绝整条回答。
- 非法语法/校验失败：该行降级为可读静态提示（不渲染原始 JSON、不执行、不影响相邻合法块与文本）；正文其余部分保持原样。
- 块顺序即展示顺序；合法块在到达完整行后立即展示、可交互，后续正文继续流式。
- 终止/取消/超时：已展示块保持只读可解释状态；未闭合半行不显示原始内容（可显示占位骨架/提示），不视为可提交。

### 4.1 节点白名单与上限（与 `docs/frontend-qa/deepseek/v2/fixtures/genui-primitives.json` 同步）

| 类型 | 允许属性 | 约束 |
|---|---|---|
| Stack / Row | `gap?: 0\|4\|8\|12\|16`，`children[]` | 容器；根为 Stack |
| Grid | `gap?`、`columns: 1..4`，`children[]` | 容器 |
| Heading | `text`，`level?: 2\|3\|4` | 文本 ≤160 字符 |
| Text | `text`，`tone?: "default"\|"secondary"` | 文本 ≤600 字符 |
| Divider | 无 | — |
| ChoiceGroup | `id, label?, multiple: boolean, options[{value,label}], defaultValue?` | 选项 1..20，value 唯一，≤80 字符标签 |
| DatePicker | `id, label?, defaultValue?, min?, max?` | `YYYY-MM-DD` 且真实日历；default 在 min/max 内 |
| Button | `label, action, sources[], variant?` | action 仅 `addSelectionToComposer`；sources 引用同块控件，1..6 个 |

全局：根 depth 1；maxDepth 6；maxNodes 60；maxChildren 12；maxSources 6；id/value 正则见上；未知类型/属性/未知 action、HTML 标签、未转义控制字符、纯空白文本、嵌套超限 → 整行非法（HTML/控制字符规则与 v2 共用生成常量；普通数学比较表达式如 `a < b and c > d` 不得误判）。文本长度按 Unicode 码点计数，与后端 Python `len` 一致。块内控件 id 唯一；`ChoiceGroup`/`DatePicker` 之外的类型不产生引用。展示层 `ChoiceGroup` 始终可见完整选项；交互卡只使用既有设计 token/颜色/间距。

## 5. 前端解析与渲染（正式组件）

1. 新代码位于 `frontend/src/components/genui/`：`schema.ts`（类型/限制）、`validate.ts`（严格校验，含真实日期与 min/max）、`parse.ts`（增量行解析与缓存）、`registry.ts`（唯一注册点：type → 组件）、`components/`（九原语）、`GenuiBlockCard.tsx`（卡片外壳/选择/按钮）、`cardState.ts`（选择草稿存储）、样式。
2. `MessageRow` 仅在 assistant 消息带 `genui_spec_version=1` 标记且正文含块时按序渲染文本段与卡片段；否则保持原 Markdown 快路径。历史行 `message` 对象不变时 memo 不重渲染（F1 性能用例保持）。
3. 流式：解析器缓存键为 `entryId||id + ':' + (sourceVersion ?? '')`，新 content 以旧 content 为前缀时只扫新增尾部；未闭合块显示占位骨架；结算/重连/历史恢复用同一解析器幂等全量收敛。卡片就绪后不再因后续 token 重挂载；历史恢复时不播放入场动画。
4. 卡片文本为普通 DOM 文本（不包 Markdown/可编辑层），保证选区引用路径不变；卡内滚动不接管消息列表滚动，高度变化由现有 ResizeObserver 跟随。卡片“加入输入框”只写入 Composer 草稿（不发送、不建 Run、不调工具）；同源再次加入替换草稿中该来源的值，删除草稿引用不会复活旧值。清空选择后再次点击“加入输入框”仍可用：它以 `values: []` 作为撤销信号移除该来源已加入草稿的 chip；空值引用只用于本地草稿更新，绝不能进入发送给后端的 `input.references`。v1/v2 使用同一撤销语义。
5. 入口：正式聊天空态提供“用交互卡片回答”引导按钮，`+` 菜单提供同名入口；只预填提示词到输入框（不发送、不建 session），已有文本时追加。提示词固定为：`先让我多选喜欢的电影类型，再用另一张卡片选一个观影日期。`
6. 历史恢复/能力缺失：服务器 transcript 行带 `genui:{"spec_version":1}` 时才解析；缺失 = 不降级猜测（`historic_without_capability` 必须 0 卡）。历史版本标记始终保留；若当前部署能力不包含 GenUI（例如 `OTAKUNEKO_GENUI_ENABLED=false`），客户端依据当前能力将历史卡片禁用交互并降级为可读文本摘要，不展示原始 JSON。客户端在发送/重试收到 `genui_unavailable`（或引用类型不可用等能力变化错误）时立即失效该模型的能力缓存并刷新为不可用状态、保留用户草稿；下一次发送会重新协商，无需每次发送都额外探测能力。本地设置的总开关/纯文本模式对 v1 与 v2 均生效。旧客户端看到原始协议行属已知兼容限制（新客户端降级为可读提示）。

## 6. `ui_selection` 引用（服务端授权）

### 6.1 结构（Core 只做结构校验）

```json
{"id":"ref_ui_1","type":"ui_selection","target":{
   "message_id":"<已提交 assistant entry_id>","revision_id":"<source_version>",
   "block_index":0,"control_id":"genre","values":["mystery","scifi"]}}
```

- `message_id`：当前会话内已提交 assistant 条目（客户端从历史/流式消息获得）。
- `revision_id`：必填；须等于该条目当前 `source_version`（改动/遮蔽 → `reference_stale`）。
- `block_index`：0 起的合法块序号（仅统计按 §4 解析且验证通过的块；非法行不占序号，由 TS/Python 同一 fixture 约束）。
- `control_id`：该块内声明且被 `addSelectionToComposer` 按钮 sources 覆盖的 `ChoiceGroup`/`DatePicker` id。
- `values`：1..20 个唯一值；`ChoiceGroup.multiple=false` 时必须 1 个；日期必须 1 个真实日期且在块声明 min/max 内。
- 沿用既有上限：单条消息 ≤16 引用、input ≤65,536 字节、规范 JSON；`annotation` 可选（V2 前端不生成）。

### 6.2 应用层重新授权（每次发送/恢复都执行）

1. 以可信身份/会话读取已提交 assistant 条目（所有权、角色、`interactive_ui_version=1`）；不信任客户端标题/摘要/身份。
2. `revision_id == transcript_entry.source_version`。
3. 用与展示同源的解析器读取 entry.content，重算块与控件（含 action/sources/选项/日期校验）。
4. 任一失败：整条请求拒绝为 `reference_rejected:<reason>`；安全 reason 集合：`reference_unavailable`（条目不存在/无权限/非 assistant/未启用）、`reference_stale`、`reference_ui_invalid`、`reference_type_unavailable`；不静默剔除后继续。
5. 通过后生成冻结展示快照：`title` = 控件标签（缺省“选项”/“日期”），`subtitle` = 已选标签/日期（如 `悬疑、科幻`、`2027-01-12`），`type="ui_selection"`；投影为确定性文本（控件名/选项名/日期），不收原始 JSON。

### 6.3 历史与上下文

- `TranscriptEntry` 新增 `interactive_ui_version: int | None`；assistant 提交时按该 Run 的启用事实写入。`source_version`/`content_digest` 公式不变（仍基于原始 content+references）。
- `history_content`（模型历史）对 `interactive_ui_version` 非空条目：移除协议行，追加确定性摘要：`[interactive ui v1: Stack>Heading("…"); ChoiceGroup("…",多选:悬疑/喜剧/科幻); DatePicker("…",2027-01-01..2027-01-31); Button(加入输入框)]`；无合法块时 `[interactive ui v1: invalid]`。普通条目逐字节不变；压缩/摘要使用同一投影。
- 只有实际识别到协议行（解析出合法块或行错误）时才执行上述历史投影；正文仅行内提及、围栏/缩进示例中出现前缀时原样保留，不追加 `invalid`、不裁剪首尾空行。
- assistant 摘要可以保留卡片提供的全部选项；用户提交 `ui_selection` 后的**后续轮次**，user 历史必须保留已选标签/日期与用户备注（例如 `[referenced ui_selection: ref] 电影类型：悬疑、科幻` + `user comment: …`），不得只保留控件标题。
- 前端 transcript 行在启用条目的 assistant 行携带可选 `"genui": {"spec_version": 1}`（缺失=未启用）；正文 `content` 保持原始文本供前端解析/引用。
- 历史恢复按已提交正文重建卡片，不自动执行按钮、不写新 Run；未发送选择只在当前会话流式/内联/展开/结算内保证，跨设备草稿不承诺。

## 7. 错误与降级矩阵

| 场景 | 行为 |
|---|---|
| 旧请求无 `genui` | 普通 Run；无指令/卡片/新引用；字节不变 |
| 服务器部署关闭 | 合法 `genui` 请求 → 400 `genui_unavailable`（能力响应无 `genui`）；客户端隐藏/不使用入口；历史版本标记保留，但依据当前能力禁用交互并降级为可读文本 |
| 非法输出行/未知组件/超上限 | 前端可读提示；服务端正文保留；不进入历史摘要（仅合法块进摘要） |
| 模型不配合（无块） | 普通文本回答，对话继续；不重试 |
| `ui_selection` 陈旧/伪造/跨会话 | `reference_rejected:reference_*`；模型不被调用 |
| 全空输入（无正文无有效引用） | 400/既有规则；前端禁用发送 |
| 引用失败后重试 | 沿用既有重试语义；重新授权；不新增 Run 状态 |

## 8. 一致性、迁移与回退

- 迁移：Journal schema 18 不变（`run_options` 已持久化）；Transcript 14→15 仅新增可空列 `interactive_ui_version INTEGER`，旧行为 NULL，无回填、无破坏性变更；旧 Journal request JSON 无 `genui` 时行为不变。
- 一致性：`gensui-primitives.json` 由生产 TS registry 与后端校验器共同读取/比对（F5）；正/负 fixture（含块序号、多块、非法 JSON、坏来源、非法日期）在 `docs/frontend-qa/deepseek/v2/fixtures/genui-output-cases.json`。
- 开关：`OTAKUNEKO_GENUI_ENABLED`（默认开；`0/false/off` = 关闭；SQLite 与 PostgreSQL 的 `BackendConfig.from_env()` 都必须把解析结果传入配置）。关闭时能力端点无 `genui` 字段、Run 拒绝新字段；历史 DTO 仍保留 `genui.spec_version` 版本标记（用于解析器选择/审计），前端依据当前能力禁用交互并降级为可读文本摘要。回退 = 关开关；数据无需清理。
- 错误传递：`ui_selection` 引用未随请求协商 `genui` 时，HTTP 层返回 400 `genui_unavailable`（不再复用附件不可用的 `reference_type_unavailable`）。浏览器 HTTP 客户端只原样保留公开安全错误码；`reference_invalid` 仅保留固定 `reason=reference_type_unavailable`，其余原因和附加详情继续归一为 `http_error`。页面收到 `genui_unavailable`（或上述固定 `reference_invalid` 原因）后立即失效该模型能力缓存、刷新为只读摘要并保留草稿，下一次发送重新协商；附件 `reference_type_unavailable` 不会误触发 GenUI 缓存失效。
- 不声称：模型合规率、真实 Provider 实机全量、跨设备草稿、exactly-once。

## 9. 验收映射（G1–G7）

- G1 正式入口：空态/`+` 引导 → 正常聊天出现卡片/纯文本/仅引用三类样例；浏览器截图 1440/390、明暗、键盘。
- G2 `acceptance.json` 全部用例（只读审计文件）。
- G3 流式切点/多块/中英混排/部分前缀/重复事件/中断/结算；后续文本继续而卡片可操作；Markdown 代码/普通引用不误触发。
- G4 卡片操作/删除/展开/刷新不新建 Run；一次确认恰好一个 Run；仅引用可发送、全空不可；双端交叉链路证据。
- G5 伪造/跨会话/旧版本/不可用/非法 action/未知 props 被拒绝或降级；被拒请求不调模型。
- G6 历史重建卡片+已提交快照；旧四类引用/纯文本/quote/网页来源不变；旧客户端/服务器行为覆盖。
- G7 性能：同环境 plain 10/100/200 对比、增量重渲染、首次脚本体积、指令开销；实际数字+噪声；不用局部 micro-bench 冒充页面提速。

## 10. 验收命令（实现完成后统一执行并记录退出码）

```powershell
# backend（在 backend/，uv 环境）
uv sync --locked
uv run --locked python -c "import sys; print(sys.executable)"     # 必须 backend/.venv
uv run --locked python -m pytest tests/harness/contracts/test_genui_interactive_output.py -q
uv run --locked python -m pytest tests/harness/contracts/test_structured_message_input.py -q
uv run --locked python -m ruff check src tests
uv run --locked python -m mypy src

# frontend（在 frontend/）
node node_modules/vitest/vitest.mjs run src/components/genui src/components/chat/MessageList.memo.test.tsx src/components/chat/MessageList.test.tsx src/components/chat/ChatInput.test.tsx src/components/chat/index.test.tsx src/components/chat/references.test.ts
node node_modules/typescript/bin/tsc --noEmit --incremental false
node node_modules/next/dist/bin/next build
corepack pnpm@10.15.1 test:e2e -- genui

# 根目录
node docs/frontend-qa/deepseek/bench/run.mjs
node docs/frontend-qa/deepseek/audit-v1/run.mjs
node docs/frontend-qa/deepseek/audit-v11/run.mjs
git diff --check
```

浏览器验收：Playwright 截图保存到 `frontend/.artifacts/genui-v2/screenshots/`；无浏览器/无真实模型时如实记录 NOT RUN，不以离线替身宣称实机通过。
