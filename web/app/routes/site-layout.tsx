import { isRouteErrorResponse, Outlet, useRouteError, useRouteLoaderData } from "react-router";
import type { Route } from "./+types/site-layout";
// The GitHub Pages site's stylesheet, used as is; its fonts are bundled from site/static/fonts/.
import siteCss from "../../../site/static/css/site.css?url";
import { chrome } from "../content.server";
import { SiteFooter, SiteHeader } from "../site/Chrome";
import { NotFound } from "../site/NotFound";

export const links: Route.LinksFunction = () => [{ rel: "stylesheet", href: siteCss }];

export function loader() {
  return chrome();
}

export default function SiteLayout({ loaderData }: Route.ComponentProps) {
  return (
    <>
      <a className="skip" href="#main">Skip to content</a>
      <SiteHeader nav={loaderData.nav} repo={loaderData.repo} />
      <main id="main">
        <Outlet />
      </main>
      <SiteFooter repo={loaderData.repo} />
    </>
  );
}

export function ErrorBoundary() {
  const error = useRouteError();
  const data = useRouteLoaderData<typeof loader>("routes/site-layout");
  const notFound = isRouteErrorResponse(error) && error.status === 404;
  const body = notFound ? (
    <NotFound />
  ) : (
    <div className="wrap not-found">
      <p className="eyebrow">Error</p>
      <h1>Something went wrong</h1>
      <p className="lede">Try the <a href="/">home page</a>.</p>
      {import.meta.env.DEV && error instanceof Error ? <pre>{error.stack}</pre> : null}
    </div>
  );
  if (!data) return <main id="main">{body}</main>;
  return (
    <>
      <SiteHeader nav={data.nav} repo={data.repo} />
      <main id="main">{body}</main>
      <SiteFooter repo={data.repo} />
    </>
  );
}
