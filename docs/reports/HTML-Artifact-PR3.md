# HTML 作品 PR 3 本地验收

工作树分支 feat/artifact-protocol，基线为 PR #79 的 b4b020e1c48216265a8b4132b42f4c19bb248133。高风险协议变更，独立复核及合并确认待办。

## 收尾复验

同步 origin/main 738239b902094a6bf70c2ba1a452096b28352cc5 后，集成基线为 56b8d0687773b94e9688872d541a010027e15df4。下方原验收记录保留，以下为同步后的验证。

- pnpm typecheck、pnpm test --maxWorkers=3、pnpm lint、pnpm build 分别退出 0。134 个文件 1409 项通过，9 条既有 lint 警告。
- uv run --locked python -m ruff check src/otakuneko_backend/agent_http_api.py 退出 0。uv run --locked python -m pytest -q tests/backend/integration/test_http_html_artifact.py tests/backend/integration/test_http_genui.py tests/harness/integration/test_html_artifact.py tests/harness/integration/test_rich_output_integration.py tests/backend/integration/test_data_source_consistency.py tests/backend/integration/test_mcp_remote_discovery.py --tb=short 退出 0，回环直连，59 项通过。
- scripts/check_commit.py 的分支、基线、范围和消息检查通过，敏感赋值扫描退出 1。使用同一检查器逐行对比暂存版本与集成基线，61 处匹配为原有相同行。新增一处为合成测试的整数输入预算。检查器与门禁保持原样。
- 随后主线 #80 仅变更四个聊天设置卡片宿主相关文件。同步 origin/main f2d86c9a9fed4eeca9be443ff3e8ade9f4a5d06e 后集成基线为 e0b14775b563d2ba459f6f208fc4cc86832ae841。pnpm test --maxWorkers=3 src/components/chat/ChatPage.settingsCard.test.tsx src/components/chat/SettingsCardHost.test.tsx src/components/chat/index.test.tsx src/services/agent/genuiCapability.test.ts src/services/agent/client.test.ts src/services/agent/htmlArtifact.test.ts 退出 0，138 项通过。pnpm typecheck 退出 0。

## 交付范围

- [契约](../contracts/html-artifact-v1.md)、[ADR-0052](../adr/ADR-0052-html-artifact-output.md) 与 CONTRACTS.md 入口。保持 GenUI 现有格式、业务授权、工具边界与 Run 状态不变。
- 后端 contracts/html_artifact.py、artifact_kit.json、execution.py，runtime/engine.py，sessions 下的 service、transcript、reference_resolution 和 agent_http_api。仅协商成功的 Run 收到组合指令。模型在回答中选择格式，不额外发起分类请求。没有新增第三方依赖、表、外部服务或工具。核心纯解析，Kit 资源随包读取，业务 HTTP 层依赖核心。
- 前端 services/agent 下的 genuiCapability、client、htmlArtifact 及其测试。仅接受已提交的 assistant 行和同一成功 Run，正式聊天不发送 html_artifact，也不创建侧栏。
- [验收页及复验命令](../../frontend/lab/neko-protocol/README.md)。lab/neko-runtime/server.mjs 在显式 --protocol 模式使用新页，执行仍交给 PR 2 隔离窗口。后端 preview_html_artifact.py 使用本地合成模型和真实 Runtime。实验页不接受自定义用户数据、不连接业务服务。

## 证据

以下均在本工作树执行，后端使用 backend 下锁定的 uv 虚拟环境，前端使用 frontend 下冻结的 pnpm 依赖。

| 检查 | 结果 |
| --- | --- |
| uv sync --locked，uv run --locked python -c "import sys; print(sys.executable)" | PASS，退出 0，解释器位于本工作树 backend/.venv |
| uv run --locked python -m pytest -q tests/harness/integration/test_html_artifact.py tests/backend/integration/test_http_html_artifact.py --tb=short | PASS，退出 0，27 项，含非协商回退、受信指令、单次调用、版本、无效围栏、历史和引用边界 |
| uv run --locked python -m tests.harness.integration.preview_html_artifact | PASS，退出 0，六个固定回答，各一次脚本模型调用 |
| uv run --locked python scripts/evaluate.py context run --suite ../benchmarks/otakuneko-context-quality-v1/suite.json --profile full --mode offline --output-dir .artifacts/protocol-c5，再执行 context evaluate --report 本次报告 --gate ../benchmarks/otakuneko-context-quality-v1/gate.json | PASS，退出 0，15/15，仅代表现有离线基准 |
| uv run --locked python scripts/check.py --batch CCO-R1.2 | 首次 FAIL，退出 1，Inspector 回环 HTTP 502。进程内设置 NO_PROXY=127.0.0.1,localhost,::1 后单跑 Inspector 4/4，再执行全量 PASS，退出 0，2864 项通过、4 项跳过。必需用例、静态检查、构建 wheel、隔离安装和仓库外导入通过。另用 uv run --locked python -c 和 zipfile 核对 wheel 中的 artifact_kit.json 与源码逐行一致，退出 0 |
| uv run --locked python scripts/check_backend.py --work-package Batch11-B --require-postgres | FAIL，退出 2，缺少专用测试 DSN，本机 Docker Desktop 引擎不可达。PostgreSQL NOT RUN |
| uv run --locked python scripts/check_backend.py --work-package Batch11-B | FAIL，退出 1，1635 项通过，33 项跳过，两项本机回环相关用例失败。业务打包、Ruff、格式、mypy 均通过 |
| uv run --locked python -m pytest -q tests/backend/integration/test_data_source_consistency.py tests/backend/integration/test_mcp_remote_discovery.py --tb=short | 本机回环直连复验 PASS，退出 0，15 项通过，含前述两个失败用例。未在该环境下重跑整个业务门禁 |
| uv run --locked python -m pytest -q tests/harness/integration/test_html_artifact.py tests/harness/integration/test_rich_output_integration.py --tb=short | 最终注释调整后 PASS，退出 0，31 项通过。执行上下文与历史投影两文件定向 Ruff 和格式检查退出 0 |
| node lab/neko-protocol/sync-kit.mjs --check | PASS，退出 0，9 个模块的帮助及摘要与 PR 1 同源，另有 Vitest 防漂移检查 |
| pnpm typecheck，pnpm test --maxWorkers=3，pnpm lint，pnpm build | PASS，分别退出 0，125 文件 1358 项通过，9 条已有 lint 警告 |
| node lab/neko-protocol/verify.mjs 4375 | PASS，退出 0，1320 和 390 宽度下验证交互、重新运行、源码纯文本、摘要、异常隔离和页面请求范围 |
| pnpm exec playwright test --config=offline.config.ts --reporter=line e2e/genui.fake.spec.ts e2e/rich.fake.spec.ts e2e/genui.mock.spec.ts e2e/rich.mock.spec.ts | 首次备用端口与测试固定地址不符，退出 1。改用默认 8100 后 PASS，退出 0，60 项通过，4 项按桌面或手机限定跳过 |

## 限制

- 离线脚本提供指定回答。没有调用真实模型、外部 Web 或线上服务。真实格式选择准确率、真实 token 开销与生成代码可用率均为 NOT RUN。
- 实测 Kit 摘要 609 字符，原有 v2 指令 3966 字符，组合指令基础长度 5239 字符，周报案例追加 chart 与 actions 后共 5798 字符。字符数不等于 token 数。初次测试在 8192 模拟窗口触发 context_capacity_exceeded，未发出模型请求。独立组合协议样例使用 16384 模拟窗口，未改生产预算与旧测试。小窗口接入前需评估容量。
- 仅验证围栏结构、身份和版本。作品正确性和运行期安全仍取决于隔离运行环境，不能直接将正文插入宿主页面。历史只保留摘要，多轮源码回读、聊天入口、作品版本编辑及正式部署不在本次范围。
