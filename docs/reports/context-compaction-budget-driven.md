# Context Compaction 预算驱动改造验证（ADR-0032）

- 日期：2026-11-29
- 结论：**PASS**（定向测试与全量 harness 套件均通过；mypy 仅剩既有基线错误）
- 决策来源：[ADR-0032](../adr/ADR-0032-budget-driven-session-compaction.md)（用户 2026-11-29 决策：只有接近上下文窗口上限时才压缩）
- 关联：[ADR-0027](../adr/ADR-0027-context-budget-evaluation-and-proactive-autocompact.md)、[ADR-0028](../adr/ADR-0028-same-run-auto-compact-and-continuation-boundary.md)、[CONTRACTS §7.12](../../CONTRACTS.md)

## 1. 变更内容

### 生产与契约

| 文件 | 变更 |
|---|---|
| `backend/src/harness_application/sessions/context_projection.py` | 删除 `_RECENT_ENTRY_COUNT = 8`、recent/backlog 与 `ContextSummaryRequest` 构造；投影改为「有效摘要 + 未被覆盖的全部原文」；`summary_request` 恒为 `None`；`SESSION_INDEX` 仅在存在有效摘要时注入 |
| `backend/src/otakuneko_backend/browser_agent.py` | BYOK profile `max_history_messages` 400 → 0（不限），使 Runtime 压力评估可见完整历史 |
| `CONTRACTS.md` §7.12 | 新增「摘要请求来源（ADR-0032）」：应用层不再以历史条数产生摘要请求，只按源版本幂等保存 Runtime 发起的摘要 |
| `docs/adr/ADR-0032-budget-driven-session-compaction.md` | 新增 ADR（Accepted） |
| `docs/adr/ADR-0028-...md` | 追加更新注记：背景 #1 的 backlog 驱动已移除，其余决策不变 |

> 说明：`browser_agent.py` 与 `test_browser_agent_bangumi_tools.py` 工作树中还包含先前在途改动；本 ADR 只涉及上述 `max_history_messages` 一行及一行断言。

### 测试改写（按新语义）

注入显式 `ContextSummaryRequest`（应用层不再自动产生请求），或改由 Runtime 压力路径驱动：

- `backend/tests/harness/acceptance/test_core_v2_autocompact.py`：投影断言改为 `summary_request is None` + 全量原文；摘要类用例改为 `runtime.run(..., summary_request=...)` 注入；大 index 用例改为「index 被确定性压缩后保留」。
- `backend/tests/harness/acceptance/test_core_v3_long_run_context.py`：新增 `_summary_request(entries)`；场景 A/C/D 显式注入；`_seed_script` 去掉依赖旧 backlog 的摘要 turn；场景 B 走 service 路径并手动登记 admission，保证工具结果回读仍可用。
- `backend/tests/harness/acceptance/test_core_v3_compaction_runtime.py`：test1 改为显式注入；test4 改为「应用层投影不再请求摘要」。
- `backend/tests/harness/acceptance/test_core_v3_compaction_recovery.py`：三个恢复用例改为手工请求注入。
- `backend/tests/harness/security/test_forgotten_context.py`：摘要覆盖前 2 条的手工请求；撤销后摘要仍被丢弃。
- `backend/tests/harness/integration/test_reasoning_history_replay.py`：投影断言按新语义重写（全量投影、continuation 过滤、无 summary_request）。
- `backend/tests/harness/integration/test_context_baseline.py`：原「resume 时重建摘要」场景改为「摘要失效后丢弃摘要并投影修正后的全量原文」（测试改名 `test_stale_summary_is_dropped_and_corrected_content_is_projected`）。
- `backend/tests/harness/integration/test_core_v3_cache_and_usage.py`、`backend/tests/harness/security/test_core_v2_summary_persistence.py`：新增 `_inject_summary_request` 包装 `_project_history`，在测试内注入一次摘要请求；cache 用例的确定性裁剪断言改为「发生时校验」。
- `backend/tests/backend/integration/test_browser_agent_bangumi_tools.py`：`max_history_messages == 0`。

## 2. 验证记录

所有命令在 `backend` 下执行，使用 `uv run --locked`（`.venv`）。

### 2.1 定向测试（10 个受影响文件）

```powershell
uv run --locked python -m pytest tests/harness/acceptance/test_core_v2_autocompact.py tests/harness/acceptance/test_core_v3_long_run_context.py tests/harness/acceptance/test_core_v3_compaction_runtime.py tests/harness/acceptance/test_core_v3_compaction_recovery.py tests/harness/security/test_forgotten_context.py tests/harness/integration/test_reasoning_history_replay.py tests/backend/integration/test_browser_agent_bangumi_tools.py tests/harness/integration/test_context_baseline.py tests/harness/integration/test_core_v3_cache_and_usage.py tests/harness/security/test_core_v2_summary_persistence.py -q --tb=line -p no:cacheprovider --basetemp='.artifacts/pytest-tmp-adr0032'
```

结果：**48 passed, 1 warning in 8.88s，退出码 0**。

### 2.2 全量 harness 套件

```powershell
uv run --locked python -c "import os,pytest; [os.environ.__setitem__(k, ','.join(t for t in os.environ.get(k,'').split(',') if t != '[::1]')) for k in ('NO_PROXY','no_proxy')]; raise SystemExit(pytest.main(['tests/harness','-q','--tb=line','-p','no:cacheprovider','--basetemp=.artifacts/pytest-tmp-adr0032']))"
```

结果：**1621 passed, 4 skipped in 116.03s，退出码 0**。4 个 skip 为既有条件跳过（2 个 `contract has no schema_version`、2 个需 `HARNESS_LIVE_MODEL_TESTS=1`）。

### 2.3 静态检查

```powershell
uv run --locked python -m ruff check tests/harness src/harness_application/sessions/context_projection.py src/otakuneko_backend/browser_agent.py
```

结果：**All checks passed，退出码 0**。

```powershell
uv run --locked python -m mypy src
```

结果：`23 errors in 9 files (checked 338)` —— 全部位于既有文件（`business_jobs.py`、`business_job_repository.py`、`archive_dataset_repository.py`、`repository_sets.py`、`archive_index.py`、`archive_datasets.py`、`interest_foundation.py`、`harness_host/tool_composition.py`），本次改动的 `context_projection.py` 与 `browser_agent.py` 无错误；记为**既有基线，未由本任务引入**。

### 2.4 环境噪声与归因

- **pytest basetemp 权限**：默认 `backend/pytest-of-<USER>` 为旧 sandbox 运行遗留、不可读（ACL 诊断 `VERDICT=UNREADABLE`，无法修复）。按仓库门禁约定改用 `--basetemp='.artifacts/pytest-tmp-adr0032'`。
- **uv 缓存沙盒拒绝**：沙盒内 `uv` 无法初始化缓存（`sdists-v9\.git: 拒绝访问`）；按 AGENTS.md 以非沙盒方式重跑。
- **`NO_PROXY` 方括号 IPv6**：本机 `NO_PROXY=localhost,127.0.0.1,::1,[::1]` 会让 httpx 0.28 构造 `AsyncClient()` 抛 `httpx.InvalidURL: Invalid port: ':1]'`，导致 `test_model_faults_p1.py`（8 个）与 `test_model_host_p1.py`（3 个）失败。已在 Python 进程内 sanitize `NO_PROXY/no_proxy` 后重跑，与本次改动无关；首次未 sanitize 的全量结果为 14 failed / 1607 passed，其中 3 个失败确由 ADR-0032 引起（旧投影假设），已按新语义改写后修复。

## 3. 已知风险与未执行项

1. **未做真实 BYOK 手动验收**：运行中的前端应用需要重启后端/刷新页面才能验证「短会话不再出现压缩卡」；本次仅完成自动化测试。
2. **成本与延迟**：移除 400 条上限、短会话注入全量原文后，长会话每轮 prompt 会增长到接近 allowed（用户配置约 616K 输入），费用与首 token 延迟上升；换更小窗口模型时首次调用仍按 ADR-0028 只做确定性裁剪，极端情况安全失败。
3. **`llm-summary-v1` 的 before/after 口径**（摘要请求快照估算 vs `estimate_text_tokens` 正文长度）仍不可比，前端「压缩前/压缩后」文案问题按 ADR-0032 决策 7 另案处理。
4. 未提交 Git commit（按项目规则）。
