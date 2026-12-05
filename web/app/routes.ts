import { type RouteConfig, index, layout, route } from "@react-router/dev/routes";

export default [
  // The SQL viewer fills the window and brings its own styles, so it sits outside the site layout.
  route("query", "routes/query.tsx"),
  route("robots.txt", "routes/robots.ts"),
  route("sitemap.xml", "routes/sitemap.ts"),
  layout("routes/site-layout.tsx", [
    index("routes/home.tsx"),
    route("data-dictionary", "routes/dictionary.tsx"),
    route("data-dictionary/:table", "routes/table.tsx"),
    route(":slug", "routes/page.tsx"),
    route("*", "routes/not-found.tsx"),
  ]),
] satisfies RouteConfig;
