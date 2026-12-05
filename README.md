<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="brand/logo/lakefront-logo-dark.svg">
    <img src="brand/logo/lakefront-logo.svg" alt="Lakefront" width="320">
  </picture>
</p>

# Synthetic auto insurance data for Chicago and its suburbs

A seeded generator that produces a realistic personal auto insurance book for one fictional
carrier writing in the seven-county Chicago area (Cook, DuPage, Lake, Will, Kane, McHenry,
Kendall). It replaces an older synthetic dataset whose loss ratio (about 20%) and risk
relationships were not credible. [CHANGELOG.md](CHANGELOG.md) records every step taken to make
the data more realistic, and [docs/limitations.md](docs/limitations.md) collects everything it
still leaves out or simplifies, and what it should and should not be used for.

Everything about people, policies, premiums and claims is simulated. No record describes a
real person. The geography is real (ZIP codes, Census demographics, and Chicago police crash
and vehicle-theft counts), and so are the vehicles (every make, model and model year sold in
the US since 1981, weighted by how often each appears on Chicago's roads) and the calendar
(crashes and thefts follow Chicago's own counts day by day, so Fridays, holidays and snow days
are where they really fell).

**The insurer.** "Lakefront" is a small regional group: three underwriting companies
(preferred, standard and non-standard) selling through 120 independent agencies (most of them small),
14 exclusive agents' offices and direct. The default book writes 43,368 policies over five years (2022
to 2026), about 22,700 of them in force at the end with some 39,200 cars and $58 million of premium a
year: roughly 1% of the area's household vehicles. Read it as the Chicago-area part of a regional
carrier, not a national one.

**Built to look like an operating company's data.** Policies, claims and vehicles carry business
keys (a policy number with check digits, a claim number, a full VIN with a valid check digit), and
the integer keys are the company's system counters. The tables hold records, not totals: paid losses,
reserves and earned premium are worked out from payments, reserve changes and dates of cover. The
extract opens with the claims then open, and its catastrophes are real Chicago-area storms.
Staff, banks and courts work business days only. Discounts are filed as round percentages and are
only roughly right. New customers, installment payers and some agencies cost more than they are
charged. Quotes and new business follow the season and the company's prices against the market's, and
customers who have had a claim leave more often. Every premium is billed and collected, every claim
payment has a payee, a check number and an approver, and a general ledger adds the subledgers up
month by month. Premiums by coverage sit close to Illinois' published averages. See "What a case study
can find".

## Getting the data

The data is published as GitHub releases, not committed to the repository. The `latest`
release is rebuilt automatically whenever the generator changes on `main`:

| | CSV files | SQLite database | Parquet files |
|---|---|---|---|
| Student data | [chicago-auto-insurance-data-latest-csv.zip](https://github.com/subwaymatch/lakefront-auto-insurance-dataset/releases/download/latest/chicago-auto-insurance-data-latest-csv.zip) | [chicago-auto-insurance-data-latest-sqlite.zip](https://github.com/subwaymatch/lakefront-auto-insurance-dataset/releases/download/latest/chicago-auto-insurance-data-latest-sqlite.zip) | [chicago-auto-insurance-data-latest-parquet.zip](https://github.com/subwaymatch/lakefront-auto-insurance-dataset/releases/download/latest/chicago-auto-insurance-data-latest-parquet.zip) |
| Instructor answer key | [chicago-auto-insurance-answer-key-latest-csv.zip](https://github.com/subwaymatch/lakefront-auto-insurance-dataset/releases/download/latest/chicago-auto-insurance-answer-key-latest-csv.zip) | [chicago-auto-insurance-answer-key-latest-sqlite.zip](https://github.com/subwaymatch/lakefront-auto-insurance-dataset/releases/download/latest/chicago-auto-insurance-answer-key-latest-sqlite.zip) | [chicago-auto-insurance-answer-key-latest-parquet.zip](https://github.com/subwaymatch/lakefront-auto-insurance-dataset/releases/download/latest/chicago-auto-insurance-answer-key-latest-parquet.zip) |

All three formats hold the same data. The SQLite database is one file with every table, its primary and
foreign keys declared (see "SQLite database" below); the instructor's database also holds every data
table, linked to the answer key. The Parquet release is one file per table, a quarter of the size of the
CSV files and much quicker to load, with column types already set (see "Parquet files" below). Every zip also carries this README, the changelog and `docs/`; read
[docs/limitations.md](docs/limitations.md) before drawing conclusions from the data.

Versioned releases (`v1.0.0` and so on) are listed on the [releases page](https://github.com/subwaymatch/lakefront-auto-insurance-dataset/releases).
To look at the data without downloading it, browse [`samples/`](samples/README.md): the first 100
rows of every table. The [website](https://lakefront-dataset.subwaymatch.workers.dev/) has the
[data dictionary](https://lakefront-dataset.subwaymatch.workers.dev/data-dictionary/) and a
[SQL viewer](https://lakefront-dataset.subwaymatch.workers.dev/query/) that queries every student table of the `latest`
release in the browser (not the answer key). To build the data yourself, see below.

## Quick start

```bash
pip install -r requirements.txt
```

```bash
python generate.py
```

```bash
python validate.py
```

`generate.py` writes 43 CSV tables to `output/` and an instructor answer key (9 tables and the
rating plan) to `output/answer_key/` in about a minute and a half. `output/` is ignored by git: the
published copy of the data is the releases above. `validate.py` re-reads those files and checks them
for record-level consistency (vehicle lifecycles, what was known when each term was rated, policy
dates, premium accounting, payments, every coverage's limits and deductibles, the vehicle catalog,
the telematics program, identifiers and their check digits, the working calendar, billing against
the premium ledger and the cash, check numbers and payment approvals, and the general ledger against
every subledger) and against the calibration targets, including an approximate comparison with
national figures on their published definitions (the source does not publish every counting rule, so
the match is close but not exact) and with Illinois' average premiums by coverage. `python validate.py
--json figures.json` also writes every calibration band's figure to a file.

| Option | Default | Meaning |
|---|---|---|
| `--seed` | `20250101` | Same seed and options give byte-identical files |
| `--policies` | `43368` | Distinct policies ever written (in-force book plus new business) |
| `--start` | `2022-01-01` | First day simulated |
| `--valuation` | `2026-12-31` | "As of" date of the extract; nothing later is known |
| `--out` | `output/` | Output folder |

The calibration targets are tuned for the default dates. Other windows between 2021 and 2026
work, but may land outside a tolerance band.

Library versions are pinned in `requirements.txt` because a newer numpy or pandas may draw
random numbers or format floats slightly differently, which would change the generated values.

## Releases and samples

`.github/workflows/release.yml` builds the dataset from source, runs the tests and
`validate.py`, and publishes a GitHub release. It runs in three ways:

- **Automatically, on every push to `main`** that changes the generator, its reference data, the
  release scripts or this README: it rebuilds the default configuration and replaces the rolling
  `latest` pre-release, so the download links above always point at the current build. The release
  notes record the commit it was built from.
- **On a version tag**, for a fixed release of the default configuration:

```bash
git tag v1.0.0
```

```bash
git push origin v1.0.0
```

- **By hand**, for another seed, size or set of file formats: open the Actions tab, choose
  "Release dataset", then "Run workflow", and enter a tag (`v1.1.0`, or `1.1.0`: the `v` is added),
  seed, policy count and formats (default `csv,sqlite,parquet`). Re-running for an existing tag replaces
  that release's files.

Each release carries, for each format:

| File | Contents |
|---|---|
| `chicago-auto-insurance-data-<tag>-<format>.zip` | The tables and `data_dictionary.csv`. Give this to students. |
| `chicago-auto-insurance-answer-key-<tag>-<format>.zip` | The answer key's tables and `data_dictionary.csv`. Instructors only. In the SQLite format the database also holds every data table, linked to the answer key, and the dictionary describes them too. |

Each zip holds the data and nothing else but `data_dictionary.csv`, which describes every table and column in it:
one row per table (what one row is, what the table holds, its primary key and row count), then one per column
(its type as the file writes it, its key, and what it means). The descriptions are the website's data
dictionary (`site/dictionary/*.toml`; `scripts/data_dictionary.py` writes the file). This README, the changelog
and `docs/` stay in the repository; the release notes link to them at the commit the release was built from.
`run_summary.json` and the answer key's `rating_plan.json`, which no analysis of the tables needs, are in the
output `generate.py` writes, not in the releases.

The formats are `csv` (one CSV file per table, about 105 MB zipped and 440 MB unzipped), `sqlite`
(one database with every table, about 180 MB zipped and 570 MB unzipped for students; 200 MB
and 630 MB for instructors) and `parquet` (one Parquet file per table, about 80 MB zipped and 105 MB
unzipped; 13 MB and 16 MB for the answer key; these sizes are estimates until the next release is built). The two billing tables are about a third of each. See
"File sizes, and a smaller build for the classroom" below.

and once:

| File | Contents |
|---|---|
| `validation-report-<tag>.txt` | Full output of `validate.py` |
| `SHA256SUMS.txt` | Checksums |

The release's summary on GitHub gives the seed, the period, the policies in it (each counted once, however often
renewed) and the drivers listed on them at any time, the policies in force on the last day with the drivers then on
them (rated and excluded drivers apart: an excluded driver is a household member the policyholder has excluded from
the policy by name, listed but neither rated nor covered), the earned car-years, premium and claims, the loss ratio by accident year, the
frequency and severity of the four main coverages, and the rows of each table.

To package the same files locally:

```bash
python scripts/package_release.py --data output --tag v1.0.0 --validation report.txt --dist dist --formats csv,sqlite,parquet
```

(The Parquet format needs `pip install -r requirements-release.txt`.)

**Adding a format** (Excel and so on) takes one function in
`scripts/release_formats.py`, registered under the format's name, plus its library in
`requirements-release.txt`; the file explains the pattern, and the Parquet exporter is an example. The
workflow then publishes it when its name is listed in the formats input.

The release fails if a test or an integrity check fails. Calibration bands only count for books of
20,000 policies or more; on smaller books they are reported as warnings, because a few hundred
claims are too few to hold them. The same seed and settings give byte-identical files on any
machine with the pinned library versions, so a release can always be rebuilt exactly.

**Provenance.** `run_summary.json` records the seed, size and dates, the row counts, hashes of the CSV
files (`tables_hash` for the data tables, `answer_key_hash` for the answer key, `content_hash` for both;
`hash_method` says how they are computed) and, under `build`, the generator's source revision (and whether
its files had uncommitted changes), the Python, NumPy and pandas versions, a fingerprint of every table's
columns and of each reference file. Nothing in it depends on when or where the run happened.
`validate.py` recomputes the hashes, so a copied output folder can be checked on its own. Releases leave the file
out: their notes give the seed, dates and row counts, their checksums identify the zips, and the same seed and
settings regenerate the same files, with their `run_summary.json`.

**Samples.** `.github/workflows/samples.yml` builds the default dataset and commits the first 100
rows of every CSV file (every table, the answer key and the real portfolio in `real_data/`) to
[`samples/`](samples/README.md), so the data can be browsed on GitHub. It runs on every push to
`main` that changes the generator, its reference data or `real_data/`, and from the Actions tab
("Sample CSVs", "Run workflow"), where another number of rows can be chosen. Locally:

```bash
python scripts/make_samples.py --rows 100 --out samples data=output real_data=real_data
```

### File sizes, and a smaller build for the classroom

The default build is 440 MB of CSV. That is small for Python, R, SQL or Power BI, and awkward for
Excel: `exposure` (456,000 rows, 111 MB), `billing_invoice` (851,000 rows, 98 MB) and
`billing_receipt` (866,000 rows, 56 MB) are most of it, and although no table passes Excel's 1,048,576
rows, the billing tables come close. Three ways to make it lighter without leaving anything out:

- **Parquet, for anyone working in code.** The Parquet release is about 105 MB unzipped (about 80 MB to download)
  and loads every table in half a second, against eight seconds for the CSV files; pandas, R's `arrow`,
  Polars, DuckDB and Power BI read it. Excel does not (see "Parquet files").

- **A smaller book.** `--policies` scales everything together, and a smaller book is still one
  consistent company: the ledger ties, every key resolves, the same findings are there.

```bash
python generate.py --policies 10000 --out classroom
```

  That takes about 45 seconds and writes about 105 MB of CSV (about 25 MB zipped); its largest table has
  about 200,000 rows and the claim table about 7,000. All integrity checks pass. The price is noise: with a quarter of
  the claims, loss ratios and small segments move more from seed to seed, a few agencies have no
  customers, and `validate.py` reports calibration misses as warnings below 20,000 policies. The claims
  department does not shrink with the book: it keeps six offices, each with a supervisor and at least two
  adjusters, so a small book's adjustment expenses run far above the industry's and its companies can need
  more capital than the parent can give; `validate.py` warns on both. The release workflow builds any size from
  the Actions tab (see above).
- **A shorter window.** `--valuation 2024-12-31` keeps three years instead of five, at full size.

| Build | CSV | Zipped CSV | Parquet | Zipped Parquet | Largest table | Claims |
|---|---|---|---|---|---|---|
| Default (43,368 policies) | 440 MB | about 105 MB | about 105 MB | about 80 MB | 866,000 rows | 30,317 |
| `--policies 10000` | about 105 MB | about 25 MB | about 27 MB | about 21 MB | about 200,000 rows | about 7,000 |

## What the default run produces

| | |
|---|---|
| Policies / policy terms | 43,368 / 196,769 (each policy counted once however often it renews; 19,749 of the terms were already in force on the start date) |
| Policies in force at each year end | 19,749 at the start; 20,684 (2022), 19,555 (2023), 20,089 (2024), 21,495 (2025), 22,711 (2026) |
| Drivers / vehicles | 77,509 / 109,867 (3,862 drivers left a policy; 24,507 vehicles traded in or handed back at a lease's end, 5,047 sold, 6,620 destroyed or stolen, 1,166 taken by a leaving driver); on the valuation date 39,235 drivers and 39,125 vehicles on the 22,711 policies in force (a term covering that day) |
| Vehicle models | 819 of the catalog's 1,209 models (57 makes) are insured |
| Exposure rows / premium transactions | 456,626 (26.6% start at a mid-term change) / 273,310 (65,694 endorsements, 1,063 reinstatements) |
| Earned exposure | 176,208 car-years |
| Earned premium | $230.9 million ($1,311 per car-year, $2,235 per policy-year) |
| Claims / coverage features / reserve transactions | 30,317 / 48,421 / 128,618 (6,831 of the claims are roadside assistance calls; 334 are from accidents in 2021, the warm-up year; 42% of closed liability and medical features and 16% of closed physical damage features paid nothing) |
| Claim payments | 71,993 rows, 22,840 of them checks in one unbroken number sequence; 685 vendors; 40 claims staff |
| Quotes | 124,240 quotes in 166,177 versions, of which 18.8% bound (21.2% in 2022, 16.7% in 2024, 20.5% in 2026) and 4.3% declined; 19.6% of the quotes offered bound |
| Renewal offers | 170,783 (153,401 renewed, 11,437 not renewed by the insured, 527 company non-renewals, 1,564 canceled before the renewal date, 3,854 pending at the valuation date) |
| Bills / receipts | 850,919 / 866,139 (831,865 bills paid, 9,218 canceled, 2,629 written off, 7,207 open at the valuation date) |
| Commission | $18.3 million on $261.2 million of written premium (independent agents 11.4%, exclusive agents 8.4%, direct none); 7,871 monthly agency statements |
| General ledger | 37 accounts; 3,305 monthly journals (8,049 lines) for the three companies, each holding the terms written in it; 1,620 bulk reserve estimates; 10 reinsurance treaties; 9 capital contributions from Lakefront Mutual ($6.7 million) |
| Telematics | 12,280 enrollments and 60,452 driving scores; enrolled cars are 14% of car-years in 2022, rising to 26% in 2026 |

### Frequency and severity against national figures, like for like

The national figures are Triple-I's table of ISO data, "Private Passenger Auto Insurance Losses,
2015-2024". Its footnotes define them: paid claims per 100 earned car years, for all limits combined;
bodily injury and property damage severity **include loss adjustment expenses**; collision and
comprehensive are for coverage with a **$500 deductible**; and comprehensive **excludes wind and water
losses** (and includes glass). The comparison below puts this dataset on the same definitions: claims
are counted in the calendar year of their first loss payment, severity is that year's payments over
those claims, liability payments include the expense booked to the claim, collision and comprehensive
use only exposure rows with a $500 deductible, and comprehensive leaves out hail, wind, flood and
catastrophe claims.

**Salvage and subrogation come off collision and comprehensive payments in this comparison.** The table
does not say whether they do, and it matters: a quarter of what is paid on collision claims comes back.
They are taken off here for two reasons. Insurers report recoveries to statistical agents as negative
paid losses. And Verisk's own report on the same data (2024 Executive Insights: Personal Auto) puts
collision severity at a $500 deductible at $6,951 for the year to March 2024, with salvage and
subrogation offsetting 10.1% and 14.0% of collision payments; what is left is about the $5,500 the
table shows. That report's figures are developed accident-year ones, so the match is not exact, and the
reading is an assumption. It is the reading under which the dataset's payments, loss ratios and
Illinois' average premiums (below) agree with each other: compared before recoveries, collision
premiums came out a third below Illinois'.

| Coverage | Year | Claims per 100 car-years | National | Average paid | National |
|---|---|---|---|---|---|
| Bodily injury (with LAE) | 2022 | 0.54 | 0.70 | $18,376 | $24,681 |
| | 2023 | 0.92 | 0.78 | $26,652 | $26,178 |
| | 2024 | 0.91 | 0.80 | $25,240 | $28,278 |
| Property damage (with LAE) | 2022 | 2.95 | 2.54 | $6,040 | $6,024 |
| | 2023 | 3.11 | 2.59 | $6,628 | $6,554 |
| | 2024 | 2.89 | 2.50 | $6,898 | $6,770 |
| Collision ($500 deductible, net of recoveries) | 2022 | 5.92 | 4.48 | $5,498 | $5,377 |
| | 2023 | 6.12 | 4.48 | $5,240 | $5,521 |
| | 2024 | 6.49 | 4.16 | $5,265 | $5,489 |
| Comprehensive ($500 deductible, no wind or water, net of recoveries) | 2022 | 4.70 | 3.78 | $2,204 | $2,175 |
| | 2023 | 4.48 | 4.08 | $2,341 | $2,305 |
| | 2024 | 4.76 | 3.95 | $2,273 | $2,306 |

Over the years held to a band (2022 to 2024; 2023 and 2024 for bodily injury), frequency runs 1.16
times national for bodily injury, 1.17 for property damage, 1.41 for collision and 1.18 for
comprehensive, and severity 0.95, 1.01, 0.98 and 1.00 times national (bodily injury severity is 0.99 on
seed 101: a few large claims move it). `validate.py` prints this table
for any run and holds frequency to 0.85 to 1.45 times national and severity to 0.85 to 1.15 times.

What still differs, and how to read it:

- **Geography.** The national table covers the whole country (less a few states). This book is one
  metropolitan area, so it is tuned to run above national on frequency, most of all for collision.
  National figures set a reasonable scale. They are not a Chicago benchmark or a single carrier's
  experience, and nothing here has been checked against either.
- **Bodily injury in 2022.** The extract holds the claims of 2021, a warm-up year, that were still open
  on its start date or reported later, but nothing from earlier accidents, so the first calendar year's
  payments are still too few (injury claims can take several years to settle). That year is shown but
  not held to a band.
- **Sampling.** A year has about 300 paid bodily injury claims and 700 comprehensive claims in the
  $500 slice, so single-year severities move 10% or more by chance.
- **An older fleet.** Vehicles are about nine years old on average, as on Chicago's roads, so more
  collision claims end as total losses than nationally (32% of paid collision claims, against the 22%
  to 23% of all appraisals that CCC reports for 2024 and 2025; see
  [docs/benchmarks.md](docs/benchmarks.md)).
- **Glass.** Glass claims under full glass cover carry no deductible here and are counted.
- **Counting rules.** The source does not publish how it counts a claim (per claimant or per accident,
  or when a claim counts as paid).

Figures for the accidents in the extract on the dataset's own basis (every deductible and cause, loss
only), which `validate.py` also holds to bands so that the book stays stable from seed to seed: bodily
injury 0.80 paid claims per 100 car-years at $24,322; property damage 2.86 at $6,690; collision 5.54 at
$7,036; comprehensive 6.04 at $3,001. These are not comparable with the national table.
[docs/benchmarks.md](docs/benchmarks.md) lists every benchmark with its source, year, geography and
units, says which ones the generator was tuned to and which were held out, and shows how far each figure
moves across five seeds (`scripts/seed_spread.py`).

### Premiums and coverage against Illinois

The NAIC's Auto Insurance Database gives each state's average premium per insured car-year by coverage
and the share of insured cars carrying collision and comprehensive. Against Illinois:

| | 2022 | 2023 | 2024 | Illinois 2022 | 2023 | 2024 |
|---|---|---|---|---|---|---|
| Liability (bodily injury, property damage, uninsured motorist, medical payments) | $570 | $653 | $741 | $524 | $598 | $649 |
| Collision, per car carrying it | $346 | $408 | $478 | $384 | $440 | $473 |
| Comprehensive, per car carrying it | $173 | $203 | $235 | $172 | $219 | $261 |

Collision is carried on 82.9% of 2023 car-years and comprehensive on 88.0% (Illinois: 82.6% and 87.5%).
Liability runs 11% above the state over the three years, collision 5% below and comprehensive 6% below.
`validate.py` holds each to a band around the state's figure. The book is the Chicago area and one
carrier, not the state, so an exact match is not the aim; the point is that a student comparing these
premiums with public figures finds them in the right place.

What a car is worth drives the physical damage figures. A car's value is its model year's base price
run down a depreciation curve and lifted by each year's used-car prices (the Manheim index: half as
high again as before the pandemic in 2022, a third higher since 2024). The average insured car is worth
$16,100 in 2022 and $15,100 in 2024 (one up to two years old about $32,300, one twelve to fifteen years old
about $6,200); a ten-year-old car about 40% of its base price, more or less by its own condition and odometer.
Paid collision claims average $6,910 ($5,154 for repairs and $10,707 for the 32% that are total losses), with
salvage returning 10.5% and subrogation 13.4% of what is paid (the recovery includes the insured's deductible, which
is passed back to them).

### Loss ratios

Loss ratio by accident year (net incurred losses excluding LAE as of the valuation date, over earned
premium), against industry pure loss ratios (incurred losses excluding LAE over earned premium, direct,
calendar year):

| | 2022 | 2023 | 2024 | 2025 | 2026 |
|---|---|---|---|---|---|
| This dataset, actual | 83.9% | 76.8% | 64.7% | 62.7% | 66.2% |
| This dataset, expected (answer key, free of claim luck; excludes catastrophes) | 78.9% | 72.6% | 64.1% | 62.4% | 63.7% |
| This dataset, catastrophe losses | 0.0% | 4.0% | 2.1% | 0.9% | 6.1% |
| US private passenger auto | 80.2% | 75.4% | 66.1% | 61.5% | 60.4% (Q1) |
| Illinois private passenger auto | 79.6% | 72.8% | 63.4% | 60.1% | |

The book enters 2022 under-priced, as the industry did after pandemic-era rate cuts, and rate
increases (+48% cumulative, close to the industry's +12.1% in 2022, +16.5% in 2023, +7.6% in 2024
and +3.7% in 2025) bring it back. Overall it runs 69.7%, against about 70% for the US and 68% for
Illinois over 2022 to 2025: the expected loss ratio with each year's catastrophes sits within two points of
the industry's each year, and the default seed drew a heavy year in 2022 (seed 101 runs 70.6%
overall). The expected loss ratio plus each year's catastrophe losses is held to the
industry path by `validate.py`. Catastrophes are the real storms of each year (none in 2022; hail in April
2023 and two hailstorms in 2026 cost the most), so they vary from year to year as real ones do.
Telematics discounts take 1.5% off the premium in 2022, rising to 2.9% in 2026, so later years run a
little above the industry figures. The actual figures move several points a year on large injury claims
alone (one standard deviation of a year's bodily injury total is 1.2 to 2.5 points of premium on the default
seed and seed 101). In this run each full year came within 7% of its expected, without catastrophes (2022:
83.9% against 78.9%); other seeds and sizes give different years their luck.
`validate.py` holds each full year's actual loss ratio, without catastrophes, to 0.85 to 1.15 times its
expected one.
The 2026 figure is immature: young injury claims are reserved low and late-reported claims are missing.

These are pure loss ratios. Three different ratios are easy to confuse:

- **Pure loss ratio** (above): losses only.
- **Loss and LAE ratio**: add loss adjustment expense. The expense booked to individual claims in
  this dataset is 4.2% to 5.1% of premium for accident years 2022 to 2024 (the `Expense` rows of
  `claim_payment`, shown beside each year by `validate.py`). The claims department's salaries and benefits
  are booked to no claim; the general ledger carries them (account 5120). With them, calendar-year
  adjustment expenses are 12.0%, 12.1%, 10.0%, 9.9% and 9.3% of earned premium in 2022 to 2026, against
  the industry's 8.7% to 10.2% in 2022 to 2024. Six claim offices are more than a book this size needs, so
  the figure runs a point or two high.
- **Combined ratio**: also adds commissions, other underwriting expenses and dividends. The general
  ledger books commission (about 7% of earned premium), general expenses at an assumed 13% and premium tax, so a
  calendar-year combined ratio can be read from it (see "The general ledger"); it rests on those assumptions, and
  the accident-year figures above are not combined ratios.

Sources: APCIA (2022), S&P Global Market Intelligence (2023 to 2026), Illinois Department of
Insurance market share reports, S&P Global RateWatch, AM Best, Texas DOI Insurance Expense Exhibit (LAE).

### Compared with a real insurer's data

[docs/real_data_comparison.md](docs/real_data_comparison.md) compares the book with a real motor
portfolio (a Spanish insurer, 2015 to 2018, published on Mendeley Data under CC BY 4.0 and kept in
[`real_data/`](real_data/mendeley_motor_portfolio/README.md)). Where the two can fairly be compared,
the synthetic data looks realistic: young and newly licensed drivers, urban vehicles and vehicle value
carry similar relativities, and claim costs and premiums spread in the same way. Installment payers and newer
customers run worse in both books, more strongly in the real one, as does independent-agent business with other
factors held equal, and a
contract with a claim is more likely to end (1.45 times as likely in the real book, 1.43 in this one). It
also lists what the synthetic data still lacks, most of all the messiness of a real extract. Rerun it on
any build:

```bash
python scripts/compare_real_data.py --synthetic output --real real_data/mendeley_motor_portfolio
```

## Tables

Table names are singular nouns and columns are lower-case `snake_case`; a key has the same name in
every table that holds it. [docs/schema_changes.md](docs/schema_changes.md) maps every table and
column of the previous layout (`risk_fact`, `claims_fact`, "Policy Number" and so on) to this one.

| File | One row per | Notes |
|---|---|---|
| `policy` | Policy | Policy number, garaging location and mailing ZIP, agency and producer, company, original inception date, named insured, homeowner, multi-policy and prior-insurance flags, insurance score, payment plan and status, at its latest status |
| `policy_term` | Policy term (6 or 12 months) | The company, payment plan and insurance score the term was written on, dates (including the offer and rating dates), cancellation or non-renewal and its reason, and the premium written at the start of the term |
| `premium_transaction` | Premium transaction | New business, renewal, endorsement, cancellation or reinstatement, with effective and processed dates (the later of the two is the accounting date), the written premium booked, the premium the waiver rule waived, and the commission rate and amount |
| `billing_invoice` | Bill | Each bill sent: paid in full, down payment, installment, endorsement or final balance; issue and due dates, premium, installment and late fees, status (paid, open, canceled, written off), paid and write-off dates |
| `billing_receipt` | Cash movement | Each payment received (with its method), bank draft returned unpaid, and refund, tied to its bill |
| `quote` | Version of a quote | Every new-business quote, bound or not, with its earlier versions: quote number and version, status (bound, not taken, declined, superseded) and decline reason, prospect profile, quoted premium, the competing premium on independent-agent quotes, and the policy it became |
| `driver` | Driver | Driver number and role on the policy, whether rated or excluded, demographics, license state and masked license number, date first licensed; good-student status when added; added and removed dates and reason; SR-22 filing |
| `driver_incident` | Violation or at-fault accident | Motor vehicle record, prior carrier, or the company's own claim (including at-fault claims settled before the extract), with the conviction date and the date the insurer learned of it |
| `vehicle_model_year` | Make, model and model year | 12,176 model years (1981 to 2026) of 1,209 models from 81 makes: body type, size class, segment, fuel, drive, engine, price new, VIN pattern and rating symbols |
| `insured_vehicle` | Insured vehicle | Unit number on the policy, make, model and model year (`vehicle_model_year_id`), VIN and license plate, use, mileage and odometer when it joined, parking, ownership and lienholder, current coverages (including rental, towing, uninsured motorist property damage and gap) and deductibles, added and removed dates, why it left, the vehicle it replaced |
| `exposure` | Policy term, vehicle and endorsement period | Endorsement number and change reason, garaging location, rating date, rated characteristics and discounts (including telematics), the coverage terms in force (limits, deductibles, full glass, rental option, towing, uninsured motorist property damage, gap), full-term premium by coverage, cover dates |
| `telematics_enrollment` | Enrollment in the telematics program | Device, enrollment date, participation discount, when and why it ended |
| `telematics_score` | Vehicle, driver and scoring period | Miles, trips, hard braking, rapid acceleration, speeding, phone use, night driving, the driving score and the discount it earned, and the term it applies to |
| `renewal_offer` | Renewal evaluated (renewed or not) | Offer date, vehicles offered, expiring and renewal premium for a full term, telematics opt-in, underwriting decision, revised offer date, outcome, and the term it renewed into |
| `claim` | Claim | Claim number, loss date and time, report and close dates, status, cause, catastrophe, police report, the insured's share of fault, fraud referral date, denial reason, and the office and adjuster holding it at its close (or on the valuation date) |
| `claim_feature` | Coverage (and injured claimant) on a claim | Feature number, coverage, claimant number and claimant (and the listed driver injured, for the policy's own people), status, open, close and reopen dates, uninsured or underinsured motorist type and the other insurer's payment and its date, injury type, diagnosis code and body part, attorney and suit dates and the attorney's firm, total loss, the day the car was valued, and owner-retained salvage |
| `claim_payment` | Payment or recovery | Loss and expense payments (expense split into DCC and A&O) and salvage and subrogation recoveries, including the tax and fees on a total loss, a deductible passed back to the insured and checks remitted as unclaimed property; payee type and name, vendor, method (check, EFT or deposit), check number, status (cleared, outstanding, voided) and cleared date, and who approved it; supports paid development triangles |
| `claim_reserve_transaction` | Reserve change | Every change to a feature's loss or expense reserve, with the balance after it; with the payments, supports incurred development triangles |
| `claim_assignment`, `claim_status_history` | Handler of a claim over a period; status change of a feature | Who held each claim from its report to its close and why it changed hands (a new claim, a transfer to another office, a desk vacated or filled); each feature's opens, closes and reopenings |
| `siu_referral` | Special investigations file | Investigator, reason for the referral, close date and outcome of each referred claim |
| `claimant` | Claimant outside the policy | Name, sex, date of birth and home ZIP of bodily injury claimants, owners of damaged property and uninsured motorist occupants who are not listed drivers; a few are on two claims |
| `employee` | Claims employee | Adjusters, supervisors, the claims manager and investigators: office, title, hire and termination dates, payment authority, supervisor |
| `vendor` | Vendor | Body shops, glass, rental and towing companies, medical providers, appraisers, law firms, salvage auctions, lienholders and other insurers (all fictional), with type, place and repair-network flag |
| `location` | ZIP code | County, region, rating territories |
| `zip_demographics` | ZIP code | Census age, race and ethnicity, tenure, commuting |
| `agency`, `producer` | Agency; producer | Agency code, channel, place, appointment and termination dates and commission rates; the licensed agents at each agency, its owner first, with start and end dates |
| `policy_producer_history` | Producer servicing a policy over a period | The producer who wrote each agent-written policy and each transfer of it to a colleague when its producer left |
| `agency_statement` | Agency and month | The written premium and commission an agency's business booked in the month, and the day the commission was paid |
| `gl_account` | General ledger account | The chart of accounts (37 accounts): number, name, type, normal balance, financial statement |
| `gl_journal` | Journal line | Monthly journal entries by underwriting company: accounting period, posting date, journal type, the subledger table it summarizes, account, debit and credit |
| `ibnr_estimate` | Month end, company, coverage group and accident year | The bulk reserve estimate behind the ledger: earned premium, reported incurred, a priori loss ratio, share reported and the IBNR estimate |
| `reinsurance_treaty`, `reinsurance_cession`, `reinsurance_recovery` | Treaty; treaty, company and month; recovery | A quota share and a catastrophe excess of loss: their terms, the premium, commission and reserves ceded each month, and each recovery with the claim payment or catastrophe behind it |
| `underwriting_company`, `claim_office` | | Fictional names; each company's code and NAIC-style number |
| `coverage`, `cause_of_loss` | Coverage; cause of loss | The name of each `coverage_code` and the description of each `cause_of_loss` |
| `catastrophe` | Catastrophe | Ten real storms from NOAA's Storm Events Database (hail, derechos and flash floods); the claims on them are simulated |
| `rate_change` | Rate change | Filed overall changes |
| `customer_contact` | Customer contact | Tied to renewals, transfers between the group's companies (`Notice of Transfer`), policy changes, billing (past-due and cancellation notices), cancellations, reinstatements and claims |

Keys: `policy_id`, `policy_term_id`, `driver_id`, `insured_vehicle_id`, `vehicle_model_year_id`,
`location_id`, `exposure_id`, `claim_id`, `claim_feature_id`, `enrollment_id`, `renewal_offer_id`, `agency_id`,
`producer_id`, `company_id`, `claim_office_id`, `employee_id`, `vendor_id`, `invoice_id`, `statement_id`,
`account_number`. A claim's
`involved_driver_id` is the insured driver involved (in a crash or a collision with an animal) or, for a loss with
no driver (a parked car, a theft, the weather), the named insured on the loss date. `autoins/schema.py` lists every
table's primary key and every foreign key; the SQLite release declares them.

**Records, not totals.** As in an insurer's own systems, the tables hold the records (payments, reserve
changes, premium transactions, dates of cover) and not the totals an analyst works out from them: a
feature's paid loss and case reserve, a term's earned premium, a row's earned car-years, a policy's count of
cars. The website's data model page (`site/content/data-model.md`, "Working out totals") gives two SQLite
views that rebuild them, `earned` and `loss_run`, and `rebuild` in `validate.py` does the same in pandas.
[docs/schema_changes.md](docs/schema_changes.md) lists every column that was removed and how to rebuild it.

### Identifiers

Each record has two kinds of identifier, as in an insurer's warehouse:

- **Integer keys** (`..._id`) join the tables. They are the company's system counters, not row numbers.
  Lakefront was founded in 2000, and its policy, driver, vehicle, exposure, premium transaction, agency,
  producer, statement, general ledger and employee keys count from then; billing keys from July 2008,
  claim keys from October 2012, quote keys from March 2014, customer correspondence from January 2016
  (`contact_id` is `CM` and nine digits) and telematics from April 2018; vendor keys are undated. The rest
  of the company draws from the same counters, so keys start far above 1, have gaps, and rise with the day
  each record was created: a policy by the day it was written, a term by the day it was offered, a driver
  or vehicle by the day it joined, an exposure row by the day it was rated, a claim by the day it was
  reported. They say nothing else about a record. Reference tables (`location`, `vehicle_model_year`,
  `underwriting_company`, `claim_office`) keep their own codes.
- **Business keys** are what the company prints on documents:

| Key | Example | How it is built |
|---|---|---|
| `policy.policy_number` | `0830512-LFM-47` | A seven-digit serial issued in the order policies were written (the company issues them at a steady rate, so numbers track dates, with gaps for business outside this book), the underwriting company's code (`LFP`, `LFM`, `PPC`) and two check digits: read the letters as A = 10 to Z = 35, and the whole number leaves 1 when divided by 97, as an IBAN does |
| `quote.quote_number` | `Q24-0067681` | Year and a sequence |
| `claim.claim_number`, `claim_feature.feature_number` | `24-0022944`, `24-0022944-02` | Report year and a sequence; a feature adds its number on the claim |
| `insured_vehicle.vin` | `0B1PVGZY12M415986` | The catalog's 10-character pattern, a plant letter and a serial, with the standard check digit in position 9 (49 CFR 565). Position 1 is `0`, which no real manufacturer uses, so no VIN is a real car's |
| `insured_vehicle.unit_number`, `driver.driver_number` | `1`, `2` | Order on the policy |
| `driver.license_number_masked` | `M***-****-*725` | Masked, as analytic extracts hold it. It is not computed the way Illinois computes a real license number (from name, birth date and sex), so no synthetic driver carries a real person's number |
| `agency.agency_code`, `producer.producer_code` | `IL-04417`, `IL-04417-02` | |
| `claim_payment.check_number` | `3418207` | One unbroken sequence in the order checks were cut |
| `billing_invoice.invoice_number` | `INV-24-000512345` | Year and a sequence |

### Parquet files

The `parquet` release format is a zip of one Parquet file per table, named as the CSV files are
(`policy.parquet`, `exposure.parquet`, `claim.parquet` and so on; a Parquet file holds one table). The
data is the same; what differs is that the columns arrive typed:

- **Whole numbers** are 64-bit integers, null where blank, so a key that is sometimes blank
  (`quote.policy_id`, `policy.producer_id`) stays an integer.
- **Dates** (every column named `..._date` or `date_...`) are dates, not text. `claim.loss_time` and the
  ledger's `accounting_period` and `agency_statement.statement_month` stay text.
- **Amounts and rates** are doubles; **flags, codes and ZIP codes** are text.
- **Keys are not declared**: Parquet has no way to. The key list under "Tables" and `autoins/schema.py`
  say how the tables join; the SQLite database is the format that enforces it.

In Python, ask pandas to keep those types (by default it turns dates into plain objects and integers
with blanks into decimals):

```python
import pandas as pd
claim = pd.read_parquet("claim.parquet", dtype_backend="pyarrow")
claim.loss_date.dt.year.value_counts()
```

In R, `arrow::read_parquet("claim.parquet")` gives dates as `Date`. DuckDB and Polars read the files as
they are (`SELECT * FROM 'claim.parquet'`). The files use Snappy compression, which every Parquet
reader supports.

### SQLite database

The `sqlite` release format puts every table in one SQLite file, which any SQL tool opens (the `sqlite3`
command line, DB Browser for SQLite, DBeaver, DuckDB, Python's `sqlite3`, R's `RSQLite`):

- **Primary keys.** Every table has one, usually its `..._id` column (`zip_demographics` is keyed by
  `zip_code`, `rate_change` by `effective_date`, `billing_receipt` by `receipt_id`, the answer key's
  `unreported_claim` by `unreported_claim_id`).
- **Foreign keys.** Every reference is declared, for example `claim.exposure_id` references
  `exposure.exposure_id` and `insured_vehicle.replaces_insured_vehicle_id` references
  `insured_vehicle.insured_vehicle_id`, so database tools draw the diagram, and every foreign-key column
  is indexed for fast joins. The build runs SQLite's `foreign_key_check` and `integrity_check` and fails
  if any reference does not resolve. A blank reference (a quote that never became a policy) is `NULL`.
- **Types.** Whole numbers are `INTEGER`, amounts and rates `REAL`, and dates (ISO `YYYY-MM-DD`), flags
  (`Y`/`N`), codes and ZIP codes `TEXT`.
- **Enforcement.** SQLite checks foreign keys on changes only when a connection asks:
  `PRAGMA foreign_keys = ON;`.
- **The instructor's database** holds every data table and the answer key in one file, linked: for
  example `exposure_truth.exposure_id` references `exposure.exposure_id`.

```sql
-- uses the earned view from the website's data model page ("Working out totals")
SELECT l.region, SUM(x.car_years) AS car_years, SUM(x.earned_premium) AS premium
FROM exposure AS e
JOIN earned AS x ON x.exposure_id = e.exposure_id
JOIN location AS l ON l.location_id = e.location_id
GROUP BY l.region;
```

**Current versus historical values.** The dimensions describe each policy, driver and vehicle as it
stands at its latest status: on the valuation date if the policy is in force, otherwise on its last day
of cover. That covers `policy` (location, homeowner, named insured, payment plan) and the coverages on
`insured_vehicle`. `exposure` is the effective-dated record: each row keeps the location, rated
characteristics, limits, deductibles, full glass, rental option, towing and telematics discount that were
in force for its dates. Use it, through `exposure_id`, for anything historical. Joining a claim straight
to `policy` gives today's address, not the one on the loss date. The cars on a policy on any date are its
`insured_vehicle` rows added by then and not yet removed; the cars at a term's start are its endorsement 0
rows in `exposure`.

**Vehicles.** `vehicle_model_year` is a catalog, like the vehicle tables insurers license: one row for
every make, model and model year, whether or not this book insures one, including rare and exotic
models. Price new (`msrp`), the VIN pattern and both rating symbols belong to the model year, so they
live there; an insured vehicle points to its row, and an exposure row reaches it through
`insured_vehicle_id`. `exposure.vehicle_value` is the vehicle's actual cash value when rated.

## How it works

1. **Geography.** 290 real ZIP codes with Census demographics. Each has a crash hazard index
   and a theft hazard index (see "Sources").
2. **Households.** Policies are placed in ZIPs in proportion to vehicle-owning households.
   Drivers, vehicles and coverages are drawn from each ZIP's age, income, vehicle and
   commuting profile. Names follow the ZIP's Census make-up (see "Geography, names and race").
   Each household also has a hidden **stability**: how settled it is. Settled households own
   their homes, bundle other policies, have had continuous insurance, pay in full and stay
   longer, and they claim less and miss fewer payments (see "Hidden traits").
3. **Vehicles.** Each car's model year comes from a vehicle-age distribution tuned to the cars on
   Chicago's roads, thinning out for the oldest cars as scrappage does (so none pile up at the
   catalog's first model year, 1981); its make and model are drawn among those sold that year, in
   proportion to how often they appear in Chicago crash records, with luxury and electric models
   commoner in richer households and pickups commoner where it is less dense (see "The vehicle
   catalog"). A car bought during the extract is new a little over a quarter of the time (more often in a
   richer household; the newest model year on sale, the next year's from October), as in the national
   market; a used one is about as old as the car it replaces. About one new policy in twenty starts with a car
   bought new the day it was written (more in a richer household). About a fifth of new cars are leased, and a
   household handing a lease back usually takes another new car, leased again about half the time. Lenders
   write no loan under $5,000 and shorter loans on older cars.
4. **True risk.** Every driver has a hidden risk factor. Claim frequency depends on it and on
   age, experience, mileage, vehicle, parking and ZIP, on the household's stability, on the channel
   and agency the policy came through, and on how new the customer is. Prior violations and
   accidents are generated from the same hidden factor, so they predict claims, imperfectly.
5. **Rating plan.** Premiums come from a rating plan that only sees what an insurer would see.
   Its discounts are filed as round percentages; the rest is fitted to the company's (simulated)
   claims experience with credibility, then deliberately distorted (see "The rating plan" and "What a
   case study can find").
6. **Policy life.** Each term is rated at the rate level in force, on a rating date before it
   starts (or on its first day, for a renewal the customer changes at the renewal), using only what the
   insurer knows by then. Customers renew or leave (more often
   after a price increase, after a claim, and when the company is dearer than the market) or cancel
   mid-term. New customers arrive as households shop and the company's quotes win them (see "The
   market"). During a term households move, buy, sell and
   trade cars, add newly licensed teenagers and new spouses, and lose drivers who move out,
   divorce or die; each change is an endorsement that re-rates the policy from that day. A lease
   ends when it matures: the car is handed back and replaced, kept a few months on an extension, or
   bought. A paid-off loan or a buyout is recorded at the first renewal offered on or after it (a car or
   policy that ends first ends as bought); at renewal older cars drop collision and some customers raise
   deductibles.
7. **Telematics.** Customers are offered a usage-based program, Lakefront DriveCheck, when a
   policy is written and at each renewal. Safer drivers are likelier to join; members are scored on
   their driving and earn renewal discounts (see "Telematics").
8. **Claims.** Losses are simulated by cause, on days that follow Chicago's daily crash and theft
   counts, then split into coverages with limits and deductibles applied. Each claim is developed
   as it happens: report and close dates, payments, expenses, salvage, subrogation, occasional
   reopenings, and a case reserve if still open. The opening terms' months before the start date (2021,
   a warm-up year) are simulated too, so the extract opens with claims still open; catastrophes are real
   storms (see "Dates and timing" and "Assumptions and limits").
9. **The working calendar.** Staff, banks and courts work business days: payments, closes, reserve
   reviews, suits, convictions, renewal offers and letters never fall on a weekend or a holiday
   (see "The working calendar").
10. **Billing and payments.** Every premium transaction is billed and collected (see "Billing and
    commission"), and every claim payment gets a payee, a method, a check number and an approver
    (see "Claim payments, vendors and staff").
11. **Identifiers.** Business keys are issued, and integer keys are taken from the company's system
    counters in the order records were created (see "Identifiers").
12. **General ledger.** The premium, billing, commission and claim subledgers are summarized into
    monthly journal entries, with the claims department's pay, general expenses, premium tax, investment
    income, the bulk reserve, reinsurance and the parent's capital (see "The general ledger").
13. **Valuation cut-off.** Payments after the valuation date have not happened, and claims not
    yet reported are left out, as in a real extract.

### The rating plan

`answer_key/rating_plan.json`, in the output `generate.py` writes (the releases leave it out), holds the whole plan.
Two kinds of factor make it up:

- **Filed discounts and surcharges** (`autoins/config.py`, `FILED_DISCOUNTS`) are round percentages, as
  carriers file them, and are not fitted to anything:

| Factor | Filed | Applies to | What the risk would justify (bodily injury) |
|---|---|---|---|
| Multi-car | 10% discount | Liability, medical, collision, comprehensive | 6% |
| Multi-policy | 8% discount | The same | 6% |
| Homeowner | 5% discount | Liability, medical, collision | 1% |
| Paid in full | 6% discount | Liability, medical, collision, comprehensive | 10% |
| No prior insurance | 8% surcharge | Liability, medical, collision | 0.4%: the company these customers are placed with already charges for nearly all of it |
| Tenure | 2%, 4% and 6% off at 1, 3 and 6 years | Liability, medical, collision, comprehensive | 12%, 17% and 23% |
| Good student | 10% discount | Bodily injury, property damage, medical, collision | 6% |
| Married | 5% discount | The same | None (1% more) |

  "What the risk would justify" is `relativities_indicated` in the same file: every factor fitted freely to
  the true expected cost. A discount is a finding when the two differ.
- **Everything else** (driver class, record, insurance score, company, vehicle, mileage, use, territory) is
  fitted around the filed discounts by minimum bias to the company's claims experience, then the planted
  distortions are applied (young drivers and drivers over 75 under-priced, mileage relativities flattened).
  The experience is simulated: three years of claims on the book as first written, drawn around the true
  expected costs (Poisson claim counts, gamma-distributed claim sizes). Each level's fitted relativity is
  credibility-weighted with a bureau relativity, by limited-fluctuation credibility (full credibility at
  1,082 claims times one plus the squared coefficient of variation of claim size); the bureau's is what the
  true costs indicate, off by a random 5%, since an industry book is not this book. The base rates come from
  the whole book's experience. So the plan carries the estimation error of a real one: sparse levels lean on
  the bureau, and well-populated ones on the company's own luck. `relativities_before_distortion` is the
  fitted plan, `relativities_indicated` what each level is truly worth.

### The vehicle catalog

`reference/vehicle_catalogue.csv` (published as `vehicle_model_year`) is built by
`scripts/build_vehicle_catalogue.py` from public data:

- **Which models exist.** The EPA and Department of Energy fuel economy list (fueleconomy.gov) has
  every light-duty car, SUV, pickup and passenger van sold in the US, by model year, with its size
  class, drive, engine and fuel. Its names are cleaned (2WD and 4WD versions and trims merged; cargo
  vans, hearses, limousines and test codes dropped; battery-electric versions of petrol models, such
  as the Kona Electric or F-150 Lightning, kept as their own models). Heavier vehicles EPA does not
  list (heavy-duty pickups, Hummer H1 and H2, Ford Excursion) come from
  `reference/vehicle_supplement.csv`. The catalog runs from model year 1981, the first with the
  17-character VIN, to 2026. EPA's list starts in 1984, so for 1981 to 1983 each model it lists in 1984 is
  carried back with its 1984 specifications: models dropped before 1984 are missing. Cars that old are
  rare on the road (well under 1% of those in Chicago's crashes).
- **How common each is.** The City of Chicago's Traffic Crashes - Vehicles records (2021 to 2025) give
  the make, model and model year of about 1.1 million vehicles in crashes. Only vehicles in personal
  use are counted (police cars, taxis, buses and delivery vans would otherwise inflate the Explorer,
  the Crown Victoria and the Transit). Each record is matched to a catalog model and year; records
  naming a model the pick list lacks, or no model, are shared among the make's models the records never
  name, in proportion to a sales prior. A model's share of its model year is smoothed over neighboring
  years, and models the records never mention keep a small floor weight, so even a Ferrari can turn up.
- **Prices and theft.** `reference/vehicle_curation.csv` holds approximate base prices (in 2024
  dollars) for about 900 models, theft factors shaped on published theft rankings, and corrections where
  EPA files a crossover as a car. Other models are priced from their class, make and engine. Each model
  year's price new grows 2.4% a year toward 2024.
- **Segments.** Seven rating segments (economy, mainstream, luxury, truck, sports, electric, minivan)
  come from size class, make, price and fuel; full-size body-on-frame SUVs rate with trucks.

To rebuild it (needs network access):

```bash
python scripts/fetch_public_data.py --only vehicles
```

```bash
python scripts/build_vehicle_catalogue.py
```

### Telematics

Lakefront DriveCheck (`autoins/telematics.py`) is a voluntary usage-based insurance program of the
kind most US insurers now run:

- **Joining.** The program is offered when a policy is written and at each renewal. About a fifth of
  new customers join in 2022, rising to 30% by 2025; existing customers join at about 2% a renewal.
  Households with a lower true at-fault propensity, younger named insureds and direct customers are
  likelier to join, so members are safer than average before any discount: favorable selection.
  Every quote offers it too: `quote.telematics_opt_in` shows who said yes, bound or not, and those
  quotes carry the participation discount.
- **Devices.** A phone app (most new members by 2026), a plug-in device or a windshield beacon, on
  every car on the policy.
- **Discounts.** 5% from the day a policy joins. At each rating date every monitored car on the
  policy that day is scored (1 to 100) on its driving since the last score: miles and trips, hard
  braking and rapid acceleration per 100 miles (whole events over the whole miles driven, so a short
  period can show none; the score reads them with the average driver's rate over the first 100 miles), the share of driving well over the speed limit, phone
  handling and late-night driving. The score earns a discount from the term being rated: none at 45 or
  below, rising evenly to 30% at 95 and above. Scores never raise the premium. A car added mid-term is
  monitored from the next renewal.
- **One score, one driver.** A score is the driving of the driver assigned to the car at the time (the
  exposure rows' rated driver). If the car's driver changed during the scoring period, the period is
  split there and each part scored as its own driver's (a part under 45 days earns no score); the car's
  discount is the average of the discounts its parts earned, weighted by days and rounded half up to a
  whole percent, or 5% if no part was monitored long enough.
- **Leaving.** About one member in ten leaves the program each year, more after poor scores; they keep
  the rated discount until the next renewal and are not offered the program again for two years.
- **What the device sees.** The metrics are noisy readings of the assigned driver's true at-fault
  propensity at the time and of the car's true annual mileage, which the customer usually under-reports. So the
  score carries risk the rating plan cannot see. A trip averages about 10.5 miles at 28.5 miles a day (2017
  National Household Travel Survey) and is longer on a car driven further, so a car makes a median of 2.4
  trips a day and few make more than five.
- **Behavior.** Being monitored makes people drive a little more carefully: at-fault crash frequency
  is 7% lower while a car is enrolled. The answer key's expected losses include it.

### Hidden traits

Three things the insurer cannot see drive much of what a case study can find. All are in the answer key.

- **Household stability** (`policy_truth.stability`, standard normal apart from the shifts below). It lowers
  claim frequency (about 26% per unit), raises the chance of renewing and of paying on time, and makes a
  household likelier to own its home, bundle, have had prior insurance, pay in full and, in the book in force
  at the start, to have been a customer for longer. The book in force at the start is more stable than new
  business (it has been selected by years of renewals), and exclusive-agent customers more than direct ones.
- **New customers claim more.** For the first weeks of a policy there is a burst of claims (damage that was
  already there, claims soon after buying cover), and for two or three years a slower fade as customers who
  shopped around settle in. Claims per 100 policy-years run 35.1 in a new policy's first 30 days, 31 to 35 for
  the rest of its first year and about 29 to 30 after that. The rating plan sees only its loyalty discount.
- **Agencies differ.** Each agency writes a better or worse book than its rating variables show
  (`agency_truth.book_quality_factor`), and keeps its customers better or worse (`retention_effect`).
  Independent agents place somewhat harder risks; direct customers shop more at renewal. Agencies also
  differ greatly in size, as a carrier's appointments do: the 120 independent agencies have a median of 48
  policies in force and the largest has 502; they wrote $24.2 million in 2026, a mean of $202,000 and a
  median of $129,000 each, and the largest tenth wrote 36% of it. The 14 exclusive agents' offices average
  438 policies. An independent agency is named for its owner, its town or a trade name; an exclusive
  agent's office carries the agent's name, and that person is its first producer.

### The working calendar

- **Losses** fall on days in proportion to Chicago's daily counts of crashes and of vehicle thefts
  (`reference/daily_index.csv`): 16.2% of crash claims happen on a Friday and 12.5% on a Sunday, and real
  bad-weather days stand out (22 crash claims on 14 January 2026, the worst day in Chicago's counts,
  against 5.6 on an average day). `claim.loss_time` is the time the insured reported: crashes peak in the
  late afternoon, thefts overnight, and minutes bunch on the hour and half hour.
- **First notice** arrives every day, but about half of a weekend's or a holiday's is held over: 21% of
  claims are reported on a Monday and 16% at a weekend.
- **Business days only** (weekdays that are not US federal holidays or the day after Thanksgiving): claim
  payments and their clearing, file closes, reserve reviews, suits, fraud referrals, convictions and their
  posting to the driving record, SR-22 filings, renewal offers, keyed policy changes and letters. Work that
  falls due on a weekend is spread over the following week, not piled on the Monday. Staff also phone
  customers on Saturdays that are not holidays, so a call due on a holiday Friday goes out the next day.
- **Quotes and new policies**: agents quote on weekdays (5.2% of agent quotes on a Saturday, 1.5% on a Sunday);
  the website quotes every day. 8.9% of new policies start on the 1st of a month.
- **Not on the calendar**: loss dates of other causes (glass, animal, weather, vandalism) follow monthly
  seasonality only, and there is no month-end or quarter-end bunching of closes or reserve changes.

### Billing and commission

`autoins/billing.py` turns the premium ledger into bills and cash.

- **Plans.** Paid in full: one bill. Monthly (by bank draft, "EFT", or by bill): one installment a month, six
  or twelve. A new policy's first bill (paid in full, or the first installment) goes out with the quote and is
  due on its effective date. A renewal's goes out on the renewal date, when the renewal is written, at the
  premium rated last (the offer's, a revised offer's, or the one rated that day for changes the customer made
  at the renewal), and is due 10 days later (ASSUMED), or that day by bank draft. The other installments fall
  due on the anniversary day of each month, each issued 20 days ahead but never before the one before it has
  fallen due, so a household has one bill out at a time and nothing of a renewal is billed before it takes effect.
  Installments after the first carry a fee ($2 by draft, $5 by bill). A customer can change plan at
  a renewal (2% to 3% of renewals do): `policy_term.payment_plan` is the plan each term was billed on, and
  `policy.payment_plan` the latest.
- **Changes.** An endorsement re-spreads the balance still to bill evenly over the installments not yet
  issued; a balance too small to split (under $25 an installment) goes on the next one alone, and a return
  larger than the balance is refunded. With no installment left, or on the paid-in-full plan, an
  additional premium is billed on its own and a return premium refunded. A refund goes out once the bills
  already sent are paid and the premium received covers it, so a term's cash never goes below zero.
- **The waiver rule.** Nobody is billed or refunded a few dollars. A change or a cancellation whose additional
  or return premium is under $5 is written at nothing, and one that would leave less than $5 on the account
  either way is written for the amount that settles it exactly; `premium_transaction.waived_premium` holds
  what was waived, so `written_premium + waived_premium` is the pro rata amount. No bill and no refund check is
  under $5.
- **Paying.** Drafts are taken on the due date (the next business day at a weekend). Other customers pay by
  card, online bank payment, check or through their agent, most a few days early (a check, including one for a
  final balance, is banked on a business day); 3.2% of bills are paid
  more than five days late and carry a $10 late fee (a household paying in full pays within six days of the
  due date, before a notice of cancellation would go, fewer each day late: the same falling curve as other
  late payers, cut at the sixth day). About 1% of drafts are returned unpaid and collected
  again with a $25 fee; each brings a returned-payment notice and a notice of cancellation the day it comes back,
  withdrawn when the draft taken again clears. Less stable households pay late more often.
- **Non-payment.** A cancellation for non-payment is an installment that was billed and never paid: a
  past-due notice four days after the due date, a notice of cancellation at seven (each mailed on the next
  business day, and only if the bill is still unpaid then), and cover ends three
  to four weeks after the due date. A missed bank draft is attempted on the due date and returned, and
  its returned-payment notice and notice of cancellation go out the day it comes back. Either way the
  notice of cancellation is mailed at least ten days before cover ends, as Illinois requires (215 ILCS
  5/143.15); a policy that ended unrenewed has no cover left to cancel, so a bill still unpaid at its
  expiration gets past-due notices only. New customers miss their early installments most. The simulation picks the installment a
  leaving household will not pay when the term begins; if a change leaves nothing on it (a car written
  off and not yet replaced, say), no bill is sent, and the household is recorded as canceling at its own
  request on the same day instead (a handful of terms in a run).
- **Reinstatement.** About three in ten households canceled for non-payment pay everything past due within
  about 30 days (a week on average) and are reinstated with no lapse in cover. The ledger shows the
  `Cancellation` (booked the day it took effect) and a `Reinstatement` effective the same day, booked when the
  payment is posted, which puts back exactly the premium and commission the cancellation returned; the term has
  no `cancel_date` and runs on. On that day the missed bill and every bill that fell due since are paid, with a
  late or returned-payment fee and a $25 reinstatement fee on the missed bill. No bill is issued and no billing
  notice sent while the policy stands canceled, and a change keyed in that time is booked on the reinstatement.
  A cancellation in the last weeks of a term is not reinstated (the renewal offer would come first).
- **Settling a canceled account.** Unpaid bills are canceled and the account is settled against the
  premium earned: money paid ahead is refunded; a balance still owed is billed the next business day after the
  cancellation is booked (and after any bank draft still in flight has come back), and after a non-payment
  cancellation most of those balances are never collected and are written off 120 days later. After a
  non-payment cancellation the account is held until the 30 days in which the household could be reinstated have
  passed, reinstated or not, so a final balance never tells who will not come back. A cancellation the customer
  asks for is keyed within days (at most ten), backdated to the day it took effect: a bill sent in between is
  canceled, and anything paid on it refunded. One keyed after the valuation date is on the policy records but not
  yet booked, as in a real extract taken that day.
- **What reconciles.** For every finished term, the premium on its bills (less canceled bills) minus the
  premium refunded equals its written, endorsement and return premium in `premium_transaction`. Cash received
  on a paid bill equals its amount due. `validate.py` checks both.
- **Commission.** `premium_transaction` carries the agency's rate (new business 10% to 15%, renewals 2 or 3
  points less, by agency; none for direct business) and the commission on each transaction, so a return
  premium takes its commission back. `agency_statement` adds each agency's month up (written premium and
  commission booked in the month, on the accounting date) and gives the day it was paid: the 15th of the
  next month, or the next business day. A month in which return commission exceeds commission earned shows
  a negative amount, which the agency repays (111 of 7,871 statements; in practice it would usually be set
  against the next statement). No agent earns a profit-sharing (contingent) commission. December 2026's
  statements are unpaid at the valuation date.

### The market: quotes, new business and renewals

`autoins/market.py` gives the book a market to sell into, so volumes move as a real carrier's do.

- **Shopping.** The number of households asking for a quote follows the season (most in February to
  April, when tax refunds arrive and cars are bought; fewest in November and December: March has a third
  more quotes than December) and the year (shopping rose as premiums did, to a peak in 2024).
- **Price against the market.** The market's rate level rises smoothly (12.1% in 2022, 16.5% in 2023, 7.6%
  in 2024, 3.7% in 2025), while the company's own increases land on their effective dates. After each
  increase the company is dearer than its competitors until they catch up. Every quote's competitive
  position (`quoted_annual_premium` against `competitor_annual_premium`, on independent-agent quotes) is
  spread around that gap: the median quote is level with the best competitor in 2022, 7% above in 2024
  and 1% above in 2026. A revised quote's competing premium moves only with what competitors price too (a
  limit, a car, a driver), the same way as the company's but by its own amount.
- **Conversion and growth.** The share of quotes that bind falls as the gap opens: 21.2% in 2022, 16.7% in
  2024 and 20.5% in 2026, and from 19.4% in the two months before a rate increase of 5% or more to 16.3%
  in the two months after. So quotes rose 20% from 2022 to 2024 while policies written fell 5%, and the
  book shrank in 2023 (20,684 policies in force at the end of 2022, 19,555 a year later) before growing
  again to 22,711.
- **Quote versions and declines.** `quote` has one row per version of a quote: about a quarter of quotes are
  revised once and 5% twice before the customer decides, each revision changing one thing (the liability limit,
  the start date, the term, the telematics answer, or the number of vehicles or drivers) and priced with the
  rating plan's own factors. `quote_status` is `Bound`, `Not Taken`, `Declined` or `Superseded` (an earlier
  version); underwriting declines about 4% of quotes, with a `decline_reason`. It reviews a prospect before a
  policy can be bound, so the declined prospects are quotes of their own, added to those offered: conversion of
  the quotes offered (`Bound` and `Not Taken`) is what it would be without them, in every segment. Count
  conversion per quote: leave out the `Superseded` rows.
- **The account over the years.** On a pre-renewal review, a business day 65 to 79 days before each renewal
  date and ahead of the offer, the company orders the insurance score again about every other year (it drifts
  around the household's own level) and reviews which of its three companies the policy belongs in, by the
  rules it places new business with, on the drivers and records it knows that day: about 3% of renewals are
  written in another company, one step up or down, the policy keeping its number. A move between insurers of
  one group is not a non-renewal in Illinois, but the named insured must have 60 days' notice of it (215 ILCS
  5/143.11b), so each move gets a `Notice of Transfer` letter (`customer_contact`) the day of the review, mailed
  in time to arrive 60 days ahead. The default run has 5,538 of them; 4,593 of the 4,695 renewals written in
  another company had one 65 to 79 days ahead, and the other 102, renewals early in 2022, were reviewed in late
  2021, before the extract. The offer then rates the renewal in its new company. A notice stands if the renewal
  does not happen (the customer leaves, the company non-renews, the policy is canceled) or is still to come at
  the valuation date. Customers change payment plan at 2% to 3% of
  renewals and buy or drop other policies (the multi-policy discount) at renewals and when they buy or sell a
  home. `policy_term` holds each term's company, plan and score; `policy` holds the latest.
- **Renewals.** A customer who had a claim since the last offer is likelier to leave, more so if it was
  at fault or the second: offers are taken up 94.0% of the time with no claim in the expiring term, 85.8%
  with one and 76.4% with an at-fault one, and a term with a claim is 1.62 times as likely to end the
  policy as one without (a roadside call, which signals no risk, does not count as a claim here; the real
  portfolio of `real_data/`, compared on its own terms in docs/real_data_comparison.md, gives 1.45). Being dearer than the market
  on the offer day also costs a little retention. A customer sent a revised offer (a household change re-rated
  the renewal before it took effect) decides on the revised one.
- **Company non-renewals.** The underwriting review looks at each driver on the policy on the offer day: one
  with two or more at-fault accidents, two or more major violations, or one of each, dated in the three
  years before the renewal and known by then, flags the policy, and half of those flagged are not renewed.
  A policy in force five years or more by the renewal date (completed years since it was first written) is
  non-renewed only on a ground Illinois allows for such a policy (215 ILCS 5/143.19.1) that the driver's record
  shows: a DUI or leaving-the-scene conviction (by its court date) in the 36 calendar months before the notice, a
  license under suspension in the 12 months before it, or convictions for three or more moving violations in
  those 12 months. The statute's other route, 60 days' notice without a listed ground, is not modeled, so those
  policies are renewed. `renewal_offer` records each company non-renewal's reason, driver and incident (527 of
  the 11,964 non-renewals; the rest are the customers').

### The general ledger

`autoins/ledger.py` adds the books an accounting case needs, built only from the published tables, so
every figure can be traced back to rows a student can see.

- **`gl_account`**: 37 accounts (cash, premiums receivable, reinsurance recoverables, investments in affiliates,
  unearned premium, commissions, expenses and taxes payable, case and bulk reserves, reinsurance balances payable,
  surplus, paid-in surplus, unrealized gains and losses on affiliates, premiums written and ceded, the change in
  unearned premium, fees, investment income, losses and adjustment expenses paid, claims staff salaries and
  benefits, recoveries, reserve changes, reinsurance recoveries, commission and ceding commission, general expenses,
  premium taxes, premiums written off).
- **`gl_journal`**: one balanced journal entry for each month, underwriting company and kind of activity
  (8,049 lines in 3,305 journals). `journal_number` is `JE-2024-03-LFM-PW`: period, company, journal.

| Journal | Subledger | Entry |
|---|---|---|
| Opening balances (`OB`) | `premium_transaction`, `billing_receipt` | Dr cash, Dr premiums receivable, Cr unearned premium, Cr commissions payable, Cr case reserves, Cr surplus; Lakefront Mutual also Dr investments in affiliates |
| Premiums written (`PW`) | `premium_transaction` | Dr premiums receivable, Cr premiums written |
| Change in unearned premium (`UP`) | `premium_transaction` | Dr change in unearned premium, Cr unearned premium reserve |
| Premium cash receipts (`CR`) | `billing_receipt`, `billing_invoice` | Dr cash, Cr premiums receivable, Cr fees |
| Premiums written off (`WO`) | `billing_invoice` | Dr premiums written off, Cr premiums receivable |
| Commission expense (`CE`) | `premium_transaction` | Dr commission expense, Cr commissions payable |
| Commissions paid (`CP`) | `agency_statement` | Dr commissions payable, Cr cash |
| Claim payments (`LP`) | `claim_payment` | Dr losses paid, Dr adjustment expenses paid, Cr cash |
| Claim recoveries (`LR`) | `claim_payment` | Dr cash, Cr salvage and subrogation recoveries |
| Case reserve changes (`RS`) | `claim_reserve_transaction` | Dr change in case reserves, Cr case reserves |
| Bulk reserve changes (`IB`) | `ibnr_estimate` | Dr change in bulk loss reserves, Cr bulk loss reserves |
| Reinsurance premiums ceded (`RP`) | `reinsurance_cession` | Dr premiums ceded, Cr ceding commission, Cr reinsurance balances payable |
| Reinsurance recoveries (`RR`) | `reinsurance_recovery` | Dr recoverable on paid losses, Cr reinsurance recoveries on paid losses |
| Ceded reserve changes (`RC`) | `reinsurance_cession` | Dr recoverable on unpaid losses, Cr change in that recoverable |
| Reinsurance settlements (`RX`) | `reinsurance_cession` | Dr reinsurance balances payable, Cr recoverable on paid losses, Cr cash |
| General expenses (`GE`) | `gl_journal` (13% of earned premium) | Dr general expenses, Cr general expenses payable |
| General expenses paid (`GP`) | `gl_journal` (the month before's accrual) | Dr general expenses payable, Cr cash |
| Claims staff expenses (`CS`) | `employee` | Dr claims staff salaries and benefits, Cr cash |
| Premium taxes (`PT`) | `gl_journal` (0.5% of premiums written) | Dr premium taxes, Cr premium taxes payable |
| Premium taxes paid (`TP`) | `gl_journal` (the year before's accrual) | Dr premium taxes payable, Cr cash |
| Investment income (`II`) | `gl_journal` (a yield on the cash balance) | Dr cash, Cr investment income |
| Capital contribution (`CC`) | `gl_journal` (a quarter end's balances) | The company: Dr cash, Cr paid-in surplus; Lakefront Mutual: Dr investments in affiliates, Cr cash |
| Change in carrying value of affiliates (`AV`) | `gl_journal` (the affiliates' surplus) | Lakefront Mutual only: Dr investments in affiliates, Cr unrealized gains and losses on affiliates (the reverse for a loss) |
| Year-end closing (`CL`) | `gl_journal` | Each December: every income-statement account's balance for the year reversed, the net result to surplus |

- **Dating.** A premium transaction is booked on its accounting date, the later of its effective and
  processed dates: an endorsement keyed in November for a change from December is December's premium, and a
  renewal is processed on the day it takes effect. Each transaction earns evenly from its effective date to
  the end of its term, so unearned premium at a month end is what is left to earn of everything booked by
  then. Cash moves on the receipt or payment date, a reserve change on its transaction date, a write-off on
  its write-off date.
- **What ties.** Premiums written and commission expense are the transactions booked in the extract.
  Written premium less the change in unearned premium is the policy terms' earned premium ($230.9
  million, to within a few hundred dollars of rounding), less what the changes keyed after the valuation
  date, and so not yet booked, have earned by it. Case reserves are the reserves outstanding on the
  claim features ($14.4 million and $0.7 million of expense reserves). Commissions payable is the unpaid
  statements. Premiums receivable ($10.5 million) is premium written less premium collected, refunded and
  written off: bills not yet paid, installments not yet billed, less premium paid ahead. A renewal's first
  bill falls due ten days after it takes effect (on the day it takes effect on the bank-draft plan), so its
  premium is receivable for those days. Fees are
  income when collected. `validate.py` checks each of these and that every journal balances.
- **Calendar-year results** from the ledger: losses incurred (paid, less recoveries, plus the change in
  case reserves) are 80.2% of earned premium in 2022, 76.2% in 2023, 64.5% in 2024, 63.0% in 2025 and
  68.5% in 2026, before the change in the bulk reserve and reinsurance; adjustment expenses 12.0%, 12.1%,
  10.0%, 9.9% and 9.3% (the claims department's salaries and benefits 8.0% falling to 5.9%, the rest the
  claim files' own); commission 7.1% to 7.3%; fees $0.4 million to $0.5 million a year. With the bulk
  reserve, reinsurance, general expenses, premium tax and premiums written off, the combined ratio (net of
  reinsurance, to net earned premium) is 119.1% in 2022, 110.8% in 2023, 97.1% in 2024, 95.4% in 2025 and
  98.5% in 2026. With investment income and fees, net income is -$5.4 million, -$2.3 million, +$3.6 million,
  +$4.7 million and +$3.2 million. These are calendar-year figures and differ from the accident-year loss ratios
  above.
- **Opening balances.** The books open on the day before the extract with what the policies in force
  bring (premiums receivable $6.3 million, unearned premium $11.3 million, December's commissions
  payable), the case reserves on claims then open ($1.16 million, from the warm-up year, and no expense
  reserve), cash and surplus. Surplus is ASSUMED: half the annual premium then in force for Lakefront
  Preferred and Prairie Path Casualty ($4.3 million and $1.1 million), and a full year's for Lakefront
  Mutual, the parent ($22.4 million), which also holds its investment in the other two at their surplus
  ($5.4 million). Lakefront Mutual's surplus, $27.8 million, is therefore the group's. Cash is the
  balancing figure. There is no opening bulk reserve, accrued expense or reinsurance balance, so 2022
  bears the bulk reserve's build-up.
- **Year-end closing.** Each December 31 the year's income-statement balances are closed to surplus, so
  a balance sheet at any year-end can be read from the ledger directly; leave the closing entries out to
  sum a year's results.
- **An income statement.** Beyond the subledgers the ledger books:
  - general expenses: 13% of each month's earned premium (ASSUMED), paid in the middle of the next month.
    They cover underwriting, billing, sales and administration, not the claims department.
  - the claims department's salaries and benefits (account 5120), an adjusting and other expense, as the
    annual statement reports it. Each person in `employee` costs the Chicago area's May 2023 wage for their
    job (Bureau of Labor Statistics, OEWS: $61,700 for an adjuster, $79,540 for a senior adjuster or an
    investigator, $110,700 for a supervisor, $146,600 for the manager; which wage goes with which title is
    ASSUMED) at each year's pay level (0.96 in 2022 to 1.12 in 2026), plus 30% for benefits and payroll
    taxes (BLS, Employer Costs for Employee Compensation). The cost covers the days each person was
    employed, is shared between the companies by the claim features each had open in the month, and is paid
    in the month: $2.8 million in 2022, rising to $3.3 million in 2026.
  - Illinois' 0.5% premium tax (215 ILCS 5/409), paid for the year the following March.
  - investment income on the month's opening cash at an assumed yield (2% in 2022 to 4.5% in 2024).
  - a bulk reserve for claims not yet reported, posted each month from `ibnr_estimate`: a
    Bornhuetter-Ferguson estimate by company, coverage group and accident year (earned premium x an a priori
    loss ratio x the share not yet reported), built only from what was known at each month end. The a priori
    loss ratio is the company's own experience over the latest 36 accident months, credibility-weighted with
    a plan; the window rolls a month at a time, so the reserve does not step each January. A student can
    recompute each estimate and compare it with the answer key's hindsight.
- **Capital.** Lakefront Mutual pays capital into Lakefront Preferred or Prairie Path Casualty when a quarter
  end finds the company writing more than 3.0 times its surplus in net premium over the latest twelve months
  (the top of the NAIC's IRIS usual range). It pays what brings the company back to 2.5 times, rounded up to
  $100,000, on the 10th of the next month (or the next business day), out of the surplus its own premium does
  not need and the cash it holds. The default run has 10 contributions, $8.8 million in all ($7.3 million to
  Lakefront Preferred, $1.5 million to Prairie Path); after each quarter's, every company writes at most 3.0
  times its surplus. Lakefront Mutual carries the two companies at their surplus (the statutory equity
  method, SSAP No. 97), so a contribution moves its cash into its investment in them and leaves its surplus as
  it was, and its surplus is the group's: $28.1 million at the opening, $20.3 million at the end of 2023 and
  2024, and $28.0 million at the end of 2026. Do not add the three companies' surplus.
- **Reinsurance.** Two treaties with assumed terms (`reinsurance_treaty`): a 25% quota share on Prairie Path
  Casualty, the non-standard company, with a 25% ceding commission, and a catastrophe excess of loss for the
  group, sized each year from the premium in force (a term reinstated after a cancellation for non-payment
  counts) and paid for by the companies in proportion to the physical damage premium they have in force, net of
  the quota share (every catastrophe here is a storm's damage to cars). `reinsurance_cession` holds each month's
  ceded premium, commission and ceded reserves, and `reinsurance_recovery` each recovery, tied to the claim
  payment or the catastrophe behind it (a stale check's void, reissue or remittance as unclaimed property moves a
  check, not a loss, and is not ceded); balances settle in the middle of the next month. The ledger, the bulk reserve and the treaties all keep each company's business
  as written: a policy moved to another company at a renewal leaves its earlier terms, and their claims, in the
  company that wrote them.
- **What is not there.** No bonds or stocks, federal income tax or dividends, and no reserve for unpaid
  adjustment expenses: the claims department's cost of settling the claims open at a date is expensed as it is
  paid, not reserved. Acquisition costs are expensed as written. The ledger is a summary by month: there is no
  journal line per transaction, and no planted error.

### Claim payments, vendors and staff

`autoins/payments.py` adds what a claim system and a bank record around each payment.

- **Staff.** Each claim office has adjusters' desks, a supervisor, and above them a claims manager; two
  investigators work special investigations. Each office has as many adjusters' desks as its yearly claims
  need at a caseload tuned to bring adjustment expenses near the industry's, and at least two. People are
  hired and leave: 40 over the five years, 12 of whom left. A claim belongs to a desk, so when an adjuster
  leaves, whoever takes the desk takes the file. Payment authority: adjusters $10,000 (the glass desk
  $2,500), senior adjusters $25,000, supervisors $75,000, the manager above that.
- **Routing.** A claim goes to an office on its report day, on what is known that day, by the first rule
  that fits: a catastrophe, an injury, a theft or a total loss, glass or a roadside call, a car garaged in
  Chicago, and the suburbs for the rest. It moves to the Casualty and Injury Unit the day a bodily injury or
  uninsured motorist feature opens, and to the Total Loss and Theft Unit the day the car is found a total
  loss: the day the company values it (`claim_feature.total_loss_date`), an assumed 3 to 10 business days after
  the damage feature opens, before anything is paid for it. One claim in ten is transferred (3,131 transfers in
  the default run), more than four in five of them within two weeks of the report. `claim.adjuster_id` and `claim.claim_office_id` are the holder
  and office at the close, or on the valuation date for a claim still open.
- **Approval.** Each payment is approved by the adjuster on the file if it is within their authority,
  otherwise by the supervisor or the manager of the office holding the claim that day, and always by someone
  employed that day. A feature's loss payments of one day are one settlement, approved by one person whose
  authority covers their total (a total loss paid partly to the lender and partly to the owner, say); voids and
  expenses are approved on their own amount.
- **Payees.** First-party repairs are paid to the body shop about half the time, glass mostly to the glass
  company, rentals mostly to the rental company, tows after a loss about half the time to the towing company,
  roadside calls as below, total losses to the owner (a financed or leased car's
  lender or lessor is paid off first, one lender per car), liability claims to the claimant, their shop or
  their insurer, represented injury claims to the claimant and attorney jointly from the day the attorney is
  retained (an advance before that goes to the claimant alone), medical payments to the medical provider
  a little over half the time and otherwise to the person injured, payments to the insured to the named insured on
  the payment date (or, on the policy's own people's injury claims, the listed driver injured), to their estate
  by check if they have died (and a bodily injury claimant killed in the crash is always paid through their estate), expenses to appraisers, law firms and medical review services. Recoveries come
  from salvage auctions and other insurers; the other insurer repays a crash's repair, rental and tow together.
- **Roadside calls.** A call on file within its dispatch window (the day after the call, or the second
  business day after it when the call or the next day falls on a weekend or a holiday, as claims' intake holds
  such notices) was dispatched by the company, and is paid to the towing company nine times in ten. A call
  first reported later (about one in thirty, alike on every day of the week) was the insured's own tow and is
  reimbursed to the insured. In all, 87% of paid roadside calls pay a towing company.
- **Vendors** are fictional. Local trades are placed in the area's ZIP codes and used by nearby claimants;
  the company's repair network gets more of the work; a few vendors take more than their share of each trade's
  business, but none takes nearly all of it.
- **Method and bank.** Vendors are mostly paid electronically, people mostly by check (insureds
  increasingly electronically). Checks are numbered in one unbroken sequence; a voided check keeps its
  number and its void entry repeats it. `cleared_date` is when the bank paid it; checks not yet cleared at
  the valuation date are "Outstanding". A few checks to people are never cashed, small ones far more often than
  large. One of $250 or more is voided and reissued about six months on (a stale-dated check). A smaller one
  stays outstanding until it is voided and remitted to the Illinois State Treasurer as unclaimed property
  (`Unclaimed Property Remittance`, payee type `State Treasurer`), with the report filed before November 1 of
  the year it has been outstanding three years by June 30 (765 ILCS 1026); an insured owed $50 or more is sent
  an `Unclaimed Property Notice` first.
- **Order and size of payments.** Payments are numbered as they were made: an interim payment before the
  settlement made the same day, the settlement before the tax and fees, a void after its check; a feature pays
  a payee once a day. No loss payment is under $25: a physical damage loss that exceeds its deductible by less is
  closed without payment.
- **Tax and fees on a total loss.** An insured who replaces a car the company paid as a total loss within 30 days
  of the settlement is reimbursed the sales tax on the car's value (7% to 7.25% by county, ASSUMED) and $190 of
  title and transfer fees (215 ILCS 5/154.9; 50 Ill. Adm. Code 919.80), on top of the car's value: a
  `Tax and Fees` payment to the insured once they show the purchase. Nobody at the company knows before then that
  a car will be bought: the payment for the car settles the feature and takes its reserve to nothing, and the day
  the purchase is shown the tax and fees are reserved, reopening the file if it has closed. About 62% of paid total
  losses earn it (2,200 of 3,530).
- **The claim files.** `claim_assignment` records who held each claim and when (a file changes hands when the
  claim is transferred to another office, `Transferred`, or when an adjuster leaves or a desk is filled),
  `claim_status_history` each feature's opens, closes and reopenings, `siu_referral` the special
  investigations file of each referred claim (investigator, reason, outcome) and `claimant` the people
  outside the policy who claim, with `claim_feature.claimant_id`, the attorney's firm
  (`attorney_vendor_id`) and an ICD-10-CM `diagnosis_code` and `body_part` on injury features. About 1.5% of
  claimants are on a second, unrelated claim; no fraud is planted.

### Dates and timing

- **Opening book.** Policies in force on the start date enter with the term that spans it,
  which was written before the extract. Their exposure and premium count only from the start
  date: an `exposure` row's `coverage_start_date` can be before it, and only the days from the start
  date are earned in the extract (see "Records, not totals"). Policies already in the telematics
  program then carry an enrollment date and a first score from before the start.
- **Claims open at the start.** The simulation also runs a warm-up: the part of each opening term
  before the start date (up to a year, all in 2021). Claims from those accidents that were still open on
  1 January 2022, or reported later, are in the data with their earlier payments and reserve changes (as
  are a few closed in 2021 whose subrogation recovery came in 2022), so the extract opens with open claims,
  case reserves and payments on earlier accidents (334 claims in the default run). At-fault claims settled
  before 2022 appear only on the driver's record, as "Company Claim (Before Extract)" incidents in
  `driver_incident`. There are no accidents before 2021.
- **Anniversaries.** Policies can be written on any day, including the 29th to 31st. In a
  shorter month the term starts on the last day, and the next one returns to the original day
  (a policy written on 31 August renews on 28 or 29 February, then on 31 August).
- **What the insurer knows.** `policy_term.offer_date` is when a term was quoted: 30 to 45 days
  before a renewal (the renewal offer) and up to 14 days before new business. `rating_date` is when
  it was last rated: the offer date, unless the household changed between the offer and the
  effective date (a move, or a car or driver added or gone), in which case the pending renewal was
  re-rated on the day of the change and a revised offer sent (about 6% of renewals). A renewal whose
  terms the customer changed at the renewal (another payment plan, limits, cover or deductibles, another
  policy bought or dropped elsewhere, a use or mileage declared then) is rated on the renewal date itself:
  16,931 of the 153,401 renewals in the default run, and 1,121 revised renewals rated again that day.
  Rating uses only what is known by then. Drivers and cars on policies renewing on the start date joined them
  before the first rating in the data (at inception, on being licensed, or when the car was bought).
  `driver_incident.known_date` is when each incident reached the record the insurer reads, and so the
  first day rating can use it: a violation when the conviction posts to the driving record (about two
  months), an earlier accident when it reaches a claims-history report, and the company's own at-fault
  claim the day after the payment that takes it to the $1,000 surcharge threshold. It is the source's
  posting date: for a new customer's earlier record it is often years before the quote, when Lakefront
  first pulled the reports. A claim that is reported or paid after a renewal's rating
  date first counts at the next renewal.
- **Renewal decisions.** Everything about a renewal is decided on its offer date, from the policy as it
  stood that day (the insurance score and the company were settled earlier, on the pre-renewal review 65 to
  79 days ahead: see "The market"): the underwriting review (the drivers on the policy then and the records known
  then), the telematics score and program offer, the renewal premium, and the customer's decision on
  it (the premium change against what the same cars cost, and the claims reported since the last offer).
  `renewal_offer` keeps every renewal evaluated, renewed or not. Its snapshot is the expiring term's
  `exposure` rows in force on the offer date as the company knew them that day (rated by then: a car
  written off before the offer but reported after it is still on it, the others at their premium then),
  and its `expiring_premium` and `renewal_premium` are for those cars for a full term. Later events
  cannot change the offer or the decision: a household change before the effective date re-rates the
  renewal on the day it is known (`revised_offer_date`, the renewal term's `rating_date`; a car written off,
  on the claim's report). A customer who changes the renewal's terms at the renewal (plan, limits, cover,
  deductibles, declared use or mileage) has it rated on the renewal date, and its written premium is the one
  rated then; a renewal taken as offered is written at exactly the offered premium. The offer judges what the
  rating plan judges on the renewal date (ages, and the occasional youthful operator surcharge for a listed
  driver under 25 with no car of their own) as of that date, as the term written does. A renewal is written,
  booked and first billed only on the day it takes effect, so a renewal not taken leaves no trace in the
  ledger or billing. A write-off reported only after the renewal has taken effect does not
  revise it: the renewal is written and billed with the lost car, as the company knew the policy, and
  re-rated back to its first day without it when the claim is reported (an endorsement booked then, which
  billing reconciles; the term's rows show only the re-rated cars). A cancellation before the effective date
  ends the policy (outcome "Canceled Before Renewal"), even one backdated to before the offer that the
  company learned of only after it (a policy whose last car was written off, cancelled once the claim was
  reported), and renewals taking effect after the valuation date are "Pending". The answer key's `renewal_offer_truth` gives each offer's true chance of acceptance.
- **Order of events on one day.** The data holds dates, not times, so the order within a day is fixed
  by one rule, used by the simulation and by `validate.py` alike: a rating dated D uses every record
  whose `known_date` is D or earlier, and a loss or a payment on D can never have a `known_date` of
  D, because a company claim posts the day after its payment. A policy change rated on the day of
  an accident is therefore rated without that accident, whichever happened first that day. Cars that
  join a policy on different days of one term are rated in date order.
- **Household changes.** Mid-term changes happen on their own dates and each is an
  endorsement: the policy's exposure rows end that day and new rows, re-rated with what is known
  that day, start (`exposure.endorsement_number`, `change_reason`, `rating_date`). Rates come
  from public data: moves within the metro (5.5% of owners and 20% of renters move each year,
  73% within the metro; ACS 2024), divorce (12.9 per 1,000 married women) and marriage in Illinois
  (ACS 2024), mortality by age (CDC 2024), children leaving home (58% of 18-24s and 16% of 25-34s
  live with parents; CPS 2025), teen licensing ages (FHWA 2024), and vehicle ownership spells of
  five to six and a half years. A driver who leaves usually takes their own car. A change that could not
  happen as the policy stands by its day (a trade of a car already written off, say) is dropped, so every
  endorsement records a change; a death that ends the policy is recorded before any other change that day.
  A driver who joins without a car (a newly licensed teenager, a new spouse) takes over a spare car the
  household already has, and a driver left with only a spare car drives it as their main car, so the
  occasional youthful operator surcharge falls only on a household with a young driver who has no car.
- **Deaths in crashes.** A crash can kill the insured at the wheel, more often in a single-vehicle crash, for an
  older driver and in a severe crash (assumed rates sized on NHTSA's counts: about 0.1% to 0.4% of the crashes in
  the data, on top of general mortality). The household's other listed drivers sometimes ride along (a spouse, an
  adult child or other adult, a teenager), and can die in the same crash at a little less than the driver's risk.
  Eight people die this way in the default run, one of them riding along. Each leaves the policy the day after
  dying, on the day of the crash or within a month (all of one crash's dead on the same day): a surviving spouse
  takes the policy over, or it is canceled; their cars pass to the household's other drivers. Their own claims
  (medical payments, uninsured or underinsured motorist; `claim_feature.injured_driver_id` names them) are
  fatalities, paid to the limit, and to their estate after the death. A household member killed while another
  household member drove has no bodily injury claim on the policy: Illinois enforces the household exclusion
  unless someone from outside the household was driving (215 ILCS 5/143.01).
- **Total losses.** A car destroyed or stolen ends its cover the day after the loss, whether the
  company pays a total loss (`removal_reason` = Total Loss) or not (Destroyed or Stolen: a car
  without collision cover, a loss the other driver's insurer paid, or a claim not pursued). About
  four in five households buy a replacement, which joins with a new `insured_vehicle_id`
  (`replaces_insured_vehicle_id` points back) when it is bought, about five weeks later on average. On a
  policy with other cars the removal is an endorsement that day, re-rating them (a multi-car discount ends
  with the car it depended on). A car lost in a physical damage claim is taken off once the company knows of
  it, from the claim's report: the removal is backdated to the day after the loss, but the other cars are
  re-rated, and the endorsement booked and confirmed, no earlier than the report (`exposure.rating_date` can
  then follow the row's start), and a car whose claim is not yet reported on the valuation date is still on
  the policy. A car its owner keeps after a total loss has no further losses that term. A one-car policy with no replacement is canceled; one waiting for a
  replacement stays in force with no vehicle until it arrives, if it arrives before the renewal could be
  offered (otherwise the household cancels, and insures the next car when it buys it). Claims on the old vehicle keep developing. A car lost on
  the valuation date itself is still on the policy.
  A few owners keep a car the company paid as a total loss (`owner_retained_salvage`); as Illinois
  law requires, only for hail damage or a car nine or more model years old. The salvage value
  comes off the settlement and the car loses physical damage cover at the next renewal, once the
  company knows of the loss (the claim's report): a report between the renewal offer and the renewal
  date revises the renewal, and a renewal that took effect before the report keeps the cover and is
  adjusted back to its start when the claim comes in. It has no further claims in that term, a
  storm's included: a salvage car may not be driven until it is rebuilt, and the company has already
  paid for it as a total loss.
- **Premium.** Changes mid-term are endorsements charged or returned pro rata to the end of the
  term. `premium_transaction` books each transaction on a processed date: a new policy when it is
  quoted and bound, a renewal on the day it takes effect (statutory accounting records written premium
  on the contract's effective date, SSAP No. 53; until then the customer has not taken it, and a renewal
  not taken is never booked), a policy
  change the day it takes effect if that is a business day (four in ten) and otherwise within a week
  or two, a non-payment cancellation the day it takes effect. Transactions not processed by the
  valuation date are not in the extract. For every
  finished term, its written, endorsement and return premium add up to the premium its exposure rows
  earn, before the extract and in it, and the ledger adds up to the same.
- **Good student.** The discount applies while a driver with B grades is still in full-time
  school and under 25, judged on each term's effective date; `exposure.rated_good_student`
  keeps the status each term was rated with.
- **Injury settlements are round.** A bodily injury or uninsured motorist settlement is a negotiated
  figure: $7,500 or $22,250, not $7,512.38. 88% of paid bodily injury features are whole-dollar amounts
  and 75% multiples of $250; the rest settled for their exact medical bills or were cut pro rata by a
  per-accident limit. Repair, medical and rental payments follow their bills to the cent.
- **Payments.** Glass and most injury claims settle in one payment. Physical damage is often
  paid on the first estimate and topped up later; property damage may pay loss of use first;
  injury claims sometimes get an advance; medical payments follow the bills. A total loss on a
  financed car pays off the loan first (never more than the settlement; about a quarter of loans
  owe more than the car is worth, and gap cover pays the rest) and the owner gets the balance; a
  leased car's settlement all goes to the leasing company; title and fees may be paid later. A total loss is
  valued 3 to 10 business days after its feature opens and settled no sooner than the next business day, so
  it is never paid on the day it is reported. A few payments are voided and
  reissued, and about 2% of paid features reopen for a supplement. A feature's paid loss is the sum
  of its payments.
- **Claims that pay nothing.** As in real claim files, many features close without payment:
  liability claims against an insured who was not at fault, injury claims opened as a precaution
  and never pursued, and damage reported then withdrawn. A claim against an insured not at fault, or one
  denied at the desk, carries a nominal reserve while open. An injury claim on an at-fault crash may not: at
  first notice a claimant who will never come forward and one who has not come forward yet look alike. About
  65% of precautionary injury claims open on the formula reserve and are cut to the nominal one 30 to 90 days
  in; about half of the pursued ones set up at first notice open on the nominal reserve and are raised to the
  formula when the claimant presents, 30 to 150 days in and before any settlement (all four figures ASSUMED).
  So the opening reserve does not tell which claims will pay. About 42% of closed liability and medical
  features and 15% of closed collision and comprehensive features pay nothing (industry 2025: about 45% and just under 25%).
- **Reserves.** Each feature opens with a formula reserve (or a nominal one, see above) and is re-estimated
  on a review cycle (every 90 days for injury, 30 for physical damage). Property formula reserves are near the
  average paid per claim, as average reserves are set; injury ones start low. Early injury estimates average
  about 86% of ultimate and improve as claims mature, so bodily injury incurred develops upward
  (12-to-24-month factors of about 1.12 to 1.21 on the default seed and seed 101) while collision barely
  moves; payments erode reserves and closing releases them. Until a total loss is valued (see "Payments"),
  its reserve is the company's estimate: the exposure row's vehicle value less the deductible, rounded down to
  $50. Litigated features also carry an expense
  reserve. Paid plus reserve stays within each claimant's per-person limit, and where several claimants
  share a per-accident limit, the adjuster works from what is known that day: a new claimant's reserve
  takes only the room the others leave, and at the end of each business day with news the room left after
  payments is shared among the open reserves in proportion to the estimates (restored in full when a
  settlement frees room). `claim_reserve_transaction` records every change, so incurred can be rebuilt as
  of any date; `scripts/reserve_diagnostics.py` shows how the reserves ran off (docs/benchmarks.md).
- **Claim detail.** About half of paid bodily injury claimants are represented by an attorney (57%
  industry-wide in 2022, Insurance Research Council), mostly within days or weeks of the accident.
  A litigated feature follows an ordered timeline: the attorney is retained, suit is filed after
  both that and the claim being presented and within Illinois' two-year limit, and the feature
  closes at least 30 days after the suit (a feature drawn to close sooner stays open longer).
  At-fault insureds are 51% to 100% at fault and others 0% to 49%, so the data has no evenly shared
  (50/50) accidents, a simplification: under Illinois' modified comparative fault rule a claimant
  recovers only if no more than 50% at fault. The share is drawn with the crash and the money follows it
  (735 ILCS 5/2-1116): liability pays the other party's damages times `insured_fault_pct`, and on a not-at-fault
  crash the company's subrogation recovers at most the other party's share of what it paid. When subrogation
  recovers on a collision claim the insured's deductible comes back with it, pro rata (215 ILCS 5/143b): the
  recovery is recorded gross and the insured is paid a `Deductible Reimbursement` the same day.
  Injury type follows the injury's damages, not the payment: a denied or withdrawn fracture is still a fracture,
  and only a claim presented with no injury damages (never pursued) is an alleged soft-tissue injury. A claimant
  number is one person within a claim, across its injury coverages.
  Police reports (always, for a crash that killed someone), fraud referrals and SR-22 filings (three years after a
  DUI, driving while suspended or leaving the scene) are included.
- **Coverages and limits.** Every payment respects the terms on the exposure row it arose under, which
  `validate.py` checks coverage by coverage. Bodily injury and uninsured motorist payments are held
  to the per-person limit and, across an accident's claimants, to the per-accident limit, shared pro
  rata in whole cents so they total the limit exactly. Uninsured motorist cover includes underinsured
  motorist, as in Illinois (`um_uim_type` tells the two apart): when the at-fault driver's limit is
  too low, the policy pays each claimant's damages up to its per-person limit less what that
  driver's insurer paid (`other_insurer_payment`), and for the accident no more than its
  per-accident limit less everything that insurer paid. That insurer tenders once for the accident, before the
  company pays anything (`other_insurer_payment_date`); until then the claim is reserved within the policy's own
  limits, and on the day of the tender reviewed against what is left. Rental reimbursement (daily limit and
  per-claim maximum) pays for the days a car is repaired or replaced, once the rental is returned (on a total
  loss, for the days until the car is settled and at most five more), and towing and labor pays for tows
  after crashes and for roadside calls. Liability limits can change at renewal.
- **Quotes.** New business is a funnel: every policy began as a bound quote, and unbound quotes come
  from prospects rated with the same plan. Conversion depends on the channel (at the market's price
  level, about 12% direct, 22% through independent agents and 38% through exclusive agents) and falls
  as the quote rises above the best competing premium, which independent agents see on their
  comparative raters (see "The market").
- **Cancellations.** For non-payment, cover ends three to four weeks after an installment goes unpaid,
  at least ten days after a notice of cancellation is mailed (see "Billing and commission"); new
  customers miss early installments most. Underwriting reviews new business in its first 60 days and
  cancels a few, 36 to 60 days after inception, with a notice of cancellation mailed at least 30 days ahead
  (215 ILCS 5/143.15). Other cancellations are at the insured's request, on any day.
- **Reporting lags.** Injury claims are often presented weeks or months after the accident, and a
  few near Illinois' two-year statute of limitations. Lags follow a US insurer's experience: 84% of
  bodily injury claims reported within 5 days, 97.5% within 90 and 99.2% within a year (CAS Loss
  Simulation Model Working Party); collision claims are reported faster.

## What a case study can find (instructor notes)

The answer-key zip in each release (and `output/answer_key/` when you build locally) holds the truth
behind the data: each exposure row's expected loss by coverage, each driver's hidden risk factor and
synthetic race and ethnicity, each household's stability, each agency's book quality and hold on its
customers, true mileage, true ZIP hazard, the full rating plan (filed discounts, what each is truly worth,
and the rest before and after distortion), the claims not yet reported, and each renewal offer's true chance
of acceptance. Withhold it from students: give them the data zip from a
release, not access to this repository, because anyone with the code can regenerate the answer key.

Deliberate and emergent findings in the default run:

| Finding | What the data shows |
|---|---|
| New business costs more than it is charged | Expected loss ratio 74.3% for new business against 66.0% for renewals, falling with tenure: 69.3% in the first year after, 66.2% at one to three years, 64.2% at six or more. The loyalty discount (2% to 6%) is a fraction of what the risk justifies (12% to 23%) |
| New policies claim early | 35 claims per 100 policy-years in a new policy's first three months, against 31 for the rest of the first year and 29 to 30 after that |
| Channels differ | Expected loss ratio 69.7% for independent-agent business, 66.3% direct, 64.8% exclusive agents; renewal rates 93.2%, 91.1% and 95.4% |
| Some agencies write a worse book | Among the 63 agencies and direct units with 500 or more car-years (the agencies' books are 108 to 1,485 policies), expected loss ratio runs from 59% to 86% (10th to 90th percentile: 61% to 75%); `agency_truth` says which differences are real and which are claim luck. The other 73 agencies are too small to judge on their own results: that is a finding too |
| A few agencies write most of the premium | The largest tenth of the 120 independent agencies write 36% of their premium; half of them have 48 or fewer policies in force |
| Billed installment payers run worse | Expected loss ratio 68.8% on the monthly bill plan, 65.7% by bank draft, 68.1% paid in full (each term on its own plan); renewal rates 89.5%, 92.1% and 95.3% (by the expiring term's plan); non-payment cancellations and write-offs concentrate there |
| Some discounts are not earned | The good-student discount (10%) is about half again what the risk justifies and the married discount (5%) has no support once class and record are rated (good students run an expected loss ratio of 82%); the no-prior-insurance surcharge is more than those customers cost; the multi-car discount is more than those households save and the paid-in-full discount less (see "The rating plan") |
| Rate increases cost new business | Conversion falls from 19.4% in the two months before an increase of 5% or more to 16.3% in the two months after, and recovers as the market's rates catch up; quotes rise 20% from 2022 to 2024 while new policies fall 5% (see "The market") |
| Shopping is seasonal | March has a third more quotes than December |
| Claims cost customers | Renewal offers are taken up 94.0% of the time with no claim in the expiring term, 85.8% with a claim (roadside calls aside) and 76.4% with an at-fault claim; 527 renewals were refused by the company for the drivers' records |
| Young drivers are under-priced | Expected loss ratio 75% to 86% for classes under 25, against 66% for ages 25 to 64 |
| Mileage is under-used | Expected loss ratio rises from 60% under 5,000 reported miles to 77% at 16,000+ (the mileage each row was rated on) |
| Kia/Hyundai theft wave is unpriced | Whole-vehicle thefts per 1,000 comprehensive-covered vehicle-years for the exposed cars (2011-21 Kias and Hyundais without an immobilizer: `anti_theft_device` with the model year, not make and year alone) run at 3.1 to 5.1 a year (the most in 2023), against 0.9 to 1.6 for others; the counts are small, so the year of the peak moves from run to run |
| Automatic emergency braking is unpriced | Expected loss ratio 65.4% with it, 69.2% without |
| Telematics members are safer than they are charged for | Enrolled cars run an expected loss ratio of 61.4%, against 68.7% for the rest; selection and the 7% behavior effect can be separated only with the answer key |
| The telematics discount under-reacts to the score | Expected loss ratio 64% for cars earning 10% or less, 52% for those earning 21% to 30% |
| Telematics mileage exposes under-reporting | Annualized `telematics_score.miles_driven` is above the mileage the car was rated on when the window began (`exposure.rated_annual_mileage`) for two cars in three (11% above for the median car) |
| Rates lagged costs, then caught up | Expected loss ratio falls from 78.9% (2022) and 72.6% (2023) to 64.1% and 62.4% (2024, 2025), as the industry's did |
| Case reserves develop | Bodily injury incurred grows by 5% to 16% from 12 to 24 months as early, low reserves are corrected (default seed and seed 101); collision moves 3% or less (scripts/reserve_diagnostics.py follows each year-end's reserves to their outcome) |
| New business is price-sensitive | Independent-agent quotes priced below the best competitor bind 36% of the time, those above 13% |
| Insurance score is priced roughly right | Premium per car-year falls by nearly two thirds from scores under 600 ($2,475) to 800 and above ($873), by each term's own score; expected loss ratio drifts only from 64% to 75%, partly because telematics discounts go mostly to good-score customers |
| The newest year is not fully known | Late-reported claims are missing, open claims carry imperfect reserves, and closed claims can reopen |
| Price increases cost retention | In `renewal_offer`, offers the insurer was willing to renew are taken up 95% of the time when the premium changes by 5% or less, 89% at a 10% to 20% increase and 74% above 20% |
| First renewals are the weakest | On six-month terms, 90.3% of first renewals are taken up against 94.9% of later ones |
| Records reach the insurer late | A violation or chargeable claim shortly before a renewal's rating date is surcharged a term later |
| Exposure moves | Moves, trade-ins and new drivers change a policy's territory, vehicles and rated drivers mid-term; a vehicle's history spans several exposure rows and sometimes several ZIP codes |
| Cash follows premium, late | Receivables by age, late payers, returned drafts, refunds and write-offs can all be built from `billing_invoice` and `billing_receipt`: $1.90 million was owed on 7,207 bills at the valuation date, and $0.57 million had been written off |
| The books tie to the subledgers | Written and earned premium, unearned premium, receivables, commissions payable, paid losses, case reserves and the claims department's pay in `gl_journal` can each be rebuilt from the tables behind them, by month and company; calendar-year results differ from accident-year ones for reasons a student can explain; a combined ratio, net income and each company's capital can be read off |
| Physical damage follows the used-car market | Vehicle values, and with them total-loss payments, are highest in 2022 and dip as used-car prices ease (new cars bought into the book lift them again by 2026); total losses rise from 31% of paid collision claims in 2022 to 35% in 2026 as repair costs climb and values fall |
| Payments leave an audit trail | Check sequence, voids, outstanding checks, payments by approver against authority, vendor concentration (the ten busiest body shops take 30% of body-shop payments) and Benford's law can all be tested; the data holds no planted errors or fraud, so every test should come back clean |

Reported mileage is understated relative to true mileage, on-street parking raises theft and
hit-while-parked claims, and each ZIP has a hazard component the territories do not capture.

### Geography, names and race

Premiums are higher in ZIP codes with more non-white residents, because the real crash and theft data
behind the hazard indices is higher there. This follows real-world premium patterns and was left in
deliberately. The expected loss ratio barely varies with a ZIP's racial make-up: the model plants no
over- or under-charging by area. ZIP-level correlations say nothing about individuals, causes or
actuarial fairness, and a relationship planted in synthetic data is not evidence about how real
insurers price.

Names are realistic for the place and the person. Each household is given a synthetic race and
ethnicity group drawn from its ZIP code's Census mix (spouses share it about 90% of the time). Surnames
come from the Census 2010 surname table for that group, and first names from Social Security first-name
frequencies for the driver's sex and decade of birth, weighted to the group with Tzioumis' (2018) data
(`autoins/names.py`): a man born in the 1950s is likely a Robert or a David, a woman born in the 2000s an
Olivia or an Emily. A married couple usually shares the husband's surname. How often a wife keeps her own
follows the Pew Research Center (2023): about 10% of white, 9% of Black and 30% of Hispanic wives, 25% of
Asian wives (assumed; Pew had too few to report) and 14% of others. Children take their father's surname,
or their mother's new husband's when she has remarried. Beyond names the group is used for nothing: risk,
prices and claims depend on ZIP-level crash and theft data and on the driver, never on it. It appears
only in the answer key (`driver_truth.race_ethnicity`), so instructors can set a fairness audit: estimate
each driver's race from surname and address with BISG (Bayesian Improved Surname Geocoding, the method
Colorado's rules for insurers under SB21-169 and the CFPB use), test premiums for disparate impact, and
check the estimates against the truth. A name works as a stand-in for race and ethnicity, which is
exactly why it must never be a rating variable. The first-name weights are statistical patterns in the
sources, with their limits: Tzioumis' shares come from adult mortgage applicants and are re-based to the
2010 population, not to each birth cohort, and about a third of names given since 2000 are missing from
that list and get the population's mix.

## Assumptions and limits

[docs/limitations.md](docs/limitations.md) collects these, the data's gaps and its appropriate uses in
one place, for sharing.

All assumptions live in `autoins/config.py` and `autoins/telematics.py`, each marked ANCHORED (published
figure), TUNED (set to hit an anchored target) or ASSUMED (judgment). The ones that matter most:

- **Suburban hazard is modeled, not observed.** Chicago's crash data covers the city only.
  Suburban ZIPs get the city's income gradient at an assumed lower level.
- **City hazard is damped.** Raw police-record rates vary about sevenfold across city ZIPs; an
  exponent narrows that to a range typical of rating territories.
- **Benchmarks are national or statewide**, not Chicago-specific or carrier-specific, and cost trends
  for 2025 and 2026 are assumed. Frequency and severity are compared approximately on the national table's
  published definitions (see "Frequency and severity against national figures"), and premiums by coverage
  and physical damage take-up with Illinois' averages, which shows the overall scale is reasonable. It
  does not validate anything finer: results by subgroup, how variables depend on each other, large-loss
  tails or local geography are assumed or tuned, not checked against data.
  [docs/benchmarks.md](docs/benchmarks.md) says, benchmark by benchmark, which were tuned and which held
  out, and how far the tails (total losses, claims closed without payment, the largest claims) sit from
  published figures.
- **Physical damage rests on a reading of the benchmark.** The national table is taken to be net of
  salvage and subrogation (see that section for why). If it is not, collision and comprehensive payments
  here are about a quarter too high against it, and they would then sit below Illinois' premiums at
  industry loss ratios; the two cannot both be matched on that reading.
- **Vehicle values are modeled.** A car's value is its model year's base price, a depreciation curve
  (ASSUMED shape) and the Manheim used-vehicle index by year, moved by the car's own condition and its
  odometer against the norm for its age (both assumed). It is not a valuation service's figure for the car,
  and trim levels are not modeled.
- **The market is stylized.** One market rate level stands for every competitor, shopping follows an
  assumed season and year, and the company's price position is the same for every customer on a given
  day apart from random spread. There are no competitor names, no advertising, and no agency
  appointments during the extract; agencies are terminated at an assumed 1.5% a year, after which they write no
  new business while their books run on. Agency sizes,
  the claim and market effects on renewal and the underwriting rule for non-renewal are ASSUMED.
- **The ledger is a summary.** It holds what the published tables support and nothing else (see "The
  general ledger"): opening cash and surplus are assumed (half a year's premium for two companies, a full year's
  for the parent), as are the general expense ratio, the investment yields, the claims department's pay by job
  title, its benefits load and yearly pay levels, the capital rule (above 3.0 times surplus, back to 2.5), the
  plan loss ratios and development pattern behind the bulk reserve and the terms of the two reinsurance treaties;
  there are no bonds or stocks, income tax, dividends or reserve for unpaid adjustment expenses, and entries are
  monthly totals.
- **The rating plan's experience is simulated from the truth.** Apart from the filed discounts,
  relativities are fitted to three years of claims drawn around the true expected losses on the opening
  book, credibility-weighted with a bureau relativity that is the truth off by a random 5%, then distorted
  on purpose. A real carrier's experience also carries changes in its book, reporting and development, and
  its rates take effect a year or more after the experience period with trend and lags estimated, so the
  plan here is still cleaner than a real one. It is a teaching design, not evidence about a real carrier.
- **The hidden traits are assumed.** Household stability, the new-customer effect, and the channel and
  agency effects (sizes, shapes and what each drives) are ASSUMED. The new-customer effect is sized to a
  published gap between new and renewal loss ratios (13 points across 25 books; Wu and Lin 2009); nothing
  else about them is checked against data. The filed discount percentages are typical of filed plans, not
  taken from one.
- **The working calendar is partly real.** Crash and theft days follow Chicago's daily counts, which are
  police reports for the city, not insurance claims for the metro area. Hold-over of weekend notices, the
  weekday mix of quotes and effective dates, and loss times for causes other than crashes and thefts are
  ASSUMED.
- **Billing and payment detail are stylized.** Plans, fees, how often customers pay late, how balances are
  collected, vendor shares, payment methods, clearing times, staffing and authority limits are ASSUMED
  (`autoins/billing.py`, `autoins/payments.py`). They change no premium, loss or date in the other tables;
  staffing sets the claims department's cost in the ledger. A renewal's first bill is due an assumed 10 days
  after the renewal date.
  Bills and receipts before the start date exist only for the terms in the data.
- **Vehicle popularity comes from crashes.** Model shares are measured on vehicles in Chicago crashes,
  which over-represent cars that are driven more and crash more, and city cars over suburban ones (the
  density tilt for pickups partly corrects this). The crash records' pick list lacks some models and
  mislabels others, so some shares rest on a sales prior. Prices are approximate base prices, used only
  to scale repair and total-loss costs and to set the price and symbol bands; a model year's engine,
  drive and body are its most common configuration.
- **Vehicle ages are tuned to Chicago.** About nine years on average in force, as on Chicago's roads in
  2021 to 2025; the US fleet average is a little older (about 12.6 years in 2024). Households buy a little over
  a quarter of their cars new (Cox Automotive's new and used retail sales in 2024); how that varies with income,
  the lease shares and the loan caps by car age are ASSUMED.
- **Fault shares are simple.** `insured_fault_pct` scales liability payments and caps subrogation, under
  Illinois' modified comparative negligence, but the shape is assumed (seven at-fault crashes in ten are settled
  as wholly the insured's fault, eight not-at-fault crashes in ten as wholly the other driver's), fault is shared
  between two parties only, and the insured's own uninsured motorist claim is not reduced by their share.
- **Claims before the start date go back one year.** The simulation runs a warm-up year (2021): the
  part of each opening term before the start date. The extract opens with the claims then open, their
  reserves and their later payments, and at-fault claims settled before it are on the drivers' records.
  Earlier terms' claims are not simulated, so the first calendar year still lacks payments on older
  accidents, which matters for bodily injury, and whole-company calendar-year figures for 2022 are a
  little low. Development triangles for accident years 2022 onward are complete. The warm-up reaches back
  a year at most, and no earlier than 2021, where the reference calendars begin.
- **The rate schedule is stylized**: +48% cumulative between April 2022 and March 2025, then a 2%
  cut in June 2026. Telematics discounts are not offset in the base rates.
- **Telematics is a stylized program.** Take-up, discounts, drop-out, the score formula and the 7%
  behavior effect are ASSUMED, shaped on published descriptions of US programs. A member who leaves
  mid-term keeps the discount until the renewal, and the behavior effect applies until then too.
- **Catastrophes are real storms with simulated losses.** The ten catastrophes are storms from NOAA's
  Storm Events Database for the seven counties, 2023 to 2026 (hail, flash floods and derechos):
  their date, place, peril and relative size are real, and the claims and losses on them are simulated
  (`scripts/build_catastrophe_events.py` derives them; `autoins/config.py`, `CAT_EVENTS`). How likely a
  car near a storm's center is to be hit is ASSUMED. NOAA publishes with a lag of a few months, so the
  latest storms may be missing.
- **Household dynamics are partly sourced.** Mover, divorce, marriage, mortality, licensing and
  vehicle-ownership rates come from public data (see "Dates and timing"); how often households add
  or sell cars, how often a leaving driver takes a car, and the shapes by age are judgment calls.
  Income stays fixed for a policy's life and homeowner status changes only with a move; the insurance
  score, payment plan, multi-policy status and company move at assumed rates, drivers start and stop work as
  they age, and coverage changes mid-term (an assumed 4 to 5 changes per 100 policy-years) as well as at renewal.
- **Report lags rest on one published study** (one insurer, 1996 to 2005). Lags beyond a year are
  probably understated there, so treat the IBNR tail as indicative.
- **Timing assumptions** (rating lead times, the pre-renewal review's 65 to 79 days, driving-record posting
  lags, replacement delays, payment patterns, total-loss valuation, endorsement processing lags) are judgment
  calls, marked ASSUMED in
  `autoins/config.py` and `autoins/claims.py`.
- **Identifiers and symbols are fictional.** VINs have a valid check digit but begin with `0`, which no
  manufacturing region uses; policy, claim, quote, invoice and check numbers follow this dataset's own
  formats; the dates the company's systems went live, from which integer keys count, are ASSUMED; license
  numbers are masked; company codes only look like NAIC codes; and the vehicle symbols are this dataset's
  own scales, not ISO's licensed ones.
- **Claimants are people, thinly.** `claimant` holds the people outside the policy who claim (name, sex, date of
  birth, home ZIP) and `claim_feature.claimant_id` names them; the policy's own listed drivers are named by
  `claim_feature.injured_driver_id`. About 1.5% of claimants are on a second claim, on another policy at least
  six months later. The two claims are unrelated: no ring, staged accident or other fraud is planted, a claimant
  is never one of the company's insureds, and nobody is on more than two claims.
- **Not modeled:** fraud itself (only referrals and their investigations), planted errors or irregularities
  for audit tests, reinstatement after a gap in cover, billing accounts spanning several policies, trip-level
  telematics data, and the edit errors and out-of-sequence bookings of production data. The dataset is an analytical extract for teaching: it is not a model of a policy
  administration, billing or claims system.

## How it compares with an insurer's own data

The structure follows how insurers hold their data. `exposure` is the policy-level exposure
database actuaries build for ratemaking: one record per vehicle per period, split at mid-term
changes, carrying the characteristics in force (as in the CAS ratemaking text, Werner and Modlin).
`claim_feature` is one row per coverage and claimant, the grain of a claim system's
exposures and of NAIC market conduct claim counts. Claims link to the rating record they arose
under, as statistical plans require; payments, voids and recoveries form a transaction ledger; and
premium is booked as policy transactions with effective and accounting dates. `vehicle_model_year` is
the kind of make, model and model-year table insurers license for rating, and the telematics tables
hold what a usage-based program records. Public alternatives are far thinner: French motor data
(`freMTPL2`) has one row per policy and undated claims, the CAS Loss Reserve Database holds
company-level triangles only, and the real portfolio in `real_data/` is a single table with one row per
vehicle per year (see "Compared with a real insurer's data").

Around those sit the records operations and accounting keep: a bill and a receipt for every premium
dollar, commission on every premium transaction and a monthly statement for every agency, for every claim
payment a payee, a method, a check number, a clearing date and an approver with a payment authority, and
a general ledger whose monthly entries add those subledgers up. Vehicles are identified by VIN, as
policies are written, and carry an Illinois license plate.

It also has what reserving, claims and pricing work rely on: case reserve history (`claim_reserve_transaction`,
as in claim systems' reserve transactions and statistical plans' outstanding-loss records), expense
split into defense and cost containment versus adjusting and other with expense reserves, limits and
deductibles on each rating record, VIN patterns and vehicle symbols (fictional, in the shape
statistical plans use), underinsured motorist, rental and towing coverages, claim detail (attorney and
suit dates, fault percentage, injury type, police report, fraud referral), applied discounts, SR-22
filings, telematics scores, and a quote funnel with quotes that never bound.

Real data would still have, and this dataset does not:

| Gap | Real-world source |
|---|---|
| Claims from before the warm-up year still open on the start date (the rest of the opening claim inventory) | Claim systems |
| Claimants who are also the company's insureds; rings and staged accidents | Claim systems |
| Reinstatement after a gap in cover; billing accounts that span several policies | Billing systems |
| Journal entries for each transaction; bonds and stocks, income tax and dividends in the ledger | Accounting systems |
| Exclusions added or lifted mid-term; street addresses | Policy systems; statistical plans report the garaging ZIP |
| Custom equipment coverage | Illinois coverage menu |
| Recovery reserves, proven fraud, secondary diagnoses and medical bills | Claim systems; Medicare Section 111 reporting |
| Trip-level telematics data; reinsurance beyond two assumed treaties | Telematics vendors; ceded statistical data |
| Edit errors, out-of-sequence bookings, missing values | Every production system |

Real data never contains the answer key (true expected losses, latent risk, true mileage,
unreported claims), and analytic extracts usually drop names. Insurer data is rarely public
because of privacy law (Gramm-Leach-Bliley, the Illinois Insurance Information and Privacy
Protection article, the Driver's Privacy Protection Act, and the Fair Credit Reporting Act for
claims-history reports), competitive confidentiality, and licensing of statistical plan layouts and
vehicle symbols.

## Sources

| Used for | Source |
|---|---|
| ZIP demographics | US Census Bureau, American Community Survey 2020-2024 5-year tables |
| ZIP to county, land area, coordinates | US Census Bureau 2020 ZCTA relationship file and 2024 gazetteer |
| ZIP place names | GeoNames postal code data, CC BY 4.0 |
| City crash hazard, seasonality | City of Chicago Data Portal, Traffic Crashes (drivers by home ZIP, 2021-2025) |
| City theft hazard, seasonality, yearly trend | City of Chicago Data Portal, Crimes (motor vehicle theft, 2021-2026) |
| Vehicle makes, models and model years; size class, drive, engine, fuel | US EPA and Department of Energy, fuel economy data (fueleconomy.gov, `vehicles.csv`) |
| Vehicle popularity and vehicle age | City of Chicago Data Portal, Traffic Crashes - Vehicles (2021-2025, vehicles in personal use) |
| Surnames by race and ethnicity | US Census Bureau, Frequently Occurring Surnames from the 2010 Census |
| First names by sex, decade of birth and race and ethnicity | Social Security Administration national baby names (1880-2025); Tzioumis (2018), "Demographic aspects of first names", Scientific Data (Harvard Dataverse, CC0), re-based to the Census 2010 population mix |
| Frequency and severity benchmark | Triple-I, "Facts + Statistics: Auto insurance", table "Private Passenger Auto Insurance Losses, 2015-2024" (source: ISO, a Verisk business), with its footnotes on expenses, deductible and excluded losses |
| Real-portfolio comparison | Lledó and Pavía, "Dataset of an actual motor vehicle insurance portfolio", Mendeley Data v2 (2024), doi:10.17632/5cxyb5fp4f.2, CC BY 4.0 |
| Underinsured motorist limits | 215 ILCS 5/143a-2(4) (limits less amounts recovered from the at-fault driver's insurer) |
| Loss ratio and rate change calibration | APCIA; S&P Global Market Intelligence and RateWatch; AM Best; Illinois Department of Insurance market share and cost containment reports; Texas DOI Insurance Expense Exhibit (LAE) |
| Minimum limits | Illinois Department of Insurance (25/50/20, uninsured motorist 25/50) |
| Physical damage take-up and average premiums by coverage | NAIC Auto Insurance Database, average premium supplement (Illinois, 2022 to 2024: average premium per insured car-year for liability, collision and comprehensive; collision and comprehensive per liability car-year) |
| Salvage and subrogation; collision severity by deductible | Verisk, "2024 Executive Insights: Personal Auto", 1st edition (salvage 10.1% and subrogation 14.0% of collision indemnity over five years; severity by deductible) |
| Used-car prices | Cox Automotive, Manheim Used Vehicle Value Index (year-end levels 2021 to 2025) |
| Repair costs and total losses | CCC Intelligent Solutions, Crash Course reports (average repair cost about $4,730 in 2024; average total-loss vehicle value $13,400 to $13,700; 22% to 23% of appraisals total losses) |
| Market rate level | S&P Global RateWatch (2022 to 2024) and AM Best (2025), as for the rate changes |
| Claim report lags | CAS Loss Simulation Model Working Party (Ball State University paper), bodily injury and collision report lags |
| Loss days and times of day | City of Chicago Data Portal: Traffic Crashes (crashes by day, 2021 to 2026, and by weekday and hour) and Crimes (motor vehicle theft, the same) |
| Holidays | US federal holidays (5 U.S.C. 6103), as observed, and the day after Thanksgiving |
| New business against renewals | Wu and Lin, "Large Scale Analysis of Persistency and Renewal Discounts for Property and Casualty Insurance", CAS E-Forum, Winter 2009 (new business loss ratios 13 points above renewal across 25 books) |
| Check digits | VIN: 49 CFR 565. Policy number: ISO 7064 MOD 97-10, as IBANs use |
| Claims closed without payment | WSJ analysis of insurer filings with the NAIC, 2025 |
| Statutes of limitations, owner-retained salvage | 735 ILCS 5/13-202 and 13-205; 625 ILCS 5/3-117.1 |
| Notice of cancellation for non-payment (at least ten days) | 215 ILCS 5/143.15 |
| Notice of a transfer between a group's companies (at least 60 days before the renewal) | 215 ILCS 5/143.11b; Illinois Department of Insurance, Review Requirements Checklist, Private Passenger Auto (rev. 08/22/2025) |
| Grounds for non-renewing a policy in force five years or more | 215 ILCS 5/143.19.1, as quoted in the Illinois Department of Insurance's private passenger auto filing checklist (pp. 13-14) |
| Catastrophes | NOAA National Centers for Environmental Information, Storm Events Database (hail, wind, tornado and flood reports for the seven counties) |
| Married women who keep their surname | Pew Research Center (2023), by race and ethnicity |
| Moves, living with parents, marriage and divorce | US Census Bureau ACS 2024 1-year (B07013, B07201, B12001, B12503) and CPS ASEC 2025 (table AD-1) |
| Mortality | CDC NCHS Data Brief 548 (2024 death rates by age) |
| Teen licensing | FHWA Highway Statistics 2024, table DL-20 |
| Vehicle ownership and loans | S&P Global Mobility / IHS Markit ownership spells and lease loyalty; Experian State of the Automotive Finance Market (loan terms, lease share); Cox Automotive (2024 new and used retail sales); Edmunds Used Vehicle Report (2024 trade-in ages) |
| Telematics trips | FHWA, Summary of Travel Trends: 2017 National Household Travel Survey (trip length, miles a day) |
| Claims department pay | BLS Occupational Employment and Wage Statistics, May 2023 (Chicago-Naperville-Elgin: claims adjusters, examiners and investigators; managers, all other); BLS Employer Costs for Employee Compensation, December 2023 |
| Statutory accounting and capital | SSAP No. 53 (written premium on the effective date); SSAP No. 97 (subsidiaries at their statutory equity); NAIC IRIS ratio of net premiums written to surplus (usual range up to 300%) |
| Total-loss handling | CCC Crash Course (valuation times, total-loss share); Hi Marley 2023 |
| Attorney involvement and litigation | Insurance Research Council, auto injury claims study (2026) and survey of claimants (2026) |
| Comparative fault | 735 ILCS 5/2-1116 (no recovery above 50% fault) |

The small files under `reference/` are derived from these and are committed, so generating data
needs no network access. To rebuild them (needs `shapely` and network access):

```bash
python scripts/fetch_public_data.py
```

```bash
python scripts/build_reference_data.py
```

```bash
python scripts/build_vehicle_catalogue.py
```

```bash
python scripts/build_calendar_reference.py
```

```bash
python -I scripts/build_name_reference.py
```

ssa.gov refuses some automated downloads; if the name builder reports that, download
`https://www.ssa.gov/oact/babynames/names.zip` in a browser, save it as
`reference/_cache/ssa_names.zip` and run it again.

## Layout

```
generate.py              command-line entry point
validate.py              calibration and integrity report
autoins/config.py        every assumption
autoins/population.py    households (and their hidden stability), agencies, drivers, vehicles, coverages
autoins/names.py         driver names from ZIP-level Census make-up (used for nothing else)
autoins/truth.py         true frequency and severity, expected loss, claim simulation
autoins/rating.py        the insurer's rating plan: filed discounts, and the rest fitted around them to simulated
                         claims experience with credibility
autoins/telematics.py    the Lakefront DriveCheck usage-based program
autoins/simulate.py      term-by-term simulation: rating, telematics, retention (price, claims, the market),
                         underwriting review, household changes, claims
autoins/claims.py        claim lifecycle: payments, reserves, claim detail, valuation cut-off
autoins/quotes.py        the new-business quote funnel: quotes, their versions and underwriting declines
autoins/market.py        the market: seasonal shopping, the company's rates against the market's, conversion
autoins/ledger.py        the general ledger and agency commission statements, from the published tables
autoins/reserving.py     the bulk (incurred but not reported) reserve estimates behind the ledger
autoins/reinsurance.py   the quota share and catastrophe treaties: ceded premium, reserves and recoveries
autoins/billing.py       bills and cash: installments, late and returned payments, refunds, write-offs
autoins/payments.py      claims staff, the office holding each claim, vendors, and each claim payment's payee,
                         check and approver
autoins/claim_files.py   claim handling and status history, special investigations files, claimants, diagnoses
autoins/identifiers.py   business keys (policy, claim and quote numbers, VINs) and integer keys from the company's
                         system counters, in creation order
autoins/refdata.py       reference data and the calendar: seasonality, real crash days, business days
autoins/tables.py        output tables and answer key
autoins/schema.py        each table's primary key and foreign keys (declared in the SQLite release)
output/                  where generate.py writes (ignored by git; published as releases)
samples/                 first 100 rows of every table (written by the samples workflow)
site/                    the website's content: pages in Markdown, the data dictionary (also each release's
                         data_dictionary.csv), the territory map, icons, stylesheet and fonts
web/                     the website: a React app on Cloudflare Workers with the SQL viewer on D1 (web/README.md)
reference/               ZIP reference data, vehicle catalog and its curation, names, Chicago's daily crash and
                         theft index and hour-of-day profiles
real_data/               a real motor insurance portfolio, for comparison (CC BY 4.0)
docs/                    limitations; comparison with the real portfolio; benchmarks; old-to-new schema map; review
                         response
scripts/                 build reference/ from public sources (ZIPs, vehicles, names, calendar) and the catastrophe
                         list from NOAA (build_catastrophe_events.py); package releases (CSV, SQLite, Parquet);
                         samples; real-data comparison; readme_figures.py prints the run figures the documentation
                         quotes; seed_spread.py builds several seeds and reports each validator band's spread;
                         reserve_diagnostics.py shows case reserve runoff and revisions by coverage and age
.github/workflows/       release and samples workflows, and the website's checks and data loading
tests/                   python -m unittest discover tests
CHANGELOG.md             what changed, and why, since the first version
```
