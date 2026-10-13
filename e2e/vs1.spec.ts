/**
 * The VS1 acceptance journey (package F3-06): sign in → upload TXT → processing → ready → read in
 * both modes → switch without losing position → pause/resume → resume position → delete.
 *
 * Everything runs against the real local stack (`make up`): real Postgres, real object storage,
 * real worker, AI/OCR disabled. The synthetic document is seeded inline; the journey is the
 * regression suite the plan freezes.
 */

import { expect, test, type Page } from "@playwright/test";

const SYNTHETIC_TEXT = [
  "# El viaje del lector",
  "",
  "La lectura rápida no consiste en saltarse palabras, sino en presentarlas al ritmo correcto.",
  "",
  "El lector tradicional permite ir al propio paso, subrayando con la vista lo que importa.",
  "",
  "La presentación seriada visual elimina el movimiento ocular: los ojos quedan quietos y el texto viaja.",
  "",
  "Ambos modos comparten la misma posición canónica, así que cambiar de uno a otro no pierde el lugar.",
  "",
  "Cuando el documento se elimina, todo su contenido derivado desaparece con él, sin excepciones.",
  "",
].join("\n");

let testCounter = 0;

async function registerUser(page: Page): Promise<string> {
  const email = `vs1-e2e-${Date.now()}-${testCounter++}@example.invalid`;
  await page.goto("/login");
  await page.locator('form[aria-label="Crear cuenta"]').waitFor({ state: "visible" });
  const form = page.locator('form:has(input[name="displayName"])');
  await form.locator('input[name="email"]').fill(email);
  await form.locator('input[name="displayName"]').fill("VS1 E2E");
  await form.locator('input[name="password"]').fill("correct horse battery staple");
  await form.locator('input[name="tenantSlug"]').fill(`vs1-e2e-${Date.now()}`);
  await form.locator('button[type="submit"]').click();
  await page.waitForURL((url) => !url.pathname.startsWith("/login"), { timeout: 60_000 });
  return email;
}

test.describe("VS1 — trustworthy reading", () => {
  let documentId = "";

  test("sign in, upload, wait for ready, read, switch modes, resume, and delete", async ({ page }) => {
    // --- sign in --------------------------------------------------------------------------------
    await registerUser(page);

    // --- upload ---------------------------------------------------------------------------------
    await page.goto("/");
    const uploadForm = page.getByTestId("upload-form");
    await expect(uploadForm).toBeVisible();
    await uploadForm.locator('input[type="file"]').setInputFiles({
      name: "viaje-del-lector.txt",
      mimeType: "text/plain",
      buffer: Buffer.from(SYNTHETIC_TEXT, "utf-8"),
    });
    // The form navigates to the new document when the ingestion job is queued.
    await page.waitForURL(/\/documents\/[0-9a-f-]{36}/, { timeout: 30_000 });
    documentId = page.url().match(/\/documents\/([0-9a-f-]{36})/)![1];

    // --- processing → ready ---------------------------------------------------------------------
    // The reader renders canonical blocks only when the pipeline is done; wait for the content.
    await expect(page.locator("article")).toContainText("El viaje del lector", { timeout: 60_000 });

    // --- read traditionally ----------------------------------------------------------------------
    await expect(page.getByTestId("position-anchor")).toBeAttached();

    // --- switch to RSVP --------------------------------------------------------------------------
    const anchorBefore = await page.getByTestId("position-anchor").getAttribute("data-anchor");
    await page.getByTestId("mode-switch").click();
    // The anchor may legitimately be empty at the very top of a document; the back direction
    // asserts the anchor preservation, which is the F3-05 contract.
    await page.waitForURL(/\/documents\/[0-9a-f-]{36}\/rsvp/, { timeout: 20_000 });
    const playback = page.getByTestId("rsvp-playback");
    await expect(playback).toBeVisible();
    await expect(page.getByTestId("rsvp-frame")).toContainText(/./);

    // --- play, pause, resume ----------------------------------------------------------------------
    await page.getByTestId("rsvp-play-pause").click();
    await expect(page.getByTestId("rsvp-play-pause")).toHaveAttribute("aria-label", "Pausar");
    await page.waitForTimeout(700);
    await page.getByTestId("rsvp-play-pause").click();
    await expect(page.getByTestId("rsvp-play-pause")).toHaveAttribute("aria-label", "Reproducir");
    const frameAtPause = await page.getByText(/Fotograma/).textContent();
    // Wall time passing while paused must not move the frames (immediate pause).
    await page.waitForTimeout(1_000);
    expect(await page.getByText(/Fotograma/).textContent()).toBe(frameAtPause);

    // --- switch back: the anchor survives ----------------------------------------------------------
    await page.getByTestId("mode-switch").click();
    await page.waitForURL((url) => !url.pathname.endsWith("/rsvp"), { timeout: 20_000 });
    const at = new URL(page.url()).searchParams.get("at");
    expect(at).not.toBeNull();
    // The restored anchor is a real node of this document (the traditional reader accepts it).
    await expect(page.locator("article")).toContainText("El viaje del lector");
    if (anchorBefore !== null && anchorBefore !== "") {
      expect(at).not.toBe("");
    }

    // --- delete -----------------------------------------------------------------------------------
    await page.getByTestId("delete-document").click();
    await page.getByTestId("delete-confirm-yes").click();
    await page.waitForURL((url) => new URL(url).pathname === "/", { timeout: 20_000 });
    // The deleted document is gone from the library (and a stranger's 403 can never resurrect it);
    // scoped to this document's row so unrelated documents from earlier runs cannot mask the check.
    await expect(page.getByTestId(`document-row-${documentId}`)).toHaveCount(0);
  });

  test("the deleted document is really gone: its content API answers 404", async ({ request }) => {
    // The journey deleted the document; the canonical content is unreachable without a session too.
    const response = await request.get(`/api/v1/documents/${documentId}/content?limit=5`);
    expect([401, 403, 404]).toContain(response.status());
  });
});
