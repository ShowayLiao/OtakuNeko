# HTML 作品 PR 4 本地验收

分支 `feat/artifact-sidebar`，独立工作树基于 [PR #82](https://github.com/ShowayLiao/OtakuNeko/pull/82) 的 `ffc0ef7da57620f8ccd122c68eb1cb9514c54911`。涉及不可信内容执行边界与构建依赖，按高风险处理。独立复核和 Owner 合并确认待办。

## 主线同步和系列复核

2026-12-27，开发者自查。用 `git merge-tree --write-tree --name-only` 预演三个上游分支与 `origin/main` 的整合，均退出 0。当前主线为 `5a28850100060541f3ad710ac2f2570d5f27fa87`。PR 4 同步提交 `01c5ec917752b70786a45b10820917b6dc8f683e` 的树与预演结果一致。保留主线的 Run Inspector 可见性判断。上游分支未改动。

| 交付 | PR 基线 SHA | 复核对象 SHA | 核对内容 |
| --- | --- | --- | --- |
| #75 | `8dbf5e9210846ef11d7875c784f5cfdcd0f04610` | `e0dc08fb919f86be37994f353d3ed08c942ce460` | Kit 组件、响应式布局、主题、索引与示例。GitHub 报告 BEHIND |
| #79 | `e0dc08fb919f86be37994f353d3ed08c942ce460` | `b4b020e1c48216265a8b4132b42f4c19bb248133` | 清理规则、QuickJS 接口与限额、iframe 销毁。PR 4 共享引擎后复验 |
| #82 | `b4b020e1c48216265a8b4132b42f4c19bb248133` | `ffc0ef7da57620f8ccd122c68eb1cb9514c54911` | 选择指令、能力协商、消息投影与历史、卡片兼容性 |

三个 Draft 的 GitHub 检查汇总均为 SUCCESS，审查数和未解决线程数均为 0。主线要求分支同步和 `CI required summary`。现有 Draft 结果和本次开发者自查不能替代正式门禁或独立复核。堆叠差异含已进入主线的同步提交，后续调整基线时需重新核对。

- 同步后从 backend 执行 `uv sync --locked` 和解释器路径检查，均退出 0。`uv run --locked python -m pytest -q tests/backend/integration/test_http_html_artifact.py tests/backend/integration/test_http_genui.py tests/harness/integration/test_html_artifact.py tests/harness/integration/test_rich_output_integration.py --tb=short` 退出 0，44 项通过。
- `node lab/neko-protocol/sync-kit.mjs --check` 和三个实验页各自的 `node lab/neko-{kit,runtime,protocol}/verify.mjs 4387` 依次退出 0。UI Kit 覆盖 13 个视图与 4 种宽度。
- 同步后原浏览器组首次 60 项通过、1 项失败、4 项跳过，退出 1。旧的富内容测试会在会话恢复前发送。共用已持久化的空会话并等待恢复后，61 项通过，4 项跳过，退出 0。
- 本机生产构建用 22 轮合成回答复现较早作品无法重开。最近一轮加历史回放仅核验 21 轮。改为点击更早作品时按当前会话查询该次运行，仍需成功终态和匹配的消息版本。没有扩大自动回放范围。增加 23 轮回归，覆盖初始不请求、失败不执行、成功可打开。
- 轻量检查器显式检查 31 个路径，提交信息、分支、基线、路径与大文件检查通过，敏感信息扫描退出 1。用同一检查器对照集成基线与暂存内容，六个文件的 68 处 `assignment-secret` 命中逐行对应。分别是离线测试及模拟服务的 1、22、2 处，依赖锁文件 14 处，聊天测试和聊天页的 3、26 处。涵盖合成占位值、统计计数、并发标记及依赖名称，新增命中 0。未修改检查器。

## 变更和边界

- `frontend/src/components/chat/` 和 `src/stores/useChatStore.ts` 在发送与重试时按能力和展示偏好协商，使用正式 Transcript 及同一 Run 的成功状态识别作品。生成中不执行，失效回答可查看原文。刷新后从消息卡片重开。
- `frontend/src/features/Artifacts/` 增加消息卡片、侧栏、窄屏对话框和生命周期测试。预览与源码之间切换保留运行状态。停止、关闭或换会话时销毁实例。
- `frontend/lab/neko-runtime/` 的隔离引擎移到 `src/features/Artifacts/runtime/`。复核了相对 PR 3 的引擎差异。桥接、客体和样式保持一致，引导代码调整 Kit 导入路径并拒绝顶层自发消息。作品只交给受限 iframe 和 QuickJS。没有在宿主页执行模型脚本，没有新增工具、后端生产代码或持久化。
- `next.config.ts`、`package.json`、`pnpm-lock.yaml` 与 `.gitignore` 接入静态预览文档构建。开发和构建从同一脚本生成 CSP 摘要与页面，生成文件不入库。更新了实验页说明、ADR-0052 和 v1 聊天页消费约束。回退侧栏时停止协商，保留 PR 3 的只读投影。
- `frontend/e2e/` 使用合成回答走实际聊天页、离线服务、Runtime、流式传输和历史恢复。浏览器预置模型只在顶层页面写入。独立的本机验收链接只回放预设回答，使用本次侧栏与隔离引擎，未连接真实模型。

## 长历史修正后复验

- `pnpm exec playwright test --config=offline.config.ts --reporter=line e2e/genui.fake.spec.ts e2e/rich.fake.spec.ts e2e/genui.mock.spec.ts e2e/rich.mock.spec.ts` 退出 0，64 项通过、4 项按视口限定跳过。23 轮用例在桌面、平板和手机全部通过。
- `pnpm typecheck` 与 Next 启动同时运行时生成路由校验文件报错，退出 2。路由类型就绪后单独复跑退出 0。未修改类型规则或排除目录。
- `pnpm test --maxWorkers=3` 退出 0，143 个文件共 1488 项通过。
- `pnpm lint`、`pnpm build` 分别退出 0。9 条既有 lint 警告。
- 最终生产构建启动本机回环服务后，以 `pnpm exec playwright test --config=.tmp/long.config.ts --reporter=line` 重放最初的 22 轮场景，退出 0。冷启动未请求最早一轮，点击后取得成功终态，22 件作品均出现可用卡片，最早作品的隔离预览内容正确。临时脚本仅作本机复现，常规 23 轮回归随代码保留。

## 初次验收检查记录（同步主线前）

除注明在 backend 的命令外均在 frontend 执行。

| 命令或操作 | 结果 |
| --- | --- |
| `pnpm install --frozen-lockfile --offline --ignore-scripts` | PASS，退出 0。初次离线解析新增依赖时缺少 QuickJS 包元数据。补齐依赖后确认锁文件与本机缓存一致 |
| `pnpm typecheck`、`pnpm lint`、`pnpm build` | PASS，各退出 0。9 条既有 lint 警告。修改验收断言后定向 ESLint 和 typecheck 退出 0 |
| `pnpm test --maxWorkers=3` | 两次退出 1，各 1436 项通过。提问卡片点击后未提交。单独运行 `pnpm test src/components/chat/index.test.tsx --maxWorkers=1` 退出 0，73 项通过。在用例中显式等待会话就绪，保留提交次数与参数检查。同一并发度全量复验 PASS，退出 0，136 个文件 1437 项通过 |
| `pnpm exec playwright test --config=offline.config.ts --reporter=line e2e/genui.fake.spec.ts e2e/rich.fake.spec.ts e2e/genui.mock.spec.ts e2e/rich.mock.spec.ts` | 初测暴露会话恢复时序和测试脚本在子窗口写存储的问题。改为等待空会话恢复且仅在主窗口注入后，PASS，退出 0，61 项通过，4 项按视口限定跳过 |
| `pnpm exec playwright test --config=.tmp/ports.config.ts --reporter=line e2e/rich.fake.spec.ts` | 追加普通代码和关闭富展示的断言后，默认端口占用，退出 1。复用离线配置，仅改为回环端口 13104 和 18504 及对应路径，PASS，退出 0，4 项通过。覆盖生成期、终态打开、Kit 图表、自由样式、源码、展开、停止重跑、刷新与手机重开、切换会话及截断 |
| `node lab/neko-runtime/verify.mjs 4387`、`node lab/neko-protocol/verify.mjs 4387` | PASS，各退出 0。分别在对应实验页运行，覆盖交互、四种宽度、资源限制、异常隔离与请求范围 |
| 本机 `NODE_ENV=production` 运行 `node server.mjs --hostname 127.0.0.1 --port 4388`，Node 请求并校验响应 | PASS，退出 0。引导页 HTTP 200、no-store，实际脚本 SHA-256 与 CSP 和 Next 路由清单一致，包含 sandbox allow-scripts |
| backend 下 `uv run --locked python -m ruff check ../frontend/e2e/support/agent_fake_server.py` | 首次退出 1，基线和工作区均有两处导入排序提示。整理包含新增样例的导入后 PASS，退出 0 |
| backend 下 `uv run --locked python -m pytest -q tests/harness/governance` | PASS，退出 0，215 项通过。仅为静态检查 |
| 本机离线样例页 Playwright 与 `git -c core.whitespace=cr-at-eol diff --check` | PASS，退出 0。验收页覆盖明暗主题、模拟复制、桌面、平板、手机、Esc 关闭和格式混排 |

## 限制

本机使用合成数据。真实模型选择质量、生成代码可用率、外部请求、生产部署和独立安全审计均为 NOT RUN。离线服务缺少应用事件支持，开发页会显示相关提示，作品回归中的 pageerror 断言为空。解释器的资源限制不能覆盖浏览器布局、绘制或图像解码。预览内的交互状态不会持久化。
