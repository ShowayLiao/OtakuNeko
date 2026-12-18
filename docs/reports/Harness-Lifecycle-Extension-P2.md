# Harness 生命周期扩展 P2：内核与 Reviewer 调用替换

2026-11-29 交付。在已冻结的 [ADR-0030](../adr/ADR-0030-harness-lifecycle-extensions.md) 与 [契约 v1](../contracts/harness-lifecycle-extensions-v1.md) 下，P2 落地可信静态注册、匹配与类型化调用内核（`backend/src/harness_core/lifecycle/`），并把 Auto 模式审批评审从 Runtime 直接 `await reviewer.review(...)` 替换为经内核的单一调用。真实 Host 与测试装配统一经静态注册进入 Runtime，旧的直接持有 Reviewer 的分支已移除。

## 范围和基线

P2 只替换 `approval.review` 的调用路径，不改变审批路由、预算或持久化边界；真实消费者是已有的 Host Reviewer 装配。基线按 P1 路线在实施前采集：

```text
cd backend
uv run --locked python -m benchmarks.concurrency.runner --scenario B01 B02 B04 B07 \
  --concurrency 1 4 16 --warmup 2 --repeat 5 --seed 20261028 \
  --artifacts-root .artifacts/benchmarks/harness-lifecycle --version-tag LifecyclePreP2
```

- 产物：`backend/.artifacts/benchmarks/harness-lifecycle/LifecyclePreP2/`（manifest、raw-results、correctness、environment、report）。
- 代码标识：HEAD `bcade8b584693056b3ca6504f6d81509474834ed`，分支 `refactor/unified-tool-registration`，工作树脏文件 257，`code_fingerprint.digest` `c6d5b489…f6eff`，采样窗口 2026-11-29T05:29:50Z–05:31:15Z。
- 结果：B01 PASS；B02 PARTIAL（并发 16 的 `cross_run_message_pollution=30` FAIL）；B04 PASS；B07 PARTIAL（并发 4/16 未观测到 model overlap）。这三项均为基线既有状态。
- B01/B02/B04/B07 均不经过 Auto 审批评审路径，因此 P2 不采后置性能基准，也不把上述基线异常当作本阶段回归；正式前后对比留给 P10（`LifecycleP10` + `--compare`）。

## 交付内容

| 路径 | 变更 |
|---|---|
| [`lifecycle/registry.py`](../../backend/src/harness_core/lifecycle/registry.py#L28) | 六个触发点、`SINGLETON_POINTS`、`ExtensionScope` / `ExtensionMatch`（空维即通配、逐维重叠判定）、`ExtensionRegistration`（标识符 ≤128、order ±1e6、timeout 1–60s、单例点禁止多实例、handler 必填）、`ExtensionRegistry.register` 拒绝重复 ID 与同点重叠单例，`freeze()` 固化 `(order, extension_id)` 顺序。 |
| [`lifecycle/kernel.py`](../../backend/src/harness_core/lifecycle/kernel.py#L94) | 冻结注册表校验、`approval.review` handler 的 `ApprovalReviewer` 类型校验、单匹配选择、`asyncio.wait_for` 限时、取消传播、异常/非法结果隔离、同 Run 同点重入拒绝、有界安全诊断（≤256 条，仅身份/版本/结果码/耗时）。[`reviewer_identity`](../../backend/src/harness_core/lifecycle/kernel.py#L132) 供 Runtime 在预算预留前归属拒绝原因；[`review`](../../backend/src/harness_core/lifecycle/kernel.py#L157) 是唯一调用入口。 |
| [`runtime/engine.py`](../../backend/src/harness_core/runtime/engine.py#L7657) | `AgentRuntime` 构造参数由 `approval_reviewer` 改为 `lifecycle: LifecycleKernel | None`；`_review_prepared_tool` 经内核调用并只在 `RETURNED` + `APPROVE` 时生成证据，证据的 `reviewer_id/version` 取自实际扩展身份；预算预留与 `finish_model` 结算保持原样。 |
| [`harness_host/composition.py`](../../backend/src/harness_host/composition.py#L227) | 新增 `build_approval_lifecycle`：把 Host 配置的 Reviewer 静态注册为 `approval.review` 扩展（`timeout_ms=10_000`），在持久化目录创建前完成装配，非法注册转为 `ValueError`。 |
| [`otakuneko_backend/browser_agent.py`](../../backend/src/otakuneko_backend/browser_agent.py) | 生产组合改为 `lifecycle=build_approval_lifecycle(ModelGatewayApprovalReviewer(model))`。 |
| [`tests/harness/lifecycle/`](../../backend/tests/harness/lifecycle/) | 新增 29 项注册/路由契约测试：非法触发点、重复 ID、重叠单例、作用域匹配、排序与冻结、内核类型/诊断校验、超时、取消、失败与非法结果隔离、重入、诊断上界。 |
| [`tests/harness/support.py`](../../backend/tests/harness/support.py#L21) | 新增公共 `approval_lifecycle` 装配；`make_runtime` 形参保持 `approval_reviewer`，内部转成内核，既有安全测试不改语义。 |
| [ARCHITECTURE.md](../../ARCHITECTURE.md#L702) | 生命周期内核措辞从“拟议”更新为 P2 已落地事实。 |
| [迁移清单](../migration/harness-lifecycle-extensions-migration.md#L7) | P2 直接调用证据改为内核方法 `engine.py#L7657`。 |

内核结果到审批记录的映射：`RETURNED`+`approve` → 证据；`RETURNED`+`escalate` → `ESCALATED`（保留 reason）；`NOT_MATCHED`/无注册 → `UNAVAILABLE`；`TIMED_OUT` → `TIMED_OUT`；`FAILED`/`INVALID_RESULT`/`REENTRANT` → `FAILED`；预算预留失败 → `BUDGET_EXHAUSTED`；`CancelledError` 由内核记录 `CANCELLED` 后继续向 Runtime 传播，Run 按公共取消路径结束。

## 实测门禁

以下命令均在显式确认的 `backend/` 目录执行；`uv sync --locked` 因受限沙盒的 uv 缓存权限失败，按仓库规则改为非沙盒重跑。

| 项目 | 结果 |
|---|---|
| `uv sync --locked` | PASS，退出码 0，解析 55 个包、检查 52 个包。 |
| 解释器核验 | PASS，`backend/.venv/Scripts/python.exe`。 |
| `ruff check`（本阶段修改文件） | PASS，`All checks passed`。 |
| `ruff format --check`（新增/修改文件） | PASS；全仓仍有 12 个既有文件待格式化（`contracts/approval.py`、`contracts/interaction.py`、`tools/ask_user.py`、`tools/executor.py`、`harness_host/model_probe.py`、`runtime/engine.py` 中非本阶段行等），属工作树在途变更，未在本阶段改动。 |
| `mypy`（`src/harness_core`、`harness_adapters`、`harness_application`、`harness_host`） | FAIL，1 项既有错误 `src/harness_host/tool_composition.py:119`（`no-any-return`，非本阶段文件）；本阶段新增/修改文件无类型错误。 |
| P2 定向 pytest | PASS，退出码 0，103 项通过。 |
| 新增 lifecycle 测试 | PASS，退出码 0，29 项通过。 |
| 全量 `tests/harness` | PASS，退出码 0，1451 项通过、4 项跳过（2 项契约无 schema_version、2 项需真实 DeepSeek API）。 |
| 完整 Batch 门禁 `scripts/check.py` | NOT RUN：工作树含其他在途变更，本阶段只做定向验证。 |
| P2 后置性能基准 | NOT RUN（设计上不需要，见“范围和基线”）。 |

定向 pytest 参数：

```text
tests/harness/architecture
tests/harness/lifecycle
tests/harness/security/test_batch02_dispatch.py
tests/harness/contracts/test_context_provider.py
tests/harness/contracts/test_approval_reviewer_contract.py
tests/harness/contracts/test_mcp_composition.py
tests/harness/integration/test_batch05_restart.py
-q -p no:cacheprovider --basetemp <backend/.artifacts 下的临时目录>
```

`backend/pytest-of-<USER>` 与 `backend/.pytest_cache` 存在 ACL 拒绝，测试必须显式把 `--basetemp` 放在 `backend/.artifacts` 下并禁用缓存插件，否则收集或清理阶段报 `PermissionError WinError 5`。

## 已知风险与未完成项

- 代理环境变量导致的误报：直接运行全量测试时 11 项本地 HTTP acceptance 测试失败（`httpx.InvalidURL: Invalid port`）；移除 `HTTP_PROXY`/`HTTPS_PROXY`/`NO_PROXY` 等变量后同一批全部通过。这是本机网络环境问题，不是 P2 缺陷；后续门禁需在无代理变量环境执行或显式 `trust_env=False`。
- 审计发现 1（Reviewer 成功后、工具意图落盘前中断会导致重启重评并多计预算）未在本阶段修复；审批事务边界属于 P3。
- 审计发现 2（Reviewer 自由文本进入默认审批事件 `review.reason`）仍在；P3 的理由投影负责移除。
- 内核诊断目前仅保留在内存（有界 256 条），尚未进入 Trace/事件；P8 的 Standard Trace 消费它。
- Auto 模式主模型仍走非流式 `infer`；P4 单独恢复流式并做前后对照。
- 5 分钟证据 TTL 与 15 分钟审批 TTL 沿用旧值，未在 P2 调整。

## 下一步

P3：把 `approval.policy` 作为第二个真实触发点接入，固定审批事务与预算记账顺序，并完成理由投影的默认安全输出。
