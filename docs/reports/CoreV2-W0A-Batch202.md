# Core v2 W0A — Batch202 验收报告

- **日期：** 2026-11-05
- **工作包：** W0A｜Session 准入与跨存储补偿
- **实施 Batch：** Batch202（按用户“继续进入下一批次”的顺序接续 Batch201）
- **状态：** PASS
- **依据：** [W0A 计划](../superpowers/plans/2026-11-05-harness-core-v2-runtime-loop.md)、[ADR-0015](../adr/ADR-0015-session-admission-and-transcript-recovery.md)、[Session 准入 Contract](../contracts/session-admission-v2-proposal.md)

## 适用基线

开始 Batch202 前已确认以下四份仓库基线真实存在且可读取，并重新核对本包适用条款：

- [ARCHITECTURE.md](../../ARCHITECTURE.md)：SessionService 持有会话/原始 Transcript 与准入协调；Runtime 独占 Run 状态提交；Journal 与 Transcript 分离；依赖向内且 Core 不导入应用层。
- [CONTRACTS.md](../../CONTRACTS.md)：§1 身份/信任边界；§7.1–7.6 v2 版本、状态/事务和迁移约束；§7.5 scoped admission、稳定消息 ID、历史 refs、失败及补偿语义。
- [ADR-0001](../adr/ADR-0001.md)：D04 Runtime 是 Run 状态唯一写者；D12 仅按已提交事实恢复；D16 Run owner 身份绑定。
- [MIGRATION.md](../migration/MIGRATION.md)：Batch01–16 主计划和阶段迁移记录为历史基线；G1 后 Core v2 由独立 W0/W0A 包实施，不改写先前批次结论。

同时遵循 [ADR-0015](../adr/ADR-0015-session-admission-and-transcript-recovery.md) 与 [Session Contract v2](../contracts/session-admission-v2-proposal.md)。未读取旧 OtakuNeko 源码；本包按新 Core Contract 实现。

## 实现

- Journal Schema v5 additive migration 新增 `session_admissions_v2`，记录准入阶段、append-only Transcript 顺序版本、有序历史 entry refs 与安全失败代码。原始用户文本仍只存在 Transcript；既有 scoped request digest 与活动槽位表保持独立。
- `SessionService.run()` 先预留稳定 Run ID/活动槽位，修复可证明的终态投影，冻结前序授权历史，再幂等写 `run_id:user`，更新阶段后才派发 Runtime。历史缺失时不从 digest 还原；同键异内容冲突。
- 用户项已写但 RunState 缺失时，同键同内容请求重新检查 Session owner/委托后，复用原 Run ID 补投。缺 Run 的活动槽位不会被其他 key 趁隙占用；owner 可通过 `POST /v1/runs/{run_id}/admission/fail` 显式失败并释放槽位，状态保留供 Session Run 列表查询。
- 准入准备/派发与 owner 显式失败共用每 Run 锁；若 Run/task 已存在，失败操作拒绝执行，避免失败释放与 Runtime 派发并发竞争。
- Session 读取、Run 启动前协调与 Host 启动扫描按 Journal/Transcript 事实修复 admission 阶段、槽位及 `run_id:assistant` FinalAnswer 投影。失败、取消和待核对状态不会产生成功助手答复。
- v1 Schema v4 的旧准入记录不被自动改写。已有 Journal Run 沿用原恢复路径；无 Run 且无历史快照的旧 key 拒绝重放，owner 可显式失败。

## 验收证据

Python 环境按仓库要求使用 `backend/` 的 uv 项目：

| 检查 | 实际命令/结果 |
|---|---|
| 依赖同步 | `uv sync --locked`：sandbox 首次因 uv 用户缓存 ACL 返回 exit 2；按仓库授权流程在非沙盒执行相同命令，exit 0。 |
| Python 解释器 | `uv run --locked python -c "import sys; print(sys.executable)"`：`backend/.venv/Scripts/python.exe`。 |
| 定向功能/合同/安全/架构测试 | `uv run --locked python -m pytest tests/harness/integration/test_batch202_session_admission.py tests/harness/acceptance/test_batch03_sessions.py tests/harness/integration/test_batch04_session_restart.py tests/harness/integration/test_batch04_atomicity.py tests/harness/security/test_batch03_ownership.py tests/harness/security/test_identity_binding.py tests/harness/contracts/test_core_v2_contract_fixtures.py tests/harness/security/test_core_v2_contract_privacy.py tests/harness/architecture/test_core_dependencies.py -q -p no:cacheprovider --basetemp=.artifacts/batch202-required-03`：exit 0，53 passed。 |
| 统一 Batch202 门禁 | `uv run --locked python scripts/check.py --batch Batch202`：exit 0；required files、Ruff check、Ruff format、mypy、pytest、wheel 构建、隔离 venv、离线安装与仓库外导入全部 PASS。 |

统一门禁 pytest 实际结果：489 passed，2 skipped（Batch01 契约 fixture 没有 `schema_version` 的既有跳过条件）。新增并通过准入失败与 Runtime 派发竞态回归测试。Ruff check 与 format 检查通过（172 个文件已格式化），mypy 检查 98 个源文件无错误；构建产物 `harness_core-0.1.0.tar.gz` 与 `harness_core-0.1.0-py3-none-any.whl` 成功生成，wheel 在隔离 venv 中无索引安装，并在仓库外导入通过。

第一次未带 `--basetemp` 的 pytest 定向调用被既有 `backend/pytest-of-<USER>` ACL 阻断，未进入测试断言；后续按仓库规则将临时目录放在 `backend/.artifacts`，定向组通过。最终门禁初次执行还发现并修正了旧迁移版本与缺 Run 时允许不同 key 接管的断言；两者均按本包冻结的 v5/同 key-only 规则更新，最终门禁全 PASS。

## 风险与后续

- Transcript 与 Journal 不共享事务；本实现通过稳定 ID、可查询阶段、同 key 补投和主动协调弥补已定义窗口，不宣称跨进程 exactly-once。
- 无 Run 的 v1 旧 admission 缺少可恢复历史与原请求正文，采用拒绝重放/owner 显式失败路径，不自动猜测或回填。
- W0A 完成后停止于本包；建议下一工作包 W1，实施前需另行映射实施 Batch 并重读四份基线。
