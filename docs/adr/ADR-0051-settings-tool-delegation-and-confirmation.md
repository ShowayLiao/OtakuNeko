# ADR-0051: 对话内设置唤起、临时草稿编辑授权与强制双重确认

- **Status:** Proposed（2026-12-25 Owner 已确认设计方向与 U1–U2 方案；待 P2 实施与验收证据补齐后转 `Accepted`）
- **Date:** 2026-12-25
- **Related Issues:** `#67`, `#62`, `#60`, `#59`, `#58`
- **Design:** [`docs/design/RFC-67-settings-conversation-onboarding.md`](../design/RFC-67-settings-conversation-onboarding.md)
- **Related ADRs:** [`ADR-0008`](ADR-0008-identity-authentication-and-delegation.md), [`ADR-0021`](ADR-0021-ask-user-interaction.md), [`ADR-0022`（Run 权限模式）](ADR-0022-run-permission-modes.md), [`ADR-0048`](ADR-0048-genui-interactive-output-v1.md), [`ADR-0049`](ADR-0049-rich-content-output-v2.md), [`ADR-0050`](ADR-0050-web-retrieval-dynamic-deployment-and-credentials.md)
- **Risk:** 高风险（Agent 工具权限、信任边界、凭据隔离与多用户隔离）。本 ADR 处于 `Proposed` 状态，须经 Owner 明确确认后方可转为 `Accepted` 并进入实施。

## Context

`RFC-05-A` 第四稿（未合并提交 `8100eac2b5746bcd5d44b4063c071ebf579253bf`）曾提议按设置项分别注册 6 个空参数展示工具（如 `open_theme_picker`）。随后 `#62` 与 `#67` 提出全量设置工具化需求：在日常对话中按需唤起全部已开放设置，允许用户在主动临时授权后由 AI 多轮调整草稿与预览，最终由用户本人确认应用。

原有 per-setting 工具注册模式存在以下不足：

1. 随着设置项扩展（通用、AI 与个性化、扩展、数据与服务、账号与隐私），按设置注册工具会导致工具列表膨胀、漏登记和重复校验。
2. 现有 `ADR-0022` 的 `full_access`（完全允许）模式可跳过单次工具调用审批，若将「修改配置」直接暴露为普通写工具，即使用户开启了 `full_access` 也可能绕过确认，直接改动持久化设置、产生费用或暴露权限风险。
3. 现有 `AppearanceSettings` 与 `ProviderSettingsPage` 存在即时自动保存行为，若不分离 `saved` / `draft` / `preview`，对话预览会污染本地或服务端配置。

## Decision

1. **统一两个通用工具，不提供 AI 保存工具。**
   - `open_settings`（常驻）：仅接受服务端已登记且对当前用户/部署可见的 `target_id` 与合法定位参数，禁止预选值、写入参数、提交标志、任意 URL、账号标识或重定向。调用本身不改变任何设置状态，仅触发客户端渲染对应可信控件。
   - `edit_settings`（临时）：默认**不向模型开放**。仅当用户在当前设置卡片上显式点击「让 AI 帮我调整」并确认字段范围，由服务端签发有效 `SettingsEditGrant` 后，才在受限范围与有效期内临时可用。只能更新内存中绑定草稿的允许字段，**不写入持久化存储，不触发真实外呼、计费、授权、同步或权限变化**。
   - **永不注册**任何 `save_settings` / `apply_settings` / `delete_account` / `clear_personal_data` 等 AI 保存或高风险执行工具。
   - 本决策正式修订 `RFC-05-A` 第四稿中关于分散注册 6 个 `open_*` 工具的建议。

2. **强制双重用户操作，不受 Run 权限模式影响。**
   - 第一次用户操作：点击「让 AI 帮我调整」并确认字段范围，签发绑定范围的 `SettingsEditGrant`。
   - 第二次用户操作：逐项审阅差异与影响后，点击「确认应用」，由可信 UI 携带版本与幂等键直接调用既有保存接口。
   - 无论当前 Run 的 `ADR-0022` 权限模式是 `manual`、`auto` 还是 `full_access`，都**不得跳过**上述两次操作。自然语言请求（「帮我直接开启」）、全局自动审批、历史消息回放、普通 GenUI 块或其他写工具均不得签发 Grant 或代替确认。
   - 确定性 `ToolPolicy` 与服务端 Grant 校验在 `full_access` 下依然强制执行（与 `ADR-0022` 第 3、8 条一致）。

3. **`SettingsEditGrant` 严格绑定与立即失效。**
   - Grant 由服务端签发，绑定：`grant_id`、`tenant_id`、`owner_ref`、`session_id`、`card_id`、`draft_id`、`target_id`、`allowed_fields`、`base_revision`、`draft_version`、`issued_at`、`expires_at`、`revoked_at`、`consumed_at`。
   - 任一条件触发即回收/失效：确认提交、取消、结束协助、关闭卡片、切换会话、切换账号/退出、TTL 到期、相关权限/功能开关变化。
   - 扩大允许字段范围必须撤销旧 Grant 并重新请用户授权。
   - `draft_version` 单调递增；携带旧版本或失效 `grant_id` 的迟到响应一律拒绝并丢弃，不得覆盖用户手动微调。

4. **三态分离与并发保护。**
   - 严格区分 `saved`（已保存）、`draft`（编辑草稿）与 `preview`（零副作用内存预览）。
   - 确认提交携带 `base_revision`、`draft_version` 与稳定 `idempotency_key`。若服务端/本地基线已变化或确认后草稿再次改动，拒绝静默覆盖，须重新展示差异并再次确认。
   - 多存储部分成功须逐项汇报；超时或结果未知须保留核实路径，不得盲目自动重试。

5. **凭据与高风险流程硬隔离。**
   - API Key、TMDB/Bangumi Token、密码、恢复码、邀请码等敏感值仅由用户在专用受控表单输入，禁止作为 `edit_settings` 可编辑字段，禁止进入消息、工具参数/结果、模型上下文、草稿持久化、历史卡片或日志。
   - 清除个人数据、注销账号、第三方 OAuth 授权、绑定/解绑、邀请码兑换、连接测试、付费调用与数据同步保留各自独立的用户本人确认流程，仅允许 `open_settings` 唤起对应专用入口，**禁止纳入批量应用**。
   - 调整 AI 自身工具/MCP 权限时，不得借由 `edit_settings` 自我扩权。

6. **卡片容器与信任来源。**
   - 复用 `InteractionPanel` 外壳，但与真实 `AskUser` / `Approval` 隔离阻塞语义：展示设置卡片的 Run 正常结束，不设置 `sendPaused`，不阻碍追问。
   - 仅接受应用确定性流程或服务端已提交且绑定当前身份与会话的 `open_settings` 结果投影；普通 GenUI、模型文本与历史消息不可获得设置操作权，历史卡片仅只读回放当时允许展示的结果。

7. **回退与默认安全。**
   - 关闭特性开关即可停止开放 `edit_settings` 并立即回收全部活跃 Grant，保留 `open_settings` 与全量手动设置中心。
   - 已保存配置、已绑定体验资格和业务数据不受回退影响。

## Consequences

- **正向收益**：工具面极简（仅 2 个通用工具），覆盖全量设置且可静态检查遗漏；在 `full_access` 模式下仍能防止 AI 静默修改用户配置或越权操作。
- **工程成本**：P2 前需解耦外观与模型服务商的既有自动保存逻辑，在 `LobeProvider` 增加零副作用内存预览覆层，并在后端实现 `SettingsEditGrant` 的签发、校验、撤销与审计记录（不含敏感值）。
- **已确认事项（2026-12-25 Owner 确认）**：`SettingsEditGrant` 采用服务端 DB 表持久化（SQLite + PG）+ 15 分钟短 TTL，仅存元数据（不存草稿明文或凭据，U2）；`primaryColor` 复用 `settings` 表新增 `primary_color` 键并在认证后同步服务端与本地（U1）。
- **待定事项**：新手引导是否启用草稿协助（默认保持手动，P4 前再评审）。

## Acceptance Criteria (before marking Accepted)

1. [x] Owner 明确确认本 ADR 与 RFC-67 中影响 P2 的决议（U1、U2，2026-12-25）。
2. [ ] P2 实施后以自动化测试与离线 E2E 证明：
   - `manual`、`auto`、`full_access` 三模式下无 Grant 调用 `edit_settings` 均被服务端拒绝；
   - 无用户点击「确认应用」时，多轮 AI 预览对 `localStorage`、服务端配置、外部请求写入次数均为 0；
   - 超时、关闭、切会话、切号、撤权、伪造字段、跨草稿、历史重放、重复提交、迟到响应均不能越权或重复生效；
   - 凭据不出现在消息、工具参数/结果、模型上下文、存储与日志中；
   - 静态覆盖清单测试能发现未登记的新增设置项。
