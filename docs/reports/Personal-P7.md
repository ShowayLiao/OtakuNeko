# Personal-P7 — Goals, Schedules, and Explicit Media/Calendar Sync

> Work package: Personal-P7 (plan `docs/superpowers/plans/2026-11-16-personal-agent-service.md`)
> Branch: `refactor/unified-tool-registration`; HEAD at start: `20dd568`
> Status: code + tests + report complete; independent gate PASS in both canonical (SQLite)
> and PostgreSQL-enabled runs — see Verification. A second review round (task-9) added
> regression tests for the upcoming lower bound and archive idempotency and re-ran both
> gates PASS; see "Review follow-up — round 2".

## Scope

Personal-P7 adds first-class, user-owned Goal and Schedule domain objects on top of the
Personal-P1/P5 substrate, exposed through the backend HTTP API and the personal MCP
catalog, without turning Goal/Schedule state into Memory authority.

- Goals: authoritative per-subject objects with status lifecycle, progress, deadline,
  time zone, optimistic revision (`version`) CAS and idempotent receipts.
- Schedules: authoritative one-off/recurring events with strict repeat-rule subset,
  time-zone-aware deadlines, revision CAS, receipts, and explicit media/Calendar
  synchronization requests.
- Access control: every domain call requires a trusted `TrustedPersonalContext` carrying
  `personal.goal.*`/`personal.schedule.*` scopes and passes the shared
  `ServicePersonalAccessAuthority` re-authorization on each call (delegation revocation
  takes effect immediately).
- Goals and Schedules are registered in the Personal information type registry but are
  never written to Memory tables (`personal_memories`, `personal_operation_receipts`);
  saving them does not create memory records.
- Media/Calendar sync is explicit-user-action-only: `request_media_calendar_sync` records
  a `requested` receipt and never writes `calendar_entries`/`media_plans` implicitly.

## Files

Added:

- `backend/src/otakuneko_personal/goals.py` — goal contracts, validation, `GoalService`.
- `backend/src/otakuneko_personal/schedule.py` — schedule contracts, RRULE subset,
  `ScheduleService`.
- `backend/src/otakuneko_personal_infrastructure/goal_repository.py` —
  `PersonalGoalRepository` (goals, schedules, receipts, sync receipts; SQLite + PostgreSQL).
- `backend/src/otakuneko_backend/mcp/personal_goals.py` — personal MCP tools for goals and
  schedules.
- `backend/tests/backend/contracts/test_personal_goal_schedule.py`.
- `backend/tests/backend/security/test_personal_goal_schedule_acl.py`.
- `docs/reports/Personal-P7.md`.

Modified (P7 parts only):

- `backend/src/otakuneko_backend/http_api.py` — `/api/v2/personal/goals*` and
  `/api/v2/personal/schedules*` routes, service factories, JSON projections.
- `backend/src/otakuneko_backend/composition.py` — `BackendServices.personal_goals`
  wired to `PersonalGoalRepository`.
- `backend/src/otakuneko_backend/mcp/{catalog,identity,server,tools}.py` — personal MCP
  catalog entries and token-scoped `personal.goal.write` / `personal.schedule.write`
  grants.
- `backend/src/otakuneko_backend/personal_context.py` — `ServicePersonalAccessAuthority`
  (committed earlier in the branch; reviewed here).
- `backend/src/otakuneko_personal/{__init__,contracts,errors,ports}.py` — type registry
  entries `GOAL_TYPE` / `SCHEDULE_TYPE`, context/contract exports, error types.
- `backend/migrations/sqlite/0012_personal_goals_schedules.sql` and
  `backend/migrations/postgresql/0011_personal_goals_schedules.sql` — five tables:
  `personal_goals`, `personal_goal_receipts`, `personal_schedules`,
  `personal_schedule_receipts`, `personal_schedule_sync_receipts`.
- `backend/scripts/check_backend.py` — Personal-P7 gate registration (required files,
  required tests, PostgreSQL required tests).

## Semantics

### Revision CAS and receipts

`GoalService.create/update/archive` and `ScheduleService.create/update/cancel` all require
an idempotency `operation_key` and compute a canonical `request_hash` over the operation
payload. The repository reserves a receipt row (`pending`) before mutating the aggregate,
then commits it with `effect_id = "<id>:<version>"` in the same transaction. Replays with
the same key and hash return the stored (committed) outcome; the same key with a different
hash raises `IdempotencyConflict`; an update whose `expected_version` no longer matches
raises `VersionConflict(current_version=...)` and rolls the receipt reservation back.

### Time zone, deadline, and repeat rules

- Instants must be ISO-8601 with an explicit UTC offset; storage normalizes to UTC (`Z`),
  and `local_deadline()`/`local_start()` render in the object's IANA time zone.
- `deadline_at` may not precede `starts_at` (schedule) — enforced on create and on every
  update against the effective post-update values.
- Repeat rules accept only `FREQ=DAILY|WEEKLY|MONTHLY`, `INTERVAL=1..52`,
  `BYDAY` (WEEKLY only), and exactly one of `COUNT` (1..1000) or `UNTIL`; clauses are
  canonicalized in a fixed order. One-off schedules must not define a repeat rule.
- Schedule `duration_minutes` is bounded to 1..1440.

### Scope and ACL

- Domain services require `require_scope(...)` plus the injected `AccessAuthority`;
  `ServicePersonalAccessAuthority.ensure_current` re-checks actor/tenant/subject/delegation
  binding and calls the shared `check_context_access` (session validity, user status,
  delegation non-revoked, scope grant) inside the repository transaction.
- Cross-user reads/writes are not found; revoked delegations lose both read and write
  access immediately.
- MCP write scopes are additionally gated by the token scopes in `mcp/identity.py`; the
  Core/Service identity remains the only source of authority (model output cannot grant it).

### No memory authority, no implicit cross-write

- Creating/updating goals and schedules writes only the five P7 tables; `personal_memories`
  and `personal_operation_receipts` stay empty, and `MemoryReader` never sees them.
- Media/Calendar sync requires `explicit_user_action=True` at the service boundary (the
  HTTP route always passes it after user action; the MCP tool exposes it as an explicit
  input), records only a `requested` sync receipt, and leaves `calendar_entries` /
  `media_plans` untouched.

## HTTP / MCP surface

HTTP (all require an authenticated request context with Personal scopes):

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/api/v2/personal/goals` | list (limit/status) |
| POST | `/api/v2/personal/goals` | create (201) |
| GET | `/api/v2/personal/goals/{goal_id}` | read |
| PATCH | `/api/v2/personal/goals/{goal_id}` | update with `expected_version` |
| POST | `/api/v2/personal/goals/{goal_id}/archive` | archive |
| GET | `/api/v2/personal/schedules` | list (limit/status) |
| GET | `/api/v2/personal/schedules/upcoming` | upcoming (`horizon_days`) |
| POST | `/api/v2/personal/schedules` | create (201) |
| GET | `/api/v2/personal/schedules/{schedule_id}` | read |
| PATCH | `/api/v2/personal/schedules/{schedule_id}` | update with `expected_version` |
| POST | `/api/v2/personal/schedules/{schedule_id}/cancel` | cancel |
| POST | `/api/v2/personal/schedules/{schedule_id}/sync` | explicit media/calendar sync (202) |

MCP personal tools: `personal_goal_list`, `personal_goal_get`, `personal_goal_overdue`,
`personal_goal_create`, `personal_goal_update` (archive via update status),
`personal_schedule_list`, `personal_schedule_get`, `personal_schedule_upcoming`,
`personal_schedule_create`, `personal_schedule_update`, `personal_schedule_cancel`.

## Verification

Environment: `backend/`, `uv` managed venv (`.venv`), `UV_CACHE_DIR` under
`backend/.artifacts/uv-cache`; tool proxies cleared for the session. PostgreSQL 15.15
provided at `postgresql://otaku:password@127.0.0.1:5432/otakuneko`.

| # | Command | Result |
| --- | --- | --- |
| 1 | `uv run --locked python -m pytest tests/backend/contracts/test_personal_goal_schedule.py tests/backend/security/test_personal_goal_schedule_acl.py -q --disable-warnings --basetemp .artifacts/pytest-personal-p7-manual/tmp` | PASS — 6 passed, 1 skipped, exit 0 (PostgreSQL contract skipped, DSN unset) |
| 2 | `uv run --locked --extra postgresql python -m pytest tests/backend/contracts/test_personal_goal_schedule.py tests/backend/security/test_personal_goal_schedule_acl.py -q --disable-warnings --basetemp .artifacts/pytest-personal-p7-pg/tmp` with `OTAKUNEKO_TEST_POSTGRES_DSN=postgresql://otaku:password@127.0.0.1:5432/otakuneko` | PASS — 7 passed, exit 0 (includes `test_goal_schedule_postgresql_contract`) |
| 3 | `uv run --locked python -m ruff check src/otakuneko_personal/goals.py src/otakuneko_personal/schedule.py src/otakuneko_personal_infrastructure/goal_repository.py src/otakuneko_backend/mcp/personal_goals.py tests/backend/contracts/test_personal_goal_schedule.py tests/backend/security/test_personal_goal_schedule_acl.py` | PASS — All checks passed |
| 4 | `uv run --locked python -m ruff format --check` on the same six files | PASS — 6 files already formatted |
| 5 | `uv run --locked python -m mypy --strict --follow-imports=silent` on the four P7 source modules | PASS — Success: no issues found in 4 source files |
| 6 | `uv run --locked python scripts/check_backend.py --work-package Personal-P7` (no DSN; proxies cleared, `UV_CACHE_DIR` under `.artifacts/uv-cache`) | PASS — exit 0; `Personal-P7 independent gate: PASS`; `[personal-p7-contract-tests] PASS` (107 passed, 5 skipped), `[personal-p7-required] PASS`, `[personal-p7-postgres] NOT RUN` (DSN unset) |
| 7 | `uv run --locked --extra postgresql python scripts/check_backend.py --work-package Personal-P7` with `OTAKUNEKO_TEST_POSTGRES_DSN=postgresql://otaku:password@127.0.0.1:5432/otakuneko` | PASS — exit 0; `Personal-P7 independent gate: PASS`; chained P2–P5 gates PASS with `[personal-p2..p5-postgres] PASS`; `[personal-p7-contract-tests] PASS` (112 passed, 0 skipped), `[personal-p7-required] PASS`, `[personal-p7-postgres] PASS: real PostgreSQL contracts executed` |
| 8 | `uv run --locked python -m pytest tests/backend/contracts/test_personal_goal_schedule.py -q -p no:cacheprovider --basetemp .artifacts/pytest-tmp-p7fix` (round 2, DSN unset) | PASS — 5 passed, 1 skipped, exit 0 (PostgreSQL contract skipped) |
| 9 | `uv run --locked python scripts/check_backend.py --work-package Personal-P7` (round 2, no DSN) | PASS — exit 0; `Personal-P7 independent gate: PASS`; chained P2→P3→P4→P5→P7 all PASS (P2 31 passed/1 skipped, P3 32/2, P4 85/3, P5 101/4, P7 109 passed/5 skipped); `[personal-p7-required] PASS`, `[personal-p7-postgres] NOT RUN` (DSN unset) |
| 10 | `uv run --locked --extra postgresql python scripts/check_backend.py --work-package Personal-P7` with `OTAKUNEKO_TEST_POSTGRES_DSN=postgresql://otaku:password@127.0.0.1:5432/otakuneko` (round 2) | PASS — exit 0; chained P2 32 passed, P3 34, P4 88, P5 105 all with `[personal-p2..p5-postgres] PASS`; `[personal-p7-contract-tests] PASS` (114 passed, 0 skipped), `[personal-p7-required] PASS`, `[personal-p7-postgres] PASS: real PostgreSQL contracts executed` |

Gate details: the independent gate was executed on the current shared worktree after the
Lead fixed the unrelated `business_evidence.py` mypy error and the MCP tools formatting.
Both invocations passed end to end. The chained prior gates P2→P3→P4→P5 and the P7 gate all
passed in the same run (canonical no-DSN run: P2 31 passed/1 skipped; P3 32 passed/2 skipped;
P4 85 passed/3 skipped; P5 101 passed/4 skipped; P7 107 passed/5 skipped — every skip is a
PostgreSQL contract with the DSN unset). The DSN run executed every chained PostgreSQL
contract: P2 32 passed, P3 34 passed, P4 88 passed, P5 105 passed, P7 112 passed (0 skipped).
P7 lint/format/mypy/wheel-content steps passed in both runs, and
`[personal-p7-required] PASS: mandatory P7 cases ran` in both. No Personal-P6 gate was
registered in the checked-in `scripts/check_backend.py` prior-gate chain at run time, so the
chain observed was P2→P3→P4→P5→P7.

Round 2 (task-9) re-ran both modes on the extended test file: the canonical run executed
109 P7 cases (107 previously + 2 new round-2 regression tests) with 5 PostgreSQL skips, and
the PostgreSQL-enabled run executed 114 P7 cases with 0 skips and
`[personal-p7-postgres] PASS: real PostgreSQL contracts executed`; chained prior gates stayed
PASS in both modes (canonical: 31/32/85/101 passed; PostgreSQL: 32/34/88/105 passed). All
P7 lint/format/mypy/wheel steps passed again.

## Review follow-up

- Fixed a real defect in `ScheduleService._normalize_changes`: when `starts_at` moved later
  while `deadline_at` stayed unchanged, the old deadline was not revalidated against the
  new start, allowing `deadline_at < starts_at` after an update. The effective
  `(deadline_at, starts_at)` pair is now always validated. The regression test
  (`test_schedule_timezone_deadline_and_repeat_rules`) covers it.
- Confirmed existing behavior: failed CAS/idempotency attempts roll back the pending receipt
  reservation (single transaction), so retries remain safe.

### Review follow-up — round 2 (task-9)

The two defects previously recorded under "Known limitations" were resolved in the work
package follow-up edits and are now locked in by explicit regression tests:

- `PersonalGoalRepository.list_upcoming_schedules` applies a lower bound as well as the
  horizon upper bound: `... AND status = 'scheduled' AND starts_at >= ? AND starts_at <= ?`
  with `starts_after = utc_now()` (or an explicitly supplied `now`) and
  `starts_before = now + horizon_days`. `ScheduleService.upcoming` already passes both
  bounds, so events that already started never appear in "upcoming", while timezone
  normalization and the existing upper-bound semantics are unchanged. Covered by
  `test_upcoming_excludes_past_starts_with_the_default_now` (new: runs with the service's
  default `now`) and by the pre-existing explicit-`now` assertion in
  `test_schedule_timezone_deadline_and_repeat_rules`; the PostgreSQL contract test asserts
  the same exclusion on real PostgreSQL.
- `GoalService.archive` is a no-op when the goal is already archived: it recomputes the
  canonical receipt hash, replays the same receipt for the same operation key, and returns
  the current goal without bumping `version`, `updated_at`, or `audit_ref`. A stale
  `expected_version` still raises `VersionConflict(current_version=...)`. Covered by
  `test_archiving_an_archived_goal_keeps_the_revision` (new; asserts version, updated-at,
  audit-ref, receipt effect `"<goal_id>:<version>"` and same-key replay) in addition to the
  pre-existing re-archive assertions in `test_goal_revision_cas_and_receipt` and the
  PostgreSQL contract test.

No source change was needed for these two behaviors at task-9 time: both fixes were already
present on the shared worktree from the earlier Personal-P7 follow-up (file mtimes 22:56);
task-9 verified them against the code, added the regression tests above, updated this
report, and re-ran the gate in both canonical and PostgreSQL modes.

## Known limitations

- Resolved (round 2): `list_upcoming_schedules` now excludes events that already started and
  `GoalService.archive` is idempotent for an already-archived goal; both behaviors are
  covered by the regression tests listed in "Review follow-up — round 2".
- Media/Calendar sync is a request/receipt only; the actual external adapter integration is
  out of scope for Personal-P7 (no implicit writes by design).
