"""The billing fixes of the audit of v1.1.18 -> v1.1.19: a returned bank draft gets its notice of cancellation the
day it comes back, whether or not the draft taken again will clear (finding 1); after a cancellation for non-payment
the account is settled only once the household can no longer be reinstated (finding 2); a change is booked when it is
keyed, not pulled onto the valuation date (finding 3); and a monthly instalment is billed only after the one before it
has fallen due, a bank-draft renewal's first instalment drafted on the renewal date (finding 4).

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
from autoins import billing  # noqa: E402
from autoins import config as C  # noqa: E402
from autoins.pipeline import generate  # noqa: E402
from autoins.refdata import Calendar  # noqa: E402

CAL = Calendar(start=np.datetime64("2022-01-01"), valuation_day=1000, horizon=1001)


class ConstantsTest(unittest.TestCase):
    """validate.py keeps its own copy of the reinstatement window it checks."""

    def test_the_validator_agrees_with_the_generator(self) -> None:
        self.assertEqual(validate.REINSTATEMENT_WINDOW_DAYS, C.REINSTATEMENT["window_days"])


class IssueDaysTest(unittest.TestCase):
    """billing._issue_days: an instalment is billed ISSUE_LEAD_DAYS before it falls due, but the second never before the
    first has fallen due, so a customer has one bill out at a time (finding 4)."""

    def test_the_second_waits_for_the_first(self) -> None:
        # a renewal on day 100 billed by post: its first bill due 10 days later, its second a month after the renewal
        first_due = np.array([100 + billing.RENEWAL_DUE_DAYS])
        second = billing._issue_days(np.array([130]), np.array([1]), first_due)
        self.assertGreater(int(second[0]), int(first_due[0]))
        # one due well after the first is billed the usual lead ahead, as is every later one
        self.assertEqual(int(billing._issue_days(np.array([200]), np.array([1]), first_due)[0]), 200 - billing.ISSUE_LEAD_DAYS)
        self.assertEqual(int(billing._issue_days(np.array([160]), np.array([2]), first_due)[0]), 160 - billing.ISSUE_LEAD_DAYS)


class ReinstatementWindowTest(unittest.TestCase):
    """billing.reinstatement_window_closes: the last day a household cancelled for non-payment can pay its way back,
    a business day at least the window's length after the cancellation (finding 2)."""

    def test_a_business_day_at_least_the_window_after(self) -> None:
        days = np.arange(0, 400)
        closes = billing.reinstatement_window_closes(CAL, days)
        self.assertTrue((closes >= days + C.REINSTATEMENT["window_days"]).all())
        self.assertTrue(CAL.is_business(closes).all())
        self.assertTrue((closes - days <= C.REINSTATEMENT["window_days"] + 4).all())       # (a holiday weekend at most)


class BookTest(unittest.TestCase):
    """A small book: the checks of validate.integrity_audit_v1119_billing pass on it, and fail on the defects found."""

    NOTICE = "every bank draft returned unpaid on a term in force"
    SETTLED = "after a cancellation for non-payment the account is settled"
    PILEUP = "a change is booked when it is keyed"
    ONE_BILL = "each monthly instalment after the first is billed after the one before it has fallen due"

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
        """The checks of validate.integrity_audit_v1119_billing that fail on the tables t (with `strict`, the
        statistical ones too)."""
        rep, out = validate.Report(calibrate=strict), io.StringIO()
        with contextlib.redirect_stdout(out):
            validate.integrity_audit_v1119_billing(rep, t, self.valuation)
        return [line.split("] ", 1)[1].split(":")[0] for line in out.getvalue().splitlines() if "[FAIL]" in line]

    def has(self, failures: list[str], label: str) -> bool:
        return any(f.startswith(label) for f in failures)

    def test_the_checks_pass(self) -> None:
        self.assertEqual(self.failed(self.t, strict=True), [])

    def test_every_returned_draft_gets_its_notice(self) -> None:
        rec, contact = self.t["billing_receipt"], self.t["customer_contact"]
        back = rec[rec["receipt_type"] == "Returned Payment"]
        noc = contact[contact["purpose"] == "Notice of Cancellation"]
        self.assertGreater(len(back), 20)
        # most returned drafts are taken again and clear: they are noticed all the same
        paid = back[back["invoice_id"].map(self.t["billing_invoice"].set_index("invoice_id")["invoice_status"]) == "Paid"]
        self.assertGreater(len(paid), 0)
        hit = pd.MultiIndex.from_frame(paid[["policy_id", "receipt_date"]]).isin(
            pd.MultiIndex.from_frame(noc[["policy_id", "contact_date"]]))
        self.assertGreater(hit.mean(), 0.9)

    def test_a_notice_kept_for_the_lapses_alone_fails(self) -> None:
        t = self.tables()
        rec, inv, contact = t["billing_receipt"], t["billing_invoice"], t["customer_contact"]
        back = rec[rec["receipt_type"] == "Returned Payment"]
        cleared = back[back["invoice_id"].map(inv.set_index("invoice_id")["invoice_status"]) == "Paid"]
        drop = pd.MultiIndex.from_frame(contact[["policy_id", "contact_date"]]).isin(
            pd.MultiIndex.from_frame(cleared[["policy_id", "receipt_date"]])) & (contact["purpose"] == "Notice of Cancellation")
        self.assertGreater(int(drop.sum()), 0)
        t["customer_contact"] = contact[~drop]
        self.assertTrue(self.has(self.failed(t), self.NOTICE))

    def test_the_account_is_held_while_it_can_be_reinstated(self) -> None:
        tx, inv = self.t["premium_transaction"], self.t["billing_invoice"]
        can = tx[(tx["transaction_type"] == "Cancellation") & (tx["change_reason"] == "Non-Payment")]
        fb = inv[inv["invoice_type"] == "Final Balance"].merge(can[["policy_term_id", "effective_date"]], on="policy_term_id")
        self.assertGreater(len(fb), 10)
        lag = (pd.to_datetime(fb["issue_date"]) - pd.to_datetime(fb["effective_date"])).dt.days
        self.assertGreaterEqual(int(lag.min()), C.REINSTATEMENT["window_days"])

    def test_a_final_balance_the_next_day_fails(self) -> None:
        t = self.tables()
        tx, inv = t["premium_transaction"], t["billing_invoice"]
        can = tx[(tx["transaction_type"] == "Cancellation") & (tx["change_reason"] == "Non-Payment")]
        fb = inv.index[(inv["invoice_type"] == "Final Balance") & inv["policy_term_id"].isin(can["policy_term_id"])]
        eff = inv.loc[fb, "policy_term_id"].map(can.drop_duplicates("policy_term_id").set_index("policy_term_id")["effective_date"])
        inv.loc[fb[:1], "issue_date"] = (pd.to_datetime(eff[:1]) + pd.Timedelta(days=1)).dt.strftime("%Y-%m-%d").to_numpy()
        self.assertTrue(self.has(self.failed(t), self.SETTLED))

    def test_changes_pulled_onto_the_valuation_date_fail(self) -> None:
        t = self.tables()
        tx = t["premium_transaction"]
        en = tx.index[tx["transaction_type"] == "Endorsement"]
        V = str(pd.Timestamp(self.valuation).date())
        last = str(validate.on_or_after_business_day(pd.Series([V]))[0]) if not validate.business_day(pd.Series([V]))[0] else V
        last = max(d for d in tx.loc[en, "processed_date"] if d <= V) if last > V else last
        # every change of the last six weeks keyed on the last business day
        late = en[(tx.loc[en, "processed_date"] > str((pd.Timestamp(V) - pd.Timedelta(days=42)).date()))]
        tx.loc[late, "processed_date"] = last
        self.assertTrue(self.has(self.failed(t, strict=True), self.PILEUP))

    def test_monthly_bills_one_at_a_time(self) -> None:
        inv, term = self.t["billing_invoice"], self.t["policy_term"]
        ren = term[(term["business_type"] == "Renewal") & (term["payment_plan"] == "Monthly EFT")]
        first = inv[(inv["installment_number"] == 1) & inv["invoice_type"].isin(["Down Payment", "Installment"])]
        due = first.set_index("policy_term_id")["due_date"].reindex(ren["policy_term_id"]).dropna()
        self.assertGreater(len(due), 10)
        self.assertTrue((due.to_numpy() == ren.set_index("policy_term_id")["effective_date"].reindex(due.index).to_numpy()).all())

    def test_a_second_bill_before_the_first_is_due_fails(self) -> None:
        t = self.tables()
        inv = t["billing_invoice"]
        reg = inv[inv["invoice_type"].isin(["Down Payment", "Installment"])]
        two = reg[reg["installment_number"] == 2]
        one = reg[reg["installment_number"] == 1].set_index("policy_term_id")["due_date"]
        i = two.index[two["policy_term_id"].isin(one.index)][:1]
        inv.loc[i, "issue_date"] = (pd.to_datetime(inv.loc[i, "policy_term_id"].map(one)) - pd.Timedelta(days=1)).dt.strftime(
            "%Y-%m-%d").to_numpy()
        self.assertTrue(self.has(self.failed(t), self.ONE_BILL))


if __name__ == "__main__":
    unittest.main()
