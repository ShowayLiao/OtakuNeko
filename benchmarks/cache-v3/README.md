# cache-v3 — 固定轨迹基线数据集（Cache Benchmark）

- schema：Context Dataset 3.0（`schema_version: "3.0"`，在 cache-v2 的 2.1 之上新增可选顶层 `trajectory` 块）
- 版本：`1.0.0`
- case 数：23（与 `benchmarks/cache-v2` 逐字一致，仅 `CACHE-IDENTICAL` 的 `context.repeat` 改为 `2`）
- 数据：scripted turns（offline）+ `benchmarks/cache-v1/fixtures/` 合成业务 fixtures（通过 `fixture_files` 引用）
- 目标：在 cache 优化（P1–P7）迭代期间提供**固定调用轨迹**的离线基线——同一数据集连续多次执行必须产出完全相同的调用集合与轨迹指纹，任何改变调用时序、工具参数或状态转换的改动都会被严格比较检出。

## 与 cache-v2 的差异

仅四处，其余资产（fixtures / fixture_files / case 内容）从 cache-v2 脚本复制：

1. `dataset.json`：`schema_version` 2.1 → 3.0，`dataset_id` → `cache-v3`，`version` → `1.0.0`。
2. `dataset.json` 顶层新增 `trajectory` 块（`schema: "wire-view/1"`、`capture: "probe"`、`compare: "strict"`、`segments: ["stage","kind","attempt","status"]`）。
3. `CACHE-IDENTICAL.context.repeat` 设为 `2`：runner 对每个 case 取 `max(options.repeat, context.repeat)`，保证该 case 至少执行两次，用于跨 repeat 的轨迹一致性比较。
4. `profiles.*.budget.max_cases` 与 `suite.json` 的 `budget.max_cases` 各 +1：runner 的 `SuiteBudgetController` 按**每次 repeat** 消耗一次 `max_cases` admission，`CACHE-IDENTICAL` 的第二次 repeat 需要额外一个槽位，否则 profile 尾部 case 会被预算拒绝（smoke 3 / standard 7 / business 22 / full 24；suite 24）。

`gate.json` 在 cache-v2 阈值基础上新增 `trajectory` 块（`require_identical` / `baseline_dir`）；该块当前不被 gate 解析器消费（`context evaluate --gate` 只读 `gates.*` 与顶层阈值，未知顶层 key 被忽略），作为固定轨迹基线的声明式约定保留。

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

## Profiles

Case 集合与 cache-v2 相同；`max_cases` 按“每次 repeat 消耗一次 admission”各 +1（`stress` 预算充裕，保持不变）：

| Profile | Case 数 | 预算 max_cases / max_total_tokens |
|---|---|---|
| smoke | 2 | 3 / 10,000 |
| standard | 6 | 7 / 40,000 |
| business | 21 | 22 / 150,000 |
| full | 23 | 24 / 400,000 |
| stress | 23 | 60 / 800,000 |

## 运行

```powershell
# 离线 smoke（默认 profile 为 standard）
.\benchmarks\run-context.ps1 -Suite cache-v3 -Profile smoke -NoOpen
.\benchmarks\run-context.ps1 -Suite cache-v3 -Profile full

# 指定单 case
.\benchmarks\run-context.ps1 -Suite cache-v3 -Case CACHE-IDENTICAL
```

直接 CLI：

```powershell
cd backend
uv run --locked python scripts/evaluate.py context run --suite ..\benchmarks\cache-v3\suite.json --profile smoke --output-dir ..\benchmarks\cache-v3\runs
uv run --locked python scripts/evaluate.py context evaluate --report ..\benchmarks\cache-v3\runs\<run_id> --gate ..\benchmarks\cache-v3\gate.json
```

`run-context.ps1` 按 suite 目录名解析：`-Suite cache-v3` 等价于 `benchmarks/cache-v3/suite.json`；报告写入 `<run_dir>/cache-v3/context-report.json`。

## 门禁（`gate.json`）

- `offline_deterministic`：pass_rate/completion/failing/usage coverage + repeat determinism。
- `live_paid`：live 模式阈值 + usage coverage + `require_provider_request_evidence`。
- `baseline_compare`：compatible/regressions/`max_cache_hit_drop`/`max_input_token_growth`；需显式 `--baseline`。
- `trajectory`：声明固定轨迹基线的期望（`require_identical: true`），基线与本目录 `baselines/` 关联；解析器不消费，供后续轨迹比较接入。

## 基线

- 路径：`benchmarks/cache-v3/baselines/v3.0.0-baseline1/`（P1 发布的优化前固定轨迹基线）。
- 内容：`baseline.json`（实验版本指纹 / 命令 / 分阶段汇总 / 复现性证据）、`trajectory-fingerprints.json`（按 case+repeat 的轨迹指纹与分段计数）、`context-report.{json,md}`、每个 case 的 `calls.jsonl` / `trajectory.jsonl` / `context-diff.json` / `record/` 与 `warmup/`、`SHA256SUMS`。
- 复现性：两次独立 offline full run 的 117 条确定性调用记录与 30 个测量/warmup 轨迹逐条一致（`reproducibility.json`）。
- 比较：后续 `context compare --baseline <baseline_id> --candidate <run_dir>` 以该目录为优化前参照。

## 固定轨迹验收口径

1. 同一模式、同一 seed、同一数据集重复执行：调用集合（stage/kind/attempt/status/工具参数）与轨迹指纹一致。
2. 任何缓存优化改动后重新执行：若轨迹发生变化，`baseline_compare` 或轨迹比较必须显式报告差异，不得以“命中率更好”掩盖语义变化。
3. `CACHE-IDENTICAL` 至少重复两次，验证 warmup → measurement 的跨 repeat 确定性。

## 已知限制

- 依赖 cache-v1 合成 fixtures，不接真实业务服务。
- `trajectory` gate 块目前是声明式约定：捕获与自比较已由 `backend/benchmark/trajectory.py` 和运行管线接入，但 `context evaluate --gate` 尚未读取该块；跨 run 基线比较使用 `baseline_compare`。
- P1 基线已发布；后续优化（P2–P6）的 run 必须与该基线的确定性调用记录和轨迹指纹比较，不得以“命中率提升”掩盖调用语义变化。
