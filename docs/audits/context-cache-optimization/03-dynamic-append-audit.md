# Audit-03 — Dynamic append / incremental assembly (HIGHEST priority)

Status: complete (offline probe + source trace). Owner: append-auditor.
Git HEAD at audit start (from README §2): `bde33336`, branch `refactor/unified-tool-registration`, dirty worktree.
Production code was not modified. No paid model, no network.

Related artifacts (machine-readable):

- `docs/audits/context-cache-optimization/artifacts/dynamic-append.json` — every build's block list
  (source, order, content hash, token estimate, injection metadata), per-build delta (stable prefix,
  first changed position, moved/modified blocks, new/removed components), plus the source-rule probe.
- Probe script (git-ignored): `backend/.artifacts/cco-p0/append/probe_append.py`; raw redirected
  stdout under `backend/.artifacts/cco-p0/append/raw/`.
- Reproduce: `cd backend; .\.venv\Scripts\python.exe .artifacts\cco-p0\append\probe_append.py`
  (exit 0; last run 2026-12-11 15:26 local, ~1 s, no model/network).

## 1. Question and method

Question: does `dynamic.append` behave as **Mode A** — a category-style rebuild in which an unchanged
Memory/Fragment block shifts when a new tool exchange is inserted before it — or **Mode B** — a true
tail append in which existing blocks keep position?

Method: deterministically drive the **real production assembly path** (`harness_core.context.builder.
ContextBuilder`, `harness_core/contracts/context.py` types) with real `SourceRef`/`ContextFragment`/
`CallObservation` objects and no model. Fixed 12-step sequence required by the task:

User Input → Assistant Tool Call 1 → Tool Result 1 → Memory Contribution A → Assistant Tool Call 2 →
Tool Result 2 → Workflow Contribution A → Assistant Tool Call 3 → Tool Result 3 → Mailbox Fixture A →
Assistant Tool Call 4 → Tool Result 4.

Three series were run against the same sequence because the engine selects two different prompt-shaping
modes and the production personal-memory contributor uses the fragment path:

| series | mode | how tool exchange is produced | production analogue |
|---|---|---|---|
| `default` | reasoning disabled | `observations` → `USER` tool envelopes (builder.py:875-885) | non-reasoning model, legacy observation rendering |
| `exchange` | reasoning enabled | `protocol_exchange` `ASSISTANT`+`TOOL` messages (builder.py:869-873) | reasoning model with private-continuation replay |
| `fragment` | reasoning disabled | observations, but Memory A as a `SourceKind.MEMORY` `ContextFragment` | personal-memory contributor path (`personal_client.provide`, personal_client.py:148-217) |

`fragment` is the production-faithful series for the audited personal-memory client; `default`/`exchange`
bound the two exchange modes. Each build records: block id (none exported, see F-APP-07), content
SHA-256 prefix, order position, logical injection position (`InjectionPoint`), actual request position,
whether existing blocks moved/modified, new/removed components, first-changed position, and whether
call N is a stable prefix of call N+1 (no compaction/revert/permission change occurred).

## 2. Verdict — **Mode A (category-style rebuild), CONFIRMED**

Decisive probe result (`fragment` series, production-faithful; `dynamic-append.json`):

| call | step | blocks | stable prefix blocks | first changed pos | moved existing blocks | unchanged-but-moved tokens |
|---:|---|---:|---:|---:|---:|---:|
| 3 | Tool Result 1 | 3 | 2 | 2 | 0 | 0 |
| 4 | Memory Contribution A | 5 | 3 | 3 | 0 | 0 |
| 6 | Tool Result 2 | 6 | **3** | 3 | **2** | **696** |
| 7 | Workflow Contribution A | 7 | 5 | 5 | 1 | 265 |
| 9 | Tool Result 3 | 8 | **4** | 4 | **3** | **1157** |
| 10 | Mailbox Fixture A | 9 | 7 | 7 | 1 | 265 |
| 12 | Tool Result 4 | 10 | **5** | 5 | **4** | **1609** |

Final `fragment` build (10 blocks, 4,363 estimated block tokens):

```
0 instruction      (system, static.system.before, frozen)
1 user_input
2..5 tool_result inv-tool-1..4        <- grows to the FRONT of the dynamic tail
6 memory:memory:memory-a              <- identical content every call, position shifts +1 per tool result
7 context_provider:workflow-a
8 mailbox:mailbox-a
9 runtime_control:control:retrieved_context_notice  (dynamic.append, moves too)
```

Concretely: each new tool result is inserted at position `2+N` (end of the tool exchange), and the
unchanged Memory A block moves 3→4→5→6 across calls 3→6→9→12 (`memory:memory:...` `content_sha256`
stays `cf83964721fa653b…`; only its position changes). The stable prefix therefore *shrinks* whenever a
tool result lands (call 6: prefix 6 blocks → 3; call 9: 7 → 4; call 12: 9 → 5). That is Mode A by
construction, not a tail append.

Structural cause (source): `ContextBuilder._plan.ordered_sequence` (builder.py:955-973) emits
`*tool_blocks` (line 968) **before** `*default_memory` (969) and `*default_fragments` (970), then
policy-placed `dynamic.append` blocks (971) and runtime control blocks (972). Contributions without an
explicit `ContextSourceRule` are exactly the "default" slots at 969-970, i.e. **after the growing tool
exchange**. The engine passes the personal-memory fragments with no placement rules
(`personal_client.provide` sets no `context_rules`; engine.py:6210-6218 forwards only kernel bindings),
so production personal memory always takes the default slot.

The `default` series behaves identically (final 10 blocks, 4,301 tokens, same mode), and the `exchange`
series confirms the same shift even when the assistant tool-call message itself is part of the prompt
(final 14 blocks, prefix 9 at call 12, 4 moved blocks / 1,547 unchanged tokens).

## 3. Assembly map (verified, with lines)

- Fixed slots: instruction → placed static.* → placed semi-static.before_history → collapsed blocks →
  history turns → placed semi-static.after_history → placed dynamic.before_user_input → current user
  input → placed dynamic.after_user_input → reference blocks → **tool_blocks** → **default_memory** →
  **default_fragments** → placed dynamic.append → trailing runtime-control blocks (builder.py:955-973).
- Tool exchange rendering: non-empty `protocol_exchange` replaces legacy observation rendering and is
  authoritative (builder.py:869-873); otherwise observations become `USER` envelopes
  (builder.py:875-885).
- Runtime control: `control:retrieved_context_notice` exists iff memory/fragments are present
  (`retrieved` flag, builder.py:523-529) and is emitted at `InjectionPoint.DYNAMIC_APPEND`
  (builder.py:501-503). Its docstring claims it stays outside the static prefix "so provider prefix
  caching is not invalidated by per-call budget/continuation state" (builder.py:516-520) — true for the
  static prefix, but the block still shifts when tool results are inserted before it (probe call 6:
  control moved 4→5; call 12: 9→10).
- Source placement rules: every block with a matching `ContextSourceRule` is grouped per
  `InjectionPoint` and re-sorted by `(order, source_id)` **from scratch on every build**
  (builder.py:942-953). Same-source multi-contributions keep contribution order (stable sort; probe R2).
- Block metadata: only instruction blocks, session-summary blocks and runtime-control blocks get
  `semantic_type`/`zone`/`injection_point`/`lifecycle`/`update_policy` (builder.py:467-506, 1343-1345).
  The generic `_block()` (builder.py:1509-1524) leaves all of them `None` — so ordinary dynamic blocks
  carry no exported block id, no version, no logical injection point (see F-APP-07).

## 4. Findings

### F-APP-01 — New tool results are inserted before Memory/Fragment contributions; unchanged tail shifts (Mode A)
- **Class:** CONFIRMED (REPRODUCED via probe; mechanism traced in source)
- **Severity:** High
- **Evidence:** builder.py:955-973 (`*tool_blocks` 968, `*default_memory` 969, `*default_fragments` 970);
  probe `series.fragment` calls 6,9,12 (memory enters at call 4); `dynamic-append.json` deltas (prefix 3/4/5; moved 2/3/4;
  unchanged moved tokens 696/1,157/1,609). Memory A `content_sha256` `cf83964721fa653b…` constant while
  position 3→4→5→6.
- **Mechanism:** the tool exchange grows left-to-right at the front of the dynamic tail; every
  un-placed memory/fragment/runtime-control block sits behind it and therefore slides right on each tool
  result. Identical bytes, new position.
- **Cache impact:** measured in probe: at call 12, 1,609 of 4,363 block tokens (36.9 %) are
  identical-content blocks that moved; with a real provider prefix cache everything after the new
  tool block's insertion point is a miss, so those 1,609 tokens are re-billed per step on top of the
  genuinely new tool result (572 tokens). Est. with production fragment budgets: tail size is bounded by
  the contributor budget (personal_client available-token split; `MAX_TOKEN_BUDGET = 20_000`,
  otakuneko_personal/retrieval.py:18) so re-billed tail can be up to several thousand tokens per call
  (ESTIMATED from budget; not measured on a live provider).
- **Not proven / gaps:** provider-internal prefix matching is unobservable (client JSON order ≠ provider
  cache boundary); the probe measures reconstructed prompt order only. Exact production tail size needs
  the live/raw runs owned by 06/07.

### F-APP-02 — `ContextUpdatePolicy.APPEND` metadata does not mean append-only behavior
- **Class:** CONFIRMED
- **Severity:** Medium
- **Evidence:** rule defaults `injection_point=DYNAMIC_APPEND`, `update_policy=APPEND`
  (contracts/context.py:246-260); runtime control blocks set `update_policy=APPEND`
  (builder.py:501-506); but every build re-composes the full block sequence from current state
  (builder.py:955-973) and there is no retained-position or append cursor anywhere in `ContextBuilder`.
- **Mechanism:** `APPEND` is a declared contract/lifecycle intent consumed by metadata consumers; the
  builder behavior is a full rebuild ("category-style"), so the declared policy and the actual provider-
  visible ordering diverged.
- **Cache impact:** none by itself; it explains why the contract work did not produce a stable prefix —
  the expression was implemented as metadata, not as assembly behavior.
- **Not proven / gaps:** whether any downstream consumer (trace, compaction, inspector) relies on
  `APPEND` semantics was not audited here.

### F-APP-03 — Assistant tool-call messages: invisible in non-reasoning mode, empty-content placeholder in exchange mode
- **Class:** CONFIRMED (REPRODUCED)
- **Severity:** Medium
- **Evidence:** `default`/`fragment` series calls 2/5/8/11 are **bit-identical** to the previous build
  (`snapshot_hash` unchanged, `blocks_identical=true`); exchange series calls 2/5/8/11 add a
  `model_output:model-call-N` block with `content_sha256=e3b0c44298fc1c14…` (SHA-256 of the empty
  string) and `token_estimate=244` each. Source: `_record_model_exchange` returns early when
  `ReasoningMode.DISABLED` (engine.py:5874-5875); a non-`None` `continuation` bypasses the braces
  (engine.py:5887-5896); exchange rendering builder.py:869-873.
- **Mechanism:** without a continuation the client must reconstruct the call sequence from its own
  exchange; with a continuation the assistant block is emitted with no text content, so its 244-token
  cost is message-wrapper/scaffolding, not payload. The tool-call args live in `assistant_tool_calls`
  metadata (not part of `content`), which is what a provider adapter would serialize.
- **Cache impact:** exchange mode pays ~244 tokens/call of empty envelope (4 calls ≈ 976 tokens in
  probe), and each such block insertion shifts memory/control (F-APP-01). Non-reasoning mode: no context
  change at all for the assistant step (cache-neutral).
- **Not proven / gaps:** whether `assistant_tool_calls` args are emitted to the provider verbatim is the
  adapter's contract (07); not re-verified here.

### F-APP-04 — Source-rule sorting is batch-scoped and re-sorted every build; a later lower-`order` insertion jumps *before* existing content
- **Class:** CONFIRMED (REPRODUCED)
- **Severity:** High (when rules are used)
- **Evidence:** builder.py:942-953 (`sorted(entries, key=(order, source_id))` per injection point, built
  per call from that build's contribution set). Probe `rules.later_lower_order_insertion`: build 1 =
  `[instruction, memory-A(order 10), user_input, control]`; after adding `memory-B(order 5)` the order
  becomes `[instruction, memory-B, memory-A, user_input, control]` — stable prefix collapses 3→1,
  first changed position 1, 3 existing blocks moved. `rules.determinism_same_inputs.hash_equal=true`
  (same inputs ⇒ same snapshot); `rules.same_content_different_order.hash_equal=false` (order is part of
  identity).
- **Mechanism:** priority is `(order, source_id)` ascending; "higher priority" = smaller `order`;
  insertion of a smaller-order contribution in a later build pushes previously placed content right.
  Sorting is over the current build's contributions only — not a persistent ordered list — so relative
  order is stable only while the contribution set and its `(order, source_id)` keys are unchanged.
- **Cache impact:** measured: rule-placed insertion at position 1 discards essentially the whole prompt
  prefix (stable prefix 1 block in probe). Every build is deterministic, but incremental stability
  requires stable (set, insertion point, order) — see §5.
- **Not proven / gaps:** in the audited production composition the personal-memory contributor supplies
  no `context_rules` (engine.py:6210-6218 forwards only kernel bindings), so real traffic likely uses
  default slots (F-APP-01) rather than rules; rule behavior is reachable through registered source
  rules and must be considered for future contributors.

### F-APP-05 — Same-source multi-contributions are not deduplicated
- **Class:** CONFIRMED (REPRODUCED)
- **Severity:** Low
- **Evidence:** probe `rules.same_source_multi_contribution`: two Memory A bodies with the same
  `SourceRef(MEMORY, "memory-a")` are both emitted (`[instruction, user_input, memory-a, memory-a,
  control]`), in contribution order, both default and rule-placed.
- **Mechanism:** `default_memory`/`default_fragments` are plain lists; `_validate_source_rules` only
  checks rule bindings (builder.py:906-916) and the rule-slot sort is stable, so duplicates survive.
  The engine (`_contribute_context`) drops duplicate `ref_id`s only across the *provider result*
  (engine.py:6886-6894) and the memory-reader path is disabled when contributors exist
  (engine.py:6174) — it does not dedupe `memory_candidates` from the reader path, nor duplicates inside
  `fragments` when the provider returns them with the same ref in one result (that case *is* dropped).
- **Cache impact:** duplicated tokens at a shifted position; low in audited path.
- **Not proven / gaps:** provider (personal memory) dedupes by category so real duplicates are unlikely
  from `provide`; the reader path has no dedupe but is mutually exclusive with contributors.

### F-APP-06 — "Deterministic" ≠ "incrementally stable": same inputs rebuild identically, bigger inputs shift the tail
- **Class:** CONFIRMED (REPRODUCED)
- **Severity:** Medium
- **Evidence:** `rules.determinism_same_inputs.hash_equal=true`; `series.fragment` calls 6/9/12 shift
  prefix 2→3→4→5 as tools arrive; S2-style reorder probe (Audit-04) shows same content with swapped
  order changes snapshot hash (prefix 2). Content hashes of the moving blocks are unchanged across
  builds.
- **Mechanism:** build output is a pure function of (instruction, history/exchange, contributions,
  rules, budget). It is deterministic per input; any new tool message inserted before the dynamic tail
  changes positions of unchanged blocks. Determinism gives reproducibility, not cache stability.
- **Cache impact:** the observed 36.9 % tail movement at the final probe call is the direct cost; see
  F-APP-01. This is the distinction the Ctx-P1..P7 "stable prefix" acceptance did not measure.
- **Not proven / gaps:** measured on reconstructed prompt only.

### F-APP-07 — Ordinary dynamic blocks export no block id / semantic type / injection point; only instruction/summary/control do
- **Class:** CONFIRMED
- **Severity:** Low
- **Evidence:** probe: `block_id=None`, `semantic_type=None`, `injection_point=None`, `zone=None` for
  all but the instruction (`static.system.before`) and the runtime-control block (`dynamic.append`)
  (`dynamic-append.json` rows). Source: `_block()` builder.py:1509-1524 sets only role/content/trust/
  source/token estimate/metadata fields from the message; the enrichment is applied only in
  `_instruction_blocks` (467-487), `_runtime_control_block` (489-506) and the summary path (1343-1345).
- **Mechanism:** block identity for caching/observability is the `SourceRef("<kind>:<ref_id>")` +
  emitted sequence, not a stable block id; position is the only ordering key.
- **Cache impact:** none directly; it prevents reliable per-block cache-attribution in traces and is a
  prerequisite for a "pinned prefix + append tail" implementation (need stable block identity).
- **Not proven / gaps:** the snapshot hash does encode order, so identity changes when position changes;
  this is exactly the instability above.

### F-APP-08 — Static instruction prefix and tool-definition baseline are genuinely frozen (EXPECTED, not a defect)
- **Class:** EXPECTED
- **Severity:** Low
- **Evidence:** instruction blocks emitted with `ContextUpdatePolicy.FROZEN` (builder.py:480-486);
  tool definitions captured once (`session.tool_definitions`) and a change fails the run with
  `context_baseline_changed` (engine.py:6138-6155); probe shows blocks 0-1 stable across all 12 builds
  of every series.
- **Mechanism / cache impact:** positive — the only cheap, stable part of the prompt is the static
  head; it does not offset the dynamic-tail movement.
- **Not proven / gaps:** none.

## 5. Answers to the ordering sub-questions

1. **Batch-scoped or full re-sort?** Full re-sort per build, batch-scoped over that build's
   contribution set: rule-placed contributions are grouped per injection point and sorted by
   `(order, source_id)` every build (builder.py:942-953). No persistent order is retained between
   builds.
2. **Later high-priority insertion before existing content?** Yes — smaller `order` sorts first;
   probe R1 shows a later-added `order=5` contribution jumping ahead of an existing `order=10`
   contribution, moving 3 existing blocks and collapsing the stable prefix to 1.
3. **Same-source multi-contribution stability?** Both contributions are kept, in contribution order
   (stable sort); no dedupe, no instability beyond the inherited order (probe R2).
4. **Determinism across pause/retry/resume?** The build is deterministic for identical inputs
   (R3 hash equal). Pause/retry/resume are *not* position-preserving: each model call rebuilds from
   current session state (engine.py:6230-6291) with no persisted block positions, so a resumed or
   retried call whose contribution set/order differs lands differing positions. Determinism ≠
   incremental stability.

## 6. Gaps

- Provider-internal cache boundaries are unobservable; all "cache impact" numbers are reconstructed
  prompt-token counts and are labelled measured-in-probe / estimated-for-production.
- Probe uses `memory_candidates` for the `default`/`exchange` series (engine reader path) and the
  fragment path for `fragment`; the production personal-memory contributor uses fragments, covered.
- No budget-pressure (truncation/compaction) interaction was probed here — compaction ownership is 05.
  Memory/fragment blocks are placeable, not pinned (builder.py:897-911), so truncation can alter the
  tail; not proven by this probe.
- No live baseline capture for the tail cost; cross-check with 06/07 raw records.
