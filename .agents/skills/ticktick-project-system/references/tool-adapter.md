# TickTick MCP / CLI Adapter Rules

This skill is backend-neutral. Never invent a TickTick MCP tool name, CLI command, flag, schema, or ID format.

## Discovery before writes

1. Inspect currently available MCP tools/connectors whose descriptions mention TickTick, 滴答清单, Dida, task lists, todos, projects, or task management.
2. If no MCP integration is available, inspect the environment/config for an explicitly configured TickTick CLI. Do not guess the executable name.
3. Read the actual tool schema or CLI help before issuing mutations.
4. If neither exists, stop mutation and return a dry-run object plan.

## Semantic capability map

Map the backend's real operations to these semantics when available:

- find/list folders or project containers;
- find/list ordinary lists;
- create/update a project list;
- create/update groups/sections;
- create/update notes or note-like tasks;
- create/update parent tasks;
- create/update subtasks;
- create/update checklists;
- set/remove tags;
- set/remove due date/time;
- set recurrence for routines;
- complete/archive/move items;
- fetch created objects for verification.

If the backend lacks a concept, degrade gracefully rather than simulating a misleading hierarchy.

Examples:

- If notes are unavailable, create a clearly prefixed non-action task such as `📌 00｜问题定义` and do not assign dates/tags.
- If groups/sections are unavailable, prefix task titles with the stage/workstream and keep the hierarchy shallow.
- If true subtasks are unavailable, use parent IDs/links if supported; otherwise use an explicit title prefix and report the limitation.

## Write safety

Planning, review and analysis are read-only unless the user also authorizes specific changes.

Limit writes to the TickTick project and operations the user actually requested. Verify the target, available permissions and current object state.

Require explicit confirmation for deletion, destructive overwrite or irreversible changes. If archiving, moving or closing is uncertain, propose the change and wait for authorization. If a write outcome is unknown, verify it before retrying.

## Idempotency strategy

Before creating:

1. Search exact normalized project/list name.
2. Search expected top-note titles.
3. Search group/section names.
4. Search task IDs/prefixes (`Hxxx`, `Axxx`) and normalized titles.
5. Reuse and update matching objects.

When IDs are returned by the backend, retain/reuse those IDs for subsequent writes in the same run.

Do not create duplicates solely because punctuation, spacing, or version formatting differs.

## Verification

After writes, if read operations exist:

- fetch the project/list;
- confirm groups/sections;
- confirm parent-child relationships;
- confirm tags/dates;
- report backend limitations or failed writes.

Never claim a project was created unless the backend returned success or read-back verification shows it exists.
