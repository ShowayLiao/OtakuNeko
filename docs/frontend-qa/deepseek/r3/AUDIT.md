# GENUI-R3 审计：V2 GenUI 资产 → 富内容渲染体系（Rich Content v2）

- 审计时间：2026-12-14 18:20（Asia/Shanghai）；基线 HEAD `bde3333`；只读审计，未修改任何代码/既有文档。
- 工作树：343 条未提交改动（135 modified / 199 untracked），含 16:31 外部 agent 改动的后端 GenUI 文件；本文件以当前工作树内容为准。
- 关联：`docs/reports/GenUI-V2.md`、`docs/adr/ADR-0048-genui-interactive-output-v1.md`、`docs/adr/ADR-0049-rich-content-output-v2.md`、`docs/contracts/{genui-interactive-output-v1,rich-content-v2}.md`。
- 并发提示：本次审计期间已有其他 agent 新写 `docs/adr/ADR-0049-rich-content-output-v2.md`(18:08)、`docs/contracts/rich-content-v2.md`(18:09)、`docs/frontend-qa/deepseek/v3/fixtures/rich-{positive,negative}.json`+`rich-mixed.md`(18:10)、`frontend/src/components/rich/{types.ts,preferences.ts}`(18:13)；本审计对这些产物做了交叉核对（见 D/E 的差异清单）。

## A. 现有资产清单

### A1 前端 GenUI（`frontend/src/components/genui/`，全部 untracked）

| 文件 | 关键导出（行号） | 可复用点 | 需替换/扩展 |
|---|---|---|---|
| `schema.ts` | `GENUI_SPEC_VERSION=1`(9)、`GENUI_LINE_PREFIX=":::otaku-ui-v1 "`(12)、`GENUI_LIMITS`(14)、`GENUI_ID_PATTERN`(31)、`GENUI_VALUE_PATTERN`(33)、`GENUI_DATE_PATTERN`(34)、`GENUI_NODE_TYPES`(65)、`GenuiBlock/ValidatedGenuiBlock`(160/166)、`GenuiAnswerPart`(175)、`GenuiValidationResult`(209) | 限制/正则/日期/节点类型模式 | 版本号、前缀、节点白名单均为 v1，v2 不能改它（历史解析依赖） |
| `validate.ts` | `isValidGenuiDate`(53)、`validateGenuiPayload(payload: unknown): GenuiValidationResult`(366)、`validateGenuiLine(line: string)`(417) | 严格未知字段拒绝、DFS 深度/节点/children 上限、控件 id 唯一、sources 引用校验的**算法骨架** | 节点表与字段表需独立实现（v2 节点集完全不同） |
| `parse.ts` | `parseAnswerParts(content: string, enabled: boolean, streaming: boolean): GenuiAnswerPart[]`(105)、`countGenuiBlocks`(195)、`clearGenuiParseCache`(28) | 逐行状态机、围栏（```/~~~）跳过、未闭合行 streaming pending、坏行 fallback、text 段与 Markdown 原位混排 | 前缀与上限（48KiB）、v2 版本字段；不能复用其缓存 key 语义以外的逻辑 |
| `registry.tsx` | `GenuiRenderContext`(17)、`renderGenuiNode(node: GenuiNode, ctx: GenuiRenderContext, keyPrefix: string): ReactNode`(242)、`describeSelection`(277)、`controlHasValues`(287) | ctx（blockKey/interactive/testIds/selections/onSetControl/onAddToComposer）与“无 HTML、纯文本”渲染纪律 | v2 每类叶子组件需新写（重内容块） |
| `GenuiBlockCard.tsx` | default（51）props `{messageId, revisionId, blockIndex, block, interactive}`(19-28)；`GenuiFallback({blockIndex,error})`(180) | 模块级选择态 store、只读态、fallback 卡片视觉 | v2 需要 RichCard 包装；交互节点语义可直接复用 |
| `GenuiParts.tsx` | `GenuiAnswerPartsProps`(23-35)：`{messageId, revisionId, content, enabled, streaming, interactive}`；default `GenuiAnswerParts`(54) | Markdown 段与卡片的混排结构、MARKDOWN_PROPS(12-21)、streaming pending UI(86-96) | v2 用同构 `RichParts`（新增，不改此文件） |
| `cardState.ts` | `genuiBlockKey`(27)、`getGenuiSelections`(55)、`setGenuiControlValues`(63)、`clearGenuiBlockSelections`(89)、`clearGenuiAnswerSelections`(97)、`clearGenuiSelectionsForReferences`(111)、`useGenuiSelections`(129)、`genuiControlLabel`(138)、`genuiControlValuesLabel`(144)、`uiSelectionTargetKey`(164)、`buildUiSelectionReferences({messageId,revisionId,blockIndex,block,controlIds,selections}): ComposerReference[]`(183-212) | **交互节点（ChoiceGroup/DatePicker/Button）整链原样复用**：选择态、引用构造、去重 key | v2 的交互节点必须复用本节，不要重新实现 |
| `prompt.ts` | `GENUI_COMPOSE_PROMPT`(7) | 交互卡“把选择加入草稿”的客户端提示词片段 | 可复用；不是服务端指令 |

### A2 前端 chat 挂载与发送链（全部 modified/untracked，dirty）

| 文件 | 关键位置（行号） | 结论 |
|---|---|---|
| `frontend/src/components/chat/MessageList.tsx` | 引入 `GenuiAnswerParts`(20)、`GENUI_READ_ONLY_TERMINAL_STATUSES`(23)、`<GenuiAnswerParts>`(263-270)、`enabled={message.interactiveUi === 1}`(267)、`genuiInteractive`(203-208, 207 同为 `=== 1`) | **R3 唯一必须改的渲染挂载点**：加 v2 分支（`interactiveUi===2 → RichParts`），v1 分支保持 |
| `frontend/src/components/chat/AgentMessageRenderer.tsx` | 内容容器，children 承载 answer 正文 | 无需改动 |
| `frontend/src/components/chat/index.tsx` | 历史映射 `entry.genui?.spec_version === 1 ? { interactiveUi: 1 as const }`(235-237)；`appendDelta(messages, runId, text)` 纯字符串拼接(510-536)；发送路径 capability→`acceptRun(genuiSpecVersion)`→`interactiveUiAccepted`(2088-2114、2284-2307)；resume 分支(2334/2348)；`onComposeGenuiDraft`(2205、3258) | 4 处版本判断需泛化为“协商版本”；appendDelta 与协议行增量天然兼容（无需改） |
| `frontend/src/components/chat/references.ts` | `ComposerReference`(20)、`toAgentReference`(114)、`toAgentReferences`(124)、`referenceTargetKey`(84)、`newReferenceId`(64)、`MAX_REFERENCES=16`(47) | 引用 wire 复用，不改 |
| `frontend/src/components/chat/composerReferenceQueue.ts` | `queueComposerReference`(15)、`consumeQueuedComposerReferences`(25)、`readComposerReferenceEvent`(47) | 卡片→ChatInput 投递复用 |
| `frontend/src/components/chat/ChatInput.tsx` | `GENUI_COMPOSE_PROMPT` 草稿菜单(456-463)、`uiSelectionTargetKey`(62) | 复用 |
| `frontend/src/components/chat/ChatInput.uiSelection.test.tsx` | 189 行：chip 渲染/发送/草稿菜单断言（86-120 起） | 交互回归模板，v2 交互应复制此测试形状 |
| `frontend/src/services/agent/genuiCapability.ts` | `GenuiSupport{supported, specVersions}`(17)、`resolveGenuiSupport(model: AgentModelTarget): Promise<GenuiSupport>`(61)、`parseSupport`(38，`supported=specVersions.includes(1)`)、缓存 key=`endpoint\nname`(34)、timeout 2s(27)/失败退避 30s(28) | 需改为版本数组协商并向上取 max（v2 客户端应拿 2） |
| `frontend/src/services/agent/client.ts` | `TranscriptEntry.genui?: {spec_version:number}\|null`(51)、`AgentRunAccepted.genui`(157)、`AgentUiSelectionReferenceTarget`(110)、`acceptRun`(831) | wire 类型已带版本，无需改；注意后端 202 目前不回显 genui |
| `frontend/src/stores/useChatStore.ts` | `Message.sourceVersion`(44)、`interactiveUi?: 1`(57) | **需改 `1 \| 2`**（最小类型改动） |

### A3 后端 GenUI（全部未提交）

| 文件 | 关键位置/导出 | 结论 |
|---|---|---|
| `backend/src/harness_core/contracts/genui_output.py`（untracked，912 行） | 前缀/限制常量、`validate_genui_line`、`parse_genui_answer`、`describe_genui_blocks`、`project_genui_history_content`、`genui_instruction_component()`、`genui_run_option()`、`genui_spec_version_from_run_options(run_options)`、`resolve_genui_selection(content,*,block_index,control_id,values)`；指令 66-102 行；错误码 21 个 | **v1 冻结**。R3 新增并列 `rich_output.py`，不改本文件 |
| `backend/src/harness_core/contracts/message_input.py` | `ReferenceType.UI_SELECTION`(51)、`UI_SELECTION_REFERENCE_TYPES`(59)、`MAX_UI_SELECTION_VALUES=20`(42)、`UiSelectionTarget{message_id,revision_id,block_index,control_id,values}`(164-207)、`reference_item_from_dict`(269) | wire 不变，R3 复用 |
| `backend/src/harness_core/runtime/engine.py` | 6251-6253：`if session.context.genui_spec_version == 1: injected_instructions.append(genui_instruction_component())` | 需加 `== 2 → build_rich_instruction()` 分支（EXTENSION_PROTOCOL，`rich-ui-v2`） |
| `backend/src/otakuneko_backend/agent_http_api.py`（modified，早于 16:00） | `create_agent_routes(..., genui_enabled=False, ...)`(583-601)；capability 返回 `{"genui":{"spec_versions":[GENUI_SPEC_VERSION]}}`(685-686)；`accept_run` 校验 `raw_genui` 键集仅 `spec_version` 且 `!= GENUI_SPEC_VERSION` 即 400(946-961)；transcript DTO `row["genui"]={"spec_version":interactive_ui_version}`(876-877)；`_view_status/_status_body` **不回显 genui**(255-300) | 需改 3 处：capability→`[1,2]`、accept→版本∈{1,2}、202 可选回显；高风险 dirty 文件，改动保持小段 |
| `backend/src/harness_application/sessions/service.py` | `_resolve_input_references`（UI_SELECTION 需 `genui_spec_version==1` 才启用，否则 `MessageReferenceRejected("reference_type_unavailable")`）；`_interactive_ui_version_for_run`；`_create_run_command` 3110-3141 `genui_spec_version_from_run_options` + `replace(context, genui_spec_version=...)`；`_commit_assistant_turn(..., interactive_ui_version=)`；调用点 2670-2676/2789-2795/2831-2838/2885-2892 | 引用启用条件需泛化为 `in {1,2}`；提交/恢复链路已按版本透传 |
| `backend/src/harness_application/sessions/transcript.py` | `interactive_ui_version: int\|None`(168，仅 assistant，`__post_init__` 186-191)；`history_content`(209-226)：非 None 时 `project_genui_history_content(content)` + references 摘要；import 33 | v2 历史投影在 `history_content` 分派（`==2 → project_rich_history_content`），其它不动 |
| `backend/src/harness_application/sessions/sqlite_transcript.py` | `_SCHEMA_VERSION=15`(50)、`_ENTRY_COLUMNS`含列(52-54)、`version<15` ALTER(408-418)、INSERT(716-737/786-807)、读回(1432-1434) | **无需迁移**（列已为通用 int） |
| `backend/src/harness_application/sessions/context_projection.py` | 465：`entry.as_context_message()` | 不改（历史投影自然复用 transcript 逻辑） |
| `backend/src/harness_application/sessions/reference_resolution.py` | `_resolve_ui_selection`：`transcript.get_owned_entry`→role/`interactive_ui_version is None`→`reference_unavailable`；`source_version != revision_id`→`reference_stale`；`resolve_genui_selection` 异常→`reference_ui_invalid` | 需按 `entry.interactive_ui_version` 分派 v1/v2 解析器定位块与控制 |
| `backend/src/otakuneko_backend/config.py` | `genui_enabled: bool = True`(90，env `OTAKUNEKO_GENUI_ENABLED` 默认 "1"，340)；`OTAKUNEKO_MCP_TMDB_URL`/`OTAKUNEKO_MCP_INTERNAL_SECRET` 同存同缺校验(250-260)；`tmdb_read_allowed`/`tmdb_agent_allowed` 默认 false | R3 沿用 genui 开关；不新增部署开关 |
| `backend/src/otakuneko_backend/http_api.py` | 4209：`genui_enabled=runtime_config.genui_enabled` 传入路由；media 路由 3919-3965；`_tmdb_service` 缺失→`source_disabled`（fail closed、路由仍暴露） | 媒体块数据链只读复用 |

### A4 媒体样式/映射可复用资产（前端）

- `frontend/src/components/media/MediaPoster.tsx`：`MediaPoster({src, alt, className?, mediaType?, children?})`；2:3 比例、骨架/无封面占位/失败重试三态；**TMDB 图床 CDN 回退**（22-30：`image.tmdb.org` 失败重试 `tmdb-image-prod.b-cdn.net`）→ R3 海报首选复用。
- `frontend/src/components/media/MediaPosterCard.tsx`：`MediaPosterCard({media: MediaDisplayModel, onOpen, selection?, onCollectionChanged?})`；`resolveMediaCardPresentation` 决定“社区评分/个人评分/进度”单条信息 + `data-kind` 样式（89-106）→ 评分徽标/卡样式可借。
- `frontend/src/components/media/MediaPosterGrid.tsx`（响应式海报墙/列表行）、`MediaResultRow.tsx`（cover+title+meta+actions 紧凑行）→ Grid/list 布局参考。
- `frontend/src/components/media/MediaDetailHeader.tsx`（封面 + 我的评分 + 社区评分 `score.toFixed(1)`(109-113)）、`MediaDetailOverviewPanel.tsx`、`mediaDetailFormat.ts`、`mediaDetailPrimitives.tsx`、`useMediaDetailState.ts`。
- `frontend/src/components/media/TmdbCandidatePreview.tsx`（真实数据预览卡：海报/简介/评分/集评分）、`MediaDetailModal.tsx`（全局 Modal 宿主，R3 改为聊天内 DetailPanel，只借视觉）。
- `frontend/src/components/chat/MessageSources.tsx` + `MessageSources.module.css`（新增，来源徽标样式）→ 媒体卡“来源”标记可借。
- `frontend/src/services/media/tmdbPreview.ts`：`buildTmdbCandidatePreview(detail: TmdbWorkDetail, candidate: TmdbCandidate): MediaDetailPreview`(61-115)；映射 `coverUrl=detail.poster_url??candidate.poster_url`、`communityRating{score,scaleMin:0,scaleMax:10,provider:"tmdb",voteCount}`(45-58)、`metadata.summary=overview`、`genres=genre_names`、`sources=[{provider:"tmdb",label:"TMDB",url:tmdbWorkUrl(...)}]` → R3 媒体卡字段映射可直接复用。
- `frontend/src/services/v2/tmdb.ts`：`TmdbCandidate{poster_url,rating,vote_count,overview,release_date,...}`(35)、`TmdbWorkDetail{poster_url,genre_names,runtime_minutes,...}`(70)、`tmdbService`(143)、`tmdbErrorMessage`(225)、`TMDB_ATTRIBUTION_URL`(28)。

### A5 已存在的 R3 并发产物（其他 agent，18:08–18:14）

- `docs/adr/ADR-0049-rich-content-output-v2.md`（101 行，Proposed）：前缀 `:::otaku-ui-v2 `、spec_versions `[1,2]`、复用 `interactive_ui_version`、内容/布局分离、节点白名单、D4 数据真实性、D6 历史摘要、D8 设置。
- `docs/contracts/rich-content-v2.md`（222 行，Proposed）：wire/限制（48KiB、6 块、深 6、节点 80）、节点模型、安全 allowlist、前端渲染、服务端行为、验收 fixtures。
- `frontend/src/components/rich/types.ts`（390 行）：`RICH_PREFIX`、`RICH_SPEC_VERSION=2`、`RICH_LIMITS`、`RICH_IMAGE_HOSTS`、全部节点 TS 类型、`RichPartItem`/`ValidationResult`/`LeafComponent`。
- `frontend/src/components/rich/preferences.ts`（167 行）：`GENUI_PREF_STORAGE_KEY="nkn:genui:prefs:v1"`(14)、`GenuiPreferences`、`get/set/subscribe/resetGenuiPreferences`、`shouldRenderRichContent`、`resolveCollectionLayout`。
- `docs/frontend-qa/deepseek/v3/fixtures/{rich-positive.json,rich-negative.json,rich-mixed.md}` 已存在；`docs/frontend-qa/deepseek/audit-v2/{run.mjs,cases.tsx}`（18:13）为并行审计脚本，**不要触碰**。
- 尚不存在：`backend/src/harness_core/contracts/rich_output.py`、`frontend/src/components/rich/{schema,parse,validate,layout,registry,parts,components}`、`docs/frontend-qa/deepseek/r3/`（本文件新建）。

## B. 数据流与精确接口（V2 wire → 前后端签名）

### B1 wire（ADR-0048 / 契约 v1）

- 能力：`POST /api/v2/agent/models/capabilities`，body `{"schema_version":"1.0","model":{endpoint,name}}`；部署开启时响应顶层追加 `{"genui":{"spec_versions":[1]}}`；关闭时无该字段。
- 启用：Run 请求 `POST /api/v2/agent/sessions/{session_id}/runs` 顶层可选 `genui:{"spec_version":1}`；`accept_run` 要求键集严格 `{spec_version}`、int 且 ==1；未开启→400 `genui_unavailable`；`ui_selection` 引用存在但无 `genui`→400 `reference_type_unavailable`。
- 输出：assistant 正文中独占行 `:::otaku-ui-v1 ` + 紧凑 JSON `{"specVersion":1,"root":{...}}`；单行 ≤16 KiB、≤6 块、深 ≤6、节点 ≤60、children ≤12、文本 600/标题 160、选项 ≤20、sources ≤6；围栏代码块内/行中前缀不解析。
- 持久化：assistant `TranscriptEntry.interactive_ui_version=1`（schema 15，可空列）；transcript DTO `row["genui"]={"spec_version":1}`；历史投影把协议行替换为确定性摘要，正文原样保留。
- 引用：`ui_selection` target `{message_id, revision_id, block_index, control_id, values[]}`（values 唯一、1..20）；`block_index` 只计校验通过的块；`revision_id` 必须等于来源条目 `source_version`。

### B2 前端签名（渲染链）

```
parseAnswerParts(content: string, enabled: boolean, streaming: boolean): GenuiAnswerPart[]        // parse.ts:105
validateGenuiPayload(payload: unknown): GenuiValidationResult                                      // validate.ts:366
validateGenuiLine(line: string): GenuiValidationResult                                             // validate.ts:417
renderGenuiNode(node: GenuiNode, ctx: GenuiRenderContext, keyPrefix: string): ReactNode            // registry.tsx:242
GenuiAnswerPartsProps { messageId; revisionId; content; enabled; streaming; interactive }          // GenuiParts.tsx:23
buildUiSelectionReferences(params: UiSelectionBuildParams): ComposerReference[]                    // cardState.ts:183
resolveGenuiSupport(model: AgentModelTarget): Promise<GenuiSupport>                                 // genuiCapability.ts:61
ComposerReference = AgentReferenceItem & { id; title?; subtitle? }; toAgentReferences(items)        // references.ts:20/124
```

调用序：`MessageList`（`message.interactiveUi===1`）→ `GenuiAnswerParts` → `parseAnswerParts`（useMemo on content/enabled/streaming）→ 每块 `validateGenuiPayload` → `GenuiBlockCard` → `renderGenuiNode`；文本段交 `Markdown` + `markdownComponents`；交互→`cardState` store→`buildUiSelectionReferences`→`queueComposerReference`/chips→`toAgentReferences` 随消息发送。

### B3 后端签名（启用/注入/持久化/引用/投影）

```
genui_instruction_component() -> InstructionComponent                    # engine.py:6251-6253 注入条件 session.context.genui_spec_version == 1
genui_spec_version_from_run_options(run_options) -> int | None            # service._create_run_command:3110-3141
create_agent_routes(..., genui_enabled: bool = False, ...) -> list[Route] # agent_http_api.py:583-601
_resolve_input_references(identity, request) -> tuple[ResolvedReference]  # UI_SELECTION 需 spec==1
_commit_assistant_turn(..., interactive_ui_version: int | None = None)   # f"{run_id}:assistant"
_resolve_ui_selection(identity, session_id, reference) -> ResolvedReference
project_genui_history_content(content: str) -> str                        # transcript.history_content:221-222
resolve_genui_selection(content, *, block_index, control_id, values) -> GenuiSelectionSnapshot
```

历史恢复链：`GET .../transcript` → 行 `genui.spec_version` → `transcriptAssistantMessage`(`index.tsx:235-237`) → `Message.interactiveUi` → `MessageList` 解析/只读判定；`revisionId=entry.source_version` 供 ui_selection。

## C. 媒体真实数据能力（工具/字段/可用条件/降级）

### C1 MCP 工具与返回字段（`backend/src/otakuneko_backend/mcp/`）

| 工具 | 参数（关键约束） | 返回 payload 字段（媒体卡可用） |
|---|---|---|
| `tmdb_search` | `query` 1..200、`media_type` all/movie/tv、`page` 1..500、`language` zh-CN/en-US | 候选列表：`provider_id,entity_type,external_id,media_type,title,original_title,overview,release_date,poster_url,genre_ids,rating,vote_count`；页 `{source_id,language,page,next_page,items[]}` |
| `tmdb_discover` | `media_type` movie/tv、`country` ^[A-Z]{2}$、`category="variety"`(仅 tv)、`page`、`language` | 同上候选页 |
| `tmdb_get_work` | `media_type`、`external_id` ^[1-9][0-9]{0,31}$、`language` | `provider_id,entity_type,external_id,media_type,title,original_title,overview,release_date,poster_url,genre_ids,genre_names,origin_countries,show_type,runtime_minutes,seasons[]`（**作品详情无 rating**） |
| `tmdb_get_season` | `external_id`,`season_number` 0..1000,`language` | `{...,parent_external_id,season_number,name,overview,air_date,poster_url,episodes[]}` |
| `tmdb_get_episode` | `external_id`,`season_number`,`episode_number` 1..10000,`language` | `{...,season_number,episode_number,name,overview,air_date,runtime_minutes,still_url,rating,vote_count}` |
| `bangumi_api` | `endpoint`(枚举来 `otakuneko_services.bangumi_readonly`)、`params: dict` | Bangumi 原始 dict（字段随 endpoint） |
| `bangumi_reviews` | `subject_id`≥1,`section` comments/reviews,`page` 1..10000,`limit` 1..50,`interest_type` all/wishes/collections/doings/on_hold/dropped | Bangumi 评论/评测原始 dict |

- 归因：TMDB 工具描述固定含 `This product uses the TMDB API but is not endorsed or certified by TMDB.`；错误统一 `{ok:false,error:{code}}`（`authentication_required`/`result_too_large`/`source_disabled` 等），全部 `read_only_hint=True`。
- 可用字段结论：**海报=`poster_url`/`still_url`；评分=`rating`+`vote_count`（候选/集；作品详情无）；简介=`overview`；来源=`provider_id`+`media_type`/`external_id`+TMDB 归因；分类=`genre_names`（作品）/`genre_ids`（候选）；年份=`release_date` 前 4 位**。

### C2 可用条件（配置/鉴权）

- 后端 MCP：`OTAKUNEKO_MCP_TMDB_URL` + `OTAKUNEKO_MCP_INTERNAL_SECRET`（≥32 字节）**必须同时存在**（config 校验 250-260）；`tmdb_read_allowed`（默认 false）与 `tmdb_agent_allowed`（默认 false，必须与前者同时开启否则启动失败）。
- HTTP 路由：`/api/v2/tmdb/{search,discover,works/...}`、`/api/v2/bangumi/{search,subjects/...}`、`/api/v2/catalog/*` 始终注册，但 `_tmdb_service()` 缺失时 fail closed → `source_disabled`；tmdb 响应 `Cache-Control: no-store`；前端经后端代理，**浏览器不持有 TMDB token**。
- 凭证层可复用：`otakuneko_infrastructure/source_credential_store.py`（`SourceCredentialStore.token(source_id)`、AES-256-GCM、`OTAKUNEKO_SOURCE_CREDENTIAL_KEY`）支持用户自配源 token；`provider_registry.py`/`catalog_repository.py` 提供 provider 选择、本地目录/评分/封面批量查询（`list_ratings_batch`、`list_cover_images_batch`、`search_local`）——R3 媒体块不需要新写数据层。
- 降级：无 MCP 配置/工具不可用时，模型没有媒体工具 → v2 指令要求“纯 Markdown 推荐、不生成媒体卡片”；前端对缺失字段渲染占位（不伪造）。已有 `MediaPoster` 的“无封面/加载失败”两态可兜底。

## D. R3 六层落地建议（最小改动 + 新增路径）

| 层 | 现有代码上的最小改动 | 新增路径 |
|---|---|---|
| L1 Intent | `backend/src/harness_core/runtime/engine.py:6251-6253` 加 `elif ... == 2: injected_instructions.append(rich_instruction_component())`；决策表只进指令文本，不新增模型调用/Run | `rich_output.py::build_rich_instruction(spec_version=2)`（component_id `rich-ui-v2`） |
| L2 Data | 不改 MCP 工具/路由；媒体卡只填工具返回字段（C1）；来源标注复用 TMDB 归因 | 无（v2 指令内约束 + 测试 fixture） |
| L3 Protocol | `agent_http_api.py` 3 处：capability `[1,2]`(685-686)、accept 版本∈{1,2}(946-961)、202 可选回显(255-300)；`genui_spec_version_from_run_options` 泛化；`transcript.history_content` 对 `==2` 走富内容摘要；`reference_resolution` 按条目版本分派解析器 | `backend/src/harness_core/contracts/rich_output.py`（新，v1 冻结）+ `backend/tests/harness/contracts/test_rich_output_contract.py` |
| L4 Layout | 纯前端 CSS：Grid 自适应列、Carousel scroll-snap+键盘、SplitView <768 折叠、Row/Stack gap token | `frontend/src/components/rich/layout.tsx`、`rich/styles.css`（或 module.css） |
| L5 Registry | 复用 `RICH_LIMITS`/allowlist 思路；叶子组件的媒体卡直接复用 `MediaPoster` + `MediaPosterCard` 评分样式 + `tmdbPreview.buildTmdbCandidatePreview` 映射；交互节点复用 `genui/cardState.ts` 全部函数 | `frontend/src/components/rich/{schema.ts,validate.ts,parse.ts,registry.tsx,components/*,RichParts.tsx}`；`rich/types.ts`/`preferences.ts` 已存在，需与契约对齐（见 E） |
| L6 Render | `MessageList.tsx` 双分支（`interactiveUi===2→RichParts`，263-270 处）；`useChatStore.Message.interactiveUi?: 1|2`(57)；`index.tsx` 4 处版本判断（237、2112-2114、2305-2307、2334/2348）；`genuiCapability` 返回 max 版本；`GenuiAnswerParts`/`GenuiBlockCard` **不动** | 无新 store；缓存 key 含 message id + sourceVersion |

**v2 复用 vs 新建结论**：复用 v1 的「能力协商 → run_options 持久化 → interactive_ui_version → 历史摘要 → ui_selection 引用 → 流式逐行」骨架与全部前端交互状态；**新建独立前缀/节点表/解析器/渲染器**（`rich_*`），按条目版本双实现并存、互不改写。理由：ADR-0049 已定此路线，且 v1 解析器被历史条目与旧客户端依赖，改它会破坏兼容。

### D-并发冲突清单（R3 必须触碰 / 风险）

- 外部 agent 16:31 已改（当前工作树为准，勿撤回）：`genui_output.py`(untracked)、`message_input.py`、`runtime/engine.py`、`sessions/service.py`、`sessions/reference_resolution.py`；`agent_http_api.py` 更早 modified（含 genui，整文件 dirty）。
- R3 必碰且 dirty 的文件（最小段编辑，避免整文件重排）：`agent_http_api.py`、`engine.py`、`transcript.py`、`reference_resolution.py`、`config.py`(仅若加开关)、`MessageList.tsx`、`index.tsx`、`useChatStore.ts`、`genuiCapability.ts`、`genuiCapability.test.ts`。
- 并发新增中目录：`frontend/src/components/rich/`（types/preferences 18:13 由他人在写）、`docs/contracts/rich-content-v2.md`、`docs/adr/ADR-0049...`、`docs/frontend-qa/deepseek/v3/`、`docs/frontend-qa/deepseek/audit-v2/`。隔离策略：**AUDIT 只读**；实现时新文件独占命名（`rich_*`/`Rich*`），对上述 dirty 文件先 `git diff` 确认现状再小段 edit；不重写 `genui_output.py`、`GenuiParts.tsx`、`GenuiBlockCard.tsx`、`MediaDetailModal.tsx`；不碰 audit-v1/audit-v11/audit-v2 验收文件；不 commit/reset/stash。
- 运行环境：3000 端口有 dev server（pid 31048）；`backend/.pytest_cache`、`backend/pytest-of-<USER>` 权限拒绝（glob/scan 时需排除）。

## E. 风险与未验证项（按优先级）

1. **真实模型遵循率 NOT RUN**（`docs/reports/GenUI-V2.md` §9 明确；离线只有 Scripted Fake）：v2 行 48KiB、节点更多，弱模型可能输出非法 JSON/漏 specVersion/纯文本场景误用卡片。必须用真实 provider 跑 10 场景矩阵并如实披露。
2. **契约 vs 已写前端类型的漂移（须先对齐，否则校验器必然拒绝）**：`docs/contracts/rich-content-v2.md` §3 与 `frontend/src/components/rich/types.ts` 不一致——(a) `Grid` 契约仅 `columns`，types 另有 `columnsTablet/columnsMobile`（严格未知字段→invalid）；(b) `SplitView.ratio` 契约 `"50:50"|"40:60"|"60:40"` vs types `"1:1"|"1:2"|"2:1"`；(c) `Timeline` 契约 `items` vs types `events`；(d) `Chart` 契约 `series[{label,value}]` vs types `labels[]+series[{name?,values[]}]`；(e) `ComparisonTable/DataTable` 契约 `columns[{key,label}]` vs types `columns:string[]`；(f) `MediaItem` 契约 `poster_url/backdrop_url/overview/directors/cast/episodes/status/source_url` vs types `poster/description/actors/recommendation`（且 types 的 `year` 契约有）；(g) types 给 `MediaCollection/MediaDetail` 加 `sources: SourceRef[]`，契约 §3.2 未列（严格校验会拒）。建议：以契约为准改 types，或同步改契约；两端 fixture（`rich-positive/negative.json`）必须与最终字段一致。
3. **指令工具名不一致**：`docs/contracts/rich-content-v2.md` §7 写 `tmdb_work`，真实工具是 `tmdb_get_work`（另有 `tmdb_get_season/tmdb_get_episode`）。指令文本若写错名，模型会调用不存在的工具 → 必须修正为真实名并加契约测试。
4. **图片 host**：契约 allowlist 仅 `image.tmdb.org`/`*.themoviedb.org`/`*.bgm.tv` 等；现有 `MediaPoster` 对 `image.tmdb.org` 失败会回退 `tmdb-image-prod.b-cdn.net`（加载层回退，非数据 URL），复用组件时须确认不把该 CDN 域写进协议数据；同时海报是第三方热链，防盗链/区域不可达→占位（ADR-0049 已声明不做代理）。
5. **历史兼容**：旧客户端（只认 `:::otaku-ui-v1`）遇到 v2 行会把整行 JSON 当 Markdown 显示。必须保证：v1 解析器/通用降级层把 `:::otaku-ui-v2 ` 行渲染为一行可读占位（不显示原始 JSON）；`Message.interactiveUi` 未标记的历史消息走原 Markdown 路径。另：schema 15→旧二进制降级未演练（V2 报告 §9.7）。
6. **202 不回显 genui**：`_view_status` 当前无 `genui` 字段，前端 `accepted.genui?.spec_version ?? fallback` 依赖本地 capability 推断；v2 若在 202 回显需新增字段（小改），否则前端需从协商版本自行携带（现状可工作但契约 DTO 描述不完整）。
7. **性能**：48KiB/块 × 6 的流式解析与重渲染、长历史多块；`MessageList` memo/F1 与 `followScroll`/ResizeObserver 必须保持；解析缓存 key 需 `message id + sourceVersion`，否则历史切换串味。V2 报告 LCP/真实传输 NOT RUN，R3 应补基线对比。
8. **a11y**：Carousel 键盘/焦点、DetailPanel 需 `role=dialog`+Esc+焦点归还、reduced-motion 关动效、深色/390px 布局。V2 仅"截图 9 张"，无屏幕阅读器验证。
9. **安全**：双端校验以服务端为准；文本一律 React 转义、禁 `dangerouslySetInnerHTML`；图片 `referrerpolicy="no-referrer"`；不得因卡片内容授权/执行工具。v2 新增 `Image.url` 与 `source_url` 两个 URL 面，allowlist 需两端同一份常量（当前 types.ts `RICH_IMAGE_HOSTS` 含 `api.bgm.tv`，与契约 §6.1 列一致，但契约另含 `www.themoviedb.org` 等，注意顺序/子域规则一致）。
10. **未验证/待定**：`docs/frontend-qa/deepseek/v3/fixtures/` 与并行 `audit-v2/cases.tsx` 的最终对齐；`rich/types.ts` 的 `import type { ComponentType }` 位于文件中段（可行但建议移至顶部）；`docs/reports/GenUI-V2.md` 的 E2E 债务（fake/mock 两套）在 v2 需新增 `rich.*.spec.ts` 且同样标 NOT RUN。
