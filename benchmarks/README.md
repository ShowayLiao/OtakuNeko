# Benchmark 测试集根目录

本目录集中存放可与业务代码分离的 Harness 评测集、运行结果与本地供应商配置。

## 目录约定

```
benchmarks/
├── README.md                  # 本文件
├── run-context.ps1            # 一键运行脚本（PowerShell）
├── run-context.cmd            # 双击入口（无参数时交互选择）
├── cache-v1/                  # 占位回归数据集（2 case，仅验证管线，不用于性能统计）
│   ├── dataset.json           # context-v1 schema 2.1 数据集（固定对话 + scripted 用量）
│   ├── suite.json             # 套件（kind=context，dataset 相对引用）
│   ├── gate.json              # 门禁阈值 + live 预算上限
│   ├── README.md              # 用例说明
│   └── runs/                  # 每次运行的归档结果（自动生成，git 忽略）
│       ├── index.md           # 运行索引（最新在前，含结果/Token/缓存命中/报告链接）
│       └── <run_id>/          # report.json、report.md、<suite>/context-report.json 等
├── cache-v2/                  # 正式业务数据集（23 case：缓存实验/对话/媒体/推荐/收藏/Memory/工具/长程）
│   ├── dataset.json           # schema 2.1，含 cache 实验配置、fixture_files、profiles 预算
│   ├── suite.json             # kind=context，dataset 相对引用
│   ├── gate.json              # 三类门禁：offline_deterministic / live_paid / baseline_compare
│   ├── README.md              # 用例、profiles、fixture、指标口径
│   ├── baselines/             # 内容寻址基线（已发布基线 + SHA256SUMS）
│   └── runs/                  # 运行归档（git 忽略）
└── store/                     # 供应商密钥存储（本地文件不进 git）
    ├── providers.example.json # 模板（提交）
    └── local/providers.json   # 真实 key（gitignore，自建）
```

新增测试集时复制 `cache-v1/` 的结构，改 `suite_id`/`dataset_id`，数据集占位即可先跑通
offline 管线；`suite.json` 里的 `"dataset": "dataset.json"` 会相对 suite 文件自身目录解析。

## 两个内置数据集

- `cache-v1/`：2 case 占位集，只用于验证统计/报告/门禁/回放管线，**不用于缓存性能统计**。
- `cache-v2/`：23 case 正式业务数据集（6 缓存实验 + 3 对话 + 2 媒体 + 2 推荐 + 2 收藏 + 3 Memory + 3 工具 + 2 长程），
  带 `profiles`（smoke/standard/business/full/stress）、fixtures 引用、case 级 warmup、前缀诊断与长程压缩证据。
  用法见 `cache-v2/README.md`；正式实施报告见 `docs/reports/cache-benchmark-business-dataset-implementation-report.md`。

## 运行方式

命令行（带参数，指定数据集）：

```powershell
# 离线跑指定数据集（默认 standard profile，输出到 cache-v1/runs/）
.\benchmarks\run-context.ps1 -Suite cache-v1 -Mode offline

# 复跑全部 case，指定 profile/repeat/case
.\benchmarks\run-context.ps1 -Suite cache-v1 -Profile full -Repeat 2 -Case CACHE-HIT

# 真实供应商（需先准备 benchmarks/store/local/providers.json 与对应 key）
.\benchmarks\run-context.ps1 -Suite cache-v1 -Mode live -Provider deepseek -AllowPaid
```

双击 `run-context.cmd` 无参数运行时会进入交互选择（测试集 / 模式 / 供应商），结束后
自动刷新 `runs/index.md`、执行门禁并打开本次结果目录。

## 三种模式

| 模式 | 是否联网 | usage 来源 | 用途 |
| --- | --- | --- | --- |
| `offline` | 否 | `dataset.json` 里写死的 scripted usage | 回归统计/报告/门禁管线 |
| `replay` | 否 | 回放 live 录制下来的真实响应（`replay.jsonl`） | 无需再次付费即可回归真实数据 |
| `live` | 是（真实付费） | 供应商真实返回，经 Adapter 归一 | 真实缓存指标 |

`live` 运行会把每次真实调用录制到每个 case 目录的 `replay.jsonl`，并把真实
`usage`（含 `cache_read`/`cache_miss`）、`provider_usage` 原始计数与
`request_evidence` 写入 `calls.jsonl`；之后可以离线回放同一批请求：

```powershell
# <run_dir> 是 live 运行产生的 benchmarks/cache-v1/runs/<run_id>
.\benchmarks\run-context.ps1 -Suite cache-v1 -Mode replay -ReplaySource .\benchmarks\cache-v1\runs\<run_id>
```

若 live 运行被预算门禁提前截断（例如 `max_cases` 小于 case 数），回放时缺失的 case
会标记为 `NOT_RUN`（`skipped`），门禁会如实报 FAIL；放开 `gate.json` 的 `live.max_cases`
后再录一次即可得到完整基线。
### 本地回放与公开包缺失提示

- 公开包和公开文档不包含回放捕获文件（`replay.jsonl`）、本地回放映射表或真实本机路径，也不附带任何预设本地回放配置；回放数据仅保留在本机仓外。
- 如需在本机显式回放，必须提供仓外本地回放根或仓外本地映射 JSON 文件；以下示例只使用占位值，不代表包内提供任何真实路径或映射：

  ```powershell
  # 外部回放根（占位值）
  python scripts/evaluate.py context run --suite <suite-id> --mode replay --replay-source <external-replay-root>
  # 外部本地映射文件（按基线选择；占位值）
  python scripts/evaluate.py context run --suite <suite-id> --mode replay --replay-source <local-replay-map.json> --replay-baseline <baseline-id>
  ```

- 未配置回放映射/回放源、映射文件或目标缺失、基线或案例错配、目标越出允许根时，回放会给出明确错误并将对应 case 标记为 `NOT_RUN`/`skipped`，不得误判为通过。


`live` 的 PASS 判据是「Run succeeded + disposition 合理 + 调用数/工具断言成立」：
数据集里写死的脚本化回答文本断言（`final_answer_contains` 等）只对 offline/replay 生效，
真实供应商的回答不会与占位文案一致，因此 live 与 live 录制回放会自动跳过这些文案断言
（报告 `notes` 会注明）。live 失败时应查 Run 状态、`final_disposition`、`model_calls_max`
与 `calls.jsonl`，而不是回答文本。缓存类 case 的输入末尾已要求模型「直接回答、不要调用
工具」，但真实模型仍可能选择工具（`decision=invoke`/`finish=tool_proposals`），此时该次
Run 没有最终回答、case 会 FAIL——用量仍会记录，重跑即可；这不影响已经记录的真实缓存计数。

## 跑完一轮怎么看指标

最快的办法是运行自带的结果查看命令（默认输出最新一次 run，也可以传 run id 前缀）：

```powershell
.\benchmarks\show-usage.cmd                 # 最新一次 run
.\benchmarks\show-usage.cmd 20261205T150943 # 指定 run（前缀匹配）
```

它会打印 run 的 mode/commit/gate、每个 case 的 `calls`/`input`/`output`/`cache_read`/命中率、
汇总的 `weighted cache hit = Σcache_read / Σinput`、供应商原始 `hit/miss` 计数，以及报告与
`calls.jsonl` 的**绝对路径**。run 的确切目录就是脚本最后打印的 `run dir:`
（`benchmarks/cache-v1/runs/<run_id>/`），也可以直接打开 `runs/index.md` 点进最新一次。

需要看原始字段时：

- 生成一份单文件 HTML 报告（自包含、可离线打开，含 KPI、分阶段、缓存实验、
  业务 case、门禁与图表）：

  ```powershell
  cd backend
  uv run --locked python ../benchmarks/render_run_html.py ../benchmarks/cache-v2/runs/<run_id>
  # 输出：<run_dir>/run-report.html
  ```

- `<run_dir>/<suite_id>/context-report.md` / `.json`：每 case 汇总 + `aggregates`；
- `<run_dir>/<suite_id>/<case_id>/calls.jsonl`：一行一次调用，重点看
  `usage.raw.provider_usage.prompt_cache_hit_tokens` / `prompt_cache_miss_tokens`（供应商原始计数）、
  `usage.raw.cache_read_tokens`（归一值）与 `request_evidence.request_hash`；
- `<run_dir>/<suite_id>/<case_id>/replay.jsonl`：live 录制文件，可用于后续离线回放。

## 结果与门禁

- 每次运行的归档目录：`<suite>/runs/<run_id>/`，内含 `report.json`、`report.md`，
  以及 `<suite_id>/context-report.json`、逐 case `calls.jsonl` 与 `context-diff.json`。
- `runs/index.md` 由 `evaluate.py context run` 自动刷新（最新在前）。
- 门禁阈值来自 `<suite>/gate.json`（支持 `gates.offline_deterministic` / `gates.live_paid` / `gates.baseline_compare` 三段），
  运行后脚本调用 `evaluate.py context evaluate` 并把检查结果写入本次 run 目录的 `gate.json`。
- baseline 由脚本自动选择：只使用 `mode` 与 `profile` 都匹配的已发布基线；多个匹配时取
  `manifest.generated_at` 最新的一条（历史基线保留目录时不会误选旧基线）；没有匹配时打印
  `baseline: none matches ...; comparison skipped (NOT RUN)`，不会拿 full 基线比较 standard。
- `context list` 会给出各 profile 的 scripted 调用数/token 估算（静态求和，不触发调用）。
- 缓存命中率口径：`Σ cache_read / Σ input`（只统计同时已知这两项的调用），
  不使用算术平均；未知值显示 `—`，不当作 0。

## 供应商密钥存储（store/）

- `providers.example.json` 是模板，可提交；**真实密钥只放 `store/local/providers.json`
  或环境变量**，该目录已在 `.gitignore` 中忽略。
- 每个 profile 字段：`provider_id`、`endpoint`、`model`、`api_key_env`（推荐，从环境变量取）、
  `api_key`（仅本地文件可填，留空则用环境变量）、可选 `supports_tools`/`supports_stream`/
  `max_context_tokens`/`timeout_seconds`/`max_output_tokens`。
- 脚本把选中 profile 映射为 `HARNESS_MODEL_*` 环境变量后仅在本进程内生效，不打印密钥。
- 更安全的做法：只配置 `api_key_env`，把 key 放在用户级环境变量；未来可升级为
  Windows DPAPI 加密存储（脚本已按接口隔离，替换读取实现即可）。

## 预算与安全边界

- `live` 必须显式 `-AllowPaid`；双击交互时需手动输入 `YES` 确认。
- 预算上限来自 `gate.json` 的 `live` 段（`max_cases`、`max_total_tokens`、
  `max_output_tokens`、`warmup`），运行时通过 CLI 的 `--max-*` 门槛强制。
- 未配置供应商 key 时会在启动前直接报错，不会发起任何真实调用。
- 报告与索引只展示 token 计数与命中率，不打印密钥、请求正文或原始错误体。
