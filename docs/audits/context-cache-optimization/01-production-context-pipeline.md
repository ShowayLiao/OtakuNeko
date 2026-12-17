# 01 — Production context pipeline (Audit-01)

Owner: pipeline-auditor · Task: task-1 (Audit-01 / Audit-02) · Repo HEAD `bde33336` (branch `refactor/unified-tool-registration`)
Companion: [02-context-stability-matrix.md](02-context-stability-matrix.md) · machine copy [artifacts/context-stability-matrix.json](../../artifacts/context-stability-matrix.json)
Evidence runs: NEW `benchmarks/cache-v2/runs/20261210T133745Z-30638f70`, OLD `benchmarks/cache-v2/runs/20261207T073922Z-89c6e701`. Claims marked **[M]** measured from raw records, **[S]** source-only, **[E]** estimate.

Method: trace the real path by source reading (`backend/src/harness_core/**`, `backend/src/harness_host/**`, `backend/benchmark/**`), then verify the provider-visible result from raw benchmark records (`replay.jsonl`, `calls.jsonl`, `record/events.jsonl`, `context-diff.json`). Wire-level proof: `recon3.py` re-renders every recorded internal `ModelRequest` and matches the adapter-recorded `evidence.messages_hash` **121/121 calls, 23/23 cases** (`backend/.artifacts/cco-p0/pipeline/recon3.json`). The benchmark scripted adapter (`benchmark/model_injection.py:266-305`) declares itself a deepseek-compatible profile (`deepseek.chat_completions.thinking.v1`, `max_tokens`, no prompt-cache key), and `replay.jsonl` archives the exact internal `ModelRequest`, so the reconstructed payload is the production gateway payload shape.

## 1. End-to-end chain (real production path)

Execution unit, verified: **one user turn = one Run** (`record/case-summary.json` run_ids; `run.started` per turn). A Run contains the tool loop; consecutive model calls inside it are the unit for "within-run" cache analysis.

| # | Stage | Module · function | Inputs | Outputs | Ownership / side effects |
|---|---|---|---|---|---|
| 1 | User message entry | `backend/src/otakuneko/.../session service` HTTP layer → `SessionService.chat` (`src/otakuneko/services/session/service.py:2491` per bench trace) | user text, session id, options | admission decision, Run created | application service; persists user message; journal `run.started` |
| 2 | Admission & budget gate | session service admission gate (`service.py:3120` area; run-budget admission in `service.py` admission logic) | budget state, context window, request | admit/reject, `RunRequest` (max steps, tools allowlist) | service owns Run admission; side effect: run record |
| 3 | History freeze (once per Run) | `_history_for_run` (`service.py:2599`) → `SessionHistoryReader` / `SessionContextProjection` (`src/otakuneko/services/session/context_projection.py`) | session id, cursor, summary | frozen history snapshot (messages + refs) | **read external state once per Run**, not per model call; projection persists summary on demand |
| 4 | Memory read (optional) | `AgentRuntime._call_model` (`backend/src/harness_core/runtime/engine.py:6833`) → `MemoryReader.query` port (`src/harness_core/ports/memory.py:16`) | session context, allowlist `memory` | memory candidates + source refs | **per model call if enabled**; external read |
| 5 | Hook/source contributions (optional) | `engine.py:6828-6927` (`_contribute_context`), lifecycle `CONTEXT_CONTRIBUTE` (`src/harness_core/lifecycle/kernel.py`) | provider request, lifecycle registry | context fragments + source rules + warnings | per model call if point configured; fragments validated against `_validate_source_rules` (`builder.py:96`) |
| 6 | Tool-definition freeze | `engine.py:6400-6428` | registry, session context | first-call `tool_definitions` baseline, later calls must match (else `context_baseline_changed`) | per call list + guard; baseline rebuilt from journal on resume |
| 7 | Context assembly | `ContextBuilder.build` → `_assemble` → `_plan` (`backend/src/harness_core/context/builder.py:387,556,763`) | instructions, history, user input, tool defs, memory/fragments, budget, snapshot sources | `ContextSnapshot` (blocks, projected tool definitions, `estimated_input_tokens`, `included_refs`, `truncation_actions`, `build_metadata`) + `snapshot_id=snapshot:{model_call_id}`, `snapshot_hash` | pure in-memory; new snapshot per call (**no incremental assembly**) |
| 8 | Tool projection to adapter form | `ContextBuilder.projected_tool_definitions` / `messages_from_snapshot` (`builder.py`) | snapshot blocks | provider-agnostic messages list + tool defs | pure |
| 9 | Model adapter render | `ChatCompletionsModelGateway._payload` (`backend/src/harness_adapters/model/chat_completions.py:795-850`), `_render_message` (`:877-1031`) | messages, tools, continuations, reasoning, output reserve, stream | provider JSON payload + `request_evidence` (`messages_hash`, `system_prompt_hash`, `tools_hash`, `output_token_limit`, `request_parameters`) | sha256 canonical encoding (`_encoded` at `:216`) |
| 10 | Gateway invoke & usage | gateway client (same file) | payload | response, usage (`prompt_tokens`, `prompt_cache_hit_tokens`, `prompt_cache_miss_tokens`, reasoning) | external network per model call; **only live provider call in system** |
| 11 | Journal commit | `engine.py` model-loop commit (journal `model.started`/`context` events) | snapshot id/hash, source versions, budget, provider id | journal events `context.build.*`, `context.compaction.*`, `context.snapshot.created`, `context.projection.after`, `model.started` | side effect: journal append (persisted; basis for resume baseline reconstruction) |
| 12 | Call record instrumentation | `backend/benchmark/reporting/call_records.py` (`build_call_records`, `_prefix_diagnostics`:628-667) | request + response + events | `calls.jsonl` record (components[], segment hashes, evidence hashes, prefix_diagnostics **normalized/synthetic**) | benchmark-only side effect |
| 13 | Tool execution & loop | `engine.py` tool loop → tool adapters (`harness_adapters/tool_*.py`) | assistant tool_calls | tool results, events `tool.intent/completed` | side effects per tool; next model call re-enters stage 7 |
| 14 | Trace/persistence | `ContextTrace` via `_emit_context_observation` (`engine.py`), journal; benchmark writes `record/events.jsonl`, `calls.jsonl`, `context-diff.json`, `case-summary.json`, `replay.jsonl` | — | read/write points below | trace does not include raw reasoning/secret payloads by default |
| 15 | Run end / next turn | session service | run result | assistant message persisted; next turn starts new Run but **same Session** | cross-run boundary where compaction/summary may replace history |

### Read/write points (persistence boundary)

- **Write:** user/assistant/tool messages + run records (session service, stages 1-2, 15); journal events (engine, 11 / tool loop 13; `*.journal_path`); benchmark artifacts (12,14).
- **Read:** session history at Run admission (3); journal on resume for `context_source_versions` baseline (`_restore_context_baseline`, engine.py:6929 area); memory only via port (4); no DB/network read inside builder.
- **Per model call** (measured from LOGIN tokens & source): history re-projection + token estimation + tool list + (only if configured) memory/hooks. **BENCHMARK MEASURED LIMITATION:** with cache-v2 composition only stages 1-3, 6-13 are active; stages 4-5/5b (memory/fragments) are inactive.

## 2. Four-level context structure (verified)

**(a) Core `ContextBlock` order** — `ContextBuilder` ordered-sequence slots (`builder.py:_plan` / `ordered_sequence`):
`STATIC_SYSTEM_BEFORE` (instruction components) → `STATIC_SYSTEM_AFTER` → `STATIC_TOOLS_EXTENSIONS` (tool definitions baseline) → `SEMI_STATIC_BEFORE_HISTORY` (session summary if any) → collapsed blocks → history turns (oldest→newest) → `SEMI_STATIC_AFTER_HISTORY` → `DYNAMIC_BEFORE_USER_INPUT` → **current user input** → `DYNAMIC_AFTER_USER_INPUT` → reference blocks → tool blocks/observations → default_memory → default_fragments → `DYNAMIC_APPEND` (runtime control tail) → trailing control blocks. Source: `builder.py:387-556`, `_plan` `:763`; constants for zones/injections/lifecycles.

**(b) `ContextSnapshot` component order** = order of blocks above, as seen on the wire. **[M]** Reconciled 121/121: `snapshot.blocks` → messages order = `[system] → [history messages…] → [current user input]`, `projected_tool_definitions` separately. Snapshot fields: `blocks, projected_tool_definitions, estimated_input_tokens, included_refs, source_versions, truncation_actions, build_metadata` (+ `snapshot_id`, `snapshot_hash`), see `src/harness_core/contracts/context.py:1269-1399`.

**(c) Adapter system/tools/messages order** — `ChatCompletionsModelGateway._payload` (`chat_completions.py:795-850`):
1. leading system messages are **merged** into one system message (`_merge_leading_system_messages`, `:809-830`, NEW dirty change): contiguous `role:system` at head joined with `"\n\n"`; a later system message is left alone → provider position of controls stays tail.
2. `messages` list = rendered blocks in snapshot order; `_render_message` (`:877-1031`): user content string vs content-parts (attachments), assistant `content` + optional `reasoning_content` + `tool_calls`, `tool` messages `role/tool_call_id/content`.
3. `tools` = `projected_tool_definitions` rendered as `[{"type":"function","function":{...}}]` (`_tool_definition`, `:1050-1069`), tool schema literal insertion order preserved (`context_scenario.py:154-159` shows the benchmark query schema literal order).
4. Other payload keys (model, stream, temperature, max_tokens, parallel_tool_calls, response_format) appended per profile; request parameters recorded in `evidence.request_parameters` (`_request_evidence`, `:291-339`).

**(d) Provider JSON form** — request body order as emitted by `_payload`; provider tokenization/ordering of the JSON string **PROVIDER UNKNOWN** (client cannot observe). What *is* observable: `request_evidence` hashes + real `prompt_cache_hit/miss` counters. Confirmed client-side invariants: `system_prompt_hash` = sha256 of first system content **after merge** (`:298`), `messages_hash` = sha256 of encoded messages list (`:291`), `tools_hash` only when raw tools present, `output_token_limit` from `max_tokens`, no `prompt_cache_key` (profile does not set `supports_prompt_cache_key`).

## 3. What is rebuilt / re-fetched per model call (measured conclusions)

| Item | Per call? | Evidence |
|---|---|---|
| ContextSnapshot + block list + snapshot hash | **rebuilt full every call** (no incremental assembly) | `builder.py:387,556,763`; LONG-01 30/30 distinct `context_snapshot_hash`/`session_history_version` **[M]** |
| Token estimation of whole input | recomputed each call (chars-calibrated-v2 heuristic) | `model.started` metadata `token_estimator_version=chars-calibrated-v2` **[M]** |
| History re-projection / selection / compaction (snip/collapse/extractive) | every call over full history list | `_plan`; LONG-01 compaction_count 0 then 2 on every later call **[M]** |
| Static instruction text + tool definitions | re-created identically (cheap in-memory), effectively frozen to provider | distinct=1/23 cases; tools_hash constant **[M]** |
| Memory candidates / fragments / hook contributions | **would be** per call if configured | source gates only (`engine.py:6828,6833`); zero components in 121 live calls (**implemented-disabled**) **[M/S]** |
| Session history read from store | **once per Run** (not per model call) | `service.py:2599`; in-run appends come from loop memory **[S]** |
| Provider request | new request each call (append-only in stable cases, rewritten when compaction triggers) | wire pairs in 02 |

## 4. Journal / ContextTrace / persistence

- Engine writes structured `ContextObservation` events through `_emit_context_observation` (snapshot created, compaction before/after, projection after) and journal `model.started` with `snapshot_id/hash`, `context_budget` (`token_estimator_version`, `context_window_source`, limits, reserve), `context_source_versions` (session history version, fragment versions, memory scope version, tool baseline version, compaction policy version). **M** from `record/events.jsonl`.
- Benchmark persists raw internal request+response in `replay.jsonl`; `calls.jsonl` records normalized `components[]`, `context_segment_hashes`, `request_evidence` hashes, provider usage and float/normalized `prefix_diagnostics`; `context-diff.json` has the logical component diff; `case-summary.json` lists per-case run ids (including runs whose model call failed — those are events-only and have no `calls.jsonl` record: LONG-02 24 runs vs 23 calls **[M]**).
- Trace/journal deliberately exclude raw provider payload by default (source: observation builders); `replay.jsonl` is benchmark-only internal archive.

## 5. Findings (class / severity / evidence)

- **P1 CONFIRMED / High — ContextBuilder does not assemble incrementally.** `build`→`_assemble`→`_plan` produce a fresh snapshot per model call (`builder.py:387,556,763`; `snapshot_id` per `model_call_id`), proven by 30/30 distinct snapshot hashes in LONG-01 **[M]**. Cacheability comes from append-only *inputs*, not incremental assembly.
- **P2 CONFIRMED / High — Static prefix is genuinely frozen** (instruction + tool definitions), the only provider-cached region in long cases: 384 hit tokens on LONG-01 calls 2-30, system/tools hash distinct=1 in 23/23 **[M]**.
- **P3 CONFIRMED / High — Compaction re-projection rewrites history and breaks the provider prefix.** NEW LONG-01: 29/29 across-turn REWRITEs, median wire retention 0.1674 (only system survives); snip/collapse markers embed `run-<id>`, digest, char count (`builder._plan`) **[M]**.
- **P4 CONFIRMED / Medium — Assistant elision is invisible to the provider.** Reconstruction proves the wire assistant message is rebuilt from the continuation payload full text (LONG-01 30/30 only match with continuation replay overriding snipped content) **[M]**; snapshot-side elision therefore does not shrink what is sent/cached.
- **P5 CONFIRMED / Medium — Dynamic injections keep tail position** (`dynamic_append` after memory/fragments; reference blocks before trailing controls) → prefix-safe but never cacheable; all such paths are **inactive** in cache-v2 (0 components in 121 calls) so their cost is unmeasured in this run **[S/M]**.
- **P6 CONFIRMED / Medium — Per-step re-fetch surface is small in benchmark**: with composition as configured, only tool-definition listing, full history re-projection and full token estimation happen per call; memory/hook reads are gated and disabled **[S]**.
- **P7 SUSPECTED / Medium — REC-01 within-Run non-append rewrite** (retention 0.078) unexplained by source reading; flag for compaction auditor.
- **P8 CONFIRMED / Low — Failed calls are events-only, absent from calls.jsonl** → per-call share metrics skip them (LONG-02 24 run ids vs 23 calls) **[M]**.
- **P9 EXPECTED / Low — Cross-turn growth/compaction boundaries are owned by session state**, not the builder: after each Run, history persists and is re-selected at next Run; without compaction policy change, cross-run prefix stability is structurally impossible.
- **P10 PROVIDER UNKNOWN / Low** — provider internal token order/cache quantization.

## 6. Gaps

1. Production-only branches (memory candidates, fragments, runtime controls, hooks, summary) were source-traced but not exercised by cache-v2; no measured cost. 2. Tool wire bytes were not independently re-rendered (tools_hash constant verified; schema insertion order inferred from literal). 3. OLD-run wire reconstruction not done; old claims use normalized `calls.jsonl` fields + `context-diff.json`. 4. REC-01 rewrite not root-caused. 5. Provider cache block quantization unknown. 6. `service.py` line numbers are from the bench trace/dirty tree (HEAD dirty at run time), treat ±few lines.

## 7. Repro

```powershell
$env:UV_CACHE_DIR=".uv-cache"
& backend\.venv\Scripts\python.exe backend\.artifacts\cco-p0\pipeline\recon3.py   # 121/121 wire hash match
& backend\.venv\Scripts\python.exe backend\.artifacts\cco-p0\pipeline\probe2.py   # static/cache/pairs/events -> probe2.json
```
