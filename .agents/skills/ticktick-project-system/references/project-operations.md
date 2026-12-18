# TickTick project operations

## 1. Classify the work

Choose exactly one primary project mode.

### LLM / algorithm research

Use when progress is driven by a measurable problem and changing beliefs.

Structure:

`Project list -> Stage/Direction group -> Hypothesis parent task -> AI Action subtask`

Top notes:

1. `00｜问题定义`
2. `01｜指标面板`

A parent hypothesis should contain Observation, Problem, Hypothesis, Prediction, Evidence, Conclusion, Decision.

An AI Action should be one independently delegable work package. It may include implementation, runs, eval, analysis, and report in one item when the agent can do them end-to-end.

### Agent / software-system development

Use when progress is driven by adding and stabilizing system capabilities.

Structure:

`Project list -> Workstream group -> Capability parent task -> AI Action subtask`

Top notes:

1. `00｜Project Definition`
2. `01｜System Metrics`

A parent capability should contain Problem, Goal, Scope, Expected Behavior, Acceptance Criteria, Metrics, Result, Decision, Next.

## 2. Normalize the proposed plan before creating anything

Compress the plan to management-relevant objects.

Remove low-level implementation actions such as editing files, adding functions, running shell commands, or plotting results unless they require independent human attention.

For LLM research:

- Keep the original measurable problem visible.
- Convert explanatory claims into hypotheses.
- Combine multiple runs/variants that answer one question into one AI Action or checklist, not many top-level tasks.
- A research stage/direction is a temporary search area and may be revisited.

For agent development:

- Convert feature descriptions into capabilities with explicit acceptance criteria.
- Group by stable workstream rather than by temporary implementation sequence.
- Treat release/maturity gates as capability or review tasks, not as the main grouping scheme.

## 3. Use conservative status and date rules

Allowed default tags:

- `#next`
- `#waiting`
- `#blocked`

Apply `#next` only to the smallest set of actions that are genuinely ready and worth doing now.

Do not assign dates to speculative future work. Add a TickTick date only when the user/plan has actually committed to handling the item on that date. TickTick dates are soft plans, not hard calendar commitments.

## 4. Materialize via MCP or CLI

Before mutation, follow [tool adapter](tool-adapter.md).

Creation order:

1. Find or create the project list.
2. Find or create top notes.
3. Find or create stage/workstream groups.
4. Find or create parent hypothesis/capability tasks.
5. Find or create AI Action subtasks.
6. Apply only necessary tags/dates.
7. Verify hierarchy and names by reading back created objects when the backend supports reads.

## 5. Idempotency

Do not duplicate an existing project merely because the wording differs slightly.

Prefer stable IDs/names:

- LLM hypothesis: `H001｜...`, `H002｜...`
- AI action: `A001｜...`, `A002｜...`
- Optional stage: `M0｜...`, `M1｜...`

When updating an existing project:

- Preserve completed historical hypotheses/capabilities.
- Update the top dashboard notes rather than creating new weekly copies.
- Add new hypotheses/capabilities only when they represent new management objects.
- Flag obsolete speculative tasks. Propose parking, archiving or closing them, and apply only authorized changes.

## 6. Weekly Review

When asked to create or run a Weekly Review, use the template in [templates](templates.md).

The review must end with:

- ONE BIG THING
- up to two SECONDARY focuses
- NOT THIS WEEK
- a small set of `#next` actions derived from those focuses

For LLM research, emphasize what was learned, supported, rejected, or remains uncertain.
For agent development, emphasize capability acceptance, regressions, system bottlenecks, and next decision.

## 7. Final report after writes

Summarize in compact form:

- project/list reused or created,
- top notes created/updated,
- groups created/reused,
- parent tasks created/updated,
- subtasks created/updated,
- tags/dates applied,
- anything skipped because the backend could not represent it.

If no TickTick backend is available, do not fabricate success. Produce a dry-run object plan using the same hierarchy and state what MCP/CLI capabilities are missing.
