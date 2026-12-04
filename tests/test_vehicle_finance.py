"""Unit tests for a car's own value, its loan or lease, gap cover and its plate.

Run with:  python -m unittest discover -s tests
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import validate  # noqa: E402
from autoins import config as C  # noqa: E402
from autoins import claims, identifiers, population, refdata, truth  # noqa: E402


class AmortizedBalanceTest(unittest.TestCase):
    """truth.amortized_balance is the standard amortization formula: it agrees with paying the loan down month by
    month, ends at nothing (or at a lease's residual value), and validate.py's own copy gives the same figures."""

    @staticmethod
    def month_by_month(amount, apr, n, k, balloon=0.0) -> float:
        i = apr / 12
        payment = (amount - balloon / (1 + i) ** n) * i / (1 - (1 + i) ** -n)
        owed = amount
        for _ in range(k):
            owed = owed * (1 + i) - payment
        return owed

    def test_a_textbook_loan(self) -> None:
        # $20,000 at 6% over 60 months: $386.66 a month, $16,463.94 owed after a year
        self.assertAlmostEqual(float(truth.amortized_balance(20_000, 0.06, 60, 12)), 16_463.94, places=2)
        self.assertEqual(float(truth.amortized_balance(20_000, 0.06, 60, 0)), 20_000.0)
        self.assertEqual(float(truth.amortized_balance(20_000, 0.06, 60, 60)), 0.0)

    def test_agrees_with_paying_month_by_month(self) -> None:
        for amount, apr, n, balloon in ((25_000, 0.079, 72, 0.0), (41_300, 0.021, 84, 0.0), (9_800, 0.24, 36, 0.0),
                                        (38_000, 0.065, 36, 20_900.0), (30_000, 0.049, 24, 18_600.0)):
            for k in (1, n // 3, n // 2, n - 1, n):
                self.assertAlmostEqual(float(truth.amortized_balance(amount, apr, n, k, balloon)),
                                       self.month_by_month(amount, apr, n, k, balloon), places=2, msg=(amount, apr, n, k))

    def test_falls_every_month_and_stays_within_the_loan(self) -> None:
        k = np.arange(0, 80)
        owed = truth.amortized_balance(30_000, 0.09, 72, k)
        self.assertTrue((np.diff(owed)[:72] < 0).all())
        self.assertTrue((owed[72:] == 0).all())                                  # nothing after the last instalment
        self.assertEqual(float(truth.amortized_balance(30_000, 0.09, 72, -5)), 30_000.0)   # the full amount before the first
        lease = truth.amortized_balance(40_000, 0.06, 36, k, 22_000)
        self.assertTrue((lease[36:] == 22_000).all())                            # a lease leaves its residual value owing
        self.assertTrue((lease >= 22_000).all() and (lease <= 40_000).all())

    def test_without_interest_it_falls_evenly(self) -> None:
        self.assertEqual(truth.amortized_balance(12_000, 0.0, 48, np.array([0, 12, 24, 48])).tolist(), [12_000, 9_000, 6_000, 0])
        self.assertEqual(float(truth.amortized_balance(0.0, 0.0, 0, 3)), 0.0)    # no loan: nothing owed, nothing divided by zero

    def test_the_validator_works_out_the_same_balance(self) -> None:
        r = np.random.default_rng(3)
        amount, apr = r.integers(2_000, 80_000, 500).astype(float), np.round(r.uniform(0.019, 0.24, 500), 4)
        n = r.choice([24, 36, 39, 48, 60, 72, 84], 500)
        k = r.integers(0, 90, 500)
        balloon = np.where(n < 50, np.round(amount * 0.55), 0.0)
        ours = truth.amortized_balance(amount, apr, n, k, balloon)
        theirs = validate.amortized_balance(amount, apr * 100, n, k, balloon)
        self.assertTrue(np.allclose(ours, theirs, atol=0.011))

    def test_the_loan_mix_averages_the_anchored_term(self) -> None:
        mean = sum(m * p for m, p in C.LOAN_TERM_P.items())
        self.assertAlmostEqual(sum(C.LOAN_TERM_P.values()), 1.0)
        self.assertAlmostEqual(sum(C.LEASE_TERM_P.values()), 1.0)
        self.assertAlmostEqual(mean, C.LOAN_YEARS * 12, delta=0.5)               # Experian: about 69 months


class LoanCalendarTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.cal = refdata.load(C.Config()).cal

    def test_months_later_is_the_day_that_many_months_are_completed(self) -> None:
        cal = self.cal
        r = np.random.default_rng(5)
        day, months = r.integers(-3_000, 1_500, 2_000), r.integers(1, 85, 2_000)
        end = truth.months_later(cal, day, months)
        self.assertTrue((cal.months_since(end, day) == months).all())
        self.assertTrue((cal.months_since(end - 1, day) == months - 1).all())
        d = lambda text: int((np.datetime64(text) - cal.start).astype(int))
        # the 31st in a short month: the instalment is due on the 1st of the month after
        self.assertEqual(int(truth.months_later(cal, np.array([d("2023-01-31")]), np.array([1]))[0]), d("2023-03-01"))
        self.assertEqual(int(truth.months_later(cal, np.array([d("2022-05-15")]), np.array([60]))[0]), d("2027-05-15"))

    def test_balance_by_date(self) -> None:
        cal = self.cal
        d = lambda text: int((np.datetime64(text) - cal.start).astype(int))
        v = {"loan_start": np.array([d("2022-03-10"), truth.NO_LOAN, d("2018-06-01"), d("2022-03-10")]),
             "ownership": np.array(["Financed", "Owned", "Leased", "Owned"], dtype=object),
             "loan_amount": np.array([20_000.0, 0.0, 30_000.0, 20_000.0]), "loan_apr": np.array([0.06, 0.0, 0.05, 0.06]),
             "loan_months": np.array([60, 0, 36, 60]), "loan_balloon": np.array([0.0, 0.0, 17_000.0, 0.0])}
        V = np.arange(4)
        on = lambda text: truth.loan_balance(v, V, np.full(4, d(text)), cal)
        self.assertEqual(on("2022-04-09").tolist(), [20_000.0, 0.0, 17_000.0, 0.0])        # before the first instalment
        first = on("2022-04-10")
        self.assertAlmostEqual(first[0], float(truth.amortized_balance(20_000, 0.06, 60, 1)))
        self.assertAlmostEqual(on("2023-03-10")[0], 16_463.94, places=2)
        self.assertEqual(on("2027-03-10")[0], 0.0)                                         # paid with the last instalment
        self.assertEqual(first[2], 17_000.0)                                               # a lease run past its term
        self.assertEqual(first[3], 0.0)                                                    # paid off early: recorded as owned
        # the warm-up's calendar begins earlier: its day numbers run ahead of the vehicles' own
        off = 365
        wcal = refdata.load(C.Config(start=str(cal.start - np.timedelta64(off, "D")))).cal
        self.assertEqual(truth.loan_balance(v, V, np.full(4, d("2023-03-10") + off), wcal, off).tolist(), on("2023-03-10").tolist())

    def test_running_loans_began_within_their_term_and_after_the_car_went_on_sale(self) -> None:
        r = np.random.default_rng(11)
        n = 20_000
        own = r.choice(np.array(["Owned", "Financed", "Leased"], dtype=object), n, p=[0.5, 0.4, 0.1])
        years = np.where(own == "Leased", r.uniform(0.3, 4.2, n), r.uniform(0.3, 20, n))
        months, elapsed = population.running_loans(np.random.default_rng(1), own, years)
        fin, lease = own == "Financed", own == "Leased"
        self.assertTrue((months[own == "Owned"] == 0).all())
        self.assertTrue(set(months[fin]) <= set(C.LOAN_TERM_P) and set(months[lease]) <= set(C.LEASE_TERM_P))
        self.assertTrue((elapsed[fin] <= months[fin] / 12 + 1e-9).all() and (elapsed <= years + 1e-9).all())
        self.assertTrue((elapsed[lease] >= years[lease] - C.LEASE_NEW_WITHIN_YEARS - 1e-9).all())      # a lease began on a new car
        # a loan still running is likelier a long one than the mix written (on a car of 5 to 8, mostly begun when it was
        # young), but no longer than lenders write on a car of its age when it began: an old car's are short
        mix = sum(m * p for m, p in C.LOAN_TERM_P.items())
        self.assertGreater(months[fin & (years >= 5) & (years < 8)].mean(), mix)
        self.assertTrue((months[fin] <= population.loan_term_cap(years - elapsed)[fin]).all())
        self.assertLess(months[fin & (years >= 13)].mean(), months[fin & (years >= 10) & (years < 13)].mean())
        self.assertLess(months[fin & (years >= 10) & (years < 13)].mean(), mix)
        # a lease that must still run a while (the opening book's, into the extract's first day) does; loans are as before
        runs = r.uniform(0, 1, n)
        months2, elapsed2 = population.running_loans(np.random.default_rng(1), own, years, runs)
        self.assertTrue((elapsed2[lease] <= months2[lease] / 12 - runs[lease] + 1e-9).all())
        self.assertTrue((elapsed2[lease] >= 0).all() and (elapsed2 <= years + 1e-9).all())
        self.assertTrue((months2[fin] == months[fin]).all() and np.allclose(elapsed2[fin], elapsed[fin]))


class CarValueTest(unittest.TestCase):
    def cars(self, **over) -> dict:
        v = {"msrp": np.full(3, 30_000.0), "model_year": np.full(3, 2019), "condition": np.ones(3), "service_day": np.full(3, -1_000),
             "odo_at": np.array([20_000.0, 26_700.0, 60_000.0]), "odo_day": np.zeros(3, dtype=np.int64), "true_miles": np.full(3, 9_750.0)}
        v.update(over)
        return v

    def test_norm_and_mileage_adjustment(self) -> None:
        self.assertEqual(truth.norm_miles(np.array([0, 1, 10, 20, 30])).tolist(),
                         [0, C.MILEAGE_NORM, 10 * C.MILEAGE_NORM, 20 * C.MILEAGE_NORM, 22.5 * C.MILEAGE_NORM])
        years = 1_000 / 365.25
        f = truth.mileage_factor(np.array([truth.norm_miles(years) - 10_000, truth.norm_miles(years), truth.norm_miles(years) + 10_000,
                                           400_000.0, 0.0]), years)
        self.assertTrue(np.allclose(f[:3], [1.04, 1.0, 0.96]))                   # 0.4% for each 1,000 miles
        self.assertEqual(f[3], C.MILEAGE_VALUE_RANGE[0])
        self.assertLessEqual(f[4], C.MILEAGE_VALUE_RANGE[1])

    def test_odometer_runs_on_at_the_true_mileage(self) -> None:
        v = self.cars()
        V = np.arange(3)
        self.assertTrue(np.allclose(truth.odometer(v, V, 365.25), v["odo_at"] + 9_750))
        self.assertTrue(np.allclose(truth.odometer(v, V, 0), v["odo_at"]))
        self.assertTrue(np.allclose(truth.odometer(v, V, -500), v["odo_at"] / 2))          # half the years in service, half the miles
        self.assertTrue(np.allclose(truth.odometer(v, V, -2_000), 0.0))                    # before it was first sold

    def test_two_cars_of_one_model_year_are_not_worth_the_same(self) -> None:
        cal = refdata.load(C.Config()).cal
        v = self.cars(condition=np.array([1.0, 1.0, 1.1]))
        V = np.arange(3)
        day = np.full(3, 400)
        book = truth.actual_cash_value(v["msrp"], v["model_year"], day, cal)
        own = truth.car_value(v, V, day, cal)
        self.assertTrue(own[0] > own[1] and own[2] < 1.1 * book[2])              # fewer miles: worth more; many: worth less
        self.assertTrue(np.allclose(own / book, truth.car_factor(v, V, day)))
        # a car driven hard loses value faster
        hard = self.cars(true_miles=np.full(3, 25_000.0))
        self.assertTrue((truth.car_factor(hard, V, np.full(3, 800)) < truth.car_factor(v, V, np.full(3, 800))).all())
        # the floor holds whatever the car's factor
        self.assertGreaterEqual(truth.actual_cash_value(np.array([9_000.0]), np.array([1990]), np.array([400]), cal, factor=0.5)[0],
                                C.MIN_VEHICLE_VALUE)

    def test_used_car_prices_before_the_extract(self) -> None:
        cal = refdata.load(C.Config()).cal
        d = lambda text: int((np.datetime64(text) - cal.start).astype(int))
        level = truth.used_car_level(cal, np.array([d("2018-07-01"), d("2020-07-01"), d("2021-07-01"), -1, 0, 1]))
        self.assertTrue(np.allclose(level[:3], [1.0, 1.05, 1.39], atol=0.002))
        self.assertTrue(abs(level[3] - level[4]) < 0.002 and level[5] == cal.used_car[1])  # the two meet on the first day
        # a car bought in 2019 was bought at 2019's prices, not at the 2022 peak
        then = truth.actual_cash_value(np.array([30_000.0]), np.array([2016]), np.array([d("2019-06-01")]), cal, history=True)[0]
        peak = truth.actual_cash_value(np.array([30_000.0]), np.array([2016]), np.array([d("2019-06-01")]), cal)[0]
        self.assertLess(then, 0.8 * peak)

    def test_gap_pays_the_shortfall_up_to_its_limit(self) -> None:
        value = np.array([20_000.0, 20_000.0, 20_000.0, 20_000.0, 20_000.0])
        owed = np.array([15_000.0, 20_010.0, 22_500.0, 31_000.0, 0.0])
        self.assertEqual(truth.gap_shortfall(owed, value).tolist(), [0.0, 0.0, 2_500.0, C.GAP_MAX_SHARE * 20_000, 0.0])


class EquipCarsTest(unittest.TestCase):
    """population.equip_cars: a car bought new has delivery miles, a lease starts on a new car, a loan starts the day
    the car was bought, only a financed or leased car with collision carries gap cover."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.cal = cal = refdata.load(C.Config()).cal
        r = np.random.default_rng(7)
        n = 30_000
        day = r.integers(0, 1_500, n)
        year = cal.date(day).astype("M8[Y]").astype(int) + 1970
        my = year - np.minimum(r.geometric(0.15, n) - 1, 30)
        own = r.choice(np.array(["Owned", "Financed", "Leased"], dtype=object), n, p=[0.6, 0.3, 0.1])
        my = np.where(own == "Leased", year, my)
        cls.veh = veh = pd.DataFrame(dict(model_year=my, msrp=r.uniform(18_000, 70_000, n), ownership=own,
                                          true_miles=r.uniform(2_000, 30_000, n), has_coll=(own != "Owned") | (r.random(n) < 0.5),
                                          added_day=day, bought_day=day))
        population.equip_cars(np.random.default_rng(1), cal, veh, r.normal(0, 1, n))

    def test_odometer_and_service_day(self) -> None:
        v, cal = self.veh, self.cal
        on_sale = population.on_sale_day(cal, v.model_year.to_numpy())
        self.assertTrue((v.service_day >= on_sale).all() and (v.service_day <= v.added_day).all())
        new = v.service_day == v.added_day
        self.assertTrue(v.odo0[new].between(*C.DELIVERY_MILES).all())            # bought new: delivery miles
        self.assertTrue(new[v.ownership == "Leased"].all())                      # a lease starts on a new car
        years = (v.added_day - on_sale) / 365.25
        self.assertTrue((v.odo0 <= C.PRIOR_MILEAGE_RANGE[1] * C.MILEAGE_NORM * years + C.DELIVERY_MILES[1]).all())
        self.assertTrue((v.odo0 == v.odo_at).all() and (v.odo_day == v.added_day).all())
        self.assertAlmostEqual(v.condition.mean(), 1.0, delta=0.005)
        self.assertAlmostEqual(np.log(v.condition).std(), C.CAR_CONDITION_SIGMA, delta=0.005)

    def test_loans_and_gap(self) -> None:
        v, cal = self.veh, self.cal
        fin, lease = (v.ownership != "Owned").to_numpy(), (v.ownership == "Leased").to_numpy()
        self.assertTrue((v.loan_start[fin] == v.bought_day[fin]).all() and (v.loan_start[~fin] == truth.NO_LOAN).all())
        self.assertTrue(set(v.loan_months[fin & ~lease]) <= set(C.LOAN_TERM_P) and set(v.loan_months[lease]) <= set(C.LEASE_TERM_P))
        self.assertTrue((v.loan_months[~fin] == 0).all() and (v.loan_amount[~fin] == 0).all())
        self.assertTrue(v.loan_apr[fin].between(C.LOAN_APR["low"], C.LOAN_APR["high"]).all())
        self.assertTrue((v.loan_balloon[lease] > 0).all() and (v.loan_balloon[~lease] == 0).all())
        self.assertTrue((v.loan_balloon < v.loan_amount)[lease].all())
        self.assertTrue((cal.months_since(v.loan_end[fin].to_numpy(), v.loan_start[fin].to_numpy()) == v.loan_months[fin]).all())
        # the amount is a share of the car's own value that day
        cols = {c: v[c].to_numpy() for c in truth.VALUE_COLUMNS}
        value = truth.car_value(cols, slice(None), v.added_day.to_numpy(), cal, history=True)
        ltv = (v.loan_amount / value)[fin & ~lease]
        self.assertTrue(ltv.between(C.LOAN_TO_VALUE["low"] - 0.01, C.LOAN_TO_VALUE["high"] + 0.01).all())
        self.assertGreater((ltv > 1.0).mean(), 0.2)                              # negative equity from the first day, for some
        # a lease is written at about the car's price new, and its residual is a share of that price
        lease_ = np.asarray(lease, dtype=bool)
        price = v.msrp.to_numpy()[lease_]
        cost = v.loan_amount.to_numpy()[lease_] / price
        self.assertTrue(((cost >= C.LEASE_COST[0] - 0.001) & (cost <= C.LEASE_COST[1] + 0.001)).all())
        self.assertTrue(np.isin(np.round(v.loan_balloon.to_numpy()[lease_] / price, 2), list(C.LEASE_RESIDUAL.values())).all())
        # gap cover: only with a loan or lease and collision; likelier on a lease, and when more was borrowed
        self.assertFalse(v.has_gap[~fin | ~v.has_coll.to_numpy()].any())
        self.assertGreater(v.has_gap[lease].mean(), v.has_gap[fin & ~lease].mean())
        loans = v[fin & ~lease]
        high = (loans.loan_amount / value[fin & ~lease]) > 1.05
        self.assertGreater(loans.has_gap[high].mean(), loans.has_gap[~high].mean() + 0.03)


class PlateTest(unittest.TestCase):
    def test_formats(self) -> None:
        self.assertEqual(identifiers.plate_text(0), "AA 00000")
        self.assertEqual(identifiers.plate_text(100_000), "AB 00000")
        self.assertEqual(identifiers.plate_text(2_612_345), "BA 12345")
        self.assertEqual(identifiers.plate_text(26 ** 2 * 100_000 - 1), "ZZ 99999")
        self.assertEqual(identifiers.plate_text(0, older=True), "A00 0000")
        self.assertEqual(identifiers.plate_text(15_123_456, older=True), "P12 3456")
        for text, ok in (("AB 12345", True), ("P12 3456", True), ("AB12345", False), ("ab 12345", False), ("ABC 1234", False),
                         ("A1 23456", False), ("AB 123456", False), ("", False)):
            self.assertEqual(identifiers.plate_is_valid(text), ok, text)

    def test_one_number_one_plate(self) -> None:
        r = np.random.default_rng(2)
        for older, most in ((False, 26 ** 2 * 100_000), (True, 26 * 1_000_000)):
            serial = np.unique(r.integers(0, most, 50_000))
            plates = [identifiers.plate_text(k, older) for k in serial]
            self.assertEqual(len(set(plates)), len(serial))
            self.assertTrue(all(identifiers.plate_is_valid(p_) for p_ in plates))
            self.assertEqual(plates, sorted(plates))                              # a later number reads later

    def test_plates_are_unique_valid_and_rise_with_the_day_of_issue(self) -> None:
        cal = refdata.load(C.Config()).cal
        r = np.random.default_rng(4)
        registered = np.r_[r.integers(-6_000, cal.valuation_day + 1, 40_000), np.full(500, 100)]     # many on one day too
        plates = identifiers.license_plates(C.Config(), cal, registered)
        again = identifiers.license_plates(C.Config(), cal, registered)
        self.assertEqual(list(plates), list(again))                               # the same seed, the same plates
        self.assertEqual(len(set(plates)), len(plates))
        self.assertTrue(all(identifiers.plate_is_valid(p_) for p_ in plates))
        current = np.array([len(p_.split(" ")[0]) == 2 for p_ in plates])
        new_series = int((np.datetime64(identifiers.PLATE_SERIES[False][0]) - cal.start).astype(int))
        self.assertTrue(current[registered >= new_series].all())                  # a car bought since 2017: the current series
        kept = ~current[registered < new_series]
        self.assertAlmostEqual(kept.mean(), identifiers.PLATE_KEPT_OLDER_P, delta=0.02)
        late = np.flatnonzero(registered >= new_series)
        order = late[np.argsort(registered[late], kind="stable")]
        by_day = pd.Series(plates[order]).groupby(registered[order]).agg(["min", "max"])
        self.assertTrue((by_day["min"].to_numpy()[1:] > by_day["max"].to_numpy()[:-1]).all())


class LenderPayoffTest(unittest.TestCase):
    """claims._schedule pays a total loss's lender the loan balance, never more than the settlement, and the owner the
    rest; a lessor takes it all; gap cover is all the lender's; nobody is paid a few dollars."""

    def test_who_is_paid(self) -> None:
        cal = refdata.load(C.Config()).cal
        cases = [  # coverage, total, ownership, paid, balance
            ("COLL", True, "Financed", 10_000.00, 6_000.00), ("COLL", True, "Financed", 10_000.00, 15_000.00),
            ("COMP", True, "Leased", 10_000.00, 3_000.00), ("COLL", True, "Financed", 10_000.00, 9_990.00),
            ("GAP", False, "Financed", 2_000.00, 15_000.00), ("COLL", True, "Owned", 10_000.00, 0.0),
            ("COLL", False, "Financed", 3_000.00, 6_000.00)]
        for seed in range(40):
            n = len(cases)
            f = pd.DataFrame(cases, columns=["cvg", "total", "ownership", "paid", "loan_balance"]).assign(
                fid=np.arange(n), occ=np.arange(n), peril="AF_MV", open_day=100, close_day=140, gross=10_000.0, expense=0.0,
                suit_day=claims.NO_DAY, salvage=0.0, subro=0.0, retained=False, cap=np.inf)
            pays, out = claims._schedule(f, np.random.default_rng(seed), cal)
            loss = pays[pays.kind == "Loss"]
            self.assertTrue((loss.amount >= C.MIN_CLAIM_PAYMENT).all())
            total = loss.groupby("fid").amount.sum().reindex(range(n)).round(2)
            self.assertEqual(total.tolist(), [c[3] for c in cases])                # every feature pays its settlement
            lien = loss[loss.role == "lien"].groupby("fid").amount.sum().reindex(range(n)).fillna(0.0).round(2)
            self.assertAlmostEqual(lien[0], 6_000.00, delta=C.MIN_CLAIM_PAYMENT)   # the balance (a supplement's few dollars aside)
            self.assertEqual(lien[1], 10_000.00)                                   # more owed than the car paid: all of it
            self.assertEqual(lien[2], 10_000.00)                                   # a lessor takes the settlement
            self.assertEqual(lien[3], 10_000.00)                                   # no $10 check to the owner
            self.assertEqual(lien[4], 2_000.00)                                    # gap cover is the lender's
            self.assertEqual(lien[5], 0.0)
            self.assertEqual(lien[6], 0.0)                                         # a repair is not the lender's
            self.assertLessEqual(lien[0], 6_000.00 + C.MIN_CLAIM_PAYMENT)


if __name__ == "__main__":
    unittest.main()
