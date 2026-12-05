import { useMemo, useState } from "react";
import { Link } from "react-router";
import type { Route } from "./+types/dictionary";
import { site } from "../content.server";
import { pageMeta } from "../site/meta";
import { TablesNav } from "../site/TablesNav";

export function loader() {
  const tables = Object.fromEntries(
    Object.values(site.dictionary).map((t) => [t.name, { grain: t.grain, rows: t.rows, columns: t.columns.length }]),
  );
  return { groups: site.groups, tables, searchIndex: site.searchIndex };
}

export const meta: Route.MetaFunction = ({ matches }) =>
  pageMeta({ title: "Data dictionary", description: "Every table and column in the Lakefront dataset.",
    path: "/data-dictionary/" }, matches);

const slug = (group: string) => group.toLowerCase().replace(/ /g, "-").replace(/[()]/g, "");

/** Text with each search term wrapped in <mark>. */
function Marked({ text, terms }: { text: string; terms: string[] }) {
  const live = terms.filter(Boolean);
  if (!live.length) return <>{text}</>;
  const re = new RegExp(`(${live.map((t) => t.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("|")})`, "ig");
  return (
    <>
      {text.split(re).map((part, i) => (i % 2 ? <mark key={i}>{part}</mark> : part))}
    </>
  );
}

export default function Dictionary({ loaderData }: Route.ComponentProps) {
  const { groups, tables, searchIndex } = loaderData;
  const [query, setQuery] = useState("");
  const q = query.trim().toLowerCase();
  const terms = q ? q.split(/\s+/) : [];

  // Every column of every table, filtered as you type: exact column names first, then names, then descriptions.
  const hits = useMemo(() => {
    if (!terms.length) return [];
    const out: [number, (typeof searchIndex)[number]][] = [];
    for (const row of searchIndex) {
      const name = `${row[0]}.${row[1]}`.toLowerCase();
      const hay = `${name} ${row[3].toLowerCase()}`;
      if (!terms.every((t) => hay.includes(t))) continue;
      let score = 0;
      for (const t of terms) {
        if (row[1].toLowerCase() === t || name === t) score += 10;
        else if (name.includes(t)) score += 4;
        else score += 1;
      }
      out.push([score, row]);
    }
    return out.sort((a, b) => b[0] - a[0]);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [q, searchIndex]);

  return (
    <div className="wrap dict-layout">
      <TablesNav groups={groups} current={null} />
      <div className="dict-main">
        <header className="page-head">
          <p className="eyebrow">Reference</p>
          <h1>Data dictionary</h1>
          <p className="lede">
            Every table in the dataset and what each column means. Row counts are for the full data: 43,368 policies
            from 2022 to 2026. The <Link to="/data-model/">data model</Link> explains how the tables fit together, and
            you can <Link to="/query/">query every table</Link> with SQL.
          </p>
        </header>

        <div className="search">
          <label htmlFor="dict-search" className="visually-hidden">Search columns</label>
          <svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="11" cy="11" r="6.5" /><path d="m16 16 4.5 4.5" /></svg>
          <input id="dict-search" type="search" autoComplete="off" value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Search every column, for example “deductible” or “loss_date”" />
        </div>

        {terms.length ? (
          <div id="dict-results" className="dict-results">
            <p className="count">{hits.length} {hits.length === 1 ? "column" : "columns"}</p>
            {hits.slice(0, 200).map(([, r]) => (
              <Link className="hit" key={`${r[0]}.${r[1]}`} to={`/data-dictionary/${r[0]}/#${r[1]}`}>
                <span className="hit-name">
                  <span><Marked text={r[0]} terms={terms} />.</span>
                  <b><Marked text={r[1]} terms={terms} /></b>
                </span>
                <span className="hit-desc"><Marked text={r[3]} terms={terms} /></span>
              </Link>
            ))}
          </div>
        ) : (
          <div id="dict-groups">
            {Object.entries(groups).map(([group, names]) => (
              <section className="dict-group" key={group}>
                <h2 id={slug(group)}>{group}</h2>
                <div className="table-cards">
                  {names.map((name) => {
                    const t = tables[name];
                    return (
                      <Link className="table-card" to={`/data-dictionary/${name}/`} key={name}>
                        <code>{name}</code>
                        <span className="grain">{t.grain}</span>
                        <span className="meta">
                          {t.rows ? `${t.rows.toLocaleString("en-US")} rows · ` : ""}
                          {t.columns} columns
                        </span>
                      </Link>
                    );
                  })}
                </div>
              </section>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
