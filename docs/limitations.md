# Limitations of the dataset

This page collects, in one place, everything a user of the synthetic Chicago-area auto insurance data should
know about its limits: what it leaves out, where it differs from a real insurer's data, which assumptions
drive its results, how far its numbers can be trusted, and what it should and should not be used for. The
evidence behind each point is in the [README](../README.md) ("Assumptions and limits"), the
[comparison with a real portfolio](real_data_comparison.md), the output of `validate.py`, and the
assumptions in `autoins/config.py` and `autoins/telematics.py`, each marked ANCHORED (a published
figure), TUNED (set to hit an anchored target) or ASSUMED (judgment).

Figures are for the default run: seed 20250101, 43,368 policies, 1 January 2022 to 31 December 2026.

## In brief

The data is a realistic teaching dataset, checked for internal consistency: a regional insurer's Chicago-area auto
book with policies, drivers, vehicles, premiums, bills and cash, claims and their files, payments, reserves,
quotes, telematics, a general ledger and a small reinsurance program, calibrated to national frequency and severity, to the industry's loss
ratios and to Illinois' average premiums by coverage. Its people, policies and claims are simulated, and
most of its rating plan is fitted to claims simulated from the generator's own truth, so it is cleaner and
more predictable than real data. Compared with a real insurer's portfolio, its risk relationships and cost
distributions look realistic and claims cost it customers at a similar rate, but payment plan, tenure and channel carry less
risk than in the real book, its largest claims are smaller, and it has none of the errors and gaps of a real
extract. Use it to learn
methods, not to draw conclusions about real insurers, real people or real neighborhoods.

## 1. What is real and what is simulated

| Real | Simulated |
|---|---|
| ZIP codes, counties and Census demographics (ACS 2020-2024) | Every person, household, policy, premium, claim and payment |
| Chicago police crash and vehicle-theft counts behind the hazard indices, and by day behind the loss calendar | The insurer ("Lakefront"), its agencies, producers, offices, staff and vendors |
| The catastrophes: ten storms from NOAA's Storm Events Database, with their dates, places, perils and relative sizes | The claims and losses each storm causes |
| Vehicle makes, models and model years (EPA), and how common each is (Chicago crash records) | Which household owns which vehicle, its use, mileage and coverages |
| Name frequencies (Census 2010 surnames, Social Security first names) | Which name each driver has, and each household's race and ethnicity group |
| Calibration targets: national frequency and severity (Triple-I / ISO), US and Illinois loss ratios, Illinois' average premiums and physical damage take-up (NAIC), used-car prices (Manheim), the market's rate changes, published rates for moves, marriage, divorce, mortality, licensing, report lags | Everything those targets are applied to |

No record describes a real person, policy or claim. Identifiers are fictional and cannot be matched to
anything real: policy, claim, quote, invoice and check numbers follow this dataset's own formats; VINs carry
a valid check digit but begin with `0`, which no manufacturer uses; license numbers are masked and are not
computed as Illinois computes real ones; vendor and agency names are made up, and any resemblance to a real
business is accidental; vehicle symbols are this dataset's own scales.

## 2. What the dataset leaves out

| Not in the data | Why it matters | Where real insurers hold it |
|---|---|---|
| Claims from accidents before the terms in force on 1 January 2022 began (the part of those terms before that day is simulated, as a warm-up), and payments on them | Calendar-year paid and incurred figures for the whole company are a little low in 2022; bodily injury in 2022 is not held to the national benchmark | Claim systems |
| Claimants who are also the company's insureds; rings and staged accidents | Claimants are people (`claimant`), and about 1.5% are on a second claim, on another policy at least six months later; the two claims are unrelated, nobody is on more than two, and a claimant is never one of the company's insureds. A claimant's home ZIP is assumed to be that of the insured car of their first claim | Claim systems |
| Reinstatement after a gap in cover; billing accounts spanning several policies | About three in ten households canceled for non-payment pay what is past due within about 30 days and are reinstated with no lapse (`premium_transaction`: a `Cancellation`, then a `Reinstatement`). Nobody comes back after a gap in cover, a cancellation in a term's last weeks is never reinstated, and each term is billed on its own. A loss while the policy stands canceled is paid only once it is reinstated, but no statement of no loss is asked for: a household with such a loss is as likely to pay its way back as any other | Billing systems |
| Bills and receipts from before 2022, except for terms in the data | Receivables cannot be aged for the whole company before the start date | Billing systems |
| A journal entry for each transaction; bonds and stocks, federal income tax, dividends, a reserve for unpaid adjustment expenses | The general ledger is monthly totals. Its general expense ratio, investment yields, and the plan loss ratios and development pattern behind the bulk reserve are assumed. The claims department's salaries and benefits are booked by job title at assumed Chicago wages, benefits load and yearly pay levels, and expensed as paid: the cost of settling the claims open at a date is not reserved for. Capital contributions follow an assumed rule (a quarter end above 3.0 times surplus in net premium, brought back to 2.5). The books open without accrued expenses, taxes or a bulk reserve, so 2022 bears the reserve's build-up. The bulk reserve (`ibnr_estimate`) is a simple Bornhuetter-Ferguson estimate with no separate provision for a storm's late reports and no anticipated salvage or subrogation | General ledger and investment systems |
| New agency appointments; books moved between agencies; replacing producers who leave; agency statements netted from month to month | Agencies are terminated at an assumed 1.5% a year (`agency.termination_date`): from then on an agency writes no new business, but its book stays with it and renews, and no agency is appointed during the extract. Producers other than an agency's principal leave at an assumed 5% a year and their policies in force pass to colleagues (`producer.end_date`, `policy_producer_history`), but the principal never leaves, hiring is unrelated to departures (producers start at agencies at an assumed pace through the years, not to replace one who left), a book always moves on the day of the departure and stays within the agency, and commission follows the agency, not the producer; a statement with more return commission than commission is repaid by the agency. No agency earns a profit-sharing (contingent) commission, which many carriers pay on an agency's growth and loss ratio | Agency management systems |
| Plates that move with the owner; out-of-state registrations | Every car has an Illinois passenger plate of its own (`insured_vehicle.license_plate`), issued when it was bought; a plate is not carried over to a replacement car, as Illinois owners usually do | Claim and motor vehicle records |
| Planted errors, irregularities or fraud | Audit tests (duplicate payments, payments over authority, gaps in check numbers) all come back clean | Real data has them |
| Copies of notices sent to the agent of record | `customer_contact` holds the policyholder's contacts only; the copy of a notice of transfer that Illinois' filing checklist asks to go to the producer is not recorded | Policy and agency systems |
| Named competitors, advertising and marketing spend | Quotes and new business follow an assumed season and one market rate level; nothing explains them further | Marketing systems |
| Exclusions added or lifted mid-term; street addresses | About 2% of policies list an excluded household member (`driver.driver_status`), written with the policy (on the opening book, with the term in force on 1 January 2022, before it was rated) and kept for its life, with any prior carrier accidents dated before they were listed; a driver who joins later is always rated. A crash with an excluded driver at the wheel is denied at the desk and closed within weeks; a coverage dispute that runs on is not modeled. A policy has a mailing ZIP code (`policy.mailing_zip_code`, another ZIP than the garaging one for about 3%), but no street address | Policy systems |
| Custom equipment cover; owner-retained salvage under uninsured motorist property damage | Uninsured motorist property damage (`UMPD`) and loan/lease gap (`GAP`) are sold at assumed take-up rates; gap is a flat 6% load on the car's collision and comprehensive premiums and does not cover the deductible | Policy systems |
| Recovery reserves; proven fraud; secondary diagnoses, procedure codes and medical bills | No fraud is planted: a claim referred to the special investigations unit is generated like any other, and an investigation's outcome (`siu_referral`) is a label consistent with what the claim's features showed on the day the file closed (nothing later changes it), so nothing in the data predicts it. An injured person has one principal ICD-10-CM diagnosis and body part, from a short list; amounts follow `injury_type`, not the code | Claim systems; Medicare reporting |
| Adjuster notes; reassignments for workload, and transfers other than to the injury or total loss units | `claim_assignment` and `claim_status_history` record who held each claim and each feature's status changes. A file moves to another office only when an injury feature opens or the car is found a total loss (`Transferred`), and otherwise changes hands only when a desk falls vacant or is filled; the history stops at the claim's close | Claim systems |
| Quote revisions and declines in full | Quotes keep their versions and underwriting's declines, at assumed rates: three quotes in ten are revised, one change at a time, and about 4% are declined. An earlier version is priced from the last one with the plan's factors, not re-rated from the household, and the competitor's premium moves only with a change of limit, cars or drivers, by an assumed spread around the company's own move; deductibles and physical damage cover are never revised; declines are prospects of their own (underwriting reviews a prospect before a policy can be bound), drawn and rated as the other prospects are, and the driving record or the car behind a decline is not published. There is no referral queue and no quote still open at the valuation date; a renewal has one offer (`renewal_offer`) and at most one revision after a household change | Rating and policy systems |
| Trip-level telematics data | Only per-period summaries and scores; trip counts follow an assumed trip length that grows with the miles driven a day | Telematics vendors |
| The kind of roadside call; roadside membership plans | Towing and labor answers roadside calls (cause `ROADSIDE`, about 8 a year per 100 cars with the cover, assumed), but the kind of call (breakdown, flat tire, lockout, jump-start) is not recorded and every call is one payment within the $100 limit. Roadside notices are held at weekends like any other claim notice, so the dispatch window is counted in business days (an assumed day after the call, the second business day after it across a weekend or holiday); a call first reported later is taken as the insured's own tow and reimbursed to them | Claim and roadside vendor systems |
| Reinsurance in full | Two treaties with assumed terms (`reinsurance_treaty`): a 25% quota share on the non-standard company and a catastrophe excess of loss. Premium is ceded as earned (no unearned premium portfolio). There are no reinstatement premiums, sliding-scale or profit commissions, per-risk cover, named reinsurers or credit risk, and the program begins with the extract | Ceded statistical data |
| Edit errors, out-of-sequence bookings, missing values | See section 6 | Every production system |

## 3. Where it differs from a real insurer's data

`docs/real_data_comparison.md` compares the book with a real motor portfolio (Lledó and Pavía, Mendeley
Data 2024, CC BY 4.0; almost certainly a Spanish insurer, 2015 to 2018). The two markets, currencies and
products differ, so only shapes are compared, not levels. Where a fair comparison is possible the synthetic
data looks realistic: drivers under 25 claim 1.37 times the book average in the real data and 1.25 times
in the synthetic, newly licensed drivers 1.37 and 1.26 times, urban vehicles 1.14 and 1.11 times, and
claim costs and premiums spread alike. These differences remain:

1. **Tenure protects less.** Long-standing customers are safer than new ones, but less than in the real book
   (0.69 times the claim frequency after ten years in the real data, 0.85 in the synthetic, other things
   equal). Claims do cost customers as in the real book: a real contract with a claim is 1.45 times as
   likely to end as one without, a synthetic one 1.40 times, and 527 of 11,964 synthetic non-renewals are the
   company's decision.
2. **Payment plan carries less risk.** Real half-yearly payers claim 1.61 times as often as annual payers,
   other things equal; synthetic installment payers 1.10 times. The links from a household's stability to its
   payment plan and tenure were strengthened after the audit of v1.1.14; little moved, because the gap is
   structural: stability acts on at-fault crashes, and half of the claims with a cost are comprehensive losses
   or roadside calls that no household trait predicts.
3. **The largest claims are smaller.** The costliest 1% of claim-years make up 24% of real claim cost and
   19% of synthetic (it was 16% before roadside calls added many small claims). Of paid bodily injury claims on
   25/50 policies, about a third pay exactly the $25,000 limit: the severity shape is assumed. US policy limits explain part of this; the synthetic large-loss tail is not
   checked against US data (no US figure on comparable terms is published; see [benchmarks.md](benchmarks.md)).
4. **Channel makes less difference.** Real broker business runs 12% above average frequency and synthetic
   independent-agent business 1% above; with other things equal the two are alike (both 1.02 times).
5. **Shared factors carry less predictive signal.** A simple model on the factors both books record ranks
   held-out real claims better (Gini 0.22) than synthetic ones (0.074; 0.108 before roadside calls, which
   depend on the car's age alone, were counted as claims), because of points 1, 2 and 4 and
   because 30% of synthetic claims are comprehensive (glass, theft, weather), which the driver's
   characteristics barely predict.

The real portfolio has defects of its own (its claim counts do not change from one year to the next as
they should), so it cannot benchmark claim-count dispersion, claim persistence or the frequency level.
Those synthetic figures are plausible but unverified.

## 4. Assumptions that shape the results

**Geography and hazard**

- Chicago's crash data covers the city only. Suburban hazard is modeled from the city's income
  gradient at an assumed lower level, not observed.
- City crash rates vary about sevenfold across ZIP codes in police records; an exponent narrows that to a
  range typical of rating territories.
- Each ZIP has a random hazard component the territories cannot see.
- Catastrophes are ten real storms in the seven counties from NOAA's Storm Events Database (2023 to 2026:
  hail, flash floods and derechos). Their date, hours, place, peril and relative size are real; how likely a
  car near a storm's center is to be hit is assumed, and the claims and losses are simulated
  (`scripts/build_catastrophe_events.py`). No 2022 storm met the rule (the 13 June 2022 storm's wind reports
  in the seven counties fell short and NOAA records no property damage there). NOAA publishes with a lag of a
  few months, so the latest storms may be missing.

**Pricing**

- The plan's discounts and surcharges (multi-car, multi-policy, homeowner, paid in full, prior insurance,
  tenure, good student, married) are filed as round percentages typical of filed plans, not taken from any
  carrier's. Everything else is fitted to three years of claims simulated around the true expected losses,
  credibility-weighted with a bureau relativity (the truth off by a random 5%), then distorted on purpose
  (young drivers under-priced, mileage under-used). A real carrier's experience is older than the rates it
  sets, trended and developed with estimates, so this plan is still cleaner and more adequate than a real one.
- What the insurer cannot see is assumed: each household's stability (which lowers claims, raises retention
  and drives homeownership, bundling, prior insurance, the payment plan and tenure), a higher claim rate for
  new customers that fades over two or three years, and each channel's and agency's book quality. The
  new-customer effect is sized to a published gap between new and renewal loss ratios (13 points across 25
  books; Wu and Lin, CAS 2009); the rest is judgment.
- The rate schedule is stylized: +48% cumulative between April 2022 and March 2025, then a 2% cut in
  June 2026.
- The market is one number: a single rate level stands for every competitor (rising smoothly by the
  industry's published yearly changes), every quote's competitive position is spread around the gap
  between it and the company's own level, and shopping follows an assumed season and year. How strongly
  conversion and renewals respond to that gap is assumed.
- What a claim does to a renewal is assumed and sized to one real portfolio from another market: a claim
  since the last offer lowers the chance of renewing, an at-fault or second claim more. The underwriting
  rule for company non-renewals (a driver with two at-fault accidents, two major violations, or one of each, in
  three years; half of those flagged) is assumed. A policy in force five years or more by the renewal date is
  non-renewed only on a ground 215 ILCS 5/143.19.1 lists that the driver's record shows (a DUI or leaving-the-scene conviction, by its
  court date, in the 36 calendar months before the notice, a license under suspension or convictions for three
  moving violations in 12). The statute's three-violations ground is read as convictions in the 12 months, and the
  suspension as the driving-while-suspended violation's date. The statute's other route, non-renewal on other
  grounds with 60 days' notice, is not modeled: the company non-renews a five-year policy only on the listed
  grounds, and the record holds no other (misrepresentation, fraud, a car unfit to drive, a medical condition).
  The company decides a non-renewal on the offer day, 30 to 45 days ahead, so non-renewals of renewals due in
  early 2027, when Illinois' notice of non-renewal rises to 60 days (P.A. 104-0534), carry the old notice.
- Telematics discounts are not offset in the base rates, so later years run a little above the industry
  loss ratio path.
- Income stays fixed for a policy's life, and homeowner status changes only with a move. The rest of the account
  moves at assumed rates: the insurance score is ordered again about every other year and drifts around the
  household's own level, the payment plan changes at 2% to 3% of renewals, and other policies are bought and
  dropped (the multi-policy discount) at renewals and when a home is bought or sold. Coverage changes mid-term
  at an assumed 4 to 5 per 100 policy-years (`Coverage Change` endorsements) as well as at renewal.
- A renewal is decided on its offer date, and again on a revised offer when a household change re-rates it
  before it takes effect (the revised premium itself is not published: `renewal_premium` is the first offer's).
  Changes the customer makes at the renewal (plan, limits, cover, deductibles, declared use or mileage) are not
  offered back as a new quote: such a renewal is rated on the renewal date, with what the company knew that
  day, and its premium is not published as an offer. One taken as offered is written at `renewal_premium`.
- The insurance score and the company a renewal is written in are settled earlier, on a pre-renewal review 65 to
  79 days ahead (assumed: a two-week batch from 65 days, so that a letter mailed that day reaches the insured 60
  days ahead, as 215 ILCS 5/143.11b requires for a move between a group's companies). Its date is recorded only
  through the `Notice of Transfer` of a policy it moves; a review that moves nothing leaves no row. Reviews for
  renewals early in 2022 fell in late 2021, before the extract: 102 renewals written in another company in the
  default run, effective from January to mid-March 2022, have no notice of transfer in the data, as their offers
  have no contact either. A policy standing canceled for non-payment on its review day (reinstated later) is not
  reviewed and renews in its company.
- An offer is made from the policy as the company knew it that day, so a car written off before the offer but
  reported after it is still offered, and the revision on the report date drops it. When the report comes only
  after the renewal has taken effect, the renewal is written and billed with the car and re-rated back to its first
  day when the claim comes in; the exposure table then shows only the re-rated term (the term as written is in
  `policy_term.written_premium`, the first bill and the endorsement that adjusts it). Changes between the loss and
  a late report (a car added, say) are rated only once the report is in, so an offer made in between does not
  see them. A car its owner kept after a total loss is handled the same way: it loses its physical damage cover at
  the renewal only once the claim is reported (a report between the offer and the renewal date revises the
  renewal), and a renewal that took effect before then is adjusted back to its first day on the report
  (`Physical Damage Removed (Salvage Title)`). The adjustment keeps the driving record as known when
  the renewal was rated, so it changes only what the report concerns (the car, or its cover); a violation posted in
  between waits for the next renewal.
- A renewal's first bill is issued on the renewal date and due 10 days later (assumed). Real insurers often bill
  with the offer, to every customer offered. Here only renewals taken up have a term to bill, so the bill is dated
  when the term begins, at the premium rated last (a revised offer's, or one rated on the renewal date for the
  customer's own changes). Nothing of a renewal is billed or booked before it takes effect, and a renewal not
  taken leaves no trace in billing or the ledger.
- A policy whose last car was written off is cancelled from the day after the loss once the claim is reported. When
  the report comes only after the renewal date, the renewal was decided, issued and billed as the policy then stood,
  and is cancelled from its first day on the report (a term with no exposure rows that returns all it wrote). The
  customer's decision at the renewal date takes no account of the car being gone, which the customer knew: a
  household with no car would usually not pay a renewal, but the decision model has no such input. Such a renewal is
  written as offered (no coverage changes, its cars' telematics discounts kept), and a telematics enrollment runs on
  with it and ends on its cancellation date, the renewal's first day.

**Claims**

- Claims before the start date go back one warm-up year only: the part of each opening term before 1 January 2022
  is simulated, so the extract opens with the claims then open, and earlier terms' claims survive only as
  incidents on the drivers' records (see section 2). Opening case reserves are therefore low (older injury claims
  still open on 1 January 2022 are missing; what was later paid on the 2021 accidents ran 9% above the opening
  case reserves in the default run and 53% above on seed 101), and 2022's calendar-year paid losses and cash flow
  are flattered. A crash in the warm-up that wrote off the car is dropped with its liability claims, since the car
  is in the opening book.
- A crash can kill the insured at the wheel and the household's other listed drivers riding along (assumed rates
  sized on NHTSA's counts; how often each rides along is assumed). Children under 16 are not people the data
  follows: every claimant (`claimant`, a named person outside the policy) is 16 or older at their first loss here,
  so a child hurt in a crash is not among them, and none is ever shown killed; passengers from outside the household
  are claimants like anyone else outside the policy, and a household member riding along appears in the data only
  when killed (their lesser injuries are not claims of their own). A bodily injury claimant outside the insured car
  can be a fatality (coded from the damages, not from a modeled death, so no death date is shown): every payment to
  them goes to their estate, by check. A death claim is valued simply at the policy's limit. Deaths in crashes come
  on top of general mortality, which already includes road deaths (about 1% of deaths), a negligible overlap. The answer
  key's expected losses leave out the crash deaths' own claims (a small amount).
- A car in the shop for a paid collision or comprehensive repair (glass aside) has no crash or animal strike
  until the repair is done, about 12 days on average; it can still be hit where it stands, stolen or caught in
  a storm. Only repairs the company paid for count (not one paid by the other insurer or the owner), the
  repair days are not published, and the answer key's expected losses do not allow for them (about 0.3% of
  crashes).
- A car its owner keeps after a total loss has no further losses in that term (a salvage car may not be driven
  until rebuilt) and loses physical damage cover at the next renewal once the company knows of the loss; rebuilding
  it is not modeled. A kept wreck whose claim is not reported by the valuation date keeps its cover and has no
  further losses. The customer's own coverage changes at renewal never touch such a car.
- The insured's share of fault (`insured_fault_pct`) scales liability payments and caps subrogation, under
  Illinois' modified comparative negligence, and a collision deductible comes back pro rata with a subrogation
  recovery. The shape of the shares is assumed (most crashes are settled as one driver's fault), fault is shared
  between two parties only, the insured's own uninsured motorist claim is not reduced by their share, and nothing
  is deducted from a recovered deductible for collection costs.
- Report lags rest on one published study of one insurer (1996 to 2005); lags beyond a year are probably
  understated, so treat the late-reported (IBNR) tail as indicative.
- An injury claimant number is one person across the claim's coverages (the insured car's people first, bodily
  injury claimants after them), with one injury type and one diagnosis. A few people outside the policy turn up on a
  second claim (`claimant`, about 1.5% of the people in the traffic; never the owner of property hit in a
  single-vehicle crash), but the two claims are otherwise unrelated, and only the policy's own listed drivers are
  named (`claim_feature.injured_driver_id`). A household member riding along appears as a claimant only when killed.
- Injury type is drawn from the injury's damages, whatever the feature pays; whether a claim is closed without
  payment (denied, withdrawn) does not depend on how severe the injury is, so serious injuries close without payment
  as often as minor ones, beyond the claims never pursued (all alleged soft-tissue injuries). Real denials and
  withdrawals are probably concentrated in minor injuries; the data has no target for the gradient.
- Payment patterns, reserve review cycles and timing (rating lead times, driving-record posting lags, replacement
  delays, endorsement processing) are judgment calls. So are the newer ones, none anchored to a source: a total
  loss is valued 3 to 10 business days after its feature opens, and the claim moves to the total-loss unit that day
  (`claim_feature.total_loss_date`); a total-loss rental is paid for up to 5 days after the settlement; 65% of precautionary
  injury claims open on the formula reserve and are cut to the nominal one 30 to 90 days in (never while the
  claimant has an attorney); half of the pursued at-fault injury claims set up at first notice open on the nominal
  reserve and are raised 30 to 150 days in, or sooner: within 3 business days of an attorney's letter or a suit,
  and by the first payment; an underinsured motorist claim is opened weeks or months after the crash (a median of
  about two months, an eighth within a week), and the other driver's insurer tenders its limit once for the
  accident, between the first of its underinsured claims opening and the company's first payment on any of them
  (`claim_feature.other_insurer_payment_date`), the claims reserved within the policy's own limits until then; after a cancellation for non-payment the account is held for the 30-day
  reinstatement window before a final balance is billed; and about one new policy in twenty starts with a car
  bought new the day the policy was written. A total loss whose valuation leaves the reserve where it was writes no
  reserve transaction, so a valued total loss can show no review; its `total_loss_date` still shows the valuation.
  The answer key's expected rental cost on a total loss does not reflect the cap at the settlement plus 5 days, so
  rental runs a few percent below expected.
- Case reserves are capped so that paid plus reserve stays within each limit. Where an accident's
  injury claimants share a per-accident limit, the room is shared from what is known each day (payments to
  date and current estimates), rebalanced at the end of each business day with news
  (`autoins/claims.py`, `_share_accident_limit`). Estimates themselves are the generator's draws around the
  eventual outcome (log-normal error that shrinks as a claim matures), not an adjuster's reasoning from the
  file, so their errors are better behaved than real ones: `scripts/reserve_diagnostics.py` shows the
  runoff (docs/benchmarks.md). Before it is valued, a total loss is reserved at the company's estimate, the
  rated value on its exposure row less the deductible. The generator does not depreciate a car between rating
  and loss, so the true value is the same figure before rounding, and on a car at the $1,500 minimum value the
  two can match exactly: 1.4% of total losses open within $1 of their settlement (1.2% on seed 101).

**Operations**

- Loss days follow Chicago's daily crash and vehicle-theft counts: police reports for the city, not
  insurance claims for the metro area. The daily index ends on 30 September 2026; later days follow the
  average day-of-week and month pattern. Hold-over of weekend notices, the weekday mix of quotes and
  effective dates, and loss times for causes other than crashes and thefts are assumed. Losses from other
  causes follow monthly seasonality only, and nothing bunches at month or quarter ends.
- Billing is stylized: two monthly plans and paid in full, fixed fees, late payment and returned drafts at
  assumed rates that depend on household stability, balances after cancellation collected or written off at
  assumed rates. A cancellation for non-payment follows a billed, unpaid installment by three to four weeks
  and a notice of cancellation by at least ten days (215 ILCS 5/143.15); a missed bank draft is attempted
  and returned first.
  The simulation picks the installment a household will not pay when the term begins; when a later change
  leaves nothing on it, the household is recorded as canceling at its own request on that day instead (a
  handful of terms in a run) rather than having its cancellation moved later.
- Agencies are stylized: 120 independent and 14 exclusive, with assumed long-tailed sizes, commission
  schedules, hidden book quality and hold on customers, and names built from the area's surnames and towns
  (any resemblance to a real agency is accidental).
- The general ledger is a monthly summary built from the published tables, closed to surplus each 31 December,
  kept for each company on the terms written in it (`policy_term.company_id`). Its opening cash and surplus are
  assumed: half the annual premium then in force for Lakefront Preferred and Prairie Path Casualty, a full year's
  for Lakefront Mutual, the parent, which carries the other two at their surplus (the statutory equity method), so
  its surplus is the group's. General expenses, the claims department's pay, premium taxes, investment income, the
  bulk reserve, reinsurance and the parent's capital contributions follow stated rules (see the ledger row above),
  but there are no bonds or stocks, federal income tax or dividends, and there is still no reserve for unpaid
  adjustment expenses; acquisition costs are expensed as written, and fees are income when collected. One
  receivable account nets premium not yet collected against premium paid ahead and refunds on their way. The bulk
  reserve splits each premium transaction between the coverage groups from the exposure rows rated by the day it
  was booked, so the split never moves in a later extract. `exposure` keeps only the latest rating of a row,
  though: a renewal re-rated from its first day after a write-off reported later is split as the term it renewed
  rather than as issued (43 renewals in the default run), and an extract made before the re-rating split it as
  issued. The a priori loss ratio's 36-month window works at accident-year grain (a year three back counts for its
  share of months in the window, at its year's average), so a January change in the bulk reserve can differ from a
  strict monthly window's by some tens of thousands of dollars.
- The claims department is sized to the book's claims at assumed caseloads, but every one of the six claim offices
  keeps a supervisor and at least two adjusters, with two investigators and a manager besides, whatever the book's
  size. Six offices are more than a $35 to $57 million book needs, so adjustment expenses run 1 to 2 points of
  earned premium above the industry's (12.0% in 2022 falling to 9.3% in 2026 in the default run, against 8.7% to
  10.2% in 2022 to 2024). A small book (`--policies` well under the default) still staffs all six offices, so its
  adjustment expenses and the capital its companies need are not representative; `validate.py` warns on them.
- Claim payment detail is stylized: who is paid (shop, person, lienholder, other insurer), by check or
  electronically, how fast it clears, staffing, turnover and payment authority are assumed. A financed or
  leased car names its lienholder (`insured_vehicle.lienholder_vendor_id`) and carries a loan or lease with
  assumed terms (term, rate, loan-to-value; the answer key has them); a total loss pays the lender the
  amortized balance on the loss date. The vehicle table shows only each car's latest ownership, and a loan
  is recorded as paid off at the first renewal offered on or after its last installment (a renewal offered before
  it, even one that begins after it, still shows the loan), or when the car or the policy leaves before then. Lenders write no loan under an assumed $5,000 (the car
  is paid for in cash) and cap a loan's term by the car's age (assumed caps, from 84 months on a car under five
  years old to 36 from thirteen). A lease ends when it matures: the car is handed back and replaced, kept a few
  months on an extension, or bought (with cash or a new loan), in assumed shares; a household handing back a lease
  usually takes a new car, leased again about half the time (assumed, near S&P Global Mobility's pre-pandemic lease
  loyalty). A buyout is recorded at the first renewal offered on or after it, or when the car or the policy leaves
  before then (until then a car bought with cash can still show gap cover, though nothing is owed and gap pays
  nothing), and the answer key's `insured_vehicle_truth.lease_end` dates
  each end (a buyout loan replaces the lease's terms there, so only the latest contract's are kept). Vendors are
  fictional and their shares of the work are assumed. None of this changes an amount or a date.
- Injury settlements are rounded to negotiated-looking figures by an assumed rule.

**Policies and households**

- A death is on the policy's books within days (nine in ten within a week), as any change is. Insurers usually
  hear of a death weeks or months later, from the estate, returned mail or the renewal; a longer lag would need
  the renewal chronology to treat a death as it treats a write-off reported late.
- Mover, divorce, marriage, mortality, licensing and vehicle-ownership rates come from public data; how
  often households add or sell cars, how often a leaving driver takes a car, and the shapes by age are
  judgment calls.
- A driver's employment and commute are drawn when they join. As drivers age they start and stop work at the
  rates that keep an assumed share in work at each age (first jobs, retirement in the sixties), and the
  change is declared at the next renewal with the car's use and mileage; nobody changes jobs otherwise, and a
  commute changes only with a move.
- The underwriting company (tier) is set when a policy is written, on what was known on its quote day. On the
  pre-renewal review, 65 to 79 days before each renewal, the placement is reviewed by the same rules and about
  half the policies that qualify for another company move one step (an assumed share; about 3% of renewals), each
  with a `Notice of Transfer`; the policy keeps its number, where a real group would often rewrite it. For
  policies already renewing when the extract begins, the record when they were first written is not retained
  (driving records go back three years), so their company reflects their record as they entered the extract.
- The extract ends at the valuation date: renewals offered for January and February 2027 are pending and not
  yet billed, and quotes are only those for policies starting by 31 December 2026, so bills and quotes thin out
  over the last weeks of December 2026. Leave the last month out of time series.
- A change is booked when staff key it, a few days after it takes effect. One that takes effect by the valuation
  date but is keyed after it is on the policy records from its effective date (exposure rows, vehicles, drivers, as
  the household told the company), but not yet in `premium_transaction`, the ledger or the commission statements,
  as in a real extract taken that day. So written premium for the last days of December 2026 is a little short, and
  earned premium rebuilt from the exposure rows runs a few thousand dollars ahead of the ledger's. Every other
  year end books its late-December changes in January.

**Vehicles**

- The catalog runs from model year 1981 to 2026. EPA's data starts in 1984, so for 1981 to 1983 the models
  EPA lists in 1984 are carried back with their 1984 specifications: models dropped before 1984 are missing.
  Older cars thin out by an assumed scrappage curve.
- How common each make, model and model year is comes from vehicles in Chicago crashes. Crashes
  over-represent cars that are driven more and crash more, and city cars over suburban ones (a density
  tilt for pickups partly corrects this). The crash records' pick list lacks some models and mislabels
  others, so some shares rest on a sales prior.
- Prices are approximate base prices in 2024 dollars (about 900 curated, the rest estimated from class,
  make and engine), used only to scale repair and total-loss costs and to set rating bands and symbols. A
  model year's engine, drive and body are its most common configuration.
- Vehicle ages are tuned to Chicago's roads (about nine years in force); the US fleet average is older
  (about 12.6 years in 2024). A little over a quarter of the cars households buy are new (Cox Automotive:
  13.1 million new against 37.4 million used retail sales in 2024), more often the richer ones (an assumed
  tilt), the newest model year on sale (next year's from 1 October; the catalog ends at 2026). A used
  replacement is about as old as the car it replaces (near Edmunds' 2024 trade-in average), older than the
  national used market (Experian: a little over 30% of used sales nine or more model years old; here about
  43%). About a fifth of new cars are leased (assumed).
- What a car is worth is modeled: its model year's base price, a depreciation curve of assumed shape, and
  the Manheim used-vehicle index by year, relative to the new-car prices the model year sold at and only once
  the car is a year old. Each car then has a condition factor of its own (assumed spread, about 10%) and an
  adjustment for the miles on its odometer (`insured_vehicle.odometer_at_inception`), so two cars of one model
  and year are no longer worth the same; trim and options are not modeled. Values were raised by about half after the realism audit (they had
  been about half what such cars fetched in 2022 to 2024), which is what brought physical damage premiums
  up to Illinois' level.
- Equipment (automatic emergency braking, an immobiliser) follows assumed shares by model year, earlier for
  luxury cars and EVs. A 2011-21 Kia or Hyundai has an immobiliser as its series did that model year: HLDI's
  table of 2015-19 series (Bulletin 38(28), 2021), carried to the nearest documented year outside it, and the 2023
  software campaign for series first sold after 2019. Where it was optional, 40% of cars are assumed to have it
  (the push-button-start trims): no trim mix is published, so the share of the brands' cars exposed to the theft
  wave is an assumption, and the catalog's one model per name merges series HLDI tells apart (the Santa Fe and
  Santa Fe Sport, the Elantra and Elantra GT).
- Price does not limit what is insured: the odd exotic car is in the book, rated like any other, as a
  regional insurer might write one (most would place it on a specialty form).
- Collision and comprehensive take-up is tuned to Illinois' (83% and 88% of insured cars); how it falls
  with the car's age and varies with income and score is assumed.
- Vehicle symbols are this dataset's own scales, not ISO's licensed ones.

**Telematics**

- Take-up, discounts, drop-out, the score formula and the 7% behavior effect are ASSUMED, shaped on
  published descriptions of US programs, not fitted to any insurer's data.
- A score never raises a premium: the worst score earns no discount, but no surcharge either. That is a stated
  design choice, and not every program works that way (Maryland's insurers raised the premium of about a quarter
  of enrolled policies at renewal in 2023).
- A member who leaves mid-term keeps the discount, and the behavior effect, until the next renewal. A
  car added mid-term is monitored only from the next renewal (a replacement arriving on a renewal's first day joins
  with that renewal). A car written off but not yet reported on a rating day is scored on its driving up to the
  loss, as the company knew the policy; the discount it earns applies to a renewal written with it.
- A score reads only the driver assigned to the car (its rated driver): other household drivers who use
  the car are not seen. When the assigned driver changes, the period is split, and the car's discount
  averages the parts by days.

**Names and race**

- Each household's race and ethnicity group is drawn from its ZIP code's Census mix, not from any
  person. Surnames and first names are drawn for that group from published frequencies; the first-name
  weights come from mortgage applicants (Tzioumis 2018), re-based to the 2010 population but not to
  each birth cohort, and about a third of names given since 2000 are not in that source and get the
  population's mix. How often a wife keeps her own surname depends on the household's group, at the Pew
  Research Center's (2023) rates (the 25% for Asian wives is assumed); children take their father's
  surname, or their mother's new husband's.
- The group is used for nothing but names. Risk, prices and claims never depend on it.

## 5. How far to trust the numbers

- **Calibration is national and statewide.** Frequency and severity are held to Triple-I / ISO national
  figures, approximately on their published definitions (paid claims, a $500 deductible for physical damage,
  wind and water excluded from comprehensive; the source does not publish how it counts claims with several
  payments), loss ratios to the US and Illinois path, and premiums by coverage and physical damage take-up
  to Illinois' averages. Nothing is checked against a Chicago benchmark or a single carrier's experience,
  and results by subgroup, how variables depend on each other, large-loss tails and local geography are
  assumed or tuned, not validated. [benchmarks.md](benchmarks.md) gives each benchmark's source, year,
  geography and units, whether the generator was tuned to it or it was held out, how far each figure moves
  across five seeds, a few tail and joint diagnostics, and how the case reserves ran off.
- **Physical damage rests on one reading of the benchmark.** The national table does not say whether salvage and
  subrogation come off collision and comprehensive payments. They are taken off here, because insurers report
  recoveries as negative paid losses and because Verisk's own report on the same data shows collision severity
  before recoveries about a quarter higher, with recoveries of that size (see the README). On that reading
  collision severity is 0.95 times national in the default run (0.97 on seed 101), frequency 1.37 times, and
  premiums per insured car 7% below Illinois' for collision, 6% below for comprehensive and 12% above for
  liability. If the table is in fact before recoveries, physical damage payments here are about a quarter too high
  against it, and Illinois' premiums could not then be matched at industry loss ratios. The sources do not settle
  it.
- **Collision claims are frequent and often total losses.** Collision frequency runs 37% above
  national on the like-for-like comparison in the default run (30% on seed 101; an urban
  book), in the upper half of the band `validate.py` allows. About 31% of paid collision claims are total
  losses, and 28% of paid collision and comprehensive claims with glass left out, against 22% to 23% of
  all appraisals nationally (CCC); 79% of total losses are on cars seven or more model years old (CCC:
  72%), and the average car written off is worth about $10,000 (CCC: $13,400 to $13,700). CCC also counts
  appraisals that are not paid and third-party ones, which are more often repairable, so part of the gap
  is definition; the rest is the damage model, in which an old car totals more easily than real ones seem
  to (see [benchmarks.md](benchmarks.md)).
- **Claim luck is real.** A year of this book has about 200 to 300 paid bodily injury claims, and one
  standard deviation of their total is 1.2 to 2.5 loss-ratio points (the default seed and seed 101). In the
  default run each full year comes within 7% of its expected loss ratio, without catastrophes (2022: 83.9%
  against 78.9%); on seed 101 a year's actual runs 0.97 to 1.05 times its
  expected. Other seeds and
  sizes give other years their luck; `validate.py` holds each year's actual, without catastrophes, to 0.85
  to 1.15 times its expected.
- **The last year is immature.** 2026 is the least developed year: young injury claims are reserved low,
  and claims not yet reported are missing (they are in the answer key).
- **Single-year severities move.** About 300 paid bodily injury claims and 700 comprehensive
  claims a year fall in the national comparison, so single-year severities move by 10% or more by chance.
- **Segment differences are expected values.** New business against renewals, channels, payment plans and
  agencies differ in their expected loss ratios (from the answer key). Actual loss ratios of small segments
  move far more with claim luck than with book quality, and most agencies are small: half of the 120
  independent agencies have 48 or fewer policies in force, and only 61 agencies (and the two direct units)
  have 500 car-years in the whole extract.
- **A claim predicts the next one weakly overall.** Vehicles with a claim one year have 1.19 times the
  claim frequency the next, because many claims are comprehensive and because customers with claims,
  at-fault ones most of all, are the likeliest to leave. A car with a paid at-fault claim one calendar year
  has 1.3 times the at-fault claim frequency of other cars the next.
- **Smaller builds are noisier.** A 10,000-policy build passes every integrity check and its ledger ties,
  but has about 5,400 claims: loss ratios, small segments and single-year figures move more, some agencies
  have no customers, and `validate.py` reports calibration misses as warnings below 20,000 policies. Its
  claims department keeps all six offices (see section 4), so its adjustment expenses and capital are not
  representative.
- **Seed and size matter.** The same seed and size give byte-identical files, but a different seed or
  policy count changes every random draw: compare methods across seeds before reading much into one
  figure.
- **Counting rules differ.** Glass claims under full glass cover carry no deductible and are counted; the
  national table's own counting rules are not published.

## 6. The data is too clean

A real extract has duplicate and stub rows, dates out of order, text such as `NA` in numeric fields,
zeros standing for missing values, fields taken at extraction time that leak later information into
earlier rows, and records that do not reconcile. The real portfolio in `real_data/` has all of these. The
synthetic tables have none of these on purpose, and `validate.py` checks a long list of rules every record
must follow. Passing those checks shows the rules hold, not that no other inconsistency exists: an external
review found several that the checks then missed (see [review_response.md](review_response.md)), and each
now has a check of its own. The tables teach analysis, not data cleaning; pair them with the real
portfolio, or degrade a copy, for cleaning exercises.

The same holds for audit analytics. Bills reconcile with the premium ledger and the cash to the cent, check
numbers run without a gap, every payment is approved within authority by someone employed that day, no
vendor is paid twice for one thing, and every journal balances and ties to its subledger. The data supports the tests, and every test comes back clean; to teach
exception finding, plant exceptions in a copy.

## 7. Appropriate and inappropriate uses

**Good uses**

- Teaching and practicing ratemaking (exposure, earned premium, relativities, GLMs, rate adequacy),
  reserving (paid and incurred triangles, IBNR, reserve development), claims analytics, retention and
  quote conversion, telematics pricing and the separation of selection from behavior.
- Accounting and audit analytics: written, earned and unearned premium; billed premium, cash, receivables
  by age, refunds and write-offs; commission and agency statements; paid and incurred losses and reserve
  roll-forwards; reconciling each subledger to the general ledger by month and company, and calendar-year
  against accident-year results; and tests on claim payments (check sequence, outstanding and voided
  checks, approval against authority, vendor concentration, Benford's law).
- Business analytics: profitability and retention by channel, agency, payment plan and tenure; quote
  volumes and conversion through the season and after rate changes; retention after a claim; what each
  discount is worth; how concentrated the agency force is.
- SQL and data-modeling exercises on a realistic, multi-table insurance schema.
- Fairness auditing: estimating race and ethnicity from surname and address (BISG) and testing prices
  for disparate impact, checked against the answer key.
- Testing analytical code and pipelines on data of realistic size and structure.

**Not appropriate**

- Conclusions about real insurers, their prices, profitability or practices: the insurer and its rating
  plan are fictional, and the plan is fitted to claims simulated from the generator's own truth.
- Conclusions about real people or real Chicago neighborhoods beyond the public crash, theft and Census
  data the hazards are built on. ZIP-level patterns in premiums are planted from that data and say nothing
  about individuals, causes or actuarial fairness.
- Benchmarking a real carrier, or evidence in a legal, regulatory or rate-filing setting.
- Using names, or the race and ethnicity group in the answer key, as rating or decision variables. A name
  stands in for race and ethnicity, which is why it must never be one.

**Handling the answer key.** It holds the truth behind the data (expected losses, hidden driver risk, true
mileage, synthetic race and ethnicity, unreported claims). Give students the data release, not the answer
key or this repository, from which the answer key can be regenerated.
