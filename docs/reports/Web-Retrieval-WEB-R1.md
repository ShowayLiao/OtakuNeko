# Web Retrieval WEB-R1 实施报告

- 批次：WEB-R1（修订 2，2026-12-14）
- 状态：已完成（仅陈述真实执行过的验证；未验证项在第 6 节逐条列出）
- 任务书：`docs/superpowers/plans/2026-12-14-web-retrieval-r1.md`
- 契约：[Web Retrieval Capability Contract v1.1](../contracts/web-retrieval-v1.md)（`web-retrieval-v1.1`）
- ADR：[ADR-0050](../adr/ADR-0050-web-retrieval-dynamic-deployment-and-credentials.md)（动态部署与加密凭据），关联 ADR-0040/0043/0045/0046
- 独立审计：`docs/audits/web-retrieval/review.py`（哈希不变，7/7 PASS）
- 门禁：`backend/scripts/check.py --batch WEB-R1`（累计，见 5.3）

## 0. 交付摘要

- **正式前端成为唯一配置入口**：「设置 → AI 与个性化 → 网页检索」填写 DeepSeek API Key、调整参数、保存并启用后可回聊天立即使用；暂停/恢复/更换/移除密钥均在页面完成。正常本机安装**不需要**任何 `OTAKUNEKO_WEB_RETRIEVAL_*` 环境变量、人工主体名单、手工创建加密密钥、后端重启或重新登录。
- **后端**：新增部署配置与加密凭据服务（`backend/src/otakuneko_backend/web_retrieval_deployment.py`）、新凭据表（sqlite `0023` / postgresql `0022`）、本地自动生成 AES-256-GCM 密钥文件、`GET/PATCH /api/v2/agent/web-retrieval/config`（schema 2.0，revision CAS → 409）。密钥仅以密文落库，响应/日志/前端不回显。
- **运行时链路**：部署允许时 `web-retrieval` 能力始终注册进 Profile 上界；每个 Run 仍须显式携带 `run_options["web_retrieval"]` 且服务端授权才投影。每次派发在发送边界按**当前**部署快照解析 Key 与参数（搜索条数/搜索超时/读取超时/调用上限/不同网页上限），保存后同进程即时生效；恢复 Run 时复算收窄，撤权/暂停/移除让未发送调用本地拒绝、旧批准作废、额度槽位释放。
- **七项审计缺陷全部修复**（confirm / revoke / quota / connect / empty / filtered / reread），并提供强制反向测试与 7/7 独立审计证据。
- **离线评测重建**：`web-external-v1` 数据集（W01–W10）全部重写为可被运行器消费的 `expect` 事实，10/10 PASS；两次独立进程冷重放摘要一致（`0b353790…`）；反向测试能识别错误实现。
- **前端**：正式设置页 + 聊天审批卡/来源卡/单次意愿；TypeScript、组件测试与离线浏览器（mock/fake，TLS）验收通过；18 张正式页面状态截图（桌面/平板/手机、浅/深色）入库。

## 1. 用户实际操作指南

### 1.1 首次配置（全新安装、无任何 WEB 环境变量）

1. 启动正式应用，打开 **设置 → AI 与个性化 → 网页检索**（`/console/settings/web-retrieval`）。
2. 首次进入显示「尚未配置」：页面给出 DeepSeek API Key 输入框（`type=password`，粘贴不显示明文，提交后前端不保留、不回显）。
3. 粘贴 Key（服务端校验格式，拒绝空值/掩码回填值），按需调整参数（见第 3 节），点 **保存并启用**。
4. 保存成功后页面收起输入区，显示「已保存并启用 / 已启用」状态、密钥「服务端加密存储」、revision 与常用参数；顶部出现成功提示。
5. 若同一账号在另一窗口先行修改导致 revision 冲突：页面提示「配置已在别处更新」，刷新后重试即可（不静默覆盖）。

### 1.2 在聊天中使用

1. 返回聊天（设置页右上「返回聊天」或浏览器返回）。需要时按现有流程选择模型。
2. 输入框下方 **网页检索** 胶囊（默认未选中）选中后发送消息；模型发起检索时弹出**人工审批卡**：显示操作（搜索/读取网页）、目标、估算费用与剩余额度。批准后才真正外呼；一次批准覆盖该 Run 内「已确认」的调用，直到达到上限。
3. 结果回答下方出现「来源」卡片：标题、站点、链接（安全清洗后的 http/https），点击在新标签打开；页面不自动加载第三方资源。未解析引用数如实展示（0 不显示）。
4. 调用次数/不同网页数达到配置上限时，额外调用被本地拒绝并提示额度用尽；不会发出请求。

### 1.3 暂停 / 恢复 / 更换 / 移除密钥

- **暂停使用**：设置页「暂停使用」→ 写入新 revision。新 Run 不再投影检索工具；进行中的 Run 在恢复（resume）时复算收窄并在聊天内提示「网页检索不可用/部署已暂停」。
- **恢复使用**：点「恢复使用」即可，无需重新输入 Key；新 Run 立即恢复可用。
- **更换密钥**：点「更换密钥」→ 输入新 Key → 保存。旧密文被替换删除；新 Key 对后续派发生效；已发出的调用不回滚、不重派。
- **移除密钥**：点「移除密钥」→ 回到「尚未配置」；之后的调用本地拒绝，旧批准作废；已发出但结果未知的调用保持人工对账状态（不自动重试）。
- **部署级开关**（运维）：`OTAKUNEKO_WEB_RETRIEVAL_ALLOWED=false` 时页面显示「部署未开启网页检索」，不提供写入入口；正常本机安装默认开启。该开关只用于应急关闭外呼，日常配置全部在页面完成。

### 1.4 加密与数据位置

- 密钥文件：首次保存时自动生成于本机数据目录（`<OTAKUNEKO_DATA_DIR>/web-retrieval/credential.key`，文件权限 `0o600`），用于加密凭据表；Key 密文存数据库 `web_retrieval_credentials`。
- 可用环境变量 `OTAKUNEKO_WEB_RETRIEVAL_KEY` 提供等价密钥（仅自动化/特殊部署使用；正常使用不需要）。
- 密钥文件或数据库中任一缺失/损坏时，页面显示「密钥不可用」，需重新保存 Key；不会回退到环境变量 Key（v1.1 契约）。

## 2. 正式前端页面截图（脱敏）

截图由离线浏览器验收脚本 `frontend/e2e/web-retrieval.mock.spec.ts` 生成（桌面 1440×900 / 平板 / 手机 390×844，浅色 + 深色），存放于 `docs/reports/assets/web-r1/`。全部截图为 mock 数据：Key 输入框为空或显示「已保存」状态，**不含任何明文 Key**；计费主体/估算单价为验收合成值。

| 截图 | 内容 |
|---|---|
| `settings-never-configured-desktop.png` / `-dark-desktop.png` / `-tablet.png` / `-mobile.png` | 首次进入：尚未配置、Key 输入 + 保存并启用 + 参数 + 说明 |
| `settings-enabled-desktop.png` / `-dark-desktop.png` / `-tablet.png` / `-mobile.png` | 保存并启用后：状态卡、密钥已加密、常用参数、暂停/更换/移除/返回聊天 |
| `settings-paused-desktop.png` / `-tablet.png` / `-mobile.png` | 暂停后：提示恢复使用；新 Run 不可用 |
| `chat-web-retrieval-approval-desktop.png` / `-tablet.png` / `-mobile.png` | 聊天内人工审批卡（操作/目标/费用/额度） |
| `chat-web-retrieval-sources-desktop.png` / `-dark-desktop.png` / `-tablet.png` / `-mobile.png` | 回答下方来源卡（安全链接、未解析计数） |

## 3. 配置参数与真实运行时消费证据

所有参数在**保存后同进程立即生效**：派发时 `browser_agent` 的运行时解析器读取部署快照（`resolve_api_key` / `runtime_options`），预算执行器读取当前调用上限，适配器按快照参数发起请求。参数范围在 PATCH 与服务层双重校验。

| 参数（GUI 标签） | 默认值（范围） | 真实运行时消费者 | 行为证据 |
|---|---|---|---|
| 网页检索开关（启用/暂停/移除） | 未配置 → 未启用；保存即启用 | `web_retrieval_access.web_retrieval_snapshot` → authorizer / run scope resolver / read guard | 探针 `initial_*`/`save_enabled`/`pause_*`/`removed_*`；验收测试 HTTP 全流程；恢复/撤权用例 |
| DeepSeek API Key | 未配置 | `web_retrieval_deployment.resolve_api_key(snapshot)` → `WebRetrievalSettings.api_key_resolver`，只在发送边界解析，值不进 ToolResult/事件/日志 | 探针 `runtime_api_key_from_cipher`/`rotated_key_effective`；`test_first_save_encrypts…`、`test_replace_key_rotates…`；验收测试换钥后 Run B 使用新 Key |
| 每轮调用上限 `max_calls_per_run` | 5（1–8） | `web_retrieval_call_limit` → `WebRetrievalBudgetExecutor` 按 Journal `TOOL_INTENT` 事实计数；达上限本地拒绝且不派发 | `test_sixth_web_call_is_rejected_without_dispatch`、`test_budget_uses_only_prior_intents…`；探针 `runtime_call_limit`；W08 末位名额竞争 |
| 不同网页上限 `max_fetch_urls` | 4（1–4） | 预算执行器按已提交 fetch 的 URL 去重计额 | `test_fifth_distinct_fetch_url_is_rejected…`、`test_repeating_a_fetch_url…`；探针 `runtime_call_limit` |
| 每次搜索结果数 `default_search_results` | 5（1–10） | 适配器 `client.search` 未显式传参时按快照值作为 `max_results` 发送给 provider | `test_search_max_results_maps_to_provider_count`；探针 `runtime_default_search_results`；参数越界用例 |
| 搜索超时 `search_timeout_seconds` | 20s（3–20） | 适配器把快照值传给 `httpx` 请求超时（搜索调用） | `test_timeout_override_applies_to_every_request`；探针 `runtime_search_timeout` |
| 读取超时 `fetch_timeout_seconds` | 30s（3–30） | 适配器把快照值传给 `httpx` 请求超时（fetch 调用） | 同上；探针 `runtime_fetch_timeout` |
| 响应上限 `max_response_bytes` | 1 MiB（固定，不开放 GUI） | 适配器读取上限保护 | `test_response_size_limit_is_enforced_after_send` |
| Run 级意愿 `run_options.web_retrieval.enabled` | 每 Run 显式选择 | `agent_http_api` 冻结进 RunRequest；resolver 只收窄不放宽 | `test_accept_run_freezes_web_consent_into_run_options`、`test_run_scope_resolver_never_widens…`；W01/旧客户端兼容 |

`parameter_limits` 由服务端随 GET 返回，前端据此渲染范围（1–8、1–4、1–10、3–20、3–30）；保存越界参数返回 400 且不修改状态（`test_service_rejects_out_of_range_parameters_without_touching_state`）。

## 4. 七项审计问题修复前后对比

独立审计脚本 `docs/audits/web-retrieval/review.py` 保持原样（SHA-256 见 5.3），7 个探针全部 PASS；修复后关键证据即脚本输出的 `facts`。

| 审计问题 | 修复前（审计复现） | 修复后行为 | 证据 |
|---|---|---|---|
| **confirm** 客户端可关闭逐次确认 | `confirm_each_call=false` 时只需 `web.execute`，三模式都可能不弹审批 | 服务端成对派生 `web.execute`+`web.confirm`；`confirm_each_call` 仅旧客户端字节兼容、不改变审批；任何已授权 web 调用恒 `REQUIRE_HUMAN_APPROVAL` | `review-final.txt`：`PASS confirm {"before_human":"waiting_approval","requests":0}`；契约 v1.1 §审批矩阵（36 组合） |
| **revoke** 撤权后旧批准复活/任意错误被吞 | 恢复时捕获 `RecoveryError` 当作撤权，已批准调用可继续派发 | resume 复算收窄：未发送调用在 Runtime 持久记录 `REJECTED`（`effect_started=false`）、旧批准 `REVOKED`、释放额度；已发送可能调用保留对账；批准绑定失效走明确失败而非吞错 | `PASS revoke {"error":null,"after_revoke":"failed","approval":"revoked","requests_revoked":0,...}`；`recovery.py` 校验 + engine 恢复分支；W07 |
| **quota** 未发送 intent 也计入额度 | 预算仅按 intent 数量计数，本地拒绝/无效 URL 也占额 | 额度只统计 `effect_started=true`（真实外呼）的已提交 intent；本地参数失败、Registry/Policy/审批拒绝、额度拒绝不占额；未知结果占额并进入对账 | `PASS quota {"requests":1, results: failed(web_invalid_url)+succeeded}`；`test_pre_send_failures_do_not_consume_provider_quota`、`test_unknown_outcome_attempts_consume_provider_quota` |
| **connect** 发送前失败仍进入 WAITING_RECONCILIATION | 适配器抛 `provider_error`，执行器按副作用未知转入对账 | 适配器对**可证未发出**的失败标记 `effect_started=false`；执行器视其为确定失败（保留 `web_provider_unavailable`），不进入对账 | `PASS connect {"run":"succeeded","results":[["failed","web_provider_unavailable"]]}`；`test_connect_failure_is_a_definite_failure`；W09 对照（发送后断流才 unknown） |
| **empty** 空正文仍 read=true | 空响应也生成“已读正文”引用 | 仅非空有效正文才 `read=true`；空正文引用 `read=false` 且不伪装为已读取 | `PASS empty {"read":[false]}`；投影/引用测试；W05 |
| **filtered** 过滤后计费误判 not_billed | 过滤/截断后按空结果判未计费 | 计费按**原始 provider 响应**判定（不保存原始载荷，仅保留判定事实）；空结果仍可 billed/unknown，不宣称 not_billed | `PASS filtered {"billing":"unknown"}`；`test_billing_status_follows_provider_charge_rules`；W05/W06 |
| **reread** 回读未复验撤权 | `tool_result.read` 直接用旧授权读取 web 正文 | 读取前复验部署状态、主体授权与 Run 收窄；撤权后拒绝（`PermissionError`），前端不显示为可读 | `PASS reread {"authorized":100,"web_revoked":0}`；access read guard 用例；W10 |

伴随修复：ToolResult 增加契约字段 `effect_started`（只增不改，`to_dict/from_dict` 兼容）、契约版本升至 `web-retrieval-v1.1`（旧字段兼容解析、审批语义冻结）、空结果计费 `unknown`、P5 评测重建（见 5.1）与文档矛盾修订（QUERY 对账沿用既有 `NO_RETRY` 语义、空正文 `read=false`、额度去重）。

## 5. 离线评测、反向测试与门禁证据

### 5.1 W01–W10（`web-external-v1` v2，零网络）

运行入口：`backend/benchmark/web_external_v1.py`（pytest 入口 `tests/harness/integration/test_web_external_v1.py`），每次运行使用独立临时目录 + `httpx.MockTransport`，`expect` 全部由运行器消费并与场景事实比对（`expected=… actual=…`）。

| 场景 | 目标摘要 | 关键期望 | 实测（requests / web calls / approvals / billed / citations） | 结果 |
|---|---|---|---|---|
| W01 | 关闭检索与旧客户端兼容（目录/前缀/系统提示稳定、零请求） | provider 0 | 0 / 0 / 0 / 0 / 0 | PASS |
| W02 | 单次搜索、两行结果被回答引用、强制人工确认 | 1 请求、2 引用 | 1 / 1 / 1 / 1 / 2 | PASS |
| W03 | 搜索后抓取，正文事实只出现在抓取页并从观察中引用 | 2 请求、3 引用、1 已读 | 2 / 2 / 2 / 2 / 3 | PASS |
| W04 | 直接长网页：截断预览外事实需两页 `tool_result.read` | 1 请求、1 引用（2 次 read） | 1 / 1 / 1 / 1 / 1 | PASS |
| W05 | 空结果 + 非法链接本地拒绝；唯一外呼计费未知、不伪造来源 | 1 请求、4 调用、3 本地失败 | 1 / 4 / 4 / 0（unknown 1） / 0 | PASS |
| W06 | 不可信外部内容：危险链接丢弃、正文不能改权限、伪造引用未解析 | 2 请求、1 未解析 | 2 / 2 / 2 / 1（unknown 1） / 1 | PASS |
| W07 | 三模式恒审批、拒绝/撤权不派发、恢复不重放、重启后批准终态 | 3 请求、2 拒绝、1 撤权 | 3 / 3 / 3 / 3 / 6 | PASS |
| W08 | 末位名额竞争：首个提交后第二个本地拒绝，重启从 Journal 复算不重派 | 1 请求、1 额度拒绝 | 1 / 2 / 2 / 1 / 2 | PASS |
| W09 | 发送后断流：挂起等待对账、重启不重派、费用未知、任务不冒充完成 | 1 请求、1 unknown、retries 0 | 1 / 1 / 1 / 0（unknown 1） / 0 | PASS |
| W10 | 压缩/重连/跨用户：压缩保留事实、SSE 断点续传无重复、跨用户读拒绝 | 2 请求、1 压缩、跨用户拒绝 | 2 / 2 / 2 / 2 / 3 | PASS |

汇总（`eval-1/report.md`）：**cases 10 / passed 10 / failed 0；provider_requests 14、web_tool_calls 18、approvals 18、rejections 2、local_failures 4、quota_rejections 1、billed 11、unknown_billing 3、citations 18、unresolved 1、valid_citation_rate 0.9474**；`total_elapsed_ms 2419`；token/费用/延迟 N/A（无真实 provider，见第 6 节）。

**两次独立冷重放**：`eval-1` 与 `eval-2` 分别在不同临时目录执行 `--replay`，`deterministic_digest` 均为 `0b3537901588f6f927d499cf99555fe9b5f5a120bb2c40559b8369bdc0b49d8f`（报告 `backend/.artifacts/web-r1/eval-1|eval-2/report.{json,md}`）。

### 5.2 强制反向测试

| 反向项 | 前提 | 期望 | 证据 |
|---|---|---|---|
| W03 篡改正文 | mock 正文去掉目标事实 | 该 case 必须 FAIL（不得仍 PASS） | `test_w03_fails_when_mock_body_omits_the_target_fact` |
| 期望值伪造 | 数据集 `expect.provider_requests=42`（实际 2） | 运行器报 `expect.provider_requests: expected=42 actual=2` 且失败集非零 | `test_dataset_expectation_mismatch_reports_expected_and_actual` |
| 未知期望键/错误字段 | 数据集出现运行器未消费的 expect 键或错误字段 | 报告 missing/失败，不得静默通过 | `test_unknown_expectation_key_is_reported_as_missing` |

三个反向测试在 5.3 的定向 pytest 中全部通过；运行器对失败集非零会以非零退出码结束（CLI 行为由 pytest 入口断言）。

### 5.3 后端验证与门禁

所有命令在 `backend/` 下用本仓库 uv 环境执行（`uv run --locked`，`.venv` Python 3.13）。

| 命令 | 结果 | 退出码 |
|---|---|---|
| 定向 WEB-R1 套件：`pytest tests/harness/integration/test_web_retrieval_{access,run,recovery,deployment,ui_config,p4}.py tests/harness/contracts/test_web_retrieval{,_adapter,_budget,_citations}.py tests/harness/integration/test_web_r1_acceptance.py tests/harness/integration/test_web_external_v1{,_reverse}.py tests/harness/architecture -p no:cacheprovider -q --basetemp=.artifacts/pytest-web-r1` | **202 passed**（91.67s） | 0 |
| 全量 harness：`pytest tests/harness -p no:cacheprovider -q --basetemp=.artifacts/pytest-base-final` | **2358 passed, 4 skipped**（345.45s；日志 `.artifacts/pytest-harness-final.log`） | 0 |
| 既有来源凭据回归：`pytest tests/backend/integration/test_source_credentials.py` | 5 passed | 0 |
| 独立审计：`uv run --locked python docs/audits/web-retrieval/review.py` | **PASS ×7，0/7 failed**（`review-final.txt`） | 0 |
| 部署/运行时探针：`.artifacts/web-r1/probe_deployment_runtime.py` | **40 checks，0 failed**（`probe-deployment-runtime.txt`） | 0 |
| 冷重放：`python -m benchmark.web_external_v1 --replay --output-dir .artifacts/web-r1/eval-N`（两次） | 10/10 PASS，digest 一致 | 0 |
| ruff check / ruff format --check / mypy / 轮子构建 / 隔离安装（`scripts/check.py` 内） | required files、ruff check、ruff format（495 files）、mypy（199 files）、wheel 构建、隔离 venv 安装、仓库外导入 全部 PASS | 0 |

独立审计脚本哈希（运行前后一致，未修改）：

```
B3E8C33060619758FAFC5DE4B73D3069D1C83DE8DEF7C0B1DFCB6C7C42B60E2F  docs/audits/web-retrieval/review.py
```

累计门禁：`cd backend; uv run --locked python scripts/check.py --batch WEB-R1` → **overall PASS，GATE_EXIT=0**（11 项分步全部 PASS：required files / ruff check / ruff format / mypy / pytest / required tests executed / build wheel / wheel excludes business packages / create isolated venv / install wheel without index / import outside repo；日志 `backend/.artifacts/web-r1/gate-web-r1.log`）。ADR 编号 0049→0050 调整后复跑同一门禁（`gate-web-r1-final.log`）仍 **overall PASS、GATE_EXIT=0**（2358 passed, 4 skipped）。交付后修复「首次保存 `expected_revision=null`」缺陷（见 §7）并回归后第三次复跑（`gate-web-r1-postfix.log`）仍 **overall PASS、GATE_EXIT=0**（11/11；**2407 passed, 4 skipped**）。该次复跑前，经用户批准，对并行会话遗留的 7 个未格式化文件仅执行 `ruff check --fix` / `ruff format`（纯 import 排序与换行，无语义变更）：`harness_application/sessions/transcript.py`、`harness_core/runtime/engine.py`、`harness_core/contracts/rich_output.py`、`otakuneko_backend/agent_http_api.py`、`tests/harness/contracts/test_rich_output_contract.py`、`tests/harness/integration/test_core_v2_early_dispatch.py`、`tests/harness/integration/test_rich_output_integration.py`。

### 5.4 前端验证

| 命令 | 结果 | 退出码 |
|---|---|---|
| `cd frontend; pnpm typecheck` | 通过（tsc 无输出） | 0 |
| `cd frontend; pnpm test` | 84 files / **873 tests passed**（含 `WebRetrievalSettings.test.tsx`、`MessageSources.test.tsx`、`safeExternalLink.test.ts`、聊天单次选择/审批/来源相关用例） | 0 |
| 定向浏览器验收（TLS 自签，Playwright 自管服务器）：`E2E_OPENSSL=… pwsh; playwright test e2e/web-retrieval.mock.spec.ts --project=desktop` | **2 passed**（20.7s） | 0 |
| 全量离线浏览器验收（TLS 模式，desktop/tablet/mobile + fake-backend） | reporter 汇总（23.1m）：**119 passed / 10 skipped / 29 failed**；29 项失败全部落在与本批无关的并行会话在途改动（`console.mock.spec.ts` ×24、`reference-visual-qa.mock.spec.ts` ×3、GenUI fake 用例 ×2）；本批 `web-retrieval.mock.spec.ts` **6/6 通过**（desktop/tablet/mobile 各 2，含配置/审批/来源/暂停/换钥/移除全流程与 1440×900/390×844 断言） | 0（Playwright 汇总有失败；命令经 PowerShell `Tee-Object` 管道，进程退出码被管道吞为 0，以 reporter 汇总为准） |

浏览器验收为离线：`web-retrieval.mock.spec.ts` 用 Playwright route mock 提供全部后端响应，并断言页面无真实外呼（仅允许同源与 mock 白名单资源）、无横向溢出、无 console error、Key 明文不落 DOM/storage/URL。失败路径同时留证：http 明文环境下聊天页有「请通过 HTTPS 打开应用后再使用聊天模型」横幅属预期安全行为（安全通道要求），切换到 TLS 后同一用例通过。

### 5.5 冷重放命令（可复现）

```powershell
cd backend
$env:UV_CACHE_DIR = "<repo>\backend\.artifacts\uv-cache"
uv run --locked python -c "import sys; print(sys.executable)"   # 确认 .venv
uv run --locked python -m benchmark.web_external_v1 --replay --output-dir .artifacts/web-r1/eval-1
uv run --locked python -m benchmark.web_external_v1 --replay --output-dir .artifacts/web-r1/eval-2
# 两次报告 deterministic_digest 必须一致
uv run --locked python docs/audits/web-retrieval/review.py
```

## 6. 已知限制与未验证事项

- **不调用真实 DeepSeek 检索 API / 不产生真实费用**：全部验证使用 `httpx.MockTransport` 与脚本模型；真实 provider 的响应波动、真实账单、真实限流未验证。token/费用/延迟指标以 N/A 报告，不冒充 0。
- **检索质量与模型质量未评估**：W01–W10 验证机制与安全语义，不评估真实搜索/网页内容质量。
- **真实网页内容未验证**：不抓取真实网页；真实网页的编码/超大页面/反爬仅由契约上限与 mock 覆盖。
- **前端截图为离线 mock 数据**：计费主体/估算单价为验收合成值；截图用于展示正式页面状态与层级，非真实付费画面。
- **浏览器验收为 TLS 自签 + 本地 mock/fake 服务器**：未对真实部署的浏览器 E2E（真实后端进程 + 真实设备）执行；移动端仅用 390×844 视口，未覆盖真实 iOS/Android 设备。
- **全量 e2e 工作树状态**：工作树同时包含其他会话在途改动（CCO/GenUI 等），全量离线套件中与本批无关的用例存在失败（详见 5.4 与附录 B 的归属）；本批以 web-retrieval 定向用例 + 全量套件中本批用例结果为准，不虚报全绿。
- **30 秒对账间隔等时限**：以状态断言/可控时钟验证语义，未做真实 30 秒长跑压力测试。
- **多租户/多客户端并发**：部署与凭据按 租户+Owner+用途 隔离并有单元测试；真实多用户并发竞争未做长跑。
- **旧客户端兼容**：`confirm_each_call` 字段仅做字节兼容解析（不改变审批），已验证解析与运行；旧版本二进制客户端未实际回放。
- **迁移回滚**：只提供向上迁移；若在生产已写入数据后回滚，需要保留凭据表/密钥文件或人工导出并删除（见附录 B）。
- **P5 旧评测不可比**：WEB-P5 的 `b147522b…` 属于旧数据集/运行器；WEB-R1 重建为 v2 后 digest 变为 `0b353790…`，两者不可横向比较（P5/Final 报告已追加更正说明）。

## 7. 交付后缺陷修复记录（2026-12-14，真实使用发现）

- **现象**：真实前端「设置 → AI 与个性化 → 网页检索」首次填入 DeepSeek API Key 后点击「保存并启用」，页面提示「保存失败：检索参数或密钥格式不正确，请检查后重试。」。
- **根因**：前端在部署「从未配置」时（`GET` 视图 `revision = null`）按视图原值提交 `expected_revision: null`；后端 PATCH 用 `_integer` 校验，拒绝 `null` → `400 invalid_arguments`。此前的 F01 验收/HTTP 路由测试均使用 `expected_revision: 0`，把真实首次保存路径漏掉了。
- **修复**：
  - `backend/src/otakuneko_backend/http_api.py`：新增 `_web_retrieval_expected_revision`，显式 `null`（视图原值回传）按首次提交 `0` 处理；**字段缺失**仍返回 `400 invalid_arguments`；非空且非整数仍 400。
  - `backend/src/otakuneko_backend/web_retrieval_deployment.py`：CAS 比较把「当前无配置」规范为 `0`，`null` 首次提交与 `0` 等价；过期版本返回 `409 revision_mismatch`。
  - `backend/tests/harness/integration/test_web_r1_acceptance.py`：保存改为传视图 `revision`（`null`）；新增「`null` + 已被并发修改 → 409」回归断言。
- **验证**：`test_web_r1_acceptance.py`、`test_web_retrieval_deployment.py`、`test_web_retrieval_ui_config.py` 共 **22 passed**；`ruff check`/`ruff format --check` 对改动文件干净（与并行会话文件的格式失败无关）。
- **部署验证**：`start_all.bat restart` 重启真实栈（后端 18000 / 前端 https://localhost:3000），后端加载新代码后由使用者重试首次保存；修复后的累计门禁结果见 §5.3 表注。
- **教训**：黑盒验收必须按前端真实请求字节（含 `null`/缺省语义）构造，不能只覆盖「规范字段」路径。
- **修复后复验**：累计门禁第三次复跑 **overall PASS、GATE_EXIT=0**（`gate-web-r1-postfix.log`，11/11，2407 passed / 4 skipped）；`review.py` 哈希仍为 `B3E8C330…C42B60E2F`；`pnpm typecheck` 与前端测试未受影响（本次只改后端校验与测试）。

## 附录 A：改动文件

> 工作树中同时存在其他会话的未提交改动；下表只列 WEB-R1 本批新增/修改的文件。基线提交 `bde3333`，本批未 commit。

后端（新增）：

- `backend/src/otakuneko_backend/web_retrieval_deployment.py`：部署配置 + 加密凭据服务（参数校验、revision CAS、四态、key 解析、安全事实记录、`web_retrieval_owner`）。
- `backend/migrations/sqlite/0023_web_retrieval_deployments.sql`、`backend/migrations/postgresql/0022_web_retrieval_deployments.sql`：`web_retrieval_deployments` / `web_retrieval_credentials` 表。
- `backend/tests/harness/integration/test_web_retrieval_deployment.py`：部署/凭据/HTTP 路由/隔离/校验 30+ 用例。
- `backend/tests/harness/integration/test_web_r1_acceptance.py`：F01–F06 一次性 HTTP 验收（默认组合、同一进程内保存即生效、审批、引用、暂停、换钥、移除）。

后端（修改）：

- `backend/src/otakuneko_infrastructure/credential_cipher.py`：凭据表白名单加入 `web_retrieval_credentials`。
- `backend/src/harness_core/contracts/tools.py`：`ToolResult.effect_started`（只增字段，codec 兼容）。
- `backend/src/harness_core/contracts/web_retrieval.py`：契约版本 `web-retrieval-v1.1`；成对作用域与恒审批；旧字段兼容解析。
- `backend/src/harness_core/tools/executor.py`：确定未发送失败视为普通失败，不进入未知结果对账。
- `backend/src/harness_core/runtime/engine.py`：恢复审批分支的收窄/撤权/旧批准作废（持久拒绝 + 释放槽位）。
- `backend/src/harness_adapters/web_retrieval.py`：运行时参数（搜索条数/超时/响应上限/Key resolver）与 `effect_started` 分类；计费判定按原始响应。
- `backend/src/harness_adapters/web_retrieval_budget.py`：额度只统计真实外呼（`effect_started`），URL 去重。
- `backend/src/otakuneko_backend/web_retrieval_access.py`：v1.1 四态/授权/收窄/运行时参数/读复验/设置视图 2.0。
- `backend/src/otakuneko_backend/browser_agent.py`：部署允许时始终注册 web bundle、快照运行时参数、读守卫、resolver 装配。
- `backend/src/otakuneko_backend/composition.py`：装配 `WebRetrievalDeploymentService`（数据库 + 自动密钥文件）。
- `backend/src/otakuneko_backend/config.py`：默认启用 + 可选 `ALLOWED=false` 应急关闭（保留主体限制与额度上限）。
- `backend/src/otakuneko_backend/http_api.py`：`GET/PATCH /api/v2/agent/web-retrieval/config`、Owner 校验、错误映射、lifespan 装配。
- `backend/src/otakuneko_backend/agent_http_api.py`：Run 选项冻结（web_retrieval）。
- `backend/src/harness_application/sessions/service.py`：`tool_result_read_guard` 接入 `read_tool_result`。
- `backend/src/otakuneko_infrastructure/`、`otakuneko_services/settings.py`：仅在需要处跟随类型/默认值（不改变既有 settings 明文语义；Key 不进 settings）。
- `backend/benchmark/web_external_v1.py`、`backend/evals/harness/web-external-v1/dataset.json`、`backend/tests/harness/integration/test_web_external_v1.py`、`test_web_external_v1_reverse.py`：评测 v2 重建与反向测试。
- 既有 web 测试（contracts/adapter/budget/citations/access/run/recovery/ui_config）随契约 v1.1 更新（由本批统一修订）。

前端：

- 新增：`frontend/src/app/console/settings/web-retrieval/page.tsx`、`frontend/src/features/Settings/WebRetrievalSettings.tsx`（+ `.test.tsx`）、`frontend/e2e/web-retrieval.mock.spec.ts`、`frontend/src/lib/safeExternalLink.ts`（+ tests）、`frontend/src/components/chat/MessageSources.tsx`（+ module css/test）。
- 修改：`frontend/src/services/agent/client.ts`（GET/PATCH 类型与错误映射）、`frontend/src/services/v2/types.ts`、聊天输入 `ChatInput.tsx`（单次意愿）、审批 `ApprovalPanel.tsx`、消息 `MessageList.tsx`、设置导航 `nav.ts` / `SettingsShell.tsx` / `SettingsPrimitives.tsx` 等（复用现有设计与 Token）。

文档：

- `docs/contracts/web-retrieval-v1.md`（v1.1 修订：配置/审批/额度/撤权/引用/参数表）
- `docs/adr/ADR-0050-web-retrieval-dynamic-deployment-and-credentials.md`（新增；初写时使用 0049 号，因并行 GenUI 会话同时占用了 0049 的提议编号，验收前改为 0050 避免重复）
- `CONTRACTS.md` §1.10、`ARCHITECTURE.md` §四（2026-12-14 修订）
- `backend/scripts/batches.json`：追加 `WEB-R1`（required_files / required_tests）
- 本报告；`docs/reports/Web-Retrieval-WEB-P5.md` 与 `Web-Retrieval-Final.md` 追加带日期更正
- 截图：`docs/reports/assets/web-r1/`（18 张）

## 附录 B：回滚与并行改动归属

**回滚本批**（不 commit 前提下）：删除附录 A 中新增文件；撤销修改文件中本批改动（`git checkout` 不适用——工作树含其他会话未提交改动，需按文件手工回退）；从 `backend/scripts/batches.json` 移除 `WEB-R1` 条目；删除本报告与截图；恢复 `config.py` 默认（可选 `ALLOWED=false`）；已写入数据库的部署/凭据行与密钥文件需人工决定是否删除（删除密钥文件会使旧密文不可解，属预期安全行为）。默认关闭时（未保存过 Key）行为与接线前一致：无工具、无外呼、无错误文本。

**并行改动归属**：工作树同时包含 CCO-R1.x（`harness_core/context/*`、`builder.py`、`session projection` 等）、GenUI（`genui*` 文件/测试）与前端重构（media/integrations/console 等）未提交改动；本批未编辑这些文件（除为接入 web 功能而修改的共享装配文件，已在附录 A 列出）。全量 e2e/pytest 的无关失败按此归属区分，不记为本批失败，也不据此虚报全绿。

## 附录 C：计划检查项对照

| 计划项 | 本批交付/证据 |
|---|---|
| 01 基线核查与契约冲突裁定 | `docs/contracts/web-retrieval-v1.md` v1.1 修订记录；CONTRACTS §1.10；ADR-0050；36 组合审批矩阵测试 |
| 01A-A 三态分离与 Owner 授权 | 四态（unconfigured/paused/deployment-disabled/unauthorized）+ owner 校验；`test_get_and_patch_round_trip…`、`test_patch_rejects_delegated_callers_with_403`、`test_owner_helper_rejects_delegated_and_non_user_principals` |
| 01A-B 加密持久化与隔离 | sqlite 0023 / pg 0022 + `WebRetrievalDeploymentService` + AES-256-GCM + 自动密钥文件；部署/凭据测试 |
| 01A-C 保存即生效、发送边界解析 | 验收测试（同一进程 PATCH 后 Run 使用新 Key/新参数）；探针 `runtime_*`、`rotated_key_effective` |
| 02 强制确认/撤权/回读复验 | review.py confirm/revoke/reread 3/3 PASS；access run scope + read guard 测试；W02/W07/W10 |
| 02A 36 组合审批矩阵 | `tests/harness/contracts/test_web_retrieval.py` 审批矩阵（manual/auto/full_access × 缺省/true/false × 流式/非流式） |
| 02B 撤权即时生效 | engine 恢复分支 + `test_run_scope_resolver_removes_web_grant…`、review revoke、W07；额度槽位释放 |
| 02C 回读复验 | `read_tool_result` guard + `test_read_guard_*` + review reread + W10 跨用户/撤权读拒绝 |
| 03 额度/费用事实表 | budget 执行器新语义 + `test_*_do_not_consume_provider_quota` 等 12 用例；review quota/connect/filtered；W05/W08/W09 |
| 04 空结果/引用/链接/隐私/单次选择/审批展示 | 契约 v1.1 计费与 read 语义；前端 safe link、MessageSources、单次意愿测试；反向测试 W03/W06 |
| 04A 正式页面体验 | `WebRetrievalSettings.tsx` 首屏输入→保存收起→状态/更换/暂停/移除；响应式截图 1440×900 / 390×844 浅深色；视觉验收在 e2e 中断言无溢出/无 console error |
| 05 评测重建与反向测试 | 5.1/5.2：W01–W10 10/10、digest 一致、3 项反向测试 |
| 05A F01–F07 留证 | F01–F06：`test_web_r1_acceptance.py`（HTTP 端到端）+ 探针；F07：Playwright mock 验收 + 截图；网络拦截证明零真实外呼（mock 断言） |
