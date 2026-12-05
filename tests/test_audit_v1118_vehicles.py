"""The vehicle fixes of the audit of v1.1.18: households buy new cars as well as used ones (the next model year from
1 October), so the newest model years keep their share of the book; a household handing back a lease takes a new
car and often leases again, and the share of cars on a lease holds; a lease buyout or a loan's last instalment is
recorded at the first renewal offered on or after it, or as the policy ends; a loan's term fits the car's age, and
no loan is smaller than lenders write; telematics trips get longer as a car is driven more; an excluded driver's
accidents reported by other insurers all came before the driver was listed (validate.integrity_audit_v1118_vehicles
and integrity_vehicle_finance hold the book to these).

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
import validate  # noqa: E402
from autoins import population, refdata, simulate, telematics, truth  # noqa: E402
from autoins import config as C  # noqa: E402
from autoins.pipeline import generate  # noqa: E402

CAL = refdata.load(C.Config()).cal


def day(date: str) -> int:
    return int((np.datetime64(date) - CAL.start).astype(int))


class PurchaseTest(unittest.TestCase):
    """population.purchase_new, new_model_year, draw_vehicles and draw_ownership, and simulate._purchases: who buys
    new, which model year a new car is, and how a car bought is held."""

    def test_about_a_quarter_new_more_often_for_richer_households(self) -> None:
        u = np.random.default_rng(1).random(200_000)
        N = C.NEW_PURCHASE
        self.assertAlmostEqual(population.purchase_new(u, np.ones(len(u))).mean(), N["p"], delta=0.005)
        rich, poor = population.purchase_new(u, np.full(len(u), 3.0)).mean(), population.purchase_new(u, np.full(len(u), 0.4)).mean()
        self.assertGreater(rich, N["p"] + 0.05)
        self.assertLess(poor, N["p"] - 0.03)
        self.assertLessEqual(population.purchase_new(u, np.full(len(u), 1e6)).mean(), N["high"] + 0.005)

    def test_the_model_year_sold_new(self) -> None:
        u = np.linspace(0, 1, 1001)[:-1]
        my = lambda d: population.new_model_year(CAL, np.full(len(u), day(d)), u)
        # January to September: that year's; from 1 October the next year's, a growing share of new sales
        self.assertTrue((my("2024-03-15") == 2024).all() and (my("2024-09-30") == 2024).all())
        launch = (my("2024-10-01") == 2025).mean()
        self.assertAlmostEqual(launch, C.NEW_PURCHASE["launch_share"], delta=0.002)
        self.assertTrue(set(my("2024-10-01")) == {2024, 2025})
        self.assertGreater((my("2024-11-15") == 2025).mean(), launch)
        self.assertTrue((my("2025-01-02") == 2025).all())

    def test_a_car_bought_new_is_its_model_year_up_to_the_catalogs_last(self) -> None:
        ref = refdata.load(C.Config())
        n = 400
        r = np.random.default_rng(5)
        d = np.where(np.arange(n) < n // 2, day("2025-11-20"), day("2026-11-20"))
        args = (ref, np.random.default_rng(9), np.zeros(n, dtype=int), ref.cal.year_frac(d), np.ones(n), np.full(n, 5000.0))
        kw = dict(age_scale=C.REPLACEMENT_AGE["scale"], age_shape=C.REPLACEMENT_AGE["shape"])
        new = population.draw_vehicles(*args, bought_new=np.ones(n, dtype=bool), day=d, u_year=r.random(n), **kw)
        used = population.draw_vehicles(*args, bought_new=np.zeros(n, dtype=bool), day=d, u_year=r.random(n), **kw)
        last = int(ref.vehicle_sampler.last_year)
        self.assertEqual(last, 2026)
        first = new.model_year.to_numpy()[: n // 2]
        self.assertTrue(set(first) <= {2025, 2026} and (first == 2026).any())          # the next model year from October
        self.assertTrue((new.model_year.to_numpy()[n // 2:] == last).all())              # (none past the catalog's last)
        self.assertLess(used.model_year.mean(), 2020)
        # (the draws are the same either way: the other columns drawn after the model year match in number)
        self.assertEqual(len(new), len(used))

    def test_how_a_car_bought_is_held(self) -> None:
        n = 200_000
        r = np.random.default_rng(3)
        new = r.random(n) < 0.3
        own = population.draw_ownership(np.random.default_rng(4), np.where(new, 0.2, r.uniform(1, 15, n)), acquired=True, new=new)
        self.assertFalse((own[~new] == "Leased").any())                                 # only a car bought new is leased
        self.assertAlmostEqual((own[new] == "Leased").mean(), C.NEW_PURCHASE["lease"], delta=0.005)
        # the cars a household already has: the share of new cars leased, times the share of leases still running
        age = r.uniform(0, 6, n)
        own = population.draw_ownership(np.random.default_rng(4), age)
        for lo, hi in ((0, 1.5), (3.0, 3.5), (4.5, 6)):
            k = (age >= lo) & (age < hi)
            want = C.LEASE_SHARE_NEW * population.lease_running_share(age[k] + 0.25).mean()
            self.assertAlmostEqual((own[k] == "Leased").mean(), want, delta=0.006)
        running = population.lease_running_share(np.array([0.5, 2.0, 3.0, 4.0, 5.3]))
        self.assertTrue(np.allclose(running[:2], 1.0) and (np.diff(running) <= 1e-12).all() and running[-1] == 0.0)

    def test_a_household_handing_back_a_lease_takes_a_new_car(self) -> None:
        n = 100_000
        sim = SimpleNamespace(R_buy=np.random.default_rng(2), st=SimpleNamespace(p={"inc_rel": np.ones(n)}))
        lessee = np.arange(n) % 2 == 0
        new, u_year, again = simulate._purchases(sim, np.arange(n), lessee)
        L = C.LEASE_RETURN_REPLACEMENT
        self.assertAlmostEqual(new[lessee].mean(), L["new"], delta=0.006)
        self.assertAlmostEqual(again[lessee & new].mean(), L["lease"], delta=0.008)
        self.assertFalse(again[~lessee].any() or again[~new].any())
        self.assertAlmostEqual(new[~lessee].mean(), C.NEW_PURCHASE["p"], delta=0.006)
        self.assertTrue(((u_year >= 0) & (u_year < 1)).all())


class LoanTermTest(unittest.TestCase):
    """population.equip_cars and loan_term_cap: a loan's term is cut to the longest lenders write on a car of its age,
    and a loan smaller than the smallest they write is not taken (the car is paid for in cash and owned)."""

    def test_terms_by_age_and_the_smallest_loan(self) -> None:
        cal = refdata.load(C.Config()).cal
        r = np.random.default_rng(7)
        n = 40_000
        d = r.integers(0, 1_400, n)
        year = cal.date(d).astype("M8[Y]").astype(int) + 1970
        age = r.integers(0, 18, n)
        veh = pd.DataFrame(dict(model_year=year - age, msrp=r.uniform(15_000, 60_000, n), ownership="Financed",
                                true_miles=r.uniform(4_000, 20_000, n), has_coll=True, added_day=d, bought_day=d))
        population.equip_cars(np.random.default_rng(1), cal, veh, r.normal(0, 1, n), new=age == 0)
        fin = (veh.ownership == "Financed").to_numpy()
        years = (veh.loan_start.to_numpy() - population.on_sale_day(cal, veh.model_year.to_numpy())) / 365.25
        self.assertTrue((veh.loan_months.to_numpy()[fin] <= population.loan_term_cap(years[fin])).all())
        self.assertFalse(((veh.loan_months >= 72) & (years >= 10)).to_numpy()[fin].any())
        self.assertTrue((veh.loan_amount[fin] >= C.LOAN_MIN_AMOUNT).all())
        self.assertTrue(((veh.loan_months == 0) & (veh.loan_amount == 0)).to_numpy()[~fin].all())
        # the term falls with the car's age; a new car's loans average the mix's 69 months; more old cars paid in cash
        mean = lambda lo, hi: veh.loan_months.to_numpy()[fin & (years >= lo) & (years < hi)].mean()
        self.assertAlmostEqual(mean(0, 1.5), sum(m * p for m, p in C.LOAN_TERM_P.items()), delta=1.0)
        self.assertGreater(mean(0, 5), mean(5, 8))
        self.assertGreater(mean(5, 8), mean(8, 10))
        self.assertGreater(mean(8, 10), mean(10, 13))
        self.assertGreater(mean(10, 13), mean(13, 20))
        self.assertGreater((~fin[age >= 12]).mean(), (~fin[age <= 3]).mean())
        # a car known to be bought new was first sold that day (delivery miles); one bought used, before it
        self.assertTrue((veh.service_day.to_numpy()[age == 0] == d[age == 0]).all())
        self.assertTrue((veh.service_day.to_numpy()[age >= 2] < d[age >= 2]).all())

    def test_the_validator_holds_loans_to_the_age_rule(self) -> None:
        caps = np.array(list(validate.LOAN_MAX_TERM_BY_AGE.values()))
        self.assertEqual(validate.LOAN_MAX_TERM_BY_AGE, C.LOAN_MAX_TERM_BY_AGE)
        self.assertEqual(validate.LOAN_MIN_AMOUNT, C.LOAN_MIN_AMOUNT)
        self.assertEqual(caps.tolist(), sorted(caps.tolist(), reverse=True))


class BuyoutTimingTest(unittest.TestCase):
    """simulate._scheduled_at_renewal and _settle_at_end: a lease bought out, or a loan's last instalment, is recorded with a
    renewal only if it came by the renewal's offer day (no row rated before it shows it); a lease bought out before
    the policy ended (by the valuation date) is recorded as the policy ends."""

    @staticmethod
    def sim(n: int) -> SimpleNamespace:
        f = lambda x, dtype=None: np.full(n, x, dtype=dtype)
        v = {"active": f(True), "pol": np.arange(n), "salvage_title": f(False), "ownership": f("Leased", object),
             "loan_end": f(day("2023-06-01")), "has_gap": f(True), "lease_until": f(day("2023-06-01")),
             "lease_end": f(truth.LEASE_BOUGHT), "model_year": f(2021), "has_coll": f(True), "has_comp": f(True),
             "has_rent": f(False), "full_glass": f(False), "has_tow": f(False), "has_umpd": f(False),
             "coll_ded_opt": f(1), "comp_ded_opt": f(1), "msrp": f(30_000.0), "condition": f(1.0), "service_day": f(-200),
             "odo_at": f(10_000.0), "odo_day": f(0), "true_miles": f(10_000.0), "loan_start": f(-500), "loan_months": f(36),
             "buy_months": f(0), "loan_amount": f(30_000.0), "loan_apr": f(0.05), "loan_balloon": f(17_000.0),
             "buy_apr": f(0.0), "removal_reason": f(0), "removed_day": f(-1), "removal_known": f(-1)}
        p = {"bi_opt": f(2), "um_opt": f(2), "zi": f(0)}
        return SimpleNamespace(st=SimpleNamespace(v=v, p=p), R=np.random.default_rng(0), R_umpd=np.random.default_rng(1),
                               ref=SimpleNamespace(cal=CAL))

    def test_recorded_at_the_first_renewal_offered_on_or_after_it(self) -> None:
        s = self.sim(4)
        v = s.st.v
        v["ownership"][2:] = "Financed"
        v["lease_end"][2:] = truth.LEASE_RUNNING
        due = day("2023-06-01")
        offer = np.array([due - 10, due, due - 10, due + 5])               # each renewal begins a month after the buyout
        renewal = np.full(4, due + 30)
        # (the company's own changes, priced in the offer, come first: then the customer's, here none)
        simulate._scheduled_at_renewal(s, np.ones(4, dtype=bool), renewal, offer)
        simulate._renewal_changes(s, np.ones(4, dtype=bool), renewal, np.full(4, 1e-9), np.zeros(4), offer)
        self.assertEqual(v["ownership"].tolist(), ["Leased", "Owned", "Financed", "Owned"])
        self.assertEqual(v["has_gap"].tolist(), [True, False, True, False])

    def test_a_buyout_is_recorded_as_the_policy_ends(self) -> None:
        s = self.sim(4)
        v = s.st.v
        due = day("2023-06-01")
        after = CAL.valuation_day + 30
        terms = pd.DataFrame({"pol": [0, 1, 2, 3], "s": [due - 100] * 4, "e": [due + 265, due + 265, after, due + 265],
                              "cancel_day": [-1, due + 20, -1, -1], "nonrenewal_reason": ["Underwriting", "", "Underwriting", ""]})
        simulate._settle_at_end(s, terms)
        # not renewed (by the valuation date), cancelled: recorded; not renewed after the valuation date, in force: not
        self.assertEqual(v["ownership"].tolist(), ["Owned", "Owned", "Leased", "Leased"])
        # (a policy that ended before the buyout leaves the car leased)
        s = self.sim(1)
        simulate._settle_at_end(s, pd.DataFrame({"pol": [0], "s": [due - 300], "e": [due - 10], "cancel_day": [-1],
                                                 "nonrenewal_reason": ["Underwriting"]}))
        self.assertEqual(s.st.v["ownership"].tolist(), ["Leased"])


class TripLengthTest(unittest.TestCase):
    """telematics.metrics: a car driven further a day makes longer trips (NHTS: 10.5 miles a trip at 28.5 miles a day),
    so trips a day stay few."""

    def test_trips_grow_slower_than_miles(self) -> None:
        n = 20_000
        r = np.random.default_rng(4)
        annual = np.exp(r.uniform(np.log(2_000), np.log(40_000), n))
        m = telematics.metrics(np.random.default_rng(3), np.ones(n), np.full(n, 40.0), annual, np.full(n, 5000.0), np.full(n, 90))
        length = m["miles"] / np.maximum(m["trips"], 1)
        per_day = m["trips"] / 90
        self.assertGreater(np.corrcoef(np.log(length), np.log(annual))[0, 1], 0.6)
        self.assertLess(np.quantile(per_day, 0.99), 8)
        mid = (annual > 9_500) & (annual < 11_500)                                       # about 28.5 miles a day
        self.assertAlmostEqual(np.median(length[mid]), telematics.TRIP_LENGTH["miles"], delta=1.0)

    def test_no_window_to_split(self) -> None:
        # a day on which no car has a window to score splits nothing (and does not fail)
        out = telematics.split_windows([0, 0], [0, 30], [5, 6], [], [], [])
        self.assertEqual([len(a) for a in out], [0, 0, 0, 0])
        w, s, e, d = telematics.split_windows([0, 0], [0, 30], [5, 6], [0], [10], [50])
        self.assertEqual((w.tolist(), s.tolist(), e.tolist(), d.tolist()), ([0, 0], [10, 30], [30, 50], [5, 6]))


class AuditChecksTest(unittest.TestCase):
    """validate.integrity_audit_v1118_vehicles and integrity_vehicle_finance on a small book: the checks pass, and fail
    on a book altered to show each finding."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.TemporaryDirectory()
        cfg = replace(C.Config(), n_policies=3000, seed=23, out_dir=Path(cls.tmp.name))
        cls.summary = generate(cfg)
        cls.t = validate.rebuild(validate.load(cfg.out_dir), cls.summary["start"], cls.summary["valuation"])
        cls.valuation = np.datetime64(cls.summary["valuation"])
        cls.start = np.datetime64(cls.summary["start"])
        cls.vt = pd.read_csv(Path(cls.tmp.name) / "answer_key" / "insured_vehicle_truth.csv")

    @classmethod
    def tearDownClass(cls) -> None:
        cls.tmp.cleanup()

    def run_checks(self, t: dict, vt=None, finance: bool = True) -> str:
        rep, out = validate.Report(calibrate=False), io.StringIO()
        with contextlib.redirect_stdout(out):
            validate.integrity_audit_v1118_vehicles(rep, t, self.valuation, self.vt if vt is None else vt, start=self.start)
            if finance:
                validate.integrity_vehicle_finance(rep, t, self.valuation, self.vt if vt is None else vt)
        return out.getvalue()

    def failed(self, t: dict, vt=None, finance: bool = True) -> list[str]:
        return [line.split("] ", 1)[1].split(":")[0] for line in self.run_checks(t, vt, finance).splitlines() if "[FAIL]" in line]

    def copy(self) -> dict:
        return {k: v.copy() for k, v in self.t.items()}

    def test_the_checks_pass(self) -> None:
        text = self.run_checks(self.copy())
        self.assertNotIn("[FAIL]", text)
        self.assertIn("bought new", text)

    def test_an_accident_reported_by_a_prior_carrier_after_the_driver_joined_fails(self) -> None:
        t = self.copy()
        inc, drv = t["driver_incident"], t["driver"]
        pc = inc.index[inc["source"] == "Prior Carrier Report"]
        if not len(pc):
            self.skipTest("no prior carrier report in this book")
        i = pc[0]
        added = drv.set_index("driver_id").loc[inc.loc[i, "driver_id"], "added_date"]
        inc.loc[i, "incident_date"] = str((pd.Timestamp(added) + pd.Timedelta(days=3)).date())
        self.assertTrue(any(f.startswith("no incident reported by a prior carrier") for f in self.failed(t)))

    def test_a_loan_too_long_for_an_old_car_fails(self) -> None:
        t = self.copy()
        veh, vmy = t["insured_vehicle"], t["vehicle_model_year"]
        my = vmy.set_index("vehicle_model_year_id")["model_year"]
        car = veh.set_index("insured_vehicle_id")
        own = car["ownership"].reindex(self.vt["insured_vehicle_id"]).to_numpy()
        model_year = my.reindex(car["vehicle_model_year_id"].reindex(self.vt["insured_vehicle_id"])).to_numpy()
        age = (pd.to_datetime(self.vt["loan_start_date"]) - pd.to_datetime(pd.Series(model_year - 1).astype(str).to_numpy() + "-10-01")).dt.days / 365.25
        old = self.vt.index[(own == "Financed") & (age >= 5.5).to_numpy()]
        if not len(old):
            self.skipTest("no loan begun on a car five or more years old")
        self.assertEqual(self.failed(t), [])
        vt = self.vt.copy()
        vt.loc[old[0], "loan_term_months"] = 84
        self.assertTrue(any(f.startswith("the answer key holds a loan or lease") for f in self.failed(t, vt)))
        vt = self.vt.copy()
        vt.loc[old[0], "loan_original_amount"] = C.LOAN_MIN_AMOUNT - 500
        self.assertTrue(any(f.startswith("the answer key holds a loan or lease") for f in self.failed(t, vt)))

    def test_a_car_joining_before_its_model_year_went_on_sale_fails(self) -> None:
        t = self.copy()
        veh, vmy = t["insured_vehicle"], t["vehicle_model_year"]
        my = vmy.set_index("vehicle_model_year_id")["model_year"].reindex(veh["vehicle_model_year_id"]).to_numpy()
        i = veh.index[my >= 2023][0]
        veh.loc[i, "added_date"] = f"{my[veh.index.get_loc(i)] - 1}-08-15"
        self.assertTrue(any(f.startswith("no car joins before its model year went on sale") for f in self.failed(t)))

    def test_a_buyout_shown_early_or_never_fails(self) -> None:
        bo = self.vt[self.vt["lease_end"].isin(["Purchased", "Purchased with a Loan"])]
        if not len(bo):
            self.skipTest("no lease bought out in this book")
        # a car bought out shown still leased after its policy ended
        t = self.copy()
        veh, term = t["insured_vehicle"], t["policy_term"]
        car = veh[veh["insured_vehicle_id"].isin(bo["insured_vehicle_id"]) & veh["removed_date"].isna()]
        if len(car):
            i = car.index[0]
            pid = veh.loc[i, "policy_id"]
            veh.loc[i, "ownership"] = "Leased"
            last = term.loc[term["policy_id"] == pid, "term_number"].idxmax()
            term.loc[last, ["cancel_date", "cancel_reason"]] = [str(self.valuation - np.timedelta64(1, "D")), "Insured Request"]
            self.assertTrue(any(f.startswith("a lease bought out is recorded at the first renewal") for f in self.failed(t, finance=False)))
        # a cash buyout's gap cover dropped on a row rated before the buyout
        t = self.copy()
        ex = t["exposure"]
        cash = self.vt.loc[self.vt["lease_end"] == "Purchased"].set_index("insured_vehicle_id")["lease_end_date"]
        r = ex[ex["insured_vehicle_id"].isin(cash.index)].sort_values(["insured_vehicle_id", "coverage_start_date", "exposure_id"])
        prev = r.groupby("insured_vehicle_id")["gap_coverage"].shift()
        drop = r[(prev == "Y") & (r["gap_coverage"] == "N") & (r["collision_premium"] > 0)]
        if not len(drop):
            self.skipTest("no cash buyout shown by its gap cover in this book")
        i = drop.index[0]
        ex.loc[i, "rating_date"] = str((pd.Timestamp(cash[ex.loc[i, "insured_vehicle_id"]]) - pd.Timedelta(days=5)).date())
        self.assertTrue(any(f.startswith("a lease bought out is recorded at the first renewal") for f in self.failed(t, finance=False)))


if __name__ == "__main__":
    unittest.main()
