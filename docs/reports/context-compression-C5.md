# Context Compression & Retrieval — C5 阶段报告

- 阶段：C5（恢复一致性、Provider Continuation、Prompt Cache 与长程任务评估）
- 日期：2026-11-23
- 状态：**PASS（离线 Fake Provider / SQLite 验收）；真实 Provider 与付费长程评估 NOT RUN**
- 依据：`ARCHITECTURE.md`、`CONTRACTS.md` §7.11/§7.12/§8.6/§8.7/A.8、ADR-0022/ADR-0023/ADR-0025/ADR-0026/ADR-0027/ADR-0028

## 1. 实施目标

C5 不重新设计 C1–C4，只补齐压缩后的稳定执行能力：

1. 压缩前后的 RunState / LoopState / 已提交事实游标 / Checkpoint / ContextSnapshot 来源版本 / CompactionOperation / 未结算 Invocation / Recovery 计数 / 预算在进程退出后能够根据已提交事实继续执行，不把 LLM 摘要当作权威运行状态。
2. Provider Continuation 在压缩改变可见历史后安全降级：丢弃失效私有续接状态、产生可诊断 warning、重建合法语义历史、不伪造 reasoning/签名。
3. Prompt Cache 稳定的前缀与可观测性：记录真实 usage（缺失为 unavailable，不伪造 0）、压缩成本与估算收益。
4. 用可重复、无付费成本的长程场景 A–H 验证压缩、回读、恢复、撤销、多窗口与前端轨迹。
5. 给出指标与验收矩阵，明确标注 NOT RUN / NOT VERIFIED。

## 2. 实际修改文件

| 文件 | 变更 |
|---|---|
| `backend/src/harness_core/runtime/engine.py` | `resume` 增加 started 摘要的 fail-closed 分支；`_restore_context_baseline` 允许 C4 压缩后的合法历史重基线；`_RunSession` 增加 compaction/continuation 状态；C4 同 Run 重建 history；continuation 清理与 `continuation_degraded` warning；extractive/LLM summary 事件埋点；proactive summary 触发与防 thrash |
| `backend/src/harness_core/loop/state.py` | 新增 `context_summary_request_fact_id`；`to_checkpoint_dict` / `from_checkpoint_dict` 同步 |
| `backend/src/harness_core/loop/facts.py` | 允许 completed/failed 后以更高 `summary_version` 重新请求摘要；记录 request fact id |
| `backend/src/harness_core/state/checkpoint.py` | `CHECKPOINT_VERSION = "2.6"`（保留 2.1–2.5 兼容读取） |
| `backend/src/otakuneko_backend/browser_agent.py` | 浏览器 BYOK Run 窗口来源：显式 `HARNESS_MODEL_MAX_CONTEXT_TOKENS` > 文档化 fallback 65 536；reserved = min(16 384, limit//4)；C1 能力注册与 artifact store |
| `backend/src/harness_host/composition.py` | ToolExecutor/SessionService 接入 Artifact port；ContextBuilder 使用 Provider 窗口 |
| `backend/src/harness_core/context/{budget,window,builder}.py` | C3 预算评估与窗口解析（C5 复用） |
| `backend/src/harness_core/contracts/{context,events,compaction,artifacts,tools}.py` | C1–C4 契约 |
| `backend/tests/harness/acceptance/test_core_v3_long_run_context.py` | 新增，6 tests，C5.4 A/B/C/D/F/G |
| `backend/tests/harness/acceptance/test_core_v3_compaction_runtime.py` | 新增，2 tests（同 Run 摘要、proactive） |
| `backend/tests/harness/acceptance/test_core_v3_compaction_recovery.py` | 新增，2 tests（completed/started 崩溃窗口） |
| `backend/tests/harness/integration/test_core_v3_cache_and_usage.py` | 新增，4 tests（稳定前缀、cache/usage 观测） |
| `backend/tests/backend/integration/test_browser_agent_{tools,bangumi_tools}.py` | 既有测试期望更新（新增 C1 两个能力，共 8 个工具） |
| `docs/adr/ADR-0028-same-run-auto-compact-and-continuation-boundary.md` | 新增 |
| `CONTRACTS.md` / `ARCHITECTURE.md` | C1–C5 契约与现状更新 |
| `docs/reports/context-compression-C3.md` / `ADR-0027` | 补 engine 接线与浏览器窗口最终策略 |

## 3. 契约变更（已写入 CONTRACTS.md）

- §7.12「压缩后恢复」：`started` 摘要崩溃 → `context_summary_unknown` 受控失败，不重放未验证模型调用；`completed` 但应用层摘要缺失 → `context_summary_persistence_missing`（W9 既有语义保留）。
- §7.12「continuation 边界」：压缩覆盖 provider 连续历史时丢弃 `continuations`/`run_continuations`/`protocol_exchange`，`protocol_exchange_valid=False`，下一 Snapshot 记 `continuation_degraded`；禁止伪造 reasoning/签名。
- §8.6：压缩成本与 cache 指标（before/after 估算、summary usage、compaction latency、estimated savings）；Provider 未提供的 usage/cache 维度为 unavailable/null，不写 0。
- §8.7：Checkpoint 2.6（`context_summary_request_fact_id`，兼容读取 2.1–2.5）。
- A.8：C4 同 Run 摘要与 C5 continuation 降级、崩溃窗口错误码。

## 4. 关键设计决策

1. **摘要 started 窗口 fail-closed**：`resume` 在重放 pending facts 后若 `context_summary_status == "started"`，直接 `_finish(FAILED, "context_summary_unknown")`；`_finish` 补 `context.compaction.failed(error_code="run_interrupted")`。理由：摘要模型调用结果未知，重试会重复计费并可能污染摘要；W9 契约要求受控失败。实测崩溃窗口测试通过。
2. **completed 窗口按已提交事实恢复**：摘要 Completed 事实已提交 → resume 后投影（应用层 `save_summary`）提供 SESSION_SUMMARY，Runtime 使用新的历史视图继续；测试证明 `final_answer`、transcript 原文与预算均保持。
3. **压缩边界 continuation 降级**：压缩成功后清空内存 continuation 并标记 `continuation_reset_pending`，下一次 `_call_model` 追加 `continuation_degraded` warning；历史由 `_degraded_history`/`_protocol_exchange` 重建为普通消息，不重放旧私有 continuation。
4. **历史重基线合法性**：`_restore_context_baseline` 只在 `compaction_rebased`（status completed 且历史含 SESSION_SUMMARY）时接受 order version 变化；其他情况仍是契约违规。
5. **Prompt Cache 只做通用契约**：稳定前缀由既有排序保证（system/tool 定义/真实交互顺序）；压缩后摘要与来源版本进入 build_metadata；Provider 专用 cache 参数留在 Adapter，不写入 Core。
6. **长程评估使用 Fake Provider + 真实 Runtime 入口**：应用层 `SessionService`、Runtime、Journal、SQLite/InMemory transcript 与真实 ContextBuilder 全链路，不调用付费模型。

## 5. 数据迁移影响

- Checkpoint 2.6 为增量可读版本；旧 Checkpoint（2.1–2.5）按既有 `from_dict` 缺省兼容读取，无需数据迁移。
- Artifact/SQLite schema v15（C1）由新库迁移副作用创建；旧 Run 结果无 Artifact 引用时行为不变。
- `transcript_summaries` / `transcript_indexes` 无 schema 变更。
- 无破坏性迁移；工作区中的用户既有未提交改动未触碰。

## 6. 测试命令与真实结果

环境配方（Windows 沙盒）：每条命令先设置
`$env:UV_CACHE_DIR='backend/.artifacts/uv-cache'`，创建 workspace 内 fresh `$env:TEMP/$env:TMP`，`cd backend`；清理代理变量后运行（否则 ambient `NO_PROXY` 使部分 httpx 测试报 `InvalidURL: Invalid port: ':1]'`）。

| 命令 | 结果 |
|---|---|
| `uv run --locked python -m pytest tests/harness/acceptance/test_core_v3_compaction_runtime.py tests/harness/acceptance/test_core_v3_compaction_recovery.py tests/harness/acceptance/test_core_v3_long_run_context.py -q -p no:cacheprovider` | **10 passed, exit 0** |
| `uv run --locked python -m pytest tests/harness/integration/test_core_v3_cache_and_usage.py -q -p no:cacheprovider` | **4 passed, exit 0**（c3 交付，Lead 复核于定向集） |
| 定向回归（22 文件：autocompact / core_v3 三件 / continuation / long_context / budget_restart / continuation_restart / provider_continuation_journal / recovery_entry_points / budget_assessment / compaction_events / context_length_adapter / tool_result_artifacts / batch08_snapshot / compaction_privacy / session_expand / summary_persistence / context_revocation / forgotten_context 等） | **121 passed in 3.59s, exit 0** |
| `uv run --locked python -m pytest tests/harness -q -p no:cacheprovider`（清理代理后） | harness 除 `test_batch12_mcp_read` 5 个用户 WIP 失败外全绿；完整的 `tests/harness tests/backend` 全量为 **2214 passed, 6 failed, 28 skipped, exit 1**（见 §8） |
| `uv run --locked python -m pytest tests/harness tests/backend -q -p no:cacheprovider` | **2214 passed / 6 failed / 28 skipped in 312.56s** |
| 浏览器/MCP/会话标题回归子集 `pytest ... -k "browser_agent or mcp_dynamic or session_title or standalone"` | **35 passed, 320 deselected, exit 0** |
| `uv run --locked python -m ruff check src/harness_core src/harness_adapters src/harness_application src/harness_host tests/harness scripts` | **All checks passed!** |
| `uv run --locked python -m ruff format --check`（Harness 范围） | 我们改动的 15 个文件已格式化；剩余 10 个未格式化文件全部是用户既有 WIP（`business/*` 新文件、`contracts/execution.py`、`mcp_composition.py`、`scripts/mcp_*fixture.py`、`test_unbounded_budget*` 等，git status M/??） |
| `uv run --locked python -m mypy src/harness_core src/harness_adapters src/harness_application src/harness_host`（check.py 内） | **PASS**；`mypy src` 全量余下 30 个错误位于用户 WIP `otakuneko_*` 文件（非本次引入） |
| `frontend`：`pnpm vitest run`（c2 交付，threads pool + realpath patch） | **24 passed, exit 0**；`pnpm typecheck` 0；`pnpm lint` 0 |

## 7. C5 长程场景验收（A–H）

| 场景 | 覆盖 | 证据 |
|---|---|---|
| A 长对话（100+ 轮） | `test_hundred_turn_session_compacts_and_continues_deterministically`：100 transcript entries + 投影 summary_request → 3 次模型调用（INVOKE→摘要→FINAL），压缩后新 Snapshot 不含被覆盖原文、含 SESSION_SUMMARY，final 正常 | PASS |
| B 大量工具结果 | `test_tool_results_survive_compaction_and_are_readable_by_invocation`：10 个 seed Run（20 条历史）→ 主 Run 3 次工具调用 + 1 次压缩（5 requests）；`tool_result.read` 逐 invocation 回读 `source=="journal"`、digest 匹配、分页拼接还原全文；回读后 `tool.invocations` 仍为 3（不重放） | PASS |
| C 精确历史提问 | `test_expand_recovers_precise_early_content_after_compaction`：压缩后 `session.conversation.expand` 按 `entry_ref` 读取 entry-7 原文（超过搜索 600 字符上限），text/role/source_version/content_digest/total_chars 与 TranscriptEntry 一致 | PASS |
| D 连续压缩 | `test_repeated_compaction_is_bounded_and_never_replays_tools`：5 次工具调用 / 7 requests；started llm-summary ∈[1,3]、completed ≤3、failed ≤3、tool 各一次，无无限压缩 | PASS |
| E 中断恢复 | `test_resume_continues_after_committed_summary_is_projected`（completed 窗口后 resume 成功续跑）、`test_resume_after_summary_started_emits_failed_compaction_event`（started 窗口 fail-closed + failed 事件） | PASS |
| F 权限撤销 | `test_deleted_or_invalidated_sources_cannot_be_read_back`：`invalidate_source` 后 expand 返回 None、adapter FAILED `source_not_found`；`delete_session` 后 expand 抛 `SessionAccessDenied`；既有 security 测试回归通过 | PASS |
| G 多 Provider 窗口 | `test_provider_window_is_configured_for_the_context_builder`：context_limit 2048/4096/8192 均进入 `snapshot.build_metadata["model_context_limit"]`；多 Provider Fake（`FakeModelA/B` 8192 等）与注入网关在既有套件中通过 | PASS |
| H 前端执行轨迹 | c2 交付的 `activityTimeline`/`ActivityTimeline` 测试：reconnect/replay 去重、未知事件容错、loading 收敛；24 tests passed | PASS（组件级；真实浏览器 SSE 重连 NOT RUN） |

补充：C4 同 Run 场景 `test_summary_within_run_removes_covered_history_from_next_snapshot` 证明压缩后下一次主调用立即使用新 Snapshot（3 requests；旧正文不在请求中；`continuation_degraded` warning 存在；transcript 原文保留）；proactive 场景证明在预算耗尽前由 Runtime 请求摘要。

## 8. 未通过或未执行项

1. **真实 Provider 长程评估 NOT RUN**：无外部 API key / 网络 / 费用授权，未调用付费模型生成 100+ 轮真实语义任务；所有长程场景使用 Scripted/Fake Provider。可执行入口已保留（同一 Runtime 入口 + `HARNESS_LIVE_MODEL_TESTS=1` 的 live 测试基础设施）。
2. **真实浏览器 / 进程级 SSE 重连 NOT RUN**：沙盒不能启动 dev server；前端组件测试已覆盖事件重放与去重，报告保留复验步骤（C2 报告 §9）。
3. **全量套件余下 6 个失败均为用户既有 WIP / 环境限制**，非本次改动引入：
   - `tests/harness/integration/test_batch12_mcp_read.py` 5 个：用户 WIP MCP 目录/远端执行重构漂移（例如断言期望 `server_schema_changed` 实得 `server_directory_changed`；`test_business_mcp_executor_uses_trusted_identity_and_real_streamable_http` 需要本地 streamable-http 服务，offline conftest 禁止网络）。
   - `tests/backend/acceptance/test_standalone.py::test_installed_business_wheel_launches_outside_repository`：需要安装/启动外部进程与网络能力，沙盒限制。
   - 代理变量导致的 `test_model_faults_p1` 8 / `test_model_host_p1` 3 已通过清理 `NO_PROXY/ALL_PROXY/HTTP(S)_PROXY` 消除（已实测）。
4. **ruff format 门禁**：仓库余下 10 个未格式化文件属用户 WIP；未擅自格式化用户未提交文件，避免覆盖其工作。
5. **真实 Provider continuation 映射**：未实现跨压缩边界的私有 continuation 映射（ADR-0028 明确不要求），只做安全降级。
6. **BYOK 浏览器窗口**：`ModelTarget` 无窗口字段，当前使用显式 env 或 fallback 65 536；对 200K 窗口模型偏保守（记录在 C3 报告 §7.3 / ADR-0027 决策 7）。

## 9. 兼容性风险

- Checkpoint 2.6 新增键只在 2.6 写入；旧版本读取通过缺省兼容。若外部工具断言旧版本号需同步（本仓库内已同步 4 处既有断言）。
- 压缩后丢弃 continuation 会降低供应商缓存/推理连续性收益，但保证协议正确性；只在发生真实压缩时触发。
- 摘要失败或 started 崩溃会以受控失败结束 Run（不是静默继续）；这是 W9 契约要求，调用方需按错误码展示/重试。
- 摘要为 LLM 派生数据，语义仍可能遗漏细节；系统通过 SourceRef + expand/tool_result.read 提供精确回读兜底，不承诺无限上下文。
- 新增 Artifact 存储（schema v15）受单条 1 MiB / 单 Run 8 MiB 上限约束；超限明确报告不可完整保留。
- 浏览器 fallback 窗口 65 536 可能比真实模型能力小，导致更早裁剪；可通过 `HARNESS_MODEL_MAX_CONTEXT_TOKENS` 显式配置。

## 10. 阶段结论

**C5 PASS（离线验收）**：压缩与恢复一致性、continuation 安全降级、缓存/usage 观测、长程场景 A–G 与前端组件轨迹 H 均有可重复测试证据；进程中断窗口按 Journal/Checkpoint 已提交事实恢复，不重放写工具、不把摘要当权威状态。真实 Provider / 付费评估 / 真实浏览器 SSE 明确标记 NOT RUN，不作为 PASS 依据。
