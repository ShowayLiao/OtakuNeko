# F2 · 流式更新、滚动与后台会话

按现象选一个切口。优先复现“上滑看旧消息会被拉回”和“输出期间滚动抖动”。F1 成果只说明列表级成本。先用 mock 流看帧、提交和滚动写入次数，不凭猜测叠加优化。

## A　滚动抖动或阅读位置变化

`frontend/src/components/chat/index.tsx` 搜 `nearBottomRef`、`scrollTo`、`ResizeObserver`、`lastScrollTopRef`。目前消息变化触发 smooth 跟随，观察器也可能直接写 scrollTop。先记录同一帧写入次数和滚动目标。若重复写入，统一到一个调度点，合并读写，保留原有跟随条件。不要新建全局滚动服务。

| 操作 | 必须观察到 |
|---|---|
| 底部流式输出、图片延迟加载 | 跟随末尾，不每段启动 smooth。若帧内重复写同一位置，只写一次 |
| 主动向上滚动、选择旧消息 | 停止自动跟随，后续 token、工具、尺寸变化均不得抢走阅读位置 |
| 主动回底、发送、切换会话 | 沿用现有定位语义。仅主动回底可短暂平滑，减少动态效果时直接定位 |
| 输入多行、展开面板、移动键盘 | 输入区可操作，内容不遮挡，不强制回底 |

## B　突发增量仍然阻塞交互

只在测到过多 commit 时研究 `watchRun`。先看 `skipAnswerChars`、`isCurrentWatch`、`applyProgressDelta`、`appendDelta`、`loadTranscript` 和 `restoreSession`。保持服务端事件、原始顺序、Store 版本与去重逻辑。优先合并可见正文刷新，首段立即出现。不要约定每四段才显示。低频输出无额外等待。

- 旧回调执行前复核身份、会话、Run 和 watcher 代际。同一会话重试也会换 Run。换身份或失效后丢弃旧工作，禁止跨会话拼接。
- 有效末段在终态、错误和切换前按现有权威数据顺序处理。已被 transcript 覆盖的缓冲不得再附加。后台页暂停帧调度时终态仍能收敛。卸载时清理回调。审批、Ask User、持久事件和取消命令不进入缓冲。
- 模拟首段、同帧多段、尾段紧接完成、隐藏页、切换会话、身份变化、断线重放、取消和重试。核对完整文本逐字一致，旧事件绝不污染新消息，命令和审批次数不变。缺少用例时只补受影响路径。

## C　后台会话拖慢输入

检查 `cachedRuns`、`cachedSessions`、`sessionRunStatuses` 和 `src/stores/useRunExecutionStore.ts`。先验证未展示的 Run 是否触发聊天正文和侧栏重复提交。若成立，按渲染所需的状态或 ID 缩小订阅，保留未读标记和并发状态。不要替换 Zustand。已有 Store 基准只测数据投影成本。

## 验收

从 frontend/ 用本地 `node node_modules/vitest/vitest.mjs run`，按改动追加 `src/components/chat/index.test.tsx`、`src/components/chat/sessionResume.test.ts`、`src/stores/useRunExecutionStore.test.ts`、`src/stores/useRunExecutionStore.p6.test.ts`。沿用 F1 的临时目录设置。涉及类型则跑本地 tsc。

浏览器用小段、突发、持续三类 mock 流，记录同样内容下首段出现延迟、React 提交次数、每帧滚动写入和主线程长任务。浏览器不可用时只能报告逻辑测试。一次修一个问题，确认收益后停。涉及服务端协议变更时先提出单独方案。
