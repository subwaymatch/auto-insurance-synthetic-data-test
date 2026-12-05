#!/usr/bin/env python3
"""Load the SQL file from build_d1_sql.py into whichever D1 database the site is not serving.

    python3 scripts/load_d1.py --remote          # the databases on Cloudflare (needs `wrangler login` or a token)
    python3 scripts/load_d1.py --local           # the local ones `npm run dev` uses

The Worker binds two databases (wrangler.jsonc) and reads the one holding the newest complete load
(workers/liveDb.ts). Each load ends by writing lakefront_load_info with a hash of the data and the time it finished,
so this script:

1. creates either database if it does not exist yet (remote only);
2. reads lakefront_load_info from both, and stops if any read fails (it never guesses which one is serving);
3. does nothing if the serving database already holds this data (same content hash), unless --force;
4. otherwise loads the file into the other database. If that one already holds this data from an earlier load, it
   only marks it as loaded now, which switches the site back to it at once;
5. reads lakefront_load_info again and checks the hash: the site switches over within 30 seconds.

The file is loaded as a series of imports (`wrangler d1 execute --file`), not one, so each stays well within D1's
limits (D1 reset the database during a single 530 MB import for using too much CPU) and the log shows progress. It
is split at statement boundaries into chunks of table data of about 50 MB, chunks of a few CREATE INDEX statements,
and a last chunk that writes lakefront_load_info. A chunk that fails is tried once more, in case the error was a
passing one; if it fails again (as it does when the first try left some of its rows in place), the load stops. A
load that fails part way leaves no lakefront_load_info row, so the site keeps reading the other database, and the
next load starts again from the first chunk, which drops every table.
Before loading, the script waits until the serving database has served for at least a minute, so no Worker still
reads the one it is about to empty (each Worker keeps its choice for 30 seconds).
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from build_d1_sql import DEFAULT_OUT, LOAD_INFO_TABLE, literal, read_load_info, statements

WEB = Path(__file__).resolve().parent.parent
SETTLE_SECONDS = 60       # twice the Worker's LIVE_TTL_MS (workers/liveDb.ts)
CHUNK_BYTES = 50_000_000  # table data per import
INDEXES_PER_CHUNK = 10    # CREATE INDEX statements per import


@dataclass
class Database:
    binding: str
    name: str
    info: dict | None = None      # lakefront_load_info's row: content_hash, source, loaded_at


def strip_jsonc(text: str) -> str:
    """JSON from JSONC: comments removed, strings left alone."""
    out, i, n = [], 0, len(text)
    while i < n:
        c = text[i]
        if c == '"':
            j = i + 1
            while j < n and text[j] != '"':
                j += 2 if text[j] == "\\" else 1
            out.append(text[i:j + 1])
            i = j + 1
        elif text.startswith("//", i):
            i = text.find("\n", i)
            i = n if i < 0 else i
        elif text.startswith("/*", i):
            i = text.index("*/", i) + 2
        else:
            out.append(c)
            i += 1
    return "".join(out)


def databases() -> list[Database]:
    config = json.loads(strip_jsonc((WEB / "wrangler.jsonc").read_text()))
    found = [Database(d["binding"], d["database_name"]) for d in config.get("d1_databases", [])]
    if len(found) != 2:
        raise SystemExit(f"wrangler.jsonc should bind two D1 databases, not {len(found)}")
    return found


def wrangler(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["npx", "--no-install", "wrangler", *args], cwd=WEB, text=True, capture_output=True)


def ensure_remote(dbs: list[Database]) -> None:
    """Create a database that is missing. Deploys bind them by name and create them too; this covers a load that
    runs before the first deploy."""
    res = wrangler("d1", "list", "--json")
    if res.returncode != 0:
        raise SystemExit(f"could not list the D1 databases:\n{res.stdout}{res.stderr}")
    existing = {d["name"] for d in json.loads(res.stdout)}
    for db in dbs:
        if db.name not in existing:
            print(f"creating the D1 database {db.name} ...")
            res = wrangler("d1", "create", db.name, "--no-update-config")
            if res.returncode != 0:
                raise SystemExit(f"could not create {db.name}:\n{res.stdout}{res.stderr}")


def read_info(db: Database, where: str) -> dict | None:
    """lakefront_load_info's row, or None when the table is not there. Any other failure stops the script."""
    res = wrangler("d1", "execute", db.binding, where, "--json",
                   "--command", f"SELECT content_hash, source, loaded_at FROM {LOAD_INFO_TABLE}")
    try:
        out = json.loads(res.stdout)
    except json.JSONDecodeError:
        out = None
    if res.returncode == 0 and isinstance(out, list) and out and out[0].get("success"):
        rows = out[0].get("results") or []
        return rows[0] if rows else None
    if f"no such table: {LOAD_INFO_TABLE}" in error_text(out):
        return None
    raise SystemExit(f"could not read {LOAD_INFO_TABLE} from {db.name}:\n{res.stdout}{res.stderr}")


def error_text(out: object) -> str:
    """The error in `wrangler d1 execute --json` output, with its notes. Locally the SQLite error is the error's
    text; remotely the text says the API request failed and the SQLite error is in a note."""
    error = out.get("error") if isinstance(out, dict) else None
    if not isinstance(error, dict):
        return ""
    notes = error.get("notes") if isinstance(error.get("notes"), list) else []
    texts = [error.get("text")] + [n.get("text") for n in notes if isinstance(n, dict)]
    return "\n".join(t for t in texts if isinstance(t, str))


def serving(dbs: list[Database]) -> Database | None:
    """The database the Worker reads: the newest complete load (pickLive in workers/liveDb.ts)."""
    loaded = [db for db in dbs if db.info]
    return max(loaded, key=lambda db: db.info["loaded_at"]) if loaded else None


def age_seconds(loaded_at: str) -> float:
    t = datetime.strptime(loaded_at, "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
    return (datetime.now(timezone.utc) - t).total_seconds()


def statement_kind(statement: str) -> str:
    if statement.startswith(("CREATE INDEX", "CREATE UNIQUE INDEX")):
        return "index"
    if statement.startswith((f"CREATE TABLE {LOAD_INFO_TABLE} ", f"INSERT INTO {LOAD_INFO_TABLE} ")):
        return "finish"
    return "data"


def split_sql(sql_file: Path, out_dir: Path, chunk_bytes: int = CHUNK_BYTES,
              indexes_per_chunk: int = INDEXES_PER_CHUNK) -> list[Path]:
    """Write the file's statements to numbered chunk files in out_dir, each for one import. A chunk holds one kind
    of statement: table data (up to chunk_bytes, or one larger statement), a few CREATE INDEX statements, or the
    lakefront_load_info ones, which must come last."""
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True)
    chunks: list[Path] = []
    fh, kind, size, count = None, "", 0, 0
    try:
        for statement in statements(sql_file):
            k = statement_kind(statement)
            n = len(statement.encode("utf-8"))
            full = (k == "data" and size + n > chunk_bytes) or (k == "index" and count >= indexes_per_chunk)
            if fh is None or k != kind or full:
                if fh:
                    fh.close()
                if kind == "finish":
                    raise SystemExit(f"{sql_file}: statements after the {LOAD_INFO_TABLE} row")
                chunks.append(out_dir / f"{len(chunks) + 1:03d}-{k}.sql")
                fh = chunks[-1].open("w", encoding="utf-8", newline="")
                kind, size, count = k, 0, 0
            fh.write(statement)
            size += n
            count += 1
    finally:
        if fh:
            fh.close()
    if kind != "finish":
        raise SystemExit(f"{sql_file} does not end with the {LOAD_INFO_TABLE} row; rebuild it with build_d1_sql.py")
    return chunks


def first_words(path: Path, n: int = 60) -> str:
    with path.open(encoding="utf-8") as fh:
        return " ".join(fh.read(n * 2).split())[:n]


def describe(db: Database) -> str:
    if not db.info:
        return f"{db.name}: no complete load"
    i = db.info
    return f"{db.name}: {i['source']}, loaded {i['loaded_at']} UTC, content {i['content_hash'][:12]}"


def summary(lines: list[str]) -> None:
    for line in lines:
        print(line)
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a", encoding="utf-8") as fh:
            fh.write("\n".join(["### D1 data", ""] + [f"- {line}" for line in lines]) + "\n")


def load(sql_file: Path, target: Database, where: str, source: str, live: Database | None) -> None:
    """Import the file into target, chunk by chunk (see the module's docstring)."""
    chunk_dir = sql_file.parent / f"{sql_file.stem}-chunks"
    chunks = split_sql(sql_file, chunk_dir)
    size = sql_file.stat().st_size / 1e6
    print(f"loading {sql_file.name} ({size:,.0f} MB, {source}) into {target.name} in {len(chunks)} imports ...",
          flush=True)
    started = time.time()
    try:
        for i, chunk in enumerate(chunks, 1):
            what = f"{i}/{len(chunks)} {chunk.name} ({chunk.stat().st_size / 1e6:,.1f} MB: {first_words(chunk)} ...)"
            t0 = time.time()
            for attempt in (1, 2):
                # wrangler prints every statement's result locally and the import's progress remotely: kept for
                # a failure only.
                res = wrangler("d1", "execute", target.binding, where, "--file", str(chunk), "--yes")
                if res.returncode == 0:
                    break
                print(f"  {what} failed{', trying it again' if attempt == 1 else ''}:\n"
                      f"{(res.stdout + res.stderr)[-3000:]}", flush=True)
            else:
                raise SystemExit(f"loading into {target.name} failed at import {what}; the site still serves "
                                 f"{describe(live) if live else 'nothing'}")
            print(f"  {what} in {time.time() - t0:,.0f} s", flush=True)
    finally:
        shutil.rmtree(chunk_dir, ignore_errors=True)
    print(f"loaded in {time.time() - started:,.0f} s")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    where = ap.add_mutually_exclusive_group(required=True)
    where.add_argument("--remote", action="store_const", const="--remote", dest="where")
    where.add_argument("--local", action="store_const", const="--local", dest="where")
    ap.add_argument("--sql", type=Path, default=DEFAULT_OUT, help=f"the file to load (default {DEFAULT_OUT})")
    ap.add_argument("--force", action="store_true", help="load even if the site already serves this data")
    args = ap.parse_args()

    content_hash, source = read_load_info(args.sql)
    dbs = databases()
    if args.where == "--remote":
        ensure_remote(dbs)
    for db in dbs:
        db.info = read_info(db, args.where)
        print(describe(db))
    live = serving(dbs)
    target = next(db for db in dbs if db is not live) if live else dbs[0]

    if live and live.info["content_hash"] == content_hash and not args.force:
        summary([f"Already serving this data, nothing to load. {describe(live)}"])
        return

    if live:
        wait = SETTLE_SECONDS - age_seconds(live.info["loaded_at"])
        if wait > 0:
            print(f"{live.name} started serving {SETTLE_SECONDS - wait:.0f} s ago; waiting {wait:.0f} s ...")
            time.sleep(wait)

    if target.info and target.info["content_hash"] == content_hash and not args.force:
        print(f"{target.name} already holds this data; marking it as loaded now ...")
        res = wrangler("d1", "execute", target.binding, args.where, "--yes", "--command",
                       f"UPDATE {LOAD_INFO_TABLE} SET source = {literal(source)}, loaded_at = datetime('now')")
        if res.returncode != 0:
            raise SystemExit(f"could not update {target.name}:\n{res.stdout}{res.stderr}")
    else:
        load(args.sql, target, args.where, source, live)

    target.info = read_info(target, args.where)
    if not target.info or target.info["content_hash"] != content_hash:
        raise SystemExit(f"{target.name} does not hold the new data after loading: {describe(target)}")
    lines = [f"Now serving {describe(target)}. The site switches over within 30 seconds."]
    if live:
        lines.append(f"Previously serving {describe(live)}; it is loaded over next time.")
    summary(lines)


if __name__ == "__main__":
    sys.exit(main())
