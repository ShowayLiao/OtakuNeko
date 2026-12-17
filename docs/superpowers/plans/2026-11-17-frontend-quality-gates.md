# Frontend Quality Gate Repair

## Objective

Resolve the existing frontend ESLint errors and warnings, TypeScript errors, and the production build failure reported by Batch14-F1. Keep this follow-up within the F1 quality-gate closeout; do not begin F2 or F3.

## Scope

Fix the reported diagnostics in these files:

- `frontend/src/app/Timetable/page.tsx`, `frontend/src/app/collections/page.tsx`
- `frontend/src/app/api/proxy-image/route.ts`
- `frontend/src/components/chat/SearchBar.tsx`
- `frontend/src/components/collection/BilibiliIcon.tsx`, `CollectionContent.tsx`, `MediaCard.tsx`
- `frontend/src/components/header/CollectionHeader.tsx`, `PersonaHeader.tsx`, `SearchBar.tsx`, `TimetableHeader.tsx`, `User.tsx`
- `frontend/src/components/Modal/ApiKeyModal.tsx`, `ExportCalendarModal.tsx`, `ExportTickTickModal.tsx`, `ImportModal.tsx`, `LoginModal.tsx`, `RoleImportModal.tsx`, `SmartSubscriptionModal.tsx`, `SubjectModal.tsx`, `form/SubjectForm.tsx`
- `frontend/src/components/providers/LobeProvider.tsx`
- `frontend/src/components/sidebar/RoleSidebar.tsx`
- `frontend/src/components/timetable/DraggableItemWrapper.tsx`, `DraggablePanel.tsx`, `ResizableCardWrapper.tsx`, `StandardLanes.tsx`, `TimelineBoard.tsx`, `TimelineCell.tsx`, `TimelineMediaCard.tsx`
- `frontend/src/features/Theme/ThemeSwitcher.tsx`, `frontend/src/features/Settings/ApiSettings.tsx`
- `frontend/src/lib/fetcher.ts`
- `frontend/src/services/CalendarService.ts`, `bangumiService.ts`, `collections.ts`, `scheduleService.ts`
- `frontend/src/store/useApiStore.ts`, `frontend/src/store/useHasHydrated.ts`, `frontend/src/stores/useChatStore.ts`
- `docs/reports/Batch14-F1.md` (record final results)

Do not alter F2/F3 API or transport behavior, backend files, unrelated existing workspace changes, or lint configuration. Replace `any` with the narrowest accurate types, narrow untrusted values where needed, remove genuinely unused code/imports, and preserve used UI behavior. Use `next/image` for existing image elements where its constraints can be satisfied without changing image behavior.

## Implementation tasks

1. Repair SSE event payload typing and existing chat store types without changing the wire protocol.
2. Fix the React hook/compiler diagnostics by using stable values and effect-safe hydration/subscriptions while preserving rendered behavior.
3. Resolve component, service, and page lint findings with local domain types and dead-code cleanup; retain image fallbacks/loading behavior.
4. Perform one unified review, fix any real integration issues, and update the F1 report with exact commands, exit codes, and results.

## Acceptance

- `corepack pnpm@10.15.1 --dir 'frontend' lint` exits 0 with no warnings.
- `corepack pnpm@10.15.1 --dir 'frontend' typecheck` exits 0.
- `corepack pnpm@10.15.1 --dir 'frontend' build` exits 0.
- Frontend unit tests pass; the existing F1 browser suite is rerun if the code changes affect its flows.
- No F2/F3 work is claimed complete.
