# Neko Runtime 本地验收

实验页使用合成示例，不依赖聊天、Agent、模型、业务 API、数据库或登录态。仅供本机验证，不要粘贴凭证、个人数据或未知来源的高风险内容。

## 启动

从本工作树的 `frontend` 目录执行。实验页使用单独的 pnpm 工作区及锁文件，复用前端现有 React、Lucide、Playwright 和 UI Kit。

```sh
pnpm install --frozen-lockfile
cd lab/neko-runtime
pnpm install --frozen-lockfile --ignore-scripts
pnpm start
```

浏览器打开 [本地运行环境](http://127.0.0.1:4373/)。可用 `node server.mjs 4375` 指定其他本机端口。前台启动后用 Ctrl+C 停止。更改隔离页、UI Kit 或客体引擎后需要重启，服务启动时在内存中打包依赖。

## 试用

1. 车票示例增加至两人，切换观景座，合计应为 144 元。生成模拟车票，展开控制台查看本次输出。
2. 试用图表、Canvas、自由样式、手机宽度和展开预览。切换主题、模式或运行会重建作品。停止会移除预览框，保留编辑器。
3. 用空白作品粘贴 HTML 片段或完整文档。默认停止输入 650 ms 后运行，可以关闭自动运行，用 Ctrl/Cmd + Enter 手动运行。
4. 切换示例后返回，当前页会保留该示例的草稿。还原前会询问是否放弃修改。刷新页面清空草稿。
5. 修改脚本制造语法错误，查看诊断并修正后重试。位置为各段内联脚本内的行号，内联事件会被转为监听器，行号可能与整个 HTML 文档不同。

## 独立信任边界

- `server.mjs` 只监听回环地址，按固定清单返回资源。无提交源码的服务端接口。父页面通过一次性 MessageChannel 把当前版本发送给新 iframe，只接受本次端口的文本状态、警告和简短日志。
- 隔离引擎位于 `frontend/src/features/Artifacts/runtime/`，与聊天侧栏共享。实验页在内存中生成 `/frame`，聊天端由 Next 配置生成 `/artifact-frame.html` 与响应头。修改引擎或 Kit 后需重启开发服务器。生成文件不入库。
- 预览使用 iframe sandbox 和独立响应头 CSP。仅授予 `allow-scripts`，按 SHA-256 摘要放行固定的引导脚本，允许本地 WebAssembly。禁止外部网络加载、子框架、表单提交与宿主同源权限。仅允许内嵌位图、受限 SVG 和本地预制图标。HTML 在进入实际 DOM 前由 DOMPurify 按白名单清理，动态 innerHTML 同样处理。
- `guest.mjs` 在 QuickJS 中运行，不能作为宿主页脚本加载。作品 JS 只交给解释器。与 `bridge.mjs` 间仅传递 JSON、节点编号和白名单操作。脚本可使用 root、document.body、getElementById、querySelector(All)、基础节点读写、部分事件、计时器、Canvas 2D 子集和 Neko.chart、toast、icon、table。没有真实 Window、宿主对象、网络、外部模块、持久存储或业务调用能力。
- 限制包括 131072 个 UTF-16 码元、2500 个累计清理元素、3000 个节点句柄、8 块画布、64 个计时器和 64 段脚本或内联事件。解释器堆限制为 16 MiB，栈限制为 384 KiB，单次脚本或回调目标上限为 220 ms，持续占用过高时停机。错误时清理运行实例。控制台保留最多 60 条短消息。
- 解释器限额不涵盖浏览器的布局、CSS、图片解码、GPU 或全部原生计算。浏览器验收不构成独立安全审计。合入正式聊天、变更模型指令或接收真实数据前需单独评审。当前 GenUI 协议保持原样。

实现参考 [QuickJS 运行时限制](https://github.com/justjake/quickjs-emscripten#runtime)、[iframe sandbox](https://developer.mozilla.org/en-US/docs/Web/HTML/Reference/Elements/iframe#sandbox) 和 [CSP script-src](https://developer.mozilla.org/en-US/docs/Web/HTTP/Reference/Headers/Content-Security-Policy/script-src)。

## 复验

保持服务运行，在 `frontend/lab/neko-runtime` 执行 `node verify.mjs 4373`。使用本机 Playwright Chromium、模拟剪贴板和合成文档。仅放行实验页静态资源，意外请求会被记录并拦下。覆盖编辑、切换草稿、交互、Canvas、停止、重启、脚本诊断、资源限制、外部资源限制与四种视口。截图位于已忽略的 `.tmp/`。
