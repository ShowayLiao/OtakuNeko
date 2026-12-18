# ADR-0006：Provider 能力、目录存储与刷新策略

- **状态：** Accepted（Batch11-A 已核实首批来源条件并冻结能力/存储边界；无实际 smoke，启用仍受来源条件约束）
- **日期：** 2026-10-29
- **取代：** [ADR-0004](ADR-0004-anime-catalog.md) 的系统级 Bangumi-only 存储假设；Archive 机制保留为 Bangumi Adapter 的策略
- **关联：** [媒体身份](ADR-0005-media-identity-and-progress.md)、[媒体库/同步](ADR-0007-media-library-and-sync.md)、[执行规范](../migration/backend-migration.md)

> **2026-11-04 supersession:** Account Connector is read-only after ADR-0012. The historical writeback wording below no longer defines an active capability.

## 1. 可组合 Provider Protocol

Backend Provider Registry 与 Harness Tool Registry 无关，不导入 Core。注册表使用显式代码注册与可信配置，按媒体类型、语言及能力路由；不动态热加载任意第三方代码，不建插件市场。

| 能力族 | 最小职责/消费者 | 可选性 |
|---|---|---|
| Catalog Import | 快照发现/读取、批量规范化、版本和导入状态，由目录维护任务消费 | 未注册时不要求实现，不伪造空导入成功 |
| Catalog Lookup | 在线 Search、Detail/Refresh，声明类型/语言，由 MediaCatalogService 消费 | Search 与 Detail 分开可选，支持 search-only Provider |
| Account Connector | 账户绑定/撤销、收藏镜像读取、允许字段回写/进度及查询核对，由同步 Service 消费 | 首版 Bangumi；其他 Provider 无需空实现 |

协议输入/输出使用版本化业务 DTO，不能带 ORM/SDK 对象。A 固定具体签名及 conformance fixtures：Lookup 请求含类型/粒度/语言/查询及预算边界，结果含候选或已解析实体引用、来源、分页、partial/error；Import 含 manifest/version/记录流；Connector 含受信账户授权引用、cursor、字段补丁及稳定操作 ID。搜索、解析实体、保存本地媒体库是不同业务步骤。

Registry 每项记录 provider_id、版本、支持类型/粒度/语言、真实能力、认证要求、storage_policy_ref、署名/数据使用要求、超时/限流/错误、来源与健康信息。不支持某能力时明确 unavailable/unsupported，不用大接口的空方法假装兼容。新增 Provider 只增加 Adapter、注册配置和 conformance tests；不按 provider_id 在 Media Library 或 Catalog 主流程写新分支。

## 2. 首批与预留范围

| Provider | 类型 | 本轮计划能力与存储 | 启用条件/范围 |
|---|---|---|---|
| Bangumi | 动漫、漫画；其他受支持类别按实际消费者 | Archive 基础目录 + API 补充；Account Connector 首次导入与选择性回写 | 核实实际快照字段/覆盖、API/账户授权/使用规则；不由收藏驱动目录 |
| TMDB | 电影、电视剧 | 在线 Search/Detail，策略允许的缓存/最小引用；不做全量镜像 | 实际密钥、使用范围、缓存/持久化/署名及限流核实后启用；不要求账户同步 |
| Open Library | 图书、小说 | 在线 Search/Detail，区分 Work/Edition；保留未来 Import 能力边界但不创建空实现 | 核实当前使用指南、登记/使用范围、请求限制、缓存/持久化；不以 API 批量抓库；不要求账户同步 |
| Google Books / TVmaze / AniList | 图书 / 电视与日程 / 动漫漫画 | 只保留扩展需求，不列首批上线验收 | 实际需求与官方可用性核实后另开能力工作包 |
| 豆瓣 | 旧实现涉及的影视/图书等 | 仅访问方式及授权可行性审计，默认禁用 | 旧非官方接口/用户上传路径不等于稳定开放 API；无明确可用依据不成为核心依赖 |
| IGDB / MusicBrainz | 游戏 / 音乐 | 扩展预留，不预建无消费者 Adapter | 后续需求、官方接口及使用条件核实 |

首批实现目标为 Bangumi、TMDB、Open Library 的实际适配与本地媒体能力。凭据或使用条件未满足时可完成 Mock/conformance，实际 smoke 为 NOT RUN、相关完整承诺尚未验收；不得静默替换为 Fake 或把该来源从已承诺清单删除以取得 PASS。其他来源不要求同时上线。所有来源 `enabled_by_default=false`；只有可信配置与已核实条件同时满足才能启用。

## 4. 官方资料核实与事实边界

2026-10-29 仅浏览官方文档，不调用受保护 API、不申请/使用账户凭据、不下载实际大包。完整证据、引文和未决项见 [provider-matrix](../compatibility/provider-matrix.md)：

- [Bangumi Archive](https://github.com/bangumi/Archive#readme)、[导出器](https://github.com/bangumi/server/blob/master/cmd/archive/main.go)、[API 文档](https://bangumi.github.io/api/)：Archive 为每周三 05:00 GMT+8 的 JSON Lines 导出，非完整数据（banned/redirected 过滤、tags 截断、无图片、无用户收藏）；API 要求带开发者 ID+应用名的 User-Agent，OAuth 在 `bgm.tv`、数据在 `api.bgm.tv`，v0 禁止 query token；文档未声明数值限流。Archive 仓库无 LICENSE、README 未声明署名/再分发条款，**不得声称许可，公开部署前人工确认**。
- [TMDB FAQ](https://developer.themoviedb.org/docs/faq)、[请求限制说明](https://developer.themoviedb.org/docs/rate-limiting)、[API Terms](https://www.themoviedb.org/api-terms-of-use)：必须使用批准的 TMDB logo + Terms 通知；缓存不得超过 6 个月；**禁止制作衍生数据集，禁止将 API/Content 用于 ML/AI 应用（含训练），未获书面协议不得商业使用**。因此 TMDB 默认禁用；启用前必须由项目 owner 确认产品性质并记录决定，Agent/MCP 默认路径不得使用未确认的 TMDB 数据。
- [Open Library API 指南](https://openlibrary.org/developers/api)、[Search API](https://openlibrary.org/dev/docs/api/search)：**2026-10-29 无法从当前环境访问**（`openlibrary.org`/`archive.org` 传输失败），因此端点、UA/email、批量限制、dump 条款、限流、缓存与许可**均未核实**。Open Library 保持禁用草案：不持久化、不缓存、不批量抓取；发布前人工从可达网络核实并更新矩阵。
- TVmaze 公开 API 无需 key、20 次/10 秒/IP、CC BY-SA 署名/ShareAlike；仅预留，不建 Adapter。Google Books 与豆瓣官方站点不可达：前者 NOT VERIFIED，后者记 NO OFFICIAL PUBLIC API FOUND / NOT VERIFIED，均默认禁用，不猜测。

每个实际 Provider 在 [provider-matrix](../compatibility/provider-matrix.md) 登记官方来源/版本、能力、鉴权、使用/缓存/保留/署名规则、限流、实际 smoke 与未决项。没有证据的具体限制不猜测；豆瓣等预留项在核实前保持禁用。任何来源缺必需条件时，其实际 smoke 与“首批来源完整验收”记 NOT RUN，不以 Mock/Fake 抵消。

## 5. 验证

11-C 必须证明：新增 Fake Provider 只注册/适配即可搜索；search-only 无 Import 仍能用；禁用 Bangumi 后本地 Library 与其他来源可用；同一已确认实体多外部引用不重复收藏；同名不同类型/粒度不合并；Provider 失败/429 隔离；来源值和时间准确；Archive 失败不破坏活动目录。11-D 验新 Fake Connector 不重写 Library，12 验新增 Provider 不改 Core 或通用工具契约。

真实三来源 smoke 与 Fake/Mock 测试分开，首批缺必需条件不标完整通过。不引入向量库、Kafka、独立搜索集群、通用工作流或所有来源本地镜像。
