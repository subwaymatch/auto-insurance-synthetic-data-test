"""Producers leave and their books pass to colleagues (tables._departures, validate.integrity_producers).

Run with:  python -m unittest discover -s tests

An agency has a second producer only from 200 policies on, which the small books test_generator.py builds never
reach, so most tests here run tables._producers on a made-up book: one large agency, one of middling size, one with
a single producer and a direct unit, with policies in force, canceled and not renewed.
"""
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
from autoins import refdata, schema, tables  # noqa: E402
from autoins.pipeline import generate  # noqa: E402
from autoins.refdata import Calendar  # noqa: E402
from autoins.tables import NEVER  # noqa: E402

SIZES = {1: 2400, 2: 700, 3: 150, 4: 300}           # policies of each agency; agency 4 is the direct unit


def made_up_book(ref, seed: int = 3):
    """(agencies, appointment days, policies, inception days, terms) for tables._producers."""
    cal, r = ref.cal, np.random.default_rng(seed)
    V = cal.valuation_day
    agencies = pd.DataFrame({"agency_id": list(SIZES), "channel": ["Independent Agent", "Exclusive Agent", "Independent Agent", "Direct"],
                             "zi": [0, 1, 2, -1], "principal_first": ["Ada", "Ben", "Cyd", ""],
                             "principal_last": ["Alder", "Birch", "Cedar", ""]})
    appointed = cal.next_business(np.array([-7000, -5000, -3000, -8000]))
    agency_id = np.repeat(agencies.agency_id.to_numpy(), list(SIZES.values()))
    n = len(agency_id)
    since = appointed[agency_id - 1]
    inception = since + (r.random(n) * (V - since)).astype(np.int64)
    pol = pd.DataFrame({"pol": np.arange(n), "agency_id": agency_id})
    # the term each policy was last seen in: one already running on the start date for the book written before it
    s = np.where(inception < 0, -r.integers(1, 180, n), inception)
    fate = r.integers(0, 3, n)                                      # 0 in force, 1 canceled, 2 not renewed
    first_day = np.maximum(s, 0) + 1
    cancel = np.where(fate == 1, np.minimum(first_day + r.integers(0, 1500, n), V), -1)
    e = np.where(fate == 2, first_day + r.integers(1, 1500, n), V + 1 + r.integers(0, 180, n))
    e = np.where(fate == 2, np.minimum(e, V + 60), e)
    terms = pd.DataFrame({"term": np.arange(n), "pol": np.arange(n), "s": s, "e": e, "cancel_day": cancel,
                          "nonrenewal_reason": np.where(fate == 2, "Insured Did Not Renew", "")})
    # a few canceled policies were renewed before the company knew: the renewal is canceled from its first day
    late = np.flatnonzero((fate == 1) & (cancel < V - 40))[:25]
    terms.loc[late, "e"] = cancel[late] + 30
    void = pd.DataFrame({"term": n + np.arange(len(late)), "pol": late, "s": cancel[late] + 30, "e": cancel[late] + 395,
                         "cancel_day": cancel[late] + 30, "nonrenewal_reason": ""})
    return agencies, appointed, pol, inception, pd.concat([terms, void], ignore_index=True)


def cover_end(pol: pd.DataFrame, terms: pd.DataFrame) -> np.ndarray:
    """The day each policy's cover ended, worked out one policy at a time (NEVER while it is in force)."""
    over = np.full(len(pol), NEVER)
    for p, g in terms.groupby("pol"):
        g = g.sort_values("s")
        cancels = g.cancel_day[g.cancel_day >= 0]
        if len(cancels):
            over[p] = cancels.min()
        elif g.nonrenewal_reason.iloc[-1] != "":
            over[p] = g.e.iloc[-1]
    return over


def published(cal, agencies, appointed, prod, pol, inception, terms, servicer, hist, folder: Path) -> dict:
    """The tables validate.integrity_producers reads, written as the generator writes them and read back as the
    validator reads them."""
    D = lambda day: pd.Series(cal.date(np.asarray(day))).dt.strftime("%Y-%m-%d").to_numpy()
    blank = lambda day, none: np.where(np.asarray(day) != none, D(np.where(np.asarray(day) != none, day, 0)), "")
    code = "IL-" + prod.agency_id.astype(str).str.zfill(5) + "-" + prod.groupby("agency_id").cumcount().add(1).astype(str).str.zfill(2)
    channel = agencies.set_index("agency_id").channel
    out = {
        "agency": pd.DataFrame({"agency_id": agencies.agency_id, "channel": agencies.channel, "appointment_date": D(appointed)}),
        "producer": pd.DataFrame({"producer_id": prod.producer + 1, "producer_code": code, "agency_id": prod.agency_id,
                                  "start_date": D(prod.start), "end_date": blank(prod.end, NEVER)}),
        "policy": pd.DataFrame({"policy_id": pol.pol + 1, "agency_id": pol.agency_id,
                                "producer_id": pd.array(np.where(servicer >= 0, servicer + 1, pd.NA), dtype="Int64"),
                                "distribution_channel": channel.reindex(pol.agency_id).to_numpy(),
                                "original_inception_date": D(inception)}),
        "policy_term": pd.DataFrame({"policy_term_id": terms.term + 1, "policy_id": terms.pol + 1,
                                     "term_number": terms.groupby("pol").s.rank(method="first").astype(int) + 1,
                                     "business_type": "Renewal", "effective_date": D(terms.s), "expiration_date": D(terms.e),
                                     "offer_date": D(terms.s - 40), "cancel_date": blank(terms.cancel_day, -1),
                                     "nonrenewal_reason": terms.nonrenewal_reason}),
        "policy_producer_history": pd.DataFrame({"policy_producer_history_id": np.arange(1, len(hist) + 1), "policy_id": hist.pol + 1,
                                                 "producer_id": hist.producer + 1, "from_date": D(hist.day),
                                                 "to_date": blank(hist.until, NEVER), "reason": hist.reason}),
    }
    for name, df in out.items():
        df.to_csv(folder / f"{name}.csv", index=False, lineterminator="\n")
    return validate.load(folder)


def failed(t: dict, valuation) -> list[str]:
    """The labels of the checks of validate.integrity_producers that fail on these tables."""
    rep, out = validate.Report(), io.StringIO()
    with contextlib.redirect_stdout(out):
        validate.integrity_producers(rep, {k: v.copy() for k, v in t.items()}, valuation)
    lines = [x.strip() for x in out.getvalue().splitlines()]
    assert rep.failures == sum(x.startswith("[FAIL]") for x in lines)
    return [x[len("[FAIL] "):] for x in lines if x.startswith("[FAIL]")]


class MadeUpBook(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.cfg = replace(C.Config(), seed=11)
        cls.ref = refdata.load(cls.cfg)
        cls.cal, cls.V = cls.ref.cal, cls.ref.cal.valuation_day
        cls.book = made_up_book(cls.ref)
        cls.agencies, cls.appointed, cls.pol, cls.inception, cls.terms = cls.book
        cls.over = cover_end(cls.pol, cls.terms)

    def run_producers(self, **constants):
        """tables._producers on the made-up book, with any of its module constants replaced."""
        with contextlib.ExitStack() as stack:
            for name, value in constants.items():
                stack.enter_context(mock.patch.object(tables, name, value))
            return tables._producers(self.cfg, self.ref, self.agencies, self.appointed, self.pol, self.inception, self.terms)


class DeparturesTest(MadeUpBook):
    def assert_consistent(self, prod, servicer, hist) -> None:
        """What must hold of any outcome, checked from the day numbers (not through the validator)."""
        start, end, agency = prod.start.to_numpy(), prod.end.to_numpy(), prod.agency_id.to_numpy()
        principal = ~prod.duplicated("agency_id").to_numpy()
        left = end != NEVER
        self.assertFalse(left[principal].any())
        self.assertTrue((end[left] > start[left] + tables.PRODUCER_MIN_TENURE_DAYS).all() and (end[left] <= self.V).all())
        self.assertTrue(self.cal.is_business(end[left]).all())
        sold = self.pol.agency_id.to_numpy() != 4
        self.assertTrue((servicer[~sold] == -1).all() and (servicer[sold] >= 0).all())
        self.assertEqual(set(hist.pol), set(np.flatnonzero(sold)))
        self.assertTrue((hist.day <= self.V).all())
        h = hist.sort_values(["pol", "day"], kind="stable")
        who, day, until, pol = h.producer.to_numpy(), h.day.to_numpy(), h.until.to_numpy(), h.pol.to_numpy()
        first, last = ~h.duplicated("pol").to_numpy(), ~h.duplicated("pol", keep="last").to_numpy()
        # every producer in a row is of the policy's agency and worked there from its first day
        self.assertTrue((agency[who] == self.pol.agency_id.to_numpy()[pol]).all())
        self.assertTrue(((start[who] <= day) & (day < end[who])).all())
        # the first row is the writer's, from the inception; a later one starts the day the producer before left
        self.assertTrue((day[first] == self.inception[pol[first]]).all() and (h.reason[first] == "Wrote the Policy").all())
        self.assertTrue((h.reason[~first] == "Book Transfer").all())
        self.assertTrue((day[~first] == end[who[np.flatnonzero(~first) - 1]]).all())
        self.assertTrue((until[~last] == day[np.flatnonzero(~last) + 1]).all() and (until[last] == NEVER).all())
        # only policies in force that day are transferred, and none in force is left with a producer who has gone
        self.assertTrue((day[~first] < self.over[pol[~first]]).all())
        self.assertTrue((self.over[pol[last]] <= end[who[last]])[end[who[last]] != NEVER].all())
        np.testing.assert_array_equal(servicer[pol[last]], who[last])

    def test_departures_and_transfers_are_consistent_at_the_assumed_rate(self) -> None:
        prod, servicer, hist = self.run_producers()
        self.assert_consistent(prod, servicer, hist)
        self.assertEqual(prod.groupby("agency_id").size().to_dict(), {1: 12, 2: 4, 3: 1})
        left = prod[prod.end != NEVER]
        self.assertGreater(len(left), 0)
        self.assertGreater((hist.reason == "Book Transfer").sum(), 0)

    def test_books_pass_on_again_when_many_producers_leave(self) -> None:
        """At a high departure rate a policy passes through several producers, and every rule still holds."""
        prod, servicer, hist = self.run_producers(PRODUCER_ANNUAL_DEPARTURE=0.30)
        self.assert_consistent(prod, servicer, hist)
        self.assertGreaterEqual(hist.groupby("pol").size().max(), 3)
        # departures both before the extract (day 0) and in it
        left = prod.end[prod.end != NEVER]
        self.assertTrue((left < 0).any() and (left >= 0).any())
        # an agency with one producer keeps every policy with its principal
        alone = self.pol.agency_id.to_numpy() == 3
        self.assertTrue((servicer[alone] == prod.producer[prod.agency_id == 3].iloc[0]).all())
        self.assertEqual(int(hist.pol.isin(np.flatnonzero(alone)).sum()), SIZES[3])

    def test_the_same_seed_gives_the_same_departures(self) -> None:
        a, b = self.run_producers(), self.run_producers()
        pd.testing.assert_frame_equal(a[0], b[0])
        np.testing.assert_array_equal(a[1], b[1])
        pd.testing.assert_frame_equal(a[2], b[2])

    def test_names_starts_and_writers_are_what_they_were_before_producers_left(self) -> None:
        """With nobody leaving, the producers and each policy's producer are _producers' own draws; with departures the
        names and start dates are the same, and so is the writer of every policy whose producer was still there."""
        calm, calm_servicer, calm_hist = self.run_producers(PRODUCER_ANNUAL_DEPARTURE=1e-9)
        self.assertTrue((calm.end == NEVER).all() and (calm_hist.reason == "Wrote the Policy").all())
        self.assertEqual(len(calm_hist), int((calm_servicer >= 0).sum()))
        prod, _, hist = self.run_producers()
        pd.testing.assert_frame_equal(prod.drop(columns="end"), calm.drop(columns="end"))
        wrote = hist[hist.reason == "Wrote the Policy"].set_index("pol").producer
        before = pd.Series(calm_servicer[wrote.index.to_numpy()], index=wrote.index)
        there = self.inception[wrote.index.to_numpy()] < prod.end.to_numpy()[before.to_numpy()]
        self.assertTrue((wrote[there] == before[there]).all())
        self.assertGreater((~there).sum(), 0)                # some policies were written after their producer had gone
        self.assertTrue((wrote[~there] != before[~there]).all())

    def test_a_whole_book_goes_to_one_colleague_or_is_split(self) -> None:
        for share, split in ((1.0, False), (0.0, True)):
            prod, _, hist = self.run_producers(PRODUCER_ANNUAL_DEPARTURE=0.30, BOOK_TO_ONE_COLLEAGUE=share)
            h = hist.sort_values(["pol", "day"], kind="stable")
            giver = h.producer.shift(1)[h.reason == "Book Transfer"]
            takers = h.producer[h.reason == "Book Transfer"].groupby(giver).nunique()
            self.assertEqual(bool((takers > 1).any()), split, share)
            self.assertGreater(len(takers), 3)

    def test_a_departure_after_the_valuation_date_is_not_known(self) -> None:
        """Cut a year earlier, the extract shows the same departures up to its valuation date and none after it."""
        prod, _, _ = self.run_producers(PRODUCER_ANNUAL_DEPARTURE=0.30)
        early = Calendar(start=self.cal.start, valuation_day=self.V - 365, horizon=self.V - 364)
        with mock.patch.object(tables, "PRODUCER_ANNUAL_DEPARTURE", 0.30):
            cut, servicer, hist = tables._departures(self.cfg, early, prod.drop(columns="end"), np.full(len(self.pol), -1),
                                                     self.pol, self.inception, self.terms)
        known = prod.end.to_numpy() <= early.valuation_day
        self.assertTrue(known.any() and (prod.end.to_numpy()[~known] != NEVER).any())
        np.testing.assert_array_equal(cut.end.to_numpy(), np.where(known, prod.end.to_numpy(), NEVER))
        self.assertEqual(len(hist), 0)                       # (no policy was given a producer here: nothing to transfer)


def departure_days(cfg, cal, prod: pd.DataFrame) -> np.ndarray:
    """The day each producer leaves (NEVER if not by the valuation date): they are drawn before any policy is looked at."""
    none = pd.DataFrame({"term": [], "pol": [], "s": [], "e": [], "cancel_day": [], "nonrenewal_reason": []}).astype(
        {"term": int, "pol": int, "s": int, "e": int, "cancel_day": int})
    return tables._departures(cfg, cal, prod, np.zeros(0, dtype=int), pd.DataFrame({"pol": [], "agency_id": []}),
                              np.zeros(0, dtype=int), none)[0].end.to_numpy()


class TransferRulesTest(unittest.TestCase):
    """One agency with a principal and producers who leave during the extract, and policies placed around that day."""

    def setUp(self) -> None:
        self.cal = Calendar(start=np.datetime64("2022-01-01"), valuation_day=1825, horizon=1826)

    def test_two_producers_leaving_the_same_day_do_not_take_each_others_books(self) -> None:
        """Neither works at the agency that day, so both books go to the principal."""
        prod = pd.DataFrame({"producer": [0, 1, 2], "agency_id": [1, 1, 1], "start": [-3000, 100, 100], "weight": [1.0, 5.0, 5.0]})
        with mock.patch.object(tables, "PRODUCER_ANNUAL_DEPARTURE", 0.999), mock.patch.object(tables, "BOOK_TO_ONE_COLLEAGUE", 0.0):
            for seed in range(2000):                       # (departures roll to business days, so some seed has a tie)
                cfg = replace(C.Config(), seed=seed)
                end = departure_days(cfg, self.cal, prod)
                if end[1] == end[2]:
                    break
            self.assertEqual(end[1], end[2])
            n = 40
            pol = pd.DataFrame({"pol": np.arange(n), "agency_id": 1})
            terms = pd.DataFrame({"term": np.arange(n), "pol": np.arange(n), "s": 105, "e": 3000, "cancel_day": -1, "nonrenewal_reason": ""})
            _, servicer, hist = tables._departures(cfg, self.cal, prod, np.repeat([1, 2], n // 2), pol, np.full(n, 105), terms)
        self.assertTrue((servicer == 0).all())
        self.assertEqual((len(hist), int((hist.reason == "Book Transfer").sum())), (2 * n, n))

    def test_only_policies_in_force_on_the_day_are_transferred(self) -> None:
        cal = self.cal
        cfg = replace(C.Config(), seed=4)
        prod = pd.DataFrame({"producer": [0, 1], "agency_id": [1, 1], "start": [-3000, 100], "weight": [1.0, 1.0]})
        with mock.patch.object(tables, "PRODUCER_ANNUAL_DEPARTURE", 0.999):         # the second producer soon leaves
            end = departure_days(cfg, cal, prod)
            E = int(end[1])
            self.assertTrue(end[0] == NEVER and 190 < E < cal.valuation_day)
            term = lambda p, s, e, cancel=-1, nonrenewal="": dict(term=0, pol=p, s=s, e=e, cancel_day=cancel, nonrenewal_reason=nonrenewal)
            terms = pd.DataFrame([
                term(0, 105, 3000),                                             # in force: passes to the principal
                term(1, 105, 3000, cancel=E - 1),                               # canceled the day before: stays
                term(2, 105, 3000, cancel=E),                                   # cover ended that day: stays
                term(3, 105, 3000, cancel=E + 1),                               # canceled the day after: passes
                term(4, 105, E, nonrenewal="Insured Did Not Renew"),            # expired that day, not renewed: stays
                term(5, 105, E + 30, nonrenewal="Company Non-Renewal"),         # expires later: passes
                term(6, 105, E + 20, cancel=E - 5), term(6, E + 20, E + 385, cancel=E + 20),   # ended before a void renewal: stays
                term(7, E + 3, 3000),                                           # written after the producer left
                term(8, 105, 3000)])                                            # direct business
            terms["term"] = np.arange(len(terms))
            pol = pd.DataFrame({"pol": np.arange(9), "agency_id": [1] * 8 + [2]})
            inception = np.array([105] * 7 + [E + 3, 105])
            wrote = np.array([1] * 8 + [-1])                                    # _producers' draw: the second producer
            out, servicer, hist = tables._departures(cfg, cal, prod, wrote, pol, inception, terms)
        np.testing.assert_array_equal(out.end.to_numpy(), end)
        np.testing.assert_array_equal(servicer, [0, 1, 1, 0, 1, 0, 1, 0, -1])
        moved = hist[hist.reason == "Book Transfer"]
        self.assertEqual(sorted(moved.pol), [0, 3, 5])
        self.assertTrue((moved.day == E).all() and (moved.producer == 0).all() and (moved.until == NEVER).all())
        first = hist[hist.reason == "Wrote the Policy"].set_index("pol")
        self.assertEqual(first.producer.to_dict(), {0: 1, 1: 1, 2: 1, 3: 1, 4: 1, 5: 1, 6: 1, 7: 0})
        self.assertEqual(first.until.to_dict(), {0: E, 1: NEVER, 2: NEVER, 3: E, 4: NEVER, 5: E, 6: NEVER, 7: NEVER})
        np.testing.assert_array_equal(first.day.to_numpy(), inception[first.index.to_numpy()])
        self.assertTrue(hist.day.is_monotonic_increasing)                       # in the order the rows were made


class ValidatorTest(MadeUpBook):
    """validate.integrity_producers passes on what the generator writes and names what is wrong when it is not."""

    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        with mock.patch.object(tables, "PRODUCER_ANNUAL_DEPARTURE", 0.20):
            prod, servicer, hist = tables._producers(cls.cfg, cls.ref, cls.agencies, cls.appointed, cls.pol, cls.inception, cls.terms)
        cls.tmp = tempfile.TemporaryDirectory()
        cls.t = published(cls.cal, cls.agencies, cls.appointed, prod, cls.pol, cls.inception, cls.terms, servicer, hist,
                          Path(cls.tmp.name))
        cls.valuation = np.datetime64(cls.cfg.valuation)
        h = cls.t["policy_producer_history"]
        # one transfer made during the extract, of a policy that has not been transferred since
        cls.moved = h[(h["reason"] == "Book Transfer") & (h["from_date"] >= cls.cfg.start) & h["to_date"].isna()].iloc[0]

    @classmethod
    def tearDownClass(cls) -> None:
        cls.tmp.cleanup()

    def broken(self, **tables_changed) -> list[str]:
        return failed({**self.t, **tables_changed}, self.valuation)

    def test_the_generated_tables_pass(self) -> None:
        self.assertEqual(self.broken(), [])
        self.assertGreater(self.t["producer"]["end_date"].notna().sum(), 3)
        self.assertGreater(len(self.t["policy_producer_history"]), len(self.t["policy"]) - SIZES[4])

    def test_a_principal_who_leaves_is_caught(self) -> None:
        p = self.t["producer"].copy()
        p.loc[p["producer_code"].str.endswith("-01").idxmax(), "end_date"] = "2024-03-05"
        self.assertTrue(any("principal" in x for x in self.broken(producer=p)))

    def test_a_departure_on_a_weekend_or_after_the_valuation_date_is_caught(self) -> None:
        p = self.t["producer"]
        i = p["end_date"].notna().idxmax()
        for day in ("2026-12-26", "2027-01-04"):               # a Saturday; a Monday after the valuation date
            self.assertTrue(any("business day" in x for x in self.broken(producer=p.assign(end_date=p["end_date"].where(p.index != i, day)))))

    def test_an_agency_left_with_nobody_is_caught(self) -> None:
        """The agency's other producers start only after one of them has left."""
        p = self.t["producer"].copy()
        a = p.loc[p["end_date"].notna(), "agency_id"].iloc[0]
        gone = p.loc[(p["agency_id"] == a) & p["end_date"].notna(), "end_date"].min()
        p.loc[(p["agency_id"] == a) & ~(p["end_date"] <= gone), "start_date"] = "2027-06-01"
        self.assertTrue(any("never has no producer working" in x for x in self.broken(producer=p)))

    def test_a_missing_or_shifted_row_is_caught(self) -> None:
        h = self.t["policy_producer_history"]
        gap = h[h["policy_producer_history_id"] != self.moved["policy_producer_history_id"]]
        self.assertTrue(any("only the last row is open" in x for x in self.broken(policy_producer_history=gap)))
        # the transfer and the row before it moved a week earlier: no longer the day the producer left
        early = (pd.Timestamp(self.moved["from_date"]) - pd.Timedelta(days=7)).strftime("%Y-%m-%d")
        mine = h["policy_id"] == self.moved["policy_id"]
        shifted = h.assign(from_date=h["from_date"].where(~(mine & (h["from_date"] == self.moved["from_date"])), early),
                           to_date=h["to_date"].where(~(mine & (h["to_date"] == self.moved["from_date"])), early))
        self.assertTrue(any("dated the day the producer before left" in x for x in self.broken(policy_producer_history=shifted)))

    def test_a_policy_left_with_a_producer_who_has_gone_is_caught(self) -> None:
        """A policy in force when its producer left, with no transfer: its history stops at the producer who went."""
        h, pol = self.t["policy_producer_history"], self.t["policy"]
        mine = h["policy_id"] == self.moved["policy_id"]
        kept = h[h["policy_producer_history_id"] != self.moved["policy_producer_history_id"]].copy()
        before = (kept["policy_id"] == self.moved["policy_id"]) & (kept["to_date"] == self.moved["from_date"])
        kept.loc[before, "to_date"] = np.nan
        p = pol.assign(producer_id=pol["producer_id"].where(pol["policy_id"] != self.moved["policy_id"],
                                                            kept.loc[before, "producer_id"].iloc[0]))
        labels = self.broken(policy_producer_history=kept, policy=p)
        self.assertEqual(len(labels), 1, labels)
        self.assertIn("a policy in force the day its producer left passed to a colleague", labels[0])

    def test_a_transfer_of_a_policy_that_had_ended_is_caught(self) -> None:
        term = self.t["policy_term"].copy()
        before = (pd.Timestamp(self.moved["from_date"]) - pd.Timedelta(days=3)).strftime("%Y-%m-%d")
        mine = term["policy_id"] == self.moved["policy_id"]
        term.loc[mine, "cancel_date"] = term.loc[mine, "effective_date"].where(term.loc[mine, "effective_date"] > before, before)
        self.assertTrue(any("moves only policies in force that day" in x for x in self.broken(policy_term=term)))

    def test_the_wrong_current_producer_is_caught(self) -> None:
        pol, h = self.t["policy"], self.t["policy_producer_history"]
        writer = h[(h["policy_id"] == self.moved["policy_id"]) & (h["reason"] == "Wrote the Policy")]["producer_id"].iloc[0]
        p = pol.assign(producer_id=pol["producer_id"].where(pol["policy_id"] != self.moved["policy_id"], writer))
        labels = self.broken(policy=p)
        self.assertEqual(len(labels), 1, labels)
        self.assertTrue(labels[0].startswith("policy.producer_id is the last producer in the policy's history"))

    def test_a_producer_of_another_agency_or_not_yet_there_is_caught(self) -> None:
        h, p = self.t["policy_producer_history"], self.t["producer"]
        pol = self.t["policy"].set_index("policy_id")
        other = p.loc[p["agency_id"] != pol.loc[self.moved["policy_id"], "agency_id"], "producer_id"].iloc[0]
        swapped = h.assign(producer_id=h["producer_id"].where(h["policy_producer_history_id"] != self.moved["policy_producer_history_id"], other))
        self.assertTrue(any("is of the policy's agency" in x for x in self.broken(policy_producer_history=swapped)))
        # the producer who wrote a policy is shown starting a month after its inception
        first = h[h["reason"] == "Wrote the Policy"].merge(p, on="producer_id")
        first = first[~first["producer_code"].str.endswith("-01")].iloc[0]
        later = (pd.Timestamp(first["from_date"]) + pd.Timedelta(days=30)).strftime("%Y-%m-%d")
        late = p.assign(start_date=p["start_date"].where(p["producer_id"] != first["producer_id"], later))
        self.assertTrue(any("worked at its agency on its inception date" in x for x in self.broken(producer=late)))

    def test_an_agency_whose_first_producer_starts_after_its_appointment_is_caught(self) -> None:
        a = self.t["agency"]
        early = a.assign(appointment_date=a["appointment_date"].where(a["agency_id"] != 3, "1999-12-01"))
        labels = self.broken(agency=early)
        self.assertEqual(len(labels), 1, labels)
        self.assertIn("from its appointment date on", labels[0])

    def test_rows_numbered_out_of_order_are_caught(self) -> None:
        h = self.t["policy_producer_history"]
        ids = h["policy_producer_history_id"]
        swapped = h.assign(policy_producer_history_id=ids.where(~ids.isin([ids.min(), ids.max()]), ids.min() + ids.max() - ids))
        labels = self.broken(policy_producer_history=swapped)
        self.assertEqual(len(labels), 1, labels)
        self.assertIn("numbered in the order its rows were made", labels[0])

    def test_direct_business_with_a_history_is_caught(self) -> None:
        h, pol = self.t["policy_producer_history"], self.t["policy"]
        direct = pol.loc[pol["producer_id"].isna(), "policy_id"].iloc[0]
        extra = pd.concat([h, h.iloc[[0]].assign(policy_producer_history_id=h["policy_producer_history_id"].max() + 1, policy_id=direct)])
        self.assertTrue(any("direct business has no producer and no history" in x for x in self.broken(policy_producer_history=extra)))


class GeneratedTest(unittest.TestCase):
    """The table as the whole generator writes it (a small book: every agency has one producer, so nobody leaves)."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.TemporaryDirectory()
        cls.out = Path(cls.tmp.name)
        cls.summary = generate(replace(C.Config(), n_policies=1200, seed=5, out_dir=cls.out))

    @classmethod
    def tearDownClass(cls) -> None:
        cls.tmp.cleanup()

    def test_the_history_is_written_keyed_and_valid(self) -> None:
        t = validate.load(self.out)
        h, pol, prod = t["policy_producer_history"], t["policy"], t["producer"]
        self.assertEqual(list(h.columns), ["policy_producer_history_id", "policy_id", "producer_id", "from_date", "to_date", "reason"])
        self.assertEqual(list(prod.columns)[-2:], ["start_date", "end_date"])
        self.assertEqual(self.summary["rows"]["policy_producer_history"], len(h))
        self.assertEqual(schema.problems({name: list(df.columns) for name, df in t.items()}), [])
        self.assertEqual(failed(t, np.datetime64(self.summary["valuation"])), [])
        # one row for each agent-written policy, from its inception, with the producer the policy shows
        sold = pol[pol["producer_id"].notna()].set_index("policy_id")
        self.assertEqual(len(h), len(sold))
        rows = h.set_index("policy_id").reindex(sold.index)
        self.assertTrue((rows["producer_id"] == sold["producer_id"]).all() and (rows["from_date"] == sold["original_inception_date"]).all())
        self.assertTrue(h["to_date"].isna().all() and (h["reason"] == "Wrote the Policy").all())
        # keys continue the company's counter (not 1, 2, 3...) in the order the policies were written
        self.assertGreater(h["policy_producer_history_id"].min(), 1)
        self.assertTrue(h.sort_values("policy_producer_history_id")["policy_id"].is_monotonic_increasing)
        self.assertGreater(h["policy_producer_history_id"].diff().mean(), 1.5)


if __name__ == "__main__":
    unittest.main()
