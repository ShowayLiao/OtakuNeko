# CCO-P0 — Context Cache Optimization Audit

**Status:** audit complete (evidence-backed) · **Date:** 2026-12-11 · **Scope:** read-only audit, no production behavior change
**Audit root:** `docs/audits/context-cache-optimization/` (00–11 + `artifacts/`)
**Contract baseline:** Context Management Contract v1 (Accepted, 2026-12-09) — unchanged by this audit
**Data sources:** `calls.jsonl`, `context-diff.json`, `context-report.json`, `gate.json`, `manifest.json`, `replay.jsonl`, journal `events.jsonl` of both real-provider baselines (`33bf0937…` old / `5e22f499…` current) + source trace + deterministic offline probes.

> Classification used throughout: CONFIRMED / REPRODUCED / SUSPECTED / NOT IMPLEMENTED / EXPECTED / BENCHMARK LIMITATION / PROVIDER UNKNOWN / NOT REPRODUCED. Severity: Critical / High / Medium / Low (methodology IDs keep their own P0–P3 scale).

---

## 1. Verdict in one page

1. **The context architecture did not become an incremental assembly.** `ContextBuilder` re-projects the *entire* history + dynamic component list on **every model call** (`builder.py:556,763`); the changed/new dynamic blocks are re-emitted as **new components in a category-ordered list**, not appended after previous ones. This is Mode A of Audit-03, CONFIRMED and REPRODUCED.
2. **The only part that was already provider-prefix-stable before the work remains stable:** instruction + tool definitions. `system_prompt_hash` and `tools_hash` are identical for 23/23 cases across both runs and identical between OLD and NEW (`93c684c5…`, `c43744dd…`). The Ctx-P1–P7 work did not enlarge this stable head — by design it could not, and the report that expected a hit-rate gain from it was measuring the wrong quantity.
3. **What changed is the volatile part, and it grew.** History projection rewrites, per-call compaction events and retained placeholder components increased total input by **+6,572 tokens (+7.68%)** and miss by **+3,884 (+12.94%)**, while read barely moved (+2,688). Hit rate fell 64.93% → 63.21% (−1.71 pp).
4. **The miss increase is fully decomposable without provider speculation** (§6, Chart 6): +3,114 from 11 new-side-only calls (live trajectory), +1,692 from 30 calls where compaction fired on a new call, +600 from changed history shape, −354 from content-only changes, −1,168 from 4 old-side-only calls. Static head: 26 identical calls, Δ0.
5. **Formal comparability is broken (metadata), substantively it is not:** the published old baseline manifest records `model_id=scripted-v2 / provider=benchmark.scripted` (dataset fixture copied from the case model instead of the observed provider; fixed only in commit `da5514c`, after the old run's commit `ab2a1977`). All 114/121 calls are live `deepseek-chat` with provider usage; request hashes are identical 23/23. So: **gate FAIL = metadata, not metric regression**; re-publishing the baseline manifest is required (owner action, not part of this audit).
6. **Compaction is the process defect, not merely a measurement artefact:** compaction events fire on 29/30 LONG-01 calls and each call re-derives the projection from the full original history; the same original content repeatedly enters the candidate set, projection bytes change every turn, and first-changed message index is 1 (only the system message is a shared prefix). See §5 + [05-compaction-projection-audit.md](../audits/context-cache-optimization/05-compaction-projection-audit.md).
7. **Benchmark cannot attribute architecture vs sampling:** `repeat=1`, live trajectories, failed calls dropped from the record, turn sets not aligned between runs, no fixed-trajectory A/B. cache-v2 can detect regression but cannot isolate context-architecture effect (§8).
8. **Answer to "why didn't the hit rate improve":** because Ctx-P1–P7 never produced an additional *reusable provider prefix in the volatile region*, and its compaction/dynamic-layer behavior increased the rewritten and re-read tail. The expected gain was never achievable through the changes that were made; the observed loss is composition drift of that tail plus sampling drift, not a provider-cache regression.

Full evidence and severity table: `10-findings-and-priorities.md`. Implementation plan: `11-proposed-implementation-plan.md`.

---

## 2. Current real context assembly (Audit-01)

**Chart 1 — real assembly and provider positions** (components C01–C23 per `02-context-stability-matrix.md`; verified against `builder.py`, `engine.py`, `chat_completions.py`, `replay.jsonl`)

```text
Core logical block list (rebuild on every model call — builder.py:556,763)
┌──────────────────────────── STATIC (GLOBAL, FROZEN) ────────────────────────────┐
│ C01 base instruction   system_before   ─┐                                        │
│ C02 profile instruction system_before   ├─ merged into ONE leading system message │
│ C03 trust boundary     system_before    │  (chat_completions.py:830)                │
│ C04 extension protocol system_before    │                                        │
│ C05 configured instr.  system_before   ─┘   →  messages[0]                        │
│ C06 native tools       tools_extensions  ─┐                                      │
│ C07 MCP tools          tools_extensions  ─┴→ top-level "tools" (wire field)       │
└─────────────────────────────────────────────────────────────────────────────────┘
┌─────────────────────── SEMI-STATIC (SESSION, APPEND) ───────────────────────────┐
│ C08 session summary    before_history     (only on summary pressure)            │
│ C10 session history    history slot       whole frozen window read once per Run  │
│    ↳ re-projected EVERY call; rewritten by L1/L2/L3 compaction                  │
└─────────────────────────────────────────────────────────────────────────────────┘
┌──────────────────────────── DYNAMIC (RUN) ─────────────────────────────────────┐
│ C13 assistant output   history slot (append)      C15 tool calls / C16 results  │
│ C14 reasoning replay   ModelRequest.continuations (not a block; byte-identical) │
│ C11 current user input last user message (per turn)                             │
│ C12 input references   reference_blocks / before current user                   │
│ C17 memory candidates  default_memory      ┐                                    │
│ C18 context fragments  default_fragments   ├ rendered into message tail around    │
│ C19 runtime control    dynamic_append tail │ DYNAMIC placement points (C19–C22   │
│ C20 budget status      dynamic_append tail │ are rendered *after* data blocks)   │
│ C21 controller notes   dynamic_append tail │                                    │
│ C22 hook contributions hooks (per point)  ┘                                     │
└─────────────────────────────────────────────────────────────────────────────────┘

Provider request after adapter rendering:
  [ system: single merged message ("\n\n" join) ]  [ tools: top-level array ]
  [ messages[1..] : history window, then tool exchanges, then current user input; dynamic tail ]
```

Key structural facts (measured):

| Fact | Value | Evidence |
|---|---|---|
| Stable head = system + tools | `system_prompt_hash` distinct=1, `tools_hash` distinct=1 per run, identical 23/23 OLD vs NEW | `request_evidence.*`, `02 §2` |
| Components rebuilt every call | whole block list, `ContextSnapshot` regenerated per model call | `builder.py:556,763`, `01 §3` |
| Dynamic tail is category-ordered | sources placed per `(order, source_id)` per build, re-sorted every time | `builder.py:944-954,971` |
| 9 injection points exist | internal metadata only, never rendered to provider | `07 F-ADP-08`, `09 F-EXT-09` |
| Static/semi-static protection | pinned sources + rule validation + fail-closed baseline checks — genuinely enforced | `builder.py:96-139,897-911`, `engine.py:7003-7054,7105-7170` |
| History within Run | append-only **except compaction rewrites**; retention median NEW LONG-01 0.1674, 29/29 rewritten | `02 §2 C10` |

**Two layers must not be confused:** the *component diff* (`context-diff.json`, client semantic components, `context_diff.py:180-205`) and the *provider prefix* (wire messages; diagnostics via `call_records.py:628-667`, which uses normalized message views and a `bytes/4` estimate that **excludes** system+tools). A stable component prefix does not imply a stable wire prefix and vice versa; the report only claims what the wire evidence supports.

---

## 3. Static / Semi-static / Dynamic stability (Audit-02)

Verdicts on the three-zone semantics, from the 23-component matrix (`02-context-stability-matrix.md`):

- **Static is real and frozen.** C01–C07 are byte-identical across all calls, both runs (`system_prompt_hash`/`tools_hash` distinct=1 per case, 23/23 identical across runs). This was already true before Ctx-P1–P7. EXPECTED, not a win.
- **Semi-static is *not* frozen.** C08/C10 are SESSION-scoped and APPEND by policy, but the builder re-projects the entire history every call and compaction rewrites it. NEW LONG-01: 29/29 calls REWRITE, wire retention median 0.1674, only `messages[0]` survives the prefix. The Zone label describes intent, not measured behavior — this is the core architectural gap.
- **Dynamic is rebuilt, not appended.** C11–C22 are RUN-scoped REBUILD sources; they are re-emitted as new components whose position is determined by category ordering, so unchanged content moves when the shape changes (Mode A).
- Components that exist **only in types/contracts**: `REMOVE`/`REPLACE` lifecycle projection, per-component FROZEN enforcement (F-EXT-03, NOT IMPLEMENTED); mailbox native message (reserved, no live case); session index/transcript-search block (tool-only, never injected); protocol exchange replay (not used by deepseek-chat).

---

## 4. Dynamic append and Memory refresh (Audit-03 / 04)

**Component identity under appends — Mode A CONFIRMED (REPRODUCED offline).** `ContextUpdatePolicy.APPEND` is metadata describing the *source's* update contract; it does not constrain assembly. New tool results are inserted **before** Memory/Fragment contributions, so an unchanged Memory block shifts by one or more positions when a tool exchange is inserted (`03 §2-§3`, probes S1–S7). `(order, source_id)` sorting is **batch-scoped and recomputed per build** (`builder.py:944-954,971`): a later contribution with a lower `order` can be inserted *before* already-emitted components — a mid-run rule/order change rewrites the suffix (F-APP-01/02/04/06, F-EXT-02). Determinism (same inputs → same output) is NOT incremental stability (same prefix → same prefix).

**Memory/provider refresh (Audit-04).** Every model call issues a fresh `MemoryReader.query` (engine.py:6163-6172) and re-runs `ContextContribute` hooks; there is **no run-level freeze, no result cache, no content-hash dedupe, no version check**. Identical memory is re-emitted every build as a new component with a new positional slot (fetched again, output identical → **not** a provider-cache invalidation by itself; the invalidation risk is positional movement, not refetch). Retrieval order is source order, not relevance order (`memory_query_hint` always None). A memory can appear twice (tool-result projection + provider fragment) with no cross-kind dedupe (SUSPECTED, source-verified). Probe results for 7 refresh scenarios: identity stable at ref/content level (S1 identical builds → identical snapshot hash), but any order/content change moves positions (F-MEM-01…08). Cost separation: fetch cost (CPU/DB, no cache effect), duplicate injection (token cost), identity instability (prefix cost), prefix movement (cache cost) — the audit keeps these apart.

---

## 5. Compaction and projection stability (Audit-05)

**Verdict: Mode A — every step re-projects from the full original history; no effective projection is reused as a baseline.** (Detailed mechanism, L1–L4 order, thresholds and the 9 fixed probes: `05-compaction-projection-audit.md`.)

What the live data proves (independent of mechanism):

| Observation | OLD | NEW | Meaning |
|---|---|---|---|
| Calls with `compaction_count>0` | 2 / 114 | 33 / 121 | flags are rare in OLD because OLD silently kept a capped 2-message history instead of recording an event |
| Calls whose message digests actually changed the toolkit projection | 37 / 114 (32.5%) | 65 / 121 (53.7%) | digest-derived; flag ≠ rewrite |
| LONG-01 | 0 events, 0 rewrites | 29 events / 30 calls, every turn rewrites `session_history` | event = per-call re-projection from full history |
| LONG-02 | 1 event (turn 18 failure residue) | 3 events (turns 3–5) + stable steady-state afterwards | rewrite burst, then stable — the *shape* the architecture should produce generally |
| Projection reuse after rewrite | n/a | none: each next call re-evaluates budget and re-selects candidates from original history | Mode A confirmed |

The LONG-02 steady state after its 3-turn burst (`in=680/read=384` for turns 6–17) is the counter-example that proves the goal is achievable: when the projection stops being regenerated per call, prefix reuse resumes. LONG-01 rejected the small window (1024) so aggressively that a rewrite happened every call; that is a policy/architecture interaction, not a provider effect.

**Chart 4 — compaction projection lifecycle (mechanism, from `05 §1–§4`; live records + deterministic replica)**

```text
EVERY model call (Mode A — no effective projection is an input to build()):
  full raw history read again (LONG-01: untrimmed 1,022 → 5,653 tokens over 30 calls)
        │
        │  allowed = context_limit − reserved_output ; trigger = allowed×80%
        │  fits(cost + reserved) ? ── yes ──► emit snapshot unchanged
        │            │ no
        │            ▼
        │   L0 tool-body microcompact (builder.py:1056-1087)
        │   L2 microcompact newest-first, content-preserving (1127-1156)
        │   L1 snip (1225-1298)   ── min-gain: cost_of(snip) < cost_of(original)
        │   L3 collapse (1300-1374) ── min-gain: saving > block cost
        │   (L4 summarise engine.py:5036-5132 — unreachable in single-call runs)
        ▼
  ContextSnapshot rebuilt: messages[0] survives; messages[1..] rewritten
  (LONG-01: 1 extractive-v1 event × entry_count 2 per call, 29/30 calls;
   30 distinct session_history_versions; first_changed_message_index = 1)
        │
        ▼
  provider request  → cache_read stays 384 (only the static head is cached)
```

Mechanism facts (each traceable to `05 §1`):

| Question | Answer |
|---|---|
| Real order | L0 tool-body → L2 microcompact → L1 snip → L3 collapse → L4 summary; L2 first because it is non-destructive and lets whole newest turns fit before lossy snips; levels are monotone costlier. |
| Triggers vs targets | `allowed=limit−reserved`; `trigger=allowed×80%` feeds only `budget.pressure`; L1–L3 actually run when `fits()==False`; target = `fits()`. Two thresholds, distinct semantics. |
| Candidate rules | L2 newest-first, content-preserving; L1/L3 select by cost with minimum-gain guards; current user input is a bulletproof block; `required_history_refs` pinned; tool association/identity mandatory (bodies may shrink, pairing validated before/after). |
| Repeat-compaction protection | only local (pending deferral within one build) + L4 attempts cap 3 (`engine.py:522,5067`); no per-session cap or consumed marker for L1–L3. |
| Projection identity | compaction artifact id = `cmp:{run}:{strategy}:{trigger_ref}`, per trigger fact; no projection version/hash — nothing to reuse or compare (`F-CMP-09`). |
| baseline_version / change_reason | digest covers static sources only (`engine.py:7003-7054`); constant across 30/23 calls with empty `change_reason` → **blind to compaction** (`F-CMP-08`). |
| Original text retention | `build_metadata.compaction.original_index` never persisted/consumed; no expand API from builder snip/collapse; transcript search/expand is separate (`F-CMP-11`). |

Offline probes A–I (real builder/engine, no model): A no trigger (82 msgs / 11,475 est) — no action; B window 1500 → 14 refs silently excluded, 0 actions, hashes differ; C window 900 → 4 msgs / 761 est vs 5,975 untrimmed, 38 excluded; D tool results → levels `[microcompact, snip]`, 2 actions; E/F completed-tool-exchange snip → `ContractValidationError` (**not representable by design**, F-CMP-15); G related-history collapse rejected by saving guard → exclusion (22 refs); H L4 summary reuse works at app layer (8→4 msgs); I transcript search/expand works but has no builder-artifact restore. LONG-01-shaped replica reproduces the rotation exactly (n=2→29: projection 938–939 est, untrimmed 995→7,529, snip every build).

Consequence chain: re-derive per call (F-CMP-01/02) → same content re-compacted (F-CMP-03) → trim range drifts (F-CMP-04) → silent exclusion is the terminal state (F-CMP-05) → counters/artifacts cannot express projection reuse (F-CMP-09/10) → cache fingerprint blind (F-CMP-08). LONG-02 is the counter-example: after its 3-rewrite burst the projection stops changing and prefix reuse resumes — the target state for Mode B. The origin of a small-window projection that must be rewritten every turn is the interaction of the 1024 window with `LONG-01`'s workload, not a provider effect.

Full finding set F-CMP-01…15, probes and repro: `05-compaction-projection-audit.md`, `artifacts/compaction-analysis.json`.

---

## 6. Live baseline forensics (Audit-06, independent recomputation)

All aggregates were recomputed from raw records; they match the submitted comparison exactly (details `06-live-baseline-forensics.md`, artifact `artifacts/benchmark-comparison.json`, `artifacts/per-call-diff.jsonl` 235 rows).

| Metric | OLD `33bf0937…` (run `20261207T073922Z`) | NEW `5e22f499…` (run `20261210T133745Z`) | Δ |
|---|---:|---:|---:|
| Measurement calls | 114 | 121 | +7 |
| Input tokens | 85,562 | 92,134 | +6,572 (+7.68%) |
| Cache read | 55,552 | 58,240 | +2,688 |
| Cache miss | 30,010 | 33,894 | +3,884 (+12.94%) |
| Hit rate | 64.93% | 63.21% | −1.71 pp |
| Warmup (excluded) | 50 calls | 50 calls | — |
| Retries / failed-recorded | 0 / 3 dropped | 0 / 1 dropped | — |

Warmup and failures: failures exist only as `model.failed` journal events (no usage persisted, never retried, absent from `calls.jsonl`). Dispatched measurement requests were **117 / 122**; actual warmups **53 / 50 recorded**. Failed calls: OLD LONG-01 t0, t9 + LONG-02 t18; NEW LONG-02 t0; warmup failures COLLECTION-02, LONG-01, LONG-02 in both runs. Consequence: token accounting has an unmeasured offset, and call sets are not turn-aligned (LONG-01 OLD turns 1–8,10–29 vs NEW 0–29; LONG-02 OLD 0–17,19–23 vs NEW 1–23). This is a benchmark defect (F-BEN/§8), not a cache explanation.

**Chart 3 — real provider prefix change (LONG-01, typical adjacent calls)**

```text
Wire order:  [system 93c684c5…][tools c43744dd…][messages…]
Call N     :  system | tools | m1:history user#1 (snip placeholder, digest A) | m2:history asst#1 (snip) | m3:user_input turn N
Call N+1   :  system | tools | m1:history user#1 (snip placeholder, digest B) | m2:history asst#1' | m3:user_input turn N+1
first changed message index : 1        (system survives; history rewritten by compaction event)
client prefix estimate      : bytes/4 over messages only, excludes system+tools (not a tokenizer)
provider evidence           : cache_read = 384 tokens on every call; cache_miss ≈ 226–241
stable prefix length (component diff) : 2–3 (OLD) → 1 (NEW)
```

Interpretation: the provider's cached head is the instruction+tools prefix (byte-identical, hence constant 384 reads every call); the rewritten history was **never cached** in either run, which is why LONG-01's +996 miss comes from +444 new-side-only turns and +552 matched-turn input growth (616–623 vs 545 due to one extra retained assistant snip component), not from a cache regression. `stable_prefix_length` dropped because the client component diff counts the rewritten history as the first divergence — it is a real observation of the *client* projection, not a provider-token measurement.

**Chart 5 — LONG-01 / LONG-02 / REC-01 per-call (real records; NEW side)**

```text
LONG-01 (window 1024, 30 calls; compaction on 29/30)
  turn   0    1..8        9      10..12      13        14..15     16        17..18
  input  469  610–625     615    623/616/622 621       615/614    621       614/610
  read   256  384         384    384         384       384        384       384
  miss   213  226–241     231    239/232/238 237       230/231    237       230/226
  comp   —    2 events    2      2           2         2          2         2
  note:  first call has no history; from turn 1 every call rewrites the 2 snip placeholders.

LONG-02 (window 1536, 23 calls; 3 rewrite turns then stable)
  turn   0      1      2      3      4      5      6..17        18      19..22      23
  input  539    680    680    771    875    970    680          680     680         748
  read   384    512    512    384    384    384    384          384     384         384
  miss   155    168    168    387    491    586    296          296     296         364
  comp   0      0      0      1      1      1      0            0       0           0
  note:  turns 3–5 = collapse bursts (est 1660/2166/2672 → 1286/1389/1465); after turn 5 projection stabilises.

REC-01 (4 calls; OLD compacted c2+c3, NEW only c3)
  call     0          1         2          3
  input    527        1343      2605       2098
  read     384        512       1408       512
  miss     143        831       1197       1586
  comp     0          0         0          3
  note:  OLD c3 reused an uncollapsed tool-result prefix kept by its c2 (read 896→512); NEW collapsed at c3 and rewrote it.
```

**Chart 6 — miss attribution matrix (paired calls; totals reconcile to +3,884)**

| Label (new-vs-old per-call pair) | Calls | Δ input | Δ miss | Reading |
|---|---:|---:|---:|---|
| identical_request | 26 | 0 | 0 | static head + first calls unchanged; no regression |
| content_changed_same_shape | 34 | −994 | −354 | same shape, later content (sampling) — slight gain |
| history_shape_changed | 20 | +984 | +600 | extra retained component per call |
| compaction_on_new_call | 30 | +1,308 | +1,692 | new-side calls with collapse events |
| unpaired_new_call | 11 | +11,050 | +3,114 | calls that exist only in NEW (live trajectory) |
| unpaired_old_call | 4 | (old only) | −1,168 | calls that existed only in OLD |
| **Σ** | **121** | **+6,572** | **+3,884** | reconciles exactly |

Caveat kept explicitly: labels are diagnostics, not a unique causal decomposition; the second convention (extra-call/trajectory +1,414.3 at old miss rate, within-call rate +2,469.7) is equally valid and sums to the same total. Both are reported rather than pretending one is unique.

**Report claim checks** (artifact `benchmark-comparison.json → report_claim_checks`): CONFIRMED — totals, groups, 795/1,830, 996, 1,098, 402, LONG-02 decomposition, warmup exclusion; WRONG — "2 extractive-v1 events per turn" (it is 1 event × `entry_count=2`), "trajectory +5,403/−1,519" is a sum of positive/negative per-case deltas mislabelled as causal; HALF-TRUE — "same model/provider" (true for calls, false in the published baseline manifest).

---

## 7. Adapter / provider request prefix (Audit-07)

- Rendering: single leading system message merged `"\n\n"` (`chat_completions.py:830`); **mid-sequence SYSTEM messages are not handled** (legal positions can place SYSTEM after user content — F-ADP-02/03, P2). Tool-call ids are prefix content; archive `message_digests` normalizes volatile ids so tool ids are *not* visible in the digest evidence (F-ADP-04, P1 — evidence limitation, not necessarily a defect).
- `prompt_cache_key` is **dead code** in the DeepSeek adapter: no client cache directive is sent; DeepSeek cache is automatic/server-managed (F-ADP-10). TTL/warmup/concurrency/cross-run reuse cannot be confirmed from client data → PROVIDER UNKNOWN.
- Wire request is **reconstructed** from `replay.jsonl` + snapshot rather than archived verbatim (`request_sha256` is reproducible; body is RECONSTRUCTED) — flagged, not overclaimed (F-ADP-11).
- Diagnostics gap: `stable_prefix_*` uses normalized message views and a `bytes/4` estimate, excludes system/tools, and lacks byte offsets/component ids → it overstates wire stability (F-ADP-09, P1). The enhanced metrics the audit used are `per-call-diff.jsonl` + `prefix-analysis.json`.
- **Verdict:** the adapter preserves the stable head fine; no adapter change is needed for the head. The cache problem lives above the adapter (assembly/compaction), which is consistent with F-EXT-04: a position-based fix ("protect first N messages") cannot substitute for the class-based assembly fix.

---

## 8. Benchmark attribution limits (Audit-08)

- Layers: cache-v1 (scripted/fake usage, 88.4% synthetic hit rate — cannot test provider cache), cache-v2 (live, 23 cases / 88 turns / 114–121 calls), context-v1/v2 (contract-builder assertions), replay (payload replay over *successful* calls with strict normalized-digest FIFO; cannot run a changed architecture against recorded model behavior — `adapters/replay.py:170-177,294-303`, F-BEN/E1–E3).
- cache-v2 cannot separate architecture from sampling: `repeat=1`, no fixed trajectory, live model differed in 10/23 cases (call counts 2→4 etc.), failed calls dropped, turn sets misaligned, no variance data, provider cache state across days unknown.
- Gate `cache_hit_drop≤0.05`: observed −1.71 pp **passes**; input growth +7.68% **passes** 25%; only the metadata compatibility check fails. Anti-regression gate works as designed but is not a performance acceptance criterion: it has no absolute hit-rate, total-miss, cost, per-case, or compaction-cost criteria; `compaction duration_ms` is recorded but never aggregated/gated.
- Workload: long cases are 44.7/43.8% of calls and 36.2/37.5% of input; static head share of component bytes ≈41%; token scale is only 21–23% of the 400K budget, so budget pressure is not the operative driver. Coverage gaps: hook reorder, dynamic instruction/tool prefix change, search/expand effect, memory shift — NOT EXPOSED.

---

## 9. Hook / extension compatibility constraints (Audit-09)

Any cache fix must preserve the v1 contract: 9 internal injection points remain selectable (C1/C8); class-aware protection, not position-only (C2 via `09`); deterministic order preservation (C3); identity stability from semantic content (C4); pre-registration + immutable registry during Run (C5/C6); recoverability from journal/manifest (C7). Cache state must be derivable, never authoritative (F-EXT-08). Ordinary dynamic injection must not be forced into `dynamic.append` (F-EXT-02 legal but not required as the only cache path); conversely no ordinary injection may rewrite Static/Semi-static bytes. The only surface a cache fix needs is **observation + assembly ordering + identity derivation** — not new write authority (F-EXT-05/09; `09 §3`).

---

## 10. Answers to the acceptance questions

1. **Is incremental assembly real?** No — full rebuild per call (CONFIRMED).
2. **Does injected dynamic content keep its position?** No — Mode A re-emission; unchanged blocks shift when shape changes (REPRODUCED).
3. **Are Static/Semi-static actually stable?** Static yes (byte-identical, was already); Semi-static no (rewritten per compaction; retention 0.1674 in LONG-01).
4. **Does each step refetch Memory/fragments?** Yes — per-call query, no freeze/cache/dedupe (`engine.py:6163-6172`).
5. **Is compaction projection reused?** No — Mode A, re-derive each call; LONG-02's post-burst steady state shows what reuse looks like.
6. **Why did LONG-02 input/miss grow?** 795 from 3 collapse rewrites (turns 3–5) + 1,035 = matched growth (+876 from one extra retained history component) + cur-only t18 +296 − old-only t0 210; no residual.
7. **Why does LONG-01 have compaction nearly every call?** Window 1024 vs the new projection policy: every turn exceeds the trigger, candidates reselected from original history, 1 event × 2 entries per call, so every turn rewrites the two history components.
8. **Does the adapter preserve the intended stable prefix?** Yes for system+tools; the history prefix is genuinely rewritten upstream (not adapter's fault).
9. **Can the benchmark isolate architecture from sampling?** No — F-BEN limitations above; needs cache-v3 fixed-trajectory A/B.
10. **Confirmed vs unverified:** confirmed = Mode A assembly, per-call projection, memory refetch, manifest metadata bug, failed-call exclusion, LONG-01/02/REC-01/TOOL-02 decompositions; unverified = provider internal keying/granularity/TTL, failed-call token cost, exact OLD source tree (untracked at `ab2a1977`), repeat variance.
11. **What directly improves cache?** Only changes that give the volatile tail a stable, reusable shape: stable component identity + real tail-append assembly; projection reuse with trigger/target thresholds and minimum-gain; bounded rewrite frequency; keep static head untouched (it already works). NOT more static prompt.
12. **Order for the next long-range implementation:** see `11` — P1 = observability + identity (cheap, no behavior risk), P2 = assembly append semantics, P3 = memory/provider freeze+versioning, P4 = projection baseline reuse, P5 = cache-aware compaction policy, P6 = adapter/prefix hardening, P7 = cache-v3 fixed-trajectory benchmark + acceptance criteria.

---

## 11. Compatibility statement

This audit makes **no** production changes, **no** baseline overwrite, **no** contract/ADR change, **no** new service/DB/parallel journal, **no** Inspector UI, and calls **no** paid model. Every proposed item in `11` is scoped to be contract-v1-compatible: it either adds observation/identity metadata, or changes assembly ordering within existing policies, or adds benchmark-only tooling marked experimental. Items that would change semantics (e.g. implementing `REMOVE`/`REPLACE`, forcing positions, changing lifecycle registries) are explicitly excluded and left to a future contract/ADR decision.

---

## 12. Provenance and reproducibility

- Git at audit: HEAD `bde3333` (branch `refactor/unified-tool-registration`) + pre-existing uncommitted work (32 files incl. `builder.py` +734/−100); recorded before any read-only work; never cleaned or modified.
- Old baseline code predates the benchmark/context work (`ab2a1977`, 2026-11-30; `da5514c` adds `_observed_provider`). Old run dirs are untracked; published baselines are byte-identical copies of the audited runs.
- Canonical reruns (no network/model calls): `cd backend; .\.venv\Scripts\python.exe .artifacts\cco-p0\forensics\analysis2.py` (forensics: all totals/decompositions/report checks), plus per-team probes under `backend/.artifacts/cco-p0/{pipeline,append,compaction,adapter}/`. Scripts are network-free and read only recorded artifacts.
- All numbers in this report are from `artifacts/` JSON/JSONL or docs 01–11; no figure is hand-entered without a script or doc anchor.
