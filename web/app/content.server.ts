// The site's pages and data dictionary, written by scripts/export_content.py from site/content/ and
// site/dictionary/. Server-only (".server"), so the whole file never reaches the browser: each route's loader
// sends just what its page needs.
import content from "./generated/content.json";
import type { ErTable, SiteContent } from "./site/types";

export const site = content as unknown as SiteContent;

export function chrome() {
  return { nav: site.nav, repo: site.repo };
}

/** Every table with its columns and keys, for the ER diagram (the descriptions and examples stay behind). */
export function erTables(): ErTable[] {
  return Object.values(site.dictionary).map((t) => ({
    name: t.name,
    group: t.group,
    rows: t.rows,
    columns: t.columns.map((c) => ({ name: c.name, type: c.type, pk: c.pk, fk: c.fk })),
  }));
}
