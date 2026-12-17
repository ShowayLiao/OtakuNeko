# Audit-08 — Benchmark methodology: layers, replay capability, workload coverage, gate adequacy

Status: complete (source + artifact trace; no production changes, no paid calls).
Owner: forensics-analyst. Git HEAD `bde33336`, branch `refactor/unified-tool-registration`, dirty worktree.
Related deliverables: `06-live-baseline-forensics.md`, `artifacts/benchmark-comparison.json`,
`artifacts/per-call-diff.jsonl`. Reproduce: `cd backend;
.\.venv\Scripts\python.exe .artifacts\cco-p0\forensics\analysis2.py` (exit 0, no network).
Evidence files: `backend/benchmark/{context_runner.py,context_cli.py,baselines.py,datasets.py,
context_scenario.py,adapters/replay.py,reporting/call_records.py,context_diff.py}`,
`backend/src/harness_core/runtime/engine.py`, `benchmarks/cache-v2/{dataset.json,suite.json,gate.json}`,
raw runs/baselines listed in Audit-06 §1.

## 1. Benchmark layering — what exists and what it measures

Observed layers (file/line references are to HEAD; run behavior derived from recorded artifacts):

| layer | artifacts | what it does | what it does NOT do |
|---|---|---|---|
| dataset | `benchmarks/cache-v2/dataset.json` (23 cases, 88 user turns, synthetic business fixtures) | declares cases: turns, flow (`single_turn`/`multi_turn`), per-case `context.context_window_limit`, optional `cache` warmup spec, assertions, per-turn scripted model decisions | no real user data; scripted decisions only matter in offline mode; `context_window_limit` only on LONG cases (1024/1536), others inherit 4096 |
| scenario harness | `backend/benchmark/context_scenario.py` (`ScenarioAgentAdapter`) | drives each case through the **production Host/Control API** stack; one **Run per user turn**; per-case isolated data dir | no cross-case Run continuation; each turn is a fresh Run (session id persists only where the case declares it) |
| context runner | `backend/benchmark/context_runner.py` | selects cases, runs isolated warmup (`_execute_warmup` 1457-1544), measurement (`_run_measurement` ~1596-1700), records calls/events/replay/context-diff, aggregates (`_aggregate_payload` 908-1009), builds manifest (`_manifest_payload` 776-897), writes report | warmup and measurement are separate environments; failed calls are dropped (F-FOR-01); aggregation is measurement-only |
| model gateway modes | `adapters/replay.py`, `context_runner._live_model_factory` (~1884-1900) | offline = scripted fake; live = real DeepSeek via `_LiveBudgetGateway` + `RecordingModelGateway`; replay = recorded responses via `ReplayModelGateway` | no tolerant replay; failures not recorded |
| reporting | `reporting/call_records.py`, `context_diff.py`, `report.md/json` | per-call records (tokens, usage, request evidence, components, prefix diagnostics), cross-Run context diffs, run report + case-level aggregate; `gate.json` via `context_cli.py` | case-level aggregate mixes domains (see below); gate only reads configured checks |
| baseline publish | `baselines/build_baseline_manifest` (291-365), per-case calls/context-diff/context-report + SHA256SUMS | freezes a run as a named baseline (`<sha>/`) and stores comparison metadata | copies `harness` verbatim (provenance bug, F-FOR-03); no independent re-run |
| baseline compare gate | `baselines.py:776-871`, `context_cli.py:1160-1232`, `benchmarks/cache-v2/gate.json` | compatibility of manifests, per-case regressions, `cache_hit_drop≤0.05`, `input_token_growth≤0.25` | no absolute improvement criteria, no repeat/variance, no cost/total-miss criteria |
| offline/determinism gates | `gate.json` `offline_deterministic` / `live_paid`, `min_pass_rate`, `min_completion`, `min_usage_coverage`, `require_repeat_determinism` | assertions/completion/usage coverage; live additionally requires provider request evidence | not a cache-quality criterion; correctness = case assertions only |

Important domain trap: `report.json` aggregate latency (`latency_p50_ms`) is **case-level**
(`aggregate_cases`: 7,725 / 6,069 ms OLD/CUR) while `context-report.json` aggregate latency is
**call-level** (1,403 / 697 ms). Both are correct for their domain; comparing them is a methodology
error. Similarly `total_input_tokens` is `null` in the case-level report because the context suite
does not fill that generic field.

## 2. Workload of cache-v2 (what the suite actually exercises)

23 cases, 88 dataset turns, 114 (OLD) / 121 (CUR) successful measurement calls, 50 recorded warmup
calls + 3 failed warmup dispatches per run. Cases by purpose (from `dataset.json` tags/flows):

| group | cases | fan-out |
|---|---|---|
| pure cache prefix | CACHE-IDENTICAL, MUTATE-EARLY, MUTATE-USER, MUTATE-TAIL (1 turn each, explicit warmup spec), CACHE-APPEND (3), CACHE-CROSS-SESSION (2) | 1 call per case except APPEND 3, CROSS-SESSION 2 |
| chat multi-turn | CHAT-01 (3 turns), CHAT-02 (4), CHAT-03 (5) | 5/4/5 calls OLD, 6/6/5 CUR |
| single-turn tool loops | MEDIA-01/02, REC-01/02, COLLECTION-01/02, MEMORY-01/02, TOOL-01/02/03 | 2–4 calls each (tool chains/parallel/memory/media) |
| multi-turn + memory | MEMORY-03 (2 turns) | 4 calls |
| long context + compaction | LONG-01 (30 turns, window 1,024), LONG-02 (24 turns, window 1,536) | 28/30 and 23/23 calls |

Token scale: total input 85.6 K OLD / 92.1 K CUR; output 12.9 K; component bytes 313.5 K / 326.9 K.
Against the gate's `max_total_tokens=400,000` this is 21–23 % — the suite is cheap but not near the
budget, so a "budget exhausted" verdict says nothing about cache behavior. Window distribution:
4,096-token default for 63/68 calls; 1,024 for 28/30 LONG-01 calls; 1,536 for 23 LONG-02 calls.
Output caps observed: `output_token_limit=64` on 51/53 long-case calls, `256` on 63/68 other calls —
note this contradicts a single `max_output_tokens=128` claim if read from `gate.json.live` as
"per-request cap"; the authoritative per-request limit is `request_evidence.output_token_limit`.
Tool counts: 2 tools on 75/81 calls, 3–5 on the rest.

Composition share of component bytes (client estimator domain, not provider tokens):
static = instruction 8.8/8.9 % + tool_definition 32.4/32.7 % ≈ **41 %**; semi-static =
session_history 23.1/22.2 % + tool_result 21.2/21.1 % + model_output 3.8/4.4 % ≈ 48 %; dynamic =
user_input 10.7 %. The measured provider cache-read share (64.9 %/63.2 %) is a different quantity
(cached prefix tokens / input tokens), so it cannot be equated with "static zone share".

Long cases account for 44.7 % (OLD) / 43.8 % (CUR) of calls, 36.2 % / 37.5 % of input and 35.3 % /
34.9 % of read; their calls are 92.7 % of the non-cache-flag calls. Compaction-flagged calls are
2/114 = 1.8 % OLD and 33/121 = 27.3 % CUR (digest-derived projection rewrites: 32.5 % / 53.7 %).
So the suite's cache signal is dominated by two synthetic long trajectories, and the per-call mix
changes between runs (see §5), which is exactly why run-to-run aggregate comparison is weak.

Cross-run/session reuse: CACHE-CROSS-SESSION (2 turns, warmup spec) is the only explicit
cross-session reuse case; the remaining cache cases measure within-case warm→measured reuse. Since
one turn = one Run, cache reuse across turns is provider-side prefix reuse, not engine-state reuse.

**Call-count drift by case (trajectory, not architecture):** OLD→CUR calls changed for
CHAT-01 5→6, CHAT-02 4→6, CACHE-MUTATE-USER 2→3, MEDIA-01 3→4, LONG-01 28→30, TOOL-02 2→4,
TOOL-03 4→5, COLLECTION-02 4→3, MEDIA-02 3→2, TOOL-01 4→3. This is the dominant confound in the
published comparison (+7 net calls, §4/§5 of Audit-06).

## 3. Coverage vs the failure modes the audit asks about

| failure mode to expose | coverage in cache-v2 | evidence / gap |
|---|---|---|
| memory contribution shift | **PARTIAL** | MEMORY-01/02/03 declare memory fixtures; MEMORY-03 multi-turn. No case changes the memory result mid-trajectory (memory fixture is static per case); no dedupe/identity case. |
| hook/contributor reorder | **NOT EXPOSED** | no case reorders contributors or injection points; Audit-03's reorder probe was an offline direct-build probe, not part of the suite. |
| dynamic control prefix change (instruction/tools change mid-run) | **NOT EXPOSED** | system_prompt_hash/tools_hash are identical 23/23 within and across runs (Audit-06 §3); no case mutates instruction or tool set mid-run. |
| long tool growth | **PARTIAL** | TOOL-01/02/03 and MEDIA/REC/COLLECTION exercise 2–4 tool rounds in single-turn cases; LONG-01/02 grow conversation history, not tool output chains. |
| repeated projection rewrite | **PARTIAL/GOOD** | LONG-01 rewrites history every turn (29 calls), REC-01 compacts 2 calls; but no case with rewrite of *memory/fragment* content. |
| search-expand / query expansion | **NOT EXPOSED** | no search/expand tool case; tool definitions are search/write-like business tools, fixtures are synthetic. |
| compaction recovery (failure mid-run) | **PARTIAL** | LONG-02 is tagged recovery, but failures are dropped from records (F-FOR-01), so recovery is not asserted as a scenario; it just happens. |

Verdict: cache-v2 is a **business smoke + long-context cache** suite. It measures aggregate hit rate
under a fixed synthetic workload; it does not isolate any of the seven mechanisms above, and its
single repeat / variable live trajectories prevent architecture-vs-sampling separation (see §6).

## 4. Replay capability (Audit-08 §4 judgment)

What exists (`backend/benchmark/adapters/replay.py`):

- **Recording** (`RecordingModelGateway`, lines 209-244): wraps the real gateway, records per
  successful call one `ReplayRecord` = normalized `request` payload + `request_sha256` +
  normalized `response` (including `response.usage.provider_usage`) + `request_evidence`. One JSONL
  row per call in `<case>/replay.jsonl` (schema `replay-record/1.0`).
- **Replay** (`ReplayModelGateway`, 247-333; CLI `--mode replay --replay-source <run>` at
  `context_cli.py:221-249`, resolution `_resolve_replay_source_dir` in `context_runner.py:1866`):
  re-runs the scenario/Runtime from scratch, builds a **fresh production request** through the real
  Context Engine, computes its normalized digest, and FIFO-consumes the first unused record with the
  same `request_sha256` (lines 170-177, 294-303). On digest miss it raises `ModelCapabilityError`;
  on hit it replaces `model_call_id`/provider/model in the response and attaches the recorded
  request evidence; journal usage is marked simulated (module docstring lines 1-18).
  Streaming is unsupported in replay (capabilities forced off, 269-276); recorded
  `capabilities` are `None` (record_response passes `capabilities=None`) and replay falls back to
  `fake_model_capabilities()` (line 268; `context_runner.py:1649`), i.e. the replayed provider
  capability surface is fake, not the recorded one.

Judgment: this is a **payload replay over successful calls with strict digest matching**, which
re-runs the *execution history* of a run (same cases, same agent loop) and proves request
construction reproducibility. It is **not** a capability for architecture A/B experiments:

1. It cannot replay a *changed* context assembly against old model behavior: any component reorder /
   projection change / new builder produces a different normalized digest → no record found → error.
   That is exactly the experiment the team needs (CCO-P0 question 9: "separate architecture change
   from sampling noise").
2. Failed attempts are absent from `replay.jsonl`, so failure turns cannot be replayed, and the
   recorded call sequence is not turn-aligned to the dataset (Audit-06 §4).
3. Provider capabilities/model identity are partly synthesized (fake caps; provider/model restored
   from CLI/store identity, not from the recording), and streaming responses cannot be replayed.
4. Recording is disabled for streaming anyway (`RecordingModelGateway` uses non-streaming `infer`),
   so replay fidelity is bound to the non-streaming path.

**Minimal extension proposal (benchmark-side only, no production refactor):**
E1. Add `--replay-drift allow`: match by `(case_id, turn_id, call_index)` (or sequence) and, when the
fresh digest differs, still serve the recorded response, record `drift=true` + expected/actual digests
in `replay.jsonl`/report. This turns replay into a **fixed-model-behavior A/B harness**: old recorded
responses under new context assembly, so Δcache/Δtokens attributable to assembly, with drift visible.
E2. Persist failed attempts as replay records (or `failures.jsonl`) with the error payload and
request evidence, and let replay reproduce them deterministically.
E3. Store real `capabilities` on records (`record_response` should pass `gateway.capabilities`) and
reuse them in replay; keep the strict digest mode as the default for the determinism gate.

## 5. Performance gate adequacy

Current gate (`benchmarks/cache-v2/gate.json` + `context_cli.py:1160-1232`):

| check | threshold | what it catches | blind spot |
|---|---|---|---|
| pass rate / completion / failing cases / usage coverage | 1.0 / 1.0 / 0 / 1.0 (live also `require_provider_request_evidence`) | broken/crashed/missing-usage cases | does not measure cache quality |
| compatibility of baseline manifest | all differing fields disallowed unless configured | stale/wrong provenance | a metadata bug fails a comparison that is metrically fine (the current state); no remediation path |
| `cache_hit_drop` | ≤ 0.05 (absolute ratio drop) | large hit-rate regressions | anti-regression only: observed −1.71 pp **passes by design**; ratio can be gamed by call/prompt inflation (TOOL-02: hit 54.3 %→67.5 % while miss 753→1,851); no repeat variance, single run |
| `input_token_growth` | ≤ 0.25 | input blowups | observed +7.68 % passes; no per-case/per-turn guard; conflates trajectory (extra calls) with architecture |
| token budget | `max_total_tokens 400,000` | runaway cost | actual 85.6/92.1 K = 21–23 %, not binding |
| warmup | `warmup 1`, `request_interval_ms 0/100` (manifest) | cold cache on first call | long cases never warmed (warmup failures, F-FOR-02); failed warmup attempts not counted; no cold/hot separation criterion |
| repeats | `suite.repeat = 1`, `require_repeat_determinism` only in offline gate | determinism offline | no repeat/variance data for live runs; sampling noise unquantified |
| compaction cost | `context.compaction.completed` carries `duration_ms` + est tokens, but report/gate only count events | nothing | compaction duration/token cost not aggregated or gated |
| correctness | case assertions (pass_rate) | output/task correctness | no cache-correctness assertion (e.g. same projection content vs baseline), no result-regression check beyond assertions |
| model/provider provenance | live gate requires request evidence | provider/model recorded | baseline metadata bug not surfaced as "unknown" — it becomes hard FAIL, and the suite cannot distinguish stale metadata from real incompatibility |

Gate verdict interpretation for CCO-P0: the observed run is a **metric PASS under both thresholds and
a compatibility FAIL from stale baseline metadata**. The gate cannot certify that the current
architecture improved cache behavior, and it cannot attribute the −1.71 pp to architecture: the call
sets differ (failed-call exclusion, turn misalignment), the workload changed (call counts/contents),
and the only repeated measurement is none. Attribution therefore must come from a fixed-trajectory
A/B (E1) or controlled repeats, not from this gate.

## 6. Findings

### F-BEN-01 — Warmup boundary is not enforced per case and failures are uncounted
- **Class:** CONFIRMED · **Severity:** Medium
- **Evidence:** 50 recorded warmup calls/run + 3 failed warmup dispatches (`LONG-01`, `LONG-02`,
  `COLLECTION-02`); long cases have no warmup `calls.jsonl`; `request_params.stages.warmup_calls=50`
  undercounts dispatches; LONG-01/02 warmup request hashes identical across runs yet one such request
  succeeds later as measurement.
- **Mechanism:** `_execute_warmup` breaks on first error, records only successes; failure remains only
  as `model.failed` with `error_code=model_error`; the report counts recorded calls.
- **Impact:** cold first call is measured for long cases; warmup semantics differ per case.

### F-BEN-02 — Failed calls are excluded from records/aggregates (benchmark-wide)
- **Class:** CONFIRMED · **Severity:** High
- **Evidence:** Audit-06 §4; measurement dispatches 117/122 vs reported 114/121; no usage for failed
  calls; no retries; report/manifest count only successes.
- **Mechanism:** `calls.jsonl` is written from successful call records; `model.failed` never converted
  to a call record.
- **Impact:** call-set misalignment (LONG-01/02) and unmeasured token/cost offset.

### F-BEN-03 — Mixed single-turn/multi-turn cases with per-turn Runs prevent turn-level attribution
- **Class:** BENCHMARK LIMITATION · **Severity:** High
- **Evidence:** `context_scenario.py` drives one Run per turn (`record/case-summary.json:run_ids`);
  LONG-01 28/30 calls, LONG-02 23/23; context-diff only covers cross-Run pairs; 10/23 cases change
  call counts between runs (e.g. TOOL-02 2→4).
- **Mechanism:** aggregation is per case, not per turn/step; no fixed trajectory across runs.
- **Impact:** aggregate Δmiss mixes trajectory, failure handling and architecture.

### F-BEN-04 — Replay cannot run a changed architecture against recorded model behavior
- **Class:** NOT IMPLEMENTED (capability gap) · **Severity:** High (for this audit's central question)
- **Evidence:** `adapters/replay.py:170-177/294-303` digest-strict matching; failure not recorded;
  streaming unsupported; capabilities faked.
- **Mechanism:** strict normalized-digest FIFO match; any assembly change misses.
- **Impact:** benchmark cannot separate architecture from sampling; only reproducibility can be tested.

### F-BEN-05 — Gate is anti-regression only; `cache_hit_drop≤0.05` passes the observed regression
- **Class:** BENCHMARK LIMITATION · **Severity:** Medium
- **Evidence:** observed −1.71 pp passes; input growth +7.68 % passes; thresholds in gate.json; ratio
  gaming example TOOL-02.
- **Mechanism:** relative ratio thresholds, single run, no absolute/total-miss/cost/per-case criteria.
- **Impact:** gate cannot claim improvement or attribute regressions.

### F-BEN-06 — No repeat/variance data; suite runs once
- **Class:** BENCHMARK LIMITATION · **Severity:** Medium
- **Evidence:** `suite.json:repeat=1`; each baseline is a single run; no A/B with same trajectory;
  live trajectories vary (call counts differ).
- **Mechanism:** single-shot live execution; provider cache state/time-dependent.
- **Impact:** observed Δhit −1.71 pp has no error bar; cannot be statistically separated from noise.

### F-BEN-07 — Output-limit and budget configuration is inconsistent/undocumented
- **Class:** CONFIRMED (artifact inconsistency) · **Severity:** Low
- **Evidence:** `gate.json.live.max_output_tokens=128` but recorded `request_evidence.output_token_limit`
  is 64 (51/53 long calls) or 256 (63/68 other calls); manifest `request_params.request_interval_ms=0`
  while gate.json live config says 100.
- **Mechanism:** live CLI options and gate/run manifest are not reconciled; per-case reserve comes from
  dataset/context config.
- **Impact:** readers cannot tell the effective cap; output truncation (`finish_reason=length`) is
  expected for long cases.

### F-BEN-08 — Case-level and call-level aggregates both exist and are easy to confuse
- **Class:** CONFIRMED · **Severity:** Low
- **Evidence:** `report.json` `latency_p50_ms` 7,725/6,069 (case-level) vs `context-report.json`
  1,403/697 (call-level); `total_input_tokens` null in case-level context-suite report.
- **Mechanism:** two aggregation pipelines (`aggregate_cases` vs `_aggregate_payload`).
- **Impact:** the published report mixes contexts if not careful; doc should cite which layer.

### F-BEN-09 — Coverage gaps for the failure modes under audit
- **Class:** BENCHMARK LIMITATION · **Severity:** Medium
- **Evidence:** §3 matrix: no hook reorder, no dynamic control prefix change, no search-expand, memory
  shift only static-fixture, long-tool-growth partial.
- **Mechanism:** dataset is business smoke + long-context; fixtures static.
- **Impact:** suite cannot detect the mechanisms CCO-P0 targets; offline probes (Audit-03/04) are the
  only coverage today.

### F-BEN-10 — Baseline publish copies harness metadata and baselines are untracked/republished late
- **Class:** CONFIRMED · **Severity:** High
- **Evidence:** Audit-06 §3; `baselines.py:291-365`; live baseline dirs `??` untracked, created
  2026-12-10 17:22 from runs of 12-07/12-10; SHA256SUMS exists but no CI/commit provenance.
- **Mechanism:** `build_baseline_manifest` copies run manifest; nothing forces observed provider identity
  for older runs; baseline dirs live outside git.
- **Impact:** provenance bug reached the published baseline; formal comparison invalid.

### F-BEN-11 — Replay/record captures no failed calls and fakes provider capabilities
- **Class:** NOT IMPLEMENTED · **Severity:** Medium
- **Evidence:** `record_response` passes `capabilities=None` (line 146-160); replay falls back to
  `fake_model_capabilities()` (268; runner 1649); failures absent.
- **Mechanism:** recording wrapper only sees successful `infer` responses; capability capture was left
  to `ReplayStore.update_identity`, which the context runner never calls (grep: no call site).
- **Impact:** replay fidelity gaps for capability-conditioned behavior and failures.

### F-BEN-12 — Compaction cost is recorded but not aggregated/gated
- **Class:** CONFIRMED · **Severity:** Low
- **Evidence:** `context.compaction.completed` payload includes `duration_ms`, `entry_count`,
  `estimated_tokens_before/after`; run aggregates only count events/flags (`context_runner.py:908-1009`);
  gate has no compaction criterion.
- **Mechanism:** aggregate payload has `compaction_events`/`compaction_observed_calls` only.
- **Impact:** repeated rewrite cost (LONG-01 29 events, each with a `duration_ms`) is never summed or
  gated, so the cost of re-projecting on every turn is invisible to the report.

## 7. Proposed follow-up acceptance criteria (benchmark work, no production refactor)

1. **Reproducibility**: two consecutive offline runs of the same suite must produce byte-identical
   per-case `calls.jsonl`/`context-diff.json` (deterministic gate, already `require_repeat_determinism`
   true; keep).
2. **Fixed-trajectory A/B**: with E1 (tolerant replay) enabled, run the *old recorded* trajectory under
   the new assembly; require: (a) all calls replayed (drift events reported, drift ratio visible),
   (b) per-matched-call Δinput/Δread/Δmiss, (c) aggregate Δmiss and Δhit with the same call set. This
   is the only acceptable basis for an architecture-vs-architecture claim.
3. **Dispatch accounting**: manifest must record `attempts = successful + failed`, failed attempts
   with error class (and usage if the provider returns it), per case and in totals; gate rejects any
   report whose attempts ≠ dispatched.
4. **Repeat + variance**: `repeat >= 3` for live runs; report median and IQR of hit rate and total
   miss; a claim of improvement requires non-overlapping intervals (or explicit "not significant").
5. **Absolute criteria**: total miss ≤ baseline + max(2 %, measured noise) AND hit rate ≥ baseline for
   matched call sets; keep `cache_hit_drop ≤ 0.05` as a *guardrail*, not as the objective.
6. **Cost/correctness**: gate on total tokens and (cost proxy) latency/calls, not just the ratio;
   correctness stays case-assertions 100 % plus explicit "no assertion regression" vs baseline.
7. **Warmup contract**: every case records `warmed` (success/failure/attempts); failures visible in
   report; long cases must record whether they were warmed; cold/warm metrics separated.
8. **Baseline provenance**: baseline manifest must record observed provider/model + `provider_source`
   (or explicit `unknown`), and the gate must distinguish "stale metadata (unknown)" from a real
   behavior regression (fail closed vs informational).
9. **Coverage additions** (§3): hook reorder case, dynamic instruction/tool mutation mid-run, memory
   dedupe/identity shift, search-expand tool case, long tool-output growth case; keep offline probes
   as fast deterministic checks.
10. **Compaction cost gate**: aggregate `duration_ms`/est token savings per event and fail if per-call
    compaction cost exceeds a configured bound (e.g. duration > X ms or est tokens saved < 0).

## 8. Gaps / not verified

- I did not re-read `runner.py`, `scripts/evaluate.py` internals or the offline suite runner; generic
  offline-suite behavior is inferred from `gate.json` and manifests (marked above).
- Provider caching is implicit (`prompt_cache_key` not supported by the profile; `cache_config`
  `prompt_cache_key_supported=false`), so no controlled cache experiment is possible today — cross-run
  cache state is PROVIDER UNKNOWN.
- No paid calls were made and no baseline was republished; all claims are from recorded artifacts.
- The compaction cost example (F-BEN-12) is qualitative: event durations were not aggregated here
  (Audit-05 owns compaction analysis).
