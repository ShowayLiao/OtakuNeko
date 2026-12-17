# Structured Message 前端 P4–P5 交付笔记

日期：2026-11-29 · 分支 `refactor/unified-tool-registration` · 范围：仅前端（计划第二批 P4–P5）
契约依据：`docs/contracts/structured-message-input-v1.md`（冻结 v1）
未提交 git，未修改 backend/**、docs/contracts、docs/adr 与计划文件；工作区既有在途改动全部保留。

## 完成状态

- P4：完成（结构化引用编辑、草稿生命周期、结构化发送与失败恢复、自适应布局）。
- P5：完成主体（历史引用展示、选区引用、媒体入口统一、乐观/历史共用组件、e2e 用例已写），Playwright 因沙盒无法启动记为 NOT RUN。

## P4 实现摘要

- `ChatInput` 现持有 `text + references: ComposerReference[]`，`onSend(text, references)`：
  - 卡片列表顺序保持，同对象多实例允许；搜索选择入口用 `referenceTargetKey` 去重，桥接入口（选区/媒体详情）仍允许同对象多实例。
  - 单条展开详情（`ReferenceDetail`）位于卡片列表上方；评论输入写回对应引用，空评论删除 `annotation`；删除按钮为独立兄弟按钮，不触发展开。
  - 键盘：chip 为原生 `button`（Tab/Enter/Space 展开），`aria-expanded`/`aria-controls`，删除按钮独立可聚焦。
  - 仅引用空正文也允许发送；保留 IME 组合保护、Enter 发送、Shift+Enter 换行、Stop 复用、禁用态。
- 草稿：`sessionResume.ts` 按 `chatDraftScope(identityEpoch, sessionId)` 存 `{text,references}`；新会话用 `…:new` 临时键，`createSession` 成功后 `migrateChatDraft` 到确认 Session 键；身份切换 `clearChatDraftsForEpoch` 清理旧代次；兼容旧单槽 `otakuneko:chat:draft` `{scope,text}`（新写入时使旧键失效）。
- 发送：`chat/index.tsx#handleSend` 用深拷贝快照调用 `acceptRun`（`input: {text, references}`，空引用时不带 `references` 键）；乐观消息 `extra` 带 canonical `references` 与本地 `referenceDisplay`；已删除「参考媒体：」正文拼接。
- 失败恢复：确定失败（无 operation / ApiError <500 或 `agent_*_unavailable`）生成 `restoreDraft {token,text,references}`，`ChatInput` 仅在正文或引用为空时回填，不覆盖较新编辑；Session/身份切换清空待恢复快照。
- Retry：`handleRetry` 从失败 turn 的 user 消息 `extra.references` 重发完整引用（与 `retryOfRunId` 同发），正文为空仅引用时也可重试。
- 布局：`Composer.module.css` 新增 `.scrollRegion`（详情→卡片→正文，超出滚动），卡片 `max-height:45dvh; min-height:96px`，工具栏在滚动区外常驻；chip 高 32px；`@container (max-width:480px)` 收紧高度、隐藏 `.secondaryTool`、chip 标题限宽；兼容 `env(safe-area-inset-bottom)` 与 `dvh`。

## P5 实现摘要

- 历史引用：`MessageList` 对 user transcript 行用 `historyReferenceViews(display, references)` 渲染同一个 `ReferenceChipList`；默认收起、点击展开、全局同一时刻仅一条；历史详情 `mode="readonly"`（无评论输入、无删除），只显示服务端 `display` 快照；`available=false` 只显示 `unavailable_reason`，不显示受保护内容。
- 查看来源：local media → `openMediaDetail(media_id)`；external media → 明确提示无本地详情页；quote → 按 `data-entry-id` 滚动定位并高亮 2s，找不到时提示「来源消息不在当前加载范围内」。
- 选区引用：已完成且持久化消息的 `[data-message-content]` 上 `mouseup`/Shift+keyup 弹出轻量菜单（引用/复制）；DOM Selection → 前缀 UTF-16 长度 → `quoteReferenceFromSelection` 按 occurrence 转 Unicode 码点半开区间；`message_id=entry_id`、`revision_id=source_version`、`selected_text` 为原文切片；跨消息、流式、未持久化、Markdown 无法唯一映射时无「引用」项并提示仅复制。引用经 `queueComposerReference` 进入 Composer 列表，可编辑评论。
- 媒体入口：Composer 搜索选择构造 local media `ReferenceItem`（`catalogItem.media_id` 优先）；作品详情「与 AI 讨论」继续走既有 `chatReference` 桥，`ChatInput` 挂载时消费一次（`consumeQueued…` 清队列），快切/新对话不重复消费；桥支持 external triple（`provider + entityType + externalId`，外部实体优先 external，否则 local）。
- 乐观消息与刷新后 transcript 共用同一卡片组件；旧纯文本聊天与既有 retry/审批/reconcile 流程未改语义。

## 修改文件

新增：
- `frontend/src/components/chat/references.ts`、`references.test.ts`
- `frontend/src/components/chat/ReferenceChipList.tsx`、`ReferenceDetail.tsx`
- `frontend/src/components/chat/composerReferenceQueue.ts`
- `frontend/e2e/structured-message.mock.spec.ts`、`structured-message.fake.spec.ts`

修改：
- `frontend/src/components/chat/ChatInput.tsx`、`ChatInput.test.tsx`
- `frontend/src/components/chat/Composer.module.css`
- `frontend/src/components/chat/MessageList.tsx`、`MessageList.test.tsx`
- `frontend/src/components/chat/index.tsx`、`index.test.tsx`
- `frontend/src/components/chat/sessionResume.ts`、`sessionResume.test.ts`
- `frontend/src/services/agent/client.ts`（TranscriptEntry 增 `source_version`/`references`/`display`，新增 `AgentReferenceDisplayItem`）
- `frontend/src/stores/useChatStore.ts`（Message `entryId/sourceVersion`，MessageExtra `references/referenceDisplay`）
- `frontend/src/features/MediaAssist/chatReference.ts`（可选 `provider/externalId` 解析；该文件为工作区既有未跟踪在途文件，仅做最小扩展）
- `frontend/e2e/support/agent_fake_server.py`（transcript `references` 回显 + `display` 形状补全）

## 实际运行命令与结果

1) 单元/组件测试 — PASS
```
$env:NODE_OPTIONS='--require .artifacts/vitest-realpath-shim.cjs'
pnpm --dir frontend exec vitest run --pool=threads src/components/chat/ChatInput.test.tsx src/components/chat/index.test.tsx src/components/chat/MessageList.test.tsx src/components/chat/references.test.tsx src/components/chat/sessionResume.test.ts src/services/agent/client.test.ts
```
结果：EXIT=0，6 files / 126 tests 全部 PASS（ChatInput 14、index 57、MessageList 25、client 12、references 9、sessionResume 9）。

2) 类型检查 — FAIL（既有基线，非本次生产代码）
```
pnpm --dir frontend typecheck
```
结果：EXIT=2，293 个错误（改动前基线 296）。错误集中在其他 teammate 在途/未跟踪文件（`src/features/Personal/*`、`src/features/Models/*`、`src/lib/apiProxy.test.ts`、`src/services/agent/sse.test.ts` 等）与仓库既有 `e2e/*.spec.ts`（Playwright 类型未解析的同类错误）；本次新增 e2e 文件沿用现有 spec 的同一 import 模式（11+16 条同类错误），生产组件 `references.ts`、`ReferenceChipList.tsx`、`ReferenceDetail.tsx`、`MessageList.tsx`、`index.tsx` 无新增类型错误；`ChatInput.tsx` 的两处事件 implicit any 与 `SearchBar.tsx` 等既有 antd 事件同源。无法在本工作区取得 typecheck 全绿。

3) ESLint（改动文件） — PASS
```
pnpm --dir frontend exec eslint src/components/chat/ChatInput.tsx ... e2e/structured-message.mock.spec.ts
```
结果：EXIT=0，0 errors；仅 `index.tsx:745` 一条既有 `react-hooks/exhaustive-deps` warning（非本次逻辑）。

4) Playwright 用例收集 — PASS
```
pnpm --dir frontend exec playwright test --list e2e/structured-message.mock.spec.ts e2e/structured-message.fake.spec.ts
```
结果：EXIT=0，收集 10 tests（mock：desktop/tablet/mobile 各 3；fake：fake-backend 1）。

5) Playwright 实跑 — NOT RUN（沙盒限制）
```
pnpm --dir frontend exec playwright test --project=desktop e2e/structured-message.mock.spec.ts --reporter=line
```
结果：EXIT=1，`Error: spawn EPERM`（浏览器/子进程启动被沙盒拒绝，与代码无关）；未伪造 PASS，mock 三视口与 fake 闭环均未实跑。

6) fake server 语法检查 — PASS（仅语法）
```
python -m py_compile frontend/e2e/support/agent_fake_server.py
```
结果：EXIT=0。项目 uv 环境验证 NOT RUN：`uv run` 在沙盒中报 `Failed to initialize cache … os error 5`（缓存目录 ACL 拒绝）。

## 未完成项与风险

- e2e 未实际执行：`structured-message.mock.spec.ts` 覆盖历史卡片只读/单开、选区引用空正文、评论发送；`structured-message.fake.spec.ts` 覆盖选区引用入库 + display 快照 + 刷新后历史只读。待可启动浏览器的环境补跑。
- typecheck 全仓红为既有工作区状态（其他在途改动 + e2e tsconfig），本次无法给出全绿证据；e2e 新文件与现有 e2e 的同类类型错误未单独治理。
- 外部媒体「与 AI 讨论」入口当前无 UI 生产者：搜索只返回本地目录条目，作品详情为本地媒体；`chatReference`/`references.ts` 已支持 external triple，但尚无入口构造，属契约预留而非已覆盖流程。
- Markdown 正文选区映射为启发式（渲染文本 → 原文唯一出现位置）；含重复短语或 Markdown 语法导致无法唯一映射时按设计只给复制/提示，码点区间不应视为任意 Markdown 选区均精确。
- 历史评论不可见：`display` 快照不含 annotation（契约规定 display 为服务端只读投影），历史详情不展示发送时的评论。
- 浏览器视觉验收未做（Composer 上下空间、45dvh 上限、窄容器折叠、移动端安全区）；CSS 已按计划实现，需人工在桌面/平板/手机视口确认。
- `ChatInput` 以 `identityEpoch:sessionId` 作 key remount 以切换草稿作用域；会话切换时未发送草稿按 Session 隔离恢复，已由单测覆盖。
