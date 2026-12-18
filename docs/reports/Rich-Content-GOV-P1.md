# 富内容协议 P0 治理与 P1 单一 Schema 实施报告

- 日期：2026-12-14
- 范围：实施指南的 **P0（治理与冻结）+ P1（单一 Schema 真源、双端生成、差分门禁）**；P2–P6 未开始。
- 状态：**本地定向验证 PASS；全仓统一门禁、真实模型矩阵、浏览器 E2E、独立审计 NOT RUN**。未提交 commit。
- 指南：[2026-12-14-rich-content-evolution-guide.md](../superpowers/plans/2026-12-14-rich-content-evolution-guide.md)

## 1. P0 交付

| 项 | 结果 |
|---|---|
| 协议 Owner / DRI | 契约与 ADR 记录：Owner = 项目 Owner（本会话用户），执行 DRI = lead；独立隐私/安全审计明确 NOT RUN（当前为自查） |
| v2.0 冻结 | [rich-content-v2.md](../contracts/rich-content-v2.md) 与 [ADR-0049](../adr/ADR-0049-rich-content-output-v2.md) 状态改为 **Accepted 2.0（2026-12-14）** |
| v1 策略 | v1 进入只读、仅安全修复；活跃客户端均协商 v2 后停止新 Run 产生 v1。建议保留窗口：至少 2 个稳定版本且不少于 6 个月；删除读取器前需历史迁移或接受可读降级 |
| 跨端矩阵 | 新增 [rich-content-compatibility-matrix.md](../contracts/rich-content-compatibility-matrix.md)：v1/v2/v3 × 客户端/后端、历史消息、开关关闭、未协商字段、未知节点与发布门禁 |
| 变更记录 | 契约 §11 记录冻结、不兼容变更升 v3、兼容扩展规则、v1 窗口与本次变更 |

## 2. P1 交付

### 2.1 单一来源

- 新增 [`docs/contracts/rich-content-v2.schema.json`](../contracts/rich-content-v2.schema.json)：协议版本、节点/分组/字段表、MediaItem、子对象、枚举、长度、正则、URL host 的唯一来源。
- 新增 `backend/scripts/generate_rich_schema.py`：
  - 默认写入 `backend/src/harness_core/contracts/rich_schema_generated.py` 与 `frontend/src/components/rich/schema.generated.ts`；
  - `--check` 只比较、不写入，源变更但产物未更新时 exit 1；
  - 生成 Python 文件带 `# fmt: off`，Ruff format 稳定；生成内容不含时间戳，可复现。
- 后端 `rich_output.py` 改为从生成模块导入全部节点/字段/枚举/限制/正则常量；前端 `schema.ts`/`types.ts` 改为从 `schema.generated.ts` 导入并 re-export。手写文件不再重复声明这些值。

### 2.2 已收敛的双端漂移

| 项 | 收敛前 | 收敛后（canonical） |
|---|---|---|
| `Heading.text` | 前端 600 / 后端 160 | 160（契约值） |
| `MediaItem.overview` | 前端 600 / 后端 1000 | 1000 |
| `MediaItem.status` | 前端 32 / 后端 40 | 40 |
| `genres[]` 单项 | 前端 24 / 后端 40 | 40 |
| `cast` 项数 | 前端 12 / 后端 10 | 10（directors 仍 10） |
| 文本 HTML 标签 | 后端拒绝 / 前端接受并转义渲染 | 双端拒绝（`field_invalid`） |
| 控制字符（含 Tab/换行） | 后端拒绝 / 前端放行部分 | 双端拒绝（`field_invalid`） |
| 通用节点 `id` | 前端接受 / 后端拒绝 | 双端接受并保留；`ChoiceGroup`/`DatePicker` 的 `id` 仍是控件身份 |
| `Button.variant` | 前端接受 / 后端拒绝 | 双端接受并保留 `"primary"\|"default"` |
| 多 Button 引用同一控件 | 前端 `field_invalid` / 后端 `source_invalid` | 双端 `source_invalid` |
| `provider_id` | 后端 `VALUE_PATTERN` / 前端可见 ASCII | 双端可见 ASCII（`^[\x21-\x7e]{1,64}$`） |
| `rating.source` | 后端可缺省 / 前端必填 | 双端必填（`field_required`） |
| 空可选数组 / 空 `defaultValue` | 多处最小项数不一致 | 双端允许 0 项，规范化时保留或省略规则一致 |

行为影响：前端会拒绝此前“后端已判无效、前端仍显示”的 HTML/控制字符块，行为与历史投影一致；后端会拒绝缺失 `rating.source` 或含非可见 ASCII `provider_id` 的块，这些块此前前端也已拒绝。`id` 与 `variant` 是新增的可选接受项，不改变既有合法输出。

### 2.3 差分门禁

- 新增 [`docs/contracts/rich-content-v2.corpus.json`](../contracts/rich-content-v2.corpus.json)：**27** 个共享用例，覆盖规范输出、简写归一化、空数组、来源推导、节点 id、Button variant、边界/非法值、尾随字符、截断 JSON。
- 后端新增 `tests/harness/contracts/test_rich_schema_contract.py`：
  - 逐例断言 `ok`、错误码与规范化根对象；
  - 子进程执行生成器 `--check`，防止源与产物漂移；
  - 固定边界：Heading 160/161、overview 1000/1001、status 40/41、genre 40/41、cast 10/11、Button variant、可见 ASCII provider_id、rating.source 必填。
- 前端新增 `schema.contract.test.ts`：读取同一语料，逐例断言相同 `ok`/错误码/规范化对象，并固定上述边界与生成限制值。
- 既有 fixtures 保留：正例 **13**、负例 **19**，双端继续通过。

## 3. 修改文件

- 规范/契约/ADR：
  - `docs/contracts/rich-content-v2.schema.json`（新）
  - `docs/contracts/rich-content-v2.corpus.json`（新）
  - `docs/contracts/rich-content-compatibility-matrix.md`（新）
  - `docs/contracts/rich-content-v2.md`（Accepted 2.0、节点 id/variant、边界、§9 门禁、§11 治理）
  - `docs/adr/ADR-0049-rich-content-output-v2.md`（Accepted、治理与冻结）
- 后端：
  - `backend/scripts/generate_rich_schema.py`（新）
  - `backend/src/harness_core/contracts/rich_schema_generated.py`（生成）
  - `backend/src/harness_core/contracts/rich_output.py`（读取生成常量；节点 id/variant；边界常量替换；rating.source 必填；provider_id pattern）
  - `backend/tests/harness/contracts/test_rich_schema_contract.py`（新）
- 前端：
  - `frontend/src/components/rich/schema.generated.ts`（生成）
  - `frontend/src/components/rich/schema.ts`（改为生成物 + 握手/错误标签）
  - `frontend/src/components/rich/types.ts`（错误码/限制来自生成物）
  - `frontend/src/components/rich/validate.ts`（HTML 拒绝、cast 10、多 Button 错误码 `source_invalid`）
  - `frontend/src/components/rich/schema.contract.test.ts`（新）
- 指南状态更新：`docs/superpowers/plans/2026-12-14-rich-content-evolution-guide.md`

## 4. 实际验证（最终工作树）

| 检查 | 命令 | 退出码 | 结果 |
|---|---|---|---|
| 生成物同步 | `backend/`：`uv run --locked python scripts/generate_rich_schema.py --check` | 0 | `generated rich schema is in sync` |
| 后端富内容核心 | `uv run --locked python -m pytest tests/harness/contracts/test_rich_output_contract.py tests/harness/contracts/test_rich_schema_contract.py tests/harness/integration/test_rich_output_integration.py -q --basetemp .artifacts/tmp/rich-gov-final -p no:cacheprovider` | 0 | **110 passed** |
| 后端富内容 + GenUI 累计回归 | 上述 3 个 + `test_genui_output_contract`、`test_structured_message_input_ui_selection`、`test_genui_instruction_injection`、`test_genui_reference_resolution`、`test_genui_persistence`、`test_http_genui` | 0 | **193 passed**（1 条既存 starlette deprecation warning） |
| 后端 Ruff format | `uv run --locked python -m ruff format --check`（rich_output、generated、generator、新测试） | 0 | 4 files already formatted |
| 后端 Ruff lint | `uv run --locked python -m ruff check`（同上） | 0 | All checks passed |
| 后端 mypy | `uv run --locked python -m mypy src/harness_core/contracts/rich_output.py src/harness_core/contracts/rich_schema_generated.py` | 0 | Success: no issues found |
| 前端富内容回归 | `frontend/`：`node node_modules/vitest/vitest.mjs run src/components/rich src/components/chat/MessageList.rich.test.tsx --maxWorkers=2` | 0 | **6 files / 137 tests passed**（`schema.contract.test.ts` 32） |
| 前端类型 | `node node_modules/typescript/bin/tsc --noEmit --incremental false` | 0 | 无错误 |
| 前端 lint | `node node_modules/eslint/bin/eslint.js`（schema/generated/types/validate/contract test） | 0 | 无输出/无错误 |
| JSON 有效性 | Node `JSON.parse` schema/corpus/fixtures | 0 | 4 个文件均通过 |
| 空白检查 | 修改文件尾随空白扫描 | — | 无 |

## 5. 未验证事项与风险

1. **全仓统一门禁未运行**：未执行 `backend/scripts/check.py`（需指定 Batch；本次未登记正式 Batch）、全量前端 vitest/`next build`、E2E。
2. **真实模型遵循率 NOT RUN**：本次只验证结构与双端一致性；模型是否仍输出未覆盖形态需真实会话/矩阵复测。
3. **行为收紧**：前端拒绝 HTML/控制字符、后端要求 `rating.source` 与可见 ASCII `provider_id`，会使少数此前“前端显示但后端已拒绝”或“后端接受但前端已拒绝”的块统一降级；这是有意的防漂移，需在真实历史中抽查影响面。
4. **生成器与规则清单**：生成的是纯数据（节点/字段/枚举/限制/正则）；`Button.sources` 唯一性、日期范围、归一化优先级等跨字段规则仍手写，尚未纳入生成。
5. **P1-6 未全量替换**：基础结构校验仍是手写实现，只是常量/字段表改为生成；尚未切到生成式校验器。
6. **独立审计 NOT RUN**：隐私/安全审查目前为执行者自查。

## 6. 回滚

- 生成器/生成物可独立回退：恢复手写常量版本并删除 `schema.generated.*` 即可；无数据迁移。
- 节点 `id`/`Button.variant` 是可选接受项，回退后历史消息可能降级但不会泄漏原文。
- 契约/ADR 状态回退需 Owner 同意；已提交的历史消息正文未改动。

## 7. 下一步建议

1. 先做 **P4 流式性能**（增量解析 + 稳定块引用 + 压力基准），风险低且收益直接。
2. 或按指南先做 **P2A 隐私止血**（私人备注少复制、Debug Capture 脱敏），再做 P2B 删除编排。
3. P1 后续：把跨字段规则清单化并加入生成式校验评估；为生成器增加 CI 任务（当前由 pytest 子进程覆盖）。
4. 用真实模型矩阵复测新增收紧项（HTML/控制字符、rating.source、provider_id）对遵循率的影响。

## 8. 追加修复：长回答被 6000 字符事件投影截断（2026-12-14）

### 现象与证据

用户截图中的第 ⑥ 块（SplitView/ProcessSteps/Timeline/ChoiceGroup/DatePicker/Button）显示“无法显示”。只读定位结果：

- 对应 assistant transcript 条目长度恰为 **6000** 字符，最后一个协议行在 `{"title":"检索",` 处中断。
- 该 Run 的 `model.completed` 为 `finish_reason=stop`，`max_tokens=200000`，不是模型输出上限。
- Debug Capture 中同一 Run 的完整 `final_content` 为 **7508** 字符；用当前校验器检查其 6 个协议行，**6/6 全部 `ok=true`**。
- 根因：`EventProjector` 把 `run.completed` 的 `final_answer` 限制为 `MAX_FINAL_ANSWER_EVENT_CHARS = 6000`（安全事件投影），而 Runtime 又把该**截断后的事件字段**写回 `FinalAnswer` 持久化。于是所有超过 6000 字符的回答都被永久截断，后续富内容块必然损坏。

### 修复

- `harness_core/runtime/engine.py`：不再用事件投影覆盖 `FinalAnswer`。事件仍保留 6000 字符安全截断与 `final_answer_truncated` 标记；Journal、`RunOutcome`、Transcript 使用完整 `FinalAnswer`。
- `test_batch10_fault_matrix.py`：更新为“事件截断、权威答案完整、Journal 与 outcome 一致”。
- `test_rich_output_integration.py`：新增长回答回归——6600+ 字符正文后接富内容块，断言 outcome/journal/transcript 均完整且块可解析。

### 验证

| 检查 | 命令 | 退出码 | 结果 |
|---|---|---|---|
| 长回答 + 故障矩阵 | `pytest tests/harness/integration/test_rich_output_integration.py tests/harness/integration/test_batch10_fault_matrix.py` | 0 | **13 passed** |
| 运行时/Journal/Session 相关 | `pytest tests/harness/contracts/test_batch02_ports.py tests/harness/contracts/test_batch04_journal.py tests/harness/integration/test_transcript_outbox.py tests/harness/integration/test_batch04_session_restart.py tests/harness/acceptance/test_batch02_vertical_slice.py` | 0 | **58 passed** |
| 富内容 + GenUI 累计 | 富内容契约/差分/集成 + GenUI 契约/注入/持久化/引用 | 0 | **173 passed** |
| Ruff format/lint、mypy | `ruff format/check`、`mypy src/harness_core/runtime/engine.py` | 0 | 通过 |

### 已知影响

- **新 Run**：超过 6000 字符的回答不再被截断，富内容块可完整渲染。
- **已截断的旧消息**：持久化时完整文本已丢失，代码无法自动恢复；需要用户重新生成/重试该回答。该 Run 的完整内容仍可能在 Debug Capture 中，但不在本次自动修复范围内，也不应通过改写 append-only Journal/Transcript 来“修复”历史。
- 事件消费者仍会看到 6000 字符截断与 `final_answer_truncated=true`；聊天正文不再依赖该事件字段。

## 9. 追加修复：Timeline / ProcessSteps 字符串条目（2026-12-14）

### 现象与定位

修复 6000 字符截断后，新回答 `run-64658d3c…:assistant` 已完整保存（9,728 字符、6 个块），但第 1 块仍降级：

- 后端错误：`root.children[8].items[0] must be an object`。
- 实际形态：`Timeline.items` 与 `ProcessSteps.steps` 被模型写成字符串数组（如 `"2001-07-20 · 《千与千寻》日本上映"`），其余节点都合法。
- 这不是截断、URL、敏感内容或渲染组件问题，而是同一类“合理简写未归一化”。

### 修复

- 后端 `_validate_timeline` / `_validate_process_steps`：字符串条目确定性归一化为 `{title}`；对象条目规则不变，非法类型仍拒绝。
- 前端 `Timeline` / `ProcessSteps` walker 同步同样归一化。
- canonical schema 的指令版本升到 `rich-ui-v2` **component version 4**，明确 `Timeline.items` / `ProcessSteps.steps` 的对象结构，并说明字符串数组会作为 `title` 兼容。
- 契约 §3.2/§3.4、ADR、共享正例与差分语料同步更新。

### 验证

| 检查 | 命令 | 退出码 | 结果 |
|---|---|---|---|
| 生成物同步 | `python scripts/generate_rich_schema.py --check` | 0 | in sync |
| 后端富内容契约/差分/集成 | `pytest tests/harness/contracts/test_rich_output_contract.py tests/harness/contracts/test_rich_schema_contract.py tests/harness/integration/test_rich_output_integration.py` | 0 | **113 passed** |
| 前端富内容全量 | `vitest run src/components/rich src/components/chat/MessageList.rich.test.tsx` | 0 | **6 files / 139 passed** |
| 真实失败块 | 从 transcript 只读取该行，分别跑 Python/TypeScript 校验器 | 0 | 双端 `ok=true`；Timeline/ProcessSteps 均归一化为 `{title}` |

### 影响

- 该条消息的完整正文已经持久化（不同于 6000 截断的旧消息），刷新/重新进入会话后即可按新归一化规则渲染，**不需要重新生成**。
- 新回答同样受益：指令 v4 明确条目结构，校验器兼容字符串简写。

## 10. 取消每回答 6 块固定上限 + 历史摘要总预算（2026-12-14）

按用户确认的口径 **A** 实施：取消每回答 6 块固定上限，保留单块 48 KiB / 80 节点 / 深度 6 / children / 媒体 items 等安全边界，并为模型可见历史摘要增加总预算。

### 修改

- `docs/contracts/rich-content-v2.schema.json`：删除 `limits.blocksPerAnswer`，新增 `limits.historySummaryChars = 6000`；指令版本升至 `rich-ui-v2` **component version 5**。
- 生成器/生成物：移除 `RICH_MAX_BLOCKS_PER_ANSWER`、`RICH_LIMITS.maxBlocksPerMessage`；新增 `RICH_MAX_HISTORY_SUMMARY_CHARS` / `RICH_LIMITS.maxHistorySummaryChars`。
- 后端 `rich_output.py`：
  - `parse_rich_lines` 不再丢弃第 7 个及之后的合法块；所有完整合法块按协议顺序返回，`block_index` 连续；
  - `resolve_rich_selection` 继续基于 `parse_rich_lines`，任意合法块索引可解析；
  - `project_rich_history_content` 移除 6 块截断，改为总摘要预算：单块摘要仍 ≤600 字符，同一条 assistant 内所有摘要/占位符共享 6000 字符预算；超出折叠为一个确定性标记 `[富内容：另有 N 个块因摘要预算省略]`，保留前后 Markdown 正文，不回灌原始 JSON；该预算只作用于模型可见历史，不影响前端渲染全部块或引用解析；
  - 指令删除“每答 ≤6 块/一条回答最多 6 块”，改为不设固定块数上限、按需拆分且每块独立合法。
- 前端 `parse.ts`：删除 `maxBlocksPerMessage` 截断；所有完整合法块按协议顺序渲染。
- 契约 §2.1/§2.2/§4.2/§7、ADR-0049 D2、实施指南已同步。
- 测试：后端新增 25 个合法块 + 1 个非法块全部保留/索引连续；新增 20 个满长摘要块触发总预算的确定性测试（正文保留、摘要字符总量 ≤6000、省略标记计数正确）；前端 `parse.test.ts` 改为 12 个合法块全部渲染。

### 验证（最终工作树）

| 检查 | 命令 | 退出码 | 结果 |
|---|---|---|---|
| 生成物同步 | `python scripts/generate_rich_schema.py --check` | 0 | in sync |
| 后端富内容 + GenUI 全量定向 | 富内容契约/差分/集成 + GenUI 契约/UI 选择/注入/引用/持久化/HTTP | 0 | **197 passed**（1 条既存 starlette deprecation warning） |
| 前端富内容全量 | `vitest run src/components/rich src/components/chat/MessageList.rich.test.tsx --maxWorkers=2` | 0 | **6 files / 139 passed** |
| 后端格式/lint/mypy | `ruff format --check`、`ruff check`、`mypy src/harness_core/contracts/rich_output.py` | 0 | 通过 |
| 前端类型/lint | `tsc --noEmit --incremental false`、定向 ESLint | 0 | 通过 |

### 兼容与边界

- **新客户端/服务端**：一条回答内任意数量完整合法块全部保留和渲染；单块 48 KiB、80 节点、深度 6、children 12、媒体 items 12 等边界不变。
- **旧 v2 客户端**：仍按自身 6 块上限忽略多余块，不崩溃；服务端原文与存储不受影响。
- **v1 协议**：本次未改，仍保持原 6 块上限与字节级兼容。
- **真正上限**：模型输出 token / Run 输出预算、单块安全边界、浏览器/数据库容量；本次没有取消这些物理或安全边界。
- **未做**：P4 增量解析/性能优化；块数变多后当前流式解析仍是每增量全量重解析，建议后续实施 P4。前端“纯文本展示模式”逐块摘要也尚无总预算（不属于模型历史投影）。

## 11. 追加修复：Chart.source 上限与运行中旧构建（2026-12-15）

### 定位

用户反馈 16 块“组件总览”只显示到 Stats，Chart 降级、后续块消失。只读检查 transcript 条目 `run-f8b052b2899243ca9d0e26b4674ff41e:assistant`：

- 正文完整保存 **9,545 字符 / 16 个块**（截断修复已生效）；其中 15 个块原本合法，第 7 个 Chart 因 `source: "library_stats（rated_count 816）"`（28 字符）超过当时 24 字符上限报 `field_invalid`。
- 运行中的前端是重启前加载的旧构建（编译产物中同时存在带 `maxBlocksPerMessage` 的旧 chunk 与最新 chunk），因此仍按旧 6 块上限截断，第 8–16 块不渲染；后端进程也未加载最新指令/解析代码。

### 修复与生效

- `Chart.source` 上限由 24 放宽为 **80**（canonical schema → 生成 Python/TS 常量，后端/前端同步）；`Chart` 指令写明 `source?≤80`，契约 §3.2 更新。新增 80/81 双端边界测试。
- 用实际 16 块正文做只读探针：后端 `parse_rich_lines` 返回 **16 个有效块、0 个错误**；前端临时探针 `parseRichParts + RichParts` 渲染 **16 个 rich-block、0 个 fallback**（临时测试与抽取文件已删除）。
- 通过 `start_all.bat restart` 重启本地后端/MCP/前端，新进程已加载最新代码；后端现支持源码热重载。启动器已自动打开新页面，旧标签页需刷新（必要时 Ctrl+F5）。

### 验证（最终工作树）

| 检查 | 命令 | 退出码 | 结果 |
|---|---|---|---|
| 生成物同步 | `python scripts/generate_rich_schema.py --check` | 0 | in sync |
| 后端定向 | 富内容契约/差分/集成 + GenUI 契约/注入/持久化 | 0 | **163 passed** |
| 前端富内容全量 | `vitest run src/components/rich src/components/chat/MessageList.rich.test.tsx` | 0 | **6 files / 140 passed** |
| 后端 Ruff format/check、mypy | 同上 | 0 | 通过 |
| 前端 tsc、定向 ESLint | 同上 | 0 | 通过 |

### 说明

- 该条消息正文已完整持久化，刷新即可完整显示 16 个块，无需重新生成。
- `Chart.source` 仍是有界文本（≤80），不是任意长度来源 URL；来源真实性边界不变。
