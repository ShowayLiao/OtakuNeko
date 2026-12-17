# 旧前端 worktree 到重建仓库的迁移计划

> 本计划是 Batch14 的前端迁移与浏览器 Agent 接入工作分解。实施前逐包核对基线与工作区；不得把计划或旧 Mock 验收当作当前实现 PASS。未经用户明确要求不自动开始 Batch14、提交 Git commit、合并分支或清理旧 worktree。

**目标：** 在当前重建 worktree 复用旧前端已验证的交互和测试，改用新 Auth/业务 API 与受信 Agent Application API，先形成可用合成数据联调，再完成 Batch14 浏览器验收。

**架构：** `frontend/` 仅持有展示、输入和安全事件投影；`otakuneko_backend` 拥有业务 HTTP 与认证；`harness_application/api` 为浏览器装配可信身份、Run 命令和 SSE。Core 不导入前端/业务包，业务写操作不经过旧 API 兼容层。新增 Agent API 先评审 [frontend-protocol.md](../../compatibility/frontend-protocol.md) 的目标契约，再以 Fixture/测试固定；业务字段复用 [service-contracts.md](../../compatibility/service-contracts.md)。

**技术栈：** 现有 Next.js/React/TypeScript、pnpm 10.15.1；后端 Python `backend/` uv 环境；Vitest、Playwright Test、Scripted Fake Model、隔离 SQLite/PostgreSQL。

## 0. 基线、来源和边界

开始实施 Batch14 前重新阅读 `ARCHITECTURE.md`、`CONTRACTS.md`、`docs/adr/ADR-0001.md`、`docs/migration/MIGRATION.md`，再核对 ADR-0003、0005–0010、0012、0017–0019、`docs/migration/backend-migration.md`、`docs/compatibility/mcp-contract.md` 和本协议。适用不变量：Core 单向依赖、服务端可信身份、Runtime 独占状态、SSE 只作安全投影、稳定幂等与 unknown outcome 核对；Batch14 直接迁移新 API，不建设长期 Legacy Adapter。冲突先提出最小 Contract/ADR 修订，不以旧前端行为反改 Core。

来源是只读 worktree `<LEGACY_WORKSPACE>/.worktrees/frontend-agent-contracts`，审计时分支 `feature/frontend-agent-contracts`、HEAD `5b02b73`。该 worktree 还有未提交的 Memory/AskUser/聊天改动，迁移开始时必须重新记录 `git status`、HEAD、所选文件的 diff 与哈希；不得假设当前文件仍等于本次审计版本。只从该 worktree **读取**所需前端源码与测试，不修改其源码、Git 状态或旧数据库。旧分支相对旧 `main` 同时涉及大量 `backend/` 文件，禁止整分支 merge 或将旧 `backend/app/` 复制到重建仓库。

当前重建 worktree 的 `frontend/` 与旧 `main` 相同；本轮审计时没有前端本地修改。实施时若出现新的并行改动，先按路径归属保护它们。Batch14 的 `scripts/check.py --batch Batch14` 尚未注册；计划中的门禁命令只有注册 required files/tests 后才能作为实际验收执行。

## 1. 文件归属与选择性复用

| 目标文件/区域 | 职责与来源决策 |
|---|---|
| `frontend/package.json`、`pnpm-lock.yaml`、`vitest.config.ts`、`playwright*.ts`、`frontend/e2e/fixtures.ts` | 从旧前端引入测试设施与必要依赖；fixture 改为新 API/SSE，旧 `e2e/start-backend.mjs` 的旧 FastAPI smoke 不作新后端证据 |
| `frontend/src/components/chat/`、`features/ChatNavigation/`、`features/MobileNavigation/`、`features/Settings/`、`app/APPLayout.tsx` | 选择性移植布局、键盘、焦点、响应式交互和纯展示；不复制旧请求入口或假定真实 Memory/AskUser 可用 |
| `frontend/src/services/` 与 `frontend/src/types/` | 按 `/api/v2` 重新定义 Auth、Catalog、Library、Progress、Plan、Calendar、Activity、Settings、Agent 客户端与类型；旧 collection/subject/schedule DTO 不进入目标类型 |
| `frontend/src/lib/fetcher.ts`、`hooks/useChatStreaming.ts`、`hooks/useChatHistory.ts`、`stores/useChatStore.ts` | 抽取 SSE 去重、竞态和 UI 状态测试思路；以 `session_id/run_id/EventEnvelope` 和新 Agent API 重写传输及历史映射 |
| `backend/src/harness_application/api/{sessions,runs,events,approvals}.py` 及装配入口 | 实现 Cookie 身份到受信 ExecutionContext 的映射、异步 Run 接纳、授权 Session/Transcript 查询与安全 SSE；不向浏览器暴露 loopback Host 管理凭据 |
| `frontend/src/features/Memory/`、`features/AskUser/` | 暂保留明确的 demo/unavailable 或纯组件测试；真实入口等对应 Personal/AskUser 服务契约与验收，不接旧 Mock 为生产路径 |

## 2. 按结果交付的工作包

### F0：固定迁移输入与合同 Fixture

- [x] 记录两个 worktree 的 `git status --short --branch`、HEAD 和旧前端所选文件清单。把旧 worktree 未提交改动与已提交前端功能分别列明；旧 QA 报告只作历史证据。
- [x] 为 `frontend-protocol/1.0` 建立 Agent 请求/响应、安全事件、错误体 Fixture；对既有业务 API 使用 Service Contract 和真实响应样本，不复制旧 DTO。
- [x] 在 `backend/tests/harness/contracts/` 建立浏览器 Agent 合同测试，在 `backend/tests/harness/security/` 建立身份、会话归属与事件泄漏测试的失败用例。若异步接纳与当前 `SessionService.run` 冲突，先修订 Contract，再实现。

**完成标准：** 旧源码边界与新接口状态可审计；新增 Agent 路由均明确标为待实现，Fixture 不假装实际网络联调。

### F1：移植独立 UI 与前端测试设施

- [x] 引入旧前端 Vitest/Playwright 配置和锁定依赖；移植导航、设置、聊天 Composer、消息/步骤展示与响应式 CSS。优先保留稳定的用户交互断言，不把旧 `/api/v1` fixture 当目标协议。
- [x] 对桌面 1440×900、平板 768×1024、手机 390×844 跑键盘、发送/停止按钮、历史抽屉、错误/加载状态和无横向溢出测试；用 Mock 验证视觉与状态，不声明新后端联通。

**完成标准：** `pnpm --dir frontend lint`、`typecheck`、`test`、`build` 和所选 Mock E2E 全部有退出码；UI 不依赖旧后端启动器。

### F2：Auth 与业务 API 直迁

- [x] 在同源 `/api/v2` 客户端中处理 Cookie Session、`GET /me`、本地 setup/login/logout 和经验证的远端身份；移除用户名即登录、`localStorage` bearer 和硬编码 `localhost:8000`。写请求按服务契约携带 `Idempotency-Key`，代理保持精确 Host/Origin；实际验证 CSRF，而不是仅检查 rewrite 配置。远端浏览器经 loopback 代理时必须被拒绝调用本地 setup/session，不能让代理地址冒充本地客户端。
- [x] 将搜索/媒体详情、Library、Progress、Plan、Calendar、Activity、Settings、账户快照与本地 Merge 的页面请求换为新 DTO。保留 `media_id`、外部来源三元组与不同进度单位的区别；删除旧 schedule/collection/subject 请求路径，不增加长期转换层。
- [x] 以合成账户和隔离 SQLite 先跑浏览器 Auth 与主要媒体读写；同一合同随后在隔离 PostgreSQL 重跑。真实旧快照不参与此联调。

**完成标准：** 浏览器没有旧 `/api/v1` 业务请求；Cookie、Origin/Host、CSRF、身份隔离、幂等和 SQLite/PostgreSQL 业务流程有实际证据。

### F3：Agent Application API 与前端聊天

- [ ] 后端按协议实现 Session 列表/分页 Transcript、异步 Run 接纳、Run 状态、cancel/approve/resume 与安全 SSE。Session owner 持久提供列表的 `created_at`，不得由 UI 补造。Application 从当前业务会话构造受信 actor/subject/delegation；SessionService/Runtime 继续拥有会话归属和 Run 状态。先用 Fake Model/Tool/Memory 测试，禁止收费模型、真实用户数据和生产写入。
- [ ] 前端实现新的 `agent` client 和 SSE parser；以 `client_request_id`、`run_id` 与 durable sequence 管理发送、恢复、去重、缺口补拉及终态。页面刷新后从 Transcript/Run status 重建视图；断线只重连 GET events，不再次 POST Run。
- [ ] 旧 `fetcher.ts` 与聊天 store 中的 `/api/v1/chat`、`thread_id`、Bearer、旧 event 名称和旧 history 请求逐项替换；旧 Session 重命名/删除控件在服务端无契约时隐藏或禁用。对不同登录主体切换、迟到帧、重复发送、取消、审批、unknown outcome 等写有界测试。审批/Agent 写能力在后端门禁通过前关闭。

**完成标准：** 真实隔离后端 + Fake Model 的浏览器 chat/history/cancel/approval/resume/reconnect 通过；reasoning/secret canary 不进入 SSE、DOM、Trace；HTTP 断线不重复创建 Run 或投递工具。

### F4：Personal 与 AskUser 的开放判定

- [ ] Memory 页面可保留清楚标识的 demo/unavailable 视图；真实读取、纠正、遗忘、学习开关只有在 Personal 对应工作包提供 HTTP/MCP 契约、服务授权和测试后才接入。不得把 Personal-P1 的数据库合同当作浏览器 API。
- [ ] AskUser 组件与 Mock 测试可迁移；只有服务端定义版本化问题事件、答案提交、运行续接、幂等、恢复和撤销规则且通过合同/安全测试后才开放真实入口。旧 `ask_user.mock` 不作为生产 SSE 事件。

**完成标准：** 未实现功能不会显示为已连通；若本轮未实现后端，报告为 NOT RUN/不可用，不阻断已明确范围内的业务 UI 合成联调，也不冒充完整 Personal 闭环。

### F5：统一 Review、浏览器验收与切换判定

- [ ] 注册 Batch14 所需文件/合同/安全测试到统一门禁，按计划运行 `backend/` 的 uv 锁定环境和解释器检查，随后运行 `uv run --locked python scripts/check.py --batch Batch14`。功能、合同、安全、架构依赖、构建分别记录命令、退出码、PASS/FAIL/NOT RUN。
- [ ] 用 Playwright Test 对 SQLite 和 PostgreSQL 的隔离后端分别验收 Local/Remote Auth、身份管理、主要媒体读写、Agent chat/history/approval/cancel/resume/reconnect；三视口用实际浏览器检查 Console、Network 和截图。Mock、真实隔离后端与真实外部 Provider 的证据分开记录。
- [ ] 对完整迁移 diff 和未跟踪文件做一次统一 Review；集中修复真实阻塞项并定向复验。旧端点下线与切换/回滚按原 Batch14–16 计划另留证；未指定真实旧快照时须记录 Owner 的不导入决定，不能声称历史数据已迁移。

**完成标准：** Batch14 报告只按实际门禁与浏览器结果判定；G3 仍须 Batch15–16 和全部适用证据，不因前端组件移植成功而提前通过。

## 3. 执行次序与最小联调里程碑

`F0 → F1 → F2` 可先得到**业务前端合成联调**；`F3` 需要 Agent Application API 与相应 G1/G2 安全边界；`F4` 的真实 Personal/AskUser 入口等待各自服务合同；`F5` 汇总 Batch14。每个工作包只做必要定向验证，全部完成后统一 Review。旧 worktree 始终只读，目标代码仅写当前重建 worktree。

首个可审查里程碑是：本地 Cookie 登录、`GET /api/v2/me`、搜索、Library/Progress 与 Calendar 在新前端和隔离 SQLite 上跑通；报告明确 Agent、Personal 与 PostgreSQL 尚未执行的项。随后补 PostgreSQL 与 Agent 全链，不把“开始联调”误报为 Batch14 PASS。没有用户明确要求时，本计划本身不触发代码迁移、Git commit、主分支合并或生产切换。
