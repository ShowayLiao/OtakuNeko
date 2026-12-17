# Frontend transport helpers

Browser Agent requests live in `src/services/agent/client.ts`; SSE framing lives in
`src/services/agent/sse.ts`. The client uses same-origin `/api/v2` requests with the
HttpOnly session cookie and never reads or sends bearer tokens.

`apiProxy.ts`, `apiProxyServer.ts`, and `app/api/[...path]/route.ts` forward browser
requests to the configured backend while preserving the browser Host, Origin, and
Cookie for the backend's authentication and CSRF checks.
