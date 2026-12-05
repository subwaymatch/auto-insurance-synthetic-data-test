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
