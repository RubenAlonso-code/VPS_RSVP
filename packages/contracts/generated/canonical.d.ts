/**
 * TypeScript mirror of the canonical content model (package F2-01).
 *
 * **HAND-MIRRORED, deliberately.** Unlike `api.d.ts` (generated from `openapi.json` by
 * `make client`), this file is written and maintained by hand: the canonical model is defined by
 * `apps/api/app/domain/canonical.py` and pinned by the golden JSON Schema
 * (`apps/api/tests/fixtures/canonical/schema-v1.json`), which has no TypeScript generator in this
 * repository's toolchain. The drift test
 * (`apps/api/tests/test_canonical_model.py::test_ts_mirror_matches_schema_signature`) renders a
 * structural signature of that schema — node variant names plus required fields per variant — and
 * compares it against the checked-in expectation
 * (`apps/api/tests/fixtures/canonical/ts-mirror-signature.txt`). A schema change that adds a variant
 * or a required field fails that test until this file is updated in the same change. See ADR 0015
 * for the mirroring policy.
 *
 * Field names are the wire names (snake_case, exactly as the JSON Schema spells them). Node `type`
 * values mirror `NodeType` in the domain module; `unsupported.reason` mirrors `UnsupportedReason`.
 */

export const CANONICAL_SCHEMA_VERSION = 1;

export type NodeType =
  | "heading"
  | "paragraph"
  | "ordered_list"
  | "unordered_list"
  | "list_item"
  | "quote"
  | "code_block"
  | "table"
  | "table_row"
  | "table_cell"
  | "image"
  | "footnote"
  | "page_break"
  | "unsupported";

export type UnsupportedReason = "binary" | "empty" | "exceeds_limits" | "unknown_format";

/** Half-open `[start, end)` UTF-8 byte offsets into the immutable original. */
export interface SourceSpan {
  start: number;
  end: number;
}

/** Page/bounding-box evidence for one node extracted from a paged format (ADR 0024 D3). */
export interface SourceBbox {
  /** 1-based page number. */
  page: number;
  x0: number;
  y0: number;
  x1: number;
  y1: number;
  page_width: number;
  page_height: number;
}

/** One RSVP token; identity is `(node_stable_id, ordinal)`. */
export interface CanonicalToken {
  node_stable_id: string;
  ordinal: number;
  span: SourceSpan;
  normalized_text: string;
}

/** Fields every canonical node carries. */
interface CanonicalNodeCommon {
  /** SHA-256 over (schema version, parent path, node type, normalized text, child ordinal). */
  stable_id: string;
  /** Position among siblings, dense from 0. */
  ordinal: number;
  span: SourceSpan;
  original_text: string;
  normalized_text: string;
  /** BCP-47-shaped per-node override of the document-level language, or null. */
  language: string | null;
  /** Page/bounding-box evidence from paged formats (PDF), null for every other format. */
  source_bbox: SourceBbox | null;
}

export interface HeadingNode extends CanonicalNodeCommon {
  type: "heading";
  /** Heading depth, 1 (top) through 6. */
  level: number;
}

export interface ParagraphNode extends CanonicalNodeCommon {
  type: "paragraph";
}

export interface OrderedListNode extends CanonicalNodeCommon {
  type: "ordered_list";
  children: readonly CanonicalNode[];
}

export interface UnorderedListNode extends CanonicalNodeCommon {
  type: "unordered_list";
  children: readonly CanonicalNode[];
}

export interface ListItemNode extends CanonicalNodeCommon {
  type: "list_item";
  children: readonly CanonicalNode[];
}

export interface QuoteNode extends CanonicalNodeCommon {
  type: "quote";
}

export interface CodeBlockNode extends CanonicalNodeCommon {
  type: "code_block";
  /** The programming-language tag the original carried (fenced info string), or null. */
  code_language: string | null;
  /** Whether the block was fenced in the original. */
  fenced: boolean;
}

export interface TableNode extends CanonicalNodeCommon {
  type: "table";
  children: readonly CanonicalNode[];
}

export interface TableRowNode extends CanonicalNodeCommon {
  type: "table_row";
  children: readonly CanonicalNode[];
}

export interface TableCellNode extends CanonicalNodeCommon {
  type: "table_cell";
  children: readonly CanonicalNode[];
}

export interface ImageNode extends CanonicalNodeCommon {
  type: "image";
  alt: string;
}

export interface FootnoteNode extends CanonicalNodeCommon {
  type: "footnote";
  marker: string;
}

export interface PageBreakNode extends CanonicalNodeCommon {
  type: "page_break";
}

export interface UnsupportedNode extends CanonicalNodeCommon {
  type: "unsupported";
  reason: UnsupportedReason;
  /** Short operator-facing remark; the bounded free text, never a substitute for `reason`. */
  note: string;
}

export type CanonicalNode =
  | HeadingNode
  | ParagraphNode
  | OrderedListNode
  | UnorderedListNode
  | ListItemNode
  | QuoteNode
  | CodeBlockNode
  | TableNode
  | TableRowNode
  | TableCellNode
  | ImageNode
  | FootnoteNode
  | PageBreakNode
  | UnsupportedNode;

/** One parsed, normalized document version; `schema_version` is pinned client-side to 1. */
export interface CanonicalDocument {
  schema_version: number;
  /** Document-level BCP-47-shaped language tag. */
  language: string;
  /** Byte length of the immutable original every span points into. */
  original_length: number;
  nodes: readonly CanonicalNode[];
  tokens: readonly CanonicalToken[];
}
