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
| Adjustment expenses | Texas Department of Insurance, Insurance Expense Exhibit compilations, 2022-2024 (about 74% of US premium); NAIC profitability report, 2024 | US and Illinois | Loss adjustment expense over earned premium, private passenger auto: 10.2%, 9.7%, 8.7% (Illinois 7.9% in 2024) | 9% to 16% a calendar year | Tuned (`payments.CASELOAD`, the claims department's size; its pay is anchored to BLS OEWS 2023, Chicago) |
| Net premium written to surplus | NAIC IRIS ratio 2 (unusual at 300% or more); regional groups 0.6x to 1.2x in 2025 | US | Each company's latest twelve months of net premium written over its surplus | at most 3.0 at a quarter end once the contributions it calls for are paid | Anchored rule (`ledger.CAPITAL_THRESHOLD`) |
| New cars among cars bought | Cox Automotive, 2024 retail sales: 13.1 million new, 37.4 million used | US | Cars bought during a policy with delivery miles | 20% to 35% | Tuned (`NEW_PURCHASE`) |
| Latest model years in force | S&P Global Mobility vehicles in operation (each recent model year about 5%) | US | Share of cars in force of each of the two latest full model years | 4% to 7% | Tuned (`FLEET_AGE`) |
| Cars replacing a returned lease | S&P Global Mobility lease loyalty; Experian, State of the Automotive Finance Market | US | Replacements of handed-back leases: bought new, leased | 80% to 100%; 40% to 70% | Assumed (`LEASE_RETURN_REPLACEMENT`) |
| Trip length and miles driven | FHWA National Household Travel Survey 2017 | US | Correlation of log trip length with log annualized miles; 99th percentile of trips a day | 0.40 to 1.00; 2 to 8 | Anchored level, assumed shape (`telematics.TRIP_LENGTH`) |
| Written premium on the effective date | Statutory accounting, SSAP No. 53 | US | A renewal is written, booked and first billed on the day it takes effect | a rule the validator checks | Anchored rule |
| Notice of a transfer between the group's companies | 215 ILCS 5/143.11b; Illinois Department of Insurance review checklist, 2025 | Illinois | At least 60 days before the renewal date | a rule the validator checks | Anchored rule |

## 2. How much the validator's figures move between seeds

| figure | mean | range | band | seeds inside |
|---|--:|--:|--:|--:|
| share of quotes revised before the customer decided | 28.8% | 28.5% to 28.9% | 26.0% to 33.0% | 5 of 5 |
| share of quotes declined by underwriting | 4.4% | 4.3% to 4.4% | 2.5% to 6.0% | 5 of 5 |
| licensed before 17 | 31.5% | 31.3% to 31.8% | 22.0% to 45.0% | 5 of 5 |
| licensed at 21 or later | 19.7% | 19.5% to 19.9% | 8.0% to 30.0% | 5 of 5 |
| mean true annual mileage | 9,685 | 9,593 to 9,741 | 9,000 to 11,500 | 5 of 5 |
| non-payment cancellations of renewals switched from paid in full to a monthly plan, against that plan's rate on terms already on it (those who paid in full are steadier payers, so below 1) | 0.36 | 0.22 to 0.49 | 0.10 to 2.00 | 5 of 5 |
| conversion of quotes offered to prospects with no prior insurance and a low score, against the rest's (underwriting declines do not empty its quotes not taken) | 0.94 | 0.90 to 1.03 | 0.40 to 1.40 | 5 of 5 |
| lae_ratio_2022 | 11.7% | 11.6% to 12.0% | 9.0% to 16.0% | 5 of 5 |
| lae_ratio_2023 | 11.7% | 11.3% to 12.1% | 9.0% to 16.0% | 5 of 5 |
| lae_ratio_2024 | 10.5% | 9.8% to 11.1% | 9.0% to 16.0% | 5 of 5 |
| lae_ratio_2025 | 9.8% | 9.2% to 10.2% | 9.0% to 16.0% | 5 of 5 |
| lae_ratio_2026 | 9.4% | 9.3% to 9.7% | 9.0% to 16.0% | 5 of 5 |
| share of the cars bought while insured here during the extract that were bought new | 27.0% | 26.6% to 27.5% | 20.0% to 35.0% | 5 of 5 |
| lowest share of the two latest full model years | 5.3% | 5.1% to 5.3% | 4.0% to 7.0% | 5 of 5 |
| highest share of car-years in a year of one of its two latest full model years | 5.7% | 5.6% to 5.8% | 4.0% to 7.0% | 5 of 5 |
| lowest mean age of the cars in force | 9.31 | 9.29 to 9.37 | 8.90 to 9.80 | 5 of 5 |
| highest mean age of the cars in force in a year (year less model year) | 9.52 | 9.48 to 9.55 | 8.90 to 9.80 | 5 of 5 |
| lowest share of car-years ten or more model years old in a year | 43.5% | 43.2% to 43.6% | 41.0% to 48.0% | 5 of 5 |
| highest share of car-years ten or more model years old in a year | 44.8% | 44.3% to 45.1% | 41.0% to 48.0% | 5 of 5 |
| change in the share of car-years on a lease | -0.15 | -0.30 to 0.00 | -0.50 to 0.30 | 5 of 5 |
| share of the cars replacing a leased car bought new | 85.1% | 84.5% to 85.6% | 80.0% to 100.0% | 5 of 5 |
| share of the cars replacing a leased car that were leased | 46.5% | 44.5% to 48.1% | 40.0% to 70.0% | 5 of 5 |
| correlation of log trip length with log annual miles | 0.85 | 0.85 to 0.86 | 0.40 to 1.00 | 5 of 5 |
| 99th percentile of trips a day in a scored period | 5.02 | 4.99 to 5.08 | 2.00 to 8.00 | 5 of 5 |
| reinstated share of non-payment cancellations | 21.4% | 20.7% to 22.4% | 12.0% to 35.0% | 5 of 5 |
| coverage changes per 100 policy-years | 4.13 | 4.05 to 4.22 | 3.00 to 6.50 | 5 of 5 |
| median age at retirement | 64.00 | 64.00 to 64.00 | 58.00 to 69.00 | 5 of 5 |
| payment plan changes at renewal | 2.4% | 2.4% to 2.4% | 1.0% to 4.5% | 5 of 5 |
| company changes at renewal | 3.0% | 3.0% to 3.1% | 1.0% to 5.0% | 5 of 5 |
| score reordered at renewal | 28.2% | 28.0% to 28.3% | 15.0% to 45.0% | 5 of 5 |
| roadside assistance claims a year per 100 cars with towing and labor cover (assumed: about 8) | 7.84 | 7.77 to 7.90 | 6.50 to 9.50 | 5 of 5 |
| share of car-years without collision that carry uninsured motorist property damage (assumed: 35%) | 34.3% | 33.6% to 34.7% | 25.0% to 45.0% | 5 of 5 |
| share of policies that list an excluded driver (assumed: 2%) | 2.0% | 2.0% to 2.1% | 1.2% to 3.0% | 5 of 5 |
| share of policies mailed to another ZIP code than the garaging one | 2.9% | 2.8% to 3.0% | 1.5% to 4.5% | 5 of 5 |
| odometer miles per year of age | 8,104 | 8,089 to 8,131 | 6,000 to 11,000 | 5 of 5 |
| BI frequency per 100 car-years (tuning band) | 0.81 | 0.77 to 0.88 | 0.70 to 1.15 | 5 of 5 |
| BI average paid loss (tuning band) | 25,756 | 24,688 to 26,220 | 20,000 to 30,000 | 5 of 5 |
| PD frequency per 100 car-years (tuning band) | 2.76 | 2.69 to 2.88 | 2.40 to 3.40 | 5 of 5 |
| PD average paid loss (tuning band) | 6,753 | 6,689 to 6,880 | 5,800 to 7,400 | 5 of 5 |
| COLL frequency per 100 car-years (tuning band) | 5.39 | 5.29 to 5.55 | 4.00 to 6.20 | 5 of 5 |
| COLL average paid loss (tuning band) | 6,960 | 6,898 to 7,042 | 5,400 to 7,400 | 5 of 5 |
| COMP frequency per 100 car-years (tuning band) | 6.12 | 6.05 to 6.20 | 4.60 to 6.80 | 5 of 5 |
| COMP average paid loss (tuning band) | 3,010 | 2,942 to 3,065 | 2,200 to 3,400 | 5 of 5 |
| non-catastrophe incurred vs answer-key expected (all coverages) | 1.01 | 0.99 to 1.02 | 0.93 to 1.07 | 5 of 5 |
| BI frequency relative to national, like for like | 1.16 | 1.08 to 1.22 | 0.85 to 1.45 | 5 of 5 |
| BI severity relative to national, like for like | 0.98 | 0.94 to 1.04 | 0.85 to 1.15 | 5 of 5 |
| PD frequency relative to national, like for like | 1.12 | 1.09 to 1.17 | 0.85 to 1.45 | 5 of 5 |
| PD severity relative to national, like for like | 1.02 | 1.01 to 1.04 | 0.85 to 1.15 | 5 of 5 |
| COLL frequency relative to national, like for like | 1.32 | 1.26 to 1.37 | 0.85 to 1.45 | 5 of 5 |
| COLL severity relative to national, like for like | 0.96 | 0.94 to 0.98 | 0.85 to 1.15 | 5 of 5 |
| COMP frequency relative to national, like for like | 1.22 | 1.16 to 1.28 | 0.85 to 1.45 | 5 of 5 |
| COMP severity relative to national, like for like | 1.04 | 1.01 to 1.09 | 0.85 to 1.15 | 5 of 5 |
| liability premium per insured car-year relative to Illinois, 2022-2024 | 1.09 | 1.05 to 1.12 | 0.90 to 1.30 | 5 of 5 |
| collision premium per insured car-year relative to Illinois, 2022-2024 | 0.93 | 0.89 to 0.94 | 0.80 to 1.20 | 5 of 5 |
| comprehensive premium per insured car-year relative to Illinois, 2022-2024 | 0.94 | 0.91 to 0.95 | 0.75 to 1.20 | 5 of 5 |
| 2022 loss ratio excluding catastrophes relative to its expected | 1.04 | 0.94 to 1.09 | 0.85 to 1.15 | 5 of 5 |
| 2023 loss ratio excluding catastrophes relative to its expected | 1.02 | 0.98 to 1.05 | 0.85 to 1.15 | 5 of 5 |
| 2024 loss ratio excluding catastrophes relative to its expected | 1.01 | 0.95 to 1.08 | 0.85 to 1.15 | 5 of 5 |
| 2025 loss ratio excluding catastrophes relative to its expected | 1.02 | 0.97 to 1.12 | 0.85 to 1.15 | 5 of 5 |
| 2022 expected loss ratio (answer key) plus catastrophes vs industry | 78.8% | 77.9% to 80.7% | 74.0% to 85.0% | 5 of 5 |
| 2023 expected loss ratio (answer key) plus catastrophes vs industry | 76.3% | 75.4% to 78.1% | 68.0% to 80.0% | 5 of 5 |
| 2024 expected loss ratio (answer key) plus catastrophes vs industry | 66.2% | 64.9% to 67.7% | 59.0% to 70.0% | 5 of 5 |
| 2025 expected loss ratio (answer key) plus catastrophes vs industry | 63.1% | 62.3% to 64.2% | 55.0% to 67.0% | 5 of 5 |
| overall loss ratio | 70.4% | 68.7% to 71.9% | 62.0% to 76.0% | 5 of 5 |
| first month's exposure relative to the first year's average | 0.97 | 0.97 to 0.97 | 0.85 to 1.15 | 5 of 5 |
| share of drivers with no violation in 3 years | 87.7% | 87.6% to 87.9% | 78.0% to 90.0% | 5 of 5 |
| share of drivers with no at-fault accident in 3 years | 93.1% | 92.8% to 93.3% | 86.0% to 95.0% | 5 of 5 |
| annualized policy retention | 81.6% | 81.4% to 81.7% | 78.0% to 90.0% | 5 of 5 |
| new business expected loss ratio above renewals (points) | 8.35 | 8.00 to 8.96 | 5.00 to 16.00 | 5 of 5 |
| spread of expected loss ratio across agencies with 500+ car-years (90th less 10th percentile, points) | 14.14 | 13.32 to 15.67 | 6.00 to 25.00 | 5 of 5 |
| quotes in February to April relative to October to December | 1.20 | 1.19 to 1.21 | 1.08 to 1.40 | 5 of 5 |
| conversion after a rate increase relative to before it | 0.81 | 0.78 to 0.84 | 0.60 to 0.92 | 5 of 5 |
| terms with a claim end the policy more often than terms without (ratio) | 1.63 | 1.60 to 1.65 | 1.20 to 1.70 | 5 of 5 |
| share of non-renewals that are the company's decision | 4.3% | 4.0% to 4.4% | 3.0% to 15.0% | 5 of 5 |
| renewal rate of exclusive-agent customers above direct customers (points) | 4.23 | 3.89 to 4.75 | 1.00 to 8.00 | 5 of 5 |
| share of paid bodily injury settlements that are whole-dollar amounts | 87.4% | 86.6% to 88.4% | 75.0% to 95.0% | 5 of 5 |
| crashes on Thursdays and Fridays relative to Sundays and Mondays | 1.17 | 1.13 to 1.22 | 1.05 to 1.28 | 5 of 5 |

Every integrity check passes on every seed, and every calibration band holds on all five. The overall loss ratio
runs from 68.7% to 71.9% (mean 70.4%), and each full accident year lands between 0.94 and 1.12 times its expected
loss ratio, which is claim luck of the size the bands allow for. The calibration figures that matter most for analysis are the
frequencies, severities and loss ratios;
their spread across seeds is claim luck and the draw of the book at this size, and it is the yardstick for any
difference a case study finds between segments of one build.

## 3. Tail and joint diagnostics

| figure | mean | range | published | source |
|---|--:|--:|--:|--:|
| total-loss share, paid collision and comprehensive claims (glass apart) | 27.5% | 27.3% to 27.8% | 22.1% (2024), 22.8% (2025) | CCC Crash Course, US: all appraised vehicle claims |
| total-loss share, paid collision claims | 31.6% | 31.1% to 32.4% | - | no US figure for collision alone |
| total losses on cars 7+ model years old | 78.7% | 77.8% to 79.4% | 72% | CCC Crash Course, US, 2025 |
| average value of cars paid as total losses ($) | 11,147 | 10,970 to 11,360 | 13,400 to 13,700 | CCC Crash Course, US, 2024-25 (used in setting values) |
| closed liability and medical payments claims without payment | 42.8% | 42.4% to 43.3% | about 45% | WSJ analysis of NAIC filings, 2025 (tuned) |
| closed collision and comprehensive claims without payment | 15.5% | 15.2% to 15.9% | just under 25% | WSJ analysis of NAIC filings, 2025 (tuned) |
| closed collision claims without payment | 22.8% | 22.1% to 23.3% | - | (collision alone) |
| average age of insured cars in force, last full year (years) | 10.31 | 10.29 to 10.37 | 12.6 (2024), 12.8 (2025) | S&P Global Mobility, US light vehicles in operation |
| share of claim cost in the costliest 1% of risk rows with a claim | 19.2% | 18.5% to 19.7% | - | no US figure on these terms |
| coefficient of variation of claim cost per risk row with a claim | 2.52 | 2.43 to 2.59 | - | no US figure on these terms |
| bodily injury claimants paid the full per-person limit | 21.5% | 20.5% to 22.5% | - | no public US figure |
| bodily injury paid per claimant, median ($) | 17,342 | 16,750 to 18,000 | - | no public US figure |
| bodily injury paid per claimant, 90th percentile ($) | 51,800 | 50,000 to 57,000 | - | no public US figure |
| bodily injury paid per claimant, 99th percentile ($) | 126,547 | 100,000 to 158,200 | - | no public US figure |

What they show:

- **Total losses are too common, and on older, cheaper cars.** About 27.5% of paid collision and comprehensive
  claims (glass apart) are total losses, against 22.1% to 22.8% of CCC's appraisals (about 29% before new cars
  entered the book at a quarter of purchases, in the audit of v1.1.18); 79% of total losses are on cars seven or
  more model years old (CCC: 72%), and the average car written off is worth about $11,100 (CCC: $13,400 to
  $13,700). CCC's count also includes third-party property damage appraisals and claims
  appraised but not paid, which are more often repairable, so part of the gap is definition. The rest is the
  generator's damage model: a repair bill depends mostly on the car's original price, falling only mildly with
  its age (1.2% a year, to no less than 80% of a new car's), while its value falls much faster, so an old car
  totals more easily than real older cars seem to. It was not tuned away here:
  collision severity and frequency are held to the national table, and a new damage model would need its own
  evidence on repair cost by vehicle age.
- **The insured fleet is younger than all registered cars** (10.3 years against 12.6 to 12.8): the fleet is
  tuned to the cars in Chicago crashes, which are younger than the national stock, and insured cars are
  younger than registered ones, which include cars off the road.
- **Physical damage claims close without payment less often than the industry's** (about 15.5% of collision
  and comprehensive, against just under 25%; about 23% of collision alone). Comprehensive claims here are mostly glass,
  theft and hail, which are rarely denied. Liability and medical claims match (43% against about 45%).
- **The tail is thinner than a real book's.** The costliest 1% of risk rows with a claim carry about 19% of
  claim cost, and the coefficient of variation of cost per row is about 2.5. The Spanish portfolio in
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
| BI | 0-3 months | 926 | 1.47 (1.33-1.67) | 0.00 (0.00-0.00) | 0.00 (0.00-0.00) | 5.93 (5.23-7.94) | 12% (10%-14%) |
| BI | 3-12 months | 974 | 1.19 (1.16-1.22) | 0.00 (0.00-0.00) | 0.94 (0.89-0.98) | 1.95 (1.90-2.00) | 49% (48%-51%) |
| BI | 1-2 years | 252 | 1.16 (1.14-1.17) | 0.15 (0.00-0.66) | 1.11 (1.09-1.12) | 1.80 (1.72-1.93) | 82% (80%-84%) |
| BI | over 2 years | 65 | 1.17 (1.13-1.23) | 0.86 (0.79-0.93) | 1.12 (1.09-1.13) | 1.66 (1.44-1.86) | 90% (85%-97%) |
| BI | all ages | 2,218 | 1.24 (1.21-1.27) | 0.00 (0.00-0.00) | 0.75 (0.62-0.84) | 2.57 (2.46-2.73) | 39% (37%-40%) |
| PD | 0-3 months | 423 | 1.16 (1.09-1.18) | 0.00 (0.00-0.00) | 0.87 (0.84-0.89) | 2.28 (2.10-2.43) | 53% (50%-55%) |
| PD | 3-12 months | 10 | 0.95 (0.80-1.04) | 0.65 (0.56-0.80) | 0.92 (0.84-0.98) | 1.09 (0.91-1.22) | 96% (90%-100%) |
| PD | all ages | 433 | 1.15 (1.09-1.18) | 0.00 (0.00-0.00) | 0.88 (0.84-0.90) | 2.24 (2.09-2.39) | 54% (52%-56%) |
| UM | 0-3 months | 48 | 1.67 (1.30-1.96) | 0.03 (0.00-0.15) | 0.87 (0.64-1.21) | 4.35 (3.12-5.59) | 33% (30%-37%) |
| UM | 3-12 months | 76 | 1.26 (1.14-1.43) | 0.66 (0.39-0.84) | 1.20 (1.13-1.33) | 2.11 (1.87-2.40) | 81% (76%-85%) |
| UM | 1-2 years | 28 | 1.19 (1.12-1.28) | 0.92 (0.83-0.99) | 1.14 (1.06-1.21) | 1.58 (1.51-1.69) | 95% (93%-100%) |
| UM | over 2 years | 6 | 1.13 (0.97-1.35) | 1.02 (0.88-1.27) | 1.15 (0.97-1.33) | 1.49 (1.30-1.78) | 100% (100%-100%) |
| UM | all ages | 159 | 1.30 (1.17-1.48) | 0.21 (0.02-0.36) | 1.15 (1.07-1.24) | 2.54 (2.05-3.15) | 70% (66%-72%) |
| MED | 0-3 months | 88 | 1.15 (1.03-1.33) | 0.32 (0.23-0.50) | 1.01 (1.00-1.03) | 2.86 (2.10-4.58) | 67% (62%-73%) |
| MED | 3-12 months | 27 | 1.07 (0.98-1.14) | 0.63 (0.33-0.95) | 1.08 (1.00-1.26) | 1.50 (1.22-1.94) | 88% (79%-93%) |
| MED | all ages | 115 | 1.14 (1.03-1.27) | 0.38 (0.29-0.60) | 1.00 (1.00-1.01) | 2.20 (1.79-2.53) | 72% (66%-78%) |
| COLL | 0-3 months | 594 | 0.99 (0.96-1.00) | 0.00 (0.00-0.00) | 1.00 (1.00-1.00) | 2.09 (2.01-2.33) | 59% (56%-61%) |
| COLL | 3-12 months | 18 | 1.07 (1.01-1.10) | 0.65 (0.39-0.97) | 1.02 (0.94-1.10) | 1.22 (1.11-1.46) | 89% (80%-100%) |
| COLL | all ages | 612 | 0.99 (0.96-1.01) | 0.00 (0.00-0.00) | 1.00 (0.99-1.00) | 2.06 (1.96-2.31) | 60% (57%-62%) |
| COMP | 0-3 months | 274 | 1.09 (1.02-1.13) | 0.00 (0.00-0.00) | 0.90 (0.76-0.97) | 2.33 (2.10-2.74) | 52% (51%-52%) |
| COMP | 3-12 months | 6 | 0.75 (0.58-1.02) | 0.30 (0.10-0.72) | 0.65 (0.20-1.01) | 1.08 (0.90-1.23) | 66% (33%-100%) |
| COMP | all ages | 280 | 1.09 (1.02-1.13) | 0.00 (0.00-0.00) | 0.89 (0.76-0.96) | 2.29 (2.03-2.67) | 52% (51%-53%) |
| RENT | 0-3 months | 344 | 0.89 (0.86-0.93) | 0.39 (0.36-0.43) | 0.92 (0.90-0.95) | 1.54 (1.47-1.60) | 79% (76%-82%) |
| RENT | 3-12 months | 5 | 0.99 (0.97-1.02) | 0.89 (0.79-0.98) | 0.99 (0.96-1.05) | 1.08 (1.03-1.12) | 100% (100%-100%) |
| RENT | all ages | 349 | 0.90 (0.87-0.93) | 0.39 (0.36-0.43) | 0.92 (0.90-0.95) | 1.53 (1.46-1.60) | 79% (76%-83%) |
| TOW | 0-3 months | 168 | 0.92 (0.90-0.93) | 0.74 (0.67-0.79) | 1.00 (1.00-1.00) | 1.00 (1.00-1.00) | 96% (95%-97%) |
| TOW | all ages | 168 | 0.92 (0.90-0.93) | 0.74 (0.67-0.79) | 1.00 (1.00-1.00) | 1.00 (1.00-1.00) | 96% (95%-97%) |
| UMPD | 0-3 months | 3 | 1.00 (0.70-1.36) | 0.79 (0.20-1.14) | 1.07 (1.00-1.19) | 1.26 (1.00-1.97) | 83% (67%-100%) |
| UMPD | all ages | 3 | 1.00 (0.70-1.36) | 0.79 (0.20-1.14) | 1.07 (1.00-1.19) | 1.26 (1.00-1.97) | 83% (67%-100%) |

Reserve reviews raise the reserve about as often as they lower it, at every age. Property claims open at a
year-end later paid about what was reserved for them in aggregate (collision 0.99, comprehensive 1.09, property
damage 1.15): a total loss is reserved at its rated value until it is valued; rental reserves are a little
redundant. Young injury reserves are short, by design: early injury
estimates average about 86% of ultimate and many injury claimants present or grow later, so bodily injury
incurred develops upward as in industry triangles. Individual features scatter widely (most claims either
close for nothing or settle well away from the reserve), which is what case reserves look like. They are,
though, the generator's draws around the eventual outcome rather than an adjuster's reading of a file, so their
errors are better behaved than real ones: no reserve is ever set far off for a reason a later fact reveals.

Reserve reviews, by age at the review: the share raising and the share lowering the reserve (cells with
fewer than 20 reviews left out).

| coverage | age | reviews | up | down |
|---|---|--:|--:|--:|
| BI | 0-3 months | 3,241 | 41% (40%-43%) | 59% (57%-60%) |
| BI | 3-12 months | 4,611 | 58% (56%-59%) | 42% (41%-44%) |
| BI | 1-2 years | 1,127 | 57% (56%-59%) | 43% (41%-44%) |
| BI | over 2 years | 312 | 59% (57%-61%) | 41% (39%-43%) |
| PD | 0-3 months | 2,644 | 47% (45%-49%) | 53% (51%-55%) |
| PD | 3-12 months | 62 | 45% (42%-51%) | 55% (49%-58%) |
| UM | 0-3 months | 109 | 47% (45%-53%) | 53% (47%-55%) |
| UM | 3-12 months | 326 | 56% (53%-57%) | 44% (43%-47%) |
| UM | 1-2 years | 122 | 58% (54%-64%) | 42% (36%-46%) |
| UM | over 2 years | 32 | 65% (60%-74%) | 35% (26%-40%) |
| MED | 0-3 months | 258 | 40% (36%-45%) | 60% (55%-64%) |
| MED | 3-12 months | 102 | 61% (56%-67%) | 39% (33%-44%) |
| COLL | 0-3 months | 4,080 | 70% (69%-71%) | 30% (29%-31%) |
| COLL | 3-12 months | 23 | 83% (70%-96%) | 17% (4%-30%) |
| COMP | 0-3 months | 1,960 | 73% (71%-74%) | 27% (26%-29%) |
| COMP | 3-12 months | 5 | 80% (60%-100%) | 20% (0%-40%) |
| RENT | 0-3 months | 2,286 | 41% (39%-44%) | 59% (56%-61%) |
| RENT | 3-12 months | 50 | 48% (31%-58%) | 52% (42%-69%) |
| UMPD | 0-3 months | 22 | 82% (78%-87%) | 18% (13%-22%) |
| UMPD | 3-12 months | 1 | 100% (100%-100%) | 0% (0%-0%) |

## 5. What is not benchmarked

Severity percentiles, limit-hit rates and the concentration of cost in the largest claims have no published US
figure on terms this data can match; section 3 reports them without a target. How variables depend on each other
(tenure and channel, age and mileage, value and total loss, claims and retention) is assumed in the generator and
reported, not validated, apart from the few relationships above. Model performance on held-out policies or later
years is left to the case studies: the data supports both splits (policy and date keys on every row).
