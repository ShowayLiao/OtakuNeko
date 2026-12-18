# B5 质量/测试完整性/文档 Review 报告

- 仓库：`.`（Windows）
- 分支：`refactor/unified-tool-registration`，HEAD=`6493055`
- 审查对象：**全部未提交工作区改动**（tracked 用 `git diff`，未跟踪新文件直接读，删除文件用 `git show HEAD:<path>`）；`git status` 统计 148 modified / 150 untracked / 8 deleted（backend 临时目录 Permission denied 噪声已排除）
- 审查性质：**只读**。本报告是本 review 唯一写入的文件；未修改任何源码/测试/配置/文档，未做 git 写操作，未运行 pytest / `uv sync` / 构建 / 前端命令。
- 门禁数据来源：本 review 不重复执行 Lead 已跑门禁；下文引用的 PASS/FAIL 与文件清单来自 **Lead 本批次实测结果（2026-11-23）**，并在文中标注"Lead 实测"。
- 报告结构：范围与方法 → 总体结论 → 测试完整性逐文件表 → P0/P1/P2 → 文档/CI 不一致 → 未覆盖区域/NOT RUN → 自检记录。

---

## 1. 范围与方法

| 维度 | 内容 |
|---|---|
| 测试改动 | `git diff -- backend/tests`：31 个 tracked 文件，+910/−44（含 2 个测试支持文件、1 个 contract fixture） |
| 前端测试改动 | 5 个 tracked 测试文件被修改；1 个测试文件被删除（`ApiSettings.test.tsx`，随 `ApiSettings.tsx` 功能移除）；3 个新测试文件未跟踪 |
| 新增测试 | 未跟踪测试条目 56 个（backend 39、harness 17，其中 `tests/harness/benchmark/` 展开为 13 个测试文件） |
| 非测试改动 | 新增/修改 backend src、MCP 动态注册与迁移、benchmark/evals 包、ADR-0023..0028、CONTRACTS/ARCHITECTURE、CI workflow、前端重构 |
| 已读证据 | `git diff`（逐 hunk）、`git show HEAD:` 删除文件、新增源文件与测试、`backend/scripts/check.py`、`check_backend.py`、3 个 workflow、ADR-0023..0028、CONTRACTS/ARCHITECTURE diff、15 份新报告抽样、前端 vitest 文件与实现 |

**判定口径**：对每个被修改的测试文件，判断该改动属于下列哪一类——*合理适配*（实现/契约变更导致的必要调整，且有其他测试保住原语义）、*加强*（新增断言或新增用例）、*语义变更（有 ADR 依据）*、*需关注*（合法但削弱了某类断言或覆盖需要记录）、*掩盖回归*（删断言/放宽期望以迁就实现而无契约依据）。本 review 未发现最后一类。

---

## 2. 总体结论

**总体判定：P1 四条 + P2 十条；未发现 P0（无"删断言掩盖核心回归"证据）。**

1. **测试完整性总体良好，但有一处红测**：31 个后端 tracked 测试改动中没有一条是"改期望迁就实现"式掩盖；语义变更（预算收尾、checkpoint 版本、context 窗口、media source 命名、bangumi 身份验证）都有对应 ADR/契约或新增回归测试支撑；新语义的专门回归文件 `backend/tests/harness/integration/test_tool_budget_wrap_up.py`（182–263 行）存在且断言充分。**但是**：`test_batch12_mcp_read.py` 的共享夹具只补了 2 个新工具、未补齐实现新增的 4 个读能力，导致 4 个用例真实回归红（P1-4）。
2. **P1-1（CI 阻断，已确认）**：`ruff format --check` 在当前工作区必然失败（Lead 实测 ≥57 个 `.py` 未格式化），而该检查内嵌在两条 CI 门禁链路中（`backend/scripts/check.py:294-308`、`backend/scripts/check_backend.py:1777`），因此 `harness-offline` 与 `business-offline` 两个 workflow 都会红；现有报告却写"仅 10 个文件、均为既有 WIP"（`docs/reports/benchmark-implementation-report.md:248`、`docs/reports/context-compression-C5.md:77`），数字已过时且低估。
3. **P1-2（文档/契约缺口）**：`RunBudget` schema 3.0 + `None`=无累计上限 + **生产默认 unbounded**、以及 checkpoint 版本 3.0（unbounded 预算时由 `engine.py:8268-8274` 写入）是跨 Runtime/持久化/recovery 的语义变更，但 `CONTRACTS.md`、`ARCHITECTURE.md`、全部 `docs/adr/*.md` 对 `unbounded`/`budget_mode`/`RunBudget 3`/`Checkpoint 3.0` **零命中**；只有一份 `docs/reports/unbounded-budget-and-journal-metering.md`。这违反仓库规则"重要语义变更先提出 Contract/ADR 修订方案"。且 `CONTRACTS.md:169` 明确写"Checkpoint 编码版本当前为 2.6"，与引擎实际写 3.0 冲突。
4. **P1-3（测试陈旧，红）**：`frontend/src/features/Settings/DataSettings.tsx` 被扩展为 683 行的数据源管理界面（8 处 `Alert`、多个按钮），但 tracked 的 `DataSettings.test.tsx:6-13` 未更新，仍断言"只有 1 个按钮 + 唯一 alert"；Lead 实测 vitest `1 failed / 34 passed 文件`（失败在 `DataSettings.test.tsx:12` 多 alert）。`frontend-quality.yml:43-50` 只跑 lint/typecheck/build、不跑 vitest，所以 CI 不拦截，但仓库测试证据被破坏。
5. **P1-4（真实回归红测）**：`test_batch12_mcp_read.py:499/521/563/594` 4 个失败已确证为本次实现改动（`BUSINESS_READ_CAPABILITIES` 增至 10 个）后测试共享夹具未同步（`_server()` 仍只注册 6 个工具）导致，**非环境问题**；详见 P1-4。
6. **其余 P2** 集中在：新流式上限（8 MiB / 65,536 frames）的边界未被精确断言、`batch08` 测试参数替换的等价覆盖说明、reasoning 隐私断言从"全文扫描"降为"顶层键检查"、Bangumi"每 Run 验证一次"的安全属性变化、`backend/benchmark/` 不在 ruff/mypy 门禁、CI 对 Batch12-server/MCP/Personal/migration/前端 vitest/e2e 的覆盖缺口、报告数字过时、11 个 Windows `NO_PROXY [::1]` 本机环境失败暴露的测试脆弱性、仓库清理度问题。
7. **修复顺序建议**：① 机械修复 format（不涉语义）；② 补 `RunBudget 3.0/unbounded` 与 `Checkpoint 3.0` 的 Contract/ADR（或回退默认 unbounded）；③ 更新 `DataSettings.test.tsx` 或用新测试替换；④ 同步 `test_batch12_mcp_read.py` 夹具补齐 4 个能力（P1-4）；⑤ 再把 `backend/benchmark` 与 MCP/Personal gate 纳入 CI，并刷新报告数字。

### 2.1 门禁实测摘要（Lead 2026-11-23，本 review 未重复执行）

| 门禁 | 结果 |
|---|---|
| `uv sync --locked` | PASS |
| `ruff check`（Harness + scripts + tests；business 由 check_backend.py） | PASS |
| mypy（Harness 四包，156 files） | PASS |
| 前端 `pnpm lint` / `pnpm typecheck` / `pnpm build` | PASS（lint 有 2 个 `<img>` warning；build 为 Next.js 生产构建成功，17 个静态页） |
| 前端 `pnpm test`（vitest） | **1 failed / 34 passed 文件**（`DataSettings.test.tsx:12`，见 P1-3） |
| `tests/backend` 全量 | PASS 994 passed / 24 skipped（Postgres DSN 缺失） |
| `tests/harness` 全量 | **16 failed / 1247 passed / 4 skipped**：4 个本次真实回归（P1-4，`test_batch12_mcp_read.py`）+ 11 个 Windows `NO_PROXY` 含 `[::1]` 的 httpx.InvalidURL 本机环境失败 + 1 个诊断时漏 `--basetemp` 导致的 PermissionError（可忽略；正式门禁必须 `--basetemp`） |
| `ruff format --check` | **FAIL**：≥57 个 `.py` 未格式化（P1-1），`harness-offline` 与 `business-offline` 均会被该检查阻断 |

---

## 3. 测试完整性逐文件表

### 3.1 后端 tracked 修改（31 文件，+910/−44）

| # | 文件（`backend/...`） | 规模 | 判定 | 依据（file:line） | 说明 |
|---|---|---|---|---|---|
| 1 | `tests/harness/acceptance/test_batch02_vertical_slice.py` | +10/−3 | 语义变更（ADR-0023 有依据） | `test_batch02_vertical_slice.py:516-531` | `max_tool_calls=0` 由 FAILED 改为 SUCCEEDED：工具提案按未执行 REJECTED、保留 Step 给收尾模型调用；断言加强（1 条 TOOL_FAILED、status=REJECTED、error_code/category、len(model.requests)=2、tool.invocations 为空）。与 ADR-0023 决策 1/3 及 `CONTRACTS.md:410-422` 一致，**不是掩盖**。 |
| 2 | `tests/harness/acceptance/test_batch08_long_context.py` | +13/−4 | 合理适配（参数替换） | `test_batch08_long_context.py:157-165、185-192` | 原 `max_steps=2` 参数换成 `max_steps=1`（期望 used_tool_calls/used_steps 一并参数化）。语义原因：Step 耗尽时预留给收尾模型调用，故不再执行工具。原场景的等价覆盖见 #18 新增文件与 `test_core_v2_tool_budget_rejection.py`；P2-2 记录差异。 |
| 3 | `tests/harness/batch02_support.py` | +3 | 合理适配 | `batch02_support.py:61,71` | `make_runtime` 新增 `artifact_store: ToolResultArtifactPort \| None` 并透传，适配 C1 ToolResult Artifact，未削弱断言。 |
| 4 | `tests/harness/contracts/test_batch01_contracts.py` | +3/−1 | 合理适配（精度调整） | `test_batch01_contracts.py:510-511` | 由 `"reasoning" not in json.dumps(...)` 改为精确键名 `'"reasoning"'`/`'"reasoning_content"'`；原因是新增 `usage.reasoning_tokens` 会误命中。P2-3：不再扫描任意"值内子串"。 |
| 5 | `tests/harness/contracts/test_batch05_checkpoint.py` | 2/2 | 合理适配 | `test_batch05_checkpoint.py:57-59、70` | 非法主版本从 `3.0` 改为 `4.0`（`checkpoint.py:34` 现接受 major {1,2,3}，3.0 已合法），当前版本断言 2.5→2.6。方向正确，但与 `CONTRACTS.md:169`"当前 2.6"存在文档缺口（P1-2）。 |
| 6 | `tests/harness/contracts/test_batch09_reasoning_adapter.py` | 2/1 | 合理适配（精度调整） | `test_batch09_reasoning_adapter.py:605-620` | 同 #4 的精确键名化，保留 `'"thinking"'` 检查。P2-3。 |
| 7 | `tests/harness/contracts/test_batch12_mcp.py` | +7 | 加强 | `test_batch12_mcp.py:34-37、102` | examples 新增 6 个读工具；新增 `mapped.run_id == "run-1"`。纯新增/强化。 |
| 8 | `tests/harness/contracts/test_core_v2_model_stream.py` | +41 | 加强 | `test_core_v2_model_stream.py:195-214` | 新增本地流上限诊断正例（limit=bytes/frames、frames、content_bytes）与非法诊断负例，对应 `CONTRACTS.md:374`。 |
| 9 | `tests/harness/contracts/test_model_cache_usage.py` | +2 | 合理适配 | `test_model_cache_usage.py:52,65` | usage 期望新增 `reasoning_tokens: None`，适配新增可选字段。 |
| 10 | `tests/harness/fixtures/contracts/vertical_slice.json` | +1 | 合理适配 | fixture 文件 | 同步 `reasoning_tokens: None`。 |
| 11 | `tests/harness/integration/test_batch09_streaming.py` | +5/−1 | 需关注（弱化但等价覆盖） | `test_batch09_streaming.py:93-121` | 第 111 行由 `"reasoning" not in str(safe_payload).casefold()` 改为 `"reasoning" not in event.safe_payload`（仅顶层键，原为全文扫描）。价值级泄漏仍被 `test_batch09_provider_payload.py:87`、`tests/harness/security/test_frontend_protocol_v1_security_vectors.py:93`、`test_batch10_privacy.py:96`、`test_context_compaction_privacy.py:131` 覆盖。P2-3。 |
| 12 | `tests/harness/integration/test_batch12_mcp_host_fixture.py` | +12 | 加强 | `test_batch12_mcp_host_fixture.py:68,74,247` | 真实 Host + 合成服务参数化集合新增 `media_get_relations`/`media_get_broadcasts`，纯新增。 |
| 13 | `tests/harness/integration/test_batch12_mcp_read.py` | +46 | **加强但夹具未同步（P1 红测）** | `test_batch12_mcp_read.py:97-143、202-218、484-609` | 新增 catalog 刷新、真实 streamable HTTP（127.0.0.1 环回）、cursor 转发、unknown_server/schema_drift/directory_drift 测试；但共享夹具 `_server()` 只注册 6 个工具（media_search/media_get_detail/library_list/progress_get/media_get_relations/media_get_broadcasts），而实现 `BUSINESS_READ_CAPABILITIES` 已 10 个 → 4 个用例红（P1-4）。安全断言方向正确。 |
| 14 | `tests/harness/integration/test_cache_prefix_serialization.py` | +4 | 合理适配 | `test_cache_prefix_serialization.py:280-281` | `_UsageOverlay` 增加 `provider_id` property，适配 protocol 新字段。 |
| 15 | `tests/harness/integration/test_core_v2_budget_restart.py` | 3/3 | 合理适配 | `test_core_v2_budget_restart.py:184,215,259` | checkpoint_version 2.5→2.6（`CHECKPOINT_VERSION` bump，`checkpoint.py:27`）。 |
| 16 | `tests/harness/integration/test_core_v2_continuation_restart.py` | 1/1 | 合理适配 | `test_core_v2_continuation_restart.py:130` | 同上。 |
| 17 | `tests/harness/integration/test_core_v2_observation_restart.py` | +3 | 合理适配 | `test_core_v2_observation_restart.py:88,104` | `_RecordingContextBuilder.build` 增加 `run_budget_notice` 形参并透传，适配 ADR-0023 受信预算状态（`build_metadata.run_budget`）。 |
| 18 | `tests/harness/integration/test_core_v2_stream_adapter.py` | +120/−2 | 加强（旧上限显式化） | `test_core_v2_stream_adapter.py:96-103、215-265、267-318、629-646` | 旧默认上限改为用例显式传参（1_048_576 / 4_096）；新增"接受超过旧 1 MiB / 4,096 frames"用例、`provider_stream_limit_exceeded` 诊断用例与单帧上限用例。P2-1：新默认 8 MiB / 65,536 的精确边界未断言；默认配置下的旧行为不再被隐式覆盖。 |
| 19 | `tests/harness/integration/test_core_v2_tool_budget_rejection.py` | +16/−1 | 加强 | `test_core_v2_tool_budget_rejection.py:135、182-190` | 显式预算/上下文后，断言第二轮请求含 `"Runtime budget status (trusted, authoritative"`、`remaining tool calls: 0` 与 `build_metadata["run_budget"]` 精确字典。 |
| 20 | `tests/harness/integration/test_model_injection.py` | +39 | 加强 | `test_model_injection.py:177` | 新增 DeepSeek target 使用 `max_tokens`（且不含 `max_completion_tokens`）请求体断言。 |
| 21 | `tests/backend/contracts/test_mcp_projection.py` | +58 | 加强 | `test_mcp_projection.py:114-166` | 新增 relations/broadcasts 截断（21→20、truncated/counts）；新增 `safe_error_code` 映射全表（reauth_required/conflict/upstream_unavailable/internal_error 等）。 |
| 22 | `tests/backend/integration/test_browser_agent_bangumi_tools.py` | +36/−4 | 合理适配 | `test_browser_agent_bangumi_tools.py:254、401-411` | `model_context_limit` 1_048_576→65_536（代码 `browser_agent.py:94-97` 的 fallback 与 ADR-0027 一致）；budget_limit 改为 unbounded→(None,None,None) schema 3.0、bounded→(12,20,24)；capability id 断言从 system_instruction 移到 composed_capability_ids。**ADR-0023:39"浏览器 Profile 断言更新为 (12,20,24)"已过时**（见 P1-2）。 |
| 23 | `tests/backend/integration/test_browser_agent_tools.py` | +7/−1 | 合理适配 | `test_browser_agent_tools.py:210-222` | tool_definitions 集合新增 SESSION_EXPAND / TOOL_RESULT_READ，len 6→8，与新增能力对应。 |
| 24 | `tests/backend/integration/test_http_agent_api.py` | +44 | 加强 | `test_http_agent_api.py:1246、1354-1369` | 新增 ask_user answered 后 transcript 断言：`entry_id == f"{run_id}:answer:{question_id}"`、role=user、run_id、内容含问题与选项；与 `ADR-0021` 工作区新增第 8 点一致。 |
| 25 | `tests/backend/integration/test_mcp_client_fixture.py` | +6 | 合理适配 | `test_mcp_client_fixture.py:56-59` | 工具集合新增 6 个读工具，纯期望同步。 |
| 26 | `tests/backend/integration/test_mcp_server.py` | +91/−1 | 加强 | `test_mcp_server.py:236-242、260+、290/335、483` | `owner_id` 加入禁止字段列表；新增 library_query/library_stats/library_history/media_batch_get 正例；relations/broadcasts 越权后 not_found；personal 工具集扩展。安全方向正确。 |
| 27 | `tests/backend/integration/test_memory_search_expand.py` | 2/1 | 无风险（格式） | 文件 diff | 仅换行/格式。 |
| 28 | `tests/backend/integration/test_stage04_provider_provenance.py` | +9/−6 | 合理适配 | `test_stage04_provider_provenance.py:353-361、394` | title/source 期望改为 `provider-b.archive`/`provider-a.archive`，与 ADR-0024 的 `<provider>.archive` source_id 命名一致。 |
| 29 | `tests/backend/security/test_bangumi_readonly.py` | +132/−4 | 合理适配（安全属性变化） | `test_bangumi_readonly.py:109-141、165+` | 测试改名 `verifies_account_once_per_run_and_reuses_identity`：先 `verify_credential(SECRET)=="42"`，随后每页请求携带 `verified_account_id="42"`，断言 `credential_checks==1`、调用序列 `/v0/me` 只出现一次；新增负例（`verified_account_id` 不匹配 → `unauthorized`）。代码路径 `account_sync.py:626-639`、`account_connector.py:161-179` 一致。P2-4：由"每页重验"降为"每 Run 验证 + 每页缓存比对"，中 Run 身份变更要等下个 Run 才能发现（有负例、属有意变更）。 |
| 30 | `tests/backend/support/fake_account_sync.py` | +31/−4 | 合理适配（fixture） | `fake_account_sync.py` | FakeConnector 增加 descriptor 字段、`credential_checks`、`fail_on_page_indexes`、entry(title/media_type)，支撑 #29/新采集测试。 |
| 31 | `tests/backend/unit/test_media_search.py` | +161/−4 | 加强 | `test_media_search.py:132-181、316-434` | 原"local pages 不推进未展示 provider 结果"测试改为显式 `policy="local_preferred"` 并新增 `skipped_sources`/`partial` 断言；新增 6 个策略测试（拒未知 policy、auto 查远端、offline_only 零远端、online_preferred 查全部、cursor 绑定 policy、offline_only refresh 不调 provider）。 |

**后端小结**：0 个 P0；#2、#11、#18、#22、#29 为需记录/需跟进项，其余为合理适配或加强。

### 3.2 前端 tracked 测试文件修改（5 文件）

| # | 文件 | 规模 | 判定 | 依据（file:line） | 说明 |
|---|---|---|---|---|---|
| 1 | `frontend/e2e/f1-ui.mock.spec.ts` | +36/−18 | 合理适配（断言增强） | `f1-ui.mock.spec.ts:424-442、498-534` | 失败 Run 由"顶部 alert banner 文案"改为"消息内 status 原因 + 重试按钮"，并断言 `toHaveCount(1)`、`alert toHaveCount(0)`、文本只出现一次；登录/初始化流程重写为当前弹窗交互。UI 重构导致的断言迁移，覆盖面变大。P2-6：e2e 不在 CI。 |
| 2 | `frontend/src/components/chat/MessageList.test.tsx` | +133/−4 | 加强 | `MessageList.test.tsx:189,264,340,345-473` | 活动标签"执行失败"→"执行未完成"；新增 4 种 safe_error_code 的渲染测试（每码只显示一次、容器 role=status、无 alert）+ budget_exhausted 说明测试。 |
| 3 | `frontend/src/components/chat/index.test.tsx` | +79/−42 | 合理重构（覆盖迁移） | `index.test.tsx:52-60、157-181、466-543` | 移除页级 banner 断言，改为断言 `active-run-view` 的 run/status/code 透传，并删除页级 budget-exhausted 用例；对应渲染断言由 #2 `MessageList.test.tsx` 承担。mock 从 SettingsCenter 改为 next/navigation，符合新导航。 |
| 4 | `frontend/src/components/header/User.test.tsx` | +5/−1 | 合理适配 | `User.test.tsx:66` 附近 | 删除已删除组件 `Modal/ApiKeyModal` 的 mock、新增 next/navigation mock。 |
| 5 | `frontend/src/features/Settings/settingsOverlay.test.ts` | 2/2 | 合理适配 | `settingsOverlay.test.ts:28-36`；`settingsOverlay.ts:4` | `settingsCategory=api` → `appearance`，与删除 ApiSettings 后的 `SettingsCategory` 类型一致。 |

### 3.3 被删除的测试文件

| 文件 | 规模 | 关联变更 | 判定 | 说明 |
|---|---|---|---|---|
| `frontend/src/features/Settings/ApiSettings.test.tsx` | −247 | 同目录 `ApiSettings.tsx`（−585）一并删除 | 合理但仍需交付说明 | 功能整体移除（新 `features/Models|Integrations` 未跟踪目录承接）。全 frontend/src 对 `ApiSettings` 无残留引用且 Lead typecheck PASS；但 API/Provider 设置 UI 的 247 行测试随功能消失，**无 ADR/计划文档说明该能力去哪了**（P2-9）。 |

### 3.4 新增未跟踪测试（覆盖新增能力，本次未独立运行）

- **harness**：`tests/harness/integration/test_tool_budget_wrap_up.py`（预算收尾专门回归，182–263 行，覆盖 ADR-0023 两种受控停止）、`test_unbounded_budget_run.py`（宿主默认 unbounded、超旧限额、崩溃恢复记账、finite 仍收口、effective 合并）、`test_core_v3_{compaction_runtime,compaction_recovery,long_run_context}.py`、`test_context_{budget_assessment,compaction_events,length_adapter}.py`、`test_core_v2_{run_budget_notice,tool_result_artifacts}.py`、`test_mcp_composition.py`、`test_unbounded_budget.py`、`security/test_context_compaction_privacy.py`、`security/test_core_v2_{session_expand,summary_persistence,tool_result_artifacts}.py`、`tests/harness/benchmark/`（13 个测试文件，115 用例，报告自述）。
- **backend**：39 个新测试条目（MCP 动态注册/oauth/remote/catalog/notifications/transport、provider/dataset/archive/library/media collection、internal identity、browser media tools、business evidence、预算投影等）。
- **frontend**：`e2e/console.mock.spec.ts`、`components/chat/ActivityTimeline.test.tsx`、`lib/activityTimeline.test.ts`。
- 判定：新增测试与新增源文件数量匹配（backend 新增 ~38 源文件 / 39 测试条目；harness 新增能力均有对应测试文件），未发现"新增实现无测试"的重大缺口；但其中 MCP/Personal 与 `benchmark` 的大量新增不被现有 CI 覆盖（P2-6）。

---

## 4. P0 / P1 / P2

### P0（阻塞级、必须修复）

**无。** 未发现通过删除关键断言、放宽安全期望或 skip/xfail 来掩盖回归的证据。

### P1（高优先级）

**P1-1｜`ruff format --check` 当前失败，两条 CI 门禁必红（已由 Lead 实测确认）**
- 证据：`backend/scripts/check.py:294-308`（格式检查作用于 HARNESS_PACKAGES + `tests/harness` + `scripts`）与 `backend/scripts/check_backend.py:1777`（`ruff format --check` 作用于 business `source_paths`）；`.github/workflows/harness-offline.yml:58` 执行 `scripts/check.py --batch Batch10`、`.github/workflows/business-offline.yml` 执行 `check_backend.py --work-package Batch11-B --require-postgres`。
- 实测：Lead 结果为 `ruff format --check` 合计 **≥57 个 .py 未格式化**：HARNESS 5（`src/harness_adapters/business/{remote_discovery,remote_executor,transport}.py`、`src/harness_core/contracts/execution.py`、`src/harness_host/mcp_composition.py`）+ `tests/harness` 3（`contracts/test_mcp_composition.py`、`contracts/test_unbounded_budget.py`、`integration/test_unbounded_budget_run.py`）+ `scripts` 2（`mcp_dynamic_fixture.py`、`mcp_oauth_fixture.py`）+ business src 9 + infrastructure 6 + `tests/backend` 32。
- 影响：两条 offline CI 一旦触发即失败；`ruff check`/mypy/前端 typecheck 均 PASS，说明不是语义错误而是提交前格式化遗漏。
- 建议：对上述文件运行 `uv run --locked python -m ruff format <paths>` 后复跑 `check.py`/`check_backend.py` 的 format 步骤；修完后同步更新两处报告中的过时数字。

**P1-2｜`RunBudget` v3 Unbounded（生产默认）+ Checkpoint 3.0 未进 Contract/ADR**
- 证据：`backend/src/harness_core/contracts/execution.py:563-603`（`max_*: int | None`、docstring "v3 起…Unbounded"、603 行 `"unbounded RunBudget counts require schema version 3"`）；`backend/src/otakuneko_backend/browser_agent.py:114-130`（`agent_budget_mode` 默认 unbounded，`RunBudget(None,None,None,schema_version="3.0")`，含 production）；`backend/src/harness_core/runtime/engine.py:8268-8274`（unbounded 预算写 checkpoint_version `"3.0"`）；`checkpoint.py:34`（接受 major {1,2,3}）。
- 文档反证：`CONTRACTS.md:169` 明确"Checkpoint 编码版本当前为 2.6（…2.1–2.5 依次兼容读取）"；`CONTRACTS.md:320` 契约版本 2.3 只引用 ADR-0023（预算收尾），未提 unbounded；对 `docs/adr/*.md`、`CONTRACTS.md`、`ARCHITECTURE.md` 全文检索 `unbounded|Unbounded|budget_mode|RunBudget 3|Checkpoint 3.0` **零命中**；`ADR-0023:39` 仍写"浏览器 Profile 断言更新为 (12,20,24)"，而当前默认已改为 unbounded（bounded 才 (12,20,24)，见 `test_browser_agent_bangumi_tools.py:401-411`）。
- 影响：这是跨 Runtime、SQLite/Postgres 持久化、recovery 与预算记账的语义变更（新 checkpoint 主版本 3.0 契约性写入），Contract/ADR 未更新会误导实现与恢复兼容判断，违反 AGENTS.md"重要语义变更先提出 Contract/ADR 修订方案"。
- 建议：新增 ADR（或扩展 ADR-0023）+ 更新 CONTRACTS §1.6/§7.11/§8.7，明确 schema 3.0、None 维度语义、生产默认 unbounded、checkpoint 3.0 兼容策略；同时修正 ADR-0023:39。
- 备注：实现本身有测试（`tests/harness/contracts/test_unbounded_budget.py`、`integration/test_unbounded_budget_run.py`、`backend/tests/backend/unit/test_agent_status_budget_projection.py`），故是文档/决策缺口而非代码缺口。

**P1-3｜前端 `DataSettings.test.tsx` 陈旧，vitest 红**
- 证据：`frontend/src/features/Settings/DataSettings.test.tsx:6-13` 断言 `getAllByRole("button")` 长度为 1、`getByRole("alert")` 唯一；而 `frontend/src/features/Settings/DataSettings.tsx` 现为 683 行、含 8 处 `<Alert>`（418、490、502、575、593、601、609、664）与 Bangumi 绑定/快照/Archive/合并等多组按钮。
- 实测：Lead vitest `1 failed / 34 passed 文件`，报错 `DataSettings.test.tsx:12`（多 alert）。
- 影响：功能源文件有未提交改动而对应测试未更新（测试仍在断言旧"无可用操作"形态）；这是本次改动引入的 red test，与"测试完整性"目标直接冲突。CI 因 `frontend-quality.yml:43-50` 不含 vitest 而不拦截（P2-6），但本地/后续开发会持续红。
- 建议：按新 UI 重写该测试（断言数据源列表/操作按钮/各 Alert 分支），或明确废弃并替换为新的 DataSettings 组件测试。

**P1-4｜`test_batch12_mcp_read.py` 共享夹具未同步实现新增的 4 个能力，4 个真实回归红（非环境）**
- 证据（实现侧）：`backend/src/harness_adapters/business/definitions.py:393-404` 的 `TOOL_NAME_BY_CAPABILITY` / `BUSINESS_READ_CAPABILITIES` 现有 **10 个**读能力：media_search、media_get_detail、media_get_relations、media_get_broadcasts、library_list、**library_query、library_stats、library_history、media_batch_get**、progress_get（后 4 个为本工作区新增，另 media_search 增加 policy 参数）。
- 证据（测试侧）：`backend/tests/harness/integration/test_batch12_mcp_read.py:97-143、148、182、202-218` 的共享夹具 `_server()` 只注册 6 个 tool（media_search/media_get_detail/library_list/progress_get/media_get_relations/media_get_broadcasts）——本次 diff 只补了 relations/broadcasts 两个新工具，未补 library_query/library_stats/library_history/media_batch_get 及其 wire schema。
- 失败机制：`backend/src/harness_adapters/business/client.py:73-90` 的 `_check_tool_directory()` **先做 name 集合校验（77-79 行）再做 schema 校验（80-90 行）**；夹具 6 tool ≠ 期望 10 → 抛 `MCPClientError("server_directory_changed")`，因此 :594 期望的 `server_schema_changed` 也被名字校验抢先失败。
- 实测（Lead）：`test_batch12_mcp_read.py:499`（catalog 刷新 SUCCEEDED）、`:521`（trusted identity SUCCEEDED）、`:563`（cursor 转发 SUCCEEDED）、`:594`（schema_drift 期望 `server_schema_changed`）4 个用例失败，属本次实现改动而测试夹具未同步的回归。
- 影响：`tests/harness` 的 4/16 失败由本 worktree 引入；P1-1 修复后该文件仍会红，`harness-offline` 的 pytest 步骤照样失败。
- 建议：在 `_server()` 补齐 4 个工具的注册与 wire schema（建议复用 `WIRE_INPUT_SCHEMAS_BY_CAPABILITY` 驱动注册），修复后该文件 4 用例应恢复绿。

### P2（记录并建议跟进）

| 编号 | 级别 | 位置 | 证据/影响 | 建议 |
|---|---|---|---|---|
| P2-1 | 覆盖精度 | `tests/harness/integration/test_core_v2_stream_adapter.py:215-318`；`backend/src/harness_adapters/model/chat_completions.py:79-80` | 新默认上限 8 MiB / 65,536 frames 已写入实现与 `CONTRACTS.md:379`；测试旧上限被显式写死、新用例证明"可超过旧上限"，但**精确 8 MiB / 65,536 边界没有断言**，默认配置下的旧行为不再被隐式覆盖。 | 增加默认配置下 8 MiB±1、65,536±1 的边界断言。 |
| P2-2 | 覆盖等价 | `tests/harness/acceptance/test_batch08_long_context.py:157-165` | `max_steps=2` 场景被替换为 `max_steps=1`；原参数组合下"预算先于下一次 memory read 耗尽"的直接回归消失，但等价路径由新增 `tests/harness/integration/test_tool_budget_wrap_up.py:182-263` 与 `test_core_v2_budget_restart.py` 覆盖。 | 若 `max_steps=2` 组合有独立含义，建议在 wrap-up 测试中补一个参数化行。 |
| P2-3 | 断言精度 | `test_batch09_streaming.py:111`、`test_batch01_contracts.py:510-511`、`test_batch09_reasoning_adapter.py:617-620` | 由"序列化后全文扫描 reasoning 子串"改为"精确键名/顶层键检查"。初衷是避免新增 `usage.reasoning_tokens` 误命中；价值级 canary 仍由 provider_payload/privacy/frontend security vectors/compaction privacy 覆盖。 | 保留一处"整事件序列化后不含 reasoning 值 canary"的兜底断言，防止未来新增字段泄漏。 |
| P2-4 | 安全属性变更 | `test_bangumi_readonly.py:109-141`；`account_sync.py:626-639`、`account_connector.py:123-179` | 由"每页 GET /v0/me 重验"改为"每 Run verify_credential 一次 + 每页与 `verified_account_id` 比对（含缓存身份）"。有负例且符合性能目标，但同一凭据在 Run 中身份被服务端改变时只有下个 Run 才发现。 | 在 ADR/迁移文档记录该 trade-off（若 ADR-0024 未覆盖），并确认 `_identity_cache` 生命周期与凭据轮换语义。 |
| P2-5 | 门禁覆盖 | `backend/scripts/check.py:39-44、294-308` 与 `check_backend.py:643-679` | 新增 `backend/benchmark/`（52 文件）不在 HARNESS_PACKAGES、也不在 business source_paths → ruff lint/format 与 mypy 均不覆盖；报告 :240 的"已通过"是手工命令，CI 不会重复。 | 将 `benchmark` 加入 Harness lint 范围，或为它建立独立门禁。 |
| P2-6 | CI 覆盖缺口 | `.github/workflows/{business-offline,harness-offline,frontend-quality}.yml`；`backend/scripts/check.py:310-326`；`check_backend.py:660-666` | ① business-offline 只跑 Batch11-B，MCP 动态注册/Batch12-server/Personal/migration gate 无 CI 调用；② harness-offline 的 pytest 只跑 `tests/harness`，新增的 backend MCP 测试仅能在 Batch11-B gate 下运行，而 MCP 模块被 `MCP_TEST_MODULES` 排除（非 Batch12-server）；③ frontend-quality 无 vitest/e2e；④ `quality-v1` suite 无 workflow 引用。 | 至少把 Batch12-server/MCP gate 与 frontend vitest 接入 CI；否则覆盖是"本地命令证据"。 |
| P2-7 | 报告数字过时 | `docs/reports/benchmark-implementation-report.md:248`、`docs/reports/context-compression-C5.md:77`、`docs/reports/unbounded-budget-and-journal-metering.md:51` | 报告称 format 仅 10 个文件、browser 仍 1_048_576；实际 ≥57 未格式化、`browser_agent.py:94-97` 已 65_536。另 unbounded 报告 :348 称 1064 passed/16 failed/4 skipped，Lead 实测 1247 passed/16 failed/4 skipped（同 16 失败集，数字差异应来自报告运行时刻与当前套件规模）。 | 报告需标注运行时间/commit/命令范围，刷新 format 与 context-limit 数字；或注明"数字为当时快照"。 |
| P2-8 | 本机环境脆弱性 | `tests/harness` 11 个环境失败；产品侧防护见 `backend/src/harness_adapters/model/model_injection.py:74-89`，但测试直接构造 `httpx.AsyncClient()` | 11 个失败源于 Windows `NO_PROXY` 含 `[::1]` 时 httpx 抛 `InvalidURL`（Lead 已证禁代理解析后通过），与代码回归无关；会污染本地门禁输出、掩盖真实回归（本次 4 个真实回归正是在 16 个失败中靠人工区分）。 | 测试/夹具显式 `trust_env=False` 或注入无代理 client；CI 与本地环境变量不一致处加注释。 |
| P2-9 | 仓库清理/交付说明 | 仓库根 `media-library-sync-audit.md`（539 行未跟踪）；`docs/reports/_audit/`（4 份 38–59 KB）、`catalog-provider-library-architecture-audit.md`（84 KB）；8 个 tracked 前端删除（含 `Personal/page.tsx` 等） | 大量大型未跟踪文档与游离 md 会污染后续 `git status`；前端删除功能未在任何 ADR/计划里说明去向（typecheck PASS 表明无残留引用）。 | 明确提交/移动/删除策略；为前端删除补一段变更说明。 |
| P2-10 | 兼容路径 | `backend/src/harness_core/runtime/engine.py:6265-6283` | 保留"整个 run 一个工具都执行不了 → FAILED/budget_exhausted"旧分支；`test_batch02_vertical_slice.py:516-531` 的 `max_tool_calls=0` 现走 6225-6246 预准入分支得到 SUCCEEDED。旧分支是否仍可达、是否与 ADR-0023 决策 3 一致未在测试中明确覆盖。 | 注明该分支的适用条件（非流式/无 proposal 路径）或补一条针对性测试。 |

---

## 5. 文档 / CI 不一致清单

| # | 声称（路径:行） | 本 review 核实（只读代码/测试/配置） | 结论 |
|---|---|---|---|
| 1 | `docs/reports/benchmark-implementation-report.md:248`："pytest 1247 passed / 16 failed；ruff format 10 files 未格式化" | pytest 数字与 Lead 实测 `1247 passed / 16 failed / 4 skipped` 一致；format 数字**不一致**（当前 ≥57，且含其自称受影响的同类文件之外的大量 business/test 文件） | 数字过时且低估（P1-1/P2-7） |
| 2 | `docs/reports/benchmark-implementation-report.md:239-244`：benchmark 测试 115 passed；scenarios-v2 10/10；CI 组合 31 cases | 测试文件存在（`tests/harness/benchmark/` 13 文件）；CI job 配置与报告 :230 一致（`.github/workflows/harness-offline.yml:90-113`）；本次未运行，无法独立复现 | 静态可核实，动态 NOT RUN |
| 3 | `docs/reports/context-compression-C5.md:77`："我们改动的 15 个文件已格式化；剩余 10 个未格式化文件均为用户既有 WIP" | 当前工作区 ≥57 未格式化，其中 `tests/harness/integration/test_unbounded_budget_run.py` 等正是本工作区新增未跟踪文件，不是"用户既有 WIP" | 声称失准（P2-7） |
| 4 | `docs/reports/unbounded-budget-and-journal-metering.md:51`："browser ContextBuilder still uses model_context_limit=1_048_576" | `browser_agent.py:94-97` 已改为 `_FALLBACK_MODEL_CONTEXT_TOKENS = 65_536`，测试 `test_browser_agent_bangumi_tools.py:254` 断言 65_536 | 过时（P2-7）；也与 C1–C5"硬编码窗口已接线"结论矛盾 |
| 5 | `docs/reports/unbounded-budget-and-journal-metering.md:348`：full harness 1064 passed/16 failed/4 skipped | Lead 实测 1247 passed/16 failed/4 skipped | 同一失败集，通过数差异未说明（运行时间/套件范围）；报告应补时间戳 |
| 6 | `docs/adr/ADR-0023-budget-wrap-up-reservation-and-termination.md:25,39`：浏览器 Profile `RunBudget(12,20,24)`、"断言更新为 (12,20,24)" | `browser_agent.py:114-130` 默认 unbounded → `RunBudget(None,None,None, schema_version="3.0")`；bounded 才 (12,20,24)（`test_browser_agent_bangumi_tools.py:401-411`） | ADR 未覆盖 unbounded 默认（P1-2） |
| 7 | `CONTRACTS.md:169`："Checkpoint 编码版本当前为 2.6（…2.1–2.5 依次兼容读取）" | `engine.py:8268-8274` 对 RunBudget schema 3.x 写 checkpoint_version `"3.0"`；`checkpoint.py:34` 接受 major {1,2,3} | 契约与实现不一致（P1-2） |
| 8 | `CONTRACTS.md:410-422`（§7.11 预算收尾/阻断终止）与实现 | `engine.py:6225-6246`（预准入 REJECTED）、`4842-4868`（通知/入口拒绝）与 `test_tool_budget_wrap_up.py:182-263` 断言一致 | **一致（本次少数可完全对齐的语义）** |
| 9 | `CONTRACTS.md:379`（1 MiB frame / 8 MiB 累计 / 65,536 frames / 64 提案）与实现 | `chat_completions.py:79-80,130-131,294,377` 默认值一致；测试覆盖接受旧上限之上、单帧上限、诊断字段 | 一致；边界精度问题见 P2-1 |
| 10 | `.github/workflows/frontend-quality.yml:43-50`（仅 lint/typecheck/build）vs C1–C5 报告"前端 24 vitest passed" | workflow 无 vitest/e2e 步骤；本次 Lead 实测 vitest 1 文件失败（`DataSettings.test.tsx:12`） | 报告以 vitest 为证据但 CI 不跑；前端测试门禁缺口（P2-6） |
| 11 | `docs/reports/media-data-architecture-implementation.md:83`：真实 PostgreSQL 15 Docker 上 602 passed/7 skipped | 本环境 tests/backend 24 skipped（Postgres DSN 缺失，Lead 实测 994 passed），PG 迁移 0012/0013 未执行；该声称依赖作者本机环境，本次无法复现 | 声称合理但需环境标注；本次 NOT RUN |
| 12 | 新增 MCP/Personal 能力报告与测试 | 新增测试与实现文件存在且数量匹配；`business-offline.yml` 无 Batch12-server/MCP gate、`MCP_TEST_MODULES` 默认排除 | 覆盖声明与 CI 实际不一致（P2-6） |

---

## 6. 未覆盖区域 / NOT RUN

1. **全量测试未由本 review 重跑**（遵守"不重复 Lead 门禁"约束）。引用结果：`tests/harness` 16 failed / 1247 passed / 4 skipped —— 4 个为本 worktree 真实回归（`test_batch12_mcp_read.py:499/521/563/594`，见 P1-4），11 个为本机 Windows `NO_PROXY [::1]` 的 httpx.InvalidURL 环境失败，1 个为诊断命令漏 `--basetemp` 导致的 PermissionError（可忽略，正式门禁必须 `--basetemp`）；`tests/backend` 994 passed / 24 skipped（Postgres DSN 缺失，PASS）。
2. **PostgreSQL 迁移与 migration gate 未执行**：`backend/migrations/postgresql/0012_sources_events_jobs.sql`、`0013_mcp_dynamic_registration.sql`、sqlite 0013/0014 只做静态核对，未在真实 PG/SQLite 上迁移验证。
3. **真实 Provider / 付费长程评测 / 真实浏览器 SSE 重连 NOT RUN**（ADR-0028/C1–C5 报告亦自述 NOT RUN）；benchmark live 模式（需 `--allow-live` + 预算）未运行；τ² 外部适配仅静态确认"未安装则 SKIPPED"。
4. **benchmark/evals 动态结果未复现**：报告中的 10/10、31 cases、115 passed、budget-exhausted 场景均依赖运行；本 review 只核实其可重复性设计（seed 默认 0、network_policy=blocked、逐 Case 隔离临时目录、live 显式 opt-in）。
5. **前端 e2e（Playwright）未运行且不在 CI**；单位 vitest 仅引用 Lead 结果（1 文件失败）。
6. **文档声称仅抽样核对**：15 份新增报告核对 `benchmark-implementation-report`、`context-compression-C1-C5-final`、`unbounded-budget-and-journal-metering`、`media-data-architecture-implementation` 及 ADR-0023..0028；`Media-MCP-Unification.md`、`catalog-provider-library-architecture-audit.md`、`context-compression-architecture-audit.md`、`docs/reports/_audit/*` 仅做存在性/关联测试文件核对，未逐条对照代码。
7. **8 个被删前端文件**只做全仓引用 grep（无残留）与 Lead typecheck PASS 佐证，未做浏览器运行时行为验证；`frontend/src/app/Personal/page.tsx` 等删除后的路由可达性未测。
8. **Windows 特有环境失败**（`NO_PROXY [::1]`）无法在本地以 CI 同等条件复现，故不能据此判断 CI 会绿。

---

## 7. 报告自检记录（9 条 file:line 用 `read` 复核）

| 引用 | 复核结果 |
|---|---|
| `backend/tests/harness/acceptance/test_batch02_vertical_slice.py:516-531` | 确认：`max_tool_calls=0`、`RunStatus.SUCCEEDED`、`len(model.requests)==2`、1 条 TOOL_FAILED 且 REJECTED/budget_exhausted/budget。 |
| `backend/src/harness_core/state/checkpoint.py:25-36` | 确认：`CHECKPOINT_VERSION="2.6"`；`_require_checkpoint_version` 接受 major {1,2,3}，否则 `unsupported checkpoint version`。 |
| `backend/tests/backend/integration/test_http_agent_api.py:1354-1369` | 确认：transcript 过滤 `entry_id == f"{run_id}:answer:{question_id}"`，断言 role=user、run_id、问题与选项文本。 |
| `frontend/src/features/Settings/DataSettings.test.tsx:1-13` | 确认：第 11 行断言 button 长度 1、第 12 行 `getByRole("alert")` 唯一票；与 `DataSettings.tsx` 多处 Alert 冲突。 |
| `backend/scripts/check.py:294-308` | 确认：`ruff format --check` 针对 HARNESS_PACKAGES + `tests/harness` + `scripts`，为门禁步骤之一。 |
| `backend/src/harness_core/runtime/engine.py:8268-8274` | 确认：budget_snapshot schema 3.x 时 `checkpoint_version="3.0"`，1.x 时 "1.0"，否则 `CHECKPOINT_VERSION`(2.6)。 |
| `backend/tests/harness/integration/test_batch12_mcp_read.py:97-143,208-218` | 确认：`_server()` 注册 media_search(122)/media_get_detail(148)/library_list(182)/progress_get(202)/media_get_relations(208)/media_get_broadcasts(214)，共 6 个。 |
| `backend/src/harness_adapters/business/client.py:73-90` | 确认：先 name 集合校验（77-79）再 schema 校验（80-90）；名字不一致时不会到达 `server_schema_changed`。 |
| `backend/src/harness_adapters/business/definitions.py:393-404` | 确认：`TOOL_NAME_BY_CAPABILITY` 10 项，含 library_query/library_stats/library_history/media_batch_get。 |

---

## 8. 附：关键验证命令（本次只读）

```powershell
git status --porcelain
git diff -- backend/tests
git diff --numstat -- backend/tests
git diff -- frontend/src/features/Settings/settingsOverlay.test.ts
git diff -U0 -- frontend/e2e/f1-ui.mock.spec.ts frontend/src/components/chat/MessageList.test.tsx frontend/src/components/chat/index.test.tsx frontend/src/components/header/User.test.tsx
git show HEAD:<deleted-path>
# 证据读取（read/grep 工具）
backend/scripts/check.py; backend/scripts/check_backend.py
.github/workflows/{harness-offline,business-offline,frontend-quality}.yml
CONTRACTS.md / ARCHITECTURE.md / docs/adr/ADR-0023..0028 / docs/reports/*
```

> 说明：本报告未运行任何测试、构建或格式化命令；所有"实测"数字均转引 Lead 2026-11-23 批量门禁结果，其余为静态阅读证据。
