"""The fixes of the audit of v1.1.16 (docs/realism-audit-v1.1.16.md): the benchmarks read each term's own payment plan
and insurance score; a lease ends when it matures (handed back, extended, or bought); a special investigation is
decided on what the claim showed that day; the catastrophe treaty's subject premium counts the endorsements booked;
the bulk reserve's premium is split by coverage group as each transaction changed it; and the real-data comparison
counts calendar years.

Run with:  python -m unittest discover -s tests"""
from __future__ import annotations

import contextlib
import io
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))
import compare_real_data  # noqa: E402
import validate  # noqa: E402
from autoins import config as C  # noqa: E402
from autoins import reinsurance, reserving, simulate, truth  # noqa: E402
from autoins.pipeline import generate  # noqa: E402
from autoins.refdata import Calendar  # noqa: E402

CAL = Calendar(start=np.datetime64("2022-01-01"), valuation_day=1000, horizon=1001)


class ScoreBandTest(unittest.TestCase):
    def test_a_missing_score_is_its_own_band(self) -> None:
        got = compare_real_data.score_band(pd.Series([580.0, np.nan, 700.0, 812.0, np.nan]))
        self.assertEqual(got.tolist(), ["<600", "no score", "700-799", "800+", "no score"])


class ReleaseNotesTest(unittest.TestCase):
    """package_release.population and notes: the drivers of the period, and the policies and drivers in force at its end."""

    def test_who_the_release_covers(self) -> None:
        import package_release
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            # in force on the valuation date: a term covering it (policy 2 was canceled; policy 4, sent a company
            # non-renewal in December, is covered until its term expires in January, with no drivers listed here)
            pd.DataFrame({"policy_id": [1, 2, 3, 3, 4], "effective_date": ["2026-03-01", "2026-01-01", "2026-06-01", "2026-12-01", "2026-07-15"],
                          "expiration_date": ["2027-03-01", "2027-01-01", "2026-12-01", "2027-06-01", "2027-01-15"],
                          "cancel_date": [None, "2026-05-01", None, None, None]}).to_csv(d / "policy_term.csv", index=False)
            pd.DataFrame({"policy_id": [1, 1, 1, 2, 3, 3],
                          "driver_status": ["Rated", "Rated", "Excluded", "Rated", "Rated", "Rated"],
                          "added_date": ["2020-05-01", "2023-02-01", "2022-03-01", "2021-01-01", "2026-06-01", "2027-01-05"],
                          "removed_date": [None, "2025-01-01", None, "2024-01-01", None, None]}).to_csv(d / "driver.csv", index=False)
            summary = {"seed": 1, "policies": 3, "start": "2022-01-01", "valuation": "2026-12-31", "rows": {}}
            people = package_release.population(d, summary)
            # the period: everyone but the driver added after it; the end: the drivers still on policies 1 and 3
            self.assertEqual(people, {"drivers": 5, "drivers_excluded": 1, "policies_in_force": 3, "drivers_in_force": 3,
                                      "drivers_in_force_excluded": 1})
            text = package_release.notes("v9", summary, "", {}, "", people)
            self.assertIn("| Drivers in the period | 5 (4 rated, 1 excluded\u00b9) |", text)
            self.assertIn("| Policies in force on 2026-12-31 | 3 |", text)
            self.assertIn("| Drivers on them on 2026-12-31 | 3 (2 rated, 1 excluded\u00b9) |", text)
            self.assertIn("\u00b9 An excluded driver is a household member the policyholder has excluded from the policy by name", text)


class CalendarYearTest(unittest.TestCase):
    """compare_real_data.calendar_years: a vehicle's exposure split at January 1 and its claims by the accident's
    year, conserving the days and the losses."""

    def test_a_july_to_june_term(self) -> None:
        rf = pd.DataFrame({"vehicle_id": [7, 7], "cover_start": ["2022-07-01", "2022-10-01"],
                           "cover_end": ["2022-10-01", "2023-07-01"]})
        cl = pd.DataFrame({"claim_id": [1, 2, 3], "vehicle_id": [7, 7, 7], "has_cost": [True, True, False],
                           "loss_date": ["2023-03-10", "2022-12-30", "2023-05-01"], "claim_amount": [900.0, 400.0, 0.0]})
        cy = compare_real_data.calendar_years(rf, cl, pd.Timestamp("2022-01-01"), pd.Timestamp("2026-12-31")).set_index("year")
        self.assertAlmostEqual(cy.loc[2022, "expo"], 184 / 365.25)              # July 1 to December 31
        self.assertAlmostEqual(cy.loc[2023, "expo"], 181 / 365.25)              # January 1 to June 30
        self.assertAlmostEqual(cy.expo.sum(), 365 / 365.25)
        # the December loss (whenever reported) is 2022's, the March one 2023's; a claim without a cost is not counted
        self.assertEqual(cy.claims.to_dict(), {2022: 1, 2023: 1})
        self.assertEqual(cy.cost.to_dict(), {2022: 400.0, 2023: 900.0})


class SubjectPremiumTest(unittest.TestCase):
    """reinsurance.in_force_premium: the endorsements booked on a term in force count at their full-term rate."""

    def T(self, endorsed_on="2022-07-05") -> dict:
        return {"underwriting_company": pd.DataFrame({"company_id": [1, 2]}),
                "policy": pd.DataFrame({"policy_id": [1, 2, 3], "term_months": [12, 6, 12]}),
                "policy_term": pd.DataFrame({"policy_term_id": [1, 2, 3], "policy_id": [1, 2, 3], "company_id": [1, 2, 2],
                                             "effective_date": ["2022-01-01", "2022-05-01", "2022-01-01"],
                                             "expiration_date": ["2023-01-01", "2022-11-01", "2023-01-01"]}),
                "premium_transaction": pd.DataFrame({
                    "policy_id": [1, 1, 1, 2, 2, 3, 3],
                    "policy_term_id": [1, 1, 1, 2, 2, 3, 3],
                    "transaction_type": ["New Business", "Endorsement", "Endorsement", "New Business", "Endorsement",
                                         "New Business", "Cancellation"],
                    # term 1: a car added from July 2 (183 of its 365 days left), booked July 5; a car removed from
                    # September 1, booked only in October. Term 2 (six months): a change from August 1. Term 3: cancelled
                    "effective_date": ["2022-01-01", "2022-07-02", "2022-09-01", "2022-05-01", "2022-08-01",
                                       "2022-01-01", "2022-06-01"],
                    "processed_date": ["2021-12-01", endorsed_on, "2022-10-03", "2022-04-20", "2022-08-01",
                                       "2021-12-01", "2022-06-01"],
                    "written_premium": [1_200.0, 100.0, -60.0, 300.0, 46.0, 800.0, -470.0]})}

    def test_endorsements_at_their_full_term_rate(self) -> None:
        P = reinsurance.Periods(CAL)
        days = P.day(["2022-06-30", "2022-07-10", "2022-09-15", "2022-10-10"])
        got = reinsurance.in_force_premium(P, self.T(), days) / 100
        added = 100 * 365 / 183
        removed = -60 * 365 / 122
        changed = 46 * 184 / 92 * 2                     # six-month term: 92 of its 184 days left, annualized
        self.assertTrue(np.allclose(got[:, 0], [1_200, 1_200 + added, 1_200 + added, 1_200 + added + removed], atol=0.01))
        # (term 3, cancelled from June 1, is out from then)
        self.assertTrue(np.allclose(got[:, 1], [600, 600, 600 + changed, 600 + changed], atol=0.01))
        early = reinsurance.in_force_premium(P, self.T(), P.day(["2022-05-15"])) / 100
        self.assertAlmostEqual(early[0, 1], 600 + 800)

    def test_a_renewal_booked_ahead_counts_from_its_first_day(self) -> None:
        T = self.T()
        T["policy_term"] = pd.concat([T["policy_term"], pd.DataFrame({
            "policy_term_id": [4], "policy_id": [1], "company_id": [1], "effective_date": ["2023-01-01"],
            "expiration_date": ["2024-01-01"]})], ignore_index=True)
        T["premium_transaction"] = pd.concat([T["premium_transaction"], pd.DataFrame({
            "policy_id": [1], "policy_term_id": [4], "transaction_type": ["Renewal"], "effective_date": ["2023-01-01"],
            "processed_date": ["2022-11-20"], "written_premium": [1_300.0]})], ignore_index=True)
        P = reinsurance.Periods(CAL)
        got = reinsurance.in_force_premium(P, T, P.day(["2022-12-31", "2023-01-01"])) / 100
        self.assertAlmostEqual(got[0, 0], 1_200 + 100 * 365 / 183 - 60 * 365 / 122, places=2)     # the expiring term
        self.assertAlmostEqual(got[1, 0], 1_300)                                                     # the renewal

    def test_a_backdated_change_counts_once_booked(self) -> None:
        P = reinsurance.Periods(CAL)
        got = reinsurance.in_force_premium(P, self.T(endorsed_on="2022-08-15"), P.day(["2022-07-10", "2022-08-20"])) / 100
        self.assertAlmostEqual(got[0, 0], 1_200)
        self.assertAlmostEqual(got[1, 0], 1_200 + 100 * 365 / 183, places=2)


class CoverageLegsTest(unittest.TestCase):
    """reserving.coverage_legs: each transaction is split by what it changed on each coverage group's premium."""

    @staticmethod
    def T(tx: list, rows: list) -> dict:
        cols = ["bi_premium", "pd_premium", "collision_premium"]
        ex = pd.DataFrame(rows, columns=["coverage_start_date", "coverage_end_date", *cols]).assign(policy_term_id=1)
        ex["rating_date"] = ex["coverage_start_date"]
        return {"policy_term": pd.DataFrame({"policy_term_id": [1], "effective_date": ["2022-01-01"],
                                             "expiration_date": ["2023-01-01"]}),
                "exposure": ex,
                "premium_transaction": pd.DataFrame(tx, columns=["transaction_type", "effective_date", "processed_date",
                                                                 "written_premium", "waived_premium"]).assign(policy_term_id=1)}

    def legs(self, T: dict) -> np.ndarray:
        P = reserving.Periods(CAL)
        tx = T["premium_transaction"]
        booked = reserving.accounting_day(P.day(tx.effective_date), P.day(tx.processed_date))
        return reserving.coverage_legs(P, T, booked) / 100

    def test_a_physical_damage_change_stays_in_physical_damage(self) -> None:
        # a collision deductible lowered from July 2 (183 of 365 days left): the collision premium 500 -> 700
        # (keyed only in August, after the month end, and backdated: split the same way)
        for processed in ("2022-07-02", "2022-08-03"):
            T = self.T([("New Business", "2022-01-01", "2021-12-01", 1_000.0, 0.0),
                        ("Endorsement", "2022-07-02", processed, 100.27, 0.0)],
                       [("2022-01-01", "2022-07-02", 300.0, 200.0, 500.0), ("2022-07-02", "2023-01-01", 300.0, 200.0, 700.0)])
            legs = self.legs(T)
            self.assertEqual(legs[0].tolist(), [300.0, 200.0, 500.0])
            self.assertEqual(legs[1].tolist(), [0.0, 0.0, 100.27])

    def test_offsetting_changes_keep_their_legs_and_a_waiver_comes_off(self) -> None:
        # a limit raised and a deductible raised the same day: +40 of injury premium, -40 of collision for the year
        T = self.T([("New Business", "2022-01-01", "2021-12-01", 1_000.0, 0.0),
                    ("Endorsement", "2022-07-02", "2022-07-02", 0.0, 0.0),
                    ("Endorsement", "2022-12-20", "2022-12-20", 0.0, 1.32)],    # a small change, waived
                   [("2022-01-01", "2022-07-02", 300.0, 200.0, 500.0), ("2022-07-02", "2022-12-20", 340.0, 200.0, 460.0),
                    ("2022-12-20", "2023-01-01", 380.0, 200.0, 460.0)])
        legs = self.legs(T)
        self.assertEqual(legs[1].tolist(), [20.05, 0.0, -20.05])          # 40 x 183 / 365, booked as written
        self.assertEqual(legs[2].tolist(), [0.0, 0.0, 0.0])
        self.assertTrue((np.round(legs.sum(axis=1), 2) == T["premium_transaction"]["written_premium"].to_numpy()).all())

    def test_a_lapse_and_its_reinstatement(self) -> None:
        # cancelled for non-payment on October 20 (73 of 365 days left) and reinstated: the rows then in force go and
        # come back
        T = self.T([("New Business", "2022-01-01", "2021-12-01", 1_000.0, 0.0),
                    ("Cancellation", "2022-10-20", "2022-10-20", -200.0, 0.0),
                    ("Reinstatement", "2022-10-20", "2022-11-02", 200.0, 0.0)],
                   [("2022-01-01", "2023-01-01", 300.0, 200.0, 500.0)])
        legs = self.legs(T)
        self.assertEqual(legs[1].tolist(), [-60.0, -40.0, -100.0])
        self.assertEqual(legs[2].tolist(), [60.0, 40.0, 100.0])

    def test_a_lapse_is_split_the_same_before_and_after_its_reinstatement(self) -> None:
        # (audit of v1.1.17, finding 5) the October book: the cancellation booked, the rows ending on its day; the
        # November book: the reinstatement booked, the rows running on; and the November book cut at October's end
        tx = [("New Business", "2022-01-01", "2021-12-01", 1_000.0, 0.0), ("Cancellation", "2022-10-20", "2022-10-20", -200.0, 0.0)]
        october = self.T(tx, [("2022-01-01", "2022-10-20", 300.0, 200.0, 500.0)])
        november = self.T(tx + [("Reinstatement", "2022-10-20", "2022-11-02", 200.0, 0.0)], [("2022-01-01", "2023-01-01", 300.0, 200.0, 500.0)])
        cut = {**november, "premium_transaction": november["premium_transaction"].iloc[:2]}
        for T in (october, november, cut):
            self.assertEqual(self.legs(T)[1].tolist(), [-60.0, -40.0, -100.0])

    @staticmethod
    def rerated(rows: list, tx: list, earlier: bool = True) -> dict:
        """A policy renewed on 2022-01-01 (and, if `earlier`, its 2021 term), with a term's rows and transactions."""
        cols = ["bi_premium", "pd_premium", "collision_premium"]
        terms = pd.DataFrame({"policy_term_id": [1, 2], "effective_date": ["2021-01-01", "2022-01-01"],
                              "expiration_date": ["2022-01-01", "2022-07-01"]})
        ex = pd.DataFrame(([(1, "2021-01-01", "2022-01-01", "2020-12-01", 300.0, 200.0, 500.0)] if earlier else []) + rows,
                          columns=["policy_term_id", "coverage_start_date", "coverage_end_date", "rating_date", *cols])
        txs = pd.DataFrame(([(1, "New Business", "2021-01-01", "2020-12-01", 1_000.0, 0.0)] if earlier else []) + tx,
                           columns=["policy_term_id", "transaction_type", "effective_date", "processed_date",
                                    "written_premium", "waived_premium"])
        return {"policy_term": terms if earlier else terms.iloc[1:], "exposure": ex.assign(policy_id=7),
                "premium_transaction": txs.assign(policy_id=7)}

    def test_a_renewal_rerated_after_a_late_reported_write_off(self) -> None:
        # (audit of v1.1.17, finding 5, Fixture D) a $2,000 renewal of two cars, one of them written off before it took
        # effect and reported on February 10: the term is rated again from its first day without the car
        renewal = (2, "Renewal", "2022-01-01", "2021-12-01", 2_000.0, 0.0)
        january = self.rerated([(2, "2022-01-01", "2022-07-01", "2021-12-01", 300.0, 200.0, 500.0),
                                (2, "2022-01-01", "2022-07-01", "2021-12-01", 100.0, 100.0, 800.0)], [renewal])
        self.assertEqual(self.legs(january)[-1].tolist(), [400.0, 300.0, 1_300.0])       # as issued
        february = self.rerated([(2, "2022-01-01", "2022-07-01", "2022-02-10", 330.0, 220.0, 550.0)],
                                [renewal, (2, "Endorsement", "2022-01-01", "2022-02-10", -900.0, 0.0)])
        cut = {**february, "premium_transaction": february["premium_transaction"].iloc[:2],
               "exposure": february["exposure"].iloc[:1]}
        # the extract no longer holds the rows it was issued on: split as the term it renewed, in every extract after
        # it, and the endorsement brings the term to its rows
        for T in (february, cut):
            self.assertEqual(self.legs(T)[1].tolist(), [600.0, 400.0, 1_000.0])
        legs = self.legs(february)
        self.assertEqual(legs[2].tolist(), [-270.0, -180.0, -450.0])
        self.assertEqual((legs[1] + legs[2]).tolist(), [330.0, 220.0, 550.0])
        # (a new business has no earlier term: the book's usual split)
        new = self.rerated([(2, "2022-01-01", "2022-07-01", "2022-02-10", 330.0, 220.0, 550.0)],
                           [(2, "New Business", "2022-01-01", "2021-12-01", 2_000.0, 0.0)], earlier=False)
        self.assertAlmostEqual(self.legs(new)[0].sum(), 2_000.0)
        self.assertEqual(self.legs(new)[0].tolist(), [2_000 * reserving.DEFAULT_SHARE[g] for g in reserving.GROUPS])


class LeaseEndTest(unittest.TestCase):
    """simulate._lease_ends, _lender_interest and _record_buyouts: how a lease ends, and who is owed what on a loss
    before and after its end."""

    def sim(self, lease_end, lease_until, n=1) -> SimpleNamespace:
        v = {"ownership": np.array(["Leased"] * n, dtype=object), "loan_start": np.full(n, 0), "loan_months": np.full(n, 36),
             "loan_apr": np.full(n, 0.06), "loan_amount": np.full(n, 30_000.0), "loan_balloon": np.full(n, 16_500.0),
             "loan_end": np.full(n, int(truth.months_later(CAL, 0, 36))), "lease_end": np.full(n, lease_end),
             "lease_until": np.full(n, lease_until), "buy_months": np.full(n, 48), "buy_apr": np.full(n, 0.11),
             "has_gap": np.ones(n, dtype=bool), "pol": np.zeros(n, dtype=int)}
        return SimpleNamespace(st=SimpleNamespace(v=v, p={"score_z": np.zeros(1)}), ref=SimpleNamespace(cal=CAL),
                               R_lease=np.random.default_rng(3))

    def interest(self, sim, day, total=False):
        occ = pd.DataFrame({"occ": [1], "veh": [0], "day": [day]})
        feat = pd.DataFrame({"occ": [1], "total": [total]})
        held, owed = simulate._lender_interest(sim, occ, feat)
        return held[0], round(float(owed[0]), 2)

    def test_a_collision_before_and_after_a_buyout(self) -> None:
        m = int(truth.months_later(CAL, 0, 36))
        for how, after in ((truth.LEASE_BOUGHT, "Owned"), (truth.LEASE_BOUGHT_LOAN, "Financed")):
            sim = self.sim(how, m)
            held, owed = self.interest(sim, m - 30)
            self.assertEqual(held, "Leased")                               # the lessor is owed the lease's balance
            self.assertGreater(owed, 16_500)
            held, owed = self.interest(sim, m + 60)
            self.assertEqual(held, after)
            # bought with cash nothing is owed; with a loan, the residual less two months' principal
            want = 0.0 if how == truth.LEASE_BOUGHT else float(truth.amortized_balance(16_500.0, 0.11, 48, 2))
            self.assertAlmostEqual(owed, want, places=2)
            self.assertEqual(sim.st.v["ownership"][0], "Leased")           # recorded only at the next renewal ...
            self.interest(sim, m + 60, total=True)
            self.assertEqual(sim.st.v["ownership"][0], after)              # ... or on a total loss
            if how == truth.LEASE_BOUGHT_LOAN:
                self.assertEqual((sim.st.v["loan_start"][0], sim.st.v["loan_months"][0], sim.st.v["loan_amount"][0]), (m, 48, 16_500.0))
                self.assertTrue(sim.st.v["has_gap"][0])
            else:
                self.assertFalse(sim.st.v["has_gap"][0])

    def test_an_extension_is_the_lessors_to_its_end(self) -> None:
        m = int(truth.months_later(CAL, 0, 36))
        sim = self.sim(truth.LEASE_EXTENDED, int(truth.months_later(CAL, m, 3)))
        self.assertEqual(self.interest(sim, m + 45), ("Leased", 16_500.0))     # the residual, until it goes back

    def test_how_leases_end(self) -> None:
        n = 4000
        sim = self.sim(truth.LEASE_RUNNING, truth.NO_LOAN, n)
        m = int(sim.st.v["loan_end"][0])
        last = np.full(n, m + 10)
        last[:100] = m - 5                                                 # a term ending just before the lease does
        simulate._lease_ends(sim, np.arange(n), last)
        v = sim.st.v
        how, until = v["lease_end"], v["lease_until"]
        share = lambda k: (how == k).mean()
        self.assertAlmostEqual(share(truth.LEASE_RETURNED), C.LEASE_END_P["Returned"], delta=0.03)
        self.assertAlmostEqual(share(truth.LEASE_EXTENDED), C.LEASE_END_P["Extended"], delta=0.02)
        bought = np.isin(how, [truth.LEASE_BOUGHT, truth.LEASE_BOUGHT_LOAN])
        self.assertAlmostEqual(bought.mean(), C.LEASE_END_P["Purchased"], delta=0.03)
        back = how == truth.LEASE_RETURNED
        self.assertTrue(((until[back] <= m) & (until[back] >= m - C.LEASE_RETURN_EARLY_DAYS) | (until[back] == m - 5)).all())
        self.assertTrue((until[back] <= last[back]).all())                 # handed back by the term's last day of change
        ext = how == truth.LEASE_EXTENDED
        self.assertTrue(((until[ext] > m + 27) & (until[ext] <= int(truth.months_later(CAL, m, 6)))).all())
        self.assertTrue((until[bought] == m).all())
        loan = how == truth.LEASE_BOUGHT_LOAN
        self.assertTrue(np.isin(v["buy_months"][loan], list(C.LEASE_PURCHASE_LOAN_TERM_P)).all() and (v["buy_months"][~loan] == 0).all())

    def test_a_car_traded_early_goes_back_then(self) -> None:
        m = int(truth.months_later(CAL, 0, 36))
        sim = self.sim(truth.LEASE_RUNNING, truth.NO_LOAN, 3)
        sim.st.v["lease_end"][2], sim.st.v["lease_until"][2] = truth.LEASE_BOUGHT, m
        simulate._handed_back(sim, np.array([0, 1, 2]), np.array([m - 200, m + 20, m + 20]))
        v = sim.st.v
        self.assertEqual(v["lease_end"].tolist(), [truth.LEASE_RETURNED, truth.LEASE_EXTENDED, truth.LEASE_BOUGHT])
        self.assertEqual(v["lease_until"].tolist(), [m - 200, m + 20, m])     # (the bought car is the insured's to trade)


class BookTest(unittest.TestCase):
    """A small book: the checks added for the audit pass on it, fail on the defects the audit found, and the benchmark
    reads each term's own plan and score."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.TemporaryDirectory()
        cfg = replace(C.Config(), n_policies=3000, seed=31, out_dir=Path(cls.tmp.name))
        cls.summary = generate(cfg)
        cls.out = cfg.out_dir
        cls.t = validate.rebuild(validate.load(cfg.out_dir), cls.summary["start"], cls.summary["valuation"])
        cls.valuation = np.datetime64(cls.summary["valuation"])
        cls.vt = pd.read_csv(Path(cls.tmp.name) / "answer_key" / "insured_vehicle_truth.csv")

    @classmethod
    def tearDownClass(cls) -> None:
        cls.tmp.cleanup()

    def failed(self, t: dict, vt=None) -> list[str]:
        rep, out = validate.Report(), io.StringIO()
        with contextlib.redirect_stdout(out):
            validate.integrity_vehicle_finance(rep, t, self.valuation, self.vt if vt is None else vt)
            validate.integrity_ledger_extension(rep, t, self.valuation)
        return [line.split("] ", 1)[1].split(":")[0] for line in out.getvalue().splitlines() if "[FAIL]" in line]

    def test_the_checks_pass(self) -> None:
        self.assertEqual(self.failed({k: v.copy() for k, v in self.t.items()}), [])

    def test_a_lease_kept_a_year_past_its_end_fails(self) -> None:
        t = {k: v.copy() for k, v in self.t.items()}
        vt = self.vt.copy()
        veh, ex = t["insured_vehicle"], t["exposure"]
        leased = set(veh.loc[veh["ownership"] == "Leased", "insured_vehicle_id"])
        car = vt[vt["insured_vehicle_id"].isin(leased) & (vt["lease_end"] == "Returned")]
        if not len(car):
            self.skipTest("no lease handed back in this book")
        i = int(car["insured_vehicle_id"].iloc[0])
        vt.loc[vt["insured_vehicle_id"] == i, ["lease_end", "lease_end_date"]] = ""      # as if it ran on, unremarked
        last = ex.loc[ex["insured_vehicle_id"] == i, "coverage_end_date"].idxmax()
        ex.loc[last, "coverage_end_date"] = str((pd.Timestamp(ex.loc[last, "coverage_end_date"]) + pd.Timedelta(days=400)).date())
        self.assertTrue(any(f.startswith("a car is insured on its lease only until the lease ends") for f in self.failed(t, vt)))

    def test_leases_end(self) -> None:
        ends = self.vt["lease_end"].fillna("").replace("", None).dropna()
        self.assertTrue(set(ends) <= set(truth.LEASE_END_LABELS[1:]) | {"Extended"})
        self.assertGreater(len(ends), 20)
        self.assertIn("Purchased", " ".join(ends))

    def test_a_subject_premium_without_its_endorsements_fails(self) -> None:
        t = {k: v.copy() for k, v in self.t.items()}
        xol = t["reinsurance_treaty"]["treaty_type"] == "Catastrophe Excess of Loss"
        tx = t["premium_transaction"]
        P = reinsurance.Periods(Calendar(start=np.datetime64(self.summary["start"]),
                                         valuation_day=int((self.valuation - np.datetime64(self.summary["start"])).astype(int)),
                                         horizon=0))
        T = {**t, "premium_transaction": tx[tx["transaction_type"] != "Endorsement"]}
        eff = pd.to_datetime(t["reinsurance_treaty"].loc[xol, "effective_date"])
        old = reinsurance.in_force_premium(P, T, P.day(eff - pd.Timedelta(days=1))).sum(axis=1) / 100
        t["reinsurance_treaty"].loc[xol, "subject_premium"] = old.round(2)
        self.assertTrue(any(f.startswith("each catastrophe treaty's subject premium") for f in self.failed(t)))

    def test_the_benchmark_reads_each_terms_plan_and_score(self) -> None:
        s, _ = compare_real_data.load_synthetic(self.out)
        term = self.t["policy_term"].set_index("policy_term_id")
        t = term.reindex(s.term_id)
        self.assertTrue(((s.installments == "Y").to_numpy() == (t.payment_plan != "Paid in Full").to_numpy()).all())
        self.assertTrue((s.score_band.to_numpy() == compare_real_data.score_band(t.insurance_score.reset_index(drop=True))).all())
        # a policy whose plan changed between terms: its earlier term keeps the plan it was on
        pol = self.t["policy"].set_index("policy_id")
        moved = s[(s.installments == "Y").to_numpy() != (pol.payment_plan.reindex(s.policy_id) != "Paid in Full").to_numpy()]
        self.assertGreater(len(moved), 0)


if __name__ == "__main__":
    unittest.main()
