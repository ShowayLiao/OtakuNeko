# Frontend QA Audit — Batch14 F1

Date: 2026-11-17 (Asia/Shanghai)

## Scope and baseline

The user selected F1, “移植独立 UI 与前端测试设施,” from the frontend migration plan. F1's plan bullets were used as acceptance criteria; F2 and F3 were not started. The work is limited to the frontend UI, test setup, and this QA evidence. Applicable architecture and contract references were read before implementation: `ARCHITECTURE.md`, `CONTRACTS.md`, `docs/adr/ADR-0001.md`, `docs/migration/MIGRATION.md`, `docs/reports/Batch14-F0.md`, and the F1 plan. F1 adds no Harness Core protocol or backend contract.

The checkout was `refactor/backend-harness-rebuild` at `abbd9fda4a4c7ebd49e5968a12a5cd249cdf831e`. Existing user edits outside `frontend/` were preserved. The read-only source worktree was `<LEGACY_WORKSPACE>/.worktrees/frontend-agent-contracts`, branch `feature/frontend-agent-contracts`, HEAD `5b02b73b568bd12f4914f44a988fdf1283dee2b3`. Only committed source was consulted; no source worktree files were modified.

## Browser evidence

- Used isolated `agent-browser` CLI session `otakuneko-f1-qa-cli` after the agent-browser MCP calls did not return. CLI version: 0.35.0. Playwright Test version: 1.64.1. Browser UA: Windows HeadlessChrome 152.0.0.0. CI was not run.
- Inspected desktop and 390×844 mobile snapshots, opened the mobile navigation, Settings center, Settings category list, and OpenAI configuration form. The final Playwright mobile project uses the iPhone 13 device profile and exercises phone keyboard semantics. Screenshots are under the ignored `frontend/.runtime/frontend-qa/` directory.
- `agent-browser errors` returned no page errors. The Console contained existing warnings: Ant Design `maskClosable` and Drawer `height` deprecations; a React 19 `element.ref` warning; and `No authentication token found` from the existing unauthenticated profile lookup. The latter is expected for this synthetic anonymous session. No real key or account was used.
- Static page loads fetched UI assets from local Next and public asset/font CDNs. `agent-browser network requests --filter localhost:8000` returned `No requests captured`. Final E2E uses a synthetic chat stream, aborts and records app API requests instead of returning generic success payloads, and observed no unexpected API request or page error.
- The Next development portal intercepted a mobile click in the QA browser. The E2E server disables Next dev indicators only under `PLAYWRIGHT_TEST=1`; the fixture also sets `pointer-events:none` on the development portal. Manual CLI inspection applied the same pointer-event change to its isolated browser page only. Application production CSS was not changed for this workaround.

## Results and known failures

Functional unit and three-viewport Mock browser checks passed: 13 Vitest files / 66 tests and 15 Playwright cases. Full lint, typecheck, and build did not pass because of existing repository issues; exact command results are recorded in `docs/reports/Batch14-F1.md` and `acceptance-matrix.md`. The production bundle compiled before typechecking stopped at the existing `RoleImportModal.tsx:98` error. No real backend or provider acceptance is claimed.

The frontend continues to hold the preexisting `/api/v1/chat` transport for this UI-only batch. F3 owns chat transport migration; F2 owns Auth and business API migration. The new browser fixture does not assert or adopt the existing route or DTO as a target contract. The Settings center disables its legacy connection-check, import, and collection-sync actions; the preexisting user-menu import entry remains outside this F1 change.

## Review follow-up

An independent read-only review with fresh context found these actionable issues: Settings exposed legacy model-check/import/sync calls; assistant Markdown rendered as plain text; Stop left active tool steps spinning; blanket API success stubs could hide unexpected calls; the mobile project used a desktop user agent; and the smoke config referenced a missing launcher/spec. The review also recorded click-only session rows as a non-blocking accessibility limitation.

The findings were addressed in F1: Settings legacy controls are disabled without invoking those routes, Markdown links and fenced code render through the existing Lobe UI renderer, Stop marks running local tool steps as interrupted with remote completion explicitly unknown, only the current chat POST receives a synthetic response while other localhost/API requests are recorded and aborted, the mobile project uses the iPhone 13 profile, and the incomplete smoke config/scripts were removed. Regression coverage now checks these behaviors. A targeted independent-review follow-up confirmed the fixes and found no blocking issue. The preexisting user-menu importer and click-only session rows remain outside this F1 fix; F2/F3 were not started.

The targeted review follow-up was read-only and limited to these remediations; it confirmed the diagnostics behavior and found no new blocking issue. This was not a second full review cycle. Preexisting non-F1 changes outside `frontend/` were excluded.
