# B4 前端批次 Review

- 仓库：`.`
- 分支：`refactor/unified-tool-registration`，HEAD=`6493055`
- 审查对象：全部未提交工作区改动（tracked `git diff`，未跟踪新文件直接读取，删除文件用 `git show HEAD:<path>` 核对）
- 审查方式：只读（read/grep/glob/git 只读命令）。未修改任何源码/测试/配置，未执行 git 写操作，未运行构建/测试。
- 验证背景（Lead 提供，本次未重复运行）：`cd frontend; pnpm test` → Test Files 1 failed | 34 passed (35)，Tests 1 failed | 304 passed (305)，唯一失败 `frontend/src/features/Settings/DataSettings.test.tsx:12`；`pnpm lint` PASS（exit 0，2 条 `<img>` warning：`IntegrationsListPage.tsx:88`、`McpDetailPage.tsx:48`）；`pnpm typecheck` PASS。
- 前端改动规模：44 files，+1885/−2073（含 8 个删除文件）；另有大量未跟踪新文件（`src/app/console/`、`features/{AIConsole,Integrations,Models,Personal,Personalization}/`、`services/v2/{datasets,mcp,personal,personal.fixtures,providers}.ts` 等）。

## 总体结论

1. **未发现 P0**：无登录/鉴权绕过，无 token 落入 JS/localStorage，无 XSS 注入点，无数据破坏路径。认证仍为同源 HttpOnly cookie + `/api/v2` 服务端会话（`services/v2/http.ts` 从不设置 `Authorization`、不读 storage token）。
2. **登录/退出主路径正确**：`LoginModal` 重写后的登录/初始化状态机、错误码映射、幂等键复用、关闭重置均正确；`User.handleLogout` 使用幂等键并在失败时回读身份。仅有一个“请求进行中关窗仍会登录”的一致性瑕疵（P2）。
3. **删除页面/组件没有留下断链**：8 个删除文件在 `frontend/src` 内零残留引用，路由、侧栏、移动导航、设置分类均已同步；但旧“角色工作室”提供的角色 CRUD/导入导出/温度 UI 完全消失且无替代（P2 功能退场）。
4. **chat 流式与活动时间线存在 1 个现实缺陷**：本批新增的“重新尝试”会以新 `client_request_id` 重发原问题，服务端会新增一条 user transcript entry，导致重试完成后会话出现重复 user 气泡、后续模型上下文重复提问（P1）。恢复会话的 delta 跳过逻辑可能短暂缺字（P2）。`activityTimeline` 的 compaction/rejected/merge/settle 逻辑本身自洽。
5. **新页面基本都接了真实后端 API**：Integrations（`mcpService`）、Personal 学习设置（`personal.ts`）、数据源（`providerService`/`datasetService`/`accountSyncService`）均为真实调用；`personal.fixtures.ts` 只被测试导入。但 `/console/personalization` 的风格配置完全不进入聊天请求（P1 未完成入口），Models 页仍是 localStorage+`useApiStore` 双轨（P2），WeeklyPlan 仍以 DEMO 数据为真实初始状态（P2）。
6. **测试面 1 个确定性失败**：`DataSettings.test.tsx:12` 属测试陈旧脆弱（P2，非实现歧义）；另有 Playwright 用例仍在操作已删除的“API 管理”UI（P1 测试阻塞）。

## P0（登录/鉴权/数据破坏/主路径崩溃/XSS）

无。

## P1（现实可触发缺陷）

### P1-1 重新尝试会重复提交 user turn，产生重复气泡与重复上下文

- 位置：`frontend/src/components/chat/index.tsx:1385`、`:1390-1399`、`:1401-1422`、`:678`
- 代码证据：
  - `:1385` `const clientRequestId = newId();`（重试总是生成新请求 id）
  - `:1390-1399` `agentClient.acceptRun(operation.sessionId, originalText, clientRequestId, ...)`（作为全新 Run 提交）
  - `:1401-1422` 注释 “Keep the original user turn and replace only the failed answer.”，本地只移除最后一条 assistant 并追加空 assistant，**没有新增本地 user 消息**
  - `:678` watchRun 结束时 `await loadTranscript(sessionId, identity);` 用服务端 transcript 覆盖 `messages`
- 触发路径：任一 Run 失败（如 `provider_network_failed`）→ 用户点击失败回答下方“重新尝试” → 新 Run 成功 → `loadTranscript` 覆盖。
- 影响：服务端 transcript 中 `[原 user, 重试 user, 新 assistant]`，界面在重试完成后出现两条相同的 user 气泡；刷新后仍重复；后续 Run 的模型上下文包含重复提问（相当于把同一问题问了两遍）。不破坏 Library 数据或鉴权。
- 依据：`backend/tests/backend/integration/test_http_agent_api.py:225` 断言 acceptRun 提交的 transcript user entry 带 `client_request_id == "browser-send-1"`；同文件 `:206-208` 证明同一 key 重放返回同一 run（即新 key 必新增 entry）。
- 建议：优先让后端提供 retry 语义（复用原 user entry 或 `retry_of` 标记）；若短期不能，前端在重试完成后按 `client_request_id`/文本前缀过滤 transcript 中的重复 user（需要后端字段），至少不要静默重复。

### P1-2 个性化风格配置不进入聊天请求，主入口暴露未完成功能

- 位置：`frontend/src/features/Personalization/compile.ts:1-8`、`:68-69`；`frontend/src/features/Personalization/StyleGallery.tsx:23`、`:54-55`；`frontend/src/app/console/page.tsx:5`
- 代码证据：
  - `compile.ts:3-8` 文件头注释：“只把本地风格配置编译为提示词指令文本，**不接入聊天请求、模型参数或任何 payload 组装逻辑**；调用方负责决定何时使用。”
  - `compile.ts:68-69` `getActiveStyleSnapshot()` 全仓 grep 仅被 `compile.test.ts` 使用，无生产调用方。
  - `StyleGallery.tsx` 内置 4 风格与自定义风格全部只写 localStorage（`saveStylePreferences`），无 API；页面标题“个性化与回复风格”、副标题“选择或创建你喜欢的 AI 交流方式”。
  - `src/app/console/page.tsx:5` `redirect("/console/personalization")`：/console 默认落地页就是该页。
- 触发路径：用户进入 AI 控制台（默认页）→ 选择“专业/直接”或自定义风格 → 回到聊天提问。
- 影响：回复风格完全不变；用户可配置但配置被静默忽略，属未完成功能作为主入口暴露。
- 建议：在 Run 契约中明确 style snapshot 的传递方式（system instruction / context，带来源与信任标签）并由 `acceptRun` 携带；若后端未就绪，UI 明确标注“尚未接入聊天”并弱化入口。

### P1-3 Playwright 仍操作已删除的“API 管理”UI，e2e 必失败

- 位置：`frontend/e2e/f1-ui.mock.spec.ts:475-496`（尤其 `:478-481`）
- 代码证据：`:478` `page.getByRole("button", { name: "尚未登录" }).click()`；`:479` `page.getByText("API管理", { exact: true }).click()`；`:480` `getByRole("dialog", { name: "API Key 管理" })`；`:481-495` 操作 DeepSeek 开关/Endpoint/API Key。
- 现状：`frontend/src/components/header/User.tsx:291` 未登录按钮点击后 `setIsLoginModalOpen(true)`（渲染 LoginModal，`:357-361`），菜单中已无“API管理”（全仓 grep `API管理|API Key 管理|ApiKeyModal` 零命中）；`components/Modal/ApiKeyModal.tsx`、`features/Settings/ApiSettings.tsx` 已删除；`SettingsCenter` 已无 `api` 分类。
- 触发路径：`pnpm exec playwright test frontend/e2e/f1-ui.mock.spec.ts`。
- 影响：点击“尚未登录”后出现登录弹窗，`:479` 找不到“API管理”文本 → 用例确定性失败，阻塞 CI。该 spec 本批有修改但此用例未同步（登录用例 `:498-529` 已更新）。
- 备注：该用例所在测试名与 `User.test.tsx` 已删除的 `ApiKeyModal` mock 相互印证——本批前端已整体移除“API 管理”入口，仅 e2e 漏改。
- 建议：删除该用例，或改写为 `/console/models` 的 provider 配置流程（mock `providerService`/localStorage），保留“切换 provider 不离开页面”的断言。

## P2（非阻塞建议）

### P2-1 DataSettings.test.tsx 断言陈旧（Lead 线索的判定）

- 位置：`frontend/src/features/Settings/DataSettings.test.tsx:12`（以及 `:11`）；实现 `frontend/src/features/Settings/DataSettings.tsx:418-423`、`:502-507`、`:508`
- 证据：页面初始渲染两个 antd `Alert`（均 `role="alert"`）：`:418-423` Bangumi 登录说明、`:502-507` Archive 离线来源说明，故 `getByRole("alert")` 抛 `getMultipleElementsFoundError`；`:508` 的 loading 提示实际是普通 `<div>`，并非 alert。测试文件本批未改（HEAD 版本），未 mock 任何 service，挂载后 effect 会真实调用 `accountSyncService.listBindings()` / `datasetService.listSources()`。
- 判定：**测试陈旧脆弱（P2），不是 P1**。理由：实现没有把 loading 渲染成 alert；危险操作仍有 `Modal.confirm`（`:451-458`）；合并/解除绑定未被 alert 混淆。`line 11` 的“唯一按钮”断言在 Archive 来源异步加载出“下载并安装/更新数据集”按钮后也会失效。
- 建议：改为 `getAllByRole("alert")` 或按文本精确断言，并 mock services；按钮断言改为按名称查询。

### P2-2 `/settings/personal` 已实现但无任何入口

- 位置：`frontend/src/app/settings/personal/page.tsx:1-5`；`frontend/src/features/Personal/PersonalSettingsPage.tsx`（656 行，真实后端 `personal.ts` 契约）
- 证据：全仓 grep `/settings/personal|PersonalSettingsPage` 只命中路由文件、测试与 service 注释；`SettingsCenter` 分类只剩 memory/appearance/data（`SettingsCenter.tsx:25`、`:90-94`），无“个人学习”入口。
- 影响：用户只能手输 URL 才能使用在线学习/分析任务设置；已实现功能不可达。
- 建议：在设置中心或 `/console` 增加入口。

### P2-3 Models 管理仍是 localStorage 双轨，未接后端 `/catalog/providers`

- 位置：`frontend/src/features/Models/ModelManagementPage.tsx:13`、`:104`；`frontend/src/features/Models/ProviderSettingsPage.tsx:477`（另 `:92` 注释）
- 证据：`ModelManagementPage.tsx:104` `const config = useApiStore((state) => state.config);`，全部 provider 目录来自本地常量；`ProviderSettingsPage.tsx:477` 文案“修改会自动保存在本地。”；`providerService` 仅被 `DataSourceListPage.tsx:140`、`DataSourceDetailPage.tsx:160-161,257` 使用。聊天仍以 `X-Model-Credential` 头携带 BYOK key（`services/agent/client.ts:155`）。
- 影响：/console/models 看起来是官方模型管理，实际配置仅存浏览器（换设备/清缓存即丢）；与后端已有 `ProviderView`/`/catalog/providers` 契约脱节。`useApiStore` 仍将各家 apiKey 持久化到 localStorage key `lobe-api-keys-storage`（BYOK 既有行为，删除 `ApiSettings` 未改变），聊天通过 `X-Model-Credential` 头携带。
- 建议：明确 BYOK 是否为最终形态；若保留，UI 已写“本地保存”可接受；否则接 `providerService` 并迁移配置。

### P2-4 WeeklyPlan 以 DEMO 数据作为真实初始状态，拖拽不持久化且仅支持鼠标

- 位置：`frontend/src/features/WeeklyPlan/demoData.ts:2-3`；`frontend/src/features/WeeklyPlan/index.tsx:18`、`:63`、`:70`、`:75`、`:149-175`
- 证据：`demoData.ts:2-3` 注释“第一阶段页面施工用的静态演示数据。仅用于确定视觉与布局，不接入真实收藏 / 观看计划 API”；`index.tsx:63` `useState<LibraryItem[]>(DEMO_LIBRARY)`、`:70` `useState<PlanEntry[]>(createSeedPlans)`；`:75` 仅注册 `MouseSensor`（无 TouchSensor/KeyboardSensor）；`:149-175` `handleDragEnd` 只 `setPlans` 本地并 `notify('计划日期已更新。'/'已把「X」加入计划。')`，刷新丢失。页头本批改版为“收看计划”但无“演示数据”标识。
- 影响：用户看到 12 部假动画与假计划，并以为拖拽已保存；触摸设备/键盘用户无法拖拽。拖拽边界本身处理正确（只接受带 `dateKey` 的 drop 目标；同作品同日有重复守卫 `:163-169`；跨周只是 date 字段变化），因为完全本地化所以不存在失败回滚问题，但也意味着“回滚”语义缺失——刷新即全部丢失。
- 建议：接入 Library/观看计划 API 或显著标注演示；补 TouchSensor/KeyboardSensor 与无障碍播报。

### P2-5 恢复运行中会话时按字符数跳过 delta，可能短暂缺字/错位

- 位置：`frontend/src/components/chat/index.tsx:852-866`、`:602`、`:678`
- 证据：`:852-866` 取 transcript 中该 run 的 assistant 内容长度 `restoredAnswer.length`，以 `watchRun(..., afterSequence=0, identity, restoredAnswer.length)` 作为 `skipAnswerChars`；服务端 `backend/src/otakuneko_backend/agent_http_api.py:300-354` 在 `afterSequence=0` 时只重放 durable 事件 + `list_progress` 的 **每 run 最多 32 条** delta（`service.py:149` `_PROGRESS_EVENTS_PER_RUN = 32`），delta 总量通常远小于 `restoredAnswer` 长度，skip 计数会吃掉缓冲 delta 和后续新 delta 的前若干字符。
- 触发路径：某会话最新 Run 仍在运行，用户刷新页面/重新选中该会话。
- 影响：运行中回复文本短暂缺字/错位；`watchRun` 结束时 `loadTranscript` 覆盖后恢复，故不持久丢消息。
- 建议：不要用字符数跳过；按事件 id/sequence 去重（服务端已有 `sent_progress_ids` 去重），或用 transcript 内容做前缀匹配（`startsWith`）后再拼接。

### P2-6 历史失败消息刷新后丢失具体错误码

- 位置：`frontend/src/components/chat/AgentMessageRenderer.tsx:126-127`；`frontend/src/components/chat/FinalAnswerBlock.tsx:25-45`
- 证据：`FinalAnswerBlock` 的 `safeErrorCode`/`budgetDimension` 仅来自 live `run`（`AgentMessageRenderer.tsx:126-127`），transcript entry 不含这些字段；刷新后历史 failed 消息只能显示通用“运行失败”。
- 影响：用户失去“认证失败/模型不可用/预算耗尽”等可操作提示。
- 建议：后端 transcript 持久化 `safe_error_code`/`budget_dimension`，或前端在本地保存。

### P2-7 登录请求进行中关闭弹窗仍会完成登录

- 位置：`frontend/src/components/Modal/LoginModal.tsx:172`、`:124-125`、`:74-85`
- 证据：`:172` 关闭按钮在 `loading` 时仍可点击（未 disabled）；`handleClose` 递增 `requestGeneration`；但 `:124` `onLoginSuccess()` 在 `await` 成功后**无条件执行**，`:125` 才按 generation 决定是否 `handleClose()`。
- 触发路径：点击“进入 OtakuNeko”后立刻点关闭（或按 ESC）。
- 影响：弹窗关闭后会话实际建立，父组件刷新为已登录（“关窗后仍登录”）。不构成鉴权绕过（服务端会话确已建立），属状态一致性/体验瑕疵。
- 建议：`loading` 时禁用关闭，或 generation 不匹配时跳过 `onLoginSuccess` 并在父组件重新 `/me`。

### P2-8 角色工作室删除后角色数据只读、无法管理（功能退场）

- 位置：删除文件 `frontend/src/app/Personal/page.tsx`、`frontend/src/components/header/PersonaHeader.tsx`、`frontend/src/components/sidebar/RoleSidebar.tsx`、`frontend/src/components/Modal/RoleImportModal.tsx`；残留只读 `frontend/src/components/chat/RoleSelector.tsx:4`；`frontend/src/components/chat/index.tsx:1917-1918`
- 证据：全仓 grep `PersonaHeader|RoleSidebar|useHasHydrated|ApiKeyModal|RoleImportModal|ApiSettings|/Personal` 在 `frontend/src` 零残留引用；`useRoleStore` 仅被 `RoleSelector.tsx` 读取展示；`chat/index.tsx:1917` 固定 `selectedRole="agent"`、`:1918` `onRoleChange={() => {}}`（HEAD 即如此）。
- 影响：无断链；但用户既有 localStorage 自定义角色无法创建/编辑/导入导出/删除；角色功能实际退场，Personalization 只覆盖“风格”不覆盖“角色”。建议产品确认是否接受，或将角色迁移到 Personalization。

### P2-9 跨来源搜索无防竞态，快速连续搜索可能展示旧结果

- 位置：`frontend/src/app/collections/page.tsx:179`、`:196-201`、`:90`、`:409-410`
- 证据：`searchCatalog()` 直接 `await catalogService.search({ query, limit: 20, policy: 'auto' })`，无 requestId/AbortController；`discoverLoading` 时仍渲染旧 `discoverResult`（`:409-410` 只显示 Spin 但不清空列表）。
- 触发路径：快速连续搜索不同关键词，先返回的旧请求覆盖新结果；用户点击“加入 Library”可能收藏错作品。
- 影响：结果错配/误收藏（有二次确认或幂等键兜底，故非 P1）。
- 建议：加请求序号或 AbortController，发起时清空/置 loading。

### P2-10 Archive 安装轮询没有卸载取消，离开页面后仍会继续最多 180s 并弹 toast

- 位置：`frontend/src/features/Settings/DataSettings.tsx:150-170`、`:172-186`
- 证据：`pollArchiveJob` 用 `for (let attempt = 0; attempt < 120; attempt += 1)` + `setTimeout(1500)` 串行轮询，`installArchive` 直接 `await pollArchiveJob(...)`；没有 AbortController/卸载标记，组件卸载后循环仍继续（最多 120×1.5s≈180s），期间 `setArchiveJob`（React 18 下卸载后为 no-op）与 `message.success/error/info` 仍会触发。
- 触发路径：点击“下载并安装/更新数据集”后立刻切换到其他设置分类或关闭设置面板。
- 影响：非阻塞（无数据破坏、无重复安装，`archiveBusy` 防重复点击），但会在无关页面弹提示，属体验瑕疵。
- 建议：用 `AbortController`/`mountedRef` 在卸载时终止循环，或把轮询改为 `useVisiblePolling`（同目录 Integrations 已有实现）。

## 删除与迁移清单核对

| 删除文件 | 残留引用 | 替代/迁移 | 结论 |
| --- | --- | --- | --- |
| `frontend/src/app/Personal/page.tsx` | 无（grep `/Personal` 零命中） | 无直接替代；侧栏/移动导航改为 `/console/personalization` | 无断链；角色管理功能退场（P2-8） |
| `frontend/src/components/header/PersonaHeader.tsx` | 无 | 无（角色导入/导出能力消失） | 无断链；能力退场（P2-8） |
| `frontend/src/components/Modal/RoleImportModal.tsx` | 无 | 无 | 无断链；能力退场（P2-8） |
| `frontend/src/components/sidebar/RoleSidebar.tsx` | 无 | 无 | 无断链；能力退场（P2-8） |
| `frontend/src/components/Modal/ApiKeyModal.tsx` | `frontend/e2e/f1-ui.mock.spec.ts:475-496` 仍在引用 UI 文案 | `/console/models`（`ProviderSettingsPage`） | 源码无断链，e2e 未同步（P1-3） |
| `frontend/src/features/Settings/ApiSettings.tsx` | 无（`SettingsCenter` 已删 `api` 分类；`settingsOverlay.ts` 同步删 `"api"`） | `/console/models`（仍是 localStorage，P2-3） | 无断链 |
| `frontend/src/features/Settings/ApiSettings.test.tsx` | 无 | 随源文件删除 | 正常 |
| `frontend/src/store/useHasHydrated.ts` | 无 | `features/Personalization/useStylePreferences.ts` 的 `useIsClientHydrated` | 正常 |

迁移核对补充：

- **旧 Personal 功能并未迁移到 `/settings/personal`**：旧 `/Personal` 是“角色工作室”（角色 CRUD/导入导出/温度），新的 `settings/personal` 是全新的 Personal 学习设置页（在线学习/增量/历史回看/dreaming 开关 + 分析任务列表，走 `personal.ts` 真实 API）。二者不是等价迁移；旧角色能力无替代（P2-8）。
- **`useHasHydrated` 删除后的 SSR/hydration 安全性**：替代实现 `frontend/src/features/Personalization/useStylePreferences.ts:20-31` 提供 `getServerHydrated=()=>false` 的 `useIsClientHydrated`，`useStylePreferences` 也用 `useSyncExternalStore` 并提供 `getServerStylePreferencesSnapshot`；StyleEditor 用 `useIsClientHydrated` 后才依据本地数据渲染/跳转，未发现 `window`/`localStorage` 在 render 阶段直接访问的 SSR 崩溃路径。
- 新路由 `src/app/console/*`、`src/app/settings/personal/` 均存在且可编译（Lead typecheck PASS）；`/console` → `/console/personalization` 重定向存在。
- `SettingsCenter`/`settingsOverlay` 的 `api` 分类删除后，旧深链 `settingsCategory=api` 变为非法（`getSettingsOverlayCategory` 返回 null），未崩溃，可接受。
- `RoleSelector` 仍渲染（只读展示历史角色），聊天固定 `"agent"`，不产生运行时报错。
- 旧 `useApiStore` 的 localStorage key（`lobe-api-keys-storage`）仍保留并继续存 API Key（BYOK），删除 `ApiSettings` 不影响其持久化；见 P2-3。

## 四项优先核实结论

1. **被删页面/组件是否断链或功能缺失**：无断链（grep 零残留，路由/导航/设置分类同步）；功能缺失存在——角色 CRUD/导入导出/温度设置完全退场且无替代（P2-8），且旧 `/Personal` 的角色能力**没有**迁移到新的 `/settings/personal`（后者是 Personal 学习设置页，非等价迁移）；`ApiKeyModal` 的 e2e 未同步（P1-3）。`useHasHydrated` 的替代 `useIsClientHydrated` 带 server snapshot，未发现 SSR/hydration 风险。
2. **LoginModal 重写后的登录/退出/token 清理**：正确。登录/初始化状态机、错误码映射（`local_owner_not_initialized`/`setup_already_completed`/`local_setup_loopback_only`/`authentication_required`/`invalid_display_name`）、幂等键复用与成功后清理、关闭时 generation 重置均正确；token 不进 JS（同源 cookie）。唯一瑕疵是 P2-7。
3. **chat 流式与 activityTimeline 是否丢消息/渲染错误**：新增“重新尝试”会重复 user turn（P1-1）；恢复运行中会话按字符数跳过 delta 可能短暂缺字（P2-5）；历史 failed 消息丢失错误码（P2-6）。`activityTimeline` 对 `compaction`（`extractive-v1` 不显示 spinner）、`budget_exhausted` rejected 行、`mergeActivity` 防回退、`settleActivities` 终态映射、`resolveHeaderState` 图标/文案均自洽，未发现渲染错误；失败原因只在 assistant 内显示一次（`FinalAnswerBlock` 用 `role="status"`，不再全局 alert）。
4. **新页面是否把 mock/demo 数据接入真实路径或暴露未完成入口**：
   - Integrations：真实 `mcpService`（目录/探测/注册/授权/资源），旧 localStorage 草稿仅查看/清理，凭据只在组件内存与请求体；未发现 mock 进真实路径。
   - Personal：真实 `personal.ts`；`personal.fixtures.ts` 仅测试导入。
   - 数据源/Bangumi：真实 `providerService`/`accountSyncService`/`datasetService`。
   - 风险点：Personalization 风格不进入聊天（P1-2，未完成入口且是 /console 默认页）；Models 仍 localStorage 双轨（P2-3）；WeeklyPlan 以 DEMO 数据为真实初始状态（P2-4）；`/settings/personal` 无入口（P2-2）。

## 跨批疑点（交 B6）

1. **Run 重试语义**：`acceptRun` 对每个新 `client_request_id` 都提交 user entry（`backend/tests/backend/integration/test_http_agent_api.py:225`），前端无 retry 端点。需要后端契约决定：复用原 user entry、`retry_of` 标记，或允许前端按 id 去重；否则 P1-1 只能前端兜底。
2. **风格/个性化如何进入 Run**：`Personalization` 只编译本地文本，未定义传输契约。需要明确 system instruction/context 字段、来源与信任标签，以及是否允许用户自定义指令影响模型（信任边界）。
3. **transcript 是否持久化安全错误码**：`safe_error_code`/`budget_dimension` 目前只在 live run 状态中，历史失败消息刷新后不可解释（P2-6）。需后端决定 transcript entry 字段。
4. **BYOK 与 `/catalog/providers` 的边界**：聊天仍用 `X-Model-Credential`（`services/agent/client.ts:155`），Models 页仍 localStorage；后端已有 ProviderView 目录契约。需要架构决定 BYOK 是否长期保留、以及 provider 配置是否应服务端化。
5. **Progress delta 重放上限**：后端每 run 仅缓存 32 条 delta（`service.py:149`），前端恢复逻辑按字符数跳过（P2-5）。建议前后端对齐：前端按 `event_id`/`sequence` 去重即可，后端可考虑在恢复时提供“从 transcript 末尾开始”的明确语义。
6. **被删角色系统的数据处置**：`useRoleStore` 的 localStorage 角色仍被 `RoleSelector` 只读展示，但无管理入口；需产品/迁移决定保留、迁移到 Personalization 或清理。
7. **Archive 卸载文案与接口**：`DataSettings.tsx:506` 文案提到“卸载离线数据集也不会删除收藏”，但页面无卸载按钮、`datasets.ts` 也无 uninstall 端点；确认是否属于未实现功能（前端文案超前）。

## 未覆盖区域

- 未运行 Playwright（`e2e/console.mock.spec.ts` 933 行新 spec、`f1-ui.mock.spec.ts` 均未执行；P1-3 依据静态引用判断）。
- 未运行 vitest/typecheck/lint，采用 Lead 提供的结果。
- 未验证真实后端 SSE/重放行为（依据 `agent_http_api.py`、`service.py` 静态阅读推断）。
- Integrations OAuth/headers 授权、Bangumi 凭据链路、Archive 安装/合并的真实网络行为未执行。
- 视觉/响应式/暗色主题/移动端布局未验证；a11y 仅静态抽查（ActivityTimeline aria-expanded、FinalAnswerBlock role=status、LoginModal 关闭按钮可点等）。
- 未逐字段核对 `services/v2/types.ts` 与后端 Provider/Catalog/Dataset 契约的一致性。
- 未审查 `docs/`、`backend/` 本批其他改动（属其他批次范围）。

## 复核抽样（写报告后自检）

以下 5 条 `路径:行号` 已用 read 工具回读确认（非凭记忆）：

1. `frontend/src/components/chat/index.tsx:1385` → `const clientRequestId = newId();`（重试用新请求 id）。
2. `frontend/src/features/Personalization/compile.ts:68-69` → `getActiveStyleSnapshot()` 读取本地配置，无生产调用方。
3. `frontend/e2e/f1-ui.mock.spec.ts:479` → `page.getByText("API管理", { exact: true }).click();`（UI 已删）。
4. `frontend/src/features/Settings/DataSettings.test.tsx:12` → `expect(screen.getByRole("alert")).toBeTruthy();`（页面有两个 alert）。
5. `frontend/src/features/WeeklyPlan/index.tsx:75` → `useSensors(useSensor(MouseSensor, { activationConstraint: { distance: 6 } }));`（仅鼠标拖拽）。

---

报告人：b4-frontend（前端批次 review）；日期：2026-11-23。
