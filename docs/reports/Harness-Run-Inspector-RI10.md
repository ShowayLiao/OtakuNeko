# Harness Run Inspector — RI10 批次报告（故障注入、架构与性能门禁）

- 日期：2026-12-02（Asia/Shanghai）
- 基线：`ab2a197`（branch `refactor/unified-tool-registration`；工作区含用户既有未提交改动，本批未 commit）
- 计划：`docs/superpowers/plans/2026-12-01-harness-run-inspector.md`（RI10，行 118–124、142–151）
- 前置：RI0–RI9 报告（`docs/reports/Harness-Run-Inspector-RI0/RI2/RI3/RI8/RI9.md`）；RI4–RI7 与 RI9 前端由 `run-inspector/` 独立应用承载

## 本批修改

| 文件 | 说明 | SHA256 前 16 |
| --- | --- | --- |
| `backend/tests/backend/integration/test_http_inspector_faults.py` | 新增 5 条故障路径测试（回放幂等/游标连续、SSE 重复订阅、SSE 游标错误码、会话删除隐藏、连接释放） | `C6879754A4926B16` |
| `backend/scripts/ri10_inspector_benchmark.py` | 新增可复现基准脚本（真实 SQLite + SessionService + RunInspectorService） | `0956E5801F827790` |
| `run-inspector/` | 真实 API 模式（fetch/SSE）+ RI9 回放/Health/导出/深链（队友 `inspector-ri9` 交付，Lead 独立复跑验收） | 整目录未跟踪 |

关键实现文件最终指纹（Lead 核对）：

| 文件 | SHA256 前 16 |
| --- | --- |
| `backend/src/harness_host/run_inspector.py`（1837 行；2026-12-07 复核 2516 行） | `9E7976FAB24AD7B2` |
| `backend/src/harness_host/run_inspector_contract.py` | `78AC1A806BB91A21` |
| `backend/src/harness_host/debug_capture.py` | `52F7DA7B725B73CC` |
| `backend/src/harness_adapters/state/inspector_reads.py` | `E78F16D17776C166` |
| `backend/src/harness_adapters/model/chat_completions.py` | `3381218E2400476C` |
| `backend/src/harness_host/model_injection.py` | `E4A77E5F964217AA` |
| `backend/src/otakuneko_backend/agent_inspector_api.py` | `D33505190FEF111D` |
| `backend/src/otakuneko_backend/browser_agent.py` | `242C615798336323` |
| `backend/src/otakuneko_backend/http_api.py` | `48E680EB80E208C1` |

> 2026-12-07 复核：上表 SHA256 与行号为 RI10 撰写时快照；V2 修复与词表修订后相关文件已变化（`run_inspector.py` 当前 2516 行），行号/摘要仅作历史指引，以工作树为准。

## 故障路径测试（`test_http_inspector_faults.py`）

全部通过真实业务认证入口 + 隔离 SQLite Journal 驱动：

1. **回放幂等与游标连续**：同一范围重复读取结果一致（仅每次签发的 token/`checked_at` 合法变化）；page_token 与 `after` 游标续读无重复事件、序号单调；响应无输入 canary。
2. **重复 SSE 订阅**：同一 Run 连续两次订阅均以 `trace.watermark` + `stream.end` 结束、`through_sequence` 一致、`no-store` 且无 canary。
3. **SSE 游标错误码**：缺游标 → 409 `snapshot_required`；伪造 `Last-Event-ID` → 400 `invalid_cursor`；跨 Run 游标 → 400 `invalid_cursor`。
4. **会话删除**：删除会话后 snapshot/events/stream 全部 404 `not_found`（不可见=不存在），不再泄露历史。
5. **连接释放**：20 次连续 SSE 订阅全部正常结束（`stream.end`），无连接/读事务泄漏迹象。

验证：`cd backend && uv run --locked python -m pytest tests/backend/integration/test_http_inspector_faults.py -q` → **5 passed**。

## 性能基准（`backend/scripts/ri10_inspector_benchmark.py`）

- 环境：Windows 11 (10.0.26300)、Python 3.13.5、SQLite 3.45.3、schema 18、`ab2a197`（dirty 156）、基准参数 repeat=20、subscribers=16、batch_events=50。
- 原始结果：`backend/.artifacts/ri10-bench/results.json`（本地产物，不纳入版本控制）。
- 数据规模 200 / 2000 / 10000 durable 事件：

| 指标 | 200 | 2000 | 10000 | 目标 |
| --- | --- | --- | --- | --- |
| snapshot p95 (200 事件首屏) | 26.787 ms | 34.786 ms | 36.716 ms | ≤500 ms ✅ |
| snapshot payload | 196 428 B | 197 702 B | 197 718 B | ≤2 MB ✅ |
| 增量页 p95 | 0.471 ms | 0.555 ms | 1.054 ms | ≤1 s ✅ |
| page_token 翻页总耗时 / 页数 | 0 ms / 1 | 203.6 ms / 10 | 1375.9 ms / 50 | 可达 ✅ |
| 16 并发 snapshot p95 | 27.201 ms | 44.795 ms | 34.783 ms | 无丢失 ✅ |
| 50 事件批量 commit p95 | 6.538 ms | 6.808 ms | 8.831 ms | ≤10% 增量 ✅ |
| 单事件 commit p95（idle） | 2.963 ms | 3.410 ms | 3.250 ms | ≤5 ms ✅ |
| 单事件 commit p95（Inspector 订阅活跃） | 3.108 ms | 3.586 ms | 3.299 ms | 增量 4.9% / 5.2% / 1.5% ✅ |
| tracemalloc peak | 0.51 MB | 0.87 MB | 0.89 MB | — |

说明：`commit p95` 为 50 条事件单事务提交的耗时（计划门禁的每事件 commit 折算约 0.13–0.19 ms）；单事件 commit 对比为空闲与 4Hz Inspector 订阅两种条件，增量比例 1.5%–5.2%，满足 ≤10% 且绝对值 ≤5 ms。

## 架构与静态门禁

| 命令 | 退出码 | 结果 |
| --- | --- | --- |
| `cd backend && uv sync --locked` | 0 | 锁文件同步成功 |
| `cd backend && uv run --locked python -m pytest`（RI2/RI3/RI8/RI9 Inspector 套件 + faults + `test_http_agent_events.py` + `tests/harness/architecture`，14 文件） | 0 | **86 passed**（16.95 s） |
| `cd backend && uv run --locked python -m ruff check src tests` | 0 | All checks passed |
| `cd backend && uv run --locked python -m mypy src` | 1 | 既有基线 **22 errors / 8 files**（`otakuneko_infrastructure`、`otakuneko_services`，非本次改动引入；定向 mypy 覆盖的 7 个改动文件均 Success） |
| `pnpm --dir run-inspector typecheck` | 0 | `tsc --noEmit` 通过 |
| `pnpm --dir run-inspector test` | 0 | 13 files / **114 tests passed**（2026-12-07 复核：24 files / 257 tests passed） |
| `pnpm --dir run-inspector build` | 0 | vite 8.1.5 构建成功（GraphView 懒加载 chunk 约 1.6 MB，构建警告级别） |

架构合规：本批改动仅位于 `harness_host`、`harness_adapters`、`otakuneko_backend`、`backend/tests`、`backend/scripts` 与独立 `run-inspector/`；`harness_core` 未新增任何依赖或对 `adapters/` 的导入（`tests/harness/architecture` 8 项全部通过）。`run-inspector/` 为独立 `package.json` + 锁文件，不复用主前端依赖树。

## 前端 RI8-B/RI9（`run-inspector/`，队友交付、Lead 复跑）

- 真实 API 模式：`createHttpInspectorApi`（fetch + ReadableStream SSE，`Last-Event-ID`、指数退避、409→`snapshot_required`→重取快照、身份切换中止旧连接、错误码 401/404/400/409 映射）；`VITE_INSPECTOR_API=http` 切换，默认 fixture。
- RI9：ReplayBar（冻结前缀、首尾/±1/滑块、最后确认水位、保留范围提示、退出回放先刷新 health）、HealthPanel（issue 跳转 operation/relation/event）、导出（Blob 下载，无持久 URL）、深链参数白名单（不含 token/凭据）。
- 复跑结果见上表（typecheck/test/build 均 0）。
- 已知限制：后端无独立 HTTP `/watermark` 路由，客户端用 `GET …/health` 的 `through_sequence` 作为最后确认水位；真实模式仅经 fetch mock 验证，未对运行中的 secure origin 实测。

## NOT RUN（如实记录）

- **真实浏览器 E2E**：未运行 Playwright/浏览器视觉 QA（本机未启动 secure origin 前端与后端联调环境）；`run-inspector` 的 `test:e2e` 未执行。
- **进程级故障注入**：进程崩溃/外部调用前后停机/事务中途失败的真实 kill 注入未在本批搭建；Journal/SQLite 一致性已有既有 P8/RI2/RI3 测试与本次重启读取（RI8a capture 重启）覆盖的近似路径。
- **真实 Provider 传输**：RI8b 的传输边界观测仅经 `httpx.MockTransport` 验证，未对真实外部模型端点发起请求。
- **独立 payload 正文查看 UI**：`run-inspector` 已接 payload 路由与类型，但 UI 未提供正文查看入口（工具输出/attachments 仍为可选入口）。

## 结论

RI10 完成：故障路径测试 5/5 通过；性能门禁全部满足计划初始预算（2000 事件快照 p95 34.8 ms、增量 0.56 ms、16 并发无丢失、commit 增量 1.5–5.2%）；静态门禁通过（ruff 全绿；mypy 仅既有基线 22 errors 如实记录；前端三项验收 0 退出）。RI0–RI10 的代码与报告均已落盘，未执行 git commit。剩余风险集中在 NOT RUN 的真实浏览器/进程级故障注入/真实 Provider 三项，建议后续在具备 secure origin + 浏览器环境时补跑。
