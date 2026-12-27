# HTML Artifact v1 输出契约（草案）

## 协商

GenUI 已启用的 POST /api/v2/agent/models/capabilities 增加顶层 html_artifact，包含 spec_versions 数组 [1] 和 kit_version 字符串 1.0。兼容客户端在创建 Run 时自动携带 genui.spec_version 整数 2 及 html_artifact 的两个必需字段 spec_version 整数 1 和 kit_version 字符串 1.0。拒绝未知字段、缺失、布尔、浮点、null、错误版本和缺少 v2。能力不开放时拒绝，未请求时不注入作品指令。

## 线格式

回答可包含说明及一个独立的顶格围栏。使用四个反引号并紧接 otaku-artifact-v1、一个半角空格、kit 或 free、一个半角空格、1 至 80 个字符的标题。末行仅有四个反引号。正文用真实换行，保留内部三反引号。标题禁止控制字符、尖括号、反引号和首尾空格。

~~~~~text
这是计算示例。
````otaku-artifact-v1 kit 计数器
<button id="add">+1</button>
<script>document.getElementById("add").addEventListener("click", () => Neko.toast("完成"))</script>
````
~~~~~

顶层普通 HTML 代码、引用、缩进和嵌套围栏中的协议示例不触发。多个作品、混排顶层 otaku-ui 行、无效头、空内容、截断、超出 131072 个 UTF-16 码元及非法字符均不提供可运行范围。仅解析已协商 Run 的 assistant 条目。流中的片段、用户消息和工具结果不作为可运行作品。完整围栏表示结构完整，不能证明 HTML、脚本正确或值得信任。

## 投影

Transcript 仅在组合能力的 assistant 行增加 html_artifact 元数据。status 为 none、invalid 或 ready。ready 时提供 title、mode、first_line 和 last_line，区间为正文按 LF 分行后的 1 基闭区间，不含围栏，CRLF 取去掉末端 CR 的逻辑行。原始 content、entry_id、source_version 不变，不重复传递源码。只有运行成功且客户端支持对应版本才允许交给隔离运行环境。历史上下文仅为有效作品保留标题摘要，失败时提供固定占位。纯 v2 回复沿用 v2 历史投影。未来多轮修改须基于服务端鉴权回读，不能将模型自报的 ID 作为身份。

## 聊天页消费

发送和重试均按当前展示偏好和协商结果决定是否请求作品能力。客户端核对当前消息的 run_id、entry_id、source_version、正文、协议版本和围栏边界。只有同一 Run 的 succeeded 终态和 ready 元数据同时成立才可预览。非法、截断或失败的作品仅供查看文本。历史恢复不自动执行。切换预览与源码保留本次交互状态，重新运行或关闭后重开从原始源码启动。交互状态不回写消息。
