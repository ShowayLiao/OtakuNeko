# Harness Core 身份绑定安全验收

日期：2026-11-05
范围：Harness Core actor / authorization subject / delegation 绑定的实现与离线验收；不属于 Batch11-E，也未执行 Batch11-E。

## 规范依据

- `ARCHITECTURE.md`：服务端构造可信身份；Runtime 独占 Run 状态转换；工具调用必须经过统一执行控制；业务服务仍验证资源 ACL。
- `CONTRACTS.md` A.9：身份区分 actor、授权 subject 与 delegation；Run、Approval、ToolInvocation 和幂等语义绑定可信身份。
- `docs/adr/ADR-0001.md`：Core 保持独立、依赖由外向内。
- `docs/adr/ADR-0016-delegated-session-access-and-owner-cancellation.md`：委托读取需有效 grant 与 `session:read`；直接用户 subject 可取消委托 Run，unknown 事实不被取消命令改写。
- `docs/migration/MIGRATION.md`：本项作为 Harness Core 安全补齐验证，不改写既有 Batch 报告或迁移状态。

## 实现与验收

- 身份规则集中在 `backend/src/harness_core/contracts/identity.py`：普通用户默认以本人为 subject；无用户 subject 的 system 操作可不带 delegation；任何代表用户的 actor 都必须同时带 subject 与 delegation。
- `AuthenticatedIdentity` 构造 `CommandActor` 与 `ExecutionContext`；RunRequest、模型输出和工具参数不能设置可信身份字段。
- Admission owner 与恢复请求指纹绑定完整身份 tuple（含 tenant/session）；ToolInvocation、ApprovalRequest、取消命令及 Runtime reconciliation 核对 principal id/kind、authorization subject、delegation 和其对应的 tenant/session。幂等键绑定 actor/subject/delegation、tenant 与 invocation id。Approval 只允许对应的直接用户 subject 决定。
- SQLite Journal 升到 schema v4；v3→v4 为旧 user owner 回填本人 subject。迁移回归从已有 admission/owner 数据升级并确认数据保留。
- ToolExecutor 在外部工具执行与 reconciliation 查询前核验 delegation；缺 verifier、grant 已失效或 grant 与 subject 不符时 fail closed。Fake Tool 仍独立核对资源 ACL。
- SessionService 在委托 Run 准入、恢复、核对和 Session 读取前复验 delegation；原始 Transcript、Run 列表/事件及模型历史需 `session:read`，写权限委托的模型上下文不含既有会话历史。
- 直接用户 subject 可取消其委托 Run，包括 `waiting_reconciliation`；取消释放活动槽位，Journal 中原 `UNKNOWN_OUTCOME` 结果仍保留，不自动重投或声称已核对。
- 端到端测试走真实 SessionService、Harness Runtime、Approval、Executor、SQLite Journal 与 transcript；覆盖审批后重启恢复、actor/subject/grant 篡改、无 subject delegation、revoked/mismatched grant 和资源 ACL。

| 验收项 | 结果 | 证据 |
|---|---|---|
| 身份字段规则与不可信输入隔离 | PASS | 合同校验与安全回归；Runtime/工具参数保留字段检查 |
| Invocation、Approval、幂等键绑定完整身份 | PASS | 合同往返、身份指纹与端到端 SQLite 测试 |
| 错误 subject、grant 或 Approval 被拒绝 | PASS | 新增身份安全测试 |
| Approval 暂停后重启并以同一身份恢复 | PASS | SQLite Journal/transcript 端到端测试 |
| 委托 Session 读取与模型历史按 grant/scope 隔离 | PASS | 已撤销 grant 的读取与恢复被拒绝；只有写 scope 的 Run 不接收既有历史 |
| 用户 subject 可取消委托的待核对 Run | PASS | `UNKNOWN_OUTCOME` 保留、活动槽位释放，同一 Session 可再次创建 Run |
| 业务资源 ACL 仍由工具服务核验 | PASS（Fake Tool） | subject ACL 写入工具测试 |
| 已填充 Journal owner/admission 升级后保留 | PASS | SQLite v2→v4 迁移回归 |

## 验证记录

执行目录均为 `backend/`。Python 来自 `backend/.venv/Scripts/python.exe`。

| 命令 | 退出码 | 结果 |
|---|---:|---|
| `uv sync --locked` | 0 | 锁定依赖同步成功 |
| `uv run --locked python -c "import sys; print(sys.executable)"` | 0 | 指向 `backend/.venv/Scripts/python.exe` |
| `uv run --locked python -m pytest -q -p no:cacheprovider --basetemp .artifacts/identity-review-unknown2 tests/harness/security/test_identity_binding.py` | 0 | 8 passed；含撤销后读取/恢复拒绝、写权限历史隔离、unknown 取消及槽位释放 |
| `uv run --locked python scripts/check.py --batch Batch10` | 0 | 当前 `scripts/batches.json` 中最高累计 Harness gate；473 passed、2 个既有 schema-less skip；Ruff、format、mypy、必需测试执行检查、wheel build、无索引安装与仓库外导入均 PASS |
| `git diff --check` | 0 | 无空白错误 |

首次累计门禁退出码为 1，发现旧契约 fixture 尚未包含新增身份字段、Ruff 格式问题及拒绝错误文本断言差异；修复后再次执行同一命令，最终门禁全部通过。迁移定向测试首次因内存 SQLite 测试准备未提交事务而退出码为 1，修正 setup 后 24 项相关测试通过。

## 边界与后续

- 当前仓库提供 `DelegationVerifier` Port；验收使用 Fake verifier 检查有效 grant、subject 不匹配与撤销。生产身份服务的 verifier adapter 尚未接入；delegated 操作在未配置 verifier 时会拒绝执行。
- 被撤销 grant 的原 actor 不能自动核对 unknown outcome；直接用户可取消并释放 Session 槽位，但取消不确认外部效果。真实效果的后续核对需要独立的可信授权流程。
- ACL 验收使用 Fake Tool；实际 OtakuNeko 业务服务 ACL 与生产身份提供方不在本项验证范围内。因此本报告通过的是 Harness Core 身份绑定门禁，不声称生产 Auth/Service delegation 已完整接入。
- `Batch10` 只作为当前可用的累计验证入口，不表示本次实施了 Batch10。保留了既有用户对 `ARCHITECTURE.md` 的修改及未跟踪计划文件；未提交。
