# F3 · 首屏体积与会话切换

**先找慢在哪里。** 用生产构建验证 JS 体积和启动速度。若慢在等待服务端，单列结果，不把等待归到组件库。

## 先分三段量

| 场景 | 固定操作和口径 |
|---|---|
| 冷启动 | 同一桌面视口、浏览器、缓存策略和本地 mock，导航至首页 → 输入框已启用且能输入。记录 LCP、初始 JS 实际传输字节和主线程执行时间 |
| 已缓存切换 | A、B 各 100 条消息，交替点击。分别记录点击 → 正确会话首条可见、点击 → 允许提交。不要提前开放尚在恢复的输入框 |
| 首次打开媒体详情 | 点击 → 内容可操作，记录首开与重开，避免将首屏等待搬到常用入口 |

每种冷启动至少五次取中位数。输入或切换的 P95 需足够样本，少于 30 次只报中位数、范围和样本数。固定数据、构建模式、设备和网络。开发服务器、生产构建、jsdom 分表报告。不要上报完整 HAR、认证头或聊天正文。

## 可疑点，按证据选一个

1. `frontend/src/app/APPLayout.tsx` 静态引入 `MediaDetailHost`，继续依赖 `MediaDetailModal`、评分、进度和媒体辅助能力。查路由实际下载的 chunk，确认后再考虑让轻量宿主常驻，详情内容按首次打开加载。保留 loading、错误提示、焦点恢复、快速关闭和 A→B 切换。
2. 审查实际进入首页的 Markdown 代码高亮、媒体弹窗、图标和组件库依赖。看生产 Network 和 Coverage。仅 package.json 里有 Recharts、Ant Design 和 LobeHub UI 不能证明首屏加载，避免整库替换。必要时只拆一条依赖路径。
3. `src/components/chat/index.tsx` 的 `restoreSession` 已有缓存投影和历史活动后台重放。区分显示缓存、获取 transcript、检查最新 Run、后台补齐旧活动。不要跳过身份校验、Run 确认、重放或用户输入门禁。优先排除无关区域重渲染。

## 可复现入口

从 frontend/ 检查本地 `package.json`、`server.mjs`、`next.config.ts` 与 `playwright.config.ts`。确认没有占用同一输出目录的服务后，在隔离的前端构建目录或空闲工作区执行 `node node_modules/next/dist/bin/next build`。仅使用本地模拟接口，勿覆盖在用的 .next。启动参数沿用实际仓库脚本。没有可隔离环境就记录 NOT RUN，不拿旧构建当基线。

Mock 用例可参考 `e2e/f1-ui.mock.spec.ts`、`e2e/reference-visual-qa.mock.spec.ts`。默认 Playwright 配置还会启动 Python fake server。优先在明确隔离的本地 mock 前端上使用 `E2E_EXTERNAL_SERVER=1` 和指定的 `E2E_BASE_URL`，仅跑所需 mock 用例。禁止连接真实后端。若需 Python，遵循根 AGENTS.md，显式进入 backend/ 核对目录、uv 同步、确认解释器后再按规定启动。

保留验证前后首屏和首开详情的数字。若拆分收益低于波动或常用功能明显变慢，就不保留该拆分。
