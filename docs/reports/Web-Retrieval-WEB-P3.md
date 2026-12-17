# Web Retrieval WEB-P3 验收报告

- 批次：`WEB-P3`（前端：网页检索设置页、聊天入口与人工确认展示）
- 日期：2026-12-13
- 计划：[Web Retrieval](../superpowers/plans/2026-12-13-web-retrieval.md) §4（WEB-P3）
- 契约：[Web Retrieval v1](../contracts/web-retrieval-v1.md) §11.7–§11.8
- 决策：[ADR-0045](../adr/ADR-0045-web-retrieval-gui-projection.md)
- 基线 HEAD：`bde3333`（分支 `refactor/unified-tool-registration`；工作树含本批与并行批次未提交改动，未提交 commit）

## 适用规范

| 规范 | 路径 | 本批适用点 |
|---|---|---|
| 仓库工程规范 | `AGENTS.md` | Python 验证只用 `backend/` 的 uv 环境；只执行指定批次；报告写 `docs/reports/` |
| 架构 | `ARCHITECTURE.md` | 信任边界；Core 不导入 Web 框架；GUI 不是授权来源 |
| 契约 | `CONTRACTS.md` | 契约变更走增量流程；旧客户端字节兼容 |
| ADR | `docs/adr/ADR-0001.md`、`ADR-0040`、`ADR-0043`、`ADR-0045` | 能力边界、服务端同意与额度、GUI 投影 |
| 前端规范 | `frontend/AGENTS.md` | 最小改动、复用现有组件、相关测试一次验证 |
| 计划 | `docs/superpowers/plans/2026-12-13-web-retrieval.md` | P3 四个检查项与放行条件 |

## 实现内容

### 后端（仅只读投影与偏好键，不新增授权来源）

- `backend/src/otakuneko_backend/config.py`：新增两个部署展示字段 `web_retrieval_billed_principal`（默认 `deployment_owner`）与 `web_retrieval_estimated_unit_price`（默认空=未知），从 `OTAKUNEKO_WEB_RETRIEVAL_BILLED_PRINCIPAL` / `OTAKUNEKO_WEB_RETRIEVAL_ESTIMATED_UNIT_PRICE` 解析；只作 GUI 展示，不参与计费或授权判定，Provider 密钥仍只在发送边界读取。
- `backend/src/otakuneko_services/settings.py`：新增设置 key `web_retrieval`，默认 `{"allow_paid_calls": false, "confirm_each_call": true}`；校验只接受这两个布尔键，其他形状（缺键、多键、非布尔）返回 `invalid_setting`；写入走既有幂等 `PATCH /api/v2/settings`。
- `backend/src/otakuneko_backend/web_retrieval_access.py`：新增 `web_retrieval_preferences()`（非法值 fail-closed 回落默认）与 `web_retrieval_settings_view()`（部署事实 + 调用者自己的偏好；复用唯一部署判定入口，不含密钥、Endpoint 或其他主体配置）。
- `backend/src/otakuneko_backend/http_api.py`：新增 `GET /api/v2/agent/web-retrieval/config`，返回 `schema_version`、`deployment`（可用性、原因码、计费主体、估算单价、密钥是否配置、上限）与 `preferences`；读设置复用既有 service 与权限检查（`settings.read`）。
- `backend/tests/harness/integration/test_web_retrieval_ui_config.py`：5 个测试固定 fail-closed 默认值、设置校验、三种不可用原因码顺序、投影不含密钥/Endpoint、只读展示字段来源。

### 前端（`frontend/src/**`）

- 新增 `features/Settings/WebRetrievalSettings.tsx` + `WebRetrievalSettings.test.tsx`、`app/console/settings/web-retrieval/page.tsx`；`features/Settings/nav.ts` 在“AI 与个性化”组注册“网页检索”，`SettingsShell.test.tsx` 导航断言最小更新。
- `services/agent/client.ts`：`getWebRetrievalConfig()`（读取 §11.7 投影）、`acceptRun` 顶层 `web_retrieval:{enabled:true, confirm_each_call}`（关闭时不携带）；类型与不可用原因中文文案。
- `services/v2/types.ts`：`SETTING_KEYS` / `Settings` 扩展 `web_retrieval`。
- `components/chat/ChatInput.tsx`：agentMode 下“网页检索”入口；不可用/加载中禁用并展示原因；当前 Run 只读展示“已允许 / 已调用 N 次”。
- `components/chat/index.tsx`：随身份读取配置；开关默认取偏好 `allow_paid_calls`；发送与重试时冻结本次 Run 意愿（运行中切换只影响下一次）；由 activities 中 `capabilityId === "web-retrieval"` 的 tool 事件派生已调用次数；审批面板传入估算单价与单 Run 上限。
- `components/chat/ApprovalPanel.tsx` + CSS：仅 `capability_id === "web-retrieval"` 的审批增加“付费网页检索”区块（query/url、估算单价、单 Run 上限）；其他工具审批行为不变，未新增 RPC 字段。
- `components/chat/Composer.module.css`、`lib/activityTimeline.ts`：入口样式与工具名映射 1 行。

## 验证（实际命令与退出码）

环境：backend 使用 `backend/.venv`（`uv run --locked python -c "import sys; print(sys.executable)"` 输出 `E:\...\OtakuNeko-Rebuild\backend\.venv\Scripts\python.exe`）；frontend 在 `frontend/` 下执行。

| 命令 | 结果 | 退出码 |
|---|---|---|
| `uv run --locked python -m pytest tests/harness/integration/test_web_retrieval_ui_config.py tests/harness/integration/test_web_retrieval_access.py -q -p no:cacheprovider --basetemp=backend/.artifacts/pytest-p3` | PASS，21 passed | 0 |
| `uv run --locked python -m ruff check src/otakuneko_backend/config.py src/otakuneko_backend/web_retrieval_access.py src/otakuneko_backend/http_api.py src/otakuneko_services/settings.py tests/harness/integration/test_web_retrieval_ui_config.py` | PASS，All checks passed | 0 |
| `uv run --locked python -m ruff format --check`（同上 5 文件） | PASS，5 files already formatted | 0 |
| `uv run --locked python -m mypy src/harness_core src/harness_adapters src/harness_application src/harness_host` | PASS，198 source files no issues | 0 |
| `pnpm typecheck`（`frontend/`） | PASS | 0 |
| `pnpm test src/services/agent/client.test.ts src/components/chat/ChatInput.test.tsx src/components/chat/index.test.tsx src/features/Settings/WebRetrievalSettings.test.tsx` | PASS，4 files / 97 tests | 0 |
| `uv run --locked python scripts/check.py --batch WEB-P3` | 见“门禁结果” | — |

## 合同、安全与架构审查

- **GUI 不是授权来源**：所有 Run 准入仍由服务端 §11.2/§11.3 复验；前端只决定“是否携带本次意愿”，关闭态不携带；打开后仍受服务端双闸门、收窄、审批与额度约束。
- **无扩权路径**：新增接口只有 GET 投影；设置 key 只允许两个布尔偏好，不能改变部署开关、授权名单、额度或计费主体；后端复用唯一部署判定入口与既有权限检查。
- **Secret 边界**：投影不返回 Provider 密钥、Endpoint、其他主体配置；`key_configured` 只是布尔；测试断言序列化结果不含密钥与地址。计费主体与单价为部署声明字符串，不写 0、不伪造金额。
- **旧客户端兼容**：`RunRequest.to_dict()` 字节形状未变；不带 `web_retrieval` 的请求体与既有客户端行为不变；前端关闭态不发送该字段。
- **Core 边界**：未修改 `backend/src/harness_core/`、`harness_adapters/`、`harness_application/`、`harness_host/`；本批只改 `otakuneko_backend/`、`otakuneko_services/` 与前端。
- **运行中冻结**：意愿在发送/重试时取值冻结；运行中改偏好或开关不影响当前 Run；已在 Run 中记录的允许事实不被后续切换改写。
- **审批呈现**：只增强展示，不改判定；策略 `web-retrieval.confirmation` 与 `require_human_approval` 的强制语义仍由 Host 注册式策略决定。

## 门禁结果

`uv run --locked python scripts/check.py --batch WEB-P3`（累计校验 WEB-P0…WEB-P3 及更早批次；日志 `.artifacts-webp3-gate.log`）：

| 步骤 | 结果 | 证据 |
|---|---|---|
| required files | PASS | 累计声明文件全部存在 |
| ruff check | PASS | `All checks passed!`（src 四包 + tests/harness + scripts） |
| ruff format --check | PASS | `483 files already formatted` |
| mypy | PASS | `Success: no issues found in 198 source files` |
| pytest | PASS | `2199 passed, 4 skipped`（189.97s；skip 为 2 个无 schema_version 合同 fixture + 2 个需 `HARNESS_LIVE_MODEL_TESTS=1` 的真实模型测试） |
| required tests executed | PASS | `tests/harness/integration/test_web_retrieval_ui_config.py` 已在 JUnit 中执行 |
| build wheel / 隔离安装 / 仓库外导入 | PASS | `harness_core-0.1.0` 构建、无索引安装、`import harness_core...` 且业务包不可见 |

**overall: PASS，GATE_EXIT=0。**

## P3 计划检查项对照

| 计划检查项（§4 WEB-P3） | 证据 |
|---|---|
| 设置页：可用性、付费主体、估算单价、允许付费调用、逐次确认、额度；只读密钥状态，不回显密钥；不能改端点或他人账户 | `WebRetrievalSettings.tsx` + 4 个组件测试；后端投影 5 个测试断言无密钥/Endpoint；设置仅两个布尔键 |
| 聊天入口：发送时固定本次选择，展示当前 Run 实际状态，区分“已允许/已调用”，运行中切换不影响已创建 Run | `ChatInput.test.tsx`（toggle 与 Run 状态）、`index.test.tsx`（发送时冻结 RunRequest、重试冻结）、`client.test.ts`（顶层请求体） |
| 审批面板：工具、搜索词/网址、费用提示与剩余额度；确认/拒绝/超时走原命令；批准参数与派发参数一致 | `ApprovalPanel.tsx` 仅对 `web-retrieval` 增强展示；拒绝/超时/参数一致性仍由 P0/P2 合同与审批策略测试覆盖（gate 中执行） |
| 测试：未配置/授权撤销/首次开启/主动关闭/连续发送/换会话/切换账号/重连/重试为新 Run/桌面与窄屏布局；检查本地存储、请求体、事件无密钥 | 已覆盖：未配置（`web_retrieval_unconfigured` 原因文案与投影）、首次开启/主动关闭（偏好与冻结）、重试为新 Run（`index.test.tsx`）、请求体无密钥（`client.test.ts`）。**NOT RUN**：真实浏览器逐项人工验收（换会话/切换账号/重连/窄屏布局的视觉与真实浏览器存储巡检）——本批无浏览器自动化工具，且该验收属人工步骤。 |


## 已知风险与 NOT RUN

- **真实浏览器人工验收**：未在真实前端页面（`pnpm dev` + 浏览器）逐项验收；本批以 `pnpm typecheck` 与组件/页面测试为证据。真实 UI 观感由用户最终确认。
- **真实 Provider / 真实计费**：不在 P3；仍为 NOT RUN（需 Owner 单独授权）。
- **跨会话并发**：工作树同时包含其他会话的未提交改动（如 `components/chat/MessageList.tsx` 既有大改、`docs/adr/ADR-0044-*`、CCO-P4/P5 登记）；本批未触碰其文件，门禁为累计校验，若并行批次文件缺失或失败会体现为门禁失败。
- **前端测试不进门禁**：`check.py` 只校验 backend `required_tests`；前端 97 tests 为独立证据，不替代 backend 合同门禁。
- **R1（Plan P3 边界）**：来源卡回读、正文引用与 Inspector 属 P4；P3 只展示部署事实、Run 意愿与审批提示。

## 修改文件

后端：`backend/src/otakuneko_backend/config.py`、`backend/src/otakuneko_backend/web_retrieval_access.py`、`backend/src/otakuneko_backend/http_api.py`、`backend/src/otakuneko_services/settings.py`、`backend/tests/harness/integration/test_web_retrieval_ui_config.py`。

文档：`docs/adr/ADR-0045-web-retrieval-gui-projection.md`、`docs/contracts/web-retrieval-v1.md`（§11.1 环境变量、§11.7–§11.8）、`docs/reports/Web-Retrieval-WEB-P3.md`。

前端：`frontend/src/features/Settings/WebRetrievalSettings.tsx`、`frontend/src/features/Settings/WebRetrievalSettings.test.tsx`、`frontend/src/app/console/settings/web-retrieval/page.tsx`、`frontend/src/features/Settings/nav.ts`、`frontend/src/features/Settings/SettingsShell.test.tsx`、`frontend/src/services/agent/client.ts`、`frontend/src/services/agent/client.test.ts`、`frontend/src/services/v2/types.ts`、`frontend/src/components/chat/ChatInput.tsx`、`frontend/src/components/chat/ChatInput.test.tsx`、`frontend/src/components/chat/index.tsx`、`frontend/src/components/chat/index.test.tsx`、`frontend/src/components/chat/ApprovalPanel.tsx`、`frontend/src/components/chat/ApprovalPanel.module.css`、`frontend/src/components/chat/Composer.module.css`、`frontend/src/lib/activityTimeline.ts`。

批次登记：`backend/scripts/batches.json` 追加 `WEB-P3`（required_files 为上面后端/文档文件；required_tests 为 `tests/harness/integration/test_web_retrieval_ui_config.py`；前端文件不进入门禁 required_files，因为 check.py 的 required_files 仅支持仓库根/backend 相对路径）。
