# 记忆与个性化页面重构实施报告

日期：2026-11-27

## 适用基线与规范

实施前已检查以下基线：

- 仓库指令：`AGENTS.md`（用户在本任务中提供）。
- `ARCHITECTURE.md`：Core 与 Personal Service 的职责边界；本次仅修改前端投影，没有改变边界。
- `CONTRACTS.md`：Personal Service API 契约与信任边界。
- `docs/adr/ADR-0001.md`：Core 只通过 Memory Reader 读取，Memory 生命周期属于外部业务服务。
- `docs/migration/MIGRATION.md` 与 `docs/superpowers/plans/2026-10-28-harness-rebuild-batch01-16.md`：前端直接使用新 API，不引入旧 API 兼容层。
- `docs/contracts/personal-memory-learning-v2.md`、`docs/adr/ADR-0018-personal-memory-continuous-learning.md`：来源授权、独立学习开关和记忆整理的知情要求。
- `frontend/AGENTS.md`：复用设置组件和 token，执行与改动直接相关的前端验证。
- 本次任务方案：用户提供的 P0–P7 页面重构计划（粘贴文本附件）。

## P0 审计结果

| 能力 | 当前实际接口/结果 |
|---|---|
| 基本偏好 | `GET/POST/PATCH/DELETE /api/v2/personal/memories`，`type_id=preference`；支持列表、新增、编辑和遗忘。 |
| 临时便签 | 同一管理接口使用 `type_id=temporary_note`；支持列表、新增、修改 `valid_until` 和撤销。 |
| 长期记忆列表、详情、搜索和来源 | 未发现面向用户的 API。管理列表只接受 preference/temporary_note；没有绕过应用授权调用 Core 内部记忆工具。 |
| 偏好确认 | 返回 `assertion_origin`，没有用户确认端点；页面仅显示模型推断来源，不将其伪装成“待确认”或提供无效确认按钮。 |
| 学习设置/告知 | `GET/PATCH /api/v2/personal/learning-settings`，返回 `informed_at`、五个现有开关、后台运行状态和预算。服务端明确要求开启记忆整理时已有告知或本次明确确认。 |
| 后台模型/执行 | 响应提供 `background_runtime.available`、`reason_code` 和 `model_authorized`；沿用现有授权调用，不新增配置链接。 |
| 预算 | 响应提供每日派发上限、当日已派发数、剩余额度及 UTC 日期；当前默认上限为 4 次，没有无限额度表示。 |
| 活动任务 | `GET /api/v2/personal/analysis-tasks` 支持分页，详情端点返回来源/证据/预算等技术数据；没有普通语言的任务目的、结果/失败原因、记忆变更或独立完成时间字段。 |

P0 回归基线：运行页面既有测试，11 项通过。旧页面已有真实 API 接入，但管理、学习、预算和任务视图纵向堆叠；偏好/便签表单常驻，日期展示按字符串截断，部分技术字段出现在普通任务列表中。

## 实施结果

- `/console/memory` 保留原设置入口，说明文字改为准确描述当前可用功能。
- 新增「记忆管理 / 学习设置 / 活动记录」三标签页，默认记忆管理；支持窄屏横向标签、键盘左右/Home/End 导航以及 `?tab=` 深链接/返回同步。切换不重新发起请求，页面数据状态保留。
- 基本偏好、临时便签改为精简列表；新增/编辑及便签到期修改使用弹窗。保存中防重复提交，失败保留输入；偏好编辑使用当前版本 CAS。
- 编辑/遗忘及便签期限修改/撤销收进菜单。遗忘确认说明只停止后续使用，不删除原始对话或来源证据。
- 长期记忆显示 Personal Service 暂未提供列表、详情和来源查看，不显示模拟数据或空列表假象。
- 学习开关使用用户名称；个性化学习与学习来源分组展示。首次开启记忆整理时先显示读取来源范围、后台运行条件、用途和关闭方式，用户明确同意后才提交 informed 状态。遗留已开启但未告知的状态会提示暂不运行。
- 后台配置和执行状态在学习设置中单独显示；预算技术值和 UTC 日期收进折叠的高级运行信息。
- 活动记录展示真实派发次数、后台状态和真实任务状态；不把派发当作完成。刷新保留当前列表，失败时仍显示旧记录并单独提示。
- 任务 ID、Run/Query、证据数量、结果引用和预算快照仅放在折叠技术详情；普通列表不显示这些内部标识。
- ISO 日期统一按浏览器本地时区展示；datetime-local 输入转换为 ISO UTC 时只转换一次，编辑和展示遵循相同本地时间语义。
- 监听现有身份变更事件；清空旧账号数据与未提交草稿，重载当前身份数据，并忽略旧请求的迟到响应。

## P1.2 组件拆分说明

三个面板已按职责分区并仅在活动标签下显示，共享数据加载、身份隔离和写入流程保持在同一页面控制器中，避免标签切换导致重复请求。为控制本次行为重构风险，面板 JSX 尚未拆为独立模块或自定义 Hooks；因此组件级拆分只完成了职责分区，模块拆分仍是后续维护项。

## 修改文件

- `frontend/src/features/Personal/PersonalSettingsPage.tsx`：页面信息架构、弹窗/菜单、学习告知、预算和活动投影、身份及日期处理。
- `frontend/src/features/Personal/PersonalSettingsPage.test.tsx`：新增/更新 14 项页面回归场景，覆盖标签、未提供能力、弹窗失败保留、身份切换、学习告知、预算折叠、任务详情及刷新。
- `frontend/src/app/console/memory/page.tsx`：准确描述页面当前提供的功能。
- `docs/reports/personalization-page-refactor-report.md`：本报告。

复用了 `SettingsSection`、`SettingsRow`、`SettingsSwitch`、`SettingsKeyValue`、`AdvancedSettingsDisclosure`、`CompactEmptyState` 和项目已依赖的 Ant Design Modal/Dropdown。未修改后端、API 契约或 Core。

## 验证

| 命令 | 结果 |
|---|---|
| P0：`pnpm --dir frontend exec vitest run src/features/Personal/PersonalSettingsPage.test.tsx` | PASS，11 tests。 |
| 最终：`pnpm --dir frontend exec vitest run src/features/Personal/PersonalSettingsPage.test.tsx` | PASS，14 tests；测试环境输出 Ant Design/jsdom 的 `getComputedStyle` pseudo-element 提示。 |
| `pnpm --dir frontend typecheck` | PASS，退出码 0。 |
| `pnpm --dir frontend exec eslint src/features/Personal/PersonalSettingsPage.tsx src/features/Personal/PersonalSettingsPage.test.tsx src/app/console/memory/page.tsx` | PASS，退出码 0，无警告。 |
| `pnpm --dir frontend build` | PASS，退出码 0；Next.js 完成生产构建和静态页面生成。 |
| `pnpm --dir frontend exec prettier --write ...`（以上三个修改文件） | PASS。 |
| 浏览器截图/真实后端交互 | NOT RUN；本地浏览器会话启动/导航没有在工具超时内返回，且本任务未配置隔离的 Personal Service 测试实例。 |

测试使用 mock/synthetic API 响应；没有调用真实用户数据或生产服务。

## 尚未提供的后端能力与风险

- 长期记忆浏览/详情/搜索/来源证据需要 Personal Service 增加面向用户且受授权控制的端点；本次仅呈现真实能力缺口。
- 普通语言任务目的、结果、失败原因、记忆变更和完成时间没有现有响应字段，因此页面不伪造这些内容。
- 当前预算契约只有有限数值上限；若将来提供无限额度，需在 API 类型和契约明确其编码后再显示“无限”。
- 浏览器视觉验收和真实 API 身份/权限集成未运行；其余自动化检查均使用离线前端环境。

工作区开始时已有大量未提交的后端、文档和前端改动；本次只触及上述页面及其测试/报告文件，未清理或覆盖其他改动。


