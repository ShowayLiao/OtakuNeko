# Frontend Acceptance Matrix — Batch14 F1

## F1 interaction and layout

| ID | Viewport / path | Acceptance | Result | Evidence |
| --- | --- | --- | --- | --- |
| F1-A01 | Desktop 1440×900 | Composer and message area fit with no horizontal overflow | PASS | Playwright Mock E2E, 1 case |
| F1-A02 | Tablet 768×1024 | Composer and message area fit with no horizontal overflow | PASS | Playwright Mock E2E, 1 case |
| F1-A03 | Mobile 390×844 | Composer and message area fit with no horizontal overflow | PASS | Playwright Mock E2E, 1 case |
| F1-A04 | Desktop/tablet | Shift+Enter adds a newline; Enter sends; pending state exposes Stop; Stop clears loading | PASS | Playwright Mock E2E, 2 cases |
| F1-A05 | Mobile iPhone 13 UA | Enter adds a newline; Shift+Enter sends; pending state exposes Stop; Stop clears loading | PASS | Playwright Mock E2E with mobile UA, 1 case |
| F1-A06 | All three viewports | A synthetic request failure appears in assistant message state | PASS | Playwright Mock E2E, 3 cases |
| F1-A07 | All three viewports | A running tool step stops without a spinner or claim of remote cancellation | PASS | Playwright Mock E2E, 3 cases; tool-start SSE fixture |
| F1-A08 | Desktop/tablet/mobile | Session history remains reachable; mobile navigation and settings category panel open | PASS | Playwright Mock E2E, 3 cases; agent-browser CLI mobile interaction |
| F1-A09 | Settings API/data categories | Legacy model-check, import, and collection-sync actions are unavailable and make no request | PASS | Vitest disabled-action tests; mobile Playwright API settings check |
| F1-A10 | Frontend unit suite | UI and display-state regression tests pass | PASS | Vitest: 13 files, 66 tests |
| F1-A11 | Local browser | Chat mock does not require the backend launcher; unexpected API requests and page errors fail the fixture | PASS | Playwright: 15/15; API requests are recorded and aborted; no unexpected request/page error observed |

## Project-wide checks

| Command | Result | Evidence / limitation |
| --- | --- | --- |
| `corepack pnpm@10.15.1 --dir 'frontend' lint` | FAIL, exit 1 | 86 errors / 114 warnings. Baseline before F1: 87 errors / 127 warnings. Remaining findings are outside F1 UI or in unchanged legacy lines of `fetcher.ts` and `useChatStore.ts`. |
| `corepack pnpm@10.15.1 --dir 'frontend' typecheck` | FAIL, exit 1 | 12 errors: one existing `RoleImportModal.tsx` `FlexDirection` mismatch and 11 existing SSE event typing errors in `fetcher.ts`. |
| `corepack pnpm@10.15.1 --dir 'frontend' build` | FAIL, exit 1 | Next compiled the production bundle, then TypeScript stopped at the same existing `RoleImportModal.tsx:98` mismatch. |

The final E2E run used a local Next server on port 4100 with `E2E_EXTERNAL_SERVER=1`. Windows had excluded TCP ports 3024–3323, including the configured default port 3100. The mobile Playwright project uses the iPhone 13 device profile. The test result is local Windows evidence; CI was not run.

## Not tested in F1

- F2 Auth and business API behavior, real backend responses, or business authorization.
- F3 chat transport migration, SSE replay/integration, production integration, or backend smoke flows.
- Real provider calls, user credentials, or existing personal data.
- CI.
