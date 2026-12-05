# Sample CSV files

The first 100 rows of every CSV file, so the data can be browsed on GitHub without downloading anything.
They are written by `.github/workflows/samples.yml` (`scripts/make_samples.py`); do not edit them by hand.

- `data/` is the default build of the generator on `main` (`python generate.py`), rebuilt whenever the generator
  changes there: after such a change it is newer than the `latest` release's data until the next release.
  `data/answer_key/` is the instructor answer key.
- `real_data/` is the real motor insurance portfolio kept in `real_data/` for comparison (see its README).

Rows are simply the first ones in each file, so samples of different tables do not join up: the first 100
claims belong to policies that are mostly not among the first 100 policies. Download a release for the full
data.


## data

| File | Sample rows | Total rows | Columns |
|---|---|---|---|
| [`agency.csv`](data/agency.csv) | 100 | 136 | 11 |
| [`agency_statement.csv`](data/agency_statement.csv) | 100 | 7,867 | 7 |
| [`billing_invoice.csv`](data/billing_invoice.csv) | 100 | 850,920 | 15 |
| [`billing_receipt.csv`](data/billing_receipt.csv) | 100 | 866,277 | 8 |
| [`catastrophe.csv`](data/catastrophe.csv) | 10 | 10 | 7 |
| [`cause_of_loss.csv`](data/cause_of_loss.csv) | 17 | 17 | 2 |
| [`claim.csv`](data/claim.csv) | 100 | 30,317 | 22 |
| [`claim_assignment.csv`](data/claim_assignment.csv) | 100 | 34,488 | 6 |
| [`claim_feature.csv`](data/claim_feature.csv) | 100 | 48,421 | 23 |
| [`claim_office.csv`](data/claim_office.csv) | 6 | 6 | 3 |
| [`claim_payment.csv`](data/claim_payment.csv) | 100 | 71,993 | 15 |
| [`claim_reserve_transaction.csv`](data/claim_reserve_transaction.csv) | 100 | 128,621 | 8 |
| [`claim_status_history.csv`](data/claim_status_history.csv) | 100 | 100,817 | 5 |
| [`claimant.csv`](data/claimant.csv) | 100 | 8,643 | 6 |
| [`coverage.csv`](data/coverage.csv) | 10 | 10 | 2 |
| [`customer_contact.csv`](data/customer_contact.csv) | 100 | 393,334 | 5 |
| [`driver.csv`](data/driver.csv) | 100 | 77,509 | 20 |
| [`driver_incident.csv`](data/driver_incident.csv) | 100 | 40,899 | 9 |
| [`employee.csv`](data/employee.csv) | 40 | 40 | 10 |
| [`exposure.csv`](data/exposure.csv) | 100 | 456,626 | 51 |
| [`gl_account.csv`](data/gl_account.csv) | 37 | 37 | 5 |
| [`gl_journal.csv`](data/gl_journal.csv) | 100 | 8,049 | 10 |
| [`ibnr_estimate.csv`](data/ibnr_estimate.csv) | 100 | 1,620 | 11 |
| [`insured_vehicle.csv`](data/insured_vehicle.csv) | 100 | 109,867 | 28 |
| [`location.csv`](data/location.csv) | 100 | 290 | 13 |
| [`policy.csv`](data/policy.csv) | 100 | 43,368 | 17 |
| [`policy_producer_history.csv`](data/policy_producer_history.csv) | 100 | 29,563 | 6 |
| [`policy_term.csv`](data/policy_term.csv) | 100 | 196,769 | 15 |
| [`premium_transaction.csv`](data/premium_transaction.csv) | 100 | 273,289 | 11 |
| [`producer.csv`](data/producer.csv) | 100 | 222 | 7 |
| [`quote.csv`](data/quote.csv) | 100 | 166,177 | 24 |
| [`rate_change.csv`](data/rate_change.csv) | 7 | 7 | 2 |
| [`reinsurance_cession.csv`](data/reinsurance_cession.csv) | 100 | 360 | 9 |
| [`reinsurance_recovery.csv`](data/reinsurance_recovery.csv) | 100 | 6,161 | 7 |
| [`reinsurance_treaty.csv`](data/reinsurance_treaty.csv) | 10 | 10 | 12 |
| [`renewal_offer.csv`](data/renewal_offer.csv) | 100 | 170,783 | 16 |
| [`siu_referral.csv`](data/siu_referral.csv) | 100 | 253 | 7 |
| [`telematics_enrollment.csv`](data/telematics_enrollment.csv) | 100 | 12,280 | 8 |
| [`telematics_score.csv`](data/telematics_score.csv) | 100 | 60,452 | 18 |
| [`underwriting_company.csv`](data/underwriting_company.csv) | 3 | 3 | 7 |
| [`vehicle_model_year.csv`](data/vehicle_model_year.csv) | 100 | 12,176 | 15 |
| [`vendor.csv`](data/vendor.csv) | 100 | 685 | 8 |
| [`zip_demographics.csv`](data/zip_demographics.csv) | 100 | 290 | 17 |
| [`answer_key/agency_truth.csv`](data/answer_key/agency_truth.csv) | 100 | 136 | 3 |
| [`answer_key/claim_feature_truth.csv`](data/answer_key/claim_feature_truth.csv) | 100 | 48,421 | 6 |
| [`answer_key/driver_truth.csv`](data/answer_key/driver_truth.csv) | 100 | 77,509 | 3 |
| [`answer_key/exposure_truth.csv`](data/answer_key/exposure_truth.csv) | 100 | 456,626 | 13 |
| [`answer_key/insured_vehicle_truth.csv`](data/answer_key/insured_vehicle_truth.csv) | 100 | 109,867 | 11 |
| [`answer_key/location_truth.csv`](data/answer_key/location_truth.csv) | 100 | 290 | 8 |
| [`answer_key/policy_truth.csv`](data/answer_key/policy_truth.csv) | 100 | 43,368 | 3 |
| [`answer_key/renewal_offer_truth.csv`](data/answer_key/renewal_offer_truth.csv) | 100 | 170,783 | 2 |
| [`answer_key/unreported_claim.csv`](data/answer_key/unreported_claim.csv) | 100 | 146 | 10 |

## real_data

| File | Sample rows | Total rows | Columns |
|---|---|---|---|
| [`mendeley_motor_portfolio/motor_vehicle_insurance_data.csv`](real_data/mendeley_motor_portfolio/motor_vehicle_insurance_data.csv) | 100 | 105,555 | 30 |
| [`mendeley_motor_portfolio/sample_type_claim.csv`](real_data/mendeley_motor_portfolio/sample_type_claim.csv) | 100 | 7,366 | 4 |
