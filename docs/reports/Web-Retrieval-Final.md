# Web Retrieval 计划完成报告

- 计划：[2026-12-13-web-retrieval.md](../superpowers/plans/2026-12-13-web-retrieval.md)（P0–P5）
- 日期：2026-12-13
- 基线 HEAD：`bde3333`（分支 `refactor/unified-tool-registration`；工作树含并行批次未提交改动，未提交 commit）
- 最终批次：`WEB-P5`（累计门禁见 §3）
- 结论：P0–P5 交付物全部完成（契约/Provider/组合与审批/前端/投影与 Inspector/离线评测），P0、P2、P3、P4 门禁 PASS，P1 经 P2–P4 累计门禁复验；WEB-P5 的累计门禁因并行上下文批次在途未提交改动失败（失败项与 web-retrieval 无关），未宣称最终放行。真实 Web Provider/真实在线运行按计划保持 NOT RUN（需 Owner 单独授权）。

## 1. 批次与交付物

| 批次 | 主题 | 报告 | 门禁 |
|---|---|---|---|
| WEB-P0 | 契约与准入（版本/能力/错误码/fixture） | [WEB-P0](Web-Retrieval-WEB-P0.md) | PASS |
| WEB-P1 | Provider 适配（httpx、地址过滤、鉴权分离、超时/大小/无自动重试） | [WEB-P1](Web-Retrieval-WEB-P1.md) | PASS（经 P2–P4 累计门禁复验；首批单独运行曾受并行批次在途改动阻塞） |
| WEB-P2 | 组合/授权/三模式审批/额度与临时 SQLite 键 | [WEB-P2](Web-Retrieval-WEB-P2.md) | PASS |
| WEB-P3 | 设置/聊天/ApprovalPanel 前端接入 | [WEB-P3](Web-Retrieval-WEB-P3.md) | PASS |
| WEB-P4 | 来源投影、正文 Artifact 回读、Inspector 有界事实 | [WEB-P4](Web-Retrieval-WEB-P4.md) | PASS |
| WEB-P5 | 数据集 `web-external-v1`、离线运行器、冷重放、最终报告 | [WEB-P5](Web-Retrieval-WEB-P5.md) | 范围自测 PASS；累计门禁 FAIL（并行批次在途阻塞，见 §3） |

## 2. 各阶段结果摘要

### P0 契约与准入

- `harness_core/contracts/web_retrieval.py`：`WebRetrievalRunOptions`/`WebRetrievalGrant`/`WebRetrievalError`/`WebSourceReference`/`WebSourceCitation` 等版本化契约（`web-retrieval-v1`），严格解析、未知字段拒绝、`web-retrieval-consent-required`/`web-retrieval-not-authorized` 等稳定错误码；`harness_core/tools/web_retrieval.py` 能力定义（`web-retrieval` v1.0.0，`search`/`fetch`，READ、无自动重试、未知结果不自动重放）；fixture 与合同/回归测试 23 项。
- 契约文档 `docs/contracts/web-retrieval-v1.md`、ADR-0040（能力与信任边界）；CONTRACTS §1.10、ARCHITECTURE 补注。

### P1 Provider

- `harness_adapters/web_retrieval.py`：`httpx` Provider（固定地址、独立鉴权头、精确请求体、超时/大小上限、重定向与地址过滤、零自动重试、不完整响应不冒充成功）；`harness_adapters/web_retrieval_budget.py` 前身贡献预算端口；77 个适配器合同测试（`test_web_retrieval_adapter.py` 等）。

### P2 组合、授权、审批与额度

- `harness_host`/`harness_application`：`build_browser_agent` 统一 ToolBundle 组合两项能力（`web_retrieval_enabled` 控制），服务端身份/Profile 只给授权上界，`run_scope_resolver` 按每次 Run 的 `run_options.web_retrieval` 收窄可见工具（只收窄、不放宽）；`agent_http_api.py` 接受可选 `web_retrieval`（未知字段 400、布尔/摘要/旧请求兼容、默认拒绝）；审批策略 `web-retrieval-consent`（手动/自动/全自动模式均强制逐次确认，拒绝终止、撤权不派发）；额度执行器基于 Journaled TOOL_INTENT + 冻结 Artifact 事实计算，超额返回 `web_quota_exhausted`；临时 SQLite Journal 端到端 5 场景 + 恢复/并发/撤权测试。
- ADR-0043（同意与额度）；契约文档 §11。

### P3 前端接入

- 后端设置键 `web_retrieval.*`（默认关闭、`billed_principal_id`/`estimated_unit_price` 配置校验、HTTP 设置读写）；前端 Settings 开关与额度/单价表单、聊天输入检索开关（`run_options.web_retrieval`）、ApprovalPanel 对 `web-retrieval-consent` 的逐次确认与撤权提示；`pnpm typecheck` 通过，前端相关测试通过。

### P4 来源与 Inspector

- 读时引用投影（`web_source_id` 派生、只解析已提交结果、伪造/跨 Run/未提交进 `unresolved`），HTTP transcript 增加可选 `citations`；长正文存 Artifact 并通过 `tool_result.read` 分页回读；`web_result_facts` 有界事实进入 `TOOL_COMPLETED`，Inspector 白名单只放行 6 个有界键；前端 `MessageSources` + 安全外链（仅 http/https、`noopener noreferrer`）；后端 48 项 P4 测试、前端 107 项测试通过。
- ADR-0046（引用读时投影）；契约文档 §12。

### P5 离线评测与完成报告

- `backend/evals/harness/web-external-v1/dataset.json`（W01–W10 十场景）+ `backend/benchmark/web_external_v1.py`（脚本模型 + `httpx.MockTransport` + 真实 Host/Application 组件，隔离临时状态，JSON/MD 报告 + `deterministic_digest`，`--replay` 冷重放）+ `test_web_external_v1.py` pytest 入口；整集 10/10 PASS，冷重放 digest 一致；指标：provider_requests=14、web_tool_calls=13、quota_rejections=1、unknown_outcomes=1、approvals=12。
- 本报告即 P5 的“最终计划完成报告”。

## 3. 门禁证据（累计）

最终 `uv run --locked python scripts/check.py --batch WEB-P5`（真实执行，日志 `.artifacts-webp5-gate.log`）：**overall FAIL，`GATE_EXIT=1`**。失败项全部来自另一会话进行中的未提交上下文（context/CCO）批次：`harness_core/context/builder.py`（ruff/mypy/format）与 2 个上下文压缩测试；本计划未触碰这些文件。该命令按既有机制累计校验全部历史批次的声明文件、`required_tests` 执行情况与 Harness 构建/隔离安装。

| 步骤 | 结果 | 证据 |
|---|---|---|
| required files | PASS | 全部历史批次与本批声明文件存在 |
| ruff check | FAIL（并行批次在途） | `tests/harness/context/test_context_management_v1_compaction.py:36:5`、`tests/harness/integration/test_session_projection_reuse.py:24:42` |
| ruff format --check | FAIL（并行批次在途） | `src/harness_core/context/builder.py:1216:42` |
| mypy | FAIL（并行批次在途） | `builder.py` 1499/1500/1504/1507/1747 共 5 处 |
| pytest | FAIL（并行批次在途） | `2 failed, 2215 passed, 4 skipped`；失败为 `test_batch08_long_context.py:28`、`test_core_v2_reasoning_context.py:278` |
| required tests executed | PASS | 全部历史批次与本批 required_tests 均已执行 |
| build wheel / 隔离安装 / 仓库外导入 | NOT RUN | pytest 失败后门禁停止 |

## 4. 契约与决策清单

| 类型 | 文件 |
|---|---|
| 契约文档 | `docs/contracts/web-retrieval-v1.md`（§1–§12） |
| ADR | `docs/adr/ADR-0040-web-retrieval-capability-boundary.md`、`ADR-0043-web-retrieval-consent-and-budget.md`、`ADR-0045-web-retrieval-gui-projection.md`、`ADR-0046-web-retrieval-citation-projection.md` |
| 基线规范 | `CONTRACTS.md` §1.10（web retrieval 契约登记）；`ARCHITECTURE.md` 网页文本不可信/网络仅在 adapters 的补注 |
| 批次登记 | `backend/scripts/batches.json`：`WEB-P0`…`WEB-P5` |

## 5. 放行条件总对照（计划 §4 P5）

| 放行条件 | 证据 |
|---|---|
| 未授权 / 超额 / 撤销后的 web 请求为 0 | W01（默认关闭零请求）、W07（拒绝/撤权零派发）、W08（额度拒绝）；P2 端到端审批/额度测试 |
| 存在结果时重放不重跑 | W10（跨用户/刷新后 provider_requests 不变、引用稳定）、W09（重启不重派发）、W04（回读不重抓）；P4 引用投影测试 |
| 未知结果可诊断、无自动重试 | W09（`waiting_reconciliation`、`unknown_outcome`、`retryable=false`、retries=0）；P1/P2 未知结果测试 |
| 默认关闭 | W01；设置默认 `enabled=false`；Profile/身份默认不含 web 能力 |
| 零真实外呼 | 全部数据集场景 `httpx.MockTransport`；pytest conftest 网络封锁 |

## 6. 已知风险与 NOT RUN

- **真实 Web Provider / 真实网络**：NOT RUN（计划要求 Owner 单独授权）。
- **真实模型质量**：NOT RUN；P5 用脚本模型验证机制性行为，不评估回答质量分布。
- **真实计费持久化**：计费/费率版本无已提交事实（P4 已标注）；额度为本地前置计数，不构成真实账单。
- **浏览器人工/视觉验收**：前端以 `pnpm typecheck` + 组件测试为证据；最终视觉与交互由用户确认。
- **并行批次**：工作树同时包含其他会话未提交改动（CCO-P4/P5、context 相关工作）；本计划未触碰其文件；累计门禁若因并行批次文件缺失/失败而失败，属并行在途状态，不是本计划缺失证据。
- **回滚**：删除 P5 三文件 + 从 `batches.json` 移除 `WEB-P5` 条目 + 删除本报告即可回滚 P5；P0–P4 的回滚见各批报告（均为新增文件/显式配置，默认关闭，不改变无检索 Run 的既有行为）。

## 7. 修改文件汇总

- 后端新增：`backend/evals/harness/web-external-v1/dataset.json`、`backend/benchmark/web_external_v1.py`、`backend/tests/harness/integration/test_web_external_v1.py`；P0–P4 新增/修改文件见各批报告。
- 文档：`docs/contracts/web-retrieval-v1.md`、`docs/adr/ADR-0040/0043/0045/0046`、`docs/reports/Web-Retrieval-WEB-P0..P5.md`、本报告；`CONTRACTS.md`、`ARCHITECTURE.md` 补注；`docs/superpowers/plans/2026-12-13-web-retrieval.md`（计划副本）。
- 前端：P3/P4 文件见对应报告。
- 批次：`backend/scripts/batches.json`（`WEB-P0`…`WEB-P5`）。

## 2026-12-14 后续修订（WEB-R1）

- 用户后续要求把网页检索的**配置入口放到正式前端**（「设置 → AI 与个性化 → 网页检索」），并修复独立复审发现的 7 项缺陷。WEB-R1 已完成动态部署配置、加密凭据持久化、保存即生效、暂停/恢复/更换/移除密钥、正式设置页与聊天链路，以及评测/门禁重建；交付报告见 `docs/reports/Web-Retrieval-WEB-R1.md`，批次 `WEB-R1` 已登记并在累计门禁中 `GATE_EXIT=0`。
- 本 Final 报告中的 P5 评测 digest（`b147522b…`）属旧数据集，已被 WEB-R1 重建后的 `0b353790…`（两次冷重放一致）取代，二者不可横向比较；WEB-P5 报告已追加同日更正说明。
- 本报告其余结论（P0–P5 的实现与契约基线、独立审计 7/7 PASS、已知限制中「真实 provider / 真实模型质量 / 真实计费持久化 NOT RUN」）仍然有效；WEB-R1 未改变这些 NOT RUN 项。
