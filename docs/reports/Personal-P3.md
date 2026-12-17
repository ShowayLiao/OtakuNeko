# Personal-P3：Agent Proposal/Receipt 到 L0 投影

## 规范与范围

本批次遵循 [ARCHITECTURE.md](../../ARCHITECTURE.md)、[CONTRACTS.md](../../CONTRACTS.md)、[ADR-0001](../adr/ADR-0001.md)、[MIGRATION.md](../migration/MIGRATION.md)、ADR-0017/0018/0019 与 [Personal Memory v2 Contract](../contracts/personal-memory-learning-v2.md)。Memory Service 位于 Harness Core 之外；Core 仅依赖 `MemoryReader` Port。写入由服务端可信上下文、当前来源授权、类型 Schema、CAS、有效期及幂等 Receipt 约束。L0 仅投影当前有效的 L1；未分类、过期、失权及待复核记录不进入 L0。

范围限定为 Personal-P3；未进入 P4。当前来源授权器和 Personal 执行上下文权威由宿主注入，未接入时带来源写入和相应 L0 投影失败关闭。

## 变更

- 扩展 `PersonalMemoryService` 与 `PersonalRepository` 的 Proposal 写入路径，保留 SQLite/PostgreSQL 事务、CAS、版本快照和幂等 Receipt。
- 增加兴趣假设、临时便签领域类型、来源授权复核、只读 L0 重建及投影读取所需的 `MemoryRepository`。
- 新增经 Harness Runtime、Tool Policy、Approval 和统一 Executor 调用的 `personal.memory.propose` Adapter，以及应用层 `PersonalMemoryProposalToolService`。模型不能提供身份、来源授权或 operation key；入口校验可信执行主体与 `personal.memory.write` scope，并要求显式 Approval。
- 将已提交 Receipt 的回放检查放在当前来源 ACL、当前 CAS 版本检查之前：在原写入成功后来源失权或版本推进时，重试仍可返回原 Receipt；同一 key 对应不同请求仍返回 `IdempotencyConflict`。
- 对确认操作遇到有效矛盾证据的情况保留原记忆内容，并将状态置为 `review_required`，避免标记为 `user_confirmed` 后进入 L0。
- 在 `MemoryChangeProposal` 边界解析并标准化 UUID Memory ID，避免 SQLite 接受、PostgreSQL UUID 列拒绝同一输入。
- 将冻结的 Tool Proposal 值归一为 JSON 兼容数据，用于稳定请求哈希与持久化。
- 增加 SQLite `0010_personal_memory_proposals.sql` 和 PostgreSQL `0009_personal_memory_proposals.sql`；独立 P3 门禁检查测试、架构依赖、严格类型检查及业务 wheel 不包含 Harness Core。

## 验证

| 命令/检查 | 结果 |
|---|---|
| `uv sync --locked` | PASS，exit 0 |
| `uv run --locked python -c "import sys; print(sys.executable)"`（目录：`backend/`） | PASS；解释器为 `backend/.venv/Scripts/python.exe` |
| `uv run --locked python scripts/check_backend.py --work-package Personal-P3`（目录：`backend/`） | PASS，exit 0；P2 回归 31 passed、1 skipped；P3 18 passed、1 skipped |
| Personal-P3 Ruff 与格式检查 | PASS；19 个文件已格式化 |
| Personal-P3 严格 mypy | PASS；16 个源文件无问题 |
| Personal-P3 business wheel 构建与内容检查 | PASS；成功构建且不包含 Harness Core |
| PostgreSQL P3 合同测试 | NOT RUN；未配置 `OTAKUNEKO_TEST_POSTGRES_DSN` |

P3 集成测试使用 Scripted Fake Model 经过 Runtime 的等待 Approval、批准与恢复流程，最终通过 SQLite Service 写入；同时验证可信身份、scope、幂等 key 和对模型隐藏内部操作参数。

## 结果与限制

Personal-P3 的 SQLite 合同、授权边界、Tool/Runtime 集成、P1/P2 回归、类型检查和构建门禁通过。真实 PostgreSQL 验收尚未运行，不能据此声称 PostgreSQL P3 已验收。

生产宿主仍需注册该 Adapter，并注入 `PersonalExecutionContextAuthority` 与 `CurrentSourceAuthority`；当前 Runtime 集成验证使用测试组合装配，不代表生产宿主已经接通。

为解除已有工作区 `backend/src/harness_core/contracts/execution.py` 中阻断 Runtime 导入的重复关键字参数语法错误，本批次仅删除了重复的 `schema_version` 参数。该文件其余 Child Run 改动属于此前已有工作区变更，本批次未重写；工作区其他未提交改动均保留。

## 当前工作区复验（2026-11-17）

本次复验从仓库根目录用 `uv --directory` 显式指向 `backend/`；Python 命令打印确认 cwd 为 `backend/`，解释器为 `backend/.venv/Scripts/python.exe`。uv 缓存位于工作区外，沙盒首次同步和门禁命令分别因缓存访问被拒绝（exit 2 / exit 1）；按 `AGENTS.md` 对原命令进行非沙盒重跑。

| 命令/检查 | 结果 |
|---|---|
| `uv --directory 'backend' sync --locked`（非沙盒重跑） | PASS，exit 0 |
| `uv --directory 'backend' run --locked python -c "import os,sys; print(os.getcwd()); print(sys.executable)"` | PASS，exit 0；cwd 和解释器均位于 `backend/` |
| `uv --directory 'backend' run --locked python scripts/check_backend.py --work-package Personal-P3`（非沙盒重跑） | FAIL，exit 1；P2 的 31 项与 P3 的 18 项测试通过，各跳过 1 项；wheel 和 Ruff lint 通过。完整包级 format/mypy 扫描还包含未提交的 P4 `retrieval.py`，其格式检查失败，且 mypy 在两处调用报告缺少 `memory_id` 参数（第 224、244 行） |
| Personal-P3 定向 Ruff format 检查（排除 P4 `retrieval.py`） | PASS，exit 0；20 个文件已格式化 |
| Personal-P3/P1/P2 16 个目标源文件 strict mypy（排除 P4 `retrieval.py`） | PASS，exit 0；16 个文件无问题 |
| PostgreSQL P3 合同测试 | NOT RUN；未配置 `OTAKUNEKO_TEST_POSTGRES_DSN`，当前环境没有可用 PostgreSQL 服务 |

本次复验未修改 P4 文件或其他既有工作区改动。SQLite 测试结果不替代 PostgreSQL 合同验收。

## 当前工作区复验（2026-11-18）

复验继续使用锁定的 `backend/.venv`。沙盒无法访问现有 uv 缓存；按仓库流程以非沙盒方式重跑相同命令。修正 P2/P3 门禁的 Python 文件清单后，Ruff 与 mypy 不再扫描 P4 的 `retrieval.py` 等未登记文件。新增门禁范围回归测试，确认 P2/P3 只检查各自登记的文件；P3 PostgreSQL 合同也补入幂等内容冲突和过期记忆投影断言。

| 命令/检查 | 退出码 | 结果 |
|---|---:|---|
| 沙盒 `uv --directory 'backend' sync --locked` | 1 | FAIL；uv 缓存访问被拒绝 |
| 同步命令非沙盒重跑 | 0 | PASS；依赖锁定环境已同步 |
| 沙盒 `uv --directory 'backend' run --locked python -c "import os,sys; print(os.getcwd()); print(sys.executable)"` | 1 | FAIL；相同 uv 缓存权限错误 |
| 解释器检查非沙盒重跑 | 0 | PASS；cwd 为 `backend/`，解释器为 `backend/.venv/Scripts/python.exe` |
| Personal gate 范围测试 TDD RED（实现 gate 配置前） | 1 | PASS（预期失败）；断言门禁尚无工作包专属 Python 文件清单 |
| Personal gate 范围测试 TDD GREEN | 0 | PASS；1 passed |
| 首次完整 P3 门禁非沙盒运行 | 1 | FAIL；Ruff format 报 helper 格式，必需范围测试未加入 pytest 参数；修复后重跑 |
| 最终 `uv --directory 'backend' run --locked python scripts/check_backend.py --work-package Personal-P3` 非沙盒运行 | 0 | PASS；P2 31 passed、1 skipped；P3 19 passed、1 skipped；Ruff、格式、严格 mypy、业务 wheel 与必需用例通过 |
| PostgreSQL P3 合同（含幂等冲突与到期投影断言） | — | NOT RUN；`OTAKUNEKO_TEST_POSTGRES_DSN` 未配置，不能用 SQLite/mock 替代 |

本地 Personal-P3 门禁通过，SQLite 合同和安全行为有实际测试证据。双数据库验收仍不完整：PostgreSQL CAS/幂等/冲突/过期用例已登记并纳入测试，但本次未执行。此前 2026-11-17 因整包检查误扫 P4 文件而失败的门禁，已由本次工作包范围修正消除；P4 实现保持未修改。
