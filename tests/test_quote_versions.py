"""Quote versions and underwriting declines (autoins/quotes.py, validate.integrity_quote_versions).

Run with:  python -m unittest tests.test_quote_versions"""
from __future__ import annotations

import contextlib
import io
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import validate  # noqa: E402
from autoins import config as C  # noqa: E402
from autoins import quotes, telematics  # noqa: E402
from autoins.pipeline import generate  # noqa: E402
from autoins.refdata import MAJOR_HOLIDAYS  # noqa: E402

MAIN = ["BI", "PD", "UM", "MED", "COLL", "COMP"]            # the coverages the multi-car discount is filed for


class PriceTest(unittest.TestCase):
    """quotes._price: a version's premium from the last version's premiums by car and coverage and the plan's factors."""

    def setUp(self) -> None:
        # quote 0: two cars, 100/300, in the telematics program, 6 months; quote 1: one car, 25/50, not in it, 12 months
        self.plan = SimpleNamespace(factors={c: {"multi_car": [1.0, 0.9] if c in MAIN else [1.0, 1.0],
                                                 "occasional_youthful": [1.0, 1.25]} for c in C.COVERAGES})
        prem = {"BI": [200.0, 150.0, 300.0], "PD": [100.0, 90.0, 180.0], "UM": [40.0, 30.0, 50.0], "MED": [20.0, 0.0, 30.0],
                "COLL": [300.0, 0.0, 500.0], "COMP": [80.0, 0.0, 120.0], "RENT": [15.0, 0.0, 30.0], "TOW": [5.0, 0.0, 10.0],
                "UMPD": [0.0, 12.0, 0.0]}                  # (no car here carries gap cover, a load on COLL and COMP)
        self.cars = pd.DataFrame({"quote": [0, 0, 1], "multi_car": [1, 1, 0], "occasional": [0, 1, 0], "driver_age": [40, 38, 30],
                                  "um_follows": [True, False, True], "keep": [0.95, 0.95, 1.0], **prem})
        self.final = pd.DataFrame({"bi_opt": [2, 0], "telematics": [True, False], "term_months": [6, 12], "n_veh": [2, 1]})
        self.car_total = self.cars[[c for c in C.COVERAGES if c in self.cars]].sum(axis=1).to_numpy()
        self.annual = np.array([(self.car_total[0] + self.car_total[1]) * 2, self.car_total[2]])

    def price(self, **changed) -> np.ndarray:
        f = self.final
        a = dict(bi=f.bi_opt.to_numpy(), tele=f.telematics.to_numpy(), term=f.term_months.to_numpy(), level=np.ones(2),
                 without=np.full(2, -1), extra=np.full(2, -1), extra_factor=np.ones(2), no_occasional=np.zeros(2, dtype=bool))
        a.update({k: np.asarray(v) for k, v in changed.items()})
        return quotes._price(self.plan, self.cars, f, **a)

    def test_the_last_versions_own_choices_give_its_premium(self) -> None:
        np.testing.assert_allclose(self.price(), self.annual)

    def test_a_limit_moves_liability_by_the_plans_limit_factors(self) -> None:
        bi, pd_, um = C.BI_LIMIT_FACTOR, C.PD_LIMIT_FACTOR, C.UM_LIMIT_FACTOR
        got = self.price(bi=[3, 1])
        # quote 0, option 2 to 3: both cars' BI and PD; uninsured motorist only on the car whose limit matches
        want0 = self.annual[0] + 2 * ((200 + 150) * (bi[3] / bi[2] - 1) + (100 + 90) * (pd_[3] / pd_[2] - 1) + 40 * (um[3] / um[2] - 1))
        want1 = self.annual[1] + 300 * (bi[1] / bi[0] - 1) + 180 * (pd_[1] / pd_[0] - 1) + 50 * (um[1] / um[0] - 1)
        np.testing.assert_allclose(got, [want0, want1], atol=0.05)
        self.assertTrue((got > self.annual).all() and (self.price(bi=[1, 0])[0] < self.annual[0]))

    def test_the_telematics_discount_comes_off_and_goes_on_the_discounted_coverages(self) -> None:
        disc = 1 - telematics.PARTICIPATION_DISCOUNT
        discounted = self.cars[telematics.DISCOUNTED_COVERAGES].sum(axis=1).to_numpy()
        got = self.price(tele=[False, True])
        want0 = self.annual[0] + 2 * (discounted[0] + discounted[1]) * (1 / disc - 1)       # quote 0 leaves: no discount
        want1 = self.annual[1] - discounted[2] * (1 - disc)                                 # quote 1 joins
        np.testing.assert_allclose(got, [want0, want1], atol=0.05)

    def test_a_term_changes_the_premium_only_by_rounding(self) -> None:
        got = self.price(term=[12, 6])
        np.testing.assert_allclose(got[0], self.annual[0], atol=1e-9)            # a doubled premium is the same per year
        self.assertLessEqual(abs(got[1] - self.annual[1]), 0.01 * 2 * len(C.COVERAGES))

    def test_the_rate_level_scales_every_coverage(self) -> None:
        np.testing.assert_allclose(self.price(level=[1.08, 0.98]), self.annual * [1.08, 0.98], atol=0.05)

    def test_a_car_not_yet_added_leaves_and_takes_the_multi_car_discount_with_it(self) -> None:
        got = self.price(without=[1, -1])
        main = self.cars.loc[0, MAIN].sum()
        self.assertAlmostEqual(got[0], 2 * (self.car_total[0] + main * (1 / 0.9 - 1)), delta=0.05)
        self.assertAlmostEqual(got[1], self.annual[1])

    def test_a_car_since_removed_brings_the_multi_car_discount_and_its_own_premium(self) -> None:
        got = self.price(extra=[-1, 2], extra_factor=[1.0, 0.8])
        main, other = self.cars.loc[2, MAIN].sum(), self.cars.loc[2, ["RENT", "TOW"]].sum()
        self.assertAlmostEqual(got[1], (main * 0.9 + other) * 1.8, delta=0.05)
        self.assertAlmostEqual(got[0], self.annual[0])

    def test_the_occasional_youthful_surcharge_goes_with_its_driver(self) -> None:
        got = self.price(no_occasional=[True, True])
        self.assertAlmostEqual(got[0], 2 * (self.car_total[0] + self.car_total[1] / 1.25), delta=0.05)
        self.assertAlmostEqual(got[1], self.annual[1])              # no car of quote 1 carries it


class DrawTest(unittest.TestCase):
    def test_choose_never_takes_a_column_of_no_weight(self) -> None:
        r = np.random.default_rng(1)
        w = np.array([[0.0, 2.0, 0.0, 1.0, 0.0]] * 2000)
        got = np.bincount(quotes._choose(r.random(2000), w), minlength=5)
        self.assertEqual(got[[0, 2, 4]].tolist(), [0, 0, 0])
        self.assertAlmostEqual(got[1] / 2000, 2 / 3, delta=0.04)

    def test_pick_takes_one_eligible_row_of_each_group(self) -> None:
        group = np.array([0, 0, 0, 1, 1, 3])
        eligible = np.array([False, True, True, False, False, True])
        seen = set()
        for seed in range(30):
            got = quotes._pick(np.random.default_rng(seed), group, eligible, 4)
            self.assertEqual(got[[1, 2, 3]].tolist(), [-1, -1, 5])
            seen.add(int(got[0]))
        self.assertEqual(seen, {1, 2})
        self.assertEqual(quotes._pick(np.random.default_rng(0), np.array([], dtype=int), np.array([], dtype=bool), 2).tolist(), [-1, -1])

    def test_declines_are_prospects_of_their_own_declined_for_a_reason_they_show(self) -> None:
        # a pool of prospects (quotes._pool, stood in for here): a flagged record; no prior insurance and a low score;
        # both; a low score with prior insurance; no score; a clean one. Whether they would have bought does not matter
        pool = pd.DataFrame({"hh": [10, 11, 12, 13, 14, 15], "rule": [1, -1, 0, -1, -1, -1],
                             "prior": [True, False, False, True, False, True], "score": [700.0, 549.0, 400.0, 400.0, np.nan, 800.0],
                             "n_veh": [1, 2, 1, 1, 1, 1], "bound": False})
        cars, people = pd.DataFrame({"hh": [10, 11, 11, 12, 13, 14, 15]}), pd.DataFrame({"hh": [10, 11, 12, 13, 14, 15]})
        lost = np.array([True, False, True, False, True, False])
        cfg = C.Config()

        def declined(**p):
            with mock.patch.object(quotes, "_pool", return_value=(pool, cars, people, lost)), mock.patch.multiple(quotes, **p):
                return quotes._declined(cfg, None, None, len(pool), None, 0.0, 10)

        got, got_cars, got_people = declined(DECLINE_RECORD_P=0.5, DECLINE_SCORE_P=0.5, INELIGIBLE_VEHICLE_P=0.0)
        self.assertEqual(got.hh.tolist(), [10, 11, 12])
        self.assertEqual(got.reason.tolist(), ["Two major violations in three years", quotes.SCORE_REASON, quotes.SCORE_REASON])
        self.assertEqual(got_cars.hh.tolist(), [10, 11, 11, 12])
        self.assertEqual(got_people.hh.tolist(), [10, 11, 12])
        self.assertFalse(got.bound.any())
        got, _, _ = declined(DECLINE_RECORD_P=0.5, DECLINE_SCORE_P=0.0, INELIGIBLE_VEHICLE_P=1.0)
        self.assertEqual(got.reason.tolist(), ["Two major violations in three years", quotes.VEHICLE_REASON,
                                               "Two at-fault accidents in three years", quotes.VEHICLE_REASON,
                                               quotes.VEHICLE_REASON, quotes.VEHICLE_REASON])
        got, _, _ = declined(DECLINE_RECORD_P=0.0, DECLINE_SCORE_P=0.0, INELIGIBLE_VEHICLE_P=0.0)
        self.assertEqual(len(got), 0)
        # declining a share p of those a rule refers means p / (1 - p) declined per prospect offered a quote
        self.assertEqual(quotes.decline_odds(0.5), 1.0)
        self.assertAlmostEqual(quotes.decline_odds(0.2), 0.25)
        self.assertEqual(quotes.DECLINE_REASONS, validate.QUOTE_DECLINE_REASONS)
        self.assertEqual(quotes.DECLINE_SCORE_UNDER, validate.QUOTE_DECLINE_SCORE)


class QuoteVersionsTest(unittest.TestCase):
    """A small book: the quote table as published, and quotes.build run again on the same simulation."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.TemporaryDirectory()
        cfg = replace(C.Config(), n_policies=1500, seed=23, out_dir=Path(cls.tmp.name))
        real = quotes.build

        def keep(*args):
            cls.args = args                     # (cfg, ref, pop, res), to build the quotes again
            return real(*args)

        with mock.patch.object(quotes, "build", keep):
            cls.summary = generate(cfg)
        cls.tables = validate.load(cfg.out_dir)
        cls.built = real(*cls.args)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.tmp.cleanup()

    def read(self, name: str) -> pd.DataFrame:
        return self.tables[name].copy()

    def failed(self, quote: pd.DataFrame) -> list[str]:
        """The checks of validate.integrity_quote_versions that fail on a quote table."""
        rep, out = validate.Report(), io.StringIO()
        with contextlib.redirect_stdout(out):
            validate.integrity_quote_versions(rep, quote, self.read("policy_term"), self.read("policy"))
        return [line.split("] ", 1)[1].split(":")[0] for line in out.getvalue().splitlines() if "[FAIL]" in line]

    def test_the_validators_checks_pass(self) -> None:
        self.assertEqual(self.failed(self.read("quote")), [])

    def test_the_validator_catches_a_broken_version_history(self) -> None:
        q = self.read("quote")
        revised = q[q["quote_version"] == 2].iloc[(q["quote_version"] == 2).sum() // 2:]       # (well inside the extract)
        v1 = q.index[q["quote_id"] == revised["original_quote_id"].iloc[0]][0]
        v2 = revised.index[0]
        status_check = ("quote statuses are Bound, Not Taken, Superseded or Declined; only a Bound quote is marked bound and "
                        "names its policy, and no policy has two")
        last_check = "only the last version of a quote is Bound, Not Taken or Declined; every earlier one is Superseded"
        order_check = ("a quote's versions are numbered 1, 2, 3 from its first, which the others point to, share its quote "
                       "number, and were given in that order, each up to 14 days before the start date it proposes")
        shared_check = ("the versions of a quote share its channel, agency, garaging location, named insured's age, prior "
                        "insurance and insurance score; the youngest driver's age changes only with the number of drivers")
        one_check = ("each revision changes one thing")
        decline_check = ("a declined quote gives one of underwriting's reasons and has one version, and no other quote gives "
                         "a reason; a decline for no prior insurance and a low score shows both")
        written_check = "the last version of a bound quote is the policy as written"

        bad = q.copy()                                          # an earlier version left as the customer's answer
        bad.loc[v1, "quote_status"] = "Not Taken"
        self.assertEqual(self.failed(bad), [last_check])
        bad = q.copy()                                          # an earlier version marked bound
        bad.loc[v1, ["quote_status", "bound"]] = ["Bound", "Y"]
        self.assertIn(status_check, self.failed(bad))
        bad = q.copy()                                          # a status the dictionary does not list
        bad.loc[v2, "quote_status"] = "Withdrawn"
        self.assertIn(status_check, self.failed(bad))
        # a first version dated after the one that replaced it (on its own start date, where that is later)
        pair = revised.merge(q[q["quote_version"] == 1], on="original_quote_id", suffixes=("", "_first"))
        pair = pair[pair["quote_date"] < pair["proposed_effective_date_first"]].iloc[0]
        bad = q.copy()
        bad.loc[bad["quote_id"] == pair["quote_id_first"], "quote_date"] = pair["proposed_effective_date_first"]
        self.assertEqual(self.failed(bad), [order_check])
        bad = q.copy()                                          # a version quoted three weeks ahead
        bad.loc[v1, "quote_date"] = (pd.Timestamp(bad.loc[v1, "proposed_effective_date"]) - pd.Timedelta(days=21)).strftime("%Y-%m-%d")
        self.assertEqual(self.failed(bad), [order_check])
        bad = q.copy()                                          # a version through another channel
        bad.loc[v1, "distribution_channel"] = "Direct" if bad.loc[v1, "distribution_channel"] != "Direct" else "Exclusive Agent"
        self.assertEqual(self.failed(bad), [shared_check])
        bad = q.copy()                                          # a revision that changes nothing
        cols = ["bi_limit", "term_months", "proposed_effective_date", "telematics_opt_in", "number_of_vehicles", "number_of_drivers",
                "youngest_driver_age"]
        bad.loc[v1, cols] = bad.loc[v2, cols].to_numpy()
        self.assertIn(one_check, self.failed(bad))
        bad = q.copy()                                          # a declined quote without a reason, and one with a made-up reason
        declined = bad.index[bad["quote_status"] == "Declined"]
        bad.loc[declined[0], "decline_reason"] = np.nan
        self.assertEqual(self.failed(bad), [decline_check])
        self.assertEqual(self.failed(q.assign(decline_reason=q["decline_reason"].where(q.index != declined[0], "Too risky"))),
                         [decline_check])
        bad = q.copy()                                          # a reason on a quote that was not declined
        bad.loc[v2, "decline_reason"] = validate.QUOTE_DECLINE_REASONS[-1]
        self.assertEqual(self.failed(bad), [decline_check])
        low = q.index[q["decline_reason"] == validate.QUOTE_DECLINE_REASONS[3]]
        if len(low):                                            # declined for a low score the quote does not show
            self.assertEqual(self.failed(q.assign(insurance_score=q["insurance_score"].where(q.index != low[0], 700.0))),
                             [decline_check])
        bound = q.index[q["bound"] == "Y"][0]                   # the bound version at another premium, then for another term
        bad = q.copy()
        bad.loc[bound, "quoted_annual_premium"] += 1.0
        self.assertTrue(any(f.startswith(written_check) for f in self.failed(bad)))
        bad = q.copy()
        bad.loc[bound, "term_months"] = 18 - bad.loc[bound, "term_months"]
        self.assertTrue(any(f.startswith(written_check) for f in self.failed(bad)))

    def test_the_validator_catches_a_revision_priced_the_wrong_way(self) -> None:
        q = self.read("quote").sort_values(["original_quote_id", "quote_version"])
        before = q.groupby("original_quote_id")[["bi_limit", "quoted_annual_premium"]].shift(1)
        limit = q.index[before["bi_limit"].notna() & (before["bi_limit"] != q["bi_limit"])]
        self.assertGreater(len(limit), 0)
        bad = q.copy()                                          # the premium of a limit revision moved the other way
        bad.loc[limit[0], "quoted_annual_premium"] = 2 * before.loc[limit[0], "quoted_annual_premium"] - q.loc[limit[0], "quoted_annual_premium"]
        got = self.failed(bad)
        self.assertTrue(any(f.startswith("between versions a higher liability limit costs more") for f in got), got)

    def test_the_last_version_of_every_quote_is_the_quote_the_funnel_gave(self) -> None:
        """With no revisions and no declines the table is one row per quote; with them, those rows are still there,
        unchanged, as the last versions of the quotes offered, and the declines are quotes of their own: no quote the
        funnel offered becomes a decline."""
        with mock.patch.multiple(quotes, REVISION_P={1: 0.0, 2: 0.0}, DECLINE_RECORD_P=0.0, DECLINE_SCORE_P=0.0, INELIGIBLE_VEHICLE_P=0.0):
            plain = quotes.build(*self.args)
        self.assertEqual(set(plain["quote_status"]), {"Bound", "Not Taken"})
        self.assertTrue((plain["quote_version"] == 1).all() and (plain["original_quote_id"] == plain["quote_id"]).all())
        self.assertTrue((plain["decline_reason"] == "").all())
        full = self.built
        self.assertGreater(len(full), len(plain))
        last = full[~full["quote_status"].isin(["Superseded", "Declined"])].reset_index(drop=True)
        cols = [c for c in plain.columns if c not in ("quote_id", "original_quote_id", "quote_version", "quote_status", "decline_reason")]
        pd.testing.assert_frame_equal(last[cols], plain[cols])
        self.assertTrue((last["quote_status"] == plain["quote_status"]).all())
        self.assertGreater((full["quote_status"] == "Declined").sum(), 0)
        # what was published is that table, with its keys issued by the quoting system's counter
        q = self.read("quote")
        self.assertEqual(len(q), len(full))
        self.assertEqual(q["quote_date"].tolist(), full["quote_date"].tolist())
        np.testing.assert_allclose(q["quoted_annual_premium"], full["quoted_annual_premium"])
        self.assertEqual(q["quote_status"].tolist(), full["quote_status"].tolist())

    def test_conversion_is_counted_by_quote_not_by_version(self) -> None:
        q = self.read("quote")
        last = q[q["quote_status"] != "Superseded"]
        self.assertEqual(len(last), q["original_quote_id"].nunique())
        self.assertEqual(len(last), (q["quote_version"] == 1).sum())
        by = (last["bound"] == "Y").groupby(last["distribution_channel"]).mean()
        self.assertTrue(by["Exclusive Agent"] > by["Independent Agent"] > by["Direct"])
        self.assertLess((q["bound"] == "Y").mean(), (last["bound"] == "Y").mean())
        # the best competing premium moves only with what a competitor prices too: not with the company's own
        # telematics discount, term or filed rate on another start date; with a limit, a car or a driver, the same
        # way as the company's, by a change of its own size
        ia = q[q["competitor_annual_premium"].notna()].sort_values(["original_quote_id", "quote_version"])
        self.assertTrue((q["competitor_annual_premium"].notna() == (q["distribution_channel"] == "Independent Agent")).all())
        nxt = ia.groupby("original_quote_id").shift(-1)
        pair = nxt["quote_version"].notna()
        ours, theirs = nxt["quoted_annual_premium"] / ia["quoted_annual_premium"], nxt["competitor_annual_premium"] / ia["competitor_annual_premium"]
        own = pair & ((nxt["telematics_opt_in"] != ia["telematics_opt_in"]) | (nxt["term_months"] != ia["term_months"])
                      | (nxt["proposed_effective_date"] != ia["proposed_effective_date"]))
        self.assertGreater(own.sum(), 0)
        self.assertLess((theirs[own] - 1).abs().max(), 5e-4)
        limit = pair & (nxt["bi_limit"] != ia["bi_limit"])
        self.assertGreater(limit.sum(), 0)
        self.assertTrue((np.sign(theirs[limit] - 1) == np.sign(ours[limit] - 1)).all())
        self.assertLess(((theirs[limit] - ours[limit]).abs() < 0.002).mean(), 0.5)
        cheap = last["quoted_annual_premium"] < last["competitor_annual_premium"]
        agent = last["competitor_annual_premium"].notna()
        self.assertGreater((last.loc[agent & cheap, "bound"] == "Y").mean(), (last.loc[agent & ~cheap, "bound"] == "Y").mean())

    def test_revisions_and_declines_come_at_the_assumed_rates_whatever_the_outcome(self) -> None:
        q = self.read("quote")
        last = q[q["quote_status"] != "Superseded"]
        size = q.groupby("original_quote_id")["quote_id"].transform("size")[last.index]
        offered = last["quote_status"] != "Declined"
        once, twice = (size[offered] == 2).mean(), (size[offered] == 3).mean()
        self.assertAlmostEqual(once, quotes.REVISION_P[1], delta=0.03)
        self.assertAlmostEqual(twice, quotes.REVISION_P[2], delta=0.015)
        self.assertEqual(int(size.max()), 3)
        # a quote that bound was revised as often as one that did not: the number of versions does not tell the outcome
        bound = last["bound"] == "Y"
        self.assertAlmostEqual((size[bound] > 1).mean(), (size[offered & ~bound] > 1).mean(), delta=0.05)
        declined = last["quote_status"] == "Declined"
        self.assertTrue(0.025 < declined.mean() < 0.06, declined.mean())
        self.assertTrue((last.loc[declined, "bound"] == "N").all() and last.loc[declined, "policy_id"].isna().all())
        self.assertTrue((size[declined] == 1).all())
        self.assertTrue(set(last.loc[declined, "decline_reason"]) <= set(quotes.DECLINE_REASONS))

    def test_every_version_is_dated_inside_the_extract_on_a_day_its_channel_quotes(self) -> None:
        q = self.read("quote")
        start, valuation = self.summary["start"], self.summary["valuation"]
        self.assertTrue(q["quote_date"].between(start, valuation).all())
        self.assertTrue((q["proposed_effective_date"] <= valuation).all())
        lead = (pd.to_datetime(q["proposed_effective_date"]) - pd.to_datetime(q["quote_date"])).dt.days
        self.assertTrue(lead.between(*C.NEW_BUSINESS_QUOTE_LEAD_DAYS).all())
        # agencies are closed on New Year's Day, July 4, Thanksgiving and Christmas: no version of an agent's quote
        # is dated then, while the website goes on quoting
        closed = pd.to_datetime(q["quote_date"]).isin(pd.to_datetime(MAJOR_HOLIDAYS))
        agent = q["distribution_channel"] != "Direct"
        self.assertFalse((closed & agent).any())
        self.assertTrue((closed & ~agent).any())
        old = q[q["quote_status"] == "Superseded"]
        self.assertGreater(len(old), 0)
        weekend = pd.to_datetime(old.loc[old["distribution_channel"] != "Direct", "quote_date"]).dt.dayofweek >= 5
        self.assertLess(weekend.mean(), 0.15)

    def test_versions_keep_the_household_and_change_what_a_customer_changes(self) -> None:
        q = self.read("quote").sort_values(["original_quote_id", "quote_version"])
        self.assertTrue((q["youngest_driver_age"] <= q["named_insured_age"]).all())
        one = q["number_of_drivers"] == 1
        self.assertTrue((q.loc[one, "youngest_driver_age"] == q.loc[one, "named_insured_age"]).all())
        self.assertTrue((q[["number_of_drivers", "number_of_vehicles"]] >= 1).all().all() and (q["quoted_annual_premium"] > 0).all())
        self.assertTrue(q["term_months"].isin(list(C.TERM_MONTHS_P)).all())
        self.assertTrue(q["bi_limit"].isin([f"{a // 1000}/{b // 1000}" for a, b in C.BI_LIMITS]).all())
        before = q.groupby("original_quote_id")[["bi_limit", "term_months", "proposed_effective_date", "telematics_opt_in",
                                                 "number_of_vehicles", "number_of_drivers"]].shift(1)
        rev = before["bi_limit"].notna()
        changed = (q.loc[rev, before.columns] != before[rev]).sum(axis=0)
        self.assertTrue((changed > 0).all(), changed.to_dict())                  # every kind of revision occurs
        self.assertEqual(int(changed.sum()), int(rev.sum()))                     # one change per revision
        self.assertEqual(changed.idxmax(), "bi_limit")
        # a start date moves by a week at most; vehicles and drivers by one
        moved = (pd.to_datetime(q.loc[rev, "proposed_effective_date"]) - pd.to_datetime(before.loc[rev, "proposed_effective_date"])).dt.days
        self.assertLessEqual(moved.abs().max(), quotes.MAX_START_SHIFT)
        for c in ("number_of_vehicles", "number_of_drivers"):
            self.assertLessEqual((q.loc[rev, c] - before.loc[rev, c]).abs().max(), 1)
        # keys follow the order the versions were given in
        self.assertTrue((q["original_quote_id"] <= q["quote_id"]).all())
        self.assertTrue((q.groupby("original_quote_id")["quote_id"].diff().dropna() > 0).all())


if __name__ == "__main__":
    unittest.main()
