#!/usr/bin/env python3
"""The website's content, as the React site in web/ renders it (scripts/export_content.py writes it to JSON).

Pages are Markdown files in site/content/, each with a short header between --- lines (title, nav order,
description). The data dictionary is built from:

- site/dictionary/*.toml: what each table and column means (written by hand);
- samples/data/: which columns each table has, in order, with example values;
- samples/README.md: how many rows each table has in the default build;
- autoins/schema.py: primary and foreign keys.

load_dictionary() fails if a table or column in the samples has no description, or a description names a column
that no longer exists, so the dictionary cannot drift from the data. The pages' data model diagram, territory map
(site/geo/) and icons (site/icons/) are drawn here too.
"""
from __future__ import annotations

import csv
import html
import importlib.util
import json
import math
import os
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

import markdown

ROOT = Path(__file__).resolve().parents[2]
SITE = ROOT / "site"
REPO = "https://github.com/" + os.environ.get("GITHUB_REPOSITORY", "subwaymatch/lakefront-auto-insurance-dataset")
RELEASE = f"{REPO}/releases/download/latest"
SAMPLES = ROOT / "samples" / "data"

# Which group each table belongs to in the dictionary, in display order.
GROUPS = {
    "Policies and customers": ["policy", "policy_term", "premium_transaction", "quote", "renewal_offer",
                               "customer_contact"],
    "Drivers and vehicles": ["driver", "driver_incident", "insured_vehicle", "vehicle_model_year"],
    "Rating and exposure": ["exposure", "rate_change", "telematics_enrollment", "telematics_score"],
    "Claims": ["claim", "claim_feature", "claim_payment", "claim_reserve_transaction", "claim_assignment",
               "claim_status_history", "siu_referral", "claimant", "coverage", "cause_of_loss",
               "catastrophe", "claim_office", "employee", "vendor"],
    "Billing and distribution": ["billing_invoice", "billing_receipt", "agency", "producer",
                                 "policy_producer_history", "agency_statement", "underwriting_company"],
    "General ledger": ["gl_account", "gl_journal", "ibnr_estimate"],
    "Reinsurance": ["reinsurance_treaty", "reinsurance_cession", "reinsurance_recovery"],
    "Geography": ["location", "zip_demographics"],
    "Answer key (instructors only)": ["policy_truth", "driver_truth", "insured_vehicle_truth", "exposure_truth",
                                      "location_truth", "agency_truth", "claim_feature_truth",
                                      "renewal_offer_truth", "unreported_claim"],
}
ANSWER_KEY = set(GROUPS["Answer key (instructors only)"])

# Repository files that are also pages of the site: links to them stay on the site.
SOURCE_PAGES: dict[str, str] = {}   # e.g. {"docs/limitations.md": "limitations/"} when that page is added

MD_EXTENSIONS = ["tables", "fenced_code", "toc", "attr_list", "md_in_html", "admonition", "footnotes",
                 "sane_lists", "smarty", "def_list"]
MD_CONFIG = {"toc": {"permalink": "#", "permalink_class": "anchor", "permalink_title": "Link to this section",
                     "toc_depth": "2-3"}}


# --------------------------------------------------------------------------- the data dictionary


@dataclass
class Column:
    name: str
    type: str
    description: str
    examples: list[str]
    pk: bool = False
    fk: tuple[str, str] | None = None


@dataclass
class Table:
    name: str
    group: str
    grain: str
    summary: str
    columns: list[Column]
    rows: int | None
    pk: str
    sample_path: str
    references: list[tuple[str, str, str]] = field(default_factory=list)    # (column, table, column)
    referenced_by: list[tuple[str, str, str]] = field(default_factory=list)  # (table, column, column)


def load_schema():
    """autoins/schema.py, loaded on its own so the site needs none of the generator's libraries."""
    spec = importlib.util.spec_from_file_location("schema", ROOT / "autoins" / "schema.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def row_counts() -> dict[str, int]:
    """Rows per table in the default build, from the table in samples/README.md."""
    counts = {}
    for line in (ROOT / "samples" / "README.md").read_text().splitlines():
        m = re.match(r"\| \[`(?:answer_key/)?(\w+)\.csv`\]\(data/.*?\) \| [\d,]+ \| ([\d,]+) \|", line)
        if m:
            counts[m.group(1)] = int(m.group(2).replace(",", ""))
    return counts


def column_type(name: str, values: list[str], text_columns: set[str]) -> str:
    """The type the releases give a column (see scripts/release_formats.py), judged from sample values."""
    if name.endswith("_date") or name.startswith("date_"):
        return "date"
    vals = [v for v in values if v != ""]
    if name in text_columns or not vals:
        return "text"
    if set(vals) <= {"Y", "N"}:
        return "Y/N"
    if all(re.fullmatch(r"-?\d+", v) for v in vals):
        return "integer"
    if all(re.fullmatch(r"-?\d+(\.\d+)?", v) for v in vals):
        return "decimal"
    return "text"


# Columns whose values the dictionary does not quote as examples.
HIDE_EXAMPLES = {("catastrophe", "note")}


def examples(values: list[str], limit=3, width=36) -> list[str]:
    out = []
    for v in values:
        if v and v not in out:
            out.append(v if len(v) <= width else v[: width - 1] + "…")
        if len(out) == limit:
            break
    return out


def load_dictionary(strict: bool) -> dict[str, Table]:
    schema = load_schema()
    described = {}
    for path in sorted((SITE / "dictionary").glob("*.toml")):
        with path.open("rb") as fh:
            for name, spec in tomllib.load(fh).items():
                if name in described:
                    raise SystemExit(f"{path.name}: table {name} is described twice")
                described[name] = spec
    counts = row_counts()
    problems, tables = [], {}
    grouped = {t: g for g, ts in GROUPS.items() for t in ts}
    sample_files = sorted(SAMPLES.glob("*.csv")) + sorted((SAMPLES / "answer_key").glob("*.csv"))
    for path in sample_files:
        name = path.stem
        with path.open(newline="") as fh:
            reader = csv.reader(fh)
            header = next(reader)
            rows = list(reader)
        spec = described.get(name)
        if spec is None:
            problems.append(f"{name}: no description in site/dictionary/")
            spec = {"grain": "", "summary": "", "columns": {}}
        if name not in grouped:
            problems.append(f"{name}: not in any group (GROUPS in web/scripts/site_content.py)")
        docs = spec.get("columns", {})
        problems += [f"{name}.{c}: no description" for c in header if c not in docs]
        problems += [f"{name}.{c}: described but not a column" for c in docs if c not in header]
        fks = schema.FOREIGN_KEYS.get(name, {})
        pk = schema.PRIMARY_KEYS.get(name, "")
        cols = []
        for i, c in enumerate(header):
            values = [r[i] for r in rows if i < len(r)]
            cols.append(Column(c, column_type(c, values, schema.TEXT_COLUMNS), docs.get(c, ""),
                               [] if (name, c) in HIDE_EXAMPLES else examples(values), pk=(c == pk), fk=fks.get(c)))
        tables[name] = Table(name, grouped.get(name, "Other"), spec.get("grain", ""), spec.get("summary", ""),
                             cols, counts.get(name), pk, path.relative_to(ROOT).as_posix())
    problems += [f"{name}: described but there is no such table" for name in described if name not in tables]
    if problems:
        message = "Data dictionary problems:\n  " + "\n  ".join(problems)
        if strict:
            raise SystemExit(message)
        print("warning: " + message)
    for name, t in tables.items():
        for c in t.columns:
            if c.fk and c.fk[0] in tables:
                t.references.append((c.name, c.fk[0], c.fk[1]))
                tables[c.fk[0]].referenced_by.append((name, c.name, c.fk[1]))
    order = [t for ts in GROUPS.values() for t in ts if t in tables]
    order += [t for t in tables if t not in order]
    return {t: tables[t] for t in order}


# --------------------------------------------------------------------------- the data model diagram

# Hand-placed so that every drawn link joins neighboring columns or runs down one column.
DIAGRAM_COLUMNS = [
    ("Sellers and places", ["underwriting_company", "agency", "producer", "agency_statement", "location",
                            "zip_demographics"]),
    ("Policies and money", ["quote", "policy", "customer_contact", "policy_term", "premium_transaction",
                            "renewal_offer", "billing_invoice", "billing_receipt"]),
    ("Who and what is insured", ["telematics_enrollment", "driver", "driver_incident", "insured_vehicle",
                                 "vehicle_model_year", "exposure", "telematics_score"]),
    ("Claims", ["catastrophe", "claim", "claim_feature", "claim_payment", "claim_reserve_transaction"]),
    ("Staff, vendors and ledger", ["claim_office", "employee", "vendor", "gl_account", "gl_journal"]),
]
DIAGRAM_LINKS = [  # (child, parent): the child's foreign key points to the parent
    ("producer", "agency"), ("agency_statement", "agency"), ("zip_demographics", "location"),
    ("policy", "underwriting_company"), ("policy", "agency"), ("policy", "location"),
    ("quote", "policy"), ("customer_contact", "policy"), ("policy_term", "policy"),
    ("premium_transaction", "policy_term"), ("renewal_offer", "policy_term"),
    ("billing_invoice", "policy_term"), ("billing_receipt", "billing_invoice"),
    ("telematics_enrollment", "policy"), ("driver", "policy"), ("insured_vehicle", "policy"),
    ("exposure", "policy_term"), ("driver_incident", "driver"), ("insured_vehicle", "vehicle_model_year"),
    ("exposure", "insured_vehicle"), ("exposure", "driver"), ("telematics_score", "telematics_enrollment"),
    ("claim", "exposure"), ("claim", "catastrophe"), ("claim_feature", "claim"),
    ("claim_payment", "claim_feature"), ("claim_reserve_transaction", "claim_feature"),
    ("claim", "employee"), ("claim_payment", "vendor"), ("employee", "claim_office"),
    ("gl_journal", "gl_account"),
]


def data_model_svg(tables: dict[str, Table], root: str) -> str:
    # Box and text sizes go with .dm-name (13.5px) and .dm-rows (12px) in site.css: the longest name,
    # claim_reserve_transaction, fits the box with 12px to spare on each side.
    box_w, box_h, col_gap, row_gap, top = 232, 48, 64, 26, 48
    step = box_h + row_gap

    def bulge(y1: float, y2: float) -> float:
        """How far a link between two boxes of one column curves out to their left: more the longer it is, so that
        parallel links do not overlap."""
        return 14 + 6 * abs(y2 - y1) / step

    # A same-column link's curve reaches 3/4 of its bulge to the left of the column, so the margins leave room for
    # the first column's longest one (and the dots on the box edges).
    rows = {name: (ci, ri) for ci, (_, names) in enumerate(DIAGRAM_COLUMNS) for ri, name in enumerate(names)}
    first = [bulge(rows[c][1] * step, rows[p][1] * step) for c, p in DIAGRAM_LINKS
             if c in rows and p in rows and rows[c][0] == rows[p][0] == 0]
    left, right = 8 + 0.75 * max(first, default=0), 8
    pos = {}
    for ci, (_, names) in enumerate(DIAGRAM_COLUMNS):
        x = left + ci * (box_w + col_gap)
        for ri, name in enumerate(names):
            pos[name] = (x, top + ri * step, ci)
    width = left + right + len(DIAGRAM_COLUMNS) * box_w + (len(DIAGRAM_COLUMNS) - 1) * col_gap
    height = top + max(len(n) for _, n in DIAGRAM_COLUMNS) * step - row_gap + 8
    parts = []
    for ci, (label, _) in enumerate(DIAGRAM_COLUMNS):
        x = left + ci * (box_w + col_gap)
        parts.append(f'<text class="dm-col" x="{x + 2}" y="22">{html.escape(label)}</text>')
    # Links first, so boxes sit on top of them. Same-column links bulge out on the left.
    for child, parent in DIAGRAM_LINKS:
        if child not in tables or parent not in tables:
            continue
        cx, cy, cc = pos[child]
        px, py, pc = pos[parent]
        if cc == pc:
            y1, y2 = cy + box_h / 2, py + box_h / 2
            b = bulge(y1, y2)
            d = f"M{cx:g} {y1:g}C{cx - b:g} {y1:g} {cx - b:g} {y2:g} {px:g} {y2:g}"
        else:
            if cc > pc:   # parent on the left
                x1, x2 = cx, px + box_w
            else:
                x1, x2 = cx + box_w, px
            y1, y2 = cy + box_h / 2, py + box_h / 2
            mid = (x1 + x2) / 2
            d = f"M{x1:g} {y1:g}C{mid:g} {y1:g} {mid:g} {y2:g} {x2:g} {y2:g}"
        parts.append(f'<path class="dm-link" d="{d}"><title>{child} → {parent}</title></path>')
        ex, ey = (px, py + box_h / 2) if cc == pc else (x2, y2)
        parts.append(f'<circle class="dm-dot" cx="{ex:g}" cy="{ey:g}" r="3"/>')
    for name, (x, y, _) in pos.items():
        t = tables.get(name)
        if t is None:
            continue
        rows_text = f"{t.rows:,} rows" if t.rows else ""
        parts.append(
            f'<a href="{root}data-dictionary/{name}/" class="dm-node"><title>{html.escape(t.grain)}</title>'
            f'<rect x="{x:g}" y="{y:g}" width="{box_w}" height="{box_h}" rx="7"/>'
            f'<text class="dm-name" x="{x + 12:g}" y="{y + 20:g}">{name}</text>'
            f'<text class="dm-rows" x="{x + 12:g}" y="{y + 36.5:g}">{rows_text}</text></a>')
    return (f'<svg class="data-model" viewBox="0 0 {width:g} {height:g}" role="img" '
            f'aria-label="How the main tables link">{"".join(parts)}</svg>')


# --------------------------------------------------------------------------- the territory map

GEO = SITE / "geo" / "zip_boundaries.geojson"
MAP_LABELS = [  # (text, longitude, latitude, class)
    ("McHenry", -88.47, 42.36, ""), ("Lake", -88.03, 42.36, ""), ("Kane", -88.47, 41.96, ""),
    ("DuPage", -88.10, 41.86, ""), ("Cook", -88.02, 42.11, ""), ("Chicago", -87.69, 41.84, ""),
    ("Will", -88.02, 41.40, ""), ("Kendall", -88.47, 41.60, ""), ("Lake Michigan", -87.64, 42.22, "water"),
]
MAP_PROBLEMS: list[str] = []


def territory_map_html() -> str:
    """The ZIP codes shaded by rating territory, with a toggle, a legend, a tooltip and a table."""
    if not GEO.exists():
        return ""
    geo = json.loads(GEO.read_text())
    zips = [f for f in geo["features"] if f["properties"]["kind"] == "zip"]
    counties = [f for f in geo["features"] if f["properties"]["kind"] == "county"]
    # The map stores each ZIP's territories; they must agree with the data (samples hold the first rows).
    by_zip = {f["properties"]["zip_code"]: f["properties"] for f in zips}
    with (SAMPLES / "location.csv").open(newline="") as fh:
        for row in csv.DictReader(fh):
            p = by_zip.get(row["zip_code"])
            if p is None or (p["liability_territory"], p["comprehensive_territory"]) != (
                    row["liability_territory"], row["comprehensive_territory"]):
                MAP_PROBLEMS.append(row["zip_code"])

    pts = [c for f in zips for c in _coords(f["geometry"])]
    lon0, lon1 = min(p[0] for p in pts), max(p[0] for p in pts)
    lat0, lat1 = min(p[1] for p in pts), max(p[1] for p in pts)
    cos = math.cos(math.radians((lat0 + lat1) / 2))
    width, pad = 520, 6
    k = (width - 2 * pad) / ((lon1 - lon0) * cos)
    height = (lat1 - lat0) * k + 2 * pad
    xy = lambda lon, lat: (f"{(lon - lon0) * cos * k + pad:.1f}", f"{(lat1 - lat) * k + pad:.1f}")

    def d(geom):
        polys = [geom["coordinates"]] if geom["type"] == "Polygon" else geom["coordinates"]
        return "".join("M" + " ".join(" ".join(xy(*c)) for c in ring) + "Z" for poly in polys for ring in poly)

    cls = lambda t: (int(t[1:]) + 1) // 2      # T01-T02 -> 1 ... T11-T12 -> 6
    parts = []
    for f in zips:
        p = f["properties"]
        parts.append(f'<path class="z" d="{d(f["geometry"])}" data-zip="{p["zip_code"]}" '
                     f'data-place="{html.escape(p["city"])}, {html.escape(p["county"])}" '
                     f'data-l="{p["liability_territory"]}" data-c="{p["comprehensive_territory"]}" '
                     f'data-lc="{cls(p["liability_territory"])}" data-cc="{cls(p["comprehensive_territory"])}"/>')
    parts += [f'<path class="county" d="{d(f["geometry"])}"/>' for f in counties]
    for text, lon, lat, extra in MAP_LABELS:
        x, y = xy(lon, lat)
        parts.append(f'<text class="map-label {extra}" x="{x}" y="{y}" text-anchor="middle">{text}</text>')
    svg = (f'<svg class="terr-map" data-view="liability" viewBox="0 0 {width} {height:.0f}" role="img" '
           f'aria-label="Lakefront’s rating territories by ZIP code">{"".join(parts)}</svg>')

    legend = "".join(f'<li><i class="sw sw{i}"></i>T{2 * i - 1:02d}–T{2 * i:02d}</li>' for i in range(1, 7))
    rows = "".join(
        f'<tr><td>{p["zip_code"]}</td><td>{html.escape(p["city"])}</td><td>{html.escape(p["county"])}</td>'
        f'<td>{p["liability_territory"]}</td><td>{p["comprehensive_territory"]}</td></tr>'
        for p in sorted((f["properties"] for f in zips), key=lambda p: p["zip_code"]))
    return f"""<figure class="terr-figure">
<div class="terr-body">
  <div class="terr-map-wrap">{svg}<div class="map-tip" hidden></div></div>
  <div class="terr-side">
    <div class="map-toggle" role="group" aria-label="Which territories">
      <button type="button" data-view="liability" aria-pressed="true">Liability</button>
      <button type="button" data-view="comprehensive" aria-pressed="false">Comprehensive</button>
    </div>
    <p class="map-note" data-for="liability">Liability territories group ZIP codes by their crash records.</p>
    <p class="map-note" data-for="comprehensive" hidden>Comprehensive territories group ZIP codes by their vehicle-theft records.</p>
    <ol class="map-legend">{legend}</ol>
    <p class="map-scale"><span>Lower hazard</span><span>Higher hazard</span></p>
    <p class="map-note">Each territory holds about the same number of households with a car. Hover over a ZIP code for its territories.</p>
  </div>
</div>
<details class="map-table"><summary>All {len(zips)} ZIP codes and their territories</summary>
<table><thead><tr><th>ZIP code</th><th>City</th><th>County</th><th>Liability</th><th>Comprehensive</th></tr></thead><tbody>{rows}</tbody></table>
</details>
<figcaption>ZIP code boundaries: US Census Bureau, 2020 ZIP Code Tabulation Areas, simplified.</figcaption>
</figure>"""


def _coords(geom):
    polys = [geom["coordinates"]] if geom["type"] == "Polygon" else geom["coordinates"]
    return [c for poly in polys for ring in poly for c in ring]


# --------------------------------------------------------------------------- pages


@dataclass
class Page:
    source: Path
    url: str                 # "" for the home page, else "name/"
    meta: dict
    body: str                # Markdown


def read_page(path: Path) -> Page:
    text = path.read_text()
    meta = {}
    if text.startswith("---\n"):
        head, text = text[4:].split("\n---\n", 1)
        for line in head.splitlines():
            key, _, value = line.partition(":")
            meta[key.strip()] = value.strip()
    if "source" in meta:   # the body is a file elsewhere in the repository
        src = ROOT / meta["source"]
        body = src.read_text()
        body = re.sub(r"\A# .*\n", "", body)    # the page supplies its own title
        text = text.strip() + "\n\n" + rewrite_repo_links(body, meta["source"])
    url = "" if path.stem == "index" else f"{path.stem}/"
    return Page(path, url, meta, text)


def rewrite_repo_links(body: str, source: str) -> str:
    """Links in a repository Markdown file are relative to it; point them at the site or GitHub."""
    base = Path(source).parent

    def fix(m):
        text, target = m.group(1), m.group(2)
        if re.match(r"[a-z]+:|#|/", target):
            return m.group(0)
        path, _, anchor = target.partition("#")
        resolved = os.path.normpath(base / path).replace(os.sep, "/")
        if resolved in SOURCE_PAGES:
            return f"[{text}](/{SOURCE_PAGES[resolved]}{'#' + anchor if anchor else ''})"
        kind = "tree" if resolved.endswith("/") or "." not in resolved.rsplit("/", 1)[-1] else "blob"
        return f"[{text}]({REPO}/{kind}/main/{resolved}{'#' + anchor if anchor else ''})"

    return re.sub(r"\[([^\]]+)\]\(([^)\s]+)\)", fix, body)


def sun_paths() -> dict:
    """The sun and lake shapes of the logo's favicon (brand/logo/favicon.svg), for the home page's large
    sun: the same drawing, colored by the site's own light and dark themes."""
    d = re.findall(r'<path fill="[^"]+" d="([^"]+)"', (ROOT / "brand" / "logo" / "favicon.svg").read_text())
    return {"sky": d[0], "lake": d[1]}


ICON_REF = re.compile(r"%ICON\(([a-z0-9-]+)\)%")


def icon(name: str) -> str:
    """A Lucide icon from site/icons/ (lucide-static, ISC license), inline and hidden from screen readers."""
    svg = (SITE / "icons" / f"{name}.svg").read_text()
    svg = re.sub(r"<!--.*?-->", "", svg, flags=re.S)
    svg = re.sub(r'\s(width|height)="24"', r' \1="16"', svg)
    svg = re.sub(r"\s+", " ", svg.replace("<svg", '<svg aria-hidden="true"', 1)).strip()
    return svg.replace("> <", "><")


UNKNOWN_REFS: set[str] = set()   # `table.column` in a page where the table has no such column
CODE_REF = re.compile(r"<code>([a-z_]+)(?:\.([a-z_0-9]+))?</code>")
SKIP_BLOCKS = re.compile(r"(<a\b.*?</a>|<pre\b.*?</pre>|<h[1-6]\b.*?</h[1-6]>)", re.S)


def link_code_refs(body: str, tables: dict[str, Table], root: str) -> str:
    """`claim.loss_date` or `policy` in running text becomes a link to the dictionary."""
    def link(m):
        table, col = m.group(1), m.group(2)
        t = tables.get(table)
        if t is None:
            return m.group(0)
        if col and col not in {c.name for c in t.columns}:
            UNKNOWN_REFS.add(f"{table}.{col}")
            return m.group(0)
        href = f"{root}data-dictionary/{table}/" + (f"#{col}" if col else "")
        return f'<a class="ref" href="{href}">{m.group(0)}</a>'

    pieces = SKIP_BLOCKS.split(body)
    return "".join(p if i % 2 else CODE_REF.sub(link, p) for i, p in enumerate(pieces))


def render_markdown(text: str) -> tuple[str, list]:
    md = markdown.Markdown(extensions=MD_EXTENSIONS, extension_configs=MD_CONFIG)
    out = md.convert(text)
    return out, md.toc_tokens


def inline_markdown(text: str) -> str:
    """Markdown for one paragraph or less, without the wrapping <p>."""
    out = markdown.markdown(text, extensions=["smarty"])
    return re.sub(r"\A<p>(.*)</p>\Z", r"\1", out.strip(), flags=re.S)


def strip_md(text: str) -> str:
    return re.sub(r"[`*_]", "", " ".join(text.split()))


def table_list_markdown(tables: dict[str, Table]) -> str:
    lines = []
    for group, names in GROUPS.items():
        present = [tables[n] for n in names if n in tables]
        if not present:
            continue
        lines += [f"**{group}**", "", "| Table | One row per | Rows |", "|---|---|---:|"]
        lines += [f"| `{t.name}` | {t.grain} | {t.rows:,} |" if t.rows else f"| `{t.name}` | {t.grain} | |"
                  for t in present]
        lines.append("")
    return "\n".join(lines)


def site_stats(tables: dict[str, Table]) -> dict:
    rows = lambda t: tables[t].rows if t in tables and tables[t].rows else 0
    data_tables = [t for t in tables if t not in ANSWER_KEY]
    return {"policies": rows("policy"), "claims": rows("claim"), "tables": len(data_tables),
            "columns": sum(len(tables[t].columns) for t in data_tables), "zips": rows("location"),
            "drivers": rows("driver"), "vehicles": rows("insured_vehicle"), "quotes": rows("quote"),
            "models": rows("vehicle_model_year")}

