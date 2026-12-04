// The engine types the copied Dataslope workbench components use. In Dataslope
// they live in runtime/sqlite-core.ts and runtime/sqlite-wasm.ts next to the
// WASM engine; here the engine is D1, reached through /api/query, so only the
// shapes are kept.

/** One cell of a result row. D1 returns JSON, so blobs arrive as hex text. */
export type SqlValue = string | number | boolean | null | Uint8Array;

/** One result set. */
export interface QueryExecResult {
  columns: string[];
  values: SqlValue[][];
  /** Declared SQL type per column, when known. */
  columnTypes?: string[];
}

/** Column description derived from `PRAGMA table_info(...)`. */
export interface TableColumnInfo {
  cid: number;
  name: string;
  /** Declared type; may be empty for type-less columns. */
  type: string;
  notNull: boolean;
  defaultValue: string | null;
  /** Position within the primary key (1-indexed); 0 = not part of the PK. */
  pk: number;
  /** Generation expression/storage for generated columns; null otherwise. */
  generated: { expression: string; storageType: "VIRTUAL" | "STORED" } | null;
  enumValues?: string[] | null;
  unique?: boolean;
  identity?: boolean;
}

/** Per-column unique/PK constraint info. */
export interface ColumnConstraintInfo {
  name: string;
  isPrimaryKey: boolean;
  isAutoIncrement: boolean;
  isUnique: boolean;
  autoPopulated?: boolean;
  type?: string;
  notNull?: boolean;
  defaultValue?: string | null;
}

/** One column-level foreign key, from `PRAGMA foreign_key_list(...)`. */
export interface ForeignKeyInfo {
  /** Source column on this table. */
  from: string;
  /** Referenced table. */
  table: string;
  /** Referenced column. */
  to: string;
  /** e.g. "CASCADE", "SET NULL", "NO ACTION". */
  onDelete: string;
  onUpdate: string;
}

const SQLITE_CODE_PREFIX = /^SQLITE_[A-Z_]+:\s*sqlite3 result code \d+:\s*/;

export function stripSqliteCodePrefix(message: string): string {
  return message.replace(SQLITE_CODE_PREFIX, "");
}
