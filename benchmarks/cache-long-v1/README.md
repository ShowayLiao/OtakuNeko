# cache-long-v1 — 长会话真实缓存测量套件

用于回答“为什么真实 Provider 命中率达不到 90%”：把**稳定追加能力**、**预算压力下的压缩策略**、**工具循环结果治理**拆成可分别测量的 case。离线模式只验证脚本与管线；真实命中率必须运行 `-Mode live` 并从 Provider `prompt_cache_hit_tokens` / `prompt_cache_miss_tokens` 读取。

## Cases

| Case | 组别 | 配置 | 用途 |
| --- | --- | --- | --- |
| LONG-APPEND-01 | 对照 | 128 轮、window 32768、`cache_epoch_turns` 未启用 | 只追加、不压缩；验证稳定前缀下真实命中上限 |
| LONG-EPOCH-LEGACY-01 | 压缩压力 | 48 轮、window 8192、旧 recent-turns 选择 | 基线：窗口溢出后早期消息滑动，缓存前缀被破坏 |
| LONG-EPOCH-CACHE-01 | 压缩压力 | 与 LEGACY 相同的 48 轮/窗口，`cache_epoch_turns=4` | 固定 epoch 摘要前缀 + 原始尾部；当前 epoch 尾部超限时使用 provisional tail 摘要 |
| TOOL-LOOP-LEGACY-01 | 工具循环 | 单轮推荐问题，不主动限制工具结果 | 基线：大 tool_result 在上下文内原样增长 |
| TOOL-LOOP-GOVERNED-01 | 工具循环 | 相同问题，`tool_microcompact_threshold_chars=800` | 超过阈值的 tool_result 在上下文仍充足时即做确定性 extractive microcompact |

两个 opt-in 参数默认均不启用；cache-v3 的离线/在线基线与生产默认行为不变。长会话回显 prompt 是受控微负载（不检验长期回忆准确率），扩大使用范围前必须增加信息保持/任务质量评测。

## 运行

在仓库根执行（live 需先配置 Provider profile）：

    .\benchmarks\run-context.cmd -Suite cache-long-v1 -Profile full -Mode offline
    .\benchmarks\run-context.cmd -Suite cache-long-v1 -Profile full -Mode live -AllowPaid -Provider deepseek

推荐结果与限制见 `docs/reports/Context-Cache-Long-Session-Optimization.md`。首次 live 参考基线：`567eeb4b5f3e3eb0c802dd799a2576617a89e86d008e81c7cf8cdda8e7d67281`。