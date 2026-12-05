#!/usr/bin/env python3
"""Write the website's content as JSON for the React site in web/.

    python3 web/scripts/export_content.py            # writes web/app/generated/content.json

The pages and the data dictionary come from:

- site/content/*.md: the pages, in Markdown;
- site/dictionary/*.toml: what each table and column means (also the release zips' data_dictionary.csv);
- samples/ and autoins/schema.py: the columns, example values, row counts and keys.

site_content.py (next to this script) renders them: the Markdown, the links from code to the dictionary, the data
model diagram, the territory map and the dictionary checks. This script fails if a table or column in the samples
has no description, a page names a column that does not exist, or the map disagrees with the data.

The answer key is left out entirely: its tables, its columns and the links to them do not appear in the JSON, so
the React site neither documents nor queries them.
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
from pathlib import Path

import site_content as sc

WEB = Path(__file__).resolve().parent.parent
ROOT = WEB.parent
OUT = WEB / "app" / "generated" / "content.json"


PUBLIC = WEB / "public"
BRAND_FILES = {   # brand/logo/<name> -> web/public/<path> (ignored by git)
    "lakefront-logo.svg": "static/lakefront-logo.svg",
    "lakefront-logo-dark.svg": "static/lakefront-logo-dark.svg",
    "social-card.png": "static/social-card.png",
    "favicon.svg": "favicon.svg",
    "favicon.ico": "favicon.ico",
    "apple-touch-icon.png": "apple-touch-icon.png",
}


def copy_brand_files() -> None:
    for name, dest in BRAND_FILES.items():
        target = PUBLIC / dest
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / "brand" / "logo" / name, target)


def toc_entries(tokens: list) -> list[dict]:
    """The top-level headings of a page, as the page template lists them."""
    return [{"id": t["id"], "name": t["name"]} for t in tokens]


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--out", type=Path, default=OUT)
    ap.add_argument("--no-strict", action="store_true", help="warn about dictionary problems instead of failing")
    args = ap.parse_args()
    strict = not args.no_strict

    every_table = sc.load_dictionary(strict)
    answer_key = set(sc.ANSWER_KEY)
    tables = {name: t for name, t in every_table.items() if name not in answer_key}
    for t in tables.values():   # drop links from the answer key into the data tables
        t.referenced_by = [r for r in t.referenced_by if r[0] not in answer_key]
        t.references = [r for r in t.references if r[1] not in answer_key]
    groups = {g: [n for n in names if n in tables] for g, names in sc.GROUPS.items()}
    groups = {g: names for g, names in groups.items() if names}
    leaked = [n for n in tables if n in answer_key] + [g for g in groups if g.startswith("Answer key")]
    if leaked:
        raise SystemExit(f"answer-key tables would be published: {leaked}")

    pages = []
    for path in sorted((sc.SITE / "content").glob("*.md")):
        page = sc.read_page(path)
        body = page.body.replace("<!-- table-list -->", sc.table_list_markdown(tables))
        body = body.replace("%RELEASE%", sc.RELEASE).replace("%REPO%", sc.REPO)
        body_html, toc = sc.render_markdown(body)
        body_html = sc.link_code_refs(body_html, tables, "/")
        body_html = sc.ICON_REF.sub(lambda m: sc.icon(m.group(1)), body_html)
        body_html = body_html.replace("<!-- territory-map -->", sc.territory_map_html())
        body_html = body_html.replace("<!-- data-model-diagram -->",
                                      f'<figure class="diagram">{sc.data_model_svg(tables, "/")}</figure>')
        meta = dict(page.meta)
        if meta.get("lede"):
            meta["lede"] = sc.inline_markdown(meta["lede"])
        pages.append({
            "slug": path.stem,               # "index" is the home page
            "url": "/" + page.url,
            "meta": meta,
            "html": body_html,
            "toc": toc_entries(toc),
        })

    if strict and sc.MAP_PROBLEMS:
        raise SystemExit(f"site/geo/zip_boundaries.geojson disagrees with samples/data/location.csv for ZIP codes "
                         f"{sorted(set(sc.MAP_PROBLEMS))}; rerun site/geo/fetch_zip_boundaries.py with a new build")
    if strict and sc.UNKNOWN_REFS:
        raise SystemExit("Pages name columns that do not exist: " + ", ".join(sorted(sc.UNKNOWN_REFS)))

    nav = [{"title": p["meta"].get("nav_title", p["meta"]["title"]), "href": p["url"],
            "order": float(p["meta"]["nav"]), "button": p["meta"].get("nav_style") == "button"}
           for p in pages if p["meta"].get("nav")]
    nav.append({"title": "Dictionary", "href": "/data-dictionary/", "order": 4.5, "button": False})
    nav.append({"title": "Query", "href": "/query/", "order": 4.7, "button": False})
    nav.sort(key=lambda n: n["order"])

    dictionary = {}
    for t in tables.values():
        dictionary[t.name] = {
            "name": t.name,
            "group": t.group,
            "grain": t.grain,
            "summaryHtml": sc.inline_markdown(t.summary),
            "summaryText": sc.strip_md(t.summary),
            "rows": t.rows,
            "pk": t.pk,
            "samplePath": t.sample_path,
            "references": [{"column": c, "table": r, "refColumn": rc} for c, r, rc in t.references],
            "referencedBy": [{"table": s, "column": c, "refColumn": rc} for s, c, rc in t.referenced_by],
            "columns": [{"name": c.name, "type": c.type, "descriptionHtml": sc.inline_markdown(c.description),
                         "examples": c.examples, "pk": c.pk,
                         "fk": {"table": c.fk[0], "column": c.fk[1]} if c.fk else None}
                        for c in t.columns],
        }
    search_index = [[t.name, c.name, c.type, sc.strip_md(c.description)] for t in tables.values() for c in t.columns]

    content = {
        "repo": sc.REPO,
        "release": sc.RELEASE,
        "nav": nav,
        "stats": sc.site_stats(tables),
        "sun": sc.sun_paths(),
        "icons": {name: sc.icon(name) for name in ("arrow-right",)},
        "groups": groups,
        "pages": {p["slug"]: p for p in pages},
        "dictionary": dictionary,
        "searchIndex": search_index,
    }
    text = json.dumps(content, ensure_ascii=False, separators=(",", ":"))
    if re.search(r"_truth\b|unreported_claim", json.dumps(list(dictionary)) + json.dumps(groups)):
        raise SystemExit("an answer-key table name reached the dictionary")
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(text)
    copy_brand_files()
    out = args.out.resolve()
    shown = out.relative_to(ROOT) if out.is_relative_to(ROOT) else out
    print(f"wrote {len(pages)} pages and {len(dictionary)} dictionary tables to {shown} "
          f"({len(text) / 1024:,.0f} KB)")


if __name__ == "__main__":
    main()
