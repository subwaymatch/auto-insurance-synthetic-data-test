"""The bulk loss reserve: what each company's actuary would have booked, month end by month end, for claims
incurred but not yet reported and for development on the claims already known (IBNR).

One table, built from the published tables alone and, for each month end, only from their rows dated on or
before it (no hindsight: an estimate does not know a claim reported, a payment made, a reserve changed or a
premium booked after its date):

* ibnr_estimate: one row for each month end, underwriting company, coverage group and accident year, with the
  earned premium, the losses reported, the a priori loss ratio, the share of ultimate losses expected to be
  reported by then, and the estimate. The general ledger posts each month's change in the estimates.

The method is Bornhuetter-Ferguson on reported incurred losses, with the a priori loss ratio taken from the
company's own emerged experience (the Cape Cod method):

    IBNR = earned premium x a priori loss ratio x (1 - percent reported)

* Earned premium is the company's, as its books stood at the month end (ledger.accounting_day, ledger.unearned):
  the premium transactions booked by then, earned evenly over their terms. Each transaction's premium is split
  between the coverage groups in the proportions of its term's exposure rows rated by the day it was booked, so
  the groups add up to the ledger's earned premium exactly.
* Reported incurred is the loss payments and the case loss reserves dated by the month end on the group's
  claim features, before salvage and subrogation (recoveries are income when they arrive, as in the ledger) and
  without adjustment expenses. A deductible reimbursement is left out with the subrogation recovery it comes from:
  it is the insured's deductible passed on, never reserved and never the company's loss.
* Percent reported comes from PERCENT_REPORTED, by the accident month's age: the development pattern the company
  is taken to have had from its years before the extract. An accident year's figure is the premium-weighted
  average of its months'.
* The a priori loss ratio is one figure for a company, coverage group and month end: the reported losses of
  the latest EXPERIENCE_MONTHS accident months divided by the premium of those months that has been "used up"
  (earned premium x percent reported), credibility-weighted with the plan loss ratio by CREDIBILITY_PREMIUM:

      (sum of w x reported incurred + K x plan) / (sum of w x earned premium x percent reported + K)

  The window rolls a month at a time, at the accident year's grain: w is the share of an accident year's months
  (those in the extract, to the month end) that fall in the window. With a window of 36 months that is 1 for
  the current accident year and the two before it, (12 - the month end's month) / 12 for the year before those,
  and 0 for older years: in March the year three back still counts for nine months of its twelve, in December
  for none. Its rows stand for the months still in the window at their year's average (the year is mature by
  then). So no accident year leaves the experience all at once, and the a priori does not step each January,
  when a window of whole calendar years would drop a mature year and take in a month of a new one. A reader can
  recompute it, and each estimate, from the rows of the month end.

The reserve is for accidents from the day the extract begins. The books open without one (ASSUMED): for the
months before it the data holds only the claims then still open or reported later, too little to estimate from,
and those claims stay at their case reserves. That costs little: what was paid on them later, late reports
included, came to 9% more than the case loss reserves held on the opening day in the default book and 53% more in
seed 101's, about $0.1 million and $0.6 million, under two points of 2022's earned premium.

What is left out (a simple method, on purpose): no separate provision for a storm's late reports (catastrophe
claims are in the experience like any others), none for unpaid adjustment expenses, no anticipated salvage or
subrogation, no discounting.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from . import config as C
from .claims import DEDUCTIBLE_REIMBURSEMENT
from .ledger import _cents, accounting_day, company_index, unearned   # noqa: F401 (company_index: reinsurance uses it from here)

# coverage group -> (the coverage codes of its claim features, the exposure premium columns it is rated in)
COVERAGE_GROUPS = {
    "Injury": (["BI", "UM", "MED"], ["bi_premium", "um_premium", "med_pay_premium"]),
    "Property Damage Liability": (["PD"], ["pd_premium"]),
    "Physical Damage": (["COLL", "COMP", "RENT", "TOW", "UMPD", "GAP"],
                        ["collision_premium", "comprehensive_premium", "rental_premium", "towing_premium", "umpd_premium",
                         "gap_premium"]),
}
GROUPS = list(COVERAGE_GROUPS)
# How a premium transaction is split when none of its term's exposure rows had been rated by the day it was booked
# (a renewal canceled from its first day; its premium nets to zero). ASSUMED: about the book's own mix.
DEFAULT_SHARE = {"Injury": 0.32, "Property Damage Liability": 0.23, "Physical Damage": 0.45}

# Share of an accident month's ultimate loss that is reported (paid or in a case reserve) a number of months after
# the month began: 1 is the end of the accident month itself. Linear in between, nothing at 0, all of it after the
# last point. TUNED to the incurred development of the simulated book itself (the default seed's accident months of
# 2022 to 2024, catastrophe claims left out, against the answer key's ultimate losses), standing in for the
# triangles of earlier years that a real company would have: injury claims are presented late and their first
# reserves are short until the review at about three months; property damage and physical damage are nearly all
# in within two months.
PERCENT_REPORTED = {
    "Injury": {1: 0.550, 2: 0.625, 3: 0.675, 4: 0.885, 5: 0.925, 8: 0.950, 13: 0.957, 15: 0.967, 25: 0.980,
               29: 0.990, 48: 0.995, 60: 1.000},
    "Property Damage Liability": {1: 0.770, 2: 0.965, 3: 0.981, 4: 0.987, 5: 0.994, 12: 0.998, 22: 1.000},
    "Physical Damage": {1: 0.855, 2: 0.983, 3: 0.991, 4: 0.995, 5: 0.997, 7: 0.999, 9: 1.000},
}
# The loss ratio the company plans on, before salvage and subrogation (ASSUMED: a 68% to 70% loss ratio after
# recoveries, which take about a sixth off physical damage payments). It is nearly the whole a priori in the first
# months and the complement of credibility afterwards.
PLAN_LOSS_RATIO = {"Injury": 0.70, "Property Damage Liability": 0.70, "Physical Damage": 0.80}
# Used-up premium, in dollars, at which the company's own experience gets half the weight (ASSUMED; more for
# injury, whose few large claims make a loss ratio slow to settle).
CREDIBILITY_PREMIUM = {"Injury": 5_000_000, "Property Damage Liability": 2_000_000, "Physical Damage": 2_000_000}
EXPERIENCE_MONTHS = 36             # accident months behind the a priori loss ratio, a rolling window (ASSUMED: three years'
                                   # experience, as a small company's actuary would weigh it)


class Periods:
    """The extract's accounting months, as the ledger counts them. Month 0 is the month the extract begins in and
    months before it are negative; the ledger's period k is month k - 1 (period 0: the day before the extract
    begins). Days are day numbers from the start date."""

    def __init__(self, cal) -> None:
        self.start = cal.start.astype("M8[D]")
        self.V = int(cal.valuation_day)
        self.month0 = self.start.astype("M8[M]")
        self.n_months = int(self.month_of(self.V)) + 1
        self.month_end = np.array([self.last_day(m) for m in range(self.n_months)])

    def day(self, dates) -> np.ndarray:
        return (pd.to_datetime(dates).to_numpy().astype("M8[D]") - self.start).astype(np.int64)

    def first_of(self, m) -> int:
        return int(((self.month0 + np.timedelta64(int(m), "M")).astype("M8[D]") - self.start).astype(int))

    def last_day(self, m) -> int:
        """The last day of month m known to the extract: its last calendar day, or the valuation day."""
        return min(self.first_of(m + 1) - 1, self.V)

    def month_of(self, d) -> np.ndarray:
        return ((self.start + np.asarray(d).astype("timedelta64[D]")).astype("M8[M]") - self.month0).astype(np.int64)

    def year_of(self, m) -> np.ndarray:
        """Calendar year of month m."""
        return (self.month0 + np.asarray(m).astype("timedelta64[M]")).astype("M8[Y]").astype(np.int64) + 1970

    def label(self, m) -> np.ndarray:
        return np.array([str(self.month0 + np.timedelta64(int(k), "M")) for k in np.atleast_1d(m)])

    def date(self, d) -> np.ndarray:
        return pd.Series(self.start + np.atleast_1d(d).astype("timedelta64[D]")).dt.strftime("%Y-%m-%d").to_numpy()

    def elapsed(self, m: int) -> float:
        """The share of month m that has passed by its last known day: 1, or less in the valuation month."""
        return (self.last_day(m) - self.first_of(m) + 1) / (self.first_of(m + 1) - self.first_of(m))


def percent_reported(group: str, months) -> np.ndarray:
    """PERCENT_REPORTED for accident months that began `months` months ago (a fraction in the valuation month)."""
    knots = PERCENT_REPORTED[group]
    return np.interp(np.asarray(months, dtype=float), [0.0, *knots], [0.0, *knots.values()])


def companies(T: dict) -> np.ndarray:
    return np.sort(T["underwriting_company"].company_id.to_numpy())


def coverage_shares(P: Periods, T: dict, booked: np.ndarray) -> np.ndarray:
    """[transaction, group]: how each premium transaction's premium is split between the coverage groups: in the
    proportions of the coverage premiums on its term's exposure rows rated by the day it was booked; with none of
    those, of the rows of the policy's latest earlier term rated by then (the term it renewed); with none at all,
    DEFAULT_SHARE. Only rows rated by the day it was booked count, so the split never moves once it is booked."""
    tx, ex = T["premium_transaction"], T["exposure"]
    rows = pd.DataFrame({"policy_term_id": ex.policy_term_id.to_numpy(), "rated": P.day(ex.rating_date)})
    for g, (_, cols) in COVERAGE_GROUPS.items():
        rows[g] = ex[[c for c in cols if c in ex.columns]].sum(axis=1).to_numpy()      # (a coverage the book does not sell has no column)
    pairs = pd.DataFrame({"policy_term_id": tx.policy_term_id.to_numpy(), "i": np.arange(len(tx)), "booked": booked}).merge(rows, on="policy_term_id")
    pairs = pairs[pairs.rated <= pairs.booked]
    got = pairs.groupby("i")[GROUPS].sum().reindex(np.arange(len(tx))).fillna(0.0).to_numpy()
    none = got.sum(axis=1) <= 0
    if none.any() and "policy_id" in tx and "policy_id" in ex and "policy_term" in T:
        # the term it renewed: the policy's latest term with rows rated by then
        start = T["policy_term"].set_index("policy_term_id").effective_date
        rows["policy_id"], rows["start"] = ex.policy_id.to_numpy(), P.day(start.reindex(rows.policy_term_id))
        want = pd.DataFrame({"policy_id": tx.policy_id.to_numpy()[none], "i": np.flatnonzero(none), "booked": np.asarray(booked)[none]})
        pairs = want.merge(rows.drop(columns="policy_term_id"), on="policy_id")
        pairs = pairs[pairs.rated <= pairs.booked]
        pairs = pairs[pairs.start == pairs.groupby("i").start.transform("max")]
        got[none] = pairs.groupby("i")[GROUPS].sum().reindex(np.flatnonzero(none)).fillna(0.0).to_numpy()
    total = got.sum(axis=1, keepdims=True)
    return np.where(total > 0, got / np.where(total > 0, total, 1.0), np.array([DEFAULT_SHARE[g] for g in GROUPS]))


def coverage_legs(P: Periods, T: dict, booked: np.ndarray) -> np.ndarray:
    """[transaction, group]: each premium transaction's written premium, in cents, split between the coverage groups as
    it was booked: what the transaction wrote or returned on each group's premium of the exposure rows it changed,
    counting only rows rated by the day it was booked (so the split of a transaction already booked never moves when
    later records are added). A new business or renewal writes the rows that begin with the term; an endorsement writes
    the rows starting on its effective day and returns those ending on it, each for the rest of the term (pro rata, as
    tables._transactions books it); a cancellation returns the rows ending on its day (unless an endorsement booked by
    then returned them) and the rows still in force that day, the ones a cancellation for non-payment that is later
    reinstated leaves running; a reinstatement puts back the rows in force on its day. What was waived
    (premium_transaction.waived_premium) comes off the groups in proportion to their size, so a change that moves
    premium between groups keeps its legs even when it writes nothing in all. The legs add up to the written premium
    to the cent. A renewal issued with a car later found written off before it began, whose rows were rated again
    without the car once the loss was known, is split as coverage_shares splits it (in the proportions of the term it
    renewed); the endorsement back to its first day then writes the term's rows as rated by then less what the renewal
    wrote on each group, so the term's legs add up to its rows. Any other transaction the rows rated by then do not
    reproduce is split as coverage_shares splits it."""
    return _coverage_legs(P, T, booked)[0]


def _coverage_legs(P: Periods, T: dict, booked: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """coverage_legs, and whether each transaction's legs came from the rows it changed (rather than coverage_shares)."""
    tx, ex, tm = T["premium_transaction"], T["exposure"], T["policy_term"].set_index("policy_term_id")
    nG = len(GROUPS)
    prem = np.column_stack([ex[[c for c in cols if c in ex.columns]].sum(axis=1).to_numpy(dtype=float)
                            for _, cols in COVERAGE_GROUPS.values()])
    rt = ex.policy_term_id.to_numpy()
    s0, e = P.day(tm.effective_date.reindex(rt)), P.day(tm.expiration_date.reindex(rt))
    rows = pd.DataFrame({"term": rt, "a": P.day(ex.coverage_start_date), "x": P.day(ex.coverage_end_date),
                         "rated": P.day(ex.rating_date), "s0": s0, "e": e, "span": np.maximum(e - s0, 1), "row": np.arange(len(ex))})
    kind, term = tx.transaction_type.to_numpy(), tx.policy_term_id.to_numpy()
    d = P.day(tx.effective_date)
    booked = np.asarray(booked)
    T_ = pd.DataFrame({"i": np.arange(len(tx)), "term": term, "d": d, "booked": booked, "kind": kind})
    legs = np.zeros((len(tx), nG))

    def add(m: pd.DataFrame, factor: np.ndarray) -> None:
        np.add.at(legs, m.i.to_numpy(), prem[m.row.to_numpy()] * factor[:, None])

    known = lambda m: m[m.rated.to_numpy() <= m.booked.to_numpy()]
    rest = lambda m: (m.e.to_numpy() - m.d.to_numpy()) / m.span.to_numpy()
    # new business and renewals: the rows that begin with the term, in full
    m = known(T_[np.isin(kind, ["New Business", "Renewal"])].merge(rows, on="term"))
    m = m[m.a.to_numpy() == m.s0.to_numpy()]
    add(m, np.ones(len(m)))
    # endorsements: the rows starting on the day (after the term's start), less the rows ending on it (before its end)
    endorse = T_[kind == "Endorsement"]
    m = known(endorse.merge(rows, left_on=["term", "d"], right_on=["term", "a"]))
    m = m[m.a.to_numpy() > m.s0.to_numpy()]
    add(m, rest(m))
    m = known(endorse.merge(rows, left_on=["term", "d"], right_on=["term", "x"]))
    m = m[m.x.to_numpy() < m.e.to_numpy()]
    add(m, -rest(m))
    # cancellations: the rows ending on the day, unless an endorsement booked by then returned them, and the rows still
    # in force on it; reinstatements: the rows in force on the day
    cancel = T_[kind == "Cancellation"]
    same = cancel.merge(endorse[["term", "d", "booked"]].rename(columns={"booked": "b2"}), on=["term", "d"])
    took = set(same.loc[same.b2.to_numpy() <= same.booked.to_numpy(), "i"])
    m = known(cancel[~cancel.i.isin(took)].merge(rows, left_on=["term", "d"], right_on=["term", "x"]))
    m = m[m.x.to_numpy() < m.e.to_numpy()]
    add(m, -rest(m))
    for k, sign in (("Cancellation", -1.0), ("Reinstatement", 1.0)):
        m = known(T_[kind == k].merge(rows, on="term"))
        m = m[(m.a.to_numpy() <= m.d.to_numpy()) & (m.x.to_numpy() > m.d.to_numpy())]
        add(m, sign * rest(m))
    written = _cents(tx.written_premium)
    want = tx.written_premium.to_numpy(dtype=float) + (tx.waived_premium.to_numpy(dtype=float) if "waived_premium" in tx else 0.0)
    size = np.abs(legs).sum(axis=1)
    reproduced = (np.abs(legs.sum(axis=1) - want) <= 0.05) & ((size > 0) | (written == 0))
    # the part not booked (waived) comes off each group in proportion to its size
    off = legs.sum(axis=1) - written / 100
    legs = legs - off[:, None] * np.abs(legs) / np.where(size > 0, size, 1.0)[:, None]
    cents = np.round(legs * 100).astype(np.int64)
    # anything a transaction's rows do not reproduce: in the proportions of its term's coverage premiums
    share = coverage_shares(P, T, booked)
    fallback = np.round(written[:, None] * share).astype(np.int64)
    cents = np.where(reproduced[:, None], cents, fallback)
    # to the cent: the rounding remainder goes to the largest group
    big = np.argmax(np.abs(cents), axis=1)
    cents[np.arange(len(tx)), big] += written - cents.sum(axis=1)
    # an endorsement back to the term's first day (the term re-rated from its start once a loss before it began was
    # known): the term's rows from its first day as rated by then, less what the term's earlier transactions on that
    # day wrote on each group
    first = P.day(tm.effective_date.reindex(term))
    on_first = np.isin(kind, ["New Business", "Renewal", "Endorsement"]) & (d == first)
    back = np.flatnonzero((kind == "Endorsement") & (d == first))
    begin = rows[rows.a.to_numpy() == rows.s0.to_numpy()]
    begin = begin[begin.term.isin(term[back])]
    pos = np.arange(len(tx))
    for i in back[np.lexsort((back, booked[back]))]:
        mine = begin[(begin.term.to_numpy() == term[i]) & (begin.rated.to_numpy() <= booked[i])]
        before = np.flatnonzero(on_first & (term == term[i]) & ((booked < booked[i]) | ((booked == booked[i]) & (pos < i))))
        leg = np.round(prem[mine.row.to_numpy()].sum(axis=0) * 100).astype(np.int64) - cents[before].sum(axis=0)
        if len(mine) == 0 or abs(int(leg.sum()) - round(want[i] * 100)) > 5:
            continue
        off = leg.sum() - written[i]                                    # (what was waived)
        leg = leg - np.round(off * np.abs(leg) / max(np.abs(leg).sum(), 1)).astype(np.int64)
        leg[np.argmax(np.abs(leg))] += written[i] - leg.sum()
        cents[i], reproduced[i] = leg, True
    return cents, reproduced


def earned_premium(P: Periods, T: dict) -> np.ndarray:
    """earned[company, group, m]: the premium, in cents, that the company earned on the coverage group in month m of
    the extract as its books stood: the transactions booked in the month less the change in what was left to earn
    of everything booked by its end. Summed over the groups it is the general ledger's earned premium."""
    tx = T["premium_transaction"]
    eff = P.day(tx.effective_date)
    booked = accounting_day(eff, P.day(tx.processed_date))
    exp = P.day(T["policy_term"].set_index("policy_term_id").expiration_date.reindex(tx.policy_term_id))
    tc, tm = company_index(T, tx.policy_term_id), P.month_of(booked)
    wp = _cents(tx.written_premium)
    legs = coverage_legs(P, T, booked)
    part = [legs[:, g] for g in range(len(GROUPS))]                   # (they add up to the written premium, to the cent)
    nc = len(companies(T))

    def unearned_at(d: int) -> np.ndarray:
        """[company, group]: what is left to earn at the end of day d of everything booked by then."""
        split = [unearned(a, eff, exp, booked, d) for a in part[:-1]]
        split.append(unearned(wp, eff, exp, booked, d) - sum(split))  # so that the groups add up to the ledger's figure
        return np.stack([np.bincount(tc, s, nc).astype(np.int64) for s in split], axis=1)

    earned = np.zeros((nc, len(GROUPS), P.n_months), dtype=np.int64)
    before = unearned_at(-1)
    for m in range(P.n_months):
        left, here = unearned_at(int(P.month_end[m])), tm == m
        written = np.stack([np.bincount(tc[here], a[here], nc).astype(np.int64) for a in part], axis=1)
        earned[:, :, m] = written - (left - before)
        before = left
    return earned


def reported_incurred(P: Periods, T: dict) -> np.ndarray:
    """known[company, group, accident month, month]: the loss paid and the case loss reserve held, in cents, by the
    end of each month on the group's features, for accidents of each month of the extract. A deductible reimbursement
    is left out: it is the insured's deductible, passed on from a subrogation recovery that is itself left out (losses
    here are before salvage and subrogation), never the company's loss and never reserved."""
    clm, feat = T["claim"], T["claim_feature"]
    n = P.n_months
    group_of = {code: g for g, name in enumerate(GROUPS) for code in COVERAGE_GROUPS[name][0]}
    f = pd.DataFrame({"g": feat.coverage_code.map(group_of).to_numpy(), "claim_id": feat.claim_id.to_numpy()},
                     index=feat.claim_feature_id.to_numpy())
    c = pd.DataFrame({"c": company_index(T, clm.policy_term_id), "loss": P.day(clm.loss_date)}, index=clm.claim_id.to_numpy())
    flow = np.zeros((len(companies(T)), len(GROUPS), n, n), dtype=np.int64)
    pay, res = T["claim_payment"], T["claim_reserve_transaction"]
    loss = (pay.payment_type == "Loss") & (pay.transaction_type != DEDUCTIBLE_REIMBURSEMENT)
    for rows, dates, cents in ((pay[loss], "payment_date", "amount"),
                               (res[res.reserve_type == "Loss"], "transaction_date", "change_amount")):
        g = f.g.reindex(rows.claim_feature_id).to_numpy()
        on = c.reindex(f.claim_id.reindex(rows.claim_feature_id).to_numpy())
        keep = on.loss.to_numpy() >= 0                                  # accidents before the extract are left out
        am, when = P.month_of(on.loss.to_numpy()[keep]), P.month_of(P.day(rows[dates]))[keep]
        np.add.at(flow, (on.c.to_numpy()[keep], g[keep], am, np.clip(when, am, n - 1)), _cents(rows[cents])[keep])
    return np.cumsum(flow, axis=3)


def estimate(P: Periods, earned: np.ndarray, known: np.ndarray, m: int) -> list[tuple]:
    """The estimates at the end of month m, from earned premium and reported losses as they stood then: rows of
    (company index, group, accident year, earned premium in cents, reported incurred in cents, a priori loss ratio,
    percent reported, IBNR in cents)."""
    months = np.arange(m + 1)
    age = (m - months) + P.elapsed(m)                                   # months since each accident month began
    years = P.year_of(months)
    weight = experience_weights(years, m)
    out = []
    for g, name in enumerate(GROUPS):
        reported = percent_reported(name, age)
        for c in range(earned.shape[0]):
            ep, seen = earned[c, g, months], known[c, g, months, m]
            rows = []
            for y in np.unique(years):
                of = years == y
                premium = int(ep[of].sum())
                pct = round(float(np.clip((ep[of] * reported[of]).sum() / premium, 0.0, 1.0)), 4) if premium > 0 else 1.0
                rows.append((int(y), premium, int(seen[of].sum()), pct))
            out += [(c, name, y, premium, incurred, prior, pct, int(round(premium * prior * (1 - pct))))
                    for prior in [a_priori(name, [r for r in rows if weight.get(r[0], 0.0) > 0], weight)]
                    for y, premium, incurred, pct in rows]
    return out


def experience_weights(years: np.ndarray, m: int) -> dict:
    """{accident year: weight} of the rows behind the a priori loss ratio at the end of month m, where years is the
    calendar year of each month of the extract up to m: the share of each year's months to date that are among the
    latest EXPERIENCE_MONTHS. With a window of 36 months and an extract that begins in January, 1 for the current year
    and the two before it and (12 - the month end's month) / 12 for the year before those."""
    inside = np.arange(len(years)) > m - EXPERIENCE_MONTHS
    return {int(y): float(inside[years == y].mean()) for y in np.unique(years)}


def a_priori(group: str, rows: list[tuple], weight: dict | None = None) -> float:
    """The a priori loss ratio from the experience rows (accident year, earned premium in cents, reported incurred in
    cents, percent reported) of one company and coverage group at one month end, each weighted by the share of its
    accident year in the window (weight: {accident year: weight}; all of every row without one)."""
    w = [1.0 if weight is None else weight.get(int(r[0]), 0.0) for r in rows]
    losses = sum(f * r[2] for f, r in zip(w, rows)) / 100
    used = sum(f * r[1] / 100 * r[3] for f, r in zip(w, rows))
    K = CREDIBILITY_PREMIUM[group]
    return round((losses + K * PLAN_LOSS_RATIO[group]) / (used + K), 4) if used + K > 0 else PLAN_LOSS_RATIO[group]


def build(cfg: C.Config, cal, T: dict) -> dict:
    """Returns {"ibnr_estimate"} from the published tables T."""
    P = Periods(cal)
    earned, known, ids = earned_premium(P, T), reported_incurred(P, T), companies(T)
    rows = []
    for m in range(P.n_months):
        rows += [(P.label(m)[0], P.date(P.month_end[m])[0], ids[c], group, year, premium / 100, incurred / 100, prior, pct, ibnr / 100)
                 for c, group, year, premium, incurred, prior, pct, ibnr in
                 sorted(estimate(P, earned, known, m), key=lambda r: (r[0], GROUPS.index(r[1]), r[2]))]
    out = pd.DataFrame(rows, columns=["accounting_period", "evaluation_date", "company_id", "coverage_group", "accident_year",
                                      "earned_premium", "reported_incurred", "a_priori_loss_ratio", "percent_reported",
                                      "ibnr_estimate"])
    out.insert(0, "ibnr_estimate_id", np.arange(1, len(out) + 1))
    return {"ibnr_estimate": out}
