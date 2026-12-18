# Bangumi 观众评价工具 v1.1：参数化分页

## 1. 目标

`bangumi.reviews` 原来一次调用同时抓「短评页 + 长评页」并按固定上限截断，模型无法决定看哪一类、翻哪一页、是否继续要。v1.1 把它改成**一次调用只取一页、参数由模型决定**的工具，并在结果里给出分页信息，让模型自行判断是否值得再取一页或换筛选。

## 2. 契约（capability_version `1.0.0` → `1.1.0`，action 仍为 `fetch`）

输入：

| 参数 | 类型 | 约束/默认 | 说明 |
| --- | --- | --- | --- |
| `subject_id` | integer | 必填，1–2147483647 | 条目 id |
| `section` | enum | `comments` \| `reviews`，默认 `comments` | 短评或长评 |
| `page` | integer | 1–10000，默认 1 | 页码 |
| `limit` | integer | 1–50，默认 20 | 本页最多返回条数（一页短评 20 条、长评 10 条） |
| `interest_type` | enum | `all`/`wishes`/`collections`/`doings`/`on_hold`/`dropped`，默认 `all` | 仅 `comments` 有效；`reviews` + 非 `all` 直接报 `invalid_arguments` |

输出（`output_schema` 保留两个数组的完整形状，实际只填请求的那一个）：

```json
{
  "subject_id": 253,
  "section": "comments",
  "page": 1,
  "total_pages": 239,
  "has_more": true,
  "comments": [
    {"author": "…", "status": "看过", "posted": "2026-10-31 19:41", "content": "…"}
  ]
}
```

`section=reviews` 时键为 `reviews: [{title, summary, author, posted}]`，`summary` 仍截断到 300 字 + `...`。

## 3. 行为

- 每次调用只发**一个** HTTP 请求：`https://bgm.tv/subject/{id}/comments?page=N[&interest_type=X]` 或 `https://bgm.tv/subject/{id}/reviews?page=N`；不再并发抓两页。
- `total_pages` 从页脚 `.p_edge`（`( 1 / 239 )`）解析；页面没有翻页器（单页或已到边界）时记为 1。`has_more = page < total_pages`。
- 页码超过总页数时 bgm.tv 返回 200 + 空列表（页脚仍显示 `(240 / 239)`），工具如实返回空 `items` 且 `has_more=false`，不伪造错误。
- 短评解析只取 `p.comment` 文本，作者/状态/时间分别从 `a.l`、非 `@` 的 `small.grey`、`@` 后的 `small.grey` 取得；长评作者与时间来自 `.tools .time`（`\d{4}-\d{1,2}-\d{1,2} \d{1,2}:\d{2}`）。
- 删除了原先「短于 15 字丢弃」的隐藏过滤：是否采信由模型决定。
- 错误映射不变：404 `not_found`、400/422 `invalid_arguments`、429 `rate_limited`、其它 `upstream_unavailable`、超过 512 KiB `result_too_large`；失败结果不回声参数或上游内容。

## 4. 改动文件

| 文件 | 改动 |
| --- | --- |
| `backend/src/otakuneko_backend/bangumi_agent_tools.py` | 新常量/参数校验 `_ReviewsQuery`、`_total_pages`、`_parse_comments`/`_parse_reviews`（结构化元数据）、`_reviews_url`、单请求 `invoke`；`_matches` 支持按 capability 版本匹配 |
| `backend/src/otakuneko_backend/browser_agent.py` | 系统指令说明「一次一页、可换页/换筛选、按 `total_pages`/`has_more` 自行决定是否继续」及结果不可信 |
| `backend/tests/backend/unit/test_bangumi_agent_tools.py` | 按真实页面结构重写 fixture（`p.comment`、`small.grey`、`p_edge`），覆盖短评/长评分页、`interest_type`、默认值、无翻页器、末页、非法参数、错误映射、超大页 |
| `backend/tests/backend/integration/test_browser_agent_bangumi_tools.py` | reviews 提案使用 `1.1.0` 与新参数，只断言一次 bgm.tv 请求 |
| `docs/reports/Bangumi-Official-API-Tools-v2.md` | reviews 行改为 v1.1 语义并链接本报告 |

前端无需改动：`TOOL_DISPLAY_NAMES` 只按 capability id 展示名称，不感知参数。

## 5. 验证（2026-11-21，Windows，`backend/` uv 环境）

| 命令 | 结果 |
| --- | --- |
| `uv run --locked python -m pytest tests/backend/unit/test_bangumi_agent_tools.py tests/backend/integration/test_browser_agent_bangumi_tools.py -q -p no:cacheprovider --basetemp=.artifacts\pytest-bgm-03` | **PASS**：69 passed，exit 0（文件沙盒下 pytest 无法枚举/清理自建临时目录，报 WinError 5；该次在非沙盒模式下执行） |
| `uv run --locked python -m ruff check <4 个改动文件>` | **PASS**：All checks passed，exit 0 |
| `uv run --locked python -m ruff format --check src tests/backend scripts` | **FAIL（既有漂移，非本次引入）**：ruff 0.17.3 下 29 个文件会被重排，含大量未改动文件；本工具文件在 HEAD 基线同样不满足该版本格式 |
| `uv run --locked python -m mypy --strict src/otakuneko_backend` | **PASS**：Success，15 source files，exit 0 |

改动前的真实页面探测（subject 253，经 `http://127.0.0.1:7890`）：短评 20 条/页、239 页；长评 10 条/页、14 页；`interest_type=collections` 第 2 页页脚 `(2 / 218)`；`dropped` 只有一页时**无** `.p_edge`；`comments?page=240` 页脚 `(240 / 239)`、0 条。

## 6. 已知风险与限制

- 解析依赖 bgm.tv 现行 HTML（`#comment_box .item p.comment`、`#entry_list .item`、`.p_edge`、`.tools .time`）；页面改版会导致条目为空或 `total_pages` 回退为 1，需要重新核对选择器。
- 未解析「剧透折叠」与点赞数；如后续需要，应新增字段而不是把标记塞进 `content`。
- `interest_type` 只对短评生效（长评页无该筛选）。
- 实际抓取节奏与页数上限由模型决定，`RunBudget.max_tool_calls=8` 仍是最终约束；本次未调整预算。
