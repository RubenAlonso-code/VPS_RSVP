/**
 * The canonical block renderer's contracts (package F3-01).
 *
 * Pinned here: every supported type renders as its semantic element in order, unsupported nodes
 * stay visible as labeled placeholders, hostile markup stays text (no sanitizer, no execution
 * surface), and image nodes never gain a URL.
 */

import { render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import type { CanonicalNode } from "@/lib/api";
import { CanonicalBlock } from "@/features/reader/CanonicalBlocks";

const SPAN = { start: 0, end: 10 };

function base(overrides: Partial<CanonicalNode> & { type: CanonicalNode["type"]; stable_id: string }): CanonicalNode {
  return {
    ordinal: 0,
    span: SPAN,
    original_text: "original",
    normalized_text: "normalizado",
    language: null,
    ...overrides,
  } as CanonicalNode;
}

describe("CanonicalBlock", () => {
  describe("word click (F8-01 S10)", () => {
    it("renders each word of a paragraph as a link to RSVP at that token", () => {
      render(
        <CanonicalBlock
          node={base({ type: "paragraph", stable_id: "p1", normalized_text: "hola mundo estilo" })}
          documentId="doc-1"
          version={1}
        />,
      );
      const link = screen.getByText("mundo").closest("a");
      expect(link).not.toBeNull();
      expect(link).toHaveAttribute("href", "/documents/doc-1/rsvp?at=p1&v=1&o=1");
      // Keyboard users keep the ModeSwitch path: word links stay out of the tab order (D9).
      expect(link).toHaveAttribute("tabindex", "-1");
    });

    it("stays plain text without a documentId: the block renders beyond the reader", () => {
      render(
        <CanonicalBlock node={base({ type: "paragraph", stable_id: "p1", normalized_text: "hola mundo" })} />,
      );
      expect(screen.getByText("hola mundo").closest("a")).toBeNull();
    });
  });

  it("renders headings at their level with text content", () => {
    render(<CanonicalBlock node={base({ type: "heading", stable_id: "h1", level: 2, normalized_text: "Capítulo" })} />);
    expect(screen.getByRole("heading", { level: 2 })).toHaveTextContent("Capítulo");
    expect(document.querySelector('[data-stable-id="h1"]')).not.toBeNull();
  });

  it("renders the supported vocabulary as semantic elements, in the order given", () => {
    const nodes: CanonicalNode[] = [
      base({ type: "paragraph", stable_id: "p1", normalized_text: "Uno" }),
      base({ type: "quote", stable_id: "q1", normalized_text: "Cita" }),
      base({
        type: "ordered_list",
        stable_id: "ol1",
        children: [
          base({ type: "list_item", stable_id: "li1", children: [base({ type: "paragraph", stable_id: "lip1", normalized_text: "Punto" })] }),
        ],
      } as unknown as CanonicalNode),
      base({
        type: "unordered_list",
        stable_id: "ul1",
        children: [base({ type: "list_item", stable_id: "li2", children: [] })],
      } as unknown as CanonicalNode),
      base({ type: "code_block", stable_id: "code1", original_text: "const x = 1;", fenced: true, code_language: null } as unknown as CanonicalNode),
      base({
        type: "table",
        stable_id: "t1",
        children: [
          base({ type: "table_row", stable_id: "tr1", children: [base({ type: "table_cell", stable_id: "tc1", children: [base({ type: "paragraph", stable_id: "tcp1", normalized_text: "Celda" })] })] } as unknown as CanonicalNode),
        ],
      } as unknown as CanonicalNode),
      base({ type: "footnote", stable_id: "fn1", marker: "1", normalized_text: "Nota" } as unknown as CanonicalNode),
      base({ type: "page_break", stable_id: "pb1" } as unknown as CanonicalNode),
    ];
    render(
      <div>
        {nodes.map((node) => (
          <CanonicalBlock key={node.stable_id} node={node} />
        ))}
      </div>,
    );
    const article = document.body;
    expect(within(article).getByText("Uno").tagName).toBe("P");
    expect(within(article).getByText("Cita").closest("blockquote")).not.toBeNull();
    expect(within(article).getAllByRole("listitem")).toHaveLength(2);
    expect(within(article).getByRole("code")).toHaveTextContent("const x = 1;");
    expect(within(article).getByRole("table")).not.toBeNull();
    expect(within(article).getByRole("cell")).toHaveTextContent("Celda");
    expect(within(article).getByText("Nota").closest("aside")).not.toBeNull();
    expect(within(article).getByRole("separator")).not.toBeNull();
    // Children keep their own anchors.
    expect(document.querySelector('[data-stable-id="li1"]')?.tagName).toBe("LI");
    expect(document.querySelector('[data-stable-id="tr1"]')?.tagName).toBe("TR");
  });

  it("keeps unsupported nodes visible with their reason and original text", () => {
    render(<CanonicalBlock node={base({ type: "unsupported", stable_id: "u1", reason: "binary" } as unknown as CanonicalNode)} />);
    const note = screen.getByRole("note");
    expect(note).toHaveAttribute("data-reason", "binary");
    expect(note).toHaveTextContent("original");
  });

  it("renders an unknown node type as a visible placeholder, never as nothing", () => {
    render(<CanonicalBlock node={base({ type: "mystery", stable_id: "m1" } as unknown as CanonicalNode)} />);
    expect(screen.getByRole("note")).toHaveTextContent("no se puede mostrar");
  });

  it("renders hostile text as text: no element injection, no script execution", () => {
    const hostile = '<img src=x onerror="window.__pwned=1"><script>window.__pwned=2</script>';
    render(<CanonicalBlock node={base({ type: "paragraph", stable_id: "hp1", normalized_text: hostile })} />);
    expect(screen.getByText(hostile).tagName).toBe("P"); // the whole string is one text node's content
    expect(document.querySelector("img")).toBeNull();
    expect(document.querySelector("script")).toBeNull();
    expect((window as unknown as { __pwned?: number }).__pwned).toBeUndefined();
  });

  it("renders images as accessible descriptions with no URL to load", () => {
    render(<CanonicalBlock node={base({ type: "image", stable_id: "img1", alt: "Gráfico de ventas" } as unknown as CanonicalNode)} />);
    const figure = screen.getByRole("img", { name: "Gráfico de ventas" });
    expect(figure.closest("figure")).not.toBeNull();
    expect(document.querySelector("img[src]")).toBeNull();
    expect(document.body.innerHTML).not.toContain("<img");
  });

  it("exposes the node's language override and stable identity for navigation", () => {
    render(<CanonicalBlock node={base({ type: "paragraph", stable_id: "lang1", language: "en", normalized_text: "Hello" })} />);
    const block = document.querySelector('[data-stable-id="lang1"]');
    expect(block).not.toBeNull();
    expect(block).toHaveAttribute("lang", "en");
    expect(block).toHaveAttribute("data-node-type", "paragraph");
  });
});
