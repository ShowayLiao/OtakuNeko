# Neko UI Kit Playground

在独立工作树的 `frontend/` 目录使用项目锁定的 pnpm 依赖，执行以下命令。

```sh
pnpm install --frozen-lockfile
node lab/neko-kit/server.mjs 4372
```

访问 [本地 Playground](http://127.0.0.1:4372/)。服务仅监听回环地址。无需登录、环境文件或业务服务。省略端口时默认使用 4371。前台启动时用 Ctrl+C 停止。

## 人工验收

- [年度追番报告](http://127.0.0.1:4372/#report) 可切换柱状图和折线图，试用主题色、暗色、桌面、平板和手机视图。模拟宽度上限为当前可用空间。
- [新番筛选器](http://127.0.0.1:4372/#browse) 可组合搜索、类型、评分、进度和翻页。试试无结果状态。
- [进度看板](http://127.0.0.1:4372/#progress) 可增加集数。达到 12 集后按钮禁用。重新加载示例可恢复合成数据。
- [抽选器](http://127.0.0.1:4372/#random)、[收藏馆](http://127.0.0.1:4372/#library)、[星海画布](http://127.0.0.1:4372/#custom) 分别演示随机选择、弹窗和自定义 Canvas。
- [交互控件](http://127.0.0.1:4372/#interactions) 支持方向键切换标签和 Esc 关闭弹窗。切换作品会清除当前临时状态。
- [AI 能力清单](http://127.0.0.1:4372/#ai) 可复制核心摘要或单个模块的说明。其他视图的源码按钮展示依赖 Kit 的 HTML 与初始化 JS 片段。示例专用样式和海岸插画见 `playground.css` 和 `coast.svg`。

## 组件边界

复用文件在 [ui-kit](../../src/features/Artifacts/ui-kit/)。默认加载 `design-tokens.css` 和 `kit.css`，给作品根节点添加 `.neko`。用后置 CSS 或变量局部定制。自由创作时可省去这个类并自行定义视觉样式。

`mount(root)` 只增强根节点内的现有控件，返回当前作品的 Neko 实例。使用 `Neko.chart`、`Neko.table`、`Neko.icon` 和 `Neko.toast`，替换作品前调用 `Neko.destroy()` 并移除原内容。图标引用同文档的 SVG symbol，示例服务从项目已有的 Lucide 依赖按清单生成。自定义监听和动画由作品自行管理。

[manifest.mjs](../../src/features/Artifacts/ui-kit/manifest.mjs) 导出版本、组件分组、图标和图表名称、核心摘要 `summary` 以及分组说明 `help(name)`。该入口不依赖页面 DOM。未注入模型指令，未增加工具或接口。Token 成本和真实模型遵循率尚未测量。

本实验页仅渲染仓库内的固定示例。没有不可信脚本沙箱，禁止将用户、模型或外部输入作为 HTML 或脚本交给本页执行。

## 复验

保持预览服务运行，在 `frontend/` 另开终端执行以下命令。

```sh
pnpm exec vitest run src/features/Artifacts/ui-kit/kit.test.ts
node lab/neko-kit/verify.mjs 4372
```

浏览器检查需要本地 Playwright Chromium，使用模拟剪贴板和合成数据，检查交互、页面异常、意外请求和四种视口。截图保存在已忽略的 `.tmp/`。
