/**
 * The declared media type of an upload, derived from the selected file (CHECK 2.1 finding).
 *
 * The backend routes extraction by the declared content type (F4-01, ADR 0021), and the create-upload
 * endpoint validates against the same closed set. The web used to declare `text/plain` for every
 * file and offer only `.txt` in the picker, so a Markdown file either could not be selected or was
 * extracted as flat text. The mapping below mirrors `app/domain/ingestion.py` exactly; the server
 * remains the authority — this only has to be honest about what the user selected.
 */

export const TXT = "text/plain";
export const MARKDOWN = "text/markdown";
export const HTML = "text/html";
export const DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document";
export const EPUB = "application/epub+zip";
export const PDF = "application/pdf";
/** Anything the picker cannot name: the API refuses it honestly (415, CHECK 2.8). */
export const OCTET_STREAM = "application/octet-stream";

/** The picker offers exactly what ingestion accepts (CHECK section 2 formats). */
export const UPLOAD_ACCEPT = [
  ".txt",
  "text/plain",
  ".md",
  ".markdown",
  "text/markdown",
  ".html",
  ".htm",
  "text/html",
  ".docx",
  DOCX,
  ".epub",
  EPUB,
  ".pdf",
  PDF,
].join(",");

const BY_EXTENSION: Record<string, string> = {
  txt: TXT,
  md: MARKDOWN,
  markdown: MARKDOWN,
  html: HTML,
  htm: HTML,
  docx: DOCX,
  epub: EPUB,
  pdf: PDF,
};

const BY_MIME: Record<string, string> = {
  "text/plain": TXT,
  "text/markdown": MARKDOWN,
  "text/html": HTML,
  "application/vnd.openxmlformats-officedocument.wordprocessingml.document": DOCX,
  "application/epub+zip": EPUB,
  "application/pdf": PDF,
};

/**
 * The declared media type of the selected file: extension first (the browser's `type` is
 * unreliable — Safari leaves it empty for .md/.epub), then the browser's type, and for anything
 * else octet-stream, which the API refuses with a clear 415 instead of misreading a binary as
 * text. The server remains the authority; this only has to be honest about what the user selected.
 */
export function declaredContentType(file: { name: string; type: string }): string {
  const extension = file.name.slice(file.name.lastIndexOf(".") + 1).toLowerCase();
  return BY_EXTENSION[extension] ?? BY_MIME[file.type] ?? OCTET_STREAM;
}
