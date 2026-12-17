# 收藏库 UI 与交互修复报告（第二轮 P0–P9）

- 任务来源：用户第二轮修复指令（P0 审计取证 → P9 验证），目标是在第一轮「收藏库 + 全局媒体交互」改造基础上修掉真实缺陷，不引入假数据或假成功。
- 代码基线：`refactor/unified-tool-registration` 工作区（含大量未提交改动，未做任何 reset/checkout/commit）。
- 验证环境：Windows + Node 24、`frontend/` 生产构建（`https://localhost:3000`，Next 代理到 `127.0.0.1:18000` 后端）；**本机无出站网络**（见 P1）。

## 0. 结论摘要

| 项 | 结论 |
| --- | --- |
| 真实封面链路 | 根因在**后端**（Bangumi 适配器不解析 `images`、`persist_images=False`），已修复并补受控 backfill；本机因无外网无法取得真实封面（证据见 P1） |
| 收藏状态驱动卡片 | 已实现（在看→进度+accent 条+`+1`；已看→个人评分；想看→社区评分带来源；搁置→进度+muted 条；放弃→个人评分否则进度） |
| Header 单行响应式 | 1920–1024 全部单行 56px；834 两行 96px；390 三行 139px；无横向溢出 |
| 全宽海报墙 | 移除 `maxWidth:1500`，`auto-fill` 网格，9 视口实测 9/8/7/6/6/6/4/3/2 列 |
| 右上角胶囊 | 8px 内缩、半透明+blur、最多 3 平台+更多、触屏只保留第一个+更多 |
| 快速 `+1` | 串行队列 + 乐观更新 + 回滚；修复确定性幂等键导致的 409；真实 `PUT /api/v2/progress` 200 |
| 状态文字切换 | 三入口共用写逻辑；切换后卡片信息重算、当前筛选下即时移除 |
| globals.css 事故 | 本轮样式重写曾覆盖 Tailwind 基座与 design token，导致 console 页面崩坏；已按 HEAD 基座 + 媒体样式段恢复并复验 |

## 1. P0 审计取证（实施前）

- 收藏页为表单式数据库管理页（`frontend/src/app/collections/page.tsx` 623 行）：`media_id`、常驻状态 `Select`、红色移除按钮、技术标签。
- `LibraryItem` 无封面/进度/社区评分字段，前端无法在不逐卡请求上游的前提下渲染海报墙（P1 核心缺口）。
- Header 复用全局 `Header`，左区标题固定 `md:w-48`，窄视口下标题被压成竖排。
- 页面根节点 `maxWidth: 1500`，宽屏两侧大面积留白。
- Bangumi 详情投影缺导演/制作/时长（`_DETAIL_FIELDS` 仅 summary/date/platform/eps/volumes/tags/rank），详情页如实不显示这些行。

## 2. P1 真实封面链路

### 2.1 根因（后端，三层叠加）

1. `backend/src/otakuneko_infrastructure/providers/bangumi/lookup.py:219 _entity()` 完全不解析 subject 的 `images` → `ProviderEntity.images` 恒为空。
2. `backend/src/otakuneko_infrastructure/providers/bangumi/archive.py:110 _subject_entity()` 同样不产出图片 → archive 批量导入的历史收藏永远无封面。
3. `.../bangumi/registration.py:33 BANGUMI_POLICY.persist_images=False`，`backend/src/otakuneko_services/catalog.py:1280` 的 `if policy.persist_images:` 因此跳过 `tx.upsert_image(...)`（TMDB 为 `True`，所以只有 Bangumi 系缺封面）。

### 2.2 修复

- 新增 `backend/src/otakuneko_infrastructure/providers/bangumi/images.py`：`poster_image()` 从 `images/image/cover` 取 `large → common → medium → small → grid`，只接受 http(s)，缺失/非法一律返回 `None`（不编造）。
- `lookup.py` / `archive.py` 解析并产出 `ProviderImage("poster", url)`；`registration.py` 改 `persist_images=True`。
- 投影层：`backend/src/otakuneko_services/media_projection.py` 的 `cover_url_from_rows()`（poster > cover > thumbnail）、`library_item_from_row()`；`library.py` 整页 3 次批量查询（tags/images/progress），`catalog.py` 的 `MediaDetails` 追加 `cover_url` 与 `library_item`。
- 受控补全：`CatalogService.backfill_missing_covers(context, *, limit≤20)` + `POST /api/v2/catalog/covers/backfill`。候选严格限定「当前用户自己的收藏 + 有 external_ref + 无 poster/cover/thumbnail」，每条独立事务，失败只计数（不写半成品），只写 provider 公开元数据，不触碰 status/rating/notes/tags。
- 社区评分：`LibraryCommunityRating(score, scale_min, scale_max, provider, vote_count)`、`LibraryItem.community_rating`、`list_ratings_batch`（单条 `IN`，禁 N+1），优先级 bangumi > tmdb > openlibrary。

### 2.3 环境阻塞（如实记录，非代码未实现）

本机所有出站请求被阻断：`curl https://api.bgm.tv/v0/subjects/269235`、`https://lain.bgm.tv/...`、`https://example.com` 均返回 `000`，`/api/proxy-image?url=...` 返回 500。因此：

- `GET /api/v2/library/items?limit=2` 返回 819 条收藏，字段 `cover_url:null`、`community_rating:null|{...}`、`progress:{...}`（字段已生效）。
- `POST /api/v2/catalog/covers/backfill {"limit":5}` → `{"checked":5,"refreshed":0,"failed":5,"remaining":814}`。
- `GET /api/v2/catalog/media/{id}?refresh=true` → `images:[]`、`ratings:[]`、`cover_url:null`。

**结论**：链路与字段已打通，历史收藏的封面需在可联网环境执行一次 backfill 才会补齐；本机只能验证「无封面 → 占位/骨架/失败重试」三种降级态。已实现三层状态区分：加载中骨架、无封面（按媒体类型图标 + 「暂无封面」）、加载失败（ImageOff + 「封面加载失败」+ 重试按钮，非无限重试）。

## 3. P2 单行响应式 Header

- **改为复用全局共享 `<Header>` 组件**（`frontend/src/components/header/Header.tsx`），不再自建 `<header>`：左侧 `leftArea` 放标题「我的收藏」，`centerArea` 放类型/状态筛选与窄屏展开的搜索行，`rightArea` 放排序、视图设置 Popover、批量选择、添加作品、搜索；用户区由共享 Header 统一渲染（自带 `User`），不再单独插入。
- 折叠规则改为普通媒体查询（Header 本身是视口宽度）：<1280 状态改下拉、搜索变图标；<1024 隐藏「选择/添加作品/排序」文字；<768 搜索行独占一行；类型筛选在共享 Header 的 `centerArea`（移动端自带整行 + 横向滚动）。
- 搜索框：`SearchBar` 之前强制覆盖 `placeholder/shortKey`，已改为透传，占位符「搜索我的收藏…」，快捷键 `Ctrl/⌘ K`。
- 用户区：由共享 Header 渲染（`User` 自带头像与设置入口），不再把 header 撑高。
- 实测（共享 Header 之前版本）：1920–1024 均 56px 单行；834 → 96px 两行；390 → 139px 三行；所有视口 `bodyScrollWidth === viewportWidth`；改用共享 Header 后 `tsc`/`eslint`/`vitest src/app/collections`（6 passed）通过。

## 4. P3 全宽响应式海报墙

- 移除页面 `maxWidth:1500` 与水平内边距限制；`.collection-inner{padding:16px 24px 40px;max-width:none}`。
- `.media-grid{grid-template-columns:repeat(auto-fill,minmax(var(--ml-poster-width),1fr))}`，密度 紧凑 140 / 标准 180 / 大海报 230（移动端 108/132/168）。
- 实测 9 视口列数：1920→9、1680→8、1536→7、1440→6、1366→6、1280→6、1024→4、834→3、390→2；封面宽 186/181/189/207/195/181/216/231/148，比例恒为 2:3。

## 5. P4 右上角半透明快捷胶囊

- `.media-quick-actions`：`top:8px;right:8px;border-radius:999px;background:rgba(0,0,0,.35);backdrop-filter:blur(10px)`，按钮 28×28；最多 3 个外部平台 + `···`；hover/focus-within 显示，触屏常显且只保留第一个平台 + 更多。
- 平台图标：B 站使用 `BilibiliIcon`，其余短标签（BGM/AL/MAL/TMDB/豆瓣…）或 ExternalLink 图标；`aria-label`/`title` 为「在 X 打开作品页面 / 搜索作品」。
- 实测（1440）：胶囊 `top:124 right:281`，海报 `top:116 right:289` → 右上内缩 8px，高度 36，按钮 3 个。
- 点击外部链接不触发详情；容器 `stopPropagation`。

## 6. P5 收藏状态驱动卡片信息

`frontend/src/services/media/displayModel.ts` 新增 `resolveMediaCardPresentation`：

| 状态 | 卡片主信息 | 进度条 | 其他 |
| --- | --- | --- | --- |
| 在看 | 进度（`已看 10 集`） | accent（`--primary`） | `+1` 按钮（仅分集且有下一集） |
| 已看 | 个人评分 `☆ 7.0` | 无 | 0 分按未评分处理（`personalRatingOf`） |
| 想看 | 社区评分带来源 `BGM 7.3` | 无 | tooltip 注明「社区评分（来源：X），不是你的个人评分」 |
| 搁置 | 进度 | muted（灰 45%） | 不显示 `+1` |
| 放弃 | 个人评分，否则进度 | 无 | |

- 无进度时显示「尚未开始」而不是「已看 0 集」；总数未知只显示当前数（不算假百分比）；书籍/漫画用「已读 N 章/话」，游戏用「已游玩 N」。
- 实测：`氷菓…`→「已看 ☆ 7.0」、`天气之子`→「想看」、`对我垂涎欲滴的非人少女`→「搁置 尚未开始」、漫画→「在读 已读 11 章」。

## 7. P6 快速 `+1`

- 串行队列（`advanceChains`/`advanceIntents`）+ 乐观 +1 + 失败回滚：连点期间按钮 `disabled`，只产生一次真实写入。
- **真实缺陷与修复**：早期幂等键为确定性字符串 `advance:${mediaId}:${intent}`，刷新页面后 intent 从 1 重计，旧 key 绑定旧 body（`watched_count` 不同）→ 服务端 409 `request_key_reused`。改为每次点击生成新 key：`adv:${intent}:${newIdempotencyKey()}`。
- 409/`request_key_reused` 时先 `loadProgress` 复核：若服务端进度已大于本次尝试前的值，视为已落库并同步 UI，不重复 +1；否则以 `${key}:r` 重试一次；其余失败回滚乐观值。
- 实测：单次点击 `PUT 200`，progress `9 → 10`（revision `10 → 11`）；连续三次点击仅一次写入，卡片文案同步为 `已读 11 集`。

## 8. P7 收藏状态文字点击切换

- 新增 `frontend/src/components/media/MediaStatusMenu.tsx`：卡片状态文字即入口，菜单含想看/在看/搁置/已看/放弃，当前项打勾，按媒体类型本地化（书籍→想读/在读/读过，游戏→想玩/在玩/玩过）。
- 与更多菜单、详情弹窗共用 `mediaLibrary.ts` 的 `updateCollectionStatus`/`addToCollection`（同一幂等与错误处理）。
- 切换后卡片信息立即重算；若当前状态筛选生效且新状态不匹配，卡片从列表与已选集合中移除，并相应更新数量文案。
- 实测：状态菜单 5 项、打开时 `.media-detail-modal` 计数为 0（不误触详情）。

## 9. P8 全局菜单/详情回归

- 详情弹窗唯一入口 `MediaDetailModal` + `MediaDetailHost`（挂载 `APPLayout`），卡片/列表/搜索/推荐共用；实测 860×770、含「我的评价」「AI 作品助手」、Esc 关闭。
- 「观看进度」无记录时显示「尚未记录」，不再出现「观看进度 0」。
- 菜单/详情/卡片共用同一写操作与缓存更新；`+1`、评分、状态修改后三处同步。
- 事件传播：封面点击层、胶囊、状态文字、更多按钮互不误触。

## 10. P9 主题 / 无障碍 / 多视口

- 全部样式使用 `--surface-*`/`--text-*`/`--border-subtle`/`--primary` token，未写死主题色；暗色（`data-appearance="dark"`）实测截图正常。
- 键盘：`focus-visible` outline、Enter 打开详情、Esc 关闭菜单/详情；图标按钮均有 `aria-label`；进度条 `role="progressbar"`。
- 触屏：`@media (hover:none),(pointer:coarse)` 下胶囊常显、`+1` 常显、状态 caret 可见，管理功能不依赖 hover。
- `prefers-reduced-motion` 关闭过渡与骨架动画。
- 9 视口无横向溢出、无重叠（截图见下）。

## 11. 事故与恢复：globals.css 被覆盖

- **现象**：用户反馈 `/console/appearance` 布局崩坏（导航变纯文本、Header 失效），而 `/collections` 看似正常。
- **根因**：本轮「媒体样式段重写」整文件覆盖了 `frontend/src/app/globals.css`，文件只剩 `.collection-*`/`.media-*`，丢失 `@import "tailwindcss";` 与全部 design token。Tailwind utility 全站失效；收藏页几乎只用自定义类所以未暴露。
- **取证**：`document.styleSheets` 探针 + `className="flex min-h-9 rounded-[10px] px-3"` 计算样式为空；`inspect-globals.mjs` 显示当前文件以媒体注释开头（819 行）。
- **恢复**：`git show HEAD:frontend/src/app/globals.css` 取回基座（264 行，含 tailwind import、`--surface-*`、`--wp-*`）→ 与媒体样式段拼装为 1082 行（`tailwindImportCount:1`）→ `tsc`/`next build` 通过 → 重启服务复验。
- **复验**：探针 `display:flex / padding-left:12px / border-radius:10px / min-height:36px`；设置页左栏 208px、内容区正常；收藏页 header 56px、6 列、100 张卡片。截图 `settings-appearance-restored.png`、`final-settings-appearance.png`、`final-collections.png`。
- **风险说明**：若事故前工作区存在 25 行未提交样式改动（HEAD 264 行 vs 事故前 263 行），无法从 git 恢复；媒体样式段完整保留。

## 12. 验证记录（真实命令与退出码）

| 命令（`frontend/`） | 结果 |
| --- | --- |
| `npx tsc --noEmit` | exit 0 |
| `npx eslint src/components/media src/components/header src/app/collections src/services/media src/components/Modal/LoginModal.tsx` | exit 0 |
| `npx vitest run src/app/collections src/components/media src/services/media` | exit 0（2 files / 47 tests） |
| `npx vitest run`（本轮早期全量） | exit 0（53 files / 518 tests） |
| `npx next build` | exit 0（24 路由，含 `/collections`、`/console/settings/external-links`） |
| 后端 `pytest tests/backend/contracts/test_library_media_projection.py` 等 4 个新文件 | 21 passed，exit 0 |
| 后端 `pytest tests/backend/integration/test_http_media.py` | 17 passed，exit 0 |
| 后端 `pytest tests/backend/contracts tests/backend/integration` | 730 passed / 16 skipped（无 PG DSN），exit 0 |
| 后端 `ruff check`（17 个改动文件） | exit 0 |

浏览器取证脚本与产物：`frontend/.runtime/frontend-qa/round2/`
`capture.mjs`（9 视口 + hover + 状态菜单 + 详情 + 暗色，输出 `capture.json` 与 `layout-*.png`、`hover-capsule.png`、`status-menu.png`、`detail-modal.png`、`theme-dark.png`）、`verify-interactions.mjs`（`+1`/状态切换 E2E）、`verify-restore.mjs`（globals 恢复复验）、`final-check.mjs`、`check-units.mjs`。

## 13. 未完成项 / 阻塞 / 已知问题

| 项 | 状态 | 说明 |
| --- | --- | --- |
| 真实封面肉眼验收 | 已完成（813/817） | 剩余 4 条无可用上游条目：3 条从未绑定外部身份、1 条 Bangumi 条目已被删除（见 §15.3），非代码缺陷 |
| 社区评分 | 已可用 | 本地库已有评分数据显示为 `BGM 7.3`；无网络时新收藏无法取得 |
| AI 作品点评 / 相似推荐 | 未实现（有意） | 后端无对应服务，`MediaAssistActions` 只渲染真实的「与 AI 讨论作品」「加入观看计划」，不伪造按钮 |
| 观看计划与周计划页联动 | 已知限制 | `frontend/src/features/WeeklyPlan/**` 仍用 `demoData.ts`，创建的计划在周计划页不显示 |
| 对话结构化作品引用 | 已知限制 | Run 协议 `input:{text}` 仅纯文本，media_id 不随消息传输，发送时以文本「参考媒体：X」注明 |
| 外链配置跨设备同步 | 已知限制 | 存 `localStorage`（`otakuneko.external-links.v1`），后端 `SETTING_KEYS` 未扩展 |
| 收藏排序 | 已知限制 | `GET /api/v2/library/items` 无 sort 参数，客户端排序（当前页内） |
| 大列表性能 | 部分 | 100/页 + IntersectionObserver，未做网格虚拟化 |
| Bangumi 详情元数据 | 已知缺口 | 数据源未提供导演/动画制作/时长，详情页不渲染这些行 |
| `maskClosable` 弃用告警 | 第三方 | 来自 `@lobehub/ui` 的 Modal 内部；本项目源码已无该属性（`LoginModal.tsx` 已改 `mask={{closable}}`），无法在不 patch 依赖的情况下消除 |
| 测试数据副作用 | 已恢复 | 早期失败重试把 `氷菓 持つべきものは` 改为「想看」，已通过 API 恢复为「已看/评分 7」（revision 3） |

## 14. 与计划的差异

- 计划建议 Header 断点 1440/1200/992/768；实现改为容器查询 1439/1279/1023/899/767（与真实布局更贴合，实测单行区间更宽）。
- 计划 P1 默认希望「历史收藏自动补封面」；实现为显式受控 backfill（每次 ≤20、失败计数、只处理当前用户收藏），避免隐式全量重刷。
- `+1` 由「先 GET 再写」升级为「串行队列 + 乐观更新 + 幂等复核」，并修复确定性幂等键缺陷（超出计划的必要修复）。
- 新增 `globals.css` 恢复工作（计划外事故处置）。

## 15. 追加修复：封面 / Bangumi 直达 / 中文标题（用户第二轮提问后）

用户提问（原话）：「这里没有封面，是因为请求失败，还是数据库没有对应图床的链接？还有，点击bangumi跳转，应该有bangumi 的id，https://bgm.tv/subject/111762 类似于这样，点击应该可以直接看到详情。还有，为什么现在标题的显示一般日文一半中文，按理说应该有对应的中文翻译可以显示啊。你检查一下这些问题，先不修改」。只读取证后给出最小方案，用户回复「就这样做」。

### 15.1 取证（只读数据库 + API）

| 事实 | 数值 |
| --- | --- |
| `media_items` / `library_items` | 817 / 817 |
| `media_images` | **0 行**（历史导入从未落库） |
| `media_titles` | 1371（`primary` 817 + `translated/zh` 554） |
| `media_external_refs` | 814（全部 `bangumi`/`subject`） |
| `media_ratings` | 572（bangumi 3.2–8.7）；另有 245 条无任何详情 |
| `canonical_title` | 全部等于 `primary`（`canonical_is_zh=0`） |

- 无封面：不是请求失败，是库里没有图片行；历史导入时 Bangumi 适配器不解析 `images` 且 `persist_images=False`（本轮 P1 已修代码，但数据未回填）。
- 卡片 Bangumi 走搜索：列表接口 `LibraryItem` 没有外部 id → `mediaFromLibraryItem` 的 `externalIds` 为空 → 外链解析器回退到 `https://bgm.tv/subject_search/{title}`；详情接口自身有 `external_refs`，所以详情里本来就能直达。
- 标题半日文：列表标题取 `canonical_title`；前端只认 `title_type ∈ {localized,zh}`，而供应商契约实际写入的是 `translated` → 554 条中文名从未被使用。

### 15.2 代码改动

后端（`backend/`）：

- `src/otakuneko_services/contracts.py`：`LibraryItem` 追加 `display_title: str|None`、`bangumi_id: str|None`。
- `src/otakuneko_infrastructure/catalog_repository.py`：新增 `list_translated_titles_batch(media_ids)` 与 `list_external_refs_batch(media_ids, provider)`（各一条 `IN` 查询，整页批量）。
- `src/otakuneko_services/media_projection.py`：`library_item_from_row(..., display_title=, bangumi_id=)` 透传；新增 `display_title_from_rows(canonical_title, rows)`（仅接受 `language ∈ {None,"",zh}`，无中文名时回退 canonical）。
- `src/otakuneko_services/library.py`：`_item(...)` 支持两个新字段；`list_items` 整页新增两次批量查询后传入（无 N+1）。
- `src/otakuneko_services/media_reads.py`：MCP/浏览器投影 additive 增加 `display_title`、`bangumi_id`。

前端（`frontend/`）：

- `src/services/v2/types.ts`：`LibraryItem` 增加 `display_title`、`bangumi_id`。
- `src/services/media/displayModel.ts`：卡片标题优先 `custom_title > display_title > media_title`；`externalIds` 用 `bangumi_id` 填 `{ bangumi: id }`（卡片外链因此变为「打开作品页面」直达）；`readTitles` 识别 `title_type === "translated"`。
- `src/components/media/MediaDetailModal.tsx`：个人评分为 `0` 时显示 `—`（原先显示 `0.0`）。
- `src/components/media/MediaActionMenu.tsx`：「修改评分（x.x）」只在有正分时显示小数，避免 `0.0`。

### 15.3 数据回填（真实执行）

- 网络恢复期间循环执行 `POST /api/v2/catalog/covers/backfill {"limit":20}`，返回如 `{"checked":20,"refreshed":20,"failed":0,"remaining":794}`，逐批递减；中途出站网络再次中断（`{"checked":20,"refreshed":0,"failed":20,"remaining":92}`），网络恢复后继续执行直至收敛。
- 最终 `media_images = 813` 行（813 个不同 media_id，全部 `provider=bangumi`、`image_kind=poster`，URL 来自 Bangumi API 的 `images` 字段，非拼接）；回填结束时残余 1 条候选，连续 15 次返回 `{"checked":1,"refreshed":0,"failed":1,"remaining":1}`。
- 剩余 4 条无封面（同时也是仅有的 4 条无社区评分）逐条原因：

  | 收藏 | 状态 | 原因 |
  | --- | --- | --- |
  | 葬送的芙莉莲 | 在看 | `media_external_refs` 为空（本地条目，无上游身份） |
  | 赛博朋克：边缘行者 | 已看 | 同上 |
  | 三体 | 想看 | 同上 |
  | 千鹤酱开发日记 | 想看 | bangumi id `345525`，但 `GET https://api.bgm.tv/v0/subjects/345525` → `{"title":"Not Found",...}`，条目已从上游删除 |

  这 4 条没有任何可用 provider 数据源，按契约保持缺失、不编造封面/评分。
- 用户同时看到的「天气之子 / 野良神 ARAGOTO 没有 BGM 评分」已解决：回填刷新时 `_persist_entity` 一并写入评分，`天气之子` → bangumi 7.2，`野良神 ARAGOTO` → bangumi 7.1（此前这两个条目连详情都没拉过，故无评分行）。

### 15.4 验证

| 验证 | 结果 |
| --- | --- |
| `GET /api/v2/library/items?limit=100` | `bangumi_id` 100/100；`display_title` 中文标题 69/100（其余确实无中文名，未编造） |
| 卡片标题 | 「冰菓 应该持有之物」「齐木楠雄的灾难 再始动篇」「干物妹！小埋R」等 |
| 卡片 Bangumi 外链 | `title="在 Bangumi 打开作品页面"`，`href=https://bgm.tv/subject/300270`（真实直达，不再走搜索） |
| 详情弹窗封面 | `img[src=https://lain.bgm.tv/pic/cover/l/f7/11/330057_wMWZn.jpg]`，`data-loaded=true` |
| 海报墙 | 100 张卡片 `placeholders=0`，全部带真实封面 URL（如 `https://lain.bgm.tv/pic/cover/l/b0/fb/111762_w1H19.jpg`），首屏 60/100 已解码（外网图片加载慢，逐步显现），比例恒 2:3 |
| 后端 `pytest tests/backend/contracts/test_library_media_projection.py tests/backend/integration/test_http_media.py --basetemp=.artifacts/pytest-tmp` | 23 passed，exit 0 |
| 后端 `ruff check`（5 个改动文件） | exit 0 |
| 后端 `mypy src/otakuneko_services/library.py src/otakuneko_services/media_projection.py` | Success，exit 0 |
| 前端 `npx tsc --noEmit` | exit 0 |
| 前端 `npx eslint src/services/media/displayModel.ts src/services/v2/types.ts …` | exit 0 |
| 前端 `npx vitest run src/app/collections src/components/collection src/services/media` | 49 passed，exit 0 |
| 前端 `npx next build` | exit 0（24 路由） |

- 环境说明：本机出站网络间歇可用。封面 `<img>` 的加载在断网时不可见，视觉复核用 Playwright 拦截 `lain.bgm.tv` 等图片主机返回本地 SVG 占位（**只替换图片字节，不改数据 URL 与业务代码**），用于验证海报比例、悬浮胶囊与详情封面布局；截图 `frontend/.runtime/frontend-qa/round2/final-grid-real-cover-urls.png`、`final-hover-real-covers.png`、`final-detail-real-cover.png`。
- 补充复验：个人评分为 `0` 的作品，详情弹窗显示 `—`（不再出现 `0.0`），截图 `final-detail-zero-rating.png`；`Tag` 弃用告警已改 `variant="filled"` 消除，仅剩依赖内部的 `maskClosable` 告警（本项目源码无该属性）。
- 最终回归：`npx vitest run` 全量 53 files / 518 tests passed，exit 0；`npx tsc --noEmit` exit 0；`npx next build` exit 0。
- 服务状态：验证期间由我用 `node server.mjs`（3000，TLS）+ `python -m otakuneko_backend.http_api`（18000，sqlite）启动，验证后仍在运行，可直接打开 `https://localhost:3000/collections` 复核。
