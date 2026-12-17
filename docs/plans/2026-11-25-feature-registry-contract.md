# 后端能力驱动的前端功能注册：实施契约

状态：已实施（2026-11-25）。本文件记录 P0 扫描结论与 P1–P5 的能力发现契约；实现不得超出本契约扩大为动态插件平台。实施结果见 `docs/reports/2026-11-25-feature-registry-implementation-report.md`。
相关文档：`ARCHITECTURE.md`（§「业务功能注册」）、`docs/plans/data-source-independence-implementation-contract.md`、`docs/plans/2026-11-25-bangumi-public-account-source-split-contract.md`。

## 0. 目标与硬约束

后端注册某项业务能力后，前端才展示对应入口；未注册即不渲染。数据源模块是第一个完整接入案例。三层职责必须独立：

```text
Feature Registry     功能是否存在  → 设置菜单入口 / 路由可进入
Provider Registry    哪些 Provider 已注册 → 数据源页面卡片是否存在
Provider State       每个 Provider 的运行/配置/授权/下载状态 → 卡片内操作
```

硬约束：后端是功能存在性的唯一权威；前端拥有布局/图标/文案/路由；网络异常 ≠ 功能不存在；隐藏功能 ≠ 权限校验；Harness Core 与通用 Harness Host 不感知 OtakuNeko 业务功能；不新增动态 JS 加载、远程组件、插件市场或复杂生命周期。

## 1. P0 扫描结论（2026-11-25）

### 1.1 后端

- 唯一业务组合根：`backend/src/otakuneko_backend/composition.py::build_services()`；HTTP 应用装配：`backend/src/otakuneko_backend/http_api.py::create_app()`（约 `http_api.py:1090`），生产入口 `main()`。
- 路由集中装配：`http_api.py:2450-2608`，数据源由 `create_dataset_routes(...)` 与 `create_provider_routes(...)` 两个工厂追加；`app.state` 暴露 `backend_config/backend_services/agent_sessions/agent_composition/mcp_runtime`（`http_api.py:2703-2707`）。
- Provider Registry / State 已存在：`otakuneko_infrastructure/provider_registry.py`、`otakuneko_services/provider_contracts.py`（`ProviderRegistryPort`/`SourceDescriptor`/`SourceRegistration`）、`otakuneko_services/provider_management.py`（`ProviderManager`）。数据源 HTTP 面已只读消费该注册表，`provider_api.py` 路由全部 `local owner + catalog.manage` 授权。
- 当前**不存在** feature / capability / manifest / registry 抽象，也不存在 `/api/features`；数据源 HTTP 模块始终装配，没有模块开关。
- MCP 目录（`mcp/`、`provider_directory.py`）是独立的 MCP 服务自描述机制，与前端功能入口无关，本期不复用为 Feature Registry。
- 身份与权限：`_context()`（`http_api.py:792`）构造可信 `ExecutionContext`；`_dataset_context()`（`http_api.py:804`）仅向本地 owner 授予 `MANAGE_SCOPE`。功能发现不得替代这些检查。
- 测试约定：`backend/tests/backend/{unit,integration,acceptance,support}`，HTTP 用 `starlette.testclient.TestClient` + `create_app(config=..., services=...)`；共享 helper 在 `tests/backend/integration/test_http_media.py::_config/_client`。

### 1.2 前端

- 设置壳层：`frontend/src/features/Settings/SettingsShell.tsx`（桌面 + 移动导航、Header、内容区）；导航静态配置 `frontend/src/features/Settings/nav.ts`（`settingsGroups`，`data-sources` 目前 `availability:"available"` 直接渲染）。
- 数据源页面：`frontend/src/app/console/settings/data-sources/{page,[id]/page,bangumi.api/page}.tsx`，组件 `DataSourceListPage` / `DataSourceDetailPage` / `BangumiPublicSourceDetail` / `BangumiAccountSourceDetail`。
- 列表与详情已由 `providerService`（`frontend/src/services/v2/providers.ts`）驱动，请求失败显示错误并可重试，空列表显示真实空状态；未发现静态 Provider 卡片或虚假 fallback。
- 兼容跳转路由：`/console/integrations/sources*`、`/console/settings/accounts`、`/console/settings/data-sources/bangumi.api` 只做重定向，不是独立入口。
- 全局状态：zustand。`useApiStore`（模型密钥）、`useChatStore`/`useChatModelStore`（对话）均与功能发现无关；**不存在** feature store。
- 身份变更钩子已存在：`frontend/src/services/agent/identity.ts` 的 `IDENTITY_CHANGED_EVENT`，登录/登出都会 `notifyIdentityChanged()`。
- 无全局「后端连接状态」管理器；HTTP 均为同源 `/api/v2`（Cookie 会话），后端地址切换等价于页面重新加载。
- 测试：vitest + jsdom（`frontend/vitest.config.ts`），组件测试用 `vi.mock` + `@testing-library/react`。

### 1.3 功能分类

- 基础功能（不依赖业务能力注册）：外观、模型管理、语气与风格、记忆与个性化、插件与 MCP，以及未实现的 skills/storage 占位。
- 可选业务功能：`data_sources`（本轮唯一接入项），由后端数据源 HTTP 模块装配结果决定。
- 其他已有功能保持现有行为，不强制迁移。

### 1.4 静态渲染问题（本次要修）

1. `nav.ts` 中 `data-sources` 无条件 `available`，与后端装配无关。
2. 设置壳层无能力状态、无路由守卫；直接访问数据源 URL 不检查能力。
3. 兼容跳转路由无条件指向数据源页面（需由统一守卫安全回退）。
4. 无统一能力快照/失效机制（身份切换、后端异常时无法区分「无功能」与「请求失败」）。

## 2. 能力发现契约（P1）

### 2.1 后端注册表

`backend/src/otakuneko_backend/features.py`（OtakuNeko Application 层，Harness Core/Host 不导入）：

```python
@dataclass(frozen=True, slots=True)
class FeatureDescriptor:
    id: str
    version: int = 1

class FeatureRegistry:
    def register(self, descriptor: FeatureDescriptor) -> None  # 重复 id → ValueError
    def unregister(self, feature_id: str) -> bool
    def has(self, feature_id: str) -> bool
    def descriptors(self) -> tuple[FeatureDescriptor, ...]      # 按 id 稳定排序
```

注册只发生在 `create_app()` 的路由装配分支内，与路由挂载同源：

```python
features = FeatureRegistry()
if enable_data_sources:
    routes.extend(create_dataset_routes(...))
    routes.extend(create_provider_routes(...))
    features.register(FeatureDescriptor(id=DATA_SOURCES_FEATURE_ID))
routes.extend(create_feature_routes(features))
app.state.features = features
```

- `create_app(..., enable_data_sources: bool = True)` 是模块装配开关（默认保持生产行为；为 `False` 时同时不挂载数据源 HTTP 路由、不注册 feature）。
- 业务服务仍由 `build_services()` 统一构造（内部 API / MCP 消费者共享），feature 描述的是**对外暴露的业务能力面**；lifespan 必要初始化失败时应用启动失败（现有策略），不会带着失败状态继续对外声明能力。
- 禁止依据 Bangumi 登录、Archive 下载、外部 API 可达性决定注册。

### 2.2 发现 API

```http
GET /api/v2/features
200 {"features": [{"id": "data_sources", "version": 1}]}
200 {"features": []}
```

- 无会话要求：只暴露功能标识与版本，不含凭据/内部配置，不触发外部探测；`Cache-Control: no-store`。
- 当前没有按身份的 feature ACL（注册表只有 id/version），因此不做身份过滤；**真实 API 的会话与 `catalog.manage` 授权保持不变**，功能发现不能替代授权。若未来出现按身份可见的功能，再在注册表外增加过滤策略，不预先抽象。
- 未知 id 由前端安全忽略；版本字段只保留扩展位，不做版本协商。

## 3. 前端能力状态契约（P2）

`frontend/src/stores/useFeatureStore.ts`（zustand，不持久化）：

```ts
type FeatureStatus = "idle" | "loading" | "ready" | "error";
snapshot: { features: FeatureDescriptor[]; ids: ReadonlySet<string>; backendKey: string } | null
load(): Promise<void>; refresh(): Promise<void>; reset(): void
hasFeature(id: string): boolean
```

- 单一状态源：页面不各自请求功能列表；`load()` 去重并发请求。
- 首次加载无快照：`hasFeature` 一律 false → 可选入口不渲染。
- 成功：以返回列表为准（空数组是「确实没有可选功能」）。
- 失败：同后端同身份已有成功快照 → 保留快照（`status:"error"`，`hasFeature` 继续可用）；无快照 → `status:"error"` 且不展示未确认功能；**不得把失败转成空列表**。
- 快照以 `backendKey`（当前 `window.location.origin`）标记；地址变化即丢弃旧快照。请求代际计数防止旧请求覆盖新状态。
- 刷新时机：应用初始化（`APPLayout`）、`IDENTITY_CHANGED_EVENT`（登录/登出，先清空再重取）、浏览器 `online` 事件；不做高频轮询。
- 身份/后端切换时先 `reset()` 再加载，避免旧身份快照泄漏到新身份。

## 4. 菜单与路由契约（P3）

- `SettingsSection` 增加可选 `feature?: string`；`data-sources` 标记 `feature: "data_sources"`。
- 隐藏规则：`feature` 未注册 → 从导航列表移除（不渲染置灰项、不渲染「未安装」卡片、不留空占位）；无 `feature` 的基础项保持现有 available/unavailable 行为。
- 路由守卫在 `SettingsShell`（所有 `/console` 路由的布局层）统一执行：命中 `feature` 路由且快照已确认该功能不存在 → `router.replace(SETTINGS_ROOT)`；快照未就绪 → 渲染现有空提示等待，不提前渲染页面；有可信快照但请求临时失败 → 不重定向。
- 兼容跳转路由（`/console/integrations/sources*` 等）不需要单独判断，跳转后由同一守卫安全回退。
- 前端路由保护不替代后端 API 授权。

## 5. 数据源三层契约（P4）

- 功能入口只看 `data_sources` feature；页面卡片只看 `/api/v2/catalog/providers` 返回的已注册 Provider；卡片内操作只看 Provider State（现有 `ProviderView.auth/resource/job/availability/actions` 契约不变）。
- 页面必须区分：模块不存在（入口隐藏）／Provider 列表为空（真实空状态）／未配置／未授权／未下载／连接异常／查询失败（错误 + 重试，或保留已有可信内容）。
- 不新增前端默认 Provider 列表、内置 Provider 无条件渲染或请求失败 fallback；`bangumi.public`/`bangumi.account`/`bangumi.archive` 均由后端注册后展示。
- `data_sources` 注册与 Media MCP 启用状态无关；Media MCP 只通过既有业务服务契约消费数据源。

## 6. 新增可选业务模块接入方式（最小示例）

1. 后端：在 `create_app()` 中为模块增加装配分支（挂载路由 + `features.register(FeatureDescriptor(id="<feature_id>"))`）；必要服务放入组合根；补充 `enable_<module>` 开关用于测试/部署。
2. 前端：在 `services/v2/` 增加模块 API client；在 `SettingsSection` 上写 `feature: "<feature_id>"` 并实现页面组件；路由放在 `/console` 下即可自动获得菜单过滤与守卫。
3. 测试：后端覆盖「装配 → feature 出现 / 不装配 → 不出现 + 路由 404」；前端覆盖「首次加载不显示 / 返回后显示 / 未返回隐藏 / 直接访问回退」。
4. 文档：在本文件第 2、4 节和 `ARCHITECTURE.md` 对应章节登记新 feature id。
