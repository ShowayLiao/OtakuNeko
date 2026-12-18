# Frontend Feature Inventory — Batch14 F1

Scope: the user selected F1 from `docs/superpowers/plans/2026-11-16-frontend-worktree-migration.md`. The plan defines the acceptance details for this work; it does not authorize starting F2 or F3. This inventory records only the F1 UI and test facility.

| ID | Source / user path | Expected behavior | Observed behavior and evidence | Severity |
| --- | --- | --- | --- | --- |
| F1-CHAT-COMPOSE | `frontend/src/components/chat/ChatInput.tsx`, `frontend/src/components/chat/index.tsx`, `frontend/src/lib/fetcher.ts`; open chat → type → send or stop | Desktop/tablet Enter sends and Shift+Enter adds a newline; phone Enter adds a newline and Shift+Enter sends; Stop interrupts the local stream and leaves remote completion explicitly unknown | PASS in 3 viewport projects. The existing transport path is only intercepted by synthetic browser fixtures in this batch. | None in F1 mock flows |
| F1-CHAT-DISPLAY | `MessageList`, `AgentMessageRenderer`, `ProcessContainer`, `ProcessStepItem`, `FinalAnswerBlock`, `processDisplayState`; send a message → inspect assistant/tool steps | Render user/assistant messages, Markdown, and existing tool-call display data with loading/error/interruption state | PASS in unit and Mock E2E coverage, including Markdown links/code and interrupted tool steps. Display projection consumes existing store fields; it adds no transport DTO. | None in F1 mock flows |
| F1-SESSIONS | `SessionPanel`, `ChatNavigation`, `MobileNavigation`; open history → search/create/switch/delete session | Desktop/tablet show session navigation; mobile opens history in a drawer and keeps controls within the viewport | PASS in desktop/tablet/mobile Mock E2E and CLI browser snapshot. Sessions remain client-side state. | None in F1 mock flows |
| F1-SETTINGS | `SettingsCenter`, `ApiSettings`, `AppearanceSettings`, `DataSettings`; open navigation → Settings → category | Settings open as a responsive overlay and expose API, appearance, and data categories; legacy connection-check/import/sync actions are visibly disabled | PASS in mobile Playwright and CLI interaction. Memory category is a placeholder because the Memory service is outside F1. | Info: Memory service not implemented here |
| F1-RESPONSIVE | `APPLayout.tsx`, `globals.css`, `Composer.module.css`, `useMobileLayout.ts`; use chat at 1440×900, 768×1024, 390×844 | No horizontal overflow; composer and send/stop controls remain inside the viewport | PASS in 15 Mock E2E cases across desktop, tablet, and iPhone 13 mobile projects. Screenshots: `frontend/.runtime/frontend-qa/agent-browser-desktop.png`, `agent-browser-mobile-settings.png`. | None observed |
| F1-TEST-FACILITY | `vitest.config.ts`, `playwright.config.ts`, `frontend/e2e/f1-ui.mock.spec.ts` | Repeatable frontend tests use synthetic state and do not require a backend launcher | PASS: 13 Vitest files / 66 tests and 15 Mock browser cases. The fixture aborts and records API requests, rejects unexpected calls, and checks page errors. | None in the fixture path |

## Existing limits

- The frontend still contains its existing legacy chat transport. F1 does not adopt it as a new Agent contract; F3 owns chat transport migration. F2 owns Auth and business API migration.
- The Settings center does not invoke legacy model-check, import, or collection-sync routes. The preexisting import entry in the user menu remains outside this F1 settings change.
- The Memory settings view is an unavailable placeholder. No Memory service or long-term storage behavior is claimed.
- Full-project lint, typecheck, and production build remain non-green on errors already present before F1. See `docs/reports/Batch14-F1.md` and `docs/frontend-qa/acceptance-matrix.md`.
