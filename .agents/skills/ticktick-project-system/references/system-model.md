# Personal System Model

## Application boundaries

### Apple Calendar — unified time axis

Use for events whose timing itself matters: meetings, appointments, travel, fixed reviews, hard deadlines, and other time commitments.

Scheduled Apple Reminders may also appear on the calendar as reminders. This does not make them calendar events; the source object remains a reminder.

### Apple Reminders — action capture and reminders

Primary list: `📥 Inbox`.

Interpretation:

- no date/time: captured but not yet organized;
- date/time present: a scheduled reminder, still possibly residing in Inbox;
- during processing, project work goes to TickTick, durable ideas go to Notes, true fixed-time events go to Calendar, trivial/obsolete items are deleted.

Do not build a parallel project system in Reminders.

### Apple Notes — durable cognition and collections

Suggested folders:

- `00｜Inbox`
- `10｜Knowledge`
- `20｜Thinking`
- `30｜Lists`
- `40｜Life`
- `90｜Archive`

Books, movies, series, games, restaurants, and places belong here as collections unless they are actively selected as project work.

### TickTick — execution system

TickTick owns:

- active Projects,
- recurring Routines,
- Habits,
- Weekly Review,
- project-level execution state.

Suggested top-level organization:

- `PROJECTS`
- `ROUTINES`
- `ARCHIVE`
- Habit module

## Core object definitions

### Project

A bounded attempt to change a state. It has an outcome, active problem/capability, and eventually an end/archive state.

### Routine

A repeating action that maintains a state. Example: strength training three times per week, weekly meal planning, monthly financial review.

### Habit

A behavior being trained toward automaticity. Example: in bed before 23:00, water target, daily reading. Keep active habits few.

### Library / collection

Something worth preserving or possibly consuming later, but not an obligation. Store in Notes, not TickTick tasks.

## TickTick semantics

Use one ordinary list per substantial project.

Use groups/sections differently by project type:

- LLM research: stage/direction of investigation.
- Agent development: stable system workstream.

Use parent tasks differently by project type:

- LLM research: falsifiable hypothesis.
- Agent development: verifiable capability.

Use subtasks as AI work packages, not manual micro-steps.

Use checklists inside a task for variants/runs/acceptance details that do not deserve independent scheduling or status.

## LLM research lifecycle

1. State the observed problem.
2. Quantify it with a metric and guardrails.
3. Propose a falsifiable hypothesis.
4. Delegate the smallest useful AI action that can produce evidence.
5. Record evidence/result.
6. Decide Supported / Rejected / Partially Supported / Insufficient Evidence / Parked.
7. Update metrics/current bottleneck.
8. Generate the next hypothesis or change the current stage/direction.

The parent hypothesis is complete only after Step 6.

## Agent development lifecycle

1. State the system problem.
2. Define the capability and expected behavior.
3. Define acceptance/eval and guardrails.
4. Delegate an AI action that implements and evaluates it.
5. Record result/regression.
6. Decide Accept / Iterate / Rework / Revert / Park.
7. Update system metrics/current bottleneck.

The parent capability is complete only after the acceptance decision.
