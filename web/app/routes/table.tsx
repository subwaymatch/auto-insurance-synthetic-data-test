import { data, Link } from "react-router";
import type { Route } from "./+types/table";
import { site } from "../content.server";
import { pageMeta } from "../site/meta";
import { TablesNav } from "../site/TablesNav";

export function loader({ params }: Route.LoaderArgs) {
  const table = site.dictionary[params.table ?? ""];
  if (!table) throw data(null, { status: 404 });
  return { table, groups: site.groups, repo: site.repo, arrow: site.icons["arrow-right"] };
}

export const meta: Route.MetaFunction = ({ loaderData, matches }) =>
  loaderData
    ? pageMeta({
        title: loaderData.table.name,
        description: `${loaderData.table.grain}: ${loaderData.table.summaryText}`.slice(0, 300),
        path: `/data-dictionary/${loaderData.table.name}/`,
      }, matches)
    : [{ title: "Page not found · Lakefront" }];

const lowerFirst = (s: string) => (s.slice(1, 2) === s.slice(1, 2).toLowerCase() ? s.slice(0, 1).toLowerCase() + s.slice(1) : s);
const Html = ({ html, className }: { html: string; className?: string }) => (
  <span className={className} dangerouslySetInnerHTML={{ __html: html }} />
);

export default function TablePage({ loaderData }: Route.ComponentProps) {
  const { table, groups, repo, arrow } = loaderData;
  const Arrow = () => <Html html={arrow} />;
  const firstRows = `SELECT *\nFROM ${table.name}\nLIMIT 100;`;
  return (
    <div className="wrap dict-layout">
      <TablesNav groups={groups} current={table.name} />
      <article className="dict-main">
        <nav className="crumbs" aria-label="Breadcrumb">
          <Link to="/data-dictionary/">Data dictionary</Link> <span aria-hidden="true">/</span> {table.group}
        </nav>
        <header className="page-head table-head">
          <h1><code>{table.name}</code></h1>
          <p className="grain">One row per {lowerFirst(table.grain)}</p>
        </header>
        <p className="table-summary" dangerouslySetInnerHTML={{ __html: table.summaryHtml }} />
        <dl className="facts">
          {table.rows ? <div><dt>Rows</dt><dd>{table.rows.toLocaleString("en-US")}</dd></div> : null}
          <div><dt>Columns</dt><dd>{table.columns.length}</dd></div>
          <div><dt>Primary key</dt><dd><a href={`#${table.pk}`}><code>{table.pk}</code></a></dd></div>
          <div>
            <dt>File</dt>
            <dd>
              <code>{table.name}.csv</code> · <a href={`${repo}/blob/main/${table.samplePath}`}>first 100 rows</a>
            </dd>
          </div>
          <div>
            <dt>Query</dt>
            <dd><Link to={`/query/?sql=${encodeURIComponent(firstRows)}`}>Open in the SQL viewer</Link></dd>
          </div>
        </dl>

        {table.references.length || table.referencedBy.length ? (
          <div className="joins">
            {table.references.length ? (
              <div>
                <h2 className="small-heading">Links to</h2>
                <ul>
                  {table.references.map((r) => (
                    <li key={r.column}>
                      <a href={`#${r.column}`}><code>{r.column}</code></a> <Arrow />
                      <span className="visually-hidden">links to</span>{" "}
                      <Link to={`/data-dictionary/${r.table}/#${r.refColumn}`}><code>{r.table}</code></Link>
                    </li>
                  ))}
                </ul>
              </div>
            ) : null}
            {table.referencedBy.length ? (
              <div>
                <h2 className="small-heading">Linked from</h2>
                <ul>
                  {table.referencedBy.map((r) => (
                    <li key={`${r.table}.${r.column}`}>
                      <Link to={`/data-dictionary/${r.table}/#${r.column}`}><code>{r.table}.{r.column}</code></Link>
                      {r.refColumn !== table.pk ? (
                        <>
                          {" "}<Arrow /><span className="visually-hidden">links to</span> <code>{r.refColumn}</code>
                        </>
                      ) : null}
                    </li>
                  ))}
                </ul>
              </div>
            ) : null}
          </div>
        ) : null}

        <h2 className="small-heading columns-heading">Columns</h2>
        <div className="columns-table" role="table" aria-label={`Columns of ${table.name}`}>
          <div className="col-row col-head" role="row">
            <span role="columnheader">Column</span>
            <span role="columnheader">Type</span>
            <span role="columnheader">Description</span>
            <span role="columnheader">Examples</span>
          </div>
          {table.columns.map((c) => (
            <div className="col-row" id={c.name} role="row" key={c.name}>
              <span className="col-name" role="cell">
                <a href={`#${c.name}`} className="col-anchor"><code>{c.name}</code></a>
                {c.pk ? <span className="badge pk" title="Primary key">PK</span> : null}
                {c.fk ? (
                  <Link className="badge fk" to={`/data-dictionary/${c.fk.table}/#${c.fk.column}`}
                    title={`Foreign key to ${c.fk.table}.${c.fk.column}`}>
                    <Arrow /><span className="visually-hidden">Foreign key to</span> {c.fk.table}
                  </Link>
                ) : null}
              </span>
              <span className="col-type" role="cell">{c.type}</span>
              <Html className="col-desc" html={c.descriptionHtml} />
              <span className="col-examples" role="cell">
                {c.examples.map((e, i) => <code key={i}>{e}</code>)}
              </span>
            </div>
          ))}
        </div>
      </article>
    </div>
  );
}
