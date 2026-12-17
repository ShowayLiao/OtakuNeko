# 02 — Context stability matrix (Audit-02)

Owner: pipeline-auditor · Task: task-1 (Audit-01 / Audit-02) · Repo HEAD `bde33336` (branch `refactor/unified-tool-registration`)
Evidence runs: NEW `benchmarks/cache-v2/runs/20261210T133745Z-30638f70`, OLD `benchmarks/cache-v2/runs/20261207T073922Z-89c6e701`
Machine-readable copy: [`artifacts/context-stability-matrix.json`](../artifacts/context-stability-matrix.json)
Probes (reproducible): `backend/.artifacts/cco-p0/pipeline/probe2.py`, `recon3.py`; outputs `probe2.json`, `recon3.json`.

Execution unit (verified): one benchmark **user turn = one Run** (`record/case-summary.json` run_ids; `run.started` per turn). The model calls inside a Run are the tool loop. "Run stability" below = consecutive calls within one Run; "cross-run stability" = across turns/Runs that share one Session. Rotate scope per claim.

## Method

1. **Byte-exact wire reconstruction.** `recon3.py` reloads `replay.jsonl` requests, de-normalizes `run-<id>`/`inv-<id>` placeholders (plain history, collapse entries, continuation refs), renders messages exactly like `ChatCompletionsModelGateway._render_message` (`backend/src/harness_adapters/model/chat_completions.py:877-1031`) and compares SHA-256 with the adapter-recorded `evidence.messages_hash`. **121/121 calls across all 23 cases match byte-exact.** Without this, every "prefix retention" number would be a client-side approximation.
2. **Static freeze.** Per case and per call: `request_evidence.system_prompt_hash`, `request_evidence.tools_hash`, `context_segment_hashes.{system_prompt,tools}` distinct counts (`probe2.json` → `static` / `old_static`).
3. **Provider cache telemetry.** Per-call `provider_usage.prompt_cache_hit_tokens` / `prompt_cache_miss_tokens` from `calls.jsonl` (real provider usage; ratios = case totals).
4. **Wire prefix retention.** For each pair of consecutive provider-visible payloads: IDENTICAL / APPEND (previous messages are a strict prefix) / REWRITE, with first-difference attribution and retention = retained wire bytes / previous wire bytes (`probe2.json` → `wire_pairs`, `pair_summary`).
5. **Logical diff cross-check.** `context-diff.json` (`backend/benchmark/context_diff.py:180-226`) is a *logical component diff*, not a provider message/token prefix; it is used only where noted.

## Matrix

Status legend: **PA** production-active in the 121 live calls · **ID** implemented but disabled in cache-v2 composition · **TO** test-only/fixture · **NI** not implemented. Zone/placement/lifecycle names follow `backend/src/harness_core/context/builder.py` (ordered-sequence slots, block zones/injections). Provider position = position in the wire payload; provider-internal token order is unobservable (**PROVIDER UNKNOWN**).

| # | Component | Status | Zone | Placement | Lifecycle | Refresh / Update | Build freq | Fetch freq | Run stability | Cross-run stability | Provider position | Compression policy |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| C01 | Base instruction | PA | STATIC | system_before | GLOBAL | FROZEN | every call rebuilds block list from frozen text (`builder.py:387,467`) | none (profile/config) | byte-identical all calls (`system_prompt_hash` distinct=1 in 23/23) | identical OLD vs NEW; same across all cases (`93c684c5…`) | `messages[0]` system (merge at `chat_completions.py:830`) | none |
| C02 | Profile instruction | ID | STATIC | system_before | GLOBAL | FROZEN | swap-in only if `profile.system_instruction` (`engine.py:662`) | per admission (`engine.py:10546`) | frozen | stable per profile | `messages[0]` system | none |
| C03 | Trust boundary | ID | STATIC | system_before | GLOBAL | FROZEN | separate component only if configured (`builder.py:350`) | none | frozen | stable | inside `messages[0]` | none |
| C04 | Extension protocol | ID | STATIC | system_before | GLOBAL | FROZEN | separate component only if configured | extension digest at admission (`kernel.py:343`) | frozen | stable while registry digest unchanged | inside `messages[0]` | none |
| C05 | Configured instruction | ID | STATIC | system_before | GLOBAL | FROZEN | only when instruction_components passed | none | frozen | stable | inside `messages[0]` | none |
| C06 | Native tool definitions | PA | STATIC | tools_extensions | GLOBAL | FROZEN | per-call list then frozen to first-call baseline (`engine.py:6400-6428`) | registry.list_visible per call + digest guard | `tools_hash` distinct=1 in 23/23 | identical OLD/NEW + across cases (`c43744dd…`) | top-level `tools`; provider-cached with system | none |
| C07 | MCP tool definitions | ID | STATIC | tools_extensions | GLOBAL | FROZEN | same slot; benchmark registry has no MCP tools | per-call list_visible | frozen when present | stable while adapter set unchanged | `tools` | none |
| C08 | Session summary | ID | SEMI_STATIC | before_history | SESSION | REBUILD | only on proactive-summary pressure (`engine.py:5036,5208`) | projection/save on demand (`context_projection.py:141`, `service.py:2871`) | rewritten on regeneration | new digest per regeneration | summary message before history | is the compaction product |
| C09 | Session index / transcript search | ID | n/a | none in context | RUN | n/a | not injected; tool surface only (`conversation_search.py:99,231`) | tool call only | n/a | n/a | none | n/a |
| C10 | Session history (frozen history window) | PA | SEMI_STATIC | history slot | SESSION | APPEND + per-call selection/compaction | history read once per Run (`service.py:2599`); engine appends in-run; builder re-projects entire list every call (`builder.py:556,763`) | transcript read per Run admission (SessionHistoryReader / SessionContextProjection) | append-only within Run **except compaction rewrites**: NEW LONG-01 wire retention median 0.1674, 29/29 REWRITE, only system survives prefix; OLD LONG-01 kept user#1 stable with lcp 2-3 | grows per turn; rewrites at compaction: NOT frozen | `messages[1..n-1]` | L3 `collapse-v1` / L2 `extractive-v1` / L1 `snip-v1`; markers embed run ids+digests ⇒ text changes when refs change |
| C11 | Current user input | PA | DYNAMIC | dynamic_before_user_input | RUN | APPEND | per call | from admitted request | constant in Run | changes per turn (by design) | last user message | never |
| C12 | Input references / attachments | ID | SEMI_STATIC | reference_blocks / before current user | RUN | APPEND | only when request carries refs | resolved at admission (`service.py:2493`) | constant in Run | per request | user content parts / ref block (`chat_completions.py:899-959`) | none |
| C13 | Assistant output (same Run) | PA | DYNAMIC | assistant in history slot | RUN | APPEND | appended per loop step, re-projected next call | in-memory loop state | append-only within Run (retention 1.0) | becomes session history | assistant messages | collapsible by later compaction |
| C14 | Reasoning / continuation | PA | DYNAMIC continuation (not a block) | `ModelRequest.continuations` | PROVIDER_SESSION | APPEND | catalog per call (`engine.py:5729`), replay in adapter (`chat_completions.py:985`) | session continuation store | replayed byte-identically | preserved across turns | assistant `reasoning_content`; **continuation payload is NOT elided even when message text is snipped** | n/a |
| C15 | Tool calls | PA | DYNAMIC | assistant tool_calls in history | RUN | APPEND | per loop step | in-memory | append-only | becomes history | assistant `tool_calls` | pairing validated (`builder.py:1600`) |
| C16 | Tool results | PA | DYNAMIC | tool blocks/observations after history | RUN | APPEND | per tool completion, re-projected next call | in-memory journal/tool result | append-only within Run (retention 1.0) | persisted into session history | `role=tool` messages | bodies compacted first by L2/L1 |
| C17 | Memory candidates | ID | DYNAMIC | default_memory | RUN | REBUILD | per call when memory_reader + allowlist (`engine.py:6833`) | **would be MemoryReader.query per model call** | not observed | not observed | before trailing controls | extractive allowed |
| C18 | Context fragments (hooks) | ID | DYNAMIC | default_fragments | RUN | REBUILD | per call if lifecycle CONTEXT_CONTRIBUTE point exists (`engine.py:6828`) | per model call | not observed | not observed | before trailing controls | source rules (`builder.py:96`) |
| C19 | Runtime control notice | ID | DYNAMIC | dynamic_append tail | RUN | APPEND | per call when memory/fragments present (`builder.py:489-555`) | none | not observed | not observed | tail after data blocks (never prefix) | none |
| C20 | Budget status | ID | DYNAMIC | dynamic_append tail | RUN | REBUILD | per call with run-budget notice (`engine.py:6014`) | in-memory | not observed | not observed | tail | none |
| C21 | Controller notes | ID | DYNAMIC | dynamic_append tail | RUN | REBUILD | per call (`engine.py:5993`) | in-memory | not observed | not observed | tail | none |
| C22 | Lifecycle hook contributions | ID | DYNAMIC | hooks | RUN | REBUILD | per call when extension points configured (`kernel.py:567`) | per model call | not observed | not observed | tail/mid dynamic slots | per policy |
| C23 | Protocol exchange (native replay) | ID | DYNAMIC | `ModelRequest.protocol_exchange` | PROVIDER_SESSION | APPEND | per call only when negotiated (`engine.py:5793`) | journal cursor | not observed | not observed | not used by deepseek-chat (continuations path instead) | n/a |

## Empirical verification

### 1. Static/Semi-static freeze — measured

- **Within case/run:** `request_evidence.system_prompt_hash` distinct = **1 in 23/23 cases**; `tools_hash` distinct = **1 in 23/23**; `context_segment_hashes.system_prompt` distinct = **1 in 23/23** (NEW run; OLD identical result). Evidence: `probe2.json static` / `old_static`.
- **Cross-run:** system hash `93c684c5…` and tools hash `c43744dd…` are identical in OLD and NEW suites and across all 23 cases — static components are stable even across code revisions of this benchmark (profile/registry text unchanged between runs). Instruction content sha `651a56f5…` matches between old (`instruction:instruction:batch02#1`) and new (`instruction:instruction:base:sha256:1f4876cf…#1`) component ids.
- **Provider-visible consequence (REAL provider telemetry, not client estimate):** `prompt_cache_hit_tokens` for LONG-01 is **384 tokens on calls 2-30 (constant)** — the only cacheable prefix is system+tools. Within-run append cases grow monotonically: CHAT-01 hits `256 → 384 → 384 → 768 → 1024 → 640`; TOOL-03 `384 → 512 → 896 → 1024 → 1152`. Case totals (calls / prompt / hit / ratio, NEW): LONG-01 30/18416/11392/**0.6186**, LONG-02 23/16143/8960/**0.5550**, CHAT-01 6/4726/3456/**0.7313**, CHAT-03 5/3692/2816/**0.7627**, TOOL-03 5/5065/3968/**0.7834**, REC-01 4/6573/2816/**0.4284**. OLD: LONG-01 28/16780/10752/**0.6408**, LONG-02 23/14185/8832/**0.6226**, CHAT-01 5/3180/2048/**0.6440**.

### 2. Wire prefix retention (byte-exact, not the normalized benchmark metric)

- **Within Run:** every transition in every recon-matched case is APPEND with retention **1.0** — except **REC-01**, which has one within-run REWRITE (retention 0.078, `SUSPECTED`, needs compaction-auditor follow-up).
- **Across turns (same Session):**
  - LONG-01: **29/29 REWRITE**, common_message_count = 1 (system only), retention 0.1597–0.3041, median **0.1674** ⇒ every turn re-sends the whole history as a new prefix; provider cache can only serve static 384 tokens.
  - LONG-02: 1 APPEND + 21 REWRITE, median 0.3448 (recon complete: 23/23) ⇒ partially stable anchor + rewritten suffix. OLD LONG-02 used a sliding last-message window; NEW pins an oldest user message + bounded suffix (lead observation; logical `context-diff` differs, see §4).
  - CHAT-01/02/03 and TOOL cases: transitions mostly APPEND with prefix growing (retention 1.0), i.e. multi-turn append cases are stable by construction.
- **Root cause of LONG-01 rewrite (measured):** the snip marker embeds `original_ref=run-<id>:user`, `original_chars`, `digest` (see replay messages); each turn re-snips a different message set, so marker text changes and the prefix breaks after system. Additionally, **assistant history text on the wire is the full continuation payload**, not the snapshot's snip marker (proven by 121/121 reconstruction: LONG-01 assistant snip marker would otherwise never match).
- **Marker/collapse mechanism (source):** L1 snip/L3 collapse are applied during per-call `ContextBuilder._plan` (`builder.py:763`), so the "frozen history" is re-computed on every call from the full history list; there is no persisted frozen prefix.

### 3. Does the builder assemble incrementally? — NO (CONFIRMED)

`ContextBuilder.build` (`builder.py:387`) → `_assemble` (`:556`) → `_plan` (`:763`) build a **new** block list/snapshot per model call; `snapshot_id = snapshot:{model_call_id}` and a new `context_snapshot_hash` are emitted for every call: LONG-01 has **30/30 distinct snapshot hashes and 30/30 distinct session_history_version**; CACHE-APPEND 3/3 distinct. Incremental provider cacheability therefore comes from *append-only inputs*, not from incremental assembly: static blocks are re-created identically each call, history is re-projected in full, and any compaction/re-selection rewrites earlier messages (LONG-01).

### 4. Logical metric cross-check (NOT provider prefix)

`context-diff.json` (e.g. NEW CACHE-APPEND index 0 instruction component `unchanged`, same sha `651a56f5…`) and `calls.jsonl` `common_prefix_bytes/tokens_estimate` use normalized client-side views; `common_prefix_tokens_estimate = common_bytes // 4` excludes system+tools and is *not* comparable to provider `cache_read_tokens`. Example NEW CHAT-01 call 2: `common_prefix_bytes=427`, estimate 106 tokens, `first_changed_segment=instruction`? — see `prefix_diagnostics`; do not mix with provider-usage hit tokens.

## Old vs new contrast (from measured runs)

| Case | OLD behavior | NEW behavior |
|---|---|---|
| LONG-01 | history user#1 sha constant, lcp 2-3, provider hit 384 constant, ratio 0.6408 | history user#1+assistant#1 sha changes **every call**, lcp 1, provider hit 384 constant, ratio 0.6186 — compaction re-projection (collapse markers + snip) rewrote history |
| LONG-02 | sliding last-message window, lcp 1, ratio 0.6226 | stable oldest-user anchor + bounded suffix, lcp 2 steady after compaction, ratio 0.5550 |
| CHAT-01 / TOOL-03 | append, lcp grows with turns | same append behavior; hits grow monotonically |
| CACHE-IDENTICAL / MUTATE-EARLY / MUTATE-TAIL | byte-identical OLD vs NEW | unchanged |

## Findings (class / severity)

- **F1 CONFIRMED / High** — static instruction + tool definitions are truly frozen within a run and across runs; the only provider-cached region in long cases (384 tokens).
- **F2 CONFIRMED / High** — no incremental assembly; full re-projection per call (30/30 distinct snapshot hashes in LONG-01).
- **F3 CONFIRMED / High** — compaction re-projection breaks prefix: LONG-01 29/29 REWRITE, median retention 0.1674; snip/collapse markers embed volatile run refs.
- **F4 CONFIRMED / Medium** — assistant-history elision is ineffective at the provider: continuation replay sends full assistant text (reconstruction requires it).
- **F5 CONFIRMED / Medium** — memory candidates, fragments, runtime controls, budget/controller notes, hook contributions are implemented but inactive in cache-v2 (0 components in 121 calls); their per-call cost is unmeasured here.
- **F6 CONFIRMED / Medium** — dynamic control blocks live at the payload tail (never prefix): prefix-safe but never cacheable, re-sent every call.
- **F8 SUSPECTED / Medium** — REC-01 within-run non-append rewrite (retention 0.078).
- **F11 CONFIRMED / Low** — failed model calls are events-only, excluded from `calls.jsonl` (LONG-02: 24 run ids vs 23 calls) → first-call/share statistics slightly biased.
- **PROVIDER UNKNOWN / Low** — provider internal token order/cache block quantization.

## Gaps (documented, not investigated further per Lead timebox)

1. `tools_hash` was verified constant but tools wire bytes were not independently re-rendered (message reconstruction is byte-exact; tool schema insertion order not proven). 2. OLD-run wire-level reconstruction not completed; old claims rely on `calls.jsonl` normalized prefix fields + `context-diff.json`. 3. REC-01 rewrite not root-caused. 4. Production-only memory/fragment/hook paths were read (composition gates `backend/src/harness_host/composition.py:379`) but cache-v2 cannot exercise them. 5. Provider cache block size/quantization unknown.

## Repro commands

```powershell
$env:UV_CACHE_DIR=".uv-cache"
& backend\.venv\Scripts\python.exe backend\.artifacts\cco-p0\pipeline\recon3.py   # 121/121 wire hash matches
& backend\.venv\Scripts\python.exe backend\.artifacts\cco-p0\pipeline\probe2.py   # static/cache/pairs/events tables (probe2.json)
```
