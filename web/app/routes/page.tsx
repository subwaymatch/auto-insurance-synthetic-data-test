import { data } from "react-router";
import type { Route } from "./+types/page";
import { site } from "../content.server";
import { HtmlContent } from "../site/HtmlContent";
import { pageMeta } from "../site/meta";
import { Toc } from "../site/Toc";

export function loader({ params }: Route.LoaderArgs) {
  const page = params.slug && params.slug !== "index" ? site.pages[params.slug] : undefined;
  if (!page) throw data(null, { status: 404 });
  return { page };
}

export const meta: Route.MetaFunction = ({ loaderData, matches }) =>
  loaderData
    ? pageMeta({ title: loaderData.page.meta.title, description: loaderData.page.meta.description,
        path: loaderData.page.url }, matches)
    : [{ title: "Page not found · Lakefront" }];

export default function ContentPage({ loaderData }: Route.ComponentProps) {
  const { page } = loaderData;
  const { meta } = page;
  const wide = meta.wide === "true";
  const showToc = page.toc.length > 1 && !wide;
  return (
    <div className={`wrap page-grid${showToc ? "" : " no-toc"}${wide ? " wide" : ""}`}>
      <article className="prose">
        <header className="page-head">
          {meta.eyebrow ? <p className="eyebrow">{meta.eyebrow}</p> : null}
          <h1>{meta.title}</h1>
          {meta.lede ? <p className="lede" dangerouslySetInnerHTML={{ __html: meta.lede }} /> : null}
        </header>
        <HtmlContent html={page.html} />
      </article>
      {showToc ? <Toc entries={page.toc} /> : null}
    </div>
  );
}
