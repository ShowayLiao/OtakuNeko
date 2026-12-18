# 11 — Proposed Implementation Plan CCO-P1…P7 (CCO-P0 output)

Constraints inherited from the task and re-stated for every item: no production behaviour change in this audit; no contract `Accepted` state change; no dataset/baseline rewrite; no new service/DB/parallel Journal; no paid model call without explicit authorization; no cache improvement bought by padding static prompt or weakening context correctness; existing contract compatibility (9 positions, class+rule protection, deterministic order, journal recoverability, mailbox slot) must hold.

Ordering principle: **measurement before optimisation** (P1), then cheap/independently-shippable prefix fixes (P2, P3), then the high-value structural change (P4), then gates/observability (P5, P6), then protocol/diagnostic completion (P7). Each phase must land with its own offline tests; live validation only where free/authorized.

## Dependency graph

```text
P1 cache-v3 fixed-trajectory harness ──┬─► P2 append/identity ──► P4 projection reuse ──► P5 compaction gating
                                        ├─► P3 memory refresh ────────────────────────────┘
                                        └─► P7 adapter/diagnostics ──► P6 fingerprint/gate
(no phase requires P0 production change; P2/P3 are independent; P4 needs P2 to define stable order; P5 needs P4)
```

---

## CCO-P1 — Fixed-trajectory measurement harness (cache-v3) and accounting fixes

- **Findings:** F-BEN-01…12, F-FOR-01/03, 06 §8; audit §"benchmark cannot isolate architecture".
- **Why:** every later claim ("this change improves cache") is unfalsifiable today: warmup boundary differs per case, failed calls are invisible, history is not replayable, aggregates mix levels.
- **Modules (offline harness only):** `backend/benchmark/context_runner.py` (warmup/measurement split, accounting), `backend/benchmark/datasets.py` + new `datasets/cache-v3.json` + `suites/cache-v3/`, new `backend/benchmark/trajectory.py` (record/replay), `backend/benchmark/baselines.py` (`_observed_provider` backfill + provenance), `backend/benchmark/reporting/call_records.py` (projection-aware metrics), `backend/scripts/batches.json` registration.
- **What it measures:** fixed trajectories (user turns, recorded model responses, tool results, memory/hook fixtures, budget states) replayed **through the real production ContextBuilder + adapter**, so context-architecture changes are isolated from sampling; plus optional live capture to refresh trajectories.
- **Not in scope:** no change to cache-v2 datasets/baselines; cache-v3 is additive.
- **Expected benefit:** enables bounded measurement of R1–R5; no cache improvement by itself.
- **Risk:** trajectory recorder must exclude secrets/reasoning (existing redaction rules); replay must be honest about "reconstructed request" (07 §3.3).
- **Tests:** unit (recorder/replayer determinism, warmup boundary, failed-call inclusion), golden digest checks that replay == recorded payload for unchanged code, divergence report when code changes.
- **Acceptance:** (a) replay of an unchanged trajectory reproduces call records byte-identically except volatile fields; (b) changed builder produces a recorded diff with first-changed-component/message; (c) per-case warmup and measurement separated and failures counted; (d) no paid call required for replay.
- **Prereq:** user authorization for one live capture run (trajectory seeding) — optional; can start from recorded live calls where trajectories are reconstructible.

## CCO-P2 — True incremental append and stable contribution identity

- **Findings:** F-APP-01/02/04/06/07, F-ADP-08, F-EXT-02; R2; probes in `03 §recon`.
- **Why:** the builder's `dynamic.append` is a label; new tool results are inserted before memory/fragment/control blocks, and a later contribution with smaller `order` jumps before existing content. Already-injected content must keep its position and identity.
- **Modules:** `backend/src/harness_core/context/builder.py` (placement plan/`_plan`, sort application at 944-954/971), `backend/src/harness_core/contracts/context.py` (block/semantic ids — additive), maybe `context/provenance.py`.
- **Design (minimal):** compute dynamic blocks as an ordered log: snapshot N+1 = first N blocks (unchanged ids+content) + appended suffix; placement rule = tail for `dynamic.append`; `(order, source_id)` evaluated **once at contribution time** (freeze sort keys for the run); stable identity from (source_kind, source_ref_id, semantic_key, content_sha256), not ordinal; warn (not silently move) when a new contribution would precede existing content; keep static/semi protection untouched (class+rule, F-EXT-04).
- **Contract impact:** additive semantics only — `APPEND` metadata finally means what it says; registered positions remain selectable (no forced tail for legal static/semi points).
- **Expected benefit:** removes R2 latent prefix breaks in production paths (0 active components in cache-v2 ⇒ **no measured benefit in the current benchmark**; must be validated by cache-v3 with memory/hook fixtures). Prevention class fix.
- **Risk:** placement change could alter prompt quality for injection-point-sensitive content; mitigate with contract tests and a review of each injection point; never move static/semi blocks.
- **Tests:** deterministic 12-step fixture from `03`; assert no existing block id/content moves; assert illegal tail order is prevented; golden snapshot order.
- **Acceptance:** existing block order prefix is a strict prefix of next snapshot (outside compaction); `existing_component_moved_count == 0` on the fixed fixture; contract tests pass; no change to 9-position availability.

## CCO-P3 — Memory / Provider refresh policy (run freeze, version check, dedupe)

- **Findings:** F-MEM-01…08; R3; probes `04 §S1–S7`.
- **Why:** the MemoryReader is queried every model call; identical output is harmless (identity stable) but DB/order/expiry changes rewrite the tail, and provider failures degrade silently.
- **Modules:** `backend/src/harness_core/context/providers/memory.py` (or memory provider adapter), `context/builder.py` (optional-source handling), `harness_host/composition.py` (policy wiring), portal `MemoryReader` unchanged.
- **Design:** (a) per-Run freeze of fetched candidates (cache by query key + run/session snapshot); (b) explicit refresh triggers: user turn boundary, declared version/invalidations, budget-driven re-query only on request; (c) content-hash dedupe of repeated candidates/contributions; (d) preserve first injection position; (e) optional-source loss must produce a durable warning, not silent removal; (f) document that identical output ≠ invalidation.
- **Contract impact:** additive (Memory contract already Query-first); no new persistent store — freeze state is per-run in-memory + journal event if needed for recovery.
- **Expected benefit:** removes per-call tail churn risk in memory-enabled production; measurable only with cache-v3 memory fixtures.
- **Risk:** stale memory within a long run — mitigate with explicit turn-boundary/version refresh and documented semantics; never freeze across a user turn.
- **Tests:** the six fixed provider probes already built (`04`): same content / reordered / added / updated / removed / empty / failed; assert prefix stability unless declared refresh.
- **Acceptance:** for a run with unchanged provider output, snapshot components identical across calls; order changes only at declared refresh; optional loss yields warning event.

## CCO-P4 — Durable effective history projection (Mode B) with rewrite gating

- **Findings:** F-CMP-01…05/09/12, F3/F8/P3, R4; replica in `05 §3`.
- **Why:** every call re-reads raw history, re-derives L1–L3, and silently re-trims; LONG-01 rewrites message 1 on 29/30 calls. A durable "effective projection" (representation + covered originals + hash + source versions) built once and reused until budget/consistency requires a rewrite turns N rewrites into one per budget transition (LONG-02 proves the behaviour is possible and effective).
- **Modules:** `backend/src/harness_core/context/builder.py` (build input/output seam), `backend/src/harness_core/runtime/engine.py` (journal commit of projection events at 6499/6535-6546, history restore 7073-7157), `backend/src/harness_core/contracts/compaction.py` (projection artifact schema — additive), `backend/src/harness_core/lifecycle/registry.py` only if a lifecycle state is needed.
- **Design:** builder accepts optional `previous_effective_projection` (periodic/durable); projection = ordered component list with hashes + covered raw-ref ids + excluded-ref ids + representation (snips/collapse/summary) + source versions; rewrite conditions: fits() false after incremental append, source-version change of pinned inputs, explicit completion/compaction trigger; once rewritten, subsequent calls reuse it verbatim (only append new messages); store one projection journal event per rewrite (not per call), keep redaction rules; baseline_version includes projection hash (see P6).
- **Contract impact:** additive field/event; must not change Accepted contract semantics — §9/§17 say history representation is implementation detail but committed snapshot immutability must hold; recommend a short ADR-0038 amendment note (projection artifact + reuse) since this makes compaction a persisted, reused product (task explicitly asks for this direction).
- **Expected benefit:** LONG-01-class: rewrites 29→~1 per budget state change; expected provider read to rise from 384 toward the stable model-visible prefix (~900 tokens observed) **only after measurement**; LONG-02 class: already stable — no regression.
- **Risk:** stale projection after history edits/retries; needs rebuild triggers + integrity checks (digest of covered refs); crash recovery must rebuild from journal; never keep full old body alongside (forbidden).
- **Tests:** replicate LONG-01 (`probe-long01-replica.py`): assert one rewrite then N stable calls; LONG-02 fixture asserts 3 rewrites total (or fewer) and stable afterwards; crash/retry rebuild test; property: projection covers exactly the refs it claims.
- **Acceptance:** fixed long-run probe: effective projection changes ≤2 times over 30 appended turns with stable () ; every call's snapshot is previous snapshot + appended suffix; recovery from journal reconstructs identical projection; no full-body retention.

## CCO-P5 — Cache-aware compaction gating (trigger/target/min-gain/bounded)

- **Findings:** F-CMP-05/08/10/12/13, R4/R5; `05 §1.2`.
- **Why:** triggers/targets exist but budgets only feed pressure; no projection-level min-gain, no per-session cap, no-op rewrites are recorded as compactions, and counters mislead.
- **Modules:** `backend/src/harness_core/context/compaction.py` + `budget.py` + `builder.py` + `engine.py` counters.
- **Design:** explicit `should_rewrite` decision: rewrite only if projected saving ≥ min_gain (tokens) **or** pressure ≥ target; cap per-session rewrites (bounded, e.g. ≤N per 100 calls) with an event; emit a distinct event when evaluation happened but no rewrite (`compaction_evaluated`, no-op) and exclude it from `compaction_count`; estimate with one estimator labelled `chars-calibrated-v2` across levels (F-CMP-13).
- **Contract impact:** additive event kinds; counter semantics documented (action vs event).
- **Expected benefit:** fewer no-op/rewrite records (LONG-01's 29 flagged calls become e.g. ≤2 rewrite + evaluated-no-op signals), better cache continuity; measurable via P1 metrics.
- **Risk:** over-conservative gating could exceed token budget — rewrite must still fire when hard budget requires (fits()); only saving-gain path gated.
- **Tests:** probe B/C (tight windows) still produce rewrite when required; no-op evaluation path produces no content change; counter equality tests.
- **Acceptance:** no call has projection change with saving < min_gain unless context over budget; `compaction_count` documented/included-event semantics match.

## CCO-P6 — Cache fingerprint, gate and monitoring criteria

- **Findings:** F-CMP-08, F-ADP-09, F-BEN-05, 06 §7; R5.
- **Why:** `baseline_version` ignores history; `stable_prefix_length` is normalized component metric; gate passes the observed regression and cannot see projection churn.
- **Modules:** `backend/src/harness_core/runtime/engine.py:7003-7054`, `backend/benchmark/reporting/call_records.py`, `backend/benchmark/context_diff.py`, `backend/benchmark/baselines.py`, gate config `benchmarks/cache-v2/gate.json` (additive thresholds only, no dataset change).
- **Design:** fingerprint = static sources + effective-history-projection hash + tool schemas + policy versions, with `baseline_change_reason` breakdown; wire-level prefix diagnostics (byte LCP with offsets and component ids, marked RECONSTRUCTED); gate adds: projection-rewrite count/rate, matched-call prefix-stability, cache-hit-rate floor alone not sufficient (add miss-token and total-cost guardrails for anti-regression, still anti-regression not optimization).
- **Expected benefit:** makes R4/R5 observable; prevents silent re-introduction.
- **Risk:** gate tightening may flag legitimate trajectory variation — use fixed-trajectory metrics for pass/fail, live only for trend.
- **Tests:** unit for fingerprint composition; golden gate run on existing cache-v2 vs recorded baseline (must reproduce current verdicts); no-mutation test for baseline files.
- **Acceptance:** projection change appears in `baseline_change_reason` and in diff; gate reports projection-rewrite metrics; existing baseline verdicts unchanged.

## CCO-P7 — Adapter / provider protocol and diagnostic completion

- **Findings:** F-ADP-02/04/05/09/10/11, F-CMP-14, 07 §3.4.
- **Why:** mid-sequence SYSTEM unmerged, reasoning ids future prefix risk, dead `prompt_cache_key`, diagnostics normalized not byte, wire body reconstructed.
- **Modules:** `backend/src/harness_adapters/model/chat_completions.py` (merge policy option, diagnostics), maybe continuation replay gating; no provider-specific cache feature invented.
- **Design:** documented merge policy for mid-sequence SYSTEM (default keep, opt-in merge); prefix diagnostics = byte LCP over **rendered canonical JSON** with message index/offset, exclude-nothing, labelled estimator; keep `request_sha256` as anchor; remove dead cache-key code or mark unsupported; add a "wire vs snapshot" test hook for continuation replay (F-CMP-14).
- **Expected benefit:** accurate evidence + eliminates future reasoning prefix hazards; no direct cache gain in current workload (continuations empty).
- **Risk:** merge policy could change wire bytes for existing accepted runs → default must preserve current bytes; diagnostics-only changes must not affect payload.
- **Tests:** golden payload snapshots unchanged by default; byte-LCP unit tests; F-CMP-14 synthetic continuation test documents the divergence.
- **Acceptance:** default payloads byte-identical to HEAD; diagnostics labelled byte-level; documented `prompt_cache_key` status.

---

## Acceptance gate for the next phase

1. P1 harness green offline; unchanged-code replay byte-identical (except volatile).
2. P2/P3/P4/P5 unit+contract tests pass; `10`'s fixed probe suite (03 fixture, 04 provider probes, 05 LONG-01/02 replicas) is the regression oracle.
3. No contract Accepted-state edit; any semantic change lands as a short ADR-0038 amendment note reviewed separately.
4. `git status` shows no production code/baseline/dataset change for CCO-P0; subsequent phases each keep diffs isolated and documented.

## What this plan does not propose

- No static-prompt padding, no permanent full-body retention next to compactions (explicitly forbidden by the task), no drop of safety/correctness constraints, no new Context Service/DB/parallel Journal, no Inspector UI, no Mailbox/Team/Workflow implementation, no cache-key feature invented for DeepSeek, no baseline republish.

## Expected outcome if phases land in order

P1 makes gains measurable. P2+P3 remove per-step tail churn in production paths (small today because inactive in cache-v2). P4 is the lever that can convert LONG-01-class repeated rewriting into one rewrite per budget transition (LONG-02 is the existing proof of stable reuse). P5+P6 keep it from regressing and make it observable. P7 closes the evidence gaps. Only after P1+P4 should a live comparison be published — and claimed gains must be reported with the `PROVIDER UNKNOWN` limits and matched-workload caveats stated in `00 §5` and `06 §5`.
