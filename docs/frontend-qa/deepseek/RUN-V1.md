# V1 长程交付 · 聊天体验优化与声明式界面试用版

## 复制给 DeepSeek

> 执行 docs/frontend-qa/deepseek/RUN-V1.md 全部 V1 范围，一次连续完成，做到可试用再统一交付。F1 已交付，沿用当前工作树。先保护已有和并发改动，优先打通可点击的 L2 本地原型，再完成聊天体验和有证据的性能优化。每段只做必要检查，遇到局部阻塞先继续独立项，最后一次集成验收、一次简报，留齐供 Codex 审计的证据。遵守仓库指令，不提交、不部署、不更改线上协议、不调用付费服务。

用户指定 V1 即指定本文件内全部工作。以下是一项前端任务，不启动 Harness Batch。覆盖旧交接文档的单卡停顿、单项汇报和 F6 仅做提案的限制，仅放开 F6 **本地模拟实现**。不自动进入 V2。先读根及 frontend/AGENTS.md，然后按需查下面链接的小节，无须重读整个交接包、历史对话或全仓。

## 交付线

| 级别 | 用户最终可以做什么 | 判定 |
|---|---|---|
| 必做 | 打开本地 L2 试用入口，组合选择、预览、修改、模拟发送、恢复；至少两种内容共用渲染器 | 给出可运行命令、实际路径和一条完整操作路线。只有说明书、静态截图或单个写死卡片不算可用 |
| 必做 | 实际聊天界面的引用、发送与工具记录交互更连贯 | 至少交付无冲突的真实界面改动，逐项说明未落地内容。保持 F1 和全部基础行为 |
| 证据驱动 | 改善滚动、输入、首屏或切换会话 | 复现并测量后才改。没有证据允许保留现状，写明观测与限制；不得以完成率为由强改 |
| 必做 | 一份可供复核的变更记录 | 留下范围、命令、差异、基线、演示与风险。无须另写多份长报告 |

### 0　保护现场，建立一次基线

F1 已在 `MessageList.tsx` 提取 memo(MessageRow)，历史行隔离，先保留。执行者报告 200 条时约 3×，尚未独立验证。新起点是此刻工作树，不能用 HEAD 替换。已观察到网页检索工作正在改动 `index.tsx`、`ChatInput.tsx`、`Composer.module.css`、`ApprovalPanel*`、`activityTimeline.ts`、`client.ts`、`types.ts` 等。名单可能继续变化。

```powershell
Get-Location
git status --short -- frontend docs/frontend-qa
$reviewId = 'v1-' + [guid]::NewGuid().ToString('N').Substring(0,8)
$reviewId
node docs/frontend-qa/deepseek/bench/review.mjs start $reviewId
node docs/frontend-qa/deepseek/bench/run.mjs
```

记下 reviewId，跨会话或 PowerShell 窗口时重新赋原值。快照仅在本机 `frontend/.artifacts/review-<id>/`，覆盖 src、e2e、lab 下列入 Git 或未忽略的 TS/JS、CSS 和 HTML。其他文件另记。输出为审计材料，不要上传整份源码。若快照失败，至少保留改前状态和范围清单，继续可独立完成的工作。

- 先读差异再动手。已有编辑不能覆盖。改共享文件前重新核对相关段落，使用小补丁。若同一区域仍在并发写入，先做 lab 和独立组件，最后回查一次；仍冲突则报告该项阻塞，不接管别人的任务。禁止 checkout、restore、reset、stash、全文件替换、清空缓存和自动提交。
- 本地依赖优先。Windows 测试在 frontend/ 设置 `$env:TEMP=(Resolve-Path .tmp).Path; $env:TMP=$env:TEMP`。禁止真实数据、联网付费调用和生产服务。已有用例若在改前失败，记下必要错误摘要，勿把无关缺陷算到 V1。
- 在 `docs/frontend-qa/deepseek/V1-RESULT.md` 新建或更新本轮简报。开头记 ID、基线、当前步骤与已改文件。每个部分只更新一行，供上下文切换后恢复。不要逐步等待用户。已有他人同名报告时用带 ID 的新文件。

### 1　快速打通可试用版本（F5 + F6）

读 [F5](F5-components.md) 的复用表和 [F6](F6-genui.md) 的产品选择。先从第一条交互所需的最少组件入手，给出不超过十行的实际复用矩阵，写进同一份简报。优先 React、现有 Ant Design、布局 CSS 和主题变量。选择控件、按钮、标题、容器足够时，不新增库、不做通用低代码平台。

**建议实现路径**　用 `frontend/lab/genui/` 下的隔离本地预览，复用已有 React / Next 依赖，可选择独立 Next 应用目录，开发服务只绑定 127.0.0.1，使用单独构建目录。也可复用已有本地预览设施。入口不得加入正式路由或用户菜单，不得污染正式构建、依赖清单、认证或真实聊天。新代码使用明确的本地 mock 数据源和独立状态。产物要能从干净工作树复现，不依赖个人临时目录、CDN 或额外下载。给出在 frontend/ 可复制的命令。如启动服务，结束仅关闭自己创建的进程。

1. 提供「作品比较」和「实验工况」两份轻量 fixture，改变数据及布局，复用同一份组件注册表、校验与渲染逻辑。至少包含纵向容器、网格、文本、多选、日期及预置动作。拒绝未知组件、非法属性、任意 HTML/JS、未知动作和超限嵌套。出现错误只降级该块，保留两侧正文。
2. 模拟同一条回答按顺序出现前文、完整卡片、第二个组件和后文。用本地事件表达块完成，不把任意 Markdown 代码块当作指令。组件未完整时不执行。卡片可操作后后续正文继续出现，已选值不重置。放大再收起共用同一选择状态。
3. 选择两项及日期 → 预设动作把结果汇入模拟输入框 → 可预览、移除一个、补充文字 → 用户确认后才产生一条本地模拟消息。同一来源改选只更新对应草稿。保留已提交快照，后续改选不篡改旧消息。显著标明「本地演示，不发送给 Agent」。
4. 仅用模拟会话的有限非敏感数据验证刷新恢复与会话隔离。建议 sessionStorage 独立命名空间，保存已声明选项和提交快照，提供重置。勿持久化自由输入的私密数据。不得触及生产 Store、网络发送、审批、Ask User、工具执行或真实付费网页检索。
5. 工作流至少配一条自动化交互测试，另覆盖非法输入、重放去重、草稿移除、会话切换及主题/窄屏。测试实际渲染组件，避免为测试写一份独立模拟实现。能运行就先打通一次再往下走。

正式协议尚未定稿。当前引用 v1 仅有 media/quote/image/file，不得伪造引用。只在简报中列出正式接入需要决定的块边界、结果引用、历史版本、服务端授权和上下文摘要。**不在本轮改 Contract/ADR、后端、SSE 协议或上生产，也不做 L3。**

### 2　真实聊天体验（F4 + F2）

- [F4](F4-motion.md) 只落地首三处。新引用 140ms 淡入，发送/停止 120ms 原位过渡，工具展开 150–180ms。保留减少动态效果、键盘焦点和点击即时性。历史标签及正文不重播。复用已有 CSS，避免大范围样式改动。输入框若并发修改，先集中在 ReferenceChipList、ActivityTimeline 及局部 CSS，最后再核对发送按钮。不要触碰网页检索状态、额度及审批。
- [F2](F2-stream.md) 优先验证抖动、底部跟随与上读。复现重复写入才统一滚动调度。若实际瓶颈在高频刷新或订阅，按证据选收益最大的一处。首段不推迟、终态不丢尾段、换会话不串消息。禁止仅凭 batch4 模拟数字上线固定四段刷新。涉及待处理异步回调时必须补失效/取消/重放用例。无法验证高风险时序就不改这条路径。
- F1 只补必要的稳定行回归，重点是未变历史行跳过、更新后的历史引用和终态仍然刷新。无需重写 F1，禁止只比较 ID 或正文。发现明确回归再定向修复。

### 3　首屏与收尾（F3）

按 [F3](F3-startup.md) 检查最多一条依赖路径，优先看全局媒体详情。生产构建或浏览器受阻时，先完成本地测试和其余验收，首屏结论记 NOT RUN。不要启动真实后端，不复用未知服务，不覆盖现有 .next。缺测量不承诺加速。

### 4　统一验收，交给 Codex

按改动风险做定向验证，最后集中检查一次。失败后只重跑受影响项。以下从仓库根目录开始，记录每项退出码。lab 测试如果不在现有 Vitest include 内，显式指定独立配置并确认测试数非零。

```powershell
Push-Location frontend
Get-Location
$env:TEMP=(Resolve-Path .tmp).Path
$env:TMP=$env:TEMP
node node_modules/vitest/vitest.mjs run src/components/chat/MessageList.test.tsx src/components/chat/ChatInput.test.tsx src/components/chat/index.test.tsx src/components/chat/references.test.ts src/components/chat/ActivityTimeline.test.tsx src/components/chat/sessionResume.test.ts
node node_modules/typescript/bin/tsc --noEmit --incremental false
Pop-Location
node docs/frontend-qa/deepseek/bench/run.mjs
git diff --check -- frontend
node docs/frontend-qa/deepseek/bench/review.mjs finish $reviewId
git status --short -- frontend docs/frontend-qa
```

另运行本地 ESLint 检查本轮改动的 TS/TSX、原型测试和受影响的 Store 或媒体测试。使用模拟场景验收 1440/390、明暗主题、减少动态效果、键盘和快速切换。无浏览器则报告 NOT RUN，保留启动方法和复测路径。性能比较仅用同场景改前后 full，在 10/100/200 条上各报中位数；隔离探针不是上线成绩。切勿把 F1 之前的收益算作本轮。

**报告限制**　单份 V1-RESULT，尽量一页。记录启动命令、演示路线、每项 DONE / PARTIAL / BLOCKED / NO CHANGE 及依据、自己的文件与具体区段、同期外部变动、reviewId 及 diff 路径、回归命令与退出码、实际数字、未验证和后续决定。人工区分本轮与并发修改，差异脚本只记录时间窗口。对话只回精简摘要。未交付可运行入口时明确标为 PARTIAL。

**停止条件**　完成上述交付和一次集中修复后停止。局部阻塞允许跳过有依赖的项，只有所有独立工作耗尽或继续会覆盖外部改动、需要额外授权时才提前结束。不要为追求数字追加重构或自动启动下一轮。
