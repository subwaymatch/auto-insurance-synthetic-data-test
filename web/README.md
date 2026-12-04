# Lakefront web app

The Lakefront website as a React app on Cloudflare Workers, with a SQL viewer at `/query/` that runs read-only
queries on the full dataset in a Cloudflare D1 database.

The GitHub Pages site in [`../site/`](../site/) is unchanged and keeps publishing. This app renders the same
Markdown pages, data dictionary and stylesheet, so the two sites read the same.

| Path | What it is |
| --- | --- |
| `app/routes/` | The pages: home, the Markdown pages, the data dictionary, `/query/`, `robots.txt`, `sitemap.xml` |
| `app/workbench/` | The SQL viewer, copied from Dataslope's SQLite workbench and slimmed (see below) |
| `workers/api.ts` | `POST /api/query` and `GET /api/schema`, served from the D1 database bound as `DB` |
| `workers/sqlGuard.ts` | What makes the API read-only (tested in `sqlGuard.test.ts`) |
| `scripts/export_content.py` | Renders `site/content/*.md` and `site/dictionary/` to `app/generated/content.json` |
| `scripts/build_d1_sql.py` | Writes the student tables as one SQL file to load into D1 |

## The answer key is not here

The answer key (every `*_truth` table and `unreported_claim`) is not in D1, the API, the data dictionary or the SQL
viewer, for anyone. `build_d1_sql.py` never reads `answer_key/` and refuses to write a file that would contain one of
those tables, and `export_content.py` leaves them out of the dictionary and fails if one slips through. Instructors
get the answer key from the release files, as before.

## Run it locally

Needs Node 22 and Python 3.13.

```bash
pip install -r ../site/requirements.txt
```

```bash
npm install
```

Build the data, then load it into the local D1 database (kept in `.wrangler/`). From the repository root,
`generate.py` writes the data; or unzip a release's student CSV zip (`chicago-auto-insurance-data-<tag>-csv.zip`) into
a folder and use that.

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
that would fail in D1 fails here first.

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
not deploy. Neither one loads data.

### One-time setup

`wrangler.jsonc` names the D1 database (`lakefront`) but gives no id. Each deploy finds the database by name and
binds it, and the first deploy creates it, empty, when there is none (Wrangler's automatic provisioning). There is no
database to create by hand, and no id to commit.

1. In the Cloudflare dashboard, under Workers & Pages, create an application by importing this repository, with
   these settings (later under the Worker's Settings, Build):

   | Setting | Value |
   | --- | --- |
   | Worker name | `lakefront-dataset-docs`. It must match `name` in `wrangler.jsonc`. |
   | Production branch | `main` |
   | Root directory | `web` |
   | Build command | `pip install -r ../site/requirements.txt && npm run build` |
   | Deploy command | `npx wrangler deploy` |
   | Non-production branch deploy command | `npx wrangler versions upload` |
   | Build watch paths, include | `web/*`, `site/*`, `samples/*`, `autoins/schema.py`, `brand/logo/*` |

2. Let the build token use D1. The token Workers Builds creates can edit Workers, KV and R2 but not D1, and Wrangler
   needs D1 to find or create the database. Under My Profile, API Tokens, edit that token and add the permission
   Account, D1, Edit. If a build already failed without it, retry the build.
3. Load the data once the first deploy has created the database. With `npx wrangler login` first, from `web/`, and
   after building `build/d1/lakefront.sql` as in [Run it locally](#run-it-locally):
   `npx wrangler d1 execute lakefront --remote --file build/d1/lakefront.sql --yes`. This takes several minutes.
   Until then the site works and the SQL viewer shows no tables.

Workers Builds installs the npm packages from `package-lock.json` before the build command runs. The build command
installs Markdown and Jinja2 because `npm run build` starts with `scripts/export_content.py`, which renders the site's
pages from `../site/`. Node is pinned to 22 by `.node-version`; Python is the build image's.

`wrangler deploy` and `wrangler versions upload` read the configuration the build writes (`build/server/wrangler.json`,
found through `.wrangler/deploy/config.json`), so the D1 and rate limiting bindings come from `wrangler.jsonc`.
Preview versions use the same database, which the API only reads. Do not use `npx wrangler preview` for other
branches (the dashboard may offer it): it binds only databases listed with an id under `previews`, so a preview would
have no database.

To deploy by hand instead: `npm run deploy`. If that deploy creates the database, Wrangler writes its id into
`wrangler.jsonc`; committing that change and discarding it both work.

### New data

The SQL file starts by dropping every table, so loading it into the live database leaves the viewer without tables
until the load finishes. For a new release, load it into a new database and switch over:

1. `npx wrangler d1 create lakefront-v1-2-0`, and load the new file into it with `--remote`.
2. Change `database_name` in `wrangler.jsonc` to `lakefront-v1-2-0` and merge it to `main`. The deploy finds the new
   database by name.
3. Delete the old database once the new one is serving: `npx wrangler d1 delete lakefront`.

## The SQL viewer

`app/workbench/` is a copy of Dataslope's SQLite workbench (its `app/_components/sql/` and the files they use),
kept in Dataslope's folder layout so changes there can be carried over file by file. What changed:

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
