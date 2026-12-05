import assert from "node:assert/strict";
import { beforeEach, test } from "node:test";
import { LIVE_TTL_MS, liveDatabase, pickLive, resetLiveDatabase, type LoadInfo } from "./liveDb.ts";

const info = (loadedAt: string): LoadInfo => ({ contentHash: "h" + loadedAt, source: "test", loadedAt });

type Answer = LoadInfo | "missing" | "error" | "hang";

/** A stand-in for a D1 database that answers the lakefront_load_info read as told. */
function fakeDb(answer: () => Answer) {
  return {
    prepare: () => ({
      first: () => {
        const a = answer();
        if (a === "missing") return Promise.reject(new Error("D1_ERROR: no such table: lakefront_load_info: SQLITE_ERROR"));
        if (a === "error") return Promise.reject(new Error("D1_ERROR: Network connection lost."));
        if (a === "hang") return new Promise(() => {});
        return Promise.resolve(a);
      },
    }),
  } as unknown as D1Database;
}

beforeEach(() => resetLiveDatabase());

test("pickLive takes the newest complete load", () => {
  const a = { name: "A", info: info("2026-12-01 10:00:00") };
  const b = { name: "B", info: info("2026-12-02 09:00:00") };
  assert.equal(pickLive([a, b]).name, "B");
  assert.equal(pickLive([b, a]).name, "B");
});

test("pickLive prefers a database it could not read to one with no load", () => {
  const loading = { name: "A", info: null };
  const unread = { name: "B", info: undefined };
  assert.equal(pickLive([loading, unread]).name, "B");
  assert.equal(pickLive([{ name: "A", info: null }, { name: "B", info: null }]).name, "A");
  assert.equal(pickLive([{ name: "A", info: undefined }, { name: "B", info: info("2026-12-01 10:00:00") }]).name, "B");
});

test("a database being loaded is not read while the other holds a load", async () => {
  const dbs = { DB_A: fakeDb(() => "missing"), DB_B: fakeDb(() => info("2026-12-01 10:00:00")) };
  assert.equal((await liveDatabase(dbs)).name, "DB_B");
});

test("the choice is kept for LIVE_TTL_MS, then made again", async () => {
  let a: Answer = info("2026-12-01 10:00:00");
  let b: Answer = info("2026-12-02 10:00:00");
  const dbs = { DB_A: fakeDb(() => a), DB_B: fakeDb(() => b) };
  assert.equal((await liveDatabase(dbs, { now: 0 })).name, "DB_B");
  a = info("2026-12-03 10:00:00"); // a new load finished in A
  assert.equal((await liveDatabase(dbs, { now: LIVE_TTL_MS - 1 })).name, "DB_B");
  assert.equal((await liveDatabase(dbs, { now: LIVE_TTL_MS })).name, "DB_A");
  b = "missing"; // and the next load has started in B
  assert.equal((await liveDatabase(dbs, { now: 2 * LIVE_TTL_MS })).name, "DB_A");
});

test("a slow or failing read keeps what was last known about that database", async () => {
  let b: Answer = info("2026-12-02 10:00:00");
  const dbs = { DB_A: fakeDb(() => info("2026-12-01 10:00:00")), DB_B: fakeDb(() => b) };
  assert.equal((await liveDatabase(dbs, { now: 0 })).name, "DB_B");
  b = "hang";
  assert.equal((await liveDatabase(dbs, { now: LIVE_TTL_MS, timeoutMs: 10 })).name, "DB_B");
  b = "error";
  assert.equal((await liveDatabase(dbs, { now: 3 * LIVE_TTL_MS, timeoutMs: 10 })).name, "DB_B");
});

test("with nothing known, a database that does not answer beats one being loaded", async () => {
  const dbs = { DB_A: fakeDb(() => "missing"), DB_B: fakeDb(() => "hang") };
  assert.equal((await liveDatabase(dbs, { timeoutMs: 10 })).name, "DB_B");
});

test("concurrent requests share one read", async () => {
  let reads = 0;
  const dbs = {
    DB_A: fakeDb(() => (reads++, info("2026-12-01 10:00:00"))),
    DB_B: fakeDb(() => (reads++, "missing" as const)),
  };
  const [x, y] = await Promise.all([liveDatabase(dbs, { now: 0 }), liveDatabase(dbs, { now: 0 })]);
  assert.equal(x.name, "DB_A");
  assert.equal(y.name, "DB_A");
  assert.equal(reads, 2);
});
