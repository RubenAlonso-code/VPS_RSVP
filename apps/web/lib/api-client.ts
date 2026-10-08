/**
 * Minimal typed client over the generated contract.
 *
 * The types come from `packages/contracts/generated/api.d.ts`, which is generated from the API and
 * must never be hand-edited. This file is the hand-written part: it binds those types to `fetch`,
 * propagates the request identifier, and turns every failure into the documented error envelope.
 *
 * Deliberately small. It exists so the compile test has something real to check: if the contract
 * renames a field or changes a failure shape, `npm run typecheck` fails here.
 */

import type { components } from "@rsvp/contracts";

/** Liveness payload, as the contract describes it. */
export type HealthStatus = components["schemas"]["HealthStatus"];

/** One field-level problem inside an error envelope. */
export type ErrorDetail = components["schemas"]["ErrorDetail"];

/** Every failure response has this shape. */
export type ErrorEnvelope = components["schemas"]["ErrorEnvelope"];

/** Raised when the API answers with the documented error envelope. */
export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly requestId: string;
  readonly details: ErrorDetail[];

  constructor(status: number, envelope: ErrorEnvelope) {
    super(envelope.error.message);
    this.name = "ApiError";
    this.status = status;
    this.code = envelope.error.code;
    this.requestId = envelope.request_id;
    this.details = envelope.error.details ?? [];
  }
}

/** Distinguish a documented failure from a transport failure. */
function isErrorEnvelope(value: unknown): value is ErrorEnvelope {
  if (typeof value !== "object" || value === null) {
    return false;
  }
  const candidate = value as Partial<ErrorEnvelope>;
  return (
    typeof candidate.request_id === "string" &&
    typeof candidate.error === "object" &&
    candidate.error !== null &&
    typeof candidate.error.code === "string" &&
    typeof candidate.error.message === "string"
  );
}

/**
 * Request a JSON resource and return it typed from the contract.
 *
 * `baseUrl` is the public API base (`API_BASE_URL`), so the browser and the server agree on the origin
 * and session cookies work without cross-origin configuration.
 */
export async function requestJson<T>(baseUrl: string, path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${baseUrl.replace(/\/$/, "")}${path}`, {
    ...init,
    headers: { Accept: "application/json", ...(init?.headers ?? {}) },
    credentials: "same-origin",
  });

  if (!response.ok) {
    let payload: unknown;
    try {
      payload = await response.json();
    } catch {
      // A failure that does not parse is a transport problem, not a documented one. Reporting the
      // status keeps it diagnosable without inventing an error code the contract does not define.
      throw new Error(`Request failed with status ${response.status} and no error envelope.`);
    }
    if (isErrorEnvelope(payload)) {
      throw new ApiError(response.status, payload);
    }
    throw new Error(`Request failed with status ${response.status} and an unrecognised body.`);
  }

  return (await response.json()) as T;
}

/** Read the liveness payload. */
export function fetchHealth(baseUrl: string): Promise<HealthStatus> {
  return requestJson<HealthStatus>(baseUrl, "/healthz");
}
