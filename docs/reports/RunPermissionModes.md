# Run Permission Modes Implementation Report

Date: 2026-11-27

## Scope delivered

- Added `manual`, `auto`, and `full_access` Run modes. Mode is admitted by the authenticated API and persisted in Run state; legacy state defaults to `manual`. Starting a subsequent Run defaults to `manual`.
- Kept deterministic Registry, argument/schema, identity, scope, policy, Executor, and domain authorization checks active in every mode. `full_access` bypasses only the per-invocation approval requirement for the current Run.
- Added a bounded Reviewer Port, scripted fake, invocation-bound approval evidence, and a ModelGateway adapter configured in the browser Agent composition. Reviewer requests use a minimal tool-free ContextSnapshot and a non-streaming model call. Invalid output, failure, timeout, or missing evidence falls back to human approval.
- Added the chat mode selector, active mode display, and shared composer card presentation for AskUser and approval while retaining separate commands.
- Kept ADR-0012's one-use Bangumi merge confirmation outside Run permission modes.

## Verification

Commands ran from the repository's `backend/` or `frontend/` directory as appropriate.

| Command | Exit | Result |
| --- | ---: | --- |
| `uv sync --locked` | 0 | PASS; locked backend environment synchronized. |
| `uv run --locked python -c "import sys; print(sys.executable)"` | 0 | PASS; interpreter was `backend/.venv/Scripts/python.exe`. |
| `uv run --locked python -m pytest tests/harness/contracts/test_model_approval_reviewer.py tests/harness/contracts/test_approval_reviewer_contract.py tests/harness/contracts/test_scripted_approval_reviewer.py tests/harness/security/test_batch02_dispatch.py tests/harness/contracts/test_mcp_composition.py tests/harness/integration/test_batch05_restart.py::test_restart_after_model_decision_preserves_auto_permission_mode_and_review tests/backend/integration/test_agent_permission_modes.py tests/backend/contracts/test_adapter_readiness.py::test_mcp_credential_and_merge_confirmation_use_separate_trusted_channels -q --basetemp=.artifacts/permission-modes-acceptance-final -p no:cacheprovider` | 0 | PASS; 45 passed, 1 dependency deprecation warning. Covers Native and MCP Manual/Auto/Full Access Runtime paths, reviewer approve/escalate/failure/timeout, evidence expiry and policy-version invalidation, changed-argument/replay rejection, SQLite reopen plus full Runtime resume, and real MediaMergeService rejection of missing or forged domain confirmation. |
| `uv run --locked python -m mypy src/harness_core src/harness_adapters/model/approval_reviewer.py src/harness_host/composition.py src/harness_host/control_api.py src/harness_host/mcp_composition.py src/otakuneko_backend/agent_http_api.py src/otakuneko_backend/browser_agent.py` | 0 | PASS; 99 source files. |
| `uv run --locked python -m ruff check src/harness_core/contracts/approval_reviewer.py src/harness_core/contracts/execution.py src/harness_core/contracts/tools.py src/harness_core/policy/authorization.py src/harness_core/tools/executor.py src/harness_core/runtime/engine.py src/harness_adapters/model/approval_reviewer.py src/harness_adapters/fakes/approval_reviewer.py src/harness_host/composition.py src/harness_host/control_api.py src/harness_host/mcp_composition.py src/otakuneko_backend/agent_http_api.py src/otakuneko_backend/browser_agent.py tests/harness/contracts/test_model_approval_reviewer.py tests/harness/contracts/test_approval_reviewer_contract.py tests/harness/contracts/test_scripted_approval_reviewer.py tests/harness/contracts/test_mcp_composition.py tests/harness/security/test_batch02_dispatch.py tests/harness/integration/test_batch05_restart.py tests/backend/integration/test_agent_permission_modes.py tests/backend/contracts/test_adapter_readiness.py` | 0 | PASS. |
| `uv run --locked python -m pytest tests/harness -q --basetemp=.artifacts/permission-modes-harness-final2 -p no:cacheprovider` | 1 | 1394 passed, 4 skipped, 4 failed. All four failures are in existing PersonalMemory tests: its proposal capability declares query reconciliation but its bundle has no reconciler. They fail in `personal_memory_proposal_bundle` before permission-mode behavior is exercised. |
| `pnpm exec prettier --check src/services/agent/client.ts src/services/agent/client.test.ts src/components/chat/index.tsx src/components/chat/index.test.tsx` | 0 | PASS. |
| `pnpm exec vitest run src/services/agent/client.test.ts src/components/chat/index.test.tsx` | 0 | PASS; 64 tests in 2 files. |
| `pnpm exec tsc --noEmit` | 0 | PASS. |
| `pnpm exec eslint src/services/agent/client.ts src/services/agent/client.test.ts src/components/chat/index.tsx src/components/chat/index.test.tsx` | 0 | PASS. |

## Remaining review note

- The production adapter uses the configured ModelGateway as a separate reviewer call with an isolated prompt. Reviewer independence is at the request/role boundary; it does not use a separately selected model/provider.
- ADR-0022 remains Proposed pending architecture review and acceptance.

