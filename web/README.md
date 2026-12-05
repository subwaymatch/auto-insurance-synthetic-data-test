# Lakefront web app

The Lakefront website as a React app on Cloudflare Workers, with a SQL viewer at `/query/` that runs read-only
queries on the full dataset in Cloudflare D1. The data is reloaded automatically whenever the generator changes on
`main` (see [Loading the data](#loading-the-data)).

The site's content is in [`../site/`](../site/): the pages in Markdown, the data dictionary (whose descriptions also
go into each release's `data_dictionary.csv`), the territory map, icons, the stylesheet and fonts. This app renders
it.

| Path | What it is |
| --- | --- |
| `app/routes/` | The pages: home, the Markdown pages, the data dictionary, `/query/`, `robots.txt`, `sitemap.xml` |
| `app/workbench/` | The SQL viewer, copied from Dataslope's SQLite workbench and slimmed (see below) |
| `app/site/ErDiagram*.tsx` | The data model page's diagram of every table and key: React Flow, laid out by ELK, adapted from Dataslope's ER diagram |
| `workers/api.ts` | `POST /api/query` and `GET /api/schema`, served from the D1 database `liveDb.ts` picks |
| `workers/liveDb.ts` | Which of the two D1 databases holds the newest complete load (tested in `liveDb.test.ts`) |
| `workers/sqlGuard.ts` | What makes the API read-only (tested in `sqlGuard.test.ts`) |
| `scripts/export_content.py` | Renders `site/content/*.md` and `site/dictionary/` to `app/generated/content.json` |
| `scripts/site_content.py` | What it renders with: Markdown, links to the dictionary, the data model diagram, the territory map and the dictionary checks |
| `requirements.txt` | The Python package `export_content.py` needs (Markdown) |
| `scripts/build_d1_sql.py` | Writes the student tables as one SQL file to load into D1 |
| `scripts/load_d1.py` | Loads that file into the D1 database the site is not serving |

## The answer key is not here

The answer key (every `*_truth` table and `unreported_claim`) is not in D1, the API, the data dictionary or the SQL
viewer, for anyone. `build_d1_sql.py` never reads `answer_key/` and refuses to write a file that would contain one of
those tables, and `export_content.py` leaves them out of the dictionary and fails if one slips through. The
[data workflow](../.github/workflows/web-data.yml) downloads only the release's student zip, never the answer key's.
Instructors get the answer key from the release files, as before.

## Run it locally

Needs Node 22 and Python 3.13.

```bash
pip install -r requirements.txt
```

```bash
npm install
```

Build the data, then load it into the local D1 databases (kept in `.wrangler/`). From the repository root,
`generate.py` writes the data. Or skip the next two steps: unzip a release's student SQLite zip
(`chicago-auto-insurance-data-<tag>-sqlite.zip`) and run `python3 scripts/build_d1_sql.py --sqlite <its .sqlite file>`,
which needs no packages.

```bash
pip install -r ../requirements.txt
```

```bash
cd .. && python3 generate.py --out output && cd web
```

```bash
python3 scripts/build_d1_sql.py --data ../output
```

```bash
npm run d1:load:local
```

`build_d1_sql.py` writes `build/d1/lakefront.sql` (about 530 MB for the release's 43,368 policies), then loads it
into an in-memory SQLite database with foreign keys enforced and compares every table with the source, so a file
that would fail in D1 fails here first. It then runs the file's `DROP TABLE` statements again over that complete
load, as the next load into the same database will. They can clear it because the file first empties
`policy.named_insured_driver_id`: policy names its insured driver and each driver names its policy, so neither table
could be dropped while the other's rows name it. `npm run d1:load:local` runs `scripts/load_d1.py --local`, which
loads it the way the site's data is loaded (below), into the local copies of the two databases.

```bash
npm run dev
```

The site is on http://localhost:5173 and the SQL viewer on http://localhost:5173/query/.

```bash
npm test
```

```bash
npm run typecheck
```

## Deploy

Cloudflare Workers Builds deploys the app. The Worker is connected to this repository in the Cloudflare dashboard: it
builds each push that changes the app or its content, deploys `main`, and uploads a preview version of other
branches. The [Web app workflow](../.github/workflows/web.yml) only checks (typecheck, tests and a build) and does
not deploy. The data is loaded by a third, the [Web app data workflow](../.github/workflows/web-data.yml).

### One-time setup

`wrangler.jsonc` names the two D1 databases (`lakefront-a` and `lakefront-b`) but gives no ids. Each deploy finds
them by name and binds them, and creates them, empty, when they do not exist yet (Wrangler's automatic provisioning).
There is no database to create by hand, and no id to commit.

1. In the Cloudflare dashboard, under Workers & Pages, create an application by importing this repository, with
   these settings (later under the Worker's Settings, Build):

   | Setting | Value |
   | --- | --- |
   | Worker name | `lakefront-dataset`. It must match `name` in `wrangler.jsonc`. |
   | Production branch | `main` |
   | Root directory | `web` |
   | Build command | `pip install -r requirements.txt && npm run build` |
   | Deploy command | `npx wrangler deploy` |
   | Preview command (shown as Version command in the Worker's settings) | `npx wrangler versions upload` |
   | Build watch paths, include | `web/*`, `site/*`, `samples/*`, `autoins/schema.py`, `brand/logo/*` |

   Leave "Builds for non-production branches" on, and do not select "Set up Worker Previews": see the end of this
   section.
2. Check that the build token can use D1, which Wrangler needs to find or create the databases. The token Workers
   Builds creates for a new Worker includes Account, D1, Edit; an older one may not. If a build fails on the D1
   databases, add that permission to the token (My Profile, API Tokens) and retry the build.
3. Let GitHub load the data. Create an API token with the permission Account, D1, Edit (My Profile, API Tokens,
   Create Token, Custom token), and add two repository secrets on GitHub (Settings, Secrets and variables, Actions):
   `CLOUDFLARE_API_TOKEN`, that token, and `CLOUDFLARE_ACCOUNT_ID`, the account's id (on the Workers & Pages
   overview). Then run the Web app data workflow once from the Actions tab, with the tag `latest`. It loads the
   data in several minutes. Until then the site works and the SQL viewer shows no tables.

Workers Builds installs the npm packages from `package-lock.json` before the build command runs. The build command
installs Markdown (`requirements.txt`) because `npm run build` starts with `scripts/export_content.py`, which renders
the site's pages from `../site/`. Node is pinned to 22 by `.node-version`; Python is the build image's.

`wrangler deploy` and `wrangler versions upload` read the configuration the build writes (`build/server/wrangler.json`,
found through `.wrangler/deploy/config.json`), so the D1 and rate limiting bindings come from `wrangler.jsonc`.
Versions uploaded from other branches use the same databases, which the API only reads, and get a version URL. Do
not use `npx wrangler preview` for other branches (the dashboard offers it, and "Set up Worker Previews" switches to
it, for good): it binds only databases listed with an id under `previews`, so a preview would have no database.

To deploy by hand instead: `npm run deploy`. If that deploy creates the databases, Wrangler writes their ids into
`wrangler.jsonc`; committing that change and discarding it both work.

## Loading the data

Every push to `main` that changes the generator makes the [Release dataset](../.github/workflows/release.yml)
workflow rebuild the rolling `latest` release. When that succeeds, the
[Web app data workflow](../.github/workflows/web-data.yml) downloads the release's student SQLite zip, checks it
against the release's `SHA256SUMS.txt`, writes the SQL file with `build_d1_sql.py`, and runs
`scripts/load_d1.py --remote`. Nothing else needs doing; the Worker is not redeployed.

Wrangler warns that a database "will be unavailable to serve queries" while a file loads into it, and the file starts
by dropping every table. So the site never reads the database being loaded:

- The Worker binds two databases, `lakefront-a` and `lakefront-b`. Each load starts by dropping the table
  `lakefront_load_info` and ends by writing it, with a hash of the data and the time the load finished.
- The API reads the database whose load finished last (`workers/liveDb.ts`). It checks every 30 seconds in each
  Worker instance, and keeps what it knew about a database that does not answer in time.
- `load_d1.py` reads both, loads into the one the site is not serving, and checks the hash afterwards. The site
  switches over within 30 seconds. A load that fails leaves no `lakefront_load_info` row (or, if D1 rolls it back,
  the older one), so the site keeps serving the other database.
- It loads the file as a series of imports, not one. D1 reset the database during a single 530 MB import for using
  too much CPU, probably because of one slow statement (since fixed: filling in `policy.named_insured_driver_id` took
  25 seconds); smaller imports keep each one well within D1's limits and show progress. The file is split at
  statement boundaries into chunks of table data of about 50 MB, then chunks of ten `CREATE INDEX` statements, then
  the `lakefront_load_info` row, about 20 imports in all. A chunk that fails is tried once more, and the load stops
  if it fails again; the next load starts over from the first chunk.
- If the site already serves the same data (a push that changed only the dictionary, say), it stops there. If the
  other database already holds it (going back to an earlier release), it only marks that one as loaded now.

To load a versioned release instead, run the workflow from the Actions tab with its tag, such as `v1.2.0`; the
next change to the generator loads `latest` again. Tick "force" to load even when the site already serves the same
data. To load from your own computer, with `npx wrangler login` first and the SQL file built as in
[Run it locally](#run-it-locally): `python3 scripts/load_d1.py --remote`.

## The SQL viewer

`app/workbench/` is a copy of Dataslope's SQLite workbench (its `app/_components/sql/` and the files they use),
kept in Dataslope's folder layout so changes there can be carried over file by file. It matches Dataslope's `main` at
`950ecec` (December 5, 2026), plus two of Dataslope's later fixes in `playground.css` and `sqlPlayground.css`:
context menus paint above the editor/results splitter, and the result grid scrolls past its last row. Those count as
changes made here, so the next carry-over merges both files rather than copying them, and the merge sees the same
change on both sides. To carry over later changes, take each changed file as it is when the copy here is
unchanged from `950ecec`, and otherwise merge it three ways with `950ecec` as the base (`git merge-file`); changes
to `SqlPlayground.tsx` go into `LakefrontWorkbench.client.tsx` by hand. `sql/utils/explain.test.ts` is Dataslope's
`__tests__/explain.test.ts`, run with `node --test`. What changed:

- **The engine.** Dataslope runs SQLite compiled to WASM in the browser. Here every statement goes to
  `/api/query` (`app/workbench/d1/client.ts`) and runs in D1. A single `SELECT` is paged on the server, 25 to 500 rows
  at a time, with its row count; a script runs one statement at a time and shows up to 1,000 rows of each.
- **Read-only.** Editing cells, adding and duplicating rows, structure changes, imports, Drop and Truncate are not
  offered. `SchemaItem` and `SchemaLeafItem` now hide Drop, Export and the other write actions when their handlers
  are left out.
- **Left out:** several databases and workspaces, settings, the ER diagram, the boot overlay, Parquet and Excel
  downloads (they load WASM from a CDN). Downloads offer CSV, JSON and SQL, up to 50,000 rows; the full tables are
  release downloads.
- **Lakefront's:** `LakefrontWorkbench.client.tsx` (the slim counterpart of `SqlPlayground.tsx`), `RunOverlay.tsx`,
  `brand/LakefrontMark.tsx` (in place of Dataslope's diamond), `lakefront.css` (brand colors and fonts in place of
  Dataslope's `brand.css` and `globals.css`), "Open in Data Dictionary" in a table's menu, and Stop, which stops
  waiting for the query instead of reloading the page.

The workbench follows the site's light/dark toggle. Its CSS is loaded only on `/query/`, as route links, because
Dataslope's playground CSS and Lakefront's `site.css` use some of the same custom property names.

### Read-only, and why it holds

D1 has no read-only connection, so `workers/sqlGuard.ts` decides what runs:

- One statement per request: SQLite's own tokenizer rules find the statements, so a `;` inside a string, a quoted
  name or a comment does not count, and anything after the first statement is refused.
- `SELECT`, `WITH` and `VALUES` run inside `SELECT * FROM (…) LIMIT n OFFSET m`. Only a query compiles there, so a
  write dressed as one (`WITH x AS (…) DELETE …`, `… RETURNING`) fails to compile and changes nothing.
- `EXPLAIN` never runs the statement it explains.
- `PRAGMA` only in its read form, for `table_info`, `table_xinfo`, `table_list`, `index_list`, `index_info`,
  `index_xinfo` and `foreign_key_list`.
- Everything else is refused before it reaches D1.

`/api/query` is rate limited per IP address (300 queries a minute, in `wrangler.jsonc`), with Workers' rate limiting
binding. D1's own limits apply too: 30 seconds per query, and the rows a query reads count towards the account's
monthly D1 usage.
