import type { Route } from "./+types/sitemap";
import { site } from "../content.server";

export function loader({ request }: Route.LoaderArgs) {
  const origin = new URL(request.url).origin;
  const urls = [
    ...Object.values(site.pages).map((p) => p.url),
    "/data-dictionary/",
    ...Object.keys(site.dictionary).map((t) => `/data-dictionary/${t}/`),
    "/query/",
  ];
  const body =
    '<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n' +
    urls.map((u) => `  <url><loc>${origin}${u}</loc></url>\n`).join("") +
    "</urlset>\n";
  return new Response(body, { headers: { "content-type": "application/xml; charset=utf-8" } });
}
