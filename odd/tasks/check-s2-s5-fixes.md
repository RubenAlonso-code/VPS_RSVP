# CHECK secciones 2 y 5 — corregir los hallazgos de código

Corrige el código que describen las notas de las secciones 2 (ingesta EPUB) y 5 (lector RSVP)
de `CHECK.md`. Fuente: petición del usuario del 2026-10-29: «Lee el fichero CHECK.md y arregla
las notas de la sección 2 y 5.» — aclarado como «corregir el código que describen las notas».

## Specs

- S1: «`epub_extractor.py` `_hardened_iterparse`: aceptar y retirar un DOCTYPE sin subconjunto
  interno (`<!DOCTYPE html>`, PUBLIC de XHTML 1.1); seguir rechazando cualquier DOCTYPE con `[`
  (declaración de entidades). Nota en ADR 0023.»
- S2: «Un documento sin texto extraído (todos los capítulos rotos, `token_count=0`) debe terminar
  `failed` con motivo legible, no `ready`. Revisar el mismo caso en los demás extractores
  (relacionado con 3.1).»
- S3: «Tests: EPUB con `<!DOCTYPE html>` extrae texto; DOCTYPE con `[<!ENTITY …>]` sigue
  rechazado; libro vacío → `failed`.»
- S4: «Re-probar con `pruebas-s2/2.4-libro.epub`: 3 capítulos en tradicional y
  `capítulo X de 3` en RSVP.» (verificación en VPS con despliegue; fuera de esta sesión)
- S5: «en la vista de lectura RSVP (tras pulsar "Cambiar a lectura RSVP" desde un documento,
  p. ej. el DOCX 348f8e3f-…), el enlace **"Volver a la biblioteca"** lleva a una página **404**.»
- S6: «en RSVP, el DOCX muestra "Capítulo 1 de 4" (los encabezados se usan como capítulos) y la
  etiqueta "Modelo lingüístico validado" aunque el piloto corre con `MODEL_MODE=disabled` —
  revisar en 5.11 y sección 10.» — la parte corregible en código es la etiqueta; los capítulos
  por encabezados DOCX quedan como observación para 5.11/sección 10.

Decisiones de implementación:
- S6: la web no conoce `MODEL_MODE`. Se expone `model_mode` (de `settings`) en
  `PlaybackTokensResponse` (`apps/api/app/api/content.py`), campo aditivo del contrato, y
  `RsvpReader.tsx` oculta la nota de soporte cuando vale `disabled`. Fuente única de verdad:
  la API. Sin variables `NEXT_PUBLIC_*` duplicadas.
- S5: el enlace correcto es `/` (la biblioteca es la home; la vista tradicional ya enlaza `/`).
  `/documents` no existe como ruta.

## Tasks

- T1 (S1, S3) — DONE, commit `5f1f99a`: `epub_extractor.py` acepta/retira DOCTYPE sin subconjunto
  interno (`_INERT_DOCTYPE`), rechaza DOCTYPE con `[`; nota de excepción de hardening en
  `docs/decisions/0023-epub-ingestion.md`. 4 tests red-green en `test_epub_ingestion.py`.
- T2 (S2, S3) — DONE, commit `5f1f99a`: regla genérica en `IngestionService.run_ingestion`
  (`apps/api/app/application/ingestion.py`): extracción sin tokens → `InvalidValue` con motivo
  accionable → `failed` vía `mark_failed`; cubre todos los extractores. Test red-green en
  `test_ingestion.py`. Verificación: 164 passed / 4 skipped en 9 suites de ingesta
  (epub, ingestion, docx, pdf, container, quality, malware, ocr, content).
- T3 (S4) — DONE (2026-11-08): despliegue `make up-prod` + `make health` OK; re-prueba por API
  pública en tenant limpio `prueba-t3` (`/tmp/retest-t3.sh`): EPUB → `ready` en ~2 s; export
  tradicional con los 3 capítulos; tokens RSVP con `model_mode: disabled`, 59 tokens, 4 nodos
  (portada + 3 capítulos → "Capítulo X de 4", matiz de portada-titulada anotado en CHECK 2.4 y
  5.11). 2.4 marcado en CHECK.md; fila en el registro de ejecución.
- T4 (S5) — DONE, commit `ec8a062`: enlace "Volver a la biblioteca" → `/`; test nuevo
  `page.test.tsx` fija el href (RED: `/documents`).
- T5 (S6) — DONE, commit `57cf29e`: `model_mode` aditivo en `PlaybackTokensResponse`
  (`SettingsDep`, patrón de `progress.py`), contrato dorado + cliente TS regenerados;
  `RsvpReader` oculta la nota con `disabled` y la mantiene con campo ausente u otra política
  (3 tests, RED→GREEN). La regeneración también destapó deriva preexistente de `aff96ae`
  (`MeResponse`) y `689f885` (`min_length`), toda aditiva; `contracts-check` sin breaking.
  Verificación: 10 tests API (`test_content_api.py`), 243 tests web, `client-check` OK.
- T6 — DONE (2026-10-29): notas de `CHECK.md` secciones 2 y 5 actualizadas con lo corregido y
  lo pendiente de re-probar en VPS; fila añadida al registro de ejecución. Suites ejecutadas:
  9 suites de ingesta (164 passed/4 skipped), suite web completa (243 passed), contracts-check,
  client-check.

## Log

- L1 (2026-10-29): «Lee el fichero CHECK.md y arregla las notas de la sección 2 y 5.»
- L2 (2026-10-29): aclaración por pregunta al usuario: «Corregir el código que describen»
  (fix EPUB DOCTYPE + estado failed + tests; hallazgos de sección 5: 404 al volver y etiqueta
  de modelo).
