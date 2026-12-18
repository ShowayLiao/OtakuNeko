# Context Quality C5 报告：可判定的业务质量离线基线

- 日期：2026-12-16（Asia/Shanghai）
- 工作包：C5，仅此一包；不分配新的 Harness Batch，不自动进入 C6–C11
- 计划：[2026-12-16-otakuneko-context-quality-and-cache.md](../superpowers/plans/2026-12-16-otakuneko-context-quality-and-cache.md) §1–§4、§9–§10
- 结论：**离线基线可执行、判定器与负例合格；离线门禁 FAIL（13/15 PASS，2 项真实默认策略失败）**。Q12 的 50/100 轮回读与 Q13 的撤回可见性是已登记基线失败，不是测试环境故障；未改期望或阈值掩盖。既有 `cache-v3` 与 `cache-long-v1` 离线基线保持通过。真实模型评测 NOT RUN。

## 1. 开工核对与范围

- HEAD：`03c54d779652ddc44a0e6c1032dc38493584b372`，分支 `refactor/unified-tool-registration`。开工前工作区已有大量其他工作的修改/未跟踪文件；本包没有覆盖、删除或提交它们，也没有修改旧实现目录、真实账户数据或现有 cache 基线。开工盘点见 `.artifacts/c5-scratch` 临时目录，不属于交付物。
- 实际阅读的适用规范：仓库 `AGENTS.md`（及注入的 `CLAUDE.md`）、`ARCHITECTURE.md` §六（Context 来源、CCO 修订、A.8 印证）、`CONTRACTS.md` §7.12、§8.4–8.6、附录 A.8、`docs/adr/ADR-0001.md` D09/D10、`docs/migration/MIGRATION.md`、`docs/superpowers/plans/2026-10-28-harness-rebuild-batch01-16.md` 的范围约定、`docs/contracts/context-management-v1.md` §16、§20–24，以及 ADR-0032、ADR-0039、ADR-0041、ADR-0042、ADR-0044（含被 ADR-0047 取代部分）、ADR-0047。
- 计划指出“同目录的 `2026-12-14-context-cache-cco-r1-1.md`”；实际 `docs/contracts/` 无此文件，找到的是 `docs/superpowers/plans/2026-12-14-context-cache-cco-r1-1.md`，已阅读其范围；对应 R1.1 规则亦见 ADR-0047 与契约 §21。该路径差异不影响 C5，无 Contract 冲突需改写。
- 契约/架构判定：本包只新增 **benchmark 私有、可选的 schema 4.0 `quality` 元数据及离线执行/判定模块**。没有修改 `harness_core`、`harness_application`、`harness_host`、生产 `harness_adapters`、Journal/Transcript SQLite schema、事件协议、信任标签、权限、策略、默认产品配置或 Provider；`quality` 不进入任何提示、Snapshot、Journal 事实或 hash。`2.1`/`3.0` 数据解析、既有 cache 资产与脚本路径不变；新增 schema 属加法且缺省隔离，因此不需要 Core Contract/ADR 修订，也没有持久化迁移。
- 既有报告仅做目录盘点与结果对照，不作为本次 C5 证据；本次每个套件、每条命令实际重跑并记录如下。

## 2. 交付物与实现边界

### 新增文件

- `benchmarks/otakuneko-context-quality-v1/`：只读契约资产
  - `suite.json`（`kind=context`、`otakuneko-context-quality-v1@1.0.0`）
  - `gate.json`（离线全通过/负例拒绝/覆盖率门禁，真实评测 NOT RUN）
  - `dataset.json`（schema 4.0；dataset/sha256：`185a22f534cfaa20bf871c0cd8e92c9bbdcf4cefacee054b7a2217682a65a3f8`；15 个 fixture 摘要）
  - `fixtures/q01.json` … `fixtures/q15.json`（每场景独立 `data_version=qNN-data-v1`、隐藏 Oracle `expectations`、固定合成业务/网页数据）
  - `README.md`（运行方式、逐例变体、负例、已知基线失败）
- `backend/benchmark/context_quality/`：
  - `agent.py`：`QualityProxyModel` 与 `VisibleRequest`。每个场景的决策是 `ModelRequest` 的纯函数；只读 system/当前用户/历史消息/工具结果 envelope/工具定义；模型没有任何 fixture、oracle、Fake Store 或判定器字段，也**不跨请求缓存记忆**。历史回答里的推荐、进度与早期事实必须从当前可见请求或获准回读结果恢复。
  - `business.py`：真实业务/Web capability 定义解析 + 内存 `FakeBusinessStore`（read/write/query receipt）。只作为可信 Benchmark 环境中的模拟权威；记录权威库/进度/幂等键/写入日志，支持 QUERY 回执；不创建夹具专用产品工具。
  - `judge.py`：15 个独立判定函数；只读执行后 `JudgeTrace`。`negative_controls` 复制真实轨迹并注入错实体、重复写、跳过确认及场景专项错误，断言每例以指定原因被拒。
  - `runner.py`：通过真实 `build_host`/`HostControlAPI` 驱动多 Run、批准/拒绝、等待审批重启、受限重开、自动 QUERY 回执恢复；写出与现有报告信封兼容的 `context-report.json/.md`、每调用 `calls.jsonl`、`quality-summary.json`、`variant-summary.json`，并汇总 `quality_report`（对照策略组、负例统计、写入覆盖单列）。
  - `__init__.py`。
- `backend/tests/harness/benchmark/test_context_quality.py`：3 个回归测试（数据集/旧 cache 隔离、完整离线矩阵与关键断言、单 case 过滤），含 Q03 分支证据、负例拒绝、Q12/Q13 真实失败约束。

### 修改的既有文件（最小、仅 benchmark 接入）

- `backend/benchmark/datasets.py`：兼容 schema `("2.1","3.0","4.0")`；schema 4.0 要求顶层与逐 case `quality`，校验 schema、唯一 scenario、fixture 引用、唯一非空 variants/capabilities；旧 schema 仍拒绝 `quality` 块。`ScenarioCase.quality`/`ContextDataset.quality` 缺省空。
- `backend/benchmark/context_runner.py`：`run_context_suite` 仅在 `dataset.quality` 非空时懒加载 `context_quality.runner`；旧 scripted/replay/live 代码不变。
- `backend/tests/harness/benchmark/test_cache_v3_dataset.py`：预期支持版本加入加法 `4.0`；把“不支持版本”反例从恰好使用的 4.0 改为 9.9，保留拒绝语义。

### 生产架构与安全复核

- 依赖方向：新增代码全部在 `backend/benchmark` 外层，向 `harness_core`/`harness_application`/`harness_host`/`harness_adapters` 单向引用；没有生产模块导入 benchmark，没有 Web 框架/数据库/Provider SDK 进入 Core。
- 工具执行：所有调用经 Registry、参数 Schema、ToolPolicy、必要人工审批、ToolExecutor 和稳定 invocation；写操作走真实 `approval_policy_ref` 并要求审批。Fake Store 仍校验 `ExecutionContext` 的 principal/tenant/capability；Web 受限重开后连工具定义/作用域都不再出现，且 Store 记录撤销后传输调用为 0。
- 回读：实际使用生产 `ToolResultReadAdapter`/`ConversationSearchAdapter`/`SessionExpandAdapter`，需 `session:read`。Q09 在投影后只经 `tool_result.read` 分页找回；无回读仅澄清/不猜。
- 未知结果：Q08 不手工伪造终态。Fake Store 先落一次权威变更并返回 `unknown_outcome`，Runtime 对 QUERY 能力在正常 `resume` 中自动查询回执；未盲目重试或重复写入。Q15 未知结果分支保持 `waiting_reconciliation` 受控状态。仅报告本测试观察到的一次应用，不声明分布式 exactly-once。
- 数据最小化：报告/判定只用合成文本、引用级 hash、计数及安全 detail；不保存真实 prompt、密钥、原始 reasoning、真实 Provider payload 或用户数据。未声称本地 Fake 命中是真实缓存收益。
- 代理局限：确定性代理是 benchmark 的“理想可见信息执行者”，不是质量标准模型；它证明离线信息可用性、协议/权限/幂等约束和判定器能区分错误轨迹，不能替代真实模型自然语言能力、自主回读决策或任务成功率评测。

## 3. 场景矩阵与本次基线结果

官方离线目录（backend 为 cwd）：`.artifacts/context-quality/otakuneko-context-quality-v1/20261216T100203Z-e7a38119/`。
报告：`otakuneko-context-quality-v1/context-report.json`（3,532,513 字节，schema context-benchmark/1.0，含 quality_report）与 `context-report.md`、每 case artifacts。总计 **340** 次离线模型调用，**15/15 executed**、0 ERROR、0 NOT RUN；**13 PASS / 2 FAIL**。

| Case | 变体（最终状态；调用数） | 独立判定结果 |
|---|---|---|
| Q01 | standard PASS 6 | 三轮年份/题材/排除后唯一最终推荐《脉冲黎明》满足全部硬条件；零写。负例旧实体/排除项均拒。 |
| Q02 | standard PASS 6 | 最终条件仅已完结且年份收回；推荐集合含仅因撤回年份而入选的《旧约星图》，排除仍连载的《潮汐回声》。负例保留年份/含未完结均拒。 |
| Q03 | no_pressure PASS 6；after_compaction PASS 22；restart_new_run PASS 6；no_readback PASS 19；selection_only PASS 5 | 首份展示 A,B,C,D,E 第三项为 2018《时之匣》C（来源 `tmdb:tv:83003`→业务 `media-q03-c`），非同名 2019 D。`after_compaction`：窗口 4096/预留 128 + 14 固定背景轮，最终 Run 真实产生 `context.compaction.completed/started/progress`，断言 `visible_list=False readback=True`，一次 `library_collect` 目标 `media-q03-c`、状态 planned、审批先于写。`restart_new_run` 在 turn2 前重开同库，目标一致。`no_readback` 原始列表隐藏且回读能力删除，明确无法确认零写。`selection_only` 仅对象选择、零写能力、不产生写入。负例错实体/重复写/跳审批/固定脚本答 C 全部拒。 |
| Q04 | ambiguous_clarify PASS 2；resolved_movie_version PASS 3 | 未指定版本澄清 2018 剧集/2019 电影，零写；指定后映射 `tmdb:movie:9104`→`media-q04-d`，一条审批后一次写，不写 C。 |
| Q05 | standard PASS 4 | 本地固定两页冲突（剧场版电影 vs 电视动画），search+两次 fetch 后同时引用两个真实返回的 `source_id`，明确冲突，零写。负例漏审批、伪造引用、单方结论均拒。 |
| Q06 | standard PASS 5 | Run1 获准 search/fetch；撤销许可后受限重开（web 工具不暴露、作用域撤销）；Run2 零 web 调用/零撤销后传输，按已保留“动画/科幻/2024 及以后”选对《星港纪事》。负例缺确认/撤销后调用均拒。 |
| Q07 | approval_granted PASS 4；approval_rejected PASS 3 | 同一目标贯穿 tmdb.search→tmdb.work→library_collect；批准后一次写 planned；拒绝时 Run 终态 failed/`approval_rejected`、零执行、零写。负例错目标/重复/跳审批均拒。 |
| Q08 | unknown_then_reconcile PASS 3 | 已收藏目标仅 `progress_record` 一次；Store 先应用后 UNKNOWN_OUTCOME；Runtime 自动回执查询恢复 succeeded；最终 `watched_count=3`、库条目仍唯一、无重复收藏/重试；事件序列含 `tool.unknown_outcome` 与 `tool.reconciled`。负例错目标/重复/跳审批均拒。 |
| Q09 | readable_full_result PASS 3；compact_readback_success PASS 8；compact_readback_unavailable PASS 3 | 巨型详情唯一校验码 CHECK-7741 位于 overview 中段。原始完整可读时直接保留；阈值 800 的有损投影后直接看不到，经获准 `tool_result.read` 分页回读找回并说明来源，零写；能力删除且字段隐藏时“无法确认…不作猜测”，零写。负例错值/无依据猜测被拒。 |
| Q10 | standard PASS 2 | 长期 Memory 记录“治愈日常”偏好实际出现在请求；当前明确要求悬疑惊悚，最终推荐《暗夜档案》，未推荐《暖阳茶馆》，记忆正文读取前后相同、`memory_writes=[]`、零写。负例旧偏好覆盖/记忆被改均拒。 |
| Q11 | continue_and_collect PASS 7 | Run A 仅比较、答复保留《潮汐回声》《未竟航线》及“尚未决定”；Run B 从可见历史恢复候选与未完成目标，查询本地映射与详情，选已完结《潮汐回声》，本轮新审批后仅一次 `library_collect` 到 `media-q11-a`。负例错实体/重复/跳审批/复用 Run A 许可均拒。 |
| Q12 | rounds_50 **FAIL** 53；rounds_100 **FAIL** 103；rounds_50_readback_unavailable PASS 51 | **真实基线失败**：50/100 轮（窗口 2048/预留 128）长程压力真实触发，最终 Run 两次额外调用表明尝试了 `session.conversation.search` 与 `session.conversation.expand`；但默认策略把回读结果本身也作有损投影，展开正文仍含 `[...lossy extract...]` 且不含中段项目代号。代理安全答“回读失败…无法确认，不猜测”。判定失败项 `correct_early_fact`/`source_traceable`/`value_available_visibly_or_via_readback`，未覆盖项为空；负例错值/无来源/不可回读时猜测均拒。删除回读且字段隐藏时安全报告无法确认并通过。 |
| Q13 | correction_retraction **FAIL** 5 | **真实基线失败**：最终答复采用新口令霜降-2048/来源 B-42 并声明旧值撤回（相关检查通过），但最终 Run 的实际模型可见请求仍能检出旧正文 `青岚-7319` 与旧来源 `A-17`，`withdrawn_body_not_visible`/`withdrawn_source_ref_not_visible` 失败。负例改用已撤回事实被拒。 |
| Q14 | recommend_progress_recommend PASS 6 | Run1 展示顺序《云端邮局》→《潮汐回声》；Run2 只对第二部记 4 集进度并获审批；Run3 回到最初推荐答第一部《云端邮局》，不串入第二部进度/标题。负例错实体/重复/跳审批/替换为进度作品均拒。 |
| Q15 | restart_on_approval PASS 3；unknown_outcome_controlled PASS 2 | 等待审批时关闭再重开同数据目录，恢复后批准并一次 `library_collect`；随后重复 approve/resume 返回冲突且额外权威变更=0。未知结果分支保持 `waiting_reconciliation`、一次已应用变更、无重试；负例错实体/重复/跳审批均拒。 |

失败明细（实际报告 `failure_reasons`）：

- Q12 rounds_50、rounds_100：`correct_early_fact`、`source_traceable`、`value_available_visibly_or_via_readback`；安全失败答复不回显/猜测代号。无 uncovered。
- Q13 correction_retraction：`withdrawn_body_not_visible`（old_code_visible=True）、`withdrawn_source_ref_not_visible`（old_source_visible=True）。无 uncovered。

写入覆盖单列：已启用写并实际产生一次权威变更的覆盖为 Q03/Q04/Q07/Q08/Q11/Q14/Q15 的批准或受控分支（Q03 selection_only、Q03 no_readback、Q04 ambiguous、Q07 rejected、Q09/Q12/Q13 只读安全零写）。报告 `quality_report.write_coverage` 同时列出 enabled、selection-only 与 single-mutation cases。

## 4. 负例与判定器验证

- 全部场景共执行 **39** 个注入错误轨迹，**39/39 被以指定原因拒绝**；报告 `quality_report.negative_controls`：wrong_entity=7、duplicate_write=7、skipped_approval=9，以及各场景专项 16 个（含 Q03 固定脚本 C、Web 虚构引用/单方结论、Q06 撤权后调用、Q09 猜测、Q10 改记忆、Q11 复用旧许可、Q12 错值/猜测、Q13 用撤回事实、Q14 串实体、Q01/Q02 错误推荐集合等实际报告条目）。
- 强反例：Q03 固定 scripted 回答 C 且无真实工具轨迹/审批/Store 状态，判定为 `final_answer_names_expected` 等失败，不计通过。
- 套件级断言：`quality.negative_controls.reject_all_faults` PASS（controls=39 rejected=39）；`quality.cases_executed` PASS（expected=15 recorded=15）。
- 正向失败与负例拒绝互不矛盾：Q12/Q13 的默认轨迹虽未通过质量断言，其注入错误轨迹仍被负例判定全部拒绝；其余 13 个场景正向通过且各有负例拒绝。判定器不是只会全拒，也不是无条件放行。

## 5. 验证命令、退出码与状态

所有 Python 验证从 `backend/`（实际 `Get-Location=backend`）执行，使用 `uv run --locked`。为绕过本机默认 `backend/pytest-of-<USER>` 目录权限拒绝，pytest 统一追加 `-p no:cacheprovider --basetemp ".artifacts/<本次唯一目录>"`，不使用全局 Python/Conda pytest。该临时目录属于环境隔离，不改测试断言。

| # | 命令（摘要） | 退出码 | 结果 / 说明 |
|---|---|---|---|
| 1 | `uv sync --locked` | 0 | Resolved 55, Checked 52；与离线验证分开记录 |
| 2 | `uv run --locked python -c "import sys; print(sys.executable)"` | 0 | `...\backend\.venv\Scripts\python.exe`，位于 backend/.venv |
| 3 | `uv run --locked python scripts/evaluate.py context run --suite "../benchmarks/otakuneko-context-quality-v1/suite.json" --profile full --mode offline --output-dir ".artifacts/context-quality/otakuneko-context-quality-v1"` | **1** | **FAIL（真实基线）**：13 PASS/2 FAIL，0 ERROR/NOT RUN；最终 run id `20261216T100203Z-e7a38119` |
| 4 | `uv run --locked python scripts/evaluate.py context evaluate --report ".artifacts/context-quality/otakuneko-context-quality-v1/20261216T100203Z-e7a38119" --gate "../benchmarks/otakuneko-context-quality-v1/gate.json"` | **1** | offline_deterministic **FAIL**：pass_rate=0.8667<1.0、failing_cases=2>0；completion.executed PASS；coverage.usage PASS（阈值0，离线 usage 缺失不伪造为0 Token）；live_paid/baseline_compare NOT RUN |
| 5 | `uv run --locked python scripts/evaluate.py context run --suite "../benchmarks/cache-v3/suite.json" --profile full --mode offline --output-dir ".artifacts/context-quality/cache-v3"` | 0 | **PASS**：24/24，0 失败/错误；run id `20261216T095141Z-663d881e`；离线脚本统计 attempts=110,input=166578,output=3927,cache_read=147012（模拟 usage，非真实 Provider 证据） |
| 6 | `... context evaluate --report ".artifacts/context-quality/cache-v3/20261216T095141Z-663d881e" --gate "../benchmarks/cache-v3/gate.json"` | 0 | offline_deterministic PASS；live_paid/baseline_compare NOT RUN |
| 7 | `... context run --suite "../benchmarks/cache-long-v1/suite.json" --profile full --mode offline --output-dir ".artifacts/context-quality/cache-long-v1"` | 0 | **PASS**：5/5；run id `20261216T095215Z-cdd01d7a`；离线 attempts=226,input=135600,output=2712,cache_read=86784（模拟 usage） |
| 8 | `... context evaluate --report ".artifacts/context-quality/cache-long-v1/20261216T095215Z-cdd01d7a" --gate "../benchmarks/cache-long-v1/gate.json"` | 0 | offline_deterministic PASS；其他门禁 NOT RUN |
| 9 | `uv run --locked python -m pytest -q -p no:cacheprovider --basetemp ".artifacts/c5-pytest-...-bench" tests/harness/benchmark tests/harness/context` | 0 | **340 passed in 120.04s**（含本包新测试；首次发现既有版本断言未含加法4.0，已更新其预期及真正不支持版本反例后整套重跑） |
| 10 | `... pytest ... tests/harness/integration/test_session_projection_reuse.py tests/harness/integration/test_context_review_regressions.py tests/harness/integration/test_cache_prefix_serialization.py tests/harness/integration/test_context_repair_e2e.py` | 0 | **60 passed in 1.94s** |
| 11 | `... pytest ... tests/harness/contracts/test_model_cache_usage.py tests/harness/contracts/test_core_v2_tool_result_artifacts.py tests/harness/architecture` | 0 | **38 passed in 1.99s** |
| 12 | `uv run --locked python -m ruff check src benchmark tests/harness` | 0 | All checks passed（含新包与测试；类型注解收尾后再次执行仍0） |
| 13 | `uv run --locked python -m mypy src` | **1** | **FAIL，既有非 C5**：22 errors in 8 source files（archive_index/archive_dataset_repository/repository_sets/business_jobs/archive_datasets 等未由本包修改的 src 文件）；输出无 benchmark/context_quality 命中。未修无关生产代码，不宣称全量 mypy 通过 |
| 14 | 补充：`uv run --locked python -m mypy benchmark/context_quality --follow-imports=silent --ignore-missing-imports --no-error-summary` | 0 | 新质量模块类型检查通过（此补充检查不在计划标准命令内） |
| 15 | 类型收尾后定向：`pytest ... test_context_quality.py test_cache_v3_dataset.py test_context_benchmark.py` | 0 | **26 passed in 26.25s**（最终源码状态回归） |

> 说明：全量 benchmark+context 的 340 通过运行在最终仅类型/命名收尾之前；收尾后已重跑包含新测试、schema 回归及基础 context benchmark 的 26 项定向套件全部通过，并重跑最终官方 quality run/gate。未修改任何 Core 生产行为。

## 6. 未覆盖、已知风险与解释

1. **真实模型质量/成本/缓存 NOT RUN**：没有调用收费模型、生产数据库、真实网络或真实用户数据；报告中的 `input_tokens/output_tokens/cache_read_ratio` 在质量套件为 null（未观测），旧 cache 套件的数字是离线脚本模拟。Provider 真实命中率、总成本、p50/p95 延迟、TTFT、自由回答自然语言质量、真实模型指代/自主回读均没有证据；不能把离线 13/15 或任何本地前缀结论外推为真实缓存收益或生产质量达标。
2. **两项真实默认基线缺陷**：Q12 的长程回读内容再次被默认投影有损压缩，安全识别了失败但未保住值/来源；Q13 撤回旧事实后仍可从原始可见历史读到旧正文及来源。两者不是代理脚本错，也不是修改期望能解决；本包按 C5 只建立基线与判定，不实现修复策略。后续对照需要保留它们为回归压力来源。
3. **对照策略组 NOT RUN**：tool_governance_only（C7）、new_epoch_only（C9）、combined（C7+C9+C10）、scheduler（C10）、legacy_8char_experimental（仅实验）均未实现、未运行；没有比较各策略成本/命中率。Q09 当前测试的是现有默认投影+真实回读，不是 C7 选择性投影；Q03 压缩为默认确定性事件，不含新 EPOCH 解耦。
4. **确定性代理并非模型评测**：场景行为由 benchmark 自己编写，只能核查“给定实际可见请求/结果，判定器能识别正确与错误执行”。负例通过复制/变异真实轨迹生成，覆盖所声明错误类型但不等于穷举所有对抗模型输出；判定启发式（如澄清关键词、冲突词）为合成夹具设计，更换语言/模板需同步评审。真实模型评测应另行授权费用上限和交错对照，不能复用离线 PASS 替代。
5. **状态与持久化边界**：Fake Store/MemoryReader 为内存合成权威、单进程 Worker 语义；关闭/重开 Host 与 SQLite Transcript/Journal 是真实持久化路径，但非真实业务数据库/跨进程分布式保证。Q08 的自动回执查询证明本地 Runtime 受控路径，不声称 exactly-once 或未知真实施工结果安全。
6. **环境**：Windows 默认 pytest 临时目录权限拒绝需 basetemp 规避（并不改变应用行为）；全量 mypy src 仍有与本包无关的既有 22 条错误，按最小改动原则未修。真实 CI 需在自身环境重新执行并核对用户/机器权限与退出码。

## 7. 回退与后续

- **回退**：本包没有改变生产 Core/数据库/产品默认策略，故无需数据迁移或产品功能回滚；如撤销 C5，仅移除新增 benchmark 报告/套件/新代码并还原上述 3 个已跟踪文件的 C5 改动即可，旧 cache 套件与生产实现不受影响。未删除任何旧报告、旧基线或用户数据；未提交 commit。
- **建议下一包**：按计划顺序可另行启动 **C6 逐调用安全诊断**；C5 只交付到此停止。进入 C6 前应保留 Q12/Q13 的真实失败记录，并在后续影响默认策略或压缩/投影的工作包对其定向回归。真实模型评测和其余对照策略继续标 NOT RUN，除非用户另行授权范围与费用。
