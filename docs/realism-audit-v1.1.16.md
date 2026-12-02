# Chicago auto insurance dataset realism audit

**Coding-agent handoff · December 2, 2026 · `main` at `3aa2fcfd75b470eabdd9f879e70a494acc03ea2d` · post-v1.1.15 / PR #24**

The dataset is credible for teaching personal-auto operations, ratemaking, and claims development. The latest fixes reproduce, and the financials tie by underwriting company. The remaining defects are mostly in how the generator or its analysis scripts reconstruct a past date. These defects affect exercises in point-in-time model validation, coverage-level reserving, and lease and gap claims. [Audited revision][main] · [PR #24][pr24] · [Previous audit and response][response]

| Priority | Finding | Where it matters |
| --- | --- | --- |
| 1 · Medium | Historical analyses use the latest payment plan and insurance score | Ratemaking and retention benchmarks |
| 2 · Medium | Leases stay in force years after maturity without a recorded extension or buyout | Exposure, loss payees, gap coverage |
| 3 · Medium | Special investigation outcomes use later claim developments | Claims operations and dated outcome labels |
| 4 · Medium | Catastrophe treaty sizing omits booked endorsements on in-force terms | Subject premium, retention, limit, company allocations |
| 5 · Medium | Physical-damage-only endorsements move premium into liability groups | Coverage-group earned premium and bulk reserves |
| 6 · Lower | Calendar-year and annual-cost benchmark labels use policy-term data | Claim persistence and severity comparisons |

## Verified build and realism evidence

I pulled remote `main` in a separate worktree and rechecked the remote on December 2. The audit used two full 43,368-policy builds covering January 1, 2022 through December 31, 2026. Python 3.13.5, NumPy 2.5.3 and pandas 3.0.5 reproduced both documented CSV hashes. All 43 operational and nine answer-key sample CSVs on `main` match the corresponding byte prefixes of the default build. Those samples are independently truncated and should be used for browsing individual tables. Both full builds passed all 338 validator checks. The unit suite ran 235 tests, with 234 passes and the Parquet test skipped because `pyarrow` was unavailable. [Changelog][changelog] · [Sample generator][samples] · [Validator][validate]

| Measure | Default seed 20250101 | Seed 101 |
| --- | ---: | ---: |
| Content hash | `7f6e97ef3d50d064` | `f6c43c713f57780c` |
| Policy terms | 196,223 | 196,831 |
| Earned car-years | 175,390 | 176,031 |
| Earned premium | \$218.43m | \$217.64m |
| Claims, including roadside calls | 30,234 | 30,457 |
| Roadside calls | 6,820 | 6,966 |
| Claim features | 48,182 | 48,039 |
| Prairie Path Casualty ending surplus | \$3.61m | \$3.01m |
| Quota-share recoveries attributed to the wrong term company | 0 | 0 |
| Non-payment cancellations on paid-in-full terms | 0 of 5,161 | 0 of 5,140 |
| Excluded-driver claims missing fault or referred to SIU | 0 of 33 | 0 of 32 |
| Policy scores that disagree with the latest term | 0 | 0 |

The prior audit's company-allocation defect is fixed in these builds. All three underwriting companies finish with positive surplus. Case reserves also show plausible uncertainty. On the two books, later bodily-injury payments were 1.46–1.55× the reserve for features open at a year-end and aged up to three months, falling to 1.04–1.17× for those over two years old. On young features 55% of reserve reviews raised the reserve and 45% lowered it. [Prior audit response][response] · [Reserve diagnostics][runoff]

The strongest evidence comes from the direction and scale of specific relationships. The default book's frequency relative to the national comparison was 1.14× for bodily injury, 1.15× for property damage liability, 1.36× for collision, and 1.14× for comprehensive. Corresponding severities were 0.96×, 1.05×, 0.98×, and 0.99×. These are calibration targets on selected definitions and tolerances. The validator's 2022 accident-year loss ratio was 93.1% on default and 78.6% on seed 101, while 2026 showed 67.3% and 69.8% at the common valuation date. The spread matters when using one seed to teach annual profitability, and the 2026 figures include case development only through the extract date. [Benchmark definitions][benchmarks] · [Dataset limitations][limitations]

The independent motor portfolio has a different product mix, currency, period and exposure definition. It supports directional comparisons. Chicago synthetic urban vehicles claim 1.11× the book average versus 1.14× in the external portfolio. Periods with a claim end about 1.44× as often as periods without one in the default synthetic data and 1.45× in the real portfolio, using each book's published comparison method. The same shared-factor frequency model has held-out Gini about 0.087 on the default synthetic book and 0.222 on the real comparator. Correcting the point-in-time attributes in finding 1 leaves the benchmark gap essentially intact. The real book's claim-count fields show signs of repeated counts across periods. On its single 2017 cohort the Gini is 0.253. Roadside assistance accounts for roughly 23% of reported synthetic claims, so compare that segment separately when exploring differences in frequency and severity. [Comparison methodology][comparison] · [External portfolio and metadata](https://doi.org/10.17632/5cxyb5fp4f.2)

The clean audit trails, synthetic-to-synthetic calibration, limited large-loss tail and lack of observed Chicago carrier transactions limit what the book can establish. It is suitable for method development with known ground truth. External validation of model performance, coverage-specific tail calibration and fraud detection require other data. The fraud outcomes here are simulated administrative labels. [Dataset limitations][limitations]

## 1. Historical benchmarks use the policy's latest attributes

`scripts/compare_real_data.py::load_synthetic` joins `policy.payment_plan` and `policy.insurance_score` to every past vehicle-term. PR #24 correctly makes those policy-level fields mirror the latest issued term. A refresh or plan change on a later term still changes the benchmark inputs for earlier terms. A holdout grouped by policy controls policy overlap across the split, while the historical feature join still leaks future information within each policy. The README figures likewise use a policy-level score for historical claim analysis, and the renewal report groups offers on the policy's latest plan. The validator's expected loss-ratio summary by plan uses the same snapshot. [Comparison code][cmp1] · [README figures][figures] · [Validator summary][valsummary]

| Difference from term-level join | Default | Seed 101 |
| --- | ---: | ---: |
| Vehicle-terms with positive exposure | 371,261 | 371,603 |
| Vehicle-terms with wrong installment flag | 15,616 | 15,422 |
| Vehicle-terms with wrong insurance-score band | 23,114 | 23,586 |
| Earned car-years with wrong installment flag | 7,702 | 7,596 |
| Shared-factor installment frequency relativity, current → by term | 1.066 → 1.074 | 1.074 → 1.059 |
| Shared-factor held-out claim Gini, current → by term | 0.0869 → 0.0868 | 0.0837 → 0.0833 |

**Implementation and acceptance.** Use `policy_term_id` for historical score and plan, and `expiring_policy_term_id` when grouping renewal offers by the customer's existing plan. Keep channel on `policy` where it is constant. Use an explicit missing-score category via pandas' string dtype and `fillna`. On pinned pandas, `astype(str).replace("nan", "no score")` leaves actual missing values. Add a fixture where a later term changes plan and crosses a score-band boundary. An earlier term's features and the expiring-term grouping should be identical before and after the later term is added. Refresh the comparison and README diagnostics after the join changes. This can ship as an analytics-only fix.

## 2. Leases continue years past maturity

`autoins/simulate.py` raises a leased vehicle's random trade hazard for a term containing or following maturity. The event planner can choose any day in that term, and survivors remain leased. The maturity date produces no separate return, extension or buyout event. `truth.amortized_balance` then holds the residual amount indefinitely after the final installment, and the claim developer still treats a vehicle in the leased state as a lessor's loss payee. Separately, `_add_vehicles` calls `draw_ownership` without the `acquired=True` condition used on replacements, so it can originate a new lease on an older additional vehicle while pricing the lease as a share of its price new. [Trade timing][leaseevent] · [Added vehicles][leaseadd] · [Ownership draws][ownership] · [Amortization and gap][loan]

| Observed lease measure | Default | Seed 101 |
| --- | ---: | ---: |
| Leased-at-extraction vehicles with observed coverage | 1,877 | 1,887 |
| Exposure end over 1 year after recorded maturity | 251 | 244 |
| Exposure end over 2 years after recorded maturity | 87 | 86 |
| Longest exposure beyond recorded maturity | 1,761 days | 1,739 days |
| Lease originated on an additional vehicle over 1 model-year age | 150 of 173 | 142 of 162 |

Exposure ends are exclusive and clipped to January 1, 2027. Lease maturity follows the generator's completed-month rule. The additional-vehicle cohort requires a `Vehicle Added` exposure change on the loan-start date and excludes linked replacements. Default vehicle `676883` has a recorded maturity of March 7, 2022 and exposure through December 31, 2026. Seed 101 vehicle `855962` has a 36-month lease beginning March 7, 2021, and claim `312310` paid \$308.62 in gap on a November 12, 2026 loss, more than two years after maturity. The earlier audit corrected lease pricing and the ACV cap, and these records expose a separate contract lifecycle issue. [Previous review response][response]

**Implementation and acceptance.** Give maturity a dated outcome with a return/trade, buyout, or time-limited extension. An owned buyout clears the lessor and lease gap from the effective date. A financed buyout creates a separate financing contract. Let the contract state on the loss date drive gap and payees. Keep pre-maturity trade and early return possible and use the same acquisition rule for additions and replacements, unless used-car leases receive explicit terms. Test a policy spanning maturity, a collision before and after a buyout, and an extension that stops exactly at its end. Include the original financing record or a dated history for cases where the latest status alone cannot verify an older settlement.

## 3. Special investigation outcomes can use future claim records

`autoins/claim_files.py::siu_files` chooses `Partial Denial` from features paid or closed by the extract valuation date and independently dates the decision from referral plus a random investigation duration. It can place the decision before the unpaid feature closed or even opened. The corresponding validator tests the final extract's paid and unpaid features, so a correctly dated close with a future-derived outcome passes. [SIU implementation][siu] · [Current rule][siuval]

Replaying `claim_status_history` by `status_date, status_id` through each investigation close and using positive loss disbursements through the same day, I found 10 of 25 default partial denials and 6 of 17 on seed 101 with no closed-unpaid feature at decision time. A claim feature can plausibly finish administrative work after a coverage decision, so that comparison alone is a chronology flag. The decisive default example is claim `270811`. Its SIU file shows partial denial on September 9, 2025. The only ultimately unpaid feature, BI feature `474800`, opened on June 25, 2026 and closed on December 3, 2026. A controlled fixture with 100 identical referrals and a later BI feature changed 29 already-closed SIU outcomes at their original dates when I extended the observation window to include that feature. [Dictionary and intended semantics][dictionary]

**Implementation and acceptance.** Derive the result from evidence available by the SIU decision date. If a determination can precede administrative closure, store a dated determination on the feature for the replay to use. Otherwise derive a qualifying date from claim events and defer the partial denial until it has support. Test the same claim at two cutoffs with a feature opening after the prior cutoff, plus an investigator departure before the decision. A finalized outcome and its decision date should stay fixed when future evidence is appended.

To reproduce the investigation in a controlled fixture, create 100 referrals on day 100, with a paid collision feature opened on day 90. Call `siu_files` with seed 1 and valuation day 399. Run it again at day 700 with an additional BI feature per claim, opened on day 400 and eventually closed unpaid. Keep the investigator employed throughout both windows. Check that decisions already closed on days 115–206 are identical at both cutoffs. [Existing investigation tests][siutest]

## 4. Catastrophe treaty sizing omits booked endorsements

`reinsurance.in_force_premium` uses annualized new-business or renewal premium to size the layer and allocate its premium across companies. It now includes reinstated terms that are on risk at inception. It ignores booked endorsement changes on those same terms. This is consistent with the dictionary's specific description of its formula. The realism gap is calling that formula annual premium in force, which implies the booked rate for the vehicles and coverages carried at the cutoff. [Reinsurance code][xol] · [Treaty dictionary][dictionary]

Holding the same set of on-risk terms and companies fixed, I converted each eligible endorsement from remaining-term premium to a full-term rate using `term days / days remaining at endorsement effective date`, then annualized it using `12 / term_months`. The net increase was \$580k–\$813k across the four default treaty renewals and \$637k–\$894k on seed 101. This is a sensitivity calculation under the current booking-date convention, with waived premium reflected as booked.

| Build and treaty | Current subject premium | Including booked changes | Retention current → revised | Limit current → revised |
| --- | ---: | ---: | ---: | ---: |
| Default XOL-2023 | \$35.129m | \$35.709m | \$880k → \$890k | \$3.50m → \$3.60m |
| Default XOL-2026 | \$50.774m | \$51.586m | \$1.30m → \$1.30m | \$5.10m → \$5.20m |
| Seed 101 XOL-2023 | \$34.847m | \$35.484m | \$870k → \$890k | \$3.50m → \$3.50m |
| Seed 101 XOL-2025 | \$45.778m | \$46.539m | \$1.10m → \$1.20m | \$4.60m → \$4.70m |

**Implementation and acceptance.** Define whether the treaty is priced from current annualized exposure or contracts' premium at issuance. For current exposure, replay each term's booked changes through the cutoff and then apply annualization. Maintain booking and effective date guards for backdated changes, and use the same active-term filter for additions and returns. Check a two-company fixture with a vehicle addition, a removal processed after cutoff, a pending renewal, and a reinstated term. Then verify the shared layer and the company cessions independently. If inception premium is the intended proxy, describe it that way and publish the approximation. [Current validator][xolval]

## 5. Coverage-level IBNR allocates pure physical-damage endorsements to liability

`reserving.coverage_shares` adds up the coverage rates of every exposure row rated by the booking date, then applies the resulting average proportions to the entire premium transaction. Successive versions of the same risk can therefore both influence a split. More importantly, if only physical damage changes, the split still moves part of the transaction into Injury and Property Damage Liability. This keeps total earned premium tied to the general ledger while moving the denominator of each coverage group's reported loss ratio and Bornhuetter–Ferguson estimate. [Coverage-group allocation][reserving] · [Bulk reserve dictionary][dictionary]

I selected endorsements labeled `Coverage Change` where the exposure rows opening versus closing on the effective date have zero Injury and PD Liability rate changes. I then required the prorated physical damage rate change to match the written transaction within \$0.021. This conservative selection produced 1,668 default endorsements and 1,617 on seed 101. On default, \$53,876.85 of \$94,911.14 in absolute written changes was allocated outside physical damage. On seed 101, the figures were \$50,541.03 of \$89,193.07. Default transaction `3431623` wrote \$273.46 for a \$325.12 full-term physical-damage rate change and allocated about \$130.41 of that amount elsewhere. The dollar amounts measure premium allocation. The effect on carried IBNR requires rerunning the reserve calculation.

**Implementation and acceptance.** Attribute each booked leg using coverage-specific before-and-after changes on the same timing basis as `tables._transactions`. Use the exposure actually written for inception, the deltas for endorsements, and the appropriate reversals for cancellations and reinstatements. Preserve the sum to the cent, including a convention for allocating any waiver or rounding residual. Add a fixture with a collision-only change, another with offsetting movements between two coverage groups, and a backdated change processed after month-end. A zero total written adjustment can still contain offsetting coverage movements, so decide whether to keep explicit booked legs for those. Reconcile across groups by company and month and compare historical IBNR separately from the ledger total. [Premium transaction construction][transactions]

## 6. Benchmark time buckets mix term start, accident year, and term length

The benchmark's persistence section describes consecutive calendar years, but it aggregates vehicle-terms by `policy_term.effective_date.year` and sends every claim for that term to that year. About 31% of positive-cost claims in both seeds are mapped to a year other than their calendar year of loss. Separately the severity section labeled as annual vehicle-year costs mixes 6- and 12-month terms. In the default book 16,918 of its 25,465 positive-cost rows were six-month vehicle-terms. These choices affect the comparison grain, even where the headline changes little. [Year assignment][cmp1] · [Persistence and severity calculations][cmp2]

| Benchmark | Default, current → calendar-year replay | Seed 101, current → calendar-year replay |
| --- | ---: | ---: |
| Positive-cost claims in a different year under term-start grouping | 8,379 of 26,585 | 8,463 of 26,918 |
| Persistence pairs | 95,346 → 93,870 | 95,982 → 94,318 |
| Next-year frequency ratio after a claim | 1.233 → 1.251 | 1.286 → 1.282 |
| Cost share of the top 1% of rows with a positive-cost claim | 19.69% → 19.47% | 18.91% → 18.75% |

**Implementation and acceptance.** Split each exposure interval at January 1, attach claims by `claim.loss_date`, and use that grain for synthetic calendar-year comparisons. Label any retained term-start series as such. For severity, show a full-year exposure sensitivity and preserve the observed window on both datasets. Test a July-to-June term with a claim in March and a December loss reported in January. The calendar query should assign those losses by accident date and conserve total coverage days and losses.

## Run the checks

Use a clean checkout of the audited commit. These are new output directories.

```sh
git fetch origin main
git worktree add --detach ../audit-3aa2fcf 3aa2fcfd75b470eabdd9f879e70a494acc03ea2d
cd ../audit-3aa2fcf
python -m pip install -r requirements.txt
python generate.py --out ../book-default
python generate.py --seed 101 --out ../book-101
python validate.py --out ../book-default
python validate.py --out ../book-101
python -m unittest discover -s tests
python scripts/compare_real_data.py --synthetic ../book-default
python scripts/reserve_diagnostics.py ../book-default ../book-101 --markdown
```

For the most direct SIU trace, join `siu_referral` to `claim_feature` by `claim_id` and display `open_date` and `close_date` for default claim `270811`. For the counts, select `Partial Denial` investigations and join the last feature status through `siu_referral.closed_date`. A qualifying feature has status `Closed` and no positive `Loss` disbursement through the same date, excluding check reissues and unclaimed-property remittances. For the year replay, prorate half-open exposure intervals to each calendar year, use days divided by 365.25, keep persistence pairs with at least 0.9 car-years in the first year and positive exposure the next, and count positive net incurred claims by loss year. For the remaining checks, save the following block as `audit_replay.py` and run it from the repository root against either generated book.

```python
"""Run from the repository root with python audit_replay.py PATH_TO_GENERATED_BOOK."""
import sys
from pathlib import Path
from types import SimpleNamespace
import numpy as np
import pandas as pd

sys.path.insert(0, str(Path.cwd()))
from autoins import reserving, reinsurance
from scripts import compare_real_data as benchmark

book = Path(sys.argv[1])
def read(table):
    return pd.read_csv(book / (table + ".csv"), low_memory=False)

term = read("policy_term").set_index("policy_term_id")
policy = read("policy").set_index("policy_id")
ex = read("exposure")
tx = read("premium_transaction")
k = "policy_term_id"
v = "insured_vehicle_id"
effective = pd.to_datetime(tx.effective_date)
issued = pd.to_datetime(tx[k].map(term.effective_date))
expires = pd.to_datetime(tx[k].map(term.expiration_date))
booked = effective.where(effective >= pd.to_datetime(tx.processed_date), pd.to_datetime(tx.processed_date))
annual = 12 / tx.policy_id.map(policy.term_months)

# 1. Compare inception-only and currently booked annual rates on identical live terms.
for year in range(2023, 2027):
    cutoff = pd.Timestamp(year - 1, 12, 31)
    on = (booked <= cutoff) & (expires > cutoff)
    decisions = tx[on & tx.transaction_type.isin(["Cancellation", "Reinstatement"])].copy()
    last = decisions.assign(booked=booked).sort_values(["booked", "transaction_id"]).groupby(k).tail(1)
    on &= ~tx[k].isin(last.loc[last.transaction_type == "Cancellation", k])
    start = on & tx.transaction_type.isin(["New Business", "Renewal"])
    change = on & tx.transaction_type.eq("Endorsement") & tx[k].isin(tx.loc[start, k])
    original = (tx.written_premium[start] * annual[start]).sum()
    delta = tx.written_premium[change] * annual[change] * ((expires-issued)/(expires-effective))[change]
    revised = original + delta.sum()
    print(year, "subject premium", round(original, 2), round(revised, 2),
          "retentions", *[reinsurance.round_figure(0.025*x) for x in (original, revised)])

# 2. Physical-damage-only changes with an independently reconciled written amount.
periods = reserving.Periods(SimpleNamespace(start=np.datetime64("2022-01-01"), valuation_day=1825))
shares = reserving.coverage_shares(periods, {"premium_transaction": tx, "exposure": ex}, periods.day(booked))
groups = reserving.GROUPS
for group, (_, columns) in reserving.COVERAGE_GROUPS.items():
    ex[group] = ex[columns].sum(axis=1)
def boundary(date):
    return ex.rename(columns={date: "day"}).groupby([k, "day"])[groups].sum()
change = boundary("coverage_start_date").sub(boundary("coverage_end_date"), fill_value=0)
prorata = (expires-effective)/(expires-issued)
audit = tx.assign(other_share=shares[:,0]+shares[:,1], prorata=prorata).join(change, on=[k,"effective_date"])
pure = audit[(audit.transaction_type == "Endorsement") & (audit.change_reason == "Coverage Change")
             & (audit.written_premium != 0) & (audit.Injury.abs() < 0.001)
             & (audit["Property Damage Liability"].abs() < 0.001)
             & ((audit["Physical Damage"]*audit.prorata-audit.written_premium).abs() <= 0.021)]
print("physical only", len(pure), "cross-group dollars, absolute",
      round((pure.written_premium*pure.other_share).abs().sum(), 2))

# 3. Verify that a lease has actual observed cover well past its contractual maturity.
leases = read("insured_vehicle").query("ownership == 'Leased'").merge(read("answer_key/insured_vehicle_truth"), on=v)
start = pd.to_datetime(leases.loan_start_date)
month = start.dt.to_period("M") + leases.loan_term_months.astype(int)
leases["maturity"] = month.dt.to_timestamp() + pd.to_timedelta(np.minimum(start.dt.day-1, month.dt.days_in_month), unit="D")
end = pd.to_datetime(ex.coverage_end_date).clip(upper=pd.Timestamp("2027-01-01"))
begin = pd.to_datetime(ex.coverage_start_date).clip(lower=pd.Timestamp("2022-01-01"))
observed = end[end > begin].groupby(ex[v]).max().rename("end")
lease = leases.join(observed, on=v).dropna(subset=["end"])
days = (lease.end-lease.maturity).dt.days
print("leases observed, past 1y, past 2y, longest days", len(lease), (days>365).sum(), (days>730).sum(), days.max())

# 4. Refit the published policy holdout on each term's own attributes.
s, extra = benchmark.load_synthetic(book)
fixed = s.copy()
t = term.reindex(s.term_id).set_axis(s.index)
fixed["installments"] = np.where(t.payment_plan == "Paid in Full", "N", "Y")
fixed["score_band"] = pd.cut(t.insurance_score, [-np.inf,600,700,800,np.inf], right=False,
                             labels=["<600","600-699","700-799","800+"]).astype("string").fillna("no score")
print("vehicle-terms, installment flag changes, score band changes", len(s),
      (s.installments != fixed.installments).sum(), (s.score_band.fillna("no score") != fixed.score_band).sum())
for name, frame in [("published",s), ("by term",fixed)]:
    gini, _, _, beta = benchmark.glm_holdout(frame, benchmark.FACTORS)
    print(name, "shared Gini, installment relativity", round(gini,4), round(np.exp(beta["installments=Y"]),4))

# 5. Use accident dates to identify claims sent to a different year by a term-start key.
claims = extra["claims"].merge(read("claim")[["claim_id","loss_date"]], on="claim_id")
paid = claims[claims.has_cost]
print("positive-cost claims mapped to another year",
      (paid.loss_date.str[:4] != paid.term_id.map(term.effective_date.str[:4])).sum(), "of", len(paid))
```

[main]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/tree/3aa2fcfd75b470eabdd9f879e70a494acc03ea2d
[pr24]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/pull/24
[response]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/3aa2fcfd75b470eabdd9f879e70a494acc03ea2d/docs/review_response.md#L14-L44
[changelog]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/3aa2fcfd75b470eabdd9f879e70a494acc03ea2d/CHANGELOG.md#L141
[samples]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/3aa2fcfd75b470eabdd9f879e70a494acc03ea2d/scripts/make_samples.py
[validate]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/3aa2fcfd75b470eabdd9f879e70a494acc03ea2d/validate.py
[runoff]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/3aa2fcfd75b470eabdd9f879e70a494acc03ea2d/scripts/reserve_diagnostics.py
[benchmarks]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/3aa2fcfd75b470eabdd9f879e70a494acc03ea2d/docs/benchmarks.md
[limitations]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/3aa2fcfd75b470eabdd9f879e70a494acc03ea2d/docs/limitations.md
[comparison]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/3aa2fcfd75b470eabdd9f879e70a494acc03ea2d/docs/real_data_comparison.md
[cmp1]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/3aa2fcfd75b470eabdd9f879e70a494acc03ea2d/scripts/compare_real_data.py#L152-L221
[cmp2]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/3aa2fcfd75b470eabdd9f879e70a494acc03ea2d/scripts/compare_real_data.py#L383-L420
[figures]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/3aa2fcfd75b470eabdd9f879e70a494acc03ea2d/scripts/readme_figures.py#L183-L237
[valsummary]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/3aa2fcfd75b470eabdd9f879e70a494acc03ea2d/validate.py#L4144-L4150
[leaseevent]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/3aa2fcfd75b470eabdd9f879e70a494acc03ea2d/autoins/simulate.py#L1844-L1873
[leaseadd]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/3aa2fcfd75b470eabdd9f879e70a494acc03ea2d/autoins/simulate.py#L2222-L2256
[ownership]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/3aa2fcfd75b470eabdd9f879e70a494acc03ea2d/autoins/population.py#L952-L960
[loan]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/3aa2fcfd75b470eabdd9f879e70a494acc03ea2d/autoins/truth.py#L214-L257
[siu]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/3aa2fcfd75b470eabdd9f879e70a494acc03ea2d/autoins/claim_files.py#L416-L427
[siutest]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/3aa2fcfd75b470eabdd9f879e70a494acc03ea2d/tests/test_claim_files.py#L238-L310
[siuval]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/3aa2fcfd75b470eabdd9f879e70a494acc03ea2d/validate.py#L2916-L2931
[dictionary]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/3aa2fcfd75b470eabdd9f879e70a494acc03ea2d/site/dictionary/claims_finance.toml
[xol]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/3aa2fcfd75b470eabdd9f879e70a494acc03ea2d/autoins/reinsurance.py#L115-L179
[xolval]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/3aa2fcfd75b470eabdd9f879e70a494acc03ea2d/validate.py#L3654-L3673
[reserving]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/3aa2fcfd75b470eabdd9f879e70a494acc03ea2d/autoins/reserving.py#L138-L178
[transactions]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/3aa2fcfd75b470eabdd9f879e70a494acc03ea2d/autoins/tables.py#L722-L749
