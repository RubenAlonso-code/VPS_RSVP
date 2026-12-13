import { describe, expect, it } from "vitest";

import { UPLOAD_ACCEPT, declaredContentType } from "./upload-types";

describe("declaredContentType", () => {
  it("declares markdown for .md files, never plain text", () => {
    expect(declaredContentType({ name: "capitulo-8.md", type: "" })).toBe("text/markdown");
    expect(declaredContentType({ name: "notes.markdown", type: "" })).toBe("text/markdown");
    expect(declaredContentType({ name: "doc.md", type: "text/markdown" })).toBe("text/markdown");
  });

  it("declares the binary formats by extension", () => {
    expect(declaredContentType({ name: "b.docx", type: "" })).toBe(
      "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    );
    expect(declaredContentType({ name: "b.epub", type: "" })).toBe("application/epub+zip");
    expect(declaredContentType({ name: "b.pdf", type: "" })).toBe("application/pdf");
    expect(declaredContentType({ name: "b.html", type: "" })).toBe("text/html");
    expect(declaredContentType({ name: "b.htm", type: "" })).toBe("text/html");
  });

  it("keeps plain text for .txt and declares octet-stream for the unknown", () => {
    expect(declaredContentType({ name: "a.txt", type: "text/plain" })).toBe("text/plain");
    expect(declaredContentType({ name: "virus.exe", type: "" })).toBe("application/octet-stream");
    expect(declaredContentType({ name: "a", type: "" })).toBe("application/octet-stream");
  });

  it("accepts every ingestible format in the file picker", () => {
    expect(UPLOAD_ACCEPT).toContain(".md");
    expect(UPLOAD_ACCEPT).toContain("text/markdown");
    expect(UPLOAD_ACCEPT).toContain(".html");
    expect(UPLOAD_ACCEPT).toContain(".docx");
    expect(UPLOAD_ACCEPT).toContain(".epub");
    expect(UPLOAD_ACCEPT).toContain(".pdf");
    expect(UPLOAD_ACCEPT).toContain(".txt");
  });
});
