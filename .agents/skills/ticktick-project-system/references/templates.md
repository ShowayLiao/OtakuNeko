# Templates

Use these as field templates. Keep them concise; omit fields that do not improve a decision.

## LLM project — `00｜问题定义`

```markdown
# Outcome

# Observed Problem

# Why It Matters

# Definition of Done

# Guardrails

# Current Stage / Direction
```

## LLM project — `01｜指标面板`

```markdown
# Current Best

# Core Metrics
| Metric | Baseline | Current | Target |
|---|---:|---:|---:|
| | | | |

# Guardrails
| Metric | Baseline | Current | Floor/Ceiling |
|---|---:|---:|---:|
| | | | |

# Current Bottleneck

# Current Direction

# Latest Decision
```

## LLM hypothesis parent task

Suggested title: `Hxxx｜一句话写清假设`

```markdown
## Observation｜观察到什么？

## Problem｜需要解释什么？

## Hypothesis｜假设

## Prediction｜如果成立应看到什么？

## Evidence Needed｜最小证据
- [ ]

## Evidence｜实验后填写
支持：
反对：
异常：

## Conclusion
- [ ] Supported
- [ ] Rejected
- [ ] Partially Supported
- [ ] Insufficient Evidence
- [ ] Parked

结论：

## Decision｜下一步

## Artifacts
Run/WandB:
Checkpoint:
Config:
Commit/Report:
```

## Agent project — `00｜Project Definition`

```markdown
# Outcome

# Scope

# Non-goals

# Definition of Done

# Current Stage / Version

# Links
Repo:
Eval:
Docs:
```

## Agent project — `01｜System Metrics`

```markdown
# Current Version

# Core Metrics
| Metric | Baseline | Current | Target |
|---|---:|---:|---:|
| | | | |

# Current Bottlenecks
1.

# Current Best
Commit:
Benchmark:
Eval:

# Current Focus

# Regression Guardrails

# Latest Decision
```

## Agent capability parent task

Suggested title: `Capability Name｜vN`

```markdown
## Problem｜为什么需要这个能力？

## Goal｜要做到什么？

## Scope
包含：
不包含：

## Expected Behavior

## Acceptance Criteria
- [ ]

## Metrics
Baseline:
Target:

## Result｜完成后填写

## Decision
- [ ] Accept
- [ ] Iterate
- [ ] Rework
- [ ] Revert
- [ ] Park

原因：

## Next

## Artifacts
PR/Commit:
Benchmark/Eval:
Docs:
```

## AI Action subtask

Suggested title: `Axxx｜一次可独立委派的工作包`

```markdown
## Objective

## Context
父假设 / Capability：
Baseline：
Relevant links/files：

## Task
完成必要的实现 / 实验 / eval / 分析，以回答 Objective。
允许 AI 自主决定低层实现步骤。

## Constraints
-

## Acceptance / Evidence
- [ ] 核心结果已产生
- [ ] 必要 regression 已检查
- [ ] 异常已说明
- [ ] 给出明确结论/建议

## Output
结果摘要：
关键指标：
结论：
下一步：

## Artifacts
PR/Commit:
Run/Eval:
Report:
```

## Weekly Review

```markdown
# Weekly Review｜Week __

## 1. Clear Inputs
- [ ] Apple Reminders Inbox processed
- [ ] Apple Notes Inbox triaged

## 2. Calendar
- [ ] Review next 2 weeks of hard commitments/deadlines
需要提前准备：

## 3. Active Projects

### Project: ______
本周最重要进展：
当前 Bottleneck：

LLM research:
- Core Metric: Baseline / Current / Target
- Current Hypothesis:
- Evidence learned this week:
- Status: Open / Testing / Supported / Rejected / Partial / Parked
- Next question:
- [ ] Metric dashboard updated

Agent development:
- Current Capability:
- Acceptance state:
- Key result/regression:
- Decision: Accept / Iterate / Rework / Park
- Next capability:

## 4. Waiting / Blocked
Waiting that can resume:
Blocked and smallest unblock action:

## 5. Routines / Habits
需要调整的 Routine：
需要 Keep / Lower / Pause / Convert / Delete 的 Habit：

## 6. Reflection
做对了什么：
最大浪费：
重复出现的问题：
应该停止什么：
本周最重要的新认知：

## 7. Next Week Focus
ONE BIG THING:
完成/判断标准：

SECONDARY (max 2):
1.
2.

NOT THIS WEEK:
-

## 8. Materialize Execution
- [ ] Focus 对应已有父任务
- [ ] 需要的 AI Action 已存在
- [ ] 少量真正下一步标记 `#next`
- [ ] Waiting 标记 `#waiting`
- [ ] Blocked 标记 `#blocked`
- [ ] 仅真正近期承诺的任务设置日期
```
