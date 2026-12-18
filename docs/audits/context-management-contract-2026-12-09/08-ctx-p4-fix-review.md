# Ctx-P4 C05b 合规返工定向复核报告（task-13）

- 复核对象：task-12（Ctx-P4 C05b 合规返工）完成后，判定是否放行 Ctx-P4 验收
- 仓库：`.`，HEAD `bde3333` + 未提交 P1–P4
- 角色：独立复核者（只读实现/测试/数据/文档；仅写本报告与 `.artifacts/audit-ctx-p4/` 探针）
- 环境：Windows；`backend/` 下 `UV_CACHE_DIR=backend/.uv-cache`，全部 `uv run --locked`；裸 pytest 使用 `--basetemp` 规避既有 ACL 故障
- 结论：**PASS — 放行 Ctx-P4 验收**（无阻塞项；非阻塞 N 列表见 §7）

## 1. 复核范围与口径说明

1. 数据集「干净」的判据：`git diff --exit-code -- backend/evals/harness/datasets/context-v1.json` 退出 0，且工作树文件字节 sha256 与 HEAD blob 的 CRLF 表示一致；**不以**任务书里的 `c6ee812d…` 为准。
2. `c6ee812d23e7a0cb27fde355b0da31130663254e901c04aa733f480f2a5d5216` 是返工前 *dirty（960，CRLF）* 文件字节哈希（Lead 探针 `restored_sha256` 记录的是探针开始前状态），**不是干净 HEAD 态**。干净态口径为：
   - HEAD blob（LF 内容）sha256 = `78c428012c0c9bac3a795582c6b146350afdb2fe49c5b8028be7a0e1151b57ad`
   - 工作树文件（CRLF 表示）sha256 = `8e0c844fa3602a2afbe7d0499c242ac145262a2706787743bbeeebc763c63da7`
3. 全部结论以我亲手命令/探针为准，未采信实现方自报数字（仅作交叉对照）。

## 2. A–G 逐项结论表

| 项 | 内容 | 结论 | 关键证据 |
| --- | --- | --- | --- |
| A | 数据集洁净与 sha 口径 | **PASS** | `git diff --exit-code` exit 0；baselines diff exit 0；C05b `max_input_tokens=900`、title 与 HEAD JSON 全等且含「600/180」（独立探针 A 组） |
| B | 实现正确且最小（其它分支不变） | **PASS**（1 条非阻塞 nit） | renderer 仅新增终局早退；`final_answer_reserved`/`tool_calls<=0`/普通 header+bullets 分支逐字保持；返工仅动 builder/测试/文档/数据回滚（mtime 见 §3） |
| C | C05b 在 900 下独立 PASS | **PASS** | `pytest tests/harness/benchmark/test_context_benchmark.py -q` → 6 passed；独立探针 21/21；call2 `required=778 ≤ allowed=780` |
| D | 新测试质量、既有断言无删减 | **PASS** | 终局压缩测试断言精确文本/长度上界/marker/尾块；富文本分支断言保留；diff 未见删除或放宽（仅语义迁移 + wire dict 比较增强） |
| E | 独立全量门禁 | **PASS** | `check.py --batch Ctx-P4`：11 阶段全 PASS，**1910 passed / 4 skipped，202.75s，GATE_EXIT=0** |
| F | 文档真实性（命令/计数/行号/同步） | **PASS**（N 列表见 §7） | 报告 §4 ✓、§6 D1 重写 ✓、§7 回滚记录 ✓、§8 同步 ✓；契约 §19 事项 10 / §19.1、plan §6、CONTRACTS.md、ADR 补记均已更新，且无「改数据集适配」残留 |
| G | 工作树一致、无 commit、无 P5 | **PASS** | HEAD 仍 `bde3333`；`git status --porcelain` 36 行（23 M + 13 ??），与交接一致；无 commit；plan §7 仍未勾选；探针仅在 gitignored `.artifacts/` |

## 3. 返工范围与最小性核查

按文件 mtime 与内容核对，返工仅触及：

| 文件 | 返工时间 | 说明 |
| --- | --- | --- |
| `backend/src/harness_core/context/builder.py` | 20:23 | `_run_budget_notice_text` 新增终局早退 + docstring |
| `backend/tests/harness/contracts/test_core_v2_run_budget_notice.py` | 20:23 | 新增 `test_terminal_model_call_notice_is_compact_and_marked` |
| `backend/evals/harness/datasets/context-v1.json` | 20:21 | 内容已还原至 HEAD（diff exit 0） |
| `docs/reports/Context-Management-Contract-Ctx-P4.md` 等 4 份文档 | 20:31–20:32 | 报告/契约/计划/ADR/CONTRACTS 同步 |

`engine.py`、`contracts/context.py`、registry/kernel/composition/adapter 等实现文件 mtime 均为 18:56（P4 原批次），说明返工未再动其它实现。`git diff --stat` 仍为 23 files +1904/−172（与 P4 交接一致，数据集修改已消失）。

`_run_budget_notice_text`（`backend/src/harness_core/context/builder.py:143-181`）逐分支核对：
- `:151-156` 早退条件 `not final_answer_reserved and remaining_model_calls is not None and remaining_model_calls <= 1` → 返回 `"Run budget: last call; answer now, no tools."`（44 字符，含 marker「Run budget」）；
- `:158-166` 普通分支 header + 三行 bullets 与 HEAD 逐字一致；
- `:167-171` `final_answer_reserved=True` 尾句、`:177-181` `remaining_tool_calls<=0` 尾句均原样保留；
- HEAD 对照（`git show HEAD:...`）确认除早退分支/docstring 外无差异；hash/裁剪/预算算法未改。

## 4. C05b 独立实证（不只看报告）

1. **测试级**：`uv run --locked python -m pytest tests/harness/benchmark/test_context_benchmark.py -q` → `6 passed, 5.43s`，退出码 0（C05b 在干净 900 数据下 PASS）。
2. **探针级**：自写独立探针 `backend/.artifacts/audit-ctx-p4/fix_verify_probe.py`（不复用实现方探针；校验数据→monkeypatch 采集 blocks/budget→跑 benchmark→读 context-report）→ **21/21 checks true，failures=[]，EXIT=0**。关键数字：
   - call1：required=483 / allowed=900；
   - call2：budget limit=936、reserved=156 → **allowed=780，required=778**（P4 首轮为 835，+119 per-message 开销 → 压缩后 778）；
   - `context.budget_notice_changed` PASS；控制块 62 tokens / 44 bytes；notice 精确文本、长度≤48、含 marker；
   - C05b status=PASS、safe_error_code=None、model_calls=2；运行前后数据集 raw sha 不变、diff 仍为 0。
3. **换入 HEAD 数据对照（P4 首轮已做，本轮复核确认其结论仍成立）**：公开数据 900/600-180 在旧通知下 required=835 > allowed=780，失败形态 `context_capacity_exceeded`；返工压缩后 778 通过。数据集不再是失败根因的承担者。

## 5. 测试质量核对

- 新增 `test_terminal_model_call_notice_is_compact_and_marked`（`backend/tests/harness/contracts/test_core_v2_run_budget_notice.py:68-86`）：断言 `control.content == "Run budget: last call; answer now, no tools."`、`len<=48`、含「run budget」、`blocks[-1] is control`、instruction 无「Runtime budget status」——覆盖精确文本、长度上界、marker、尾部位置、静态区隔离。
- 富文本分支测试（同文件 `:40-65`）：`final_answer_reserved=True` 时仍断言「Runtime budget status」「remaining steps: 1」「final opportunity to answer」、`build_metadata["run_budget"] == notice.to_dict()`、wire dict 往返——断言未放宽。
- `git diff` 该文件：变化仅为「通知从 instruction 迁到 control 块」的语义迁移 + 一处 `to_dict()` 往返比较增强 + 新增终局测试；**无删除既有断言**。
- 复现报告 §4 #1 命令：`29 passed, 6.57s`，退出码 0（报告 5.92s 仅为耗时差异）。
- 扩展定向（`run_budget_notice` + `tool_budget_rejection` + `tool_budget_wrap_up` + `instructions` + `core_v2_budget` + `budget_assessment`）：`37 passed, 0.28s`，退出码 0（wrap_up 正确路径为 `tests/harness/integration/test_tool_budget_wrap_up.py`）。

## 6. 独立全量门禁与文档核对

**门禁（我独立后台运行，日志 `backend/.artifacts/audit-ctx-p4/gate-verify.log`）**：

```
[PASS] required files
[PASS] ruff check (exit 0)
[PASS] ruff format --check (exit 0)
[PASS] mypy (exit 0)                     # 189 source files（门禁 4 个 harness 包）
[PASS] pytest (exit 0)                   # 1910 passed, 4 skipped in 202.75s (0:03:22)
[PASS] required tests executed
[PASS] build wheel / excludes business / create venv / install / import (exit 0)
overall: PASS
GATE_EXIT=0
```

**文档核对**：
- P4 报告 §4 #2 门禁声明 1910 passed/4 skipped、GATE_EXIT=0 与我的实测一致（§4:69、§5:83-92）；§4 #1/#3 可复现（§4:62-63）。
- §6 D1（`docs/reports/Context-Management-Contract-Ctx-P4.md:97`）已重写为「不改数据集 / 终局单行 44B / required 778≤780 / 基线未重建」，与实测一致；§4:71 含 `git checkout`+`git diff --exit-code` 退出 0 与双口径 sha 的「基准数据回滚证明」；§7:110 明确 dataset 与 `baselines/context-v1/` 保持 HEAD 原样。
- 契约 `docs/contracts/context-management-v1.md:857` 已知事项 10 已改为「Ctx-P4 设计裁决 D1（C05b 终局通知压缩，基准数据未改）」，含 44B、778≤780、未升 hash、baselines 未重建；§19.1 `:869` Ctx-P4 行更新为「完成…1910 passed/4 skipped，GATE_EXIT=0」。
- 计划 §6 五项 `[x]` 保留，`:73` 落地补记已含返工口径（44B 压缩、dataset 保持 HEAD 900、未重建基线）；无「改数据集适配」残留。
- `CONTRACTS.md` diff 仅含预期三处：§2.1 组件化/控制块/Adapter 合并 bullet（`:259` 附近）、§7.12 manifest/baseline 字段与 v6 口径 + 终局压缩说明（`:451-455`）、§8.4 的 Ctx-P4 修订段（`:537`）；ADR-0038 `:71` 偏差登记已改为「C05b 终局通知压缩（数据集回滚至 HEAD、未重建基线）」。
- 此前复核非阻塞项：N1（报告 §6 D1 算术/口径）已修；N2（行号偏移）基本已修（抽查 15 处行号一致，仅渲染器末行 `:143-176` 与实际 `:143-181` 差 5 行，见 §7 N-a）；N4（acceptance 历史测试命名）已在报告 §7:114 明确记录、因 write scope 未改名。

## 7. 非阻塞发现（N 列表，建议不阻塞放行）

- **N-a 行号残留**：报告 §2.1 写 `_run_budget_notice_text` 为 `:143-176`，返工后实际为 `:143-181`（早退+docstring 使函数尾行后移）；其余抽查行号（`:199/:205/:307/:334/:371/:414/:446/:468/:535/:636/:678/:1158/:1202`）均与当前文件一致。建议下次文档修订时补齐。
- **N-b 不可达分支（实现 nit）**：早退后 `elif notice.remaining_model_calls is not None and ... <= 1`（`:172-176`）对非 final 终局调用不可达（final 走 `:167-171`；`remaining_model_calls` 为 None/大于 1 也不进入该分支）。行为无害，但建议删除或注明由早退覆盖，避免读者误解。
- **N-c「Run events」表述不准确（P4 遗留，非返工引入）**：报告 §6 D1（`:97`）与 builder docstring（`:145-148`）称结构化控制字段仍保留在「`snapshot.build_metadata` 与 Run events」；实测 `ModelStarted` 事件载荷（`engine.py:6329-6352`）仅含 `snapshot_id`/`snapshot_hash`/`context_budget`/`source_versions` 等，不含 `build_metadata`/`run_budget`（结构化 notice 在 `snapshot.build_metadata`，`builder.py:628`）。建议收窄措辞为「build metadata（及模型请求证据调用点）」，或在后续事件 schema 扩展时再声明。
- **N-d「分段 hash」声明未实现（P4 遗留目标描述）**：`CONTRACTS.md:537`（2026-12-09 修订段）与 `docs/superpowers/plans/...:67` 称 Model Adapter 负责「最终合并与分段 hash」；实际 Adapter 仅按 `\n\n` 合并前导 SYSTEM 消息并计算 run 级 `prompt_cache_key`（`backend/src/harness_adapters/model/chat_completions.py:795-860`），无分段 hash。`docs/contracts/context-management-v1.md` §4/§13 未强制该项。建议在 CONTRACTS.md/plan 修正措辞或登记为 P7 待办（对应 07 报告 N3，仍开放）。
- **N-e 基线恢复 E2E 缺口（延续 P3 N5）**：`test_context_manifest_baseline.py:121-171` 的恢复用例仍以直接调用 `runtime._restore_context_baseline` 为主；真实 Run 仅覆盖稳定基线（t4）。非本返工范围。
- **N-f 耗时差异**：报告 §4 #1 5.92s vs 我 6.57s、门禁 197.83s vs 202.75s，均为机器负载差异，计数/结论一致，不构成问题。

## 8. 工作树与交付状态

- HEAD `bde3333`（无 commit）；`git status --porcelain` 36 行 = 23 modified + 13 untracked，与交接一致；`context-v1.json` 已不在 modified 列表。
- `git diff --exit-code -- backend/evals/harness/datasets/context-v1.json` → 0；`git diff --exit-code -- backend/evals/harness/baselines` → 0；无 P5 内容（plan §7 未勾选）。
- 探针与日志仅位于 `backend/.artifacts/audit-ctx-p4/`（gitignored）：`fix_verify_probe.py`、`fix-verify-runs/`、`fix-verify-measure.json`、`gate-verify.log`；未污染工作树。
- 本报告为唯一写产出：`docs/audits/context-management-contract-2026-12-09/08-ctx-p4-fix-review.md`。

## 9. §19 建议状态

- **维持 Ctx-P4「完成」**：C05b 阻塞项已按 B1 路径修复（数据回滚 + 终局通知压缩），返工无越界、无基线重建、门禁 1910/4 PASS、文档同步。
- 可选：在 §19.1 Ctx-P4 行或交接记录中补一句「返工后独立复核 PASS（2026-12-09，08-ctx-p4-fix-review.md），门禁 1910/4」；无需新增已知事项编号。
- 建议将 N-b/N-c/N-d 作为 P5 前文档/实现清理项（非阻塞）。

## 10. 未验证项

- 真实 Provider 对多前导 SYSTEM 合并、中途 SYSTEM 控制消息、供应商缓存前缀收益：NOT RUN（沿用契约 §19 已知事项 11/13 口径）。
- 基线恢复的 journal 篡改端到端失败路径（E2E）：仍未覆盖（N-e）。
- 门禁可信度 B09-2/B10-1 的既有结论未在本次重验；PASS 仅代表当前门禁口径。
- `context-v2` 场景（C05a 等）不在本返工范围。
