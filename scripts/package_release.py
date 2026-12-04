#!/usr/bin/env python3
"""Package a generated dataset into release files.

    python scripts/package_release.py --data output --tag v1.0.0 --validation report.txt --dist dist --formats csv

Writes to --dist, for each format in --formats (csv, sqlite, parquet; see scripts/release_formats.py; default csv):
  chicago-auto-insurance-data-<tag>-<format>.<ext>        the tables (for students)
  chicago-auto-insurance-answer-key-<tag>-<format>.<ext>  the answer key's tables (for instructors)
and once per release:
  validation-report-<tag>.txt                             output of validate.py
  SHA256SUMS.txt
  release_notes.md                                        body for the GitHub release (not uploaded as a file)

Each zip holds its tables and nothing else but data_dictionary.csv, the description of every table and column in it
(scripts/data_dictionary.py). What the analysis does not need stays out: the documentation is in the repository, which
the release notes link to; the run summary (the notes give its seed, dates and row counts) and the answer key's
rating_plan.json are in the output generate.py writes. Assets use fixed timestamps and order, so the same data always
gives the same bytes.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import data_dictionary  # noqa: E402
from release_formats import FORMATS, Bundle  # noqa: E402

# where the documentation lives: the repository the release is built from, at the commit it was built from
REPO_URL = "https://github.com/" + os.environ.get("GITHUB_REPOSITORY", "subwaymatch/auto-insurance-synthetic-data-test")
DICTIONARY = "data_dictionary.csv"
# who an excluded driver is, for the release notes
EXCLUDED = ("An excluded driver is a household member the policyholder has excluded from the policy by name, as Illinois "
            "allows (most often a teenager or an adult with a poor driving record), to keep the premium down: listed on "
            "the policy, but not rated, and not covered when driving (a claim with them at the wheel is denied).")


def population(data: Path, summary: dict) -> dict:
    """Who the data covers: the drivers listed on a policy at any time from the start date to the valuation date, and
    the policies in force on the valuation date (a term covering it: policy.policy_status turns to Non-Renewed on the
    notice, before the term it ends has run out) with the drivers then on them. Excluded drivers (listed by name and not
    covered) are counted apart."""
    import pandas as pd
    start, end = summary["start"], summary["valuation"]
    term = pd.read_csv(data / "policy_term.csv", usecols=["policy_id", "effective_date", "expiration_date", "cancel_date"],
                       dtype=str, keep_default_na=False, na_values=[""])
    drv = pd.read_csv(data / "driver.csv", usecols=["policy_id", "driver_status", "added_date", "removed_date"])
    removed = drv["removed_date"].fillna("9999-12-31")
    listed = drv[(drv["added_date"] <= end) & (removed >= start)]
    until = term["cancel_date"].fillna(term["expiration_date"])
    live = set(term.loc[(term["effective_date"] <= end) & (until > end), "policy_id"].astype(int))
    on = drv[drv["policy_id"].isin(live) & (drv["added_date"] <= end) & (removed > end)]
    excluded = lambda d: int((d["driver_status"] == "Excluded").sum())
    return {"drivers": len(listed), "drivers_excluded": excluded(listed), "policies_in_force": len(live),
            "drivers_in_force": len(on), "drivers_in_force_excluded": excluded(on)}


def notes(tag: str, summary: dict, report: str, assets: dict[str, int], source: str = "", people: dict = None) -> str:
    lr = re.findall(r"^\s+(\d{4}): .*?loss ratio\s+([\d.]+%)", report, flags=re.M)
    freq = re.findall(r"^\s+(BI|PD|COLL|COMP)\s+[\d,]+\s+([\d.]+)\s+([\d,]+)\s", report, flags=re.M)
    size = re.search(r"([\d,]+) earned car-years, \$([\d,]+) earned premium, ([\d,]+) claims", report)
    passed = "ALL CHECKS PASSED" in report
    out = [f"Chicago-area auto insurance dataset, {tag}.", "",
           "| Setting | Value |", "|---|---|",
           f"| Seed | `{summary['seed']}` |", f"| Period | {summary['start']} to {summary['valuation']} |",
           f"| Policies in the period | {summary['policies']:,} (each counted once, however often renewed) |"]
    if people:
        split = lambda n, x: f" ({n - x:,} rated, {x:,} excluded\u00b9)" if x else ""
        out += [f"| Drivers in the period | {people['drivers']:,}{split(people['drivers'], people['drivers_excluded'])} |",
                f"| Policies in force on {summary['valuation']} | {people['policies_in_force']:,} |",
                f"| Drivers on them on {summary['valuation']} | {people['drivers_in_force']:,}"
                f"{split(people['drivers_in_force'], people['drivers_in_force_excluded'])} |"]
    if source:
        out.append(f"| Built from commit | `{source[:12]}` |")
    if size:
        out += [f"| Earned car-years | {size.group(1)} |", f"| Earned premium | ${size.group(2)} |",
                f"| Claims | {size.group(3)} |"]
    if people and people["drivers_excluded"]:
        out += ["", "\u00b9 " + EXCLUDED]
    ref = source or "main"
    out += ["", f"**Validation:** {'all checks passed' if passed else 'SOME CHECKS FAILED, see the validation report'}.", "",
            f"Each zip holds the tables and `{DICTIONARY}`, which describes every table and column in it. The "
            "documentation is in the repository: the "
            f"[README]({REPO_URL}/blob/{ref}/README.md), the [changelog]({REPO_URL}/blob/{ref}/CHANGELOG.md) and "
            f"[docs/limitations.md]({REPO_URL}/blob/{ref}/docs/limitations.md), which should be read before drawing "
            "conclusions from the data.", ""]
    if lr:
        out += ["Loss ratio by accident year (valued at the valuation date: the latest years are not yet fully reported or settled):", "",
                "| " + " | ".join(y for y, _ in lr) + " |", "|" + "---|" * len(lr), "| " + " | ".join(v for _, v in lr) + " |", ""]
    if freq:
        out += ["| Coverage | Claims per 100 car-years | Average paid claim |", "|---|---|---|"]
        out += [f"| {c} | {f} | ${s} |" for c, f, s in freq] + [""]
    out += ["## Files", "", "| File | Contents | Size |", "|---|---|---|"]
    desc = {"-answer-key-": "Truth behind the data, with its data dictionary. Instructors only.",
            "-data-": "The tables and their data dictionary. Give this one to students.",
            "validation": "Full output of `validate.py`.", "SHA256SUMS": "Checksums for the files above."}
    for name, n in assets.items():
        key = next(k for k in desc if k in name)
        fmt = next((f" ({fn.label})" for f, fn in FORMATS.items() if f"-{f}." in name), "")
        if key == "-answer-key-" and "-sqlite." in name:
            fmt += " The database also holds every data table, linked to the answer key."
        human = f"{n / 1e6:.1f} MB" if n >= 1e5 else f"{n / 1e3:.0f} KB" if n >= 1e3 else f"{n} bytes"
        out.append(f"| `{name}` | {desc[key]}{fmt} | {human} |")
    out += ["", "Rows per table:", "", "| Table | Rows |", "|---|---|"]
    out += [f"| `{k}` | {v:,} |" for k, v in summary["rows"].items()]
    out += ["", f"Regenerate locally with `python generate.py --seed {summary['seed']} --policies {summary['policies']} "
                f"--start {summary['start']} --valuation {summary['valuation']}`."]
    return "\n".join(out) + "\n"


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--data", type=Path, required=True, help="folder written by generate.py")
    ap.add_argument("--tag", required=True)
    ap.add_argument("--validation", type=Path, required=True, help="saved output of validate.py")
    ap.add_argument("--dist", type=Path, default=Path("dist"))
    ap.add_argument("--formats", default="csv", help=f"comma-separated, from: {', '.join(FORMATS)}")
    ap.add_argument("--source", default="", help="commit the data was built from, shown in the release notes")
    a = ap.parse_args()
    formats = [f.strip() for f in a.formats.split(",") if f.strip()]
    unknown = [f for f in formats if f not in FORMATS]
    if unknown or not formats:
        sys.exit(f"unknown or missing format(s) {unknown}; available: {', '.join(FORMATS)}")
    if a.dist.exists():
        shutil.rmtree(a.dist)
    a.dist.mkdir(parents=True)

    key_dir = a.data / "answer_key"
    data_tables = {f.stem: f for f in sorted(a.data.glob("*.csv"))}
    key_tables = {f.stem: f for f in sorted(key_dir.glob("*.csv"))}
    made = []
    with tempfile.TemporaryDirectory() as tmp:
        # each zip's data dictionary describes the tables in it: the answer key's, and in a format that also holds the
        # data tables (the SQLite answer key), those too
        def dictionary(name: str, tables: dict) -> Path:
            path = Path(tmp) / name
            if not path.exists():
                path.write_bytes(data_dictionary.csv_bytes(tables))
            return path
        data_dict = dictionary("data.csv", data_tables)
        for fmt in formats:
            linked = getattr(FORMATS[fmt], "links", False)
            key_dict = dictionary("key-linked.csv" if linked else "key.csv", {**(data_tables if linked else {}), **key_tables})
            made.append(FORMATS[fmt](Bundle(f"chicago-auto-insurance-data-{a.tag}-{fmt}", data_tables,
                                            [(data_dict, DICTIONARY)]), a.dist))
            made.append(FORMATS[fmt](Bundle(f"chicago-auto-insurance-answer-key-{a.tag}-{fmt}", key_tables,
                                            [(key_dict, DICTIONARY)], linked=data_tables), a.dist))
    report = a.dist / f"validation-report-{a.tag}.txt"
    shutil.copyfile(a.validation, report)
    made.append(report)

    sums = a.dist / "SHA256SUMS.txt"
    sums.write_text("".join(f"{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.name}\n" for p in made))
    assets = {p.name: p.stat().st_size for p in made + [sums]}
    summary = json.loads((a.data / "run_summary.json").read_text())
    (a.dist / "release_notes.md").write_text(notes(a.tag, summary, a.validation.read_text(), assets, a.source,
                                                   population(a.data, summary)))
    for name, n in assets.items():
        print(f"{name:55s}{n:>12,}")


if __name__ == "__main__":
    main()
