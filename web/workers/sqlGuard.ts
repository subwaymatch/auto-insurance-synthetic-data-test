// Decides whether a visitor's SQL may run against the D1 database, which must never change.
//
// D1 has no read-only connection, so the Worker only runs statements that cannot write:
//
//   * SELECT, WITH and VALUES statements run as `SELECT * FROM (<statement>) LIMIT n OFFSET m`. In SQLite a
//     subquery in FROM can only be a SELECT, so if anything else were written there (a WITH ... DELETE, say) the
//     wrapped statement would not compile, let alone run. The wrapper also pages the rows.
//   * EXPLAIN and EXPLAIN QUERY PLAN describe a statement without running it.
//   * A handful of PRAGMAs that only report the schema, in their read form (no "=").
//
// One statement per request: a ";" followed by anything but whitespace or comments is refused, so nothing can
// be appended after the wrapper. The scan below splits text the way SQLite's tokenizer does (quoted strings and
// identifiers, comments), so a ";" inside a string or a comment does not count and one outside always does.

export type StatementKind = "select" | "explain" | "pragma";

export type Classified =
  | { ok: true; kind: StatementKind; sql: string }
  | { ok: false; error: string };

/** PRAGMAs that only read the schema. Anything else, and any PRAGMA with "=", is refused. */
export const READ_ONLY_PRAGMAS = new Set([
  "table_list",
  "table_info",
  "table_xinfo",
  "index_list",
  "index_info",
  "index_xinfo",
  "foreign_key_list",
]);

export const READ_ONLY_MESSAGE =
  "This database is read-only. Run a SELECT (or WITH, VALUES or EXPLAIN) statement.";

type Token =
  | { type: "word"; value: string; start: number; end: number }
  | { type: "semicolon"; start: number; end: number }
  | { type: "other"; value: string; start: number; end: number };

/** SQLite's lexical structure, as much of it as deciding where statements end needs. Throws on an unterminated
 *  string or quoted identifier (SQLite would reject the statement too). Comments and whitespace are skipped. */
export function tokenize(sql: string): Token[] {
  const tokens: Token[] = [];
  const n = sql.length;
  let i = 0;
  const closeQuote = (quote: string, from: number, what: string): number => {
    // A doubled quote inside is an escaped quote; there are no backslash escapes in SQLite.
    let j = from + 1;
    for (;;) {
      const k = sql.indexOf(quote, j);
      if (k === -1) throw new Error(`Unterminated ${what}.`);
      if (sql[k + 1] === quote) {
        j = k + 2;
        continue;
      }
      return k + 1;
    }
  };
  while (i < n) {
    const c = sql[i];
    if (c === " " || c === "\t" || c === "\n" || c === "\r" || c === "\f" || c === "\v") {
      i++;
    } else if (c === "-" && sql[i + 1] === "-") {
      const k = sql.indexOf("\n", i + 2);
      i = k === -1 ? n : k + 1;
    } else if (c === "/" && sql[i + 1] === "*") {
      const k = sql.indexOf("*/", i + 2);
      i = k === -1 ? n : k + 2; // SQLite accepts an unterminated comment at the end of the text
    } else if (c === "'") {
      const end = closeQuote("'", i, "string");
      tokens.push({ type: "other", value: sql.slice(i, end), start: i, end });
      i = end;
    } else if (c === '"' || c === "`") {
      const end = closeQuote(c, i, "quoted name");
      tokens.push({ type: "other", value: sql.slice(i, end), start: i, end });
      i = end;
    } else if (c === "[") {
      const k = sql.indexOf("]", i + 1);
      if (k === -1) throw new Error("Unterminated quoted name.");
      tokens.push({ type: "other", value: sql.slice(i, k + 1), start: i, end: k + 1 });
      i = k + 1;
    } else if (c === ";") {
      tokens.push({ type: "semicolon", start: i, end: i + 1 });
      i++;
    } else if (/[A-Za-z_\u0080-￿]/.test(c)) {
      let j = i + 1;
      while (j < n && /[A-Za-z0-9_$\u0080-￿]/.test(sql[j])) j++;
      tokens.push({ type: "word", value: sql.slice(i, j).toUpperCase(), start: i, end: j });
      i = j;
    } else {
      tokens.push({ type: "other", value: c, start: i, end: i + 1 });
      i++;
    }
  }
  return tokens;
}

/** Whether `sql` may run, and how. `sql` in the result is the statement with trailing semicolons removed. */
export function classify(sql: string): Classified {
  if (sql.length > 90_000) return { ok: false, error: "The query is too long." };
  let tokens: Token[];
  try {
    tokens = tokenize(sql);
  } catch (e) {
    return { ok: false, error: (e as Error).message };
  }
  while (tokens.length && tokens[tokens.length - 1].type === "semicolon") tokens.pop();
  if (!tokens.length) return { ok: false, error: "There is no SQL to run." };
  if (tokens.some((t) => t.type === "semicolon")) {
    return { ok: false, error: "Run one statement at a time." };
  }
  const body = sql.slice(0, tokens[tokens.length - 1].end);
  const first = tokens[0];
  if (first.type !== "word") return { ok: false, error: READ_ONLY_MESSAGE };
  switch (first.value) {
    case "SELECT":
    case "WITH":
    case "VALUES":
      return { ok: true, kind: "select", sql: body };
    case "EXPLAIN":
      return { ok: true, kind: "explain", sql: body };
    case "PRAGMA": {
      const name = tokens[1];
      if (!name || name.type !== "word" || !READ_ONLY_PRAGMAS.has(name.value.toLowerCase())) {
        return { ok: false, error: `Only these PRAGMAs can run here: ${[...READ_ONLY_PRAGMAS].join(", ")}.` };
      }
      // PRAGMA name, or PRAGMA name(argument): nothing after the closing parenthesis, and never "=".
      const rest = tokens.slice(2);
      const shapeOk =
        rest.length === 0 ||
        (rest.length === 3 &&
          rest[0].type === "other" && rest[0].value === "(" &&
          rest[1].type !== "semicolon" &&
          rest[2].type === "other" && rest[2].value === ")");
      if (!shapeOk) return { ok: false, error: "Use the read form: PRAGMA table_info(table_name)." };
      return { ok: true, kind: "pragma", sql: body };
    }
    default:
      return { ok: false, error: READ_ONLY_MESSAGE };
  }
}

/** What pagedSql puts before the user's statement; error offsets are shifted by its length. */
export const PAGED_PREFIX = "SELECT * FROM (\n";

/** The statement that pages a SELECT. The newlines keep a trailing "-- comment" from swallowing the ")". */
export function pagedSql(selectSql: string, limit: number, offset: number): string {
  return `${PAGED_PREFIX}${selectSql}\n) LIMIT ${Math.floor(limit)} OFFSET ${Math.floor(offset)}`;
}

/** The statement that counts a SELECT's rows. */
export function countSql(selectSql: string): string {
  return `SELECT COUNT(*) AS n FROM (\n${selectSql}\n)`;
}

/** D1's error text without its "D1_ERROR:" prefix and ": SQLITE_ERROR" suffix. */
export function cleanError(message: string): string {
  return message
    .replace(/^(Error:\s*)?D1_[A-Z_]+:\s*/, "")
    .replace(/:\s*SQLITE_[A-Z_]+$/, "")
    .trim();
}

const WRITE_NEAR = /^near "(INSERT|UPDATE|DELETE|REPLACE|UPSERT|CREATE|DROP|ALTER)": syntax error/i;

/**
 * The error to show for a statement that failed. A SELECT ran inside pagedSql, so
 * an offset counts from the wrapper and a write hidden behind WITH fails as a syntax
 * error there; both are put in terms of what the reader wrote.
 */
export function userError(raw: string, kind: StatementKind): string {
  const message = cleanError(raw);
  if (kind !== "select") return message;
  if (WRITE_NEAR.test(message)) return READ_ONLY_MESSAGE;
  return message.replace(/ at offset (\d+)$/, (_, n: string) => {
    const at = Number(n) - PAGED_PREFIX.length;
    return at >= 0 ? ` at offset ${at}` : "";
  });
}
