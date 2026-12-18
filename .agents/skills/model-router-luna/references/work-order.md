# Luna work orders

## Good Luna work

Typical candidates:

- implement a function or module from an already-settled interface;
- write or update tests for known behavior;
- repetitive or pattern-following refactors;
- symbol renames and mechanical migrations;
- straightforward CRUD or adapter implementations;
- update call sites after a coordinator-decided API change;
- fix lint, formatting, typing, or obvious build errors;
- update documentation to reflect already-decided behavior;
- inspect a bounded part of the repository and report concrete findings;
- run targeted verification and summarize failures;
- batch edits where each edit follows the same explicit rule.

## Keep with Astra/Sol

Do not delegate:

- unclear or conflicting requirements;
- architecture or public API design;
- database migration design;
- authentication, authorization, secrets, or trust-boundary decisions;
- difficult concurrency or distributed-system semantics;
- subtle correctness or performance tradeoffs where the approach is not settled;
- unknown-root-cause debugging before a bounded hypothesis exists;
- broad changes spanning coupled subsystems with unclear interactions;
- irreversible or destructive operations;
- final review and acceptance.

For mixed tasks, settle the design first, then delegate the implementation slice.

Use task-appropriate reasoning effort only if the current runtime supports it. Keep unresolved decisions with the coordinator.

## Work-order contract

Every Luna assignment must be self-contained enough to execute.

Include:

### Objective
What concrete outcome must exist when the worker finishes.

### Frozen decisions
Decisions Luna must treat as already settled.

### Scope
Relevant repository, modules, paths, or components.

### Allowed changes
Files or areas Luna may edit when known.

### Non-goals
Things the worker must not redesign or modify.

### Acceptance criteria
Observable conditions that establish success.

### Verification
Commands or checks to run, when known.

### Existing state
Relevant current edits, failing tests, reproduction steps, or constraints.

### Return format
Require:
- status: completed / blocked / failed;
- summary;
- files changed;
- checks run and results;
- assumptions;
- unresolved issues or decisions needed.

Always tell the worker:

> Work directly. Do not delegate further. Do not broaden scope. If a consequential decision is missing, stop and return it to the coordinator.

## Escalation

Return consequential decisions, security issues, scope changes or unexplained verification failures to the coordinator. If the approach fails, reassess the evidence before continuing.

## Review protocol

Check returned evidence against the acceptance criteria. Reuse successful, relevant checks unless later edits invalidate them.

Before accepting:

1. inspect repository status and the worker's changed files;
2. compare the diff with the original work order and non-goals;
3. verify consequential behavior and integration points;
4. inspect test/check output or run focused checks as needed;
5. account for pre-existing user changes;
6. reject unexpected architecture or scope expansion;
7. integrate only after the original acceptance criteria are met.
