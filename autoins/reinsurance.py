"""Reinsurance: a small program for the three companies, and what it cedes month by month.

Three tables, built from the published tables alone (and, for every month, only from their rows dated by its
end), so a reader can rebuild each figure:

* reinsurance_treaty: one row for each treaty and year, with its terms. Two treaties, both renewed each
  1 January and both covering losses that occur in the treaty year:

  - a quota share on the non-standard company: the reinsurer takes QUOTA_SHARE_CESSION of its earned premium
    and of every payment and recovery on its claims (but not of a stale cheque's void, reissue or remittance as
    unclaimed property: HOUSEKEEPING), and pays a ceding commission on the premium. Its business is what that
    company wrote: premium and claims follow the company of each policy term (policy_term.company_id), so a policy
    moved to another company at a renewal cedes its earlier terms' claims as they were written;
  - a property catastrophe excess of loss for the three companies together: for each catastrophe event
    (`claim.catastrophe_id`) the reinsurer pays the group's losses above the retention, up to the limit, for a
    flat annual premium. The retention and limit are set each year from the premium in force when the treaty
    incepts (round figures, as treaties are written), so they grow with the book and only its largest storms
    reach the layer. The quota share comes first: the non-standard company's losses count toward an event
    net of what it cedes. The companies share the treaty's premium by what it protects: their physical damage
    premium in force when it incepts (every catastrophe loss here is storm damage to cars), the non-standard
    company's net of its quota share (CAT_EXPOSED_GROUP).

* reinsurance_cession: the account of each month, company and treaty: premium ceded, ceding commission, the
  reinsurer's share of the reserves outstanding at the month end (case reserves, and for the quota share the
  bulk reserve of ibnr_estimate), and the day the month's balance (premium less commission less the recoveries
  on paid losses) was settled: the middle of the next month.

* reinsurance_recovery: losses ceded as they are paid: one row for each claim payment the quota share shares
  in, and one for each month, company and event in which the catastrophe treaty's recovery moves.

The program is taken to begin on the day the extract does (ASSUMED), so the books open with no reinsurance
balances and accidents before that day are not ceded. All terms are ASSUMED: typical of a small regional
writer's program, not any company's. What is left out: reinstatement premiums, sliding-scale or profit
commissions, an unearned premium portfolio (the quota share's premium is ceded as it is earned), the
reinsurers themselves and their credit.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from . import config as C
from . import reserving
from .ledger import _cents, accounting_day, allocate, unearned
from .reserving import Periods

# ---- the quota share (ASSUMED terms). Non-standard auto is the group's thinnest and most volatile book, the kind a
# small company shares with a reinsurer to support its surplus.
QUOTA_SHARE_TIER = "Non-Standard"   # the underwriting company that cedes
QUOTA_SHARE_CESSION = 0.25          # the reinsurer's share of premium and of losses
QUOTA_SHARE_COMMISSION = 0.25       # ceding commission, on ceded premium: about the ceding company's own expenses
                                    # (commission near 7%, general expenses 13%, premium tax 0.5%) plus a margin
# ---- the catastrophe excess of loss (ASSUMED terms), as shares of the subject premium: the three companies'
# annual premium in force when the treaty incepts. A retention near 2.5% of premium is about 5% of surplus for a
# company writing two dollars of premium per dollar of surplus; with it only the two largest storms of the default
# book (hail of $1.2 million in April 2023 and $1.8 million in July 2026) reach the layer.
CAT_RETENTION_SHARE = 0.025
CAT_LIMIT_SHARE = 0.10              # the layer above the retention: four times the retention
CAT_RATE_ON_LINE = 0.10             # annual premium as a share of the limit
CAT_EXPOSED_GROUP = "Physical Damage"   # the premium the treaty's cost is shared by (net of the inuring quota share)
TERM_FIGURES = 2                    # retention and limit are rounded to this many significant figures
SETTLEMENT_DAY = 15                 # a month's account is settled on this day of the next month, or the next business
                                    # day (ASSUMED: monthly accounts, as the ledger pays commissions)
# Payment rows that move a cheque, not a loss: a void and the reissue that replaces it, and the remittance of an
# uncashed cheque to the State Treasurer after its void. The loss was ceded when the cheque was first issued; these
# net to nothing and are not ceded (a check replacement or escheat is the bank reconciliation's, not a loss).
HOUSEKEEPING = ["Void", "Reissue", "Unclaimed Property Remittance"]


def share(cents, rate: float) -> np.ndarray:
    """`rate` of each amount in cents, to the nearest cent (halves away from zero, as a spreadsheet rounds)."""
    x = np.asarray(cents, dtype=float) * rate
    return (np.sign(x) * np.floor(np.abs(x) + 0.5)).astype(np.int64)


def round_figure(x: float, figures: int = TERM_FIGURES) -> float:
    """x to a number of significant figures: a treaty's retention is $780,000, not $780,412.37."""
    if x <= 0:
        return 0.0
    unit = 10.0 ** (int(np.floor(np.log10(x))) - figures + 1)
    return float(np.round(x / unit) * unit)


def layer(loss, retention: int, limit: int) -> np.ndarray:
    """What an excess-of-loss layer pays on a loss: the part above the retention, up to the limit."""
    return np.clip(np.asarray(loss) - retention, 0, limit)


def earned_by_month(P: Periods, T: dict) -> np.ndarray:
    """[company, month]: each company's earned premium in cents as the general ledger books it."""
    tx = T["premium_transaction"]
    eff = P.day(tx.effective_date)
    booked = accounting_day(eff, P.day(tx.processed_date))
    exp = P.day(T["policy_term"].set_index("policy_term_id").expiration_date.reindex(tx.policy_term_id))
    tc, tm, wp = reserving.company_index(T, tx.policy_term_id), P.month_of(booked), _cents(tx.written_premium)
    nc = len(reserving.companies(T))
    left = np.stack([np.bincount(tc, unearned(wp, eff, exp, booked, int(d)), nc) for d in np.r_[-1, P.month_end]], axis=1)
    keep = (tm >= 0) & (tm < P.n_months)
    written = np.zeros((nc, P.n_months))
    np.add.at(written, (tc[keep], tm[keep]), wp[keep])
    return (written - np.diff(left, axis=1)).astype(np.int64)


def cancelled_by(tx: pd.DataFrame, booked: np.ndarray, d: int) -> np.ndarray:
    """Which rows of the premium transactions `tx` belong to a term that stood cancelled at the end of day `d` as the
    books then stood: its latest cancellation booked by then is not followed by a reinstatement booked by then (a
    term cancelled for non-payment and reinstated is in force again from the reinstatement, with no lapse in cover)."""
    kind, term = tx.transaction_type.to_numpy(), tx.policy_term_id.to_numpy()
    last = lambda k: pd.Series(booked[(kind == k) & (booked <= d)], index=term[(kind == k) & (booked <= d)]) \
        .groupby(level=0).max().reindex(term).fillna(-np.inf).to_numpy()
    cancel, back = last("Cancellation"), last("Reinstatement")
    return np.isfinite(cancel) & (back < cancel)


def in_force_premium(P: Periods, T: dict, days, group: str = None) -> np.ndarray:
    """[day, company]: the annual premium, in cents, of the terms in force at the end of each of `days` as the books
    stood then, at the rates then booked: each term's new business or renewal premium and every endorsement booked on
    it by then, at its full-term rate (an endorsement writes its change only for what is left of the term: its premium
    times the term's days over the days left from its effective date), annualized (12 / the policy's term months);
    the terms booked and not expired, less those then standing cancelled (cancelled_by: a reinstated term counts
    again). With `group`, only the premium on that coverage group (reserving.coverage_legs: as each transaction
    was booked)."""
    tx, pol = T["premium_transaction"], T["policy"]
    eff = P.day(tx.effective_date)
    booked = accounting_day(eff, P.day(tx.processed_date))
    terms = T["policy_term"].set_index("policy_term_id")
    exp = P.day(terms.expiration_date.reindex(tx.policy_term_id))
    s0 = P.day(terms.effective_date.reindex(tx.policy_term_id))
    kind = tx.transaction_type.to_numpy()
    months = pd.Series(pol.term_months.to_numpy(), index=pol.policy_id.to_numpy()).reindex(tx.policy_id).to_numpy()
    first, change = np.isin(kind, ["New Business", "Renewal"]), kind == "Endorsement"
    full = np.where(change, (exp - s0) / np.maximum(exp - eff, 1), 1.0)
    written = _cents(tx.written_premium) if group is None else reserving.coverage_legs(P, T, booked)[:, reserving.GROUPS.index(group)]
    annual = written * full * 12 / months
    tc, nc, term = reserving.company_index(T, tx.policy_term_id), len(reserving.companies(T)), tx.policy_term_id.to_numpy()

    def on(d: int) -> np.ndarray:
        live = first & (booked <= d) & (exp > d) & ~cancelled_by(tx, booked, d)
        return (live | (change & (booked <= d))) & np.isin(term, term[live])

    return np.stack([np.round(np.bincount(tc[m], annual[m], nc)).astype(np.int64) for m in (on(d) for d in days)])


def build(cfg: C.Config, cal, T: dict) -> dict:
    """Returns {"reinsurance_treaty", "reinsurance_cession", "reinsurance_recovery"} from the published tables T
    (the bulk reserve's table, ibnr_estimate, among them)."""
    P = Periods(cal)
    ids, n = reserving.companies(T), P.n_months
    nc = len(ids)
    uw = T["underwriting_company"]
    ceding = [int(c) for c in np.flatnonzero(np.isin(ids, uw.company_id[uw.tier == QUOTA_SHARE_TIER]))]
    year_of_month = P.year_of(np.arange(n))
    years = [int(y) for y in np.unique(year_of_month)]
    first_day = {y: max(int(P.day([f"{y}-01-01"])[0]), 0) for y in years}           # the first treaty begins with the extract
    last_day = {y: int(P.day([f"{y}-12-31"])[0]) for y in years}
    cum_end = np.r_[-1, P.month_end]                                                # the day before each month, and its end
    accounts: dict = {}                                     # (month, company, treaty) -> amounts in cents, and recovery rows

    def account(m: int, c: int, treaty: str) -> dict:
        return accounts.setdefault((int(m), int(c), treaty), dict(premium=0, commission=0, case=0, ibnr=0, recoveries=0))

    # ---- the treaties and their premium
    treaties = []
    subject = in_force_premium(P, T, [first_day[y] - 1 for y in years])
    # who bears the catastrophe treaty's cost: what it protects, each company's physical damage premium in force (every
    # catastrophe loss here is a storm's damage to cars), net of the quota share that inures to its benefit
    exposed = in_force_premium(P, T, [first_day[y] - 1 for y in years], group=CAT_EXPOSED_GROUP) \
        * np.array([1 - QUOTA_SHARE_CESSION if c in ceding else 1.0 for c in range(nc)])
    earned = earned_by_month(P, T)
    terms = {}
    for i, y in enumerate(years):
        dates = (P.date(first_day[y])[0], P.date(last_day[y])[0])
        for c in ceding:
            treaties.append((f"QS-{y}", "Quota Share", y, *dates, ids[c], 100 * QUOTA_SHARE_CESSION, 100 * QUOTA_SHARE_COMMISSION,
                             None, None, None, None))
            for m in np.flatnonzero(year_of_month == y):
                a = account(m, c, f"QS-{y}")
                a["premium"] = int(share(earned[c, m], QUOTA_SHARE_CESSION))
                a["commission"] = int(share(a["premium"], QUOTA_SHARE_COMMISSION))
        base = subject[i].sum() / 100
        retention, limit = round_figure(CAT_RETENTION_SHARE * base), round_figure(CAT_LIMIT_SHARE * base)
        span = last_day[y] - first_day[y] + 1
        whole_year = last_day[y] - int(P.day([f"{y}-01-01"])[0]) + 1
        premium = int(round(CAT_RATE_ON_LINE * limit * span / whole_year)) * 100    # whole dollars, in cents
        terms[y] = (int(round(retention * 100)), int(round(limit * 100)))
        treaties.append((f"XOL-{y}", "Catastrophe Excess of Loss", y, *dates, None, None, None, retention, limit, premium / 100, base))
        # each company bears the premium in proportion to its physical damage premium in force, net of the quota
        # share, earned evenly over the treaty year
        for c, of_company in enumerate(allocate(premium, exposed[i])):
            through = np.round(of_company * np.clip(cum_end - first_day[y] + 1, 0, span) / span).astype(np.int64)
            for m in np.flatnonzero(np.diff(through)):
                account(m, c, f"XOL-{y}")["premium"] = int(np.diff(through)[m])

    # ---- claims: who cedes them (the company of the term the loss happened in), and to which treaty year. A stale
    # cheque voided and reissued, or voided and remitted to the State Treasurer as unclaimed property, changes no
    # loss: the reinsurer shared in the payment when it was made, and the housekeeping rows are not ceded again
    clm, pay, res = T["claim"], T["claim_payment"], T["claim_reserve_transaction"]
    pay = pay.assign(housekeeping=pay.transaction_type.isin(HOUSEKEEPING).to_numpy())
    claim = pd.DataFrame({"c": reserving.company_index(T, clm.policy_term_id), "loss": P.day(clm.loss_date),
                          "event": clm.catastrophe_id.to_numpy()}, index=clm.claim_id.to_numpy())

    def rows_of(table, dates: str, cents: str) -> pd.DataFrame:
        """The table's rows on claims from accidents in the extract: company, loss year, event, month and cents."""
        on = claim.reindex(table.claim_id.to_numpy())
        out = pd.DataFrame({"c": on.c.to_numpy(), "loss": on.loss.to_numpy(), "event": on.event.to_numpy(),
                            "day": P.day(table[dates]), "cents": _cents(table[cents]), "row": np.arange(len(table))})
        out = out[out.loss >= 0].copy()
        out["m"], out["year"] = P.month_of(out.day.to_numpy()), P.year_of(P.month_of(out.loss.to_numpy()))
        out["quota"] = np.where(out.c.isin(ceding), share(out.cents, QUOTA_SHARE_CESSION), 0)
        return out

    paid, held = rows_of(pay, "payment_date", "amount"), rows_of(res, "transaction_date", "change_amount")
    paid = paid[~pay.housekeeping.to_numpy()[paid.row.to_numpy()]]

    # ---- the quota share: its part of every payment, and of the case and bulk reserves at each month end
    recoveries = []                                                                 # (day, order, treaty, company, payment row, event, cents)
    q = paid[paid.c.isin(ceding)]
    recoveries += [(d, 0, f"QS-{y}", c, r, None, v) for d, y, c, r, v in zip(q.day, q.year, q.c, q.row, q.quota)]
    for (m, c, y), k in q.groupby(["m", "c", "year"]).size().items():
        account(m, c, f"QS-{y}")["recoveries"] = int(k)
    h = held[held.c.isin(ceding)]
    for (c, y), g in h.groupby(["c", "year"]):
        balance = np.cumsum(np.bincount(g.m.to_numpy(), g.cents.to_numpy(), n).astype(np.int64))
        for m in np.flatnonzero(balance):
            account(m, c, f"QS-{y}")["case"] = int(share(balance[m], QUOTA_SHARE_CESSION))
    est = T["ibnr_estimate"]
    month_of_period = {p: m for m, p in enumerate(P.label(np.arange(n)))}
    bulk = est.assign(cents=_cents(est.ibnr_estimate)).groupby(["accounting_period", "company_id", "accident_year"]).cents.sum()
    for (period, company, y), v in bulk.items():
        c = int(np.searchsorted(ids, company))
        if c in ceding and v:
            account(month_of_period[period], c, f"QS-{y}")["ibnr"] = int(share(v, QUOTA_SHARE_CESSION))

    # ---- the catastrophe treaty: each event's losses to date, net of the quota share, through the layer
    cat = T["catastrophe"]
    for event, day in zip(cat.catastrophe_id, P.day(cat.event_date)):
        y = int(P.year_of(P.month_of(day)))
        if day < 0 or y not in terms:
            continue
        retention, limit = terms[y]
        to_date = lambda rows, col: np.cumsum(np.stack([
            np.bincount(g.m.to_numpy(), g[col].to_numpy(), n).astype(np.int64) if len(g) else np.zeros(n, dtype=np.int64)
            for g in (rows[(rows.event == event) & (rows.c == c)] for c in range(nc))]), axis=1)      # [company, month]
        net_paid = to_date(paid, "cents") - to_date(paid, "quota")                   # less the quota share's recoveries
        net_held = to_date(held, "cents")                                            # case reserves outstanding
        net_held[ceding] -= share(net_held[ceding], QUOTA_SHARE_CESSION)             # less the quota share's part of them
        on_paid = layer(net_paid.sum(axis=0), retention, limit)
        on_incurred = layer((net_paid + net_held).sum(axis=0), retention, limit)
        before = np.zeros(nc, dtype=np.int64)
        for m in range(n):
            recovered = allocate(int(on_paid[m]), net_paid[:, m])
            unpaid = allocate(int(max(on_incurred[m] - on_paid[m], 0)), net_held[:, m])
            for c in range(nc):
                if recovered[c] != before[c]:
                    recoveries.append((int(P.month_end[m]), 1, f"XOL-{y}", c, -1, event, int(recovered[c] - before[c])))
                    account(m, c, f"XOL-{y}")["recoveries"] += 1
                if unpaid[c]:
                    account(m, c, f"XOL-{y}")["case"] += int(unpaid[c])
            before = recovered

    # ---- the tables
    treaty = pd.DataFrame(treaties, columns=["treaty_id", "treaty_type", "treaty_year", "effective_date", "expiration_date",
                                             "company_id", "cession_pct", "ceding_commission_pct", "retention_amount",
                                             "limit_amount", "annual_premium", "subject_premium"])
    treaty["company_id"] = treaty.company_id.astype("Int64")
    order = {t: i for i, t in enumerate(treaty.treaty_id)}
    live = sorted((k for k, a in accounts.items() if any(a.values())), key=lambda k: (k[0], k[1], order[k[2]]))
    settled = {m: int(cal.next_business(P.first_of(m + 1) + SETTLEMENT_DAY - 1)) for m in range(n)}
    cession = pd.DataFrame({
        "cession_id": np.arange(1, len(live) + 1), "treaty_id": [t for _, _, t in live], "company_id": [ids[c] for _, c, _ in live],
        "accounting_period": [P.label(m)[0] for m, _, _ in live],
        "ceded_premium": [accounts[k]["premium"] / 100 for k in live],
        "ceding_commission": [accounts[k]["commission"] / 100 for k in live],
        "ceded_case_reserve": [accounts[k]["case"] / 100 for k in live],
        "ceded_ibnr": [accounts[k]["ibnr"] / 100 for k in live],
        "settlement_date": pd.array([P.date(settled[m])[0] if settled[m] <= P.V else None for m, _, _ in live], dtype="object")})
    recoveries.sort(key=lambda r: (r[0], r[1], r[4], r[5] or "", r[3]))
    payment_id = pay.payment_id.to_numpy()
    recovery = pd.DataFrame({
        "recovery_id": np.arange(1, len(recoveries) + 1), "treaty_id": [r[2] for r in recoveries],
        "company_id": [ids[r[3]] for r in recoveries], "recovery_date": P.date(np.array([r[0] for r in recoveries], dtype=np.int64)),
        "payment_id": pd.array([payment_id[r[4]] if r[4] >= 0 else None for r in recoveries], dtype="Int64"),
        "catastrophe_id": pd.array([r[5] for r in recoveries], dtype="object"),
        "recovery_amount": [r[6] / 100 for r in recoveries]})
    return {"reinsurance_treaty": treaty, "reinsurance_cession": cession, "reinsurance_recovery": recovery}
