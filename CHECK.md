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

- [ ] 0.1 `make health` — todos los servicios healthy y el punto de entrada responde de punta a punta.
- [ ] 0.2 `curl -fsS http://127.0.0.1:8080/api/healthz` — 200 con `status: ok`, `app_env` correcto.
- [ ] 0.3 `curl -fsS http://127.0.0.1:8080/api/metricsz` — 200 con contadores del allowlist (F9-02).
- [ ] 0.4 `make ps` — los 7 servicios (`api`, `web`, `worker`, `proxy`, `postgres`, `redis`, `garage`) arriba.
- [ ] 0.5 Usuarios sintéticos disponibles (`make seed` es idempotente): `lector8@example.invalid` / `Capitulo8-2026!` funciona.

**Notas:**

## 1. Cuentas y sesiones [piloto]

- [ ] 1.1 **Registro** en `/login`: crear un tenant nuevo (slug, email, contraseña) — entra a la biblioteca vacía con estado honesto (sin documentos).
- [ ] 1.2 **Contraseña débil rechazada**: intentar registro con contraseña corta/simple — error de validación de campo, sin crear cuenta.
- [ ] 1.3 **Email duplicado**: registrar el mismo email otra vez — error único y no enumerable (mismo mensaje que otra causa de fallo).
- [ ] 1.4 **Login correcto** con la cuenta del 1.1 — sesión iniciada, cookies `HttpOnly` + `Secure`.
- [ ] 1.5 **Login fallido**: contraseña incorrecta — 401 genérico (no revela si el email existe).
- [ ] 1.6 **Logout** — la sesión muere; volver con el botón atrás no reentra.
- [ ] 1.7 **Sesión expirada**: tras el timeout, cualquier petición redirige a login sin error 500.
- [ ] 1.8 **CSRF**: una petición de escritura sin el token CSRF se rechaza (visible en logs o con curl sin header).

**Notas:**

## 2. Subida de documentos por formato [piloto]

Para cada formato, sube un archivo pequeño y verifica: la subida completa, el procesamiento termina en `ready`, y el documento aparece legible.

- [ ] 2.1 **Markdown (.md)** — con encabezados, negritas, listas y enlaces.
- [ ] 2.2 **Texto plano (.txt)** — con acentos y caracteres no-ASCII (procedencia byte-exacta).
- [ ] 2.3 **DOCX** — con párrafos, encabezados y una tabla (F4-02: safety de archivos).
- [ ] 2.4 **EPUB** — con capítulos (la estructura debe mapear a capítulos, F4-03).
- [ ] 2.5 **PDF con texto** — extracción con posiciones (F4-04).
- [ ] 2.6 **PDF escaneado** — el OCR selectivo entra solo donde hace falta (F4-05; más lento: es lo esperado).
- [ ] 2.7 **HTML** — se extrae el contenido, no el markup.
- [ ] 2.8 **Rechazo honesto de un formato no soportado** (p. ej. `.exe` o binario aleatorio) — error claro, sin colgar la interfaz.
- [ ] 2.9 **Cuota**: un archivo mayor que el límite — rechazado con el mensaje de cuota (F1-03).
- [ ] 2.10 **Subida reanudable**: recargar la página a mitad de una subida grande y reintentar — la sesión de subida se recupera sin duplicar (F1-03).
- [ ] 2.11 **Escaneo de malware**: un archivo de prueba EICAR — rechazado por el escáner (ADR 0027), con estado de error visible.

**Notas:**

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
| | | | |

**Recuerda**: la casilla **9.7** (evaluación de accesibilidad grabada) es la condición que separa
el "go condicional" del go definitivo en `docs/pilot/go-no-go.md`.
