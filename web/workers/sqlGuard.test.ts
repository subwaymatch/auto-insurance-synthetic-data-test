import { test } from "node:test";
import assert from "node:assert/strict";
import { DatabaseSync } from "node:sqlite";
import { classify, cleanError, countSql, pagedSql, READ_ONLY_MESSAGE, tokenize, userError } from "./sqlGuard.ts";

const ok = (sql: string) => {
  const r = classify(sql);
  assert.equal(r.ok, true, `${sql} should be allowed: ${JSON.stringify(r)}`);
  return r as Extract<ReturnType<typeof classify>, { ok: true }>;
};
const refused = (sql: string) => {
  const r = classify(sql);
  assert.equal(r.ok, false, `${sql} should be refused`);
};

test("reads are allowed", () => {
  assert.equal(ok("SELECT 1").kind, "select");
  assert.equal(ok("  select * from policy;  ").kind, "select");
  assert.equal(ok("WITH x AS (SELECT 1) SELECT * FROM x").kind, "select");
  assert.equal(ok("VALUES (1), (2)").kind, "select");
  assert.equal(ok("explain query plan select * from claim").kind, "explain");
  assert.equal(ok("-- a comment\nSELECT 1 -- trailing").kind, "select");
  assert.equal(ok("/* lead */ SELECT ';' AS semi, \"a;b\" FROM t").kind, "select");
  assert.equal(ok("PRAGMA table_info(policy)").kind, "pragma");
  assert.equal(ok("pragma foreign_key_list('claim');").kind, "pragma");
  assert.equal(ok("PRAGMA table_list").kind, "pragma");
});

test("trailing semicolons and comments are dropped", () => {
  assert.equal(ok("SELECT 1;;  ").sql, "SELECT 1");
  assert.equal(ok("SELECT 1; -- done").sql, "SELECT 1");
});

test("writes and other statements are refused", () => {
  for (const sql of [
    "DELETE FROM policy",
    "insert into policy values (1)",
    "UPDATE claim SET paid = 0",
    "REPLACE INTO policy VALUES (1)",
    "DROP TABLE policy",
    "CREATE TABLE x (a)",
    "ALTER TABLE policy ADD COLUMN x",
    "ATTACH DATABASE 'x' AS y",
    "VACUUM",
    "ANALYZE",
    "REINDEX",
    "BEGIN",
    "PRAGMA foreign_keys = OFF",
    "PRAGMA table_info(policy) = 1",
    "PRAGMA writable_schema",
    "PRAGMA optimize",
    "",
    "   ;  ",
    "-- only a comment",
    "(SELECT 1)",
  ]) refused(sql);
});

test("a second statement is refused, wherever it hides", () => {
  refused("SELECT 1; DELETE FROM policy");
  refused("SELECT 1; SELECT 2");
  refused("SELECT 1 /* ; */ ; DROP TABLE x");
  refused("SELECT 1 -- ;\n; DROP TABLE x");
  refused("SELECT 'it''s'; DROP TABLE x");
  refused('SELECT "a""b"; DROP TABLE x');
  refused("SELECT [a;b]; DROP TABLE x");
});

test("unterminated quotes are refused", () => {
  refused("SELECT 'abc");
  refused('SELECT "abc');
  refused("SELECT [abc");
});

test("tokenize matches SQLite on where strings, names and comments end", () => {
  const words = (s: string) => tokenize(s).filter((t) => t.type === "word").map((t) => t.type === "word" && t.value);
  assert.deepEqual(words("select 'a;b' , \"c;d\" from [e;f] -- g;h\n where `i;j` /* k;l */"), ["SELECT", "FROM", "WHERE"]);
});

// The wrapper itself, run on a real SQLite database (node:sqlite), which D1 is built on.
test("the paging wrapper only compiles around a SELECT", () => {
  const db = new DatabaseSync(":memory:");
  db.exec("CREATE TABLE t (a INTEGER); INSERT INTO t VALUES (1), (2), (3);");
  const run = (sql: string) => db.prepare(sql).all();
  assert.deepEqual(run(pagedSql("SELECT a FROM t ORDER BY a DESC", 2, 0)).map((r) => r.a), [3, 2]);
  assert.deepEqual(run(pagedSql("SELECT a FROM t ORDER BY a -- note", 1, 2)).map((r) => r.a), [3]);
  assert.deepEqual(run(pagedSql("WITH x AS (SELECT a FROM t) SELECT * FROM x", 10, 0)).length, 3);
  assert.deepEqual(run(pagedSql("VALUES (7)", 10, 0)).length, 1);
  assert.deepEqual(run(countSql("SELECT * FROM t WHERE a > 1")).map((r) => r.n), [2]);
  // A write dressed as a WITH statement passes the first-word check but cannot compile inside the wrapper.
  const sneaky = "WITH x AS (SELECT 1) DELETE FROM t";
  assert.equal(classify(sneaky).ok, true);
  assert.throws(() => run(pagedSql(sneaky, 10, 0)));
  assert.throws(() => run(pagedSql("WITH x AS (SELECT 1) INSERT INTO t VALUES (9) RETURNING *", 10, 0)));
  // Closing the wrapper's parenthesis to append a statement needs a ";", which classify refuses. Even without
  // that check, SQLite compiles only the first statement of a prepared string, so the DELETE would not run.
  const appended = "SELECT 1) UNION ALL SELECT 2; DELETE FROM t; SELECT (1";
  assert.equal(classify(appended).ok, false);
  run(pagedSql(appended, 10, 0));
  assert.equal(db.prepare("SELECT COUNT(*) AS n FROM t").get()?.n, 3);
});

test("errors are put in terms of the statement the reader wrote", () => {
  const db = new DatabaseSync(":memory:");
  db.exec("CREATE TABLE t (a INTEGER);");
  const failure = (sql: string) => {
    try {
      db.prepare(pagedSql(sql, 10, 0)).all();
    } catch (e) {
      return userError(`D1_ERROR: ${(e as Error).message}: SQLITE_ERROR`, "select");
    }
    return "no error";
  };
  assert.equal(failure("WITH x AS (SELECT 1) DELETE FROM t"), READ_ONLY_MESSAGE);
  assert.equal(cleanError("D1_ERROR: no such table: x: SQLITE_ERROR"), "no such table: x");
  // node:sqlite leaves the offset out, so check the shift on D1's own wording.
  assert.equal(userError("D1_ERROR: no such column: b at offset 23: SQLITE_ERROR", "select"), "no such column: b at offset 7");
  assert.equal(userError("D1_ERROR: near \")\": syntax error at offset 3: SQLITE_ERROR", "select"), "near \")\": syntax error");
  assert.equal(userError("D1_ERROR: no such table: x at offset 20: SQLITE_ERROR", "pragma"), "no such table: x at offset 20");
});
