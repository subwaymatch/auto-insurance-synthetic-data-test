"""The fixes of the audit of v1.1.17 (docs/realism-audit-v1.1.17.md): a total loss's case reserve carries no tax and
fees before the insured shows a replacement; the account's score and plan are recorded apart; a lease bought out is
owed as bought, and recorded when the car leaves; billing does not threaten to cancel a policy that has already ended,
and a revised renewal offer reaches the customer by the renewal date. (The SIU file dates: tests/test_claim_files.py;
the premium split by coverage: tests/test_audit_v1116.py, CoverageLegsTest.)

Run with:  python -m unittest discover -s tests"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from autoins import billing, claims, simulate, tables, truth  # noqa: E402
from autoins import config as C  # noqa: E402
from autoins.refdata import Calendar  # noqa: E402

CAL = Calendar(start=np.datetime64("2022-01-01"), valuation_day=1000, horizon=1001)


class TotalLossReserveTest(unittest.TestCase):
    """claims._outstanding: before the insured shows a replacement, a total loss's reserve is capped at the car's value
    less the deductible; the replacement's sales tax and fees come into it only from then (finding 1)."""

    def test_tax_and_fees_join_the_cap_once_shown(self) -> None:
        nan = np.nan
        ev = pd.DataFrame({"fid": [1, 1, 1], "day": [10, 40, 60], "order": [0, 1, 1], "est": [16_000.0, nan, nan],
                           "pay": [0.0, 0.0, 0.0], "txn": ["Open", "Review", "Review"]})
        value, deductible, tax_fees, shown = 15_000.0, 500.0, 1_200.0, 50
        cap = pd.Series([value - deductible + tax_fees], index=[1])
        early = (pd.Series([value - deductible], index=[1]), pd.Series([shown], index=[1]))
        out = claims._outstanding(ev, "Loss", 0.0, cap, early=early)
        self.assertEqual(out[["day", "outstanding"]].values.tolist(), [[10, 14_500.0], [60, 15_700.0]])
        # (without a replacement shown, nothing ever adds them)
        never = (early[0], pd.Series([claims.NO_DAY * -1], index=[1]))
        out = claims._outstanding(ev, "Loss", 0.0, cap, early=never)
        self.assertEqual(out.outstanding.tolist(), [14_500.0])


class AccountHistoryTest(unittest.TestCase):
    """simulate._record_account: the company's review (score, tier) and the household's changes (pay plan, other
    policies) are recorded apart, so neither carries an old or a not-yet-effective value of the other (finding 2)."""

    def test_a_move_does_not_record_the_score_and_a_review_not_the_plan(self) -> None:
        p = {"insurance_score": np.array([700.0]), "tier": np.array([2]), "pay_plan": np.array([1]), "multi_policy": np.array([0])}
        sim = SimpleNamespace(st=SimpleNamespace(p=p), account_score=simulate.History(), account_plan=simulate.History())
        pols = np.array([0])
        simulate._record_account(sim, pols, simulate.OPENING)
        # the renewal's review on its offer day (day 100) scores the household again; then it moves (day 150) and
        # takes a home policy with the company
        p["insurance_score"][0], p["tier"][0] = 650.0, 3
        simulate._record_account(sim, pols, 100, plan=False)
        p["multi_policy"][0] = 1
        simulate._record_account(sim, pols, 150, score=False)
        score = lambda day: [int(x[0]) for x in sim.account_score.at(pols, [day])]
        plan = lambda day: [int(x[0]) for x in sim.account_plan.at(pols, [day])]
        self.assertEqual(score(99), [700, 2])
        self.assertEqual(score(100), [650, 3])
        self.assertEqual(score(200), [650, 3])
        self.assertEqual(plan(149), [1, 0])
        self.assertEqual(plan(150), [1, 1])
        # a review after the move, with the score as it then stands, leaves the move's plan alone
        p["multi_policy"][0] = 0                                       # (the household's state moves on again)
        simulate._record_account(sim, pols, 300, plan=False)
        self.assertEqual(plan(300), [1, 1])
        # (no score: recorded as -1)
        p["insurance_score"][0] = np.nan
        simulate._record_account(sim, pols, 400, plan=False)
        self.assertEqual(score(400), [-1, 3])


class LeaseBuyoutTest(unittest.TestCase):
    """truth.loan_balance and simulate._settle_buyouts: a lease bought out is owed as bought from the buyout on, even
    before the car's record shows it (finding 4, Fixtures B and C)."""

    @staticmethod
    def car(how: int, buy_months: int = 0, buy_apr: float = 0.0) -> dict:
        m = int(truth.months_later(CAL, 0, 36))
        return {"ownership": np.array(["Leased"], dtype=object), "loan_start": np.array([0]), "loan_months": np.array([36]),
                "loan_apr": np.array([0.06]), "loan_amount": np.array([30_000.0]), "loan_balloon": np.array([18_000.0]),
                "loan_end": np.array([m]), "lease_end": np.array([how]), "lease_until": np.array([m]),
                "buy_months": np.array([buy_months]), "buy_apr": np.array([buy_apr]), "has_gap": np.array([True]),
                "pol": np.array([0])}

    def test_a_buyout_with_cash_owes_nothing_and_with_a_loan_the_new_loan(self) -> None:
        cash = self.car(truth.LEASE_BOUGHT)
        m = int(cash["lease_until"][0])
        self.assertGreater(float(truth.loan_balance(cash, np.array([0]), np.array([m - 30]), CAL)[0]), 18_000.0)
        self.assertEqual(float(truth.loan_balance(cash, np.array([0]), np.array([m + 30]), CAL)[0]), 0.0)
        self.assertEqual(float(truth.gap_shortfall(truth.loan_balance(cash, np.array([0]), np.array([m + 30]), CAL), 15_000.0)[0]), 0.0)
        loan = self.car(truth.LEASE_BOUGHT_LOAN, 48, 0.09)
        day = int(truth.months_later(CAL, m, 6)) + 5
        want = float(truth.amortized_balance(18_000.0, 0.09, 48, 6))
        self.assertAlmostEqual(float(truth.loan_balance(loan, np.array([0]), np.array([day]), CAL)[0]), want, places=2)
        self.assertAlmostEqual(float(truth.gap_shortfall(want, 15_000.0)), 1_086.86, places=2)

    def test_a_car_leaving_after_its_buyout_leaves_as_bought(self) -> None:
        for how, after in ((truth.LEASE_BOUGHT, "Owned"), (truth.LEASE_BOUGHT_LOAN, "Financed")):
            v = self.car(how, 48, 0.09)
            sim = SimpleNamespace(st=SimpleNamespace(v=v), ref=SimpleNamespace(cal=CAL))
            m = int(v["lease_until"][0])
            simulate._settle_buyouts(sim, np.array([0]), np.array([m - 1]))       # (not bought yet: still leased)
            self.assertEqual(v["ownership"][0], "Leased")
            simulate._settle_buyouts(sim, np.array([0]), np.array([m + 40]))
            self.assertEqual(v["ownership"][0], after)


class BillingNoticeTest(unittest.TestCase):
    """billing._notices: an endorsement billed late in a policy's last term and paid late after it expired gets its
    past-due notice, but no notice of cancellation: there is no cover left to cancel (finding 6)."""

    def test_no_notice_of_cancellation_after_the_policy_ended(self) -> None:
        due = 500
        inv = pd.DataFrame({"kind": ["Endorsement"], "term": [0], "due": [due], "paid_day": [due + 20], "stop": [10 ** 9],
                            "quiet_from": [10 ** 9], "quiet_to": [10 ** 9], "draft": [False], "bounce_day": [billing.NO_DAY],
                            "missed": [False]})
        kinds = lambda ended: sorted(billing._notices(CAL, inv, 1_000, ended).purpose)
        self.assertEqual(kinds(None), ["Notice of Cancellation", "Past Due Notice"])        # a policy still running
        self.assertEqual(kinds(np.array([due - 5])), ["Past Due Notice"])                   # expired, not renewed
        self.assertEqual(kinds(np.array([10 ** 9])), ["Notice of Cancellation", "Past Due Notice"])


class CommunicationsTest(unittest.TestCase):
    """tables._communications: a revised renewal offer reaches the customer by the renewal date, and a policy that was
    not renewed gets no notice of cancellation after it expired (finding 6)."""

    @staticmethod
    def contacts(revised: int, eff: int, notices: pd.DataFrame = None, paperless: bool = False) -> pd.DataFrame:
        terms = pd.DataFrame({"term": [0], "pol": [0], "s": [eff - 182], "e": [eff], "new_business": [False],
                              "cancel_reason": [""], "cancel_day": [-1]})
        offers = pd.DataFrame({"pol": [0], "offer_day": [eff - 40], "company": [False], "revised_day": [revised], "eff": [eff]})
        empty = pd.DataFrame({"pol": pd.Series([], dtype=int), "report_day": pd.Series([], dtype=int)})
        cg = pd.DataFrame({"open": pd.Series([], dtype=bool), "close_day": pd.Series([], dtype=int)})
        rows = pd.DataFrame({"term": [0], "s": [eff - 182], "pol": [0]})
        notices = notices if notices is not None else pd.DataFrame({"term": [], "day": [], "purpose": []})
        cfg = C.Config(seed=CommunicationsTest.seed(paperless))
        D = lambda d: pd.Series(CAL.date(np.asarray(d))).astype(str).to_numpy()
        out = tables._communications(cfg, CAL, pd.DataFrame({"pol": [0]}), terms, rows, empty, cg, None, offers, notices,
                                     D, lambda p: np.asarray(p) + 1)
        return out.assign(day=[int((np.datetime64(d) - CAL.start).astype(int)) for d in out.contact_date])

    @staticmethod
    def seed(paperless: bool) -> int:
        """A seed whose one household takes its mail on paper (or by email)."""
        from autoins.refdata import stream
        return next(k for k in range(1, 100) if (stream(k, "communications").random(1)[0] < 0.62) == paperless)

    def weekday(self, want: int, after: int) -> int:
        d = after
        while int(CAL.weekday(np.array([d]))[0]) != want or bool(CAL.is_holiday(np.array([d]))[0]):
            d += 1
        return d

    def test_a_revised_offer_reaches_the_customer_by_the_renewal_date(self) -> None:
        sat = self.weekday(5, 400)
        for revised, eff in ((sat, sat + 1), (sat + 1, sat + 2), (sat - 3, sat + 2), (sat + 1, sat + 1)):
            got = self.contacts(revised, eff)
            rev = got[got.purpose == "Revised Renewal Offer"]
            self.assertTrue((rev.day <= eff).all(), (revised, eff, rev))
            self.assertTrue((rev.day >= revised).all())
        # a Saturday change for a Sunday renewal is phoned through that day; a Wednesday one goes by post
        got = self.contacts(sat, sat + 1)
        self.assertEqual(got.loc[got.purpose == "Revised Renewal Offer", ["day", "contact_method"]].values.tolist(), [[sat, "Phone Call"]])
        got = self.contacts(sat - 3, sat + 2)
        self.assertEqual(len(got[got.purpose == "Revised Renewal Offer"]), 1)
        # one made on the renewal date itself, a Sunday, cannot reach a customer on paper before it: none is sent; one
        # taking email gets it that day
        got = self.contacts(sat + 1, sat + 1)
        self.assertEqual(len(got[got.purpose == "Revised Renewal Offer"]), 0)
        got = self.contacts(sat + 1, sat + 1, paperless=True)
        self.assertEqual(got.loc[got.purpose == "Revised Renewal Offer", ["day", "contact_method"]].values.tolist(), [[sat + 1, "Email"]])

    def test_no_notice_of_cancellation_after_a_policy_expired_unrenewed(self) -> None:
        eff = self.weekday(1, 400)
        notices = pd.DataFrame({"term": [0, 0], "day": [eff - 10, eff + 12], "purpose": ["Notice of Cancellation", "Notice of Cancellation"]})
        got = self.contacts(-1, eff, notices)
        self.assertEqual(got.loc[got.purpose == "Notice of Cancellation", "day"].tolist(), [int(CAL.next_business(eff - 10))])


if __name__ == "__main__":
    unittest.main()
