# MediaAssist 内嵌 AI 能力实施报告

> 日期：2026-11-29
> 范围：媒体详情页 AI 能力的三种调用模式划分、服务端 Infer 用途扩展、简介翻译与偏好分析内嵌、前端共享 AI 调用基础设施。
> 前置：`docs/superpowers/plans/2026-11-29-agent-inference-and-tasks.md`（Infer/Tasks 入口）已实施并验收；本报告只覆盖其上的增量。

## 1. 规范依据

- `ARCHITECTURE.md`：依赖由外向内；`harness_core` 不导入 Web 框架、ORM、厂商 SDK、adapters 或业务包；新增「AI 能力的三类应用层调用模式（2026-11-29 固化）」。
- `CONTRACTS.md` §1.3（Model Gateway、`build_inference` 调用作用域）、§8.2（Task Query）、§8.5/§8.8（授权复验）、§8.9（服务端版本化用途：快速推理与独立工具任务）。
- `docs/adr/ADR-0001.md`、`docs/adr/ADR-0019-unified-runtime-task-query-and-context.md`、`docs/adr/ADR-0011-frontend-held-credentials-byok.md`（BYOK 凭据寿命）。
- `docs/compatibility/frontend-protocol.md` §3.2（快速推理/工具任务 HTTP 形状）。
- `frontend/AGENTS.md`（前端轻量验证流程）。

## 2. 设计结论（已经用户确认）

1. **AI 能力分三种应用层调用模式，共用同一基础设施**：Infer（固定目的、单次模型调用、无工具探索、无聊天记录、页面内嵌）、Tasks（可多轮、按任务声明工具、后台生命周期、输出按任务定义）、Agent Run（通用对话、动态工具、产生聊天记录）。Tasks 复用 Harness Runtime，不引入第三套执行内核；确定性业务流程优先使用有明确契约的 Infer。
2. **服务端用途注册**：通用引擎（`AssistPurpose`/`AssistPurposeRegistry`/`AssistInferenceService`/HTTP 入口）保留在 `harness_application`，具体业务的固定指令、输出 schema、来源与预算注册在应用层 `otakuneko_backend/assist_purposes.py`。
3. **偏好分析扩源但仍单次推理**：当前作品资料、用户主动偏好、高分正向样本、低分/弃看负向样本、收藏统计、Personal 偏好摘要、代表性个人评价；服务端确定性筛选，无工具探索；输出结构化并禁止百分制。
4. **翻译内嵌且不静默截断**：按原文长度动态计算输出预算；来源被上下文预算截断时输出显式 `truncated:true`；第一版前端组件生命周期缓存，服务端持久化缓存边界保留在设计上、v1 不实现。
5. **幂等重放复用原效果**：同键同摘要且已成功时直接返回原 `invocation_id` 与 `output`（不再次调用 Provider）；派发中返回 `409 idempotency_in_progress`；已失败返回原安全错误码。
6. **信任标签**：媒体资料为 `authorized_data`，用户偏好/个人评价/收藏备注为 `untrusted_data`，均不得当作服务端指令。
7. **取消与费用语义**：关闭弹窗只中止 HTTP 等待，已派发的服务端推理仍完成并记账；显式重新生成使用新的 `Idempotency-Key`，不因客户端断开自动重试或丢弃计费事实。

## 3. 主要变更

### 3.1 后端

| 文件 | 变更 |
|---|---|
| `backend/src/harness_application/assist.py` | 通用推理引擎：`AssistPurpose` 增加 `allows_style`/`default_user_text`/`response_schema`/`output_validator`/`dynamic_output_tokens`/`flag_source_truncation`/`run_budget`；新增 `AssistPurposeRegistry` 与硬上限（deadline ≤120 s、单次输出 ≤2048 tokens）；`infer` 改为 `source_loader` 组装来源；重放复用原结果；动态输出预算；`latency_ms` 持久化；工具任务预算来自用途配置。 |
| `backend/src/otakuneko_backend/assist_purposes.py`（新） | 业务用途注册：`media.review.generate`、`media.description.translate`、`media.preferences.analyze`、`media.summary.gather`；媒体资料投影、来源片段构造（媒体/偏好/样本/统计/评价）、偏好输出 schema 与校验、`looks_chinese` 启发式、有界序列化。 |
| `backend/src/otakuneko_backend/agent_assist_api.py` | `create_assist_routes` 改为接收 `purposes` 注册表与 `sources` 组装器；按用途校验 `style`；保留 8 KiB、模型目标目录、凭据、思考档位与幂等校验。 |
| `backend/src/otakuneko_backend/http_api.py` | 新增 `assist_sources`：受信 actor 读取 Catalog 媒体详情、Library 收藏样本与 Personal 偏好；按用途返回媒体片段或偏好分析片段集合；路由注册传入用途注册表。 |
| `backend/src/otakuneko_backend/browser_agent.py`、`assist_tasks.py`、`assist_store.py` | 业务常量/用途导入迁移；工具守卫按能力集合作用；调用日志新增 `latency_ms` 列并兼容旧数据库。 |
| `backend/tests/backend/integration/test_agent_assist_api.py` | 13 个测试：成功推理与日志最小化、非法请求前置拒绝、重放与冲突、进行中/失败重放、翻译（动态预算/截断标记/拒绝 `style`）、偏好分析（来源标签与结构化输出、非法结构）、启动修复、`build_inference` 契约、中文启发式、用途长度限制与点评输出预算。 |
| `backend/tests/backend/integration/test_agent_assist_tasks.py` | 7 个测试：真实 loopback Media MCP 端到端、冻结 `media_id` 守卫、重复提交单 Run、归属 404、重启未派发拒绝、绑定未起跑 Run 的安全结清、Profile 注册。 |

### 3.2 契约与协议文档

- `ARCHITECTURE.md`：新增「AI 能力的三类应用层调用模式（2026-11-29 固化）」，把 Infer / Tasks / Agent Run 的边界与共用基础设施写为架构原则。
- `CONTRACTS.md` §8.9：新增翻译/偏好用途、用途注册位置与硬上限、动态输出预算、重放语义、取消与费用语义、`latency_ms`、来源信任标签。
- `docs/compatibility/frontend-protocol.md` §3.2：新增用途及请求/输出形状、`style` 允许规则、重放 `200`/`409 idempotency_in_progress`、`truncated` 标记。

### 3.3 前端

| 文件 | 变更 |
|---|---|
| `frontend/src/services/agent/modelTarget.ts`（新） | 全站共享模型目标解析器：解析模型/凭据/思考档位，排除聊天专用参数，统一错误文案。 |
| `frontend/src/services/agent/assist.ts` | 通用 `inferPurpose` + 点评/翻译/偏好三个类型化方法；任务提交/查询保留；单次尝试、不自动重试；重放 200 视为成功、`409 idempotency_in_progress` 暴露 `invocationId`。 |
| `frontend/src/services/v2/http.ts` | `ApiError.details` 增量字段（向后兼容）。 |
| `frontend/src/features/MediaAssist/MediaAssistResultPanel.tsx`（新） | 统一内嵌结果面板：加载/错误/成功、重试、关闭。 |
| `frontend/src/features/MediaAssist/MediaDescriptionTranslation.tsx`（新） | 简介内嵌「翻译为中文」：显示原文/译文切换不重复调用、组件生命周期缓存、截断提示、中文启发式隐藏按钮。 |
| `frontend/src/features/MediaAssist/index.tsx` | 作品点评/偏好分析内嵌面板（各自状态、保留结果、同一时刻仅一个面板）；相似推荐/AI 讨论仍走聊天；补齐聊天引用的真实评分与类型；关闭弹窗/切换作品中止请求并做陈旧结果隔离。 |
| `frontend/src/features/MediaAssist/assistError.ts`（新）、`MediaDetailModal.tsx`、`ExpandableText.tsx`（新）、`globals.css` | 错误文案、翻译接入、简介展开、样式。 |

### 3.4 2026-11-29 后续修复：输出长度约束

真机使用中发现作品点评面板返回「模型输出被截断，请重试。」。根因是点评用途只预留 512 输出 tokens，正常长度的点评草稿触发 Provider `finish_reason=LENGTH`，服务端按契约映射为 `model_output_truncated`。修复：

- `media.review.generate` 输出预留 512 → 1536 tokens（低于单次调用硬上限 2048），并在固定指令中要求点评正文 ≤400 字。
- `media.description.translate` 固定指令补充「译文与原文长度相当、不扩写不省略、原文已是中文时原样保留、≤4000 字」，用途输出上限提高到 2048 tokens。
- `media.preferences.analyze` 固定指令补充 summary ≤300 字、两类列表各 ≤5 条且每条 ≤60 字，输出上限提高到 2048 tokens。
- 同步更新 `CONTRACTS.md` §8.9、`docs/compatibility/frontend-protocol.md` §3.2 与本报告；受影响测试断言改为跟随用途配置（`MEDIA_REVIEW_GENERATE.max_output_tokens`），不硬编码 512。

### 3.5 2026-11-29 后续修复：推理 token 挤占输出预算

偏好分析面板随后仍返回「模型输出被截断，请重试。」。读取开发数据 `agent-assist.sqlite3` 的调用记录发现：两次 `media.preferences.analyze` 均 `status=failed, safe_error_code=model_output_truncated`，模型为 `deepseek-flash`；同日成功调用（`media.review.generate`、`media.description.translate`）的 `usage_json` 显示 Provider 返回了 `reasoning_tokens`（如 `output_tokens=663, reasoning_tokens=525`；`output_tokens=688, reasoning_tokens=564`）。推理型 Provider 的隐藏思考 token 与正文共享同一输出预算，1024 tokens 在结构化 JSON 加思考过程时被耗尽。修复：

- 通用引擎 `_output_reserve` 对动态预算追加固定推理余量 `ASSIST_OUTPUT_REASONING_HEADROOM_TOKENS = 512`。
- 用途预算：`media.review.generate` 1536、`media.description.translate` 2048、`media.preferences.analyze` 2048（均 ≤ 单次调用硬上限 2048）。
- `CONTRACTS.md` §8.9、`docs/compatibility/frontend-protocol.md` §3.2 同步说明 reasoning tokens 计入输出预算。

### 3.6 2026-11-29 后续修复：固定用途关闭推理档位

偏好分析在提高到 2048 输出预算后仍出现截断（调用记录 `latency_ms=13432`、`model_output_truncated`）。`deepseek-flash` 的隐藏思考 token 与正文共享输出预算，推理越复杂思考越长，仅提高预算无法稳定收敛。修复：

- `AssistPurpose` 新增 `reasoning_default` 字段；固定在快速推理用途上，服务端据此覆盖请求中的 `reasoning`，`OFF` 会映射为 Provider 的 `thinking: disabled`。
- `media.review.generate`、`media.description.translate`、`media.preferences.analyze` 固定为 `ReasoningSelection.OFF`；固定指令追加「不要输出思考过程、解释性文字或 Markdown 代码块」。
- 同步更新 `CONTRACTS.md` §8.9 与 `docs/compatibility/frontend-protocol.md` §3.2；测试断言用途档位与请求中的 `request.reasoning.mode is ReasoningMode.DISABLED`。

## 4. 验证

全部在本机执行；后端在 `backend/` 下使用锁定 `uv` 环境，前端在仓库根执行。命令与退出码如下。

| 命令 | 结果 |
|---|---|
| `cd backend; uv sync --locked --extra business-mcp` | PASS（exit 0） |
| `uv run --locked --extra business-mcp python -m pytest <计划 10 文件集合> -q -p no:cacheprovider --basetemp .artifacts/...` | PASS（exit 0）：`71 passed, 1 warning in 36.45s` |
| `uv run --locked --extra business-mcp python -m pytest tests/backend/integration/test_agent_assist_api.py -q ...` | PASS（exit 0）：`13 passed` |
| `uv run --locked --extra business-mcp python -m pytest tests/backend/integration/test_agent_assist_tasks.py -q ...` | PASS（exit 0）：`7 passed` |
| `uv run --locked --extra business-mcp python -m pytest tests/backend/integration/test_agent_assist_api.py tests/backend/integration/test_agent_assist_tasks.py -q ...`（2026-11-29 输出长度修复后） | PASS（exit 0）：`20 passed, 1 warning in 9.68s` |
| `uv run --locked --extra business-mcp python -m pytest tests/backend/integration/test_agent_assist_api.py tests/backend/integration/test_agent_assist_tasks.py -q ...`（2026-11-29 推理 token 预算修复后） | PASS（exit 0）：`20 passed, 1 warning in 9.77s` |
| `uv run --locked --extra business-mcp python -m pytest tests/backend/integration/test_agent_assist_api.py tests/backend/integration/test_agent_assist_tasks.py -q ...`（2026-11-29 固定推理档位 OFF 后） | PASS（exit 0）：`20 passed, 1 warning in 9.87s` |
| `uv run --locked --extra business-mcp python -m ruff check src/otakuneko_backend/assist_purposes.py src/harness_application/assist.py src/otakuneko_backend/agent_assist_api.py tests/backend/integration/test_agent_assist_api.py` | PASS（exit 0）：`All checks passed!` |
| `uv run --locked --extra business-mcp python -m ruff check src/harness_core/context src/harness_core/runtime src/harness_application src/otakuneko_backend` | PASS（exit 0）：`All checks passed!` |
| `uv run --locked --extra business-mcp python -m mypy src` | FAIL（exit 1）：`Found 23 errors in 9 files`，**全部为本次未触碰的既有文件**（`otakuneko_infrastructure/*`、`otakuneko_services/business_jobs.py` 等），本次新增/修改模块无错误；与上一份报告基线一致。 |
| `pnpm --dir frontend exec vitest run <7 个测试文件>` | PASS（exit 0）：`7 files / 110 tests passed` |
| `pnpm --dir frontend typecheck` | PASS（exit 0） |
| `pnpm --dir frontend exec vitest run src/components/media/MediaDetailModal.test.tsx` | PASS（exit 0）：`8 tests passed` |

环境说明：

- 默认 `uv` 缓存目录在受限沙盒下不可写（`os error 5`），验证时设置 `UV_CACHE_DIR=backend/.artifacts/uv-cache`；这只是环境变量，不改变代码。
- 前端 Vitest 在 Windows 沙盒下启动时 `spawn EPERM`（vite 配置与 forks pool），验证时使用临时 `NODE_OPTIONS` 预载 shim（`realpathSync.native` 抛 EISDIR、给 vitest 追加 `--pool=threads`），验证后删除；**`typecheck` 不能带该 shim**（会影响 tsc 解析），需单独在干净环境执行，本报告即如此记录。
- 未调用真实收费模型、生产数据库或网络写接口；所有后端测试使用 Scripted Fake Model、temp SQLite 与本地 loopback Media MCP。

## 5. 已知风险与限制

1. **官方中文简介判定为启发式**（`looks_chinese`：无假名 + 汉字/字母比例），没有提供方语言元数据；误判时用户仍可点「翻译为中文」。
2. **翻译缓存只在组件挂载期**；关闭弹窗后重新打开会再次调用模型。服务端派生数据缓存的键设计与失效边界未实现，留作后续。
3. **偏好分析依赖现有数据量**：个人评价/收藏样本不足时 `evidence_sufficiency` 应为 `insufficient`，服务端不做补齐或虚构证据。
4. **内嵌 AI 需要用户已配置聊天模型与 BYOK**；本地 `http://localhost` 开发下凭据通道要求安全传输，可能返回 `403 secure_transport_required`。
5. **前端 `assist.ts` 的任务方法签名已调整**（`submitMediaSummaryTask(mediaId, options)` / `getMediaSummaryTask(taskId, options)`），仅其自身测试使用；未提供旧签名兼容层。
6. **mypy 仍有既有基线错误**，本次未扩大范围修复；`mypy` 全仓门禁不能作为本次 PASS 依据，只能说明本次模块无新增错误。
7. **未提交 Git**：按仓库约定只报告验证结果，不自动 commit。

## 6. 后续建议

1. 真实模型对比：使用同一模型与输入/输出预算，测量点评/翻译/偏好分析的端到端延迟与 token 成本，与 Fake Model 编排数据区分。
2. 服务端翻译缓存：按 `media_id + 原文摘要 + 来源 + 目标语言 + 策略版本` 建派生数据表，并定义可见性与模型配置变化时的失效规则。
3. P5/P6 收尾：相似推荐接入统一结构化引用与导航；移动端布局、请求竞态、用量统计的体验验收。
4. 若需要把点评/偏好分析结果持久化或可分享，再引入应用侧业务存储；当前不引入，避免无使用者的抽象。
