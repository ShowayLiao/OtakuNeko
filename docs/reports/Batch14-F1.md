# Batch14-F1 — Frontend UI and Test Facility

Date: 2026-11-17 (Asia/Shanghai)

## Status

F1 implementation and quality-gate closeout are complete. The follow-up resolved the 86 ESLint errors and 114 warnings, the reported TypeScript errors (including the RoleImportModal direction and SSE event payload typing), and the production build failure. Full lint, typecheck, production build, unit tests, and three-viewport Mock E2E now pass. F2/F3 were not started.

The user request selected F1 by pointing to lines 40–45 of `docs/superpowers/plans/2026-11-16-frontend-worktree-migration.md`. The plan supplied scope and acceptance details; its other work packages were not treated as authorization to proceed.

## Applicable baseline

Before implementation, confirmed these files exist and read them:

- `ARCHITECTURE.md`: dependency direction remains inward; the F1 frontend does not add dependencies from Harness Core to web, database, provider, MCP, adapter, or business packages. Runtime remains the authority for run state; F1 adds no runtime path.
- `CONTRACTS.md`: F1 introduces no Execution, Context, Memory, tool, or event contract. UI display types are projections over existing frontend state, not authority or a new transport contract.
- `docs/adr/ADR-0001.md`: accepted Core boundary and security constraints remain unchanged.
- `docs/migration/MIGRATION.md`: follow the current Batch01–Batch16 plan, not archived B00–B18 guidance.
- `docs/reports/Batch14-F0.md`: F0 is complete and F1 is next; Agent protocol and backend routes are not asserted as live integration.
- `docs/superpowers/plans/2026-11-16-frontend-worktree-migration.md`: F1 acceptance covers navigation, settings, Composer/message display, responsive behavior, keyboard/send/stop/error/loading, and frontend test tooling. F2 owns Auth and business API migration; F3 owns chat transport migration.

## Changes

- Added locked Vitest and Playwright configuration and dependencies, plus synthetic unit and browser fixtures.
- Added responsive ChatNavigation, MobileNavigation, SettingsCenter, API/appearance/data settings surfaces, and a placeholder for the deferred Memory screen.
- Integrated the Composer, session panel, message list, assistant/tool-step display, usage/context/status indicators, and responsive layout in the existing chat page.
- Restored Markdown rendering for assistant messages, including link and fenced-code regression coverage.
- Added AbortController support to the existing fetch call; Stop clears local loading and marks running tool steps interrupted with remote completion explicitly unknown.
- Disabled legacy model-check, Settings import, and collection-sync actions so the new Settings center does not call F2 APIs. The existing user-menu import entry is outside this F1 change.
- Added desktop, tablet, and iPhone-profile Mock E2E coverage without starting the backend or sending real provider requests. API requests are recorded and aborted instead of receiving generic success responses.
- Removed the incomplete smoke config and scripts that referenced a missing backend launcher/spec.
- Scoped Next development indicator changes to the `PLAYWRIGHT_TEST=1` server and neutralized the Next portal only in the browser test fixture after it intercepted a mobile navigation click.
- Added ongoing F1 evidence in `docs/frontend-qa/`.
- Closed the F1 quality gates by narrowing SSE/history/store and collection/schedule data types, fixing affected UI prop contracts, and removing dead lint findings without changing the chat wire protocol.

Main implementation paths include `frontend/src/components/chat/index.tsx`, `frontend/src/components/chat/ChatInput.tsx`, `frontend/src/components/chat/MessageList.tsx`, `frontend/src/components/chat/SessionPanel.tsx`, `frontend/src/features/ChatNavigation/`, `frontend/src/features/MobileNavigation/`, `frontend/src/features/Settings/`, and `frontend/e2e/f1-ui.mock.spec.ts`.

## Verification

All Python/backend checks were out of scope; no Python, backend service, database, real provider, or production data was used.

| Command | Exit | Result |
| --- | ---: | --- |
| `corepack pnpm@10.15.1 --dir frontend install --frozen-lockfile` | 0 | Locked frontend dependencies installed. |
| `Set-Location -LiteralPath 'frontend'; corepack pnpm@10.15.1 test` | 0 | 13 test files passed; 66 tests passed. |
| `Set-Location -LiteralPath 'frontend'; $env:E2E_BASE_URL='http://127.0.0.1:4100'; $env:E2E_EXTERNAL_SERVER='1'; corepack pnpm@10.15.1 test:e2e` | 0 | 15/15 passed across desktop 1440×900, tablet 768×1024, and iPhone 13 mobile 390×844 using a local test server on port 4100. |
| `Set-Location -LiteralPath 'frontend'; corepack pnpm@10.15.1 lint` | 0 | Full ESLint passed with 0 errors and 0 warnings. |
| `Set-Location -LiteralPath 'frontend'; corepack pnpm@10.15.1 typecheck` | 0 | `tsc --noEmit` passed. |
| `Set-Location -LiteralPath 'frontend'; corepack pnpm@10.15.1 build` | 0 | Production build compiled, typechecked, generated all 9 static pages, and completed route optimization. |
| `git diff --check -- frontend/src` | 0 | No whitespace errors in F1 frontend source changes. |

The repo-wide `git diff --check` reports one trailing-whitespace line in the unrelated `CONTRACTS.md:35`; it was left untouched. The initial sandboxed pnpm attempt could not traverse `<USER_DOCUMENTS_DIR>` (`EPERM`); final checks were run with authorized access to the configured workspace.

Independent browser details and screenshots are recorded in `docs/frontend-qa/audit-report.md`. The agent-browser CLI 0.35.0 and Playwright 1.64.1 ran locally on Windows HeadlessChrome 152.0.0.0. CI and the backend smoke suite were not run.

## Known limits and next action

- No real backend/Auth/API/SSE contract was exercised. F2 handles Auth/business APIs; the current chat transport remains legacy until F3.
- The preexisting user-menu import entry remains outside F1; only the new Settings center path was disabled.
- Memory settings are a UI placeholder, not a Memory implementation.
- F1 quality gates are green. No real backend/Auth/API/SSE contract was exercised, and broader implementation review remains out of scope for this closeout.
- A targeted independent-review follow-up confirmed the completed remediations; broader review findings are recorded in `docs/frontend-qa/audit-report.md`.

F2 should start only after this report is reviewed and the F1 gate state is accepted. Do not infer F2 completion from the existence of the F1 plan or tests.
