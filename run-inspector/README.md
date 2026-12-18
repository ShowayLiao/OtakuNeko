# Harness Run Inspector (`run-inspector/`)

Standalone, read-only front-end for inspecting one Harness run or session from durable facts:
React 19 + TypeScript + Vite 8 + Zustand, independent pnpm manifest/lockfile, base `/run-inspector/`.

Implemented work packages: **RI4** (app shell + trace store + SSE), **RI5** (read-only graph),
**RI6** (sequence axis), **RI7** (UTC evidence waterfall), **RI9** (replay prefix, health drawer,
authorized export download, deep links). The HTTP/SSE adapter (`createHttpInspectorApi`) implements
the same `InspectorApi` interface as the deterministic fixture; production builds default to the
real read-only API (`VITE_INSPECTOR_API=http`), while dev/test default to the deterministic fixture
unless `VITE_INSPECTOR_API` is set explicitly.

## Commands

Run from the repository root (recorded exit codes are in the final report):

```powershell
pnpm --dir run-inspector install --frozen-lockfile
pnpm --dir run-inspector typecheck
pnpm --dir run-inspector test
pnpm --dir run-inspector build
```

Local development: `pnpm --dir run-inspector dev`, then open
`http://127.0.0.1:5173/run-inspector/?session_id=sess_demo&run_id=run_demo_live`.

The URL only **locates** a run (`session_id`, `run_id`, `view`, `selection`). It never carries
credentials, tokens, prompts, or payload bodies, and it grants no authority: the server decides what
is observable, and an out-of-scope run looks exactly like a non-existent one (404).

## Architecture map

```
src/
  api/contract.ts        trace-v1 DTOs only (RunSummary, TraceOperation, TraceRelation, TraceEvent,
                         PayloadDescriptor, TraceHealth, ReplayCursor, enums, EvidenceRef)
  api/inspector.ts       InspectorApi interface (replaceable fetch layer), HTTP/SSE client, error types,
                         normalizers (wire decimal strings -> numbers, unknown fields tolerated)
  api/fixtures.ts        4 deterministic fixture runs implementing InspectorApi (snapshot, pages,
                         catch-up events, SSE frames, payload slots); no network, no wall-clock ordering
  api/defaultApi.ts      fixture in dev/test; production builds select the HTTP/SSE client by default
  stores/traceReducer.ts pure reducers: snapshot/page/events/watermark application, idempotent upserts,
                         gap buffering + scan, conflict detection, stale freeze, replay prefix projection
  stores/inspectorStore.ts zustand vanilla store: run list, open/reload/close, snapshot pagination,
                         SSE subscription + reconnect + snapshot_required recovery, gap fill,
                         observation phase, stale watchdog, replay controls, health refresh,
                         selection/view/URL persistence
  graph/                 deterministic projection (run-qualified IDs, dedupe, dangling relations,
                         text rows) + ELK layered layout (fixed seed, canonical order, timeout,
                         global run separation) 
  sequence/              durable-sequence model: lanes, step bands, phases, resumed/continued markers
  trace/                 UTC evidence waterfall model: domain, open/frozen intervals, milestones, text rows
  components/            App shell panes + EventsView / GraphView(+text) / SequenceView / TraceWaterfall /
                         EvidencePanel / RunList / EventList / Toolbar / ReplayBar / HealthPanel
  lib/download.ts        transient Blob object-URL download for the authorized export (no stored URL)
  lib/healthJump.ts      pure health-issue -> selection mapping (operation/relation/event/run) + scroll
  urlState.ts            allowlisted URL parsing/writing; drops unknown/credential-like parameters
  test/factories.ts      shared deterministic factories for tests
```

## Store / observation semantics (RI4)

- Trace identity is `(session_id, run_id)`. Incremental events are idempotent by
  `(run_id, sequence, event_id)`: duplicates are ignored, a same-sequence different-`event_id`
  duplicate is flagged as `conflict` instead of silently overwriting.
- `through_sequence` only advances contiguously; past-the-gap events stay `buffered` until the gap is
  confirmed by a watermark/catch-up page. `confirmed_through` comes from the server watermark and
  never un-confirms.
- Phases: `loading` → `catching_up` (snapshot applied) → `live` (watermark) / `replay` (terminal run) /
  `stale` (quiet > 60 s or stream error/disconnect) / `unobservable` (404/409 without recovery).
- SSE resume cursor = last `trace.event` id (or snapshot `resume_cursor`); `trace.watermark` confirms
  the cursor and **never advances it**. `409` / `snapshot_required` triggers a snapshot refetch and a
  fresh subscription. Reconnects are exponential (500 ms → 5 s) and are cancelled on close/unmount.
- Disconnect does not extend open intervals with client time: stale/frozen traces report open evidence
  time bars frozen at `frozen_at` (stale moment) / the watermark.

## RI5 graph

- `projectGraph(traces, scope)` is deterministic: traces sorted by run id, operations/relations sorted
  by stable id, duplicate IDs upserted idempotently, dangling relations counted and skipped (never
  renumbered). Global scope uses run-qualified node/edge IDs so runs cannot alias or overlap.
- ELK layered layout with a fixed seed and canonical node/edge order; the same facts produce the same
  positions. Layout is read-only: no node dragging, no connecting, no reconnect, delete keys disabled;
  interactions only change the selection state.
- `timeoutMs` (2500 ms in the view) races the layout engine. On timeout/failure the view keeps a
  readable warning + table/description fallback; 240-node fixture is covered by a test.
- A complete text alternative (`GraphTextView`) lists every operation and relation with evidence IDs.

## RI6 sequence / RI7 trace

- Sequence: cells ordered by durable sequence (then stable ID), lanes for
  run/step/model/tool/approval/wait/compaction/hook/child, `step_id` bands, three `message_phase`
  stages for model calls, `resumed`/`continued` badges + event markers. Keyboard: listbox with
  arrow/Home/End roving focus (`aria-activedescendant`), per-cell and bulk "copy evidence IDs".
- Trace waterfall: UTC labels from `occurred_at`/timing evidence only (`start`/`end`/`duration_ms`/
  `basis`/evidence links). Open intervals are clamped to the observation reference (watermark, or the
  stale freeze timestamp when disconnected); missing endpoints render as zero-width milestones; a
  table mode gives the same data as text. Fixture `run_demo_live` demonstrates live updates.

## RI9 replay / health / export / deep links

- **Replay (frozen prefix):** the replay bar freezes the views at the user-chosen sequence
  (`sequence <= playbackThrough`); ingestion continues underneath, so leaving replay revalidates the
  watermark/health first and never resumes following on an unverified cursor. Live connection state and
  the last confirmed watermark stay visible separately while frozen. `earliest_sequence > 1` and
  `health.checked_range.from_sequence > 1` render retained-range hints.
- **Health drawer:** lists `phase`/`coverage`/`checked_range` and every issue (`code`, `severity`,
  evidence). Clicking an issue selects the matching operation/relation/event in the rendered views and
  scrolls it into view; in HTTP mode the drawer refreshes through `GET .../inspector/health`.
- **Export:** the button calls `GET .../inspector/export` (fixtures synthesize the same projection) and
  downloads the JSON through a transient `URL.createObjectURL` blob; the filename contains the run id
  and timestamp, and no download URL is persisted.
- **Deep links:** `?session_id=&run_id=&view=&selection=` locate a run; the same warning state is shown
  for out-of-scope and nonexistent runs, and "Copy deep link" re-emits only allowlisted locator params.

## Fixtures

| run id | scenario |
| --- | --- |
| `run_demo_live` | snapshot @ seq 9, then 12 streamed events ending with terminal watermark; approval/tool/reconciliation/compaction/model/child/resume/complete; payload slots incl. restricted |
| `run_graph_240` | exactly 240 operations/events for the graph stress test; snapshot pages 200 + 40 |
| `run_terminal` | terminal run with health issues (`incomplete_operation`, `clock_skew`) |
| `run_hidden` | unlisted; fetches return 404 indistinguishable from out-of-scope |

## Test inventory (vitest + @testing-library/react + jsdom, package-local, no network)

24 files / 257 tests（2026-12-07 复核实跑：`node --require ./scripts/sandbox-compat.cjs
./node_modules/vitest/vitest.mjs run` → 24 files / 257 tests passed）：traceReducer incl. replay
prefix (30), detailV2 (25), traceModel/waterfall (17), payloadViewer (15), inspector API+SSE parser
(15), HTTP adapter envelopes/errors/stream (14), inspectorStore reconnect/idempotency/stale/
snapshot_required/replay resume (14), sequenceV2 (11), sequence layout (11), urlState security
allowlist (11), eventsV2 (10), sequence model (9), graph projection+layout+240 nodes (8), graph
layout V2 (8), graph V2 (7), component text views + App shell (7), workbenchV2 (6), health-jump V2
(6), graph container V2 (5), health-jump helpers (5), RI9 deep-link/export/health/jump App tests (4),
download (3), toolchain probe (1).

## Real API integration notes (for the Lead)

1. Production builds select `VITE_INSPECTOR_API=http` by default (dev/test stay fixture unless set);
   alternatively pass an `InspectorApi` implementation to `<App />`.
   The HTTP client uses same-origin `credentials: "include"`, `cache: "no-store"`, and the read-only
   paths `GET /api/v2/agent/inspector/runs`,
   `GET /api/v2/agent/sessions/{session_id}/runs/{run_id}/inspector/{snapshot,events,health,export,payloads/{slot_id}}`
   and SSE `GET .../inspector/stream?after=<cursor>` (fetch + ReadableStream, explicit
   `Last-Event-ID`). Error mapping: 401 `unauthenticated`, 404 `not_found` (hidden and nonexistent are
   indistinguishable), 400 `invalid_cursor`, 409 `snapshot_required`, other 4xx/5xx generic.
2. Envelope assumptions implemented against the RI3/RI8 backend code (re-check if the wire changes):
   - runs list: `{ schema_version, items: RunSummary[], next_cursor }` (`runs` also tolerated);
   - snapshot: `run`, `through_sequence`, `resume_cursor` (object **or** opaque string),
     `earliest_sequence`, `events`, `operations`, `relations`, `health`, `next_page_token`;
   - events/catch-up page: `events`, `operation_upserts`, `relation_upserts`, `through_sequence`,
     `next_cursor`, `next_page_token`;
   - payload: `{ schema_version, descriptor, body: { encoding: "utf-8", content } | null }`;
   - SSE frames: event names `trace.event` / `trace.watermark` / `snapshot_required` / `stream.end` /
     `error`; `trace.event` data is `{ schema_version, event, operation_upserts, relation_upserts,
     through_sequence }`, `id:` is the resume cursor; `trace.watermark` data is
     `{ schema_version, run, through_sequence, checked_at }` (no `terminal` flag on the wire, so terminal
     promotion uses the run's execution state); `snapshot_required` data carries
     `{ code: "snapshot_required" }`;
   - export: `{ schema_version, generated_at, run, through_sequence, earliest_sequence,
     truncated_events, health, events, operations, relations }`;
   - health: `{ schema_version, health }` with `checked_range`/issue `range` using
     `{earliest_sequence, through_sequence}` on the wire (normalized to `from_sequence`).
3. Numeric sequence fields may arrive as JSON decimal strings; `normalize*` converts them at the
   boundary so the store only sees numbers.
4. Known limitation: the backend code has no HTTP `/watermark` route, so replay exit revalidation uses
   `GET .../inspector/health` (its `through_sequence`/`checked_at` are the confirmed watermark). The
   fixture keeps explicit terminal watermarks; the real mode derives "terminal" from the run state.

## Environment notes / known limits

- This checkout's sandbox forbids child-process stdio pipes; Vite 8 probes Windows via
  `exec("net use")`, so the npm scripts wrap Vite/Vitest with `node --require
  ./scripts/sandbox-compat.cjs`. Outside a pipe-confined sandbox the shim is a no-op. `pnpm-workspace.yaml`
  pins `nodeLinker: hoisted` (pnpm's ESM resolver cannot traverse pnpm junctions under the sandbox) and
  `allowBuilds: esbuild: false` (Vite 8 uses Rolldown/Oxc, no esbuild binary needed).
- The graph is exercised through projection/layout/model tests and the text fallback; visual browser
  QA (fitView, zoom, drag look) was not possible in this headless environment.
- Real HTTP mode is covered by fetch-mocked adapter tests (401/404/409/invalid_cursor, envelopes,
  SSE frame order, watermark adoption); it was not exercised against a running secure origin here.
  `health`/`export` follow the routes present in `backend/src/otakuneko_backend/agent_inspector_api.py`;
  the payload capture routes are wired but remain optional UI surface.
- GraphView is lazy-loaded: the initial bundle is ~267 kB (≈81 kB gzip) and the @xyflow/react + elkjs
  graph chunk (~1.67 MB, ≈518 kB gzip) loads only when the Graph view is opened.
- No backend/frontend/docs changes were made; this directory is self-contained and uncommitted.
