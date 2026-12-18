# ADR-0049：富内容输出协议 v2（Rich Content Rendering）

- 状态：**Accepted（2026-12-14 冻结 v2.0）**。协议 Owner：项目 Owner（本会话用户）；执行 DRI：lead；独立隐私/安全审计 NOT RUN（当前为自查）。
- 日期：2026-12-14
- 依据：ADR-0031（结构化消息引用）、ADR-0033（统一上下文贡献）、ADR-0038/0039（上下文管理契约与投影）、ADR-0041（历史投影复用）、ADR-0048（GenUI 交互输出 v1）
- 契约：[docs/contracts/rich-content-v2.md](../contracts/rich-content-v2.md)
- 关联报告：[docs/reports/GenUI-V2.md](../reports/GenUI-V2.md)、[docs/frontend-qa/deepseek/r3/AUDIT.md](../frontend-qa/deepseek/r3/AUDIT.md)
- 计划：GENUI-R3（用户 2026-12-14 任务书）

## 背景

V2 已打通「Run 能力协商 → 模型按行输出 `:::otaku-ui-v1` → 前后端解析/校验 → 聊天内联交互卡片 → 选择引用 → 下一轮上下文」的完整链路，并以离线 fake/mock 与浏览器探针验证。但存在两个限制：

1. 只有 9 种交互原语，不足以表达推荐/对比/图表/时间线等**内容型**富媒体；
2. 真实模型遵循率未验证，且 V2 输出协议把「内容数据」与「布局」耦合在一个受限树里，扩展成本高。

R3 要在不破坏 V1/V2 的前提下，把 GenUI 升级为「富内容渲染体系」：模型自主决定展示形式，数据层保证真实可追溯，前端负责布局与视觉，交互能力保留。

## 决策

### D1. 复用 V2 的能力协商与持久化骨架，版本号升为 2

- 继续使用每个 Run 的 `genui: {"spec_version": N}` 能力声明（现有字段），`N∈{1,2}`。
- `GET /api/v2/agent/models/capabilities` 的 `genui.spec_versions` 返回 `[1,2]`；旧客户端只发 1 时行为字节级不变。
- `run_options.genui.spec_version` 持久化在 run admission；assistant transcript 条目沿用 `interactive_ui_version` 字段记录 `2`（无需新迁移，若现库为 15 则只需在 DTO 暴露该值）。
- 仅 spec=2 的 Run 注入 v2 指令、按 v2 解析；spec=1 保持 v1 指令与解析器；无 genui 的 Run 完全不注入、不解析。

### D2. 线协议：独立 v2 前缀 + 单行紧凑 JSON

- 块格式：`:::otaku-ui-v2 `（ASCII 尾空格）+ 单行紧凑 JSON `{"specVersion":2,"root":<Node>}`，行尾换行或流结束。解析只取首个完整闭合的 JSON 对象；根对象后的多余字符丢弃且不参与渲染/摘要/引用，未闭合或内部非法不做任意修补，仍降级。
- 与 V1 前缀 `:::otaku-ui-v1 ` 并存：历史按条目版本选择解析器，前端不猜测。
- 支持与 Markdown 正文混排、按行增量解析、部分先渲染；围栏代码块/四空格缩进/引用示例/用户文本/历史旧内容不解析；坏行只降级该行，不吞邻近正文。
- 限制：单行 ≤48 KiB（v1 为 16 KiB）、树深 ≤6、节点 ≤80；**每回答不设固定块数上限**（所有完整合法块均保留，实际总量受模型输出预算约束）。模型可见历史摘要有独立总预算（6000 字符），不影响前端渲染全部块。
- 内容与布局分离：`root` 为布局容器树，叶子为内容块；新增内容类型只需注册节点渲染器 + 校验器，不改协议框架。

### D3. 节点白名单（v2）

容器：`Stack`、`Row`、`Grid`、`Carousel`、`SplitView`。
内容：`Heading`、`Text`、`Divider`、`Image`、`MediaCollection`、`MediaDetail`、`ComparisonTable`、`DataTable`、`Chart`、`Timeline`、`ProcessSteps`、`PersonProfile`、`KnowledgeCard`、`Stats`。
交互（复用 v1 语义）：`ChoiceGroup`、`DatePicker`、`Button`（唯一动作 `addSelectionToComposer`）。
禁止：HTML、任意 CSS/style、事件属性、脚本、未知 URL 协议、任意组件扩展。
- 真实模型兼容归一化：表格列/行的字符串简写、`PersonProfile.facts/works` 字符串简写、数字开头的 ChoiceGroup option value、`Button.sources` 写唯一归属的 option value、`movie` 从来源平台带出的合法整数 `episodes`（校验后省略）均在校验阶段归一化为规范结构；只做表示/不适用可选字段的确定性归一化，不放宽长度、数量、未知字段、非法类型、URL 或来源安全边界。未知/歧义来源仍拒绝。
- 节点可带可选通用 `id`；`ChoiceGroup`/`DatePicker` 的 `id` 是控件身份；`Button` 可带可选 `variant`（仅视觉）。所有文本禁止控制字符与 HTML 标签。

### D4. 数据真实性优先，媒体块必须工具来源

- v2 指令要求：推荐/对比影视动漫等内容时，**先调用现有媒体工具**（`tmdb_search`/`tmdb_discover`/`tmdb_work`/`bangumi_api`/`bangumi_reviews` 等）取得真实数据，再把工具返回字段填入 `MediaCollection`/`MediaDetail`/`ComparisonTable`；不得编造海报、评分、简介、演员。
- 每个 `MediaItem` 必须带 `provider`、`provider_id`、`media_type`、`title`；指令要求显式带 `source_name`（如 TMDB/Bangumi）。仅当 `source_name` 完全缺省时，校验器按受控枚举映射推导（`tmdb→TMDB`、`bangumi→Bangumi`、`local→本地`）；显式空值/非法值仍拒绝。该映射只提供来源标注，不补写媒体事实；其他可选字段缺失即省略而非填充假值。`provider_id` 为可见 ASCII；`rating.source` 在提供 `rating` 时必填。
- v2 指令（component version 6）包含 `MediaCollection` 与 `MediaDetail` 两条完整合法示例；明确媒体卡片最多 6 项、字段尽量简短、`movie` 不写 `episodes`、超过 6 项改用纯文本列表，且每个协议行仅输出一个完整 JSON 对象、尾部禁止多余字符。校验器的 items 上限仍为 12，6 项是提高遵循率的生成约束，不是新的协议上限。
- 工具不可用（未配置 MCP/鉴权失败/无工具）时，指令要求降级为纯 Markdown 推荐，不生成媒体卡片；前端在卡片字段缺失时显示占位而非伪造。
- 服务端校验只做结构与安全（白名单/长度/URL host/来源名/深度/数量），不联网复核内容真伪；真实性由「工具结果注入 + 指令约束 + 来源标注」链保证，真实模型遵循率单独测试与披露。

### D5. 渲染与布局由前端拥有

- 新代码放 `frontend/src/components/rich/`：`schema`/`validate`/`parse`/`layout`/`registry`/`parts`/`components`/`styles`；聊天挂载沿用 `MessageList → RichParts`（与现有 GenuiParts 并列，互不影响）。
- 布局引擎以 CSS 为主：Grid（自适应列）、Carousel（scroll-snap + 键盘/按钮）、Row/Stack、SplitView（窄屏折叠）、Masonry（CSS columns）；限制嵌套深度与高度，避免长页面。
- 媒体卡：海报 2/3 比例、懒加载 + 骨架 + 失败占位；点击在聊天内部展开详情面板（不跳新页面）；键盘可操作；暗色/移动端适配；reduced-motion 关闭位移动效。
- 非法块降级为一行可读提示，禁止把原始 JSON 或任意 HTML 注入 DOM。

### D6. 上下文与多轮连续性

- 权威正文仍保存协议原文；历史投影（Context Engine）把已启用条目的协议行替换为**确定性摘要**（块类型、标题、媒体实体标题+provider id，限长），保留 Markdown 正文，避免每轮重灌整段 JSON。
- 多轮中模型可依赖历史摘要中的实体 id/标题回答「第二部的导演还有哪些作品」。
- 本版不新增消息引用类型：`ui_selection` 语义不变，富内容实体不作为正式引用提交（如后续需要，另立契约扩展 `target` 并双端升级）；这是 R3 的明确范围限制，需在报告披露。

### D7. 自动展示决策由指令完成，不额外调用模型

- 通过 v2 扩展指令（EXTENSION_PROTOCOL，component_id `rich-ui-v2`）注入决策表：简单事实/定义/代码 → Markdown；需要有限选项/确认 → 交互卡；推荐实体 → 媒体卡；多对象比较 → ComparisonTable；数据 → Chart/DataTable；过程/履历 → Timeline/ProcessSteps；复杂组织 → 组合容器。
- 简单问答不得滥用卡片；不得为推荐而编造数据；不使用协议行包裹普通正文。
- 与现有工具调用同一次模型调用内完成，不新增 Run、不新增模型调用、不引入关键词路由。

### D8. 设置与开关

- 部署开关沿用环境变量（`OTAKUNEKO_GENUI_ENABLED` 等，以后端审计为准）；总开关关闭时 capability 不含 genui，服务端不注入、不解析。
- 客户端展示偏好（总开关/展示模式 自动|富内容|纯文本/密度/图片/动画/默认布局/清缓存）保存在本地（localStorage），不改变服务端能力；数据源/API Key 继续由既有 Provider/MCP 配置负责，不复刻到 GenUI 设置页。

## 后果

正面：
- 保留 V1/V2 全部链路与测试，新增内容型富媒体；协议框架可增量扩展内容类型。
- 数据真实来源可追溯（工具链 + source 标注），无额外模型调用与 Run。
- 布局/视觉由前端统一，聊天历史与流式行为一致。

负面/风险：
- 真实模型（尤其弱模型）可能不遵循 v2 协议；遵循率需真实模型矩阵验证并如实披露。
- 服务端仅结构校验，无法证明内容真实性；依赖工具结果与来源标注。
- 媒体海报为热链图片，受第三方可用性/防盗链影响；需要失败占位与可能的后端图片代理（本版不做代理，如实披露）。
- 富内容行更大（≤48 KiB），长回答 token 成本上升；历史投影已压缩缓解。
- 富内容实体不进入正式引用体系，多轮精确「选中第 N 部」以文本/摘要延续。

## 替代方案

- 再调一次模型做 UI 分类/生成：增加延迟与成本，违反「不额外增加模型调用」，拒绝。
- 模型直接输出 HTML/React：XSS 与不可控视觉，拒绝。
- 服务端渲染整段 HTML/RSC：破坏流式与历史恢复，拒绝。
- 为富内容引入独立 RPC/工具协议：超出 R3 范围且复杂度高，拒绝。
- 扩展现有 v1 节点而不升版本：旧客户端无法安全降级，拒绝。

## 验收

- 契约测试：合法块解析/渲染、非法块降级、v1 历史兼容、历史恢复、流式半包、混排 Markdown。
- 端到端：真实聊天页（3000）+ 真实后端 + 既有模型配置；媒体推荐场景出现真实来源卡片（工具可用时），简单问答不出卡。
- 真实模型测试集 10 场景 × 可用供应商，记录是否选 UI/是否成功/虚假数据/降级/耗时；NOT RUN 如实标注。
- 浏览器截图（1440/768/390、明暗）、键盘/ARIA、reduced-motion、性能 vs 纯文本基线与长对话渲染。

## 治理与冻结（2026-12-14）

- `rich-content-v2.schema.json` 是节点/字段/枚举/长度/正则的唯一来源；`backend/scripts/generate_rich_schema.py` 生成 Python/TS 常量，`--check` 为门禁。
- `rich-content-v2.corpus.json` 由双端校验器共同执行，断言 ok/错误码/规范化根对象一致；契约 fixtures 继续作为跨栈样例。
- v2.0 冻结：同主版本仅允许受能力协商保护的可选扩展；不兼容变更升 `specVersion: 3`，按消息持久化版本选择解析器。
- v1 只读、不加新能力；建议至少 2 个稳定版本且不少于 6 个月的保留窗口，删除读取器前须完成历史迁移或接受可读降级。
- 冻结不代表真实模型遵循率已验证；遵循率仍作为独立质量指标披露。
