# P5 阶段报告：数据源管理迁入自定义设置（Tool UI 收敛）

日期：2026-11-24
工作区：`.`（分支 `refactor/unified-tool-registration`）
阶段：P5.4–P5.10（前端）；权威契约：`docs/plans/data-source-independence-implementation-contract.md` §8、§9、§11
施工范围：`frontend/src/**`（未修改 `backend/**`）。后端 P5.3（MCP resources/UI manifest）与 P1 由 Lead 完成。

## 1. 本阶段目标

1. 在「自定义设置」中新增与「插件与 MCP」并列的「数据与服务」一级分类（数据源 / 账户与同步 / 存储管理）。
2. 把数据源列表页、配置页迁入设置中心路由，旧路由只做兼容跳转。
3. 列表页完全由 `GET /api/v2/catalog/providers` 渲染；真实空态、错误+重试、禁用可重新启用、Archive 未安装显示安装入口、不自造 Provider。
4. 在线配置页按后端 `configuration_schema` / `configuration` / `actions` 渲染，含保存、连接测试、最近测试结果、启停；不再出现「未授权所以不可用」。
5. Archive 配置页覆盖未安装/下载构建中（真实进度+取消）/等待激活/已激活/失败，更新期间旧版本仍可用。
6. 账户与同步页复用既有绑定/快照/差异/合并能力，不重写同步逻辑。
7. 清理插件与 MCP 页重复数据源入口、孤儿 `BangumiProviderPage`、过时返回路径与死代码。
8. 沿用 antd 6 + 现有设计系统；无假进度、无静态成功、无本地草稿伪装已保存。
9. 更新/新增 vitest 组件测试并执行 typecheck / lint / build / test。
10. 输出本报告（前端真实结果 + 需后端/Lead 完成项）。

## 2. 实际完成内容

- **信息架构**：`Settings/nav.ts` 新增第三分组「数据与服务」：数据源（available）、账户与同步（available）、存储管理（unavailable，禁用态、无 href）；移除原「通用设置 → 数据与同步」和「AI 与个性化 → 数据源」。数据源入口不再挂在插件与 MCP 下。
- **路由迁移**：新增 `/console/settings/data-sources`、`/console/settings/data-sources/[id]`、`/console/settings/accounts`；旧 `/console/integrations/sources`、`/console/integrations/sources/[id]`、`/console/data`、`/console/integrations/mcp/media/providers/bangumi` 改为服务端 `redirect()` 兼容跳转（详情跳转保留并 `encodeURIComponent` 原始 id）。
- **列表页**：重写为真实数据驱动，卡片展示名称/来源（内置/在线）/kind/真实启停/availability/资源状态（未下载、待激活、可用、更新可用、失败）/描述；停用项显示「已停用」Tag，并在后端声明 `enable` 动作时提供「启用」；Archive 未安装时入口文案为「安装」；之前无 `id` 的 provider 不会被补造；刷新/空态/错误重试齐备。
- **在线配置页**：按 `configuration_schema` 动态渲染（string/secret/boolean/integer/enum，locked 只读、secret 留空保持不变）；保存走 `POST .../actions/apply` + `expected_revision`，409 `conflict` 提示并重载；连接测试走 `POST .../actions/test_connection`，展示 `ok` / `error_code` / `checked_at` 与可选的 `last_test`；启停走 `actions/enable|disable`；「公共数据访问」按 availability + capabilities 表述，账户授权仅提供跳转「账户与同步」的链接，不再渲染 authorize 动作、不再处理 OAuth 回跳。
- **Archive 配置页**：由 `job` + `resource` 推导阶段——未安装（简介/已知版本/安装提示）、构建中（阶段、真实进度仅在 bytes/total 可算时显示、取消）、等待激活（构建结果 + 激活入口）、已激活（版本/记录数/最近成功/索引大小 size_bytes/检查更新/更新/卸载确认）、失败（错误码说明 + 重试 + 详情）；更新进行中明确提示「更新期间当前版本仍可用」，不把更新等同于不可用；沿用 `datasetService.getJob` 1.5s 轮询，未新增 SSE。
- **账户与同步页**：新增页面复用 `DataSettings`（绑定/重新绑定/解除绑定、收藏快照、差异预览、确认与合并），仅移除其重复的 Archive 安装区域；Archive 生命周期统一归数据源页。
- **清理**：删除 `BangumiProviderPage.tsx`（其路由改跳账户与同步）；删除插件与 MCP 页头部的「数据源管理」按钮与相关 import；删除 `MEDIA_MCP_BACK_PATH` 与已无引用的 `BANGUMI_PROVIDER_*` 常量；`dataSourceData.ts` 删除无调用者的 `actionLabel`、`installedLabel`、`importedLabel`、`CONFIGURATION_TYPE_LABELS`、`configurationTypeLabel`、`AUTH_KIND_LABELS`、`authKindLabel`、`authStatusLabel`（均经 grep 确认无引用）。
- **服务层**：`services/v2/providers.ts` 扩展可选字段并新增 `applyConfiguration` / `setEnabled` / `testConnection`；所有新增字段按可选处理，后端未返回时不渲染、不推断。

## 3. 修改文件及主要职责变化

新增：

| 文件 | 职责 |
| --- | --- |
| `frontend/src/app/console/settings/data-sources/page.tsx` | 数据源列表路由 |
| `frontend/src/app/console/settings/data-sources/[id]/page.tsx` | 数据源配置/生命周期路由 |
| `frontend/src/app/console/settings/accounts/page.tsx` | 账户与同步页（复用 `DataSettings`） |
| `docs/reports/data-source-p5-tool-ui-convergence.md` | 本报告 |

修改：

| 文件 | 变化 |
| --- | --- |
| `frontend/src/features/Settings/nav.ts` | 新增「数据与服务」分组与 `SETTINGS_DATA_SOURCES_PATH` / `SETTINGS_ACCOUNTS_PATH`；删除 `SETTINGS_DATA_PATH` 与旧数据源条目 |
| `frontend/src/features/Settings/DataSettings.tsx` | 仅保留账户绑定/快照/差异/合并；移除 Archive 安装状态与轮询（约 80 行） |
| `frontend/src/features/Integrations/DataSourceListPage.tsx` | 全量重写为真实注册目录 + 启用入口 |
| `frontend/src/features/Integrations/DataSourceDetailPage.tsx` | 全量重写：基本信息、公共数据访问、账户链接、配置表单、连接测试、Archive 生命周期、任务进度 |
| `frontend/src/features/Integrations/dataSourceData.ts` | 新路径常量、`ACTION_LABELS`/`CAPABILITY_LABELS`/`jobProgressPercent`/`formatDateTime`；删除死代码 |
| `frontend/src/features/Integrations/IntegrationsListPage.tsx` | 删除重复数据源入口与 `Database` import，收敛 subtitle |
| `frontend/src/features/Integrations/data.ts` | 删除 `MEDIA_MCP_BACK_PATH` 与无引用常量 |
| `frontend/src/services/v2/providers.ts` | 新增可选字段与 3 个动作调用 |
| `frontend/src/app/console/integrations/sources/page.tsx` | 改为 redirect |
| `frontend/src/app/console/integrations/sources/[id]/page.tsx` | 改为带 id 的 redirect |
| `frontend/src/app/console/data/page.tsx` | 改为 redirect 到账户与同步 |
| `frontend/src/app/console/integrations/mcp/media/providers/bangumi/page.tsx` | 改为 redirect 到账户与同步 |
| `frontend/src/features/Settings/SettingsShell.test.tsx` | 三组导航、新路径、禁用项、高亮、返回 |
| `frontend/src/features/Settings/DataSettings.test.tsx` | 绑定/解绑、无 Archive 区域 |
| `frontend/src/features/Integrations/DataSourceListPage.test.tsx` | 真实渲染/安装入口/禁用再启用/错误重试/空态 |
| `frontend/src/features/Integrations/DataSourceDetailPage.test.tsx` | Archive 5 状态、轮询、在线配置保存、连接测试、启停、加载失败重试 |

删除：`frontend/src/features/Integrations/BangumiProviderPage.tsx`。

## 4. 复用的现有实现

- 设计系统与排版：`AIConsole/ConsolePage` 的 `ConsoleScrollPage` / `ConsolePageHeader` / `ConsoleSectionHeader` / `ConsoleCard` / `ConsoleEmptyHint`；antd 6 组件与 `theme.useToken()`；`IntegrationsBackLink`。
- 设置壳层：`SettingsShell.tsx` 无需改动即支持新分组（仅扩展 `nav.ts` 的 `settingsGroups`）。
- 数据访问：`services/v2/providers.ts`、`services/v2/datasets.ts`、`services/v2/http.ts`（`ApiError`、幂等键）；未新增 API client。
- 轮询：复用 `datasetService.getJob` 的 1.5s 轮询 + 终态停止 + 卸载清理，不新建 SSE/WebSocket。
- 账户同步：`DataSettings` 内 `accountSyncService` / `mergeService` 全部保留，仅删除 Archive 区块。
- 文案与格式化：`dataSourceData.ts` 既有 availability/kind/job/error 映射。

## 5. 新增或修改的契约

前端按 P2 最终后端契约实现（见 `docs/plans/data-source-independence-implementation-contract.md` §8）：

- `ProviderView` 新增可选字段：`provider_id`、`source_id`、`description`、`configuration_schema`、`configuration`、`actions`、`revision`、`last_test`、`resource.size_bytes`；旧字段语义不变。
- `configuration_schema[]`：`{ key, label, type: "string"|"secret"|"boolean"|"integer"|"enum", required, default, description?, choices?, locked?, secret?, minimum?, maximum? }`。
- `actions[]` 表示真实可执行的管理动作（`apply`/`enable`/`disable`/`test_connection`/`download`/`import`/`update`/`retry`/`cancel`/`check_update`/`uninstall`）；`available_actions` 语义不变。前端只渲染后端声明的动作。
- 新增调用：`POST /catalog/providers/{id}/actions/apply`（`{configuration, expected_revision}` → 最新 view）、`POST .../actions/enable|disable`（`{expected_revision?}` → 最新 view）、`POST .../actions/test_connection`（→ `{ok, error_code, checked_at}`）。
- `detail_path` 约定为 `/console/settings/data-sources/{id}`（后端产出；旧路径由前端 redirect 兜底）。
- 前端不根据 `auth_kind` 判断公共检索可用性；可用性只看 `availability` / `enabled` / `capabilities`。

## 6. 数据库迁移情况

无。本阶段仅前端；`source_settings` 迁移属 P2。

## 7. 测试命令及真实结果

执行目录：`frontend/`。

| 命令 | 结果 |
| --- | --- |
| `pnpm typecheck`（`tsc --noEmit`） | **PASS**（exit 0，无诊断） |
| `pnpm lint`（`eslint`） | **PASS**（0 errors；2 warnings 均为既有 `@next/next/no-img-element`：`IntegrationsListPage.tsx:86`、`McpDetailPage.tsx:48`，非本次改动行） |
| `pnpm build`（`next build`，Turbopack） | **沙箱内未通过**：`✓ Compiled successfully in 11.8s` 后进入 `Running TypeScript ...` 报 `Error: spawn EPERM`（exit 1）。属沙箱禁止子进程管道通信，需放宽沙箱复跑 |
| `pnpm test`（`vitest run`） | **沙箱内默认命令未通过**：启动阶段 `failed to load config from frontend/vitest.config.ts` → `spawn EPERM`（vite `optimizeSafeRealPathSync` 调用 `exec("net use")`）。见下方替代验证 |

替代验证（仅用于在受限沙箱内取得真实测试结果，未修改仓库文件）：

```powershell
# 临时 shim：让 fs.realpathSync.native 抛 EISDIR，vite 跳过 "net use" 探测
$shim = (Join-Path $env:TEMP 'onr-vite-realpath-shim.cjs') -replace '\\','/'
$env:NODE_OPTIONS = "--require `"$shim`""
pnpm exec vitest run --pool=threads   # forks pool 的 spawn 也被沙箱阻断，改用线程池
```

结果：**36 个测试文件 / 318 个用例全部通过（0 failed，exit 0）**。
注意：该 `NODE_OPTIONS` shim 只用于 vitest；对 `tsc` 会造成解析异常（出现伪影 `implicitly has an 'any' type`），因此 typecheck 在未设置该变量的环境下执行。`--pool=threads` 与 shim 均为沙箱内验证手段，正式门禁请 Lead 在放宽沙箱后用 `pnpm build` / `pnpm test` 原命令复跑。

本阶段相关测试覆盖：

- `SettingsShell.test.tsx`：三分组结构、数据源/账户路径、存储管理禁用态（桌面+移动）、`data-sources` 深路径高亮、返回对话。
- `DataSourceListPage.test.tsx`（5 例）：仅渲染后端返回、拒绝写死条目、Archive 未安装显示「安装」、停用项「启用」调用 `setEnabled(id, true, revision)`、403 错误文案+重试、空态。
- `DataSourceDetailPage.test.tsx`（9 例）：未安装/构建中（真实进度 + 旧版本仍可用）/轮询到终态/等待激活/已激活（版本、记录数、索引大小）/失败重试；在线配置 schema 渲染与 `applyConfiguration` 载荷（含 `expected_revision`）、连接测试真实结果、启停、加载失败重试；账户链接存在且页面不出现「未授权」。
- `DataSettings.test.tsx`：未绑定提示、绑定调用、解除绑定确认、不再渲染 Archive 区域。

## 8. 安全与并发处理

- 所有状态来自后端 `ProviderView`；未安装不显示版本、未声明动作不渲染按钮、无后端动作时配置保存区给出只读说明而非假成功。
- 配置保存带 `expected_revision`（来自后端 `revision`），409 `conflict` 显示中文提示并重载，不覆盖他人修改。
- `secret` 字段以密码框呈现、留空表示保持不变，草稿仅存内存，不写入 localStorage；提交后由后端回传的最新 view 重建表单。
- 卸载走二次确认（说明不影响收藏/进度/评分），仅在后端声明 `uninstall` 时出现。
- 请求竞态：列表/详情使用 `loadId`、`unmountedRef` 丢弃过期响应；轮询在终态、切换任务或卸载时停止。
- 未新增本地缓存或第三方状态库；错误统一经 `providerErrorMessage` 映射，不透出原始响应或凭据。
- 未削弱既有 CSRF/same-origin/幂等：仍走 `services/v2/http.ts`（非 GET 自动附带 `Idempotency-Key`）。

## 9. 兼容性影响

- 旧路由全部保留为服务端 redirect：`/console/integrations/sources(+/[id])`、`/console/data`、`/console/integrations/mcp/media/providers/bangumi`，外部书签不会 404。
- `services/v2/providers.ts` 仅新增可选字段与方法，旧调用（`list`/`get`/`configuration`/`runAction`）保持可用；`configuration()` 暂无 UI 调用者但按 §11 保留。
- 移除 `SETTINGS_DATA_PATH`、`MEDIA_MCP_BACK_PATH`、`BANGUMI_PROVIDER_*`、`LEGACY_DATA_SOURCES_PATH`（未落地）及 `dataSourceData` 死代码；仓库内 grep 确认无残留引用。
- 插件与 MCP 页不再跳转数据源管理，其 manifest 驱动的 `sources` 区块仍在（见第 10 节）。

## 10. 尚未解决的问题

1. **P5.3（Lead 后端）**：`backend/src/otakuneko_backend/mcp/descriptor.py` 的 `media_mcp_manifest()` 仍返回 `{id:"sources", type:"resource_list", resource_uri:MEDIA_PROVIDERS_URI}`，`McpDetailPage` 会按 manifest 继续渲染「数据源」区块；前端按设计不硬编码删除 manifest 区块，需后端移除该 section 后才能完成「McpDetailPage 数据源管理面板」清理。
2. **P1/P5.3（Lead 后端）**：`backend/src/otakuneko_backend/provider_directory.py` 的 `PROVIDER_HOME_PATHS["bangumi"]` 仍指向已删除的 `/console/integrations/mcp/media/providers/bangumi`，应改为 `/console/settings/data-sources/bangumi.api`（旧地址现为 redirect，不会 404，但语义过时）。
3. **后端字段依赖（P2）**：新字段未返回时前端按降级渲染——无 `configuration_schema` 不显示保存表单，无 `actions` 不显示动作按钮，无 `last_test` 只显示「尚未测试」。这些属预期降级，不是假成功；但功能完整依赖 P2 落地。
4. **账户与同步「同步进度」**：现有 `accountSyncService.createSnapshot` 是同步调用（无 job 轮询接口），页面复用既有能力，未新增进度条；若需要后台拉取进度，需后端提供 job 接口后再接线（本阶段未杜撰进度）。
5. **存储管理**：无后端实现，导航项按契约保持禁用（`unavailable`，无 href）。
6. **沙箱门禁**：`pnpm build` 的 TypeScript 阶段与 `pnpm test` 的默认 forks 池在受限沙箱下报 `spawn EPERM`；编译本身已成功、vitest 用线程池全绿。需在放宽沙箱环境复跑两项原生命令确认。
7. `DataSettings.tsx` 文件名未改为 `AccountSyncSettings.tsx`（避免无收益 churn），其职责已收敛为账户与同步；报告保留此说明。

## 11. 是否达到阶段退出条件

- 前端功能项（信息架构、路由迁移、列表/在线配置/Archive/账户页、清理、设计约束）已完成，未使用 mock 或写死数据源条目。
- `pnpm typecheck`、`pnpm lint` 通过；vitest 全量 318 例通过（受限沙箱内以线程池 + realpath shim 取得）；`pnpm build` 编译阶段成功，TS 阶段受沙箱 `spawn EPERM` 阻断。
- 结论：**前端侧达到退出条件**，仅剩「放宽沙箱复跑 `pnpm build` / `pnpm test`」与本报告第 10 节第 1、2 项后端清理（P5.3/P1，归 Lead）作为收尾。
