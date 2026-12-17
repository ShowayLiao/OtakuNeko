# Provider 能力与来源条件矩阵（Batch11-A；Pre-E 只读语义修订）

日期：2026-11-04。状态：**原始 2026-10-29 来源条件核实记录保留；现行 capability/账户访问按 ADR-0012 只读**。本文件对应 [ADR-0006](../adr/ADR-0006-provider-capabilities-and-storage.md) §2–§4 和 [ADR-0012](../adr/ADR-0012-external-media-readonly-and-local-merge.md)，是 11-C/Pre-E 配置 `StoragePolicy` 与记录证据的准入依据。历史 Batch11-C/D 实施事实在后文标注，不代表本次 Pre-E Gate 已通过。

核实方式：仅用 `web_fetch` 读取官方站点/官方 GitHub 仓库文档与 OpenAPI 规范，未调用受保护 API、未申请/使用凭据、未下载 Archive/批量数据、未抓取 HTML 元数据。引用日期均为 2026-10-29；引文为原文节选（去掉强调标记）。**文档未规定不等于允许**；下列“未验证/未声明”必须保留为限制，不得在实现或报告中补全为猜测值。

## 1. 状态总览

| Provider | 首版定位 | 官方资料状态 | 实际 smoke | 默认启用 | 主要阻断 |
|---|---|---|---|---|---|
| **Bangumi** | Archive 基础目录 + API 补充 + 用户主动账户只读 Snapshot | API/OAuth 当前行为于 2026-11-04 复核；Archive 原核实见 2026-10-29 | **NOT RUN** | 关闭 | 不支持云端业务写入；Archive/API 许可与再分发条款未声明，需人工确认后再公开部署 |
| **TMDB** | 在线 Search/Detail（电影/电视剧） | 已核实（API 认证/FAQ/限流/API Terms） | **NOT RUN** | 关闭 | 条款禁止 ML/AI 关联使用、商业用途需书面协议、缓存 ≤6 个月、禁止衍生数据集；启用前必须确认产品性质 |
| **Open Library** | 在线 Search/Detail（图书 Work/Edition） | **NOT VERIFIED**（`openlibrary.org`/`archive.org` 全部抓取失败） | **NOT RUN** | 关闭 | 速率、批量限制、UA/联系方式、缓存与许可均未核实；发布前必须人工从可达网络核实 |
| Google Books | 预留，不列首版 | **NOT VERIFIED**（`developers.google.com` 抓取失败） | NOT RUN | 关闭 | 未核实 key/署名/使用条件 |
| TVmaze | 预留（电视/日程） | 已核实公开 API 条款（无需 key、20 次/10 秒/IP、CC BY-SA） | NOT RUN | 关闭 | 仅预留；若启用须履行 CC BY-SA 署名/ShareAlike |
| 豆瓣 | 仅审计，默认禁用 | **NO OFFICIAL PUBLIC API FOUND / NOT VERIFIED**（官方开发者站点不可达） | NOT RUN | 关闭 | 旧非官方接口/用户上传路径不构成稳定授权；不得作为依赖 |
| IGDB / MusicBrainz | 扩展预留 | 未核实 | NOT RUN | 关闭 | 无消费者，不预建 Adapter |

**结论**：Batch11 的“首批三来源”可继续开发 Adapter、conformance 与 Fake 测试，但**只有实际条件满足且 smoke 有证据的来源才能标完整通过**。TMDB/Open Library 的条款/核实问题不因 Fake 或 Mock 抵消；报告必须分别记录 `NOT RUN`。

## 2. 目标能力与存储策略矩阵

| Provider | media_types / entity_kinds | lookup_search | lookup_detail | catalog_import | account_connector | 存储策略 id（拟） |
|---|---|---|---|---|---|---|
| Bangumi | `anime`/`manga`（work/series/season/episode；书籍类按实际消费者） | 是（API） | 是（API） | 是（Archive 快照，staging/激活） | 是（当前 Token 账户核验 + 授权收藏只读 Snapshot；无写能力） | `bangumi-archive-v1` / `bangumi-api-v1` / `bangumi-account-read-v2` |
| TMDB | `movie`（work）、`tv`（series/season/episode） | 是 | 是 | **否**（不做全量镜像；官方每日 ID 导出明确“非完整数据导出”，且禁止衍生数据集） | 否（v3 `session_id` 用户 API 存在，但首版不接入账户同步） | `tmdb-online-v1` |
| Open Library | `book`（work/edition） | 计划（未核实） | 计划（未核实） | 否（保留边界，不建空 Import） | 否 | `openlibrary-online-v1`（未核实，禁用） |

所有 Provider 的 `enabled_by_default=false`；只有可信配置可启用。新增 Provider 只新增 Adapter + 注册项 + conformance，不修改 Library/Progress 主流程、不强制新增 MCP 工具。

Batch11-E 的独立 HTTP 进程将 Bangumi 保持关闭，除非部署显式设置 `OTAKUNEKO_BANGUMI_ENABLED=true`；本地库与 `/readyz` 不依赖该来源。OAuth 应用三项配置仍须齐全才开放 Bangumi OAuth 路由。启用配置只表示允许该来源参与请求，不能作为真实 API 可用性、授权或许可验收证据；真实账户 smoke 继续单列记录。

### 2.1 拟用 `StoragePolicy` 值（11-C 实现时按字段落地）

| policy_id | 允许持久化 | 缓存/保留 | 署名/数据使用 | 备注 |
|---|---|---|---|---|
| `bangumi-archive-v1` | 归一化身份、标题/别名、关系、类型、日期、评分（来源/尺度）、允许的元数据字段；**不保存图片字节、不保存用户收藏** | 周更快照；记录 dump build date；无官方保留上限声明，保留来源/时间/版本 | README 未声明许可/署名义务；**保存 provenance，不声称许可、不再分发原始 dump**；公开部署前人工确认 | Archive 有 banned/redirected 过滤、tags 截断、无图片；不得当作完整 API |
| `bangumi-api-v1` | API 返回的允许字段；作为快照缺失/过期补充 | 遵循文档缓存语义（如首页 24h/1h、subject 300s）；实现在此基础上保守设置 | 强制带开发者 ID+应用名的 User-Agent；不得用库默认 UA | 未文档化数值限流；保守并发 + 429/5xx 退避 |
| `tmdb-online-v1` | 仅当前 UI 需要的最小归一化字段（id、标题/原名、发行/首播日期、时长、简介、来源评分）与图片 **URL**；不下载图片、不保存完整响应；`catalog_persistence_allowed=false`（自动路径不物化）、`explicit_import_allowed=true`（仅用户显式导入可写一次） | 缓存 ≤6 个月（实现取 30 天）；终止/条款变化时可按 provider 清除；禁止衍生数据集 | TMDB 官方 logo（未修改、非主导）+ API Terms 通知原文；非商业免费层 | **ML/AI 关联使用与商业用途需书面协议**；未确认前不得启用，尤其不得在 Agent/MCP 路径默认使用 |
| `openlibrary-online-v1`（草案） | **未核实前 `persist_normalized_fields=false`、`persist_ratings=false`、`cache_ttl_seconds=0`** | 不持久化、不缓存 | 未核实；不声称许可 | 只保留查询 Adapter 的禁用实现；发布前人工核实官方页面 |
| `tvmaze-v1`（预留） | 未定义（不实现） | 未定义 | CC BY-SA 署名/ShareAlike | 无消费者，不建 Adapter |

`StoragePolicy` 字段强制点见 [service-contracts §4](../compatibility/service-contracts.md#4-provider-能力registry-与存储策略)：不在允许集合的字段只能出现在当前响应（`persisted=false`），过期/禁用只清理该来源值，不删除内部 ID 与用户数据。

`StoragePolicy.catalog_persistence_allowed`（默认 `true`）是目录写入总开关：为 `false` 时 `CatalogService` 拒绝物化媒体、绑定外部引用、目录维护/导入以及共享持久化入口写入（错误码 `storage_policy_blocked`），显式刷新与封面补全不调用 Provider，自动刷新只返回此前已存数据且不发起 Provider 请求；已存在数据的清理仍按过期/禁用策略执行。Bangumi/Open Library 保持默认值；TMDB 首版设为 `false`，仅在线 Search/Detail 响应可用。

`StoragePolicy.explicit_import_allowed`（默认 `false`）只允许可信用户动作（`CatalogService.materialize_external_ref` 与其调用方 `POST /api/v2/library/collect`）显式物化一次；不授权搜索落库、自动刷新、封面补全或批量导入。`tmdb-online-v1` 设 `catalog_persistence_allowed=false` + `explicit_import_allowed=true`，其余来源保持默认，见 [ADR-0037](../adr/ADR-0037-tmdb-explicit-import.md)。

## 3. 官方核实证据

### 3.1 Bangumi

| 面 | 已核实事实 | 原文节选 | 来源（2026-10-29） |
|---|---|---|---|
| API 基址 | 规范声明 `https://api.bgm.tv`；OAuth 使用不同 base（`bgm.tv`） | `servers: - url: https://api.bgm.tv`；"注意用户验证使用的 Base URL 与 API 不同" | [api.yml](https://raw.githubusercontent.com/bangumi/api/master/open-api/api.yml)、[How-to-Auth](https://raw.githubusercontent.com/bangumi/api/master/docs-raw/How-to-Auth.md) |
| 文档页 | 生成文档页为 SPA，抓取只得到标题；以官方规范文件为准 | — | [bangumi.github.io/api](https://bangumi.github.io/api/) |
| User-Agent | 非浏览器调用必须带开发者个人 ID + 应用名；分发时加版本；开源时加项目地址；库默认 UA 可能被禁用 | "非浏览器的 API 使用者请指定一个带有开发者个人 ID 和应用名称的 User Agent。"；"请不要使用类似于 `database`，`Bangumi/1.0` … 的 User Agent。" | [user agent](https://raw.githubusercontent.com/bangumi/api/master/docs-raw/user%20agent.md) |
| OAuth | OAuth 2.0 authorization code；Bearer header；refresh token；access token 7 天 | "Bangumi 使用 OAuth 2.0 authorization code grant type 进行用户验证" | How-to-Auth |
| Token 传递 | v0 不允许 query string token | "新的 API(`/v0/`) 不再允许使用 query string 传递 Access Token" | How-to-Auth |
| Scope | scope 参数存在但文档标为“尚未实现” | "scope \| 请求权限 \| 尚未实现" | How-to-Auth |
| 收藏读取 | 公开收藏可按用户名读取；私有收藏需 token | "获取对应用户的收藏，查看私有收藏需要access token。" | [v0.yaml](https://raw.githubusercontent.com/bangumi/api/master/open-api/v0.yaml) |
| 收藏写入 | POST/PATCH `/v0/users/-/collections/{subject_id}`，`write:collection`，upsert | "修改条目收藏状态, 如果不存在则创建，如果存在则修改" | v0.yaml |
| 进度写入 | 单集收藏读写存在；subject 级完成度写入仅书籍 | "只能用于修改书籍类条目的完成度。" | v0.yaml |
| 匿名 NSFW | 未授权请求对 NSFW 条目返回 404 | "NSFW contents are only visible to authorized user, non-authorized user will get 404 response." | api.yml |
| 限流 | 抓取到的规范/README/UA 文档**没有**数值限流或 429 策略；只有服务端缓存说明 | —（文档无该声明） | v0.yaml |
| Archive 目的 | 定期导出 wiki 数据，供无需实时数据场景，减少爬虫 | "定期导出 wiki 数据方便一些不需要实时数据的场景，顺便希望减少一些爬虫。" | [Archive README](https://raw.githubusercontent.com/bangumi/Archive/master/README.md) |
| Archive 内容 | 9 个 JSON Lines：subject/person/character/episode/subject-relations/subject-persons/subject-characters/person-characters/person-relations | "导出的数据为主键和原始wiki内容" | Archive README、[exporter](https://raw.githubusercontent.com/bangumi/server/master/cmd/archive/main.go) |
| Archive 完整性 | 非完整 dump：banned/redirected 过滤；tags 截断为部分；无图片、无用户收藏 | "`tags` \| 标签（部分）" | Archive README、exporter（`Ban.Eq(0)`、`Redirect != 0` skip、`lo.Slice(tags, 0, 11)`） |
| 更新节奏 | 每周三 05:00 GMT+8；`aux/latest.json` 在上传后刷新 | "每周三凌晨五点(GMT+8)更新。" | Archive README |
| 分发 | GitHub release assets（tag `archive`） | "导出的数据可以在 releases 下载" | Archive README |
| 许可/署名 | README 未声明；仓库无 LICENSE；GitHub 元数据 `license: null` | —（无声明） | [repo metadata](https://api.github.com/repos/bangumi/Archive) |
| API 响应许可/缓存/再分发 | 抓取到的 API 文档/规范未声明；站点条款不可达 | —（无声明） | bangumi/api docs |

**设计后果**

- 必须发送可配置的识别 UA（如 `OtakuNeko/<version> (<project-url>)`），不得使用 requests/HTTP 默认 UA。
- OAuth 授权在 `bgm.tv`，数据在 `api.bgm.tv`；token 只走 header；refresh token 存受限存储。
- Archive 是目录种子，不是完整 API；缺失 ID 不代表条目不存在，不用 Archive 判断删除/重定向。快照需记录 build date，按周更新，失败保留旧版本。
- 无文档化限流 ≠ 无限：实现保守并发 + 指数退避 + 可配置 token bucket；不引用无法溯源的数值。
- 许可不明：保存 provenance、不声称许可、不再分发原始 dump；公开部署前由人工确认条款。账户 Connector 仅用于用户授权范围。
- 账户写字段白名单候选：`status`、`rating`、`comment`、`private`、`episode_progress`（subject 级 completion 仅书籍）。`volume_progress` 是否可写需 11-D 用官方 API 核实；未核实前 `unsupported`。

### 3.2 TMDB

| 面 | 已核实事实 | 原文节选 | 来源（2026-10-29） |
|---|---|---|---|
| API 基址 | v3 `https://api.themoviedb.org/3` | `https://api.themoviedb.org/3/movie/11` | [authentication](https://developer.themoviedb.org/docs/authentication-application) |
| 认证 | `api_key` query 或 `Authorization: Bearer`，权限相同 | "Version 3 is controlled by either a single query parameter, `api_key`, or by using your access token as a `Bearer` token."；"Both authentication methods provide the same level of access" | authentication |
| 署名 logo | 必须使用批准 logo，未修改、非主导，置于 About/Credits | "You shall use the TMDB logo to identify your use of the TMDB APIs." | [FAQ](https://developer.themoviedb.org/docs/faq) |
| 署名通知 | API Terms 的文案与 FAQ 不同；应使用 Terms 文本 | "This [website, program, service, application, product] uses TMDB and the TMDB APIs but is not endorsed, certified, or otherwise approved by TMDB." | [API Terms](https://www.themoviedb.org/api-terms-of-use) |
| 限流 | 2019 年取消 40 次/10 秒的旧限制；上界约 40 rps 且可随时变化；必须尊重 429 | "As of December 16, 2019, we have disabled the original API rate limiting (40 requests every 10 seconds.)"；"They sit somewhere in the 40 requests per second range. … respect the `429` if you receive one." | [rate limiting](https://developer.themoviedb.org/docs/rate-limiting) |
| 缓存上限 | 不得缓存超过 6 个月；终止时清除全部内容（含缓存） | "Cache, for longer than 6 months, any information obtained through or from TMDB or the TMDB APIs." | API Terms |
| 衍生数据 | 禁止制作 API/Content 的衍生作品或数据集 | "Make derivatives of the TMDB APIs or TMDB Content." | API Terms |
| ML/AI | 禁止将 API/Content 用于 ML 或 AI 应用（含训练） | "Use the TMDB APIs or TMDB Content in connection with, including for training, a machine learning (ML) or artificial intelligence (AI) based Application." | API Terms |
| 商业用途 | 未经书面协议不得商业使用；“商业”定义宽泛（收费、广告、chatbot、推荐站点） | "The license in Paragraph 1.A above does not permit any commercial use of TMDB, the TMDB APIs, or TMDB Content." | API Terms |
| 免费层 | 非商业免费，需署名 | "Our API is free to use for non-commercial purposes as long as you attribute TMDB as the source of the data and/or images." | FAQ |
| 每日导出 | 存在每日 ID 导出，但明确不是完整数据导出；保留 3 个月 | "These are not, nor intended to be full data exports." | [daily exports](https://developer.themoviedb.org/docs/daily-id-exports) |
| 用户 API | v3 `session_id` 用户认证仍文档化（评分/收藏/watchlist） | "User authentication is controlled with a `session_id` query parameter." | [user auth](https://developer.themoviedb.org/docs/authentication-user) |
| Terms 版本 | 2023-10-20，加州法律 | "This Agreement was last updated on: October 20, 2023." | API Terms |

**设计后果 / 阻断**

- `tmdb-online-v1` 只做在线 Search/Detail，最小字段 + 图片 URL；缓存 ≤30 天；不做全量镜像/批量导入/衍生数据集；支持 429 退避。`catalog_persistence_allowed=false`：首版不写外部引用、标题、来源字段、评分、图片与关联数据，目录写入路径以 `storage_policy_blocked` 拒绝。
- 必须实现 logo + ToS 通知的展示位置（About/Credits）；提供按 provider 清除缓存的维护操作，以便条款终止时执行。
- **AI/商业阻断**：本产品是 AI Native/Agent 系统，Terms 明确禁止与 ML/AI 应用关联使用；若项目对外提供服务或获利，还需书面协议。**TMDB 默认禁用；启用必须由项目 owner 明确确认非商业/非 ML-AI 关联或取得协议，并记录决定。** 在确认前，Fake/合同测试可覆盖 Adapter，但真实 smoke 与“首批来源完整验收”记 NOT RUN，且不得在 Agent/MCP 路径默认暴露 TMDB 数据。
- 不接入 TMDB 账户同步；首版不申请 `session_id` 用户授权。

### 3.3 Open Library — NOT VERIFIED

| 抓取目标 | 结果 |
|---|---|
| `https://openlibrary.org/developers/api`、`/dev/docs/api/search`、`/dev/docs/api/books`、`/developers/dumps`、`/developers/licensing` | 传输失败（`TypeError: fetch failed`）；`www.openlibrary.org` 被判定解析到非公网 IP |
| `archive.org`、`web.archive.org` | 同样失败，未使用镜像替代 |
| 因此：API 基址、端点、UA/email 约定、批量下载禁令原文、dump 条款、限流、缓存/持久化、元数据/封面许可、商业限制 | **均未核实** |

**设计后果**

- `openlibrary-online-v1` 只能作为**禁用草案**：`persist_normalized_fields=false`、`persist_ratings=false`、`cache_ttl_seconds=0`、无批量分页/抓取、无 dump 导入；Adapter 需发送描述性 UA + 联系邮箱（保守默认，不是已核实要求）、严格自限并发。
- 发布前必须由人工在可访问 `openlibrary.org` 的网络核实官方页面，更新本矩阵与 `StoragePolicy`；在此之前 Open Library 的 smoke 与完整来源验收记 **NOT RUN**，不得声称已支持。
- 代码仓库 AGPL-3.0 只是源码许可，不构成元数据/封面授权依据。

### 3.4 其他与预留

| Provider | 已核实/状态 | 设计后果 |
|---|---|---|
| TVmaze | 公开 API 无需 key；≥20 次/10 秒/IP；429 退避；CC BY-SA 署名/ShareAlike；LB 缓存 60 分钟 | 仅预留；若启用必须履行 CC BY-SA；无消费者不建 Adapter |
| Google Books | **NOT VERIFIED**（官方文档不可达） | 不列首版，不猜 key/署名 |
| 豆瓣 | **NO OFFICIAL PUBLIC API FOUND / NOT VERIFIED** | 默认禁用；旧非官方接口/用户上传路径不构成稳定 API；不得作为核心依赖 |
| IGDB / MusicBrainz | 未核实 | 扩展预留，不预建 |

## 4. 启用检查清单（11-C/11-D 必须逐项执行）

1. 已启用 Provider 在 `provider-matrix` 有官方来源、核实日期、能力与存储策略；默认关闭，配置启用后仍校验凭据/策略。
2. `StoragePolicy` 与来源条款一致；TMDB 缓存上限、Bangumi UA/OAuth、Open Library 禁持久化、TMDB `catalog_persistence_allowed=false` 均落实到代码与测试。
3. 新增 Provider 仅注册/适配；search-only 无 Import；禁用某来源不影响其他来源与本地 Library。
4. 跨来源搜索有总 deadline/单源超时/结果上限/固定分页排序；429/超时/失败返回安全状态与 partial，不阻塞本地结果。
5. 真实 smoke 使用隔离配置、测试账户/凭据与最小只读数据；不写生产账户；缺条件记 NOT RUN。
6. 报告区分：Fake/conformance PASS、实际公开只读 smoke PASS/FAIL/NOT RUN、账户授权读写 PASS/FAIL/NOT RUN。三者不得互相替代。
7. 记录来源版本/协议/适配器版本与脱敏证据；不输出原始 payload/凭据/用户数据。

## 5. 当前证据状态（Batch11-A）

| 项 | 状态 |
|---|---|
| 官方文档核实（Bangumi/TMDB） | 完成（见 §3，2026-10-29） |
| 官方文档核实（Open Library/Google Books/豆瓣） | NOT VERIFIED（网络不可达，未猜测） |
| 实际 API/Archive smoke | **NOT RUN**（本批不调用） |
| TMDB 条款/启用决定 | **未决**；默认禁用，需项目 owner 与人工法律/条款确认 |
| Bangumi Archive 许可/公开部署 | **未决**；默认仅本地/个人使用，公开部署前人工确认 |
| 账户 OAuth / 只读授权 / Snapshot | **NOT RUN**（不调用真实账户；按 Pre-E Gate 02 单独记录） |
| Provider conformance / Fake | 设计固定，**NOT RUN**（11-C 实现） |

任何一项未满足时，对应来源不得在 Batch11-C/Pre-E/11-E 报告中标 PASS；“三来源首批”整体也不得标完整通过。账户 OAuth/API 的离线 Fake 测试不等于真实账户 smoke。

## 6. Batch11-C 实施补录（2026-11-03）

本节只记录实际实现与测试范围，不改变 §1–§5 的来源条件与 NOT RUN 结论。

| 项 | 实际实现/证据 | 仍为 NOT RUN / 限制 |
|---|---|---|
| Provider Registry | `otakuneko_infrastructure/provider_registry.py`：显式注册公共查询、导入和账户 Connector；重复/能力缺失拒绝、默认关闭、按媒体类型/实体粒度/语言选择 | 未实现热加载、动态发现或配置热更新；默认构造不启用任何来源 |
| Provider 契约 | `otakuneko_services/provider_contracts.py` 与 `account_sync.py`：Descriptor、StoragePolicy、Lookup/Import/Account 能力、归一化 DTO、ProviderError、输出校验 | AccountSync 通过同一 Provider Registry 取得 Connector；Search/Detail-only 来源无需账户实现 |
| 跨来源搜索 | `otakuneko_services/catalog.py`：本地索引优先、最多 5 源、总 deadline 3 秒、单源超时、partial/status、候选不持久化、精确外部引用映射为已确认媒体 | Provider Adapter 当前只返回第一页；provider 深度分页、429 重试预算需 11-E/实测补齐 |
| 本地目录 | `catalog_repository.py` + 0002 迁移：标题/别名、外部引用、来源字段/评分/图片、广播 slot、导入 staging/版本、SQLite+PostgreSQL | 真实 100k/1M 容量与并发基准归 11-E；未实现公共→公共媒体合并 |
| Bangumi | `providers/bangumi/{lookup,archive,registration,account_connector}.py`：公开查询、账户只读 Connector 与 Archive JSONL 显式注册；OAuth token header、Archive staging/激活/失败保留旧 active 版本 | **真实 API/Archive smoke NOT RUN**；真实账号未使用；私有账户读取只允许用户授权范围 |
| TMDB | `providers/tmdb/`：Search/Detail、Bearer/api_key、429/5xx 错误归一、最小字段/图片 URL、30 天缓存策略、6 个月上限字段 | **真实 smoke NOT RUN**；默认禁用；AI/商业条款仍阻断启用；未接账户 API |
| Open Library | `providers/openlibrary/`：Search/Detail、描述性 UA、`persist_normalized_fields=false` | **未核实 + 真实 smoke NOT RUN**；默认禁用；字段不持久化；未批量抓取 |
| 测试 | `check_backend.py --work-package Batch11-C`：Ruff、格式、mypy、71 passed（含真实 PostgreSQL 空库迁移/目录往返）、wheel 内容；Fake Provider conformance、身份/别名/分页、Archive fixture、路由/超时/partial、权限/跨 owner、PG catalog 往返 | 三来源实际只读 smoke、真实 Archive 导入、账户授权、真实 Provider 429/超时均为 **NOT RUN** |

**身份/合并限制**：Batch11-C 只允许公共媒体持有外部引用；私有本地媒体确认外部身份/私有→公共合并未实现（`link_external_ref` 对私有媒体返回错误）。该能力不能由外部 Fake 冒充，列为后续工作；本地媒体/收藏/进度仍按 Batch11-B 独立可用。

**结论**：Provider conformance、内部身份、搜索/存储/隔离与双方言目录往返已通过 C 门禁；**首批三来源的“完整来源验收”仍未完成**，因为真实 smoke、TMDB 条款决定、Open Library 核实和 Bangumi 真实 Archive/账户证据都未取得。C 报告不得把 Mock/Fake/Archive fixture 写成实际来源已上线。

## 7. Batch11-D 实施补录（2026-11-03）

**历史范围提示：** 本节只保留当时实施事实与证据。该版本含 Push/query-operation/自动 Pull 的代码，现由 ADR-0012 明确废弃；历史 Batch11-D 报告与其 PASS 不追溯改写，也不满足 Pre-E Gate 02–04。

| 项 | 实际实现/证据 | 仍为 NOT RUN / 限制 |
|---|---|---|
| 账户绑定 | `AccountSyncService.register_binding` + `account_bindings`：前端凭据验证 external account、只存元数据、active external account 唯一、重复绑定拒绝、撤销 | 真实 Bangumi OAuth/API 未实测；绑定不保存 token，后续每次操作需前端重新提供凭据 |
| 凭据模型 | BYOK（ADR-0011）：import/push/query 每次携带 transient credential；服务/DB/operation/baseline 不保存 token；缺失/无效拒绝；模型 Host 已实现外部注入过渡（env + per-call 凭据） | 前端 per-Run 模型凭据、C 的 TMDB/Open Library 共享 key 路径尚未迁移 |
| 收藏镜像 | `external_collection_items`、有界分页（100 页/5000 条）、重复导入幂等、远端删除只标镜像 | 真实用户收藏页/字段/分页未实测；旧库不读取 |
| 基线/冲突 | `sync_baselines`/`sync_conflicts` 三向比较、open 冲突默认不覆盖、pull 字段默认空、显式 apply | `resolve_conflict(resolution=remote)` 尚未应用远端值到本地；真实冲突样本未验证 |
| 选择性回写 | `push_fields` 稳定 op_key/digest、pending→delivered/failed/unknown、同 key 重放/改参拒绝、`query_operation` 成功才推进 baseline；operation 不含凭据 | 真实 Bangumi PATCH/幂等语义未实测；Connector 查询当前仅返回 unknown（真实核对未实现） |
| 第二 Connector | Fake Connector 复用同一 Service，Library 不重写 | 当前测试复用同一 `fake` provider 命名空间，未用独立 provider id；独立 provider 复用需补测 |
| 真实账户 | 未授权、未调用 | **NOT RUN**；不得声称 Bangumi 账户同步已上线 |

**历史结论**：D 的 BYOK/Fake/隔离 SQLite + PG 迁移/门禁范围 PASS；真实 Provider Connection、账户读写、冲突远端应用、独立第二 Connector、模型/C 业务 Provider 的 BYOK 迁移当时未完成。该历史 PASS 不代表 ADR-0012 合规或 Pre-E Gate 通过。

## 8. Pre-Batch11-E 官方 OAuth 与只读端点复核（2026-11-04）

复核来源为 [Bangumi OAuth 官方指南](https://raw.githubusercontent.com/bangumi/api/master/docs-raw/How-to-Auth.md) 与 [Bangumi v0 OpenAPI](https://raw.githubusercontent.com/bangumi/api/master/open-api/v0.yaml)。仅检查公开规范，没有使用账号、申请 Token、调用 API 或访问真实收藏。

| 官方契约观察 | 本项目处理 |
|---|---|
| OAuth authorization-code；授权码有效期 60 秒；换 Token 时需要应用 `client_secret`；Access Token 文档有效期 604800 秒并返回 Refresh Token | 只在可信服务端用受信配置换 Token；access token 只交付一次供客户端易失内存持有；refresh token 即时丢弃；不写入 DB/Journal/log/cache/disk，失效后重新授权；授权码或交换结果不确定时不自动重试 |
| OAuth `scope` 标记为未实现，规范未声明 PKCE | 不宣称已获得 scope 隔离，不假设 PKCE；依靠本地 Session、绑定/账号复验和每次授权边界控制 |
| `GET /v0/me` 返回当前 Access Token 对应用户；`GET /v0/users/{username}/collections` 是账户收藏读取路径 | 绑定与每次私有读取均先取得 `/v0/me` 的稳定 numeric ID 并精确匹配；只有同一已核验响应的 username 可短时用于路由，username 永不作为身份回退或持久主键 |
| `POST /v0/search/subjects` 是搜索；OpenAPI 另含集合创建/修改端点 | Search POST 按只读语义允许；集合创建/修改端点加入拒绝白名单，不存在业务写 capability |

上述是文档核实，不是实际 OAuth/API 行为验证。Stage 02 使用受信固定 origin/path/method allowlist 与 MockTransport 测试；真实账户 smoke 仍单列 NOT RUN。公共 Provider 应用 key 与用户 OAuth Token 是不同凭据，前者只可用于获准的公开只读查询。

## 9. TMDB 来源服务任务1 实施补录（2026-12-01）

- `StoragePolicy` 新增 `catalog_persistence_allowed: bool = True`：覆盖外部引用、标题、来源字段、评分/图片与关联数据四类目录写入；`_persist_entity` 共享入口与各公开写方法同源检查。
- `CatalogService` 检查点：`materialize_external_ref`、`ensure_external_entity`、`link_external_ref`、`refresh_media`、`import_entities`、`_refresh_cover` 在 Provider 调用/事务前拒绝；`refresh_media_if_stale` 对禁用持久化来源直接返回已存详情（read repair 保留）；`_persist_entity` 兜底拒绝。
- `tmdb-online-v1` 设 `catalog_persistence_allowed=false`；TMDB 仍可被在线 Search/Detail 使用，但目录不物化、不绑外部引用、不写来源字段/评分/图片/关联，导入不可用。
- 回归测试：`backend/tests/backend/integration/test_catalog_routing.py`（MockTransport 计数出站请求；覆盖物化/收藏绑定/ensure/导入/显式刷新/自动刷新/封面补全与多来源共存）。真实 TMDB smoke 仍为 **NOT RUN**（无凭据、离线验证）。

## 10. TMDB 显式导入实施补录（2026-12-04，Batch16）

- 用户于 2026-12-04 选定方案 A：从 TMDB 预览**显式导入**为本地媒体，之后可收藏/记进度；搜索、自动刷新、封面补全与批量导入仍不落库。部署者承担 TMDB Terms 判断（非商业、非 ML/AI 关联、署名、缓存 ≤6 个月）；默认仍停用。
- `StoragePolicy` 新增 `explicit_import_allowed: bool = False`：`catalog_persistence_allowed` 仍是自动/后台写入总开关；`explicit_import_allowed` 只允许 trusted user action 经 `materialize_external_ref`/`MediaCollectionService.collect` 物化一次。
- `tmdb-online-v1` 设 `catalog_persistence_allowed=false` + `explicit_import_allowed=true`；`materialize_external_ref` 使用 `_require_user_import` 门禁并以 `_persist_entity(explicit_import=True)` 写入，其余 `ensure_external_entity`/`link_external_ref`/`refresh_media`/`refresh_media_if_stale`/`import_entities`/`_refresh_cover` 继续拒绝并 0 外呼。
- 显式导入复用既有 `POST /api/v2/library/collect`（不新增路由）：字段仍按 `tmdb-online-v1` 只写最小归一化字段、来源评分与图片 URL（不下载图片、不做衍生数据集）；重复点击/同 `request_key` 幂等返回既有 media，不同 key 重复收藏返回 `conflict`；导入是快照，不自动刷新。
- 回归测试：`backend/tests/backend/integration/test_tmdb_manual_import.py`（HTTP 201/幂等/冲突/停用零外呼/搜索不落库）、`test_catalog_routing.py`（显式物化成功、其余路径 blocked）、`test_media_collection.py`（策略拒绝）、`tests/backend/contracts/test_providers.py`（策略默认值契约）、前端 `FindWorksPanel.test.tsx`。真实 TMDB smoke 仍为 **NOT RUN**（需部署者确认条款并配置 Token 后单列执行）。

