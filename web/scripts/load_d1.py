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

A load that fails part way leaves no lakefront_load_info row, so the site keeps reading the other database.
Before loading, the script waits until the serving database has served for at least a minute, so no Worker still
reads the one it is about to empty (each Worker keeps its choice for 30 seconds).
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from build_d1_sql import DEFAULT_OUT, LOAD_INFO_TABLE, literal, read_load_info

WEB = Path(__file__).resolve().parent.parent
SETTLE_SECONDS = 60       # twice the Worker's LIVE_TTL_MS (workers/liveDb.ts)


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


def wrangler(*args: str, capture: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(["npx", "--no-install", "wrangler", *args], cwd=WEB, text=True,
                          stdout=subprocess.PIPE if capture else None, stderr=subprocess.PIPE if capture else None)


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
        size = args.sql.stat().st_size / 1e6
        print(f"loading {args.sql.name} ({size:,.0f} MB, {source}) into {target.name} ...", flush=True)
        started = time.time()
        # Locally, wrangler prints every statement's result (thousands); remotely, the import's progress.
        local = args.where == "--local"
        res = wrangler("d1", "execute", target.binding, args.where, "--file", str(args.sql), "--yes", capture=local)
        if res.returncode != 0:
            if local:
                print((res.stdout + res.stderr)[-4000:])
            raise SystemExit(f"loading into {target.name} failed; the site still serves "
                             f"{describe(live) if live else 'nothing'}")
        print(f"loaded in {time.time() - started:,.0f} s")

    target.info = read_info(target, args.where)
    if not target.info or target.info["content_hash"] != content_hash:
        raise SystemExit(f"{target.name} does not hold the new data after loading: {describe(target)}")
    lines = [f"Now serving {describe(target)}. The site switches over within 30 seconds."]
    if live:
        lines.append(f"Previously serving {describe(live)}; it is loaded over next time.")
    summary(lines)


if __name__ == "__main__":
    sys.exit(main())
