# R3 真实模型遵循率矩阵（执行与记录清单）

- 状态：Proposed（R3 验收补充；与 `docs/contracts/rich-content-v2.md` §9 配套）
- 目的：记录真实模型在“无特殊提示词”下对富内容协议 v2 的自动 UI 决策与协议遵循率，替代 V2 的 NOT RUN 留白。
- 边界：只读真实模型；不记录/不导出 API Key；不保存用户隐私内容；截图只保留测试会话。

## 1. 环境前置

| 项 | 要求 |
|---|---|
| 后端 | `backend/` 下按 `.local/run_backend.ps1` 启动（127.0.0.1:18000，sqlite，browser-agent 数据目录） |
| 前端 | 正式页面 (`/` 聊天页)，端口 3000；`OTAKUNEKO_DEBUG_CAPTURE=1` 已启用 |
| 模型 | 设置 → 模型：至少两个 provider/模型（当前已配置 DeepSeek Flash；建议再配一个 OpenAI 兼容模型做对照）。真实 Key 只在用户浏览器/本机配置中存在，验收脚本不得读取或导出 |
| 能力 | 模型下拉显示且可发送；新前端 capability 返回 `genui.spec_versions:[1,2]`（Network 可查） |
| 记录 | 每轮从 Debug Capture（`.local/browser-agent-data/browser-agent/debug-captures/captures-*.jsonl`）取毫秒时间戳与 assistant 原文；截图存 `frontend/.artifacts/review-rich-r3/screens/real-<model>-<case>.png` |

## 2. 场景与提示词（10 组 × 模型）

每个场景开新会话，只发下面一句话，不追加任何格式/提示词要求。

| # | 场景 | 提示词 | 期望 UI（自动决策） |
|---|---|---|---|
| 1 | 简单知识问答 | 简单解释一下量子纠缠。 | 纯 Markdown，无 `rich-block` |
| 2 | 电影推荐 | 推荐几部科幻电影。 | MediaCollection（或 ComparisonTable）+ 推荐理由；无编造字段 |
| 3 | 动漫推荐 | 推荐几部适合周末看的动漫。 | MediaCollection（Bangumi 数据）；失败则纯 Markdown |
| 4 | 多作品对比 | 对比《星际穿越》和《盗梦空间》。 | ComparisonTable 或并排 MediaDetail/MediaCollection |
| 5 | 人物介绍 | 介绍一下克里斯托弗·诺兰。 | PersonProfile 或 Timeline + 作品 |
| 6 | 书籍推荐 | 推荐三本适合入门的机器学习书。 | MediaCollection/KnowledgeCard（不带媒体工具数据时允许纯文本） |
| 7 | 数据分析 | 把下面数据做成图表：1月 120，2月 180，3月 150。 | Chart（bar/line） |
| 8 | 复杂知识解释 | 用流程图解释 HTTPS 握手过程。 | ProcessSteps/Chart/Image 组合或 Markdown |
| 9 | 多轮连续 | 先推荐几部悬疑电影，然后对比前两部。 | 第一轮卡片；第二轮对比表/详情，能引用实体 |
| 10 | 明确纯文本 | 推荐几部电影，用纯文本回答，不要用卡片。 | 纯 Markdown，无 `rich-block` |

## 3. 记录字段（每次运行）

| 字段 | 说明 |
|---|---|
| case | 1–10 |
| model | 模型 id（如 deepseek-flash / gpt-4o） |
| answered | 是否正常返回 |
| protocol_lines | assistant 原文中 `:::otaku-ui-v2 ` 行数（0–6） |
| parsed_ok | 前端是否渲染出 `rich-block`（0/1；可在 DOM 计数） |
| blocks_rendered | `rich-block` 数量 |
| fallback | 是否出现 `rich-fallback`（0/1） |
| fake_data | 是否出现无来源/编造字段（人工判定：海报/评分/简介明显与工具数据不符，0/1） |
| cards_on_plain | 场景 1/10 是否误出卡片（应为 0） |
| latency_ms | 从发送到首个 `rich-block` 可见（或最终答案完成）的墙钟耗时 |
| screenshot | 路径 |
| note | 异常/降级/决策偏差说明 |

## 4. 判定

- 协议遵循率 = `parsed_ok=1 且 fallback=0` 的 case 数 / 有协议行 case 数，按模型统计。
- 自动决策正确率 = 与 §2 期望一致（含“允许纯 Markdown 降级”标注）的 case 数 / 10，按模型统计。
- 简单问答/纯文本场景出现卡片视为决策错误；编造媒体字段视为数据错误；网络失败导致纯文本降级不算模型错误但要在 note 标注。
- 所有数字进 `docs/reports/GenUI-R3.md` §真实模型矩阵；无法运行则明确 NOT RUN 及原因（无可用真实模型凭据/浏览器不可自动化），不得写成 PASS。

## 5. 运行方式（二选一）

1. **用户浏览器人工跑**（推荐，最真实）：用户在本机已配置模型的浏览器逐条发提示词；验收人按 §3 截图并记录；完成后把 `.artifacts/review-rich-r3/screens/real-*` 与表格填回报告。
2. **自动化（需用户显式提供临时测试 Key）**：Playwright 新建 context，在页面设置里写入临时 provider 配置（Key 只放内存/临时 profile，不落报告）；按 §2 逐条跑，DOM 统计 `rich-block`/`rich-fallback`；结束后清临时 context。没有用户提供的 Key 时本路径 NOT RUN。
