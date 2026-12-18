# 全局作品详情弹窗信息架构与 UI 优化实施报告

日期：2026-11-29
范围：`frontend/` 媒体详情弹窗、媒体助手入口、相关共享样式与测试
结论：P1–P10 的界面与交互改造已落地并通过类型检查、Lint 与 54 个测试文件 / 529 个用例；P11.5 的真实浏览器与响应式视觉验收未执行（环境无可用前后端实例），详见「未完成事项」。

## 1. 当前问题与根因

改造前的 `MediaDetailModal.tsx`（383 行）并没有任务书中提到的三个标签页，而是单列滚动布局，问题根因是「同一信息多处展示 + 业务模块分组」：

- 顶部已经展示个人评分、社区评分、收藏状态；下方「我的收藏记录」再次展示收藏时间/更新时间/进度，造成重复。
- 概览、我的收藏、AI 助手若按模块分页，用户需要切页才能看到最常用的简介/进度/评价；本次直接收敛为「概览 / 详细资料」。
- 顶部元信息行拼接了 `entityKindLabel`，会渲染出无信息量的「作品」；制作公司/年份等也无处安放。
- 观看进度只是 MetaRow 中的一行文字（`2 / 5 集`），缺少进度条、+1、完成/搁置/未知总数等语义。
- AI 区域只有「与 AI 讨论作品」「加入观看计划」两个业务按钮，没有作品点评/偏好分析/相似推荐入口；后端也确实没有对应的点评/推荐接口。
- 收藏时间、更新时间、进度占三行大区块，纵向空间浪费；评价区有常驻的 AI 边界说明文字。
- 详情弹窗内大量内联样式，没有统一的详情类名与断点，窄屏适配无法收敛。

## 2. 最终信息架构

顶部（两个标签共享，只渲染一次）：

- 封面（`MediaPoster`，2:3）、标题、原始名称；年份 · 媒体类型 · 集数/卷数；题材标签。
- 个人评分（星标 + 分数 + 「我的评分」，点击复用 `MediaRatingDialog`）与社区评分（分数 + 来源名，如「Bangumi 评分」）。
- 收藏状态 `MediaStatusControl`；「与 AI 讨论作品」「加入观看计划」；外部平台链接；右上更多菜单（`MediaActionMenu`）与关闭按钮。

概览（默认）：

1. 作品简介（有内容才渲染；支持行数折叠、展开/收起）；
2. 观看进度（数字 + 进度条 + 快捷 +1 + 编辑入口 + 语义提示）；
3. 我的评价（原位编辑，草稿在标签切换间保留）；
4. AI 作品助手（紧凑三卡：作品点评 / 偏好分析 / 相似推荐）；
5. 收藏与更新时间（`收藏于 YYYY.MM.DD · 更新于 YYYY.MM.DD`，仅真实字段）。

详细资料：

- 发行信息（发行日期、平台、单集时长、Bangumi 排名）；
- 关联作品（前作/续作/外传等，点击复用 `openMediaDetail`）；
- 数据来源（来源名称、更新时间、「查看来源」外链）；
- 整页无有效内容时显示「该作品暂无更多资料。」。

去重结果：个人评分、收藏状态、年份/类型/集数/标签、个人评价、观看进度、AI 助手均只出现一次；底部不再出现「与 AI 讨论作品」「加入观看计划」。

## 3. 实际修改文件

| 文件 | 变更 |
| --- | --- |
| `frontend/src/components/media/MediaDetailModal.tsx` | 完全重写：顶部共享信息 + 概览/详细资料双标签、进度条、+1、评价原位编辑、AI 紧凑卡片、详细资料 dl、响应式类名 |
| `frontend/src/components/media/MediaProgressDialog.tsx` | 新增「清除进度」（真实删除进度记录，成功后同步缓存并关闭） |
| `frontend/src/services/media/mediaLibrary.ts` | store 新增 `forgetProgress(mediaId)`，用于删除记录后清理缓存 |
| `frontend/src/services/media/displayModel.ts` | `MediaMetadata` 增加 `releaseDate/runtimeMinutes/rank`；新增 `relationLabel`、`MediaRelationInfo/MediaSourceInfo/MediaDetailExtras` 与 `mediaDetailExtras()`、`communityProviderName()` |
| `frontend/src/features/MediaAssist/index.tsx` | 新增 `ask()`/`shareToNewChat()` 与 `MediaAssistShortcuts`（三项紧凑入口，预填 Agent 提问并携带作品引用）；`discuss()` 行为保持不变 |
| `frontend/src/features/MediaAssist/chatReference.ts` | 新增待消费的提问文本队列 `queueMediaChatPrompt/consumeMediaChatPrompt` |
| `frontend/src/components/chat/ChatInput.tsx` | 挂载与引用事件时消费提问文本，写入输入框（同时写入草稿） |
| `frontend/src/services/media/externalLinks.test.ts` | 补 `MediaMetadata` 新字段的 fixture |
| `frontend/src/app/globals.css` | 新增 `.media-detail*` 全部样式、断点、focus-visible 与 reduced-motion 规则 |
| `frontend/src/components/media/MediaDetailModal.test.tsx` | 新增 7 个组件测试（标签、去重、概览内容、详细资料、草稿保留、+1、未知总数） |

未修改后端、数据库、HTTP 契约、Provider、收藏同步规则；工作树中既有的其他未提交改动未被触碰。

## 4. 复用、修改与删除

复用（未改动业务语义）：

- `MediaPoster`、`MediaActionMenu`、`MediaStatusControl`、`MediaRatingDialog`、`MediaProgressDialog`、`MediaExternalLinks`、`MediaAssistActions`、`MediaRatingDialog`；
- `advanceProgress`（+1）、`updateCollectionReview`、`updateCollectionStatus`、`updateCollectionRating`、`loadProgress`、`primaryProgressRecord`；
- `openMediaDetail/closeMediaDetail` 全局详情控制器；外部链接 registry/resolver；antd `Modal/Button/Tag/Input/Skeleton/Empty` 与现有 Design Token。

修改：

- `displayModel` 补充发行/时长/排名字段与关联作品、来源的展示模型；
- 详情弹窗整体重写（原 383 行单列布局被替换）；
- 评价区删除常驻「AI 生成内容与个人评价分开保存…」说明，仅保留原位编辑与保存失败提示；
- 顶部元信息删除通用 `entityKindLabel`（不再出现「· 作品」）；社区评分标明来源。

删除：

- 原「我的收藏记录」独立区块与其中的重复收藏状态；
- 原底部重复的「与 AI 讨论作品」「加入观看计划」按钮；
- 原「AI 生成内容与个人评价分开保存」常驻说明；
- 标签页方案中的「我的收藏」「AI 助手」独立页签（从未作为独立标签存在，直接以新结构落地）。

## 5. 观看进度与收藏状态的数据语义

- 收藏状态（`planned/in_progress/completed/on_hold/dropped`）与观看进度是两个独立维度：修改收藏状态不会清除进度；进度达到上限也不会自动把收藏状态改成「看过」。代码只读取真实字段，不做联动推断。
- 进度来源优先级：store 中的 `progress`（含 +1 的乐观更新）> 收藏记录的进度摘要；`null` 表示未记录，与「明确记录 0 集」区分（0 显示 `0 / 总数` 且可 +1）。
- 总集数未知（记录存在、`total=null` 且元数据无集数）：显示「N 集已观看」与空轨道，不生成百分比、不编造总数；此时仍提供 +1 与编辑。
- 总集数已知且未达上限：`当前 / 总数` + 进度条 + 「下次观看：第 N+1 集」；达到上限或 `completion` 记录：显示「全部完成」，隐藏 +1。
- 搁置/放弃：保留上次进度，进度条用中性色（`data-tone="muted"`），不提供活跃 +1，可经编辑入口修正。
- 不适用进度的作品（music、未收藏的 game）隐藏该区块。

## 6. +1 与并发安全

详情中的 +1 与收藏卡片共用 `mediaLibrary.advanceProgress`：

- 每个作品一条串行链（`advanceChains`），避免连点并发；
- 每次点击生成独立幂等键（`adv:${intent}:${newIdempotencyKey()}`），失败/409 后比较 `watchedAtAttempt` 防止重复推进；
- 先读取服务端最新进度再写入，带 `expected_revision`；成功后乐观更新 store，收藏卡片立即同步；
- 失败时回滚为服务端视图并用 `message.error` 反馈；对「已到达已知总集数。」做静默处理（按钮此时已隐藏）；
- 写入后由 `syncItemProgress` 同步收藏项摘要，刷新页面后以服务端数据为准。

编辑进度复用 `MediaProgressDialog`（绝对数值 + 步进，不随拖动连续写）；本次新增「清除进度」使用 `progressService.deleteRecord(mediaId, progress_id, revision)`，成功后 `forgetProgress` 并清空收藏摘要。

## 7. AI 作品助手精简方式

- 保留概览底部的「AI 作品助手」标题、Sparkles 图标与三张横向等宽卡片；卡片结构改为「图标 + 功能名称 + 右箭头」，删除描述文字（描述移入 `title` 与 `aria-label`）。
- 卡片高度约 42px、透明背景、1px 主题边框、8px 圆角、8px 间距；宽屏三列，≤720px 两列，≤420px 单列；整卡可点击。
- 点击后不是伪造结果，而是通过既有 Agent 对话通道：清空引用意图 → 排队提问文本 → 排队作品引用 → 跳转聊天页，输入框出现胶囊并把问题预填入；Agent 侧可用 `media_get_detail`、`media_get_relations`、`library_query` 等既有工具回答。未新增模型调用通道、未新增 Service。
- 顶部「与 AI 讨论作品」入口保持原形态，不与底部卡片重复。

## 8. API / 数据库契约

未修改任何 API、数据库结构或领域枚举。新增的关联作品/发行信息/来源展示全部来自现有 `MediaDetails`（`source_values`、`external_refs`、`ratings`、`relations`）字段；未新增上游请求。

## 9. 实际执行测试与结果

均在 `frontend/` 下执行：

| 命令 | 结果 |
| --- | --- |
| `pnpm exec tsc --noEmit` | PASS（无输出） |
| `pnpm exec eslint <9 个改动文件>` | PASS |
| `pnpm exec vitest run src/components/media/MediaDetailModal.test.tsx` | 7 passed |
| `pnpm exec vitest run` | 54 files / 529 tests passed（约 33s） |
| `pnpm exec next build` | PASS（Next.js 生产构建完成，路由表正常输出） |

既有 stderr 警告（非本次引入）：collections 测试的 `Received true for a non-boolean attribute danger`、ChatInput 测试的 `NaN is an invalid value for the height css style property`。

新增测试覆盖：仅两个标签且默认概览；顶部评分/身份唯一、无「· 作品」、无「我的收藏记录」；概览的简介/`2 / 5 集`/「下次观看：第 3 集」/紧凑 AI 卡片无描述文字/收藏与更新时间；详细资料的发行日期、平台、时长、排名、关联作品、来源与「查看来源」，overview 面板 `hidden`；切换标签保留未保存评价草稿；+1 调用 `advanceProgress`；未知总数显示「12 集已观看」且无 `progressbar`。

## 10. P0–P11 完成情况

- P0 现状审计与复用确认：完成（读取仓库规范、仓库状态、详情弹窗/控制器/元数据/简介/评分/进度/评价/菜单/外链/AI 入口/Assist/主题与缓存；确认后端无 staff、翻译、点评/推荐接口）。
- P1 标签结构：完成（概览/详细资料，默认概览，顶部共享，面板常驻 DOM 不丢状态）。
- P2 顶部区域：完成（封面/标题/原名/年份·类型·集数/标签/双评分/状态/外链/更多/关闭；标题右侧预留关闭按钮空间；鼠标点击不出现大外框，键盘 focus-visible 保留）。
- P3 简介：完成（概览首块、14px/1.7、默认 5 行折叠、展开/收起、无简介时隐藏）。翻译入口未实现：仓库无翻译能力，未伪造。
- P4 进度：完成（数字/轨道/单位/提示/+1/编辑/清除/未知总数/搁置/放弃/完成/不适用类型/收藏卡片同步）。
- P5 评价：完成（单处展示、原位编辑、保存/取消/失败、草稿保留、无常驻 AI 说明；AI 不写评价的既有行为未变）。
- P6 AI 助手：完成（保留区域与位置、紧凑三卡、无描述文字、真实 Agent 提问、响应式三/二/一列）。
- P7 收藏时间：完成（合并为低强调一行，缺失字段不显示）。
- P8 详细资料：完成（发行信息/关联作品/来源；无数据字段隐藏；不使用 UUID、原始枚举作为展示）。制作人员（导演/声优/公司）整组隐藏，因上游无该字段。
- P9 布局/主题/响应式：代码与样式完成（860px、85vh 滚动、间距收敛、轻量标签下划线、Token 主题色、断点 720/560/480/420、focus-visible、reduced-motion）；真实浏览器视觉验证未做。
- P10 状态一致性与边界：完成（复用既有 store 与写接口，无第二套状态；未新增媒体 Service/MCP/AI 通道；未改领域枚举）。
- P11 测试：单元/组件测试、类型检查、Lint、生产构建完成；浏览器与多分辨率视觉验收 NOT RUN（见下）。

## 11. 浏览器与响应式验证（未执行，如实标注）

未执行 `P11.5` 的实机浏览器验证：当前环境没有可用的前端开发服务器与真实后端数据（端口 3000 上的监听并非本应用，HTTP 请求被直接关闭），启动完整前后端栈并登录真实账号不在本轮可执行范围。因此：

- 1920/1440/1024/768/390/360 各断点、长标题/长简介/长评价、浅色/深色/自定义强调色、Popover 与更多菜单定位、弹窗内滚动，均未获得真实浏览器截图或交互结论；
- 已做的是 jsdom 组件测试 + 静态 CSS 断点审查，不能替代视觉验收；
- 建议后续在有运行实例的环境中按 `docs/frontend-qa/` 的清单补测并记录截图。

## 12. 未完成事项与阻塞

1. 简介翻译：仓库没有翻译能力/缓存，任务书要求不新建模型通道，故不提供翻译入口；若后续 Assist Service 提供翻译，可在简介标题右侧接入。
2. 制作信息：Bangumi/TMDB 未入库导演、声优、制作公司等 staff 字段，详细资料只显示真实存在的数据；补齐需要 Provider 解析与数据入库，属于上游数据缺口。
3. AI 结果内嵌展示：当前只有 Agent 对话通道，没有「在详情内展示点评/推荐结果」的既有组件；本轮按「真实可执行」原则改为跳转新对话预填提问，未伪造结果区。
4. 真实浏览器/响应式视觉验收：（原因见上）NOT RUN。

## 13. 与指令的差异及理由

- 「概览/详细资料两个标签页」：原实现没有标签页，按目标新建；两个面板都保持挂载（hidden 切换），以满足「切换不丢草稿/进度编辑态/AI 结果」的约束，避免每次切换重建。
- 详细资料的「制作信息」组：上游无数据，整组不渲染，而非展示「暂无资料」占位；符合 P8.6。
- 「关联作品」只能紧凑文字引用：`MediaSummary` 不含封面 URL，避免为引用再发请求，未显示封面。
- 社区评分来源：使用现有 `RatingView.provider` 标注（如 Bangumi），未假设所有社区评分都来自 Bangumi。
- AI 三个入口：不新增详情内结果面板；复用 Agent 对话（作品引用胶囊 + 预填提问），既是真实能力，也避免重复模型基础设施。
- 清除进度：任务书 P4.11 要求「必要的清除进度操作」，因此在共享的 `MediaProgressDialog` 中新增真实删除，而非仅做 UI 占位；收藏卡片与该弹窗共用同一能力。

## 14. 后续建议

- 在可运行环境按 `docs/frontend-qa/` 清单补 P11.5 视觉与响应式验收（含深色、自定义强调色、长文本、Popover 定位）。
- 若产品需要详情内 AI 结果展示，应先在 Assist/Agent 侧定义可复用的结果协议，再接入详情，而不是在组件层直接调用模型。
- 若需要制作人员、译者、声优信息，应扩展 Provider 字段与投影（后端），本轮不扩大到数据采集。

## 15. 视觉迭代（用户反馈后）

- 颜色：详情弹窗相关强调色由旧品牌橙 `var(--primary)`（`globals.css` 中 `#ff6600`）改为应用全局主题强调色 `var(--ant-color-primary, #0072f5)`（`LobeProvider` 把设置项写入根节点变量；默认 #0072F5，支持自定义强调色）。替换范围：`frontend/src/app/globals.css` 全部媒体区块（卡片 +1 与焦点、外链、详情评分星、选中标签下划线、标题图标、进度 +1 与进度条、链接、关联作品、来源链接、AI 卡片焦点、关闭按钮与按钮 focus）及 `frontend/src/components/media/MediaStatusControl.tsx` 收藏状态胶囊文字色；非媒体区（如 `ch-icon-button`）保持不动。
- 进度：总集数改为「进度记录 `total` → 收集元数据集数/卷数」回退，修复「记录未带 total、上游明明有集数却只显示文字」的情况；完成态显示 `N / N 集` + 右侧 `全部完成`（`CheckCircle2`），与设计图一致；提示文案统一为「尚未填写观看进度 / 保留上次观看进度 / 总集数暂未确定，不显示百分比进度条。 / 下次观看：第 N 集」。
- 新增测试：进度记录缺 total、元数据有集数时渲染 `2 / 5 集` 与进度条（`aria-valuenow=2`、`aria-valuemax=5`）。
- 本轮复验：`pnpm exec tsc --noEmit` PASS；`pnpm exec eslint src/components/media/MediaDetailModal.tsx src/components/media/MediaDetailModal.test.tsx src/components/media/MediaStatusControl.tsx` PASS；`pnpm exec vitest run src/components/media/MediaDetailModal.test.tsx` → 8 passed。真实浏览器视觉验收仍 NOT RUN（原因同上）。
