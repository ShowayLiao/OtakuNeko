# P8 — 观测三项子验收报告

日期：2026-11-29
阶段：P8（Standard Trace / Debug Payload Capture / Trace Integrity）
权威依据：[ADR-0030](../../adr/ADR-0030-harness-lifecycle-extensions.md)、[生命周期扩展契约 v1 §6](../../contracts/harness-lifecycle-extensions-v1.md)、[P0–P10 实施路线](../superpowers/plans/2026-11-28-harness-lifecycle-extensions.md) 第 54–60 行。

## 范围

1. **Standard Trace**：Host 注册真实的 Journal 诊断 Observer，经 P2 内核从已提交事实消费；可追踪调用、返回、采纳、拒绝、异常与因果关系，重放去重，消费异常与 Run 状态隔离。
2. **Debug Payload Capture**：从真实模型发送、终结响应、Context Contributor、工具派发与结算边界采集，显式 Run 启用 + 受控存储 + 授权读取；验证 reasoning/凭据 canary、跨租户、撤销、过期、大小、失败与保留，SSE 继续只发安全元数据。
3. **Trace Integrity**：以 Journal、终结事实与受限采集状态只读验证缺口、重复、缺终态、关联错误、未捕获与过期，损坏注入输出真实诊断且零 Runtime 状态回写。

## 交付

| 组件 | 路径 | 说明 |
|---|---|---|
| Observer 端口 | `backend/src/harness_core/ports/trace_observer.py` | `TraceObserver.observe(EventEnvelope)`，只读观察已提交事件 |
| 内核扇出 | `backend/src/harness_core/lifecycle/kernel.py` | `observe_event`：`event.committed` 触发点、按 (order, extension_id) 投递、`(extension_id, event_id)` 去重、逐次限时、异常/超时只记诊断不抛出 |
| Runtime 发布 | `backend/src/harness_core/runtime/engine.py` | `_publish_committed_events` 在 `_advance` 提交后及 `_start`/`_start_reserved_task`/`_commit_stored_pause`/`_commit_stored_cancellation` 提交后发布，取消传播、其余异常隔离 |
| 标准 Trace | `backend/src/harness_host/standard_trace.py` | `StandardTraceObserver`：有界容量、event_id 去重、`public_event` 安全投影、payload 仅顶层键名、因果缺口诊断 |
| 采集契约 | `backend/src/harness_core/contracts/debug_capture.py` | 五类边界、脱敏（reasoning/token/secret/authorization 等）、秘密值正则、64KB 截断、租户/主体绑定、`DebugCaptureFact` |
| 采集端口 | `backend/src/harness_core/ports/debug_capture.py` | `DebugPayloadCapture.capture(fact)` |
| 受控存储 | `backend/src/harness_host/debug_capture.py` | 容量/TTL/撤销/租户与 principal 校验/过期/丢弃计数；`DebugCaptureStore` |
| Runtime 采集 | `backend/src/harness_core/runtime/engine.py` | MODEL_REQUEST、MODEL_RESPONSE（流式与非流式）、CONTEXT_CONTRIBUTION、TOOL_DISPATCH、TOOL_SETTLEMENT；显式 `run_options={'debug_capture': True}`，失败吞掉不影响 Run |
| 完整性检查 | `backend/src/harness_host/trace_integrity.py` | `check_trace_integrity`：sequence 缺口/重复、缺终态、未知因果、capture 未关联/未知 Run/过期；纯读、零写回 |
| Host 装配 | `backend/src/harness_host/composition.py` | `trace_observers` 静态注册 `event.committed`；`debug_capture` 端口注入 |
| 测试 | `backend/tests/harness/lifecycle/test_trace_observer.py`、`tests/harness/integration/test_p8_standard_trace.py`、`test_p8_debug_capture.py`、`test_p8_trace_integrity.py` | 25 项新测试 |

## 行为验证

- **Standard Trace**：内核 8 项覆盖拒注册、顺序、重放去重、异常隔离、超时隔离、无匹配、重入、取消传播；真实 Host 3 项验证 SUCCEEDED Run 的 `run.started`/`model.*`/`tool.completed`/`run.completed` 可见、序列递增、`causality_gaps()==()`、序列化不含 `sk-` 与用户原文；重复投递同一 `event_id` 仅计一次；观察者抛异常时 Run 仍成功。
- **Debug Payload Capture**：契约 7 项验证 reasoning/authorization/api_key/嵌套 token/`sk-` 秘密值被替换为 `[redacted]`，超限截断为 `{truncated, keys}`，store owner 读取、跨租户/错误 principal 拒绝、撤销与过期、容量淘汰、真实 Host 显式启用后产生 MODEL_REQUEST/MODEL_RESPONSE、默认不采集、capture 后端异常不影响 Run。
- **Trace Integrity**：7 项在真实 Host 运行后的事件上注入缺口、重复、去终态、坏 causation、未关联/未知 Run 的 capture，均输出对应规则；检查前后 Journal 的 RunState 与事件序列完全一致（零写回）。
- **SSE**：仍只发布 `public_event` 投影；采集载荷不进入事件、SSE 或默认 Trace。

## 门禁

| 检查 | 命令 | 结果 |
|---|---|---|
| 定向门禁 | `pytest tests/harness/lifecycle tests/harness/integration/test_p8_standard_trace.py tests/harness/integration/test_p8_debug_capture.py tests/harness/integration/test_p8_trace_integrity.py tests/harness/architecture tests/harness/security/test_batch02_dispatch.py tests/harness/security/test_p4_auto_streaming.py tests/harness/security/test_p5_context_contribution.py tests/harness/security/test_p6_pause_run.py tests/harness/security/test_p7_completion.py tests/harness/integration/test_batch05_restart.py -q --basetemp .artifacts\pytest-tmp-p8gate -p no:cacheprovider` | 160 passed（11.03s） |
| 全量 | `pytest tests/harness -q --basetemp .artifacts\pytest-tmp-p8full2 -p no:cacheprovider`（移除代理变量后） | 1546 passed、4 skipped（136.89s） |
| Ruff | `ruff check` / `ruff format` P8 改动文件 | All checks passed；格式化已应用 |
| mypy | `mypy src/harness_core src/harness_adapters src/harness_application src/harness_host src/otakuneko_backend` | 仅既有 `src/harness_host/tool_composition.py:119: Returning Any ... [no-any-return]`（233 files） |
| 跳过项 | — | 2 项契约无 schema_version、2 项需 `HARNESS_LIVE_MODEL_TESTS=1` |

## 已知限制与风险

- Debug Capture 的 `DebugCaptureStore` 为进程内受控存储（容量/TTL/撤销），尚未接入持久化；跨进程保留与审计导出留待后续需要时扩展。
- capture 载荷仅保留顶层键名与脱敏值，不替代 Artifact/详情接口；HTTP 授权读取端点未在本阶段开放，读取通过 Host 侧 store API 验证。
- `resume` 不重新启用采集（按请求的显式标志），恢复后的边界不产生新 capture；这是有意限制，避免恢复路径隐式放大存储。
- Observer 诊断仍只在内核 `diagnostics` 缓冲中；未纳入外部 Trace 存储（P9 收敛时统一映射）。
- Trace Integrity 对 capture 的检查基于传入事实；当前未自动串联 store 快照与 Journal，需调用方提供。

## 下一步

P9：迁移清单逐项记录生产路径证据、等价测试、删除证据与历史兼容测试；Host 测试装配同时追加 Approval Policy、Context Contributor、Completion Hook、Observer；覆盖非法注册、结果冲突、异常、超时、取消、递归、配置隔离、版本变化、恢复、权限撤销与持久化故障；架构测试约束 Hook 对 Runtime/私有 Journal/其他 Run 的访问。
