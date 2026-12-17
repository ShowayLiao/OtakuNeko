# V1 独立审计与修复交接

2026-12-13 ｜ reviewId `v1-0c719bfb` ｜ HEAD `bde3333` ｜ **部分通过，允许本地体验。修复数据一致性后再接入真实 Agent。**

## 直接交给执行者

> 执行 docs/frontend-qa/deepseek/audit-v1/README.md 的 V1.1 修复。一次连续处理下面的 A、B、C，最后检查 D，保留 F1 的收益。先复现再修复，集中回归和一次简报。不得修改或跳过审计探针来获得通过。已有其他人的工作必须原样保留，不 checkout、不提交、不改后端或协议、不进入 V2。遇到局部环境阻塞先完成其他项。报告每项根因、改动、实际命令和退出码、未测项，附可供复核的本轮差异。

运行前读根及 frontend/AGENTS.md，沿用 RUN-V1 的并发保护和 `bench/review.mjs start/finish`。测试均用本地合成数据。下列行号按审计时文件记录，以符号定位为准。Lab 路径均相对 `frontend/lab/genui/src/`，正式端路径相对 `frontend/src/components/`。

## A　优先处理原型数据丢失与重置

| 优先级 | 复现与根因 | 修复要求 |
|---|---|---|
| 高 | `state/reducer.ts:143–149,386–408` 的提交 ID 用模块计数。重载后按相同步骤提交不同内容，ID 冲突，后一次覆盖已恢复的快照。模拟重载后两次只保留一条。 | 以会话内已有快照为约束分配稳定唯一 ID。由动作携带预生成 ID 或使用可恢复的序号，避免 reducer 依赖模块可变时钟。保留旧 ID 和旧内容。 |
| 高 | `components/LabApp.tsx:148–175,233–252` 读出选择后要等待卡片重播。播放第一段文字时、或切回 A 尚未播放又切去 B 时，`storage/persistence.ts:55–73` 仅导出已 ready 的卡片，覆盖了未重放的选择。快速 A→B→A→B→A 或重载后只播一段再刷新都会丢选择。 | 未恢复完的块保留已存选择。恢复完成后以当前块为准，显式清空也应生效，不能盲目合并导致旧值复活。保存 scope 区分会话和情景，不恢复自由输入。 |
| 高 | `components/LabApp.tsx:172–174,217–225` “重置本次会话”只重置内存，空状态又跳过写入。点击重置后立即刷新再播放，旧选择和提交记录复现。 | 明确清除此会话存储并清空待恢复值，保留其他会话和主题。仅阻止初始化空写不足以处理用户主动重置。 |
| 中 | `state/reducer.ts:186–203,262–275` 恢复日期只校验格式。超出 2026-12-01 至 2027-03-31 范围的 2032-07-01 也能进入提交草稿。 | 复用日期合法性与 min/max 校验，单选至多一项，按声明拒绝陈旧值。验证 UI、恢复、提交一致。 |

## B　补齐声明式界面的降级与组合

- **高，异常降级**　`spec/validate.ts:510–531` 通过普通对象下标找原语。未注册名称 `toString` 命中继承属性，触发 `definition.validate is not a function`。使用自有键判断或 Map。非法块变占位，不影响前后文，补流式链路测试。当前只接本地 fixture，没有发现真实远端执行。
- **中，跨块草稿**　`state/reducer.ts:457–490` 仅保留最后一次 stage。当前样例把多个控件放在同一个块，尚未证明两个独立块共同贡献。两个块分别选 12 月 21、24 日，第二次汇入后只剩 24 日。使用消息、块和控件标识区分来源，同源改选更新该来源，保留其他项和附言。移除、再提交及已提交快照均需回归。
- **中，多轮扩展前**　`state/reducer.ts:362–366`、`components/LabApp.tsx:182–196` 仅按 eventId 去重。两个不同回答各含事件 1，后一个被丢掉，与 lab README 声明的二元键不一致。渲染和调试面板统一按回答与事件标识去重。已有单回答 fixture 不会暴露此问题。明确 400 条窗口上限。
- 后两项为扩展场景测试，不能据此宣称现有演示主流程全部失效。

## C　正式端交互

1. **已复现**　`chat/ChatInput.tsx:281,302–305,367–370,388–406` 和 `ReferenceChipList.tsx` 的 enteringChipIds 只增不减。同实例发送后恢复原引用，已移除再挂载的 li 仍带 referenceChipEnter 类。仅记录实际被接受的新引用，移除、发送及动画结束清除，兼容禁用动效。用 [chip-case.txt](chip-case.txt) 加入现有 ChatInput 测试。jsdom 验证到错误类名，未观察浏览器实际动画。
2. **代码风险，未测真实网络**　`media/MediaDetailHost.tsx` 动态加载缺明确加载态，空闲预热的 import 未处理拒绝。慢网首开应有反馈，预热失败不打断聊天，首开失败能关闭并重试。测模块延迟、失败、关闭、A→B 最新目标。空闲回调可早于 2.5 秒，不能把延迟加载写成一定省流量。
3. **待实机确认**　`chat/index.tsx:1672–1729,3078–3088` 的帧调度器合并了普通跟随写入，距底不足 96px 时仍优先恢复跟随。测试上翻 40px 后收到增量、选中旧文、回到底部、切会话、移动键盘。确认抢滚再改，不凭假设重写滚动。

## D　修正性能结论

- 复核 `.tmp/f3-firstload.mjs` 的 clientModules 同步 chunk 并集，原报告前后 1139.1→784.5 KiB，gzip 378.7→259.1 KiB 只适用于这个集合。当前已有 index.html 有 28 个外链脚本，排除一个 noModule 后 27 个，合计 3652.1 KiB，逐文件 gzip 958.1 KiB。清单漏计了 15 个现代浏览器脚本。静态标签体积也不代表网络实传、执行时间或 LCP。
- 同一工作树快照只改 MediaDetailHost，分别干净构建到隔离输出，保留两份首页和统计。仓库根运行 `node docs/frontend-qa/deepseek/audit-v1/scripts.mjs <构建输出目录>`，省略目录默认 frontend/.next。分别记录冷缓存传输、空闲预热、首次详情打开与 LCP。此次两次隔离构建停在编译阶段，已中断，缺改前完整首页，撤回全首页提升 31% 的推断，不给新的百分比。
- F1 用 `node docs/frontend-qa/deepseek/bench/run.mjs` 复测 full，24 次更新，五轮中位数 10/100/200 条分别 35.8/63.6/91.3 ms。V1 起点已包含 F1，为 54.4/76.9/89.4 ms。200 条仅差 1.9 ms，未观察到新的 3×。F1 旧数字不能再算一遍。原渲染探针总调用是 2424→24，静态历史 2400→0；非单个增量的次数。

## 验收与证据

- 332→371 项时间窗快照，after 清单覆盖路径与审计时工作树 SHA256 一致。`MessageList.tsx` 窗口内还有网页来源展示等改动，不能都归于 V1。清单不覆盖所有配置及文档，也不能证明所有并行提交归属。
- 以下从仓库根执行。新增 8 项验收探针位于 [genui.test.tsx](genui.test.tsx)，运行器在 frontend/.tmp 中创建独立目录。当前 exit 1，8 项失败，对应 A 四条、B 三条，其中重播覆盖有两项。修复后期望全部通过。另有 C 的一项恢复动画用例，当前失败。不要把这些测试计入原套件通过数。

```powershell
node docs/frontend-qa/deepseek/audit-v1/run.mjs
node docs/frontend-qa/deepseek/audit-v1/scripts.mjs
node docs/frontend-qa/deepseek/bench/run.mjs
git diff --check -- frontend
Push-Location frontend
Get-Location
$env:TEMP=(Resolve-Path .tmp).Path
$env:TMP=$env:TEMP
node node_modules/vitest/vitest.mjs run --config lab/genui/vitest.config.ts
node node_modules/vitest/vitest.mjs run src/components/chat/MessageList.test.tsx src/components/chat/MessageList.memo.test.tsx src/components/chat/ChatInput.test.tsx src/components/chat/index.test.tsx src/components/chat/references.test.ts src/components/chat/ActivityTimeline.test.tsx src/components/chat/followScroll.test.ts src/components/media/MediaDetailHost.test.tsx src/components/media/MediaDetailModal.test.tsx
node node_modules/typescript/bin/tsc --noEmit --incremental false
node node_modules/typescript/bin/tsc -p lab/genui/tsconfig.json --noEmit --incremental false
Pop-Location
```

现有 9 文件 173 项、原型 8 文件 62 项及两次类型检查、bench、diff 检查、脚本体积统计均 exit 0。现有套件出现 jsdom 伪元素和 Ant Design 弃用提示。真实浏览器未连通，动效时序、滚动、LCP、真实交互及首开体验 NOT RUN。上述验收独立于 DeepSeek 报告，不修改应用和正式测试。
