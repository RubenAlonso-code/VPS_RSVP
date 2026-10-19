/**
 * The canonical block renderer (package F3-01).
 *
 * A pure, presentational component over the closed canonical node vocabulary
 * (`@rsvp/contracts/generated/canonical`): every supported type renders as its semantic HTML
 * element, in document order, and `unsupported` stays visible as a labeled placeholder — the
 * plan's "unsupported nodes remain visible" is a contract, not a fallback.
 *
 * Safety by construction: no `dangerouslySetInnerHTML` exists in this module, so every text field
 * (`original_text`, `normalized_text`, `alt`, `marker`) renders as text no matter what bytes it
 * carries. There is no sanitizer to configure, bypass, or forget.
 */

"use client";

import Link from "next/link";
import { createContext, useContext, type ReactNode } from "react";

import { otherModeHref } from "@/features/reading/mode-sync";
import type { CanonicalNode } from "@/lib/api";

interface BlockProps {
  node: CanonicalNode;
  children: ReactNode;
  className?: string;
}

/**
 * One focusable block: the anchor unit for keyboard navigation and position restoration (the
 * `data-stable-id` is the F3-05 canonical-position input).
 */
function Block({ node, children, className }: BlockProps) {
  return (
    <div
      className={className}
      data-stable-id={node.stable_id}
      data-node-type={node.type}
      lang={node.language ?? undefined}
      tabIndex={-1}
    >
      {children}
    </div>
  );
}

/** Semantic elements that cannot wrap a div keep the block attributes themselves. */
interface SemanticProps {
  node: CanonicalNode;
  className?: string;
}

function blockProps(node: CanonicalNode, className?: string) {
  return {
    "data-stable-id": node.stable_id,
    "data-node-type": node.type,
    lang: node.language ?? undefined,
    tabIndex: -1 as const,
    className,
  };
}

function Placeholder({ node }: { node: CanonicalNode }) {
  const reason = "reason" in node && typeof node.reason === "string" ? node.reason : "unknown_format";
  return (
    <div className="rsvp-unsupported" role="note" data-reason={reason}>
      {" "}
      {/* The node exists; its content could not be extracted safely. Always visible. */}
      <p>
        [Este bloque no se puede mostrar ({reason}). Texto original preservado: {node.original_text}]
      </p>
    </div>
  );
}

/** List items render their own nested blocks (paragraphs, nested lists). */
function Children({ nodes }: { nodes: readonly CanonicalNode[] }) {
  return (
    <>
      {nodes.map((child) => (
        <CanonicalBlock key={child.stable_id} node={child} />
      ))}
    </>
  );
}

/**
 * Word-click scope (F8-01, ADR 0041 D9): inside the reader, paragraph words link to RSVP at
 * their exact token; outside it (previews, exports) paragraphs stay plain text. Keyboard users
 * keep the ModeSwitch path — word links carry `tabIndex={-1}` and never join the tab order.
 */
interface WordLinkScope {
  documentId: string;
  version: number | null;
}

const WordLinkContext = createContext<WordLinkScope | null>(null);

export function ReaderLinkScope({
  documentId,
  version,
  children,
}: WordLinkScope & { children: ReactNode }) {
  return <WordLinkContext.Provider value={{ documentId, version }}>{children}</WordLinkContext.Provider>;
}

/**
 * Render one canonical node. Unknown `type` values (a client older than the vocabulary) render as
 * the visible unsupported placeholder rather than disappearing.
 */
export function CanonicalBlock({
  node,
  documentId,
  version,
}: {
  node: CanonicalNode;
  /** Direct scope: used when the block renders without a ReaderLinkScope (tests, previews). */
  documentId?: string;
  version?: number | null;
}) {
  const contextScope = useContext(WordLinkContext);
  const wordLinkScope =
    contextScope ?? (documentId !== undefined ? { documentId, version: version ?? null } : null);
  switch (node.type) {
    case "heading": {
      const level = Math.min(Math.max(node.level, 1), 6);
      if (level === 1) {
        return (
          <Block node={node}>
            <h1>{node.normalized_text}</h1>
          </Block>
        );
      }
      if (level === 2) {
        return (
          <Block node={node}>
            <h2>{node.normalized_text}</h2>
          </Block>
        );
      }
      if (level === 3) {
        return (
          <Block node={node}>
            <h3>{node.normalized_text}</h3>
          </Block>
        );
      }
      if (level === 4) {
        return (
          <Block node={node}>
            <h4>{node.normalized_text}</h4>
          </Block>
        );
      }
      if (level === 5) {
        return (
          <Block node={node}>
            <h5>{node.normalized_text}</h5>
          </Block>
        );
      }
      return (
        <Block node={node}>
          <h6>{node.normalized_text}</h6>
        </Block>
      );
    }
    case "paragraph": {
      const words = node.normalized_text.split(/\s+/).filter(Boolean);
      return (
        <Block node={node}>
          {wordLinkScope === null ? (
            <p>{node.normalized_text}</p>
          ) : (
            <p>
              {words.map((word, ordinal) => (
                <span key={ordinal}>
                  {ordinal > 0 ? " " : null}
                  <Link
                    href={otherModeHref(
                      wordLinkScope.documentId,
                      "traditional",
                      node.stable_id,
                      wordLinkScope.version,
                      ordinal,
                    )}
                    tabIndex={-1}
                  >
                    {word}
                  </Link>
                </span>
              ))}
            </p>
          )}
        </Block>
      );
    }
    case "ordered_list":
      return (
        <Block node={node}>
          <ol>
            <Children nodes={node.children} />
          </ol>
        </Block>
      );
    case "unordered_list":
      return (
        <Block node={node}>
          <ul>
            <Children nodes={node.children} />
          </ul>
        </Block>
      );
    case "list_item":
      return (
        <li {...blockProps(node, "rsvp-list-item")}>
          <Children nodes={node.children} />
        </li>
      );
    case "quote":
      return (
        <Block node={node}>
          <blockquote>{node.normalized_text}</blockquote>
        </Block>
      );
    case "code_block":
      return (
        <Block node={node}>
          <pre>
            <code>{node.original_text}</code>
          </pre>
        </Block>
      );
    case "table":
      return (
        <Block node={node}>
          <table>
            <tbody>
              <Children nodes={node.children} />
            </tbody>
          </table>
        </Block>
      );
    case "table_row":
      return (
        <tr {...blockProps(node, "rsvp-table-row")}>
          <Children nodes={node.children} />
        </tr>
      );
    case "table_cell":
      return (
        <td {...blockProps(node, "rsvp-table-cell")}>
          <Children nodes={node.children} />
        </td>
      );
    case "image":
      // The canonical model carries no source URL (F2-01), so an image renders as its accessible
      // description; there is no URL to load and nothing to leak.
      return (
        <Block node={node}>
          <figure className="rsvp-image-placeholder">
            <p role="img" aria-label={node.alt || "Imagen sin descripción"}>
              🖼 {node.alt || "Imagen sin descripción"}
            </p>
          </figure>
        </Block>
      );
    case "footnote":
      return (
        <Block node={node}>
          <aside className="rsvp-footnote">
            <span className="rsvp-footnote-marker">{node.marker}</span> {node.normalized_text}
          </aside>
        </Block>
      );
    case "page_break":
      return (
        <Block node={node}>
          <hr aria-label="Salto de página" />
        </Block>
      );
    case "unsupported":
      return <Placeholder node={node} />;
    default:
      return <Placeholder node={node as CanonicalNode} />;
  }
}
