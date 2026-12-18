# Examples

## Example A — LLM algorithm research

User plan:

- Problem: repo-level coding underperforms single-file coding.
- Metric: RepoBench 42 -> target 55; general must remain >=72.5.
- Current direction: training strategy.
- Hypothesis: DPO beta is too high for hard pairs.
- AI can run the required sweep and eval end-to-end.

Materialize as:

```text
P｜Model-X Optimization

📌 00｜问题定义
📌 01｜指标面板

M2｜Training Direction
  H021｜DPO beta 过高限制 hard-task 学习
    A021｜完成 beta sensitivity 验证并给出证据与下一步建议  #next
```

Do not create separate tasks for config edits, launch commands, plotting, downloading logs, or each beta value. Put variants in the AI Action checklist/details.

## Example B — Agent development

User plan:

- Project: Harness Agent.
- Bottleneck: long-context degradation.
- Capability: Context Compaction v1.
- Acceptance: 100k+ tasks continue, tool state valid, regression <2%, token use -25%.
- AI can implement and run regression evaluation.

Materialize as:

```text
P｜Harness Agent

📌 00｜Project Definition
📌 01｜System Metrics

CONTEXT & MEMORY
  Context Compaction｜v1
    A031｜实现 v1 并完成 long-task eval + regression + 结论  #next
```

Do not create tasks for individual functions/files unless they need independent human tracking.

## Example C — Weekly focus

Do not create a second task tree for weekly goals.

Weekly Review may select:

```text
ONE BIG THING
LLM: determine whether H021 is the current bottleneck.

SECONDARY
Agent: Context Compaction v1 reaches an acceptance decision.
Health: complete 3 strength sessions.

NOT THIS WEEK
New RL direction; Agent UI refactor.
```

Then tag only the immediate corresponding AI Actions as `#next`.
