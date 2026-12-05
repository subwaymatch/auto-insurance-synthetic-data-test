"""Moves between the group's companies at a renewal, notified in time (Illinois): a transfer of a policyholder between
insurers of one group is not a non-renewal, but the named insured must be sent notice of it at least 60 days before
the renewal date (215 ILCS 5/143.11b; Illinois Department of Insurance, Review Requirements Checklist - Private
Passenger Auto). The company's pre-renewal review (the score ordered again, the company reviewed) runs on a business
day 65 to 79 days before the renewal date, on what is known that day, and a policy it moves gets a `Notice of
Transfer` letter that day; the renewal offer, 30 to 45 days ahead, rates the renewal in its new company.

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
from unittest import mock

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import validate  # noqa: E402
from autoins import simulate, tables  # noqa: E402
from autoins import config as C  # noqa: E402
from autoins.pipeline import generate  # noqa: E402
from autoins.refdata import Calendar, stream  # noqa: E402

CAL = Calendar(start=np.datetime64("2022-01-01"), valuation_day=1000, horizon=1001)


class ReviewDayTest(unittest.TestCase):
    """simulate._renewal_review: the company reviews the placement on its review day with what it knows that day (the
    drivers then on the policy, the incidents known by then), records the score and company on that day, and returns
    the moves, each to be notified that day."""

    EFF, REVIEW = 500, 432          # a renewal date and a review 68 days before it

    def sim(self) -> tuple[SimpleNamespace, dict]:
        # four policies: 0 standard with a preferred score and a clean record (a minor violation reaches the record the
        # day after the review); 1 preferred, clean, a driver with an at-fault accident joins after the review;
        # 2 preferred with an at-fault accident known before the review; 3 non-standard with a sound score, but new
        p = {"insurance_score": np.array([760.0, 760.0, 760.0, 700.0]), "tier": np.array([1, 0, 0, 2]),
             "score_level": np.zeros(4), "score_z": np.zeros(4), "pay_plan": np.zeros(4, dtype=int),
             "multi_policy": np.zeros(4, dtype=int), "zi": np.zeros(4, dtype=int),
             "inception_day": np.array([-900, -900, -900, -300])}
        drv = pd.DataFrame({"pol": [0, 1, 1, 2, 3], "added_day": [-900, -900, self.REVIEW + 5, -900, -300],
                            "removed_day": [-1, -1, -1, -1, -1]})
        inc = pd.DataFrame({"drv": [0, 2, 3], "day": [self.REVIEW - 40, self.REVIEW - 200, self.REVIEW - 100],
                            "kind": ["minor", "accident", "accident"],
                            "known_day": [self.REVIEW + 1, self.REVIEW - 150, self.REVIEW - 10]})
        sim = SimpleNamespace(st=SimpleNamespace(p=p), pop=SimpleNamespace(drv=drv), recs=simulate.Records(inc),
                              ref=SimpleNamespace(cal=CAL),
                              R_review=np.random.default_rng(1), account_score=simulate.History(),
                              account_plan=simulate.History())
        simulate._record_account(sim, np.arange(4), simulate.OPENING)
        return sim, p

    def review(self, sim, review_day: int) -> pd.DataFrame:
        n = 4
        # (every review that applies moves the policy, and no score is ordered again: the outcome is the rules')
        with mock.patch.dict(C.RETIER, p=1.0), mock.patch.dict(C.SCORE_REFRESH, every_years=1e9):
            return simulate._renewal_review(sim, np.arange(n), np.full(n, self.EFF), np.full(n, review_day), np.ones(n),
                                            np.array([3.0, 3.0, 3.0, 0.5]), np.array([10, 11, 12, 13]))

    def test_the_move_rests_on_what_is_known_on_the_review_day(self) -> None:
        sim, p = self.sim()
        moves = self.review(sim, self.REVIEW)
        # 0 moves up (the violation known a day later does not count); 1 stays (its new driver joined after the review);
        # 2 moves down for its accident; 3 has not been a year with the group
        self.assertEqual(moves[["pol", "day", "eff", "exp_term", "was", "tier"]].values.tolist(),
                         [[0, self.REVIEW, self.EFF, 10, 1, 0], [2, self.REVIEW, self.EFF, 12, 0, 1]])
        self.assertEqual(p["tier"].tolist(), [0, 0, 1, 2])
        # reviewed a day later, policy 0's violation is on the record: it stays where it is
        sim, p = self.sim()
        moves = self.review(sim, self.REVIEW + 1)
        self.assertEqual(moves.pol.tolist(), [2])
        self.assertEqual(p["tier"][0], 1)

    def test_recorded_on_the_review_day_and_read_on_the_offer_day(self) -> None:
        sim, _ = self.sim()
        self.review(sim, self.REVIEW)
        pols = np.arange(4)
        tier = lambda day: sim.account_score.at(pols, np.full(4, day))[1].tolist()
        self.assertEqual(tier(self.REVIEW - 1), [1, 0, 0, 2])
        self.assertEqual(tier(self.REVIEW), [0, 0, 1, 2])
        self.assertEqual(tier(self.EFF - 40), [0, 0, 1, 2])           # the offer, 40 days ahead, rates the new company
        # a household change after the review (a move: the plan and other policies) leaves the review alone
        sim.st.p["multi_policy"][0] = 1
        simulate._record_account(sim, np.array([0]), self.REVIEW + 10, score=False)
        self.assertEqual(tier(self.EFF - 40)[0], 0)
        self.assertEqual(sim.account_plan.at(np.array([0]), np.array([self.EFF - 40]))[1].tolist(), [1])

    def test_not_moved_when_flagged_for_non_renewal_that_day(self) -> None:
        # policy 2's driver has a second at-fault accident known before the review: the underwriting review would
        # flag the policy that day, so it is not moved (whether it is renewed at all is decided with the offer)
        sim, p = self.sim()
        sim.recs.add([3], [self.REVIEW - 60], [simulate.KIND["accident"]], [self.REVIEW - 20])
        moves = self.review(sim, self.REVIEW)
        self.assertEqual(moves.pol.tolist(), [0])
        self.assertEqual(p["tier"].tolist(), [0, 0, 0, 2])
        # known only after the review, the second accident leaves the move as it was
        sim, p = self.sim()
        sim.recs.add([3], [self.REVIEW - 60], [simulate.KIND["accident"]], [self.REVIEW + 3])
        self.assertEqual(self.review(sim, self.REVIEW).pol.tolist(), [0, 2])

    def test_no_moves(self) -> None:
        sim, _ = self.sim()
        with mock.patch.dict(C.RETIER, p=0.0):
            moves = simulate._renewal_review(sim, np.arange(4), np.full(4, self.EFF), np.full(4, self.REVIEW), np.ones(4),
                                             np.full(4, 3.0))
        self.assertEqual(len(moves), 0)
        self.assertEqual(list(moves.columns), simulate.TRANSFER_COLUMNS)


class NoticeTest(unittest.TestCase):
    """tables._communications: a policy moved to another company gets a `Notice of Transfer` letter on its review day,
    whether it takes paper or email, and whatever then becomes of the renewal; the other contacts are as they were."""

    @staticmethod
    def contacts(transfers: pd.DataFrame = None, paperless: bool = False, cancel_day: int = -1) -> pd.DataFrame:
        eff = 600
        terms = pd.DataFrame({"term": [0], "pol": [0], "s": [eff - 365], "e": [eff], "new_business": [False],
                              "cancel_reason": ["Insured Request" if cancel_day >= 0 else ""], "cancel_day": [cancel_day]})
        offers = pd.DataFrame({"pol": [0], "offer_day": [eff - 40], "company": [False], "revised_day": [-1], "eff": [eff]})
        offers = offers if cancel_day < 0 else offers.iloc[:0]
        empty = pd.DataFrame({"pol": pd.Series([], dtype=int), "report_day": pd.Series([], dtype=int)})
        cg = pd.DataFrame({"open": pd.Series([], dtype=bool), "close_day": pd.Series([], dtype=int)})
        rows = pd.DataFrame({"term": [0], "s": [eff - 365], "pol": [0]})
        notices = pd.DataFrame({"term": [0], "day": [eff - 200], "purpose": ["Past Due Notice"]})
        seed = next(k for k in range(1, 100) if (stream(k, "communications").random(1)[0] < 0.62) == paperless)
        D = lambda d: pd.Series(CAL.date(np.asarray(d))).astype(str).to_numpy()
        out = tables._communications(C.Config(seed=seed), CAL, pd.DataFrame({"pol": [0]}), terms, rows, empty, cg, None,
                                     offers, notices, D, lambda p: np.asarray(p) + 1, transfers=transfers)
        return out.assign(day=[int((np.datetime64(d) - CAL.start).astype(int)) for d in out.contact_date])

    @staticmethod
    def review_day(eff: int = 600) -> int:
        d = eff - 66
        while not bool(CAL.is_business(np.array([d]))[0]):
            d -= 1
        return d

    def test_a_letter_on_the_review_day(self) -> None:
        day = self.review_day()
        moved = pd.DataFrame({"pol": [0], "day": [day], "eff": [600], "exp_term": [0], "was": [1], "tier": [0]})
        for paperless in (False, True):
            got = self.contacts(moved, paperless)
            n = got[got.purpose == "Notice of Transfer"]
            self.assertEqual(n[["day", "contact_method"]].values.tolist(), [[day, "Written Letter"]])
            self.assertGreaterEqual(600 - day, C.TRANSFER_NOTICE_DAYS)
            # the other contacts, and how each was sent, are as they were without it
            without = self.contacts(None, paperless)
            pd.testing.assert_frame_equal(got[got.purpose != "Notice of Transfer"][["day", "contact_method", "purpose"]]
                                          .reset_index(drop=True), without[["day", "contact_method", "purpose"]])
        # a policy cancelled after its review, with no offer, keeps its notice
        got = self.contacts(moved, cancel_day=day + 10)
        self.assertEqual(got.loc[got.purpose == "Notice of Transfer", "day"].tolist(), [day])
        self.assertNotIn("Renewal Offer", set(got.purpose))


class BookTest(unittest.TestCase):
    """A small book: every move between companies is reviewed and notified at least 60 days ahead, on a business day
    and by the valuation date, its offer rated in the new company; reviews due by the valuation date are made even when
    the offer would come after it; and validate.py's checks pass on the book and fail without the notices."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.TemporaryDirectory()
        cfg = replace(C.Config(), n_policies=2500, seed=31, out_dir=Path(cls.tmp.name))
        run, kept = simulate.run, {}

        def keep(*a, **k):
            kept["res"] = run(*a, **k)
            return kept["res"]

        with mock.patch.object(simulate, "run", keep):
            cls.summary = generate(cfg)
        cls.res = kept["res"]
        cls.cal = cls.res.sim.ref.cal
        cls.t = validate.load(cfg.out_dir)
        cls.valuation = np.datetime64(cls.summary["valuation"])

    @classmethod
    def tearDownClass(cls) -> None:
        cls.tmp.cleanup()

    def test_every_move_is_reviewed_and_notified_in_time(self) -> None:
        tr, terms, V = self.res.transfers, self.res.terms, self.cal.valuation_day
        self.assertGreater(len(tr), 50)
        lead = tr.eff - tr.day
        self.assertTrue(lead.between(*C.TRANSFER_REVIEW_LEAD_DAYS).all())
        self.assertTrue(self.cal.is_business(tr.day.to_numpy()).all())
        self.assertTrue((tr.day <= V).all())
        # every renewal written in another company than the term before it was moved by a review, and its offer (rated
        # in the new company) came after the review
        tt = terms.sort_values(["pol", "s"])
        prev = tt.groupby("pol").tier.shift()
        moved = tt[prev.notna() & (tt.tier != prev)].assign(was=prev)
        m = moved.merge(tr, left_on=["pol", "s"], right_on=["pol", "eff"], suffixes=("", "_review"), how="left")
        self.assertEqual(len(m), len(moved))
        self.assertTrue(m.day.notna().all())
        self.assertTrue((m.tier == m.tier_review).all() and (m.was == m.was_review).all())
        self.assertTrue((m.day < m.offer_day).all())
        # and every move whose renewal was written took effect
        w = tr.merge(tt[["pol", "s", "tier"]], left_on=["pol", "eff"], right_on=["pol", "s"], suffixes=("", "_term"))
        self.assertTrue((w.tier == w.tier_term).all())
        # the company and score are recorded on the review day: before it, the company of the expiring term
        acc = self.res.sim.account_score
        self.assertEqual(acc.at(tr.pol.to_numpy(), tr.day.to_numpy())[1].tolist(), tr.tier.tolist())
        self.assertEqual(acc.at(tr.pol.to_numpy(), tr.day.to_numpy() - 1)[1].tolist(), tr.was.tolist())

    def test_reviews_due_by_the_valuation_date_are_made_though_the_offer_is_later(self) -> None:
        tr, off, V = self.res.transfers, self.res.offers, self.cal.valuation_day
        # (an offer is made 30 to 45 days before the renewal: one more than 45 days after the valuation date is later)
        later = tr[tr.eff - C.RENEWAL_OFFER_LEAD_DAYS[1] > V]
        self.assertGreater(len(later), 0)
        self.assertEqual(len(later.merge(off[["pol", "eff"]], on=["pol", "eff"])), 0)
        # ... and notified: every review in the extract has its letter
        notice = self.t["customer_contact"]
        notice = notice[notice["purpose"] == "Notice of Transfer"]
        days = pd.to_datetime(notice["contact_date"]).sub(pd.Timestamp(self.cal.start)).dt.days
        self.assertEqual(sorted(days), sorted(tr.day[tr.day >= 0]))
        self.assertTrue((notice["contact_method"] == "Written Letter").all())

    def failed(self, t: dict) -> list[str]:
        """The checks of validate.integrity_audit_v1118_transfers and integrity_audit_v1115 that fail on the tables t."""
        rep, out = validate.Report(), io.StringIO()
        with contextlib.redirect_stdout(out):
            validate.integrity_audit_v1118_transfers(rep, t, self.valuation)
            validate.integrity_audit_v1115(rep, t, self.valuation)
        return [line.split("] ", 1)[1].split(":")[0] for line in out.getvalue().splitlines() if "[FAIL]" in line]

    def tables(self) -> dict:
        return {k: v.copy() for k, v in self.t.items()}

    def notice_of_a_move(self, t: dict) -> int:
        """The index of a notice of transfer for a renewal written in another company, in t's contacts."""
        moved = validate.transfer_notices(t["policy_term"], t["customer_contact"]).dropna(subset=["review_date"])
        c = t["customer_contact"]
        return c.index[(c["purpose"] == "Notice of Transfer") & (c["policy_id"] == moved["policy_id"].iloc[0])
                       & (c["contact_date"] == moved["review_date"].iloc[0])][0]

    def test_the_checks_pass_and_fail_without_the_notices(self) -> None:
        self.assertEqual(self.failed(self.tables()), [])
        # the book as it was before: no notices at all
        t = self.tables()
        t["customer_contact"] = t["customer_contact"][t["customer_contact"]["purpose"] != "Notice of Transfer"]
        self.assertTrue(any("notice of transfer" in f for f in self.failed(t)))
        # one notice missing, sent by email, or dated 59 days before the renewal
        t = self.tables()
        t["customer_contact"] = t["customer_contact"].drop(self.notice_of_a_move(t))
        self.assertTrue(any(f.startswith("every renewal written in another") for f in self.failed(t)))
        t = self.tables()
        t["customer_contact"].loc[self.notice_of_a_move(t), "contact_method"] = "Email"
        self.assertTrue(any(f.startswith("every renewal written in another") for f in self.failed(t)))
        t = self.tables()
        i = self.notice_of_a_move(t)
        c, term = t["customer_contact"], t["policy_term"]
        moved = validate.transfer_notices(term, c).dropna(subset=["review_date"]).iloc[0]
        c.loc[i, "contact_date"] = str((pd.Timestamp(moved["renewal_effective_date"]) - pd.Timedelta(days=59)).date())
        self.assertGreaterEqual(len(self.failed(t)), 2)

    def test_a_notice_for_a_renewal_that_stayed_fails(self) -> None:
        t = self.tables()
        term = t["policy_term"].sort_values(["policy_id", "term_number"])
        prev = term.groupby("policy_id")["company_id"].shift()
        stayed = term[prev.notna() & (term["company_id"] == prev) & (term["effective_date"] > "2023")].iloc[0]
        day = pd.Timestamp(stayed["effective_date"]) - pd.Timedelta(days=66)
        while not validate.business_day([day])[0]:
            day -= pd.Timedelta(days=1)
        extra = t["customer_contact"].iloc[:1].assign(contact_id="CM999999999", policy_id=stayed["policy_id"],
                                                      contact_date=str(day.date()), contact_method="Written Letter",
                                                      purpose="Notice of Transfer")
        t["customer_contact"] = pd.concat([t["customer_contact"], extra], ignore_index=True)
        self.assertTrue(any(f.startswith("every notice of transfer") for f in self.failed(t)))


if __name__ == "__main__":
    unittest.main()
