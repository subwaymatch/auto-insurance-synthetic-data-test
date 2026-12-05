# The website's content

The [website](https://lakefront-dataset.subwaymatch.workers.dev/) is the React app in [`../web/`](../web/README.md).
This folder holds what it shows:

| Path | What it is |
| --- | --- |
| `content/*.md` | The pages, in Markdown, each with a short header between `---` lines (title, nav order, description) |
| `dictionary/*.toml` | What each table and column means, written by hand. Also each release's `data_dictionary.csv` (`scripts/data_dictionary.py`) |
| `geo/` | The ZIP code outlines for the territory map, and the script that fetches them |
| `icons/` | Lucide icons used in the pages (ISC license) |
| `static/css/site.css`, `static/fonts/` | The stylesheet and its self-hosted fonts |

`web/scripts/export_content.py` renders it when the app is built, and fails if a table or column in `samples/`
has no description, a page names a column that does not exist, or the map disagrees with `samples/data/location.csv`.
