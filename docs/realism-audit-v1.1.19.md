# Chicago auto insurance dataset realism audit

**Coding-agent handoff · December 5, 2026 · `main` at `c0b0cf4e5a7bd74d9e55f100392bf946b70a12ee` · post-v1.1.18 / PR #27–#30**

The dataset is in strong shape for teaching personal-auto operations, ratemaking, reserving, claims analytics and insurance accounting. Every v1.1.18 fix from PR #27 replays cleanly on both seeds. Independent rebuilds of the general ledger, Cape Cod bulk reserve (`ibnr_estimate`), quota-share and catastrophe excess-of-loss reinsurance accounts, and monthly agency commission statements match the published tables to the cent on both seeds. All 391 checks in `validate.py` pass with zero warnings, all 52 CSVs in `samples/data/` match the default build's byte prefixes, and the full unit test suite passes (342 passed, 2 skipped, 0 failed).

This audit dug deeper into record-level chronology, hindsight leakage, true point-in-time truncation, billing and reserve mechanics, statutory boundaries, and surrogate-key ordering across both the default run (`seed=20250101`) and an alternate seed (`seed=101`), plus a controlled single-simulation truncation experiment cutting the same population at `2024-12-31` versus `2026-12-31`. Every finding below was checked against [docs/limitations.md][limitations] so intentional documented simplifications are not re-reported unless a bug, hindsight leak or internal contradiction breaks them.

It found **23 defects**:

- **Six high — hindsight leaks, broken point-in-time truncation, billing overlap, reserve-event inconsistency, and a missing new-business vehicle segment.**
  - Bounced monthly EFT drafts receive a `Notice of Cancellation` on the bounce date **only** when the household will later fail to cure and lapse (100% precision and recall).
  - Non-payment cancellations issue a `Final Balance` bill and mark remaining bills `Canceled` the next business day **only** when the policy will not later reinstate — both a 100% hindsight leak and a year-end truncation break.
  - Endorsement and cancellation `processed_date` values are clamped onto `valuation_day` when they would fall in the next year, causing a 3× pileup on December 31, 2026 and breaking point-in-time truncation (proven directly on a single-simulation 2024 vs 2026 cut).
  - Monthly renewal billing overlaps: Installment 2 is issued on or before Installment 1's due date on 42% of monthly renewals (strictly before on 8%), and Monthly EFT renewal first drafts wait 10–27 days past the effective date.
  - Pursued and precautionary BI reserve step-ups and step-downs ignore attorney retention, lawsuits and interim payments (including lawsuits filed and interim loss payments made while the reserve is still nominal, and precautionary reserves cut to nominal after an attorney is retained).
  - PR #27 fixed new-car entry only for mid-term replacements/additions; **new-business** initial vehicles still enter with 0.04% delivery miles and 0.00% Q4 next-model-year cars.
- **Eleven medium — subtle leaks, accounting/actuarial mismatches, stale vehicle states, and workflow/key-ordering artifacts.**
  - Denied `COLL` features open at an exact `$250.00` floor (100% unique fingerprint).
  - Underinsured Motorist (`UIM`) features open within days of the crash with `other_insurer_payment` already populated even while open with `$0` paid.
  - `ibnr_estimate.reported_incurred` includes unreserved `Deductible Reimbursement` pass-throughs without their offsetting `Subrogation Recovery`, causing late upward jumps on 100%-reported Physical Damage years and inflating Cape Cod a priori ratios by +50 to +77 bps.
  - Scheduled loan payoffs are not settled when a vehicle is removed or a policy ends (558 / 524 cars still `Financed` past maturity, mirroring PR #27's lease-buyout fix).
  - Quote revisions removing a driver change quoted and competitor premiums by `$0.00` in 100% of cases, contradicting the data dictionary.
  - Third-party claimant birth years are fixed uniformly to `1945–2005`, causing a +4.2-year mean age drift across 2022–2026 and zero teenage claimants by 2026.
  - Pre-renewal `Notice of Transfer` letters go out to ~19% of policies that already meet company non-renewal rules on the transfer review date, only to be non-renewed 30–45 days later.
  - Insurer-driven renewal adjustments (`affordable_deductible` step-downs and pre-offer loan/lease maturity GAP drops) run after `evaluate_offers` and falsely re-date `policy_term.rating_date = effective_date`.
  - A telematics opt-out off-by-one (`off = 0`) retroactively ends enrollment on the prior offer date while applying a 5%–25% discount across the entire post-opt-out renewal term.
  - Within-day surrogate keys (`claim_id`, `claim_number`, `claim_feature_id`) leak peril and coverage ordering.
  - `policy_term_id` and `exposure_id` are still minted on `offer_date` for accepted renewals only.
- **Six lower — latent investigator lookahead (exposed on seed 101), Illinois 5-year non-renewal boundary timing, mid-year unclaimed-property truncation, Cat XOL subject-premium allocation to PPC, pre-appraisal total-loss flags, and three stale documentation passages.**

| Priority | Finding | What it changes | Where it matters |
| --- | --- | --- | --- |
| 1 · High | Bounced monthly EFT drafts receive `Notice of Cancellation` on `bounce_date` only when the policy will later cancel or reinstate for non-payment (100% hindsight leak) | `customer_contact` | Billing delinquency modeling, retention/lapse prediction, point-in-time extracts |
| 2 · High | Non-payment cancellations issue `Final Balance` and `Canceled` bills on `C+1` only when the policy will not later reinstate (100% hindsight leak + truncation break) | `billing_invoice`, `billing_receipt`, `simulate.py` reinstatement gate | Reinstatement modeling, billing receivables, year-end cutoffs |
| 3 · High | Endorsement and cancellation `processed_date` clamped onto `valuation_day`, creating a 3× Dec 31 pileup and breaking point-in-time truncation | `premium_transaction`, `gl_journal`, `commission_transaction` | Written premium cutoffs, point-in-time truncation invariance |
| 4 · High | Monthly renewal Installment 2 is issued on or before Installment 1's due date on 42% of terms (strictly before on 8%), and Monthly EFT renewal first drafts wait 10+ days | `billing_invoice`, `billing_receipt` | Billing schedules, delinquency timing, EFT cash flow |
| 5 · High | Pursued and precautionary BI reserve step-up/step-down ignores attorney retention, lawsuits and interim loss payments | `claim_reserve_transaction` | Case reserve realism, litigation/severity analytics |
| 6 · High | New-business initial vehicles still almost never enter as new cars (0.04% delivery miles; 0.00% Q4 next-model-year) | `insured_vehicle`, `vehicle_model_year` links, exposures, PD losses | Fleet mix on new business vs mid-term additions, vehicle-age rating |
| 7 · Medium | Denied `COLL` features open at an exact `$250.00` floor — a 100% unique fingerprint | `claim_reserve_transaction` | Coverage-denial / CWP modeling, initial reserve realism |
| 8 · Medium | `UIM` features open within days of the crash with `other_insurer_payment` already populated while open with `$0` paid | `claim_feature` (`open_date`, `other_insurer_payment`) | UIM lifecycle realism, point-in-time knowledge (215 ILCS 5/143a-2) |
| 9 · Medium | `ibnr_estimate.reported_incurred` includes unreserved `Deductible Reimbursement` pass-throughs without offsetting `Subrogation Recovery` | `ibnr_estimate`, `gl_journal` bulk reserve | Actuarial triangles, Cape Cod a priori loss ratios, mature AY stability |
| 10 · Medium | Scheduled loan payoffs are not settled on vehicle removal or policy termination (558 / 524 cars still `Financed` past maturity) | `insured_vehicle` (`ownership`, `lienholder_vendor_id`, `gap_coverage`) | Vehicle finance lifecycle (parallel to PR #27 lease-buyout fix) |
| 11 · Medium | Quote revisions removing a driver change quoted and competitor premiums by `$0.00` in 100% of cases | `quote` (`quoted_annual_premium`, `competitor_annual_premium`) | Quote-funnel price elasticity, consistency with data dictionary |
| 12 · Medium | Third-party claimant birth years fixed uniformly to `1945–2005` (+4.2-year age drift, zero ages 16–19 by 2026) | `claimant.date_of_birth` | Claimant demographics, time-stationarity |
| 13 · Medium | Pre-renewal `Notice of Transfer` mailed to ~19% of company non-renewals whose triggering incident was already known | `customer_contact`, `simulate.py` transfer review | Regulatory notice workflow (215 ILCS 5/143.11b vs 143.17) |
| 14 · Medium | Insurer-driven renewal adjustments (`affordable_deductible` step-downs, pre-offer maturity GAP drops) run after `evaluate_offers` and falsely set `rating_date = effective_date` | `policy_term.rating_date`, `exposure`, `renewal_offer` reconciliation | Offer-to-written reconciliation |
| 15 · Medium | Telematics opt-out off-by-one (`off = 0`) ends enrollment on the prior offer date while applying a 5%–25% discount to the entire post-opt-out renewal term | `telematics_enrollment`, `telematics_score`, `exposure` | Telematics discount eligibility and data-dictionary fidelity |
| 16 · Medium | Within-day surrogate keys (`claim_id`, `claim_number`, `claim_feature_id`) leak peril and coverage ordering | `claim`, `claim_feature` IDs | Surrogate-key hygiene, ML feature leakage |
| 17 · Medium | `policy_term_id` and `exposure_id` still minted on `offer_date` for accepted renewals only | `policy_term`, `exposure` IDs | Surrogate-key hygiene, retention leak on historical cutoffs |
| 18 · Lower | SIU investigator assignment peeks at future close and termination dates (latent on default; exposed on seed 101) | `siu_referral.investigator_employee_id` | Point-in-time staffing assignment |
| 19 · Lower | Illinois 5-year non-renewal protection (`215 ILCS 5/143.19.1`) evaluated on `offer_date` rather than `renewal_effective_date` | `renewal_offer` underwriting decision/reason | Statutory compliance on 5-year anniversary renewals |
| 20 · Lower | `Unclaimed Property Notice` letters gated on `report_day <= V`, breaking mid-year truncation | `customer_contact` | Point-in-time truncation at Jul–Oct cutoffs |
| 21 · Lower | Cat XOL `subject_premium` allocates cost to PPC on 100% gross multi-line premium before 25% Quota Share (~2× its net Comp exposure) | `reinsurance_treaty`, `reinsurance_cession`, `gl_journal` | Reinsurance economics by company |
| 22 · Lower | Pre-appraisal open total losses already expose `owner_retained_salvage='Y'` and `insured_vehicle.removal_reason='Total Loss'` | `claim_feature`, `insured_vehicle` | Point-in-time total-loss handling |
| 23 · Lower | Three stale documentation passages (`README.md` vehicle valuation & license plates; `docs/limitations.md` under-16 claimants) | Documentation only | User expectations |

---

## Verified build and realism evidence

I pulled remote `main` at `c0b0cf4e5a7bd74d9e55f100392bf946b70a12ee` and audited two full 43,368-policy builds covering January 1, 2022 through December 31, 2026 under Python 3.12.16, NumPy 2.5.3 and pandas 3.0.5.

- **Hashes:** both builds reproduced the documented PR #27 content hashes bit for bit (`3e92e80f97e88422` on default as recorded in `CHANGELOG.md` and `docs/review_response.md`; `59ad94ca95169c25` on seed 101 as recorded in `docs/review_response.md`).
- **Samples:** all 52 operational, answer-key and real-data sample CSVs in `samples/data/` match the byte prefixes of the default build (`0` mismatches).
- **Validator:** both builds passed all **391** checks in `validate.py` (`391/391 [ok]`, `0 [FAIL]`, `0 [WARN]`, `ALL CHECKS PASSED`).
- **Unit tests:** all 16 test modules (`tests/test_*.py`) ran **344** tests. **342 passed**, **0 failed**, and **2 were skipped**:
  - `test_parquet_release_keeps_every_row_and_types_the_columns`, because `pyarrow` is not installed;
  - `test_a_denied_claim_closes_at_the_desk` (`test_audit_v1115.BookTest`), because its 2,500-policy fixture book had no denied claim.

| Measure | Default seed 20250101 | Seed 101 |
| --- | ---: | ---: |
| Content hash | `3e92e80f97e88422` | `59ad94ca95169c25` |
| Tables hash / answer-key hash | `d3ddcedd34b749dc` / `2022d931542d2a69` | `2d2288c4bec9ca18` / `c525a72d100ff930` |
| Policy terms | 196,324 | 196,059 |
| Earned car-years | 175,923 | 175,501 |
| Earned premium | \$231.63m | \$220.37m |
| Claims, including roadside calls (roadside) | 30,280 (6,754) | 30,068 (6,907) |
| Claim features | 48,656 | 47,489 |
| Claim payments / reserve transactions | 72,463 / 129,827 | 69,915 / 125,469 |
| Accident-year loss ratio, overall (2022 / 2025 / immature 2026) | 71.0% (84.3% / 64.8% / 63.5%) | 71.2% (85.8% / 59.1% / 67.5%) |
| Special investigation files (closed / open; longest) | 284 (277 / 7; 180 days) | 268 (261 / 7; 180 days) |
| Ending surplus (LFP / LFM / PPC) | \$7.06m / \$27.99m / \$1.96m | \$7.62m / \$24.98m / \$2.62m |
| Lowest month-end surplus (LFP / LFM / PPC) | \$2.72m / \$19.45m / \$0.72m | \$3.16m / \$16.10m / \$0.55m |
| Capital contributions | 10 transfers, \$8.80m | 9 transfers, \$7.10m |

**The v1.1.18 (PR #27) fixes replay cleanly.** Re-running the v1.1.18 audit checks on both seeds confirms every fix holds:

| Check (v1.1.18 replay) | Default | Seed 101 |
| --- | ---: | ---: |
| Offers with early renewal bill or booking (all outcomes) | 0 of 170,352 | 0 of 170,205 |
| Renewal premium processed Dec 2025 / Dec 2026 | \$3.81m / \$4.12m | \$3.68m / \$3.81m |
| At-fault BI initial reserve `<= $3,500` ever paid | 702 of 1,527 | 587 of 1,354 |
| Mid-term purchases bought new (`<= 150` mi) / Q4 next-MY | 27.5% / 1,389 of 7,394 | 27.0% / 1,386 of 7,519 |
| Unrevised renewals rated on offer date differing > \$0.05 | 0 | 0 |
| Injury-unit assignments before first injury feature | 0 | 0 |
| Total losses settled on open day / split settlements over authority | 0 / 0 | 0 / 0 |
| Post-contribution peak NWP / surplus (LFP / LFM / PPC) | 2.98× / 1.44× / 2.96× | 2.99× / 1.58× / 2.95× |
| Loss adjustment expense / earned premium (2022 → 2026) | 11.6% → 9.3% | 12.1% → 9.7% |
| Lease-return replacements bought new / leased again | 85.2% / 42.1% | 85.3% / 45.3% |
| Total-loss rentals > 10d past settlement / late roadside to vendor | 0 / 0 | 0 / 0 |
| Bought-out leases still `Leased` on ended policies | 0 | 0 |
| 72–84m loans on 12+yr cars / loans under \$3,000 | 0 / 0 | 0 / 0 |
| Telematics log(trip length)–log(miles) corr / p99 trips per day | 0.85 / 5.0 | 0.85 / 5.1 |
| `Prior Carrier Report` dated on/after driver `added_date` | 0 | 0 |
| Moved renewals (>= 2022-03-21) with 60+d `Notice of Transfer` | 4,585 of 4,585 | 4,565 of 4,565 |

**What independent rebuilds confirmed clean.**
- **Finance:** independent rebuilds of `ibnr_estimate`, `reinsurance_cession` / `reinsurance_recovery`, `gl_journal`, and `agency_statement` from the operational tables matched the published CSVs with max difference **\$0.0000** across all companies, accounts and months on both seeds.
- **Published README figures:** `scripts/readme_figures.py` reproduced the tables in `README.md` on `c0b0cf4` (e.g., paid COLL average \$6,841, 31.1% total losses averaging \$10,732, repairs \$5,082, salvage 10.6%, subrogation 12.8%, AY loss ratios 84.3% / 77.8% / 71.1% / 64.8% / 63.5%).
- **Reserve runoff (`scripts/reserve_diagnostics.py`):** across both seeds, BI later paid / case reserve starts at 1.49 (1.46–1.52) at 0–3 months and improves monotonically to 1.20 (3–12m), 1.14 (1–2y), and 1.12 (>2y); PD is 1.11, COLL 0.97, COMP 1.14; every coverage revises both up and down.
- **Calibration against Triple-I / ISO national benchmarks (like for like):**

| Coverage | Frequency, default | Severity, default | Frequency, seed 101 | Severity, seed 101 |
| --- | ---: | ---: | ---: | ---: |
| Bodily injury | 1.21× | 0.95× | 1.16× | 1.03× |
| Property damage | 1.17× | 1.04× | 1.14× | 1.06× |
| Collision | 1.37× | 0.95× | 1.30× | 0.97× |
| Comprehensive | 1.21× | 1.01× | 1.19× | 1.06× |

- **Real-data comparison (`scripts/compare_real_data.py`):**

| Measure | Default | Seed 101 | Real data |
| --- | ---: | ---: | ---: |
| GLM Gini (shared factors, claims / cost) | 0.073 / 0.133 | 0.085 / 0.155 | 0.222 / 0.222 |
| Premium Gini (claims / cost) | 0.139 / 0.256 | 0.142 / 0.261 | 0.129 / 0.235 |
| Installment relativity (GLM) | 1.07 | 1.07 | 1.61 |
| Urban relativity (GLM / marginal) | 1.16 / 1.11 | 1.15 / 1.11 | 1.15 / 1.14 |
| Top-1% share of cost | 18.2% | 18.5% | 23.8% |

All real-data structural gaps remain unchanged in kind and are documented in [docs/real_data_comparison.md][real_data_cmp] and [docs/limitations.md][limitations].

---

## 1. Bounced monthly EFT drafts receive `Notice of Cancellation` on `bounce_date` only when the policy will later cancel or reinstate for non-payment

**Priority:** High

**Where it comes from.** In [`autoins/billing.py:304`][bill_missed], `inv["missed"]` marks only the pre-selected terminal missed installment of a term that will later cancel or lapse for non-payment (`(never | held) & (inv.inst - 1 == miss)`). Then in [`autoins/billing.py:403-406`][bill_bounce_noc], every returned EFT draft (`bounce_day <= V`) emits a `Returned Payment Notice` on `bounce_day`, but **only** rows with `rt.missed` also emit a `Notice of Cancellation` on `bounce_day`. Ordinary NSF bounces that will later clear on redraft never get a `Notice of Cancellation` — even though on `bounce_day` the carrier has not attempted the redraft yet and cannot know whether the customer will cure.

**What it does to the data.** Observing whether a `Notice of Cancellation` accompanies a `Returned Payment Notice` on `bounce_date` predicts with **100% precision and 100% recall** whether the bounced EFT draft will cause a non-payment cancellation (or reinstatement after lapse) versus an ordinary paid redraft — days before the redraft attempt even occurs.

| Bounced EFT drafts (2022+) receiving `Notice of Cancellation` on `bounce_date` | Default | Seed 101 |
| --- | ---: | ---: |
| `nonpay_cancel` (standing non-payment cancellation) | 979 / 979 (100.0%) | 1,014 / 1,014 (100.0%) |
| `nonpay_reinstated` (canceled for non-payment, later reinstated) | 275 / 275 (100.0%) | 278 / 278 (100.0%) |
| `ordinary_redraft` (later paid on redraft) | 0 / 5,692 (0.0%) | 0 / 5,684 (0.0%) |
| `open_at_val` (bounce still unresolved at `2026-12-31`) | 0 / 22 (0.0%) | 0 / 27 (0.0%) |
| `other_cancel` (other mid-term cancellation) | 0 / 5 (0.0%) | 0 / 6 (0.0%) |

**Examples.** On default, three policies have an EFT draft bounce on the exact same business day (`2022-01-03`):
- Policy `187445` (term `1768393`, invoice `6072618`, due `2021-12-29`): receives `Returned Payment Notice` on `2022-01-03` and **no** `Notice of Cancellation`; redraft clears on `2022-01-10` with a \$25 fee.
- Policy `111940` (term `1667403`, invoice `6046040`, due `2021-12-26`): receives **both** `Returned Payment Notice` and `Notice of Cancellation` on `2022-01-03`; later cancels for non-payment.
- Policy `246373` (term `1712400`, invoice `6042177`, due `2021-12-24`): receives **both** `Returned Payment Notice` and `Notice of Cancellation` on `2022-01-03`; cancels for non-payment and reinstates on `2022-01-18`.

**Benchmark / Statute.** Under Illinois non-payment notice law (`215 ILCS 5/143.15`), a carrier must mail at least 10 days' notice before canceling for non-payment. In real personal-auto billing operations, carriers follow a deterministic policy rule triggered by the return event itself — either mailing a statutory `Notice of Cancellation` on **every** returned EFT draft (with a cure-by date) or attempting one automatic redraft first and mailing the `Notice of Cancellation` only if the redraft also fails (or after a fixed grace period, e.g. `bounce_day + 5` if still unpaid). Never does the notice decision on `bounce_date` branch on whether the future redraft will succeed.

**Implementation.**
- Choose one non-clairvoyant billing rule in [`autoins/billing.py:403-406`][bill_bounce_noc]:
  - **Option A (cleanest, matches existing 10+ day statutory notice timing):** issue `Notice of Cancellation` on `bounce_day` for **all** returned EFT drafts whose policy is still active on `bounce_day` (not just `rt.missed`), and keep `Returned Payment Notice` on `bounce_day` as well; an ordinary redraft simply cures the notice when paid 3–7 days later.
  - **Option B (redraft-then-notice):** attempt the redraft first on `redraft_day` (for missed drafts too, generating a second returned draft or failed redraft date) and issue `Notice of Cancellation` only on unpaid drafts after the redraft window (ensuring at least 10 days before cancellation per `215 ILCS 5/143.15`).
- Check that `validate.py`'s billing-notice checks (including no notice after cancellation/expiration and 10+ days before non-payment cancellation) still pass under the chosen rule, and add a check confirming that a bounced EFT draft's `Notice of Cancellation` rate does not separate cured redrafts from non-payment cancellations on `bounce_date`.

**Acceptance.** For 2022+ bounced EFT drafts on active policies, the probability of receiving a `Notice of Cancellation` on `bounce_date` is identical for `ordinary_redraft`, `open_at_val`, `nonpay_cancel`, and `nonpay_reinstated` (100% under Option A, or 0% on initial bounce with uniform post-redraft notice under Option B).

---

## 2. Non-payment cancellations issue `Final Balance` and `Canceled` bills on `C+1` only when the policy will not later reinstate

**Priority:** High

**Where it comes from.** Two tightly coupled lines create both a 100% hindsight leak and a year-end truncation break:
1. In [`autoins/simulate.py:497-503`][sim_rein], a non-payment cancellation whose reinstatement date `back` falls on or before `V_DAY` is diverted into `lapse_day`/`back_day` (`cancelled &= ~reinstated`), while one with `back > V_DAY` remains in `cancelled` as a standing cancellation.
2. In [`autoins/billing.py:104`][bill_can], `can = tx[(tx.kind == "Cancellation") & ~_lapse_rows(tx)]` excludes every cancellation that will eventually reinstate — even if reinstatement is 1 to 32 days in the future! Consequently, [`autoins/billing.py:299`][bill_status] marks remaining bills `Canceled` and [`autoins/billing.py:334-345`][bill_fb] issues a `Final Balance` invoice on `C+1` **only** for cancellations that will never reinstate.

**What it does to the data.**
- **100% hindsight leak:** on the business day after a non-payment cancellation (`C+1`), the presence of a `Final Balance` bill (or `Canceled` future installments) tells an analyst with near-100% accuracy whether the policyholder will reinstate over the next 30 days.
- **Broken point-in-time truncation:** a policy canceled on December 28, 2022 that reinstates on January 3, 2023 has **no** `Final Balance` bill in a 2026 extract, yet if the same simulation is cut at `2022-12-31`, `back <= V_DAY` is `False`, so it flips into a standing cancellation and emits a `Final Balance` bill dated `2022-12-29` that retroactively vanishes in a later extract. On default, 2026 Dec 25–31 non-payment cancellations already show an artificial drop in reinstatement rate (`9.5%` vs `22.4%` Jan–Nov) because Jan 2027 reinstatements are truncated into standing cancellations.

| Non-payment cancellations processed `<= 2026-12-25` | Default | Seed 101 |
| --- | ---: | ---: |
| Standing cancels with `Final Balance` within 14d (median lag) | 4,014 / 4,030 (99.6%, 1d) | 4,128 / 4,146 (99.6%, 1d) |
| Standing cancels with `Canceled` installment bills | 4,030 / 4,030 (100.0%) | 4,146 / 4,146 (100.0%) |
| Reinstated cancels with `Final Balance` within 14d | **0 / 1,085 (0.0%)** | **0 / 1,058 (0.0%)** |
| Reinstatement lag from cancellation (median / p90 / max) | 5d / 15d / 32d | 5d / 15d / 32d |
| Reinstatements crossing Dec → Jan (2022–2025) | 13 | 12 |

**Examples.** On default, three policies cancel for non-payment in the final week of December 2022:
- Policy `275723` (term `1925916`, canceled `2022-12-27`, standing): receives `Final Balance` invoice `6827453` (`$224.72`) issued `2022-12-28` (`C+1`).
- Policy `253562` (term `1907574`, canceled `2022-12-28`, reinstated `2023-01-03`): receives **no** `Final Balance` invoice on `2022-12-29`, even though as of `2022-12-31` the carrier does not yet know the customer will pay in January.
- Policy `240281` (term `1892680`, canceled `2022-12-29`, reinstated `2023-01-13`): receives **no** `Final Balance` invoice during the 15 days it stands canceled.

**Benchmark / Statute.** Real personal-auto billing systems do not close out an account to `Final Balance` on `C+1` while a 30-day reinstatement window is still open; they hold the account in `Canceled — Reinstatement Eligible` status until the reinstatement window closes (e.g., `C + 30` days), **or** they issue a closeout bill on `C+1` to *all* non-payment cancellations and void/reverse it upon reinstatement. Either rule is causal and truncation-invariant; deciding on `C+1` using future reinstatement knowledge is neither.

**Implementation.**
- **Recommended (simplest and matches real billing systems):** delay non-payment `Final Balance` issuance (and marking unbilled future installments `Canceled` / writing off final balances) until after the reinstatement window (`C + REINSTATEMENT["window_days"] + 1`, ~31 days) for **all** non-payment cancellations — while still issuing `Final Balance` on `C+1` for insured-request/other cancellations that cannot reinstate.
- Wait to run the reinstatement check without mutating prior-date facts: in [`autoins/simulate.py:497`][sim_rein], a late-December cancellation whose `back > V_DAY` naturally sits canceled at `V_DAY` with **no** `Final Balance` yet because `C + 31 > V_DAY`, so cutting at `2022-12-31` vs `2026-12-31` produces identical invoices and ledger entries through `2022-12-31`.
- Update `validate.py` line `1734` (which checks `Final Balance` timing) and any ledger/billing tests expecting `C+1` on non-payment cancellations.

**Acceptance.** On both seeds, (a) non-payment cancellations standing at `C+1` through `C+30` look indistinguishable in `billing_invoice` from cancellations that later reinstate (0% `Final Balance` before the window closes, or 100% issued and later canceled on reinstatement), and (b) cutting the same simulation at `2022-12-31` or `2024-12-31` produces zero `Final Balance` bills that disappear in the `2026-12-31` extract.

---

## 3. Endorsement and cancellation `processed_date` clamped onto `valuation_day`, creating a 3× Dec 31 pileup and breaking point-in-time truncation

**Priority:** High

**Where it comes from.** The docstring of `_transactions` in [`autoins/tables.py:743-744`][tx_doc] states explicitly: *"most endorsements and cancellations a few days after the change; those not yet processed at the valuation date are not in the extract."* Yet 50 lines later, [`autoins/tables.py:796-798`][tx_end_clamp] and [`autoins/tables.py:816-817`][tx_can_clamp] do the exact opposite — they clamp any endorsement or cancellation whose `effective_date <= V` and `processed > V` backwards onto `max(prev_business(V), effective_date)`:

```python
endorse["processed"] = np.where(
    (endorse.day.to_numpy() <= V_) & (endorse.processed.to_numpy() > V_),
    np.maximum(cal.prev_business(V_), endorse.day.to_numpy()),
    endorse.processed.to_numpy(),
)
```

**What it does to the data.**
- **3× Dec 31, 2026 processing spike:** endorsements processed on the last processing day of each year run `48–57` in 2022–2025, then jump to **`162`** on `2026-12-31` (3.0× normal) on default (`140`, 2.3× on seed 101), while late-December endorsements carried into January drop from `90–141` every prior year to **`0`**. Cancellations show the same boundary spike (`1–3 → 10` default; `1–8 → 17` seed 101).
- **Broken point-in-time truncation (proven directly):** running a single 8,000-policy simulation (`seed=20250101`) and extracting `_transactions` at `V = 2024-12-31` versus `V = 2026-12-31` proves that **22** late-December 2024 endorsements (`$5,494.55` gross absolute premium, `+$104.73` net) were retroactively pulled onto `2024-12-31` in the 2024 cut, whereas in the 2026 cut those same 22 rows carry `processed_date` in `2025-01-03..2025-01-08`. That shifts written premium, commissions, and GL balances across accounting periods depending on when the extract is pulled.

| Metric | Default (2022 / 2023 / 2024 / 2025 / **2026**) | Seed 101 (2022 / 2023 / 2024 / 2025 / **2026**) |
| --- | ---: | ---: |
| Endorsements on year's last processing day | 49 / 57 / 54 / 48 / **162** | 60 / 53 / 73 / 63 / **140** |
| Late-Dec endorsements carried to next Jan | 97 / 141 / 90 / 95 / **0** | 126 / 134 / 113 / 94 / **0** |
| Cancellations on Dec 31 | 1 / 3 / 3 / 3 / **10** | 2 / 1 / 6 / 8 / **17** |
| Late-Dec cancellations carried to next Jan | 7 / 14 / 8 / 7 / **0** | 5 / 13 / 5 / 14 / **0** |

**Examples.** From the controlled 8,000-policy single-simulation truncation check (`V = 2024-12-31` vs `V = 2026-12-31`):
- Term `5568`, `effective_date = 2024-12-30`, amount `-$132.80`: `processed_date = 2024-12-31` in the 2024 cut, but `2025-01-06` in the 2026 cut.
- Term `11908`, `effective_date = 2024-12-29`, amount `+$596.14`: `processed_date = 2024-12-31` in the 2024 cut, but `2025-01-03` in the 2026 cut.

**Benchmark / Statute.** Statutory accounting and real policy-administration extracts never accelerate unkeyed year-end endorsements onto December 31: transactions not yet keyed by December 31 simply appear in January's accounting period (and are absent from a December 31 extract), matching `_transactions`'s own docstring (`tables.py:743-744`).

**Implementation.**
- Remove the `V_` clamping in [`autoins/tables.py:796-798`][tx_end_clamp] and [`autoins/tables.py:816-817`][tx_can_clamp] so endorsements and cancellations with `processed > V` are excluded from `premium_transaction` (and correspondingly excluded from the as-of-`V` view of `exposure`, `insured_vehicle`, `driver`, `policy_term.cancel_date`, `policy_term.term_status`, and `billing_invoice` until processed, just as late-reported total-loss cancellations are already handled via `cancel_known`).
- Keep `written_premium` / `exposure` / `billing` / `gl_journal` reconciliation intact by deriving the extract's as-of-`V` state from transactions with `processed <= V`.
- Add a unit test cutting the same simulated book at `2024-12-31` and `2026-12-31` and asserting that `premium_transaction[processed_date <= 2024-12-31]` is **row-for-row identical** across both cuts.

**Acceptance.** Endorsements processed on `2026-12-31` fall in the normal daily range (`~40–75`, within 1.5× the 2022–2025 last-business-day average), cancellations on `2026-12-31` do not spike, and a single-simulation `2024-12-31` vs `2026-12-31` truncation diff shows `0` endorsements or cancellations whose `processed_date` shifts.

---

## 4. Monthly renewal Installment 2 is issued on or before Installment 1's due date on 42% of terms (strictly before on 8%)

**Priority:** High

**Where it comes from.** In [`autoins/billing.py:41-46`][bill_lead], `ISSUE_LEAD_DAYS = 20` and `RENEWAL_DUE_DAYS = 10` carry the comment: *"short enough that a monthly renewal has one bill out at a time (its second instalment, due on the next anniversary day, is issued ISSUE_LEAD_DAYS ahead, about when the first falls due)."* In [`autoins/billing.py:97-98`][bill_first] and [`autoins/billing.py:112-113`][bill_sched], Installment 1 is due at `s + 10`, while Installment 2 is due on the next monthly anniversary (`s + 28..31`, clamped at month-end) and issued `20` days before that (`s + 8..11`). Because every 30-day month gives `issue(2) = s + 10 == due(1)` and February (28–29 days) or month-end clamping (`Jan 30/31 → Feb 28`) gives `issue(2) = s + 8 or s + 9 < due(1)`, **42% of all monthly renewals have two overlapping bills** before Installment 1 is even due. Worse, [`autoins/billing.py:262`][bill_eft] drafts `Monthly EFT` on `next_business(due)`, so Monthly EFT renewal down payments sit **10 to 27 days** after `effective_date` before drafting — causing 30.2% of Monthly EFT renewals to have Installment 2 issued before Installment 1 is even drafted.

**What it does to the data.** Directly violates the design intent in `billing.py:43-45` and creates unrealistic overlapping invoices and delayed EFT drafting on renewals.

| Monthly renewals with Installments 1 and 2 | Default (`n = 88,011`) | Seed 101 (`n = 87,756`) |
| --- | ---: | ---: |
| `issue_date(Inst 2) < due_date(Inst 1)` (strictly before) | 7,105 (8.1%) | 7,052 (8.0%) |
| `issue_date(Inst 2) <= due_date(Inst 1)` (on or before) | 37,179 (42.2%) | 36,854 (42.0%) |
| `issue_date(Inst 2) < paid_date(Inst 1)` — Monthly EFT | 17,112 / 56,636 (30.2%) | 17,204 / 56,225 (30.6%) |
| `issue_date(Inst 2) < paid_date(Inst 1)` — Monthly Bill | 5,256 / 31,375 (16.8%) | 5,442 / 31,531 (17.3%) |
| Monthly EFT Inst 1 draft lag (`paid_date - effective_date`) | min 10d, med 10d, max 26d | min 10d, med 10d, max 27d |

**Examples.** On default:
- Policy `108996` (term `2269975`, `Monthly EFT`, `effective_date = 2025-01-30`): Installment 1 (`8356584`) is issued `2025-01-30`, due `2025-02-09`, and drafted `2025-02-10`, while Installment 2 (`8375454`) is already issued on `2025-02-08` (due `2025-02-28`).
- Policy `102803` (term `2270464`, `Monthly Bill`, `effective_date = 2025-01-31`): Installment 1 (`8358331`) is issued `2025-01-31` and due `2025-02-10`, while Installment 2 (`8375297`) is issued two days earlier on `2025-02-08`.

**Benchmark.** Personal-auto billing systems (a) draft recurring `Monthly EFT` renewal installments on the renewal effective date (or next business day), not 10 days after coverage begins, and (b) never issue Installment 2 before Installment 1's due date (using either a shorter renewal first-due lead, a shorter installment bill lead such as 15 days, or `issue(j) = max(due(j) - ISSUE_LEAD_DAYS, due(j - 1) + 1)`).

**Implementation.**
- For `Monthly EFT` renewals, set `first_due = s` (drafting on `next_business(s)` like an auto-pay renewal); keep `s + RENEWAL_DUE_DAYS` for mailed `Paid in Full` and `Monthly Bill` renewals (or tighten `RENEWAL_DUE_DAYS` to `7` and/or `ISSUE_LEAD_DAYS` to `15`, or clamp `issue(2) = max(due(2) - ISSUE_LEAD_DAYS, first_due + 1)`).
- Update `validate.py:95, 2930-2931` (`RENEWAL_DUE_DAYS`) and `tests/test_audit_v1118_renewals.py:45, 79-94` to match the updated rule, and add a validator check asserting `issue_date(Inst k+1) > due_date(Inst k)` on all monthly terms.

**Acceptance.** Across both seeds, `issue_date(Inst 2) <= due_date(Inst 1)` is `0` on all monthly renewals, and `Monthly EFT` renewal Installment 1 drafts on `next_business(effective_date)` (median lag `0`–`1` day, max `3`–`4` days across long weekends).

---

## 5. Pursued and precautionary BI reserve step-up and step-down ignore attorney retention, lawsuits and interim loss payments

**Priority:** High

**Where it comes from.** PR #27 introduced `_presentation` in [`autoins/claims.py:528-540`][clm_pres] and wired it into `_reserve_history` ([`autoins/claims.py:607-628`][clm_pres_use]) to remove the v1.1.18 nominal-reserve leak. However, `change` (the day a pursued BI feature steps up from nominal to formula, or a precautionary BI feature steps down from formula to nominal) is drawn independently of `attorney_day`, `suit_day` ([`autoins/claims.py:444-462`][clm_att]), and interim `Partial Payment` dates — bounded only by `settled - 1`.

**What it does to the data.**
- **Attorney retained, suit filed, or loss paid while still on a nominal reserve:** on default, 319 pursued BI features have an attorney on record for a median of 74 days (up to 183 days) before their reserve is raised; **6** have a **lawsuit filed** before their reserve leaves nominal; **29** make an **interim loss payment** before the reserve is raised; and **33** open BI features at `2026-12-31` sit at `<= $3,500` despite an active `attorney_date`.
- **Precautionary BI cut to nominal AFTER an attorney is retained:** 66 closed precautionary BI features on each seed open above `$5,000` and are later slashed to `<= $3,500` ("claimant gave up") *after* `attorney_date` is already on the file.

| At-fault BI reserve vs file events | Default | Seed 101 |
| --- | ---: | ---: |
| Pursued BI opened nominal (`<= $3,500`) then raised (`> $4,000`) | 751 | 624 |
| — `attorney_date < raised_date` (median / max lag) | 319 (74d / 183d) | 263 (75d / 196d) |
| — `suit_date < raised_date` | **6** | **7** |
| — interim `Partial Payment` before `raised_date` | **29** | **37** |
| Open BI at valuation `<= $3,500` with `attorney_date` populated | 33 | 38 |
| Precautionary BI opened `> $5,000`, cut to `<= $3,500` AFTER `attorney_date` | 66 / 1,035 | 66 / 1,004 |

**Examples.** All on default:
- **Suit before raise:** feature `351726` (claim `219233`): opens `2023-08-26` at `$1,950`; attorney retained `2023-08-30`; **lawsuit filed `2023-11-01`**; undergoes a `Reserve Review` on `2023-12-13` that STILL leaves it at `$2,150`; only raises to `$12,150` on `2023-12-15` and `$100,000` on `2024-03-11` (ultimately pays `$100,000`). Feature `286472` (claim `178642`) similarly opens `2022-03-16` at `$1,600`, has `suit_date = 2022-06-07`, reviews at `$1,950` on `2022-06-28`, and only raises to `$11,350` on `2022-07-13`.
- **Interim payment before raise:** feature `274465` (claim `171139`): opens `2021-12-03` at `$1,600`, attorney `2021-12-06`, pays a `$2,400` `Partial Payment` on `2022-01-12` (dropping reserve to `$250`), and only raises to `$5,400` on `2022-02-07` — the day before its `$6,100` `Final Payment`.
- **Cut to nominal after attorney retained:** feature `286292` (claim `178534`): opens `2022-03-14` at `$7,300` with `attorney_date = 2022-03-13`, yet is cut down to `$1,650` on `2022-05-06`.

**Benchmark.** In real casualty claim handling, receiving an attorney letter of representation, a summons/complaint, or issuing an indemnity payment is *the* operational event that proves a claim is being pursued and triggers an immediate reserve review (typically same business day to 5 business days). An adjuster never cuts a represented BI file to a nominal "unpresented" reserve after counsel appears.

**Implementation.**
- In [`autoins/claims.py:528-540`][clm_pres] (`_presentation`):
  - For pursued BI features (`raised`): compute the earliest presentation trigger `trigger = min(attorney_day, suit_day, first_loss_pay_day)` (ignoring `NO_DAY`), and cap `change` at `next_business(trigger)` (or `<= trigger` when `first_loss_pay_day` is the trigger, so the reserve is stepped up on or before the first indemnity payment).
  - For precautionary BI features (`cut`): never schedule a cut to nominal on or after `attorney_day` (either exclude represented precautionary features from `cut`, or ensure `attorney_day` is not assigned to features that are given up on as unpresented).
- Ensure any scheduled periodic `Reserve Review` on or after `trigger` uses the stepped-up estimate rather than the nominal reserve.

**Acceptance.** On both seeds: `suit_date < raised_date` = `0`, interim loss payment before `raised_date` = `0`, `attorney_date` more than 5 business days before `raised_date` = `0`, open BI at valuation `<= $3,500` with `attorney_date` older than 5 business days = `0`, and precautionary BI cut from `> $5,000` to `<= $3,500` after `attorney_date` = `0`.

---

## 6. New-business initial vehicles still almost never enter as new cars (0.04% delivery miles; 0.00% Q4 next-model-year)

**Priority:** High

**Where it comes from.** PR #27 fixed new-car purchases (`NEW_PURCHASE` + `new_model_year`) for mid-term replacements and additions in `simulate.py`, bringing mid-term new-car share from 1.7% to 27.5%. However, initial vehicles for policies written during 2022–2026 are still drawn by `draw_vehicles` in [`autoins/population.py:378-379`][pop_init_veh] without passing `bought_new` (leaving `bought_new = None` at [`autoins/population.py:1012-1015`][pop_draw_my]). As a result, `model_year = min(floor(year_frac - vage + 0.4), floor(year_frac))` can **never** produce a next-model-year car in Q4, and almost never produces a delivery-mile car (`<= 150` miles).

**What it does to the data.** New-business policies written in 2022–2026 have a sharp, artificial structural split from mid-term additions and replacements: shoppers who bind a new policy upon buying a new car at a dealership — one of the largest real-world acquisition triggers for personal auto insurance — are virtually absent.

| Vehicles added 2022–2026 | Default | Seed 101 |
| --- | ---: | ---: |
| **New-business initial cars** (`n`) | 39,005 | 38,810 |
| — delivery miles (`odometer_at_inception <= 150`) | **15 (0.04%)** | **11 (0.03%)** |
| — Q4 (Oct–Dec 2022–2025) next-model-year purchases | **0 / 7,145 (0.00%)** | **0 / 7,177 (0.00%)** |
| **Mid-term additions & replacements** (`n`) | 37,581 | 37,738 |
| — delivery miles (`odometer_at_inception <= 150`) | 27.5% | 27.0% |
| — Q4 (Oct–Dec 2022–2025) next-model-year purchases | 1,389 / 7,394 (18.8%) | 1,386 / 7,519 (18.4%) |

**Examples.** On default, vehicle `869476` joins on a new-business policy on `2022-10-26` with `odometer_at_inception = 78` (`Leased`), yet still carries `model_year = 2022` because `new_model_year` is never invoked for new-business draws; across all 7,145 Q4 new-business vehicles in 2022–2025, not one is the incoming model year.

**Benchmark.** While new-business shoppers switch carriers mostly with their existing fleet (so their delivery-mile share should be lower than mid-term vehicle purchases, where 100% of events are purchases), J.D. Power / LexisNexis shopping studies consistently find that vehicle purchase is a major shopping trigger (~10–15% of new-business binds involve a newly acquired car, implying roughly ~3–5% brand-new delivery-mile cars on new-business policies, and non-zero Q4 incoming-model-year vehicles).

**Implementation.**
- In [`autoins/population.py:378-379`][pop_init_veh] (for post-opening new-business policies, `first_day >= 0`), allow a realistic share (e.g., ~4–6% of new-business primary vehicles, scaled by household income like `NEW_PURCHASE`) to be `bought_new = True`, passing `day` and `bought_new` into `draw_vehicles` so `new_model_year` and delivery-mile odometers apply consistently in Q4 as well.
- Keep the overall in-force fleet mean age (`8.9–9.8` years) and latest two model-year shares (`4%–7%`) within `validate.py`'s existing bands (adjusting `FLEET_AGE` slightly if needed, though a ~4–5% new-business share barely shifts the in-force mean).

**Acceptance.** New-business initial vehicles added in 2022+ show a realistic delivery-mile share (e.g., `2%–8%`, not `0.04%`) and Q4 incoming-model-year vehicles appear in new business as well as mid-term additions, while all `validate.py` fleet-age checks continue to pass.

---

## 7. Denied `COLL` features open at an exact `$250.00` floor — a 100% unique fingerprint

**Priority:** Medium

**Where it comes from.** In [`autoins/claims.py:58`][clm_nom], `NOMINAL_RESERVE = {"BI": 2_500, "PD": 750}` omits `"COLL"`. At [`autoins/claims.py:559`][clm_nom_amt], `nominal_amt` maps missing keys to `0`. At [`autoins/claims.py:614`][clm_den_est], denied features (excluded driver at the wheel) set `est = nominal_amt * exp(0.3 * z) = 0.0`. Finally, [`autoins/claims.py:685`][clm_floor] enforces `RESERVE_FLOOR = 250`, clamping **every** denied `COLL` feature's initial reserve to exact `$250.00`. Meanwhile, non-denied `COLL` features always use `FORMULA_RESERVE["COLL"]` and never land on `$250.00`.

**What it does to the data.** An initial reserve of `$250.00` on a `COLL` feature identifies an excluded-driver coverage denial with **100% precision and 100% recall** on the day the claim opens — before the adjuster checks coverage.

| `COLL` features with initial reserve `== $250.00` | Default | Seed 101 |
| --- | ---: | ---: |
| Denied `COLL` features | **27 / 27 (100.0%)** | **28 / 28 (100.0%)** |
| Non-denied `COLL` features | **0 / 10,723 (0.0%)** | **0 / 10,243 (0.0%)** |

**Examples.** On default, `COLL` feature `280678` (claim `22-0002570`, `Excluded Driver`) and feature `283967` (claim `22-0005414`, `Excluded Driver`) both open at `$250.00` — as do all 25 other denied `COLL` features, whereas not a single non-denied `COLL` feature out of 10,723 opens at `$250.00`.

**Benchmark.** When a crash is first reported, an excluded-driver denial requires verifying who was driving and confirming the named-driver exclusion endorsement; while coverage is under review, a carrier either opens on the standard collision formula reserve (and closes to `$0` upon denial) or uses a non-degenerate collision nominal reserve (e.g., `$1,500–$3,000`) that overlaps with ordinary minor collision claims.

**Implementation.**
- Either add `"COLL": 2_000` (or open denied `COLL` features on the standard `FORMULA_RESERVE["COLL"]`, then zero out on the denial close date — which is even more realistic because the adjuster hasn't finished the coverage investigation on day 0!) in [`autoins/claims.py:58, 614`][clm_nom].
- If using `NOMINAL_RESERVE["COLL"]`, verify it does not create a clean separation below the non-denied `COLL` initial-reserve distribution; using the normal formula reserve at FNOL avoids any fingerprint altogether.

**Acceptance.** Denied `COLL` features have `0` features pinned to a unique `$250.00` floor, and `COLL` initial reserves do not separate denied from non-denied claims (AUC near `0.50`).

---

## 8. `UIM` features open within days of the crash with `other_insurer_payment` already populated while open with `$0` paid

**Priority:** Medium

**Where it comes from.** Two places act together:
1. In [`autoins/claims.py:39, 199-207`][clm_open_lag], `UM` and `UIM` share the same `OPEN_LAG["UM"]` distribution (`78%` at notice day, `median 2–4 days`).
2. In [`autoins/tables.py:357`][tbl_uim_off], `claim_feature.other_insurer_payment` is published unconditionally for every `Underinsured` feature (`pd.Series(f.offset).where(f.um_type == "Underinsured")`) — even on a feature opened 2 days after the crash that is still open with `$0` paid at `2026-12-31`.

**What it does to the data.** Over 80% of UIM features open within 7 days of the crash (17–18% on Day 0), and **100%** of open UIM features at valuation already display the exact future settlement amount from the at-fault driver's liability carrier (`$25,000` to `$100,000`) — sometimes 2 days after the accident!

| Underinsured Motorist (`UIM`) features | Default (`n = 71`) | Seed 101 (`n = 58`) |
| --- | ---: | ---: |
| Opened `<= 7` days after `loss_date` (Day 0; median lag) | 57 (80.3%; 13 Day 0; med 2d) | 47 (81.0%; 10 Day 0; med 4d) |
| Open UIM features at `2026-12-31` | 14 | 6 |
| — with `other_insurer_payment` already populated (all `$0` paid) | **14 / 14 (100%)** | **6 / 6 (100%)** |

**Examples.**
- Default: feature `503384` (`loss_date = 2026-12-27`, `open_date = 2026-12-29`, `feature_status = Open`, `$0` paid) already reports `other_insurer_payment = $25,000.00` two days after the crash.
- Seed 101: feature `487816` (`loss_date = 2026-12-02`, `open_date = 2026-12-02`, `feature_status = Open`, `$0` paid) already reports `other_insurer_payment = $100,000.00` on the day of the crash.

**Benchmark / Statute.** Under Illinois UIM statute (`215 ILCS 5/143a-2(4), (6), (7)`), UIM coverage is strictly excess over the tortfeasor's bodily injury liability limits, and the UIM carrier's obligation does not mature until the tortfeasor's insurer tenders its policy limit (and gives the UIM carrier 30 days' subrogation-waiver notice under `(6)`). While an insured may put their own carrier on precautionary notice of a potential UIM claim weeks or months into medical treatment, `other_insurer_payment` is **never** known on Day 0–7 — it becomes known only when the underlying BI carrier tenders its limit (typically 2–9 months post-loss, before UIM settlement).

**Implementation.**
- Give `Underinsured` features a realistic open lag separate from uninsured (`UM`) hits (e.g., median 45–90 days, rarely Day 0–7, capped before settlement) in [`autoins/claims.py:39, 199-207`][clm_open_lag].
- Model an explicit `other_insurer_tender_day` (prior to UIM settlement/close) and publish `other_insurer_payment` in [`autoins/tables.py:357`][tbl_uim_off] only when `tender_day <= V` (blank for open UIM features before tender).
- Update `validate.py:1161` (which currently asserts `(f["other_insurer_payment"].notna() == uim).all()`) to allow blank `other_insurer_payment` on open UIM features whose underlying tender has not yet occurred.

**Acceptance.** UIM open lags reflect post-treatment discovery (median `>= 30` days, `< 15%` within 7 days), and open UIM features within days of loss do not prematurely display the tortfeasor insurer's future settlement amount.

---

## 9. `ibnr_estimate.reported_incurred` includes unreserved `Deductible Reimbursement` pass-throughs without offsetting `Subrogation Recovery`

**Priority:** Medium

**Where it comes from.** In [`autoins/claims.py:98, 1032`][clm_dr], `Deductible Reimbursement` is emitted with `payment_type = "Loss"` and is explicitly documented as an **unreserved pass-through**: *"the money is the other insurer's, passed on... the recovery is recorded gross, so the two net to nothing."* Yet in [`autoins/reserving.py:315`][res_incurred], the Cape Cod bulk-reserve calculation accumulates `pay[pay.payment_type == "Loss"]` (gross of recoveries, which therefore **includes** `Deductible Reimbursement` but **excludes** the offsetting `Subrogation Recovery` row that has `payment_type = "Recovery"`).

**What it does to the data.**
- **Phantom late development on 100%-reported Physical Damage years:** because `Deductible Reimbursement` arrives a median of 150 days post-loss (`119` rows > 270 days on default; `115` on seed 101) with zero case reserve ever held for it, mature Physical Damage accident years that `ibnr_estimate` already calls `100.0%` reported keep jumping upward for another 6–18 months — `75%–92%` of those post-100% jumps are purely `Deductible Reimbursement` pass-throughs!
- **Overstated Cape Cod a priori loss ratios:** the ~\$761k / \$789k of pass-through reimbursements inflates Physical Damage `reported_incurred` by `0.86%–0.90%` and lifts the 3-year raw Cape Cod loss ratio by **`+50 to +77 bps`** across the three companies.

| Physical Damage `Deductible Reimbursement` impact (AY 2022–2026) | Default | Seed 101 |
| --- | ---: | ---: |
| `Deductible Reimbursement` rows / total amount (`%` of PD `reported_incurred`) | 1,203 / \$760,876.63 (0.86%) | 1,198 / \$788,912.52 (0.90%) |
| Lag from `loss_date` (median / `> 270` days) | 150d / 119 rows | 146d / 115 rows |
| AY 2022 post-100%-reported jump (DR share) | +\$12,985 (\$9,776; 75%) | +\$3,518 (\$3,024; 86%) |
| AY 2023 post-100%-reported jump (DR share) | +\$15,842 (\$14,615; 92%) | +\$18,034 (\$13,063; 72%) |
| AY 2024 post-100%-reported jump (DR share) | +\$11,367 (\$10,126; 89%) | +\$22,986 (\$21,072; 92%) |
| 3-year raw Cape Cod PD LR uplift (LFP / LFM / PPC) | +73.1 / +58.5 / +50.2 bps | +76.7 / +64.7 / +52.6 bps |

**Benchmark.** Under statutory reserving (SSAP No. 55 / Schedule P), gross-of-salvage-and-subrogation loss triangles must **not** add back insured deductible reimbursements that were only payable because subrogation was recovered — doing so double-counts the insured's deductible inside gross incurred loss (the carrier never bore the deductible risk) and creates artificial upward development whenever subrogation closes.

**Implementation.**
- In [`autoins/reserving.py:315`][res_incurred], filter out `Deductible Reimbursement` when accumulating gross-of-recovery paid losses for `reported_incurred`:
  `pay[(pay.payment_type == "Loss") & (pay.transaction_type != "Deductible Reimbursement")]`.
- Update the matching formula description in `site/dictionary/` and `validate.py`'s IBNR rebuild check (`integrity_ibnr` / `test_ledger_extension.py`) so the validator and documentation explicitly match.

**Acceptance.** `Deductible Reimbursement` contributes `$0.00` to `ibnr_estimate.reported_incurred`; mature AY 2022–2024 Physical Damage `reported_incurred` post-100% drift drops by ~80%–90%; and independent rebuilds of `ibnr_estimate` and `gl_journal` still match to the cent.

---

## 10. Scheduled loan payoffs are not settled on vehicle removal or policy termination

**Priority:** Medium

**Where it comes from.** PR #27 fixed lease buyouts on ended policies and removed vehicles by adding `_settle_buyouts` in [`autoins/simulate.py:2173-2197`][sim_buyouts], called at vehicle removal and policy termination. However, scheduled loan payoffs (`loan_start_date + loan_term_months`) are still processed **only** at renewal offers ([`autoins/simulate.py:2669`][sim_loan_payoff]). A car whose loan matured months earlier — and is then removed (replaced/sold) or sits on a policy that cancels or non-renews before its next renewal offer — stays permanently frozen as `ownership = 'Financed'` with its old `lienholder_vendor_id` and `gap_coverage = 'Y'`.

**What it does to the data.** Excluding the 319 / 323 documented `In Force` cars awaiting their next renewal offer (explicitly documented in `docs/limitations.md:299-301`), over 500 removed cars and ended-policy cars per book are left permanently `Financed` up to 402 days past final loan maturity (52–73 of them still showing `gap_coverage = 'Y'`).

| Removed cars or ended policies still `Financed` past loan maturity | Default | Seed 101 |
| --- | ---: | ---: |
| Total stuck cars (excluding `In Force` awaiting renewal) | **558** | **524** |
| — with `gap_coverage = 'Y'` still active | 73 | 52 |
| — maximum days past loan maturity at car/policy end | 402 days | 391 days |
| Breakdown by bucket (default): Non-Renewed / Canceled / Replaced / Sold / Other | 232 / 89 / 199 / 30 / 8 | — |

**Examples.** On default:
- Vehicle `580516` (policy `182894`): 72-month loan started `2016-02-04`, matured `2022-02-04`; policy non-renewed `2023-03-13` (+402 days past maturity), yet the vehicle record still shows `ownership = 'Financed'` and `lienholder_vendor_id = 788`.
- Vehicle `788321` (policy `249355`): 48-month loan started `2018-11-03`, matured `2022-11-03`; car was `Replaced` on `2023-08-13` (+283 days past maturity), yet still shows `ownership = 'Financed'`, `lienholder_vendor_id = 2344`, and `gap_coverage = 'Y'`.

**Implementation.**
- Extend [`autoins/simulate.py:2173-2197`][sim_buyouts] (mirroring `test_audit_v1118_vehicles.py:181`, `test_a_buyout_is_recorded_as_the_policy_ends`) so that whenever a vehicle is removed or a policy terminates, any financed car whose scheduled loan maturity `<= end_day` has its ownership settled to `Owned`, `lienholder_vendor_id` cleared, and `gap_coverage` set to `'N'` — matching PR #27's lease-buyout settlement rule.
- Update `docs/limitations.md:299-301` to note that scheduled payoffs are recorded at the first renewal offered on or after maturity, or when the car or policy leaves before then.

**Acceptance.** `0` removed vehicles or ended-policy vehicles have `ownership == 'Financed'` when `loan_start_date + loan_term_months <= car_end_date`.

---

## 11. Quote revisions removing a driver change quoted and competitor premiums by `$0.00` in 100% of cases

**Priority:** Medium

**Where it comes from.** In [`autoins/quotes.py:492-511`][quotes_drv], quote revisions are generated backward from the final bound/offered version (`v_last` → `v_1`). When the revision item is `"drivers"` and direction is `"removed"` (meaning the earlier version had one *extra* driver that the customer later removed), line 495 increments `n_drv` on the earlier version — **without** modeling any rating impact in `_price` ([`autoins/quotes.py:507`][quotes_drv]). Only `"added"` revisions where the added driver was an `only_occasional` youthful driver touch `no_occasional` (line 494). Because `premium[i] / ours[i] == 1.0`, line 511 also leaves `competitor_annual_premium` completely unchanged (`$0.00` delta).

**What it does to the data.** Every single quote revision where a prospect removes a driver produces a `$0.00` change in both `quoted_annual_premium` and `competitor_annual_premium` (and ~73% of driver-addition revisions also produce `$0.00`). This directly contradicts `site/dictionary/policies.toml:98` ([`policies.toml:97-98`][dict_quote]): *"a changed liability limit, car or driver moves it the same way as the company's premium"*.

| Quote revisions changing `number_of_drivers` | Default | Seed 101 |
| --- | ---: | ---: |
| Revisions removing a driver: `$0.00` change in `quoted_annual_premium` | **887 / 887 (100.0%)** | **829 / 829 (100.0%)** |
| Revisions removing a driver (IA): `$0.00` change in `competitor_annual_premium` | **319 / 319 (100.0%)** | **324 / 324 (100.0%)** |
| Revisions adding a driver: `$0.00` change in `quoted_annual_premium` | 1,115 / 1,528 (73.0%) | 1,088 / 1,495 (72.8%) |

**Examples.**
- Default: `Q22-0000228` revises from 4 drivers to 3 drivers (`v1 → v2`), yet `quoted_annual_premium` stays `$1,472.70 → $1,472.70` and `competitor_annual_premium` stays `$1,538.27 → $1,538.27`.
- Seed 101: `Q22-0000592` shows the identical `$0.00` behavior on driver removal.

**Implementation.**
- In [`autoins/quotes.py:492-511`][quotes_drv], either:
  - Price an added/removed driver cleanly in `_price` by applying a driver-mix/extra-driver factor (when removing an extra driver on a multi-driver household, applying the occasional-driver or driver-assignment factor shift — especially when the removed driver is under 25 or changes the household's driver-to-vehicle ratio), so `premium` actually moves in the expected direction and `competitor_annual_premium` moves with it; **or**
  - Restrict driver-count revisions to cases where the added/removed driver actually alters the rating plan's rated driver or occasional-youthful surcharge, and adjust `youngest_driver_age` consistently on `"removed"` revisions too.

**Acceptance.** Driver-removal quote revisions produce a non-zero premium decrease in the vast majority of cases (matching the sign of removing a rated/occasional driver, not `100%` `$0.00`), and IA competitor premiums move in the same direction per `site/dictionary/policies.toml:98`.

---

## 12. Third-party claimant birth years fixed uniformly to `1945–2005` (+4.2-year age drift, zero ages 16–19 by 2026)

**Priority:** Medium

**Where it comes from.** In [`autoins/payments.py:542`][pay_born], third-party claimants' birth years are drawn from a fixed calendar window independent of the loss date: `born = R.integers(1945, 2006, n_who)`. Then [`autoins/claim_files.py:234-239`][cf_dob] converts `born` into a date of birth subject to `CLAIMANT_MIN_AGE = 16`.

**What it does to the data.**
- **Severe cohort aging over the 5-year extract:** because the youngest birth year is frozen at `2005`, the claimant pool ages by ~1 year every calendar year. Mean age at first loss drifts by **+4.2 to +4.5 years** from 2022 to 2026; claimants aged 16–20 collapse from 137 to 10 (default) and 134 to 9 (seed 101), with **zero** claimants aged 16–19 in all of 2026!
- **Flat uniform age distribution:** birth years are uniform across 1945–2005 instead of matching Illinois crash-involved driver/occupant ages (peaked in 20s–40s, tapering in 70s+).
- **Zero claimants under 16:** contradicts `docs/limitations.md:204-205` (see Finding 23).

| Distinct third-party claimants (`claimant`) | Default (`n = 8,843`) | Seed 101 (`n = 8,326`) |
| --- | ---: | ---: |
| Birth year range (`age < 16` count) | `1945..2005` (`0`) | `1945..2005` (`0`) |
| 2022 mean age at first loss (aged 16–20) | 47.3 (137) | 46.5 (134) |
| 2026 mean age at first loss (aged 16–20 / **16–19**) | **51.5** (10 / **0**) | **51.0** (9 / **0**) |

**Implementation.**
- Draw third-party claimant **age at first loss** from a stationary age distribution anchored to `first_loss` (e.g., 16–82 weighted to NHTSA/Illinois crash-involved ages, with optional child-passenger share `< 16` for BI-only occupants if desired — or keep `16+` and update `docs/limitations.md:204-205`), and compute `date_of_birth = first_loss - age_days` rather than drawing a fixed `1945..2005` birth year.
- Pass `first_loss` (or each claimant's birth year derived from `first_loss - age`) into `_people_and_sex` in [`autoins/payments.py:542-543`][pay_born] so first-name frequencies still match birth year cleanly.

**Acceptance.** Mean claimant age at first loss stays stationary across 2022–2026 (within `±1.5` years between 2022 and 2026), and 2026 includes a realistic share of 16–19 year old claimants.

---

## 13. Pre-renewal `Notice of Transfer` mailed to ~19% of company non-renewals whose triggering incident was already known

**Priority:** Medium

**Where it comes from.** PR #27 moved company-tier transfer reviews (`_renewal_review`, [`autoins/simulate.py:2802-2847`][sim_ren_rev]) to 65–79 days before renewal so `Notice of Transfer` letters meet Illinois's 60-day rule (`215 ILCS 5/143.11b`). However, `_renewal_review` checks tier eligibility without checking whether the policy already fails underwriting's non-renewal rules (`_nonrenew_decision`, [`autoins/simulate.py:1896`][sim_nr_dec]), which only runs 30–45 days before renewal inside `evaluate_offers` ([`autoins/simulate.py:423`][sim_eval]).

**What it does to the data.** Nearly one in five company non-renewals first receives a formal `Notice of Transfer` promising renewal in another group company (e.g., moving from Lakefront Mutual to Prairie Path Casualty), and then 30–45 days later receives a `Notice of Non-Renewal` — even though in 95%–99% of those cases the exact incidents triggering the non-renewal were **already on the policy's record** on the transfer review date.

| Company non-renewals preceded by `Notice of Transfer` for the same renewal | Default | Seed 101 |
| --- | ---: | ---: |
| Non-renewals with a prior `Notice of Transfer` (45–95d lead) | **100 / 533 (18.8%)** | **101 / 521 (19.4%)** |
| Triggering incident already known on transfer review date | **99 / 100 (99.0%)** | **95 / 101 (94.1%)** |

*(Default has 1 additional policy that received both notices and then canceled mid-term before renewal, 101 total.)*

**Examples.** On default, policy `175536` (company `2`, renewal effective `2022-04-01`) had its second at-fault accident already known on `2021-10-06`. On `2022-01-14` (77 days ahead), Lakefront mails a `Notice of Transfer` moving it to another company; on `2022-02-16` (44 days ahead), Lakefront mails a `Notice of Non-Renewal` for *"Two at-fault accidents in three years"*.

**Benchmark / Statute.** Under Illinois practice (and `215 ILCS 5/143.11b` / `143.17`), an insurer does not mail an affiliate-transfer notice on day −75 to a policy it already intends to non-renew (underwriting screens out non-renewal candidates before transferring them to another company — or transfers them *instead* of non-renewing them!). Only a genuinely *new* incident reported between day −75 and day −40 should convert a transferred renewal into a non-renewal.

**Implementation.**
- Inside `_renewal_review` ([`autoins/simulate.py:2802-2847`][sim_ren_rev]), evaluate whether the policy is already flagged for non-renewal as of `review_day` (using the same deterministic draw / rule as `_nonrenew_decision`, or simply exclude policies meeting the non-renewal incident criteria on `review_day` from moving up/down a tier if they will be non-renewed).
- Preserve the legitimate ~1–5% case where a brand-new violation or chargeable accident becomes known *between* `review_day` and `offer_date`.

**Acceptance.** Company non-renewals preceded by a `Notice of Transfer` whose triggering incident was already known on the transfer review date drop from `99` / `95` to `0`.

---

## 14. Insurer-driven renewal adjustments (`affordable_deductible` step-downs and pre-offer loan/lease maturity GAP drops) run after `evaluate_offers` and falsely set `rating_date = effective_date`

**Priority:** Medium

**Where it comes from.** In [`autoins/simulate.py:508-510`][sim_ren_chg], `_renewal_changes` runs *after* `evaluate_offers` (after the renewal offer was already priced and mailed). Inside `_renewal_changes` ([`autoins/simulate.py:2669-2694`][sim_gap_ded]), two **non-customer** changes occur:
1. `affordable_deductible` automatically steps down a vehicle's collision or comprehensive deductible as the car depreciates past `MAX_DEDUCTIBLE_SHARE` (50% of ACV).
2. Loan maturities and lease buyouts that already occurred **on or before `offer_date`** drop `gap_coverage` from `'Y'` to `'N'` — plus early payoffs are drawn at renewal.

Then `_changed_at_renewal` ([`autoins/simulate.py:2893-2905`][sim_changed]) treats **any** difference in deductibles or `gap_coverage` as a customer-initiated renewal change, flipping `policy_term.rating_date = effective_date` (`tests/test_audit_v1118_renewals.py:287` calls this `test_only_the_customers_own_changes_count`, yet these insurer-side changes slipped through!).

**What it does to the data.** On ~700 unrevised renewals per book, the customer made **zero** changes and accepted the offer as mailed, yet `policy_term.rating_date` is set to `effective_date` and `written_premium` silently differs from `renewal_offer.renewal_premium` — contradicting `docs/limitations.md:158-160` (*"One taken as offered is written at `renewal_premium`"*).

| Unrevised renewals rated on `effective_date` with NO customer-initiated change | Default (`of 17,424`) | Seed 101 (`of 17,212`) |
| --- | ---: | ---: |
| Total affected renewals | **731** | **695** |
| — insurer `affordable_deductible` step-down only | 254 | 245 |
| — pre-offer loan/lease maturity GAP drop only | 61 | 54 |
| — renewal early-payoff GAP drop only | 415 | 393 |
| — both deductible step-down and GAP drop | 1 | 3 |

**Examples.** On default:
- Offer `1695164` (policy `197189`, `offer_date = 2021-12-09`, `effective_date = 2022-01-11`): customer changed nothing, yet `affordable_deductible` stepped `collision_deductible` from `1000 → 500`, raising premium `$440.01 → $449.88` and re-dating `rating_date` to `2022-01-11`.
- Offer `1731002` (policy `184427`, `offer_date = 2022-03-03`, `effective_date = 2022-04-16`): lease was bought out with cash two months *before* the offer (`2022-01-07`), yet the offer still priced `gap_coverage = 'Y'` (`$1,997.33`), and then GAP was dropped at effective date (`$1,918.72`) with `rating_date = 2022-04-16`.

**Implementation.**
- Move `affordable_deductible` step-downs and pre-offer loan/lease maturity GAP removals (`loan_end <= offer_date` or `lease_buyout <= offer_date`) into the renewal **offer** pricing path (before `evaluate_offers`), because the insurer already knows the vehicle's renewal-date ACV and pre-offer contract maturities when generating the offer!
- For genuine post-offer early payoffs that happen between `offer_date` and `effective_date`, either treat them as a post-offer household event that triggers a `Revised Renewal Offer` or keep them out of silent unrevised offer-vs-written mismatches.
- Strengthen `test_only_the_customers_own_changes_count` (`tests/test_audit_v1118_renewals.py:287`) to assert that `affordable_deductible` and pre-offer loan/lease maturities are already reflected in `renewal_offer.renewal_premium`.

**Acceptance.** Unrevised renewals rated on `effective_date` due solely to insurer `affordable_deductible` step-downs or pre-offer loan/lease maturity GAP drops fall to `0` on both seeds.

---

## 15. Telematics opt-out off-by-one (`off = 0`) ends enrollment on the prior offer date while applying a 5%–25% discount to the entire post-opt-out renewal term

**Priority:** Medium

**Where it comes from.** In [`autoins/telematics.py:167`][tele_drop], `dropout` draws a day offset `np.floor(r.random(len(p)) * np.maximum(days, 1)).astype(int)`, which can equal **`0`** (the very first day of the new scoring window, which is the *previous* renewal's `offer_date`!). Then in [`autoins/simulate.py:1576-1583`][sim_tele_leave], `leave[p] = ws[p] + off` sets `enrollment.end_date` to the prior offer date (`period_end_date` of the *just-completed* scoring window!). Because [`autoins/simulate.py:1517-1539`][sim_tele_score] already scored and applied that prior window before drawing the next window's dropout, `telematics_score` retains a non-zero `earned_discount_pct` and `applied_to_policy_term_id` pointing to the upcoming renewal — while `telematics_enrollment.end_date` is retroactively stamped on that same `period_end_date` with `end_reason = 'Opted Out'`.

**What it does to the data.** Directly contradicts `site/dictionary/policies.toml:213-214` ([`policies.toml:213-214`][dict_tele]): *"`earned_discount_pct`: `0` whatever the score if the customer left the program during the period... `applied_to_policy_term_id`: Blank when the customer left the program."* It leaves 10 / 12 score rows (across 13 / 16 post-opt-out exposure rows) showing `telematics_enrolled = 'Y'` and a `5%–25%` discount for a full renewal term that begins *after* `enrollment.end_date`.

| Telematics opt-out `off = 0` anomaly | Default | Seed 101 |
| --- | ---: | ---: |
| Opt-out score rows with `period_end_date == end_date` AND `applied_to_policy_term_id` populated | 10 (7 policies) | 12 (8 policies) |
| Post-opt-out `exposure` rows with `telematics_enrolled = 'Y'` and active discount | 13 (`7%–23%`) | 16 (`5%–25%`) |

**Examples.** On default, policy `271783` (enrollment `34617`) has `end_date = 2023-07-26` (`end_reason = 'Opted Out'`), yet scores `229678` and `229681` (`period_end_date = 2023-07-26`, discounts `7%` and `19%`) are applied to renewal term `2044448` starting `2023-08-29`, keeping `telematics_enrolled = 'Y'` and `7%`/`19%` discounts through both the `2023-08-29` renewal and a `2024-07-28` endorsement!

**Implementation.**
- In [`autoins/telematics.py:167`][tele_drop], draw `off` in `1 .. max(days - 1, 1)` (i.e., `1 + np.floor(r.random(...) * np.maximum(days - 1, 1)).astype(int)` when `days > 1`, or `leave = False` when `days <= 1`) so a dropout inside the new window strictly follows `ws` (`leave > prior_period_end_date`), never retroactively colliding with the prior window's `offer_date`.
- Add a validator check asserting that no `telematics_score` row with `period_end_date >= enrollment.end_date` has `applied_to_policy_term_id` populated or `earned_discount_pct > 0`, and no `exposure` row starting after `enrollment.end_date` carries `telematics_enrolled == 'Y'`.

**Acceptance.** `0` score rows with `end_reason == 'Opted Out'` have `period_end_date == end_date` with `applied_to_policy_term_id` populated, and `0` post-opt-out renewal exposure rows carry `telematics_enrolled == 'Y'`.

---

## 16. Within-day surrogate keys (`claim_id`, `claim_number`, `claim_feature_id`) leak peril and coverage ordering

**Priority:** Medium

**Where it comes from.**
1. In [`autoins/claims.py:1093-1094`][clm_sort], claims are sorted by `["report_day", "occ"]`, where `occ` was built in peril-generation order (crashes first, glass/comp middle, roadside calls last). [`autoins/identifiers.py:285-288`][id_claim] then mints `claim_number` monotonically from `claim_id`.
2. In [`autoins/claims.py:1098-1101`][clm_feat_sort], features are sorted by `["claim_id", "cvg_order", "claimant"]` (`C.COVERAGES` order: `BI, PD, UM, MED, COLL, COMP, RENT, TOW, UMPD, GAP`), and [`autoins/identifiers.py:293`][id_feat] re-ranks by `(open_date, claim_id, claim_feature_id)` — preserving the peril/coverage ordering across all features opened on the same day.

**What it does to the data.** On any given `report_date`, `AF_MV` crashes get systematically lower `claim_id` and `claim_number` values than `ROADSIDE` calls (mean within-day rank `0.428` vs `0.616`; `P(claim_number(AF_MV) < claim_number(ROADSIDE)) = 0.646` across 22,783 same-day pairs!). Similarly, on any given `open_date`, `claim_feature_id` ranks systematically by coverage (`GAP 0.053`, `BI 0.364`, `PD 0.439`, `COLL 0.511`, `COMP 0.576`, `TOW 0.607`), creating an unintended predictive signal from arbitrary IDs (for instance, same-day `P(id(paid PD) < id(CWP PD)) = 0.602` because at-fault crashes have lower `claim_id` than not-at-fault crashes).

| Within-day surrogate-key rank ordering (days with `>= 5` rows) | Default | Seed 101 |
| --- | ---: | ---: |
| Mean within-day `claim_id` rank: `AF_MV` vs `ROADSIDE` | 0.428 vs 0.616 | 0.429 vs 0.617 |
| Same-day `P(claim_number(AF_MV) < claim_number(ROADSIDE))` | 0.646 (22,783 pairs) | 0.649 (21,474 pairs) |
| Mean within-day `claim_feature_id` rank (`GAP` / `BI` / `PD` / `COLL` / `COMP` / `TOW`) | 0.053 / 0.364 / 0.439 / 0.511 / 0.576 / 0.607 | 0.054 / 0.363 / 0.436 / 0.509 / 0.574 / 0.605 |

**Implementation.**
- In [`autoins/claims.py:1093`][clm_sort], break within-day ties on `report_day` with a deterministic seeded uniform random tiebreaker (or `loss_time` where available, plus random tiebreaker for non-timed notices) instead of `occ` generation order — while preserving `feature_number` ordering (`-01, -02, ...`) *within* a single claim by `(open_date, cvg_order, claimant)`.
- In [`autoins/identifiers.py:293`][id_feat], sort `claim_feature` across claims on the same `open_date` by `(open_date, random_claim_day_order)` (or keep features of the same claim contiguous in randomized within-day claim order).

**Acceptance.** Same-day `P(claim_number(AF_MV) < claim_number(ROADSIDE))` is within `0.50 ± 0.02`, and mean within-day `claim_id` and `claim_feature_id` ranks do not systematically separate `AF_MV` from `ROADSIDE` or `BI` from `TOW`.

---

## 17. `policy_term_id` and `exposure_id` are still minted on `offer_date` for accepted renewals only

**Priority:** Medium

**Where it comes from.** PR #27 moved renewal bookings and first bills to `effective_date` so renewals do not leak customer acceptance weeks early. However, [`autoins/identifiers.py:73-74, 263, 281`][id_term] still mints `policy_term_id` in `offer_date` order (`_rank(day(t.offer_date), ...)`) and `exposure_id` in `rating_date` order (`_rank(day(e.rating_date), ...)`) — and `policy_term` / `exposure` rows still exist **only** for renewals that were accepted.

**What it does to the data.**
- **Key-sequence leak:** `51.8%` of January 2026 renewals (default; `41.9%` seed 101) carry a `policy_term_id` smaller than the median December 2025 new-business policy term, because accepted renewals grabbed IDs back in November–December on `offer_date`, while non-renewed offers grabbed none.
- **Historical cutoff leak:** any analyst cutting `policy_term` or `exposure` by `rating_date <= 2025-12-31` and `effective_date > 2025-12-31` sees `2,894` terms / `4,944` exposure rows (default) and `2,951` terms / `5,002` exposure rows (seed 101) — **100% of them `Renewed`**, compared to `0` of `3,839` / `3,935` `Pending` offers at `2026-12-31`.

| Accepted-renewal key minting before `effective_date` | Default | Seed 101 |
| --- | ---: | ---: |
| Renewals with `rating_date <= 2025-12-31` & `effective_date > 2025-12-31` | 2,894 terms / 4,944 exposures (100% Renewed) | 2,951 terms / 5,002 exposures (100% Renewed) |
| `Pending` offers at `2026-12-31` with a `policy_term_id` | 0 / 3,839 | 0 / 3,935 |
| Jan 2026 renewals with `policy_term_id <` median Dec 2025 New Business | 51.8% | 41.9% |

**Implementation.**
- In [`autoins/identifiers.py:73-74, 263, 281`][id_term], mint `policy_term_id` on `issue_day = np.where(business_type == "New", rating_date, effective_date)` (matching `premium_transaction.processed_date`!), and mint `exposure_id` for renewal `endorsement_number == 0` rows on `max(rating_date, effective_date)` (i.e., `effective_date` for renewals, `rating_date` for new business and mid-term endorsements).
- Keep `policy_term.rating_date` and `exposure.rating_date` as the offer date for unrevised renewals so offer-date rating traceability is preserved, while documenting clearly in `site/dictionary/` that `policy_term` and `exposure` rows represent *bound/issued* terms minted on effective date (not pending offers).

**Acceptance.** January 2026 renewals have `policy_term_id` strictly after December 2025 new-business terms bound on or before December 31 (`0%` below the Dec 2025 median), and renewal `exposure_id` values follow issuance chronology (`effective_date`).

---

## 18. SIU investigator assignment peeks at future close and termination dates (latent on default; exposed on seed 101)

**Priority:** Lower

**Where it comes from.** In [`autoins/claim_files.py:493-509`][cf_siu], when choosing an SIU investigator on `referral_date`, the code sets `need = np.where(plan <= V, plan, never - 1)` (the file's **future** close date, or infinity if still open at valuation) and restricts the candidate pool to `stays = on & (need < e)` — investigators who will not terminate before the file closes! Worse, lines 507–509 shorten a file's `closed` date to the last working day of whoever leaves latest if nobody stays that long. This behavior is even codified in [`tests/test_claim_files.py:259`][test_siu_stays] (`test_an_investigator_at_work_who_stays`).

**What it does to the data.** On the default seed, neither SIU investigator terminates (`emp=42`, `emp=96` work all 5 years), hiding the leak. On **seed 101**, SIU investigator `emp=132` (Laura McHenry) leaves on `2026-10-29`. During the 180 days before her departure, she is assigned **12 of 19** referrals that will close before `2026-10-29` (including `siu_referral_id = 2762`, referred `2026-10-20` and closing `2026-10-21`), but **0 of 5** referrals that will stay open on or past `2026-10-29` (`siu_referral_id = 2745, 2747, 2759, 2763, 2764` are all routed to `emp=71` James Corkery instead). Thus, who is assigned on `referral_date` leaks both the investigator's future resignation and whether the investigation will close quickly!

| SIU investigator assignment (180d pre-termination window) | Default | Seed 101 (`emp=132`, term `2026-10-29`) |
| --- | ---: | ---: |
| Terminated SIU investigators | 0 (leak latent) | 1 |
| Referrals closing `< termination_date` assigned to leaver | — | **12 / 19 (63.2%)** |
| Referrals closing `>= termination_date` or open assigned to leaver | — | **0 / 5 (0.0%)** |

**Implementation.**
- Assign the investigator on `referral_date` uniformly among SIU investigators employed on `referral_date` (`on` only, without checking `need < e`) in [`autoins/claim_files.py:493-509`][cf_siu].
- If the assigned investigator later leaves while the referral is still open (`termination_date <= closed_date` or file open at `V`), either record `investigator_employee_id` as the current/closing investigator upon reassignment (just as `claim.adjuster_id` reflects the handler after departure via `claim_assignment`) or add a reassignment/handover note — never filter assignment on `referral_date` using future close/termination dates.
- Update `tests/test_claim_files.py:259` (`test_an_investigator_at_work_who_stays`) to test causal assignment on `referral_date` instead of future-close lookahead.

**Acceptance.** On seed 101 (and any seed with a departing SIU investigator), assignment probability in the 180 days before departure does not depend on whether the referral closes before or after `termination_date`.

---

## 19. Illinois 5-year non-renewal protection (`215 ILCS 5/143.19.1`) evaluated on `offer_date` rather than `renewal_effective_date`

**Priority:** Lower

**Where it comes from.** In [`autoins/simulate.py:1710`][sim_5yr] (and mirrored in `validate.py:2115-2133`), `mature` checks whether the policy has been in force 5+ completed years on `offer_date` (30–45 days *before* the renewal takes effect) rather than on `renewal_effective_date`.

**What it does to the data.** Policies that reach their exact 5-year anniversary on `renewal_effective_date` (having been continuously in force for 5 full years by the end of the expiring term) are treated as 4-year policies on `offer_date` and non-renewed on non-statutory grounds (`Two at-fault accidents in three years` or `An at-fault accident and a major violation in three years`) with only 30–45 days' notice.

| Company non-renewals crossing the 5-year mark at `renewal_effective_date` | Default | Seed 101 |
| --- | ---: | ---: |
| 5+ years at `renewal_effective_date`, 4 years at `offer_date` | **25 / 533** | **19 / 521** |
| — with NO statutory ground (`215 ILCS 5/143.19.1`) on record | **20** | **14** |
| Notice lead days on boundary cases | 30–45d | 30–44d |

**Examples.** On default, offer `1706536` (policy `164960`, `original_inception_date = 2017-02-06`, `offer_date = 2022-01-05`, `renewal_effective_date = 2022-02-06`): the policy completes 5 full years in force on `2022-02-06`, yet is non-renewed with 32 days' notice for *"Two at-fault accidents in three years"* without any `143.19.1` statutory ground.

**Benchmark / Statute.** Under `215 ILCS 5/143.19.1`, once a policy *"has been effective for 5 or more years"* (i.e., has completed 5 full years as of the expiring term's expiration / `renewal_effective_date`), an insurer may non-renew only on enumerated statutory grounds (or with 60 days' notice under the alternative route, which this dataset explicitly states it does not use in `docs/limitations.md:144-146`).

**Implementation.**
- Evaluate `mature` in [`autoins/simulate.py:1710`][sim_5yr] (and the matching check in `validate.py:2115-2133`) using `completed_years(renewal_effective_date, original_inception_date) >= 5` instead of `offer_date`.

**Acceptance.** `0` company non-renewals whose policy reaches 5+ completed years on `renewal_effective_date` are non-renewed without a cited `215 ILCS 5/143.19.1` statutory ground.

---

## 20. `Unclaimed Property Notice` letters gated on `report_day <= V`, breaking mid-year truncation

**Priority:** Lower

**Where it comes from.** In [`autoins/payments.py:638, 710`][pay_uncl], `Unclaimed Property Notice` contacts are emitted via `told = remit & (payee == "Insured") & (amount >= UNCLAIMED["notice_min"]) & (notice_day <= V)`, where `remit` itself requires `report_day <= V` (October 30/31).

**What it does to the data.** Under `765 ILCS 1026/15-501(a)`, due-diligence letters go out 60–100 days before the November 1 remittance deadline (here, in July and August). Because `told` depends on `remit` (`report_day <= V`), pulling an extract valued at `2026-08-31` or `2026-09-30` drops **all** July–August 2026 `Unclaimed Property Notice` rows (`6` on default: `CM003198528`..`CM003220812`; `4` on seed 101: `CM003196827`..`CM003217112`), even though those letters were already mailed months before `V`.

| `Unclaimed Property Notice` contacts | Default | Seed 101 |
| --- | ---: | ---: |
| Total notices (months) | 9 (`Jul: 6, Aug: 3`) | 7 (`Jul: 2, Aug: 5`) |
| Jul–Aug 2026 notices gated on Oct 30, 2026 remittance | **6** | **4** |

**Implementation.**
- In [`autoins/payments.py:710`][pay_uncl], gate `told` on `never & ~reissue & (amount < STALE_REISSUE_MIN) & (payee == "Insured") & (amount >= UNCLAIMED["notice_min"]) & (notice_day <= V)` (removing the `report_day <= V` requirement from the notice itself, while keeping `report_day <= V` on `remit`).
- Update `validate.py:2632-2641` so an `Unclaimed Property Notice` mailed in Jul–Oct of the valuation year is valid even if its Oct 30 remittance falls after a mid-year `V`.

**Acceptance.** Extracting the same simulation at `V = 2026-08-31` or `2026-09-30` preserves every Jul–Aug 2026 `Unclaimed Property Notice` present in the `2026-12-31` extract.

---

## 21. Cat XOL `subject_premium` allocates cost to PPC on 100% gross multi-line premium before 25% Quota Share

**Priority:** Lower

**Where it comes from.** In [`autoins/reinsurance.py:159, 171-182`][reins_xol], `subject = in_force_premium(P, T, ...)` computes each company's total **gross all-coverages** in-force premium (BI, PD, UM, MED, COLL, COMP, etc.) before Prairie Path Casualty's 25% Quota Share, and allocates the group Cat XOL deposit premium strictly in proportion to `subject`.

**What it does to the data.** Every catastrophe loss in the dataset is a storm loss (`COMP`, plus tiny `RENT`/`TOW`/`GAP` amounts — 0% liability or collision), and PPC's retained exposure is reduced another 25% by its Quota Share treaty (`QS-PPC`). Yet because PPC writes liability-heavy non-standard risks (high BI/PD share, lower Comprehensive share), allocating Cat XOL on gross all-lines premium charges PPC **~2× its true net catastrophe exposure**.

| 2026 Cat XOL allocation to PPC (Company 3) | Default | Seed 101 |
| --- | ---: | ---: |
| PPC share of 2026 Cat XOL premium | **10.7%** (\$58,911 / \$550,000) | **10.3%** (\$53,433 / \$520,000) |
| PPC share of 2026 gross Comprehensive EP | 7.2% | 6.8% |
| PPC share of 2026 net-of-25%-QS Comprehensive EP | **5.5%** | **5.2%** |

**Benchmark.** Under standard property-catastrophe XOL treaty accounting, subject net earned premium income (GNPI/NEPI) for auto physical-damage catastrophe cover is net of inuring quota-share cessions and weighted to Comprehensive (or physical damage) exposure rather than liability premium.

**Implementation.**
- Either weight Cat XOL allocation (and `subject_premium`) by **Comprehensive** (or Comprehensive + Rental/Towing/GAP) in-force premium **net of inuring Quota Share** in [`autoins/reinsurance.py:159, 171-182`][reins_xol] (re-tuning `CAT_RETENTION_SHARE` / `CAT_LIMIT_SHARE` so dollar attachment/limit stay at the same ~\$1m / ~\$5m scale), **or** if keeping total-lines `subject_premium` for treaty simplicity, at minimum apply the 25% inuring Quota Share reduction to PPC's share and document the gross-multi-line basis in `docs/limitations.md`.

**Acceptance.** PPC's Cat XOL premium share aligns with its net catastrophe-exposed share (~5%–6% rather than ~10.7%), and independent rebuilds of `reinsurance_cession` and `gl_journal` match to the cent.

---

## 22. Pre-appraisal open total losses already expose `owner_retained_salvage='Y'` and `insured_vehicle.removal_reason='Total Loss'`

**Priority:** Lower

**Where it comes from.** PR #27 delayed total-loss valuation by `3–10` business days (`VALUATION_BUSINESS_DAYS`, [`autoins/claims.py:213`][clm_val_days]) and TLU routing by `3` business days (`TOTAL_LOSS_APPRAISAL_DAYS`, [`autoins/payments.py:57, 263`][pay_tl_days]). However, [`autoins/tables.py:259-263`][tbl_veh_tl] flips `insured_vehicle.removal_reason` to `'Total Loss'` as soon as a total-loss feature *exists* (`open_day <= V`), and [`autoins/tables.py:360`][tbl_ors] publishes `claim_feature.owner_retained_salvage = 'Y'` immediately on `open_day` — even before the appraisal/valuation has happened!

**What it does to the data.** Open total losses at `2026-12-31` that still have `0` valuation reviews (`13` on default, `23` on seed 101 — including `1` / `5` still sitting in field offices 1 or 2 pre-appraisal!) already leak `owner_retained_salvage = 'Y'` and `insured_vehicle.removal_reason = 'Total Loss'`.

| Open total losses with 0 valuation reviews at `2026-12-31` | Default (`n = 13`) | Seed 101 (`n = 23`) |
| --- | ---: | ---: |
| Still in field offices 1/2 (pre-appraisal) | 1 | 5 |
| `owner_retained_salvage = 'Y'` already exposed | 2 | 2 |
| `insured_vehicle.removal_reason = 'Total Loss'` already exposed | 11 | 21 |

**Examples.**
- Default: feature `503657` (claim `26-0046915`, `loss_date = 2026-12-31`, `open_date = 2026-12-31`, still in field office `2`, 0 valuation reviews) already displays `owner_retained_salvage = 'Y'` on Day 0.
- Seed 101: feature `491001` (claim `26-0046343`, `loss_date = 2026-12-14`, `open_date = 2026-12-29`, still in field office `2`, 0 valuation reviews) already displays `insured_vehicle.removal_reason = 'Total Loss'`.

**Implementation.**
- Gate both `claim_feature.owner_retained_salvage` (set `'N'` until `value_day <= V`, or blank/NULL if schema allows; keeping `'N'` matches existing `Y`/`N` schema) and `insured_vehicle.removal_reason = 'Total Loss'` (keep `'Destroyed or Stolen'` until `value_day <= V` or appraisal) on valuation/appraisal completion (`value_day <= V`) in [`autoins/tables.py:259-263, 360`][tbl_veh_tl].
- Also align `TOTAL_LOSS_APPRAISAL_DAYS` (`payments.py:57`, fixed 3 business days) with `value_day` (`claims.py:213`, 3–10 business days) if desired so TLU transfer never happens *before* the vehicle is appraised as a total loss (note `docs/limitations.md:237-239` currently documents the 3-day routing rule; update that sentence if aligned).

**Acceptance.** `0` open total losses without a valuation review expose `owner_retained_salvage = 'Y'` or `insured_vehicle.removal_reason = 'Total Loss'` while still pre-appraisal.

---

## 23. Three stale documentation passages

**Priority:** Lower

**Where it comes from.** Three sentences in `README.md` and `docs/limitations.md` were missed in PR #27's documentation refresh and directly contradict the shipped dataset and adjacent paragraphs:

1. [`README.md:1401-1403`][readme_val] states: *"trim levels, mileage and condition are not modeled."* Yet [`README.md:338`][readme_val_ok], `docs/limitations.md:356-358`, and `autoins/config.py:603-619` explicitly model both vehicle condition and odometer mileage adjustments.
2. [`README.md:1515-1516`][readme_plate] states: *"there are no license plates, which insurers meet mostly in claim files."* Yet [`README.md:426`][readme_plate_ok], `docs/limitations.md:53`, and `insured_vehicle.license_plate` publish unique Illinois license plates for all 109,819 vehicles.
3. [`docs/limitations.md:204-205`][lim_child] states: *"Children under 16 and passengers from outside the household are not people the data follows: they can be among a claim's unnamed claimants..."* Yet `claimant` is now a named table with `CLAIMANT_MIN_AGE = 16` (`autoins/claim_files.py:237`), so there are `0` claimants under age 16 in the entire dataset (see also Finding 12).

**Implementation.** Update those three passages in `README.md` and `docs/limitations.md` to match the live generator (and, if Finding 12 adds under-16 third-party BI passengers, align `docs/limitations.md:204-205` with the new named `claimant` behavior instead).

**Acceptance.** All three passages agree with `site/dictionary/`, `docs/limitations.md`, and the generated tables.

---

## Minor observations (no change needed)

These items were investigated deeply during the audit and verified as **realistic or intentional** — included here so the next coding agent does not spend cycles re-investigating them:

- **Preferred company (`LFP`) combined ratio (119% → 109% on default; \$7.3m parent capital injections across 2023–2026):** LFP runs a 76.9% actual loss ratio (vs 68.0% LFM) driven by discount stacking (homeowner 85%, multi-policy 60%, PIF 60%, telematics 25% avg 15.7%) plus higher suburban hail catastrophe share (3.8% vs 2.2%). With PR #27's quarterly capital contributions, post-contribution NWP/surplus never exceeds `2.98×`, creating a realistic multi-company profitability/pricing case study rather than a solvency defect.
- **Same-day duplicate contacts (35 / 43 pairs) and post-end contacts:** every same-day `(policy_id, contact_date, purpose)` duplicate is a legitimate household with two separate claims acknowledged or closed the same day; every post-end `Renewal Offer`, `Past Due Notice`, `Returned Payment Notice`, and `Notice of Cancellation` (28 rows total on default) belongs to a backdated write-off cancellation not yet reported on the date the notice was mailed.
- **Non-round `other_insurer_payment` values `< $25,000` on UIM features:** verified as legitimate pro-rata allocations of an at-fault driver's `$50,000` per-accident liability limit across multiple injured claimants (`autoins/truth.py:420-423`).
- **Property Damage (`PD`) initial reserve AUC (`0.940` / `0.947`):** purely reflects whether the insured was at fault (`at_fault = 'Y'` vs `'N'`), which is known at FNOL; *within* `at_fault = 'Y'`, `PD` initial-reserve AUC is `0.497` (default) and `0.534` (seed 101) — zero leak.
- **Paid-in-Full bills paid 7–9 days late (78 / 79 bills):** 100% are `Check` payments whose banking date rolled forward to Monday via `next_business`, and `0` received a `Notice of Cancellation`.
- **Other verified invariants:** adjuster caseloads by office (2024: 116–1,116 claims/FTE/yr across offices 1–6), Benford MAD on `COLL` repair payments (`0.0135` default / `0.0147` seed 101), unique Illinois plates (`109,819 / 109,819`), quote within-day ID rank (`0.507` across Bound/Declined/Not Taken), `UM <= BI`, `UMPD`/`COLL` mutual exclusion, Financed/Leased Comp+Coll, and parent–child age gaps (`min 18.0` years) all verified clean.

---

## Run the checks

Build the two reference books, run the validator and unit tests, and replay all 22 data findings:

```bash
python3 generate.py --out /tmp/book-default
python3 generate.py --seed 101 --out /tmp/book-101
python3 validate.py --out /tmp/book-default
python3 validate.py --out /tmp/book-101
python3 -m unittest discover -s tests -v
python3 audit_replay.py /tmp/book-default
python3 audit_replay.py /tmp/book-101
```

Save the script below as `audit_replay.py` (reproduces Findings 1–22; Finding 23 is documentation-only):

```python
#!/usr/bin/env python3
"""Replay every data finding in the post-v1.1.18 realism audit against one output folder.

Usage:
    python3 audit_replay.py [OUT_DIR]
"""
from __future__ import annotations
import sys
from pathlib import Path
import numpy as np
import pandas as pd

OUT = Path(sys.argv[1] if len(sys.argv) > 1 else "output")
_CACHE: dict[str, pd.DataFrame] = {}


def rd(name: str) -> pd.DataFrame:
    if name not in _CACHE:
        df = pd.read_csv(OUT / f"{name}.csv", keep_default_na=False, na_values=[""], low_memory=False)
        for c in df.columns:
            if c.endswith("_date") or c.startswith("date_"):
                df[c] = pd.to_datetime(df[c])
        _CACHE[name] = df
    return _CACHE[name]


def _add_months(dates: pd.Series, months: pd.Series) -> pd.Series:
    out = pd.Series(pd.NaT, index=dates.index)
    ok = dates.notna() & months.notna()
    if ok.any():
        d, m = dates[ok], months[ok].astype(int)
        tot = (d.dt.year * 12 + (d.dt.month - 1)) + m
        yr, mo = tot // 12, (tot % 12) + 1
        dim = pd.PeriodIndex.from_fields(year=yr, month=mo, freq="M").days_in_month
        dy = np.minimum(d.dt.day.to_numpy(), dim.to_numpy())
        out.loc[ok] = pd.to_datetime({"year": yr.to_numpy(), "month": mo.to_numpy(), "day": dy}).to_numpy()
    return out


def f1_eft_bounce_noc():
    rec, inv, pt, tx, cc = rd("billing_receipt"), rd("billing_invoice"), rd("policy_term"), rd("premium_transaction"), rd("customer_contact")
    rp = rec[rec.receipt_type == "Returned Payment"][["invoice_id", "policy_term_id", "policy_id", "receipt_date"]].rename(columns={"receipt_date": "bounce_date"})
    rp = rp[rp.bounce_date >= "2022-01-01"].merge(inv[["invoice_id", "invoice_status", "paid_date"]], on="invoice_id", how="left")
    rp = rp.merge(pt[["policy_term_id", "cancel_reason"]], on="policy_term_id", how="left")
    noc = set(zip(cc.loc[cc.purpose == "Notice of Cancellation", "policy_id"], cc.loc[cc.purpose == "Notice of Cancellation", "contact_date"]))
    has_noc = [((p, d) in noc) for p, d in zip(rp.policy_id, rp.bounce_date)]
    r_dates = tx[tx.transaction_type == "Reinstatement"].groupby("policy_term_id").processed_date.first()
    is_rein_bill = rp.policy_term_id.map(r_dates).eq(rp.paid_date).fillna(False)
    outcome = np.select(
        [(rp.invoice_status == "Canceled") & (rp.cancel_reason == "Non-Payment"),
         is_rein_bill,
         rp.invoice_status == "Paid",
         rp.invoice_status == "Open"],
        ["nonpay_cancel", "nonpay_reinstated", "ordinary_redraft", "open_at_val"],
        default="other_cancel",
    )
    df = pd.DataFrame({"outcome": outcome, "noc": has_noc})
    tab = {k: f"{int(g.noc.sum())}/{len(g)}" for k, g in df.groupby("outcome")}
    print(f"1. bounced EFT drafts (2022+) receiving Notice of Cancellation on bounce_date: {tab}")


def f2_nonpay_final_balance_leak():
    tx, inv = rd("premium_transaction"), rd("billing_invoice")
    np_can = tx[(tx.transaction_type == "Cancellation") & (tx.change_reason == "Non-Payment") & (tx.processed_date <= "2026-12-25")].copy()
    rein = tx[tx.transaction_type == "Reinstatement"][["policy_term_id", "effective_date", "processed_date"]].rename(columns={"processed_date": "rein_date"})
    m = np_can.merge(rein, on=["policy_term_id", "effective_date"], how="left")
    m["is_rein"] = m.rein_date.notna()
    fb = inv[inv.invoice_type == "Final Balance"].groupby("policy_term_id").issue_date.min()
    can_b = inv[inv.invoice_status == "Canceled"].groupby("policy_term_id").size()
    m["fb_date"] = m.policy_term_id.map(fb)
    m["has_fb"] = m.fb_date.notna() & ((m.fb_date - m.processed_date).dt.days.between(0, 14))
    m["has_can_inv"] = m.policy_term_id.map(can_b).fillna(0) > 0
    s, r = m[~m.is_rein], m[m.is_rein]
    lag = (s.fb_date - s.processed_date).dt.days.dropna()
    rlag = (r.rein_date - r.processed_date).dt.days
    cross = tx[tx.transaction_type == "Reinstatement"]
    cross_n = int((cross.effective_date.dt.year != cross.processed_date.dt.year).sum())
    print(f"2. non-pay cancels (<=2026-12-25): standing {int(s.has_fb.sum())}/{len(s)} Final Balance within 14d (med {lag.median():.0f}d), "
          f"{int(s.has_can_inv.sum())}/{len(s)} Canceled bills | reinstated {int(r.has_fb.sum())}/{len(r)} Final Balance within 14d "
          f"(reinstatement lag med {rlag.median():.0f}d, max {rlag.max():.0f}d; {cross_n} cross Dec->Jan)")


def f3_yearend_processed_pileup():
    tx = rd("premium_transaction")
    for kind, label in (("Endorsement", "endorsements"), ("Cancellation", "cancellations")):
        sub = tx[tx.transaction_type == kind]
        last_bdays = {2022: "2022-12-30", 2023: "2023-12-29", 2024: "2024-12-31", 2025: "2025-12-31", 2026: "2026-12-31"}
        if kind == "Cancellation":
            last_bdays = {y: f"{y}-12-31" for y in range(2022, 2027)}
        cnts = {y: int((sub.processed_date == d).sum()) for y, d in last_bdays.items()}
        carry = {y: int(((sub.effective_date >= f"{y}-12-22") & (sub.effective_date <= f"{y}-12-31") & (sub.processed_date >= f"{y+1}-01-01")).sum())
                 for y in range(2022, 2027)}
        prefix = "3." if kind == "Endorsement" else "  "
        print(f"{prefix} {label} on year's last processing day: {cnts} | late-Dec carried to next Jan: {carry}")


def f4_renewal_billing_overlap():
    pt, inv = rd("policy_term"), rd("billing_invoice")
    ren = pt[pt.business_type == "Renewal"][["policy_term_id", "effective_date", "payment_plan"]]
    i1 = inv[(inv.invoice_type == "Down Payment") & (inv.installment_number == 1)][["policy_term_id", "due_date", "paid_date"]]
    i2 = inv[(inv.invoice_type == "Installment") & (inv.installment_number == 2)][["policy_term_id", "issue_date"]]
    b = ren.merge(i1, on="policy_term_id").merge(i2, on="policy_term_id")
    eft = b[b.payment_plan == "Monthly EFT"]
    eft_lag = (eft.paid_date - eft.effective_date).dt.days
    print(f"4. monthly renewals (n={len(b):,}): Inst 2 issued < Inst 1 due {int((b.issue_date < b.due_date).sum()):,} ({(b.issue_date < b.due_date).mean():.1%}), "
          f"<= Inst 1 due {int((b.issue_date <= b.due_date).sum()):,} ({(b.issue_date <= b.due_date).mean():.1%}), "
          f"< Inst 1 paid {int((b.paid_date.notna() & (b.issue_date < b.paid_date)).sum()):,} | "
          f"Monthly EFT Inst 1 draft lag: min {eft_lag.min():.0f}d, med {eft_lag.median():.0f}d")


def f5_bi_reserve_vs_attorney_payment():
    cl, cf, rt, cp = rd("claim"), rd("claim_feature"), rd("claim_reserve_transaction"), rd("claim_payment")
    bi = cf[cf.coverage_code == "BI"].merge(cl[["claim_id", "insured_fault_pct", "denial_reason"]], on="claim_id")
    bi = bi[(bi.insured_fault_pct > 50) & bi.denial_reason.isna()].copy()
    lr = rt[rt.reserve_type == "Loss"].sort_values(["claim_feature_id", "transaction_date", "reserve_transaction_id"])
    init = lr[lr.transaction_type == "Initial Reserve"].set_index("claim_feature_id").outstanding_reserve
    bi["init_res"] = bi.claim_feature_id.map(init)
    lp = cp[(cp.payment_type == "Loss") & (cp.transaction_type != "Void")]
    first_pay = lp.groupby("claim_feature_id").payment_date.min()
    paid_tot = lp.groupby("claim_feature_id").amount.sum()
    bi["paid"] = bi.claim_feature_id.map(paid_tot).fillna(0.0)
    bi["first_pay"] = bi.claim_feature_id.map(first_pay)
    # Pursued BI opened nominal (<= 3500) then raised (> 4000)
    rev = lr[lr.transaction_type == "Reserve Review"]
    raised_d = rev[rev.outstanding_reserve > 4000].groupby("claim_feature_id").transaction_date.min()
    purs = bi[(bi.init_res <= 3500) & bi.claim_feature_id.isin(raised_d.index)].copy()
    purs["raised_date"] = purs.claim_feature_id.map(raised_d)
    att_before = purs[purs.attorney_date.notna() & (purs.attorney_date < purs.raised_date)]
    att_lag = (att_before.raised_date - att_before.attorney_date).dt.days
    pay_before = purs[purs.first_pay.notna() & (purs.first_pay < purs.raised_date)]
    suit_before = purs[purs.suit_date.notna() & (purs.suit_date < purs.raised_date)]
    # Open pursued BI sitting <= 3500 with attorney_date
    last_res = lr.groupby("claim_feature_id").outstanding_reserve.last()
    open_bi = bi[(bi.feature_status == "Open") & (bi.claim_feature_id.map(last_res) <= 3500) & bi.attorney_date.notna()]
    # Precautionary BI opened > 5000 then cut to <= 3500 AFTER attorney retained
    cut_d = rev[rev.outstanding_reserve <= 3500].groupby("claim_feature_id").transaction_date.min()
    prec = bi[(bi.init_res > 5000) & (bi.paid == 0) & (bi.feature_status == "Closed") & bi.claim_feature_id.isin(cut_d.index)].copy()
    prec["cut_date"] = prec.claim_feature_id.map(cut_d)
    cut_after_att = prec[prec.attorney_date.notna() & (prec.attorney_date < prec.cut_date)]
    print(f"5. pursued BI opened nominal then raised (n={len(purs)}): attorney before raise {len(att_before)} "
          f"(med {att_lag.median():.0f}d, max {att_lag.max():.0f}d), suit before raise {len(suit_before)}, "
          f"interim loss payment before raise {len(pay_before)} | open BI <=$3,500 w/ attorney: {len(open_bi)} | "
          f"precautionary BI cut >$5k->nominal AFTER attorney: {len(cut_after_att)}/{len(prec)}")


def f6_new_biz_vehicles():
    v, vmy, pol = rd("insured_vehicle"), rd("vehicle_model_year"), rd("policy")
    v = v.merge(vmy[["vehicle_model_year_id", "model_year"]], on="vehicle_model_year_id").merge(
        pol[["policy_id", "original_inception_date"]], on="policy_id"
    )
    nb = v[(v.added_date >= "2022-01-01") & (v.added_date == v.original_inception_date)]
    mt = v[(v.added_date >= "2022-01-01") & (v.added_date > v.original_inception_date)]
    nb_q4 = nb[nb.added_date.dt.year.between(2022, 2025) & nb.added_date.dt.month.isin([10, 11, 12])]
    mt_q4 = mt[mt.added_date.dt.year.between(2022, 2025) & mt.added_date.dt.month.isin([10, 11, 12])]
    print(f"6. new-business initial cars 2022+ (n={len(nb):,}): delivery miles (<=150) {int((nb.odometer_at_inception <= 150).sum())} "
          f"({(nb.odometer_at_inception <= 150).mean():.2%}), Q4 next-MY {int((nb_q4.model_year > nb_q4.added_date.dt.year).sum())}/{len(nb_q4):,} | "
          f"mid-term 2022+ (n={len(mt):,}): delivery {(mt.odometer_at_inception <= 150).mean():.1%}, "
          f"Q4 next-MY {int((mt_q4.model_year > mt_q4.added_date.dt.year).sum())}/{len(mt_q4):,}")


def f7_denied_coll_250():
    cl, cf, rt = rd("claim"), rd("claim_feature"), rd("claim_reserve_transaction")
    init = rt[(rt.reserve_type == "Loss") & (rt.transaction_type == "Initial Reserve")].set_index("claim_feature_id").outstanding_reserve
    coll = cf[cf.coverage_code == "COLL"].merge(cl[["claim_id", "denial_reason"]], on="claim_id")
    coll["init_res"] = coll.claim_feature_id.map(init)
    den = coll[coll.denial_reason.notna()]
    ok = coll[coll.denial_reason.isna()]
    print(f"7. COLL initial reserve == $250.00: denied {int((den.init_res == 250).sum())}/{len(den)}, "
          f"non-denied {int((ok.init_res == 250).sum())}/{len(ok):,}")


def f8_uim_early_open_and_offset():
    cl, cf, cp = rd("claim"), rd("claim_feature"), rd("claim_payment")
    uim = cf[cf.um_uim_type == "Underinsured"].merge(cl[["claim_id", "loss_date"]], on="claim_id")
    lag = (uim.open_date - uim.loss_date).dt.days
    paid = cp[(cp.payment_type == "Loss") & (cp.transaction_type != "Void")].groupby("claim_feature_id").amount.sum()
    uim["paid"] = uim.claim_feature_id.map(paid).fillna(0.0)
    op = uim[uim.feature_status == "Open"]
    print(f"8. UIM features (n={len(uim)}): opened <=7d {int((lag <= 7).sum())} ({(lag <= 7).mean():.1%}), day 0 {int((lag == 0).sum())}, "
          f"med {lag.median():.0f}d | open UIM at val: {len(op)}, with other_insurer_payment populated {int(op.other_insurer_payment.notna().sum())}/{len(op)} "
          f"(all $0 paid: {int((op.paid == 0).sum())}/{len(op)})")


def f9_ibnr_deductible_reimb():
    cp, cl, ib = rd("claim_payment"), rd("claim"), rd("ibnr_estimate")
    dr = cp[cp.transaction_type == "Deductible Reimbursement"].merge(cl[["claim_id", "loss_date"]], on="claim_id")
    dr = dr[dr.loss_date >= "2022-01-01"].copy()
    dr["ay"] = dr.loss_date.dt.year
    lag = (dr.payment_date - dr.loss_date).dt.days
    pd26 = ib[(ib.accounting_period == "2026-12") & (ib.coverage_group == "Physical Damage")].reported_incurred.sum()
    # Mature AY 2022-2024 jump after first 100% reported month
    jumps = {}
    for ay in (2022, 2023, 2024):
        sub = ib[(ib.coverage_group == "Physical Damage") & (ib.accident_year == ay)].groupby("accounting_period").agg(
            ri=("reported_incurred", "sum"), pct=("percent_reported", "min")
        )
        m100 = sub[sub.pct >= 0.9999].index.min()
        delta = sub.loc["2026-12", "ri"] - sub.loc[m100, "ri"]
        cutoff = pd.Period(m100, "M").end_time
        dr_after = dr[(dr.ay == ay) & (dr.payment_date > cutoff)].amount.sum()
        jumps[ay] = f"+${delta:,.0f} (DR ${dr_after:,.0f}, {dr_after/delta:.0%})" if delta else "$0"
    print(f"9. AY22-26 Deductible Reimb: {len(dr):,} rows, ${dr.amount.sum():,.2f} ({dr.amount.sum()/pd26:.2%} of PD reported_incurred), "
          f"med lag {lag.median():.0f}d, >270d {int((lag > 270).sum())} | post-100% jumps: {jumps}")


def f10_loan_payoff_unsettled():
    v, vt, pt = rd("insured_vehicle"), rd("answer_key/insured_vehicle_truth"), rd("policy_term")
    last = pt.sort_values(["policy_id", "term_number"]).groupby("policy_id").tail(1)
    pol_end = last.cancel_date.where(last.cancel_date.notna(), last.expiration_date.where(last.nonrenewal_reason.notna()))
    m = v.merge(vt[["insured_vehicle_id", "loan_start_date", "loan_term_months", "lease_end"]], on="insured_vehicle_id")
    m["pol_end"] = m.policy_id.map(pd.Series(pol_end.to_numpy(), index=last.policy_id.to_numpy()))
    m["mat"] = _add_months(m.loan_start_date, m.loan_term_months)
    m["car_end"] = m.removed_date.combine_first(m.pol_end).clip(upper=pd.Timestamp("2026-12-31"))
    stuck = m[(m.ownership == "Financed") & m.mat.notna() & m.car_end.notna() & (m.mat <= m.car_end)]
    past = (stuck.car_end - stuck.mat).dt.days
    print(f"10. removed cars or ended policies still Financed past loan maturity: {len(stuck)} "
          f"(with gap_coverage='Y': {int((stuck.gap_coverage == 'Y').sum())}, max {past.max():.0f}d past maturity)")


def f11_quote_driver_removal_zero():
    q = rd("quote").sort_values(["original_quote_id", "quote_version"])
    prev = q.groupby("original_quote_id").shift(1)
    same = prev.quote_version.notna()
    d_drv = q.number_of_drivers - prev.number_of_drivers
    d_prem = (q.quoted_annual_premium - prev.quoted_annual_premium).round(2)
    d_comp = (q.competitor_annual_premium - prev.competitor_annual_premium).round(2)
    rem = same & (d_drv < 0)
    add = same & (d_drv > 0)
    rem_ia = rem & q.competitor_annual_premium.notna() & prev.competitor_annual_premium.notna()
    print(f"11. quote revisions removing a driver: {int(rem.sum())}, $0.00 quoted change {int((d_prem[rem] == 0).sum())}/{int(rem.sum())}, "
          f"$0.00 competitor change {int((d_comp[rem_ia] == 0).sum())}/{int(rem_ia.sum())} | "
          f"adding a driver: $0.00 quoted change {int((d_prem[add] == 0).sum())}/{int(add.sum())}")


def f12_claimant_birth_years():
    clm, cf, cm = rd("claim"), rd("claim_feature"), rd("claimant")
    c0 = cf[cf.claimant_id.notna()].merge(clm[["claim_id", "loss_date"]], on="claim_id").groupby("claimant_id", as_index=False).loss_date.min()
    m = cm.merge(c0, on="claimant_id")
    m["yr"] = m.loss_date.dt.year
    m["age"] = (m.loss_date - m.date_of_birth).dt.days / 365.25
    m22, m26 = m[m.yr == 2022], m[m.yr == 2026]
    print(f"12. third-party claimants (n={len(m):,}): DOB years {m.date_of_birth.dt.year.min()}..{m.date_of_birth.dt.year.max()}, "
          f"age<16: {int((m.age < 16).sum())} | 2022 mean age {m22.age.mean():.1f} (16-20: {int(m22.age.between(16, 21, inclusive='left').sum())}) -> "
          f"2026 mean age {m26.age.mean():.1f} (16-20: {int(m26.age.between(16, 21, inclusive='left').sum())}, 16-19: {int(m26.age.between(16, 20, inclusive='left').sum())})")


def f13_transfer_then_nonrenew():
    ro, cc, di = rd("renewal_offer"), rd("customer_contact"), rd("driver_incident")
    nr = ro[ro.outcome == "Company Non-Renewal"][["renewal_offer_id", "policy_id", "renewal_effective_date", "underwriting_incident_id"]]
    xf = cc[cc.purpose == "Notice of Transfer"][["policy_id", "contact_date"]].rename(columns={"contact_date": "xfer_date"})
    m = nr.merge(xf, on="policy_id")
    m = m[(m.renewal_effective_date - m.xfer_date).dt.days.between(45, 95)].drop_duplicates("renewal_offer_id")
    m = m.merge(di[["incident_id", "known_date"]], left_on="underwriting_incident_id", right_on="incident_id", how="left")
    known_before = (m.known_date <= m.xfer_date).sum()
    print(f"13. company non-renewals that first received a Notice of Transfer for the same renewal: {len(m)}/{len(nr)} "
          f"({len(m)/len(nr):.1%}); triggering incident already known on transfer review date: {int(known_before)}/{len(m)}")


def f14_insurer_driven_renewal_rerate():
    ro, pt, ex, v, vt = rd("renewal_offer"), rd("policy_term"), rd("exposure"), rd("insured_vehicle"), rd("answer_key/insured_vehicle_truth")
    ren = ro[(ro.outcome == "Renewed") & ro.revised_offer_date.isna()].merge(
        pt[["policy_term_id", "rating_date", "effective_date", "payment_plan"]], left_on="renewal_policy_term_id", right_on="policy_term_id"
    ).merge(pt[["policy_term_id", "payment_plan"]].rename(columns={"policy_term_id": "expiring_policy_term_id", "payment_plan": "exp_plan"}), on="expiring_policy_term_id")
    eff = ren[ren.rating_date == ren.effective_date]
    ex0 = ex[ex.endorsement_number == 0]
    exp_last = ex.sort_values(["policy_term_id", "insured_vehicle_id", "endorsement_number"]).groupby(["policy_term_id", "insured_vehicle_id"], as_index=False).last()
    cmp = eff[["renewal_offer_id", "expiring_policy_term_id", "renewal_policy_term_id", "offer_date", "exp_plan", "payment_plan"]].merge(
        ex0.rename(columns={"policy_term_id": "renewal_policy_term_id"}), on="renewal_policy_term_id"
    ).merge(exp_last.rename(columns={"policy_term_id": "expiring_policy_term_id"}), on=["expiring_policy_term_id", "insured_vehicle_id"], suffixes=("_n", "_o"))
    vt = vt.assign(loan_end=_add_months(vt.loan_start_date, vt.loan_term_months))
    cmp = cmp.merge(vt[["insured_vehicle_id", "loan_end", "lease_end", "lease_end_date"]], on="insured_vehicle_id", how="left")
    cust = ((cmp.payment_plan != cmp.exp_plan) | (cmp.multi_policy_discount_n != cmp.multi_policy_discount_o)
            | (cmp.bi_limit_n != cmp.bi_limit_o) | (cmp.um_limit_n != cmp.um_limit_o) | (cmp.med_pay_limit_n != cmp.med_pay_limit_o)
            | ((cmp.collision_deductible_n > 0) != (cmp.collision_deductible_o > 0))
            | ((cmp.comprehensive_deductible_n > 0) != (cmp.comprehensive_deductible_o > 0))
            | ((cmp.collision_deductible_n > 0) & (cmp.collision_deductible_o > 0) & (cmp.collision_deductible_n > cmp.collision_deductible_o))
            | ((cmp.comprehensive_deductible_n > 0) & (cmp.comprehensive_deductible_o > 0) & (cmp.comprehensive_deductible_n > cmp.comprehensive_deductible_o))
            | (cmp.full_glass_coverage_n != cmp.full_glass_coverage_o)
            | (cmp.rental_reimbursement_n.fillna("") != cmp.rental_reimbursement_o.fillna(""))
            | (cmp.towing_and_labor_n != cmp.towing_and_labor_o) | (cmp.umpd_coverage_n != cmp.umpd_coverage_o)
            | (cmp.rated_annual_mileage_n != cmp.rated_annual_mileage_o) | (cmp.rated_primary_use_n != cmp.rated_primary_use_o))
    gap_drop = (cmp.gap_coverage_o == "Y") & (cmp.gap_coverage_n == "N")
    ended_before = (cmp.loan_end.notna() & (cmp.loan_end <= cmp.offer_date)) | (cmp.lease_end.isin(["Purchased", "Purchased with a Loan"]) & cmp.lease_end_date.notna() & (cmp.lease_end_date <= cmp.offer_date))
    ded_dn = (((cmp.collision_deductible_n > 0) & (cmp.collision_deductible_o > 0) & (cmp.collision_deductible_n < cmp.collision_deductible_o))
              | ((cmp.comprehensive_deductible_n > 0) & (cmp.comprehensive_deductible_o > 0) & (cmp.comprehensive_deductible_n < cmp.comprehensive_deductible_o)))
    fl = pd.DataFrame({"oid": cmp.renewal_offer_id, "cust": cust, "gap": gap_drop, "pre": gap_drop & ended_before, "ded": ded_dn}).groupby("oid").any()
    nc = fl[~fl.cust]
    print(f"14. unrevised renewals rated on effective_date with NO customer change: {len(nc)}/{len(eff):,} "
          f"(deductible step-down only: {int((~nc.gap & nc.ded).sum())}, pre-offer loan/lease maturity GAP drop only: {int((nc.pre & ~nc.ded).sum())}, "
          f"early-payoff GAP drop only: {int((nc.gap & ~nc.pre & ~nc.ded).sum())}, both: {int((nc.gap & nc.ded).sum())})")


def f15_telematics_optout_off_by_one():
    en, sc, ex = rd("telematics_enrollment"), rd("telematics_score"), rd("exposure")
    oo = en[en.end_reason == "Opted Out"]
    bad = sc.merge(oo[["enrollment_id", "end_date"]], on="enrollment_id")
    bad = bad[bad.applied_to_policy_term_id.notna() & (bad.period_end_date == bad.end_date)]
    bex = ex.merge(bad[["applied_to_policy_term_id", "insured_vehicle_id"]].rename(columns={"applied_to_policy_term_id": "policy_term_id"}),
                   on=["policy_term_id", "insured_vehicle_id"])
    print(f"15. telematics opt-out off=0 scores applied to a post-opt-out renewal: {len(bad)} score rows across {bad.policy_id.nunique()} policies "
          f"({len(bex)} exposure rows with telematics_enrolled='Y' and discount {int(bex.telematics_discount_pct.min())}%-{int(bex.telematics_discount_pct.max())}%, "
          f"all after end_date)")


def f16_within_day_claim_id_order():
    cl, cf = rd("claim"), rd("claim_feature")
    d = cl.assign(n=cl.groupby("report_date").claim_id.transform("size"),
                  rk=cl.groupby("report_date").claim_id.rank(pct=True))
    d5 = d[d.n >= 5]
    af = cl[cl.cause_of_loss == "AF_MV"][["report_date", "claim_number"]]
    rs = cl[cl.cause_of_loss == "ROADSIDE"][["report_date", "claim_number"]]
    pr = af.merge(rs, on="report_date", suffixes=("_a", "_r"))
    p_af_lt_rs = (pr.claim_number_a < pr.claim_number_r).mean()
    f = cf.assign(n=cf.groupby("open_date").claim_feature_id.transform("size"),
                  rk=cf.groupby("open_date").claim_feature_id.rank(pct=True))
    f5 = f[f.n >= 5].groupby("coverage_code").rk.mean()
    print(f"16. within-day claim_id rank: AF_MV {d5[d5.cause_of_loss=='AF_MV'].rk.mean():.3f} vs ROADSIDE {d5[d5.cause_of_loss=='ROADSIDE'].rk.mean():.3f} "
          f"(same-day P(claim_number(AF_MV)<ROADSIDE)={p_af_lt_rs:.3f} on {len(pr):,} pairs) | "
          f"within-day claim_feature_id rank: GAP {f5.get('GAP', np.nan):.3f}, BI {f5['BI']:.3f}, PD {f5['PD']:.3f}, COLL {f5['COLL']:.3f}, COMP {f5['COMP']:.3f}, TOW {f5['TOW']:.3f}")


def f17_policy_term_minted_on_offer():
    pt, ex, ro = rd("policy_term"), rd("exposure"), rd("renewal_offer")
    pt25 = pt[(pt.business_type == "Renewal") & (pt.rating_date <= "2025-12-31") & (pt.effective_date > "2025-12-31")]
    ex25 = ex[(ex.rating_date <= "2025-12-31") & (ex.coverage_start_date > "2025-12-31")].merge(pt[["policy_term_id", "business_type"]], on="policy_term_id")
    ex25 = ex25[ex25.business_type == "Renewal"]
    jan26 = pt[(pt.business_type == "Renewal") & (pt.effective_date.dt.year == 2026) & (pt.effective_date.dt.month == 1)]
    dec25 = pt[(pt.business_type == "New") & (pt.effective_date.dt.year == 2025) & (pt.effective_date.dt.month == 12)]
    pend = ro[ro.outcome == "Pending"]
    print(f"17. renewals rated <=2025-12-31 for eff >2025-12-31: {len(pt25):,} terms / {len(ex25):,} exposure rows (100% Renewed; Pending at 2026-12-31: 0/{len(pend):,}) | "
          f"Jan 2026 renewals with policy_term_id < median Dec 2025 New Biz: {(jan26.policy_term_id < dec25.policy_term_id.median()).mean():.1%}")


def f18_siu_investigator_lookahead():
    emp, siu = rd("employee"), rd("siu_referral")
    term_siu = emp[(emp.job_title == "SIU Investigator") & emp.termination_date.notna()]
    if len(term_siu) == 0:
        print(f"18. terminated SIU investigators: 0 (2 active all 5 years; leak latent on this seed)")
        return
    parts = []
    for _, r in term_siu.iterrows():
        td = r.termination_date
        sub = siu[(siu.referral_date >= td - pd.Timedelta(days=180)) & (siu.referral_date < td)]
        before = sub[sub.closed_date.notna() & (sub.closed_date < td)]
        after = sub[sub.closed_date.isna() | (sub.closed_date >= td)]
        parts.append(f"emp={r.employee_id} (term {td.strftime('%Y-%m-%d')}): assigned {int((before.investigator_employee_id==r.employee_id).sum())}/{len(before)} "
                     f"closing before term vs {int((after.investigator_employee_id==r.employee_id).sum())}/{len(after)} closing on/after term")
    print(f"18. SIU investigator lookahead (180d pre-termination): {'; '.join(parts)}")


def f19_five_year_nonrenewal_boundary():
    ro, pol, drv, di = rd("renewal_offer"), rd("policy"), rd("driver"), rd("driver_incident")
    nr = ro[ro.outcome == "Company Non-Renewal"].merge(pol[["policy_id", "original_inception_date"]], on="policy_id")
    def cy(a, b):
        return (a.dt.year - b.dt.year) - ((a.dt.month < b.dt.month) | ((a.dt.month == b.dt.month) & (a.dt.day < b.dt.day))).astype(int)
    b = nr[(cy(nr.renewal_effective_date, nr.original_inception_date) >= 5) & (cy(nr.offer_date, nr.original_inception_date) < 5)]
    no_stat = 0
    for _, r in b.iterrows():
        p_drvs = drv[(drv.policy_id == r.policy_id) & (drv.driver_status == "Rated") & (drv.added_date <= r.offer_date)
                     & (drv.removed_date.isna() | (drv.removed_date > r.offer_date))].driver_id
        sub = di[di.driver_id.isin(p_drvs) & (di.known_date <= r.offer_date)]
        g1 = len(sub[(sub.incident_type == "Major Violation") & sub.description.isin(["DUI", "Leaving the scene"]) & sub.conviction_date.notna() & (sub.conviction_date > r.offer_date - pd.DateOffset(months=36))])
        g2 = len(sub[(sub.incident_type == "Major Violation") & (sub.description == "Driving while suspended") & (sub.incident_date > r.offer_date - pd.DateOffset(months=12))])
        g3 = len(sub[sub.incident_type.isin(["Minor Violation", "Major Violation"]) & sub.conviction_date.notna() & (sub.conviction_date > r.offer_date - pd.DateOffset(months=12))])
        if g1 == 0 and g2 == 0 and g3 < 3:
            no_stat += 1
    lead = (b.renewal_effective_date - b.offer_date).dt.days
    print(f"19. 215 ILCS 5/143.19.1 boundary (5 yrs at renewal_effective_date, 4 at offer_date): {len(b)}/{len(nr)} non-renewals "
          f"({no_stat} with no statutory ground on record; notice lead {lead.min()}-{lead.max()}d)")


def f20_unclaimed_notice_gating():
    cc, cp = rd("customer_contact"), rd("claim_payment")
    upn = cc[cc.purpose == "Unclaimed Property Notice"]
    rem = cp[cp.transaction_type == "Unclaimed Property Remittance"]
    print(f"20. Unclaimed Property Notices: {len(upn)} total (months {upn.contact_date.dt.month.value_counts().sort_index().to_dict()}), "
          f"{int((upn.contact_date.dt.year == 2026).sum())} in Jul-Aug 2026 gated on Oct 2026 remittance ({len(rem)} total remittances)")


def f21_cat_xol_subject_premium():
    ra, ex, pt = rd("reinsurance_cession"), rd("exposure"), rd("policy_term")
    xol = ra[ra.treaty_id.str.startswith("XOL-")]
    x26 = xol[xol.accounting_period.str.startswith("2026")].groupby("company_id").ceded_premium.sum()
    ex_m = ex.merge(pt[["policy_term_id", "company_id", "effective_date", "expiration_date"]], on="policy_term_id")
    a, b = np.datetime64("2026-01-01"), np.datetime64("2027-01-01")
    ov = (np.minimum(ex_m.coverage_end_date.to_numpy().astype("M8[D]"), b) - np.maximum(ex_m.coverage_start_date.to_numpy().astype("M8[D]"), a)).astype("timedelta64[D]").astype(int).clip(0)
    span = (ex_m.expiration_date.to_numpy().astype("M8[D]") - ex_m.effective_date.to_numpy().astype("M8[D]")).astype("timedelta64[D]").astype(int)
    comp = pd.Series(ex_m.comprehensive_premium.to_numpy() * ov / np.maximum(span, 1)).groupby(ex_m.company_id.to_numpy()).sum()
    ppc_net_comp = (0.75 * comp[3]) / (comp[1] + comp[2] + 0.75 * comp[3])
    print(f"21. 2026 Cat XOL PPC share: {x26[3]/x26.sum():.1%} (${x26[3]:,.0f}/${x26.sum():,.0f}) vs PPC Comp gross share {comp[3]/comp.sum():.1%} "
          f"and net-of-25%-QS Comp share {ppc_net_comp:.1%}")


def f22_unvalued_total_loss_fields():
    cf, cl, rt, veh = rd("claim_feature"), rd("claim"), rd("claim_reserve_transaction"), rd("insured_vehicle")
    rev_cnt = rt[(rt.reserve_type == "Loss") & (rt.transaction_type == "Reserve Review")].groupby("claim_feature_id").size()
    op = cf[(cf.total_loss == "Y") & (cf.feature_status == "Open")].merge(
        cl[["claim_id", "cause_of_loss", "insured_vehicle_id", "claim_office_id"]], on="claim_id"
    ).merge(veh[["insured_vehicle_id", "removal_reason"]], on="insured_vehicle_id", how="left")
    op["n_rev"] = op.claim_feature_id.map(rev_cnt).fillna(0).astype(int)
    unv = op[op.n_rev == 0]
    pre_app = unv[unv.claim_office_id.isin([1, 2])]
    print(f"22. open total losses with 0 valuation reviews: {len(unv)} (still in field offices 1/2 pre-appraisal: {len(pre_app)}); "
          f"owner_retained_salvage='Y' {int((unv.owner_retained_salvage == 'Y').sum())}, "
          f"insured_vehicle.removal_reason='Total Loss' {int((unv.removal_reason == 'Total Loss').sum())}")


if __name__ == "__main__":
    for fn in (f1_eft_bounce_noc, f2_nonpay_final_balance_leak, f3_yearend_processed_pileup, f4_renewal_billing_overlap,
               f5_bi_reserve_vs_attorney_payment, f6_new_biz_vehicles, f7_denied_coll_250, f8_uim_early_open_and_offset,
               f9_ibnr_deductible_reimb, f10_loan_payoff_unsettled, f11_quote_driver_removal_zero, f12_claimant_birth_years,
               f13_transfer_then_nonrenew, f14_insurer_driven_renewal_rerate, f15_telematics_optout_off_by_one,
               f16_within_day_claim_id_order, f17_policy_term_minted_on_offer, f18_siu_investigator_lookahead,
               f19_five_year_nonrenewal_boundary, f20_unclaimed_notice_gating, f21_cat_xol_subject_premium,
               f22_unvalued_total_loss_fields):
        fn()
```

On `main` at `c0b0cf4`, the script prints, for the **default book** (`seed=20250101`):

```text
1. bounced EFT drafts (2022+) receiving Notice of Cancellation on bounce_date: {'nonpay_cancel': '979/979', 'nonpay_reinstated': '275/275', 'open_at_val': '0/22', 'ordinary_redraft': '0/5692', 'other_cancel': '0/5'}
2. non-pay cancels (<=2026-12-25): standing 4014/4030 Final Balance within 14d (med 1d), 4030/4030 Canceled bills | reinstated 0/1085 Final Balance within 14d (reinstatement lag med 5d, max 32d; 13 cross Dec->Jan)
3. endorsements on year's last processing day: {2022: 49, 2023: 57, 2024: 54, 2025: 48, 2026: 162} | late-Dec carried to next Jan: {2022: 97, 2023: 141, 2024: 90, 2025: 95, 2026: 0}
   cancellations on year's last processing day: {2022: 1, 2023: 3, 2024: 3, 2025: 3, 2026: 10} | late-Dec carried to next Jan: {2022: 7, 2023: 14, 2024: 8, 2025: 7, 2026: 0}
4. monthly renewals (n=88,011): Inst 2 issued < Inst 1 due 7,105 (8.1%), <= Inst 1 due 37,179 (42.2%), < Inst 1 paid 22,368 | Monthly EFT Inst 1 draft lag: min 10d, med 10d
5. pursued BI opened nominal then raised (n=751): attorney before raise 319 (med 74d, max 183d), suit before raise 6, interim loss payment before raise 29 | open BI <=$3,500 w/ attorney: 33 | precautionary BI cut >$5k->nominal AFTER attorney: 66/1035
6. new-business initial cars 2022+ (n=39,005): delivery miles (<=150) 15 (0.04%), Q4 next-MY 0/7,145 | mid-term 2022+ (n=37,581): delivery 27.5%, Q4 next-MY 1389/7,394
7. COLL initial reserve == $250.00: denied 27/27, non-denied 0/10,723
8. UIM features (n=71): opened <=7d 57 (80.3%), day 0 13, med 2d | open UIM at val: 14, with other_insurer_payment populated 14/14 (all $0 paid: 14/14)
9. AY22-26 Deductible Reimb: 1,203 rows, $760,876.63 (0.86% of PD reported_incurred), med lag 150d, >270d 119 | post-100% jumps: {2022: '+$12,985 (DR $9,776, 75%)', 2023: '+$15,842 (DR $14,615, 92%)', 2024: '+$11,367 (DR $10,126, 89%)'}
10. removed cars or ended policies still Financed past loan maturity: 558 (with gap_coverage='Y': 73, max 402d past maturity)
11. quote revisions removing a driver: 887, $0.00 quoted change 887/887, $0.00 competitor change 319/319 | adding a driver: $0.00 quoted change 1115/1528
12. third-party claimants (n=8,843): DOB years 1945..2005, age<16: 0 | 2022 mean age 47.3 (16-20: 137) -> 2026 mean age 51.5 (16-20: 10, 16-19: 0)
13. company non-renewals that first received a Notice of Transfer for the same renewal: 100/533 (18.8%); triggering incident already known on transfer review date: 99/100
14. unrevised renewals rated on effective_date with NO customer change: 731/17,424 (deductible step-down only: 254, pre-offer loan/lease maturity GAP drop only: 61, early-payoff GAP drop only: 415, both: 1)
15. telematics opt-out off=0 scores applied to a post-opt-out renewal: 10 score rows across 7 policies (13 exposure rows with telematics_enrolled='Y' and discount 7%-23%, all after end_date)
16. within-day claim_id rank: AF_MV 0.428 vs ROADSIDE 0.616 (same-day P(claim_number(AF_MV)<ROADSIDE)=0.646 on 22,783 pairs) | within-day claim_feature_id rank: GAP 0.053, BI 0.364, PD 0.439, COLL 0.511, COMP 0.576, TOW 0.607
17. renewals rated <=2025-12-31 for eff >2025-12-31: 2,894 terms / 4,944 exposure rows (100% Renewed; Pending at 2026-12-31: 0/3,839) | Jan 2026 renewals with policy_term_id < median Dec 2025 New Biz: 51.8%
18. terminated SIU investigators: 0 (2 active all 5 years; leak latent on this seed)
19. 215 ILCS 5/143.19.1 boundary (5 yrs at renewal_effective_date, 4 at offer_date): 25/533 non-renewals (20 with no statutory ground on record; notice lead 30-45d)
20. Unclaimed Property Notices: 9 total (months {7: 6, 8: 3}), 6 in Jul-Aug 2026 gated on Oct 2026 remittance (9 total remittances)
21. 2026 Cat XOL PPC share: 10.7% ($58,911/$550,000) vs PPC Comp gross share 7.2% and net-of-25%-QS Comp share 5.5%
22. open total losses with 0 valuation reviews: 13 (still in field offices 1/2 pre-appraisal: 1); owner_retained_salvage='Y' 2, insured_vehicle.removal_reason='Total Loss' 11
```

And on **seed 101** (notably exposing Finding 18):

```text
1. bounced EFT drafts (2022+) receiving Notice of Cancellation on bounce_date: {'nonpay_cancel': '1014/1014', 'nonpay_reinstated': '278/278', 'open_at_val': '0/27', 'ordinary_redraft': '0/5684', 'other_cancel': '0/6'}
2. non-pay cancels (<=2026-12-25): standing 4128/4146 Final Balance within 14d (med 1d), 4146/4146 Canceled bills | reinstated 0/1058 Final Balance within 14d (reinstatement lag med 5d, max 32d; 12 cross Dec->Jan)
3. endorsements on year's last processing day: {2022: 60, 2023: 53, 2024: 73, 2025: 63, 2026: 140} | late-Dec carried to next Jan: {2022: 126, 2023: 134, 2024: 113, 2025: 94, 2026: 0}
   cancellations on year's last processing day: {2022: 2, 2023: 1, 2024: 6, 2025: 8, 2026: 17} | late-Dec carried to next Jan: {2022: 5, 2023: 13, 2024: 5, 2025: 14, 2026: 0}
4. monthly renewals (n=87,756): Inst 2 issued < Inst 1 due 7,052 (8.0%), <= Inst 1 due 36,854 (42.0%), < Inst 1 paid 22,646 | Monthly EFT Inst 1 draft lag: min 10d, med 10d
5. pursued BI opened nominal then raised (n=624): attorney before raise 263 (med 75d, max 196d), suit before raise 7, interim loss payment before raise 37 | open BI <=$3,500 w/ attorney: 38 | precautionary BI cut >$5k->nominal AFTER attorney: 66/1004
6. new-business initial cars 2022+ (n=38,810): delivery miles (<=150) 11 (0.03%), Q4 next-MY 0/7,177 | mid-term 2022+ (n=37,738): delivery 27.0%, Q4 next-MY 1386/7,519
7. COLL initial reserve == $250.00: denied 28/28, non-denied 0/10,243
8. UIM features (n=58): opened <=7d 47 (81.0%), day 0 10, med 4d | open UIM at val: 6, with other_insurer_payment populated 6/6 (all $0 paid: 6/6)
9. AY22-26 Deductible Reimb: 1,198 rows, $788,912.52 (0.90% of PD reported_incurred), med lag 146d, >270d 115 | post-100% jumps: {2022: '+$3,518 (DR $3,024, 86%)', 2023: '+$18,034 (DR $13,063, 72%)', 2024: '+$22,986 (DR $21,072, 92%)'}
10. removed cars or ended policies still Financed past loan maturity: 524 (with gap_coverage='Y': 52, max 391d past maturity)
11. quote revisions removing a driver: 829, $0.00 quoted change 829/829, $0.00 competitor change 324/324 | adding a driver: $0.00 quoted change 1088/1495
12. third-party claimants (n=8,326): DOB years 1945..2005, age<16: 0 | 2022 mean age 46.5 (16-20: 134) -> 2026 mean age 51.0 (16-20: 9, 16-19: 0)
13. company non-renewals that first received a Notice of Transfer for the same renewal: 101/521 (19.4%); triggering incident already known on transfer review date: 95/101
14. unrevised renewals rated on effective_date with NO customer change: 695/17,212 (deductible step-down only: 245, pre-offer loan/lease maturity GAP drop only: 54, early-payoff GAP drop only: 393, both: 3)
15. telematics opt-out off=0 scores applied to a post-opt-out renewal: 12 score rows across 8 policies (16 exposure rows with telematics_enrolled='Y' and discount 5%-25%, all after end_date)
16. within-day claim_id rank: AF_MV 0.429 vs ROADSIDE 0.617 (same-day P(claim_number(AF_MV)<ROADSIDE)=0.649 on 21,474 pairs) | within-day claim_feature_id rank: GAP 0.054, BI 0.363, PD 0.436, COLL 0.509, COMP 0.574, TOW 0.605
17. renewals rated <=2025-12-31 for eff >2025-12-31: 2,951 terms / 5,002 exposure rows (100% Renewed; Pending at 2026-12-31: 0/3,935) | Jan 2026 renewals with policy_term_id < median Dec 2025 New Biz: 41.9%
18. SIU investigator lookahead (180d pre-termination): emp=132 (term 2026-10-29): assigned 12/19 closing before term vs 0/5 closing on/after term
19. 215 ILCS 5/143.19.1 boundary (5 yrs at renewal_effective_date, 4 at offer_date): 19/521 non-renewals (14 with no statutory ground on record; notice lead 30-44d)
20. Unclaimed Property Notices: 7 total (months {7: 2, 8: 5}), 4 in Jul-Aug 2026 gated on Oct 2026 remittance (9 total remittances)
21. 2026 Cat XOL PPC share: 10.3% ($53,433/$520,000) vs PPC Comp gross share 6.8% and net-of-25%-QS Comp share 5.2%
22. open total losses with 0 valuation reviews: 23 (still in field offices 1/2 pre-appraisal: 5); owner_retained_salvage='Y' 2, insured_vehicle.removal_reason='Total Loss' 21
```

[limitations]: https://github.com/subwaymatch/lakefront-auto-insurance-dataset/blob/c0b0cf4e5a7bd74d9e55f100392bf946b70a12ee/docs/limitations.md
[real_data_cmp]: https://github.com/subwaymatch/lakefront-auto-insurance-dataset/blob/c0b0cf4e5a7bd74d9e55f100392bf946b70a12ee/docs/real_data_comparison.md
[bill_missed]: https://github.com/subwaymatch/lakefront-auto-insurance-dataset/blob/c0b0cf4e5a7bd74d9e55f100392bf946b70a12ee/autoins/billing.py#L304
[bill_bounce_noc]: https://github.com/subwaymatch/lakefront-auto-insurance-dataset/blob/c0b0cf4e5a7bd74d9e55f100392bf946b70a12ee/autoins/billing.py#L403-L406
[sim_rein]: https://github.com/subwaymatch/lakefront-auto-insurance-dataset/blob/c0b0cf4e5a7bd74d9e55f100392bf946b70a12ee/autoins/simulate.py#L497-L503
[bill_can]: https://github.com/subwaymatch/lakefront-auto-insurance-dataset/blob/c0b0cf4e5a7bd74d9e55f100392bf946b70a12ee/autoins/billing.py#L104
[bill_status]: https://github.com/subwaymatch/lakefront-auto-insurance-dataset/blob/c0b0cf4e5a7bd74d9e55f100392bf946b70a12ee/autoins/billing.py#L299
[bill_fb]: https://github.com/subwaymatch/lakefront-auto-insurance-dataset/blob/c0b0cf4e5a7bd74d9e55f100392bf946b70a12ee/autoins/billing.py#L334-L345
[tx_doc]: https://github.com/subwaymatch/lakefront-auto-insurance-dataset/blob/c0b0cf4e5a7bd74d9e55f100392bf946b70a12ee/autoins/tables.py#L743-L744
[tx_end_clamp]: https://github.com/subwaymatch/lakefront-auto-insurance-dataset/blob/c0b0cf4e5a7bd74d9e55f100392bf946b70a12ee/autoins/tables.py#L796-L798
[tx_can_clamp]: https://github.com/subwaymatch/lakefront-auto-insurance-dataset/blob/c0b0cf4e5a7bd74d9e55f100392bf946b70a12ee/autoins/tables.py#L816-L817
[bill_lead]: https://github.com/subwaymatch/lakefront-auto-insurance-dataset/blob/c0b0cf4e5a7bd74d9e55f100392bf946b70a12ee/autoins/billing.py#L41-L46
[bill_first]: https://github.com/subwaymatch/lakefront-auto-insurance-dataset/blob/c0b0cf4e5a7bd74d9e55f100392bf946b70a12ee/autoins/billing.py#L97-L98
[bill_sched]: https://github.com/subwaymatch/lakefront-auto-insurance-dataset/blob/c0b0cf4e5a7bd74d9e55f100392bf946b70a12ee/autoins/billing.py#L112-L113
[bill_eft]: https://github.com/subwaymatch/lakefront-auto-insurance-dataset/blob/c0b0cf4e5a7bd74d9e55f100392bf946b70a12ee/autoins/billing.py#L262
[clm_pres]: https://github.com/subwaymatch/lakefront-auto-insurance-dataset/blob/c0b0cf4e5a7bd74d9e55f100392bf946b70a12ee/autoins/claims.py#L528-L540
[clm_pres_use]: https://github.com/subwaymatch/lakefront-auto-insurance-dataset/blob/c0b0cf4e5a7bd74d9e55f100392bf946b70a12ee/autoins/claims.py#L607-L628
[clm_att]: https://github.com/subwaymatch/lakefront-auto-insurance-dataset/blob/c0b0cf4e5a7bd74d9e55f100392bf946b70a12ee/autoins/claims.py#L444-L462
[pop_init_veh]: https://github.com/subwaymatch/lakefront-auto-insurance-dataset/blob/c0b0cf4e5a7bd74d9e55f100392bf946b70a12ee/autoins/population.py#L378-L379
[pop_draw_my]: https://github.com/subwaymatch/lakefront-auto-insurance-dataset/blob/c0b0cf4e5a7bd74d9e55f100392bf946b70a12ee/autoins/population.py#L1012-L1015
[clm_nom]: https://github.com/subwaymatch/lakefront-auto-insurance-dataset/blob/c0b0cf4e5a7bd74d9e55f100392bf946b70a12ee/autoins/claims.py#L58
[clm_nom_amt]: https://github.com/subwaymatch/lakefront-auto-insurance-dataset/blob/c0b0cf4e5a7bd74d9e55f100392bf946b70a12ee/autoins/claims.py#L559
[clm_den_est]: https://github.com/subwaymatch/lakefront-auto-insurance-dataset/blob/c0b0cf4e5a7bd74d9e55f100392bf946b70a12ee/autoins/claims.py#L614
[clm_floor]: https://github.com/subwaymatch/lakefront-auto-insurance-dataset/blob/c0b0cf4e5a7bd74d9e55f100392bf946b70a12ee/autoins/claims.py#L685
[clm_open_lag]: https://github.com/subwaymatch/lakefront-auto-insurance-dataset/blob/c0b0cf4e5a7bd74d9e55f100392bf946b70a12ee/autoins/claims.py#L39
[tbl_uim_off]: https://github.com/subwaymatch/lakefront-auto-insurance-dataset/blob/c0b0cf4e5a7bd74d9e55f100392bf946b70a12ee/autoins/tables.py#L357
[clm_dr]: https://github.com/subwaymatch/lakefront-auto-insurance-dataset/blob/c0b0cf4e5a7bd74d9e55f100392bf946b70a12ee/autoins/claims.py#L98
[res_incurred]: https://github.com/subwaymatch/lakefront-auto-insurance-dataset/blob/c0b0cf4e5a7bd74d9e55f100392bf946b70a12ee/autoins/reserving.py#L315
[sim_buyouts]: https://github.com/subwaymatch/lakefront-auto-insurance-dataset/blob/c0b0cf4e5a7bd74d9e55f100392bf946b70a12ee/autoins/simulate.py#L2173-L2197
[sim_loan_payoff]: https://github.com/subwaymatch/lakefront-auto-insurance-dataset/blob/c0b0cf4e5a7bd74d9e55f100392bf946b70a12ee/autoins/simulate.py#L2669
[quotes_drv]: https://github.com/subwaymatch/lakefront-auto-insurance-dataset/blob/c0b0cf4e5a7bd74d9e55f100392bf946b70a12ee/autoins/quotes.py#L492-L511
[dict_quote]: https://github.com/subwaymatch/lakefront-auto-insurance-dataset/blob/c0b0cf4e5a7bd74d9e55f100392bf946b70a12ee/site/dictionary/policies.toml#L97-L98
[pay_born]: https://github.com/subwaymatch/lakefront-auto-insurance-dataset/blob/c0b0cf4e5a7bd74d9e55f100392bf946b70a12ee/autoins/payments.py#L542
[cf_dob]: https://github.com/subwaymatch/lakefront-auto-insurance-dataset/blob/c0b0cf4e5a7bd74d9e55f100392bf946b70a12ee/autoins/claim_files.py#L234-L239
[sim_ren_rev]: https://github.com/subwaymatch/lakefront-auto-insurance-dataset/blob/c0b0cf4e5a7bd74d9e55f100392bf946b70a12ee/autoins/simulate.py#L2802-L2847
[sim_nr_dec]: https://github.com/subwaymatch/lakefront-auto-insurance-dataset/blob/c0b0cf4e5a7bd74d9e55f100392bf946b70a12ee/autoins/simulate.py#L1896
[sim_eval]: https://github.com/subwaymatch/lakefront-auto-insurance-dataset/blob/c0b0cf4e5a7bd74d9e55f100392bf946b70a12ee/autoins/simulate.py#L423
[sim_ren_chg]: https://github.com/subwaymatch/lakefront-auto-insurance-dataset/blob/c0b0cf4e5a7bd74d9e55f100392bf946b70a12ee/autoins/simulate.py#L508-L510
[sim_gap_ded]: https://github.com/subwaymatch/lakefront-auto-insurance-dataset/blob/c0b0cf4e5a7bd74d9e55f100392bf946b70a12ee/autoins/simulate.py#L2669-L2694
[sim_changed]: https://github.com/subwaymatch/lakefront-auto-insurance-dataset/blob/c0b0cf4e5a7bd74d9e55f100392bf946b70a12ee/autoins/simulate.py#L2893-L2905
[tele_drop]: https://github.com/subwaymatch/lakefront-auto-insurance-dataset/blob/c0b0cf4e5a7bd74d9e55f100392bf946b70a12ee/autoins/telematics.py#L167
[sim_tele_leave]: https://github.com/subwaymatch/lakefront-auto-insurance-dataset/blob/c0b0cf4e5a7bd74d9e55f100392bf946b70a12ee/autoins/simulate.py#L1576-L1583
[sim_tele_score]: https://github.com/subwaymatch/lakefront-auto-insurance-dataset/blob/c0b0cf4e5a7bd74d9e55f100392bf946b70a12ee/autoins/simulate.py#L1517-L1539
[dict_tele]: https://github.com/subwaymatch/lakefront-auto-insurance-dataset/blob/c0b0cf4e5a7bd74d9e55f100392bf946b70a12ee/site/dictionary/policies.toml#L213-L214
[clm_sort]: https://github.com/subwaymatch/lakefront-auto-insurance-dataset/blob/c0b0cf4e5a7bd74d9e55f100392bf946b70a12ee/autoins/claims.py#L1093-L1094
[id_claim]: https://github.com/subwaymatch/lakefront-auto-insurance-dataset/blob/c0b0cf4e5a7bd74d9e55f100392bf946b70a12ee/autoins/identifiers.py#L285-L288
[clm_feat_sort]: https://github.com/subwaymatch/lakefront-auto-insurance-dataset/blob/c0b0cf4e5a7bd74d9e55f100392bf946b70a12ee/autoins/claims.py#L1098-L1101
[id_feat]: https://github.com/subwaymatch/lakefront-auto-insurance-dataset/blob/c0b0cf4e5a7bd74d9e55f100392bf946b70a12ee/autoins/identifiers.py#L293
[id_term]: https://github.com/subwaymatch/lakefront-auto-insurance-dataset/blob/c0b0cf4e5a7bd74d9e55f100392bf946b70a12ee/autoins/identifiers.py#L263
[cf_siu]: https://github.com/subwaymatch/lakefront-auto-insurance-dataset/blob/c0b0cf4e5a7bd74d9e55f100392bf946b70a12ee/autoins/claim_files.py#L493-L509
[test_siu_stays]: https://github.com/subwaymatch/lakefront-auto-insurance-dataset/blob/c0b0cf4e5a7bd74d9e55f100392bf946b70a12ee/tests/test_claim_files.py#L259
[sim_5yr]: https://github.com/subwaymatch/lakefront-auto-insurance-dataset/blob/c0b0cf4e5a7bd74d9e55f100392bf946b70a12ee/autoins/simulate.py#L1710
[pay_uncl]: https://github.com/subwaymatch/lakefront-auto-insurance-dataset/blob/c0b0cf4e5a7bd74d9e55f100392bf946b70a12ee/autoins/payments.py#L638
[reins_xol]: https://github.com/subwaymatch/lakefront-auto-insurance-dataset/blob/c0b0cf4e5a7bd74d9e55f100392bf946b70a12ee/autoins/reinsurance.py#L171-L182
[clm_val_days]: https://github.com/subwaymatch/lakefront-auto-insurance-dataset/blob/c0b0cf4e5a7bd74d9e55f100392bf946b70a12ee/autoins/claims.py#L213
[pay_tl_days]: https://github.com/subwaymatch/lakefront-auto-insurance-dataset/blob/c0b0cf4e5a7bd74d9e55f100392bf946b70a12ee/autoins/payments.py#L57
[tbl_veh_tl]: https://github.com/subwaymatch/lakefront-auto-insurance-dataset/blob/c0b0cf4e5a7bd74d9e55f100392bf946b70a12ee/autoins/tables.py#L259-L263
[tbl_ors]: https://github.com/subwaymatch/lakefront-auto-insurance-dataset/blob/c0b0cf4e5a7bd74d9e55f100392bf946b70a12ee/autoins/tables.py#L360
[readme_val]: https://github.com/subwaymatch/lakefront-auto-insurance-dataset/blob/c0b0cf4e5a7bd74d9e55f100392bf946b70a12ee/README.md#L1401-L1403
[readme_val_ok]: https://github.com/subwaymatch/lakefront-auto-insurance-dataset/blob/c0b0cf4e5a7bd74d9e55f100392bf946b70a12ee/README.md#L338
[readme_plate]: https://github.com/subwaymatch/lakefront-auto-insurance-dataset/blob/c0b0cf4e5a7bd74d9e55f100392bf946b70a12ee/README.md#L1515-L1516
[readme_plate_ok]: https://github.com/subwaymatch/lakefront-auto-insurance-dataset/blob/c0b0cf4e5a7bd74d9e55f100392bf946b70a12ee/README.md#L426
[lim_child]: https://github.com/subwaymatch/lakefront-auto-insurance-dataset/blob/c0b0cf4e5a7bd74d9e55f100392bf946b70a12ee/docs/limitations.md#L204-L205
