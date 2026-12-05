"""Tests for load_d1.py and the SQL file's last statement (python3 -m unittest discover -s scripts)."""
from __future__ import annotations

import json
import sqlite3
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import build_d1_sql
import load_d1


class LoadD1Test(unittest.TestCase):
    def test_reads_both_databases_from_wrangler_config(self):
        dbs = load_d1.databases()
        self.assertEqual([d.binding for d in dbs], ["DB_A", "DB_B"])
        self.assertEqual(len({d.name for d in dbs}), 2)

    def test_strip_jsonc_keeps_strings(self):
        text = '{\n  // a comment\n  "url": "https://x//y", /* block */ "n": 1\n}'
        self.assertEqual(load_d1.json.loads(load_d1.strip_jsonc(text)), {"url": "https://x//y", "n": 1})

    def test_missing_load_info_table_reads_as_no_load(self):
        db = load_d1.Database("DB_A", "lakefront-a")
        missing = "no such table: lakefront_load_info: SQLITE_ERROR [code: 7500]"
        remote = {"error": {"text": "A request to the Cloudflare API (/accounts/x/d1/database/y/query) failed.",
                            "notes": [{"text": missing}], "kind": "error", "name": "APIError", "code": 7500}}
        local = {"error": {"text": missing}}
        for out in (remote, local):
            with mock.patch.object(load_d1, "wrangler", return_value=self.completed(1, out)):
                self.assertIsNone(load_d1.read_info(db, "--remote"))
        row = {"content_hash": "abc", "source": "latest", "loaded_at": "2026-12-05 09:00:00"}
        ok = [{"results": [row], "success": True}]
        with mock.patch.object(load_d1, "wrangler", return_value=self.completed(0, ok)):
            self.assertEqual(load_d1.read_info(db, "--remote"), row)
        # Any other failure stops the script rather than reading as "nothing loaded".
        other = {"error": {"text": "A request to the Cloudflare API failed.", "notes": [{"text": "Authentication error"}]}}
        with mock.patch.object(load_d1, "wrangler", return_value=self.completed(1, other)):
            with self.assertRaises(SystemExit):
                load_d1.read_info(db, "--remote")

    @staticmethod
    def completed(returncode: int, out: object) -> subprocess.CompletedProcess:
        return subprocess.CompletedProcess([], returncode, stdout=json.dumps(out), stderr="")

    def test_split_sql_keeps_every_statement_in_order(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "src.sqlite"
            con = sqlite3.connect(src)
            con.execute("CREATE TABLE policy (policy_id TEXT PRIMARY KEY, premium REAL, note TEXT)")
            # A value with ";" at the end of a line must not end a statement.
            con.executemany("INSERT INTO policy VALUES (?, ?, ?)",
                            [(f"P{i}", i * 1.5, "a;\nb; -- c" if i % 7 == 0 else "x" * 200) for i in range(3000)])
            for i in range(12):
                con.execute(f"CREATE INDEX policy_i{i:02d} ON policy (premium, policy_id)")
            con.commit()
            con.close()
            out = Path(tmp) / "out.sql"
            build_d1_sql.write_sql(src, out, drop=True, source="test")
            chunks = load_d1.split_sql(out, Path(tmp) / "chunks", chunk_bytes=150_000, indexes_per_chunk=5)

            kinds = [c.name.split("-", 1)[1].removesuffix(".sql") for c in chunks]
            self.assertGreater(kinds.count("data"), 2)
            self.assertEqual(kinds[-4:], ["index", "index", "index", "finish"])
            self.assertEqual(kinds.index("index"), kinds.count("data"))   # every data chunk comes first
            joined = [s for c in chunks for s in load_d1.statements(c)]
            self.assertEqual(joined, list(load_d1.statements(out)))
            self.assertEqual("".join(c.read_text() for c in chunks).count("a;\nb; -- c"), 3000 // 7 + 1)
            for c in chunks:
                if c.name.endswith("-data.sql") and len(list(load_d1.statements(c))) > 1:
                    self.assertLessEqual(c.stat().st_size, 150_000)
            self.assertEqual([s.split(" (")[0] for s in load_d1.statements(chunks[-1])],
                             ["CREATE TABLE lakefront_load_info", "INSERT INTO lakefront_load_info"])
            # The chunks, run in order, give the same database as the whole file.
            whole, parts = sqlite3.connect(":memory:"), sqlite3.connect(":memory:")
            whole.executescript(out.read_text())
            for c in chunks:
                parts.executescript(c.read_text())
            query = "SELECT * FROM policy ORDER BY policy_id"
            self.assertEqual(parts.execute(query).fetchall(), whole.execute(query).fetchall())

    def test_serving_is_the_newest_complete_load(self):
        a = load_d1.Database("DB_A", "a", {"content_hash": "1", "source": "", "loaded_at": "2026-12-01 10:00:00"})
        b = load_d1.Database("DB_B", "b", {"content_hash": "2", "source": "", "loaded_at": "2026-12-02 10:00:00"})
        self.assertIs(load_d1.serving([a, b]), b)
        b.info = None
        self.assertIs(load_d1.serving([a, b]), a)
        a.info = None
        self.assertIsNone(load_d1.serving([a, b]))

    def test_sql_file_ends_with_its_content_hash(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "src.sqlite"
            con = sqlite3.connect(src)
            con.execute("CREATE TABLE policy (policy_id TEXT PRIMARY KEY, premium REAL)")
            con.execute("INSERT INTO policy VALUES ('P1', 10.5), ('P2', 3.0)")
            con.commit()
            con.close()
            out = Path(tmp) / "out.sql"
            counts, content_hash = build_d1_sql.write_sql(src, out, drop=True, source="v1 (it's a test)")
            self.assertEqual(counts, {"policy": 2})
            self.assertEqual(build_d1_sql.read_load_info(out), (content_hash, "v1 (it's a test)"))
            lines = out.read_text().splitlines()
            first = next(line for line in lines if not line.startswith("--"))
            self.assertEqual(first, "DROP TABLE IF EXISTS lakefront_load_info;")
            build_d1_sql.check(out, src, content_hash)
            # The same data gives the same hash, whatever the source is called.
            _, again = build_d1_sql.write_sql(src, out, drop=True, source="another name")
            self.assertEqual(again, content_hash)

    @staticmethod
    def policy_and_driver(tmp: str) -> Path:
        """A database in which policy names its insured driver and each driver names its policy."""
        src = Path(tmp) / "src.sqlite"
        con = sqlite3.connect(src)
        con.executescript("""
            CREATE TABLE policy (policy_id INTEGER PRIMARY KEY,
                                 named_insured_driver_id INTEGER REFERENCES driver (driver_id));
            CREATE TABLE driver (driver_id INTEGER PRIMARY KEY, policy_id INTEGER REFERENCES policy (policy_id));
            INSERT INTO policy VALUES (1, 2), (2, 3);
            INSERT INTO driver VALUES (1, 1), (2, 1), (3, 2);
        """)
        con.close()
        return src

    def test_sql_file_replaces_a_complete_load(self):
        # The file must load into a database that holds a complete load of it, with foreign keys checked as each
        # statement runs.
        with tempfile.TemporaryDirectory() as tmp:
            src = self.policy_and_driver(tmp)
            out = Path(tmp) / "out.sql"
            _, content_hash = build_d1_sql.write_sql(src, out, drop=True, source="test")
            build_d1_sql.check(out, src, content_hash)   # loads it, then runs its drops over that load

            db = sqlite3.connect(":memory:")
            db.execute("PRAGMA foreign_keys = ON")
            for _ in range(2):
                for statement in build_d1_sql.statements(out):
                    db.execute(statement)
                db.commit()
            self.assertEqual(db.execute("SELECT * FROM policy ORDER BY policy_id").fetchall(), [(1, 2), (2, 3)])
            self.assertEqual(db.execute("SELECT content_hash FROM lakefront_load_info").fetchall(),
                             [(content_hash,)])

    def test_deferred_column_is_filled_in_by_key(self):
        # Scanning the scratch table once per policy took 25 seconds for 43,368 policies.
        with tempfile.TemporaryDirectory() as tmp:
            src = self.policy_and_driver(tmp)
            out = Path(tmp) / "out.sql"
            build_d1_sql.write_sql(src, out, drop=True, source="test")
            db = sqlite3.connect(":memory:")
            db.execute("PRAGMA foreign_keys = ON")
            for statement in build_d1_sql.statements(out):
                if statement.startswith('UPDATE "policy" SET "named_insured_driver_id" = (SELECT'):
                    break
                db.execute(statement)
            else:
                self.fail("the file does not fill in policy.named_insured_driver_id")
            plan = [row[3] for row in db.execute("EXPLAIN QUERY PLAN " + statement)]
            self.assertFalse([step for step in plan if step.startswith("SCAN")], plan)

if __name__ == "__main__":
    unittest.main()
