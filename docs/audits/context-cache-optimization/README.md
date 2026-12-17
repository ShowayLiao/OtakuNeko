# CCO-P0 — Context Cache Optimization Audit (shared briefing)

> Shared working notes for the audit team. This file is not a deliverable; the numbered
> reports 00–11 and `docs/reports/Context-Cache-Optimization-Audit.md` are.

## 1. Mission

The Context Management Contract v1 work (Ctx-P1..P7) claims Static / Semi-static / Dynamic
zones, incremental construction, stable prefix, compaction projection, etc. A 2026-12-10 real
provider comparison against the 2026-12-07 baseline shows **no cache improvement**:

| metric | old baseline | current |
|---|---:|---:|
| model calls | 114 | 121 |
| input tokens | 85,562 | 92,134 |
| cache read tokens | 55,552 | 58,240 |
| cache miss tokens | 30,010 | 33,894 |
| hit rate | 64.93 % | 63.21 % |

We must find the **real** reasons, from source + raw run records, not from the existing report's
attribution. Answers required (final audit question list is in the task spec, §八):
(1) does ContextBuilder really assemble incrementally; (2) do injected dynamic items keep their
position; (3) are Static/Semi-static really frozen; (4) is Memory/Fragment re-fetched every step;
(5) is the compaction projection reused; (6) why LONG-02 input/miss grew; (7) why LONG-01 has a
compaction event nearly every call; (8) does the adapter preserve the intended stable prefix;
(9) can the benchmark separate architecture change from sampling noise; (10) what is confirmed vs
needs provider verification; (11) which changes actually improve cache (vs only contract
expression); (12) what order should CCO-P1..Pn follow.

## 2. Hard constraints (from the user task)

1. Do **not** change behavior of production ContextBuilder / Runtime / Model Adapter / Lifecycle /
   Journal. Read-only source tracing and offline probes only.
2. Do not modify the accepted Context Management Contract, its acceptance wording, benchmark
   datasets, historical baselines. Never re-publish/overwrite a baseline.
3. Do not call paid models. No network writes. Use offline fakes/recorded data only.
4. Do not leak API keys, auth, or real user sensitive data into audit artifacts.
5. Do not implement Mailbox / Agent Team / Workflow / Inspector UI now.
6. Findings must be classified: CONFIRMED / REPRODUCED / SUSPECTED / NOT IMPLEMENTED / EXPECTED /
   BENCHMARK LIMITATION / PROVIDER UNKNOWN / NOT REPRODUCED; severity Critical/High/Medium/Low.
   Never upgrade an unproven suspicion to CONFIRMED.
7. Every claim needs evidence: file path + line, real call chain, raw data source, reproducible
   command, test/probe output. State evidence gaps explicitly; do not guess.
8. Do not claim a client-side reconstructed request equals the real provider request unless
   verified. Client JSON order ≠ provider internal cache prefix order (mark unobservable).
9. Record git HEAD once (done: `bde33336`, branch `refactor/unified-tool-registration`, dirty
   working tree from the user's in-progress work). **Do not** commit, checkout, clean, reset, or
   format anything. Only create new files under your own write scope.

## 3. Environment

- Python: only `backend/.venv` (`backend/.venv/Scripts/python.exe`).
  `uv` works if the cache is redirected:
  `$env:UV_CACHE_DIR = ".uv-cache"; cd backend; uv run --locked python ...`
- `.artifacts/` and `.runtime/` are git-ignored. Put probe scripts + probe output under
  `backend/.artifacts/cco-p0/<your-area>/` (create it). Temporary pytest caches already work there.
- No paid calls: `HARNESS_*`/provider keys are not to be used. Offline benchmark mode and the fake
  model adapters are fine.
- Keep probe runs short (< ~2 min each). If a probe needs the full `evaluate.py context run`, use
  offline / replay mode only, or build directly against `harness_core.context.builder.ContextBuilder`.

## 4. Evidence map (verified locations)

- Contract: `docs/contracts/context-management-v1.md`; ADR: `docs/adr/ADR-0038-context-management-contract-v1.md`.
- Contract acceptance + phase reports: `docs/reports/Context-Management-Contract-{Ctx-P1..P6,Final-Acceptance,v2-Benchmark}.md`.
- Prior audits: `docs/audits/context-management-contract-2026-12-09/` (11 files; useful raw evidence,
  but do not copy its conclusions blindly).
- Existing cache compare report (to be re-verified): `docs/reports/Cache-Live-Compare-OldBaseline-vs-Current-20261210.md`.
- Old baseline dir: `benchmarks/cache-v2/baselines/33bf0937b5c830d1568bab8d4ec3b8c72234f55a2cc56090e3c6a090a13e6eb9/`
  (source run `benchmarks/cache-v2/runs/20261207T073922Z-89c6e701/`).
- Current baseline dir: `benchmarks/cache-v2/baselines/5e22f499f8f5cec6543e4db28662f83beeb441e7f4bc789a8c94cd66602b0ada/`
  (source run `benchmarks/cache-v2/runs/20261210T133745Z-30638f70/`).
- Per-case raw records: `.../<run>/cache-v2/<CASE>/{calls.jsonl,context-diff.json,replay.jsonl,record/{case-summary.json,events.jsonl}}`.
- Run aggregate: `.../<run>/{gate.json,report.json,report.md}`; baseline aggregate:
  `.../baselines/<id>/{manifest.json,context-report.json,context-report.md,SHA256SUMS}`.
- **Known forensic discrepancy to resolve:** baseline `ba20b33.../manifest.json` `comparison.harness`
  says `model_id:"scripted-v2", provider_id:"benchmark.scripted"` (execution_mode "live"), while the
  old run's `calls.jsonl` records say `model_id:"deepseek-chat", provider_id:"deepseek",
  usage_source:"provider"`. Current run `gate.json` therefore reports baseline compatibility
  **FAIL** (`verdict:"incompatible"`). The existing report claims "same model, same provider".
  Determine exactly which run/artifact produced the baseline, whether its manifest harness block is
  wrong/stale/copied from an offline publish, and what that means for the comparison's validity.

## 5. Key source files

- `backend/src/harness_core/context/builder.py` (1,517 lines) — ContextBuilder, zones, slots,
  ordering, snapshot build, `build_metadata`, compaction orchestration.
- `context/{compaction.py, window.py, selection.py, budget.py, tokens.py, index.py, trace.py, provenance.py}`.
- `backend/src/harness_core/contracts/{context.py (1,626 lines), context_index.py, context_trace.py}`.
- `backend/src/harness_core/runtime/{engine.py (484 KB), model_calls.py}`; `lifecycle/{kernel,registry}.py`;
  `ports/context_contributor.py`.
- `backend/src/harness_application/sessions/{context_projection.py, history_reader.py, run_admission.py}`.
- `backend/src/harness_adapters/model/chat_completions.py` (1,455 lines).
- `backend/src/harness_host/composition.py`.
- Benchmark: `backend/benchmark/{context_runner.py (90 KB), context_cli.py, context_scenario.py,
  datasets.py, baselines.py, runner.py, budget.py, context_diff.py, contracts.py, provenance.py}`;
  `backend/scripts/evaluate.py`; `benchmarks/cache-v2/{dataset.json,suite.json,gate.json}`.

## 6. Shared finding format

Use in every report:

```markdown
### F-<AREA>-NN — <short title>
- **Class:** CONFIRMED | REPRODUCED | SUSPECTED | NOT IMPLEMENTED | EXPECTED | BENCHMARK LIMITATION | PROVIDER UNKNOWN | NOT REPRODUCED
- **Severity:** Critical | High | Medium | Low
- **Evidence:** `path:line` …, raw artifact path, exact numbers
- **Mechanism:** what happens and why it changes the provider-visible prefix (or why it does not)
- **Cache impact:** measured / estimated / none-known (label estimation)
- **Not proven / gaps:** …
```

Machine-readable: write `docs/audits/context-cache-optimization/artifacts/<your-area>.json`
(or `.jsonl`) with the same fields. Keep it small; never include raw prompt bodies, keys, or user data.

## 7. Deliverable ownership (do not write outside your scope)

| Owner | Files |
|---|---|
| pipeline-auditor | `01-production-context-pipeline.md`, `02-context-stability-matrix.md`, `artifacts/context-stability-matrix.json` |
| append-auditor | `03-dynamic-append-audit.md`, `04-memory-provider-audit.md`, probes |
| compaction-auditor | `05-compaction-projection-audit.md`, `artifacts/compaction-analysis.json`, probes |
| forensics-analyst | `06-live-baseline-forensics.md`, `08-benchmark-methodology-audit.md`, `artifacts/per-call-diff.jsonl`, `artifacts/benchmark-comparison.json` |
| adapter-auditor | `07-adapter-prefix-audit.md`, `09-extension-compatibility.md`, `artifacts/prefix-analysis.json` |
| Lead | `00-executive-summary.md`, `10-findings-and-priorities.md`, `11-proposed-implementation-plan.md`, `artifacts/findings.json`, `docs/reports/Context-Cache-Optimization-Audit.md` |

Probe scripts stay out of git (`backend/.artifacts/...`); if a probe is worth keeping, say so in your
report and the Lead will decide.

## 8. Final status (2026-12-11, Lead)

All deliverables landed; team closed. Production code, contracts, datasets, baselines, and the dirty
working tree were not modified by this audit (only new files under `docs/audits/...`, `docs/reports/...`
plus git-ignored `backend/.artifacts/cco-p0/` probes).

| Deliverable | Status | Owner |
|---|---|---|
| 00-executive-summary.md | done | Lead |
| 01-production-context-pipeline.md | done | pipeline-auditor |
| 02-context-stability-matrix.md | done | pipeline-auditor |
| 03-dynamic-append-audit.md | done | append-auditor |
| 04-memory-provider-audit.md | done | append-auditor |
| 05-compaction-projection-audit.md | done | compaction-auditor |
| 06-live-baseline-forensics.md | done | forensics-analyst |
| 07-adapter-prefix-audit.md | done | adapter-auditor |
| 08-benchmark-methodology-audit.md | done | forensics-analyst |
| 09-extension-compatibility.md | done | adapter-auditor |
| 10-findings-and-priorities.md | done | Lead |
| 11-proposed-implementation-plan.md | done | Lead |
| artifacts/{context-stability-matrix,per-call-diff,prefix-analysis,compaction-analysis,benchmark-comparison,dynamic-append,memory-provider,findings}.json(l) | done | per owner |
| docs/reports/Context-Cache-Optimization-Audit.md | done | Lead |

Verification (Lead): artifact JSON validity + row counts checked with `backend/.venv` Python; doc
anchors cross-checked (`F-*` IDs, file references); no secrets or raw prompt bodies in artifacts
(content/keys scanned); `git status` shows no production/benchmark/baseline modification beyond the
pre-existing dirty tree recorded at audit start. Repro entry points: `backend/.artifacts/cco-p0/lead/cross-check-1.py`,
`cross-check-2.py`, `attribution.py`, `gen_findings.py`, plus each team's `backend/.artifacts/cco-p0/<area>/`.

