"""The ledger fixes of the audit of v1.1.18: the claims department's salaries and benefits are adjusting expenses
(ledger.claims_staff_cost, shared by ledger.features_open); Lakefront Mutual pays capital into a company it owns when
a quarter end finds it writing more than three times its surplus (ledger.capital_needed, ledger.capital_given) and
carries the companies it owns at their surplus; and the bulk reserve's a priori loss ratio rests on a window of
accident months that rolls a month at a time (reserving.experience_weights), so it does not step each January.

Run with:  python -m unittest discover -s tests"""
from __future__ import annotations

import contextlib
import io
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import validate  # noqa: E402
from autoins import config as C  # noqa: E402
from autoins import ledger, reinsurance, reserving  # noqa: E402
from autoins.pipeline import generate  # noqa: E402
from autoins.refdata import Calendar  # noqa: E402

START = np.datetime64("2023-01-01")
DAY = lambda s: (pd.to_datetime(s).to_numpy().astype("M8[D]") - START).astype(np.int64)      # noqa: E731
# January to March 2023: each month's first and last day, its days and its year
FIRST, LAST, MONTH_DAYS, YEARS = np.array([0, 31, 59]), np.array([30, 58, 89]), np.array([31, 28, 31]), np.array([2023] * 3)


def fails(t: dict, valuation) -> list[str]:
    """The labels of the checks of validate.integrity_audit_v1118_ledger that fail outright on the tables t."""
    rep, out = validate.Report(calibrate=False), io.StringIO()
    with contextlib.redirect_stdout(out):
        validate.integrity_audit_v1118_ledger(rep, t, np.datetime64(valuation))
    return [line.split("[FAIL] ")[1] for line in out.getvalue().splitlines() if "[FAIL]" in line]


class RollingExperienceTest(unittest.TestCase):
    """reserving.experience_weights and a_priori: the a priori loss ratio's experience is the latest 36 accident months,
    each accident year weighted by its share of them (finding 3)."""

    def test_the_oldest_year_leaves_the_window_a_month_at_a_time(self) -> None:
        years = np.repeat([2022, 2023, 2024, 2025], 12)
        weights = lambda m: reserving.experience_weights(years[:m + 1], m)          # noqa: E731
        self.assertEqual(weights(35), {2022: 1.0, 2023: 1.0, 2024: 1.0})              # December 2024: three whole years
        self.assertAlmostEqual(weights(36)[2022], 11 / 12)                             # January 2025: one month gone
        self.assertEqual({y: w for y, w in weights(36).items() if y != 2022}, {2023: 1.0, 2024: 1.0, 2025: 1.0})
        self.assertAlmostEqual(weights(38)[2022], 9 / 12)                              # March: nine months of twelve
        self.assertEqual(weights(47)[2022], 0.0)                                       # December 2025: none
        # an extract that begins in July: its first year counts by its months in the extract
        late = np.repeat([2022, 2023, 2024, 2025], [6, 12, 12, 12])
        self.assertEqual(reserving.experience_weights(late[:30], 29), {2022: 1.0, 2023: 1.0, 2024: 1.0})
        self.assertAlmostEqual(reserving.experience_weights(late[:37], 36)[2022], 5 / 6)

    def test_a_priori_weighs_each_row_by_its_year(self) -> None:
        K, plan = reserving.CREDIBILITY_PREMIUM["Physical Damage"], reserving.PLAN_LOSS_RATIO["Physical Damage"]
        rows = [(2022, 1_000_000_00, 900_000_00, 1.0), (2023, 1_000_000_00, 600_000_00, 1.0)]
        got = reserving.a_priori("Physical Damage", rows, {2022: 0.25, 2023: 1.0})
        self.assertAlmostEqual(got, (0.25 * 900_000 + 600_000 + K * plan) / (0.25 * 1_000_000 + 1_000_000 + K), places=4)
        # without weights every row counts in full, as before; a year missing from the weights counts for nothing
        self.assertEqual(reserving.a_priori("Physical Damage", rows), reserving.a_priori("Physical Damage", rows, {2022: 1, 2023: 1}))
        self.assertEqual(reserving.a_priori("Physical Damage", rows, {2023: 1.0}), reserving.a_priori("Physical Damage", rows[1:]))

    def test_january_moves_the_a_priori_no_more_than_february_or_march(self) -> None:
        """A first accident year that ran at 90% and later ones at 60%: a window of calendar years would drop the
        first all at once in January 2025; the rolling window lets it go a twelfth a month."""
        V = int((np.datetime64("2025-03-31") - np.datetime64("2022-01-01")).astype(int))
        P = reserving.Periods(Calendar(start=np.datetime64("2022-01-01"), valuation_day=V, horizon=V + 1))
        n, g = P.n_months, reserving.GROUPS.index("Physical Damage")
        earned = np.full((1, len(reserving.GROUPS), n), 1_000_000_00, dtype=np.int64)
        known = np.zeros((1, len(reserving.GROUPS), n, n), dtype=np.int64)
        years = P.year_of(np.arange(n))
        for a in range(n):
            known[0, g, a, a:] = (0.9 if years[a] == 2022 else 0.6) * 1_000_000_00
        rows = lambda m: [r for r in reserving.estimate(P, earned, known, m) if r[1] == "Physical Damage"]   # noqa: E731
        prior = {m: rows(m)[0][5] for m in (35, 36, 37, 38)}                           # December 2024 to March 2025
        step = [prior[m] - prior[m - 1] for m in (36, 37, 38)]
        whole_years = reserving.a_priori("Physical Damage", [(r[2], r[3], r[4], r[6]) for r in rows(36) if r[2] >= 2023])
        self.assertLess(abs(step[0]), 0.15 * abs(whole_years - prior[35]))
        self.assertLess(max(map(abs, step)) / min(map(abs, step)), 1.2)


class ClaimsStaffCostTest(unittest.TestCase):
    """ledger.claims_staff_cost and ledger.features_open (finding 2)."""

    def test_a_month_is_a_twelfth_of_the_year_for_the_days_employed(self) -> None:
        emp = pd.DataFrame({"job_title": ["Claims Adjuster", "Claims Manager", "Claims Trainee"],
                            "hire_date": ["2022-06-01", "2023-01-16", "2023-02-01"],
                            "termination_date": [None, "2023-03-01", None]})
        cost = ledger.claims_staff_cost(emp, DAY, FIRST, LAST, MONTH_DAYS, YEARS)
        adjuster, manager = ledger.CLAIMS_STAFF_COST["Claims Adjuster"], ledger.CLAIMS_STAFF_COST["Claims Manager"]
        load = ledger.CLAIMS_STAFF_LOAD * ledger.CLAIMS_WAGE_LEVEL[2023]
        # January: the adjuster, and the manager from the 16th; February: all three (a title not listed is paid as an
        # adjuster; the manager's last day is the 28th); March: the two adjusters
        want = [(adjuster * 31 + manager * 16) / 31, adjuster * 2 + manager, adjuster * 2]
        np.testing.assert_allclose(cost, np.array(want) * load / 12 * 100, atol=1)
        # a year later the same people cost the year's pay level more; a later termination changes no month booked
        later = ledger.claims_staff_cost(emp, DAY, FIRST, LAST, MONTH_DAYS, np.array([2024] * 3))
        np.testing.assert_allclose(later, cost * ledger.CLAIMS_WAGE_LEVEL[2024] / ledger.CLAIMS_WAGE_LEVEL[2023], atol=1)
        gone = emp.assign(termination_date=[None, "2023-03-01", "2023-06-30"])
        np.testing.assert_array_equal(ledger.claims_staff_cost(gone, DAY, FIRST, LAST, MONTH_DAYS, YEARS), cost)

    def test_a_feature_counts_in_each_month_it_was_open(self) -> None:
        T = {"underwriting_company": pd.DataFrame({"company_id": [1, 2]}),
             "policy_term": pd.DataFrame({"policy_term_id": [10, 20], "company_id": [1, 2]}),
             "claim": pd.DataFrame({"claim_id": [100, 200, 300], "policy_term_id": [10, 10, 20]})}
        rows = [(1, 100, "2023-01-06", "Open"), (1, 100, "2023-02-10", "Closed"),
                (2, 200, "2023-01-11", "Open"), (2, 200, "2023-01-21", "Closed"), (2, 200, "2023-03-12", "Reopened"),
                (3, 300, "2023-02-20", "Open"),
                (5, 200, "2023-01-03", "Open"), (5, 200, "2023-01-05", "Closed"), (5, 200, "2023-01-25", "Reopened"),
                (5, 200, "2023-02-02", "Closed")]
        T["claim_status_history"] = pd.DataFrame(rows, columns=["claim_feature_id", "claim_id", "status_date", "status"]) \
            .assign(status_id=lambda d: np.arange(1, len(d) + 1))
        got = ledger.features_open(T, DAY, FIRST, LAST, 2)
        # feature 5, closed and reopened in January, counts once; feature 2 is closed all February
        np.testing.assert_array_equal(got, [[3, 2, 1], [0, 1, 1]])
        # rows dated after February change neither January nor February
        cut = {**T, "claim_status_history": T["claim_status_history"][T["claim_status_history"]["status_date"] <= "2023-02-28"]}
        np.testing.assert_array_equal(ledger.features_open(cut, DAY, FIRST[:2], LAST[:2], 2), got[:, :2])

    def test_the_cost_is_shared_to_the_cent(self) -> None:
        self.assertEqual(ledger.allocate(100, [1, 1, 1]).tolist(), [34, 33, 33])
        self.assertEqual(ledger.allocate(1_000_00, [3, 2, 1]).tolist(), [50_000, 33_333, 16_667])
        self.assertEqual(ledger.allocate(500, [0, 0, 0]).tolist(), [0, 0, 0])


class CapitalRuleTest(unittest.TestCase):
    """ledger.capital_needed and ledger.capital_given, in cents (finding 1)."""

    def test_a_company_above_three_times_is_brought_back_to_two_and_a_half(self) -> None:
        M = 1_000_000_00
        got = ledger.capital_needed([10.1 * M, 9 * M, 10 * M, 1 * M, 0], [3 * M, 3 * M, 3.3 * M, -0.5 * M, -0.2 * M])
        # 10.1M on 3M: 4.04M needed, 1.04M short, rounded up to 1.1M; exactly 3 times: nothing; 10M on 3.3M: 0.7M
        # exactly; no surplus: what 2.5 times needs on top of the deficit
        self.assertEqual(got.tolist(), [110_000_000, 0, 70_000_000, 90_000_000, 20_000_000])

    def test_the_parent_gives_what_it_can_spare(self) -> None:
        M = 1_000_000_00
        need = np.array([0, 110_000_000, 30_000_000])
        self.assertEqual(ledger.capital_given(need, 5 * M, 5 * M).tolist(), need.tolist())
        # 1.05M to spare: 1.0M shared in proportion to the needs, each share rounded down to $100,000
        self.assertEqual(ledger.capital_given(need, 1.05 * M, 5 * M).tolist(), [0, 70_000_000, 20_000_000])
        self.assertEqual(ledger.capital_given(need, 5 * M, 0.25 * M).tolist(), [0, 10_000_000, 0])     # its cash
        self.assertEqual(ledger.capital_given(need, -1 * M, 5 * M).tolist(), [0, 0, 0])


class GeneratedBookTest(unittest.TestCase):
    """A generated book: the checks pass, catch what they should, and every contribution is decided on its quarter
    end's balances alone. In a book this small the claims department (at least two adjusters and a supervisor in each
    of six offices) costs more than the premium can carry, and the companies soon run out of surplus; with it at a
    tenth of its cost, about its weight in a book of the default size, the rule is exercised over the whole extract."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.TemporaryDirectory()
        cls.cfg = replace(C.Config(), n_policies=1200, seed=11, out_dir=Path(cls.tmp.name))
        with contextlib.redirect_stdout(io.StringIO()):
            cls.summary = generate(cls.cfg)
        cls.raw = validate.load(Path(cls.tmp.name))
        cls.start = np.datetime64(cls.summary["start"])
        cls.t = validate.rebuild(cls.raw, cls.summary["start"], cls.summary["valuation"])
        with cls.lean():
            built = ledger.build(cls.cfg, cls.calendar(cls.summary["valuation"]), cls.raw)
        cls.lean_t = {**cls.t, **built}

    @classmethod
    def tearDownClass(cls) -> None:
        cls.tmp.cleanup()

    @staticmethod
    def lean():
        load = ledger.CLAIMS_STAFF_LOAD / 10
        stack = contextlib.ExitStack()
        stack.enter_context(mock.patch.object(ledger, "CLAIMS_STAFF_LOAD", load))
        stack.enter_context(mock.patch.object(validate, "CLAIMS_STAFF_LOAD", load))
        return stack

    @classmethod
    def calendar(cls, valuation: str) -> Calendar:
        day = int((np.datetime64(valuation) - cls.start).astype(int))
        return Calendar(start=cls.start, valuation_day=day, horizon=day + 1)

    def lean_fails(self, **changed) -> list[str]:
        with self.lean():
            return fails({**self.lean_t, **changed}, self.summary["valuation"])

    def contributions(self, gl: pd.DataFrame) -> pd.DataFrame:
        cc = gl[(gl["journal_type"] == "Capital contribution") & (gl["account_number"] == 3010)]
        return cc.assign(amount=cc["credit"] - cc["debit"])[["accounting_period", "company_id", "amount"]].reset_index(drop=True)

    def test_checks_pass(self) -> None:
        self.assertEqual(fails(self.t, self.summary["valuation"]), [])
        self.assertEqual(self.lean_fails(), [])
        gl = self.lean_t["gl_journal"]
        paid = self.contributions(gl)
        self.assertGreaterEqual(len(paid), 3)
        self.assertTrue((paid["amount"] % ledger.CAPITAL_UNIT == 0).all() and (paid["amount"] > 0).all())
        self.assertNotIn(2, set(paid["company_id"]))                     # the parent pays; it is paid nothing
        # the parent's surplus is not moved by what it pays: its cash goes into its investment in the companies
        cc = gl[(gl["journal_type"] == "Capital contribution") & (gl["company_id"] == 2)]
        self.assertEqual(set(cc["account_number"]), {1000, 1400})
        self.assertAlmostEqual(float((cc["debit"] - cc["credit"]).sum()), 0.0, places=2)
        # every journal balances, and the claims department is booked every month (to the companies with claims open)
        by_journal = gl.groupby("journal_number")[["debit", "credit"]].sum()
        self.assertLess((by_journal["debit"] - by_journal["credit"]).abs().max(), 0.005)
        staff = gl[gl["journal_type"] == "Claims staff expenses"]
        self.assertEqual(staff["accounting_period"].nunique(), 60)
        self.assertEqual(set(staff["account_number"]), {1000, 5120})

    def test_checks_catch_a_corrupted_record(self) -> None:
        gl, emp = self.lean_t["gl_journal"], self.lean_t["employee"]

        def off(journal_type: str, company: int, debit_account: int, credit_account: int, by: float) -> pd.DataFrame:
            """Both sides of one company's journal of the type moved by the same amount, so it still balances."""
            rows = gl[(gl["journal_type"] == journal_type) & (gl["company_id"] == company)]
            number = rows["journal_number"].iloc[len(rows) // 2]
            out = gl.copy()
            out.loc[(out["journal_number"] == number) & (out["account_number"] == debit_account), "debit"] += by
            out.loc[(out["journal_number"] == number) & (out["account_number"] == credit_account), "credit"] += by
            return out

        staff = "the claims department's salaries and benefits are an adjusting expense each month"
        capital = "Lakefront Mutual pays capital into a company it owns when a quarter end finds it"
        carried = "Lakefront Mutual carries the companies it owns at their surplus at every month end"
        for got, label in ((self.lean_fails(gl_journal=off("Claims staff expenses", 1, 5120, 1000, 10.0)), staff),
                           (self.lean_fails(employee=emp.drop(emp.index[3])), staff),
                           (self.lean_fails(employee=emp.assign(job_title=emp["job_title"].replace("Claims Adjuster", "Claims Manager"))), staff),
                           (self.lean_fails(gl_journal=off("Capital contribution", 3, 1000, 3010, 100_000.0)), capital),
                           (self.lean_fails(gl_journal=off("Change in carrying value of affiliates", 2, 1400, 3020, 10.0)), carried)):
            self.assertTrue(any(f.startswith(label) for f in got), (label, got))
        # a contribution paid a month late
        paid = self.contributions(gl).iloc[0]
        moved = gl["journal_type"].eq("Capital contribution") & gl["accounting_period"].eq(paid["accounting_period"])
        late = str(pd.Period(paid["accounting_period"], "M") + 1)
        self.assertTrue(any(f.startswith(capital) for f in self.lean_fails(gl_journal=gl.assign(
            accounting_period=gl["accounting_period"].where(~moved, late)))))

    def test_contributions_are_decided_without_hindsight(self) -> None:
        """Rebuilt from only the rows dated by a quarter end whose balances call for a contribution, and by the end of
        the month it is paid in, the ledger to that date is the full extract's: the contribution is not yet known at
        the first and is the same at the second."""
        full = self.lean_t["gl_journal"]
        paid = self.contributions(full)
        later = paid[paid["accounting_period"] >= "2023-01"]
        self.assertGreater(len(later), 0)
        month = later["accounting_period"].iloc[0]
        quarter_end = (pd.Period(month, "M") - 1).end_time.strftime("%Y-%m-%d")
        t = self.raw
        tx = t["premium_transaction"]
        dated = {"premium_transaction": np.maximum(tx["effective_date"], tx["processed_date"]), "exposure": t["exposure"]["rating_date"],
                 "claim": t["claim"]["report_date"], "claim_feature": t["claim_feature"]["open_date"],
                 "claim_payment": t["claim_payment"]["payment_date"], "claim_reserve_transaction": t["claim_reserve_transaction"]["transaction_date"],
                 "billing_invoice": t["billing_invoice"]["issue_date"], "billing_receipt": t["billing_receipt"]["receipt_date"],
                 "catastrophe": t["catastrophe"]["event_date"], "claim_status_history": t["claim_status_history"]["status_date"],
                 "employee": t["employee"]["hire_date"]}
        for cut in (quarter_end, pd.Period(month, "M").end_time.strftime("%Y-%m-%d")):
            then = {**t, **{name: t[name][(when <= cut).to_numpy()].reset_index(drop=True) for name, when in dated.items()}}
            then["billing_invoice"] = then["billing_invoice"].assign(write_off_date=lambda d: d["write_off_date"].where(d["write_off_date"] <= cut))
            then["employee"] = then["employee"].assign(termination_date=lambda d: d["termination_date"].where(d["termination_date"] <= cut))
            cal, cfg = self.calendar(cut), replace(self.cfg, valuation=cut)
            then.update(reserving.build(cfg, cal, then))
            then.update(reinsurance.build(cfg, cal, then))
            with self.lean():
                then.update(ledger.build(cfg, cal, then))
            a, b = (d[d["accounting_period"] <= cut[:7]].drop(columns=["journal_line_id"])
                    .sort_values(["journal_number", "account_number"]).reset_index(drop=True) for d in (full, then["gl_journal"]))
            self.assertEqual(len(a), len(b), cut)
            for col in a.columns:
                if pd.api.types.is_float_dtype(a[col]):
                    np.testing.assert_allclose(a[col], b[col].astype(float), atol=0.0051, err_msg=f"{cut} {col}")
                else:
                    self.assertTrue((a[col].astype("string") == b[col].astype("string")).all(), f"{cut} {col}")
            known = self.contributions(then["gl_journal"])
            self.assertEqual(month in set(known["accounting_period"]), cut[:7] == month, cut)


if __name__ == "__main__":
    unittest.main()
