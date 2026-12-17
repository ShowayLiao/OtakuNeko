# Harness Run Inspector — RI8 授权详情与补充观测

- 日期：2026-12-02（Asia/Shanghai）
- 基线：HEAD `ab2a197`，分支 `refactor/unified-tool-registration`；Python 环境 `backend/.venv`（`backend/` 下 `uv sync --locked`）。
- 计划：`docs/superpowers/plans/2026-12-01-harness-run-inspector.md`（RI8a/RI8b/RI8c）
- 契约：`docs/contracts/harness-run-inspector-trace-v1.md`；ADR：`docs/adr/ADR-0035-harness-run-inspector.md`

## 目标

在 RI2/RI3 的只读 Trace 之上补充受控观测：RI8a 受控 Debug Capture 查看器（默认关闭、短 TTL、容量、安全 descriptor、访问审计、独立调试权限）；RI8b chat_completions 传输边界与 ToolExecutor 派发证据（只记录明确阶段和安全元数据）；RI8c Hook/LifecycleCallRecord 与 Context Diff 的可信诊断。所有补充观测不得改写 Run 状态、权限、重试或恢复语义。

## 修改文件

| 文件 | 变更 | SHA256 前 16 |
| --- | --- | --- |
| `backend/src/harness_host/debug_capture.py` | 重写：`DebugCapturePolicy(enabled/read_scope/per_run_capacity/audit_limit)`、`CapturedPayloadDescriptor`、`CaptureAccessRecord`、per-run 容量淘汰、撤销描述符保留、读/写访问审计、失败标记、`SafeDebugCapturePort`（异常不传播，CancelledError 重抛） | `52F7DA7B725B73CC` |
| `backend/src/harness_host/run_inspector.py` | 新增 `RunInspectorCaptures`/`RunInspectorLifecycle` 可选端口；`payload_descriptors`、`payload`、`payload_audit`、`context_diff`、`lifecycle_diagnostics`；`inspector.payload_slots` 从安全 descriptor 回填；错误 `InspectorDebugForbidden`/`InspectorPayloadNotFound`/`InspectorPayloadUnavailable` | `1D8D6824529C49CA` |
| `backend/src/otakuneko_backend/agent_inspector_api.py` | 新增 5 条只读路由（payloads/audit/{slot_id}/context-diff/diagnostics）与 403/404/410 映射 | `7A12E5B2414525A0` |
| `backend/src/harness_adapters/model/chat_completions.py` | `TransportBoundaryObservation` + 可选 `observer`；record 点在 infer/stream 的 request_handoff、response_received、stream_started、stream_finished、error；只含 host/model/bytes/digest/status/frames/error_category，observer 失败不影响推断 | `3381218E2400476C` |
| `backend/src/harness_host/model_injection.py` | `InjectedModelGateway`/`build_external_model` 透传 observer | `E4A77E5F964217AA` |
| `backend/src/otakuneko_backend/browser_agent.py` | 构造 `DebugCaptureStore`（`debug_capture_enabled` 默认 False）+ `SafeDebugCapturePort`；传输 observer 将安全元数据写入 Debug Capture；捕获 lifecycle kernel 并暴露到 `BrowserAgentComposition` | `242C615798336323` |
| `backend/src/otakuneko_backend/http_api.py` | `create_app(agent_debug_capture_enabled=False)` 透传；lifespan 构造 `RunInspectorService(captures=..., lifecycle=...)` | `48E680EB80E208C1` |
| `backend/tests/harness/integration/test_run_inspector_payloads.py`（新增） | 9 条服务级测试 | `98270E7400971277` |
| `backend/tests/backend/integration/test_http_run_inspector_payloads.py`（新增） | 4 条 HTTP 合同测试 | `BAFC54349E28EDDB` |
| `backend/tests/harness/integration/test_ri8_transport_boundary.py`（新增） | 4 条传输边界测试（httpx.MockTransport） | `773CF632C6341A5B` |
| `backend/tests/harness/integration/test_ri8_lifecycle_diagnostics.py`（新增） | 4 条 Hook 诊断测试 | `AB1779309E2F0376` |

路由（全部 `Cache-Control: no-store`）：

- `GET …/inspector/payloads`（安全 descriptor，普通 Run 读权）
- `GET …/inspector/payloads/audit`（需 `debug:capture:read`）
- `GET …/inspector/payloads/{slot_id}`（需 `debug:capture:read`；正文默认不落 SSE/列表）
- `GET …/inspector/context-diff?before_slot=&after_slot=`（需 `debug:capture:read`）
- `GET …/inspector/diagnostics`（LifecycleCallRecord 安全诊断）

## 关键行为

- RI8a：策略 `DebugCapturePolicy` 默认 enabled（保持既有 `test_p8_debug_capture` 行为），Host 装配默认关闭（`agent_debug_capture_enabled=False`）；`DebugCaptureStore` 增加 per-run 容量、短 TTL、撤销后 descriptor 保留为 revoked、读访问审计（只记结果/身份引用/目标/原因码）、失败标记转为 `capture_state=failed` 且不传播；payload 正文按来源 ACL（tenant_id/principal_id）复核，descriptor 仅含安全元数据与字节数。
- RI8b：边界 observer 仅记录传输层实际交接/接收/终结处；request/response 只记 byte count 与 sha256 digest，不记 headers、Authorization、prompt 正文、stream 文本或 provider 原始数据；observer 异常只 warning，不改变 infer/stream 结果与异常语义。
- RI8c：`LifecycleKernel.diagnostics` 为只读 property，Service 按已授权 Run 过滤；无 kernel 时 `available=False`；诊断记录只含 point/operation/outcome/elapsed/extension id/version。
- Context Diff：仅比较 context_contribution 捕获的顶层 key（added/removed/changed/same），changed 只报 digest 差异，不返回正文。

## 验收命令与结果

| # | 命令（`backend/` 下） | 退出码 | 结果 |
| --- | --- | --- | --- |
| 1 | `uv sync --locked` | 0 | PASS |
| 2 | `uv run --locked python -m pytest tests/harness/integration/test_run_inspector.py tests/harness/integration/test_run_inspector_payloads.py tests/harness/integration/test_ri8_transport_boundary.py tests/harness/integration/test_ri8_lifecycle_diagnostics.py tests/harness/integration/test_p8_debug_capture.py tests/harness/integration/test_p8_trace_integrity.py tests/harness/integration/test_p8_standard_trace.py tests/backend/integration/test_http_run_inspector.py tests/backend/integration/test_http_run_inspector_payloads.py tests/backend/integration/test_http_agent_events.py tests/harness/architecture -q --basetemp=.artifacts/pytest-ri8-accept` | 0 | PASS — 71 passed |
| 3 | `uv run --locked python -m ruff check`（RI8 全部改动/新增文件与相关 tests） | 0 | PASS |
| 4 | `uv run --locked python -m ruff format --check`（同范围） | 0 | PASS |
| 5 | `uv run --locked python -m mypy src/harness_adapters/model/chat_completions.py src/harness_host/model_injection.py src/harness_host/debug_capture.py src/harness_host/run_inspector.py src/otakuneko_backend/agent_inspector_api.py src/otakuneko_backend/browser_agent.py src/otakuneko_backend/http_api.py` | 0 | PASS |
| 6 | 全量 `uv run --locked python -m mypy src` | 1 | FAIL（基线既有 22 errors/8 files，均在 `otakuneko_infrastructure/otakuneko_services`，非本批引入；RI2/RI3 报告已记录） |

播放器环境：`sys.executable = backend/.venv/Scripts/python.exe`；仅 `.pytest_cache` WinError 5 与 starlette/anyio DeprecationWarning 噪音。

测试覆盖：

- descriptor 安全元数据（byte_count、boundary、quality）与 operation `payload_slots` 回填；正文不含 canary；
- 正文/审计/context-diff 的独立调试 scope（缺失→403 `debug_capture_forbidden`）；缺失 slot 在无 scope 时同样 403（授权先于存在性）；
- TTL 过期、撤销后描述符如实显示 revoked 且正文不可读、policy disabled 时 `capture_unavailable`；
- 跨 tenant/principal 来源 ACL 拒绝、读审计记录（含 granted，不含正文）；
- capture 异常产生 failed descriptor（`capture_store_failed`）且不影响 Run；
- 传输边界：MockTransport 实际收到的 request 子集与 record 的 bytes/digest 一致；无 prompt/Authorization 泄漏；observer 抛错不影响 infer；503 记录 `provider_unavailable`；
- Hook 诊断：按 Run 过滤、无 kernel `available=False`、未授权 Run 拒绝（`SessionAccessDenied`）、路由 path 存在。

## 限制与已知风险

- Debug Capture 默认关闭；启用后按 V2 §14/§15 为 24 小时 TTL、全局 512 MiB 字节预算，业务捕获经 `SpillingDebugCapturePort` 落盘并在重启后恢复（transport 边界元数据仍只进内存，属分层设计，见 B03-14）；重启/淘汰后按 TTL/撤销如实显示 expired/revoked/unavailable，不伪造历史。Host 默认关闭，需部署侧显式开启并授予 `debug:capture:read`。（2026-12-07 修订：原“仅进程内保留/短 TTL/`SafeDebugCapturePort`”表述已被 V2 取代。）
- 传输边界 observer 覆盖 Chat Completions 主模型/Reviewer/压缩共用网关，但未对真实 provider 做线上核对；MockTransport 只验证“交接的安全子集”。
- ToolExecutor 派发证据当前仍来自既有 `tool.intent/completed` 事实与安全 digest；未额外采集体 now 实际 scheduler permit 内部状态（计划中的“更精确派发位置”留作后续）。
- Context Diff 仅顶层 key 差异；未做逐段内容 diff（契约要求不返回正文）。
- 未做浏览器视觉 QA；前端尚未接 RI8 新路由。

## 下一步

RI9（回放/Health 详情/导出/聊天深链）→ RI10（故障 + 架构 + 性能门禁 + 前端 E2E）。
