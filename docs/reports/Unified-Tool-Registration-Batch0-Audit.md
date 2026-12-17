# Unified Tool Registration — Batch 0 审计报告

日期：2026-11-21
分支：`refactor/unified-tool-registration`
范围：只读审计 + 基线测试；本 Batch 不修改业务代码（本文件与进度文件除外）。

## 1. 现状注册流程图

```text
build_host()                                  build_browser_agent()
  ├─ FakeReadOnlySearchTool()                   ├─ BangumiApiAdapter / BangumiReviewsAdapter
  ├─ SQLiteSideEffectTool()                     ├─ _BrowserAgentToolRouter（按 capability_id 查表）
  ├─ HostToolRouter（手写 if/elif 分支）         │    └─ bind_conversation_search() 延迟绑定
  │    ├─ "anime"/"search"   -> search_tool     ├─ StaticCapabilityRegistry(4 个定义)
  │    ├─ "synthetic"/"write"-> write_tool      └─ ToolExecutor(port=router)
  │    └─ additional_read_adapters[capability]
  ├─ StaticCapabilityRegistry(内置 2 + 注入的额外 READ 定义)
  └─ ToolExecutor(port=router, reconciliation_port=router)

商业 MCP（仅测试装配）:
  BUSINESS_READ_CAPABILITIES + BusinessMCPExecutor
    -> build_host(additional_read_capabilities=..., additional_read_adapters=...)
    -> HostToolRouter.additional_read_adapters[capability_id]
```

结论：定义（Registry）与执行路由（Router）是两份独立手工维护的数据，同一个工具 ID 出现在
`FAKE_*_CAPABILITY`、Router 的 `if` 分支、以及调用方注入列表中；新增工具必须同时改多处。

## 2. 关键契约确认（对应计划 Batch 0 的 9 项）

1. **唯一键与版本**：Registry 键为 `(capability_id, capability_version, action_id)`；版本必须是
   SemVer（`harness_core/contracts/tools.py:_require_semver`）。
2. **同一 capability 多 action**：允许。Registry 与 Executor 都按三元组解析，`action_id` 是键的一部分。
3. **Router 路由键**：`HostToolRouter` 用 `capability_id + action_id` 的硬编码分支，最后退化到
   `additional_read_adapters[capability_id]`（忽略 action 与版本）；Browser Agent Router 只用
   `capability_id`。
4. **Port 契约**：`ToolExecutionPort.invoke(invocation, context)` 与
   `ToolReconciliationPort.query_outcome(invocation, context)` 都是 async；Executor 对
   `query_outcome` 加 `timeout_seconds` 超时并做输出规范化。
5. **执行路径**：READ 与副作用工具共用 `ToolExecutor.prepare(_existing)` → Policy → Journal
   Intent → `execute` → 结果归一；副作用失败/异常被归为 `unknown_outcome`，不会当作可重试失败。
   INTERACTION 只在 Runtime 内处理，Executor 拒绝非内建 INTERACTION，且永不调用外部 Port。
6. **`build_host()` DI**：手工构造 Journal/Transcript/工具/Router/Registry/Executor/Runtime/
   Supervisor/ControlAPI；额外工具通过 `additional_read_capabilities` +
   `additional_read_adapters` 注入，且被强制为 READ。
7. **MCP 现状**：`harness_adapters/business/client.py` 使用 `mcp` SDK 的 `Client` +
   `streamable_http_client(mode="legacy")`；目录校验为“服务端 tools/list 名称集合必须精确等于
   已配置能力后缀集合”，schema 投影必须逐字段相等，否则 `server_directory_changed` /
   `server_schema_changed` 失败。目录是**手工固定**的，没有动态发现。
8. **Run 创建/恢复的工具来源**：Run 不持久化 Executor 对象；Checkpoint 持久化
   `capability_hashes`（每个可见定义 `digest_json(definition.to_dict())`，含 `policy_version`），
   恢复时 `validate_checkpoint_authority` 要求当前 Registry 计算的哈希与 Checkpoint 完全一致，
   否则 `RecoveryError("visible capability definitions changed since the checkpoint")`。
   待处理调用本身按三元组从 Journal 重新解析定义与执行器。
9. **测试基线**：见第 6 节。

## 3. 受影响文件清单

新增：

- `backend/src/harness_host/tool_composition.py`（ToolBundle / compose_tools / Catalog）

修改：

- `backend/src/harness_host/composition.py`（改为 Bundle 组合；保留 `additional_read_*` 兼容入口）
- `backend/src/harness_host/__init__.py`（导出组合 API）
- `backend/src/otakuneko_backend/browser_agent.py`（改为 Bundle + `DeferredToolExecutor`）

后续 Batch 预计涉及：

- `backend/src/harness_adapters/business/*`（Batch 2/3：Bundle 化、MCP Provider）
- `backend/tests/harness/**`（注册/执行/恢复矩阵测试）
- `docs/`（进度与报告）

## 4. 兼容性风险清单

| 风险 | 评估 |
|---|---|
| `build_host()` 调用方依赖 `search_tool` / `write_tool` 字段 | 保留字段，未改签名语义 |
| `additional_read_capabilities` / `additional_read_adapters` 既有调用方 | 保留参数，内部转换为 Bundle；两条既有错误消息保持 |
| Router 忽略版本 / action 的历史行为 | 新 Router 严格按三元组路由；未知三元组返回 `tool_adapter_unavailable`（失败关闭） |
| Checkpoint `capability_hashes` 语义 | **未改动**；Batch 4 只读消费，避免历史 Run 无法恢复 |
| 手工目录校验（MCP） | Batch 5 新 Provider 独立实现，现有 Business MCP 路径不变 |
| 副作用工具的路由改动 | 组合层只做静态校验；执行/审批/Journal 语义仍由 Core 决定 |

## 5. 最小接口变更建议

- 不修改 Core 契约。`ToolBundle` / `compose_tools` / `ToolCatalogSnapshot` 全部位于 Host 层。
- INTERACTION 不进 Router：Bundle 只登记定义，Runtime 继续独占该命名空间（仅内建 `ask_user`）。
- `ToolCatalogSnapshot` 只保存定义指纹与 provider/executor 身份字符串，不持久化任何可执行对象或凭据。
- Batch 4 计划只消费既有 `capability_hashes`，不改变其计算方式，因此不需要 Journal/Checkpoint 迁移。

## 6. 测试基线（Batch 0 结束时实测）

命令（均在 `backend/`，使用 `uv run --locked`，`--basetemp` 指向 `.artifacts/`）：

- `python -m pytest tests/harness/contracts/test_tool_composition.py` → 22 passed
- `python -m pytest tests/harness/integration/test_batch12_mcp_read.py
  tests/harness/integration/test_batch12_mcp_host_fixture.py
  tests/harness/contracts/test_batch02_ports.py
  tests/harness/contracts/test_batch07_reconciliation.py
  tests/harness/security/test_core_v2_capability_boundary.py` → 43 passed
- `python -m pytest tests/harness/acceptance/test_batch10_standalone.py
  tests/harness/integration/test_batch10_fault_matrix.py` → 16 passed
- `python -m pytest tests/backend/integration/test_browser_agent_tools.py
  tests/backend/integration/test_browser_agent_bangumi_tools.py
  tests/backend/integration/test_personal_memory_tool.py` → 6 passed
- `ruff check src/harness_host src/otakuneko_backend` → pass
- `mypy src/harness_host src/otakuneko_backend/browser_agent.py` → pass

环境注意：仓库默认 `backend/pytest-of-<USER>` 目录存在 ACL/权限问题（WinError 5），
所有 pytest 运行必须显式 `--basetemp=.artifacts/<name>`。
