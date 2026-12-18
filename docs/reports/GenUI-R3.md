# GenUI R3 交付报告

> 任务书：`docs/frontend-qa/deepseek/RUN-V2.md`（2026-12-14 更新，覆盖原 V2.0–V2.2 范围）。
> 日期：2026-12-14 19:55（Asia/Shanghai）。状态：**DONE**（唯一 NOT RUN 项：真实模型遵循率/实机画面，见 §7）。
> 工作区：HEAD `bde3333`，**未提交**；`git status` 353 行（M 137 / D 9 / ?? 207），全部为用户既有改动、并行开发改动与本轮交付的混合。
> 审计快照：reviewId `rich-r3`；before 437 文件；after `frontend/.artifacts/review-rich-r3/after-1797248957778`（477 文件）；diff `after-1797248957778.diff`（349,461 B）。
> 配套文档：架构审计 `docs/frontend-qa/deepseek/r3/AUDIT.md`；文件级变更清单 `docs/frontend-qa/deepseek/r3/CHANGED-FILES.md`。
> 保护：并行开发（web-retrieval 等）的改动全部保留，未 checkout/reset/stash/覆盖；敏感数据未写入任何产物。

## 1. 如何直接打开和体验正式功能

正式功能就在普通聊天页，**无独立实验页、无 4310、无 JSON/斜杠命令、无开关命令**。

```powershell
# 推荐：仓库根目录，一键启动（后端 18000 + 媒体/Bangumi/TMDB MCP + 前端 3000）
start_all.bat local

# 或手动（当前机器后端 18000、前端 3000 已由 start_all 启动并验证，可直接访问）
start_all.bat check
```

打开 **https://localhost:3000**（本机自签名证书，浏览器首次需继续访问）。

- **模型**：右下角模型选择器 → 设置里填自己的 OpenAI-compatible endpoint + API key（凭据只保存在浏览器 localStorage，服务端不保存；仓库里没有可用 Key，这也是真实模型验收 NOT RUN 的原因）。选好后新建对话。
- **入口**：对话页空态点“**用交互卡片回答**”，或输入框“+”菜单 →“用交互卡片回答”。这只是快捷提示词，不改变任何发送语义；**任何普通自然语言请求都会按模型判断自动决定是否出卡片**。
- **可以直接试的句子**（无需特殊参数）：
  1. `先让我多选喜欢的电影类型，再用另一张卡片选一个观影日期。`
  2. `推荐 3 部近年的悬疑电影，把海报、评分和一句话推荐做成卡片。`
  3. `给我看看这几部电影的数据对比。`
- **显示设置**：侧栏底部 设置 → **GenUI 显示**（`/console/settings/genui`）：启用富内容、显示模式（自动/富内容/纯文本）、密度、图片、动效。
- **关闭/降级**：设置页关闭“启用富内容”即纯文本渲染历史与新回复；服务端可设 `OTAKUNEKO_GENUI_ENABLED=false` 整体关闭（默认开启，指令不注入、JSON 不解析、历史按可读文本降级）。
- **截图证据**：`frontend/.artifacts/review-rich-r3/screens/`（26 张 PNG 含 2 张 blocked 证据 + 1 个证据文本，见 §6）。

## 2. 交付范围与状态

### 2.1 R3-01…R3-10

| 编号 | 内容 | 状态 | 主要证据 |
| --- | --- | --- | --- |
| R3-01 | 富内容节点体系：容器 Stack/Row/Grid/Divider + 叶子 Heading/Text/Image/MediaCard/MediaCollection/MediaDetail/PersonProfile/KnowledgeCard/ComparisonTable/DataTable/Timeline/Stats/Chart/ProcessSteps + v1 交互原语 | DONE | `frontend/src/components/rich/`（17 组件 + registry/layout/validate/parse）；`docs/contracts/rich-content-v2.md` §3 |
| R3-02 | 输出协议 v2：`:::otaku-ui-v2 ` + 单行 JSON `{specVersion:2,root}`；48KiB/块、6 块/回答上限；版本协商 `spec_versions:[1,2]` | DONE | ADR-0049、契约 §2–§3；后端 `rich_output.py`；前端 `rich/parse.ts` |
| R3-03 | 媒体/知识全量：媒卡片含海报/评分/年份/概览/推荐理由/演职员/来源；数据由模型调用真实工具获得，前端无逐卡联网请求 | DONE | `MediaCard.tsx`/`MediaCollectionBlock.tsx`/`MediaDetailPanel.tsx`；E2E `rich.*.spec.ts` |
| R3-04 | 18 项链路清单：流式/正文交错、单块降级、设置、纯度、自适应、历史、键盘、规范 URL、不自动发送、不为展示建 tool、隔离、样例 | DONE | 前后端解析/校验/投影测试；E2E 1440/390/768 明暗+reduced motion |
| R3-05 | Settings 页展示设置 | DONE | `/console/settings/genui`；`GenuiSettings.tsx` + 5 用例 |
| R3-06 | 流程/步骤/时间线 | DONE | `TimelineBlock.tsx`、`ProcessStepsBlock.tsx` |
| R3-07 | 自动决策中心：服务端注入指令，无前端关键词路由、无额外模型调用、默认可纯文本 | DONE | 指令 2541 字符（`rich_output.py`）；`runtime/engine.py` EXTENSION_PROTOCOL 注入；E2E 无提示词触发用例 |
| R3-08 | 自动布局：卡片流/表格/横向/纵向四模式，按视口与内容选择 | DONE | `rich/layout.ts`、`layoutForWidth`；E2E 三视口 |
| R3-09 | 历史/滚动：协议行不破坏历史投影；卡片高度变化不强迫滚底；Memo 历史行保持 | DONE | 后端历史投影摘要 + 前端复用 followScroll/ResizeObserver；`MessageList.rich.test.tsx` |
| R3-10 | 文本/浏览器 E2E、截图、性能 | DONE（离线链路 + 浏览器截图） | 见 §5、§6 |

### 2.2 全站前端工程化六项（F1–F6）

| 项 | 交付 | 关键文件/证据 |
| --- | --- | --- |
| F1 公共组件 | 5 个公共展示组件文件上移 `components/ui/`（EmptyState/FormField/MetaList/ServerIcon/StatusTag），4 个设置页复用；`SettingsShell` 增“密集长设置页无横向滚动”用例 | `frontend/src/components/ui/`、`SettingsShell.test.tsx` |
| F2 去重 | 媒体/任务工件名称快照收敛，4 处消费方复用，避免同名任务/媒体重复闪现与重排 | `frontend/src/services/agent/client.ts`、`features/WeeklyPlan/*` |
| F3 视觉 token | 颜色/时长字面量向 `lib/theme/` 收敛；重构阶段颜色字面量净减，最终相对基线 +17（R3 新增 rich 样式抵消，见 §10 风险） | `frontend/src/lib/theme/`、设置页/媒体样式 |
| F4 页面拆分 | `PersonalSettingsPage` 2682→15 文件；`MediaDetailModal` 920→166 并拆出 7 文件；`FindWorksPanel` 876→105；`ExternalMcpDetailPage` 976→162 | `features/Personal/*`、`components/media/*`、`features/Mcp/*` |
| F5 注册表 | v1 九原语单点注册 + TS↔后端一致性测试（6 用例） | `components/genui/registry.tsx`、`registry.consistency.test.ts` |
| F6 动效 | 发送图标/引用 chip/活动面板/媒体 hover 收敛到 120–160ms、180–240ms 两档，reduced-motion 全部关闭移动 | `Composer.module.css`、`ActivityTimeline.*`、`rich/styles/*.css` |

重构统计（`v3/inventory.mjs` 前后对比，含基线 257 文件 / 56,337 行）：

| 指标 | Δ（最终 vs 基线） |
| --- | --- |
| 文件数 | +80（含 R3 新增组件与页面拆分） |
| 行数 | +9,690 |
| >800 行 TSX/JSX 文件 | −5（Personal/MediaDetail/FindWorks/ExternalMcp 拆分） |
| 颜色字面量 | +17（F3 原净减被 R3 新样式抵消，登记为后续 token 收敛项） |
| 时长字面量 | +7 |
| reducedMotion 保护文件 | +5 |
| 重复窗口实现 | −17 |
| 排除 BaseCheck 的重复 | −6 |
| 删除死文件 | 9 个 / 2,093 行（前序阶段已记录） |

## 3. 架构与契约

- **契约**：`docs/contracts/rich-content-v2.md`（15,795 B，wire/解析/校验/历史/安全/限制/一致性与回退）；**ADR**：`docs/adr/ADR-0049-rich-content-output-v2.md`（8,857 B，Proposed，未宣称 Approved）。
- **协议**：回答正文中独占一行的 `:::otaku-ui-v2 `（末尾 ASCII 空格）+ 单行紧凑 JSON；只解析已启用 Run 的 assistant 公开正文；Markdown 代码块/引用/用户文本/历史旧回答一律不触发；坏行只降级为可读提示，不吞相邻正文。
- **后端分层**：Core `backend/src/harness_core/contracts/rich_output.py`（纯解析/校验/指令/历史投影/引用解析，无 Web/UI 依赖）→ Application `harness_application/sessions/service.py`（按 Run 能力事实、历史投影、引用鉴权）→ HTTP `otakuneko_backend/agent_http_api.py`（顶层可选 `genui:{"spec_version":1|2}`，未知字段 400；能力协商 `spec_versions:[1,2]`；transcript DTO `genui.spec_version`）→ Runtime `runtime/engine.py`（EXTENSION_PROTOCOL 指令注入，仅启用 Run）→ 数据库 transcript 记录 `interactive_ui_version`（≤2，随正文提交，刷新可恢复）。
- **前端分层**：`components/rich/`（纯类型/解析/校验/注册/布局/17 组件）与 `components/genui/`（v1 兼容）分离；MessageList 仅当 `interactiveUi ≥ 2` 进入富内容解析，其余保持原 Markdown 路径；卡片内不写 Markdown、不自带滚动监听、不回写消息正文。
- **安全边界**：无 eval/innerHTML/on* 属性/任意 URL；图片仅 https 且白名单主机；按钮唯一动作仍为“加入输入框”草稿；不授权、不审批、不自动发送、不新增模型调用；v1 `ui_selection` 引用协议不变，本版不新增引用类型。
- **兼容**：旧客户端不带 genui 字段 → 行为与响应字节不变；旧历史无 `interactive_ui_version` → 纯文本；关闭开关 → 指令不注入、协议行不解析。无数据库 schema 迁移（沿用既有 run_options/transcript 字段）。

## 4. 性能前后对比

### 4.1 F1 长对话渲染（同一会话 A/B，官方 bench，5 样本中位数）

| 历史条数 | 改前 full | 改后 full（本轮最终） | 倍率 |
| --- | --- | --- | --- |
| 10 | 33.9 ms | 50.6 ms | —（24 次增量，差异在噪声/短会话语义不变） |
| 100 | 200.3 ms | 69.8 ms | **≈2.87×** |
| 200 | 353.1 ms | 90.5 ms | **≈3.90×** |

同轮 isolated 37.6/37.2/36.7 ms、batch4 10.9/22.3/29.4 ms；`BENCH_EXIT=0`。短会话未发现可重复退化（复跑区间 34–57 ms）。

### 4.2 首屏同步脚本（`v3/scripts.mjs`，同一构建口径）

| 口径 | V1.1 修复前 | R3 本轮 | 变化 |
| --- | --- | --- | --- |
| 页面外链 sample 子集 | 12 chunk / 786.4 KiB raw / 259.9 KiB gzip | 12 / 786.4 / 259.9 | 持平 |
| 全部脚本（去 purposes） | 29 / 3,871.1 / 1,029.4 | 29 / 3,871.1 / 1,029.4 | 持平 |
| modern 脚本 | 28 / 3,761.1 / 990.7 | 28 / 3,761.1 / 990.7 | 持平 |

结论：R3 的富内容代码按需加载（`rich/` chunk 仅在消息出现富内容时拉取），**未增加首屏同步脚本**；所有数字保持“脚本字节”口径，不宣称整页性能/LCP 提升（LCP 无浏览器测量，NOT RUN）。

### 4.3 额外开销

- 指令仅在启用 Run 注入：v2 指令 2541 字符/次（v1 为 859）；普通纯文本回答与未启用客户端零开销。
- 解析仅在消息 `interactiveUi ≥ 2` 时进行；卡片高度变化纳入现有 ResizeObserver/followScroll，未新增滚动监听。
- 未新增模型调用、工具执行或网络请求。

## 5. 实际验证证据（命令 + 退出码）

| 检查 | 命令（工作目录） | 结果 |
| --- | --- | --- |
| 后端富内容/GenUI 相关 | `uv run --locked python -m pytest tests/harness/contracts/test_rich_output_contract.py test_rich_output_integration.py test_http_genui.py ... -q --basetemp .artifacts/tmp/verify-r3 -p no:cacheprovider`（backend） | **115 passed EXIT 0**（含 v1/v2、HTTP、指令、引用、transcript 投影、引擎注入） |
| 后端新增套件 | 同上 9 个模块 | rich contract 42 + integration 5 + http genui 等全绿 |
| 前端全量单元测试 | `node node_modules/vitest/vitest.mjs run`（frontend） | **34 files / 416 passed EXIT 0** |
| 前端类型检查 | `node node_modules/typescript/bin/tsc --noEmit --incremental false` | **EXIT 0** |
| 前端 ESLint（本轮改动路径） | `node node_modules/eslint/bin/eslint.js <本轮路径>` | **0 error**（1 条既有 warning：`index.tsx:855` web-retrieval 并行代码，非本轮） |
| 生产构建 | `next build`（frontend） | **EXIT 0**，26 页静态生成；`/console/settings/genui` 存在 |
| audit-v1 独立探针 | `node docs/frontend-qa/deepseek/audit-v1/run.mjs` | **8/8 pass EXIT 0** |
| audit-v11 独立探针 | `node docs/frontend-qa/deepseek/audit-v11/run.mjs` | **5/5 pass EXIT 0** |
| audit-v2 独立探针 | `node docs/frontend-qa/deepseek/audit-v2/run.mjs` | **4/4 pass EXIT 0**（本轮修复空选择撤销、候选行回退、高亮归一、空值引用） |
| F1 性能基准 | `node docs/frontend-qa/deepseek/bench/run.mjs` | EXIT 0（见 §4.1） |
| 首屏脚本统计 | `node docs/frontend-qa/deepseek/v3/scripts.mjs --dir frontend/.next` | EXIT 0（见 §4.2） |
| 浏览器 E2E（离线双） | `node node_modules/@playwright/test/cli.js test <spec> --project=<...>`（frontend，`E2E_OPENSSL=C:\Program Files\Git\usr\bin\openssl.exe`） | rich.fake 3 passed/24.7s；genui.fake 1/17.5s；structured-message.fake 1/14.5s；rich.mock 27/48.8s；genui.mock 10+1 skip/22.4s；structured-message.mock 3/12.7s；`PLAYWRIGHT_TEST=1 next build` EXIT 0 |
| 审计快照 | `node docs/frontend-qa/deepseek/bench/review.mjs finish rich-r3` | after-1797248957778，477 文件，diff 349,461 B |
| 工作区 | `git status --porcelain` | 353 行（M137/D9/??207）；**未 commit** |

说明：JSON→HTML 类统计与构建均使用本机已安装的 Node v24.12.0 / Next 16.1.6 / Vitest 4.1.10；Python 仅用 `backend/` 的 uv 环境（`uv sync --locked` 已通过，`sys.executable` 位于 `backend/.venv`）。

## 6. 浏览器验收与截图

E2E 使用 Playwright Chromium（fake=离线 HTTP 双，mock=network mock），**不校验真实模型输出**。截图目录 `frontend/.artifacts/review-rich-r3/screens/`（26 张 PNG + 1 个证据文本）：

- 成功链路（24 张 PNG）：`rich-fake-fake-backend-rich-{order-light, history-light, 390-dark, image-failure, disabled}.png`（1440×900 / 390×844）；`rich-mock-{desktop,tablet,mobile}-rich-{order-light, order-1440-dark, order-390-light, history-light, image-failure-390-dark, interactive-light}.png`。
- 覆盖：说明文字与卡片顺序、首轮卡片在后续正文前立即可操作、刷新历史恢复、关闭富内容纯文本降级、`image.tmdb.org` 被中间环境阻断时的占位降级、1440/390/768、明/暗、reduced-motion、无横向溢出。
- `rich-blocked-1440-light.png`（1440×900）、`rich-blocked-390-light.png`（390×844）与 `evidence.txt` 是早期失败态（RAW 文本/未渲染）的真实证据，按审计要求保留。
- 已知环境现象：本机 `image.tmdb.org` TLS 被 reset，媒体卡海报显示占位（非代码缺陷）；真实环境网络正常时显示真实海报。

## 7. 真实模型验收（NOT RUN）

- 计划与矩阵：`docs/frontend-qa/deepseek/v3/REAL-MODEL-MATRIX.md`（10 场景、记录字段、判定规则、两种执行方式）。
- **未执行原因**：仓库与环境中没有可用的模型凭据（`HARNESS_MODEL_*` 为空，服务端不保存 Key；凭据由用户在浏览器设置里提供），不得调用收费模型/真实用户数据。
- **用户自检（3 行）**：
  1. 新对话发 `先让我多选喜欢的电影类型，再用另一张卡片选一个观影日期。` → 应出现选择卡片且后续正文继续。
  2. 选中并“加入输入框”后发送 → 下一轮模型输入应含选择值（可在 UI 中看到引用/回答延续），删除的值不应出现。
  3. 关闭富内容或请求纯解释问题时 → 不再出卡片，历史卡片降级为可读文本，v1 交互卡片不受影响。
- 注：若真实模型坚持输出 Markdown 表格而不产出协议行，属于模型遵循率问题；前端会保持纯文本正常显示（本报告不宣称真实模型遵循率）。

## 8. 数据、兼容与回退

- 无后端 schema 变更、无 API 破坏；旧客户端不发送 `genui` 字段时行为不变。
- 启用事实：`run_options.genui_spec_version` 随 Run 持久化；transcript 记录 `interactive_ui_version`；历史投影把富内容行替换为确定性控件摘要（不重复灌整段 JSON）。
- 回退：① 设置页关闭“启用富内容”；② 环境变量 `OTAKUNEKO_GENUI_ENABLED=false`；③ 代码回退点：前端 `components/rich/`、`components/genui/` 改动、MessageList/index/ChatInput 的增量分支；后端 `contracts/rich_output.py` 与 HTTP/engine/service/transcript/reference_resolution 的增量；均为可独立删除的增量，不影响旧路径。

## 9. 并发改动与保护

- 工作树存在并行开发（网页检索前后端、故障上下文等）与用户已有改动；本轮未 checkout/reset/stash/覆盖，未修改并行模块。
- reviewId `rich-r3` 的 before/after 快照 + `after-1797248957778.diff`（349,461 B）可直接独立复核全部改动；`inventory.mjs` 前后口径同环境。
- 已知接触点（如实披露）：Read 了并行文件；未对并行代码做语义修改；E2E 新增文件与既有 web-retrieval E2E 文件相互独立。

## 10. 未验证事项与风险

1. **真实模型遵循率 NOT RUN**：卡片能否稳定出现取决于模型；当前环境无 Key、无浏览器真人会话。
2. **LCP/主线程/真实滚动 jitter NOT RUN**：仅有 jsdom 基准与脚本字节统计；§4.2 不宣称整页性能提升。
3. **真实后端 HTTP + 真实页面联合链路**：后端 115 tests 与前端 416 tests 分别通过，E2E 为离线双；真实后端直连 rich.fake 未跑（建议后续 1 条命令补测）。
4. 浏览器仅 Chromium；Firefox/WebKit 未跑。屏幕阅读器全量审计未做（键盘/Esc/focus 返回有测试与 E2E 覆盖）。
5. v2 规格下的交互原语（ChoiceGroup/DatePicker/Button）未单列 E2E（v1 交互语义已覆盖；v2 沿用同一动作与引用校验）。
6. 颜色/时长字面量相对基线 +17/+7：R3 新样式抵消了部分 F3 收益，已登记后续统一 token 化；不影响功能。
7. 指令增强带来 2541 字符/启用 Run 的上下文开销（有预算上限），未做真实模型质量回归。
8. Chart/Stats/Timeline 等占位数据型组件的真实数据质量依赖模型与工具返回；当前仅离线样例/E2E 覆盖。

## 11. 审计入口（Codex 可复跑）

```powershell
# 仓库根
start_all.bat check
node docs/frontend-qa/deepseek/bench/review.mjs finish rich-r3   # 已执行，重跑会生成新时间戳
# 独立验收
node docs/frontend-qa/deepseek/audit-v1/run.mjs
node docs/frontend-qa/deepseek/audit-v11/run.mjs
node docs/frontend-qa/deepseek/audit-v2/run.mjs
# 后端（backend）
uv run --locked python -m pytest tests/harness/contracts/test_rich_output_contract.py tests/harness/contracts/test_rich_output_integration.py tests/otakuneko_backend/test_http_genui.py -q --basetemp .artifacts/tmp/audit-r3 -p no:cacheprovider
# 前端（frontend）
node node_modules/vitest/vitest.mjs run
node node_modules/typescript/bin/tsc --noEmit --incremental false
next build
```

## 12. 后续建议

1. 用用户 Key 跑 `REAL-MODEL-MATRIX.md` 10 场景，记录真实遵循率与失败样本。
2. 补一条真实后端直连的 rich E2E（fake backend 指向 `18000` 真实服务，临时数据/合成身份）。
3. 补 Firefox/WebKit 与屏幕阅读器抽查；补 v2 交互原语独立 E2E。
4. 继续 F3 token 收敛（颜色/时长字面量）与设置页公共组件复用扩展。
5. 明确 L3 侧栏/画布是否进入下一阶段（当前仅对话内渲染，ADR/RUN-V2 范围外）。

## 13. 2026-12-14 A+B 遵循性增量修订

- 针对真实模型 `source_name` 缺省与 JSON 尾部多余 `}` 两类可恢复失败，已按用户选定 A+B 强化指令示例/输出约束并同步前后端确定性兜底；随后又针对当前会话中仍降级的 DataTable/PersonProfile/ChoiceGroup 三个复合块补了兼容归一化（详见补充报告 §5）。原 R3 的“真实模型遵循率 NOT RUN”结论保留。
- 修订、最终验证命令/结果与剩余边界见 [`GenUI-R3-AB-Followup.md`](GenUI-R3-AB-Followup.md)。
