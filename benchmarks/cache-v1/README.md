# cache-v1 — Prompt Cache 评测集（占位数据 + 真实 live 能力）

本目录是可直接从仓库根运行的测试集，用来打通「数据集 → 运行 → 报告 → 索引 → 门禁」
全链路。默认先用脚本化数据验证离线管线；`live` 模式已接通真实供应商调用、录制与
真实 usage 回填。

## 用例

| Case | 说明 | scripted usage |
| --- | --- | --- |
| `CACHE-HIT` | 相同固定前缀重复（repeat=2） | input 600 / output 20 / cache_read 512 / cache_miss 88 |
| `CACHE-MISS-PREFIX` | 前缀变化后的对照组 | input 600 / output 20 / cache_read 0 / cache_miss 600 |

offline 模式的数值是数据集里写死的 scripted usage，只验证统计与报告管线，**不代表真实缓存命中**。
live 模式会用供应商返回的真实 `prompt_cache_hit_tokens` / `prompt_cache_miss_tokens`
（DeepSeek）或其他供应商等价字段，经 Adapter 归一到 `cache_read` / `cache_miss`；
`calls.jsonl` 同时保留 `usage.raw.provider_usage` 原始计数与 `request_evidence`。

## 运行

```powershell
# 离线自检（不联网）
.\benchmarks\run-context.ps1 -Suite cache-v1

# 真实供应商（需先配置 benchmarks/store/local/providers.json 或对应 key 环境变量）
.\benchmarks\run-context.ps1 -Suite cache-v1 -Mode live -Provider deepseek -AllowPaid
```

结果在 `runs/`，索引 `runs/index.md`；门禁阈值见 `gate.json`。
live 运行结束后按提示用 `-Mode replay -ReplaySource <run_dir>` 离线回放录制结果。

跑完后查看指标（一条命令即可，默认取最新 run）：

```powershell
.\benchmarks\show-usage.cmd                 # 最新一次 run 的逐 case + 汇总指标 + 文件绝对路径
.\benchmarks\show-usage.cmd 20261205T150943 # 指定 run id 前缀
```

也可以直接打开 `runs/<run_id>/<suite>/context-report.md`（可读表格）或
`runs/<run_id>/<suite>/<case>/calls.jsonl`（每次调用的真实 usage 与 provider 原始计数）。

> live 的 PASS 判据：Run succeeded + disposition 合理 + 调用数/工具断言成立；数据集里的
> `final_answer_contains` 等脚本化文案断言只对 offline/replay 生效，真实模型回答不会与占位
> 文案一致，live 会自动跳过文案断言（报告 `notes` 注明）。首次 live 若 FAIL，请优先看
> `context-report.json` 的 `cases[].task_success`/`final_disposition`、`calls` 是否为空以及
> `calls.jsonl` 里的真实 usage，而不是回答文本。若某次调用 `decision=invoke` /
> `finish=tool_proposals`，说明模型选择了调用工具、该 Run 没有最终回答——缓存用量仍会记录，
> 重跑即可（数据集末尾已提示模型「直接回答、不要调用工具」以降低这种波动）。

## 如何换成真实固定对话

1. 修改 `dataset.json` 的 `turns[].content` 为固定的 System/历史/用户文本（保持 `turn_id` 稳定）。
2. 需要真实 usage 时用 `-Mode live`；scripted usage 仅用于离线回归。
3. 修改后重新跑 `run-context.ps1`，把稳定结果发布为基线：

```powershell
cd backend
uv run --locked python scripts/evaluate.py context baseline --report ../benchmarks/cache-v1/runs/<run_id> --baselines-root ../benchmarks/cache-v1/baselines
```

## 真实缓存观测口径

- 单次命中率 = `cache_read / input`；多次累计 = `Σ cache_read / Σ input`（不取算术平均）。
- 供应商未返回缓存字段时保持未知（`—`），不伪造 0%；input 为 0 时不计算命中率。
- DeepSeek 前缀缓存的命中取决于固定前缀、重复次数与缓存 TTL；用例里的 `repeat=2`
  与 live `warmup=1` 就是为观察同一前缀的第二次调用是否命中。
- live 的 `max_output_tokens` 由 `gate.json` 控制（默认 128），节省费用且不改变缓存语义。
