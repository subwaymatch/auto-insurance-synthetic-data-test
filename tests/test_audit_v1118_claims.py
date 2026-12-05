"""The claims-operations fixes of the audit of v1.1.18: a claim is routed to an office on what is known on its report
day and its file is transferred when an injury feature opens or the car is found a total loss (C2); a settlement paid
to a lender and the owner the same day is approved as one amount (C4); a roadside call reported more than a day after
it was made is the insured's own tow, reimbursed to them (C6). (The generated book's claim files: test_claim_files.py.)

Run with:  python -m unittest discover -s tests"""
from __future__ import annotations

import contextlib
import io
import sys
import unittest
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import validate  # noqa: E402
from autoins import claim_files, payments  # noqa: E402
from autoins.claims import NO_DAY  # noqa: E402
from autoins.refdata import Calendar  # noqa: E402

CAL = Calendar(start=np.datetime64("2022-01-01"), valuation_day=1000, horizon=1001)
NEVER = np.iinfo(np.int64).max // 4


def staff(rows) -> tuple[pd.DataFrame, pd.DataFrame]:
    """(employees, desks) from rows of (desk, office, title, start, end)."""
    emp = pd.DataFrame(rows, columns=["desk", "office", "title", "start", "end"])
    emp["emp"] = np.arange(len(emp))
    emp["authority"] = emp.title.map(payments.AUTHORITY)
    return emp, emp[["desk", "office", "title"]].drop_duplicates("desk").reset_index(drop=True)


class RoutingTest(unittest.TestCase):
    """payments.routing: the office on the report day reads only what is known that day; a later injury feature or a car
    found a total loss moves the file that day (the next business day, when it is not one), and nothing after the
    claim's last day moves it."""

    def setUp(self) -> None:
        r = int(CAL.next_business(10))                                  # every claim is reported on this business day
        self.r = r
        weekend = next(d for d in range(r + 30, r + 40) if not CAL.is_business(d))
        self.weekend = weekend
        # claim: (peril, catastrophe, city); its features: (claim, coverage, opened, total loss, valued)
        claims = [("AF_MV", -1, True), ("NAF", -1, False), ("HAIL_CAT", 0, False), ("AF_SV", -1, False),
                  ("THEFT_TOTAL", -1, False), ("AF_MV", -1, False), ("AF_MV", -1, False), ("GLASS", -1, True),
                  ("AF_MV", -1, False)]
        feats = [(1, "PD", r, False, NEVER), (1, "COLL", r, False, NEVER), (1, "BI", r + 100, False, NEVER),
                 (2, "PD", r, False, NEVER), (2, "BI", r, False, NEVER),
                 (3, "COMP", r, False, NEVER), (3, "BI", r + 60, False, NEVER),
                 (4, "COLL", r, True, r + 20), (4, "BI", r + 40, False, NEVER),
                 (5, "COMP", r, True, r + 35),
                 (6, "COLL", r, True, int(CAL._offset(r, 5))),
                 (7, "PD", r, False, NEVER), (7, "BI", r + 50, False, NEVER),
                 (8, "COMP", r, False, NEVER),
                 (9, "PD", r, False, NEVER), (9, "BI", weekend, False, NEVER)]
        self.claims = pd.DataFrame(claims, columns=["peril", "cat", "city"]).assign(report_day=r)
        self.feats = pd.DataFrame(feats, columns=["claim_id", "cvg", "open_day", "total", "value_day"])
        last = np.full(len(claims), 900)
        last[6] = r + 30                                                 # claim 7 closed before its injury feature opened
        self.route = payments.routing(CAL, self.claims, self.feats, self.claims.city.to_numpy(), last)

    def moves(self, claim: int) -> list:
        mv = self.route["moves"]
        return [tuple(x) for x in mv[mv.claim == claim - 1][["day", "office"]].itertuples(index=False)]

    def test_the_report_day_reads_only_what_is_known_then(self) -> None:
        first = self.route["first"].tolist()
        # a crash garaged in Chicago with no injury yet; an injury open at the report; a catastrophe; a crash whose car is
        # not yet found a total loss; a theft; a total loss not yet valued; glass
        self.assertEqual(first, [1, 3, 6, 2, 5, 2, 2, 4, 2])

    def test_a_later_injury_or_total_loss_moves_the_file_that_day(self) -> None:
        r = self.r
        self.assertEqual(self.moves(1), [(r + 100, 3)])                  # the bodily injury feature opened
        self.assertEqual(self.moves(4), [(r + 20, 5), (int(CAL.next_business(r + 40)), 3)])   # a total loss, then an injury
        self.assertEqual(self.moves(6), [(int(CAL._offset(r, 5)), 5)])  # valued
        self.assertEqual(self.moves(9), [(int(CAL.next_business(self.weekend)), 3)])   # (on the next business day)
        for k in (2, 3, 5, 7, 8):                                     # nothing to move: already there, a catastrophe,
            self.assertEqual(self.moves(k), [], k)                       # or after the claim's last day
        self.assertEqual(self.route["final"].tolist(), [3, 3, 6, 3, 5, 5, 2, 4, 3])
        # the home office (staffing) is the final one once everything known at the valuation date is known
        self.assertEqual(self.route["home"].tolist(), [3, 3, 6, 3, 5, 5, 3, 4, 3])

    def test_the_total_loss_is_found_when_the_car_is_valued(self) -> None:
        # (the audit of a43648e: a car valued on the tenth business day after its feature opened stays with its field
        # office through the ninth, whatever is paid or reserved before; a gap claim, set up once the car is valued,
        # moves it no sooner; a car valued after the claim's last day never moves it)
        r = self.r
        day = lambda k: int(CAL._offset(r, k))
        claims = pd.DataFrame(dict(peril=["AF_MV"] * 4, cat=-1, report_day=r))
        feats = pd.DataFrame(dict(claim_id=[1, 2, 3, 3, 4], cvg=["COLL", "COMP", "COLL", "GAP", "COLL"],
                                  open_day=[r, r, r, day(4), r], total=[True, True, True, False, True],
                                  value_day=[day(10), day(3), day(4), NEVER, day(8)]))
        last = np.array([900, 900, 900, day(7)])
        route = payments.routing(CAL, claims, feats, np.array([True, False, False, False]), last)
        days = route["moves"].set_index("claim")[["day", "office"]].apply(tuple, axis=1).to_dict()
        self.assertEqual(days, {0: (day(10), 5), 1: (day(3), 5), 2: (day(4), 5)})
        self.assertEqual(route["first"].tolist(), [1, 2, 2, 2])
        self.assertEqual(route["final"].tolist(), [5, 5, 5, 2])


class TransferHistoryTest(unittest.TestCase):
    """claim_files.assignments with transfers: the file follows its first desk until the transfer, then the new desk,
    and a transfer is its own row (TRANSFERRED) whoever then works the new desk's files."""

    def setUp(self) -> None:
        # office 2: an adjuster (desk 0) and a supervisor (desk 1); office 3: an adjuster who leaves on day 150 (desk 2,
        # filled again on day 170) and a supervisor (desk 3); the claims manager (desk 4)
        self.emp, self.desks = staff([(0, 2, "Claims Adjuster", -500, -1), (1, 2, "Claims Supervisor", -500, -1),
                                      (2, 3, "Claims Adjuster", -500, 150), (2, 3, "Claims Adjuster", 170, -1),
                                      (3, 3, "Claims Supervisor", -500, -1), (4, 0, "Claims Manager", -900, -1)])
        self.roster = payments.Roster(self.emp, self.desks)
        # emp: 0 the office 2 adjuster, 1 its supervisor, 2 and 3 the office 3 adjusters, 4 its supervisor, 5 the manager

    def test_a_transferred_file_follows_its_new_desk(self) -> None:
        moves = pd.DataFrame(dict(claim=[0, 1, 3], day=[120, 160, 100], desk=[2, 2, 2], office=[3, 3, 3]))
        a = claim_files.assignments(CAL, self.roster, np.zeros(4, dtype=int), np.full(4, 2), np.array([50, 155, 60, 90]),
                                    np.array([200, 1001, 80, 100]), moves)
        rows = lambda k: [tuple(x) for x in a[a.claim == k][["emp", "start", "end", "reason"]].itertuples(index=False)]
        T = claim_files.TRANSFERRED
        self.assertEqual(rows(0), [(0, 50, 120, "New Claim"), (2, 120, 150, T), (4, 150, 170, "Desk Vacant"),
                                   (3, 170, 200, "Desk Filled")])
        # transferred to a desk standing empty: the office supervisor takes the file until an adjuster is hired
        self.assertEqual(rows(1), [(0, 155, 160, "New Claim"), (4, 160, 170, T), (3, 170, NO_DAY, "Desk Filled")])
        self.assertEqual(rows(2), [(0, 60, 80, "New Claim")])
        self.assertEqual(rows(3), [(0, 90, 100, "New Claim"), (2, 100, 100, T)])      # moved the day it closed
        self.assertTrue(a.start.is_monotonic_increasing)
        # without transfers, the history is the one desk's
        b = claim_files.assignments(CAL, self.roster, np.zeros(1, dtype=int), np.full(1, 2), np.array([50]), np.array([200]))
        self.assertEqual(b.reason.tolist(), ["New Claim"])


class SettlementApprovalTest(unittest.TestCase):
    """payments.approvals: whoever works the desk that day approves what is within their authority; a feature's loss
    payments of one day are one approval, so a settlement split between the lender and the owner is approved on its
    total (C4)."""

    def setUp(self) -> None:
        emp, desks = staff([(0, 2, "Claims Adjuster", -500, -1), (1, 2, "Claims Supervisor", -500, -1),
                            (2, 3, "Claims Adjuster", -500, -1), (3, 3, "Claims Supervisor", -500, -1),
                            (4, 0, "Claims Manager", -900, -1)])
        self.roster = payments.Roster(emp, desks)
        # one claim, at office 2's desk from day 10 and transferred to office 3's on day 50
        self.legs = payments.file_legs(dict(first=np.array([2]), moves=pd.DataFrame(dict(claim=[0], day=[50], office=[3]))),
                                       np.array([10]), np.array([0]), np.array([2]))

    def test_one_settlement_one_approval(self) -> None:
        p = pd.DataFrame([(100, 20, "Loss", "Partial Payment", 7_000.0),       # the lender's payoff
                          (100, 20, "Loss", "Final Payment", 5_000.0),         # and the owner's balance: $12,000 in all
                          (100, 20, "Loss", "Void", -3_000.0),                 # (a void moves a check: on its own)
                          (100, 20, "Expense", "A&O Expense", 800.0),
                          (101, 30, "Loss", "Final Payment", 9_000.0),
                          (102, 60, "Loss", "Final Payment", 4_000.0),         # after the transfer: office 3's adjuster
                          (103, 60, "Loss", "Partial Payment", 60_000.0),
                          (103, 60, "Loss", "Final Payment", 20_000.0)],       # $80,000: the manager's
                         columns=["feature", "day", "kind", "txn", "amount"])
        who = payments.approvals(self.roster, self.legs, np.zeros(len(p), dtype=int), p.feature, p.kind, p.txn, p.day, p.amount)
        self.assertEqual(who.tolist(), [1, 1, 0, 0, 0, 2, 4, 4])
        # leg by leg, each check alone was within the adjuster's authority
        alone = self.roster.approver(np.zeros(2, dtype=int), np.full(2, 2), np.full(2, 20), p.amount[:2])
        self.assertEqual(alone.tolist(), [0, 0])


class RoadsideTest(unittest.TestCase):
    """payments.own_tow_reimbursed: a roadside call on file by the end of its dispatch window was dispatched; one first
    reported later was the insured's own tow (C6). The window is counted in business days: a notice made the day of
    the call or the next, as claims' intake takes it (a weekend's or a holiday's by the second business day after)."""

    def test_late_calls_are_the_insureds_own_tows(self) -> None:
        day = lambda s: int((np.datetime64(s) - np.datetime64("2022-01-01")).astype(int))
        calls = [("2022-02-01", "2022-02-02", False),      # a Tuesday call on file Wednesday
                 ("2022-02-01", "2022-02-03", True),       # ... or only on Thursday
                 ("2022-02-03", "2022-02-04", False),      # a Thursday call on file Friday
                 ("2022-02-03", "2022-02-07", True),       # ... or only on Monday: notified on Saturday at the earliest
                 ("2022-02-04", "2022-02-07", False),      # a Friday, Saturday or Sunday call on file Monday or Tuesday
                 ("2022-02-04", "2022-02-08", False),
                 ("2022-02-04", "2022-02-09", True),
                 ("2022-02-05", "2022-02-07", False),
                 ("2022-02-05", "2022-02-08", False),
                 ("2022-02-06", "2022-02-08", False),
                 ("2022-02-19", "2022-02-23", False),      # a Saturday call before Presidents' Day, on file Wednesday
                 ("2022-02-01", "2022-10-28", True)]       # months later
        call, report, late = zip(*calls)
        got = payments.own_tow_reimbursed(CAL, ["TOW"] * len(calls), ["ROADSIDE"] * len(calls), [day(d) for d in call],
                                          [day(d) for d in report])
        self.assertEqual(got.tolist(), list(late))
        self.assertTrue(CAL.is_business(day("2022-02-22")) and not CAL.is_business(day("2022-02-21")))
        # a tow after a crash is not a roadside call
        self.assertFalse(payments.own_tow_reimbursed(CAL, ["TOW"], ["AF_MV"], [day("2022-02-01")], [day("2022-10-28")])[0])


class ValidatorTest(unittest.TestCase):
    """validate.integrity_audit_v1118_claims passes a consistent record and fails each finding's pattern."""

    def setUp(self) -> None:
        nan = np.nan
        self.t = {
            "employee": pd.DataFrame(
                [(1, "Claims Adjuster", 2, 10_000), (2, "Claims Supervisor", 2, 75_000), (3, "Claims Adjuster", 3, 10_000),
                 (4, "Claims Supervisor", 3, 75_000), (5, "Claims Manager", nan, 1_000_000),
                 (6, "Senior Claims Adjuster", 5, 25_000), (7, "Claims Supervisor", 5, 75_000), (8, "Claims Adjuster", 4, 2_500)],
                columns=["employee_id", "job_title", "claim_office_id", "payment_authority"]),
            "location": pd.DataFrame(dict(location_id=[1], region=["Cook County"])),
            "exposure": pd.DataFrame(dict(exposure_id=[1], location_id=[1])),
            "vendor": pd.DataFrame(dict(vendor_id=[1, 2], vendor_type=["Towing Company", "Lienholder"])),
            # a crash whose bodily injury feature opened ten weeks after the report; a total loss settled to the lender
            # and the owner; a roadside call reported eleven days after it was made, one the same day, and one made on a
            # Saturday and taken on the Tuesday, the second business day after it (Monday, June 19, being a holiday)
            "claim": pd.DataFrame(
                [(101, "AF_MV", "2023-03-01", "2023-03-01", "2023-09-29", 3), (102, "AF_SV", "2023-04-03", "2023-04-03", "2023-05-03", 5),
                 (103, "ROADSIDE", "2023-06-09", "2023-06-20", "2023-06-23", 4),
                 (104, "ROADSIDE", "2023-06-12", "2023-06-12", "2023-06-15", 4),
                 (105, "ROADSIDE", "2023-06-17", "2023-06-20", "2023-06-23", 4)],
                columns=["claim_id", "cause_of_loss", "loss_date", "report_date", "close_date", "claim_office_id"]).assign(
                catastrophe_id=nan, exposure_id=1),
            "claim_feature": pd.DataFrame(
                [(1001, 101, "PD", "2023-03-01", "N"), (1002, 101, "BI", "2023-05-10", "N"), (1003, 102, "COLL", "2023-04-03", "Y"),
                 (1004, 103, "TOW", "2023-06-20", "N"), (1005, 104, "TOW", "2023-06-12", "N"), (1006, 105, "TOW", "2023-06-20", "N")],
                columns=["claim_feature_id", "claim_id", "coverage_code", "open_date", "total_loss"]).assign(
                total_loss_date=[nan, nan, "2023-04-06", nan, nan, nan]),          # (the car valued three business days in)
            "claim_payment": pd.DataFrame(
                [(1, 1001, 101, "2023-03-15", "Loss", "Final Payment", 3_000.0, "Claimant", nan, 1),
                 (2, 1003, 102, "2023-05-01", "Loss", "Partial Payment", 19_230.0, "Lienholder", 2, 7),
                 (3, 1003, 102, "2023-05-01", "Loss", "Final Payment", 11_126.09, "Insured", nan, 7),
                 (4, 1004, 103, "2023-06-22", "Loss", "Final Payment", 80.0, "Insured", nan, 8),
                 (5, 1005, 104, "2023-06-14", "Loss", "Final Payment", 95.0, "Vendor", 1, 8),
                 (6, 1002, 101, "2023-09-29", "Loss", "Final Payment", 5_000.0, "Claimant", nan, 3),
                 (7, 1006, 105, "2023-06-22", "Loss", "Final Payment", 90.0, "Vendor", 1, 8)],
                columns=["payment_id", "claim_feature_id", "claim_id", "payment_date", "payment_type", "transaction_type",
                         "amount", "payee_type", "vendor_id", "approved_by_employee_id"]),
            "claim_assignment": pd.DataFrame(
                [(1, 101, 1, "2023-03-01", "2023-05-10", "New Claim"), (2, 102, 1, "2023-04-03", "2023-04-06", "New Claim"),
                 (3, 102, 6, "2023-04-06", "2023-05-03", "Transferred"), (4, 101, 3, "2023-05-10", "2023-09-29", "Transferred"),
                 (5, 104, 8, "2023-06-12", "2023-06-15", "New Claim"), (6, 103, 8, "2023-06-20", "2023-06-23", "New Claim"),
                 (7, 105, 8, "2023-06-20", "2023-06-23", "New Claim")],
                columns=["assignment_id", "claim_id", "employee_id", "assigned_date", "end_date", "reason"]),
        }

    def failed(self, **changed) -> list[str]:
        """The labels of the checks that fail."""
        labels = []

        class Recording(validate.Report):
            def check(self, label: str, ok: bool, detail: str = "", statistical: bool = False) -> None:
                labels.extend([] if ok else [label])
                super().check(label, ok, detail, statistical)

        with contextlib.redirect_stdout(io.StringIO()):
            validate.integrity_audit_v1118_claims(Recording(), {**self.t, **changed}, np.datetime64("2026-12-31"))
        return labels

    def test_a_consistent_record_passes(self) -> None:
        self.assertEqual(self.failed(), [])

    def test_the_injury_unit_from_the_report_day_fails(self) -> None:
        """C2: the crash held by the Casualty and Injury Unit from its report, ten weeks before any injury was claimed."""
        a = self.t["claim_assignment"]
        early = pd.concat([a[a.claim_id != 101], pd.DataFrame([(1, 101, 3, "2023-03-01", "2023-09-29", "New Claim")], columns=a.columns)])
        failed = self.failed(claim_assignment=early)
        self.assertIn("no one in the Casualty and Injury Unit holds a claim before its first bodily injury or uninsured "
                      "motorist feature opened (so on any day, the unit holds only claims with an injury feature already "
                      "open)", failed)
        self.assertEqual(len(failed), 3)                                 # (routed on the report day, and not transferred)

    def test_a_settlement_split_under_the_authority_fails(self) -> None:
        """C4: the lender's $19,230 and the owner's $11,126.09 each within a senior adjuster's $25,000, together over it."""
        pay = self.t["claim_payment"]
        name = ("a feature's loss payments of one day (a settlement paid to the lender and the owner) are approved by one "
                "person, whose payment authority covers their total")
        self.assertEqual(self.failed(claim_payment=pay.assign(approved_by_employee_id=pay.approved_by_employee_id.replace(7, 6))), [name])
        two = pay.assign(approved_by_employee_id=np.where(pay.payment_id == 3, 5, pay.approved_by_employee_id))
        self.assertEqual(self.failed(claim_payment=two), [name])
        self.assertEqual(validate.settlement_amounts(pay)[1:3].round(2).tolist(), [30_356.09, 30_356.09])

    def test_a_late_roadside_call_paid_to_a_tow_company_fails(self) -> None:
        """C6: the call reported eleven days later paid to the towing company, as if it had been dispatched; and a call
        paid to the towing company although its report the Tuesday after was late for a Thursday call."""
        name = ("a roadside call first reported after its dispatch window (the day after the call, or the second business "
                "day after the call when it or the next day falls on a weekend or a holiday) was not dispatched by the "
                "company: it is reimbursed to the insured, never paid to a towing company")
        pay = self.t["claim_payment"]
        towed = pay.assign(payee_type=np.where(pay.payment_id == 4, "Vendor", pay.payee_type),
                           vendor_id=np.where(pay.payment_id == 4, 1, pay.vendor_id))
        self.assertEqual(self.failed(claim_payment=towed), [name])
        c = self.t["claim"]
        self.assertEqual(self.failed(claim=c.assign(loss_date=np.where(c.claim_id == 105, "2023-06-15", c.loss_date))), [name])


if __name__ == "__main__":
    unittest.main()
