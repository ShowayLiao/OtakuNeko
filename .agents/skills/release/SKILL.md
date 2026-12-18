---
name: release
description: "Use for versioning, candidate packaging, upgrade and rollback checks and release preparation targeting v2.0.0-beta.1 on Windows-first and Compose-compatible deployments; formal release always requires separate owner authorization."
---

# 发布与候选包（按需）

## 授权边界（先读）

- 目标版本：`v2.0.0-beta.1`；**Windows 优先**（`start_all.bat`/PowerShell、本地 SQLite 与 TLS），同时保持 `compose.local.yml`（Compose）可用。
- **正式发布必须由 Owner 单独、明确授权**：创建或推送 tag、GitHub Release、上传/发布候选包或镜像、部署、修改远端仓库设置，以及使用真实外部服务/数据做发布验证。常规任务合并**不会**自动触发发布。
- 未经授权只能准备候选包草案、验证证据与发布说明；不得执行 tag、publish、deploy，也不得请求或使用真实用户数据、生产秘密。

## 版本与元数据

- 当前版本源（正式发布时统一更新，且应为独立逻辑提交，不夹带进无关 PR）：
  - `backend/pyproject.toml`（`harness-core`）；
  - `backend/business/pyproject.toml`（`otakuneko-backend`）；
  - `frontend/package.json`；
  - `run-inspector/package.json`（若纳入候选包）。
- 版本号、窗口/Compose 兼容性、破坏性变更、数据库迁移与回滚说明必须写进候选包说明；不要伪造版本或通过改锁文件掩盖构建问题。

## 候选包清单（授权范围内执行）

1. **基线**：在干净工作树中确认 `git rev-parse origin/main` 与任务目标 SHA；记录完整 SHA、分支与工作树。
2. **门禁**：按 `$verification` 执行 Harness 累计门禁、业务门禁（环境具备时含 PostgreSQL）、前端 lint/typecheck/test/build、离线 Playwright/Inspector（环境具备时）。
3. **打包验证**：
   - Harness wheel：由 `scripts/check.py` 执行 `python -m build --no-isolation`、校验唯一 `harness_core-*.whl` 不含业务包、隔离 venv 安装与仓库外 import。
   - Business wheel：由 `scripts/check_backend.py` 构建 `otakuneko_backend-*.whl`、校验内容/entry point/隔离导入；`backend/business/Dockerfile` 使用锁定依赖与非 root 运行，发布前在可用环境验证构建。
   - 前端：`cd frontend && pnpm build`；若环境具备 Docker，验证 `compose.local.yml` 构建/启动/停止。
4. **Windows 优先检查**（环境可用时）：
   - `start_all.bat check`；
   - 裸机 `start_all.bat local` 启动后健康检查、页面/代理可访问，再 `stop`；使用临时数据目录，不触碰已有用户数据卷；
   - 确认 `.env.local.example`/启动器生成的必需密钥流程不打印秘密；不读取、不提交真实 `.env.local`。
5. **Compose 兼容检查**（环境可用时）：
   - 使用 `docker compose --env-file .env.local -f compose.local.yml build` / `up -d` / `ps` / `down`，或使用隔离的临时 env 文件与数据卷；
   - 核对前端 TLS 证书挂载、后端 SQLite 数据卷持久化与健康检查；不得清理已有真实数据卷。
6. **升级与恢复**：
   - 业务迁移只向前（`backend/migrations/{sqlite,postgresql}`，`schema_migrations` 记录 sha256，无 down migration）；升级前备份 SQLite 文件或数据卷并记录路径与校验。
   - 用合成旧数据验证升级流程、备份可恢复（`PRAGMA integrity_check` / `foreign_key_check` 或等价检查）与失败回退；回滚策略是恢复备份并回退部署版本，不假设反向迁移。
   - 不导入、不读取、不修改真实旧数据；真实数据迁移仅按 `docs/runbooks/legacy-import.md` 与 Owner 单独授权执行。
7. **候选产出**：文件名/路径、SHA256、构建环境与版本、验证表（PASS/FAIL/NOT RUN）、已知限制（例如真实模型/真实 Provider/真实计费未验证）、升级与回滚步骤；产物中不得含秘密或真实数据。
8. **正式发布**：仅按 Owner 当次明确授权范围执行 tag/推送 tag/GitHub Release/发布上传/部署，不扩大授权范围，不修改远端保护规则。

## 停止条件

- 缺少 Owner 发布授权：停在候选准备，并说明未执行发布。
- 门禁失败、存在阻塞审查或未解决高风险：不得宣称“可发布”。
- 发现秘密、真实数据、需要修改远端设置或需要破坏性操作：立即停止并上报。
