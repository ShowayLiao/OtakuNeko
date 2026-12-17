# 后端连接生命周期、身份感知能力发现与认证守卫：实施报告

状态：已完成（2026-11-25）。对应 P6–P9 连续实施任务；前置 P0–P5 见 `docs/reports/2026-11-25-feature-registry-implementation-report.md`，架构条目见 `ARCHITECTURE.md` §「后端连接生命周期、身份感知能力发现与认证守卫（P6–P9）」。

## 1. 结论

- 后端 `/healthz` 现在返回稳定的运行实例标识 `instance_id`，匿名、无副作用、`Cache-Control: no-store`；能力发现接口 `GET /api/v2/features` 在此基础上增加服务端计算的 `access`（`available` / `authentication_required` / `forbidden`）。Feature Registry 本身仍与请求身份无关。
- 前端新增统一 `useConnectionStore`（后端连接生命周期）、`useAuthStore`（应用身份唯一来源），并升级 `useFeatureStore` 为身份感知快照；`APPLayout` 只做编排，不承载业务状态。
- 数据源页面在未登录时显示登录引导而不是原始 401 错误页，且进入引导前不发送受保护业务请求；登录成功后更新身份、刷新能力快照并停留在原站内页面。
- 应用级 401 与第三方（Bangumi）授权错误、403、网络错误在契约与实现上分开；401 只在其对应的身份世代内生效。
- Harness Core / Harness Host 未新增任何连接、认证、Bangumi 或数据源概念。

## 2. 各阶段完成情况

### P6 统一后端连接生命周期

- 后端：`create_app` 在启动时生成 `instance_id = uuid4().hex`（不透明、非凭据、非用户身份），仅在进程生命期内稳定；`GET /healthz` 返回 `{"status":"ok","instance_id":...}` 且不缓存。`/readyz` 保持既有装配/数据库语义，不用于连接判断。
- 前端新增 `frontend/src/services/v2/health.ts`：严格校验响应形状（`status === "ok"` 且非空 `instance_id`），默认 4 秒超时，代理错误页/第三方服务不会被误判为后端。
- 前端新增 `frontend/src/stores/useConnectionStore.ts`：
  - 状态 `unknown` / `connecting` / `connected` / `disconnected`，快照含 `origin`、`instanceId`、`generation`、`lastSuccessfulCheckAt`；
  - 事件 `connected` / `disconnected` / `reconnected` / `backend_changed` / `backend_restarted`，同一状态重复成功不重复发布；一次恢复只发布一次；
  - 触发：应用初始化、浏览器 `online`、`NETWORK_FAILURE_EVENT`、页面重新可见（距上次检查超过健康间隔）、断连退避、手动 `check()`、连接正常期间每 45 秒低频检查；断连退避 1/2/4/8/16/30 秒；
  - 同一时刻最多一个在途检查，重复触发合并；`stop()` 清理计时器与订阅；旧请求结果不改变当前状态。
- 401/403/404/422、单个业务 500、模型/MCP/Bangumi 失败、用户取消、切换中止均不触发断连；仅网络层失败发布 `NETWORK_FAILURE_EVENT` 供连接管理器检查。

### P7 身份感知的能力发现

- `backend/src/otakuneko_backend/features.py`：
  - 新增 `FeatureAccess = "available" | "authentication_required" | "forbidden"`；
  - 新增 `FeatureAccessPolicy`：按 feature id 注册 resolver，重复注册抛 `ValueError`；无显式策略时安全默认（匿名 `authentication_required`、已认证 `forbidden`），不默认授予；
  - `create_feature_routes(..., access_policy=..., context_factory=...)` 输出 `{id, version, access}`，resolver 返回 `None` 的敏感功能直接省略，不暴露存在性。
- `backend/src/otakuneko_backend/http_api.py`：
  - 新增 `_optional_context`（可选会话上下文，匿名返回 `None`，无效/过期会话按匿名处理）；
  - 抽出 `_can_manage_data_sources`，供 `_dataset_context`、`mcp_owner_context` 与能力发现共用同一套本机 owner 判断，避免两套规则；
  - `_data_sources_access`：匿名 `authentication_required`，本机 owner 且无委托 `available`，其他身份 `forbidden`；
  - `data_sources` 注册与访问策略注册均在原有装配分支内完成。
- 访问状态只表示“能否进入该功能页面”，不表示功能内操作权限；Provider 与数据集 API 继续独立校验会话、scope 与资源 ACL。Bangumi 授权/下载/外部 API 状态不影响 `access`。

### P8 统一认证守卫与数据源登录引导

- 前端新增 `frontend/src/stores/useAuthStore.ts`：身份状态 `idle/checking/authenticated/unauthenticated/expired/error`，身份世代 `identityEpoch`；网络异常保持原身份并置 `error`（不退出登录）；首次身份建立不发身份变化事件（避免聊天页重复初始化），登录/退出/会话失效才发布一次；`handleUnauthorized` 先以 `me()` 复核，只有复核同样 401 才标记 `expired`，旧身份的迟到 401 在已建立新会话时被忽略；并发 401 合并为一次处理。
- `frontend/src/services/v2/http.ts` 新增 `NETWORK_FAILURE_EVENT` 与 `UNAUTHORIZED_EVENT`：仅非 `/auth/*` 的受保护请求 401 发布未授权事件；调用方主动 abort 不发布网络失败。
- 能力状态升级（`frontend/src/services/v2/features.ts`、`frontend/src/stores/useFeatureStore.ts`）：快照为 `{entries, byId, backendKey, instanceId, identityEpoch, stale}`；`hasFeature` / `getFeatureAccess` / `canAccessFeature` 分开；断连保留同后端同身份快照并置 `stale`，但 `canAccessFeature` 为 false；失败不转空列表，成功空列表是真实空状态；origin、实例、身份世代任一变化都使旧快照失效。
- 菜单（`frontend/src/features/Settings/nav.ts`）：可选入口仅在 `access` 为 `available` 或 `authentication_required` 时显示；`forbidden` 与缺失均隐藏。
- 页面守卫（`frontend/src/features/Settings/SettingsShell.tsx`）：
  - `available`：正常渲染页面；但只有 Auth Store 确认本机会话（`status === "authenticated"`）后才挂载页面内容，身份确认中显示“正在确认身份状态…”，避免在身份未确认时提前发送受保护请求；快照 `stale` 时显示“连接已中断，正在等待后端恢复…”，同样不挂载会发受保护请求的内容；
  - `authentication_required`：渲染 `frontend/src/features/Settings/FeatureLoginPrompt.tsx`（标题「登录后管理数据源」，说明「请先登录本机账户，以管理数据源及相关配置。」，按钮「登录」），不渲染数据源页面内容，因此不会提前发送受保护请求；
  - 确认缺失：显示“该功能当前不可用，正在返回设置首页…”并 `router.replace("/console")`；
  - `forbidden`：隐藏入口，直接访问时安全回到基础设置页；
  - 能力未确认：显示“正在确认功能可用性…”；查询失败且无快照时显示“暂时无法确认该功能是否可用”，不误判为模块不存在。
- 登录返回：`FeatureLoginPrompt` 复用 `LoginModal` 与真实本地登录流程；成功后 `refreshAfterSignIn()` 更新身份并递增 `identityEpoch`，随后刷新能力快照并重新执行守卫，页面停留在当前站内路径（无外部返回地址，无开放重定向，登录取消不改变页面状态）。
- `frontend/src/app/APPLayout.tsx` 仅编排：启动连接管理、确认身份、加载能力；订阅连接事件（断连标记 stale，重连/实例变化/地址变化刷新能力）、身份世代（重置并重新加载能力）与 `UNAUTHORIZED_EVENT`；卸载时清理订阅并停止连接轮询。
- `frontend/src/components/header/User.tsx` 改为消费 `useAuthStore` 展示身份与统计，登录/退出沿用真实流程；统计按 `identityEpoch` 归属，身份变化后旧统计不再显示。

### P9 生命周期联动、回归测试与架构收口

- 所有权：Connection Manager（可达性/实例/生命周期）、Auth Store（身份）、Feature Store（能力与访问状态）、Feature Access Policy（服务端策略）、Provider Registry/State（数据源业务状态）、Route Guard（页面进入与加载决策）、UI（渲染）分离；不存在合并全部职责的单一 Store。
- 初始化顺序：解析 origin → 确认连接与实例 → 确认身份 → 拉取当前身份能力快照 → 渲染入口 → 进入页面 → 守卫 → 加载业务数据；基础 UI 不等待全部完成。
- 断连：保留最近可信菜单快照并标记 stale，不退出登录、不伪造空 Provider 列表、不清除聊天/设置/用户数据；恢复后确认实例、必要时复核身份、刷新能力，仅刷新当前页面所需业务数据。
- 实例变化（同源新 `instance_id`）：发布 `backend_restarted`，旧快照立即失效，旧异步结果被世代隔离；重新确认身份与能力后更新菜单；若新实例不再装配当前功能，守卫安全返回基础设置页。本轮未改动 Agent Run 恢复、SSE 续传或 Journal 语义。
- 清理：删除了 `APPLayout` 中重复的 `online`/身份变化直接刷新能力的逻辑，统一由连接与身份订阅驱动；未发现其他页面存在独立健康检查轮询或重复 401 处理逻辑。

## 3. API 契约变化

```http
GET /healthz
200 {"status": "ok", "instance_id": "<opaque>"}
Cache-Control: no-store
（匿名；不返回身份、凭据、数据库路径；不探测外部服务）

GET /api/v2/features
200 {"features": [{"id": "data_sources", "version": 1, "access": "authentication_required"}]}
200 {"features": [{"id": "data_sources", "version": 1, "access": "available"}]}   # 已登录本机 owner
200 {"features": []}                                                              # 模块未装配
Cache-Control: no-store
（匿名可查询；access 由服务端验证后的会话计算；不跨身份共享缓存）
```

- 旧版仅 `id/version` 的响应属于同一 P0–P5 未提交实现，本轮同步升级前端类型，不保留把缺失 `access` 默认视为 `available` 的兼容逻辑。
- 数据源与 Provider 业务 API 的认证/权限未放宽：仍要求本机会话与既有 scope/ACL。

## 4. 连接生命周期状态与事件

- 状态：`unknown` → `connecting` → `connected` / `disconnected`；`disconnected` 经退避检查恢复为 `connected` 并发布 `reconnected`。
- 事件判定优先级（一次成功检查最多一个事件）：首次成功 `connected`；origin 变化 `backend_changed`；同源实例变化 `backend_restarted`；此前断连恢复 `reconnected`；否则不发事件。
- 健康检查正常间隔 45 秒、断连退避 1/2/4/8/16/30 秒、单次超时 4 秒；页面隐藏时暂停非必要轮询，恢复可见时按需立即检查。

## 5. 身份与快照隔离

- 能力快照键：`origin` + `instanceId` + `identityEpoch` + 请求世代；任一变化即丢弃旧快照并忽略迟到结果。
- 登录/退出/会话失效递增 `identityEpoch`，旧身份快照不会覆盖新身份；`401` 复核失败才失效会话，旧身份迟到的 401 不会清除新会话。
- 原始 token 不作为缓存键、日志或界面内容；能力快照只含功能 id、版本与访问状态。

## 6. 数据源登录引导实际效果

未登录直接访问 `/console/settings/data-sources` 或从菜单进入时，页面显示「登录后管理数据源」引导卡片与「登录」按钮，不再出现原始 401 错误提示；引导渲染期间不发起 Provider 列表等受保护请求。点击登录进入既有 `LoginModal`，成功后回到同一路径，身份与能力快照刷新后加载真实 Provider 列表；登录取消则停留在引导页。已确认无权限时入口隐藏，直接访问安全回到基础设置首页，不展示功能存在性。

## 7. 实际执行的测试与结果

| 检查 | 命令 | 结果 |
|---|---|---|
| 后端 Ruff | `uv run --locked python -m ruff check src/otakuneko_backend tests/backend/integration/test_features_http.py tests/backend/unit/test_feature_registry.py`（在 `backend/`） | PASS（All checks passed） |
| 后端 mypy | `uv run --locked python -m mypy --strict src/otakuneko_backend` | PASS（35 source files，no issues） |
| 后端功能测试 | `uv run --locked python -m pytest tests/backend/integration/test_features_http.py tests/backend/unit/test_feature_registry.py -q --basetemp=.artifacts/pytest-features -p no:cacheprovider` | PASS（22 passed） |
| 后端集成回归 | `uv run --locked python -m pytest tests/backend/integration -q --basetemp=.artifacts/pytest-p6int2 -p no:cacheprovider` | 467 passed，9 skipped（缺 PostgreSQL DSN），3 failed（均为既有未提交 Harness/Agent 工作的失败：`test_browser_agent_bangumi_tools::test_browser_agent_runs_bangumi_api_and_reviews_tool_end_to_end` 单独重跑通过，属全量顺序相关；`test_browser_agent_byok::test_execution_task_clears_its_inherited_credential_after_run` 与 `test_mcp_dynamic_agent_flow::test_registered_mcp_tool_runs_end_to_end_with_approval_and_persists` 在 P0–P5 阶段已单独重跑仍失败，与本任务无关）。 |
| 前端定向测试 | `pnpm vitest run src/components/header/User.test.tsx src/features/Settings/SettingsShell.test.tsx src/stores/useFeatureStore.test.ts src/stores/useAuthStore.test.ts src/stores/useConnectionStore.test.ts src/services/v2/health.test.ts`（在 `frontend/`） | PASS（6 files，55 tests） |
| 前端全量测试 | `pnpm vitest run` | PASS（41 files，385 tests） |
| 前端类型检查 | `pnpm typecheck` | PASS（末次运行无诊断；此前一次运行仅存在未跟踪 bench 文件的既有类型错误，最终未再出现） |
| 前端构建 | `pnpm build` | PASS（Next.js 16.1.x，23 routes） |
| 前端 lint | `pnpm exec eslint src` | PASS（0 errors，3 个既有 warning：`DataSourceDetailPage.tsx:142` 未使用变量、两处 `<img>`） |
| 浏览器 E2E（Playwright） | — | NOT RUN（本轮未执行真实浏览器场景） |
| 后端 acceptance 套件 | `uv run --locked python -m pytest tests/backend/integration tests/backend/acceptance ...` | NOT RUN（尝试并行运行 integration+acceptance，超过 50 分钟未完成，已中止；未获可信结论，不记为通过） |

## 8. 尚未解决的问题与适用限制

- `instance_id` 目前是单进程内标识；当前部署为单业务进程，符合语义。若改为多 Worker / 多实例共享同一 origin，必须使用部署级共享标识，否则会产生错误的重启判断。
- 访问策略目前只接入了 `data_sources`；其余功能仍是基础功能，不参与发现过滤。没有敏感功能需要“不可发现”处理，`None` 省略路径已实现但无真实使用方。
- 前端未引入统一的后端地址切换 UI；快照以 `window.location.origin` 键控，地址切换（整页导航）会自然失效，同页 origin 变更场景未实现。
- 模块运行时热插拔未建设；能力变化通过后端实例变化后的刷新被发现，`/healthz` 不宣称能发现同一实例内的模块变化。
- 浏览器端 E2E 场景 A–H 未执行；当前由组件/store 测试与后端集成测试覆盖关键分支，真实浏览器行为（点击登录、断网恢复、后端进程重启）仍需人工验收。
- 后端集成套件全量运行时仍有 3 个既有失败（不在本任务改动范围）：`test_browser_agent_bangumi_tools` 的失败与执行顺序相关，单独运行通过；`test_browser_agent_byok` 与 `test_mcp_dynamic_agent_flow` 在此前阶段单独重跑仍失败，属既有未提交 Harness/Agent 工作，本轮未修改。
- `pnpm lint` 仓库级命令仍会扫描 `.tmp/` 下既有生成文件并报错；`pnpm exec eslint src` 为干净结果，该问题与本任务无关。

## 9. 对既有架构的影响

- 后端：仅 Application 层新增注册表与策略；`harness_core` / `harness_host` 零改动、零新增依赖。数据源 API 的认证与权限语义未变化。
- 前端：新增两个 store 与一个 health 服务；`APPLayout` 由“直接刷新能力”改为“订阅连接与身份事件”；`User.tsx` 由本地身份状态改为消费 Auth Store。既有聊天、MCP、数据源页面行为通过全量测试回归。
- 未改变 Agent Run 恢复、SSE、Journal、Provider 注册或数据集生命周期语义。

## 10. 其他业务模块的接入方式

1. 后端在装配模块路由的同一分支注册 Feature，并在 `FeatureAccessPolicy` 注册访问 resolver（无策略时安全默认为匿名 `authentication_required` / 已认证 `forbidden`，不会默认放行）。
2. 前端在 `nav.ts` 的 section 上声明 `feature: "<id>"`，页面组件复用 `SettingsShell` 守卫；不要新增独立探测或平行能力 store。
3. 页面进入前按“快照适用 → 功能存在 → 身份确认 → access 允许”顺序检查；需要登录时复用 `FeatureLoginPrompt`/`LoginModal`，需要数据时再加载业务 API。
4. Provider 类模块的卡片仍由 Provider Registry 返回结果渲染，Provider 状态只决定卡片内操作。
