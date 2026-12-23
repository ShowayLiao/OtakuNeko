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

开发模式需要 Docker Compose 2.32 或更新版本。按 Ctrl+C 结束监听，然后运行 `start_all.bat cloud-update` 恢复普通预览。修改依赖、构建文件或启动配置后重新运行开发命令。后端重启期间可能短暂返回 502 或 503，避免在进行中的写操作期间切换模式。

预览后端默认开启 Bangumi、联网搜索和体验邀请码。仅本地预览可分别用 `OTAKUNEKO_PREVIEW_BANGUMI_ENABLED`、`OTAKUNEKO_PREVIEW_WEB_RETRIEVAL_ALLOWED`、`OTAKUNEKO_PREVIEW_TRIAL_ENABLED` 设为 false 后运行 cloud-update。开关保留个人设置和凭据要求。

## 本地验证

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
