# Personal-P2：权威来源事件、Outbox 与证据登记

## 规范与范围

本包按 [ARCHITECTURE.md](../../ARCHITECTURE.md)、[CONTRACTS.md](../../CONTRACTS.md)、[ADR-0001](../adr/ADR-0001.md)、[MIGRATION.md](../migration/MIGRATION.md) 执行，并核对了 ADR-0017、ADR-0018、ADR-0019 与 [Personal Memory v2 Contract](../contracts/personal-memory-learning-v2.md)。适用约束包括：Session/Transcript 保留原文并与消息 Outbox 同事务提交；消息事件不触发模型；消费时重验受信主体、来源权限与版本；助手文本不作为用户偏好证据；Personal 持久化来源摘要而不复制 Transcript；事件游标与证据登记、语义分析进度分别记录。没有发现需要修订 Contract 或 ADR 的语义冲突。

实现范围限于 Personal-P2，未进入 P3，也未提交 Git commit。

## 变更

- Session Transcript 新增事务性消息 Outbox、来源失效事件、稳定源版本摘要和游标位置；FinalAnswer 持久化后才写入助手 Transcript 及其事件。
- Personal 增加来源事件核验与消费、当前来源权限/版本和学习范围复验、用户消息摘要证据登记、助手消息排除、版本更正/失效处理。
- SQLite/PostgreSQL 各新增一条顺序迁移，持久化事件消费状态、证据登记状态、待语义分析状态和来源游标。首次恢复先记录当前 Outbox 位置，避免自动摄取此前历史。
- 新增 Personal-P2 独立门禁，并将 Transcript Outbox 合同注册到 Harness 批次门禁。

## 验证

Python 依赖同步与解释器确认：

| 命令 | 结果 |
|---|---|
| `uv --directory 'backend' sync --locked` | PASS，exit 0 |
| `uv --directory 'backend' run --locked python -c "import os,sys; print(os.getcwd()); print(sys.executable)"` | PASS，exit 0；解释器为 `backend/.venv/Scripts/python.exe` |
| `uv --directory 'backend' run --locked python scripts/check_backend.py --work-package Personal-P2` | PASS，exit 0；Ruff、格式、严格 mypy、wheel 内容与必需用例均通过；pytest 30 passed、1 skipped、1 warning |
| `uv --directory 'backend' run --locked python -m pytest --basetemp .artifacts/pytest-personal-p2-green7 -p no:cacheprovider --tb=short tests/harness/integration/test_transcript_outbox.py tests/backend/integration/test_evidence_ingestion.py -q` | PASS，exit 0；14 passed |
| `uv --directory 'backend' run --locked python scripts/check.py --batch Personal-P2` | PASS，exit 0；Ruff、格式、mypy、required tests、wheel build、隔离安装和仓库外导入均通过；pytest 676 passed、2 skipped |
| PostgreSQL Personal-P2 合同 | NOT RUN；`OTAKUNEKO_TEST_POSTGRES_DSN` 未设置，门禁的 PostgreSQL 用例因此跳过 |

首次 Harness 累积门禁暴露了 3 个仍覆盖旧 `append()` 注入点的故障测试，以及 3 个仍断言 Journal schema v6 的测试。当前实现使用事务性 `append_committed()`，同一工作区中的 Core Task Query 已将 Journal schema 推进至 v7。将故障注入测试移到新提交方法，并把迁移测试改为断言 v7 与 `task_queries` 后，6 项针对性测试全部通过，最终累积门禁通过。

## 结果与限制

SQLite、Harness 累积门禁与业务 wheel 验收通过。当前环境没有 PostgreSQL DSN，因此本包的真实 PostgreSQL 合同尚无执行证据；不能据此声称双数据库验收通过。摄取代码不依赖模型客户端，来源只存摘要；Personal 设置和后台任务调度仍由后续工作包接入。

## Final Review

Read-only review found no blocking defects. During concurrent first recover() calls, the first persisted Outbox checkpoint defines the historical-skip boundary. If future behavior requires capturing events from the earliest concurrent startup watermark, define serialized initialization or an explicit startup watermark.

Follow-up fix: source registration, evidence registration, invalidation, event progress and cursor advancement now commit in one Personal database transaction. `business.source_committed` is explicitly unsupported and rejected until a production business owner Outbox and ACL/version adapter are implemented; a fake source client cannot enable that path.

## Review Fixes (2026-11-16)

- Personal source, evidence, invalidation, event progress and cursor changes now commit atomically. A SQLite trigger regression test confirmed that a failed progress insert rolls back source and evidence rows.
- Concurrent replay now normalizes the candidate evidence id against the persisted evidence id before idempotency comparison.
- Business source events are explicitly rejected until an authoritative business owner Outbox and ACL/version adapter exist; no fake source client can opt into the unsupported event type.
- Final uv Personal-P2 gate: PASS, 31 passed, 1 skipped, 1 warning; Ruff, format, strict mypy, wheel and architecture checks passed. Targeted ingestion and Transcript Outbox tests: 15 passed. PostgreSQL remained NOT RUN because OTAKUNEKO_TEST_POSTGRES_DSN was unset.
