# 后端能力驱动的前端功能注册：实施报告

状态：已完成（2026-11-25）。对应 P0–P5 连续实施任务；契约见 `docs/plans/2026-11-25-feature-registry-contract.md`，架构条目见 `ARCHITECTURE.md` §「业务功能注册与能力发现（Feature Registry，P0–P5）」。

## 1. 结论

- 后端新增统一 `FeatureRegistry`，`data_sources` 只在数据源模块的 HTTP 路由实际装配成功时注册；新增只读发现接口 `GET /api/v2/features`。
- 前端新增唯一能力状态 `useFeatureStore`，设置菜单、可选页面路由由后端注册结果驱动；数据源入口不再无条件渲染。
- 数据源页面沿用既有 Provider Registry / Provider State 数据，三层职责未混用；未发现可清理的硬编码 Provider 卡片或虚假 fallback（这些在既有数据源独立化工作中已移除）。
- Harness Core / Harness Host 未新增任何 OtakuNeko 业务概念。

## 2. P0 扫描结论（摘要）

- 后端唯一业务组合根为 `backend/src/otakuneko_backend/composition.py::build_services()`；HTTP 装配入口为 `backend/src/otakuneko_backend/http_api.py::create_app()`（原 `http_api.py:1090`），数据集与 Provider 路由在同一 `routes` 列表中追加（原 `http_api.py:2594-2608`）。
- 既有 Provider Registry / State：`otakuneko_infrastructure/provider_registry.py`、`otakuneko_services/provider_contracts.py`、`otakuneko_services/provider_management.py`；HTTP 面 `provider_api.py` 已由后续未提交工作补充为 `bangumi.public` / `bangumi.account` / `bangumi.archive` 三个 Source。
- 之前不存在 feature/capability/manifest 抽象，也没有模块开关；数据源 HTTP 面始终装配。
- 前端设置导航是静态数组（`frontend/src/features/Settings/nav.ts`），`data-sources` 的 `availability: "available"` 只表示“前端页面已实现”，与后端能力无关。前端没有能力 store，也没有统一的后端连接状态管理器。
- 数据源列表页 `DataSourceListPage` 与详情页 `DataSourceDetailPage` 已完全按后端 `ProviderView` 渲染，没有硬编码卡片或请求失败后的假数据。

## 3. 实现内容

### P1 后端 Feature Registry

- 新增 `backend/src/otakuneko_backend/features.py`：
  - `FeatureDescriptor(id: str, version: int = 1)`（frozen/slots，空 id 与 `version < 1` 直接拒绝）；
  - `FeatureRegistry.register/has/descriptors/unregister`，重复 ID 抛 `ValueError`，枚举结果按 id 稳定排序；
  - `create_feature_routes(registry)` 提供 `GET /api/v2/features`，响应 `Cache-Control: no-store`。
- 修改 `backend/src/otakuneko_backend/http_api.py`：
  - `create_app()` 新增关键字参数 `enable_data_sources: bool = True`；
  - 只有 `enable_data_sources` 为真时才挂载 `create_dataset_routes(...)` 与 `create_provider_routes(...)`，并在同一分支 `features.register(FeatureDescriptor(id=DATA_SOURCES_FEATURE_ID))`；
  - 追加 `create_feature_routes(features)`，并在 `app.state.features` 暴露注册表。
- 注册与装配保持同一决策：未装配 → 无 Feature 且路由 404；模块装配后，登录/授权/下载/外部 API 可达性均不影响 Feature 存在性。

### P2 前端能力发现与状态

- 新增 `frontend/src/services/v2/features.ts`：`featureService.list()` 调 `GET /api/v2/features`。
- 新增 `frontend/src/stores/useFeatureStore.ts`（zustand，不持久化）：
  - 状态 `idle/loading/ready/error` + 可信快照；
  - 快照绑定 `window.location.origin`；后端变化时旧快照立即失效；
  - 失败不会转成空列表；同后端失败保留最近可信快照；`reset()` 递增 generation，迟到结果被丢弃；
  - 并发 `load()` 复用同一请求；`hasFeature(id)` 只读取可信快照。
- `frontend/src/app/APPLayout.tsx` 应用初始化时加载能力；监听 `agent:identity-changed`（登录/登出）先 `reset()` 再重新加载；监听 `online` 重新拉取。
- 前端不认识的 Feature ID 不产生菜单或路由；空列表视为真实的“无可选功能”状态。

### P3 设置菜单与路由动态化

- `frontend/src/features/Settings/nav.ts`：
  - `SettingsSection` 增加 `feature?: string`，`data-sources` 标记 `feature: "data_sources"`；
  - 新增 `isSettingsSectionVisible` / `visibleSettingsGroups` / `requiredFeatureForPath`。
- `frontend/src/features/Settings/SettingsShell.tsx`：
  - 桌面与移动导航都按 `visibleSettingsGroups` 过滤；
  - 直接访问可选页面时：能力确认缺失 → `router.replace("/console")` 回到基础设置；能力尚未确认 → 显示“正在确认功能可用性…”且不渲染页面内容；查询失败且无快照 → 显示“暂时无法确认该功能是否可用”，不误判为模块不存在。
- 其他入口核查：生产代码中没有其他无条件指向数据源页面的入口；旧深链（`/console/integrations/sources`、`/console/settings/accounts`、`bangumi.api`）只做重定向，最终落入同一受保护页面。

### P4 数据源三层契约

- Feature Registry：决定数据源入口与页面可进入性。
- Provider Registry：`providerService.list()` 返回的真实 Provider 列表决定卡片；空列表显示真实空状态。
- Provider State：卡片内配置/授权/下载/索引/连接测试等操作全部来自 `ProviderView.actions`/`available_actions`/`configuration_schema`/`resource`/`job`。
- 未发现需要清理的静态 Provider 卡片、假 fallback、前端默认注册数据；未新增数据源对 Media MCP 的依赖。

## 4. API 契约

```http
GET /api/v2/features
200 {"features": [{"id": "data_sources", "version": 1}]}
200 {"features": []}
Cache-Control: no-store
```

- 无需会话：只暴露功能标识与版本，不包含凭据、内部配置，也不在请求时探测外部数据源。
- 不替代真实 API 权限：`/api/v2/catalog/providers` 等路由仍要求本机会话与 `catalog.manage` scope（测试覆盖：无会话访问 Provider 路由仍 401）。
- 装配开关：`create_app(..., enable_data_sources=True|False)`；为 False 时 Feature 为空且数据集/Provider 路由不挂载，其余业务路由不受影响。

## 5. 清理的静态渲染逻辑

- 数据源设置入口从“静态可用”改为“后端注册后可见”（`nav.ts` + `SettingsShell.tsx`）。
- 修正 `availability` 的注释语义：`available` 只表示前端页面已实现，可选功能还需后端 Feature 注册。
- 未删除任何仍有用途的测试数据：`DataSourceListPage.test.tsx` / `DataSourceDetailPage.test.tsx` 的 Provider fixture 是测试替身，保留。

## 6. 实际执行与结果

环境：`backend`（uv 锁文件环境，`sys.executable` 位于 `backend\.venv`）。

| 命令 | 结果 |
|---|---|
| `uv sync --locked` | PASS |
| `uv run --locked python -m ruff check src tests/backend/integration/test_features_http.py tests/backend/unit/test_feature_registry.py` | PASS（All checks passed） |
| `uv run --locked python -m mypy --strict src/otakuneko_backend` | PASS（35 files，no issues） |
| `uv run --locked python -m pytest tests/backend/integration/test_features_http.py tests/backend/unit/test_feature_registry.py -q --basetemp=.artifacts/pytest-features -p no:cacheprovider` | PASS（12 passed） |
| `uv run --locked python -m pytest tests/backend/integration -q --basetemp=.artifacts/pytest-integration -p no:cacheprovider` | 462 passed，9 skipped，2 failed（见 §7） |
| `pnpm vitest run src/features/Settings/SettingsShell.test.tsx src/stores/useFeatureStore.test.ts` | PASS（25 tests） |
| `pnpm typecheck` | PASS |
| `pnpm build` | PASS（Next.js 16.1.6，23 个路由） |
| `pnpm lint` | PASS（0 errors；3 个既有 warning：`DataSourceDetailPage.tsx` 未使用变量、两个 `<img>` 建议） |
| `pnpm vitest run`（全量） | 37 files：36 passed、1 failed；350 tests：347 passed、3 failed（均为 `src/components/chat/index.test.tsx` 既有失败，见 §7） |
| `uv run --locked python -m pytest tests/backend/unit tests/backend/contracts tests/backend/security -q --basetemp=.artifacts/pytest-other -p no:cacheprovider` | PASS（610 passed，7 skipped） |

补充：`uv run --locked python -m mypy src`（超出本任务门禁范围，包含 harness_core 等）会报告的既有类型问题位于 `business_jobs.py`、`archive_index.py`、`harness_core/state/commit.py` 等本次未修改文件，非本任务引入。

## 7. 未解决问题与限制

1. 后端集成套件有 2 个与本任务无关的既有失败，且可稳定复现：
   - `tests/backend/integration/test_browser_agent_byok.py::test_execution_task_clears_its_inherited_credential_after_run`（Run 结束后执行上下文仍读到合成凭据）；
   - `tests/backend/integration/test_mcp_dynamic_agent_flow.py::test_registered_mcp_tool_runs_end_to_end_with_approval_and_persists`（`approval status cannot transition approved -> pending`）。
   两者位于既有的未提交 Agent/MCP 工作中（相关测试文件本身为未跟踪文件，`harness_adapters`/`harness_application` 有大量未提交修改），本任务未改动这些路径，故未修复。
2. 前端全量测试中有 3 个既有失败，均位于 `frontend/src/components/chat/index.test.tsx`（“marks a failed tool step with its error code”“records a budget rejection as unexecuted…”“marks a tool step as interrupted for an unknown outcome…”）：`getByTestId("activity-step")` 命中多个元素。该测试文件与 Activity 组件属于既有未提交改动，且不导入本次新增的 `useFeatureStore` 或 `APPLayout`，与本任务改动无关，故未修复。
3. 能力发现接口当前没有按身份过滤：`FeatureDescriptor` 只有 id/version，没有 ACL 语义；真实业务 API 继续独立校验权限。等出现“按用户差异展示功能”的真实需求时再扩展 descriptor。
4. 前端没有统一“后端连接成功/重连”事件，当前用应用初始化 + `online` 事件 + 身份变化事件 + 后端 origin 键控快照覆盖；如后续引入连接管理器，应复用其事件而非新增轮询。
5. 数据源路由在“功能已注册但未登录”时仍会进入页面并由后端返回 401，页面显示既有错误态；这是既有行为，本次未改变。
6. 未执行浏览器端 E2E 与人工 UI 走查（NOT RUN）：本次改动的菜单隐藏/重定向行为已由组件测试覆盖，但目标视口下的实际视觉表现仍建议人工确认。

## 8. 架构影响与接入方式

- 未修改 Harness Core / Harness Host；业务功能注册完全位于 `otakuneko_backend` 应用层。
- 新增可选业务模块的接入步骤：① 后端在装配路由的同一分支 `features.register(...)` 并增加显式装配开关；② 前端在 `nav.ts` 增加带 `feature` 的 section 与页面；③ 复用 `hasFeature` / `visibleSettingsGroups` / `requiredFeatureForPath`；④ Provider 类模块继续按 Provider Registry 渲染。
- 该机制只回答“后端是否装配了该功能”，不承担权限、Provider 生命周期或插件平台职责。

## 9. 变更文件

后端：
- 新增 `backend/src/otakuneko_backend/features.py`
- 修改 `backend/src/otakuneko_backend/http_api.py`
- 新增 `backend/tests/backend/unit/test_feature_registry.py`
- 新增 `backend/tests/backend/integration/test_features_http.py`

前端：
- 新增 `frontend/src/services/v2/features.ts`
- 新增 `frontend/src/stores/useFeatureStore.ts`、`frontend/src/stores/useFeatureStore.test.ts`
- 修改 `frontend/src/features/Settings/nav.ts`、`frontend/src/features/Settings/SettingsShell.tsx`、`frontend/src/features/Settings/SettingsShell.test.tsx`
- 修改 `frontend/src/app/APPLayout.tsx`

文档：
- 新增 `docs/plans/2026-11-25-feature-registry-contract.md`
- 修改 `ARCHITECTURE.md`
- 新增本报告
