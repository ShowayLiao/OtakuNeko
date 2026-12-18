# 富内容输出协议 v2（Rich Content Output v2）契约

- 状态：**Accepted 2.0（2026-12-14 冻结）**。协议 Owner：项目 Owner（本会话用户）；执行与维护 DRI：lead（后端/前端）；隐私与安全审查：Owner 指定，当前为执行者自查，**不是独立审计**。
- 规范源：[`rich-content-v2.schema.json`](rich-content-v2.schema.json)（节点/字段/枚举/长度/正则的唯一来源）、差分语料 [`rich-content-v2.corpus.json`](rich-content-v2.corpus.json)、生成器 `backend/scripts/generate_rich_schema.py`。兼容矩阵见 [`rich-content-compatibility-matrix.md`](rich-content-compatibility-matrix.md)。
- 适用范围：OtakuNeko Harness 正式聊天 Run 的 assistant 公共正文；仅当该 Run 协商 `genui.spec_version == 2` 时启用
- 兼容：v1 契约 [genui-interactive-output-v1.md](genui-interactive-output-v1.md) 全部行为字节级保留；v2 另立新前缀与解析器
- 关联：ADR-0049、ADR-0031、ADR-0033、ADR-0038/0039、ADR-0048

## 1. 能力协商与启用

### 1.1 客户端声明

- 客户端读取 `GET /api/v2/agent/models/capabilities`，其中 `genui.spec_versions` 为可用版本数组（v2 服务端返回 `[1,2]`）。
- 新客户端选择自己支持的最高版本，对每个 Run 在创建请求顶层带：

```json
"genui": {"spec_version": 2}
```

- 旧客户端只发送 `{"spec_version": 1}`；不发送该字段的请求行为与 V2 之前完全一致（不注入、不解析）。
- 服务端校验：只接受 capability 公布的版本；非法/不支持的版本 → HTTP 400 `invalid_request`（安全细节沿用 V2）。
- 部署开关关闭时：capability 不含 `genui`，Run 请求带 `genui` → 400 `genui_unavailable`（沿用 v1 行为）。

### 1.2 服务端记录

- `run_options.genui = {"spec_version": 2}` 随 run admission 持久化；重放/恢复从 `request_for_run` 重建。
- 该 Run 的 assistant transcript 条目 `interactive_ui_version = 2`（沿用现有整数字段，无需新迁移；DTO 暴露 `genui: {"spec_version": 2}`）。
- spec=2 的 Run 注入 §7 指令；spec=1 注入 v1 指令；无 genui 不注入。

## 2. 线格式

### 2.1 块

```
:::otaku-ui-v2 {"specVersion":2,"root":<Node>}
```

- 前缀为 ASCII：`:::otaku-ui-v2` + 一个 ASCII 空格；前缀后必须是单行紧凑 JSON；行尾 `\n` 或 `\r\n` 或流结束。
- JSON 顶层仅允许两个字段：`specVersion`（必须为 2）与 `root`（Node）。未知顶层字段 → 该块无效。
- 一个回答可含任意多个 v2 块（不设固定块数上限），与 Markdown 正文按行顺序混排；每个块仍独立受单行/节点/深度等边界约束，实际总量受模型输出预算约束。
- 行内不允许换行；序列化必须为紧凑形式（不得 pretty-print）。
- 每行只取首个 JSON 对象：若行首（忽略前导空白）是一个**完整闭合的 JSON 对象**，其后直至行尾的多余字符全部丢弃，不参与校验、渲染、摘要或引用解析；权威正文仍保留模型原文。对象未闭合、字符串截断或对象内部语法/字段非法时仍按原错误降级，**不做补齐、闭合、截断字符串或任意修补**；非对象载荷仍无效。

### 2.2 限制

| 限制 | 值 |
|---|---|
| 单行最大字节 | 48 KiB（UTF-8） |
| 每回答块数 | 不设固定上限（所有完整合法块均保留） |
| 树最大深度 | 6（root 为第 1 层） |
| 单块节点数 | 80 |
| 子树 children 上限 | 容器节点 12 |
| 单段文本 | 600 字符；标题 160 |
| 选项/来源 | 20 / 6 |
| 媒体集合 items | 12 |

超限处理：该行停止累积并在换行后恢复正文；块无效 → 降级（§6.3），不视为格式错误。

### 2.3 不解析区域

以下位置出现的前缀不解析：``` / ~~~ 围栏代码块内、四空格及以上缩进（或 Tab 缩进）代码块内、引用块、用户消息、tool/activity 输出、未被标记 genui 的旧历史正文。行内（非行首）出现的前缀不解析。围栏按 CommonMark 规则识别：最多 3 个空格缩进的 3 个及以上同字符（反引号或波浪线）为开围栏；只有同字符、长度不短于开围栏且除尾随空白外无其他内容的行才能关闭围栏。解析器必须逐行处理（不跨行贪婪匹配），并正确处理 UTF-8 任意切片、CRLF、多块合并、半包前缀；前后端使用同一围栏状态机。

## 3. 节点模型

每个节点为对象：`{"type": "<白名单类型>", ...}`。未声明字段 → 该块无效。所有字符串去除首尾空白后校验，不得包含控制字符或 HTML 标签；编号/id 使用既有 `ID_PATTERN`。

- 除交互控件外，所有节点可带可选通用 `id`（`ID_PATTERN`），规范化后保留；`ChoiceGroup`/`DatePicker` 的 `id` 是必填控件身份，不作通用节点 id，`Button.sources` 仍引用该控件 id。
- `Button` 可带可选 `variant: "primary" | "default"`（仅视觉样式，不改变动作或授权）。

### 3.1 布局容器

| type | 字段 | 说明 |
|---|---|---|
| `Stack` | `children: Node[1..12]`, `gap?: 0\|4\|8\|12\|16` | 纵向 |
| `Row` | `children: Node[1..8]`, `gap?: 同上` | 横向可换行 |
| `Grid` | `children: Node[1..12]`, `columns?: 1\|2\|3\|4` | 响应式网格；窄屏自动降列 |
| `Carousel` | `children: Node[1..12]`, `label?: ≤80` | 横向滚动 + 键盘/按钮 |
| `SplitView` | `children: Node[2]`, `ratio?: "50:50"\|"40:60"\|"60:40"` | 左右分栏；<768px 折叠为纵向 |
| `Divider` | 无 | 分隔线 |

### 3.2 内容块

| type | 字段 |
|---|---|
| `Heading` | `text: ≤160`, `level?: 2\|3\|4` |
| `Text` | `text: ≤600`, `tone?: "default"\|"secondary"` |
| `Image` | `url: 允许的 https`, `alt: ≤160`, `caption?: ≤160`, `aspect?: "poster"\|"wide"\|"square"` |
| `MediaCollection` | `items: MediaItem[1..12]`, `title?: ≤80`, `layout?: "grid"\|"carousel"\|"list"` |
| `MediaDetail` | `item: MediaItem`, `sections?: [{title: ≤80, text: ≤600}][0..8]` |
| `ComparisonTable` | `title?: ≤80`, `columns: (string \| {key: ID_PATTERN, label: ≤48})[2..6]`, `rows: (string[] \| {cells: string[=列数], highlight?: boolean})[1..20]`，每 cell 去除首尾空白后 ≤160；允许空字符串（`""`），不得含控制字符或 HTML |
| `DataTable` | `title?: ≤80`, `columns: (string \| {key: ID_PATTERN, label: ≤48})[1..8]`, `rows: (string[] \| {cells: string[]})[1..50]`，每 cell 去除首尾空白后 ≤160；允许空字符串（`""`），不得含控制字符或 HTML |
| `Chart` | `kind: "bar"\|"line"\|"pie"`, `series: [{label: ≤48, value: number}][1..12]`, `title?: ≤80`, `unit?: ≤16`, `source?: ≤80` |
| `Timeline` | `title?: ≤80`, `items: (string \| {date?: ≤32, title: ≤80, description?: ≤240})[1..12]` |
| `ProcessSteps` | `title?: ≤80`, `steps: (string \| {title: ≤80, description?: ≤240})[1..12]` |
| `PersonProfile` | `name: ≤80`, `role?: ≤40`, `avatar_url?: 允许的 https`, `summary?: ≤400`, `facts?: (string \| {label?: ≤24, value: ≤80})[0..10]`, `works?: (string \| {title: ≤80, meta?: ≤40})[0..10]` |
| `KnowledgeCard` | `title: ≤80`, `summary?: ≤400`, `points?: string[0..8]`（每个 ≤200）, `source?: ≤24` |
| `Stats` | `items: [{label: ≤40, value: ≤32, unit?: ≤12}][1..6]` |

### 3.3 媒体项 `MediaItem`

```json
{
  "provider": "tmdb | bangumi | local",
  "provider_id": "603",
  "media_type": "movie | tv | anime",
  "title": "黑客帝国",
  "original_title": "The Matrix",
  "poster_url": "https://image.tmdb.org/t/p/w500/....jpg",
  "backdrop_url": "https://image.tmdb.org/t/p/w780/....jpg",
  "year": 1999,
  "genres": ["科幻", "动作"],
  "rating": {"value": 8.7, "scale": 10, "source": "TMDB"},
  "overview": "……",
  "directors": ["Lana Wachowski", "Lilly Wachowski"],
  "cast": ["Keanu Reeves", "Laurence Fishburne"],
  "episodes": 12,
  "status": "连载中",
  "recommendation": "脑洞大开的赛博朋克经典，动作与哲思并重。",
  "source_name": "TMDB",
  "source_url": "https://www.themoviedb.org/movie/603"
}
```

- 必填：`provider`、`provider_id`（≤64，可见 ASCII 标识）、`media_type`、`title`。
- `provider_id` 使用可见 ASCII 标识（`^[\x21-\x7e]{1,64}$`）；允许 `603/abc` 等符号，禁止空白与控制字符。
- `source_name?`（≤24）：建议模型显式提供。仅当字段完全缺省时由受控 `provider` 枚举推导：`tmdb → TMDB`、`bangumi → Bangumi`、`local → 本地`；校验器输出的规范化 `MediaItem` 始终含 `source_name`。显式提供时仍须为非空文本；空串、空白、`null` 或非法类型直接拒绝，不触发推导。该映射只标注来源，不补写或臆造任何媒体事实。
- 可选字段缺失即省略，前端显示占位；**不得用编造值填充**。
- `rating.value` 0–10；`rating.scale` 仅允许 10；`rating.source` **必填**（≤24，如 TMDB/Bangumi）；`rating` 对象缺 `source` → `field_required`。
- `recommendation?`：≤240 字符的模型生成推荐理由（非事实数据，可省略；前端以“推荐理由”标注展示，绝不当作工具字段）。
- 图片 URL 必须命中 §6.1 allowlist；`source_url` 同样受 allowlist 约束（允许 provider 官方域）。
- `episodes` 1–5000（仅 tv/anime 有意义）；`year` 1870–2100。`tv`/`anime` 保留该字段；`movie` 若携带合法整数，校验器在完成数值/范围校验后确定性省略，不显示“1 集”也不因此降级整块；`movie` 的 `episodes` 非整数、布尔或越界仍返回 `field_invalid`。这是对来源平台电影 `eps=1/话数=1` 的可选字段归一化，不补写任何媒体事实。
- 其他上限：`original_title` ≤160、`overview` ≤1000、`status` ≤40、`genres` ≤8 项且每项 ≤40、`directors`/`cast` 各 ≤10 项且每项 ≤80、`recommendation` ≤240。

### 3.4 交互节点（复用 v1 语义）

| type | 字段 |
|---|---|
| `ChoiceGroup` | `id: ID_PATTERN`, `label?: ≤80`, `multiple: boolean`, `options: [{value: ID_PATTERN, label: ≤80, description?: ≤120}][1..20]`, `defaultValue?: string \| string[]` |
| `DatePicker` | `id: ID_PATTERN`, `label?: ≤80`, `defaultValue?: YYYY-MM-DD`, `min?`, `max?` |
| `Button` | `label: ≤40`, `action: "addSelectionToComposer"`, `sources: [id][1..6]` |

- `ChoiceGroup.options[].value` 与 `defaultValue` 使用可见值标识 `VALUE_PATTERN = ^[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}$`（允许数字开头的作品 ID）；控件 `id`、`Button.sources` 的规范值、表格对象列 `key` 仍使用字母开头的 `ID_PATTERN`。
- 兼容简写与确定性归一化：表格的 `columns` 字符串归一化为 `{key: "colN", label}`（`N` 为 1 起列序号，冲突时追加 `_2`、`_3`…）；表格行的字符串数组归一化为 `{cells: [...]}`；`PersonProfile.facts` 字符串归一化为 `{value}`（无 label），`works` 字符串归一化为 `{title}`；`Timeline.items` 与 `ProcessSteps.steps` 字符串归一化为 `{title}`。`Button.sources` 先按控件 id 解析；若某值不是控件 id、但在本块内唯一属于某一个 `ChoiceGroup` 的 option value，则归一化为该控件 id，同一控件只保留一次引用。未知或跨控件歧义来源仍 `source_invalid`。归一化只改变表示，所有字段长度、数量、未知字段和来源约束仍严格校验。
- 规则同 v1：同块内控件 id 唯一、同控件被至多一个 Button 引用、sources 必须引用同块存在的 ChoiceGroup/DatePicker、日期必须真实存在且落在 min/max、单选 defaultValue 不得多于 1 项、Button 唯一动作。交互节点产生草稿/引用仍走既有 `ui_selection` 路径（§5）。

## 4. 服务端行为

### 4.1 解析

- 新增独立模块（建议 `harness_core/contracts/rich_output.py`），提供：`parse_rich_lines(text, *, enabled) -> RichParseResult`（parts：text 段/rich 块/降级段）、`validate_rich_root(root) -> ValidationResult`、`summarize_rich_block(root) -> str`（历史投影用）、`build_rich_instruction(spec_version=2) -> str`。
- 只解析前缀行；正文与 v1 行原样保留。解析结果不改变权威正文；assistant 条目保存原文 + `interactive_ui_version=2`。
- 结构化错误（JSON 非法/未知类型/超限/字段非法）→ 该块降级，不影响其他块与正文；安全错误（URL host/协议、控制字符、HTML 字符串）同样降级。服务端与前端使用相同的“首个完整根对象 + 丢弃尾部”规则与 `source_name` 推导映射；服务端为准。

### 4.2 历史投影

- Context Engine 投影 assistant 条目时：若 `interactive_ui_version == 2`，把 v2 前缀行替换为确定性摘要（如 `[富内容：MediaCollection(3)：黑客帝国/tmdb:603；星际穿越/tmdb:157336；…]`，限 600 字符），保留 Markdown 正文；不得把整段 JSON 每轮重灌。
- 单块摘要仍 ≤600 字符；同一条 assistant 条目内全部富内容摘要与占位符共享总预算 `RICH_MAX_HISTORY_SUMMARY_CHARS=6000` 字符（不计 Markdown 正文与行分隔符）。超出总预算的块折叠为一个确定性省略标记（`[富内容：另有 N 个块因摘要预算省略]`）；这只影响模型可见历史投影，**不影响原始正文保存、前端渲染全部块或 `ui_selection` 引用解析**。投影仍为纯函数。
- `interactive_ui_version == 1` 的重量规则保持不变；旧条目无标记 → 原文投影。
- 投影必须纯函数（同输入同输出），不得读时钟/随机数。

### 4.3 引用与授权

- `ui_selection` 引用的解析不变；若来源条目 `interactive_ui_version == 2`，服务端用 v2 解析器在权威正文中定位 block（按前缀行顺序 0 起）并校验控件/值；spec=1 仍用 v1 解析器。
- 富内容媒体实体不作为正式引用类型；不得凭卡片内容授权、执行工具或批准任何动作。

## 5. 前端行为

### 5.1 渲染

- 新增 `frontend/src/components/rich/`：`schema.ts`（类型/限制/握手）、`validate.ts`、`parse.ts`（行级状态机，含围栏/缩进/CRLF/半包）、`layout` + `components/` + `registry.tsx`、`RichParts.tsx`、`styles`。
- 聊天挂载：`MessageList` 的 MessageRow 内部按正文行顺序把 `text` 段交给现有 `Markdown`、`rich` 段交给 `RichParts`；V1 交互卡仍走 `GenuiParts`，两套共存；不新增 MessageRow 对外 props（保 memo/F1 性能）。
- 历史/流式：仅 `genui.spec_version >= 2` 的消息解析 v2；流式在块 JSON 完整后才渲染（前缀/半包不显示原始内容）；后续正文继续追加在块之后；部分块先就绪先显示。
- 解析缓存 key 必须包含 message id + sourceVersion（或 entryId），避免历史恢复/切换串味。

### 5.2 布局与视觉

- 响应式：Grid 列数按容器宽自动降（4→2→1）；Carousel 用 scroll-snap + 上一/下一按钮 + 左右键；SplitView <768px 折叠；深色/浅色 token 复用现有 `@lobehub/ui`/antd token。
- 媒体卡：海报 2/3，`loading="lazy"`，骨架 + 失败优雅占位（保留标题/来源），评分徽标，来源标记；点击卡片在聊天内展开 DetailPanel（role=dialog、Esc 关闭、焦点归还、不得嵌套滚动容器）。
- 密度/图片/动画/默认布局由前端设置读取；`animations=false` 或系统 `prefers-reduced-motion: reduce` 时关闭过渡、动画、悬浮位移与平滑滚动（`data-genui-animations` 取值为 `on`/`off`）；卡片内文本不得进入 Markdown 解析，也不得污染正文选择引用坐标。
- 非法/版本不符：渲染一行可读提示（如“（这张富内容卡片无法显示）”，可选安全类别），禁止显示原始 JSON/HTML。

### 5.3 设置

- GenUI 设置区（Settings 内页 `/console/settings/genui`）：总开关、展示模式（自动（模型决定）/纯文本）、卡片密度（紧凑/标准/宽松）、图片（显示/不显示）、动画（开/关）、默认布局（网格/轮播/列表）、恢复默认；键 `nkn:genui:prefs:v1` 存 localStorage，变更即时生效。历史持久化值 `displayMode:"rich"` 归一化为 `"auto"`，`images:"auto"` 归一化为 `"on"`。当前“自动”与旧“富内容”、“显示”与旧“自动”无行为差异，故合并选项。
- 外部数据源/API Key 不复制到 GenUI 设置，指向既有 Integrations/MCP Provider 配置；本地设置不改变服务端能力。
- 关闭总开关或选择“纯文本”时，v1 交互卡与 v2 富内容都降级为可读文本摘要（不渲染卡片/组件、不显示原始 JSON/HTML）；总开关也作用于 v1。
- 当前部署能力不可用（例如 `OTAKUNEKO_GENUI_ENABLED=false` 或能力协商失败）时，历史消息的 `genui.spec_version` 版本标记保留，但客户端禁用交互并把 v1/v2 卡片降级为可读文本摘要；不得显示原始协议行/JSON。

## 6. 安全

### 6.1 图片/URL allowlist

- 仅允许 `https://` 且 host 等于或为下列域名的子域（`host == allowed` 或 `host.endswith("." + allowed)`）：`image.tmdb.org`、`www.themoviedb.org`、`themoviedb.org`、`lain.bgm.tv`、`api.bgm.tv`、`bgm.tv`、`bangumi.tv`。后端校验、前端校验与前端渲染守卫使用同一子域规则。
- 仅允许默认 HTTPS 端口：省略端口或显式 `:443`；拒绝其他端口（例如 `:8443`）。
- 拒绝：http、data:、javascript:、file:、带 userinfo、IP 字面量、非白名单/子域 host、超长 URL（>2048）。
- 图片 `<img>` 使用 `referrerpolicy="no-referrer"`；不添加认证头；失败走占位。

### 6.2 内容安全

- 禁止常见 HTML/SVG/MathML 标签（大小写不敏感，含 `<!-- -->` 与 `<!DOCTYPE ...>` 形态；正则以 `rich-content-v2.schema.json` 为唯一来源）以及任意 CSS/事件属性/脚本；普通的 `<`/`>` 比较表达式（如 `a < b and c > d`）不得被误判为 HTML。所有文本按纯文本渲染（React 转义），媒体字段不得作为 `dangerouslySetInnerHTML` 输入。v1 文本字段同样执行本项的 HTML 与控制字符拒绝规则（见 v1 契约）。
- 服务端与前端双重校验；服务端为准。超限/非法块只降级，不执行。

### 6.3 降级

- 块级降级为可读提示；不得吞掉相邻正文；不得导致整条回答失败；历史恢复时同样降级。

## 7. v2 指令（服务端注入，规范要点）

仅对 `genui.spec_version==2` 的 Run 注入（EXTENSION_PROTOCOL，component_id `rich-ui-v2`，version `6`，位于 profile/trust_boundary 之后）。指令必须包含并遵守：

1. **输出格式**：需要富内容时输出一行 `:::otaku-ui-v2 ` + 紧凑 JSON（`specVersion:2`）；否则正常 Markdown；不得把协议行包在代码块里；不得输出 HTML。每个协议行只能输出一个完整 JSON 对象，根对象结束 `}` 后立即换行，尾部禁止多余字符（额外 `}`、逗号、注释、解释文字或第二个对象）。
2. **自动决策表**：简单事实/定义/代码 → Markdown；需要用户选择/确认 → 交互节点；推荐影视动漫/书籍/游戏等实体 → 对应卡片；多对象比较 → ComparisonTable；数据分析 → Chart/DataTable；过程/履历 → ProcessSteps/Timeline；复杂知识 → 组合容器；普通问答禁止滥用卡片。
3. **数据真实性**：媒体推荐/对比先调用可用媒体工具（`tmdb_search`/`tmdb_discover`/`tmdb_get_work`/`tmdb_get_season`/`tmdb_get_episode`/`bangumi_api`/`bangumi_reviews` 等）并在卡片中只填工具返回字段；显式带 `source_name`（不得依赖缺省推导）；字段尽量简短，省略未使用的可选字段，`movie` 不写 `episodes`（即使来源话数为 1）；不编造海报/评分/简介/演员；工具不可用或无结果 → 纯 Markdown 推荐，不生成媒体卡片。
4. **限制与生成预算**：每行 ≤48 KiB、深度 ≤6、节点 ≤80；**一条回答不设固定块数上限**（所有完整合法块均保留，实际总量受模型输出预算约束），按内容需要拆分块；媒体 items 的校验上限为 12，但指令要求**媒体卡片最多 6 项、字段尽量简短，超过 6 项改用纯文本列表**，不要以接近校验上限的长 JSON 冒险导致输出 token 截断；`KnowledgeCard.points` 最多 8 条（每条 ≤200 字符），指令必须明确写出该上限；超限/无把握时降级为普通文本。
5. **交互**：需要用户确认时可用 ChoiceGroup/DatePicker/Button（动作仅 addSelectionToComposer，sources 指向同块控件 id，不是选项 value；option.value 可为数字开头标识）；不得声称已提交/已授权。
6. 指令文本由后端 `build_rich_instruction()` 单一来源生成，至少包含 `MediaCollection` 与 `MediaDetail` 两条完整合法示例（均显式含 `source_name`），正反例必须与前端校验器一致（契约测试覆盖）。

## 8. 版本与迁移

- `spec_version` 取值 1/2；历史条目已存版本（`interactive_ui_version`），无需数据迁移；未知版本按纯文本显示。
- v1 客户端看到 v2 条目不解析 → 显示降级文本（正文中协议行被前端通用降级器处理，不得出现原始 JSON）。
- 回滚：部署开关关闭即可停止新 Run 的 GenUI 协商、注入与解析；历史条目仍保留 `genui.spec_version` 版本标记，客户端按当前能力禁用交互并显示可读文本摘要；已提交 v2 消息正文原样保留在权威存储中。运行中的页面若在发送/重试时收到 `genui_unavailable` 等能力变化错误，客户端立即失效该模型能力缓存并刷新展示状态（降级为可读摘要）、保留用户草稿；HTTP 客户端必须原样保留 `genui_unavailable`、`reference_type_unavailable` 及固定 `reason=reference_type_unavailable` 的 `reference_invalid`（其余 `reference_invalid` 原因与详情继续过滤为 `http_error`），否则页面永远不会收到能力变化信号；下一次发送重新协商能力，不为每次发送额外增加能力探测请求。

## 9. 验收与测试（必须项）

- 契约 fixtures：`docs/frontend-qa/deepseek/v3/fixtures/rich-positive.json`（合法块：媒体集合/对比/图表/时间线/组合/交互，缺省 `source_name` 的三种 provider 推导、完整根对象后的多余字符丢弃，以及 DataTable/ComparisonTable 简写列行、PersonProfile 字符串 facts/works、数字 option value + Button sources 简写归一化）、`rich-negative.json`（未知类型、超深、超限、坏 URL host、缺必填、空 `source_name`、截断 JSON、未闭合对象、带尾随字符的未知字段、坏 action、HTML 字符串、歧义来源），前后端解析器必须一致。
- **规范源与差分门禁**：`rich-content-v2.schema.json` 是节点/字段/枚举/长度/正则唯一来源；`backend/scripts/generate_rich_schema.py` 生成 Python/TS 常量，`--check` 必须在 CI/验收中通过（源改变但产物未更新即失败）。`rich-content-v2.corpus.json` 同时由 Python 与 TypeScript 校验器执行，逐例断言 `ok`、错误码与规范化根对象深度相等。
- 边界值（Heading 160/161、overview 1000/1001、status 40/41、genre 40/41、cast 10/11、provider_id 可见 ASCII、rating.source 必填、HTML/控制字符）必须双端一致。
- 后端：解析/校验/指令注入/capability/transcript 版本/历史摘要/引用定位 单元+集成测试；v1 全部既有测试通过。
- 前端：parse/validate/layout/registry/RichParts/历史恢复/流式半包/降级/设置生效 测试；`MessageList.memo` 性能测试保持。
- 端到端：真实聊天页（后端+前端+既有模型配置）媒体推荐、简单问答、历史刷新恢复、关闭开关降级；真实模型遵循率矩阵记录在 R3 报告，NOT RUN 如实标注。
- 浏览器：1440/768/390、明暗、键盘、reduced-motion、图片失败、长对话滚动；截图保存 `frontend/.artifacts/review-rich-r3/screens/`。

## 10. 范围限制（本版明确不做）

- 不新增引用类型（富内容实体不进入正式引用/授权链）；`ui_selection` 语义不变。
- 不做服务端图片代理/上传；海报为第三方热链，失败占位。
- 不做 L3 侧栏/整页画布（ADR-0049 D8）。
- 不保证弱模型遵循；遵循率靠真实模型矩阵测量并披露。

## 11. 版本、DRI 与废弃记录

| 项 | 记录 |
|---|---|
| v2.0 冻结 | 2026-12-14；本契约与 ADR-0049 状态 Accepted。冻结后同主版本只允许向后兼容的可选字段/节点扩展，且必须受能力协商与双端测试保护。 |
| 不兼容变更 | 统一升 `specVersion: 3`；v2/v3 解析器按每条消息持久化的 `interactive_ui_version` 长期并存，不猜测版本，不把 v3 交给 v2 解析。 |
| 兼容扩展 | 新节点/字段须先更新 canonical schema、契约、fixtures/corpus 与生成产物；旧客户端遇到未协商节点最坏降级为可读占位，不崩溃、不展示原始 JSON。 |
| v1 策略 | 立即进入只读：仅安全修复，不加新能力。活跃客户端均协商到 v2 后，新 Run 不再产生 v1；历史 v1 继续可读。建议保留窗口：至少 2 个稳定版本且不少于 6 个月。删除 v1 读取器前必须完成历史迁移为可读文本/摘要并可回滚核验，或明确接受旧消息可读降级。 |
| 协议 Owner / DRI | Owner：项目 Owner（本会话用户），拥有契约/ADR 最终解释权；执行 DRI：lead；独立隐私/安全审计：**NOT RUN**（当前为自查）。 |
| 变更记录 | 2026-12-14：A+B 遵循性修订；真实样本兼容归一化；**P0 冻结 2.0 + P1 单一 schema/生成器/差分语料**；后续兼容放宽：**取消每回答块数固定上限**（旧客户端仍按自身 6 块上限忽略多余块），历史投影新增 6000 字符摘要总预算，指令版本升至 `rich-ui-v2` v5（见 `docs/reports/Rich-Content-GOV-P1.md`）。2026-12-15 修复轮：双端校验对齐（空单元格允许、URL 子域允许且仅默认 443 端口、HTML 正则收窄不误伤比较表达式）、v2 围栏状态机前后端一致、部署关闭时历史降级、v1/v2 撤销与跨轮历史保留已选值、指令组件按类型合并、v1 文本安全约束与 v2 对齐、KnowledgeCard points 上限写入指令（详见最终验收报告）。2026-12-16：`movie` 的合法整数 `episodes` 在双端校验中确定性省略；指令明确 `movie` 必须省略该字段并升至 `rich-ui-v2` v6（原始 transcript 不改写，刷新后即可按新校验器渲染）。 |
