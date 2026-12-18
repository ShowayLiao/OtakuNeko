# Agent 受控收藏外部候选（Media Collect v1）实施验收报告（ADR-0034）

- 状态：**已实现，离线定向验收通过**（2026-12-04）。真实外部 Provider 网络调用 **NOT RUN**（全部使用 fake provider / 本地测试库）；`scripts/check.py` 门禁 **NOT RUN**（当前 `batches.json` 无对应 Batch 条目，见 §4）。
- 依据：[ADR-0034](../adr/ADR-0034-agent-media-collect.md)、[Agent Media Collect Contract v1](../contracts/agent-media-collect-v1.md)、[MCP Contract](../compatibility/mcp-contract.md) §9.2/§10、[Service Contracts](../compatibility/service-contracts.md) §16.6/§16.8。
- 触发：用户实测 Agent 无法把只读平台搜索到的外部候选加入收藏；用户 2026-12-04 确认按 ADR-0034 实施（本报告不重复 ADR 的背景推导）。

## 1. 范围与前提

本工作包把既有 `MediaCollectionService.collect` 用例以第 13 个受控写工具 `library_collect` 暴露给 Agent：

```
外部身份 (provider, entity_type, external_id)   ← 只读平台搜索工具返回（如 bangumi_api）
  → CatalogService.materialize_external_ref(...)  # 服务端 Provider 查询 + 可信物化（只读物化）
  → LibraryService.add(media_id, 个人字段, request_key)  # 本地 Library 写入
  → CollectedMedia { media_id, library_item_id, reused_media, materialization, completeness, item }
```

约束与前提：

- capability `otakuneko.library_collect` / 1.0.0；grant `library.collect`（不属于 `USER_SCOPES`）；`internal_scope="library.collect"`；approval ref `library-collect-v1`；`WRITE` / `MEDIUM` / `NO_RETRY` / idempotency `REQUIRED` / `SERIAL` / 60s。
- 不新增物化器；不改 `materialize_external_ref` 的检索/仲裁/持久化规则；不改 `media_search` 本地只读语义；不改 HTTP `POST /api/v2/library/collect` 契约；不改数据库 schema、Run/Journal/审批模型；前端无改动。
- 发布顺序：Business SDK client 每次调用前比对完整 tool directory 与 input schema（fail-closed），Media MCP server 与 Harness adapter 必须同次发布；本工作树同时包含两端。
- 本会话后期用户把 DSH 审批策略改为“不询问”；这只影响开发态工具审批，`library_collect` 在应用内的 `WRITE` + `approval_policy_ref` 语义未改，但运行时“批准/拒绝”端到端路径未在本会话执行（见 §5）。

## 2. 环境

| 项 | 值 |
|---|---|
| 日期/时间 | 2026-12-04 13:30–14:30（Asia/Shanghai） |
| 解释器 | `backend/.venv/Scripts/python.exe`（Python 3.13.5） |
| `uv sync --locked` | exit 0（Resolved 55 packages in 0.85ms；Checked 52 packages） |
| pytest 临时目录 | 本机 `backend/pytest-of-<USER>`、`backend/.pytest_cache` ACL 不可访问（`WinError 5`）；全部 pytest 用 `--basetemp=.artifacts\pytest-tmpN -p no:cacheprovider` 绕行 |
| 数据库 | SQLite 测试临时库；PostgreSQL 相关契约测试因 `OTAKUNEKO_TEST_POSTGRES_DSN` 未配置 SKIP |
| 真实 Provider 网络 | **NOT RUN**（fake provider；未使用真实 Bangumi/TMDB 凭据） |
| 并发工作树 | 另一会话正在实施 Batch16（`catalog.py`、`provider_contracts.py`、`tmdb/*`、`http_api.py`、前端、`batches.json`）；本工作树混有双方未提交改动，未 commit |

## 3. 变更清单（工作树，未提交）

服务端业务层：

- `backend/src/otakuneko_services/contracts.py`：新增 `LIBRARY_COLLECT_SCOPE = "library.collect"`（与 `LIBRARY_ITEM_WRITE_SCOPE` 并列，不进 `USER_SCOPES`）。
- `backend/src/otakuneko_services/media_collection.py`：`collect(..., internal_scope: str | None = None)`，透传给 `library.add`。
- `backend/src/otakuneko_services/local_writes.py`：新增 `collect_library_item(...)`（传 `internal_scope=LIBRARY_COLLECT_SCOPE`，输出按 `library_add` 最小投影）；`__all__` 导出。

控制面（internal API / 授权）：

- `backend/src/otakuneko_backend/internal_api.py`：新增 `POST /internal/v1/library/collect`（受控参数解析与 `ServiceError` 映射）。
- `backend/src/otakuneko_backend/http_api.py`：内部路由 resolver 增加 `/library/collect → LIBRARY_COLLECT_SCOPE`（tool scope 校验 + write scope grant 映射）。

Media MCP 服务端：

- `backend/src/otakuneko_backend/mcp/write_tools.py`：`LibraryWrites.collect`、`library_collect` 工具注册（冻结描述、additive annotations）、业务码归一化 helper 与两处 `call_tool` 统一使用；`tags` 注解带 maxItems 32 / items maxLength 64，使 live schema 与 pinned wire schema 一致。
- `backend/src/otakuneko_backend/mcp/identity.py`：`WRITE_SCOPE_GRANTS` 增加 `library.collect → {library.read, library.write}`。
- `backend/src/otakuneko_backend/mcp/server.py`：`LocalLibraryWrites` 注入 `MediaCollectionService` 并实现 `collect`；生产 wiring 传入 `services.media_collection`。
- `backend/src/otakuneko_backend/mcp/business_client.py`：`RemoteLibraryWrites.collect` POST `/library/collect`，read timeout 60s。

Harness 适配层：

- `backend/src/harness_adapters/business/definitions.py`：`LIBRARY_COLLECT_CAPABILITY_ID`、`_sync_capability` 定义（WRITE/MEDIUM/60s/approval `library-collect-v1`/64KiB）、wire schema pair、`TOOL_NAME_BY_CAPABILITY`、`__all__`；`MEDIA_MCP_CAPABILITIES` 变为 25（13 writes）。
- `backend/src/harness_adapters/business/identity_mapping.py`：`otakuneko.library_collect → library.collect`。

测试与 fixture：

- 新增 `backend/tests/harness/fixtures/contracts/agent_media_collect_v1.json`。
- 新增 `backend/tests/harness/contracts/test_agent_media_collect.py`（目录/元数据/审批策略、schema、错误码映射）。
- 扩展 `backend/tests/harness/contracts/test_batch12_mcp.py`（grant 映射与缺 grant 拒绝）。
- 扩展 `backend/tests/backend/integration/test_internal_local_writes.py`（`POST /internal/v1/library/collect`：materialize→collect、重放、参数校验、缺写入 grant 拒绝）。
- 扩展 `backend/tests/backend/integration/test_media_collection.py`（`internal_scope` + 无 session 的 internal identity 重放入库）。
- `backend/tests/backend/integration/test_browser_agent_media_tools.py`：显式装配写工具，验证 live MCP directory 与 pinned schema（含 `library_collect`）一致。

文档：

- `docs/contracts/agent-media-collect-v1.md`：实现状态【planned】→【implemented】，补充实现与验收记录及变更记录。
- `docs/adr/ADR-0034-agent-media-collect.md`：状态补充 Implemented，适配层清单标注已实现，验收条款指向本报告。
- `docs/compatibility/mcp-contract.md`、`docs/compatibility/service-contracts.md`：2026-12-01 已按 25 tools/13 writes/`library.collect` 修订，本次核对无需再改。

## 4. 验收命令与结果

以下命令均在 `backend/` 执行；pytest 均带显式 basetemp。

| # | 命令 | 退出码 | 结果 | 证据/备注 |
|---|---|---|---|---|
| 1 | `uv sync --locked` | 0 | PASS | Resolved 55 packages in 0.85ms |
| 2 | `uv run --locked python -c "import sys; print(sys.executable)"` | 0 | PASS | `backend\.venv\Scripts\python.exe`，Python 3.13.5 |
| 3 | `pytest tests/backend/integration/test_browser_agent_media_tools.py tests/harness/contracts/test_agent_media_collect.py tests/harness/contracts/test_batch12_mcp.py tests/backend/integration/test_media_collection.py tests/backend/integration/test_internal_local_writes.py -q --basetemp=.artifacts\pytest-tmp7 -p no:cacheprovider` | 0 | PASS | **26 passed, 1 warning**（15.37s） |
| 4 | 较广回归：`pytest tests/harness/contracts tests/backend/contracts tests/backend/integration/{test_media_collection,test_internal_local_writes,test_browser_agent_media_tools,test_mcp_internal_harness,test_mcp_production_path,test_mcp_directory_api}.py tests/backend/unit/{test_mcp_transport_policy,test_local_write_reconciliation}.py -q --basetemp=.artifacts\pytest-tmp8 -p no:cacheprovider` | 1 | FAIL（全局既有失败 1 项） | **896 passed / 9 skipped / 1 failed**（98.17s）；唯一失败见下，与 collect 无关 |
| 5 | `uv run --locked python -m ruff check src tests` | 0 | PASS | 首轮报 2 个本次新增 import 的 I001（`mcp/identity.py`、`mcp/server.py`），`ruff --fix` 后 All checks passed |
| 6 | `uv run --locked python -m mypy src` | 1 | FAIL（既有基线） | **24 errors in 9 files**，均不在 ADR-0034 改动文件内（`repositories.py`、`business_job_repository.py`、`archive_dataset_repository.py`、`repository_sets.py`、`archive_index.py`、`catalog.py`（并行 Batch16 未提交改动）、`business_jobs.py`、`archive_datasets.py`、`interest_foundation.py`） |
| 7 | Schema pinning 核对脚本：构建 `SafeMCPServer` + `register_write_tools`，`list_tools()` 与 `WIRE_INPUT_SCHEMAS_BY_CAPABILITY` 逐项投影比对 | 0 | PASS | 修复 `library_collect.tags` 约束差异后 **无 MISMATCH**；只读/同步工具未注册属脚本预期 |
| 8 | `uv run --locked python scripts/check.py --batch <Batch>` | — | NOT RUN | `batches.json` 当前止于 Batch15，无 Batch16 条目（该文件在另一会话写域） |
| 9 | 真实 Provider smoke（Bangumi 候选搜索→collect） | — | NOT RUN | 离线验收，不因缺少在线 smoke 判离线实现失败 |

第 4 行唯一失败归因（既有工作树漂移，非本工作包引入）：

- `tests/backend/contracts/test_user_settings.py::test_agent_mcp_toggle_updates_only_the_selected_first_party_service`：其他会话在本工作树未提交的 `backend/src/otakuneko_services/settings.py` 中把 `agent_mcp_services` 默认值从 2 个服务扩为 4 个（新增 `otakuneko-personal`、`otakuneko-tmdb`），而该已提交测试仍断言 2 项。失败断言差异为 `{'otakuneko-personal': True, 'otakuneko-tmdb': False}` 多出，与 `library_collect` 无关；未改动该测试，记录为非阻塞建议。

## 5. 契约覆盖对照

| 契约要求 | 覆盖情况 |
|---|---|
| 目录 25 tools / 13 writes、capability id/version、timeout、approval ref、grant、input_bounds、approval 必须 | 已覆盖：`test_agent_media_collect.py::test_catalog_exposes_collect_as_the_thirteenth_controlled_write` |
| 输入 schema 校验、默认值、禁止额外字段、输出 envelope 校验 | 已覆盖：同文件 schema 测试（`additionalProperties=False`、`status` 默认、required 四字段） |
| 业务/服务错误码 → 稳定写工具码、未知码 → `internal_error` | 已覆盖：同文件错误归一化测试；in-process 与 remote 共用同一归一化 helper |
| grant 映射 `otakuneko.library_collect → library.collect`；缺 grant 拒绝 | 已覆盖：`test_batch12_mcp.py`（映射成功 + 缺 grant `permission_denied`） |
| internal route `POST /internal/v1/library/collect` + `internal_scope` 校验与重放 | 已覆盖：`test_internal_local_writes.py::test_library_collect_route_materializes_and_collects`；`test_media_collection.py` 的 internal identity 重放测试 |
| live MCP tool directory 与 Harness pinned schema 一致（含第 13 个写工具） | 已覆盖：`test_browser_agent_media_tools.py`（`server_schema_changed` 回归防护） |
| 运行时审批批准/拒绝（无 Provider 查询、无写入、不可自批） | **NOT RUN**：本会话审批策略被关闭；审批策略代码（`requires_human_approval` + Core 既有机制）未改，属既有通用能力 |
| 跨 tenant/owner 拒绝、输出字段最小投影、日志不含 Provider 细节 | **NOT RUN**（定向）；沿用既有 Library/Service 权限与 `library_item_payload` 共享投影，未新增旁路 |
| 并发同外部身份唯一 media（SERIAL/物化幂等） | **NOT RUN**（无并发测试）；复用既有 `materialize_external_ref` 与 idempotency receipts 语义 |
| 真实 Provider 物化/网络错误 smoke | **NOT RUN**（离线约定） |

## 6. 已知风险与限制

1. **工作树混合**：本工作树同时含另一会话 Batch16 的未提交改动（`catalog.py`、`provider_contracts.py`、`tmdb/*`、`http_api.py`、前端、`batches.json`）。本报告只对 ADR-0034 写域负责；提交前需按写域隔离审阅，不能把整树当一个批次提交。
2. **mypy 基线失败**：`mypy src` 24 个既有错误（含并行会话未提交的 `catalog.py` 两处）；本次改动文件未产生新错误，但全局门禁暂时不可能全绿。
3. **既有失败测试**：`test_user_settings.py::test_agent_mcp_toggle_updates_only_the_selected_first_party_service` 因 `settings.py` 未提交漂移失败，需由该漂移所属工作包修正（更新期望值/用例）。
4. **运行环境**：`backend/pytest-of-<USER>`、`backend/.pytest_cache` ACL 不可访问，pytest 必须显式 `--basetemp`；`.artifacts/pytest-tmp*` 目录保留（既有门禁会自行清理 `.artifacts`）。
5. **审批 e2e 未执行**：`WRITE`+`MEDIUM`+approval ref 的元数据已由契约测试固定；应用内真实审批弹窗/拒绝路径未在本次会话验证（会话审批策略关闭，且未启动应用 UI）。
6. **在线依赖**：v1 仍要求在线 Provider 可用；离线/archive-only 部署下 collect 返回 `upstream_unavailable`（与 HTTP collect 一致，属契约接受的限制）。
7. **部署顺序**：Media MCP 侧车与 Harness adapter 必须同次发布/回滚；工作树已同时包含两端，但部署时若只更新一侧，client 的 directory pinning 会 fail-closed。
8. **未提交**：按要求未 commit、未执行破坏性清理、未进入其它 Batch。

## 7. 结论

- ADR-0034 `library_collect` 的代码、MCP 工具目录、内部路由、in-process/remote 适配与契约测试已在工作树落地，跳过了“搜索→物化→加入收藏”的 Agent 能力断层。
- 离线定向验收：**PASS**（26 passed；较广回归 896 passed，唯一失败为既有工作树漂移）。
- 剩余动作（建议）：提交前隔离并行改动并跑一次登记批次的 `scripts/check.py`；如需要，补做真实 Provider smoke 与应用内审批拒绝路径的 e2e；重启后端/Media MCP 侧车后，新 run 的 Agent 即可看到 `library_collect`。
