// The SQL viewer's API: read-only queries and the schema, served from whichever of the D1 databases DB_A and DB_B
// holds the newest complete load (liveDb.ts).
//
//   POST /api/query   { sql, limit?, offset?, count? }  ->  QueryResponse | { error }
//   GET  /api/schema                                     ->  SchemaResponse
//
// Every statement passes sqlGuard.classify first; see that file for why nothing here can change the data.

import { liveDatabase } from "./liveDb";
import { classify, cleanError, countSql, pagedSql, userError, type StatementKind } from "./sqlGuard";

const databases = (env: Env) => ({ DB_A: env.DB_A, DB_B: env.DB_B });

export const MAX_PAGE_ROWS = 1000;
const DEFAULT_PAGE_ROWS = 100;

export interface QueryRequest {
  sql: string;
  /** Rows per page, 1 to MAX_PAGE_ROWS. */
  limit?: number;
  /** Rows to skip (SELECT statements only). */
  offset?: number;
  /** Also count every row the SELECT returns. */
  count?: boolean;
}

export interface QueryResponse {
  kind: StatementKind;
  columns: string[];
  rows: unknown[][];
  /** Every row the statement returns, when counted; null when not asked for or the count failed. */
  totalCount: number | null;
  offset: number;
  limit: number;
  /** More rows follow this page. */
  hasMore: boolean;
  elapsedMs: number;
}

export interface SchemaColumn {
  cid: number;
  name: string;
  type: string;
  notNull: boolean;
  defaultValue: string | null;
  pk: number;
}

export interface SchemaForeignKey {
  from: string;
  table: string;
  to: string;
  onDelete: string;
  onUpdate: string;
}

export interface SchemaEntity {
  name: string;
  kind: "table" | "view";
  sql: string;
  columns: SchemaColumn[];
  foreignKeys: SchemaForeignKey[];
  indexes: string[];
}

export interface SchemaResponse {
  tables: SchemaEntity[];
  views: SchemaEntity[];
  indexes: { name: string; table: string; sql: string }[];
  triggers: { name: string; table: string; sql: string }[];
}

const json = (body: unknown, init: ResponseInit = {}) =>
  new Response(JSON.stringify(body), {
    ...init,
    headers: { "content-type": "application/json; charset=utf-8", ...(init.headers ?? {}) },
  });

const fail = (status: number, error: string, headers: HeadersInit = {}) =>
  json({ error }, { status, headers: { "cache-control": "no-store", ...headers } });

/** D1's messages read "D1_ERROR: no such table: x: SQLITE_ERROR"; keep the part a person needs. */
const clamp = (n: unknown, lo: number, hi: number, fallback: number) => {
  const v = typeof n === "number" && Number.isFinite(n) ? Math.floor(n) : fallback;
  return Math.min(hi, Math.max(lo, v));
};

/** Columns and rows from `.raw({ columnNames: true })`, whose first row is the column names. */
async function rawRows(stmt: D1PreparedStatement): Promise<{ columns: string[]; rows: unknown[][] }> {
  const raw = await stmt.raw({ columnNames: true });
  const [columns = [], ...rows] = raw as unknown[][];
  return { columns: columns as string[], rows: rows.map(jsonSafeRow) };
}

/** Blobs as hex, so every value survives JSON. (The Lakefront tables hold no blobs.) */
function jsonSafeRow(row: unknown[]): unknown[] {
  return row.map((v) =>
    v instanceof ArrayBuffer
      ? "x'" + [...new Uint8Array(v)].map((b) => b.toString(16).padStart(2, "0")).join("") + "'"
      : Array.isArray(v) && v.every((b) => typeof b === "number")
        ? "x'" + v.map((b) => (b as number).toString(16).padStart(2, "0")).join("") + "'"
        : v,
  );
}

export async function handleQuery(request: Request, env: Env): Promise<Response> {
  if (request.method !== "POST") return fail(405, "Use POST.", { allow: "POST" });
  if (env.QUERY_LIMITER) {
    const key = request.headers.get("cf-connecting-ip") ?? "local";
    const { success } = await env.QUERY_LIMITER.limit({ key });
    if (!success) return fail(429, "Too many queries in the last minute. Wait a moment and try again.");
  }
  let body: QueryRequest;
  try {
    body = (await request.json()) as QueryRequest;
  } catch {
    return fail(400, "The request body must be JSON.");
  }
  if (typeof body?.sql !== "string") return fail(400, "The request needs a sql string.");
  const checked = classify(body.sql);
  if (!checked.ok) return fail(400, checked.error);

  const limit = clamp(body.limit, 1, MAX_PAGE_ROWS, DEFAULT_PAGE_ROWS);
  const offset = checked.kind === "select" ? clamp(body.offset, 0, Number.MAX_SAFE_INTEGER, 0) : 0;
  const started = Date.now();
  const { db } = await liveDatabase(databases(env));
  try {
    if (checked.kind === "select") {
      // One extra row says whether another page follows.
      const { columns, rows } = await rawRows(db.prepare(pagedSql(checked.sql, limit + 1, offset)));
      const hasMore = rows.length > limit;
      // A page that ends the result already says how many rows there are; only count when it doesn't.
      let totalCount: number | null = null;
      if (body.count) {
        totalCount =
          hasMore || (offset > 0 && rows.length === 0)
            ? await db.prepare(countSql(checked.sql))
                .first<number>("n")
                .catch(() => null)
            : offset + rows.length;
      }
      return json({
        kind: checked.kind,
        columns,
        rows: hasMore ? rows.slice(0, limit) : rows,
        totalCount,
        offset,
        limit,
        hasMore,
        elapsedMs: Date.now() - started,
      } satisfies QueryResponse);
    }
    const { columns, rows } = await rawRows(db.prepare(checked.sql));
    return json({
      kind: checked.kind,
      columns,
      rows: rows.slice(0, MAX_PAGE_ROWS),
      totalCount: rows.length,
      offset: 0,
      limit: MAX_PAGE_ROWS,
      hasMore: rows.length > MAX_PAGE_ROWS,
      elapsedMs: Date.now() - started,
    } satisfies QueryResponse);
  } catch (e) {
    return fail(400, userError(e instanceof Error ? e.message : String(e), checked.kind));
  }
}

// Names D1 and the loader use for their own bookkeeping; never part of the dataset.
const HIDDEN = /^(sqlite_|_cf_|d1_|lakefront_load_)/i;

let schemaCache: { at: number; key: string; body: string } | null = null;
const SCHEMA_TTL_MS = 5 * 60 * 1000;

export async function loadSchema(db: D1Database): Promise<SchemaResponse> {
  const { results: master } = await db
    .prepare("SELECT type, name, tbl_name AS tbl, sql FROM sqlite_master WHERE sql IS NOT NULL ORDER BY name")
    .all<{ type: string; name: string; tbl: string; sql: string }>();
  const visible = master.filter((m) => !HIDDEN.test(m.name) && !HIDDEN.test(m.tbl));
  const entities = visible.filter((m) => m.type === "table" || m.type === "view");
  const q = (s: string) => `"${s.replace(/"/g, '""')}"`;
  const statements = entities.flatMap((m) => [
    db.prepare(`PRAGMA table_info(${q(m.name)})`),
    db.prepare(`PRAGMA foreign_key_list(${q(m.name)})`),
  ]);
  const results = statements.length ? await db.batch(statements) : [];
  const indexes = visible
    .filter((m) => m.type === "index")
    .map((m) => ({ name: m.name, table: m.tbl, sql: m.sql }));
  const triggers = visible
    .filter((m) => m.type === "trigger")
    .map((m) => ({ name: m.name, table: m.tbl, sql: m.sql }));
  const out: SchemaResponse = { tables: [], views: [], indexes, triggers };
  entities.forEach((m, i) => {
    const info = (results[2 * i]?.results ?? []) as {
      cid: number; name: string; type: string; notnull: number; dflt_value: string | null; pk: number;
    }[];
    const fks = (results[2 * i + 1]?.results ?? []) as {
      from: string; table: string; to: string; on_update: string; on_delete: string;
    }[];
    const entity: SchemaEntity = {
      name: m.name,
      kind: m.type as "table" | "view",
      sql: m.sql,
      columns: info.map((c) => ({
        cid: c.cid, name: c.name, type: c.type ?? "", notNull: !!c.notnull, defaultValue: c.dflt_value, pk: c.pk,
      })),
      foreignKeys: fks.map((f) => ({
        from: f.from, table: f.table, to: f.to, onDelete: f.on_delete, onUpdate: f.on_update,
      })),
      indexes: indexes.filter((x) => x.table === m.name).map((x) => x.name),
    };
    (entity.kind === "table" ? out.tables : out.views).push(entity);
  });
  return out;
}

export async function handleSchema(env: Env): Promise<Response> {
  const live = await liveDatabase(databases(env));
  // A new load can change the tables, so the cached schema belongs to one load of one database.
  const key = `${live.name} ${live.info?.loadedAt ?? ""}`;
  if (!schemaCache || schemaCache.key !== key || Date.now() - schemaCache.at > SCHEMA_TTL_MS) {
    try {
      schemaCache = { at: Date.now(), key, body: JSON.stringify(await loadSchema(live.db)) };
    } catch (e) {
      return fail(503, "The database is not available: " + cleanError(e instanceof Error ? e.message : String(e)));
    }
  }
  return new Response(schemaCache.body, {
    headers: { "content-type": "application/json; charset=utf-8", "cache-control": "public, max-age=300" },
  });
}

export async function handleApi(request: Request, env: Env): Promise<Response> {
  const { pathname } = new URL(request.url);
  if (pathname === "/api/query") return handleQuery(request, env);
  if (pathname === "/api/schema") return handleSchema(env);
  return fail(404, "No such API.");
}
