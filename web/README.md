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

One-time setup, with `npx wrangler login` first:

1. Create the database: `npx wrangler d1 create lakefront`. Put the `database_id` it prints into `wrangler.jsonc`
   (it holds a placeholder until then) and commit it.
2. Load the data: `npx wrangler d1 execute lakefront --remote --file build/d1/lakefront.sql --yes`.
   This takes several minutes.
3. Deploy: `npm run deploy`.

To deploy from GitHub instead, add the repository secrets `CLOUDFLARE_API_TOKEN` (with Workers Scripts: Edit and
D1: Edit) and `CLOUDFLARE_ACCOUNT_ID`, and set the repository variable `CLOUDFLARE_DEPLOY` to `true`. The
[Web app workflow](../.github/workflows/web.yml) then deploys every push to `main` that changes the app or its
content. It does not load data.

### New data

The SQL file starts by dropping every table, so loading it into the live database leaves the viewer without tables
until the load finishes. For a new release, load it into a new database and switch over:

1. `npx wrangler d1 create lakefront-v1-2-0`, and load the new file into it with `--remote`.
2. Put the new `database_id` into `wrangler.jsonc` and deploy.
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
