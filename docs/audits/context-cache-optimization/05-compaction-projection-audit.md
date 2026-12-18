# Audit-05 — Compaction & Projection Stability (CCO-P0)

- Owner: compaction-auditor (teammate), shared task `task-3`
- Repo: `.` (Windows, pwsh)
- Status: read-only audit; no production code edited; no paid/network calls
- Probe artifacts: `backend/.artifacts/cco-p0/compaction/` (`probe_compaction.py`, `probe-results.json`, `probe-long01-replica.json`)
- Token estimator label: unless stated otherwise, every number below is produced by `TokenEstimator.calibrated()` (`chars-calibrated-v2`), the production composition default (`backend/src/harness_host/composition.py` builder wiring). Snapshot metadata confirms `token_estimation_method=chars-calibrated-v2`.

Verdict up front: **deterministic L1–L3 compaction is Mode A — the projection is re-derived from full raw history on every model call; there is no persisted, reusable compacted projection and no cross-step identity for it.** The only Mode-B-like reuse in the system is the application-layer durable LLM summary projection (`SessionContextProjection`, `ADR-0032`), which the Runtime benchmark path does not exercise (0 LLM-summary commits in 53 live turns); the builder itself never receives a previous projection.

---

## 1. Mechanism (source audit, 5.1)

### 1.1 Levels and execution order

`ContextBuilder._plan` is one function (`backend/src/harness_core/context/builder.py:763`) that runs, in this order, on **this call's** inputs only:

| Order | Level | What it does | Code |
|---|---|---|---|
| 0 | Tool-body microcompact | All tool associations mandatory; only bodies are reduced, identities kept; runs only over the current exchange (or tool blocks) and always **before** optional compaction | `builder.py:1056-1087`; comment `builder.py:1056` |
| 1 | L2 Microcompact | Existing `DeterministicCompactor` (extractive, `extractive-v1`) over still-optional components, newest-turn-first; each turn added full first, compacted in place only when it does not fit; failures are deferred (not excluded yet) | `builder.py:1127-1156`, comment `builder.py:1127` |
| 2 | L1 Snip | Pending turns/memory/fragments replaced by `snip-v1` placeholders; original refs only recorded in metadata | `builder.py:1225-1298`, `_snip_block` `builder.py:1234`, guard `builder.py:1264/1277/1290` |
| 3 | L3 Collapse | One deterministic `collapse-v1` block replaces everything still pending; excluded refs are the last resort | `builder.py:1300-1374`; saving guard `builder.py:1350` |
| 4 | L4 LLM summarize | Runtime-level, not builder: a separate model call then `session.history` replacement | `backend/src/harness_core/runtime/engine.py:5036-5132` (decision), `:5208` (`_summarize_context`), commit around `:5560-5689` |

Order rationale: the tool exchange is mandatory protocol content and is reduced first so the irreducible baseline is known (`builder.py:1089-1090`); L2 is applied before L1/L3 because it is lossless-in-structure ("extractive reduction") and keeps components that can still fit, leaving only the residue to the lossy levels (`builder.py:1127-1131`). L1 precedes L3 because snip is cheaper/more faithful than a collapsed block; L3 is one deterministic block instead of silent exclusion.

### 1.2 Triggers and targets (two thresholds, distinct semantics)

- Budget arithmetic and trigger threshold live in `backend/src/harness_core/context/budget.py`:
  - `allowed = model_context_limit - reserved_output_tokens`; `trigger = allowed * 80 // 100` — `SUMMARY_TRIGGER_PERCENT = 80` (`budget.py:62`), `trigger = allowed * SUMMARY_TRIGGER_PERCENT // 100` (`budget.py:102`).
  - `projected = estimate of what the builder actually produced`; `untrimmed = estimate of full history without any reduction`; `required = mandatory content after tool-body reduction` (`builder.py:1091`).
- `evaluate_budget_pressure` (`budget.py:70`) classifies:
  - `UNCONTAINABLE` if `required > allowed` (`budget.py:104-105`);
  - `LLM_SUMMARY_REQUIRED` if `untrimmed > allowed and excluded_optional` (`budget.py:107-108`) — i.e. the deterministic path dropped optional content;
  - `DETERMINISTIC_COMPACTION_AVAILABLE` if `untrimmed > allowed or untrimmed > trigger` (`budget.py:109-110`);
  - else `OK`.
- Builder targets: L2/L1/L3 all target `fits()` = `cost + reserved <= limit` (`builder.py:1019-1020`); the trigger (768 tokens for the live LONG-01 window) does **not** gate the builder — it only classifies pressure and gates the Runtime L4 request (`engine.py:5104`). So deterministic compaction can run even at `OK` pressure when `untrimmed > trigger` (probe A aside, where untrimmed stayed below trigger).

### 1.3 Candidate selection and protection

- History grouping: a "turn" starts at each `USER` message (`history_turns`, selected version `recent-turns-v1`); `ContextBuilder` can only drop whole turns or whole optional components.
- L2 iterates `reversed(range(len(full_turns)))` → **newest-first** (`builder.py:1127-1156`); required-ref turns are pre-selected and never compacted (`builder.py:864-868`), and `required_history_refs` must all be present (`builder.py:792`).
- L1 iterates the deferred pending list in the same newest-first order, skipping a snip when `cost_of(sniped) >= cost_of(full)` (minimum-gain guard, `builder.py:1264`, `:1277`, `:1290`).
- L3 only runs on whatever remains, and keeps the collapse block only if it fits **and** saves more than it costs (`builder.py:1350`); otherwise the block and its originals are dropped entirely (exclusion).
- Protection of the current task: the in-flight user input is a separate `user:` block appended after history; it is never a compaction candidate. Completion of tool protocols is validated on raw `history + exchange` **before** any budget work (`builder.py:790`) and again on the ordered projection (`builder.py:1377`), so budgeting can never invent or drop half a tool pairing.
- Original-text retention: the snapshot keeps every original in `sources` (`builder.py:1386-1400`) and (when lossy actions happened) a `compaction.original_index` (`builder.py:1410-1433`, contract `harness_core/contracts/context_index.py`). The model only sees placeholders; the index is metadata.

### 1.4 baseline_version / baseline_change_reason (what they measure)

- `_context_baseline_fields` (`engine.py:7003-7054`) digests **static/semi-static sources only**: instruction fingerprint, profile id+version, visible tool definitions version, policy template version, compaction policy version (`engine.py:7023-7042`). It never covers history, snapshot hash, or the effective projection.
- `baseline_change_reason` is `""` unless a component changes, then one of `instruction_baseline_changed` / `tool_baseline_changed` / `context_baseline_rebased` (`engine.py:7044-7051`); the version is stored on the session and compared per step.
- Restore rules (`engine.py` around `:7073-7157`): history **order** change is accepted only when `context_summary_status == "completed"` and a `SESSION_SUMMARY` message exists in session history (compaction rebase); otherwise `ContractValidationError("Session history order changed during the Run")`.
- Live evidence (see §4): `baseline_version` was byte-identical across all 30 LONG-01 calls and all 23 LONG-02 calls (`sha256:ed806501ac8…`), `baseline_change_reason` empty, while the model-visible projection changed every single call. **The baseline cannot observe compaction.** The trace layer only reports non-baseline manifest changes plus baseline added/removed/superseded (`backend/src/harness_core/context/trace.py:20-100`), so compaction churn is invisible to baseline diagnostics.

---

## 2. Mode A vs Mode B (5.2) — verdict and evidence

**Verdict: Mode A for L1/L2/L3 (and effectively for L4 in the live Runtime path).**

Evidence that the next build re-reads full uncompressed history and re-selects everything:

1. `ContextBuilder.build` signature has **no** parameter for a previous projection/snapshot (`builder.py:560-608`); it is a pure function of this call's inputs. Deterministic: identical inputs give an identical `snapshot_hash` (probe B: `same_input_rebuild_hash_equal=True`).
2. History is re-read from the raw transcript on every step: `SessionHistoryReader.snapshot` reads all committed transcript entries (`backend/src/harness_application/sessions/history_reader.py:50-95`, `:127-160`), the Runtime service passes `history = snapshot.messages` (`backend/src/harness_application/sessions/service.py:584,601,830,1501`) or `history=projection.messages` on the application-projection path (`service.py:2767,2808`), and the engine receives it from the caller — the engine itself never stores a projection.
3. Every model call constructs a fresh snapshot: `snapshot = context_builder.build(**build_arguments)` (`engine.py:6335`), appended to an in-memory list (`engine.py:6499`), and **not persisted**. Only `context_snapshot_hash`, `context_snapshot_ref`, `compaction_count` and `source_versions` reach the journal (`engine.py:6544-6546`); `truncation_actions`, `excluded_refs`, `build_metadata.compaction.original_index` are never journaled (grep: `original_index` occurs only in `context/builder.py` and `contracts/context_index.py`; no writer/reader anywhere else).
4. Compaction artifact identity is per *trigger fact*, not per *effective projection*: `compaction_operation_id = cmp:{run_id}:{strategy}:{trigger_ref}` (`backend/src/harness_core/contracts/compaction.py`); one event per model call (engine `:6501-6529`). There is no pointer/version for "the currently effective compacted projection"; a crash or retry rebuilds it from raw history, deterministically, from scratch.
5. Raw content re-enters candidates every call: live LONG-01 untrimmed estimate grows 1022 → 5653 tokens over calls while the emitted projection stays at 4 messages; the 29 compaction events are one per call. Probe replica (same window/reserved and CJK sizes + continuation costs) shows the cycle explicitly: call n keeps newest 2 turns full + snips the pair before them + excludes all older turns; call n+1 re-reads everything and the previously full turn becomes the snip pair, the previous snip pair is excluded (`probe-long01-replica.json`: n=2 → refs `t0:user/t0:assistant` snip; n=3 → `t1` snip, `t2` full; est constant 938-939, excluded 2→54). This is "same component repeatedly compacted", then silently excluded.
6. Trim range drifts per step: newest-biased L2 plus per-call exclusion shifts the retained window by one turn each call; `session_history_version` changes on every call (30/30 LONG-01, 24/24 applicable LONG-02 calls), so `snapshot_hash` changes (`hash_inputs` includes history message digests, `builder.py:1465-1491`), even when the static prompt does not.
7. Mode-B parts that do exist: (a) the application-layer durable summary projection reuses a stored summary while `source_version` matches and covered refs are a subset of current entries (`context_projection.py:67-140`, `summary_is_current` `:79-85`; probe H: 8 entries → summary+2 raw after summary saved; append +2 entries → summary reused, no new summary request); (b) the in-run L4 replacement of `session.history` for the *rest of that run* (engine `:5600-5689`). Neither is a reusable builder-level projection: the next call still rebuilds L1-L3 output for the uncompressed tail, and the benchmark/Runtime path in scope creates one Run per turn, so L4 cannot fire at all (see F-CMP-06/07).

**Why LONG-01-like repeated compaction occurs (evidence-backed):** with window 1024 / reserved 64, `allowed=960`, `trigger=768`; the fixed base (system 154 + 2 tool definitions + current user message + wrapper + 10% margin) is already ≈ 750-800 calibrated tokens, and continuation costs are added to the snapshot estimate for assistant blocks (`builder.py:987-997`). As soon as one historical turn exists the untrimmed estimate exceeds `allowed`; the builder can only fit the newest turn pair plus one snipped pair, excludes the rest, and — because the excluded/compacted residue is neither retained nor persisted — the *next* turn repeats exactly the same recomputation from raw history, one compaction event per call. Live LONG-01 confirms: 29/30 calls emitted a compaction event, `compaction_count=2`, 4 messages, `first_changed_message_index=1`, 257-byte common prefix. LONG-02 (window 1536) needed only 3 events because after those the model-visible history collapsed to 3 entries (below trigger), but the same per-call re-derivation mechanism is visible before that point.

**LONG-02 three "rewrite" calls (turns 3-5):** calls 2/3/4 emitted compaction events with strategy `extractive-v1`, `entry_count=1`, untrimmed before 1660 → 2166 → 2672, after 1286 → 1389 → 1465, and replay shows one `collapse-v1` block with excerpt count 2 → 4 → 6 replacing turns while the newest turn pair stays raw (`probe`-style inspection of `replay.jsonl`/`calls.jsonl`). Each call re-read the larger raw history and re-emitted a *new, larger* collapse block (new `collapse:<sha256>` ref) rather than reusing the previous one. After the failed-attempt/retry turn (one `model.failed` + `run.failed`, then a retry run that succeeded) the model-visible history dropped to 3 entries and compaction stopped at turn 6. **Gap/SUSPECTED:** why committed per-turn user/assistant entries shrink to 3 messages after turn 5 is not explained by the inspected code paths alone (candidate: `history_reader._logical_turns` attempt selection around retry artifacts combined with `_committed_runs` filtering, `history_reader.py:68-95,127-160`); needs a follow-up probe. It is reported here rather than asserted.

---

## 3. Offline probes A-I (5.3)

Harness: `backend/.artifacts/cco-p0/compaction/probe_compaction.py` (real `ContextBuilder`, `DeterministicCompactor`, `TokenEstimator.calibrated()`, real `SessionContextProjection`/`InMemoryTranscript`; no model/network). Raw output: `probe-results.json`, `probe-long01-replica.json`. Every number below is `chars-calibrated-v2`.

| # | Scenario | Window/reserved | Result (msgs / est / untrimmed) | Levels, actions, excluded | Meaning |
|---|---|---|---|---|---|
| A | Large window append, no compaction | 200000/1024 | 82 / 11475 / 11475 | — / 0 / 0 | Control: below trigger, no reduction; projection = full history + current (Mode A only matters once pressure exists) |
| B | Medium window: one compaction then continue | 1500/64 | b1 8/1306/3223; b2 8/1308/3500 | 0 actions; b1 excluded 14 refs, b2 excluded 16 refs | **No lossy action materialised**: projection fits (1306 ≤ 1436) while 7 of 10 turns are silently dropped; next call rebuilds from raw and re-drops a different slice; `snapshot_hash` b1≠b2 despite identical static prompt |
| C | Tight window | 900/64 | 4 / 761 / 5975 | 0 actions, 0 levels, 38 refs excluded | Silent truncation only: output = newest pair + current; pressure `LLM_SUMMARY_REQUIRED`; no artifact/index for the dropped 19 turns |
| D | Large tool result microcompacted before entry | 900/64 | 6 / 830 / 3893 | `microcompact`+`snip`, 2 actions, 6 refs excluded, 2 index entries | Tool-body reduction and L1 both run in one build; mandatory tool identities kept; order = microcompact before snip |
| E | Microcompact an already-entered large tool result | 900/64 | `ContractValidationError: history must contain untrusted session messages` | — | **Not representable**: history accepts session messages only (`builder.py:790`, contracts); tool results exist only in the live exchange channel. Scenario retired as GAP (see F-CMP-15) |
| F | Snip a completed tool exchange | 900/64 | same validation error | — | Tool exchanges are never in history (transcript stores USER/ASSISTANT only); "completed tool exchange" cannot be a compaction candidate. GAP |
| G | Collapse related history (attempted) | 850/64 | b1 4 / 759 / 3773; b2 4 / 762 / 4051 | 0 actions, 22 → 24 refs excluded | Collapse candidate **rejected by the saving guard** (`builder.py:1350`): even the single collapse block would cost more than it saves at this size; builder falls back to exclusion, so no Mode-B artifact appears |
| H | Summary then continue (application projection) | n/a | entries 8 → messages 8; after summary 4; after +2 entries 6 | summary reused; `summary_request=None` | The only durable reuse in the system: `SessionContextProjection` keeps a current summary across turns (matches `context_projection.py:67-140`) — but this is application layer, not `ContextBuilder` |
| I | Search/expand restore after compaction | n/a | 3 search hits; `expand` returns full original text (`matches_raw=True`) | — | Original transcript remains searchable/expandable at application layer (`context_projection.py:160-266`), but there is **no** expand path for builder snips/collapse blocks (original_index unconsumed) |

Scenario caveat: A/B/C/D/G use synthetic ASCII turns, which makes L1's minimum-gain guard reject snips (snip placeholder is longer than the original) — this is itself a real behavior: for short messages snip is skipped and exclusion wins. Real CJK turns are where L1 fires (live LONG-01/02). The LONG-01-shaped replica probe (CJK turns, window 1024/64, continuation tokens 250) reproduces the live pattern: every build from n≥2 turns on emits one `snip` action, `original_index` 2 entries, `excluded` grows 2 → 54, estimated projection constant 938-939, `snapshot_hash` different per n.

---

## 4. Live-run calibration (real records, no paid calls)

Source: `benchmarks/cache-v2/runs/20261210T133745Z-30638f70/cache-v2/{LONG-01,LONG-02}/` (`calls.jsonl`, `replay.jsonl`, `record/events.jsonl`, `context-diff.json`).

- **LONG-01** (30 turns, window 1024, reserved 64): 30 calls; 29 `context.compaction.completed` events (one per call from call 2 on); every call 1–29: `message_count=4`, `compaction_count=2`, level snip, `entry_count=2`, estimated after 918-927 tokens; untrimmed before grows 1022 → 5653+; `first_changed_message_index=1`, `first_changed_segment=messages`, `common_prefix_bytes=257` (byte-identical prefix = system message only); `session_history_version` distinct 30/30; `baseline_version` identical on all calls (`sha256:ed806501ac8…`) and `baseline_change_reason` empty; `compaction_policy_version=recent-turns-v1:extractive-v1`; provider `cache_read_tokens=384` flat on every call.
- **LONG-02** (23 calls, window 1536): 3 compaction events on calls 2/3/4 (turns 3-5), before 1660/2166/2672 → after 1286/1389/1465; `entry_count=1`; all `strategy=extractive-v1` (L3 collapse blocks visible in replay as `collapse:<sha256>` with 2/4/6 cover entries); 0 events afterwards; 1 `model.failed`/`run.failed` then a successful retry in the same turn; 23 `model.started`, 24 `run.started`; baseline identical across calls; `session_history_version` varies (24 distinct); message counts 3,5,6,6,6,5,5,5; first changed message index 0/3/1….
- **Cross-run**: 0 events with strategy `llm-summary-v1` in either case → **L4 never triggered in 53 live turns**; no summary commit events; no `SESSION_SUMMARY` message appears in replay requests (all history messages are raw or snip/collapse placeholders).
- **OLD baseline comparison** (lead-provided, not re-measured here): no compaction at all and message counts 3 (LONG-01) / 4 (LONG-02); current NEW per-call compaction is a change introduced by the current selection/budget path, not an old behavior.

---

## 5. Findings

Severity classes: CONFIRMED (code + reproducible/live evidence), REPRODUCED (probe), SUSPECTED (code path plausible, not exercised), GAP/NOT IMPLEMENTED, PROVIDER UNKNOWN.

| ID | Severity | Class | Finding | Evidence |
|---|---|---|---|---|
| F-CMP-01 | HIGH | CONFIRMED | **Mode A**: every model call re-derives L1-L3 from full raw history; no previous projection is an input to `build()`. | `builder.py:763-1461`; `history_reader.py:50-160`; `service.py:584,601,2767,2808`; `engine.py:6335`; LONG-01 untrimmed 1022→5653 with 1 event/call |
| F-CMP-02 | HIGH | CONFIRMED | **No persisted/reusable effective projection**: snapshot is per-call and only hash/ref/count/source_versions are journaled; no "current projection" pointer; retry/crash rebuilds from raw. | `engine.py:6499,6535-6546`; grep: `original_index`/`truncation_actions` have no journal writer |
| F-CMP-03 | HIGH | CONFIRMED | **Same raw content is compacted repeatedly**: selected turns rotate (full → snip → exclude) with no consumed-marker; LONG-01 29 events/30 calls, LONG-02 collapse re-emitted 3× with growing cover. | live §4; `probe-long01-replica.json`; `builder.py:1127-1298` |
| F-CMP-04 | HIGH | CONFIRMED | **Trim range drifts per step**: newest-first selection + silent exclusion makes the projection change on every call even with stable instructions; first changed wire message at index 1, 257-byte common prefix → prompt-cache-visible churn. | `builder.py:1127-1156`; `calls.jsonl` fields `first_changed_message_index/common_prefix_bytes` |
| F-CMP-05 | MEDIUM | CONFIRMED/REPRODUCED | **Silent exclusion is the common terminal state**: dropped optional content produces `excluded_refs` only; no compaction event/artifact/index entry when no lossy action is possible (probe B: 14 refs dropped with 0 actions; C: 38; G: 22). Pressure correctly says `llm_summary_required`, but nothing durable records what was dropped. | probes B/C/G (`probe-results.json`); `builder.py:1410-1443`; `budget.py:107-108` |
| F-CMP-06 | HIGH | CONFIRMED | **L4 is unreachable for single-call runs**: proactive summarization requires `loop.model_calls > 0` plus `pressure==LLM_SUMMARY_REQUIRED` and other guards; benchmark creates one Run per user turn, so the first (and only) call can never summarize. 0 L4 events in 53 live turns. | `engine.py:5036-5132` (`model_calls<=0` at `:5061`, attempts cap `:5067`, pressure gate `:5104`); `_MAX_PROACTIVE_SUMMARIES=3` `engine.py:522`; live events |
| F-CMP-07 | HIGH | CONFIRMED | **L4 replacement is not durable across turns** in the live path: summary replaces `session.history` only for the remainder of that Run; next turn re-reads raw transcript. The durable-summary projection exists only at application layer and is not used by the Runtime history call sites in this path. | `engine.py:5600-5689`; `service.py:601,830,1501` vs `2767,2808`; `context_projection.py:67-140` |
| F-CMP-08 | MEDIUM-HIGH | CONFIRMED | **baseline_version is blind to compaction**: digest covers static sources only; it stayed identical across 30/23 calls while history/projection changed; `baseline_change_reason` empty; restore's history-order exception only for completed L4 summary. | `engine.py:7003-7054`, restore `:7073-7157`; live §4 |
| F-CMP-09 | MEDIUM | CONFIRMED | **Compaction artifact identity is per trigger fact, not per projection**: `cmp:{run}:{strategy}:{trigger_ref}`, one event per call; ordinal is event-local; no version/hash of the effective projection exists to reuse or compare. | `contracts/compaction.py`; `engine.py:4894-4940,6501-6529` |
| F-CMP-10 | MEDIUM | CONFIRMED | **Counter/event semantic mismatch**: `calls.jsonl.compaction_count = len(snapshot.truncation_actions)` (2 for one snip event) while the journal emits 1 compaction event per call → "compaction_count" aggregates (e.g. 58) misstate event counts (29). | `engine.py:6544`; live calls/events; lead's counter-vs-event question answered: 2 = 2 lossy block actions, not 2 events |
| F-CMP-11 | MEDIUM | CONFIRMED | **Original-text retention claim is not production-ready**: `build_metadata.compaction.original_index` is never persisted/consumed; snip placeholders carry ref+digest only; there is no expand API from a builder snip/collapse block. Application-layer search/expand works only over the transcript (probe I), independent of compaction artifacts. | `builder.py:1410-1433`; `contracts/context_index.py` docstring vs grep (no consumer); probe I |
| F-CMP-12 | MEDIUM | CONFIRMED | **Repeat-compaction protection is local only**: minimum-gain guards (`builder.py:1264,1277,1290,1350`) and pending deferral prevent wasted actions within one build, but there is no per-session/per-run L1-L3 counter or "already compacted" state; only L4 has an attempts cap (3). LONG-01 shows unbounded per-call churn 29/30. | code + live |
| F-CMP-13 | LOW | SUSPECTED | **Estimator inconsistency across layers**: builder uses calibrated estimator; L4 candidate split and the summary-committed event's `estimated_tokens_after` use legacy `estimate_text_tokens` (chars/2) → before/after numbers in compaction events are not comparable across levels. | `engine.py:5002-5034` (split), `:5608` (after), `:6527` (main after) |
| F-CMP-14 | MEDIUM | SUSPECTED / PROVIDER UNKNOWN | **Adapter continuation replay can bypass snipped content**: when a compatible provider continuation exists, `_render_assistant_message` replays `continuation.payload["content"]` (original full answer) and ignores the snip placeholder content, so the wire prompt can carry original text while the snapshot estimate counts the snip. Not exercised in the live replay set (messages show placeholders), so wire delta not measured. | `backend/src/harness_adapters/model/chat_completions.py:963-1035`; `replay.jsonl` messages |
| F-CMP-15 | LOW | GAP | **Tool-in-history scenarios are not representable** (E/F probes): history contract rejects non-session messages; transcript stores only USER/ASSISTANT entries, so "microcompact already-entered tool result" / "snip completed tool exchange" are impossible by design, not missing code paths. | probe E/F `ContractValidationError`; `builder.py:790`; transcript roles |

Additional observation (not a finding, for the lead's projection/break analysis): the compaction event itself carries no snapshot hash; `model.started` carries `context_snapshot_hash` but not truncation/exclusion details, so an offline consumer cannot tell *which* full-history components a snapshot dropped without reconstructing the builder run.

---

## 6. Gaps and follow-ups

1. **LONG-02 history shrink (SUSPECTED)**: model-visible history drops to 3 entries after the failed/retry turn; not explained by inspected paths. Needs a targeted probe of `history_reader` + journal/admission with retry entries (out of scope here; flagged for Batch follow-up).
2. **Probes E/F not runnable** (by-design gap) — documented honestly above.
3. **L3 collapse probe**: production-scale collapse evidence exists only live (LONG-02 calls 2-4); the synthetic probe was rejected by the saving guard, so no isolated collapse unit-probe was produced.
4. Wire-vs-snapshot measurement with continuation replay (F-CMP-14) was not measured; would need a compatible-provider fixture.
5. This audit did not re-run the benchmark suite (lead's instruction: stop probes, write deliverables). Live numbers are read from the existing run archive under `benchmarks/cache-v2/runs/`.

---

## 7. Reproduction

```powershell
cd .
$env:PYTHONIOENCODING='utf-8'
backend\.venv\Scripts\python.exe backend\.artifacts\cco-p0\compaction\probe_compaction.py
# -> writes probe-results.json next to the script (stdout: full JSON)
```

Artifacts: `backend/.artifacts/cco-p0/compaction/probe_compaction.py`, `probe-results.json`, `probe-long01-replica.json`. Live-run evidence paths and exact fields are listed in §4; the JSON companion (`docs/audits/context-cache-optimization/artifacts/compaction-analysis.json`) carries the machine-readable summary (mechanism table, Mode A/B verdict, live metrics, probe results, findings, gaps).
