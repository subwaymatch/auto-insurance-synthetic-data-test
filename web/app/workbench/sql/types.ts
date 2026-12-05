import type {
  ColumnConstraintInfo,
  ForeignKeyInfo,
  TableColumnInfo,
} from "../runtime/types";
import type { QueryExecResult } from "../runtime/types";

export type { ColumnConstraintInfo, ForeignKeyInfo, TableColumnInfo, QueryExecResult };

/** The result object stored per tab. */
export interface QueryRunResult {
  /** One entry per executed statement: a `QueryExecResult` when it produced
   *  a result set (possibly zero rows), `null` when it ran but produced none
   *  (INSERT, CREATE TABLE, …). */
  sets: (QueryExecResult | null)[];
  /** Time the run took in milliseconds. */
  elapsedMs: number;
  /** Error message if the run failed mid-way. */
  error?: string;
  /** Source label shown above the result panel (tab title or table name). */
  source: string;
  /** Underlying table name for a sidebar preview; drives PK / FK metadata
   *  lookup for the header key icons. */
  sourceTable?: string;
  /** Per-result-set editable source table, aligned with `sets`; null when a
   *  statement isn't an editable `SELECT * FROM <table>`. */
  sourceTables?: (string | null)[];
  /** Lazy pagination: the original trimmed SQL that produced this result. */
  lazySql?: string;
  /** Lazy pagination: the SQL before any UI-sort ORDER BY was appended. */
  lazyBaseSql?: string;
  /** Lazy pagination: total row count across all pages. */
  lazyTotalCount?: number;
  /** Lazy pagination: 0-based index of the page stored in `sets`. */
  lazyPage?: number;
  /** Lazy pagination: page size used to fetch this result. */
  lazyPageSize?: number;
  /** True while incrementally loading all rows for the virtualized "All" view. */
  lazyInfinite?: boolean;
  /** Exact (semicolon-stripped) SQL that produced this result; re-runs the
   *  same query after an inline edit when there is no `lazyBaseSql`. Also
   *  shown in the error panel, since "Run selection" makes it differ from the
   *  editor's contents. */
  querySql?: string;
  /** Rows affected per executed statement, aligned with `sets`; null for a
   *  statement that reports no count. Drives the "N rows affected" line after
   *  an INSERT / UPDATE / DELETE. */
  affectedRows?: (number | null)[];
}

export interface ResultTableRow {
  absoluteRow: number;
  values: QueryExecResult["values"][number];
}

/** Hints used by the result-view header to render PK / FK icons next
 *  to columns sourced from a known table. */
export interface ColumnKeyHints {
  pk: Set<string>;
  fk: Map<string, ForeignKeyInfo>;
  /** Columns that cannot be edited (e.g. generated columns); the grid marks
   *  them read-only so an edit can't start that would fail at commit. */
  readOnly?: Set<string>;
  /** Enum-typed columns → their allowed labels (in declaration order). The
   *  result grid renders an inline dropdown instead of a free-text editor. */
  enums?: Map<string, string[]>;
}

export type ResultSetExportScope = "page" | "all";

export interface ResultSetExportSnapshot {
  setIndex: number;
  columns: string[];
  allRows: QueryExecResult["values"];
  rows: QueryExecResult["values"];
  totalRows: number;
  pageSize: number;
  currentPage: number;
}

export type SelectedRowsByResult = Record<number, Set<number>>;
export type PendingEditsByResult = Record<number, Map<string, unknown>>;

/** One editor tab. Copied from Dataslope's sqlitePlaygroundTabs.ts. */
export interface QueryTab {
  /** Stable client-generated id, used as the React key. */
  id: string;
  title: string;
  code: string;
  /** Snapshot of `code` at tab creation. */
  pristineCode: string;
  /** Special tab types: "view-data" (table preview, no editor, auto-runs),
   *  "er-diagram", "query-history". */
  kind?: "view-data" | "er-diagram" | "query-history";
}

/** A single entry in the query execution history. */
export interface QueryHistoryEntry {
  id: string;
  /** The executed SQL (trimmed). */
  sql: string;
  /** Source label, e.g. tab title or "Table: x". */
  source: string;
  /** Unix timestamp (ms). */
  executedAt: number;
  elapsedMs: number;
  success: boolean;
  error?: string;
}

/** A query the user has explicitly saved ("starred") so it survives a
 *  history clear. */
export interface SavedQuery {
  id: string;
  /** The saved SQL (trimmed). */
  sql: string;
  /** Source label carried over from the history entry / tab. */
  source: string;
  /** Unix timestamp (ms). */
  savedAt: number;
}
