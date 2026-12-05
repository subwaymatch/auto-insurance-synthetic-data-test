import { data } from "react-router";
import type { Route } from "./+types/page";
import { erTables, site } from "../content.server";
import { ER_DIAGRAM_MARKER, ErDiagram } from "../site/ErDiagram";
import { HtmlContent } from "../site/HtmlContent";
import { pageMeta } from "../site/meta";
import { Toc } from "../site/Toc";

export function loader({ params }: Route.LoaderArgs) {
  const page = params.slug && params.slug !== "index" ? site.pages[params.slug] : undefined;
  if (!page) throw data(null, { status: 404 });
  // Only a page that places the ER diagram (the data model page) gets the tables it draws.
  const er = page.html.includes(ER_DIAGRAM_MARKER) ? erTables() : null;
  return { page, er };
}

export const meta: Route.MetaFunction = ({ loaderData, matches }) =>
  loaderData
    ? pageMeta({ title: loaderData.page.meta.title, description: loaderData.page.meta.description,
        path: loaderData.page.url }, matches)
    : [{ title: "Page not found · Lakefront" }];

export default function ContentPage({ loaderData }: Route.ComponentProps) {
  const { page, er } = loaderData;
  const { meta } = page;
  const wide = meta.wide === "true";
  const showToc = page.toc.length > 1 && !wide;
  // The ER diagram is a React component, so the page's HTML is rendered in two parts around it.
  const [before, after] = er ? page.html.split(ER_DIAGRAM_MARKER, 2) : [page.html, ""];
  return (
    <div className={`wrap page-grid${showToc ? "" : " no-toc"}${wide ? " wide" : ""}`}>
      <article className="prose">
        <header className="page-head">
          {meta.eyebrow ? <p className="eyebrow">{meta.eyebrow}</p> : null}
          <h1>{meta.title}</h1>
          {meta.lede ? <p className="lede" dangerouslySetInnerHTML={{ __html: meta.lede }} /> : null}
        </header>
        <HtmlContent className="page-body" html={before} />
        {er ? (
          <>
            <ErDiagram tables={er} />
            <HtmlContent className="page-body" html={after} />
          </>
        ) : null}
      </article>
      {showToc ? <Toc entries={page.toc} /> : null}
    </div>
  );
}
