# ADR-0033：动态上下文来源收敛为单一 context.contribute 路径

- 状态：Accepted（2026-11-30）
- 日期：2026-11-30
- 取代：[ADR-0019](ADR-0019-unified-runtime-task-query-and-context.md) 中“通用只读 ContextProvider Port”的独立读取路径；其余目标（统一 Runtime、Task Query、Run 基线、缓存感知上下文）保持不变
- 依据：[Lifecycle Extension Contract v1](../contracts/harness-lifecycle-extensions-v1.md)、[ADR-0030](ADR-0030-harness-lifecycle-extensions.md)、[hook 替代分析](../reviews/hook-replacement-2026-11-30/ANALYSIS.md)
- 关联修订：[ARCHITECTURE.md](../../ARCHITECTURE.md) §二/§三/§六；[CONTRACTS.md](../../CONTRACTS.md) §3.1、§8.4

## 背景

ADR-0019 引入了与 `MemoryReader` 并行的通用只读 `ContextProvider` Port。P5 接入生命周期 `context.contribute` 时，为兼容保留了双轨：

- `ContextProvider.provide()` 由 Runtime 直接 await，拥有独立异常映射、allowlist 二次校验、过期过滤、warning 码与 debug capture；
- `ContextContributor.contribute()` 经 LifecycleKernel 调度，支持多实例、`required`/可选失败、固定失败码与 per-registration 限时。

两者请求/结果契约完全相同（`ContextProviderRequest` / `ContextProviderResult`），Runtime 实际只使用后者更完整的表达力；`engine.py` 中 Provider 存在时还会以 `elif` 使 `MemoryReader` 路径永不执行。生产装配把同一对象同时注入两个 Port（`PersonalMemoryClient(MemoryReader, ContextProvider)`、`DeferredPersonalMemoryClient`），Host 也保留两个装配参数。这是“两套 Port + 两套失败语义 + 重复校验”的纯额外复杂度，且第二套路径未经 lifecycle 内核的限时/重入/诊断约束。

## 决策

1. **删除 Core 的独立只读 `ContextProvider` Port。** 动态上下文来源统一经 Host 静态注册的 `context.contribute` 扩展点注入；`ContextContributor` 成为唯一动态贡献接口。
2. **契约类型保留。** `ContextProviderRequest`、`ContextProviderResult`、`ContextFragment`、`SourceKind.CONTEXT_PROVIDER` 与 `derive_context_provider_request()` 保留，作为贡献请求/结果与来源命名的稳定契约，避免无收益的改名迁移。
3. **失败语义单一化。** `ContextSourceUnavailable` 移入 `ports/context_contributor.py` 并由 LifecycleKernel 特判：必需 Contributor 抛出时透传其 `safe_error_code` 并终止 Run；其他未预期异常折叠为固定码 `context_contribution_failed`；非法结果映射为 `context_contribution_invalid`，Runtime 将其上报为 `invalid_context_sources` 以保持既有 fail-closed 错误码。
4. **MemoryReader 不与贡献点双轨。** Host 注册了贡献实现时，Runtime 不再执行独立的 `MemoryReader` 查询（保持 BYOK Host 现状：个人记忆客户端作为必需 Contributor 注册，`memory_reader` 参数保留用于直接注入场景）。同一来源每次 Snapshot 只走一条路径，符合 CONTRACTS §3.1。
5. **统一后处理保留安全语义。** allowlist 二次校验、有效期过滤、`context_source_removed` 基线差集、`context_sources_unavailable`/`context_source_expired` 安全 warning、诊断与 debug capture 由 Runtime 的单一贡献路径完成；原始 Provider warning 文本仍不得外泄。
6. **装配面收敛。** `build_approval_lifecycle` 新增 `required_contributors` 参数（排在普通 Contributor 之前，`required=True`）；`build_host` 与 `AgentRuntime` 删除 `context_provider` 参数。应用 adapter 实现 `ContextContributor`（可同时实现 `MemoryReader`）。

## 备选方案

- **保留双轨，只抽公共校验函数**：可零契约变更地消除约 20 行重复，但仍保留两套 Port、两套异常映射和双轨装配参数，不满足“更简单”的目标；作为本 ADR 未获批时的最低方案。
- **把 Contributor 并入 Provider Port**：会删除 lifecycle 内核的限时、重入、required/optional 与安全诊断语义，需要重写 P5 内核，复杂度更高，拒绝。
- **把 Provider 改造成 event.committed 观察者**：时机在提交后，无法参与本次 Snapshot 装配，不可行。

## 影响

- `ARCHITECTURE.md` 目标架构图/模块表/上下文段、`CONTRACTS.md` §3.1/§8.4、`docs/contracts/harness-lifecycle-extensions-v1.md` §4 与 `personal-memory-learning-v2.md` 相应段落按本 ADR 修订或加修订说明。
- Host 装配：`browser_agent` 通过 `required_contributors=(personal_memory_client,)` 注册个人记忆贡献点；`harness_host.build_host` 删除 `context_provider` 参数。
- 测试：`FakeContextProvider` 同时实现 `ContextContributor`；`make_runtime` 的 `context_provider` 参数保留名称但作为必需 Contributor 注册；契约测试改测 `ContextContributor` 协议。
- 不改变 Journal/Checkpoint schema 与已持久化数据；不存在需要迁移的历史 `ContextProvider` 数据。不改变 Run 状态转换、预算、授权与事件投影。
- 已知限制：点级总时限尚未实现（沿用既有内核缺口 B01-N2），单次 Contributor 限时仍受 `timeout_ms`（≤60s）约束；必需贡献失败会 fail Run，属预期 fail-closed。

## 验收

离线测试覆盖：只读贡献协议、多 Contributor 顺序、required/optional 失败码、safe_error_code 透传、allowlist 二次校验、过期过滤、基线 `context_source_removed`、malformed 结果映射，以及 Host 装配（`test_p9_extensions_host`、personal memory boundary/e2e、browser BYOK）。实际命令与退出码见 `docs/reports/hook-replacement-implementation-2026-11-30.md`。
