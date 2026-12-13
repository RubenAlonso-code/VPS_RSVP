# CHECK — Verificación funcional de RSVP, una a una
Checklist manual para probar **todas** las funcionalidades del proyecto y validarlas con evidencia.
Complementa `INICIO.md` (arranque) y `docs/pilot/pilot-runbook.md` (operación del piloto). Los
pasos están verificados contra este repositorio; si algo cambia, la fuente de verdad es el
`Makefile`, `docs/architecture/PLAN_RSVP.md` y los ADR de `docs/decisions/`.
## Cómo usar este documento
- Marca cada casilla `[x]` solo cuando el resultado observado coincide con el esperado.
- Si algo falla: anota el detalle en **Notas** de la sección y NO marques la casilla. Un fallo
  aquí es un hallazgo, no un obstáculo: repórtalo para corregirlo.
- Secciones **[piloto]** = dentro del alcance del piloto (lectura esencial, `MODEL_MODE=disabled`).
  Secciones **[fuera de piloto]** = construidas y verificables, pero fuera del alcance del piloto.
- Las secciones de **operación** usan terminal, no navegador.
**Convención de evidencia**: para cada casilla anota (mentalmente o en notas) fecha y, si aplica,
captura o el ID del documento/prueba usado. Sin evidencia no hay validación.
---
## 0. Preparación del entorno [operación]
- [x] 0.1 `make health` — todos los servicios healthy y el punto de entrada responde de punta a punta.
- [x] 0.2 `curl -fsS http://127.0.0.1:8080/api/healthz` — 200 con `status: ok`, `app_env` correcto.
- [x] 0.3 `curl -fsS http://127.0.0.1:8080/api/metricsz` — 200 con contadores del allowlist (F9-02).
- [x] 0.4 `make ps` — los 7 servicios (`api`, `web`, `worker`, `proxy`, `postgres`, `redis`, `garage`) arriba.
- [x] 0.5 Usuarios sintéticos disponibles (`make seed` es idempotente): `lector8@example.invalid` / `Capitulo8-2026!` funciona.
**Notas:**
- 2026-10-28 · 0.1 — Primer `make health` dio FAIL: `migrate` (Exited 0, del 22/10) contado como "not running". Causa: `scripts/healthcheck.sh` solo trataba `garage-init` como one-shot y no conoce el overlay prod. **Hallazgo corregido en VPS** (rama `migrate)` añadida, backup en `healthcheck.sh.bak`; pendiente commit). Validado con `COMPOSE_EXTRA_FILES="-f infra/compose/prod.yaml" make health` → OK, 7 servicios healthy + 2 one-shot OK + e2e OK.
- 2026-10-28 · 0.2 — healthz 200 `status: ok`, pero **`app_env: development`** → NO marcado. Los contenedores se crearon hace ~16 min y `migrate` es del 22/10: el stack actual se levantó con el overlay **local** (`make up`), no con `up-prod`. → Re-desplegado con `make up-prod` (19:01Z): migrate re-ejecutado hoy OK, `make health` OK (tras ~20 s de arranque), healthz → `app_env: production`, `model_mode: disabled`. **0.2 OK.**
- Hallazgo Makefile: exportar `COMPOSE_EXTRA_FILES="-f infra/compose/prod.yaml"` rompe `make up-prod` (prod.yaml se carga 2 veces → "security_opt items … are equal"). Regla: targets `*-prod` SIN la variable; `health`/`ps`/`logs` CON ella. `healthcheck.sh` debería conocer el overlay prod por sí mismo.
- 2026-10-28 · 0.3 — metricsz 200: auth_failure 0, auth_success 0, rate_limited 0, 2xx 99, 4xx 2, 5xx 0. OK.
- 2026-10-28 · 0.4 — 7 servicios Up (healthy); garage-init Exited(0), migrate Exited(0) (22/10, huérfano para el overlay local). OK.
- 2026-10-28 · 0.5 — `make seed` x2: "0 created, 2 already present (2 tenants, 4 users each)" → idempotente OK. Login de lector8 en https://rsvp.cursosai.es → biblioteca con 3 docs `Listo` (KEEP-n56 22/10, Capitulo-8-upgrade 19/10, El Viaje del Lector 19/10). OK.
- 2026-10-28 · Hallazgo UI (biblioteca): con sesión iniciada la cabecera muestra a la vez el enlace **"Entrar"** y el botón **"Salir"**; y no indica con qué cuenta/tenant se está dentro.
## 1. Cuentas y sesiones [piloto]
- [x] 1.1 **Registro** en `/login`: crear un tenant nuevo (slug, email, contraseña) — entra a la biblioteca vacía con estado honesto (sin documentos).
- [x] 1.2 **Contraseña débil rechazada**: intentar registro con contraseña corta/simple — error de validación de campo, sin crear cuenta.
- [ ] 1.3 **Email duplicado**: registrar el mismo email otra vez — error único y no enumerable (mismo mensaje que otra causa de fallo).
- [x] 1.4 **Login correcto** con la cuenta del 1.1 — sesión iniciada, cookies `HttpOnly` + `Secure`.
- [x] 1.5 **Login fallido**: contraseña incorrecta — 401 genérico (no revela si el email existe).
- [x] 1.6 **Logout** — la sesión muere; volver con el botón atrás no reentra.
- [x] 1.7 **Sesión expirada**: tras el timeout, cualquier petición redirige a login sin error 500.
- [x] 1.8 **CSRF**: una petición de escritura sin el token CSRF se rechaza (visible en logs o con curl sin header).
**Notas:**
- 2026-10-28 · Stack en overlay prod (`app_env: production`).
- 1.1 — Registro `prueba-check` / `check1@example.invalid` / "Check Uno" → biblioteca vacía con estado honesto ("Tu biblioteca está vacía. Sube un documento para empezar a leerlo."). OK.
- Previo (adelanto de 1.5): login con email inexistente → "Authentication failed." (genérico, no enumera). Comparar con 1.5.
- Hallazgo i18n: con UI en español el error de login sale en inglés ("Authentication failed.") → revisar en 8.1.
- Hallazgo UX: formularios Entrar/Crear cuenta sin maquetar (etiquetas y campos en línea) → fácil confundir formularios.
- **1.2 — FALLO**: registro `prueba-debil` / `check2@example.invalid` / contraseña `1234` → NO muestra error; entra a una biblioteca vacía (aparentemente crea la cuenta). **Confirmado**: `users` tiene `check2@example.invalid` (19:13:45Z) y la API respondió `POST /api/v1/auth/register 201 Created`. Causa: no existe política de longitud/fortaleza mínima — solo `MAX_PASSWORD_LENGTH = 1024` (`application/identity.py:46,352`) y `max_length=1024` en `api/schemas.py:124`; el formulario web tampoco valida. Cuenta de prueba `check2` a eliminar tras corregir.
- **1.3 — NO SUPERADO (enumeración)**: registro `check1@example.invalid` + slug `prueba-dup`. Backend correcto en integridad: `uq_users_email` es UNIQUE global, API responde **409 Conflict**, no se crea usuario. Pero: (a) el 409 permite enumerar emails registrados llamando a la API con un slug aleatorio (el checklist exige error no enumerable); (b) la web, ante el 409, hace login automático con las credenciales del formulario (comportamiento documentado en INICIO.md §3) → como la contraseña coincidía, entró en silencio en la cuenta existente de `prueba-check`, sin avisar de que no se creó `prueba-dup`. Confuso para el usuario y confirma la existencia de la cuenta a quien conozca la contraseña.
- 1.4 — Login `check1` (curl a 127.0.0.1:8080/api/v1/auth/login) → 200 + `rsvp_session=<uuid>; HttpOnly; Path=/; SameSite=lax; Secure` y `rsvp_csrf=…; Path=/; SameSite=lax; Secure` (sin HttpOnly, correcto para double-submit). Sin Expires/Max-Age (cookie de sesión de navegador; la caducidad la impone el servidor → ver 1.7). OK. Mejora opcional: prefijo `__Host-` en ambas cookies.
- 1.5 — Contraseña incorrecta: `check1` (existe) vs `noexiste` → ambos **401**, cuerpo idéntico `{"code":"unauthenticated","message":"Authentication failed."}` (solo cambia request_id), tiempos 0,1519 s vs 0,1513 s (sin canal temporal). OK. (4 logins fallidos consumidos de la ventana de rate limit.)
- 1.6 — Servidor: login 200 → `/auth/me` 200 → `POST /auth/logout` (con X-CSRF-Token) 204 → reutilizar la cookie antigua en `/auth/me` → **401**. La sesión se invalida en servidor, no solo en el navegador. OK. Pendiente: botón atrás en navegador.
- 1.8 — CSRF con sesión válida: `POST /auth/logout` sin cabecera → **403** `{"code":"forbidden","message":"A valid CSRF token is required for this request."}` y la sesión sigue viva (`/auth/me` 200); token falso → **403**; token correcto → 204. OK.
- 1.7 (en curso) — TTL de sesión: 12 h absolutas (`DEFAULT_SESSION_TTL`, identity.py:41), sin timeout por inactividad. Forzada caducidad de las 4 sesiones activas de check1 vía `UPDATE sessions SET expires_at = now() - 1 min`.
- **Hallazgo seguridad (confirmado)**: el valor de la cookie `rsvp_session` (76077f60-…, del 1.4) es literalmente `sessions.id` → el token de sesión se guarda en claro en BD; quien lea la BD o un backup obtiene sesiones válidas. Recomendado: guardar solo hash (SHA-256) del token.
- Observación: check1 tenía 4 sesiones vivas simultáneas (19:11 registro, 19:19 auto-login tras 409, 19:21, 19:27 curl del 1.4). Ningún límite de sesiones concurrentes; registrar/entrar no revoca la sesión previa del navegador. Verificar en 1.6 que "Salir" en navegador rellena `revoked_at`.
- 1.6 — Navegador: Salir → atrás → ⌘R → NO reentra: la biblioteca no muestra datos ("No se pudo cargar la biblioteca. Authentication is required and no valid session was presented." + botón Reintentar). Sesión muerta. OK (seguridad).
- Hallazgo UX/i18n (1.6): sin sesión, `/` no redirige a `/login`; pinta la cabecera, el error crudo de la API en inglés y el formulario "Subir un documento" a un usuario no autenticado. Debería redirigir a login en 401.
- **1.7 — NO SUPERADO (parcial)**: sesión del navegador (bbb7a723…, 19:37:41Z) caducada por BD → ⌘R → API `GET /api/v1/documents` **401**, ningún 5xx en logs. Servidor correcto. Pero la web no redirige a `/login`: muestra la misma pantalla de error del 1.6 (mensaje API en inglés + Reintentar + formulario de subida). El checklist exige redirección.
- Observación: "Salir" con sesión ya caducada → `POST /auth/logout` 401 (la web acaba en /login igualmente). Aceptable; idealmente logout idempotente (204).
- **Resumen sección 1 (2026-10-28)**: OK 1.1, 1.4, 1.5, 1.6, 1.8 · FALLAN 1.2 (sin política de contraseña mínima), 1.3 (enumeración por 409 + auto-login silencioso), 1.7 (sin redirección a login en 401). Hallazgos extra: token de sesión en claro en BD; sesiones concurrentes ilimitadas; mensajes de API en inglés en UI española; cabecera muestra "Entrar" y "Salir" a la vez; formularios sin maquetar.
- **2026-10-29 · Re-verificación tras correcciones** (commits 689f885 1.2, 4322615 1.3, 0b9ae71 1.7, aff96ae S5, 0d1c098 S6, 01684bd S4/ADR 0052). Contenedores `api` y `web` creados 2026-10-29 06:42Z, posteriores al último commit de código; healthz `app_env: production`.
- S6 — Formularios "Entrar" y "Crear cuenta" ahora en tarjetas separadas y maquetadas. OK.
- **1.2 — SUPERADO**: web bloquea `1234` con aviso "Usa al menos 10 caracteres" (`minLength`). API (`RegisterRequest.password` `min_length=10`): `1234` y `Abcdefg1!` (9) → **422** `validation_error`, `field: body.password`; sin 201. OK.
- 1.3 (en curso) — Enumeración documentada como hueco conocido en `docs/architecture/identity-and-authorization.md:54-56` (requiere verificación por email); no figura como riesgo aceptado en ADR ni threat-model. Intento A (`check1@example.invalid` + slug `prueba-dup2`) → la web **entra en una biblioteca vacía** con cabecera `check1@example.invalid · prueba-dup2`. BD: API `register 201` + `login 200`; único usuario `check%` es `check1@example.invalid` en `prueba-dup2` (19:01:44Z). Ya no existen `check1`/`prueba-check` ni `check2` de ayer → la BD no conserva las cuentas del 28/10, así que el email NO estaba registrado y el 201 es correcto. **Intento A inválido** (no probaba duplicado). `uq_users_email` sigue UNIQUE global. Repetir con el `check1` actual. La BD NO se reinició: siguen los tenants del 08/10 y 19/10 (`acme-industries`, `globex-labs`, `lector-pruebas`, `casa`) y 4 documentos; solo faltan los tenants de prueba del 28/10 (`prueba-check`, `prueba-debil`) → se limpiaron en el ciclo de correcciones (falta registrarlo en notas).
- **1.3 — PARCIAL (UX corregida, enumeración abierta)**: A) email existente `check1` + slug nuevo `prueba-dup3` → **409**; B) email nuevo `check5` + slug existente `prueba-dup2` → **409**. En ambos la web se queda en `/login` con el mismo mensaje en español ("Ya existe una cuenta u organización con estos datos. Inicia sesión con tu cuenta en lugar de crear otra."), **sin login automático** (ningún `auth/login` tras el 409). BD: no se crean `prueba-dup3` ni `check5`. Mensaje único para ambas causas ✓. NO marcado: un 409 a la API con slug aleatorio sigue revelando que el email existe — hueco documentado (`identity-and-authorization.md:54-56`, requiere verificación por email). Para cerrar: aceptar el riesgo en `docs/security/threat-model.md` (mitigación: rate limiting ADR 0046) o implementar verificación por email.
- S4 — `sessions` tiene `token_hash varchar(64)` con índice UNIQUE `ix_sessions_token_hash`; `id` es un UUID independiente del token. Cookie `rsvp_session` en navegador = `358f0bb8-3301-4f42-8c85-3884…`; ninguna fila de `sessions` de check1 tiene ese `id` (2ad62c1c…, 86aa1b49…, b7c5b7db…), y `token_hash` es hex de 64; `sha256("358f0bb8-…-3884c26e5291")` → `4fb53ef1b534…` = `token_hash` de la sesión 2ad62c1c (19:16:07Z). La BD solo guarda el hash. **S4 OK.**
- Observación: check1 tiene 2 sesiones vivas a la vez (19:14:21Z y 19:16:07Z), sin `auth/logout` registrado entre ambas.
- 1.7 (en curso) — `UPDATE` caduca 2 sesiones de check1 (fa8294ac 19:01:44Z del auto-login tras registro, b7c5b7db 19:09:33Z) → ⌘R → API `GET /documents` **401** y `GET /auth/me` **401**, sin 5xx. Navegador: redirige a `/login` (formularios limpios, sin pantalla de error ni mensaje de API en inglés). **1.7 SUPERADO.**
- **Hallazgo / posible regresión 1.6**: el único logout en 15 min es `POST /api/v1/auth/logout` **403 Forbidden** (CSRF) → "Salir" desde la web no revocó la sesión fa8294ac (seguía viva hasta el UPDATE). Investigar si la web envía `X-CSRF-Token` tras registro/login (¿afectado por S4/ADR 0052?). Re-probar 1.6 en navegador.
- **1.6 — REGRESIÓN CONFIRMADA (desmarcado)**: login check1 → "Salir" en navegador → API `POST /api/v1/auth/logout` **403 Forbidden** (CSRF); la sesión 2ad62c1c (hash 4fb53ef1b534) queda con `revoked_at` NULL y viva hasta su TTL de 12 h, aunque la web lleva a `/login`. "Salir" solo cierra en apariencia. El 28/10 (antes de las correcciones) el logout con token devolvía 204. Sospecha: cambio de la cabecera (aff96ae, S5) o del flujo de auth en la web, que no envía `X-CSRF-Token` = cookie `rsvp_csrf`. El CSRF del servidor (`csrf_protect`, double-submit) es correcto. **Causa localizada** (no es regresión de aff96ae, que no toca el botón): `apps/web/lib/api.ts` → `logout()` usa `postJson()` (l.141-148), que envía solo `Content-Type`/`Accept` **sin `X-CSRF-Token`** (no usa `csrfWriteHeaders` de `lib/config.ts`) → 403. Y `logout()` (l.187-189) ignora el status de la respuesta → el 403 no lanza error y `LogoutButton` navega a `/login` como si hubiera salido. Probablemente el fallo existía ya el 28/10: el 204 de entonces fue con `curl` y token manual; el "Salir" del navegador solo se vio con sesión caducada (401). Fix: `logout()` con `csrfWriteHeaders()`, éxito solo en 204 (y 401 = ya sin sesión), resto → `ApiError`; test en `api.test.ts` que exija la cabecera.
- **1.6 — CORREGIDO Y SUPERADO (2026-10-29 19:30Z)**: parche en VPS a `apps/web/lib/api.ts` (`logout()` con `csrfWriteHeaders`, éxito solo en 204/401, resto → `ApiError`; backup `api.ts.bak`) + `make up-prod` (build de Next OK). Login → Salir → API `POST /auth/logout` **204**; sesión 9e47bcce… con `revoked_at` 19:30:14Z. Commit `12218e1` (api.ts + 3 tests en `api.test.ts`: cabecera CSRF, 401 = ya fuera, 403 → `logout_failed`).
- Observación: las sesiones anteriores de check1 (4fb53ef1…, 1ca33ccc…) siguen vivas hasta su TTL: el logout solo revoca la sesión actual. Coherente con "sesiones concurrentes ilimitadas" (hallazgo del 28/10).
- **Resumen sección 1 (2026-10-29)**: OK 1.1, 1.2, 1.4, 1.5, 1.6, 1.7, 1.8 + S4 (hash de sesiones), S5 (cabecera con cuenta, sin "Entrar"), S6 (formularios). PENDIENTE 1.3 (UX corregida; enumeración por 409 sin decidir: aceptar riesgo en threat-model o verificación por email). Pendientes de repo: commit de `scripts/healthcheck.sh` (sección 0); limpiar cuenta de prueba `check1`/`prueba-dup2`. Abiertos del 28/10: mensajes de API en inglés en UI española (→ 8.1); sesiones concurrentes ilimitadas.
## 2. Subida de documentos por formato [piloto]
Para cada formato, sube un archivo pequeño y verifica: la subida completa, el procesamiento termina en `ready`, y el documento aparece legible.
- [x] 2.1 **Markdown (.md)** — con encabezados, negritas, listas y enlaces.
- [x] 2.2 **Texto plano (.txt)** — con acentos y caracteres no-ASCII (procedencia byte-exacta).
- [x] 2.3 **DOCX** — con párrafos, encabezados y una tabla (F4-02: safety de archivos).
- [x] 2.4 **EPUB** — con capítulos (la estructura debe mapear a capítulos, F4-03).
- [ ] 2.5 **PDF con texto** — extracción con posiciones (F4-04).
- [ ] 2.6 **PDF escaneado** — el OCR selectivo entra solo donde hace falta (F4-05; más lento: es lo esperado).
- [ ] 2.7 **HTML** — se extrae el contenido, no el markup.
- [ ] 2.8 **Rechazo honesto de un formato no soportado** (p. ej. `.exe` o binario aleatorio) — error claro, sin colgar la interfaz.
- [ ] 2.9 **Cuota**: un archivo mayor que el límite — rechazado con el mensaje de cuota (F1-03).
- [ ] 2.10 **Subida reanudable**: recargar la página a mitad de una subida grande y reintentar — la sesión de subida se recupera sin duplicar (F1-03).
- [ ] 2.11 **Escaneo de malware**: un archivo de prueba EICAR — rechazado por el escáner (ADR 0027), con estado de error visible.
**Notas:**
- 2026-10-29 · Archivos de prueba en `RSVP/pruebas-s2/` (Mac). Cuenta: `check1@example.invalid` (tenant `prueba-dup2`).
- **Hallazgo bloqueante (web)**: el selector solo permite `.txt` → `UploadForm.tsx:126` `accept=".txt,text/plain"`, y la subida envía SIEMPRE `content_type: TXT_MIME` (`text/plain`, l.21/69) sea cual sea el archivo. La API sí admite los 6 tipos (`INGESTIBLE_CONTENT_TYPES` en `domain/ingestion.py`: txt, md, html, docx, epub, pdf). → Desde la web solo es probable el 2.2; 2.1 y 2.3–2.7 bloqueados hasta corregir la web (accept ampliado + content_type por extensión, ya que Safari deja `file.type` vacío para .md/.epub).
- 2026-10-29 19:56Z · **Fix aplicado en VPS (sin commit)**: `UploadForm.tsx` con mapa extensión→tipo (`contentTypeFor`), extensión desconocida → `application/octet-stream`, `accept` = .txt/.md/.markdown/.html/.htm/.docx/.epub/.pdf (backup `UploadForm.tsx.bak`). `make up-prod` + `make health` OK (9 servicios; `make health` ya reconoce `migrate` sin `COMPOSE_EXTRA_FILES`).
- **2.1 — SUPERADO**: `2.1-markdown.md` → documento 4a72a710-… `Listo`; modo tradicional: título y apartados como encabezados, sin `#`, `**` ni `[]()` literales; texto del enlace conservado sin URL; listas como párrafos (sin viñetas ni números — aceptable para RSVP); cada palabra subrayada = click-to-seek. OK.
- **2.2 — SUPERADO**: `2.2-texto-utf8.txt` → b1185575-… `Listo`; todos los caracteres correctos (ÁÉÍÓÚ ñÑ üÜ ¿¡ «» — … Ça Straße ångström naïve 東京 Ελληνικά °C € % ½ © ™), sin mojibake. Los saltos de línea simples se funden en un párrafo (líneas 2–4 del original) — aceptable.
- Observación UI: en la vista del documento aparece abajo a la derecha un texto suelto "Ningún archivo seleccionado" (parece un input de archivo visible fuera de lugar).
- **2.3 — SUPERADO**: `2.3-documento.docx` → 348f8e3f-… `Listo`; encabezados (Primer apartado, Tabla de datos, Conclusión), ambos párrafos, tabla convertida a filas con celdas separadas por "·" (Formato · Estado · Notas / DOCX · Listo · Con tabla / EPUB · Pendiente · Con capítulos) y párrafo final presente. Detalle menor: el título del documento ("Prueba de DOCX", estilo Título de Word) sale como párrafo normal, no como encabezado.
- **2.4 — FALLO**: `2.4-libro.epub` → 23e0a25c-d749-4d68-bd9a-8a97d0943442 llega a `Listo` pero el lector tradicional está **vacío** (solo "Fin del documento"). El EPUB es válido (EPUB 3 generado con pandoc: container.xml → EPUB/content.opf, spine title_page + ch001–ch003, cada capítulo con `<section><h1>…</h1><p>…</p></section>`). Doble problema: (a) el extractor EPUB no extrae el texto; (b) un documento sin contenido se marca `Listo` en vez de `failed` con motivo (choca con 3.1). **Causa (código)**: `epub_extractor.py` `_hardened_iterparse` (l.93-112) lanza `InvalidValue` ante CUALQUIER `<!DOCTYPE` → cada capítulo XHTML con `<!DOCTYPE html>` (estándar en EPUB 3 y en pandoc; EPUB 2 usa el DOCTYPE PUBLIC de XHTML 1.1) se registra como `broken_chapters` (ADR 0023 D5, "estado parcial seguro") y el libro termina `ready` sin texto. Afecta a casi cualquier EPUB real. Fix propuesto: aceptar y retirar un DOCTYPE **sin subconjunto interno** (`[`), que no puede declarar entidades; seguir rechazando el resto. Y que un libro con todos los capítulos rotos/sin texto termine `failed` con motivo. **Confirmado en ejecución** (`EpubExtractor().extract` en el contenedor api): `token_count=0`, `block_count=0`, `broken_chapters=4`, `unsupported_parts` = title_page + ch001–ch003.
- **PENDIENTE DE CORRECCIÓN — 2.4 EPUB — CORREGIDO EN REPO (2026-10-29, commit 5f1f99a; no marcar 2.4 hasta re-probar en VPS)**:
  1. ✅ `epub_extractor.py` `_hardened_iterparse`: acepta y retira un DOCTYPE sin subconjunto interno (`<!DOCTYPE html>`, PUBLIC de XHTML 1.1; regex `_INERT_DOCTYPE`, no se resuelve ni parsea ningún DTD); sigue rechazando cualquier DOCTYPE con `[` (declaración de entidades). Nota añadida en ADR 0023 (excepción de hardening).
  2. ✅ Un documento sin texto extraído (`token_count=0`) termina `failed` con motivo accionable (causas probables + contadores del reporte), regla genérica en `IngestionService.run_ingestion` que cubre TODOS los extractores, no solo EPUB. Nunca `ready`.
  3. ✅ Tests red-green: EPUB con `<!DOCTYPE html>` extrae texto; PUBLIC XHTML 1.1 extrae; DOCTYPE con `[<!ENTITY…>]` y SYSTEM+subconjunto siguen rechazados; libro todo-roto → `failed`; texto solo-blancos → `failed` sin persistir nada. Verificación ampliada: 164 passed / 4 skipped en 9 suites de ingesta.
  4. ✅ Re-probado en VPS (2026-11-08, tras `make up-prod` con los commits): **2.4 SUPERADO** —
     `2.4-libro.epub` (EPUB 3, `<!DOCTYPE html>` en los 3 capítulos) subido por la API pública
     en tenant limpio `prueba-t3`: `POST /ingestion` → `ready` en ~2 s (antes: `Listo` pero vacío).
     Tradicional: export con título y los 3 capítulos como encabezados, cada uno con su párrafo.
     RSVP: 59 tokens, `language: es`, `model_mode: disabled`, 4 nodos (portada + 3 capítulos).
     Matiz: la portada titulada también es heading → la barra de progreso dice "Capítulo X de 4"
     (portada + 3). Mismo comportamiento ya observado con el DOCX en 2.3/5.11 — decisión de
     producto pendiente allí, no defecto de extracción. Verificación por API; confirmación
     visual en navegador pendiente si se quiere evidencia de pantalla.

## 3. Ingesta y calidad [piloto]
- [ ] 3.1 **Estados visibles**: un documento recién subido pasa por `processing` y llega a `ready` (o `failed` con mensaje accionable — nunca se queda colgado silenciosamente).
- [ ] 3.2 **Ingesta idempotente**: re-solicitar ingesta del mismo documento — colapsa sobre el job existente, no duplica (F2-03).
- [ ] 3.3 **Charset**: un `.txt` en latin-1 (no UTF-8) — la escalera de decodificación lo detecta y se lee bien; con `charset_override` se corrige si falla (ADR sobre decodificación).
- [ ] 3.4 **Vista previa de calidad**: si la extracción es dudosa, la vista previa permite corrección de idioma/charset versionada (F4-06, ADR 0026) — se crea una versión nueva, no se pisa la anterior.
- [ ] 3.5 **Documento grande (tope)**: subir ~300 KB de texto — ingesta completa en torno a los 12 s medidos (`docs/pilot/known-limits.md`); **no subir más de ~300 KB en el piloto** (tope registrado).
**Notas:**
## 4. Biblioteca [piloto]
- [ ] 4.1 **Listado** — título, estado y fecha correctos; orden estable.
- [ ] 4.2 **Borrado con confirmación** — pide confirmación explícita; tras confirmar, el documento desaparece del listado (el borrado es un job: puede tardar unos segundos).
- [ ] 4.3 **Borrado completo en la práctica**: tras el borrado, el documento ya no es accesible por URL directa (404/403), y su contenido ya no se lee.
- [ ] 4.4 **Estado de error accionable**: si una subida falla (2.8/2.11), la biblioteca lo muestra con motivo, no como desaparecido.
**Notas:**
## 5. Lector RSVP [piloto] — el diseño de la maqueta (ADR 0041)
- [ ] 5.1 **Pivote ORP fijo**: al reproducir, la letra resaltada (roja) queda SIEMPRE en la misma posición de pantalla; el texto aledaño fluye alrededor.
- [ ] 5.2 **Retícula**: las líneas guía superior/inferior con su marca central están fijas y apuntan al pivote.
- [ ] 5.3 **WPM**: subir/bajar la velocidad (botones −/+ y flechas ↑/↓, pasos de 25) — se aplica en la frase siguiente, sin reiniciar ni perder posición (rebuild instantáneo, ADR 0047).
- [ ] 5.4 **Reproducción/pausa** con **Espacio** — pausa y reanuda en el fotograma exacto.
- [ ] 5.5 **Frase al pausar**: al pausar aparece la frase completa con la palabra actual resaltada; al reproducir se oculta (D4).
- [ ] 5.6 **Click-to-seek**: clic en cualquier palabra de la frase pausada — salta a ese fotograma (D4).
- [ ] 5.7 **Navegación por frases** (← / →) — avanza/retrocede una frase completa, no un fotograma (D5).
- [ ] 5.8 **Focus mode**: durante la reproducción, el chrome (cabecera, controles) se desvanece; mover el puntero lo revela ~1,8 s ("peek") y vuelve a ocultarse (D3).
- [ ] 5.9 **Teclado nunca oculto**: navegar con Tab durante la reproducción — recibir el foco devuelve el chrome visible (pin de F6-03).
- [ ] 5.10 **Keymap remapeable** (F6-03): rebina una tecla (p. ej. pausa a otra tecla) — funciona y persiste tras recargar; tiene opción de restaurar los valores por defecto.
- [ ] 5.11 **Progreso**: capítulo `X de Y`, porcentaje y tiempo restante calculados del plan; las marcas de capítulo en la barra coinciden con los capítulos reales del documento (D6).
- [ ] 5.12 **Tasa medida**: al pausar se muestra la tasa REAL (palabras presentadas / tiempo de reproducción) junto a la teórica (D6).
- [ ] 5.13 **Deriva**: si el navegador pierde ritmo, el aviso de deriva aparece con la paleta del tema (banner `--rsvp-hl`, legible en oscuro).
- [ ] 5.14 **Posición persistente**: cerrar y volver a entrar — el lector retoma la posición del dispositivo.
**Notas:**
- 2026-10-29 · **Hallazgo (navegación)**: en la vista de lectura RSVP (tras pulsar "Cambiar a lectura RSVP" desde un documento, p. ej. el DOCX 348f8e3f-…), el enlace **"Volver a la biblioteca"** lleva a una página **404**. En la vista tradicional el enlace "← Biblioteca" funciona. Pendiente: anotar la URL de destino del 404 y revisar el `href` del enlace en el lector RSVP.
- Observación (2026-10-29): en RSVP, el DOCX muestra "Capítulo 1 de 4" (los encabezados se usan como capítulos) y la etiqueta "Modelo lingüístico validado" aunque el piloto corre con `MODEL_MODE=disabled` — revisar en 5.11 y sección 10.
- **Corregido en repo (2026-10-29, commit ec8a062)**: el enlace "Volver a la biblioteca" del lector RSVP apuntaba a `/documents` (ruta inexistente → 404); ahora apunta a `/` (la home de la biblioteca, como la vista tradicional). Href fijado por test nuevo (`page.test.tsx`).
- **Corregido en repo (2026-10-29, commit 57cf29e)**: la etiqueta "Modelo lingüístico validado" se oculta cuando el servidor reporta `model_mode: disabled` — el piloto corre con `MODEL_MODE=disabled` (ADR 0051), así que anunciar validación era deshonesto. Implementación: `PlaybackTokensResponse` gana el campo aditivo `model_mode` (fuente única: `settings` de la API; contrato dorado y cliente TS regenerados, `contracts-check` sin cambios breaking); `RsvpReader` oculta la nota con la política `disabled` y la mantiene con campo ausente (contrato antiguo) o cualquier otra política — pinado por 3 tests. Verificado: 243 tests web, typecheck (`client-check`) OK.
- Ambos hallazgos requieren re-prueba en VPS tras desplegar (junto con la de 2.4). El punto de los capítulos DOCX por encabezados queda como observación para 5.11/sección 10 (no es defecto corregible sin decisión de producto).
## 6. Lector tradicional y sincronía de modos [piloto]
- [ ] 6.1 **Lectura tradicional** (tecla **T** o el cambio de modo): texto a ancho cómodo con la misma paleta; las palabras permiten click-to-seek al RSVP.
- [ ] 6.2 **Sincronía RSVP→tradicional**: al cambiar de modo, el tradicional abre en la posición actual del RSVP.
- [ ] 6.3 **Sincronía tradicional→RSVP**: leer varias frases en tradicional y volver — el RSVP retoma la posición del tradicional.
- [ ] 6.4 **Posición por dispositivo**: dos navegadores/dispositivos distintos mantienen posiciones independientes para el mismo documento.
**Notas:**
## 7. Offline / PWA [piloto]
- [ ] 7.1 **Descarga offline**: descargar un documento para uso sin conexión (F6-01) — estado de descarga visible y completado.
- [ ] 7.2 **Lectura offline**: con conexión cortada (DevTools → offline), el documento descargado se lee completo, incluida la continuación del RSVP.
- [ ] 7.3 **Cola de sincronización**: hacer progreso estando offline — al reconectar, la sincronización sube los cambios (F6-02).
- [ ] 7.4 **Conflicto de sincronización**: generar progreso desde dos dispositivos y reconciliar — la política de conflicto elige con regla documentada, sin perder progreso silenciosamente.
- [ ] 7.5 **Estado de sync honesto**: la interfaz muestra cuándo hay cambios pendientes de subir.
**Notas:**
## 8. Internacionalización [piloto]
- [ ] 8.1 **Cambio de idioma de interfaz** (es/en) — todos los textos del lector y la biblioteca cambian, sin mezclar idiomas.
- [ ] 8.2 **Persistencia**: recargar — el idioma elegido se mantiene.
- [ ] 8.3 **Dirección de lectura**: un documento en un idioma RTL (si se prueba) se presenta con las reglas lógicas espejadas (F6-04).
**Notas:**
## 9. Temas y accesibilidad [piloto] — condición del go/no-go
- [ ] 9.1 **Tema claro/oscuro** (toggle en el lector) — contraste suficiente en ambos (pivote `#cf3426`/`#ff6a58`); el sistema (`prefers-color-scheme`) es el valor por defecto.
- [ ] 9.2 **Persistencia del tema** — la elección explícita gana al sistema hasta borrarla.
- [ ] 9.3 **`prefers-reduced-motion`** (activarlo en el SO): sin animaciones del pivote ni transiciones del chrome.
- [ ] 9.4 **Alto contraste manual** (toggle) y **`prefers-contrast: more`** del sistema — borde 2px en botones, fondos sólidos; el botón de play mantiene contorno visible.
- [ ] 9.5 **Escala de fuente del lector** — sube/baja el tamaño del texto RSVP y tradicional sin romper la retícula (F6-03).
- [ ] 9.6 **Navegación completa por teclado**: subir un documento, leer, pausar, cambiar de modo y borrar un documento SIN usar el ratón — todo alcanzable y con foco visible.
- [ ] 9.7 **Evaluación manual grabada con lector de pantalla** ⬅️ **esta casilla es la condición 1 del go/no-go** (`docs/a11y/manual-scripts.md`): recorrido grabado (vídeo/notas fechadas) de subida → leer → progreso → offline con NVDA/VoiceOver.
**Notas:**
## 10. Aprendizaje y adaptación [fuera de piloto] — construidas, no habilitadas en el piloto
> Estas funcionalidades existen y están verificadas por suite, pero el piloto corre con
> `MODEL_MODE=disabled` (ADR 0051): no forman parte del alcance inicial. Probarlas aquí documenta
> su estado; su habilitación en piloto es una decisión aparte con sus propios gates (ADR 0051 D6).
- [ ] 10.1 **Calibración** (F5-01): sesión de calibración con pasajes; perfiles resultantes coherentes.
- [ ] 10.2 **Evaluación** (F5-02): cuestionario determinista con versionado de preguntas.
- [ ] 10.3 **Plan de entrenamiento** (F5-03): plan por perfil de modo.
- [ ] 10.4 **Insights** (F5-04): explicaciones transparentes sin score opaco.
- [ ] 10.5 **Flashcards SRS** (F7-04): creación y repaso con programación espaciada.
- [ ] 10.6 **Adaptación** (F8-02/F8-03): el lazo de control propone cambios con explicación y deshacer; el modo fijo respeta la decisión del usuario.
**Notas:**
## 11. Exportaciones y privacidad [piloto]
- [ ] 11.1 **Exportar actividad** (F5-06): descargar el export — contiene los datos esperados, formato correcto.
- [ ] 11.2 **Borrado de export** — el export se elimina y deja de estar disponible.
- [ ] 11.3 **Borrado de cuenta/documento con retención**: el flujo de borrado (F5-06/T18) respeta la retención documentada (`docs/security/privacy-retention.md`).
**Notas:**
## 12. Aislamiento entre tenants [piloto]
- [ ] 12.1 **Dos tenants**: con el usuario del 1.1 y `lector8`, cada uno sube un documento.
- [ ] 12.2 **Invisibilidad cruzada**: ningún usuario ve el documento del otro en el listado.
- [ ] 12.3 **Acceso directo rechazado**: abrir por URL directa el documento del otro tenant — 403/404, nunca 500.
- [ ] 12.4 **Jobs y exports aislados**: los jobs del otro tenant no aparecen ni se pueden reclamar desde la interfaz.
**Notas:**
## 13. Operación y recuperación [operación]
> Los drills completos están en `docs/pilot/failure-drills.md` y el rollback en
> `docs/deploy/release-checklist.md`. Aquí va la versión corta de validación periódica.
- [ ] 13.1 **Backup**: `make backup` — crea el bucket cifrado + manifiesto; anota el stamp.
- [ ] 13.2 **Verificación**: `make verify-backup` — el backup del 13.1 verifica OK.
- [ ] 13.3 **Consistencia**: `make check-consistency` — 0 defectos.
- [ ] 13.4 **Restore aislado (drill)**: restaurar a BD desechable + prefijo de drill (`docs/runbooks/restore.md`) — comparación byte-idéntica.
- [ ] 13.5 **Drill Redis** (`docs/pilot/failure-drills.md` D1): ingesta falla con 5xx honesto, fila en cola visible, recuperación por re-solicitud.
- [ ] 13.6 **Drill Garage** (D2): subida falla cerrada, lectura de documentos `ready` intacta.
- [ ] 13.7 **Drill worker** (D3): ingesta 202 con cola creciendo, drena al reiniciar.
- [ ] 13.8 **Rollback** (checklist paso 9): retag del sha previo + `make up-prod-no-build` — stack sano en ambos sentidos.
- [ ] 13.9 **Migración fallida** (checklist paso 8, en BD desechable): `migrate` Exited(1), la app NO arranca a medias.
**Notas:**
## 14. Rate limiting y resiliencia de superficie [piloto]
- [ ] 14.1 **Login rate-limited**: 11 logins fallidos seguidos — a partir del límite (10/900 s), 429 con mensaje claro (ADR 0046/F9-01).
- [ ] 14.2 **API rate-limited**: ráfaga de peticiones desde un cliente — 429 pasados los 240/min; el servicio sigue sano (healthz 200).
- [ ] 14.3 **Recuperación**: tras la ventana, el servicio vuelve a aceptar sin intervención.
**Notas:**
---
## Registro de ejecución
| Fecha | Secciones validadas | Casillas fallidas | Notas |
| --- | --- | --- | --- |
| 2026-10-28 | 0, 1 | 1.2, 1.3, 1.7 | Primera pasada; hallazgos S4–S6 |
| 2026-10-29 | 1 (re-verificación) | 1.3 (parcial) | 1.6: regresión de logout (403 CSRF) corregida en el momento |
| 2026-10-29 | 2, 5 (correcciones en repo) | 2.4 (pendiente re-probar en VPS) | Commits 5f1f99a (EPUB DOCTYPE + failed sin texto), ec8a062 (enlace biblioteca), 57cf29e (etiqueta modelo); pendiente desplegar y re-probar |
| 2026-11-08 | 2.4 (re-prueba T3 en VPS) | — | `make up-prod` + `make health` OK; EPUB de prueba subido por API → `ready` con los 3 capítulos extraídos (tradicional y RSVP); 2.4 marcado |
**Recuerda**: la casilla **9.7** (evaluación de accesibilidad grabada) es la condición que separa
el "go condicional" del go definitivo en `docs/pilot/go-no-go.md`.