# backend/src/app — 应用层（预留）

本目录预留给 `feature-harness` 分支的 OtakuNeko 后端应用迁入。

当前 Batch02 只交付独立、业务无关的 Harness Core（`backend/src/harness_core`）和离线 Adapter（`backend/src/harness_adapters`）。本目录暂不包含可导入代码，原因：

- 不把 feature-harness 的旧 `backend/app` 直接复制进重建工作区，避免旧 Harness/业务实现与新 Core 混在一起；
- Core 不导入应用层，应用组合根按计划在 Batch11 后端 Service/Infrastructure 整理时接入；
- 不创建空 Python 包占位，只保留本说明，明确目录用途。

迁入时应按 `ARCHITECTURE.md` / `CONTRACTS.md` 将业务规则、资源权限和基础设施拆分到对应模块，不复制旧 Harness 架构。
