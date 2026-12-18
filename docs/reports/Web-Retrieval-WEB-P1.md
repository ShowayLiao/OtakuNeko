# Web Retrieval 批次报告 — WEB-P1

- 日期：2026-12-13
- 批次：`WEB-P1`（实现独立 HTTP Adapter）
- 前置：`WEB-P0` PASS；本批只做后端 Adapter 与离线测试，不接入 HTTP 入口或聊天
- 施工计划：[Web Retrieval](../superpowers/plans/2026-12-13-web-retrieval.md) §4 WEB-P1
- 契约：[Web Retrieval v1](../contracts/web-retrieval-v1.md) §4–§7、§9

## 1. 范围与目标

在 `harness_adapters/web_retrieval.py` 实现最小的 Search / Fetch 客户端与工具执行映射，直接消费 P0 fixture；用 `httpx.MockTransport` 断言固定地址、鉴权、精确请求体、超时、响应大小上限、零自动重试，以及日志/结果/异常不泄漏 Bearer、完整请求或未过滤响应。全部离线，不调用真实网络。

## 2. 实现内容

### 2.1 Adapter（`backend/src/harness_adapters/web_retrieval.py`，新增）

- 固定 provider 边界：`WEB_RETRIEVAL_PROVIDER_ID="deepseek.web_retrieval"`、`WEB_RETRIEVAL_API_BASE_URL="https://api.deepseek.com"`、`SEARCH_PATH="/v1/tools/search"`、`FETCH_PATH="/v1/tools/fetch"`；调用方不能改写地址或路径。
- `WebRetrievalSettings`：从 `ApiKeyResolver`（部署环境）在发送边界解析密钥，不进入配置/结果/日志；默认搜索结果数 5，超时 20s/30s，响应上限 `MAX_WEB_RESPONSE_BYTES=1_048_576`；非法配置启动即拒绝。
- `WebRetrievalClient`：自身拥有 `httpx.AsyncClient`（`follow_redirects=False`、固定超时、不自动重试）；请求体精确为 provider 约定字段；搜索/抓取超时；响应按字节上限约束后解析，超限按失败/未知分类而不是截断重试。
- 映射：`WebRetrievalToolExecutor` 实现 `ToolExecutionPort`，把 contract 参数（`search.query` / `fetch.url`）映射为 provider 请求，把响应映射为 P0 冻结的输出投影；动作/能力不匹配、非法 URL、空白 query、被阻止目标、缺失密钥等本地拒绝，**发送前失败零请求**。
- 安全：禁止非 http(s)、凭据地址、内网/回环/保留地址（`_BLOCKED_HOSTNAMES`、`_BLOCKED_NETWORKS`）、重定向；网页内容按不可信文本透传，不执行、不提权。
- 失败语义（与 P0 `WEB_ERROR_CATEGORIES` 一致）：400/畸形 JSON → `web_invalid_response`；401 → `web_not_configured`；402 → `web_quota_exhausted`；403 → `web_blocked_target`；404/5xx → `web_provider_unavailable`；408/504 → `web_timeout`；413 → `web_response_too_large`；429 → `web_rate_limited`；发送后读错误/超时/断流 → `web_unknown_outcome`，不自动重试；本地参数/地址拒绝 → `web_invalid_url` / `web_blocked_target`。
- 计费：`web_retrieval_billing_status(result)` 把结果映射为 `billed` / `not_billed` / `unknown`；零结果、发送前拒绝与失败均为 `not_billed`，未确认的结果一律 `unknown`（不写 0、不写免费）。
- 工厂：`build_web_retrieval_executor(settings, capability_registry)` 组装 executor 与 client，Host 后续（P2）用同一工厂接线。

### 2.2 测试（`backend/tests/harness/contracts/test_web_retrieval_adapter.py`，新增，77 用例）

- MockTransport 断言：固定 URL/方法/路径/鉴权头、精确 JSON 请求体、UTF-8、`count` 映射、超时覆盖、响应大小上限、零自动重试。
- 正常路径：搜索映射（含标题缺失回退、截断到契约上限、Unicode、伪造内容仅作数据）、抓取映射（正文截断标志、恰好等于上限不截断、注入内容仅作数据）。
- 拒绝路径（全部零请求）：非法 URL、空白 query、内网/凭据/非 http(s) 目标、缺/空密钥、能力或动作不匹配、settings 非法。
- provider 错误矩阵：重定向不跟随、401/403、429、余额耗尽、5xx、404、超时状态、超限状态、畸形 JSON。
- 传输失败：连接失败/连接超时（可证明未发送→普通失败）、发送后读错误/读超时/断流（→`unknown_outcome`）。
- 一致性与隐私：成功/失败结果与 P0 fixture 一致；结果体、异常文本、日志不含 Bearer、密钥或原始 provider 响应体。

## 3. 验证

| 检查 | 命令 | 结果 |
|---|---|---|
| Adapter 契约测试 | `uv run --locked python -m pytest tests/harness/contracts/test_web_retrieval_adapter.py -q -p no:cacheprovider --basetemp=.artifacts/pytest-webp2-counts` | **PASS** — `77 passed in 1.03s` |
| P0 契约测试（回归） | 同上，`tests/harness/contracts/test_web_retrieval.py` | **PASS** — `23 passed` |
| 批次门禁 | `uv run --locked python scripts/check.py --batch WEB-P2`（累计门禁，WEB-P1 为其一部分） | **PASS** — `overall: PASS`，GATE_EXIT=0；首次单独跑 WEB-P1 时 ruff format/mypy 因其他会话在途的 `engine.py` 修改与 `web_retrieval_budget.py` 未格式化而 FAIL，后续已修复并由 WEB-P2 累计门禁复跑通过 |

- 全部用例使用 `httpx.MockTransport` 与固定 clock；无网络访问（`tests/harness/conftest.py` 封锁网络）。
- 明确 NOT RUN：真实 provider 调用、真实计费与速率限制、真实 DNS/代理行为。

## 4. 已知限制与风险

- 真实 provider 的搜索/抓取响应形状、费用与限流未实测；P1 只保证按 P0 契约投影与失败分类。
- 响应大小上限对 provider 实际 `Content-Length` 欺骗的防御依赖既有流式读取实现；本批只用模拟传输验证。
- 键盘错误码宇宙与 P2 的 HTTP 403 错误码（部署级）分属不同层：本批不发 HTTP。
- 前端未接入，默认不可在聊天使用（符合计划）。

## 5. 结论

WEB-P1 离线 Adapter 完成：固定地址/请求体、密钥只在发送边界解析、超时与大小上限、零自动重试、成功/失败/未知结果分类与计费状态均按 P0 契约落地；77 个契约测试通过，未发现越权、重复发送或敏感信息泄漏。真实网络与真实计费记为 NOT RUN。
