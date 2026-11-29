# Chicago auto insurance dataset realism audit

**Coding-agent handoff · November 28, 2026 · v1.1.12 · commit `936ac8c58011bc48cadda594c48ba8bf08819bc3`**

The book is credible for teaching portfolio loss ratios, earned premium, billing reconciliation, and broad risk relationships. Two renewal paths still use a loss the insurer learns about later. Fix those first if students will reconstruct what the insurer knew on a given day. For claims exercises, the largest systematic issue is that an injury category can reveal whether a feature will ever pay. The rows behind each finding, their impact, and regression criteria follow. [Audited source][src] · [Data release][release] · [Previous audit][prior]

## What the latest fixes achieved

A fast-forward-only update of the clean checkout reported it was up to date. I verified that HEAD matched the remote branch and the `v1.1.12` tag. I regenerated two full books from that commit, covering January 1, 2022 through December 31, 2026. All 34 operational and nine answer-key CSVs in the default build matched their published counterparts byte for byte. The 99 unit tests passed. The rating suite emitted one NumPy invalid-divide warning. Python was 3.13.5, NumPy 2.5.3, and pandas 3.0.5.

| Measure | Default seed 20250101 | Seed 101 |
|---|---:|---:|
| Policies | 43,368 | 43,368 |
| Combined content hash | `fd98210cf77e83ca` | `d7222a17a76d0047` |
| Earned car-years | 175,340 | 173,788 |
| Earned premium | $213.58m | $208.62m |
| Claims / coverage features | 23,104 / 40,468 | 22,418 / 39,128 |
| Overall net incurred loss ratio, excluding loss adjustment expense | 71.4% | 71.0% |
| Annualized policy retention | 81.6% | 81.4% |
| Repository validator | 212 / 212 passed | 212 / 212 passed |

Three results from PR #20 are worth preserving.

- The validator traced 45 and 25 renewals that were issued with a subsequently removed vehicle and adjusted after the report. I independently checked the previous audit's policy `250999`. Transaction `2535983` wrote its March 15 renewal for $1,070.65 on February 4. Transaction `2561285` returned $412.60 on March 16, effective March 15. Finding 1 concerns a vehicle the owner **keeps**.
- Eight terms per seed met the validator's strict test for a backdated cancellation whose report came after the entire offer window. All 16 had an offer. Finding 2 concerns what happens when the renewal date itself passes before the report.
- All 517 and 488 company nonrenewal **decisions** recorded a reason, operator, and incident. Thirteen decisions in each book concerned policies at least five years old. An offer's underwriting decision and its final outcome are separate fields. Finding 5 concerns a driver who was eligible for review under a conviction-date calculation. [PR #20 response][response] · [Validator][validator]

## Where the book resembles real data

I reran the repository's comparison with the Lledó–Pavía motor portfolio. Urban claim frequency was 1.14 times each book's own average. Drivers licensed under five years had 1.31 times average frequency in the synthetic book and 1.37 times in the comparison book. Customer exit rates were 27.2% with a claim and 18.0% without in the synthetic comparison, against 32.5% and 22.4% in the real one. The claim–retention relationship was a calibration target. [Comparison method][compare] · [Real portfolio][real]

Two gaps matter when choosing an exercise. The costliest 1% of positive-cost vehicle-periods accounted for 16.8% of synthetic cost and 23.8% of real cost. A claim-frequency model using the shared factors scored 0.106 on the held-out synthetic claim-count Gini and 0.222 on the real one. The comparison portfolio has different products, liability limits, years, and a documented repeated-period claim-count problem. Those differences limit what can be inferred about a Chicago insurer. On a closer geographic comparison, default liability, collision, and comprehensive premiums per insured car-year were 1.04, 0.86, and 0.90 times the Illinois benchmarks over 2022–2024. Collision claim frequency was 1.33 times the national comparison under the repository's $500-deductible definition. The book supports teaching the direction of effects. Local predictive accuracy and extreme-loss calibration remain unverified. [Benchmarks and definitions][bench] · [Comparison results][comparison]

## 1. High · An owner-retained wreck changes a renewal bill before the loss is reported

In 40 default and 37 alternate retained-loss cases, the first renewal bill and the renewal transaction predated the claim report, and the renewed car had zero collision and comprehensive premium. In **32 and 33** of those cases even the first bill predated the **loss**. In two and four the renewal itself took effect before the report. These are timing screens. Customers can independently change coverage at renewal, so the counts do not measure a dollar error. The implementation supplies the causal evidence. It sets the retained-title flag when simulating the loss, and `_renewal_changes` strips cover from every flagged car before issuance, without testing the report date. [Retained-title assignment][retained] · [Coverage changes][changes] · [Issuance adjustment][issuance]

Default policy `271888` shows the sequence on a single car, `856659`. Its expiring exposure carried $137.53 of collision premium and $131.11 of comprehensive premium. On January 17, 2024, offer `2023105` quoted $526.24. The paid-in-full invoice `7899707`, issued the **same day**, billed $239.16. The car was lost February 27, renewed February 29 with both premiums at zero, and claim `179374` was reported March 12. The offer has no revision date. The offered and invoiced totals are observed amounts. A counterfactual premium requires replaying any ordinary coverage elections.

**Fix and acceptance.** Give retained salvage a date when the insurer learns the car's status. First notice is the earliest defensible bound for the current model. Keep the original issue, bill, and coverages reproducible from the information available on their dates. Record a later revision or transaction when the modeled contract calls for it. Test a one-car paid-in-full policy with ordinary coverage elections fixed. Move first notice from before issue to between issue and inception to after inception. Moving a future loss or report must leave the earlier issued bill identical. Reconcile all three cases to the premium and billing ledgers.

## 2. High · A last-car cancellation suppresses a renewal that would already have taken effect

The default book has 18 offers and seed 101 has 16 where the insurer approved renewal, the last car's total loss led to a backdated cancellation, and first notice arrived **after** the renewal effective date. All 34 ended `Canceled Before Renewal` with no renewed term. I replayed the unmodified simulator and inspected the actual customer decision draws. **17 of 18 and 16 of 16** met its acceptance threshold. Those 33 are the cases in which the simulator's own customer choice favors issuance. None has a renewal bill or a subsequent reversal for the omitted term. [Offer outcome assignment][outcomes]

On policy `132456`, the insurer offered renewal September 29, 2022. The car was lost October 3 and renewal was due October 30. Claim `158792` was first reported March 29, 2023. The insurer processed cancellation transaction `2797922` that day, effective October 4, 2022. Offer `1818928` has no renewed term, even though its stay draw was 0.413457 against an acceptance probability of 0.950172. A retrospective effective cancellation explains the ultimate absence of physical exposure. It cannot explain why a billing system would omit the intervening issuance at the time.

**Fix and acceptance.** Resolve the customer's decision using the policy as known when the renewal takes effect. Preserve an accepted issuance, the bill and any cash activity legitimately generated before the report. Record the subsequent cancellation or reversal on the date processed, with the appropriate effective date. Test both an accepting and a declining customer with the same loss and report dates. Include a first notice before inception as a control. Check the as-of ledger on the day before the report and the final ledger after it. The physical loss should still end exposure on the wrecked car.

## 3. Medium · One claimant number can identify two different injured people

The dictionary describes injury claimants as numbered within the claim. In **90 default and 76 alternate claims**, an at-fault driver has a medical-payments feature and a separate bodily-injury liability claimant has the same number. Both features received a positive loss payment. Aggregating injury histories by the documented pair `(claim_id, claimant_number)` merges the insured driver's injuries with someone else's. [Claimant-number definition][claimant] · [BI and UM assignment][bi] · [Medical-payments assignment][med]

On claim `133593`, the insured driver was 100% at fault. Medical-payments feature `231857`, claimant 1, paid $2,000 to Stacey Richardson, driver `377892`. Bodily-injury feature `231847`, also claimant 1, paid $43,103.45 jointly to Evangelina Campos and her attorney. Both payments can be appropriate. The collision is in the identity key.

**Fix and acceptance.** Give each injured person a stable identifier within the claim and use it across coverage features where the person is the same. If the intended model only numbers claimants within coverage, say so in the dictionary and remove all assumptions of cross-coverage identity from downstream code. The payee generator currently keys unnamed people by claim and claimant number. Test one injured driver plus a third party, and one driver with both medical-payments and uninsured-motorist features. The first pair must stay distinguishable and the second pair must remain linkable. [Payee identity assignment][payees]

## 4. Medium · Injury coding gives away the ultimate payment outcome

All **3,168 default and 2,978 alternate** bodily-injury, uninsured-motorist, and medical-payments features with zero ultimate indemnity were coded `Soft Tissue`. Every other injury category had a positive ultimate payment (1,063 and 1,066 features). This shortcut matters on live files. Among open or reopened bodily-injury features with a non-soft-tissue code and no net loss payment yet, **156 of 156 and 168 of 168** ultimately paid. A student can make that prediction from one operational column. Soft-tissue injuries themselves include both paying and zero-payment claims.

The injury generator derives severity from damages, then forces the severity score to its lowest level whenever eventual indemnity is zero. Liability, coverage, or another party's payment can determine whether this insurer pays, independently of the injury. The extract lacks a matched real-world target for the size of this effect. [Injury coding][injury]

**Fix and acceptance.** Code injury from the modeled harm and facts available at the chosen observation date. Model denial, withdrawal, and policy limits separately. Preserve genuinely precautionary allegations and the existing fatality/driver-death checks. In a paired fixture, hold a documented fracture fixed and change the liability or coverage disposition. Both files should retain the fracture when only one ultimately pays. Recompute this contingency table and the injury severity, zero-payment and loss-ratio benchmarks.

## 5. Lower volume · The mature-policy review dates a conviction from the offense

The serious-conviction rule checks `incident_date > offer_date - 1095 days`. The published reason refers to a conviction within 36 months. The Illinois statute measures the conviction window from notice. The generator creates `conviction_date` later, while building the output tables. The validator repeats the incident-date test. [Underwriting rule][grounds] · [Conviction date generation][convictions] · [215 ILCS 5/143.19.1(e)(5)][il]

Default offer `2301664` was evaluated October 29, 2025. Driver `460573` had two known, in-window at-fault accidents and therefore met the company's base review rule. The DUI offense was October 15, 2022, the conviction November 30, and the insurer knew of it December 5. The offense fell outside the window and the conviction fell inside it. Holding the other modeled grounds fixed, applying the calendar conviction test added this one eligible offer in the default book and zero in seed 101. Eligibility permits review. The company's discretionary decision and the legality of renewing this policy are separate questions.

**Fix and acceptance.** Generate the court date once upstream, share it with underwriting and the driver record, and retain the `known_date <= notice_date` gate. Use calendar months for the applicable statutory windows. Test an offense outside the window with a conviction inside, a conviction the carrier learns about after notice, and a leap-year boundary. Verify eligibility before drawing the discretionary company decision.

## Reproduction

Run from the root of a separate checkout with the pinned dependencies. Choose a fresh output directory for each book. The release's **answer-key SQLite** archive includes both the operational tables and `claim_feature_truth`, so all SQL below can also run in that one database. [Release downloads][release] · [Pinned dependencies][requirements]

```bash
git fetch origin main
git rev-parse FETCH_HEAD
git switch --detach 936ac8c58011bc48cadda594c48ba8bf08819bc3
python -m pip install -r requirements.txt
python -m unittest discover -s tests
for seed in 20250101 101; do
  python generate.py --seed "$seed" --out "work/audit-$seed"
  python validate.py --out "work/audit-$seed"
done
python scripts/compare_real_data.py --synthetic work/audit-20250101
```

**1 · Retained cars.** The result counts cases with a renewal transaction and first installment both recorded before report, and no physical-damage premium on the car's opening renewal row.

```sql
SELECT COUNT(*) AS before_report,
       SUM(i.issue_date < c.loss_date) AS billed_before_loss,
       SUM(o.renewal_effective_date < c.report_date) AS in_force_before_report
FROM claim AS c
JOIN claim_feature AS f USING (claim_id)
JOIN renewal_offer AS o ON o.expiring_policy_term_id = c.policy_term_id
JOIN exposure AS e ON e.policy_term_id = o.renewal_policy_term_id
                  AND e.insured_vehicle_id = c.insured_vehicle_id
JOIN billing_invoice AS i ON i.policy_term_id = e.policy_term_id
JOIN premium_transaction AS p ON p.policy_term_id = e.policy_term_id
WHERE f.coverage_code IN ('COLL','COMP') AND f.total_loss = 'Y'
  AND f.owner_retained_salvage = 'Y' AND o.outcome = 'Renewed'
  AND e.endorsement_number = 0 AND e.collision_premium = 0
  AND e.comprehensive_premium = 0 AND i.installment_number = 1
  AND p.transaction_type = 'Renewal'
  AND p.processed_date < c.report_date AND i.issue_date < c.report_date;
```

**2 · Last-car cancellations.** This returns the 18 default or 16 alternate offer IDs. To reproduce customer draws, run `refdata.load(cfg)`, `population.build(cfg, ref)`, then `simulate.run(cfg, ref, pop)` with the same seed. Sort `res.offers` by `offer_day, pol` and the public offers by `renewal_offer_id`. Verify offer dates, outcomes and non-null published probabilities against the replay (rounded to four decimals). For the returned IDs, count `u_stay < p_accept` on the corresponding simulator rows.

```sql
SELECT DISTINCT o.renewal_offer_id, c.claim_id, c.report_date,
       o.renewal_effective_date, o.outcome, o.renewal_policy_term_id
FROM claim AS c
JOIN claim_feature AS f USING (claim_id)
JOIN insured_vehicle AS v USING (insured_vehicle_id)
JOIN policy_term AS t ON t.policy_term_id = c.policy_term_id
JOIN renewal_offer AS o ON o.expiring_policy_term_id = t.policy_term_id
WHERE f.coverage_code IN ('COLL','COMP') AND f.total_loss = 'Y'
  AND f.owner_retained_salvage = 'N' AND v.removal_reason = 'Total Loss'
  AND t.cancel_reason = 'Insured Request' AND t.cancel_date = v.removed_date
  AND o.underwriting_decision = 'Renew'
  AND c.report_date > o.renewal_effective_date;
```

**3 · Claimant identity.** Positive loss payments on both features provide a conservative screen. Inspect named payees and the insured driver's ID for individual cases.

```sql
WITH paid AS (
  SELECT DISTINCT claim_feature_id FROM claim_payment
  WHERE payment_type = 'Loss' AND amount > 0
)
SELECT COUNT(DISTINCT c.claim_id) AS claims
FROM claim AS c JOIN claim_feature AS b USING (claim_id)
JOIN claim_feature AS m ON m.claim_id = b.claim_id
                       AND m.claimant_number = b.claimant_number
WHERE c.at_fault = 'Y' AND b.coverage_code = 'BI' AND m.coverage_code = 'MED'
  AND m.injured_driver_id = c.involved_driver_id
  AND b.claim_feature_id IN (SELECT claim_feature_id FROM paid)
  AND m.claim_feature_id IN (SELECT claim_feature_id FROM paid);
```

**4 · Injury labels.** Use the answer key for the audit target. The predictor in this check comes from the operational feature table.

```sql
SELECT f.injury_type, COUNT(*) AS features,
       SUM(k.ultimate_paid_loss = 0) AS never_paid,
       SUM(k.ultimate_paid_loss > 0) AS ultimately_paid
FROM claim_feature AS f JOIN claim_feature_truth AS k USING (claim_feature_id)
WHERE f.coverage_code IN ('BI','UM','MED')
GROUP BY f.injury_type ORDER BY f.injury_type;
```

**5 · Conviction window.** Inspect the offer and all three dated records for the default example.

```sql
SELECT o.offer_date, o.outcome, i.incident_id, i.description,
       i.incident_date, i.conviction_date, i.known_date
FROM renewal_offer AS o JOIN driver AS d ON d.policy_id = o.policy_id
JOIN driver_incident AS i ON i.driver_id = d.driver_id
WHERE o.renewal_offer_id = 2301664 AND d.driver_id = 460573
  AND i.known_date <= o.offer_date
ORDER BY i.incident_date;
```

I ran all five SQL blocks against the published v1.1.12 answer-key database and checked the alternate seed against its regenerated CSVs. The two seeds establish recurrence for findings 1–4. Finding 5 is a boundary case in the default seed.

After the fixes, rerun both books and retain the ledger, exposure, and prior-release regression checks. For chronology, compare original transactions **before** first notice with the corrected transactions **after** first notice. A balanced final ledger can coexist with an incorrectly dated bill. Generated IDs will move when random draws change, so use the event sequences above as fixtures.

[src]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/tree/936ac8c58011bc48cadda594c48ba8bf08819bc3
[release]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/releases/tag/v1.1.12
[real]: https://doi.org/10.17632/5cxyb5fp4f.2
[il]: https://www.ilga.gov/documents/legislation/ilcs/documents/021500050K143.19.1.htm
[prior]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/936ac8c58011bc48cadda594c48ba8bf08819bc3/docs/realism-audit-v1.1.11.md
[response]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/936ac8c58011bc48cadda594c48ba8bf08819bc3/docs/review_response.md
[validator]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/936ac8c58011bc48cadda594c48ba8bf08819bc3/validate.py#L1604
[compare]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/936ac8c58011bc48cadda594c48ba8bf08819bc3/scripts/compare_real_data.py
[bench]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/936ac8c58011bc48cadda594c48ba8bf08819bc3/docs/benchmarks.md
[comparison]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/936ac8c58011bc48cadda594c48ba8bf08819bc3/docs/real_data_comparison.md
[retained]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/936ac8c58011bc48cadda594c48ba8bf08819bc3/autoins/simulate.py#L749
[changes]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/936ac8c58011bc48cadda594c48ba8bf08819bc3/autoins/simulate.py#L2017
[issuance]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/936ac8c58011bc48cadda594c48ba8bf08819bc3/autoins/simulate.py#L485
[outcomes]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/936ac8c58011bc48cadda594c48ba8bf08819bc3/autoins/simulate.py#L1427
[claimant]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/936ac8c58011bc48cadda594c48ba8bf08819bc3/site/dictionary/claims_finance.toml#L38
[bi]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/936ac8c58011bc48cadda594c48ba8bf08819bc3/autoins/truth.py#L629
[med]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/936ac8c58011bc48cadda594c48ba8bf08819bc3/autoins/truth.py#L683
[payees]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/936ac8c58011bc48cadda594c48ba8bf08819bc3/autoins/payments.py#L286
[injury]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/936ac8c58011bc48cadda594c48ba8bf08819bc3/autoins/claims.py#L253
[grounds]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/936ac8c58011bc48cadda594c48ba8bf08819bc3/autoins/simulate.py#L1278
[convictions]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/936ac8c58011bc48cadda594c48ba8bf08819bc3/autoins/tables.py#L576
[requirements]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/936ac8c58011bc48cadda594c48ba8bf08819bc3/requirements.txt
