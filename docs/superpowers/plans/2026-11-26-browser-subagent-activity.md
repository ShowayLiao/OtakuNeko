# 浏览器聊天显示 Subagent 调用实施计划

> 设计和实施草案。按下列复选框顺序执行，每个任务用定向回归确认结果。验收状态以执行后写入的仓库报告为准。

## 目标与交付

父 Agent 发起一次受控委派后，在当前助手消息的活动时间线即时显示「正在调用子 Agent · 资料整理」。子 Run 返回后，同一行切换到「已完成」「未完成」「已取消」或「已超时」。刷新、断线重连、切换会话再返回时，活动行从同一父 Run 的已提交事件恢复。没有委派事件的历史消息维持原有展示。

首版使用单个可信「资料整理」Profile，处理父 Agent 显式提供的内容。子 Agent 可以完成整理和归纳，父 Agent 继续生成面向用户的最终答复。启用范围按已有服务端 `agent_budget_mode=bounded` 控制，适用普通浏览器聊天入口，沿用部署已有的累计额度配置。默认 `unbounded` 部署仍可回放历史委派。子 Profile 一层深度，空工具与来源授权，限一次模型调用、零工具调用、两个 Step、30 秒，输出为文本。生效额度还受父剩余额度约束。名称由前端基于可信 Profile ID 映射，通用名称为「子 Agent」。

## 现状与规范

- Core-P3 实现了 Journal-first 的 `ChildRunIntent`、父 `waiting_child`、终态 Observation、父子取消传播与恢复。Runtime 已把 `child.run.requested` 和 `child.run.completed` 提交到**父 Run** 的 Journal，浏览器现有鉴权 SSE 逐页读取这些事件。[Core-P3 报告](../../reports/Core-P3.md) · [父 Run 事件构造](../../../backend/src/harness_core/runtime/engine.py#L4034) · [HTTP 事件流](../../../backend/src/otakuneko_backend/agent_http_api.py#L356)
- 浏览器组装当前 Profile 配置没有启用委派，HTTP 将 `waiting_child` 投影为 `running`。SSE 客户端接受字符串事件类型，活动 reducer 还缺少这两种事件的投影。[浏览器装配](../../../backend/src/otakuneko_backend/browser_agent.py#L590) · [HTTP 状态投影](../../../backend/src/otakuneko_backend/agent_http_api.py#L224) · [活动 reducer](../../../frontend/src/lib/activityTimeline.ts#L425)
- 基线 [ARCHITECTURE.md](../../../ARCHITECTURE.md)、[CONTRACTS.md](../../../CONTRACTS.md) §1.6、§8.5、§8.7–8.8、§12、[ADR-0001](../../adr/ADR-0001.md)、[迁移入口](../../migration/MIGRATION.md)、[Batch14](2026-10-28-harness-rebuild-batch01-16.md#batch14--前端直接迁移新-api-与完整读写验收)。相关决策和协议见 [ADR-0019](../../adr/ADR-0019-unified-runtime-task-query-and-context.md)、[ADR-0022](../../adr/ADR-0022-run-execution-ownership-and-recovery.md)、[浏览器 API/SSE](../../compatibility/frontend-protocol.md)、[前端仓库规则](../../../frontend/AGENTS.md)。

## 事件与 UI 规则

| 父 Run 已提交事实 | 客户端处理 | 用户所见 |
|---|---|---|
| `child.run.requested` | 以 `child_run_id` 生成活动 ID，保留父 Run 的 sequence 和可信 Profile 映射名称 | 正在调用子 Agent · 资料整理 |
| `child.run.completed`，`status=succeeded` | 更新同一活动行，保留首次出现的排序 | 已完成 |
| `child.run.completed`，`status=failed / cancelled / timed_out` | 映射现有 `error / cancelled / timeout`，只展示固定文案 | 未完成 / 已取消 / 已超时 |
| 本地只有 requested，父 Run 已终止且本次回放完成 | 停止旋转，显示「状态未确认」。若随后取得 completed，以子终态为准 | 状态未确认 |

- 活动行从委派意图提交开始显示。此文案涵盖派发、运行和恢复等待，具体子模型计算进度保持未知。父答复继续生成时保留已结束的活动行。
- 关联身份来自父 Run SSE 包络和 payload 的 `child_run_id`，前端继续按父 Run 隔离活动缓存。重复 requested 或较旧帧只可补齐已知字段，已结束的行保持终态。只有 completed 的增量窗口也能建立同一条已结束活动行。
- 活动投影只消费 `durable_fact`，对缺失 child ID、非法终态或无效 payload 安全忽略。显示名称用本地固定文案，活动详情只使用协议列明的安全字段。子输入、子输出、内部 prompt、模型 reasoning 和凭据不进入公开事件。
- 网络中断期间保留最后确认的活动，沿用现有重连行为。以同一父 Run 的游标追帧；全新页面从 sequence 0 重建。父 Run 成功本身无法确认子 Run 成功。

## 文件与职责

| 文件 | 任务 |
|---|---|
| `docs/compatibility/frontend-protocol.md` | 冻结已存在的两种父 SSE 事件及其安全字段、排序和回放语义 |
| `backend/src/otakuneko_backend/browser_agent.py`、`backend/src/harness_application/profiles.py` | 注册可信子 Profile 和两版父 Profile，保留显式版本查询，按 bounded 配置选取新 Run 的默认版本 |
| `backend/tests/backend/integration/test_browser_agent_subagent.py`（新增）、`backend/tests/harness/contracts/test_profile_and_child_run.py` | 验证真实 HTTP 装配、授权、SSE 及精确 Profile 版本查询 |
| `frontend/src/lib/activityTimeline.ts`、`frontend/src/lib/activityTimeline.test.ts` | 活动 reducer、身份、状态、汇总和重放测试 |
| `frontend/src/components/chat/ActivityTimeline.tsx`、`ActivityItem.tsx`、`ActivityTimeline.test.tsx` | 复用活动组件，添加子 Agent 文案、图标和计数，验证展开、进行中与终态 |
| `frontend/e2e/support/agent_fake_server.py`、`frontend/e2e/agent.fake.spec.ts` | 真实 SSE 驱动的浏览器等待、刷新、断线和完成验证 |
| `docs/reports/Browser-Subagent-Activity.md`（实施时创建） | 记录实际命令、退出码、PASS/FAIL/NOT RUN 和发现的限制 |

## 实施顺序

### 1. 确认浏览器使用的事件契约

- [ ] 在浏览器协议 §3 补充两种现有 `EventEnvelope`。记录共同字段 `intent_id`、`child_run_id`、`profile_id`、`profile_version`，以及 completed 的 `status`、`safe_error_code`。按既有事件名、SSE ID、授权和回放规则处理。
- [ ] 在新 HTTP 集成用例中检查事件字段白名单、父 Run ID、两事件共享 child ID、序号递增、按 requested sequence 补拉 completed，及其他 owner/tenant 无法订阅。给子输入放置独特测试标记，断言标记与子输出不出现在子活动事件中。

### 2. 让普通浏览器聊天实际派发子 Run

- [ ] 用 Scripted Fake Model 编写先失败的测试。通过 `POST /api/v2/agent/sessions/{session_id}/runs` 启动对话。Fake 从实际模型请求的工具定义确认委派已可用，生成一次 `harness.delegate / start_child`。用同步屏障挂起子模型，先从父 SSE 读到 requested；释放后依次核对子终态、父模型收到结构化 Observation、父最终消息正常写入 Transcript。
- [ ] 复用浏览器当前 Runtime 和 `ProfileRegistry`。保留 `harness-browser-v1@1` 的现有定义，两种配置都注册同 ID 的 `@2` 和子 Profile，确保已经固定版本的 Run 可以查到对应定义。`@2` 固定使用现有 bounded 父预算模板 `12/20/24`，通过 `ProfileRegistry.register(profile, make_current=...)` 仅在 bounded 模式设为当前版本，默认参数保持现有注册行为。浏览器请求继续传同一个 Profile ID，避免改变已有请求的幂等摘要。`@2` 在 `ChildDelegationPolicy.allowed_profiles` 中只允许 `browser.subagent.summarize@1`，采用上述 budget、duration 和 depth，空 capability/source allowlist。新子 Profile 也使用空 capability/source allowlist。父 Profile 指令可提示模型在确有整理任务时委派。服务端继续负责检查 Profile、派生权限和预算。
- [ ] 验证默认模式不向新 Run 提供委派能力，同配置升级后已接纳的 `@1` Run 仍可恢复。切回默认模式时新准入选择 `@1`，已接纳的 `@2` Run 仍按固定 Profile 与已提交预算恢复，旧请求重放不新建 Run。增加 Registry 合同用例，验证非当前版本仍可按精确引用解析。用取消父 Run 和无权限订阅用例覆盖真实浏览器 API，复跑现有子 Run 恢复与作用域测试。

### 3. 接入聊天活动时间线

- [ ] 在 reducer 的事件映射上新增 `subagent` 活动类型，根据上述表识别 requested/completed。所有活动身份使用 `child_run_id`，沿用 durable gate 与合并路径。测试快速完成、重复事件、完成后收到旧请求、只有 completed、非法 payload 及 Run 隔离。
- [ ] 在现有 `ActivityItem` 加入固定名称、状态样式和可读标签。在 `ActivityTimeline` 汇总中计入子 Agent，进行中优先显示「正在调用子 Agent」。加载历史或重连时复用聊天页现有的事件恢复路径。若用例发现活动恢复的游标跳过历史，只修复这个父 Run 的活动重建路径。
- [ ] 对父 Run 已终止但缺少子终态的子活动单独处理，使用「状态未确认」。保留已确认子终态。渲染测试覆盖这两个场景，并检查父最终答复可以与子活动一同显示。

### 4. 离线端到端验收

- [ ] 给 Playwright Fake 服务增加一个受控子 Profile 和可继续执行的子模型场景。测试通过同源真实聊天发送一次请求，等待活动显示后刷新页面。确认同一 Run 恢复同一活动行。释放子模型，确认状态收敛、父答复可见，且恢复期间未再次 POST 创建 Run。
- [ ] 增加断开并续接父 SSE、已结束会话回放和活动状态随会话切换隔离的断言。使用已有浏览器项目检查桌面与窄屏的活动行展开、可读性和滚动。
- [ ] 记录后端合同、安全和架构检查，及前端测试和浏览器结果。以同一个父 Run 串起请求、活动开始、子终态和最终答复作为发布验收证据。

## 验证命令

从仓库根目录定位到 `backend/`。先同步锁定环境，再确认工作目录和解释器。

```powershell
Set-Location backend
Get-Location
uv sync --locked
uv run --locked python -c "import os, sys; print(os.getcwd()); print(sys.executable)"
uv run --locked python -m pytest tests/backend/integration/test_browser_agent_subagent.py tests/backend/integration/test_browser_agent_byok.py tests/harness/contracts/test_profile_and_child_run.py tests/harness/integration/test_child_run_recovery.py tests/harness/security/test_child_run_scope.py tests/harness/architecture/test_core_dependencies.py -q -p no:cacheprovider --basetemp .artifacts/pytest-browser-subagent
uv run --locked python -m ruff check src/otakuneko_backend/browser_agent.py src/harness_application/profiles.py tests/backend/integration/test_browser_agent_subagent.py tests/harness/contracts/test_profile_and_child_run.py
uv run --locked python -m mypy src
```

从仓库根目录运行前端检查。浏览器测试使用 Playwright 的 `fake-backend` 项目。

```powershell
pnpm --dir frontend typecheck
pnpm --dir frontend exec vitest run src/lib/activityTimeline.test.ts src/components/chat/ActivityTimeline.test.tsx src/services/agent/sse.test.ts
pnpm --dir frontend exec playwright test e2e/agent.fake.spec.ts --project=fake-backend --grep "subagent"
```

测试预期包括 `requested → completed`、`requested → cancelled`、同一父 Run 重连和重启恢复、不越权读取。脚本 Fake 与隔离 SQLite 提供可重复验收。真实模型自行选择何时委派的效果留待真实模型验收记录。
