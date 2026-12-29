# Issue #67（P0–P5）实施与验收总结报告

- **关联总单**：[#67](https://github.com/ShowayLiao/OtakuNeko/issues/67)（引用 `#58`、`#59`、`#60`、`#62`）
- **基线 `origin/main`**：`62c899566f9158848a47bc15a65b7ca4dc6e217c`
- **记录时间**：2026-12-29
- **目标版本**：`v2.0.0-beta.1`（本次仅记录合并与验证证据，不触发对外发布、tag 或部署）

## 1. 已合并 PR 清单（16 个 PR，均为完整 40 位合并提交 SHA）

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
| P5-D（前端弹窗） | [#87](https://github.com/ShowayLiao/OtakuNeko/pull/87) | `ca5bc687aff42005cdbb288cef2a9a0977c67c82` | `2026-12-27T03:32:55Z` | `#59` 13 前端：双步骤清除个人数据 / 注销账号弹窗，对接 PR #86 接口（**已获 Owner 确认合并**） |

### 1.1 收尾打磨与 Rich Content v3 落地（12 个 PR，均为完整 40 位合并提交 SHA）

| 阶段 | PR | 合并提交（`main`） | 合并时间（UTC） | 摘要 |
| --- | --- | --- | --- | --- |
| P5 收尾 | [#91](https://github.com/ShowayLiao/OtakuNeko/pull/91) | `37d20317d790718022a589341f3bbbb9202eb1bd` | `2026-12-28T03:52:25Z` | `#60` 加粗趴趴猫描边、隐藏未开放侧栏项并补齐注销帮助文案 `help.account_delete` |
| P4 接线 | [#92](https://github.com/ShowayLiao/OtakuNeko/pull/92) | `bd79165c96bdc09ef9e75dc2c78af9e42a96875c` | `2026-12-28T04:11:06Z` | `#58` 将 `ConversationalOnboarding` 接入聊天空态并隐藏旧版重复胶囊 |
| P5 收尾 | [#93](https://github.com/ShowayLiao/OtakuNeko/pull/93) | `3c314fbad0f1160f58ca69fe8a78d54e94a9804e` | `2026-12-28T07:46:50Z` | `#60` 拆分云端个人数据源入口并收敛 MCP 详情页内联表单 |
| v3 设计 | [#90](https://github.com/ShowayLiao/OtakuNeko/pull/90) | `ebe9585dfc9a50ab03a729334db379290ff22c96` | `2026-12-28T08:06:56Z` | `#59` 富内容 v3 RFC 与 `ADR-0052` 提案（Owner 已拍板 OQ-1–OQ-8） |
| P4 打磨 | [#94](https://github.com/ShowayLiao/OtakuNeko/pull/94) | `39659eb4b51130edbea3a3ea5c07d1dc77f382d9` | `2026-12-28T08:26:42Z` | `#58` AI 原生单屏新手引导与动效重构，修复老用户重复弹窗 |
| P5 收尾 | [#96](https://github.com/ShowayLiao/OtakuNeko/pull/96) | `5f8d20c88c2c53583e5dbbcdeef9fcf1f8293986` | `2026-12-28T08:43:19Z` | `#60` 精简设置页冗余文案并支持模型管理弹窗内两步新增 |
| v3 Phase B | [#95](https://github.com/ShowayLiao/OtakuNeko/pull/95) | `cc745936e0c97a91c1ab682c7c8d1468531809bb` | `2026-12-28T13:19:50Z` | `#59` 富内容 v3 前端解析渲染、受限导航/时间条/分析组件与能力协商 |
| P4 打磨 | [#100](https://github.com/ShowayLiao/OtakuNeko/pull/100) | `2f3427392de01004d657f9aabbb24b269cdd5601` | `2026-12-28T13:49:07Z` | `#58` 支持引导内实时对话、发送自动收起与消除切回双闪 |
| 联调修复 | [#101](https://github.com/ShowayLiao/OtakuNeko/pull/101) | `8766a934484d7dc013bf85bae13c407aff49702d` | `2026-12-28T15:35:10Z` | `#67` 提升 Bangumi 在线搜索超时至 10s 并调高 `.env.cloud.example` 体验输出上限 |
| P5 收尾 | [#102](https://github.com/ShowayLiao/OtakuNeko/pull/102) | `98655e7aff113e925487d8e5ffb7304240e6e648` | `2026-12-28T15:56:42Z` | `#60` 优化引导弹窗、网页检索原位密钥配置与双色 `SettingsPageTitle` |
| v3 Phase A | [#97](https://github.com/ShowayLiao/OtakuNeko/pull/97) | `72f7cde252fa09934198cf5dd18b1f5798643ecc` | `2026-12-28T16:15:51Z` | `#59` 富内容 v3 后端协议校验、能力协商、fail-closed 回执与指令接入（**已获 Owner 确认合并**） |
| v3 Phase C | [#105](https://github.com/ShowayLiao/OtakuNeko/pull/105) | `62c899566f9158848a47bc15a65b7ca4dc6e217c` | `2026-12-29T04:17:32Z` | `#59` 富内容 v3 聊天主链路接线、默认协商开关开启与离线 E2E 验收（**已获 Owner 确认合并**） |

## 2. 架构与安全硬约束核对

- **`backend/src/harness_core/`**：P0–P5 零向外依赖；Rich Content v3 Phase A（PR #97）仅在 `harness_core/contracts/rich_output_v3.py` 内新增纯契约与校验逻辑，保持零外部框架/ORM/SDK 依赖。
- **工具授权边界**：`open_settings` / `edit_settings` 经 `SettingsToolPolicy` 与 `settings_edit_grants` 校验；无 AI 保存工具；`clear_data` 与 `delete_account` 均禁止作为 AI 工具或对话导航按钮暴露。
- **契约稳定性**：v1 只读、v2.0 冻结保持不变；Rich Content v3 以独立主版本 `specVersion: 3` 与前缀 `:::otaku-ui-v3 ` 并行上线（PR #95 / #97 / #105），`OTAKUNEKO_GENUI_V3_ENABLED` 默认开启并支持零改码一键回退至 `[1, 2]`；`ADR-0052` 随收尾 PR 晋升为 `Accepted`。
- **凭据与隐私**：云端协议版本、运营者与保留天数来自服务端配置（`OTAKUNEKO_LEGAL_*`）；确认令牌仅存 SHA-256 哈希、5 分钟 TTL、单进程内存态（不声称跨进程恢复）；前端密码与令牌仅存组件内存并在关闭/重开时清空；`ScheduleTimeline` 的 `committed`/`confirmed` 仅凭同身份同会话同 Run 服务端回执放行，无回执一律 fail-closed 降级为 `plan_preview`。

## 3. 证据汇总（区分静态/单元检查与端到端）

| 类别 | 范围 | 结果 | 证据与备注 |
| --- | --- | --- | --- |
| 远端全量 CI（含离线 E2E） | `#69–#87`、`#90–#97`、`#100–#102`、`#105` 全部 28 个已合并 PR | **PASS** | 各 PR 均在 `origin/main` 同步后通过 `CI required summary`（含 `Batch11-B` PostgreSQL 16、前端 lint/typecheck/unit/build、离线 Playwright 含 `rich-v3.fake.spec.ts`、Inspector、Harness 门禁） |
| 后端单元与集成测试 | PR #86 / #97 / #105（账号生命周期、v3 契约与 HTTP 协商） | **PASS** | `backend/.venv` 执行：`ruff check` / `ruff format --check` / `mypy src`（385 files）/ 单测与集成测试全部通过 |
| 前端单测与构建 | PR #83–#87、#91–#96、#100、#102、#105 | **PASS** | 各 PR 均通过 `pnpm lint`（0 errors；9 既有警告）、`pnpm typecheck`、`pnpm build`（28/28 页）与对应单测集 |
| 静态治理检查 | `tests/harness/governance`（CI 随各 PR 运行） | **PASS** | 仅证明模板/结构一致性，不等同端到端业务证明 |
| `scripts/check_commit.py` | 各次提交 | 部分 **PASS** / 部分既有误报 | 部分未改动旧行与测试假常量触发既有 `assignment-secret` 启发式误报，均已人工复核 `git diff --cached -U0` 无真实秘密，未修改门禁脚本 |
| 真实模型 / 外部 Provider / Web 调用 | 全程 | **NOT RUN** | 离线与合成数据边界；未经单次授权不调用 |
| 浏览器人工视觉巡检（320/768/1280px、200% 缩放、深浅色与动画偏好） | P4–P5 及 v3 新界面 | **NOT RUN** | 仅覆盖自动化单测与离线 Playwright，建议发布前由 Owner 做一次人工视觉与真实模型走查 |
| 对外发布 / Tag / GitHub Release / 部署 | `v2.0.0-beta.1` | **NOT RUN** | 须 Owner 另行单次授权 |

## 4. 已知风险与后续建议

1. **云端清除/注销与真实模型体感走查**：PR #86/#87 与 Rich Content v3 Phase A–C（PR #95/#97/#105）已全部合入 `main`，发布前建议用合成双账号与本地预览（`.env.cloud-local` 中 `max_output_tokens` 调至 `4096`）做一次人工实测。
2. **部署前配置检查**：云端公开部署前须设置真实 `OTAKUNEKO_LEGAL_OPERATOR_NAME` 与 `OTAKUNEKO_LEGAL_CONTACT_EMAIL`（PR #72 备注）。
3. **ADR 状态跟踪**：`ADR-0052` 已随本次收尾 PR 晋升为 `Accepted`；`ADR-0051` 目前仍为 `Proposed`，待完整真实浏览器 E2E 证据补齐后可独立小 PR 晋升。
4. **偶发 Playwright 稳定性**：`e2e/agent.fake.spec.ts`（`AskUser card aligns with the composer at 1440 and 390 and can be cancelled`）及 `e2e/rich.fake.spec.ts` 在 CI 偶发 5 秒等待超时（重跑已通过），可另开测试稳定性 PR 排查。
5. **未合并参考分支**：`docs/58-conversational-onboarding-rfc`（`8100eac2b5746bcd5d44b4063c071ebf579253bf`）按 Owner 决议 U4 保持未动；若后续需同步 `RFC-05-A` 文档，另开纯文档 PR 处理。
6. **确认令牌边界**：PR #86 的确认令牌为单进程内存临时态，仅适合单实例/本地验证；若未来多副本横向扩展，须按 ADR 评审持久化或共享存储方案。
