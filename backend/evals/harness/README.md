# Harness Evaluation Assets

本目录保存离线评测所需的版本化资产。所有评测入口统一为 `backend/scripts/evaluate.py`。

## 目录

```text
evals/harness/
├── datasets/                 # 版本化数据集（Schema V2，断言只在评测侧）
│   ├── offline-v1.json       # 旧离线基线数据集（10 个脚本化 case）
│   ├── scenarios-v2.json     # P1 真实装配场景（10 个 case，含审批/恢复/注入）
│   ├── context-v1.json       # Context Engineering 数据集（Schema 2.1，C01–C07 扩展场景）
│   └── quality-v1.json       # 真实模型任务集（20 个，需显式 opt-in）
├── suites/                   # suite manifest（评测组合与可达性声明）
│   ├── scenarios-v2/suite.json      # fake 场景，INTEGRATION_VERIFIED
│   ├── context-v1/suite.json        # Context Engineering fake 场景，INTEGRATION_VERIFIED
│   ├── contracts-v1/suite.json      # CONTRACTS §5 契约不变量（pytest 节点）
│   ├── recovery-v1/suite.json       # 故障/恢复矩阵（pytest 节点 + 独立子进程）
│   ├── quality-v1/suite.json        # live 真实模型（默认不运行）
│   └── external/tau2/suite.json     # 外部 τ²-bench 适配器（官方资产不随仓库分发）
├── baselines/                # 基线期望指标与内容寻址 Context 基线
│   └── context-v1/<baseline-id>/    # manifest.json + SHA256SUMS + context-report.*
├── experiments/              # A/B 实验定义（budget-ab-v1.json）
└── external/tau2/            # 外部适配器的样例任务与说明
```

## 运行

```powershell
# 工作目录：backend
# 确定性套件（零费用）
uv run --locked python scripts/evaluate.py --suite scenarios-v2 --suite contracts-v1 `
  --artifacts-dir .artifacts/evals/benchmark `
  --report-json .artifacts/evals/benchmark/report.json `
  --report-md .artifacts/evals/benchmark/report.md --fail-on-regression

# 恢复矩阵（nightly）
uv run --locked python scripts/evaluate.py --suite recovery-v1 --fail-on-regression

# 真实模型（显式 opt-in，必须设置预算）
uv run --locked python scripts/evaluate.py --suite quality-v1 --mode live --allow-live `
  --max-cases 20 --max-cost-usd 2.0
```

约定：

- 数据集与 suite 均带版本号与 SHA256；运行报告记录 provenance（git commit、dirty 状态、源码摘要）。
- 修改基线必须显式操作并附差异说明，不得通过放宽断言消除失败。
- Fake 可达（`FAKE_VERIFIED`）与真实装配可达（`INTEGRATION_VERIFIED`）、真实模型可达（`LIVE_VERIFIED`）严格区分。
- 外部 Benchmark 的官方数据集/评分规则不得修改或私有化；无官方资产时如实返回 `NOT_RUN/NOT_REACHABLE`。

## Context Engineering Benchmark（`context` 子命令）

入口：`backend/scripts/evaluate.py context ...`（旧 CLI 路径不变）。

```powershell
# 工作目录：backend
uv run --locked python scripts/evaluate.py context list --suite context-v1
uv run --locked python scripts/evaluate.py context doctor --suite context-v1

# Full Offline（Standard 为 9 个 case，Full 增加 C07 压缩路径）
uv run --locked python scripts/evaluate.py context run --suite context-v1 --profile full `
  --output-dir .artifacts/context-benchmark/offline

# 发布内容寻址基线（默认写入 evals/harness/baselines/context-v1/<sha256>/，不覆盖已有基线）
uv run --locked python scripts/evaluate.py context baseline `
  --report .artifacts/context-benchmark/offline/<run>/context-v1/context-report.json `
  --label sample=full-offline

# 候选与历史基线比较（默认要求可比；--vary 显式声明允许变化的请求/缓存条件）
uv run --locked python scripts/evaluate.py context compare `
  --baseline evals/harness/baselines/context-v1/<baseline-id> `
  --candidate .artifacts/context-benchmark/offline/<run>/context-v1/context-report.json `
  --output-dir .artifacts/context-benchmark/comparison

# 读取既有报告执行正确性/完成率/覆盖率门槛（不发起模型调用）
uv run --locked python scripts/evaluate.py context evaluate --report <context-report.json>
```

退出码：`0` 全部通过；`1` 有 FAIL 状态/回归/不可比；`2` 参数、门禁或报告校验错误
（如 live 缺 `--allow-live/--allow-paid/预算`、发布不完整基线、`--max-model-calls` 预估值超限）。

基线规则：

- 基线 ID 为 canonical manifest 与结果文件 SHA256 的内容寻址摘要；发布先写 staging 再原子发布，
  相同内容返回已有 ID，不同内容绝不覆盖（碰撞报错）。
- Manifest 记录 git commit/工作区摘要、benchmark/fixture 版本、provider/model/profile、
  请求参数、缓存配置、模式、repeat/seed/warmup/间隔和预算。
- 比较器先核对供应商/模型/profile/场景版本/模式/样本数/采样参数/预热/间隔/缓存配置，
  默认拒绝不一致；加权缓存命中率按 `Σ cache_read / Σ input` 计算，覆盖率以实际派发 attempt 为分母。
- 普通 CI（`.github/workflows/harness-offline.yml` 的 `context-benchmark-deterministic`）
  只执行确定性 Offline、评估报告并在已有基线时比较；**禁止自动刷新基线**。
- 付费 Live 需要显式授权和模型配置；当前仓库授权范围内 Live 状态为 `NOT RUN`。
