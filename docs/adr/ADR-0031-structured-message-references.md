# ADR-0031：结构化消息引用（正文 + 引用 + 评论）

- 状态：Accepted（P0 冻结 2026-11-29；P1–P7 已实现并验证，P4/P5 前端与 P8 收尾已完成；验证结果见 `docs/reports/structured-message-composer-batch1.md`、`docs/reports/structured-message-attachments-p6-notes.md`、`docs/reports/structured-message-frontend-p4p5-notes.md` 与 `docs/reports/structured-message-composer-final.md`，工作区未提交）
- 日期：2026-11-29
- 依据：[P0 端到端审计](../reports/structured-message-input-audit.md)
- 契约：[Structured Message Input Contract v1](../contracts/structured-message-input-v1.md)
- 计划：[结构化消息 Composer 实施计划](../superpowers/plans/2026-11-29-structured-message-composer.md)
- 迁移：Journal schema 18 不变（沿用 `run_admissions.request_json`）；Transcript schema 12→13（新增 `references_json`/`display_json`，P2）

## 背景

Composer 需要把用户正文、媒体/文字选区引用与用户评论作为**同一条消息**统一送入模型，并能在历史展示、幂等、重试、恢复、压缩与证据链路中保持一致。现状是全链纯文本：前端 chip 只保留标题、ChatPage 把 `参考媒体：标题` 拼进正文（`frontend/src/components/chat/index.tsx:1735–1745`），Agent HTTP 严格校验 `input == {"text"}`（HEAD `agent_http_api.py:855`），Transcript `content` 为字符串，Context 用户轮为纯文本。媒体身份、选区范围与评论语义在发送时即丢失，无法可靠重放或授权。本 ADR 记录把结构化引用作为受版本化协议引入的决策与边界。

## 决策

1. **`UserInput` 增量携带可选 `references`**：类型、目标判别（media local/external、quote、image/file attachment）、上限与规范化集中在 `harness_core/contracts/message_input.py`。空引用等价缺省，旧客户端请求字节与准入指纹逐字节不变；HTTP 以 `schema_version: "1.0"` 向后兼容增量放开 `input:{text,references}`。
2. **Core 不解析引用目标**：Core 只做结构、长度、规范 JSON 与互斥分支校验。目标存在性、读权限、源版本核对属于应用层（Session 与业务端口），每次使用前重新授权；引用/展示快照/模型输出均不授予身份或权限。
3. **Transcript 持久化引用与服务端展示快照**：Transcript schema 13 新增 `references_json`/`display_json`；`display` 由服务端在发送时生成并冻结，是引用的子集，不参与语义版本；`source_version`/`content_digest` 把引用规范 JSON 追加进摘要（空引用旧行摘要不变），用于 quote 的 `revision_id` 与证据摄取过期判断。
4. **模型投影为确定性文本数据块**：应用层解析出的 `InputReferenceProjection` 由 ContextBuilder 渲染为 user 角色 `UNTRUSTED_DATA` 块（`[referenced {type}: {id}] {title?}\n{text}`，源 ref 形如 `input:{client_request_id}:reference:{id}`）。仅引用消息使用模型专用占位正文，占位不写入 committed Transcript；历史投影只追加确定性引用摘要，不伪造正文。
5. **幂等、重试与恢复以完整规范输入为准**：准入指纹覆盖 `RunRequest.to_dict()`（含 references）；同 key 同规范输入重放既有 Run，不同则 409 `idempotency_conflict`；retry 比较完整规范输入（text+references 顺序/id/target/annotation），不同则 409 `retry_conflict` reason `input_mismatch`；恢复以 `run_admissions.request_json` 中的完整请求为准，重解析并重新授权。
6. **保留语义与删除**：沿用 `run_admissions.request_json` 现有保留语义，不新增级联删除——删除 Session 仅移除 transcript 与 artifacts；据此接受引用文本/annotation/quote 选区在 Journal 中保留的风险。目标删除或撤销后，历史展示以 `available=false` 遮蔽受保护内容。
7. **启动范围**：P5 接受 `media` 与 `quote`；`image`/`file` 在 P6/P7 托管附件完成后，由 HTTP 在 `attachment_references_enabled` 时放行，应用层经 `ManagedAttachmentReferenceResolver` 复验归属/`ready`，图片投影为 `ImagePart`、文档投影为受限文本 + `FilePart`；模型适配层依据 `ProviderCapabilities` 渲染供应商 content 数组，能力来自可信部署配置而非模型自述。

## 现有契约与生效条件

| 基线 | 修订及生效阶段 |
|---|---|
| Agent HTTP 严格 `input=={"text"}`（HEAD `agent_http_api.py:855`）与顶层白名单 | P1：放开为 `{text,references}`，新增 `reference_type_unavailable`；P4/P5 前前端仍发纯文本 |
| `UserInput {text,input_ref}`（HEAD `contracts/execution.py`） | P1：新增 `references`，空引用序列化省略；`from_dict` 白名单同步 |
| Transcript `content:str` / schema 12 | P2：schema 13 + references/display；空引用旧行 `source_version` 逐字节不变 |
| Context 用户轮纯文本（`context/builder.py:474–481`） | P3：引用渲染为确定性 untrusted 块；history/压缩/恢复语义按 §决策 4/5 |
| 准入指纹与恢复（`admission.py:29`、`run_admissions.request_json`） | P1/P2：指纹自动覆盖 references；恢复从 request_json 重建；不新增删除路径 |
| 前端纯文本 Run 载荷与 `参考媒体` 拼接（`client.ts`、`index.tsx`） | P1：SDK 支持 references；P4/P5：UI 统一生成引用并删除文本拼接 |

## 后果

- 正向：身份/选区/评论不再在发送时丢失；结构化输入与幂等、重试、历史、恢复、压缩使用同一规范表示；旧纯文本客户端与旧数据保持兼容；引用回读具备稳定 `message_id`/`revision_id` 锚点。
- 负向/风险：①`run_admissions.request_json` 永久保留引用与正文，删除 Session 后仍可读，需后续隐私/保留策略；②已持久化的展示快照不回溯；历史阅读期的重新授权/遮蔽（`available=false`）尚未实现（P5），当前以发送期解析失败拒绝整条消息来避免不可用快照落库；③托管附件（P6）与模型多模态输入（P7）已实现，但真实 Provider 能力取决于部署配置（`HARNESS_MODEL_SUPPORTS_IMAGE_INPUT`、`HARNESS_MODEL_DOCUMENT_MIME_TYPES`），未配置时明确拒绝而非降级；④前端历史 DTO 已返回引用/展示字段，但 UI 展示与统一引用入口仍属 P4/P5；⑤引用解析文本不进入持久化指纹，因此同一请求在恢复时重新授权后投影文本可能变化——这是刻意的安全属性，但要求调用方不要假设投影文本稳定。
- 未决：媒体解析来源的 Port 边界已收敛为 `MediaReferenceResolver`（业务实现 `CatalogMediaReferenceResolver`）；压缩对当前任务引用绑定的保留已由测试覆盖；`source_version` 与 `_entries_version` 两个历史版本公式仍并存（本 ADR 未合并）。

## 替代方案

1. 把引用编码进正文文本：实现最小，但丢失 target/范围/评论语义，无法回读、无法授权、幂等与重试只能比较拼接字符串——已由现有 `参考媒体` hack 证明不可靠。
2. 为引用新建独立消息类型/独立 Run：迁移与兼容成本高，且同一 turn 内正文与引用需原子序列化，破坏“一条用户消息”语义。
3. 客户端解析引用目标并提交解析文本：客户端不可信、无法恢复、授权可被绕过，违反服务端构造可信边界。

## 验收

- P0：契约 + fixture + 契约测试冻结；端到端审计报告落盘（`docs/reports/structured-message-input-audit.md`）。
- P1：契约测试与 HTTP 结构化用例通过（`backend/tests/harness/contracts/test_structured_message_input.py`、`backend/tests/backend/integration/test_http_agent_api.py`）。
- P2/P3：Transcript 回读、display 生成、retry 完整规范比较、应用层解析授权、Context 投影集成测试已在工作区完成并通过定向验证（`tests/harness/integration/test_transcript_reference_persistence.py`、`tests/backend/integration/test_structured_message_lifecycle.py`、`tests/harness/contracts/test_batch08_snapshot.py`、`test_http_agent_api.py` 结构化用例）；剩余风险与未验证项见 `docs/reports/structured-message-composer-batch1.md`。
- P6/P7：附件生命周期（`test_attachment_lifecycle.py`）、模型内容块与能力差异（`tests/harness/contracts/test_attachment_model_input.py`、`test_model_injection.py`）、应用层附件投影（lifecycle 附件用例）、HTTP 能力端点（`test_http_agent_api.py`）通过定向验证；真实 Provider、PostgreSQL 路径与并发上传窗口未验证（见 P6 笔记与终验报告）。
- P4/P5：Composer 引用卡片/评论/草稿迁移/结构化发送/失败恢复、历史只读卡片、选区引用已实现并有组件/单元测试（6 文件 126 tests PASS）；Playwright 浏览器用例已编写并在 `--list` 中解析（10 tests），但沙盒 `spawn EPERM` 导致实跑 NOT RUN；真实浏览器/设备验收待补。
- P8：结构化消息相关证据集 94 passed（契约/快照/持久化/模型注入/lifecycle/附件生命周期）；全仓 G2-H 因既有 ruff/mypy/环境代理失败不能计 PASS（分解见终验报告）。未证明前不得宣称已实现 exactly-once 或完整引用语义（尤其历史阅读期重新授权/遮蔽）。
