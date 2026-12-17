# 00 — Executive Summary (CCO-P0)

**Date:** 2026-12-11 · **HEAD:** `bde3333618d14c3e7185208fc6a38da454cd1b73` (branch `refactor/unified-tool-registration`, dirty tree preserved) · **Scope:** read-only audit of production context assembly, live-record forensics, deterministic offline probes. No production code, contract, baseline or dataset was modified; no paid model call was made.

## 1. Question being answered

The Context Management Contract v1 (Ctx-P1…P7) was accepted offline, but the 2026-12-10 live comparison against the 2026-12-07 baseline showed **no cache gain**: 64.93% → 63.21% (+12.94% cache-miss tokens). This audit asks *why*, and what to fix.

## 2. Headline verdict

> **The contract's zone/append vocabulary was implemented largely as labels; the runtime still re-derives context per call, re-fetches dynamic sources per call, and re-projects/compacts history per call. The live cache numbers are explained by request-level content churn and by traffic-composition differences, not by a missing supplier feature.**

Five verified mechanisms account for essentially all of the measured degradation:

1. **Dynamic "append" is classification, not increment** (`F-APP-01`, `F-APP-02`). New tool results are inserted *before* Memory/Context-Fragment/Continuation blocks; already-injected dynamic tail content therefore moves to new positions on most steps. The injected blocks carry `insertion_point=dynamic.append` metadata but the builder's placement rule is not tail-only.
2. **Semi-static is not frozen** (`02 §C10`). Session history is read from the full raw transcript on every model call and re-selected by budget; `FROZEN` contributions are frozen only in content-scope terms (instruction/tool sources), not in the history projection. LONG-01's own history retention median is **0.167** — 83% of raw history is excluded from the request.
3. **Memory/Provider sources refresh per call** (`F-MEM-01`…`F-MEM-04`). The MemoryReader is queried on every model call (no run freeze, no version check, no content hash dedupe); optional-source loss silently removes fragments and a control channel; order is DB order, not relevance. NOTE: identical output → identical (ref, content) identity, so a provider that returns the same response does **not** by itself change the prefix (`F-MEM-06`, confirmed with a 3-turn probe).
4. **Compaction re-projects from full raw history every call** (`F-CMP-01`…`F-CMP-05`). L1–L3 are Mode A: no previous effective projection is accepted as input, no consumed-marker, no projection version. With a 1024 window, LONG-01 re-runs snip on the rotating newest pair 29 times in 30 calls while the model-visible projection stays ~4 messages (~920 tokens) — every call rewrites message index 1. LONG-02's three rewrites on calls 2–4 then **stop**, and stable reuse resumes; that is the Mode-B behaviour the rest of the system lacks.
5. **The provider layer is stable and cache-compatible; the benchmark reporting is not** (`07`, `08`). Rendered static head (system prompt + tools) is byte-identical across all 23 cases in both runs; the wire `prompt_cache_key` is dead code; DeepSeek's automatic cache is server-managed and its reuse unit is opaque (`PROVIDER UNKNOWN`). The published old baseline's `manifest.json` wrongly records the offline fixture model (`scripted-v2`/`benchmark.scripted`) because the old capture predates `_observed_provider` (`baselines.py:291-365`), making the gate's compatibility check report `incompatible` — a **metadata bug**, not a run-type mismatch. All 114/121 measurement calls are live deepseek-chat.

## 3. Independent recomputation of the live comparison (Audit-06)

| Metric | OLD (recomputed) | NEW (recomputed) | Report | Verdict |
|---|---:|---:|---|---|
| Measurement calls (excl. warmup) | 114 | 121 | 114→121 | CONFIRMED exact |
| Input tokens | 85,562 | 92,134 | same | CONFIRMED exact |
| Cache read | 55,552 | 58,240 | same | CONFIRMED exact |
| Cache miss | 30,010 | 33,894 | same | CONFIRMED exact |
| Hit rate | 64.9260% | 63.2123% | 64.93→63.21 | CONFIRMED exact |
| Warmup calls | 50 recorded / 53 actual | 50 / 53 | excluded | boundary difference disclosed |
| Failed (unretried) calls | 3 (`model.failed`, no usage) | 1 | not reported | evidence gap |

On matched calls (identical request digests) old and new behave differently: OLD 26/26 read = its own previous call; NEW only 6/26. The cause is **message-index alignment** on the wire (tool-call IDs and continuation digests normalized; assistant-a1 style anchors at index 1), not provider policy. Full decomposition in `06 §5`: "+996" (LONG-01) = +444 new-side-only turns + 552 matched growth; "+1,830" (LONG-02) = 795 (turns 3/4/5 rewrites) + 1,035 (matched growth/extra history component), leaving **no large unexplained residual** (matched representatives align ±15 tokens; client estimate overstates provider input by ~45–50% systematically).

## 4. Is the existing benchmark able to isolate the change? (Audit-08)

Partially. `cache-v2` measures real provider cache behaviour but: **one Run per user turn** makes the corpus 23 independent runs (warmup then measurement), it excludes failed attempts from call records, it mixes single/multi-turn cases, output limits differ (64/256 recorded; the live gate assumes 128), and no fixed-trajectory recorder exists. It cannot A/B a changed context architecture without re-running live sampling, and the 64–65% "ceiling" must not be treated as a workload constant. The replay infrastructure is **payload replay** (asserts rebuild == digested original, `replay.py:170-177,294-303`), not history replay — so it cannot isolate architecture changes either. `cache-v3` (fixed trajectories, recorded live once, replayable offline through the real builder) is a prerequisite for measuring CCO-P2+.

## 5. Confirmed defects vs open questions (no inflation)

- **CONFIRMED (58):** register rows with source+record evidence — 21 High, 36 Medium, 16 Low, 9 adapter/extension Info; the churn-relevant subset is F-APP 4, F-MEM 4, F-CMP 13, F-ADP 8, F-EXT 6, F-FOR/F-BEN 23. See `10-findings-and-priorities.md` and `artifacts/findings.json`.
- **REPRODUCED by probes:** append-tail shift (`03` recon), LONG-01 rotation replica (`05`), dedupe/identity stability (`04` probes 11a/11d), tabulated deterministic payloads (`07`).
- **SUSPECTED / PROVIDER UNKNOWN:** exact provider prefix accounting & retention (client can only observe `cache_read`), adapter continuation replay possibly bypassing snipped content (`F-CMP-14`), LONG-02 turn-6 shrink anomaly, memory double-injection (`F-MEM-05`).
- **EXPECTED / NOT A DEFECT:** static instruction + tool baseline genuinely frozen (`F-APP-08`); continuation replay byte-identical; scoring-neutral latency definition differences.

## 6. Answers to the acceptance questions (abridged; full in `10 §6`)

1. *Is the builder incremental?* **No** — classification and metadata are contract-compliant; placement and history-projection behaviour is not incrementally stable (`01/02/03`).
2. *Do already-injected dynamic contributions keep their position?* **No**, when a new tool result lands before them (`F-APP-01`); they must move down.
3. *Are Static/Semi-static stable?* Static (instruction/tools) **yes, byte-identical** (93c684c5… across both runs; tools c43744dd…). Semi-static **no** — session history re-derived per call (`02 §C10`).
4. *Does every step refetch Memory/Fragments?* **Yes** (`F-MEM-01`); identical output does not invalidate, but refetch can reorder.
5. *Is the compaction projection reused?* **No** for L1–L3 (`F-CMP-01/02`); L4 is reusable at app layer only, and unreachable in single-call runs (`F-CMP-06/07`).
6. *Why did LONG-02 cost more?* Three required projection rewrites on a 1,536 window (795) + one extra retained history component on matched calls (949) + new-side-only turn (296) − unpaired old turn (210) + failed turn ≈ **1,830**.
7. *Why 29/30 compaction events in LONG-01?* Mode A: allowed = 1024−64 = 960; base cost ≈750–800, so every call must snip; newest pair rotates and is re-snipped; projection still ~920 tokens — compaction never reaches a stable budget (`05 §4`).
8. *Does the adapter keep the intended prefix?* The static prefix yes (deterministic, merged, tools stable); mid-sequence SYSTEM is not merged (deliberate), `prompt_cache_key` unused, and diagnostics report normalized rather than wire bytes (`07`).
9. *Can the benchmark separate architecture from sampling?* **No** (`08`; see §4).
10. *Confirmed vs needing provider validation:* mechanism defects are source+record confirmed; provider prefix/retention accounting stays `PROVIDER UNKNOWN` and needs supplier evidence.
11. *Which changes help cache rather than vocabulary?* P0/P1 in `11`: tail-only append placement, stable history projection (Mode B), memory run-freeze, dedupe/identity, compaction gating with durable effective projection, projection-aware fingerprint, then cache-v3 measurement.
12. *Execution order:* `11 §order` — measurement harness first (CCO-P1), then append/identity (CCO-P2), memory freeze (CCO-P3), projection reuse (CCO-P4), cache-aware gating (CCO-P5), fingerprint criteria (CCO-P6), adapter/diagnostic completion (CCO-P7).

## 7. Compatibility statement

All recommendations are additive: the Context Management Contract v1 Accepted state, the 9 injection positions, class+rule protection (`F-EXT-04`), deterministic `(order, source_id)` ordering, journal recoverability and the mailbox reservation slot are preserved. No cache optimisation may be bought by lowering context correctness or by pinning static prompt padding. No production change is part of this audit.

## 8. Deliverables

`docs/audits/context-cache-optimization/` (this file, 01–11, `artifacts/` with `context-stability-matrix.json`, `per-call-diff.jsonl`, `prefix-analysis.json`, `compaction-analysis.json`, `benchmark-comparison.json`, `dynamic-append.json`, `memory-provider.json`, `findings.json`), consolidated report `docs/reports/Context-Cache-Optimization-Audit.md`, and read-only probes under `backend/.artifacts/cco-p0/` (not committed; `.artifacts` is git-ignored).
