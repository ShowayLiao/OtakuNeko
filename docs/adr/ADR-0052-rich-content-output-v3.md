# ADR-0052：富内容输出协议 v3（Rich Content Output v3）

- **Status:** Accepted（2026-12-29；Owner 已于 2026-12-28 确认 OQ-1–OQ-8 与 Phase A PR #97，并于 2026-12-29 确认 Phase C PR #105 合并）
- **Date:** 2026-12-28
- **Related Issues:** `#59`（第 09/10/11/12 项）、`#67`、`#58`
- **Design RFC:** [`docs/design/RFC-rich-content-v3.md`](../design/RFC-rich-content-v3.md)
- **Extends / Related ADRs:** [`ADR-0049`](ADR-0049-rich-content-output-v2.md)（扩展，不删除或不修改 v2）、[`ADR-0048`](ADR-0048-genui-interactive-output-v1.md)（保留 v1 只读）、[`ADR-0031`](ADR-0031-structured-message-references.md)、[`ADR-0033`](ADR-0033-unified-context-contribution.md)、[`ADR-0038`](ADR-0038-context-management-contract-v1.md)、[`ADR-0039`](ADR-0039-context-append-and-projection.md)、[`ADR-0047`](ADR-0047-context-timeline-revisions-and-projection-trust.md)、[`ADR-0051`](ADR-0051-settings-tool-delegation-and-confirmation.md)
- **Risk:** 高风险（公共协议/Contract、信任边界、服务端操作回执绑定、隐私删除清理与版本回退策略）。本 ADR 已按 Owner 确认晋升为 `Accepted`，对应实施已分阶段合入 `main`：Phase B（PR #95，`cc745936e0c97a91c1ab682c7c8d1468531809bb`）、Phase A（PR #97，`72f7cde252fa09934198cf5dd18b1f5798643ecc`）、Phase C（PR #105，`62c899566f9158848a47bc15a65b7ca4dc6e217c`）。

> [!NOTE]
> 经核查 `docs/adr/` 现有最高编号为 `ADR-0051-settings-tool-delegation-and-confirmation.md`，本提案顺延采用 **`ADR-0052`**。

## Context

`ADR-0048`（GenUI v1）与 `ADR-0049`（Rich Content v2，2026-12-14 冻结 v2.0）已经建立了「Run 能力协商 → 单行紧凑 JSON 协议块 → 双端同源校验 → 聊天内联渲染 → 确定性历史摘要」的完整骨架，且 v2.0 冻结约定规定：任何改变语义或面向新信任边界的扩展须升级主版本 `specVersion: 3`，并保持历史解析器长期并存。

与此同时，围绕 `#59`（对话内体验升级）、`#67`（统一设置目录）与 `#58`（新手引导）的以下独立基础组件已在前端就绪，但**尚未接入线协议**：

1. **受限导航**（[`restrictedTargets.ts`](../../frontend/src/lib/navigation/restrictedTargets.ts)、[`RestrictedNavButton.tsx`](../../frontend/src/components/chat/RestrictedNavButton.tsx)）：仅接受白名单 `target` 与严格校验的可选参数；
2. **只读日程时间条**（[`ScheduleTimelineStrip.tsx`](../../frontend/src/components/rich/components/ScheduleTimelineStrip.tsx)）：强制要求 `serverVerified === true` 才展示「已添加」，否则 fail-closed 降级为「计划预览」；
3. **扩展分析可视化组件**（[`frontend/src/components/rich/analytics/`](../../frontend/src/components/rich/analytics/index.ts)）：涵盖 G–I、J、K–N 的零依赖图形组件、`AnalyticsFrame` 无障碍表格与缺测不补零语义。

直接原地修改已冻结的 v2 会改变旧消息含义并破坏旧 v2 客户端安全降级；仅靠纯文本 Markdown 则无法表达结构化导航守卫、可信来源徽章、可访问图形与确定性快照清理。

## Decision (Accepted)

### D1. 并行引入 `specVersion: 3` 与独立前缀 `:::otaku-ui-v3 `

- **不修改** v1 与 v2.0 线格式、前缀、校验语义与历史语料。
- 新增独立前缀 `:::otaku-ui-v3 ` 与顶层载荷 `{"specVersion":3,"root":<Node>}`。
- 复用既有能力协商与持久化骨架（待 OQ-1 确认命名细节）：能力端点 `genui.spec_versions` 返回 `[1, 2, 3]`，Run 请求逐次显式声明 `"genui": {"spec_version": 3}`，Transcript 复用 `interactive_ui_version = 3`（无破坏性迁移）。
- 能力协商失败时**禁止静默降级为 v2 并自动重发 Run**。
- 按每条消息持久化的 `interactive_ui_version` 选择解析器，禁止猜测版本，禁止把 v3 块交给 v1/v2 解析器。

### D2. 新增 `Navigate` 节点：严格白名单 + 客户端拥有路由

- 仅允许 6 个 `target`（`settings`、`collection`、`timeline`、`searchWorks`、`addWork`、`addSchedule`）及各自校验后的可选 `params`；顶层严格限定 `["type", "target", "params"]`，拒绝任意 URL、额外字段、原型污染键、自定义文案/图标、用户 ID 与工具参数。
- 渲染为原生 `<button>`，仅在消息完整提交结算（`committed === true && streaming === false && !readOnly`）且用户主动点击后发出意图；点击本身不写入数据、不发消息、不建 Run。
- 与 `#58`/`#67` 共享受限目标解析；破坏性、凭据与未实现入口显式排除。

### D3. 新增 `ScheduleTimeline` 节点：fail-closed 服务端回执绑定

- 单日/多日只读日程时间条（禁用拖拽、编辑、删除），可选安全 `/Timetable?date=YYYY-MM-DD` 链接（真实公历校验）。
- 来源枚举为 `plan_preview` / `queried` / `committed`：
  - **`committed` 与条目级 `status: "confirmed"` 绝不得由模型自证**；仅当服务端基于同身份、同会话、同 Run 的已提交操作回执核验通过后，才由受信投影层注入 `serverVerified = true`。
  - `serverVerified` 与自定义链接文案**禁止**出现在模型线协议 JSON 中（出现即以 `field_unknown` 拒绝）。
  - 缺乏回执证据时一律 fail-closed 降级为 `plan_preview`（条目级 `confirmed` 降级为 `unconfirmed`）。
  - 历史回放仅展示当时获准的快照，不重跑查询工具，不自动重试未知结果。

### D4. 新增扩展分析节点（G–I、J、K–N）与诚实数据语义

- 新增 `AreaChart`、`RadarChart`、`CalendarHeatmap`、`WatchProgressBar`、`RatingDistribution`、`ScatterChart`、`TagCloud`、`PeriodicReport` 八个白名单节点，直接映射至已建成的 `frontend/src/components/rich/analytics/*` 组件。
- 强制诚实缺测规则：拒绝 `NaN`/`Infinity`；折线/面积/雷达缺测使用 `null` 保留断口不补零；日历热力图区分 `0` 与 `null`（未知）；进度条总量未知时不伪造百分比；标签云权重必须严格为正。
- 所有新增节点受单行字节、深度、节点数与逐项数组/字符串预算约束（具体阈值见 RFC §6.1）；通过 `AnalyticsFrame` 提供无障碍 `fallbackTable` 与焦点安全的放大弹窗。
- 禁止任意 HTML/SVG/CSS/脚本或回调（如 `onSelectTag` 不进入协议）。

### D5. 单一规范源、双端差分校验与流式/历史安全

- 获批后建立 `docs/contracts/rich-content-v3.schema.json` 作为节点/枚举/预算/正则唯一来源，通过生成器 `--check` 与双端差分语料 `rich-content-v3.corpus.json` 保证前后端一致。
- 复用 v2 的 CommonMark 围栏状态机与「首个完整闭合根对象 + 丢弃尾部」规则，流式半块不可交互，坏块仅降级为安全文字提示。
- 历史清除与撤权：被用户清除或撤权的数据**不得**经由缓存的 v3 富内容快照或 `history_content` 摘要残留（具体就地净化或投影撤权方案见 RFC §9 OQ-7）。

### D6. 独立开关与零破坏回退

- 保留总开关 `OTAKUNEKO_GENUI_ENABLED` 与可选独立 v3 开关（如 `OTAKUNEKO_GENUI_V3_ENABLED`，见 OQ-2）。
- 仅关闭 v3 时：停止协商 `3`，v1/v2 新旧链路完整保留；历史 v3 消息保留版本标记并禁用导航/交互，降级为可读安全摘要，绝不把 v3 交给 v2 解析器。

## Alternatives Considered

1. **原地修改 v2（在 `rich-content-v2` 中直接扩展 `Button.sources`、`Timeline` 与 `Chart`）**
   - 拒绝原因：违反 v2.0 冻结约定；把只读导航塞入 `Button` 会篡改既有 `addSelectionToComposer` 与 `ui_selection` 语义；在无版本隔离下扩展通用 `Timeline` 会使旧客户端误把未核实建议渲染为已提交日程。
2. **仅使用纯 Markdown 文本与普通链接**
   - 拒绝原因：无法实施严格的 `Navigate` 参数白名单与点击前禁用门禁，无法绑定服务端 `committed` 回执徽章，无法提供缺测断口、无障碍表格与确定性快照净化。
3. **根据模型输出文本或约定标签推断 `committed`**
   - 拒绝原因：严重违反服务端权威与信任边界原则，模型幻觉或提示注入可伪造「已添加」结果误导用户。
4. **允许模型直接输出 HTML/SVG/JS 或任意外部 URL**
   - 拒绝原因：引入 XSS、钓鱼跳转、Tracking/SSRF 与不可控布局风险，直接违反仓库安全硬约束。
5. **并行引入 `specVersion: 3` 能力协商（本提案）**
   - 采纳原因：最大化复用既有能力协商、解析状态机、前端已建组件与历史隔离机制，变更面收敛且支持一键回退。

## Consequences

- **正向影响**：
  - 与已冻结的 v1/v2 完全隔离，零历史破坏；
  - 将已建成的 `#59` 导航、日程时间条与分析组件纳入可审计、双端一致的正式协议；
  - `committed` / `serverVerified` 与模型输出彻底解耦，避免幻觉伪造操作成功；
  - 支持仅关闭 v3 的细粒度回退。
- **负面与成本**：
  - 维护三代解析器并存（v1 只读、v2 冻结、v3 新增）会增加一定双端测试与 schema 生成成本；
  - 后端需新增 `ScheduleTimeline` 与服务端回执核验绑定逻辑（可能涉及轻量回执元数据持久化，视 OQ-7 定案）；
  - 弱模型生成长分析 JSON（尤其 `CalendarHeatmap`/`PeriodicReport`）的遵循率与 token 成本存在风险，需在 Phase C 单独实测并披露；
  - `PeriodicReport` 作为容器节点需严格限制嵌套类型与预算，防止递归膨胀或夹带交互控件。

## Security & Trust-Boundary Impact

- **信任边界**：模型输出与客户端回传载荷一律视为不可信输入；服务端独占 `ExecutionContext`、权限校验与 `committed`/`queried` 操作回执权威。
- **零自动副作用**：`Navigate` 点击前不产生任何状态写入或网络写请求；`ScheduleTimeline` 严格只读。
- **数据隐私**：用户清除数据或撤权后，历史富内容快照与摘要必须同步净化/屏蔽；SSE、日志与 Trace 不记录敏感 provider payload 或原始 reasoning。
- **防降级/防绕过**：协议协商失败不自动重试降级；未知字段（含模型伪造的 `serverVerified`）一律 fail-closed 拒绝。

## Rollback & Supersedes Relation

- **Supersedes / Extends**：本 ADR **扩展** [`ADR-0049`](ADR-0049-rich-content-output-v2.md)（v2 保持 `Accepted` 且冻结不变），**不取代、不删除** v2 或 [`ADR-0048`](ADR-0048-genui-interactive-output-v1.md)（v1 保持只读）。
- **Rollback**：关闭 v3 开关即停止新 Run 协商 `3`；关闭总开关即停止全部 GenUI 协商与注入。已提交的历史消息保留 `interactive_ui_version` 标记并按当前能力只读降级，无需破坏性数据库回滚。

## Acceptance Criteria (before marking Accepted)

1. [x] Owner 审阅并拍板 [`RFC-rich-content-v3.md` §9](../design/RFC-rich-content-v3.md) 全部开放问题（OQ-1 至 OQ-8；2026-12-28 随 PR #90 `ebe9585dfc9a50ab03a729334db379290ff22c96` 落地）。
2. [x] 同步修订 `CONTRACTS.md`、`docs/contracts/rich-content-v3.{md,schema.json,corpus.json}` 与兼容矩阵，生成器 `--check` 通过（Phase A PR #97 `72f7cde252fa09934198cf5dd18b1f5798643ecc`；Phase C 默认开关同步 PR #105 `62c899566f9158848a47bc15a65b7ca4dc6e217c`）。
3. [x] Phase A/B/C 自动化测试证明（均为离线合成数据与 fake backend CI 实证；真实收费模型/真实外部 Provider 调用仍为 `NOT RUN`）：
   - 伪造 `committed` / `serverVerified` / `status: "confirmed"`、非法日期、额外键、原型污染键、任意 URL、超限载荷、流式半块均 fail-closed（PR #95 `cc745936e0c97a91c1ab682c7c8d1468531809bb`、PR #97 `72f7cde252fa09934198cf5dd18b1f5798643ecc`、PR #105 `62c899566f9158848a47bc15a65b7ca4dc6e217c`）；
   - v1/v2 全部既有测试与语料无回归（`Batch11-B` PG16、`CCO-R1.2`、`C5`、`rich.fake.spec.ts` 固定 `[1, 2]`、`agent.fake.spec.ts` 全绿）；
   - 离线 E2E 证明导航点击、返回、刷新与历史回放写请求数为 0（PR #105 `frontend/e2e/rich-v3.fake.spec.ts`，仅排除正常会话已读回执 `POST /api/v2/agent/sessions/<id>/read`）；
   - 已清除/撤权源数据不经由历史快照或摘要恢复（PR #86 `5a28850100060541f3ad710ac2f2570d5f27fa87` / PR #97 `72f7cde252fa09934198cf5dd18b1f5798643ecc` 离线单测与集成测试）。
4. [x] 独立复核记录绑定完整 40 位 `base_sha`/`head_sha` 并获 Owner 最终确认（PR #97 `head_sha = 1d0ecba25bb53077e7fbb83fb2e295283d32d1f3` → merged `72f7cde252fa09934198cf5dd18b1f5798643ecc`；PR #105 `base_sha = 72f7cde252fa09934198cf5dd18b1f5798643ecc`、`head_sha = bcfa255d8329da54221f5bff63af8d1c77e64577` → merged `62c899566f9158848a47bc15a65b7ca4dc6e217c`，`CI required summary` 全绿）。
