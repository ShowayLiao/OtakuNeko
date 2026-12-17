# Unbounded Budget and Journal Resource Metering

- Status: implementation complete; targeted gates PASS. The full `tests/harness`
  suite reports 16 failures after the policy update, all triaged as pre-existing
  drift or local environment issues unrelated to this change (see Verification).
- Policy update (2026-11-23): per an explicit operator instruction, production
  now also defaults to the unbounded budget; `bounded` is an explicit opt-in.
- Scope: Task A — trusted host-configurable unbounded Run budget (now the
  default, including production, after an explicit operator policy change);
  Task B — Journal-first resource metering and `RunResult.usage_summary`.
  Explicitly out of scope: adaptive budget governor, LLM budget evaluator,
  dynamic budget grants, Journal rewrite, second ledger, tool-approval or
  compaction removal.
- Reference baseline: `ARCHITECTURE.md`, `CONTRACTS.md`, `docs/adr/ADR-0023-budget-wrap-up-reservation-and-termination.md`,
  `docs/audits/adaptive-budget-architecture-audit.md`, `docs/reports/Run-Budget-Wrap-Up-2026-11-22.md`.

## 1. Design decisions

1. **Unbounded is an explicit contract value, not a large number.**
   `RunBudget` gains schema major `3` in which `max_model_calls`,
   `max_tool_calls` and `max_steps` may be `None`. `None` means "no cumulative
   Run limit for this dimension". `0` still means "zero allowance"; magic
   values such as `999999999` are never used. Schema `2.0` remains the default
   for finite budgets, so finite-budget behaviour, serialization and
   checkpoint versions are unchanged. A v1/v2 payload carrying `None` counts is
   rejected (`unbounded RunBudget counts require schema version 3`), therefore
   old snapshots are never silently upgraded to unbounded.
2. **The single existing ledger stays authoritative.** No second counter store
   is introduced. `RunState.budget_snapshot` remains the admission ledger
   (used/reserved model, tool and step counters plus the token ledger). New
   metering facts are derived from already-durable Journal facts (model events,
   step records, tool results) at terminal commit.
3. **Unbounded is enabled only by trusted host configuration.** A
   `HostConfig`/`BackendConfig` switch selects the Run budget template and now
   defaults to `unbounded`, including production, following an explicit
   operator policy decision to remove the artificial cumulative ceiling.
   `bounded` remains available as an opt-in hard ceiling (host `8/16/16`,
   browser `12/20/24`). There is no request field, tool argument or
   model-controlled path: `RunRequest` still has no budget field, and a
   server-side request budget can only tighten (never relax) the trusted
   template.
4. **Intersection merge semantics with `None` as infinity.**
   `AgentRuntime._effective_budget` takes the minimum over every non-`None`
   source (runtime template, profile `budget_limit`, optional requested budget)
   per dimension. The result is `None` only when every source for that
   dimension is `None`. A finite source always wins, so an unbounded profile or
   request can never widen a bounded template.
5. **Cumulative limits and single-request limits stay separate.** Removing
   cumulative Run caps does not touch provider context windows, per-request
   output reservation, context-builder limits or compaction: the browser
   `ContextBuilder` still uses `model_context_limit=1_048_576`,
   `reserved_output_tokens=16_384`; the host uses `4096`/`256`. Rate limits,
   deadlines, cancellation, approvals, ownership and tool policy are unchanged.
6. **Unbounded does not change exhaustion semantics of bounded runs.**
   ADR-0023 behaviour is preserved: budget notice only fires for finite
   near-limit dimensions, tools are rejected with `budget_exhausted` at the
   same boundaries, and a hard exhaustion still terminates `FAILED` with
   `budget_exhausted`. In unbounded mode no dimension can trigger those paths,
   so a Run ends by model `FINAL`, cancellation, deadline or another trusted
   boundary.
7. **Commits cannot raise an existing Run's limits.** `validate_budget_continuity`
   rejects any commit that raises a limit or turns a finite limit into
   unbounded. CAS still provides version consistency; this new invariant
   provides budget-authorization continuity. Recovery reuses the persisted
   snapshot and never recomputes or relaxes it.
8. **Usage is never fabricated.** Provider-reported usage is preserved as-is
   (`ModelUsage`, including cache fields and optional `reasoning_tokens`).
   Missing usage is represented as `None` and, on settlement, the pre-request
   reservation is moved into `estimated_unknown_*` — never reported as zero.
   Aggregates that need every call to be reported become `None` when the fact
   set is incomplete.
9. **No cost estimation.** There is no trusted model price table in the repo,
   so no per-token price is hard-coded. `cost_usd_micros` passes through only
   when the provider reports it; token counts and model identity are the
   durable facts.

## 2. Changed files

Core contracts / runtime:

- `backend/src/harness_core/contracts/execution.py` — `RunBudget` schema v3
  (`class RunBudget` at line 552; `remaining_model_calls` 685,
  `remaining_steps` 697; optional count maxima, `None`-aware invariants and
  `remaining_*`; v1/v2 payload compatibility).
- `backend/src/harness_core/runtime/budget.py` — `RunBudgetTracker` admission
  gates are `None`-aware (`remaining is not None and remaining <= 0`); token
  reservation/settlement unchanged.
- `backend/src/harness_core/runtime/engine.py` — `_budget_exhausted` (275),
  `_budget_at_most` (281); `_run_budget_notice` (4569) skips unbounded
  dimensions; all budget gates (context-summary, `_call_model`, streamed and
  non-streamed tool admission, approval) use the helpers; budget notice
  contract; provider/model identity passed to model events (`_recorded_provider_id`
  7399, `_usage_source` 7388, `_usage_complete` 7392); `_usage_summary` (7306)
  wired into all four terminal `RunResult` construction sites; `_finish`
  (7403); `_effective_budget` (7780) unbounded-aware intersection merge and
  schema upgrade only when the merged counts are unbounded; `_make_checkpoint`
  (7875) writes checkpoint version `3.0` only for budget major 3.
- `backend/src/harness_core/contracts/context.py` — `ContextRunBudgetNotice`
  (651) remaining counters become `int | None`.
- `backend/src/harness_core/context/builder.py` — `_run_budget_notice_text` (46)
  renders `unbounded` and only evaluates finite near-limit hints.
- `backend/src/harness_core/contracts/child_run.py` — `_minimum_budget` (213)
  is unbounded-aware; schema `3.0` only when the derived counts are unbounded.
- `backend/src/harness_core/state/checkpoint.py` — `_require_checkpoint_version`
  (31) accepts major `3`; `CHECKPOINT_VERSION` remains `2.5` for finite runs.
- `backend/src/harness_core/state/commit.py` — `validate_budget_continuity`
  (41) + call from `validate_journal_commit`.
- `backend/src/harness_core/contracts/models.py` — `ModelUsage.reasoning_tokens`
  (236), optional, included in `to_dict`/`from_dict`.
- `backend/src/harness_core/events/projector.py` — `model_started` (205),
  `model_completed` (248), `model_failed` (297): additive optional
  `provider_id`, `model_id`, `usage_source`, `usage_complete` keys; payload
  shape unchanged when the new kwargs are omitted.
- `backend/src/harness_core/observability/metrics.py` — `TYPE_CHECKING`-only
  `RunOutcome` import (breaks an engine↔metrics cycle) and `reasoning_tokens`
  aggregation for model-call and run metrics.
- `backend/src/harness_adapters/model/chat_completions.py` — `_decode_usage`
  (925) also decodes `completion_tokens_details.reasoning_tokens`.

Host / product wiring:

- `backend/src/harness_host/config.py` — `environment` and `budget_mode`
  fields (`HostConfig`, lines 50-51), allowlist and validation;
  `budget_mode` defaults to `unbounded` and `HostConfig.load` parses both keys
  with defaults `production`/`unbounded`.
- `backend/src/harness_host/composition.py` — `_BOUNDED_RUN_BUDGET` /
  `_UNBOUNDED_RUN_BUDGET` and `_runtime_budget` (74); `build_host` default
  template follows the trusted config, an explicit `budget` argument still
  wins.
- `backend/src/otakuneko_backend/config.py` — `agent_environment` /
  `agent_budget_mode` (62-63) from `OTAKUNEKO_AGENT_ENV` and
  `OTAKUNEKO_AGENT_BUDGET_MODE` (190-198); the budget mode defaults to
  `unbounded`.
- `backend/src/otakuneko_backend/browser_agent.py` — `_browser_run_budget` (76)
  chooses unbounded for the runtime template **and** the browser profile
  budget; the `bounded` mode restores `12/20/24`.
- `backend/src/otakuneko_backend/agent_http_api.py` —
  `_budget_exhausted_dimension` (69) is `None`-safe so unbounded snapshots do
  not raise `TypeError`.

Tests:

- `backend/tests/harness/contracts/test_unbounded_budget.py` (new, 10 tests).
- `backend/tests/harness/integration/test_unbounded_budget_run.py` (new,
  7 tests: config defaults, host snapshot, 100-model/150-tool long run,
  crash + recovery metering, finite regression, merge matrix, duration basis).
- Updated contract expectations caused by the additive metering fields:
  `backend/tests/harness/fixtures/contracts/vertical_slice.json`,
  `tests/harness/contracts/test_model_cache_usage.py`,
  `test_batch01_contracts.py`, `test_batch05_checkpoint.py`,
  `test_batch09_reasoning_adapter.py`,
  `tests/harness/integration/test_batch09_streaming.py`,
  `test_cache_prefix_serialization.py`.

Incidental pre-existing working-tree fixes (not part of the budget/metering
design, required to keep the suites runnable):

- `engine.py` streaming producer now wraps `ModelCapabilityError` / unexpected
  exceptions in `_ModelStreamFailure(...)`; the working tree had switched
  `handle_failure` to objects but left two string payloads.
- `harness_adapters/business/definitions.py` `_core_schema_projection` filters
  both `maxItems` and `minItems` (core validator supports only `array.items`).
- `tests/harness/contracts/test_batch12_mcp.py` examples include the
  prior-session `library_query|library_stats|library_history|media_batch_get`
  capabilities; checkpoint unsupported-version test moves `3.0` → `4.0` since
  `3.0` is now a valid contract version.

## 3. Unbounded defaults and explicit bounded mode

Harness host (`HostConfig` JSON passed to `host` entrypoints). `budget_mode`
defaults to `unbounded`; `environment` defaults to `production` and remains
validated metadata (it no longer gates unbounded):

```json
{
  "data_dir": "<LOCAL_AGENT_DATA>",
  "budget_mode": "unbounded",
  "token_env": "HARNESS_CONTROL_TOKEN"
}
```

or programmatically:

```python
config = HostConfig(
    data_dir=tmp_path,
    control_token="x" * 40,
    budget_mode="unbounded",  # also the default
)
host = build_host(config)  # runtime template: unbounded RunBudget (schema 3.0)
```

OtakuNeko backend (process environment; the browser Agent path).
`OTAKUNEKO_AGENT_BUDGET_MODE` defaults to `unbounded`; set it to `bounded` to
restore the finite `12/20/24` browser template. `OTAKUNEKO_AGENT_ENV` remains
validated (`production`/`development`/`test`):

```powershell
$env:OTAKUNEKO_AGENT_BUDGET_MODE = "bounded"   # opt back into a hard ceiling
$env:OTAKUNEKO_AGENT_BUDGET_MODE = "unbounded" # default: no cumulative cap
```

Production is unbounded by default as well; there is no environment gate that
rejects unbounded. An explicit `budget=` passed to `build_host` still overrides
the config and is the supported way to inject finite test budgets. Note that
server-side adapters that carry their own trusted budget (e.g. the Personal
task-query adapter's finite `8/8/16/16384/2048`) still cap those Runs;
unbounded defaults remove the Harness default, they do not override
business-supplied budgets.

## 4. Finite / unbounded merge semantics

Per dimension, `None` = no cumulative limit = infinity in the intersection:

| Runtime template | Profile budget | Requested budget | Effective |
| --- | --- | --- | --- |
| finite `8/16/16` | unbounded | — | `8/16/16` (schema 2.0) |
| unbounded | finite `4/5/6` | — | `4/5/6` (schema 3.0) |
| unbounded | unbounded | — | unbounded (schema 3.0) |
| finite `8/16/16` | unbounded | unbounded | `8/16/16` (schema 2.0) |
| unbounded | unbounded | finite `3/2/7` | `3/2/7` (schema 3.0) |
| finite `16` | finite `24` | — | `16` |

Token dimensions keep the existing semantics: `None` max = no cumulative
token cap; finite maxima intersect by minimum; reserved/estimated-unknown
invariants are unchanged. The effective schema version is upgraded to `3.0`
only when the merged result actually contains an unbounded count (so finite
Runs keep their v2 snapshot/checkpoint versions).

## 5. Journal resource metering

Reused, not duplicated:

- **Admission ledger** — `RunState.budget_snapshot` (`RunBudget`): used and
  reserved model/tool/step counts, token ledger (`used_input_tokens`,
  `used_output_tokens`, `estimated_unknown_input_tokens`,
  `estimated_unknown_output_tokens`, reservations and estimator versions).
- **Model facts** — durable `MODEL_STARTED` / `MODEL_COMPLETED` /
  `MODEL_FAILED` events, one event per call id.
- **Tool facts** — `TOOL_INTENT` (only for dispatched calls),
  `TOOL_COMPLETED` / `TOOL_FAILED` / `TOOL_UNKNOWN_OUTCOME` /
  `TOOL_RECONCILED`, plus `ToolInvocation`/`ToolResult` records.
- **Step facts** — `StepRecord` (kind, status, `started_at`, `ended_at`).
- **Run facts** — `RunState.created_at`/`terminal_error`/`status`, `RunResult`,
  `RunCheckpoint`, recovery settlement.

Additive fields added by this change:

- `RunBudget` v3: optional count maxima serialized as JSON `null`; everything
  else is the existing ledger and serialization.
- `ModelUsage.reasoning_tokens: int | None` (provider-reported reasoning
  tokens; `None` when unavailable).
- `MODEL_STARTED` payload: optional `provider_id`, `model_id`.
- `MODEL_COMPLETED` payload: optional `provider_id`, `model_id`,
  `usage_source` (`"provider"` when the provider reported usage, `"unknown"`
  otherwise), `usage_complete` (bool: input and output tokens both known).
- `RunResult.usage_summary` keys (legacy keys unchanged):
  `model_calls`, `tool_calls`, `steps`,
  `model_steps`, `tool_steps`, `approval_steps`, `context_steps`,
  `user_input_steps`,
  `input_tokens`, `output_tokens`,
  `estimated_unknown_input_tokens`, `estimated_unknown_output_tokens`,
  `cached_input_tokens`, `cache_write_tokens`, `cache_miss_tokens`,
  `reasoning_tokens`,
  `usage_reported_model_calls`, `usage_unknown_model_calls`,
  `token_usage_complete`, `rejected_tool_calls`, `duration_ms`.
  Token totals come from the settled budget ledger; cache/reasoning totals are
  summed from durable `MODEL_COMPLETED` payloads; step-kind counts come from
  the committed `StepRecord` list; `rejected_tool_calls` counts
  `TOOL_FAILED` events whose status is `REJECTED` (proposals that were never
  dispatched and never consumed a tool-call or step slot).

Persistence and recovery behaviour:

- The terminal commit writes the same `usage_summary` inside `RunResult` as the
  in-memory outcome; readers (`journal.load_run_result`) see identical values.
- `RunResult.usage_summary` remains JSON-safe, clears on the same
  `assert_safe_public_payload`/`freeze_json_object` path, sensitive payload
  keys are unchanged.
- Recovery restores counters from the persisted snapshot, settles the single
  in-flight model/tool reservation through the existing unknown-outcome rules
  (`estimated_unknown_*` / `UNKNOWN_OUTCOME`), and never re-applies facts that
  were already committed. `used_model_calls` on the crashed Run therefore
  includes the settled unknown call exactly once.
- `validate_checkpoint_authority` and `validate_journal_commit` keep their
  existing consistency rules; the only added invariant is budget continuity
  (no raising or removing limits after Run creation).

## 6. Boundaries where metering cannot be exact

- **Provider does not report usage** — the call is counted, but tokens remain
  unknown: the pre-request reservation is moved into `estimated_unknown_*`.
  These are estimates, not confirmed usage; `token_usage_complete` is `False`.
- **Crash after dispatch, before completion** — the call may have consumed
  real tokens; recovery records one used model call plus the estimated unknown
  tokens. No exactly-once claim is made for external provider calls.
- **Cache / reasoning totals** — only summed when every started model call
  completed with a usage object containing the field; otherwise the aggregate
  is `None` rather than a partial sum or zero.
- **Streaming** — usage comes from the final provider chunk (or a completion
  object when reported); a stream that fails before completion settles as
  unknown (the settled reservation), not as zero usage.
- **Tool calls** — a dispatched call whose result is unknown is counted as a
  used tool call with `UNKNOWN_OUTCOME`; it is not re-executed automatically.
  Read-only calls may be settled as `CANCELLED` on cancellations per the
  existing recovery rules. Rejected proposals are counted only in
  `rejected_tool_calls`, never in `tool_calls`.
- **Duration** — `duration_ms` is wall-clock `RunState.created_at` → terminal
  event timestamp; it includes queueing, approval waits and user-input waits,
  so it is not pure execution time.
- **Context-summary model calls** — they are real provider calls and are
  included in `model_calls`/`model_steps`; `model_calls` is therefore not the
  same as "model decision turns".
- **Steps** — the shared Step counter is the authoritative budget fact and
  covers model, tool and approval admissions. `StepRecord` also contains
  `USER_INPUT` records that do not consume the shared Step budget (and
  `CONTEXT` is defined but not currently recorded), so the per-kind breakdown
  can exceed the `steps` counter when user-input steps occur.
- **Cost** — not estimated. Only `cost_usd_micros` reported by the provider is
  passed through; there is no price table in the repo.

## 7. Verification

Environment: `backend/`, `uv run --locked`; pytest with
`-p no:cacheprovider --basetemp=.artifacts/pytest-tmp*` (the pre-existing
`backend/pytest-of-<USER>` ACL makes the default basetemp unusable on this
machine).

| Check | Command (from `backend/`) | Result |
| --- | --- | --- |
| New contract tests | `uv run --locked python -m pytest tests/harness/contracts/test_unbounded_budget.py -q …` | 10 passed |
| New integration tests | `uv run --locked python -m pytest tests/harness/integration/test_unbounded_budget_run.py -q …` | 7 passed (27.39s) |
| Combined re-run (current tree) | `uv run --locked python -m pytest tests/harness/contracts/test_unbounded_budget.py tests/harness/integration/test_unbounded_budget_run.py tests/backend/unit/test_agent_status_budget_projection.py -q …` | 21 passed, exit 0 (23.53s) |
| Contract suite | `uv run --locked python -m pytest tests/harness/contracts -q …` | 464 passed, 2 skipped |
| Full harness suite (before the production-default policy update) | `uv run --locked python -m pytest tests/harness -q …` | 1058 passed, 17 failed, 4 skipped (82.42s) |
| Budget dimension projection (backend unit) | `uv run --locked python -m pytest tests/backend/unit/test_agent_status_budget_projection.py -q …` | 4 passed |
| Ruff | `uv run --locked python -m ruff check src/harness_core src/harness_host src/otakuneko_backend src/harness_adapters/model` | All checks passed |
| Mypy | `uv run --locked python -m mypy src/harness_core src/harness_host src/otakuneko_backend src/harness_adapters/model` | 2 pre-existing errors in unrelated files (`dataset_api.py:136`, `http_api.py:787`); 124 files checked, no error in changed modules |
| Import smoke | `uv run --locked python -c "import harness_host.config, harness_host.composition, otakuneko_backend.config, otakuneko_backend.browser_agent, harness_core.state.commit"` | imports ok |

Policy update re-run (2026-11-23, production defaults to unbounded; `bounded`
is now opt-in):

| Check | Command (from `backend/`) | Result |
| --- | --- | --- |
| New budget/config/browser tests | `uv run --locked python -m pytest tests/harness/integration/test_unbounded_budget_run.py tests/backend/integration/test_browser_agent_bangumi_tools.py tests/harness/contracts/test_unbounded_budget.py tests/backend/unit/test_agent_status_budget_projection.py -q …` | 24 passed (24.57s) |
| Remaining browser-Agent + HTTP API files | `uv run --locked python -m pytest tests/backend/integration/test_browser_agent_media_tools.py tests/backend/integration/test_browser_agent_tools.py tests/backend/integration/test_browser_agent_host_time_tools.py tests/backend/integration/test_browser_agent_byok.py tests/backend/integration/test_http_agent_api.py tests/backend/unit/test_browser_agent_system_prompt.py -q …` | 46 passed (61.46s) |
| Full harness suite (after update) | `uv run --locked python -m pytest tests/harness -q …` | 1064 passed, 16 failed, 4 skipped (84.80s) |
| Ruff (changed files) | `uv run --locked python -m ruff check src/harness_host src/otakuneko_backend tests/harness/integration/test_unbounded_budget_run.py tests/backend/integration/test_browser_agent_bangumi_tools.py tests/harness/contracts/test_unbounded_budget.py` | All checks passed |

The remaining 16 full-suite failures are the same pre-existing categories
described below (5 business-MCP directory drift + 11 local fake-model server
URL issues); the stream-adapter expectation failure seen in the earlier full
run did not reproduce in the latest run.

## 8. Long-horizon and recovery statistics

Deterministic fake-model scenarios from
`tests/harness/integration/test_unbounded_budget_run.py`:

| Scenario | Model calls | Tool calls | Steps | Token facts |
| --- | --- | --- | --- | --- |
| Unbounded long run (schema 3.0, all maxima `None`) | 100 | 150 | 250 | input 10,000; output 1,000; cache read 4,000; cache write 500; cache miss 5,500; reported 100; unknown 0; `token_usage_complete=True` |
| Crash after dispatch + recovery (unbounded) | 101 (100 reported + 1 settled unknown) | 150 | 251 | input 10,000; output 1,000; cache aggregates `None` (100 completed vs 101 started); reported 100; unknown 1; `estimated_unknown_input_tokens > 0`; `token_usage_complete=False`; mode still schema 3.0 with `None` maxima |
| Finite regression (8/16/16, token caps) | 8 | 7 | 15 | `FAILED` / `budget_exhausted`; `rejected_tool_calls >= 1`; legacy three summary keys present |

The long run exceeds the legacy 8/16/16 limits by more than an order of
magnitude without any `budget_exhausted` event; the crash scenario shows that
committed usage survives the process boundary, the in-flight reservation is
settled exactly once as unknown, already-settled calls are not double-counted,
and the budget mode itself is not changed by recovery.

## 9. Unresolved issues / follow-ups

1. The 16 unrelated full-suite failures above need owners in their own
   workstreams (business MCP directory drift, local fake-server URL
   environment).
2. `model_calls` includes context-summarization model calls; dashboards that
   want "decision turns" must use a different derived metric.
3. `CONTEXT` step records are not produced today (`context_steps` is always 0);
   `USER_INPUT` step records do not consume the shared Step budget. If a strict
   partitioned Step total is required, the runner should either meter those
   kinds or document the partition rule at the consumer.
4. Cache/reasoning aggregates are all-or-nothing; partial provider reporting
   yields `None`, which is deliberate but means long runs on mixed providers
   may show unknown cache totals.
5. No cost model: token + model identity are recorded, precise pricing is left
   to a later benchmark/costing module.
6. Unbounded runs still depend on operator cancellation/deadline/ownership
   controls; no new cumulative guard was added (per scope), so very long
   development runs should be monitored through the Host control API
   (`GET /v1/sessions/{id}/runs`) and the `usage_summary`/metrics sinks.
7. External provider calls are not exactly-once: a crash-after-dispatch can
   settle one call as unknown usage (documented above), matching the existing
   recovery contract.
