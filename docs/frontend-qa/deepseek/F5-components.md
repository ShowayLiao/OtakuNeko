# F5 · 按前端组件类型审查复用性

本轮交付一张有证据的矩阵。默认只读审计和写结论，不做全站改造。目标是让 L2 复用项目和成熟库的能力，减少样式、逻辑与 Token 开销。

## 小范围起步

先看 `frontend/package.json` 与实际 import，重点看 `src/components/chat`、`src/components/media`、`src/app/globals.css`、`src/components/chat/chat-surface.css`、`src/components/providers/LobeProvider.tsx`。搜索消费者、Props、Store 读写、网络调用、路由和副作用。按组件类型抽样，优先覆盖第一条推荐选择流程；确实缺能力再查其他目录。

| 类型 | 首选检查 | 要回答的问题 |
|---|---|---|
| 布局、容器、排版 | CSS Grid / Flex、InteractionPanel、已有 Typography | 窄屏能否换行，是否依赖聊天输入框位置 |
| 展示、反馈 | LobeHub UI、Ant Design 的标签、卡片、状态、表格 | 已有样式和可访问性是否足够，哪些字段要限制 |
| 输入与动作 | AskUserPanel、Button、单选、多选、Input | 能否复用展示控件，剥离等待、恢复、审批及提交命令 |
| 媒体 | MediaPoster、MediaPosterCard、MediaPosterGrid | 能否只用传入数据渲染，避免收藏写入或依赖资源权限 |
| 引用、放大 | ReferenceChipList、ReferenceDetail、Modal | 展示层是否可复用，如何保持焦点和同一份选择状态 |
| 可视化 | Recharts 声明及实际引用 | 有真实需求时再封装，按需加载 |
| 主题与动效 | Ant token、全局 surface、chat 变量、CSS Modules | 亮暗色、间距、圆角、焦点、动效冲突在哪里 |

## 评级与输出

A 直接复用；B 轻量适配；C 抽出展示层；D 保持业务专属；E 项目及现有库均缺失。评级应同时考虑视觉和能力边界。能在前端直接复用，不等于可以把全部 Props 开给模型。

建议写入 `docs/frontend-qa/genui-reuse.md`，每行说明「类型｜文件及导出名｜真实消费者｜业务依赖与副作用｜等级｜可开放的属性及事件｜最小工作量」。下方补不超过五条 Token 冲突、首批目录、确实缺失的能力和排除项。

已知候选仅作线索。InteractionPanel 有插槽；AskUserPanel 绑定 PendingQuestion；MediaPosterGrid 关联媒体模型；ReferenceChipList 使用既有引用结构；ApprovalPanel 和实际授权动作不开放。验证后再定级。已有库足够时不引入第三套 UI 库，避免全量包装第三方 API。

验收用两种组合推演同一套原语能否复用，例如「两部作品多选」和「实验工况多选」。两者都应能只替换数据和布局完成，且不需要给模型编写脚本的能力。没有实际消费者的抽象延后。
