# Benchmarks: what the data is compared with, and how far to trust each comparison

Every figure the generator is held to or compared with, where it comes from, what it counts, and whether the
generator was tuned to it or it was held out. Then how much each figure moves from seed to seed, a few tail and
joint diagnostics, and how the case reserves ran off. The figures in sections 2 to 4 are from five builds at the
default size (43,368 policies ever written; seeds 20250101, 7, 11, 23 and 42) and can be reproduced with:

```bash
python scripts/seed_spread.py --work /tmp/seeds --markdown
python scripts/reserve_diagnostics.py /tmp/seeds/seed_* --markdown
```

**Tuned** means a generator parameter was chosen so the book lands on the figure, so agreement is by
construction and is not evidence of realism. **Checked** means the figure was not used to set any parameter;
agreement is (weak) evidence. **Diagnostic** means there is no band: the figure is reported, with an outside
value where one is published on comparable terms. **Assumed** means the band is a judgment with no single
published source. None of the sources is a Chicago or a single-carrier figure, and the book is one metropolitan
area, so even a checked figure only says the data is in a plausible range.

## 1. The benchmark sheet

| Figure | Source, year | Geography | Units and inclusion rules | Band (validate.py) | Use |
|---|---|---|---|---|---|
| Claim frequency and severity: bodily injury, property damage, collision, comprehensive | Triple-I, "Private Passenger Auto Insurance Losses, 2015-2024" (source: ISO, a Verisk business); 2022-2024 | US, less Massachusetts, most no-fault states (BI) and Michigan and New Jersey (PD) | Paid claims per 100 earned car-years and paid per claim, calendar year, all limits combined. BI and PD severity include loss adjustment expense; collision and comprehensive at a $500 deductible, comprehensive without wind and water and with glass. Salvage and subrogation taken off physical damage (an ASSUMED reading: the table does not say). Counting rules (per claimant or per accident) unpublished | Tuning bands on the whole book; like for like, frequency 0.85 to 1.45 and severity 0.85 to 1.15 times national | Tuned (peril rates, severity medians and trend) |
| Loss ratio by accident year | APCIA (2022) and S&P Global (2023-2025), US private auto; Illinois Department of Insurance market share reports | US and Illinois | Incurred losses without LAE over earned premium, direct; catastrophes included. Compared with the answer key's expected loss ratio plus the year's catastrophes, so claim luck is left out | About 5 points either side of the US and Illinois figures | Tuned (target loss ratio, rate changes) |
| Actual against expected loss ratio by accident year | The answer key | This book | Actual incurred loss ratio without catastrophes over its expected one | 0.85 to 1.15 | Checked (consistency of the simulation, not realism) |
| Average premium per insured car-year: liability, collision, comprehensive | NAIC Auto Insurance Database, average premium supplement, 2024 edition; 2022-2024 | Illinois | Written premium per written car-year of each coverage | 0.90 to 1.30 (liability), 0.80 to 1.20 (collision), 0.75 to 1.20 (comprehensive) | Checked: premiums follow from the losses and the target loss ratio, not from these |
| Collision and comprehensive take-up | NAIC Auto Insurance Database, 2023 | Illinois | Cars with the coverage per liability car-year: 82.6% and 87.5% | ±4 points | Tuned (`FULL_COVERAGE`, `P_COMP_ONLY`) |
| Annualized policy retention | none | - | Ended terms lost to cancellation or non-renewal, annualized | 78% to 90% | Assumed |
| Drivers with no violation, no at-fault accident in 3 years | none | - | Share of drivers on the policy | 78% to 90%; 86% to 95% | Assumed |
| New business expected loss ratio above renewals | Wu and Lin, CAS E-Forum, Winter 2009 (13 points across 25 books) | US | Expected (answer key) loss ratio, points | 5 to 16 | Tuned (new-customer effect) |
| Terms with a claim lost more often than terms without | Lledó and Pavía, real portfolio (1.45 times; docs/real_data_comparison.md) | Spain | Policies lost per year, ratio | 1.20 to 1.70 | Tuned (claim effect on renewal) |
| Crashes on Thursdays and Fridays against Sundays and Mondays | City of Chicago Traffic Crashes (about 1.16) | Chicago | Crash claims by weekday | 1.05 to 1.28 | Tuned (loss days are drawn from the real crash days) |
| Quotes in February to April against October to December; conversion after a rate increase; company share of non-renewals; renewal of exclusive-agent customers above direct; agency spread of expected loss ratio; whole-dollar injury settlements; first month's exposure | none | - | See validate.py | See section 2 | Assumed |
| Claims closed without payment | Wall Street Journal analysis of insurer filings with the NAIC, 2025 | US | Share of closed claims: about 45% of liability and medical, just under 25% of collision and comprehensive | none | Tuned, then diagnostic (section 3) |
| Total-loss share; value and age of total losses | CCC Intelligent Solutions, Crash Course 2025 and 2026 | US | Share of appraised vehicle claims (first and third party, glass apart, paid or not): 22.1% in 2024, 22.8% in 2025. Average total-loss vehicle value $13,400 to $13,700 (2024-25); 72% of total-loss valuations on cars seven or more years old | none | Value informed the residual values; the rest held out (section 3) |
| Average age of cars | S&P Global Mobility: 12.6 years (2024), 12.8 (2025) | US light vehicles in operation | Registered vehicles, not insured ones | none | Held out (section 3); the fleet is tuned to Chicago crash records instead |
| Vehicle ages in force | City of Chicago Traffic Crashes - Vehicles, 2021-2025 | Chicago | Personal vehicles in crashes: mean age 8.9 to 9.8 years, 41% to 48% ten or more years old | none | Tuned (`FLEET_AGE`) |
| Claim report lags | CAS Loss Simulation Model Working Party (one insurer, 1996-2005) | US | Bodily injury report lags | none | Tuned |
| Attorney involvement | Insurance Research Council, 2026 | US | 57% of BI claimants in 2022 | none | Tuned |
| Miles driven per vehicle | FHWA Highway Statistics, Table VM-1: 11,026 miles in 2023, 10,812 in 2024 | US light-duty vehicles | True miles per car-year (answer key); a metropolitan book runs below the nation | 9,000 to 11,500 | Anchored |
| Age when first licensed | FHWA Highway Statistics, Table DL-20: 26%, 44% and 60% of 16-, 17- and 18-year-olds hold a license | US | Drivers 25 and over first licensed before 17; at 21 or later | 22% to 45%; 8% to 30% | Anchored (the adult tail is assumed) |
| Tax and fees on a total loss | 215 ILCS 5/154.9; 50 Ill. Adm. Code 919.80 | Illinois | Sales tax and title and transfer fees reimbursed when the insured replaces the car within 30 days of the settlement | a rule the validator checks | Anchored rule; the tax rates and fees are assumed |
| Unclaimed property | 765 ILCS 1026/15-201, 15-403, 15-501, 15-603 | Illinois | A check outstanding three years by June 30 is reported and remitted before November 1; notice to an owner of $50 or more 60 days to a year before | a rule the validator checks | Anchored |
| Premium tax | 215 ILCS 5/409 | Illinois | 0.5% of premiums written | a rule the validator checks | Anchored |

## 2. How much the validator's figures move between seeds

| figure | mean | range | band | seeds inside |
|---|--:|--:|--:|--:|
| share of quotes revised before the customer decided | 28.7% | 28.6% to 28.9% | 26.0% to 33.0% | 5 of 5 |
| share of quotes declined by underwriting | 4.4% | 4.3% to 4.4% | 2.5% to 6.0% | 5 of 5 |
| licensed before 17 | 31.5% | 31.2% to 31.8% | 22.0% to 45.0% | 5 of 5 |
| licensed at 21 or later | 19.7% | 19.5% to 19.9% | 8.0% to 30.0% | 5 of 5 |
| mean true annual mileage | 9,673 | 9,586 to 9,733 | 9,000 to 11,500 | 5 of 5 |
| non-payment cancellations of renewals switched from paid in full to a monthly plan, against that plan's rate on terms already on it (those who paid in full are steadier payers, so below 1) | 0.46 | 0.38 to 0.56 | 0.10 to 2.00 | 5 of 5 |
| conversion of quotes offered to prospects with no prior insurance and a low score, against the rest's (underwriting declines do not empty its quotes not taken) | 0.96 | 0.90 to 1.07 | 0.40 to 1.40 | 5 of 5 |
| reinstated share of non-payment cancellations | 21.6% | 21.3% to 21.9% | 12.0% to 35.0% | 5 of 5 |
| coverage changes per 100 policy-years | 4.15 | 4.06 to 4.20 | 3.00 to 6.50 | 5 of 5 |
| median age at retirement | 64.00 | 64.00 to 64.00 | 58.00 to 69.00 | 5 of 5 |
| payment plan changes at renewal | 2.4% | 2.3% to 2.4% | 1.0% to 4.5% | 5 of 5 |
| company changes at renewal | 3.0% | 3.0% to 3.1% | 1.0% to 5.0% | 5 of 5 |
| score reordered at renewal | 28.2% | 28.1% to 28.4% | 15.0% to 45.0% | 5 of 5 |
| roadside assistance claims a year per 100 cars with towing and labor cover (assumed: about 8) | 7.98 | 7.94 to 8.02 | 6.50 to 9.50 | 5 of 5 |
| share of car-years without collision that carry uninsured motorist property damage (assumed: 35%) | 34.4% | 33.5% to 35.0% | 25.0% to 45.0% | 5 of 5 |
| share of policies that list an excluded driver (assumed: 2%) | 2.0% | 2.0% to 2.1% | 1.2% to 3.0% | 5 of 5 |
| share of policies mailed to another ZIP code than the garaging one | 2.9% | 2.8% to 3.0% | 1.5% to 4.5% | 5 of 5 |
| odometer miles per year of age | 8,072 | 8,051 to 8,101 | 6,000 to 11,000 | 5 of 5 |
| BI frequency per 100 car-years (tuning band) | 0.79 | 0.75 to 0.82 | 0.70 to 1.15 | 5 of 5 |
| BI average paid loss (tuning band) | 26,073 | 25,192 to 27,164 | 20,000 to 30,000 | 5 of 5 |
| PD frequency per 100 car-years (tuning band) | 2.77 | 2.74 to 2.79 | 2.40 to 3.40 | 5 of 5 |
| PD average paid loss (tuning band) | 6,844 | 6,729 to 6,961 | 5,800 to 7,400 | 5 of 5 |
| COLL frequency per 100 car-years (tuning band) | 5.36 | 5.32 to 5.43 | 4.00 to 6.20 | 5 of 5 |
| COLL average paid loss (tuning band) | 6,815 | 6,684 to 6,990 | 5,400 to 7,400 | 5 of 5 |
| COMP frequency per 100 car-years (tuning band) | 6.12 | 6.04 to 6.16 | 4.60 to 6.80 | 5 of 5 |
| COMP average paid loss (tuning band) | 2,949 | 2,875 to 3,010 | 2,200 to 3,400 | 5 of 5 |
| non-catastrophe incurred vs answer-key expected (all coverages) | 1.01 | 0.99 to 1.02 | 0.93 to 1.07 | 5 of 5 |
| BI frequency relative to national, like for like | 1.12 | 1.04 to 1.21 | 0.85 to 1.45 | 5 of 5 |
| BI severity relative to national, like for like | 0.97 | 0.93 to 1.08 | 0.85 to 1.15 | 5 of 5 |
| PD frequency relative to national, like for like | 1.14 | 1.10 to 1.17 | 0.85 to 1.45 | 5 of 5 |
| PD severity relative to national, like for like | 1.04 | 1.03 to 1.05 | 0.85 to 1.15 | 5 of 5 |
| COLL frequency relative to national, like for like | 1.32 | 1.28 to 1.36 | 0.85 to 1.45 | 5 of 5 |
| COLL severity relative to national, like for like | 0.95 | 0.92 to 0.98 | 0.85 to 1.15 | 5 of 5 |
| COMP frequency relative to national, like for like | 1.20 | 1.16 to 1.22 | 0.85 to 1.45 | 5 of 5 |
| COMP severity relative to national, like for like | 1.04 | 1.01 to 1.07 | 0.85 to 1.15 | 5 of 5 |
| liability premium per insured car-year relative to Illinois, 2022-2024 | 1.06 | 1.00 to 1.10 | 0.90 to 1.30 | 5 of 5 |
| collision premium per insured car-year relative to Illinois, 2022-2024 | 0.89 | 0.86 to 0.93 | 0.80 to 1.20 | 5 of 5 |
| comprehensive premium per insured car-year relative to Illinois, 2022-2024 | 0.92 | 0.90 to 0.94 | 0.75 to 1.20 | 5 of 5 |
| 2022 loss ratio excluding catastrophes relative to its expected | 1.02 | 0.96 to 1.08 | 0.85 to 1.15 | 5 of 5 |
| 2023 loss ratio excluding catastrophes relative to its expected | 1.03 | 1.01 to 1.05 | 0.85 to 1.15 | 5 of 5 |
| 2024 loss ratio excluding catastrophes relative to its expected | 1.04 | 1.02 to 1.08 | 0.85 to 1.15 | 5 of 5 |
| 2025 loss ratio excluding catastrophes relative to its expected | 1.00 | 0.92 to 1.08 | 0.85 to 1.15 | 5 of 5 |
| 2022 expected loss ratio (answer key) plus catastrophes vs industry | 80.5% | 78.5% to 82.1% | 74.0% to 85.0% | 5 of 5 |
| 2023 expected loss ratio (answer key) plus catastrophes vs industry | 77.6% | 74.9% to 79.4% | 68.0% to 80.0% | 5 of 5 |
| 2024 expected loss ratio (answer key) plus catastrophes vs industry | 67.6% | 65.4% to 69.5% | 59.0% to 70.0% | 5 of 5 |
| 2025 expected loss ratio (answer key) plus catastrophes vs industry | 64.3% | 62.3% to 66.1% | 55.0% to 67.0% | 5 of 5 |
| overall loss ratio | 71.9% | 69.8% to 74.2% | 62.0% to 76.0% | 5 of 5 |
| first month's exposure relative to the first year's average | 0.97 | 0.97 to 0.97 | 0.85 to 1.15 | 5 of 5 |
| share of drivers with no violation in 3 years | 87.9% | 87.7% to 88.0% | 78.0% to 90.0% | 5 of 5 |
| share of drivers with no at-fault accident in 3 years | 93.1% | 92.8% to 93.3% | 86.0% to 95.0% | 5 of 5 |
| annualized policy retention | 81.5% | 81.3% to 81.7% | 78.0% to 90.0% | 5 of 5 |
| new business expected loss ratio above renewals (points) | 9.01 | 8.35 to 9.93 | 5.00 to 16.00 | 5 of 5 |
| spread of expected loss ratio across agencies with 500+ car-years (90th less 10th percentile, points) | 14.52 | 13.37 to 15.37 | 6.00 to 25.00 | 5 of 5 |
| quotes in February to April relative to October to December | 1.20 | 1.20 to 1.21 | 1.08 to 1.40 | 5 of 5 |
| conversion after a rate increase relative to before it | 0.81 | 0.78 to 0.84 | 0.60 to 0.92 | 5 of 5 |
| terms with a claim end the policy more often than terms without (ratio) | 1.65 | 1.63 to 1.67 | 1.20 to 1.70 | 5 of 5 |
| share of non-renewals that are the company's decision | 4.3% | 4.1% to 4.6% | 3.0% to 15.0% | 5 of 5 |
| renewal rate of exclusive-agent customers above direct customers (points) | 4.28 | 3.92 to 4.70 | 1.00 to 8.00 | 5 of 5 |
| share of paid bodily injury settlements that are whole-dollar amounts | 86.9% | 84.5% to 88.2% | 75.0% to 95.0% | 5 of 5 |
| crashes on Thursdays and Fridays relative to Sundays and Mondays | 1.15 | 1.13 to 1.18 | 1.05 to 1.28 | 5 of 5 |

Every integrity check passes on every seed, and every calibration band holds on all five. The overall loss ratio
runs from 69.8% to 74.2%: seed 42, at 74.2%, ran a little above its expected loss ratio in every year, and the
default seed, at 73.0%, drew a heavy 2022 and 2024 (1.08 times their expected loss ratios), which is claim luck of
the size the bands allow for. The calibration figures that matter most for analysis are the
frequencies, severities and loss ratios;
their spread across seeds is claim luck and the draw of the book at this size, and it is the yardstick for any
difference a case study finds between segments of one build.

## 3. Tail and joint diagnostics

| figure | mean | range | published | source |
|---|--:|--:|--:|--:|
| total-loss share, paid collision and comprehensive claims (glass apart) | 28.6% | 27.6% to 29.4% | 22.1% (2024), 22.8% (2025) | CCC Crash Course, US: all appraised vehicle claims |
| total-loss share, paid collision claims | 33.1% | 32.2% to 34.0% | - | no US figure for collision alone |
| total losses on cars 7+ model years old | 79.1% | 77.7% to 80.1% | 72% | CCC Crash Course, US, 2025 |
| average value of cars paid as total losses ($) | 11,067 | 10,830 to 11,344 | 13,400 to 13,700 | CCC Crash Course, US, 2024-25 (used in setting values) |
| closed liability and medical payments claims without payment | 42.9% | 42.7% to 43.1% | about 45% | WSJ analysis of NAIC filings, 2025 (tuned) |
| closed collision and comprehensive claims without payment | 15.7% | 15.5% to 16.0% | just under 25% | WSJ analysis of NAIC filings, 2025 (tuned) |
| closed collision claims without payment | 22.9% | 22.7% to 23.2% | - | (collision alone) |
| average age of insured cars in force, last full year (years) | 10.64 | 10.61 to 10.69 | 12.6 (2024), 12.8 (2025) | S&P Global Mobility, US light vehicles in operation |
| share of claim cost in the costliest 1% of risk rows with a claim | 19.7% | 19.0% to 20.4% | - | no US figure on these terms |
| coefficient of variation of claim cost per risk row with a claim | 2.56 | 2.46 to 2.68 | - | no US figure on these terms |
| bodily injury claimants paid the full per-person limit | 22.2% | 21.4% to 23.8% | - | no public US figure |
| bodily injury paid per claimant, median ($) | 17,550 | 16,250 to 18,000 | - | no public US figure |
| bodily injury paid per claimant, 90th percentile ($) | 52,620 | 50,000 to 62,000 | - | no public US figure |
| bodily injury paid per claimant, 99th percentile ($) | 131,225 | 100,000 to 152,250 | - | no public US figure |

What they show:

- **Total losses are too common, and on older, cheaper cars.** About 29% of paid collision and comprehensive
  claims (glass apart) are total losses, against 22.1% to 22.8% of CCC's appraisals; 79% of total losses are
  on cars seven or more model years old (CCC: 72%), and the average car written off is worth about $11,000
  (CCC: $13,400 to $13,700). CCC's count also includes third-party property damage appraisals and claims
  appraised but not paid, which are more often repairable, so part of the gap is definition. The rest is the
  generator's damage model: a repair bill depends mostly on the car's original price, falling only mildly with
  its age (1.2% a year, to no less than 80% of a new car's), while its value falls much faster, so an old car
  totals more easily than real older cars seem to. It was not tuned away here:
  collision severity and frequency are held to the national table, and a new damage model would need its own
  evidence on repair cost by vehicle age.
- **The insured fleet is younger than all registered cars** (10.6 years against 12.6 to 12.8): the fleet is
  tuned to the cars in Chicago crashes, which are younger than the national stock, and insured cars are
  younger than registered ones, which include cars off the road.
- **Physical damage claims close without payment less often than the industry's** (about 16% of collision
  and comprehensive, against just under 25%; about 23% of collision alone). Comprehensive claims here are mostly glass,
  theft and hail, which are rarely denied. Liability and medical claims match (43% against about 45%).
- **The tail is thinner than a real book's.** The costliest 1% of risk rows with a claim carry about 20% of
  claim cost, and the coefficient of variation of cost per row is about 2.6. The Spanish portfolio in
  docs/real_data_comparison.md gives 24% and 4.4, but its limits and products differ, so it is not a target.
  One in five paid injury claimants is paid the full per-person limit, which reflects the many 25/50 policies
  in a Chicago book; there is no published US rate to compare with.

## 4. How the case reserves ran off

At each year-end from December 2021 to December 2025, every loss feature with a case reserve is followed to its
ultimate paid loss in the answer key. "Later paid / reserve" sums over the features (above 1.00, the reserves
were short); the percentiles are of single features; "within 2x" is the share whose later payments fell
between half and double their reserve. Ranges are across the five seeds.

| coverage | age | features | later paid / reserve | 10th pct | median | 90th pct | within 2x |
|---|---|--:|--:|--:|--:|--:|--:|
| BI | 0-3 months | 940 | 1.63 (1.54-1.69) | 0.00 (0.00-0.00) | 0.00 (0.00-0.00) | 2.93 (2.67-3.27) | 15% (14%-16%) |
| BI | 3-12 months | 945 | 1.14 (1.11-1.18) | 0.00 (0.00-0.00) | 0.91 (0.87-0.96) | 1.86 (1.80-1.91) | 51% (49%-53%) |
| BI | 1-2 years | 259 | 1.15 (1.11-1.17) | 0.21 (0.00-0.57) | 1.09 (1.05-1.12) | 1.75 (1.69-1.82) | 82% (79%-84%) |
| BI | over 2 years | 58 | 1.09 (1.06-1.14) | 0.87 (0.83-0.91) | 1.08 (1.08-1.09) | 1.41 (1.30-1.63) | 95% (92%-98%) |
| BI | all ages | 2,203 | 1.23 (1.22-1.27) | 0.00 (0.00-0.00) | 0.60 (0.54-0.74) | 2.06 (2.01-2.10) | 41% (40%-42%) |
| PD | 0-3 months | 429 | 1.16 (1.09-1.28) | 0.00 (0.00-0.00) | 0.88 (0.85-0.90) | 2.44 (2.03-2.83) | 53% (49%-58%) |
| PD | 3-12 months | 10 | 0.99 (0.81-1.18) | 0.58 (0.37-0.81) | 0.97 (0.90-1.02) | 1.15 (1.03-1.39) | 94% (83%-100%) |
| PD | over 2 years | 1 | 0.91 (0.91-0.91) | 0.91 (0.91-0.91) | 0.91 (0.91-0.91) | 0.91 (0.91-0.91) | 100% (100%-100%) |
| PD | all ages | 439 | 1.16 (1.09-1.28) | 0.00 (0.00-0.00) | 0.89 (0.86-0.90) | 2.39 (2.02-2.73) | 54% (50%-59%) |
| UM | 0-3 months | 61 | 1.81 (1.44-2.33) | 0.01 (0.00-0.05) | 0.84 (0.65-1.20) | 5.42 (3.61-7.00) | 34% (28%-38%) |
| UM | 3-12 months | 71 | 1.20 (1.05-1.34) | 0.71 (0.62-0.81) | 1.20 (1.09-1.34) | 2.11 (1.95-2.30) | 80% (71%-87%) |
| UM | 1-2 years | 28 | 1.29 (1.16-1.36) | 0.89 (0.80-1.00) | 1.22 (1.13-1.37) | 1.88 (1.68-2.09) | 89% (85%-92%) |
| UM | over 2 years | 8 | 1.14 (1.03-1.34) | 0.87 (0.79-0.96) | 1.18 (1.03-1.53) | 1.61 (1.46-1.78) | 98% (90%-100%) |
| UM | all ages | 168 | 1.35 (1.26-1.43) | 0.23 (0.11-0.48) | 1.16 (1.02-1.21) | 2.78 (2.36-3.15) | 66% (58%-75%) |
| MED | 0-3 months | 87 | 1.20 (1.12-1.29) | 0.33 (0.23-0.41) | 1.01 (1.00-1.03) | 2.82 (2.31-3.56) | 66% (63%-70%) |
| MED | 3-12 months | 31 | 1.10 (1.02-1.17) | 0.62 (0.27-0.83) | 1.03 (1.00-1.11) | 1.62 (1.31-1.86) | 86% (77%-91%) |
| MED | all ages | 119 | 1.18 (1.09-1.26) | 0.38 (0.29-0.43) | 1.00 (1.00-1.00) | 2.56 (2.13-3.21) | 71% (68%-75%) |
| COLL | 0-3 months | 569 | 1.13 (1.06-1.17) | 0.00 (0.00-0.00) | 1.00 (1.00-1.00) | 2.70 (2.42-2.81) | 54% (51%-58%) |
| COLL | 3-12 months | 16 | 1.09 (1.03-1.16) | 0.74 (0.65-0.84) | 1.04 (1.00-1.08) | 1.50 (1.07-1.92) | 91% (85%-100%) |
| COLL | all ages | 585 | 1.12 (1.06-1.16) | 0.00 (0.00-0.00) | 1.00 (1.00-1.00) | 2.66 (2.37-2.78) | 55% (52%-59%) |
| COMP | 0-3 months | 258 | 1.26 (1.15-1.39) | 0.00 (0.00-0.00) | 0.80 (0.72-0.87) | 2.85 (2.33-3.36) | 47% (41%-51%) |
| COMP | 3-12 months | 6 | 0.74 (0.53-0.90) | 0.41 (0.10-0.61) | 0.57 (0.13-0.74) | 1.01 (0.94-1.07) | 72% (22%-100%) |
| COMP | 1-2 years | 1 | 1.13 (1.13-1.13) | 1.13 (1.13-1.13) | 1.13 (1.13-1.13) | 1.13 (1.13-1.13) | 100% (100%-100%) |
| COMP | all ages | 264 | 1.26 (1.15-1.39) | 0.00 (0.00-0.00) | 0.79 (0.72-0.87) | 2.81 (2.31-3.30) | 47% (42%-50%) |
| RENT | 0-3 months | 329 | 0.93 (0.91-0.96) | 0.39 (0.37-0.44) | 0.95 (0.94-0.96) | 1.64 (1.60-1.68) | 79% (77%-82%) |
| RENT | 3-12 months | 5 | 1.00 (0.95-1.04) | 0.90 (0.72-1.03) | 1.00 (0.96-1.05) | 1.06 (0.99-1.12) | 100% (100%-100%) |
| RENT | all ages | 334 | 0.93 (0.91-0.96) | 0.40 (0.37-0.44) | 0.95 (0.94-0.96) | 1.64 (1.60-1.67) | 79% (78%-82%) |
| TOW | 0-3 months | 168 | 0.92 (0.89-0.94) | 0.76 (0.69-0.80) | 1.00 (1.00-1.00) | 1.00 (1.00-1.00) | 96% (92%-98%) |
| TOW | all ages | 168 | 0.92 (0.89-0.94) | 0.76 (0.69-0.80) | 1.00 (1.00-1.00) | 1.00 (1.00-1.00) | 96% (92%-98%) |
| UMPD | 0-3 months | 3 | 0.85 (0.00-1.58) | 0.53 (0.00-1.23) | 0.91 (0.00-1.72) | 1.20 (0.00-2.20) | 40% (0%-83%) |
| UMPD | all ages | 3 | 0.85 (0.00-1.58) | 0.53 (0.00-1.23) | 0.91 (0.00-1.72) | 1.20 (0.00-2.20) | 40% (0%-83%) |

Reserve reviews raise the reserve about as often as they lower it, at every age. Property claims open at a
year-end later paid within about a quarter of what was reserved for them in aggregate (collision 1.12,
comprehensive 1.26, property damage 1.16); rental reserves are a little redundant. Young injury reserves are short, by design: early injury
estimates average about 86% of ultimate and many injury claimants present or grow later, so bodily injury
incurred develops upward as in industry triangles. Individual features scatter widely (most claims either
close for nothing or settle well away from the reserve), which is what case reserves look like. They are,
though, the generator's draws around the eventual outcome rather than an adjuster's reading of a file, so their
errors are better behaved than real ones: no reserve is ever set far off for a reason a later fact reveals.

Reserve reviews, by age at the review: the share raising and the share lowering the reserve (cells with
fewer than 20 reviews left out).

| coverage | age | reviews | up | down |
|---|---|--:|--:|--:|
| BI | 0-3 months | 1,693 | 54% (53%-56%) | 46% (44%-47%) |
| BI | 3-12 months | 4,238 | 55% (55%-57%) | 45% (43%-45%) |
| BI | 1-2 years | 1,148 | 58% (57%-58%) | 42% (42%-43%) |
| BI | over 2 years | 288 | 57% (54%-60%) | 43% (40%-46%) |
| PD | 0-3 months | 2,659 | 46% (46%-48%) | 54% (52%-54%) |
| PD | 3-12 months | 55 | 51% (43%-57%) | 49% (43%-57%) |
| UM | 0-3 months | 115 | 48% (42%-53%) | 52% (47%-58%) |
| UM | 3-12 months | 353 | 56% (51%-62%) | 44% (38%-49%) |
| UM | 1-2 years | 124 | 59% (55%-64%) | 41% (36%-45%) |
| UM | over 2 years | 35 | 62% (52%-75%) | 38% (25%-48%) |
| MED | 0-3 months | 260 | 41% (39%-45%) | 59% (55%-61%) |
| MED | 3-12 months | 105 | 60% (54%-67%) | 40% (33%-46%) |
| MED | 1-2 years | 1 | 100% (100%-100%) | 0% (0%-0%) |
| COLL | 0-3 months | 3,172 | 55% (54%-56%) | 45% (44%-46%) |
| COLL | 3-12 months | 74 | 61% (55%-67%) | 39% (33%-45%) |
| COMP | 0-3 months | 1,224 | 58% (54%-60%) | 42% (40%-46%) |
| COMP | 3-12 months | 11 | 57% (43%-69%) | 43% (31%-57%) |
| RENT | 0-3 months | 2,353 | 45% (44%-46%) | 55% (54%-56%) |
| RENT | 3-12 months | 48 | 51% (45%-60%) | 49% (40%-55%) |
| UMPD | 0-3 months | 13 | 71% (36%-87%) | 29% (13%-64%) |

## 5. What is not benchmarked

Severity percentiles, limit-hit rates and the concentration of cost in the largest claims have no published US
figure on terms this data can match; section 3 reports them without a target. How variables depend on each other
(tenure and channel, age and mileage, value and total loss, claims and retention) is assumed in the generator and
reported, not validated, apart from the few relationships above. Model performance on held-out policies or later
years is left to the case studies: the data supports both splits (policy and date keys on every row).
