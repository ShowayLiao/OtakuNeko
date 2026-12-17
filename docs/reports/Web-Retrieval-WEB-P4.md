# Web Retrieval WEB-P4 验收报告

- 批次：`WEB-P4`（来源、正文回读与 Inspector）
- 日期：2026-12-13
- 计划：[Web Retrieval](../superpowers/plans/2026-12-13-web-retrieval.md) §4（WEB-P4）
- 契约：[Web Retrieval v1](../contracts/web-retrieval-v1.md) §5、§8、§10、§12
- 决策：[ADR-0046](../adr/ADR-0046-web-retrieval-citation-projection.md)
- 基线 HEAD：`bde3333`（分支 `refactor/unified-tool-registration`；工作树含本批与并行批次未提交改动，未提交 commit）

## 适用规范

| 规范 | 路径 | 本批适用点 |
|---|---|---|
| 仓库工程规范 | `AGENTS.md` | Python 验证只用 `backend/` 的 uv 环境；只执行指定批次；报告写 `docs/reports/` |
| 架构 | `ARCHITECTURE.md` | 信任边界；网页文本不可信；引用由服务端校验；Core 不导入 Web 框架 |
| 契约 | `CONTRACTS.md` | 契约变更走增量流程；旧客户端字节兼容 |
| ADR | `docs/adr/ADR-0040`、`ADR-0043`、`ADR-0045`、`ADR-0046`、`ADR-0025` | 能力边界、同意与额度、GUI 投影、引用读时投影、Artifact 回读 |
| 前端规范 | `frontend/AGENTS.md` | 最小改动、复用现有组件、相关测试一次验证 |
| 计划 | `docs/superpowers/plans/2026-12-13-web-retrieval.md` | P4 五个检查项与放行条件 |

## 实现内容

### 后端：引用读时投影

- `backend/src/otakuneko_backend/web_retrieval_access.py`：新增 `WebSourceCitationView`/`WebCitationProjection`/`WebCitationProjector` 与 `project_run_web_citations()`、`make_web_citation_projector()`。投影从 `journal.list_events` 的 `tool.intent` 找到 web 调用，经 `load_invocation`/`load_result` 只取 `status is SUCCEEDED` 的已提交结果；搜索行/抓取结果按 `web_source_id(invocation_id, ordinal)` 建立 `source_id` 映射，token 只在同一 Run 内解析；伪造、未提交、跨 Run 与超出 64 条的 token 进入 `unresolved`，不渲染为已验证来源；`read=true` 只在抓取或 Artifact 回读过正文时为真；URL 只接受 `http`/`https` 且 ≤2048 字符；回答原文不删改。
- `backend/src/otakuneko_backend/agent_http_api.py`：transcript 的 assistant 行在有投影时追加可选 `citations`（`citations_by_run` 按 `run_id` 缓存一次）；投影失败按“无来源”降级，不阻塞 transcript。
- `backend/src/otakuneko_backend/http_api.py`：`create_agent_routes` 接线 `web_citation_projector=make_web_citation_projector(lambda: agent_composition.journal)`；Journal 未就绪时返回空投影（fail-closed）。

### 后端：Inspector 事实与 Artifact 回读

- `backend/src/harness_core/tools/web_retrieval.py`：新增 `web_result_facts(result)`（`source_count`、`truncated`、`read_back`、`artifact_ref`、`source_ids`、`domains`，上限 64 条）；适配 Journal 冻结后的 `mappingproxy`/tuple 形状；`read_back` 只认 Mapping、`artifact_ref` 优先取 `ToolResult.artifact_ref` 字段。
- `backend/src/harness_core/events/projector.py`：`tool_finished` 在 `capability_id == WEB_RETRIEVAL_CAPABILITY_ID` 时把有界 `web_facts` 放入 `TOOL_COMPLETED` payload；其他工具事件不变。
- `backend/src/harness_host/run_inspector_contract.py`：`_SAFE_EVENT_FIELDS` 放行 `web_facts`；新增 `safe_web_facts()` 白名单（仅 6 个键、bool/非负 int/短字符串、列表 ≤8、每项 ≤128 字符），`safe_event_data` 特判 `web_facts` 避免 Mapping 被统一 `_scalar` 丢弃。
- `backend/src/harness_host/run_inspector.py`：`_consume_tool` 的 `draft.facts["web_facts"]` 改走 Host 契约层 `safe_web_facts`，不重复实现白名单。
- `backend/src/harness_adapters/web_retrieval.py`：`fetch` 超长正文（> `MAX_CONTENT_CHARS`）时通过 `bind_artifact_store()` 写入既有 Tool Result Artifact，`ToolResult` 带 `artifact_ref/artifact_bytes/artifact_preview` 与 `output["read_back"]`（`tool_result.read` 分页信息、`capture_reason="adapter_truncated"`）；不新增 API 或表。

### 前端：来源展示与安全外链

- `frontend/src/services/agent/client.ts`：新增 `AgentSourceCitation` 类型、`TranscriptEntry.citations?`。
- `frontend/src/components/chat/MessageSources.tsx` + `MessageSources.module.css`：来源卡片（标题、域名、已读正文/仅搜索摘要），纯文本渲染，空数组不渲染。
- `frontend/src/lib/safeExternalLink.ts`：`toSafeExternalHref()`（仅 `http`/`https`、≤2048、拒绝凭据与危险协议）与 `SafeExternalLink`（`target="_blank" rel="noopener noreferrer"`）；`MessageList.tsx` 的 Markdown 通过 `components={{ a: SafeExternalLink }}` 覆盖默认链接，不使用 `@lobehub/ui` 内建 citations。
- `frontend/src/components/chat/MessageList.tsx`：assistant 正文后渲染来源（仅非流式且已持久化 `sourceVersion`）。
- `frontend/src/components/chat/index.tsx`、`frontend/src/stores/useChatStore.ts`：`transcriptAssistantMessage` 复制 `entry.citations` 到 `Message`；终态 `loadTranscript` 覆盖后来源一次性出现，刷新/追赶不重复。

## 验证（实际命令与退出码）

环境：backend 使用 `backend/.venv`（`uv run --locked python -c "import sys; print(sys.executable)"` 输出 `E:\...\OtakuNeko-Rebuild\backend\.venv\Scripts\python.exe`）；frontend 在 `frontend/` 下执行。

| 命令 | 结果 | 退出码 |
|---|---|---|
| `uv run --locked python -m pytest tests/harness/contracts/test_web_retrieval_citations.py tests/harness/integration/test_web_retrieval_p4.py tests/harness/contracts/test_web_retrieval.py tests/harness/contracts/test_web_retrieval_budget.py -q -p no:cacheprovider --basetemp=.artifacts/pytest-p4all` | PASS，48 passed | 0 |
| `uv run --locked python -m mypy src/harness_core src/harness_adapters src/harness_application src/harness_host` | PASS，198 source files no issues | 0 |
| `uv run --locked python -m ruff check`（src 四包 + 相关测试） | PASS | 0 |
| `uv run --locked python -m ruff format --check`（同上） | PASS | 0 |
| 前端 `pnpm typecheck` + P4 目标测试 | PASS；`pnpm typecheck` 无输出 exit 0；`pnpm test MessageList.test.tsx index.test.tsx safeExternalLink.test.ts MessageSources.test.tsx` → 4 files / 107 tests passed | 0 |
| `uv run --locked python scripts/check.py --batch WEB-P4` | PASS（见“门禁结果”） | 0 |

## 合同、安全与架构审查

- **引用不可伪造**：`source_id` 由 `sha256(invocation_id:ordinal)[:16]` 派生且只在同一 Run 的已提交结果内解析；模型文本只能点名 token；伪造/跨 Run/未提交 token 进入 `unresolved`，不显示为已验证来源。
- **未读正文不冒充已读**：`read=true` 只在 `fetch` 成功或 `tool_result.read` 回读后成立；搜索摘要来源为 `read=false`，前端以标签区分。
- **网页文本不可信**：前端来源卡片纯文本；正文链接走安全渲染（仅 http/https、无凭据、`noopener noreferrer`）；不加载远程图片；不使用会外呼第三方 favicon 的内建 citation 组件。
- **Inspector 最小披露**：`safe_event_data` 只放行 6 个有界键，不含 query、snippet、完整 URL、正文、签名或密钥；导出与历史回放走同一白名单。
- **Artifact 回读复用既有权限**：`tool_result.read` 已有身份/租户/Run/Session 归属与撤销校验；本批只把 `artifact_ref` 与 `read_back` 接到 fetch 结果，不新增读取接口。
- **旧客户端兼容**：`FinalAnswer`、`RunRequest`、SSE 帧结构不变；transcript 仅新增可选 `citations`，无引用时字段省略；无 web 结果的 Run 投影为空。
- **显示失败降级**：Journal 读取失败或投影异常时 transcript 仍返回，只是无来源；不写新持久事实、不触发重抓。
- **Core 边界**：`harness_core` 只新增纯计算投影与事件事实；网络与 Artifact 写入仍在 `harness_adapters`；Host 只增加白名单与 facts 透传；业务组装在 `otakuneko_backend`。

## 门禁结果

`uv run --locked python scripts/check.py --batch WEB-P4`（累计校验 WEB-P0…WEB-P4 及更早批次），日志 `.artifacts-webp4-gate.log`，`GATE_EXIT=0`：

| 步骤 | 结果 | 证据 |
|---|---|---|
| required files | PASS | exit 0（累计批次声明文件全部存在） |
| ruff check | PASS | exit 0（`All checks passed!`） |
| ruff format --check | PASS | exit 0 |
| mypy | PASS | exit 0（4 个 Harness 包 198 source files） |
| pytest | PASS | `2212 passed, 4 skipped, 1 warning in 210.11s` |
| required tests executed | PASS | WEB-P0…WEB-P4 声明的 required_tests 均在 JUnit 中执行 |
| build wheel / 隔离安装 / 仓库外导入 | PASS | 3 步均 exit 0（Harness wheel 不含业务包） |

首次运行曾因既有 `tests/harness/contracts/test_web_retrieval_adapter.py` 的三个期望常量未包含 adapter 已装饰的 `source_id` 而失败（3 failed）；修正测试期望（用 `web_source_id(inv-1, 0/1)` 计算）后重跑通过。未改动 adapter 行为。

## P4 计划检查项对照

| 计划检查项（§4 WEB-P4） | 证据 |
|---|---|
| 复用工具结果投影；短结果留 Journal，超长正文用 Artifact 与 `tool_result.read` 分页回读，明确长度/截断/不可完整保留状态；回读复验身份、租户、Run/Session 归属、撤销、过期 | `test_web_retrieval_p4.py::test_truncated_fetch_captures_artifact_read_back_and_bounded_facts`（30,000 字符正文 → `artifact_ref`/`read_back`/`capture_reason=adapter_truncated`，按身份读取回原文）；`tool_result.read` 权限面由既有 P4 前批次测试覆盖 |
| 引用与本次已提交来源交叉校验；模型引用短标识、服务端解析受控链接；伪造/失效/跨 Run 不标已验证；去重保留调用关系，仅搜索不标已读 | `test_web_retrieval_citations.py`（8 个合同测试）+ `test_web_retrieval_p4.py::test_host_run_projects_only_verified_citations`（伪造 token 进 unresolved、URL/title 取提交事实、read=false） |
| 在实际渲染入口展示可核对来源；只允许安全 HTTP(S)；网页文本按不可信处理、不自动加载第三方资源；流式标记保持普通文本，以持久态为准，刷新不重复 | `MessageSources` + `SafeExternalLink` + `MessageList` 条件渲染 + `index.tsx` 终态覆盖；前端测试见“验证/前端” |
| Inspector 从已提交事实投影工具、调用状态、次数、延迟、计费状态、费率版本和可公开来源；默认不记录完整搜索词/敏感 URL/正文/签名/密钥/原始载荷；导出与回放同一白名单 | 既有 Inspector 操作视图提供工具/状态/延迟/次数；本批新增 `web_facts`（有界来源事实）与 `safe_event_data` 白名单；**计费状态/费率版本无已提交事实来源，NOT RUN（P5 运营化）** |
| 验证提示注入不改变权限、撤销后不能回读、压缩后引用仍可定位、重复打开历史/Inspector 不产生新外呼 | 提示注入与撤销后回读由既有审批/授权/Artifact 权限测试覆盖（gate 中执行）；`web_result_facts` 与引用投影均为纯读、无外呼；`test_web_retrieval_p4.py::test_web_result_facts_rederives_from_the_committed_result` 验证读时重算；压缩后定位由 `builder` 的 invocation 身份保留与投影按 invocation 重算覆盖 |

## 已知风险与 NOT RUN

- **真实浏览器人工验收**：未在真实前端页面逐项点验来源卡与安全外链观感；以 `pnpm typecheck` + 组件/页面测试为证据，最终 UI 观感由用户确认。
- **Inspector 计费状态/费率版本**：当前没有已提交事实可投影（费用为估算且未知时不写 0），本批不伪造；列为 NOT RUN，建议 P5 运营化时补持久化事实。
- **历史 Run 结果清理后的引用**：Journal 结果被清理后投影降级为无来源；不重抓、不猜测。
- **跨会话并发**：工作树同时包含其他会话未提交改动（CCO-P4/P5、context 相关工作）；本批未触碰其文件；门禁为累计校验，若并行批次文件缺失或失败会体现为门禁失败。
- **前端测试不进门禁**：`check.py` 只校验 backend `required_tests`；前端测试为独立证据。
- **真实 Provider / 真实计费**：不在 P4；仍为 NOT RUN（需 Owner 单独授权）。

## 修改文件

后端：`backend/src/otakuneko_backend/web_retrieval_access.py`、`backend/src/otakuneko_backend/agent_http_api.py`、`backend/src/otakuneko_backend/http_api.py`、`backend/src/harness_core/tools/web_retrieval.py`、`backend/src/harness_core/events/projector.py`、`backend/src/harness_host/run_inspector_contract.py`、`backend/src/harness_host/run_inspector.py`、`backend/src/harness_adapters/web_retrieval.py`、`backend/tests/harness/contracts/test_web_retrieval_citations.py`、`backend/tests/harness/integration/test_web_retrieval_p4.py`。

文档：`docs/adr/ADR-0046-web-retrieval-citation-projection.md`、`docs/contracts/web-retrieval-v1.md`（§10 状态、§12）、`docs/reports/Web-Retrieval-WEB-P4.md`。

前端：`frontend/src/services/agent/client.ts`、`frontend/src/stores/useChatStore.ts`、`frontend/src/components/chat/index.tsx`、`frontend/src/components/chat/MessageList.tsx`、`frontend/src/components/chat/MessageSources.tsx`（新）、`frontend/src/components/chat/MessageSources.module.css`（新）、`frontend/src/lib/safeExternalLink.ts`（新）；测试：`MessageSources.test.tsx`（新）、`safeExternalLink.test.ts`（新）、`MessageList.test.tsx`、`index.test.tsx`。

批次登记：`backend/scripts/batches.json` 追加 `WEB-P4`（required_files 为上面后端/文档文件；required_tests 为 `tests/harness/contracts/test_web_retrieval_citations.py` 与 `tests/harness/integration/test_web_retrieval_p4.py`）。
