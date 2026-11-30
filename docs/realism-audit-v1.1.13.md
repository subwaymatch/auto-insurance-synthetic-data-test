# Chicago auto insurance dataset realism audit

**Coding-agent handoff · November 29, 2026 · v1.1.13 · commit `a698d00891f3691ca21c2114dc26e4a915dcb587`**

The dataset is now in strong shape for teaching portfolio loss ratios, earned-premium and general-ledger tie-outs, claim reserving, billing reconciliation, statutory underwriting rules, and directional pricing analysis. All five defects from the `v1.1.12` audit were resolved in PR #21, and all 215 validator checks pass across two independent 43,368-policy builds. What remains are edge-case chronology leaks in the DriveCheck telematics module (which was not updated to use `removal_known` and `cancel_known`), pre-inception timing and dictionary contradictions on the retained-salvage endorsement path introduced in PR #21, fatal third-party and passenger claim checks issued directly to deceased individuals rather than their estates, an ordering gap for replacement cars arriving on a renewal date, and `customer_contact` deduplication/suppression rules keyed to backdated `cancel_date` rather than `processed_date`. Exact multi-seed counts, record traces, causal code lines, paired-fixture acceptance criteria, and verified SQLite reproduction queries follow. [Audited source][src] · [Data release][release] · [Previous audit][prior]

## What the latest fixes achieved

I fast-forwarded `main` to `origin/main` and verified that `HEAD`, `origin/main`, `v1.1.13`, and `latest` all point to `a698d00891f3691ca21c2114dc26e4a915dcb587` with a clean working tree. Release archive SHA-256 digests matched `SHA256SUMS.txt`. Using Python `3.12.16`, NumPy `2.5.3`, pandas `3.0.5`, and PyArrow `26.0.1`, all 105 unit tests passed with zero warnings. I regenerated two full books covering January 1, 2022 through December 31, 2026 (`seed 20250101` and `seed 101`). Every one of the 34 operational CSVs and nine answer-key CSVs in the regenerated default seed matched the published `v1.1.13` release archives byte for byte.

| Measure | Default seed 20250101 | Seed 101 |
|---|---:|---:|
| Policies | 43,368 | 43,368 |
| Combined content hash | `0c7f9c9ced41ba29` | `dbec253450113d56` |
| Operational / answer-key hashes | `09a27aa08890cf22` / `186239648aa441fb` | `589b71231b75f56c` / `f5287706d61632fd` |
| Earned car-years | 175,623 | 174,265 |
| Earned premium | \$213.96m | \$208.81m |
| Claims / coverage features | 23,184 / 40,845 | 22,366 / 39,072 |
| Overall net incurred loss ratio, excluding LAE | 72.9% | 69.8% |
| Annualized policy retention | 81.5% | 81.3% |
| Repository validator | 215 / 215 passed | 215 / 215 passed |

All five defects reported in the `v1.1.12` audit hold under independent SQL verification on both books:

- **Retained-salvage first bills (`v1.1.12` Finding 1).** `_salvage_at_renewal` now tracks `salvage_known` (`claim.report_date`). Across 151 default and 147 alternate renewals where the loss was reported by `rating_date`, physical damage was removed at issuance; across 29 default and 41 alternate renewals reported after `rating_date`, `policy_term.written_premium`, the `Renewal` transaction, and installment 1 were all written and billed with physical damage included before an endorsement removed it. Finding 2 below addresses the remaining pre-inception rating-date and endorsement-booking anomalies on that new path.
- **Last-car total losses reported after renewal (`v1.1.12` Finding 2).** Across all 21 default and 16 alternate expiring terms whose backdated last-car cancellation was reported after `renewal_effective_date`, renewal outcomes were decided from the policy as known at renewal (`21 Renewed` in the default book; `14 Renewed` and `2 Insured Did Not Renew` in seed 101). Accepted renewals were issued, billed, and subsequently canceled effective day 1 (`cancel_date = effective_date`, returning 100% of written premium) once the claim was reported. Finding 1A and Finding 5A address side effects of these voided renewals in `telematics_enrollment` and `customer_contact`.
- **Cross-coverage claimant identity (`v1.1.12` Finding 3).** Bodily injury claimants are now numbered after all injured occupants of the insured car (`claimant_number` collisions between an insured `MED` driver and a third-party `BI` claimant dropped from 90 and 76 claims to **0 and 0** across 287 and 279 claims having both coverages), and `payments.claimant_person` keys unnamed people consistently within each claim.
- **Injury coding vs. ultimate payment (`v1.1.12` Finding 4).** `claims._injury_detail` now codes `injury_type` from underlying harm (`gross`) rather than zeroing severity when `paid == 0`. Non-soft-tissue injury features with zero ultimate payment rose from `0` and `0` to **166 of 1,295** (`90` Fracture, `71` Laceration, `5` Head or Spinal Injury) in the default book and **138 of 1,146** in seed 101. Among live open or reopened features with no loss paid yet, non-soft-tissue codes now include unpaid outcomes (`19` of `229` in the default book; `11` of `171` in seed 101). Finding 3 below covers fatal unnamed claimants introduced by this change.
- **Conviction lookback window (`v1.1.12` Finding 5).** Court `conviction_date` is now drawn upstream in `population.conviction_days` and shared between `driver_incident` and the 36- and 12-calendar-month statutory checks under 215 ILCS 5/143.19.1 (`12` of `525` default and `19` of `513` alternate company non-renewals involved policies in force five years or more, all resting on verified statutory grounds). [Validator][validator]

## Where the book resembles real data

Rerunning `scripts/compare_real_data.py` against the Lledó–Pavía motor portfolio and `scripts/reserve_diagnostics.py` on the default `v1.1.13` build confirms strong directional realism:

- **Relativities and behavioral dynamics.** Urban claim frequency is `1.15x` the book mean (`1.14x` real). Drivers licensed under five years run at `1.36x` average frequency (`1.37x` real). Annualized policy exit is `27.1%` following a claim versus `18.1%` without (`32.5%` vs. `22.4%` real), and new-business quote conversion drops from `20.4%` before a rate increase of 5%+ to `17.0%` after (`0.83x`). Case reserves mature cleanly toward ultimate cost (`BI` later-paid-to-reserve ratio narrows from `1.87` at 0–3 months to `1.14` at 3–12 months and `1.10` past two years, with `56%` upward and `44%` downward reserve reviews).
- **Macro and Illinois benchmarks.** Over 2022–2024, average liability, collision, and comprehensive premiums per insured car-year stand at `1.04x`, `0.86x`, and `0.91x` Illinois NAIC averages (`1.04x`, `0.84x`, and `0.87x` in seed 101), with 2023 collision (`83.3%` vs. `82.6%`) and comprehensive (`88.2%` vs. `87.5%`) take-up matching Illinois closely. Like-for-like frequency against national Triple-I/ISO benchmarks is elevated as expected for a large metro area (`1.17x` BI, `1.12x` PD, `1.31x` collision at a \$500 deductible, `1.18x` comprehensive).
- **Known statistical boundaries to keep in mind.** Allowing unnamed `BI` and `UM` claimants to reach fatal full-limit losses increased the cost share of the top 1% of positive-cost vehicle-years from `16.8%` in `v1.1.12` to **`17.8%`** in `v1.1.13` (closer to, though still thinner than, the comparison portfolio's `23.8%`). A held-out Poisson GLM using only the nine shared rating factors achieves a claim-count Gini of **`0.106`** on the synthetic book (`0.127` adding US credit/MVR/territory factors; `0.186` when ranked by charged premium; `0.233` by true expected loss) versus `0.222` on the European comparison book. Older vehicles (`15+` years) have lower synthetic all-peril frequency (`0.75x`) because older owned cars drop physical-damage coverage (`1.01x` on liability-only claims). None of these statistical differences is a bug, and `docs/limitations.md` documents the underlying modeling choices clearly. [Comparison script][compare] · [Benchmarks][bench] · [Limitations][limits]

---

## 1. High · DriveCheck telematics uses backdated removal and cancellation dates before the loss is reported

While PRs #19–#21 updated `evaluate_offers`, `_issued_before_known`, `_salvage_at_renewal`, and `offer_due` to test when a write-off or backdated cancellation became known (`removal_known` / `cancel_seen`), the telematics module in `autoins/simulate.py` still tests backdated `removed_day`, `active`, and `ending` (`cancel_day`). Four concrete point-in-time defects result across both seeds:

1. **Voided renewals lose their DriveCheck discount on bills issued *before* the crash or report (`3` default and `5` seed-101 voided DriveCheck renewals).** In `simulate.run`, line 374 executes `sim.tele.end(ending[0], ending[1], "Policy Canceled", st)` — which zeroes `v["tele_disc"] = 0.0` and records `telematics_enrollment.end_date = cancel_day` — **before** line 432 executes `_issued_before_known`. When the expiring term's last-car crash is reported after `renewal_effective_date`, `_renewals` quotes the renewal with the earned DriveCheck discount, line 374 wipes that discount using the not-yet-reported cancellation, and `_issued_before_known` writes and bills the renewal without the discount.
   - *Default trace (`policy_id = 269750`):* Enrolled in DriveCheck since August 1, 2022 (`enrollment_id = 34041`). On **July 2, 2024**, `score_id = 282004` scored vehicle `853892` at `94` (`29%` earned discount), and `renewal_offer` `2092086` offered **\$413.23**. **Seventeen days later** (July 19, 2024), vehicle `853892` was totaled (`claim_id = 188049`), first reported **August 3, 2024** (after the August 1 renewal). Yet `policy_term` `2201581`, `Renewal` transaction `3087047` (`processed_date = 2024-07-02`), and Paid-in-Full `billing_invoice` `8234604` (**issued July 2, 2024 — 17 days before the crash**) wrote and billed **\$575.49** (+\$162.26, the undiscounted rate), which credit-card `receipt_id = 8467526` collected on July 22. Meanwhile `enrollment_id = 34041` ended `2024-07-20` (before the renewed term's `2024-08-01` cancellation). The same future-loss price jump hits default policies `325295` (\$613.88 offered July 17 vs. \$757.32 billed July 17 for an August 17 crash reported September 6) and `247398` (\$381.09 offered vs. \$471.30 billed), plus all five cases in seed 101 (`271899`, `316518`, `258635`, `85381`, `194750`).
2. **Scores whose discounts were applied to an issued renewal have `applied_to_policy_term_id = NULL` (`6` default and `16` seed-101 scores, including `4` and `11` on non-voided multi-car renewals).** In `_record_scores`, `applies = np.where(left | ~v["active"][car], -10 ** 9, s_all[pol])` checks `~v["active"][car]`, which is already `False` when a car was written off between `offer_date` and `renewal_effective_date` — even when `report_date > renewal_effective_date` so `_issued_before_known` wrote and billed `renewal_policy_term_id` using that score's discount (for example, default `score_id = 404693` on `policy_id = 318043`, scored `2026-09-08` at `15%`, crashed `2026-09-26`, renewed `2026-10-17` into `policy_term_id = 2562150` for \$899.08, reported `2026-12-15`).
3. **`_score_enrolled` skips enrolled cars written off before `offer_date` and reported after `offer_date` (`10` default and `7` seed-101 offers, `9` and `7` renewed).** Line 1210 selects `((v["removed_day"] < 0) | (v["removed_day"] > day))` instead of testing `removal_known`. Although `evaluate_offers` includes the car on `renewal_offer` (and `_issued_before_known` writes and bills it on the renewed term when `report_date > renewal_effective_date`), `_score_enrolled` emits no `telematics_score` row for that car and leaves it on its stale prior-term discount while scoring sibling cars on the same policy. On default `policy_id = 278778` (`offer_date = 2023-11-22`, renewal `2023-12-29`, `claim_id = 175282` loss `2023-10-09` reported `2024-01-02`), sibling car `883275` received `score_id = 249268` (`12%` discount), whereas car `883280` — despite 284 monitored days before the crash — received no score and was offered and billed on term `2102223` (`written_premium = 3926.63`) at its initial `5%` participation discount.
4. **`_programme_offer` omits the `5%` participation discount on `telematics_opt_in = 'Y'` offers for cars with a not-yet-reported write-off (`2` default and `0` seed-101 offers).** Line 1278 sets `v["tele_disc"][V] = 0.05` only on `v["active"] | (v["removed_day"] > rate_day[v["pol"]])`, leaving default offers `1996034` (`policy_id = 215819`) and `2416773` (`policy_id = 123782`) marked `telematics_opt_in = 'Y'` with `0%` discount in `renewal_premium`. [Premature `tele.end` call][tele_end] · [`_record_scores` active gate][tele_applies] · [`_score_enrolled` filter][tele_score] · [`_programme_offer` filter][tele_optin]

**Fix and acceptance.** Gate telematics scoring, opt-in discount assignment, `applied_to_policy_term_id`, and `sim.tele.end` on vehicle/policy status **as known on the rating or renewal date** (`(v["removed_day"] < 0) | (np.maximum(v["removed_day"], v["removal_known"]) > day)`), capping physical trip generation at `removed_day` if desired while still scoring monitored driving accumulated before the crash when `days_monitored >= 45`. Defer `sim.tele.end` on `T.voided` policies until after `_issued_before_known` has rated the voided renewal, and align `telematics_enrollment.end_date` with the policy's canceled coverage end (or document backdated enrollment termination explicitly after preserving the issued bill's discount). In a paired one-car DriveCheck fixture with a crash after `offer_date` and `report_date > renewal_effective_date`, `policy_term.written_premium` and installment 1 must equal `renewal_offer.renewal_premium`, and moving the future loss/report date must not alter the earlier issued bill. Update `validate.py::integrity_telematics` to check `written_premium` on voided telematics renewals and `applied_to_policy_term_id` on `_issued_before_known` renewals.

---

## 2. High · Retained-salvage renewals reported before inception leave `policy_term.rating_date` stale and collect physical-damage cash after total-loss settlement

PR #21 routed all owner-retained total losses reported after `T.rate_day` (`offer_date`, or `revised_offer_date` after a household change) through `_issued_before_known`, even when `report_date` falls **weeks before `renewal_effective_date`** (`26` of `29` post-rating retained-salvage renewals in the default seed and `39` of `41` in seed 101). While `docs/limitations.md` notes that a kept wreck in that window is adjusted by endorsement rather than a revised offer, the implementation creates two concrete chronology/dictionary defects before the renewal even starts:

1. **`policy_term.rating_date` contradicts `exposure.rating_date` and the data dictionary (`26` default and `39` seed-101 renewals; `49` default opening `exposure` rows).** In `site/dictionary/policies.toml`, `policy_term.rating_date` is defined as *"Date the term was last rated before it started, using only what was known that day."* On all `26` default and `39` alternate renewals where `t.rating_date < c.report_date <= t.effective_date` (`25` and `39` strictly before `effective_date`), the opening `exposure` rows (`endorsement_number = 0`) carry `exposure.rating_date = c.report_date` — proving the renewal *was* re-rated before it started — while `policy_term.rating_date` remains stuck at the earlier `offer_date` (or `revised_offer_date`). (Because `exposure` holds only the post-adjustment row with `collision_premium = 0` and `comprehensive_premium = 0`, the `v1.1.12` audit's SQL check also still returns `29` and `41` if run verbatim.)
2. **`tables._transactions` delays booking the salvage endorsement until `renewal_effective_date`, collecting physical-damage cash weeks after total-loss settlement (`25` default and `39` seed-101 renewals held back; `14` and `14` already settled and paid before inception).** In `tables._transactions`, `endorse["processed"]` is drawn as `endorse.day + lag` (`renewal_effective_date + lag`), applying `kn` (`report_date`) only when `kn > endorse.day`. When `report_date < renewal_effective_date`, the policy system sits on the known salvage title until the renewal starts. In **14 of 26 default** and **14 of 39 alternate** renewals, the claims department had already **paid the total-loss settlement** before `renewal_effective_date`, yet billing still collected collision and comprehensive premium for the totaled car at renewal and refunded it later. [Salvage window routing][salvage_route] · [Endorsement processed-date lag][tx_lag] · [`policy_term.rating_date` dictionary][dict_rating]

*Default trace (`policy_id = 68379`, 1-car 12-month Paid-in-Full policy):* On May 16, 2025, `Renewal` transaction `3287194` booked term `2343567` (effective June 27, 2025) for **\$859.54** (including \$247.62 of physical-damage cover on vehicle `637807`), and Paid-in-Full `invoice_id = 8897886` was issued for \$859.54 due June 27. Vehicle `637807` was totaled May 19 (`claim_id = 204869`, `owner_retained_salvage = 'Y'`), **reported May 20**, and **settled by final loss check `548799` (\$1,177.43) on May 28, 2025** (cleared June 4). Opening `exposure_id = 5514245` (`endorsement_number = 0`) records `rating_date = 2025-05-20` and `total_premium = 611.92` (`collision_premium = 0`, `comprehensive_premium = 0`), while `policy_term.rating_date` stays `2025-05-16`. Yet `Endorsement` `3313778` (-\$247.62, `Physical Damage Removed (Salvage Title)`) was not processed until **June 27, 2025** — so on **June 21, 2025** (`receipt_id = 9179798`), 24 days after Lakefront paid off the total loss, the customer's credit card paid the full **\$859.54**, followed by refund check `9216869` (-\$247.62) on July 8.

**Fix and acceptance.** Either (a) treat an owner-retained total loss reported between `offer_date` and `renewal_effective_date` like a reported write-off in that window (revising the pending renewal on `report_date`, updating `revised_offer_date` and `policy_term.rating_date`, and billing the revised premium without collecting unearned physical-damage cash), or (b) if keeping the endorsement model per `docs/limitations.md`, book the pre-inception endorsement in `tables._transactions` on `cal.spread_business(report_day + lag)` (not `renewal_effective_date + lag`) so open renewal bills are adjusted/reduced before `due_date`, and reconcile `site/dictionary/policies.toml`'s definition of `policy_term.rating_date` with `exposure.rating_date`. Test a one-car Paid-in-Full fixture where `offer_date < loss_date < report_date < total_loss_payment_date < paid_date < renewal_effective_date`: once the total loss is reported (and settled), the insurer must not collect physical-damage cash weeks later without having booked the removal.

---

## 3. Medium · Fatal injury settlements for unnamed claimants are payable directly to the deceased person (and even sent by EFT)

When PR #21 coded `injury_type` from underlying harm (`claims._injury_detail`), unnamed third-party bodily injury claimants (`BI`) and unnamed non-household uninsured/underinsured motorist passengers (`UM` with `claimant_number > 1` and `injured_driver_id` null) became eligible for `injury_type = 'Fatality'` (`9` unnamed fatal features out of `26` total fatalities in the default seed; `9` out of `17` in seed 101).

For listed policy drivers who die (`injured_driver_id` non-null), `tables.name_on` prefixes `"Estate of "` to `payee_name` after death and `payments.details` forces paper `"Check"` (`validate.py` checks both rules on deceased insureds). For **unnamed fatal claimants**, `payments.details` builds `claimant_name` without checking `injury_type == "Fatality"`, and `estate = str.startswith("Estate of ")` therefore evaluates to `False`. Across **all `8` paid unnamed fatal features (`8` checks, \$652,301.76) in the default seed** and **all `8` paid unnamed fatal features (`9` payments, \$762,500.00) in seed 101**, **100% (`17` of `17` payments, \$1,414,801.76)** omit `"Estate of "` and name the deceased individual directly as payee months or years after the fatal crash — and in seed 101, one \$100,000 wrongful-death settlement is even disbursed by **`EFT`**:

- *Default unrepresented passenger trace (`claim_id = 204097`, `claim_feature_id = 357136`):* Crash on May 4, 2025 (`UM`, `claimant_number = 4`, `injured_driver_id` null, `injury_type = 'Fatality'`). Ten months later, on March 11, 2026, final settlement check `594509` for **\$229,591.84** is payable to `Angela Reyes` (`payee_type = 'Claimant'`) rather than `Estate of Angela Reyes`.
- *Default represented BI trace (`claim_id = 135431`, `claim_feature_id = 237911`):* Fatal crash February 22, 2022; final check `544681` on May 2, 2025 for **\$100,000.00** is payable to `Samuel Montesdeoca and Henry & Reynolds, P.C.` rather than `Estate of Samuel Montesdeoca and Henry & Reynolds, P.C.`.
- *Seed 101 EFT trace (`claim_id = 160990`, `claim_feature_id = 279445`):* Fatal crash August 7, 2023; final `payment_id = 459322` on February 28, 2024 sends **\$100,000.00 by `EFT`** to `Cadence Schneider and Stinson & Fernandez, P.C.`.
- *Documentation contradiction on unnamed `UM` passengers (`2` default features: `308728` on `claim_id = 175778` and `357136` on `claim_id = 204097`):* `docs/limitations.md` (lines 182–184) states that *"passengers from outside the household are not people the data follows: they can be among a claim's unnamed claimants, **but are never shown killed**,"* contradicting `claims.py` line 276 (`own = ((cvg == "UM") & (f.claimant == 1)) | (cvg == "MED")`), which caps `UM` injuries below `Fatality` only for `claimant == 1` or listed drivers. [Unnamed claimant payee naming][payee_name] · [Estate EFT gate][estate_eft] · [`UM` fatality cap][um_fatal] · [Limitations statement][limits_fatal]

**Fix and acceptance.** Prefix `"Estate of "` to `claimant_name` on features where `injury_type == "Fatality"` (so both `Claimant` and `Claimant and Attorney` payees name the estate and automatically trigger the existing `~estate` paper-check rule in `payments.py` line 363). Decide whether unnamed `UM` passengers (`claimant_number > 1`, `injured_driver_id` null) may be coded `Fatality`; either cap all `UM` features without `death == True` at `Head or Spinal Injury` to match `docs/limitations.md`, or update `docs/limitations.md` to match `claims.py`. Extend `validate.py`'s estate payee and check-only assertions to cover every `Loss` payment to a non-vendor payee on a `Fatality` feature (`BI` and `UM`), while allowing pre-death `MED` reimbursements when a listed driver dies days after the crash.

---

## 4. Lower volume · Replacement vehicles arriving on a renewal effective date miss DriveCheck enrollment for the entire term

Both `site/dictionary/policies.toml` (`telematics_enrollment`) and `site/dictionary/vehicles_exposure.toml` (`exposure.telematics_enrolled`) specify that DriveCheck enrollment covers every vehicle on the policy at the start of an enrolled term, and that a vehicle added or replaced mid-term enters monitoring at the next renewal on the `5%` participation discount.

In `simulate.run`, `_score_enrolled` (`simulate.py` line 360 / line 1234) enrolls `~v["tele_on"]` vehicles **before** `_pending_arrivals` (`simulate.py` line 414 / line 1716) adds replacement vehicles whose purchase date falls on the renewal `effective_date` (`arrive == s_all[pp]`, which start on `endorsement_number = 0` with `added_date = effective_date`). In **`4` opening `exposure` rows in the default seed** (`exposure_id` `4862449`, `5156060`, `5269457`, `5996200`) and **`1` in seed 101** (`exposure_id = 4927295`), a replacement car present on day 1 of an active DriveCheck renewal term (`endorsement_number = 0`) is rated with `telematics_enrolled = 'N'` and `telematics_discount_pct = 0` for the entire 6- or 12-month term, generating no `telematics_score` rows until a second renewal. `validate.py` (line 656) missed these rows because it filtered `first_rows = risk[(risk["endorsement_number"] == 0) & (risk["telematics_enrolled"] == "Y")]` without checking that all `endorsement_number = 0` rows on an actively enrolled term have `telematics_enrolled == "Y"`. [`_score_enrolled` call order][score_order] · [`_pending_arrivals` on renewal start][pending_arrivals] · [Validator filter][val_tele_e0]

*Default trace (`policy_id = 114071`, `enrollment_id = 8617` active from `2019-06-15` through valuation):* Vehicle `900883` was totaled June 2, 2024 (`removed_date = 2024-06-03`), and replacement vehicle `987246` arrived on June 15, 2024 — the effective date of 12-month renewal `policy_term_id = 2179730`. On `endorsement_number = 0`, sibling vehicle `708747` (`exposure_id = 5156046`) carried `telematics_enrolled = 'Y'` (`22%` discount), while vehicle `987246` (`exposure_id = 5156060`) carried `telematics_enrolled = 'N'` and `0%` discount (\$840.57) for a full year, receiving its `5%` participation discount only at the June 15, 2025 renewal (`exposure_id = 5501492`, \$816.31).

**Fix and acceptance.** Enroll replacement vehicles instantiated on `s_all` in `_pending_arrivals` (`v["tele_on"] = True`, `v["tele_since"] = s_all`, `v["tele_disc"] = 0.05`) whenever the policy holds an active enrollment (`sim.tele.eid[pp] >= 0`), or run the new-vehicle enrollment step after `_pending_arrivals`. Tighten `validate.py::integrity_telematics` to assert that on every term where `telematics_enrollment` is active on `effective_date` (and `end_date` is null or `> offer_date`), **every** `endorsement_number = 0` exposure row has `telematics_enrolled == 'Y'`.

---

## 5. Lower volume · `customer_contact` duplicates `Cancellation Confirmation` on voided renewals and suppresses notices using backdated `cancel_date`

Two defects in `tables._communications` affect the policy-level `customer_contact` log (`contact_id, contact_method, policy_id, contact_date, purpose`):

1. **Duplicate `Cancellation Confirmation` contacts on the same day (`16` duplicate pairs in the default seed and `9` in seed 101).** Because `customer_contact` has no `policy_term_id` column, `Policy Change Confirmation` (`tables.py` line 719) deduplicates `(pol, day)` so simultaneous endorsements on one policy produce a single confirmation. `Cancellation Confirmation` (`tables.py` lines 716–717) omits `.drop_duplicates()`, so whenever a late-reported last-car write-off cancels the expiring term and voids the renewed term on the same `processed_date` (16 of 21 voided renewals in the default seed; 9 of 14 in seed 101), the policyholder receives two identical rows on the same date and channel (for example, default `policy_id = 269750` rows `CM002319879` and `CM002319885`, both `2024-08-05`, `Email`, `Cancellation Confirmation`).
2. **Retroactive suppression of pre-report confirmations and past-due notices (`12` default and `15` seed-101 `Policy Change Confirmation` rows; `1` default and `6` seed-101 `Past Due Notice` rows).** Lines 744–748 suppress `Notice of Cancellation`, `Policy Change Confirmation`, and `Past Due Notice` whenever `c.day >= ended`, where `ended = terms[terms.cancel_day >= 0].groupby("pol").cancel_day.max()` is the **backdated `cancel_date`** rather than the `processed_date` when the cancellation was booked (`validate.py` lines 1601–1606 repeat the same `max(cancel_date)` test). Consequently:
   - Earlier mid-term endorsements (`effective_date < cancel_date`) whose clerical keying (`processed_date`) fell on or after a later or backdated `cancel_date` *before* the cancellation itself was processed lose their `Policy Change Confirmation` (`12` default and `15` alternate transactions — e.g., default `policy_id = 247014`, `Address Change` `transaction_id = 2558028` effective `2022-02-25` and processed `2022-03-11`, erased because a subsequent cancellation took effect `2022-03-08` though not processed until `2022-03-18`).
   - Late-paid non-EFT installments that accrued a \$10 `late_fee` while a backdated cancellation was still unreported lose their `Past Due Notice` (`1` default and `6` alternate bills — e.g., seed-101 `policy_id = 260716`, `invoice_id = 8349342` due `2024-11-10` and paid `2024-11-26` with a \$10 late fee while the `2024-09-10` write-off cancellation was unreported until `2025-02-10`; default `policy_id = 208037`, `invoice_id = 6406097` due `2022-02-26` and paid `2022-03-09` with a \$10 late fee before the `2022-03-09` cancellation booking). [`Cancellation Confirmation` emission][cc_dup] · [Backdated `moot` filter][cc_moot] · [Validator contact check][val_cc]

**Fix and acceptance.** Deduplicate `Cancellation Confirmation` by `(pol, day)` before drawing `contact_method` (matching `Policy Change Confirmation`), and compute `end_of` in both `tables._communications` and `validate.py` from the date the policy's final cancellation was **known/booked** (`np.maximum(cancel_day, booked_processed_day)`) rather than the backdated `cancel_day` (while still suppressing simultaneous last-car removal endorsements booked on the same day as the policy's own cancellation). Verify in a backdated-cancellation fixture that notices legitimately triggered before `cancel_processed_date` remain in `customer_contact` and none appear after `cancel_processed_date`.

---

## Reproduction

Run from a clean checkout with the pinned dependencies (`numpy==2.5.3`, `pandas==3.0.5`, `pyarrow==26.0.1`). All five SQL queries below were executed directly against the published `chicago-auto-insurance-answer-key-v1.1.13.sqlite` archive (`seed 20250101`) and an identically loaded SQLite database for regenerated `seed 101`. [Release downloads][release] · [Pinned dependencies][requirements]

```bash
git fetch origin main
git switch --detach a698d00891f3691ca21c2114dc26e4a915dcb587
python -W default -m unittest discover -s tests
for seed in 20250101 101; do
  python generate.py --seed "$seed" --out "work/audit-$seed"
  python validate.py --out "work/audit-$seed"
done
python scripts/compare_real_data.py --synthetic work/audit-20250101
python scripts/reserve_diagnostics.py work/audit-20250101
```

**1 · DriveCheck telematics chronology (`3, 6, 10, 2` in default seed; `5, 16, 7, 0` in seed 101).** Counts voided DriveCheck renewals with stripped discounts or premature `end_date`, renewed scores with null `applied_to_policy_term_id`, unscored offered write-offs, and undiscounted `telematics_opt_in = 'Y'` offers.

```sql
SELECT
  (SELECT COUNT(*)
   FROM policy_term AS t
   JOIN renewal_offer AS o ON o.renewal_policy_term_id = t.policy_term_id
   JOIN telematics_enrollment AS e ON e.policy_id = t.policy_id
     AND e.enrollment_date < t.effective_date
     AND (e.end_date IS NULL OR e.end_reason = 'Policy Canceled')
   WHERE t.cancel_date = t.effective_date
     AND (t.written_premium > o.renewal_premium + 0.01 OR e.end_date < t.cancel_date)) AS voided_tele_terms,
  (SELECT COUNT(*)
   FROM telematics_score AS s
   JOIN renewal_offer AS o ON o.policy_id = s.policy_id AND o.offer_date = s.period_end_date
   JOIN insured_vehicle AS v ON v.insured_vehicle_id = s.insured_vehicle_id
   JOIN claim AS c ON c.insured_vehicle_id = s.insured_vehicle_id
                  AND DATE(c.loss_date, '+1 day') = v.removed_date
   WHERE o.outcome = 'Renewed' AND c.report_date > o.renewal_effective_date
     AND s.applied_to_policy_term_id IS NULL) AS null_applied_scores,
  (SELECT COUNT(*)
   FROM renewal_offer AS o
   JOIN insured_vehicle AS v ON v.policy_id = o.policy_id
   JOIN claim AS c ON c.insured_vehicle_id = v.insured_vehicle_id
                  AND c.policy_term_id = o.expiring_policy_term_id
   JOIN telematics_enrollment AS e ON e.policy_id = o.policy_id
     AND e.enrollment_date < o.offer_date
     AND (e.end_date IS NULL OR e.end_date > o.offer_date)
   WHERE v.removal_reason IN ('Total Loss', 'Destroyed or Stolen')
     AND DATE(c.loss_date, '+1 day') = v.removed_date
     AND v.removed_date <= o.offer_date AND c.report_date > o.offer_date
     AND o.underwriting_decision = 'Renew') AS unscored_offered_cars,
  (SELECT COUNT(*)
   FROM renewal_offer AS o
   JOIN insured_vehicle AS v ON v.policy_id = o.policy_id
   JOIN claim AS c ON c.insured_vehicle_id = v.insured_vehicle_id
                  AND c.policy_term_id = o.expiring_policy_term_id
   WHERE o.telematics_opt_in = 'Y'
     AND v.removal_reason IN ('Total Loss', 'Destroyed or Stolen')
     AND DATE(c.loss_date, '+1 day') = v.removed_date
     AND v.removed_date <= o.offer_date AND c.report_date > o.offer_date) AS undiscounted_optins;
```

**2 · Pre-inception retained-salvage renewals (`26, 26, 25, 14` in default seed; `39, 39, 39, 14` in seed 101).** Counts renewals where a kept total loss was reported after `policy_term.rating_date` and on or before `renewal_effective_date`, with stale `policy_term.rating_date`, endorsement booking held until inception, and total-loss claims already settled and paid before inception.

```sql
SELECT COUNT(*) AS reported_by_inception,
       SUM(e.rating_date > t.rating_date AND e.rating_date <= t.effective_date) AS term_rating_stale,
       SUM(c.report_date < o.renewal_effective_date
           AND p.processed_date >= o.renewal_effective_date) AS held_until_inception,
       SUM(EXISTS (
         SELECT 1 FROM claim_payment AS cp
         WHERE cp.claim_feature_id = f.claim_feature_id
           AND cp.payment_type = 'Loss' AND cp.amount > 0
           AND cp.payment_date < o.renewal_effective_date
       )) AS settled_before_inception
FROM claim AS c
JOIN claim_feature AS f USING (claim_id)
JOIN renewal_offer AS o ON o.expiring_policy_term_id = c.policy_term_id
JOIN policy_term AS t ON t.policy_term_id = o.renewal_policy_term_id
JOIN exposure AS e ON e.policy_term_id = t.policy_term_id
                  AND e.insured_vehicle_id = c.insured_vehicle_id
                  AND e.endorsement_number = 0
JOIN premium_transaction AS p ON p.policy_term_id = t.policy_term_id
                             AND p.transaction_type = 'Endorsement'
                             AND p.change_reason = 'Physical Damage Removed (Salvage Title)'
WHERE f.coverage_code IN ('COLL', 'COMP') AND f.total_loss = 'Y'
  AND f.owner_retained_salvage = 'Y' AND o.outcome = 'Renewed'
  AND c.report_date > t.rating_date AND c.report_date <= o.renewal_effective_date;
```

**3 · Fatal injury loss payees (`8` unnamed payments / \$652,301.76 in default seed; `9` unnamed payments / \$762,500.00 including `1` EFT in seed 101 — `0` to an estate).** Compares listed policy drivers against unnamed `BI` and `UM` claimants on `Fatality` features.

```sql
SELECT f.coverage_code,
       f.injured_driver_id IS NOT NULL AS listed_driver,
       COUNT(DISTINCT f.claim_feature_id) AS paid_features,
       COUNT(p.payment_id) AS loss_payments,
       ROUND(SUM(p.amount), 2) AS total_paid,
       SUM(p.payee_name LIKE 'Estate of %') AS to_estate,
       SUM(p.payee_name NOT LIKE 'Estate of %') AS to_deceased_person,
       SUM(p.payment_method = 'EFT') AS paid_by_eft
FROM claim_feature AS f
JOIN claim_payment AS p USING (claim_feature_id)
WHERE f.injury_type = 'Fatality' AND p.payment_type = 'Loss' AND p.amount > 0
  AND p.payee_type != 'Vendor'
GROUP BY f.coverage_code, listed_driver
ORDER BY listed_driver, f.coverage_code;
```

**4 · Replacement vehicles arriving on a renewal date without DriveCheck (`4` rows in default seed; `1` row in seed 101).** Returns all `endorsement_number = 0` exposure rows left at `telematics_enrolled = 'N'` while an enrollment is active.

```sql
SELECT e.exposure_id, e.policy_id, e.policy_term_id, e.insured_vehicle_id,
       v.added_date, v.replaces_insured_vehicle_id,
       n.enrollment_id, n.enrollment_date,
       e.telematics_enrolled, e.telematics_discount_pct
FROM exposure AS e
JOIN policy_term AS t USING (policy_term_id)
JOIN insured_vehicle AS v USING (insured_vehicle_id)
JOIN telematics_enrollment AS n ON n.policy_id = e.policy_id
  AND n.enrollment_date <= t.effective_date
  AND (n.end_date IS NULL OR n.end_date > t.effective_date)
WHERE e.endorsement_number = 0 AND e.telematics_enrolled = 'N';
```

**5 · Customer-contact duplicates and backdated suppression (`16, 12, 1` in default seed; `9, 15, 6` in seed 101).** Counts duplicate `Cancellation Confirmation` contacts on voided renewals, suppressed `Policy Change Confirmation` contacts for earlier endorsements booked before cancellation processing, and suppressed `Past Due Notice` contacts on late-paid invoices charged a \$10 late fee.

```sql
SELECT
  (SELECT COUNT(*) FROM (
     SELECT policy_id, contact_date, contact_method, purpose
     FROM customer_contact WHERE purpose = 'Cancellation Confirmation'
     GROUP BY 1, 2, 3, 4 HAVING COUNT(*) > 1
   )) AS duplicate_cancel_confirmations,
  (SELECT COUNT(*)
   FROM premium_transaction AS pt
   JOIN (
     SELECT t.policy_id, MAX(t.cancel_date) AS max_cancel_date,
            MAX(c.processed_date) AS max_cancel_proc
     FROM policy_term AS t
     JOIN premium_transaction AS c ON c.policy_term_id = t.policy_term_id
                                  AND c.transaction_type = 'Cancellation'
     WHERE t.cancel_date IS NOT NULL
     GROUP BY t.policy_id
   ) AS pc USING (policy_id)
   WHERE pt.transaction_type = 'Endorsement'
     AND pt.effective_date < pc.max_cancel_date
     AND pt.processed_date >= pc.max_cancel_date
     AND pt.processed_date < pc.max_cancel_proc
     AND NOT EXISTS (
       SELECT 1 FROM customer_contact AS cc
       WHERE cc.policy_id = pt.policy_id
         AND cc.purpose = 'Policy Change Confirmation'
         AND JULIANDAY(cc.contact_date) BETWEEN JULIANDAY(pt.processed_date)
                                            AND JULIANDAY(pt.processed_date) + 4
     )) AS suppressed_change_confirmations,
  (SELECT COUNT(*)
   FROM policy_term AS t
   JOIN premium_transaction AS c ON c.policy_term_id = t.policy_term_id
                                AND c.transaction_type = 'Cancellation'
   JOIN billing_invoice AS i ON i.policy_term_id = t.policy_term_id
   WHERE t.cancel_date IS NOT NULL AND i.late_fee = 10.0
     AND DATE(i.due_date, '+5 days') >= t.cancel_date
     AND DATE(i.due_date, '+9 days') < c.processed_date
     AND NOT EXISTS (
       SELECT 1 FROM customer_contact AS cc
       WHERE cc.policy_id = t.policy_id AND cc.purpose = 'Past Due Notice'
         AND cc.contact_date >= i.due_date
     )) AS suppressed_past_due_notices;
```

[src]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/tree/a698d00891f3691ca21c2114dc26e4a915dcb587
[release]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/releases/tag/v1.1.13
[prior]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/a698d00891f3691ca21c2114dc26e4a915dcb587/docs/realism-audit-v1.1.12.md
[validator]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/a698d00891f3691ca21c2114dc26e4a915dcb587/validate.py#L1754-L1861
[compare]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/a698d00891f3691ca21c2114dc26e4a915dcb587/scripts/compare_real_data.py
[bench]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/a698d00891f3691ca21c2114dc26e4a915dcb587/docs/benchmarks.md
[limits]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/a698d00891f3691ca21c2114dc26e4a915dcb587/docs/limitations.md
[tele_end]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/a698d00891f3691ca21c2114dc26e4a915dcb587/autoins/simulate.py#L373-L374
[tele_applies]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/a698d00891f3691ca21c2114dc26e4a915dcb587/autoins/simulate.py#L1175-L1177
[tele_score]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/a698d00891f3691ca21c2114dc26e4a915dcb587/autoins/simulate.py#L1209-L1210
[tele_optin]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/a698d00891f3691ca21c2114dc26e4a915dcb587/autoins/simulate.py#L1277-L1282
[salvage_route]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/a698d00891f3691ca21c2114dc26e4a915dcb587/autoins/simulate.py#L521-L527
[tx_lag]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/a698d00891f3691ca21c2114dc26e4a915dcb587/autoins/tables.py#L633-L638
[dict_rating]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/a698d00891f3691ca21c2114dc26e4a915dcb587/site/dictionary/policies.toml#L35
[payee_name]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/a698d00891f3691ca21c2114dc26e4a915dcb587/autoins/payments.py#L295-L300
[estate_eft]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/a698d00891f3691ca21c2114dc26e4a915dcb587/autoins/payments.py#L361-L363
[um_fatal]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/a698d00891f3691ca21c2114dc26e4a915dcb587/autoins/claims.py#L276-L281
[limits_fatal]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/a698d00891f3691ca21c2114dc26e4a915dcb587/docs/limitations.md#L182-L185
[score_order]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/a698d00891f3691ca21c2114dc26e4a915dcb587/autoins/simulate.py#L360
[pending_arrivals]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/a698d00891f3691ca21c2114dc26e4a915dcb587/autoins/simulate.py#L1715-L1718
[val_tele_e0]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/a698d00891f3691ca21c2114dc26e4a915dcb587/validate.py#L656-L660
[cc_dup]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/a698d00891f3691ca21c2114dc26e4a915dcb587/autoins/tables.py#L715-L717
[cc_moot]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/a698d00891f3691ca21c2114dc26e4a915dcb587/autoins/tables.py#L744-L748
[val_cc]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/a698d00891f3691ca21c2114dc26e4a915dcb587/validate.py#L1601-L1606
[requirements]: https://github.com/subwaymatch/auto-insurance-synthetic-data-test/blob/a698d00891f3691ca21c2114dc26e4a915dcb587/requirements.txt
