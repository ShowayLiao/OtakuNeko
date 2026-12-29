# RFC · 富内容输出协议 v3（Rich Content Output v3）提案

| 项目 | 内容 |
| --- | --- |
| 状态 | **Accepted / Implemented（2026-12-29；Phase A #97 / Phase B #95 / Phase C #105 已全部合入 `main`，配套 ADR-0052 已晋升为 Accepted）** |
| 日期 | 2026-12-28 |
| 基线 | `origin/main` `9e22bc53565a70b47719ad178073196e01b51219` |
| 关联议题 | `#59`（对话内导航、日程、可视化与历史回放，第 09/10/11/12 项）· `#67`（共享设置与交互设计）· `#58`（新手引导共享目标解析） |
| 配套 ADR | [ADR-0052：富内容输出协议 v3（Accepted）](../adr/ADR-0052-rich-content-output-v3.md) |
| 上游契约（只读，未修改） | [genui-interactive-output-v1.md](../contracts/genui-interactive-output-v1.md) · [rich-content-v2.md](../contracts/rich-content-v2.md) · [rich-content-compatibility-matrix.md](../contracts/rich-content-compatibility-matrix.md) · [ADR-0049](../adr/ADR-0049-rich-content-output-v2.md) |
| 相关前端基础实现 | [`restrictedTargets.ts`](../../frontend/src/lib/navigation/restrictedTargets.ts) · [`RestrictedNavButton.tsx`](../../frontend/src/components/chat/RestrictedNavButton.tsx) · [`ScheduleTimelineStrip.tsx`](../../frontend/src/components/rich/components/ScheduleTimelineStrip.tsx) · [`analytics/index.ts`](../../frontend/src/components/rich/analytics/index.ts) · [`analytics/types.ts`](../../frontend/src/components/rich/analytics/types.ts) |
| 前置设计稿 | [RFC-59-conversation-ui.md](RFC-59-conversation-ui.md) · [RFC-67-settings-conversation-onboarding.md](RFC-67-settings-conversation-onboarding.md) |
| 风险分级 | **高风险**（公共协议/Contract/ADR、信任边界、服务端状态凭据绑定与历史数据清除语义；本稿仅为设计提案，不修改 `CONTRACTS.md` 或任何源码，合并与实施均须 Owner 明确确认） |

> [!NOTE]
> 本文档状态已更新为 **`Accepted / Implemented`**（2026-12-29）。OQ-1–OQ-8 已由 Owner 拍板（见 §9），Phase B（PR #95 `cc745936e0c97a91c1ab682c7c8d1468531809bb`）、Phase A（PR #97 `72f7cde252fa09934198cf5dd18b1f5798643ecc`）与 Phase C（PR #105 `62c899566f9158848a47bc15a65b7ca4dc6e217c`）已全部合入 `main` 并通过离线 CI/Playwright/PG16 验收；真实收费模型与外部 Provider 调用仍记 `NOT RUN`。

---

## 1. 目标、非目标与版本关系

### 1.1 目标

在完整冻结并保留 v1（`genui-interactive-output-v1`）与 v2（`rich-content-v2`）语义的前提下，提出独立协商的主版本 **v3**（线前缀 `:::otaku-ui-v3 `，`specVersion: 3`），把已完成独立 UI 验证的三类能力正式纳入受约束、双端同源校验的协议契约：

1. **受限导航意图节点 `Navigate`**（`#59` 第 09 项）：允许助手表达白名单页面/弹窗跳转意图，由客户端拥有文案、图标与路由映射，点击前不发生任何写入或 Run 提交。
2. **只读日程时间条节点 `ScheduleTimeline`**（`#59` 第 10 项）：支持单日/多日只读日程与安全 `/Timetable?date=YYYY-MM-DD` 跳转，强制 **fail-closed** 来源标注（`plan_preview` / `queried` / `committed`），模型不得自称 `committed`。
3. **扩展分析可视化节点（G–I、J、K–N）**（`#59` 第 11 项）：对齐 `frontend/src/components/rich/analytics/` 已建成的零依赖可视化组件，规范 `AreaChart`、`RadarChart`、`CalendarHeatmap`、`WatchProgressBar`、`RatingDistribution`、`ScatterChart`、`TagCloud`、`PeriodicReport` 的线格式、缺测不补零语义、数组/字符串预算与无障碍回退表格。

### 1.2 非目标

- **不修改** v1（只读）或已冻结的 v2.0（[`rich-content-v2.md`](../contracts/rich-content-v2.md)）线格式、前缀、校验语义或历史语料。
- **不新增**任意 URL 外链、HTML/SVG/CSS/脚本渲染、事件回调或动态组件扩展。
- **不赋予**对话内卡片任何直接写入、保存设置、审批工具、触发查询或发起新 Run 的权限。
- **不改变** `ui_selection` 引用机制或将富内容实体加入正式引用类型。
- **不承诺**模型遵循率达标或未验证的真实 Provider 表现；遵循率需在 Phase C 独立评测并如实披露。
- **本 PR 不修改** `CONTRACTS.md`、`docs/contracts/**` 或前后端源码。

### 1.3 与 v1 / v2 的精确关系

| 维度 | v1（只读保留） | v2（Accepted 2.0 冻结） | v3（本稿 Proposed） |
| --- | --- | --- | --- |
| 契约 / ADR | [genui-interactive-output-v1.md](../contracts/genui-interactive-output-v1.md) / ADR-0048 | [rich-content-v2.md](../contracts/rich-content-v2.md) / ADR-0049 | `rich-content-v3.md`（待建）/ [ADR-0052](../adr/ADR-0052-rich-content-output-v3.md) |
| 线前缀 | `:::otaku-ui-v1 ` | `:::otaku-ui-v2 ` | `:::otaku-ui-v3 ` |
| JSON 顶层 | `{"specVersion":1,"root":<Node>}` | `{"specVersion":2,"root":<Node>}` | `{"specVersion":3,"root":<Node>}` |
| Run 协商键 | `genui: {"spec_version": 1}` | `genui: {"spec_version": 2}` | `genui: {"spec_version": 3}`（能力概念 `interactive_ui: 3`，见 §2.1） |
| Transcript 持久化列 | `interactive_ui_version = 1` | `interactive_ui_version = 2` | `interactive_ui_version = 3`（复用既有整数字段，无新 DB 迁移） |
| 节点集合 | 9 种交互原语 | 22 种（布局/内容/媒体/交互） | 继承 v2 全部 22 种 + 新增 `Navigate`、`ScheduleTimeline`、`AreaChart`、`RadarChart`、`CalendarHeatmap`、`WatchProgressBar`、`RatingDistribution`、`ScatterChart`、`TagCloud`、`PeriodicReport` |
| 交互动作 | `addSelectionToComposer` | 复用 v1 | 复用 v1；新增只读导航意图 `Navigate`（不进入 `Button.sources` 或 `ui_selection`） |
| 历史兼容性 | 按消息版本长期只读渲染 | 按消息版本长期只读渲染 | 不得把 v3 行交给 v1/v2 解析器；回退关闭 v3 后 v1/v2 零影响 |

---

## 2. 能力协商与版本矩阵

### 2.1 协商契约（沿用现有骨架，无破坏性字段变更）

- 现有仓内契约（v1/v2）使用能力响应 `GET /api/v2/agent/models/capabilities`（及 Run 请求顶层 `genui: {"spec_version": N}`、Transcript 列 `interactive_ui_version = N`）。
  - 支持 v3 的服务端返回：`genui.spec_versions: [1, 2, 3]`。
  - **命名说明**：本提案在架构语境下称该能力级别为 `interactive_ui: 3`，建议在 wire/HTTP 层**复用既有** `genui.spec_versions` 与 `run_options.genui.spec_version = 3` 以及 Transcript `interactive_ui_version = 3`，避免引入第二套并存协商字段（若 Owner 偏好新增 `interactive_ui` 顶层键，见 §9 OQ-1）。
- 客户端选择自己支持的最高版本，**逐 Run** 在创建请求顶层显式发送：

```json
"genui": {"spec_version": 3}
```

- 服务端仅接受已公布且部署开关允许的版本：
  - 未发送 `genui`：不注入、不解析，行为与引入前一致。
  - 发送不支持/非法值（布尔、浮点、字符串、`null`、未公布版本）：HTTP 400 `invalid_request`。
  - 部署开关关闭（`OTAKUNEKO_GENUI_ENABLED=false` 或独立 v3 开关关闭，见 §7）：capability 不含 `3`（或不含 `genui`），显式请求 `3` 返回 HTTP 400 `genui_unavailable`（或独立错误码，见 §9 OQ-2）。
- **禁止静默降级或自动重发 Run**：
  - 协商或创建 Run 失败时，客户端**不得**在后台静默改写为 `spec_version: 2` 后自动重试，也不得自动重发用户消息；应保留草稿、失效该模型能力缓存并给出安全错误提示，由用户下一次主动发送时重新协商。
  - 已提交的 Run 在重放/恢复时严格读取持久化的 `run_options.genui` 与 Transcript 的 `interactive_ui_version`，禁止猜测版本。

### 2.2 客户端 / 服务端兼容矩阵

| 客户端 | 服务端 | 新 Run 协商 | 历史 v1 消息 | 历史 v2 消息 | 历史 v3 消息 | 预期行为 |
| --- | --- | --- | --- | --- | --- | --- |
| 旧客户端（无 `genui`） | v3 服务端 | 无注入 | 原样/纯文本 | 安全降级摘要 | 安全降级摘要 | 零破坏，不泄漏原始 JSON |
| v1 客户端 | v3 服务端 | 请求 `1` → 注入 v1 | v1 正常 | 通用降级摘要 | 通用降级摘要 | 保持 v1 字节级行为 |
| v2 客户端 | v3 服务端 | 请求 `2` → 注入 v2 | v1 正常 | v2 正常 | 安全降级摘要（禁止交给 v2 解析器） | 保持 v2.0 行为不变 |
| v3 客户端 | v2 服务端 | 见 `[1,2]` → 请求 `2` | v1 正常 | v2 正常 | 不会产生（服务端无 v3） | 正常使用 v2，不发 `3` |
| v3 客户端 | v3 服务端（v3 开启） | 见 `[1,2,3]` → 请求 `3` | v1 正常 | v2 正常 | v3 正常渲染（按受信回执绑定来源） | 完整 v3 体验 |
| v3 客户端 | v3 服务端（v3 开关关闭） | 见 `[1,2]` → 请求 `2` | v1 正常 | v2 正常 | 保留版本标记；禁用导航/交互，降级可读摘要或只读快照（见 §7） | 可控回退，无原始 JSON |
| 任意客户端 | v3 服务端（GenUI 总开关关闭） | 无 `genui` | 只读降级摘要 | 只读降级摘要 | 只读降级摘要 | 一键全量回退 |

> [!NOTE]
> 在现行代码 [`rich-content-v2.md`](../contracts/rich-content-v2.md) 与 [`genui-interactive-output-v1.md`](../contracts/genui-interactive-output-v1.md) 之间，能力端点 HTTP 方法存在差异记载（v1 写 `POST /api/v2/agent/models/capabilities`，v2 写 `GET`）。v3 契约冻结前须对照实际后端路由实现统一表述。

---

## 3. 新增节点 1：`Navigate`（受限导航意图）

对齐 [`frontend/src/lib/navigation/restrictedTargets.ts`](../../frontend/src/lib/navigation/restrictedTargets.ts) 与 [`frontend/src/components/chat/RestrictedNavButton.tsx`](../../frontend/src/components/chat/RestrictedNavButton.tsx)。

### 3.1 线格式与字段约束

```json
{"type":"Navigate","target":"timeline","params":{"date":"2026-12-26"}}
```

- 顶层键**严格限定**为 `["type", "target", "params"]`（对齐 `TOP_LEVEL_KEYS`）；拒绝任何未知键及原型污染键（`__proto__`、`constructor`、`prototype`）。
  - 为与 `restrictedTargets.ts` 字节级一致，提案默认**不允许**通用 `id` 字段出现在 `Navigate` 上（见 §9 OQ-3）。
- `type`：固定字符串 `"Navigate"`。
- `target`：必填，枚举严格限定以下 6 项（对齐 `RESTRICTED_NAV_TARGETS`）：

| `target` | 允许的 `params` 键 | 参数校验规则 | 客户端拥有映射（禁止模型覆盖） | 导航种类 |
| --- | --- | --- | --- | --- |
| `"settings"` | `section?` | 省略 → `/console`（「前往设置」）；提供时必须精确命中 `SETTINGS_NAV_ROUTE_MAP` 白名单（见 §3.2） | 路由 `/console...`、图标 `Settings`、固定中文文案 | `route` |
| `"collection"` | `category?` | 省略或 `"all"` → `/collections`；枚举严格限定 `"all" \| "anime" \| "tv" \| "movies" \| "books" \| "games"` | 路由 `/collections?category=...`、图标 `Bookmark`、固定文案 | `route` |
| `"timeline"` | `date?` | 省略 → `/Timetable`；提供时必须为 `1970-01-01` 至 `2100-12-31` 的真实公历日 `YYYY-MM-DD`（校验闰年，拒绝 `2026-02-29`、`2026-04-31` 等滚动日期） | 路由 `/Timetable?date=YYYY-MM-DD`、图标 `Calendar`、固定文案 | `route` |
| `"searchWorks"` | 无（`params` 须省略或 `{}`） | 任何非空 `params` 键拒绝为 `extra_field` | 唤起站内搜索作品弹窗、图标 `Search`、固定文案「搜索作品」 | `modal` |
| `"addWork"` | 无（`params` 须省略或 `{}`） | 同上 | 唤起添加作品弹窗、图标 `Plus`、固定文案「添加作品」 | `modal` |
| `"addSchedule"` | 无（`params` 须省略或 `{}`） | 同上 | 唤起添加日程弹窗、图标 `CalendarPlus`、固定文案「添加日程」 | `modal` |

### 3.2 `settings.section` 白名单与显式排除

当前 [`restrictedTargets.ts`](../../frontend/src/lib/navigation/restrictedTargets.ts) 与 [RFC-67 §1.2](RFC-67-settings-conversation-onboarding.md) 对齐，允许以下 14 个**已实现且非破坏性**的 `section` 值：

- `"models"`（兼容 RFC-59 §3 简写，映射 `/console/models`）
- `"general.appearance"`、`"general.external_links"`、`"general.genui"`
- `"ai.models"`、`"ai.styles"`、`"ai.memory"`、`"ai.memory.learning"`、`"ai.web_retrieval"`
- `"extensions.integrations"`
- `"data.sources"`、`"data.sources.bangumi_public"`、`"data.sources.bangumi_account"`、`"data.sources.tmdb"`

**显式排除（禁止作为模型导航目标）**：
- 未开放项：`extensions.skills`、`data.storage`
- 未实现路由：`account.profile`、`account.legal`
- 破坏性/高危动作：`account.clear_data`、`account.delete`
- 凭据/弹窗/含用户上下文项：`ai.models.provider`、`ai.models.add_picker`、`ai.models.trial`、`ai.styles.editor`、`ai.web_retrieval.key_dialog`、`extensions.mcp.detail`、`extensions.mcp.add`、`general.external_links.editor`

> [!NOTE]
> [RFC-59 §3](RFC-59-conversation-ui.md) 最初提议 `settings.section` 仅允许 `"models"`，而 `restrictedTargets.ts` 已按 RFC-67 §1.2 扩展为上述 14 个安全子集。v3 是否冻结全部 14 项还是首版仅放行 `"models"` 列入 §9 OQ-4。

### 3.3 安全与交互不变量

1. **零任意输入**：禁止任意 URL（含 `http:`/`https:`/`javascript:`/`data:`/`//host`）、自定义按钮文案、自定义图标、用户/账号 ID、重定向目标、工具名或工具参数。
2. **原生按钮 + 客户端路由**：渲染为原生 `<button type="button">`（非任意 `<a href>`）；目标无效、已无权限或能力关闭时仅渲染静态说明（如「（该导航目标不可用）」），不得跳转到替代地址。
3. **仅限完整提交后用户主动点击**：
   - `streaming === true`、`committed !== true`（fail-closed 默认值 `false`）或 `readOnly === true` 时按钮强制禁用（`disabled`），并标明 `data-nav-disabled-reason`（`streaming` / `uncommitted` / `read_only` / `no_handler`）。
   - 不参与 `Button.sources` 语义，不产生 `ui_selection` 引用。
4. **零自动副作用与返回恢复**：
   - 点击只向可信调用方抛出校验后的 `ResolvedRestrictedNavTarget` 与只读 `RestrictedNavReturnContext`（`sessionId`、`scrollTop`、`fromPath`，拒绝 `//` 协议相对路径）。
   - 点击**绝不**写入草稿、发送消息、保存配置、批准工具、执行查询或提交新 Run；实际写入（如在弹窗内添加作品/日程）走既有表单、身份校验与确认流程。
   - 打开设置页不等于完成 `#58` 新手引导步骤。

---

## 4. 新增节点 2：`ScheduleTimeline`（只读日程时间条）

对齐 [`frontend/src/components/rich/components/ScheduleTimelineStrip.tsx`](../../frontend/src/components/rich/components/ScheduleTimelineStrip.tsx)。

### 4.1 线格式与字段约束

```json
{
  "type": "ScheduleTimeline",
  "title": "本周末观影安排",
  "provenance": "plan_preview",
  "showTimetableLink": true,
  "days": [
    {
      "date": "2026-12-26",
      "label": "周六",
      "items": [
        {
          "timeSlot": "20:00–20:24",
          "title": "示例动画",
          "episode": "第 12 集",
          "durationMinutes": 24,
          "note": "待用户确认"
        }
      ]
    }
  ]
}
```

| 字段 | 类型 | 必填 | 约束 |
| --- | --- | --- | --- |
| `type` | `"ScheduleTimeline"` | 是 | 固定字面量 |
| `title` | `string` | 否 | ≤80 字符，禁止控制字符与 HTML |
| `provenance` | `"plan_preview" \| "queried" \| "committed"` | 是 | **见 §4.2 强制 fail-closed 规则** |
| `queriedAt` | `string` | 否 | ≤40 字符；**仅由服务端从查询回执填充或校验**，模型伪造无回执时丢弃/降级 |
| `showTimetableLink` | `boolean` | 否 | 默认 `true`；为 `false` 时隐藏 `/Timetable` 链接 |
| `days` | `ScheduleStripDay[]` | 是 | 1..14 天（预算待 §9 OQ-5 确认） |
| `days[].date` | `string` | 是 | 真实公历日 `YYYY-MM-DD`（用于安全构造 `/Timetable?date=YYYY-MM-DD`） |
| `days[].label` | `string` | 否 | ≤40 字符 |
| `days[].items` | `ScheduleStripItem[]` | 是 | 0..20 项/天，整块总条目 ≤60 |
| `items[].id` | `string` | 否 | ≤64 可见 ASCII（仅作列表稳定键，不得作为权限凭据或引用目标） |
| `items[].date` | `string` | 否 | 真实公历日 `YYYY-MM-DD` |
| `items[].timeSlot` | `string` | 否 | ≤40 字符（如 `"20:00"` / `"20:00–20:24"`） |
| `items[].title` | `string` | 是 | 非空，≤160 字符 |
| `items[].episode` | `string` | 否 | ≤40 字符 |
| `items[].durationMinutes` | `number` | 否 | 正有限数，1..1440（展示为「N分钟」/「H小时M分」） |
| `items[].status` | `"confirmed" \| "unconfirmed" \| "failed"` | 否 | **见 §4.2**：无服务端回执时 `"confirmed"` 强制降级为 `"unconfirmed"` |
| `items[].note` | `string` | 否 | ≤160 字符 |

> [!WARNING]
> **禁止模型传入 `serverVerified` 或 `timetableLinkLabel`（或任意 URL）**：
> - `serverVerified` 是服务端/受信投影层注入渲染器的布尔边界，**绝不是**模型线协议字段。若模型在 `:::otaku-ui-v3` JSON 中写入 `"serverVerified": true`，双端校验器直接以 `field_unknown` 拒绝该块（fail closed）。
> - `timetableLinkLabel` 由客户端默认固定为「查看时间条」（防止模型诱导点击文案）。

### 4.2 Fail-closed 来源绑定（信任边界硬约束）

| `provenance` | 展示标签 | 允许出现的**唯一**条件 | 缺失服务端证据时的行为 |
| --- | --- | --- | --- |
| `"plan_preview"` | 计划预览 | 模型建议、未核实内容或默认回退 | 原样展示「计划预览」 |
| `"queried"` | 查询时的安排（附查询时间） | 服务端核实存在同 `(tenant_id, owner_ref, session_id, run_id)` 已授权日程查询工具回执；`queriedAt` 由服务端时间戳生成 | 降级为 `"plan_preview"`，清空未核实 `queriedAt` |
| `"committed"` | 已添加 | 服务端核实存在同 `(tenant_id, owner_ref, session_id, run_id, operation_id)` 已提交成功回执，并逐项对齐条目结果 | 降级为 `"plan_preview"`；任何 `status: "confirmed"` 强制降级为 `"unconfirmed"` |

补充规则：
1. **部分成功与未知结果**：服务端按回执逐项标记 `confirmed`（仅成功条目）/ `unconfirmed`（结果未知）/ `failed`（明确失败）；未知状态**禁止自动重试**，明确提示用户前往时间条核实。
2. **只读呈现**：严格禁用拖拽、原地编辑、勾选完成与删除操作（`data-readonly="true"`）。
3. **安全链接**：`/Timetable` 链接仅取 `days` 中首个通过真实公历校验的 `date`（`encodeURIComponent`）；若无合法日期则回退无参 `/Timetable`。
4. **历史回放语义**：旧消息只展示提交当时的静态快照，标签保持当时获准的结论，**不重新执行查询工具、不读取最新日程覆盖旧消息**；点击「查看时间条」才进入实时 `/Timetable` 数据视图。

---

## 5. 新增节点 3：扩展分析可视化节点（G–I、J、K–N）

对齐 [`frontend/src/components/rich/analytics/index.ts`](../../frontend/src/components/rich/analytics/index.ts) 与 [`types.ts`](../../frontend/src/components/rich/analytics/types.ts)。

### 5.1 与既有组件的映射关系

| 编号 | 现有组件 | v3 协议策略 | 说明 |
| --- | --- | --- | --- |
| A | `MetricCard` | 复用 v2 `Stats`（拟可选扩展 `delta`、`source`、`dateRange`） | 指标带单位；`delta` 仅限调用方真实计算，不得臆造 |
| B / C / E | `HorizontalBarChart` / `VerticalBarChart` / `DonutChart` | 复用 v2 `Chart`（`bar` / `pie`；拟可选扩展 `orientation`、`dateRange`） | 长名优先横排，环形占比须有明确分母 |
| D | `LineTrendChart` | 复用 v2 `Chart`（`line`）或与 `AreaChart` 共享多序列模型 | **须注意** v2 `Chart.series` 为单序列 `{label, value: number}`，不支持 `null` 缺测；见 §9 OQ-6 |
| F | `ComparisonMatrix` | 复用 v2 `ComparisonTable`（拟可选扩展 `source`、`dateRange`） | 保留单位，缺项不推算 |
| **G** | `AreaChart` | **新增节点 `AreaChart`** | 多序列时间面积图，缺测 `null` 保留断口不补零 |
| **H** | `RadarChart` | **新增节点 `RadarChart`** | 共享刻度雷达图，维度 `<3` 时诚实提示 |
| **I** | `CalendarHeatmap` | **新增节点 `CalendarHeatmap`** | 日历热力图，明确区分 `0` 与 `null`（未知/无记录） |
| **J** | `WatchProgressBar` | **新增节点 `WatchProgressBar`** | 进度条，`total` 为 `null`/省略时仅展示已完成量，绝不伪造百分比 |
| **K** | `RatingDistributionChart` | **新增节点 `RatingDistribution`** | 评分分布图，显式分箱边界 `range` |
| **L** | `ScatterChart` | **新增节点 `ScatterChart`** | 成对数值散点图，强制 `xLabel`/`yLabel` |
| **M** | `TagCloud` | **新增节点 `TagCloud`** | 基于正权重缩放，协议层**不包含** `onSelectTag` 回调 |
| **N** | `PeriodicReportCard` | **新增节点 `PeriodicReport`** | 月/年报容器，强制 `period`/`dateRange`/`source`，显式 `missingRanges` |

### 5.2 共享元数据与数值规则

所有分析节点支持以下公共可选元数据（除 `PeriodicReport` 将 `title`/`dateRange`/`source` 设为必填）：

- `title?: string`（≤80 字符）
- `source?: string`（≤80 字符；建议显式说明真实数据来源，例如「个人观影记录 · 本地」）
- `dateRange?: string`（≤64 字符，例如 `"2026-01-01 至 2026-12-31"`）
- `unit?: string`（≤16 字符）
- `expandable?: boolean`（默认 `true`，`WatchProgressBar`/`TagCloud`/`MetricCard` 在 UI 层固定 `false`）

**数值与缺测铁律**：
- 仅接受合法 JSON 有限数字；拒绝 `NaN`、`Infinity`、`-Infinity`、布尔值与数字字符串。
- **缺测不补零**：`AreaChart`、`RadarChart` 缺测点必须为 `null`（渲染留断口/不闭合多边形）；`CalendarHeatmap` 中 `0` 表示「已记录且当日为 0」，`null` 表示「未知/无记录」，渲染样式与无障碍文本必须区分。
- `WatchProgressBar.total` 为 `null` 或省略时，**禁止**渲染进度条百分比。
- `TagCloud.tags[].weight` 必须为严格正有限数（`> 0`）。
- 零任意 HTML/CSS/JS；所有图形由前端内置零依赖组件 + `AnalyticsFrame` 渲染。

### 5.3 各新增节点字段与拟议上限（Proposed Budgets）

| 节点 `type` | 必填字段 | 可选字段 | 数组 / 字符预算（拟议值） |
| --- | --- | --- | --- |
| `AreaChart` | `series: [{key, label, points: [{label, value: number \| null}]}]` | `title`, `source`, `dateRange`, `unit`, `expandable` | `series` 1..6；每序列 `points` 1..60；`key` 满足 `ID_PATTERN` 且序列内唯一；`label` ≤48 |
| `RadarChart` | `dimensions: [{key, label}]`, `series: [{key, label, values: Record<string, number \| null>}]` | `max`（正有限数）, `title`, `source`, `dateRange`, `unit`, `expandable` | `dimensions` 3..12（校验允许 1..12 时组件显示不足提示，提案在 schema 层直接要求 ≥3 以避免无效载荷）；`series` 1..4；`values` 键必须为 `dimensions[].key` 子集，未知键拒绝；值 `≥0` 或 `null` |
| `CalendarHeatmap` | `days: [{date, count: number \| null}]` | `title`, `source`, `dateRange`, `unit`, `expandable` | `days` 1..366（支持闰年整年；若含跨年区间建议 ≤370，见 §6）；`date` 为真实 `YYYY-MM-DD` 且块内唯一；`count` 为 `null` 或 `≥0` 有限数 |
| `WatchProgressBar` | `label`, `completed` | `total`（`number > 0 \| null`）, `title`, `source`, `dateRange`, `unit` | `label` ≤80；`completed` `≥0` 有限数 |
| `RatingDistribution` | `bins: [{range, count, min?, max?}]` | `title`, `source`, `dateRange`, `unit`, `expandable` | `bins` 1..20；`range` ≤32；`count` `≥0` 有限数；若同时提供 `min` 与 `max`，须满足 `min <= max` |
| `ScatterChart` | `series: [{key, label, points: [{x, y, label?}]}]`, `xLabel`, `yLabel` | `xUnit`, `yUnit`, `title`, `source`, `dateRange`, `expandable` | `series` 1..6；每序列 `points` 1..100；总点数 ≤200；`xLabel`/`yLabel` ≤48；`points[].label` ≤64 |
| `TagCloud` | `tags: [{label, weight}]` | `title`, `source`, `dateRange`, `unit` | `tags` 1..40；`label` ≤40 且去空白非空；`weight > 0` 有限数 |
| `PeriodicReport` | `period: "month" \| "year"`, `title`, `dateRange`, `source` | `summary`, `metrics`, `missingRanges`, `children` | `summary` ≤600；`metrics` 0..8（复用 `MetricCardItem`: `label` ≤40、`value` number\|string≤32、`unit` ≤12、`delta` ≤32）；`missingRanges` 0..12（每项 ≤64）；`children` 0..8（仅允许内容与分析叶子/只读展示节点，**禁止**嵌套 `PeriodicReport`、`Navigate` 及交互控件 `ChoiceGroup`/`DatePicker`/`Button`） |

### 5.4 无障碍与响应式要求

- 所有图表通过 [`AnalyticsFrame`](../../frontend/src/components/rich/analytics/AnalyticsFrame.tsx) 提供 `fallbackTable`（`rich-sr-only` 语义表格含 `caption`/`thead`/`th scope`），保证屏幕阅读器可读全部原始数值。
- 图例开关使用 `aria-pressed` 按钮；放大弹窗（`ExpandDialog`）使用 `role="dialog" aria-modal="true"`、焦点陷阱、`Esc` 关闭并归还焦点。
- 指针、触控与键盘聚焦均可读数；支持深浅主题与 `prefers-reduced-motion`；窄屏（320 px）不出现横向页面溢出。

---

## 6. 安全不变量、预算、流式与历史清除

### 6.1 载荷预算（v2 vs v3 拟议值）

| 预算项 | v2（现行冻结） | v3（本稿拟议） | 说明 |
| --- | --- | --- | --- |
| 单行最大 UTF-8 字节 | 48 KiB（49,152 B） | **48 KiB**（维持不变，或评估 64 KiB，见 §9 OQ-5） | 保证年度 `CalendarHeatmap`（366 天约 12–15 KiB）可容纳 |
| 树最大深度 | 6（root=1） | 6 | 维持不变；`PeriodicReport` 计为 1 层容器 |
| 单块最大节点数 | 80 | 80 | 维持不变 |
| 容器 `children` 上限 | 12（`Row`: 8，`SplitView`: 2） | 同 v2；`PeriodicReport`: 8 | 维持不变 |
| 每回答块数 | 无固定上限 | 无固定上限 | 受模型输出预算与摘要总预算约束 |
| 历史投影单块摘要 | ≤600 字符 | ≤600 字符 | 仅输出确定性结构化摘要（节点类型、标题、来源标签、统计范围） |
| 历史投影条目总预算 | 6,000 字符 | 6,000 字符 | 超出折叠为 `[富内容：另有 N 个块因摘要预算省略]` |
| URL 白名单 | 仅 `https://` 默认 443 端口 + 7 个媒体域名 | 沿用 v2（`Navigate` 与 `ScheduleTimeline` 不接受任意 URL） | 禁止 `http:`/`data:`/`javascript:`/`file:`/userinfo/IP 字面量 |
| HTML / 控制字符 | `rich-content-v2.schema.json` 正则 | 同源复用（扩展为 `rich-content-v3.schema.json`） | 普通数学比较表达式不误判 |

> [!TIP]
> 年度 `CalendarHeatmap` 若使用紧凑对象 `{"date":"2026-01-01","count":2}`，366 天约 13.5 KiB，完全落在现有 **48 KiB** 预算内；如需同时包含完整月报多个大图，应拆分为多个块而非放大单行上限，以降低流式截断风险。

### 6.2 流式截断与解析状态机

- **逐行同源状态机**：沿用 v2 的 CommonMark 围栏规则（反引号/波浪线最多 3 空格缩进开围栏、同字符且长度不短于开围栏关闭）、缩进代码块、引用块、用户消息与工具输出不解析。
- **首个完整闭合 JSON 对象规则**：仅取行首完整闭合的根对象，丢弃行尾多余字符；未闭合、字符串截断或内部语法错误一律按块级降级，**禁止补齐/闭合/猜测/自动修补**。
- **流式半块非交互**：未到达完整闭合换行前，不渲染协议原文、不启用 `Navigate` 按钮、不展示未验证的 `committed` 徽章；只有整条 assistant 消息提交/结算后（`committed === true && streaming === false`），`Navigate` 才可响应用户主动点击。
- **单块失败隔离**：某块校验失败只降级为单行安全提示（绝不显示原始 JSON/HTML），不得吞没相邻 Markdown 正文或其他合法块。

### 6.3 历史回放与数据删除清理（隐私硬约束）

- **点时间只读快照**：历史会话按每条消息持久化的 `interactive_ui_version` 恢复渲染；v3 块不重新执行工具，不向业务库拉取最新日程覆盖旧消息。
- **已删除 / 撤权 / 过期数据不得借快照残留**：
  1. 当用户清除个人数据、注销账号、删除特定日程/作品/记忆或撤回数据源授权时，**不得**通过历史富内容快照或 `history_content` 摘要继续恢复已清除的受限内容。
  2. 拟议双层机制（具体持久化形态见 §9 OQ-7）：
     - 清除触发时，服务端同步标记或净化受影响的 Transcript 条目/富内容块（替换为不含受限实体的确定性占位，如 `{"type":"Text","text":"[相关记录已清除，快照不可用]","tone":"secondary"}` 或独立 `redacted_reason` 标记）；
     - 历史读取与上下文投影对无法核实保留资格或已标红的快照，统一降级为不含受限信息的静态提示，且 `Navigate` 禁用。
- **日志 / SSE / Trace 脱敏**：默认不输出原始 reasoning、凭据或完整敏感 provider payload；服务端校验失败仅记录安全错误码（`json_invalid`、`field_unknown`、`url_blocked` 等）与长度/计数指标。

---

## 7. 回退策略与 `CONTRACTS.md` 拟议修订范围

### 7.1 回退策略

1. **分级开关**：建议保留总开关 `OTAKUNEKO_GENUI_ENABLED`，并新增独立 v3 协商开关（如 `OTAKUNEKO_GENUI_V3_ENABLED`，见 §9 OQ-2）。
2. **仅关闭 v3**：
   - 能力响应移除 `3`，仅公布 `[1, 2]`；新 Run 退回 v2（仅在新请求时发生，不静默重写失败的 v3 请求）。
   - 已提交的 v1 / v2 消息**完全不受影响**。
   - 历史 v3 消息保留 `interactive_ui_version = 3` 标记，前端禁用 `Navigate` 交互并降级为安全可读文本摘要（或只读静态提示），**绝不**将 v3 行交给 v2 解析器，**绝不**泄漏原始 JSON。
3. **关闭总开关**：行为与现行 v1/v2 一致——能力端点不含 `genui`，拒绝显式 `genui` 请求并返回 `genui_unavailable`，历史消息全部只读降级为可读摘要。

### 7.2 拟议修订清单（获批后执行，本 PR 不修改）

- [`CONTRACTS.md`](../../CONTRACTS.md)：新增 `§1.12 富内容输出协议 v3` 条目并引用 `docs/contracts/rich-content-v3.md` 与 `ADR-0052`。
- 新增 `docs/contracts/rich-content-v3.md`、`docs/contracts/rich-content-v3.schema.json`、`docs/contracts/rich-content-v3.corpus.json`。
- 更新 [`docs/contracts/rich-content-compatibility-matrix.md`](../contracts/rich-content-compatibility-matrix.md)：将 v3 行从「未来/未实现」转为「已实现并列矩阵」。
- 复用并扩展 `backend/scripts/generate_rich_schema.py`（或新增 `generate_rich_v3_schema.py`），双端 `--check` 门禁校验生成产物一致。

---

## 8. 拟议分阶段实施计划

> 仅在 Owner 评审通过本 RFC 与 ADR-0052、确认 §9 开放问题并明确授权对应批次后启动。

| 阶段 | 范围与交付物 | 关键验证门禁 | 风险等级 |
| --- | --- | --- | --- |
| **Phase A：契约、Schema 与后端校验/回执绑定** | `rich-content-v3.schema.json` + 生成器 `--check` + 双端差分语料 `corpus.json`；更新 `CONTRACTS.md` 与兼容矩阵；`harness_core` 增加 v3 解析/校验/摘要纯函数；应用层实现 `ScheduleTimeline` 回执核验绑定（`serverVerified` 与 `queriedAt` 注入）；能力端点公布 `[1,2,3]` 与独立回退开关 | `pytest` 契约/安全/边界测试（伪造 `committed`/`serverVerified`、非法日期、额外键、超限、跨会话回执）；`ruff`/`mypy`；生成器 `--check` | **高风险**（契约/信任边界/回执） |
| **Phase B：前端 v3 解析器与既有组件接线** | 新增 v3 校验器与注册表，接入已建成的 [`RestrictedNavButton`](../../frontend/src/components/chat/RestrictedNavButton.tsx)、[`ScheduleTimelineStrip`](../../frontend/src/components/rich/components/ScheduleTimelineStrip.tsx) 与 [`analytics/*`](../../frontend/src/components/rich/analytics/index.ts)；`MessageRow` 按 `interactive_ui_version === 3` 分流（缓存键含 `entryId + sourceVersion`）；实现删除/撤权占位降级与历史回放零写请求守卫 | 双端 `corpus.json` 对齐测试；`vitest`（streaming 半块禁用、320/768/1280 px 布局、键盘/焦点/ARIA、`fallbackTable`、`MessageList.memo` 性能）；`tsc`/`next build`；离线 E2E 证明点击/返回/刷新/重放写请求数为 0 | 高风险（安全降级/隐私清除/UI 契约） |
| **Phase C：Agent 指令、离线 E2E 与可选真实模型评测** | 新增 `rich-ui-v3` `EXTENSION_PROTOCOL` 指令组件（含合法紧凑示例、严禁自称 `committed`、图表缺测不补零与预算提醒）；离线 E2E 全链路覆盖；真实模型遵循率矩阵（**须另获 Owner 授权才调用收费模型**） | 离线 E2E（v1/v2/v3 混排、开关回退、部分成功、数据清除后重放）；真实模型结果单独记录并如实标注 `PASS`/`FAIL`/`NOT RUN` | 中–高风险（指令/对外调用） |

---

## 9. 需 Owner 决策的开放问题（Open Questions）与决议记录

> **Owner 决议（2026-12-28）**：Owner 已确认全部 8 项采纳以下推荐方案，批准合入本设计草案并按 Phase A–C 分阶段实施（`ADR-0052` 保留 `Proposed` 直至 Phase A–C 端到端验收证据补齐后转为 `Accepted`）。

1. **OQ-1（协商字段命名）** — **已定案**：沿用现有 `genui.spec_versions: [1, 2, 3]` + `run_options.genui.spec_version: 3` + `interactive_ui_version = 3`（零新字段零迁移）；Phase A 对照后端实际路由统一能力探测端点文档。
2. **OQ-2（独立回退开关）** — **已定案**：保留总开关 `OTAKUNEKO_GENUI_ENABLED` 并新增独立灰度/回退开关 `OTAKUNEKO_GENUI_V3_ENABLED`；关闭后能力列表移除 `3`，显式请求 `3` 返回 `genui_unavailable`。
3. **OQ-3（`Navigate` 是否允许通用 `id`）** — **已定案**：顶层严格限定 `["type", "target", "params"]`，零例外复用现有 `restrictedTargets.ts` 解析器。
4. **OQ-4（`settings.section` 放行范围）** — **已定案**：采纳 `restrictedTargets.ts` 已实现的 14 个非破坏性 `section` 白名单（与 `#58`/`#67` 共享，严禁包含凭据直改与清除/注销入口）。
5. **OQ-5（预算与规模上限）** — **已定案**：维持 §6.1 单行 **48 KiB**、深度 **6**、节点 **80** 及 §4.1/§5.3 逐项数组上限（`ScheduleTimeline` 14 天/60 项、`CalendarHeatmap` 366 天、`ScatterChart` 200 点、`TagCloud` 40）。
6. **OQ-6（A–F 基础分析组件与 `LineTrendChart` 缺测语义）** — **已定案**：v3 中允许对继承自 v2 的 `Stats`/`Chart`/`ComparisonTable` 做可选向后兼容字段扩展（`Chart.orientation`/`dateRange`、`Stats.items[].delta`），并允许 `LineTrendChart` 接受 `value: number | null` 保留缺测断口。
7. **OQ-7（删除清理策略）** — **已定案**：清除个人数据或删除源记录时采用写入时就地净化为不含受限实体的静态占位；`queried`/`committed` 日程回执绑定元数据按最小非敏感元数据方案在 Phase A 评审具体持久化形态。
8. **OQ-8（`PeriodicReport` 嵌套权限）** — **已定案**：`PeriodicReport.children` 仅允许只读分析/展示节点，禁止嵌套 `PeriodicReport`、`Navigate` 与交互控件。
