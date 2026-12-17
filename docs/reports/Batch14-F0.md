# Batch14 F0 — 迁移输入与合同 Fixture

日期：2026-11-16

状态：**F0 完成**；新增浏览器 Agent API 仍为待实现。此报告不代表 Batch14、G2、浏览器联调或生产切换通过。

## 范围与规范

本次只执行 `docs/superpowers/plans/2026-11-16-frontend-worktree-migration.md` 第 32–36 行的 F0。F1–F5 不在本轮范围。

已核对所需基线文件真实存在并可读：

- `ARCHITECTURE.md`：§III、§IV（依赖方向、服务端可信身份、Runtime 状态所有权、安全事件投影）、§VII。
- `CONTRACTS.md`：§1.6、附录 A.3/A.4/A.9，以及安全事件与 actor/subject/delegation 绑定规则。
- `docs/adr/ADR-0001.md`：D02、D04、D06、D08、D12–D14。
- `docs/migration/MIGRATION.md`：第三阶段由 Batch14–16 直接迁移新 API；报告不能把目标设计当作实现证据。
- Batch14 执行入口：`docs/superpowers/plans/2026-10-28-harness-rebuild-batch01-16.md` §Batch14，以及本次计划 F0。

同时复核了 `docs/compatibility/frontend-protocol.md`、`service-contracts.md`、`mcp-contract.md`、`docs/migration/backend-migration.md` 和 ADR-0003、0005–0010、0012、0017–0019。适用于 F0 的边界是：旧实现只作只读行为参考；身份由服务端构造；Session/Run 归属须复验；SSE 是安全投影并以 durable sequence 恢复；真实业务字段使用 Service Contract；不复制旧 DTO；Agent 路由和真实联调状态必须明确标为待实现。

## Worktree 与来源审计

完整初始 `git status`、worktree 路径、branch/HEAD、旧 `main` merge-base、提交差异路径、所选文件 SHA-256 和所选 diff 摘要保存在 [Batch14-F0-source-manifest.json](Batch14-F0-source-manifest.json)。

- 重建 worktree：`refactor/backend-harness-rebuild`，HEAD `7e482f3b69ced877182f89e9586955481db59dcd`。审计开始时有 87 个既有脏路径，均在 backend/docs；`frontend/` 没有本地修改。它们作为并行工作保留。
- 只读来源 worktree：`feature/frontend-agent-contracts`，HEAD `5b02b73b568bd12f4914f44a988fdf1283dee2b3`；相对 `main`（`b595f03239f380aa2f534eab18022eecb78302e6`）有 173 个已提交前端路径变更（23,713 insertions / 5,294 deletions）。
- 来源 worktree 另有未提交改动：13 个已跟踪前端文件（聊天输入/消息/传输/store 与 Memory），以及 11 个未跟踪前端文件（AskUser 组件和 Mock）；另有 3 个未提交 frontend QA 报告。它们已与已提交分支差异分开记录。Memory/AskUser 按计划暂缓真实入口；聊天未提交内容保留为独立候选，不假定等于已提交版本。
- 选择了 39 个旧前端候选源码/测试/配置文件并记录当前 SHA-256、相对 `main` 的已提交 numstat、工作树未提交 numstat，以及聚合 diff 摘要哈希。具体清单见 JSON manifest。
- 旧 QA 报告只登记为历史材料；没有将其作为本 worktree 的当前 PASS 证据。来源 worktree 未被写入。
- 独立只读 Review 未发现 Critical；指出 Run 归属负例不足和创建 Session Fixture 漏 `Idempotency-Key`，两项均已补齐。修复前的定向 red 为 2 failed / 4 passed，修复后 6 passed。Review 后重新比较来源 worktree 状态与 manifest，27 项状态完全一致，确认旧 worktree 未被改动。

## F0 产物

- 审阅并修订 [frontend-protocol.md](../compatibility/frontend-protocol.md)：明确 Agent 请求体拒绝身份字段、固定错误状态/安全错误码、将 `Idempotency-Key` 与 `client_request_id` 绑定，并要求 `202` 在首个 Runtime Run 事实持久提交后返回。`SessionService.run()` 当前等待终态，后续需拆分接纳/等待边界；状态转换仍由 Runtime 独占。
- 在 `backend/tests/harness/contracts/fixtures/frontend_protocol_v1/` 建立 Agent 请求/响应、durable/ephemeral SSE 和错误响应 Fixture。安全用例覆盖未认证、跨用户 Session 与 Run、Session/Run 路径不匹配、伪造身份字段、撤销委托和 reasoning/secret canary。
- 在 `backend/tests/harness/contracts/test_frontend_protocol_v1_fixtures.py` 与 `backend/tests/harness/security/test_frontend_protocol_v1_security_vectors.py` 增加 Fixture/安全负例合同测试。所有安全向量明确标记为待 Browser Agent API 实现；它们没有发起 HTTP 请求，也不宣称端点安全已实测。
- `business-api-samples.json` 保存实际 `http_api.create_app()` 经 TestClient 在临时合成 SQLite 上返回的 `/me`、Library、Progress、Settings JSON body。样本不含 Cookie/响应头、真实用户数据或外部 Provider 调用；字段仍以 Service Contract 为准，不构成第二 DTO。

## 合同审阅发现

1. **Run 接纳语义：** 当前 `SessionService.run()` 接纳后等待完整 `RunOutcome`；不能直接满足 HTTP `202`。本次在目标 Application Contract 固定了“首个 Run 事实已提交后返回，后台继续运行”的边界。F3 必须实现拆分接口与断线不重复 POST 的测试，不在 F0 改 Core。
2. **Session 创建时间：** `SessionRef` 有 `created_at`，但 SQLite `application_sessions` 当前未持久化它。F3 实现 Session 列表前需增加持久时间戳字段/迁移；不能在列表读取时补造。
3. **业务 HTTP 投影与 Service Contract 不一致：** 当前合成响应是 endpoint DTO body，而 `service-contracts.md` §1.4 写明通用结果 envelope；时间序列化也与 §1.1 的 UTC 毫秒 `Z` 格式不一致。建议 F2 前优先让 HTTP adapter 遵守现有 Service Contract 并补回归样本；若产品决定保留当前 wire shape，则先修订 Service Contract 说明 HTTP 投影边界，再由 fixture 固定。未擅自改动已有 `http_api.py` 或并行修改中的 Service Contract。

## 验证记录

所有 Python 命令使用 `backend/` 的锁定 uv 环境。受限进程对 uv 用户缓存返回 `Access denied`，依仓库说明以授权非沙盒进程重跑。

| 命令/检查 | 结果 |
|---|---|
| `uv sync --directory backend --locked` | **PASS**, exit 0（授权非沙盒）；沙盒首次 exit 1，原因是 uv cache 权限 |
| `uv run --directory backend --locked python -c "import os,sys; print(os.getcwd()); print(sys.executable)"` | **PASS**, exit 0；cwd 为 `backend/`，解释器为 `backend/.venv/Scripts/python.exe` |
| `uv run --directory backend --locked python -m pytest --basetemp backend/.artifacts/batch14-f0-red/tmp backend/tests/harness/contracts/test_frontend_protocol_v1_fixtures.py backend/tests/harness/security/test_frontend_protocol_v1_security_vectors.py -q` | TDD red，**预期 FAIL**, exit 1，6 failed（缺 Fixture）；另有 2 条 pytest cache 权限警告 |
| `uv run --directory backend --locked python -m pytest -p no:cacheprovider --basetemp .artifacts\batch14-f0-reviewed tests\harness\contracts\test_frontend_protocol_v1_fixtures.py tests\harness\security\test_frontend_protocol_v1_security_vectors.py -q` | **PASS**, exit 0，6 passed |
| `uv run --directory backend --locked python -m ruff check tests\harness\contracts\test_frontend_protocol_v1_fixtures.py tests\harness\security\test_frontend_protocol_v1_security_vectors.py` | **PASS**, exit 0 |
| 合成 HTTP 样本捕获（临时 SQLite + TestClient，`uv run ... python -`） | **PASS**, exit 0；无外网/真实账户/真实 Provider |
| `uv run --directory backend --locked python -m pytest -p no:cacheprovider --basetemp .artifacts\batch14-f0-review-red tests\harness\contracts\test_frontend_protocol_v1_fixtures.py tests\harness\security\test_frontend_protocol_v1_security_vectors.py -q` | Review 修复 TDD red，**预期 FAIL**, exit 1，2 failed / 4 passed；失败均是新断言检测缺失 Fixture |
| Review 修复后定向 pytest 与 Ruff | **PASS**, pytest 6 passed；Ruff 通过（分别见最终复验命令） |
| `scripts/check.py --batch Batch14`、Browser E2E、F1+前端验证 | **NOT RUN**；F0 不含路由实现，Batch14 门禁尚未注册 |

## 下一步

计划顺序为 F1。开始 F2 前需解决上文 Service Contract 与当前 HTTP 投影/时间格式的差异；F3 需要持久 Session 时间戳和异步接纳边界。Batch14 整体验收与浏览器联调仍未通过。
