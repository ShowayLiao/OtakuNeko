# L2 声明式界面 · 本地隔离实验（`frontend/lab/genui`）

> **本地演示，不发送给 Agent。**
> 本 lab 是 F5「组件复用矩阵」与 F6「GenUI 产品契约」的前端验证沙盒：所有回答、组件块、
> 事件流、草稿与提交记录都来自本地脚本 fixture，**不连接后端、SSE、store、真实模型或网络接口**。
> 页面顶部的橙色横幅会持续展示这一提示。

## 启动

依赖复用 `frontend/node_modules`（React 19 / Next 16 / antd 6 / lucide-react），不新增依赖、
不装包、不联网。Windows PowerShell，先切换到 `frontend/`：

```powershell
cd frontend
$env:TEMP = (Resolve-Path .tmp).Path; $env:TMP = $env:TEMP
node node_modules/next/dist/bin/next dev lab/genui -p 4310 --hostname 127.0.0.1
```

- 访问 <http://127.0.0.1:4310/>（仅监听 127.0.0.1）。
- 隔离构建目录：`lab/genui/next.config.mjs` 把 `distDir` 指向 lab 内部的 `.next`，
  不会污染 `frontend/.next`；不启动独立端口以外的服务。
- 结束：`Ctrl+C`，或结束你启动的那个 node 进程。

## 测试（不依赖 dev server）

```powershell
cd frontend
$env:TEMP = (Resolve-Path .tmp).Path; $env:TMP = $env:TEMP
node node_modules/vitest/vitest.mjs run --config lab/genui/vitest.config.ts
```

当前结果：**10 个测试文件 / 89 个测试全部通过，退出码 0**（含 `tests/v11-regressions.test.ts`
的 13 条审计回归与 `tests/v12-regressions.test.ts` 的 14 条 V1.2 回归：场景分区存储、切换场景/
会话隔离、显式重置范围、旧存档拒绝、合法空选、单选约束、去重元组、恢复后快照 id、跨块草稿合并、
日期越界、部分重放、就绪权威等）。
类型检查：`node node_modules/typescript/bin/tsc -p lab/genui/tsconfig.json`（退出码 0；
`next-env.d.ts` 与 `.next/` 由 Next 生成、已 gitignore，首次 `next dev` 后会出现）。

测试覆盖：非法 spec（未知组件 / 未知属性 / 事件处理器属性 / 未知动作 / 超深嵌套 / 超长文本）、
重复事件重放去重且不重置选择、块完成前骨架不可交互、流中断时坏块只降级自己、
草稿单项移除与备注、提交后消息不可变、两个 mock session 隔离与切回恢复、
清空本地存储、主题切换（`data-theme` + antd `ConfigProvider` algorithm）、390 窄屏容器渲染。

## 目录

```
frontend/lab/genui/
├─ app/
│  ├─ layout.tsx          # html 根布局，引入 lab.css
│  ├─ page.tsx            # 挂载 LabApp
│  └─ lab.css             # 复制自 globals.css 的语义 token + lab 自有类名
├─ src/
│  ├─ spec/schema.ts      # 声明式 spec 类型、白名单常量、限制、动作解析
│  ├─ spec/validate.ts    # registry 白名单 + 结构校验 + 归一化
│  ├─ stream/events.ts    # 本地脚本事件队列（text / block / block-ready / ignored）
│  ├─ state/reducer.ts    # 聊天 reducer（消息、块状态、选择、草稿、提交快照、去重）
│  ├─ state/screen.ts     # 页面 reducer（session / theme / viewport / zoom + 委派聊天）
│  ├─ storage/persistence.ts # sessionStorage 命名空间读写（不含自由文本）
│  ├─ theme/theme.ts      # antd ThemeConfig 与 data-theme 同步
│  ├─ render/markdown.tsx # 纯文本 + 代码块安全渲染（不解析 HTML）
│  ├─ render/renderNode.tsx # 9 种原语 → React 渲染（无 innerHTML）
│  ├─ components/         # LabApp / GenuiBlockCard / ComposerPanel / StreamDebugPanel
│  └─ fixtures/scenarios.ts # 两个业务 fixture + 鲁棒性 fixture + 事件脚本
└─ tests/                 # vitest + @testing-library/react（jsdom）
```

## 声明式 spec 协议（lab v1）

```jsonc
{
  "specVersion": 1,
  "root": {
    "type": "Stack",
    "gap": 12,
    "children": [
      { "type": "Heading", "text": "作品比较 · 候选清单", "level": 3 },
      { "type": "ChoiceGroup", "id": "works", "label": "候选作品", "multiple": true,
        "options": [{ "value": "ghost-1995", "label": "攻壳机动队（1995）", "description": "押井守" }],
        "defaultValue": [] },
      { "type": "DatePicker", "id": "watch-date", "label": "观察日期", "defaultValue": "2026-12-20" },
      { "type": "Button", "label": "把作品与日期汇入草稿",
        "action": "addSelectionToComposer", "sources": ["works", "watch-date"] }
    ]
  }
}
```

- **9 种原语**：`Stack`、`Row`、`Grid`、`Heading`、`Text`、`Divider`、`ChoiceGroup`、
  `DatePicker`、`Button`。registry 白名单同时约束「允许的属性」。
- **动作白名单**：仅 `addSelectionToComposer`。模型输出不能直接发送消息、不能触发网络。
- **限制**：最大深度 6、单块节点 60、文本 600 字符、标题 160、标签 120、选项标签 80、
  选项描述 160、选项数 20、子节点 12、引用来源 6、id 64；Grid 列数 1–4、gap ∈ {0,4,8,12,16}。
- **禁止**：`html` / `innerHTML` / `dangerouslySetInnerHTML`、`on*` 事件处理器属性、
  任意函数与 URL。校验失败只降级**该块**为错误占位，相邻正文与其他块照常渲染。
- 块通过 `block-ready` 事件后才可交互；此前显示骨架，不渲染可交互控件。

## 流式模拟、草稿与存储

- **事件脚本**：每个 fixture 一条 `answerId` 的脚本，按 `text → block → block-ready → text`
  顺序逐条投递（自动播放 / 单步 / 重复投递全部）。去重键是无歧义元组
  `["msg", answerId, eventId]`（`ignored` 事件用 `["ignored", eventId]` 独立命名空间），
  不会把含分隔符的 id（如 `"r:1"+"2"` 与 `"r"+"1:2"`）误判为重复，也不会把其他回答的相同
  eventId 误判为重复，更不会重置已有选择；审计面板把被丢弃的事件标为「重复事件，已去重」。
  去重账本只保留最近 400 对键（`EVENT_LEDGER_LIMIT`），长会话重放更早事件可能再次生效，
  这是演示原型的已知取舍。
- **草稿**：卡片底部按钮触发 `addSelectionToComposer`，把控件 id + 选中项 + 日期生成结构化
  reference chips（`{blockId, controlId, values, labels}`）进模拟 Composer。可移除单项、
  补充文字（仅内存，不落盘）、清空；点击「发送（本地模拟）」才 push 一条本地消息，
  消息携带已提交快照引用。相同来源再次改选只更新未提交草稿；已提交消息与快照不可变。
  再次汇入时按来源替换贡献：先把该块来源清空再重新汇入，只移除该来源的旧值（空选是合法的
  「移除该来源」），其他块与附言保留；若没有任何贡献则不能发送。非法来源（未声明的控件）
  会被拒绝且不覆盖当前草稿。
- **sessionStorage**：命名空间 `nkn:lab-genui:v1:`；键按
  `session:<sessionId>::<scenarioId>` 分区，保存 `{version, sessionId, scenarioId, theme,
  selections, committedSnapshots}`，**不保存自由文本输入**。读取必须同时匹配 `sessionId`
  与 `scenarioId`；旧版本无 `scenarioId` 的存档会被拒绝（不做猜测迁移）。两个 mock session
  （`mock-a` / `mock-b`）与两个情景互不继承。切换场景时先保存旧组合、再读入目标组合并从头
  重放，因此场景往返不会清掉任一侧的选择或快照；流尚未重放到的块保留已存选择；块就绪后以
  当前块为准（显式清空同样生效）。恢复的日期按声明 `min`/`max` 重新校验，单选控件恢复/手动
  值超过一个时回退默认或空，越界值不会进入草稿。「重置本次会话」删除该会话所有情景分区，
  刷新不复活；「清空本地存储」只清命名空间内全部键。
- **主题**：`html[data-theme]` / `data-appearance` + antd `ConfigProvider`
  （light=default / dark=dark algorithm，colorPrimary `#ff6600`），切换不重置流与选择。
- **390 窄屏**：工具栏切换「窄屏 390」给 `.lab-shell` 加 `data-viewport="narrow"`，容器收窄、
  卡片纵向重排，仍可正常交互（测试直接断言该容器模式）。

## 契约差异（F6 结论摘要）

1. refs v1 只有 media/quote/image/file，缺少「卡片选择结果」引用类型 → 建议扩展 ref type
   （含 blockId/controlId/values 或 snapshot 引用），lab 暂用本地结构、未映射协议。
2. 需明确三态边界：assistant 输出块参数（事件，不可变）/ 本地未提交交互状态（草稿）/ 用户确认后的
   committed snapshot（引用初始参数，不可变）；lab 已分层，协议仍需定义 snapshot 形状。
3. block instance id / answerId 关联、流中断时 pending 块降级与重连续传去重（lab 用
   `(answerId,eventId)` 去重 + `block-ready` 就绪事件），建议协议显式化 ready/cancel。
4. 历史恢复只恢复 initial params + 已声明选择，自由文本输入不恢复；已提交记录通过快照引用，
   不重渲染、不重新执行动作。
5. 白名单 / 限制 / 动作需服务端权威校验；前端降级只能作为展示层兜底，服务端仍需重校验
   session、权限与资源访问。
6. 选择型动作需要定义：语义 action id、sources 控件 id 列表、Composer 预览/删除/补充与确认发送
   的交互契约；模型不能直接发送消息（`sendToAgent` 不在白名单，示例仅以代码块文本出现）。
7. 安全：禁止 innerHTML/eval/on* 函数/任意 URL；lab 只做纯文本 + 代码块渲染。
8. 版本：`specVersion: 1` 固定，未知版本整块降级；需协议定义版本协商与未知组件的前向兼容降级。

## F5 复用矩阵（lab 实测）

| 类型 | 文件/导出 | 真实消费者 | 依赖与副作用 | 等级 | 可开放属性/事件 | 最小工作量 |
| --- | --- | --- | --- | --- | --- | --- |
| reference-chip 列表 | `src/components/chat/ReferenceChipList.tsx`（default） | Composer 引用区 | `ReferenceView` 业务类型、`Composer.module.css`、缩略图 | B 轻量适配 | references、expandedId、detailIdPrefix、onToggle、onRemove | 抽通用 ReferenceView 或适配层；lab 用本地 chip 复刻 aria/data 语义 |
| 交互面板外壳 | `src/components/chat/InteractionPanel.tsx` | AskUserPanel 等 | CSS module，props 槽位无网络 | A 直接复用 | ariaLabel、title、icon、context、footer、busy | 直接 import 或复制槽位结构；lab 未 import，仅对齐其 header/body/footer |
| 多题交互面板 | `src/components/chat/AskUserPanel.tsx` | 聊天 SSE 提问 | `PendingQuestion` 服务类型、提交回调、网络 | D 业务专属 | — | 不直接复用；只借鉴单选/多选/补充/提交后不可改的交互模型 |
| 媒体卡片/网格 | `src/components/media/MediaPosterCard.tsx`、`MediaPosterGrid.tsx` | 媒体库列表 | `useMediaLibraryStore`、播放进度写入、收藏网络写 | D 业务专属 | — | 不复用；仅参考卡片/网格视觉模式 |
| 语义 token | `src/app/globals.css` | 全站 | Tailwind v4 `@import`、明暗 token | A 直接复用（复制） | `--primary`、`--surface-*`、`--border-subtle`、`--text-*`、`--bg-bubble-*` | 把 token 名与值复制进 `lab.css`，不 import 以免 Tailwind 污染 |
| 聊天阅读列宽 | `src/components/chat/chat-surface.css` | chat 路由 | 纯 CSS，`.chat-page --chat-reading-width` | A/B | 阅读列宽、markdown 表格样式 | 复制 `.chat-reading-column` 宽度模式 |
| 主题 Provider | `src/components/providers/LobeProvider.tsx` | 全站 | `@lobehub/ui` ThemeProvider、antd ConfigProvider、localStorage、matchMedia | C 抽出展示层 | appearance、primaryColor、algorithm | lab 自建最小主题层（ConfigProvider + data-theme），复用其 algorithm/主色思路 |
| Markdown 文本 | 无通用 renderer（F6：仅纯文本 + 代码块） | — | — | E 缺失 | — | lab 实现安全纯文本 + 代码块渲染（不解析 HTML） |

## 已知限制 / 未做项

- 无浏览器工具：只做 HTTP 200 + 关键文案的 `Invoke-WebRequest` 验证，**未做真实浏览器视觉验证**
  （布局、动画、antd 弹层视觉需人工验收）。
- 未实现 L3 iframe/沙箱隔离；lab 单页内隔离，未验证跨进程或跨 origin。
- 历史恢复只恢复选择与已提交快照，**不恢复用户消息与未提交草稿备注**（设计取舍，见契约差异 4）。
- V1.1 及更早的 sessionStorage 存档不含 `scenarioId`，按审计决定整体拒绝读取、不做猜测迁移，
  升级后需用「重置本次会话」清理；同一来源的多次提交仍以单条快照+最后来源 chip 表示，来源
  身份未进入 draft 数据结构（V2 API 面再处理）。
- 未接真实 SSE / store / 后端；未做服务端权限与资源重校验（lab 不发送任何数据）。
- 未做多语言、无障碍完整审计、多次提交的撤销；未实现协议版本协商。
- 依赖 `frontend/node_modules` 与 Next 16 dev server；测试用 vitest 4 + jsdom（非浏览器）。

## 安全声明

本目录之外的任何文件都未修改；lab 不发起网络请求、不读写后端、不执行模型输出中的代码、
不把自由文本写入持久化存储，也不向 Agent 发送任何内容。
