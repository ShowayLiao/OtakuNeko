# Structured Message Input Contract v1

本契约冻结 **Structured Message Input（正文 + 结构化引用）contract version 1.0**，作为 Agent HTTP API `schema_version: "1.0"` 的向后兼容增量，冻结日期 **2026-11-29**。后续变更需显式修订（v2 或显式字段扩展）；未列入本契约的客户端行为不受保护。依据：[ADR-0031](../adr/ADR-0031-structured-message-references.md)、[P0 审计报告](../reports/structured-message-input-audit.md)、[实施计划](../superpowers/plans/2026-11-29-structured-message-composer.md)。

| 版本/路径 | 冻结值 |
|---|---|
| API `schema_version` | `1.0`（增量，非破坏性） |
| Core contract version | `1.0`（`harness_core.contracts.message_input`） |
| Journal schema | `18`（不变；`run_admissions.request_json` 自 v14 起已存在） |
| Transcript schema | `13`（本轮 12→13，新增 `references_json`/`display_json`；迁移已实现） |
| 契约 fixture | `backend/tests/harness/fixtures/contracts/structured_message_input_v1.json` |
| 契约测试 | `backend/tests/harness/contracts/test_structured_message_input.py` |
| 实施状态 | P1–P7 已实现（工作区，未提交；验证见 `docs/reports/structured-message-composer-batch1.md`、`docs/reports/structured-message-attachments-p6-notes.md` 与最终报告）；P4/P5 前端与 P8 收尾进行中 |

实现状态标记：【已实现】= 工作区代码存在且契约测试/集成测试覆盖；【planned】= 未实现。P4/P5 前端 UI 与 P6/P7 附件不在本契约接口面。

## 1. 范围与数据模型

结构化输入由两部分组成：用户正文 `text`（可为空字符串，仅当存在引用时）与有序引用数组 `references`。引用不携带权限；引用目标、展示快照和解析文本均不授予身份或授权，应用层在每次使用前重新授权。

```
StructuredUserInput = { text: string, references?: ReferenceItem[] }
ReferenceItem       = { id: string, type: "media"|"quote"|"image"|"file", target: ReferenceTarget, annotation?: string }
```

Core 表示（`backend/src/harness_core/contracts/execution.py:276–322`）：`UserInput { text: str, input_ref: str | null, references: tuple[ReferenceItem, ...] }`。`input_ref` 是服务端/内部字段，**HTTP 客户端不可提交**（§4）。

## 2. 类型定义

### 2.1 引用目标判别

| type | target 形状 | 语义 |
|---|---|---|
| `media` | `{kind:"local", media_id}` 或 `{kind:"external", provider, entity_type, external_id}` | 本地媒体 ID 或外部媒体三元组；两种分支互斥 |
| `quote` | `{message_id, revision_id, selected_text, range:{start,end}}` | 引用历史消息中的文字选区；半开区间，Unicode 码点 |
| `image` | `{attachment_id}` | 托管图片附件；应用层解析为 `ImagePart`，模型适配层按能力渲染（P6/P7，【已实现】） |
| `file` | `{attachment_id}` | 托管文件附件；应用层解析为 `FilePart` 或受限文本投影（P6/P7，【已实现】） |

常量与类型在 `backend/src/harness_core/contracts/message_input.py`：`ReferenceType`（:40–45）、`MediaTargetKind`（:54–56）、`LocalMediaTarget`（:67–77）、`ExternalMediaTarget`（:80–98）、`QuoteTarget`（:102–139）、`AttachmentTarget`（:143–152）、`ReferenceItem`（:159–202）。

### 2.2 上限与规范化

| 上限 | 值 | 位置 |
|---|---|---|
| 每条消息引用数量 | 16 | `message_input.py:32` `MAX_REFERENCES` |
| `ReferenceItem.id` | 64 Unicode 码点 | `:33` `MAX_REFERENCE_ID_LENGTH` |
| 外部/媒体 token（provider/entity_type/external_id 等） | 200 码点 | `:34` `MAX_REFERENCE_TOKEN_LENGTH` |
| `annotation` | 1024 码点，非空 | `:35` `MAX_ANNOTATION_CODE_POINTS` |
| quote 选区 `selected_text` | 2048 码点，非空 | `:36` `MAX_SELECTION_CODE_POINTS` |
| 引用列表规范 JSON | 65536 字节 | `:37` `MAX_REFERENCE_PAYLOAD_BYTES` |

规范化规则（`normalize_reference_items`，`message_input.py:253–275`）：

1. 缺省 `references` 与空数组等价，统一规范化为“无 references 键”。
2. `id` 在单条消息内唯一；数组顺序有语义；同一目标可多次出现（不同 `id`）。
3. 长度按 Unicode 码点计；payload 按 canonical JSON 字节计。
4. quote 要求 `start >= 0`、`end > start`、`end - start <= 2048`、`len(selected_text) == end - start`（半开区间 `[start, end)`，码点；`message_input.py:102–139`）。

### 2.3 展示快照类型（服务端字段）

`TranscriptReferenceDisplay`（`backend/src/harness_application/sessions/transcript.py:41–100`，【已实现】）。

```
TranscriptReferenceDisplay = { reference_id, type, title?, subtitle?, available: bool, unavailable_reason? }
```

`reference_id` 必须属于该消息的 `references`；同一消息内唯一；展示快照是引用的**子集**（`_normalize_reference_display`，`transcript.py:1199–1219`）。`available=false` 表示生成快照时不可读，`unavailable_reason` 给出固定原因。展示快照不参与语义版本（§6.3），客户端不得提交。

## 3. 校验规则

### 3.1 结构校验（Core，【已实现】）

| 规则 | 行为 |
|---|---|
| 未知字段 | 拒绝：`UserInput.from_dict` 仅接受 `{text,input_ref,references}`；`ReferenceItem` 仅接受 `{id,type,target,annotation}`；target 按分支严格白名单（`message_input.py:205–250`） |
| 类型不匹配 | 拒绝：未知 `type`、media target 的未知 `kind`、quote range 缺少 `start/end` 等 |
| 引用形态互斥 | 拒绝：`media` 必须 local/external 之一；`quote` 必须是 `QuoteTarget`；`image/file` 必须是 `AttachmentTarget` |
| 正文与引用均空 | 拒绝：`text` 必须是非空字符串，或 `text` 可空但 `references` 非空（`execution.py:288–301`） |
| 纯空白正文 | 拒绝：即使带引用也拒绝 whitespace-only body（`execution.py:294–296`） |

### 3.2 语义校验（应用层，按阶段）

| 规则 | 阶段 |
|---|---|
| 媒体目标存在且当前主体有权读取 | 【已实现】`SessionReferenceResolver` + `CatalogMediaReferenceResolver`（`reference_resolution.py`、`message_references.py`），按 `catalog.read` 重新授权；Core 不解析 |
| quote `message_id` 存在、`revision_id` 等于该消息发送时的 `source_version`、`selected_text` 与原文切片一致 | 【已实现】`SessionReferenceResolver._resolve_quote`：`get_owned_entry` 跨用户不泄露、`source_version` 核对、Unicode 码点切片比对 |
| `image/file` 的 `attachment_id` 属于当前主体、状态 `ready`、且未被取消/回收 | 【已实现】`ManagedAttachmentReferenceResolver`（`message_references.py`）：`AttachmentService` 归属/状态检查，图片渲染 `ImagePart`、文档解析为受限文本 + `FilePart`；上传与清理见 `otakuneko_services/attachments.py`、`otakuneko_infrastructure/attachment_parsers.py` |

### 3.3 拒绝优先级与错误码（HTTP）

HTTP 先做顶层 envelope 校验，再解析 input，再逐引用校验。错误码见 §5.3。`image/file` 在托管附件设施未配置时返回 `reference_type_unavailable`（`agent_http_api.py`，由 `attachment_references_enabled` 控制；默认 `create_app` 在附件服务可用时放行）。

## 4. 兼容与幂等

1. **旧客户端字节与指纹不变**【已实现】：`UserInput.to_dict()` 仅在 `references` 非空时添加 `references` 键（`execution.py:303–307`）；空引用请求序列化结果与旧版一致，`admission_request_fingerprint`（`harness_core/runtime/admission.py:29`，对 `RunRequest.to_dict()` 做 canonical digest）对旧请求保持原值。fixture `legacy_plain_run_request` 冻结了旧纯文本请求的 `expected_digest`。
2. **完整规范输入参与指纹**：引用进入 `RunRequest.to_dict()` 后，同 `client_request_id` 但引用内容/顺序/annotation 不同的请求指纹不同。
3. **幂等重放**：同 `Idempotency-Key` + 同规范输入 → 返回既有 Run（不重复创建）；同 key + 不同规范输入 → `409 idempotency_conflict`（`agent_http_api.py:345`；【已实现】机制，P1 新增 HTTP 用例覆盖）。
4. **客户端权威字段禁止**：HTTP `input` 只允许 `{text,references}`；`input_ref`、`trust`、`schemas` 等客户端字段一律拒绝（`agent_http_api.py:859–861`；契约测试 `from_dict` 用例）。
5. **Transcript 版本兼容**：空引用的旧行 `source_version`/`content_digest` 逐字节不变；非空引用把 canonical JSON 追加进同一 hash 输入（`transcript.py:1228–1234`、`:159–164`；【已实现】，`test_transcript_reference_persistence.py` 覆盖版本敏感与 v12→v13 迁移）。

## 5. HTTP 接口

### 5.1 `POST /api/v2/agent/sessions/{session_id}/runs`

- 请求体：`{schema_version:"1.0", client_request_id, input:{text,references?}, model, permission_mode, reasoning?, retry_of_run_id?}`；顶层只允许这些键。
- `Idempotency-Key` 头必须存在且等于 `client_request_id`。
- `input` 只允许 `{text,references}`；`references` 必须是数组（非字符串/对象）。
- 示例：

```json
{"schema_version":"1.0","client_request_id":"req-1",
 "input":{"text":"","references":[{"id":"ref-1","type":"media",
   "target":{"kind":"local","media_id":"media-1"},"annotation":"重点分析镜头语言。"}]},
 "model":{"name":"fake","endpoint":"https://example.invalid/v1"},
 "permission_mode":"manual"}
```

### 5.2 `GET /api/v2/agent/sessions/{session_id}/transcript`

【已实现】历史行返回 `entry_id/run_id/role/content/turn_id/attempt_no/retry_of_run_id/position/source_version`（user 行另含 `client_request_id`），引用非空时另含 `references`（原样引用）与服务端 `display` 展示快照（`agent_http_api.py:813–841`）；引用为空的旧行 JSON 不变。分页上限 100 条。

### 5.3 错误码

| 错误码 | 状态 | 触发 |
|---|---|---|
| `invalid_request` | 400 | envelope/input/引用结构或长度非法；未知字段；空白正文且无引用；`ContractValidationError`/`TypeError`/`ValueError` 统一映射 |
| `reference_type_unavailable` | 400 | `image`/`file` 引用在托管附件设施未配置（`attachment_references_enabled=false`）时提交 |
| `idempotency_conflict` | 409 | 同 key 不同规范输入 |
| `retry_conflict` | 409 | 重试目标/状态/尝试/完整输入校验失败，`reason ∈ {unknown_run, not_failed, missing_turn, stale_attempt, input_mismatch}` |

## 6. 持久化与展示语义

### 6.1 Transcript 行（schema 13，【已实现】）

`transcript_entries` 新增 `references_json`、`display_json`（`sqlite_transcript.py:50,187–188,389–396`）；读取时解析回 `TranscriptEntry.references/display`（`:711–712,779–780`）。`TranscriptEntry` 的 `content` 规则：正文非空白，或正文为空但存在引用（`transcript.py:1185–1196`）。会话提交的正文与自写 `annotation` 按既有保留语义保存。

### 6.2 标识

- quote 的 `message_id` 使用 **Transcript `entry_id`**（稳定，不随 attempt 重排）。
- `revision_id` 初始取该消息当时的 **Transcript `source_version`**（`transcript.py:156–157,1228–1234`）。
- `source_version` 公式：`sha256("{schema_version}\0{role}\0{content}[、\0{references 规范 JSON}]")`；空引用保持旧公式，逐字节兼容。

### 6.3 展示快照冻结（【已实现】）

展示快照由服务端在**发送时**生成并随 Transcript 冻结，不回溯刷新（媒体改名/评分变化不改变历史展示）。快照不参与 `source_version`/`content_digest`，只影响 UI 展示。客户端不得提交或改写 `display`。发送时解析失败的引用直接拒绝整条消息，不写入任何不可用快照。

### 6.4 删除/撤销遮蔽（【部分实现】）

发送时解析失败或越权的引用会被拒绝（`400/409`），不会产生 `available=false` 的历史行。目标媒体在发送后被删除/撤销时，已冻结的展示快照保持原样（设计取舍）；阅读期重新授权与遮蔽属于 P5 UI 范围，当前未实现。

## 7. 模型投影与信任

### 7.1 应用层解析（【已实现】）

应用层（Session/业务端口，非 Core）在准入时解析引用目标文本：`InputReferenceProjection {reference_id, type, text, title?, parts?}`（`message_input.py`；`parts` 仅 attachment 类型，P7）。解析需重新授权；同一引用在不同调用可投影不同文本（授权结果变化），因此 **projection 不进入持久化 `RunRequest` 指纹**（docstring）。解析结果同时用于生成 `display` 快照并写入 committed Transcript；恢复路径每次重新解析与重新授权。image/file 经 `ManagedAttachmentReferenceResolver` 从 `AttachmentService` 取归属/状态，图片产出 `ImagePart`、文档产出受限文本 + `FilePart`（`otakuneko_backend/message_references.py`、`otakuneko_infrastructure/attachment_parsers.py`）。

### 7.2 ContextBuilder 投影（【已实现】）

每个引用渲染为确定性 user 角色 untrusted 数据块：`[referenced {type}: {id}] {title?}\n{text}`，`trust=UNTRUSTED_DATA`，source ref `"{user_ref}:reference:{reference_id}"`（`harness_core/context/builder.py:48–58,482–502`）。`user_ref` 为 `request.input.input_ref`，HTTP 场景下即 `input:{client_request_id}`（`engine.py:667`）——最终形如 `input:{client_request_id}:reference:{ref-id}`。

### 7.3 仅引用消息

正文为空且存在引用时，模型输入正文使用 `REFERENCE_ONLY_INPUT_TEXT` 确定性占位文本（`message_input.py:282–290`；`engine.py:661–663,2062`），**该占位文本永不写入 committed Transcript**，历史保留真实空正文。

### 7.4 预算/压缩/恢复

【已实现】引用投影计入当前任务上下文预算（渲染块进入 `ordered()`/预算计算，超限按既有 `ContextBudgetExceeded` 失败，不静默丢弃）；压缩只处理历史投影，当前任务引用块始终保留（`test_batch08_snapshot.py` 覆盖截断与超限）；恢复时重新解析与重新授权，解析失败以安全错误码拒绝，不注入伪造内容。历史投影只追加确定性引用摘要（`[referenced {type}: {id}] {title?}` + `user comment:`），不改写历史正文，也不重放解析后的源文本。

### 7.5 图片/文件输入（P7，【已实现】）

- `ContextMessage`/`ContextBlock` 新增可选 `parts`（`TextPart`/`ImagePart`/`FilePart`，仅 user 角色；上限 8 个，图片 MIME ∈ `{image/png,image/jpeg,image/webp}`，`attachment_id` 形状校验），序列化仅在非空时输出，旧快照字节不变（`harness_core/contracts/context.py`）。
- Builder 把引用投影的 `parts` 并入当前 user 块，图片按 850 token 估算计入预算（`builder.py`）；Engine 由 `_required_part_features` 推导 `required_provider_features`（图片→`image_input`、文档→`document_input`），不满足时既有 `ModelCapabilityError` 生效。
- 模型能力经 `ProviderCapabilities.supports_image_input` / `supported_document_mime_types` 声明（`harness_core/contracts/models.py`）；`POST /api/v2/agent/models/capabilities` 返回 `image_input.supported` 与 `document_input.supported_mime_types`。
- 适配层（`harness_adapters/model/chat_completions.py`）将 parts 渲染为供应商 content 数组（`image_url` data URL、`file` data URL），字节经 `harness_adapters/model/attachments.py` 的请求级 reader（ContextVar）读取；缺 reader/能力不匹配/超 8 MiB 以安全错误清晰失败；无 parts 保持旧字符串 payload。
- 部署能力来自可信配置（`HARNESS_MODEL_SUPPORTS_IMAGE_INPUT`、`HARNESS_MODEL_DOCUMENT_MIME_TYPES`），不信任模型输出。

## 8. 恢复、重试与版本

1. **准入持久化**【已实现】：结构化输入随 `RunRequest` 序列化进 `run_admissions.request_json`（`harness_adapters/state/sqlite.py:2179`；读取 `:2526–2561`）。`recover_admission` 从 `request_for_run` 重建，不依赖 transcript 正文。
2. **恢复**【已实现】：`resume_run`/`recover_run` 使用已持久化请求；应用层重新解析引用并重新授权（`_start_resume_task`），失败则拒绝并记录 `reference_rejected:{reason}`。
3. **重试**【已实现】：重试比较**完整规范输入**（`text` + `references` 顺序/id/target/annotation）与原始 turn 相等；不同则 `409 retry_conflict` reason `input_mismatch`（`service.py:_retry_attempt`）。
4. **保留语义**：`run_admissions.request_json` 不随 Session 删除级联删除（Journal 无删除路径）；删除仅移除 transcript 与 artifacts。引用目标文本、annotation、quote 选区因此长期保留；本契约记录该风险，保留策略由后续隐私/保留决策处理。

## 9. 未决与范围外

| 项 | 状态/范围 |
|---|---|
| P4/P5 客户端（草稿 `{text,references}`、编辑、统一引用入口、展示） | 【已实现】（工作区）：Composer 引用卡片/评论/移除/排序、按身份+Session 草稿迁移、结构化发送与失败恢复、历史只读单开卡片、选区引用（UTF-16→码点）、统一媒体入口；消息编辑/重新生成仍无后端端点（既有基线缺口，见 §9 未决） |
| P6/P7 托管附件（`attachment_id` 上传/存储、image/file 入模） | 【已实现】：附件服务 + HTTP、应用层 resolver、ImagePart/FilePart、能力声明与适配层渲染（见 §7.5） |
| 模型多模态能力（vision/image content parts） | 【已实现】能力位 + 内容块渲染；实际可用性取决于部署模型与 `HARNESS_MODEL_*` 配置 |
| 媒体解析来源细节（本地 catalog vs 外部 provider） | 应用层 Port 责任，不在 Core 契约 |
| quote 源版本核对与 `available=false` 遮蔽 | 源版本核对【已实现】；阅读期重新授权/遮蔽 planned P5 |
| transcript HTTP 返回 `references`/`display`/`source_version` | 【已实现】（`agent_http_api.py:813–841`） |
| 旧数据/physical delete 的级联策略 | 显式不在本阶段（§8.4） |

## 10. 一致性

| 契约要求 | 证据 |
|---|---|
| 类型/上限/规范化/结构校验 | `backend/tests/harness/contracts/test_structured_message_input.py`（306 行） |
| 旧纯文本字节与指纹、结构化 media/quote 示例、冲突变体 | `backend/tests/harness/fixtures/contracts/structured_message_input_v1.json`（134 行） |
| HTTP 接受/拒绝、幂等、401/400/409 行为 | `backend/tests/backend/integration/test_http_agent_api.py` 结构化用例 |
| Transcript references/display 往返、v12→v13 迁移、版本敏感 | `backend/tests/harness/integration/test_transcript_reference_persistence.py`（222 行） |
| 应用层解析/授权/quote 版本/模型投影/恢复 | `backend/tests/backend/integration/test_structured_message_lifecycle.py`（6 tests，含附件 parts） |
| Context 引用块顺序/信任/压缩保留/预算失败 | `backend/tests/harness/contracts/test_batch08_snapshot.py`（含 parts/预算/压缩） |
| HTTP transcript 投影、拒绝映射、完整规范输入重试 | `backend/tests/backend/integration/test_http_agent_api.py` 新增用例；`test_chat_retry_attempts.py` |
| P6 附件生命周期/URI/配额/拒绝/隔离 | `backend/tests/backend/integration/test_attachment_lifecycle.py`（11 tests） |
| P7 模型内容块/能力差异/环境配置 | `backend/tests/harness/contracts/test_attachment_model_input.py`（22 tests）、`tests/harness/integration/test_model_injection.py` |
| HTTP 能力端点 image/document | `test_http_agent_api.py::test_model_capabilities_reports_image_and_document_input` |
| 第一批汇总（命令/退出码/基线/噪声） | `docs/reports/structured-message-composer-batch1.md`；P6 详见 `docs/reports/structured-message-attachments-p6-notes.md`；P4/P5 详见 `docs/reports/structured-message-frontend-p4p5-notes.md`；终验见 `docs/reports/structured-message-composer-final.md` |
| Auth/授权/隐私边界 | 引用目标由应用层重新授权；Core/模型投影不授予权限；默认事件不输出引用原文（沿用既有安全投影） |

## 11. 增量：`ui_selection`（GenUI-V2，Proposed，详见 [ADR-0048](../adr/ADR-0048-genui-interactive-output-v1.md)）

- 类型表新增第 5 类 `ui_selection`，target 判别字段：`message_id`（已提交 assistant entry）、`revision_id`（必填，等于源条目 `source_version`）、`block_index`（0 起）、`control_id`、`values`（1..20 唯一值；多选控件可多值，单选/日期必须恰 1 值）。
- Core 只做结构/正则/上限校验；目标存在性、能力标记（assistant 条目 `interactive_ui_version=1`）、块/控件重算、action 来源覆盖、选项成员、日期真实性与 min/max 由应用层按已提交正文重新授权（同一解析器与前端共享 fixture）。失败整条拒绝为 `reference_rejected:<reason>`（`reference_unavailable`/`reference_stale`/`reference_ui_invalid`/`reference_type_unavailable`），不静默剔除。请求未携带 `genui` 却包含 `ui_selection` 时 HTTP 层直接返回 400 `genui_unavailable`，与附件不可用的 `reference_type_unavailable` 区分。
- 展示快照由服务端生成并冻结（控件名 + 已选标签/日期 + `type="ui_selection"`），不参与语义版本；模型投影为确定性可读文本（控件名/选项名/日期/备注），不重放原 JSON。
- Transcript 14→15：assistant 条目新增可空 `interactive_ui_version`；`source_version`/`content_digest` 公式不变；历史上下文对启用条目以确定性控件摘要替换协议行；旧行/旧四类引用逐字节不变。
- 本增量在 ADR-0048 接受前按提案实现与验证，不得宣称已批准；兼容/回退（部署开关、旧客户端、旧服务器）见契约第 7–8 节。
