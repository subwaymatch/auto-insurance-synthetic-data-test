"""Tests for load_d1.py and the SQL file's last statement (python3 -m unittest discover -s scripts)."""
from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path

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


if __name__ == "__main__":
    unittest.main()
