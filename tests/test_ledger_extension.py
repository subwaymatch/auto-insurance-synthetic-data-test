"""The ledger beyond the subledgers: general expenses, premium taxes, investment income, the bulk loss reserve
(autoins/reserving.py) and reinsurance (autoins/reinsurance.py).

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

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import validate  # noqa: E402
from autoins import config as C  # noqa: E402
from autoins import ledger, reinsurance, reserving  # noqa: E402
from autoins.pipeline import generate  # noqa: E402
from autoins.refdata import Calendar  # noqa: E402

CAL = Calendar(start=np.datetime64("2022-01-01"), valuation_day=119, horizon=120)      # the extract ends on 30 April 2022


def failures(t: dict, valuation) -> list[str]:
    """The labels of the ledger-extension checks that fail on the tables t."""
    rep, out = validate.Report(), io.StringIO()
    with contextlib.redirect_stdout(out):
        validate.integrity_ledger_extension(rep, t, np.datetime64(valuation))
    return [line.split("[FAIL] ")[1] for line in out.getvalue().splitlines() if "[FAIL]" in line]


class BulkReserveMethodTest(unittest.TestCase):
    """The estimate of one month end (reserving.estimate) from made-up premium and losses."""

    def setUp(self) -> None:
        self.P = reserving.Periods(CAL)
        n = self.P.n_months                                             # four months
        self.earned = np.zeros((1, len(reserving.GROUPS), n), dtype=np.int64)
        self.earned[0, :, :] = [100_000_00, 200_000_00, 300_000_00, 400_000_00]
        self.known = np.zeros((1, len(reserving.GROUPS), n, n), dtype=np.int64)
        self.known[0, 0, 0, :] = [30_000_00, 45_000_00, 50_000_00, 60_000_00]     # January's injury losses as they emerged

    def test_percent_reported_rises_from_nothing_to_all(self) -> None:
        for group, knots in reserving.PERCENT_REPORTED.items():
            months = np.arange(0, 80, 0.25)
            pct = reserving.percent_reported(group, months)
            self.assertEqual(pct[0], 0.0, group)
            self.assertTrue((np.diff(pct) >= 0).all(), group)
            self.assertTrue((pct[months >= max(knots)] == 1.0).all(), group)
            self.assertAlmostEqual(float(reserving.percent_reported(group, 0.5)), knots[1] / 2)      # half way through the month
            self.assertAlmostEqual(float(reserving.percent_reported(group, 1.5)), (knots[1] + knots[2]) / 2)
        # injury is reported more slowly than property damage, and that more slowly than physical damage
        at = lambda g: reserving.percent_reported(g, np.arange(1, 13))
        self.assertTrue((at("Injury") < at("Property Damage Liability")).all())
        self.assertTrue((at("Property Damage Liability")[:4] < at("Physical Damage")[:4]).all())

    def test_a_priori_is_the_plan_until_experience_outweighs_it(self) -> None:
        plan, K = reserving.PLAN_LOSS_RATIO["Injury"], reserving.CREDIBILITY_PREMIUM["Injury"]
        self.assertEqual(reserving.a_priori("Injury", []), plan)
        # used-up premium equal to the credibility premium: half way between the plan and the experience
        half = reserving.a_priori("Injury", [(2022, int(K * 100 / 0.8), int(0.9 * K * 100), 0.8)])
        self.assertAlmostEqual(half, (plan + 0.9) / 2, places=4)
        much = reserving.a_priori("Injury", [(2022, int(1000 * K * 100), int(0.5 * 1000 * K * 100), 1.0)])
        self.assertAlmostEqual(much, 0.5, places=3)

    def test_estimate_is_premium_times_a_priori_times_the_unreported_share(self) -> None:
        rows = reserving.estimate(self.P, self.earned, self.known, 2)                  # at 31 March
        c, group, year, premium, incurred, prior, pct, ibnr = next(r for r in rows if r[1] == "Injury")
        self.assertEqual((c, year, premium, incurred), (0, 2022, 600_000_00, 50_000_00))
        k = reserving.PERCENT_REPORTED["Injury"]
        self.assertAlmostEqual(pct, (100 * k[3] + 200 * k[2] + 300 * k[1]) / 600, places=4)          # January is three months old
        K, plan = reserving.CREDIBILITY_PREMIUM["Injury"], reserving.PLAN_LOSS_RATIO["Injury"]
        self.assertAlmostEqual(prior, (50_000 + K * plan) / (600_000 * pct + K), places=4)
        self.assertEqual(ibnr, round(premium * prior * (1 - pct)))
        self.assertEqual(len(rows), len(reserving.GROUPS))              # one company, one accident year, three groups

    def test_an_estimate_does_not_see_later_months(self) -> None:
        before = reserving.estimate(self.P, self.earned, self.known, 1)                 # at 28 February
        earned, known = self.earned.copy(), self.known.copy()
        earned[:, :, 2:] *= 7                                           # premium booked in March and April
        known[:, :, :, 2:] += 99_999_00                                 # losses reported in March and April
        known[:, :, 2:, :] += 55_555_00                                 # accidents of March and April
        self.assertEqual(reserving.estimate(self.P, earned, known, 1), before)

    def test_a_valuation_inside_a_month_ages_the_months_by_the_days_gone(self) -> None:
        P = reserving.Periods(Calendar(start=np.datetime64("2022-01-01"), valuation_day=45, horizon=46))   # 15 February
        self.assertEqual((P.n_months, int(P.month_end[-1])), (2, 45))
        self.assertAlmostEqual(P.elapsed(1), 15 / 28)
        rows = reserving.estimate(P, self.earned[:, :, :2], self.known[:, :, :2, :2], 1)
        pct = next(r for r in rows if r[1] == "Injury")[6]
        k = reserving.PERCENT_REPORTED["Injury"]
        january, february = k[1] + (k[2] - k[1]) * 15 / 28, k[1] * 15 / 28
        self.assertAlmostEqual(pct, (100 * january + 200 * february) / 300, places=4)


class TreatyArithmeticTest(unittest.TestCase):
    def test_a_share_is_rounded_to_the_cent_halves_away_from_zero(self) -> None:
        self.assertEqual(reinsurance.share([10, -10, 2, 6, 0, 1_000_001], 0.25).tolist(), [3, -3, 1, 2, 0, 250_000])

    def test_a_layer_pays_above_the_retention_up_to_the_limit(self) -> None:
        self.assertEqual(reinsurance.layer(np.array([0, 100, 150, 300, 301, 9_999]), 100, 200).tolist(), [0, 0, 50, 200, 200, 200])

    def test_an_allocation_adds_up_to_the_cent(self) -> None:
        self.assertEqual(reinsurance.allocate(100, [1, 1, 1]).tolist(), [34, 33, 33])            # the odd cent to the first
        self.assertEqual(reinsurance.allocate(10, [3, 0, 1]).tolist(), [8, 0, 2])                 # 7.5 and 2.5: the first of equals
        self.assertEqual(reinsurance.allocate(7, [0, 0, 0]).tolist(), [0, 0, 0])
        self.assertEqual(reinsurance.allocate(9, [-5, 2, 1]).tolist(), [0, 6, 3])                 # a negative weight counts as none
        rng = np.random.default_rng(4)
        for _ in range(200):
            total, w = int(rng.integers(0, 10 ** 9)), rng.random(3) * rng.integers(0, 2, 3)
            parts = reinsurance.allocate(total, w)
            self.assertEqual(int(parts.sum()), total if w.sum() > 0 else 0)
            self.assertTrue((np.abs(parts - total * w / max(w.sum(), 1e-300)) <= 1).all() if w.sum() > 0 else True)

    def test_treaty_terms_are_round_figures(self) -> None:
        self.assertEqual(reinsurance.round_figure(779_459.96), 780_000.0)
        self.assertEqual(reinsurance.round_figure(3_117_839.84), 3_100_000.0)
        self.assertEqual(reinsurance.round_figure(93_250.0), 93_000.0)
        self.assertEqual(reinsurance.round_figure(0.0), 0.0)

    def test_chart_of_accounts_and_journals_are_well_formed(self) -> None:
        numbers = [a[0] for a in ledger.ACCOUNTS]
        self.assertEqual(numbers, sorted(set(numbers)))
        codes = [code for code, _ in ledger.JOURNALS.values()]
        self.assertEqual(len(codes), len(set(codes)))
        self.assertEqual(list(ledger.JOURNALS)[0], "Opening balances")
        self.assertEqual(list(ledger.JOURNALS)[-1], "Year-end closing")
        for a in (1300, 1310, 2300, 2400, 2520, 2600, 4020, 4300, 5220, 5300, 5310, 6110, 6200, 6210):
            self.assertIn(a, numbers)


class LedgerExtensionTest(unittest.TestCase):
    """A generated book: the checks pass, catch what they should, and nothing is estimated or ceded with hindsight."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.TemporaryDirectory()
        cls.cfg = replace(C.Config(), n_policies=1200, seed=11, out_dir=Path(cls.tmp.name))
        with contextlib.redirect_stdout(io.StringIO()):
            cls.summary = generate(cls.cfg)
        cls.t = validate.rebuild(validate.load(Path(cls.tmp.name)), cls.summary["start"], cls.summary["valuation"])

    @classmethod
    def tearDownClass(cls) -> None:
        cls.tmp.cleanup()

    def with_(self, **changed) -> list[str]:
        return failures({**self.t, **changed}, self.summary["valuation"])

    def test_checks_pass(self) -> None:
        self.assertEqual(self.with_(), [])

    def test_journals_balance_and_the_new_accounts_are_closed_each_year(self) -> None:
        gl, acct = self.t["gl_journal"], self.t["gl_account"]
        by_journal = gl.groupby("journal_number")[["debit", "credit"]].sum()
        self.assertLess((by_journal["debit"] - by_journal["credit"]).abs().max(), 0.005)
        # every kind of journal, but a capital contribution only when a quarter end calls for one
        self.assertLessEqual(set(gl["journal_type"]), set(ledger.JOURNALS))
        self.assertLessEqual(set(ledger.JOURNALS) - {"Capital contribution"}, set(gl["journal_type"]))
        self.assertEqual(sorted(acct["account_number"]), [a[0] for a in ledger.ACCOUNTS])
        income = acct.loc[acct["financial_statement"] == "Income statement", "account_number"]
        new = [a for a in (4020, 4300, 5220, 5300, 5310, 6110, 6200, 6210) if a in set(income)]
        self.assertEqual(len(new), 8)
        left = gl[gl["account_number"].isin(new)].assign(v=gl["debit"] - gl["credit"]).groupby("account_number")["v"].sum()
        self.assertLess(left.abs().max(), 0.005)                        # every year is closed at 31 December 2026
        closing = gl[gl["journal_type"] == "Year-end closing"]
        self.assertTrue(set(new) <= set(closing["account_number"]))
        # the liabilities and receivables the extension adds never have the wrong sign at the valuation date
        balance = gl.assign(v=gl["debit"] - gl["credit"]).groupby("account_number")["v"].sum()
        for a in (2300, 2400, 2520):
            self.assertLess(balance[a], 0, a)
        self.assertGreaterEqual(balance[1310], 0)

    def test_the_bulk_reserve_is_a_plausible_size(self) -> None:
        est, gl = self.t["ibnr_estimate"], self.t["gl_journal"]
        last = est[est["accounting_period"] == est["accounting_period"].max()]
        this_year = last[last["accident_year"] == last["accident_year"].max()]
        share = last["ibnr_estimate"].sum() / this_year["earned_premium"].sum()
        self.assertTrue(0.02 < share < 0.15, share)                     # about 5% of a year's premium
        by_group = last.groupby("coverage_group")["ibnr_estimate"].sum()
        self.assertGreater(by_group["Injury"], by_group["Physical Damage"])              # the long tail holds most of it
        self.assertTrue((est["ibnr_estimate"] >= 0).all())
        # older accident years are more fully reported
        newest_first = last.sort_values("accident_year", ascending=False).groupby(["company_id", "coverage_group"])["percent_reported"]
        self.assertTrue(newest_first.apply(lambda s: s.is_monotonic_increasing).all())
        expense = gl[gl["account_number"] == 5220]
        self.assertGreater((expense["debit"] - expense["credit"])[expense["journal_type"] != "Year-end closing"].sum(), 0)

    def test_the_treaties_cede_what_their_terms_say(self) -> None:
        treaty, ces, rcv, pay = (self.t[k] for k in ("reinsurance_treaty", "reinsurance_cession", "reinsurance_recovery", "claim_payment"))
        self.assertEqual(sorted(treaty["treaty_id"]), sorted(f"{k}-{y}" for k in ("QS", "XOL") for y in range(2022, 2027)))
        xol = treaty[treaty["treaty_type"] == "Catastrophe Excess of Loss"]
        self.assertTrue(((xol["retention_amount"] / xol["subject_premium"]).between(0.02, 0.03)).all())
        self.assertTrue(((xol["limit_amount"] / xol["retention_amount"]).between(3.5, 4.5)).all())
        np.testing.assert_allclose(xol["annual_premium"], reinsurance.CAT_RATE_ON_LINE * xol["limit_amount"], atol=0.5)
        self.assertTrue(xol["subject_premium"].is_monotonic_increasing)                 # the book's premium grew every year
        quota = rcv.dropna(subset=["payment_id"]).merge(pay, on="payment_id")
        self.assertGreater(len(quota), 50)
        np.testing.assert_allclose(quota["recovery_amount"], 0.25 * quota["amount"], atol=0.0051)
        self.assertEqual(set(quota["company_id"]), {3})
        self.assertTrue((quota["recovery_amount"] < 0).any())            # salvage and subrogation are shared too
        storms = rcv.dropna(subset=["catastrophe_id"])
        for (event, tid), rows in storms.groupby(["catastrophe_id", "treaty_id"]):
            self.assertEqual(tid, "XOL-" + event[4:8])
            self.assertLessEqual(rows["recovery_amount"].sum(), float(xol.set_index("treaty_id").loc[tid, "limit_amount"]) + 0.005)
            self.assertGreater(rows["recovery_amount"].sum(), 0)
        # the year's catastrophe premium, and the quota share's 25% commission
        by_treaty = ces.groupby("treaty_id")[["ceded_premium", "ceding_commission"]].sum()
        np.testing.assert_allclose(by_treaty.loc[xol["treaty_id"], "ceded_premium"], xol["annual_premium"], atol=0.005)
        q = by_treaty[by_treaty.index.str.startswith("QS")]
        np.testing.assert_allclose(q["ceding_commission"], 0.25 * q["ceded_premium"], atol=0.07)

    def test_checks_catch_a_corrupted_record(self) -> None:
        t = self.t
        est, ces, rcv, treaty, gl = (t[k] for k in ("ibnr_estimate", "reinsurance_cession", "reinsurance_recovery",
                                                     "reinsurance_treaty", "gl_journal"))

        def bumped(table, row, col, by):
            out = table.copy()
            out.loc[row, col] += by
            return out

        row = est.index[est["ibnr_estimate"] > 0][5]
        got = self.with_(ibnr_estimate=bumped(est, row, "ibnr_estimate", 100.0))
        self.assertTrue(any(f.startswith("each IBNR estimate is earned premium x a priori loss ratio") for f in got), got)
        self.assertTrue(any(f.startswith("the bulk loss reserve in the ledger is ibnr_estimate") for f in got), got)
        # an estimate that knows a loss reported after its month end
        got = self.with_(ibnr_estimate=bumped(est, row, "reported_incurred", 5_000.0))
        self.assertTrue(any(f.startswith("an IBNR estimate uses only what its month end knew") for f in got), got)
        # a payment the quota share did not share in, and one shared at the wrong rate
        shared = rcv.index[rcv["payment_id"].notna()]
        label = "the quota share cedes its share of every payment and recovery"
        self.assertTrue(any(f.startswith(label) for f in self.with_(reinsurance_recovery=rcv.drop(shared[3]))))
        self.assertTrue(any(f.startswith(label) for f in self.with_(reinsurance_recovery=bumped(rcv, shared[3], "recovery_amount", 1.0))))
        # a catastrophe treaty that should have paid: with a retention of a dollar every event reaches the layer
        low = treaty.copy()
        low.loc[low["treaty_type"] == "Catastrophe Excess of Loss", "retention_amount"] = 1.0
        self.assertTrue(any(f.startswith("the catastrophe treaty pays each event's payments to date") for f in self.with_(reinsurance_treaty=low)))
        first = ces.index[ces["ceded_premium"] > 0][0]
        got = self.with_(reinsurance_cession=bumped(ces, first, "ceded_premium", 10.0))
        self.assertTrue(any(f.startswith("ceded premium: the quota share's is its share") for f in got), got)
        self.assertTrue(any(f.startswith("the reinsurance journals are the monthly accounts") for f in got), got)
        case = ces.index[ces["ceded_case_reserve"] > 0][0]
        got = self.with_(reinsurance_cession=bumped(ces, case, "ceded_case_reserve", 10.0))
        self.assertTrue(any(f.startswith("ceded reserves are the reinsurers' share of the reserves") for f in got), got)
        # a month's account left out altogether: its premium and its share of the reserves are missed
        got = self.with_(reinsurance_cession=ces.drop(case))
        self.assertTrue(any(f.startswith("ceded reserves are the reinsurers' share of the reserves") for f in got), got)
        self.assertTrue(any(f.startswith("the reinsurance journals are the monthly accounts") for f in got), got)
        late = ces.copy()
        late.loc[first, "settlement_date"] = "2022-03-01"
        self.assertTrue(any(f.startswith("the reinsurance journals are the monthly accounts") for f in self.with_(reinsurance_cession=late)))

        # a ledger entry off its rule, kept in balance: both lines of one journal moved by ten dollars
        def off(journal_type: str, debit_account: int, credit_account: int) -> pd.DataFrame:
            # (May 2024's, or the latest before it: in a book this small the claims department's salaries can leave a
            # company without cash to earn interest on)
            rows = gl[(gl["journal_type"] == journal_type) & (gl["accounting_period"] <= "2024-05")]
            number = rows.sort_values("accounting_period")["journal_number"].iloc[-1]
            out = gl.copy()
            out.loc[(out["journal_number"] == number) & (out["account_number"] == debit_account), "debit"] += 10
            out.loc[(out["journal_number"] == number) & (out["account_number"] == credit_account), "credit"] += 10
            return out

        for journal_type, debit, credit, label in (
                ("General expenses", 6200, 2300, "general expenses are one share of each month's earned premium"),
                ("Premium taxes", 6210, 2400, "premium tax is 0.5% of each month's premiums written"),
                ("Investment income", 1000, 4300, "investment income is each month's opening balance"),
                ("Bulk reserve changes", 5220, 2520, "the bulk loss reserve in the ledger is ibnr_estimate"),
                ("Reinsurance premiums ceded", 4020, 2600, "the reinsurance journals are the monthly accounts")):
            got = self.with_(gl_journal=off(journal_type, debit, credit))
            self.assertTrue(any(f.startswith(label) for f in got), (journal_type, got))

    def test_nothing_is_estimated_or_ceded_with_hindsight(self) -> None:
        """Rebuilt from only the rows dated by 30 June 2024, the bulk reserve, the reinsurance tables and the whole
        ledger to that date are what the full extract shows for it."""
        cut, month = "2024-06-30", "2024-06"
        t = validate.load(Path(self.tmp.name))
        tx = t["premium_transaction"]
        dated = {"premium_transaction": np.maximum(tx["effective_date"], tx["processed_date"]), "exposure": t["exposure"]["rating_date"],
                 "claim": t["claim"]["report_date"], "claim_feature": t["claim_feature"]["open_date"],
                 "claim_payment": t["claim_payment"]["payment_date"], "claim_reserve_transaction": t["claim_reserve_transaction"]["transaction_date"],
                 "billing_invoice": t["billing_invoice"]["issue_date"], "billing_receipt": t["billing_receipt"]["receipt_date"],
                 "catastrophe": t["catastrophe"]["event_date"], "claim_status_history": t["claim_status_history"]["status_date"],
                 "employee": t["employee"]["hire_date"]}
        then = {**t, **{name: t[name][(when <= cut).to_numpy()].reset_index(drop=True) for name, when in dated.items()}}
        then["billing_invoice"] = then["billing_invoice"].assign(
            write_off_date=lambda d: d["write_off_date"].where(d["write_off_date"] <= cut))
        then["employee"] = then["employee"].assign(termination_date=lambda d: d["termination_date"].where(d["termination_date"] <= cut))
        start = np.datetime64(self.summary["start"])
        day = int((np.datetime64(cut) - start).astype(int))
        cal = Calendar(start=start, valuation_day=day, horizon=day + 1)
        cfg = replace(self.cfg, valuation=cut)
        then.update(reserving.build(cfg, cal, then))
        then.update(reinsurance.build(cfg, cal, then))
        then.update(ledger.build(cfg, cal, then))

        def same(name: str, when: pd.Series, drop: list[str], sort: list[str]) -> None:
            full = t[name][(when <= (cut if when.str.len().max() == 10 else month)).to_numpy()]
            a, b = (d.drop(columns=drop).sort_values(sort).reset_index(drop=True) for d in (full, then[name]))
            self.assertEqual(len(a), len(b), name)
            for col in a.columns:
                if pd.api.types.is_float_dtype(a[col]) and pd.api.types.is_float_dtype(b[col]):
                    np.testing.assert_allclose(a[col], b[col].astype(float), atol=0.0051, err_msg=f"{name}.{col}")
                else:
                    self.assertTrue((a[col].astype("string").fillna("") == b[col].astype("string").fillna("")).all(), f"{name}.{col}")

        same("ibnr_estimate", t["ibnr_estimate"]["accounting_period"], ["ibnr_estimate_id"],
             ["accounting_period", "company_id", "coverage_group", "accident_year"])
        same("reinsurance_recovery", t["reinsurance_recovery"]["recovery_date"], ["recovery_id", "payment_id"],
             ["recovery_date", "treaty_id", "company_id", "catastrophe_id", "recovery_amount"])
        # (June's account is settled in July, after the cut: its settlement date is not yet known)
        same("reinsurance_cession", t["reinsurance_cession"]["accounting_period"], ["cession_id", "settlement_date"],
             ["accounting_period", "company_id", "treaty_id"])
        self.assertTrue(then["reinsurance_cession"].loc[then["reinsurance_cession"]["accounting_period"] == month, "settlement_date"].isna().all())
        self.assertEqual(sorted(then["reinsurance_treaty"]["treaty_year"].unique()), [2022, 2023, 2024])
        terms = ["treaty_id", "retention_amount", "limit_amount", "annual_premium", "subject_premium"]
        full = t["reinsurance_treaty"][t["reinsurance_treaty"]["treaty_year"] <= 2024][terms].reset_index(drop=True)
        pd.testing.assert_frame_equal(full, then["reinsurance_treaty"][terms].reset_index(drop=True))
        same("gl_journal", t["gl_journal"]["accounting_period"], ["journal_line_id"], ["journal_number", "account_number"])


class MidMonthValuationTest(unittest.TestCase):
    def test_a_valuation_inside_december_passes_and_leaves_the_last_accounts_open(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with contextlib.redirect_stdout(io.StringIO()):
                summary = generate(replace(C.Config(), n_policies=500, seed=11, valuation="2025-12-15", out_dir=Path(tmp)))
            t = validate.rebuild(validate.load(Path(tmp)), summary["start"], summary["valuation"])
            self.assertEqual(failures(t, summary["valuation"]), [])
            est, ces, gl = t["ibnr_estimate"], t["reinsurance_cession"], t["gl_journal"]
            self.assertEqual(est["evaluation_date"].max(), "2025-12-15")
            self.assertFalse((t["reinsurance_recovery"]["recovery_date"] > "2025-12-15").any())
            # November's accounts were settled on 15 December; December's are open
            self.assertTrue(ces.loc[ces["accounting_period"] == "2025-12", "settlement_date"].isna().all())
            self.assertTrue((ces.loc[ces["accounting_period"] == "2025-11", "settlement_date"] == "2025-12-15").all())
            # the premium tax of 2025 is not yet due, and that of 2024 was paid in March
            paid = gl[gl["journal_type"] == "Premium taxes paid"]
            self.assertEqual(sorted(paid["accounting_period"].unique()), ["2023-03", "2024-03", "2025-03"])
            # the year to date stays on the new income statement accounts
            ytd = gl[gl["account_number"].isin([4300, 6200, 6210]) & (gl["accounting_period"].str[:4] == "2025")]
            self.assertGreater((ytd["debit"] - ytd["credit"]).abs().sum(), 0)
            self.assertFalse(((gl["journal_type"] == "Year-end closing") & (gl["accounting_period"] == "2025-12")).any())


if __name__ == "__main__":
    unittest.main()
