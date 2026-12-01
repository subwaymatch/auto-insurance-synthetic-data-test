# Chicago auto insurance dataset realism audit

**Coding-agent handoff · December 1, 2026 · Unreleased (post-v1.1.14, PR #23) · commit `4b59d7f455b31cf2550295a79861b36ba61da204`**

PR #23 is a major expansion and fixes every issue raised in the `v1.1.14` audit: all seven findings and four small items are resolved, 23 previously documented limitations are now modeled across nine new tables (43 operational and nine answer-key tables), both seeds reproduce byte for byte against the changelog hashes, and all 322 validator checks and 221 unit tests pass. However, layering company-tier migrations onto the new general ledger, IBNR and reinsurance modules introduced **one High finding**: those downstream modules and `policy.policy_number` still read `policy.company_id` (the *latest* term's company) instead of `policy_term.company_id`, retroactively moving \$22m of written premium and \$27m of claim payments across legal entities, driving Prairie Path Casualty insolvent (-\$3.55m surplus, -\$0.95m cash, zero 2025–2026 investment income) and dumping ~\$2.0m (38%) of wrongful Standard/Preferred recoveries onto its Quota Share reinsurer. Beyond that, this audit documents **seven Medium findings** (payment-plan switch ordering, reinstatement billing and lapse-window leaks, total-loss `Tax and Fees` reserve foresight, renewal-review driver hindsight, `policy.insurance_score` refresh leakage, excluded-driver crash handling, and quote decline/competitor-price seams), **four Lower findings**, and a concise list of **small items and documentation drift**. [Audited source][src] · [Previous audit][prior] · [PR #23 changelog][changelog]

## Contents

1. [What the latest fixes achieved](#what-the-latest-fixes-achieved)
2. [Where the book resembles real data](#where-the-book-resembles-real-data)
3. Findings
   - [1 · High · Ledger, IBNR, reinsurance and policy numbers use the policy's latest company instead of each term's company](#1--high--ledger-ibnr-reinsurance-and-policy-numbers-use-the-policys-latest-company-instead-of-each-terms-company)
   - [2 · Medium · Renewal non-payment cancellations and reinstatements are drawn from the expiring payment plan before renewal plan switches](#2--medium--renewal-non-payment-cancellations-and-reinstatements-are-drawn-from-the-expiring-payment-plan-before-renewal-plan-switches)
   - [3 · Medium · Reinstated policies disable late fees and EFT returns for the rest of the term, process claims and endorsements during the canceled window, and drop out of catastrophe subject premium](#3--medium--reinstated-policies-disable-late-fees-and-eft-returns-for-the-rest-of-the-term-process-claims-and-endorsements-during-the-canceled-window-and-drop-out-of-catastrophe-subject-premium)
   - [4 · Medium · Total-loss `Tax and Fees` reserves and open status leak perfect foresight of future vehicle replacements](#4--medium--total-loss-tax-and-fees-reserves-and-open-status-leak-perfect-foresight-of-future-vehicle-replacements)
   - [5 · Medium · Renewal company-tier review uses end-of-term active drivers, leaking future driver deaths, removals and additions onto `offer_date`](#5--medium--renewal-company-tier-review-uses-end-of-term-active-drivers-leaking-future-driver-deaths-removals-and-additions-onto-offer_date)
   - [6 · Medium · `policy.insurance_score` leaks unaccepted, canceled, non-renewed and pending renewal score refreshes](#6--medium--policyinsurance_score-leaks-unaccepted-canceled-non-renewed-and-pending-renewal-score-refreshes)
   - [7 · Medium · Excluded-driver crashes omit `insured_fault_pct`, hold full bodily injury reserves for months or years despite immediate denial, and have driver-record and SIU seams](#7--medium--excluded-driver-crashes-omit-insured_fault_pct-hold-full-bodily-injury-reserves-for-months-or-years-despite-immediate-denial-and-have-driver-record-and-siu-seams)
   - [8 · Medium · Quote declines are drawn solely from `Not Taken` quotes and quote revisions scale `competitor_annual_premium` in lockstep with Lakefront's own changes](#8--medium--quote-declines-are-drawn-solely-from-not-taken-quotes-and-quote-revisions-scale-competitor_annual_premium-in-lockstep-with-lakefronts-own-changes)
   - [9 · Lower · Single-vehicle crashes with property damage liability create human claimants and pay body shops and other insurers](#9--lower--single-vehicle-crashes-with-property-damage-liability-create-human-claimants-and-pay-body-shops-and-other-insurers)
   - [10 · Lower · Same person's `MED` and `UM` features carry contradictory `injury_type` and ICD-10-CM `diagnosis_code` values](#10--lower--same-persons-med-and-um-features-carry-contradictory-injury_type-and-icd-10-cm-diagnosis_code-values)
   - [11 · Lower · Stale-check voids, reissues and unclaimed-property remittances generate quota share reinsurance recoveries years after claim close](#11--lower--stale-check-voids-reissues-and-unclaimed-property-remittances-generate-quota-share-reinsurance-recoveries-years-after-claim-close)
   - [12 · Lower · Vehicle ACV and loan sizing apply condition and mileage multipliers outside `NEW_VALUE_CAP`, inflating tail values to 1.71× MSRP and loans to 2.05× MSRP](#12--lower--vehicle-acv-and-loan-sizing-apply-condition-and-mileage-multipliers-outside-new_value_cap-inflating-tail-values-to-171-msrp-and-loans-to-205-msrp)
   - [13 · Small items and documentation drift](#13--small-items-and-documentation-drift)
4. [Reproduction](#reproduction)

---

## What the latest fixes achieved

`main` points to `4b59d7f455b31cf2550295a79861b36ba61da204` (merged PR #23, listed as `Unreleased` in `CHANGELOG.md`). With Python `3.12.16`, NumPy `2.5.3` and pandas `3.0.5` (`requirements.txt`), I generated two full five-year books (January 1, 2022 to December 31, 2026) and built 52-table SQLite databases (43 operational plus nine answer-key tables) for each. All 43 operational CSVs of the default run match `samples/synthetic/` byte for byte (`0 / 43` differing files), and both content hashes match `docs/review_response.md` exactly. The full unit test suite ran 222 tests across six files (`test_generator.py` plus the five new feature test suites): 221 passed and one was skipped (needs `pyarrow`).

| Measure | Default seed `20250101` | Seed `101` |
|---|---:|---:|
| Policies / policy terms | 43,368 / 196,615 | 43,368 / 196,910 |
| Content hash | `1fbc42682560c17c` | `fe8947e323fbe4d8` |
| Earned car-years | 175,521 | 176,103 |
| Earned premium | \$217.90m | \$217.55m |
| Claims (of which `ROADSIDE`) / coverage features | 30,310 (6,837) / 48,512 | 30,026 (6,918) / 47,461 |
| Net incurred loss ratio, excluding LAE | 74.3% | 71.0% |
| Policies lost per year: terms with a claim / without | 27.6% / 16.9% | 27.8% / 16.8% |
| Repository validator (`validate.py`) | 322 / 322 passed | 322 / 322 passed |

I reran all seven `v1.1.14` audit checks and its fixed small items on both books:

| `v1.1.14` finding | Default (was → now) | Seed `101` (was → now) |
|---|---|---|
| 1 · Destroyed car removed before `claim.report_date` | 278 / 1,890 → 0 / 2,050 | 319 / 1,917 → 0 / 1,954 |
| 2 · Annual mileage (reported mean / true car-year mean) | 6,098 / 6,599 → 8,963 / 9,688 | 6,111 / 6,611 → 8,958 / 9,675 |
| 3 · Total-loss Illinois sales tax and title fees (`Tax and Fees`) | 0 → 2,232 (\$1.98m, avg \$886) | 0 → 2,115 (\$1.87m, avg \$884) |
| 4 · Bills / refund checks under \$5 (`waived_premium`) | 1,229 / 1,077 → 0 / 0 (3,424 waived) | 1,293 / 1,144 → 0 / 0 (3,706 waived) |
| 5 · `Partial Payment` numbered after `Final Payment` / same-day payee pairs | 527 / 456 → 0 / 0 | 525 / 412 → 0 / 0 |
| 6 · Stale checks ≥ \$250 uncashed > 1 yr / remitted to IL State Treasurer | 34 (\$193k) / 0 → 0 / 4 (\$484) | 26 (\$146k) / 0 → 0 / 8 |
| 7 · Drivers aged 25+ licensed before 17 / at 21+ | 61.1% / 1.8% → 31.8% / 19.7% | 60.7% / 1.6% → 31.8% / 19.5% |
| Small items: loss payments < \$10, coll deductible ≥ value, no reserve row | 28, 105, 2 → 0, 0, 0 | 19, 131, 1 → 0, 0, 0 |

All seven `v1.1.14` findings are verified closed. Two of those fixes — `Tax and Fees` on total losses (Finding 4) and stale-check unclaimed-property remittances (Finding 11) — introduced small secondary artifacts documented below.

---

## Where the book resembles real data

Rerunning `scripts/compare_real_data.py` and `scripts/reserve_diagnostics.py` on the default seed, together with SQL sweeps across all 52 tables on both seeds, confirms strong fundamentals across most of the new PR #23 surface:

- **Risk relationships and tail shape.** Urban claim frequency is 1.11× the book mean (1.14× real); drivers licensed under five years run at 1.26× frequency and 1.67× loss cost (1.37× / 2.59× real). Premium ranks held-out claim cost with a Gini of 0.237 (0.235 real), against 0.343 for true expected loss. Adding roadside claims, comparative fault, `Tax and Fees`, `UMPD` and `GAP` pushed the top 1% cost share of claim-years from 15.6% in `v1.1.14` to 19.6% (23.8% real).
- **Illinois and national benchmarks.** Average 2022–2024 premiums per insured car-year track NAIC Illinois figures cleanly on both seeds: liability 1.05× / 1.04×, collision 0.88× / 0.88×, comprehensive 0.93× / 0.92×. Like-for-like Triple-I/ISO paid frequencies (default / seed 101) sit modestly above the national table as expected for Chicago (BI 1.19× / 1.09×, PD 1.18× / 1.08×, COLL 1.34× / 1.27×, COMP 1.19× / 1.23×) with severities centered right on national levels (0.93× to 1.06×).
- **Case reserve behavior.** `scripts/reserve_diagnostics.py` shows realistic reserve uncertainty and maturation: BI later-paid-to-reserve runs 1.41 at 0–3 months (19% within 2×) tightening to 1.08 past two years (98% within 2×), with reserve reviews moving both up and down (53%–56% up on BI, 46%–50% up on PD, 60%–64% up on COLL).
- **PR #23 additions that check out cleanly.** Across both seeds I verified: zero invalid ICD-10-CM codes across all 90 codes in `claim_files.py` (every code including `S06.2X7A`, `S06.5X7A`, `S12.9XXA`, `T07.XXXA`, `S36.116A`, `S25.00XA`, `S32.89XA` is a real billable ICD-10-CM code); valid Illinois statutory mechanics for comparative negligence (`735 ILCS 5/2-1116`), pro rata deductible reimbursement (`215 ILCS 5/143b`), UIM above `25/50` (`215 ILCS 5/143a-2(4)`), and unclaimed property (`765 ILCS 1026`); clean `claim_assignment` and `claim_status_history` chains (`0` adjuster mismatches, `0` payments after close); clean `policy_producer_history` transfers (`0` transfers on or after cancellation); clean `waived_premium` accounting (`0` bills or refunds under \$5, `0` written-off invoices with unbooked fees, `0` invoices issued after `due_date`); clean `ROADSIDE` claims (`0` outside Express Desk, `0` police reports); clean `insured_vehicle` plate uniqueness, lienholder linkage (`0` owned cars with lienholders, `0` financed cars without), and odometer-age monotonicity (`r = 0.88`); and zero unreported total losses leaking mid-loan ownership changes.

---

## 1 · High · Ledger, IBNR, reinsurance and policy numbers use the policy's latest company instead of each term's company

PR #23 introduced renewal company-tier migrations (`policy_term.company_id`, moving 3.1% of renewals between Lakefront Preferred `1`, Lakefront Mutual `2` and Prairie Path Casualty `3`) while keeping `policy.company_id` as the policy's *latest* term's company. Four downstream modules were not updated to read `policy_term.company_id` and still map every historical transaction, opening balance, claim payment, case reserve, IBNR estimate and reinsurance cession through `policy.company_id`:

- [`autoins/ledger.py`][f1_ledger]: maps `premium_transaction`, `billing_receipt`, written-off invoices, `claim_payment`, `claim_reserve_transaction` and `2021-12-31` opening balances through `pol.company_id`.
- [`autoins/reserving.py`][f1_reserving]: `company_index(T, policy_id)` feeds all earned premium and reported incurred into `ibnr_estimate`.
- [`autoins/reinsurance.py`][f1_reins]: uses `reserving.company_index(T, ...)` for `earned_by_month`, `in_force_premium`, `reinsurance_cession`, `reinsurance_recovery` (Quota Share and Catastrophe XOL), and ceded reserves.
- [`autoins/identifiers.py`][f1_ident]: embeds `pol.company_id` (latest company) into `policy.policy_number` instead of the inception term's company, contradicting [`policies.toml`][dict_pt_co] ("The policy keeps its number").
- [`validate.py`][f1_val]: maps claims and transactions by `policy.company_id` in its ledger, IBNR and reinsurance checks, masking the defect.

Because renewal migrations are **strongly directional on loss experience** — at-fault claims downgrade policies (`1 → 2 → 3`), while claim-free renewals upgrade them (`3 → 2 → 1`) — retroactive attribution creates severe anti-selection across the three legal entities:

| Measure (rows where `policy_term.company_id != policy.company_id`) | Default | Seed `101` |
|---|---:|---:|
| Policies that changed company / mismatched historical `policy_term` rows | 4,205 / 17,031 | 4,093 / 16,473 |
| Mismatched `premium_transaction` rows / net WP / abs WP | 23,778 / \$20.86m / \$22.02m | 22,812 / \$20.38m / \$21.46m |
| Mismatched commission (`premium_transaction.commission_amount`) | \$1,516,473 | \$1,505,308 |
| Opening-book (`< 2022-01-01`) terms misattributed / WP | 2,584 / \$2.79m | 2,490 / \$2.73m |
| Mismatched claims (catastrophe claims) / payment rows / net paid | 3,326 (104) / 9,448 / \$26.73m | 3,122 (99) / 8,705 / \$23.66m |
| Non-PPC claims wrongly ceded to `QS-*` / recovery rows / wrongful recoveries | 597 / 2,253 / **\$2,008,191** | 666 / 2,354 / **\$1,868,210** |
| Share of all Quota Share recoveries from non-PPC policies | **37.9%** (of \$5.29m) | **36.6%** (of \$5.10m) |
| True PPC (`>= 2022`) claims retroactively *un-ceded* / paid / missing QS recoveries | 159 / \$687,757 / ~\$171,939 | 138 / \$490,381 / ~\$122,595 |
| `2026-12-31` open case reserves misattributed / non-PPC wrongly ceded to QS | \$2.65m / \$760,950 (25% = \$190k) | \$2.15m / \$271,250 (25% = \$68k) |
| `policy.policy_number` company code contradicting first `policy_term.company_id` | 3,812 | 3,801 |

**Financial statement and reserving damage.** Prairie Path Casualty (`company_id = 3`) absorbs 597 / 666 large Standard/Preferred crash claims (\$8.03m / \$7.47m paid) that triggered downgrades, driving it **technically insolvent** in `gl_journal` while Lakefront Preferred (`company_id = 1`) is survivorship-scrubbed to implausibly low 2024–2025 loss ratios that suddenly double in 2026 (before 2026 claimants have had renewals in which to be downgraded):

| Company · Measure (Default seed `20250101`) | True `policy_term.company_id` | Published GL / `policy.company_id` | Distortion |
|---|---:|---:|---:|
| **Co. 1 (Lakefront Preferred)** AY 2022 / 2023 / 2024 / 2025 / 2026 Direct LR | 86.0% / 84.8% / 71.0% / 74.3% / 84.1% | 66.0% / 59.2% / **43.3% / 37.5%** / 74.8% | -20 to -37 pts (2022–25) |
| Co. 1 · 5-yr Paid Loss / WP · `2026-12` Cape Cod `a_priori` (Inj / PD) | 68.6% · — | 49.3% · **0.529 / 0.458** | Under-reserved IBNR |
| Co. 1 · Ending Cash / Surplus (`2026-12-31`) | — | \$32.86m / \$24.28m | Artificially bloated |
| **Co. 2 (Lakefront Mutual)** AY 2022 / 2023 / 2024 / 2025 / 2026 Direct LR | 89.1% / 80.1% / 66.0% / 67.5% / 65.2% | 94.9% / 90.2% / 76.9% / 81.8% / 68.8% | +4 to +14 pts |
| Co. 2 · Ending Cash / Surplus (`2026-12-31`) | — | \$19.17m / \$2.86m | Squeezed to 9.5% of EP |
| **Co. 3 (Prairie Path Casualty)** AY 2022 / 2023 / 2024 / 2025 / 2026 Direct LR | 83.4% / 80.3% / 67.8% / 62.9% / 61.2% | **129.0% / 116.4% / 104.0% / 104.9%** / 69.4% | **+36 to +46 pts** (2022–25) |
| Co. 3 · 5-yr Paid Loss / WP · `2026-12` Cape Cod `a_priori` (Inj / PD) | 59.3% · — | 87.1% · **0.966 / 0.825** | Inflated IBNR & QS ceded |
| Co. 3 · Ending Cash / Surplus (`2026-12-31`) · 2025–2026 Inv. Income | — | **-\$946,728 / -\$3,546,014** · **\$0 / \$0** | **Insolvent; negative cash** |

Seed `101` shows the exact same collapse: Prairie Path Casualty ends at **-\$2,453,742 surplus** (GL Direct AY LRs **134.0% / 108.4% / 90.6% / 81.4% / 79.6%** vs true **89.3% / 72.9% / 64.4% / 60.6% / 71.3%**; 5-yr paid/WP **79.8% vs 56.1%**), while Lakefront Preferred drops to **42.0% / 47.2%** in 2024–2025 (Cape Cod `a_priori` **0.517** Injury / **0.433** PD) and ends at **\$25.70m surplus**. Catastrophe XOL net paid is also perturbed because Quota Share cessions shift across `CAT-2023-01` (43 / 35 mismatched claims; net paid shifted by \$2,406 on default, -\$963 on seed 101) and `CAT-2026-03` (8 / 5 mismatched claims).

*Default traces:*
- **Wrongful Quota Share recovery (`policy_id = 331973`, `policy_number = 0693917-PPC-87`).** Term 1 (`policy_term_id = 2353811`, effective `2025-06-24`) was written in **Lakefront Preferred (`company_id = 1`)**. On `2025-08-14`, crash `25-0024431` incurred a \$150,000 BI payment (`payment_id = 667451`). After later downgrades placed the policy in Prairie Path Casualty (`company_id = 3`), the ledger booked Term 1's \$150,000 claim to PPC, `identifiers.py` stamped `-PPC-` onto its inception policy number, and `reinsurance.py` billed `QS-2025` for **\$37,500** (`recovery_id = 5928`). Similarly, Lakefront Mutual (`company_id = 2`) Term 5 claim `23-0022591` (`policy_id = 237864`, \$137,500) wrongfully billed `QS-2023` for **\$34,375** (`recovery_id = 3478`).
- **Missing Quota Share recovery (`policy_id = 158442`, `policy_number = 0470643-LFM-90`).** Term 6 (`policy_term_id = 1725091`) was written in **Prairie Path Casualty (`company_id = 3`)** and suffered crash `22-0025056` (`2022-08-24`, `payment_id = 494812`, **\$100,000**). Because the household later upgraded to Lakefront Mutual (`company_id = 2`), PPC lost both the claim and its **\$25,000** `QS-2022` recovery.

**Why it matters.** Any student or auditor building statutory financial statements by company, performing Cape Cod reserving by company, auditing Quota Share bordereaux, or studying tier profitability will obtain inverted, insolvent results that directly contradict `policy_term.company_id`.

**Fix and acceptance.**
1. Add a helper `term_company_index(T, policy_term_id)` in `autoins/reserving.py` reading `policy_term.company_id`, and use it everywhere in `ledger.py`, `reserving.py`, and `reinsurance.py`:
   - `premium_transaction`, `exposure` / `coverage_shares`, `earned_by_month`, `in_force_premium`: map by `policy_term_id`.
   - `billing_invoice` write-offs and `billing_receipt` cash/refunds: map through `billing_invoice.policy_term_id` (and on `Refund` receipts, `billing_receipt.policy_term_id` — every receipt already carries `policy_term_id`).
   - `claim`, `claim_payment`, `claim_reserve_transaction`: map through `claim.policy_term_id`.
   - Opening balances (`2021-12-31`): map opening terms and claims by their `policy_term.company_id`.
2. In `autoins/identifiers.py` L249, use `first.company_id.reindex(pol.policy_id)` (the inception term's company, or the first term in the extract) so `policy_number` keeps its original company code as documented in `policies.toml` L45.
3. Update `validate.py` (ledger, IBNR, reinsurance, and policy-number checks) to verify attribution by `policy_term.company_id` (and inception company for `policy_number`).
4. Acceptance: `0` Quota Share recoveries from terms with `policy_term.company_id != 3`; `0` PPC (`>= 2022`) claim payments missing Quota Share recoveries; `gl_journal` written premium and paid losses per company tie to `policy_term.company_id` to the cent; all three companies remain solvent with positive ending cash and surplus in both seeds; `policy_number` matches each policy's first `policy_term.company_id` (or note explicitly if pre-2022 inception company differs).

---

## 2 · Medium · Renewal non-payment cancellations and reinstatements are drawn from the expiring payment plan before renewal plan switches

In [`autoins/simulate.py`][f2_code] (`run`, lines 409–460), non-payment cancellations (`p_nonpay`), missed installments (`_missed_installment`), and reinstatements are drawn using `p["pay_plan"][P]` *before* `_account_changes` (line 460) switches ~2.4% of renewing policies to a new payment plan for the upcoming term.

| Plan transition (expiring → renewal) | Default terms | Default nonpay (total*) / % | Default `Insured Request` / % | Seed `101` terms | Seed `101` nonpay (total*) / % | Seed `101` `Insured Request` / % |
|---|---:|---:|---:|---:|---:|---:|
| `Monthly Bill` → `Monthly Bill` | 27,776 | 1,527 / 5.50% | 650 / 2.34% | 27,949 | 1,552 / 5.55% | 655 / 2.34% |
| `Monthly Bill` → `Monthly EFT` | 893 | **56 / 6.27%** | 24 / 2.69% | 953 | **59 / 6.19%** | 19 / 1.99% |
| `Monthly Bill` → `Paid in Full` | 524 | 0 / 0.00% | **35 / 6.68%** | 543 | 0 / 0.00% | **37 / 6.81%** |
| `Monthly EFT` → `Monthly Bill` | 315 | **6 / 1.90%** | 4 / 1.27% | 341 | **5 / 1.47%** | 7 / 2.05% |
| `Monthly EFT` → `Monthly EFT` | 50,322 | 663 / 1.32% | 1,089 / 2.16% | 50,240 | 738 / 1.47% | 1,043 / 2.08% |
| `Monthly EFT` → `Paid in Full` | 891 | 0 / 0.00% | **33 / 3.70%** | 873 | 0 / 0.00% | **29 / 3.32%** |
| `Paid in Full` → `Monthly Bill` | 462 | **0 / 0.00%** | 7 / 1.52% | 410 | **0 / 0.00%** | 7 / 1.71% |
| `Paid in Full` → `Monthly EFT` | 600 | **0 / 0.00%** | 11 / 1.83% | 608 | **0 / 0.00%** | 17 / 2.80% |
| `Paid in Full` → `Paid in Full` | 71,464 | 0 / 0.00% | 1,245 / 1.74% | 71,625 | 0 / 0.00% | 1,288 / 1.80% |

*\*Includes both permanent non-payment cancellations and reinstated non-payment cancellations booked in `premium_transaction`.*

Four concrete distortions result:
1. **Zero non-payment cancellations after switching off Paid in Full:** `0 / 1,062` (default) and `0 / 1,018` (seed `101`) policies switching from `Paid in Full` to `Monthly Bill` or `Monthly EFT` ever miss an installment or reinstate, whereas ~32 nonpay cancellations would be expected.
2. **Tripled `Insured Request` rate after switching to Paid in Full:** Policies switching `Monthly Bill → Paid in Full` had a monthly non-payment cancellation scheduled before the plan changed; when `billing.without_a_bill_to_miss` finds no monthly bill on the `Paid in Full` term, [`autoins/tables.py`][f2_tables] L144–148 silently relabels that scheduled nonpay cancellation as `Insured Request`, tripling the `Insured Request` cancellation rate to **6.68% / 6.81%** (and doubling `Monthly EFT → Paid in Full` to **3.70% / 3.32%**) vs **1.74% / 1.80%** on continuing `Paid in Full` terms.
3. **4–5× inverted nonpay rates on Monthly switches:** `Monthly Bill → Monthly EFT` cancels for non-payment at **6.27% / 6.19%** (nearly 5× the `Monthly EFT` rate of 1.32% / 1.47%), while `Monthly EFT → Monthly Bill` cancels at only **1.90% / 1.47%** (3× below the `Monthly Bill` rate of 5.50% / 5.55%).

*Default trace:* `policy_term_id = 1784640` (`policy_id = 216310`) switched from `Monthly Bill` to `Paid in Full` on `2022-01-28`, paid its full-term bill, and then canceled 52 days later (`2022-03-21`) as `Insured Request` (returning \$725.64) solely because a non-payment cancellation was drawn from the old `Monthly Bill` plan before `_account_changes` ran.

**Fix and acceptance.** Move `_account_changes` (or at least the payment-plan update) *before* the mid-term cancellation and `_missed_installment` block in `simulate.run` (keeping `voided` renewals excluded from customer-elected changes). Acceptance: in both seeds, `Paid in Full → Monthly Bill` and `Paid in Full → Monthly EFT` exhibit non-payment cancellation rates consistent with their *new* plan; `Monthly Bill → Paid in Full` and `Monthly EFT → Paid in Full` have `Insured Request` rates near the `Paid in Full` baseline (~1.8%–2.3%); and `Monthly Bill → Monthly EFT` vs `Monthly EFT → Monthly Bill` non-payment rates match their new plans rather than their old plans.

---

## 3 · Medium · Reinstated policies disable late fees and EFT returns for the rest of the term, process claims and endorsements during the canceled window, and drop out of catastrophe subject premium

PR #23 added non-payment reinstatements (1,085 terms in both seeds). Four distinct seams appeared across billing, simulation and reinsurance:

| Measure (reinstated terms) | Default | Seed `101` |
|---|---:|---:|
| Post-reinstatement installments paid > 5 days after `due_date` with `late_fee = $0.00` | **480 / 480 (100.0%)** | **525 / 525 (100.0%)** |
| Non-reinstated installments paid > 5 days after `due_date` with `late_fee = $0.00` | 0 / 20,767 (0.0%) | 0 / 21,031 (0.0%) |
| Post-reinstatement `Returned Payment` EFT receipts | 0 | 0 |
| Claims reported during `[lapse_date, reinstate_date)` (losses occurring during window) | 9 (8) | 6 (3) |
| Claim payments issued during `[lapse_date, reinstate_date)` | 19 | 19 |
| Endorsements effective on the reinstated term during `[lapse_date, reinstate_date)` | 9 (15 rated policy-wide) | 12 (18 rated policy-wide) |
| Zero-dollar `Reinstatement` transactions (`written_premium = 0.00`) | 1 | 2 |
| Reinstated terms excluded from `XOL-2023..2026` `subject_premium` (per year-end) | 94–119 (\$279k–\$441k/yr) | 97–118 (\$239k–\$405k/yr) |

**Causes and traces.**
1. **Late fees and EFT returns permanently wiped out (`autoins/billing.py` L262–268).** [`billing.py`][f3_bill] sets `since = rein & ((~is_end & (inst - 1 >= miss)) | ...)`, then zeroes `fee2` via `np.where(since, 0, fee2)` and clears `returned &= ~since`. That zeroes late fees and suppresses EFT returns not just on bills held during the lapse, but on **every remaining installment of the term**! *Default trace:* `policy_term_id = 1713234` (`policy_id = 246158`) lapsed `2022-01-06` and reinstated `2022-01-10`; four months later, installment 11 (`invoice_id = 6319409`, due `2022-05-12`) was paid 19 days late on `2022-05-31` with `late_fee = $0.00`.
2. **Claims paid and endorsements processed while the policy stands canceled (`autoins/simulate.py` L443).** Clearing `cancelled &= ~reinstated` lets the simulation treat the policy as uninterrupted throughout `[lapse_date, reinstate_date)`, so claims are acknowledged, adjusted, and paid — and mid-term endorsements are keyed — during days when the policy's status on the books is `Canceled`. *Default traces:* `24-0035571` (glass claim reported `2024-11-11` and paid **\$1,945.51** while canceled `2024-11-10` to `2024-11-13`); `22-0010524` and `24-0002654` (`ROADSIDE` dispatched and paid \$100 while canceled); `22-0010628` (two payments totaling \$322.91 while canceled). *Seed `101` trace:* `26-0001989` reported `2026-01-15` and issued three payments totaling **\$12,408.80** while the policy stood canceled `2026-01-13` to `2026-01-27`! Nine / 12 endorsements on the reinstated term also take effect during the canceled window, and `1` / `2` `Reinstatement` rows carry `written_premium = $0.00` (e.g., `transaction_id = 2641204`, `policy_term_id = 1806428`, where a prior total loss left zero remaining unearned premium on the lapse date).
3. **Catastrophe treaty `in_force_premium` ignores reinstatements (`autoins/reinsurance.py` L116–122).** [`in_force_premium`][f3_reins] treats any term with a `Cancellation` booked by day `d` as permanently `gone`, ignoring any `Reinstatement` booked by `d`. Across the four year-ends `2022-12-31` through `2025-12-31`, this drops **111 / 94 / 103 / 119** live reinstated terms (**\$278.7k–\$440.8k/yr**) on default and **103 / 97 / 101 / 118** (**\$238.8k–\$405.3k/yr**) on seed `101` from `XOL-2023` through `XOL-2026` `subject_premium` (which scales catastrophe retention, limit, and company premium allocation).

**Fix and acceptance.**
1. In `billing.py` L262–268, apply the fee override and `returned` suppression only to `held` (invoices due on or before `back[it]`), leaving installments with `due_date > back[it]` subject to normal late fees and EFT returns.
2. Suppress or defer policy-system endorsements and claim payments/acknowledgments during `[lapse_date, reinstate_date)` (either hold claim report/payments until `reinstate_date`, or skip reinstatement when a loss or endorsement falls inside the lapse window — or at minimum hold payments and endorsements until `reinstate_date` and disallow reinstatement on zero-vehicle/zero-premium terms so `written_premium = 0.00` reinstatements cannot occur).
3. In `reinsurance.py` `in_force_premium`, exclude a term on day `d` only when its latest cancellation booked by `d` is *not* followed by a `Reinstatement` booked by `d`.
4. Acceptance: `0` post-reinstatement installments paid > 5 days late with `late_fee = 0`; `0` claim payments or endorsements processed in `[lapse_date, reinstate_date)`; `0` zero-dollar `Reinstatement` transactions; `in_force_premium` includes every reinstated term live on Dec 31.

---

## 4 · Medium · Total-loss `Tax and Fees` reserves and open status leak perfect foresight of future vehicle replacements

To implement `v1.1.14` Finding 3 (`Tax and Fees` reimbursement under 215 ILCS 5/154.9), [`autoins/claims.py`][f4_sched] checks `bought <= settle_day + 30` (the household's *future* replacement purchase date) and keeps `close_day >= tax_day`, and [`_reserve_history`][f4_res] prevents `Final Payment` from releasing the case reserve whenever a `Tax and Fees` payment will eventually occur.

The result is a 100% deterministic foresight leak at every evaluation date: on the day the ACV `Final Payment` is cut, the claims system already knows with perfect accuracy whether the customer will buy a replacement car weeks later.

| December total-loss settlements (`2022`–`2025`, not yet replaced by Dec 31, tax not yet paid by Dec 31) | Default | Seed `101` |
|---|---:|---:|
| Customers who *will* buy a replacement in January (paid `Tax and Fees` in Jan) | 25 | 23 |
| … of those, held a positive case loss reserve on Dec 31 | **25 / 25 (100.0%)** | **23 / 23 (100.0%)** |
| … of those, remained `Open` on Dec 31 | **25 / 25 (100.0%)** | **23 / 23 (100.0%)** |
| Customers who will *not* replace in time (never paid `Tax and Fees`) | 90 | 100 |
| … of those, held a positive case loss reserve on Dec 31 | **0 / 90 (0.0%)** | **0 / 100 (0.0%)** |
| … of those, remained `Open` on Dec 31 | 11 / 90 (12.2%) | 16 / 100 (16.0%) |
| `2026-12-31` non-reopened total losses still `Open` after `Final Payment` (will pay `Tax and Fees` in `claim_feature_truth`) | 38 (**35**) | 32 (**30**) |

*Default trace:* Collision total loss `22-0036722` (`claim_feature_id = 319350`) issued its `Final Payment` on `2022-12-19`. The insured did not buy a replacement vehicle until 16 days later (`2023-01-04`), and received `Tax and Fees` (\$1,351.64) on `2023-01-17`. Yet on `2022-12-31` — four days before the replacement existed — the feature was still `Open` and carried a \$250 loss reserve (`23-0036211` held the exact \$533.77 future tax amount on `2023-12-31`, six days before the `2024-01-06` purchase!). Every December settlement whose owner did *not* replace in January released its reserve to \$0 immediately on `Final Payment`.

**Why it matters.** This violates the repository's core "as known on the day" principle (`v1.1.2`, `v1.1.12`–`v1.1.14`): a reserving or claim-closure model trained on year-end snapshots can predict with 100% accuracy which total-loss customers will buy a car next month solely from whether `outstanding_reserve > 0` after `Final Payment`.

**Fix and acceptance.** Choose one of two clean real-world claim workflows (both eliminate foresight):
- **(a) Close at ACV settlement, reopen on proof of replacement (recommended).** Release the reserve and close the feature on `Final Payment` for *all* total losses. If the insured submits proof of replacement within 30 days, reopen the feature (`Reopened` in `claim_status_history`, reserve set for the submitted tax and fees on the proof date), pay `Tax and Fees`, and close again.
- **(b) Hold a uniform tax-and-fees reserve for 30 days on every cash-settled total loss.** Keep *every* non-retained total loss open with an estimated tax-and-fees reserve until either proof of replacement arrives (pay and close) or the 30-day statutory window expires (release reserve and close).

Acceptance: at every year-end (`2022-12-31` to `2025-12-31`), for cash-settled total losses whose replacement has not occurred by Dec 31, the share holding a positive reserve (and staying `Open`) does *not* depend on whether the customer later buys a car in January.

---

## 5 · Medium · Renewal company-tier review uses end-of-term active drivers, leaking future driver deaths, removals and additions onto `offer_date`

[`autoins/simulate.py`][f5_code] (`_renewal_review`, lines 2468–2479) runs after a term's mid-term events have been processed in memory, using `rate_day` (`offer_date`) to filter incidents (`sim.recs.as_of(..., rate_day)`), **but** filters the driver roster with `act = drv.active.to_numpy()` — the roster at the *end* of the expiring term rather than the drivers active on `offer_date`.

| Measure (renewal terms effective `>= 2022-01-01`) | Default | Seed `101` |
|---|---:|---:|
| Renewal terms with a rated driver added or removed between `offer_date` and `effective_date` | 889 | 942 |
| … of those, where the post-offer added/removed driver had known points on `offer_date` | 141 | 147 |
| **Upgraded** on `offer_date` despite an active driver on `offer_date` having known points (removed *after* `offer_date`) | **8** | **16** |
| **Downgraded** on `offer_date` because of a driver with points who did not join until *after* `offer_date` | **4** | **4** |

*Default traces:*
- **Upgrade anticipating a future death (`policy_id = 226086`, `policy_term_id = 2193440`).** On `offer_date = 2024-06-21`, rated driver `412582` was alive and on the policy with a known chargeable incident, disqualifying the policy from Lakefront Preferred (`pts == 0` required). Driver `412582` did not die until **27 days later (`2024-07-18`)**, yet `_renewal_review` upgraded the policy from `2 → 1` on `2024-06-21`. A second policy (`policy_id = 145226`, `offer_date = 2026-09-14`) similarly upgraded two days before driver `265827` died on `2026-09-16` (and six others upgraded before post-offer `Divorce` or `Moved Out` removals).
- **Downgrade anticipating a future driver addition (`policy_id = 177786`, `policy_term_id = 2081097`).** On `offer_date = 2023-10-12`, the policy had `insurance_score = 816` and zero points on its active drivers. Rated driver `543274` (with two known incidents) did not join the policy until **32 days later (`2023-11-13`)**, yet `_renewal_review` already downgraded the policy `1 → 2` on `2023-10-12`. All four default cases (`1904444`, `1949659`, `2081097`, `2327236`) and all four seed `101` cases (`1797979`, `1819937`, `2205427`, `2419027`) were below the downgrade point threshold on `offer_date`.

**Fix and acceptance.** In `simulate.py` L2470, replace `act = drv.active.to_numpy()` with the roster known active on `rate_day[d_pol]`: `(drv.added_day <= rate_day[d_pol]) & ((drv.removed_day < 0) | (drv.removed_day > rate_day[d_pol])) & drv.assigned`. Acceptance: `0` renewal upgrades where a rated driver active on `offer_date` violates the target tier's point cap, and `0` downgrades triggered solely by drivers added after `offer_date` (on both seeds).

---

## 6 · Medium · `policy.insurance_score` leaks unaccepted, canceled, non-renewed and pending renewal score refreshes

In `_renewal_review` (`simulate.py` L2465), a policy's credit-based `insurance_score` is refreshed on `offer_date` for ~28% of renewals and mutated in place on `st.p["insurance_score"]` before the customer decides whether to renew. When assembling `policy.csv`, [`autoins/tables.py`][f6_code] L182 correctly overrode `company_id` from `last` (the last `policy_term`, with the comment *"a move to another company decided for a renewal that was not taken never happened"*), and `payment_plan` only mutates after acceptance in `_account_changes` — **but** L188 still writes `policy.insurance_score` from `now("insurance_score")`, and [`validate.py`][f6_val] L2504 checks only `company_id` and `payment_plan`, omitting `insurance_score`.

| `policy_status` / last `renewal_offer.outcome` | Default (`policy.insurance_score != last_term.insurance_score`) | Seed `101` |
|---|---:|---:|
| `Non-Renewed` / `Insured Did Not Renew` | 3,764 | 3,679 |
| `In Force` / `Pending` (2027 renewal offers not yet effective) | 1,045 | 1,101 |
| `Canceled` / `Canceled Before Renewal` | 423 | 421 |
| `Non-Renewed` / `Company Non-Renewal` | 173 | 143 |
| **Total policies disagreeing with their last term** | **5,405 (12.5%)** | **5,344 (12.3%)** |

*Default traces:* `policy_id = 101348` (`0374790-LFP-03`, `Non-Renewed`) ended on `2023-06-18` after declining its renewal offer; its final `policy_term` was rated at `insurance_score = 807`, yet `policy.insurance_score` publishes `748` (from the rejected offer). `policy_id = 196924` (`0525109-LFP-89`, `In Force`) is currently on a term rated at `776`, yet `policy.insurance_score` already shows `829` from its `Pending` `2027-01-06` offer. Even 173 / 143 policies **non-renewed by the company** show a refreshed score that never took effect.

**Fix and acceptance.** In `autoins/tables.py` L188, read `policy.insurance_score` from `last.score` (the last `policy_term`'s `insurance_score`, matching `company_id` at L182), and add `insurance_score` to the `validate.py` L2504 check. Acceptance: `policy.insurance_score` matches the last `policy_term.insurance_score` on 100% of policies in both seeds (0 mismatches).

---

## 7 · Medium · Excluded-driver crashes omit `insured_fault_pct`, hold full bodily injury reserves for months or years despite immediate denial, and have driver-record and SIU seams

PR #23 added excluded household drivers (~2% of policies: 884 default, 859 seed `101`) and at-fault crashes driven by them (`denial_reason = 'Excluded Driver'`: 28 default, 31 seed `101`). Auditing these claims turned up four inconsistencies:

| Measure (`denial_reason = 'Excluded Driver'`) | Default | Seed `101` |
|---|---:|---:|
| Claims / claims with `insured_fault_pct IS NULL` | 28 / **28 (100%)** | 31 / **31 (100%)** |
| `BI` features / still `Open` at `2026-12-31` / attorney-represented | 8 / **1** / 3 | 12 / 0 / 1 |
| `BI` avg days open (closed only / all to valuation) / max days open | **235.3** (216.5) / **915** | **86.7** (86.7) / **176** |
| `BI` / `COLL` / `PD` avg peak loss reserve | **\$13,319** / \$5,040 / \$5,371 | **\$13,267** / \$4,661 / \$5,135 |
| `BI` case reserve still held at `2026-12-31` | **\$11,650** | \$0 |
| `Excluded Driver` claims referred to SIU | 0 | **1** (`24-0024287`) |
| Excluded `Other Adult` drivers with 0 major violations in `driver_incident` | 7 (of 588) | 7 (of 583) |
| Opening-book excluded drivers with `added_date > first_term.rating_date` | 13 | 27 |

**Causes and traces.**
1. **Missing `insured_fault_pct` (`autoins/truth.py` L1323).** [`truth.py`][f7_truth] passes `np.full(len(vi), -1)` for fault on excluded-driver `AF_MV` and `AF_SV` crashes, leaving `insured_fault_pct` blank on 100% of them — contradicting [`claims_finance.toml`][dict_fault] ("at-fault multi-vehicle crashes 51 to 100, single-vehicle crashes 100").
2. **Full BI case reserves held for up to 2.5 years on claims denied at the desk (`autoins/claims.py` L161–211).** [`claims.py`][f7_claims] zeroes `expense` for `denied` features, *but* sends `denied` `BI` features through the generic unpaid injury duration formula `110 * exp(0.7 * ln)` (line 208) and standard initial/review BI reserving. Yet `claims_finance.toml` L27 publishes `denial_reason = 'Excluded Driver'` from `report_date` and says these crashes are *"denied on the coverage question, at the desk"*. *Default traces:* `24-0010150` (`claim_feature_id = 377913`, BI, no attorney) stayed open **915 days** (`2024-03-31` to `2026-10-02`) holding a peak reserve of **\$22,750** despite `denial_reason = 'Excluded Driver'` on day 1; `26-0037865` (`claim_feature_id = 491631`) is still `Open` on `2026-12-31` holding **\$11,650** in case reserves and distorting `2026-12-31` incurred losses. On seed `101`, `24-0024287` was even referred to SIU (`siu_referral_id = 2012`, `Injury Claim`, closed `No Fraud Found`) on a claim already denied as `Excluded Driver`.
3. **Excluded-driver setup seams (`autoins/population.py` L578).** `population.py` L569 intends every excluded `Other Adult` to carry at least one major violation on the quote-day record, but when `quote - 150 <= t0`, `span` collapses to 1 and `MVR_POSTING_LAG` pushes `known_day > quote`, dropping the violation at L583 on `7` / `7` excluded adults (e.g., `driver_id = 468534`, 0 incidents). In addition, `13` / `27` opening-book excluded drivers get `added_date > first_term.rating_date` even though `docs/limitations.md` L56 says exclusions are written with the policy and never added later.

**Fix and acceptance.**
1. Draw `insured_fault_pct` for excluded-driver `AF_MV` / `AF_SV` crashes using the normal at-fault distribution (so `claim.insured_fault_pct` is populated on every crash).
2. On `denied` (`Excluded Driver`) features in `claims.py`, close all coverages quickly after coverage verification (e.g., `14 * g` capped near 30–45 days, even for BI — or if a prolonged coverage dispute is intended, do not populate `denial_reason` until denial and give it a nominal defense/coverage reserve rather than a full \$13k–\$23k indemnity reserve); exclude `Excluded Driver` claims from SIU referrals.
3. Ensure excluded `Other Adult` drivers keep at least one known major violation by `quote_day` (clamping `known_day <= quote` or drawing `day` earlier), and set opening-book excluded drivers' `added_day` to inception.
4. Acceptance: `0` `Excluded Driver` claims with `insured_fault_pct IS NULL`; `0` `Excluded Driver` BI features open > 60 days (or holding full indemnity reserves past coverage verification); `0` SIU referrals on `Excluded Driver` claims; `0` excluded `Other Adult` drivers with zero major violations.

---

## 8 · Medium · Quote declines are drawn solely from `Not Taken` quotes and quote revisions scale `competitor_annual_premium` in lockstep with Lakefront's own changes

PR #23 added underwriting quote declines (`quote_status = 'Declined'`) and multi-version quote revisions (`quote_version = 1, 2, 3`). Two structural defects appear in [`autoins/quotes.py`][f8_decl]:

| Measure | Default | Seed `101` |
|---|---:|---:|
| Segment `prior_insurance = 'N' AND insurance_score < 550`: Bound / Not Taken / Declined | 437 / 573 / 1,411 | 418 / 617 / 1,439 |
| Offered conversion `Bound / (Bound + Not Taken)` in that declined segment | **43.27%** | **40.39%** |
| Offered conversion `Bound / (Bound + Not Taken)` in all other quotes | 19.88% | 19.88% |
| Bound new-business policies that also tripped the `"2 AF / 2 Major / 1+1"` decline rule | 430 | 464 |
| Revised IA quote pairs (same `proposed_effective_date`) keeping `quoted / competitor` constant (< 0.002) | **10,785 / 10,785 (100.0%)** | **10,575 / 10,575 (100.0%)** |
| … of which toggled Lakefront's `telematics_opt_in` (competitor magically moves 5% too) | **485** | **451** |
| … of which changed `bi_limit` (competitor scales identically with Lakefront) | **5,634** | **5,556** |

**Causes and traces.**
1. **Post-hoc decline carving inverts conversion (`autoins/quotes.py` L271–277).** `_declines` filters `lost = ~q.bound`, converting ~71% of `Not Taken` quotes with `prior_insurance = 'N' AND insurance_score < 550` into `Declined` while leaving all `Bound` quotes untouched. Any analyst computing conversion on offered quotes (`Bound / (Bound + Not Taken)`) discovers that the *highest-risk, underwriting-declined segment* converts at **43.3% / 40.4% — more than double the rest of the market (19.9%)**, purely because `Not Taken` was emptied into `Declined`! Worse, `DECLINE_SCORE_P` and `DECLINE_RECORD_P` are probabilistic rather than deterministic underwriting rules, so **437 / 418** `prior_insurance = 'N' AND score < 550` quotes and **430 / 464** policies tripping `"Two at-fault accidents / Two major violations / 1 AF + 1 Major"` still bind anyway.
2. **Competitor price moves in exact lockstep across quote revisions (`autoins/quotes.py` L471).** [`quotes.py`][f8_rev] sets `log_ratio = q.log_ratio + np.log(level)` to stop competitors moving with Lakefront's rate filings — *but* forgets that `competitor_annual_premium = quoted_annual_premium / exp(log_ratio)` also changes whenever Lakefront's `quoted_annual_premium` changes on a revision (`bi_limit`, `telematics_opt_in`, `vehicles`, `drivers`). Thus on **100.0%** of same-effective-date IA revisions (**12,631 / 12,705 = 99.4%** of all revised IA quotes on default; **12,421 / 12,499 = 99.4%** on seed `101`), the competitor's quote changes by the exact same percentage as Lakefront's! *Default trace:* `Q22-0002232` toggled `telematics_opt_in` from `N → Y` between version 1 (`2022-01-08`) and version 2 (`2022-01-11`): Lakefront's `quoted_annual_premium` dropped exactly 5.00% (\$785.76 → \$746.48), and `competitor_annual_premium` simultaneously dropped exactly 5.00% (\$760.09 → \$722.09; ratio `1.0338 → 1.0338`).

**Fix and acceptance.**
1. Apply underwriting declines *before* (or cleanly separate from) the bind decision — either reject ineligible prospects before generating bound policies (so bound policies never violate hard decline rules and offered conversion doesn't spike 2.2×), or generate `Declined` prospects as an additional stream on top of the offered funnel rather than carving them out of `Not Taken` (leaving `Not Taken` intact so offered conversion stays realistic).
2. In `quotes.py` L471, hold the competitor's base price fixed when only Lakefront's own `telematics_opt_in` or `term_months` changes (`log_ratio += np.log(premium / q.premium)`), and add modest independent relativity noise when `bi_limit`, vehicles or drivers change so Lakefront and competitors do not maintain a 100.0% constant price ratio.
3. Acceptance: offered conversion (`Bound / (Bound + Not Taken)`) in `prior_insurance = 'N' AND insurance_score < 550` is ≤ book average (no 2× spike); toggling `telematics_opt_in` on a quote revision leaves `competitor_annual_premium` unchanged; changing `bi_limit` does not hold `quoted / competitor` invariant to `< 0.002` across 100% of pairs.

---

## 9 · Lower · Single-vehicle crashes with property damage liability create human claimants and pay body shops and other insurers

In [`autoins/payments.py`][f9_pay] L314–336 and [`autoins/claim_files.py`][f9_cf] L151–160, every `PD` feature is handled identically regardless of `cause_of_loss`: it creates an individual human in `claimant` (eligible for repeat-claimant linkage) and splits payees across `Claimant`, `Other Insurer` (subrogation from another car's insurer), and `Vendor` (`Body Shop`). For single-vehicle crashes (`AF_SV` — hitting a guardrail, utility pole, tree, fence, or mailbox), there is no second vehicle, no auto body shop, and rarely an auto subrogation demand from another insurer.

| `AF_SV` + `PD` measure | Default | Seed `101` |
|---|---:|---:|
| `AF_SV` + `PD` features / creating a human `claimant` (repeat claimants) | 248 / 248 (8) | 243 / 243 (15) |
| Non-voided Loss payments to `Body Shop` / amount | **81** / **\$425,556** | **64** / **\$356,938** |
| Non-voided Loss payments to `Other Insurer` / amount | **87** / **\$487,938** | **114** / **\$553,471** |
| Non-voided Loss payments to `Claimant` / amount | 127 / \$699,076 | 110 / \$682,667 |

*Default traces:* Single-vehicle crash `23-0007351` (`AF_SV`, `claim_feature_id = 330528`) paid **\$51,636.65** to `"Denise's Auto Body"` (`Body Shop`, `payment_id = 491742`) for claimant `Trinity Carey`; `24-0002793` (`AF_SV`) paid **\$31,935.62** to `"North Shore Mutual Insurance Company"` (`Other Insurer`). *Seed `101` trace:* `24-0000942` (`AF_SV`) paid **\$44,956.68** to `"Plainfield Collision Center"` (`Body Shop`).

**Fix and acceptance.** On `AF_SV` + `PD` features, do not route payments to `Body Shop` (and restrict `Other Insurer` to property/homeowners subrogation if kept at all, or pay property owners directly as `Claimant` / municipal/utility payees). If `AF_SV` includes hitting a parked car, document that in `claims_finance.toml` and `limitations.md` — otherwise restrict `Body Shop` on `AF_SV` + `PD` to zero. Acceptance: `0` `AF_SV` + `PD` payments to `Body Shop` (or explicitly classify hitting a parked car separately).

---

## 10 · Lower · Same person's `MED` and `UM` features carry contradictory `injury_type` and ICD-10-CM `diagnosis_code` values

When an injured insured driver claims both `MED` and `UM` on the same crash (`(claim_id, claimant_number)`), `claims._injury_detail` draws `injury_type` independently from each feature's own damages. [`autoins/claim_files.py`][f10_code] L271–294 then intentionally assigns *one* ICD-10-CM `diagnosis_code` per person from the more severe `injury_type`, leaving the less severe feature with a flat contradiction between `injury_type` and `diagnosis_code` on the same row.

| Measure (`(claim_id, claimant_number)` with both `MED` and `UM`) | Default | Seed `101` |
|---|---:|---:|
| Pairs with both `MED` and `UM` | 12 | 14 |
| Pairs with contradictory `injury_type` (same `diagnosis_code`) | **8 (67%)** | **8 (57%)** |

*Traces:*
- Default `22-0027788` (`claimant_number = 1`): `MED` (`309327`) has `Fracture` + `S82.201A` (right tibia shaft fracture), while `UM` (`309322`) on the exact same person has **`Soft Tissue` + `S82.201A`** (tibia fracture coded as Soft Tissue!).
- Default `23-0004220` and `24-0007408`: `MED` has **`Fracture` + `S06.330A`** (cerebral contusion/laceration — not a fracture), while `UM` has `Head or Spinal Injury` + `S06.330A`.
- Seed `101` `26-0045195`: `MED` (`488592`) has **`Soft Tissue` + `S22.009A`** (unspecified thoracic vertebra fracture), while `UM` (`488580`) has `Head or Spinal Injury` + `S22.009A`.

**Fix and acceptance.** Harmonize `injury_type` across `(claim_id, claimant_number)` before assigning `diagnosis_code` (use the person's single injury type — e.g., the more severe one, matching `claim_files.diagnoses` — on both `MED` and `UM`). Acceptance: `0` `(claim_id, claimant_number)` pairs with differing `injury_type`, and every `(injury_type, diagnosis_code)` row belongs to `claim_files.DIAGNOSES[injury_type]`.

---

## 11 · Lower · Stale-check voids, reissues and unclaimed-property remittances generate quota share reinsurance recoveries years after claim close

[`autoins/reinsurance.py`][f11_code] L185–190 cedes 25% of *every* `claim_payment` row on ceding-company claims without filtering out payment-instrument housekeeping (`Void`, `Reissue`, `Unclaimed Property Remittance`). When an uncashed check is voided and reissued 6 months later, or remitted to the Illinois State Treasurer 3+ years after claim close (`765 ILCS 1026`), the reinsurer receives a negative recovery followed by a matching positive recovery years after the loss was settled and closed.

| Quota Share `reinsurance_recovery` rows by `claim_payment.transaction_type` | Default (rows / amount) | Seed `101` (rows / amount) |
|---|---:|---:|
| `Void` | 10 / -\$2,524.97 | 6 / -\$1,599.97 |
| `Reissue` | 9 / +\$2,480.54 | 5 / +\$1,574.97 |
| `Unclaimed Property Remittance` | 1 / +\$44.43 | 1 / +\$25.00 |

*Default trace:* Claim `22-0010132` (`loss_date = 2022-04-12`) closed `2022-04-25`. Three and a half years later, on `2025-10-31`, its uncashed \$177.70 check was voided and remitted to the State Treasurer (`payment_id = 669351`), generating two offsetting `QS-2022` recoveries on `2025-10-31`: -\$44.43 (`Void`) and +\$44.43 (`Unclaimed Property Remittance`, `recovery_id = 5982`). *Seed `101` trace:* `23-0001977` (closed `2023-04-20`) generated offsetting `QS-2023` rows of ±\$25.00 on `2026-10-30` (`recovery_id = 7750`).

In real reinsurance accounting, check replacement and escheatment are treasury/bank-reconciliation entries (the insurer's loss never changed), not paid-loss cession events — though note that excluding them slightly changes the validator's simple `"25% of every payment"` rule unless both are updated together.

**Fix and acceptance.** Exclude paired stale-check `Void`/`Reissue`/`Unclaimed Property Remittance` rows from `reinsurance_recovery` (since net paid loss is unchanged and the underlying claim is already ceded), or at minimum exclude same-day escheatment/reissue pairs where net cash outflow is \$0, and update `validate.py` L3420 to match. Acceptance: `0` `reinsurance_recovery` rows on `Unclaimed Property Remittance` and stale-check `Void`/`Reissue` pairs, with net QS recoveries unchanged to the cent.

---

## 12 · Lower · Vehicle ACV and loan sizing apply condition and mileage multipliers outside `NEW_VALUE_CAP`, inflating tail values to 1.71× MSRP and loans to 2.05× MSRP

In [`autoins/truth.py`][f12_truth] L149, `vehicle_value` caps `resid * level` at `C.NEW_VALUE_CAP`, and **then** multiplies by `factor` (`condition_factor * mileage_factor`) outside the cap. [`autoins/population.py`][f12_pop] L700–711 then sizes `loan_original_amount = value * ltv` (and lease capitalized cost `value * cost`) directly from that uncapped value. During the 2021–2023 used-car price spike, a low-mileage, pristine-condition vehicle gets stacked multipliers (`NEW_VALUE_CAP` × `condition` × `mileage` × `LTV`), producing implausible valuations and auto loans up to double MSRP.

| Measure | Default | Seed `101` |
|---|---:|---:|
| `exposure` rows with `vehicle_value > MSRP` | 11,715 | 11,764 |
| `exposure` rows with `vehicle_value > 125% MSRP` / `> 150% MSRP` | 735 / 9 | 711 / 12 |
| Maximum `exposure.vehicle_value / MSRP` | **1.572×** | **1.715×** |
| Financed loans with `loan_original_amount > 125% MSRP` / `> 150% MSRP` | 930 / 146 | 943 / 151 |
| Maximum financed `loan_original_amount / MSRP` | **2.051×** | **1.996×** |
| Leased vehicles with capitalized cost `> 100% MSRP` / `> 125% MSRP` | **48.9%** / 83 | **50.4%** / 82 |

*Traces:*
- Default ACV: `insured_vehicle_id = 822800` (`2021 Volkswagen Atlas`, MSRP \$36,800) valued at **\$57,860 (1.57× MSRP)**. Seed `101` ACV: `726628` (`2021 Volvo XC60`, MSRP \$44,700) valued at **\$76,640 (1.71× MSRP)**.
- Default Loan: `insured_vehicle_id = 906803` (`2021 Chevrolet Blazer`, MSRP \$33,500) financed for **\$68,707 (2.05× MSRP)**. Seed `101` Loans: `842997` (`2022 Chevrolet Bolt EUV`, MSRP \$27,700) financed for **\$55,295 (2.00× MSRP)**; `1118593` (`2022 BMW X7`, MSRP \$79,200) financed for **\$151,367 (1.91× MSRP)**.

**Fix and acceptance.** Move `* factor` *inside* the `NEW_VALUE_CAP` ceiling (`np.minimum(resid * level * factor, C.NEW_VALUE_CAP)`) in `truth.py` L149 (or apply a tighter cap of ~`1.15–1.20` on `resid * level * factor`), and base new-vehicle lease capitalized cost (`leased`) on `msrp * cost` (with at most small dealer markup) rather than used-car-spiked ACV. Acceptance: `0` exposure rows > `125%` MSRP, `0` financed loans > `150%` MSRP, and leased capitalized cost centered near `95%–102%` of MSRP.

---

## 13 · Small items and documentation drift

Counts are `default / seed 101`.

### Small items

- **Kept salvage wrecks and named-insured deaths in revised renewal re-decision ([`simulate.py`][s_rev] L1705–1706).** When a kept salvage wreck is reported between `offer_date` and `renewal_effective_date` (**49 / 37** offers; 41 / 34 renewed), `evaluate_offers` re-prices the revised offer with physical damage *still attached* before `_salvage_at_renewal` strips it at inception — so the customer accepts or declines a higher premium than what is actually billed (e.g., default `renewal_offer_id = 1794929`, `policy_id = 143573`: `renewal_premium = $1,109.26` vs actual `written_premium = $966.24`; seed `101` `1733239`: `$620.44` vs `$341.11`). In the same call, **63 / 75** revised renewals after a named insured's death pass the deceased named insured's age (`ni_age`) into `evaluate_offers` instead of the surviving spouse's age.
- **`UMPD` repairs omitted from `in_shop` ([`truth.py`][s_umpd] L1066).** Unlike `COLL` and `COMP` repairs, paid non-total `UMPD` repairs do not register the vehicle as `in_shop`, so a car being repaired under `UMPD` can theoretically crash while in the body shop (0 realized overlaps on these two seeds because `UMPD` volume is small: 26 / 20 paid). Also note **4 / 5** `UMPD` total losses on cars worth > \$15,000 carry `total_loss = 'N'` while `insured_vehicle.removal_reason = 'Destroyed or Stolen'` (this *is* documented in `claims_finance.toml` L53, so treat as intentional unless simplifying).
- **`siu_referral.outcome = 'Claim Denied'` vs `claim.denial_reason IS NULL` (14 / 10 claims).** `claims_finance.toml` L27 restricts `claim.denial_reason` to `'Excluded Driver'` and leaves it blank on all other denied claims, including the 14 / 10 SIU files whose `siu_referral.outcome = 'Claim Denied'`. Acceptable as documented, though worth clarifying in `siu_referral.outcome` that `claim.denial_reason` stays blank.
- **IBNR shortfall on `Injury` and `Physical Damage` at `2026-12-31`.** Comparing booked `ibnr_estimate` against answer-key true gross IBNR + IBNER (`unreported_claim` + unpaid ultimate minus reported incurred on `claim_feature_truth`): `Property Damage Liability` is spot-on (**102.8% / 106.4%** of true), whereas `Injury` covers only **63.0% / 65.7%** (\$2.38m / \$2.29m booked vs \$3.78m / \$3.48m true) and `Physical Damage` covers **64.1% / 72.4%** (\$320k / \$312k vs \$500k / \$430k). Part of this is Finding 1 depressing Lakefront Preferred's Cape Cod `a_priori_loss_ratio` to `0.52`, and part is `PERCENT_REPORTED["Injury"]` reaching 95% at 8 months while young BI case reserves still develop +15%–41% upward (`reserve_diagnostics.py`). Re-check after fixing Finding 1.
- **Latent producer hire window vs agency termination ([`tables.py`][s_prod] L956).** `_producers` draws non-principal hire dates across `valuation_day - 60 - appointed` without capping at `agency.termination_date`. Zero producers were hired after termination on these two seeds only because terminated agencies happened to be small 1–2 producer shops whose non-principal hires fell earlier; capping `life` at `min(valuation_day - 60, termination_day)` closes the latent bug.

### Documentation and data dictionary drift

Ten concrete mismatches left over after PR #23:

1. [`site/dictionary/vehicles_exposure.toml`][d_ve_65] L65: `exposure.change_reason` omits `Coverage Change` (7,789 / 7,929 rows).
2. [`site/dictionary/vehicles_exposure.toml`][d_ve_82] L82: `exposure.multi_policy_discount` still says *"Fixed for the policy's life."* (contradicting `policies.toml` L19).
3. [`site/dictionary/vehicles_exposure.toml`][d_ve_165] L165: `underwriting_company` summary still says every policy *"stays there for life"* (contradicting `policies.toml` L12 & L45).
4. [`site/dictionary/vehicles_exposure.toml`][d_ve_178] L178: `agency` summary still says *"all in place for the whole extract"* (contradicting `termination_date` at L189).
5. [`site/dictionary/policies.toml`][d_pol_59] L59: `premium_transaction` summary omits `Reinstatement`.
6. [`site/dictionary/claims_finance.toml`][d_cf_41] L41: `claim_feature.claimant_id` omits `UMPD` and `GAP` from the list of first-party coverages where `claimant_id` is blank.
7. [`site/dictionary/claims_finance.toml`][d_cf_129] L129: `claimant` summary still quotes `105` repeat claimants (the default book has `125`, matching `CHANGELOG.md`).
8. [`site/dictionary/claims_finance.toml`][d_cf_265] L265: `ibnr_estimate.coverage_group` omits `UMPD` and `GAP` from `Physical Damage`.
9. [`docs/limitations.md`][d_lim_215] L215–217 & L251–254: still states *"nothing links a third party across claims"* (contradicting L48) and *"it has no investments, expenses other than commission, taxes, reinsurance or reserve for unreported claims"* (contradicting L51). Also L52 says *"nobody is hired to replace a leaver"* while 24 / 18 producers have `start_date` during 2022–2026 (clarify that hires are unrelated to departures).
10. [`docs/real_data_comparison.md`][d_rdc_143] L143–144: still quotes `34 linked tables`, `372,073 vehicle-terms`, `175,457 vehicle-years` from `v1.1.14` (now 43 tables, 371,494 vehicle-terms, 175,521 vehicle-years).

---

## Reproduction

Built at commit `4b59d7f455b31cf2550295a79861b36ba61da204` in an isolated Python `3.12.16` virtual environment with `numpy==2.5.3` and `pandas==3.0.5` (`requirements.txt`):

```bash
python generate.py --seed 20250101 --out /tmp/audit-20250101
python validate.py /tmp/audit-20250101
python scripts/to_sqlite.py /tmp/audit-20250101 /tmp/audit-20250101.sqlite

python generate.py --seed 101 --out /tmp/seed-101
python validate.py /tmp/seed-101
python scripts/to_sqlite.py /tmp/seed-101 /tmp/seed-101.sqlite

python -W default -m unittest discover -s tests
python scripts/compare_real_data.py --data /tmp/audit-20250101
python scripts/reserve_diagnostics.py /tmp/audit-20250101
```

Each SQLite query below was executed verbatim against both `/tmp/audit-20250101.sqlite` (default) and `/tmp/seed-101.sqlite` (seed `101`). Generated IDs move when random draws change, so use the event sequences in the traces as regression fixtures rather than raw IDs.

**1 · Company-tier attribution across GL, reinsurance and claims (`4205, 17031, 23778, 20857709.72, 22016023.02, 3326, 9448, 26728262.04, 2253, 2008190.53, -946727.58, -3546013.89` default; `4093, 16473, 22812, 20380045.27, 21455206.61, 3122, 8705, 23664128.10, 2354, 1868209.75, 489195.82, -2453741.59` seed 101).**

```sql
WITH term_mis AS (
  SELECT COUNT(DISTINCT pt.policy_id) AS migrated_policies,
         COUNT(*) AS mismatched_terms
  FROM policy_term pt
  JOIN policy p USING (policy_id)
  WHERE pt.company_id != p.company_id
),
tx_mis AS (
  SELECT COUNT(*) AS mismatched_tx,
         ROUND(SUM(t.written_premium), 2) AS net_wp,
         ROUND(SUM(ABS(t.written_premium)), 2) AS abs_wp
  FROM premium_transaction t
  JOIN policy_term pt USING (policy_term_id)
  JOIN policy p ON p.policy_id = pt.policy_id
  WHERE pt.company_id != p.company_id
),
clm_mis AS (
  SELECT COUNT(DISTINCT c.claim_id) AS mismatched_claims,
         COUNT(cp.payment_id) AS mismatched_payments,
         ROUND(SUM(cp.amount), 2) AS mismatched_paid
  FROM claim c
  JOIN policy_term pt USING (policy_term_id)
  JOIN policy p ON p.policy_id = pt.policy_id
  LEFT JOIN claim_payment cp USING (claim_id)
  WHERE pt.company_id != p.company_id
),
qs_mis AS (
  SELECT COUNT(*) AS wrongly_ceded_qs_rows,
         ROUND(SUM(rr.recovery_amount), 2) AS wrongly_ceded_qs_amt
  FROM reinsurance_recovery rr
  JOIN claim_payment cp USING (payment_id)
  JOIN claim c USING (claim_id)
  JOIN policy_term pt USING (policy_term_id)
  WHERE rr.treaty_id LIKE 'QS-%' AND pt.company_id != 3
),
ppc_end AS (
  SELECT ROUND(SUM(CASE WHEN account_number = '1000' THEN debit - credit ELSE 0 END), 2) AS ppc_cash,
         ROUND(SUM(CASE WHEN account_number = '3000' THEN credit - debit ELSE 0 END), 2) AS ppc_surplus
  FROM gl_journal
  WHERE company_id = 3
)
SELECT * FROM term_mis, tx_mis, clm_mis, qs_mis, ppc_end;
```

**2 · Payment-plan switches vs non-payment and `Insured Request` cancellations (`Paid in Full → Monthly Bill/EFT = 0 / 0`, `Monthly Bill → Paid in Full Insured Request = 6.68%` default; `0 / 0` and `6.81%` seed 101).**

```sql
WITH prev AS (
  SELECT pt.policy_term_id, pt.policy_id, pt.term_number,
         pt.payment_plan AS new_plan,
         prev.payment_plan AS old_plan,
         MAX(CASE WHEN t.transaction_type = 'Cancellation' AND t.change_reason = 'Non-Payment' THEN 1 ELSE 0 END) AS nonpay,
         MAX(CASE WHEN t.transaction_type = 'Cancellation' AND t.change_reason = 'Insured Request' THEN 1 ELSE 0 END) AS ins_req
  FROM policy_term pt
  JOIN policy_term prev ON prev.policy_id = pt.policy_id AND prev.term_number = pt.term_number - 1
  LEFT JOIN premium_transaction t ON t.policy_term_id = pt.policy_term_id
  WHERE pt.effective_date >= '2022-01-01'
  GROUP BY 1, 2, 3, 4, 5
)
SELECT old_plan, new_plan, COUNT(*) AS terms,
       SUM(nonpay) AS nonpay_cancels,
       ROUND(100.0 * AVG(nonpay), 2) AS nonpay_pct,
       SUM(ins_req) AS ins_req_cancels,
       ROUND(100.0 * AVG(ins_req), 2) AS ins_req_pct
FROM prev
GROUP BY 1, 2
ORDER BY 1, 2;
```

**3 · Reinstatement billing and lapse-window leaks (`480, 480, 9, 19, 9, 1` default; `525, 525, 6, 19, 12, 2` seed 101).**

```sql
WITH rt AS (
  SELECT t1.policy_term_id, t1.policy_id,
         t1.effective_date AS lapse_date,
         t2.processed_date AS reinstate_date,
         t2.written_premium AS reinst_wp
  FROM premium_transaction t1
  JOIN premium_transaction t2
    ON t2.policy_term_id = t1.policy_term_id
   AND t1.transaction_type = 'Cancellation' AND t1.change_reason = 'Non-Payment'
   AND t2.transaction_type = 'Reinstatement'
)
SELECT
  (SELECT COUNT(*) FROM billing_invoice i
   JOIN rt USING (policy_term_id)
   WHERE i.invoice_type = 'Installment' AND i.due_date > rt.reinstate_date
     AND i.paid_date IS NOT NULL
     AND JULIANDAY(i.paid_date) - JULIANDAY(i.due_date) > 5
     AND i.late_fee = 0) AS post_reinst_late_zero_fee,
  (SELECT COUNT(*) FROM billing_invoice i
   JOIN rt USING (policy_term_id)
   WHERE i.invoice_type = 'Installment' AND i.due_date > rt.reinstate_date
     AND i.paid_date IS NOT NULL
     AND JULIANDAY(i.paid_date) - JULIANDAY(i.due_date) > 5) AS post_reinst_late_total,
  (SELECT COUNT(DISTINCT c.claim_id) FROM claim c
   JOIN rt USING (policy_term_id)
   WHERE c.report_date >= rt.lapse_date AND c.report_date < rt.reinstate_date) AS claims_reported_in_lapse,
  (SELECT COUNT(*) FROM claim_payment cp
   JOIN claim c USING (claim_id)
   JOIN rt USING (policy_term_id)
   WHERE cp.payment_date >= rt.lapse_date AND cp.payment_date < rt.reinstate_date) AS claim_payments_in_lapse,
  (SELECT COUNT(*) FROM premium_transaction t
   JOIN rt USING (policy_term_id)
   WHERE t.transaction_type = 'Endorsement'
     AND t.effective_date >= rt.lapse_date AND t.effective_date < rt.reinstate_date) AS endorsements_eff_in_lapse,
  (SELECT COUNT(*) FROM rt WHERE reinst_wp = 0) AS zero_dollar_reinstatements;
```

**4 · Total-loss `Tax and Fees` reserve foresight (`25, 25, 25, 90, 0, 11` default; `23, 23, 23, 100, 0, 16` seed 101).**

```sql
WITH dec_tl AS (
  SELECT f.claim_feature_id, c.policy_id, c.loss_date, f.close_date,
         MAX(CASE WHEN p.transaction_type = 'Final Payment' THEN p.payment_date END) AS fin_date,
         MAX(CASE WHEN p.transaction_type = 'Tax and Fees' THEN p.payment_date END) AS tax_date,
         SUBSTR(MAX(CASE WHEN p.transaction_type = 'Final Payment' THEN p.payment_date END), 1, 4) AS yr
  FROM claim_feature f
  JOIN claim c USING (claim_id)
  JOIN claim_payment p USING (claim_feature_id)
  WHERE f.total_loss = 'Y' AND f.coverage_code IN ('COLL', 'COMP')
    AND p.payment_type = 'Loss'
  GROUP BY 1, 2, 3, 4
  HAVING fin_date BETWEEN yr || '-12-01' AND yr || '-12-31' AND yr <= '2025'
     AND (tax_date IS NULL OR tax_date > yr || '-12-31')
),
eval AS (
  SELECT d.*,
         (SELECT r.outstanding_reserve FROM claim_reserve_transaction r
          WHERE r.claim_feature_id = d.claim_feature_id AND r.reserve_type = 'Loss'
            AND r.transaction_date <= d.yr || '-12-31'
          ORDER BY r.reserve_transaction_id DESC LIMIT 1) AS ye_res,
         EXISTS (SELECT 1 FROM insured_vehicle v
                 WHERE v.policy_id = d.policy_id
                   AND v.added_date > d.loss_date AND v.added_date <= d.yr || '-12-31') AS repl_by_ye
  FROM dec_tl d
)
SELECT
  SUM(tax_date IS NOT NULL) AS will_replace_in_jan,
  SUM(tax_date IS NOT NULL AND ye_res > 0) AS will_replace_held_res,
  SUM(tax_date IS NOT NULL AND (close_date IS NULL OR close_date > yr || '-12-31')) AS will_replace_open,
  SUM(tax_date IS NULL) AS no_jan_replacement,
  SUM(tax_date IS NULL AND ye_res > 0) AS no_repl_held_res,
  SUM(tax_date IS NULL AND (close_date IS NULL OR close_date > yr || '-12-31')) AS no_repl_open
FROM eval
WHERE NOT repl_by_ye;
```

**5 · Renewal company-tier driver hindsight (`889, 8, 4` default; `942, 16, 4` seed 101).**

```sql
WITH ren AS (
  SELECT pt.policy_term_id, pt.policy_id, pt.effective_date,
         prev.company_id AS old_co, pt.company_id AS new_co,
         ro.offer_date
  FROM policy_term pt
  JOIN policy_term prev ON prev.policy_id = pt.policy_id AND prev.term_number = pt.term_number - 1
  JOIN renewal_offer ro ON ro.policy_id = pt.policy_id AND ro.renewal_effective_date = pt.effective_date
  WHERE pt.effective_date >= '2022-01-01'
)
SELECT
  COUNT(DISTINCT CASE WHEN (d.added_date > r.offer_date AND d.added_date < r.effective_date)
                        OR (d.removed_date > r.offer_date AND d.removed_date < r.effective_date)
                      THEN r.policy_term_id END) AS terms_with_post_offer_driver_chg,
  COUNT(DISTINCT CASE WHEN r.new_co < r.old_co
                       AND d.removed_date > r.offer_date AND d.removed_date < r.effective_date
                       AND EXISTS (SELECT 1 FROM driver_incident di
                                   WHERE di.driver_id = d.driver_id
                                     AND di.incident_type IN ('At-Fault Accident', 'Major Violation', 'Minor Violation')
                                     AND di.known_date <= r.offer_date
                                     AND di.incident_date >= DATE(r.offer_date, '-3 years'))
                      THEN r.policy_term_id END) AS upgraded_on_future_removal,
  COUNT(DISTINCT CASE WHEN r.new_co > r.old_co
                       AND d.added_date > r.offer_date AND d.added_date < r.effective_date
                       AND EXISTS (SELECT 1 FROM driver_incident di
                                   WHERE di.driver_id = d.driver_id
                                     AND di.incident_type IN ('At-Fault Accident', 'Major Violation', 'Minor Violation')
                                     AND di.known_date <= r.offer_date
                                     AND di.incident_date >= DATE(r.offer_date, '-3 years'))
                      THEN r.policy_term_id END) AS downgraded_on_future_addition
FROM ren r
JOIN driver d ON d.policy_id = r.policy_id AND d.driver_status = 'Rated';
```

**6 · `policy.insurance_score` mismatch with last `policy_term` (`3764, 1045, 423, 173` default = 5,405; `3679, 1101, 421, 143` seed 101 = 5,344).**

```sql
WITH last_t AS (
  SELECT policy_id, insurance_score AS term_score,
         ROW_NUMBER() OVER (PARTITION BY policy_id ORDER BY term_number DESC) AS rn
  FROM policy_term
),
last_o AS (
  SELECT policy_id, outcome,
         ROW_NUMBER() OVER (PARTITION BY policy_id ORDER BY renewal_effective_date DESC) AS rn
  FROM renewal_offer
)
SELECT COALESCE(o.outcome, '(no offer)') AS last_offer_outcome,
       COUNT(*) AS score_mismatch
FROM policy p
JOIN last_t t ON t.policy_id = p.policy_id AND t.rn = 1
LEFT JOIN last_o o ON o.policy_id = p.policy_id AND o.rn = 1
WHERE p.insurance_score != t.term_score
GROUP BY 1 ORDER BY 2 DESC;
```

**7 · Excluded-driver crashes (`BI: 8, 8, 1, 216.5, 915, 13319` default; `BI: 12, 12, 0, 86.7, 176, 13267` seed 101).**

```sql
SELECT f.coverage_code,
       COUNT(*) AS features,
       SUM(c.insured_fault_pct IS NULL) AS null_fault_pct,
       SUM(f.feature_status != 'Closed') AS open_at_val,
       ROUND(AVG(JULIANDAY(COALESCE(f.close_date, '2026-12-31')) - JULIANDAY(f.open_date)), 1) AS avg_days_open,
       MAX(CAST(JULIANDAY(COALESCE(f.close_date, '2026-12-31')) - JULIANDAY(f.open_date) AS INT)) AS max_days_open,
       ROUND(AVG((SELECT MAX(r.outstanding_reserve) FROM claim_reserve_transaction r
                  WHERE r.claim_feature_id = f.claim_feature_id AND r.reserve_type = 'Loss')), 0) AS avg_peak_res
FROM claim c
JOIN claim_feature f USING (claim_id)
WHERE c.denial_reason = 'Excluded Driver'
GROUP BY 1 ORDER BY 1;
```

**8 · Quote declines conversion inversion (`43.27% vs 19.88%` default; `40.39% vs 19.88%` seed 101) and revision competitor ratio (`10785 / 10785, 485, 5634` default; `10575 / 10575, 451, 5556` seed 101).**

```sql
WITH last_q AS (
  SELECT quote_number, prior_insurance, insurance_score, quote_status,
         ROW_NUMBER() OVER (PARTITION BY quote_number ORDER BY quote_version DESC) AS rn
  FROM quote
)
SELECT CASE WHEN prior_insurance = 'N' AND insurance_score < 550
            THEN 'prior=N & score<550' ELSE 'all other quotes' END AS segment,
       COUNT(*) AS quotes,
       SUM(quote_status = 'Bound') AS bound,
       SUM(quote_status = 'Not Taken') AS not_taken,
       SUM(quote_status = 'Declined') AS declined,
       ROUND(100.0 * SUM(quote_status = 'Bound') /
             NULLIF(SUM(quote_status IN ('Bound', 'Not Taken')), 0), 2) AS conv_offered_pct
FROM last_q WHERE rn = 1
GROUP BY 1 ORDER BY 1 DESC;

SELECT COUNT(*) AS revised_ia_pairs,
       SUM(ABS((q2.quoted_annual_premium / q2.competitor_annual_premium)
             - (q1.quoted_annual_premium / q1.competitor_annual_premium)) < 0.002) AS constant_ratio_pairs,
       SUM(q1.telematics_opt_in != q2.telematics_opt_in
           AND ABS((q2.quoted_annual_premium / q2.competitor_annual_premium)
                 - (q1.quoted_annual_premium / q1.competitor_annual_premium)) < 0.002) AS tele_toggle_same_ratio,
       SUM(q1.bi_limit != q2.bi_limit
           AND ABS((q2.quoted_annual_premium / q2.competitor_annual_premium)
                 - (q1.quoted_annual_premium / q1.competitor_annual_premium)) < 0.002) AS bi_change_same_ratio
FROM quote q1
JOIN quote q2 ON q2.quote_number = q1.quote_number AND q2.quote_version = q1.quote_version + 1
WHERE q1.competitor_annual_premium IS NOT NULL
  AND q2.competitor_annual_premium IS NOT NULL
  AND q1.proposed_effective_date = q2.proposed_effective_date;
```

**9 · `AF_SV` + `PD` payees (`Claimant 127 / 699075.95, Other Insurer 87 / 487937.70, Body Shop 81 / 425555.82` default; `110 / 682666.64, 114 / 553471.27, 64 / 356937.62` seed 101).**

```sql
SELECT COALESCE(v.vendor_type, p.payee_type) AS payee_kind,
       COUNT(*) AS payments,
       ROUND(SUM(p.amount), 2) AS total_paid
FROM claim c
JOIN claim_feature f USING (claim_id)
JOIN claim_payment p USING (claim_feature_id)
LEFT JOIN vendor v USING (vendor_id)
WHERE c.cause_of_loss = 'AF_SV' AND f.coverage_code = 'PD'
  AND p.payment_type = 'Loss'
  AND p.payment_status != 'Voided' AND p.transaction_type != 'Void'
GROUP BY 1 ORDER BY 3 DESC;
```

**10 · Same-person `MED` vs `UM` `injury_type` contradictions (`12, 8, 0` default; `14, 8, 0` seed 101).**

```sql
SELECT COUNT(*) AS med_um_pairs,
       SUM(m.injury_type != u.injury_type) AS injury_type_mismatches,
       SUM(m.diagnosis_code != u.diagnosis_code) AS diagnosis_mismatches
FROM claim_feature m
JOIN claim_feature u
  ON u.claim_id = m.claim_id AND u.claimant_number = m.claimant_number
WHERE m.coverage_code = 'MED' AND u.coverage_code = 'UM';
```

**11 · Quota Share recoveries on `Void`, `Reissue` and `Unclaimed Property Remittance` (`9 / 2480.54, 1 / 44.43, 10 / -2524.97` default; `5 / 1574.97, 1 / 25.00, 6 / -1599.97` seed 101).**

```sql
SELECT cp.transaction_type, COUNT(*) AS rows, ROUND(SUM(rr.recovery_amount), 2) AS sum_rec
FROM reinsurance_recovery rr
JOIN claim_payment cp USING (payment_id)
WHERE rr.treaty_id LIKE 'QS-%'
  AND cp.transaction_type IN ('Void', 'Reissue', 'Unclaimed Property Remittance')
GROUP BY 1 ORDER BY 1;
```

**12 · Vehicle ACV and loan sizing vs MSRP (`11715, 735, 9, 1.572, 930, 146, 2.051, 48.9, 83` default; `11764, 711, 12, 1.715, 943, 151, 1.996, 50.4, 82` seed 101).**

```sql
WITH exp_msrp AS (
  SELECT e.exposure_id, e.vehicle_value * 1.0 / m.msrp AS val_ratio
  FROM exposure e
  JOIN insured_vehicle v USING (insured_vehicle_id)
  JOIN vehicle_model_year m USING (vehicle_model_year_id)
),
loan_msrp AS (
  SELECT v.ownership, vt.loan_original_amount * 1.0 / m.msrp AS loan_ratio
  FROM insured_vehicle_truth vt
  JOIN insured_vehicle v USING (insured_vehicle_id)
  JOIN vehicle_model_year m USING (vehicle_model_year_id)
  WHERE vt.loan_original_amount IS NOT NULL
)
SELECT
  (SELECT COUNT(*) FROM exp_msrp WHERE val_ratio > 1.0) AS exp_gt_msrp,
  (SELECT COUNT(*) FROM exp_msrp WHERE val_ratio > 1.25) AS exp_gt_125pct,
  (SELECT COUNT(*) FROM exp_msrp WHERE val_ratio > 1.50) AS exp_gt_150pct,
  (SELECT ROUND(MAX(val_ratio), 3) FROM exp_msrp) AS max_val_ratio,
  (SELECT COUNT(*) FROM loan_msrp WHERE ownership = 'Financed' AND loan_ratio > 1.25) AS financed_gt_125pct,
  (SELECT COUNT(*) FROM loan_msrp WHERE ownership = 'Financed' AND loan_ratio > 1.50) AS financed_gt_150pct,
  (SELECT ROUND(MAX(loan_ratio), 3) FROM loan_msrp WHERE ownership = 'Financed') AS max_financed_ratio,
  (SELECT ROUND(100.0 * AVG(loan_ratio > 1.0), 1) FROM loan_msrp WHERE ownership = 'Leased') AS pct_leases_gt_msrp,
  (SELECT COUNT(*) FROM loan_msrp WHERE ownership = 'Leased' AND loan_ratio > 1.25) AS leases_gt_125pct;
```

---

[src]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/tree/4b59d7f455b31cf2550295a79861b36ba61da204
[prior]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/4b59d7f455b31cf2550295a79861b36ba61da204/docs/realism-audit-v1.1.14.md
[changelog]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/4b59d7f455b31cf2550295a79861b36ba61da204/CHANGELOG.md#L134-L160
[f1_ledger]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/4b59d7f455b31cf2550295a79861b36ba61da204/autoins/ledger.py#L188-L285
[f1_reserving]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/4b59d7f455b31cf2550295a79861b36ba61da204/autoins/reserving.py#L138-L142
[f1_reins]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/4b59d7f455b31cf2550295a79861b36ba61da204/autoins/reinsurance.py#L99-L173
[f1_ident]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/4b59d7f455b31cf2550295a79861b36ba61da204/autoins/identifiers.py#L249-L252
[f1_val]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/4b59d7f455b31cf2550295a79861b36ba61da204/validate.py#L3368-L3371
[dict_pt_co]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/4b59d7f455b31cf2550295a79861b36ba61da204/site/dictionary/policies.toml#L45
[f2_code]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/4b59d7f455b31cf2550295a79861b36ba61da204/autoins/simulate.py#L409-L460
[f2_tables]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/4b59d7f455b31cf2550295a79861b36ba61da204/autoins/tables.py#L144-L148
[f3_bill]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/4b59d7f455b31cf2550295a79861b36ba61da204/autoins/billing.py#L262-L268
[f3_reins]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/4b59d7f455b31cf2550295a79861b36ba61da204/autoins/reinsurance.py#L116-L122
[f4_sched]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/4b59d7f455b31cf2550295a79861b36ba61da204/autoins/claims.py#L680-L687
[f4_res]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/4b59d7f455b31cf2550295a79861b36ba61da204/autoins/claims.py#L452-L456
[f5_code]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/4b59d7f455b31cf2550295a79861b36ba61da204/autoins/simulate.py#L2468-L2479
[f6_code]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/4b59d7f455b31cf2550295a79861b36ba61da204/autoins/tables.py#L181-L188
[f6_val]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/4b59d7f455b31cf2550295a79861b36ba61da204/validate.py#L2504-L2506
[f7_truth]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/4b59d7f455b31cf2550295a79861b36ba61da204/autoins/truth.py#L1316-L1335
[f7_claims]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/4b59d7f455b31cf2550295a79861b36ba61da204/autoins/claims.py#L161-L211
[dict_fault]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/4b59d7f455b31cf2550295a79861b36ba61da204/site/dictionary/claims_finance.toml#L25-L27
[f8_decl]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/4b59d7f455b31cf2550295a79861b36ba61da204/autoins/quotes.py#L262-L277
[f8_rev]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/4b59d7f455b31cf2550295a79861b36ba61da204/autoins/quotes.py#L466-L473
[f9_pay]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/4b59d7f455b31cf2550295a79861b36ba61da204/autoins/payments.py#L314-L336
[f9_cf]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/4b59d7f455b31cf2550295a79861b36ba61da204/autoins/claim_files.py#L151-L160
[f10_code]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/4b59d7f455b31cf2550295a79861b36ba61da204/autoins/claim_files.py#L270-L294
[f11_code]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/4b59d7f455b31cf2550295a79861b36ba61da204/autoins/reinsurance.py#L185-L190
[f12_truth]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/4b59d7f455b31cf2550295a79861b36ba61da204/autoins/truth.py#L142-L150
[f12_pop]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/4b59d7f455b31cf2550295a79861b36ba61da204/autoins/population.py#L699-L714
[s_rev]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/4b59d7f455b31cf2550295a79861b36ba61da204/autoins/simulate.py#L1704-L1710
[s_umpd]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/4b59d7f455b31cf2550295a79861b36ba61da204/autoins/truth.py#L1063-L1071
[s_prod]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/4b59d7f455b31cf2550295a79861b36ba61da204/autoins/tables.py#L954-L958
[d_ve_65]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/4b59d7f455b31cf2550295a79861b36ba61da204/site/dictionary/vehicles_exposure.toml#L65
[d_ve_82]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/4b59d7f455b31cf2550295a79861b36ba61da204/site/dictionary/vehicles_exposure.toml#L82
[d_ve_165]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/4b59d7f455b31cf2550295a79861b36ba61da204/site/dictionary/vehicles_exposure.toml#L165
[d_ve_178]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/4b59d7f455b31cf2550295a79861b36ba61da204/site/dictionary/vehicles_exposure.toml#L178-L189
[d_pol_59]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/4b59d7f455b31cf2550295a79861b36ba61da204/site/dictionary/policies.toml#L59
[d_cf_41]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/4b59d7f455b31cf2550295a79861b36ba61da204/site/dictionary/claims_finance.toml#L41
[d_cf_129]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/4b59d7f455b31cf2550295a79861b36ba61da204/site/dictionary/claims_finance.toml#L129
[d_cf_265]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/4b59d7f455b31cf2550295a79861b36ba61da204/site/dictionary/claims_finance.toml#L265
[d_lim_215]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/4b59d7f455b31cf2550295a79861b36ba61da204/docs/limitations.md#L215-L254
[d_rdc_143]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/4b59d7f455b31cf2550295a79861b36ba61da204/docs/real_data_comparison.md#L143-L144
