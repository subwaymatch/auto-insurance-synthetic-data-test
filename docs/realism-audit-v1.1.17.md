# Chicago auto insurance dataset realism audit

**Coding-agent handoff · December 2, 2026 · `main` at `86cfc1173b2ebe1d87272f666f2cfc1698ea2b03` · post-v1.1.16 / PR #25**

The dataset is strong for teaching personal-auto operations, ratemaking, claims development, and insurance accounting. All six fixes from PR #25 reproduce cleanly on both seeds, every underwriting company stays solvent with positive cash and surplus across 2022–2026, and all 339 validator checks pass. The remaining defects are point-in-time hindsight leaks and state-ordering bugs inside the generator — most critically in total-loss case reserves and renewal account history — plus smaller follow-up gaps in PR #25's SIU, lease-buyout, and bulk-reserve logic, post-expiration billing notices, and leftover snapshot joins in `scripts/readme_figures.py` and `scripts/package_release.py`. [Audited revision][main] · [PR #25][pr25] · [Previous audit and response][response]

| Priority | Finding | What it changes | Where it matters |
| --- | --- | --- | --- |
| 1 · High | Pre-settlement total-loss case reserves leak future replacement purchases and exact sales tax/title fees | `claim_reserve_transaction` and GL case reserves | Point-in-time reserving, claim development, leakage-free modeling |
| 2 · High | Post-offer `Address Change` corrupts `sim.account`, leaking future `multi_policy` backward and reverting score/company changes across later renewal offers | `renewal_offer`, `renewal_offer_truth`, and renewal outcomes | Renewal pricing, offer-to-written reconciliation, retention modeling |
| 3 · Medium | Special investigation close dates look ahead to the first loss payment, breaking cutoff invariance and leaving open files on closed claims | `siu_referral` | Point-in-time claims operations, SIU durations, snapshot stability |
| 4 · Medium | Mid-term lease buyouts are ignored by `truth.loan_balance` / GAP simulation, stay `Leased` on later removal, and post-policy-end `Returned` dates leak into `insured_vehicle_truth` | `insured_vehicle`, `insured_vehicle_truth`, `exposure_truth`, and GAP claims | Lease lifecycle, loss payees, GAP ratemaking and claims |
| 5 · Medium | `reserving.coverage_legs` uses future reinstatements and late-rated exposure rows across month-end cutoffs | `ibnr_estimate` and GL bulk reserves | Point-in-time IBNR reproducibility across valuation dates |
| 6 · Lower | Expired non-renewed policies still receive `Notice of Cancellation` and `Revised Renewal Offer` contacts after cover ends | `customer_contact` and billing notices | Policy-lifecycle chronology and billing operations |
| 7 · Lower | `scripts/readme_figures.py` and `scripts/package_release.py` retain snapshot joins, mix roadside calls and declined quotes into retention/bind rates, and contradict year-end in-force counts | Analytics and release-note scripts only (no table changes) | Published README / release benchmarks and point-in-time examples |

## Verified build and realism evidence

I pulled remote `main` at `86cfc1173b2ebe1d87272f666f2cfc1698ea2b03` and audited two full 43,368-policy builds covering January 1, 2022 through December 31, 2026 under Python 3.12.16, NumPy 2.5.3, and pandas 3.0.5. Both builds reproduced their documented CSV content hashes bit-for-bit, and all 43 operational and nine answer-key sample CSVs in `samples/synthetic/` match the byte prefixes of the default build (`52` checked, `0` mismatches). Both builds passed all 339 checks in `validate.py`. The unit suite ran all 255 tests across eight modules, with 253 passes and two skips (`test_parquet_release_keeps_every_row_and_types_the_columns` without `pyarrow`, and `test_one_person_has_one_injury` on the 2,500-policy fixture book). [Changelog][changelog] · [Sample generator][samples] · [Validator][validate]

| Measure | Default seed 20250101 | Seed 101 |
| --- | ---: | ---: |
| Content hash | `fc09dbeaaab67a7e` | `f638c4d2489a009f` |
| Policy terms | 196,494 | 196,911 |
| Earned car-years | 175,673 | 175,941 |
| Earned premium | \$218.53m | \$216.99m |
| Claims, including roadside calls | 30,199 | 30,174 |
| Roadside calls | 6,845 | 6,936 |
| Claim features | 48,054 | 47,749 |
| Claim payments / reserve transactions | 71,306 / 124,011 | 70,546 / 123,078 |
| Ending surplus (LFP / LFM / PPC) | \$7.74m / \$13.39m / \$2.81m | \$2.87m / \$19.71m / \$2.86m |
| Paid-in-full terms canceled for non-payment | 0 of 88,955 | 0 of 88,760 |
| Excluded-driver claims missing fault or referred to SIU | 0 of 37 | 0 of 38 |
| Policy latest attributes disagreeing with latest term / exposure | 0 | 0 |
| Catastrophe treaty 2022–2025 `subject_premium` truncation diff | \$0.00 | \$0.00 |

All six v1.1.16 fixes verified cleanly in production tables and scripts. Across both seeds, every underwriting company maintains positive cash (minimum monthly balance \$1.46m on default, \$1.54m on seed 101) and positive surplus (minimum \$1.00m / \$0.94m) in every month of 2022–2026. Independent operational audits came back clean on both builds: `0` billing invoices with `issue_date > due_date` or `paid_date < issue_date`; `0` quotes on or after `agency.termination_date`; `0` producer date or book-transfer chronology violations; `0` driver incidents before `date_first_licensed` or with `conviction_date < incident_date` or `known_date < conviction_date`; `0` claim-payment approver authority or employment violations across 71,306 / 70,546 payments; `0` claimant age or repeat-fatality violations; `0` telematics scores past vehicle, driver, or enrollment end; `0` negative XOL recovery rows without negative direct monthly company payments; `0` owner-retained salvage cars retaining physical damage into a later term; and `0` active policies receiving `Tax and Fees` without a linked replacement vehicle (all 45 default and 71 seed-101 cases without a linked replacement occur on policies that had already canceled or non-renewed). [Prior audit response][response] · [Reserve diagnostics][runoff]

Calibration and external-portfolio shapes remain credible. On the national like-for-like comparison, default frequency runs 1.21× national for bodily injury, 1.16× for property damage, 1.36× for collision, and 1.16× for comprehensive, with severities at 0.96×, 1.03×, 0.92×, and 1.07× (seed 101: 1.20×, 1.12×, 1.28×, 1.21× frequency and 0.98×, 1.04×, 0.94×, 0.97× severity). Overall accident-year pure loss ratio is 73.0% on default (2022: 88.6%, 2025: 60.4%, immature 2026: 67.5%) and 72.4% on seed 101 (2022: 81.4%, 2025: 64.2%, 2026: 68.8%). Case reserve runoff on `scripts/reserve_diagnostics.py` shows bodily injury later payments at 1.61–1.69× initial 0–3 month reserves (54–55% of reviews up, 45–46% down), converging to 1.09–1.16× past two years. On `scripts/compare_real_data.py`, urban frequency relativity is 1.12× on default and 1.10× on seed 101 versus 1.14× in the real portfolio; calendar-year claim persistence is 1.24× (94,129 pairs) and 1.27× (94,446 pairs); top 1% calendar-year claim cost share is 19.5% and 19.8% versus 23.8% real; and the shared-factor Poisson frequency GLM holds out at Gini 0.085 (default) and 0.096 (seed 101) with installment relativity 1.10× and 1.07×, versus Gini 0.222 (0.253 on the 2017 cohort) and installment relativity 1.61× in the real portfolio. [Benchmark definitions][benchmarks] · [Comparison methodology][comparison] · [Dataset limitations][limitations]

## 1. Pre-settlement total-loss case reserves leak future replacement purchases and exact tax/fees

`autoins/claims.py::_schedule` permanently adds `tax_cents / 100` to `f["cap"]` before `_reserve_history` runs. `_reserve_history` strips `passed_on` (`ded_back`) from `cap`, leaving `tax_fees` inside `cap` from day 1, and then passes that inflated `cap` both to pre-settlement reserve reviews (`est = np.minimum(est, cap[i])`) and to `_outstanding` (`left = floor((cap - paid) * 100) / 100`). This directly contradicts both the code comment (`claims.py:433-435`: *"before the first close the adjuster is estimating the settlement, not ... the tax and fees on a replacement nobody has yet shown to have been bought"*) and the data dictionary (`claims_finance.toml:66, 89`: *"A total loss reserves the tax and fees on a replacement only once the insured shows it was bought"*). The defect slipped past both `validate.py:1163-1164` (which adds `value * MAX_SALES_TAX_RATE + TITLE_FEES` to the reserve cap for every total loss with `tax == 0`, even pre-settlement) and `tests/test_audit_v1115.py:135-151` (which checks only post-settlement `transaction_date > fin` reserve increases). [Reserve history][claims_res] · [Cap mutation][claims_cap] · [Validator cap][val_cap] · [Prior test][test_tax] · [Dictionary][dict_cf]

Whenever a pre-settlement log-normal reserve draw exceeds `ACV - deductible`, an untaxed total loss is clamped to `ACV - deductible`, whereas a total loss that will *later* replace its car within 30 days is allowed to rise up to `ACV - deductible + tax_fees` — often clamping directly to the non-round-dollar penny total `ultimate_paid_loss` weeks or months before settlement. Across both seeds, pre-settlement `outstanding_reserve > ACV - deductible + $5` predicts future replacement with **100.00% precision** (`0` false positives), including features whose replacement and `Tax and Fees` payment do not occur until **2027** (after the extract valuation date).

| Total-loss pre-settlement reserve measure | Default | Seed 101 |
| --- | ---: | ---: |
| Physical-damage total-loss features (`COLL`, `COMP`, `UMPD`) | 3,861 | 3,789 |
| Features with pre-settlement reserve `> base_cap + $5` (ultimately taxed) | 883 (883 · 100.0%) | 921 (921 · 100.0%) |
| Features with pre-settlement reserve `> base_cap + $55` (ultimately taxed) | 849 (849 · 100.0%) | 897 (897 · 100.0%) |
| Clamped to non-`$50` multiple above `base_cap + $5` | 270 | 313 |
| Pre-settlement reserve equal to `ultimate_paid_loss` to the exact cent | 265 | 308 |
| Unobserved post-valuation (2027) replacements leaked into 2026 reserves (`> +$5` / `> +$55`) | 28 / 27 | 21 / 21 |
| Year-end open pre-settlement total losses `> base_cap + $55` (2022–2026 total, all taxed) | 49 of 49 | 58 of 58 |
| Open pre-settlement total losses `> base_cap + $55` on `2026-12-31` (excess dollars) | 15 (\$9,751.01) | 9 (\$8,468.30) |

Decisive examples: on default, open unsettled `claim_feature_id = 496159` (`claim_id = 313083`, `COLL`, `base_cap = $970`) posts `outstanding_reserve = $1,297.92` on `2026-12-29` — matching its unobserved 2027 `ultimate_paid_loss = $1,297.92` to the exact penny (`495287` / `312569` on `2026-12-22` posts `$1,842.42` vs `$1,842.43`; earlier settled `274419` posts `$22,882.46 == ultimate_paid_loss` six days before settlement). On seed 101, `claim_feature_id = 488905` (`claim_id = 310608`, `COLL`, `base_cap = $3,280`) posts `outstanding_reserve = $3,736.18 == ultimate_paid_loss` on `2026-12-07`, ten days before its `2026-12-17` settlement and weeks before its unobserved 2027 `Tax and Fees` payment.

**Implementation and acceptance.** Keep a pre-proof cap `cap_base = cap - tax_fees` for every reserve event strictly before `tax_shown_day` (both when clipping `est` in `_reserve_history` at `claims.py:467` and as a per-event cap inside `_outstanding` at `claims.py:521-523`), lifting the cap to `cap` only on and after `tax_shown_day` (when `tax_shown_day > NO_DAY`). Tighten `validate.py:1153-1165` so that pre-settlement total-loss reserves (any `claim_reserve_transaction` dated before `Final Payment`, or open features with no `Final Payment` yet) must stay within `ACV - deductible` (plus `$5` for the `$10` `vehicle_value` rounding), allowing the extra `tax_fees` headroom only after `Final Payment` and proof of replacement. Add a unit test checking two identical total losses with high pre-settlement reserve draws — one replaced within 30 days and one not — verifying identical pre-settlement reserve caps `<= ACV - deductible` on both.

## 2. Post-offer `Address Change` corrupts `sim.account` backward and forward across renewal offers

`simulate.py` stores `(insurance_score, tier, pay_plan, multi_policy)` in one four-column `History` (`sim.account`), and simulates each term pass `k` to completion before evaluating pass `k+1`'s renewals. When a household has an `Address Change` between `offer_day` and `renewal_effective_date`, pass `k` runs `_move` (`simulate.py:2366`) and writes `(move_day, S0, T0, P0, M1)` for every such move (whether or not `multi_policy` flipped). Pass `k+1` then runs `_renewal_review` (`simulate.py:2591`) at the *earlier* `offer_day` (`< move_day`), mutating `S0 -> S1` and/or `T0 -> T1` and writing `(offer_day, S1, T1, P0, M1)` — which captures the already-mutated post-move `M1`! When `History.table()` sorts by `(id, day)`, two separate corruptions occur in `evaluate_offers`: [History][sim_hist] · [Renewal loop][sim_loop] · [Evaluate offers][sim_eval] · [Move][sim_move] · [Renewal review][sim_rev]

1. **Backward `multi_policy` leak on `offer_date`.** Whenever `M1 != M0` and `_renewal_review` writes on `offer_day`, `sim.account.at(pol, offer_day)` returns the post-move `M1`, pricing `renewal_offer.renewal_premium` (and `renewal_offer_truth.acceptance_probability`) with an 8% multi-policy discount change that has not happened yet.
2. **Forward `(insurance_score, company_id)` reversion onto revised offers and subsequent terms `k+2, k+3, ...`.** Because `move_day > offer_day`, the chronologically later `(move_day, S0, T0, P0, M1)` record overwrites `(offer_day, S1, T1, P0, M1)` in `sim.account` for every date `>= move_day` until a later term happens to write to `sim.account` (another score refresh, company move, plan/bundle change, or move). Every intervening revised offer and downstream renewal offer (`k+2` through `k+8`!) is priced on the stale `(S0, T0)` even though `policy_term` and `exposure` write the actual `(S1, T1)`.

| `sim.account` post-offer move corruption | Default | Seed 101 |
| --- | ---: | ---: |
| Offers with post-offer `Address Change` (`offer_date < move_date <= eff`) | 1,057 (950 renewed) | 1,078 (975 renewed) |
| Renewed with score refresh or company move on `offer_date` (reversion triggered) | 287 | 276 |
| Of which crossed a rating score band or changed underwriting company | 99 | 91 |
| Backward leak: renewed with score/company change AND `multi_policy` flipped | 19 (14 same band & co) | 22 (14 same band & co) |
| Downstream (`k+2..k+8`) unrevised identical renewals with `abs(renewal_premium - written_premium) > $0.05` | 37 of 38 | 52 of 62 |
| Largest downstream unrevised offer-vs-written premium discrepancy | \$863.80 | \$619.44 |

Decisive examples:

- **Backward leak to the exact cent:** Default `renewal_offer_id = 1723887` (`policy_id = 218872`, `offer_date = 2022-02-07`, `Address Change` on `2022-02-14`, `multi_policy` `N -> Y`, score `708 -> 715` within the same `700-749` band, Company 2, no rate change before April 2022): expiring premium is `$1,462.88` (`$1,403.06` excluding rental/towing + `$59.82` rental/towing), and `renewal_premium` on February 7 is `$1,350.64 = $1,403.06 × 0.92 + $59.82` — applying the 8% multi-policy discount seven days before the move. Seed 101 `renewal_offer_id = 1718222` (`policy_id = 166585`, `offer_date = 2022-01-25`, move `2022-03-03`) prices `$1,106.32` down to `$1,017.84` (`0.9200×`) 37 days before the move.
- **Multi-year forward reversion:** Default `renewal_offer_id = 2083915` (`policy_id = 244912`) moved from Company 2 to Company 3 (`606 -> 586`) on `2023-05-17`, moved address on `2023-06-03`, and one year later (`2024-05-24`) its unrevised renewal offer priced at `$2,742.73` (Company 2) against written `$3,606.53` (Company 3, a `-$863.80` error with zero `k+2` changes). Default `policy_id = 191078` (`608 -> 596` on `2024-02-02`) remained stuck on stale score `608` across **four consecutive unrevised renewals** through `2026-07-30` (`-$317.20`, `-$317.20`, `-$302.82`, `-$296.74`). On seed 101, `renewal_offer_id = 2128201` (`policy_id = 274051`, `655 -> 636`) offered `$3,405.08` against written `$4,024.52` (`-$619.44`), and `policy_id = 10137` (`790 -> 822` on `2022-12-12`) still mispriced by `+$227.73` three years later on `2025-12-04`.

**Implementation and acceptance.** Split `sim.account` into separate `History` tracks for independently mutated fields — at minimum `sim.score_tier` for `(insurance_score, tier)` (written only at `OPENING` and by `_renewal_review`) and `sim.plan_bundle` for `(pay_plan, multi_policy)` (written at `OPENING`, `_move`, and `_account_changes`), or one `History` per field (`score`, `tier`, `pay_plan`, `multi_policy`). Because `_move` writes only `multi_policy` at `move_day` and `_renewal_review` writes only `(insurance_score, tier)` at `offer_day`, `evaluate_offers` reading `offer_day` sees `(S1, T1, P0, M0)` with no backward leak, while revised offers at `move_day` and all subsequent renewals see `(S1, T1, P0, M1)` with no forward reversion. Add a unit test simulating a post-offer `Address Change` that flips `multi_policy` alongside an `offer_day` score-band crossing and company change, verifying both (a) `renewal_offer.renewal_premium` on `offer_day` uses pre-move `multi_policy` and new `(S1, T1)`, and (b) a subsequent unrevised renewal offer `k+2` with no changes matches `policy_term.written_premium` to the cent.

## 3. Special investigation close dates look ahead to the first loss payment and break cutoff invariance

To enforce the v1.1.16 audit's decision-date consistency, PR #25 set `claim_files.py:447` to:
`e2 = inv_end[i] if first_pay <= inv_end[i] else (cal.prev_business(first_pay - 1) if first_pay < never else never)`.
While this eliminates premature `Partial Denial` labels, keying `closed_date` to `prev_business(first_pay - 1)` whenever `first_pay > inv_end[i]` introduces three point-in-time and realism defects: [SIU implementation][siu] · [Current validator][siuval] · [Existing test][siutest] · [Dictionary][dict_cf]

1. **Cutoff-invariance violation.** When a claim referred before cutoff `V1` is still open and unpaid at `V1` and makes its first loss payment on the next business day after `V1`, `e2` equals `V1`. At extract `V1`, the SIU file is `Open` (`closed_date` blank, `outcome` blank). At a later extract `V2`, observing the payment after `V1` **retroactively closes the file on `V1`** with `outcome = "No Fraud Found"`. Controlled Fixture A (`V1 = 2025-12-31`, `first_pay = 2026-01-02`) reproduces this directly, and seed 101 already exhibits a live month-end case: `siu_referral_id = 2605` (`claim_id = 286413`, referred `2026-02-12`, `first_pay = 2026-04-01`) retroactively closes on `2026-03-31`. (`tests/test_claim_files.py:307-333` missed this because its fixture paid on day 95, before referral day 100.)
2. **Artificial 1-business-day spike and multi-year open investigations.** Across both seeds, **100%** of paid SIU files closing strictly before `first_loss_pay` (`10 of 10` on default, `14 of 14` on seed 101; `0` at 2+ business days) close literally one business day before `first_loss_pay`. When a litigated bodily injury claim takes years to settle its first payment, the SIU file sits open for years: default `siu_referral_id = 1581` (`claim_id = 181554`) stays open **1,323 days (3.6 years)** (`2022-06-08` to `2026-01-21`, paid `2026-01-22`), `2186` (`251796`) stays open **393 days**, and seed 101 `2417` (`266444`) stays open **439 days** (`2025-05-30` to `2026-08-12`, paid `2026-08-13`).
3. **Open SIU files on already-closed, paid claims (and post-payment referrals).** Conversely, `e2 = inv_end[i]` when `first_pay <= inv_end[i]` does not close the SIU file when the claim itself closes, and over half of all referrals occur on or after `first_loss_pay`. At `2026-12-31`, **2 of 6** open SIU files on default (`2658`/`309493` closed `2026-12-02`; `2674`/`310292` paid `2026-11-30` two weeks *before* referral and closed `2026-12-15`) and **7 of 11** on seed 101 sit on already-closed, paid claims — including `2742`/`300946` (`HAIL_CAT`, paid and closed `2026-09-24`, still open **114 days** after referral on `2026-12-31`).

| SIU timing and cutoff-invariance measure | Default | Seed 101 |
| --- | ---: | ---: |
| Total referrals (closed / open at `2026-12-31`) | 255 (249 / 6) | 269 (258 / 11) |
| Paid closed files closing strictly before `first_loss_pay` | 10 | 14 |
| Of which closing literally 1 business day before `first_loss_pay` | 10 (100%) | 14 (100%) |
| Live month-end retroactive close (`closed` in month `M`, `first_pay` in `M+1`) | 0 | 1 (`2605` / `286413`) |
| Longest closed SIU investigation | 1,323 days (`1581`) | 439 days (`2417`) |
| Open SIU files at valuation on already-closed, paid claims | 2 of 6 | 7 of 11 (max age 114d) |
| Referrals dated on or after `first_loss_pay` | 143 (56.1%) | 134 (49.8%) |
| Closed SIU files closing after `claim.close_date` (paid / unpaid) | 128 (94 / 34) | 144 (119 / 25) |

**Implementation and acceptance.** Never set `closed_date` backward from a future `first_pay` (`prev_business(first_pay - 1)`). If an open claim has still paid nothing by `inv_end[i]`, either (a) close the investigation on `inv_end[i]` as `No Fraud Found` (no fraud established within the investigation window, while the claim itself continues adjusting — matching real SIU cycle times and keeping `closed_date` strictly cutoff-invariant), or (b) if an unpaid claim keeps SIU open until a payment or claim closure, close SIU **on or after** `first_pay` (never before it) and cap/close paid files promptly once the claim closes. Extend `tests/test_claim_files.py::test_a_decision_stands_when_later_evidence_comes` with Controlled Fixture A (an open unpaid claim referred before `V1` whose first loss payment arrives on `next_business(V1 + 1)`): every file open at `V1` must either remain open or close strictly after `V1` when re-evaluated at `V2`.

## 4. Mid-term lease buyouts are ignored by GAP simulation, stay `Leased` on removal, and leak post-policy-end `Returned` labels

PR #25's lease-end implementation fixed multi-year overdue leases, but three contract-lifecycle gaps remain across `truth.py`, `simulate.py`, and `tables.py`: [Loan balance][loan] · [Expected GAP][exp_gap] · [Sim GAP][sim_gap] · [Simulate order][sim_order] · [Lender interest][lender_int] · [Buyouts][buyouts] · [Lease shown][lease_shown]

1. **`truth.loan_balance` and `truth.simulate` ignore mid-term lease buyouts.** In `simulate.py`, `truth.simulate()` runs at line 849 *before* `_lender_interest()` at line 937, and `truth.loan_balance()` (`truth.py:244-252`) reads only `ownership`, `loan_start`, `loan_amount`, and `loan_balloon` — ignoring `lease_end`, `lease_until`, `buy_months`, and `buy_apr`. Because `claims.py:704` routes every `GAP` payment to `Lienholder`, Controlled Fixtures B and C prove that on a mid-term total loss after buyout when `residual > ACV` (e.g. `$18,000` residual vs `$15,000` ACV):
   - A **cash buyout (`LEASE_BOUGHT`)** generates a bogus **\$3,000.00 GAP payout** (and positive `expected_loss_gap` via `truth.py:648`) paid to `Lienholder` even though `_lender_interest` sets `ownership = "Owned"`, `loan_balance = $0.00`, `has_gap = False`, and `lienholder_vendor_id = NA`.
   - A **financed buyout (`LEASE_BOUGHT_LOAN`)** 6 months after buyout (48 months at 9% APR) computes GAP from the unamortized `$18,000` lease residual (**\$3,000.00**) instead of the amortized `$16,086.86` buyout loan (**\$1,086.86**).
   - Empirically, used-car values stayed above residuals on the 7 post-buyout total losses in each seed (so 0 bogus GAP claims materialized in these two draws), while **5** exposure rows on default and **1** on seed 101 start on or after a cash buyout still charging `gap_premium`. (`tests/test_audit_v1116.py:211-231` tested `_lender_interest` directly without exercising `truth.loan_balance` or `truth.simulate`.)
2. **Post-policy-termination `lease_end = 'Returned'` published in `insured_vehicle_truth`.** `tables.py:500-501` checks `lease_shown = (lease_end != LEASE_RUNNING) & (matured <= V) & ((gone < 0) | (gone >= matured))` using `veh.removed_day`. Because `veh.removed_day` is `-1` when a vehicle leaves only because its *policy* ended (canceled or non-renewed), `gone < 0` evaluates `True` even if the policy ended months before `matured`. On seed 101, `insured_vehicle_id = 730128` publishes `lease_end = 'Returned'`, `lease_end_date = '2023-09-29'`, `removed_date = blank` even though its policy ended on **`2023-07-17`** (74 days earlier), contradicting `tables.py:495-496` (*"Blank ... for one that matured ... after the car left the policy"*).
3. **Bought-out leases traded or sold before renewal remain permanently `Leased`.** `_handed_back` (`simulate.py:1978-1988`) leaves `lease_end` as `LEASE_BOUGHT` / `LEASE_BOUGHT_LOAN` when `day >= lease_until`, but never calls `_record_buyouts`. As a result, `11` vehicles on default (e.g. `633941`, `855363`) and `6` on seed 101 (e.g. `722463`, `802298`) that were bought out and then traded, sold, or taken by a leaving driver before their next renewal permanently carry `ownership = 'Leased'` with the expired lease's `lienholder_vendor_id` and `loan_balloon_amount` in `insured_vehicle` and `insured_vehicle_truth` (part of `52 of 240` default and `37 of 259` seed-101 buyouts still shown as `Leased`). Separately, `1` vehicle per seed (`641986` default, `786248` seed 101 — paid-off loans totaled before renewal) has `insured_vehicle.gap_coverage = 'N'` while its latest `exposure.gap_coverage = 'Y'` because `_lender_interest` clears `has_gap` on the vehicle after writing the exposure row.

| Lease-buyout and vehicle-truth measure | Default | Seed 101 |
| --- | ---: | ---: |
| Total lease buyouts (`Purchased` + `Purchased with a Loan`) | 240 | 259 |
| Buyouts still showing `ownership == 'Leased'` (of which removed on/after `lease_end_date`) | 52 (11) | 37 (6) |
| Exposure rows starting on/after cash buyout with `gap_coverage == 'Y'` | 5 | 1 |
| `lease_end == 'Returned'` with `lease_end_date` after policy termination date | 0 | 1 (`730128`) |
| `insured_vehicle.gap_coverage != latest exposure.gap_coverage` | 1 (`641986`) | 1 (`786248`) |

**Implementation and acceptance.** Move the buyout balance adjustment from `simulate._lender_interest` directly into `truth.loan_balance` (so `truth.expected`, `truth.simulate`'s `gap()`, and `_lender_interest` share one source of truth for cash and financed buyouts on any day `>= lease_until`), and guard `truth.simulate`'s `gap()` so cash-bought cars with `day >= lease_until` have zero balance and zero GAP exposure. In `tables.py:500-501`, compute effective vehicle departure as `eff_gone = np.where(gone >= 0, np.minimum(gone, pol_end_raw[veh.pol]), pol_end_raw[veh.pol])` (using actual policy cancellation/non-renewal end dates) so no `lease_end` is shown when the policy ended before `matured`. Call `_record_buyouts` when a bought-out vehicle is traded/sold/removed on or after `lease_until` (and reconcile whether `insured_vehicle.gap_coverage` reflects the latest rated exposure or cleared loan state). Add unit tests covering Controlled Fixtures B and C (cash and financed buyout total losses with `residual > ACV`) plus a leased car whose policy ends before maturity.

## 5. `reserving.coverage_legs` uses future reinstatements and late-rated exposures across month-end cutoffs

`site/dictionary/claims_finance.toml:263` specifies that each `ibnr_estimate` row uses only data available on or before `evaluation_date`. However, `reserving.coverage_legs` (`reserving.py:164-220`) computes `begins`, `starting`, `ending`, and `reinstated` across the entire extract's `exposure` and `premium_transaction` tables without restricting to records booked/rated by each evaluation date: [Coverage legs][reserving] · [Dictionary][dict_cf] · [Existing test][test_legs]

1. **Future reinstatements flip month-end `Cancellation` legs.** When a `Non-Payment` `Cancellation` is booked in month `M` and its `Reinstatement` is booked in month `M+1` (`278` cases on default, `20` crossing year-end; `245` on seed 101, `16` crossing year-end), `coverage_legs` sees the future `Reinstatement` in the full extract (`lapse = True`), matching the rows in force on the cancellation date. On a month-`M` truncated extract, `reinstated` does not contain that term (`lapse = False`), `-look(ending)` returns zero (because the restored exposure rows did not end on the cancellation date), and `coverage_legs` falls back to `coverage_shares` — reallocating the cancellation across all historical rows of the term.
2. **Late-reported total losses wipe out exact renewal legs into `DEFAULT_SHARE`.** On `44` renewals on default (`17` crossing a month-end) and `40` on seed 101 (`18` crossing a month-end), a write-off or owner-retained salvage reported after the renewal took effect supersedes all endorsement-0 `exposure` rows with rows carrying `rating_date > booked`. Because `coverage_legs` can no longer reproduce the original renewal `written_premium`, it falls back to `coverage_shares`; and because zero rows have `rating_date <= booked`, `coverage_shares` falls all the way back to hardcoded `DEFAULT_SHARE` (`32%` Injury / `23%` PD / `45%` Physical Damage). Controlled Fixture D demonstrates that a `$2,000` Jan 1 renewal (`[$400, $300, $1,300]`) retroactively flips to `[$640, $460, $900]` (a `$400` Physical Damage shift) once a Feb 10 late report replaces its endorsement-0 exposure rows.

| Historical year-end truncation vs full `2026-12-31` extract | Default (EP rows / max EP / max IBNR) | Seed 101 (EP rows / max EP / max IBNR) |
| --- | ---: | ---: |
| `2022-12-31` | 3 / \$39.94 / \$2.67 (`tx 2793472`) | 0 / \$0.00 / \$0.00 |
| `2023-12-31` | 0 / \$0.00 / \$0.00 | 0 / \$0.00 / \$0.00 |
| `2024-12-31` | 3 / \$1.20 / \$0.09 (`tx 3277386`) | 3 / \$0.72 / \$0.04 (`tx 3277384`) |
| `2025-12-31` | 6 / \$0.78 / \$0.06 (`tx 3513210, 3513806`) | 2 / \$0.06 / \$0.00 (`tx 3516216`) |
| Reinstated cancellations crossing a month-end (year-end) | 278 (20) | 245 (16) |
| Renewals with all `exposure.rating_date > booked` (crossing month-end) | 44 (17) | 40 (18) |

On default `transaction_id = 2793472` (`policy_term_id = 1911424`, `2022-12-04`, `-$1,382.28`), the single-transaction coverage split shifts by `+$100.85` Injury, `+$74.63` PD, and `-$175.47` Physical Damage between a `2022-12-31` and `2026-12-31` extract.

**Implementation and acceptance.** For a cancellation whose rows do not end on its effective date (whether or not a `Reinstatement` has been booked yet), always fall back to the rows in force on the cancellation day `(a <= d) & (x > d)` rated on or before `booked` before dropping to `coverage_shares` — making the cancellation's legs identical before and after reinstatement! For late-reported total-loss/salvage adjustments where endorsement-0 rows were replaced with `rating_date > booked`, either retain the pre-adjustment coverage totals internally when building `reserving` or fall back to the term's exposure rows (or expiring term's coverage shares) rather than `DEFAULT_SHARE`, and verify `reserving.build` is strictly invariant when truncating inputs at any historical month-end (`max |earned_premium diff| == $0.00` and `max |ibnr_estimate diff| == $0.00` across `2022-12-31` through `2025-12-31`). Add Controlled Fixture D and a cross-month-end reinstatement test to `tests/test_audit_v1116.py::CoverageLegsTest`.

## 6. Expired non-renewed policies still receive `Notice of Cancellation` and `Revised Renewal Offer` contacts

`autoins/billing.py::_notices` (`billing.py:360-372`) sends `Past Due Notice` and `Notice of Cancellation` on any unpaid non-`Final Balance` invoice without checking whether the policy term has already expired; meanwhile `autoins/tables.py::_communications` (`tables.py:937-948`) builds its `ended` cutoff strictly from `terms[terms.cancel_day >= 0]` (omitting non-renewed policies!) and does not suppress `Revised Renewal Offer` letters whose date `cal.next_business` (`tables.py:929`) pushed past `expiration_date`. [Billing notices][billing_notices] · [Communications][comms] · [Dictionary][dict_pol]

When a household triggers an endorsement near the end of its final non-renewed term, the standalone `Endorsement` bill falls due 20 days later — *after* the policy has already expired — and paying it late generates both a `Past Due Notice` and a **`Notice of Cancellation` threatening to cancel a policy that expired up to 26 days earlier**. Separately, a weekend `revised_day` right before a non-renewed expiration gets shifted onto the Monday after expiration for paper-mail households, mailing a `Revised Renewal Offer` after the renewal date has passed.

| Post-expiration contacts on non-renewed policies | Default | Seed 101 |
| --- | ---: | ---: |
| `Notice of Cancellation` after policy expired | 4 (up to 26 days after) | 7 (up to 14 days after) |
| `Revised Renewal Offer` mailed after policy expired | 2 (1 day after) | 5 (1–2 days after) |
| `Past Due Notice` after policy expired (late endorsement bills) | 6 (up to 24 days after) | 11 (up to 25 days after) |

Decisive examples: default `policy_id = 218981` expired on `2022-09-17` (`Insured Did Not Renew`), was billed `$15.13` on `2022-09-16` for an endorsement due `2022-10-06` (paid `2022-10-20`), and received `CM001809409` (`Past Due Notice`, `2022-10-11`) and `CM001811684` (`Notice of Cancellation`, `2022-10-13`, 26 days after expiration); seed 101 `policy_id = 182315` expired on `2022-09-05` and received `CM001792290` (`Notice of Cancellation`) on `2022-09-19` (14 days after expiration); seed 101 `policy_id = 198866` expired on `2022-02-20` and was mailed `CM001586708` (`Revised Renewal Offer`) on `2022-02-22`.

**Implementation and acceptance.** In `billing._notices`, never emit `Notice of Cancellation` on or after a policy's expiration date when the policy did not renew (a `Past Due Notice` on an unpaid endorsement balance may still be sent if desired, or suppressed alongside `Notice of Cancellation` — document the chosen rule). In `tables._communications`, keep `Revised Renewal Offer` letters on or before `renewal_effective_date` (use `cal.prev_business` or cap before expiration) and suppress any `Notice of Cancellation` on or after a non-renewed policy's `expiration_date`. Add a validator check and unit test verifying `0` `Notice of Cancellation` and `0` `Revised Renewal Offer` contacts strictly after a policy's last day of cover.

## 7. Analytics-only gaps in `scripts/readme_figures.py` and `scripts/package_release.py`

PR #25 fixed the term-level payment-plan and insurance-score joins in `compare_real_data.py`, `readme_figures.py`, and `validate.py`, while `README.md:535-543` explicitly instructs analysts to use `exposure` for historical attributes. Five analytics/reporting defects remain in `scripts/readme_figures.py` and `scripts/package_release.py` (none require table changes): [README figures][figures] · [Release packager][packager] · [README][readme] · [Policies dictionary][dict_pol] · [Claims dictionary][dict_cf]

1. **Latest-status `annual_mileage` join (`readme_figures.py:134, 141`).** Joins `insured_vehicle.annual_mileage` instead of `exposure.rated_annual_mileage` onto historical exposure rows and telematics windows. `51,954` of `455,212` exposure rows on default (`52,039` of `455,218` on seed 101) disagree — with `23,835` / `23,905` crossing the `<5k / 5k–16k / 16k+` README mileage bands — and `7,405` of `53,312` (`13.9%`) covered telematics windows on default (`6,933` of `52,793`, `13.1%`, on seed 101) disagree with `rated_annual_mileage` at `period_start_date`.
2. **Latest-status `multi_policy` join (`readme_figures.py:210, 217`).** Joins `policy.multi_policy` instead of `exposure.multi_policy_discount` (`15,872` default / `16,435` seed-101 rows disagree).
3. **`ROADSIDE` calls mixed into claim-retention figures (`readme_figures.py:339, 346`).** Includes `6,845` / `6,936` roadside calls when reporting termination rates and renewal offer rates after a claim — contradicting `site/dictionary/claims_finance.toml:19` (*"Leave it out when counting accidents or claims that signal risk: ... does not make a customer likelier to leave"*) and `validate.py:1639` (which already filters `cause_of_loss != "ROADSIDE"`). Excluding `ROADSIDE` moves the annualized termination ratio substantially, from `1.46×` to `1.64×` on default (`1.45×` to `1.64×` on seed 101).
4. **`Declined` quotes included in independent-agent competitive bind rates (`readme_figures.py:179`).** Includes `1,840` default / `1,895` seed-101 declined prospects that never received an offer, lowering below/above-competitor bind rates by ~1.4 / 0.5 points.
5. **In-force policy and driver undercount at valuation (`package_release.py:46`, `readme_figures.py:98` vs `335`, `README.md:216-217`).** Filtering `policy.policy_status == "In Force"` omits `10` policies (`17` drivers) on default and `11` policies (`26` drivers, `1` excluded) on seed 101 that received a December 2026 `Company Non-Renewal` notice for a January/February 2027 expiration and remain actively covered on `2026-12-31`. Consequently, `README.md` contradicts itself on adjacent lines (`22,648` policies in force at 2026 year-end on line 216 versus `22,638` policies in force on the valuation date on line 217). Note that `site/dictionary/policies.toml:16` intentionally documents `policy_status` flipping on the notice date, so either fix `package_release.py` and `readme_figures.py:98` to count active coverage on `valuation` from `policy_term` (an analytics-only fix) or decide whether `policy_status` itself should stay `In Force` until `expiration_date <= valuation`.

| Analytics metric (current → corrected) | Default | Seed 101 |
| --- | ---: | ---: |
| Exposure rows where `veh.annual_mileage != ex.rated_annual_mileage` (band crossings) | 51,954 (23,835) | 52,039 (23,905) |
| Mileage ELR `<5,000` / `16,000+` | 63.3% / 77.6% → 62.5% / 78.1% | 62.6% / 76.2% → 61.7% / 76.8% |
| Covered telematics periods (`>=45d`) with wrong mileage (`>1` share) | 7,405 of 53,312 (65.8% → 66.3%) | 6,933 of 52,793 (65.6% → 66.2%) |
| Exposure rows where `pol.multi_policy != ex.multi_policy_discount` (`Y` ELR) | 15,872 (71.2% → 71.4%) | 16,435 (70.0% → 70.2%) |
| Annualized policy termination ratio with vs without a claim (with → excl `ROADSIDE`) | 1.46× → 1.64× | 1.45× → 1.64× |
| Renewal offer acceptance rate after a claim (with → excl `ROADSIDE`) | 87.4% → 85.8% | 87.7% → 85.9% |
| IA bind rate below / above competitor (with → excl `Declined`) | 34.5% / 12.4% → 35.9% / 12.9% | 33.8% / 12.2% → 35.2% / 12.8% |
| Policies / drivers in force on `2026-12-31` (`policy_status` → `policy_term`) | 22,638 / 39,220 → 22,648 / 39,237 | 22,722 / 39,287 → 22,733 / 39,313 |

**Implementation and acceptance.** In `scripts/readme_figures.py`, read `rated_annual_mileage` and `multi_policy_discount` directly from `exposure` (matching telematics periods to their covering `exposure` row at `period_start_date`, noting pre-extract 2020–2021 scores separately or matching to the vehicle's earliest exposure row), filter `clm.cause_of_loss != "ROADSIDE"` in the claim-retention block, filter `quote_status != "Declined"` in the competitive-bind block (or label it explicitly as all quotes including declines), and reconcile the in-force policy/driver counts across `scripts/package_release.py`, `scripts/readme_figures.py`, and `README.md`. Refresh `README.md` figures after updating the scripts.

## Run the checks

Use a clean checkout of the audited commit and fresh output directories.

```sh
git fetch origin main
git worktree add --detach ../audit-86cfc11 86cfc1173b2ebe1d87272f666f2cfc1698ea2b03
cd ../audit-86cfc11
python3 -m pip install -r requirements.txt
python3 generate.py --out ../book-default
python3 generate.py --seed 101 --out ../book-101
python3 validate.py --out ../book-default
python3 validate.py --out ../book-101
python3 -m unittest discover -s tests
python3 scripts/compare_real_data.py --synthetic ../book-default
python3 scripts/compare_real_data.py --synthetic ../book-101
python3 scripts/reserve_diagnostics.py ../book-default ../book-101 --markdown
python3 scripts/readme_figures.py --out ../book-default
```

To reproduce all seven findings and Controlled Fixtures A–D on either generated book, save the following script as `audit_replay.py` and run `python3 audit_replay.py PATH_TO_GENERATED_BOOK` from the repository root.

```python
"""Run from the repository root with: python3 audit_replay.py PATH_TO_GENERATED_BOOK."""
import sys
from pathlib import Path
import numpy as np
import pandas as pd

sys.path.insert(0, str(Path.cwd()))
from autoins import claim_files, claims, config as C, ledger, refdata, reserving, simulate, truth

book = Path(sys.argv[1])
def read(table):
    p = book / (table + ".csv")
    return pd.read_csv(p, keep_default_na=False, na_values=[""], low_memory=False)

pol, term, drv, veh = read("policy"), read("policy_term"), read("driver"), read("insured_vehicle")
ex, tx, off, q = read("exposure"), read("premium_transaction"), read("renewal_offer"), read("quote")
clm, feat, pay, res = read("claim"), read("claim_feature"), read("claim_payment"), read("claim_reserve_transaction")
siu, cc, score, ibnr = read("siu_referral"), read("customer_contact"), read("telematics_score"), read("ibnr_estimate")
ft = read("answer_key/claim_feature_truth").set_index("claim_feature_id")
et = read("answer_key/exposure_truth")
vt = read("answer_key/insured_vehicle_truth")
cal = refdata.load(C.Config()).cal

# 1. Pre-settlement total-loss case reserves leaking future replacement tax & fees.
tl = feat[(feat.total_loss == "Y") & feat.coverage_code.isin(["COLL", "COMP", "UMPD"])].merge(
    clm[["claim_id", "exposure_id"]], on="claim_id"
).merge(ex[["exposure_id", "vehicle_value", "collision_deductible", "comprehensive_deductible"]], on="exposure_id")
ded = np.where(tl.coverage_code == "COLL", tl.collision_deductible,
               np.where(tl.coverage_code == "COMP", tl.comprehensive_deductible, 250))
tl["base_cap"] = np.maximum(np.where(tl.coverage_code == "UMPD", np.minimum(tl.vehicle_value, 15000), tl.vehicle_value) - ded, 0)
tl["tax_paid"] = tl.claim_feature_id.map(pay[pay.transaction_type == "Tax and Fees"].groupby("claim_feature_id").amount.sum()).fillna(0.0)
tl["ded_reimb"] = tl.claim_feature_id.map(pay[pay.transaction_type == "Deductible Reimbursement"].groupby("claim_feature_id").amount.sum()).fillna(0.0)
tl["settle_date"] = tl.claim_feature_id.map(pay[pay.transaction_type == "Final Payment"].groupby("claim_feature_id").payment_date.min())
tl["ult_paid"] = tl.claim_feature_id.map(ft.ultimate_paid_loss)
tl["taxed_ult"] = (tl.tax_paid > 0) | ((tl.ult_paid - tl.ded_reimb) > tl.base_cap + 15)
rl = res[res.reserve_type == "Loss"].merge(
    tl[["claim_feature_id", "settle_date", "base_cap", "tax_paid", "ded_reimb", "ult_paid", "taxed_ult"]], on="claim_feature_id")
pre = rl[(rl.outstanding_reserve > 0) & (rl.settle_date.isna() | (rl.transaction_date < rl.settle_date))].copy()
pre["over"] = pre.outstanding_reserve - pre.base_cap
pre["non50"] = (np.round(pre.outstanding_reserve * 100).astype(np.int64) % 5000) != 0
pre["exact"] = (pre.outstanding_reserve - (pre.ult_paid - pre.ded_reimb)).abs() < 0.015
pf = pre.sort_values("over", ascending=False).groupby("claim_feature_id").first()
o5, o55 = pf[pf.over > 5], pf[pf.over > 55]
ye_over = []
rs = rl.sort_values(["claim_feature_id", "transaction_date", "reserve_transaction_id"])
for ye in ["2022-12-31", "2023-12-31", "2024-12-31", "2025-12-31", "2026-12-31"]:
    s = rs[rs.transaction_date <= ye].groupby("claim_feature_id").last()
    s = s[(s.outstanding_reserve > 0) & (s.settle_date.isna() | (s.settle_date > ye)) & (s.outstanding_reserve > s.base_cap + 55)]
    ye_over.append((ye, len(s), int(s.taxed_ult.sum()), round(float((s.outstanding_reserve - s.base_cap).sum()), 2)))
print("1. TL pre-settle reserve > base_cap+$5 / +$55:", len(o5), int(o5.taxed_ult.sum()), "/", len(o55), int(o55.taxed_ult.sum()),
      "non-$50 / exact-ult:", int(o5.non50.sum()), int(o5.exact.sum()),
      "unobserved-2027 (+$5 / +$55):", int((o5.tax_paid == 0).sum()), int((o55.tax_paid == 0).sum()))
print("   year-end open > base_cap+$55 (date, n, taxed_ult, excess$):", ye_over)

# 2. sim.account post-offer Address Change corruption (backward multi_policy leak + forward score/company reversion).
addr = ex[ex.change_reason.fillna("").str.contains("Address Change")][
    ["policy_term_id", "coverage_start_date", "multi_policy_discount"]].drop_duplicates(["policy_term_id", "coverage_start_date"])
first_mp = ex.sort_values(["policy_term_id", "coverage_start_date", "endorsement_number"]).groupby("policy_term_id").first().multi_policy_discount
addr["pre_mp"] = addr.policy_term_id.map(first_mp)
m = off.merge(addr, left_on="expiring_policy_term_id", right_on="policy_term_id")
m = m[(m.coverage_start_date > m.offer_date) & (m.coverage_start_date <= m.renewal_effective_date)].copy()
tm = term.set_index("policy_term_id")
m["exp_co"], m["ren_co"] = m.expiring_policy_term_id.map(tm.company_id), m.renewal_policy_term_id.map(tm.company_id)
m["exp_sc"], m["ren_sc"] = m.expiring_policy_term_id.map(tm.insurance_score), m.renewal_policy_term_id.map(tm.insurance_score)
band = lambda s: pd.cut(s, [0, 550, 600, 650, 700, 750, 800, 1000], right=False).astype("string").fillna("no score")
m["review"] = m.ren_co.notna() & ((m.exp_sc.astype("string").fillna("") != m.ren_sc.astype("string").fillna("")) | (m.exp_co != m.ren_co))
m["rate_chg"] = m.ren_co.notna() & ((band(m.exp_sc) != band(m.ren_sc)) | (m.exp_co != m.ren_co))
m["mp_flip"] = m.pre_mp != m.multi_policy_discount
rev = m[m.rate_chg].assign(k1_tno=lambda d: d.renewal_policy_term_id.map(tm.term_number))
later = rev[["policy_id", "k1_tno", "exp_sc", "ren_sc", "exp_co", "ren_co"]].merge(
    off[["renewal_offer_id", "policy_id", "expiring_policy_term_id", "renewal_policy_term_id", "revised_offer_date", "renewal_premium", "outcome"]], on="policy_id")
later["e_tno"] = later.expiring_policy_term_id.map(tm.term_number)
later = later[later.e_tno >= later.k1_tno].copy()
later["e_sc"], later["r_sc"] = later.expiring_policy_term_id.map(tm.insurance_score), later.renewal_policy_term_id.map(tm.insurance_score)
later["e_co"], later["r_co"] = later.expiring_policy_term_id.map(tm.company_id), later.renewal_policy_term_id.map(tm.company_id)
later["e_pl"], later["r_pl"] = later.expiring_policy_term_id.map(tm.payment_plan), later.renewal_policy_term_id.map(tm.payment_plan)
later["r_wp"] = later.renewal_policy_term_id.map(tm.written_premium)
stale = later[(later.e_sc.astype("string").fillna("") == later.ren_sc.astype("string").fillna("")) & (later.e_co == later.ren_co)
              & (later.r_co.isna() | ((later.r_sc.astype("string").fillna("") == later.ren_sc.astype("string").fillna("")) & (later.r_co == later.ren_co)))]
unrev = stale[(stale.outcome == "Renewed") & stale.revised_offer_date.isna() & (stale.e_pl == stale.r_pl)].copy()
cov_cols = ["bi_limit", "pd_limit", "um_limit", "med_pay_limit", "collision_deductible", "comprehensive_deductible",
            "full_glass_coverage", "rental_reimbursement", "towing_and_labor", "umpd_coverage", "gap_coverage",
            "rated_annual_mileage", "rated_primary_use", "multi_policy_discount", "paid_in_full_discount", "telematics_discount_pct"]
tids = set(unrev.expiring_policy_term_id).union(set(unrev.renewal_policy_term_id.dropna().astype(int)))
sig = lambda df: df.groupby("policy_term_id")[cov_cols].apply(lambda d: tuple(sorted(d.fillna("").astype(str).itertuples(index=False, name=None))))
ex_sub = ex[ex.policy_term_id.isin(tids)]
sig_end = sig(ex_sub.sort_values(["policy_term_id", "insured_vehicle_id", "endorsement_number"]).groupby(["policy_term_id", "insured_vehicle_id"]).tail(1))
sig_beg = sig(ex_sub[ex_sub.endorsement_number == 0])
unrev = unrev[unrev.expiring_policy_term_id.map(sig_end) == unrev.renewal_policy_term_id.map(sig_beg)]
diff = (unrev.renewal_premium - unrev.r_wp).abs()
print("2. Post-offer moves:", len(m), "review_changed:", int(m.review.sum()), "rate_chg:", int(m.rate_chg.sum()),
      "backward mp_flip+review:", int((m.review & m.mp_flip).sum()),
      "downstream identical unrevised mismatched:", int((diff > 0.05).sum()), "of", len(unrev),
      f"max=${diff.max():,.2f}" if len(diff) else "")

# 3. SIU close-date lookahead, 1-business-day spike, multi-year files, and open files on closed claims.
lp = pay[(pay.payment_type == "Loss") & (pay.amount > 0) & ~pay.transaction_type.isin(["Void", "Reissue", "Unclaimed Property Remittance"])]
s = siu.merge(clm[["claim_id", "claim_status", "close_date"]], on="claim_id").merge(
    lp.groupby("claim_id").payment_date.min().rename("first_pay"), on="claim_id", how="left")
sc_cl = s[s.closed_date.notna()].copy()
sc_cl["dur"] = (pd.to_datetime(sc_cl.closed_date) - pd.to_datetime(sc_cl.referral_date)).dt.days
fp = sc_cl[sc_cl.first_pay.notna()].copy()
bd = np.busday_count(pd.to_datetime(fp.closed_date).to_numpy().astype("M8[D]"),
                     pd.to_datetime(fp.first_pay).to_numpy().astype("M8[D]"), holidays=refdata.HOLIDAYS)
retro = fp[(fp.closed_date.str[:7] < fp.first_pay.str[:7]) & (bd == 1)]
print("3. SIU closed/open:", len(sc_cl), len(s) - len(sc_cl), "max_dur_days:", int(sc_cl.dur.max()),
      "pre-pay closes (all / exactly 1 bday):", int((fp.closed_date < fp.first_pay).sum()), int((bd == 1).sum()),
      "retro_month_end:", len(retro), "open_on_closed_claim:", int((s.closed_date.isna() & (s.claim_status == "Closed")).sum()),
      "referred_on_or_after_first_pay:", int((s.first_pay.notna() & (s.referral_date >= s.first_pay)).sum()))

# 4. Lease buyouts still Leased, post-policy-end Returned, and exposure GAP after cash buyout.
vm = veh.merge(vt, on="insured_vehicle_id")
buyouts = vm[vm.lease_end.isin(["Purchased", "Purchased with a Loan"])]
rem_after = buyouts[(buyouts.ownership == "Leased") & buyouts.removed_date.notna() & (buyouts.removed_date >= buyouts.lease_end_date)]
last_t = term.sort_values(["policy_id", "term_number"]).groupby("policy_id").tail(1).set_index("policy_id")
pol_end = last_t.cancel_date.where(last_t.cancel_date.notna(), last_t.expiration_date.where(last_t.nonrenewal_reason.notna(), "9999-12-31"))
vm["pol_end"] = vm.policy_id.map(pol_end)
post_end_ret = vm[(vm.lease_end == "Returned") & (vm.lease_end_date > vm.pol_end)]
cash_ids = vm.loc[vm.lease_end == "Purchased", ["insured_vehicle_id", "lease_end_date"]]
cash_gap = ex.merge(cash_ids, on="insured_vehicle_id")
cash_gap = cash_gap[(cash_gap.gap_coverage == "Y") & (cash_gap.coverage_start_date >= cash_gap.lease_end_date)]
print("4. Buyouts still Leased:", int((buyouts.ownership == "Leased").sum()), "of", len(buyouts),
      "removed_after_buyout_still_Leased:", len(rem_after),
      "post_policy_end_Returned:", len(post_end_ret), "cash_buyout_gap_rows:", len(cash_gap))

# 5. reserving.coverage_legs truncation invariance across historical year-ends.
cut_res = []
for cut in ["2022-12-31", "2023-12-31", "2024-12-31", "2025-12-31"]:
    cal_c = refdata.load(C.Config(valuation=cut)).cal
    Tc = {"policy_term": term, "underwriting_company": read("underwriting_company"),
          "premium_transaction": tx[tx.processed_date <= cut].copy(), "exposure": ex[ex.rating_date <= cut].copy(),
          "claim": clm[clm.report_date <= cut].copy(), "claim_feature": feat[feat.open_date <= cut].copy(),
          "claim_payment": pay[pay.payment_date <= cut].copy(),
          "claim_reserve_transaction": res[res.transaction_date <= cut].copy()}
    ib_c = reserving.build(C.Config(valuation=cut), cal_c, Tc)["ibnr_estimate"].sort_values(["accounting_period", "company_id", "coverage_group", "accident_year"]).reset_index(drop=True)
    ib_o = ibnr[ibnr.accounting_period <= cut[:7]].sort_values(["accounting_period", "company_id", "coverage_group", "accident_year"]).reset_index(drop=True)
    ep_d, ib_d = (ib_o.earned_premium - ib_c.earned_premium).abs(), (ib_o.ibnr_estimate - ib_c.ibnr_estimate).abs()
    cut_res.append((cut, int((ep_d > 0.01).sum()), round(float(ep_d.max()), 2), round(float(ib_d.max()), 2)))
print("5. IBNR year-end truncation (cut, ep_diffs, max_ep$, max_ibnr$):", cut_res)

# 6. Post-expiration Notice of Cancellation and Revised Renewal Offer on non-renewed policies.
nr_end = last_t.loc[last_t.cancel_date.isna() & last_t.nonrenewal_reason.notna(), "expiration_date"]
cc_nr = cc.assign(nr_end=cc.policy_id.map(nr_end))
cc_nr = cc_nr[cc_nr.nr_end.notna() & (cc_nr.contact_date > cc_nr.nr_end)]
print("6. Post-expiration contacts on non-renewed policies:",
      cc_nr[cc_nr.purpose.isin(["Notice of Cancellation", "Revised Renewal Offer", "Past Due Notice"])].purpose.value_counts().to_dict())

# 7. Remaining snapshot joins, ROADSIDE/Declined contamination, and in-force policy count gap.
t_eff, t_exp = pd.to_datetime(ex.policy_term_id.map(tm.effective_date)), pd.to_datetime(ex.policy_term_id.map(tm.expiration_date))
ep_row = ex.total_premium * (pd.to_datetime(ex.coverage_end_date).clip(upper=pd.Timestamp("2027-01-01"))
                             - pd.to_datetime(ex.coverage_start_date).clip(lower=pd.Timestamp("2022-01-01"))).dt.days.clip(lower=0) / (t_exp - t_eff).dt.days.clip(lower=1)
j = ex.assign(ep=ep_row).merge(et[["exposure_id", "expected_loss_total"]], on="exposure_id")
jv = j.merge(veh[["insured_vehicle_id", "annual_mileage"]], on="insured_vehicle_id")
jm = j.merge(pol[["policy_id", "multi_policy"]], on="policy_id")
sc45 = score[score.days_monitored >= 45].merge(veh[["insured_vehicle_id", "annual_mileage"]], on="insured_vehicle_id")
sc_cov = sc45.merge(ex[["insured_vehicle_id", "coverage_start_date", "coverage_end_date", "rated_annual_mileage"]], on="insured_vehicle_id")
sc_cov = sc_cov[(sc_cov.coverage_start_date <= sc_cov.period_start_date) & (sc_cov.period_start_date < sc_cov.coverage_end_date)]
eff_t, end_t = pd.to_datetime(term.effective_date), pd.to_datetime(term.cancel_date.fillna(term.expiration_date))
val = pd.Timestamp("2026-12-31")
done_t = term[end_t <= val]
lost_t = done_t.cancel_date.notna() | done_t.nonrenewal_reason.notna()
yrs_t = (end_t[done_t.index] - eff_t[done_t.index]).dt.days / 365.25
ann = lambda mask: 1 - np.exp(-lost_t[mask].sum() / yrs_t[mask].sum())
h_all, h_nr = done_t.policy_term_id.isin(clm.policy_term_id), done_t.policy_term_id.isin(clm.loc[clm.cause_of_loss != "ROADSIDE", "policy_term_id"])
ql = q[q.quote_status != "Superseded"]
ia = ql[(ql.distribution_channel == "Independent Agent") & ql.competitor_annual_premium.notna()]
live_st = set(pol.loc[pol.policy_status == "In Force", "policy_id"])
live_tm = set(term.loc[(eff_t <= val) & (end_t > val), "policy_id"])
print("7. Snapshot mileage/multi_policy rows differing:", int((jv.annual_mileage != jv.rated_annual_mileage).sum()),
      int((jm.multi_policy != jm.multi_policy_discount).sum()),
      "telematics_cov_diff:", int((sc_cov.annual_mileage != sc_cov.rated_annual_mileage).sum()), "of", len(sc_cov))
print("   Claim retention ratio (with -> excl ROADSIDE):", round(ann(h_all) / ann(~h_all), 3), "->", round(ann(h_nr) / ann(~h_nr), 3),
      "IA declined:", int((ia.quote_status == "Declined").sum()),
      "in-force policy_status -> policy_term:", len(live_st), "->", len(live_tm))

# Controlled fixtures (book-independent logic proofs for Findings 3, 4, and 5).
cal1, cal2 = refdata.load(C.Config(valuation="2025-12-31")).cal, refdata.load(C.Config(valuation="2026-12-31")).cal
V1, pay1 = cal1.valuation_day, int(cal2.next_business(cal1.valuation_day + 1))
emp_f = pd.DataFrame({"emp": [0], "title": ["SIU Investigator"], "start": [-100], "end": [-1]})
c_f = pd.DataFrame({"claim_id": [1], "siu_day": [V1 - 200], "peril": ["AF_MV"], "report_day": [V1 - 210], "day": [V1 - 211]})
f_f = pd.DataFrame({"claim_id": [1], "cvg": ["BI"], "open_day": [V1 - 210], "close_day": [pay1 + 5],
                    "reopen_day": [claims.NO_DAY], "final_close_day": [pay1 + 5], "paid_day": [pay1]})
s1 = claim_files.siu_files(C.Config(seed=1, valuation="2025-12-31"), cal1, emp_f, c_f, f_f, np.array([True]), np.array([pay1 + 5]))
s2 = claim_files.siu_files(C.Config(seed=1, valuation="2026-12-31"), cal2, emp_f, c_f, f_f, np.array([False]), np.array([pay1 + 5]))
print("Fixture A (SIU cutoff): V1 closed/outcome =", int(s1.closed.iloc[0]), repr(s1.outcome.iloc[0]),
      "-> V2 =", cal2.date(s2.closed.iloc[0]), repr(s2.outcome.iloc[0]))

mat = int(truth.months_later(cal, 0, 36))
v_cash = {"ownership": np.array(["Leased"], dtype=object), "loan_start": np.array([0]), "loan_months": np.array([36]),
          "loan_apr": np.array([0.06]), "loan_amount": np.array([30000.0]), "loan_balloon": np.array([18000.0]),
          "loan_end": np.array([mat]), "lease_end": np.array([truth.LEASE_BOUGHT]), "lease_until": np.array([mat]),
          "buy_months": np.array([0]), "buy_apr": np.array([0.0]), "has_gap": np.array([True]), "pol": np.array([0])}
b_cash = float(truth.loan_balance(v_cash, np.array([0]), np.array([mat + 30]), cal)[0])
v_loan = {**{k: a.copy() for k, a in v_cash.items()}, "lease_end": np.array([truth.LEASE_BOUGHT_LOAN]),
          "buy_months": np.array([48]), "buy_apr": np.array([0.09])}
d_loan = int(truth.months_later(cal, mat, 6)) + 5
b_loan = float(truth.loan_balance(v_loan, np.array([0]), np.array([d_loan]), cal)[0])
ns = type("S", (), {"st": type("ST", (), {"v": {k: a.copy() for k, a in v_loan.items()}, "p": {"score_z": np.zeros(1)}})(),
                    "ref": type("R", (), {"cal": cal})()})()
_, owed_loan = simulate._lender_interest(ns, pd.DataFrame({"occ": [1], "veh": [0], "day": [d_loan]}), pd.DataFrame({"occ": [1], "total": [True]}))
print(f"Fixture B/C (Buyout GAP, ACV=$15k): cash truth_gap=${float(truth.gap_shortfall(b_cash, 15000.0)):,.2f} (true=$0.00); "
      f"loan truth_gap=${float(truth.gap_shortfall(b_loan, 15000.0)):,.2f} (true=${float(truth.gap_shortfall(owed_loan[0], 15000.0)):,.2f})")

P3 = reserving.Periods(refdata.load(C.Config(valuation="2022-03-31")).cal)
pt_f = pd.DataFrame({"policy_term_id": [1], "effective_date": ["2022-01-01"], "expiration_date": ["2022-07-01"]})
ex_jan = pd.DataFrame([{"policy_term_id": 1, "coverage_start_date": "2022-01-01", "coverage_end_date": "2022-07-01", "rating_date": "2021-12-01", "bi_premium": 300.0, "pd_premium": 200.0, "collision_premium": 500.0},
                       {"policy_term_id": 1, "coverage_start_date": "2022-01-01", "coverage_end_date": "2022-07-01", "rating_date": "2021-12-01", "bi_premium": 100.0, "pd_premium": 100.0, "collision_premium": 800.0}])
ex_feb = pd.DataFrame([{"policy_term_id": 1, "coverage_start_date": "2022-01-01", "coverage_end_date": "2022-07-01", "rating_date": "2022-02-10", "bi_premium": 330.0, "pd_premium": 220.0, "collision_premium": 550.0}])
tx_jan = pd.DataFrame([{"policy_term_id": 1, "transaction_type": "Renewal", "effective_date": "2022-01-01", "processed_date": "2021-12-01", "written_premium": 2000.0, "waived_premium": 0.0}])
tx_feb = pd.concat([tx_jan, pd.DataFrame([{"policy_term_id": 1, "transaction_type": "Endorsement", "effective_date": "2022-01-01", "processed_date": "2022-02-10", "written_premium": -900.0, "waived_premium": 0.0}])], ignore_index=True)
l_jan = (reserving.coverage_legs(P3, {"policy_term": pt_f, "exposure": ex_jan, "premium_transaction": tx_jan}, ledger.accounting_day(P3.day(tx_jan.effective_date), P3.day(tx_jan.processed_date))) / 100)[0].tolist()
l_feb = (reserving.coverage_legs(P3, {"policy_term": pt_f, "exposure": ex_feb, "premium_transaction": tx_feb}, ledger.accounting_day(P3.day(tx_feb.effective_date), P3.day(tx_feb.processed_date))) / 100)[0].tolist()
print("Fixture D (coverage_legs late write-off): Jan legs =", l_jan, "-> Feb legs =", l_feb)
```

[main]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/tree/86cfc1173b2ebe1d87272f666f2cfc1698ea2b03
[pr25]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/pull/25
[response]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/86cfc1173b2ebe1d87272f666f2cfc1698ea2b03/docs/review_response.md#L13-L112
[changelog]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/86cfc1173b2ebe1d87272f666f2cfc1698ea2b03/CHANGELOG.md
[samples]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/86cfc1173b2ebe1d87272f666f2cfc1698ea2b03/scripts/make_samples.py
[validate]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/86cfc1173b2ebe1d87272f666f2cfc1698ea2b03/validate.py
[runoff]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/86cfc1173b2ebe1d87272f666f2cfc1698ea2b03/scripts/reserve_diagnostics.py
[benchmarks]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/86cfc1173b2ebe1d87272f666f2cfc1698ea2b03/docs/benchmarks.md
[limitations]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/86cfc1173b2ebe1d87272f666f2cfc1698ea2b03/docs/limitations.md
[comparison]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/86cfc1173b2ebe1d87272f666f2cfc1698ea2b03/docs/real_data_comparison.md
[claims_res]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/86cfc1173b2ebe1d87272f666f2cfc1698ea2b03/autoins/claims.py#L432-L523
[claims_cap]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/86cfc1173b2ebe1d87272f666f2cfc1698ea2b03/autoins/claims.py#L867-L875
[val_cap]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/86cfc1173b2ebe1d87272f666f2cfc1698ea2b03/validate.py#L1153-L1165
[test_tax]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/86cfc1173b2ebe1d87272f666f2cfc1698ea2b03/tests/test_audit_v1115.py#L135-L151
[dict_cf]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/86cfc1173b2ebe1d87272f666f2cfc1698ea2b03/site/dictionary/claims_finance.toml
[dict_pol]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/86cfc1173b2ebe1d87272f666f2cfc1698ea2b03/site/dictionary/policies.toml
[sim_hist]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/86cfc1173b2ebe1d87272f666f2cfc1698ea2b03/autoins/simulate.py#L140-L178
[sim_loop]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/86cfc1173b2ebe1d87272f666f2cfc1698ea2b03/autoins/simulate.py#L393-L396
[sim_eval]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/86cfc1173b2ebe1d87272f666f2cfc1698ea2b03/autoins/simulate.py#L1625-L1629
[sim_move]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/86cfc1173b2ebe1d87272f666f2cfc1698ea2b03/autoins/simulate.py#L2360-L2366
[sim_rev]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/86cfc1173b2ebe1d87272f666f2cfc1698ea2b03/autoins/simulate.py#L2552-L2592
[siu]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/86cfc1173b2ebe1d87272f666f2cfc1698ea2b03/autoins/claim_files.py#L440-L476
[siuval]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/86cfc1173b2ebe1d87272f666f2cfc1698ea2b03/validate.py#L2912-L2952
[siutest]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/86cfc1173b2ebe1d87272f666f2cfc1698ea2b03/tests/test_claim_files.py#L307-L333
[loan]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/86cfc1173b2ebe1d87272f666f2cfc1698ea2b03/autoins/truth.py#L244-L261
[exp_gap]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/86cfc1173b2ebe1d87272f666f2cfc1698ea2b03/autoins/truth.py#L647-L648
[sim_gap]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/86cfc1173b2ebe1d87272f666f2cfc1698ea2b03/autoins/truth.py#L1005-L1017
[sim_order]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/86cfc1173b2ebe1d87272f666f2cfc1698ea2b03/autoins/simulate.py#L849
[lender_int]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/86cfc1173b2ebe1d87272f666f2cfc1698ea2b03/autoins/simulate.py#L990-L1014
[buyouts]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/86cfc1173b2ebe1d87272f666f2cfc1698ea2b03/autoins/simulate.py#L1963-L1988
[lease_shown]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/86cfc1173b2ebe1d87272f666f2cfc1698ea2b03/autoins/tables.py#L497-L505
[reserving]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/86cfc1173b2ebe1d87272f666f2cfc1698ea2b03/autoins/reserving.py#L145-L220
[test_legs]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/86cfc1173b2ebe1d87272f666f2cfc1698ea2b03/tests/test_audit_v1116.py#L137-L190
[billing_notices]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/86cfc1173b2ebe1d87272f666f2cfc1698ea2b03/autoins/billing.py#L355-L372
[comms]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/86cfc1173b2ebe1d87272f666f2cfc1698ea2b03/autoins/tables.py#L883-L949
[figures]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/86cfc1173b2ebe1d87272f666f2cfc1698ea2b03/scripts/readme_figures.py#L98-L347
[packager]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/86cfc1173b2ebe1d87272f666f2cfc1698ea2b03/scripts/package_release.py#L36-L50
[readme]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/86cfc1173b2ebe1d87272f666f2cfc1698ea2b03/README.md#L216-L217
