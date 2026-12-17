# GenUI R3 A+B 富内容遵循性修复报告

- 日期：2026-12-14
- 范围：用户选定的 A（强化指令与示例）+ B（契约小修订与前后端确定性兜底）；未提交 commit。
- 结论：**离线实现与定向回归 PASS；真实模型复测 NOT RUN**（本次不使用收费模型调用，需用户用真实会话复测遵循率）。

## 1. 修订内容

### A. 指令与示例（`rich-ui-v2` component version 2）

- 在 v2 指令中明确：
  - 每个协议行只能输出一个完整 JSON 对象，根对象结束 `}` 后立即换行，尾部禁止任何字符（额外 `}`、逗号、注释、解释文字或第二个对象）。
  - 媒体卡片最多 6 项、字段尽量简短，超过 6 项改用纯文本列表；校验器上限仍为 12，6 项是生成约束。
  - `MediaItem` 仍应显式填写 `source_name`，不得依赖缺省推导；字段使用工具返回值，禁止编造。
- 提供两条完整合法示例：`MediaCollection` 与 `MediaDetail`，均显式含 `source_name`，并注明示例不构成真实作品数据。
- 指令长度 2541 → 3389 字符（+848），仅 `genui.spec_version==2` 的 Run 注入。

### B. 契约与前后端校验器同步

- `MediaItem.source_name?`：仅当字段完全缺省时按受控 provider 枚举推导：`tmdb → TMDB`、`bangumi → Bangumi`、`local → 本地`。显式空串、纯空白、`null`、非字符串仍返回 `field_invalid`，不触发推导；规范化后的 `MediaItem` 始终带 `source_name`。映射只作来源标注，不补写媒体事实。
- 线格式：若行首（忽略前导空白）是完整闭合的 JSON 对象，则其后到行尾的多余字符丢弃，不参与校验、渲染、摘要或引用；权威 transcript 原文不变。对象未闭合、字符串截断、内部语法/字段非法仍按 `json_invalid`/对应字段错误降级；不做补齐、闭合或任意修补；非对象载荷仍无效。
- 前后端共享同一规则；后端 `validate_rich_line` / `parse_rich_lines` / 历史摘要 / v2 引用解析均经该入口，前端 `validateRichLine` / `parseRichParts` 同步。
- 契约、ADR-0049 与共享正负 fixtures 已同步更新。

## 2. 修改文件

- 契约/ADR：`docs/contracts/rich-content-v2.md`、`docs/adr/ADR-0049-rich-content-output-v2.md`
- 后端实现/测试：`backend/src/harness_core/contracts/rich_output.py`、`backend/tests/harness/contracts/test_rich_output_contract.py`
- 前端实现/测试：`frontend/src/components/rich/{schema.ts,types.ts,validate.ts,validate.test.ts,parse.test.ts}`
- 共享 fixtures：`docs/frontend-qa/deepseek/v3/fixtures/{rich-positive.json,rich-negative.json}`
- 本报告：`docs/reports/GenUI-R3-AB-Followup.md`

## 3. 实际验证（最终工作树）

| 检查 | 命令 | 退出码 | 结果 |
| --- | --- | --- | --- |
| 锁定同步/解释器 | `backend/`：`uv sync --locked`；`uv run --locked python -c "import sys; print(sys.executable)"` | 0 / 0 | `backend\.venv\Scripts\python.exe`。受限沙盒先因 uv 缓存拒绝访问失败，按规范在非沙盒重跑同一命令通过 |
| 后端富内容 + GenUI 回归 | `backend/`：`uv run --locked python -m pytest tests/harness/contracts/test_rich_output_contract.py tests/harness/integration/test_rich_output_integration.py tests/harness/contracts/test_genui_output_contract.py tests/harness/contracts/test_structured_message_input_ui_selection.py tests/harness/integration/test_genui_instruction_injection.py tests/harness/integration/test_genui_reference_resolution.py tests/harness/integration/test_genui_persistence.py tests/backend/integration/test_http_genui.py -q --basetemp .artifacts/tmp/rich-ab-final-genui -p no:cacheprovider` | 0 | **143 passed**, 1 条既存 starlette deprecation warning |
| 后端格式 | `uv run --locked python -m ruff format --check src/harness_core/contracts/rich_output.py tests/harness/contracts/test_rich_output_contract.py` | 0 | 2 files already formatted |
| 后端 lint | `uv run --locked python -m ruff check src/harness_core/contracts/rich_output.py tests/harness/contracts/test_rich_output_contract.py` | 0 | All checks passed |
| 后端类型 | `uv run --locked python -m mypy src/harness_core/contracts/rich_output.py` | 0 | Success: no issues found |
| 前端富内容回归 | `frontend/`：`node node_modules/vitest/vitest.mjs run src/components/rich src/components/chat/MessageList.rich.test.tsx --maxWorkers=2` | 0 | **5 files / 92 tests passed**；仅既有 antd `rootClassName` deprecation 输出，非失败 |
| 前端类型 | `frontend/`：`node node_modules/typescript/bin/tsc --noEmit --incremental false` | 0 | 无错误 |
| 前端 lint | `frontend/`：`node node_modules/eslint/bin/eslint.js src/components/rich/validate.ts src/components/rich/validate.test.ts src/components/rich/parse.test.ts src/components/rich/schema.ts src/components/rich/types.ts` | 0 | 无输出/无错误。受限沙盒中 Node 子进程曾 EPERM，非沙盒同命令通过 |
| 共享 fixtures | 由上列前后端契约/校验测试实际加载 | 0 | 正例 9 条、负例 16 条，两端全部一致通过 |

额外覆盖：

- 缺省 `source_name` 的三种 provider 推导（`MediaCollection`/`MediaDetail`）、显式来源保留、显式空/空白/`null`/非字符串拒绝。
- 完整根对象后额外 `}`、多个 `}`、空格/注释/第二对象等尾部字符丢弃；字符串内花括号与转义引号不误截断。
- 截断字符串（含媒体行截断）、未闭合根对象、对象内部未知字段即使带尾部字符也不被修复。
- 解析器层验证可恢复媒体行正常成块、不泄漏尾部原文；后端历史投影只输出摘要、不包含尾部垃圾。
- 指令包含两条完整示例、生成上限/尾部约束，且示例通过真实校验器。

## 4. 已知边界与未验证事项

1. A 只能提高遵循率，不保证 100%；真实 DeepSeek Flash 修复后复测 **NOT RUN**，需用户用真实会话验证。
2. B 只兜底“完整根对象 + 尾部多余字符”；库中 6000 字符处字符串截断的样本仍为 `json_invalid`，不会恢复；17 项列表仍超过 `items ≤12` 校验上限，指令要求超过 6 项改纯文本列表，但未修改 12 项协议上限。
3. 未改消息正文持久化原文；摘要/渲染/引用仅使用规范化校验结果。来源推导不证明媒体事实真实性，仍需工具数据与指令约束。
4. 本次未运行真实模型矩阵、浏览器 E2E、全量仓库门禁或额外 UI 审计脚本；按最小相关范围完成契约、校验器、解析器、历史投影、指令注入与 GenUI 回归。

## 5. 2026-12-14 真实样本兼容归一化补充

针对当前会话中仍显示“（这张富内容卡片无法显示）”的 3 个复合块，做了只读失败原因定位：

| 截图块 | 实际校验错误 | 模型写出的兼容形态 | 归一化结果 |
| --- | --- | --- | --- |
| ② SplitView: Chart + DataTable | `root.children[1].columns[0] must be an object` | `columns: ["状态","条目数",...]`，`rows: [["看完","405",...], ...]` | 列 → `{key:"col1",label:"状态"}`…；行 → `{cells:[...]}` |
| ④ PersonProfile + KnowledgeCard | `root.children[0].facts[0] must be an object` | `facts: ["1987-07-28 出生", ...]`，`works: ["超辉夜姬！…", ...]` | facts 字符串 → `{value}`（label 可省略）；works 字符串 → `{title}` |
| ⑥ ChoiceGroup + DatePicker + Button | `options[0].value must match ^[A-Za-z]…`；随后 `Button.sources` 悬空 | option value 为 `"604826"` 等数字 ID，`Button.sources` 填了选项 value 而非控件 id | option value / defaultValue 使用 `VALUE_PATTERN`（允许数字开头）；`Button.sources` 将本块唯一归属的 option value 归一化为控件 id 并去重（实际样本 → `["next_watch"]`） |

安全边界未放宽：仍严格校验长度/数量/未知字段、表格单元格数、事实类型、未知或跨控件歧义的 Button 来源；只做确定性的表示归一化，非法原始块仍降级。前后端已同步实现、更新契约/ADR/fixtures 与真实形态回归；指令升级为 `rich-ui-v2` component version 3（3718 字符），补充表格/人物/交互节点的嵌套结构和控件 id 说明。

补充验证（最终工作树）：

- 后端 `pytest` 富内容 + GenUI 回归：**153 passed**，exit 0；含实际失败行在归一化后通过的只读探针。
- 前端 `vitest` 富内容回归：**5 files / 105 tests passed**，exit 0；新增三组真实形态解析→归一化→渲染/交互引用测试。
- 共享 fixtures：正例 **13** 条、负例 **19** 条，前后端全部通过。
- Ruff format/check、mypy、`tsc --noEmit`、定向 ESLint：exit 0。
- 实际当前会话中的三条原始协议行（未复制进仓库）经后端与前端校验器均返回 `ok=true`；历史投影仍只输出确定性摘要。原始 transcript 未修改，刷新/重建后可按新校验器渲染。
