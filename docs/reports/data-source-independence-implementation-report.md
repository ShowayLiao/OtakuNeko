# 数据源独立化与业务状态收敛：最终实施报告

状态：完成（P0–P6 全部阶段退出条件达成；环境限制项已如实标注）
日期：2026-11-24
权威契约：`docs/plans/data-source-independence-implementation-contract.md`
阶段证据：`docs/reports/data-source-p0-contract-baseline.md` … `docs/reports/data-source-p6-system-acceptance.md`

---

## 0. 摘要

本轮不是重建 Media Catalog / Provider / Media MCP，而是在既有架构上完成三件事：

1. **业务运行状态收敛到唯一所有者**：数据源注册与配置、启停、有效 Registry 快照、Archive 激活状态与 Reader 生命周期、数据集任务、账户凭据与授权、Catalog/Library 服务，全部由业务 HTTP 进程（`composition.build_services` 组合根）持有。Media MCP 退化为独立进程中的只读协议适配层。
2. **数据源管理独立化**：数据源管理页面从「插件与 MCP」迁入自定义设置的「数据与服务」分组；Provider 与 Source 分离（`provider_id=bangumi`，`source_id=bangumi.api` / `bangumi.archive`），独立注册、独立配置、独立启停，同时共享同一作品身份命名空间。
3. **功能闭环**：Archive 开箱发现/下载/校验/索引构建/激活/更新/卸载；纯离线检索→详情→物化→收藏闭环；OAuth 授权→加密凭据→收藏拉取→差异确认；原生 Bangumi 工具不再绕过数据源策略。

结果：**backend 全量业务套件 1081 passed / 25 skipped，0 failed**；前端 typecheck / lint / build / vitest（318 用例）通过；Harness 无本轮引入的回归（10 failed 全为既有工作区重构问题，且少于 P0 基线 21 failed）。PostgreSQL 运行时与真实外部账户/真实 450MB 下载按环境限制标注为未验证。

---

## 1. 阶段结果

| 阶段 | 结果 | 报告 |
|---|---|---|
| P0 契约与基线 | 完成：契约文档 + 10 项缺陷回归测试 + 各套件基线 | `data-source-p0-contract-baseline.md` |
| P1 业务状态与 MCP 接入 | 完成：`/internal/v1` 受信内部 API、Media MCP 薄客户端、10 工具契约兼容 | `data-source-p1-business-state-ownership.md` |
| P2 数据源注册与动态配置 | 完成：`source_settings` 持久化 + Registry 快照原子发布 + 管理 API 真实投影 | `data-source-p2-source-management.md` |
| P3 Archive 生命周期与离线闭环 | 完成：默认发布发现、lease reader、卸载、job 权限、offline_only 修正 | `data-source-p3-archive-lifecycle.md` |
| P4 账户授权与同步闭环 | 完成：AES-256-GCM 凭据库、OAuth 落库、免手填 token 拉取、刷新/撤销、状态展示 | `data-source-p4-account-authorization.md` |
| P5 工具与前端收敛 | 完成：数据源设置一级入口、页面真实自描述渲染、旧路由兼容跳转、MCP 页面去管理职责 | `data-source-p5-tool-ui-convergence.md` |
| P6 系统验收与收尾 | 完成：能力矩阵、多消费者一致性、迁移冒烟、全量回归、文档 | `data-source-p6-system-acceptance.md` |

---

## 2. 真实架构（实施后）

```text
┌──────────────────────────── Frontend (Next.js) ────────────────────────────┐
│ /console/settings/data-sources[/{id}]   /console/settings/accounts          │
│   services/v2/providers.ts · datasets.ts  ← ProviderView 自描述渲染         │
└───────────────────────────────────┬───────────────────────────────────────┘
                                    │ HTTPS + session cookie (CSRF/同源/幂等)
┌───────────────────────────────────▼───────────────────────────────────────┐
│ Business Backend Process (uvicorn, :18000)                                 │
│  http_api.create_app → composition.build_services  ◀── 唯一组合根/状态所有者 │
│   ├─ Public API      /api/v2/catalog/*, /api/v2/library/*,                 │
│   │                  /api/v2/catalog/providers/*, /api/v2/catalog/datasets/*│
│   │                  /api/v2/account-bindings/*, /api/v2/auth/bangumi/*     │
│   ├─ Internal API    /internal/v1/*  (11 只读端点；服务身份+调用者身份双层)  │
│   └─ Services: CatalogService · LibraryService · LibraryQueryService        │
│                 MediaReadService · ProgressService · AccountSyncService     │
│                 ArchiveDatasetService · SourceSettingsService               │
│                 ProviderManager · BusinessJobService                        │
│        Registry: ProviderRegistryHolder ──snapshot──▶ ProviderRegistry      │
│        Datasets: ArchiveIndexLookup(lease) ─▶ ArchiveIndexReader            │
│        Creds:    AccountCredentialStore(AES-256-GCM)                        │
│        DB:       SQLite / PostgreSQL (migrations 0001..0016 / 0001..0015)    │
└───────────▲───────────────────────────────┬───────────────────────────────┘
            │ 受信内部 HTTP（Bearer 透传 + X-Otakuneko-Service）│
┌───────────┴───────────────────┐            │ Provider adapters (outbound)
│ Media MCP Process (:8001/mcp) │            ▼
│  mcp SDK · 10 read-only tools │      bangumi.api (HTTPS, bgm.tv)
│  resources: ui/manifest,      │      archive release discovery
│             media/providers   │        (raw.githubusercontent.com)
│  RemoteMediaReads ────────────┘      OAuth: bgm.tv token endpoint
│  生产路径不构造 BackendServices        (仅授权/同步时)
└───────────────────────────────┘
            ▲
            │ MCP (streamable HTTP)
   Agent / Harness Core（业务无关；工具发现与执行器不变）
```

关键依赖方向（与契约一致，无反向依赖）：

- Frontend → Public Business API → Business Services。
- Agent → Media MCP → Trusted Internal Business API → Business Services。
- Business Services → Provider Registry → Provider Adapters → Repositories / Dataset Infrastructure。
- 业务服务不导入 `mcp`、`harness_*`；Media MCP 不导入 ORM/Repository，也不构造业务服务（business catalog 模式）。

---

## 3. 主要调用链

### 3.1 前端检索（含 Archive/在线源）

```text
GET /api/v2/catalog/search?query=…&policy=local_preferred
 → _context（session cookie → ServiceRequestContext）
 → CatalogService.search(context, CatalogSearchRequest)
     ├─ 本地 Catalog（SQLite/PG）匹配
     ├─ registry.enabled_sources(...) 取当前快照的启用源
     ├─ bangumi.api  → BangumiLookup.search（在线）
     └─ bangumi.archive → ArchiveIndexLookup.acquire() → FTS 查询 → release()
 → 去重 / confirmed|candidate / partial / queried_sources / skipped_sources
 → JSON
```

### 3.2 Agent 媒体工具（经 Media MCP）

```text
Agent tool call → MCP tools/call (media_search)
 → SafeMCPServer（token 验证：内部 harness token 或 OAuth introspection）
 → MCPReadTools.media_search → RemoteMediaReads
 → BusinessApiClient（连接池 + 超时；Authorization: Bearer <caller>，
                     X-Otakuneko-Service: mint_internal_token(服务身份)）
 → POST /internal/v1/catalog/search
     ├─ 校验服务身份（principal 必须 == otakuneko-media-mcp）
     ├─ 独立校验调用者 bearer → MCPIdentityMapper.context_for(token)
     └─ MediaReadService.search(context, …) → CatalogService.search
 → {ok:true,data:…} → MCP 侧 32KB 裁剪 → 工具结果
```

### 3.3 数据源启停（无需重启）

```text
POST /api/v2/catalog/providers/bangumi.api/actions/disable {expected_revision}
 → provider_api（require_scope catalog.manage，仅本地 owner）
 → ProviderManager.perform_action → SourceSettingsService.update
     读当前 → CAS 预检 → Schema 校验 → 构建新 ProviderRegistry 快照
     → 单条 SQL CAS 持久化 source_settings → holder.publish（原子替换）
 → 后续查询立即使用新快照；在途查询在旧不可变快照上结束
```

### 3.4 Archive 安装/激活/卸载

```text
POST /api/v2/catalog/providers/bangumi.archive/actions/download
 → ArchiveDatasetService.install → BusinessJobService（202 + job_id）
   发现 aux/latest.json → 下载（HTTPS/可信主机/大小上限）→ sha256 校验
   → 解压校验（路径穿越/炸弹）→ 流式构建 FTS 索引到 .build-* → os.replace
 → 状态 waiting_activation
POST …/actions/import → activate → CatalogDatasetRepository.activate
   → ArchiveIndexLookup.set_active（旧 reader 标记 retired，等待在途查询结束）
POST /api/v2/catalog/datasets/uninstall {mode: deactivate|delete_version|delete_all}
   → 阻止新 acquire → 解除 active 指针 → wait_idle → 释放 reader → 清理受管目录
```

### 3.5 Bangumi OAuth → 收藏拉取

```text
POST /api/v2/auth/bangumi/start → authorization_url（state 绑定 principal/tenant/session）
GET  /api/v2/auth/bangumi/callback?code&state
 → BangumiOAuthFlow.complete（state 校验 + code 防重放 + 单次换取 token）
 → AccountSyncService.register_binding(authorization=AccountCredential)
     → 同一事务：AccountCredentialStore.save（AES-256-GCM）→ create_active_binding(credential_ref)
POST /api/v2/account-bindings/{id}/snapshots  （无需 X-Provider-Credential）
 → 解析绑定 → vault 取凭据（过期且有 refresh_token → 按 binding 加锁刷新）
 → AccountConnector.read_collection_page → remote snapshot → 差异预览 → 用户确认合并
```

---

## 4. 最终交付 20 问

1. **数据源是否已经独立于 Media MCP？**
   是。数据源的注册、配置、启停、数据集生命周期、账户授权全部由业务后端持有与执行；前端通过 `/api/v2/catalog/providers/*`、`/api/v2/catalog/datasets/*` 管理；Media MCP 没有任何写端点，也不持有 Provider/数据集/凭据。

2. **Media MCP 是否仍然重复构造业务服务？**
   business catalog 生产路径已不构造：`_serve()` 在 `settings.catalog == "business"` 时只构造 `BusinessApiClient` + `RemoteMediaReads`（`test_mcp_production_path.py` 用 monkeypatch 断言 `build_services` 未被调用）。保留的唯一例外是 `catalog == "personal"` 的独立个人 MCP 形态，它在无注入时仍 `build_services`（既有行为，已列入遗留清单；不在本次数据源业务路径上）。

3. **当前业务运行状态由谁持有？**
   业务 HTTP 进程中的 `BackendServices`（组合根 `composition.build_services`）。其中 `ProviderRegistryHolder` 是有效 Registry 快照的唯一发布点，`SourceSettingsService` 是配置写入点，`ArchiveDatasetService`/`ArchiveIndexLookup` 是数据集与 reader 的唯一所有者，`AccountCredentialStore` 是凭据唯一存储。

4. **数据源配置是否能够动态生效？**
   是。写入路径「校验 → 构建快照 → CAS 持久化 → 原子发布」；查询使用不可变快照，在途查询不受影响；后续查询立即使用新状态；失败不产生 DB/运行时不一致。`test_data_source_switch.py` 验证免重启生效、重启恢复、stale revision → 409 `conflict`（带 `current_revision`）。

5. **Bangumi API 与 Archive 是否已经独立启停？**
   是。`bangumi.api` 与 `bangumi.archive` 各自有 `source_settings` 行、各自 enabled/configured/availability；禁用在线 API 不再移除 Archive 注册（P2.1 已删除 `_archive_source_registrations` 的 `bangumi_enabled` 门槛）；禁用 Archive 不影响在线 API。

6. **两者是否继续共享同一作品身份命名空间？**
   是。两者 `provider_id = bangumi`，作品身份仍是 `(provider_id, entity_type, external_id)`；同一作品经 API 或 Archive 得到同一 `media_id`（`media_external_refs` 去重）。

7. **Archive 是否能够开箱下载、安装、激活、更新和卸载？**
   是。默认发布发现为 `https://raw.githubusercontent.com/bangumi/Archive/master/aux/latest.json`（该 host 已加入可信主机，HTTPS-only），读取 asset 与 `sha256:` digest 并强制校验；用户只需点击「安装」。更新采用旁路构建（旧版本持续可用 → 新索引构建校验 → 发布 → 旧 reader 释放 → 清理），卸载支持 deactivate / delete_version / delete_all，且只清理受管数据目录。

8. **纯离线模式能否完成检索、详情及收藏闭环？**
   能。`offline_only` 只禁止在线网络、保留本地 Catalog 与离线 Source；`CatalogService` 三处详情获取已改为 Source 感知，不再隐式调用在线 Provider。`test_offline_catalog_loop.py` 用「任何联网即抛错」的客户端证明：Archive-only 时搜索 → 候选 → 物化 → 收藏（含评分/备注）→ 详情全部成功。

9. **Archive 更新与卸载是否具备并发安全性？**
   是（受控验证）。`ArchiveIndexLookup` 采用 lease + retired reader：新查询用新 active reader，被替换的旧 reader 等待在途查询结束后释放，不在检索期间持全局写锁；卸载先阻止新 acquire、解除指针、`wait_idle` 后释放/清理；Windows 下句柄未释放时保留 `pending_cleanup` 标记而非强删。

10. **OAuth 是否形成可持续使用的授权闭环？**
    是。`/api/v2/auth/bangumi/start` → 回调校验 state/code → 换取 token（保留 refresh_token）→ 加密入库并建立 binding。之后收藏拉取无需手动 token；过期时按 binding 加锁刷新并回写；刷新失败/被撤销 → `reauth_required`；解除绑定删除密文并将状态置 `revoked`；重启后授权仍可用。

11. **个人账户是否与公共数据源配置分离？**
    是。`_online_configured` 不再查询账户绑定（P2/P4 已解耦），公共 Bangumi API 检索不要求授权；账户连接器可用性只由 descriptor 能力 + connector 注册决定；关闭公共检索源不解除账户授权。绑定视图新增 `authorization_status ∈ {authorized, unauthorized, reauth_required, credential_unavailable, revoked}` 与 `credential_expires_at`。

12. **Agent 是否仍存在绕过统一数据源策略的工具路径？**
    已收口。命中 Catalog 的媒体能力统一经 Media MCP → 内部业务 API；原生 Bangumi 工具（`otakuneko.browser.bangumi-api` / `bangumi-reviews`）保留名称与 schema，但新增 `source_gate`，在能力匹配后、任何网络调用前检查当前 `bangumi.api` 源是否可用，禁用即返回 `provider_unavailable`。`test_bangumi_agent_tools`（73 passed）与 `test_data_source_switch` 的原生工具用例覆盖「运行中关闭数据源后工具立即失效」。

13. **前端是否拥有独立数据源管理入口？**
    是。自定义设置 →「数据与服务」→「数据源」(`/console/settings/data-sources`)、「账户与同步」(`/console/settings/accounts`)；与「插件与 MCP」并列。旧路由全部 302 兼容跳转。

14. **前端是否完全根据后端注册结果及能力描述渲染？**
    是。列表只渲染后端实际注册的 Source，无静态条目、无自造 Provider；按 `ProviderView` 的 `availability/actions/configuration_schema/resource/job/revision` 渲染；空列表显示真实空态，请求失败显示错误与重试；后端不支持的动作不渲染也不可执行；Archive 未安装显示安装入口，更新中明确「旧版本仍可用」。

15. **禁用 Media MCP 后所有确定性业务是否正常？**
    是。数据源管理、检索、收藏、进度、账户授权与同步全部在业务 HTTP 进程内完成，不依赖 MCP。只有「Agent 的 MCP 媒体工具」不可用，此时工具发现/执行返回真实错误；业务侧 `/readyz` 与 MCP 自身 `/healthz` 语义分离。

16. **是否保留了现有用户数据与媒体身份？**
    是。本轮迁移全部为新增表（`source_settings`、`account_credentials`），未修改任何历史迁移或 checksum，无数据重写；`media_items` / `media_external_refs` / `library_items` / `progress_records` / 评分评价 / 收藏历史 / 同步历史保持不变；媒体身份键未变。

17. **是否修改 Harness Core？**
    否。本轮未修改 `backend/src/harness_core`、`harness_application`、`harness_host`、`harness_adapters` 的任何文件（工作区中的 harness 改动早于本任务，属既有未提交重构，也是 P0 基线 21 failed 的来源）。Business wheel 仍可在无 `harness_*` 情况下导入（既有门禁保持）。

18. **哪些测试已实际执行并通过？**
    见 §5。核心：backend 全量业务套件 **1081 passed / 25 skipped / 0 failed**（425.02s）；前端 `pnpm typecheck` / `pnpm lint` / `pnpm build` / `pnpm test`（36 files / 318 tests）；`ruff check src tests/backend` 全绿；本轮改动文件的 `mypy --strict` 全绿；Harness **1303 passed / 10 failed / 4 skipped**，10 个失败与 P0 基线属于同一批既有模块（`test_batch12_mcp_read` ×5、`test_model_remaining_p0` ×3、`test_model_tools_p0` ×1、`test_batch09_streaming` ×1），本轮未新增。

19. **哪些能力因环境或外部服务限制尚未验证？**
    （a）PostgreSQL 运行时：无实例/DSN，迁移与测试均 skip，只验证了 SQLite 与两库迁移文件的语义对齐；（b）真实 Bangumi 账户 OAuth 与真实 bgm.tv 远端收藏读取：用可控 HTTP 替身验证，不做真实账户破坏性测试；（c）真实 450MB Archive 全量下载与索引构建时长：用本地构造的 ZIP 样本验证链路，未做外网全量下载；（d）Windows 上「reader 释放后删除文件」的极端时序仅通过 `pending_cleanup` 状态与单元测试覆盖，未做真实长时间并发压测。

20. **是否存在未完成的架构迁移或临时兼容路径？**
    存在且已记录：①personal catalog 模式的 Media MCP 仍可在无注入时 `build_services`（非数据源业务路径）；②`_last_test`（连接测试结果）进程内不持久化；③旧 Registry 快照的 httpx client 依赖 GC；④`OTAKUNEKO_BANGUMI_ENABLED` 仅作初始默认（已迁移语义，不是双事实来源）；⑤MCP 目录 API 读 `otakuneko://media/providers` 返回 404 `resource_not_declared`（有意收敛：该 Resource 仅供 Agent）；⑥前端 `DataSettings.tsx` 保留文件名但职责已收敛为账户与同步。以上均不构成第二条业务事实来源。

---

## 5. 测试结果（真实命令与数字）

环境：`backend/`，Python 3.13.5（`backend/.venv`），`uv 0.10.10`（`UV_CACHE_DIR=backend/.artifacts/uvcache`）；前端 `pnpm 10.15.1` / Node 与 `frontend/node_modules` 既有。

| 套件 | 命令 | 结果 |
|---|---|---|
| Backend 全量业务 | `uv run --locked python -m pytest tests/backend -q --disable-warnings -p no:cacheprovider -o faulthandler_timeout=240 --basetemp=.artifacts/p6final7/tmp` | **1081 passed, 25 skipped, 0 failed, 425.02s**（exit 0） |
| Backend 迁移 | `pytest tests/backend/migration` | 21 passed, 2 skipped（PG DSN 未配置） |
| 数据源动态启停 | `pytest tests/backend/integration/test_data_source_switch.py` | 3 passed |
| 多消费者一致性 | `pytest tests/backend/integration/test_data_source_consistency.py` | 1 passed |
| 内部业务 API | `pytest tests/backend/integration/test_internal_business_api.py` | 2 passed |
| MCP 生产路径 | `pytest tests/backend/integration/test_mcp_production_path.py` | 3 passed |
| 离线闭环 | `pytest tests/backend/integration/test_offline_catalog_loop.py` | 1 passed |
| 原生工具 gate | `pytest tests/backend/unit/test_bangumi_agent_tools.py` | 73 passed |
| 账户凭据闭环 | `pytest tests/backend/integration/test_account_credentials.py` | 8 passed |
| P4 回归批（16 文件） | `pytest tests/backend/…`（见 P4 报告 §7） | 200 passed, 2 skipped |
| Harness 回归 | `pytest tests/harness -q --basetemp=.artifacts/harness9/tmp`（清除代理环境变量） | 10 failed, 1303 passed, 4 skipped（失败集合与 P0 基线模块完全相同；基线 21 failed） |
| 前端类型 | `cd frontend; pnpm typecheck` | PASS |
| 前端 lint | `pnpm lint` | PASS（0 error，2 既有 warning） |
| 前端构建 | `pnpm build` | exit 0（路由含新设置页） |
| 前端单测 | `pnpm test` | 36 files / 318 tests passed |
| 静态检查 | `uv run --locked python -m ruff check src tests/backend` | All checks passed |
| 类型检查 | `mypy --strict <本轮改动文件>` | Success |

skip 明细：25 = 19 个 PostgreSQL DSN 未配置 + 6 个 performance 长跑默认跳过。

---

## 6. 安全与并发结论

- **内部接口身份**：服务身份（`x-otakuneko-service`，audience `otakuneko-internal-api`，TTL ≤60s，principal 必须为 `otakuneko-media-mcp`）+ 调用者身份（Bearer，由业务侧独立用内部 harness 或 OAuth introspection 校验）双层；用户/tenant 只来自验证后的上下文；`/internal/v1/*` 全为只读，无安装/卸载/配置/凭据能力。
- **权限**：数据源写入与数据集任务要求 `catalog.manage`，仅本地 owner 经 `_dataset_context` 获得；job 查询/取消按 tenant/owner 与任务作用域校验。
- **凭据**：AES-256-GCM 密文入库，主密钥在 env/`0600` 文件且不在同一记录；API/日志/MCP 结果均不含 token；撤销即删密文。
- **网络**：Archive HTTPS-only + 可信主机白名单 + 重定向上限 + 下载上限 + ZIP 安全检查；内部调用 `trust_env=False`、显式连接/读取超时、无无界重试、连接池复用。
- **并发**：Registry 不可变快照原子发布（同进程锁）；配置 CAS 单条 SQL；Archive lease reader；凭据刷新 per-binding 锁 + 锁内重读。

---

## 7. 未验证项与遗留限制（如实声明）

1. PostgreSQL 运行时未验证（迁移文件、仓库与测试已提供；执行记录为 skip）。
2. 真实 Bangumi OAuth / 真实远端收藏 / 真实 450MB Archive 下载未执行（可控替身 + 本地样本覆盖）。
3. personal catalog Media MCP 仍可 `build_services`（见 Q20）。
4. `_last_test` 不持久化；旧 Registry 快照 client 依赖 GC；跨进程多副本配置「最后写者胜」。
5. 工作区存在早期沙箱遗留的 ACL 受限目录 `backend/pytest-of-<USER>`，无法在不提权情况下删除；回归统一用显式 `--basetemp` 规避。
6. 全包 `mypy --strict src/otakuneko_services src/otakuneko_infrastructure src/otakuneko_backend` 仍有 22 个既有错误（工作区未提交重构遗留，集中于 `business_jobs.py`、`business_job_repository.py`、`archive_index.py`、`archive_dataset_repository.py` 等原有代码），本轮新增代码无 mypy 错误。

---

## 8. 结论

数据源管理已独立于 Media MCP：业务后端是唯一运行状态所有者，Media MCP 是只读协议适配层；Provider 与 Source 分离且保留同一作品身份命名空间；在线 API 与 Archive 独立启停、独立配置、独立生命周期；Archive 开箱可用并具备更新/卸载与 reader 并发安全；纯离线业务闭环打通；OAuth 与收藏同步形成免手填 token 的闭环且与公共检索解耦；前端拥有独立数据源/账户入口并完全按后端自描述渲染；Agent 不再有绕过数据源策略的工具路径；禁用 Media MCP 不影响确定性业务；用户数据与媒体身份完整保留；Harness Core 未被修改。

**交付判定：本轮目标达成。** 未验证项均为环境/外部服务限制，已在各阶段报告与本报告中明确标注，未以任何 Mock 数据源或伪造成功替代生产装配链路验证。
