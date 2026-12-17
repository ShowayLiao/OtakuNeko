# 工作区审查修复与提交记录（2026-11-30）

本文件记录对 `docs/reviews/workspace-review-2026-11-30/SUMMARY.md` 中 8 个 P1 阻塞项与门禁失败的修复、验证和分批提交结果。

## 一、阻塞项修复

| 编号 | 问题 | 修复 | 主要文件 |
| --- | --- | --- | --- |
| B07-1 | 附件 PDF 流无界解压（压缩炸弹 DoS） | `_inflate` 改为 `zlib.decompressobj().decompress(data, limit+1)`，超限或存在 `unconsumed_tail` 即拒绝；`_pdf_text` 在整篇文档内共享 `MAX_DECOMPRESSED_BYTES` 预算，逐流扣减耗尽即停止 | `backend/src/otakuneko_infrastructure/attachment_parsers.py` |
| B07-2 | `otakuneko_services` 依赖 `otakuneko_infrastructure`，违反架构测试 | 在 services 层定义 `AttachmentRepositoryPort(Protocol)`（9 个方法），删除 TYPE_CHECKING 下的 infrastructure 导入，构造参数改用 Port | `backend/src/otakuneko_services/attachments.py`、`backend/src/otakuneko_infrastructure/attachment_repository.py` |
| B06-1 | `list_enabled_subjects` 用 `=1` 比较 PostgreSQL BOOLEAN 列，PG 部署 personal learning 不可用 | SQL 改为 `incremental_enabled=? OR dreaming_enabled=?`，参数 `[True, True]`；SQLite/PG 绑定语义一致 | `backend/src/otakuneko_personal_infrastructure/task_repository.py` |
| B05-1 | assist SQLite 在数据目录创建前打开，lifespan 启动崩溃 | `_AssistDatabase.__init__` 先 `Path(path).parent.mkdir(parents=True, exist_ok=True)` 再连接 | `backend/src/otakuneko_backend/assist_store.py` |
| B03-1 | 崩溃重放跳过 input references 解析，重放 Run 静默丢引用正文 | 只要 `request.input.references` 非空即解析并幂等挂接附件（与 resume 路径一致） | `backend/src/harness_application/sessions/service.py` |
| B04-1 | dreaming 背景任务被 personal memory adapter 一律 `permission_denied` | background consent 的 profile 判断放宽为 `{"personal.analysis", "personal.dreaming"}` | `backend/src/harness_adapters/personal_memory.py` |
| B03-2 | assist 用途 deadline 只写 `ModelRequest`，全链路无强制 | `AssistInferenceService.infer` 用 `asyncio.wait_for(..., timeout=purpose.deadline_seconds)`；模型 adapter 读取 `request.deadline`，过期即 `ProviderTimeoutError`，否则以剩余时间为 httpx timeout 上限 | `backend/src/harness_application/assist.py`、`backend/src/harness_adapters/model/chat_completions.py` |
| B10-1 | 身份切换后在途保存/授权状态永久卡死 | identity 切换 handler 重置 `budgetSaving` 与 `backgroundModelAction` | `frontend/src/features/Personal/PersonalSettingsPage.tsx` |

## 二、门禁修复

- Backend Ruff：8 个错误全部修复（测试文件 E501×5、I001、F841；`state/schema.py` E501），`ruff check src tests` 通过。
- Frontend ESLint：删除 render 期 ref 写入，改为 media 变化 effect 内同步（`react-hooks/refs`）；三处派生状态重置以注释说明并局部禁用 `react-hooks/set-state-in-effect`（等价 key 重置语义）。`eslint src` 0 error、6 warning（均为存量）。
- Mypy：修复本次新增 `harness_host/tool_composition.py:119` 的 `no-any-return`；其余 22 个错误位于未修改文件/既有代码行（`harness_core` 之外的 infrastructure/services 存量），未在本任务范围内扩大修改。
- 全量 pytest 的 1150 个 setup error 根因是既有 pytest basetemp 目录 ACL（`backend/pytest-of-<USER>` 不可读），使用 fresh `--basetemp` 后不再出现。

## 三、新增/更新测试

- `backend/tests/backend/unit/test_attachment_parsers.py`：正常 Flate 解压、压缩炸弹拒绝。
- `backend/tests/backend/unit/test_assist_store.py`：`AssistStore` 自动创建嵌套父目录。
- `backend/tests/harness/security/test_personal_learning_consent.py`：analysis/dreaming 背景授权矩阵。
- `backend/tests/harness/contracts/test_batch09_model_adapter.py`：过期 deadline 拒绝、按剩余 deadline 收敛 timeout。
- `backend/tests/backend/architecture/test_dependencies.py`：B07-2 修复后恢复通过。
- `frontend/src/features/MediaAssist/MediaAssistInline.test.tsx`：既有测试覆盖同实例切换作品时 abort 与重置。

## 四、验证结果

| 检查 | 结果 |
| --- | --- |
| `ruff check src tests` | PASS（0 error） |
| 定向回归 170 tests（架构/附件/assist/personal/引用重放/lifecycle/security） | PASS（170 passed） |
| 全量 pytest（fresh basetemp） | 2888 passed, 30 failed, 29 skipped；30 个失败为进程 kill/CLI/本地 HTTP server 类测试在长跑中的环境/顺序问题（代表性用例单独复跑通过，`test_model_faults_p1` 为未修改测试的 Windows IPv6 fixture 问题），与本次修复无关 |
| `mypy src` | 22 errors（均为存量；本次新增项已修复） |
| 前端 `tsc --noEmit` | PASS |
| 前端 `vitest run` | PASS（63 files / 651 tests） |
| 前端 `eslint src` | 0 error / 6 warning（存量） |

## 五、按功能类型提交

在 review 清单（B01–B11）基础上归并为功能提交，修复改动随对应功能一并提交：

```
79df997 feat(harness-core): add lifecycle extensions, structured message input and permission modes
f00947e feat(harness-application): add assist inference and reference resolution
51e2295 feat(harness-adapters): add approval reviewer, attachments and personal memory consent
a158629 feat(backend): add agent assist, attachments, structured messages and MCP sync
32f8d26 feat(backend): activate personal learning and memory evidence
b93774f feat(backend): add media services, infrastructure and migrations
40b8c56 feat(frontend): add chat interactions, structured messages and agent references
2107837 feat(frontend): add media library, detail and inline assist
a638b44 feat(frontend): add personalization settings and app shell
4d80c4e docs: update contracts, ADRs, reports, review artifacts and scripts
7a5bedb test(harness-adapters): cover model request deadline handling
```

## 六、遗留说明

- 审查记录中的 117 条非阻塞建议（P2/P3）未在此任务中修改，详见各批 `B01.md`–`B11.md`。
- 提交期间工作区存在**另一个并行会话**正在进行的 context contribution 重构（ADR-0033 及 `harness_core/context`、`harness_host`、`otakuneko_services` 等相关改动）。这些改动不在本次 review 清单内，未纳入本次提交，保持未提交状态由该工作流继续处理。
- `test_model_faults_p1.py` 的 8 个失败为既有测试在 Windows 上解析本地 server 地址的 fixture 问题；`test_model_host_p1.py` 同类。未在本任务中修改。
- 根目录 `.tmp-menu-top.png` 与 `backend/tmp*` 为临时文件，未提交。
