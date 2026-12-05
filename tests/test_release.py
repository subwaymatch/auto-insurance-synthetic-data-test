"""The release files: each zip holds its tables and a data dictionary describing every table and column in it, and
nothing else (no documentation, run summary or rating plan); nothing in a release calls the data synthetic.

Run with:  python -m unittest discover -s tests"""
from __future__ import annotations

import csv
import io
import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))
import data_dictionary  # noqa: E402
from autoins import schema  # noqa: E402

SAMPLES = ROOT / "samples" / "data"


def read_dictionary(data: bytes) -> list[dict]:
    return list(csv.DictReader(io.StringIO(data.decode("utf-8"))))


class DataDictionaryTest(unittest.TestCase):
    """scripts/data_dictionary.py on the committed samples (the tables' first rows, every column)."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.tables = {f.stem: f for f in sorted(SAMPLES.glob("*.csv"))}
        cls.rows = read_dictionary(data_dictionary.csv_bytes(cls.tables))

    def test_every_table_and_column_is_described_once_in_order(self) -> None:
        self.assertEqual(list(self.rows[0]), data_dictionary.COLUMNS)
        tables = [r["table"] for r in self.rows if not r["column"]]
        self.assertEqual(tables, sorted(self.tables))
        for name, path in self.tables.items():
            with path.open(newline="") as fh:
                header = next(csv.reader(fh))
            cols = [r for r in self.rows if r["table"] == name and r["column"]]
            self.assertEqual([r["column"] for r in cols], header, name)
            self.assertTrue(all(r["description"] for r in cols), name)

    def test_types_and_keys(self) -> None:
        col = {(r["table"], r["column"]): r for r in self.rows if r["column"]}
        self.assertEqual(col[("policy", "policy_id")]["key"], "primary key")
        self.assertEqual(col[("claim", "policy_term_id")]["key"], "foreign key to policy_term.policy_term_id")
        self.assertEqual(col[("claim", "loss_date")]["data_type"], "date (YYYY-MM-DD)")
        self.assertEqual(col[("claim", "at_fault")]["data_type"], "Y/N")
        self.assertEqual(col[("location", "zip_code")]["data_type"], "text")               # a ZIP code stays text
        self.assertEqual(col[("exposure", "total_premium")]["data_type"], "decimal")
        self.assertEqual(col[("policy", "policy_id")]["data_type"], "integer")
        table = {r["table"]: r for r in self.rows if not r["column"]}
        self.assertTrue(table["claim"]["description"].startswith("One row per "))
        self.assertEqual(table["claim"]["key"], f"primary key {schema.PRIMARY_KEYS['claim']}")
        self.assertEqual(int(table["claim"]["rows"]), 100)                                 # (the sample's rows)

    def test_an_undescribed_column_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "claim.csv"
            text = (SAMPLES / "claim.csv").read_text().splitlines()
            bad.write_text("\n".join([text[0] + ",mystery"] + [line + ",1" for line in text[1:]]) + "\n")
            with self.assertRaises(SystemExit) as e:
                data_dictionary.csv_bytes({"claim": bad})
            self.assertIn("claim.mystery: no description", str(e.exception))


class PackageTest(unittest.TestCase):
    """scripts/package_release.py on a copy of the samples, in the CSV format (the samples are each table's first rows,
    so their keys do not all resolve, as the SQLite format requires)."""

    def test_each_zip_holds_its_tables_and_a_dictionary(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            data, dist = Path(tmp) / "output", Path(tmp) / "dist"
            shutil.copytree(SAMPLES, data)
            (data / "answer_key" / "rating_plan.json").write_text("{}\n")
            summary = {"seed": 1, "policies": 100, "start": "2022-01-01", "valuation": "2026-12-31",
                       "rows": {f.stem: 100 for f in data.glob("*.csv")}}
            (data / "run_summary.json").write_text(json.dumps(summary))
            report = Path(tmp) / "report.txt"
            report.write_text("ALL CHECKS PASSED\n")
            subprocess.run([sys.executable, str(ROOT / "scripts" / "package_release.py"), "--data", str(data), "--tag", "v0",
                            "--validation", str(report), "--dist", str(dist), "--formats", "csv"],
                           check=True, capture_output=True)
            tables = sorted(f.name for f in SAMPLES.glob("*.csv"))
            key_tables = sorted(f.name for f in (SAMPLES / "answer_key").glob("*.csv"))
            with zipfile.ZipFile(dist / "chicago-auto-insurance-data-v0-csv.zip") as z:
                self.assertEqual(sorted(z.namelist()), sorted(tables + ["data_dictionary.csv"]))
                described = {r["table"] for r in read_dictionary(z.read("data_dictionary.csv"))}
                self.assertEqual(described, {t[:-4] for t in tables})
            with zipfile.ZipFile(dist / "chicago-auto-insurance-answer-key-v0-csv.zip") as z:
                self.assertEqual(sorted(z.namelist()), sorted(key_tables + ["data_dictionary.csv"]))
                described = {r["table"] for r in read_dictionary(z.read("data_dictionary.csv"))}
                self.assertEqual(described, {t[:-4] for t in key_tables})
            self.assertEqual(sorted(p.name for p in dist.iterdir()),
                             ["SHA256SUMS.txt", "chicago-auto-insurance-answer-key-v0-csv.zip",
                              "chicago-auto-insurance-data-v0-csv.zip", "release_notes.md", "validation-report-v0.txt"])
            notes = (dist / "release_notes.md").read_text()
            self.assertIn("`data_dictionary.csv`", notes)
            # (links are left out: they carry the repository's name, which had the word before the rename)
            self.assertNotIn("synthetic", re.sub(r"https://github\.com/[^)\s]+", "", notes).lower())
            for z in dist.glob("*.zip"):
                with zipfile.ZipFile(z) as f:
                    self.assertNotIn(b"synthetic", f.read("data_dictionary.csv").lower(), z.name)


if __name__ == "__main__":
    unittest.main()
