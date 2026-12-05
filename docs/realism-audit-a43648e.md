# Lakefront auto insurance dataset realism audit

**Coding-agent handoff · December 5, 2026 · `main` at `a43648e774ebfa5d0d8cc51d68fcee255b5f8c2d` · unreleased follow-up to v1.1.19**

The latest build is credible for teaching personal-auto operations and for portfolio-level pricing, reserving and ledger exercises. Two full builds reproduced the hashes recorded after PR #33. Record-level checks confirm several earlier fixes, including returned-draft notices, monthly renewal due dates, new-car entry and denial reserves.

Historical billing replay still changes old receipts when later activity is added. Total-loss desk transfers can also precede the appraisal that establishes the total loss elsewhere in the generator. An underinsured motorist reserve has a narrower form of the same chronology problem. Address these before using the affected records for as-of collections models or claim-handling exercises. [Audited commit][commit] · [PR #33][pr33]

## Findings and acceptance criteria

| Priority | Finding | Evidence |
| --- | --- | --- |
| High | A later endorsement rewrites earlier receipts | Two-term fixed-input replay moved three January or February receipts and removed a March receipt from the earlier history. |
| Medium | Total-loss routing uses an appraisal proxy that fires before the actual appraisal | 2,096 of 2,438 default transfers and 2,070 of 2,345 seed-101 transfers into the total-loss unit were early, by six calendar days at the median. |
| Medium | UIM reserves can use the other insurer's payment before tender | Six features across the two books reached the eventual net cap before tender. Varying a future offset in a controlled case moved the initial reserve from $7,500 to $5,000. |
| Low | The previous audit response explains injury-only UIM claims as vehicle damage | All nine early UIM-only features across the two full runs have bodily injury classifications. |

### 1. Later billing events change already-posted receipts

**Evidence.** I ran `billing.build` twice with the same seed, two policy terms and the same working calendar. The shorter input had two renewal transactions. The longer input included one additional $50 endorsement on day 500, May 16, 2023, on term 1. I compared only receipts through March 7. The four invoices in scope kept their term, installment, issue date, due date and billed premium.

| Receipt | March 7 cutoff | July 15 cutoff viewed through March 7 |
| --- | --- | --- |
| Term 0, first installment | January 16, $100 | January 13, $100 |
| Term 1, paid-in-full renewal | January 14, $600 | January 19, $600 |
| Term 0, second installment | February 13, $105 | February 26, $115 |
| Term 0, third installment | March 2, $105 | Receipt absent by March 7 |

The third-term-row change in February includes a $10 late fee and changes both amounts and timing behind the cash and fee ledger entries. The counterfactual is at the billing entry point with controlled inputs.

**Cause.** `_schedule` can add or remove invoice rows as processed activity changes. In `billing.build`, repeated vector draws of length `len(inv)` share one sequential RNG. A changed length moves the start of all subsequent draw blocks. A future row can therefore change even an earlier invoice that retained its position. Refund and final-balance draws follow the same stream. [Billing schedule][billing-schedule] · [Receipt draws][billing-draws] · [Cash posting][ledger-cash]

**Implementation and acceptance.** Bind payment, return, redraft, collection and refund draws to stable billing-event identities and separate purposes. Use the existing rule for which invoices are issued and preserve household-level payment-method habits. The identity for an endorsement bill or refund needs to distinguish multiple same-term changes. Compare dated receipt amounts, fees, return notices and cash postings at a common cutoff after appending a future endorsement and, separately, a future cancellation. Match economic events by their source identities. Add a separate check for the stability of published business numbers if they are expected to be used for matching historical extracts.

### 2. Total-loss desk transfers precede the appraisal

**Evidence.** I replayed the raw claim events from both 43,368-policy configurations. For each transfer into office 5, I compared its date with the first internal `value_day` among that claim's collision, comprehensive or UMPD total-loss features. **2,096 of 2,438** transfers in the default book (86.0%) and **2,070 of 2,345** in seed 101 (88.3%) were early. In both books the lead was 1–13 calendar days, with a six-day median. One default file transferred January 12, 2022 and was appraised January 21. A separate 8,000-policy rehearsal showed the same pattern (414 of 459).

**Cause.** Claim development draws the actual valuation 3–10 business days after feature opening. Routing instead uses a fixed three-business-day proxy, with earlier-payment, GAP, and theft rules. The validator independently reproduces the fixed proxy. The limitations page discloses that the two clocks differ. The data dictionary describes transfer as happening when the vehicle is found a total loss, and the two clocks disagree in the simulation. The proxy advances assignment and can change the desk on the file while the appraisal and appraisal-driven reserve are still in the future. [Claim development][claim-valuation] · [Routing][routing] · [Validator][routing-validator] · [Documented assumption][timing-limits] · [Dictionary][routing-dictionary]

**Implementation and acceptance.** Route from the existing internal appraisal event. If consumers need to check this against CSVs, publish an as-of `appraisal_date` or dated valuation event. Keep theft-at-report handling and catastrophe/injury precedence. Make the validator check the recorded event, including when an appraisal leaves the reserve unchanged and therefore writes no reserve transaction. A fixture with appraisal on business day 10 must remain with its eligible field unit through business day 9. The raw replay below should then show zero early transfers.

### 3. UIM reserve caps use the tender before the claim file does

**Evidence.** A controlled underinsured motorist bodily injury fixture used a $50,000 per-person UIM limit, an opening on day 380, tender on day 410 and a $5,000 Lakefront payment on day 470. The prospective $25,000 and $45,000 offset variants produce $25,000 and $5,000 net caps respectively. The opening reserve changed from $7,500 to $5,000 under identical opening inputs and RNG seeds. In the two 43,368-policy builds, 8 of 60 and 6 of 56 UIM features still had a blank offset at valuation. Five default features and one seed-101 feature had a published reserve review at the exact eventual net cap before tender. One additional seed-101 match occurs in the simulated development after valuation. Exact matches measure prevalence of the fingerprint. The fixture establishes that the hidden offset can move a reserve.

**Cause.** `truth.uim_features` reduces each feature cap and shared accident room by ultimate third-party payments. `claims._reserve_history` uses those numbers throughout reserve development. The separate tender date is drawn later in `claims.develop` and only controls when the offset amount is visible in the operational feature CSV. An exact future payment can affect both the initial reserve and the sharing of accident room. The project's documented reserve estimates already use noisy ultimate outcomes. This finding concerns the separate mechanical cap imposed from an offset that the model says has yet to be received. [UIM loss terms][uim-truth] · [Reserve caps][reserve-caps] · [Accident room][reserve-share] · [Tender cutoff][uim-tender] · [Illinois Insurance Code §143a-2(4)][uim-statute]

**Implementation and acceptance.** Draw and store tender timing after the claim payment schedule is available and before case-reserve development. Apply the policy limits and any offset estimate supported by the file before tender, then apply the known per-person and per-accident offsets on tender. Add a review when that information changes a reserve, including where several claimants share accident room. With a fixed opening file and RNG, switching a future offset must leave pre-tender reserve transactions identical. Verify that the post-tender reserve and eventual payment respect the net limits. If the tender is to be reconstructed from the release, publish its observed date along with the amount.

### 4. Correct the explanation of early UIM-only features

The audit response describes a car without collision coverage being written off as the reason an early UIM-only file can open. In the generator, UIM is bodily injury under coverage code `UM`. Vehicle damage has separate paths. In the output, the two default and seven seed-101 UIM-only features that opened within seven days were fractures, a head or spinal injury, or a laceration. Explain the early single-feature setup in terms of first notice on an injury file. If the early-opening exception should depend on a specific known injury fact, check it explicitly instead of inferring it from absent physical-damage features. [Prior response][uim-response] · [Opening rule][claim-valuation] · [Feature production][uim-truth] · [Coverage dictionary][uim-dictionary]

## Build and regression evidence

I fast-forwarded the clean workspace checkout from `30514bc` to the fetched `origin/main`. Both run manifests record that SHA with `source_modified=false`. I used Python 3.13.5, NumPy 2.5.3, pandas 3.0.5 and the preinstalled PyArrow 26.0.1. The full builds each cover January 1, 2022 through December 31, 2026 and contain 43 operating tables and nine answer-key tables.

| Measure | Default seed 20250101 | Seed 101 |
| --- | ---: | ---: |
| Policies | 43,368 | 43,368 |
| Policy terms | 196,769 | 196,566 |
| Exposure rows | 456,626 | 454,851 |
| Earned car-years | 176,208 | 175,895 |
| Earned premium | $230.93m | $222.34m |
| Claims including roadside | 30,317 | 30,133 |
| Claim features | 48,421 | 47,797 |
| Claim payments | 71,993 | 70,360 |
| Loss and expense reserve transactions | 128,618 | 126,291 |
| Billing invoices | 850,919 | 849,257 |
| Content hash | `b2bc9cdb365df5ef` | `6b2540ed30cdd966` |
| Operating-table hash | `87929b4efb2def08` | `2f3fb034f9cb469c` |
| Answer-key hash | `6b4ffa0182210261` | `79c3cb2e11bd69e9` |
| Validator | 406 passed, 0 warnings | 406 passed, 0 warnings |

All 52 checked-in dataset CSVs under `samples/data/` match the byte prefixes of the default rebuild. The unit test run finished with 378 passed, zero skipped and zero failed across 19 modules. An independent integer-cent sum of debits minus credits was zero for every journal number, across 3,305 default journals and 3,306 seed-101 journals.

I reran all 22 output diagnostics from the prior audit. The original script needed a display-only adjustment for finding 15 because `int(NaN)` crashed when its violation set was empty. The table shows selected diagnostics using the prior script's cohorts.

| Prior audit check | Default | Seed 101 |
| --- | ---: | ---: |
| Bounced draft on an ordinary redraft with cancellation notice the same day | 5,686 / 5,686 | 5,781 / 5,782 |
| Standing non-payment cancellation with final balance within 14 days | 0 / 4,080 | 0 / 4,102 |
| Endorsements processed on December 31, 2026 | 68 | 73 |
| Second monthly renewal installment issued by first installment's due date | 0 | 0 |
| New-business initial cars at delivery mileage, up to 150 miles | 1,339 / 39,005 (3.43%) | 1,263 / 38,810 (3.25%) |
| Q4 new-business initial cars of the next model year | 172 | 163 |
| Excluded-driver collision denials opening at exactly $250 | 0 / 17 | 0 / 32 |
| Discounted renewal with a telematics score ending on the customer's opt-out date | 0 | 0 |

The longer `--valuation` test in finding 1 holds the billing input population fixed. An independent CLI generation at a different cutoff also changes the book's sampling horizon. Cross-cut comparisons need a fixed population and stable business-event identity to measure whether prior events move. [Former audit and replay][prior] · [Previously reported post-fix hashes][response]

**Release provenance.** The remote `latest` and `v1.1.19` tags both resolve to `d1dc6a4`, the release with default content hash `3e92e80f97e88422`. The samples on audited `main` match the newer build, and 40 dataset sample files differ between the two revisions. The sample README currently describes them as the same data as the `latest` release. Update that sentence to say the samples follow `main` so users can identify which edition they are comparing. [Release changelog][release-changelog] · [Sample README][sample-readme]

## How realistic are the portfolio outcomes?

The simulator produces usable teaching distributions and internally reconcilable accounts. Keep benchmark provenance attached to analyses. The national coverage targets are calibration bands, while the held-out real portfolio comparisons below test resemblance on shared factors across different markets and years. [Benchmark definitions and sources][benchmarks] · [Triple-I/ISO national table][triplei]

The net incurred accident-year loss ratio excluding LAE was **69.7%** on default and **70.6%** on seed 101, within the generator's 62–76% band. Accident-year ratios for 2022–2025 were 83.9%, 76.8%, 64.7% and 62.7% on default and 80.3%, 81.2%, 68.5% and 61.9% on seed 101. The youngest accident year, 2026, was at 66.2% and 66.6% on the two books, respectively, with further claim reporting and development still due.

| Like-for-like comparison with national | Default frequency | Seed 101 frequency | Default severity | Seed 101 severity |
| --- | ---: | ---: | ---: | ---: |
| Bodily injury | 1.16× | 1.10× | 0.95× | 0.99× |
| Property damage | 1.17× | 1.13× | 1.01× | 1.02× |
| Collision | 1.41× | 1.30× | 0.98× | 0.97× |
| Comprehensive | 1.18× | 1.23× | 1.00× | 1.02× |

All four severities are close to the national comparators. Collision frequency is the largest departure and the default is near the 1.45× tuning ceiling. The Chicago-specific share of that difference remains unmeasured.

I reran the repository's real-data comparison on both full builds. Its reference is the 2015–2018 Lledó and Pavía portfolio, a different market, product and calendar period. Gini and cost concentration describe distribution shapes. Installment and tenure figures are regression associations from the script.

| Comparable statistic | Default | Seed 101 | Real portfolio |
| --- | ---: | ---: | ---: |
| Shared-factor holdout Gini for claim count | 0.074 | 0.084 | 0.222 |
| Shared-factor holdout Gini for cost | 0.129 | 0.126 | 0.222 |
| Gini for cost ranked by premium | 0.262 | 0.248 | 0.235 |
| Installment payers' claim-frequency relativity | 1.10 | 1.12 | 1.61 |
| Tenure of 10+ years, claim-frequency relativity | 0.85 | 0.90 | 0.69 |
| Costliest 1% share, all claim-positive vehicle years | 18.7% | 18.7% | 23.8% |
| Costliest 1% share, full years only | 21.5% | 21.4% | 22.6% |

The full-year comparison narrows the upper-tail gap, so use period-complete cohorts when evaluating the tail. The reserve diagnostic's aggregate BI later-paid-to-case ratio is **1.25** at 0–3 months and **1.17** beyond two years across the two builds. The corresponding all-age ratios are **1.06** for PD, **0.96** for collision and **1.06** for comprehensive. This is coherent development for exercises and remains generator-internal evidence. The dictionary explicitly marks `claim_feature.total_loss` as an outcome available in the snapshot from opening. Treat it as a target or omit it from opening-day predictors. [Comparison method][realcompare] · [Real dataset DOI][realdata] · [Reserve diagnostic][reserve-dx] · [Total-loss field][uim-dictionary]

## Reproduction

Run from a clean checkout of the audited SHA with the pinned dependencies. For the Python blocks, save each to a temporary file and run it from the repository root with `PYTHONPATH=. python /path/to/probe.py`.

```bash
python -m pip install -r requirements.txt -r requirements-release.txt
python generate.py --out /tmp/lakefront-default
python generate.py --seed 101 --out /tmp/lakefront-101
python validate.py --out /tmp/lakefront-default
python validate.py --out /tmp/lakefront-101
python -m unittest discover -s tests -v
python scripts/compare_real_data.py --synthetic /tmp/lakefront-default
python scripts/compare_real_data.py --synthetic /tmp/lakefront-101
python scripts/reserve_diagnostics.py /tmp/lakefront-default /tmp/lakefront-101 --markdown
```

### Fixed billing and UIM inputs

The following input fixture uses two renewals with identical effective dates. The UIM `cap` and `room` values mirror the outputs of `truth.uim_features` under the two offsets. Run from the repository root.

```python
from dataclasses import replace

import numpy as np
import pandas as pd

from autoins import billing, claims, config, refdata

cfg = config.Config()
cal = refdata.load(cfg).cal
s = 376
pol = pd.DataFrame(dict(pay_plan=[2, 0], term_months=[6, 6], dom=[12, 12],
                        channel=[2, 2], stab=[0.0, 0.0]))
terms = pd.DataFrame(dict(term=[0, 1], pol=[0, 1], s=s, e=557, offer_day=s-35,
                          new_business=False, month0=12, missed_installment=-1,
                          cancel_reason=""))
tx = pd.DataFrame(dict(term=[0, 1, 1], kind=["Renewal", "Renewal", "Endorsement"],
                       day=[s, s, 500], processed=[s, s, 500], amount=[600.0, 600.0, 50.0]))
for end in (430, 560):
    bills, receipts, *_ = billing.build(
        cfg, replace(cal, valuation_day=end), pol, terms, tx[tx.processed <= end])
    bill_cols = ["term", "inst", "issue", "due", "prem"]
    rec_cols = ["term", "invoice", "day", "kind", "cents"]
    print("billing cutoff", str(cal.date(end)))
    print(bills.loc[bills.issue <= 430, bill_cols].to_string(index=False))
    rec = receipts.loc[receipts.day <= 430, rec_cols].copy()
    rec["date"] = cal.date(rec.day.to_numpy())
    print(rec.to_string(index=False))

opened, tender, close, first_pay = 380, 410, 500, 470
pays = pd.DataFrame(dict(fid=[1], kind=["Loss"], txn=["Final Payment"], day=[first_pay], amount=[5000.0]))
for offset in (25000.0, 45000.0):
    cap = 50000.0 - offset
    feature = pd.DataFrame(dict(fid=[1], occ=[1], cvg=["UM"], um_type=["Underinsured"], peril=["NAF"],
                                day=[370], nominal=[False], at_fault=[False], supp=[0.0],
                                open_day=[opened], close_day=[close], paid=[5000.0],
                                attorney_day=[claims.NO_DAY], suit_day=[claims.NO_DAY], reopen_day=[claims.NO_DAY],
                                final_close_day=[close], offset=[offset], cap=[cap], room=[100000.0-offset],
                                tender_day=[tender]))
    result = claims._reserve_history(feature, pays, cal, np.random.default_rng(7), np.random.default_rng(8))
    print("UIM offset", offset, "reserve while tender is in the future")
    print(result[result.day < tender].to_string(index=False))
```

### Appraisal, transfers and the UIM reserve replay

Use the generator's raw appraisal and tender dates since the operational CSVs omit them. Run with seed 20250101 and again with seed 101. For the smaller rehearsal set `n_policies=8000`. Setting the city flag to false affects only the choice of eligible field office before transfer. The tracked destination is office 5 in both locations.

```python
from dataclasses import replace

import numpy as np
import pandas as pd

from autoins import claims, config, payments, population, refdata, simulate

cfg = replace(config.Config(), n_policies=43_368, seed=20250101)
ref = refdata.load(cfg)
pop = population.build(cfg, ref)
res = simulate.run(cfg, ref, pop)
d = claims.develop(cfg, ref, res)
cal = ref.cal
c, f, p = d["claims"], d["features"], d["payments"]
first = p[(p.kind == "Loss") & (p.amount > 0) & ~p.txn.isin(["Void", "Reissue"])].groupby("feature_id").day.min()
last = f.assign(end=np.where(f.closed, f.status_close_day, cal.valuation_day)).groupby("claim_id").end.max().to_numpy()
first_paid = first.reindex(f.feature_id).fillna(10**9).to_numpy(dtype=np.int64)
route = payments.routing(cal, c, f, first_paid, np.zeros(len(c), dtype=bool), last)
v = f[f.cvg.isin(["COLL", "COMP", "UMPD"]) & f.total.astype(bool)].groupby("claim_id").value_day.min()
moves = route["moves"].query("office == 5")
m = moves.assign(claim_id=moves.claim + 1).join(v, on="claim_id")
early = m[m.day < m.value_day]
print("total loss desk transfers:", len(m), "early:", len(early))
if len(early):
    lead = early.value_day - early.day
    print("calendar day lead quantiles", np.quantile(lead, [0, .25, .5, .75, 1]))
e = early.head().copy()
e["transfer"], e["appraisal"] = cal.date(e.day.to_numpy()), cal.date(e.value_day.to_numpy())
print(e.to_string(index=False))

uim = f[f.um_type.eq("Underinsured")]
history = res.reserves[res.reserves.fid.isin(uim.fid) & res.reserves.rtype.eq("Loss")]
history = history.merge(uim[["fid", "tender_day", "cap"]], on="fid")
matched_cap = np.isclose(history.outstanding, history.cap) & history.outstanding.gt(0)
before_tender = history[matched_cap & history.day.lt(history.tender_day)]
observed = before_tender[before_tender.day.le(cal.valuation_day)]
print("Pre-tender cap matches, observed features:", observed.fid.nunique())
print("Pre-tender cap matches, including future development:", before_tender.fid.nunique())
```

[commit]: https://github.com/subwaymatch/lakefront-auto-insurance-dataset/commit/a43648e774ebfa5d0d8cc51d68fcee255b5f8c2d
[pr33]: https://github.com/subwaymatch/lakefront-auto-insurance-dataset/pull/33
[billing-schedule]: https://github.com/subwaymatch/lakefront-auto-insurance-dataset/blob/a43648e/autoins/billing.py#L93-L175
[billing-draws]: https://github.com/subwaymatch/lakefront-auto-insurance-dataset/blob/a43648e/autoins/billing.py#L236-L405
[ledger-cash]: https://github.com/subwaymatch/lakefront-auto-insurance-dataset/blob/a43648e/autoins/ledger.py#L370-L383
[claim-valuation]: https://github.com/subwaymatch/lakefront-auto-insurance-dataset/blob/a43648e/autoins/claims.py#L208-L234
[routing]: https://github.com/subwaymatch/lakefront-auto-insurance-dataset/blob/a43648e/autoins/payments.py#L219-L294
[routing-validator]: https://github.com/subwaymatch/lakefront-auto-insurance-dataset/blob/a43648e/validate.py#L3287-L3331
[timing-limits]: https://github.com/subwaymatch/lakefront-auto-insurance-dataset/blob/a43648e/docs/limitations.md#L238-L259
[routing-dictionary]: https://github.com/subwaymatch/lakefront-auto-insurance-dataset/blob/a43648e/site/dictionary/claims_finance.toml#L22
[uim-truth]: https://github.com/subwaymatch/lakefront-auto-insurance-dataset/blob/a43648e/autoins/truth.py#L1158-L1190
[reserve-caps]: https://github.com/subwaymatch/lakefront-auto-insurance-dataset/blob/a43648e/autoins/claims.py#L589-L669
[reserve-share]: https://github.com/subwaymatch/lakefront-auto-insurance-dataset/blob/a43648e/autoins/claims.py#L698-L785
[uim-tender]: https://github.com/subwaymatch/lakefront-auto-insurance-dataset/blob/a43648e/autoins/claims.py#L1103-L1139
[uim-statute]: https://www.ilga.gov/Legislation/ILCS/Fulltext?DocName=021500050K143a-2
[uim-response]: https://github.com/subwaymatch/lakefront-auto-insurance-dataset/blob/a43648e/docs/review_response.md#L115-L130
[uim-dictionary]: https://github.com/subwaymatch/lakefront-auto-insurance-dataset/blob/a43648e/site/dictionary/claims_finance.toml#L37-L54
[prior]: https://github.com/subwaymatch/lakefront-auto-insurance-dataset/blob/a43648e/docs/realism-audit-v1.1.19.md
[response]: https://github.com/subwaymatch/lakefront-auto-insurance-dataset/blob/a43648e/docs/review_response.md#L14-L55
[benchmarks]: https://github.com/subwaymatch/lakefront-auto-insurance-dataset/blob/a43648e/docs/benchmarks.md
[triplei]: https://www.iii.org/table-archive/21040
[realcompare]: https://github.com/subwaymatch/lakefront-auto-insurance-dataset/blob/a43648e/docs/real_data_comparison.md
[realdata]: https://doi.org/10.17632/5cxyb5fp4f.2
[release-changelog]: https://github.com/subwaymatch/lakefront-auto-insurance-dataset/blob/a43648e/CHANGELOG.md#L169
[sample-readme]: https://github.com/subwaymatch/lakefront-auto-insurance-dataset/blob/a43648e/samples/README.md#L1-L8
[reserve-dx]: https://github.com/subwaymatch/lakefront-auto-insurance-dataset/blob/a43648e/scripts/reserve_diagnostics.py
