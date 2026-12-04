# Chicago auto insurance dataset realism audit

**Coding-agent handoff · December 4, 2026 · `main` at `30514bc0f7e79f3c424ee76e8de0245b27f9fbb2` · post-v1.1.17 / PR #26**

The dataset remains strong for teaching personal-auto operations, ratemaking, claims development and insurance
accounting. Every v1.1.17 fix replays cleanly on both seeds. Each figure the audit rebuilt independently from the
operational tables matched the published one to the cent: the ledger, the IBNR estimate, the reinsurance accounts,
commission statements and the point-in-time cuts. And all 343 validator checks pass.

This audit was wider than the last ones. Four parallel reviews covered claims operations, finance and capital,
underwriting and billing, and vehicles, drivers and telematics. A research pass collected real benchmarks from Erie
Insurance, Illinois and Midwest regional carriers (COUNTRY, Pekin, Auto-Owners, Grange, Westfield, Hastings, SECURA
and the Chicago non-standard writers), NAIC and Texas Department of Insurance expense data, and Illinois law.

It found 21 defects:

- **Three high, all hindsight leaks or a missing segment.**
  - A renewal is booked and billed on its offer date only when the customer will later accept it.
  - An injury claim's nominal first reserve shows that the claim will never pay.
  - New cars almost never enter the book.
- **Eight medium.**
  - Leaks: the customer's renewal changes, a stale surcharge on renewal offers, and claim office routing.
  - Claims handling: total losses valued on first notice, and settlements split around an adjuster's authority.
  - Realism gaps the benchmarks expose: a preferred company with up to 19× net premium to surplus and no capital support, loss adjustment expense at a third of the industry's, and leases replaced by old cars.
- **Ten lower:** rentals, roadside, IBNR, billing, lease-buyout, loan, telematics and driving-record details, stale published figures, and an Illinois notice period for moves between the group's companies that the benchmark research turned up.

| Priority | Finding | What it changes | Where it matters |
| --- | --- | --- | --- |
| 1 · High | Renewals are booked and billed on the offer date only when the customer will accept; the other outcomes get nothing until the renewal date | `premium_transaction`, `billing_invoice`, `billing_receipt`, GL written premium | Retention modeling (perfect leak), point-in-time written premium, year-end cutoffs |
| 2 · High | A nominal $1,000–$3,500 first reserve on an at-fault injury feature marks the claims that will never pay (0 of 1,997 paid) | `claim_reserve_transaction`, case reserves | Claim severity and closure models, reserving |
| 3 · High | New cars almost never enter the book (1.7% of in-extract purchases; MY2024 0.4% of in-force cars in mid-2024) | `insured_vehicle`, `vehicle_model_year` links, exposures, physical damage premium and losses | Vehicle age/symbol rating, total-loss and gap analysis, fleet mix |
| 4 · Medium | Changes the customer makes at renewal are rated, booked and billed on the offer date | `policy_term.rating_date`, exposures, renewal transactions and first bills | Offer-to-written reconciliation, point-in-time rating |
| 5 · Medium | Renewal offers keep an occasional-youthful surcharge after the young driver turns 25 | `renewal_offer.renewal_premium` | Renewal pricing, offer-versus-written analysis |
| 6 · Medium | Claim office chosen from injury features opened months later | `claim.claim_office_id`, `claim_assignment`, payment approvers | Claims operations, point-in-time triage |
| 7 · Medium | Total losses valued, reserved and often paid on the day of first notice | Total-loss reserves and settlement dates | Cycle times, reserve development |
| 8 · Medium | A same-day settlement split across payees exceeds the approver's authority | `claim_payment.approved_by_employee_id` | Authority controls |
| 9 · Medium | The preferred company runs at 8–19× net premium to surplus all five years, with no capital support | `gl_journal` capital and surplus | Solvency analysis, IRIS ratios, combined ratio by company |
| 10 · Medium | Loss adjustment expense is 3.6–5.0% of earned premium because claims staff cost nothing | `gl_journal` LAE accounts | Combined ratio, expense analysis |
| 11 · Medium | A handed-back lease is replaced like any trade-in, so leasing withers (1.9% → 0.8% of cars) | `insured_vehicle` ownership, lienholders, gap cover | Loss payee, gap and ownership analysis |
| 12 · Lower | Total-loss rental paid more than 10 days past the settlement | Rental payments | Loss adjustment and rental cost studies |
| 13 · Lower | Roadside calls reported months later are still paid to the dispatched tow vendor | Roadside payments | Claims operations |
| 14 · Lower | The Cape Cod a priori steps down every January (calendar-year window) | `ibnr_estimate`, GL bulk reserve | Reserve movements by month |
| 15 · Lower | Late paid-in-full payments pile up on day 6 | `billing_invoice` paid dates | Payment behavior, late fees |
| 16 · Lower | Lease buyouts recorded too early on renewals and never when the policy ends | `insured_vehicle` ownership, gap cover | Lease lifecycle (follow-up to PR #26) |
| 17 · Lower | Loan terms ignore the car's age (84-month loans on 30-year-old cars) | Vehicle truth loan fields, gap exposure | Gap and lienholder analysis |
| 18 · Lower | Telematics trips are proportional to miles (up to 26 trips a day) | `telematics_score.trips` | Telematics feature engineering |
| 19 · Lower | Excluded drivers' accidents while on the policy labelled `Prior Carrier Report` | `driver_incident.source` | Driving record analysis |
| 20 · Lower | Published figures out of date (README, company page, two docstrings) | Documentation only | Users' expectations |
| 21 · Lower | A move between the group's companies at renewal gets only the 30–45-day renewal offer as notice; Illinois asks 60 days | `customer_contact`, `policy_term.company_id` timing | Regulatory realism (215 ILCS 5/143.11b) |

## Verified build and realism evidence

I pulled remote `main` at `30514bc0f7e79f3c424ee76e8de0245b27f9fbb2` and audited two full 43,368-policy builds
covering January 1, 2022 through December 31, 2026, under Python 3.13.18, NumPy 2.5.3 and pandas 3.0.5.

- **Hashes:** both builds reproduced their documented content hashes bit for bit (`f102a20055cd4a02` and
  `9f68417ace3e05f5`, as recorded in the changelog and the v1.1.17 response).
- **Samples:** all 52 operational, answer-key and real-data sample CSVs in `samples/data/` match the byte prefixes of
  the default build (`0` mismatches).
- **Validator:** both builds passed all 343 checks in `validate.py` with no warnings.
- **Unit tests:** the suite ran 270 tests. 268 passed and two were skipped:
  - `test_parquet_release_keeps_every_row_and_types_the_columns`, because `pyarrow` is not installed;
  - `test_one_person_has_one_injury`, because its 2,500-policy fixture book has no qualifying claimant.

| Measure | Default seed 20250101 | Seed 101 |
| --- | ---: | ---: |
| Content hash | `f102a20055cd4a02` | `9f68417ace3e05f5` |
| Policy terms | 196,956 | 196,684 |
| Earned car-years | 175,993 | 175,547 |
| Earned premium | \$218.99m | \$216.50m |
| Claims, including roadside calls | 30,089 | 30,239 |
| Roadside calls | 6,854 | 6,941 |
| Claim features | 47,980 | 47,426 |
| Claim payments / reserve transactions | 71,427 / 124,182 | 70,223 / 121,901 |
| Accident-year loss ratio, overall (2022 / 2025 / immature 2026) | 72.0% (89.4% / 60.4% / 67.9%) | 70.2% (81.3% / 62.6% / 64.6%) |
| Special investigation files (closed / open; longest) | 245 (240 / 5; 189 days) | 271 (265 / 6; 180 days) |
| Ending surplus (LFP / LFM / PPC) | \$5.31m / \$19.15m / \$2.24m | \$4.68m / \$23.93m / \$2.84m |
| Lowest month-end surplus (LFP / LFM / PPC) | \$1.09m / \$7.40m / \$1.01m | \$0.71m / \$9.86m / \$0.76m |

**The v1.1.17 fixes replay cleanly.** The v1.1.17 audit's replay script gives these results on both books:

| Check | Default | Seed 101 |
| --- | ---: | ---: |
| Total-loss pre-settlement reserves above the cap | 0 | 0 |
| Downstream unrevised offers differing from the premium written | 0 of 54 | 0 of 50 |
| SIU files closed retroactively at a month end | 0 | 0 |
| Bought-out leases removed but still `Leased` | 0 | 0 |
| IBNR earned-premium differences under truncation | \$0.00 | \$0.00 |

Post-expiration contacts are down to the documented 14 Past Due Notices per book, and Controlled Fixtures A–D behave
as the v1.1.17 response describes.

**What the independent rebuilds found clean.**
- **Finance:**
  - The general ledger rebuilt from the operational tables matches to the cent by company, account and month.
  - The IBNR estimate rebuilt at every month end matches, and does not change when the extract is truncated at any year end.
  - Quota-share and catastrophe recoveries match the treaties.
  - Commission statements tie to transactions.
- **Underwriting:**
  - Every non-payment cancellation from February 2022 on has a mailed notice 10–40 days before it (3,876 of 3,876; 3,888 of 3,888), as do reinstated lapses (1,071 / 1,069).
  - Every company non-renewal has notice at least 30 days ahead (549 / 477), as 215 ILCS 5/143.17 requires.
  - Producer and agency chronology is clean.
- **Vehicles, drivers and telematics:**
  - Inexperienced-operator flags match licence dates (0 of 456,878 rows wrong), and the multi-car discount is right in both directions.
  - Good-student, married and young-driver class flags are consistent.
  - Every SR-22 filing has a qualifying conviction.
  - Chargeable at-fault claims reach the driving record (6,242 of 6,245).
  - Financed and leased cars always carry collision.
  - Telematics periods do not overlap and match their mileage.
- **Claims:**
  - **Investigations:** no SIU file runs past 189 days, denied files carry no later loss payments, and the claims held while a file was open are paid when it clears.
  - **Collision total losses:** 25.7% of collision claims (23.2% in 2022 rising to 28.1% in 2026), against CCC's 23.1% for 2025 and J.D. Power's 26%.
  - **Recoveries:** salvage plus subrogation is about 24% of paid physical damage, inside published ranges.

**Calibration and external shapes remain credible.**

Frequency and severity against the national figures, like for like:

| Coverage | Frequency, default | Severity, default | Frequency, seed 101 | Severity, seed 101 |
| --- | ---: | ---: | ---: | ---: |
| Bodily injury | 1.15× | 0.96× | 1.12× | 0.96× |
| Property damage | 1.16× | 1.04× | 1.12× | 1.03× |
| Collision | 1.35× | 0.91× | 1.28× | 0.93× |
| Comprehensive | 1.16× | 1.08× | 1.24× | 0.99× |

On `scripts/compare_real_data.py`:

| Measure | Default | Seed 101 | Real data |
| --- | ---: | ---: | ---: |
| GLM Gini | 0.080 | 0.078 | 0.222 |
| Installment relativity | 1.09 | 1.07 | 1.61 |
| Urban relativity | 1.10 | 1.10 | 1.14 |
| Top-1% share of cost | 18.2% | 19.4% | 23.8% |

All four comparisons are unchanged in kind from the last audit and documented in
[real_data_comparison.md](real_data_comparison.md).

## Benchmarks against regional insurers

The research pass compared the audited book with Erie Insurance, the Illinois and Midwest regionals that write
Chicago-area auto (COUNTRY, Pekin, Auto-Owners, Grange, Westfield, Hastings, SECURA, the Chicago non-standard
writers), the NAIC's IRIS ratios and profitability report, the Texas Department of Insurance's Insurance Expense
Exhibit compilations, and Illinois statute and regulation. Most of Lakefront's operating figures sit inside the real
ranges. Two fall far outside them, and both are findings here: the preferred company's leverage (finding 9) and loss
adjustment expense (finding 10).

| Benchmark | Real-world range | Lakefront (default, `30514bc`) | Verdict |
| --- | --- | --- | --- |
| Preferred company net premium ÷ surplus | NAIC IRIS flag at 3×; regional groups 0.6–1.2× (2025); every peer pools small companies or puts capital in (Pekin Select +\$2.0m, Grange +\$150m in 2023) | Peak 12.6×; above 3× all 49 months | **Outside** (finding 9) |
| Loss adjustment expense ÷ earned premium | 10.2% (2022), 9.7% (2023), 8.7% (2024); Illinois 7.9% (2024) | 3.6–5.0% | **Outside** (finding 10) |
| Accident-year loss ratio 2022–2025 | US 79.8 / 75.2 / 66.0%; Illinois writers about 51–106% | 89.4 / 79.6 / 70.4 / 60.4% | Inside (high in 2022) |
| Cumulative rate change | Erie personal lines about +45% (2022–2025); US auto costs +46% (2022–2024) | +45% to +48% | Inside |
| Underwriting expense (commission, general, premium tax) | 19.8–21.5% of premium | About 7.3% + 13% + 0.5% | Inside |
| Independent-agent commission | 10–16%; Erie 13.4–13.7% with incentives | 10–15% new, 2–3 points less on renewal | Inside (no profit-sharing) |
| Retention | Industry 78–83%; Erie 87–91% | Renewal offers renewed 92.4 / 88.3 / 91.9 / 93.5 / 93.4% (2022–2026): about 87–89% a year, 81% in 2023 | Inside, with the dip on the 2023 increases |
| Billing fees and notices | \$1–8 instalment, \$10–25 late, \$25 returned; 10 days' notice for non-payment, 30 for non-renewal (215 ILCS 5/143.15, 143.17) | \$2 / \$5, \$10, \$25; 10 and 30 days | Inside |
| Moves between a group's companies | 60 days' notice (215 ILCS 5/143.11b) | 30–45 days (the offer) | **Outside** (finding 21) |
| Telematics take-up and discounts | 12.4–13.2% of policies (Maryland 2022–2023), 17–26% (2025–2026 surveys); up to 30–40% off | 14% of car-years in 2022 to 26% in 2026; up to 30% | Inside (but never a surcharge) |
| Special investigation referrals | 47% of insurers refer 3% of claims or fewer; files mostly 21–60 days | About 1%; longest 189 days | Inside (lean) |
| Collision total-loss share | CCC 23.1% (2025); J.D. Power 26% | 25.7% (23.2% in 2022 to 28.1% in 2026) | Inside |
| Total-loss tax and title | Reimbursed on a purchase or lease within 30 days, capped (50 Ill. Adm. Code 919.80(c)(3)) | The same | Inside |
| Non-standard quota share | Chicago non-standard writers retain 58–100% net | 75% retained | Inside |

The full comparison, with sources, is in the research report delivered with this audit.

## 1. Renewals are booked and billed on the offer date only when the customer will accept

**Where it comes from.** The renewal term's `Renewal` row in `premium_transaction` is processed on the term's
rating day, which for an unrevised renewal is the offer date ([`tables.py:793`][tx_processed]). Its first bill is
issued on the later of the offer and rating days ([`billing.py:92`][bill_issue]). Both come from the renewal term.
But a term exists only for a renewal the customer takes up: a policy whose offer ends any other way is dropped before
terms are built ([`simulate.py:405`][renew_active]), and the outcome is decided only at the renewal date.

**What it does to the data.** The existence of an offer-day booking or bill reveals the customer's decision weeks
before it is made, with 100% precision and recall. That contradicts `renewal_offer.outcome = Pending` ("the
customer's decision is not yet known").

| Offers since 2022, renewal booked or billed before the renewal date | Default | Seed 101 |
| --- | ---: | ---: |
| Renewed | 150,603 of 150,639 | 150,228 of 150,260 |
| Insured Did Not Renew | 0 of 11,249 | 0 of 11,181 |
| Pending at the valuation date | 0 of 3,902 | 0 of 3,983 |
| Canceled Before Renewal / Company Non-Renewal | 0 of 1,500 / 0 of 535 | 0 of 1,547 / 0 of 472 |
| Renewal rows booked by a year end for terms starting after it (2022–2025) | 3,001 / 2,858 / 3,098 / 3,276 | 3,127 / 3,033 / 3,210 / 3,424 |
| Renewal premium processed in December 2025 / December 2026 | \$4.10m / \$0.10m | \$4.19m / \$0.11m |

**Examples.** On default, offers 2480106 and 2480162 go out the same day (2026-11-18) for 2026-12-22. Offer 2480106,
`Renewed`, has a $842.94 Paid in Full bill and a `Renewal` booking dated 2026-11-18. Offer 2480162, `Insured Did Not
Renew`, has neither. So an analyst reading the data on 2026-12-01 can already tell which customer will leave.

**Benchmark.**
- **When premium is written:** statutory accounting records written premium at the contract's effective date (SSAP No. 53).
- **How renewals are billed:** a real insurer sends the renewal bill with the offer to every customer offered. It learns that a customer is leaving when the bill goes unpaid, not when the bill is created.

**Implementation.**
- Book the `Renewal` transaction on the renewal effective date, and date nothing of the renewal term (bills, receipts, commission) before it.
- Issue the renewal's first bill on the renewal date, with a short grace to pay.
- The `Renewal Offer` contact and the `renewal_offer` row still go out on the offer date for every offer.

**Acceptance.** For every outcome, 0 offers have a renewal-term booking or bill before the renewal date. Renewal
premium processed in December 2026 is within ±25% of December 2025. The ledger, commission, bulk reserve and
billing checks still pass.

## 2. A nominal first reserve on an at-fault injury feature marks the claims that will never pay

**Where it comes from.** An at-fault crash can get an extra, precautionary bodily injury feature for an occupant of
the other car, one that will never be pursued ([`truth.py:1181-1184`][unpaid]; `config.P_INJURY_NOT_PURSUED`).
That feature opens with a nominal reserve and keeps it at every review until it closes
([`claims.py:466`][nominal]). Every other bodily injury feature opens with the formula reserve. So the first reserve
sorts the features, almost perfectly, into those that will pay and those that will not, which no adjuster could know
at first notice. The fix to injury coding in the audit of v1.1.12 did not touch the reserve.

| At-fault bodily injury features (not denied) | Default | Seed 101 |
| --- | ---: | ---: |
| First reserve ≤ \$3,500: ever paid | 0 of 1,997 | 1 of 1,978 |
| First reserve > \$3,500: ever paid | 1,857 of 2,408 | 1,675 of 2,231 |
| Open on 2024-06-30 and never reserved above \$3,500 by then: ever paid | 0 of 169 | 1 of 171 |

**Example.** On default, feature 262171 (claim 164982) opens at $1,100, is reviewed to $1,500, $1,350 and $1,600,
and closes on 2022-07-06 with nothing paid. Feature 254002 opens at $8,500 and pays $7,000.

**Why it matters.** A low first reserve on a precautionary feature is normal. But it should be a noisy signal:
- some features opened low develop when the claimant presents, and pay;
- some that will never be pursued open on a formula reserve and are cut back before closing.

**Implementation.** Make the precautionary flag a noisy signal:
- a share of the features opened at the nominal reserve develop at a review and pay;
- a share of the never-pursued features open on the formula reserve and are cut to nominal before closing.

**Acceptance.** Among at-fault bodily injury features opened at or below the nominal level, clearly more than 0
(for example 10–25%) are eventually paid. The as-of table of "reserve never above nominal" against "eventually paid"
has no empty cell.

## 3. New cars almost never enter the book

**Where it comes from.** Cars bought while insured draw their age from a gamma distribution with shape above 1
([`population.py:903`][vage]; `FLEET_AGE` shape 2.1, `REPLACEMENT_AGE` shape 1.6). Its density at age 0 is zero.
Added cars even use the in-force stock distribution ([`simulate.py:2337`][added]). The model year is capped at the
calendar year ([`population.py:913`][vage]), although the data dictionary puts a model year on sale from the
October before.

| Fleet measure | Default | Seed 101 | Benchmark |
| --- | ---: | ---: | ---: |
| Cars bought while insured, 2022+: new (delivery miles) | 1.7% of 37,806 | 1.7% of 37,505 | ~28–30% (15–16m new vs 36–39m used sales a year, Cox Automotive) |
| Median age at purchase: replacements / added cars | 5.4 / 8.9 years | 5.4 / 9.1 years | |
| October–December purchases of the next model year | 0 of 9,641 | 0 of 9,654 | some |
| In force 2024-07-01: MY2024 / MY2023 / MY2017 | 0.4% / 2.2% / 7.9% | 0.5% / 2.1% / 7.7% | ~5% for each recent full model year (S&P Global Mobility) |

**Examples.** Default car 874913 (policy 178612) and seed 101 car 868303 are bought new on 2022-11-01 (74 and 124
miles), both recorded as MY2022.

**Implementation.**
- Draw purchases as a mix: new with probability ≈0.25–0.30, otherwise used ages.
- A new car bought from October is the next model year.

**Acceptance.**
- In-extract purchases are 20–35% new.
- The latest two full model years are each 4–7% of in-force cars.
- Some fourth-quarter new cars carry the next model year.
- The validator's mean-age and 10-years-plus bands still pass.

## 4. Changes the customer makes at renewal are rated, booked and billed on the offer date

**Where it comes from.** Some changes are drawn in reaction to the renewal offer's premium change and dated the
renewal date in the account history:
- payment plan switches ([`simulate.py:2624-2635`][plan_switch]);
- deductible raises and dropped collision ([`simulate.py:2471`][ded_up]);
- other policies bought or dropped;
- use or mileage declared at renewal.

All of them are already in the renewal's exposure rows, whose `rating_date` is the offer date. They are also in its
`Renewal` row and its first bill, both dated the offer date. That contradicts the offer's own `renewal_premium` and
the meaning of `policy_term.rating_date` ("using only what was known that day").

| Unrevised renewals since 2022 | Default | Seed 101 |
| --- | ---: | ---: |
| Rated, booked and first-billed on the offer date | 141,711 of 141,711 | 141,476 of 141,476 |
| … at a premium other than offered that day | 16,197 (median gap \$75.97, max \$2,007.29) | 16,141 (\$71.74, \$2,552.62) |
| … of which the payment plan switched | 2,433 | 2,444 |

**Example.** Default offer 1712143 (policy 150204), on 2022-01-04, offers $1,198.90 on Monthly EFT. The same day a
Paid in Full invoice and a `Renewal` transaction for $1,128.90 use a plan switch that the account history dates
2022-02-17.

**Implementation.**
- A renewal whose terms differ from the offer because of the customer's own changes is rated when those changes are made: its term and exposure rows carry the renewal date as `rating_date`.
- One taken as offered keeps the offer date.
- With finding 1's booking on the renewal date, the booking and first bill then reflect the changes legitimately.

**Acceptance.** Every unrevised renewal written at a premium other than offered has a `rating_date` after its
`offer_date`. Every renewal taken as offered is written at `renewal_premium` ±$0.01.

## 5. Renewal offers keep an occasional-youthful surcharge after the young driver turns 25

**Where it comes from.** `evaluate_offers` copies the expiring row's `occasional_youthful` flag
([`simulate.py:1626`][oy_copy]). `rating.py` uses the flag as given, while it recomputes the age class at the renewal
date ([`rating.py:107`][rating_age], [`:156`][rating_oy]). The written renewal recomputes the flag and drops the
surcharge.

| Measure | Default | Seed 101 |
| --- | ---: | ---: |
| Offers surcharged with no listed driver under 25 at the renewal date | 341 | 356 |
| Unrevised renewals among them: offer / written premium | 1.18× (+\$199.77) | 1.15× (+\$155.88) |

**Example.** On default policy 227195, the household's child turned 25 on 2021-09-25. Offer 1713454 on 2022-01-06
quotes $868.62, while the renewal row rated the same day, without the surcharge, is $723.86.

**Implementation.** Recompute the flag for the offer at the renewal date from the drivers listed on the offer date.

**Acceptance.** These offers equal the written premium when nothing else changed. A validator check is added at
the offer level.

## 6. The claim office is chosen from injury features opened months later

**Where it comes from.** A claim's office is picked once, from all of its features, including injury features that
open months after the report ([`tables.py:365-370`][office]). The claim is then assigned to the injury unit's staff
from the report day, and those staff approve its early payments.

| Measure | Default | Seed 101 |
| --- | ---: | ---: |
| Injury-unit claims whose first injury feature opened > 30 days after the report | 151 of 4,575 | 169 of 4,377 |
| Payments approved by injury-unit staff before any injury feature existed | 580 | 626 |
| On 2024-12-31, crash claims with no injury feature yet: in the injury unit, later got one | 26 of 26 | 29 of 29 |
| … in any other office, later got one | 0 of 3,744 | 0 of 3,648 |

**Example.** Default claim 164240 opens its property damage and collision features on 2021-08-25 under employee 65
(office 3, the Casualty and Injury Unit). Employee 65 approves the collision payment of $966.33 and the property
damage payment of $3,147.39. The bodily injury feature opens on 2022-04-27.

**Implementation.** Route on what is known at the report. When an injury feature opens later, transfer the claim
(a `claim_assignment` row on that day) to the injury unit.

**Acceptance.** No claim is assigned to the injury unit before its first injury feature unless one was known at the
report. A claim with a late injury feature has a dated transfer.

## 7. Total losses are valued, reserved and often paid on the day of first notice

**Where it comes from.** This finding has two parts.
- **Valued on day one:** a total loss's reserve is capped at the car's true value on the loss date less the
  deductible, to the cent, from the report day ([`truth.py:1062`][tl_cap], [`:1298`][tl_cap2]; `claims.py:471`
  and `:534-535`, with no rounding to $50). The first reserve therefore often equals the later settlement.
- **Paid on day one:** when the drawn time to settle is longer than the time the file stays open, the settlement is
  clipped to the day the feature opened ([`claims.py:687-690`][settle_day]).

| Settled total losses | Default (3,870) | Seed 101 (3,803) |
| --- | ---: | ---: |
| First reserve equal to the settlement to the cent | 471 (414 settled 7 or more days later) | 513 (431) |
| Settlements by days from opening, days 0–5 | 131, 51, 49, 63, 51, 69 | 135, 55, 63, 70, 65, 47 |
| Settled the day the feature opened | 131 | 135 |
| First reserves (all features) not a multiple of \$50 | 1,064 | 1,083 |

**Example.** Default feature 276983 is reserved at $2,976.59 on its report day (2022-01-26). The car is worth $4,980
with a $2,000 deductible, and the settlement on 2022-02-28 is $2,976.59.

**Benchmark.** Illinois's rule for total losses (50 Ill. Adm. Code 919.80(c)) starts from a total-loss
determination. The insurer must send the Exhibit A information within 7 days of it and value the car from
comparable vehicles. Collision payment is unreasonably slow when the median runs over 40 days (919.80(b)(2)).

**Implementation.**
- Reserve a total loss at a rounded estimate until it is valued.
- Value it after an inspection lag.
- Settle no earlier than the valuation.

**Acceptance.**
- No total loss settles on the day it opened.
- Under 2% of first reserves equal the settlement.
- First reserves are round amounts.

## 8. A same-day settlement split across payees exceeds the approver's authority

**Where it comes from.** Payment authority is checked row by row ([`payments.py:189`][authority]). A settlement paid
to two payees the same day, such as the lienholder and the insured, can therefore total more than the approver's
limit.

| Measure | Default | Seed 101 |
| --- | ---: | ---: |
| Same-day settlements above the approver's authority | 67 | 73 |
| Largest excess | \$15,183.85 | \$9,277.54 |

**Example.** On default claim 179696 (feature 285822), employee 41, with $25,000 of authority, approves $19,230 and
$11,126.09 the same day.

**Implementation.** Check authority on the feature's total paid that day.

**Acceptance.** 0 same-day settlements exceed the approver's authority.

## 9. The preferred company runs at 8–19× net premium to surplus with no capital support

**Where it comes from.** Each company opens with surplus of half its annual premium ([`ledger.py:292`][surplus];
`config.OPENING_SURPLUS_SHARE`). From then on it keeps its own underwriting results, with no pooling and no capital
contributions. The preferred company (LFP) grows fastest and lost money in 2022–2023.

| LFP measure | Default | Seed 101 | Benchmark |
| --- | ---: | ---: | ---: |
| Peak trailing-12-month net written premium / surplus | 12.6× (2024-07) | 19.0× (2024-07) | NAIC IRIS "unusual" above 3× net, 9× gross |
| Months above 3× | 49 of 49 | 49 of 49 | |
| Lowest month-end surplus | \$1.09m | \$0.71m | |
| Surplus at year end 2021 / 2024 / 2026 | \$4.30m / \$1.31m / \$5.31m | \$4.20m / \$2.45m / \$4.68m | |

**Benchmark.**
- **Pooling:** real groups keep small preferred companies solvent by pooling or capital, not by running them at 10× leverage.
  - COUNTRY Preferred writes 1,897% of its surplus gross but keeps none of it net.
  - Pekin Select cedes all its business into the Pekin pool.
  - Erie's two small companies take 5.0% and 0.5% of the Erie pool.
- **Capital contributions:**
  - Pekin Select received $2.0m of paid-in capital in 2023.
  - Grange's holding company contributed $150m in 2023.
- **Leverage in 2025:** regional groups ran 0.59–1.20× net premium to surplus. The NAIC median is 0.75×.

**Implementation.** Either pool premium and losses among the three companies by fixed shares, or have the group make
capital contributions (`Capital contribution` journals, paid-in surplus) when a company's trailing net premium to
surplus would pass 3×. Keep the IRIS ratios inside the usual range.

**Acceptance.** No company exceeds 3× trailing net written premium to surplus at any month end. Every capital
movement is journaled.

## 10. Loss adjustment expense is 3.6–5.0% of earned premium because claims staff cost nothing

**Where it comes from.** The ledger's loss adjustment expense comes only from vendor expense payments
([`ledger.py:266-267`][lae]): defense, appraisal and similar costs. The claims staff (about 36 full-time staff a
year, 49 people over five years) carry no cost. Their salaries sit inside the 13% general expense
([`ledger.py:146`][genexp]), where statutory accounting would allocate them to adjusting and other expense.

| Measure | Default | Seed 101 | Industry personal auto |
| --- | ---: | ---: | ---: |
| LAE / earned premium, 2022–2026 | 3.9 / 5.0 / 4.6 / 3.6 / 3.6% | 3.9 / 4.5 / 3.9 / 3.8 / 3.8% | 10.2% (2022), 9.7% (2023), 8.7% (2024); Illinois 7.9% (2024) |
| Defense and cost containment | 1.1–2.6% | 1.2–2.3% | 2.2–2.5% |
| Adjusting and other | 1.6–2.3% | 1.5–2.2% | 6.5–7.7% |

Sources: the NAIC 2024 profitability report and the Texas Department of Insurance compilation of the Insurance
Expense Exhibit for 2022–2024.

**Implementation.**
- Charge the claims staff's cost to adjusting and other expense: each employee's salary by role, plus overhead, by month and company.
- Take the same amount out of general expense, so the total expense ratio is unchanged.
- Show the claims staff cost in the dictionary.

**Acceptance.** Total LAE is 8–12% of earned premium, adjusting and other 5–8%, and total expenses unchanged.

## 11. A handed-back lease is replaced like any trade-in, so leasing withers

**Where it comes from.** The replacement of a returned lease draws an ordinary purchase
([`simulate.py:2657`][replace], `draw_ownership(..., acquired=True)`), and only cars at most a year old are leased
(`population.py:973`). Combined with finding 3, almost no lease is replaced by another lease.

| Measure | Default | Seed 101 |
| --- | ---: | ---: |
| Replacements of handed-back leases: leased / new | 1.2% / 2.0% of 695 | 0.9% / 1.4% of 703 |
| Leased share of in-force cars, 2022-01-01 → 2026-12-30 | 1.86% → 0.84% | 1.92% → 1.00% |
| Leased share of cars ≤ 3 model years old | 19.5% → 8.2% | 18.6% → 9.7% |

**Example.** Default policy 240672 hands back its 2020 Trax lease (car 765105) on 2023-01-03. It replaces it the
same day with car 887207, a 2011 Genesis with 233,000 miles, owned outright.

**Implementation.** Replace a handed-back lease with a new car, leased about half the time and financed otherwise.

**Acceptance.**
- At least 80% of these replacements are new, and at least 40% are leased.
- The lease share of in-force cars stays within ±0.3 points over 2022–2026.

## 12. Total-loss rental paid for more than 10 days past the settlement

**Where it comes from.** Total-loss rental days are drawn without regard to the settlement date
([`truth.py:1129-1132`][rental]).

**Measure.**
- 257 of 1,203 total-loss rentals on default (243 of 1,183 on seed 101) are paid for more than 10 days beyond the settlement.
- That is about $130,000 of rental per book.

**Benchmark.** Enterprise's average total-loss rental runs 14.9 days (Illinois 15.0). Rental cover normally ends at,
or a few days after, the settlement.

**Implementation.** End a total loss's rental a few days (an assumed allowance) after the settlement.

**Acceptance.** No rental is paid for more than the allowance past the settlement.

## 13. Roadside calls reported months later are still paid to the dispatched tow vendor

**Where it comes from.** 90% of roadside calls are paid to a vendor ([`payments.py:74`][roadside]), however late the
call is reported.

**Measure.**
- 95 calls on default (93 on seed 101) are reported more than 30 days after the event and still paid to the dispatched tow vendor.
- The longest gap is 296 days (342 on seed 101).

**Implementation.** A late-reported roadside event is reimbursed to the insured. Dispatch, and with it vendor
payment, happens only for calls made at the time.

**Acceptance.** 0 vendor-paid roadside calls are reported more than a few days late.

## 14. The Cape Cod a priori steps down every January

**Where it comes from.** The Cape Cod a priori loss ratio uses the experience of whole calendar years
([`reserving.py:323`][capecod]). Each January the oldest year drops out at once and the newest, immature year enters.

| Bulk reserve change in January | Default | Seed 101 |
| --- | ---: | ---: |
| 2025-01: published / with a rolling 36-month window | −\$171,201 / −\$8,548 | −\$65,094 / +\$62,733 |
| 2026-01: published / with a rolling 36-month window | −\$92,859 / +\$4,228 | −\$31,354 / +\$21,210 |

**Implementation.** Use a rolling window of accident months.

**Acceptance.**
- January changes are no larger than other months'.
- The truncation invariance still holds.

## 15. Late paid-in-full payments pile up on day 6

**Where it comes from.** A paid-in-full payment's lateness is capped at the last day before a cancellation notice
would go ([`billing.py:229`][pif_late]), rather than drawn from its own distribution.

| Paid-in-full bills by days late | 1 | 2 | 3 | 4 | 5 | 6 | 7 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Default | 1,498 | 1,177 | 967 | 758 | 653 | **2,668** | 98 |
| Seed 101 | 1,479 | 1,201 | 904 | 782 | 650 | **2,598** | 106 |

**Implementation.** Draw paid-in-full lateness from a distribution truncated to 1–6 days.

**Acceptance.** Counts decline day by day.

## 16. Lease buyouts are recorded too early on renewals and never when the policy ends

This finding has two parts.

**(a) Not recorded when the policy ends.** `_settle_buyouts` runs only when a car is removed. It does not run on a
cancellation or a non-renewal. So when a lease is bought out and the policy then ends, the car still shows `Leased`
with the lessor as lienholder.

| Measure | Default | Seed 101 |
| --- | ---: | ---: |
| Cars still `Leased` after such a policy end | 28 | 19 |
| … of which still carrying gap cover | 12 | 8 |

**Example.** Default car 652129 is bought out with cash on 2022-02-07, and its policy is canceled on 2022-06-10.

**(b) Recorded too early on renewals.** A buyout is recorded at the first renewal whose *effective* date is on or
after it ([`simulate.py:2459`][buyout_test]). That renewal's rows are rated earlier, so some reflect a purchase that
has not yet happened.

| Measure | Default | Seed 101 |
| --- | ---: | ---: |
| Buyouts recorded at a renewal | 210 | 212 |
| … on a renewal rated 1–36 days before the purchase | 44 | 28 |
| … of which gap cover dropped before the purchase | 6 | 6 |

**Example.** Default car 705115's renewal (term 1832820) is rated 2022-03-25 and drops gap cover. The buyout is on
2022-04-19.

**Implementation.**
- Compare buyouts and loan payoffs against the renewal's rating day, not its effective date.
- Settle buyouts when a policy ends.

**Acceptance.**
- No bought-out car shows `Leased` after its policy ends.
- No row rated before a buyout reflects it.

## 17. Loan terms ignore the car's age

**Where it comes from.** A single loan-term distribution (`config.LOAN_TERM_P`) applies to every car
([`population.py:723`][loan_term]).

| Measure | Default | Seed 101 |
| --- | ---: | ---: |
| Loans of 72 months or more, in every age band | 64–71% | similar |
| 72–84-month loans on cars 12+ years old | 196 | 211 |
| Loans under \$3,000 | 58 | 66 |

**Example.** Default car 750402 is a 1993 Chevrolet Sprint with 144,000 miles. It carries an 84-month loan of $1,199
at 14.13%.

**Why it matters.** Lenders cap the term by the vehicle's age and set minimum loan amounts, so long loans on
old, cheap cars are rare.

**Implementation.** Make the term depend on the car's age at the loan's start, and set a minimum loan amount.

**Acceptance.**
- No 72-month-plus loan on a car 10 or more years old.
- The mean term falls with age.
- No loan is below the minimum.

## 18. Telematics trips are proportional to miles

**Where it comes from.** A trip's average length does not depend on how far the car is driven
([`telematics.py:85-88`][trips]).

| Measure | Default | Seed 101 | Target |
| --- | ---: | ---: | ---: |
| Correlation of log trip length with log annual miles | 0.06 | about the same | > 0.4 |
| Periods above 10 trips a day | 1,885 | 2,032 | |
| 99th percentile of trips a day | 12.9 | 13.3 | ≤ 8 |

Example: default score 404029 records 25.8 trips a day.

**Implementation.** Let trip length grow with daily miles.

**Acceptance.** Correlation above 0.4, and a 99th percentile of 8 trips a day or less.

## 19. Excluded drivers' accidents on the policy labelled `Prior Carrier Report`

**Where it comes from.** An excluded adult's pre-quote accidents are drawn over the three years before the quote
([`population.py:584-586`][prior_acc]), whatever their `added_date`.

**Measure.**
- 41 accidents on default (50 on seed 101) are dated on or after the driver joined the policy.
- The dictionary defines `Prior Carrier Report` as an accident before joining.

**Example.** Default incident 204183: driver 121271 has been on policy 65897 since 2009-04-01, and the accident is
dated 2018-04-07.

**Implementation.** Date such accidents before the driver joined, or relabel them.

**Acceptance.** 0 `Prior Carrier Report` incidents on or after the driver's `added_date`.

## 20. Published figures out of date

**`site/content/company.md`:**
- **Coverage gaps:** it still says the ledger has "no investments, salaries, rent, taxes, reinsurance or reserve for claims not yet reported", and "the data supports loss ratios but not a combined ratio".
- **Year-end figures:** in-force counts and accident-year loss ratios are from an older build. It shows 20,598 policies at the end of 2022 and a 78.9% loss ratio for 2022; the current figures are 20,662 and 89.4%.
- **Claims staff:** it shows 46; there are 49.

**README:**
- **Premium:** "$51 million" of premium in force; it is $54.6m.
- **Opening reserves:** "$0.9 million and $10,000"; they are $999,895 and $0.
- **Negative commission statements:** "127 of 7,875"; it is 116 of 7,849.
- **Journal table:** it lists 11 of the 21 journal types.

**Code comments:**
- **`reserving.py`:** says opening reserves run off "within 4%"; they run off +17.5% on default and +46.1% on seed 101.
- **`scripts/package_release.py`:** still calls the last year partial.

**Implementation.** Regenerate the figures with `scripts/readme_figures.py` and fix the text.

## 21. A move between the group's companies gets only the renewal offer as notice

**Where it comes from.** The company's pre-renewal review, which refreshes the insurance score and moves a policy up
or down a company, runs on the renewal offer's rating day ([`simulate.py:2580`][review]), 30 to 45 days before the
renewal. The move takes effect at that renewal.

**Measure.** About 4,690 renewals per book (2022 on) move company, 3.0% of renewals; from March 21, 2022, when a notice 60 to 79 days ahead would fall inside the extract, 4,572 on the default run. Each has 30 to 45 days' notice and none a notice of its own.

**Benchmark.** A transfer between insurers of one group is not a non-renewal under Illinois law, but the named insured
must be told of it at least 60 days before the renewal date: 215 ILCS 5/143.11b, as the Illinois Department of
Insurance's private passenger auto review checklist (rev. August 2025) states it.

**Implementation.** Run the company's review at least 60 days before the renewal and send a `Notice of Transfer` that
day. The renewal offer then rates the policy in its new company.

**Acceptance.** Every renewal written in another company than its expiring term has a notice at least 60 days before
the renewal date, by the valuation date.

## Minor observations (no change needed)

- **Revised-offer contacts:**
  - 7 renewal offers on default (5 on seed 101) were revised with no revised-offer contact.
  - 3 and 4 of them are not the documented Sunday case: the revision falls on a holiday Friday, and the phone call moves to the next business day, past the renewal date.
- **Retention:**
  - About 6–7% of renewal offers are declined per term, roughly 89% a year before non-payment.
  - That is near Erie (88–91%, 2022–2025) and above the industry average LexisNexis reports (78–83%).
  - It fits a regional agency carrier.
- **SIU referrals:** about 1% of claims, at the low end of the industry (47% of insurers refer 3% or fewer), with typical 21–60-day files.
- **Collision deductible description:** 158 rows on default (156 on seed 101) at endorsement 0 have a collision deductible above half the car's value. The step-down rule values the car on the term's effective date, but `vehicle_value` is the mid-period value. The dictionary sentence should say so.

## Run the checks

Use a clean checkout of the audited commit and fresh output directories.

```sh
git fetch origin main
git worktree add --detach ../audit-30514bc 30514bc0f7e79f3c424ee76e8de0245b27f9fbb2
cd ../audit-30514bc
python3 -m pip install -r requirements.txt
python3 generate.py --out ../book-default
python3 generate.py --seed 101 --out ../book-101
python3 validate.py --out ../book-default
python3 validate.py --out ../book-101
python3 -m unittest discover -s tests
python3 scripts/compare_real_data.py --synthetic ../book-default
python3 scripts/compare_real_data.py --synthetic ../book-101
python3 scripts/readme_figures.py --out ../book-default
```

To reproduce findings 1–19 and 21 on either book, save the following script as `audit_replay.py` and run
`python3 audit_replay.py PATH_TO_GENERATED_BOOK` from the repository root. It takes about 20 seconds.

```python
"""Run from the repository root with: python3 audit_replay.py PATH_TO_GENERATED_BOOK."""
import sys
from functools import lru_cache
from pathlib import Path
import numpy as np
import pandas as pd

BOOK = Path(sys.argv[1])


@lru_cache(None)
def rd(name):
    df = pd.read_csv(BOOK / f"{name}.csv", keep_default_na=False, na_values=[""], low_memory=False)
    for c in df.columns:
        if (c.endswith("_date") or c == "date_of_birth") and not pd.api.types.is_numeric_dtype(df[c]):
            df[c] = pd.to_datetime(df[c], errors="coerce")
    return df


def loss_reserves():
    r = rd("claim_reserve_transaction")
    return r[r.reserve_type == "Loss"].sort_values("reserve_transaction_id")


def first_bills_and_bookings():
    inv, tx = rd("billing_invoice"), rd("premium_transaction")
    first = inv[inv.installment_number == 1][["policy_term_id", "issue_date"]]
    ren = tx[tx.transaction_type == "Renewal"][["policy_term_id", "processed_date", "effective_date", "written_premium"]]
    return first, ren


def f1_renewal_booked_on_offer_day():
    ro = rd("renewal_offer")
    first, ren = first_bills_and_bookings()
    x = ro[ro.offer_date >= "2022-01-01"].merge(first, left_on="renewal_policy_term_id", right_on="policy_term_id", how="left") \
        .merge(ren, left_on="renewal_policy_term_id", right_on="policy_term_id", how="left", suffixes=("", "_tx"))
    early = (x.issue_date < x.renewal_effective_date) | (x.processed_date < x.renewal_effective_date)
    print("1. offers with a renewal bill or booking before the renewal date, by outcome:",
          {k: f"{int(v.sum())}/{len(v)}" for k, v in early.groupby(x.outcome)})
    ahead = [(y, int(((ren.processed_date <= f"{y}-12-31") & (ren.effective_date > f"{y}-12-31")).sum())) for y in range(2022, 2026)]
    m = ren.groupby(ren.processed_date.dt.to_period("M")).written_premium.sum()
    print("   renewal rows booked by each year end for terms starting after it:", ahead,
          f"| renewal premium processed Dec 2025 ${m[pd.Period('2025-12')]:,.0f}, Dec 2026 ${m[pd.Period('2026-12')]:,.0f}")


def f2_nominal_injury_reserve():
    f, t, c = rd("claim_feature"), rd("answer_key/claim_feature_truth"), rd("claim")
    lr = loss_reserves()
    bi = f[f.coverage_code == "BI"].merge(c[["claim_id", "cause_of_loss", "denial_reason"]], on="claim_id").merge(t, on="claim_feature_id")
    bi = bi[bi.cause_of_loss.isin(["AF_MV", "AF_SV"]) & bi.denial_reason.isna()]
    init = bi.claim_feature_id.map(lr.groupby("claim_feature_id").outstanding_reserve.first())
    lo, pays = init <= 3500, bi.ultimate_paid_loss > 0
    print(f"2. at-fault bodily injury features with an initial reserve <= $3,500: {int(lo.sum())}, ever paid {int((lo & pays).sum())}; "
          f"above $3,500: {int((~lo).sum())}, ever paid {int((~lo & pays).sum())}")


def f3_new_cars():
    v = rd("insured_vehicle").merge(rd("vehicle_model_year")[["vehicle_model_year_id", "model_year"]], on="vehicle_model_year_id") \
        .merge(rd("policy")[["policy_id", "original_inception_date"]], on="policy_id")
    b = v[(v.added_date > v.original_inception_date) & (v.added_date >= "2022-01-01")]
    q4 = b[b.added_date.dt.month >= 10]
    ex = rd("exposure")
    f = ex[(ex.coverage_start_date <= "2024-07-01") & (ex.coverage_end_date > "2024-07-01")].drop_duplicates("insured_vehicle_id") \
        .merge(v[["insured_vehicle_id", "model_year"]], on="insured_vehicle_id").model_year.value_counts(normalize=True)
    print(f"3. cars bought while insured 2022+: {len(b):,}, new (odometer <= 150) {(b.odometer_at_inception <= 150).mean():.1%}; "
          f"Q4 purchases of the next model year {int((q4.model_year > q4.added_date.dt.year).sum())} of {len(q4):,}; "
          f"in force 2024-07-01: MY2024 {f.get(2024, 0):.1%}, MY2023 {f.get(2023, 0):.1%}, MY2017 {f.get(2017, 0):.1%}")


def f4_renewal_changes_on_offer_day():
    ro, pt = rd("renewal_offer"), rd("policy_term")
    r = ro[(ro.outcome == "Renewed") & ro.revised_offer_date.isna() & (ro.offer_date >= "2022-01-01")] \
        .merge(pt[["policy_term_id", "rating_date", "written_premium"]], left_on="renewal_policy_term_id", right_on="policy_term_id")
    on_offer = r.rating_date == r.offer_date
    gap = (r.written_premium - r.renewal_premium).abs()
    print(f"4. unrevised renewals rated on the offer day: {int(on_offer.sum())} of {len(r)}; written premium other than offered: "
          f"{int((on_offer & (gap > 0.05)).sum())} (median gap ${gap[on_offer & (gap > 0.05)].median():.2f})")


def f5_occasional_youthful():
    ro, ex, drv = rd("renewal_offer"), rd("exposure"), rd("driver")
    e = ro.merge(ex, left_on="expiring_policy_term_id", right_on="policy_term_id")
    e = e[(e.coverage_start_date <= e.offer_date) & (e.coverage_end_date > e.offer_date) & (e.rating_date <= e.offer_date)]
    oy = e.groupby("renewal_offer_id").occasional_youthful_operator.apply(lambda s: (s == "Y").any())
    d = ro[["renewal_offer_id", "policy_id", "offer_date", "renewal_effective_date"]].merge(drv[drv.driver_status != "Excluded"], on="policy_id")
    d = d[(d.added_date <= d.offer_date) & (d.removed_date.isna() | (d.removed_date > d.offer_date))]
    a, b = d.date_of_birth, d.renewal_effective_date
    age = (b.dt.year - a.dt.year) - ((b.dt.month < a.dt.month) | ((b.dt.month == a.dt.month) & (b.dt.day < a.dt.day))).astype(int)
    u25 = (age < 25).groupby(d.renewal_offer_id).any()
    stale = oy[oy].index.difference(u25[u25].index)
    pt = rd("policy_term").set_index("policy_term_id")
    z = ro.set_index("renewal_offer_id").loc[stale]
    z = z[(z.outcome == "Renewed") & z.revised_offer_date.isna()]
    z = z[pt.rating_date.reindex(z.renewal_policy_term_id).to_numpy() == z.offer_date.to_numpy()]
    ratio = z.renewal_premium.to_numpy() / pt.written_premium.reindex(z.renewal_policy_term_id).to_numpy()
    print(f"5. offers on expiring terms surcharged for an occasional youthful driver, nobody under 25 at the renewal date: "
          f"{len(stale)}; taken as offered: {len(z)}, offer / written premium {ratio.mean():.3f}")


def f6_office_from_later_injury():
    c, f, a, e = rd("claim"), rd("claim_feature"), rd("claim_assignment"), rd("employee")
    inj = f[f.coverage_code.isin(["BI", "UM"])].groupby("claim_id").open_date.min()
    o3 = c[c.claim_office_id == 3].assign(lag=lambda d: (d.claim_id.map(inj) - d.report_date).dt.days)
    adj = e[e.job_title.str.contains("Adjuster") & (e.claim_office_id == 3)].employee_id
    early = a[a.employee_id.isin(adj)]
    early = early[early.assigned_date < early.claim_id.map(inj)]
    print(f"6. injury-unit claims whose first injury feature opened more than 30 days after the report: {int((o3.lag > 30).sum())} "
          f"of {len(o3):,}; assignments to injury-unit adjusters dated before the claim's first injury feature: {len(early):,}")


def f7_total_loss_first_notice():
    f, p = rd("claim_feature"), rd("claim_payment")
    lr = loss_reserves()
    st = p[(p.payment_type == "Loss") & p.transaction_type.isin(["Partial Payment", "Final Payment"])].groupby("claim_feature_id") \
        .agg(first_pay=("payment_date", "min"), settle=("amount", "sum"))
    x = f[f.total_loss == "Y"].merge(st, on="claim_feature_id")
    init = x.claim_feature_id.map(lr.groupby("claim_feature_id").outstanding_reserve.first())
    ini = lr[lr.transaction_type == "Initial Reserve"]
    print(f"7. settled total losses: {len(x):,}; initial reserve equal to the settlement {int(((init - x.settle).abs() < 0.015).sum())}; "
          f"settled the day the feature opened {int((x.first_pay == x.open_date).sum())}; initial reserves not a multiple of $50 "
          f"{int((ini.outstanding_reserve % 50 != 0).sum())}")


def f8_split_settlement_authority():
    p, e = rd("claim_payment"), rd("employee")
    loss = p[(p.payment_type == "Loss") & (p.transaction_type != "Void")]
    loss = loss.assign(auth=loss.approved_by_employee_id.map(e.set_index("employee_id").payment_authority))
    g = loss.groupby(["claim_feature_id", "payment_date"]).agg(n=("amount", "size"), tot=("amount", "sum"), mx=("auth", "max"))
    s = g[(g.n > 1) & (g.tot > g.mx)]
    print(f"8. same-day settlements split across payees above the approver's authority: {len(s)}; largest excess ${(s.tot - s.mx).max():,.2f}")


def f9_capital():
    gl = rd("gl_journal").assign(n=lambda d: d.debit - d.credit)
    b = gl.groupby(["company_id", "account_number", "accounting_period"]).n.sum().unstack(fill_value=0).cumsum(axis=1)
    lvl = b.index.get_level_values(1)
    eq = b[lvl < 3000].groupby(level=0).sum()
    act = gl[~gl.journal_type.isin(["Opening balances", "Year-end closing"])]
    wp = -act[act.account_number == 4000].groupby(["company_id", "accounting_period"]).n.sum().unstack(fill_value=0)
    ced = act[act.account_number == 4020].groupby(["company_id", "accounting_period"]).n.sum().unstack(fill_value=0).reindex_like(wp).fillna(0)
    lev = ((wp - ced).T.rolling(12).sum().T / eq.reindex(columns=wp.columns)).iloc[:, 11:]
    print("9. trailing-12-month net written premium / surplus, peak and months above 3x:",
          {int(c): f"{lev.loc[c].max():.1f}x, {int((lev.loc[c] > 3).sum())}/{lev.shape[1]}" for c in lev.index},
          "| lowest month-end surplus:", {int(c): f"${eq.loc[c].min() / 1e6:.2f}m" for c in eq.index})


def f10_lae():
    gl = rd("gl_journal").assign(n=lambda d: d.debit - d.credit)
    act = gl[~gl.journal_type.isin(["Opening balances", "Year-end closing"])]
    t = act.groupby([act.accounting_period.str[:4], act.account_number]).n.sum().unstack(fill_value=0)
    ep = -(t[4000] + t[4010])
    lae = t.reindex(columns=[5100, 5110, 5120, 5210], fill_value=0).sum(axis=1)
    print("10. loss adjustment expense / earned premium by year:", {y: f"{lae[y] / ep[y]:.1%}" for y in ep.index})


def f11_lease_returns():
    v = rd("insured_vehicle")
    old = v[(v.ownership == "Leased") & (v.removal_reason == "Replaced")]
    new = v[v.replaces_insured_vehicle_id.isin(old.insured_vehicle_id)]
    print(f"11. replacements of handed-back leases: {len(new)}; leased {(new.ownership == 'Leased').mean():.1%}, "
          f"new {(new.odometer_at_inception <= 150).mean():.1%}")


def f12_total_loss_rental():
    c, f, p, ex = rd("claim"), rd("claim_feature"), rd("claim_payment"), rd("exposure")
    rp = p[p.payment_type == "Loss"].merge(f[["claim_feature_id", "coverage_code", "total_loss"]], on="claim_feature_id")
    rent = rp[rp.coverage_code == "RENT"].groupby("claim_id").amount.sum().rename("rent")
    fin = rp[rp.coverage_code.isin(["COLL", "COMP", "UMPD"]) & (rp.transaction_type == "Final Payment") & (rp.total_loss == "Y")] \
        .groupby("claim_id").payment_date.min().rename("fin")
    x = c[["claim_id", "loss_date", "exposure_id"]].merge(rent, on="claim_id").merge(fin, on="claim_id") \
        .merge(ex[["exposure_id", "rental_reimbursement"]], on="exposure_id")
    daily = x.rental_reimbursement.str.split("/").str[0].astype(float)
    over = np.ceil(x.rent / daily - 1e-9) - (x.fin - x.loss_date).dt.days
    print(f"12. total-loss rentals paid for more than 10 days beyond settlement: {int((over > 10).sum())} of {len(x):,}")


def f13_late_roadside():
    c, p = rd("claim"), rd("claim_payment")
    rs = c[c.cause_of_loss == "ROADSIDE"]
    lag = (rs.report_date - rs.loss_date).dt.days
    payee = rs.claim_id.map(p[(p.payment_type == "Loss") & (p.transaction_type != "Void")].groupby("claim_id").payee_type.first())
    print(f"13. roadside calls reported more than 30 days later and paid to the tow vendor: {int(((lag > 30) & (payee == 'Vendor')).sum())}; longest lag {lag.max()} days")


def f14_january_ibnr():
    est = rd("ibnr_estimate")
    pub = est.groupby("accounting_period").ibnr_estimate.sum()
    print("14. bulk reserve change in January:", {p: f"${pub[p] - pub[str(pd.Period(p) - 1)]:,.0f}" for p in ["2024-01", "2025-01", "2026-01"]},
          "| a priori loss ratio, injury, Dec->Jan:",
          {p: f"{est[est.accounting_period == str(pd.Period(p) - 1)].query('coverage_group == \"Injury\"').a_priori_loss_ratio.mean():.3f}->"
              f"{est[est.accounting_period == p].query('coverage_group == \"Injury\"').a_priori_loss_ratio.mean():.3f}" for p in ["2025-01", "2026-01"]})


def f15_pif_late_days():
    inv = rd("billing_invoice")
    pif = inv[inv.invoice_type == "Paid in Full"]
    late = (pif.paid_date - pif.due_date).dt.days
    print("15. paid-in-full bills by days late 1-7:", late[late.between(1, 7)].value_counts().sort_index().to_dict())


def vehicles():
    return rd("insured_vehicle").merge(rd("answer_key/insured_vehicle_truth"), on="insured_vehicle_id") \
        .merge(rd("vehicle_model_year")[["vehicle_model_year_id", "model_year"]], on="vehicle_model_year_id")


def f16_lease_buyouts():
    v, term = vehicles(), rd("policy_term")
    last = term.sort_values(["policy_id", "term_number"]).groupby("policy_id").tail(1)
    end = last.cancel_date.where(last.cancel_date.notna(), last.expiration_date.where(last.nonrenewal_reason.notna()))
    v = v.assign(pol_end=v.policy_id.map(pd.Series(end.to_numpy(), index=last.policy_id.to_numpy())))
    bo = v.lease_end.isin(["Purchased", "Purchased with a Loan"])
    stuck = v[bo & (v.ownership == "Leased") & v.removed_date.isna() & v.pol_end.notna() & (v.pol_end >= v.lease_end_date)]
    print(f"16. bought-out leases still Leased after the policy ended: {len(stuck)}")


def f17_loan_terms():
    v = vehicles()
    fn = v[(v.ownership == "Financed") & v.loan_start_date.notna() & v.lease_end.isna()]
    age = (fn.loan_start_date - pd.to_datetime((fn.model_year - 1).astype(str) + "-10-01")).dt.days / 365.25
    print(f"17. 72-84 month loans on cars 12+ years old: {int(((age >= 12) & (fn.loan_term_months >= 72)).sum())}; "
          f"loans under $3,000: {int((fn.loan_original_amount < 3000).sum())}; mean term new / 10+ years: "
          f"{fn.loan_term_months[age <= 2].mean():.1f} / {fn.loan_term_months[age >= 10].mean():.1f} months")


def f18_telematics_trips():
    s = rd("telematics_score")
    s = s[s.days_monitored >= 45]
    ann, tpd, mpt = s.miles_driven / s.days_monitored * 365.25, s.trips / s.days_monitored, s.miles_driven / s.trips
    print(f"18. telematics: corr(log trip length, log annual miles) {np.corrcoef(np.log(mpt), np.log(ann))[0, 1]:.2f}; "
          f"periods above 10 trips a day {int((tpd > 10).sum()):,}; 99th percentile {tpd.quantile(.99):.1f} trips a day")


def f19_prior_carrier_label():
    x = rd("driver_incident").merge(rd("driver")[["driver_id", "added_date"]], on="driver_id")
    print(f"19. 'Prior Carrier Report' incidents dated on or after the driver joined the policy: "
          f"{int(((x.source == 'Prior Carrier Report') & (x.incident_date >= x.added_date)).sum())}")


def f21_transfer_notice():
    pt, ro, cc = rd("policy_term"), rd("renewal_offer"), rd("customer_contact")
    r = ro[(ro.outcome == "Renewed") & (ro.renewal_effective_date >= "2022-03-21")]
    co = pt.set_index("policy_term_id").company_id
    moved = r[co.reindex(r.renewal_policy_term_id).to_numpy() != co.reindex(r.expiring_policy_term_id).to_numpy()]
    k = moved.merge(cc[cc.purpose == "Notice of Transfer"][["policy_id", "contact_date"]], on="policy_id", how="left")
    ok = ((k.renewal_effective_date - k.contact_date).dt.days >= 60).groupby(k.renewal_offer_id).any()
    lead = (moved.renewal_effective_date - moved.offer_date).dt.days
    print(f"21. renewals from 2022-03-21 (79 days in) written in another company: {len(moved):,}; with a notice of transfer 60+ days "
          f"ahead: {int(ok.sum())}; offer lead {lead.min()}-{lead.max()} days")


for fn in (f1_renewal_booked_on_offer_day, f2_nominal_injury_reserve, f3_new_cars, f4_renewal_changes_on_offer_day,
           f5_occasional_youthful, f6_office_from_later_injury, f7_total_loss_first_notice, f8_split_settlement_authority,
           f9_capital, f10_lae, f11_lease_returns, f12_total_loss_rental, f13_late_roadside, f14_january_ibnr,
           f15_pif_late_days, f16_lease_buyouts, f17_loan_terms, f18_telematics_trips, f19_prior_carrier_label,
           f21_transfer_notice):
    fn()
```

On `main` at `30514bc` the script prints, for the default book:

```text
1. offers with a renewal bill or booking before the renewal date, by outcome: {'Canceled Before Renewal': '0/1500', 'Company Non-Renewal': '0/535', 'Insured Did Not Renew': '0/11249', 'Pending': '0/3902', 'Renewed': '150603/150639'}
   renewal rows booked by each year end for terms starting after it: [(2022, 3001), (2023, 2858), (2024, 3098), (2025, 3276)] | renewal premium processed Dec 2025 $4,097,705, Dec 2026 $104,436
2. at-fault bodily injury features with an initial reserve <= $3,500: 1997, ever paid 0; above $3,500: 2408, ever paid 1857
3. cars bought while insured 2022+: 37,806, new (odometer <= 150) 1.7%; Q4 purchases of the next model year 0 of 9,641; in force 2024-07-01: MY2024 0.4%, MY2023 2.2%, MY2017 7.9%
4. unrevised renewals rated on the offer day: 141711 of 141711; written premium other than offered: 16197 (median gap $75.97)
5. offers on expiring terms surcharged for an occasional youthful driver, nobody under 25 at the renewal date: 341; taken as offered: 270, offer / written premium 1.184
6. injury-unit claims whose first injury feature opened more than 30 days after the report: 151 of 4,575; assignments to injury-unit adjusters dated before the claim's first injury feature: 707
7. settled total losses: 3,870; initial reserve equal to the settlement 471; settled the day the feature opened 131; initial reserves not a multiple of $50 1064
8. same-day settlements split across payees above the approver's authority: 67; largest excess $15,183.85
9. trailing-12-month net written premium / surplus, peak and months above 3x: {1: '12.6x, 49/49', 2: '3.2x, 5/49', 3: '2.4x, 0/49'} | lowest month-end surplus: {1: '$1.09m', 2: '$7.40m', 3: '$1.01m'}
10. loss adjustment expense / earned premium by year: {'2022': '3.9%', '2023': '5.0%', '2024': '4.6%', '2025': '3.6%', '2026': '3.6%'}
11. replacements of handed-back leases: 695; leased 1.2%, new 2.0%
12. total-loss rentals paid for more than 10 days beyond settlement: 257 of 1,203
13. roadside calls reported more than 30 days later and paid to the tow vendor: 95; longest lag 296 days
14. bulk reserve change in January: {'2024-01': '$34,490', '2025-01': '$-171,201', '2026-01': '$-92,859'} | a priori loss ratio, injury, Dec->Jan: {'2025-01': '0.797->0.745', '2026-01': '0.727->0.708'}
15. paid-in-full bills by days late 1-7: {1.0: 1498, 2.0: 1177, 3.0: 967, 4.0: 758, 5.0: 653, 6.0: 2668, 7.0: 98}
16. bought-out leases still Leased after the policy ended: 28
17. 72-84 month loans on cars 12+ years old: 196; loans under $3,000: 58; mean term new / 10+ years: 70.3 / 69.2 months
18. telematics: corr(log trip length, log annual miles) 0.06; periods above 10 trips a day 1,885; 99th percentile 12.9 trips a day
19. 'Prior Carrier Report' incidents dated on or after the driver joined the policy: 41
21. renewals from 2022-03-21 (79 days in) written in another company: 4,572; with a notice of transfer 60+ days ahead: 0; offer lead 30-45 days
```

[tx_processed]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/30514bc0f7e79f3c424ee76e8de0245b27f9fbb2/autoins/tables.py#L793
[bill_issue]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/30514bc0f7e79f3c424ee76e8de0245b27f9fbb2/autoins/billing.py#L92
[renew_active]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/30514bc0f7e79f3c424ee76e8de0245b27f9fbb2/autoins/simulate.py#L405
[unpaid]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/30514bc0f7e79f3c424ee76e8de0245b27f9fbb2/autoins/truth.py#L1181-L1184
[nominal]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/30514bc0f7e79f3c424ee76e8de0245b27f9fbb2/autoins/claims.py#L466
[vage]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/30514bc0f7e79f3c424ee76e8de0245b27f9fbb2/autoins/population.py#L903-L913
[added]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/30514bc0f7e79f3c424ee76e8de0245b27f9fbb2/autoins/simulate.py#L2337
[plan_switch]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/30514bc0f7e79f3c424ee76e8de0245b27f9fbb2/autoins/simulate.py#L2624-L2635
[ded_up]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/30514bc0f7e79f3c424ee76e8de0245b27f9fbb2/autoins/simulate.py#L2471
[oy_copy]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/30514bc0f7e79f3c424ee76e8de0245b27f9fbb2/autoins/simulate.py#L1626
[rating_age]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/30514bc0f7e79f3c424ee76e8de0245b27f9fbb2/autoins/rating.py#L107
[rating_oy]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/30514bc0f7e79f3c424ee76e8de0245b27f9fbb2/autoins/rating.py#L156
[office]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/30514bc0f7e79f3c424ee76e8de0245b27f9fbb2/autoins/tables.py#L365-L370
[tl_cap]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/30514bc0f7e79f3c424ee76e8de0245b27f9fbb2/autoins/truth.py#L1062
[tl_cap2]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/30514bc0f7e79f3c424ee76e8de0245b27f9fbb2/autoins/truth.py#L1298
[settle_day]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/30514bc0f7e79f3c424ee76e8de0245b27f9fbb2/autoins/claims.py#L687-L690
[authority]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/30514bc0f7e79f3c424ee76e8de0245b27f9fbb2/autoins/payments.py#L189
[surplus]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/30514bc0f7e79f3c424ee76e8de0245b27f9fbb2/autoins/ledger.py#L292
[lae]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/30514bc0f7e79f3c424ee76e8de0245b27f9fbb2/autoins/ledger.py#L262-L268
[genexp]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/30514bc0f7e79f3c424ee76e8de0245b27f9fbb2/autoins/ledger.py#L146
[replace]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/30514bc0f7e79f3c424ee76e8de0245b27f9fbb2/autoins/simulate.py#L2655-L2658
[rental]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/30514bc0f7e79f3c424ee76e8de0245b27f9fbb2/autoins/truth.py#L1129-L1132
[roadside]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/30514bc0f7e79f3c424ee76e8de0245b27f9fbb2/autoins/payments.py#L74
[capecod]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/30514bc0f7e79f3c424ee76e8de0245b27f9fbb2/autoins/reserving.py#L318-L325
[pif_late]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/30514bc0f7e79f3c424ee76e8de0245b27f9fbb2/autoins/billing.py#L229
[buyout_test]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/30514bc0f7e79f3c424ee76e8de0245b27f9fbb2/autoins/simulate.py#L2450-L2460
[loan_term]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/30514bc0f7e79f3c424ee76e8de0245b27f9fbb2/autoins/population.py#L720-L724
[trips]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/30514bc0f7e79f3c424ee76e8de0245b27f9fbb2/autoins/telematics.py#L85-L88
[review]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/30514bc0f7e79f3c424ee76e8de0245b27f9fbb2/autoins/simulate.py#L2580-L2614
[prior_acc]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/30514bc0f7e79f3c424ee76e8de0245b27f9fbb2/autoins/population.py#L575-L586
