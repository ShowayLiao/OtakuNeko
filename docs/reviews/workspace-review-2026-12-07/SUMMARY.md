# 当前工作区代码审查总结（2026-12-07）

> 执行协议：[README.md](README.md)｜恢复点：上一个 review 收尾提交 `ab2a197`（2026-11-30 16:57）之后的全部改动。

## 1. 范围与基线

- 审查对象：当前工作树 = `HEAD da5514c` + 未提交 tracked 改动 + untracked 源码/文档/数据。
- 起点：`ab2a197`（上一轮 review 的修复收尾）。本轮补审其后的三条并行流：
  - 已提交增量 `ab2a197..HEAD`：114 files / +57,716 / -59（其中 `benchmarks/cache-v2` 54 files/39,689 行为数据；`backend/benchmark` 13 files/7,252 行为代码；commit `2135125` 遥测、`da5514c` benchmark 冻结）。
  - 未提交 tracked：133 files / +30,848 / -21,427，但几乎全部由 CRLF 噪声贡献；`git -c core.autocrlf=false diff --ignore-cr-at-eol` 后真实为 +10,201 / -780，另删除 `backend/src/harness_core/ports/context_provider.py`（ADR-0033 统一 context contribution）。
  - untracked：约 227 files（run-inspector 前端 ~27.8k 行、测试 ~23k 行、evals 数据 ~6.6k 行等）。
- 方法论：Lead 生成 473 条 manifest（`.artifacts/review-2026-12-07/B01..B10-files.md`），按 10 批分派 8 名 reviewer，Lead 独立复核阻塞项并运行统一门禁；只读审查，唯一写权限为本轮报告与 `.artifacts/`。二进制/截图/凭据残留/journal 归入 [NON-SOURCE.md](.artifacts/review-2026-12-07/NON-SOURCE.md)，仅做卫生检查。
- 已知环境噪声：backend `.pytest_cache` ACL `WinError 5`、Windows IPv6 fixture、CRLF 整文件 diff、run-inspector vite 在受限沙盒 spawn EPERM（`scripts/sandbox-compat.cjs` 仅中和 `net use` 探测）。这些不构成本轮代码结论。

## 2. 统一门禁结果（实际命令与退出码）

命令均在 `backend/`（`uv run --locked --no-sync python ...`，`UV_CACHE_DIR` 指向 `.artifacts`）或 `frontend/`、`run-inspector/` 下执行；日志见 `.artifacts/review-2026-12-07/verify/`。

| 门禁 | 命令 | 结果 |
| --- | --- | --- |
| Ruff | `python -m ruff check src scripts` | **EXIT 1**：4×E501，全部在新文件 `backend/scripts/ri10_inspector_benchmark.py:130,162,182,255`（line-length=100）。既有 `harness_adapters/state/schema.py:278` 旧问题未变。 |
| mypy | `python -m mypy src` | **EXIT 1**：24 errors / 9 files（旧轮 23）。新增仅 `otakuneko_services/catalog.py:688`（Returning Any from `ProviderDescriptor \| None`）与 `:705`（Need type annotation for "capabilities"）。 |
| pytest（全量） | `python -m pytest -v -p no:cacheprovider --durations=25` | **NOT COMPLETE**：3,301 tests；25 分钟仅到 15%（browser-agent 集成段 CPU 密集），主动中止并记录已见失败。已复现：`backend/tests/backend/contracts/test_user_settings.py::test_agent_mcp_toggle_updates_only_the_selected_first_party_service`（EXIT 1）与 `backend/tests/backend/integration/test_http_media.py::test_local_catalog_search_and_first_party_mcp_toggle_use_v2_business_routes`（EXIT 1），二者同根因：`otakuneko_services/settings.py` 新默认值加入 `otakuneko-personal=True`、`otakuneko-tmdb=False`，测试仍断言旧两服务字典。`test_http_agent_api.py` 的单文件运行 1 failed/43 passed（`saved_preference...` 的 `Fake Model was not called` 3s 超时；单测连跑 3 次 3/3 失败、与其它用例同跑时通过 → CPU 竞争下时序 flaky，待修复）。 |
| 前端 tsc / lint | `pnpm run typecheck` / `pnpm run lint` | **EXIT 0 / EXIT 0**。 |
| 前端 vitest | `pnpm run test` | **1 failed / 719**：`frontend/src/components/chat/ChatInput.test.tsx:568`（B08 已定位：未提交的 `ChatInput.tsx` 引入 `ComposerTopSlot` 包裹层，slot 的 `parentElement.nextElementSibling` 变为 null；视觉顺序与 `sendPaused` 行为未变，属测试断言与 DOM 结构脱节，非产品缺陷；修复=更新断言或加 wrapper testid）。 |
| run-inspector tsc / vitest | `pnpm run typecheck` / `pnpm run test` | **EXIT 0 / EXIT 0**（配置/脚本齐全，但构建文件未跟踪，见 §5）。 |
| Benchmark 定向测试 | `python -m pytest tests/harness/benchmark -q` | **177 passed, EXIT 0**（B09 执行；其中 5 个 context 测试 58 passed）。 |
| CI 命令 dry-run | `evaluate.py context run --suite full --profile full --dry-run` | **EXIT 2**（`suites/full/suite.json` 不存在）；`--suite context-v1 --profile full` **EXIT 0**（10 cases / 23 model calls）→ 工作流两处命令无效（B10-1）。 |

> 说明：门禁的阻塞结论来自真实失败复现；全量 pytest 未跑完作为覆盖缺口如实记录，不用“定向子集全绿”冒充全量通过。

## 3. 批次结论总表

| 批次 | 范围 | verdict | 阻塞 | 非阻塞 | 报告 |
| --- | --- | --- | --- | --- | --- |
| B01 | 统一 context contribution（未提交 harness 流，ADR-0033） | pass | 0 | 8 | [B01.md](B01.md) |
| B02 | 模型用量遥测（commit 2135125）+ RunUsage 前端 | pass | 0 | 9 | [B02.md](B02.md) |
| B03 | Run Inspector 后端 `harness_host` + 集成测试 + ADR/契约 | **blocked** | 1 | 13 | [B03.md](B03.md) |
| B04 | Run Inspector 前端数据层（api/graph/sequence/stores/lib） | conditional | 5 | 16 | [B04.md](B04.md) |
| B05 | Run Inspector 前端 UI（components/App/styles） | pass | 0 | 15 | [B05.md](B05.md) |
| B06 | 业务 Service/Infrastructure/TMDB 源/迁移 | pass | 0 | 12 | [B06.md](B06.md) |
| B07 | `otakuneko_backend` HTTP/Internal/MCP/Browser/写工具 | conditional | 1 | 6 | [B07.md](B07.md) |
| B08 | 前端应用（chat/collection/media/integrations/services/e2e） | conditional | 1 | 8 | [B08.md](B08.md) |
| B09 | Benchmark & Evals（cache-v1/v2、context-v1 数据与 runner） | conditional | 2 | 19 | [B09.md](B09.md) |
| B10 | 文档/ADR/契约/CI/脚本/卫生一致性 | conditional | 1 | 13 | [B10.md](B10.md) |

## 4. 阻塞问题汇总（去重后，按修复优先级）

### 4.1 契约语义裁决类（需先定口径再改代码）

1. **B03-1（NEW）RunSummary.execution_state 四方不一致**：契约 `docs/contracts/harness-run-inspector-trace-v1.md:16` 要求 Journal RunStatus 原值，L62 却使用 `running/waiting/completed...`；实现 `harness_host/run_inspector.py:97-110,790,1456` 用 `_RUN_EXECUTION_STATE` 译为 `intent_recorded/started/waiting/completed...`；后端测试断言 `execution_state == "started"/"completed"/"failed"`（`test_run_inspector.py:336,450`、`test_inspector_browser_support_app.py:90`），而前端 `run-inspector/src/components/RunList.tsx:8-18` 的筛选值仍为 `queued/running/...` → 筛选 `queued`/`running` 永不命中。需裁决统一词表（建议以契约 L16 为准，同步实现、测试、前端、文档）。

### 4.2 功能正确性（可复现）

2. **B04-1（NEW）快照分页失效**：前端把 snapshot 返回的 `next_page_token` 作为 `page_token` 发回 `/snapshot`（`run-inspector/src/api/inspector.ts`），后端 `otakuneko_backend/agent_inspector_api.py` 的 `run_snapshot` 只读 `page_size/through`，静默忽略该参数；>200 事件 Run 反复取首页，随后以 lastEventId（水位）续传 → 201..水位之间事件与后续页 operations/relations 永久缺失且 UI 显示 live。
3. **B04-2（NEW）live 不变量违反 + 水位丢弃缓冲**：`run-inspector/src/stores/traceReducer.ts` 的 `applyWatermark` 在 buffered 未清空时直接 `phase: "live"`，`inspectorStore.ts:256-284` 先 fillGap 再被 stale→live 覆盖，违反契约“不能把水位当完成、不能丢弃已收缓冲”。
4. **B04-3（PRE-EXISTING）续传位置取最大已收事件**：`traceReducer.ts:373` 的 `applyEventFrame` 无条件 `lastEventId = frame.cursor`，违反契约“不能取最大已收事件充当确认位置”。
5. **B04-4（PRE-EXISTING）SSE 干净 EOF 不产生帧**：`run-inspector/src/api/inspector.ts` 读循环结束只 `parser.flush()`，无 `stream_end`；`agent_inspector_api.py:155-156` 部分错误分支静默 return → 前端无法区分“正常结束/断连”。
6. **B04-5（NEW）payload quality 形状偏离**：真实后端 `harness_host/debug_capture.py:101` 的 descriptor `quality` 为 str，契约要求 payload 正文携带 `quality.redacted/truncated` 对象；前端 `run-inspector/src/lib/payloads.ts` 仅当 object 才取标记，否则 `{false,false}` → 真实模式脱敏/截断标记丢失。

### 4.3 配置/CI/门禁类

7. **B07-1（NEW，Lead 已复核）PostgreSQL 分支漏 TMDB 字段**：`backend/src/otakuneko_backend/config.py` 的 PostgreSQL `cls(...)`（L469-470 附近）漏传 `tmdb_agent_allowed`、`mcp_tmdb_url`（sqlite 分支 L412-415 齐全）→ PostgreSQL 部署下 TMDB MCP descriptor、`/internal/v1/tmdb` 路由与 per-owner 开关全部静默缺失且无启动报错。修复=2 行 + 两 DB 分支一致性单测。
8. **B10-1（NEW，Lead 已复核）新 CI context job 必失败**：`.github/workflows/harness-offline.yml:152,181` 使用 `--suite full`，但 suite 目录只有 context-v1/contracts-v1/external/quality-v1/recovery-v1/scenarios-v2；正确写法 `--suite context-v1 --profile full`。
9. **统一门禁阻塞（NEW，跨 B06/B07/B10）**：`otakuneko_services/settings.py` 默认值新增 `otakuneko-personal=True`、`otakuneko-tmdb=False` 后，契约测试 `backend/tests/backend/contracts/test_user_settings.py:91` 与 `backend/tests/backend/integration/test_http_media.py:221` 未同步，pytest 红。需确认默认启用语义并更新测试（如属预期）或回退服务默认值。

### 4.4 前端测试门禁回归（B08 已确认）

10. **B08-1（NEW）ChatInput.test.tsx 断言回归**：`frontend/src/components/chat/ChatInput.test.tsx:568` 确定性失败。根因：未提交的 `frontend/src/components/chat/ChatInput.tsx` 引入 `ComposerTopSlot`（:415），slot 渲染在新增的 `.topSlotContent`（:170）内，故 `slot.parentElement.nextElementSibling` 为 null；`.topSlot`（:162）的 nextElementSibling 仍是 `composer-card`（:430），视觉顺序与 `sendPaused` 行为未变。测试文件相对 HEAD 无改动 → NEW；**属测试断言与新 DOM 结构脱节，非产品功能缺陷**。修复=改断言（`composer-card.previousElementSibling` 为 wrapper）或给 `.topSlot` 加 data-testid；禁止为迁就旧断言回退包裹结构。

### 4.5 Benchmark/基线门禁（B09，Lead 已复核代码路径）

11. **B09-P1-01（NEW）已提交 baseline 在 HEAD 不可比**：HEAD `backend/benchmark/context_runner.py:628-656` 在 report manifest 的 `harness` 新增 `provider_source`（`dataset`/`observed_calls`）；已提交的 `benchmarks/cache-v2/baselines/449fbc…/manifest.json` 与 `backend/evals/harness/baselines/context-v1/983c78…/manifest.json` 的 `comparison.harness` 均无此键；`compare_baseline` 按 manifest 严格比较 → `differences=[{field: harness.provider_source, baseline: null, current: "observed_calls", allowed: false}]`，指标完全一致仍 exit 1 incompatible，`context compare/evaluate` 与 `run-context.ps1` 基线门禁虚假失败。B09 动态实测：run `20261207T100832Z-fa411368` 两侧 attempts=109、input=165678、read=146500、weighted ratio=0.884245、pass_rate=1.0 完全一致。
12. **B09-P1-02（NEW）cache 回归门禁恒真**：`backend/benchmark/context_cli.py:1177-1178` 读 `baseline_metrics/current_metrics["cache_read_ratio"]`，但 `baselines.py:538-614` 的 `collect_metrics` 只产 `weighted_cache_hit_ratio`（baseline report 的 `aggregates` 虽含 `cache_read_ratio`，collect_metrics 未复制）→ `hit_drop=None`，`cache_hit_drop` 检查恒 PASS，`gate.json` 的 `max_cache_hit_drop=0.05` 永不触发。
13. **B10 追加（NEW，CI 交叉）**：workflow L165-176 固定拿 `evals/harness/baselines/context-v1` 与当前 run 比较；即便 B10-1 的 suite 修好，仍因 suite 不匹配 + B09-P1-01 不可比而红；需与 B09 一起修（详见 B10.md §8）。

## 5. 非阻塞问题（按主题摘要，完整见各批报告）

- **提交完整性/可复现性**：commit `2135125` 把公开 usage 投影改为 `to_public_dict()` 却未同步 `test_batch09_streaming.py`（HEAD 态必红，修复只在工作树，B02-1）；`Token-Usage-Optimization.md` §2.1/§9 与同 commit 实现相反且 `model.*` 公共 SSE 白名单无契约文档（B02-2/3）；CI 缺 ruff/mypy/架构检查、路径过滤漏 `docs/contracts`、`docs/adr`、`docs/reviews`（B10）。
- **安全/卫生**：5 个未跟踪本地凭据 `backend/otakuneko-inspector-browser-*`/`backend/ri3-debug-*` 下的 `browser-agent/mcp-credential.key` 未被 `.gitignore` 覆盖（误提交风险）；`endpoint_host` 可能含 userinfo（B02-6）；`provider_settings` 凭据写入非原子、`JsonHttpClient` 无响应上限（B06）；run-inspector 构建文件（package.json/pnpm-lock 等）全未跟踪，fresh clone 不可构建（B04/B05/B10）。
- **数据/恢复语义**：B03 spill 单文件永不裁剪、对已丢弃 fact 无条件落盘；B07 `local_write_reconciliation.py` 的对账 envelope/回执投影偏离冻结契约；B04 snapshot 25 页上限、stale 60s vs 45s；B06 `read_errors` 缺 3 个 code。
- **文档/契约**：ADR-0035 仍标 Proposed（已实现 RI0-RI10）、ADR-0037 §8 与 `library_collect` 实现矛盾、README 测试计数过期、`test.md`/截图等垃圾文件、CRLF 无 `.gitattributes`（diff 噪声约 2.4×）。
- **前端体验**：B05 记录窄屏抽屉无 focus trap、`Locate in views` 未实现、大 trace 全量重渲染/逐 slot 并发取 body、EventsView 仅鼠标选择等 P2。
- **前端/测试一致性（B08）**：e2e fake usage 遥测 `latency_ms=8 < first_token_latency_ms=40` 不自洽（`frontend/e2e/support/agent_fake_server.py:206-207`）；`docs/reports/search-result-cards-p2-p3-report.md:52/53/71` 的验证数字自相矛盾且过期；两个 untracked e2e usage spec 不在任何清单/门禁（归属待定）。
- **Benchmark/基线（B09 P2）**：baseline_compare 的 `ERROR` 被当通过；suite 断言失败不反映到归档/发布/评估；数据集 fixture 完整性检查恒真且 doctor 对官方 cache-v2 误报 FAIL；context-v1 eval 数据集/suite/baseline 仍 untracked 未入库。安全面：render HTML 全量 `html.escape`，无注入面。
- **架构风险**：B01-1 MemoryReader 与 context contribution 全局互斥开关（新增无关 Contributor 会静默丢 memory 源）；B01-2 Inspector owner 谓词口径与历史查询不同（需 B03 调用方语义确认）。

## 6. 覆盖缺口（如实记录）

- 各批 coverage_gaps：B01 9、B03 9、B04 7、B05 5、B06 6、B07 5、B08 9、B09 5、B10 5（见各报告 §5/§6）；B02 未逐行审 3 个 RunUsage 接线文件（ChatInput.tsx/chat/index.tsx/Composer.module.css，该 3 文件已确认在 B08 清单，由 B08 覆盖）。
- **NOT RUN**：完整全量 pytest（中止于 15%）、真实 TMDB 上游、PostgreSQL 部署、真实浏览器 E2E、付费/真实模型调用、live benchmark。
- B09 已交付；coverage_gaps=5（live 执行、ps1 实跑、浏览器渲染、完整数据逐项校验等 NOT RUN，见 B09.md §1.3）。

## 7. 结论与建议

- **无 P0**；10 批全部交付：B01/B02/B05/B06 pass，B03 blocked，B04/B07/B08/B09/B10 conditional。阻塞集中于 3 个真实风险面：①Inspector 契约语义（B03-1 词表）与前端数据层正确性（B04-1..5：分页/水位/SSE/quality）；②配置与 CI（B07-1 PostgreSQL 漏 TMDB 字段、B10-1/B09-1 CI suite 与 baseline 不可比、B09-2 cache 门禁恒真）；③未提交改动引起的门禁红（settings 默认值导致 user_settings/http_media 契约测试红、ChatInput 测试断言回归 B08-1）。另有 ruff E501（新文件）与 mypy 新增 2 错待清理。
- **提交前必须修复**：B03-1 裁决并同步实现/测试/前端/文档；B04-1..5（尤其分页与水位）；B07-1；B09-1（重发布 baseline 或放宽比较器）与 B09-2（指标键对齐并补回归测试）；B10-1 连同 B10 §8 的 CI compare 段；更新 user_settings/http_media 两处契约测试；修复 ChatInput 测试断言（非产品结构）；清理 ruff E501 与 mypy 新增 2 错；把 run-inspector 构建文件、`.gitignore`/`.gitattributes`、以及 context-v1 eval 资产纳入版本控制。
- **建议顺序**：契约裁决 → 后端配置 + CI（suite/compare/baseline 重发布）→ 测试更新/门禁变绿 → Inspector 前端修复 → 文档同步（ADR-0035/0037、报告、README）→ 再统一全量 pytest + 前端 vitest。
- 修复后应重跑：`python scripts/check.py --batch Batch10`、全量 pytest（可分片）、`frontend` tsc/lint/vitest、`run-inspector` tsc/vitest，并复核本文 §2 表格。

## 8. 复核记录（Lead 独立验证）

- `config.py` PostgreSQL 分支漏传 TMDB 字段（读 L394-480 确认）。
- `/snapshot` 仅读 `page_size/through`，前端 `fetchSnapshot` 发送 `page_token`（grep + 读代码确认）。
- 契约 L16 vs L62 词表矛盾、`_RUN_EXECUTION_STATE` 映射、前端 `RunList.tsx` 筛选值。
- CI `--suite full` dry-run EXIT 2，正确命令 EXIT 0。
- 两处契约测试失败复现（EXIT 1）；`test_http_agent_api.py` 时序 flaky 3 次复现。
- B09：读 `context_runner.py:628-656` 确认 `provider_source` 新键；读两份 baseline manifest 确认 `comparison.harness` 无该键；读 `context_cli.py:1177-1178` 与 `baselines.py:589,614` 确认指标键不一致（cache 门禁恒真）。
- ruff/mypy 退出码与错误清单；frontend tsc/lint/vitest、run-inspector tsc/vitest 结果。

## 9. 报告与产物索引

- 批次报告：[B01](B01.md) · [B02](B02.md) · [B03](B03.md) · [B04](B04.md) · [B05](B05.md) · [B06](B06.md) · [B07](B07.md) · [B08](B08.md) · [B09](B09.md) · [B10](B10.md)
- 执行协议：[README.md](README.md)
- 修复与分批提交记录：[FIXES.md](FIXES.md)（12/12 阻塞项处置、commit 对照与最终回归）
- manifest/证据：`.artifacts/review-2026-12-07/`（`Bxx-files.md`、`Bxx-summary.json`、`verify/*.log`、`NON-SOURCE.md`）

## 10. 修复与分批提交状态（2026-12-07 晚）

用户要求“分批次修复，分批次提交”，由 Lead 独占 git 写、按主题分批修复并提交，共 **17 个 commit**（`ab2a197..HEAD`，逐个 commit body 披露同批包含的已审查但未提交工作树内容）：

- 修复类：`d2b206e` CI suite/.gitignore、`a97a4bf` evals 依赖资产、`2b69d2c` ruff E501、`eb6de38` ChatInput 断言/假 usage、`7cc8060` baseline 可比性/cache 门禁、`0b59129` run-inspector 入库+数据层、`d3377b6` PG TMDB 配置、`ea3ae9d` MCP 服务默认值测试、`500a1cd` CI compare pin/replay 断言/.gitattributes、`f1345fa` 文档一致性、`a23b620` inspector 契约/分页/quality、`205c58b` ruff format + 测试代理隔离、`C5` Batch16 门禁配置 + `harness_adapters.model` 惰性导出。
- 归档类：`fe8f269` context contribution、`687866a` TMDB/service/infrastructure、`6d2dfd9` frontend；文档：`C6`（RI 报告、token-usage 资产、本轮 review 报告）。
- **12/12 阻塞项全部处置**（对照见 [FIXES.md](FIXES.md) §2）；最终统一门禁全绿：backend `check.py --batch Batch16` 11/11 步 PASS（1806 passed + 4 skipped，169s，含 wheel 构建/离线安装/仓库外导入）、frontend `tsc`/`eslint` EXIT 0 且 vitest 65 files/719 tests PASS、run-inspector tsc EXIT 0 且 24 files/257 tests PASS。
- 未验证项（如 CI 实跑、PostgreSQL 真实部署、真实 TMDB 上游、浏览器 E2E、真实模型/live benchmark）与残余 P2/P3 见 [FIXES.md](FIXES.md) §5 与各批报告。
