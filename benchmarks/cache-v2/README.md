# cache-v2 — 正式业务数据集（Cache Benchmark）

- schema：Context Dataset 2.1（`schema_version: "2.1"`）
- 版本：`1.0.0-business`
- case 数：23
- 数据：scripted turns（offline）+ `benchmarks/cache-v1/fixtures/` 合成业务 fixtures（通过 `fixture_files` 引用）
- 目标：在**不接真实业务服务、不污染真实用户数据**的前提下，用固定数据验证缓存实验、业务链路前缀、长程压缩与报告/门禁/基线管线。

## Case 分组

| 分组 | Case | 关键点 |
|---|---|---|
| 基础缓存 (6) | CACHE-IDENTICAL / MUTATE-EARLY / MUTATE-USER / MUTATE-TAIL / APPEND / CROSS-SESSION | case 级 warmup；前缀变异位置；多轮追加；跨 Run/Session |
| 对话 (3) | CHAT-01 / CHAT-02 / CHAT-03 | 同一 Session 连续 3/4/5 轮用户消息 |
| 媒体 (2) | MEDIA-01 / MEDIA-02 | 媒体搜索→详情；搜索→Bangumi/TMDB 固定评分 |
| 推荐 (2) | REC-01 / REC-02 | 收藏画像 + 媒体/记忆检索推荐 |
| 收藏 (2) | COLLECTION-01 / COLLECTION-02 | 收藏查询；收藏→详情 |
| Memory (3) | MEMORY-01 / MEMORY-02 / MEMORY-03 | 记忆检索、偏好关联、多轮延续 |
| 工具 (3) | TOOL-01 / TOOL-02 / TOOL-03 | 多工具串联；并行双提案；双外部评分源 |
| 长程 (2) | LONG-01 (30 turns, window 1024) / LONG-02 (24 turns, window 1536) | 确定性历史窗口压缩证据 |

多轮 case 使用正常用户消息在同一 Session 中继续，不把多轮拼成一个 prompt。

## Profiles

| Profile | Case 数 | 估算调用 | 估算 input tokens | 估算 output tokens |
|---|---|---|---|---|
| smoke | 2 | 4 | 3,820 | 160 |
| standard | 6 | 13 | 13,260 | 514 |
| business | 21 | 55 | 61,350 | 2,070 |
| full | 23 | 109 | 165,678 | 3,887 |
| stress | 23 | 109 | 165,678 | 3,887 |

估算来自 `context list` 的 `dataset.profiles[*].estimated_*`（scripted turns 静态求和，非真实调用）；profile 预算在 `dataset.json` 的 `profiles.<name>.budget` 中，运行时与 CLI 显式预算合并（CLI 优先）。

## Fixtures

`benchmarks/cache-v1/fixtures/`：

1 用户 / 12 偏好 / 50 媒体 / 30 收藏 / 15 评价 / 10 Memory / 5 历史会话 / 20 Bangumi + 32 TMDB 固定响应。

- 全部为合成数据（`is_synthetic: true` / `fixture: true`）。
- `manifest.json` 记录 counts、每文件 SHA-256/bytes；生成脚本确定性（无 random/now/网络）。
- 完整性/确定性检查脚本：`backend/.artifacts/gen|check|verify_cache_v1_fixtures.py`。

## 运行

```powershell
# 离线（默认 standard profile）
.\benchmarks\run-context.ps1 -Suite cache-v2 -NoOpen
.\benchmarks\run-context.ps1 -Suite cache-v2 -Profile business
.\benchmarks\run-context.ps1 -Suite cache-v2 -Profile full

# 单 case 指定
.\benchmarks\run-context.ps1 -Suite cache-v2 -Case CACHE-IDENTICAL

# 回放 live 录制（需先有 live run）
.\benchmarks\run-context.ps1 -Suite cache-v2 -Mode replay -ReplaySource .\benchmarks\cache-v2\runs\<run_id>

# 真实供应商（需授权 + 配置 key；本仓库默认 NOT RUN）
.\benchmarks\run-context.ps1 -Suite cache-v2 -Mode live -Provider deepseek -AllowPaid
```

直接 CLI：

```powershell
cd backend
uv run --locked python scripts/evaluate.py context run --suite ..\benchmarks\cache-v2\suite.json --profile full --output-dir ..\benchmarks\cache-v2\runs
uv run --locked python scripts/evaluate.py context evaluate --report ..\benchmarks\cache-v2\runs\<run_id> --gate ..\benchmarks\cache-v2\gate.json
```

## 门禁（`gate.json`）

- `offline_deterministic`：pass_rate/completion/failing/usage coverage + repeat determinism / replay 指纹。
- `live_paid`：live 模式阈值 + usage coverage + `require_provider_request_evidence`（live 缺少 request evidence 会 FAIL）。
- `baseline_compare`：compatible/regressions/`max_cache_hit_drop`/`max_input_token_growth`；需显式 `--baseline`。

`run-context.ps1` 自动选择 **profile+mode 匹配** 的 baseline；无匹配时打印 `baseline: none matches ...; comparison skipped (NOT RUN)`，不会拿 full 基线比较 standard。

## 基线

- 路径：`benchmarks/cache-v2/baselines/<baseline_id>/`（内容寻址，含 manifest/SHA256SUMS/报告/逐 case calls）。
- 已发布基线：见 `baselines/` 下唯一目录；比较时用其目录名（id）。
- 发布：`context baseline --report <run_dir> --label dataset=cache-v2 --label stage=baseline`；不完整 run 默认拒绝发布。

## 指标口径

- 每次调用 `usage` 来源：offline = scripted；replay = live 录制；live = 供应商真实返回。
- 命中率：单次 `cache_read/input`；多次 `Σcache_read/Σinput`；未知 `—`，真实 0 保留 0。
- `latency`/`ttft`/`provider_usage`：offline scripted 不提供 → null；live 有真实值。
- warmup 调用独立归档（`aggregates_by_stage.warmup`），顶层 `aggregates` 只统计 measurement。

## 查看结果

```powershell
.\benchmarks\show-usage.cmd                     # 最新 run
.\benchmarks\show-usage.cmd 20261206T071241     # run id 前缀
```

报告：`<run_dir>/cache-v2/context-report.{json,md}`；原始：`<case>/calls.jsonl`、`<case>/warmup/calls.jsonl`、`<case>/replay.jsonl`、`<case>/context-diff.json`。

## 已知限制

- Live 未执行（NOT RUN）；offline 命中率不是供应商真实表现。
- 业务服务为 fixture 模拟，未接真实 Media/Collection/Memory/Source Provider。
- LONG 仅验证确定性历史窗口压缩，不含 LLM summary。
- scripted 文案断言在 live/live 回放中被跳过（见报告 notes）；live PASS 以 Run 状态/disposition/调用数为准。
