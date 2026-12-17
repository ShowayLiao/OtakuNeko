# Harness Core Backend

本目录是独立 Harness Core 的 Python 工程与测试入口。架构基线、合同和迁移计划位于仓库根目录的 `docs/` 与基础规范文件。

## 目录

- `src/harness_core/`：Runtime、Loop、Context、Contracts、Ports、Tools、Policy、Events。
- `src/harness_adapters/`：离线 Fake 模型/工具/Memory 与 InMemory Journal。
- `src/app/`：预留给 `feature-harness` 分支后端应用；Batch11 接入，Core 不导入，当前仅保留说明。
- `tests/harness/`：功能、合同、安全、架构验收测试。
- `scripts/check.py`：统一离线门禁；`scripts/batches.json` 声明各批必需文件与测试。

## 本地门禁

```powershell
cd backend
uv sync --locked
uv run python scripts/check.py --batch Batch02
```

测试默认禁止网络；Fake 模型、Fake 工具和 InMemory Journal 不需要外部服务。批次结果以仓库根目录 `docs/reports/` 为准，规划见 `docs/superpowers/plans/2026-10-28-harness-rebuild-batch01-16.md`。
