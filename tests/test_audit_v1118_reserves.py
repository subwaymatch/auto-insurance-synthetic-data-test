"""The claims and reserves fixes after v1.1.18's review: an injury feature's opening reserve does not tell whether the
claimant will pursue it (claims._presentation); a total loss is reserved on the company's own estimate of the car's
value until the car is valued, and settled no sooner than the business day after its valuation (claims.Development.add,
claims._reserve_history, truth.rated_cap); a total loss's rental is paid for the days to its settlement and a few more,
and the feature's ultimate is what it pays.

Run with:  python -m unittest discover -s tests"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest import mock

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from autoins import claims, refdata, truth  # noqa: E402
from autoins import config as C  # noqa: E402

NAN = np.nan


def business_days(cal, a, b) -> int:
    """Business days from day a to day b: b is the k-th business day after a."""
    return int(np.busday_count(cal.date(a).astype("M8[D]"), cal.date(b).astype("M8[D]"), holidays=refdata.HOLIDAYS))


class RatedCapTest(unittest.TestCase):
    """truth.rated_cap: what a car's own cover could pay as the company reckons it before the car is valued, from the
    value on its exposure row (rounded to $10, as tables.py writes `vehicle_value`)."""

    def test_the_value_on_the_exposure_row_less_the_deductible(self) -> None:
        acv = np.array([9_987.40, 16_004.99, 400.0, 1_500.0])
        got = truth.rated_cap(acv, np.array([500.0, 250.0, 500.0, 250.0]), np.array([np.inf, 15_000.0, np.inf, np.inf]))
        self.assertEqual(got.tolist(), [9_490.0, 14_750.0, 0.0, 1_250.0])
        row = pd.Series(acv).round(-1).astype(int)                     # tables.py: exposure.vehicle_value
        self.assertEqual((row - 500).clip(lower=0).tolist()[0], 9_490)


class OutstandingCapsTest(unittest.TestCase):
    """claims._outstanding with several caps by date: before the car is valued the company's estimate (a multiple of
    the reserve's rounding), from the valuation the car's exact value less the deductible, and the replacement's tax
    and fees only once the purchase is shown."""

    def test_each_cap_holds_from_its_day(self) -> None:
        ev = pd.DataFrame({"fid": [1, 1, 1, 1], "day": [10, 20, 40, 60], "order": [0, 0, 0, 0],
                           "est": [20_000.0, NAN, NAN, 20_000.0], "pay": 0.0, "txn": ["Open", "Review", "Review", "Review"]})
        exact, tax = 9_487.40, 712.60
        cap = pd.Series([exact + tax], index=[1])
        early = [(pd.Series([exact], index=[1]), pd.Series([60], index=[1])),       # tax and fees from day 60
                 (pd.Series([9_450.0], index=[1]), pd.Series([20], index=[1]))]     # the estimate before day 20
        out = claims._outstanding(ev, "Loss", claims.MIN_RESERVE, cap, early=early)
        self.assertEqual(out[["day", "outstanding"]].values.tolist(), [[10, 9_450.0], [20, exact], [60, exact + tax]])
        # (one pair, as before)
        out = claims._outstanding(ev, "Loss", claims.MIN_RESERVE, cap, early=early[0])
        self.assertEqual(out[["day", "outstanding"]].values.tolist(), [[10, exact], [60, exact + tax]])


def presentation_fixture():
    """Four bodily injury features of claims reported on day 100: a precautionary one on an at-fault crash (never
    pursued), a pursued one on an at-fault crash set up at first notice (settled on day 400), the same set up later
    (day 130), and a claim against an insured not at fault (liability denied)."""
    f = pd.DataFrame(dict(
        fid=[1, 2, 3, 4], occ=[1, 2, 3, 4], cvg="BI", peril=["AF_MV", "AF_MV", "AF_MV", "NAF"], day=95,
        notice=100, open_day=[100, 100, 130, 100], close_day=[300, 400, 400, 250], final_close_day=[300, 400, 400, 250],
        at_fault=[True, True, True, False], nominal=[True, False, False, True], denied=False,
        paid=[0.0, 20_000.0, 20_000.0, 0.0], cap=25_000.0, room=np.inf, reopen_day=claims.NO_DAY, supp=0.0,
        suit_day=claims.NO_DAY, expense=0.0))
    pays = pd.DataFrame(dict(fid=[2, 3], day=[400, 400], kind="Loss", txn="Final Payment", amount=[20_000.0, 20_000.0]))
    return f, pays


class PresentationTest(unittest.TestCase):
    """claims._presentation and _reserve_history: some precautionary injury features open on the formula reserve and are
    cut to the nominal one once the claimant has not come forward; some pursued ones set up at first notice open on the
    nominal reserve and are raised once the claimant presents, before the settlement; a claim against an insured not
    at fault is nominal throughout (finding C1). The formula and nominal reserves are set far apart here, so each
    reserve shows which it is: the formula reserve is the $25,000 limit, the nominal one the $250 floor."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.cal = refdata.load(C.Config()).cal

    def history(self, p_formula: float, p_nominal: float, R=None) -> dict:
        f, pays = presentation_fixture()
        with mock.patch.object(claims, "PRECAUTION_FORMULA_P", p_formula), \
                mock.patch.object(claims, "UNPRESENTED_NOMINAL_P", p_nominal), \
                mock.patch.dict(claims.FORMULA_RESERVE, {"BI": 1_000_000}), mock.patch.dict(claims.NOMINAL_RESERVE, {"BI": 10}):
            res = claims._reserve_history(f, pays, self.cal, np.random.default_rng(0), R)
        res = res[res.rtype == "Loss"].sort_values(["fid", "day"], kind="stable")
        return {k: g[["day", "txn", "outstanding"]].values.tolist() for k, g in res.groupby("fid")}

    def test_the_opening_reserve_does_not_tell(self) -> None:
        h = self.history(1.0, 1.0, np.random.default_rng(5))
        lo, hi = claims.PRESENTATION_DAYS
        # the precautionary feature opens on the formula reserve and is cut to the nominal one at a review 30 to 90 days
        # in, on a business day
        a = h[1]
        self.assertEqual(a[0][:3], [100, "Initial Reserve", 25_000.0])
        cut = [d for d, txn, out in a if txn == "Reserve Review" and out == 250.0]
        self.assertTrue(cut and 100 + lo - 2 <= cut[0] <= 100 + hi + 4 and self.cal.is_business(cut[0]), a)
        self.assertTrue(all(out == 250.0 for d, txn, out in a if cut[0] <= d < 300), a)
        self.assertEqual(a[-1][1:], ["Close", 0.0])
        # the pursued one set up at first notice opens on the nominal reserve and is raised once the claimant presents,
        # before it is settled
        b = h[2]
        self.assertEqual(b[0][:3], [100, "Initial Reserve", 250.0])
        raised = [d for d, txn, out in b if txn == "Reserve Review" and out == 25_000.0]
        lo, hi = claims.PRESENTED_DAYS
        self.assertTrue(raised and 100 + lo - 2 <= raised[0] <= 100 + hi + 4 and raised[0] < 400, b)
        # one set up after the first notice (the claimant came forward) opens on the formula reserve
        self.assertEqual(h[3][0][:3], [130, "Initial Reserve", 25_000.0])
        # a claim against an insured not at fault is nominal throughout
        self.assertTrue(all(out == 250.0 for d, txn, out in h[4][:-1]), h[4])

    def test_shares_and_the_old_rule(self) -> None:
        # none drawn: every precautionary feature nominal throughout, every pursued one on the formula reserve
        for R in (None, np.random.default_rng(5)):
            h = self.history(0.0, 0.0, R)
            self.assertTrue(all(out == 250.0 for d, txn, out in h[1][:-1]), h[1])
            self.assertEqual(h[2][0][:3], [100, "Initial Reserve", 25_000.0])
        h = self.history(1.0, 1.0, None)
        self.assertEqual(h[1][0][2], 250.0)
        self.assertEqual(h[2][0][2], 25_000.0)

    def test_a_claimant_settling_soon_presents_first(self) -> None:
        f, pays = presentation_fixture()
        settled = np.array([300, 112, 400, 250])
        with mock.patch.object(claims, "UNPRESENTED_NOMINAL_P", 1.0):
            start, end, change, cut, raised = claims._presentation(f, settled, self.cal, np.random.default_rng(1))
        self.assertTrue(raised[1] and not raised[2] and not raised[0] and not raised[3])
        self.assertTrue(100 < change[1] < 112 and self.cal.is_business(change[1]))
        self.assertEqual((start[1], end[1]), (claims.NO_DAY, change[1]))
        self.assertEqual((start[3], end[3]), (claims.NO_DAY, claims.NEVER))      # liability denied: nominal throughout


def total_loss_fixture(seed: int):
    """A financed car written off in a crash on day 200 (not at fault): collision pays its exact value less the $500
    deductible; gap cover pays the lender's shortfall; the household rented a car (at $45 a day, on the $50 a day,
    $1,500 option) for 60 days."""
    acv, ded = 9_987.40 + seed, 500.0
    occ = pd.DataFrame(dict(occ=[1], day=[200], peril=["NAF"], cat=-1, at_fault=False, pol=[0], veh=[0], drv=[0],
                            fault=[0], notice=[201], ownership=["Financed"], loan_balance=[12_000.0]))
    feat = pd.DataFrame(dict(
        occ=1, cvg=["COLL", "GAP", "RENT"], claimant=1, gross=[acv, 2_012.60, 60 * 45.0],
        paid=[acv - ded, 2_012.60, 1_500.0], cwp=False, total=[True, False, False], salvage=[2_000.0, 0.0, 0.0],
        subro=0.0, retained=False, nominal=False, um_type="", offset=0.0, cap=[acv - ded, 0.25 * acv, 1_500.0],
        room=np.inf, rent_days=[0.0, 0.0, 60.0], death=False, injured=-1, ded_back=0.0, repair_days=0.0,
        rated=[truth.rated_cap(acv, ded), NAN, NAN]))
    return occ, feat, acv, ded


class TotalLossValuationTest(unittest.TestCase):
    """claims.Development.add: a total loss is valued 3 to 10 business days after its feature opens; until then its
    reserve is within the company's own estimate (the exposure row's value less the deductible, rounded down to $50);
    from the valuation it is the valued settlement; it is settled no sooner than the next business day, its file
    staying open for it; gap cover opens no sooner than the valuation (finding C3). Its rental is paid for the days to
    the settlement and at most five more, and every feature pays its ultimate to the cent (finding C5)."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.cal = refdata.load(C.Config()).cal

    def test_valued_before_settled(self) -> None:
        cal = self.cal
        for seed in range(12):
            occ, feat, acv, ded = total_loss_fixture(seed)
            dev = claims.Development(cal, np.random.default_rng(seed), np.random.default_rng(100 + seed),
                                     np.random.default_rng(200 + seed), np.random.default_rng(300 + seed))
            with mock.patch.dict(claims.FORMULA_RESERVE, {"COLL": 50_000}):     # (the formula reserve above the car's value)
                dev.add(occ, feat)
            _, f, pays, res = dev.result()
            f = f.set_index("cvg")
            car, gap, rent = (int(f.loc[k, "fid"]) for k in ("COLL", "GAP", "RENT"))
            loss = pays[pays.kind == "Loss"]
            mine = loss[loss.fid == car]
            settled = int(mine[mine.txn == "Final Payment"].day.min())
            od = int(f.loc["COLL", "open_day"])
            self.assertGreaterEqual(business_days(cal, od, settled), claims.VALUATION_BUSINESS_DAYS[0] + 1, seed)
            self.assertTrue(cal.is_business(settled) and settled <= int(f.loc["COLL", "close_day"]), seed)
            # the reserve: the estimate, a multiple of $50, until the valuation; then the valued settlement to the cent
            # (or, when part of it is paid later on a reopened file, the first settlement rounded to $50)
            r = res[(res.fid == car) & (res.rtype == "Loss")].sort_values("day", kind="stable")
            estimate = np.floor(truth.rated_cap(acv, ded) / 50) * 50
            self.assertEqual(r.iloc[0].txn, "Initial Reserve")
            self.assertEqual(float(r.iloc[0].outstanding), estimate)
            self.assertNotAlmostEqual(float(r.iloc[0].outstanding), acv - ded, delta=1.0)
            first = acv - ded - float(f.loc["COLL", "supp"])
            valued = r[(r.txn == "Reserve Review") & ((r.outstanding - first).abs() < (0.005 if first == acv - ded else 50))]
            self.assertGreaterEqual(len(valued), 1, (seed, r.values.tolist()))
            vday = int(valued.day.iloc[0])
            self.assertTrue(claims.VALUATION_BUSINESS_DAYS[0] <= business_days(cal, od, vday) <= claims.VALUATION_BUSINESS_DAYS[1], seed)
            self.assertTrue((r[r.day < vday].outstanding <= estimate).all() and vday < settled, seed)
            # gap cover is set up once the car is found a total loss
            self.assertGreaterEqual(int(f.loc["GAP", "open_day"]), vday, seed)
            # the rental: for the days to the settlement and at most five more, at what it cost a day within the limit
            days = float(f.loc["RENT", "rent_days"])
            self.assertLessEqual(days, settled - 200 + claims.TOTAL_LOSS_RENTAL_GRACE_DAYS, seed)
            self.assertAlmostEqual(float(f.loc["RENT", "paid"]), round(min(days * 45.0, 1_500.0), 2), places=2)
            # every feature pays its ultimate (the answer key's) to the cent
            for fid, k in ((car, "COLL"), (gap, "GAP"), (rent, "RENT")):
                self.assertAlmostEqual(float(loss[loss.fid == fid].amount.sum()), float(f.loc[k, "paid"]), places=2)

    def test_a_rental_ending_before_the_settlement_is_left_alone(self) -> None:
        occ, feat, _, _ = total_loss_fixture(0)
        feat.loc[2, ["rent_days", "gross", "paid"]] = [6.0, 270.0, 270.0]
        dev = claims.Development(self.cal, np.random.default_rng(0), np.random.default_rng(1), np.random.default_rng(2),
                                 np.random.default_rng(3))
        dev.add(occ, feat)
        _, f, pays, _ = dev.result()
        rent = f[f.cvg == "RENT"]
        self.assertEqual((float(rent.rent_days.iloc[0]), float(rent.paid.iloc[0])), (6.0, 270.0))


class DeniedCloseTest(unittest.TestCase):
    """claims.Development.add: a claim denied at the desk (an excluded driver at the wheel) closes every feature within
    DENIAL_CLOSE_MAX_DAYS of opening, on a business day. The worst case: a crash reported on a Sunday, its features
    opened that day and due to close 34 or 35 days on, a weekend, the week after which holds a holiday (Sunday 10 May
    2026: 35 days on is Sunday 14 June, and Friday 19 June is Juneteenth). Spreading such a close over the next five
    business days carried it as far as 22 June, 43 days after the opening. Some of the policies stood cancelled at the
    loss and are reinstated only after the limit: nothing is paid on a denied claim, so that does not hold it open."""

    def test_closed_within_the_limit_on_a_business_day(self) -> None:
        cal = refdata.load(C.Config()).cal
        sunday = int((np.datetime64("2026-05-10") - cal.start.astype("M8[D]")).astype(int))
        self.assertEqual(str(cal.date(sunday))[:10], "2026-05-10")
        self.assertFalse(cal.is_business(sunday))
        self.assertFalse(cal.is_business(sunday + 40))                  # 19 June 2026, Juneteenth
        k = 400
        occ = pd.DataFrame(dict(occ=np.arange(k), day=sunday - 1, peril="AF_MV", cat=-1, at_fault=True, pol=np.arange(k),
                                veh=0, drv=0, fault=100, notice=sunday, excl=0,
                                hold=np.where(np.arange(k) % 10 == 0, sunday + 50, claims.NO_DAY)))
        cvg = np.array(["COLL", "PD", "BI"] * k)
        feat = pd.DataFrame(dict(
            occ=np.repeat(np.arange(k), 3), cvg=cvg, claimant=1, gross=0.0, paid=0.0, cwp=True, total=False, salvage=0.0,
            subro=0.0, retained=False, nominal=cvg == "BI", um_type="", offset=0.0,
            cap=np.select([cvg == "COLL", cvg == "PD"], [9_500.0, 25_000.0], 50_000.0), room=np.inf, rent_days=0.0,
            death=False, injured=-1, ded_back=0.0, repair_days=0.0, rated=np.where(cvg == "COLL", 9_500.0, NAN)))
        for seed in range(3):
            dev = claims.Development(cal, np.random.default_rng(seed), np.random.default_rng(10 + seed),
                                     np.random.default_rng(20 + seed), np.random.default_rng(30 + seed))
            dev.add(occ, feat)
            _, f, pays, res = dev.result()
            days = (f.close_day - f.open_day).to_numpy()
            # (the first coverage set up opens the day of the notice, the others may be set up later, by staff)
            self.assertTrue(len(f) == 3 * k and (f.open_day == sunday).sum() >= k, (seed, f.open_day.value_counts().head()))
            self.assertLessEqual(int(days.max()), claims.DENIAL_CLOSE_MAX_DAYS, seed)
            self.assertTrue(cal.is_business(f.close_day.to_numpy()).all(), seed)
            # (the limit binds on some: the test reaches the worst case) and nothing is paid
            self.assertGreaterEqual(int((days >= claims.DENIAL_CLOSE_MAX_DAYS - 2).sum()), 5, seed)
            self.assertEqual(len(pays[pays.kind == "Loss"]), 0, seed)
            self.assertTrue((f.final_close_day == f.close_day).all(), seed)


if __name__ == "__main__":
    unittest.main()
