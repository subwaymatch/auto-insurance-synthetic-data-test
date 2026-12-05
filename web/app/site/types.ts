// Shapes of app/generated/content.json (see scripts/export_content.py).

export interface NavItem {
  title: string;
  href: string;
  order: number;
  button: boolean;
}

export interface PageMeta {
  title: string;
  description?: string;
  eyebrow?: string;
  /** HTML (inline Markdown already rendered). */
  lede?: string;
  layout?: string;
  wide?: string;
  nav?: string;
  nav_title?: string;
  nav_style?: string;
}

export interface Page {
  slug: string;
  url: string;
  meta: PageMeta;
  html: string;
  toc: { id: string; name: string }[];
}

export interface DictColumn {
  name: string;
  type: string;
  descriptionHtml: string;
  examples: string[];
  pk: boolean;
  fk: { table: string; column: string } | null;
}

export interface DictTable {
  name: string;
  group: string;
  grain: string;
  summaryHtml: string;
  summaryText: string;
  rows: number | null;
  pk: string;
  samplePath: string;
  references: { column: string; table: string; refColumn: string }[];
  referencedBy: { table: string; column: string; refColumn: string }[];
  columns: DictColumn[];
}

export interface SiteStats {
  policies: number;
  claims: number;
  tables: number;
  columns: number;
  zips: number;
  drivers: number;
  vehicles: number;
  quotes: number;
  models: number;
}

export interface SiteContent {
  repo: string;
  release: string;
  nav: NavItem[];
  stats: SiteStats;
  sun: { sky: string; lake: string };
  icons: Record<string, string>;
  groups: Record<string, string[]>;
  pages: Record<string, Page>;
  dictionary: Record<string, DictTable>;
  /** [table, column, type, description as plain text] */
  searchIndex: [string, string, string, string][];
}

/** Each table's name, grain, size and group, for the dictionary's lists. */
export interface TableSummary {
  name: string;
  grain: string;
  rows: number | null;
  columns: number;
}

/** A table as the data model page's ER diagram draws it: its columns with their keys. */
export interface ErTable {
  name: string;
  group: string;
  rows: number | null;
  columns: ErColumn[];
}

export interface ErColumn {
  name: string;
  type: string;
  pk: boolean;
  /** The column this one's foreign key points to. */
  fk: { table: string; column: string } | null;
}
