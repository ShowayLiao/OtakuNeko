# 10 — Consolidated Findings, Classification and Priorities (CCO-P0)

Finding IDs are kept per source document (no re-numbering): `01`/`02` use local `P*`/`F*`, `03` `F-APP-*`, `04` `F-MEM-*`, `05` `F-CMP-*`, `06` `F-FOR-*`, `07` `F-ADP-*`, `08` `F-BEN-*`, `09` `F-EXT-*`. Every row below was re-derived from source and/or live records during this audit; nothing is inherited from the pre-existing comparison report without independent check.

## 1. Root-cause clusters (deduplicated)

| # | Mechanism (confirmed) | Findings | Cache effect (measured / bounded) |
|---|---|---|---|
| R1 | **Per-call re-assembly from raw inputs** — full history read, re-plan, fresh snapshot each call | 01 P1/P2; 02 F1/F2; 05 F-CMP-01/02 | Append-only *inputs* permit reuse, but nothing is reused; worst case LONG-01 (30/30 distinct snapshots) |
| R2 | **Tail re-placement instead of tail append** — new tool results inserted before memory/fragment/control blocks; batch-scoped `(order,source_id)` re-sort | 03 F-APP-01/02/04/06; 07 F-ADP-08; 09 F-EXT-02 | Moves already-injected content; Mode A tail. In cache-v2 no memory/fragment components are active (0/121), so R2 is a *latent* prefix-breaker for production |
| R3 | **Per-call dynamic fetch** — MemoryReader/hook reads not run-frozen; no version check/dedupe; silent optional-source loss | 04 F-MEM-01/02/03/04/05 | Same content ⇒ stable identity when the same source set/order returns (3-turn probe); DB order + expiry can rewrite the tail |
| R4 | **History projection re-derived and re-compacted** — no effective projection reuse, no consumed marker, no projection version; trim range drifts; L4 unreachable in single-call runs | 01 P3/P4; 02 F3/F4/F8; 05 F-CMP-01…05/09/10/12; 06 §4 | LONG-01: 29/30 calls snip, first change at message 1, read stuck at 384 → +996 miss vs old; LONG-02: 3 rewrites (795 miss) then stable reuse |
| R5 | **Cache fingerprint / counters blind to history** — `baseline_version` covers static sources only; `compaction_count` counts actions not events; diagnostics measure normalized views | 05 F-CMP-08/10; 06 §7; 07 F-ADP-09/11 | Any future cache regression in history/compaction is invisible to gate/monitor; evidence labels "prefix stable" where wire changed |

## 2. Consolidated register (by severity, then priority)

### Critical (correctness / recovery / safety)

| ID | Finding | Evidence anchor |
|---|---|---|
| (none in the *cache-churn* set) | 05 F-CMP-15 is a contract-representability gap, not a safety defect; audit found no cache-driven correctness/security defects | — |

### High

| ID | Finding | Source |
|---|---|---|
| F-APP-01 | Tool results inserted before Memory/Fragment → unchanged tail shifts (Mode A tail) | 03 |
| F-APP-04 | Batch-scoped `(order,source_id)` sort re-applied each build; later lower-order contribution inserts before existing content | 03; 09 F-EXT-02 |
| F1/F2 (02), P1 (01) | Static prefix truly frozen (EXPECTED); **no incremental assembly** — full re-projection per call | 01 P1/P2; 02 F1/F2 |
| F3 (02), P3 (01) | Compaction re-projection breaks provider prefix; LONG-01 29/29 REWRITE, median wire retention 0.1674 | 01; 02; 05 |
| F-CMP-01 | Mode A: L1–L3 re-derived from full raw history every call; no projection reuse input | 05 |
| F-CMP-02 | No persisted/reusable effective projection; retry/crash rebuild from raw | 05 |
| F-CMP-03 | Same raw content repeatedly compacted; no consumed marker (LONG-01 29/30) | 05 |
| F-CMP-04 | Trim range drifts per step; first changed wire message index 1 (257-byte common prefix) | 05 |
| F-CMP-06 | L4 unreachable for single-call runs (`model_calls<=0`); 0 L4 events in 53 live turns | 05 |
| F-CMP-07 | L4 replacement not durable across turns; next turn re-reads raw transcript | 05 |
| F-FOR-01 | Failed/lost model calls excluded from records/aggregates; no per-attempt cost | 06/08 |
| F-FOR-03 | Old baseline manifest copies dataset fixture model (`scripted-v2`/`benchmark.scripted`) → gate `compatible:false` (metadata bug; calls are live deepseek) | 06/08 F-BEN-10 |

### Medium

| ID | Finding | Source |
|---|---|---|
| F-APP-02 | `ContextUpdatePolicy.APPEND` metadata ≠ append-only behavior | 03 |
| F-APP-03 | Assistant tool-call message invisible in non-reasoning mode / empty placeholder | 03 |
| F-APP-06 | Deterministic ≠ incrementally stable (bigger input shifts tail) | 03 |
| F-MEM-01 | MemoryReader queried per model call; no run freeze/cache | 04 |
| F-MEM-02 | No content-hash dedupe across calls/contributions | 04 |
| F-MEM-03 | Optional source loss silently removes fragments + control channel | 04 |
| F-MEM-04 | Query order is DB order, not relevance; hint always None | 04 |
| F-CMP-05 | Silent exclusion is the terminal state; no artifact of what was dropped | 05 |
| F-CMP-08 | `baseline_version` blind to compaction; `change_reason` empty | 05 |
| F-CMP-09 | Compaction artifact id per trigger fact; no projection version/hash | 05 |
| F-CMP-10 | `compaction_count` = action count, not event count (2 vs 1) | 05 |
| F-CMP-11 | Original-index retention not persisted/consumed; no expand API from builder artifacts | 05 |
| F-CMP-12 | Repeat protection local only; no per-session L1–L3 cap | 05 |
| F-ADP-02 | Mid-sequence SYSTEM not merged (legal positions can place SYSTEM after user content) | 07 |
| F-ADP-05 | Reasoning replay adds prefix-sensitive ids when enabled | 07 |
| F-ADP-10 | `prompt_cache_key` dead code; DeepSeek cache automatic/server-managed | 07 |
| F-BEN-01 | Warmup boundary not enforced per case; warmup failures uncounted (3 cases never warmed old) | 08 |
| F-BEN-03 | Mixed single/multi-turn, one Run per turn → no turn-level attribution | 08 |
| F-BEN-04 | Replay is payload replay; cannot A/B changed architecture | 08 |
| F-BEN-05 | Gate anti-regression only; passes observed −1.71pp regression | 08 |
| F-BEN-07 | Output-limit inconsistency (64/256 recorded vs 128 gate assumption) | 08 |
| F-BEN-08 | Case-level vs call-level aggregates easy to confuse (latency 7725 vs 1403) | 08/06 |
| F-BEN-09 | Coverage gaps for the failure modes under audit | 08 |
| F-BEN-11 | Replay/record drops failed calls; fakes provider capabilities | 08 |
| F-BEN-12 | Compaction cost recorded but not aggregated/gated | 08 |
| F-EXT-07 | Mailbox reservation unexercised (must stay carved out) | 09 |
| 02 F5 | Memory/fragments/controls/hooks inactive in cache-v2 (0/121) → their cost unmeasured | 02 |

### Low / INFO

| ID | Finding | Source |
|---|---|---|
| F-APP-05 | Same-source multi-contributions not deduped | 03 |
| F-APP-07 | Ordinary dynamic blocks export no block id/type/point | 03 |
| F-MEM-06 | Identity stable at ref/content level, positional at prompt | 04 |
| F-MEM-07 | Pause/resume/retry refetch; identical output ≠ invalidation | 04 |
| F-MEM-08 | Fail-closed hard errors vs degrade-and-warn optional | 04 |
| F-CMP-13 | Estimator inconsistency (calibrated vs chars/2) — numbers not comparable across levels | 05 |
| F-CMP-15 | Tool-history scenarios not representable by design (E/F probes) | 05 |
| F-ADP-01/06/07/11 | Deterministic payload, tool naming, params, request_hash is adapter projection | 07 |
| F-BEN-06/10 | No repeat variance; baseline publish copies metadata, untracked baselines | 08 |
| F-EXT-01/03/05/06/08/09 | Position model honored; REMOVE/REPLACE not projected; component-scoped hooks; immutable registry; derivable cache state; positions never rendered | 09 |
| 01 P5/P6/P8/P9 | Tail-position dynamic injections (inactive); small per-step re-fetch surface; failed calls events-only; cross-turn ownership of growth | 01 |

### SUSPECTED (insufficient evidence — must not be reported as defects)

| ID | Status | What would settle it |
|---|---|---|
| F-MEM-05 | SUSPECTED — tool-result projection + provider fragment double injection | memory-enabled live/replay run with both sources |
| F-CMP-14 | SUSPECTED/PROVIDER — continuation replay can put original assistant text on wire while snapshot counts snip | wire-vs-snapshot diff on a call with non-empty `continuations` (none in live set) |
| LONG-02 turn-6 shrink | SUSPECTED anomaly (retry artifacts? history reader) | deterministic replay of LONG-02 raw turns with failure trace |
| 02 F8 / 01 P7 | SUSPECTED — REC-01 within-run rewrite (retention 0.078) | trace-recording of REC-01 run (not persisted) |
| Provider side | PROVIDER UNKNOWN — cache block granularity, retention, eviction, cross-run/session reuse | supplier documentation + controlled probes |

### EXPECTED / NOT REPRODUCED (not defects)

- Static instruction and tool baseline genuinely frozen in a run and across runs (`F-APP-08`, 02 F1): the only cached region in long cases.
- Tail-position dynamic control blocks are prefix-safe but never cacheable (by design).
- Identical provider output with stable (ref, content) identity produces an identical prefix (04 probe).
- Latency definition differences (call vs case percentile) are measurement choices, not performance regressions (06 §3).
- No `NOT REPRODUCED` defects to report: one candidate suspicion (REC-01 attribution as "compaction") was partially reproduced — it is a compaction-rewrite effect, see 06.

## 3. Distribution

Machine-readable register: `artifacts/findings.json` (93 rows; generated by `gen_findings.py`, digest recorded at generation).

| Class | Count | Note |
|---|---:|---|
| CONFIRMED | 58 | source-traced and/or record-verified; includes High 21, Medium 36 |
| EXPECTED | 14 | normal behaviour confirmed, not defects |
| SUSPECTED | 5 | each with a stated settlement path |
| NOT IMPLEMENTED | 4 | projection reuse seam, projection version, race-free cache-aware gate, benchmark history-replay |
| BENCHMARK LIMITATION | 11 | F-BEN/F-FOR rows with test-methodology cause |
| PROVIDER UNKNOWN | 1 (+ scope notes) | cache accounting/quantization/retention/eviction |
| REPRODUCED (deterministic probes) | 7 clusters | append-tail shift, rotation replica, memory identity/dedupe, payload determinism, freezes |
| NOT REPRODUCED | 0 | no failed reproductions to report |

Severity of the register: High 21 · Medium 36 · Low 16 · Adapter/extension scale P1 4 · P2 7 · Info 9 (docs 07/09 use a local P1/P2/Info scale; the two scales are not mixed when reporting).

## 4. Where the measured 12.94% miss increase comes from (independent recomputation)

Sum of re-paired per-case deltas (`06 §5`, `artifacts/per-call-diff.jsonl`): +3,884 tokens total.

| Component | Tokens | Evidence |
|---|---:|---|
| LONG-02 required projection rewrites (3 calls) | +795 | 771/875/970 vs 607; compaction events 2/3/4 |
| Matched-call growth (one extra retained history component) | +949 | 380 matched calls, median +73/turn |
| New-side-only measurement turns (LONG-01 t0/t9) | +444 | warmup failure leaves turn without comparison |
| New-only turn (LONG-02 t18) | +296 | measured but old turn 18 measured only 1 call |
| Old-only turn (LONG-02 t0) | −210 | old measured it; new failed |
| Cache-identical / append / mutate tails | +1,400 | trajectory & content change, not architecture |
| Matched representatives residual | −690 | aligned ±15 tokens; client estimate overstates provider input ~45–50% |
| **Attributed** | **≈ +3,884** | no large residual |

LONG-01 decomposition: +996 = +444 new-only turns + 444 matched growth (2 extra components) + ~108 rounding; provider read stays 384 because the byte-identical static head is the only cached block.

## 5. Answers to the 12 acceptance questions

1. **Incremental assembly?** No — full re-projection per call (01 P1/P2, 02 F2). 2. **Injected dynamic info keeps position?** No for tool-result-before-tail (F-APP-01; legal positions may be forced to append instead); yes for static head. 3. **Static/Semi-static stable?** Static byte-identical (93c684c5…, tools c43744dd…); semi-static history re-selected per call (C10, retention 0.167 in LONG-01). 4. **Every step refetch memory/fragments?** Yes (F-MEM-01), with stable identity when output identical. 5. **Compaction projection reused?** No for L1–L3 (F-CMP-01/02); L4 reusable at app layer, unreachable per single-call run. 6. **Why LONG-02 input/miss up?** 795 rewrites + 949 extra history component + 296 new-only turn − 210 old-only + ≈0 rounding = 1,830 (hit rate ratio-inflated by 1 fewer warmup-side call). 7. **Why 29/30 compaction events in LONG-01?** Mode A + 1024 window: every call must snip; projection never stabilises (05 §4). 8. **Adapter keeps prefix?** Static yes; normalized diagnostics overstate, mid-sequence SYSTEM unmerged, prompt_cache_key unused (07). 9. **Benchmark separates architecture from sampling?** No (F-BEN-03/04; payload replay ≠ history replay). 10. **Confirmed vs provider-dependent?** See §2. 11. **What helps cache rather than vocabulary?** §6 ordering. 12. **Execution order?** `11 §order`.

## 6. Risk-ranked optimization list (maps to `11`)

| Priority | Item | Expected benefit | Risk |
|---|---|---|---|
| P0-M (measurement) | cache-v3 fixed-trajectory history replay + warmup/failure accounting + projection-aware prefix metrics | makes any later claim falsifiable | medium (harness work only) |
| P0 | Tail-only append placement + freeze sort keys during a run; stable contribution identity/dedupe | eliminates R2 tail shifts (production paths today inactive in cache-v2 ⇒ low measured benefit now, high prevention value) | low |
| P1 | History projection durability (Mode B): effective projection artifact + consumed markers + projection version; keep budget-gated rewrite | LONG-01-class rewrite churn → one rewrite per budget transition; LONG-02 proves reuse is possible | medium (second journal writer — needs contract/ADR touch) |
| P1 | Memory run-freeze / version-check / content-hash dedupe | removes per-call refetch risk; deterministic tail | low |
| P2 | Compaction gating: trigger/target separation already exists — add min-gain at projection level, per-session cap, no-op detection | fewer no-op rewrite records; better signal | low |
| P2 | Cache fingerprint: include history projection hash in `baseline_version`/`change_reason` | gate/monitor can see history churn | low (contract §9/§17 compat) |
| P2 | Adapter/diagnostic completion: merge mid-sequence SYSTEM option, byte-level LCP with offsets, drop dead `prompt_cache_key` | accurate evidence; proto-safe | low |
| P3 | Provider strategy verification (TTL/warmup/interval) as EXPERIMENTS only, no client feature assumptions | `PROVIDER UNKNOWN` closure | provider-dependent |

## 7. Residual / unverified

- Provider internal token ordering, cache-block quantization, retention/eviction, cross-run reuse — cannot be confirmed client-side (`PROVIDER UNKNOWN`); the observed 384/512/640 cascades are consistent with block quantization but not proof.
- Wire reconstruction is adapter-level; DeepSeek does not expose the exact sent JSON. Every "wire" statement in this package is marked RECONSTRUCTED (01 §2.3, 07 §3.3).
- Production-only paths (memory candidates, fragments, runtime controls, hook contributions) were source-traced but have 0 components in the measured run (02 F5) — their per-step cost and churn are unmeasured; cache-v3 must inject them.
- REC-01 ROOT CAUSE partially settled (L3 collapse rewrite vs old uncollapsed text, §06) but trace evidence for the within-run decision is unavailable.
- Failed-call token cost (1 old/new failed turn had no usage) unobservable; old baseline source tree was untracked at its run commit, so its exact dirty state cannot be reproduced (`06 §2.2`).
