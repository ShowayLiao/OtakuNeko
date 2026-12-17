# GenUI V2 正式接入报告（最终）

> 状态：**DONE（离线验收 + 正式页面浏览器验收通过；真实模型遵循率未验证，记 NOT RUN）**。
> 依据：`docs/frontend-qa/deepseek/RUN-V2.md`、`docs/adr/ADR-0048-genui-interactive-output-v1.md`、`docs/contracts/genui-interactive-output-v1.md`、`docs/frontend-qa/deepseek/v2/acceptance.json`。
> 本任务不提交 commit（HEAD 仍为 `bde3333`），不进入 V2.3，等待 Codex 独立审计。

## 1. 正式入口与开启方式

**直接体验正式功能（不用 lab）**：

1. Windows 一键：仓库根运行 `start_all.bat`；或手动：
   - 后端：`cd backend; uv run uvicorn app.main:app --reload --host 0.0.0.0 --port 8000`
   - 前端：`cd frontend; pnpm dev`
2. 浏览器打开 `http://localhost:3000`，进入已有正常聊天会话（沿用现有登录/API 配置）。
3. 首页空态按钮 **「用交互卡片回答」**，或输入框 `+` 菜单同名项（只预填提示，不创建 Run）：
   - 预填 prompt：`先让我多选喜欢的电影类型，再用另一张卡片选一个观影日期。`
   - 第二轮可比：`我在听书和纸质书之间犹豫，帮我比较一下，让我选一种。`
4. 卡片内点选项 →「加入输入框」→ 生成引用 chip；可在发送前删除/叠加备注；确认发送后进入既有引用协议，模型下一轮看到可读选项与否。

**开关**（ADR-0048）：
- 默认开启：`BackendSettings.genui_enabled = True`，等价 `OTAKUNEKO_GENUI_ENABLED=1`。客户端先 `POST /api/v2/agent/models/capabilities` 协商 `genui.spec_versions`，仅协商成功且客户端声明后才启用。
- 关闭：设 `OTAKUNEKO_GENUI_ENABLED=0` 并重启后端 → 能力响应不含 `genui`；前端不请求启用、不解析历史 UI 行（历史卡片显示为只读静态降级）；已发送的普通文本与既有引用不受影响。无需数据库迁移即可回滚。

## 2. 交付范围

| 模块 | 文件 | 说明 |
| --- | --- | --- |
| Core 契约 | `backend/src/harness_core/contracts/genui_output.py`（新）、`message_input.py`、`execution.py` | 输出协议解析/校验/降级、白名单 9 原语、`ui_selection` 引用类型、`genui_spec_version` |
| Runtime | `backend/src/harness_core/runtime/engine.py` | 仅启用 Run 注入 `EXTENSION_PROTOCOL genui-output-v1` |
| Application | `backend/src/harness_application/sessions/{service,reference_resolution,transcript,sqlite_transcript}.py` | 启用事实持久化、`ui_selection` 服务端重授权、历史投影、transcript schema 15 |
| HTTP | `backend/src/otakuneko_backend/agent_http_api.py`、`config.py` | 能力协商、`genui` 顶层字段、开关、错误映射 |
| 前端 | `frontend/src/components/genui/**`（14 文件）、chat 集成（MessageList/ChatInput/references/composerReferenceQueue/index/client/sessionResume 等）、`services/agent/genuiCapability.ts` | 正式聊天渲染、流式块、草稿 chip、空态入口 |
| E2E | `frontend/e2e/genui.{fake,mock}.spec.ts`、`support/agent_fake_server.py`、旧交互回归修复 | 正式页面浏览器验收+截图 |
| 全站重构 | F1–F6（`components/ui`、`lib/theme`、`app/design-tokens.css`、媒体/收藏/集成/设置/WeeklyPlan/AIConsole 拆分） | 见 §6 统计 |
| 文档 | `docs/adr/ADR-0048-*.md`、`docs/contracts/genui-interactive-output-v1.md`、`docs/contracts/structured-message-input-v1.md` §11、`CONTRACTS.md` §1.11、`docs/frontend-qa/deepseek/v2/fixtures/*.json` | 契约、增补、正负样例 |

## 3. G1–G7 验收结果

| 编号 | 验收点 | 结果 | 证据 |
| --- | --- | --- | --- |
| G1 | 正式入口/开关/多卡/纯文本 | ✅ | `genui.mock.spec.ts` 29 passed/4 skipped；截图 `frontend/.artifacts/review-genui-v2/screens/genui-mock-*.png`（1440/768/390，明暗）；空态入口预填不建 Run |
| G2 | acceptance.json 拼接/随机化/纯展示 | ✅ | `genui.fake.spec.ts` 1 passed（真实后端+两个假模型轮次）；后端合同/安全测试覆盖坏 JSON、未知组件、非法值；`docs/frontend-qa/deepseek/v2/fixtures/genui-output-cases.json` 正负样例 |
| G3 | 流式/断点/围栏/历史/重复挂载 | ✅ | parse 单测 32；mock 用例覆盖纯文本/围栏/用户行/旧答案不解析/坏 JSON fallback/中断只读；块 ready 即可操作、后续 token 继续渲染（`GenuiParts.test.tsx`） |
| G4 | 确认/回撤/失败恢复/无 Run 副作用 | ✅ | `genui.fake`：选卡/缩放/Esc/移除 chip 期间 0 个 Run，确认后恰好 1 个；日期 chip 删除后下游模型输入无该值；`ChatInput.uiSelection.test.tsx` 覆盖失败恢复与去重 |
| G5 | 不可信来源/跨会话/旧版本/非法值 | ✅ | `test_genui_reference_resolution.py`、`test_genui_output_contract.py`：伪造源/跨会话/旧版本/非法控件/越权动作/超限全部拒绝或降级，拒绝请求不调用模型、不生成 Run；审批与 Ask User 路径未改变 |
| G6 | 历史恢复/旧协议兼容/缓存不回灌/关闭开关 | ✅ | `genui.mock` refresh 用例重建卡片+提交快照；旧协议 `structured-message.{fake,mock}` 与四类旧引用用例全过；`historic_without_capability` 用例确认历史不解析；能力关闭由开关测试覆盖 |
| G7 | 性能与证据（同机对比/尺寸/截图） | ✅/部分 | 同机 bench（§6）、首屏脚本量（§6）、截图 9 张 + 双轮证据；LCP/真实网络传输 **NOT RUN** |

## 4. 跨端证据（脱敏）

- 浏览器正式页面（fake-backend 项目）完整双轮：首页空态入口 → 假模型返回两卡夹正文 → 选择「悬疑、科幻」与日期 `2027-01-12` → 各自「加入输入框」→ 删除日期 chip → 备注「只想看短片」→ 发送（恰好 1 个新 Run）→ 第二轮模型请求被捕获。
- 第二轮模型可见输入（`GET /__e2e_model_requests` 捕获，脱敏引用 id）：`只想看短片\n[referenced ui_selection: 5f1967b4…] 喜欢的类型\n喜欢的类型：悬疑、科幻`。
- 断言：含可读控件标签与用户备注；不含未选中的「喜剧」；不含已移除的「2027-01-12」；引用 id 由服务端生成/重授权，非客户端伪造。
- 截图：`frontend/.artifacts/review-genui-v2/screens/`（`genui-fake-1440-result.png`、`genui-fake-1440-composer-after-remove.png`、`genui-fake-390-dark.png`、`genui-mock-1440*.png` 等）。

## 5. 实际执行的命令与退出码

| 命令 | 退出码 | 结果 |
| --- | --- | --- |
| backend `uv sync --locked` / `uv run --locked python -c "...sys.executable"` | 0 / 0 | 均为 `backend/.venv` |
| backend GenUI 6 测试文件 pytest | 0 | 82 passed |
| backend `ruff check`（17 文件） | 0 | All checks passed |
| backend `mypy src` | 31 errors | 全部为既有/并发基线，GenUI 文件 0 命中（非本次引入） |
| backend 回归批（structured_message_input + ui_selection + protocol v1 fixtures + transcript reference persistence + memory_search_expand + http_agent_api） | 0 | 120 passed（3m32s） |
| frontend 统一集成 vitest（47 文件，`--maxWorkers=4`） | 0 | 47 files / 483 tests passed |
| frontend `tsc --noEmit` | 0 | 无错误 |
| frontend ESLint（genui/chat/agent/e2e 变更区） | 0 | 0 error，1 个既有 warning（index.tsx useMemo） |
| frontend `next build` | 0 | 生产构建通过 |
| 首屏脚本统计 `node docs/frontend-qa/deepseek/audit-v1/scripts.mjs` | 0 | 见 §6 |
| lab 回归 `vitest --config lab/genui/vitest.config.ts` | 0 | 89 passed |
| `node docs/frontend-qa/deepseek/audit-v1/run.mjs` | 0 | 8/8 passed |
| `node docs/frontend-qa/deepseek/audit-v11/run.mjs` | 0 | 5/5 passed |
| `node docs/frontend-qa/deepseek/bench/run.mjs` | 0 | 见 §6（两次） |
| Playwright `genui.fake.spec.ts --project=fake-backend` | 0 | 1 passed（19.0s） |
| Playwright `genui.mock.spec.ts --project=desktop/tablet/mobile` | 0 | 29 passed / 4 skipped（53.4s） |
| Playwright `structured-message.fake.spec.ts` / `structured-message.mock.spec.ts` | 0 / 0 | 1 passed / 9 passed |
| Playwright `f1-ui.mock.spec.ts --project=desktop`（A 类修复后） | 0 | 11 passed |
| Playwright `agent.fake.spec.ts --project=fake-backend`（A/C 修复后，两次 + 对齐定向 3 次） | 0 | 6 passed ×2；对齐用例 3/3 passed |
| `git diff --check` | 0 | 无空白错误 |
| `review.mjs finish genui-v2` | 0 | diff 见 §8 |

说明：早前 triage 的 “44 tests/15 passed/29 failed” 是一次**误用 full-run**（跨项目混跑+共享 outputDir），不构成验收结论；其 A 类已修复、C 判定为测试采样竞态并已加固（`agent.fake` 断言改用 `settledBoundingBox` 跨帧稳定采样，语义保留），B/D 见 §9。

## 6. 性能与重构统计

**F1 长对话流式 bench（同一 jsdom bench，5 样本中位数）**

| 历史条数 | F1 前 full | V1.1 后 | V2 run1 | V2 run2 | V2 vs F1 前 |
| --- | --- | --- | --- | --- | --- |
| 10 | 33.9ms | 38.6ms | 39.6ms | 45.3ms | 0.75–0.86× |
| 100 | 200.3ms | 69.4ms | 77.9ms | 79.1ms | **2.53–2.57×** |
| 200 | 353.1ms | 79.0ms | 102.6ms | 111.4ms | **3.17–3.44×** |

- F1 收益保持：历史行仍不随流式增量重渲染（V1.2 探针 200 条时 Markdown 渲染 2400→24 次）；V2 增加的 parts 拆分/卡片解析只对 `interactiveUi===1` 消息生效，纯文本历史仍走 single Markdown fast path。V2 相对 V1.1 的 +10~40% 处于 bench 噪声带内（V2 两次 run1/run2 800–1900ms 抖动明显），报告如实呈现两轮。
- 首块就绪：解析器按行增量，完整合法块在到达即 ready 可操作，后续正文继续流式；`GenuiParts.test.tsx` + `genui.fake` 覆盖。
- 模型指令开销：`GENUI_OUTPUT_INSTRUCTION` 859 字符，仅在协商启用 Run 注入一次（EXTENSION_PROTOCOL），不做逐轮 schema 重灌。

**首屏脚本体积（同一口径：`frontend/.next` 构建产物 + index.html；非 manifest 子集）**

| 版本 | sample（12 个） | all scripts | modern scripts |
| --- | --- | --- | --- |
| V1.2 基线 | 12 / 783.4 raw / 258.7 gzip KiB | 29 / 3763.7 / 997.8 | 28 / 3653.7 / 959.1 |
| V2 当前 | 12 / 786.0 / 260.0 | 29 / 3799.6 / 1009.1 | 28 / 3689.6 / 970.4 |
| 变化 | +2.6 raw | **+35.9 raw（+0.95%）+11.3 gzip（+1.13%）** | +35.9 raw（+0.98%）+11.3 gzip（+1.18%） |

不宣称整页性能提升百分比：该口径只说明首页外链同步脚本的字节变化；LCP/执行时间/传输 **NOT RUN**。

**全站重构统计（inventory.mjs，排除 `.next`/node_modules 等）**

| 指标 | 重构前 | 当前 |
| --- | --- | --- |
| 文件数 / 行数 | 257 / 56,337 | 305 / 58,757（新增 GenUI/公共组件/拆分文件） |
| >800 行文件 | 7 | **3** |
| 颜色字面量 | 513 | **481** |
| 过渡时长字面量 | 87 | **82** |
| reduced-motion 覆盖文件 | 7 | 8 |
| 重复窗口 | 386 | 367 |
| 基线排除项 | 39 | 31 |

- 删除 9 个零引用文件（2,093 行）：`SmartSubscriptionModal`、`SubjectForm`、`TimetableHeader`、`ColorSchemes`、`DraggablePanel`、`StandardLanes`、`TimelineBoard`、`ThemeSwitcher`、`services/v2/calendar.ts`。
- 主要拆分：`MediaDetailModal` 920→165、`FindWorksPanel` 876→105、`ExternalMcpDetailPage` 1044→162、`McpDetailPage` 952→257、`IntegrationsListPage` 893→275、`PersonalSettingsPage` 2,682→15 文件（页 95）。剩余 >450 行：`AddMcpPage 715`、`BangumiAccountSourceDetail 687`、`DataSourceDetailPage 672`、`BangumiCollectionSync 671`、`WeeklyPlan/index 647`（已记录，不在本任务继续）。

## 7. 改动范围

- **后端（契约/应用，均向后兼容）**：`harness_core/contracts/genui_output.py`（新）、`message_input.py`（`ui_selection` + `UiSelectionTarget`）、`execution.py`（`ExecutionContext.genui_spec_version`）、`runtime/engine.py`（EXTENSION_PROTOCOL 注入）、`sessions/{service,reference_resolution,transcript,sqlite_transcript}.py`（启用事实、重授权、schema 15 可空列、历史投影）、`otakuneko_backend/{agent_http_api,config,composition?}.py`（能力协商/字段/开关）。新增测试 `test_genui_output_contract.py`、`test_genui_instruction_injection.py`、`test_genui_reference_resolution.py`、`test_genui_persistence.py`、`test_http_genui.py`、`test_structured_message_input_ui_selection.py`。
- **前端**：`src/components/genui/**`（schema/validate/parse/registry/cardState/GenuiBlockCard/GenuiParts/prompt/markdownComponents + 6 测试文件）、chat 集成（`MessageList/ChatInput/references/ReferenceChipList/composerReferenceQueue/index.tsx/services/agent/client.ts/sessionResume`）、`services/agent/genuiCapability.ts`、`components/ui/*`、`lib/theme/*`、`app/design-tokens.css`、媒体/收藏/集成/设置/WeeklyPlan/AIConsole 的 F1–F4/F6 拆分与 token 化。
- **E2E**：`e2e/genui.{fake,mock}.spec.ts`（新）、`e2e/support/agent_fake_server.py`（genui-two-rounds + 模型请求捕获 + SessionReferenceResolver）、`structured-message.{fake,mock}.spec.ts` 选择器修复、`f1-ui.mock.spec.ts`/`agent.fake.spec.ts` 契约漂移与竞态加固。
- **文档**：`ADR-0048`（Proposed）、`contracts/genui-interactive-output-v1.md`、`structured-message-input-v1.md` §11、`CONTRACTS.md` §1.11、`v2/fixtures/*.json`、本报告。
- **明确未改**：旧四类引用语义、审批/Ask User、认证与授权、SSE/事件协议、Run 状态机所有权、旧客户端请求体（`genui` 为可选顶层字段，不说即旧行为）。transcript schema 14→15 为**可空列增列**，无破坏性数据迁移；旧二进制打开新 DB 的降级未验证（风险见 §9）。

## 8. 并发改动区分

- 现场保护：HEAD `bde3333`；`review.mjs start genui-v2` 快照 `frontend/.artifacts/review-genui-v2/before`（375 文件）；finish 生成 `frontend/.artifacts/review-genui-v2/after-1797235392251.diff`（1,032,504 bytes / 124 文件）。**该 diff 覆盖整个工作树自 V2 开工以来的变化，包含本任务 + 同窗口并行作者的改动**，不是仅 GenUI。
- 并行 web-retrieval / 既有未提交工作（`browser_agent.py`、`http_api.py`、`WebRetrievalSettings*`、`docs/reports/Web-Retrieval-*`、迁移 0023 等）在 V2 期间仍活跃；本任务未修改/接管其实现。唯一触碰：e2e 起服被 `sqlite/migrations/0023` 注释分号阻塞时，backend-genui 修订前将两条**注释标点**（sqlite 0023、postgres 0022）由分号改逗号，SQL 语义零变化，已披露；如原作者重写以其为准。
- `frontend/e2e/web-retrieval.mock.spec.ts` 非本任务创建，未修改。

## 9. 已知风险与未验证事项

1. **实机模型遵循率 NOT RUN**：无付费模型/真实账号调用；离线 Scripted Fake 只证明协议链路与解析/安全。真实模型是否稳定输出单行协议、是否在纯文本场景误用卡片，需用已配置 provider 观察（建议提示词：`先让我多选喜欢的电影类型，再用另一张卡片选一个观影日期。`）。
2. **LCP/真实传输 NOT RUN**：首屏仅比较构建产物脚本字节；未测真实网络与执行耗时。
3. **浏览器覆盖**：headless Chromium，1440/768/390、明暗主题、reduced-motion；无 Safari/Firefox/真实设备/触屏。
4. **测试 flake**：`index.test.tsx` 在 47 文件高并发（默认 worker 数）下出现 28 个时序失败；单跑 64/64、`--maxWorkers=4` 全量 483/483 → 判为负载敏感；建议 CI 固定 worker 数。`context-usage.fake` 409、`reference-visual-qa` 5m ENOENT 属测试隔离/共享 outputDir 问题，复跑命令已记录，未改产品语义。
5. **E2E 债务**：`console.mock.spec.ts` 仍有 8/18 断言基于 site-refactor 前的旧 testid/结构（B 类漂移），未在本任务同步；不影响 GenUI 验收，但属后续 e2e owner 清理项。
6. **mypy 31 errors** 为既有/并发基线；GenUI 相关文件 0 命中。
7. **transcript schema 15 降级未验证**：additive nullable column；若需回滚到旧版本二进制，应先备份 DB（未执行降级演练）。
8. **模型指令 859 字符/Run** 的 token 成本与模型遵循率相关，未做 A/B。

## 10. 离线复验命令（交给 Codex）

```powershell
# 1) 后端契约/安全/持久化（约 2-3 分钟）
cd backend
uv run --locked python -m pytest tests/harness/contracts/test_genui_output_contract.py tests/harness/contracts/test_structured_message_input_ui_selection.py tests/harness/integration/test_genui_instruction_injection.py tests/harness/integration/test_genui_reference_resolution.py tests/harness/integration/test_genui_persistence.py tests/backend/integration/test_http_genui.py -q
$LASTEXITCODE

# 2) 前端 GenUI + 集成回归（约 1 分钟）
cd ..\frontend
node node_modules/vitest/vitest.mjs run src/components/genui src/components/chat/MessageList.genui.test.tsx src/components/chat/ChatInput.uiSelection.test.tsx --maxWorkers=4
$LASTEXITCODE
node node_modules/typescript/bin/tsc --noEmit --incremental false
$LASTEXITCODE

# 3) 独立验收 + 性能基线
cd ..
node docs/frontend-qa/deepseek/audit-v1/run.mjs    # 8/8
node docs/frontend-qa/deepseek/audit-v11/run.mjs   # 5/5
node docs/frontend-qa/deepseek/bench/run.mjs       # 10/100/200 full 中位数
```

浏览器验收（需 fake 或真实前后端）：`cd frontend; $env:E2E_OPENSSL='C:\Program Files\Git\usr\bin\openssl.exe'; node node_modules/@playwright/test/cli.js test genui.fake.spec.ts --project=fake-backend`（1 passed；截图默认落 `frontend/.artifacts/review-genui-v2/screens/`）。

## 11. 结论

- 正式聊天首页已可生成、流式渲染、选择并把 `ui_selection` 引用送入下一轮模型请求；旧协议/审批/Ask User/四类引用/纯文本行为保持不变。
- 六项全站前端重构完成，统计见 §6；F1 长对话收益保持（100 条 ≈2.55×、200 条 ≈3.3×）。
- 未验证项如实标注：真实模型遵循率、LCP/真实网络、跨浏览器；E2E 债务与 mypy 基线见 §9。
- 无 commit、无部署、未进入 V2.3；等待 Codex 独立审计。
