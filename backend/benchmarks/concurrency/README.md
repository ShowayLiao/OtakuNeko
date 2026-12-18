# Multi-Run Concurrency Benchmark

Deterministic, offline benchmark for Harness multi-Run / multi-Session execution.
It drives the production `SessionService`, `AgentRuntime`, `SQLiteRunJournal`,
`SQLiteTranscript` and the production SSE stream (`agent_http_api._event_stream`)
with scripted fake models and fake tools. No real model API, network or user data
is used; every cell runs against a temporary SQLite database built from a fixture.

## Layout

| Path | Purpose |
|---|---|
| `config.py` | workload version, seed, scenario definitions (B01–B18), production limits recorded for provenance |
| `fakes.py` | scripted models/tools, barrier model, keyed model, request/context builders |
| `instrument.py` | SQLite connection proxies, transaction/statement counters, event-loop lag sampler, RSS sampler |
| `system.py` | per-cell system assembly and instrumentation wiring |
| `scenarios.py` | scenario implementations (run cells, SSE cells, history fixtures, correctness checks) |
| `aggregate.py` | aggregation of raw samples into stage metrics |
| `report.py` | Markdown stage report renderer |
| `runner.py` | CLI entry point, stage comparison, artifact immutability guard |

## Usage

```powershell
cd backend
.venv\Scripts\python.exe -m benchmarks.concurrency.runner --scenario B01 B02 --concurrency 1 4 16
.venv\Scripts\python.exe -m benchmarks.concurrency.runner --scenario B07 B08 --artifacts-root ..\.artifacts\benchmark\multi-run --version-tag B6
.venv\Scripts\python.exe -m benchmarks.concurrency.runner --compare B0 B6
```

Important flags:

- `--scenario` scenario ids (repeatable), `--concurrency` ladder (repeatable).
- `--warmup` / `--repeat` measured iterations (default 2 / 5).
- `--seed` default `20261028`; keep it identical across stages.
- `--version-tag` artifact directory name. **Artifact directories are immutable**:
  the runner refuses to overwrite an existing stage (exit code 3). Record a new
  tag instead (`B2b`, `B3b`, ...) and explain the difference in the stage report.
- `--reduced {b4,b5}` time-boxed cell subsets used for phases where the full
  matrix was not needed (skipped cells are recorded as NOT RUN).
- `--quick` dev-only reduced repeats; never use for a frozen baseline.

## Artifacts

Each stage writes into `.artifacts/benchmark/multi-run/<tag>/`:

- `manifest.json` — stage/profile/seed/cell list, dirty-tree fingerprint, skipped cells
- `raw-results.json` — every raw sample, including warmups
- `correctness.json` — per-cell correctness counters
- `environment.json` — versions, SQLite pragmas, host information
- `report.md` — per-cell tables plus instrumentation notes

Baselines are frozen and never rewritten. B0 is the pre-change baseline captured
before any production change; later stages (B1…B6) are compared against it.

## Interpretation rules

- In-flight concurrency is proven with barriers/events, never inferred from wall time.
- `COMMIT` counts are transaction counts, **not** fsync counts.
- Under the store executor, per-method statement/row counters are approximate
  (work executed on the store thread is attributed to the calling coroutine);
  per-transaction durations/counts, loop lag, SSE delivery and correctness stay exact.
- Statuses are honest: PASS / PARTIAL / NOT RUN / UNSUPPORTED. Cells that cannot be
  measured (missing fixture, unavailable transport, no frontend in the Python harness)
  are reported as NOT RUN/UNSUPPORTED with a reason; they are never marked PASS.
- Expected-answer-fragment mismatches in the fake-model correctness check are a
  benchmark artifact (the fake model answers a fixed string); they are reported as
  `cross_run_message_pollution` but are not message leakage. Real leakage counters
  are separate and must stay zero.

## Coverage notes

- B13 (interactive + background Task), B15 (MCP transport), B16 (parent/child Run)
  are NOT RUN: the harness has no task-run/MCP-transport/child-delegation fixtures yet.
- B17 (frontend multi-Session) is UNSUPPORTED in the Python harness; frontend
  concurrency is covered by `frontend/src/stores/useRunExecutionStore.test.ts`,
  the ChatPage tests and `useRunExecutionStore.bench.test.ts`.
- Peak RSS is not captured in this environment and is reported as N/A.
