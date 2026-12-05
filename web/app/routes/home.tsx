import { Link } from "react-router";
import type { Route } from "./+types/home";
import { site } from "../content.server";
import { HtmlContent } from "../site/HtmlContent";
import { pageMeta } from "../site/meta";

export function loader() {
  const page = site.pages.index;
  return { html: page.html, description: page.meta.description, stats: site.stats, sun: site.sun,
    arrow: site.icons["arrow-right"] };
}

export const meta: Route.MetaFunction = ({ loaderData, matches }) =>
  pageMeta({ title: null, description: loaderData?.description, path: "/" }, matches);

const n = (x: number) => x.toLocaleString("en-US");

export default function Home({ loaderData }: Route.ComponentProps) {
  const { stats, sun, html, arrow } = loaderData;
  const Arrow = () => <span dangerouslySetInnerHTML={{ __html: arrow }} style={{ display: "contents" }} />;
  const cards: [string, string, string][] = [
    ["/company/", "The company",
      "Three underwriting companies, 134 agencies, six claim offices and a telematics program: who Lakefront is and how it runs."],
    ["/auto-insurance/", "How auto insurance works",
      "Policies, coverages, premiums, claims and reserves, each tied to the tables and columns that record it."],
    ["/illinois/", "Illinois and Chicago",
      "The state’s insurance laws and the city’s risks that shape the data, from minimum limits to the Kia and Hyundai theft wave."],
    ["/data-model/", "Data model",
      `How the ${stats.tables} tables fit together, which one holds history, and how to join them without double counting.`],
    ["/data-dictionary/", "Data dictionary",
      `Every table and all ${stats.columns} columns: what they mean, their type, their keys and example values.`],
    ["/get-the-data/", "Get the data",
      "CSV, SQLite and Parquet downloads with the same tables, and code to load them in Python, R and SQL."],
  ];
  return (
    <>
      <section className="hero">
        <div className="wrap hero-inner">
          <div className="hero-text">
            <p className="eyebrow">Personal auto insurance, 2022 to 2026</p>
            <h1>Five years inside a Chicago auto insurer</h1>
            <p className="lede">
              Lakefront is a regional carrier writing personal auto insurance in Chicago and its suburbs. Its data holds
              every policy, driver, car, premium, bill and claim from 2022 to 2026, in {stats.tables} linked tables.
            </p>
            <div className="hero-actions">
              <Link className="button primary" to="/data-dictionary/">Browse the Data Dictionary</Link>
              <Link className="button" to="/query/">Query the data</Link>
            </div>
          </div>
          <div className="hero-art" aria-hidden="true">
            <svg viewBox="0 0 32 32">
              <defs><clipPath id="hero-sun"><circle cx="16" cy="16" r="15" /></clipPath></defs>
              <g clipPath="url(#hero-sun)">
                <path className="sun-top" d={sun.sky} />
                <path className="sun-band" d={sun.lake} />
              </g>
            </svg>
          </div>
        </div>
      </section>

      <section className="stats" aria-label="The data in numbers">
        <div className="wrap stats-grid">
          <div><strong>{n(stats.policies)}</strong><span>policies, 2022 to 2026</span></div>
          <div><strong>{n(stats.drivers)}</strong><span>drivers</span></div>
          <div><strong>{n(stats.vehicles)}</strong><span>insured vehicles</span></div>
          <div><strong>{n(stats.claims)}</strong><span>claims</span></div>
          <div><strong>{n(stats.quotes)}</strong><span>quote versions</span></div>
          <div><strong>{stats.tables}</strong><span>linked tables, {stats.columns} columns</span></div>
        </div>
      </section>

      <section className="wrap explore">
        <h2 className="section-title">Start here</h2>
        <div className="cards">
          {cards.map(([href, title, text]) => (
            <Link className="card" to={href} key={href}>
              <h3>{title} <Arrow /></h3>
              <p>{text}</p>
            </Link>
          ))}
        </div>
      </section>

      <HtmlContent as="section" className="wrap home-prose prose" html={html} />
    </>
  );
}
