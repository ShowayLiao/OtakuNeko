# V1.1 独立复审及下一轮执行入口

2026-12-13 · HEAD `bde3333` · 结论为原验收回归通过，原型有条件通过。可以并行设计 V2 契约。先修复下面四类问题再复用数据层，当前不要接真实 Agent。

## 可复制给 DeepSeek

> 先按根目录与 frontend/AGENTS.md 保护已有改动。只执行 docs/frontend-qa/deepseek/audit-v11/README.md 的 A–D，作为同一次小修连续完成。只改 frontend/lab/genui 相关实现与永久回归用例，纠正相应报告。不要修改审计探针，不改正式聊天、后端和线上协议，不提交，不开始 V2。改前、改后各运行一次新增五项，最后统一运行旧八项、lab 套件、类型检查和改动文件 lint。保留已有行为和并发工作，报告实际退出码、变动和未验证项。不要为例子写特判。无需再次全站审计。

## 复审发现

路径相对 `frontend/lab/genui/src/`。新增 [5 项验收用例](genui.test.tsx) 均复现，退出码 1。前两项操作真实 LabApp，后三项使用合法组件和测试数据验证状态层，不能据此声称正式聊天丢失数据。

### A · 高，切换场景会清空原型选择和已提交快照（两项）

- 作品比较 → 选择作品 → 汇入 → 发送 → 切到实验工况并播放 → 回作品比较并播放。原有一条提交消失。实验工况 → 选择高温低湿 → 刷新并重新播放 → 回到实验工况，选择丢失。
- `components/LabApp.tsx:142,154–182,227–253` 初始化固定使用 comparison。handleScenarioChange 先 clearSession，再通过 resetLocalStream 再次清除，没有实现报告中所说的“保存当前并读取目标”。`storage/persistence.ts:23,171–225` 只按 sessionId 存一份，scenarioId 仅作读时过滤。旧存档缺 scenarioId 时被接受，和报告的“拒绝旧存档”也不一致。
- 最小修复。把“清空当前工作区视图”与“用户明确重置持久化数据”分开。按 sessionId 和 scenarioId 分区，切换时保存旧组合，读入目标组合后再启动回放。避免旧状态被写入新键。保留不同会话、场景隔离，选择恢复不能要求持久化自由文本。明确无场景旧存档的处理规则。重置本次会话只删该会话的存档，清空全部只影响实验命名空间。
- 回归覆盖场景往返、非默认场景刷新、场景和会话交错、部分回放时切换及显式重置。不要通过取消场景切换功能解决。

### B · 高，清空选项后重新汇入仍会发送旧值（一项）

`state/reducer.ts:514–542` 在 resolved.items 为空时直接返回旧状态。合法的仅多选组件选 X → 汇入 → 取消 X → 再点汇入 → 确认，仍提交 X。现有默认日期可能掩盖此问题。应先区分非法来源与合法空选。合法空选更新时仅删除该来源贡献，保留其他块及附言，无剩余项时不能发送。新增多来源时清空单个来源的用例。

### C · 中，恢复时单选仍可多选（一项）

`state/reducer.ts:205–225` 仅限制日期数量，未按 control.multiple 约束选择数量。给单选 mood 恢复两个合法选项，状态保留两个，渲染层按 includes 标记两个选中。对声明为单选的多个不同值回退默认或空，并验证恢复、手动输入、汇入及提交一致。默认值校验已存在，但不能覆盖恢复路径。

### D · 中，事件去重键仍可能碰撞（一项）

`state/reducer.ts:390–399` 的冒号拼接把 `("r:1","2")` 与 `("r","1:2")` 都编码为 `r:1:2`。两者均通过 `stream/events.ts` 现行校验，第二条被静默丢弃。使用无歧义元组编码，区分 ignored 和普通事件。保持同一回答事件去重、跨回答可复用 ID 和 400 条窗口不变。同步调整断言旧内部键格式的实现测试，保留行为断言；审计探针不变。

## 进入 V2 前记录的设计风险

- 草稿合并时 contributions 保留来源，提交后 `CommittedChip` 只有 controlId、value、label、kind。`components/ComposerPanel.tsx:41,66` 仅展示最后一个来源，列表 key 也只用控件和值。跨块同名同值时来源不明确。V2 正式协议应保留每项来源消息、实例与控件标识，避免依赖显示文本反推。此项不要求现在改 API。
- 正式端媒体加载占位声明 aria-modal，尚未证明加载期间的焦点管理、Esc 关闭和真实分块失败后重试成功。现有失败测试的 mock 一直抛错，只证明可再次尝试和关闭。浏览器可用时验证慢网、失败后恢复、A→B 快速切换及上翻跟随。此次不为此阻断原型修复。

## 独立证据与可复现命令

V1 原始 after 清单与补充 before 的 SHA256 完全一致。371→374 条，18 条新增或变化，清单覆盖的 374 个当前文件哈希全部匹配。范围不含全部配置、文档或后端。原 8 项探针的 genui.test.tsx 与上次实际执行副本哈希相同。

```powershell
# 以下从仓库根目录执行。记录每条命令的 $LASTEXITCODE
node docs/frontend-qa/deepseek/audit-v11/run.mjs
node docs/frontend-qa/deepseek/audit-v1/run.mjs
node docs/frontend-qa/deepseek/audit-v1/scripts.mjs
node docs/frontend-qa/deepseek/bench/run.mjs
git diff --check -- frontend
Push-Location frontend
Get-Location
$env:TEMP=(Resolve-Path .tmp).Path
$env:TMP=$env:TEMP
$env:TMPDIR=$env:TEMP
node node_modules/vitest/vitest.mjs run --config lab/genui/vitest.config.ts
node node_modules/typescript/bin/tsc -p lab/genui/tsconfig.json --noEmit --incremental false
node node_modules/typescript/bin/tsc --noEmit --incremental false
node node_modules/vitest/vitest.mjs run src/components/chat/MessageList.test.tsx src/components/chat/MessageList.memo.test.tsx src/components/chat/ChatInput.test.tsx src/components/chat/index.test.tsx src/components/chat/references.test.ts src/components/chat/ActivityTimeline.test.tsx src/components/chat/followScroll.test.ts src/components/media/MediaDetailHost.test.tsx src/components/media/MediaDetailHost.failure.test.tsx src/components/media/MediaDetailHost.loading.test.tsx src/components/media/MediaDetailModal.test.tsx
Pop-Location
```

| 项目 | 本次结果 |
|---|---|
| 上轮独立验收 | 8/8，退出 0 |
| 原型与正式定向测试 | 74/74、180/180，退出 0。曾有 2 个审批时序超时的日志，本次未复现，不足以确定原因 |
| 两套类型、差异检查 | 均退出 0 |
| 引用恢复、动画回调补测 | 2/2 通过。默认 jsdom 事件未触发，测试环境在 React 初始化前补 AnimationEvent 后派发冒泡事件通过。仅验证状态，未验视觉 |
| full 中位数，24 次增量 | 10/100/200 条分别 37.8/65.2/88.2 ms，退出 0。上轮独立 35.8/63.6/91.3 ms，维持同一量级 |
| 已有首页脚本统计 | 排除 noModule 共 28 个，3653.9 KiB raw、959.1 KiB gzip，退出 0。报告所列旧版 3837.8/1020.2 KiB 按此推算下降 4.79%/5.99%。旧构建未独立重建，日志仅供参考 |
| 浏览器和构建 | 浏览器连接不可用，真实动效、滚动、LCP、传输 NOT RUN。本轮查阅生产构建日志及产物，未重跑正式构建与完整 ESLint |

本轮审计只新增本目录材料，原有应用代码和回归测试未修改。
