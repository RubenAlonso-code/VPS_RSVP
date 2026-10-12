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

import type { ReactNode } from "react";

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
 * Render one canonical node. Unknown `type` values (a client older than the vocabulary) render as
 * the visible unsupported placeholder rather than disappearing.
 */
export function CanonicalBlock({ node }: { node: CanonicalNode }) {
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
    case "paragraph":
      return (
        <Block node={node}>
          <p>{node.normalized_text}</p>
        </Block>
      );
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
