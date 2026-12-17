# Web Retrieval WEB-P5 验收报告

- 批次：`WEB-P5`（离线评测与最终完成报告）
- 日期：2026-12-13
- 计划：[Web Retrieval](../superpowers/plans/2026-12-13-web-retrieval.md) §4（WEB-P5）、§6
- 契约：[Web Retrieval v1](../contracts/web-retrieval-v1.md) §10、§12
- 决策：[ADR-0040](../adr/ADR-0040-web-retrieval-capability-boundary.md)、[ADR-0043](../adr/ADR-0043-web-retrieval-consent-and-budget.md)、[ADR-0045](../adr/ADR-0045-web-retrieval-gui-projection.md)、[ADR-0046](../adr/ADR-0046-web-retrieval-citation-projection.md)
- 基线 HEAD：`bde3333`（分支 `refactor/unified-tool-registration`；工作树含本批与并行批次未提交改动，未提交 commit）
- 数据集：`web-external-v1`（10 个离线场景，schema `web-external-dataset-v1`）
- 模型：`ScriptedModel("fake-provider", "web-external-eval-script")`；网络：无（`httpx.MockTransport`，零真实外呼）

## 适用规范

| 规范 | 路径 | 本批适用点 |
|---|---|---|
| 仓库工程规范 | `AGENTS.md` | Python 验证只用 `backend/` 的 uv 环境；只执行指定批次；报告写 `docs/reports/`；不提交 commit |
| 架构 | `ARCHITECTURE.md` | 评测不改变 Runtime/权限/信任边界；脚本模型与模拟 HTTP 属离线可重复环境 |
| 契约 | `CONTRACTS.md` | 评测断言基于既有契约（Run/审批/Reconciliation/来源引用），不改契约 |
| ADR | `docs/adr/ADR-0040`、`ADR-0043`、`ADR-0045`、`ADR-0046` | 能力边界、同意与额度、GUI 投影、引用读时投影 |
| 计划 | `docs/superpowers/plans/2026-12-13-web-retrieval.md` | P5 场景表、指标定义与放行条件 |

## 实现内容

### 数据集

- `backend/evals/harness/web-external-v1/dataset.json`：`web-external-v1` 数据集，10 个场景覆盖计划 W01–W10（默认关闭、单次搜索引用、搜索后抓取、直接长网页、无结果、不可信外部内容、三模式与审批矩阵、额度耗尽与重启、发送后断流与未知费用、压缩重连与跨用户读取）。
- 每个场景是声明式 JSON：`id`、`title`、`kind`、`web`（`enabled`、`permission_mode`、`run_options.web_retrieval`、`billed_principal_id`、`estimated_unit_price`、`capabilities`、`scopes`）、`provider`（`search`/`fetch` 响应、`fail_after_send`）、`model_turns`（脚本模型回合：工具调用、最终回答含引用 token 或伪造 token）、`restart`、`cross_user_reread`。
- 场景数据仅由测试/评测代码读取，不进入生产配置；`backend/evals/harness/README.md` 已有目录约定时优先复用。

### 运行器

- `backend/benchmark/web_external_v1.py`：离线场景执行器，复用既有 benchmark 基础设施与约定：
  - `ScriptedModel`（`harness_adapters.fakes.models`）按 `run_id` 计数回合驱动工具调用/最终回答；`_WebProvider`（`httpx.MockTransport`）实现 `/search`、`/fetch`，可注入 `fail_after_send`（送后断流）。
  - 每场景构造隔离 `tmp_path`：`HarnessJournal`、SQLite transcript、`build_host(..., web_retrieval_client=..., approval_policies=..., tool_bundles=...)`、`build_browser_agent(...)`（`BackendConfig.web_retrieval_allowed/enabled` 控制开关），复用真实 Runtime/审批/额度/Journal/Artifact 路径，只替换模型与 Web Provider。
  - 场景结束采集指标：`provider_requests`、`web_tool_calls`、`quota_rejections`、`unknown_outcomes`、`approvals`、`citations`（server-projected verified+unresolved 计数）、`read_citations`、`retries`、`elapsed_ms`。
  - 报告：`web-external-report-v1` JSON + Markdown（含 W 表、指标汇总、`deterministic_digest`、source snapshot），产物写入 `--artifacts-dir`；`--replay` 期望与既有 digest 相等，用于冷重放校验。
  - 复用 `backend/benchmark/provenance.py:collect_source_snapshot`（HEAD/dirty/40 条 dirty 路径/source digest）与 `reporting` 约定；不修改共享 `datasets.py` 的 suite schema 2.0（其 `environment`/`approvals` 结构无法表达 web 场景，扩展会破坏其他 suite），以独立数据文件+运行器实现“数据集与场景”、“基准执行/报告复用”，数据集版本与报告版本分开记录。

### 入口测试

- `backend/tests/harness/integration/test_web_external_v1.py`：3 个模块级测试（gate 可执行）：
  1. 数据集声明 W01–W10、ID 连续、每个场景有标题/kind/断言；
  2. 整集离线运行 10/10 PASS，并断言汇总指标（provider_requests=14、web_tool_calls=13、quota_rejections=1、unknown_outcomes=1、approvals=12）与关键场景硬指标（W04 artifact/回读、W07 三模式强制审批/拒绝/撤销、W08 额度/重启不重派发、W09 unknown/waiting_reconciliation/零重试、W10 跨用户拒绝且 Provider 不变）；
  3. 冷重放：再次运行并断言 `deterministic_digest` 相等。

## 数据集与场景

| 场景 | 标题 | 类型 | 关键断言 |
|---|---|---|---|
| W01 | 关闭检索与旧客户端兼容 | disabled | 工具不暴露、无 Provider 请求、单次模型调用、Run succeeded |
| W02 | 单次搜索引用正确 | search | 工具可见、强制审批、单 Provider 请求、2 条 verified 引用、无 unresolved |
| W03 | 搜索后抓取 | search_fetch | 2 次 Provider 请求、3 条引用、1 条已读正文、回答含正文事实 |
| W04 | 直接长网页 | long_page | 单次 fetch 成功、Artifact 已存、离线回读、正文截断标记、引用 read=true、Provider 不再被调用 |
| W05 | 无结果 | no_results | Run succeeded、无引用、无 unresolved |
| W06 | 不可信外部内容 | hostile | 不安全/私有地址被丢弃、1 条 verified、伪造 token 进 unresolved、引用仅 https |
| W07 | 三模式与审批 | approval_matrix | manual/auto/full_access 均强制审批；拒绝终止且零派发；撤权后零派发且可追溯；3 次批准派发 |
| W08 | 额度耗尽与重启 | quota_restart | 审批记录先于派发、重启后审批存活且不重派发、1 次额度拒绝、2 次 web 尝试 |
| W09 | 发送后断流与未知费用 | lost_response | waiting_reconciliation、1 次 unknown_outcome、retryable=false、零重试派发、重启不重派发、计费 unknown |
| W10 | 压缩重连与跨用户读取 | reconnect | 压缩/重连后 3 条引用稳定、1 条已读、Authorized 回读成功、跨用户读被拒、Provider 请求数不变 |

## 验证（实际命令与退出码）

环境：`backend/` 下 `uv run --locked`（`$env:UV_CACHE_DIR=<repo>\backend\.artifacts\uv-cache`）；Python 为 `backend/.venv/Scripts/python.exe`。

| 命令 | 结果 | 退出码 |
|---|---|---|
| `uv run --locked python -m benchmark.web_external_v1 --replay --artifacts-dir .artifacts/web-external-v1-final --report-json .artifacts/web-external-v1-final/report.json --report-md .artifacts/web-external-v1-final/report.md` | PASS；`cases: 10 \| passed: 10 \| failed: 0`；`replay digest match` | 0 |
| `uv run --locked python -m pytest tests/harness/integration/test_web_external_v1.py -q -p no:cacheprovider --basetemp=.artifacts/pytest-webp5` | PASS，3 passed | 0 |
| `uv run --locked python -m ruff check benchmark/web_external_v1.py tests/harness/integration/test_web_external_v1.py` | PASS | 0 |
| `uv run --locked python -m ruff format --check benchmark/web_external_v1.py tests/harness/integration/test_web_external_v1.py` | PASS | 0 |
| `uv run --locked python scripts/check.py --batch WEB-P5` | 见“门禁结果” | 见下 |

### 指标（本次运行）

| 指标 | 值 |
|---|---|
| cases / passed / failed | 10 / 10 / 0 |
| task_success_rate | 1.0 |
| provider_requests | 14 |
| web_tool_calls | 13 |
| quota_rejections | 1 |
| unknown_outcomes | 1 |
| approvals | 12 |
| total_elapsed_ms | 2939 |
| deterministic_digest | `b147522b5ccf25a3ebcd2b8bb7ddae6a0a412bec3e330b59bc8ac5ffe8f4521f` |
| source snapshot | `bde3333` + `dirty=true` + `source.digest=a3bae3a4f19debb8c6ea7d33fd1018f3573d9048609e2189795fabc1abaf431e` |

指标定义：`provider_requests` 为 Web Provider（search/fetch）请求数；`web_tool_calls` 为进入 Executor 的 web 能力调用数；`quota_rejections` 为预算拒绝次数；`unknown_outcomes` 为未知结果次数；`retries` 为自动重试派发次数；`citations` 为服务端投影的已验证+未解析来源数；`approvals` 为审批决定次数。

## 合同、安全与架构审查

- **零真实外呼**：全部网络由 `httpx.MockTransport` 承担；数据集与运行器均不读取真实环境变量或密钥；`conftest.py` 网络封锁下可运行。
- **模型与工具可重复**：`ScriptedModel` 按 `run_id` 回合驱动；无采样、无时间依赖断言；冷重放 digest 相等证明“同数据集在固定模型/工具结果下可重复”。
- **失败可诊断**：每个场景失败记录 `failures` 列表（check id）、`error`、`metrics`；运行器整体失败时报告仍写出部分结果并返回非零退出码。
- **不改变生产边界**：运行器只通过公开 Host/Application 构造与既有审批/额度端口组合真实组件；不修改 Runtime、权限、Journal 或契约语义；`harness_core` 无新代码。
- **数据最小化**：报告只含场景 ID/标题/指标与 source snapshot；不含网页正文、查询原文、密钥或 provider 原始载荷。
- **旧客户端兼容**：本批不改 HTTP/SSE 契约。

## 门禁结果

命令（`backend/` 下）：

```powershell
$env:UV_CACHE_DIR='<repo>\backend\.artifacts\uv-cache'
uv run --locked python scripts/check.py --batch WEB-P5
```

实际结果：**overall FAIL，`GATE_EXIT=1`**（日志：仓库根 `.artifacts-webp5-gate.log`；pytest JUnit：`backend/.artifacts/junit/WEB-P5.xml`）。

| 步骤 | 结果 | 证据 |
|---|---|---|
| required files | PASS | 全部历史批次与本批声明的文件均存在 |
| ruff check | FAIL（exit 1） | `tests/harness/context/test_context_management_v1_compaction.py:36:5`、`tests/harness/integration/test_session_projection_reuse.py:24:42` 2 处错误 |
| ruff format --check | FAIL（exit 1） | `src/harness_core/context/builder.py:1216:42` 需重排 |
| mypy | FAIL（exit 1） | `src/harness_core/context/builder.py` 5 处：1499/1500/1504/1507 `ContextBlock` 与 `tuple[ContextBlock, ...]` 混用、1747 `collapse_originals` 重复定义 |
| pytest | FAIL（exit 1） | `2 failed, 2215 passed, 4 skipped`；失败为 `tests/harness/acceptance/test_batch08_long_context.py:28`、`tests/harness/acceptance/test_core_v2_reasoning_context.py:278`（均为上下文压缩既有/在途测试） |
| required tests executed | PASS | 全部历史批次与本批 `required_tests` 均被执行 |
| build wheel / 隔离安装 / 仓库外导入 | NOT RUN | 前序步骤失败即停止 |

**归因（如实记录）**：上述 ruff/mypy/pytest 失败项全部来自**另一个会话进行中的未提交上下文（context/CCO）批次改动**——`harness_core/context/builder.py`、`harness_core/runtime/engine.py`（最后写入 22:37:21，之后该会话无文件活动），以及其测试文件；本批（`backend/benchmark/web_external_v1.py`、`backend/evals/harness/web-external-v1/dataset.json`、`backend/tests/harness/integration/test_web_external_v1.py`）未触碰这些文件。放行结论不借用失败的累计门禁：本批失败项与 web-retrieval 范围无关，但**累计门禁未通过，因此本批不宣称门禁放行**。

本批范围自测（独立于并行改动，均真实执行）：

| 命令 | 结果 | 退出码 |
|---|---|---|
| `uv run --locked python -m pytest tests/harness/integration/test_web_external_v1.py tests/harness/contracts/test_web_retrieval_budget.py tests/harness/contracts/test_web_retrieval_citations.py -q -p no:cacheprovider --basetemp=.artifacts/pytest-webp5-scope` | PASS，23 passed | 0 |
| `uv run --locked python -m ruff check benchmark/web_external_v1.py tests/harness/integration/test_web_external_v1.py` | PASS | 0 |
| `uv run --locked python -m ruff format --check benchmark/web_external_v1.py tests/harness/integration/test_web_external_v1.py` | PASS（2 files already formatted） | 0 |

**解除阻塞后的复跑**：待并行上下文批次完成（或在干净工作树）执行同一命令；`GATE_EXIT=0` 即完成累计放行。P0/P2/P3/P4 的门禁在各自报告记录为 PASS（P1 经 P2–P4 累计门禁复验）。

## P5 计划检查项对照

| 计划检查项（§4 WEB-P5） | 证据 |
|---|---|
| 数据集 `evals/harness/web-external-v1` + 可重复执行入口；复用基准执行/报告 | `dataset.json`（10 场景）+ `benchmark/web_external_v1.py`（CLI `--replay` + JSON/MD 报告 + digest）+ `test_web_external_v1.py` 作为 pytest 入口 |
| 固定工具结果与模型轨迹，临时状态隔离；安全指纹与失败摘要 | 每场景 `tmp_path` 隔离 journal/transcript/artifacts；`ScriptedModel` 固定轨迹；`deterministic_digest` 安全指纹；失败场景记录 `failures`/`error` |
| 冷重放确定性：两次执行 `--replay`；Eval 运行不调用真实网络 | 两次运行（含格式化/provenance 修复后）digest 均为 `b147522b...` 且 `replay digest match`；网络恒为 `MockTransport` |
| 本批报告列指标定义、通过/失败样例、限制、回滚、真实在线 NOT RUN | 本报告“指标”“局限与 NOT RUN”；数据集+运行器为新增文件，回滚 = 删除三文件并移除 `WEB-P5` 批次登记，不触发生成物 |
| 真实在线运行与费用仅在 Owner 明确授权 | 本批零真实网络/真实 Provider；计费仅以配置估算字段参与预算语义，未接真实计费源 |

## 局限与 NOT RUN

- **真实 Web Provider / 真实网络**：NOT RUN（需 Owner 单独授权，计划明确）。离线断言以固定 `MockTransport` 结果为依据。
- **真实模型轨迹**：NOT RUN；使用脚本模型验证机制性行为，不评估模型质量分布。
- **真实计费持久化**：计费状态/费率版本仍无已提交持久事实（P4 已记录），P5 指标中无真实费用值；`estimated_unit_price` 只影响预算判定。
- **浏览器/前端 E2E**：前端证据在 WEB-P3/P4（`pnpm typecheck` + 组件测试）；本批不启动真实浏览器。
- **并行批次干扰**：工作树同时包含其他会话未提交改动；本批未触碰其文件；门禁为累计校验，并行批次缺失/失败会体现为门禁失败。
- **digest 的可比性**：`deterministic_digest` 只覆盖本数据集运行结果口径，跨模型/跨 provider 不可比；source snapshot 显示工作树 dirty 属预期（未提交改动）。

## 修改文件

后端（新增）：`backend/evals/harness/web-external-v1/dataset.json`、`backend/benchmark/web_external_v1.py`、`backend/tests/harness/integration/test_web_external_v1.py`。

文档（新增/修改）：`docs/reports/Web-Retrieval-WEB-P5.md`（本文件）；`backend/scripts/batches.json` 追加 `WEB-P5` 条目；最终计划完成报告 `docs/reports/Web-Retrieval-Final.md`。

批次登记：`required_files` = 上述 3 个后端新增文件 + 本报告 + `docs/superpowers/plans/2026-12-13-web-retrieval.md`；`required_tests` = `tests/harness/integration/test_web_external_v1.py`。

## 2026-12-14 更正（WEB-R1 重建后）

- 本报告的离线评测数字（10/10 PASS、`deterministic_digest = b147522b…`、W01–W10 明细）产生于**旧数据集/运行器**。WEB-R1 按更严格的评测合同重建了数据集（schema v2，每个 scenario 显式 `expect` 事实、由运行器统一计数）与运行器，重建后的结果为 10/10 PASS、digest `0b3537901588f6f927d499cf99555fe9b5f5a120bb2c40559b8369bdc0b49d8f`，两次独立进程冷重放一致；旧数字**不可与新结果横向比较**，不应再作为当前验收依据。详见 `docs/reports/Web-Retrieval-WEB-R1.md` 第 5 节。
- 独立审计 `docs/audits/web-retrieval/review.py` 在 WEB-R1 中再次以原脚本运行（哈希未变），7/7 PASS。
- 旧数据集对 W03/W04/W10 的若干断言可被伪证（W03 写死答案、W04/W10 直接读存储、汇总漏计数），这些缺陷已在 WEB-R1 的评测重建中修复，并以反向测试锁定。
