# 结构化消息 Composer 第一批（P0–P3）实施与验证报告

- 日期：2026-11-29（Asia/Shanghai）
- 工作区：`.`
- 分支/基线：`refactor/unified-tool-registration`，HEAD `bcade8b`；工作区含大量在途未提交改动（本批在其上叠加，未提交任何 commit）
- 执行范围：`docs/superpowers/plans/2026-11-29-structured-message-composer.md` 第一批 **P0–P3**。未进入第二批（P4–P8），未做破坏性清理。

## 一、结论摘要

| 阶段 | 状态 | 说明 |
|---|---|---|
| P0 审计/契约冻结/ADR | **PASS** | 审计报告、契约 v1、ADR-0031 落盘；审计结论驱动实现（Journal 18 不变、Transcript 12→13、request_json 保留语义） |
| P1 Contracts / HTTP / SDK | **PASS** | `message_input.py` 冻结核验；HTTP 接受 `{text,references}`；前端 client 支持结构化输入；契约测试 28 个 |
| P2 准入/Transcript/重试/恢复 | **PASS** | Transcript schema 13 + `references_json`/`display_json`；retry 比较完整规范输入；恢复重解析重授权 |
| P3 解析/投影/压缩 | **PASS** | `reference_resolution.py` + `CatalogMediaReferenceResolver`；ContextBuilder 引用块；生命周期/快照测试通过 |
| 总体 | **PASS（工作区，未提交）** | 新增/修改 25 个源文件与测试、5 份报告/契约/ADR 文档；无回归（见 §三） |

## 二、变更清单

### 新增

- `backend/src/harness_core/contracts/message_input.py`：引用判别类型、上限/规范化、严格 `from_dict`、`InputReferenceProjection`、`REFERENCE_ONLY_INPUT_TEXT`。
- `backend/tests/harness/fixtures/contracts/structured_message_input_v1.json`：契约 fixture（含旧纯文本指纹、结构化 media/quote 示例、冲突变体）。
- `backend/tests/harness/contracts/test_structured_message_input.py`：28 个契约测试。
- `backend/src/harness_application/sessions/reference_resolution.py`：应用层引用解析/授权（`SessionReferenceResolver`、`MessageReferenceRejected`、projection 生成）。
- `backend/src/otakuneko_backend/message_references.py`：`CatalogMediaReferenceResolver`（catalog `catalog.read` 授权、local/external 目标）。
- `backend/tests/harness/integration/test_transcript_reference_persistence.py`：Transcript references/display 往返、v12→v13 迁移、版本敏感。
- `backend/tests/backend/integration/test_structured_message_lifecycle.py`：5 个端到端离线测试（首轮投影、历史摘要、quote 版本/伪造选区、撤销、catalog ACL）。
- `docs/reports/structured-message-input-audit.md`、`docs/reports/structured-message-{test-baseline,p1-verification,frontend-audit,backend-audit}-notes.md`、`docs/contracts/structured-message-input-v1.md`、`docs/adr/ADR-0031-structured-message-references.md`。

### 修改

- `backend/src/harness_core/contracts/execution.py`：`UserInput.references`（空引用序列化省略，旧字节/指纹不变）。
- `backend/src/harness_core/contracts/__init__.py`：导出新契约类型。
- `backend/src/harness_core/context/builder.py`：`input_references` 参数与 current 之后确定性 untrusted 引用块（预算/压缩内含）。
- `backend/src/harness_core/runtime/engine.py`：`run/resume` 透传 `input_references`；仅引用消息占位正文；引用校验。
- `backend/src/harness_core/runtime/commands.py`：`RuntimeCommandService.create` 透传。
- `backend/src/harness_application/sessions/service.py`：准入解析、写 entry references/display、失败 `reference_rejected:*`、恢复重解析、retry 全量比较。
- `backend/src/harness_application/sessions/transcript.py`：`TranscriptReferenceDisplay`、`Entry.references/display`、`history_content` 确定性摘要、source_version/content_digest 纳入引用规范 JSON。
- `backend/src/harness_application/sessions/sqlite_transcript.py`：schema 12→13、`references_json`/`display_json`、读写/迁移/幂等比较。
- `backend/src/otakuneko_backend/agent_http_api.py`：accept_run 接受 `{text,references}`；transcript 行返回 `source_version`/`references`/`display`；`MessageReferenceRejected` 安全映射。
- `backend/src/otakuneko_backend/browser_agent.py`、`http_api.py`：`SessionReferenceResolver` 与 `CatalogMediaReferenceResolver` 接线。
- `frontend/src/services/agent/client.ts`/`client.test.ts`：结构化引用类型与 `acceptRun(references)`；新增 struct 发送测试。
- `backend/tests/backend/integration/test_http_agent_api.py`：新增 7 个结构化 HTTP 用例（accept/幂等冲突/非法结构/不可用附件/transcript 投影/拒绝映射）。
- `backend/tests/harness/contracts/test_batch08_snapshot.py`：新增 4 个 Context 引用块测试。
- `backend/tests/backend/integration/test_memory_search_expand.py`：schema 版本断言改为引用 `_SCHEMA_VERSION`。
- `backend/tests/harness/integration/test_core_v2_observation_restart.py`：测试替身 `_RecordingContextBuilder` 适配 `input_references`。

## 三、验证结果（实际命令 / 退出码）

所有 Python 命令在 `backend/` 内执行；先 `uv sync --locked`。注意：本机沙盒禁止 uv 写 `<USER_HOME>/AppData/Local/uv/cache`，实际运行统一加进程级 `$env:UV_NO_CACHE='1'`（不改变依赖、不重建 venv）。

| # | 命令 | 退出码 | 结果 |
|---|---|---|---|
| 1 | `uv sync --locked`（沙盒原样） | 2 | FAIL（uv 缓存写入被拒；环境问题） |
| 1b | `$env:UV_NO_CACHE='1'; uv sync --locked` | 0 | PASS（55 resolved / 52 checked，未重建 venv） |
| 2 | `uv run --locked python -c "import sys; print(sys.executable)"` | 0 | PASS（`backend\.venv\Scripts\python.exe`） |
| 3 | `uv run --locked python -m pytest tests/harness/contracts tests/harness/integration/test_chat_retry_attempts.py tests/harness/integration/test_batch202_session_admission.py tests/harness/integration/test_transcript_reference_persistence.py tests/harness/security/test_core_v2_session_expand.py tests/harness/acceptance/test_core_v3_compaction_recovery.py tests/backend/integration/test_structured_message_lifecycle.py tests/backend/integration/test_http_agent_api.py -q` | 0 | **684 passed, 2 skipped**（74.69s） |
| 4 | `uv run --locked python -m mypy src` | 1 | 23 errors / 9 files，全部为工作区既有未提交改动（infrastructure/services/business_jobs 等）；本批文件 0 error |
| 5 | `uv run --locked python -m ruff check <本批 20 文件>` | 0 | PASS（All checks passed） |
| 6 | `uv run --locked python -m ruff format --check <本批 20 文件>` | 0 | PASS（20 files already formatted；首次检查发现 13 文件需格式化，已按 ruff 格式化仅产生本批新增行差异） |
| 7 | `uv run --locked python scripts/check.py --batch G2-H`（修复测试替身后复跑） | 1 | **FAIL**（11 failed / 1577 passed / 4 skipped，147.16s）；11 个失败全为本机代理环境导致（见 §四） |
| 8 | `pnpm --dir frontend typecheck` | 0 | PASS |
| 9 | `pnpm --dir frontend exec vitest run --pool=threads src/services/agent/client.test.ts src/components/chat/ChatInput.test.tsx src/components/chat/index.test.tsx src/components/chat/MessageList.test.tsx`（`NODE_OPTIONS=--require <realpath shim>`） | 0 | **PASS：4 files / 95 tests**（client 12、ChatInput 11、index 54、MessageList 18） |
| 10 | 同 #9 原命令（无 shim/threads） | 1 | NOT RUN（沙盒 `spawn EPERM` 于 vite `optimizeSafeRealPathSync`；既有环境问题，非代码失败） |
| 11 | `pnpm --dir frontend lint`（全仓） | 1 | FAIL 1 error + 6 warnings：唯一 error 在未跟踪的在途文件 `frontend/src/features/MediaAssist/index.tsx:280`（非本批）；本批改动文件 eslint 0 问题 |
| 12 | `pnpm --dir frontend exec eslint src/services/agent/client.ts src/services/agent/client.test.ts` | 0 | PASS |

### 基线对照

- P0 基线（`structured-message-test-baseline-notes.md`）：backend 三文件 53 passed；前端 4 文件 94 tests（workaround）。P1 后：前端 95 tests（+1 结构化）；HTTP structured 5 passed。
- 已知 flaky：`test_authenticated_agent_run_reads_personal_memory_from_another_session`（`assert len(model.requests)==3` vs 2，2s 时序 deadline；单跑通过；本批未触碰该模块）。
- 本批新增测试：契约 28、HTTP 7、Transcript 持久化 4、生命周期 5、Context 快照 4。

## 四、G2-H 门禁分解（FAIL，非本批回归为主）

`uv run --locked python scripts/check.py --batch G2-H` 输出 `overall: FAIL`：

| 检查 | 结果 | 归因 |
|---|---|---|
| required files | PASS | — |
| ruff check（全仓） | FAIL，58 errors | 全部位于与本批无关的在途文件（`benchmarks/concurrency/*.py`、`src/harness_adapters/state/schema.py`、`tests/backend/integration/test_agent_assist_tasks.py` 等）；本批 20 文件 scoped PASS |
| ruff format --check（全仓） | FAIL（ruff 进程 panic：`Expected a ruff source file`） | 工具在脏工作区/特殊目录下崩溃；本批文件 scoped PASS |
| mypy（`src`） | FAIL，23 errors / 9 files | 全部为既有未提交改动的类型错误；本批修复 12 个（`message_input.py` 11 + `execution.py:319`），本批文件 0 error |
| pytest | FAIL，11 failed / 1577 passed / 4 skipped | 修复前 13 failed：2 个由本批 `ContextBuilder.build(input_references=...)` 引起（`_RecordingContextBuilder` 测试替身未同步）→ **已修复，复跑 3 passed，最终门禁中不再失败**；剩余 11 个为环境问题：本机 `NO_PROXY` 含 `[::1]`，httpx 0.28 解析失败——`backend/.venv` 内 `python -c "import httpx; httpx.AsyncClient()"` 单独即抛 `httpx.InvalidURL: Invalid port: ':1]'`，与仓库代码无关 |

## 五、权限 / 隐私 / 信任结论

- Core 只校验结构/上限/分支互斥；引用目标不授予权限（`message_input.py` docstring 与实现）。
- 应用层解析逐条重新授权：media 经 `catalog.read` ACL（local 走 `get_media`、external 走 `resolve_external_ref` 后 `get_media`；`ServiceError` 一律映射为 `reference_unavailable`，不泄露资源存在性）；quote 经 `get_owned_entry`（owner/tenant 校验，跨用户与不存在同码）、`source_version` 核对、Unicode 码点切片比对。
- 模型投影：user 角色 `UNTRUSTED_DATA` 块，source ref `input:{client_request_id}:reference:{id}`；历史投影仅确定性摘要（`[referenced …]` + `user comment:`），不重放解析源文本；占位正文不写入 Transcript。
- 错误只输出安全码（`reference_invalid`/`reference_unavailable`/`reference_stale`/`reference_selection_invalid`），不含资源详情；默认事件/日志未新增引用原文输出。
- 保留风险（记录，不缓解）：`run_admissions.request_json` 永久保留正文/引用/alias 评论；删除 Session 不级联删除 Journal 请求（沿用既有语义）。

## 六、兼容性与旧数据

- 旧纯文本客户端：`UserInput.to_dict()` 空引用不输出键 → `RunRequest` 字节与准入指纹不变（fixture `legacy_plain_run_request` 冻结 digest；HTTP 空数组/缺省等价，同 key 重放返回原 Run）。
- 旧 Transcript 行：schema 12→13 迁移后 `references_json`/`display_json` 为 NULL → 读回 `()`；`source_version`/`content_digest` 与旧版逐字节相同（测试覆盖）。
- Journal 18 不变；恢复仍从 `run_admissions.request_json` 重建完整结构化输入。
- 移动端/前端：client 纯文本调用不变（`references` 省略时 body 仍只有 `{text}`）。

## 七、已知问题与风险

1. **历史阅读期重新授权/遮蔽未实现（P5 范围）**：已持久化 `display` 在发送后不回溯；目标删除/撤销后 UI 仍显示发送时快照。发送期解析失败会拒绝整条消息，避免不可用快照落库。
2. **`image`/`file` 不可用**：HTTP 返回 `400 reference_type_unavailable`（P6/P7 托管附件与多模态能力尚不存在）。
3. **前端仍为纯文本入口**：`ChatInput`/`ChatPage` 未接结构化引用，`参考媒体：…` 文本拼接仍在；属 P4/P5。
4. **G2-H 全仓门禁未绿**：ruff/format/mypy/pytest 的失败均为在途未提交改动或本机代理环境导致；本批 scoped 检查全部通过，但门禁整体不能计 PASS。
5. **计划与代码差异已记录**（详见 P0 审计报告）：`resolved_turn_id` 是 property、`sessions/run_admission.py` 是容量控制、无独立 regeneration 端点、压缩无 C1–C5 标签、无 `repair_transcripts`、计划行号需重新 grep。
6. 测试替身污染风险：仅发现 `_RecordingContextBuilder` 一处自定义 `build()` 覆写，已同步；其他测试使用 `**kwargs` 包装，无需改动。

## 八、下一批次建议

- 第二批 P4–P5：前端 Composer 草稿 `{text,references}`、引用卡片/逐条评论 UI、历史展示、选区引用、统一媒体讨论入口；同时补齐阅读期重新授权与 `available=false` 遮蔽。
- 若需先让 G2-H 全绿：需待当前在途 Harness Lifecycle / Assist / Personal 改动完成，或在干净基线上重跑；本批不清理他人未提交内容。
- 提交建议：经评审后按文件分组提交（契约+HTTP+前端 SDK；Transcript；解析/投影；文档）。
