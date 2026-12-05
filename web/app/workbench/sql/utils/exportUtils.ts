// Copied from Dataslope (sql/utils/exportUtils.ts); the Parquet and Excel
// writers, which load WASM from a CDN, are left out.

import type { QueryExecResult } from "../../runtime/types";
import {
  classifyExportType,
  csvNeedsExplicitEmpty,
  toCsvValue,
  toJsonValue,
  toSqlLiteral,
  type ExportCellKind,
  type SqlExportDialect,
} from "./valueSerialize";

/** Per-column context an exporter needs to serialize a value faithfully.
 *  Optional throughout: a caller with no type metadata still gets the previous
 *  `String(value)` behaviour, now with binary and boolean handled. */
export interface ResultExportOptions {
  /** Declared SQL type per column, parallel to `columns`. */
  columnTypes?: readonly (string | undefined)[];
  /** INSERT target for the SQL exporter. Defaults to `result_set`. */
  tableName?: string;
  /** Dialect the SQL exporter writes literals for. Defaults to `postgres`. */
  dialect?: SqlExportDialect;
}

function kindsFor(
  columns: readonly string[],
  opts: ResultExportOptions | undefined,
): ExportCellKind[] {
  return columns.map((_, i) => classifyExportType(opts?.columnTypes?.[i]));
}

export function triggerDownload(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 60_000);
}

export function toFileSafeName(title: string): string {
  return title.replace(/[/\\:*?"<>|\x00-\x1f]/g, "_").trim() || "result_set";
}

/** Quote a CSV field per RFC 4180. `text` is already the serialized value.
 *  `forceQuote` writes `""` for a value that would otherwise be an empty
 *  field, which is the only way CSV can tell an empty string from NULL. */
function escapeCsvField(text: string, forceQuote = false): string {
  return forceQuote || /[",\r\n]/.test(text)
    ? `"${text.replace(/"/g, '""')}"`
    : text;
}

export function exportResultToCsv(
  columns: string[],
  rows: QueryExecResult["values"],
  filename: string,
  opts?: ResultExportOptions,
): void {
  const kinds = kindsFor(columns, opts);
  const lines = [
    columns.map((c) => escapeCsvField(c)).join(","),
    ...rows.map((row) =>
      row
        .map((v, i) =>
          escapeCsvField(toCsvValue(v, kinds[i]), csvNeedsExplicitEmpty(v)),
        )
        .join(","),
    ),
  ];
  triggerDownload(
    new Blob([lines.join("\r\n")], { type: "text/csv;charset=utf-8" }),
    filename,
  );
}

export function exportResultToJson(
  columns: string[],
  rows: QueryExecResult["values"],
  filename: string,
  opts?: ResultExportOptions,
): void {
  const kinds = kindsFor(columns, opts);
  const data = rows.map((row) => {
    const obj: Record<string, unknown> = {};
    columns.forEach((col, i) => {
      obj[col] = toJsonValue(row[i] ?? null, kinds[i]);
    });
    return obj;
  });
  triggerDownload(
    new Blob([JSON.stringify(data, null, 2)], { type: "application/json" }),
    filename,
  );
}

export function exportResultToSql(
  columns: string[],
  rows: QueryExecResult["values"],
  filename: string,
  opts?: ResultExportOptions,
): void {
  const kinds = kindsFor(columns, opts);
  const dialect = opts?.dialect ?? "postgres";
  const table = `"${(opts?.tableName || "result_set").replace(/"/g, '""')}"`;
  const quotedCols = columns
    .map((c) => `"${c.replace(/"/g, '""')}"`)
    .join(", ");
  const lines: string[] = [];
  // A file of INSERTs into a table that exists nowhere errors on the first
  // statement, so the schema is emitted first when the column types are known.
  const declaredTypes = columns.map((_, i) => opts?.columnTypes?.[i]);
  if (declaredTypes.some((t) => t)) {
    const colDefs = columns.map(
      (c, i) =>
        `  "${c.replace(/"/g, '""')}" ${declaredTypes[i] || "TEXT"}`,
    );
    lines.push(
      `CREATE TABLE IF NOT EXISTS ${table} (\n${colDefs.join(",\n")}\n);`,
      "",
    );
  }
  for (const row of rows) {
    const vals = row.map((v, i) => toSqlLiteral(v, kinds[i], dialect)).join(", ");
    lines.push(`INSERT INTO ${table} (${quotedCols}) VALUES (${vals});`);
  }
  triggerDownload(
    new Blob([lines.join("\n")], { type: "text/plain;charset=utf-8" }),
    filename,
  );
}
