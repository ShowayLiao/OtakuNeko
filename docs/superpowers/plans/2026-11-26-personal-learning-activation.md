# Personal 学习与跨对话记忆接通计划

目标是从「记忆与个性化」页面保存设置，由已认证的对话和后台运行入口执行这些设置，并在页面看到任务和长期记忆结果。按阶段实施，优先复用 Personal-P1–P8 的数据库、服务和 Harness Task Query。

## 基线与实施约束

- [ARCHITECTURE.md](../../../ARCHITECTURE.md) 和 [CONTRACTS.md](../../../CONTRACTS.md) 定义 Runtime、Context、MemoryReader、工具执行与可信身份。
- [ADR-0001](../../adr/ADR-0001.md)、[ADR-0018](../../adr/ADR-0018-personal-memory-continuous-learning.md)、[Personal Memory v2](../../contracts/personal-memory-learning-v2.md) 定义服务边界、三种学习模式及来源授权。
- [迁移入口](../../migration/MIGRATION.md)、[原 Personal 实施计划](2026-11-16-personal-agent-service.md) 和 [G2-H 验收](../../reports/G2-H.md) 提供既有交付证据。按用户要求执行本计划，沿用当前重建 worktree。
- 浏览器 BYOK 凭据仅在用户发起的 Run 内使用。后台 Run 由服务端显式配置的模型目标及凭据执行。前端状态区区分开关保存、后台能力可用及任务执行结果。

## 用户确认的实施顺序

以下顺序用于实际推进；下面的阶段条目保留详细验收要求。

1. [x] 打通正常对话中的记忆提案、审批/恢复、持久写入及另一 Session 读回。
2. [x] 在统一 Harness Tool Executor 注册只读 `memory.search` / `memory.expand`，复用 Personal Retrieval 并验证另一主体不能展开所有者记忆。
3. [x] 优先注入基本偏好和有效临时便签，并实现便签的查看、创建、改期、撤销与到期过滤。
4. [ ] 完成后台学习设置、能力状态、任务结果、记忆管理及原子 UTC 日预算（设置、配额和页面状态已接入；实际 Run 启动门禁随第 5 步完成）。
5. [ ] 激活 Incremental 事件消费、协调循环和持久 Task Query 结果回执（进行中）。
6. [ ] 激活与 Incremental 共用进度/额度的 Dreaming 定时整理。
7. [ ] 实现显式授权的历史回看与 Bangumi 快照来源，并统一展示注册能力。

## 1. 跨对话记忆与 Online 学习

- [x] 在 `backend/tests/backend/integration/test_http_agent_api.py` 用真实 HTTP composition、合成记忆和 Fake Model 验证同用户另一会话能收到 Personal 记忆、其他用户无法读取、遗忘后退出上下文。新增断言先跑失败。
- [x] 在 `otakuneko_backend/browser_agent.py`、`http_api.py` 装配 `PersonalMemoryClient`，使用 Session owner 的受权 Transcript 读取，应用 Profile 允许有界记忆来源。以现有会话身份和 Personal 查询权限复验请求，来源校验失败关闭读取。
- [x] 在应用层受控工具接入 `PersonalMemoryProposalToolService`。Online 授权从当前设置和已提交当前用户消息派生，支持在线关闭后用户明确授权的记忆写入。证据和提案绑定来源版本、主体及稳定操作键。以真实工具执行链验证写入，再从另一会话读回。跨会话原文继续走受控只读搜索和展开。
- [x] 验收普通对话、在线关闭、明确记录、记忆撤销及隔离边界。

## 2. 设置、授权、来源与后台预算

- [ ] 在 `otakuneko_personal/settings.py`、`tasks.py`、`coordinator.py` 和 `otakuneko_personal_infrastructure/task_repository.py` 扩展已有持久授权与运行检查，保留 HTTP PATCH 的版本和幂等语义。后台按 lane 单独授权，修正 Online 对后台触发的额外限制。启用与通知在同一版本更新中记录，保留首次知情时间。
- [ ] 为每个主体按服务端 UTC 日期在现有业务数据库里原子登记派发额度，按稳定任务键重复核对。单次选取至多 20 条证据，每日合计至多 4 次后台 Run，配置可收紧。任务携带冻结设置、来源及运行预算。为 SQLite 和 PostgreSQL 编写配对迁移及 CAS/幂等合同。
- [ ] 对入队、提交、实际执行和结果写回重新检查主体、授权、来源、版本、遗忘与预算。测试关闭任一模式只撤销相应任务、重复请求与重启只计一次、额度耗尽阻止新模型调用。

## 3. Incremental 自动分析

- [ ] 在应用 lifespan 装配证据消费者与协调循环。消费已提交的对话 Outbox 与授权的本地业务事件，先记录数据和游标。启用后按有界批次选未处理证据，新证据达到确定性阈值或等待窗口即创建 AnalysisTask。
- [ ] 用 `PersonalTaskQuerySubmitter` 和 `PersonalTaskOutcomeBridge` 接入当前部署的 Harness Runtime 与持久 Task Query，由应用注册分析 Profile。每轮分别确认授权、提交、派发和结果，提交结果未知时查询原键，使用领域 Receipt 与精确 EvidenceProgress 确认处理结果。
- [ ] 用 Fake Model 和同一个应用入口验证 PATCH 后无需页面轮询即可产出任务，API 能列出由真实协调循环创建的任务，完成后下一会话可读结果。覆盖重启、并行扫描、部分成功和未知结果。

## 4. Dreaming、历史回看与外部来源

- [x] Dreaming 用应用 Schedule 在可复验的到期窗口中触发，和 Incremental 共享证据进度与日预算。无待处理证据时跳过模型；继续使用同一 Task Query 与独立整理 Profile。
- [x] 历史回看按显式设置分来源回补启用前已授权的记录，使用独立持久游标和有界范围，与新事件去重。关闭后停止后续回补，普通只读历史查询使用其既有会话权限。（会话 Transcript 来源已实现并验证；`PersonalHistoryClient` 端口与游标表保持来源无关，其他来源尚未接入。）
- [x] 外部来源首版使用项目已有的 Bangumi 账户快照读取边界。复验主体拥有当前连接且授权用于学习后才能消费，撤销连接或开关后停止受保护 I/O 并处理派生证据失效。用合成连接验证，实际账户或真实历史由项目 Owner 单独授权。（`AccountSnapshotEvidenceClient` 复用已持久化的 `remote_snapshots`，只登记条目摘要；撤销绑定/关闭开关失效派生证据，版本轮换失效旧证据，合成 Reader 验证。）

## 5. 页面状态与长期记忆管理

- [ ] 修改 `frontend/src/features/Personal/PersonalSettingsPage.tsx` 和 `frontend/src/services/v2/personal.ts`，保持实际 PATCH 和冲突恢复，呈现告知、服务端模型可用性、有效预算、任务凭证与刷新。启用失效时展示后端原因。
- [x] 在 Personal HTTP API 提供主体限定的偏好与便签浏览、纠正和遗忘，复用版本 CAS、Proposal/Receipt 与既有 Forget 服务。页面允许浏览、纠正、改期和确认遗忘并刷新结果。Fake Model 验证修改和遗忘后的跨会话读取及访问隔离。
- [ ] Playwright 使用隔离服务和 Fake Model，覆盖页面点击保存、刷新后持久、任务出现及详情显示、两个会话和后台关闭路径。

## 6. 统一验收

- [ ] 每个阶段使用 `backend` 内 `uv sync --locked`，打印 cwd 与 `sys.executable`，以 `uv run --locked python -m pytest` 定向验证新增合同与安全行为。
- [ ] 执行 `uv run --locked python scripts/check_backend.py --work-package Personal-P8`、`uv run --locked python scripts/check.py --batch G2-H`，运行定向 Ruff、mypy、前端 Vitest 和上述浏览器测试。PostgreSQL 使用隔离测试 DSN。
- [ ] 在 `docs/reports/Personal-Learning-Activation.md` 逐步记录命令、退出码、PASS/FAIL/NOT RUN 以及真实缺口。完成前审查 Core 依赖方向、可信身份、模型与数据权限、幂等和恢复。
