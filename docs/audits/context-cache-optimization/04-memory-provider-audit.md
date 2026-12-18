# Audit-04 — Memory & provider refresh (fetch, dedupe, identity, prefix impact)

Status: complete (source trace + deterministic offline probe). Owner: append-auditor.
Production code not modified. No paid model, no network, no real user data; fixtures are synthetic.

Related artifacts:

- `docs/audits/context-cache-optimization/artifacts/memory-provider.json` — 7 provider-refresh
  scenarios with per-build block lists, snapshot hashes, deltas (prefix, moved/modified blocks,
  added/removed components) and the fetch counter.
- Probe script (git-ignored): `backend/.artifacts/cco-p0/append/probe_append.py`
  (`_provider_scenarios`, `_rule_scenarios`); raw stdout in `backend/.artifacts/cco-p0/append/raw/`.
- Reproduce: `cd backend; .\.venv\Scripts\python.exe .artifacts\cco-p0\append\probe_append.py` (exit 0).

## 1. What is fetched, when, and by whom (source path)

Per model call the engine (harness_core/runtime/engine.py):

1. Builds a fresh `ContextProviderRequest` for **this** model call, with a new `model_call_id`,
   `source_allowlist`, `baseline_fragment_versions` and no memory query hint (engine.py:6163-6172;
   `derive_context_provider_request` builder.py:236-267).
2. If any context contributor is registered (`has_contributors`), invokes
   `self._lifecycle.contribute_context(request, ...)` exactly once (engine.py:6210-6214). Only when
   there are **no** contributors does it fall back to the `MemoryReader.query` path
   (engine.py:6174-6199) — the two memory paths are mutually exclusive.
3. Validates the provider result (allowlist, expiry, duplicate refs, baseline removals) and maps it to
   fragment blocks (engine.py:6870-6918). A hard contributor exception fails the run with
   `context_source_unavailable`; `required_failure` fails with its code; only **optional** excluded
   sources degrade to warnings and the run continues (engine.py:6848-6879, 6899-6901).
4. Builds the snapshot with `ContextBuilder.build` (engine.py:6277-6294), i.e. re-assembles the whole
   prompt every call.

The production personal-memory client (`harness_adapters/memory/personal_client.py`) is a contributor:
`contribute()` delegates to `provide()` (lines 143-146). `provide()` performs **three** `reader_query`
calls per model call, one per memory category, with separate token budgets and limits:

| category | memory types | keyword source | limit | budget |
|---|---|---|---|---|
| preference | `preference` | none | 8 | available_tokens // 4 |
| temporary_note | `temporary_note` | none | 6 | available_tokens // 4 |
| long_term | `personal_fact`, `habit`, `interest_hypothesis` | `_hint_keywords(request.memory_query_hint)` | 12 | remaining |

(`personal_client.py:165-192`; `MAX_TOKEN_BUDGET = 20_000`, `MAX_RESULTS = 50`,
`otakuneko_personal/retrieval.py:17-18`; `available_tokens = min(context_limit - reserved_output,
MAX_TOKEN_BUDGET)`, lines 153-156.) Each returned item becomes
`ContextFragment(SourceRef(MEMORY, f"memory:{item.memory_id}"), trust=UNTRUSTED_DATA,
content=f"【{label}】{item.excerpt}", source_version=str(item.version or 1),
expires_at=item.valid_until)` (`personal_client.py:194-214`) and is wrapped in
`ContextProviderResult(fragments=..., warnings=deduped)`.

Key fact feeding the retrieval questions: the engine calls `derive_context_provider_request` **without**
`memory_query_hint` (engine.py:6165-6172), so `request.memory_query_hint is None` in production;
`_hint_keywords(None)` returns `()`, so the long-term category is a bounded L1 list read, not a
keyword/relevance search (`personal_client.py:171, 184-192`).

## 2. Probe results (7 refresh scenarios)

The probe models the provider output content by feeding the real builder the same contribution sets a
provider would return (probe ordinal = fetch ordinal; the fake provider is invoked once per build).
16 provider invocations total; scenario deltas are in `memory-provider.json`:

| scenario | builds | blocks | stable prefix | first changed pos | moved | new | removed | snapshot hashes |
|---|---:|---:|---:|---:|---:|---|---|---|
| S1 identical content each turn | 5 | 4→4→4→4→4 | 4 (all) | — | 0 | — | — | all identical (`sha256:4bc43…`) |
| S2 same content, different order | 2 | 4→4 | 2 | 2 | 2 (A 2→3, B 3→2) | — | — | differ |
| S3 add one memory | 2 | 4→5 | 3 | 3 | 1 (control 3→4) | `memory:memory-b` | — | differ |
| S4 update one content | 2 | 4→4 | 2 | 2 | 0 | — | — | differ (content at pos 2 changed) |
| S5 remove one memory | 2 | 5→4 | 2 | 2 | 2 (B 3→2, control 4→3) | — | `memory:memory-b` | differ |
| S6 provider returns empty | populated 4 → empty 2 | 2 | 2 | 0 | — | `memory:memory-a`, `runtime_control:…notice` | differ |
| S7 failure path / no content | 4→2 | 2 | 2 | 0 | — | same as S6 | differ |

S7 caveat: the probe asserts the **content-path** of an unavailable source (no fragments ⇒ memory and
the `retrieved_context_notice` control disappear). The engine's actual failure semantics are cited from
source, not executed end-to-end here — hard exception ⇒ run FAILED `context_source_unavailable`
(engine.py:6848-6856), required-source failure ⇒ FAILED with the kernel's code (6858-6867), optional
excluded source ⇒ warning `context_sources_unavailable` and the run continues (6899-6901). GAP: no
engine-level fake-kernel failure injection was run (see §6).

## 3. Answers to the 10 audit questions

1. **How often is memory/fragments fetched?** Once per model call: engine invokes the contributor once
   per call (engine.py:6210-6214); the personal provider then issues 3 `reader_query` calls
   (personal_client.py:165-192) plus per-record liveness checks inside retrieval, and the retrieval
   layer may re-read a page with a doubled lookahead (otakuneko_personal/retrieval.py:483-493). No
   run-level reuse: every model call re-derives the request with a new `model_call_id`
   (engine.py:6163-6172). Probe: 16 provider invocations for 16 builds.
2. **Is the provider result frozen for the run?** No. Only the static instruction set (FROZEN policy,
   builder.py:480-486) and the tool-definition baseline (engine.py:6138-6155) are frozen. Memory and
   fragments are re-derived on every build; a memory updated mid-run is visible on the next model call.
   This is *by design* (fresh retrieval) but means "static / semi-static / dynamic" is not a per-run
   snapshot for memory.
3. **Is version detection present?** Yes as data, no as behavior: fragments carry
   `source_version` (personal_client.py:210); the engine builds a source manifest per call
   (`_source_manifest`, engine.py:6928+, called with `track_baseline=True` at 6248-6256) and stores
   `session.baseline_fragment_versions`; it only uses the versions for warnings, e.g.
   `context_source_removed` when baseline refs disappear (engine.py:6895-6896) and trace/telemetry.
   There is no "version unchanged ⇒ reuse previous block/position" logic.
4. **Is there content-hash dedupe?** No. Dedupe is by `(source kind, ref_id)` only:
   duplicate refs inside one provider result are dropped with `context_contribution_conflict`
   (engine.py:6886-6894); rule bindings reject duplicate `source_id` (builder.py:115). Identical bytes
   from two different refs are both injected; identical bytes from the same ref are re-emitted every
   build (Audit-03 F-APP-06). The probe S1 confirms byte-identical output is re-emitted, not deduped.
5. **Where is the first injection position?** Default slot: after the tool exchange, i.e. after all
   `tool_result`/`protocol_exchange` blocks and before policy-placed `dynamic.append` and runtime
   control blocks (builder.py:955-973; `tool_blocks` 968 → `default_memory` 969 →
   `default_fragments` 970 → placed append 971 → trailing controls 972). Probe final layout: instruction
   0, user input 1, tool results 2-5, **memory 6**, workflow 7, mailbox 8, control 9. Rule-placed
   contributions go to their declared `InjectionPoint` instead (Audit-03 R1: position 1 at
   `DYNAMIC_BEFORE_USER_INPUT`).
6. **Can the same memory be injected twice?** Not through the reader+contributor double path —
   those are mutually exclusive (`not has_contributors` gate, engine.py:6162-6174). But cross-mechanism
   duplication is possible and undeduped: (a) a memory retrieved by the `memory.search`/`memory.expand`
   tool is returned to the model as a tool result (`search_tool`/`expand_tool` →
   `_retrieval_tool_projection`, personal_client.py:96-141, 420-443) while the same record's excerpt
   can also be injected as a fragment by `provide` (personal_client.py:148-217) on the same/next step —
   different source kinds, no content dedupe; (b) two different memory ids with identical content are
   both injected; (c) `memory_candidates` (reader path) are not deduped by ref, unlike provider
   fragments (Audit-03 F-APP-05).
7. **How sensitive is the prompt to retrieval order?** Order is structural: category order is
   hard-coded preference → temporary_note → long_term (`personal_client.py:165-175`), and within a
   category it is the reader order. Since `memory_query_hint` is always `None`, long-term reads use
   `list_l1_bounded` order (`ORDER BY created_at, memory_id`, repository.py:2146) with lookahead paging
   (retrieval.py:483-493) — no relevance score. Consequence: a new memory appended later can enter the
   list at the end but push out the oldest at limit 12; deletes shift positions; identical content in a
   different order produces a different prompt (probe S2: prefix 2, two blocks swapped). So the prompt is
   order-sensitive and the order is deterministic per DB state, not stable per conversation.
8. **Does same content have a stable component identity?** At the source level yes:
   `SourceRef(MEMORY, "memory:<id>")` plus `source_version` are stable across fetches and probe S1's five
   builds have identical snapshot hashes. At the builder level there is no exported block id/version
   (Audit-03 F-APP-07); the provider-visible identity is *position*, so identical content retains
   identity only while its position is unchanged. New `ContextBlock` objects are created per build but
   their content hash is identical — identity instability is positional, not content-level.
9. **Does pause/resume refetch?** Yes. Each model call (including the one after resume/retry) derives a
   new provider request with a new `model_call_id` and re-invokes the contributor
   (engine.py:6163-6214); session state persists `baseline_fragment_versions` but no provider result or
   block positions. So resume replays the DB read. Cost: repeat retrieval work;
   Cache effect: **none if output is byte-identical and positions are unchanged** (S1) — refetch alone
   is not invalidation. Note `continuation_reset_pending` after compaction forces degraded history
   (engine.py:6243-6247), which does change the prompt (05's scope).
10. **Is identical-output refetch automatically cache invalidation?** No. Probe S1: 5 fetches over 5
    builds, all 4 blocks identical, all 5 snapshot hashes equal, zero moved/modified blocks. Cache
    invalidation comes only from (i) content/set change (S3/S4/S5: first change at position 2-3),
    (ii) order change (S2: prefix 2), (iii) tool-exchange insertion before the tail (Audit-03
    F-APP-01), (iv) rule-placed insertion (Audit-03 F-APP-04), or (v) the retrieval-notice control
    appearing/disappearing with the `retrieved` flag (S6/S7). Fetch cost ≠ duplicate injection ≠
    identity instability ≠ prefix change — this audit separates the four.

## 4. Findings

### F-MEM-01 — Memory is re-queried per model call with no run-level freeze or cache (fetch cost, not invalidation)
- **Class:** CONFIRMED (source) / REPRODUCED (probe invocation count)
- **Severity:** Medium
- **Evidence:** engine.py:6163-6172 (new request per call), 6210-6214 (one contributor call per model
  call); personal_client.py:165-192 (3 `reader_query` per invocation); probe `provider_fetch_count_total
  = 16` for 16 builds; no memoization field on `_RunSession` for provider output.
- **Mechanism:** every step pays DB/retrieval work even when nothing changed. Output identical ⇒ prompt
  unchanged ⇒ no cache invalidation (S1).
- **Cache impact:** none known on prompt; cost is latency/DB reads. ESTIMATED up to 3 queries + liveness
  checks per model call.
- **Not proven / gaps:** actual DB latency not measured (no live DB in this audit).

### F-MEM-02 — No content-hash dedupe; identical memory re-emitted every build
- **Class:** CONFIRMED (source + probe)
- **Severity:** Medium
- **Evidence:** dedupe only by ref (engine.py:6886-6894; builder.py:115); probe S1 five builds
  identical hashes/blocks (no dedupe needed) but each build reconstructs the block from scratch; S4
  update path re-emits the whole block even though only content changed.
- **Mechanism:** provider result is treated as the authoritative fragment set each call; re-injection is
  inherent. Identical content costs input tokens every call but *can* be cache-read when position and
  order are stable (S1).
- **Cache impact:** token duplication per call (up to allocated fragment budget); cache misses only via
  position/order changes (F-MEM-03/F-MEM-04 and Audit-03).
- **Not proven / gaps:** provider cache boundary unobservable.

### F-MEM-03 — Expiry / optional-source loss silently removes fragments and the retrieval control block
- **Class:** CONFIRMED (source); REPRODUCED for the content-path (probe S6/S7)
- **Severity:** Medium
- **Evidence:** expired fragments are dropped with `context_source_expired` (engine.py:6887-6898;
  `expires_at` from `item.valid_until`, personal_client.py:197-211); baseline removals warn
  `context_source_removed` (6895-6896); the `retrieved_context_notice` control exists only when
  `retrieved` (builder.py:523-529). Probe S6: populated 4 blocks → empty 2 blocks, memory and control
  removed, prefix 2.
- **Mechanism:** a temporary note expiring, or a provider soft-unavailable source between steps, flips a
  block and the trailing control off; when it returns next call they reappear at shifted positions.
  Churn, not just one-time change.
- **Cache impact:** measured in probe (2 blocks/634 tokens removed instantly: memory 369 + runtime-control 265; re-add on recovery shifts
  tail as in S3). ESTIMATED: repeated expiry/recovery cycles cost a cache miss at each transition.
- **Not proven / gaps:** engine hard-failure path not executed (would end the run, not churn).

### F-MEM-04 — Retrieval order is DB-order, not relevance-order (`memory_query_hint` always None)
- **Class:** CONFIRMED (source)
- **Severity:** Medium
- **Evidence:** engine passes no hint (engine.py:6165-6172; `derive_context_provider_request` default
  `memory_query_hint=None`, builder.py:244); personal_client.py:171 `_hint_keywords(None)` → `()`;
  retrieval.py:483-493 and repository.py:2146 (`ORDER BY created_at, memory_id`) for the no-keyword
  path. Probe S2 (same content, swapped order) → snapshot hash differs, prefix 2.
- **Mechanism:** long-term category is "12 oldest L1 rows of the allowed types" bounded by budget, not
  "most relevant 12". A new record enters at the end or displaces the oldest; deletion shifts order;
  different order = different prompt. The relevance-quality question is out of scope, but it makes the
  prompt order unstable across DB mutation.
- **Cache impact:** order change invalidates from position 2 in probe (memory blocks are early in the
  default tail). ESTIMATED: any retrieval reorder costs a tail miss.
- **Not proven / gaps:** whether the missing hint is intentional policy or an oversight needs ADR/contract
  confirmation (not found in this audit).

### F-MEM-05 — Same memory can be shown twice: tool-result projection + provider fragment (no cross-kind dedupe)
- **Class:** SUSPECTED (source-verified mechanism; not executed end-to-end)
- **Severity:** Medium
- **Evidence:** `search_tool`/`expand_tool` return `_retrieval_tool_projection` with
  `excerpt[:600]` + refs (personal_client.py:96-141, 420-443); `provide` injects
  `item.excerpt` as a fragment with `【label】` prefix (personal_client.py:194-214). Both can carry the
  same memory in the same run (tool result from an earlier model call is replayed in the exchange;
  fragment from a later fetch). Dedupe is by ref only and the kinds differ (`TOOL_RESULT` vs `MEMORY`).
- **Mechanism:** model sees the same excerpt as an untrusted tool result and again as a memory fragment.
  Token duplication, possible model confusion; no cache invalidation until positions shift.
- **Cache impact:** duplicate tokens; ESTIMATED excerpt ≤ 600 chars each, bounded by tool-result budget
  and fragment budget.
- **Not proven / gaps:** no probe drove tool call + provider fragment in one engine session (needs the
  engine fake-kernel harness); worth one targeted probe in CCO-P1.

### F-MEM-06 — Identity is stable at source-ref/content level but positional at prompt level
- **Class:** CONFIRMED (probe)
- **Severity:** Low
- **Evidence:** probe S1 all snapshot hashes equal (`sha256:4bc43…`, 5 builds); S2/S3/S5 change hash;
  `SourceRef` ref `memory:<id>` and `source_version` stable (personal_client.py:204-211); orange
  runtime-control block has stable content hash `7958224160587adc…` across builds (Audit-03) yet moves.
- **Mechanism:** provider-visible identity is the message sequence; the builder exports no stable block
  id (Audit-03 F-APP-07). Same content at same position = cache hit (S1); same content at new position =
  miss (Audit-03 F-APP-01).
- **Cache impact:** quantified in Audit-03 (1,609 unchanged tokens moved at final probe call).
- **Not proven / gaps:** none.

### F-MEM-07 — Pause/resume/retry refetch memory; identical output is not invalidation
- **Class:** CONFIRMED (source + probe invocation model)
- **Severity:** Low
- **Evidence:** no provider-result cache on `_RunSession`; request rebuilt per call with new
  `model_call_id` (engine.py:6163-6172); `baseline_fragment_versions` persists only versions
  (engine.py:6563, 6895-6896); probe S1 shows identical refetch = identical snapshot.
- **Mechanism / cache impact:** refetch is a cost and a (bounded) source of nondeterminism only if the
  DB changed between calls; cache invalidation requires content/order/insertion change, not refetch.
- **Not proven / gaps:** resume was modeled as "another model call against persisted session state";
  no real crash/resume was executed (no engine harness here).

### F-MEM-08 — Provider failure policy is fail-closed for hard errors, degrade-and-warn for optional sources
- **Class:** CONFIRMED (source only; probe models only the no-content path)
- **Severity:** Low (policy is sane) / Medium (cache: churn on optional-source recovery)
- **Evidence:** engine.py:6848-6856 (exception ⇒ `context_source_unavailable`, run FAILED),
  6858-6867 (`required_failure` ⇒ FAILED with its code), 6899-6901 (`excluded_sources` ⇒ warning
  `context_sources_unavailable`, remaining fragments proceed).
- **Mechanism / cache impact:** hard failure ends the run (no prompt churn); optional-source loss causes
  block removal and later re-addition (F-MEM-03). Probe S7 is the latter content-path.
- **Not proven / gaps:** no engine-level failure injection executed (GAP); policy is asserted from code
  reading only.

## 5. Cost separation (explicit)

| dimension | observed | cache effect |
|---|---|---|
| Fetch/refetch cost | 1 contributor call + 3 `reader_query` per model call (engine.py:6210-6214; personal_client.py:165-192); probe 16 invocations / 16 builds | none by itself |
| Duplicate injection | identical bytes re-emitted; ~1 fragment set per call; excerpt text duplicated so token count re-billed each call (S1/S4) | only when position stable it is a cache read; otherwise new tokens |
| Identity instability | source refs + content hashes stable; block id/position not stable (builder.py:1509-1524) | positional: moved blocks miss |
| Actual prefix change | (a) tool insertion before tail (Audit-03 F-APP-01); (b) rule insertion (F-APP-04); (c) content/set change (S4/S3/S5, first change pos 2-3); (d) order change (S2, prefix 2); (e) control toggle (S6/S7) | real invalidation |

With `MAX_TOKEN_BUDGET = 20_000` (retrieval.py:18) the fragment tail can be large; the probe's
production-faithful `fragment` series measured 696→1,157→1,609 unchanged-but-moved tokens across tool
steps (Audit-03). Multiplying the same mechanism by a real fragment budget makes the per-step re-billed
tail up to a few thousand tokens — ESTIMATED, to be confirmed against 06/07 raw runs.

## 6. Gaps

- Probe models provider output content against the real builder; it does not run the full engine/kernel
  (`_contribute_context`, required/optional failure, resume) — failure policy is source-cited only.
- No live database/personal service: real L1 sizes, category hit rates and actual tail tokens are not
  measured; numbers above are probe-measured on synthetic fixtures or ESTIMATED.
- The retrieval quality question (hint missing → no relevance ranking) needs contract/ADR confirmation
  for whether it is intentional.
- Cross-mechanism duplication (F-MEM-05) is source-verified but not executed end-to-end; a fake-kernel
  probe should be added in CCO-P1.
