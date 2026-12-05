import { lazy, Suspense, useEffect, useState } from "react";
import type { Route } from "./+types/query";
// The workbench's stylesheets, copied from Dataslope. They are route links (not
// imports) so React Router removes them on the way back to the site's pages,
// whose site.css uses some of the same custom property names.
import playgroundCss from "../workbench/playground.css?url";
import sqlPlaygroundCss from "../workbench/sqlPlayground.css?url";
import lakefrontCss from "../workbench/lakefront.css?url";
import { pageMeta } from "../site/meta";

const LakefrontWorkbench = lazy(() => import("../workbench/LakefrontWorkbench.client"));

export const links: Route.LinksFunction = () => [
  { rel: "stylesheet", href: playgroundCss },
  { rel: "stylesheet", href: sqlPlaygroundCss },
  { rel: "stylesheet", href: lakefrontCss },
];

export const meta: Route.MetaFunction = ({ matches }) =>
  pageMeta(
    {
      title: "SQL viewer",
      description:
        "Query all 43 Lakefront tables with SQLite SQL in the browser. The database is read-only and holds the full dataset.",
      path: "/query/",
    },
    matches,
  );

function Loading() {
  return (
    <div className="playground-root">
      <div className="welcome" data-result-empty="loading">
        <h3>Loading the SQL viewer…</h3>
      </div>
    </div>
  );
}

export default function Query() {
  // The workbench reads localStorage and measures the page, so it renders in the browser only
  // (it is a .client module, which also keeps it out of the Worker bundle).
  const [mounted, setMounted] = useState(false);
  useEffect(() => setMounted(true), []);
  if (!mounted) return <Loading />;
  return (
    <Suspense fallback={<Loading />}>
      <LakefrontWorkbench />
    </Suspense>
  );
}
