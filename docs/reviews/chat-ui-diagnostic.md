# OtakuNeko Chat UI 只读诊断报告

- 审计对象：`frontend/` Agent 聊天页（Next 16 / React 19 / Tailwind v4 / antd 6 / @lobehub/ui 4.35.3）
- 审计方式：源码只读审计 + Playwright 真实浏览器实测（`https://localhost:3100`，mock Agent SSE，未改动业务代码）
- 实测视口：1030×800（主）、1440×900、390×844；Light / Dark
- 证据等级：**已确认**（源码或浏览器实测直接支持）／**高可信推断**（源码间接支持、未实测）／**待验证**
- 唯一文件变更：本报告

---

## 1. Executive Summary

用户气泡大源于布局模型：消息 `article` 是 block 仅设 `max-width:88%`，缺 `w-fit`，短消息也占 88% 列宽（实测 588px）。User/Assistant 共用外壳但底色与宽度规则不同（88% vs 100%），无共享 Message Shell。工具卡按 invocation 1:1 渲染，无同工具聚合、折叠行无参数摘要。Markdown 全由 `@lobehub/ui` `variant="chat"` 决定（14px/1.6、段距 7px），仓库无覆盖。Token 层零消费，`tailwind.config.js` 在 v4 下未加载。多为局部 CSS／展示层问题，不需重构 Runtime。

---

## 2. Component Architecture

```mermaid
graph TD
  Page["app/page.tsx"] --> Layout["app/layout.tsx + APPLayout.tsx<br/>固定全高 flex 行"]
  Layout --> Sidebar["DesktopSidebar<br/>md 以上显示"]
  Layout --> ChatPage["components/chat/index.tsx<br/>ChatPage (1766 行)"]

  ChatPage --> SessPanel["SessionPanel<br/>hidden md:block w-60"]
  ChatPage --> Scroll["滚动容器<br/>flex-1 overflow-y-auto p-4<br/>paddingBottom:200"]
  Scroll --> Wrapper1["mx-auto max-w-3xl space-y-4<br/>(第一层)"]
  Wrapper1 --> StatusBlocks["错误 / 审批 / 恢复提示块"]
  Wrapper1 --> MessageList["MessageList<br/>mx-auto max-w-3xl space-y-4 px-2 sm:px-4<br/>(第二层)"]

  MessageList --> Article["消息 article<br/>rounded-xl px-3 py-3 sm:px-4"]
  Article --> UserMsg["User: max-w-[88%] ml-auto<br/>bg-blue-500/10 + 纯文本 pre-wrap"]
  Article --> AssistantMsg["Assistant: w-full<br/>透明背景"]
  AssistantMsg --> AgentRenderer["AgentMessageRenderer<br/>flex flex-col gap-2"]
  AgentRenderer --> ProcessContainer["ProcessContainer<br/>执行过程外壳 + 汇总行"]
  AgentRenderer --> FinalAnswer["FinalAnswerBlock<br/>w-full 直接透传 children"]
  FinalAnswer --> Markdown["@lobehub/ui Markdown<br/>variant=chat → react-markdown"]
  ProcessContainer --> StepItem["ProcessStepItem × N<br/>每条 tool_call 一张卡"]
  StepItem --> Detail["展开区：输入参数 / 返回结果 pre"]

  ChatPage --> Composer["ChatInput + Composer.module.css<br/>普通 flex 子元素，非 fixed"]
  ChatPage --> Store["useChatStore<br/>Message.toolCalls（执行数据）"]
  Store --> MessageList
```

关键点：`ChatPage` 的 `max-w-3xl` 外层与 `MessageList` 自身的 `max-w-3xl` 形成两层宽度约束（实测两层 wrapper 同宽：1030 下 700px、1440 下 768px、390 下 358px），`MessageList` 的横向 padding 决定最终内容宽（668/736/342）。没有共享的 Message Shell／Bubble 组件，User 与 Assistant 只是同一 `article` 的两个 className 分支。

---

## 3. Current Layout and Style Matrix

以下除注明外均为浏览器 computed style（**已确认**）。无测量条件的项标注"源码声明值"。

| 组件 | 宽度策略 | 对齐方式 | Padding | 字号 / 行高 | 背景 / 边框 | 样式来源 |
|---|---|---|---|---|---|---|
| Chat Container（滚动区） | `flex-1` 自适应；内容列 `max-w-3xl`(768) 居中；1030 实测内容列 700，1440 为 768，390 为 358 | 内容列居中 | 实测 `16px 16px 200px` | 继承 14px / 1.5 | 页面底 `rgb(249,249,250)`，无边框 | `index.tsx:1650-1657`；Tailwind 类 |
| User Message | block 自动填满父宽，受 `max-width:88%` 上限；实测 587.83 / 647.67 / 300.95 | `ml-auto` 右对齐（宽度已达上限，实际视觉为整块右贴） | 12px 16px（390 下 12px） | 14px / 22px（继承 body） | `oklab(0.623 -0.038 -0.211 / .1)`≈blue-500 10%；圆角 12px；无边框 | `MessageList.tsx:71-79`；`bg-blue-500/10` |
| Assistant Message | `w-full`；实测 668 / 736 / 342 | 左对齐 | 12px 16px（390 下 12px） | 14px / 22px | 透明 `rgba(0,0,0,0)`；圆角 12px（不可见）；无边框 | `MessageList.tsx:71-79`（assistant 分支） |
| Markdown Content | `max-width:100%`；实测 636 / 704 / 318 | 左对齐 | `0 1px`（`article` 内） | 正文 14px / 22.4px；`p` 上下 7px、字距 0.28px；h2 17.5/21.875 bold、margin 14px；h3 15.75px；strong 600；表格 14px | 无背景；`pre` 圆角 0、padding 16、字号 11.9px；表格 `display:block`，1030 下宽 360px | `@lobehub/ui` v4.35.3 `markdown.style.mjs`（node_modules）；调用点 `MessageList.tsx:104-112` |
| Tool Summary | `width:100%`；实测 636 / 704 / 318 | 左对齐 | 行 `4px 2px 8px` | 12px / 500；文字 `思考完毕 · 4 次工具调用` | 无背景无边框；图标为硬编码 hex | `ProcessContainer.tsx:179-271`（inline style） |
| Tool Item | 卡片由 flex 填充：实测 587 / 655 / 285（390 高 59.7，桌面 36） | 左侧缩进：序号 chip 20px + 8px gap + 卡片 | 头部 `8px 10px`；展开体 `8px 10px` | 标题 12px/500；状态 10px；`pre` 11px | 圆角 8px；`rgba(0,0,0,.02)`（Dark `rgba(255,255,255,.03)`）；`1px solid rgba(0,0,0,.08)`（Dark `.08` 白） | `ProcessStepItem.tsx:127-171`（inline style，DOM 已实测确认） |

补充实测：User 消息总高 114px（单行「你好」）：padding 24 + 标签行 ~17 + 8 + 正文 22 + 复制按钮 36 + 8 间距；复制按钮 36×36 位于气泡内左下。Assistant 带 4 条工具卡时总高 787px（无工具时 569px）。工具卡顶距 44px（36 + 8 gap），4 卡合计 192px；展开一张 +230.5px。390 下汇总行 56px（换行），卡片 59.7px（44px 触控最小高）。

---

## 4. Root Cause Analysis

### 4.1 用户消息框面积过大

- **现象**：单行「你好」气泡实测 587.83×114（1030），右侧大片留白；390 下 300.95×114。
- **源码证据**：`MessageList.tsx:71-79` — `className="min-w-0 rounded-xl px-3 py-3 sm:px-4 ${user ? "ml-auto max-w-[88%] bg-blue-500/10" : ...}"`。`<article>` 是 block，宽度自动等于父内容宽并被 `max-width` 截到 88%，未设 `w-fit`/`inline-block`/`self-end`；`ml-auto` 只是把这块 88% 宽的 block 推到右侧（实测 margin-left 80.17px），并不让宽度随内容收缩。
- **次要放大项**：①`MessageList.tsx:138-150` 只要 `message.content` 非空就渲染复制按钮（两种角色都渲染），`mt-2 h-9 w-9`，每条消息固定 +44px 高度；②标签行 `mb-2` + `text-xs` 对所有角色固定显示（`MessageList.tsx:80-81`）；③消息间 `space-y-4`（16px）与滚动区 `paddingBottom:200`。
- **根因**：布局模式错误（block + max-width 当成"气泡"），而非 padding 过大；缺少 `w-fit`/`max-w-full` 组合与"内容驱动宽度"的消息模型。
- **影响范围**：全部用户消息（短消息尤为明显）；不影响长文本换行能力。
- **修改复杂度**：**Low**（单组件 className/结构）。
- **依赖**：无。长文本用 `max-w-[88%]` + `w-fit` 可保持换行；附件/图片需 `max-w-full`。

### 4.2 三类消息缺少统一对齐与视觉层级

- **现象**：User 为浅蓝整块、Assistant 为无底色整列文本、工具区为紫色小字 + 独立卡片；三者左右边界分别为 410/330/346（1030），视觉重心分散。
- **源码证据**：`MessageList.tsx:71-79` 同一 `article` 类，仅背景与宽度分支不同；`AgentMessageRenderer.tsx:89-115` 仅 `flex flex-col gap-2`，无外壳；`FinalAnswerBlock.tsx:35-48` 直接 `w-full` 透传 children；`ProcessContainer.tsx:179-271` 使用另一套 inline 样式与紫色 `#4338ca`。User 纯文本（`:115-117`），Assistant 走 Markdown，标签与复制按钮各自硬编码（`:80-81`、`:138-150`）。
- **根因**：缺少共享的 Message Shell / 角色样式契约；角色差异通过零散 className 表达；工具区独立实现一套视觉语言（12px/紫/8px 圆角 vs 消息 14px/蓝/12px）。
- **影响范围**：所有消息、所有工具块。
- **修改复杂度**：**Medium**（需引入共享 shell 与角色 token 约定，但不触 Runtime）。
- **依赖**：4.4 的 Markdown 排版层、4.5 的 token 层。

### 4.3 工具调用区域冗余（四张同构大卡）

- **现象**：4 次 `bangumi.api` 查询 → 4 张 587×36 卡片，顶距 44px；折叠态只显示"Bangumi 资料查询 + Succeeded"，彼此无法区分；展开一张 +230px。
- **源码证据**：`index.tsx:316-344` `appendToolCall` 按 invocation 逐条 append 到同一条 assistant 消息的 `toolCalls`；`MessageList.tsx:17-38` `toProcessNode` 1:1 映射；`ProcessContainer.tsx:253-267` 直接 `processes.map` 渲染 `ProcessStepItem`，无分组；`ProcessStepItem.tsx:149-171` 折叠行只有标题与状态（duration 渲染分支存在但映射未赋值）；`ProcessContainer.tsx:44` `processVisible` 初始 `true` 且完成后不自动收起；同一文件 `:253-267` 仅"最后一个运行中步骤"自动展开。
- **根因**：展示层缺少"调用序列 → 可聚合摘要"的派生模型；每条 invocation 直接对应一张卡；折叠行无参数摘要（query 文本/action），导致同工具多次调用不可辨。**执行数据本身完整（`Message.toolCalls`、SSE 事件、序号、状态），缺的只是 Presentation 派生层。**
- **补充（已确认）**：聊天路径的 `toProcessNode`（`MessageList.tsx:17-38`）只生成 `type:"tool_call"`，不产生 thought 节点；`ProcessContainer` 的"N 步推理"分支在此路径无数据，"思考完毕"只是汇总文案。工具卡也没有 duration（`ProcessStepItem.tsx:249` 仅在 `node.duration` 存在时渲染，而映射未赋值）。
- **影响范围**：多工具轮次；不涉及协议与执行正确性。
- **修改复杂度**：**Medium**（需新增纯前端分组/摘要派生，保留原始明细与顺序）。
- **依赖**：4.6 的可复用 Collapse/状态组件；不得改动 `toolCalls` 数据结构与 SSE 映射。

### 4.4 最终回答像"缺乏规范的文档"

- **现象**：正文 14px/22.4、字距 0.28px、段落间距 7px；标题仅 17.5/15.75px，与正文对比弱；代码块圆角 0、内边距 16px；表格 360px 块级；整段无衬线但行宽 636px。
- **源码证据**：`MessageList.tsx:104-112` 仅 `<Markdown variant="chat" enableStream={false} className="min-w-0 break-words">`；排版全部来自 `frontend/node_modules/@lobehub/ui/es/Markdown/markdown.style.mjs`（v4.35.3）：根字号/行高由 CSS 变量注入，`p{margin-block:4px}`、相邻段落 `.5em`、标题 `line-height:1.25` + `margin: max(...)`、`pre{font-size:.85em}`、表格 `width:max-content`。仓库内**没有任何** markdown 覆盖样式或 Typography 配置。
- **根因**：Markdown 视觉完全外包给第三方默认值，仓库只选了 `variant="chat"`；没有面向聊天场景的排版 token（标题层级、段距、代码块圆角、表格边框与容器圆角体系不一致：0/8/12/20/999）。
- **影响范围**：所有 Assistant 回答（流式与最终共用同一 `Markdown` 组件与 CSS 变量，`enableStream=false` 只切换渲染实现）。
- **修改复杂度**：**Low–Medium**（加一层局部 CSS 变量/覆盖即可，不需替换渲染器）。
- **依赖**：4.5 token 层。

### 4.5 颜色/宽度/圆角/间距不一致（Design System）

- **现象**：同一页面出现 `--ant-color-*`、`--lobe-color-*`、`--bg-bubble-*` 三套变量族 + 107 处硬编码 hex、41 处 `rgba()`（chat 目录 19 个源文件统计）；圆角 8/12/20/999/0 并存。
- **源码证据**：`app/globals.css:3-12` 定义 `--bg-bubble-user/-assistant`、`--text-primary/secondary`，`:32-42` 映射为 Tailwind `@theme`；全仓库 grep 仅命中定义处，**零消费**（`MessageList` 实际用 `bg-blue-500/10`）。`tailwind.config.js:1-17` 重复声明同名颜色，但 Tailwind v4 仅经 `postcss.config.mjs:3` 的 `@tailwindcss/postcss` 加载，`globals.css` 无 `@config`，该 JS 配置**不生效**（**已确认**）。实际生效的是 antd CSS 变量（实测 `--ant-color-primary-border` = `#aaaaaa`），以及 `ProcessContainer/ProcessStepItem` 的全 inline hex。
- **根因**：Token 层存在但未接入；两套主题机制（`data-theme` + LobeProvider/antd algorithm，见 `layout.tsx:18-31`、`LobeProvider.tsx:137-155`）并行；聊天组件绕过 token 直接写死颜色。
- **影响范围**：全站主题切换、Dark 模式一致性；`--bg-bubble-*` 的主题变体（ocean/sakura）对聊天页完全无效。
- **修改复杂度**：**Medium**（清理死 token、统一到一套变量，属架构性但可增量）。
- **依赖**：需先确认产品是否保留 ocean/sakura 主题。

### 4.6 底部 200px 死区与滚动行为

- **现象**：最后一条消息与输入框之间约 200px 空白（截图确认）。
- **源码证据**：`index.tsx:1650-1653` 滚动区 `style={{ paddingBottom: 200 }}`，而 composer 已是滚动区外的 flex 兄弟（`:1706-1732`）；`index.tsx:943-945` 另有 `useEffect` 在 `[messages, loading]` 变化时 `scrollIntoView({behavior:"smooth"})`。
- **根因**：200px 是历史"给输入框留位"补偿，现已由 flex 布局解决，成为纯死区；同时每个 delta 都会触发一次 smooth scroll（**高可信推断**：频繁平滑滚动可能与用户上翻查看历史冲突，未实测）。
- **修改复杂度**：**Low**。

### 验收问题对照

1. 用户气泡为何大：block + `max-width:88%`（非 padding）→ 4.1。2. 三类消息为何不统一：无共享 Message Shell、角色样式分散、工具区独立视觉语言 → 4.2。3. Markdown 由谁控制：`@lobehub/ui` v4.35.3 `variant="chat"` 的 CSS-in-JS，仓库无覆盖 → 4.4。4. 工具 UI 为何冗余：逐 invocation 1:1 卡片、无聚合、折叠行无参数摘要 → 4.3。5. 是否有统一 Token、复用如何：名义上有，实际零消费/未加载，真实样式来自 antd 变量 + 硬编码 → 4.5。6. 最小修改范围：`MessageList.tsx` + `ProcessContainer/ProcessStepItem` 展示层 + 滚动区 padding + 一层 markdown 覆盖 → 第 7 节。7. 必须兼容：`Message.toolCalls` 数据、SSE 事件映射、折叠状态、移动端 44px 触控、Light/Dark、流式渲染、工具输出"不可信"标注 → 第 7 节。

---

## 5. Rendering and Data Flow

### 5.1 User Message

```
useChatStore.messages[] → ChatPage render → MessageList (role==="user")
→ article(ml-auto max-w-[88%] bg-blue-500/10) → header(用户 + 可选状态)
→ div.whitespace-pre-wrap (纯文本) → context pills → copy button
```
数据来源：POST `/runs` 后本地 append 或 transcript 重放（`index.tsx:71-79`）。不经过 Markdown。

### 5.2 Assistant Markdown

```
SSE message.delta → watchRun 累积 content（index.tsx:590-706）
→ MessageList → Markdown(variant="chat", enableStream=false)
→ @lobehub/ui MarkdownRender → react-markdown → <article data-code-type="markdown">
→ markdown.style.mjs（CSS 变量 + antd-style 注入）
```
流式与完成态使用同一组件；工具结果不进入 Markdown 渲染链路，独立为 `ProcessContainer`。

### 5.3 Tool Execution

```
Run SSE: tool.intent/tool.completed/tool.failed/tool.unknown_outcome
→ index.tsx:261-314 映射为 ToolCall {id,name,inputs,status,output}
→ appendToolCall / updateToolCall 写入同一 assistant 消息的 toolCalls
→ MessageList.toProcessNode → ProcessNode[] → ProcessContainer
→ ProcessStepItem（折叠：标题+状态；展开：inputs/output pre）
```
**UI-only 边界**：`ToolCall` 数组、`ProcessNode` 派生、`resolveStepExpanded` 与全部渲染样式均在展示层；只要不改变 SSE 事件消费与 `toolCalls` 内容，聚合/折叠/摘要改造不影响 Agent Runtime 协议与执行顺序。注意已知限制：刷新后 transcript 不重放工具事件（`index.tsx:259-261`），工具卡仅存在于实时会话。

---

## 6. Existing Reusable Infrastructure

- **Markdown 渲染器**：`@lobehub/ui` `<Markdown variant="chat">`（`MessageList.tsx:4,105`）——唯一入口，支持 CSS 变量覆盖（`--lobe-markdown-font-size` 等）。
- **组件库**：antd 6（`Collapse`、`Tooltip`、`Modal`、`Drawer` 已在别处使用）、`@lobehub/ui`（含 `ActionIcon` 等）。
- **折叠状态工具**：`frontend/src/lib/processDisplayState.ts:15-23` `resolveStepExpanded`（已被 `ProcessStepItem` 使用，可复用为分组折叠逻辑）。
- **响应式**：`useMobileLayout`（`ProcessContainer.tsx:45`、`ProcessStepItem.tsx:40`）+ Tailwind `md:`/`sm:` 断点 + Composer 容器查询（`Composer.module.css:126-151`）。
- **状态/图标**：`ProcessContainer.tsx:105-145` 已有 running/success/error/terminal 图标与文案映射。
- **Token 定义（未接线）**：`globals.css:3-42` 的 bubble/text 变量；antd `--ant-color-*`（CSS Modules 已用 28 处）。
- **会话侧栏/输入框**：`SessionPanel`、`ChatInput` + `Composer.module.css`（圆角 20、focus 态、44px 发送键）。

---

## 7. Recommended Modification Boundaries

**适合修改（展示层）**
- `frontend/src/components/chat/MessageList.tsx`：用户消息宽度模型（`w-fit` + `max-w-[88%]` + `ml-auto`）、标签/复制按钮的按角色条件渲染、消息间距。
- `frontend/src/components/chat/ProcessContainer.tsx`：默认折叠策略、汇总行、同工具聚合入口（在 `toProcessNode` 之后做纯派生，不改数据）。
- `frontend/src/components/chat/ProcessStepItem.tsx`：折叠行增加查询摘要（如 action/query 首行）、统一圆角/字号到 token。
- `frontend/src/components/chat/index.tsx:1650-1657`：移除 `paddingBottom:200`，修正内层重复 `max-w-3xl`（保留一层）。
- `frontend/src/app/globals.css`（或新增 `chat.css`）：接入/清理 bubble token，提供 markdown 覆盖变量（标题层级、段距、代码块圆角）。

**应保持不变**
- `frontend/src/services/agent/*`（SSE 解析、`secure_transport_required`）、`index.tsx` 的 `watchRun`/`appendToolCall`/`updateToolCall` 数据逻辑、`chatDisplayTypes.ts`、`useChatStore` 的 `Message.toolCalls` 结构、Tool Schema 与后端协议。
- `ProcessStepItem` 的展开明细、"外部工具输出 · untrusted" 标注、失败/重试入口（可观测性）。
- Composer 的 44px 触控与 focus 态；移动端 44px 最小高度。

**是否需要共享 Chat UI 规范**：需要一层很薄的"Chat 展示规范"（角色宽度/间距/字号/圆角/工具卡密度），但不必新建组件库；以 CSS 变量 + 2–3 个共享 className 落地即可。

**是否仅 Presentation Layer 可解**：是。4.1/4.3/4.4/4.6 全部可在展示层完成；4.5 的 token 收敛属样式架构，也不触 Runtime。

**回归风险**
- 用户气泡改 `w-fit` 后：长文本/代码/附件需 `max-w-full` + `break-words`，否则溢出；`ml-auto` 在 `w-fit` 下才真正生效。
- 工具默认折叠：需保留展开入口、执行顺序、失败可见性；不要以删除记录换取简洁。
- Markdown 覆盖：可能影响 `@lobehub/ui` 其他使用点（当前仅 1 处，风险低）。
- 移除 200px padding：需验证流式输出时最后一条不被 composer 遮挡（composer 为 flex 兄弟，理论安全，建议 1030/390 各验一次）。
- 主题：`data-theme` 变体与 antd algorithm 双轨，改 token 时需同时验证 Light/Dark/ocean/sakura。

---

## 8. Open Questions

1. ocean/sakura 主题是否仍需保留？若否，`globals.css:15-30` 与 `tailwind.config.js` 可一并清理。
2. 产品是否希望 User 气泡"内容自适应宽"还是固定阅读列宽（当前 88%）？两种目标对应不同 className。
3. 工具卡折叠行应展示哪些摘要字段（action / query 前 N 字 / 结果条数）？取决于 `ToolCall.inputs` 在各工具下的实际形状（本次仅验证 `bangumi.api`）。
4. 是否需要"同工具调用默认聚合为一行 + 展开看 N 条"？还是仅压缩单卡高度？属产品决策。
5. 刷新后工具卡丢失（`index.tsx:259-261`）是否在本次优化范围内？若需要持久化展示，涉及 transcript 契约，超出纯 UI。
6. 1440 以上是否允许内容列超过 768px？当前 `max-w-3xl` 固定，宽屏阅读行长偏窄但未溢出。
7. Dark 模式下 `--bg-bubble-user` 的 10% 蓝色叠加在纯黑上对比度是否达标（实测文字白色，气泡几乎不可辨）？
8. 是否存在未纳入本次 mock 的结构化回答渲染分支（本次仅验证 `bangumi.api` + 纯 Markdown）？
