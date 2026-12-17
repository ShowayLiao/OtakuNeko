# Core v2 W0 — Batch201

**状态：PASS（合同与夹具语义门禁）；Runtime v2 实现：NOT RUN / 未实施。**

本报告是 W0 的完成状态来源。Batch201 仅冻结 v2 基础 Contract、会话准入与迁移规则，不代表 W0A–W9 运行时能力通过。

## 范围与基线

用户将计划 W0 映射到 Batch201。执行前已读取仓库基线：

- `ARCHITECTURE.md`：依赖向内；Runtime 独占 Run 状态提交，Loop 纯转换；可信身份只由服务端构造；副作用须经 Registry/Schema/Policy/Approval/Executor；单 Worker 不声称跨进程恢复或 exactly-once。
- `CONTRACTS.md`：v1 当前行为、模型/工具协议、Journal/Checkpoint 版本、Observation 投影与安全输出边界；据此保留 v1 运行兼容边界。
- `docs/adr/ADR-0001.md`：D04 Runtime 唯一状态写入者、D12 持久事实、D13 安全事件输出、D16 Run owner 稳定。
- `docs/migration/MIGRATION.md`：Batch01–16 与既有完成报告保持不变；W0 单独登记 Batch201。

W0 没有读取或复用旧 Harness 源码。实现依据为计划中的 W0、ADR-0014/0015 及 Runtime/Loop 和 Session v2 合同草案。

## 冻结语义

- v2 新 Run 的 Runtime/Loop/Journal/Checkpoint 版本边界；既有 v1 Run 继续按 v1 恢复或经验证迁移。
- 只有成功 `ModelCompleted` 携带的互斥 `invoke|final` 决策终结模型调用；文本 delta 是进度。同一调用中 final 与已接受提案冲突为 `model_protocol_conflict`，提前派发保持关闭，直到 W4/W5 增量合同接受。
- `AcceptFact` 稳定 ID 与 Journal 序号、独立的 `last_consumed_loop_fact_sequence`、CAS `CommitTransition` 原子字段、幂等重放及 `Finish` 终态事务。
- Adapter 解析参数与 Executor 应用 Schema default 后规范参数/digest 分离；`(model_call_id, proposal_index)` 同键冲突禁止第二次派发。
- 重复请求、进程恢复、逻辑继续、模型请求未知、只读重试、未知写核对及 Provider Adapter 隐藏重试的边界和预算结算。
- Observation 安全投影先 Journal 提交后供 Loop/Context 使用；v1 历史投影保持原语义。实际、估算未知 usage 与在途预留分账，不把缺失 usage 伪装成实测或声称硬 token 上限。
- Session scoped 去重、可信请求指纹、稳定服务端 run_id、四阶段准入、冻结历史引用、Journal/Transcript 分离与 FinalAnswer 主动补偿。
- Checkpoint 1.0、Journal v3/v4 与待核对操作的非破坏迁移/拒绝规则；W6 首版限一个进程内单 Worker，不承诺跨进程 fencing 或 exactly-once。
- 现有含参数 `ModelStreamEvent.safe_payload` 仅为受控内部数据，不是公开安全投影。W4 仍须冻结 Provider 关闭矩阵、消费者兼容与公开进度投影。

## 主要变更

- `CONTRACTS.md` 增加 W0 接受的 v2 基础合同，保留已有 v1 行为边界。
- ADR-0014 标注部分接受；ADR-0015 与两份 v2 Contract 明确已接受范围和未实现状态。
- 新增 Runtime/Loop 与 Session 准入 JSON fixtures，以及合同/隐私静态 conformance tests。
- 更新 `ARCHITECTURE.md`、`MIGRATION.md` 与本计划的 W0/Batch201 状态；`backend/scripts/batches.json` 已登记 Batch201 必需文件和合同、安全、架构测试。
- 未修改 Runtime、Loop、SessionService、Journal 或 Provider 实现；未改写 ADR-0001、Batch01–16 报告。

## 验证

所有 Python 命令均通过 `backend/` 的 locked uv 项目环境。首次沙盒尝试因 uv 用户缓存 ACL 失败后，按仓库指令使用授权非沙盒进程重跑；`sys.executable` 确认为 `backend/.venv`。

| 命令/检查 | 结果 |
|---|---|
| `uv sync --locked`（沙盒） | FAIL，exit 2：uv 用户缓存拒绝访问；同一命令授权非沙盒重跑 PASS，exit 0。 |
| `uv run --locked python -c "import sys; print(sys.executable)"`（授权非沙盒） | PASS，exit 0：`backend/.venv/Scripts/python.exe`。 |
| 新增测试 TDD 首轮（夹具尚未创建） | 预期 RED，exit 1：9 项因两个 fixture 文件缺失失败；随后补齐 fixtures。 |
| `uv run --locked python -m pytest tests/harness/contracts/test_core_v2_contract_fixtures.py tests/harness/security/test_core_v2_contract_privacy.py tests/harness/architecture/test_core_dependencies.py -q -p no:cacheprovider` | PASS，exit 0：12 passed。 |
| `uv run --locked python scripts/check.py --batch Batch201` 最终累计统一门禁 | PASS，exit 0：required files/tests、Ruff check/format、mypy、482 passed / 2 个既定 skip、wheel 构建、隔离安装及仓库外导入均通过。 |
| Runtime v2 功能测试、真实 Provider smoke | NOT RUN：本 Batch 不含运行时实现；不调用 Provider。 |

统一门禁的前序实际结果：第一次因 `ARCHITECTURE.md` 在 `check.py` 中按 backend-relative 解析而缺失（exit 1），清单改为 `../ARCHITECTURE.md`；随后两次因新增测试的 Ruff 换行格式失败（exit 1），按格式器输出修正。上述修复后的最终累计门禁通过。`git diff --check` exit 0。

## 限制与下一步

W0 只接受合同和静态夹具，不证明 Runtime/Loop、Journal、预算、Session admission 或 Provider 已实现。下一步建议按计划实施 W0A Session 准入与 Transcript 补偿；开始前仍需按新 Batch 协议确认其 Batch ID、必需清单并重读四份基线。

W0A 预检对照实际 `backend/src/harness_adapters/state/schema.py` 发现 Journal Schema v4 已是当前 v1 基线（其中 v4 为 Run owner 身份扩展），因此将 v2 新版 Journal 目标从 v4 修订为 v5，并将 v3/v4 均列为既有版本。该修订在 Batch202 实现前完成；Batch201 原有门禁结果记录的是修订前运行，修订后的累计结果由 Batch202 门禁复验。
