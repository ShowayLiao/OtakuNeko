# Core-P4：通用上下文来源与 Run 基线

Status: DONE — Core-P4 implementation and the registered repository-wide gate pass. The final gate run is recorded below; earlier failed runs are retained as history.

## Applicable baseline

- `ARCHITECTURE.md`
- `CONTRACTS.md` §8.4 and §8.7
- `docs/adr/ADR-0001.md`
- `docs/adr/ADR-0017-personal-memory-learning-and-subagent.md`
- `docs/adr/ADR-0019-unified-runtime-task-query-and-context.md`
- `docs/migration/MIGRATION.md`
- `docs/superpowers/plans/2026-11-16-unified-runtime-core.md` — Core-P4 only

## Scope and implementation

- Added the generic `context_provider` source kind, bounded JSON payloads for Provider requests/results/fragments, safe warning codes, and allowlist validation. Memory and Session derived messages remain `untrusted_data`; Session History/Summary/Index stay on the SessionService-owned path and cannot be returned as Provider fragments.
- Wired the read-only Provider into Runtime snapshot assembly. Each model request re-reads allowed sources; expired or removed fragments are omitted before the request, warnings are bounded, and unavailable/malformed sources fail closed. When a Provider is configured it is the sole assembly path for that Run, so MemoryReader is not queried in parallel.
- Uses the Run-scoped `SessionHistoryAccess` port. SessionService re-reads only admission-frozen entry references before normal and summary model requests, checking current owner/tenant access, delegation, committed references, and unchanged content. Revoked or changed history stops the Run before another model request; no new references can be added.
- Recorded Session entry-order version, committed Journal cursor, fragment versions, Profile/tool baseline, and per-snapshot source versions. Recovery excludes the summary-only model call from Run tool-baseline reconstruction; summary snapshots preserve the existing Provider version baseline so a restart can detect later source changes.
- The proposed `runtime/model_calls.py` does not exist in this repository; model-call orchestration belongs to `harness_core/runtime/engine.py`. Runtime uses the existing `history_reader.py` frozen-reference checks and `context_projection.py` Session-owned projection boundary.

## Validation

All Python commands used the locked `backend/.venv` environment. The shell starts at `C:\`, so commands used `uv --directory` to target `backend/`.

| Command | Exit | Result |
|---|---:|---|
| `uv --directory 'backend' sync --locked` | 0 | PASS |
| `uv --directory 'backend' run --locked python -c "import os, sys; print(os.getcwd()); print(sys.executable)"` | 0 | PASS — cwd is `backend/`; executable is `backend/.venv/Scripts/python.exe` |
| `uv --directory 'backend' run --locked python -m pytest tests/harness/contracts/test_context_provider.py tests/harness/integration/test_context_baseline.py tests/harness/security/test_context_revocation.py -q -p no:cacheprovider --basetemp 'backend/.artifacts/core-p4-fixes-20261117-3f609cb2'` | 0 | PASS — 33 passed |
| `uv --directory 'backend' run --locked python -m pytest tests/harness/contracts/test_context_provider.py tests/harness/integration/test_context_baseline.py tests/harness/security/test_context_revocation.py tests/harness/contracts/test_core_v2_context_provenance.py tests/harness/acceptance/test_batch08_long_context.py tests/harness/architecture/test_core_dependencies.py tests/harness/contracts/test_profile_and_child_run.py tests/harness/integration/test_child_run_recovery.py tests/harness/security/test_child_run_scope.py -q -p no:cacheprovider --basetemp 'backend/.artifacts/core-p4-final-20261117-904aca12'` | 0 | PASS — 62 passed |
| `uv --directory 'backend' run --locked python -m pytest tests/harness/acceptance/test_batch03_sessions.py tests/harness/security/test_identity_binding.py -q -p no:cacheprovider --basetemp 'backend/.artifacts/core-p4-session-regressions-20261117-4a0a1e7c'` | 0 | PASS — 11 passed |
| `uv --directory 'backend' run --locked python -m pytest tests/harness/contracts/test_context_provider.py tests/harness/integration/test_context_baseline.py tests/harness/security/test_context_revocation.py tests/harness/contracts/test_core_v2_context_provenance.py tests/harness/architecture/test_core_dependencies.py tests/harness/acceptance/test_batch03_sessions.py tests/harness/security/test_identity_binding.py -q -p no:cacheprovider --tb=short --basetemp .artifacts/pytest-core-p4-focused-final3-20261117` | 0 | PASS — 50 passed |
| `uv --directory 'backend' run --locked python -m ruff check src/harness_core/contracts/context.py src/harness_core/context/builder.py src/harness_core/runtime/engine.py src/harness_adapters/fakes/context.py tests/harness/contracts/test_context_provider.py tests/harness/integration/test_context_baseline.py tests/harness/security/test_context_revocation.py` | 0 | PASS |
| `uv --directory 'backend' run --locked python -m ruff format --check src/harness_core/contracts/context.py src/harness_core/context/builder.py src/harness_core/runtime/engine.py src/harness_adapters/fakes/context.py tests/harness/contracts/test_context_provider.py tests/harness/integration/test_context_baseline.py tests/harness/security/test_context_revocation.py` | 0 | PASS — 7 files already formatted |
| `uv --directory 'backend' run --locked python -m mypy src/harness_core` | 0 | PASS — no issues in 75 source files |
| `uv --directory 'backend' run --locked python -m ruff check src/harness_core src/harness_adapters src/harness_application src/harness_host tests/harness scripts` | 0 | PASS |
| `uv --directory 'backend' run --locked python scripts/check.py --batch Core-P4` | 1 | FAIL — required files and full Ruff check passed; see gate details below |
| Full Ruff format check in the batch gate | 1 | FAIL — two unrelated files, `test_frontend_protocol_v1_fixtures.py` and `test_frontend_protocol_v1_security_vectors.py`, need formatting |
| Full mypy in the batch gate | 1 | FAIL — current Batch12 `harness_adapters/business/client.py` imports unavailable `httpx2` and `mcp` modules |
| Full Harness pytest collection in the batch gate | 2 | FAIL — three Batch12 MCP modules could not collect because `httpx2`/`mcp` are unavailable; P4 and related regression tests passed |
| Wheel build and isolated install | NOT RUN | The batch gate stopped after the formatting, mypy, and pytest failures |

The full gate’s Batch12 import failures are in unrelated untracked Batch12 work already present in the shared worktree; no live Provider, Memory Service, network write, or paid model was used.

## Risks and follow-up

- Next package remains Core-P5; it was not started.

## Review follow-up — 2026-11-17

- `SessionContextProjection` now validates a cached summary against a digest of every current Transcript entry covered by its frozen refs (entry ID, Run ID, role, and content digest). A mismatch drops the cached summary and projects current raw history before the next model request. A replacement summary request, when needed for entries outside the recent window, is based on current source content.
- Added `test_resume_projection_rebuilds_summary_after_covered_entry_is_corrected`: it persists a summary, pauses a scripted Run after a committed model fact, corrects a covered Transcript entry without changing its ref, and resumes through `SessionService.resume_run`. The resumed model request contains the corrected entry and omits both the old entry and stale summary. The scenario uses only the scripted fake model and fake read tool.
- No Contract or ADR change was needed; this enforces the accepted Core-P4 source-correction requirement.

### Revalidation

All Python commands used the locked `backend/.venv` environment. The command shell starts at `C:\`; `uv --directory` targeted `backend/`, and the executable check reported `backend/.venv/Scripts/python.exe`. Sandboxed `uv sync --locked` and `uv run` first failed to access the user-level uv cache; the identical commands succeeded when rerun through the authorized elevated tool flow.

| Command | Exit | Result |
|---|---:|---|
| `uv --directory 'backend' sync --locked` (elevated retry) | 0 | PASS — 35 locked packages checked |
| `uv --directory 'backend' run --locked python -c "import os, sys; print(os.getcwd()); print(sys.executable)"` (elevated retry) | 0 | PASS — cwd is `backend/`; executable is `backend/.venv/Scripts/python.exe` |
| Core-P4 focused pytest selection: context provider, baseline/recovery, revocation, provenance, Batch08 long context, dependency architecture, and child Run suites | 0 | PASS — 63 passed |
| `uv ... run --locked python -m ruff check src/harness_application/sessions/context_projection.py tests/harness/integration/test_context_baseline.py` | 0 | PASS |
| `uv ... run --locked python -m ruff format --check src/harness_application/sessions/context_projection.py tests/harness/integration/test_context_baseline.py` | 0 | PASS — 2 files already formatted |
| `uv ... run --locked python -m mypy src/harness_application/sessions/context_projection.py` | 0 | PASS — no issues in 1 source file |
| `uv ... run --locked python scripts/check.py --batch Core-P4` | 1 | FAIL — full Ruff check passed; repository-wide format, mypy, and pytest collection remain blocked by unrelated files/dependencies listed below |

The registered gate still finds two unrelated formatting failures in `test_frontend_protocol_v1_fixtures.py` and `test_frontend_protocol_v1_security_vectors.py`; four missing-import errors for `httpx2`/`mcp` in Batch12's `harness_adapters/business/client.py`; and three Batch12 MCP collection errors from those unavailable modules. The gate did not reach wheel build/isolated install (NOT RUN). The temporary pytest basetemp directories created for this follow-up were removed from `backend/.artifacts`.

### Final revalidation — 2026-11-18

This final run supersedes the prior FAIL rows above. The two formatting failures were fixed with Ruff. `httpx2` and `mcp` are now included in the development dependency group so the documented `uv sync --locked` environment installs dependencies needed to type-check and collect the complete Harness suite; both remain part of the `business-mcp` optional runtime extra.

| Command | Exit | Result |
|---|---:|---|
| `uv --directory 'backend' lock --offline` | 0 | PASS — lock updated from the declared dependency groups |
| `uv --directory 'backend' sync --locked` | 0 | PASS — locked development environment synced |
| `uv --directory 'backend' run --locked python -c "import os, sys, httpx2, mcp; print(os.getcwd()); print(sys.executable); print(httpx2.__file__); print(mcp.__file__)"` | 0 | PASS — interpreter is `backend/.venv/Scripts/python.exe`; both MCP client modules import |
| `uv --directory 'backend' run --locked python -m pytest tests/harness/integration/test_core_v2_observation_restart.py tests/harness/integration/test_hcr010_memory_provenance.py -q -p no:cacheprovider --tb=short --basetemp .artifacts/pytest-gate-fixes-20261118-3` | 0 | PASS — 4 passed |
| `uv --directory 'backend' run --locked python scripts/check.py --batch Core-P4` | 0 | PASS — Ruff check; Ruff format check (246 files); mypy (121 source files); Harness pytest (769 passed, 2 skipped); required tests; wheel build; isolated no-index install; import outside repository; Harness wheel excludes business packages |
