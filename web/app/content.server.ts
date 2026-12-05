// The site's pages and data dictionary, written by scripts/export_content.py from site/content/ and
// site/dictionary/. Server-only (".server"), so the whole file never reaches the browser: each route's loader
// sends just what its page needs.
import content from "./generated/content.json";
import type { SiteContent } from "./site/types";

export const site = content as unknown as SiteContent;

export function chrome() {
  return { nav: site.nav, repo: site.repo };
}
