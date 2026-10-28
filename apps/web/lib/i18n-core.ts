/**
 * The i18n core (F6-04, ADR 0037 D2/D4, S1/S4).
 *
 * A typed ICU-lite catalog: `{name}` placeholders, plurals selected through the platform's
 * `Intl.PluralRules`, and an explicit fallback chain — the requested locale, then es. The
 * pseudo-locale `ar-XB` (the Chrome convention) resolves against the English catalog and
 * transforms every message into wrapped, accented text, so pseudo-localization and RTL visual
 * checks share one switch.
 */

export const PSEUDO_LOCALE = "ar-XB";

export const CATALOG_LOCALES = ["es", "en", PSEUDO_LOCALE] as const;

export type UiLocale = (typeof CATALOG_LOCALES)[number];

/** Plural-message categories, selected per locale by Intl.PluralRules. */
type PluralMessage = { one?: string; other?: string } & Record<string, string | undefined>;

const es = {
  "library.uploadButton": "Subir documento",
  "library.documentCount": { one: "{count} documento", other: "{count} documentos" },
  "reader.chapter": "Capítulo {current} de {total}",
  "reader.remaining": "Quedan {time}",
  "reader.underMinute": "menos de 1 min",
  "reader.realRate": "ritmo real ≈ {rate} ppm",
  "reader.effectiveRate": "{rate} ppm efectivas",
  "reader.orpStill": "Pivote en reposo",
  "nav.library": "Biblioteca",
  "nav.account": "Cuenta",
  "nav.login": "Entrar",
  "nav.signedInAs": "Sesión iniciada",
  "upload.title": "Subir un documento",
  "upload.sectionAria": "Subir documento",
  "login.heading": "Entrar",
  "login.formAria": "Iniciar sesión",
  "login.signUpAria": "Crear cuenta",
  "login.signUp": "Crear cuenta",
  "login.email": "Correo",
  "login.password": "Contraseña",
  "login.name": "Nombre",
  "login.tenantSlug": "Identificador de organización",
  "login.signUpSubmit": "Crear cuenta y entrar",
  "login.submitError": "No se pudo iniciar sesión.",
  "login.passwordMinLength": "La contraseña debe tener al menos 10 caracteres.",
  "login.registerConflict": "Ya existe una cuenta u organización con estos datos. Inicia sesión con tu cuenta en lugar de crear otra.",
  "library.loading": "Cargando biblioteca…",
  "library.loadError": "No se pudo cargar la biblioteca.",
  "library.empty": "Tu biblioteca está vacía.",
  "library.emptyHint": "Sube un documento para empezar a leerlo.",
  "library.documentsAria": "Documentos",
  "library.retry": "Reintentar",
  "library.unknownError": "Error desconocido.",
  "library.statusNone": "Sin procesar",
  "library.statusPending": "En cola",
  "library.statusProcessing": "Procesando",
  "library.statusReady": "Listo",
  "library.statusFailed": "Error",
  "library.offlineAvailable": "Disponible offline",
  "library.offlineNotDownloaded": "No descargada",
  "library.removeDownload": "Quitar descarga",
  "library.downloading": "Descargando…",
  "library.downloadForOffline": "Descargar para offline",
  "library.downloadError": "No se pudo descargar el documento para lectura sin conexión.",
  "library.removeError": "No se pudo quitar la descarga.",
  "upload.fileAria": "Archivo TXT",
  "upload.uploadError": "No se pudo subir el documento.",
  "upload.creating": "Creando documento…",
  "upload.starting": "Iniciando subida…",
  "upload.uploadingParts": "Subiendo partes…",
  "upload.completing": "Completando subida…",
  "upload.queuing": "Encolando procesamiento…",
  "logout.button": "Salir",
  "logout.busy": "Saliendo…",
  "logout.errorPrefix": "No se pudo completar la salida: {message}",
  "sync.syncing": "Sincronizando cambios pendientes…",
  "sync.pendingOne": "1 cambio pendiente de sincronizar",
  "sync.pendingMany": "{count} cambios pendientes de sincronizar",
  "sync.failedPrefix": "No se pudo sincronizar un cambio: {reason}",
  "sync.discard": "Descartar",
  "mode.toRsvp": "Cambiar a lectura RSVP",
  "mode.toTraditional": "Cambiar a lectura tradicional",
  "reader.loading": "Preparando reproducción…",
  "reader.error": "No se pudo reproducir el documento.",
  "reader.start": "Volver al inicio",
  "reader.prevSentence": "Frase anterior",
  "reader.nextSentence": "Frase siguiente",
  "reader.play": "Reproducir",
  "reader.themeToggle": "Cambiar tema",
  "reader.pause": "Pausar",
  "reader.wpmAria": "Palabras por minuto",
  "reader.wpmLabel": "Velocidad (ppm)",
  "reader.positionAria": "Posición en el documento",
  "trad.loading": "Cargando documento…",
  "trad.error": "No se pudo cargar el documento.",
  "trad.end": "Fin del documento",
  "keys.title": "Controles de teclado",
  "keys.change": "Cambiar",
  "keys.capturing": "Pulsa una tecla…",
  "keys.conflict": "Esa tecla ya está asignada a «{action}». Libérala primero.",
  "keys.togglePlay": "Pausar / Reproducir",
  "keys.seekForward": "Avanzar",
  "keys.seekBack": "Retroceder",
  "keys.speedUp": "Más deprisa",
  "keys.speedDown": "Más despacio",
  "keys.openTraditional": "Lectura tradicional",
  "prefs.title": "Preferencias de lectura",
  "prefs.contrast": "Alto contraste",
  "prefs.fontScale": "Tamaño de texto",
  "support.validated": "Modelo lingüístico validado",
  "support.experimental": "Modelo lingüístico experimental",
  "support.unsupported": "Modelo lingüístico sin validación para este idioma",
} as const;

type MessageKey = keyof typeof es;

export type { MessageKey };
type Message = string | PluralMessage;

const en: Partial<Record<MessageKey, Message>> = {
  "library.uploadButton": "Upload document",
  "library.documentCount": { one: "{count} document", other: "{count} documents" },
  "reader.chapter": "Chapter {current} of {total}",
  "reader.remaining": "{time} left",
  "reader.underMinute": "under 1 min",
  "reader.realRate": "measured ≈ {rate} wpm",
  "reader.effectiveRate": "{rate} wpm effective",
  "nav.library": "Library",
  "nav.account": "Account",
  "nav.login": "Sign in",
  "nav.signedInAs": "Signed in",
  "upload.title": "Upload a document",
  "upload.sectionAria": "Upload document",
  "login.heading": "Sign in",
  "login.formAria": "Sign in",
  "login.signUpAria": "Create account",
  "login.signUp": "Create account",
  "login.email": "Email",
  "login.password": "Password",
  "login.name": "Name",
  "login.tenantSlug": "Organization slug",
  "login.signUpSubmit": "Create account and sign in",
  "login.submitError": "Could not sign in.",
  "login.passwordMinLength": "The password must be at least 10 characters long.",
  "login.registerConflict": "An account or organization with these details already exists. Sign in to your account instead of creating a new one.",
  "library.loading": "Loading library…",
  "library.loadError": "The library could not be loaded.",
  "library.empty": "Your library is empty.",
  "library.emptyHint": "Upload a document to start reading it.",
  "library.documentsAria": "Documents",
  "library.retry": "Retry",
  "library.unknownError": "Unknown error.",
  "library.statusNone": "Not processed",
  "library.statusPending": "Queued",
  "library.statusProcessing": "Processing",
  "library.statusReady": "Ready",
  "library.statusFailed": "Failed",
  "library.offlineAvailable": "Available offline",
  "library.offlineNotDownloaded": "Not downloaded",
  "library.removeDownload": "Remove download",
  "library.downloading": "Downloading…",
  "library.downloadForOffline": "Download for offline",
  "library.downloadError": "The document could not be downloaded for offline reading.",
  "library.removeError": "The download could not be removed.",
  "upload.fileAria": "TXT file",
  "upload.uploadError": "The document could not be uploaded.",
  "upload.creating": "Creating document…",
  "upload.starting": "Starting upload…",
  "upload.uploadingParts": "Uploading parts…",
  "upload.completing": "Completing upload…",
  "upload.queuing": "Queuing processing…",
  "logout.button": "Sign out",
  "logout.busy": "Signing out…",
  "logout.errorPrefix": "Sign out failed: {message}",
  "sync.syncing": "Syncing pending changes…",
  "sync.pendingOne": "1 change pending sync",
  "sync.pendingMany": "{count} changes pending sync",
  "sync.failedPrefix": "A change failed to sync: {reason}",
  "sync.discard": "Discard",
  "mode.toRsvp": "Switch to RSVP reading",
  "mode.toTraditional": "Switch to traditional reading",
  "reader.loading": "Preparing playback…",
  "reader.error": "The document could not be played.",
  "reader.start": "Back to start",
  "reader.prevSentence": "Previous sentence",
  "reader.nextSentence": "Next sentence",
  "reader.play": "Play",
  "reader.themeToggle": "Toggle theme",
  "reader.pause": "Pause",
  "reader.wpmAria": "Words per minute",
  "reader.wpmLabel": "Speed (wpm)",
  "reader.positionAria": "Position in the document",
  "trad.loading": "Loading document…",
  "trad.error": "The document could not be loaded.",
  "trad.end": "End of document",
  "keys.title": "Keyboard controls",
  "keys.change": "Change",
  "keys.capturing": "Press a key…",
  "keys.conflict": "That key is already assigned to “{action}”. Free it first.",
  "keys.togglePlay": "Pause / Play",
  "keys.seekForward": "Forward",
  "keys.seekBack": "Back",
  "keys.speedUp": "Faster",
  "keys.speedDown": "Slower",
  "keys.openTraditional": "Traditional reading",
  "prefs.title": "Reading preferences",
  "prefs.contrast": "High contrast",
  "prefs.fontScale": "Text size",
  "support.validated": "Linguistic model validated",
  "support.experimental": "Linguistic model experimental",
  "support.unsupported": "Linguistic model not validated for this language",
};

const CATALOGS: Partial<Record<UiLocale, Partial<Record<MessageKey, Message>>>> = { es, en };

const PSEUDO_PREFIX = "[[†";
const PSEUDO_SUFFIX = "‡]]]";

function accent(text: string): string {
  return text
    .replaceAll("a", "á")
    .replaceAll("e", "é")
    .replaceAll("i", "í")
    .replaceAll("o", "ó")
    .replaceAll("u", "ú");
}

function resolveTemplate(locale: UiLocale, key: MessageKey): Message {
  const catalog = locale === PSEUDO_LOCALE ? CATALOGS.en : CATALOGS[locale];
  return catalog?.[key] ?? es[key];
}

function interpolate(template: string, params: Record<string, unknown>): string {
  return template.replaceAll(/\{(\w+)\}/g, (_match, name: string) => String(params[name]));
}

function pluralCategory(locale: UiLocale, count: number): string {
  // The pseudo-locale transforms text, not grammar: select plurals as English.
  return new Intl.PluralRules(locale === PSEUDO_LOCALE ? "en" : locale).select(count);
}

/**
 * Resolve a message for a locale. Missing keys in the requested locale fall back to es; a
 * missing count in a plural message falls back to the "other" form.
 */
export function t(
  locale: UiLocale,
  key: MessageKey,
  params: Record<string, unknown> = {},
): string {
  const raw = resolveTemplate(locale, key);
  const template =
    typeof raw === "string"
      ? raw
      : (raw[pluralCategory(locale, Number(params.count))] ?? raw.other ?? "");
  const message = interpolate(template, params);
  return locale === PSEUDO_LOCALE ? `${PSEUDO_PREFIX}${accent(message)}${PSEUDO_SUFFIX}` : message;
}
