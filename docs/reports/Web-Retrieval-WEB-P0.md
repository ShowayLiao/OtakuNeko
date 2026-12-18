# WEB-P0 报告：冻结网页检索的最小契约与失败语义

- 批次：WEB-P0（计划：`docs/superpowers/plans/2026-12-13-web-retrieval.md` §4 WEB-P0）
- 决策记录：`docs/adr/ADR-0040-web-retrieval-capability-boundary.md`
- 契约文档：`docs/contracts/web-retrieval-v1.md`
- 执行日期：2026-12-13
- 状态：完成离线合同、权限矩阵、审批矩阵与四个关键行为的可执行断言；真实网络与供应商调用 NOT RUN（P0 不接真实服务，见 §4）

## 1. 范围与结论

本批只冻结公共形状与失败语义，不接入任何网络适配器，不修改 Host 运行 wiring：

- 新增 `web_retrieval` Run option 契约（`enabled` 存在即开启、`confirm_each_call` 默认 `true`），严格解析未知字段/错误类型，旧 `run_options` 缺省时行为与旧请求逐字节兼容。
- 两个能力 `web-retrieval/search` 与 `web-retrieval/fetch`（capability version `1.0.0`）使用既有 `CapabilityDefinition` 表达：`EXTERNAL_SIDE_EFFECT + NO_RETRY + REQUIRED + SERIAL + MANUAL reconcile`，`approval_policy_ref = "web-retrieval-approval-v1"`，输入输出 schema 全部带边界，不新增 Port、不新增包。
- 冻结 `web.execute` / `web.confirm` 两个 scope：服务端授权判定为真且 Run 显式开启后，Host 才向 Run 授予 scope；`confirm_each_call=true` 时同时授予 `web.confirm`，可见工具集合才包含两项能力；关闭或未授权时工具投影为空。
- 冻结 `web.*` 错误码到 `ToolErrorCategory` 的映射（含 `web_unknown_outcome`），以及 `web.quota_exhausted`、`web_blocked_target` 等拒绝路径的确定性归类。
- 冻结审批矩阵：`WebRetrievalConfirmationPolicy`（`web-retrieval.confirmation` v1.0.0）对 `web.confirm` Run 一律 `REQUIRE_HUMAN_APPROVAL`，对其它能力 `ABSTAIN`，对未知 capability version `DENY`；强制审批在 manual/auto/full_access 三种模式均生效，`full_access` 不能绕过。
- 冻结引用结构 `WebSourceReference`：只由已提交结果的稳定身份派生（`source_id/run_id/invocation_id/result_ordinal/url/title`），由服务端在 P4 与已提交来源交叉校验；伪造或跨 Run 引用不得标为已验证。
- 额度与并发保护位置写清但不在 P0 接线：每 Run 外呼上限（`MAX_RUN_EXTERNAL_CALLS=8`、`MAX_RUN_FETCH_URLS=4`、最小间隔 30s）由 P1/P2 的可信执行路径在“可能发送之前占用、以持久 Invocation 身份去重”实现；P0 测试只冻结这些常量与拒绝分类，避免无消费者抽象。
- 默认关闭、不联网、不持密钥：P0 Core 无网络 I/O、无密钥读取、无第三方 SDK 依赖。

离线结论：23 个契约/安全断言通过（见 §3），覆盖计划要求的四个关键行为：旧请求投影字节不变、同一 Run 工具目录摘要稳定、强制审批策略覆盖三种权限模式、发送后无结果的恢复进入 `WAITING_RECONCILIATION` 且不重复派发。

## 2. 实现明细（file:line）

### 2.1 契约（`backend/src/harness_core/contracts/web_retrieval.py`，新增 291 行）

- 版本与身份常量（38-56）：`WEB_RETRIEVAL_RUN_OPTION="web_retrieval"`、`WEB_RETRIEVAL_CONTRACT_VERSION="web-retrieval-v1"`、`WEB_RETRIEVAL_CAPABILITY_ID="web-retrieval"`、`WEB_RETRIEVAL_CAPABILITY_VERSION="1.0.0"`、`WEB_RETRIEVAL_APPROVAL_POLICY_REF="web-retrieval-approval-v1"`、`WEB_SOURCE_REFERENCE_VERSION="web-source-reference-v1"`、`WEB_EXECUTE_SCOPE="web.execute"`、`WEB_CONFIRM_SCOPE="web.confirm"`、`WEB_RETRIEVAL_APPROVAL_POLICY_ID="web-retrieval.confirmation"`、`WEB_RETRIEVAL_ACTIONS=("search","fetch")`。
- `WebRetrievalRunOptions`（61-77）：`confirm_each_call: bool = True`；`to_dict()` 固定输出 `{"enabled": true, "confirm_each_call": ...}`，`enabled` 由字段存在性表达。
- `parse_web_retrieval_options`（80-99）：`None` 返回 `None`；映射化 + `reject_unknown_fields({enabled, confirm_each_call})`；缺 `enabled`、`enabled=false`、非 bool 均 `ContractValidationError`。
- `web_retrieval_options_from_run_options`（102-108）：从已冻结 `run_options` 读取，旧请求无该键时为 `None`（关闭）。
- `web_retrieval_granted_scopes`（111-129）：`authorized` 必须为 bool；未请求或服务端未授权 → 空；`confirm_each_call` → `{web.execute, web.confirm}`，否则 `{web.execute}`。
- `web_retrieval_confirmation_decision`（132-165）：非本能力/非本 action → `ABSTAIN`；capability version 不匹配 → `DENY`；`capability_allowed is not True`、scopes 形状非法或含非 str → `DENY`；无 `web.execute` → `DENY`；有 `web.confirm` → `REQUIRE_HUMAN_APPROVAL`；否则 `ABSTAIN`（交由既有权限模式路由）。
- `WebRetrievalConfirmationPolicy`（168-187）：`policy_id/policy_version` 校验，`async decide()` 复用上面的纯函数；作为 Host 可注册的原生 `approval.policy`。
- `WebSourceReference`（190-268）：`{schema_version, source_id, run_id, invocation_id, result_ordinal, url, title}`；字段白名单 + 版本精确匹配；`url` 上限 2048、`title` 上限 300、`result_ordinal >= 0`；公开引用只允许由已提交结果派生。
- 导出：`backend/src/harness_core/contracts/__init__.py` 增加 `WebSourceReference/WebRetrievalRunOptions/WebRetrievalConfirmationPolicy` 等导出；两者使用自有版本串（`web-source-reference-v1`）或嵌入 shape，不进入 `CONTRACT_TYPES` 的数值版本目录，由本批契约测试与 `fixtures/contracts/web_retrieval/` 覆盖。

### 2.2 工具合同（`backend/src/harness_core/tools/web_retrieval.py`，新增 302 行）

- 上限常量（46-64）：`MAX_QUERY_CHARS=400`、`MAX_SEARCH_RESULTS=10`、`MAX_URL_CHARS=2048`、`MAX_TITLE_CHARS=300`、`MAX_SNIPPET_CHARS=500`、`MAX_CONTENT_CHARS=20000`、`MAX_RUN_EXTERNAL_CALLS=8`、`MAX_RUN_FETCH_URLS=4`、`MIN_EXTERNAL_CALL_INTERVAL_SECONDS=30.0`、`SEARCH_TIMEOUT_SECONDS=20.0`、`FETCH_TIMEOUT_SECONDS=30.0`、`MAX_DISPLAY_URL_CHARS=200`。
- 结果字段上限（68-78）：`SEARCH_RESULT_FIELD_LIMITS`（title/snippet/url/published_at/source_domain）；`FETCH_CONTENT_MAX_CHARS`、`FETCH_PREVIEW_MAX_CHARS=2000`。
- 错误码映射（82-113）：`WEB_ERROR_CATEGORIES` 覆盖 `web_not_configured→authorization`、`web_invalid_url/web_unsupported_content_type/web_response_too_large→validation`、`web_provider_unavailable/web_invalid_response/web_redirect_loop/web_rate_limited→provider_error`、`web_timeout→timeout`、`web_quota_exhausted→budget`、`web_cancelled→cancelled`、`web_unknown_outcome→unknown_outcome`；未知码视为适配器 bug 并抛 `ValueError`。
- 输入输出 schema（118-175）：search 输入 `{query<=400, max_results 1..10}` 仅 `query` 必填；search 输出 `{query, results[], fetched_at}`，结果项 `{position>=1, title, url, snippet, published_at<=40, source_domain<=253}` 全 `additionalProperties=false`；fetch 输入 `{url 8..2048}`；fetch 输出 `{url, final_url, title, published_at, content_text<=20000, truncated, fetched_at}`（未返回最终跳转时保留请求 URL）。
- `web_search_definition()`/`web_fetch_definition()`（181-228）：`EffectClass.EXTERNAL_SIDE_EFFECT`、`RiskClass.MEDIUM`、`permission_requirements=(web.execute,)`、`RetryClass.NO_RETRY`、`IdempotencyRequirement.REQUIRED`、`ConcurrencyClass.SERIAL`、`approval_policy_ref=web-retrieval-approval-v1`、`ReconciliationMode.MANUAL`。
- `web_retrieval_definitions()`/`WEB_RETRIEVAL_DEFINITIONS`（231-239）：两项能力的稳定顺序元组；`web_fetch_display_url`（248-276）只保留 scheme/host/受限路径并去除用户信息与敏感参数，超长截断。

### 2.3 冻结样例（`backend/tests/harness/fixtures/contracts/web_retrieval/`，5 个文件）

- `legacy_run_request_v1.json`：旧客户端 `RunRequest`/`run_options={}` 的固定投影，断言新字段不改变旧字节。
- `authorization_matrix_v1.json`：开启/关闭 × 服务端授权 × `confirm_each_call` 的 scope 授予矩阵。
- `approval_matrix_v1.json`：三种 permission mode × `confirm_each_call` 的强制审批预期。
- `results_v1.json`：search/fetch 合法结果（含 Unicode、缺失可选字段、截断标记）与字段边界断言数据。
- `references_v1.json`：2 条合法引用 + 5 类非法引用（缺 url、负 ordinal、未知版本、未知字段、空 source_id）。

### 2.4 测试（`backend/tests/harness/contracts/test_web_retrieval.py`，新增）

23 个断言用例（含参数化），覆盖：能力元数据（external/idempotent/manual）、schema 越界与未知字段拒绝、错误码→协议类别映射、默认关闭时零工具投影、仅有对应 scope 时可见、旧请求投影字节兼容、`web_retrieval` option 严格解析、授权矩阵/审批矩阵与冻结样例一致、confirmation policy 可注册/未知版本 deny/其它能力 abstain、三种权限模式的强制审批、发送后无结果恢复为 `WAITING_RECONCILIATION` 且不重派、结果样例符合输出合同与边界、`web.fetch` 展示 URL 去私密部分、同一 Run 工具目录摘要稳定、引用结构往返/非法拒绝/必须来自已提交身份。

### 2.5 文档与批次登记

- `docs/adr/ADR-0040-web-retrieval-capability-boundary.md`（新增）：准入与撤销、付费主体、调用上限、审批与未知结果、引用与安全投影、默认关闭与不联网、版本兼容与回滚。
- `docs/contracts/web-retrieval-v1.md`（新增）：版本表与 10 节契约（请求开关、能力元数据、schema、错误码、审批矩阵、scope 矩阵、引用、上限、兼容与回滚）。
- `CONTRACTS.md` §1.10：网页检索能力边界（公共语义增量，不改变既有字段语义）。
- `ARCHITECTURE.md` §四：新增“网页检索能力边界（WEB-P0 提案，2026-12-13）”5 条（默认关闭、Core 不联网不持密钥、内容不可信与引用、强制人工确认与未知不重派、复用既有旋转）。
- `docs/superpowers/plans/2026-12-13-web-retrieval.md`：计划副本入库，作为后续批次依据。
- `backend/scripts/batches.json`：追加 `WEB-P0` 门禁条目（required_files 含上述实现/样例/ADR/契约/计划/本报告；required_tests 指向本批测试文件）。

## 3. 验收结果

环境：Windows 11，仓库根 `.`，HEAD `bde3333`（工作树整体未提交，含本批与在途 Ctx/CCO 改动）。所有命令在 `backend/` 下使用 locked uv 环境（`backend\.venv\Scripts\python.exe`）；因本机存在历史遗留的 ACL 损坏临时目录 `backend/pytest-of-<USER>`，手动 pytest 统一 `-p no:cacheprovider --basetemp=backend/.artifacts/pytest-tmp*`，统一门禁自身已使用 `.artifacts` 下 basetemp，不受影响。

| 检查 | 命令 | 结果 |
| --- | --- | --- |
| 本批契约/安全测试 | `uv run --locked python -m pytest tests/harness/contracts/test_web_retrieval.py -q -p no:cacheprovider --basetemp=.artifacts/pytest-tmp-web0` | PASS：23 passed（exit 0） |
| 架构依赖审查 | `uv run --locked python -m pytest tests/harness/architecture -q -p no:cacheprovider --basetemp=.artifacts/pytest-tmp-arch` | PASS：8 passed（exit 0） |
| Ruff lint | `uv run --locked python -m ruff check src benchmark tests/harness` | PASS：All checks passed（exit 0） |
| Ruff format | `uv run --locked python -m ruff format --check src benchmark tests/harness` | PASS：652 files already formatted（exit 0） |
| mypy（门禁范围） | `uv run --locked python -m mypy src/harness_core src/harness_adapters src/harness_application src/harness_host` | PASS：Success，no issues found in 196 source files（exit 0） |
| mypy（全 src 基線） | `uv run --locked python -m mypy src` | 22 errors / 8 files，全部在既有业务包 `otakuneko_infrastructure/`、`otakuneko_services/`；与 CCO-P2 报告基线相同，非 Harness 门禁范围（exit 1） |
| 统一门禁 | `uv run --locked python scripts/check.py --batch WEB-P0` | **PASS**：11 项全 PASS（required files / ruff check / ruff format --check / mypy / pytest / required tests executed / build wheel / wheel 排除业务包 / 隔离 venv / 无索引安装 / 仓库外 import）；pytest `2060 passed, 4 skipped in 228.13s`；JUnit `backend/.artifacts/junit/WEB-P0.xml`（exit 0） |

### 3.1 四个关键行为的实测断言

1. **旧请求投影不变**：`test_legacy_run_request_projection_is_byte_compatible` 加载 `legacy_run_request_v1.json`，断言 `RunRequest.to_dict()` 与旧字节一致；`web_retrieval` 仅在显式出现在 `run_options` 时改变输出。
2. **同一 Run 工具目录稳定**：`test_same_run_tool_catalog_digest_is_stable` 对同一能力集合以不同构造顺序组合工具包，`ToolBundle` 组合结果摘要一致，Run 内不因注册顺序变化重排工具编号。
3. **强制审批覆盖三种模式**：`test_forced_confirmation_waits_in_every_permission_mode` 参数化 `PermissionMode.MANUAL/AUTO/FULL_ACCESS`，在 `confirm_each_call=true` 时三者均产生 `REQUIRE_HUMAN_APPROVAL`（`full_access` 不能绕过）。
4. **发送后无结果不重派**：`test_unknown_outcome_waits_for_reconciliation_without_redispatch` 以脚本模型 + 未知结果工具驱动 `run()`，断言状态进入 `WAITING_APPROVAL`（强制人工确认）→ `resume()` 在结果未知时抛 `RecoveryError`，Journal 中 Run 状态为 `WAITING_RECONCILIATION`，工具未被再次调用。

### 3.2 门禁

`uv run --locked python scripts/check.py --batch WEB-P0`：**overall PASS**（exit 0），11 项全部 PASS；pytest 全量 `2060 passed, 4 skipped in 228.13s`（4 skipped 为 2 个无 `schema_version` 的契约版本用例与 2 个需 `HARNESS_LIVE_MODEL_TESTS=1` 的真实模型用例）。首跑曾因新增契约类型未进入 `CONTRACT_TYPES` 导致 `tests/harness/contracts/test_batch01_contracts.py` 的 fixture 断言失败（7 failed）；已按“新增类型使用自有版本串、不进入数值版本目录 `CONTRACT_TYPES`”修正并通过复跑，详见 §6。

## 4. NOT RUN 与已知限制

- **真实网络调用、供应商字段核对、真实计费状态 NOT RUN**：P0 按计划不接真实服务，无 `httpx`/网络 I/O、无 API Key 读取；供应商实际响应形状留待 P1 以 `httpx.MockTransport` 核对。
- **HTTP 入口与 Host wiring NOT RUN**：`web_retrieval` option 的 HTTP 白名单、browser_agent ToolBundle 注册、Run 级 capability 收窄属于 WEB-P2；P0 只冻结契约与离线行为。
- **额度占用的持久实现 NOT RUN**：P0 冻结上限常量与拒绝分类；以持久 Invocation 身份在派发前占用、并发不超发属于 P1/P2 的执行路径（本批无消费者，未实现计数逻辑）。
- **引用回读、正文分页、Inspector NOT RUN**：属于 P4；P0 只冻结 `WebSourceReference` 的结构、上限与失效语义。
- **前端入口 NOT RUN**：属于 P3；P0 无前端改动。
- 本批未修改旧 ADR、未修改 `agent_http_api.py`/`browser_agent.py`/`frontend/`，未改变既有 Run 行为；工作树整体未提交，本报告不代表已完成 commit。

## 5. 修改文件清单

- `backend/src/harness_core/contracts/web_retrieval.py`（新增）：Run option、scope 授予、确认策略、引用结构、常量与错误码。
- `backend/src/harness_core/contracts/__init__.py`：导出新增契约类型。
- `backend/src/harness_core/tools/web_retrieval.py`（新增）：能力定义、schema、错误码映射、展示 URL 清洗、上限常量。
- `backend/tests/harness/contracts/test_web_retrieval.py`（新增）：23 个断言用例。
- `backend/tests/harness/fixtures/contracts/web_retrieval/legacy_run_request_v1.json`（新增）。
- `backend/tests/harness/fixtures/contracts/web_retrieval/authorization_matrix_v1.json`（新增）。
- `backend/tests/harness/fixtures/contracts/web_retrieval/approval_matrix_v1.json`（新增）。
- `backend/tests/harness/fixtures/contracts/web_retrieval/results_v1.json`（新增）。
- `backend/tests/harness/fixtures/contracts/web_retrieval/references_v1.json`（新增）。
- `backend/scripts/batches.json`：追加 `WEB-P0` 批次门禁条目（累积校验）。
- `docs/adr/ADR-0040-web-retrieval-capability-boundary.md`（新增）。
- `docs/contracts/web-retrieval-v1.md`（新增）。
- `CONTRACTS.md`：§1.10 网页检索能力边界。
- `ARCHITECTURE.md`：§四 网页检索能力边界段落。
- `docs/superpowers/plans/2026-12-13-web-retrieval.md`（新增，计划副本）。
- `docs/reports/Web-Retrieval-WEB-P0.md`（本文件）。

说明：工作树中 `harness_core/contracts/context.py`、`context/builder.py`、`runtime/engine.py`、`harness_application/sessions/*` 等文件的在途改动属于 CCO-P2/P3 与 Ctx 批次（见 `docs/reports/Context-Cache-Optimization-CCO-P3.md`），本批只在既有契约上新增独立文件，未改变其语义。

## 6. 已知风险与下一批建议

- P0 不验证真实供应商行为，`content_text` 清洗、跳转、内容类型与配额映射以 P1 的 `httpx.MockTransport` 合同测试为准；不得把本批离线结论当作在线通过。
- `WebRetrievalConfirmationPolicy` 依赖 `ApprovalPolicyRequest.authorization_summary` 中的 `scopes`/`capability_allowed` 形状（由 Runtime 构造）；P2 接入时必须用真实消费者回归，不得只测纯函数。
- 建议下一批 WEB-P1：先写 `tests/harness/contracts/test_web_retrieval_adapter.py`（`httpx.MockTransport`，固定地址/鉴权/精确请求体/超时/响应大小/零自动重试），再在 `harness_adapters/web_retrieval/` 实现最小 Search/Fetch 客户端并映射到 P0 样例；仍保持默认关闭、不联网，直到 P2 授权接线。
- 真实联网/付费调用须项目 Owner 单独授权后按计划 §4 执行；未授权时保持在线 NOT RUN。
