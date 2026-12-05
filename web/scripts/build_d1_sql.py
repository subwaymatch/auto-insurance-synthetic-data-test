#!/usr/bin/env python3
"""Write the student data as one SQL file to load into Cloudflare D1.

    python3 generate.py --out output                          # or unzip a release's student CSV zip into output/
    python3 web/scripts/build_d1_sql.py --data output         # writes web/build/d1/lakefront.sql
    python3 web/scripts/build_d1_sql.py --sqlite chicago-auto-insurance-data-latest.sqlite   # or a release's database
    cd web && python3 scripts/load_d1.py --local              # loads it (see load_d1.py)

The file holds the same tables, types, keys and indexes as the SQLite release (it is built with the release's own
writer, scripts/release_formats.py, which checks every foreign key), written the way D1 imports data:

- no BEGIN/COMMIT or PRAGMA lines (D1 runs each statement in its own transaction and rejects them);
- every table created first, then filled parents first, and rows of the three tables that refer to themselves (employee
  supervisors, quote revisions and replaced vehicles) ordered so each row comes after the one it names, because D1
  checks foreign keys as each row arrives;
- rows in multi-row INSERTs kept under D1's 100 KB statement limit;
- indexes created after the rows, which is faster;
- by default, DROP TABLE statements first (children first), so loading the file replaces what the database held,
  after emptying the column that closes the loop between policy and driver, which would otherwise keep both
  from being dropped;
- the table lakefront_load_info dropped by the first statement and written by the last, with a hash of the data and
  the time the load finished. A database whose load is still running, or failed, has no such row, which is how the
  Worker tells a complete load from one in progress (workers/liveDb.ts).

Only the student tables are written. The answer key (output/answer_key/, every *_truth table and
unreported_claim) is never read: the website's SQL viewer cannot query what is not in D1.

With --check (the default), the file is also loaded into an in-memory SQLite database with foreign keys enforced,
the same rules D1 applies, and every table is compared with the database it was written from. Then the file's
DROP statements run again over that complete load, as they will at the next load into the same D1 database.
"""
from __future__ import annotations

import argparse
import hashlib
import re
import sqlite3
import sys
import tempfile
from graphlib import CycleError, TopologicalSorter
from pathlib import Path

WEB = Path(__file__).resolve().parent.parent
ROOT = WEB.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from autoins import schema  # noqa: E402

MAX_STATEMENT_BYTES = 90_000          # D1's limit is 100,000 bytes per statement
DEFAULT_OUT = WEB / "build" / "d1" / "lakefront.sql"
LOAD_INFO_TABLE = "lakefront_load_info"   # the API hides lakefront_load_* tables (workers/api.ts)
LOAD_INFO_RE = re.compile(r"INSERT INTO lakefront_load_info \(content_hash, source, loaded_at\) "
                          r"VALUES \('([0-9a-f]{64})', '((?:[^']|'')*)', datetime\('now'\)\);\s*$")


def is_answer_key(table: str) -> bool:
    return table.endswith("_truth") or table == "unreported_claim"


def student_tables(data: Path) -> dict[str, Path]:
    """The data tables: the CSV files directly in `data`, never answer_key/. A release zip's data_dictionary.csv
    describes the tables and is not one of them."""
    tables = {p.stem: p for p in sorted(data.glob("*.csv")) if p.stem != "data_dictionary"}
    leaked = sorted(t for t in tables if is_answer_key(t))
    if leaked:
        raise SystemExit(f"refusing to publish answer-key tables found in {data}: {leaked}")
    unknown = sorted(t for t in tables if t not in schema.PRIMARY_KEYS)
    if unknown:
        raise SystemExit(f"tables without keys in autoins/schema.py: {unknown}")
    if not tables:
        raise SystemExit(f"no CSV files in {data}")
    return tables


def table_order(tables: list[str]) -> tuple[list[str], list[tuple[str, str]]]:
    """Parents before children, and the references that must wait because two tables refer to each other.

    D1 checks each foreign key as a row arrives, so tables that refer to each other (policy names its insured
    driver; each driver belongs to a policy) cannot both go first. For each such loop, the reference from the
    table listed earlier in autoins/schema.py is deferred: its column is loaded empty and filled in at the end.
    Returns (table order, [(table, column) deferred])."""
    rank = {t: i for i, t in enumerate(schema.PRIMARY_KEYS)}
    deferred: list[tuple[str, str]] = []
    while True:
        graph = TopologicalSorter()
        for t in sorted(tables, key=rank.get):
            graph.add(t, *sorted({ref for c, (ref, _) in schema.FOREIGN_KEYS.get(t, {}).items()
                                  if ref != t and ref in tables and (t, c) not in deferred}, key=rank.get))
        try:
            return list(graph.static_order()), deferred
        except CycleError as e:
            cycle = e.args[1]                       # [a, b, ..., a]: each refers to the next
            src = min(cycle[:-1], key=rank.get)
            dst = cycle[cycle.index(src) + 1]
            cols = [c for c, (ref, _) in schema.FOREIGN_KEYS[src].items() if ref == dst and (src, c) not in deferred]
            deferred += [(src, c) for c in cols]


def quote_ident(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def literal(value) -> str:
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if value != value or value in (float("inf"), float("-inf")):
            raise ValueError(f"cannot write {value!r} to SQL")
        text = repr(value)
        return text if any(c in text for c in ".eE") else text + ".0"
    if isinstance(value, bytes):
        return "X'" + value.hex() + "'"
    return "'" + str(value).replace("'", "''") + "'"


def self_reference_order(rows: list[tuple], columns: list[str], table: str) -> list[tuple]:
    """Rows of a table that refers to itself, ordered so each comes after the row it names."""
    refs = [(columns.index(c), columns.index(rc)) for c, (rt, rc) in schema.FOREIGN_KEYS.get(table, {}).items()
            if rt == table]
    if not refs:
        return rows
    (fk_i, key_i), = refs        # one self-reference per table
    done, ordered, pending = set(), [], rows
    while pending:
        later = []
        for r in pending:
            # A row may name itself (a first quote is its own original); SQLite checks after the row is in.
            if r[fk_i] is None or r[fk_i] == r[key_i] or r[fk_i] in done:
                ordered.append(r)
                done.add(r[key_i])
            else:
                later.append(r)
        if len(later) == len(pending):
            raise ValueError(f"{table}: rows refer to each other in a loop or to rows that do not exist")
        pending = later
    return ordered


class HashingWriter:
    """Writes to a file and hashes what it writes."""

    def __init__(self, fh):
        self.fh = fh
        self.hash = hashlib.sha256()

    def write(self, text: str) -> None:
        self.hash.update(text.encode("utf-8"))
        self.fh.write(text)


def read_load_info(sql_file: Path) -> tuple[str, str]:
    """(content hash, source) from the last statement of a file written by write_sql."""
    with sql_file.open("rb") as fh:
        fh.seek(max(0, sql_file.stat().st_size - 8192))
        tail = fh.read().decode("utf-8", errors="replace")
    m = LOAD_INFO_RE.search(tail)
    if not m:
        raise SystemExit(f"{sql_file} does not end with the {LOAD_INFO_TABLE} row; rebuild it with build_d1_sql.py")
    return m.group(1), m.group(2).replace("''", "'")


def write_sql(db: Path, out: Path, drop: bool, source: str) -> tuple[dict[str, int], str]:
    """Writes the SQL file; returns the rows per table and the content hash (of every statement but the
    lakefront_load_info ones)."""
    con = sqlite3.connect(db)
    names = [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name")]
    leaked = [n for n in names if is_answer_key(n)]
    if leaked:
        raise SystemExit(f"refusing to publish answer-key tables: {leaked}")
    order, deferred = table_order(names)
    ddl = dict(con.execute("SELECT name, sql FROM sqlite_master WHERE type = 'table'"))
    indexes = con.execute("SELECT tbl_name, sql FROM sqlite_master WHERE type = 'index' AND sql IS NOT NULL "
                          "ORDER BY tbl_name, name").fetchall()
    counts = {}
    # (table, key column, its declared type, deferred column, [(key, value)])
    fixups: list[tuple[str, str, str, str, list[tuple]]] = []
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", encoding="utf-8", newline="\n") as raw:
        raw.write("-- Lakefront student data for Cloudflare D1, written by web/scripts/build_d1_sql.py.\n"
                  "-- The answer key is not in this file.\n")
        # First: until the last statement writes it again, this database holds no complete load.
        raw.write(f"DROP TABLE IF EXISTS {LOAD_INFO_TABLE};\n")
        fh = HashingWriter(raw)
        if drop:
            fh.write(f"DROP TABLE IF EXISTS {FIXUP_TABLE};\n")
            # A deferred column closes a loop (policy names its insured driver, each driver its policy). In a
            # database holding a complete load, neither table could be dropped while the other's rows name it,
            # since D1 checks foreign keys as each statement runs: so empty that column first. CREATE TABLE IF NOT
            # EXISTS lets the UPDATE run in an empty database; the table is dropped just below.
            for t, c in deferred:
                fh.write(f"CREATE TABLE IF NOT EXISTS {quote_ident(t)} ({quote_ident(c)});\n")
                fh.write(f"UPDATE {quote_ident(t)} SET {quote_ident(c)} = NULL;\n")
            for t in reversed(order):
                fh.write(f"DROP TABLE IF EXISTS {quote_ident(t)};\n")
        # Every table first: SQLite will not insert into a table whose foreign keys name a missing table.
        for t in order:
            fh.write(ddl[t] + ";\n")
        for t in order:
            info = con.execute(f"PRAGMA table_info({quote_ident(t)})").fetchall()
            columns = [r[1] for r in info]
            rows = con.execute(f"SELECT * FROM {quote_ident(t)} ORDER BY rowid").fetchall()
            rows = self_reference_order(rows, columns, t)
            counts[t] = len(rows)
            later = [columns.index(c) for tt, c in deferred if tt == t]
            if later:
                key_i = columns.index(schema.PRIMARY_KEYS[t])
                for i in later:
                    fixups.append((t, columns[key_i], info[key_i][2], columns[i],
                                   [(r[key_i], r[i]) for r in rows if r[i] is not None]))
                rows = [tuple(None if j in later else v for j, v in enumerate(r)) for r in rows]
            write_inserts(fh, quote_ident(t), rows)
        for t, key, key_type, col, pairs in fixups:
            # Fill the deferred column once the rows it names exist: one UPDATE through a scratch table. Its key
            # has the type of the table's key, so the UPDATE looks each row up by key. Without the type, SQLite
            # cannot use the key's index to compare it with an INTEGER column and scans the scratch table once
            # per row: 43,368 times for policy, 25 seconds in SQLite, near D1's 30-second limit on a query.
            fh.write(f"CREATE TABLE {FIXUP_TABLE} (k {key_type} PRIMARY KEY, v);\n")
            write_inserts(fh, FIXUP_TABLE, pairs)
            fh.write(f"UPDATE {quote_ident(t)} SET {quote_ident(col)} = (SELECT v FROM {FIXUP_TABLE} "
                     f"WHERE k = {quote_ident(t)}.{quote_ident(key)}) "
                     f"WHERE {quote_ident(key)} IN (SELECT k FROM {FIXUP_TABLE});\n")
            fh.write(f"DROP TABLE {FIXUP_TABLE};\n")
        for _, sql in indexes:
            fh.write(sql + ";\n")
        content_hash = fh.hash.hexdigest()
        # Last: the load is complete. loaded_at is the time D1 runs this statement.
        raw.write(f"CREATE TABLE {LOAD_INFO_TABLE} (content_hash TEXT NOT NULL, source TEXT NOT NULL, "
                  f"loaded_at TEXT NOT NULL);\n")
        raw.write(f"INSERT INTO {LOAD_INFO_TABLE} (content_hash, source, loaded_at) "
                  f"VALUES ({literal(content_hash)}, {literal(source)}, datetime('now'));\n")
    con.close()
    return counts, content_hash


FIXUP_TABLE = "lakefront_load_fixup"


def write_inserts(fh, table_sql: str, rows: list[tuple]) -> None:
    """Rows as multi-row INSERT statements, each under D1's statement limit."""
    head = f"INSERT INTO {table_sql} VALUES\n"
    batch, size = [], len(head)
    for r in rows:
        text = "(" + ",".join(literal(v) for v in r) + ")"
        n = len(text.encode("utf-8")) + 2
        if batch and size + n > MAX_STATEMENT_BYTES:
            fh.write(head + ",\n".join(batch) + ";\n")
            batch, size = [], len(head)
        if len(head) + n > MAX_STATEMENT_BYTES:
            raise ValueError(f"{table_sql}: one row is longer than D1's statement limit")
        batch.append(text)
        size += n
    if batch:
        fh.write(head + ",\n".join(batch) + ";\n")


def table_digest(con: sqlite3.Connection, table: str) -> tuple[int, str]:
    """Row count and a hash of every value, rows in primary-key order."""
    h = hashlib.sha256()
    n = 0
    key = quote_ident(schema.PRIMARY_KEYS[table])
    for row in con.execute(f"SELECT * FROM {quote_ident(table)} ORDER BY {key}"):
        h.update(repr(row).encode())
        n += 1
    return n, h.hexdigest()


def statements(sql_file: Path):
    """The file's statements, in order and as written; comment lines between statements are left out."""
    lines: list[str] = []
    with sql_file.open(encoding="utf-8", newline="") as fh:
        for line in fh:
            if not lines and (line.startswith("--") or not line.strip()):
                continue
            lines.append(line)
            # A line ending in ";" can be inside a string value: only a complete statement ends one.
            if line.rstrip().endswith(";"):
                text = "".join(lines)
                if sqlite3.complete_statement(text):
                    yield text if text.endswith("\n") else text + "\n"
                    lines = []
    if "".join(lines).strip():
        raise SystemExit(f"{sql_file} ends in the middle of a statement")


def check(sql_file: Path, source: Path, content_hash: str) -> None:
    """Load the file statement by statement with foreign keys enforced, as D1 does, and compare every table with
    the database it was written from."""
    con = sqlite3.connect(":memory:")
    con.execute("PRAGMA foreign_keys = ON")
    for text in statements(sql_file):
        if len(text.encode("utf-8")) > 100_000:
            raise SystemExit(f"a statement is longer than D1's 100,000-byte limit: {text[:80]}...")
        con.execute(text)
    con.commit()
    if con.execute("PRAGMA foreign_key_check").fetchall():
        raise SystemExit("foreign keys do not resolve after loading")
    info = con.execute(f"SELECT content_hash FROM {LOAD_INFO_TABLE}").fetchall()
    if info != [(content_hash,)]:
        raise SystemExit(f"{LOAD_INFO_TABLE} does not hold this file's content hash: {info}")
    names = sorted(r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
                   if r[0] != LOAD_INFO_TABLE)
    if any(is_answer_key(n) for n in names):
        raise SystemExit("an answer-key table is in the loaded database")
    src = sqlite3.connect(source)
    expected = sorted(r[0] for r in src.execute("SELECT name FROM sqlite_master WHERE type = 'table'"))
    if names != expected:
        raise SystemExit(f"tables differ after loading: {sorted(set(names) ^ set(expected))}")
    wrong = [t for t in names if table_digest(con, t) != table_digest(src, t)]
    if wrong:
        raise SystemExit(f"tables whose contents differ after loading: {wrong}")
    src.close()
    # The next load into this database starts with the same statements, up to the first CREATE TABLE: they must
    # clear a complete load, with foreign keys checked as each one runs.
    drops = 0
    for text in statements(sql_file):
        if text.startswith("CREATE TABLE ") and not text.startswith("CREATE TABLE IF NOT EXISTS "):
            break
        try:
            con.execute(text)
        except sqlite3.Error as e:
            raise SystemExit(f"loading the file again would fail at {text.strip()[:80]}: {e}") from None
        drops += text.startswith('DROP TABLE IF EXISTS "')
    con.commit()
    left = [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'table'")]
    if drops and left:
        raise SystemExit(f"loading the file again would leave these tables in place: {left}")
    con.close()


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--data", type=Path, help="folder of CSV files written by generate.py (answer_key/ is ignored)")
    src.add_argument("--sqlite", type=Path, help="the student database from a release's SQLite zip")
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    ap.add_argument("--no-drop", action="store_true", help="do not start with DROP TABLE statements")
    ap.add_argument("--no-check", action="store_true", help="skip loading the file into SQLite to check it")
    ap.add_argument("--source", help="where the data came from, kept in lakefront_load_info "
                                     "(default: the --data folder or --sqlite file's name)")
    args = ap.parse_args()
    source = args.source or (args.data or args.sqlite).resolve().name

    with tempfile.TemporaryDirectory() as tmp:
        if args.data:
            from release_formats import write_sqlite   # noqa: E402  (needs pandas, like generate.py)
            db = Path(tmp) / "lakefront.sqlite"
            tables = student_tables(args.data)
            print(f"building a SQLite database from {len(tables)} tables in {args.data} ...")
            write_sqlite(tables, db)
        else:
            db = args.sqlite
        counts, content_hash = write_sql(db, args.out, drop=not args.no_drop, source=source)
        size = args.out.stat().st_size
        print(f"wrote {len(counts)} tables, {sum(counts.values()):,} rows, to {args.out} ({size / 1e6:,.0f} MB)")
        print(f"content hash {content_hash}, source {source!r}")
        if read_load_info(args.out) != (content_hash, source):
            raise SystemExit("the file's last statement does not read back")
        if not args.no_check:
            check(args.out, db, content_hash)
            print("checked: the file loads into SQLite with foreign keys enforced, every table matches, "
                  "and loading it again would replace it")


if __name__ == "__main__":
    main()
