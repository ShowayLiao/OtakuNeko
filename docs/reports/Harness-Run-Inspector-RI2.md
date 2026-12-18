# RI2 Harness Run Inspector 只读 Journal 投影

- 状态：PASS（功能/合同/只读/架构测试通过；全量 mypy 基线为既有 FAIL，见下）
- 实施日期：2026-12-01
- 基线：branch `refactor/unified-tool-registration`，HEAD `ab2a1977e0ad3dbdfc3918b3a74899541e1d1fcf`
- 上一批：RI1（ADR-0035 + Trace 契约 v1 冻结候选）；本批无 commit。

## 适用规范

- `AGENTS.md`：只读/离线测试、`backend/` uv 环境、PASS 仅凭实际退出码、不自动 commit。
- `ARCHITECTURE.md`：Core 依赖由外向内；Inspector 属 Host 读侧，不改变 Runtime/Journal 语义。
- `CONTRACTS.md`：Journal 读接口是既有事实来源；本批不新增写路径、不扩展 Port。
- `docs/adr/ADR-0035-harness-run-inspector.md`：Host 只读 Journal 投影，复用 EventProjector 与安全白名单。
- `docs/contracts/harness-run-inspector-trace-v1.md`：7 个 wire DTO、三类状态、事件→操作/关系映射、游标与 Health 语义。

## 交付内容

新增（未跟踪）：

| 文件 | 行数 | SHA256 前 16 |
| --- | --- | --- |
| `backend/src/harness_adapters/state/inspector_reads.py` | 235 | `ed2e8042908d1267` |
| `backend/src/harness_host/run_inspector_contract.py` | 663 | `78ac1a806bb91a21` |
| `backend/src/harness_host/run_inspector.py` | 1424 | `a35be4ebb25e1fdc` |
| `backend/tests/harness/integration/test_run_inspector.py` | 1154 | `efba593ff27e2884` |

修改：

- `backend/src/harness_adapters/state/sqlite.py`：`SQLiteRunJournal` 新增 `read_inspector_slice(...)` 与 `list_inspector_runs(...)`，直接把 `_read_connection` 交给只读切面；无写路径变化。
- `backend/src/harness_application/sessions/service.py`：新增 `authorize_inspector_list(identity)` 与 `authorize_inspector_run(identity, session_id, run_id)`，分别复用既有 `_require_current_search_delegation` 与非 repair 的 `_authorize_run_read`（不新增授权语义）。

## 关键实现决策

1. **只读事务切面**（`inspector_reads.py`）：一次 `BEGIN DEFERRED` 内完成 Run owner 校验、RunState、Steps、事件窗口与水位（MIN/MAX sequence），读完 `COMMIT`；事务内无 `await`，避免快照撕裂。owner 校验在事务内重验 `run_owners(tenant_id, COALESCE(authorization_subject_ref, principal_id), session_id)`。
2. **owner-scoped keyset**：列表按不可变 `(created_at, run_id)` 倒序，`created_at` 取 `json_extract(state_json,'$.created_at')`，legacy 缺省回退 `updated_at`；不新增 schema 列、不迁移。
3. **wire 白名单投影**（`run_inspector_contract.py`）：按 `EventType` 维护字段白名单，二次总白名单 + `_scalar` 过滤；自由文本、`final_answer`、`questions`、`evidence`、`review_record` 等一律丢弃；未识别事件 → `event_type="unmapped"`、`data={}`。`safe_error_code` 复用既有 `safe_run_error_code` 白名单。
4. **确定性 ID 与关系**：`operation_id = kind:run:domain_id`；`relation_id = kind:from:to`；事件按 durable sequence 消费，同一批提交内多事件顺序稳定；同一模型下并发工具按 `invocation_id` 分节点；`caused` 仅在 `causation_id` 命中已见事件时建立（缺 cause 不猜测）。
5. **游标**：HMAC-SHA256 + base64url，绑定 `v/kind/iat/tenant/owner`（+ `run_id/after/generation/through`）；列表游标、回放游标、分页 token 分开；篡改/串用/未知格式 → `invalid_cursor`；generation 回退、越界、保留期回退 → `snapshot_required`。
6. **Health**：复用 `harness_host.trace_integrity.check_trace_integrity`（按单 Run 传入事件，避免跨 Run 序号误报），叠加 `missing_terminal/incomplete_operation/unknown_effect/unresolved_relation/unsupported_event/retained_history_partial/clock_skew`；`recoverable` 级只记 warning，`sequence_gap/conflicting_duplicate/missing_terminal` 记 incomplete。
7. **授权组合**：`RunInspectorService(authorizer=SessionService, reader=SQLiteRunJournal)`；Host 不复制授权逻辑，HTTP 层（RI3）只做身份解析与错误映射。

## 实际验证

所有命令在 `backend` 执行；`sys.executable = ...\backend\.venv\Scripts\python.exe`。

| # | 命令 | 退出码 | 结果 |
| --- | --- | --- | --- |
| 1 | `uv sync --locked` | 0 | PASS（Resolved 55 packages） |
| 2 | `uv run --locked python -c "import harness_host.run_inspector"` | 0 | PASS（`import-ok 15`） |
| 3 | `uv run --locked python -m pytest tests/harness/integration/test_run_inspector.py tests/harness/architecture -q --basetemp=.artifacts/pytest-ri2-accept` | 0 | PASS：22 passed（14 RI2 + 8 architecture），1 warning（沙盒下 `.pytest_cache` WinError 5，非测试失败） |
| 4 | `uv run --locked python -m ruff check src/harness_host/run_inspector.py src/harness_host/run_inspector_contract.py src/harness_adapters/state/inspector_reads.py src/harness_adapters/state/sqlite.py src/harness_application/sessions/service.py tests/harness/integration/test_run_inspector.py` | 0 | PASS（All checks passed） |
| 5 | `uv run --locked python -m ruff format --check <上述新增/修改文件>` | 0 | PASS（格式一致） |
| 6 | `uv run --locked python -m mypy src/harness_host/run_inspector.py src/harness_host/run_inspector_contract.py src/harness_adapters/state/inspector_reads.py` | 0 | PASS（Success: no issues found in 3 source files） |
| 7 | `uv run --locked python -m mypy src` | 1 | FAIL（基线既有）：22 errors in 8 files，全部位于 `otakuneko_infrastructure/`、`otakuneko_services/`（本批未新增；本批 3 个新文件于第 6 项定向检查为 0） |

RI2 测试覆盖（14 条，全部通过）：

- 稳定 ID/版本（`run/model/context/tool` 操作与 `contains/context_input/model_proposed` 关系）；单次提交多事件保序；同一模型下并发工具分节点。
- 审批→Reviewer Hook→等待→解决链路；未知效果 `unknown_outcome` → 对账等待 → 对账关系。
- 旧事件缺字段仍投影（fallback 稳定 ID）；`causation_id` 明示与缺失（缺失只产生 warning，不臆造边）。
- 快照/事件/列表经 SQLite `set_trace_callback` 断言**无 INSERT/UPDATE/DELETE/REPLACE**，且出现 `BEGIN DEFERRED`；提交间同步点验证旧快照不变（多查询无撕裂）。
- 分页边界（首屏 200 事件 + 分页续读到 240）、owner/tenant/session 隔离与 keyset 翻页、不可见/不存在/跨 session 授权、游标篡改/串 Run/越界 generation、Health `missing_terminal` 与 `incomplete_operation`。

实施中发现并修复的真实缺陷：Journal 反序列化出的 `EventEnvelope.event_type` 是 `str`，而投影代码按 `is EventType.X` 比较导致 model/tool 分支错误（op 状态漂移、关系缺失）。已统一为 `EventType(...)` 转换/值比较，并加回归测试覆盖。

本批另修复：`safe_event_data` 对非白名单/未知事件类型的 `EventType` 转换、`list_runs` 游标字段类型收窄（mypy）、ruff E501/格式。

## 已知限制与风险

- **游标密钥**：`RunInspectorService` 默认 `cursor_key=os.urandom(32)`，进程重启后旧列表/回放游标全部失效（返回 `invalid_cursor`）。RI3 装配 HTTP 层时需确定稳定/可轮换密钥来源；失效策略对客户端表现为重新取快照，可接受但需在 RI3 说明。
- **未暴露内容**：`payload_slots`、`/payloads/{slot_id}`、`/export`、SSE 未实现（RI3/RI8）；Health 的 `capture_*` 规则未启用（Debug Capture 在 RI8）。
- **保留期**：`retained_history_partial` 依赖 `earliest_sequence>1`，当前 Journal 无裁剪场景覆盖；RI10 再补。
- **列表范围**：当前 SQL 只按 owner/tenant/session 过滤，未限制 `run_kind`；RI3 必须把 Browser Agent 范围（conversation/task）应用到 API 层。
- **mypy 全量门禁**：仓库既有 22 errors in 8 files（与 RI2 无关），本批未扩大；整体门禁仍为 FAIL，需另立批次处理或确认基线豁免。
- 未提交 commit（按仓库规则）。

## 下一步

进入 RI3：HTTP 路由（列表 `/api/v2/agent/inspector/runs`；snapshot/events/payloads/export 在 `/api/v2/agent/sessions/{session_id}/runs/{run_id}/inspector/…`）与 per-Run SSE；装配 `RunInspectorService`；补 `tests/backend/integration/test_http_run_inspector.py` 并复跑 `test_http_agent_events.py`；随后把 RI4–RI7 已交付前端（`run-inspector/`）接真实 API。
