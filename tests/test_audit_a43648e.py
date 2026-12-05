"""The fixes of the audit of a43648e: billing's draws are keyed to the bill, payment or refund they are for, so a later
endorsement or cancellation leaves every earlier receipt, fee and notice as it was (finding 1); a car is found a total
loss, and the claim moved to the Total Loss and Theft Unit, on the day the company values it (finding 2; the routing
fixture is in test_audit_v1118_claims.py); and an underinsured motorist claim is reserved within the policy's own limits
until the at-fault driver's insurer tenders, the tender drawn once for the accident before the reserves are (finding 3).

Run with:  python -m unittest discover -s tests"""
from __future__ import annotations

import contextlib
import io
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import validate  # noqa: E402
from autoins import billing, claims, refdata  # noqa: E402
from autoins import config as C  # noqa: E402
from autoins.pipeline import generate  # noqa: E402
from autoins.refdata import Calendar, keyed  # noqa: E402

CAL = Calendar(start=np.datetime64("2022-01-01"), valuation_day=1000, horizon=1001)
NO_DAY = claims.NO_DAY


class KeyedTest(unittest.TestCase):
    """refdata.keyed: a uniform draw that belongs to its seed, its purpose and its keys, not to its place in a stream."""

    def test_a_draw_is_its_keys(self) -> None:
        a = keyed(7, "billing:late", np.array([3, 4, 5]), np.array([1, 2, 3]))
        # the same keys alone, among others or in another order give the same draws
        self.assertEqual(keyed(7, "billing:late", 4, 2).item(), a[1])
        b = keyed(7, "billing:late", np.array([9, 5, 3, 8]), np.array([9, 3, 1, 8]))
        np.testing.assert_array_equal(b[[2, 1]], a[[0, 2]])
        # a scalar key broadcasts against an array
        np.testing.assert_array_equal(keyed(7, "billing:late", np.array([3, 4]), 1), keyed(7, "billing:late", [3, 4], [1, 1]))

    def test_the_seed_the_purpose_and_each_key_change_it(self) -> None:
        base = keyed(7, "billing:late", 3, 1).item()
        for other in (keyed(8, "billing:late", 3, 1), keyed(7, "billing:returned", 3, 1), keyed(7, "billing:late", 3, 2),
                      keyed(7, "billing:late", 1, 3), keyed(7, "billing:late", 3, 1, 0)):
            self.assertNotEqual(other.item(), base)

    def test_draws_are_uniform(self) -> None:
        u = keyed(20250101, "test", np.arange(200_000))
        self.assertTrue(((u >= 0) & (u < 1)).all())
        self.assertAlmostEqual(float(u.mean()), 0.5, delta=0.005)
        counts = np.histogram(u, bins=10, range=(0, 1))[0]
        self.assertLess(np.abs(counts / len(u) - 0.1).max(), 0.004)
        # and the draws of neighbouring keys are not correlated
        self.assertLess(abs(np.corrcoef(u[:-1], u[1:])[0, 1]), 0.01)


class BillingReplayTest(unittest.TestCase):
    """Finding 1: billing.build run at two valuation dates, the later one with an endorsement, or a cancellation, the
    earlier one has not seen. Everything billing did by the earlier date (the bills issued, their numbers, the payments
    and refunds, their days, methods and amounts, late fees, returned drafts and the notices sent) is the same in both.
    A mix of plans and of settled and unsettled households, so late payments and returned drafts happen."""
    CUT, END = 430, 600
    S, E = 376, 557

    def setUp(self) -> None:
        self.cfg = C.Config()
        n = 60
        plan = np.arange(n) % 3                                         # paid in full, monthly bank draft, monthly bill
        self.pol = pd.DataFrame(dict(pay_plan=plan, term_months=6, dom=12, channel=1 + (np.arange(n) // 3) % 2,
                                     stab=np.where(np.arange(n) % 2 == 0, -3.0, 0.5)))
        self.terms = pd.DataFrame(dict(term=np.arange(n), pol=np.arange(n), s=self.S, e=self.E, offer_day=self.S - 35,
                                       new_business=False, month0=12, missed_installment=-1, cancel_reason=""))
        renew = pd.DataFrame(dict(term=np.arange(n), kind="Renewal", day=self.S, processed=self.S, amount=600.0))
        # an endorsement on every fourth term before the earlier date, so its own bill is one of the bills compared
        early = pd.DataFrame(dict(term=np.arange(0, n, 4), kind="Endorsement", day=400, processed=401, amount=40.0))
        self.tx = pd.concat([renew, early], ignore_index=True)

    def build(self, end: int, tx: pd.DataFrame, terms: pd.DataFrame | None = None):
        terms = self.terms if terms is None else terms
        return billing.build(self.cfg, replace(CAL, valuation_day=end), self.pol, terms, tx[tx.processed <= end])[:3]

    def history(self, built) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
        """What billing did by CUT: the bills issued, by their identity (term, instalment, and the day an endorsement
        took effect), with their number, amounts and the day paid if by then; the payments and refunds by bill; the
        notices sent."""
        inv, rec, notes = built
        ident = inv[["term", "inst", "src"]]
        bills = inv[inv.issue <= self.CUT][["term", "inst", "src", "kind", "issue", "due", "prem", "fee", "number"]].copy()
        by = inv.paid_day.between(0, self.CUT)                          # (paid by then; not yet, or never, alike)
        bills["paid_day"] = inv.paid_day.where(by, -1)[inv.issue <= self.CUT]
        bills["late_fee"] = inv.late_fee.where(by, -1)[inv.issue <= self.CUT]
        r = rec[rec.day <= self.CUT].copy()
        on = r.invoice.to_numpy()
        for k in ("term", "inst", "src"):
            r["bill_" + k] = np.where(on >= 0, ident[k].to_numpy()[np.maximum(on, 0)], -1)
        r = r.drop(columns=["invoice", "receipt"])
        n = notes[notes.day <= self.CUT]
        order = lambda d, by: d.sort_values(by, kind="stable").reset_index(drop=True)
        return (order(bills, ["term", "inst", "src"]), order(r, ["term", "day", "kind", "bill_inst", "bill_src", "cents"]),
                order(n, ["term", "day", "purpose"]))

    def assertSameHistory(self, a, b) -> None:
        for x, y, what in zip(self.history(a), self.history(b), ("bills", "receipts", "notices")):
            pd.testing.assert_frame_equal(x, y, check_dtype=False, obj=what)

    def test_the_fixture_has_late_payments_and_returned_drafts(self) -> None:
        inv, rec, _ = self.build(self.END, self.tx)
        self.assertGreater(int((inv.paid_day > inv.due).sum()), 0)
        self.assertGreater(int((inv.late_fee > 0).sum()), 0)
        self.assertTrue(((rec.kind != "Payment") | (rec.cents > 0)).all())
        self.assertGreater(len(rec[rec.day <= self.CUT]), 60)

    def test_a_later_endorsement_leaves_the_earlier_history(self) -> None:
        later = pd.DataFrame(dict(term=np.arange(self.pol.shape[0]), kind="Endorsement", day=500, processed=500, amount=50.0))
        tx = pd.concat([self.tx, later], ignore_index=True)
        before, after = self.build(self.CUT, self.tx), self.build(self.END, tx)
        self.assertSameHistory(before, after)
        # (and the endorsement did bill something after it)
        self.assertGreater(len(after[0]), len(self.build(self.END, self.tx)[0]))

    def test_two_endorsements_of_one_term_are_two_bills(self) -> None:
        # a second endorsement on terms that already had one: the first's bill and payment stay as they were, and the
        # second is billed under its own identity (the day it took effect)
        second = pd.DataFrame(dict(term=np.arange(0, self.pol.shape[0], 4), kind="Endorsement", day=470, processed=471,
                                   amount=25.0))
        tx = pd.concat([self.tx, second], ignore_index=True)
        self.assertSameHistory(self.build(self.CUT, self.tx), self.build(self.END, tx))
        inv = self.build(self.END, tx)[0]
        own = inv[(inv.kind == "Endorsement")]
        self.assertTrue({400, 470} <= set(own.src.tolist()))
        self.assertFalse(own.duplicated(["term", "inst", "src"]).any())

    def test_a_later_cancellation_leaves_the_earlier_history(self) -> None:
        n = self.pol.shape[0]
        gone = np.arange(1, n, 2)
        cancel = pd.DataFrame(dict(term=gone, kind="Cancellation", day=520, processed=522, amount=-150.0))
        tx = pd.concat([self.tx, cancel], ignore_index=True)
        terms = self.terms.assign(cancel_reason=np.where(np.isin(np.arange(n), gone), "Insured Request", ""))
        before, after = self.build(self.CUT, self.tx), self.build(self.END, tx, terms)
        self.assertSameHistory(before, after)
        self.assertGreater(int((after[1].kind == "Refund").sum()), 0)

    def test_a_later_endorsement_leaves_the_refunds_before_it(self) -> None:
        # a cancellation by the earlier date with its refund; then an endorsement, billed on its own, on other terms
        n = self.pol.shape[0]
        gone = np.arange(0, n, 6)
        cancel = pd.DataFrame(dict(term=gone, kind="Cancellation", day=395, processed=396, amount=-300.0))
        terms = self.terms.assign(cancel_reason=np.where(np.isin(np.arange(n), gone), "Insured Request", ""))
        base = pd.concat([self.tx, cancel], ignore_index=True)
        later = pd.DataFrame(dict(term=np.arange(3, n, 6), kind="Endorsement", day=480, processed=480, amount=60.0))
        before = self.build(self.CUT, base, terms)
        self.assertGreater(int((before[1].kind == "Refund").sum()), 0)
        self.assertSameHistory(before, self.build(self.END, pd.concat([base, later], ignore_index=True), terms))


def uim_feature(fid=1, occ=1, offset=25_000.0, opened=380, close=500, tender=410, paid=5_000.0, pp=50_000.0,
                pa=100_000.0, room_offset=None) -> dict:
    """An underinsured motorist feature as truth.uim_features leaves it: the policy's per-person and per-accident limits
    (cap_gross, room_gross) and the same less the at-fault driver's insurer's payments (cap, room)."""
    return dict(fid=fid, occ=occ, cvg="UM", um_type="Underinsured", peril="NAF", day=370, nominal=False, at_fault=False,
                supp=0.0, open_day=opened, close_day=close, paid=paid, attorney_day=NO_DAY, suit_day=NO_DAY,
                reopen_day=NO_DAY, final_close_day=close, offset=offset, cap=pp - offset,
                room=pa - (offset if room_offset is None else room_offset), cap_gross=pp, room_gross=pa, tender_day=tender)


class UimReserveTest(unittest.TestCase):
    """Finding 3: claims._reserve_history before and after the at-fault driver's insurer tenders."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.cal = refdata.load(C.Config()).cal                          # (reserves read the severity trends)

    def history(self, rows: list[dict], pays: pd.DataFrame) -> pd.DataFrame:
        return claims._reserve_history(pd.DataFrame(rows), pays, self.cal, np.random.default_rng(7), np.random.default_rng(8))

    def test_a_future_offset_does_not_move_the_reserve_before_the_tender(self) -> None:
        # the audit's fixture: $50,000 per person, opened day 380, tendered day 410, $5,000 paid on day 470
        pays = pd.DataFrame(dict(fid=[1], kind=["Loss"], txn=["Final Payment"], day=[470], amount=[5000.0]))
        small, large = (self.history([uim_feature(offset=o)], pays) for o in (25_000.0, 45_000.0))
        early = lambda r: r[r.day < 410].reset_index(drop=True)
        pd.testing.assert_frame_equal(early(small), early(large))
        self.assertGreater(float(early(large).outstanding.max()), 5_000.0)
        # the tender is reviewed the day it comes: the reserve then fits the $5,000 the policy has left to pay
        review = large[large.day == 410]
        self.assertEqual(review.txn.tolist(), ["Reserve Review"])
        self.assertLessEqual(float(review.outstanding.iloc[0]), 5_000.0)
        after = large[large.day >= 410]
        self.assertTrue((after.outstanding <= 5_000.0 + 0.005).all())

    def test_claimants_sharing_the_accident_limit_too(self) -> None:
        # two claimants of one accident with $50,000 per person and $100,000 per accident; the other insurer pays its
        # limits of $30,000 or $90,000 for the accident, known only at the tender
        pays = pd.DataFrame(dict(fid=[1, 2], kind="Loss", txn="Final Payment", day=[470, 480], amount=[5000.0, 4000.0]))
        runs = []
        for each in (15_000.0, 45_000.0):
            rows = [uim_feature(fid=1, offset=each, room_offset=2 * each, paid=5000.0),
                    uim_feature(fid=2, offset=each, room_offset=2 * each, paid=4000.0, opened=385, close=510)]
            runs.append(self.history(rows, pays))
        early = lambda r: r[r.day < 410].sort_values(["fid", "day", "txn"]).reset_index(drop=True)
        pd.testing.assert_frame_equal(early(runs[0]), early(runs[1]))
        # after the tender each claimant's reserve and payment fit what the policy then has left
        after = runs[1][runs[1].day >= 410]
        self.assertTrue((after.outstanding <= 5_000.0 + 0.005).all())
        on_day = after[after.day == 410].groupby("fid").outstanding.last()
        self.assertLessEqual(float(on_day.sum()), 10_000.0 + 0.005)


class TenderDaysTest(unittest.TestCase):
    """claims.tender_days: once for the accident, on a business day after its first underinsured feature opened and
    before the company's first loss payment on any of them; nothing for any other feature."""

    def test_one_tender_for_the_accident(self) -> None:
        f = pd.DataFrame(dict(fid=[1, 2, 3, 4, 5], occ=[10, 10, 11, 12, 12],
                              cvg=["UM", "UM", "BI", "UM", "UM"],
                              um_type=["Underinsured", "Underinsured", None, "Uninsured", "Underinsured"],
                              open_day=[380, 395, 380, 400, 400], close_day=[600, 620, 500, 560, 560]))
        pays = pd.DataFrame(dict(fid=[1, 2, 5], kind="Loss", day=[480, 450, 470], amount=[5000.0, 3000.0, 2000.0]))
        R = np.random.default_rng(3)
        day = claims.tender_days(f, pays, CAL, R)
        self.assertEqual(day[0], day[1])                                  # one tender for both claimants of accident 10
        self.assertTrue(380 <= day[0] < 450)                              # after the first opened, before the first payment
        self.assertEqual(day[2], NO_DAY)                                  # a bodily injury feature
        self.assertEqual(day[3], NO_DAY)                                  # an uninsured motorist one
        self.assertTrue(400 <= day[4] < 470)
        for d in (day[0], day[4]):
            self.assertTrue(CAL.is_business(np.array([d]))[0])
        # one draw for each accident with an underinsured feature, in accident order
        R2 = np.random.default_rng(3)
        R2.random(2)
        self.assertEqual(R.random(), R2.random())

    def test_a_claimant_who_presents_after_the_tender_knows_it(self) -> None:
        # the second claimant opens after the first was paid: the tender came before it, and is the same day
        f = pd.DataFrame(dict(fid=[1, 2], occ=[10, 10], cvg="UM", um_type="Underinsured", open_day=[380, 500],
                              close_day=[520, 640]))
        pays = pd.DataFrame(dict(fid=[1, 2], kind="Loss", day=[450, 600], amount=[5000.0, 6000.0]))
        day = claims.tender_days(f, pays, CAL, np.random.default_rng(1))
        self.assertEqual(day[0], day[1])
        self.assertLess(day[1], 500)


class ValidatorTest(unittest.TestCase):
    """validate.integrity_audit_a43648e_claims on a small book, and with the faults the audit found put back."""
    LABELS = dict(
        valued="a car is found a total loss the day the company values it",
        moved="a claim moves to the Total Loss and Theft Unit no sooner than its car is valued",
        settled="on the day a total loss is valued its case reserve is set to the settlement",
        tender="the at-fault driver's insurer tenders once for an accident's underinsured motorist claims",
        uim="an underinsured motorist claim is reserved within the policy's own per-person limit")

    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.TemporaryDirectory()
        cfg = replace(C.Config(), n_policies=4000, seed=43, out_dir=Path(cls.tmp.name))
        cls.summary = generate(cfg)
        cls.t = validate.rebuild(validate.load(cfg.out_dir), cls.summary["start"], cls.summary["valuation"])
        cls.valuation = np.datetime64(cls.summary["valuation"])

    @classmethod
    def tearDownClass(cls) -> None:
        cls.tmp.cleanup()

    def tables(self) -> dict:
        return {k: v.copy() for k, v in self.t.items()}

    def failed(self, t: dict) -> list[str]:
        rep, out = validate.Report(), io.StringIO()
        with contextlib.redirect_stdout(out):
            validate.integrity_audit_a43648e_claims(rep, t, self.valuation)
        fails = [line.split("] ", 1)[1] for line in out.getvalue().splitlines() if "[FAIL]" in line]
        return [k for k, label in self.LABELS.items() if any(f.startswith(label) for f in fails)]

    def test_the_checks_pass(self) -> None:
        self.assertEqual(self.failed(self.t), [])

    def test_the_book_has_total_losses_and_tenders(self) -> None:
        feat = self.t["claim_feature"]
        self.assertGreater(int(feat["total_loss_date"].notna().sum()), 20)
        self.assertGreater(int(feat["other_insurer_payment_date"].notna().sum()), 0)

    def test_a_valuation_date_after_the_first_payment_fails(self) -> None:
        t = self.tables()
        feat, pay = t["claim_feature"], t["claim_payment"]
        paid = pay[(pay["payment_type"] == "Loss") & (pay["amount"] > 0)].groupby("claim_feature_id")["payment_date"].min()
        tl = feat[feat["total_loss_date"].notna() & feat["claim_feature_id"].isin(paid.index)]
        fid = int(tl["claim_feature_id"].iloc[0])
        later = str((pd.Timestamp(paid[fid]) + pd.offsets.BDay(1)).date())
        feat.loc[feat["claim_feature_id"] == fid, "total_loss_date"] = later
        self.assertIn("valued", self.failed(t))

    def test_a_transfer_before_the_valuation_fails(self) -> None:
        t = self.tables()
        asg, emp, feat, clm = t["claim_assignment"], t["employee"], t["claim_feature"], t["claim"]
        office = emp.set_index("employee_id")["claim_office_id"]
        moved = asg[(asg["reason"] == "Transferred") & (asg["employee_id"].map(office) == validate.TOTAL_LOSS_OFFICE)]
        moved = moved[moved["claim_id"].map(clm.set_index("claim_id")["cause_of_loss"]) != "THEFT_TOTAL"]
        moved = moved[~moved["claim_id"].isin(feat.loc[feat["coverage_code"] == "GAP", "claim_id"])]
        if moved.empty:
            self.skipTest("no transfer to the total loss unit in this book")
        cid = int(moved["claim_id"].iloc[0])
        # the valuation dated three business days after the transfer, as the proxy the audit found would have it
        on = feat["claim_id"].eq(cid) & feat["total_loss_date"].notna()
        feat.loc[on, "total_loss_date"] = str((pd.Timestamp(moved["assigned_date"].iloc[0]) + pd.offsets.BDay(3)).date())
        self.assertIn("moved", self.failed(t))

    def test_a_reserve_left_off_the_settlement_fails(self) -> None:
        t = self.tables()
        feat, res = t["claim_feature"], t["claim_reserve_transaction"]
        loss = res[(res["reserve_type"] == "Loss")].merge(feat[["claim_feature_id", "total_loss_date"]], on="claim_feature_id")
        hit = loss[(loss["transaction_date"].astype(str) == loss["total_loss_date"].astype(str))]
        hit = hit[hit["outstanding_reserve"] > 1000]
        rid = int(hit["reserve_transaction_id"].iloc[0])
        res.loc[res["reserve_transaction_id"] == rid, "outstanding_reserve"] += 500.0
        self.assertIn("settled", self.failed(t))

    def test_a_tender_after_the_first_payment_fails(self) -> None:
        t = self.tables()
        feat, pay = t["claim_feature"], t["claim_payment"]
        paid = pay[(pay["payment_type"] == "Loss") & (pay["amount"] > 0)].groupby("claim_feature_id")["payment_date"].min()
        u = feat[feat["other_insurer_payment_date"].notna() & feat["claim_feature_id"].isin(paid.index)]
        if u.empty:
            self.skipTest("no tendered and paid underinsured claim in this book")
        cid = int(u["claim_id"].iloc[0])
        later = str((pd.Timestamp(paid[u["claim_feature_id"]].max()) + pd.offsets.BDay(1)).date())
        feat.loc[feat["claim_id"].eq(cid) & feat["other_insurer_payment_date"].notna(), "other_insurer_payment_date"] = later
        self.assertIn("tender", self.failed(t))
        # and a tender date with no amount
        t = self.tables()
        feat = t["claim_feature"]
        feat.loc[feat["claim_id"].eq(cid), "other_insurer_payment"] = np.nan
        self.assertIn("tender", self.failed(t))

    def test_a_reserve_at_the_net_limit_before_the_tender_fails(self) -> None:
        t = self.tables()
        feat, res, clm, exp = t["claim_feature"], t["claim_reserve_transaction"], t["claim"], t["exposure"]
        u = feat[(feat["um_uim_type"] == "Underinsured") & feat["other_insurer_payment"].notna()]
        u = u.merge(clm[["claim_id", "exposure_id"]], on="claim_id").merge(exp[["exposure_id", "um_limit"]], on="exposure_id")
        net = u["um_limit"].str.split("/").str[0].astype(float) * 1000 - u["other_insurer_payment"]
        u = u[net > 0]
        rows = res[(res["reserve_type"] == "Loss") & res["claim_feature_id"].isin(u["claim_feature_id"])]
        first = rows.merge(u[["claim_feature_id", "other_insurer_payment_date"]], on="claim_feature_id")
        first = first[first["transaction_date"].astype(str) < first["other_insurer_payment_date"].astype(str)]
        first = first[first["outstanding_reserve"] > 0]
        if first.empty:
            self.skipTest("no reserve before a tender in this book")
        r = first.iloc[0]
        fid = r["claim_feature_id"]
        n = float(net[u["claim_feature_id"] == fid].iloc[0])
        res.loc[res["reserve_transaction_id"] == r["reserve_transaction_id"], "outstanding_reserve"] = n
        self.assertIn("uim", self.failed(t))


if __name__ == "__main__":
    unittest.main()
