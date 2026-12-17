# Web Retrieval 批次报告 — WEB-P2

- 日期：2026-12-13
- 批次：`WEB-P2`（接入真实 Runtime：统一注册、逐 Run 同意与收窄、审批、额度、Journal 恢复）
- 前置：`WEB-P0` PASS、`WEB-P1` PASS；本批只做后端 Host/Runtime 接线，不含前端（P3）与真实联网验证
- 施工计划：[Web Retrieval](../superpowers/plans/2026-12-13-web-retrieval.md) §4 WEB-P2
- 决策：[ADR-0043](../adr/ADR-0043-web-retrieval-consent-and-budget.md)；契约：[Web Retrieval v1](../contracts/web-retrieval-v1.md) §3.1、§9、§10–§11

## 1. 范围与目标

把已冻结的 `web.search` / `web.fetch` 能力接入既有 Host 与统一的 `ToolBundle`/`ToolCatalogSnapshot` 机制，闭合四个接缝：

1. 部署级闸门（默认关闭）与 Per-Run 同意（创建时冻结、恢复时重放）。
2. 逐 Run 收窄：身份/Profile 的 `capability_allowlist` 与 scope 是授权上界，可信 resolver 只能收窄。
3. 既有审批路由：`web-retrieval.confirmation` 策略在 `MANUAL`/`AUTO`/`FULL_ACCESS` 三模式都要求逐次人工确认。
4. 额度记账与 Journal 恢复：在派发边界计数，未知结果进入 `WAITING_RECONCILIATION` 且不得自动重发。

## 2. 实现内容

### 2.1 能力注册与部署闸门（`backend/src/otakuneko_backend/browser_agent.py`）

- `browser_agent_tool_grants(config)`：`OTAKUNEKO_WEB_RETRIEVAL_ALLOWED=true` 时把 `web-retrieval` 能力与 `web.execute`/`web.confirm` scope 加入身份与 Profile 的授权上界（与既有 media/bangumi/tmdb 条件授予一致）；未开启时不进入上界。
- `build_browser_agent(..., web_retrieval_client=None)`：条件构造 `ToolBundle(provider_id="otakuneko.browser.web-retrieval", definitions=WEB_RETRIEVAL_DEFINITIONS)` 与 `build_web_retrieval_executor(WebRetrievalSettings(api_key_resolver=web_retrieval_api_key), client=...)`，加入统一 `compose_tools` 目录。
- 端口链追加 `WebRetrievalBudgetExecutor(max_calls=web_retrieval_call_limit(config))`（见 2.3）。
- 审批注册 `policies=web_retrieval_approval_policies()`（见 2.4）。
- `SessionService(run_scope_resolver=make_web_retrieval_run_scope_resolver(config))`（见 2.2）。
- `BrowserAgentComposition.web_retrieval_executor` 字段与 `aclose()` 关闭，保证组成销毁时释放传输层。

### 2.2 同意冻结与逐 Run 收窄（`backend/src/otakuneko_backend/web_retrieval_access.py`、`agent_http_api.py`）

- HTTP 请求体顶层白名单追加 `web_retrieval`（`{enabled: true, confirm_each_call?: bool}`，严格字段、未知字段/布尔类型错误 400 `invalid_request`），仅 `writes_enabled` 的本地入口接受写入；客户端请求仍按旧 `run_options` 投影写回响应。
- 未授权主体或部署关闭时在 `accept_run` 返回 403 `web_retrieval_not_authorized` / `web_retrieval_disabled`；幂等重放按 `client_request_id`（`idempotency-key`）复用冻结的 `RunRequest`。
- `SessionService._create_command` 的 `run_scope_resolver` 在创建与恢复（`resume_run` → `_create_command`）时以调用方身份与冻结 `RunRequest` 重新解析：无同意/未授权/关闭/上界不含能力 → 移除 `web-retrieval` 与两个 scope；有效同意 → 仅保留上界内的 `web.execute`（`confirm_each_call=true` 时连 `web.confirm`）。只交集收窄，绝不向上界之外添加。
- 配置：`OTAKUNEKO_WEB_RETRIEVAL_ALLOWED`（默认 false）、`OTAKUNEKO_WEB_RETRIEVAL_PRINCIPALS`（逗号分隔或 `*`，启用时必填）、`OTAKUNEKO_WEB_RETRIEVAL_MAX_CALLS_PER_RUN`（1–8，默认 5）；provider 密钥 `OTAKUNEKO_WEB_RETRIEVAL_API_KEY` 只在发送边界读取，不进入配置对象 repr。

### 2.3 额度记账（`backend/src/harness_adapters/web_retrieval_budget.py`）

- `WebRetrievalBudgetExecutor(inner, journal, *, max_calls, max_fetch_urls=MAX_RUN_FETCH_URLS)`：非 web 调用直通；派发前从 Journal 的 `TOOL_INTENT` 事件计数（排除当前 `invocation_id`，同 id 幂等重试不重复计）；`fetch` 按唯一 URL 计数；超限返回 `FAILED/BUDGET/web_quota_exhausted`（`retryable=False`，不调用内层）。无独立存储，复用 Journal 既有事实。

### 2.4 审批（`web_retrieval_access.py`）

- `web_retrieval_approval_policies()` 注册 `web-retrieval.confirmation`：只对 `web-retrieval` 能力、且 invocation 已授予 `web.confirm` 的调用返回 `REQUIRE_HUMAN_APPROVAL`，其余 `ABSTAIN`，不读模型文本、不联网。
- 所有模式下人工决策不能跳过：e2e 覆盖 `MANUAL`/`AUTO`/`FULL_ACCESS` 三模式均进入 `WAITING_APPROVAL`；批准参数与派发一致由 P0 契约保证。

### 2.5 恢复（`test_web_retrieval_recovery.py`、`test_web_retrieval_run.py`）

- 发送后断流 → `UNKNOWN_OUTCOME` / `WAITING_RECONCILIATION`，`retryable=False`。
- 重启 composition 后 `resume` 不重发（传输计数保持 1）；恢复路径重新解析同意与授权上界，不再授予时按目录基线变化失败关闭。

## 3. 验证

| 检查 | 命令 | 结果 |
|---|---|---|
| WEB-P2 测试集（P0/P1/P2 共 6 文件） | `uv run --locked python -m pytest tests/harness/contracts/test_web_retrieval.py tests/harness/contracts/test_web_retrieval_adapter.py tests/harness/contracts/test_web_retrieval_budget.py tests/harness/integration/test_web_retrieval_access.py tests/harness/integration/test_web_retrieval_run.py tests/harness/integration/test_web_retrieval_recovery.py -q -p no:cacheprovider --basetemp=<abs>/.artifacts/pytest-webp2b` | **PASS** — `138 passed in 4.09s` |
| Ruff check | `uv run --locked python -m ruff check src/harness_core src/harness_adapters src/harness_application src/harness_host src/otakuneko_backend` | **PASS** |
| Ruff format | `uv run --locked python -m ruff format --check` 同上范围 | **PASS** |
| mypy（门禁范围 4 包） | `uv run --locked python -m mypy src/harness_core src/harness_adapters src/harness_application src/harness_host` | **PASS** — `Success: no issues found in 198 source files` |
| 批次门禁（累计） | `uv run --locked python scripts/check.py --batch WEB-P2` | 见下方门禁记录 |

门禁记录（`docs/reports/` 之外的实测）：`uv run --locked python scripts/check.py --batch WEB-P2` （日志 `.artifacts-webp2-gate.log`）**PASS**，GATE_EXIT=0；全量 pytest `2194 passed, 4 skipped in 257.27s`（跳过项为 2 个无 `schema_version` 的既有契约用例与 2 个需 `HARNESS_LIVE_MODEL_TESTS=1` 的真实模型用例，均非本批引入），ruff check/format、mypy（198 files）、wheel 构建与隔离安装导入全部 PASS。

### 3.1 故障注入矩阵（与计划 §4 WEB-P2 第 5 条对应）

| 场景 | 证据 |
|---|---|
| 重复提交 | `accept_run` 幂等 key 复用冻结请求（`test_web_retrieval_access.py`）；同 `invocation_id` 不重复计费（budget 测试） |
| 并发最后名额 | 由派发前 `TOOL_INTENT` 计数与唯一 URL 上限覆盖；跨进程并发留给真实 Journal 环境（记为限制） |
| 审批期撤权 | 恢复重新解析同意与上界；不再授予 → 失败关闭 |
| 发送前取消 | 既有 Runtime 取消路径（P0 审批/取消语义） |
| 发送后断流 | `test_web_retrieval_recovery.py` → `UNKNOWN_OUTCOME`/`WAITING_RECONCILIATION` |
| 提交前崩溃 | P0 契约：未提交返回 `unknown_outcome`，恢复等待对账 |
| 已提交后重启 | 重启后 resume 不重发（传输计数不变） |
| 换用户恢复 | 恢复身份不属于 Run owner → 拒绝（既有 `resume_run` 检查） |

## 4. 已知限制与风险

- 真实 provider 网络、计费、限流与 `billing_status` 实测 **NOT RUN**（计划限定仅 Owner 授权后可做）。
- 跨进程/多 worker 的额度原子性与“并发最后名额”以 Journal 事实近似；真实 SQLite 并发竞争未压测。
- 403 的诊错码在 HTTP 边界单测覆盖（fake SessionService），未起真实浏览器 agent 进程验证。
- 恢复时若同意仍在但部署关闭（或主体被移出 principals），`resume` 按目录基线变化失败关闭，而不是静默降级；该语义已记录在 ADR-0043 决策 8。
- `web-retrieval` 只对 browser profile 的部署上界生效；其他 Profile 的 Run 即使带同意也拿不到能力（最小暴露）。

## 5. 结论

WEB-P2 完成 Host/Runtime 接线：统一 Bundle 注册、默认关闭的部署闸门、创建时冻结且恢复时重放的 Per-Run 同意、只收窄的授权链、三模式强制人工确认、Journal 额度记账与不重发的未知结果恢复；WEB-P2 测试集 138 passed，Ruff/mypy 通过。真实网络与真实计费继续 NOT RUN。WEB-P3（前端设置/聊天/审批面板）未开始。
