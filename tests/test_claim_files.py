"""The claim files (autoins/claim_files.py): handling and status history, special investigations, claimants, diagnoses.

Run with:  python -m unittest discover tests
"""
from __future__ import annotations

import contextlib
import io
import re
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import validate  # noqa: E402
from autoins import claim_files, payments  # noqa: E402
from autoins import config as C  # noqa: E402
from autoins.claims import INJURY_TYPES, NO_DAY  # noqa: E402
from autoins.pipeline import generate  # noqa: E402
from autoins.refdata import Calendar  # noqa: E402


def calendar(valuation_day: int = 400) -> Calendar:
    return Calendar(start=np.datetime64("2022-01-01"), valuation_day=valuation_day, horizon=valuation_day + 1)


def staff(rows) -> tuple[pd.DataFrame, pd.DataFrame]:
    """(employees, desks) from rows of (desk, office, title, start, end): one office's desks and the head office."""
    emp = pd.DataFrame(rows, columns=["desk", "office", "title", "start", "end"])
    emp["emp"] = np.arange(len(emp))
    emp["authority"] = emp.title.map(payments.AUTHORITY)
    return emp, emp[["desk", "office", "title"]].drop_duplicates("desk").reset_index(drop=True)


class HandlingHistoryTest(unittest.TestCase):
    """A claim's assignments are the desk roster read day by day: the adjuster, then whoever covers the empty desk,
    then the adjuster hired to it."""

    def setUp(self) -> None:
        # the adjuster (0) leaves on day 100 and the desk is filled on day 130 (1); the supervisor covering it (2) leaves
        # on day 110 and the next one (3) starts on day 120, the claims manager (4) covering in between
        self.emp, self.desks = staff([(0, 1, "Claims Adjuster", -500, 100), (0, 1, "Claims Adjuster", 130, -1),
                                      (1, 1, "Claims Supervisor", -400, 110), (1, 1, "Claims Supervisor", 120, -1),
                                      (2, 0, "Claims Manager", -900, -1)])
        self.cal = calendar()
        self.roster = payments.Roster(self.emp, self.desks)

    def history(self, report, close) -> pd.DataFrame:
        n = len(report)
        return claim_files.assignments(self.cal, self.roster, np.zeros(n, dtype=int), np.ones(n, dtype=int),
                                       np.array(report), np.array(close))

    def test_a_claim_follows_its_desk(self) -> None:
        a = self.history([50, 50, 105, 50], [90, 125, 401, 100])
        rows = lambda k: [tuple(r) for r in a[a.claim == k][["emp", "start", "end", "reason"]].itertuples(index=False)]
        self.assertEqual(rows(0), [(0, 50, 90, "New Claim")])
        self.assertEqual(rows(1), [(0, 50, 100, "New Claim"), (2, 100, 110, "Desk Vacant"), (4, 110, 120, "Supervisor Change"),
                                   (3, 120, 125, "Supervisor Change")])
        # reported while the desk was empty and still open at the valuation date: the last assignment is running
        self.assertEqual(rows(2), [(2, 105, 110, "New Claim"), (4, 110, 120, "Supervisor Change"),
                                   (3, 120, 130, "Supervisor Change"), (1, 130, NO_DAY, "Desk Filled")])
        # closed on the day its adjuster left: the supervisor took the file that day and closed it
        self.assertEqual(rows(3), [(0, 50, 100, "New Claim"), (2, 100, 100, "Desk Vacant")])
        self.assertTrue(a.start.is_monotonic_increasing)

    def test_history_agrees_with_the_adjuster_and_the_approvals(self) -> None:
        """Whatever the dates: the last assignment is the handler on the close day (claim.adjuster_id), the rows are
        contiguous, and on any day the row in force is the handler payments.Roster.approver starts from."""
        r = np.random.default_rng(3)
        report = r.integers(-60, 380, 300)
        close = report + r.integers(1, 200, 300)
        close = np.where(close > 400, 401, close)                      # open at the valuation date
        a = self.history(report, close)
        desk, office = np.zeros(300, dtype=int), np.ones(300, dtype=int)
        last = a.groupby("claim").tail(1).set_index("claim")
        self.assertEqual(last.emp.reindex(np.arange(300)).tolist(),
                         self.roster.handler(desk, office, np.minimum(close, 400)).tolist())
        self.assertTrue((last.end.reindex(np.arange(300)).to_numpy() == np.where(close > 400, NO_DAY, close)).all())
        nxt = a.groupby("claim").start.shift(-1)
        self.assertTrue((a.end[nxt.notna()] == nxt.dropna()).all())
        self.assertTrue((a.groupby("claim").start.first().reindex(np.arange(300)).to_numpy() == report).all())
        day = report + ((np.minimum(close, 400) - report) * r.random(300)).astype(int)
        at = a.assign(c=a.claim).merge(pd.DataFrame(dict(c=np.arange(300), day=day)), on="c")
        at = at[at.start <= at.day].groupby("c").tail(1).set_index("c").emp.reindex(np.arange(300))
        self.assertEqual(at.tolist(), self.roster.handler(desk, office, day).tolist())
        small = self.roster.approver(desk, office, day, np.full(300, 500.0))
        self.assertEqual(at.tolist(), small.tolist())                  # within anyone's authority: the handler approves
        large = self.roster.approver(desk, office, day, np.full(300, 50_000.0))
        adjuster = self.emp.title.to_numpy()[at.to_numpy()] == "Claims Adjuster"
        self.assertTrue((large[adjuster] != at.to_numpy()[adjuster]).all())

    def test_no_claims(self) -> None:
        self.assertEqual(len(self.history([], [])), 0)


class StatusHistoryTest(unittest.TestCase):
    def test_rows_stop_at_the_valuation_date(self) -> None:
        f = pd.DataFrame(dict(
            open_day=[10, 10, 10, 395, 10], close_day=[50, 50, 390, 410, 395],
            reopen_day=[NO_DAY, 100, 398, NO_DAY, 402], final_close_day=[50, 120, 405, 410, 420]))
        h = claim_files.status_history(calendar(400), f)
        steps = lambda k: list(zip(h[h.feature == k].day, h[h.feature == k].status))
        self.assertEqual(steps(0), [(10, "Open"), (50, "Closed")])
        self.assertEqual(steps(1), [(10, "Open"), (50, "Closed"), (100, "Reopened"), (120, "Closed")])
        self.assertEqual(steps(2), [(10, "Open"), (390, "Closed"), (398, "Reopened")])     # closes again after the valuation date
        self.assertEqual(steps(3), [(395, "Open")])
        self.assertEqual(steps(4), [(10, "Open"), (395, "Closed")])                        # reopens after it
        self.assertTrue(h.day.is_monotonic_increasing and (h.day <= 400).all())


class DiagnosisTest(unittest.TestCase):
    def test_the_code_list_is_well_formed_and_the_validator_knows_it(self) -> None:
        codes = claim_files.diagnosis_codes()
        self.assertEqual(list(codes), INJURY_TYPES)
        seen = set()
        for kind, by_code in codes.items():
            self.assertGreaterEqual(len(by_code), 5, kind)
            for code, part in by_code.items():
                # an ICD-10-CM injury code in full: category, a dot, and four characters ending in the encounter
                self.assertRegex(code, r"^[ST]\d\d\.[0-9X]{3}A$")
                self.assertTrue(re.fullmatch(validate.DIAGNOSIS_CODES[kind], code), f"{kind} {code}")
                self.assertIn(part, validate.BODY_REGIONS[code[:2]], code)
                self.assertNotIn(code, seen)                         # a code tells the injury type
                seen.add(code)
            self.assertGreater(min(w for _, _, w in claim_files.DIAGNOSES[kind]), 0)
        # the lists the task names: whiplash, neck strain and low back strain are soft-tissue codes
        self.assertTrue({"S13.4XXA", "S16.1XXA", "S39.012A"} <= set(codes["Soft Tissue"]))

    def test_one_diagnosis_per_person_of_their_worst_injury(self) -> None:
        kinds = ["Soft Tissue", "Fracture", "", "Laceration", "Fatality", "Head or Spinal Injury"] * 50
        f = pd.DataFrame(dict(cvg=["MED", "UM", "COLL", "BI", "BI", "BI"] * 50, injury_type=kinds))
        person = np.repeat(np.arange(50) * 10, 6) + np.tile([0, 0, 0, 1, 2, 3], 50)   # the driver's MED, UM and COLL are one person
        cfg = replace(C.Config(), seed=5)
        code, part = claim_files.diagnoses(cfg, f, person)
        again, _ = claim_files.diagnoses(cfg, f, person)
        self.assertEqual(code.tolist(), again.tolist())
        codes = claim_files.diagnosis_codes()
        self.assertTrue((code[2::6] == "").all() and (part[2::6] == "").all())            # no diagnosis on collision
        self.assertEqual(code[0::6].tolist(), code[1::6].tolist())                        # the same on MED and UM
        self.assertTrue(set(code[0::6]) <= set(codes["Fracture"]))                        # ... of the more severe type
        for k, kind in ((3, "Laceration"), (4, "Fatality"), (5, "Head or Spinal Injury")):
            self.assertTrue(set(code[k::6]) <= set(codes[kind]), kind)
        self.assertTrue(all(codes[kind][c] == p for kind in codes for c, p in zip(code, part) if c in codes[kind]))
        self.assertGreater(len(set(code[0::6])), 5)


class RepeatClaimantTest(unittest.TestCase):
    """claim_files.same_people: a few people outside the policy are an earlier claim's claimant."""

    def setUp(self) -> None:
        r = np.random.default_rng(1)
        n = 400
        self.claims = pd.DataFrame(dict(claim_id=np.arange(1, n + 1), pol=r.integers(0, 150, n), day=np.sort(r.integers(0, 1500, n)),
                                        peril=np.where(np.arange(n) % 9 == 4, "AF_SV", "AF_MV")))
        rows = []
        for c in range(1, n + 1):
            rows += [(c, "COLL", 1, -1, ""), (c, "PD", 1, -1, "")]
            if c % 2:
                rows += [(c, "MED", 1, 7, "Soft Tissue"), (c, "BI", 2, -1, "Fatality" if c % 5 == 0 else "Soft Tissue"),
                         (c, "BI", 3, -1, "Fracture")]
            if c % 7 == 0:
                rows += [(c, "UM", 1, 7, "Soft Tissue"), (c, "UM", 2, -1, "Laceration")]
        self.f = pd.DataFrame(rows, columns=["claim_id", "cvg", "claimant", "injured", "injury_type"])
        self.ref = SimpleNamespace(zips=pd.DataFrame(dict(lat=41.6 + r.random(30) * 0.6, lon=-88.3 + r.random(30) * 0.7)))
        self.zi = r.integers(0, 30, n)
        self.cfg = replace(C.Config(), seed=3)

    def link(self, share: float) -> np.ndarray:
        keep = claim_files.REPEAT_CLAIMANT_P
        claim_files.REPEAT_CLAIMANT_P = share
        try:
            return claim_files.same_people(self.cfg, self.ref, self.f, self.claims, self.zi)
        finally:
            claim_files.REPEAT_CLAIMANT_P = keep

    def test_who_can_be_whom(self) -> None:
        f, claims = self.f, self.claims
        who = payments.claimant_person(f.claim_id.to_numpy(), f.cvg.to_numpy(), f.claimant.to_numpy())
        same = self.link(0.5)                                           # far more than the data's share, to exercise the rules
        again = np.flatnonzero(same != np.arange(len(same)))
        self.assertGreater(len(again), 100)
        third = np.zeros(len(same), dtype=bool)
        third[who[claim_files.outside(f)]] = True
        claim = np.zeros(len(same), dtype=int)
        claim[who] = f.claim_id.to_numpy() - 1
        died = np.zeros(len(same), dtype=bool)
        np.logical_or.at(died, who, f.injury_type.to_numpy() == "Fatality")
        earlier = same[again]
        self.assertTrue(third[again].all() and third[earlier].all())            # only people outside the policy
        # ... in the traffic: never the owner of property a car alone ran into
        prop = who[(f.cvg == "PD").to_numpy() & (claims.peril.to_numpy()[f.claim_id.to_numpy() - 1] == "AF_SV")]
        self.assertTrue(len(prop) and not (set(prop) & (set(again) | set(earlier))))
        gap = claims.day.to_numpy()[claim[again]] - claims.day.to_numpy()[claim[earlier]]
        self.assertGreaterEqual(gap.min(), claim_files.REPEAT_MIN_GAP_DAYS)     # an earlier accident, months before
        self.assertTrue((claims.pol.to_numpy()[claim[earlier]] != claims.pol.to_numpy()[claim[again]]).all())
        self.assertFalse(died[earlier].any())                                   # never someone killed in the earlier crash
        self.assertEqual(len(set(earlier)), len(earlier))                       # nobody is the earlier person twice
        self.assertFalse(set(earlier) & set(again))                             # ... or on a third claim
        self.assertEqual(same.tolist(), self.link(0.5).tolist())                # the same seed, the same people

    def test_share_and_the_claimant_table(self) -> None:
        f = self.f.assign(open_day=self.claims.day.to_numpy()[self.f.claim_id.to_numpy() - 1] + 3)
        who = payments.claimant_person(f.claim_id.to_numpy(), f.cvg.to_numpy(), f.claimant.to_numpy())
        self.assertEqual(self.link(0.0).tolist(), list(range(who.max() + 1)))
        same = self.link(0.2)
        n = who.max() + 1
        r = np.random.default_rng(0)
        people = pd.DataFrame(dict(first_name=[f"F{i}" for i in range(n)], last_name=[f"L{i}" for i in range(n)],
                                   male=r.random(n) < 0.5, born=r.integers(1945, 2006, n), zi=r.integers(0, 30, n))).iloc[same]
        people = people.reset_index(drop=True).assign(same=same)
        ref = SimpleNamespace(zips=pd.DataFrame(dict(zip=[f"60{i:03d}" for i in range(30)])))
        cal = calendar(2000)
        table, row = claim_files.claimants(self.cfg, cal, ref, f, self.claims, who, people)
        third = claim_files.outside(f)
        self.assertTrue((row[third] >= 0).all() and (row[~third] == -1).all())
        self.assertEqual(sorted(set(row[third])), list(range(len(table))))
        self.assertEqual(len(table), len(set(same[who[third]])))                # one row per person, not per claim
        on = pd.Series(f.claim_id.to_numpy()[third]).groupby(row[third]).nunique()
        self.assertEqual(int((on == 2).sum()), int((same != np.arange(n)).sum()))
        self.assertEqual(int(on.max()), 2)
        # born in the year the name was drawn for, and 16 or older at the first accident (2022 here)
        born = pd.to_datetime(table.date_of_birth)
        ident = same[who[third]]
        year = pd.Series(people.born.to_numpy()[ident]).groupby(row[third]).first()
        self.assertEqual(born.dt.year.tolist(), year.tolist())
        first_loss = pd.Series(self.claims.day.to_numpy()[f.claim_id.to_numpy()[third] - 1]).groupby(row[third]).min()
        age = validate.completed_age(cal.date(first_loss.to_numpy()), table.date_of_birth)
        self.assertGreaterEqual(age.min(), claim_files.CLAIMANT_MIN_AGE)
        self.assertEqual(table.claimant_id.tolist(), list(range(1, len(table) + 1)))


class InvestigationTest(unittest.TestCase):
    """claim_files.siu_files: who takes a referral, when its file closes and how it ends."""

    def files(self, emp, siu_day, peril="AF_MV", paid=(0.0,), closed=(True,), claim_close=None, valuation=1000, seed=1):
        """Referrals on siu_day of claims whose features (one per entry of paid and closed) opened ten days before the
        referral, paid what `paid` says five days after opening (before the referral) and closed, if `closed`, on
        the claim's close day (40 days after the referral, or claim_close)."""
        n = len(siu_day)
        claims = pd.DataFrame(dict(claim_id=np.arange(1, n + 1), siu_day=siu_day, peril=peril, day=np.array(siu_day) - 20,
                                   report_day=np.array(siu_day) - 10))
        k = len(paid)
        close = np.array(siu_day) + 40 if claim_close is None else np.array(claim_close)
        opened = np.repeat(np.array(siu_day) - 10, k)
        f = pd.DataFrame(dict(claim_id=np.repeat(np.arange(1, n + 1), k), cvg=np.tile(["COLL", "PD", "BI"][:k], n),
                              open_day=opened, paid_loss=np.tile(paid, n), closed=np.tile(closed, n),
                              close_day=np.where(np.tile(closed, n), np.repeat(close, k), NO_DAY),
                              reopen_day=NO_DAY, final_close_day=np.where(np.tile(closed, n), np.repeat(close, k), NO_DAY),
                              paid_day=np.where(np.tile(paid, n) > 0, opened + 5, NO_DAY)))
        is_open = np.full(n, not all(closed))
        return claim_files.siu_files(replace(C.Config(), seed=seed), calendar(valuation), emp, claims, f, is_open, close)

    def test_an_investigator_at_work_that_day_and_a_handover(self) -> None:
        # one investigator left on day 300; the other was hired on day 250 and is still there
        emp, _ = staff([(0, 3, "SIU Investigator", -900, 300), (1, 3, "SIU Investigator", 250, -1), (2, 0, "Claims Manager", -900, -1)])
        cal = calendar(3000)
        days = cal.next_business(np.r_[np.arange(100, 900, 4), np.repeat(np.arange(251, 263), 6)])
        s = self.files(emp, days, paid=(900.0,), valuation=3000)
        self.assertEqual(s.day.tolist(), sorted(days.tolist()))
        self.assertTrue((s.closed > s.day).all() and cal.is_business(s.closed.to_numpy()).all())
        self.assertTrue((s.outcome == "No Fraud Found").all())            # the claim paid on its only feature
        first, second = s.emp == 0, s.emp == 1
        self.assertTrue((first | second).all() and first.any() and second.any())
        self.assertTrue((s.closed[first] < 300).all())                    # held when it closed by someone still there
        last = int(cal.prev_business(299))                                # the first one's last working day
        self.assertTrue(((s.day[second] >= 250) | (s.closed[second] > last)).all())   # hired, or handed the file
        self.assertTrue((s.emp[(s.day < 250) & (s.closed <= last)] == 0).all())      # the only one at work then
        self.assertTrue((s.emp[s.closed > last] == 1).all())
        # the choice on the referral day knows neither when the file will close nor when its investigator will
        # leave: with both at work, the same draw picks the same one for a file closing tomorrow or in a year, and
        # a file the leaver took that is still open on their last working day passes to the other
        holder = lambda day, until, u: claim_files._siu_holder(cal, emp, day, until, u, np.full(3, 0.5), 10 ** 9)
        day = int(cal.next_business(255))
        soon, late = [holder(day, day + 3, u) for u in np.linspace(0, 0.99, 20)], [holder(day, 2000, u) for u in np.linspace(0, 0.99, 20)]
        self.assertEqual(set(soon), {0, 1})
        self.assertEqual(set(late), {1})
        self.assertEqual([h == 0 for h in soon], [u < 0.5 for u in np.linspace(0, 0.99, 20)])
        # the close date is the claim's, not the investigator's: no file is cut short when its holder leaves
        alone = self.files(staff([(0, 3, "SIU Investigator", -900, -1), (2, 0, "Claims Manager", -900, -1)])[0], days,
                           paid=(900.0,), valuation=3000)
        self.assertEqual(alone.closed.tolist(), s.closed.tolist())

    def test_the_manager_covers_an_empty_unit_and_open_files_have_no_outcome(self) -> None:
        emp, _ = staff([(0, 3, "SIU Investigator", -900, 200), (0, 3, "SIU Investigator", 400, -1), (2, 0, "Claims Manager", -900, -1)])
        cal = calendar(1000)
        days = cal.next_business(np.array([100, 150, 250, 300, 450, 600, 999]))
        s = self.files(emp, days, paid=(0.0, 0.0), closed=(True, True), claim_close=days + 5, peril="THEFT_TOTAL")
        by_day = s.set_index("day")
        self.assertEqual(by_day.emp.reindex(days).tolist(), [0, 0, 2, 2, 1, 1, 1])
        self.assertTrue((s.reason.isin(["Vehicle Theft", "Other Indicators"])).all())
        last = by_day.loc[days[-1]]
        self.assertEqual((last.closed, last.outcome), (NO_DAY, ""))       # referred days before the valuation date
        done = s[s.closed > NO_DAY]
        # a closed claim that paid nothing: denied, withdrawn, sent to the prosecutor or cleared; closed after the claim
        self.assertTrue(done.outcome.isin(list(claim_files.SIU_UNPAID_OUTCOME)).all())
        ended = done[done.outcome != "No Fraud Found"]
        self.assertTrue((ended.closed >= ended.day + 5).all())
        self.assertTrue((s.closed[s.emp == 0] < 200).all())

    def test_outcomes_follow_what_the_claim_paid(self) -> None:
        emp, _ = staff([(0, 3, "SIU Investigator", -900, -1), (2, 0, "Claims Manager", -900, -1)])
        days = calendar().next_business(np.arange(10, 800, 3))
        kinds = lambda **kw: set(self.files(emp, days, valuation=3000, **kw).outcome)
        self.assertEqual(kinds(paid=(500.0, 900.0), closed=(True, True)), {"No Fraud Found"})              # paid in full
        self.assertEqual(kinds(paid=(500.0, 0.0), closed=(True, True)), {"No Fraud Found", "Partial Denial"})
        # nothing paid and the claim still open: the file is cleared when the investigation has run its longest
        waits = self.files(emp, days, valuation=3000, paid=(0.0, 0.0), closed=(True, False))
        self.assertEqual(set(waits.outcome), {"No Fraud Found"})
        self.assertTrue(((waits.closed - waits.day) <= claim_files.SIU_MAX_DAYS + 10).all())     # (a business day)
        self.assertEqual(kinds(paid=(0.0, 0.0), closed=(True, True)), set(claim_files.SIU_UNPAID_OUTCOME))
        self.assertAlmostEqual(sum(claim_files.SIU_UNPAID_OUTCOME.values()), 1.0)
        self.assertEqual(set(self.files(emp, days, paid=(500.0, 100.0), closed=(True, True)).reason), {"Other Indicators"})
        injury = self.files(emp, days, paid=(500.0, 100.0, 50.0), closed=(True, True, True))
        self.assertEqual(set(injury.reason), {"Injury Claim", "Other Indicators"})     # a bodily injury feature was open

    def test_a_decision_stands_when_later_evidence_comes(self) -> None:
        # 100 referrals on day 100 of claims with a collision feature opened on day 90 and paid on day 95. Seen at the
        # valuation day 399, and again at day 700 with a bodily injury feature added to each claim, opened on day 400
        # and closed unpaid on day 600: the files closed by day 399 are decided alike, on the same days
        emp, _ = staff([(0, 3, "SIU Investigator", -900, 160), (1, 3, "SIU Investigator", 140, -1), (2, 0, "Claims Manager", -900, -1)])
        n = 100
        claims = pd.DataFrame(dict(claim_id=np.arange(1, n + 1), siu_day=100, peril="AF_MV", day=80, report_day=88))

        def seen(valuation, later):
            f = pd.DataFrame(dict(claim_id=np.arange(1, n + 1), cvg="COLL", open_day=90, close_day=np.arange(n) % 3 * 60 + 110,
                                  reopen_day=NO_DAY, final_close_day=np.arange(n) % 3 * 60 + 110, paid_day=95))
            if later:
                f = pd.concat([f, f.assign(cvg="BI", open_day=400, close_day=600, final_close_day=600, paid_day=NO_DAY)])
                f = f.sort_values("claim_id", kind="stable").reset_index(drop=True)
            return claim_files.siu_files(replace(C.Config(), seed=1), calendar(valuation), emp, claims, f, np.zeros(n, bool),
                                         np.full(n, 110))

        before, after = seen(399, False), seen(700, True)
        done = before.closed > NO_DAY
        self.assertGreater(int(done.sum()), 90)
        cols = ["claim", "emp", "closed", "outcome"]
        self.assertTrue(before.loc[done, cols].reset_index(drop=True).equals(after.loc[done, cols].reset_index(drop=True)))
        self.assertTrue((before.closed[done] < 400).all())
        self.assertTrue((before.outcome[done] == "No Fraud Found").all())       # nothing stood closed unpaid by then
        # (the first investigator leaves on day 160: a file of theirs due later is handed over on their last working
        # day to the second, hired on day 140, and closes when it would have)
        self.assertTrue((before.closed[before.emp == 0] < 160).all())
        self.assertTrue((before.closed[before.emp == 1] >= 159).all() and (before.emp == 1).any())

    def test_a_file_open_at_a_cutoff_never_closes_before_it(self) -> None:
        # the audit's fixture A: a claim referred well before V1, unpaid and open at V1, whose first loss payment comes
        # on the next business day after V1. Seen at V1 the file is open; seen later it closes on or after the payment
        emp, _ = staff([(0, 3, "SIU Investigator", -900, -1), (2, 0, "Claims Manager", -900, -1)])
        v1 = 1460
        pay = int(calendar(v1 + 400).next_business(v1 + 1))
        claims = pd.DataFrame(dict(claim_id=[1], siu_day=[v1 - 60], peril="AF_MV", day=[v1 - 71], report_day=[v1 - 70]))
        f = pd.DataFrame(dict(claim_id=[1], cvg="BI", open_day=[v1 - 70], close_day=[pay + 5], reopen_day=NO_DAY,
                              final_close_day=[pay + 5], paid_day=[pay]))
        at = lambda v: claim_files.siu_files(replace(C.Config(), seed=1), calendar(v), emp, claims, f, np.array([True]),
                                             np.array([pay + 5]))
        first, later = at(v1), at(v1 + 400)
        self.assertEqual((first.closed.iloc[0], first.outcome.iloc[0]), (NO_DAY, ""))
        self.assertGreaterEqual(later.closed.iloc[0], pay)
        self.assertEqual(later.outcome.iloc[0], "No Fraud Found")

    def test_a_file_closes_with_its_claim(self) -> None:
        # a claim paid and closed before the investigation's end: the file follows within days, not at the end
        emp, _ = staff([(0, 3, "SIU Investigator", -900, -1), (2, 0, "Claims Manager", -900, -1)])
        days = calendar().next_business(np.arange(10, 800, 3))
        s = self.files(emp, days, valuation=3000, paid=(900.0,), closed=(True,), claim_close=days + 3)
        self.assertTrue(((s.closed >= s.day + 3) & (s.closed <= s.day + 3 + claim_files.SIU_CLOSE_AFTER_CLAIM_DAYS[1] + 10)).all())
        self.assertEqual(set(s.outcome), {"No Fraud Found"})

    def test_a_partial_denial_rests_on_a_feature_closed_unpaid_by_then(self) -> None:
        emp, _ = staff([(0, 3, "SIU Investigator", -900, -1), (2, 0, "Claims Manager", -900, -1)])
        days = calendar().next_business(np.arange(10, 800, 3))
        n = len(days)
        claims = pd.DataFrame(dict(claim_id=np.arange(1, n + 1), siu_day=days, peril="AF_MV", day=days - 20, report_day=days - 10))
        # a paid collision feature, and a property damage feature closed unpaid 30 days after the referral
        f = pd.DataFrame(dict(claim_id=np.repeat(np.arange(1, n + 1), 2), cvg=np.tile(["COLL", "PD"], n),
                              open_day=np.repeat(days - 10, 2), close_day=np.repeat(days + 30, 2), reopen_day=NO_DAY,
                              final_close_day=np.repeat(days + 30, 2), paid_day=np.tile([NO_DAY, NO_DAY], n)))
        f.loc[f.cvg == "COLL", "paid_day"] = days - 5
        s = claim_files.siu_files(replace(C.Config(), seed=2), calendar(3000), emp, claims, f, np.zeros(n, bool), days + 30)
        partial = s[s.outcome == "Partial Denial"]
        self.assertGreater(len(partial), 5)
        self.assertTrue((partial.closed >= partial.day + 30).all())             # only once the feature stood closed unpaid
        self.assertTrue((s.outcome[s.closed < s.day + 30] == "No Fraud Found").all())

    def test_no_referrals(self) -> None:
        emp, _ = staff([(0, 3, "SIU Investigator", -900, -1), (2, 0, "Claims Manager", -900, -1)])
        self.assertEqual(len(self.files(emp, [NO_DAY, NO_DAY])), 0)


class ClaimFilesDataTest(unittest.TestCase):
    """A generated book's claim files pass the validator's checks, and each check fails when a record is made wrong."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.TemporaryDirectory()
        cls.summary = generate(replace(C.Config(), n_policies=2500, seed=17, out_dir=Path(cls.tmp.name)))
        cls.t = validate.rebuild(validate.load(Path(cls.tmp.name)), cls.summary["start"], cls.summary["valuation"])

    @classmethod
    def tearDownClass(cls) -> None:
        cls.tmp.cleanup()

    def failed(self, **changed) -> list[str]:
        rep, out = validate.Report(), io.StringIO()
        with contextlib.redirect_stdout(out):
            validate.integrity_claim_files(rep, {**self.t, **changed}, np.datetime64(self.summary["valuation"]))
        return [line.split("] ", 1)[1].split(":")[0] for line in out.getvalue().splitlines() if "[FAIL]" in line]

    def test_checks_pass(self) -> None:
        self.assertEqual(self.failed(), [])

    def test_tables_have_their_keys_and_nothing_after_the_valuation_date(self) -> None:
        t, V = self.t, self.summary["valuation"]
        for name, key in (("claim_assignment", "assignment_id"), ("claim_status_history", "status_id"),
                          ("siu_referral", "siu_referral_id"), ("claimant", "claimant_id")):
            self.assertIn(name, self.summary["rows"])
            self.assertTrue(t[name][key].is_unique and t[name][key].is_monotonic_increasing, name)
            self.assertGreater(t[name][key].min(), 1_000, name)             # a system counter, not a row number
        for name, cols in (("claim_assignment", ["assigned_date", "end_date"]), ("claim_status_history", ["status_date"]),
                           ("siu_referral", ["referral_date", "closed_date"])):
            for col in cols:
                self.assertFalse((t[name][col].dropna() > V).any(), f"{name}.{col}")
        self.assertTrue(t["claim_assignment"]["assigned_date"].is_monotonic_increasing)
        self.assertTrue(t["claim_status_history"]["status_date"].is_monotonic_increasing)
        self.assertGreater((t["claim_assignment"]["reason"] != "New Claim").sum(), 0)
        self.assertGreater((t["claim_status_history"]["status"] == "Reopened").sum(), 0)
        feat = t["claim_feature"]
        self.assertEqual(list(feat.columns[feat.columns.get_loc("injury_type"):][:3]), ["injury_type", "diagnosis_code", "body_part"])

    def test_checks_catch_a_corrupted_record(self) -> None:
        t = self.t
        asg, hist, siu, feat, people, clm = (t[n] for n in ("claim_assignment", "claim_status_history", "siu_referral",
                                                           "claim_feature", "claimant", "claim"))
        chain = ("each claim's assignments run without a gap from its report date to its close date (the last still "
                 "running on an open claim), none dated after the valuation date")
        adjuster = "the last assignment of each claim is the claim's adjuster"
        employed = "everyone was employed over the whole of each assignment, at the claim's office (or as claims manager)"
        approvals = ("the assignment in force on a payment's date is the handler the approval went by (they approve what is "
                     "within their authority, and someone above them the rest)")
        status = ("each feature's status history is its open date, its closes and its reopening in order, ends in its "
                  "status, and holds nothing after the valuation date; files are closed and reopened on business days")
        outcome = ("an investigation's outcome agrees with what the claim showed on the day its file closed (a denial, a "
                   "withdrawal or a referral to the prosecutor only on a claim then standing closed with no loss paid, a "
                   "partial denial only where a feature then stood closed unpaid beside one that had paid)")
        diagnosis = ("injury and medical payments features, and only they, carry an ICD-10-CM diagnosis, a listed code of the "
                     "person's injury type (the most severe, where their features differ), the same on each of the person's "
                     "features on the claim, with a body part in the code's body region")
        names = ("a payment to a claimant, alone or jointly with their attorney, is made out in the claimant's name (their "
                 "estate's, for someone killed) and, jointly, the law firm's")
        firms = ("a feature names a law firm exactly when its claimant is represented, a plaintiff firm, the one on the "
                 "feature's joint payments, and one firm for a person on a claim")

        # a reassigned claim whose first handler is recorded as leaving the file a day early; one missing its last handler
        moved = asg[asg["reason"] != "New Claim"]["claim_id"].iloc[0]
        i = asg.index[(asg["claim_id"] == moved)][0]
        day_before = (pd.Timestamp(asg.loc[i, "end_date"]) - pd.Timedelta(days=1)).strftime("%Y-%m-%d")
        self.assertEqual(self.failed(claim_assignment=asg.assign(end_date=asg["end_date"].where(asg.index != i, day_before))), [chain])
        last = asg.index[(asg["claim_id"] == moved)][-1]
        self.assertIn(adjuster, self.failed(claim_assignment=asg.drop(index=last)))
        # the claim's file given to someone who left the company years before it was reported; and to another adjuster
        emp = t["employee"]
        gone = emp[emp["termination_date"].notna()].sort_values("termination_date").iloc[0]
        late = asg.index[asg["assigned_date"] > gone["termination_date"]][0]
        handed = asg["employee_id"].where(asg.index != late, gone["employee_id"])
        self.assertIn(employed, self.failed(claim_assignment=asg.assign(employee_id=handed)))
        paid = t["claim_payment"].merge(clm[["claim_id", "adjuster_id", "close_date"]], on="claim_id")
        paid = paid[(paid["approved_by_employee_id"] == paid["adjuster_id"]) & ~(paid["payment_date"] > paid["close_date"])]
        one = asg[asg["claim_id"].isin(paid["claim_id"]) & ~asg["claim_id"].isin(asg.loc[asg["reason"] != "New Claim", "claim_id"])].index[0]
        other = emp[emp["job_title"].str.contains("Adjuster") & (emp["employee_id"] != asg.loc[one, "employee_id"])] \
            .sort_values("payment_authority")["employee_id"].iloc[-1]           # (whose authority covers the payment too)
        self.assertIn(approvals, self.failed(claim_assignment=asg.assign(employee_id=asg["employee_id"].where(asg.index != one, other))))

        # a closed feature whose close is missing from its history; a status dated after the valuation date
        closed = hist.index[hist["status"] == "Closed"][0]
        self.assertIn(status, self.failed(claim_status_history=hist.drop(index=closed)))
        self.assertIn(status, self.failed(claim_status_history=hist.assign(
            status_date=hist["status_date"].where(hist.index != hist.index[-1], "2099-01-05"))))

        # an investigation recorded as a denial on a claim that had paid a loss by the day the file closed; a file
        # without its claim's referral date
        pay = t["claim_payment"]
        first = pay[(pay["payment_type"] == "Loss") & (pay["amount"] > 0)].groupby("claim_id")["payment_date"].min()
        did_pay = siu[siu["outcome"].notna() & (first.reindex(siu["claim_id"]).fillna("9999").to_numpy() <= siu["closed_date"].fillna("").to_numpy())].index[0]
        self.assertEqual(self.failed(siu_referral=siu.assign(outcome=siu["outcome"].where(siu.index != did_pay, "Claim Denied"))), [outcome])
        self.assertEqual(self.failed(siu_referral=siu.iloc[1:]),
                         ["every claim with a referral date has one special investigations file, opened on that date"])
        adj = emp.loc[emp["job_title"].str.contains("Adjuster") & emp["termination_date"].isna(), "employee_id"].iloc[0]
        self.assertEqual(self.failed(siu_referral=siu.assign(investigator_employee_id=adj)),
                         ["each file's investigator is an SIU investigator at work on the referral day and the next business day, "
                          "or one it was handed to when its investigator left; the claims manager takes a file only while both "
                          "SIU desks are vacant"])

        # a soft-tissue injury coded as a broken clavicle; a neck sprain put down as a knee
        soft = feat.index[feat["injury_type"] == "Soft Tissue"][0]
        self.assertEqual(self.failed(claim_feature=feat.assign(diagnosis_code=feat["diagnosis_code"].where(feat.index != soft, "S42.001A"),
                                                              body_part=feat["body_part"].where(feat.index != soft, "Shoulder"))), [diagnosis])
        neck = feat.index[feat["diagnosis_code"] == "S13.4XXA"][0]
        self.assertEqual(self.failed(claim_feature=feat.assign(body_part=feat["body_part"].where(feat.index != neck, "Knee"))), [diagnosis])

        # a claimant renamed after their check was written; a represented feature naming another firm than its joint payments
        pay = t["claim_payment"]
        payee = pay.loc[pay["payee_type"] == "Claimant", "claim_feature_id"].iloc[0]
        who = feat.loc[feat["claim_feature_id"] == payee, "claimant_id"].iloc[0]
        self.assertEqual(self.failed(claimant=people.assign(last_name=people["last_name"].where(people["claimant_id"] != who, "Renamed"))), [names])
        joint = pay.loc[pay["payee_type"] == "Claimant and Attorney", "claim_feature_id"].iloc[0]
        vend = t["vendor"]
        firm = feat.loc[feat["claim_feature_id"] == joint, "attorney_vendor_id"].iloc[0]
        wrong = vend.loc[(vend["vendor_type"] == "Plaintiff Law Firm") & (vend["vendor_id"] != firm), "vendor_id"].iloc[0]
        self.assertEqual(self.failed(claim_feature=feat.assign(
            attorney_vendor_id=feat["attorney_vendor_id"].where(feat["claim_feature_id"] != joint, wrong))), [firms])

        # a repeat claimant whose second accident is moved to a week after the first
        on = feat.dropna(subset=["claimant_id"]).drop_duplicates(["claimant_id", "claim_id"]).merge(clm[["claim_id", "loss_date"]], on="claim_id")
        twice = on[on.duplicated("claimant_id", keep=False)].sort_values(["claimant_id", "loss_date"])
        soon = (pd.Timestamp(twice["loss_date"].iloc[0]) + pd.Timedelta(days=7)).strftime("%Y-%m-%d")
        moved_up = clm.assign(loss_date=clm["loss_date"].where(clm["claim_id"] != twice["claim_id"].iloc[1], soon))
        self.assertIn("a claimant on more than one claim claims against different policies in accidents at least six months "
                      "apart, on no more than two claims, and is never someone killed in the earlier one", self.failed(claim=moved_up))

    def test_repeat_claimants_carry_one_identity(self) -> None:
        """A claimant on two claims is one row of `claimant`, named alike on both claims' payments."""
        feat, pay, people = self.t["claim_feature"], self.t["claim_payment"], self.t["claimant"]
        on = feat.dropna(subset=["claimant_id"]).groupby("claimant_id")["claim_id"].nunique()
        twice = on[on > 1].index
        self.assertGreater(len(twice), 0)
        self.assertLess(len(twice) / len(on), 3 * claim_files.REPEAT_CLAIMANT_P)
        named = pay[pay["payee_type"] == "Claimant"].merge(feat[["claim_feature_id", "claimant_id"]], on="claim_feature_id")
        named = named[named["claimant_id"].isin(twice)]
        printed = named["payee_name"].str.removeprefix("Estate of ")
        self.assertTrue((printed.groupby(named["claimant_id"]).nunique() == 1).all())
        self.assertEqual(people["claimant_id"].nunique(), len(on))


if __name__ == "__main__":
    unittest.main()
