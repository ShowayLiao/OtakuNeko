# 结构化消息 Composer 终验报告（P0–P8）

日期：2026-11-29
分支：`refactor/unified-tool-registration`（HEAD `bcade8b5`，工作区大量未提交改动）
计划：[2026-11-29-structured-message-composer.md](../superpowers/plans/2026-11-29-structured-message-composer.md)
契约：[structured-message-input-v1.md](../contracts/structured-message-input-v1.md) · ADR：[ADR-0031](../adr/ADR-0031-structured-message-references.md)

## 1. 结论

- 用户指定批次 P0–P3 于第一批交付（`structured-message-composer-batch1.md`）；随后“继续，完成所有”，本报告覆盖剩余 P4–P8。
- 交付状态：P0–P7 全部实现；P8 的集成证据、清理与终验报告完成。**未提交 git**，所有改动保留在工作区。
- 后端定向验证全绿（见 §5）；前端组件/单元测试全绿（6 文件 126 tests）。全仓 `G2-H` 门禁仍为 **FAIL**，失败项全部可归因于既有脏工作区/本机代理环境，非本批引入（§5.3 分解）。
- 浏览器 E2E（Playwright）因沙盒 `spawn EPERM` **NOT RUN**；真实 Provider 多模态调用、PostgreSQL 附件路径 **NOT RUN**。

## 2. 各批次交付

### 第二批 P4–P5（前端 Composer/历史引用）

新增：`frontend/src/components/chat/references.ts`（引用视图/转换/选区码点映射）、`ReferenceChipList.tsx`、`ReferenceDetail.tsx`、`composerReferenceQueue.ts`、`frontend/e2e/structured-message.mock.spec.ts`、`structured-message.fake.spec.ts`。
修改：`ChatInput.tsx`（文本+引用状态、卡片列表/详情、评论、草稿、IME/Enter、自适应布局）、`Composer.module.css`（`.scrollRegion`，45dvh 上限、96px 紧凑、容器查询折叠次级工具）、`MessageList.tsx`（历史只读单开卡片、选区菜单）、`index.tsx`（结构化发送快照、失败恢复、retry 重发完整引用、乐观消息与历史共用卡片）、`sessionResume.ts`（按身份+Session 的 `{text,references}` 草稿、新会话迁移）、`client.ts`（Transcript `source_version/references/display` 类型、`acceptRun` references）、`useChatStore.ts`、`MediaAssist/chatReference.ts`、`e2e/support/agent_fake_server.py`。
行为：删除“参考媒体：标题”正文拼接；引用身份/评论/选区随消息发送；历史展示消费服务端 `display` 快照（只读）；`available=false` 仅显示安全原因。

### 第三批 P6（受管附件）

新增后端：`otakuneko_services/attachments.py`、`otakuneko_infrastructure/attachment_repository.py`、`otakuneko_backend/attachment_http_api.py`、迁移 `backend/migrations/sqlite/0021_managed_attachments.sql`、`postgresql/0020_managed_attachments.sql`、`backend/tests/backend/integration/test_attachment_lifecycle.py`。
修改：`config.py`（`attachment_data_dir`/`attachment_max_bytes`(20 MiB)/`attachment_quota_bytes`(200 MiB)/env）、`composition.py`（`BackendServices.attachments`，fail-closed）、`http_api.py`（注册附件路由）。
状态机 `uploading/processing/ready/failed/cancelled`；上传流式限大小、服务端生成 ID/对象键；归属/配额/`ready` 复验；`link_to_message` 幂等关联；孤儿清理同事务复验未关联。

### 第三批 P7（能力发现/文件解析/模型输入）

新增：`harness_adapters/model/attachments.py`（请求级 reader 端口/ContextVar）、`otakuneko_infrastructure/attachment_parsers.py`（纯 stdlib 文本/Markdown/CSV/JSON/PDF 文本提取，不新增依赖）、`backend/tests/harness/contracts/test_attachment_model_input.py`、`backend/tests/backend/integration/test_attachment_model_input.py` 相关覆盖（适配层 22 tests）。
修改：`harness_core/contracts/context.py`（`TextPart/ImagePart/FilePart`、`ContextMessage/ContextBlock.parts`，仅 user 角色、上限 8、旧快照字节不变）、`contracts/message_input.py`（`InputReferenceProjection.parts`）、`contracts/models.py`（`supports_image_input`/`supported_document_mime_types`、feature 名）、`context/builder.py`（引用 parts 并入当前块、图片 850 token 估算、压缩保留）、`runtime/engine.py`（`_required_part_features`→`required_provider_features`）、`adapters/model/chat_completions.py`（content 数组渲染、能力校验、8 MiB 图片上限）、`harness_adapters/model/features.py`、`harness_host/model_injection.py`（可信 env 配置）、`agent_http_api.py`（`attachment_references_enabled`、`models/capabilities` 返回 image/document）、`harness_application/sessions/reference_resolution.py`（附件解析/链接协议）、`service.py`（attachment scope/linker、`model_capabilities`）、`otakuneko_backend/message_references.py`（`ManagedAttachmentReferenceResolver`/`ManagedAttachmentContentReader`）、`browser_agent.py`/`http_api.py` 组合接线。

### 第四批 P8（集成/清理/报告）

- 清理：删除前端正文“参考媒体”拼接；删除无消费者的 `frontend/src/components/chat/ContextPill.tsx`；更新 `MediaAssist/chatReference.ts` 过期注释（发送链路已结构化）。
- 证据：§5。
- 遗留 worktree 噪声（非本批）：`frontend/src/app/**`、`collections/**` 等在途改动；`AskUserCard.*` 已被工作区删除（无引用，属在途重构）；`MediaAssist/index.tsx:280` 既有 lint error。

## 3. 版本与迁移选择

| 对象 | 版本/迁移 | 说明 |
|---|---|---|
| API / Core contract | `schema_version: "1.0"` 向后兼容增量 | `input:{text,references?}`；空 references 与缺省字节等价 |
| Journal SQLite | schema 18 **不变** | 结构化输入随 `run_admissions.request_json` 持久化；恢复从该列重建 |
| Transcript SQLite | 12 → 13 | `references_json`/`display_json`，旧行读回空、`source_version` 逐字节不变 |
| 附件 | sqlite 0021 / postgresql 0020 | `attachments` + `attachment_links` |
| 模型能力 | `ProviderCapabilities` 增量字段 | 非默认才序列化，旧 fixture 不变 |

## 4. 权限与信任结论

- 引用目标、展示快照与模型输出均不授予身份/权限；media 解析复用 `catalog.read` ACL（`ServiceRequestContext` 由 `AuthenticatedIdentity` 构造），附件解析复用 `AttachmentService` 归属检查；quote 校验会话所有权、`entry.source_version` 与原文切片。
- 失败统一安全码（`reference_unavailable`/`reference_stale`/`reference_selection_invalid`/`reference_type_unavailable`），跨用户与不存在同码，避免存在性探测。
- 引用数据始终为 user 角色 + `UNTRUSTED_DATA`；形似指令的引用文本仍留在数据块，instruction block 不受影响（快照测试覆盖）。
- 恢复路径每次重新解析/重新授权；模型能力来自可信部署配置（`HARNESS_MODEL_SUPPORTS_IMAGE_INPUT`、`HARNESS_MODEL_DOCUMENT_MIME_TYPES`），不信任模型自述。
- 已知保留风险：`run_admissions.request_json` 不随 Session 删除级联删除（沿用既有语义，契约/ADR 已记录）。

## 5. 验证

环境：`backend/` 内 `uv run --locked`，`UV_NO_CACHE=1`（沙盒 uv 缓存拒绝，首批已记录）；`sys.executable` = `backend\.venv\Scripts\python.exe`；`pnpm --dir frontend`；vitest 使用仓库既有 realpath shim + `--pool=threads`（沙盒 spawn 限制）。

### 5.1 后端

| 命令 | 结果 |
|---|---|
| `pytest tests/backend/integration/test_http_agent_api.py tests/harness/integration/test_chat_retry_attempts.py tests/harness/contracts/test_context_structured_compaction.py -q` | **61 passed**，exit 0（66.58s） |
| `pytest tests/harness/integration/test_batch202_session_admission.py tests/harness/security/test_core_v2_session_expand.py tests/harness/acceptance/test_core_v3_compaction_recovery.py tests/backend/integration/test_structured_message_lifecycle.py tests/harness/integration/test_transcript_reference_persistence.py -q` | **26 passed**，exit 0 |
| `pytest tests/harness/architecture -q` | **8 passed**，exit 0 |
| P8 证据集：`test_structured_message_input`、`test_attachment_model_input`、`test_batch08_snapshot`、`test_transcript_reference_persistence`、`test_model_injection`、`test_structured_message_lifecycle`、`test_attachment_lifecycle` | **94 passed**，exit 0（43.89s） |
| `pytest tests/backend/integration/test_attachment_lifecycle.py tests/backend/integration/test_http_media.py -q` | **29 passed**，exit 0（105.47s） |
| HTTP 结构化/transcript 定向（含能力端点） | **11 passed / 33 deselected**，exit 0 |
| `pytest tests/harness -q -p no:cacheprovider` | **1603 passed, 4 skipped, 11 failed**，exit 1（11 failed 全为本机代理环境，见 §5.3） |
| `ruff check`（本批 20 文件） | **All checks passed** |
| `ruff format --check`（本批 scoped） | **already formatted** |
| `mypy src` | **23 errors / 9 files**，全部为工作区既有未提交改动（本批文件 0 error） |
| `mypy --strict src/otakuneko_backend` | **Success: no issues found in 51 source files** |

### 5.2 前端

| 命令 | 结果 |
|---|---|
| `pnpm --dir frontend typecheck` | exit 0 **PASS** |
| `eslint`（本批 14 文件 scoped） | exit 0，0 error / 2 warning（1 条 CSS 未匹配配置、1 条既有 exhaustive-deps） |
| `vitest run --pool=threads`（ChatInput/index/MessageList/references/sessionResume/client） | **6 files / 126 tests PASS**，exit 0 |
| `pnpm --dir frontend lint`（全仓） | **exit 1**：1 error + 6 warnings；唯一 error 在未跟踪在途文件 `frontend/src/features/MediaAssist/index.tsx:280`（既有，非本批） |
| `playwright test --list e2e/structured-message.mock.spec.ts e2e/structured-message.fake.spec.ts` | exit 0，收集 **10 tests**（mock desktop/tablet/mobile ×3 + fake-backend ×1） |
| `playwright test e2e/structured-message.fake.spec.ts e2e/agent-retry.fake.spec.ts --project=fake-backend` | **NOT RUN**：沙盒 `spawn EPERM`，exit 1（未伪造 PASS） |

### 5.3 已存在的门禁失败（非本批）

`scripts/check.py --batch G2-H` 整体 **FAIL**：`required files` PASS；`ruff check` 58 errors（全在 `benchmarks/concurrency/*`、`src/harness_adapters/state/schema.py`、`test_agent_assist_tasks.py` 等在途文件）；`ruff format --check` 进程 panic（`Expected a ruff source file`，脏工作区/特殊目录）；`mypy` 23 个既有错误；`pytest` 11 个环境失败（`httpx.InvalidURL: Invalid port: ':1]'`，根因本机 `NO_PROXY` 含 `[::1]`，裸 `httpx.AsyncClient()` 即可复现，受影响为 model host/faults 测试）。

## 6. 验收场景表（计划 P8）

| 场景 | 证据 | 结论 |
|---|---|---|
| 空白与长草稿 | ChatInput/index 单测（空白禁止发送、引用空正文可发、草稿隔离/恢复） | PASS（单测）；浏览器 NOT RUN |
| 卡片交互（默认收起/单开/键盘/删除） | MessageList/references 单测；Playwright 用例已收集 | PASS（单测）；浏览器 NOT RUN |
| 评论编辑/移除/排序 | ChatInput/index 单测 | PASS（单测） |
| 发送及历史（含刷新回读） | HTTP 集成 + lifecycle + transcript 投影测试；fake e2e 已写 | PASS（后端集成）；浏览器 NOT RUN |
| Session 与失败恢复/重试 | index/单测 + `test_chat_retry_attempts.py`（完整规范输入比较） | PASS |
| 键盘和窄屏 | IME/Enter 单测 + 容器查询 CSS | 单测 PASS；浏览器 NOT RUN |
| 附件上传/引用/入模 | `test_attachment_lifecycle` 11 passed；`test_attachment_model_input` 22 passed；lifecycle 附件 parts 用例 | PASS |
| 现有控件（模型/推理/审批/发送/取消/SSE） | 既有 http/batch202/expand 套件（61+26 passed） | PASS |
| 旧纯文本契约兼容 | 契约指纹 fixture + HTTP legacy 用例 | PASS |
| 真实 Provider 图片/文档输入 | — | NOT RUN（无真实模型；Fake Gateway 覆盖） |
| PostgreSQL 附件路径 | — | NOT RUN（无 DSN） |
| 消息编辑/重新生成 | — | 未实现（既有基线无端点；计划假设不成立，已在 P0 审计/ADR 记录） |

## 7. 已知限制与风险

1. **浏览器 E2E 未实跑**：沙盒禁止 `spawn`（Playwright/浏览器子进程），三视口与软键盘验收待可启动浏览器的环境补跑。
2. **消息编辑/重新生成**：基线无后端端点与 UI，本批未新建完整产品面；ADR/契约已标注 planned。
3. **历史阅读期重新授权/遮蔽**（`available=false` UI）：发送期拒绝保证不可用快照不落库；阅读期重授权/遮蔽仍属后续（P5 范围只做展示不可用原因）。
4. **保留语义**：`run_admissions.request_json` 永留结构化输入；Session 删除不级联，需后续隐私/保留策略。
5. **附件**：配额并发锁仅进程内串行化；`FilePart` 无本地大小上限（依赖上游配额/请求体限制）；PostgreSQL 未跑。
6. **模型多模态**：真实 Provider 未验证；DeepSeek 生产配置默认未声明图片/文档能力，能力不匹配会明确报错。
7. **门禁**：G2-H 未绿（既有 ruff/mypy + 本机代理），需要干净工作区/正常网络环境复核。
8. **外部媒体引用入口**：`external` triple 客户端已支持，但当前搜索/详情仅产出本地 media_id，无外部入口生产者。
9. **Markdown 选区映射**：交付时为纯“唯一原文精确匹配”，对渲染后文本与原文有差异（粗体标记、软/硬换行、列表前缀等）的选区只提供复制；交付后已按用户反馈补 Markdown 感知投影与回退（见 §9），仍无法唯一映射时只提供复制。

## 9. 交付后修复：Markdown 选区引用（2026-11-29）

用户反馈“没法引用”：助手 Markdown 消息中选中普通段落（如“系列第三季 ORIGINATION 高达 8.7 分……”）时菜单只有“复制”，提示“该选区无法确定映射到原文，仅支持复制”。

- 根因：`quoteReferenceFromSelection` 仅用 `content.indexOf(selectedText)` 在原始 Markdown 中精确查找；而选区来自 `@lobehub/ui` 的 Markdown 渲染结果，渲染文本与原文在强调标记、块间空白、列表序号、行内代码/链接/实体等处不一致时匹配失败。
- 修复：`frontend/src/components/chat/references.ts` 新增 `plainQuoteText` 与 `VisibleProjection`/`buildVisibleProjection`（把原文投影为渲染后可见字符序列，逐字符记录原文 UTF-16 区间，覆盖围栏/行内代码、标题、引用、列表前缀、表格、转义、HTML 标签与实体、图片、链接、强调标记），`quoteReferenceFromSelection` 保留精确路径，失败后按渲染文本紧凑匹配回退并映射回**原文连续切片**（服务端 `entry.content[start:end] === selected_text` 校验不变）；`MessageList.tsx` 调用时传入 `renderedText`/`renderedStart`。
- 验证：`vitest run src/components/chat/references.test.ts src/components/chat/MessageList.test.tsx` → 41 passed（含粗体跨越、硬换行、有序列表、真实推荐段落、带空白选区、不可映射拒绝）；`vitest run` 4 文件 → 109 passed；`tsc --noEmit` exit 0；`eslint` 4 文件 exit 0。
- 注意：`tsc` 与 `vitest` 不要在同一 shell 进程里共享 `NODE_OPTIONS` realpath shim（会使 tsc 模块解析报大量伪错误）；shim 仅用于 vitest。

## 8. 建议下一步

1. 在可启动浏览器的环境补跑 `structured-message.mock.spec.ts`（desktop/tablet/mobile）与 `structured-message.fake.spec.ts`，人工验收 Composer 布局/软键盘/输入法。
2. 在干净工作区与正常网络环境重跑 `scripts/check.py --batch G2-H`，把既有 ruff/mypy/代理噪声与真实回归分开。
3. 真实 Provider 下用 `HARNESS_MODEL_SUPPORTS_IMAGE_INPUT`/`HARNESS_MODEL_DOCUMENT_MIME_TYPES` 验证图片/PDF 内容块与失败码。
4. 产品决策后再做消息编辑/重新生成端到端（需要 Draft/版本化消息契约扩展）。
5. 隐私/保留策略：处理 `run_admissions.request_json` 的删除/保留窗口。
