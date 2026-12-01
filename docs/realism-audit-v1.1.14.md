# Chicago auto insurance dataset realism audit

**Coding-agent handoff · December 1, 2026 · v1.1.14 · commit `80003e59d8cd61fd214610d4d660b68a3dcfa4d7`**

The book is in good shape. All five findings of the `v1.1.13` audit are fixed, the published files rebuild byte for byte, and I found nothing that breaks a ledger, exposure, billing or reserving tie-out, so this audit has **no High finding**. What remains falls in three groups: one more case of the policy system knowing something before the claim system does (a destroyed car taken off the policy before the crash is reported), a few calibration gaps a practitioner would notice at a glance (annual mileage at about half of real levels, everyone licensed as a teenager), and operational details real carriers handle differently (Illinois sales tax on total losses, bills and refund checks for cents, same-day payment order, large checks left uncashed for years). The second half answers a separate question: which of the documented limitations can be implemented. Most can, and nine of them at low cost. [Audited source][src] · [Data release][release] · [Previous audit][prior]

## Contents

1. [What the latest fixes achieved](#what-the-latest-fixes-achieved)
2. [Where the book resembles real data](#where-the-book-resembles-real-data)
3. Findings
   - [1 · Medium · A destroyed car leaves the policy before the company has first notice of the crash](#1--medium--a-destroyed-car-leaves-the-policy-before-the-company-has-first-notice-of-the-crash)
   - [2 · Medium · Cars are driven about half as far as real ones](#2--medium--cars-are-driven-about-half-as-far-as-real-ones)
   - [3 · Medium · Total-loss settlements never add Illinois sales tax and title fees](#3--medium--total-loss-settlements-never-add-illinois-sales-tax-and-title-fees)
   - [4 · Medium · Bills and refund checks for cents](#4--medium--bills-and-refund-checks-for-cents)
   - [5 · Lower · Same-day payments are numbered by amount, so a partial payment follows the final one](#5--lower--same-day-payments-are-numbered-by-amount-so-a-partial-payment-follows-the-final-one)
   - [6 · Lower · Checks of any size go uncashed for years and are never stale-dated](#6--lower--checks-of-any-size-go-uncashed-for-years-and-are-never-stale-dated)
   - [7 · Lower · Everyone was licensed as a teenager](#7--lower--everyone-was-licensed-as-a-teenager)
   - [8 · Small items](#8--small-items)
4. [Which documented limitations can be implemented](#which-documented-limitations-can-be-implemented)
   - [How much each item changes the dataset's size](#how-much-each-item-changes-the-datasets-size)
5. [Reproduction](#reproduction)

## What the latest fixes achieved

`main`, the `v1.1.14` tag and `latest` all point to `80003e5`. The release's CSV archives match `SHA256SUMS.txt`. With Python `3.13.18`, NumPy `2.5.3` and pandas `3.0.5` I regenerated two full books (January 1, 2022 to December 31, 2026). All 34 operational and nine answer-key CSVs of the default seed match the published `v1.1.14` files byte for byte. The test suite ran 106 tests: 105 passed and one was skipped (it needs `pyarrow`).

| Measure | Default seed 20250101 | Seed 101 |
|---|---:|---:|
| Policies | 43,368 | 43,368 |
| Content hash | `e93b8a9a87f74f35` | `f2c09d2eab349c39` |
| Earned car-years | 175,457 | 174,261 |
| Earned premium | \$213.41m | \$208.58m |
| Claims / coverage features | 23,102 / 40,310 | 22,406 / 38,787 |
| Net incurred loss ratio, excluding LAE | 69.3% | 68.6% |
| Policies lost per year: terms with a claim / without | 26.4% / 17.4% | 26.9% / 17.6% |
| Repository validator | 220 / 220 passed | 220 / 220 passed |

I reran the `v1.1.13` audit's five queries on both books:

| `v1.1.13` finding | Default (was → now) | Seed 101 (was → now) |
|---|---|---|
| 1 · Voided telematics renewals billed without their discount | 3 → 0 | 5 → 0 |
| 2 · Kept wrecks reported before the renewal date, adjusted only at inception | 26 → 0 | 39 → 0 |
| 3 · Fatality payments to the deceased person instead of the estate | 8 → 0 (all 15 to an estate, none by EFT) | 9 → 0 |
| 4 · First-day rows of an enrolled term outside the telematics program | 4 → 0 | 1 → 0 |
| 5 · Duplicate cancellation confirmations / suppressed change confirmations | 16 → 0 / 12 → 2 | 9 → 0 / 15 → 1 |

Two sub-counts of the old telematics query still return two rows each in the default book (scores with no term, opt-ins with a lost car). I traced the two unapplied scores: both belong to cars removed as `Destroyed or Stolen`, where the company is taken to know the car is gone the day after the loss, so the blank term follows the documented rule. That rule is the subject of Finding 1.

## Where the book resembles real data

Rerunning `scripts/compare_real_data.py` and `scripts/reserve_diagnostics.py` on the default build gives the same picture as before:

- **Risk relationships.** Urban claim frequency is 1.12 times the book mean (1.14 in the real portfolio). Drivers licensed under five years run at 1.35 times average frequency (1.37 real). A term with a claim ends the policy 1.52 times as often as one without (1.45 real). Premium ranks held-out claims with a Gini of 0.185, against 0.226 for the true expected loss.
- **Illinois and national levels.** Liability, collision and comprehensive premiums per insured car-year stand at 1.01 to 1.08, 0.82 to 0.90 and 0.87 to 0.98 times the Illinois averages over 2022 to 2024. Paid frequency against the national table is 1.00 to 1.08 for bodily injury (2023 and 2024), 1.07 to 1.12 for property damage, 1.23 to 1.40 for collision and 1.14 to 1.24 for comprehensive, as expected of an urban book.
- **Record-level integrity.** I swept the policy, vehicle, driver, claim, payment, reserve, billing, quote and telematics tables for structural defects and found none (for the general ledger I relied on the repository validator's tie-outs): VIN check digits and year codes, model years against purchase dates, term chains, loss dates inside exposure rows, coverage logic on features, payments within limits and authority, payees and vendor types, business-day rules for payments and bank drafts, non-payment notice timing, quote-to-policy agreement, and reserve balance arithmetic all hold in both books.
- **Known boundaries, unchanged.** The costliest 1% of claim-years carry 15.6% of claim cost (23.8% in the real portfolio; `v1.1.13` had 17.8%). A model on the shared factors scores a Gini of 0.108 (0.222 real). About 3.7 cars per 100 car-years are written off or destroyed, the consequence of the documented total-loss share. [Limitations][limits] · [Benchmarks][bench]

---

## 1 · Medium · A destroyed car leaves the policy before the company has first notice of the crash

Since `v1.1.10` a car lost in a claim is taken off the policy only once the claim is reported. The rule covers claims with a physical damage, rental or towing feature. A car wrecked in a crash whose claim has only liability or injury features (the car had no collision cover, or the insured did not claim it) is still treated as known the day after the loss: the customer "takes the car off". The policy system then books `Vehicle Removed (Destroyed or Stolen)`, re-rates the other cars, revises a pending renewal and mails confirmations, all before `claim.report_date`, which the dictionary defines as first notice of loss. [Knowledge rule][f1_code] · [`report_date`][dict_report] · [`removal_reason`][dict_removal]

| Destroyed cars with a claim on the loss day | Default | Seed 101 |
|---|---:|---:|
| All | 1,890 | 1,917 |
| Removal or cancellation booked before the claim's first notice | 278 | 319 |
| More than a week before | 68 | 71 |
| More than 30 days before | 24 | 34 |
| Longest gap, days | 514 | 777 |
| Of those booked first: insured at fault (`AF_MV`, `AF_SV`) | 168 | 187 |

None of the 278 and 319 claims has a first-party feature, which confirms the cause.

*Default trace, longest gap (`policy_id = 305903`).* Vehicle `968651` was destroyed in an at-fault multi-vehicle crash on February 14, 2025 (`claim_id = 228882`). Endorsement `3226954`, `Vehicle Removed (Destroyed or Stolen)`, was booked February 18, 2025. The claim's first notice is July 17, 2026, when its only feature, a bodily injury claim, was opened: 514 days after the company recorded that the car had been destroyed.

*Default trace, renewal effect (`policy_id = 237869`).* Vehicle `866657` (comprehensive only) was wrecked on July 16, 2025 (`claim_id = 210884`, `AF_MV`). The next day the sibling car was re-rated (`exposure_id = 5561523`, `rating_date = 2025-07-17`) and the pending renewal was revised and booked for one car (`transaction_id = 3321507`, \$296.24). Endorsement `3325728` followed on July 24. First notice of the claim is September 15, 2025. Telematics score `338667` (94, a 29% discount) was left without a term because the car had "left as the company knew it".

**Why it matters.** A student rebuilding the company's knowledge on March 1, 2025 finds a policy record that says a car was destroyed and no claim. Report-lag and IBNR exercises count these as claims reported up to two years late, although the company had been told of the loss. An insured at fault has a duty to report the accident, and an agent told that a car was destroyed in a crash files a loss notice.

**Fix and acceptance.** Choose one rule and apply it to every wreck:

- **(a) The customer's call is first notice.** When the insured takes a destroyed car off the policy, open the claim that day: `claim.report_date` is the removal's booking date, and the liability features open later when they are presented. This needs `report_date` to stop being `MIN(claim_feature.open_date)`, or a record-only feature that closes without payment. I recommend this for at-fault crashes.
- **(b) The company learns of the wreck at first notice.** Treat these cars as physical-damage write-offs already are: removed, backdated to the day after the loss, once the claim is reported, with the renewal handling of `_issued_before_known`.

Acceptance: for every `Destroyed or Stolen` removal with a claim on the loss day, the removal's `processed_date` is on or after `claim.report_date`, in both books. Add a paired test that moves one such claim's first notice from before to after a renewal date and checks that the earlier bill does not change. A related single case: the named insured killed in `claim_id = 145317` was removed and booked on August 18, 2022, one day before the claim's first notice.

---

## 2 · Medium · Cars are driven about half as far as real ones

Annual mileage is a rating variable, the telematics device measures it, and the answer key publishes its true value. All three sit far below real-world levels in both books.

| Measure | Default | Seed 101 |
|---|---:|---:|
| Reported `insured_vehicle.annual_mileage`, median / mean | 4,500 / 6,098 | 4,500 / 6,111 |
| True annual mileage (answer key), median / mean | 5,065 / 6,599 | 5,039 / 6,611 |
| Telematics miles annualized (periods of 90 days or more), median / mean | 5,100 / 6,560 | 5,029 / 6,564 |
| Cars reported at 7,500 miles or less | 75.2% | 75.3% |
| Cars reported at 12,000 miles or more | 11.1% | 11.2% |
| `Pleasure` cars (63% of the fleet), true mean | 4,010 | 3,994 |
| `Commute` cars (35%), true mean | 11,057 | 11,174 |

The Federal Highway Administration's Table VM-1 puts the average light-duty vehicle at 11,026 miles in 2023 and 10,812 in 2024. I have no Chicago-area figure; a dense metro area with transit runs below the national average, but not at half of it. Three in four cars here would qualify for a typical low-mileage discount.

**Cause.** `population.draw_mileage` builds true mileage as 5,200 miles plus the commute (one-way miles times 460), times a log-normal factor centered below one, times 0.85 in the city and an age factor of at most one. Only 41% of drivers commute by car, so most cars get little more than the 5,200-mile base. [`draw_commute` and `draw_mileage`][f2_code]

**Fix and acceptance.** Raise the non-commute base (about 8,000 to 8,500 miles would do it) and keep the spread, the city factor and the under-reporting. Claim frequency scales with mileage relative to a 10,000-mile reference (`MILEAGE_ELASTICITY`), so shift that reference with the base or retune the base rates, and refit the plan's mileage bands. Record the benchmark in `docs/benchmarks.md` as held out, with a band (I suggest a true mean of 9,000 to 11,500 miles). Acceptance: both books inside the band, and the frequency and loss-ratio calibration checks unchanged.

---

## 3 · Medium · Total-loss settlements never add Illinois sales tax and title fees

Illinois requires an insurer that settles a total loss in cash to reimburse the applicable sales tax and the title and transfer fees when the insured buys or leases a replacement within 30 days (215 ILCS 5/154.9; 50 Ill. Adm. Code 919.80). The generator knows when each replacement car arrives, but no settlement pays more than the car's value less the deductible.

| Settled total losses, salvage not retained | Default | Seed 101 |
|---|---:|---:|
| Features | 3,430 | 3,356 |
| Paid ÷ (`vehicle_value` − deductible), mean | 0.9997 | 0.9997 |
| Largest ratio | 1.0173 | 1.0074 |
| Paid 3% or more above value less deductible | 0 | 0 |
| A replacement car joined the policy within 30 days of the last settlement payment | 2,066 (60%) | 2,011 (60%) |

**Cause.** `claims._schedule` does create a "title, tax and fees" payment on 20% of total losses, 2% to 6% of the settlement, but takes it out of the settlement amount instead of adding it. The 514 default features with such a trailing payment total 0.9998 of value less deductible. The dictionary describes these as "a total-loss settlement later topped up with fees". [`TOTAL_LOSS_FEES_P`][f3_const] · [Fee carved from the settlement][f3_code]

**Size.** The default book paid \$33.5 million on these total losses. At an assumed 7% to 9% for tax and fees on the 60% replaced in time, the missing reimbursement is roughly \$1.5 to \$1.9 million, about 0.7 to 0.9 points of the five-year loss ratio. The rate is my assumption (the state rate is 6.25% and local taxes add to it).

**Fix and acceptance.** For a total loss whose replacement arrives within 30 days of the cash settlement, pay tax and fees on top of the settlement as a separate payment dated after the replacement's purchase, capped at the tax on the total-loss car's value (the regulation's cap). Leave the others at value less deductible. State the tax and fee rates as assumptions, and either retune collision and comprehensive severity or accept the shift in `docs/benchmarks.md`. Update the validator check "collision and comprehensive payments stay within the vehicle's value less the deductible" to allow the reimbursement. Acceptance: replaced-in-time total losses pay value less deductible plus tax and fees within the stated rates; all others pay value less deductible exactly.

---

## 4 · Medium · Bills and refund checks for cents

The premium ledger and the billing system have no minimum amount. A mid-term change near the end of a term, or between two similar cars, produces a pro rata premium of a few cents, which is billed on its own invoice with a 20-day due date, or refunded by check.

| Measure | Default | Seed 101 |
|---|---:|---:|
| Endorsements with premium under \$5 in absolute value (of about 61,000) | 3,114 | 3,331 |
| Under \$1 | 1,121 | 1,216 |
| Bills under \$5 | 1,229 | 1,293 |
| Bills under \$1 (and how many were paid) | 260 (254) | 278 (276) |
| Refund checks under \$5 | 1,077 | 1,144 |
| Refund checks under \$1 | 268 | 296 |

*Default traces.* Invoice `6626799` (`INV-22-000641290`, `policy_id = 246025`) bills **\$0.01** for endorsement `2599192`, a `Vehicle Replaced` 33 days before expiry. It was issued May 23, 2022, due June 12, and paid through the agency on June 7. Five bills in the default book are for one cent. Receipt `6502289` (`policy_id = 231553`) is a refund **check for \$0.33**, mailed January 13, 2022 for endorsement `2513267`.

A real carrier's manual carries a waiver rule: additional or return premium below a few dollars is not billed or refunded unless the insured asks. Billing systems also write off small balances instead of mailing a bill. I did not look up an Illinois-specific threshold, so the amount is a choice to make and mark ASSUMED.

**Cause.** `billing._schedule` bills or refunds on its own any endorsement that cannot be spread over remaining installments, whatever its size, and `tables._transactions` applies no minimum. [Billing schedule][f4_code]

**Fix and acceptance.** Apply the waiver in the premium ledger, so the ledger, bills, cash and general ledger stay tied: an endorsement whose pro rata premium is under the threshold is recorded with its change and a premium of zero. Refunds on cancellation stay owed, but balances under a minimum check amount go to a small-balance write-off account instead of a check. Acceptance: no bill and no refund check under the threshold in either book, and every existing ledger tie-out still passes.

---

## 5 · Lower · Same-day payments are numbered by amount, so a partial payment follows the final one

The dictionary says `payment_id` is numbered "within a day in the order the payments happened" and that a `Final Payment` "completes the settlement". When several loss payments on one feature fall on the same day, the generator numbers them by amount, smallest first. [`payment_id`][dict_payid] · [`transaction_type`][dict_txn]

| Measure | Default | Seed 101 |
|---|---:|---:|
| `Partial Payment` rows numbered after their feature's `Final Payment` (all on the same day) | 527 | 525 |
| Features affected | 519 | 522 |
| Of those rows, lienholder payoffs (of about 600 payoffs in all) | 272 | 299 |
| Feature-days on which one payee is paid twice or more | 456 | 412 |

*Default traces.* On collision feature `277840`, payment `422266` is a `Final Payment` of \$6,715.32 and payment `422269` a `Partial Payment` of \$8,114.55: two checks to the same insured on April 13, 2023. On medical payments feature `222326`, three transfers go to the same driver on September 27, 2021: partial \$191.51, final \$342.96, partial \$465.53. In the default book 500 closed features end on a `Partial Payment`.

**Cause.** `claims.in_order` sorts a feature's same-day legs by amount, after voids and reissues. On a financed total loss the owner's balance is the `Final Payment` and the lender's payoff a `Partial Payment` on the same day, so the larger payoff is numbered second. An interim payment that lands on the settlement day is a second payment to the same payee. [`in_order`][f5_code]

**Fix and acceptance.** Number same-day legs in settlement order (interim payments, lender payoff, owner's balance, fees), and merge same-day legs to the same payee into one payment. Acceptance: replaying a feature by `payment_id`, no `Partial Payment` follows its `Final Payment`; no feature pays one payee twice on a day except a void and its reissue; the `Final Payment` is the last non-supplemental payment of every closed feature.

---

## 6 · Lower · Checks of any size go uncashed for years and are never stale-dated

The dictionary notes that "a few checks to people are never cashed". The chance is a flat 0.4% for every check to an insured or a claimant, whatever its amount, and such a check stays `Outstanding` to the valuation date. [`payment_status`][dict_status]

| Checks to insureds and claimants, issued more than 180 days before the valuation date | Default | Seed 101 |
|---|---:|---:|
| Checks | 9,421 | 9,094 |
| Never cashed | 34 | 26 |
| Amount never cashed | \$193,208 | \$146,234 |
| Never cashed, \$5,000 or more | 10 | 9 |
| Largest | \$31,271.45 | \$19,525.14 |
| Oldest, days outstanding | 1,822 | 1,569 |
| Outstanding more than three years | 16 | 11 |

The uncashed share is the same in every size band of the default book (0.31% under \$100, 0.37% at \$5,000 and over). Payment `507370`, a \$31,271.45 collision settlement issued October 7, 2024, has been outstanding for 815 days. A \$24,733.78 check to an estate has been outstanding since March 13, 2023. The only voids in the data (62 and 60) cancel interim payments within about three weeks.

People do lose small checks. A five-figure settlement left uncashed is followed up, and a carrier's bank reconciliation stale-dates old checks (commonly at 180 days) and voids and reissues them. The outstanding-check list is one of the audit exercises the documentation recommends, and these rows dominate it.

**Illinois also sets a deadline.** Under the Revised Uniform Unclaimed Property Act the company must report what is still unclaimed and pay it to the State Treasurer, where the owner can find and claim it through the Treasurer's I-Cash site:

- An instrument on which a business is directly liable is presumed abandoned three years after it was issued (765 ILCS 1026/15-201(3)). The statute does not name claim checks; I read them as falling under this item, and the catch-all in item 15 is also three years.
- An insurer other than a life insurer files its report before November 1 each year, for the 12 months before July 1 (15-403(a)).
- The company mails the owner a notice between 60 days and a year before filing, when the value is \$50 or more (15-501(a)).
- It pays the property to the State Treasurer when it files (15-603(a)).

In this extract, every check issued by June 30, 2023 and never cashed should therefore have left the outstanding list by November 1, 2026: 12 checks (\$43,907) in the default book, six of them already due in the 2025 report, and 5 checks (\$47,112) in seed 101. None has. I read the statute on FindLaw (text current to January 1, 2025) because the General Assembly's site was unavailable, so confirm the dates against the official text before coding them. [765 ILCS 1026/15-201][il_up201] · [15-403][il_up403] · [15-501][il_up501] · [15-603][il_up603] · [I-Cash][icash]

**Cause.** `NEVER_CASHED_P = 0.004` is applied without regard to amount, and nothing voids a stale check. [Never-cashed draw][f6_code]

**Fix and acceptance.** Three steps:

1. Let the never-cashed chance fall steeply with the amount.
2. Stale-date what remains: after a stated period, a `Void` and a `Reissue`, most of which then clear.
3. Remit the rest to the state. A check still uncashed three years after issue gets a notice to the owner (a new `customer_contact` purpose for an insured; a claimant has no contact row today) 60 days to a year before the November 1 report, when it is \$50 or more. On the report date the check is voided and the same amount is paid to the Illinois State Treasurer, so the feature's paid loss does not change and the check is no longer outstanding.

Acceptance: no check above \$1,000 to a person is outstanding beyond the stale-date period; no check to a person issued by June 30 of year Y − 3 is `Outstanding` after November 1 of year Y; every remitted check of \$50 or more to an insured has its notice in the 60-day-to-one-year window; paid loss by feature and the ledger tie-outs are unchanged.

---

## 7 · Lower · Everyone was licensed as a teenager

| Measure | Default | Seed 101 |
|---|---:|---:|
| Drivers first licensed before 17 | 61.1% | 60.7% |
| Before 18 | 83.4% | 83.3% |
| At 21 or later | 1.8% | 1.6% |
| At 25 or later (of about 76,500 drivers) | 109 | 109 |
| Oldest age at first license | 34.9 | 32.5 |
| `inexperienced_operator = 'Y'` rows / with a rated driver of 25 or more | 9,129 / 97 | 8,572 / 46 |

The repository's own anchor disagrees with this. `config.TEEN_LICENCE_AGE_P` cites Federal Highway Administration Table DL-20: 26% of 16-year-olds, 44% of 17-year-olds and 60% of 18-year-olds hold a license. That table is applied only to teenagers who join during the simulation. Everyone else is licensed at 16 plus an exponential delay averaging 0.6 years for children and about one year for adults, which licenses six in ten before 17 and nobody after 35. In the comparison with the real portfolio, the synthetic rated driver has been licensed for a median of 34 years against 23. [Licensing age draw][f7_code] · [DL-20 anchor][f7_anchor]

**Why it matters.** Age and driving experience are almost the same variable here, so the inexperienced-operator surcharge is a teenager flag and cannot be separated from the class factor. A Chicago book also has adults who learn to drive late or arrive from abroad, a real and costly class that is absent.

**Fix and acceptance.** Draw the licensing age of the opening population from the DL-20 shares to age 20, and add an adult tail (an assumed share, higher in ZIP codes with more transit commuting). Keep the named insured licensed by inception. Acceptance: cumulative shares licensed at 16, 17 and 18 near 26%, 44% and 60%; at least 5% licensed at 21 or later; inexperienced rows include adult drivers; the rating plan refitted.

---

## 8 · Small items

Each is low in volume or rests on an assumption I could not benchmark. Counts are default / seed 101.

- **Claim payments of cents.** 28 / 19 features pay under \$10 in all, and 69 / 37 loss payments are under \$1. Collision feature `231736` pays a \$1.96 check and a \$196.43 appraisal fee; a glass shop receives \$0.77. The generator pays whatever exceeds the deductible. Real claims barely over a deductible are mostly not pursued.
- **Collision cover that cannot pay.** 105 / 131 exposure rows (37 / 34 cars) carry a \$2,000 collision deductible on a car worth \$2,000 or less, with a collision premium. The 2 / 1 collision features on such cars have no row in `claim_reserve_transaction` at all, although the dictionary says every feature opens with an `Initial Reserve`.
- **Open features with no reserve.** 48 / 42 features are `Open` at the valuation date with a loss reserve of zero: their `Final Payment` is made and the close follows days or weeks later. The dictionary says an open feature carries at least \$250 unless less is left under the limit. Close the feature with its final payment, or amend the dictionary. [`outstanding_reserve`][dict_reserve]
- **Deaths reach the policy system within days.** 90% of the 1,260 / 1,285 deaths are booked within seven days and 99% within 15. Insurers usually hear of a death weeks or months later, from the estate, returned mail or the renewal. The lag is the general endorsement lag; a longer one for deaths would be more plausible. Not benchmarked.
- **Bodily injury at the limit.** 37.4% / 36.8% of paid bodily injury claims on 25/50 policies pay exactly \$25,000, and 20.6% / 20.9% on 50/100 policies pay \$50,000. The median paid claim is \$18,250 against a mean of \$24,571, and lacerations settle near fractures (median \$34,000 and \$37,000). The shape is assumed, and `docs/real_data_comparison.md` already lists the tail check as open.
- **Documentation drift.** `docs/limitations.md` still quotes 17% for the costliest 1% of claim-years and a Gini of 0.106. The `v1.1.14` build gives 15.6% and 0.108, which the table in `docs/real_data_comparison.md` already shows.

---

## Which documented limitations can be implemented

`docs/limitations.md` lists what the dataset leaves out. I read each item against the generator's structure to judge whether it can be built, what it touches and what it buys. These are estimates from reading the modules, not from prototypes. Items about data errors (planted errors, edit errors, missing values, out-of-sequence bookings) are left out on purpose, as the goal excludes them.

**Effort.** *Small*: derived from state the generator already holds, or added after the simulation; existing tables do not change. *Medium*: changes the simulation loop, the rating plan or several modules; later random draws move, so every figure shifts a little and the calibration bands need a rerun. *Large*: a new lifecycle state or a schema-wide change.

### Tier A: high value for small effort

| Limitation | What to build | Touches | Effort |
|---|---|---|---|
| Claim handling history (reassignments, status changes) | A `claim_assignment` table (claim, employee, from, to) and a `claim_status_history` table. The desk roster with every hire and departure already exists, and status changes follow from open, close and reopen dates. | `payments.Roster`, `tables` | Small |
| Special investigations files | An `siu_referral` table: investigator (the two existing SIU employees, who today handle nothing), opened and closed dates, and an outcome (`No Fraud Found`, `Claim Denied`, `Claim Withdrawn`, `Settled for Less`). Tie denials and withdrawals to features that already close without payment. | `claims._claim_detail`, `tables` | Small |
| Roadside assistance | A `ROADSIDE` cause (breakdown, lockout, jump-start) paid under towing and labor to a towing vendor, with no vehicle damage. Brings towing frequency from 2.75 per 100 car-years to a real level. | `config.BASE_RATE`, `truth.simulate` | Small |
| License plates; mailing address | An Illinois-format plate on `insured_vehicle`; a mailing ZIP on `policy` that differs from the garaging ZIP for a small share (students away, second homes). | `identifiers`, `tables` | Small |
| Lienholder on the vehicle; amortized loan balance | Publish the lender as `insured_vehicle.lienholder_vendor_id` (it is drawn only at the total-loss payment today), and replace the assumed payoff share with a balance amortized from the purchase date. Real policy systems always record the loss payee. | `payments.details`, `claims._schedule`, `tables` | Small |
| Medical diagnosis codes | An ICD-10 code and a body part on injury features, drawn by `injury_type`. | `claims._injury_detail` | Small |
| The car is not taken off the road while repaired | Suppress a car's losses during its repair or rental days. | `truth.simulate` or `_simulate_rows` | Small |
| General ledger: expenses, premium tax, investment income, bulk reserve | Monthly accruals at assumed ratios, interest on cash, and an IBNR entry estimated each month from the company's own triangles as they stood (no hindsight). Turns the ledger into an income statement with a combined ratio. | `ledger.build` | Small to Medium |
| Reinsurance | One treaty computed from published tables: a catastrophe excess-of-loss layer, or a quota share. Ceded premium and recoveries are a function of claims already there. A per-risk excess layer would rarely attach, since the top limit is \$500,000. | `ledger`, a new `reinsurance_recovery` table | Small to Medium |

### Tier B: worthwhile, medium effort

| Limitation | What to build | Touches | Effort |
|---|---|---|---|
| Reinstatement after a lapse | After a non-payment cancellation, a share of customers pay within a window and are reinstated, with or without a gap in cover: a `Reinstatement` transaction, exposure rows that resume, a reinstatement fee and notices. This is one of the commonest patterns in real billing data and the most valuable item on the list. | `simulate.run` (a canceled policy is final today), `tables._transactions`, `billing`, contacts | Medium to Large |
| Score, payment plan and bundling fixed for life | Re-pull the insurance score at renewal with drift, let customers change payment plan at renewal, and gain or lose the multi-policy discount with homeownership. Needs the rated score on `exposure`. | `simulate`, `rating.codes`, `tables` | Medium |
| Nobody retires; students never start work | Life events that redeclare use and mileage: work starts when school ends, commuting stops at retirement. The machinery for a move's redeclaration (`_refresh_usage`, `mile_changes`) is in place. Pairs with Finding 2. | `simulate._schedule_events` | Medium |
| Settlements ignore comparative fault | Draw the fault share with the crash and scale liability payments by it; reduce subrogation by the insured's share. `insured_fault_pct` exists today but changes nothing. | `truth.simulate`, `claims._claim_detail`, severity retune | Medium |
| Deductible recovered by subrogation | When subrogation recovers, pay the insured their deductible pro rata, as Illinois requires: a payment to the insured and a gross recovery. | `claims._schedule`, `ledger` | Small to Medium |
| Mid-term coverage changes | A `Coverage Change` endorsement: add or drop collision, change a deductible or limits, add rental. Among the most frequent real endorsements; today every endorsement is a household change. | `simulate._schedule_events`, `tables._transactions` | Medium |
| Third-party claimants as people | A `claimant` table with an identifier that a small share of claimants share across claims, and the same for their attorneys and providers. Enables repeat-claimant analysis without planting fraud. | `payments.claimant_person`, `tables` | Medium |
| Excluded drivers | A driver status (`Rated`, `Excluded`), with excluded drivers left out of rating and their crashes denied. Illinois allows named-driver exclusions. | `population`, `rating`, `truth`, `claims` | Medium |
| Uninsured motorist property damage; loan or lease gap cover | Two coverage codes with premiums and claims. Gap cover needs the amortized loan balance from Tier A. | `config`, `rating`, `truth`, `schema` | Medium each |
| Agency terminations and producer departures | End dates on agencies and producers, books of business transferred, and a servicing-producer history for policies. | `population._agencies`, `tables._producers` | Medium |
| Quote revisions, declines | Several quotes per prospect (re-quotes with other limits or deductibles) and underwriting declines with a reason. | `quotes.build` | Medium |
| Trim, mileage and condition in a car's value | An odometer reading on the vehicle and a per-car factor on actual cash value, so two cars of one model year no longer settle for the same amount. | `truth.actual_cash_value`, `tables` | Small to Medium |
| The tier never changes; renewal decided once | Re-tier at renewal between the three companies; let the customer decide again on a revised offer. | `simulate._renewals` | Medium |
| The calibration gaps of section 3 | Tenure, payment plan and channel carry less risk than in the real book, and the largest claims are smaller. These are parameters (`STABILITY_ON`, `CHANNEL_FREQ`, the severity sigmas and the limit mix). The work is the retune, not the code. | `config` | Medium |

### Tier C: possible but structural

| Limitation | Why it is large |
|---|---|
| Claims from accidents before the warm-up year | Older injury claims still open on January 1, 2022 need terms and exposure rows that predate the extract, and the reference calendars start in 2021. The cheaper route is to publish prior-term stub rows only for policies with such a claim. Worth doing for reserving courses: it would fix 2022's bodily injury paid frequency (0.62 times national today) and the opening reserves. |
| Billing accounts that span several policies | Needs the household's other policies to exist; the multi-policy flag is only a discount today. |
| A journal entry for each transaction | A change of grain for the ledger (several million lines). The monthly summary already ties to every subledger. |
| Trip-level telematics | About 32 million trip rows for the default book. Summaries per car would give most of the teaching value: weekly ones are 5% of that row count and monthly ones 1%. |

### How much each item changes the dataset's size

The default book today, as CSV:

| | Tables | Rows | Columns | Size |
|---|---:|---:|---:|---:|
| Data release | 34 | 3,941,493 | 411 | 407.4 MB |
| Answer key | 9 | 888,234 | 49 | 37.0 MB |
| Both | 43 | 4,829,727 | 460 | 444.4 MB |

Three tables hold nearly two-thirds of the data release's bytes: `exposure` (103 MB, 47 columns), `billing_invoice` (101 MB) and `billing_receipt` (58 MB). A new column on any of them costs megabytes; new rows in the claim tables cost little. The published CSV zip is about 24% of the raw size, so divide the megabytes below by four for the download.

The figures are estimates for the default book. Where an item needs a rate the generator does not have yet, the rate is stated and is an assumption; the row counts scale with it. Row counts I could derive from the current data (claims, features, cancellations, drivers reaching an age) are derived from it. Each new table or column also adds a dictionary entry, and the answer key follows its parent table (`exposure_truth` with `exposure`, `claim_feature_truth` with `claim_feature`).

**Tier A**

| Item | New tables | Existing tables: columns | Existing tables: rows | Size |
|---|---|---|---|---:|
| Claim handling history | 2: `claim_assignment` about 23,800 rows (one per claim plus about 700 moves when the 10 adjusters who left handed over their files); `claim_status_history` about 81,100 rows (40,310 opens, 40,005 closes, 757 reopens) | none | none | +4.8 MB |
| Special investigations files | 1: `siu_referral`, 260 rows | none | none | under 0.1 MB |
| Roadside assistance, at an assumed 8 calls per 100 car-years with towing cover (84,914 car-years) | none | `cause_of_loss` +1 row | about 6,800 claims: `claim` +29%, `claim_feature` +17%, `claim_payment` +11%, `claim_reserve_transaction` +13%, `customer_contact` +4% if acknowledged like other claims; about +54,000 rows in all | +4.1 MB |
| License plates; mailing address | none | `insured_vehicle` +1, `policy` +1 | none | +1.2 MB |
| Lienholder on the vehicle; amortized loan | none | `insured_vehicle` +1 to +3 (lender, loan start, payoff date), filled on the 21% financed or leased | none | +0.9 MB |
| Medical diagnosis codes | optional `diagnosis_code` reference, 30 to 60 rows | `claim_feature` +2, filled on 5,575 injury features | none | +0.2 MB |
| Car off the road while repaired | none | none | about 70 fewer claims (0.3%) | −0.1 MB |
| Ledger: expenses, premium tax, investment income, bulk reserve | optional `ibnr_estimate`, about 1,500 rows (month, company, coverage) | none | `gl_account` +6 to +8 rows; `gl_journal` about +1,600 lines (+36%) | +0.3 MB |
| Reinsurance | 2 to 3: `reinsurance_treaty` (1 to 3 rows), ceded premium by month and company (183 rows), `reinsurance_recovery` (a catastrophe layer: under 20 rows; a quota share at payment grain: about 61,400 rows) | none | `gl_account` +3 to +4 rows; `gl_journal` +700 to +1,100 lines | +0.1 to +3 MB |
| **Tier A in all** | **+5 to +8** | **+5 to +7** | **+160,000 to +225,000 (3% to 5%)** | **+12 to +15 MB (3%)** |

**Tier B**

| Item | New tables | Existing tables: columns | Existing tables: rows | Size |
|---|---|---|---|---:|
| Reinstatement, at an assumed 30% of the 5,162 non-payment cancellations | none | `policy_term` +1 (reinstatement date) | Direct: about 1,550 each in `premium_transaction`, `billing_invoice`, `billing_receipt` and `customer_contact`, and about 2,600 in `exposure` where a gap in cover splits the rows. Indirect, and larger: the reinstated policies stay, adding 2,400 to 2,800 policy-years, so every term-driven table grows 2.3% to 2.8% (about 23,000 bills, 23,000 receipts, 11,000 exposure rows, 5,000 terms, 600 claims). About +90,000 to +105,000 rows in all. | +10 to +12 MB |
| Score, payment plan and bundling over time | none | `policy_term` +3 (score, plan, multi-policy as rated each term), or `exposure` +1 | none directly; plan changes move bill counts by about 1% either way | +4.1 MB (or +1.8 MB on `exposure`) |
| Retirement and first jobs: about 1,900 commuters turn 65 and about 860 children start commuting | none | none | none if declared at the next renewal (recommended). If booked mid-term: about 2,800 endorsements, 4,700 exposure rows, 2,800 contacts, 1,000 bills or refunds | 0, or +1.8 MB |
| Comparative fault | none | `claim_feature` +0 to +1 | none; amounts change | +0.1 MB |
| Deductible recovered by subrogation | none | none; one new payment type value | `claim_payment` +1,286 (+2.1%), one per subrogated collision feature | +0.2 MB |
| Mid-term coverage changes, at an assumed 4% of policy-years | none | none; one new change reason | about 4,100 endorsements: `premium_transaction` +1.5%, `exposure` +6,900 (+1.5%), `customer_contact` +4,100, about 2,800 bills, refunds and receipts; about +25,000 rows in all | +2.8 MB |
| Third-party claimants as people | 1: `claimant`, about 4,750 rows for injury claimants, about 11,900 with the owners of damaged property | `claim_feature` +1 to +3 (claimant, attorney, treating provider) | none | +0.5 to +1.0 MB |
| Excluded drivers, at an assumed 2% of policies | none | `driver` +1 (status) | `driver` about +870 (+1.1%), `driver_incident` about +450, a few dozen denied claims | +0.7 MB |
| Uninsured motorist property damage; gap cover | none | `coverage` +2 rows; `exposure` +4, `exposure_truth` +2, `insured_vehicle` +2 | about 140 features (90 and 50) and their payments and reserves | +9.5 MB, nearly all of it the columns on `exposure` |
| Agency terminations, producer departures | 1: `policy_producer_history`, about 32,000 rows (28,461 first assignments plus about 3,500 transfers at an assumed 5% of producers leaving a year), or 3,500 rows if only transfers are kept | `agency` +1, `producer` +1 | none | +1.3 MB (or +0.2 MB) |
| Quote revisions and declines, at an assumed 25% of prospects re-quoted once and 5% twice | none | `quote` +3 (prospect or version, status, decline reason) | `quote` about +41,600 (+35%) | +6.1 MB |
| Trim, odometer and condition | none | `insured_vehicle` +2; optionally `exposure` +1 and `claim` +1 (odometer at each rating and at the loss) | none | +0.9 to +4.2 MB |
| Tier changes at renewal | none | `policy_term` +1 (company) | none | +0.4 MB |
| Calibration of section 3 | none | none | claim counts move 1% to 2% either way | about 0 |
| **Tier B in all** | **+2** | **+20 to +27** | **+170,000 to +230,000 (3.5% to 5%)** | **+33 to +44 MB (7% to 10%)** |

**Tier C**

| Item | New tables | Existing tables: columns | Existing tables: rows | Size |
|---|---|---|---|---:|
| Claims from before the warm-up year | none | none | Small. At any date about 260 to 310 open features on 220 to 260 claims come from a loss before the policy's current term (mostly bodily injury). That gives about +250 claims, +300 features, +900 payments, +2,500 reserve changes and +500 stub term and exposure rows. Including the run-off of former customers raises it to about 375 claims and adds policy, driver and vehicle stubs. | +0.5 to +1 MB |
| Billing accounts across policies | 1: `billing_account`, up to 43,368 rows; a stub table for the other policies (18,481 households have one) | `policy`, `billing_invoice`, `billing_receipt` +1 each (account) | Identifier only: none. With the other policies' bills: about +380,000 bills and +385,000 receipts (+43%) | +15 MB, or +85 MB with the bills |
| A journal entry per transaction | none | `gl_journal` +1 to +2 (source key) | `gl_journal` from 4,416 lines to about 3.2 to 3.4 million: two to four lines for each of 267,414 premium transactions, 896,123 receipts, 61,434 claim payments and 104,546 reserve changes | +320 to +340 MB (+80% of the data release) |
| Trip-level telematics | 1: `telematics_trip`, 32.3 million rows. Alternatives: daily 11.8 million, weekly 1.69 million, monthly 388,000 | none | none | 2.6 GB as trips (six times today's release); weekly +118 MB; monthly +27 MB |

**Taken together.** Tiers A and B add about 7 to 10 tables, 25 to 34 columns on existing tables and 330,000 to 455,000 rows (7% to 9%), for about +45 to +60 MB of CSV (10% to 13%). That leaves the release near 500 MB raw, and its two CSV zips at about 125 MB together (110 MB today). The size risk is all in Tier C: a journal entry per transaction nearly doubles the release, and trip-level telematics multiplies it by six. Two cheaper choices keep most of the realism: columns that change once a term belong on `policy_term` (196,682 rows), not `exposure` (447,737 rows of 230 bytes), and telematics detail is best published as monthly summaries.

### Leave out

Named competitors and marketing spend (nothing else would depend on them), the 60-day non-renewal route (rare by design), and rebuilding of salvage cars.

### Suggested order

1. The findings above, since they change published amounts and dates.
2. Tier A in one release: none of it moves an existing figure if each feature draws from its own named random stream (`refdata.stream(cfg.seed, "<name>")`, as the generator already does for telematics and convictions).
3. Reinstatements, then the time-varying household items (score, payment plan, retirement and first jobs) together, since each moves every later draw and needs the five-seed calibration rerun once.
4. Comparative fault with the subrogated deductible, and mid-term coverage changes.
5. The pre-warm-up claims, if reserving exercises are a priority.

As with earlier releases, each new table or column needs its dictionary entry, a `validate.py` check and a unit test, and `docs/limitations.md` should lose the line it implements.

---

## Reproduction

Run from a clean checkout with the pinned dependencies. I ran every query below against SQLite databases loaded from the CSV files of both books (the default book's CSVs are the published `v1.1.14` files; dates are ISO text). The answer-key SQLite archive of the release holds the same tables. [Release downloads][release] · [Pinned dependencies][requirements]

```bash
git fetch origin main
git switch --detach 80003e59d8cd61fd214610d4d660b68a3dcfa4d7
python -W default -m unittest discover -s tests
for seed in 20250101 101; do
  python generate.py --seed "$seed" --out "work/audit-$seed"
  python validate.py --out "work/audit-$seed"
done
python scripts/compare_real_data.py --synthetic work/audit-20250101
python scripts/reserve_diagnostics.py work/audit-20250101
```

**1 · Destroyed cars removed before first notice (`1890, 278, 68, 24, 514, 168` default; `1917, 319, 71, 34, 777, 187` seed 101).**

```sql
WITH lost AS (
  SELECT v.insured_vehicle_id, v.policy_id, v.removed_date,
         c.claim_id, c.report_date, c.cause_of_loss
  FROM insured_vehicle AS v
  JOIN claim AS c ON c.insured_vehicle_id = v.insured_vehicle_id
                 AND DATE(c.loss_date, '+1 day') = v.removed_date
  WHERE v.removal_reason = 'Destroyed or Stolen'),
tx AS (
  SELECT l.*, MIN(pt.processed_date) AS booked
  FROM lost AS l
  JOIN premium_transaction AS pt ON pt.policy_id = l.policy_id
   AND pt.effective_date = l.removed_date
   AND ((pt.transaction_type = 'Endorsement' AND pt.change_reason LIKE '%Destroyed or Stolen%')
        OR pt.transaction_type = 'Cancellation')
  GROUP BY l.insured_vehicle_id, l.claim_id)
SELECT COUNT(*) AS destroyed_with_claim,
       SUM(booked < report_date) AS booked_before_first_notice,
       SUM(JULIANDAY(report_date) - JULIANDAY(booked) > 7) AS more_than_a_week_before,
       SUM(JULIANDAY(report_date) - JULIANDAY(booked) > 30) AS more_than_30_days_before,
       MAX(JULIANDAY(report_date) - JULIANDAY(booked)) AS max_days_before,
       SUM(booked < report_date AND cause_of_loss IN ('AF_MV', 'AF_SV')) AS at_fault_crashes
FROM tx;
```

**2 · Annual mileage (`6098, 6599, 0.752, 0.111, 6560` default; `6111, 6611, 0.753, 0.112, 6564` seed 101).**

```sql
SELECT ROUND(AVG(v.annual_mileage)) AS mean_reported,
       ROUND(AVG(k.true_annual_mileage)) AS mean_true,
       ROUND(AVG(v.annual_mileage <= 7500), 3) AS share_reported_7500_or_less,
       ROUND(AVG(v.annual_mileage >= 12000), 3) AS share_reported_12000_or_more,
       (SELECT ROUND(AVG(miles_driven * 365.25 / days_monitored))
        FROM telematics_score WHERE days_monitored >= 90) AS mean_telematics_annualized
FROM insured_vehicle AS v
JOIN insured_vehicle_truth AS k USING (insured_vehicle_id);
```

**3 · Total-loss settlements (`3430, 0.9997, 1.0173, 0, 2066` default; `3356, 0.9997, 1.0074, 0, 2011` seed 101).**

```sql
WITH paid AS (
  SELECT claim_feature_id, SUM(amount) AS paid, MAX(payment_date) AS last_payment
  FROM claim_payment WHERE payment_type = 'Loss' GROUP BY 1),
tl AS (
  SELECT f.claim_feature_id, c.insured_vehicle_id, p.last_payment,
         p.paid / (e.vehicle_value - CASE f.coverage_code
                     WHEN 'COLL' THEN e.collision_deductible
                     ELSE e.comprehensive_deductible END) AS ratio
  FROM claim_feature AS f
  JOIN claim AS c USING (claim_id)
  JOIN exposure AS e USING (exposure_id)
  JOIN paid AS p USING (claim_feature_id)
  WHERE f.total_loss = 'Y' AND f.owner_retained_salvage = 'N'
    AND f.feature_status = 'Closed' AND p.paid > 0)
SELECT COUNT(*) AS settled_total_losses,
       ROUND(AVG(ratio), 4) AS mean_paid_to_value_less_deductible,
       ROUND(MAX(ratio), 4) AS max_ratio,
       SUM(ratio > 1.03) AS paid_3pct_or_more_above,
       SUM(EXISTS (SELECT 1 FROM insured_vehicle AS r
                   WHERE r.replaces_insured_vehicle_id = tl.insured_vehicle_id
                     AND r.added_date <= DATE(tl.last_payment, '+30 days')))
         AS replaced_within_30_days_of_settlement
FROM tl;
```

**4 · Bills and refunds for cents (`3114, 1121, 1229, 260, 254, 1077, 268` default; `3331, 1216, 1293, 278, 276, 1144, 296` seed 101).**

```sql
SELECT
  (SELECT COUNT(*) FROM premium_transaction
    WHERE transaction_type = 'Endorsement' AND ABS(written_premium) < 5) AS endorsements_under_5,
  (SELECT COUNT(*) FROM premium_transaction
    WHERE transaction_type = 'Endorsement' AND ABS(written_premium) < 1) AS endorsements_under_1,
  (SELECT COUNT(*) FROM billing_invoice WHERE amount_due < 5) AS bills_under_5,
  (SELECT COUNT(*) FROM billing_invoice WHERE amount_due < 1) AS bills_under_1,
  (SELECT COUNT(*) FROM billing_invoice
    WHERE amount_due < 1 AND invoice_status = 'Paid') AS bills_under_1_paid,
  (SELECT COUNT(*) FROM billing_receipt
    WHERE receipt_type = 'Refund' AND amount > -5) AS refund_checks_under_5,
  (SELECT COUNT(*) FROM billing_receipt
    WHERE receipt_type = 'Refund' AND amount > -1) AS refund_checks_under_1;
```

**5 · Payment order (`527, 519, 527, 272` and `456` default; `525, 522, 525, 299` and `412` seed 101).**

```sql
WITH fin AS (
  SELECT claim_feature_id, payment_id AS final_id, payment_date AS final_date
  FROM claim_payment
  WHERE payment_type = 'Loss' AND transaction_type = 'Final Payment')
SELECT COUNT(*) AS partial_rows_numbered_after_the_final,
       COUNT(DISTINCT p.claim_feature_id) AS features,
       SUM(p.payment_date = fin.final_date) AS on_the_final_payments_day,
       SUM(p.payee_type = 'Lienholder') AS lienholder_payoffs
FROM claim_payment AS p
JOIN fin USING (claim_feature_id)
WHERE p.payment_type = 'Loss' AND p.transaction_type = 'Partial Payment'
  AND p.payment_id > fin.final_id;

SELECT COUNT(*) AS same_payee_paid_twice_or_more_in_a_day FROM (
  SELECT claim_feature_id, payment_date, payee_name
  FROM claim_payment
  WHERE payment_type = 'Loss'
    AND transaction_type IN ('Partial Payment', 'Final Payment', 'Supplemental Payment')
  GROUP BY 1, 2, 3 HAVING COUNT(*) > 1);
```

**6 · Uncashed checks (`9421, 34, 193208, 10, 31271.45, 1822, 16` default; `9094, 26, 146234, 9, 19525.14, 1569, 11` seed 101).**

```sql
SELECT COUNT(*) AS checks_to_people_over_180_days_old,
       SUM(payment_status = 'Outstanding') AS never_cashed,
       ROUND(SUM(CASE WHEN payment_status = 'Outstanding' THEN amount END)) AS amount_never_cashed,
       SUM(payment_status = 'Outstanding' AND amount >= 5000) AS never_cashed_5000_or_more,
       MAX(CASE WHEN payment_status = 'Outstanding' THEN amount END) AS largest,
       MAX(CASE WHEN payment_status = 'Outstanding'
                THEN JULIANDAY('2026-12-31') - JULIANDAY(payment_date) END) AS oldest_days,
       SUM(payment_status = 'Outstanding'
           AND JULIANDAY('2026-12-31') - JULIANDAY(payment_date) > 1095) AS over_three_years
FROM claim_payment
WHERE payment_method = 'Check' AND payee_type IN ('Insured', 'Claimant')
  AND payment_status != 'Voided'
  AND payment_date <= DATE('2026-12-31', '-180 days');
```

**7 · Licensing age (`0.611, 0.834, 0.0181, 109, 34.9` default; `0.607, 0.833, 0.0161, 109, 32.5` seed 101).**

```sql
WITH a AS (
  SELECT (JULIANDAY(date_first_licensed) - JULIANDAY(date_of_birth)) / 365.25 AS age FROM driver)
SELECT ROUND(AVG(age < 17), 3) AS licensed_before_17,
       ROUND(AVG(age < 18), 3) AS licensed_before_18,
       ROUND(AVG(age >= 21), 4) AS licensed_at_21_or_later,
       SUM(age >= 25) AS licensed_at_25_or_later,
       ROUND(MAX(age), 1) AS oldest
FROM a;
```

**8 · Small items (`28, 69, 105, 2, 48` default; `19, 37, 131, 1, 42` seed 101).**

```sql
SELECT
  (SELECT COUNT(*) FROM (SELECT claim_feature_id FROM claim_payment
                         WHERE payment_type = 'Loss' GROUP BY 1
                         HAVING SUM(amount) > 0 AND SUM(amount) < 10)) AS features_paid_under_10_in_all,
  (SELECT COUNT(*) FROM claim_payment
    WHERE payment_type = 'Loss' AND amount > 0 AND amount < 1) AS loss_payments_under_1,
  (SELECT COUNT(*) FROM exposure
    WHERE collision_deductible > 0 AND vehicle_value <= collision_deductible)
    AS collision_rows_deductible_at_or_above_value,
  (SELECT COUNT(*) FROM claim_feature
    WHERE claim_feature_id NOT IN (SELECT claim_feature_id FROM claim_reserve_transaction))
    AS features_without_a_reserve_row,
  (SELECT COUNT(*) FROM claim_feature AS f
    WHERE f.feature_status != 'Closed' AND 0 = (
      SELECT r.outstanding_reserve FROM claim_reserve_transaction AS r
      WHERE r.claim_feature_id = f.claim_feature_id AND r.reserve_type = 'Loss'
      ORDER BY r.reserve_transaction_id DESC LIMIT 1)) AS open_features_with_no_loss_reserve;
```

After the fixes, rerun both books and keep the ledger, exposure and prior-release regression checks. Generated IDs move when random draws change, so use the event sequences in the traces as fixtures, not the IDs.

External sources for the benchmarks: [FHWA Highway Statistics, Table VM-1][fhwa] (miles per light-duty vehicle) · [215 ILCS 5/154.9][il_154] and [50 Ill. Adm. Code 919.80][il_919] (total-loss tax and fees).

[src]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/tree/80003e59d8cd61fd214610d4d660b68a3dcfa4d7
[release]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/releases/tag/v1.1.14
[prior]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/80003e59d8cd61fd214610d4d660b68a3dcfa4d7/docs/realism-audit-v1.1.13.md
[limits]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/80003e59d8cd61fd214610d4d660b68a3dcfa4d7/docs/limitations.md
[bench]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/80003e59d8cd61fd214610d4d660b68a3dcfa4d7/docs/benchmarks.md
[requirements]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/80003e59d8cd61fd214610d4d660b68a3dcfa4d7/requirements.txt
[f1_code]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/80003e59d8cd61fd214610d4d660b68a3dcfa4d7/autoins/simulate.py#L780-L788
[dict_report]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/80003e59d8cd61fd214610d4d660b68a3dcfa4d7/site/dictionary/claims_finance.toml#L16
[dict_removal]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/80003e59d8cd61fd214610d4d660b68a3dcfa4d7/site/dictionary/vehicles_exposure.toml#L27
[f2_code]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/80003e59d8cd61fd214610d4d660b68a3dcfa4d7/autoins/population.py#L511-L530
[f3_const]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/80003e59d8cd61fd214610d4d660b68a3dcfa4d7/autoins/claims.py#L61
[f3_code]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/80003e59d8cd61fd214610d4d660b68a3dcfa4d7/autoins/claims.py#L603-L608
[f4_code]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/80003e59d8cd61fd214610d4d660b68a3dcfa4d7/autoins/billing.py#L91-L127
[dict_payid]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/80003e59d8cd61fd214610d4d660b68a3dcfa4d7/site/dictionary/claims_finance.toml#L56
[dict_txn]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/80003e59d8cd61fd214610d4d660b68a3dcfa4d7/site/dictionary/claims_finance.toml#L61
[f5_code]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/80003e59d8cd61fd214610d4d660b68a3dcfa4d7/autoins/claims.py#L532-L537
[dict_status]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/80003e59d8cd61fd214610d4d660b68a3dcfa4d7/site/dictionary/claims_finance.toml#L68
[f6_code]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/80003e59d8cd61fd214610d4d660b68a3dcfa4d7/autoins/payments.py#L75-L76
[f7_code]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/80003e59d8cd61fd214610d4d660b68a3dcfa4d7/autoins/population.py#L280-L281
[f7_anchor]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/80003e59d8cd61fd214610d4d660b68a3dcfa4d7/autoins/config.py#L158-L160
[dict_reserve]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/80003e59d8cd61fd214610d4d660b68a3dcfa4d7/site/dictionary/claims_finance.toml#L84
[fhwa]: https://www.fhwa.dot.gov/policyinformation/statistics/2023/vm1.cfm
[il_154]: https://ilga.gov/legislation/ilcs/documents/021500050K154.9.htm
[il_919]: https://www.law.cornell.edu/regulations/illinois/Ill-Admin-Code-tit-50-SS-919.80
[il_up201]: https://codes.findlaw.com/il/chapter-765-property/il-st-sect-765-1026-15-201/
[il_up403]: https://codes.findlaw.com/il/chapter-765-property/il-st-sect-765-1026-15-403/
[il_up501]: https://codes.findlaw.com/il/chapter-765-property/il-st-sect-765-1026-15-501/
[il_up603]: https://codes.findlaw.com/il/chapter-765-property/il-st-sect-765-1026-15-603/
[icash]: https://illinoistreasurer.gov/home/individuals/unclaimed-property/
