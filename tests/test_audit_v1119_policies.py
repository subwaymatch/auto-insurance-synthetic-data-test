"""The policy and vehicle fixes of the audit of v1.1.18 -> v1.1.19: some new policies' first cars are bought new the
day the policy is written (finding 6); a loan that matured is paid off when the car or the policy leaves (finding 10);
a quote revision that takes a driver off is one the rating plan prices (finding 11); a policy flagged for non-renewal
is not moved to another company first (finding 13); what the company changes itself at a renewal is priced in the
offer, from what it knew on the offer day (finding 14); a customer never leaves telematics on a window's first day,
the day the window before was scored (finding 15); and the catastrophe treaty's cost is shared by the physical damage
premium it protects (finding 21).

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

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import validate  # noqa: E402
from autoins import population, reinsurance, simulate, telematics, truth  # noqa: E402
from autoins import config as C  # noqa: E402
from autoins.pipeline import generate  # noqa: E402


class ContractEndedTest(unittest.TestCase):
    """simulate._contract_ended: whether a car's loan had its last instalment, or its lease was bought out with cash, by
    a day, from the contracts' own dates, so the answer for a day is the same whenever it is asked: a payoff or buyout
    recorded later does not change it (finding 14: an offer is the same with the whole later history)."""

    def cars(self) -> dict:
        f = lambda *x: np.array(x)
        # 0 a loan ending on day 100; 1 a lease bought with cash on day 120; 2 a lease bought with a loan on day 120,
        # not yet recorded; 3 a lease running past day 400; 4 a car bought without a loan
        return dict(ownership=f("Financed", "Leased", "Leased", "Leased", "Owned"),
                    loan_start=f(-700, -900, -900, -800, truth.NO_LOAN), loan_end=f(100, 120, 120, 400, truth.NO_LOAN),
                    loan_balloon=f(0.0, 9_000.0, 9_000.0, 8_000.0, 0.0), lease_until=f(-1, 120, 120, -1, -1),
                    lease_end=f(truth.LEASE_RUNNING, truth.LEASE_BOUGHT, truth.LEASE_BOUGHT_LOAN, truth.LEASE_RUNNING,
                                truth.LEASE_RUNNING), buy_months=f(0, 0, 36, 0, 0), buy_apr=f(0.0, 0.0, 0.07, 0.0, 0.0),
                    loan_months=f(0, 36, 36, 36, 0), loan_amount=f(20_000.0, 30_000.0, 30_000.0, 30_000.0, 0.0),
                    loan_apr=f(0.06, 0.04, 0.04, 0.04, 0.0), has_gap=np.ones(5, dtype=bool))

    def test_the_same_before_and_after_recording(self) -> None:
        v = self.cars()
        cars = np.arange(5)
        for day, want in ((99, [False, False, False, False, False]), (130, [True, True, False, False, False])):
            np.testing.assert_array_equal(simulate._contract_ended(v, cars, day), want)
        # the payoff and the buyouts recorded at a later renewal: the answers for those days do not move
        sim = type("S", (), {})()
        sim.st = type("St", (), {"v": v})()
        sim.ref = type("R", (), {"cal": type("Cal", (), {"start": np.datetime64("2022-01-01")})()})()
        v["ownership"][0], v["has_gap"][0] = "Owned", False
        v["ownership"][1] = "Owned"
        v["ownership"][2] = "Financed"
        v["loan_start"][2], v["loan_months"][2] = v["lease_until"][2], v["buy_months"][2]
        v["loan_amount"][2], v["loan_apr"][2], v["loan_balloon"][2] = v["loan_balloon"][2], v["buy_apr"][2], 0.0
        v["loan_end"][2] = 120 + 1_096
        for day, want in ((99, [False, False, False, False, False]), (130, [True, True, False, False, False])):
            np.testing.assert_array_equal(simulate._contract_ended(v, cars, day), want)
        # and the loan taken for the buyout ends in its turn
        self.assertTrue(simulate._contract_ended(v, np.array([2]), 120 + 1_096)[0])


class DropoutTest(unittest.TestCase):
    """telematics.dropout: a customer never leaves on a window's first day (the day the window before was scored and
    its discount applied), and no one leaves a window of a single day (finding 15)."""

    def test_never_the_first_day(self) -> None:
        n = 50_000
        days = np.random.default_rng(1).integers(1, 200, n)
        off = telematics.dropout(np.random.default_rng(2), np.zeros(n), days, np.full(n, "App"))
        left = off >= 0
        self.assertGreater(int(left.sum()), 100)
        self.assertTrue((off[left] >= 1).all())
        self.assertTrue((off[left] < days[left]).all())
        self.assertFalse(left[days == 1].any())


class NewBusinessNewCarTest(unittest.TestCase):
    """population.purchase_new with config.NEW_BUSINESS_NEW_CAR: a few new policies' first cars were bought new, more
    often in richer households (finding 6)."""

    def test_a_few_and_more_for_the_richer(self) -> None:
        u = np.random.default_rng(3).random(200_000)
        poorer = population.purchase_new(u, np.full(len(u), 0.6), C.NEW_BUSINESS_NEW_CAR).mean()
        richer = population.purchase_new(u, np.full(len(u), 1.8), C.NEW_BUSINESS_NEW_CAR).mean()
        self.assertTrue(0.005 < poorer < richer < 0.20, (poorer, richer))


class BookTest(unittest.TestCase):
    """A small book: the checks of validate.integrity_audit_v1119_policies pass on it, and fail on the defects found."""

    PAID_OFF = "a car's loan that matured while it was insured is paid off"
    QUOTE = "a quote revision that takes a driver off changes the quoted premium"
    TRANSFER = "no policy is moved to another company at its pre-renewal review and then non-renewed"
    OPT_OUT = "no customer leaves the telematics programme on the day a score of theirs was taken"
    CAT = "each catastrophe treaty's cost is shared among the companies"

    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.TemporaryDirectory()
        cfg = replace(C.Config(), n_policies=3000, seed=31, out_dir=Path(cls.tmp.name))
        cls.summary = generate(cfg)
        cls.t = validate.rebuild(validate.load(cfg.out_dir), cls.summary["start"], cls.summary["valuation"])
        cls.valuation = np.datetime64(cls.summary["valuation"])
        cls.truth = pd.read_csv(cfg.out_dir / "answer_key" / "insured_vehicle_truth.csv")

    @classmethod
    def tearDownClass(cls) -> None:
        cls.tmp.cleanup()

    def tables(self) -> dict:
        return {k: v.copy() for k, v in self.t.items()}

    def failed(self, t: dict, truth_=None, strict: bool = False) -> list[str]:
        rep, out = validate.Report(calibrate=strict), io.StringIO()
        with contextlib.redirect_stdout(out):
            validate.integrity_audit_v1119_policies(rep, t, self.valuation, self.truth if truth_ is None else truth_)
        return [line.split("] ", 1)[1].split(":")[0] for line in out.getvalue().splitlines() if "[FAIL]" in line]

    def has(self, failures: list[str], label: str) -> bool:
        return any(f.startswith(label) for f in failures)

    def test_the_checks_pass(self) -> None:
        # (the band on new policies' new cars is too wide to judge on a small book: only the integrity checks)
        self.assertEqual([f for f in self.failed(self.t) if not f.startswith("share of")], [])

    def test_a_car_left_financed_past_its_loan_fails(self) -> None:
        t = self.tables()
        veh = t["insured_vehicle"]
        # a financed car that left the book, its loan (the answer key's) made to have matured a month before it left
        gone = veh[(veh["ownership"] == "Financed") & veh["removed_date"].notna()]
        on_file = self.truth.set_index("insured_vehicle_id")["loan_term_months"].reindex(gone["insured_vehicle_id"]).notna()
        gone = gone[on_file.to_numpy()]
        if gone.empty:
            self.skipTest("no financed car that left in this book")
        car = gone.iloc[0]
        truth = self.truth.copy()
        i = truth["insured_vehicle_id"] == car["insured_vehicle_id"]
        months = int(truth.loc[i, "loan_term_months"].iloc[0])
        truth.loc[i, "loan_start_date"] = (pd.Timestamp(car["removed_date"]) - pd.DateOffset(months=months + 1)).strftime("%Y-%m-%d")
        self.assertFalse(self.has(self.failed(t), self.PAID_OFF))
        self.assertTrue(self.has(self.failed(t, truth), self.PAID_OFF))

    def test_a_driver_revision_at_the_same_premium_fails(self) -> None:
        t = self.tables()
        q = t["quote"].sort_values(["original_quote_id", "quote_version"], kind="stable")
        prev = q.groupby("original_quote_id")[["number_of_drivers", "quoted_annual_premium"]].shift()
        off = q.index[(q["number_of_drivers"] < prev["number_of_drivers"])]
        if len(off) == 0:
            self.skipTest("no revision taking a driver off in this book")
        t["quote"].loc[off[:1], "quoted_annual_premium"] = prev.loc[off[:1], "quoted_annual_premium"].to_numpy()
        self.assertTrue(self.has(self.failed(t), self.QUOTE))

    def test_an_opt_out_on_a_scoring_day_fails(self) -> None:
        t = self.tables()
        enrol, score = t["telematics_enrollment"], t["telematics_score"]
        out = enrol[enrol["end_reason"] == "Opted Out"]
        s = score[score["enrollment_id"].isin(out["enrollment_id"]) & score["applied_to_policy_term_id"].notna()]
        if s.empty:
            self.skipTest("no customer who opted out after a renewal score in this book")
        row = s.iloc[0]
        enrol.loc[enrol["enrollment_id"] == row["enrollment_id"], "end_date"] = row["period_end_date"]
        self.assertTrue(self.has(self.failed(t), self.OPT_OUT))

    def test_a_treaty_shared_by_gross_premium_fails(self) -> None:
        t = self.tables()
        ces, tre = t["reinsurance_cession"], t["reinsurance_treaty"]
        xol = tre.loc[tre["treaty_type"] == "Catastrophe Excess of Loss", "treaty_id"]
        rows = ces.index[ces["treaty_id"].isin(xol) & (ces["ceded_premium"] > 0)]
        if ces.loc[rows, "company_id"].nunique() < 2:
            self.skipTest("no catastrophe treaty shared between companies in this book")
        # a treaty's whole cost put on one company
        first = ces.loc[rows, "treaty_id"].iloc[0]
        mine = rows[ces.loc[rows, "treaty_id"] == first]
        total = ces.loc[mine, "ceded_premium"].sum()
        ces.loc[mine, "ceded_premium"] = 0.0
        ces.loc[mine[:1], "ceded_premium"] = total
        self.assertTrue(self.has(self.failed(t), self.CAT))


if __name__ == "__main__":
    unittest.main()
