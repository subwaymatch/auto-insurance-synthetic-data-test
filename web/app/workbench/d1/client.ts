// The workbench's engine: Lakefront's D1 database, reached through the Worker's
// /api/query and /api/schema (workers/api.ts). Dataslope's workbench talks to
// SQLite compiled to WASM in the browser; this file stands in for that engine.

import type { QueryRequest, QueryResponse, SchemaResponse } from "../../../workers/api";
import type { QueryExecResult, SqlValue } from "../runtime/types";

export type { SchemaEntity, SchemaResponse } from "../../../workers/api";

/** The most rows the API returns in one request. */
export const MAX_PAGE_ROWS = 1000;

export class QueryError extends Error {
  constructor(
    message: string,
    readonly status: number,
  ) {
    super(message);
    this.name = "QueryError";
  }
}

async function readError(res: Response): Promise<QueryError> {
  let message = `The request failed (${res.status}).`;
  try {
    const body = (await res.json()) as { error?: string };
    if (body?.error) message = body.error;
  } catch {
    // Not JSON (a proxy error page, say): keep the status line.
  }
  if (res.status === 429 && !message.includes("again")) {
    message = "Too many queries in the last minute. Wait a moment and run it again.";
  }
  return new QueryError(message, res.status);
}

let schemaPromise: Promise<SchemaResponse> | null = null;

/** The tables, columns, keys and indexes. Fetched once per page load. */
export function fetchSchema(): Promise<SchemaResponse> {
  schemaPromise ??= fetch("/api/schema").then(async (res) => {
    if (!res.ok) throw await readError(res);
    return (await res.json()) as SchemaResponse;
  });
  schemaPromise.catch(() => {
    schemaPromise = null;
  });
  return schemaPromise;
}

export async function query(request: QueryRequest, signal?: AbortSignal): Promise<QueryResponse> {
  const res = await fetch("/api/query", {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify(request),
    signal,
  });
  if (!res.ok) throw await readError(res);
  return (await res.json()) as QueryResponse;
}

/** A response as the result grid's shape. */
export function toResultSet(res: QueryResponse): QueryExecResult {
  return { columns: res.columns, values: res.rows as SqlValue[][] };
}

/**
 * Every row a statement returns, a page at a time, up to `cap` rows (for
 * "Download all"). `truncated` says the cap was reached first.
 */
export async function fetchAllRows(
  sql: string,
  cap: number,
  signal?: AbortSignal,
): Promise<{ result: QueryExecResult; truncated: boolean }> {
  const first = await query({ sql, limit: MAX_PAGE_ROWS, offset: 0 }, signal);
  const values = first.rows as SqlValue[][];
  let hasMore = first.hasMore;
  // EXPLAIN and PRAGMA statements are never paged.
  while (hasMore && first.kind === "select" && values.length < cap) {
    const next = await query({ sql, limit: MAX_PAGE_ROWS, offset: values.length }, signal);
    values.push(...(next.rows as SqlValue[][]));
    hasMore = next.hasMore;
  }
  const truncated = hasMore || values.length > cap;
  return { result: { columns: first.columns, values: values.slice(0, cap) }, truncated };
}
