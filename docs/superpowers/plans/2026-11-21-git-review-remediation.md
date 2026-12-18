# Git 审查剩余问题修复与提交计划

> 执行复核（2026-11-21）：本计划初始状态记录已被 [执行报告](../../reports/Git-Review-Remediation-2026-11-21.md) 更新。MCP、BYOK、Session/Personal、Bangumi、前端离线验收和续接 endpoint/model identity 校验已完成。Runtime evidence 经核对为不含 reasoning/continuation/raw provider body 的规范化 `ModelResponse.to_dict()`；删除它需单独做保持 Journal 恢复和 digest 的数据最小化迁移，列为非阻塞后续增强。

目标是在当前 `refactor/backend-harness-rebuild` 分支完成审查修复，保持旧客户端和已持久化记录可用，并为每个提交附上离线验收证据。本计划以 `56f693d` 和 2026-11-21 工作树为基线。

## 当前状态

- 已提交 `1321841` pnpm 缓存忽略、`428d263` AskUser Journal 基础、`d848132` Compose 原业务卷、`56f693d` OpenAI 默认地址。前端删除锁和按浏览器目标解析 DeepSeek 能力的实现已在工作树，仍需随各自功能提交及回归。
- 本轮 `uv sync --locked` 通过，解释器位于 `backend/.venv`。8 个测试文件合计 33 通过、3 失败，退出码 1。失败为 MCP 四工具目录不匹配及两处 Browser Agent 能力集合缺少 AskUser 的测试预期。AskUser Runtime、模型注入、旧库迁移和旧 ExecutionContext 合同在本轮定向范围通过。
- 上一次完整后端测试为 1286 通过、18 失败、24 跳过。之后工作树有变动，需在最终版本重跑全量。上一次前端全量失败涉及 DataSettings 与 merge-preview URL，当前状态需复跑确认。
- 当前暂存区为空。工作树含功能、协议、测试、报告以及未跟踪的 `backend/debug_*.py`。后续提交按具名路径和 diff 块暂存，开发调试脚本留在暂存区外。

基线为 [架构](../../../ARCHITECTURE.md)、[契约](../../../CONTRACTS.md)、[ADR-0001](../../adr/ADR-0001.md) 和 [迁移入口](../../migration/MIGRATION.md)。涉及 [BYOK](../../adr/ADR-0011-frontend-held-credentials-byok.md)、[Reasoning](../../adr/ADR-0020-provider-reasoning-continuation.md)、[AskUser](../../adr/ADR-0021-ask-user-interaction.md)、[MCP](../../compatibility/mcp-contract.md)、[前端协议](../../compatibility/frontend-protocol.md) 及 [前端工作规则](../../../frontend/AGENTS.md)。

## 1. 恢复 MCP 工具目录兼容性（P1）

- [ ] 检查 `backend/src/otakuneko_backend/mcp/server.py` 的装配入口。默认 Business MCP 目录恢复原四项，Personal Memory 以显式配置的独立目录开放。为各目录使用明确的资源 URL 和认证 audience。同步 `docs/compatibility/mcp-contract.md` 和 `docs/runbooks/mcp.md`，保留客户端 `harness_adapters/business/client.py` 的严格集合与 schema 校验。
- [ ] 在合成 DB 上验证默认目录恰为四项，原 Harness Host 四项均成功。验证通过显式 Personal 配置后才有 search 和 expand，且无所需授权时按原契约拒绝。
- [ ] 运行 `tests/backend/integration/test_mcp_client_fixture.py`、`tests/backend/integration/test_mcp_server.py`、`tests/harness/integration/test_batch12_mcp_host_fixture.py`。提交 `fix(mcp): preserve the business tool catalog`。

## 2. 护住浏览器模型出站边界（P1）

- [ ] 更新 ADR-0011 的目标选择约定。让 `backend/src/otakuneko_backend/config.py` 和 `agent_http_api.py` 在发送凭据前解析并校验同一份由服务端配置的目标目录。目录固定公开 Provider 的 HTTPS 目标，本地模型通过管理员显式登记。连接检查、Run、Resume、标题生成、AskUser 恢复共用该策略。保持 BYOK 凭据的短生命周期和安全错误映射。
- [ ] 在合成 HTTP transport 上验证已登记目标可用，未登记目标在出站前被拒，重定向不会改变目标。测试覆盖每个入口以及多个并发 Run 的目标和凭据隔离。
- [ ] 运行 `tests/backend/integration/test_browser_agent_byok.py`、`tests/backend/integration/test_http_agent_api.py`、`tests/backend/unit/test_model_targets.py`、`tests/backend/unit/test_model_probe.py`。提交 `fix(agent): enforce trusted model targets`。

## 3. 完成推理续接与 Run 终态（P1/P2）

- [ ] 核对 `backend/src/harness_core/runtime/engine.py`、`harness_adapters/state/{sqlite,inmemory}.py` 和 ADR-0020。流式模型完成的崩溃恢复证据只在待应用阶段保存私有原文。完成提交后在同一事务清理对应的临时证据。私有续接表保留最新一条。若现有编码把证据纳入事实 digest，先设计保持事实序列、CAS、重放和旧库可读性的增量迁移。恢复时不得重新调用已提交的模型或工具。
- [ ] 使用受信的 Provider、模型、协议和有效思考模式决定回放。模型切换或禁用思考时退化为普通历史并按契约记录安全标记。验证 `harness_host/model_injection.py` 已有的按目标解析能力能覆盖实际浏览器工具轮。空白最终响应遵循终态契约，避免为其创建无效的 assistant 上下文消息。
- [ ] 使用两个合成模型轮次检查旧原文在已应用 fact 中消失，验证崩溃窗口仍可恢复。补足跨模型、禁用思考、空最终响应和 Browser DeepSeek 工具轮用例。
- [ ] 运行 `tests/harness/integration/test_provider_continuation_journal.py`、`test_reasoning_history_replay.py`、`test_core_v2_reasoning_flow.py`、`test_model_injection.py` 和浏览器 BYOK 集成用例。提交 `fix(runtime): scope and retire provider continuations`。

## 4. 保护会话删除与 Personal 检索（P2）

- [ ] 在 `backend/src/harness_application/sessions/service.py` 的同一会话互斥边界内做活动准入检查和删除。明确覆盖 `reserved`、`user_recorded` 以及已经有非终态 RunState 的情况。为 `sqlite_transcript.py` 的源失效与删除保留可消费的 tombstone，使旧来源在消费者追上前也不能再通过读取校验。
- [ ] 在 `backend/src/harness_adapters/memory/personal_client.py` 将 Session 权限拒绝转换为 Personal 的既有拒绝语义。在 `otakuneko_personal/retrieval.py` 和 `otakuneko_personal_infrastructure/repository.py` 中让 L1 在分页前应用可下推的筛选，对需逐条验证的来源使用有界分页。L2 通过授权来源的关键词命中映射到证据引用，保留入库摘要及 liveness 校验。会话关键词搜索返回命中位置附近的原文片段。
- [ ] 验证准入与删除竞态、撤销、删除后旧引用、失效事件重放、实际 ingest 后的 L2 检索，以及有效 L1 位于旧记录之后的场景。运行 `tests/backend/integration/test_memory_search_expand.py`、`tests/backend/contracts/test_memory_retrieval.py`、`tests/harness/integration/test_agent_api_sessions.py` 和 `test_batch202_session_admission.py`。按 Session 生命周期与 Personal 检索拆成两笔提交。

## 5. 约束 Bangumi 响应并验证能力投影（P2）

- [ ] 在 `backend/src/otakuneko_backend/bangumi_agent_tools.py` 复用有界流式读取，使 API、评论和评价都在累计响应超过上限时终止读取。使用合成 transport 验证正常大小、超限与资源关闭。核对工具 schema 对调用方公开必填字段和受支持过滤条件。
- [ ] 按 ADR-0021 核对 Browser Profile、scope、工具定义投影和 AskUser 恢复入口。两处失败的能力集合测试应明确覆盖 AskUser，并继续校验原有工具与权限。运行 `tests/backend/unit/test_bangumi_agent_tools.py`、`tests/backend/integration/test_browser_agent_bangumi_tools.py`、`test_browser_agent_tools.py` 和 `tests/harness/integration/test_ask_user.py`。按 Bangumi 修复与 AskUser 集成分别提交。

## 6. 完成前端离线验收（P2）

- [ ] 让 `frontend/e2e/support/agent_fake_server.py` 注入可预测的标题实现，更新 `frontend/e2e/{agent.fake,f1-ui.mock}.spec.ts`，从空会话进入首次发送并对标题路由显式断言。覆盖刷新恢复、模型选择、凭据轮换、AskUser 回答和删除锁。检查旧的 OpenAI 本地配置缺少 endpoint 时仍可使用默认目标。
- [ ] 对照当前配置重跑 DataSettings 与 merge-preview 用例。若仍失败，按实际界面和 API 契约修正实现或断言，保留行为覆盖。标题生成应沿用同轮合法内容，避免并发重复调用和覆盖已有标题。
- [ ] 从 `frontend/` 运行 `pnpm.cmd exec vitest run`、`pnpm.cmd typecheck` 与 `pnpm.cmd exec playwright test --project=fake-backend e2e/agent.fake.spec.ts`。浏览器套件仅使用合成模型。提交前端修复和配套测试。

## 7. 对提交内容验收（发布前必做）

- [ ] 从 `backend/` 按仓库约定运行 `uv sync --locked`，核对 `sys.executable`，以每轮独立的 `.artifacts` 临时目录执行 `uv run --locked python -m pytest tests/backend tests/harness`。复跑 `uv run --locked python -m ruff check src tests` 和 `uv run --locked python -m mypy src`。通过相关架构依赖、身份隔离和协议测试后，记录实际退出码、失败与跳过理由。
- [ ] 用合成 Compose 项目校验原 `business-data:/data` 挂载名以及原路径在升级后可见。Docker 可用时验证镜像启动和合成业务库升级。真实 Provider、真实 PostgreSQL 与已知旧库须按各自授权和环境记录验收。
- [ ] 每笔提交前核对 `git diff --cached --check` 和具名文件。最终在干净检出中验证完整提交链能启动和运行门禁。此前基础提交包含依赖于后续工作树的文件，独立验收以可构建的提交组为单位。更新相关 `docs/reports/` 的实际命令、退出码和 PASS、FAIL、NOT RUN，复核未暂存内容归属。
