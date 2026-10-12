# F3-01 — Document library and traditional reader

## Goal

Let users find, open, and read canonical content in an accessible scrollable view (plan line 363).
Acceptance: a ready TXT opens and renders in order; unsupported nodes remain visible as placeholders;
no unsafe HTML executes.

## Scope decisions

1. **Backend adds the missing list endpoint.** The plan's library UI needs `GET /api/v1/documents`;
   it does not exist yet. Add `DocumentRepository.list_for_owner` + `DocumentService.list_documents`
   (tenant- and owner-scoped, processing status embedded from the processing repository) +
   endpoint + contracts regeneration. Server-side pagination is deferred: a user's library is
   small for VS1 and the endpoint documents the bound.
2. **No Tailwind yet.** F3-01 needs structure, not a design system; `packages/design-system` stays
   empty and the reader uses a small plain stylesheet. Tailwind arrives with the design-system
   package.
3. **Sanitization by construction.** Nodes render through React's escaping only — no
   `dangerouslySetInnerHTML` anywhere in the reader — so no sanitizer runtime is added; the test
   suite pins that hostile text stays text.
4. **Reading position anchor = topmost visible block's `stable_id`** (IntersectionObserver),
   restorable from `?at=`, and designed to become the F3-05 canonical position input. URL carries
   `#` anchor only after explicit "copy position" action; live scroll does not spam history.
5. **Progressive page loading.** Reader loads page 1, then follows `next_cursor` with an
   IntersectionObserver sentinel plus a manual fallback button — virtualization is deferred;
   focus/keyboard navigation must never break (plan risk note).
6. **Minimal auth page now** (`/login`, register + login forms): component tests mock fetch, but
   F3-06's E2E needs a real sign-in path; adding it now keeps F3-06 from growing a UI task.
7. **Vitest + Testing Library** for component tests (jsdom). E2E (Playwright) belongs to F3-06.

## Tasks

- [x] F3-01-a — Backend: list endpoint (repo + service + API + contracts)
- [x] F3-01-b — Web: Vitest setup + api client features
- [x] F3-01-c — Library UI (list, states, navigation)
- [x] F3-01-d — Traditional reader (renderer, pagination, keyboard, anchors)
- [x] F3-01-e — Auth page (login/register)
- [x] V-1 — make ci green + web typecheck/lint/tests + deliberate failure
- [ ] C-1 — Work-unit commits + native review + merge + push

## Evidence

- 486 hermetic API/service tests green; 17 web component tests green (blocks 7, reader 6, library 4).
- make ci green; deliberate failure verified: removing role="note" from the unsupported placeholder
  fails 2 tests, reverted.
- Web: `npm run typecheck`, `npm run lint`, `npm run build` (standalone) all green.
- E2E library-to-reader flow deferred to F3-06 (its dedicated suite), per scope decision 7.
