# Issue #67（P0–P5）实施与验收总结报告

- **关联总单**：[#67](https://github.com/ShowayLiao/OtakuNeko/issues/67)（引用 `#58`、`#59`、`#60`、`#62`）
- **基线 `origin/main`**：`5a28850100060541f3ad710ac2f2570d5f27fa87`
- **记录时间**：2026-12-27
- **目标版本**：`v2.0.0-beta.1`（本次仅记录合并与验证证据，不触发对外发布、tag 或部署）

## 1. 已合并 PR 清单（15 个 PR，均为完整 40 位合并提交 SHA）

| 阶段 | PR | 合并提交（`main`） | 合并时间（UTC） | 摘要 |
| --- | --- | --- | --- | --- |
| P0 | [#69](https://github.com/ShowayLiao/OtakuNeko/pull/69) | `5ed6f4e961a7d6a872f521f437a4c1727ed4fe4b` | `2026-12-25T13:31:33Z` | `RFC-67` 共享设计与 `ADR-0051` 草案（`Status: Proposed`） |
| P1-B | [#70](https://github.com/ShowayLiao/OtakuNeko/pull/70) | `1d3573250212e6a404301accd23d90cc41965234` | `2026-12-26T02:07:36Z` | 受限导航校验器/按钮、非阻塞 `ChatSettingsCard`、回放安全测试 |
| P1-C | [#72](https://github.com/ShowayLiao/OtakuNeko/pull/72) | `91bfd14ecc7a0bcee453747a61a66b10b3aff0d2` | `2026-12-26T02:54:39Z` | 云端访客布局、注册即登录（保留恢复码）、协议版本校验与 `legal_consents` 迁移 |
| P1-A | [#71](https://github.com/ShowayLiao/OtakuNeko/pull/71) | `d65bcc27a70bebaa5d31215ca2ca301861eecaf9` | `2026-12-26T03:10:24Z` | 设置框架、5 分组导航、`target_id` 注册表、趴趴猫与控件原语 |
| P2-1 | [#73](https://github.com/ShowayLiao/OtakuNeko/pull/73) | `8dbf5e9210846ef11d7875c784f5cfdcd0f04610` | `2026-12-26T08:39:52Z` | 外观垂直切片：`settings_edit_grants` 迁移、双工具策略、零副作用内存预览 |
| P2-2 | [#74](https://github.com/ShowayLiao/OtakuNeko/pull/74) | `87de8355090a4fef4b873c44ee2a9e4c756a4214` | `2026-12-26T10:12:38Z` | 主聊天接入 `open_settings` / `edit_settings` 与实时 SSE 非阻塞外观卡片 |
| P3-2 | [#76](https://github.com/ShowayLiao/OtakuNeko/pull/76) | `8dd004e94d86f53db68d7a1a60da5ca479dc7bd4` | `2026-12-26T12:06:39Z` | 统一数据源直达返回定位与对话内只读数据源卡片 |
| P3-1 | [#77](https://github.com/ShowayLiao/OtakuNeko/pull/77) | `244da97293021409d1a0587bb8515172de25f2a3` | `2026-12-26T12:23:13Z` | 模型管理草稿表单、体验模型最小计量探测（上限 8）、共享帮助源 |
| P3-3 | [#78](https://github.com/ShowayLiao/OtakuNeko/pull/78) | `738239b902094a6bf70c2ba1a452096b28352cc5` | `2026-12-26T13:05:48Z` | 网页检索、记忆、风格设置与白名单校验收口，修复 `SettingsPageTitle` 无障碍空格 |
| P3-4 | [#80](https://github.com/ShowayLiao/OtakuNeko/pull/80) | `f2d86c9a9fed4eeca9be443ff3e8ade9f4a5d06e` | `2026-12-26T16:10:44Z` | 统一 `SettingsCardHost` 分发 8 个核心目标（仅 4 个非敏感项转发 AI 草稿补丁） |
| P4 | [#81](https://github.com/ShowayLiao/OtakuNeko/pull/81) | `6ec4187e2dca779f6aa58fb42cf7b40b72803b71` | `2026-12-26T16:53:49Z` | 三幕式对话新手引导组件与 onboarding v2 五步状态校验（完成强拦截） |
| P5-B | [#83](https://github.com/ShowayLiao/OtakuNeko/pull/83) | `83520d16f88a9ed1ad0498fac2731e264d0064a9` | `2026-12-26T17:34:28Z` | `#59` 06/08/10/11：轻量作品列表、图表防重叠、只读时间条、A–N 分析组件（保持 v2 契约） |
| P5-A | [#84](https://github.com/ShowayLiao/OtakuNeko/pull/84) | `0aa475213a8a245338cac9217691b9c6f6b59ed4` | `2026-12-26T17:56:06Z` | `#59` 04/05/07/14：收藏空态、部署版隐藏 Run Inspector、工具失败灰蓝、GitHub Star 与关于弹窗 |
| P5-C | [#85](https://github.com/ShowayLiao/OtakuNeko/pull/85) | `af9721528eb690ff95ae347fc30c4ec1ffa00dbc` | `2026-12-26T18:33:31Z` | `#60` 剩余设置页（外部链接、GenUI、插件与 MCP、只读账号/协议页）及 `GenuiBlockCard` 非交互保护 |
| P5-D（后端） | [#86](https://github.com/ShowayLiao/OtakuNeko/pull/86) | `5a28850100060541f3ad710ac2f2570d5f27fa87` | `2026-12-27T01:35:10Z` | `#59` 13 后端：保留账号清除个人数据、统一范围预览、5 分钟单进程一次性哈希确认令牌（**已获 Owner 确认合并**） |

## 2. 待合入 PR（保持 Draft，未合并）

| 阶段 | PR | 基线 / Head | 状态与说明 |
| --- | --- | --- | --- |
| P5-D（前端弹窗） | [#87](https://github.com/ShowayLiao/OtakuNeko/pull/87) | `base`: `5a28850100060541f3ad710ac2f2570d5f27fa87` / `head`: `b87da7f5c56c81ee6bfe4bd3fd6e9871863c6781` | **高风险 Draft**：双步骤清除个人数据 / 注销账号弹窗（对接 PR #86 接口），**合并前须 Owner 明确确认**并完成 `CI required summary` |

## 3. 架构与安全硬约束核对

- **`backend/src/harness_core/`**：P0–P5 零修改、零向外依赖。
- **工具授权边界**：`open_settings` / `edit_settings` 经 `SettingsToolPolicy` 与 `settings_edit_grants` 校验；无 AI 保存工具；`clear_data` 与 `delete_account` 均禁止作为 AI 工具或对话导航按钮暴露。
- **契约稳定性**：P5-B 严格保持富内容 **v2 契约**（未修改 `spec_version` 或 `schema.generated.ts`），A–N 分析组件与 `ScheduleTimelineStrip` 的服务端 v3 协议扩展留待后续独立 Contract/ADR 评审。
- **凭据与隐私**：云端协议版本、运营者与保留天数来自服务端配置（`OTAKUNEKO_LEGAL_*`）；确认令牌仅存 SHA-256 哈希、5 分钟 TTL、单进程内存态（不声称跨进程恢复）；前端密码与令牌仅存组件内存并在关闭/重开时清空。

## 4. 证据汇总（区分静态/单元检查与端到端）

| 类别 | 范围 | 结果 | 证据与备注 |
| --- | --- | --- | --- |
| 远端全量 CI（含离线 E2E） | `#69–#86` 全部 15 个已合并 PR | **PASS** | 各 PR 均在 `origin/main` 同步后通过 `CI required summary`（含 `Batch11-B` PostgreSQL 16、前端 lint/typecheck/unit/build、离线 Playwright、Inspector、Harness 门禁） |
| 后端单元与集成测试 | PR #86（`test_account_lifecycle.py` 及受影响 auth/settings 测试） | **PASS** | `backend/.venv` 执行：`ruff check` / `ruff format --check` / `mypy src`（382 files）/ 7 新用例 + 58 回归用例通过 |
| 前端单测与构建 | PR #83 / #84 / #85 / #87 | **PASS** | 各 PR 均通过 `pnpm lint`（0 errors；9 既有警告）、`pnpm typecheck`、`pnpm build` 与对应单测集 |
| 静态治理检查 | `tests/harness/governance`（CI 随各 PR 运行） | **PASS** | 仅证明模板/结构一致性，不等同端到端业务证明 |
| `scripts/check_commit.py` | 各次提交 | 部分 **PASS** / 部分既有误报 | PR #81 / #83 / #85（前 3 提交）/ #87 通过；PR #84（2 提交）、#85（`console.mock.spec.ts`）、#86 在未改动行触发既有 `assignment-secret` 启发式误报，均已人工复核暂存 diff 无真实秘密，未修改门禁脚本 |
| PR #87（前端弹窗）远端全量 CI | `#87` Draft | **NOT RUN**（Draft 运行中） | 待转为 Ready 后由 `CI required summary` 覆盖 |
| 真实模型 / 外部 Provider / Web 调用 | 全程 | **NOT RUN** | 离线与合成数据边界；未经单次授权不调用 |
| 浏览器人工视觉巡检（320/768/1280px、200% 缩放、深浅色与动画偏好） | P4–P5 新界面 | **NOT RUN** | 仅覆盖自动化单测与离线 Playwright，建议发布前做一次人工视觉走查 |
| 真实前后端联调：`ConversationalOnboarding` 默认入口切换与 `#58` A11、`#59` 第 13 项端到端 | P4 / P5-D | **NOT RUN** | `ConversationalOnboarding` 暂为独立导出组件，未覆盖旧 `ChatEmptyOnboarding` 默认渲染路径 |
| 对外发布 / Tag / GitHub Release / 部署 | `v2.0.0-beta.1` | **NOT RUN** | 须 Owner 另行单次授权 |

## 5. 已知风险与后续建议

1. **PR #87 收尾**：等待 Draft CI 通过、Owner 明确确认后转 Ready 并合并，再执行一次云端清除个人数据/注销账号前后端离线联调。
2. **部署前配置检查**：云端公开部署前须设置真实 `OTAKUNEKO_LEGAL_OPERATOR_NAME` 与 `OTAKUNEKO_LEGAL_CONTACT_EMAIL`（PR #72 备注）。
3. **ADR-0051 状态晋升**：`ADR-0051` 目前仍为 `Proposed`；待 P2/P4 完整真实浏览器 E2E 证据补齐后可修订为 `Accepted`。
4. **帮助文案补齐**：`registry.ts` 中 `ACCOUNT_CLEAR_DATA` / `ACCOUNT_DELETE` 引用的 `help.account_delete` 主题尚未写入 `helpContent.ts`（当前页面复用 `help.account`），可独立小 PR 补齐。
5. **偶发 Playwright 稳定性**：`e2e/rich.fake.spec.ts`（第 198 / 320 行）在 CI 偶发 5 秒等待超时（已在 PR #85 重跑通过，与功能改动无关），可另开测试稳定性 PR 排查。
6. **未合并参考分支**：`docs/58-conversational-onboarding-rfc`（`8100eac2b5746bcd5d44b4063c071ebf579253bf`）按 Owner 决议 U4 保持未动；若后续需同步 `RFC-05-A` 文档，另开纯文档 PR 处理。
7. **确认令牌边界**：PR #86 的确认令牌为单进程内存临时态，仅适合单实例/本地验证；若未来多副本横向扩展，须按 ADR 评审持久化或共享存储方案。
