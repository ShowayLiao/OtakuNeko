# P0 阶段报告：架构契约与回归测试基线

日期：2026-11-24
工作区：`.`，分支 `refactor/unified-tool-registration`
依据：`docs/reports/data-source-independence-architecture-audit.md`、本阶段实施计划（用户下发 P0—P6 计划）
产出契约：`docs/plans/data-source-independence-implementation-contract.md`

---

## 1. 本阶段目标

1. 以最新工作区核对审计报告的静态结论，不把报告中的代码位置与现状判断视为永久事实。
2. 把目标架构契约固化为工程文档（业务服务所有权、Media MCP 边界、Provider/Source/账号/数据集关系、状态语义、动态配置、权限隔离、自描述契约、检索策略、内部调用安全、API 兼容性）。
3. 对审计指出的 10 个缺陷建立可复现的测试证据（本阶段先登记，随 P1—P5 逐项修复）。
4. 建立 Harness / Backend / Frontend / SQLite / PostgreSQL 各测试入口的真实基线。

## 2. 实际完成内容

- 完成工作区核对：确认 `composition.build_services()` 是唯一业务组合根；`http_api.create_app` 持有 lifespan 恢复逻辑（`load_active()`→`recover()`）；`otakuneko_backend/mcp/server.py::_serve()` 在未注入依赖时**仍**调用 `build_services()`（生产路径重复构造业务运行状态）。
- 确认数据源 HTTP API（`provider_api.py`/`dataset_api.py`）、`ProviderManager`、`ArchiveDatasetService`、`ProviderRegistry` 已存在且 HTTP API 已独立于 MCP；审计结论与本轮计划一致，无需重新建设 Media Catalog / Provider / Media MCP。
- 确认 10 个待修复缺陷在当前工作区仍可定位（详见 §5 与契约 §12.2），并记录了对应代码事实来源。
- 新增 `docs/plans/data-source-independence-implementation-contract.md`，将 P0—P6 的核心契约、状态语义、配置优先级、快照发布流程、Dataset 生命周期、账户授权边界、内部调用身份模型、检索策略与文件所有权固化为文档。
- 建立并记录测试基线（§7）。基线暴露了一个既有事实：默认 `pytest` 只覆盖 `tests/harness`，业务测试需显式指定目录，与审计报告一致。
- 本阶段未修改业务代码（仅新增文档），不引入新架构层次。

## 3. 修改文件及主要职责变化

| 文件 | 变化 |
|---|---|
| `docs/plans/data-source-independence-implementation-contract.md` | 新增。目标架构契约与施工文件所有权，作为 P1—P6 的权威契约。 |
| `docs/reports/data-source-p0-contract-baseline.md` | 新增。本阶段记录。 |

无生产代码变更。

## 4. 复用的现有实现

- `otakuneko_backend/composition.py::build_services()`（唯一组合根，28 个服务字段）。
- `otakuneko_backend/http_api.py` 的 `_context` / `_dataset_context`（会话 + 本地 owner 的 `catalog.manage` 授予）与 lifespan 恢复。
- `otakuneko_backend/provider_api.py`、`dataset_api.py`（数据源与数据集 HTTP API）。
- `otakuneko_services/provider_management.py::ProviderManager`（管理视图，待 P2 改为真实状态）。
- `otakuneko_services/archive_datasets.py::ArchiveDatasetService`（下载/校验/索引/激活，待 P3 完善生命周期与卸载）。
- `otakuneko_infrastructure/provider_registry.py::ProviderRegistry/build_registry`（待 P2 支持 Source 级独立启停与运行期快照）。
- `otakuneko_backend/mcp/internal_identity.py`（`mint_internal_token` / `InternalHarnessTokenVerifier`，业务→MCP 方向已在 `_build_mcp_catalog` 使用，可复用于 P1 内部调用）。
- `backend/scripts/check_backend.py`（既有业务门禁驱动，含 JUnit 报告解析与 `skipped/not executed` 检查）。

## 5. 新增或修改的契约

新增 `docs/plans/data-source-independence-implementation-contract.md`，关键条款：

1. 业务后端是唯一运行状态所有者；Media MCP 不得在生产路径构造 BackendServices。
2. Provider 身份命名空间不变（`provider_id=bangumi`），`bangumi.api` / `bangumi.archive` 独立注册与启停；外部身份 `(provider_id, entity_type, external_id)`。
3. 状态词汇 `registered/enabled/configured/installed/active/authorized/available/job` 各自的唯一事实来源；禁止恒 true 字段。
4. `source_settings` 持久化 + 配置优先级 + 不可变 Registry 快照发布（校验→持久化→原子发布）。
5. Dataset 生命周期、旁路更新、Reader 租约、卸载顺序与业务数据隔离。
6. 账户凭据加密存储与 OAuth 授权状态语义；公共检索与账户授权解耦。
7. Media MCP 内部调用：`Authorization` 转发调用者凭据 + `X-Otakuneko-Service` 服务身份，业务后端独立验证两者，不信任请求体身份字段。
8. `DataSourceView` 自描述契约与统一能力词汇（`media_lookup`/`dataset_manage`/`account_connector`）。
9. 检索策略语义，`offline_only` 必须允许 Archive 且禁止在线请求。
10. API 兼容性：路由与 `ProviderView` 字段只增不改；不改历史迁移。

## 6. 数据库迁移情况

本阶段未新增迁移。核对结果：

- SQLite：`0001`—`0014`（`0014_mcp_dynamic_registration.sql` 最新；`0007_catalog_recent_search.sql` 仅 SQLite 有）。
- PostgreSQL：`0001`—`0013`（`0013_mcp_dynamic_registration.sql` 最新）。
- 迁移器要求版本连续且 checksum 固定（`repository_sets.py`），两库需同步演进。
- 后续规划编号：P2 `sqlite/0015` + `postgresql/0014`（source_settings）；P4 `sqlite/0016` + `postgresql/0015`（account credentials）。

## 7. 测试命令及真实结果

所有 Python 命令在 `backend/` 下执行，使用 `backend/.venv`（Python 3.13.5）。因沙箱无法写默认 uv 缓存，设置 `UV_CACHE_DIR` 到工作区：

```powershell
$env:UV_CACHE_DIR="$PWD\.artifacts\uvcache"
```

### 7.1 Backend 业务测试（基线，先行于所有实施修改）

```powershell
uv run --locked python -m pytest tests/backend/unit tests/backend/contracts tests/backend/integration `
  tests/backend/security tests/backend/architecture -q --disable-warnings -p no:cacheprovider `
  --basetemp=.artifacts/baseline/tmp --junitxml=.artifacts/baseline/backend.xml
```

结果：**975 passed, 15 skipped, 1 warning, 330.68s, exit 0**。
15 个 skip 全部为 `OTAKUNEKO_TEST_POSTGRES_DSN is not configured; real PostgreSQL is unavailable`。

### 7.2 Harness 测试（默认 pytest testpaths）

```powershell
uv run --locked python -m pytest tests/harness -q --disable-warnings -p no:cacheprovider
```

结果：**21 failed, 1278 passed, 4 skipped, 108.63s, exit 1**。

失败集中在既有未提交重构的 Harness 用例（与本实施计划无关，未修复、未跳过）：

```text
tests/harness/acceptance/test_model_faults_p1.py        (6)
tests/harness/acceptance/test_model_host_p1.py           (3)
tests/harness/acceptance/test_model_remaining_p0.py      (3)
tests/harness/acceptance/test_model_tools_p0.py          (1)
tests/harness/integration/test_batch09_streaming.py      (1)
tests/harness/integration/test_batch12_mcp_read.py       (5)
```

抽查 `test_business_mcp_executor_forwards_media_search_cursor`：`ToolResult.status == FAILED`（非沙箱错误），属当前工作区 Harness 重构的既有缺陷，不作为本阶段阻塞项，但作为 P6.6 的对比基线记录。

### 7.3 Frontend 基线

- `cd frontend; pnpm typecheck` → **PASS**（`tsc --noEmit` 无输出）。
- `cd frontend; pnpm test`（vitest）→ **NOT RUN（环境限制）**：沙箱下 vite `optimizeSafeRealPathSync` 调用 `execFile` 报 `spawn EPERM`（Windows 管道/子进程沙箱边界，非代码缺陷）。需放宽沙箱后重跑，P6.6 必须给出真实结果。

### 7.4 数据库迁移基线

- SQLite：空库初始化与旧库升级由业务测试覆盖（通过）。
- PostgreSQL：本环境无实例、无 `OTAKUNEKO_TEST_POSTGRES_DSN`，15 个相关用例 skip。**不得**宣称 PostgreSQL 运行时验证通过；P6.4 需明确记录该限制。

## 8. 安全与并发处理

本阶段为只读核对与文档，不涉及生产行为变更。已将下列安全/并发要求写入契约，作为后续阶段的验收条件：

- 内部业务接口的服务身份与用户身份分离、不信任请求体身份字段（P1）。
- Source 配置写入仅限本地 owner、`catalog.manage`（P2）。
- 后台任务作用域校验（P3）。
- Archive 下载 URL/重定向/ZIP/删除路径安全（P3）。
- OAuth state/防重放/凭据加密与脱敏（P4）。
- Reader 并发安全与卸载竞态（P3）。
- 配置更新 revision CAS 与原子快照发布（P2）。

## 9. 兼容性影响

- 本阶段无代码变更，无兼容性影响。
- 契约明确要求：保留现有 `/api/v2/catalog/providers*`、`/datasets*`、`/jobs*` 路由与 `ProviderView` 字段；旧前端路由提供兼容跳转；MCP 十个工具的名称/schema/只读属性/结果信封不变；不修改历史迁移。

## 10. 尚未解决的问题

1. 前端 vitest 基线受沙箱限制未取得，需要在放宽沙箱后补测。
2. PostgreSQL 运行时验证缺失（无实例/无 DSN），P6.4 只能做到迁移文件静态一致 + SQLite 实测。
3. Harness 套件 21 个既有失败属工作区未提交重构，是否在 P6.6 前修复由 Lead 决定（本轮不改 Harness Core 业务边界，仅记录）。
4. 审计提出的 10 个缺陷已在契约中登记，尚未修复（P1—P4 逐项处理）。
5. Archive 默认发布渠道的真实可用性需要在 P3 联网核实，若环境无外网则只能给出可配置发现机制与错误码，不能伪造默认地址。

## 11. 是否达到阶段退出条件

| 退出条件 | 状态 |
|---|---|
| 目标架构契约已形成 | 达成（`data-source-independence-implementation-contract.md`） |
| 现有问题有代码或测试证据支持 | 达成（契约 §12.2 逐条对应代码事实；P1—P4 将补复现测试） |
| 明确可复用模块 | 达成（契约 §4、§12.3 与本文 §4） |
| 建立各测试套件基线 | Backend/Harness/SQLite 达成；Frontend vitest 受环境限制未取得；PostgreSQL 未配置 |
| 未引入无必要新架构层次 | 达成（仅新增文档） |

结论：**P0 达成并进入 P1**；Frontend vitest 与 PostgreSQL 运行时基线作为显式未验证项带入 P6。
