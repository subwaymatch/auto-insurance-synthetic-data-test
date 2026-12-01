# Sample CSV files

The first 100 rows of every CSV file, so the data can be browsed on GitHub without downloading anything.
They are written by `.github/workflows/samples.yml` (`scripts/make_samples.py`); do not edit them by hand.

- `synthetic/` is the default build of this repository's generator (`python generate.py`), the same data as the
  `latest` release. `synthetic/answer_key/` is the instructor answer key.
- `real_data/` is the real motor insurance portfolio kept in `real_data/` for comparison (see its README).

Rows are simply the first ones in each file, so samples of different tables do not join up: the first 100
claims belong to policies that are mostly not among the first 100 policies. Download a release for the full
data.


## synthetic

| File | Sample rows | Total rows | Columns |
|---|---|---|---|
| [`agency.csv`](synthetic/agency.csv) | 100 | 136 | 11 |
| [`agency_statement.csv`](synthetic/agency_statement.csv) | 100 | 7,828 | 7 |
| [`billing_invoice.csv`](synthetic/billing_invoice.csv) | 100 | 848,721 | 15 |
| [`billing_receipt.csv`](synthetic/billing_receipt.csv) | 100 | 864,014 | 8 |
| [`catastrophe.csv`](synthetic/catastrophe.csv) | 10 | 10 | 7 |
| [`cause_of_loss.csv`](synthetic/cause_of_loss.csv) | 17 | 17 | 2 |
| [`claim.csv`](synthetic/claim.csv) | 100 | 30,234 | 22 |
| [`claim_assignment.csv`](synthetic/claim_assignment.csv) | 100 | 30,906 | 6 |
| [`claim_feature.csv`](synthetic/claim_feature.csv) | 100 | 48,182 | 21 |
| [`claim_office.csv`](synthetic/claim_office.csv) | 6 | 6 | 3 |
| [`claim_payment.csv`](synthetic/claim_payment.csv) | 100 | 71,748 | 15 |
| [`claim_reserve_transaction.csv`](synthetic/claim_reserve_transaction.csv) | 100 | 125,175 | 8 |
| [`claim_status_history.csv`](synthetic/claim_status_history.csv) | 100 | 100,360 | 5 |
| [`claimant.csv`](synthetic/claimant.csv) | 100 | 8,690 | 6 |
| [`coverage.csv`](synthetic/coverage.csv) | 10 | 10 | 2 |
| [`customer_contact.csv`](synthetic/customer_contact.csv) | 100 | 383,664 | 5 |
| [`driver.csv`](synthetic/driver.csv) | 100 | 77,531 | 20 |
| [`driver_incident.csv`](synthetic/driver_incident.csv) | 100 | 40,724 | 9 |
| [`employee.csv`](synthetic/employee.csv) | 49 | 49 | 10 |
| [`exposure.csv`](synthetic/exposure.csv) | 100 | 455,447 | 51 |
| [`gl_account.csv`](synthetic/gl_account.csv) | 33 | 33 | 5 |
| [`gl_journal.csv`](synthetic/gl_journal.csv) | 100 | 7,510 | 10 |
| [`ibnr_estimate.csv`](synthetic/ibnr_estimate.csv) | 100 | 1,620 | 11 |
| [`insured_vehicle.csv`](synthetic/insured_vehicle.csv) | 100 | 109,748 | 28 |
| [`location.csv`](synthetic/location.csv) | 100 | 290 | 13 |
| [`policy.csv`](synthetic/policy.csv) | 100 | 43,368 | 17 |
| [`policy_producer_history.csv`](synthetic/policy_producer_history.csv) | 100 | 29,570 | 6 |
| [`policy_term.csv`](synthetic/policy_term.csv) | 100 | 196,223 | 15 |
| [`premium_transaction.csv`](synthetic/premium_transaction.csv) | 100 | 273,214 | 11 |
| [`producer.csv`](synthetic/producer.csv) | 100 | 222 | 7 |
| [`quote.csv`](synthetic/quote.csv) | 100 | 166,055 | 24 |
| [`rate_change.csv`](synthetic/rate_change.csv) | 7 | 7 | 2 |
| [`reinsurance_cession.csv`](synthetic/reinsurance_cession.csv) | 100 | 363 | 9 |
| [`reinsurance_recovery.csv`](synthetic/reinsurance_recovery.csv) | 100 | 5,896 | 7 |
| [`reinsurance_treaty.csv`](synthetic/reinsurance_treaty.csv) | 10 | 10 | 12 |
| [`renewal_offer.csv`](synthetic/renewal_offer.csv) | 100 | 170,291 | 16 |
| [`siu_referral.csv`](synthetic/siu_referral.csv) | 100 | 283 | 7 |
| [`telematics_enrollment.csv`](synthetic/telematics_enrollment.csv) | 100 | 12,433 | 8 |
| [`telematics_score.csv`](synthetic/telematics_score.csv) | 100 | 60,415 | 18 |
| [`underwriting_company.csv`](synthetic/underwriting_company.csv) | 3 | 3 | 7 |
| [`vehicle_model_year.csv`](synthetic/vehicle_model_year.csv) | 100 | 12,176 | 15 |
| [`vendor.csv`](synthetic/vendor.csv) | 100 | 685 | 8 |
| [`zip_demographics.csv`](synthetic/zip_demographics.csv) | 100 | 290 | 17 |
| [`answer_key/agency_truth.csv`](synthetic/answer_key/agency_truth.csv) | 100 | 136 | 3 |
| [`answer_key/claim_feature_truth.csv`](synthetic/answer_key/claim_feature_truth.csv) | 100 | 48,182 | 6 |
| [`answer_key/driver_truth.csv`](synthetic/answer_key/driver_truth.csv) | 100 | 77,531 | 3 |
| [`answer_key/exposure_truth.csv`](synthetic/answer_key/exposure_truth.csv) | 100 | 455,447 | 13 |
| [`answer_key/insured_vehicle_truth.csv`](synthetic/answer_key/insured_vehicle_truth.csv) | 100 | 109,748 | 9 |
| [`answer_key/location_truth.csv`](synthetic/answer_key/location_truth.csv) | 100 | 290 | 8 |
| [`answer_key/policy_truth.csv`](synthetic/answer_key/policy_truth.csv) | 100 | 43,368 | 3 |
| [`answer_key/renewal_offer_truth.csv`](synthetic/answer_key/renewal_offer_truth.csv) | 100 | 170,291 | 2 |
| [`answer_key/unreported_claim.csv`](synthetic/answer_key/unreported_claim.csv) | 100 | 101 | 10 |

## real_data

| File | Sample rows | Total rows | Columns |
|---|---|---|---|
| [`mendeley_motor_portfolio/motor_vehicle_insurance_data.csv`](real_data/mendeley_motor_portfolio/motor_vehicle_insurance_data.csv) | 100 | 105,555 | 30 |
| [`mendeley_motor_portfolio/sample_type_claim.csv`](real_data/mendeley_motor_portfolio/sample_type_claim.csv) | 100 | 7,366 | 4 |
