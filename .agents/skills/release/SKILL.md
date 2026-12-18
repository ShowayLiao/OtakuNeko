---
name: release
description: "Use for versioning, candidate packaging, upgrade and rollback checks and release preparation targeting v2.0.0-beta.1 on Windows-first and Compose-compatible deployments; external publication always requires separate single-event owner authorization."
---

# 发布与候选包（按需）

授权边界：只读任务仅读取、不写文件、不改变状态；实施授权限定批次与范围，不得越权扩大；破坏性动作执行前另批单独授权；旧工作树仅读已提交引用，未提交内容须单独只读许可；旧数据默认禁读；禁止新规则自授权。

批次约束：每批执行功能、契约（合同）、安全测试及架构依赖审查，记录实际命令、退出码与 PASS/FAIL/NOT RUN，只以 docs/reports/ 判断完成状态；仅执行指定批次，不自动进入下一 Batch；Batch11–13 先读 docs/migration/backend-work-package-rules.md 的业务门禁补充。

普通任务无需审批，验收标准满足且必需检查通过后可自动合并；高风险任务合并前须 Owner 明确确认；对外发布须 Owner 单独授权（每次对外发布单次确认）。本技能涉及的对外发布不属于普通任务。

## 授权边界（先读）

- 目标版本：`v2.0.0-beta.1`；**Windows 优先**（`start_all.bat`/PowerShell、本地 SQLite 与 TLS），同时保持 `compose.local.yml`（Compose）可用。
- **自动候选产物 vs 对外发布**：CI 或本地按授权自动构建并保存不含秘密/真实数据的**候选产物**（工作流 artifacts、wheel、报告、构建输出）不属于**对外发布**，可按任务范围自动执行；**对外发布（正式发布）**指创建或推送 tag、GitHub Release、向外部上传/发布候选包或镜像、部署、修改远端仓库设置，以及使用真实外部服务/数据做发布验证——必须由 Owner **单独授权**，且按每次对外发布**单次**确认，不随常规合并自动发生。
- 环境边界：仓库跟踪的 `.env.example`/`.env.local.example` 是可审查的**无密钥**占位模板；**真实环境文件**（本机实际 `.env`/`.env.local` 等）不读取、不复制、不提交，也不得进入候选产物。
- 未取得对外发布授权时：可自动构建并保存无秘密候选产物、准备验证证据与发布说明；**不得执行对外发布**（tag、publish、deploy、外部上传），也不得使用真实用户数据、生产秘密。
- 修改发布入口（release/publish/tag/部署脚本或 workflow）、削弱或绕过门禁、修改 Agent 权限/指令/委派边界按**高风险**处理，合并前须 Owner 明确确认。

## 版本与元数据

- 当前版本源（正式发布时统一更新，且应为独立逻辑提交，不夹带进无关 PR）：
  - `backend/pyproject.toml`（`harness-core`）；
  - `backend/business/pyproject.toml`（`otakuneko-backend`）；
  - `frontend/package.json`；
  - `run-inspector/package.json`（若纳入候选包）。
- 版本号、窗口/Compose 兼容性、破坏性变更、数据库迁移与回滚说明必须写进候选包说明；不要伪造版本或通过改锁文件掩盖构建问题。

## 候选包清单（按授权范围执行）

1. **基线与复核绑定**：在干净工作树中确认 `git rev-parse origin/main`，记录 `base_sha` 与 `head_sha` 的**完整 40 位 SHA**、分支与工作树角色。验证/复核结论必须绑定两者；**换头失效**（head 变化后旧结论失效，须重新复核并重跑受影响检查）；**主线前移**须核对新基线、同步并重验；必需检查/审查/保护规则未配置时记录 `NOT CONFIGURED` / `NOT VERIFIED`，不得按空集通过。
2. **门禁**：按 `$verification` 执行 Harness 累计门禁、业务门禁（环境具备时含 PostgreSQL）、前端 lint/typecheck/test/build、离线 Playwright/Inspector（环境具备时）；区分静态模板/场景检查与实际端到端证据（静态规则/表格校验不构成对自然语言语义的完全证明）。
3. **打包验证**：
   - Harness wheel：由 `scripts/check.py` 执行 `python -m build --no-isolation`、校验唯一 `harness_core-*.whl` 不含业务包、隔离 venv 安装与仓库外 import。
   - Business wheel：由 `scripts/check_backend.py` 构建 `otakuneko_backend-*.whl`、校验内容/entry point/隔离导入；`backend/business/Dockerfile` 使用锁定依赖与非 root 运行，发布前在可用环境验证构建。
   - 前端：`cd frontend && pnpm build`；若环境具备 Docker，验证 `compose.local.yml` 构建/启动/停止。
4. **Windows 优先检查**（环境可用时）：
   - `start_all.bat check`；
   - 裸机 `start_all.bat local` 启动后健康检查、页面/代理可访问，再 `stop`；使用临时数据目录，不触碰已有用户数据卷；
   - 确认 `.env.example`/`.env.local.example` 与启动器生成的必需密钥流程不打印秘密；**禁止读取真实 `.env.local`（也不得复制、引用或作为 `--env-file`）**；真实环境文件不读取、不提交。
5. **Compose 兼容检查**（环境可用时；无法证明隔离则 NOT RUN）：
   - **禁止读取真实 `.env.local`**，不得使用 `--env-file .env.local` 或引用真实环境文件、真实 TLS 证书、已有数据卷/容器。
   - **强制隔离协议（每项缺一不可；无法证明隔离则记 NOT RUN，不执行 build/up）**：
     1. **前置静态检查 `compose.local.yml`**：不得有固定 `container_name`、`env_file`、`external: true` 的资源、Docker socket、`privileged`、`network_mode: host` 等；挂载仅允许项目作用域命名卷（`business-data`）与经 env 覆盖的只读 TLS 证书/密钥 bind（`read_only: true`、`create_host_path: false`，目标在 `/run/secrets/`），不得挂载宿主数据目录或真实 `.local/` 数据；端口仅允许经 env 覆盖的 loopback 绑定；无法核验上述结构时直接 NOT RUN。
     2. **临时隔离目录**：为本次冒烟创建唯一临时目录，在其中生成自签测试证书与**合成 env**文件（仅随机占位密钥、`OTAKUNEKO_FRONTEND_TLS_CERTFILE`/`OTAKUNEKO_FRONTEND_TLS_KEYFILE` 指向临时证书、临时端口与合成配置，不含真实密钥、真实数据或真实模型端点）；结束后仅删除本次临时目录与其中文件。
     3. **清理继承环境**：调用 Compose 前移除/屏蔽所有继承的仓库环境变量（如 `OTAKUNEKO_*`、`COMPOSE_*` 等），仅通过临时合成 env 显式提供值；用 `docker compose ... config` 核对渲染结果只含合成值（未实际执行该步不得宣称隔离已证明）。
     4. **唯一项目名**：显式使用唯一 `-p <unique-project>`，覆盖 `compose.local.yml` 顶层固定 `name: otakuneko-local`；不得省略 `-p` 使用默认项目名或已有项目。
     5. **临时卷与临时端口**：命名卷必须解析为本次 `<unique-project>_business-data` 新临时卷，不得复用已有卷；仅使用本次临时空闲 loopback 端口，不占用或发布其他端口。
     6. **参数一致**：`build`、`up -d`、`ps`、`down` 四条命令必须使用完全一致的 `-p <unique-project>`、`--env-file <temp-env>`、`-f compose.local.yml` 参数，例如：
        `docker compose -p <unique> --env-file <temp-env> -f compose.local.yml build`
        `docker compose -p <unique> --env-file <temp-env> -f compose.local.yml up -d`
        `docker compose -p <unique> --env-file <temp-env> -f compose.local.yml ps`
        `docker compose -p <unique> --env-file <temp-env> -f compose.local.yml down --volumes`
     7. **仅清理本次创建资源**：清理只对同一 `-p <unique-project>` 执行 `down --volumes`（清理前后核对项目名/卷属主），并删除本次临时目录、临时证书与合成 env；禁止全局 prune、禁止按名称删除已有卷/容器/网络、禁止触碰其他项目资源；命令失败或中断时仍只清理同一项目并记录。
     8. **无法证明隔离则 NOT RUN**：任一静态检查失败、无法清理继承环境、无法生成临时合成 env/证书、无法确认 `-p` 生效、端口/卷冲突或 Docker 不可用，均将 Compose 冒烟记为 `NOT RUN` 并写明原因，不启动容器。
   - 核对前端 TLS 证书挂载、后端 SQLite 数据卷持久化与健康检查；不得清理已有真实数据卷。
   - 本次 #12 收尾只做静态结构与静态负例验证，**不启动 Docker**，实际 Compose `build`/`up -d`/`ps`/`down` 冒烟记 `NOT RUN`。
6. **升级与恢复**：
   - 业务迁移只向前（`backend/migrations/{sqlite,postgresql}`，`schema_migrations` 记录 sha256，无 down migration）；升级前备份 SQLite 文件或数据卷并记录路径与校验。
   - 用合成旧数据验证升级流程、备份可恢复（`PRAGMA integrity_check` / `foreign_key_check` 或等价检查）与失败回退；回滚策略是恢复备份并回退部署版本，不假设反向迁移。
   - 不导入、不读取、不修改真实旧数据；真实数据迁移仅按 `docs/runbooks/legacy-import.md` 与 Owner 单独授权执行。
7. **候选产出**：文件名/路径、SHA256、构建环境与版本、验证表（PASS/FAIL/NOT RUN）、已知限制（例如真实模型/真实 Provider/真实计费未验证）、升级与回滚步骤；保存无秘密候选产物不属于对外发布，产物中不得含秘密或真实数据。
8. **对外发布**：仅按 Owner 当次明确授权（每次对外发布单次确认）执行 tag/推送 tag/GitHub Release/外部上传发布/部署，不扩大授权范围，不修改远端保护规则；不得以“CI 自动构建成功”代替 Owner 对外发布授权。

## 停止条件

- 缺少 Owner 对外发布授权：停在候选准备与无秘密候选产物保存，并说明未执行对外发布。
- 门禁失败、存在阻塞审查、必需项未配置（`NOT CONFIGURED` / `NOT VERIFIED`）、head 已变化或 `origin/main` 前移未重验：不得宣称“可合并/可发布”。
- 发现秘密、真实环境文件内容、真实数据、需要修改远端设置或需要破坏性操作：立即停止并上报。
