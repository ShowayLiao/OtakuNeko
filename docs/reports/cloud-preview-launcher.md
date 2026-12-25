# Windows 本地云端预览启动器验证

基线为 `884af807b2f85a131be1f56c571c79c38df8ee8d`。本次在获准使用的当前工作树验证，包含既有的启动器和前端 Dockerfile 修改。结果仅适用于本地预览。

## 使用

双击 `start_all.bat` 选择菜单 8 至 11，或在仓库根目录运行以下命令。

| 命令 | 用途 |
| --- | --- |
| `start_all.bat cloud-preview` | 构建普通预览并打开浏览器 |
| `start_all.bat cloud-update` | 利用构建缓存更新前后端，或从开发模式返回普通预览 |
| `start_all.bat cloud-frontend` | 在运行中的普通预览单独更新前端 |
| `start_all.bat cloud-backend` | 在运行中的普通预览更新后端及共用网络和镜像的四个 MCP 服务 |
| `start_all.bat cloud-dev` | 保持窗口运行，监听前端 src、public 和后端 src 下的 Python 文件 |
| `start_all.bat cloud-invite` | 为运行中的本地预览签发短码（`NEKO-XXXX-XXXX`），预算为 0 时自动初始化并写入 `.local/trial-manifests/` |
| `manage_invites.bat` | 启动交互式数字菜单管理台：支持配置体验模型 Key/档位（自动重载 backend+MCP）、设预算、批量发短码、查批次与作废止损 |

开发模式需要 Docker Compose 2.32 或更新版本。按 Ctrl+C 结束监听，然后运行 `start_all.bat cloud-update` 恢复普通预览。修改依赖、构建文件或启动配置后重新运行开发命令。后端重启期间可能短暂返回 502 或 503，避免在进行中的写操作期间切换模式。

预览后端默认开启 Bangumi、联网搜索和体验邀请码。仅本地预览可分别用 `OTAKUNEKO_PREVIEW_BANGUMI_ENABLED`、`OTAKUNEKO_PREVIEW_WEB_RETRIEVAL_ALLOWED`、`OTAKUNEKO_PREVIEW_TRIAL_ENABLED` 设为 false 后运行 cloud-update。开关保留个人设置和凭据要求。

## 2026-12-24 Windows 链接工作树验证

在 `e9d0ee1cb942077792850d3726f6a53fe5352127` 的本地改动上核实了菜单 11 启动失败的原因。不同工作树各自生成数据库密码，原来共用同一预览项目和 PostgreSQL 卷，导致数据库健康但后端认证失败。

Windows 启动器在主工作树沿用 `otakuneko-cloud-preview`，在 Git 链接工作树追加由目录绝对路径生成的稳定后缀。启动、更新、监听和停止使用同一项目名。首次切换或移动工作树会使用新的卷，旧卷保留，账号不会自动迁移。默认端口仍共用，同时运行多份预览需分配不同端口。

| 检查 | 结果 |
| --- | --- |
| 临时合成工作树执行 `start_all.bat check` | PASS 0，输出独立项目名 |
| 在 backend 执行 `uv run --locked --extra postgresql python -m pytest ../deploy/tests -q --tb=short` | PASS 0，77 项通过，含 PowerShell 解析、项目名稳定性及 Compose 契约 |
| `start_all.bat cloud-dev` | 9 个服务运行，后端和 PostgreSQL 健康，新旧数据库挂载卷不同，Compose Watch 持续运行，无自然退出码 |
| 本机 HTTPS GET 首页、`/readyz`、`/healthz` | PASS 0，均为 200 |

本次通过命令行进入菜单 11 对应模式。未实测交互点击、文件热更新、停止后再启动或账号注册。

## 早期本地验证

使用 Docker Compose v2.40.3。开发模式的 Compose 参数依次为 `-p otakuneko-cloud-preview --env-file .env.cloud-local -f compose.cloud.yml -f compose.cloud-preview.yml -f compose.cloud-dev.yml`。普通模式省略最后一个覆盖文件。

| 检查 | 结果 |
| --- | --- |
| PowerShell 语法解析、合成环境下的 `docker compose config --format json` 断言 | PASS 0，回环端口、附件卷、只读源码、开关与个人 MCP 限制通过 |
| `docker compose build backend frontend`、`docker compose up -d --no-build --wait --wait-timeout 150` | PASS 0，开发镜像构建与启动成功 |
| `docker compose watch --no-up --prune=false` | 临时前端文件同步成功，后端及四个 MCP 重启并恢复监听。主动结束监听，未计自然退出码 |
| 开发模式 HTTPS 和 WebSocket | 首页及 readyz 为 200，热更新连接升级为 101 |
| `start_all.bat cloud-update` | 首次切回 FAIL 1，发现待替换容器。普通 Compose 重新启动成功，随后常规更新和完整开发到普通预览切换均 PASS 0。首次失败原因未确认 |
| `start_all.bat cloud-frontend`、`start_all.bat cloud-backend`、`start_all.bat check` | 均 PASS 0，分别替换 1 和 5 个容器 |
| 最终运行状态与三个开关检查 | PASS 0，普通预览九个服务运行，后端健康，readyz 为 200 |

未执行浏览器内组件状态保留测试、真实外部搜索、体验码兑换、付费模型调用或全仓回归。开发模式分步验证了 Compose 构建、启动和监听，未自动操作双击菜单。
