# InteractionPanel 最终 UI 重构报告

日期：2026-11-27
范围：`frontend/` 聊天交互面板（Ask User、Approval、完成摘要、Composer 联动）
约束：仅前端 UI/交互层面；未修改 Core、Permission System、Approval 协议与 Runtime 执行机制。

## 1. 修改前的问题

修改前的实现（见 `assets/interaction-panel-final-ui/00-before-ask.png`、`00-before-approval.png`）：

- 交互内容使用独立的大圆角卡片，内边距与留白过大，与聊天流和输入框缺少统一设计语言。
- Ask User 使用 AntD Radio 表单样式，标题区重复「等待你的回答」，像传统网页问卷。
- Approval 只有「Agent 正在等待操作审批。」与 批准/拒绝 两个按钮：
  - 没有工具信息、授权范围、影响说明；
  - 拒绝理由、查看详情入口完全缺失；
  - 参数信息没有展示方案，审批身份与调用信息不可见。
- 审批按钮视觉重量偏大、字号偏大，且与 Chat Composer 的圆角/边框/背景风格不一致。
- 提交/批准后没有历史摘要，只能看到随时间消失的临时表单。
- Composer 占位文字只依赖 `loading`：等待回答/审批时仍可能显示「正在生成回复...」。

代码层审计结论：

- 不存在可复用的 InteractionPanel / AskUserPanel / ApprovalPanel：旧实现是 `index.tsx` 中的内联 `<section>` 与 AntD 表单卡片。
- 问题主要来自：临时表单组件直接使用 AntD 默认尺寸与样式、缺少共享外壳、重复的状态标题、`topSlot` 容器与 Composer 卡片样式割裂。
- `ChatInput` 已有 `topSlot` 插槽且与 Composer 同宽，说明布局挂载点正确，只需要替换内部组件并统一视觉。

## 2. 实际修改的组件与文件

### 新增

| 文件 | 职责 |
| --- | --- |
| `frontend/src/components/chat/InteractionPanel.tsx` | 共享外壳：Header / Body / Context(可选) / Footer，无阴影、细边框、16px 圆角、16px 内边距、内容自适应高度 |
| `frontend/src/components/chat/InteractionPanel.module.css` | 外壳样式；Context 不存在时不渲染、不占空间；窄屏收窄内边距 |
| `frontend/src/components/chat/AskUserPanel.tsx` | 单题提问：整行可点击选项、左侧数字、右侧 Check、键盘/ARIA 单选语义、继续按钮、文本题输入框 |
| `frontend/src/components/chat/AskUserPanel.module.css` | 选项 36px 最小高度、2px 间距、8px 圆角、悬浮/选中仅改背景不改尺寸；32px 主按钮 |
| `frontend/src/components/chat/AskUserPanel.test.tsx` | 单选提交、文本 trim 与错误保留、提交中禁用 |
| `frontend/src/components/chat/ApprovalPanel.tsx` | 通用审批：Shield 图标 + 单行动作标题、左侧紧凑操作说明、可选自动审批理由、查看详情折叠、拒绝/允许本次操作 |
| `frontend/src/components/chat/ApprovalPanel.module.css` | 审批样式；按钮 32px、字号 13px、无阴影；详情默认折叠 |
| `frontend/src/components/chat/InteractionSummary.tsx` | 完成后的只读折叠摘要（提问已回答 / 已允许本次操作 / 已拒绝） |
| `frontend/src/components/chat/InteractionSummary.module.css` | 12px 圆角、紧凑行高、展开后只读字段 |

### 修改

| 文件 | 变更 |
| --- | --- |
| `frontend/src/components/chat/index.tsx` | 接入三类面板；派生 `pendingApprovalId`、审批活动信息、工具执行状态；`decidingApproval` 提交态；完成摘要状态与清理 effect；状态感知的 Composer 占位文案 |
| `frontend/src/components/chat/ChatInput.tsx` | 新增可选 `placeholder` 属性，优先于 loading/idle 默认文案 |
| `frontend/src/components/chat/index.test.tsx` | mock 从 AskUserCard 改为 AskUserPanel；审批按钮断言更新为「允许本次操作」 |
| `frontend/e2e/agent.fake.spec.ts` | 审批点击改为「允许本次操作」；移除旧「等待你的回答」断言，改为验证等待态 Composer 占位文案 |

### 删除

- `frontend/src/components/chat/AskUserCard.tsx`
- `frontend/src/components/chat/AskUserCard.module.css`
- `frontend/src/components/chat/AskUserCard.test.tsx`

### 公共组件与 Token 复用

- 只使用 AntD `Button` 的现有 `type="primary"` / 默认 variant，通过局部 `className` 调整高度、字号、圆角、阴影；未修改全局 Button 默认样式。
- 图标复用 `lucide-react`（ShieldCheck、Check、ChevronRight）。
- 颜色全部使用现有 AntD 语义 Token / `--chat-*`：`--ant-color-bg-container`、`--ant-color-border(-secondary)`、`--ant-color-text(-secondary/-tertiary)`、`--ant-color-fill-*`、`--ant-color-primary`、`--chat-danger`，未硬编码主题色。
- 面板挂载在 `ChatInput` 的 `topSlot`，沿用 Composer 的同一最大宽度与左右内边距，面板与输入框间距由 `Composer.module.css` 的 `topSlot { margin-bottom: 8px }` 提供。

## 3. 新旧布局对比

修改前（用户提供）：

![修改前提问](assets/interaction-panel-final-ui/00-before-ask.png)

![修改前审批](assets/interaction-panel-final-ui/00-before-approval.png)

修改后（真实运行，浅色 + 紫色主题）：

![提问面板](assets/interaction-panel-final-ui/10-composer-ask-light.png)

![审批面板](assets/interaction-panel-final-ui/11-composer-approval-light.png)

面板与 Composer 贴边的窄屏效果（390px，金色主题）：

![窄屏对齐](assets/interaction-panel-final-ui/09-composer-narrow.png)

## 4. 实际运行截图

截图均由 Playwright 驱动真实前端 + Fake Agent 流程生成（`fake-backend` project）。

| 场景 | 截图 |
| --- | --- |
| 浅色/紫色提问面板 | `01-ask-choice-light.png` |
| 提问完成后的折叠摘要 | `02-ask-summary-light.png` |
| 浅色/紫色手动审批 | `03-approval-light.png` |
| 查看详情展开 | `04-approval-details-light.png` |
| 审批通过后的摘要 | `05-approval-summary-light.png` |
| 390px 窄屏 + 金色主题 | `06-ask-choice-narrow-gold.png` |
| 深色 + 金色审批 | `07-approval-dark-gold.png` |
| 深色提问 | `08-ask-choice-dark.png` |
| 浅色提问（Composer 特写） | `10-composer-ask-light.png` |
| 浅色审批（Composer 特写） | `11-composer-approval-light.png` |
| 深色审批（Composer 特写） | `12-composer-approval-dark.png` |
| 长问题、长选项、长拒绝理由、摘要 | `13-edge-cases-light.png` |
| 同上，深色 | `15-edge-cases-dark.png` |
| 同上，390px | `16-edge-cases-narrow.png` |

长文本与自动审批理由（组件级预览，原因见第 7 节）：

![边界状态浅色](assets/interaction-panel-final-ui/13-edge-cases-light.png)

![边界状态窄屏](assets/interaction-panel-final-ui/16-edge-cases-narrow.png)

## 5. 交互与状态行为

- Ask User：
  - 单题直接展示问题，无重复状态标题；
  - 整行选项可点击，`role="radio"` + `aria-checked` 保留单选语义；
  - 选中后显示右侧 Check 与轻量背景，不改变布局尺寸；
  - 文本题使用轻量 textarea；
  - 提交中按钮 loading 且不可重复提交。
- Approval：
  - 标题为单行动作描述「允许执行此操作？」+ Shield 图标；
  - 左侧紧凑展示工具名、授权范围、影响说明；
  - 「查看详情」默认折叠，展开显示工具/操作/审批 ID/调用 ID/授权范围；
  - 拒绝为透明描边按钮，允许为当前主题色实心按钮；
  - `decidingApproval` 期间按钮 loading、不可重复点击；提交成功后释放审批锁并恢复交互。
- 完成摘要：
  - 提问 → ◇ + 问题 + 已回答：选项；
  - 审批 → ✓ + 工具 + 已允许本次操作 / ✗ + 已拒绝；
  - 默认折叠、只读、不可再次提交；审批仅表示「已授权」，不表示工具执行成功。
- Composer 占位优先级（真实 Run 状态）：
  `正在提交...` → `等待你回答上方问题...` → `等待你的授权...` → `正在处理...` / `正在生成回复...` → `输入消息...`。
  等待期间保留停止按钮，沿用现有取消机制。

## 6. 测试命令与真实结果

在 `frontend/` 下执行：

| 命令 | 结果 |
| --- | --- |
| `npm run typecheck`（tsc --noEmit） | PASS（无输出错误） |
| `npx vitest run src/components/chat/AskUserPanel.test.tsx src/components/chat/ChatInput.test.tsx src/components/chat/index.test.tsx` | PASS：3 files / 67 tests |
| `$env:OPENSSL_CONF='C:\ProgramData\anaconda3\Library\ssl\openssl.cnf'; npx playwright test e2e/agent.fake.spec.ts --project=fake-backend` | PASS：6 tests（同源流式、审批通过→恢复、提问选择/刷新恢复、文本回答、Composer 对齐 1440/390、停止、重试） |
| 临时视觉截图 spec（`e2e/interaction-panel.visual.fake.spec.ts`） | PASS：1 test，产出第 4 节截图；验收后已删除 |
| 临时组件边界预览 spec（`e2e/interaction-preview.visual.fake.spec.ts`） | PASS：1 test；验收后已删除 |

说明：

- Vitest/Playwright 在 DSH 沙盒内启动子进程会触发 `spawn EPERM` / TLS 服务启动失败，按既有边界在沙盒外授权执行同一命令。
- 早期 e2e 的 `__e2e_reset` 409 是前一个失败用例遗留的运行态污染，修正断言后消失。
- Fake Agent 的审批 prompt 依赖对话文本匹配，截图脚本为每个场景使用独立 Session，避免历史文本干扰。
- Fake 服务返回的最终文本在截图中出现重复拼接，属于 Fake Model 数据，不是 InteractionPanel 行为。

## 7. 后端能力缺口

以下信息在当前公共协议/API 中不可得，本轮未伪造数据、未修改协议：

1. **审批参数与修改前/后值**
   - `ApprovalRequest.display_arguments` 仅在后端内部使用；公开事件 `approval_requested` 只包含 `approval_id / invocation_id / capability_id / action_id / expires_at`，Run 状态只含 `pending_approval_ref`，且没有审批详情 GET 路由。
   - 因此 ApprovalPanel 默认只展示工具名、授权范围、影响说明与技术 ID，无法展示「葬送的芙莉莲 / 观看状态：在看 → 已看完」这类业务字段。
2. **自动审批未通过的真实理由**
   - `ApprovalReviewResult.reason` 在 `engine._review_prepared_tool` 中被丢弃，也没有对应事件或状态字段。
   - 因此目前运行时不会传入 `reviewReason`；组件已支持该可选区域，待协议补字段后可直接展示。截图中的理由为组件级预览数据，产物仅用于验证布局，未进入生产流程。
3. **多问题请求**
   - `AskUserQuestion` 为单题模型；没有多问题请求类型，因此未实现「1 / 3」进度与上一题/下一题，避免伪造后端不存在的能力。
4. **自定义「其他」答案**
   - 协议只有 `choice` / `text` 两种独立题型，没有「选项 + 自由输入」混合类型；因此未在选项末尾增加「其他」入口。
5. **审批失效的独立展示**
   - 审批过期/撤销依赖 Run 状态变化与既有 409 提示（「审批状态已变化…」），面板本身没有专门的「审批已失效」态。

## 8. 已知限制

- 未知工具的通用回退会显示 capability id（截图中的 `synthetic`），这是当前可得的最准确标识；业务展示适配器尚未注册，以避免在通用组件中硬编码 Bangumi/媒体业务。
- 审批面板的「查看详情」当前展示的是前端可得的公共字段，不包含工具参数与资源摘要，受第 7 节缺口限制。
- 多问题、混合自由输入、审批前后值对比未实现，原因均为协议缺失。
- 深色/金色/紫色及窄屏为截图验收路径，未纳入常驻 e2e 断言；常驻 e2e 覆盖浅色下的主要交互与布局对齐。
- 本轮未改动 Core、Permission System、Approval 协议、Runtime；`decideApproval` 的身份绑定、state_version 校验、409 冲突处理保持原逻辑。

## 9. 清理

- 删除旧 `AskUserCard` 组件、样式与测试。
- 删除临时视觉截图 spec 与组件预览路由，仅保留报告截图资产。
- 未触碰工作区中与本任务无关的后端与前端未提交修改。
