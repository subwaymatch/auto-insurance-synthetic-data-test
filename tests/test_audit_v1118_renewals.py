"""The renewal timing fixes: a renewal is written, booked and first billed on the day it takes effect, not on its
offer date (SSAP No. 53), so nothing of the term is dated before it starts; a renewal the customer changed at the
renewal is rated on the renewal date, and one taken as offered is written at the offered premium; an offer judges the
occasional youthful operator surcharge on the renewal date; a household paying in full that pays late does so on a
falling curve up to the sixth day, not piled up on it; and a notice of cancellation for non-payment always goes at
least ten days before the cancellation (215 ILCS 5/143.15), reinstated lapses included.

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
from autoins import billing, refdata, simulate, truth  # noqa: E402
from autoins import config as C  # noqa: E402
from autoins.pipeline import generate  # noqa: E402
from autoins.refdata import Calendar  # noqa: E402

CAL = Calendar(start=np.datetime64("2022-01-01"), valuation_day=1000, horizon=1001)


def born(day: int, years: int, days_before: int) -> int:
    """The day number of a birthday `years` years and `days_before` days before `day` (so the person turns `years`
    that many days before it)."""
    d = str(CAL.date(day))
    return int((np.datetime64(f"{int(d[:4]) - years}{d[4:]}") - np.timedelta64(days_before, "D") - CAL.start).astype(int))


class ConstantsTest(unittest.TestCase):
    """validate.py keeps its own copies of the billing rules it checks."""

    def test_the_validator_agrees_with_billing(self) -> None:
        self.assertEqual(validate.RENEWAL_DUE_DAYS, billing.RENEWAL_DUE_DAYS)
        self.assertEqual(validate.PAID_IN_FULL_LATEST_DAYS, billing.NOTICE_DAYS["cancellation"] - 1)
        self.assertEqual(tuple(C.NONPAY_GRACE_DAYS), (21, 28))        # (validate: the missed instalment's window)


class LatenessTest(unittest.TestCase):
    """billing._truncated_days: a late paid-in-full payment's days late beyond the first, from the same exponential
    draw as any late payment, mapped through the truncated distribution's quantiles: each day less likely than the
    one before, none beyond the cut and none piled up on its last day (finding U4)."""

    def test_a_falling_curve_cut_at_the_last_day(self) -> None:
        x = np.random.default_rng(7).exponential(billing.LATE_MEAN_DAYS, 400_000)
        d = billing._truncated_days(x, 6)
        self.assertEqual((int(d.min()), int(d.max())), (0, 5))
        share = np.bincount(d, minlength=6) / len(d)
        self.assertTrue((np.diff(share) < 0).all(), share)
        # the truncated exponential: each day 1 / e^(1/mean) of the one before
        np.testing.assert_allclose(share[1:] / share[:-1], np.exp(-1 / billing.LATE_MEAN_DAYS), atol=0.01)
        # (the old rule capped the same draws, piling every later one on the last day)
        capped = np.bincount(np.minimum(np.floor(x), 5).astype(int), minlength=6) / len(x)
        self.assertGreater(capped[5], 2 * capped[4])

    def test_the_same_draw_keeps_its_order(self) -> None:
        x = np.array([0.0, 0.5, 1.2, 3.0, 7.5, 20.0, 1e6])
        d = billing._truncated_days(x, 6)
        self.assertTrue((np.diff(d) >= 0).all())
        self.assertEqual((int(d[0]), int(d[-1])), (0, 5))


class FirstBillTest(unittest.TestCase):
    """billing._schedule: a new policy's first bill goes out when it is quoted and is due on its first day; a renewal's
    goes out on the renewal date and is due RENEWAL_DUE_DAYS later (on the bank-draft plan, that day: audit of v1.1.19,
    finding 4), and a monthly renewal's next instalment is billed ISSUE_LEAD_DAYS ahead of the anniversary day, but not
    before the first has fallen due (finding U1)."""

    def test_renewals_are_billed_from_the_renewal_date(self) -> None:
        dom = 15
        pol = pd.DataFrame({"pay_plan": [0, 1], "term_months": [12, 12], "dom": [dom, dom]})
        m0 = [12, 24, 12, 24]
        s = [int(CAL.day_of(m, dom)) for m in m0]
        terms = pd.DataFrame({"term": [0, 1, 2, 3], "pol": [0, 0, 1, 1], "s": s, "offer_day": [s[0] - 9, s[1] - 40, s[2] - 6, s[3] - 35],
                              "rate_day": [s[0] - 9, s[1] - 40, s[2] - 6, s[3] - 12], "new_business": [True, False, True, False],
                              "pay_plan": [0, 0, 1, 1], "month0": m0})
        tx = pd.DataFrame({"term": [0, 1, 2, 3], "kind": ["New Business", "Renewal", "New Business", "Renewal"],
                           "amount": [1200.0, 1260.0, 1500.0, 1560.0], "day": s, "processed": [s[0] - 9, s[1], s[2] - 6, s[3]]})
        _, inv, _, _, _, _ = billing._schedule(CAL, pol, terms, tx)
        first = inv[inv.inst == 1].set_index("term")
        self.assertEqual(first.loc[0, ["kind", "issue", "due"]].tolist(), ["Paid in Full", s[0] - 9, s[0]])
        self.assertEqual(first.loc[1, ["kind", "issue", "due"]].tolist(), ["Paid in Full", s[1], s[1] + billing.RENEWAL_DUE_DAYS])
        self.assertEqual(first.loc[2, ["kind", "issue", "due"]].tolist(), ["Down Payment", s[2] - 6, s[2]])
        # (a bank-draft renewal's first instalment is drafted on the renewal date: there is no post to wait for)
        self.assertEqual(first.loc[3, ["kind", "issue", "due"]].tolist(), ["Down Payment", s[3], s[3]])
        # nothing of a renewal is billed before it starts; its second instalment is due on the next anniversary day
        ren = inv[inv.term.isin([1, 3])]
        self.assertTrue((ren.issue >= ren.term.map({1: s[1], 3: s[3]})).all())
        second = inv[(inv.term == 3) & (inv.inst == 2)].iloc[0]
        self.assertEqual((second.due, second.issue), (int(CAL.day_of(25, dom)), int(CAL.day_of(25, dom)) - billing.ISSUE_LEAD_DAYS))

    def test_a_mailed_monthly_renewal_has_one_bill_out_at_a_time(self) -> None:
        # renewals on January 30th and 31st, 2023, and on April 15th: the second instalment, due on the
        # next anniversary day (February 28th for the first two), would be billed ISSUE_LEAD_DAYS ahead, on or before the
        # day the first falls due; it is billed the day after instead
        out = []
        for dom, m in ((30, 12), (31, 12), (15, 15)):
            s = int(CAL.day_of(m, dom))
            pol = pd.DataFrame({"pay_plan": [2], "term_months": [12], "dom": [dom]})
            terms = pd.DataFrame({"term": [0], "pol": [0], "s": [s], "offer_day": [s - 40], "rate_day": [s - 40],
                                  "new_business": [False], "pay_plan": [2], "month0": [m]})
            tx = pd.DataFrame({"term": [0], "kind": ["Renewal"], "amount": [1200.0], "day": [s], "processed": [s]})
            _, inv, _, _, _, _ = billing._schedule(CAL, pol, terms, tx)
            inv = inv.set_index("inst")
            self.assertEqual(inv.loc[1, "due"], s + billing.RENEWAL_DUE_DAYS)
            self.assertEqual(inv.loc[2, "issue"], max(inv.loc[2, "due"] - billing.ISSUE_LEAD_DAYS, inv.loc[1, "due"] + 1))
            self.assertTrue((inv.issue.to_numpy()[1:] > inv.due.to_numpy()[:-1]).all())
            out.append(int(inv.loc[2, "issue"] - (inv.loc[2, "due"] - billing.ISSUE_LEAD_DAYS)))
        self.assertEqual(out, [2, 3, 1])     # held back two days, three days, and one day


class OccasionalYouthfulTest(unittest.TestCase):
    """simulate._occasional_youthful: an offer judges the surcharge as the term written is rated, on the renewal date,
    from the drivers listed on the offer day: a driver who turns 25 between the offer and the renewal no longer brings
    it (finding U3)."""

    def flags(self, dob_young: int, own_car: bool = False, added: int = 0) -> list[int]:
        offer, eff = 700, 745
        drv = pd.DataFrame({"pol": [0, 0, 0], "added_day": [0, 0, added], "removed_day": [-1, -1, -1],
                            "dob_day": [born(eff, 50, 0), born(eff, 48, 0), dob_young]})
        sim = SimpleNamespace(pop=SimpleNamespace(drv=drv), st=SimpleNamespace(v={"rank": np.array([0, 1])}),
                              ref=SimpleNamespace(cal=CAL))
        dr = np.array([0, 2 if own_car else 1])            # each car's rated driver
        out = simulate._occasional_youthful(sim, np.array([0]), np.array([offer]), np.array([eff]), np.array([0, 0]),
                                            np.array([0, 1]), dr)
        return out.tolist()

    def test_a_driver_who_turns_25_by_the_renewal_no_longer_brings_it(self) -> None:
        eff = 745
        self.assertEqual(self.flags(born(eff, 25, -10)), [0, 1])         # still 24 on the renewal date: charged ...
        self.assertEqual(self.flags(born(eff, 25, 10)), [0, 0])          # 25 by then (24 on the offer day): not
        self.assertEqual(self.flags(born(eff, 25, 0)), [0, 0])           # (25 on the renewal date itself)
        # ... on the least valuable car (the highest rank) only, and not for a young driver with a car of their own
        self.assertEqual(self.flags(born(eff, 20, 0), own_car=True), [0, 0])
        # a driver added after the offer day is not on the offer
        self.assertEqual(self.flags(born(eff, 20, 0), added=710), [0, 0])


class IssuedAsBookedTest(unittest.TestCase):
    """simulate._unbooked_changes: a renewal issued before a write-off was reported is written for the cars on the books
    on its rating day (its offer's snapshot). A change the household made after the loss sits in the period re-rated
    only once the claim is reported, so until then the books still hold the car it replaced and not the new one: the
    renewal is issued with the old car, at the offer, and re-rated back to its start on the report. (The case: car 0
    written off on day 26 and reported on day 205, after the renewal on day 180; car 2 replaced by car 3 on day 83;
    the renewal offered on day 150.)"""

    S, OFFER, REPORT = 180, 150, 205

    def case(self, rerated: bool = True, removed: int = 83, rate_day: int = None):
        R = simulate.REMOVAL_REASONS
        v = {"pol": np.zeros(4, dtype=int), "active": np.array([False, True, False, True]),
             "added_day": np.array([0, 0, 0, removed]), "removed_day": np.array([27, -1, removed, -1]),
             "removal_reason": np.array([R.index("Total Loss"), 0, R.index("Replaced"), 0]),
             "removal_known": np.array([self.REPORT, -1, removed, -1])}
        sim = SimpleNamespace(st=SimpleNamespace(v=v))
        T = SimpleNamespace(rate_day=np.array([self.OFFER if rate_day is None else rate_day]), s=np.array([self.S]))
        cut = 27 if rerated else removed                  # (without a write-off cut, the term runs on to the change)
        later = self.REPORT if rerated else removed       # (the re-rated period's rows, rated on the report)
        rows = pd.DataFrame({"term": 0, "pol": 0,
                             "veh": [0, 1, 2] + ([1, 2] if rerated else []) + [1, 3],
                             "s": [0, 0, 0] + ([27, 27] if rerated else []) + [removed, removed],
                             "x": [cut] * 3 + ([removed, removed] if rerated else []) + [self.S, self.S],
                             "rated_on": [-6] * 3 + ([later, later] if rerated else []) + [later, later],
                             "gone_known": -1})
        return simulate._unbooked_changes(sim, T, np.array([0]), np.array([1, 3]), np.array([0]), rows, np.array([0]))[:2]

    def test_a_replacement_booked_only_on_the_report_is_not_on_the_renewal_as_issued(self) -> None:
        unbooked, unseen = self.case()
        self.assertEqual((unbooked.tolist(), unseen.tolist()), ([3], [2]))
        # rated on the renewal date itself (the customer's own changes then): the books of the day before
        unbooked, unseen = self.case(rate_day=self.S)
        self.assertEqual((unbooked.tolist(), unseen.tolist()), ([3], [2]))

    def test_a_change_on_the_books_is_left_alone(self) -> None:
        # the replacement booked when made (no write-off re-rating the period it falls in)
        self.assertEqual([x.tolist() for x in self.case(rerated=False)], [[], []])
        # a car leaving on the renewal date itself, the renewal revised that day: gone, as the books knew
        self.assertEqual([x.tolist() for x in self.case(rerated=False, removed=self.S, rate_day=self.S)], [[], []])


class AsBookedTest(unittest.TestCase):
    """simulate._as_booked: a renewal issued before a loss was reported is written with each car as the books held it
    on its rating day (the expiring term's row then), not as the live state has it after the loss the company has not
    heard of; what it did learn by the renewal (a car joining with it, the household's own changes at it) comes from
    the policy as it now stands. (The case: car 1 written off with its loan paid off by the claim, which ended its gap
    cover in the live state; the books still show the loan's gap cover.)"""

    S, RATED = 180, 150
    FIELDS = ("has_coll", "coll_ded_opt", "has_comp", "comp_ded_opt", "full_glass", "has_rent", "rent_opt", "has_tow",
              "has_umpd", "has_gap")

    @classmethod
    def setUpClass(cls) -> None:
        cls.cal = refdata.load(C.Config()).cal       # (valuing a car reads the used-car price index)
        assert cls.cal.start == CAL.start

    def sim(self, loan_end: int = 2_000, msrp: float = 40_000.0) -> SimpleNamespace:
        n = 3
        v = {"pol": np.zeros(n, dtype=int), "primary_drv": np.array([0, 1, 1]), "zi": np.array([7, 7, 7]),
             "reported_miles": np.array([12_000.0, 9_000.0, 6_000.0]), "use": np.array(["Commute", "Commute", "Pleasure"]),
             "rank": np.array([0, 1, 2]), "active": np.array([True, False, True]),
             "has_coll": np.ones(n, dtype=bool), "coll_ded_opt": np.array([1, 1, 2]), "has_comp": np.ones(n, dtype=bool),
             "comp_ded_opt": np.array([1, 1, 1]), "full_glass": np.zeros(n, dtype=bool), "has_rent": np.zeros(n, dtype=bool),
             "rent_opt": np.zeros(n, dtype=int), "has_tow": np.zeros(n, dtype=bool), "has_umpd": np.zeros(n, dtype=bool),
             "has_gap": np.zeros(n, dtype=bool),                       # (car 1's gap ended with its loan at the loss)
             # what the company itself changes at a renewal reads the contracts and the cars' value (_contract_ended,
             # _stepped_down): car 1's loan runs past the renewal, and every car is worth a $2,000 deductible
             "loan_start": np.array([truth.NO_LOAN, -400, truth.NO_LOAN]), "loan_balloon": np.zeros(n),
             "loan_end": np.array([truth.NO_LOAN, loan_end, truth.NO_LOAN]), "lease_end": np.full(n, truth.LEASE_RUNNING),
             "lease_until": np.full(n, -1), "msrp": np.full(n, msrp), "model_year": np.full(n, 2021), "condition": np.ones(n),
             "service_day": np.full(n, -200), "odo_at": np.full(n, 10_000.0), "odo_day": np.zeros(n, dtype=int),
             "true_miles": np.full(n, 10_000.0)}
        p = {"zi": np.array([7]), "homeowner": np.array([1]), "bi_opt": np.array([2]), "um_opt": np.array([2]),
             "med_opt": np.array([1]), "pay_plan": np.array([0]), "multi_policy": np.array([0])}
        drv = pd.DataFrame({"pol": [0, 0], "marital": ["M", "M"], "added_day": [0, 0], "removed_day": [-1, -1],
                            "dob_day": [born(self.S, 50, 0), born(self.S, 48, 0)]})
        return SimpleNamespace(st=SimpleNamespace(v=v, p=p), pop=SimpleNamespace(drv=drv), ref=SimpleNamespace(cal=self.cal))

    def books(self) -> pd.DataFrame:
        # the expiring term's rows on the rating day: both cars, car 1 on its loan's gap cover, declared at 4,500 miles
        return pd.DataFrame({"veh": [0, 1], "drv": [0, 1], "zi": [7, 7], "married": [1, 1], "homeowner": [1, 1],
                             "reported_miles": [12_000.0, 4_500.0], "use": ["Commute", "Pleasure"], "multi_car": [1, 1],
                             "coll_ded": [500, 500], "comp_ded": [250, 250], "rent_opt": [-1, -1], "full_glass": [False, False],
                             "has_tow": [False, False], "has_umpd": [False, False], "has_gap": [False, True],
                             "bi_opt": [2, 2], "um_opt": [2, 2], "med_opt": [1, 1], "rated_on": [10, 10]})

    def test_a_lost_car_is_written_as_the_books_held_it(self) -> None:
        sim = self.sim()
        T = SimpleNamespace(rate_day=np.array([self.RATED]), s=np.array([self.S]))
        house, cover = simulate._as_booked(sim, T, np.array([0, 1]), self.books())
        self.assertEqual(cover["has_gap"].tolist(), [False, True])           # the gap cover the books held
        self.assertEqual(house["reported_miles"].tolist(), [12_000.0, 4_500.0])
        self.assertEqual(list(house["use"]), ["Commute", "Pleasure"])
        self.assertEqual(house["multi_car"].tolist(), [1, 1])
        # the live state alone (the defect) would drop the gap cover before the company knew of the loss
        self.assertFalse(sim.st.v["has_gap"][1])

    def test_what_the_company_learned_by_the_renewal_comes_from_the_policy_now(self) -> None:
        sim = self.sim()
        T = SimpleNamespace(rate_day=np.array([self.S]), s=np.array([self.S]))
        chosen = simulate._chosen_terms(sim, np.array([True]), np.array([0, 2]))
        sim.st.v["coll_ded_opt"][0] = 3                                     # a deductible raised at the renewal
        house, cover = simulate._as_booked(sim, T, np.array([0, 1, 2]), self.books(), chosen)
        self.assertEqual(cover["coll_ded_opt"].tolist(), [3, 1, 2])          # car 0 as changed, car 2 joining as it is
        self.assertEqual(cover["has_gap"].tolist(), [False, True, False])
        self.assertEqual(house["reported_miles"].tolist(), [12_000.0, 4_500.0, 6_000.0])
        self.assertEqual(house["multi_car"].tolist(), [1, 1, 1])

    def test_the_company_s_own_changes_at_the_renewal_are_made_to_the_books_cover(self) -> None:
        # car 1's loan had its last installment before the rating day, and the cars are worth under $2,000 by the
        # renewal: the offer priced the gap cover's end and a $500 collision deductible (_scheduled_at_renewal), so the
        # renewal is written with them though the books held the gap cover and $1,000 deductibles
        sim = self.sim(loan_end=self.RATED - 30, msrp=1_000.0)
        T = SimpleNamespace(rate_day=np.array([self.RATED]), s=np.array([self.S]))
        self.assertTrue((truth.car_value(sim.st.v, np.array([0, 1]), self.S, self.cal) < 2_000).all())
        books = self.books().assign(coll_ded=[1_000, 1_000], comp_ded=[1_000, 1_000])
        house, cover = simulate._as_booked(sim, T, np.array([0, 1]), books)
        self.assertEqual(cover["has_gap"].tolist(), [False, False])
        self.assertEqual(cover["coll_ded_opt"].tolist(), [1, 1])            # $500
        self.assertEqual(cover["comp_ded_opt"].tolist(), [2, 2])            # $500: within one option of the collision one
        self.assertEqual(house["reported_miles"].tolist(), [12_000.0, 4_500.0])


class KeptWreckTest(unittest.TestCase):
    """simulate._salvage_at_renewal: a car its owner kept after a total loss keeps, on every renewal rated before its
    claim is reported, the physical damage cover the books held, though the first such renewal runs without it. A
    six-month policy can renew twice before the report: the second renewal is issued with the cover too, and adjusted
    back to its start on the report day. (The case: a loss on day 100, reported on day 300; renewals on days 105, 285
    and 465, rated 35 days before.)"""

    LOSS, REPORT = 100, 300

    def sim(self, held: bool = True) -> SimpleNamespace:
        v = {"pol": np.array([0]), "active": np.array([True]), "salvage_title": np.array([True]),
             "salvage_day": np.array([self.LOSS]), "salvage_known": np.array([self.REPORT]), "lost_unknown": np.array([False])}
        v.update({c: np.array([c in ("has_coll", "has_comp", "has_rent")]) for c in simulate.PHYSICAL_DAMAGE})
        return SimpleNamespace(st=SimpleNamespace(v=v), ref=SimpleNamespace(cal=CAL), held_cover=[] if held else None)

    def renew(self, sim, s: int) -> list[int]:
        T = SimpleNamespace(s=np.array([s]), rate_day=np.array([s - 35]))
        cars = simulate._salvage_at_renewal(sim, T, np.array([0]))
        # (_issued_before_known: issued with the cover, run without it; what the books held is kept)
        v = sim.st.v
        if len(cars) and sim.held_cover is not None:
            sim.held_cover.append(pd.DataFrame({"car": cars, **{c: v[c][cars].copy() for c in simulate.PHYSICAL_DAMAGE}}))
        for c in simulate.PHYSICAL_DAMAGE:
            v[c][cars] = False
        return cars.tolist()

    def test_every_renewal_before_the_report_is_issued_with_the_cover(self) -> None:
        sim = self.sim()
        self.assertEqual(self.renew(sim, 105), [0])
        cover = {c: bool(sim.st.v[c][0]) for c in simulate.PHYSICAL_DAMAGE}
        self.assertFalse(any(cover.values()))                    # the first renewal runs without it
        self.assertEqual(self.renew(sim, 285), [0])               # the second, rated before the report: issued with it
        # after the report the company knows: the renewal is written without it, nothing to adjust
        T = SimpleNamespace(s=np.array([465]), rate_day=np.array([430]))
        self.assertEqual(simulate._salvage_at_renewal(sim, T, np.array([0])).tolist(), [])
        self.assertFalse(any(bool(sim.st.v[c][0]) for c in simulate.PHYSICAL_DAMAGE))

    def test_without_the_record_the_second_renewal_loses_the_cover_unreported(self) -> None:
        # (the defect: the second renewal written without the cover, before the company knew of the loss)
        sim = self.sim(held=False)
        self.assertEqual(self.renew(sim, 105), [0])
        self.assertEqual(self.renew(sim, 285), [])


class ChangedAtRenewalTest(unittest.TestCase):
    """simulate._chosen_terms and _changed_at_renewal: the renewals whose terms the household changed at the renewal
    (a payment plan, a limit, cover or a deductible as written, a declared use or mileage) are the ones rated on the
    renewal date (finding U2)."""

    def sim(self) -> SimpleNamespace:
        n = 5
        v = {"pol": np.array([0, 1, 2, 3, 4]), "active": np.ones(n, dtype=bool), "has_coll": np.array([True, True, False, True, True]),
             "coll_ded_opt": np.full(n, 2), "has_comp": np.ones(n, dtype=bool), "comp_ded_opt": np.full(n, 1),
             "full_glass": np.zeros(n, dtype=bool), "has_rent": np.zeros(n, dtype=bool), "rent_opt": np.zeros(n, dtype=int),
             "has_tow": np.zeros(n, dtype=bool), "has_umpd": np.zeros(n, dtype=bool), "has_gap": np.zeros(n, dtype=bool),
             "reported_miles": np.full(n, 12_000.0), "use": np.zeros(n, dtype=int)}
        p = {c: np.zeros(n, dtype=int) for c in simulate.CHOSEN_ACCOUNT}
        return SimpleNamespace(st=SimpleNamespace(v=v, p=p))

    def test_only_the_customers_own_changes_count(self) -> None:
        sim = self.sim()
        renewing = np.array([True, True, True, True, False])
        before = simulate._chosen_terms(sim, renewing)
        v, p = sim.st.v, sim.st.p
        p["pay_plan"][0] = 2                         # another payment plan
        v["reported_miles"][1] = 7_500.0             # a lower mileage declared at the renewal
        v["coll_ded_opt"][2] = 4                     # a deductible on cover not written: nothing changes
        p["pay_plan"][4] = 1                         # a policy not renewing now
        self.assertEqual(simulate._changed_at_renewal(sim, renewing, before).tolist(), [True, True, False, False, False])
        # dropping collision (its deductible goes with it) is a change
        v["has_coll"][3] = False
        self.assertTrue(simulate._changed_at_renewal(sim, renewing, before)[3])


class NoticeLeadTest(unittest.TestCase):
    """The hardening of the notice of cancellation for non-payment: mailed NOTICE_DAYS["cancellation"] days after the
    missed due date (on the next business day), or the day a bank draft for it comes back, it reaches the customer at
    least 10 days before the cancellation, which follows the missed due date by NONPAY_GRACE_DAYS. The tightest case is
    a due date a week before Thanksgiving, its notice held to the Monday after: exactly 10 days."""

    def test_the_notice_is_never_less_than_ten_days_ahead(self) -> None:
        due = np.arange(-400, 3_200)
        letter = CAL.next_business(due + billing.NOTICE_DAYS["cancellation"])
        bounced = CAL._offset(CAL.next_business(due), 4)              # (the latest a draft comes back: billing.build)
        notice = np.maximum(letter, bounced)
        lead = due + C.NONPAY_GRACE_DAYS[0] - notice
        self.assertGreaterEqual(int(lead.min()), validate.NONPAY_NOTICE_DAYS)
        tight = CAL.date(due[lead == lead.min()]).astype(str)
        self.assertEqual(int(lead.min()), 10)
        self.assertTrue(all(d[5:7] == "11" for d in tight), tight)


class BookTest(unittest.TestCase):
    """A small book: the checks of validate.integrity_audit_v1118_renewals pass on it, and fail on the defects found."""

    U1 = "nothing of a renewal is dated before it takes effect"
    BILL = "a renewal's first bill"
    U2 = "a renewal taken as offered is written at the offered premium"
    U3 = "a renewal offer judges the occasional youthful operator surcharge"
    U4_LIMIT = "a paid-in-full bill paid late by card"
    U4_CURVE = "late paid-in-full payments thin out day by day"
    NOTICE = "every cancellation for non-payment, standing or reversed by a reinstatement"

    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.TemporaryDirectory()
        cfg = replace(C.Config(), n_policies=3000, seed=31, out_dir=Path(cls.tmp.name))
        cls.summary = generate(cfg)
        cls.t = validate.rebuild(validate.load(cfg.out_dir), cls.summary["start"], cls.summary["valuation"])
        cls.valuation = np.datetime64(cls.summary["valuation"])

    @classmethod
    def tearDownClass(cls) -> None:
        cls.tmp.cleanup()

    def tables(self) -> dict:
        return {k: v.copy() for k, v in self.t.items()}

    def failed(self, t: dict, strict: bool = False) -> list[str]:
        """The checks of validate.integrity_audit_v1118_renewals and integrity_renewals that fail on the tables t (with
        `strict`, the statistical ones too)."""
        rep, out = validate.Report(calibrate=strict), io.StringIO()
        with contextlib.redirect_stdout(out):
            validate.integrity_audit_v1118_renewals(rep, t, self.valuation)
            validate.integrity_renewals(rep, t["renewal_offer"], t["policy_term"], t["exposure"], self.valuation,
                                        t["insured_vehicle"], t["claim"], t["claim_feature"])
        return [line.split("] ", 1)[1].split(":")[0] for line in out.getvalue().splitlines() if "[FAIL]" in line]

    def has(self, failures: list[str], label: str) -> bool:
        return any(f.startswith(label) for f in failures)

    def renewed(self, t: dict) -> pd.DataFrame:
        o = t["renewal_offer"]
        o = o[o["outcome"] == "Renewed"].copy()
        o["term"] = o["renewal_policy_term_id"].astype("int64")
        tt = t["policy_term"].set_index("policy_term_id")
        o["rated"], o["written"] = tt["rating_date"].reindex(o["term"]).to_numpy(), tt["written_premium"].reindex(o["term"]).to_numpy()
        o["as_offered"] = o["revised_offer_date"].isna() & (o["rated"] == o["offer_date"])
        return o

    def test_the_checks_pass(self) -> None:
        self.assertEqual(self.failed(self.tables()), [])

    def test_renewals_are_booked_and_billed_when_they_take_effect(self) -> None:
        t = self.t
        tx, term, inv = t["premium_transaction"], t["policy_term"], t["billing_invoice"]
        ren = tx[tx["transaction_type"] == "Renewal"]
        self.assertGreater(len(ren), 1000)
        self.assertTrue((ren["processed_date"] == ren["effective_date"]).all())
        nb = tx[tx["transaction_type"] == "New Business"]
        self.assertTrue((nb["processed_date"] <= nb["effective_date"]).all())
        # the books on any day hold nothing of a renewal not yet in force
        tt = term.set_index("policy_term_id")
        of_renewal = tx["policy_term_id"].map(tt["business_type"]) == "Renewal"
        self.assertFalse((tx.loc[of_renewal, "processed_date"] < tx.loc[of_renewal, "policy_term_id"].map(tt["effective_date"])).any())
        first = inv[inv["installment_number"] == 1].merge(term[["policy_term_id", "business_type", "effective_date"]], on="policy_term_id")
        first = first[first["business_type"] == "Renewal"]
        self.assertTrue((first["issue_date"] == first["effective_date"]).all())

    def test_a_renewal_booked_on_its_offer_date_fails(self) -> None:
        t = self.tables()
        o = self.renewed(t)
        tx = t["premium_transaction"]
        ren = (tx["transaction_type"] == "Renewal") & tx["policy_term_id"].isin(o["term"])
        tx.loc[ren, "processed_date"] = tx.loc[ren, "policy_term_id"].map(o.set_index("term")["offer_date"])
        self.assertTrue(self.has(self.failed(t), self.U1))

    def test_a_renewal_billed_on_its_offer_date_fails(self) -> None:
        t = self.tables()
        o = self.renewed(t).set_index("term")
        inv = t["billing_invoice"]
        first = (inv["installment_number"] == 1) & inv["policy_term_id"].isin(o.index)
        inv.loc[first, "issue_date"] = inv.loc[first, "policy_term_id"].map(o["offer_date"])
        inv.loc[first, "due_date"] = inv.loc[first, "policy_term_id"].map(o["renewal_effective_date"])
        f = self.failed(t)
        self.assertTrue(self.has(f, self.U1) and self.has(f, self.BILL), f)

    def test_a_change_at_renewal_rated_on_the_offer_date_fails(self) -> None:
        t = self.tables()
        o = self.renewed(t)
        changed = o[o["revised_offer_date"].isna() & (o["rated"] == o["renewal_effective_date"])
                    & ((o["written"] - o["renewal_premium"]).abs() > 1)]
        self.assertGreater(len(changed), 0)
        term = t["policy_term"]
        x = changed.iloc[0]
        term.loc[term["policy_term_id"] == x["term"], "rating_date"] = x["offer_date"]
        self.assertTrue(self.has(self.failed(t), self.U2))
        # and one taken as offered, written at another premium
        t = self.tables()
        y = o[o["as_offered"]].iloc[0]
        term = t["policy_term"]
        term.loc[term["policy_term_id"] == y["term"], "written_premium"] = y["written"] + 50
        self.assertTrue(self.has(self.failed(t), self.U2))

    def test_an_offer_keeping_a_stale_surcharge_fails(self) -> None:
        t = self.tables()
        o = self.renewed(t)
        o = o[o["as_offered"]]
        # an offer whose drivers are all 30 or over on the renewal date, the expiring term's snapshot made to show the
        # surcharge (as if charged for a driver since turned 25), and the offer to keep it
        drv = t["driver"].merge(o[["policy_id", "renewal_effective_date", "renewal_offer_id"]], on="policy_id")
        young = drv[validate.completed_age(drv["renewal_effective_date"], drv["date_of_birth"]) < 30]["renewal_offer_id"]
        o = o[~o["renewal_offer_id"].isin(young)]
        ex = t["exposure"].merge(o[["expiring_policy_term_id", "offer_date", "renewal_offer_id"]], left_on="policy_term_id",
                                 right_on="expiring_policy_term_id")
        snap = ex[(ex["coverage_start_date"] <= ex["offer_date"]) & (ex["coverage_end_date"] > ex["offer_date"])
                  & (ex["rating_date"] <= ex["offer_date"])]
        self.assertGreater(len(snap), 0)
        row = snap.iloc[0]
        t["exposure"].loc[t["exposure"]["exposure_id"] == row["exposure_id"], "occasional_youthful_operator"] = "Y"
        self.assertFalse(self.has(self.failed(t), self.U3))                # judged aged out, priced without it: fine
        off = t["renewal_offer"]
        off.loc[off["renewal_offer_id"] == row["renewal_offer_id"], "renewal_premium"] *= 1.17
        f = self.failed(t)
        self.assertTrue(self.has(f, self.U3) and self.has(f, self.U2), f)

    def test_late_paid_in_full_payments_piled_on_the_last_day_fail(self) -> None:
        t = self.tables()
        inv, rec = t["billing_invoice"], t["billing_receipt"]
        how = rec[rec["receipt_type"] == "Payment"].drop_duplicates("invoice_id").set_index("invoice_id")["payment_method"]
        pif = inv[(inv["invoice_type"] == "Paid in Full") & inv["paid_date"].notna()]
        late = (pd.to_datetime(pif["paid_date"]) - pd.to_datetime(pif["due_date"])).dt.days
        card = pif["invoice_id"].map(how).isin(["Credit Card", "Online Bank Payment", "Agency"])
        self.assertGreater(int(((late > 0) & card).sum()), 100)
        self.assertFalse(self.has(self.failed(t), self.U4_LIMIT))
        # the old cap: every payment due to come later than the sixth day comes on it (here: from the third day on)
        pile = pif.index[(late >= 3) & card]
        inv.loc[pile, "paid_date"] = (pd.to_datetime(inv.loc[pile, "due_date"]) + pd.Timedelta(days=6)).dt.strftime("%Y-%m-%d")
        self.assertTrue(self.has(self.failed(t, strict=True), self.U4_CURVE))
        # and one paid by card nine days late is later than a household paying in full pays
        i = pif.index[(late > 0) & card][0]
        inv.loc[i, "paid_date"] = (pd.to_datetime(inv.loc[i, "due_date"]) + pd.Timedelta(days=9)).strftime("%Y-%m-%d")
        self.assertTrue(self.has(self.failed(t), self.U4_LIMIT))

    def test_a_late_notice_before_a_reinstated_lapse_fails(self) -> None:
        t = self.tables()
        tx, con = t["premium_transaction"], t["customer_contact"]
        back = tx[tx["transaction_type"] == "Reinstatement"]
        can = tx[(tx["transaction_type"] == "Cancellation") & (tx["change_reason"] == "Non-Payment")]
        lapse = can.merge(back[["policy_term_id", "effective_date"]], on=["policy_term_id", "effective_date"])
        lapse = lapse[lapse["effective_date"] >= "2022-03-01"]
        if not len(lapse):
            self.skipTest("no reinstated lapse in this book")
        x = lapse.iloc[0]
        # its notice mailed nine days before the cancellation (the instalment missed three to four weeks before it)
        notices = (con["policy_id"] == x["policy_id"]) & (con["purpose"] == "Notice of Cancellation")
        window = (con["contact_date"] <= x["effective_date"]) & (
            (pd.to_datetime(x["effective_date"]) - pd.to_datetime(con["contact_date"])).dt.days <= 28)
        self.assertTrue((notices & window).any())
        con.loc[notices & window, "contact_date"] = (pd.to_datetime(x["effective_date"]) - pd.Timedelta(days=9)).strftime("%Y-%m-%d")
        self.assertTrue(self.has(self.failed(t), self.NOTICE))
        # and with none at all
        t = self.tables()
        con = t["customer_contact"]
        t["customer_contact"] = con[~((con["policy_id"] == x["policy_id"]) & (con["purpose"] == "Notice of Cancellation"))]
        self.assertTrue(self.has(self.failed(t), self.NOTICE))


if __name__ == "__main__":
    unittest.main()
