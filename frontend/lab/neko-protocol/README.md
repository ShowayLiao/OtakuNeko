# 作品输出验收

本地回放六组合成对话。每条输入经同一条协商路径进入 SessionService 和 Runtime，ScriptedModel 提供固定回答。页面展示实际模型请求中的扩展指令、回答、历史投影及协议字段。检查的是模型拿到的规则、协议处理和预览交互，无法测量真实模型选择格式的准确率。

## 启动

先按仓库说明准备 backend 的锁定 uv 环境，确认解释器位于本工作树的 backend/.venv。在 frontend 和 frontend/lab/neko-runtime 各安装一次冻结依赖，后者使用 --ignore-scripts。

从 backend 执行以下命令生成临时样例，输出在 frontend/.tmp/protocol.json。修改模型指令、清单、协议或样例后需重新生成。

```powershell
uv run --locked python -m tests.harness.integration.preview_html_artifact
```

从 frontend 启动 [本地验收页](http://127.0.0.1:4375/)，服务只监听回环地址。更新样例或脚本后重启。

```powershell
node lab/neko-protocol/sync-kit.mjs --check
node lab/neko-runtime/server.mjs 4375 --protocol
```

另开终端在 frontend 运行浏览器验收。

```powershell
node lab/neko-protocol/verify.mjs 4375
```

## 验收要点

| 样例 | 预期 |
| --- | --- |
| 观影周报 | 点击切换，集数从 30 变为 20，图表同步更新。重新运行后恢复本周。 |
| 光影色卡 | 自由样式下点击切换天色，暮色变为日出。 |
| 偏好选择 | 沿用 GenUI v2，实验页只显示卡片摘要。 |
| 代码讲解 | 普通 HTML 代码块保持文本。 |
| 输出截断、格式混排 | 状态为 invalid，不创建预览窗口，历史只保留占位。 |

模型指令中的 Kit 摘要及最多两个相关模块来自 UI Kit 清单。修改清单后在 frontend 执行 `node lab/neko-protocol/sync-kit.mjs` 更新受版本控制的后端索引。后端部署不依赖 Node。正式聊天页尚未声明作品能力。
