# Hook 替代与简化 —— 实施报告（2026-11-30）

## 1. 任务来源

- 分析请求：用户（m00001）“分析当前 core 中哪些功能可以用 hook 替代实现（替代后更简单、减少复杂度）”。
- 分析报告：`docs/reviews/hook-replacement-2026-11-30/`（A/B/C 三份范围报告 + `ANALYSIS.md`）。
- 实施授权：用户（m00332）“按照你说的做”。

## 2. 基线规范

| 文件 | 结论 |
| --- | --- |
| `ARCHITECTURE.md` | 已读并修订（ContextProvider → context.contribute 单一贡献路径） |
| `CONTRACTS.md` | 已读并修订 §3.1、§8.4（ADR-0033 修订记录） |
| `docs/adr/ADR-0001.md` | 已读；变更机制要求语义变更先更新 ADR/契约 |
| `docs/migration/MIGRATION.md` | 已读；当前以增量计划与 `docs/reports/` 为准 |
| `docs/adr/ADR-0030`、`docs/contracts/harness-lifecycle-extensions-v1.md` | 扩展点既有规则；A1 沿用现有 context.contribute 点，不新增点 |

## 3. 实施项

### 3.1 A1（推荐，已实施）：删除 ContextProvider 双轨，统一为 `context.contribute`

**问题**：`ContextProvider` 与 `ContextContributor` 请求/结果契约完全相同，engine 维护两条几乎重复的装配/校验/告警路径；`elif` 使 Provider 存在时 MemoryReader 永不执行；生产 Host 把同一对象同时注入两个 Port。

**变更**：
- `ports/context_contributor.py` 吸收 `ContextSourceUnavailable`；删除 `ports/context_provider.py`；`ports/__init__.py` 更新导出。
- `lifecycle/kernel.py`：`contribute_context` 对 `ContextSourceUnavailable` 特判并透传 `safe_error_code`（否则 required 贡献只能得到固定码 `context_contribution_failed`）。
- `runtime/engine.py`：删除 Provider 专用分支，仅保留 contributor 装配；`provider_request` 仅在存在贡献点时派生；MemoryReader 查询仅在“无贡献点”时执行；`_contribute_context` 统一 allowlist 复核、过期过滤、baseline 差集 `context_source_removed`、冲突去重与安全告警码。
- `harness_host/composition.py`、`otakuneko_backend/browser_agent.py`：Host 通过 `build_approval_lifecycle(..., required_contributors=(...))` 注册必需贡献（生产 personal memory 从 `context_provider=` 改为 required contributor），Runtime/Host 删除 `context_provider` 参数。
- `harness_adapters/memory/personal_client.py`、`harness_adapters/fakes/context.py`：实现 `ContextContributor`（保留原 `provide()` 以兼容测试与调用方）。
- 测试支撑：`tests/harness/support.py`、`tests/harness/batch02_support.py` 增加 `required_contributors` 并保持 `make_runtime(context_provider=...)` 参数名不变（内部转 required contributor）；受影响断言迁移。
- 文档：新增 `docs/adr/ADR-0033-unified-context-contribution.md`；修订 `ARCHITECTURE.md`、`CONTRACTS.md`、`docs/contracts/harness-lifecycle-extensions-v1.md`、`docs/contracts/personal-memory-learning-v2.md`；`backend/scripts/batches.json` 的 Core-P4 required_files 路径更新。

**语义**：不新增 hook 点，只删一条重复路径；fail-closed 仍由 core 决定（allowlist、过期、必需失败、invalid result 映射）；无 Journal schema 迁移（保留 `ContextProviderRequest/Result` 契约类型与 `SourceKind.CONTEXT_PROVIDER` 来源类别）。

### 3.2 B1（已实施）：删除死链 `ApprovalPreviewProvider`

- 删除 `ports/approval_preview.py`；清理 `ports/__init__.py`、`contracts/approval.py`（`ApprovalChangePreview*`、`change_preview` 字段/序列化/投影/schema 1.2 条件）、`runtime/approval.py`、`runtime/engine.py`（参数、属性、`_approval_change_preview`、调用与传参）、`events/projector.py`。
- 无测试/生产消费者、无存量持久化写入；前端已有回退，无需迁移。
- 在 `docs/reports/human-interaction-protocol-completion-report.md` 追加 2026-11-30 修订记录。

### 3.3 A2（已实施）：`context_builder_factory` → 类型化窗口覆盖

- `context/window.py` 新增冻结值对象 `ContextWindowOverride(model_context_limit, reserved_output_tokens, context_window_source)`，构造时校验。
- `engine.py` 改为 `context_window_override: Callable[[], ContextWindowOverride | None] | None`，`_active_context_builder` 仅在该值变化时 `replace` 基础 builder 的窗口字段。
- `browser_agent.py` 改为 `_run_context_window_override()`（无声明返回 `None`），不再由 Host 返回 core 的 ContextBuilder 实例。
- 收益：Host→core 的逆依赖收敛为纯值对象；无契约变更。

### 3.4 C1a（已实施）：离线 durable 提交器去重

- 新增 `engine._commit_offline()`，统一 `_commit_waiting_input_terminal`、`_commit_stored_cancellation`、`_commit_stored_pause` 的 `RunState` 替换、五个 pending ref 清理、`RunCheckpoint.create`、`JournalCommit` 与提交后事件发布，不变量单点。

### 3.5 C1b（已实施）：`_pause_requests` 终态清理

- `_finish` 在终态校验后 `self._pause_requests.pop(session.state.run_id, None)`，避免取消/deadline 先于暂停安全检查时按 Run 泄漏条目。

### 3.6 有意保留（本轮未做）

| 项 | 结论与理由 |
| --- | --- |
| A3b summary prompt 入 Profile | 需 ADR-0027/0032 裁决 prompt 归属；避免同批修改上下文摘要契约 |
| B2 审批模式路由 helper | B 报告建议只登记；三处分支位于安全路径，净收益约 −10~−20 行，风险大于收益 |
| B7 debug capture helper | 需 P8 owner 确认非流式 TOOL_DISPATCH 缺口是否有意；helper 化收益很小 |
| 其它 hook 化候选 | A/C 报告均判定“不建议”；Runtime 无与 hook 语义重复的第二套机制 |

## 4. 验证记录（工作目录 `backend/`，`uv run --locked`）

| # | 命令 | 结果 |
| --- | --- | --- |
| 1 | `uv sync --locked` | PASS（Resolved 55 packages / Checked 52；首次沙盒权限失败后以 danger-full-access 重跑成功） |
| 2 | `uv run --locked python -c "import sys; print(sys.executable)"` | PASS：`backend/.venv/Scripts/python.exe` |
| 3 | `uv run --locked python -c "import harness_core.runtime.engine, ..."` import smoke | PASS（imports ok） |
| 4 | `uv run --locked python -m ruff check src tests scripts` | PASS：All checks passed |
| 5 | `uv run --locked python -m mypy src/harness_core src/harness_host src/harness_application src/harness_adapters src/otakuneko_backend` | PASS：Success，236 source files |
| 6 | `uv run --locked python -m mypy src` | FAIL（既有债务）：22 errors / 8 files，均在 `src/otakuneko_services`、`src/otakuneko_infrastructure` 业务模块，与本次改动文件无交集 |
| 7 | 定向 pytest（A1 相关 10 文件，`-p no:cacheprovider --basetemp=.artifacts/pt-a1`） | PASS：64 passed |
| 8 | 定向 pytest（C1 暂停/交互：`test_p6_pause_run.py`、`test_ask_user.py`） | PASS：13 passed |
| 9 | 定向 pytest（B1 审批：`test_batch06_approval.py`、`test_task_run_approval.py`） | PASS：11 passed |
| 10 | 定向 pytest（A2/BYOK/窗口：`test_browser_agent_byok.py`、`test_context_window_journaling.py`、`test_context_budget_assessment.py`） | PASS：25 passed |
| 11 | 全量 pytest（原始环境）：`uv run --locked python -m pytest -q -p no:cacheprovider --basetemp=.artifacts/pt-full` | FAIL（环境性）：11 failed / 1619 passed / 4 skipped；失败均在 `tests/harness/acceptance/test_model_faults_p1.py`、`test_model_host_p1.py`，失败点 `httpx.AsyncClient()` 解析 `NO_PROXY` 中 `[::1]` 抛 `InvalidURL`，与本次改动无关 |
| 12 | 全量 pytest（净化代理环境，见 §5）：同命令 + 进程内覆盖 `NO_PROXY`/`no_proxy` | PASS：**1630 passed, 4 skipped in 135.52s** |
| 13 | `scripts/check.py --batch BatchNN` | NOT RUN：该脚本按批次清单校验；本次为跨 Batch 收敛改动，改用全量 pytest + 定向 mypy + Ruff 等价覆盖（不伪造 Batch 结论） |

## 5. 环境性问题（#11 → #12）

- 本机进程环境含 `NO_PROXY=localhost,127.0.0.1,::1,[::1]`；httpx 将 no_proxy 主机拼成 `all://[::1]` 的 mount key，`URLPattern` 解析失败（`Invalid port: ':1]'`）。
- 通过 pwsh `$env:NO_PROXY=...` 覆盖无效：子进程仍看到旧值（进程环境块存在重复键）。最终以 `uv run --locked python -c` 包装器在**进程内**改写 `os.environ` 后 `subprocess.call([sys.executable, "-m", "pytest", ...])`，在 uv 管理的 `.venv` 解释器上取得全绿；该包装只影响测试进程，不改变仓库代码。
- 结论：#11 为宿主环境缺陷，不是回归。

## 6. 风险与限制

1. A1 是契约级语义收敛：已按 ADR-0001 变更机制新增 ADR-0033 并修订 ARCHITECTURE/CONTRACTS；若评审要求回退，可恢复 `ContextProvider` Port（旧 Port 已删除，需从 ADR 决策反演）。
2. A1 行为变化：注册了贡献点的 Host 不再执行独立 MemoryReader 查询（生产 browser Host 原已通过 Provider 路径抑制，等价）；未注册贡献点且配置 MemoryReader 的 Host 保持原查询路径。测试内核语义（多项排序/必需失败/固定告警码）未变，仅错误码来源更精确（`ContextSourceUnavailable.safe_error_code` 透传）。
3. B1 删除可选契约字段：前端/旧 Journal 数据不读取该字段，无迁移；如有外部消费者读取 `approval.requested` 的 `change_preview`，需在报告中登记。
4. C1a 触及 Journal/Checkpoint 权威路径，已由全量恢复/暂停测试覆盖（1630 passed）。
5. ADR-0033 当前标记 Accepted（实现已完成）；如需更严格的评审流程，可回退为 Proposed 并单独评审。
6. 本次未提交 Git commit。检查时仓库 HEAD 已由外部提交推进到 `ab2a197`（2026-11-30 16:57，作者 showayleo）；本会话未执行 commit，剩余未提交变更以 `git status` 为准。

## 7. 变更文件清单

**源码**：`backend/src/harness_core/runtime/engine.py`、`backend/src/harness_core/ports/context_contributor.py`、`backend/src/harness_core/ports/context_provider.py`（删除）、`backend/src/harness_core/ports/__init__.py`、`backend/src/harness_core/lifecycle/kernel.py`、`backend/src/harness_core/contracts/approval.py`、`backend/src/harness_core/runtime/approval.py`、`backend/src/harness_core/events/projector.py`、`backend/src/harness_core/context/window.py`、`backend/src/harness_host/composition.py`、`backend/src/harness_application/sessions/service.py`、`backend/src/harness_adapters/fakes/context.py`、`backend/src/harness_adapters/memory/personal_client.py`、`backend/src/otakuneko_backend/browser_agent.py`、`backend/scripts/batches.json`。

**测试**：`backend/tests/harness/support.py`、`backend/tests/harness/batch02_support.py`、`backend/tests/harness/contracts/test_context_provider.py`、`backend/tests/harness/acceptance/test_personal_runtime_e2e.py`、`backend/tests/harness/integration/test_personal_boundary.py`。

**文档**：`ARCHITECTURE.md`、`CONTRACTS.md`、`docs/adr/ADR-0033-unified-context-contribution.md`（新增）、`docs/contracts/harness-lifecycle-extensions-v1.md`、`docs/contracts/personal-memory-learning-v2.md`、`docs/reports/human-interaction-protocol-completion-report.md`、`docs/reviews/hook-replacement-2026-11-30/ANALYSIS.md`、本报告。
