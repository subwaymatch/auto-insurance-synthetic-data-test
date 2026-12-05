"""The claim fixes of the audit of v1.1.18 -> v1.1.19: an injury reserve on an at-fault crash follows an attorney's
letter, a suit or a payment (finding 5); a claim denied at the desk opens on its coverage's ordinary reserve (finding
7); the other insurer tenders its limit on an underinsured motorist feature after the feature opens and before the
company pays (finding 8); claimants' ages are drawn the same way in every year (finding 12); claims and features of a
day are numbered in no order of peril or coverage (finding 16); a special investigations file goes only to someone at
work that day and the next (finding 18); and an open total loss shows the company's findings only once the car has been
valued (finding 22).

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
from autoins import claim_files, claims, payments  # noqa: E402
from autoins import config as C  # noqa: E402
from autoins.pipeline import generate  # noqa: E402
from autoins.refdata import Calendar  # noqa: E402

CAL = Calendar(start=np.datetime64("2022-01-01"), valuation_day=1500, horizon=1501)


class ConstantsTest(unittest.TestCase):
    """validate.py keeps its own copies of the rules it checks."""

    def test_the_validator_agrees_with_the_generator(self) -> None:
        self.assertEqual(validate.CLAIMANT_MIN_AGE, claim_files.CLAIMANT_MIN_AGE)
        self.assertEqual(validate.CLAIMANT_MAX_AGE, max(b[1] for b in payments.CLAIMANT_AGE_BANDS))
        self.assertEqual(validate.PRESENTATION_REVIEW_BUSINESS_DAYS, claims.PRESENTATION_REVIEW_BUSINESS_DAYS)


class PresentationTest(unittest.TestCase):
    """claims._presentation: an attorney's letter on an at-fault crash's injury feature brings the review that raises
    the reserve within PRESENTATION_REVIEW_BUSINESS_DAYS, and a precautionary feature whose claimant is represented is
    not cut to the nominal reserve (finding 5)."""

    n = 400

    def features(self, letter: int) -> tuple[pd.DataFrame, np.ndarray]:
        n, od = self.n, 100
        nominal = np.arange(n) < n // 2                  # half precautionary, half pursued
        f = pd.DataFrame(dict(cvg="BI", at_fault=True, denied=False, nominal=nominal, open_day=od, notice=od,
                              paid=np.where(nominal, 0.0, 9_000.0), attorney_day=od + letter, suit_day=claims.NO_DAY))
        return f, np.full(n, od + 400)

    def test_a_letter_raises_the_reserve_within_days(self) -> None:
        f, settled = self.features(letter=12)
        start, end, change, cut, raised = claims._presentation(f, settled, CAL, np.random.default_rng(3))
        pursued = ~f.nominal.to_numpy()
        up = raised & pursued
        self.assertGreater(int(up.sum()), 0)
        by = CAL._offset(np.full(self.n, 112), claims.PRESENTATION_REVIEW_BUSINESS_DAYS)
        self.assertTrue((end[up] <= by[up]).all())
        self.assertTrue((end[up] >= 112).all())

    def test_a_represented_precaution_is_not_cut(self) -> None:
        f, settled = self.features(letter=5)              # represented before any cut could come
        start, end, change, cut, raised = claims._presentation(f, settled, CAL, np.random.default_rng(3))
        prec = f.nominal.to_numpy()
        self.assertFalse(cut[prec].any())
        # one opened on the formula reserve stays on it; one opened on the nominal reserve is raised within days of the
        # letter
        formula = prec & (start == claims.NEVER)
        opened_nominal = prec & ~formula
        self.assertGreater(int(formula.sum()), 0)
        self.assertGreater(int(opened_nominal.sum()), 0)
        by = CAL._offset(np.full(self.n, 105), claims.PRESENTATION_REVIEW_BUSINESS_DAYS)
        self.assertTrue(raised[opened_nominal].all())
        self.assertTrue((end[opened_nominal] <= by[opened_nominal]).all())

    def test_without_a_letter_some_are_cut(self) -> None:
        f, settled = self.features(letter=0)
        f["attorney_day"] = claims.NO_DAY
        start, end, change, cut, raised = claims._presentation(f, settled, CAL, np.random.default_rng(3))
        self.assertGreater(int(cut[f.nominal.to_numpy()].sum()), 0)


class TenderTest(unittest.TestCase):
    """claims.tender_days: the at-fault driver's insurer tenders its limit on an underinsured motorist feature on a
    business day after the feature opens and before the company's first loss payment; other features get none
    (finding 8)."""

    def test_between_the_opening_and_the_first_payment(self) -> None:
        n = 200
        od = 100 + np.arange(n)
        f = pd.DataFrame(dict(fid=np.arange(n), cvg=np.where(np.arange(n) % 4 == 0, "PD", "UM"),
                              um_type=np.where(np.arange(n) % 4 == 0, None, "Underinsured"),
                              open_day=od, close_day=od + 300))
        pay = pd.DataFrame(dict(fid=np.arange(n), kind="Loss", amount=5_000.0, day=od + 60 + np.arange(n) % 90))
        day = claims.tender_days(f, pay, CAL, np.random.default_rng(5))
        uim = f.cvg.to_numpy() == "UM"
        self.assertTrue((day[~uim] == claims.NO_DAY).all())
        self.assertTrue((day[uim] >= od[uim]).all())
        self.assertTrue((day[uim] < pay.day.to_numpy()[uim]).all())
        self.assertTrue(CAL.is_business(day[uim]).all())
        self.assertGreater(float(np.median(day[uim] - od[uim])), 7)         # weeks after the opening, not days


class ClaimantAgeTest(unittest.TestCase):
    """payments.claimant_age: claimants' ages at their first loss, 16 to 90, drawn the same way whatever the year, so the
    claimants of 2026 are no older than those of 2022 (finding 12)."""

    def test_ages_in_range_and_monotone(self) -> None:
        u = np.linspace(0, 1, 10_001)
        age = payments.claimant_age(u)
        self.assertGreaterEqual(float(age.min()), 16.0)
        self.assertLessEqual(float(age.max()), 90.0)
        self.assertTrue((np.diff(age) >= 0).all())
        self.assertGreater(float(((age >= 16) & (age < 20)).mean()), 0.03)          # teenagers among them
        self.assertTrue(38 <= float(age.mean()) <= 46)


class SiuHolderTest(unittest.TestCase):
    """claim_files._siu_holder: a file goes to an SIU investigator at work on the referral day and the next business
    day (someone on their last day takes no new file), and is handed over when its investigator leaves (finding 18)."""

    emp = pd.DataFrame(dict(emp=[1, 2, 3], title=["SIU Investigator", "SIU Investigator", "Claims Manager"],
                            start=[0, 0, 0], end=[100, -1, -1]))

    def holder(self, day: int, until: int) -> int:
        return claim_files._siu_holder(CAL, self.emp, day, until, 0.0, np.zeros(claim_files.SIU_MAX_HANDOVERS), 10 ** 9)

    def test_no_new_file_on_a_last_day(self) -> None:
        last = int(CAL.prev_business(99))
        self.assertEqual(self.holder(last, last + 10), 2)

    def test_a_leaver_hands_the_file_over(self) -> None:
        self.assertEqual(self.holder(10, 50), 1)          # closed before the investigator leaves
        self.assertEqual(self.holder(10, 200), 2)         # open past it: handed to the one still there


class BookTest(unittest.TestCase):
    """A small book: the checks of validate.integrity_audit_v1119_claims pass on it, and fail on the defects found."""

    REPRESENTED = "an injury feature on an at-fault crash is raised off the nominal reserve"
    DENIED = "a claim denied at the desk opens on its coverage's ordinary reserve"
    FRESH = "an open total loss opened too recently to have been valued"

    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.TemporaryDirectory()
        cfg = replace(C.Config(), n_policies=3000, seed=31, out_dir=Path(cls.tmp.name))
        cls.summary = generate(cfg)
        cls.t = validate.rebuild(validate.load(cfg.out_dir), cls.summary["start"], cls.summary["valuation"])
        cls.valuation = np.datetime64(cls.summary["valuation"])
        cls.V = str(pd.Timestamp(cls.valuation).date())

    @classmethod
    def tearDownClass(cls) -> None:
        cls.tmp.cleanup()

    def tables(self) -> dict:
        return {k: v.copy() for k, v in self.t.items()}

    def failed(self, t: dict, strict: bool = False) -> list[str]:
        rep, out = validate.Report(calibrate=strict), io.StringIO()
        with contextlib.redirect_stdout(out):
            validate.integrity_audit_v1119_claims(rep, t, self.valuation)
        return [line.split("] ", 1)[1].split(":")[0] for line in out.getvalue().splitlines() if "[FAIL]" in line]

    def has(self, failures: list[str], label: str) -> bool:
        return any(f.startswith(label) for f in failures)

    def test_the_checks_pass(self) -> None:
        self.assertEqual(self.failed(self.t, strict=True), [])

    def test_a_represented_claim_left_on_the_nominal_reserve_fails(self) -> None:
        t = self.tables()
        clm, feat, res, pay = t["claim"], t["claim_feature"], t["claim_reserve_transaction"], t["claim_payment"]
        bi = feat[(feat["coverage_code"] == "BI") & feat["attorney_date"].notna()].merge(
            clm.loc[clm["cause_of_loss"].isin(["AF_MV", "AF_SV"]) & clm["denial_reason"].isna(), ["claim_id"]], on="claim_id")
        bi = bi[bi["attorney_date"] >= bi["open_date"]]
        if bi.empty:
            self.skipTest("no represented at-fault injury feature in this book")
        fid = int(bi["claim_feature_id"].iloc[0])
        # left open, unpaid and on the nominal reserve throughout
        t["claim_payment"] = pay[pay["claim_feature_id"] != fid]
        feat.loc[feat["claim_feature_id"] == fid, ["feature_status", "close_date"]] = ["Open", None]
        loss = (res["claim_feature_id"] == fid) & (res["reserve_type"] == "Loss")
        res.loc[loss, "outstanding_reserve"] = 2_500.0
        self.assertTrue(self.has(self.failed(t), self.REPRESENTED))

    def test_denied_claims_on_one_reserve_fail(self) -> None:
        t = self.tables()
        clm, feat, res = t["claim"], t["claim_feature"], t["claim_reserve_transaction"]
        den = feat[feat["claim_id"].isin(clm.loc[clm["denial_reason"].notna(), "claim_id"])]
        n = den.groupby("coverage_code").size()
        if n.empty or n.max() < 10:
            # (a small book has few denials: give one coverage's features enough denied claims to judge)
            cvg = feat.loc[feat["coverage_code"] == "COLL"]
            ids = cvg["claim_id"].drop_duplicates().iloc[:12]
            clm.loc[clm["claim_id"].isin(ids), "denial_reason"] = "Policy Exclusion"
            den = feat[feat["claim_id"].isin(ids) & (feat["coverage_code"] == "COLL")]
        cvg = n.idxmax() if len(n) and n.max() >= 10 else "COLL"
        fids = den.loc[den["coverage_code"] == cvg, "claim_feature_id"]
        first = res[res["claim_feature_id"].isin(fids) & (res["reserve_type"] == "Loss")].sort_values(
            ["transaction_date", "reserve_transaction_id"]).groupby("claim_feature_id").head(1).index
        res.loc[first, "outstanding_reserve"] = 250.0
        self.assertTrue(self.has(self.failed(t), self.DENIED))

    def test_a_fresh_total_loss_shown_kept_fails(self) -> None:
        t = self.tables()
        feat, pay = t["claim_feature"], t["claim_payment"]
        tl = feat[(feat["total_loss"] == "Y") & feat["coverage_code"].isin(["COLL", "COMP"])]
        self.assertGreater(len(tl), 0)
        i = tl.index[0]
        fid = int(feat.loc[i, "claim_feature_id"])
        # opened on the valuation date itself, still open and unpaid, and already shown as kept by the owner
        feat.loc[i, ["open_date", "feature_status", "close_date", "owner_retained_salvage"]] = [self.V, "Open", None, "Y"]
        t["claim_payment"] = pay[pay["claim_feature_id"] != fid]
        self.assertTrue(self.has(self.failed(t), self.FRESH))


if __name__ == "__main__":
    unittest.main()
