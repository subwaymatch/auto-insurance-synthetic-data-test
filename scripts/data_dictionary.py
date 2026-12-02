#!/usr/bin/env python3
"""The data dictionary shipped in each release zip: every table and column of the zip, described.

    python scripts/data_dictionary.py --data output --out data_dictionary.csv               # the data tables
    python scripts/data_dictionary.py --data output/answer_key --out answer_key_dictionary.csv

One CSV file, one row per table and then one per column, in table order (alphabetical) and column order:

  table        the table (the file name without .csv)
  column       the column; blank on the table's own row
  data_type    integer, decimal, date (YYYY-MM-DD), Y/N or text, as the CSV writes the column (the SQLite and
               Parquet releases type it the same way); blank on the table's row
  key          primary key, and the table and column a foreign key refers to
  rows         the table's rows (on its own row)
  description  on the table's row, what one row is (its grain) and what the table holds; on a column's row, what the
               column means

The descriptions are the website's (site/dictionary/*.toml, written by hand), so the two never differ. It fails if a
table or column has no description, so a release never ships an undocumented field.
"""
from __future__ import annotations

import argparse
import csv
import io
import sys
import tomllib
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from autoins import schema  # noqa: E402
from release_formats import _column_types, is_date_column, read_table  # noqa: E402

COLUMNS = ["table", "column", "data_type", "key", "rows", "description"]
# files in a zip that are not tables, described here (the answer key's rating plan)
FILES = {"rating_plan.json": "The whole rating plan, as JSON: annual base rates by coverage (base_rates_annual), the "
         "rating factors' relativities charged (relativities), before the distortions planted in them "
         "(relativities_before_distortion, planted_distortions) and as the simulated experience would justify them "
         "(relativities_indicated), the filed discounts and surcharges (filed_discounts), loads charged as a share of "
         "other premiums (percentage_loads) and the rate changes with their effective dates (rate_changes)."}


def descriptions() -> dict[str, dict]:
    """Each table's description from site/dictionary/*.toml: {table: {"grain", "summary", "columns": {...}}}."""
    out: dict[str, dict] = {}
    for path in sorted((ROOT / "site" / "dictionary").glob("*.toml")):
        with path.open("rb") as fh:
            out.update(tomllib.load(fh))
    return out


def _clean(text: str) -> str:
    return " ".join(str(text).split())


def _type(name: str, kind: str, s: pd.Series) -> str:
    if is_date_column(name):
        return "date (YYYY-MM-DD)"
    if kind == "INTEGER":
        return "integer"
    if kind == "REAL":
        return "decimal"
    values = set(s.dropna().astype(str).unique())
    return "Y/N" if values and values <= {"Y", "N"} else "text"


def rows(tables: dict[str, Path], files: list[str] = ()) -> list[dict]:
    """The dictionary's rows for `tables` (table name -> CSV file), and for the other `files` in the zip."""
    described = descriptions()
    missing, out = [], []
    for name in sorted(tables):
        df = read_table(tables[name])
        spec = described.get(name)
        if spec is None:
            missing.append(f"{name}: no description in site/dictionary/")
            continue
        docs = spec.get("columns", {})
        missing += [f"{name}.{c}: no description" for c in df.columns if not _clean(docs.get(c, ""))]
        pk, fks = schema.PRIMARY_KEYS.get(name), schema.FOREIGN_KEYS.get(name, {})
        grain = _clean(spec.get("grain", ""))
        out.append({"table": name, "column": "", "data_type": "", "key": f"primary key {pk}" if pk else "",
                    "rows": len(df), "description": (f"One row per {grain[0].lower() + grain[1:]}. " if grain else "")
                    + _clean(spec.get("summary", ""))})
        kinds = _column_types(tables[name], df)
        for c in df.columns:
            key = []
            if c == pk:
                key.append("primary key")
            if c in fks:
                key.append(f"foreign key to {fks[c][0]}.{fks[c][1]}")
            out.append({"table": name, "column": c, "data_type": _type(c, kinds[c], df[c]), "key": "; ".join(key),
                        "rows": "", "description": _clean(docs.get(c, ""))})
    for f in files:
        out.append({"table": f, "column": "", "data_type": "", "key": "", "rows": "", "description": FILES[f]})
    if missing:
        raise SystemExit("the data dictionary is missing descriptions:\n  " + "\n  ".join(missing))
    return out


def csv_bytes(tables: dict[str, Path], files: list[str] = ()) -> bytes:
    """The dictionary as a CSV file (UTF-8)."""
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=COLUMNS, lineterminator="\n")
    w.writeheader()
    w.writerows(rows(tables, files))
    return buf.getvalue().encode("utf-8")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--data", type=Path, required=True, help="a folder of CSV tables written by generate.py")
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args()
    a.out.write_bytes(csv_bytes({f.stem: f for f in sorted(a.data.glob("*.csv"))},
                                [f.name for f in sorted(a.data.iterdir()) if f.name in FILES]))


if __name__ == "__main__":
    main()
