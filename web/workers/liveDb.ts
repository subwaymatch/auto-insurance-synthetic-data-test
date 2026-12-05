// Which D1 database the API reads.
//
// Two databases, DB_A and DB_B, take turns holding the student tables, so loading new data never touches the one
// being served: scripts/load_d1.py loads the one not in use. Every load (scripts/build_d1_sql.py) starts by
// dropping lakefront_load_info and ends by writing it again, with the time it finished. The API reads the database
// whose load finished last. One whose load is running, or failed, has no such row, so it is never chosen while
// the other holds a complete load.

export interface LoadInfo {
  contentHash: string;
  source: string;
  /** When the load finished, "YYYY-MM-DD HH:MM:SS" in UTC (SQLite's datetime('now')). */
  loadedAt: string;
}

export interface Candidate {
  name: string;
  db: D1Database;
  /**
   * The database's load: null when it has none (lakefront_load_info is missing), undefined when it could not be
   * read in time (D1 slow or busy) and nothing was known about it before.
   */
  info: LoadInfo | null | undefined;
}

/** How long a choice is kept before both databases are asked again. A load waits this long before it starts
 * (scripts/load_d1.py), so no request still reads a database that a new load is about to empty. */
export const LIVE_TTL_MS = 30_000;
/** Kept for less time when a database could not be read. */
const RETRY_TTL_MS = 5_000;
/** Each read of lakefront_load_info; D1 may hold requests to a database while a load runs into it. */
const PROBE_TIMEOUT_MS = 2_000;

/**
 * The newest complete load. A database that could not be read beats one known to have no load (it may be the one
 * serving, briefly slow; the other may be half loaded). With no load anywhere, the first database.
 */
export function pickLive<T extends { info: LoadInfo | null | undefined }>(candidates: T[]): T {
  const rank = (c: T) => (c.info ? 2 : c.info === undefined ? 1 : 0);
  let best = candidates[0];
  for (const c of candidates.slice(1)) {
    const better =
      rank(c) > rank(best) || (rank(c) === 2 && rank(best) === 2 && c.info!.loadedAt > best.info!.loadedAt);
    if (better) best = c;
  }
  return best;
}

const LOAD_INFO_SQL =
  "SELECT content_hash AS contentHash, source, loaded_at AS loadedAt FROM lakefront_load_info LIMIT 1";

type Probe = { known: true; info: LoadInfo | null } | { known: false };

async function probe(db: D1Database, timeoutMs: number): Promise<Probe> {
  let timer: ReturnType<typeof setTimeout> | undefined;
  const timeout = new Promise<Probe>((resolve) => {
    timer = setTimeout(() => resolve({ known: false }), timeoutMs);
  });
  const read = db
    .prepare(LOAD_INFO_SQL)
    .first<LoadInfo>()
    .then((info): Probe => ({ known: true, info: info ?? null }))
    .catch((e: unknown): Probe =>
      /no such table/i.test(e instanceof Error ? e.message : String(e)) ? { known: true, info: null } : { known: false },
    );
  try {
    return await Promise.race([read, timeout]);
  } finally {
    clearTimeout(timer);
  }
}

let cached: { at: number; ttl: number; live: Candidate } | null = null;
let pending: Promise<Candidate> | null = null;
/** The last load seen in each database, used when it cannot be read. */
const lastKnown = new Map<string, LoadInfo | null>();

/** The database to read, chosen at most every LIVE_TTL_MS in each Worker instance. */
export function liveDatabase(
  databases: Record<string, D1Database>,
  { now = Date.now(), timeoutMs = PROBE_TIMEOUT_MS } = {},
): Promise<Candidate> {
  if (cached && now - cached.at < cached.ttl) return Promise.resolve(cached.live);
  pending ??= (async () => {
    try {
      const entries = Object.entries(databases);
      const probes = await Promise.all(entries.map(([, db]) => probe(db, timeoutMs)));
      let allKnown = true;
      const candidates: Candidate[] = entries.map(([name, db], i) => {
        const p = probes[i];
        if (p.known) {
          lastKnown.set(name, p.info);
          return { name, db, info: p.info };
        }
        allKnown = false;
        return { name, db, info: lastKnown.get(name) };
      });
      const live = pickLive(candidates);
      cached = { at: now, ttl: allKnown ? LIVE_TTL_MS : RETRY_TTL_MS, live };
      return live;
    } finally {
      pending = null;
    }
  })();
  return pending;
}

/** Forget the choice and what is known (tests). */
export function resetLiveDatabase(): void {
  cached = null;
  pending = null;
  lastKnown.clear();
}
