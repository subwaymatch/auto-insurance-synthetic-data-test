"""The fixes of the audit of v1.1.15 (docs/realism-audit-v1.1.15.md): the companies' books kept by policy term, the
plan a renewal is billed on, reinstatement, tax and fees on a total loss without foresight, the renewal review's
drivers, the policy's score, crashes with an excluded driver, declines and competitors' premiums on quote
revisions, single-vehicle property damage, one injury per person, a stale cheque's housekeeping in reinsurance and
the value cap.

Run with:  python -m unittest discover -s tests"""
from __future__ import annotations

import contextlib
import io
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import validate  # noqa: E402
from autoins import config as C  # noqa: E402
from autoins import ledger, refdata, reinsurance, truth  # noqa: E402
from autoins.pipeline import generate  # noqa: E402
from autoins.refdata import Calendar  # noqa: E402

CAL = Calendar(start=np.datetime64("2022-01-01"), valuation_day=364, horizon=365)


class CompanyByTermTest(unittest.TestCase):
    """ledger.company_index: everything is the company's of the policy term it belongs to, not the policy's latest."""

    def test_a_policy_moved_at_renewal_keeps_its_earlier_terms_in_their_company(self) -> None:
        T = {"underwriting_company": pd.DataFrame({"company_id": [3, 1, 2]}),
             "policy_term": pd.DataFrame({"policy_term_id": [11, 12, 13, 21], "policy_id": [1, 1, 1, 2], "company_id": [1, 2, 3, 2]}),
             "policy": pd.DataFrame({"policy_id": [1, 2], "company_id": [3, 2]})}
        # (indexes into the companies in id order: 1, 2, 3)
        self.assertEqual(ledger.company_index(T, [11, 12, 13, 21, 11]).tolist(), [0, 1, 2, 1, 0])


class StandingCancelledTest(unittest.TestCase):
    """reinsurance.cancelled_by: a term stands cancelled on a day when its latest cancellation booked by then is not
    followed by a reinstatement booked by then."""

    def test_a_reinstated_term_is_in_force_again(self) -> None:
        tx = pd.DataFrame({"policy_term_id": [1, 1, 1, 2, 2, 3, 3, 3],
                           "transaction_type": ["Renewal", "Cancellation", "Reinstatement", "Renewal", "Cancellation",
                                                "Renewal", "Cancellation", "Reinstatement"]})
        booked = np.array([0, 50, 60, 0, 80, 0, 30, 35])
        at = lambda d: reinsurance.cancelled_by(tx, booked, d)[[0, 3, 5]].tolist()
        self.assertEqual(at(32), [False, False, True])      # term 3 cancelled on day 30, not yet reinstated
        self.assertEqual(at(40), [False, False, False])     # ... reinstated on day 35
        self.assertEqual(at(55), [True, False, False])      # term 1 cancelled on 50, not yet reinstated
        self.assertEqual(at(60), [False, False, False])     # ... reinstated on 60
        self.assertEqual(at(90), [False, True, False])      # term 2 cancelled for good

    def test_the_catastrophe_treaty_counts_a_reinstated_term_in_force(self) -> None:
        P = reinsurance.Periods(CAL)
        T = {"underwriting_company": pd.DataFrame({"company_id": [1]}),
             "policy": pd.DataFrame({"policy_id": [1, 2], "term_months": [12, 12]}),
             "policy_term": pd.DataFrame({"policy_term_id": [1, 2], "policy_id": [1, 2], "company_id": [1, 1],
                                          "effective_date": ["2022-01-10", "2022-01-10"],
                                          "expiration_date": ["2022-12-01", "2022-12-01"]}),
             "premium_transaction": pd.DataFrame({
                 "policy_id": [1, 1, 1, 2, 2], "policy_term_id": [1, 1, 1, 2, 2],
                 "transaction_type": ["New Business", "Cancellation", "Reinstatement", "New Business", "Cancellation"],
                 "effective_date": ["2022-01-10", "2022-03-01", "2022-03-01", "2022-01-10", "2022-03-01"],
                 "processed_date": ["2022-01-02", "2022-03-01", "2022-03-08", "2022-01-02", "2022-03-01"],
                 "written_premium": [1_200.0, -900.0, 900.0, 600.0, -450.0]})}
        days = P.day(["2022-02-01", "2022-03-03", "2022-03-10"])
        got = reinsurance.in_force_premium(P, T, days)[:, 0] / 100
        self.assertEqual(got.tolist(), [1_800.0, 0.0, 1_200.0])     # both, then neither, then the reinstated one


class ValueCapTest(unittest.TestCase):
    def test_no_car_is_worth_more_than_the_cap_however_clean(self) -> None:
        cal = refdata.load(C.Config()).cal
        day = np.array([200, 200, 200])                             # mid 2022, at the top of the used-car market
        value = truth.actual_cash_value(np.array([30_000.0] * 3), np.array([2022, 2022, 2015]), day, cal,
                                        factor=np.array([1.4, 0.9, 1.4]))
        self.assertAlmostEqual(value[0], 30_000 * C.NEW_VALUE_CAP)
        self.assertLess(value[1], value[0])
        self.assertLess(value[2], 30_000 * C.NEW_VALUE_CAP)
        self.assertEqual(C.NEW_VALUE_CAP, validate.NEW_VALUE_CAP)
        self.assertEqual(tuple(C.LEASE_COST), validate.LEASE_COST_RANGE)


class BookTest(unittest.TestCase):
    """A small book: the checks added for the audit pass on it, and fail on the defects the audit found."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.TemporaryDirectory()
        cfg = replace(C.Config(), n_policies=2500, seed=31, out_dir=Path(cls.tmp.name))
        cls.summary = generate(cfg)
        cls.t = validate.load(cfg.out_dir)
        cls.valuation = np.datetime64(cls.summary["valuation"])
        cls.vt = pd.read_csv(Path(cls.tmp.name) / "answer_key" / "insured_vehicle_truth.csv")

    @classmethod
    def tearDownClass(cls) -> None:
        cls.tmp.cleanup()

    def tables(self) -> dict:
        return {k: v.copy() for k, v in self.t.items()}

    def failed(self, t: dict) -> list[str]:
        """The checks of validate.integrity_audit_v1115, integrity_account_changes and integrity_reinstatement that
        fail on the tables t."""
        rep, out = validate.Report(), io.StringIO()
        with contextlib.redirect_stdout(out):
            validate.integrity_audit_v1115(rep, t, self.valuation, self.vt)
            validate.integrity_account_changes(rep, t, self.valuation)
            validate.integrity_reinstatement(rep, t, self.valuation)
        return [line.split("] ", 1)[1].split(":")[0] for line in out.getvalue().splitlines() if "[FAIL]" in line]

    def test_the_checks_pass(self) -> None:
        self.assertEqual(self.failed(self.tables()), [])

    def test_a_term_on_the_paid_in_full_plan_is_never_cancelled_for_non_payment(self) -> None:
        term, tx = self.t["policy_term"], self.t["premium_transaction"]
        nonpay = tx[(tx["transaction_type"] == "Cancellation") & (tx["change_reason"] == "Non-Payment")]
        self.assertGreater(len(nonpay), 0)
        plan = term.set_index("policy_term_id")["payment_plan"].reindex(nonpay["policy_term_id"])
        self.assertFalse((plan == "Paid in Full").any())

    def test_the_policys_score_is_its_last_terms(self) -> None:
        t = self.tables()
        pol = t["policy"]
        i = pol.index[pol["insurance_score"].notna()][0]
        pol.loc[i, "insurance_score"] = pol.loc[i, "insurance_score"] + 25          # a score ordered for an offer not taken
        self.assertTrue(any(f.startswith("a policy's company, payment plan and insurance score are its last term's") for f in self.failed(t)))

    def test_a_reserve_for_tax_and_fees_waits_for_the_purchase(self) -> None:
        t = self.tables()
        pay, res, feat, clm, veh = t["claim_payment"], t["claim_reserve_transaction"], t["claim_feature"], t["claim"], t["insured_vehicle"]
        taxed = pay.loc[pay["transaction_type"] == "Tax and Fees", "claim_feature_id"]
        if not len(taxed):
            self.skipTest("no tax and fees reimbursed in this book")
        f = taxed.iloc[0]
        fin = pay.loc[(pay["claim_feature_id"] == f) & (pay["transaction_type"] == "Final Payment"), "payment_date"].max()
        car = clm.set_index("claim_id")["insured_vehicle_id"][feat.set_index("claim_feature_id")["claim_id"][f]]
        bought = veh.loc[veh["replaces_insured_vehicle_id"] == car, "added_date"].min()
        later = res[(res["claim_feature_id"] == f) & (res["change_amount"] > 0) & (res["transaction_date"] > fin)]
        self.assertGreater(len(later), 0)
        self.assertTrue((later["transaction_date"] > bought).all())          # reserved once the purchase was shown
        # had the replacement been bought only after the reserve was set, the reserve would have foreseen it
        veh.loc[veh["replaces_insured_vehicle_id"] == car, "added_date"] = \
            (pd.Timestamp(later["transaction_date"].min()) + pd.Timedelta(days=3)).strftime("%Y-%m-%d")
        self.assertIn("a total loss is settled by the payment for the car", self.failed(t))

    def test_a_single_vehicle_crash_pays_no_body_shop(self) -> None:
        t = self.tables()
        pay, clm, feat, vend = t["claim_payment"], t["claim"], t["claim_feature"], t["vendor"]
        sv = pay.index[pay["claim_id"].isin(clm.loc[clm["cause_of_loss"] == "AF_SV", "claim_id"])
                       & pay["claim_feature_id"].isin(feat.loc[feat["coverage_code"] == "PD", "claim_feature_id"])
                       & (pay["payment_type"] == "Loss")]
        if not len(sv):
            self.skipTest("no single-vehicle property damage paid in this book")
        self.assertFalse(pay.loc[sv, "vendor_id"].map(vend.set_index("vendor_id")["vendor_type"]).eq("Body Shop").any())
        pay.loc[sv[0], ["payee_type", "vendor_id"]] = ["Vendor", vend.loc[vend["vendor_type"] == "Body Shop", "vendor_id"].iloc[0]]
        self.assertIn("a single-vehicle crash's property damage liability pays the property's owner or the owner's insurer, never a "
                      "body shop", self.failed(t))

    def test_one_person_has_one_injury(self) -> None:
        t = self.tables()
        feat = t["claim_feature"]
        own = feat[feat["coverage_code"].isin(["MED", "UM"]) & feat["injured_driver_id"].notna()]
        both = own.groupby(["claim_id", "injured_driver_id"])["coverage_code"].transform("nunique") == 2
        if not both.any():
            self.skipTest("no one claims both medical payments and uninsured motorist cover in this book")
        i = own.index[both & (own["coverage_code"] == "MED")][0]
        feat.loc[i, "injury_type"] = "Laceration" if feat.loc[i, "injury_type"] != "Laceration" else "Fracture"
        self.assertIn("a person claiming medical payments and uninsured motorist cover on one crash has one injury type on both",
                      self.failed(t))

    def test_no_car_above_the_cap(self) -> None:
        t = self.tables()
        risk = t["exposure"]
        msrp = t["insured_vehicle"].set_index("insured_vehicle_id")["vehicle_model_year_id"].map(
            t["vehicle_model_year"].set_index("vehicle_model_year_id")["msrp"])
        i = risk.index[0]
        risk.loc[i, "vehicle_value"] = round(1.4 * msrp[risk.loc[i, "insured_vehicle_id"]], -1)
        self.assertTrue(any(f.startswith("no car is valued above") for f in self.failed(t)))

    def test_a_denied_claim_closes_at_the_desk(self) -> None:
        t = self.tables()
        clm, feat = t["claim"], t["claim_feature"]
        denied = feat.index[feat["claim_id"].isin(clm.loc[clm["denial_reason"].notna(), "claim_id"]) & feat["close_date"].notna()]
        if not len(denied):
            self.skipTest("no denied claim in this book")
        self.assertTrue(clm.loc[clm["denial_reason"].notna(), "insured_fault_pct"].notna().all())
        i = denied[0]
        feat.loc[i, "close_date"] = (pd.Timestamp(feat.loc[i, "open_date"]) + pd.Timedelta(days=200)).strftime("%Y-%m-%d")
        self.assertTrue(any(f.startswith("every crash has the insured's share of fault") for f in self.failed(t)))

    def test_the_competitors_premium_stays_put_on_a_revision_only_the_company_prices(self) -> None:
        t = self.tables()
        q = t["quote"].sort_values(["original_quote_id", "quote_version"])
        nxt = q.groupby("original_quote_id").shift(-1)
        tele = q.index[nxt["quote_version"].notna() & q["competitor_annual_premium"].notna()
                       & (nxt["telematics_opt_in"] != q["telematics_opt_in"])]
        if not len(tele):
            self.skipTest("no telematics revision of an agent's quote in this book")
        # moved in lockstep with the company's premium, as before the fix
        later = q.index[(q["original_quote_id"] == q.loc[tele[0], "original_quote_id"]) & (q["quote_version"] == q.loc[tele[0], "quote_version"] + 1)][0]
        bad = t["quote"]
        bad.loc[later, "competitor_annual_premium"] = round(
            q.loc[tele[0], "competitor_annual_premium"] * q.loc[later, "quoted_annual_premium"] / q.loc[tele[0], "quoted_annual_premium"], 2)
        self.assertTrue(any(f.startswith("between versions of an agent's quote the best competing premium stays put") for f in self.failed(t)))


if __name__ == "__main__":
    unittest.main()
