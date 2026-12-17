# OtakuNeko 收藏库与全局媒体交互改造实施报告

- 任务来源：用户长程实施计划（P0–P6）
- 实施日期：2026-11-28
- 工作区：`OtakuNeko-Rebuild`（分支 `refactor/unified-tool-registration`，工作区内存在他人未提交修改，全程未 reset / checkout / stash）
- 目标：收藏页从表单式数据库管理页改造为海报墙式个人媒体库，并建立可被收藏、搜索、日历、Agent 推荐复用的全局媒体展示与交互基础设施

---

## 一、阶段完成情况

| 阶段 | 内容 | 状态 |
| --- | --- | --- |
| P0 | 现状审计与数据契约（含数据所有权、`MediaDisplayModel`） | 已完成 |
| P1 | 收藏页海报墙、`MediaPoster` / `MediaPosterGrid`、筛选项与响应式网格 | 已完成 |
| P2 | 全局媒体快捷交互（悬浮层、更多菜单、评分/状态/进度、统一媒体操作层） | 已完成 |
| P3 | 外部链接注册表/解析器、独立设置页、`MediaExternalLinks` | 已完成（持久化方式见 §6 限制） |
| P4 | 全局作品详情（`MediaDetailModal` + `MediaDetailController`，唯一入口） | 已完成 |
| P5 | 加入观看计划、与 AI 讨论作品（作品引用）、AI 点评/推荐评估 | 部分完成（AI 点评/推荐受后端能力缺失阻塞，见 §8） |
| P6 | 性能与体验（懒加载、无限滚动、密度/视图、选择模式、主题与键盘） | 已完成（虚拟化未实现，见 §8） |

本次同时清理了旧收藏页静态实现；旧 `MediaCard` 因仍被收看计划页面复用而保留（见 §7）。

---

## 二、P0 审计的主要发现与对应修复

| 发现 | 影响 | 处理 |
| --- | --- | --- |
| `LibraryItem` 无封面字段 | 海报墙无法渲染封面，只能前端逐条请求 catalog | 后端 `LibraryItem` 新增 `cover_url`（poster > cover > thumbnail，无则 `null`） |
| `LibraryItem` 无进度摘要 | 卡片需为每张卡请求 `/progress/{id}`（N+1） | 后端新增 `progress` 摘要，整页一次批量查询 |
| `MediaDetails` 无当前用户收藏记录 | 详情弹窗需额外请求且无法显示「我的收藏记录」 | `MediaDetails` 新增 `library_item`（未收藏为 `null`） |
| 收藏列表查询原有逐行 tags 查询 | 既有 N+1 | 改为整页 tags/images/progress 三个批量查询 |
| `libraryService.listItems` 无 `sort` 参数 | 排序无法服务端实现 | 首版在已加载分页内客户端排序，见 §8 限制 |
| Bangumi 详情字段仅 `summary/date/platform/eps/volumes/tags/rank` | 无导演、制作、时长 | 详情页不显示这些行，缺失即缺失，不编造 |
| 无全局作品详情 | 收藏页自建 Modal，其它场景无统一入口 | 新建全局 `MediaDetailModal` + `MediaDetailController`，收藏页旧 Modal 移除 |
| 无外部链接配置 | 只能写死单平台跳转 | 新建 External Link Registry/Resolver + 独立设置页 |
| `SETTING_KEYS` 为固定契约、无外链键 | 外链配置无法服务端持久化 | 按用户设置落地为浏览器本地配置，不修改后端契约，报告中如实标注 |
| 无作品级 AI 点评/推荐能力 | 计划 P5.3 无真实后端支撑 | 不渲染相关按钮、不伪造结果，记录为阻塞项 |
| `WeeklyPlan` 仍使用 demo 数据 | 新建计划不会出现在周计划页 | 保持范围，不改该页，记录为已知限制 |

数据所有权按计划执行：作品标题/封面/简介/元数据/社区评分归 Media Catalog；个人评分/收藏状态/进度/评价归 Personal Library；观看计划归计划/日历模块；外部链接归用户设置。个人字段未写入公共目录，个人评分与社区评分在 UI 与模型上分离。

---

## 三、后端变化（P0 契约补齐）

新增/修改文件：

- `backend/src/otakuneko_services/contracts.py`：新增 `LibraryProgressSummary(kind, unit_kind, current, total)`；`LibraryItem` 追加 `cover_url: str | None = None`、`progress: LibraryProgressSummary | None = None`（保持原位置参数兼容）。
- `backend/src/otakuneko_services/media_projection.py`（新增）：`cover_url_from_rows`（poster > cover > thumbnail，绝不编造）、`summarize_progress_rows`（优先级 episodic/episode > episodic/volume > episodic/chapter > reading > completion）、`library_item_from_row`。
- `backend/src/otakuneko_services/library.py`：列表改整页批量（tags/images/progress），删除逐行 tags 查询。
- `backend/src/otakuneko_services/catalog.py`：`MediaDetails` 追加 `cover_url`、`library_item`；复用已加载 images 推导封面，已收藏时用同一 library row 构建 `library_item`。
- `backend/src/otakuneko_services/media_reads.py`：MCP 投影 additive 同步 `cover_url` / `progress` / `library_item`。
- `backend/src/otakuneko_infrastructure/repositories.py`：新增 `list_progress_batch(tenant, owner, media_ids)`。
- `backend/src/otakuneko_infrastructure/catalog_repository.py`：新增 `list_cover_images_batch(media_ids)`。

API 影响（均为 additive，未改路由、未改数据库 schema/迁移、未加依赖）：

- `GET /api/v2/library/items`：每项新增 `cover_url`、`progress`。
- `GET /api/v2/catalog/media/{media_id}`：新增 `cover_url`、`library_item`（未收藏为 `null`）。
- MCP `library` / `catalog.details` 投影新增同名字段。

---

## 四、前端共享层（新增）

`frontend/src/services/media/`

- `displayModel.ts`：`MediaDisplayModel`（title 四种形态、coverUrl、releaseYear、externalIds、communityRating、collection、metadata）、`mediaFromLibraryItem`（卡片级，不请求 catalog）、`mediaFromDetails`（详情/搜索/日历/Agent 入口）、`applyMediaDetails`、`collectionStatusLabel`（书籍/游戏使用想读/想玩等本地化文案，底层仍是统一 `LibraryStatus`）、`formatProgress`（总数未知时只显示当前值，不算假百分比）、`progressPercent`。
- `mediaLibrary.ts`：统一媒体写操作层。`updateCollectionStatus` / `updateCollectionRating`（0–10 整数）/ `updateCollectionReview` / `addToCollection` / `removeCollectionItem` / `advanceProgress` / `setEpisodicProgress` / `setReadingProgress` / `loadProgress`，全部走既有 `libraryService` / `progressService` 与幂等键（失败复用同一 key），并统一 409 冲突文案与「结果未确认」网络失败文案；zustand store 让卡片、菜单、详情共享同一份数据与进度缓存。
- `detailController.ts`：`openMediaDetail` / `closeMediaDetail`、`?media=` 深链读写、`mediaDeepLink`、`copyText`。
- `externalLinkTypes.ts` + `externalLinks.ts`：外部链接定义、内置注册表、解析与校验、`useExternalLinks()`。

---

## 五、前端 UI 层（新增 / 重写）

`frontend/src/components/media/`

- `MediaPoster`：2:3 固定比例容器、原生 `loading="lazy"`、骨架/占位封面（无封面或加载失败显示「暂无封面」，不使用随机图/AI 图）。
- `MediaPosterGrid` / `MediaListView`：CSS Grid `repeat(auto-fill, minmax(var(--ml-poster-width), 1fr))`；密度 紧凑 140 / 标准 180 / 大海报 230。
- `MediaPosterCard`：封面 + 两行标题 + 状态/评分/进度；默认无 `media_id`、无英文枚举、无常驻下拉、无红色移除按钮。
- `MediaQuickActions`：封面底部半透明渐变层，最多 3 个外部平台 + `···`；hover / focus-within 显示，`@media (hover: none)` 下常显；支持 `+1` 记录下一集（总数已知时校验上限）；点击不触发详情。
- `MediaActionMenu`：修改收藏状态、修改评分、更新观看进度、加入观看计划、与 AI 讨论作品、外部链接子菜单、复制作品链接、移出收藏；按收藏状态与媒体类型动态取舍（未收藏显示「加入收藏」，无分集进度能力的类型不显示进度项），仅危险操作用红色，antd Dropdown + Portal 自动定位。
- `MediaRatingDialog` / `MediaProgressDialog` / `MediaStatusControl`：评分 10 星映射后端 0–10 整数；进度区分分集/阅读；状态胶囊复用统一枚举。
- `MediaExternalLinks`：海报悬浮层与详情共用同一解析结果，`target="_blank" rel="noopener noreferrer"`，点击不冒泡。
- `MediaDetailModal` + `MediaDetailHost`：全局唯一详情，挂载于 `APPLayout`，收藏/搜索/深链/后续日历与 Agent 共用；760–860px 居中 Modal、内部滚动、封面 156px、轻分割线与留白组织内容（不把每块内容都做成卡片）；展示真实元数据、我的评分/社区评分、外链、简介、收藏记录、个人评价原位编辑、AI 助手区。

重写/修改：

- `frontend/src/app/collections/page.tsx`：海报墙 + 状态/类型筛选 + 排序 + 密度/视图切换 + 无限加载 + 选择模式批量操作 + 「添加作品」弹窗（复用既有 `FindWorksPanel` 与后端已注册数据源）+ `?media=` 深链。
- `frontend/src/components/header/CollectionHeader.tsx`：「收藏库 / N 部作品 / 添加作品」、类型与状态筛选、排序、密度、海报|列表视图、收藏内搜索。
- `frontend/src/app/APPLayout.tsx`：挂载全局 `MediaDetailHost`。
- `frontend/src/app/globals.css`：新增 `--ml-*` 媒体 token 与海报网格/悬浮层/详情样式，含 `prefers-reduced-motion` 处理。
- `frontend/src/services/v2/types.ts`：`LibraryItem.cover_url/progress`、`LibraryProgressSummary`、`MediaDetails.cover_url/library_item`。

---

## 六、外部链接系统（P3）

- 定位：独立展示/跳转能力，不是 Source Provider；不注册数据源、不加 MCP 工具、不授予 Agent 权限、不依赖任何平台登录状态、不引入 Core 依赖。
- 内置 10 个平台：哔哩哔哩（搜索，默认启用、置顶）、Bangumi（`{bangumi_id}` 直达，缺 id 时降级为明确「搜索」，默认启用）；AniList、MyAnimeList、TMDB、豆瓣、Steam、VNDB、官方网站、自定义资源搜索默认禁用。
- 模板变量白名单 + `encodeURIComponent` 编码；仅允许 https；变量不得进入 authority/凭据；禁止 JS/表达式求值；缺少必需变量不生成链接；`direct` 缺外部 ID 时绝不伪造直达。
- 设置页：`frontend/src/app/console/settings/external-links/page.tsx`（设置导航新增「外部链接」入口，纯 additive），支持启用/禁用、排序、新建/编辑/删除、恢复默认、模板校验与预览。
- 存储：`localStorage`（key `otakuneko.external-links.v1`，带 schemaVersion，SSR 安全）。**限制：按浏览器本地保存，跨设备不同步**；后端 `SETTING_KEYS` 未改动，未谎称服务端持久化。

---

## 七、跨业务与 AI（P5）与清理

- 加入观看计划：`frontend/src/features/MediaPlan/AddToPlanDialog.tsx` 调用真实 `planService.create({ media_id, plan_kind: "watch", payload: { scheduled_date, episode, unit, note? } })`；集数默认当前进度 +1（按总数 clamp）；加入计划不改变观看进度与收藏状态。
- 与 AI 讨论作品：`useMediaAssist().discuss(media)` 只携带可信媒体身份（mediaId/标题/封面/类型/是否已收藏），通过 `otakuneko:chat:media-reference` 事件注入现有聊天输入框的可移除「作品引用」chip；不自动发送、不注入整段 JSON。
- AI 点评/相似推荐：审计确认后端无对应能力（无 assist 服务；analysis-task 仅个人记忆学习），因此 **不渲染这些按钮、不返回假结果**，作为阻塞项记录。
- 清理：删除无引用旧实现 `frontend/src/components/collection/CollectionContent.tsx`；旧 `MediaCard.tsx` 仍被收看计划 `DraggablePanel` / `StandardLanes` / `TimelineCell` / `TimelineMediaCard` 引用，保留并记录，避免破坏无关功能。

---

## 八、未完成事项、阻塞与已知限制

1. **AI 作品点评与相似推荐**：后端缺少作品级 assist 端点，未实现、未伪装。建议后续新增只读 `POST /api/v2/media/{id}/assist`（输入 media_id + 授权个人上下文，输出结构化 commentary/similar），前端再接入。
2. **WeeklyPlan 未接真实 API**：计划/日历页仍用 demo 数据，因此新建的观看计划不会出现在周计划界面（数据已在 `plans` 表真实创建）。
3. **对话协议无结构化引用字段**：Run `input` 仅 `{ text }`，作品引用在发送时退化为正文一行「参考媒体：标题」，media_id 不随消息传输，历史气泡不显示 chip。
4. **外链配置跨设备不同步**：见 §6。
5. **收藏排序为客户端**：`GET /api/v2/library/items` 无 sort 参数，排序在已加载分页内生效；如需全局排序需扩展后端参数。
6. **未实现网格虚拟化**：以 100 条/页 + IntersectionObserver 增量加载替代；800+ 条场景依赖分页而非虚拟滚动。
7. **详情元数据受限**：Bangumi provider 未抓取导演/制作/时长，详情不显示这些字段（不编造）。
8. **纯视觉/交互部分未做浏览器截图验收**：本环境无浏览器工具，已通过类型检查、lint、单测、生产构建与路由产物确认可编译渲染，最终视觉需人工确认。

---

## 九、真实验证（命令 / 退出码 / 结果）

后端（`backend/`，`uv sync --locked` 后 `uv run --locked python ...`，`sys.executable` = `backend\.venv\Scripts\python.exe`）：

| 命令 | 退出码 | 结果 |
| --- | --- | --- |
| `pytest tests/backend/contracts/test_library_media_projection.py -q -p no:cacheprovider` | 0 | 6 passed |
| `pytest tests/backend/integration/test_http_media.py -q -p no:cacheprovider` | 0 | 16 passed |
| `pytest tests/backend/contracts tests/backend/integration/test_data_source_consistency.py test_repositories.py test_schema_lifecycle.py -q` | 0 | 156 passed, 8 skipped（无 PG DSN） |
| `pytest tests/backend -q -p no:cacheprovider`（全量） | 1 | 1191 passed, 1 failed, 25 skipped —— 失败为既有 flaky `test_http_agent_api.py::test_authenticated_agent_run_reads_personal_memory_from_another_session`（时序断言，单跑通过、与本次改动无调用关系） |
| `ruff check <7 个改动源文件 + 2 个测试文件>` | 0 | All checks passed |
| `ruff check src tests` | 1 | 1 个预存错误（`tests/backend/integration/test_http_agent_api.py:1` I001，非本次文件） |
| `mypy src` | 1 | 23 个预存错误 / 9 个文件，本次改动文件零错误 |

前端（`frontend/`，Node 20 / pnpm 10.15.1）：

| 命令 | 退出码 | 结果 |
| --- | --- | --- |
| `npx tsc --noEmit` | 0 | 无错误 |
| `npx eslint src/app/collections src/components/media src/components/header/CollectionHeader.tsx src/app/APPLayout.tsx src/services/media src/features/MediaAssist src/features/MediaPlan src/features/Settings` | 0 | 无 error / warning |
| `npx vitest run` | 0 | 53 files / 518 tests passed |
| `npx vitest run src/app/collections src/services/media src/features/Settings src/components/collection` | 0 | 6 files / 77 tests passed |
| `npx next build` | 0 | 构建成功，24 条路由，含 `/collections` 与 `/console/settings/external-links` |

新增/更新的前端测试覆盖：海报墙渲染与 store 同步、书籍类型客户端过滤且不发送 media_type、点击封面打开全局详情、`?media=` 深链、空态与「添加作品」、选择模式复选框仅在选择模式下出现；外部链接解析 41 个用例（变量白名单、编码、协议拒绝、缺 id 降级、排序与类型过滤）；设置页冒烟；AI 引用与计划对话框相关既有聊天测试保持通过。

---

## 十、与计划存在的差异及原因

| 计划 | 实际 | 原因 |
| --- | --- | --- |
| 列表直接返回卡片所需字段 | 已实现（封面 + 进度摘要） | 与计划一致 |
| 海报墙「添加作品」使用后端注册数据源 | 复用现有 `FindWorksPanel` | 该面板已实现数据源驱动检索，避免重写第二套 |
| 视图密度、海报/列表双模式 | 已实现，选择模式共用海报网格 | 列表模式无法承载多选 UI，选择模式切回网格更简单 |
| 外部链接「用户设置」持久化 | 浏览器本地存储 | 后端设置键为固定契约，未扩协议 |
| AI 点评/相似推荐 | 未实现 | 无真实后端能力，禁止伪装 |
| 网格虚拟化 | 未实现 | 分页 + 增量加载已满足首版；虚拟化待收藏量实测后决定 |
| 清理旧卡片组件 | 仅删除无引用文件，保留 `MediaCard` | 该文件被收看计划页面复用，删除会破坏无关功能 |
| 批量操作 | 已实现（状态批量、批量移出，失败数如实提示） | 与计划一致 |

---

## 十一、后续建议

1. 新增作品级 assist 端点后接入 AI 点评/相似推荐，并让推荐结果解析为可信媒体身份复用统一卡片。
2. 让 WeeklyPlan 接入真实 `plans` 数据，使「加入观看计划」形成闭环。
3. 对话协议增加结构化引用字段（media_id + 展示信息），替代正文一行文本。
4. 若需要跨设备外链配置，扩展 `SETTING_KEYS`（版本化迁移）并把本地配置作为离线回退。
5. 收藏量实测后决定是否引入网格虚拟化与 `sort` 服务端参数。
6. 修复既有 flaky `test_http_agent_api` 时序断言与 `ruff` 预存 I001 问题（与本次改造无关，单独处理）。
