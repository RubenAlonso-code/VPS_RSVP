# check-section1-fixes — close the failed checks and security findings of CHECK.md section 1

CHECK.md section 1 (2026-10-28 pilot-stack validation) failed three checks and surfaced findings.
The user chose: min-10 password policy (NIST-style), uniform-409 without web auto-login, SHA-256
session-token hashing with migration, and all three web extras (header account, styled login
forms, 401 redirect).

## Specs

- **S1:** "1.2 — FALLO: registro … contraseña `1234` → NO muestra error; entra a una biblioteca
  vacía (aparentemente crea la cuenta)" — registration must reject passwords shorter than 10
  characters with a field-level validation error (API 422 + web form validation), and no account
  is created. No complexity rules (NIST SP 800-63 style).
- **S2:** "1.3 — NO SUPERADO (enumeración): … (a) el 409 permite enumerar emails registrados …
  (b) la web, ante el 409, hace login automático" — duplicate email and duplicate tenant slug
  return the SAME generic 409 message (already the case; keep it uniform), the web NEVER
  auto-logs-in after a 409 and shows a clear dedicated error; the residual existence-probe risk
  is documented, not hidden.
- **S3:** "1.7 — NO SUPERADO (parcial): … la web no redirige a `/login`: muestra la misma pantalla
  de error" — any 401 from an auth-required page load redirects to `/login` instead of rendering
  the raw API error and an upload form to an unauthenticated user.
- **S4:** "Hallazgo seguridad (confirmado): el valor de la cookie `rsvp_session` … es
  literalmente `sessions.id` → el token de sesión se guarda en claro en BD" — the sessions table
  stores only a SHA-256 hash of the session token; the cookie carries an unguessable random
  token; existing plaintext sessions are invalidated by the migration (users re-login).
- **S5:** "Hallazgo UI (biblioteca): con sesión iniciada la cabecera muestra a la vez el enlace
  'Entrar' y el botón 'Salir'; y no indica con qué cuenta/tenant se está dentro" — with an active
  session the header shows the account (email/display name and tenant) and no "Entrar" link.
- **S6:** "Hallazgo UX: formularios Entrar/Crear cuenta sin maquetar (etiquetas y campos en
  línea)" — the login/register forms are stacked and visually distinguishable with the existing
  design language.

## Tasks

- **T1** [S1] — password policy: API (`_assert_password_acceptable` + `RegisterRequest` +
  `LoginRequest`?) and web register form validation, i18n strings. RED-first. Route: inline.
  Commit: feat(auth).
- **T2** [S2] — web: `register()` stops swallowing 409; login page shows dedicated error, no
  auto-login; update errors.py known-gap note + INICIO.md §3. Route: inline. Commit: fix(auth).
- **T3** [S3] — web: 401 redirect to `/login` on auth-required page loads. Route: inline.
  Commit: fix(web).
- **T4** [S5] — header: active account/tenant, no "Entrar" when authenticated. Route: inline.
  Commit: fix(web).
- **T5** [S6] — login page form styling. Route: inline. Commit: fix(web).
- **T6** [S4] — session token hashing: migration + issue/lookup by SHA-256 hash, own commit,
  RED-first, docs (security notes). Route: inline. Commit: feat(auth-security).
- **T7** [S1-S6] — gates (`make ci`), CHECK.md left to the user (their working copy), memory.

## Log

- **L1** (2026-10-28) — User: "Lee el CHECK.md que ya tengo las pruebas de la sección 1 y hay que
  solucionar issues." CHECK.md section 1 notes (2026-10-28, prod overlay) are the evidence base:
  1.2 FAIL (no password policy), 1.3 FAIL (enumeration + silent auto-login), 1.7 FAIL (no
  redirect on 401), plus findings: plaintext session token (S4), header shows Entrar+Salir (S5),
  unstyled forms (S6). User decisions: min-10 password; uniform 409 + no auto-login; hash with
  migration now; header + forms + 1.7 included. Test accounts `check2` (and `prueba-dup` attempt)
  to be deleted from the stack after fixes — user action, destructive.
- **L2** (2026-10-28) — All six tasks closed inline, each behavior change RED-first:
  `689f885` password min-10 (API domain+schema+web form, RED 2 failed → green); `4322615`
  register-409 surfaced, no auto-login (RED contract test), errors.py gap narrowed, INICIO.md §3
  updated; `0b9ae71` 401 → /login redirect in library + both readers (RsvpReader test mock needed
  importOriginal so ApiError survives); `aff96ae` /me now reports email/display_name/tenant_slug
  (Actor extended additively), header names the account and drops Entrar; `0d1c098` login forms
  as cards; `01684bd` session tokens stored only as SHA-256 (ADR 0052, migration 0017 with
  sha256(id::text) backfill so live cookies survive the deploy; presenting the row id no longer
  authenticates; tests moved from session.id to session.token credentials). Gates: API 1112
  passed, web 232 passed, tsc/mypy/ruff clean, `make ci` green. Risk: item 1+2 (migration 0017
  rewrites stored session data format — covered by ADR 0052 backfill analysis; security surface
  — covered by the new fail-closed lookup and full auth suite). CHECK.md left uncommitted: the
  user's working copy.
