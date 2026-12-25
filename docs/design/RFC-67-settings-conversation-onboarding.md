# RFC-67 · 设置中心、对话交互、设置工具化与新手引导共享设计（P0）

| 项目 | 内容 |
| --- | --- |
| 状态 | Draft → 待合并（2026-12-25 Owner 已确认本稿与 U1–U7 口径；不授予代码越权实施或对外发布权限） |
| 日期 | 2026-12-25 |
| 基线 | `origin/main` `c57fc72faff3135486862e06ca24a8b4b7c934f1` |
| 关联议题 | [#67 总设计与实施协调](https://github.com/ShowayLiao/OtakuNeko/issues/67) · [#58 对话式新手引导](https://github.com/ShowayLiao/OtakuNeko/issues/58) · [#59 体验升级 14 项](https://github.com/ShowayLiao/OtakuNeko/issues/59) · [#60 设置中心统一](https://github.com/ShowayLiao/OtakuNeko/issues/60) · [#62 全量设置工具化](https://github.com/ShowayLiao/OtakuNeko/issues/62) |
| 基准文档 | `RFC-05-A` 第四稿（分支 `docs/58-conversational-onboarding-rfc`，提交 `8100eac2b5746bcd5d44b4063c071ebf579253bf`，未合并） · [RFC-59 账号生命周期](RFC-59-account-lifecycle.md) · [RFC-59 对话与可视化](RFC-59-conversation-ui.md) · [PR #61 验证报告](../reports/Cloud-Performance-Integrations-UI-Progress.md) |
| 配套 ADR 草案 | [ADR-0051 · 设置唤起、临时草稿编辑授权与强制双重确认](../adr/ADR-0051-settings-tool-delegation-and-confirmation.md)（Proposed） |
| 风险分级 | **高风险**（涉及 Agent 工具权限、认证会话、凭据隔离、持久化与数据删除；本文档仅做设计与评审基线，不授予开发、合并、破坏性操作或对外发布权限） |

> 本文是 #67 规定的 **P0 唯一共享设计文档**。后续 P1–P5 所有 PR 均须按本文件声明阶段、复用目标 ID 与边界；若需要变更权限、协议或持久化语义，先修订对应 Contract / ADR 再编码。未合并分支 `docs/58-conversational-onboarding-rfc` 本轮保持只读不动，本文 §3 与 §9 明确列出对 `RFC-05-A` 第四稿的修订点。

---

## 0. 职责与复用边界（四单只实现一次）

| 主责 | 只实现一次的能力 | 其他入口如何复用 |
| --- | --- | --- |
| #60 设置中心 | 设置目录注册表、5 组导航框架、视觉规范、可独立挂载的业务表单/控件、校验与原有保存流程 | #58、#62 挂载相同控件，自行提供紧凑卡片布局、说明文字与确认操作按钮 |
| #59 应用与对话 | 访客与登录衔接、受限导航白名单解析、组合回复渲染、非阻塞 `InteractionPanel` 卡片外壳、历史只读回放 | #58、#62 共用卡片外壳、输入不阻塞规则与历史只读边界 |
| #62 设置工具化 | 通用工具 `open_settings` 与临时 `edit_settings`、`SettingsEditGrant` 临时授权、草稿版本、可撤销预览、差异确认及覆盖清单校验 | #60 提供可脱离页面的控件，#58 按当前步骤与权限复用相同目标 ID |
| #58 新手引导 | 模型接入与检测编排、`onboarding` / `setup_help` 引导与帮助编排、三幕转场动效、暂停恢复、完成摘要与四张探索卡 | 复用 #60 表单、#59 对话容器、#62 设置目标，独立持久化五项引导结果 |

---

## 1. 设置目录与覆盖清单初版（#60、#62、#59 共用）

### 1.1 目录结构与命名规则

基于现有 [`frontend/src/features/Settings/nav.ts`](../../frontend/src/features/Settings/nav.ts) 的 3 组（`general`、`ai`、`data`）扩展为 **5 组**，新增 `extensions`（扩展）和 `account`（账号与隐私），把 `integrations` 与 `skills` 从 `ai` 迁入 `extensions`。

- **稳定 `target_id` 格式**：`<group>.<section>[.<detail_or_dialog>]`（仅小写字母、数字、点号、下划线与连字符），供以下四处**唯一共享**：
  1. `#60` 侧栏导航、二级详情与返回定位；
  2. `#59` 第 09 项对话受限跳转按钮的目标解析（仅暴露白名单子集）；
  3. `#62` `open_settings` / `edit_settings` 的目标校验；
  4. `#58` 新手引导五步映射。
- **权限边界**：前端目录仅控制展示与定位，**不得**作为授权依据；服务端独立校验部署模式、`feature` 注册状态、当前身份、资源归属与工具策略。`forbidden` 或未确认项不在导航、工具结果或错误文案中泄漏存在性。
- **旧路由兼容（仅重定向，不新增第二套表单）**：
  - `/settings` → `/console/appearance`
  - `/settings/personal` → `/console/memory`
  - `/console/settings/accounts` → `/console/settings/data-sources/bangumi.account`
  - `/console/data` → `/console/settings/data-sources/bangumi.account`
  - `/console/settings/data-sources/bangumi.api` → `/console/settings/data-sources/bangumi.public`

### 1.2 覆盖清单初版（对照 `origin/main` 实际代码盘点）

> 图例：`P2/P3/P5` 为拟接入阶段；「AI 可编辑草稿字段」仅在用户显式点击「让 AI 帮我调整」并确认范围后开放，**任何项均无 AI 保存工具**。

#### 通用（`general`）

| `target_id` | 现有路由 / 弹窗 | 现有组件（`origin/main`） | 持久化与现行保存语义 | 可见条件 / Feature | AI 可编辑草稿字段（初版提案） | 预览方式 | 仅限本人操作 | 帮扶 ID / 引导步骤 | 阶段 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `general.appearance` | `/console/appearance` | `features/Settings/AppearanceSettings.tsx` | **现状**：`appearance`、`primaryColor` 即时写全局 `localStorage`（`APP_THEME_APPEARANCE`、`APP_PRIMARY_COLOR`），`theme` 同步 PATCH `/settings` 且不读回。**U1 已定案**：复用既有 `settings` 表新增 `primary_color` 键，认证后同步服务端与本地（无新建表迁移） | 始终可见 | `appearance`（`light`/`dark`/`system`）、`primaryColor`（预设色枚举） | 内存态覆盖 CSS Token/主题，零存储与网络写入，可撤销 | 最终确认应用 | `help.appearance` / 引导① `appearance` | **P2** |
| `general.external_links` | `/console/settings/external-links` | `features/Settings/ExternalLinksSettings.tsx` | `localStorage`（`otakuneko.external-links.v1`），纯本地跳转配置 | 始终可见 | `items[].enabled`、`items[].pinned`、排序、新增/编辑非内置项草稿（校验模板变量与协议白名单） | 列表差异 + 示例作品 URL 预览，不写存储 | 删除/恢复默认、最终确认应用 | `help.external_links` | P5 |
| `general.external_links.editor` | 弹窗（新增/编辑） | 同上内嵌弹窗 | 同上 | 始终可见 | 名称、模式（搜索/直达）、URL 模板、适用类型（拒绝 `javascript:` 等非 HTTP(S)） | 示例作品链接实时预览 | 确认保存、删除 | `help.external_links` | P5 |
| `general.genui` | `/console/settings/genui` | `features/Settings/GenuiSettings.tsx` | `localStorage`（`nkn:genui:prefs:v1`），即时写入 | 始终可见 | `enabled`、`displayMode`、`density`、`images`、`defaultLayout`、`animations` | 差异说明与轻量样式预览 | 确认应用 | `help.genui` | P5 |

#### AI 与个性化（`ai`）

| `target_id` | 现有路由 / 弹窗 | 现有组件（`origin/main`） | 持久化与现行保存语义 | 可见条件 / Feature | AI 可编辑草稿字段（初版提案） | 预览方式 | 仅限本人操作 | 帮扶 ID / 引导步骤 | 阶段 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `ai.models` | `/console/models` | `features/Models/ModelManagementPage.tsx`、`TrialModelCard.tsx` | 个人模型配置见 `useApiStore`（本地 `localStorage`；云端按 `user_id` 隔离的 `sessionStorage`）；体验资格见 `/trial/status` | 始终可见（体验卡按 `capabilities.trial_model.available` 显隐） | **无敏感字段**；仅可唤起并引导定位 | 当前选中/额度真实状态只读展示 | 选择/切换付费模型、邀请码兑换、触发真实连通性探测 | `help.models` / 引导前置接入 | **P3** |
| `ai.models.provider` | `/console/models/[provider]` | `features/Models/ProviderSettingsPage.tsx` | **现行风险**：输入即调用 `setProviderConfig` 自动写入 `useApiStore` | 始终可见（按已支持 provider 白名单） | `enabled`、`contextWindow`、`maxOutputTokens`、`baseUrl`（须白名单/SSRF 校验，禁含凭据） | 参数与费用影响差异预览，**不写 store、不外呼测试** | **API Key 输入/清除**、连接测试、启用高成本模型、确认保存 | `help.models_provider` | **P3** |
| `ai.models.add_picker` | 弹窗（添加服务商网格） | `ModelManagementPage.tsx` 内弹窗 | 无持久化 | 始终可见 | 无（纯唤起选择） | — | 选择后跳转二级配置页 | `help.models` | **P3** |
| `ai.models.trial` | 内嵌卡片/引导接入卡 | `features/Models/TrialModelCard.tsx` | 后端 `/trial/status`、`/trial/redeem` | `capabilities.trial_model.available` | 无 | 资格与剩余额度只读状态 | **输入并提交邀请码**、重测连接 | `help.models_trial` | **P3** |
| `ai.styles` | `/console/personalization` | `features/Personalization/StyleGallery.tsx` | `localStorage`（`otakuneko.style-preferences.v1`） | 始终可见 | 预设选择与非敏感风格偏好草稿 | 差异对比，明确标注「仅本地保存 / 是否影响对话」 | 确认应用、删除自定义风格 | `help.styles` | **P3** |
| `ai.styles.editor` | `/console/personalization/new`、`/console/personalization/[id]/edit`（拟改为弹窗/详情） | `features/Personalization/` | 同上 | 始终可见 | 风格名称、语气/长度等非敏感字段 | 文本效果预览，零写入 | 确认保存、删除 | `help.styles` | P5 |
| `ai.memory` | `/console/memory` | `features/Personal/PersonalSettingsPage.tsx`（含偏好、便签、自动记忆、学习、活动） | 服务端个人记忆与设置 API（按账号隔离） | 始终可见（部分能力受后台模型配置约束） | `privacy.memory`、`privacy.activity`、`privacy.analytics`、基础学习开关草稿 | 明确标注「将开启/关闭的数据收集与后台模型调用影响」 | 新增/删除个人偏好或便签、后台模型授权、确认应用 | `help.memory` / 引导⑤ `memory` | **P3** |
| `ai.memory.learning` | `/console/memory` 子区 | `features/Personal/PersonalLearningPanel.tsx`、`PersonalBackgroundPanel.tsx` | 服务端学习设置 | 始终可见 | 学习开关与频率等非敏感选项草稿 | 费用/后台调用影响提示 | **后台模型授权**、确认应用 | `help.memory` | **P3** |
| `ai.web_retrieval` | `/console/settings/web-retrieval` | `features/Settings/WebRetrievalSettings.tsx` | 服务端按 `owner` 隔离快照（PR #61 B02-01）+ `settings.web_retrieval` | `capabilities.web_retrieval.available`（不可用时隐藏入口并守卫路由） | `enabled`（暂停/恢复草案）、`allow_paid_calls`、`confirm_each_call`、单次检索上限、每次结果数（受服务端硬上限约束） | 费用承担方、共享额度、审批与收费影响差异预览 | **API Key 新增/更换/移除**、启用付费调用、确认应用 | `help.web_retrieval` / 引导④ `web_search` | **P3** |
| `ai.web_retrieval.key_dialog` | 弹窗（密钥管理） | 同上内弹窗（P1/P3 收口） | 服务端密文存储，绝不回显 | `capabilities.web_retrieval.available` 且本人可管理 | **禁止 AI 编辑** | — | 全部密钥操作均限本人表单输入 | `help.web_retrieval` | **P3** |

#### 扩展（`extensions`，自原 `ai` 拆出）

| `target_id` | 现有路由 / 弹窗 | 现有组件（`origin/main`） | 持久化与现行保存语义 | 可见条件 / Feature | AI 可编辑草稿字段（初版提案） | 预览方式 | 仅限本人操作 | 帮扶 ID | 阶段 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `extensions.integrations` | `/console/integrations` | `features/Integrations/IntegrationsListPage.tsx` | 含插件列表与 MCP 服务列表 | 始终可见 | 无（纯列表唤起与导航） | — | 启用/停用/删除 | `help.integrations` | P5 |
| `extensions.mcp.detail` | `/console/integrations/mcp/[id]`、`/console/integrations/mcp/media`、`/console/integrations/mcp/server/[id]` | `McpDetailPage.tsx`、`ExternalMcpDetailPage.tsx` | `settings.agent_mcp_services`（第一方 MCP 开关）+ 外部 MCP 注册 | 按已注册 `server_id` 白名单与当前权限过滤 | 第一方 MCP 服务启用状态、允许工具开关草稿（**严禁 AI 扩权自己正在使用的高风险工具或审批策略**） | 突出显示新增/移除的工具与调用权限变化 | **连接凭据/地址变更**、确认保存、删除外部 MCP | `help.mcp` | P5 |
| `extensions.mcp.add` | `/console/integrations/add` | `AddMcpPage.tsx` | 外部 MCP 注册接口 | 按部署模式与管理员/本人权限 | 非敏感名称/描述草稿（禁止 AI 自动写入远端地址或 Token） | 地址与权限影响提示 | 地址与凭据提交、确认注册 | `help.mcp` | P5 |
| `extensions.skills` | 暂未开放（占位） | 无 | 未实现 | 隐藏入口（`availability: "unavailable"`） | 未开放 | — | — | — | 随功能开放 |

#### 数据与服务（`data`）

| `target_id` | 现有路由 / 弹窗 | 现有组件（`origin/main`） | 持久化与现行保存语义 | 可见条件 / Feature | AI 可编辑草稿字段（初版提案） | 预览方式 | 仅限本人操作 | 帮扶 ID / 引导步骤 | 阶段 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `data.sources` | `/console/settings/data-sources` | `features/Integrations/DataSourceListPage.tsx` | 服务端能力投影 | `feature: "data_sources"` 或云端个人数据源能力（**按 PR #61 R02 严格校验新鲜快照**） | 无（列表导航） | 状态只读 | — | `help.data_sources` | **P3** |
| `data.sources.bangumi_public` | `/console/settings/data-sources/bangumi.public` | `BangumiPublicSourceDetail.tsx` | 服务端公共数据源配置 | `local_single_user` 或管理员 | **云端普通用户禁访禁改**；本机可编辑非敏感项待定 | — | 公共配置与测试 | `help.bangumi` | P5 |
| `data.sources.bangumi_account` | `/console/settings/data-sources/bangumi.account` | `BangumiAccountSourceDetail.tsx`、`PersonalBangumiAccount.tsx`、`BangumiCollectionSync.tsx` | 服务端按 `owner` 密文存储（PR #61 B03-02/R02，幂等账本） | 个人 Bangumi 能力可用 | **禁止 AI 编辑凭据与授权**；仅可唤起并说明状态 | 状态只读（最近检查时间与绑定状态） | **OAuth 授权 / Token 绑定 / 重授权 / 断开 / 连接测试 / 收藏同步**（不自动授权 AI） | `help.bangumi` / 引导② `bangumi` | **P3** |
| `data.sources.tmdb` | `/console/settings/data-sources/[id]`（个人 TMDB；现行路径亦经 `/console/integrations/mcp/[id]` 直达） | `DataSourceDetailPage.tsx`、`PersonalTmdb.tsx` | 服务端按 `owner` 密文存储（PR #61 B02-02/B02-03：Cloud 仅个人 BYOK，部署级 Token 在 Cloud 不生效） | `local_single_user` 或 Cloud `capabilities.personal_tmdb` | **禁止 AI 编辑凭据**；仅可唤起并说明状态 | 状态只读（已保存/未验证/未配置） | **个人 TMDB API Read Access Token 填写/替换/移除、连接测试** | `help.tmdb` / 引导③ `tmdb` | **P3** |
| `data.storage` | 暂未开放（占位） | 无 | 未实现 | 隐藏入口（`availability: "unavailable"`） | 未开放 | — | — | — | 随功能开放 |

#### 账号与隐私（`account`，配合 #59 第 03、13 项新增分组）

| `target_id` | 拟议路由 / 弹窗 | 现有/拟建组件 | 持久化与现行保存语义 | 可见条件 | AI 可编辑草稿字段 | 预览方式 | 仅限本人操作 | 帮扶 ID | 阶段 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `account.profile` | `/console/settings/account`（拟建） | 待 P1-C / P5 建设 | 服务端认证与账号信息 | 已登录 | 无（首版仅唤起查看） | 只读账号摘要 | 修改密码、恢复码、退出 | `help.account` | P5 |
| `account.legal` | `/console/settings/legal` 或弹窗（拟建） | 复用 #59 第 03 项协议弹窗正文 | 服务端发布生效版本与保留期 | 仅 `server_multi_user`（本地版遵循开源许可，不显示云端协议勾选） | 无 | 只读正文 | 阅读确认（登录/注册勾选见 #59 第 03 项） | `help.legal` | **P1-C**（正文复用）/ P5（设置页） |
| `account.clear_data` | 专用流程弹窗（#59 第 13 项） | 待独立高风险 PR | 见 [RFC-59 账号生命周期](RFC-59-account-lifecycle.md) §4 | 已登录 | **严禁 AI 编辑或纳入批量应用** | 仅可唤起专用入口说明页 | **身份复核 + 二次确认 + 单次凭证** | `help.account_delete` | P5（高风险单列） |
| `account.delete` | 专用流程弹窗（#59 第 13 项） | 待独立高风险 PR | 同上 | 已登录 | **严禁 AI 编辑或纳入批量应用** | 仅可唤起专用入口说明页 | **身份复核 + 二次确认 + 撤销全会话** | `help.account_delete` | P5（高风险单列） |

> **遗漏守卫要求（P2/P5 落地）**：新增前端静态一致性测试，断言 `settingsGroups` 与全部可路由二级详情/弹窗均已在目录注册表中登记 `target_id`；未登记者阻断 CI。

---

## 2. 页面与控件分离（#60）

1. **三层拆分**：
   - **壳层（`SettingsShell` / `ChatSettingsCard` / `OnboardingStepCard`）**：只负责导航、标题、间距、收起/展开、操作栏和焦点归还。
   - **控件层（`SettingsControls` / `AppearanceControl` / `WebRetrievalForm` 等）**：纯受控表单接口：`value`（已保存或草稿）、`draftDiff`、`readOnly`、`validationErrors`、`onChange`、`onRequestAiEdit`、`onConfirmApply`、`onCancel`、`helpTopicId`。**不自行依赖路由、侧栏、全局页面布局或强制写入 `localStorage`**。
   - **适配/读写层**：统一校验、幂等键管理（`idempotencyKeyFor`）、版本冲突核对与错误文案映射。
2. **视觉基准（沿用 #60 已确认规范）**：
   - 设置页使用「星空苏打」A 版体验卡、A 版清晰字体（中文优先 Noto Sans SC，英文/数字优先 Segoe UI Variable Text / Segoe UI）、顶栏约 64px、浅灰蓝侧栏约 220px、主区居中 max-w-800px、双色语义连排一级页标题。
   - 侧栏选中态复用 `animated/03-Paws.svg`「趴趴」猫，前爪跨选中栏底边约 4px；默认静止，悬停/键盘聚焦播放最多一轮（约 4.4s），尊重 `prefers-reduced-motion`；装饰层 `pointer-events: none`、`aria-hidden="true"`、不入焦点序。
   - 对话与引导内嵌卡片复用设计 Token 与同一套核心控件，**不复制整页侧栏、顶栏和独立导航**。
   - 清理重复说明与内部字段名；参数原理解释迁入可点击/键盘可达的问号提示，填写示例放表单内；费用、权限、未验证、未生效、错误保留在决策处。

---

## 3. 工具契约与权限（修订 RFC-05-A 第四稿；详见 ADR-0051）

### 3.1 对 `RFC-05-A` 第四稿的明确修订

| 维度 | `RFC-05-A` 第四稿（`8100eac2`） | 本次 P0 修订（#67 / #62 统一结论） |
| --- | --- | --- |
| 展示工具设计 | 分别注册 6 个 `open_model_settings` / `open_theme_picker` / `open_bangumi_settings` / `open_tmdb_settings` / `open_web_search_settings` / `open_memory_settings` | **废止分散注册**，统一收敛为常驻 `open_settings`（按白名单 `target_id` 与合法定位参数路由，不能预选/写入/提交） |
| AI 辅助编辑草稿 | 仅展示，不支持草稿编辑 | 新增**临时工具** `edit_settings`：仅在用户点击「让 AI 帮我调整」并确认允许字段范围后由服务端签发 `SettingsEditGrant` 临时开放；**无保存工具**，最终须用户另行点击「确认应用」 |
| 新手引导默认策略 | 仅用户手动操作 | **引导默认仍沿用手动选择**；若 P4 后需在引导内开启 `edit_settings` 草稿协助，须单独确认 `ADR-0051` 并满足「预览/编辑不推进步骤」约束 |
| 工具权限模式关系 | 「引导期间禁止绕过」 | 扩展至**所有对话与所有模式**：`manual`、`auto`、`full_access` 均**不能**跳过「授权编辑」和「确认应用」两次用户操作 |

### 3.2 两个通用工具契约草案

| 工具 | 可用时机 | 参数 Schema（严拒额外字段 `additionalProperties: false`） | 返回结果边界 |
| --- | --- | --- | --- |
| `open_settings` | 常驻；目标集合由服务端按当前身份、部署模式与 `feature` 过滤 | `{ target_id: string, focus_section?: string }`（**严禁** `preset`、`value`、`submit`、`url`、`account_id`、`redirect`、`auto_apply`） | 仅返回已确认存在的 `card_id`、`target_id`、`mode: "manual"`、可读状态摘要（**不含任何凭据或敏感原文**）；客户端挂载对应真实控件 |
| `edit_settings` | **仅**存在有效 `SettingsEditGrant` 且未超时/未撤权/未消费时出现在该轮工具集 | `{ card_id: string, draft_id: string, expected_draft_version: int, grant_id: string, patch: Record<allowed_field, value> }` | 服务端校验 Grant 全字段绑定、字段白名单与 Schema 后，返回更新后的 `draft_version` 与脱敏差异摘要（**不写入持久化配置、不触发外部调用**） |

### 3.3 权限与三模式矩阵

| 动作 | `manual` | `auto`（自动审阅） | `full_access`（完全允许） |
| --- | --- | --- | --- |
| `open_settings(target_id)`（唤起，零写入） | 允许（经 Policy 目标校验） | 允许（经 Policy 目标校验） | 允许（经 Policy 目标校验） |
| 无 `SettingsEditGrant` 调用 `edit_settings` | **服务端拒绝** | **服务端拒绝** | **服务端拒绝** |
| 有 Grant，字段越界 / 跨草稿 / 过期 / 撤权 / 换会话 | **服务端拒绝** | **服务端拒绝** | **服务端拒绝** |
| 有有效 Grant，修改白名单草稿字段 | 允许（仅改草稿） | 允许（仅改草稿） | 允许（仅改草稿） |
| 持久化保存配置（「确认应用」） | **仅限可信 UI 用户点击** | **仅限可信 UI 用户点击** | **仅限可信 UI 用户点击** |
| 凭据输入、账号绑定、兑换、连接测试、同步、注销/清除 | **仅限专用表单用户本人操作** | **仅限专用表单用户本人操作** | **仅限专用表单用户本人操作** |

> 实现机制对齐 [ADR-0022](../adr/ADR-0022-run-permission-modes.md) 第 8 条：核心约束通过确定性 `ToolPolicy` + `SettingsEditGrant` 服务端验证与无保存工具实现，不依赖模型自律、提示词或前端隐藏按钮。

### 3.4 `SettingsEditGrant` 绑定与失效条件

- **绑定字段**：`grant_id`、`tenant_id`、`owner_ref`、`session_id`、`card_id`、`draft_id`、`target_id`、`allowed_fields`（不可变集合）、`base_revision`（打开草稿时原配置版本）、`draft_version`、`issued_at`、`expires_at`（短 TTL，如 15 分钟可配置）、`revoked_at`、`consumed_at`。
- **立即回收/失效触发**：用户点击「确认应用」提交（无论最终成功或失败均结束本次授权，重开需再授权）、点击「取消」/「结束协助」、关闭卡片、切换会话、切换账号/退出、授权超时、相关资源权限或 `feature` 变更。
- **并发与迟到响应**：草稿维护单调递增 `draft_version`；AI 的迟到响应若携带旧 `draft_version` 或已失效 `grant_id`，一律丢弃，不得覆盖用户手动微调；取消协助后立即回滚内存态预览。

---

## 4. 状态与副作用边界（#60、#62）

### 4.1 三态严格分离

| 状态层 | 所在位置 | 写入时机 | 是否允许触发外部调用/计费/授权/同步 |
| --- | --- | --- | --- |
| `saved`（已保存） | 服务端 DB / 既定 `localStorage` | 仅手动路径既有提交，或用户点击「确认应用」后经可信接口成功返回 | 仅对应用户确认的保存行为 |
| `draft`（编辑草稿） | 卡片绑定内存态（关联 `draft_id`、`draft_version`、`base_revision`）；**敏感字段永不持久化** | 用户修改草稿，或持有效 Grant 的 `edit_settings` | **否** |
| `preview`（临时预览） | 纯内存渲染覆层（如 `LobeProvider` 临时主题覆层） | AI 或用户调整外观草稿时实时更新 | **否**（禁写 `localStorage`、禁调 `settingsService.update`） |

### 4.2 既有自动保存逻辑盘点与整改要求

| 模块 | 当前 `origin/main` 行为（实查） | P1/P2/P3 整改要求 |
| --- | --- | --- |
| 外观（`LobeProvider.tsx` + `AppearanceSettings.tsx`） | `setAppearance` / `setPrimaryColor` 直接写 `localStorage`；`AppearanceSettings` 立即 PATCH `/settings` 的 `theme`，**且不从服务端读回 `theme`，`primaryColor` 未入库** | 1) 为 `LobeProvider` 增加不落盘的内存态 `previewOverride`（取消/关闭/卸载自动还原）；2) 手动设置中心保留即时生效语义；3) 对话草稿模式下改为显式「确认应用」后才写入；4) **U1 已定案**：复用 `settings` 表新增 `primary_color` 键并在认证后同步服务端与本地（切号不串色） |
| 模型服务商（`ProviderSettingsPage.tsx` + `useApiStore.ts`） | 任何字段变更即调 `setProviderConfig` 自动写入 `localStorage`（本地）/ 按 `user_id` 分桶的 `sessionStorage`（云端） | 拆出受控表单草稿状态；对话内与「需保存」编辑模式禁止按键直写 store，仅在点击保存/确认应用后落盘；`apiKey` 永远不进 AI 草稿 |
| 外部链接（`ExternalLinksSettings.tsx`） | `otakuneko.external-links.v1` 版本化 `localStorage`（保存时写入） | 复用其弹窗表单；AI 仅可编辑草稿，确认后走同一校验与存储函数 |
| GenUI 显示（`GenuiSettings.tsx`） | `nkn:genui:prefs:v1` 即时写 `localStorage` | 控件层解耦为受控值 + `onChange`，手动页保持即时生效，对话卡片走草稿 → 确认应用 |
| 语气与风格（`StyleGallery.tsx`） | `otakuneko.style-preferences.v1` `localStorage` | 卡片内明确标识「仅本地保存 / 是否影响对话」，解耦受控草稿 |

### 4.3 版本冲突、部分成功与结果未知

- **确认绑定**：用户点击「确认应用」携带 `{ card_id, draft_id, draft_version, base_revision, idempotency_key }`；若 `saved` 的当前 revision 已不等于 `base_revision`，或用户确认后草稿发生变更，**拒绝静默覆盖**，重新加载当前值并展示新差异要求用户再次确认。
- **部分成功**：多字段涉及跨存储（如外观同时写 `localStorage` 与服务端 `/settings`）时逐项汇报成功/失败/未确认，不得全盘回显「已保存」。
- **结果未知**：超时或网络中断时保留同一 `idempotency_key` 与「结果未确认」提示，先通过读取接口核实真实状态，**严禁盲目自动重放**（对齐 PR #61 R02B 模式）。

---

## 5. 卡片外壳、消息信任与四种行为（#59、#58、#62）

### 5.1 复用 `InteractionPanel` 外壳但隔离阻塞语义

- 现有 [`InteractionPanel.tsx`](../../frontend/src/components/chat/InteractionPanel.tsx) 仅负责表面、标题、内容槽与页脚，**不含协议耦合**，可直接作为三类面板的共用外壳：
  1. **真实 `AskUser` / `Approval` 面板**：维持现有暂停语义（`sendPaused` 阻塞输入框），命令与回执通道独立不变。
  2. **非阻塞设置卡片（`ChatSettingsCard` / `OnboardingStepCard`）**：**不设置 `sendPaused`**；展示它的 Run 正常结束；用户在卡片打开期间可继续发送普通追问轮次，表单按 `(owner_ref, session_id, card_id)` 保持稳定，**追问不得重建表单或清空草稿**。
  3. **历史消息回放**：仅展示当时允许保存的只读结果摘要（不含凭据、不含可操作按钮、不恢复过期授权、不重新触发请求）。

### 5.2 四种用户可见行为的严格区分

| 行为类型 | 触发方式 | 是否离开对话 | 是否写入业务状态 | 典型场景 |
| --- | --- | --- | --- | --- |
| 跳转 | 用户点击受限导航按钮（#59 第 09 项） | 是（返回保留会话与滚动位置） | **否** | 「查看周六时间条」「去模型设置」 |
| 预填消息 | 用户点击探索卡（#58 第三幕） | 否 | **否**（已有草稿时先确认替换） | 「搜索作品」「分析我的喜好」 |
| 编辑草稿 | 用户授权后由 `edit_settings` 更新，或用户手动在草稿态调整 | 否 | **否**（仅内存草稿与预览） | 「紫色换成偏蓝的」 |
| 正式提交 | 用户在可信 UI 点击「确认应用」/专用表单提交 | 视业务而定 | **是**（走原保存/授权接口） | 保存外观、绑定 Bangumi、确认注销 |

### 5.3 消息与输出信任边界

- 普通 GenUI / 富内容块、模型纯文本、历史消息、Memory、ToolResult **一律不能取得设置操作权**，也不能伪造授权状态或「已保存」标记。
- 设置卡片仅接受两类可信来源：
  1. 应用内置确定性流程（如未接通模型时的接入卡、引导五步编排）；
  2. 服务端已提交、绑定当前 `owner_ref` + `session_id` + `run_id` 的 `open_settings` 工具结果投影。
- 与 [RFC-59 对话与可视化](RFC-59-conversation-ui.md) 协调：普通受限跳转按钮（`Navigate`）、可信日程来源、新图表节点按该稿提议走 `spec_version: 3` 协商（实施前单独提交 `CONTRACTS.md` 与 `ADR-0049` 后继修订）；`open_settings` / `edit_settings` 属于工具与卡片协议，**不借用 `GenUI Button.sources` 或模型输出 JSON 触发**。

---

## 6. 登录与新手引导状态机（#59、#58）

### 6.1 展示顺序与三维状态分离

**禁止**用单一布尔值混用身份、模型可用性与引导进度。三者各自独立：

1. **身份状态**（`guest` / `authenticating` / `authenticated` / `error`）：由 `useAuthStore` 与服务端会话决定。
2. **模型可用性**（`none` / `saved_unverified` / `trial_bound_unverified` / `probing` / `ready` / `failed`）：基于真实配置与探测结果，**资格预检成功 ≠ 连通性通过**。
3. **引导进度**：独立记录五步（`appearance`、`bangumi`、`tmdb`、`web_search`、`memory`）结果与阶段（`not_started` / `in_progress` / `paused` / `completed`）。

展示优先级（严格按自上而下判定，并始终保留无模型手动使用入口）：

```mermaid
flowchart TD
    S0[guest 未登录 / 退出后] -->|访客布局: 隐藏侧栏与会话面板| S1[点击登录/注册 + 云端主动勾选协议]
    S1 -->|注册成功并建立会话| S2{模型可用性}
    S1 -->|本地版| S2
    S2 -->|none / failed / unverified| S3[居中欢迎 + 模型接入卡 / 可选暂不接入进入手动模式]
    S2 -->|probing| S4[检测进度 feedback / 失败保留原表单与有效绑定]
    S2 -->|ready| S5{引导进度}
    S5 -->|not_started / in_progress| S6[AskUser 外壳对话引导: 猫咪在头像位, 一次一题]
    S5 -->|paused| S7[正常聊天 + 帮助菜单可恢复原题]
    S5 -->|completed| S8[居中探索四卡仅预填草稿 -> 正常聊天]
```

### 6.2 每步状态转换与完成条件

每一步结果采用明确枚举，**展示、追问、预览、保存失败、仅收藏、仅发消息均不能推进步骤或算作已完成**：

| 状态枚举 | 含义 | 是否计为「本步已处理」 | 是否写入业务配置 |
| --- | --- | --- | --- |
| `pending` | 尚未处理 | 否 | 否 |
| `saved` | 用户确认提交且服务端/本地已确认成功 | **是** | 是 |
| `kept_current` | 用户明确选择「保持现状 / 明确不启用」 | **是** | 否（或按明确关闭写入） |
| `skipped` | 用户明确点击「跳过」，保留原值 | **是** | 否 |
| `unavailable` | **服务端确认**当前部署/权限不可用 | **是**（不弹报错） | 否 |
| `failed` | 保存/绑定失败（需展示原因并留原表单） | 否 | 否 |
| `unverified` | 超时/结果未知或未完成响应验证 | 否（提示核实） | 未确认 |
| `dismissed` | 用户关闭卡片/暂停引导 | 否（保留待办，恢复原题） | 否 |

只有当五项均处于 `{"saved", "kept_current", "skipped", "unavailable"}` 之一且无 `unverified`/`failed` 挂起操作时，才允许进入「已完成 + 四张探索卡」。

### 6.3 旧进度兼容、刷新恢复与切号清理

现行 [`backend/src/otakuneko_services/settings.py`](../../backend/src/otakuneko_services/settings.py) 中：
- `SETTING_VERSIONS["onboarding"] = "1"`；
- `_ONBOARDING_ALLOWED_KEYS = {"dismissed", "completed_at", "skipped_steps", "chat_disclosure_ack_version"}`；
- `_ONBOARDING_ALLOWED_STEPS = {"bangumi", "library", "plan", "model"}`。

**兼容升级提案（待 P0 评审确认，实施在 P4 / 对应迁移 PR）**：
1. 保持旧版 `v1` 键只读兼容；新增 `schema_version: 2` 与 `steps: { appearance, bangumi, tmdb, web_search, memory }` 结构（每项 `{ status, updated_at, source }`，**禁止存放凭据、草稿或表单内容**）。
2. 若账号仅存在旧版 `v1` 且 `completed_at != null` 或 `dismissed == true`，视为「已完成/已暂停旧引导」，**不强行重开新引导干扰老用户**（可从帮助菜单手动重入）。
3. 刷新恢复：仅从服务端读取 `saved` 配置与引导进度；**内存态草稿、敏感输入、过期 `SettingsEditGrant` 一律不恢复**。
4. 切号/退出：递增 `useAuthStore.identityEpoch`，同步清空引导 Store、设置请求缓存（`resetSettingsRequestCache`）、云端 `useApiStore` 对应分桶、`ChatSettingsCard` 草稿与预览覆层，回收活跃授权。

---

## 7. 配置入口、凭据隔离与 PR #61 复用边界（#60、#62、#58）

1. **单一编辑入口**：Bangumi 账户授权、个人 TMDB 凭据统一收口至「数据与服务 → 数据源」对应详情页；MCP 管理页（`otakuneko-bangumi` / `otakuneko-tmdb`）仅保留「前往数据源配置」直达链接与返回定位；对话和引导挂载同一详情表单组件。
2. **个人权限 vs 公共资源权限**：
   - 沿用 [PR #61 验证报告](../reports/Cloud-Performance-Integrations-UI-Progress.md) 已确认契约：
     - Cloud `server_multi_user` 下 TMDB 仅每账号个人 BYOK（部署级 `OTAKUNEKO_TMDB_READ_ACCESS_TOKEN` 不生效）；
     - 网页检索凭据按 `owner` 自服务隔离，无权限不下发管理能力；
     - Bangumi 账户采用 per-user 自服务密文存储与幂等账本（R02A/B/C）；
     - `McpDependencySection` 仅信任新鲜能力快照，绝不出死链或旧提示。
   - **证据边界标注**：PR #61 报告中 B02-01/02/03、B03-02/03 已通过 SQLite + 真实 PG16 合成测试与离线 Chromium E2E；但**真实 Bangumi OAuth/上游、真实 TMDB 上游、真实外部 Web/收费模型、现场超时根因（#51）均尚未验证**，P3 联调不得将模拟通过表述为真实上游通过。
   - #51（Bangumi 连接超时）、#52（网页检索权限）、#56（TMDB 部署级 Token 文档/行为）继续按独立缺陷/报告跟踪，不混入无关重构。
3. **凭据零泄漏红线**：API Key、TMDB/Bangumi Token、密码、恢复码、邀请码**仅允许**进入专用受控表单与对应服务端密文接口，**严禁**进入聊天消息、工具参数/结果、模型上下文、知识库检索、草稿存储、历史卡片、Telemetry 或日志；配置数据源**不自动**授权 AI 调用对应 MCP 工具。

---

## 8. 帮助共享与真实状态（#60、#58）

1. **共享说明源**：设置页问号提示、`setup_help` 知识库条目与 AI 调整说明卡片统一读取一份按 `(topic_id, version, deployment_mode)` 索引的结构化说明数据，字段包含：`title`、`purpose`、`required`、`where_to_get`、`how_to_fill`、`success_criteria`、`cost_and_quota`、`failure_guidance`、`how_to_revoke`。**只包含面向用户内容**，不接入运维手册、日志或内部配置。
2. **真实状态原则**：模型可用性、体验额度、权限、连接检查时间与生效状态一律读取真实后端接口投影，禁止硬编码或模拟状态进入正式代码。
3. **模型接入与体验邀请码规则（衔接 `RFC-05-A` §2.2）**：
   - 个人模型：保存后自动发起一次最小探测；失败留在原表单并定位原因；修改配置后旧探测响应作废（世代/请求标识比对）；**普通响应成功不代表已验证工具调用能力**。
   - 体验邀请码：一次提交串行完成「① 校验并绑定 → ② 资格预检 → ③ 服务端解析绑定模型并经正常计量链路探测一次真实响应」。① 失败不发模型请求；② 成功但 ③ 失败**保留有效绑定**，「重测连接」仅重跑 ③，**绝不重复兑换**。
   - **费用口径（U3 已定案）**：提交前明确说明个人模型或体验额度消耗；体验邀请码绑定后的首次最小响应探测**走现有正常最小计量**（`max_tokens` 极小），不绕开账本，也不向用户承诺「完全免费」。

---

## 9. 需修订的契约 / ADR 与 P1–P5 执行切分

### 9.1 拟修订的契约与 ADR 清单（P0 不直接改写已接受契约）

| 文档 / 契约 | 变更内容 | 触发阶段 | 审批要求 |
| --- | --- | --- | --- |
| [ADR-0051（本文配套草案）](../adr/ADR-0051-settings-tool-delegation-and-confirmation.md) | 确定 `open_settings` / `edit_settings`、`SettingsEditGrant`、`full_access` 不可跳过双重确认 | **P2 前定案** | Owner 确认 |
| `RFC-05-A`（`docs/58-conversational-onboarding-rfc` 分支） | 修订 6 个分散 `open_*` 工具为 `open_settings` + 临时 `edit_settings`；对齐 P0 三态与进度枚举 | **P2/P4 前** | Owner 确认（分支归属由 Owner 决定是否合入或另建修订） |
| `CONTRACTS.md` + `ADR-0049` 后继修订 | #59 第 09/10/11/12 项拟议的 `spec_version: 3` 导航节点、日程可信来源与新图表形状 | **P1-B 第二步前** | Owner 确认 |
| `CONTRACTS.md` / `settings.py`（`onboarding` v2） | 五步结果枚举与版本兼容迁移（SQLite + PG） | **P4 前**（若 `primaryColor` 入库则在 P2 前） | Owner 确认 |
| `ADR-0008` / 账号生命周期契约补充 | #59 第 03 项云端协议版本校验与同意凭证、第 13 项清除/注销范围与单次确认凭证 | **P1-C / P5-13 前** | Owner 确认 |
| 体验模型探测计量契约 | 明确邀请码首次绑定后的最小真实响应探测是否扣减体验额度或单次豁免 | **P3/P4 前** | Owner 确认 |

### 9.2 P1 三线并行接口约定（P0 合并后方可分叉）

| 线 | 分支建议 | 负责范围 | 改动主目录 | 共享接口约定 |
| --- | --- | --- | --- | --- |
| **P1-A** | `feat/60-settings-shell-primitives` | `#60` 设置框架、5 分组导航、可独立挂载控件原语 | `frontend/src/features/Settings/` | 导出本文件 §1.2 `target_id` 注册表常量与 `SettingsControlProps` 接口；先合入可让 P1-B 直接引用 |
| **P1-B** | `feat/59-chat-card-nav-shell` | `#59` 第 09/12 项基础 + 非阻塞 `ChatSettingsCard` 外壳（复用 `InteractionPanel`） | `frontend/src/components/chat/`、`frontend/src/components/rich/` | 消费 `target_id` 白名单；保证卡片打开时不设 `sendPaused`、历史只读回放 |
| **P1-C** | `feat/59-auth-guest-legal` | `#59` 第 01–03 项访客布局、注册即登录、云端协议勾选与版本校验 | `frontend/src/components/Modal/`、`frontend/src/stores/useAuthStore.ts`、后端认证路由 | 涉及认证与会话，**高风险独立 PR**；协议版本校验缺失或过时须拒绝 |

### 9.3 可回退方案

- **停用 AI 草稿编辑**：独立特性开关可立即停止注册/开放 `edit_settings` 并批量撤销活跃 `SettingsEditGrant`，保留 `open_settings` 与全量手动设置页。
- **停用对话内引导**：主动引导异常时关闭入口，保留原设置页、已保存配置、已绑定体验资格和业务数据，**绝不自动重放兑换、探测或写入**。
- **回退协议版本**：`spec_version: 3` 异常时停止协商新版本，保留 v1/v2 解析器与安全纯文本摘要，不把新块交给旧解析器。

---

## 10. 决策记录（U1–U7 已由 Owner 于 2026-12-25 确认）

| 编号 | 议题 | 已确认结论（2026-12-25） | 实施影响与备注 | 对应阶段 |
| --- | --- | --- | --- | --- |
| **U1** | `primaryColor`（品牌色）与 `appearance` 持久化 | **选 B**：复用现有 `settings` 表新增 `primary_color` 键，认证后同步服务端与本地（无新建表迁移）；`LobeProvider` 加纯内存 `previewOverride` 实现零副作用预览 | 解决云端切号串色，满足刷新仅留最终确认值 | **P2** |
| **U2** | `SettingsEditGrant` 的存储介质与 TTL | **选 B**：服务端 DB 表持久化（SQLite + PG）+ 15 分钟短 TTL；仅存元数据（ID/版本/字段白名单/TTL/撤权态），**草稿明文与凭据不入库** | 支持重启与多 Worker 撤权，满足仓库硬约束 | **P2** |
| **U3** | 体验邀请码绑定后的首次「真实响应探测」计费 | **选 A**：走现有正常最小计量（`max_tokens` 极小），提交前明示会消耗极少体验额度 | 不绕开账本，零额外豁免防刷复杂度；不承诺「完全免费」 | **P3 / P4** |
| **U4** | `docs/58-conversational-onboarding-rfc` 分支 `RFC-05-A` 处置 | 本 PR 合并后，按本文 §3 修订 `RFC-05-A` 工具章节并合入 `main` | 保持 `main` 上设计权威唯一来源（本 PR 不改动该分支） | **P4 前** |
| **U5** | #59 第 03 项云端协议版本、运营者、联系邮箱与对话清理期限 | 由服务端公开配置接口下发协议版本/运营者/联系邮箱/清理期（未开启明确显示「未启用」），配最小同意记录表 `(user_id, terms_version, privacy_version, accepted_at, scene)`；本地版默认关闭勾选 | 公网发布前填写真实署名与联系邮箱；不阻塞 P1-C 离线开发 | **P1-C / 公网发布前** |
| **U6** | #59 第 13 项清除个人数据范围 | 保留账号与语言/外观偏好；清除业务数据与服务端第三方凭据/绑定（避免删后同步回填），二次确认弹窗逐项明示 | 备份到期与注销后无会话查询渠道随 P5-13 专项 PR 细化并单独审批 | **P5-13** |
| **U7** | 云端 `useApiStore` 个人模型参数存储 | **选 A**：沿用 `useApiStore` 按 `user_id` 隔离的 `sessionStorage`，仅在 UI 层拆出内存草稿 | 遵循 BYOK 凭据前端持有（`ADR-0011`），最小改动 | **P3** |

---

## 11. P0 评审检查单（通过条件自检）

- [x] 共享设计文档覆盖 #67 §二全部 8 项决策，核对 `origin/main` 实际组件与 PR #61 报告
- [x] 提供 5 分组设置目录与覆盖清单初版（标明路由、组件、存储语义、权限、AI 可编辑字段、预览、阶段）
- [x] 提供工具契约、三模式权限矩阵、`SettingsEditGrant` 生命周期与状态转换图
- [x] 明确需修订的 Contract / ADR 清单、P1 三线并行边界、回退方案与 U1–U7 决策记录
- [x] 配套 [ADR-0051 草案](../adr/ADR-0051-settings-tool-delegation-and-confirmation.md) 标为 `Proposed`（Owner 已确认设计方向；待 P2 实施与自动化测试证据补齐后转 `Accepted`）
- [x] Owner 已于 2026-12-25 确认 U1–U7 决议并批准推进 P0 合并（合并前仍须核对远端 CI 与基线状态）
