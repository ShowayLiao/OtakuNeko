# Core-P5 — Provider Cache Adapter and Efficiency Metrics

**Status:** implementation complete; the registered Core-P5 gate is **FAIL** because of unrelated existing worktree changes listed below.

## Scope and baselines

This report covers only Core-P5 from [the unified Runtime plan](../superpowers/plans/2026-11-16-unified-runtime-core.md#core-p5-provider-缓存适配与效率指标).

Applicable repository baselines read for this package:

- [`ARCHITECTURE.md`](../../ARCHITECTURE.md)
- [`CONTRACTS.md`](../../CONTRACTS.md)
- [`ADR-0001`](../adr/ADR-0001.md)
- [`MIGRATION.md`](../migration/MIGRATION.md)
- [Batch01–16 plan](../superpowers/plans/2026-10-28-harness-rebuild-batch01-16.md) — workflow and gate rules only; this package is Core-P5, not a Batch01–16 implementation.
- [Core-P4 report](Core-P4.md) — dependency evidence; latest recorded final gate is PASS.

The Core-P5 plan requires offline fake/capture checks first. No live Provider call or fee-bearing evaluation was authorized or run. Real-provider cost, latency, and quality evaluation is **NOT RUN**; this report makes no cache-hit or savings claim.

## Implementation

- Added nullable cache-read, cache-write, cache-miss and explicit micro-USD cost fields to `ModelUsage`. Cache subcounts remain a breakdown of input and are not added to `input_tokens`.
- Added nullable first-token latency to `ModelResponse`. The Chat Completions Adapter measures it only for observable streaming output.
- Added a trusted `supports_prompt_cache_key` profile flag, defaulting to false. The Adapter sends a run-scoped SHA-256 cache key only when the endpoint profile declares support. Snapshot hashes are not used as request-byte fingerprints.
- Persisted per-call latency and ContextSnapshot truncation-action counts in safe Runtime event projections. `RunMetrics` and the offline evaluator report nullable usage/cache/cost/latency values and compaction counts; incomplete or unavailable data remains null.
- Added request-capture coverage for stable message prefix/order and tool-call association, plus a fake Runtime comparison showing cache usage fields do not change the tool execution or final answer.

## Verification record

All Python verification below was run from `backend/` with the locked `backend/.venv` environment. The interpreter check printed `backend/.venv/Scripts/python.exe`.

| Command | Exit | Result |
|---|---:|---|
| `uv sync --locked` | 0 | PASS — locked backend environment synced. |
| `uv run --locked python -c "import os, sys; print(os.getcwd()); print(sys.executable)"` | 0 | PASS — cwd was `backend/`; interpreter was `backend/.venv/Scripts/python.exe`. |
| Focused P5 test red phase: `uv run --locked python -m pytest tests/harness/contracts/test_model_cache_usage.py tests/harness/integration/test_cache_prefix_serialization.py -q -p no:cacheprovider --basetemp .artifacts/pytest-core-p5-red` | 1 | Expected TDD failure before implementation: 11 failed, 1 passed because the P5 fields and cache profile declaration did not yet exist. |
| Focused final P5/regression command: `uv run --locked python -m pytest tests/harness/contracts/test_model_cache_usage.py tests/harness/integration/test_cache_prefix_serialization.py tests/harness/integration/test_batch09_streaming.py tests/harness/security/test_batch10_privacy.py tests/harness/security/test_context_revocation.py tests/harness/acceptance/test_batch10_evaluation.py tests/harness/architecture/test_core_dependencies.py -q -p no:cacheprovider --basetemp .artifacts/pytest-core-p5-final-focused3` | 0 | PASS — 39 passed. Includes the P4 context revocation path. |
| `uv run --locked python -m pytest tests/harness/contracts/test_batch01_contracts.py -k model_response -q -p no:cacheprovider --basetemp .artifacts/pytest-core-p5-modelresponse` | 0 | PASS — 3 passed, 128 deselected; validates the updated ModelResponse fixture. |
| Deterministic offline evaluator: `uv run --locked python scripts/evaluate.py --suite offline --dataset evals/harness/datasets/offline-v1.json --baseline evals/harness/baselines/offline-v1.json --output .artifacts/core-p5-eval-final/result.json --diff .artifacts/core-p5-eval-final/diff.json --fail-on-regression` | 0 | PASS — 10/10 cases; semantic baseline unchanged. |
| Targeted Ruff check and format check on the 12 changed Python source/test/script paths | 0 / 0 | PASS — all checks passed; 12 files already formatted. |
| `uv run --locked python -m mypy src/harness_core` | 0 | PASS — no issues in 75 Core source files. |
| First registered `uv run --locked python scripts/check.py --batch Core-P5` | 1 | FAIL — identified a P5-owned ModelResponse fixture missing nullable fields; fixture was updated. This is resolved in the second run. |
| Final registered `uv run --locked python scripts/check.py --batch Core-P5` | 1 | FAIL — required files PASS; full Ruff check/format, full mypy, and Harness pytest fail on unrelated shared-worktree changes. Pytest: 779 passed, 2 skipped, 10 failed. Wheel build and isolated installation were not reached. |
| Real-provider evaluation | NOT RUN | Separate model-call and fee authorization is required. |

## Changed files

P5 changes:

- `CONTRACTS.md`
- `backend/scripts/batches.json`
- `backend/scripts/evaluate.py`
- `backend/src/harness_adapters/model/chat_completions.py`
- `backend/src/harness_adapters/model/features.py`
- `backend/src/harness_core/contracts/models.py`
- `backend/src/harness_core/events/projector.py`
- `backend/src/harness_core/observability/__init__.py`
- `backend/src/harness_core/observability/metrics.py`
- `backend/src/harness_core/runtime/engine.py`
- `backend/tests/harness/acceptance/test_batch10_evaluation.py`
- `backend/tests/harness/contracts/test_model_cache_usage.py`
- `backend/tests/harness/fixtures/contracts/vertical_slice.json`
- `backend/tests/harness/fixtures/model_protocol/cache_prefix_capture.json`
- `backend/tests/harness/integration/test_batch09_streaming.py`
- `backend/tests/harness/integration/test_cache_prefix_serialization.py`
- `docs/reports/Core-P5.md`

The full gate's unrelated blockers were:

- Ruff check: `backend/src/harness_adapters/state/sqlite.py:917` (`E501`). Ruff format also reports that file and the already-untracked `backend/tests/harness/integration/test_agent_api_sessions.py` need formatting.
- Mypy: `backend/src/harness_core/contracts/session.py:306` missing return and `:352` unreachable statement.
- Pytest failures: `test_contract_round_trip[cancel_command_receipt]`, `test_unknown_major_version_is_rejected[cancel_command_receipt]`, `test_unknown_minor_version_is_accepted[cancel_command_receipt]`, `test_sqlite_v2_journal_migrates_to_identity_schema_and_preserves_owners`, `test_sqlite_schema_v5_migrates_additively_to_v8`, `test_cancel_receipt_replay_reapplies_runtime_cancel`, `test_journal_v6_admission_migration_preserves_v4_data`, `test_v6_journal_migrates_without_losing_existing_runs`, `test_v7_journal_adds_dispatch_state_columns_without_losing_queries`, and `test_journal_admission_dedup_and_active_slot_survive_reopen`.
- The journal migration failures observe schema version 9 while those existing tests expect 8; the cancel-receipt failures observe missing persisted/replayed receipts. These are outside the P5 files above and were left untouched.
- `git diff --check` exit 0.

## Independent review revalidation

The first independent focused pytest rerun omitted `--basetemp` and exited 1 because the environment denied access to `backend/pytest-of-<USER>` while setting up four `tmp_path` fixtures. Re-running with a fresh basetemp under `.artifacts` passed; that exact temporary directory was removed after verifying its resolved path stayed under `.artifacts`.

| Command | Exit | Result |
|---|---:|---|
| Focused P5 pytest selection without `--basetemp` | 1 | FAIL — environment `PermissionError` for four fixtures at setup; no assertion failures. |
| Same focused pytest selection with `--tb=short --basetemp .artifacts/pytest-core-p5-final-review-20261118` | 0 | PASS — 39 passed. |
| `uv run --locked python scripts/evaluate.py --suite offline --dataset evals/harness/datasets/offline-v1.json --baseline evals/harness/baselines/offline-v1.json --output .artifacts/core-p5-review/result.json --diff .artifacts/core-p5-review/diff.json --fail-on-regression` | 0 | PASS — 10/10 cases. |
| Targeted `uv run --locked python -m ruff check` and `ruff format --check` over the 12 P5 Python paths listed in the verification record | 0 / 0 | PASS — all checks passed; 12 files already formatted. |
| `uv run --locked python -m mypy src/harness_core` | 0 | PASS — no issues in 75 Core source files. |

## Risks and follow-up

- Provider cache support must be explicitly declared in trusted endpoint configuration. The default profile emits no cache parameter.
- This Chat Completions path has no trusted pricing table. Cost remains null unless the Provider explicitly reports a validated `cost_usd_micros` value.
- Real cache-hit behavior and cost/latency/quality effects remain unmeasured.
- The Core-P5 full gate remains blocked by unrelated shared-worktree session/admission changes; wheel build and isolated install are NOT RUN.

**Next package:** Core-P6; not started.

## Review follow-up — cache breakdown validation

The P5 review found that `ModelUsage` accepted cache read/write/miss counts whose sum exceeded a known `input_tokens` total. The Core contract now rejects that inconsistent breakdown while retaining partial `null` fields. Added contract cases cover each individual count exceeding the input total and the combined counts exceeding it.

All Python verification in this follow-up used `backend/.venv`; the interpreter check reported `backend/.venv/Scripts/python.exe`. The sandbox denied uv's user cache, so `uv sync --locked` and verification commands were rerun through the authorized elevated tool flow.

| Command | Exit | Result |
|---|---:|---|
| `uv --directory 'backend' sync --locked` | 0 | PASS — locked environment synced. |
| `uv --directory 'backend' run --locked python -c "import os, sys; print(os.getcwd()); print(sys.executable)"` | 0 | PASS — cwd was `backend/`; executable was `backend/.venv/Scripts/python.exe`. |
| Red phase: `uv --directory 'backend' run --locked python -m pytest tests/harness/contracts/test_model_cache_usage.py -k 'rejects_cache_breakdown_larger_than_input' -q -p no:cacheprovider --basetemp .artifacts/pytest-model-cache-validation-red` | 1 | Expected FAIL before the fix — all 4 new cases failed because inconsistent counts were accepted. |
| Final focused tests: `uv --directory 'backend' run --locked python -m pytest tests/harness/contracts/test_model_cache_usage.py tests/harness/integration/test_cache_prefix_serialization.py -q -p no:cacheprovider --basetemp .artifacts/pytest-model-cache-validation-final` | 0 | PASS — 19 passed. |
| `uv --directory 'backend' run --locked python -m ruff check src/harness_core/contracts/models.py tests/harness/contracts/test_model_cache_usage.py` | 0 | PASS. |
| `uv --directory 'backend' run --locked python -m ruff format src/harness_core/contracts/models.py` | 0 | PASS — formatted the changed source file. |
| `uv --directory 'backend' run --locked python -m ruff format --check src/harness_core/contracts/models.py tests/harness/contracts/test_model_cache_usage.py` | 0 | PASS — 2 files already formatted. |
| `uv --directory 'backend' run --locked python -m mypy src/harness_core/contracts/models.py` | 0 | PASS — no issues in 1 source file. |
| `uv --directory 'backend' run --locked python scripts/check.py --batch Core-P5` | 1 | FAIL — full Ruff check and mypy passed. Full format check flagged unrelated `state/inmemory.py`, `state/sqlite.py`, and `test_agent_api_sessions.py`; Harness pytest had 789 passed, 2 skipped, 5 failed. All 5 failures are existing migration tests expecting schema version 8 while shared worktree migration code returns version 9. Wheel build and isolated install were not reached. |

The Core-P5 registered gate remains FAIL due to those shared-worktree changes. This follow-up resolves the cache-breakdown contract issue only; it does not change the P5 gate result.
