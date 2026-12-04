const SITE_TITLE = "Lakefront: five years of a Chicago auto insurer’s data";
const SITE_DESCRIPTION =
  "Five years of a Chicago-area auto insurer’s data for teaching and analysis: policies, drivers, vehicles, premiums, bills, claims and a general ledger.";

interface RootMatch {
  id: string;
  loaderData?: unknown;
}

/** The page's title, description and social-card tags. `title` is null for the home page. */
export function pageMeta(
  opts: { title: string | null; description?: string; path: string },
  matches: readonly (RootMatch | undefined)[],
) {
  const root = matches.find((m) => m?.id === "root")?.loaderData as { origin?: string } | undefined;
  const origin = root?.origin ?? "";
  const title = opts.title ? `${opts.title} · Lakefront` : SITE_TITLE;
  const description = opts.description || SITE_DESCRIPTION;
  const tags: Record<string, string>[] = [
    { title },
    { name: "description", content: description },
    { property: "og:type", content: "website" },
    { property: "og:site_name", content: "Lakefront" },
    { property: "og:title", content: title },
    { property: "og:description", content: description },
  ];
  if (origin) {
    tags.push(
      { tagName: "link", rel: "canonical", href: origin + opts.path },
      { property: "og:url", content: origin + opts.path },
      { property: "og:image", content: origin + "/static/social-card.png" },
      { name: "twitter:card", content: "summary_large_image" },
    );
  }
  return tags;
}
