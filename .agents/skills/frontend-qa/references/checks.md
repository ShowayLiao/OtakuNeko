# OtakuNeko frontend checks

## UI acceptance

Check that the page renders without new runtime errors, unintended overlap or overflow, and that the affected layout and interactions work at the target viewport. When browser tools are available, prefer checking the actual page. For a purely visual change, do not add unit or full E2E tests solely for coverage.

Use the existing components, styles and design tokens. Avoid unrelated refactors. Verify directly related behavior, including keyboard, scrolling, overlays and responsive layout when touched.

## Higher-risk changes

For authentication, authorization, privacy, data writes, API contracts, or important Agent state, inspect the actual frontend client and backend response contract, then run the relevant contract and integration checks. Use synthetic or isolated data; never point smoke checks at a production or personal backend.

For Agent chat/SSE changes, preserve the event names, sequence/cursor, durable markers, tool invocation IDs, replay behavior and terminal status defined by the current contract. Check cancellation and failure paths when they are in scope. Do not expose credentials, personal histories, or sensitive request bodies in screenshots, logs or traces.

## Explicit full audits

When the user asks for a comprehensive frontend audit, use the inventories in `docs/frontend-qa/` and `agent-browser` when available. Reproduce user-visible issues in the browser, check Console and Network, use synthetic data, and report the exact checks and known limitations. Keep findings focused on reproducible defects, relevant contracts, security boundaries and the requested acceptance criteria. A full independent review is reserved for explicit audit requests, major feature delivery, or critical business boundaries.

Useful focused checks from the repository root include:

```powershell
pnpm --dir frontend lint
pnpm --dir frontend typecheck
pnpm --dir frontend test
pnpm --dir frontend test:e2e
```

Choose only the checks relevant to the change. Do not run the full set by default, and do not claim browser acceptance from a test listing or an HTTP 200 response alone. Do not commit or publish without authorization.

## Report

Briefly state what changed, the checks actually run, and any known issue or item needing human confirmation. For a full audit, include exact commands and distinguish browser verification from mock-only or unverified behavior.
