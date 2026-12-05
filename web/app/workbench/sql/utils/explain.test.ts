// Dataslope's __tests__/explain.test.ts, run with `node --test` instead of Vitest. Everything below the
// `expect` stand-in is copied unchanged, so a newer copy of the tests can replace it as it is.
import assert from "node:assert/strict";
import { describe, it } from "node:test";
import {
  boxDrawingToAscii,
  buildExplainSql,
  explainBlocker,
  formatExplainResult,
} from "./explain.ts";

/** The three Vitest matchers these tests use. */
function expect(actual: unknown) {
  return {
    toBe: (expected: unknown) => assert.equal(actual, expected),
    toHaveLength: (n: number) => assert.equal((actual as { length: number }).length, n),
    toMatch: (re: RegExp | string) => assert.match(String(actual), typeof re === "string" ? new RegExp(re) : re),
  };
}

describe("buildExplainSql", () => {
  it("does not double-wrap an already-EXPLAIN statement", () => {
    expect(buildExplainSql("postgres", "EXPLAIN SELECT 1")).toBe(
      "EXPLAIN SELECT 1",
    );
    expect(buildExplainSql("sqlite", "explain query plan select 1")).toBe(
      "explain query plan select 1",
    );
  });

  // DS-31: ANALYZE / BUFFERS, Postgres only.
  it("adds the Postgres ANALYZE and BUFFERS options", () => {
    expect(buildExplainSql("postgres", "SELECT 1", { analyze: true })).toBe(
      "EXPLAIN (ANALYZE) SELECT 1",
    );
    expect(
      buildExplainSql("postgres", "SELECT 1", { analyze: true, buffers: true }),
    ).toBe("EXPLAIN (ANALYZE, BUFFERS) SELECT 1");
  });

  it("implies ANALYZE when only BUFFERS is asked for", () => {
    // BUFFERS alone is accepted by Postgres but reports nothing.
    expect(buildExplainSql("postgres", "SELECT 1", { buffers: true })).toBe(
      "EXPLAIN (ANALYZE, BUFFERS) SELECT 1",
    );
  });
});

describe("formatExplainResult", () => {
  // DuckDB returns (explain_key, explain_value); joining them inline indented
  // only the drawing's first line, so the top of the tree sat 15 columns right
  // of the rest of it. A multi-line cell stacks instead.
  it("stacks a row's cells when one of them is multi-line", () => {
    expect(
      formatExplainResult(
        ["explain_key", "explain_value"],
        [["physical_plan", "HASH_JOIN\n  SEQ_SCAN a\n  SEQ_SCAN b"]],
      ),
    ).toBe("physical_plan\nHASH_JOIN\n  SEQ_SCAN a\n  SEQ_SCAN b");
  });

  // The box-drawing block isn't in the latin subset of the site's monospace
  // face, so the browser draws it from a wider fallback font and the tree
  // shears. ASCII lookalikes render from the same font as the labels.
  it("redraws DuckDB's box-drawing tree in ASCII, keeping it aligned", () => {
    const dashes = "\u2500".repeat(12);
    const plan = [
      `\u250c${dashes}\u2510`,
      "\u2502  SEQ_SCAN  \u2502",
      `\u2514${dashes}\u2518`,
    ].join("\n");
    const out = formatExplainResult(
      ["explain_key", "explain_value"],
      [["physical_plan", plan]],
    );
    expect(out).toBe(
      [
        "physical_plan",
        "+------------+",
        "|  SEQ_SCAN  |",
        "+------------+",
      ].join("\n"),
    );
    // Every line of the drawing is the same width, which is the whole point.
    const drawing = out.split("\n").slice(1);
    expect(new Set(drawing.map((l) => l.length)).size).toBe(1);
  });
});

describe("boxDrawingToAscii", () => {
  it("never changes a line's length, so columns stay put", () => {
    const line = "\u251c\u2500\u2500 Table: loans \u2500\u2500\u2524";
    expect(boxDrawingToAscii(line)).toHaveLength(line.length);
    expect(boxDrawingToAscii(line)).toBe("+-- Table: loans --+");
  });
});

// Explain is disabled, with this reason as its tooltip, when the SQL it would
// act on has no plan. The lists were measured against the engines: Postgres
// rejects EXPLAIN on DDL, SQLite returns no rows for it, and DuckDB returns a
// single box naming the statement type.
describe("explainBlocker", () => {
  const plannable = (dialect: "sqlite" | "postgres" | "duckdb", sql: string) =>
    explainBlocker(dialect, sql) === null;

  it("finds nothing to explain in an empty or comment-only editor", () => {
    for (const sql of ["", "   \n ", "-- a note", "/* block */\n-- line\n"]) {
      expect(explainBlocker("postgres", sql)).toMatch(/^Nothing to explain/);
    }
  });

  it("allows queries and data changes in every dialect", () => {
    for (const dialect of ["sqlite", "postgres", "duckdb"] as const) {
      for (const sql of [
        "SELECT a FROM t",
        "with x as (select 1) select * from x",
        "VALUES (1)",
        "INSERT INTO t VALUES (1)",
        "UPDATE t SET a = 2",
        "DELETE FROM t WHERE a = 1",
        "EXPLAIN SELECT 1",
        "CREATE TABLE t2 AS SELECT * FROM t",
        "/* why */ -- because\n  SELECT 1",
        ";; SELECT 1",
      ]) {
        expect(plannable(dialect, sql), `${dialect}: ${sql}`).toBe(true);
      }
    }
  });

  it("follows each engine's own extensions", () => {
    expect(plannable("sqlite", "REPLACE INTO t VALUES (1)")).toBe(true);
    expect(plannable("postgres", "REPLACE INTO t VALUES (1)")).toBe(false);
    expect(plannable("duckdb", "FROM t")).toBe(true);
    expect(plannable("postgres", "FROM t")).toBe(false);
    expect(plannable("postgres", "TABLE t")).toBe(true);
    expect(plannable("sqlite", "TABLE t")).toBe(false);
    expect(plannable("postgres", "(SELECT 1)")).toBe(true);
    expect(plannable("sqlite", "(SELECT 1)")).toBe(false);
    expect(plannable("postgres", "CREATE MATERIALIZED VIEW mv AS SELECT 1")).toBe(true);
    expect(plannable("duckdb", "CREATE MATERIALIZED VIEW mv AS SELECT 1")).toBe(false);
    expect(plannable("duckdb", "SUMMARIZE t")).toBe(true);
    expect(plannable("duckdb", "CREATE OR REPLACE TABLE x AS FROM t")).toBe(true);
  });

  it("names the statement that has no plan", () => {
    expect(explainBlocker("postgres", "create table t (a int)")).toMatch(
      /^This CREATE TABLE statement has no query plan\./,
    );
    expect(explainBlocker("duckdb", "CREATE UNIQUE INDEX i ON t(a)")).toMatch(
      /^This CREATE INDEX statement/,
    );
    expect(explainBlocker("sqlite", "PRAGMA table_info(t)")).toMatch(
      /^This PRAGMA statement/,
    );
    expect(explainBlocker("duckdb", "DROP TABLE t")).toMatch(
      /^This DROP TABLE statement/,
    );
  });

  // CREATE TABLE AS is matched through the column list up to its first `)`,
  // so an AS inside a column definition does not make it a CTAS.
  it("does not mistake a generated column for CREATE TABLE AS", () => {
    expect(
      plannable("postgres", "CREATE TABLE t (a int GENERATED ALWAYS AS (1) STORED)"),
    ).toBe(false);
    expect(plannable("postgres", "CREATE TABLE t2 (a, b) AS SELECT 1, 2")).toBe(true);
  });
});
