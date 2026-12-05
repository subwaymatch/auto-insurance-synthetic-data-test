"""Run with:  python -m unittest discover tests"""
from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import shutil
import sqlite3
import sys
import tempfile
import unittest
import zipfile
from dataclasses import replace
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import release_formats  # noqa: E402
import validate  # noqa: E402
from autoins import config as C  # noqa: E402
from autoins import billing, claims, identifiers, ledger, market, names, payments, population, quotes, rating, refdata, schema, simulate, tables, telematics, truth  # noqa: E402
from autoins.claims import SUIT_LIMIT_DAYS, chargeable_days, litigation_timeline  # noqa: E402
from autoins.pipeline import generate  # noqa: E402
from autoins.refdata import Calendar  # noqa: E402


# The seed of the 3,000-policy book the write-off and renewal fixtures are found in (WriteOffChronologyTest,
# PairedRenewalTest). They need rare cases (an owner who kept a wreck on a one-car, paid-in-full policy that renewed; a
# last-car cancellation reported between the offer and the renewal date, and one in the telematics program), so a
# change to the model that moves the draws can leave a seed without one: pick the next seed that has them all.
FIXTURE_SEED = 19


class GeneratorTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.TemporaryDirectory()
        root = Path(cls.tmp.name)
        base = replace(C.Config(), n_policies=1500)
        cls.a = generate(replace(base, seed=11, out_dir=root / "a"))
        cls.b = generate(replace(base, seed=11, out_dir=root / "b"))
        cls.c = generate(replace(base, seed=12, out_dir=root / "c"))
        cls.root = root

    @classmethod
    def tearDownClass(cls) -> None:
        cls.tmp.cleanup()

    def read(self, name: str) -> pd.DataFrame:
        """A table of run "a", with the totals an analyst works out from its records (validate.rebuild)."""
        if not hasattr(type(self), "tables"):
            type(self).tables = validate.rebuild(validate.load(self.root / "a"), self.a["start"], self.a["valuation"])
        return type(self).tables[name].copy()

    def test_same_seed_is_byte_identical(self) -> None:
        files = sorted(p.relative_to(self.root / "a") for p in (self.root / "a").rglob("*") if p.is_file())
        self.assertGreater(len(files), 20)
        for f in files:
            self.assertEqual((self.root / "a" / f).read_bytes(), (self.root / "b" / f).read_bytes(), f"{f} differs")

    def test_different_seed_changes_the_data(self) -> None:
        self.assertNotEqual(self.a["content_hash"], self.c["content_hash"])

    def test_claims_fall_inside_their_policy_term(self) -> None:
        clm, term = self.read("claim"), self.read("policy_term")
        m = clm.merge(term, on="policy_term_id")
        end = m["cancel_date"].fillna(m["expiration_date"])
        self.assertTrue(((m["loss_date"] >= m["effective_date"]) & (m["loss_date"] < end)).all())
        self.assertTrue((clm["report_date"] >= clm["loss_date"]).all())
        self.assertTrue((clm["loss_date"] <= self.a["valuation"]).all())

    def test_the_extract_opens_with_the_claims_then_open(self) -> None:
        """Claims from accidents before the start come from the in-force book's current term, and each was still
        open on the start date or had something happen on it later; a claim settled and closed before then is not
        in the extract."""
        clm, term, pay = self.read("claim"), self.read("policy_term"), self.read("claim_payment")
        early = clm[clm["loss_date"] < self.a["start"]].merge(term[["policy_term_id", "effective_date", "expiration_date"]],
                                                                 on="policy_term_id")
        self.assertGreater(len(early), 0)
        self.assertTrue(((early["effective_date"] < self.a["start"]) & (early["expiration_date"] > self.a["start"])).all())
        later_pay = pay[pay["payment_date"] >= self.a["start"]].groupby("claim_id").size()
        active = (early["report_date"] >= self.a["start"]) | early["close_date"].isna() | (early["close_date"] >= self.a["start"]) \
            | early["claim_id"].isin(later_pay.index)
        self.assertTrue(active.all())

    def test_premium_and_exposure_are_sane(self) -> None:
        risk = self.read("exposure")
        self.assertTrue((risk["total_premium"] > 0).all())
        self.assertTrue((risk["earned_premium"] <= risk["total_premium"] + 0.01).all())
        self.assertTrue(risk["earned_exposure"].between(0, 1.01).all())

    def test_record_level_integrity_checks_pass(self) -> None:
        """The validator's lifecycle, timing, date, premium and payment checks all hold."""
        t = {n: self.read(n) for n in ("exposure", "policy_term", "policy", "insured_vehicle",
                                       "driver", "claim", "claim_feature", "claim_payment",
                                       "driver_incident")}
        start = np.datetime64(self.a["start"])
        r_start = np.maximum(pd.to_datetime(t["exposure"]["coverage_start_date"]).to_numpy(), start)
        r_end = r_start + np.round(t["exposure"]["earned_exposure"].to_numpy() * 365.25).astype("timedelta64[D]")
        rep, out = validate.Report(), io.StringIO()
        with contextlib.redirect_stdout(out):
            validate.integrity_links(rep, t["exposure"], t["policy_term"], t["insured_vehicle"], t["driver"], t["claim"],
                                     t["claim_feature"], t["claim_payment"], self.read("claim_reserve_transaction"))
            validate.integrity_lifecycle(rep, *t.values(), r_start, r_end, self.a["valuation"])
            validate.integrity_claims_and_quotes(rep, t["policy_term"], t["insured_vehicle"], t["claim"],
                                                 t["claim_feature"], self.read("claim_reserve_transaction"), self.read("quote"))
            validate.integrity_limits(rep, t["claim_feature"].merge(
                t["claim"][["claim_id", "exposure_id", "cause_of_loss"]], on="claim_id").merge(t["exposure"], on="exposure_id"))
        self.assertEqual(rep.failures, 0, out.getvalue())

    def test_fault_deductible_and_repair_checks_pass(self) -> None:
        """The share of fault ties to the money, a subrogated deductible is passed on to the insured, and a car in the
        shop has no crash (validate.integrity_claim_economics); the run has cases of each."""
        t = {n: self.read(n) for n in ("claim", "claim_feature", "claim_payment", "exposure")}
        rep, out = validate.Report(), io.StringIO()
        with contextlib.redirect_stdout(out):
            validate.integrity_claim_economics(rep, t, self.a["valuation"])
        self.assertEqual(rep.failures, 0, out.getvalue())
        pay, clm, feat = t["claim_payment"], t["claim"], t["claim_feature"]
        back = pay[pay["transaction_type"] == "Deductible Reimbursement"]
        self.assertGreater(len(back), 10)
        self.assertTrue((back["payment_type"] == "Loss").all() and (back["payee_type"] == "Insured").all())
        # the recovery banked that day holds the deductible share, and is numbered before the payment that passes it on
        rec = pay[pay["payment_type"] == "Subrogation Recovery"].merge(
            back[["claim_feature_id", "payment_date", "payment_id", "amount"]], on=["claim_feature_id", "payment_date"],
            suffixes=("", "_back"))
        self.assertEqual(len(rec), len(back))
        self.assertTrue((rec["payment_id"] < rec["payment_id_back"]).all())
        self.assertTrue((-rec["amount"] > rec["amount_back"]).all())
        # a shared fault: some liability paid at under 100%, and some subrogation on a crash partly the insured's
        shared = clm[clm["insured_fault_pct"].between(1, 99)]
        self.assertGreater((shared["at_fault"] == "Y").sum(), 20)
        got = feat.loc[feat["subrogation_recovery"] > 0, "claim_id"]
        self.assertTrue((clm.loc[clm["claim_id"].isin(got), "insured_fault_pct"].fillna(0) <= 50).all())

    def test_vehicle_catalogue_and_telematics_checks_pass(self) -> None:
        """Every vehicle points to a make, model and model year; telematics discounts follow the published rules."""
        risk, term, veh, clm = self.read("exposure"), self.read("policy_term"), self.read("insured_vehicle"), self.read("claim")
        vmy = self.read("vehicle_model_year")
        rep, out = validate.Report(), io.StringIO()
        with contextlib.redirect_stdout(out):
            validate.integrity_vehicles(rep, vmy, veh, risk, clm)
            validate.integrity_telematics(rep, self.read("telematics_enrollment"), self.read("telematics_score"), risk, term,
                                          pd.Timestamp(self.a["valuation"]))
        self.assertEqual(rep.failures, 0, out.getvalue())
        self.assertGreater(len(vmy), 5000)                       # the full catalogue, not just the models insured
        self.assertGreater((risk["telematics_enrolled"] == "Y").mean(), 0.02)

    def test_names_follow_the_household_and_race_is_only_in_the_answer_key(self) -> None:
        drv, truth_ = self.read("driver"), pd.read_csv(self.root / "a" / "answer_key" / "driver_truth.csv")
        published = [pd.read_csv(p, nrows=0).columns for p in (self.root / "a").glob("*.csv")]
        self.assertFalse(any("race" in c for cols in published for c in cols))
        self.assertEqual(set(truth_["race_ethnicity"]) <= set(names.GROUP_LABELS), True)
        adults = set(zip(drv.loc[drv["driver_role"] != "Child", "policy_id"], drv.loc[drv["driver_role"] != "Child", "last_name"]))
        kids = drv[drv["driver_role"] == "Child"]
        apart = kids[[k not in adults for k in zip(kids["policy_id"], kids["last_name"])]]
        # a child shares an adult's surname, unless their mother has since married and taken her husband's
        ni = drv[drv["driver_role"] == "Named Insured"].drop_duplicates("policy_id").set_index("policy_id")
        husband = drv[(drv["driver_role"] == "Spouse") & (drv["gender"] == "M")].drop_duplicates("policy_id", keep="last").set_index("policy_id")
        p_ = apart["policy_id"]
        self.assertTrue(((ni["gender"].reindex(p_) == "F").to_numpy() & (husband["added_date"].reindex(p_) >= self.a["start"]).to_numpy()
                         & (ni["last_name"].reindex(p_) == husband["last_name"].reindex(p_)).to_numpy()).all())

    def test_checks_catch_a_corrupted_record(self) -> None:
        """Negative controls: each record-level check passes on the data and fails when one record is made wrong
        (a check that cannot fail proves nothing)."""
        def failed(fn, *args) -> list:
            rep, out = validate.Report(), io.StringIO()
            with contextlib.redirect_stdout(out):
                fn(rep, *args)
            return [line.split("] ", 1)[1].split(":")[0] for line in out.getvalue().splitlines() if "[FAIL]" in line]

        names = ("exposure", "policy_term", "insured_vehicle", "driver", "claim", "claim_feature", "claim_payment",
                 "claim_reserve_transaction", "billing_invoice", "billing_receipt", "premium_transaction", "policy")
        t = {n: self.read(n) for n in names}
        links = lambda **x: failed(validate.integrity_links, *[x.get(n, t[n]) for n in names[:8]])
        payees = lambda **x: failed(validate.integrity_payees, *[x.get(n, t[n]) for n in
                                                                  ("claim_payment", "claim", "claim_feature", "insured_vehicle", "driver")])
        billing = lambda **x: failed(validate.integrity_billing, *[x.get(n, t[n]) for n in
                                                                   ("billing_invoice", "billing_receipt", "policy_term",
                                                                    "premium_transaction", "policy")], self.a["valuation"])
        self.assertEqual(links() + payees() + billing(), [])
        clm, pay, feat, veh, drv = t["claim"], t["claim_payment"], t["claim_feature"], t["insured_vehicle"], t["driver"]

        # a claim pointing at another (existing) policy; a payment filed under another claim than its feature's
        bad = clm.copy()
        bad.loc[0, "policy_id"] = bad.loc[bad["policy_id"] != bad.loc[0, "policy_id"], "policy_id"].iloc[0]
        self.assertEqual(links(claim=bad), ["claim policy, term, vehicle and model year match the risk row"])
        bad = pay.copy()
        bad.loc[0, "claim_id"] = bad.loc[bad["claim_id"] != bad.loc[0, "claim_id"], "claim_id"].iloc[0]
        self.assertEqual(links(claim_payment=bad), ["each payment's and reserve change's claim is its feature's claim"])

        # a lender paid on a car owned outright; a financed car's total loss paid without its lender
        lien = pay[pay["payee_type"] == "Lienholder"].merge(clm[["claim_id", "insured_vehicle_id"]], on="claim_id")
        lien = lien.merge(veh[["insured_vehicle_id", "ownership"]], on="insured_vehicle_id")
        self.assertGreater(len(lien), 0)
        car = lien.loc[lien["ownership"] != "Owned", "insured_vehicle_id"].iloc[0]
        lender_check = ("a lienholder or lessor is paid only on a total loss of a financed or leased car, never more than the "
                        "settlement and one lender per car; every closed, paid total loss of a financed or leased car pays one")
        self.assertEqual(payees(insured_vehicle=veh.assign(ownership=veh["ownership"].where(veh["insured_vehicle_id"] != car, "Owned"))),
                         [lender_check])
        self.assertEqual(payees(claim_payment=pay[pay["payment_id"] != lien["payment_id"].iloc[0]]), [lender_check])

        # a joint payment to a claimant and attorney dated before the attorney was retained
        joint = pay[pay["payee_type"] == "Claimant and Attorney"].iloc[0]
        late = (pd.Timestamp(joint["payment_date"]) + pd.Timedelta(days=1)).strftime("%Y-%m-%d")
        bad = feat.copy()
        bad.loc[bad["claim_feature_id"] == joint["claim_feature_id"], "attorney_date"] = late
        self.assertEqual(payees(claim_feature=bad),
                         ["a claimant is paid jointly with an attorney only on or after the day the attorney was retained, and always after it"])

        # a claim's driver who joined the policy after the loss; a payment to the insured naming someone who joined later
        who_check = ("each claim's driver was on the policy on the loss date, and each payment to the insured (an uninsured "
                     "motorist claimant's included) names someone on the policy on the loss or payment date")
        c0 = clm.iloc[0]
        later = drv[drv["added_date"] > c0["loss_date"]].iloc[0]
        bad = clm.copy()
        bad.loc[0, ["policy_id", "involved_driver_id"]] = [later["policy_id"], later["driver_id"]]
        self.assertIn(who_check, payees(claim=bad))
        p0 = pay[pay["payee_type"] == "Insured"].iloc[0]
        pol0 = clm.set_index("claim_id").loc[p0["claim_id"], "policy_id"]
        # (a driver who joins the policy after the payment, under a first name no one else on it has)
        bad_drv = pd.concat([drv, drv.iloc[[0]].assign(driver_id=drv["driver_id"].max() + 1, policy_id=pol0, first_name="Zebulon",
                                                     last_name="Later", added_date="2099-01-01", removed_date=None)])
        bad = pay.copy()
        bad.loc[bad["payment_id"] == p0["payment_id"], "payee_name"] = "Zebulon Later"
        self.assertEqual(payees(claim_payment=bad, driver=bad_drv), [who_check])

        # a cancellation for non-payment with no unpaid installment behind it
        inv, rec = t["billing_invoice"], t["billing_receipt"]
        np_term = t["policy_term"].loc[t["policy_term"]["cancel_reason"] == "Non-Payment", "policy_term_id"].iloc[0]
        missed = (inv["policy_term_id"] == np_term) & (inv["invoice_status"] == "Canceled") & (inv["invoice_type"] == "Installment")
        self.assertIn("every cancellation for non-payment follows an unpaid installment, billed and due three to four weeks before it",
                      billing(billing_invoice=inv[~missed]))
        # a check banked on a Saturday
        bad = rec.copy()
        i = bad.index[(bad["payment_method"] == "Check") & (bad["receipt_type"] == "Payment")][0]
        d = pd.Timestamp(bad.loc[i, "receipt_date"])
        bad.loc[i, "receipt_date"] = (d + pd.Timedelta(days=(5 - d.dayofweek) % 7)).strftime("%Y-%m-%d")
        self.assertIn("check and bank-draft receipts, returned drafts and refunds are dated on business days", billing(billing_receipt=bad))

    def test_keys_are_system_counters_not_row_numbers(self) -> None:
        """Integer keys continue the company's counters: they start well above 1, have gaps for the rest of the
        company's records, and rise with the day each record was created: a term the day it was issued (new
        business when bound, on its rating date; a renewal when it takes effect), an exposure row the day it was rated
        but no sooner than its term was issued."""
        term = self.read("policy_term")
        issued = term["rating_date"].where(term["business_type"] == "New", term["effective_date"])
        term = term.assign(issued=issued)
        ex = self.read("exposure")
        ex = ex.assign(issued=np.maximum(ex["rating_date"].to_numpy(),
                                         issued.set_axis(term["policy_term_id"]).reindex(ex["policy_term_id"]).to_numpy()))
        for table, pk, created in (("policy_term", "policy_term_id", "issued"), ("exposure", "exposure_id", "issued"),
                                   ("claim", "claim_id", "report_date"), ("claim_payment", "payment_id", "payment_date"),
                                   ("billing_invoice", "invoice_id", "issue_date"), ("quote", "quote_id", "quote_date")):
            t = {"policy_term": term, "exposure": ex}.get(table)
            t = (self.read(table) if t is None else t).sort_values(pk)
            self.assertGreater(t[pk].iloc[0], 1_000, table)
            self.assertGreater(t[pk].diff().mean(), 1.5, table)
            self.assertTrue(t[created].is_monotonic_increasing, table)
        self.assertTrue(self.read("customer_contact")["contact_id"].str.fullmatch(r"CM\d{9}").all())

    def test_no_record_is_older_than_the_company(self) -> None:
        agency = pd.read_csv(self.root / "a" / "agency.csv", dtype={"zip_code": str})
        self.assertGreaterEqual(self.read("policy")["original_inception_date"].min(), C.FOUNDED)
        self.assertGreaterEqual(agency["appointment_date"].min(), C.FOUNDED)
        self.assertGreaterEqual(self.read("producer")["start_date"].min(), C.FOUNDED)

    def test_wives_keep_their_surnames_at_their_groups_rates(self) -> None:
        """A married couple shares the husband's surname unless the wife kept hers, which Hispanic women do far more
        often than White women (names.KEPT_OWN_SURNAME)."""
        drv = self.read("driver").merge(pd.read_csv(self.root / "a" / "answer_key" / "driver_truth.csv"), on="driver_id")
        ni = drv[drv["driver_role"] == "Named Insured"].drop_duplicates("policy_id")
        sp = drv[drv["driver_role"] == "Spouse"].merge(ni, on="policy_id", suffixes=("", "_ni"))
        sp = sp[sp["gender"] != sp["gender_ni"]]
        wife_group = np.where(sp["gender"] == "F", sp["race_ethnicity"], sp["race_ethnicity_ni"])
        kept = pd.Series((sp["last_name"] != sp["last_name_ni"]).to_numpy()).groupby(wife_group).mean()
        self.assertGreater(kept["Hispanic"], kept["White (non-Hispanic)"] + 0.08, kept.to_dict())
        self.assertLess(kept["White (non-Hispanic)"], 0.2, kept.to_dict())

    def test_run_summary_identifies_the_build_and_its_files(self) -> None:
        """run_summary.json records what built the files and hashes that a copy of them can be checked against."""
        out = self.root / "a"
        summary = json.loads((out / "run_summary.json").read_text())
        self.assertEqual(summary["content_hash"], self.a["content_hash"])
        self.assertEqual(validate.payload_hash(out, "*.csv"), summary["tables_hash"])
        self.assertEqual(validate.payload_hash(out / "answer_key", "*.csv"), summary["answer_key_hash"])
        build = summary["build"]
        self.assertEqual((build["numpy"], build["pandas"]), (np.__version__, pd.__version__))
        self.assertEqual(set(build["reference_data"]), {f.name for f in C.REFERENCE_DIR.glob("*.csv")})
        self.assertIn("source_revision", build)
        with tempfile.TemporaryDirectory() as tmp:                     # a changed file no longer matches
            shutil.copytree(out, tmp, dirs_exist_ok=True)
            with open(Path(tmp) / "claim.csv", "a") as f:
                f.write("\n")
            self.assertNotEqual(validate.payload_hash(Path(tmp), "*.csv"), summary["tables_hash"])

    def test_key_map_covers_every_table(self) -> None:
        """autoins/schema.py names a primary key for every table and a key for every ..._id column."""
        cols = {p.stem: list(pd.read_csv(p, nrows=0).columns) for p in (self.root / "a").rglob("*.csv")}
        self.assertEqual(schema.problems(cols), [])

    def test_sqlite_release_links_every_table(self) -> None:
        """The SQLite release format loads every table with its keys; every foreign key resolves."""
        out = self.root / "a"
        tables = {p.stem: p for p in sorted(out.glob("*.csv"))} | {p.stem: p for p in sorted((out / "answer_key").glob("*.csv"))}
        db = self.root / "instructor.sqlite"
        release_formats.write_sqlite(tables, db)            # raises if a reference does not resolve
        con = sqlite3.connect(db)
        for name, path in tables.items():
            self.assertEqual(con.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()[0], len(pd.read_csv(path)), name)
        self.assertEqual(len(con.execute('PRAGMA foreign_key_list("claim")').fetchall()), 10)
        self.assertEqual(con.execute("SELECT DISTINCT typeof(zip_code) FROM vendor WHERE zip_code IS NOT NULL").fetchall(), [("text",)])
        self.assertEqual(con.execute("SELECT DISTINCT typeof(zip_code) FROM location").fetchall(), [("text",)])
        con.execute("PRAGMA foreign_keys = ON")
        with self.assertRaises(sqlite3.IntegrityError):
            con.execute("INSERT INTO claim (claim_id, policy_id) VALUES (-1, -1)")
        con.close()

    @unittest.skipUnless(importlib.util.find_spec("pyarrow"), "needs pyarrow (pip install -r requirements-release.txt)")
    def test_parquet_release_keeps_every_row_and_types_the_columns(self) -> None:
        """The Parquet release format writes one file per table with the CSV's rows and columns; whole numbers are
        integers even where some are blank, dates are dates, ZIP codes are text; the same data gives the same bytes."""
        import pyarrow as pa
        import pyarrow.parquet as pq
        out = self.root / "a"
        tables = {p.stem: p for p in sorted(out.glob("*.csv"))}
        bundle = release_formats.Bundle("students-parquet", tables, extras=[(out / "run_summary.json", "run_summary.json")])
        dest = self.root / "parquet"
        dest.mkdir(exist_ok=True)
        asset = release_formats.parquet_zip(bundle, dest)
        first = asset.read_bytes()
        self.assertEqual(release_formats.parquet_zip(bundle, dest).read_bytes(), first)
        with zipfile.ZipFile(asset) as z:
            self.assertEqual(sorted(z.namelist()), sorted([f"{t}.parquet" for t in tables] + ["run_summary.json"]))
            read = lambda name: pq.read_table(io.BytesIO(z.read(f"{name}.parquet")))
            for name, path in tables.items():
                t, csv = read(name), pd.read_csv(path, low_memory=False)
                self.assertEqual((t.num_rows, t.column_names), (len(csv), list(csv.columns)), name)
                for f in t.schema:      # every date column is a date, and nothing else is
                    self.assertEqual(pa.types.is_date32(f.type), release_formats.is_date_column(f.name), f"{name}.{f.name}")
            quote, risk, loc, pol = read("quote"), read("exposure"), read("location"), read("policy")
        q = pd.read_csv(tables["quote"])
        self.assertTrue(pa.types.is_int64(quote.schema.field("policy_id").type))          # blank on unbound quotes
        self.assertEqual(quote.column("policy_id").null_count, int(q["policy_id"].isna().sum()))
        self.assertGreater(quote.column("policy_id").null_count, 0)
        self.assertTrue(pa.types.is_string(loc.schema.field("zip_code").type))
        self.assertTrue(pa.types.is_string(pol.schema.field("policy_number").type))
        self.assertTrue(pa.types.is_float64(risk.schema.field("total_premium").type))
        e = pd.read_csv(tables["exposure"])
        self.assertAlmostEqual(risk.column("total_premium").to_pandas().sum(), e["total_premium"].sum(), places=6)
        self.assertEqual(risk.column("coverage_start_date").to_pandas().astype(str).tolist(), e["coverage_start_date"].tolist())

    def test_no_column_repeats_what_other_records_hold(self) -> None:
        """The tables hold what an insurer's systems record; totals an analyst works out from those records (a loss
        run, earned premium, counts, labels that restate a code) are not stored."""
        cols = {p.stem: set(pd.read_csv(p, nrows=0).columns) for p in (self.root / "a").glob("*.csv")}
        derived = {"claim": {"paid_loss", "case_reserve", "net_incurred_loss", "feature_count", "claim_description"},
                   "claim_feature": {"paid_loss", "case_reserve", "incurred_loss", "coverage", "closed_without_payment"},
                   "policy": {"number_of_vehicles", "number_of_drivers", "latest_expiration_date", "bi_limit"},
                   "policy_term": {"earned_premium", "endorsement_premium", "vehicles_at_term_start", "rate_level_index"},
                   "exposure": {"earned_exposure", "earned_premium", "model_year"}, "driver": {"prior_violations"},
                   "rate_change": {"cumulative_rate_level"}, "renewal_offer": {"premium_change_pct"}}
        for table, gone in derived.items():
            self.assertFalse(cols[table] & gone, table)
        self.assertTrue({"coverage", "cause_of_loss"} <= set(cols))
        self.assertFalse((self.read("insured_vehicle")["removed_date"].dropna() > self.a["valuation"]).any())

    def test_same_day_events_have_a_defined_order(self) -> None:
        """A company claim reaches the driving record the day after the payment that makes it chargeable, so
        a loss or payment on a rating date is never part of that rating."""
        inc, clm = self.read("driver_incident"), self.read("claim")
        own = inc[inc.source == "Company Claim"].merge(clm[["claim_id", "loss_date"]], on="claim_id")
        self.assertTrue((own["known_date"] > own["loss_date"]).all())
        pay = self.read("claim_payment")
        first = pay[pay["payment_type"] == "Loss"].groupby("claim_id")["payment_date"].min()
        self.assertTrue((own["known_date"] > own["claim_id"].map(first)).all())

    def test_incident_sources_match_when_and_where_they_happened(self) -> None:
        """A company claim before the extract happened before the start date, while the driver was on the policy;
        accidents an adult brings when joining a policy mid-term came from a previous insurer."""
        inc, drv, pol = self.read("driver_incident"), self.read("driver"), self.read("policy")
        inc = inc.merge(drv[["driver_id", "policy_id", "added_date"]], on="driver_id").merge(
            pol[["policy_id", "original_inception_date"]], on="policy_id")
        before = inc[inc.source == "Company Claim (Before Extract)"]
        self.assertGreater(len(before), 20)
        self.assertTrue((before["incident_date"] < self.a["start"]).all())
        self.assertTrue((before["incident_date"] >= before["added_date"]).all())
        self.assertTrue((before["incident_date"] >= before["original_inception_date"]).all())
        prior = inc[inc.source == "Prior Carrier Report"]
        joined_later = prior[prior["added_date"] > self.a["start"]]
        self.assertGreater(len(joined_later), 0)
        self.assertTrue((joined_later["incident_date"] <= joined_later["added_date"]).all())
        accidents = inc[inc.incident_type == "At-Fault Accident"]
        self.assertTrue(set(accidents.source) <= {"Company Claim", "Company Claim (Before Extract)", "Prior Carrier Report"})

    def test_uninsured_and_underinsured_motorist_are_told_apart(self) -> None:
        feat = self.read("claim_feature")
        um = feat[feat["coverage_code"] == "UM"]
        self.assertTrue(set(um["um_uim_type"]) <= {"Uninsured", "Underinsured"})
        self.assertTrue(feat.loc[feat["coverage_code"] != "UM", "um_uim_type"].isna().all())
        self.assertTrue((feat["other_insurer_payment"].notna() == (feat["um_uim_type"] == "Underinsured")).all())

    def test_total_losses_end_the_vehicle(self) -> None:
        clm, feat, veh, risk = self.read("claim"), self.read("claim_feature"), self.read("insured_vehicle"), self.read("exposure")
        tl = feat[(feat["total_loss"] == "Y") & (feat["owner_retained_salvage"] == "N")].merge(
            clm[["claim_id", "insured_vehicle_id", "loss_date"]], on="claim_id")
        self.assertGreater(len(tl), 20)
        last_loss = clm.groupby("insured_vehicle_id")["loss_date"].max()
        last_cover = risk.groupby("insured_vehicle_id")["coverage_end_date"].max()
        for vid, day in tl.groupby("insured_vehicle_id")["loss_date"].min().items():
            self.assertEqual(last_loss[vid], day, f"vehicle {vid} has a loss after its total loss")
            if day < self.a["valuation"]:       # (a loss on the valuation date takes the car off the day after it)
                self.assertLessEqual(last_cover[vid], str(np.datetime64(day) + np.timedelta64(1, "D")))
        replaced = veh[veh["replaces_insured_vehicle_id"].isin(tl["insured_vehicle_id"])]
        self.assertGreater(len(replaced), 0)
        self.assertTrue(veh["insured_vehicle_id"].is_unique)
        self.assertTrue((replaced["insured_vehicle_id"] > replaced["replaces_insured_vehicle_id"]).all())   # a new ID, added later
        old = veh.set_index("insured_vehicle_id").loc[replaced["replaces_insured_vehicle_id"]]
        self.assertTrue((old["removed_date"].to_numpy() <= replaced["added_date"].to_numpy()).all())

    def test_opening_book_is_in_force_on_the_start_date(self) -> None:
        pol, term, risk = self.read("policy"), self.read("policy_term"), self.read("exposure")
        start = self.a["start"]
        old = pol[pol["original_inception_date"] < start]
        self.assertGreater(len(old), 500)
        first = term.sort_values("effective_date").groupby("policy_id").head(1).set_index("policy_id")
        f = first.reindex(old["policy_id"])
        self.assertTrue(((f["effective_date"] <= start) & (f["expiration_date"] > start)).all())
        opening = term[term["effective_date"] < start]
        self.assertTrue((opening["earned_premium_before_extract"] > 0).all())   # (rebuilt from the exposure rows)
        r = risk[risk["policy_term_id"].isin(opening["policy_term_id"])]
        days = (pd.to_datetime(r["coverage_end_date"]).clip(upper=pd.Timestamp(self.a["valuation"]) + pd.Timedelta(days=1))
                - pd.to_datetime(r["coverage_start_date"]).clip(lower=pd.Timestamp(start))).dt.days / 365.25
        self.assertTrue(np.allclose(r["earned_exposure"], days, atol=1e-3))      # only the part after the start is earned
        # new business is exactly the first term of a policy
        self.assertTrue(((term["business_type"] == "New") == (term["term_number"] == 1)).all())
        first_effective = term.groupby("policy_id")["effective_date"].min().reindex(pol["policy_id"]).to_numpy()
        self.assertTrue((pol["original_inception_date"].to_numpy() <= first_effective).all())

    def test_rating_uses_only_information_known_on_the_rating_date(self) -> None:
        term, inc = self.read("policy_term"), self.read("driver_incident")
        self.assertTrue((term["rating_date"] <= term["effective_date"]).all())
        own = inc[inc.source == "Company Claim"]
        self.assertGreater(len(own), 20)
        self.assertTrue((own["known_date"] >= own["incident_date"]).all())
        self.assertGreater((own["known_date"] > own["incident_date"]).mean(), 0.95)

    def test_household_changes_are_endorsements(self) -> None:
        risk, drv, veh = self.read("exposure"), self.read("driver"), self.read("insured_vehicle")
        mid = risk[risk["endorsement_number"] > 0]
        self.assertGreater(len(mid), 100)
        reasons = set("; ".join(mid["change_reason"].dropna()).split("; "))
        self.assertTrue({"Address Change", "Vehicle Replaced", "Driver Removed"} <= reasons, reasons)
        # re-rated on the day of the change, or, after a car's backdated removal, the day its claim was reported
        self.assertTrue((mid["rating_date"] >= mid["coverage_start_date"]).all())
        self.assertGreater((mid["rating_date"] == mid["coverage_start_date"]).mean(), 0.9)
        # a vehicle's rows within a term are consecutive: each starts where the previous one ended
        r = risk.sort_values(["insured_vehicle_id", "coverage_start_date"])
        prev = r.groupby(["insured_vehicle_id", "policy_term_id"])["coverage_end_date"].shift()
        self.assertTrue((prev.isna() | (prev == r["coverage_start_date"])).all())
        left = drv[drv["removed_date"].notna()]
        self.assertGreater(len(left), 10)
        self.assertTrue(set(left["removal_reason"]) <= {"Moved Out", "Divorce", "Deceased"})
        self.assertTrue({"Sold", "Destroyed or Stolen"} <= set(veh["removal_reason"].dropna()))
        moved = risk.groupby("policy_id")["location_id"].nunique()
        self.assertGreater((moved > 1).sum(), 10)

    def test_owner_retained_salvage_follows_illinois_rules(self) -> None:
        feat, clm, veh = self.read("claim_feature"), self.read("claim"), self.read("insured_vehicle")
        kept = feat[feat["owner_retained_salvage"] == "Y"].merge(clm, on="claim_id").merge(
            veh[["insured_vehicle_id", "removal_reason"]], on="insured_vehicle_id").merge(
            self.read("vehicle_model_year")[["vehicle_model_year_id", "model_year"]], on="vehicle_model_year_id")
        age = pd.to_datetime(kept["loss_date"]).dt.year - kept["model_year"]
        self.assertTrue(((age >= 9) | kept["cause_of_loss"].isin(["WEATHER", "HAIL_CAT"])).all())
        self.assertTrue((kept["salvage_recovery"] == 0).all())
        self.assertFalse((kept["removal_reason"] == "Total Loss").any())

    def test_roadside_calls_uninsured_property_damage_and_excluded_drivers(self) -> None:
        """Roadside assistance is a towing claim and nothing else; uninsured motorist property damage is carried only
        without collision; an excluded driver is listed and never rated, and a claim with one at the wheel pays nothing
        (validate.integrity_new_coverages), with negative controls."""
        names_ = ("policy", "policy_term", "exposure", "driver", "insured_vehicle", "claim", "claim_feature", "claim_payment",
                  "driver_incident", "vendor", "renewal_offer", "telematics_score")
        t = {n: self.read(n) for n in names_}

        def failures(tables) -> int:
            rep = validate.Report(calibrate=False)
            with contextlib.redirect_stdout(io.StringIO()) as out:
                validate.integrity_new_coverages(rep, tables, self.a["valuation"])
            self.out = out.getvalue()
            return rep.failures

        self.assertEqual(failures(t), 0, getattr(self, "out", ""))
        clm, risk, drv, veh = t["claim"], t["exposure"], t["driver"], t["insured_vehicle"]
        self.assertIn("UMPD", set(self.read("coverage")["coverage_code"]))
        self.assertIn("ROADSIDE", set(self.read("cause_of_loss")["cause_of_loss"]))
        road = clm[(clm["cause_of_loss"] == "ROADSIDE") & (clm["loss_date"] >= self.a["start"])]
        per_100 = len(road) / risk.loc[risk["towing_premium"] > 0, "earned_exposure"].sum() * 100
        self.assertTrue(5.5 < per_100 < 10.5, per_100)                  # about 8 a year per 100 cars with the cover
        self.assertTrue((risk["umpd_premium"] > 0).any())
        self.assertFalse(((risk["umpd_premium"] > 0) & (risk["collision_premium"] > 0)).any())
        self.assertFalse(((veh["umpd_coverage"] == "Y") & (veh["collision_coverage"] == "Y")).any())
        excluded = drv[drv["driver_status"] == "Excluded"]
        self.assertTrue(0.008 < excluded["policy_id"].nunique() / len(t["policy"]) < 0.035)
        self.assertFalse(risk["driver_id"].isin(excluded["driver_id"]).any())
        # their records are worse than the rated drivers', and their hidden risk higher
        truth_ = pd.read_csv(self.root / "a" / "answer_key" / "driver_truth.csv").set_index("driver_id")["latent_risk_factor"]
        rated = drv[drv["driver_status"] == "Rated"]
        self.assertGreater(truth_.reindex(excluded["driver_id"]).mean(), 1.3 * truth_.reindex(rated["driver_id"]).mean())
        inc = t["driver_incident"]
        self.assertGreater(inc["driver_id"].isin(excluded["driver_id"]).sum() / len(excluded),
                           inc["driver_id"].isin(rated["driver_id"]).sum() / len(rated))
        # the truth table prices the new coverage, and the towing expectation now exceeds what tows after a loss cost
        key = pd.read_csv(self.root / "a" / "answer_key" / "exposure_truth.csv")
        self.assertGreater(key["expected_loss_umpd"].sum(), 0)
        self.assertEqual(set(key.loc[key["expected_loss_umpd"] > 0, "exposure_id"]) - set(risk.loc[risk["umpd_premium"] > 0, "exposure_id"]), set())
        # negative controls: an excluded driver rated on a row; a roadside claim at fault; a payment on a denied claim
        bad = dict(t, exposure=risk.assign(driver_id=np.where(np.arange(len(risk)) == 0, excluded["driver_id"].iloc[0], risk["driver_id"])))
        self.assertGreater(failures(bad), 0)
        bad = dict(t, claim=clm.assign(at_fault=np.where(clm["claim_id"] == road["claim_id"].iloc[0], "Y", clm["at_fault"])))
        self.assertGreater(failures(bad), 0)
        victim = clm.loc[clm["cause_of_loss"] == "AF_MV", "claim_id"].iloc[0]       # a paid claim, relabelled as denied
        bad = dict(t, claim=clm.assign(denial_reason=np.where(clm["claim_id"] == victim, "Excluded Driver", clm["denial_reason"])))
        self.assertGreater(failures(bad), 0)
        bad = dict(t, exposure=risk.assign(umpd_coverage=np.where(risk["collision_premium"] > 0, "Y", risk["umpd_coverage"])))
        self.assertGreater(failures(bad), 0)

    def test_premium_ledger_reconciles(self) -> None:
        ledger, term = self.read("premium_transaction"), self.read("policy_term")
        self.assertTrue({"New Business", "Renewal", "Endorsement", "Cancellation"} <= set(ledger["transaction_type"]))
        self.assertTrue((ledger["processed_date"] <= self.a["valuation"]).all())
        w = ledger[ledger["transaction_type"].isin(["New Business", "Renewal"])].groupby("policy_term_id")["written_premium"].sum()
        gap = (term.set_index("policy_term_id")["written_premium"] - w).abs()
        self.assertLess(gap.max(), 0.005)
        done = term[term["expiration_date"] < "2026-04-01"]          # every change to these terms has been processed
        earned = done["earned_premium_before_extract"] + done["earned_premium"]
        # (with what the waiver rule did not charge or return: a few dollars on a change or a cancellation)
        booked = done["written_premium"] + done["endorsement_premium"] + done["return_premium"] + done["waived_premium"]
        self.assertLess((earned - booked).abs().max(), 0.05 + 0.01 * done["vehicles_at_term_start"].max())

    def test_reserve_history_rebuilds_past_incurred(self) -> None:
        feat, res, pay = self.read("claim_feature"), self.read("claim_reserve_transaction"), self.read("claim_payment")
        self.assertTrue({"Initial Reserve", "Reserve Review", "Payment", "Close"} <= set(res["transaction_type"]))
        # an earlier evaluation: open features then carried a reserve that later closed to zero
        on = "2024-06-30"
        os_ = res[(res["reserve_type"] == "Loss") & (res["transaction_date"] <= on)].groupby("claim_feature_id")["outstanding_reserve"].last()
        self.assertGreater(os_.sum(), 0)
        later_closed = feat.set_index("claim_feature_id").reindex(os_[os_ > 0].index)["feature_status"] == "Closed"
        self.assertGreater(later_closed.mean(), 0.5)
        expense = pay[pay["payment_type"] == "Expense"]
        self.assertTrue(set(expense["transaction_type"]) == {"DCC Expense", "A&O Expense"})

    def test_quote_funnel(self) -> None:
        q = self.read("quote")
        q = q[q["quote_status"] != "Superseded"]        # one row per quote, its last version: conversion counts quotes
        self.assertTrue(0.10 < (q["bound"] == "Y").mean() < 0.35)
        ia = q[q["competitor_annual_premium"].notna()]
        cheap = ia["quoted_annual_premium"] < ia["competitor_annual_premium"]
        self.assertGreater((ia.loc[cheap, "bound"] == "Y").mean(), (ia.loc[~cheap, "bound"] == "Y").mean())
        self.assertTrue(q.loc[q["bound"] == "N", "policy_id"].isna().all())

    def test_optional_coverages(self) -> None:
        feat, clm, risk = self.read("claim_feature"), self.read("claim"), self.read("exposure")
        f = feat.merge(clm[["claim_id", "exposure_id"]], on="claim_id").merge(risk, on="exposure_id")
        for code, col, cap in (("RENT", "rental_premium", 1_500), ("TOW", "towing_premium", 100)):
            g = f[f["coverage_code"] == code]
            self.assertGreater(len(g), 5, code)
            self.assertTrue((g[col] > 0).all() and (g["paid_loss"] <= cap + 0.01).all(), code)

    def test_plates_lienholders_loans_gap_cover_and_odometers(self) -> None:
        """validate.integrity_vehicle_finance holds on the data, and each of its checks fails when a record is made
        wrong: a plate shared by two cars, a financed car with no lienholder, a payoff sent to another lender, a payoff
        above the loan's balance, gap cover on a row without collision, an odometer too high for the car's age, a
        mailing ZIP code outside the area."""
        names = ("policy", "policy_term", "insured_vehicle", "exposure", "location", "vendor", "vehicle_model_year", "claim",
                 "claim_feature", "claim_payment")
        t = {n: self.read(n) for n in names}
        key = pd.read_csv(self.root / "a" / "answer_key" / "insured_vehicle_truth.csv")

        def failed(**changed) -> list:
            rep, out = validate.Report(calibrate=False), io.StringIO()
            with contextlib.redirect_stdout(out):
                validate.integrity_vehicle_finance(rep, {**t, **changed}, self.a["valuation"], changed.pop("key", key))
            return [line.split("] ", 1)[1].split(":")[0][:40] for line in out.getvalue().splitlines() if "[FAIL]" in line]

        self.assertEqual(failed(), [])
        veh, pay, risk, pol = t["insured_vehicle"], t["claim_payment"], t["exposure"], t["policy"]
        bad = veh.copy()
        bad.loc[1, "license_plate"] = bad.loc[0, "license_plate"]
        self.assertEqual(failed(insured_vehicle=bad), ["every vehicle has an Illinois passenger "])
        bad = veh.copy()
        bad.loc[0, "license_plate"] = "ABC 1234"
        self.assertEqual(failed(insured_vehicle=bad), ["every vehicle has an Illinois passenger "])
        financed = veh.index[veh["ownership"] == "Financed"]
        bad = veh.copy()
        bad.loc[financed[0], "lienholder_vendor_id"] = np.nan
        self.assertIn("a vehicle names a lienholder exactly whi", failed(insured_vehicle=bad))
        lien = pay[pay["payee_type"] == "Lienholder"]
        self.assertGreater(len(lien), 0)
        other = t["vendor"].loc[(t["vendor"]["vendor_type"] == "Lienholder") & (t["vendor"]["vendor_id"] != lien["vendor_id"].iloc[0]), "vendor_id"].iloc[0]
        bad = pay.copy()
        bad.loc[lien.index[0], "vendor_id"] = other
        self.assertEqual(failed(claim_payment=bad), ["a payment to a lienholder goes to the li"])
        # a payoff above what the loan owed: more than the settlement, or (the same dollars moved from the owner's
        # check) more than the balance
        part = lien[lien["transaction_type"] == "Partial Payment"]
        self.assertGreater(len(part), 0)                                # a lender paid its balance, the owner the rest
        owner = pay[(pay["claim_feature_id"] == part["claim_feature_id"].iloc[0]) & (pay["payee_type"] == "Insured")
                    & (pay["transaction_type"] == "Final Payment")]
        bad = pay.copy()
        bad.loc[part.index[0], "amount"] += 500.0
        bad.loc[owner.index[0], "amount"] -= 500.0
        self.assertEqual(failed(claim_payment=bad), ["a total loss pays the lender the loan's "])
        # gap cover on a row without collision; a gap premium that is not the filed share
        bad = risk.copy()
        i = bad.index[bad["collision_premium"] == 0][0]
        bad.loc[i, ["gap_coverage", "gap_premium"]] = ["Y", 12.0]
        self.assertEqual(failed(exposure=bad), ["gap cover is carried only with collision"])
        carried = risk.index[risk["gap_premium"] > 0]
        self.assertGreater(len(carried), 0)
        bad = risk.copy()
        bad.loc[carried[0], "gap_premium"] += 1.0
        self.assertEqual(failed(exposure=bad), ["gap cover is carried only with collision"])
        bad = veh.copy()
        bad.loc[0, "odometer_at_inception"] = 2_000_000
        self.assertEqual(failed(insured_vehicle=bad), ["a vehicle's odometer when it joined fits"])
        bad = pol.copy()
        bad.loc[0, "mailing_zip_code"] = "99999"
        self.assertEqual(failed(policy=bad), ["every mailing ZIP code is one of the are"])
        # the loan the answer key holds: one begun before the car's model year was on sale
        loans = key.index[key["loan_start_date"].notna()]
        bad = key.copy()
        bad.loc[loans[0], "loan_start_date"] = "1975-01-01"
        self.assertIn("the answer key holds a loan or lease for", failed(key=bad))
        # and the data: two cars of one model year are not worth the same, a lender is paid, the plate is published
        month = risk["coverage_start_date"].str[:7].rename("month")          # (validate.rebuild gives each row its car's model year)
        spread = risk.groupby(["vehicle_model_year_id", month])["vehicle_value"].agg(["nunique", "size"])
        self.assertGreater((spread.loc[spread["size"] >= 3, "nunique"] > 1).mean(), 0.95)
        self.assertTrue((veh["gap_coverage"] == "Y").any() and (veh["lienholder_vendor_id"].notna()).any())

    def test_month_end_anniversaries(self) -> None:
        term = self.read("policy_term")
        day = pd.to_datetime(term["effective_date"]).dt.day
        self.assertTrue((day >= 29).any() and (day == 31).any())

    def test_payments_are_varied_and_reconcile(self) -> None:
        feat, pay = self.read("claim_feature"), self.read("claim_payment")
        loss = pay[pay["payment_type"] == "Loss"]
        n = loss.groupby("claim_feature_id").size()
        self.assertGreater(n.max(), 2)
        self.assertTrue(set(loss["transaction_type"]) >= {"Partial Payment", "Final Payment"})

    def test_conviction_and_sr22_dates_before_the_start_are_kept(self) -> None:
        inc, drv = self.read("driver_incident"), self.read("driver")
        cv = inc[inc["conviction_date"].notna()]
        self.assertTrue((cv["conviction_date"] > cv["incident_date"]).all() and (cv["conviction_date"] <= cv["known_date"]).all())
        self.assertTrue((cv["conviction_date"] < "2022-01-01").any())
        s22 = drv[drv["sr22_filed_date"].notna()]
        self.assertTrue((s22["sr22_filed_date"] >= s22["added_date"]).all())

    def test_renewal_offers_keep_every_decision(self) -> None:
        """Every renewal evaluated is kept, declined and company non-renewals included, with the premium it was
        evaluated at, made from the exposure in force on its offer date; outcomes agree with the policy terms."""
        o, term, risk = self.read("renewal_offer"), self.read("policy_term"), self.read("exposure")
        rep, out = validate.Report(), io.StringIO()
        with contextlib.redirect_stdout(out):
            validate.integrity_renewals(rep, o, term, risk, self.a["valuation"], self.read("insured_vehicle"),
                                        self.read("claim"), self.read("claim_feature"))
        self.assertEqual(rep.failures, 0, out.getvalue())
        declined = o[o["outcome"].isin(["Insured Did Not Renew", "Company Non-Renewal"])]
        self.assertTrue({"Renewed", "Insured Did Not Renew", "Canceled Before Renewal", "Pending"} <= set(o["outcome"]))
        # (a household whose only car was written off, its replacement not yet bought, has nothing to price)
        self.assertTrue(((declined["renewal_premium"] > 0) | (declined["vehicles_offered"] == 0)).all()
                        and declined["offer_date"].notna().all())
        contact = self.read("customer_contact")
        self.assertIn("Notice of Non-Renewal", set(contact["purpose"])) if (o["outcome"] == "Company Non-Renewal").any() else None
        truth_ = pd.read_csv(self.root / "a" / "answer_key" / "renewal_offer_truth.csv")
        self.assertEqual(len(truth_), len(o))
        self.assertTrue(truth_["acceptance_probability"].dropna().between(0, 1).all())

    def test_calendar_identifier_billing_and_payment_checks_pass(self) -> None:
        """Staff, bank and court dates fall on business days; business keys are valid and IDs follow creation order;
        bills reconcile with the premium ledger and the cash; payments have a payee, a cheque sequence and an approver
        within authority; commissions follow the agency's rates."""
        t = {n: self.read(n) for n in ("policy_term", "claim", "claim_feature", "claim_payment", "claim_reserve_transaction",
                                       "driver_incident", "driver", "premium_transaction", "customer_contact", "policy",
                                       "insured_vehicle", "exposure", "quote", "vehicle_model_year", "billing_invoice",
                                       "billing_receipt", "employee", "vendor")}
        agency = pd.read_csv(self.root / "a" / "agency.csv", dtype={"zip_code": str})
        rep, out = validate.Report(), io.StringIO()
        with contextlib.redirect_stdout(out):
            validate.integrity_calendar(rep, t["policy_term"], t["claim"], t["claim_feature"], t["claim_payment"],
                                        t["claim_reserve_transaction"], t["driver_incident"], t["driver"], t["premium_transaction"],
                                        t["customer_contact"], t["employee"], agency, self.read("producer"), t["billing_invoice"])
            validate.integrity_identifiers(rep, t["policy"], t["policy_term"], t["driver"], t["insured_vehicle"], t["exposure"],
                                           t["claim"], t["claim_feature"], t["quote"], t["vehicle_model_year"])
            validate.integrity_billing(rep, t["billing_invoice"], t["billing_receipt"], t["policy_term"], t["premium_transaction"],
                                       t["policy"], self.a["valuation"], t["customer_contact"])
            validate.integrity_payments(rep, t["claim_payment"], t["claim"], t["claim_feature"], t["employee"], t["vendor"],
                                        t["premium_transaction"], agency, t["policy"], t["policy_term"])
            validate.integrity_payees(rep, t["claim_payment"], t["claim"], t["claim_feature"], t["insured_vehicle"], t["driver"])
        self.assertEqual(rep.failures, 0, out.getvalue())

    def test_general_ledger_balances_and_ties_to_the_subledgers(self) -> None:
        """Every journal balances; written and earned premium, cash, reserves, commissions and receivables in the
        ledger are the subledgers' own totals; the trial balance sums to zero."""
        t = {n: self.read(n) for n in ("gl_journal", "gl_account", "agency_statement", "premium_transaction", "policy",
                                       "policy_term", "billing_invoice", "billing_receipt", "claim_payment", "claim",
                                       "claim_feature", "claim_reserve_transaction")}
        agency = pd.read_csv(self.root / "a" / "agency.csv", dtype={"zip_code": str})
        rep, out = validate.Report(), io.StringIO()
        with contextlib.redirect_stdout(out):
            validate.integrity_ledger(rep, t["gl_journal"], t["gl_account"], t["agency_statement"], t["premium_transaction"],
                                      t["policy"], t["policy_term"], t["billing_invoice"], t["billing_receipt"], t["claim_payment"],
                                      t["claim"], t["claim_feature"], t["claim_reserve_transaction"], agency,
                                      np.datetime64(self.a["start"]), np.datetime64(self.a["valuation"]))
        self.assertEqual(rep.failures, 0, out.getvalue())
        gl = t["gl_journal"]
        self.assertAlmostEqual(float((gl["debit"] - gl["credit"]).sum()), 0.0, places=2)
        # every kind of journal, but a capital contribution only when a quarter end calls for one
        self.assertLessEqual(set(gl["journal_type"]), set(ledger.JOURNALS))
        self.assertLessEqual(set(ledger.JOURNALS) - {"Capital contribution"}, set(gl["journal_type"]))
        self.assertEqual(sorted(gl["company_id"].unique()), [1, 2, 3])
        # the books open the day before the extract with an entry that balances for each company
        ob = gl[gl["journal_type"] == "Opening balances"]
        self.assertTrue((ob["posting_date"] == "2021-12-31").all() and len(ob) >= 12)

    def test_agencies_are_many_small_and_a_few_large(self) -> None:
        """About 120 independent agencies, most of them small; no two share a name; an agency named after its
        owner has that owner as its first producer."""
        ag, prod, pol = self.read("agency"), self.read("producer"), self.read("policy")
        n = ag["channel"].value_counts()
        self.assertEqual((n["Independent Agent"], n["Exclusive Agent"], n["Direct"]), (120, 14, 2))
        self.assertTrue(ag["agency_name"].is_unique and ag["agency_code"].is_unique)
        size = pol.groupby("agency_id").size().reindex(ag.loc[ag["channel"] == "Independent Agent", "agency_id"]).fillna(0)
        self.assertGreater(size.sort_values().tail(12).sum() / size.sum(), 0.25)        # the largest tenth write over a quarter
        first = prod.drop_duplicates("agency_id").set_index("agency_id")
        named = ag[ag["channel"] == "Exclusive Agent"].set_index("agency_id")
        full = (first["first_name"] + " " + first["last_name"]).reindex(named.index)
        self.assertTrue(all(name.startswith(owner) for name, owner in zip(named["agency_name"], full)))

    def test_no_work_is_dated_on_a_weekend(self) -> None:
        pay, clm = self.read("claim_payment"), self.read("claim")
        self.assertEqual(int((pd.to_datetime(pay["payment_date"]).dt.dayofweek >= 5).sum()), 0)
        self.assertEqual(int((pd.to_datetime(clm["close_date"].dropna()).dt.dayofweek >= 5).sum()), 0)
        # losses and first notices still happen at weekends
        self.assertGreater((pd.to_datetime(clm["loss_date"]).dt.dayofweek >= 5).mean(), 0.15)
        self.assertGreater((pd.to_datetime(clm["report_date"]).dt.dayofweek >= 5).mean(), 0.05)

    def test_identifiers_do_not_show_how_the_data_was_built(self) -> None:
        """Policy IDs follow the day a policy was written, so the book in force at the start is not a block of IDs and a
        policy's first term is not its policy ID less a constant."""
        pol, term = self.read("policy"), self.read("policy_term")
        self.assertTrue(all(identifiers.policy_number_is_valid(x) for x in pol["policy_number"].head(500)))
        first = term.sort_values("policy_term_id").groupby("policy_id").head(1)
        self.assertLess((first["policy_term_id"] == first["policy_id"] - 1_000_000).mean(), 0.01)
        written_in_window = pol["original_inception_date"] >= self.a["start"]
        opening_ids = pol.loc[~written_in_window, "policy_id"]
        self.assertLess(opening_ids.max(), pol.loc[written_in_window, "policy_id"].max())
        # (new business is numbered by the day it was bound, a few days before it takes effect)
        self.assertGreater(pol["policy_id"].rank().corr(pd.to_datetime(pol["original_inception_date"]).rank()), 0.999)

    def test_hidden_traits_are_only_in_the_answer_key(self) -> None:
        published = {p.stem: set(pd.read_csv(p, nrows=0).columns) for p in (self.root / "a").glob("*.csv")}
        self.assertFalse(any(c in cols for cols in published.values() for c in ("stability", "book_quality_factor")))
        truth_ = pd.read_csv(self.root / "a" / "answer_key" / "policy_truth.csv")
        pol = self.read("policy").merge(truth_, on="policy_id")
        opening = pol["original_inception_date"] < self.a["start"]
        self.assertGreater(pol.loc[opening, "stability"].mean(), pol.loc[~opening, "stability"].mean() + 0.3)
        # the traits the insurer does see follow it
        self.assertGreater(pol.loc[pol["homeowner"] == "Y", "stability"].mean(), pol.loc[pol["homeowner"] == "N", "stability"].mean())
        self.assertGreater(pol.loc[pol["multi_policy"] == "Y", "stability"].mean(), pol.loc[pol["multi_policy"] == "N", "stability"].mean())
        self.assertEqual(len(pd.read_csv(self.root / "a" / "answer_key" / "agency_truth.csv")), len(self.read("agency")))

    def test_filed_discounts_are_discounts(self) -> None:
        """Homeowner, multi-car, multi-policy, paid-in-full, loyalty, good-student and married factors are the filed
        ones (never above 1), and going without prior insurance is a surcharge."""
        import json
        plan = json.loads((self.root / "a" / "answer_key" / "rating_plan.json").read_text())
        bi = plan["relativities"]["BI"]
        for k in ("homeowner", "multi_car", "multi_policy", "paid_in_full", "good_student", "married"):
            self.assertEqual(bi[k]["No"], 1.0, k)
            self.assertLess(bi[k]["Yes"], 1.0, k)
        self.assertGreater(bi["prior_insurance"]["No"], bi["prior_insurance"]["Yes"])
        tenure = list(bi["tenure"].values())
        self.assertEqual(tenure, sorted(tenure, reverse=True))
        self.assertIn("relativities_indicated", plan)
        ex = self.read("exposure")
        self.assertIn("multi_car_discount", ex.columns)

    def test_bills_follow_the_payment_plan(self) -> None:
        inv, rec, pol, tx = self.read("billing_invoice"), self.read("billing_receipt"), self.read("policy"), self.read("premium_transaction")
        self.assertTrue({"Paid in Full", "Down Payment", "Installment", "Endorsement", "Final Balance"} <= set(inv["invoice_type"]))
        self.assertTrue({"Payment", "Refund"} <= set(rec["receipt_type"]))
        plan = self.read("policy_term").set_index("policy_term_id")["payment_plan"].reindex(inv["policy_term_id"]).to_numpy()   # each term's own
        self.assertTrue((inv.loc[inv["invoice_type"] == "Paid in Full", "installment_fee"] == 0).all())
        self.assertTrue((inv.loc[(inv["invoice_type"] == "Installment") & (plan == "Monthly Bill"), "installment_fee"] == 5).all())
        self.assertTrue((rec.loc[rec["receipt_type"] == "Refund", "amount"] < 0).all())
        direct = pol.set_index("policy_id")["distribution_channel"].reindex(tx["policy_id"]).to_numpy() == "Direct"
        self.assertTrue((tx.loc[direct, "commission_amount"] == 0).all() and (tx.loc[~direct, "commission_rate_pct"] > 0).all())

    def test_renewals_changed_after_the_offer_are_re_rated(self) -> None:
        t = self.read("policy_term")
        self.assertTrue((t["offer_date"] <= t["rating_date"]).all() and (t["rating_date"] <= t["effective_date"]).all())
        late = t[t["offer_date"] < t["rating_date"]]
        self.assertTrue(len(late) > 0 and (late["business_type"] == "Renewal").all())
        q = self.read("quote")
        self.assertEqual(set(q["telematics_opt_in"]), {"Y", "N"})
        self.assertTrue((q.loc[q["bound"] == "N", "telematics_opt_in"] == "Y").any())


class HistoryTest(unittest.TestCase):
    def test_a_later_change_to_the_callers_array_does_not_rewrite_the_past(self) -> None:
        h = simulate.History()
        ni = np.array([5, 6])
        h.add([0, 1], simulate.OPENING, ni)
        ni[0] = 9                         # the policy's named insured changes in place, as the simulation does
        h.add(0, 100, ni[0])
        self.assertEqual(h.at([0, 0, 1], [50, 100, 50])[0].tolist(), [5, 9, 6])


class CalendarTest(unittest.TestCase):
    def setUp(self) -> None:
        self.cal = Calendar(start=np.datetime64("2022-01-01"), valuation_day=2000, horizon=2001)

    def date(self, months, dom) -> str:
        return str(self.cal.date(self.cal.day_of(np.array([months]), np.array([dom])))[0])

    def test_month_end_dates_clamp_and_return(self) -> None:
        self.assertEqual(self.date(0, 31), "2022-01-31")
        self.assertEqual(self.date(1, 31), "2022-02-28")
        self.assertEqual(self.date(2, 31), "2022-03-31")      # back to the 31st: no drift
        self.assertEqual(self.date(3, 31), "2022-04-30")
        self.assertEqual(self.date(25, 29), "2024-02-29")     # leap year
        self.assertEqual(self.date(37, 29), "2025-02-28")
        self.assertEqual(self.date(-4, 30), "2021-09-30")     # before the start

    def test_six_month_anniversaries_never_drift(self) -> None:
        for dom in (28, 29, 30, 31):
            days = [int(pd.Timestamp(self.date(m, dom)).day) for m in range(-6, 60, 6)]
            self.assertTrue(all(d == dom or d == pd.Timestamp(self.date(m, 1)).days_in_month
                                for d, m in zip(days, range(-6, 60, 6))), (dom, days))


class WorkingCalendarTest(unittest.TestCase):
    def setUp(self) -> None:
        self.cal = Calendar(start=np.datetime64("2022-01-01"), valuation_day=2000, horizon=2001)     # day 0 is a Saturday

    def test_holidays_agree_with_an_independent_calendar(self) -> None:
        days = pd.date_range("2015-01-01", "2028-12-31")
        ours = ~np.isin(days.to_numpy().astype("M8[D]"), refdata.HOLIDAYS) & np.asarray(days.dayofweek < 5)
        np.testing.assert_array_equal(ours, validate.business_day(days))
        self.assertIn(np.datetime64("2024-11-29"), refdata.HOLIDAYS)       # the day after Thanksgiving
        self.assertNotIn(np.datetime64("2021-11-12"), refdata.HOLIDAYS)    # the day after Veterans Day is not

    def test_business_day_helpers(self) -> None:
        cal, d = self.cal, np.arange(-400, 2400)
        nxt, prv = cal.next_business(d), cal.prev_business(d)
        self.assertTrue(cal.is_business(nxt).all() and cal.is_business(prv).all())
        self.assertTrue((nxt >= d).all() and (prv <= d).all() and (nxt[cal.is_business(d)] == d[cal.is_business(d)]).all())
        self.assertEqual(int(cal.next_business(np.array([0]))[0]), 2)       # Saturday 1 January 2022 -> Monday the 3rd
        u = np.random.default_rng(1).random(len(d))
        spread = cal.spread_business(d, u)
        self.assertTrue(cal.is_business(spread).all() and (spread >= d).all() and (spread <= d + 11).all())
        self.assertGreater(len(np.unique(cal.weekday(spread[~cal.is_business(d)]))), 3)     # not all on Monday
        inside = cal.business_between(d, d - 2, d + 3, u)
        self.assertTrue(((inside >= d - 2) & (inside <= d + 3)).all())
        self.assertTrue(cal.is_business(inside)[cal.is_business(cal.next_business(d)) & (cal.next_business(d) <= d + 3)].all())
        np.testing.assert_array_equal(cal.business_between(d, d, d, u), d)               # nowhere to go: the day stays

    def test_weighted_lead_avoids_days_with_no_weight(self) -> None:
        cal = self.cal
        day = np.arange(100, 400)
        lead = cal.weighted_lead(day, 30, 45, lambda x: cal.is_business(x).astype(float), np.random.default_rng(2).random(len(day)))
        self.assertTrue(((lead >= 30) & (lead <= 45)).all() and cal.is_business(day - lead).all())


class IdentifierTest(unittest.TestCase):
    def test_vin_check_digit_matches_the_standard(self) -> None:
        # worked examples of the US VIN check digit: 1M8GDM9A_KP042788 -> X, and seventeen 1s -> 1
        self.assertEqual(identifiers.vin_check_digit(np.array(["1M8GDM9A0KP042788", "11111111111111111"])).tolist(), ["X", "1"])
        np.testing.assert_array_equal(validate.vin_check_digit(pd.Series(["1M8GDM9A0KP042788", "11111111111111111"])), ["X", "1"])

    def test_policy_number_check_digits(self) -> None:
        serial, code = np.array([830_512, 1_203_417, 9_999_999]), ["LFM", "PPC", "LFP"]
        check = identifiers.mod97_check(serial, code)
        numbers = [f"{s:07d}-{c}-{k:02d}" for s, c, k in zip(serial, code, check)]
        self.assertTrue(all(identifiers.policy_number_is_valid(x) for x in numbers))
        self.assertFalse(identifiers.policy_number_is_valid(numbers[0][:-2] + f"{(check[0] + 1) % 100:02d}"))
        self.assertFalse(identifiers.policy_number_is_valid("0830521" + numbers[0][7:]))      # two digits swapped

    def test_full_vins_are_unique_and_valid(self) -> None:
        r = np.random.default_rng(4)
        group = r.integers(0, 40, 5_000)
        pattern = np.array([f"0AB{g:05d}*K"[:8] + "*K" for g in group])
        vins = identifiers.full_vins(pattern, np.array(["Make"] * len(group)), group, r)
        self.assertEqual(len(set(vins)), len(vins))
        body = np.array([v[:8] + "0" + v[9:] for v in vins])
        np.testing.assert_array_equal(identifiers.vin_check_digit(body), np.array([v[8] for v in vins]))


class SettlementAndNewCustomerTest(unittest.TestCase):
    def test_settlements_are_round_and_within_one_step(self) -> None:
        r = np.random.default_rng(6)
        x = 20_000 * np.exp(1.4 * r.standard_normal(50_000))
        out = truth.round_settlement(x, r)
        cents = np.round(out * 100).astype(np.int64)
        self.assertGreater((cents % 5_000 == 0).mean(), 0.80)              # multiples of $50, but for the exact ones
        self.assertTrue((out > 0).all() and (np.abs(out - x) <= np.maximum(0.05 * x, 100)).all())
        self.assertLess(abs(out.sum() / x.sum() - 1), 0.002)               # rounding does not move the total
        for limit in (25_000, 50_000, 100_000, 250_000):                   # every step divides every limit
            self.assertTrue(all(limit % (2 * step) == 0 for _, step in C.SETTLEMENT_STEPS))

    def test_new_customer_multiplier_fades(self) -> None:
        t0 = np.zeros(4)
        f = truth.new_customer_factor(t0, np.array([0, 180, 365, 1825]), np.array([180, 365, 730, 2190]))
        self.assertTrue((np.diff(f) < 0).all() and f[0] > 1.25 and f[-1] < 1.02)
        days = truth.new_customer_days(np.zeros(20_000), np.zeros(20_000, dtype=int), np.full(20_000, 365), np.random.default_rng(8))
        self.assertTrue(((days >= 0) & (days < 365)).all())
        self.assertGreater((days < 90).mean(), 0.33)                        # the extra claims come early (a quarter would be even)


class MarketAndLedgerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.cal = refdata.load(C.Config()).cal

    def test_a_rate_increase_opens_a_gap_that_the_market_closes(self) -> None:
        cal = self.cal
        day = lambda d: int((np.datetime64(d) - cal.start).astype(int))
        ref = day(C.MARKET_REFERENCE_DATE)
        self.assertAlmostEqual(float(market.gap(cal, ref)), 0.0, places=6)
        for d, change in C.RATE_CHANGES:
            if change >= 0.05:      # dearer than the market the day an increase lands, less so three months on
                before, on, later = (float(market.gap(cal, day(d) + k)) for k in (-1, 0, 90))
                self.assertAlmostEqual(on - before, np.log(1 + change), places=2)
                self.assertLess(later, on)
        # the market's level compounds each year's change
        year_end = cal.market_level[day("2023-01-01")] / cal.market_level[day("2022-01-01")]
        self.assertAlmostEqual(float(year_end), 1 + C.MARKET_RATE_CHANGE[2022], places=3)

    def test_conversion_falls_as_the_gap_widens_and_new_business_follows(self) -> None:
        cal = self.cal
        months = np.arange(60)
        conv, shop = market.conversion(cal, months), market.shopping(cal, months)
        gap = market.gap(cal, cal.day_of(months, 15))
        self.assertTrue((np.corrcoef(gap, conv[0])[0, 1] < -0.95) and (conv > 0).all() and (conv < 1).all())
        self.assertTrue((conv[1] > conv[0]).all() and (conv[0] > conv[2]).all())      # exclusive > independent > direct
        w = market.month_weights(cal, 60, shoppers=False)
        np.testing.assert_allclose(w, shop[None, :] * conv)
        np.testing.assert_allclose(market.month_weights(cal, 60, shoppers=True), np.tile(shop, (3, 1)))
        march, december = shop[2::12].mean(), shop[11::12].mean()
        self.assertGreater(march / december, 1.2)
        self.assertAlmostEqual(float(market.bind_p(np.array([0]), np.array([0.0]))[0]), C.QUOTE_CONVERSION["Independent Agent"], places=9)

    def test_unearned_premium_runs_off_evenly(self) -> None:
        amount, eff, exp, booked = (np.array(v) for v in ([36_500, 36_500, -7_300], [0, 0, 292], [365, 365, 365], [0, 400, 300]))
        self.assertEqual(ledger.unearned(amount, eff, exp, booked, -1).tolist(), [0, 0, 0])            # not yet booked
        self.assertEqual(ledger.unearned(amount, eff, exp, booked, 0).tolist(), [36_400, 0, 0])        # one day earned
        self.assertEqual(ledger.unearned(amount, eff, exp, booked, 299).tolist(), [6_500, 0, 0])
        self.assertEqual(ledger.unearned(amount, eff, exp, booked, 300).tolist(), [6_400, 0, -6_400])  # a return booked late
        self.assertEqual(ledger.unearned(amount, eff, exp, booked, 364).tolist(), [0, 0, 0])
        self.assertEqual(ledger.unearned(amount, eff, exp, booked, 400).tolist(), [0, 0, 0])           # booked after it expired
        self.assertEqual(int(ledger.accounting_day(np.array([10]), np.array([3]))[0]), 10)

    def test_a_car_loses_value_with_age_and_never_tops_a_new_one(self) -> None:
        cal = self.cal
        day = int((np.datetime64("2024-07-01") - cal.start).astype(int))
        years = np.arange(2025, 1995, -1)
        value = truth.actual_cash_value(np.full(len(years), 30_000.0), years, np.full(len(years), day), cal)
        self.assertTrue((np.diff(value) <= 0).all())
        self.assertLessEqual(value.max(), 30_000 * C.NEW_VALUE_CAP + 1e-6)
        ten = value[years == 2014][0]
        self.assertTrue(0.30 * 30_000 < ten < 0.50 * 30_000)                 # about 40% of the base price at ten years
        self.assertGreaterEqual(value.min(), C.MIN_VEHICLE_VALUE)
        dearer = truth.actual_cash_value(np.array([30_000.0]), np.array([2014]), np.array([day]), cal,
                                         level_day=np.array([int((np.datetime64("2022-07-01") - cal.start).astype(int))]))
        self.assertGreater(dearer[0], ten)                                   # used cars were dearer in 2022


class MidDecemberValuationTest(unittest.TestCase):
    """A valuation in mid-December leaves that year open: the ledger closes only the years whose 31 December is in
    the extract, each once, on that day (ledger.build)."""

    def test_current_year_left_open(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = replace(C.Config(), n_policies=500, seed=11, valuation="2025-12-15", out_dir=Path(tmp))
            summary = generate(cfg)
            gl = pd.read_csv(Path(tmp) / "gl_journal.csv")
            closing = gl[gl["journal_type"] == "Year-end closing"]
            self.assertEqual(sorted(closing["accounting_period"].str[:4].unique()), ["2022", "2023", "2024"])
            self.assertTrue((closing["posting_date"].str[5:] == "12-31").all())
            self.assertFalse(closing[closing["account_number"] == 3000].duplicated(["company_id", "accounting_period"]).any())
            # the year to date stays on the income statement accounts
            acct = pd.read_csv(Path(tmp) / "gl_account.csv")
            income = acct.loc[acct["financial_statement"] == "Income statement", "account_number"]
            ytd = gl[gl["account_number"].isin(income) & (gl["accounting_period"].str[:4] == "2025")]
            self.assertGreater((ytd["debit"] - ytd["credit"]).abs().sum(), 0)
            t = validate.rebuild(validate.load(Path(tmp)), summary["start"], summary["valuation"])
            rep, out = validate.Report(), io.StringIO()
            with contextlib.redirect_stdout(out):
                validate.integrity_ledger(rep, t["gl_journal"], t["gl_account"], t["agency_statement"], t["premium_transaction"],
                                          t["policy"], t["policy_term"], t["billing_invoice"], t["billing_receipt"],
                                          t["claim_payment"], t["claim"], t["claim_feature"], t["claim_reserve_transaction"],
                                          t["agency"], np.datetime64(summary["start"]), np.datetime64(summary["valuation"]))
            self.assertEqual(rep.failures, 0, out.getvalue())


class LitigationTimelineTest(unittest.TestCase):
    def test_a_short_claim_runs_longer_instead_of_suing_before_the_attorney(self) -> None:
        """Seed 7 produced a bodily injury feature opened on its loss date and drawn to close 171 days later,
        with an attorney retained on day 156. Fitting the suit 30 days before that close put it on day 141,
        before the attorney. The close now moves instead."""
        day, opened, close = np.array([0]), np.array([0]), np.array([171])
        attorney, suit, close = litigation_timeline(day, opened, close, np.array([156]), np.array([60]), np.array([30]))
        self.assertEqual((attorney[0], suit[0], close[0]), (156, 216, 246))

    def test_order_holds_for_any_draw(self) -> None:
        r = np.random.default_rng(7)
        n = 200_000
        day = r.integers(0, 1500, n)
        opened = day + np.where(r.random(n) < 0.8, 0, r.integers(0, 701, n))        # claims presented up to 700 days on
        close = opened + r.integers(1, 900, n)                                       # including far too short to litigate
        attorney, suit, closed = litigation_timeline(day, opened, close, r.integers(1, 181, n), r.integers(60, 421, n),
                                                     30 + r.integers(0, 400, n))
        self.assertTrue((attorney >= day).all() and (suit >= attorney).all() and (suit >= opened).all())
        self.assertTrue((suit <= day + SUIT_LIMIT_DAYS).all())
        self.assertTrue((closed >= suit + 30).all() and (closed >= close).all())


class LimitTest(unittest.TestCase):
    def test_per_accident_limit_is_shared_to_the_cent(self) -> None:
        paid = np.array([30_000.00, 30_000.00, 0.0, 10_000.01, 5.0, 5.0, 100.0, 40.0])
        accident = np.array([0, 0, 0, 0, 1, 1, 2, 3])
        out = truth.cap_per_accident(paid, accident, 4, np.array([50_000.0, 20.0, 0.0, 100.0]))
        cents = np.round(out * 100).astype(int)
        self.assertEqual(np.bincount(accident, cents).tolist(), [5_000_000, 1_000, 0, 4_000])   # exactly the limit, or less
        self.assertEqual(cents[2], 0)                               # a claimant paid nothing stays at nothing
        self.assertTrue((out <= paid).all())
        self.assertEqual(out[4:6].tolist(), [5.0, 5.0])             # under the limit: untouched

    def test_random_accidents_never_exceed_their_limit(self) -> None:
        r = np.random.default_rng(3)
        k = r.integers(1, 5, 20_000)
        accident = np.repeat(np.arange(len(k)), k)
        paid = np.round(np.minimum(20_000 * np.exp(1.4 * r.standard_normal(len(accident))), 25_000), 2) * (r.random(len(accident)) > 0.14)
        out = truth.cap_per_accident(paid, accident, len(k), np.full(len(k), 50_000.0))
        total = np.bincount(accident, np.round(out * 100).astype(int))
        before = np.bincount(accident, np.round(paid * 100).astype(int))
        self.assertTrue((total <= 5_000_000).all())
        self.assertTrue((total[before > 5_000_000] == 5_000_000).all())
        self.assertTrue((total[before <= 5_000_000] == before[before <= 5_000_000]).all())

    def test_underinsured_benefit_is_reduced_by_the_other_insurer(self) -> None:
        benefit, other = truth.underinsured(np.array([80_000.0, 20_000.0, 300_000.0]), 100_000, np.array([25_000, 25_000, 250_000]))
        self.assertEqual(benefit.tolist(), [55_000.0, 0.0, 0.0])
        self.assertEqual(other.tolist(), [25_000.0, 20_000.0, 250_000.0])

    def test_underinsured_allows_for_the_other_insurers_per_accident_limit(self) -> None:
        # three injured occupants with $40,000 each against an at-fault driver insured for 25/50: that insurer
        # pays $50,000 in all, not 3 x $25,000, so our underinsured cover owes $70,000, not $45,000
        gross, accident = np.full(3, 40_000.0), np.zeros(3, dtype=int)
        benefit, other = truth.underinsured(gross, 100_000, np.full(3, 25_000.0), accident, 1, np.array([50_000.0]))
        self.assertAlmostEqual(other.sum(), 50_000.0, places=2)
        self.assertAlmostEqual(benefit.sum(), 70_000.0, places=2)
        self.assertGreater(truth.AGG_SHARE["UIM"].max(), 1.0)       # the expected loss allows for it too


class ReserveSharingTest(unittest.TestCase):
    """Claimants of one accident share its per-accident limit, from what is known on each day."""

    def setUp(self) -> None:
        self.cal = Calendar(start=np.datetime64("2022-01-01"), valuation_day=2000, horizon=2001)     # day 0 is a Saturday
        self.feat = pd.DataFrame(dict(occ=[0, 0], cvg=["BI", "BI"], room=[50_000.0, 50_000.0]), index=[10, 11])

    def share(self, rows) -> pd.DataFrame:
        """rows: (feature, day, order, transaction, the reserve it wants, paid to date)."""
        ev = pd.DataFrame(rows, columns=["fid", "day", "order", "txn", "want", "paid"]).assign(est=np.nan, pay=0.0)
        ev = ev.sort_values(["fid", "day", "order"], kind="stable").reset_index(drop=True)
        out, bal = claims._share_accident_limit(ev.drop(columns=["want", "paid"]), ev.want.to_numpy(float),
                                                ev.paid.to_numpy(float), self.feat, self.cal)
        return out.assign(bal=bal)

    def test_a_new_claimant_shares_the_limit_and_a_settlement_frees_it(self) -> None:
        # Monday: A reserved at $30,000. Tuesday: B too, so the two share $50,000. Wednesday: B settles for $10,000
        out = self.share([(10, 2, 0, "Initial Reserve", 30_000, 0), (11, 3, 0, "Initial Reserve", 30_000, 0),
                          (11, 4, 1, "Payment", 20_000, 10_000), (11, 4, 2, "Close", 0, 10_000)])
        a, b = out[out.fid == 10], out[out.fid == 11]
        self.assertEqual(a.bal.tolist(), [30_000, 25_000, 30_000])          # cut when B arrives, restored when B settles
        self.assertEqual(a.txn.tolist(), ["Initial Reserve", "Reserve Review", "Reserve Review"])
        self.assertEqual(a.day.tolist(), [2, 3, 4])
        self.assertEqual(b.bal.tolist(), [25_000, 15_000, 0])

    def test_a_weekend_reserve_takes_only_the_room_left(self) -> None:
        # B is reported on Saturday (day 7): its formula reserve gets what A leaves; Monday's review shares the limit
        out = self.share([(10, 2, 0, "Initial Reserve", 30_000, 0), (11, 7, 0, "Initial Reserve", 30_000, 0),
                          (11, 9, 0, "Reserve Review", 30_000, 0)])
        a, b = out[out.fid == 10], out[out.fid == 11]
        self.assertEqual(b.bal.tolist(), [20_000, 25_000])
        self.assertEqual(a.bal.tolist(), [30_000, 25_000])
        self.assertTrue(self.cal.is_business(a.day.to_numpy()[1:]).all())     # changes made by an adjuster: business days

    def test_never_more_than_the_limit_whatever_the_estimates(self) -> None:
        r = np.random.default_rng(4)
        rows = []
        for fid in (10, 11):
            days = np.sort(r.choice(np.arange(2, 200), 12, replace=False))
            paid = np.cumsum(np.where(r.random(12) < 0.3, r.uniform(0, 4_000, 12), 0.0))
            rows += [(fid, int(d), 0, "Reserve Review", float(w), float(p)) for d, w, p in zip(days, r.uniform(0, 60_000, 12), paid)]
        out = self.share(rows)
        ev = pd.DataFrame(rows, columns=["fid", "day", "order", "txn", "want", "paid"])
        for day in np.unique(out.day):
            state = out[out.day <= day].groupby("fid").bal.last()
            spent = ev[ev.day <= day].groupby("fid").paid.max()
            self.assertLessEqual(state.sum() + spent.sum(), 50_000 + 0.01)


class ExperienceRatingTest(unittest.TestCase):
    def test_experience_is_unbiased_and_credibility_grows_with_claims(self) -> None:
        y = {k: np.full(200_000, 50.0) for k in C.COVERAGES}
        loss, count = rating.experience(y, np.random.default_rng(8))
        self.assertEqual(set(loss), set(C.COVERAGES) - set(C.LOADED_COVERAGES))      # gap cover is a load, not fitted
        for k in rating.FITTED_COVERAGES:
            self.assertAlmostEqual(loss[k].sum() / (y[k].sum() * C.EXPERIENCE_YEARS), 1.0, delta=0.05)
            self.assertTrue(((loss[k] > 0) == (count[k] > 0)).all())
        z = rating.credibility(np.array([0, 100, 1_082 * 2, 10 ** 6]), 1.0)
        self.assertEqual(z[0], 0.0)
        self.assertTrue(0 < z[1] < z[2] and z[2] == z[3] == 1.0)       # full credibility at 1,082 x (1 + CV^2) claims


class NewCoverageFunctionsTest(unittest.TestCase):
    """The pure functions behind roadside assistance, uninsured motorist property damage and excluded drivers."""

    def test_excluded_share_keeps_the_overall_share_and_tilts_by_tier(self) -> None:
        tier = np.repeat([0, 1, 2], [300, 500, 200])
        p = population.excluded_share(tier)
        self.assertAlmostEqual(p.mean(), C.EXCLUDED["share"], places=12)
        self.assertTrue(p[0] < p[300] < p[-1])                        # preferred, standard, non-standard
        self.assertEqual(len(population.excluded_share(np.zeros(0, dtype=int))), 0)

    def test_uninsured_property_damage_only_without_collision(self) -> None:
        has_coll = np.repeat([True, False], 50_000)
        u = population.draw_umpd(np.random.default_rng(3), has_coll)
        self.assertFalse(u[has_coll].any())
        self.assertAlmostEqual(u[~has_coll].mean(), C.UMPD["takeup"], delta=0.01)

    def test_a_thin_coverage_takes_the_bureau_level_by_its_credibility(self) -> None:
        cv = 1.0
        full = C.FULL_CREDIBILITY_CLAIMS * (1 + cv ** 2)
        self.assertEqual(rating.bureau_level(500.0, 0, 100.0, cv, 0.0), 100.0)                 # no claims: the bureau's
        self.assertEqual(rating.bureau_level(500.0, full, 100.0, cv, 0.0), 500.0)              # fully credible: its own
        self.assertAlmostEqual(rating.bureau_level(500.0, full / 4, 100.0, cv, 0.0), 300.0)    # Z = 0.5
        self.assertAlmostEqual(rating.bureau_level(0.0, 0, 100.0, cv, np.log(1.1)), 110.0)     # the bureau is off by 10%

    def test_a_part_drawn_apart_leaves_the_other_experience_as_it_was(self) -> None:
        n = 50_000
        y = {k: np.full(n, 40.0) for k in C.COVERAGES}
        base_loss, base_count = rating.experience(y, np.random.default_rng(8))
        more = dict(y, TOW=y["TOW"] + 25.0)
        loss, count = rating.experience(more, np.random.default_rng(8), {"UMPD": np.random.default_rng(1)},
                                        {"TOW": (np.full(n, 25.0), np.random.default_rng(2))})
        for k in rating.FITTED_COVERAGES:                 # (a loaded coverage, gap, has no experience of its own)
            if k not in ("TOW", "UMPD"):
                self.assertTrue(np.array_equal(loss[k], base_loss[k]) and np.array_equal(count[k], base_count[k]), k)
        self.assertTrue((count["TOW"] >= base_count["TOW"]).all())           # the claims it had, and the added part's
        self.assertGreater(count["TOW"].sum(), 1.4 * base_count["TOW"].sum())
        self.assertAlmostEqual(loss["TOW"].sum() / (more["TOW"].sum() * C.EXPERIENCE_YEARS), 1.0, delta=0.05)
        self.assertFalse(np.array_equal(count["UMPD"], base_count["UMPD"]))  # from its own stream

    def test_excluded_members_are_listed_after_the_rated_drivers(self) -> None:
        from types import SimpleNamespace
        drv = pd.DataFrame({"drv": [0, 1, 2], "pol": [0, 0, 1], "first_name": ["A", "B", "C"]})
        inc = pd.DataFrame({"drv": [1], "day": [5]})
        ex = pd.DataFrame({"drv": [0], "pol": [1], "first_name": ["D"], "other": [9]})
        xi = pd.DataFrame({"drv": [0, 0], "day": [1, 2], "other": [0, 0]})
        both, incidents, excluded = tables.with_excluded(SimpleNamespace(drv=drv, incidents=inc, excl=ex, excl_incidents=xi))
        self.assertEqual(both.drv.tolist(), [0, 1, 2, 3])
        self.assertEqual(list(both.columns), list(drv.columns))
        self.assertEqual(excluded.tolist(), [False, False, False, True])
        self.assertEqual(incidents.drv.tolist(), [1, 3, 3])
        same, _, none = tables.with_excluded(SimpleNamespace(drv=drv, incidents=inc, excl=None, excl_incidents=None))
        self.assertTrue(same is drv and not none.any())


class SideLossesTest(unittest.TestCase):
    """Roadside calls, uninsured motorist property damage claims and excluded drivers' crashes as truth.simulate
    makes them, on one book's cars over four years."""

    @classmethod
    def setUpClass(cls) -> None:
        cfg = replace(C.Config(), n_policies=1500, seed=5)
        cls.ref = refdata.load(cfg)
        cls.pop = population.build(cfg, cls.ref)
        cls.st = truth.Static.build(cls.pop, cls.ref)
        V = np.arange(len(cls.st.v["pol"]))
        s = np.maximum(cls.st.p["first_day"][cls.st.v["pol"]], 0)
        cls.c = truth.context(cls.st, cls.ref.cal, V, s, s + 1460)

    def losses(self, main: int, side: int, c: dict = None):
        return truth.simulate(c or self.c, self.st, self.ref.cal, np.random.default_rng(main), 0, side=np.random.default_rng(side))

    def test_they_draw_from_their_own_stream(self) -> None:
        """Another side stream changes the roadside calls and nothing else."""
        (occ_a, feat_a, wr_a, *_), (occ_b, feat_b, wr_b, *_) = self.losses(1, 7), self.losses(1, 8)
        own = lambda occ: (occ.peril == "ROADSIDE") | (occ.excl >= 0)
        a, b = occ_a[~own(occ_a)].reset_index(drop=True), occ_b[~own(occ_b)].reset_index(drop=True)
        self.assertTrue(a.equals(b))
        self.assertTrue(feat_a[feat_a.occ.isin(a.occ)].reset_index(drop=True).equals(feat_b[feat_b.occ.isin(b.occ)].reset_index(drop=True)))
        self.assertTrue(wr_a.reset_index(drop=True).equals(wr_b.reset_index(drop=True)))
        self.assertFalse(occ_a[own(occ_a)].day.tolist() == occ_b[own(occ_b)].day.tolist())

    def test_a_roadside_call_is_one_tow_on_a_car_with_the_cover(self) -> None:
        occ, feat, *_ = self.losses(1, 7)
        c = self.c
        road = occ[occ.peril == "ROADSIDE"]
        f = feat[feat.occ.isin(road.occ)]
        self.assertGreater(len(road), 100)
        self.assertTrue((f.cvg == "TOW").all() and f.occ.is_unique and len(f) == len(road))
        self.assertTrue(c["has_tow"][road.vrow.to_numpy()].all())
        self.assertTrue((f.paid <= C.TOWING_LIMIT).all() and (f.subro == 0).all() and not f.total.any())
        self.assertTrue((road.drv == -1).all() and not road.at_fault.any() and (road.excl == -1).all())
        expected = (c["rate"]["ROADSIDE"] * c["expo"]["ROADSIDE"] * c["has_tow"]).sum()
        self.assertAlmostEqual(len(road) / expected, 1.0, delta=0.15)
        # an old car calls more often than a new one
        self.assertGreater(c["rate"]["ROADSIDE"].max(), 2 * c["rate"]["ROADSIDE"].min())
        # and the expected towing loss carries the calls
        tow = truth.expected(c, self.ref.cal)["TOW"]
        self.assertTrue((tow >= truth.expected_roadside(c) - 1e-12).all() and (tow[~c["has_tow"]] == 0).all())

    def test_uninsured_property_damage_pays_within_its_limit_without_collision(self) -> None:
        c, U = self.c, C.UMPD
        self.assertTrue(c["has_umpd"].any() and not (c["has_umpd"] & c["has_coll"]).any())
        parts = []
        for main in range(12):                                  # several runs: the claims are few
            occ, feat, *_ = self.losses(main, 7)
            u = feat[feat.cvg == "UMPD"].merge(occ[["occ", "vrow", "peril", "other_uninsured"]], on="occ")
            self.assertFalse(feat[feat.occ.isin(u.occ) & feat.cvg.isin(["COLL", "RENT"])].shape[0])
            parts.append(u)
        u = pd.concat(parts, ignore_index=True)
        self.assertGreater(len(u), 10)
        vr = u.vrow.to_numpy()
        self.assertTrue(c["has_umpd"][vr].all() and (u.peril == "NAF").all() and u.other_uninsured.all())
        cap = np.maximum(np.minimum(c["acv"][vr], U["limit"]) - U["deductible"], 0)
        self.assertTrue((u.paid <= cap + 1e-9).all() and (u.subro == 0).all() and not u.retained.any())
        self.assertTrue((u.paid[u.cwp.to_numpy().astype(bool)] == 0).all())
        whole = u.total.to_numpy().astype(bool)
        self.assertTrue((c["acv"][vr][whole] <= U["limit"]).all() and (u.salvage[~whole] == 0).all())
        self.assertTrue((u.paid[whole] == c["acv"][vr][whole] - U["deductible"]).all())      # the car's value less the deductible
        # the answer key expects a loss exactly on the cars that carry it
        expected = truth.expected(c, self.ref.cal)["UMPD"]
        self.assertTrue(((expected > 0) == c["has_umpd"]).all())

    def test_a_crash_with_an_excluded_driver_is_claimed_and_denied(self) -> None:
        c = dict(self.c, excl_rate={k: v * 40 for k, v in self.c["excl_rate"].items()})      # enough of them to look at
        occ, feat, wrecks, deaths, _ = self.losses(1, 7, c)
        x = occ[occ.excl >= 0]
        f = feat[feat.occ.isin(x.occ)]
        self.assertGreater(len(x), 20)
        self.assertTrue((x.excl.to_numpy() == self.st.excl_of[x.pol.to_numpy()]).all())     # the policy's own excluded member
        self.assertTrue(x.at_fault.all() and x.peril.isin(["AF_MV", "AF_SV"]).all() and (x.drv == -1).all())
        self.assertTrue(f.cwp.all() and (f.paid == 0).all() and not f.total.any() and (f.salvage == 0).all())
        self.assertTrue(f.cvg.isin(["PD", "BI", "COLL"]).all() and {"PD", "BI", "COLL"} <= set(f.cvg))
        coll = f[f.cvg == "COLL"].merge(x[["occ", "vrow"]], on="occ")
        self.assertTrue(c["has_coll"][coll.vrow.to_numpy()].all())
        self.assertFalse(wrecks.occ.isin(x.occ).any() or deaths.occ.isin(x.occ).any())
        # no excluded member, no such crash; and they cost nothing in the answer key
        self.assertTrue((c["excl_rate"]["AF_MV"][c["excl"] < 0] == 0).all() and (self.c["excl_rate"]["AF_MV"][c["excl"] >= 0] > 0).all())
        a, b = truth.expected(self.c, self.ref.cal), truth.expected(c, self.ref.cal)
        self.assertTrue(all(np.array_equal(a[k], b[k]) for k in a))


class TelematicsAssignmentTest(unittest.TestCase):
    """A score is the driving of the driver assigned to the car at the time (simulate._scored_parts)."""
    log = dict(log_veh=[5, 5, 7], log_day=[simulate.OPENING, 100, simulate.OPENING], log_drv=[10, 11, 20])

    def split(self, log, ws=0, we=90):
        return [tuple(int(x) for x in a) for a in zip(*telematics.split_windows(
            log["log_veh"], log["log_day"], log["log_drv"], np.array([5]), np.array([ws]), np.array([we])))]

    def test_a_later_takeover_leaves_an_earlier_score_alone(self) -> None:
        # a spouse takes the car over on day 100, after the window ends on day 90
        self.assertEqual(self.split(self.log), [(0, 0, 90, 10)])
        for later in (91, 150, 400):         # moving the takeover anywhere after the window changes nothing
            self.assertEqual(self.split({**self.log, "log_day": [simulate.OPENING, later, simulate.OPENING]}), [(0, 0, 90, 10)])
        self.assertEqual(self.split({**self.log, "log_day": [simulate.OPENING, 90, simulate.OPENING]}), [(0, 0, 90, 10)])

    def test_a_change_inside_the_window_splits_it(self) -> None:
        log = {**self.log, "log_day": [simulate.OPENING, 50, simulate.OPENING]}
        self.assertEqual(self.split(log), [(0, 0, 50, 10), (0, 50, 90, 11)])
        # a move (same driver, new garaging ZIP) is not a change of driver
        log = dict(log_veh=[5, 5, 5], log_day=[simulate.OPENING, 30, 60], log_drv=[10, 10, 11])
        self.assertEqual(self.split(log), [(0, 0, 60, 10), (0, 60, 90, 11)])

    def test_scores_do_not_depend_on_later_assignments(self) -> None:
        """With the same draws, the metrics of an earlier window are the same however the car is assigned later."""
        def metrics(log):
            w, s, e, d = telematics.split_windows(log["log_veh"], log["log_day"], log["log_drv"], np.array([5, 7]),
                                                  np.array([0, 0]), np.array([90, 90]))
            prop = np.array([0.7, 1.4, 1.0])[d - 10 if (d < 20).all() else np.where(d < 20, d - 10, 2)]
            return telematics.metrics(np.random.default_rng(3), prop, np.full(len(d), 40.0), np.full(len(d), 9000.0),
                                      np.full(len(d), 5000.0), e - s)
        a = metrics(self.log)
        b = metrics({**self.log, "log_day": [simulate.OPENING, 300, simulate.OPENING]})
        for k in a:
            np.testing.assert_array_equal(a[k], b[k])


class RecoveryTimingTest(unittest.TestCase):
    """validate.recoveries_ahead flags a feature whose recoveries ran ahead of its paid loss on some day: the
    audit's case of a subrogation receipt that included a supplement paid only after a later reopening."""

    def test_recovery_ahead_of_a_later_supplement(self):
        pay = pd.DataFrame(dict(
            claim_feature_id=[1, 1, 1, 2, 2, 2],
            payment_date=["2022-03-03", "2022-05-17", "2022-09-06", "2022-03-03", "2022-05-17", "2022-09-06"],
            payment_type=["Loss", "Subrogation Recovery", "Loss", "Loss", "Subrogation Recovery", "Loss"],
            amount=[10_096.01, -10_620.84, 2_441.40, 10_096.01, -8_500.00, 2_441.40]))
        self.assertEqual(list(validate.recoveries_ahead(pay)), [1])


class CrashDeathTest(unittest.TestCase):
    """simulate._crash_deaths: a listed driver killed in a crash, at the wheel or riding along, leaves the policy the
    day after the death; the policy's rows end that day, nothing on it from that day is kept, and the dead drive
    nothing after the crash."""

    def test_cut_and_event(self):
        from types import SimpleNamespace
        T = SimpleNamespace(s=np.zeros(2, dtype=np.int64), x_pol=np.array([180, 180]))
        vp = np.array([0, 0, 1])                     # two cars on policy 0, one on policy 1
        b = np.array([100, 100, 100])
        nb = np.array([100, 100])
        occ = pd.DataFrame(dict(occ=[1, 2, 3, 4, 5], vrow=[0, 1, 1, 1, 2], day=[10, 8, 12, 15, 20], drv=[7, 8, 7, 8, 9]))
        feat = pd.DataFrame(dict(occ=[1, 2, 3, 4, 5], death=[True, False, False, False, False]))
        deaths = pd.DataFrame(dict(occ=[1], vrow=[0], pol=[0], drv=[7], day=[10], death_delay=[3]))
        occ2, feat2, stop, how, b2, ev = simulate._crash_deaths(T, np.array([7, 9]), vp, b, nb, np.ones(3, dtype=bool), occ, feat, deaths,
                                                                np.full(3, -1), np.zeros(3, dtype=int))
        self.assertEqual(sorted(occ2.occ), [1, 2, 5])          # 3: the victim driving after the crash; 4: after leaving
        self.assertEqual(list(b2), [14, 14, 100])              # died three days after the crash, left the day after
        self.assertEqual(list(nb), [14, 100])
        self.assertEqual(ev[["pol", "day", "target", "extra"]].values.tolist(), [[0, 14, 7, simulate.CRASH_DEATH]])
        self.assertTrue(feat2.set_index("occ").death[1])

    def test_not_fatal_when_the_period_has_begun(self):
        from types import SimpleNamespace
        T = SimpleNamespace(s=np.zeros(1, dtype=np.int64), x_pol=np.array([180]))
        occ = pd.DataFrame(dict(occ=[1], vrow=[0], day=[10], drv=[7]))
        feat = pd.DataFrame(dict(occ=[1], death=[True]))
        deaths = pd.DataFrame(dict(occ=[1], vrow=[0], pol=[0], drv=[7], day=[10], death_delay=[0]))
        _, feat2, _, _, _, ev = simulate._crash_deaths(T, np.array([7]), np.array([0]), np.array([100]), np.array([100]), np.array([False]),
                                                       occ, feat, deaths, np.full(1, -1), np.zeros(1, dtype=int))
        self.assertEqual(len(ev), 0)
        self.assertFalse(feat2.death.any())

    def test_driver_and_passenger_die_together(self):
        from types import SimpleNamespace
        T = SimpleNamespace(s=np.zeros(1, dtype=np.int64), x_pol=np.array([180]))
        vp, b, nb = np.array([0, 0]), np.array([100, 100]), np.array([100])
        # crash 1 (day 10) kills driver 7 and their passenger 8, the named insured; crash 3 (day 12) would kill 9, but
        # the policy has one fatal crash a period: 9 is badly hurt instead
        occ = pd.DataFrame(dict(occ=[1, 2, 3], vrow=[0, 1, 1], day=[10, 11, 12], drv=[7, 8, 9]))
        feat = pd.DataFrame(dict(occ=[1, 1, 3], death=[True, True, True]))
        deaths = pd.DataFrame(dict(occ=[1, 1, 3], vrow=[0, 0, 1], pol=[0, 0, 0], drv=[8, 7, 9], day=[10, 10, 12],
                                   death_delay=[2, 2, 0]))
        occ2, feat2, _, _, b2, ev = simulate._crash_deaths(T, np.array([8]), vp, b, nb, np.ones(2, dtype=bool), occ, feat,
                                                           deaths, np.full(2, -1), np.zeros(2, dtype=int))
        self.assertEqual(sorted(occ2.occ), [1, 3])             # 2: the passenger driving after the crash
        self.assertEqual(list(b2), [13, 13])
        # both leave the same day, the named insured last (so the spouse does not take the policy over)
        self.assertEqual(ev[["day", "target"]].values.tolist(), [[13, 7], [13, 8]])
        self.assertEqual(feat2.death.tolist(), [True, True, False])


class RemovalAndEventsTest(unittest.TestCase):
    """A car written off while another stays ends the policy's period that day, with the removal recorded
    (simulate._cut_at_removal); a scheduled change that could not happen as the policy stands sets no boundary
    (simulate._feasible)."""

    def test_cut_at_removal(self):
        from types import SimpleNamespace
        T = SimpleNamespace(s=np.zeros(2, dtype=np.int64), x_pol=np.array([180, 180]))
        V = np.array([10, 11, 12])                   # cars 10 and 11 on policy 0, car 12 alone on policy 1
        vp = np.array([0, 0, 1])
        b, nb = np.array([100, 100, 100]), np.array([100, 100])
        stop = np.array([39, -1, 49])                # car 10 written off on day 39, car 12 on day 49
        occ = pd.DataFrame(dict(occ=[1, 2, 3], vrow=[0, 1, 1], day=[39, 20, 60], drv=[5, 6, 6]))
        feat = pd.DataFrame(dict(occ=[1, 2, 3]))
        occ2, _, stop2, _, b2, ev = simulate._cut_at_removal(T, V, vp, b, nb, np.ones(3, dtype=bool), occ, feat, stop,
                                                             np.where(stop >= 0, 1, 0))
        self.assertEqual(list(b2), [40, 40, 100])    # policy 0's other car is re-rated from the removal
        self.assertEqual(list(nb), [40, 100])
        self.assertEqual(sorted(occ2.occ), [1, 2])   # the other car's loss after the removal is simulated again
        self.assertEqual(ev[["pol", "day", "kind", "target", "extra"]].values.tolist(),
                         [[0, 40, simulate.SELL, 10, simulate.WRECKED]])
        self.assertEqual(list(stop2), [39, -1, 49])   # a one-car policy: nothing to re-rate

    def test_infeasible_changes_dropped(self):
        from types import SimpleNamespace
        v = {"pol": np.array([0, 0, 1]), "active": np.array([True, False, True])}
        drv = pd.DataFrame(dict(pol=[0, 1, 1], active=[True, True, False], role=[0, 0, 1], marital=["M", "S", "M"],
                                dob_day=[-12000, -9000, -9000]))
        sim = SimpleNamespace(st=SimpleNamespace(v=v, p={"ni_drv": np.array([0, 1])}), pop=SimpleNamespace(drv=drv))
        T = SimpleNamespace(s=np.zeros(2, dtype=np.int64))
        ev = pd.DataFrame(dict(
            pol=[0, 0, 1, 1, 0, 1, 1], day=[50] * 7,
            kind=[simulate.TRADE, simulate.TRADE, simulate.SELL, simulate.SELL, simulate.MARRY, simulate.LEAVE, simulate.MOVE],
            target=[0, 1, 2, 2, -1, 2, -1], extra=[-1, -1, -1, simulate.WRECKED, -1, 4, 0]))
        # a trade of a car still on (yes) or gone (no); a sale from a one-car household (no); a write-off's record
        # (yes); a married named insured's marriage (no); a driver already gone leaving (no); a move (yes)
        self.assertEqual(simulate._feasible(sim, T, ev).tolist(), [True, False, False, True, False, False, True])


class KnownRemovalTest(unittest.TestCase):
    """A car written off is removed (backdated) once the company knows of it: the policy's period is cut, and re-rated
    from the day it was known; a removal not known by the valuation date is not made. A rental stops when the
    household's only driver dies; a driver left with only a spare car drives it as their main car."""

    def test_cut_waits_for_knowledge(self):
        from types import SimpleNamespace
        T = SimpleNamespace(s=np.zeros(2, dtype=np.int64), x_pol=np.array([180, 180]), rate_from=np.full(2, -10 ** 9))
        V = np.array([10, 11, 12, 13])               # two two-car policies, a car written off on each
        vp = np.array([0, 0, 1, 1])
        b, nb = np.full(4, 100), np.array([100, 100])
        stop = np.array([39, -1, 49, -1])
        known = np.array([45, 40, 120, 50])         # policy 0's loss reported on day 45; policy 1's after valuation (99)
        occ = pd.DataFrame(dict(occ=[1, 2], vrow=[0, 2], day=[39, 49], drv=[5, 6]))
        feat = pd.DataFrame(dict(occ=[1, 2]))
        _, _, _, _, b2, ev = simulate._cut_at_removal(T, V, vp, b, nb, np.ones(4, dtype=bool), occ, feat, stop,
                                                      np.where(stop >= 0, 1, 0), known, 99)
        self.assertEqual(list(b2), [40, 40, 100, 100])             # policy 1's removal is not yet known: no cut
        self.assertEqual(ev[["pol", "day"]].values.tolist(), [[0, 40]])
        self.assertEqual(list(T.rate_from), [45, -10 ** 9])        # re-rated from the report, backdated to day 40

    def test_offer_sees_the_policy_as_known_that_day(self):
        """Two cars on one term; car 0 is written off on day 49 (removed from day 50), and the claim is first reported
        on day `report`, when car 1 is re-rated from day 50 without its multi-car discount. An offer between the
        removal and the report sees both cars at their old premium; one after the report sees car 1 alone. Moving the
        report later leaves the original offer unchanged and moves the revision with it."""
        for report in (80, 100):
            rows = pd.DataFrame(dict(term=[0, 0, 0], pol=[0, 0, 0], veh=[0, 1, 1], s=[0, 0, 50], x=[50, 50, 180],
                                     rated_on=[-30, -30, report], gone_known=[report, -1, -1], prem=[830.85, 1008.36, 923.17]))
            for day, want in ((40, [0, 1]), (70, [0, 1]), (report - 1, [0, 1]), (report, [2]), (150, [2])):
                got = simulate.known_in_force(rows, np.full(3, day))
                self.assertEqual(list(np.flatnonzero(got)), want, (report, day))
            self.assertAlmostEqual(rows.prem[simulate.known_in_force(rows, np.full(3, 70))].sum(), 1839.21, places=2)
            # the validator's reading of the published rows agrees (dates as text, the write-off known from the claim)
            D = lambda d: str(np.datetime64("2022-01-01") + np.timedelta64(int(d), "D"))
            pub = pd.DataFrame(dict(policy_term_id=[1, 1, 1], coverage_start_date=[D(d) for d in rows.s],
                                    coverage_end_date=[D(d) for d in rows.x], rating_date=[D(d) for d in rows.rated_on]))
            gk = np.array([D(report), None, None], dtype=object)
            for day in (40, 70, report - 1, report, 150):
                np.testing.assert_array_equal(validate.known_in_force(pub, np.full(3, D(day)), gk),
                                              simulate.known_in_force(rows, np.full(3, day)))
        # a car sold on day 50 (its removal known that day) is not on a later offer
        sold = pd.DataFrame(dict(term=[0, 0, 0], s=[0, 0, 50], x=[50, 50, 180], rated_on=[-30, -30, 50], gone_known=[-1, -1, -1]))
        self.assertEqual(list(np.flatnonzero(simulate.known_in_force(sold, np.full(3, 70)))), [2])

    def test_rental_stops_at_the_only_driver_death(self):
        from types import SimpleNamespace
        T = SimpleNamespace(death_end=np.array([15, 10 ** 9]))
        vp = np.array([0, 1])
        occ = pd.DataFrame(dict(occ=[1, 2, 3], vrow=[0, 1, 0], day=[10, 10, 15]))
        feat = pd.DataFrame(dict(occ=[1, 2, 3], cvg=["RENT", "RENT", "RENT"], rent_days=[20.0, 20.0, 5.0],
                                 gross=[800.0, 800.0, 200.0], paid=[600.0, 600.0, 150.0], subro=[0.0, 0.0, 0.0]))
        out = simulate._rentals_until_death(T, vp, occ, feat)
        self.assertEqual(out.occ.tolist(), [1, 2])                 # a rental from the day of the death: none
        self.assertEqual(out.rent_days.tolist(), [5.0, 20.0])
        self.assertEqual(out.paid.tolist(), [150.0, 600.0])

    def test_developed_rental_cut_at_a_later_death(self):
        dev = claims.Development(None, np.random.default_rng(0), np.random.default_rng(1))
        dev.feats = [pd.DataFrame(dict(fid=[7, 8], cvg=["RENT", "COLL"], gross=[800.0, 3000.0], paid=[600.0, 2500.0],
                                       subro=[300.0, 1250.0], rent_days=[20.0, 0.0]))]
        dev.pays = [pd.DataFrame(dict(fid=[7, 7, 8], kind=["Loss", "Subrogation Recovery", "Loss"],
                                      amount=[600.0, -300.0, 2500.0]))]
        dev.rentals = [pd.DataFrame(dict(b=[0], fid=[7], pol=[3], day=[100], days=[20.0]))]
        dev.stop_rentals(np.array([4, 3]), np.array([105, 110]))   # policy 3's only driver dies 10 days in
        f, p = dev.feats[0], dev.pays[0]
        self.assertEqual(f.paid.tolist(), [300.0, 2500.0])
        self.assertEqual(f.rent_days.tolist(), [10.0, 0.0])
        self.assertEqual(p.amount.tolist(), [300.0, -150.0, 2500.0])
        dev.stop_rentals(np.array([3]), np.array([105]))            # done once: the rental is already back
        self.assertEqual(dev.feats[0].paid.tolist(), [300.0, 2500.0])

    def test_couple_dying_together_leaves_no_widow(self):
        from types import SimpleNamespace
        for order in ([0, 1], [1, 0]):                # the named insured (0) or the spouse (1) first
            drv = pd.DataFrame(dict(active=[True, True], role=[0, 1], marital=["M", "M"], removed_day=[-1, -1],
                                    removal_reason=[0, 0], pol=[0, 0], assigned=[True, False]))
            rec = SimpleNamespace(add=lambda *a: None)
            sim = SimpleNamespace(st=SimpleNamespace(p={"ni_drv": np.array([0]), "n_drv": np.array([2])},
                                                     v={"active": np.zeros(0, dtype=bool), "primary_drv": np.zeros(0, dtype=int),
                                                        "pol": np.zeros(0, dtype=int)}),
                                  pop=SimpleNamespace(drv=drv), R=np.random.default_rng(0), marital=rec, ni=rec)
            T = SimpleNamespace(cancel_day=np.array([-1]), cancel_reason=np.array([0]), x_pol=np.array([365]))
            who = np.array(order)
            simulate._drivers_leave(sim, T, np.zeros(2, dtype=int), np.full(2, 50), who, np.full(2, 4))
            self.assertEqual(drv.marital.tolist(), ["M", "M"])
            self.assertEqual(int(sim.st.p["ni_drv"][0]), 0)       # the policy ends with its named insured
            self.assertEqual(int(T.cancel_day[0]), 50)

    def test_spare_car_promoted(self):
        from types import SimpleNamespace
        v = {"active": np.array([True, True, False]), "extra_vehicle": np.array([True, False, False]),
             "primary_drv": np.array([0, 1, 0]), "rank": np.array([2, 0, 1]), "pol": np.array([0, 0, 0])}
        seen = {}
        sim = SimpleNamespace(st=SimpleNamespace(v=v))
        orig = simulate._redraw_mileage
        simulate._redraw_mileage = lambda sim_, cars, day: seen.update(cars=list(cars), day=list(day))
        try:
            simulate._promote_spares(sim, np.array([30]))
        finally:
            simulate._redraw_mileage = orig
        self.assertFalse(v["extra_vehicle"][0])     # driver 0's main car (2) is gone: car 0 is now their main car
        self.assertEqual(seen, {"cars": [0], "day": [30]})


class ImmobilizerTest(unittest.TestCase):
    """A 2011-21 Kia or Hyundai has an immobilizer as its series had one that model year (population.immobiliser_*,
    after HLDI Bulletin 38(28), Table 1): never where it was not available, always where it was standard, on some cars
    where it was an option. The theft wave's exposure follows the car, not its make and year."""

    def test_series_and_years(self):
        cars = [("Kia", "Rio", 2016), ("Hyundai", "Accent", 2015), ("Kia", "Sorento", 2018), ("Hyundai", "Veloster", 2019),
                ("Kia", "Telluride", 2021), ("Hyundai", "Genesis", 2015), ("Hyundai", "Elantra", 2017), ("Kia", "Sorento", 2015),
                ("Hyundai", "Accent", 2019), ("Kia", "Rondo", 2012)]
        make, model, year = (np.array(c) for c in zip(*cars))
        self.assertEqual(population.immobiliser_status(make, model, year.astype(int)).tolist(),
                         ["na", "na", "std", "std", "std", "std", "opt", "opt", "opt", "opt"])
        p = population.immobiliser_share(make, model, year.astype(int))
        self.assertEqual(p[:6].tolist(), [0.0, 0.0, 1.0, 1.0, 1.0, 1.0])
        self.assertTrue(np.allclose(p[6:], C.KIA_HYUNDAI_OPTIONAL_SHARE))


class VoidOrderTest(unittest.TestCase):
    """A check voided and reissued on the day it was cut is numbered issue, void, reissue (claims.in_order), and a
    payment of the same feature that day keeps its place by amount."""

    def test_same_day_void_follows_its_check(self):
        legs = pd.DataFrame(dict(fid=[1, 1, 1, 1], day=[10, 10, 10, 10], kind="Loss",
                                 txn=["Partial Payment", "Partial Payment", "Void", "Reissue"],
                                 cents=[109_009, 50_000, -109_009, 109_009]))
        got = claims.in_order(legs.iloc[[3, 2, 0, 1]])
        self.assertEqual(got.txn.tolist(), ["Partial Payment", "Partial Payment", "Void", "Reissue"])
        self.assertEqual(got.cents.tolist(), [50_000, 109_009, -109_009, 109_009])
        self.assertTrue((got.cents.cumsum() >= 0).all())        # paid to date never negative, replayed in order

    def test_same_day_payments_end_with_the_final(self):
        # an advance, the lienholder's payoff and the owner's balance on one day; the tax and a supplement after them
        legs = pd.DataFrame(dict(fid=1, day=10, kind="Loss",
                                 txn=["Supplemental Payment", "Tax and Fees", "Final Payment", "Partial Payment", "Partial Payment"],
                                 role=["", "", "", "lien", ""], cents=[10_000, 90_000, 500_000, 600_000, 700_000]))
        got = claims.in_order(legs)
        self.assertEqual(got.txn.tolist(), ["Partial Payment", "Partial Payment", "Final Payment", "Tax and Fees", "Supplemental Payment"])
        self.assertEqual(got.role.tolist(), ["", "lien", "", "", ""])       # the payoff after the advance, though smaller


class LicenceAgeTest(unittest.TestCase):
    """The age a driver was first licensed (population.licence_age) follows the share of people licensed by each age:
    never before 16 or after the driver's age, later for a later draw and where more people commute by transit."""

    def test_bounds_and_shares(self):
        u = np.linspace(0.0005, 0.9995, 2000)
        for age in (16.0, 17.3, 24.0, 45.0, 88.0):
            got = population.licence_age(u, np.full(len(u), age), np.zeros(len(u)))
            self.assertGreaterEqual(got.min(), 16.0)
            self.assertLessEqual(got.max(), max(age, 16.0))
            self.assertTrue((np.diff(got) >= 0).all())
        adult = population.licence_age(u, np.full(len(u), 45.0), np.zeros(len(u)))
        by = lambda a: float(np.interp(a, list(C.LICENSED_BY_AGE), list(C.LICENSED_BY_AGE.values())))
        for a in (17.0, 18.0, 21.0):                      # of those licensed by 45, the share licensed by each age
            self.assertAlmostEqual(float((adult < a).mean()), by(a) / by(45.0), delta=0.01)
        city = population.licence_age(u, np.full(len(u), 45.0), np.full(len(u), 0.30))
        self.assertGreater(city.mean(), adult.mean() + 0.5)


class UnclaimedPropertyTest(unittest.TestCase):
    """A check never cashed is reported and remitted on the last business day of October of the year it has been
    outstanding three years by June 30 (payments.unclaimed_report_day; 765 ILCS 1026/15-201 and 15-403)."""

    def test_report_day(self):
        cal = refdata.Calendar(start=np.datetime64("2022-01-01"), valuation_day=1825, horizon=1826)
        day = lambda text: int((np.datetime64(text) - cal.start.astype("M8[D]")).astype(int))
        got = payments.unclaimed_report_day(cal, np.array([day("2022-01-10"), day("2022-06-30"), day("2022-07-01"), day("2023-12-31")]))
        self.assertEqual([str(cal.date(int(d)))[:10] for d in got], ["2025-10-31", "2025-10-31", "2026-10-30", "2027-10-29"])


class RenewalChronologyTest(unittest.TestCase):
    """What the company knew when it acted on a renewal (audit of v1.1.11): a change revises a pending renewal the day
    it is known, a write-off reported only after the renewal took effect adjusts it instead, and a cancellation
    backdated to a write-off does not stop the offer sent before the company knew of it."""

    def test_revision_waits_for_the_report(self):
        # a two-car policy: a car written off on day 49 (removed from day 50), the renewal effective on day 180
        removed, expires = np.array([50, 50, 50]), np.array([180, 180, 180])
        report = np.array([-10 ** 9, 120, 200])          # (an ordinary change: known that day), reported day 120, day 200
        got = simulate.revision_day(removed, report, expires)
        self.assertEqual(got.tolist(), [50, 120, -10 ** 9])   # revised that day, on the report, or not at all

    def test_offer_until_a_backdated_cancellation_is_known(self):
        # a one-car policy: its car written off on day 100, the policy cancelled from day 101; offer day 140, term ends 180
        offer, cancel = np.array([140]), np.array([101])
        for report, sent in ((120, False), (150, True), (200, True)):     # before the offer, after it, after expiry
            self.assertEqual(bool(simulate.offer_due(np.array([False]), cancel, np.array([report]), offer)[0]), sent, report)
        # a customer's own request, on the books the day it takes effect, stops the offer; one after the offer does not
        self.assertFalse(simulate.offer_due(np.array([False]), cancel, cancel, offer)[0])
        self.assertTrue(simulate.offer_due(np.array([False]), np.array([150]), np.array([150]), offer)[0])


class WriteOffChronologyTest(unittest.TestCase):
    """A book (FIXTURE_SEED, 3,000 policies) with a car written off before its renewal and reported only after the renewal
    took effect, and a policy cancelled from the day after its only car was written off, reported after its renewal
    offer was due. In the order things happened: the renewal is offered, written, booked and first billed with the lost
    car; the claim is reported; the renewal is then re-rated back to its first day without the car (an endorsement
    booked that day, its rows rated that day) and billing reconciles it. The cancelled policy still had its offer."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.TemporaryDirectory()
        out = Path(cls.tmp.name)
        summary = generate(replace(C.Config(), n_policies=3000, seed=FIXTURE_SEED, out_dir=out))
        cls.t = validate.rebuild(validate.load(out), summary["start"], summary["valuation"])
        cls.valuation = summary["valuation"]

    @classmethod
    def tearDownClass(cls) -> None:
        cls.tmp.cleanup()

    def writeoffs(self):
        t = self.t
        wk = validate.writeoff_known(t["insured_vehicle"], t["claim"], t["claim_feature"])
        return wk.merge(t["insured_vehicle"][["insured_vehicle_id", "policy_id"]], on="insured_vehicle_id")

    def test_renewal_written_with_the_car_then_adjusted(self):
        t = self.t
        o = t["renewal_offer"][t["renewal_offer"]["outcome"] == "Renewed"]
        c = self.writeoffs().merge(o, on="policy_id")
        c = c[(c["removed_date"] <= c["renewal_effective_date"]) & (c["renewal_effective_date"] < c["known"])]
        # (a renewal of a policy that had ended before it, its last car written off, is cancelled instead: PairedRenewalTest)
        flat = t["policy_term"].loc[t["policy_term"]["cancel_date"] == t["policy_term"]["effective_date"], "policy_term_id"]
        c = c[~c["renewal_policy_term_id"].isin(flat)]
        self.assertGreater(len(c), 0)
        for _, x in c.iterrows():
            term_id = int(x["renewal_policy_term_id"])
            term = t["policy_term"].set_index("policy_term_id").loc[term_id]
            # (nothing revises the offer between the loss and its report, except another car joining the policy that day,
            # which the company does know of)
            joined = set(t["insured_vehicle"].loc[t["insured_vehicle"]["policy_id"] == x["policy_id"], "added_date"])
            self.assertTrue(pd.isna(x["revised_offer_date"]) or not (x["removed_date"] <= x["revised_offer_date"] < x["known"])
                            or x["revised_offer_date"] in joined)
            tx = t["premium_transaction"][t["premium_transaction"]["policy_term_id"] == term_id]
            ren = tx[tx["transaction_type"] == "Renewal"].iloc[0]
            self.assertLess(ren["processed_date"], x["known"])                  # written before the report ...
            self.assertAlmostEqual(ren["written_premium"], term["written_premium"], places=2)
            bill = t["billing_invoice"][t["billing_invoice"]["policy_term_id"] == term_id].sort_values("issue_date").iloc[0]
            self.assertLess(bill["issue_date"], x["known"])                     # ... and billed at that premium
            n = 1 if bill["invoice_type"] == "Paid in Full" else int(t["policy"].set_index("policy_id").loc[x["policy_id"], "term_months"])
            self.assertLessEqual(abs(bill["premium_amount"] * n - term["written_premium"]), 0.01 * n + 0.005)
            adj = tx[(tx["transaction_type"] == "Endorsement") & (tx["effective_date"] == x["renewal_effective_date"])]
            self.assertEqual(len(adj), 1)                                       # re-rated back to the start, once known
            self.assertGreaterEqual(adj["processed_date"].iloc[0], x["known"])
            rows = t["exposure"][t["exposure"]["policy_term_id"] == term_id]
            first = rows[rows["endorsement_number"] == 0]
            self.assertNotIn(x["insured_vehicle_id"], set(rows["insured_vehicle_id"]))    # no exposure after the loss
            self.assertTrue((first["rating_date"] >= x["known"]).all())
            self.assertAlmostEqual(adj["written_premium"].iloc[0], first["total_premium"].sum() - term["written_premium"], places=2)

    def test_offer_sent_before_a_backdated_cancellation_was_known(self):
        t = self.t
        term = t["policy_term"][t["policy_term"]["cancel_reason"] == "Insured Request"]
        c = self.writeoffs().merge(term, left_on=["policy_id", "removed_date"], right_on=["policy_id", "cancel_date"])
        o = t["renewal_offer"].set_index("expiring_policy_term_id")
        c = c[c["policy_term_id"].isin(o.index)]
        offer_day = o.loc[c["policy_term_id"], "offer_date"].to_numpy()
        eff = o.loc[c["policy_term_id"], "renewal_effective_date"].to_numpy()
        # backdated past the offer, and known by the renewal date (after it, the renewal is decided: PairedRenewalTest)
        c = c[(c["cancel_date"].to_numpy() <= offer_day) & (c["known"].to_numpy() > offer_day) & (c["known"].to_numpy() <= eff)]
        self.assertGreater(len(c), 0)
        self.assertTrue((o.loc[c["policy_term_id"], "outcome"] == "Canceled Before Renewal").all())

    def test_checks_pass(self):
        rep, out = validate.Report(), io.StringIO()
        with contextlib.redirect_stdout(out):
            validate.integrity_audit_v1111(rep, self.t, np.datetime64(self.valuation))
            validate.integrity_audit_v1112(rep, self.t, np.datetime64(self.valuation))
        self.assertEqual(rep.failures, 0, out.getvalue())


def blank(x) -> bool:
    """An empty field: NaN in the published files, an empty string in the tables before they are written."""
    return bool(pd.isna(x)) or x == ""


@contextlib.contextmanager
def _moved(notice=None, force=None):
    """Run the generator with one loss's first notice moved ({(vehicle, loss day): notice day}) and some renewal
    decisions' draws set ({(draw, policy): value}; simulate._renewals takes two draws per pass, the company's then the
    customer's): everything else is drawn as before."""
    first_notice, stream = claims.first_notice, simulate.stream

    def moved(cal, occ, R):
        out = first_notice(cal, occ, R)
        for (veh, day), n in (notice or {}).items():
            out = np.where((occ.veh.to_numpy() == veh) & (occ.day.to_numpy() == day), n, out)
        return out

    class Decisions:
        def __init__(self, base):
            self.base, self.draws = base, 0

        def random(self, n):
            x = self.base.random(n)
            for (draw, pol), value in (force or {}).items():
                if draw == self.draws:
                    x[pol] = value
            self.draws += 1
            return x

    claims.first_notice = moved
    simulate.stream = lambda seed, name: Decisions(stream(seed, name)) if name == "renewal" else stream(seed, name)
    try:
        yield
    finally:
        claims.first_notice, simulate.stream = first_notice, stream


class PairedRenewalTest(unittest.TestCase):
    """The audits' paired fixtures, each on a book of its own (a seed of SEEDS, 3,000 policies) run again with one
    claim's first notice moved and, for the renewals, the customer's decision set. The tables are read before their
    keys are renumbered, so a policy is 1,000,001 plus its index and a vehicle or a term 1 plus its own.

    A retained wreck (a one-car, paid-in-full policy whose owner kept the car the company paid as a total loss before
    the renewal offer): reported before the offer, the renewal is written without physical damage cover; reported
    between the offer and the renewal date, the pending renewal is revised on the report, without it (as for a car
    written off); reported after the renewal date, it is written, booked and billed with the cover and adjusted back
    to its start once reported, the same bill as when the report comes only after the valuation date.

    A last-car cancellation (a one-car policy cancelled from the day after its only car was written off): reported
    between the offer and the renewal date, the offer ends 'Canceled Before Renewal'; reported after the renewal date,
    the customer's decision stands: a renewal taken is issued, booked and billed, then cancelled from its first day on
    the report; one declined is not renewed.

    The same for a one-car policy in the telematics program whose car was written off after its renewal offer: the
    renewal taken is written and billed as offered, its telematics discount included, whichever day after the renewal
    date the claim is reported, and its enrollment ends with the renewal."""

    # the books: for each fixture, the first of these seeds whose 3,000 policies hold one (each is rare, so a change to
    # the generator's draws can leave a given seed without one)
    SEEDS = (8, 16, 9, 6, 11, 12, 13, 14, 15, 17, 18, 19, 20, 21, 22, 23)

    @classmethod
    def book(cls, notice=None, force=None, seed=None):
        cfg = replace(C.Config(), n_policies=3000, seed=seed)
        with _moved(notice, force):
            ref = refdata.load(cfg)
            pop = population.build(cfg, ref)
            res = simulate.run(cfg, ref, pop)
            T, _ = tables.build(cfg, ref, pop, res, claims.develop(cfg, ref, res))
        return res, T, ref.cal

    @staticmethod
    def fixtures(res):
        """(the retained wreck, the last-car cancellation lost before the offer, the one in the telematics program lost
        after it), each None if the book lacks one."""
        occ, feat, off, terms = res.occ, res.feat, res.offers, res.terms
        v, p = res.sim.st.v, res.sim.st.p
        n_veh = pd.Series(v["pol"]).value_counts()
        # the retained wreck
        kept = feat.retained.astype(bool) & feat.total.astype(bool) & feat.cvg.isin(["COLL", "COMP"])
        w = occ[occ.occ.isin(feat.occ[kept])].merge(off, left_on=["pol", "term"], right_on=["pol", "exp_term"])
        # (paid in full on the renewal itself: the plan the household chose for that term, not its latest)
        plan_of = terms.set_index(["pol", "s"]).pay_plan
        renewal_plan = plan_of.reindex(pd.MultiIndex.from_arrays([w.pol, w.eff])).to_numpy()
        w = w[(w.day < w.offer_day) & (w.report_day < w.offer_day) & (w.outcome == "Renewed")
              & (n_veh.reindex(w.pol).to_numpy() == 1) & (renewal_plan == 0)]
        # last-car cancellations reported between the offer and the renewal date: one lost before the offer, and one in
        # the telematics program lost after it
        c = terms[(terms.cancel_reason == "Insured Request") & (terms.cancel_known > terms.cancel_day)].drop(columns="offer_day")
        c = c.merge(off, left_on=["pol", "term"], right_on=["pol", "exp_term"])
        c = c[(c.cancel_known > c.offer_day) & (c.cancel_known <= c.eff) & (n_veh.reindex(c.pol).to_numpy() == 1)]
        enrol, scored = res.tele["enrol"], res.tele["scores"]
        # (in the program on the offer day: enrolled before it, and the car scored for the renewal on it)
        in_prog = c.apply(lambda r: bool(((enrol.pol == r.pol) & (enrol.start < r.offer_day)).any()
                                         and ((scored.pol == r.pol) & (scored.e == r.offer_day)).any()), axis=1).to_numpy() \
            if len(c) else np.zeros(0, dtype=bool)
        before, after = c[c.cancel_day <= c.offer_day], c[(c.cancel_day > c.offer_day) & in_prog]
        return tuple(x.iloc[0] if len(x) else None for x in (w, before, after))

    @classmethod
    def setUpClass(cls) -> None:
        found = {}          # fixture: (seed, its row, the book's tables, its vehicles)
        for seed in cls.SEEDS:
            res, T, cal = cls.book(seed=seed)
            for k, x in zip("wcd", cls.fixtures(res)):
                if k not in found and x is not None:
                    found[k] = (seed, x, T, res.sim.st.v["pol"].copy())
            if len(found) == 3:
                break
        assert len(found) == 3, "no books with a retained wreck and both last-car cancellations to move"
        cls.date = lambda _, d: str(cal.start + np.timedelta64(int(d), "D"))
        (w_seed, cls.w, w_T, _), (c_seed, cls.c, c_T, c_pol), (d_seed, cls.d, _, d_pol) = found["w"], found["c"], found["d"]
        car_of = lambda pols, pol: int(np.flatnonzero(pols == pol)[0])
        cls.c_veh, cls.c_loss = car_of(c_pol, cls.c.pol), int(cls.c.cancel_day) - 1
        cls.d_veh, cls.d_loss = car_of(d_pol, cls.d.pol), int(cls.d.cancel_day) - 1
        w_ = cls.w
        cls.w_notice = {"before": int(w_.report_day), "between": int((w_.offer_day + w_.eff) // 2), "after": int(w_.eff) + 40,
                        "unreported": int(cal.valuation_day) + 30}
        cls.wreck = {"before": w_T}
        for case in ("between", "after", "unreported"):
            cls.wreck[case] = cls.book({(int(w_.veh), int(w_.day)): cls.w_notice[case]}, seed=w_seed)[1]
        # (each policy in runs of its own: a renewal decided differently moves the later draws of the whole book)
        take = lambda r, u: {(2 * (int(r.k) - 1), int(r.pol)): 0.999999, (2 * (int(r.k) - 1) + 1, int(r.pol)): u}
        cls.c_notice = int(cls.c.eff) + 25
        moved = {(cls.c_veh, cls.c_loss): cls.c_notice}
        cls.last = {"control": c_T, "accept": cls.book(moved, take(cls.c, 0.0), seed=c_seed)[1],
                    "decline": cls.book(moved, take(cls.c, 0.999999), seed=c_seed)[1]}
        cls.d_notice = {"sooner": int(cls.d.eff) + 20, "later": int(cls.d.eff) + 60}
        cls.tele = {case: cls.book({(cls.d_veh, cls.d_loss): day}, take(cls.d, 0.0), seed=d_seed)[1]
                    for case, day in cls.d_notice.items()}

    def renewal(self, T, pol, eff):
        t = T["policy_term"]
        return t[(t["policy_id"] == 1_000_001 + pol) & (t["effective_date"] == self.date(eff))]

    def reconciled(self, T, tid):
        tx = T["premium_transaction"]
        inv, rec = T["billing_invoice"], T["billing_receipt"]
        billed = inv.loc[(inv["policy_term_id"] == tid) & (inv["invoice_status"] != "Canceled"), "premium_amount"].sum()
        refunded = -rec.loc[(rec["policy_term_id"] == tid) & (rec["receipt_type"] == "Refund"), "amount"].sum()
        return round(billed - refunded - tx.loc[tx["policy_term_id"] == tid, "written_premium"].sum(), 2) == 0

    def test_a_retained_wreck_is_billed_as_known(self):
        w, salvage = self.w, simulate.SALVAGE_ADJUSTMENT
        seen = {}
        for case, T in self.wreck.items():
            notice = self.date(self.w_notice[case])
            term = self.renewal(T, int(w.pol), int(w.eff))
            self.assertEqual(len(term), 1, case)
            term = term.iloc[0]
            tid = term["policy_term_id"]
            clm = T["claim"][(T["claim"]["insured_vehicle_id"] == int(w.veh) + 1) & (T["claim"]["loss_date"] == self.date(w.day))]
            self.assertEqual(clm["report_date"].tolist(), [] if case == "unreported" else [notice], case)
            tx = T["premium_transaction"][T["premium_transaction"]["policy_term_id"] == tid]
            ren = tx[tx["transaction_type"] == "Renewal"].iloc[0]
            adj = tx[(tx["transaction_type"] == "Endorsement") & tx["change_reason"].str.contains(salvage, regex=False)]
            bill = T["billing_invoice"][(T["billing_invoice"]["policy_term_id"] == tid) & (T["billing_invoice"]["installment_number"] == 1)].iloc[0]
            rows = T["exposure"][(T["exposure"]["policy_term_id"] == tid) & (T["exposure"]["endorsement_number"] == 0)]
            car = rows[rows["insured_vehicle_id"] == int(w.veh) + 1].iloc[0]
            offer = T["renewal_offer"][T["renewal_offer"]["renewal_policy_term_id"] == tid].iloc[0]
            self.assertEqual(bill["invoice_type"], "Paid in Full")
            self.assertAlmostEqual(bill["premium_amount"], term["written_premium"], places=2)
            # (a renewal is written, booked and first billed on the day it takes effect)
            self.assertEqual((ren["processed_date"], bill["issue_date"]), (self.date(w.eff), self.date(w.eff)), case)
            self.assertTrue(self.reconciled(T, tid), case)
            if case == "unreported":
                # the company never hears of it: the cover stays, nothing is adjusted
                self.assertGreater(car["collision_premium"] + car["comprehensive_premium"], 0)
                self.assertEqual(len(adj), 0)
                seen[case] = (bill["issue_date"], bill["premium_amount"], ren["processed_date"], ren["written_premium"])
                continue
            # once reported, the renewal runs without physical damage cover on the wreck
            self.assertEqual((car["collision_premium"], car["comprehensive_premium"]), (0, 0), case)
            if case in ("before", "between"):
                # known when it was rated (on the offer, or on a revision on the report): written and first billed
                # without the cover, nothing to adjust
                self.assertEqual(len(adj), 0)
                self.assertAlmostEqual(rows["total_premium"].sum(), term["written_premium"], places=2)
                if case == "between":
                    # (rated on the revision the report brought, and written when the renewal took effect)
                    self.assertEqual((term["rating_date"], offer["revised_offer_date"]), (notice, notice))
                    self.assertGreaterEqual(bill["issue_date"], notice)
                    self.assertGreater(ren["processed_date"], notice)
                continue
            # reported after the renewal took effect: written and billed with the cover, adjusted once reported
            self.assertLess(bill["issue_date"], notice, case)
            self.assertLess(ren["processed_date"], notice, case)
            self.assertTrue(blank(offer["revised_offer_date"]))
            self.assertEqual(len(adj), 1, case)
            adj = adj.iloc[0]
            self.assertEqual(adj["effective_date"], self.date(w.eff))
            self.assertGreaterEqual(adj["processed_date"], notice)
            self.assertLess(adj["written_premium"], 0)
            self.assertAlmostEqual(adj["written_premium"], rows["total_premium"].sum() - term["written_premium"], places=2)
            self.assertTrue((rows["rating_date"] >= notice).all(), case)
            seen[case] = (bill["issue_date"], bill["premium_amount"], ren["processed_date"], ren["written_premium"])
        # moving a report from after the renewal date to after the valuation date leaves the bill already sent as it was
        self.assertEqual(seen["after"], seen["unreported"])

    def test_a_telematics_renewal_is_written_as_offered(self):
        d = self.d
        pid = 1_000_001 + int(d.pol)
        seen = {}
        for case, T in self.tele.items():
            notice = self.date(self.d_notice[case])
            r = self.renewal(T, int(d.pol), int(d.eff))
            self.assertEqual(len(r), 1, case)
            r = r.iloc[0]
            offer = T["renewal_offer"][T["renewal_offer"]["renewal_policy_term_id"] == r["policy_term_id"]].iloc[0]
            self.assertEqual(offer["outcome"], "Renewed")
            self.assertEqual(r["cancel_date"], r["effective_date"])
            # written, booked and first billed as offered, the car's telematics discount included
            self.assertTrue(blank(offer["revised_offer_date"]))
            self.assertAlmostEqual(r["written_premium"], offer["renewal_premium"], places=2)
            bills = T["billing_invoice"][T["billing_invoice"]["policy_term_id"] == r["policy_term_id"]]
            first = bills[bills["installment_number"] == 1].iloc[0]
            n = 1 if first["invoice_type"] == "Paid in Full" else int(T["policy"].set_index("policy_id").loc[pid, "term_months"])
            self.assertLessEqual(abs(first["premium_amount"] * n - r["written_premium"]), 0.01 * n + 0.005)
            self.assertLess(first["issue_date"], notice)
            seen[case] = (first["issue_date"], first["premium_amount"], r["written_premium"])
            # the car's score on the offer day applies to the renewal written with it
            sc = T["telematics_score"]
            sc = sc[(sc["insured_vehicle_id"] == self.d_veh + 1) & (sc["period_end_date"] == offer["offer_date"])]
            self.assertGreater(len(sc), 0)
            self.assertTrue((sc["applied_to_policy_term_id"] == r["policy_term_id"]).all())
            # the enrollment runs on with the renewal, and ends with it
            en = T["telematics_enrollment"]
            en = en[(en["policy_id"] == pid) & (en["enrollment_date"] < offer["offer_date"])]
            self.assertEqual(en["end_date"].tolist(), [r["cancel_date"]])
            self.assertEqual(en["end_reason"].tolist(), ["Policy Canceled"])
        # moving the future report leaves the bill already sent as it was
        self.assertEqual(seen["sooner"], seen["later"])

    def test_a_last_car_cancellation_reported_after_the_renewal_date(self):
        c, loss, notice = self.c, self.c_loss, self.date(self.c_notice)
        pid = 1_000_001 + int(c.pol)
        for case, T in self.last.items():
            t = T["policy_term"]
            exp = t[(t["policy_id"] == pid) & (t["expiration_date"] == self.date(c.eff))].iloc[0]
            offer = T["renewal_offer"][T["renewal_offer"]["expiring_policy_term_id"] == exp["policy_term_id"]].iloc[0]
            renewal = self.renewal(T, int(c.pol), int(c.eff))
            # the car's cover ends the day after the loss, and the expiring term is cancelled from then, once reported
            car = T["exposure"][T["exposure"]["insured_vehicle_id"] == self.c_veh + 1]
            self.assertEqual(car["coverage_end_date"].max(), self.date(loss + 1), case)
            self.assertEqual(exp["cancel_date"], self.date(loss + 1), case)
            tx = T["premium_transaction"]
            back = tx[(tx["policy_term_id"] == exp["policy_term_id"]) & (tx["transaction_type"] == "Cancellation")].iloc[0]
            known = self.date(c.cancel_known) if case == "control" else notice
            self.assertGreaterEqual(back["processed_date"], known, case)
            if case == "control":
                self.assertEqual(offer["outcome"], "Canceled Before Renewal")
                self.assertEqual(len(renewal), 0)
                continue
            clm = T["claim"][(T["claim"]["insured_vehicle_id"] == self.c_veh + 1) & (T["claim"]["loss_date"] == self.date(loss))]
            self.assertEqual(clm["report_date"].tolist(), [notice], case)
            if case == "decline":
                self.assertEqual(offer["outcome"], "Insured Did Not Renew")
                self.assertEqual(len(renewal), 0)
                self.assertEqual(exp["nonrenewal_reason"], "Insured Did Not Renew")
                continue
            # taken: issued, booked and billed before the report; cancelled from its first day on the report
            self.assertEqual(offer["outcome"], "Renewed")
            self.assertEqual(len(renewal), 1)
            r = renewal.iloc[0]
            self.assertEqual(int(offer["renewal_policy_term_id"]), r["policy_term_id"])
            self.assertEqual((r["cancel_date"], r["cancel_reason"]), (r["effective_date"], "Insured Request"))
            self.assertFalse((T["exposure"]["policy_term_id"] == r["policy_term_id"]).any())
            mine = tx[tx["policy_term_id"] == r["policy_term_id"]]
            ren = mine[mine["transaction_type"] == "Renewal"].iloc[0]
            can = mine[mine["transaction_type"] == "Cancellation"].iloc[0]
            self.assertLess(ren["processed_date"], notice)
            self.assertGreater(r["written_premium"], 0)
            self.assertAlmostEqual(ren["written_premium"], r["written_premium"], places=2)
            self.assertEqual(can["effective_date"], r["effective_date"])
            self.assertGreaterEqual(can["processed_date"], notice)
            self.assertAlmostEqual(can["written_premium"], -r["written_premium"], places=2)
            bills = T["billing_invoice"][T["billing_invoice"]["policy_term_id"] == r["policy_term_id"]]
            self.assertGreater(len(bills), 0)
            self.assertTrue((bills["issue_date"] < notice).all())
            # the books the day before the report hold the renewal as written; after it, nothing is left of it
            before = mine[mine["processed_date"] < notice]
            self.assertAlmostEqual(before["written_premium"].sum(), r["written_premium"], places=2)
            self.assertAlmostEqual(mine["written_premium"].sum(), 0.0, places=2)
            self.assertTrue(self.reconciled(T, r["policy_term_id"]))


class ClaimantIdentityTest(unittest.TestCase):
    """One claimant number is one person within a claim (truth.number_claimants), and the payee generator keys unnamed
    people by it (payments.claimant_person): an injured insured driver and a third party stay apart, and a driver
    claiming medical payments and uninsured motorist cover is one person."""

    def test_numbers_and_people(self):
        f = pd.DataFrame([
            # an at-fault crash: the driver's medical payments, two bodily injury claimants
            (0, "MED", 1, 7), (0, "BI", 1, -1), (0, "BI", 2, -1), (0, "PD", 1, -1),
            # hit by an uninsured driver: the driver, a listed driver riding along who died, a friend in the car; their
            # medical payments; the other driver's claim against the insured, denied
            (1, "UM", 1, 9), (1, "UM", 2, 10), (1, "UM", 3, -1), (1, "MED", 1, 9), (1, "MED", 2, 10), (1, "BI", 1, -1),
            # bodily injury alone
            (2, "BI", 1, -1), (2, "BI", 2, -1)], columns=["occ", "cvg", "claimant", "injured"])
        g = truth.number_claimants(f.copy())
        self.assertEqual(g.claimant.tolist(), [1, 2, 3, 1, 1, 2, 3, 1, 2, 4, 1, 2])
        who = payments.claimant_person(g.occ.to_numpy(), g.cvg.to_numpy(), g.claimant.to_numpy())
        self.assertNotEqual(who[0], who[1])          # the insured driver and the first third party
        self.assertEqual(who[3], who[1])             # the other car's owner is its driver, the first third party
        self.assertEqual(who[4], who[7])             # the driver's uninsured motorist and medical payments claims
        self.assertEqual(who[5], who[8])             # ... and the passenger's
        self.assertEqual(len({who[4], who[5], who[6], who[9]}), 4)
        self.assertEqual(len(set(who[10:])), 2)
        # within each claim an injury claimant number never covers two people
        injury = g.cvg.isin(["BI", "UM", "MED"]).to_numpy()
        self.assertEqual(g[injury].assign(who=who[injury]).groupby(["occ", "claimant"]).who.nunique().max(), 1)


class InjuryCodingTest(unittest.TestCase):
    """claims._injury_detail codes the injury from the harm (the damages), not from whether the feature pays: the same
    documented fracture is a fracture whether the claim is paid or denied. A claim presented with no injury damages (a
    precautionary claim, never pursued) is an alleged soft-tissue injury; an insured who died is a fatality."""

    def code(self, **cols):
        cal = Calendar(start=np.datetime64("2022-01-01"), valuation_day=1825, horizon=1826)
        cal.sev_trend = {"BI": np.ones(1827)}
        base = dict(cvg="BI", gross=C.BI_SEV["median"] * np.exp(C.BI_SEV["sigma"] * 1.0), day=100, open_day=110,
                    close_day=400, litigated=False, paid=0.0, claimant=2, injured=-1, death=False, nominal=False)
        f = pd.DataFrame([{**base, **cols}])
        return claims._injury_detail(f, cal, np.random.default_rng(0))["injury_type"].iloc[0]

    def test_the_same_fracture_paid_or_not(self):
        paid = self.code(paid=40_000.0)
        self.assertEqual(paid, "Fracture")
        self.assertEqual(self.code(paid=0.0), paid)                    # liability or coverage denied
        self.assertEqual(self.code(gross=0.0, nominal=True), "Soft Tissue")     # never pursued
        # the policy's own people: a fatality exactly when they died, otherwise at worst a head or spinal injury
        worst = C.UM_SEV["median"] * np.exp(C.UM_SEV["sigma"] * 4.0)
        self.assertEqual(self.code(cvg="UM", claimant=1, injured=5, gross=worst, paid=0.0), "Head or Spinal Injury")
        self.assertEqual(self.code(cvg="UM", claimant=1, injured=5, death=True, paid=1.0), "Fatality")


class UnderwritingGroundsTest(unittest.TestCase):
    """The underwriting review is per driver, and a policy in force five years or more by the renewal date (the term the
    notice ends completes them) is non-renewed only on a ground 215 ILCS 5/143.19.1 lists
    (simulate.underwriting_grounds): a conviction's window runs from its court date, the one the driving record shows,
    in calendar months back from the notice."""
    CAL = Calendar(start=np.datetime64("2022-01-01"), valuation_day=1825, horizon=1826)

    def day(self, iso):
        return int((np.datetime64(iso) - self.CAL.start).astype(int))

    def review(self, incidents, inception, n_drv=1, notice=1000):
        from types import SimpleNamespace
        drv = pd.DataFrame(dict(drv=np.arange(n_drv), pol=0, added_day=-5000, removed_day=-1))
        rows = [r if len(r) == 6 else (*r, population.NO_CONVICTION) for r in incidents]
        inc = pd.DataFrame(rows, columns=["drv", "day", "kind", "known_day", "description", "conviction_day"])
        sim = SimpleNamespace(pop=SimpleNamespace(drv=drv), recs=simulate.Records(inc), ref=SimpleNamespace(cal=self.CAL),
                              st=SimpleNamespace(p={"zi": np.zeros(1), "inception_day": np.array([inception])}))
        return simulate.underwriting_grounds(sim, np.array([0]), np.array([notice]), np.array([notice + 40])).iloc[0]

    acc = staticmethod(lambda d, day: (d, day, "accident", day + 30, "At-fault accident"))
    # a violation convicted 25 days after the offense (or on `conv`), posted to the record five days after that
    major = staticmethod(lambda d, day, what, conv=None, known=None: (
        d, day, "major", (day + 25 if conv is None else conv) + 5 if known is None else known, what,
        day + 25 if conv is None else conv))
    minor = staticmethod(lambda d, day, conv: (d, day, "minor", conv + 5, "Speeding 15+ mph over", conv))

    def test_rules(self):
        # (five years are counted to the renewal date, 40 days after the notice)
        renewal = self.CAL.start + np.timedelta64(1040, "D")
        five = int((np.datetime64(f"{renewal.astype('M8[Y]').astype(int) + 1970 - 5}-{str(renewal)[5:]}") - self.CAL.start).astype(int))
        acc, major = self.acc, self.major
        # two drivers with one accident each: no operator has a record, so no flag
        self.assertFalse(self.review([acc(0, 700), acc(1, 800)], five + 1, n_drv=2).flag)
        # one driver with two: flagged on a policy a day short of five years at the renewal, not on one whose fifth
        # anniversary is the renewal date
        young = self.review([acc(0, 700), acc(0, 800)], five + 1)
        self.assertTrue(young.flag)
        self.assertEqual((young.drv, young.day, young.reason), (0, 800, "Two at-fault accidents in three years"))
        self.assertFalse(self.review([acc(0, 700), acc(0, 800)], five).flag)
        # in force five years or more: an accident and a DUI convicted within 36 months is a ground, reckless driving is not
        dui = self.review([acc(0, 700), major(0, 300, "DUI")], five - 2000)
        self.assertTrue(dui.flag and "143.19.1(e)(5)" in dui.reason and dui.day == 300)
        self.assertFalse(self.review([acc(0, 700), major(0, 300, "Reckless driving")], five - 2000).flag)
        # ... and driving while suspended within the 12 months before the notice
        susp = self.review([acc(0, 700), major(0, 900, "Driving while suspended")], five - 2000)
        self.assertTrue(susp.flag and "143.19.1(e)(1)" in susp.reason)
        self.assertFalse(self.review([acc(0, 700), major(0, 600, "Driving while suspended")], five - 2000).flag)

    def test_conviction_window_runs_from_the_court_date(self):
        """The audit's example: a DUI committed 15 October 2022, convicted 30 November 2022 and known 5 December, on a
        notice of 29 October 2025, with two at-fault accidents that flag the policy. The offense is 36 months before
        the notice, the conviction inside them: a ground. Convicted on the notice's date 36 months back, it is not;
        learned only after the notice, it is not either."""
        d = self.day
        notice, old = d("2025-10-29"), d("2015-01-01")
        accs = [self.acc(0, d("2024-03-12")), self.acc(0, d("2024-04-27"))]
        dui = lambda conv, known=None: self.major(0, d("2022-10-15"), "DUI", d(conv), None if known is None else d(known))
        got = self.review(accs + [dui("2022-11-30", "2022-12-05")], old, notice=notice)
        self.assertTrue(got.flag and "DUI conviction within 36 months" in got.reason, got.reason)
        self.assertEqual(got.day, d("2022-10-15"))
        self.assertFalse(self.review(accs + [dui("2022-10-29", "2022-11-03")], old, notice=notice).flag)
        self.assertTrue(self.review(accs + [dui("2022-10-30", "2022-11-04")], old, notice=notice).flag)
        self.assertFalse(self.review(accs + [dui("2022-11-30", "2025-10-30")], old, notice=notice).flag)
        # (a policy under five years is reviewed on the accidents alone, whatever the conviction)
        self.assertTrue(self.review(accs + [dui("2022-10-29", "2022-11-03")], notice - 400, notice=notice).flag)

    def test_twelve_calendar_months_across_a_leap_day(self):
        """Three moving violations convicted in the 12 months before a 29 February 2024 notice: the first, convicted
        1 March 2023, is 365 days before it but inside the 12 calendar months; on a 1 March 2024 notice it is not."""
        d = self.day
        accs = [self.acc(0, d("2023-01-10")), self.acc(0, d("2023-02-10"))]
        tickets = [self.minor(0, d(x) - 20, d(x)) for x in ("2023-03-01", "2023-06-01", "2023-09-01")]
        old = d("2015-01-01")
        self.assertEqual(d("2024-02-29") - d("2023-03-01"), 365)
        leap = self.review(accs + tickets, old, notice=d("2024-02-29"))
        self.assertTrue(leap.flag and "Three moving violations" in leap.reason, leap.reason)
        self.assertFalse(self.review(accs + tickets, old, notice=d("2024-03-01")).flag)
        self.assertEqual(self.CAL.months_since(d("2025-03-01"), d("2024-02-29")), 12)
        self.assertEqual(self.CAL.months_since(d("2025-02-28"), d("2024-02-29")), 11)


class BillingCashTest(unittest.TestCase):
    """billing._covered: a refund goes out only once the premium received covers it and the refunds before it."""

    def test_refunds_wait_for_cash(self):
        ref = pd.DataFrame(dict(term=[0, 0, 1], day=[10, 20, 5], cents=[700, 950, 100]))
        it = np.array([0, 0, 0, 1])
        final = np.array([8, 30, 40, 10 ** 9])       # term 0 pays 1,000 by day 8, 1,000 more on day 30; term 1 never
        prem = np.array([1000, 1000, 1000, 500])
        out = billing._covered(ref, it, final, prem)
        self.assertEqual(out[["term", "day", "cents"]].values.tolist(), [[0, 10, 700], [0, 30, 950]])


class QuoteAgeTest(unittest.TestCase):
    """quotes._age_on: the named insured's age from their whole-day birth day, as the youngest driver's is, in
    completed calendar years (refdata.completed_years), as the rated age."""

    def test_named_insured_age_matches_birth_day(self):
        cal = Calendar(start=np.datetime64("2022-01-01"), valuation_day=1825, horizon=1826)
        first, age = np.array([1000, 1000]), np.array([29.9990, 45.5])
        dob = np.floor(first - age * 365.25).astype(int)
        self.assertEqual(quotes._age_on(cal, first, age).tolist(), cal.age(first, dob).tolist())
        self.assertEqual(quotes._age_on(cal, first, age).tolist(), [30, 45])


class CompletedAgeTest(unittest.TestCase):
    """A driver's age goes up on the birthday itself (refdata.completed_years), so the rated class changes that day;
    a 29 February birthday is reached on 1 March in a common year."""

    def test_birthdays(self):
        cal = Calendar(start=np.datetime64("2022-01-01"), valuation_day=1825, horizon=1826)
        day = lambda s: int((np.datetime64(s) - cal.start).astype(int))
        born = day("2001-01-19")                       # the audit's driver: 21 on 19 January 2022
        self.assertEqual(cal.age(np.array([day("2022-01-18"), day("2022-01-19"), day("2022-01-20")]), born).tolist(), [20, 21, 21])
        leap = day("2004-02-29")
        got = cal.age(np.array([day(d) for d in ("2022-02-28", "2022-03-01", "2024-02-28", "2024-02-29")]), leap)
        self.assertEqual(got.tolist(), [17, 18, 19, 20])
        # the filed class follows: 18-20 the day before the 21st birthday, 21-24 on it
        band = np.searchsorted([18, 21, 25, 30, 40, 50, 65, 75], cal.age(np.array([day("2022-01-18"), day("2022-01-19")]), born), side="right")
        self.assertEqual(band.tolist(), [1, 2])


class MileageHistoryTest(unittest.TestCase):
    """A car's telematics period is measured on the mileage it was driven then (simulate._miles_then): a change
    inside the period counts for its days only, and a later change (a move after the offer day) not at all."""

    def test_day_weighted_and_later_changes_ignored(self):
        from types import SimpleNamespace
        change = lambda car, day, old, new: pd.DataFrame(dict(car=[car], day=[day], old=[old], new=[new]))
        sim = SimpleNamespace(st=SimpleNamespace(v={"true_miles": np.array([30_000.0, 8_000.0])}),
                              mile_changes=[change(0, 100, 10_000.0, 20_000.0), change(0, 300, 20_000.0, 30_000.0)])
        got = simulate._miles_then(sim, np.array([0, 0, 0, 0, 1]), np.array([0, 0, 150, 250, 0]),
                                   np.array([100, 200, 200, 350, 50]))
        np.testing.assert_allclose(got, [10_000, 15_000, 20_000, 25_000, 8_000])


class RenewalTimelineTest(unittest.TestCase):
    """A renewal offer and decision depend only on the policy's history up to the offer date (simulate._renewals).
    Re-evaluating each offer at the end of the run, with everything that happened later in the history (later claims,
    moves, cars, drivers and records, and the policy's current state), gives the offer and decision made at the time."""

    @classmethod
    def setUpClass(cls) -> None:
        cfg = replace(C.Config(), n_policies=1200, seed=21)
        ref = refdata.load(cfg)
        cls.res = simulate.run(cfg, ref, population.build(cfg, ref))
        cls.sim = cls.res.sim

    def evaluate(self, off, rows=None):
        """Evaluate the offers in `off` again, pass by pass, with each car's telematics discount from the offer day and
        its value on the renewal date as the offer valued it."""
        out = []
        for k, g in off.groupby("k"):
            g = g.sort_values("pol")
            cars = self.res.offer_cars[self.res.offer_cars.exp_term.isin(g.exp_term)]
            tele, worth = np.zeros(len(self.sim.st.v["pol"])), np.zeros(len(self.sim.st.v["pol"]))
            tele[cars.veh.to_numpy()] = cars.tele_disc.to_numpy()
            # (and each car's value on the renewal date as the offer valued it: the odometer's later course reaches
            # back no further than the offer)
            worth[cars.veh.to_numpy()] = cars.worth.to_numpy()
            a = lambda c: g[c].to_numpy()
            # (with the first rows of renewals as written before a write-off was reported, which offers before then saw)
            every = pd.concat([self.res.rows, self.res.issued_rows], ignore_index=True)
            ev, _ = simulate.evaluate_offers(self.sim, a("pol"), a("exp_term"), a("offer_day"), a("eff"), a("since"), a("tenure"),
                                             a("ty"), a("ni_age"), every if rows is None else rows, tele, worth)
            flag = simulate.underwriting_review(self.sim, a("pol"), a("offer_day"), a("eff"))
            out.append(pd.DataFrame({"pol": a("pol"), "exp_term": a("exp_term"), "n_veh": ev["n_veh"], "expiring": ev["expiring"],
                                     "premium": ev["premium"], "p_accept": 1 / (1 + np.exp(-ev["logit"])),
                                     "prev_claims": ev["prev_claims"],
                                     "company": flag & (a("u_company") < simulate.UW_NONRENEW_P)}))
        return pd.concat(out).set_index("exp_term").reindex(off.exp_term)

    def assertSameOffers(self, off, again) -> None:
        for c in ("n_veh", "prev_claims", "company"):
            np.testing.assert_array_equal(again[c].to_numpy(), off[c].to_numpy(), c)
        for c in ("expiring", "premium", "p_accept"):
            np.testing.assert_allclose(again[c].to_numpy(), off[c].to_numpy(), rtol=0, atol=1e-6, err_msg=c)
        accept = again["p_accept"].to_numpy() > off["u_stay"].to_numpy()
        np.testing.assert_array_equal(accept, off["u_stay"].to_numpy() < off["p_accept"].to_numpy())

    def test_offers_are_the_same_with_the_whole_later_history(self) -> None:
        off = self.res.offers
        self.assertGreater(len(off), 2000)
        self.assertSameOffers(off, self.evaluate(off))
        self.assertTrue({"Insured Did Not Renew", "Renewed"} <= set(off.outcome))

    def test_later_claims_moves_and_records_cannot_change_an_offer(self) -> None:
        # one offer per policy (a claim the day after one offer would rightly count at the policy's next offer)
        sim, off = self.sim, self.res.offers.sample(frac=1, random_state=1).drop_duplicates("pol").sort_values("exp_term")
        p, v, drv = sim.st.p, sim.st.v, sim.pop.drv
        saved = (list(sim.clm_pol), list(sim.clm_report), list(sim.recs.parts), sim.recs._frame, p["homeowner"].copy(),
                 v["primary_drv"].copy(), drv["marital"].copy(), list(sim.af_pol), list(sim.af_report))
        try:
            pol, o = off.pol.to_numpy(), off.offer_day.to_numpy()
            # a claim reported the day after each offer, and a serious record known the day after it
            sim.clm_pol.append(pol)
            sim.clm_report.append(o + 1)
            d = drv.drv.to_numpy()[np.isin(drv.pol.to_numpy(), pol)]
            for _ in range(3):
                sim.recs.add(d, np.full(len(d), o.min() - 10), np.full(len(d), simulate.KIND["major"]), np.full(len(d), o.max() + 1))
            # later exposure: every car of the expiring term moves to another ZIP the day after the offer, with
            # another driver, and the household's current state is scrambled
            r = pd.concat([self.res.rows, self.res.issued_rows], ignore_index=True)
            later = self.res.rows[self.res.rows.term.isin(off.exp_term)].copy()
            later["s"] = off.set_index("exp_term").offer_day.reindex(later.term).to_numpy() + 1
            later["zi"], later["drv"] = (later.zi + 1) % len(sim.ref.zips), later.drv[::-1].to_numpy()
            p["homeowner"][:] = 1 - p["homeowner"]
            v["primary_drv"][:] = v["primary_drv"][::-1]
            drv["marital"] = "M"
            self.assertSameOffers(off, self.evaluate(off, pd.concat([r, later], ignore_index=True)))
            # but a claim reported on the offer date itself counts, and lowers the chance of renewing
            fresh = off[off.prev_claims == 0]
            sim.clm_pol.append(fresh.pol.to_numpy())
            sim.clm_report.append(fresh.offer_day.to_numpy())
            again = self.evaluate(fresh)
            self.assertTrue((again.prev_claims.to_numpy() == 1).all() and (again.p_accept.to_numpy() < fresh.p_accept.to_numpy()).all())
            # and an at-fault one lowers it further
            sim.af_pol.append(fresh.pol.to_numpy())
            sim.af_report.append(fresh.offer_day.to_numpy())
            worse = self.evaluate(fresh)
            self.assertTrue((worse.p_accept.to_numpy() < again.p_accept.to_numpy()).all())
        finally:
            sim.clm_pol[:], sim.clm_report[:], sim.recs.parts[:] = saved[0], saved[1], saved[2]
            sim.af_pol[:], sim.af_report[:] = saved[7], saved[8]
            sim.recs._frame, p["homeowner"][:], v["primary_drv"][:], drv["marital"] = saved[3], saved[4], saved[5], saved[6]

    def test_records_count_from_the_day_they_become_known(self) -> None:
        sim = self.sim
        off = self.res.offers.drop_duplicates("pol")                # the review takes one offer per policy
        clean = ~simulate.underwriting_review(sim, off.pol.to_numpy(), off.offer_day.to_numpy(), off.eff.to_numpy())
        off = off[clean].iloc[:200]                                 # offers it does not flag as things stand
        pol, o, eff = off.pol.to_numpy(), off.offer_day.to_numpy(), off.eff.to_numpy()
        drv = sim.pop.drv
        dp, rem = drv.pol.to_numpy(), drv.removed_day.to_numpy()
        # one driver of each policy who is on it on the offer date
        i_of = pd.Series(np.arange(len(pol)), index=pol)
        on = np.isin(dp, pol) & (drv.added_day.to_numpy() <= o[i_of.reindex(dp).fillna(0).astype(int).to_numpy()])
        d = pd.DataFrame({"drv": drv.drv.to_numpy()[on], "pol": dp[on]}).drop_duplicates("pol")
        d = d[(rem[d.drv] < 0) | (rem[d.drv] > o[i_of[d.pol].to_numpy()])]
        when = o[i_of[d.pol].to_numpy()]
        # (a policy in force five years or more by the renewal date is not non-renewed for accidents alone: 215 ILCS
        # 5/143.19.1)
        mature = sim.ref.cal.age(eff[i_of[d.pol].to_numpy()], sim.st.p["inception_day"][d.pol.to_numpy()]) >= simulate.MATURE_YEARS
        self.assertTrue(mature.any() and (~mature).any())
        saved = (list(sim.recs.parts), sim.recs._frame)
        try:
            for known, flagged in ((when + 1, False), (when, True)):
                sim.recs.parts[:] = saved[0]
                sim.recs._frame = None
                for _ in range(2):     # two at-fault accidents in the year before the renewal
                    sim.recs.add(d.drv, when - 200, np.full(len(d), simulate.KIND["accident"]), known)
                got = simulate.underwriting_review(sim, pol, o, eff)[i_of[d.pol].to_numpy()]
                self.assertEqual(bool(got[~mature].all()), flagged)
                self.assertEqual(bool(got[~mature].any()), flagged)
                self.assertFalse(got[mature].any())
        finally:
            sim.recs.parts[:], sim.recs._frame = saved


class ClaimEconomicsTest(unittest.TestCase):
    """The share of fault is part of the crash and changes what is paid and recovered (truth.fault_share,
    other_party_share); the insured's deductible comes back with a subrogation recovery (claims._schedule); and a car
    in the shop for a paid repair has no driving loss (truth.off_the_road)."""

    @classmethod
    def setUpClass(cls) -> None:
        cfg = replace(C.Config(), n_policies=700, seed=5)
        cls.ref = refdata.load(cfg)
        cls.st = truth.Static.build(population.build(cfg, cls.ref), cls.ref)

    def crashes(self, seed: int, boost: float = 1.0, off_until=None):
        """One year of losses for every car of the book, with the loss rates multiplied by `boost`."""
        V = np.arange(len(self.st.v["pol"]))
        ctx = truth.context(self.st, self.ref.cal, V, np.zeros(len(V), dtype=int), np.full(len(V), 365))
        ctx["rate"] = {k: r * boost for k, r in ctx["rate"].items()}
        if off_until is not None:
            ctx["off_until"] = off_until
        rng = [np.random.default_rng([seed, k]) for k in range(3)]
        occ, feat, wrecks, deaths, _ = truth.simulate(ctx, self.st, self.ref.cal, rng[0], 0, rng[1], rng[2])
        return ctx, occ, feat, wrecks, deaths

    def test_fault_share_follows_the_kind_of_crash(self) -> None:
        r = np.random.default_rng(1)
        at_fault, alone, not_at_fault = (truth.fault_share(k, 20_000, r) for k in ("AF_MV", "AF_SV", "NAF"))
        self.assertTrue(((at_fault >= 51) & (at_fault <= 100)).all())
        self.assertAlmostEqual((at_fault == 100).mean(), C.FAULT_SHARE["AF_MV"]["p_whole"], delta=0.02)
        self.assertEqual(set(at_fault[at_fault < 100]), set(range(51, 100)))
        self.assertTrue((alone == 100).all())
        self.assertTrue(((not_at_fault == 0) | ((not_at_fault >= 5) & (not_at_fault <= 49))).all())
        self.assertAlmostEqual((not_at_fault == 0).mean(), C.FAULT_SHARE["NAF"]["p_whole"], delta=0.02)
        self.assertTrue((truth.fault_share("PARKED", 5, r) == -1).all() and (truth.fault_share("GLASS", 5, r) == -1).all())

    def test_the_other_party_owes_its_share_and_nothing_to_an_insured_mostly_at_fault(self) -> None:
        got = truth.other_party_share([0, 20, 49, 50, 51, 100, -1])
        self.assertTrue(np.allclose(got, [1.0, 0.80, 0.51, 0.50, 0.0, 0.0, 1.0]))
        # the expected loss integrates over the same distribution the crashes are drawn from
        share, weight = truth.FAULT_POINTS
        drawn = truth.fault_share("AF_MV", 400_000, np.random.default_rng(2)) / 100
        self.assertAlmostEqual(float(weight.sum()), 1.0, places=12)
        self.assertAlmostEqual(float((share * weight).sum()), drawn.mean(), delta=0.001)
        self.assertAlmostEqual(float((share ** 2 * weight).sum()), (drawn ** 2).mean(), delta=0.001)
        owed = truth.other_party_share(truth.fault_share("NAF", 400_000, np.random.default_rng(3))).mean()
        self.assertAlmostEqual(truth.MEAN_RECOVERED["NAF"], C.P_SUBROGATION["NAF"] * truth.MEAN_SUBRO * owed, delta=0.001)
        self.assertAlmostEqual(truth.MEAN_RECOVERED["PARKED"], C.P_SUBROGATION["PARKED"] * truth.MEAN_SUBRO, places=12)

    def test_liability_pays_the_insureds_share_and_subrogation_recovers_the_other_partys(self) -> None:
        ctx, occ, feat, _, _ = self.crashes(seed=11, boost=6.0)
        f = feat.merge(occ[["occ", "peril", "fault", "vrow"]], on="occ")
        fault = f.fault.to_numpy()
        self.assertTrue((f.fault[f.peril == "AF_SV"] == 100).all() and (f.fault[f.peril == "PARKED"] == -1).all())
        self.assertTrue(f.fault[f.peril == "AF_MV"].between(51, 100).all() and f.fault[f.peril == "NAF"].between(0, 49).all())
        # property damage: the other party's damages times the insured's share, within the limit
        pd_ = (f.cvg == "PD") & (f.paid > 0)
        self.assertGreater(int((pd_ & (fault < 100)).sum()), 30)
        owed_pd = np.maximum(f.gross * fault / 100, np.minimum(f.gross, C.MIN_CLAIM_PAYMENT))     # never a few dollars
        want = np.minimum(owed_pd, ctx["pd_lim"][f.vrow.to_numpy()])
        self.assertTrue(np.allclose(f.paid[pd_], want[pd_]))
        # bodily injury: never more than the damages times the share (the per-person and per-accident limits cut it)
        bi = (f.cvg == "BI") & (f.paid > 0)
        self.assertGreater(int((bi & (fault < 100)).sum()), 10)
        self.assertTrue((f.paid[bi] <= f.gross[bi] * fault[bi] / 100 + 0.005).all())
        self.assertTrue(np.isclose(f.paid[bi], f.gross[bi] * fault[bi] / 100).any())
        # subrogation: none for an insured at fault, and at most the other party's share of the payment net of salvage
        coll = f.cvg == "COLL"
        self.assertFalse((f.subro[f.peril.isin(["AF_MV", "AF_SV"])] > 0).any())
        sub = coll & (f.subro > 0)
        self.assertGreater(int((sub & (fault > 0)).sum()), 4)
        owed = truth.other_party_share(fault)
        self.assertTrue((f.subro[sub] <= (owed * (f.paid - f.salvage))[sub] + 1e-6).all())
        # and the deductible comes back in the share the payment does (215 ILCS 5/143b)
        ded = ctx["coll_ded"][f.vrow.to_numpy()]
        self.assertTrue(np.allclose((f.ded_back / ded)[sub], (f.subro / (f.paid - f.salvage))[sub]))
        self.assertFalse((f.ded_back[~sub] != 0).any())

    def test_a_car_in_the_shop_has_no_driving_loss(self) -> None:
        driven = list(C.OFF_ROAD_PERILS)
        ctx, occ, feat, _, _ = self.crashes(seed=12, boost=25.0)       # many losses a car, so repairs and crashes overlap
        days = occ.occ.map(feat.groupby("occ").repair_days.max()).fillna(0.0)
        rep = occ[days.to_numpy() > 0].assign(days=days[days.to_numpy() > 0])
        self.assertGreater(len(rep), 500)
        # a repair is a paid collision, comprehensive or uninsured motorist property damage feature that is not a
        # total loss, never glass
        shop = feat[feat.repair_days > 0]
        self.assertTrue(shop.cvg.isin(["COLL", "COMP", "UMPD"]).all() and (shop.paid > 0).all() and not shop.total.any())
        self.assertTrue((shop.cvg == "UMPD").any())
        self.assertFalse(occ.peril[occ.occ.isin(shop.occ)].eq("GLASS").any())
        # a rental car is kept for the days of the repair
        rent = feat.loc[feat.cvg == "RENT", ["occ", "rent_days"]].merge(shop[["occ", "repair_days"]], on="occ")
        self.assertGreater(len(rent), 50)
        self.assertTrue((rent.rent_days == rent.repair_days).all())
        m = rep[["vrow", "day", "days", "occ"]].merge(occ.loc[occ.peril.isin(driven), ["vrow", "day", "occ"]], on="vrow", suffixes=("", "_next"))
        inside = (m.day_next > m.day) & (m.day_next <= m.day + m.days)
        self.assertEqual(int(inside.sum()), 0)
        same_day = (m.day_next == m.day) & (m.occ_next > m.occ)
        self.assertEqual(int(same_day.sum()), 0)
        # other losses still happen to a car in the shop
        other = rep[["vrow", "day", "days"]].merge(occ.loc[~occ.peril.isin(driven), ["vrow", "day"]], on="vrow", suffixes=("", "_next"))
        self.assertGreater(int(((other.day_next > other.day) & (other.day_next <= other.day + other.days)).sum()), 0)
        # a car in the shop all year (an earlier period's repair) has no driving loss at all, and the others do
        n = len(self.st.v["pol"])
        until = np.where(np.arange(n) % 2 == 0, 10 ** 6, -10 ** 6)
        _, occ2, _, wrecks2, deaths2 = self.crashes(seed=12, boost=25.0, off_until=until)
        in_shop = until[occ2.vrow.to_numpy()] > 0
        self.assertFalse(occ2.peril[in_shop].isin(driven).any())
        self.assertTrue(occ2.peril[~in_shop].isin(driven).any() and (~occ2.peril[in_shop].isin(driven)).any())
        self.assertFalse((until[deaths2.vrow.to_numpy().astype(int)] > 0).any())      # nor does anyone die in a crash that did not happen

    def test_a_repair_keeps_the_car_off_the_road_into_its_next_rows(self) -> None:
        """End to end (simulate.run), with loss rates raised so that repairs and crashes would overlap often: no
        driving loss falls inside a repair, though many repairs are under way when the car's exposure row ends (at an
        endorsement, a renewal, or the start of the extract) and its next row is simulated separately."""
        saved = dict(C.BASE_RATE)
        try:
            for k in ("AF_MV", "AF_SV", "NAF", "PARKED", "ANIMAL", "WEATHER", "VANDALISM"):
                C.BASE_RATE[k] = saved[k] * 30
            cfg = replace(C.Config(), n_policies=500, seed=3)
            ref = refdata.load(cfg)
            res = simulate.run(cfg, ref, population.build(cfg, ref))
        finally:
            C.BASE_RATE.update(saved)
        occ, feat = res.occ, res.feat
        days = occ.occ.map(feat.groupby("occ").repair_days.max()).fillna(0.0).to_numpy()
        rep = occ[["occ", "veh", "day", "row"]].assign(days=days)[days > 0]
        self.assertGreater(len(rep), 500)
        self.assertGreater(int((rep.day < 0).sum()), 20)               # repairs before the start (the warm-up) among them
        row_end = res.rows.set_index("row").x.reindex(rep.row).to_numpy()
        self.assertGreater(int((rep.day.to_numpy() + rep.days.to_numpy() >= row_end).sum()), 20)
        driven = occ.loc[occ.peril.isin(C.OFF_ROAD_PERILS), ["veh", "day"]]
        m = rep.merge(driven, on="veh", suffixes=("", "_next"))
        after = (m.day_next - m.day - m.days)[m.day_next > m.day]
        self.assertEqual(int((after <= 0).sum()), 0)
        self.assertGreater(int(after.between(1, 30).sum()), 50)        # and the car crashes again once it is back

    def test_off_the_road_in_order(self) -> None:
        # one car: a paid repair on day 10 keeps it in the shop 5 days; the crash on day 12 does not happen, and so starts no
        # repair of its own; hail on day 14 does, and keeps the car until day 34; the crash on day 30 does not happen,
        # the one on day 35 does
        car = [0, 0, 0, 0, 0, 0]
        day = [10, 12, 14, 30, 35, 9]
        occ = [1, 2, 3, 4, 5, 6]
        driven = [True, True, False, True, True, True]
        days = [5, 40, 20, 3, 0, 0]
        got = truth.off_the_road(car, day, occ, driven, days)
        self.assertEqual(got.tolist(), [False, True, False, True, False, False])
        # the day the repair's loss happens: a crash numbered after it does not happen, one numbered before it did
        got = truth.off_the_road([0, 0, 0], [10, 10, 10], [2, 1, 3], [False, True, True], [5, 0, 0])
        self.assertEqual(got.tolist(), [False, False, True])
        # through the last repair day, and not after; another car is not affected; nor are losses that need no driving
        got = truth.off_the_road([0, 0, 0, 1, 0], [10, 15, 16, 12, 12], [1, 2, 3, 4, 5], [True, True, True, True, False], [5, 0, 0, 0, 0])
        self.assertEqual(got.tolist(), [False, True, False, False, False])
        # a repair from an earlier period: in the shop until day 20
        got = truth.off_the_road([0, 0, 1], [18, 21, 18], [1, 2, 3], [True, True, True], [0, 0, 0], off_until=[20, -10 ** 6])
        self.assertEqual(got.tolist(), [True, False, False])
        self.assertEqual(truth.off_the_road([], [], [], [], []).tolist(), [])

    def test_the_deductible_is_paid_after_the_recovery_it_comes_out_of(self) -> None:
        legs = pd.DataFrame(dict(fid=1, day=[10, 200, 200, 200], kind=["Loss", "Loss", "Subrogation Recovery", "Salvage Recovery"],
                                 txn=["Final Payment", claims.DEDUCTIBLE_REIMBURSEMENT, "Recovery", "Recovery"],
                                 cents=[500_000, 40_000, -440_000, -90_000]))
        got = claims.in_order(legs.iloc[[1, 3, 2, 0]])
        self.assertEqual(got.txn.tolist(), ["Final Payment", "Recovery", "Recovery", claims.DEDUCTIBLE_REIMBURSEMENT])
        self.assertEqual(got.kind.tolist(), ["Loss", "Salvage Recovery", "Subrogation Recovery", "Loss"])
        order = claims.payment_kind_order(legs.kind, legs.txn)
        self.assertEqual(order.tolist(), [0, 4, 3, 2])

    def test_a_subrogated_collision_claim_passes_the_deductible_on(self) -> None:
        """Developed (claims.Development): the other insurer's payment is banked gross, the insured gets the deductible
        share that day as a loss payment on top of the settlement, and no reserve is held or changed for it."""
        cal = self.ref.cal
        occ = pd.DataFrame(dict(occ=[1, 2], day=[100, 120], peril=["NAF", "NAF"], cat=-1, at_fault=False, pol=[0, 1], veh=[0, 1],
                                drv=[0, 1], fault=[20, 0]))
        feat = pd.DataFrame(dict(occ=[1, 1, 2], cvg=["COLL", "RENT", "COLL"], claimant=1, gross=[4_500.0, 480.0, 3_000.0],
                                 paid=[4_000.0, 400.0, 2_500.0], cwp=False, total=False, salvage=0.0, subro=[2_800.0, 280.0, 0.0],
                                 retained=False, nominal=False, um_type="", offset=0.0, cap=[9_500.0, 900.0, 9_500.0], room=np.inf,
                                 rent_days=[0.0, 10.0, 0.0], death=False, injured=-1, ded_back=[350.0, 0.0, 0.0],
                                 repair_days=[10.0, 0.0, 8.0]))
        dev = claims.Development(cal, np.random.default_rng(3), np.random.default_rng(4))
        out = dev.add(occ, feat)
        self.assertEqual(out.fault_pct.tolist(), [20, 0])               # the crash's own share of fault, not a new draw
        _, f, pays, res = dev.result()
        f = f.set_index(["occ", "cvg"])
        fid = int(f.loc[(1, "COLL"), "fid"])
        mine = pays[pays.fid == fid]
        back = mine[mine.txn == claims.DEDUCTIBLE_REIMBURSEMENT]
        rec = mine[mine.kind == "Subrogation Recovery"]
        self.assertEqual(back.amount.tolist(), [350.0])
        self.assertEqual(back.kind.tolist(), ["Loss"])
        self.assertEqual(rec.amount.tolist(), [-3_150.0])               # the company's 2,800 and the insured's 350
        self.assertEqual(back.day.tolist(), rec.day.tolist())
        self.assertLess(int(rec.seq.iloc[0]), int(back.seq.iloc[0]))
        self.assertGreater(int(rec.day.iloc[0]), int(f.loc[(1, "COLL"), "close_day"]))
        self.assertTrue(cal.is_business(rec.day.to_numpy()).all())
        # the rental's share comes back the same day, with no deductible to it
        rent = pays[(pays.fid == int(f.loc[(1, "RENT"), "fid"])) & (pays.kind == "Subrogation Recovery")]
        self.assertEqual(rent.amount.tolist(), [-280.0])
        self.assertEqual(rent.day.tolist(), rec.day.tolist())
        # the feature's ultimates: what it pays and what it recovers both hold the deductible share
        self.assertAlmostEqual(float(f.loc[(1, "COLL"), "paid"]), 4_350.0)
        self.assertAlmostEqual(float(f.loc[(1, "COLL"), "subro"]), 3_150.0)
        self.assertAlmostEqual(float(mine[mine.kind == "Loss"].amount.sum()), 4_350.0)
        # no reserve after the feature's close, and none ever above what the car itself could pay
        r = res[(res.fid == fid) & (res.rtype == "Loss")]
        self.assertTrue((r.day <= int(f.loc[(1, "COLL"), "final_close_day"])).all())
        self.assertAlmostEqual(float(r.delta.sum()), 0.0)
        # a claim with no subrogation passes nothing on
        other = pays[pays.fid == int(f.loc[(2, "COLL"), "fid"])]
        self.assertFalse((other.txn == claims.DEDUCTIBLE_REIMBURSEMENT).any())
        self.assertAlmostEqual(float(f.loc[(2, "COLL"), "paid"]), 2_500.0)


class ChargeabilityTest(unittest.TestCase):
    def test_a_later_settlement_cannot_change_an_earlier_status(self) -> None:
        fid_occ = pd.DataFrame({"fid": [1, 2], "occ": [10, 10]})
        pays = pd.DataFrame({"fid": [1, 2, 1], "day": [5, 20, 40], "amount": [400.0, 700.0, 50.0], "seq": [0, 1, 2]})
        self.assertEqual(chargeable_days(pays, fid_occ)[10], 20)
        bigger = pays.assign(amount=[400.0, 700.0, 90_000.0])          # change only the payment after day 20
        self.assertEqual(chargeable_days(bigger, fid_occ)[10], 20)
        small = pays.assign(amount=[400.0, 100.0, 50.0])               # never reaches the threshold
        self.assertNotIn(10, chargeable_days(small, fid_occ).index)


if __name__ == "__main__":
    unittest.main()
