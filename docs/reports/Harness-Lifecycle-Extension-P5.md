# Harness 生命周期扩展 P5 报告：动态上下文贡献

> 阶段：P5（受信 Host 为已授权 Profile 注入动态项目上下文来源，经 `context.contribute` 内核与既有 ContextBuilder 装配）。
> 依据：[`ADR-0030`](../adr/ADR-0030-harness-lifecycle-extensions.md)、[`harness-lifecycle-extensions-v1`](../contracts/harness-lifecycle-extensions-v1.md) §4。
> 上游：[P2 报告](Harness-Lifecycle-Extension-P2.md)、[P3 报告](Harness-Lifecycle-Extension-P3.md)、[P4 报告](Harness-Lifecycle-Extension-P4.md)。

## 范围

`docs/superpowers/plans/2026-11-28-harness-lifecycle-extensions.md` P5：

- 通过真实 Host 为已授权 Profile 注入一个动态项目上下文来源。
- 调用现有 `ContextProvider` 后，通过 P2 内核不重复调用地获得贡献。
- 以实际 ModelGateway 输入做断言，记录候选、选入、排除、裁剪和请求关联。
- 模拟来源撤销、重复调用、重放和压缩。

## 交付

| 位置 | 变更 |
|---|---|
| `backend/src/harness_core/ports/context_contributor.py` | 新增 `ContextContributor` Port：`contributor_id`、`contributor_version`、`async contribute(request: ContextProviderRequest, context: ExecutionContext) -> ContextProviderResult`。贡献复用既有 `ContextProviderRequest/Result` 契约，只能申请来源、不能授予信任或身份。 |
| `backend/src/harness_core/lifecycle/registry.py` | `ExtensionRegistration` 增加 `required: bool = False`；`ExtensionRegistry.has_extensions(point)`。`context.contribute` 为多实例触发点，按 `(order, extension_id)` 排序。 |
| `backend/src/harness_core/lifecycle/kernel.py` | 新增 `LifecycleContributionOutcome`（`outcome`/`fragments`/`excluded_sources`/`warnings`/`required_failure`/`elapsed_ms`）；构造器要求 `context.contribute` handler 实现 `ContextContributor`；`contribute_context(request, context, *, run_kind)` 按序调用、每次调用限时、记录安全诊断；可选失败以安全码继续，`required` 失败停止并返回 `required_failure`；成功片段按来源 `ref_id` 去重（第一个合法来源胜出，重复码 `context_contribution_conflict`）；`CancelledError` 记录后传播；重入按 `(run_id, point)` 识别。 |
| `backend/src/harness_core/runtime/engine.py` `_call_model` | 即使没有 `ContextProvider`，只要有已注册 Contributor 也推导 `provider_request`（来源 allowlist 仍来自 Profile/ExecutionContext）；在 Provider 与 Memory 之后、`ContextBuilder.build` 之前调用 `_contribute_context`，贡献片段与既有片段合并后统一进入构建。 |
| `backend/src/harness_core/runtime/engine.py` `_has_context_contributors` / `_contribute_context` | 经 `_await_controlled` 调用内核；中断/取消映射既有 Run 终态；失败安全码 `context_source_unavailable`；`required_failure` 直接 `FAILED`；逐片段校验来源 scope 必须在当次请求 allowlist（否则 `invalid_context_sources`）、丢弃过期片段（`context_source_expired`）、与既有来源重复时保留首个（`context_contribution_conflict`）；`excluded_sources` 校验 scope 并转 `context_sources_unavailable`；裁剪告警 `context_contribution_truncated`。 |
| `backend/src/harness_host/composition.py` | `build_approval_lifecycle(..., contributors=())` 在 `build_host` 创建持久化目录前注册 Contributor（`timeout_ms=10_000`、`singleton=False`、`order=index`）；`build_host` 增加 `context_contributors` 参数。 |
| `backend/tests/harness/support.py`、`backend/tests/harness/batch02_support.py` | 测试装配同构支持 `contributors` / `context_contributors`，默认空以保持旧行为。 |
| `backend/tests/harness/lifecycle/test_context_contributor.py` | 新增 11 项内核测试：顺序、可选失败/超时/非法结果继续并记录安全码、`required` 失败停止、重复来源 first-wins、重入、取消传播、非 Contributor 拒绝、诊断与未匹配。 |
| `backend/tests/harness/security/test_p5_context_contribution.py` | 新增 5 项真实 Runtime 测试：贡献进入实际 `ModelRequest`（每次模型调用一次且 `model_call_id` 一一对应）、可选失败不阻断 Run、来源撤销（Profile allowlist 无 `context_provider`）→ `invalid_context_sources`、与 Provider 同来源去重、过期贡献不进入模型。 |
| `backend/tests/harness/integration/test_p5_host_contribution.py` | 新增 2 项真实 Host 测试：`build_host` 装配 Contributor 后模型输入含受控项目背景，Snapshot 的 block 信任标签为 `UNTRUSTED_DATA`、`fragment_versions` 记录来源版本，Contributor 请求数与模型调用数一致；非法 Contributor 在创建持久化目录前被拒绝。 |

## 行为验证

- **真实 Host 到实际 ModelGateway**：`tests/harness/integration/test_p5_host_contribution.py` 用 `build_host(..., context_contributors=(contributor,))` 运行真实 `host.runtime.run`，断言 `FakeModelA` 实际收到的消息包含贡献正文、`outcome.snapshots[0]` 中该来源的 block 为 `UNTRUSTED_DATA`、`source_versions.fragment_versions` 记录来源版本，且 Contributor 调用数等于模型调用数（2 次），即同一 `model_call_id`/构建操作只调用一次。
- **候选、选入、排除、裁剪与请求关联**：`tests/harness/security/test_p5_context_contribution.py` 断言贡献片段的 `model_call_id` 与模型请求一一对应；Provider 与 Contributor 同 `ref_id` 时只保留 Provider 正文并记录冲突；过期片段被排除并记录 `context_source_expired`；撤销来源后贡献来源不在 allowlist，Run 以 `invalid_context_sources` 失败且不调用模型。
- **来源撤销**：只认当次 `ContextProviderRequest.source_allowlist`（由 Profile/ExecutionContext 推导）；贡献不能提升信任标签，Snapshot 中贡献来源信任标签保持 `UNTRUSTED_DATA`。
- **重复调用与重放**：贡献在每次模型调用的构建阶段执行一次，内核按 `(run_id, point)` 防重入；已提交的模型输入与 provenance 仍由既有 Journal 事实恢复（`tests/harness/integration/test_context_baseline.py`、`tests/harness/acceptance/test_batch08_long_context.py`、`tests/harness/acceptance/test_core_v3_long_run_context.py` 在定向门禁中通过）。
- **压缩**：压缩后新的模型调用重新推导请求并重新调用 Contributor，重新校验来源版本、撤销与有效期；既有长上下文验收测试覆盖重建路径。
- **失败语义**：可选 Contributor 超时/异常/非法结果只记录安全码并继续（`SUCCEEDED`，Snapshot `warnings` 含对应码）；`required` 失败终止 Run 并携带 `required_failure` 安全码。

## 门禁

| 命令 | 结果 |
|---|---|
| `cd backend; uv sync --locked` | PASS（Resolved 55 / Checked 52） |
| `uv run --locked python -c "import sys; print(sys.executable)"` | `backend\.venv\Scripts\python.exe` |
| `uv run --locked python -m ruff check`（P5 改动与新增文件） | exit 0，All checks passed |
| `uv run --locked python -m ruff format --check`（同上） | 全部已格式化 |
| `uv run --locked python -m mypy src/harness_core src/harness_host src/harness_application` | 仅 1 项既有错误 `src/harness_host/tool_composition.py:119 no-any-return` |
| P5 定向 pytest（`tests/harness/lifecycle`、`tests/harness/architecture`、`test_context_provider.py`、`test_context_revocation.py`、`test_forgotten_context.py`、`test_context_baseline.py`、`test_batch08_long_context.py`、`test_core_v3_long_run_context.py`、`test_personal_memory_reader.py`、`test_personal_boundary.py`、`test_p5_context_contribution.py`、`test_p5_host_contribution.py`，`--basetemp .artifacts\pytest-tmp-p5gate -p no:cacheprovider`） | 126 passed，3.04s |
| `uv run --locked python -m pytest tests/harness -q --basetemp .artifacts\pytest-tmp-p5full -p no:cacheprovider`（移除 `HTTP_PROXY` 等代理变量） | 1492 passed、4 skipped（2 项契约无 `schema_version`、2 项需 `HARNESS_LIVE_MODEL_TESTS=1`），111.03s |

## 风险与遗留

- 贡献与 Provider 共享 `ContextProviderRequest/Result` 契约，因此来源边界完全由既有 allowlist 校验决定；若未来需要贡献专属来源类型，需按契约版本化修订，不在 P5 预置。
- `required` 失败直接终止 Run；当前 Host 装配默认 `required=False`，生产可用性由后续阶段（P9 收敛）决定如何配置。
- 贡献诊断目前只进入内核诊断与 Snapshot `warnings`；标准 Trace 的因果链属于 P8 范围。
- 未新增直接注入或双装配桥接路径；旧 Provider、Memory Port、已提交 Snapshot 继续按原合同读取。

## 下一步

P6：先提交安全暂停/恢复专项契约，再把真实控制命令与已装配 `run.pause` Hook 接入 Runtime；覆盖各等待类型、命令凭证、结果对象、恢复条件、取消竞争、在途工具、重复恢复和旧 Checkpoint。
