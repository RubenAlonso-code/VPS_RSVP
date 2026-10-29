/**
 * Typed client for the library and reader endpoints (package F3-01).
 *
 * Types come from the generated contract (`@rsvp/contracts`); canonical node payloads are validated
 * further through the hand-mirrored `canonical.d.ts` types so the renderer works against the closed
 * node vocabulary, never against `any`. Every failure becomes an `ApiError` with the documented
 * envelope, and every request carries credentials so the session cookie flows.
 */

import { csrfWriteHeaders } from "./config";
import type { components } from "@rsvp/contracts";
import type { CanonicalNode } from "@rsvp/contracts/generated/canonical";

/** The canonical schema this reader renders; mirrors `canonical.d.ts` (pinned by the drift test). */
export const CANONICAL_SCHEMA_VERSION = 1;

/** One library row, as the contract describes it. */
export type DocumentSummary = components["schemas"]["DocumentSummaryModel"];

/** The library list response. */
export type DocumentListResponse = components["schemas"]["DocumentListModel"];

/** The fixed-RSVP plan's token input (F3-03). */
export type PlaybackTokensResponse = components["schemas"]["PlaybackTokensResponse"];

/** One content page, with its traversal cursor. */
export type ContentPageResponse = components["schemas"]["ContentPageResponse"];

/** The ingestion state of one document. */
export type DocumentProcessingResponse = components["schemas"]["DocumentProcessingResponse"];

export type { CanonicalNode };

/** Raised when the API answers with the documented error envelope. */
export class ApiError extends Error {
  readonly status: number;
  readonly code: string;

  constructor(status: number, code: string, message: string) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
  }
}

async function requestJson<T>(baseUrl: string, path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${baseUrl.replace(/\/$/, "")}${path}`, {
    ...init,
    headers: { Accept: "application/json", ...(init?.headers ?? {}) },
    credentials: "include",
  });
  if (!response.ok) {
    let code = "unknown";
    let message = `Request failed with status ${response.status}.`;
    try {
      const payload = (await response.json()) as { error?: { code?: string; message?: string } };
      code = payload.error?.code ?? code;
      message = payload.error?.message ?? message;
    } catch {
      // A body that does not parse is a transport failure; the status still reports.
    }
    throw new ApiError(response.status, code, message);
  }
  return (await response.json()) as T;
}

/** The signed-in user's library, newest first. */
export function listDocuments(baseUrl: string): Promise<DocumentListResponse> {
  return requestJson<DocumentListResponse>(baseUrl, "/api/v1/documents");
}

/** The authenticated actor, as `/auth/me` reports it. A 401 here means "no session". */
export interface MeInfo {
  userId: string;
  tenantId: string;
  role: string;
  email: string;
  displayName: string;
  tenantSlug: string;
}

export async function me(baseUrl: string): Promise<MeInfo> {
  const body = await requestJson<{
    user_id: string;
    tenant_id: string;
    role: string;
    email: string;
    display_name: string;
    tenant_slug: string;
  }>(baseUrl, "/api/v1/auth/me");
  return {
    userId: body.user_id,
    tenantId: body.tenant_id,
    role: body.role,
    email: body.email,
    displayName: body.display_name,
    tenantSlug: body.tenant_slug,
  };
}

/** One document's ingestion state. */
export function documentProcessing(baseUrl: string, documentId: string): Promise<DocumentProcessingResponse> {
  return requestJson<DocumentProcessingResponse>(
    baseUrl,
    `/api/v1/documents/${encodeURIComponent(documentId)}/processing`,
  );
}

/** One content page; omit the cursor for the first page. */
export function contentPage(
  baseUrl: string,
  documentId: string,
  cursor?: string,
): Promise<ContentPageResponse> {
  const query = cursor === undefined ? "" : `?cursor=${encodeURIComponent(cursor)}`;
  return requestJson<ContentPageResponse>(
    baseUrl,
    `/api/v1/documents/${encodeURIComponent(documentId)}/content${query}`,
  );
}

/** Every token of one version in presentation order, for the fixed-RSVP plan (F3-03). */
export function playbackTokens(baseUrl: string, documentId: string): Promise<PlaybackTokensResponse> {
  return requestJson<PlaybackTokensResponse>(
    baseUrl,
    `/api/v1/documents/${encodeURIComponent(documentId)}/tokens`,
  );
}

/** Narrow the open payload shape down to the mirrored canonical node type. */
export function asCanonicalNodes(payloads: unknown): CanonicalNode[] {
  return payloads as CanonicalNode[];
}

// --- auth (the minimal path F3-06's E2E needs; the contract is the existing auth API) ------------

export interface AuthResult {
  ok: boolean;
}

async function postJson(baseUrl: string, path: string, body: unknown): Promise<Response> {
  return fetch(`${baseUrl.replace(/\/$/, "")}${path}`, {
    method: "POST",
    headers: { "Content-Type": "application/json", Accept: "application/json" },
    credentials: "include",
    body: JSON.stringify(body),
  });
}

/** Register a tenant-and-owner pair; the session cookie is set on success. */
export async function register(
  baseUrl: string,
  input: { email: string; displayName: string; password: string; tenantSlug: string },
): Promise<AuthResult> {
  const response = await postJson(baseUrl, "/api/v1/auth/register", {
    email: input.email,
    display_name: input.displayName,
    password: input.password,
    tenant_slug: input.tenantSlug,
  });
  if (!response.ok) {
    if (response.status === 409) {
      // CHECK 1.3: never fall through to a silent login; surface the conflict instead.
      throw new ApiError(response.status, "register_conflict", await safeMessage(response));
    }
    throw new ApiError(response.status, "register_failed", await safeMessage(response));
  }
  return { ok: response.ok };
}

/** Sign in; the session cookie is set on success. */
export async function login(
  baseUrl: string,
  input: { email: string; password: string },
): Promise<AuthResult> {
  const response = await postJson(baseUrl, "/api/v1/auth/login", {
    email: input.email,
    password: input.password,
  });
  if (!response.ok) {
    throw new ApiError(response.status, "login_failed", await safeMessage(response));
  }
  return { ok: true };
}

/** Sign out; idempotent like the API's logout. */
export async function logout(baseUrl: string): Promise<void> {
  // CHECK 1.6: cookie-session writes must echo the CSRF token, and a refused logout must surface.
  const response = await fetch(`${baseUrl.replace(/\/$/, "")}/api/v1/auth/logout`, {
    method: "POST",
    headers: csrfWriteHeaders({ Accept: "application/json" }),
    credentials: "include",
  });
  // 204: session revoked. 401: no valid session left (e.g. expired) - the goal already holds.
  if (response.status === 204 || response.status === 401) {
    return;
  }
  throw new ApiError(response.status, "logout_failed", await safeMessage(response));
}

async function safeMessage(response: Response): Promise<string> {
  try {
    const payload = (await response.json()) as { error?: { message?: string } };
    return payload.error?.message ?? `Request failed with status ${response.status}.`;
  } catch {
    return `Request failed with status ${response.status}.`;
  }
}
