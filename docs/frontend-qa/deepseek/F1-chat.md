# F1 · 优先减少长对话里重复渲染的工作

**本轮只回答一个问题**　流式回复最后一条消息时，能否跳过未变化的历史行，同时保持引用、状态及交互完全可用？先测，再改，再测。首轮无须做全站审计。

## 1　建立本机基线

在仓库根目录运行下列 PowerShell 命令。需要已安装的 frontend 本地依赖。Node 入口只在 frontend/.tmp 生成独立测试副本，避免 pnpm 自动联网和 Windows 系统临时目录 rename 问题。

```powershell
Get-Location
git status --short -- frontend
node -v
node docs/frontend-qa/deepseek/bench/run.mjs
$LASTEXITCODE
```

见输出 `UI-bench`。留存每组五个样本，按 history 和 mode 比较 medianMs。固定同一机器、电源模式、依赖、数据和采样方法，避免同时构建或跑其他测试。首次预热不计时。只有噪声改变判断时重测。

| 模式 | 测量内容 | 怎么用 |
|---|---|---|
| full | 单个真实 MessageList，24 次逐次更新 | 改造前后均以此列为准 |
| isolated | 复用稳定的历史 React 元素，单独挂载活动列表 | 估算可省工作量，两个独立列表会破坏部分跨行语义，禁止照搬 |
| batch4 | 每四段合并一次渲染，共六次 | 估计减少提交次数的影响，不能代表实际帧调度 |

基准累计计时不含首次挂载、网络、真实布局与绘制。使用 jsdom + Vitest，生产 Next 开启 React Compiler，结果可能不同。探针对比了消息数量和最终文本，仅覆盖简单 Markdown。不能把 full/isolated 当成实施收益。若生产实现移到父级，必须另测真实父级路径，保留原探针作旁证。

## 2　沿这一条链路定位

从 `frontend/src/components/chat/MessageList.tsx` 的 `messages.map` 开始。必要时才读同目录 `index.tsx` 的 `appendDelta`、`watchRun` 和 `<MessageList`。关注以下事实。

- 收到 `message.delta` 时写入 Run Store，并通过 `setMessages` 更新正文。appendDelta 复制数组，保留未变对象身份。先用临时计数或 React Profiler 查历史行、Markdown 及活动时间线的实际提交频次。开发环境已有 Image 弃用提示，勿将其当成用户耗时。
- 列表还会找最后一条 Assistant、构造 `roleByEntryId`、投影引用和操作。检查临时对象、数组、闭包与整份活动 Run 是否让未变行失去复用。不要仅凭文件长度或一次遍历判断主要瓶颈。

## 3　最小实施顺序

1. 若历史行确实重复执行，优先在同一列表内部提取可复用的消息行，保持原 article、稳定 key、data 属性与顺序。只传当前行需要的值。保持历史行对象稳定，必要时用 React.memo。选区、跨行来源跳转、展开引用协调仍由列表持有。
2. 避免为每行传新建的整张 Map 或回调。只投影实际相关的引用信息。历史行可能补到活动、终态、引用版本或高亮，必须随实际数据变化更新。禁止只按 ID 或正文比较，也不要用深比较掩盖问题。
3. 先复测这一步。有明显收益就停。若 React Compiler 已消除大部分开销，检查一次真正热点，再按证据决定是否保留改动。不要在此轮改 SSE、引入虚拟列表、改滚动、换 Markdown 渲染器或加动效。

## 4　验收和回退

- 定向测试覆盖不相关历史行稳定、历史行变更仍更新。优先复用已有用例。检查最后失败轮次才可重试、工具状态补写、跨消息引用定位、选中文本引用、历史高亮、复制、长代码块、恢复途中不重复气泡。不能让消息从活动态转历史态时丢掉展开状态。
- 以下命令从根目录执行，逐条记录退出码。修改 TSX 后做类型检查。如果只改局部纯展示逻辑，避免扩大到整套 E2E。

```powershell
Push-Location frontend
Get-Location
$env:TEMP = (Resolve-Path .tmp).Path
$env:TMP = $env:TEMP
node node_modules/vitest/vitest.mjs run src/components/chat/MessageList.test.tsx src/components/chat/ChatInput.test.tsx src/components/chat/index.test.tsx src/components/chat/references.test.ts
$LASTEXITCODE
node node_modules/typescript/bin/tsc --noEmit --incremental false
$LASTEXITCODE
Pop-Location
node docs/frontend-qa/deepseek/bench/run.mjs
$LASTEXITCODE
git diff --check -- frontend
```

- 记录 10、100、200 条下 full 的前后中位数和比值。目标是 100、200 条时接近或超过 3×，短会话不出现可重复的退化。实际倍率 = 改前 full / 改后 full。若仅 1.6×但行为保持、收益稳定，如实交付，说明未达 3×。无收益则撤下自己引入的复杂化，保留测量证据。
- 浏览器可用时用受控模拟数据复测 200 条历史、连续输出、选择引用、滚动上读。区分测试构建与生产构建。缺浏览器就标记 NOT RUN。若行为回归，先撤销本次对应局部改动，不覆盖任何用户变更。
