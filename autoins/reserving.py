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
  without adjustment expenses.
* Percent reported comes from PERCENT_REPORTED, by the accident month's age: the development pattern the company
  is taken to have had from its years before the extract. An accident year's figure is the premium-weighted
  average of its months'.
* The a priori loss ratio is one figure for a company, coverage group and month end: the reported losses of
  the latest EXPERIENCE_YEARS accident years divided by the premium of those years that has been "used up"
  (earned premium x percent reported), credibility-weighted with the plan loss ratio by CREDIBILITY_PREMIUM:

      (sum of reported incurred + K x plan) / (sum of earned premium x percent reported + K)

  A reader can recompute it, and each estimate, from the rows of the month end.

The reserve is for accidents from the day the extract begins. The books open without one (ASSUMED): for the
months before it the data holds only the claims then still open or reported later, too little to estimate from,
and those claims stay at their case reserves. In the default book that costs little: what was paid on them
later, late reports included, is within 4% of the case reserves held on the opening day.

What is left out (a simple method, on purpose): no separate provision for a storm's late reports (catastrophe
claims are in the experience like any others), none for unpaid adjustment expenses, no anticipated salvage or
subrogation, no discounting.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from . import config as C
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
EXPERIENCE_YEARS = 3                # accident years behind the a priori loss ratio: the current one and two before (ASSUMED)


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
    proportions of the coverage premiums on its term's exposure rows rated by the day it was booked."""
    tx, ex = T["premium_transaction"], T["exposure"]
    rows = pd.DataFrame({"policy_term_id": ex.policy_term_id.to_numpy(), "rated": P.day(ex.rating_date)})
    for g, (_, cols) in COVERAGE_GROUPS.items():
        rows[g] = ex[[c for c in cols if c in ex.columns]].sum(axis=1).to_numpy()      # (a coverage the book does not sell has no column)
    pairs = pd.DataFrame({"policy_term_id": tx.policy_term_id.to_numpy(), "i": np.arange(len(tx)), "booked": booked}) \
        .merge(rows, on="policy_term_id")
    pairs = pairs[pairs.rated <= pairs.booked]
    known = pairs.groupby("i")[GROUPS].sum().reindex(np.arange(len(tx))).fillna(0.0).to_numpy()
    total = known.sum(axis=1, keepdims=True)
    return np.where(total > 0, known / np.where(total > 0, total, 1.0), np.array([DEFAULT_SHARE[g] for g in GROUPS]))


def coverage_legs(P: Periods, T: dict, booked: np.ndarray) -> np.ndarray:
    """[transaction, group]: each premium transaction's written premium, in cents, split between the coverage groups as
    it was booked: what the transaction wrote or returned on each group's premium of the exposure rows it changed.
    A new business or renewal writes the rows that begin with the term; an endorsement writes the rows starting on its
    effective day and returns those ending on it, each for the rest of the term (pro rata, as tables._transactions
    books it); a cancellation returns the rows ending on its day that no endorsement of the same day returned; one for
    non-payment that is reinstated returns, and the reinstatement puts back, the rows in force on its day. What was
    waived (premium_transaction.waived_premium) comes off the groups in proportion to their size, so a change that
    moves premium between groups keeps its legs even when it writes nothing in all. The legs add up to the written
    premium to the cent. A transaction the rows do not reproduce (a renewal issued with a car later found written off
    before it began, and the adjustment back to its start) is split as coverage_shares splits it."""
    tx, ex, tm = T["premium_transaction"], T["exposure"], T["policy_term"].set_index("policy_term_id")
    nG = len(GROUPS)
    prem = np.column_stack([ex[[c for c in cols if c in ex.columns]].sum(axis=1).to_numpy(dtype=float)
                            for _, cols in COVERAGE_GROUPS.values()])
    rt = ex.policy_term_id.to_numpy()
    a, x = P.day(ex.coverage_start_date), P.day(ex.coverage_end_date)
    s0, e = P.day(tm.effective_date.reindex(rt)), P.day(tm.expiration_date.reindex(rt))
    span = np.maximum(e - s0, 1)

    def by_day(day, frac, keep):
        g = pd.DataFrame(prem[keep] * frac[keep, None], columns=GROUPS).assign(term=rt[keep], day=day[keep])
        return g.groupby(["term", "day"])[GROUPS].sum()

    begins = by_day(a, np.ones(len(ex)), a == s0)                       # written in full with the term
    starting = by_day(a, (e - a) / span, a > s0)                         # an endorsement's new rows, for the rest of the term
    ending = by_day(x, (e - x) / span, x < e)                            # rows ended before the term's end
    kind, term = tx.transaction_type.to_numpy(), tx.policy_term_id.to_numpy()
    d = P.day(tx.effective_date)
    key = pd.MultiIndex.from_arrays([term, d])
    look = lambda frame: frame.reindex(key).fillna(0.0).to_numpy()
    endorsed_day = pd.Index(list(zip(term[kind == "Endorsement"], d[kind == "Endorsement"])))
    reinstated = pd.Index(list(zip(term[kind == "Reinstatement"], d[kind == "Reinstatement"])))
    pair = pd.Index(list(zip(term, d)))
    lapse = (kind == "Cancellation") & pair.isin(reinstated)
    legs = np.zeros((len(tx), nG))
    first = np.isin(kind, ["New Business", "Renewal"])
    legs[first] = look(begins)[first]
    m = kind == "Endorsement"
    legs[m] = (look(starting) - look(ending))[m]
    m = (kind == "Cancellation") & ~lapse & ~pair.isin(endorsed_day)
    legs[m] = -look(ending)[m]
    # a lapse and its reinstatement: the rows in force on the day, for the rest of the term
    gap = np.flatnonzero(lapse | (kind == "Reinstatement"))
    if len(gap):
        sign = np.where(kind[gap] == "Cancellation", -1.0, 1.0)
        m_ = pd.DataFrame({"i": gap, "term": term[gap], "d": d[gap], "sign": sign}).merge(
            pd.DataFrame({"term": rt, "row": np.arange(len(ex))}), on="term")
        r_ = m_.row.to_numpy()
        on = (a[r_] <= m_.d.to_numpy()) & (x[r_] > m_.d.to_numpy())
        f_ = np.where(on, (e[r_] - m_.d.to_numpy()) / span[r_] * m_.sign.to_numpy(), 0.0)
        np.add.at(legs, m_.i.to_numpy(), prem[r_] * f_[:, None])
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
    return cents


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
    end of each month on the group's features, for accidents of each month of the extract."""
    clm, feat = T["claim"], T["claim_feature"]
    n = P.n_months
    group_of = {code: g for g, name in enumerate(GROUPS) for code in COVERAGE_GROUPS[name][0]}
    f = pd.DataFrame({"g": feat.coverage_code.map(group_of).to_numpy(), "claim_id": feat.claim_id.to_numpy()},
                     index=feat.claim_feature_id.to_numpy())
    c = pd.DataFrame({"c": company_index(T, clm.policy_term_id), "loss": P.day(clm.loss_date)}, index=clm.claim_id.to_numpy())
    flow = np.zeros((len(companies(T)), len(GROUPS), n, n), dtype=np.int64)
    pay, res = T["claim_payment"], T["claim_reserve_transaction"]
    for rows, dates, cents in ((pay[pay.payment_type == "Loss"], "payment_date", "amount"),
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
    experience = range(int(years[-1]) - EXPERIENCE_YEARS + 1, int(years[-1]) + 1)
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
                    for prior in [a_priori(name, [r for r in rows if r[0] in experience])]
                    for y, premium, incurred, pct in rows]
    return out


def a_priori(group: str, rows: list[tuple]) -> float:
    """The a priori loss ratio from the experience rows (accident year, earned premium in cents, reported incurred in
    cents, percent reported) of one company and coverage group at one month end."""
    losses = sum(r[2] for r in rows) / 100
    used = sum(r[1] / 100 * r[3] for r in rows)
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
