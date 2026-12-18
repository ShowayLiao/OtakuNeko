# 工作区代码分批 Review — 汇总报告（2026-11-30）

> 范围：本重建 worktree 的**未提交工作区**（tracked delta + untracked 新文件），只读审查，未修改任何源码、未提交 commit。
> 分支：`refactor/unified-tool-registration`，HEAD `bcade8b`。
> 各批详细证据见同目录 `B01.md` … `B11.md`；机器可读汇总与门禁原始日志见 `.artifacts/review-2026-11-30/`。

## 1. 范围与方法

- **审查对象**：237 个 tracked 变更文件（229 M / 8 D，+28,757 / -6,729）+ 约 319 个 untracked 文件（其中 132 个 docs、约 187 个代码/测试），共 556 条清单条目。排除约 80 个二进制/QA 截图资产（见 `NON-SOURCE.md`）。
- **基线假设**：未改动的既有代码不逐行重审，只在 diff 边界与调用点抽查；其完成度以 `docs/reports/` 为准，不在本次重复验收。最终结论只对「本次未提交 delta + untracked 新代码」负责。
- **分批**：按后端包边界 + 前端 feature 边界切为 11 批（B01–B11），由 5 名独立 reviewer + Lead 并行审查；Lead 自审 B02（Core runtime）。
- **审查口径**（AGENTS.md）：目标/验收、真实逻辑错误、契约/架构依赖破坏、可触发的安全与数据一致性风险、明显不必要复杂度；区分阻塞（P0/P1）与非阻塞（P2/P3）；证据给 `file:line` 并读上下文；区分 NEW 与 PRE-EXISTING。
- **总覆盖**：484 个文件被审（219 全文 / 265 略读；略读以测试、大文件 diff 为主），117 条非阻塞问题，8 条阻塞（全部 P1，无 P0）。

## 2. 验证门禁（Lead 实测）

环境：uv 0.10.10；`backend/.venv` Python 3.13.5；node v24.12.0；pnpm 11.0.9。`uv sync --locked` 在受限沙盒内因 uv 缓存 ACL 失败（os error 5），按仓库 AGENTS.md 提权重跑成功（exit 0）。

| 门禁 | 结果 | 说明 |
|---|---|---|
| backend ruff `ruff check src tests` | **FAIL**（8 errors） | 7 个在 B05 新增测试 `backend/tests/backend/integration/test_agent_assist_tasks.py`（E501 ×5、I001、F841），1 个在 B04 修改的 `backend/src/harness_adapters/state/schema.py:278`（E501）。均为 NEW，非既有 |
| backend mypy `mypy src` | **FAIL**（23 errors / 9 files） | 例：`business_job_repository.py:210`、`repository_sets.py:37`、`archive_index.py:700/832/879`、`archive_datasets.py:1339/1352`、`interest_foundation.py:121`、`harness_host/tool_composition.py:119`。上游报告称“既有失败”，但多个位于新/改文件，需按文件 triage |
| backend pytest 全量 | **FAIL**（9 failed / 1756 passed / 21 skipped / 1150 errors，236s） | 1150 errors 根因是**环境**：`PermissionError [WinError 5]` 读 `backend/pytest-of-<USER>`（`_pytest/pathlib.py:219`），非代码。9 failed 中 8 个在**未修改**的 `tests/harness/acceptance/test_model_faults_p1.py`（Windows 本地 server fixture URL `:1]` 解析问题）；1 个是真实代码失败 → B07-2 |
| backend pytest 定向 | **PASS** | `tests/harness/lifecycle tests/harness/security` → 266 passed（fresh `--basetemp`）；architecture + p6/p7 定向 → 1 failed / 18 passed（唯一失败即 B07-2） |
| frontend typecheck `tsc --noEmit` | **PASS** | exit 0 |
| frontend vitest `vitest run` | **PASS** | 63 files / 651 tests passed，50.28s |
| frontend eslint | **FAIL**（7 problems：1 error + 6 warnings） | error：`frontend/src/features/MediaAssist/index.tsx:280` react-hooks/refs「Cannot update ref during render」（`mediaIdRef.current = media.mediaId`）→ NEW |

结论：**门禁未全绿**；后端阻塞集中在 ruff/mypy 与 1 个架构测试；pytest 全量数字中的绝大部分噪声来自本机 ACL 与未修改的 Windows fixture，不应直接当作代码回归。

## 3. 批次总览

| 批 | 范围 | 结论 | 审阅/全文/略读 | 阻塞 | 非阻塞 |
|---|---|---|---|---|---|
| B01 | core contracts / lifecycle / ports + 契约测试 | PASS_WITH_NOTES | 56 / 28 / 28 | 0 | 15 |
| B02 | core runtime/loop/context/policy/state/tools/events + P4–P9 测试 | PASS_WITH_NOTES | 44 / 13 / 31 | 0 | 9 |
| B03 | harness_application + harness_host | **FAIL** | 20 / 5 / 15 | **2** | 10 |
| B04 | harness_adapters | **FAIL** | 21 / 5 / 16 | **1** | 8 |
| B05 | otakuneko_backend HTTP/assist/attachments/structured/MCP | **FAIL** | 51 / 16 / 35 | **1** | 8 |
| B06 | otakuneko_personal + personal_infrastructure | **FAIL** | 33 / 7 / 26 | **1** | 8 |
| B07 | otakuneko_services + infrastructure + migrations | **FAIL** | 44 / 33 / 11 | **2** | 9 |
| B08 | frontend chat / agent / structured message / e2e | PASS_WITH_NOTES | 59 / 18 / 41 | 0 | 13 |
| B09 | frontend media / library / plan | PASS_WITH_NOTES | 56 / 43 / 13 | 0 | 17 |
| B10 | frontend personalization / settings / shell | **FAIL** | 21 / 19 / 2 | **1** | 9 |
| B11 | root scripts / CI / docs 契约一致性 | PASS_WITH_NOTES | 79 / 32 / 47 | 0 | 11 |
| **合计** | | **6 FAIL / 5 PASS_WITH_NOTES** | **484 / 219 / 265** | **8** | **117** |

## 4. 阻塞问题（8 × P1，0 × P0）

| ID | 类别 | 位置 | 问题与影响 |
|---|---|---|---|
| B03-1 | correctness | `backend/src/harness_application/sessions/service.py:603-613`（相关 `:643`、`:826-846`） | 崩溃重放（`recorded_attempt` 非空）时跳过 `_resolve_input_references`/附件投影，`input_references=()` → 重放的 Run 静默丢失引用正文（resume 路径 `:831` 无此条件，行为不一致） |
| B03-2 | contract | `backend/src/harness_application/assist.py:670`（`ModelRequest.deadline`）+ `backend/src/otakuneko_backend/agent_assist_api.py` + `backend/src/harness_adapters/model/chat_completions.py` | §8.9 的 assist 30/45/60s 时限只写入请求对象：全 `src` 无任何 `ModelRequest.deadline` 消费者，HTTP 层无 `wait_for`，provider 只有固定 60s timeout → 用途级 deadline 全链路不生效（跨 B03/B04/B05） |
| B04-1 | correctness | `backend/src/harness_adapters/personal_memory.py:611-633`（profile 判断 `:615`） | `background_consent` 只接受 `profile == "personal.analysis"`；被 Policy（`personal_memory_tools.py:65-76`）、Authority（`personal_memory.py:199-259`）与 profile 指令（`browser_agent.py:889-898`）放行的 `personal.dreaming` 提案被适配器一律 `permission_denied` → dreaming 记忆整合通道静默失效 |
| B05-1 | correctness | `backend/src/otakuneko_backend/http_api.py:3837`（`AssistStore(assist_path)`，早于 `:3857` 的 `build_browser_agent`） | `assist_store.py:96` 的 sqlite3.connect 不创建父目录；目录创建只靠 `browser_agent.py:644` 的 mkdir（更晚）或凭据密钥文件副作用。配置 `OTAKUNEKO_MCP_CREDENTIAL_KEY` 且数据目录不存在时，API lifespan 启动崩溃（探针复现 `sqlite3.OperationalError: unable to open database file`） |
| B06-1 | correctness | `backend/src/otakuneko_personal_infrastructure/task_repository.py:373`（调用点 `http_api.py:4349`） | `list_enabled_subjects` 用 `incremental_enabled=1` 与 PostgreSQL **BOOLEAN** 列比较（PG 迁移 `0010_personal_learning_tasks.sql:8`；SQLite `0011` 为 INTEGER，dialect 只替换占位符）→ PG 上 `operator does not exist`，异常被 `logger.exception` 吞掉；PG 测试默认 skip（`conftest.py:115-126`）→ 增量/dreaming 后台 personal learning 在 PG 部署整体不可用 |
| B07-1 | **security** | `backend/src/otakuneko_infrastructure/attachment_parsers.py:96`（`_inflate`） | 先无界 `zlib.decompress(stripped)`，8MiB `MAX_DECOMPRESSED_BYTES` 只在 fallback 路径生效；PDF（≤20MiB 上传上限 + `%PDF-` magic，`config.py:25`）经 `message_references.py:267` 进入解析 → 认证用户可上传压缩炸弹打爆 worker 内存（DoS） |
| B07-2 | architecture | `backend/src/otakuneko_services/attachments.py:51` | 新文件导入 `otakuneko_infrastructure.attachment_repository`，违反 `tests/backend/architecture/test_dependencies.py:8-30` 的依赖边界；Lead 实测 `1 failed / 18 passed`，确定性失败（该测试 `:29` 的注释也与断言矛盾） |
| B10-1 | correctness | `frontend/src/features/Personal/PersonalSettingsPage.tsx:746`（identity handler）、`:850-908`（handleSaveBudget）、`:910-972`（authorize/revoke） | 身份切换与在途保存/授权竞态：identity handler 未重置 `budgetSaving`/`backgroundModelAction` 标志，`finally` 又按 generation 守卫 → 切换身份后这两个入口永久卡住；约 2 行状态重置可修 |

## 5. 跨批主题与契约漂移

1. **assist deadline 全链路失效**（B03-2，Lead 已用 grep 复核：无 `request.deadline` 消费者、无 `wait_for`；`chat_completions` 仅固定 60s provider timeout）。B05 的“静态配置核对通过”不构成反证，最终以 B03-2 为准。
2. **权威文档滞后于运行时实现**：`CONTRACTS.md` 仍写 RunState schema **1.4**，实际 P6 输出 **1.5**（`execution.py:906-927` vs `:1039-1040`，B01/B11）；§1.9 生命周期扩展仍标“提案”而 ADR-0030 已 Accepted；pause 契约称 INTERRUPTED 可在安全点直接提交暂停，但 Run 状态转移表（`execution.py:173`）无该边，而 `_commit_stored_pause` 绕过 `validate_run_transition` 直接持久化（B02-N1/N5）；`reason_code="command_requested"` 与文档 `pause_requested` 不一致；ADR-0022 编号被两份 ADR 复用（B11）。
3. **兼容性矩阵缺口**：attachments / collection-sync / personal memories / background-model / permission_mode 未写入 `docs/compatibility`（B05-N3）；`frontend-protocol.md` 引用字段漂移（B08）。
4. **引用/附件链路边界不严**：B03-1 重放丢引用；B04 附件渲染无大小上限、`AttachmentReadError` 逸出 `_payload`；B07-1 解压炸弹；B08 quote 锚点依赖 `indexOf`（后端 `reference_resolution.py:288` 只校验切片相等会接受错误锚点）。
5. **PG 与 SQLite 双实现漂移**：B06-1；PG 测试默认跳过掩盖问题，`check_backend` 门禁未覆盖。
6. **架构守卫被绕过**：B07-2；新业务包导入基础设施层。
7. **前端体验/竞态问题**：B10-1 身份切换永久卡死；B09 mediaLibrary 未知结果后同键异体重试持续 409 且提示误导、`advanceProgress` 乐观 +1 不回滚、MediaListView collections 模式嵌套 `<button>`；B08 草稿恢复把旧引用注入新正文、16 条引用上限静默丢弃、未跟踪调试测试 `__scratch_real.test.tsx` 会进 vitest。

## 6. 修复优先级建议

1. **B07-1**（安全，压缩炸弹）→ 先做有界解压（流式 `decompressobj` + 上限即失败）。
2. **B06-1 / B05-1**（部署即坏）：PG 布尔比较改为参数化布尔值；assist 数据目录创建提前到 `AssistStore` 之前。
3. **B07-2**（架构守卫）：把 `otakuneko_infrastructure` 依赖移出 `otakuneko_services`（走 port 或移到外层组合根），同时修正 `test_dependencies.py:29` 注释与断言的矛盾。
4. **B03-1 / B04-1 / B03-2**（静默丢功能）：重放路径恢复引用解析；dreaming consent 兼容 `personal.dreaming`（或显式禁用该 profile）；deadline 在 HTTP/任务层用 `asyncio.wait_for` 兜底并在 provider 层消费。
5. **B10-1**（前端卡死）：identity change 时重置两个 in-flight 标志。
6. **门禁卫生**：ruff 8 处机械修复（7 在 B05 新测试、1 在 B04 `schema.py:278`）；eslint `MediaAssist/index.tsx:280` 移出 render 期 ref 写入；mypy 23 errors 按文件 triage（至少 4 处位于新/改文件，不应笼统标“既有”）；修复本机 `pytest-of-<USER>` ACL 或在干净 basetemp 下重跑全量以恢复可信基线；为 PG 相关路径增加非 skip 的 CI 选项。

## 7. 覆盖与限制

- 484 / 556 清单条目被审（其余为非源码资产与仅作契约核对的大篇 docs）；测试以略读为主（B02/B04/B11 尤甚），reviewer 未执行测试，门禁由 Lead 统一执行。
- 未使用 PostgreSQL 实例，B06-1 是静态证据（dialect + 迁移 + 调用点）；前端 B08/B09/B10 无浏览器/真机运行，e2e 与视觉 QA 截图未实跑。
- 本次为单轮 review，结论是 reviewer + Lead 判断，不等同穷尽审计；P2/P3 明细见各批报告。
- 未修改任何源码、未提交 commit；仅新增 `docs/reviews/workspace-review-2026-11-30/` 报告与 `.artifacts/review-2026-11-30/` 证据。

## 8. 产物索引

- 汇总：`docs/reviews/workspace-review-2026-11-30/SUMMARY.md`（本文件）
- 分批报告：`B01.md` … `B11.md`（同目录）
- 机器可读：`.artifacts/review-2026-11-30/all-summary.json`（合并 11 批 + 门禁 + totals）、`B01-summary.json` … `B11-summary.json`
- 清单：`.artifacts/review-2026-11-30/INDEX.md`、`NON-SOURCE.md`、`Bxx-files.md`
- 门禁日志：`.artifacts/review-2026-11-30/verify/{ruff,mypy,pytest,frontend-typecheck,frontend-test,frontend-lint}.log`
- 审查协议：`docs/reviews/workspace-review-2026-11-30/README.md`
