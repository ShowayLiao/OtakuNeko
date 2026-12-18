# Audit-06 — Live baseline forensics (old-vs-current real-provider comparison)

Status: complete (independent recomputation + artifact forensics). Owner: forensics-analyst.
Git HEAD `bde33336`, branch `refactor/unified-tool-registration`, dirty worktree (user's P5 work).
Production code not modified; no paid model, no network, no baseline re-publish. All numbers below
are recomputed from raw recorded files; estimates are labelled as such.

Related artifacts:

- `artifacts/benchmark-comparison.json` — machine-readable recomputation: totals, two-factor
  decomposition, per-case table, projection categories, failed/warmup accounting, LONG-01/LONG-02
  decomposition, identity matrix, baseline/gate extract, Lead cross-check.
- `artifacts/per-call-diff.jsonl` — one row per measurement call of both runs (case, turn, call index,
  category, compaction count/strategies, tokens, latency, component counts, context-diff prefix data,
  first-call provider hashes). No prompt bodies, no keys, no user data.
- Scripts (git-ignored): `backend/.artifacts/cco-p0/forensics/analysis2.py` (final recomputation),
  `backend/.artifacts/cco-p0/forensics/analysis.py` (earlier draft), plus read-only probes
  `probe_calls.py`, `probe_events.py`, `probe_replay.py` in the same directory.
- Reproduce (exit 0; last run 2026-12-11 15:46 local, ~10 s, no model/network):

```powershell
cd backend
.\.venv\Scripts\python.exe .artifacts\cco-p0\forensics\analysis2.py
```

Raw evidence reads only these paths (never modified):
`benchmarks/cache-v2/runs/20261207T073922Z-89c6e701/` (OLD),
`benchmarks/cache-v2/runs/20261210T133745Z-30638f70/` (CUR),
`benchmarks/cache-v2/baselines/33bf0937…6eb9/` (OLD baseline),
`benchmarks/cache-v2/baselines/5e22f499…0ada/` (CUR baseline).

## 1. Method and data model

The two runs are **real live DeepSeek runs**, not scripted replays:

| | OLD run | CURRENT run |
|---|---|---|
| run dir | `runs/20261207T073922Z-89c6e701` | `runs/20261210T133745Z-30638f70` |
| `context-report.json` mode | `live` | `live` |
| source commit (manifest) | `ab2a1977e0ad…` (2026-11-30) | `bde3333618d1…` (HEAD) |
| worktree dirty | true (73 paths) | true (46 paths incl. P5 context files) |
| provider/model on every call | `deepseek` / `deepseek-chat` | `deepseek` / `deepseek-chat` |
| `usage_source` | `provider` (114/114) | `provider` (121/121) |
| measurement calls | 114 | 121 |
| warmup recorded calls | 50 | 50 |
| measurement failures (`model.failed`) | 3 | 1 |
| warmup failures | 3 | 3 |

Per-case raw files: `<run>/cache-v2/<CASE>/{calls.jsonl, replay.jsonl, context-diff.json,
record/{case-summary.json, events.jsonl}, warmup/…}`. `calls.jsonl` holds **successful measurement
calls only**; every attempt also emits `run.started / model.started / model.completed / run.completed`
(and on failure `model.failed / run.failed`) into `record/events.jsonl`. One case turn = one Run
(`record/case-summary.json:run_ids` has one id per turn; `run.started` count = turns), so rows of
`context-diff.json` are **cross-Run turn pairs**, while several `calls.jsonl` rows can belong to one
turn's tool loop (`call_index` restarts at 0 per Run — never use it as a global key).

`context_runner.py` aggregation: `_aggregate_payload(*, cases, calls)` (lines 908-1009) is called with
measurement calls only at lines 1180-1340 (`all_calls` from measurement case results; warmup records
live in a separate archive key `_warmup_records` and a separate environment/ReplayStore,
`_execute_warmup` lines 1457-1544). `aggregates_by_stage` reports `measurement`, `warmup`, `total`
separately. **Warmup exclusion is confirmed in code and in data** (50 warmup calls per run, present
only under `<case>/warmup/calls.jsonl`, absent from the 114/121 measurement calls).

Projection categories are derived from `message_digests`/`components`, deliberately **not** from
`compaction_count`: `new_baseline` (first call of a case), `no_compaction` (previous messages are a
prefix of the current ones, or identical with no event), `event_but_content_unchanged`,
`single_component_changed` (only the current user input replaced), `history_projection_rewritten`
(history components replaced/reordered; includes compaction projection and reordering).

## 2. Independent recomputation — totals

Recomputed from `calls.jsonl` (`stage=measurement`), Python integer sums; weighted hit rate =
Σ`cache_read_tokens` / Σ`input_tokens`.

| metric | OLD | CUR | Δ |
|---|---:|---:|---:|
| model calls | 114 | 121 | +7 |
| input tokens | 85,562 | 92,134 | +6,572 |
| output tokens | 12,874 | 12,899 | +25 |
| cache read tokens | 55,552 | 58,240 | +2,688 |
| cache miss tokens | 30,010 | 33,894 | +3,884 |
| weighted hit rate | 64.9260 % | 63.2123 % | −1.7137 pp |
| latency p50 (report convention) | 1,403 ms | 697 ms | −706 |
| latency p95 (report convention) | 2,624 ms | 1,604 ms | −1,020 |
| usage_complete calls | 114/114 | 121/121 | — |
| automatic retries (`retried_from`) | 0 | 0 | — |
| error_code calls | 0 | 0 | — |
| component-estimate input (Σ bytes//4) | 78,120 | 81,457 | +3,337 |

These match the run manifests/`context-report.json` `aggregates.measurement` exactly (same sums,
same 1403/697/2624/1604 percentile convention at `context_runner.py:900-905`). Two conventions exist
for latency and must not be mixed: `context_runner._percentile` gives OLD p50 1403 / p95 2624,
`baselines._percentile` (rank `round(p/100*n+0.5)`, `baselines.py:523-530`) gives 1408 / 2675 — this
is why `gate.json` prints p50 1408 / p95 2675 for the published baseline while the run report says
1403 / 2624. Both are correct for their own convention (**F-FOR-10**).

Warmup (isolated, excluded from the table above): 50 recorded calls per run with 3 failed dispatches
each (`COLLECTION-02`, `LONG-01`, `LONG-02`) → actual warmup requests 53/run. The published
`request_params.stages.warmup_calls = 50` therefore undercounts warmup attempts by 3 (**F-FOR-02**).

## 3. Baseline provenance — the manifest contradiction resolved

Published baselines (read-only):

| baseline dir | generated_at | source | attempts | relationship to runs |
|---|---|---:|---:|---|
| `33bf0937…3e6eb9` | 2026-12-07T07:45:46Z | OLD run | 114 | per-case `calls.jsonl`, `context-diff.json` and `context-report.json` **byte-identical** to OLD run |
| `5e22f499…6602b0ada` | 2026-12-10T13:42:37Z | CUR run | 121 | byte-identical to CURRENT run |

Both live baselines are frozen copies of the two runs being compared, created on disk
`2026-12-10 17:22:07` (`Get-ChildItem` timestamps) and currently **untracked** (`git status`: `??`).
Only the two offline fake baselines (`703261b1…`, `6c328116…`) are git-tracked (50 files each).
So the baseline publication adds no independent measurement; and the OLD baseline was re-materialized
on 12-10 from the 12-07 archived run.

Contradiction chain:

1. `ba20b33…/manifest.json` → `comparison.harness = {model_id: "scripted-v2", provider_id:
   "benchmark.scripted", model_profile: "external", …}` — no `provider_source` field.
2. The OLD run's own `cache-v2/context-report.json` carries the same harness block, i.e. the baseline
   manifest is a verbatim copy of the old run manifest (`baselines.py:291-365` copies
   `run_manifest.harness` into `comparison.harness`).
3. The OLD run's `calls.jsonl` records `model_id=deepseek-chat`, `provider_id=deepseek`,
   `usage_source=provider` on all 114 calls; the CURRENT run does too on all 121 calls. So the
   `scripted-v2 / benchmark.scripted` values are **dataset model metadata**, not observed execution:
   `dataset.json` gives every case `model = {provider_id: "benchmark.scripted", model_id:
   "scripted-v2", behavior: "scripted", …}`, used only by the scripted fake in offline mode.
4. Mechanism (`CONFIRMED` artifact chain, `SUSPECTED` exact old code): the observed-provider override
   in the runner (`_observed_provider` + `provider_source`, `context_runner.py:765-773/776-897`) was
   introduced by commit `da5514c` ("freeze cache-v2 … live capture infrastructure"), which is a
   descendant of the OLD run's commit `ab2a1977`. `git log -S provider_source --
   backend/benchmark/context_runner.py` returns only `da5514c`; `git show
   ab2a1977:backend/benchmark/context_runner.py` does not exist (exit 128 — the file was untracked
   and dirty at that commit, listed in its own `dirty_paths`). The OLD run therefore used a pre-fix
   runner that wrote the dataset model into the manifest; the fix landed after OLD and before CUR.
5. The CURRENT run manifest correctly says `model_id=deepseek-chat`, `provider_id=deepseek`,
   `provider_source=observed_calls`. `gate.json` baseline_compare therefore reports
   `compatibility: FAIL`, differences `{harness.model_id scripted-v2 → deepseek-chat}`,
   `{harness.provider_id benchmark.scripted → deepseek}`, `{harness.provider_source None →
   observed_calls}` — a metadata mismatch, not a metric regression. `cache_hit_drop` PASS
   (−0.01714 ≤ 0.05) and `input_token_growth` PASS (0.07681 ≤ 0.25); the gate verdict is FAIL solely
   because compatibility is a hard check (`context_cli.py:1160-1232`).

**Verdict on comparison validity (two levels).**

- *Substantively* the old-vs-current token/cache numbers are comparable: both runs are live
  DeepSeek (`deepseek-chat`, provider usage) with identical provider-visible prompt material —
  all-call `request_evidence.system_prompt_hash`, `request_evidence.tools_hash` and instruction
  `content_sha256` are identical 23/23 cases between runs (and every case uses one such hash across
  all its calls in both runs). Provider-visible system text is byte-identical (`154 B`, sha domain
  differs only because the harness message dict carries `source_ref_id instruction:batch02` vs
  `instruction:base:sha256:1f4876cf8c27396c` — **call-level `system_sha256`/`tools_sha256` are not
  comparable between runs; `request_evidence.*_hash` is**). What this does **not** prove: same
  provider cache state/warmth across days (PROVIDER UNKNOWN), same sampling (no repeat data), same
  turn set (see §4), or same context-assembly code (old code unrecoverable, §3.4).
- *Formally* the published comparison is **INCOMPATIBLE / INVALID as published**: the baseline
  manifest misstates model and provider, and the gate correctly refuses to certify it. The existing
  report's claim "same model, same provider" is true for the measured calls (verified above) but is
  not supported by the baseline metadata that the gate consumes — the report should say so.
  The baseline must be republished (or the stale `comparison.harness` corrected by the owner of the
  benchmark baselines; do not do it in this audit) before any formal PASS/FAIL claim is made.

`context-report.json` for OLD also lacks `provider_source` (consistent), and its `request_params`
says warmup 1, request_interval_ms 0 (live). Source commit ab2a1977 precedes the current P5
contribution work, so this is genuinely an old-architecture vs new-architecture comparison, with the
caveat that the old architecture code itself is not recoverable from git.

## 4. Failed-call exclusion and turn alignment (comparability defect)

A failed provider attempt is persisted **only** as a `model.failed` event
(`{attempt, call_kind, context_snapshot_ref, error_code: "model_error", request_evidence{…},
usage_complete: false, usage_source: "unknown"}`) plus `run.failed`; it is not written to
`calls.jsonl`, has no usage numbers and is never retried (`retried_from` never set). Therefore the
published "calls" understate real provider requests:

| | reported measurement calls | failed measurement requests | actual measurement dispatches | warmup recorded | failed warmup | actual warmup dispatches |
|---|---:|---:|---:|---:|---:|---:|
| OLD | 114 | 3 (LONG-01 turn0, LONG-01 turn9, LONG-02 turn18) | 117 | 50 | 3 | 53 |
| CUR | 121 | 1 (LONG-02 turn0) | 122 | 50 | 3 | 53 |

Measurement call sets are therefore **not turn-aligned**:

- LONG-01 OLD = turns 1–8, 10–29 (28 calls); CUR = turns 0–29 (30 calls).
- LONG-02 OLD = turns 0–17, 19–23 (23 calls); CUR = turns 1–23 (23 calls).
- All other 21 cases are turn-aligned and call-count differences there are genuine tool-loop
  trajectory differences (e.g. TOOL-02 2→4 calls, TOOL-01 4→3).

Consequences: (a) any per-turn pairing must use `turn_index`, not call position; (b) the failed
turns' token volume is **unobservable** (no usage), so Δmiss between runs contains an unknown,
unmeasured component from failed requests; (c) warmup failures are also uncounted in the "50 warmup
calls" (F-FOR-02). Failed LONG-01/02 warmup requests are byte-identical across runs
(same `request_evidence.messages_hash`: LONG-01 `7b6c1b71…`, LONG-02 `fa2f7b4e…` in both) yet the
same LONG-01 request later *succeeded* as measurement turn 0 (hash `7b6c1b71…`, 469/256/213,
finish `length`), so the warmup failure is **not** content-deterministic — provider-side/observability
gap (only `error_code=model_error` persisted, no provider status/text). **Long cases were never
cache-warmed in either baseline** (their `<case>/warmup/` has no `calls.jsonl`), so per-case warmup
semantics differ between long and short cases.

## 5. "Compaction" groups: what the old/current counts actually mean

`compaction_count` = `len(snapshot.truncation_actions)` on `model.started`
(`engine.py:6529/6544`); one call emits **at most one** `context.compaction.completed` event whose
`entry_count` payload equals that count. Published group split (`compaction_count>0`) reproduces:

| group | OLD calls | OLD in/read | OLD hit | CUR calls | CUR in/read | CUR hit |
|---|---:|---:|---:|---:|---:|---:|
| flagged (`compaction_count>0`) | 2 | 4,640 / 2,688 | 57.93 % | 33 | 22,661 / 12,800 | 56.48 % |
| unflagged | 112 | 80,922 / 52,864 | 65.33 % | 88 | 69,473 / 45,440 | 65.41 % |

Sums reconcile exactly to §2 (e.g. 80,922+4,640=85,562). But the flag is **not** "a projection was
rewritten": event count is 2 in OLD vs 33 in CUR (OLD: REC-01 c2 and c3; CUR: 29 LONG-01 + 3
LONG-02 + 1 REC-01), while the projection actually changed on OLD 37 and CUR 65 calls:

| category (derived from message digests/components) | OLD | CUR |
|---|---:|---:|
| new_baseline (first call) | 23 | 23 |
| history_projection_rewritten | 37 | 65 |
| no_compaction (pure append / append+no event) | 28 | 33 |
| single_component_changed | 26 | 0 |
| event_but_content_unchanged / evaluated-no-change | 0 | 0 |

So the OLD run had **28 "no-compaction" calls that silently kept a capped 2-message history**
(LONG-01 t1–t8 append with one history message; at t10 the history stops growing at 2 messages) and
37 calls where the projection was rebuilt with no event (long-case silent history cap + tool-result
turnover). The CUR run records an extractive-v1 action on every long-case turn. The group hit-rate
comparison (57.93 % → 56.48 %) therefore compares **different populations**, not the same behavior
before/after optimization (**F-FOR-04**). Also note report's phrase "2 extractive events per turn" is
wrong: LONG-01 emits one event per call carrying `entry_count=2` (two truncation actions); events per
run are 2/33, actions per run are 2/33+… (LONG-01 alone = 58 actions, not 58 events).

## 6. LONG-01 — 29/30 flagged calls, content really changed, cache_read unchanged

Measured (all from `calls.jsonl`; per-call rows in `per-call-diff.jsonl`):

| | OLD (28 calls) | CUR (30 calls) |
|---|---|---|
| call set | turns 1–8, 10–29 | turns 0–29 (turn 0 new) |
| t0 / first call | missing (failed before completion) | 469 in / 256 read / 213 miss, no event |
| t1–t8 | 545/384/161, 1 history msg (478 B) | 616–623/384/232–239, 2 history components (233 B + 242–243 B) |
| t10–t29 | 621/384/237, 2 history msgs (478+479 B) | 610–625/384/226–241, 2 history components (snip placeholders, sha changes every turn) |
| `common_prefix_tokens` | 187 (t2–10) → 311 (t11+) | 64 constant |
| `first_changed_message_index` / context-diff `stable_prefix_length` | 2–3 | **1** |
| `context.compaction.completed` | 0 | 29 (every turn; `entry_count=2`, `strategy=extractive-v1`) |
| `estimated_tokens_before` | — | 1,022 → 15,149 (grows every turn) |
| `estimated_tokens_after` | — | 907–927 |

Answers to the audit questions:

1. **Why 29/30 flagged?** `ContextBuilder`/runtime records extractive-v1 L2 truncation actions on
   every long-case turn after the first; `model.started` carries `compaction_count=2` for 29 calls
   (turn 0 has no prior history to compact). Event count is 29, not 58.
2. **Content really changed?** **Yes, CONFIRMED.** The two history components are snip placeholders
   whose `content_sha256` differ on every turn (e.g. t1 `7e731bdc…`+`97b89ae3…`, t2 `…`; see
   per-call-diff `component_count`/digests and `analysis2.py` probe output). `first_changed_message_index`
   = 1 for every cur turn vs 2–3 old; `stable_prefix_length` dropped 2–3 → 1.
3. **Repeated same-component compaction?** **Yes** — the *same two* `session_history` components are
   rewritten by extractive-v1 on every turn. No tool-definition or instruction component is compacted
   (they are byte-identical to OLD). This is repeated projection generation, not one-time compaction.
4. **Why did `cache_read` stay ~384?** Measured: 384 tokens on both runs for t1+ (256 for the first
   call of a case). Client-visible: the OLD prompt's common prefix was longer (187→311 tokens) than
   CUR (64), yet read tokens are identical; the cached head is the same in both runs because the
   provider-visible static head (system/instruction/tool definitions) is byte-identical (all-call
   identity evidence in §3). The changed history sits behind that head. **Mechanism label: PROVIDER
   UNKNOWN** — recorded data proves only that (a) the cached 384-token prefix is shared, (b) the
   rewritten history never adds read tokens in either run. The exact provider cache keying order
   (system → tools → messages, block granularity) is not observable from artifacts; do not claim a
   client-side reconstruction equals the provider prefix.
5. **Composition of +996 miss** (= CUR 7,024 − OLD 6,028, exact): **+444 from CUR-only turns**
   (turn 0 = 213, turn 9 = 231; OLD failed those turns and thus recorded no miss) **+552 on matched
   turns** (turns 1–8: CUR miss 232–239 vs OLD 161 → ≈ +71/turn; turns 10–29 parity 237 vs ~235).
   The 552 is the new projection keeping an extra assistant snip component from turn 1 on: CUR sends
   2 history components (233+243 B ≈ +60–80 tokens) where OLD sent one 478 B message until t10.
   **Estimator note (estimate, not measurement):** `estimated_input_tokens` (LONG-01 component bytes
   // 4) overestimates the provider input by ~45–50 % (e.g. est-after 907–927 vs actual 610–625), so
   the `estimated_tokens_before` growth 1,022→15,149 is not a token bill — the raw history grows while
   the projection keeps the sent prompt at ~620 tokens.
6. **First changed position:** message index 1 (the first `session_history` snip), i.e. immediately
   after the system message; OLD changed at index 2 (single history message) or 3 (after t10).

## 7. LONG-02 — per-call pairing, the 795 band, and the remaining 1,035

Pairing basis: `turn_index` (dataset turn number). OLD measured turns `{0..17, 19..23}`, CUR measured
`{1..23}`; matched turns = 22 of 24. The three calls the report compares — CUR 771/875/970 in, read
384, vs OLD 607/384 — are dataset **turns 3, 4, 5** (0-based):

| turn | OLD in/read/miss | CUR in/read/miss | Δmiss | CUR event |
|---:|---|---|---:|---|
| 1 | 607/384/223 | 539/384/155 | −68 | — |
| 2 | 607/384/223 | 680/512/168 | −55 | — |
| 3 | 607/384/223 | **771/384/387** | **+164** | ev(1, 1,660→1,286) |
| 4 | 607/384/223 | **875/384/491** | **+268** | ev(1, 2,166→1,389) |
| 5 | 607/384/223 | **970/384/586** | **+363** | ev(1, 2,672→1,465) |
| 6–17 | 607/384/223 | 680/384/296 | +73 each (×12) | — |
| 18 | — (OLD failed turn 18) | 680/384/296 | +296 (CUR-only) | — |
| 19 | 680/512/168 | 680/384/296 | +128 | — |
| 20–22 | 680/384/296 | 680/384/296 | 0 | — |
| 23 | 680/384/296 | 748/384/364 | +68 | — |

Sum check: 795 (turns 3+4+5 = 164+268+363) + 949 (matched other turns: −68−55+876+128+0+68) + 296
(CUR-only turn 18) − 210 (OLD-only turn 0 miss 466/256) = **1,830 exactly**.

**Remaining 1,035 decomposition:** 949 matched-turn persistence + 296 CUR-only turn 18 − 210
OLD-only turn 0 = 1,035. There is no arithmetic residual; the remaining question is causal:

- **Confirmed (component data):** CUR turns 6–17 keep **three** history-ish components where OLD kept
  two (CUR `message_count` 5 vs OLD 4; the extra retained collapsed-history component ≈ 340–400 B ≈
  +73 tokens/turn), i.e. the current projection retains a collapse/extractive remnant from the turns
  3–5 compaction after those events stop firing. That is an architecture/projection effect: +876 over
  the 12 matched turns.
- **Confirmed (arithmetic):** ±86 comes from failed-turn asymmetry (CUR-only turn 18 miss 296 vs OLD
  phase, OLD-only turn 0 miss 210); OLD turn 18 failure also left an **extra history message from
  turn 19 on** (OLD t19+ `message_count` 5, 680/384/296 with three history msgs) — a failure-residue
  that inflates OLD's later baseline slightly.
- **Estimate, not measurement:** the four turns 3–5 growth (795) is consistent with the new builder
  allowing the retained-history budget to grow until the 1,536-token window triggers collapse
  (`estimated_tokens_before` 1,660→2,672 while actual input 771→970); the exact trigger/budget
  accounting is in the compaction audit (05), not re-derived here.
- **Not attributable to cache architecture alone:** the turns 1–2 improvement (−123) comes from
  CUR's first measured call being smaller because turn 0 failed before history existed.

## 8. REC-01 — which call compacted, prefix, cache_read 512, tool-content trajectory

Per-call table (single turn with a 4-call tool loop; no context-diff rows — everything is within one
Run):

| call | OLD in/read/miss/out | OLD mc/cc/cpB/cpT | CUR in/read/miss/out | CUR mc/cc/cpB/cpT |
|---:|---|---:|---|---:|
| c0 | 527/384/143/83 | 2/0/—/— | 527/384/143/86 | 2/0/—/— |
| c1 | 1772/512/1260/137 | 5/0/421 B/105 | 1343/512/831/102 | 5/0/421 B/105 |
| c2 | 2503/1792/711/83 | 8/1/7,470 B/1,867 | 2605/1408/1,197/103 | 8/0/4,961 B/1,240 |
| c3 | 2137/896/1241/256 | 11/3/3,443 B/860 | 2098/512/1586/256 | 11/3/692 B/173 |

- **Which call compacted.** OLD: c2 emits extractive event `entry_count=1` (est 4,128→3,498) and c3
  emits `entry_count=3` (est 5,384→3,496). CUR: only c3 compacts (`entry_count=3`, est 5,363→3,475);
  c2 has no event while its prompt grew to 2,605.
- **Why `cache_read` 512 on CUR c3 / 896 OLD c3.** `common_prefix` OLD c3 = 3,443 B / 860 tokens vs
  CUR c3 = 692 B / 173 tokens: OLD c2's projection kept more original tool-result text, so c3 still
  matched a long prefix (read 896); CUR c2 sent uncollapsed tool results and c3's collapse rewrote the
  prompt, so the shared prefix collapses to ~173 tokens (read 512). c2 read 1,792 OLD vs 1,408 CUR
  follows the same effect (OLD c1→c2 prefix 7,470 B vs CUR 4,961 B).
- **Memory/tool-result reorder?** No memory components in REC-01; ordering is tool_result blocks.
  The **content of the tool results differs between runs** (OLD c1 tool_result sizes 1,945+2,789 B,
  CUR 2,795+194 B; c3 collapsed refs 501/194/498/…) — this is live-model tool-call trajectory
  (different tool arguments/order), not projection. Δmiss: c1 −429 (CUR smaller tool outputs), c2
  +486 (CUR c2 not compacted → bigger prompt and larger miss; read −384), c3 +345 (CUR read 512 vs
  896 = +384 miss offset by slightly smaller input), net **+402**.
- **Incomplete tool exchange / budget?** c3 output = 256 tokens = output cap in both runs; no
  budget_exhausted flag, both runs pass REC assertions → no result regression. Cost proxy: CUR c3
  latency 1,388 ms vs OLD 2,201 ms; hit rate OLD 3,584/6,939 = 51.65 %, CUR 2,816/6,573 = 42.84 %.
- **Confirmed vs speculative:** confirmed = per-call numbers, event/entry counts, cpB/cpT, component
  sizes; speculative = "CUR c2's no-event projection increased prompt because the collapse budget
  allowed growth" (mechanism belongs to Audit-05).

## 9. TOOL-02 — hit rate up while calls and miss up

| call | OLD in/read/miss/out/mc | CUR in/read/miss/out/mc |
|---:|---|---|
| c0 | 533/384/149/81/2 | 533/384/149/96/2 |
| c1 | 1116/512/604/256/5 | 1124/512/612/91/5 |
| c2 | — | 1720/1152/568/107/8 |
| c3 | — | 2314/1792/522/256/11 |

- Case total: OLD 2 calls, 1,649 in / 896 read / **753 miss**, hit 54.34 %; CUR 4 calls, 5,691 / 3,840
  / **1,851 miss**, hit 67.48 %. Δmiss = +1,098 = **+8 on matched calls** (c1: +8 miss from slightly
  different tool-result content) **+ 1,090 from two extra calls** (568+522).
- Why extra calls: the live model emitted 2 additional tool rounds (OLD 2 tool intents for 2 model
  calls; CUR 6 tool intents for 4 calls). Same 4 tool definitions, same tool set bytes; dataset
  "scripted" decisions are irrelevant in live mode — this is **model trajectory**, not context
  architecture, and no compaction/no memory/prefix change is involved.
- Why hit rate rose: read/input is a ratio; the two extra rounds re-read a large growing prefix
  (1,152 and 1,792 read tokens) and thus lift the ratio while adding 1,090 miss tokens. This is the
  canonical example of the gate metric's blind spot (**F-FOR-09**): a hit-rate-only gate can be
  satisfied by inflating prompts/calls; total miss and cost must be gated too. Both runs pass TOOL
  assertions → no correctness regression.

## 10. Cross-check against the existing report and the Lead's numbers

| claim in `docs/reports/Cache-Live-Compare-OldBaseline-vs-Current-20261210.md` | recomputed | status |
|---|---|---|
| totals 114/85,562/55,552/30,010/64.93 % vs 121/92,134/58,240/33,894/63.21 % | exact | CONFIRMED |
| flagged/unflagged group tables (2 vs 33 calls; 57.93 % vs 56.48 %; 65.33 % vs 65.41 %) | exact arithmetic | CONFIRMED as arithmetic; labels misleading (§5) |
| "2 extractive events per turn" | 1 event × entry_count 2 per turn | **wrong wording**, counts conflated |
| LONG-02 three calls 771/875/970 vs 607 = 795 | exact (turns 3–5) | CONFIRMED |
| LONG-02 Δmiss 1,830; LONG-01 996; TOOL-02 1,098; REC-01 402; other per-case values | exact, all 20 | CONFIRMED |
| "trajectory +5,403 / −1,519" (report §§) | = sum of positive / negative per-case Δmiss | descriptive split, **not a causal decomposition**; my exact two-factor decomposition is +1,414.3 (extra-call effect at OLD miss rate) + 2,469.7 (within-call rate effect) = +3,884 |
| LONG-01 stable prefix dropped 2–3 → 1, first change at history | measured via context-diff | CONFIRMED |
| "same model, same provider" | true for all calls; false in baseline manifest | **half true** — see §3 |
| warmup excluded from metrics | code + data confirm | CONFIRMED; failed warmup undercount → F-FOR-02 |
| "no cache improvement / hit rate down 1.71 pp" | exact | CONFIRMED |

Lead cross-check (m00263): totals, per-case Δmiss (all 20), warmup exclusion, failed-call counts and
the +1,830 band reproduce exactly. The Lead's decomposition "extra-call +1,946 / paired +1,938" and my
"+1,414.3 / +2,469.7" are **different weighting conventions that both sum to +3,884** (extra calls
weighted at OLD vs mixed rate); they are not interchangeable and neither is a unique attribution —
benchmark-comparison.json records both, with the definition used in §2/§3 of that file.

## 11. Findings

### F-FOR-01 — Failed provider calls are dropped from call records and aggregates
- **Class:** CONFIRMED (artifact + code) · **Severity:** High (comparability)
- **Evidence:** OLD `LONG-01/record/events.jsonl` 2×`model.failed`, `LONG-02/...` 1×; CUR `LONG-02` 1×;
  each payload has `error_code=model_error, usage_complete=false, usage_source=unknown`, no usage;
  attempts=1, `retried_from` never set. `calls.jsonl` has no rows for those turns; aggregates 114/121.
- **Mechanism:** `model.failed` is emitted by the runtime and the case continues/fails; the benchmark
  aggregation only iterates persisted call records. No retry logic exists in the live gateway path.
- **Cache impact:** unmeasured (failed requests were billed by the provider but their tokens are not
  recorded anywhere); Δmiss comparisons inherit an unknown offset.
- **Not proven:** provider token cost of failed calls; whether failures are model-side (429/5xx) or
  request-side — only `model_error` is persisted.

### F-FOR-02 — Warmup accounting and warmup failures
- **Class:** CONFIRMED · **Severity:** Medium
- **Evidence:** 50 recorded warmup calls/run; 3 failed warmup dispatches/run (`LONG-01`, `LONG-02`,
  `COLLECTION-02`) → actual warmup requests 53; `context-report.json` `request_params.stages.warmup_calls
  = 50`; long cases have no warmup `calls.jsonl` in either run; LONG-01/LONG-02 warmup fail with the
  same `messages_hash` in both runs, yet the same LONG-01 request succeeds later as measurement turn 0.
- **Mechanism:** `_execute_warmup` (context_runner.py:1457-1544) breaks on the first exception and
  records only successes; failures surface as `model.failed` with `error_code=model_error` and no
  provider error text; the runner reports recorded-count not dispatched-count.
- **Cache impact:** long cases were never cache-warmed; per-case warmup semantics are not uniform.
- **Not proven:** root cause of the deterministic-looking failure (only error code persisted).

### F-FOR-03 — Old baseline manifest provenance is wrong (dataset model copied, not observed)
- **Class:** CONFIRMED (wrong metadata) / SUSPECTED (exact old code) · **Severity:** High
- **Evidence:** `baselines/ba20b33…/manifest.json:comparison.harness.model_id=scripted-v2,
  provider_id=benchmark.scripted`, no provider_source; its own calls say deepseek-chat/deepseek;
  `git log -S provider_source` → only `da5514c`, descendant of old run commit `ab2a1977`; file absent
  at `ab2a1977` (`git show` exit 128; it is in that run's dirty_paths). Current gate compatibility FAIL.
- **Mechanism:** `build_baseline_manifest` copies `run_manifest.harness` verbatim
  (`baselines.py:291-365`); the OLD run's runner (pre-`da5514c`) wrote dataset model metadata into the
  harness block for live runs; `compare_baseline` treats the differing harness fields as incompatibility
  (`baselines.py:776-817`; `context_cli.py:1160-1232`).
- **Cache impact:** none on measured tokens (same provider/model in calls, static prompt identity
  verified), but the comparison cannot be formally certified and the report overclaims provenance.
- **Not proven:** exact old runner source (untracked at the recorded commit; unrecoverable) — the
  "copied dataset model" mechanism is inferred from artifact values + commit chronology.

### F-FOR-04 — "Compaction call" counts measure actions, not projection rewrites
- **Class:** CONFIRMED · **Severity:** Medium
- **Evidence:** OLD 2/114 flagged vs CUR 33/121 (compaction_count>0), but digest-derived categories
  show OLD 37 and CUR 65 history-projection rewrites, and OLD 28 calls "no compaction" while silently
  capping history to 2 messages; LONG-01 CUR has 29 events carrying 58 actions ("2 per turn" is
  actions, not events). `engine.py:6529/6544`; group tables reproduce exactly.
- **Mechanism:** `compaction_count`=len(truncation_actions); events are one per call; the OLD builder
  capped long-case history without producing truncation events.
- **Cache impact:** the 57.93 %→56.48 % flagged-group change compares different populations; the
  unflagged group is the stable one (65.33 %→65.41 %).
- **Not proven:** none — arithmetic is exact; interpretation is the issue.

### F-FOR-05 — LONG-01: repeated extractive rewrite, not one-time compaction; read unchanged
- **Class:** CONFIRMED (measurement) + PROVIDER UNKNOWN (cache keying) · **Severity:** Medium
- **Evidence:** 29/30 cur calls cc=2, one `extractive-v1` event per call, est_before 1,022→15,149,
  est_after 907–927, actual input 610–625; history component shas change every turn;
  context-diff stable_prefix_length 1 vs old 2–3; read constant 384; Δmiss +996 = 444 cur-only + 552
  matched (extra assistant snip from turn 1).
- **Mechanism:** same two history components are re-projected every turn; the static head
  (system/instruction/tools) is byte-identical and remains the cached 384-token prefix.
- **Cache impact:** measured +996 (records of successful calls; failed-turn misses unobservable);
  the rewritten history adds miss tokens, the cached head is unchanged.
- **Not proven:** provider internal cache order/granularity (PROVIDER UNKNOWN); exact pre-P5 builder
  history-cap rule (old code unrecoverable; window config concern belongs to Audit-01/05).

### F-FOR-06 — LONG-02: +1,830 fully decomposed; 1,035 = retention persistence + failure asymmetry
- **Class:** CONFIRMED (arithmetic + component data) / estimate (growth trigger) · **Severity:** Medium
- **Evidence:** §7 table; 795 = turns 3–5; matched other turns +949; cur-only turn 18 +296; old-only
  turn 0 −210; CUR t6–17 keep 3 history components vs OLD 2 (+73/turn ≈ +876); CUR t3–5 collapse
  events est 1,660/2,166/2,672 → 1,286/1,389/1,465.
- **Mechanism:** current projection retains a collapsed-history remnant after its compaction burst;
  failures change which turns are recorded (OLD turn 18 residue; CUR turn 0).
- **Cache impact:** measured Δmiss +1,830; no unexplained residual.
- **Not proven:** exact budget/trigger arithmetic that allows the 3–5 growth (Audit-05); the counterfactual
  miss of failed turns.

### F-FOR-07 — REC-01: projection at c3 cuts the reusable prefix (read 896→512), tool content differs
- **Class:** CONFIRMED · **Severity:** Low
- **Evidence:** §8 table; cpB/cpT 3,443 B/860 → 692 B/173 at c3; OLD c2 had 1-action event, CUR c2 none;
  tool result sizes differ (1,945+2,789 vs 2,795+194 B); assertions pass both.
- **Mechanism:** earlier collapse in CUR c3 rewrites prompt content that OLD c3 still shared; extra
  tool content at c2 raises miss; net +402.
- **Cache impact:** measured; cost +402 miss (+12 %).

### F-FOR-08 — TOOL-02: trajectory-driven extra tool rounds (+1,090), metric illusion
- **Class:** CONFIRMED · **Severity:** Low
- **Evidence:** §9; 2 vs 4 calls; 2 vs 6 tool intents; extra miss 568+522; matched +8; hit 54.34 %→67.48 %
  while miss 753→1,851.
- **Mechanism:** live model chose two more tool rounds; context architecture unchanged (no compaction,
  same tool defs); hit ratio rises mechanically with prompt inflation.
- **Cache impact:** measured; demonstrates ratio-only gating flaw.

### F-FOR-09 — Gate metric `cache_hit_drop` is anti-regression only and can be gamed/confounded
- **Class:** BENCHMARK LIMITATION · **Severity:** Medium
**Evidence:** `gate.json` thresholds `max_cache_hit_drop 0.05`, `max_input_token_growth 0.25`; hit rate
is Σread/Σinput; TOOL-02-style call inflation raises the ratio while increasing absolute miss; no
repeat/repeat-variance, no total-miss, no cost, no per-case criteria (`context_cli.py:1160-1232`).
- **Mechanism:** ratio metric + lenient thresholds; gate compares single runs.
- **Cache impact:** cannot detect regressions hidden by volume changes; cannot certify improvement.

### F-FOR-10 — Two percentile conventions for the same latency metric
- **Class:** CONFIRMED · **Severity:** Low
- **Evidence:** `context_runner.py:900-905` (round(f*(n-1))) → 1403/2624; `baselines.py:523-530`
  (rank=round(p/100*n+0.5)) → 1408/2675; gate prints baseline 1408/2675, run report 1403/2624.
- **Mechanism:** different nearest-rank definitions; p95 especially sensitive.
- **Cache impact:** none; reporting comparability risk.

### F-FOR-11 — Baseline metadata/model provenance check is a hard gate but reports no remediation
- **Class:** BENCHMARK LIMITATION · **Severity:** Medium
- **Evidence:** gate compatibility FAIL with 3 metadata differences; threshold PASS otherwise; no
  "re-publish baseline" path in the report; untracked baselines can drift silently.
- **Mechanism:** `compare_baseline` rejects any harness-field difference; the only fix is baseline
  republish, which is out of audit scope.
- **Cache impact:** formal comparison invalid until fixed.

### F-FOR-12 — Published comparison is a run-vs-run copy, not an independent measurement
- **Class:** CONFIRMED · **Severity:** Low (methodology note)
- **Evidence:** both live baseline dirs byte-identical to the audited runs; OLD baseline re-materialized
  2026-12-10 17:22 (after the CUR run), generated_at 2026-12-07.
- **Mechanism:** `baselines.py` copies call records + context report into the baseline dir.
- **Cache impact:** none numerically; but "baseline vs current" is by construction the two runs.

## 12. Evidence gaps / not verified

1. Provider-internal cache keying, block granularity and eviction are unobservable; all claims about
   "why read stayed 384" are limited to client-visible evidence (PROVIDER UNKNOWN).
2. Tokens/cost of failed provider calls (no usage persisted) — cannot quantify the unmeasured offset.
3. Exact OLD architecture source: the old run's benchmark/context code was untracked and dirty at
   `ab2a1977`; `git show` cannot recover it. Architectural statements about the OLD run rest on
   recorded artifacts only (F-FOR-03 mechanism marked SUSPECTED).
4. Provider-side cache warmth differs by day/time; both runs were sequential single repeats — no
   variance estimate, no A/B on identical trajectories.
5. `context-diff.json` covers cross-Run turn pairs only; within-Run tool-loop prefix changes are not in
   the diff (derived here from `calls.jsonl` digest/prefix fields instead).
6. No report claim about absolute latency/throughput is asserted here beyond recorded aggregates;
   latency differences (§2) are dominated by run conditions/model latency, not context layout.
