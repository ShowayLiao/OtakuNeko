# V1-RESULT — v1-0c719bfb

V1 长程交付简报：F1 回归 + F2 + F3 + F4 + F5/F6 本地原型。执行依据 `docs/frontend-qa/deepseek/RUN-V1.md`，未提交、未部署、未改线上协议。

## 元信息

- ID / reviewId：`v1-0c719bfb`；基线 commit：`bde3333`
- 基线：F1 已交付（长会话渲染约 3×，由 F1 报告记录）；V1 起点 bench 10/100/200 条 full 中位数 **54.4 / 76.9 / 89.4ms**
- review 快照：`frontend/.artifacts/review-v1-0c719bfb/before`（332 文件，V1 前）与 `after-1797168222712`（371 文件，finish 后）；diff：`frontend/.artifacts/review-v1-0c719bfb/after-1797168222712.diff`（275KB，仅时间窗口，含并发改动，需人工区分）
- 当前步骤：V1 全部实现完成，等待 Codex 独立审计。

## 可运行入口

- **L2 本地原型**（F5/F6）：
  ```powershell
  cd frontend
  $env:TEMP=(Resolve-Path .tmp).Path; $env:TMP=$env:TEMP
  node node_modules/next/dist/bin/next dev lab/genui -p 4310 --hostname 127.0.0.1
  ```
  打开 `http://127.0.0.1:4310/`。已验证 HTTP 200、SSR HTML 26,396 字节、标题「L2 声明式界面 · 本地原型」、含「本地演示，不发送给 Agent」；验证后已关停（端口 4310 已释放）。README：`frontend/lab/genui/README.md`（协议、复用矩阵、契约差异、限制）。
- **演示路线**：播放/单步 → 第 2 事件块就绪 → 选两部作品 + 日期 →「把作品与日期汇入草稿」→ 移除日期/补文字 →「发送（本地模拟）」→ 切 mock-b 再切回 → 刷新 → 重复投递 → 清空本地存储。
- **现有聊天界面**：运行方式不变（`frontend` 下 `node server.mjs`）。回归基准备用脚本：仓库根 `node docs/frontend-qa/deepseek/bench/run.mjs`。

## 交付状态（DONE / PARTIAL / BLOCKED / NO CHANGE）

- **F5/F6 本地原型 — DONE**：新增 `frontend/lab/genui/**` 34 文件（app 页面/样式；`src/spec` registry 白名单+校验+归一化；`src/stream` 本地事件 + `src/state` reducer/去重；`src/storage` sessionStorage 命名空间；`src/render` 9 原语安全渲染；`src/components` 主界面；两个业务 fixture + 鲁棒性 fixture；tests 8 文件 62 用例）。`vitest run --config lab/genui/vitest.config.ts` → 8 files / 62 tests passed，exit 0；`tsc -p lab/genui/tsconfig.json` → exit 0。渲染/选择/草稿/提交快照/恢复/降级/去重/双主题/390 窄屏均有测试；**真实浏览器视觉 NOT RUN**。
- **F2 聊天滚动与流式体验 — DONE（浏览器指标 NOT RUN）**：新增单调度器 `frontend/src/components/chat/followScroll.ts`（rAF 内合并、写前重查条件），`frontend/src/components/chat/index.tsx:40` 引入，`:1672-1729` 用 writer 统一近底写入（原每 token 由 messages 效果与 ResizeObserver 两处写 scrollTop，合并为一帧一次读+一次写），保留上翻暂停、回底恢复、会话切换、终态收敛；`followScroll.test.ts` 4 passed，`index.test.tsx` 60 passed。**真实游标/首 token/主线程指标 NOT RUN**（无浏览器工具），风险见下。
- **F3 媒体详情首屏 — DONE（冷启动指标 NOT RUN）**：`frontend/src/components/media/MediaDetailHost.tsx` 改为 `next/dynamic` 按需加载 `MediaDetailModal` + 空闲预热 2.5s，首次打开后保持挂载（弹窗内部状态跨关闭与原常驻一致）。生产构建（Turbopack）前后首屏同步 client chunk：**18→12 个、raw 1139.1→784.5KB（−31.1%）、gzip 378.7→259.1KB（−31.6%）**；`next build` BUILD_EXIT=0。冷启动 LCP/主线程长任务 **NOT RUN**。
- **F4 聊天交互连贯性 — DONE（视觉 NOT RUN）**：发送按钮图标切换 `ChatInput.tsx:707-723` + `Composer.module.css:302-318`；引用 chip 入场 `ReferenceChipList.tsx:19,40,55` + `Composer.module.css:657-668`（仅新增引用触发，去重后不重复播放）；活动面板用户展开 `ActivityTimeline.tsx:150,213,254` + `globals.css:226-243`（170ms，仅用户展开）。只动 opacity/transform，`prefers-reduced-motion` 全部关闭，无新增依赖；逻辑由 ChatInput 19 / ActivityTimeline 17 用例覆盖。**视觉与浏览器手感 NOT RUN**。
- **F1 回归 — DONE**：新增 `MessageList.memo.test.tsx`（3 用例：流式 delta 只重渲染活动行、历史内容变化仍更新、终态下发到历史行）；`MessageList.test.tsx` 28 passed；角色 map 稳定化 `MessageList.tsx:392`；`hidden` 引用语义保持一次一条。
- **性能（同一 bench、同一构建方式，5 样本中位数；before=V1 前基线，after=3 次运行中位数）**：10 条 **54.4→51.9ms**；100 条 **76.9→75.5ms**；200 条 **89.4→98.8ms**（三次 88.8/98.8/113.5，单样本跨 34.5–217.1ms，噪声内）。V1 无性能目标；F1 的 3× 收益保留（渲染计数：200 条历史每 delta 2400→24 次 Markdown 渲染）。

## 验证命令与退出码（实际执行）

| 命令 | 结果 |
| --- | --- |
| `vitest run` 8 文件（MessageList / memo / ChatInput / ActivityTimeline / followScroll / index / MediaDetailHost / MediaDetailModal） | 8 files / **146 tests passed**，exit 0 |
| `vitest run src/components/chat/references.test.ts` | **19 passed**，exit 0 |
| `vitest run --config lab/genui/vitest.config.ts` | 8 files / **62 tests passed**，exit 0 |
| `tsc --noEmit --incremental false`（frontend） | exit 0 |
| `tsc -p lab/genui/tsconfig.json` | exit 0 |
| `eslint`（本轮聊天/媒体 11 个文件） | exit 0（`index.tsx:810` 无关告警属并发 web-retrieval 改动，不在本清单） |
| `node docs/frontend-qa/deepseek/bench/run.mjs` | 1 test passed，exit 0 |
| `git diff --check -- frontend` | exit 0（仅 CRLF 提示） |
| Lab dev SSR 冒烟 | HTTP 200 / 26,396B，exit 0（已关停） |

## 改动范围

**本轮自有（未 commit）** — 具体：`frontend/src/components/chat/followScroll.ts`、`followScroll.test.ts`（新）；`index.tsx:40,1672-1729`；`frontend/src/components/media/MediaDetailHost.tsx` 与 `MediaDetailHost.test.tsx`（新）；`ActivityTimeline.tsx:150,213,254`、`ActivityTimeline.test.tsx`（+2 用例）、`app/globals.css:226-243`；`ChatInput.tsx:281,303,367,522,707-723`、`ChatInput.test.tsx`（+动效用例）；`ReferenceChipList.tsx:19,40,55`、`Composer.module.css:302-318,657-668,813`；`MessageList.memo.test.tsx`（新，F1 回归；`MessageList.tsx` 为 F1 已交付，本轮未再改）；`frontend/lab/genui/**`（34 文件，含 README/配置）；`docs/frontend-qa/deepseek/V1-RESULT.md`（本文件）。

**并发外部改动（未触碰，供审计区分）**：后端 context/web-retrieval 大范围新增/修改（ADR-0038~0046、`docs/contracts/`、benchmarks、harness 各层与测试等）；前端 web-retrieval 相关 `ApprovalPanel*`、`index.test.tsx`、`SettingsShell.test.tsx`、`Settings/nav.ts`、`lib/activityTimeline.ts`、`services/agent/client*`、`services/v2/types.ts`、`stores/useChatStore.ts`、`app/console/settings/web-retrieval/**`、`ChatInputBaseCheck.tsx`、`MessageSources*`、`lib/safeExternalLink*`；仓库根 `AGENTS.md`/`ARCHITECTURE.md`/`CONTRACTS.md`/`CLAUDE.md` 及 docs 其他未提交内容。`frontend/lab/genui/tsconfig.json` 的 jsx/include 调整由 Next dev 在 lab 内自动完成，未影响正式配置。

## 未验证事项与风险

- 无浏览器工具：L2 原型视觉/布局/弹层/动画/键盘焦点、F2 真实滚动指标与 jitter、F4 动效观感、F3 冷启动 LCP/长任务均 **NOT RUN**；需按上面入口人工验收。
- F2 仅经 jsdom 单测与代码推理，未在真实高刷/低性能设备验证；若出现滚动回归，可回退 `index.tsx` 相关 hunk 并删除 `followScroll.*`（不影响其它改动）。
- F3 收益以 Turbopack 生产构建 client manifest 同步 chunk 的 raw/gzip 计，未含 LCP；媒体详情首次打开会新增一次异步 chunk 加载，空闲预热会在 2.5s 内主动加载该 chunk。
- F6 契约差异 8 条（见 lab README）：卡片选择结果 refs 扩展、块三态（参数/未提交草稿/已提交快照）、instance/answer 关联与流中断/重连去重、历史只恢复初始参数与已声明选择、服务端权威校验、选择型动作确认契约、禁 innerHTML/eval/on*/任意 URL、specVersion 版本协商——均需后续 Contract/ADR 决策，本原型不接真实 SSE/store/后端。
- F5 复用矩阵 8 行在 lab README；本轮未把 AskUserPanel/ApprovalPanel/InteractionPanel 抽为共享原语（避免为原型改动正式组件）。
- 性能：200 条 full 中位数 88.8–113.5ms 波动，相对 V1 基线约 +0~10%（噪声内）；未追求进一步优化，非 V1 目标。
- 未提交、未部署、未改 API/权限/审批/持久化/SSE 协议；review diff 含并发改动，仅作时间窗口证据。
