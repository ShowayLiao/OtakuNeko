# Batch10 执行报告

日期：2026-10-30  
验收状态：**PASS（本地离线）**

## 基线与范围

开工前已读取并核对以下规范：ARCHITECTURE.md、CONTRACTS.md、docs/adr/ADR-0001.md、docs/migration/MIGRATION.md，以及当前 Batch01–Batch16 计划 docs/superpowers/plans/2026-10-28-harness-rebuild-batch01-16.md。遵循依赖由外向内、Runtime 独占 Run 状态、Host 注入可信身份、ToolInvocation 经 Registry/Schema/Policy/Approval/Executor、未知副作用不盲目重试、Memory 仅通过 MemoryReader、默认观测排除 reasoning/密钥/敏感 Provider payload 等约束。

Batch10 交付通用离线 Host、loopback Bearer Control API、CLI、allowlist Trace/Metrics、离线 Eval、Smoke/Phase 检查、CI workflow、故障矩阵测试与运行手册。Host 使用 Fake adapters、本地 SQLite Journal/Transcript 和独立合成效果账本；不调用真实模型、生产数据库或外部写接口。

## 实现摘要

- 新增 harness_host 组合根、固定绑定 127.0.0.1 的有界 HTTP 控制面，以及通过 Control API 提交 Run/审批/取消/恢复/核对等操作的 CLI。服务端从本地可信配置构造身份，不接受请求体授予身份。
- 新增安全 Trace/Metrics 投影和 JSONL sink；新增离线 eval 数据集、冻结基线、core smoke 与 Phase1 检查入口。
- 新增 Fake synthetic write Host profile，覆盖审批、重启恢复和未知结果核对；Fake 写入模型根据当前请求中由 Context Engine 标记的 ToolResult 来源恢复最终轮次。
- 更新 Batch10 累计门禁、wheel/sdist 包含规则与 GitHub Actions；新增 quickstart、approval、observability 文档，并扩充 recovery/reconciliation runbook。
- 修复审查发现的事件分页尾页重复、CLI 不回显 client_request_id、无效 reconcile outcome 选项，以及 Host 重启后 Fake 写入模型重复提出写入的问题。

## 验收证据

| 检查 | 命令/方式 | 结果 |
|---|---|---|
| 锁定依赖同步 | backend：uv sync --locked | PASS，exit 0；Resolved 34 packages，Checked 32 packages |
| Python 环境 | backend：uv run --locked python -c "import sys; print(sys.executable)" | PASS；指向 backend/.venv/Scripts/python.exe |
| 定向回归 | backend：uv run --locked python -m pytest -p no:cacheprovider --basetemp .artifacts/pytest-batch10-targeted-20261030 tests/harness/acceptance/test_batch10_standalone.py tests/harness/integration/test_batch10_fault_matrix.py -q | PASS，exit 0；7 passed |
| CLI/API 与故障回归 | backend：uv run --locked python -m pytest -p no:cacheprovider --basetemp .artifacts/pytest-batch10-faults-20261030 tests/harness/acceptance/test_batch10_standalone.py tests/harness/integration/test_batch10_fault_matrix.py -q | PASS，exit 0；12 passed。含 loopback-only CLI/HTTP、SQLite lock 后同请求重试、Trace 磁盘写失败、取消、未知写结果及事件分页上限 |
| 完整 Batch10 门禁 | backend：uv run --locked python scripts/check.py --batch Batch10 | PASS，exit 0；Ruff、格式、mypy 111 个源码文件、pytest 389 passed/2 个既定 skip、必需测试执行、wheel/sdist 构建、隔离安装及仓库外导入均通过 |
| 离线 Eval | backend：uv run --locked python scripts/evaluate.py --suite offline --baseline evals/harness/baselines/offline-v1.json --output .artifacts/evals/offline-batch10-final --diff .artifacts/evals/offline-diff-batch10-final.json --fail-on-regression | PASS，exit 0；10/10 cases |
| Host Smoke | backend：uv run --locked python scripts/core_smoke.py --scenario full --workdir .artifacts/core-smoke | PASS，exit 0；Host 重启恢复成功，synthetic_effect_count=1 |
| CLI 入口 | backend：uv run --locked python -m harness_host --help | PASS，exit 0 |
| Isolated wheel CLI/API smoke | backend/.artifacts/venv-install-check/Scripts/python.exe -I -；仅加载已安装 wheel 的 inline loopback smoke，子进程执行 CLI session/run/approve/resume | PASS，exit 0；synthetic effect count=1 |
| 初次定向 pytest 尝试 | uv run --locked python -m pytest tests/harness/acceptance/test_batch10_standalone.py tests/harness/integration/test_batch10_fault_matrix.py -q | FAIL，exit 非 0；pytest 试图访问既有 backend/pytest-of-<USER> 并遇到 Access Denied。改用仓库约定的 backend/.artifacts 临时目录重跑后 7 项通过；完整门禁亦使用 .artifacts 并通过 |
| 初次最终门禁复跑 | uv run --locked python scripts/check.py --batch Batch10 | FAIL，exit 1；新增 Phase 检查器测试的 import 排序未通过 Ruff。调整 import 顺序后完整门禁通过 |
| Phase 1 汇总 | uv run --locked python scripts/check_phase.py --phase 1 --reports docs/reports | BLOCKED，exit 1；Batch02、Batch03、Batch09 报告为 FAIL，Batch09 Provider smoke 为 NOT RUN；Batch06 状态识别为 PASS |
| 远端 CI | GitHub Actions | NOT RUN；本地 workflow 与门禁配置已更新 |
| 真实 Provider smoke | Batch09 授权端点 | NOT RUN；Batch10 未使用真实 Provider 凭据 |

## 阶段状态与限制

Batch10 本地离线门禁通过。单 Worker Host 与离线合成任务已验证，但本报告不声称跨进程 exactly-once 或真实 Provider 端点兼容。

Phase1 汇总为 BLOCKED：Batch02/Batch03 报告记录统一门禁失败，Batch09 报告记录累计门禁 FAIL 且真实 Provider smoke 为 NOT RUN。检查器读取报告状态行或最新统一门禁结果，未把 Batch06 描述性文字误判为 FAIL。Batch10 通过不改写历史报告，也不自动接受 G1。

未提交 Git commit。下一准入动作是按授权完成 Batch09 真实 Provider smoke，并独立处理 Batch02/Batch03 的历史失败记录；这些事项不属于本批实现。

## 补充验收记录

- 通过实际 loopback HTTP server 调用 CLI，完成 Fake 读工具 Run 并分页读取公开事件。测试只在显式 fixture 中允许连接 127.0.0.1；其余离线测试仍拒绝所有 socket 连接。
- SQLite Journal 写锁故障后请求返回安全错误；释放锁后重用同一 client_request_id 成功。Trace 文件写入抛出 OSError 时 Run 仍持久成功，API 标记 observability_status=write_failed。
- Host 的事件 API 使用有界 pull page，不提供持续订阅流；单页、响应体、handler 数和 socket timeout 均有界。Provider 断流与超大工具输出由累计 Batch09/Batch02 回归覆盖；本批不运行真实 Provider 或外部服务。
- 容量与测量条件见 docs/runbooks/observability.md：单 Host 进程、固定线程/队列上限；Fake 测量只代表本地 Harness/SQLite/序列化开销。

## Review 修复补录（2026-10-30）

修复独立 review 发现的 Batch10 问题：Fake A/B 的脚本游标按 `run_id` 隔离，通用 `ScriptedModel` 仍保留共享顺序语义；Eval 将安全的 `final_disposition` 纳入实际指标，并在拒绝用例基线中固定 `refused`；Metrics 对 input/output token 分别保留未知值为 null；Harness wheel/sdist 限定为 Harness 源码，业务包改由 `backend/business/pyproject.toml` 单独构建。完整门禁现在检查 Harness wheel 不含业务包，并从隔离 wheel 环境确认业务包不可导入。

| 检查 | 实际命令/方式 | 结果 |
|---|---|---|
| 完整 Batch10 门禁 | `uv run --locked python scripts/check.py --batch Batch10` | PASS，exit 0；Ruff、格式、mypy 111 个源码文件、394 passed/2 个既定 skip、Harness wheel/sdist 构建、隔离安装与仓库外导入均通过 |
| 实际归档边界 | `uv run --locked python -` 中以 `tarfile`/`zipfile` 检查本轮生成物 | PASS；Harness sdist 157 项，不含业务源码/迁移；业务 wheel 仅含三项 OtakuNeko 包根 |
| 离线 Eval | `uv run --locked python scripts/evaluate.py --suite offline --baseline evals/harness/baselines/offline-v1.json --output .artifacts/evals/offline-review/result.json --diff .artifacts/evals/offline-review/diff.json --fail-on-regression` | PASS，exit 0；10/10 cases，拒绝处置由基线比较 |
| Host Smoke | `uv run --locked python scripts/core_smoke.py --scenario full --workdir .artifacts/core-smoke-review` | PASS，exit 0；Host 重启恢复成功，synthetic_effect_count=1 |

PostgreSQL 服务未在本轮配置；此补录不改变此前 Phase1/G1 阻塞记录，也不声称 PostgreSQL 业务验证通过。

## 2026-11-03 G1 补录

- Batch10 交付已于 2026-10-31 提交为 `5e1874b`（`feat(batch10): 通用 Host、安全观测与离线评测`）。
- Batch02/Batch03 统一门禁已在锁定 uv 环境复跑 PASS（394 passed / 2 个既定 skip）；Batch09 已通过 DeepSeek `deepseek-flash` 真实端点 smoke；`uv run --locked python scripts/check_phase.py --phase 1 --reports docs/reports` 现为 **PASS**，G1 已验收。
- 历史 BLOCKED 段落保留为当时结论；远端 CI 仍为 NOT RUN。
