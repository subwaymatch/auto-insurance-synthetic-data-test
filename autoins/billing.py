"""Billing: what each policyholder was billed and what they paid.

The premium ledger (tables._transactions) says what was written; this module turns it into the bills a
billing system sends and the cash it receives:

* A term on the paid-in-full plan gets one bill. A term on a monthly plan gets one instalment a month (six or
  twelve), the first due with the term's first bill and the rest on the anniversary day of each following month,
  each issued about three weeks ahead but never before the one before it has fallen due. Instalments after the first
  carry an instalment fee. A new policy's first bill goes out with the quote and is due on its effective date (paid
  when the policy is bound); a renewal's goes out on the renewal date, when the renewal is written
  (tables._transactions), and is due RENEWAL_DUE_DAYS later, or that day on the bank-draft plan: nothing of a renewal
  is billed before the customer has taken it up.
* A mid-term change (an endorsement) is spread over the instalments not yet issued; with none left (or on the
  paid-in-full plan) an additional premium is billed on its own and a return premium is refunded.
* Customers pay by automatic bank draft (the EFT plan), card, online bank payment, cheque or through their
  agent. Most pay on time. Some pay late, more often the less settled households (the hidden stability of
  population.py), and pay a late fee; a few bank drafts are returned unpaid and collected again with a fee.
* A household cancelled for non-payment that is reinstated (config.REINSTATEMENT) pays, on the day of the
  reinstatement, the instalment it missed and every bill that fell due since, with a late fee and a reinstatement
  fee; no bill is issued and no notice sent while the policy stands cancelled.
* A cancellation for non-payment is the instalment that was never paid (simulate._missed_installment). A bill
  gets a past-due notice and then a notice of cancellation; a bank draft is attempted and returned, and its
  returned-payment notice and notice of cancellation go out the day it comes back (as for every returned draft:
  whether the draft taken again will clear is not known that day). Either way the notice of cancellation is mailed at
  least ten days before cover ends, as Illinois requires. When any cancellation is processed, bills still unpaid are
  cancelled and the account is settled against the premium earned: a balance still owed is billed (and, after a
  non-payment cancellation, mostly never collected and written off), and money paid ahead is refunded. After a
  non-payment cancellation the account is settled only once the household can no longer be reinstated.

For every finished term, the premium on its bills (less cancelled ones) minus the premium refunded equals its
written, endorsement and return premium in the ledger. Nothing dated after the valuation date is shown: a bill
not yet issued, a payment not yet received.

All rates and amounts are ASSUMED (typical of personal auto billing plans).
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from . import config as C
from .refdata import keyed

ISSUE_LEAD_DAYS = 20                       # an instalment is billed this many days before it falls due
# ASSUMED (no market source): a renewal's first bill (paid in full, or the first monthly instalment) is issued on the
# renewal date, when the renewal is written, and due this many days later: time to pay by post. On the bank-draft plan
# the first instalment is drafted on the renewal date itself (the next business day), as every later one is drafted on
# its due date: an automatic payment has no post to wait for. Either way one bill is out at a time: an instalment is
# billed ISSUE_LEAD_DAYS before it falls due but never before the one before it has fallen due (_issue_days)
RENEWAL_DUE_DAYS = 10
MIN_INSTALLMENT = 2_500                    # cents: a balance that would split into smaller instalments is billed at once
INSTALLMENT_FEE = {0: 0, 1: 200, 2: 500}   # cents per instalment after the first, by plan (paid in full, EFT, bill)
LATE_FEE, RETURNED_PAYMENT_FEE = 1_000, 2_500      # cents
REINSTATEMENT_FEE = int(round(C.REINSTATEMENT["fee"] * 100))   # cents, on the missed bill of a reinstated term
LATE_FEE_AFTER_DAYS = 5
LATE_P = dict(base=0.13, stability=-0.60, low=0.02, high=0.60)          # a billed instalment paid after its due date
RETURNED_P = dict(base=0.012, stability=-0.70, low=0.002, high=0.08)    # a bank draft returned unpaid
MAX_DAYS_LATE = 16                         # a customer who is going to pay does so before cover would end
LATE_MEAN_DAYS = 5.0                       # ASSUMED: a late payment's days late beyond the first, exponential (mean)
METHODS = ["Credit Card", "Online Bank Payment", "Check", "Agency"]
METHOD_P = {"agent": [0.42, 0.28, 0.20, 0.10], "direct": [0.55, 0.33, 0.12, 0.0]}
FINAL_BALANCE_DUE_DAYS = 15
COLLECT_P = {"Non-Payment": 0.30, "other": 0.88}   # a balance billed after cancellation that is paid
WRITE_OFF_DAYS = 120
NO_DAY = -10 ** 9                          # "no such day": day numbers before the start are real days, so -1 will not do
NOTICE_DAYS = dict(past_due=4, cancellation=7)     # days after a missed due date (a notice of cancellation
                                                   # reaches the customer at least 10 days before cover would end)


def _cents(x) -> np.ndarray:
    return np.round(np.asarray(x, dtype=float) * 100).astype(np.int64)


def _truncated_days(x, days: int, mean: float = LATE_MEAN_DAYS) -> np.ndarray:
    """Whole days 0 .. days-1 from exponential draws `x` (with this mean), mapped through the quantiles of the same
    exponential truncated to [0, days): the shape of the untruncated lateness kept (each day less likely than the one
    before), none beyond the cut and none piled up on its last day."""
    q = -np.expm1(-np.asarray(x, dtype=float) / mean)                 # each draw's quantile
    y = -mean * np.log1p(q * np.expm1(-days / mean))                  # the truncated distribution's value there
    return np.minimum(np.floor(y), days - 1).astype(np.int64)


def _issue_days(due: np.ndarray, j: np.ndarray, first_due: np.ndarray) -> np.ndarray:
    """The day instalment j (0 = the first) is billed, for one falling due on `due`, of a term whose first instalment
    falls due on `first_due`: ISSUE_LEAD_DAYS ahead, but after the instalment before it has fallen due, so a customer
    has one bill out at a time. (Instalments after the second are a month apart, so only the second can be held back:
    a renewal's first bill is due RENEWAL_DUE_DAYS after the renewal date, and its second a month after that date.)"""
    return np.where(j == 1, np.maximum(due - ISSUE_LEAD_DAYS, first_due + 1), due - ISSUE_LEAD_DAYS)


def _schedule(cal, pol: pd.DataFrame, terms: pd.DataFrame, tx: pd.DataFrame):
    """The bills each term is sent before anyone pays: its instalments (with endorsements spread over those not yet
    issued) and endorsement bills, none issued once a cancellation is processed. Returns (terms in term order, bills,
    refunds owed so far, net premium per term in cents, the day each term's cancellation was processed, and the few
    dollars a return premium would leave to bill or refund: term, day of the endorsement, cents; the premium ledger
    waives them, tables.build)."""
    t = terms.sort_values("term", kind="stable").reset_index(drop=True)
    assert (t.term.to_numpy() == np.arange(len(t))).all()
    nt = len(t)
    tp = t.pol.to_numpy()
    plan = t.pay_plan.to_numpy() if "pay_plan" in t else pol.pay_plan.to_numpy()[tp]      # the plan each term was on
    n_inst = np.where(plan == 0, 1, pol.term_months.to_numpy()[tp]).astype(np.int64)
    s, offer = t.s.to_numpy(), t.offer_day.to_numpy()
    # a new policy's first bill goes out when it is quoted (and is paid when it is bound), due on its first day; a
    # renewal's on the renewal date, when it is written with the premium rated last (a revised offer's, or the one
    # rated that day for the customer's own changes), due RENEWAL_DUE_DAYS later, or that day on the bank-draft plan
    rated = t.rate_day.to_numpy() if "rate_day" in t else offer
    nb = t.new_business.to_numpy().astype(bool) if "new_business" in t else np.ones(nt, dtype=bool)
    first_issue = np.where(nb, np.maximum(offer, rated), s)
    first_due = np.where(nb | (plan == C.PAY_PLANS.index("Monthly EFT")), s, s + RENEWAL_DUE_DAYS)

    amount = _cents(tx.amount)
    start = tx.kind.isin(["New Business", "Renewal"]).to_numpy()
    w0 = np.bincount(tx.term.to_numpy()[start], amount[start], nt).astype(np.int64)
    net = np.bincount(tx.term.to_numpy(), amount, nt).astype(np.int64)            # written + endorsements + returns
    can = tx[(tx.kind == "Cancellation") & ~_lapse_rows(tx)]     # (not one reversed by a reinstatement)
    pc = np.full(nt, 10 ** 9)                         # the day each term's cancellation was processed
    pc[can.term.to_numpy()] = can.processed.to_numpy()

    # ---- the instalment schedule
    base = np.cumsum(n_inst) - n_inst
    I = np.repeat(np.arange(nt), n_inst)
    j = np.arange(len(I)) - base[I]
    due = np.where(j == 0, first_due[I], cal.day_of(t.month0.to_numpy()[I] + j, pol.dom.to_numpy()[tp][I]))
    issue = np.where(j == 0, first_issue[I], _issue_days(due, j, first_due[I]))
    lapse, back = _lapse(t)
    issue = np.where((issue >= lapse[I]) & (issue < back[I]), back[I], issue)     # none while the policy stands cancelled
    prem = w0[I] // n_inst[I]
    prem[base + n_inst - 1] += w0 - (w0 // n_inst) * n_inst                       # the last instalment takes the cents

    # ---- endorsements, in the order processed: each re-spreads the balance still to bill evenly over the instalments
    # not yet issued (the last takes the cents). A return larger than that balance leaves nothing more to bill and is
    # refunded at once; a balance too small to split goes on the next bill alone
    en = tx[tx.kind == "Endorsement"]
    order = np.lexsort((en.processed.to_numpy(), en.term.to_numpy()))
    et, ep = en.term.to_numpy()[order], en.processed.to_numpy()[order]
    ed = en.day.to_numpy()[order]        # the day each took effect: with its term, what identifies it (tables._transactions)
    ea = amount[(tx.kind == "Endorsement").to_numpy()][order]
    crumbs = np.zeros(len(et), dtype=np.int64)       # a balance under the waiver amount an endorsement would leave
    waive = int(round(C.PREMIUM_WAIVER_UNDER * 100))
    k = np.arange(1, 12)
    later_due = cal.day_of(t.month0.to_numpy()[et][:, None] + k[None, :], pol.dom.to_numpy()[tp][et][:, None])
    later_issue = _issue_days(later_due, k[None, :], first_due[et][:, None])
    j0 = 1 + ((later_issue <= ep[:, None]) & (k[None, :] < n_inst[et][:, None])).sum(axis=1)
    left = np.maximum(n_inst[et] - j0, 0)
    spread = left > 0
    rank = np.arange(len(et)) - np.searchsorted(et, et)
    back = np.zeros(len(et), dtype=np.int64)                          # the part of a return refunded on its own
    for r in range(int(rank.max()) + 1 if len(et) else 0):
        e_ = np.flatnonzero((rank == r) & spread)
        L, first = left[e_], base[et[e_]] + j0[e_]
        row = np.repeat(np.arange(len(e_)), L)
        idx = np.repeat(first, L) + np.arange(L.sum()) - np.repeat(np.cumsum(L) - L, L)
        bal = np.rint(np.bincount(row, prem[idx], len(e_))).astype(np.int64) + ea[e_]
        crumbs[e_] = np.where((bal != 0) & (np.abs(bal) < waive), bal, 0)
        back[e_] = np.minimum(bal, 0)
        bal = np.maximum(bal, 0)
        per = bal // L
        lump = per < MIN_INSTALLMENT
        last = idx == np.repeat(first + L - 1, L)
        prem[idx] = np.where(lump[row], np.where(idx == first[row], bal[row], 0),
                             np.where(last, bal[row] - per[row] * (L[row] - 1), per[row]))
    extra = pd.DataFrame(dict(term=et[~spread], day=ep[~spread], cents=ea[~spread], src=ed[~spread]))    # billed or refunded on their own
    extra = pd.concat([extra, pd.DataFrame(dict(term=et[back < 0], day=ep[back < 0], cents=back[back < 0], src=ed[back < 0]))],
                      ignore_index=True)
    extra = extra[extra.day.to_numpy() < pc[extra.term.to_numpy()]]       # after a cancellation, the settlement covers it
    assert (prem >= 0).all()
    neg = extra.cents < 0
    refunds = [pd.DataFrame(dict(term=extra.term[neg], day=extra.day[neg], cents=-extra.cents[neg], src=extra.src[neg], settle=False))]

    # `src`: with the term and instalment, what identifies a bill (build draws its payment by it): 0 for an
    # instalment, the day the endorsement took effect for an endorsement's own bill
    inv = pd.DataFrame(dict(term=I, inst=j + 1, kind=np.where(n_inst[I] == 1, "Paid in Full", np.where(j == 0, "Down Payment", "Installment")),
                            issue=issue, due=due, prem=prem, fee=np.where(j > 0, np.vectorize(INSTALLMENT_FEE.get)(plan[I]), 0), src=0))
    bill = extra[extra.cents > 0]
    inv = pd.concat([inv, pd.DataFrame(dict(term=bill.term, inst=0, kind="Endorsement", issue=bill.day,
                                            due=bill.day + ISSUE_LEAD_DAYS, prem=bill.cents, fee=0, src=bill.src))], ignore_index=True)
    inv = inv[(inv.prem > 0) & (inv.issue < pc[inv.term.to_numpy()])].reset_index(drop=True)     # never issued once cancelled
    left = crumbs != 0
    return t, inv, refunds, net, pc, pd.DataFrame(dict(term=et[left], day=en.day.to_numpy()[order][left], cents=crumbs[left]))


def reinstatement_window_closes(cal, cancel_day) -> np.ndarray:
    """The last day a household cancelled for non-payment on `cancel_day` can pay its way back (simulate.run posts a
    reinstatement's payment on a business day at most config.REINSTATEMENT['window_days'] after the cancellation)."""
    d = np.asarray(cancel_day, dtype=np.int64)
    return np.where(d < 10 ** 9, cal.next_business(np.minimum(d, 10 ** 8) + C.REINSTATEMENT["window_days"]), d)


def _lapse_rows(tx: pd.DataFrame) -> np.ndarray:
    """The ledger rows of a cancellation for non-payment that was reversed and of its reinstatement (tables._transactions)."""
    return tx.lapse.to_numpy().astype(bool) if "lapse" in tx else np.zeros(len(tx), dtype=bool)


def _lapse(t: pd.DataFrame):
    """For each term, the days from which and until which it stood cancelled for non-payment before being reinstated
    (simulate.run: lapse_day, reinstate_day), or a day that never comes."""
    if "lapse_day" not in t:
        return np.full(len(t), 10 ** 9), np.full(len(t), 10 ** 9)
    on = t.lapse_day.to_numpy() >= 0
    return np.where(on, t.lapse_day.to_numpy(), 10 ** 9), np.where(on, t.reinstate_day.to_numpy(), 10 ** 9)


def _covered(ref: pd.DataFrame, it, final, prem) -> pd.DataFrame:
    """Refunds (term, day, cents) moved, where needed, to the day the premium received covers them as well as the
    refunds before them (changes booked out of order, a return before the addition it offsets, can return more
    than has yet been paid). One that is never covered is left to the cancellation that settles the term."""
    paid = pd.DataFrame(dict(term=it, day=final, cents=prem))
    paid = paid[paid.day < 10 ** 9].sort_values(["term", "day"], kind="stable")
    by_term = {t_: (g.day.to_numpy(), np.cumsum(g.cents.to_numpy())) for t_, g in paid.groupby("term")}
    ref = ref.sort_values(["term", "day"], kind="stable").reset_index(drop=True)
    day, keep = ref.day.to_numpy().copy(), np.ones(len(ref), dtype=bool)
    for t_, rows in ref.groupby("term").indices.items():
        pdays, cum = by_term.get(t_, (np.zeros(0, dtype=np.int64), np.zeros(0, dtype=np.int64)))
        owed, last = 0, NO_DAY
        for r in rows:
            owed += int(ref.cents.iat[r])
            k = np.searchsorted(cum, owed)              # the first payment that brings the cash received up to it
            if k >= len(cum):
                keep[r] = False
                owed -= int(ref.cents.iat[r])
                continue
            day[r] = last = max(day[r], int(pdays[k]), last)
    return ref.assign(day=day)[keep].reset_index(drop=True)


def without_a_bill_to_miss(cal, pol: pd.DataFrame, terms: pd.DataFrame, tx: pd.DataFrame) -> np.ndarray:
    """Terms cancelled for non-payment whose designated unpaid instalment (simulate._missed_installment) has nothing
    to pay: a return premium processed before it was issued (a car written off and not yet replaced, say) left
    nothing on it, so no bill was sent. The simulation chooses that instalment before the term's changes happen.
    `tx` is the ledger before the waiver rule is applied: an instalment of a few dollars there is the balance a
    return premium left, which the rule then waives (_schedule's crumbs), so it is no bill either."""
    t, inv, _, _, _, _ = _schedule(cal, pol, terms, tx)
    miss = t.missed_installment.to_numpy()
    cand = t.term.to_numpy()[((t.cancel_reason.to_numpy() == "Non-Payment") | (_lapse(t)[0] < 10 ** 9)) & (miss >= 0)]
    regular = inv[inv.kind.isin(["Installment", "Down Payment"]) & (inv.prem >= int(round(C.PREMIUM_WAIVER_UNDER * 100)))]
    billed = pd.MultiIndex.from_arrays([regular.term.to_numpy(), regular.inst.to_numpy()])
    return cand[~pd.MultiIndex.from_arrays([cand, miss[cand] + 1]).isin(billed)]


def build(cfg: C.Config, cal, pol: pd.DataFrame, terms: pd.DataFrame, tx: pd.DataFrame):
    """Returns (billing_invoice, billing_receipt, contacts, owed, crumbs): the two tables keyed by the simulation's
    policy and term indices (tables.build turns them into IDs), the notices billing sent (pol, day, purpose), for each
    cancelled term the balance its settlement found (cents, by term: positive still owed, negative paid ahead), and
    the balances under the waiver amount that return premiums would leave (_schedule).

    pol: policies (pay_plan, term_months, dom, channel, stab). terms: one row per term (term, pol, s, e,
    offer_day, new_business, month0, missed_installment). tx: the premium ledger before formatting (term, kind,
    day, processed, amount), already cut off at the valuation date."""
    # Every draw is keyed to what it is for (refdata.keyed): a household's way of paying to the policy, a bill's payment
    # to the bill (term, instalment, and for an endorsement's own bill the day the endorsement took effect), a
    # settlement to the term, a refund to the change or settlement it repays. So billing activity added later (an
    # endorsement, a cancellation) leaves the bills, payments, returned drafts and refunds before it as they were
    key = lambda name, *k: keyed(cfg.seed, "billing:" + name, *k)
    V = cal.valuation_day
    t, inv, refunds, net, pc, crumbs = _schedule(cal, pol, terms, tx)
    nt = len(t)
    tp = t.pol.to_numpy()
    plan = t.pay_plan.to_numpy() if "pay_plan" in t else pol.pay_plan.to_numpy()[tp]      # the plan each term was on
    stab = pol.stab.to_numpy()[tp]
    s, offer = t.s.to_numpy(), t.offer_day.to_numpy()
    reason = pd.Series(t.cancel_reason.to_numpy()).where(pc < 10 ** 9, "").to_numpy()

    # ---- how each bill is paid
    n = len(inv)
    it = inv.term.to_numpy()
    ip, idue, iissue = plan[it], inv.due.to_numpy(), inv.issue.to_numpy()
    first = inv.inst.to_numpy() == 1
    u_own = key("method", np.arange(len(pol)))
    pick = lambda p_: np.minimum(np.searchsorted(np.cumsum(p_) / np.sum(p_), u_own, side="right"), len(METHODS) - 1)
    own = np.where(pol.channel.to_numpy() == 2, pick(METHOD_P["direct"]), pick(METHOD_P["agent"]))     # each household's habit
    method = np.where((ip == 1) & ~(first & t.new_business.to_numpy()[it]), "EFT", np.array(METHODS)[own[tp[it]]])
    bill_id = (it, inv.inst.to_numpy(), inv.src.to_numpy())
    u, v = key("late", *bill_id), key("early", *bill_id)
    lp, rp = LATE_P, RETURNED_P
    p_late = np.clip(lp["base"] * np.exp(lp["stability"] * stab[it]), lp["low"], lp["high"])
    late = (u < p_late) & (method != "EFT")
    lateness = -LATE_MEAN_DAYS * np.log1p(-key("days-late", *bill_id))           # exponential
    late_days = 1 + np.minimum(np.floor(lateness), MAX_DAYS_LATE - 1).astype(np.int64)
    # a household paying in full never lets cover lapse: a late renewal payment arrives within the grace period,
    # before a notice of cancellation would go out. How late follows the same falling distribution, cut at that last
    # day (the same draw taken through the truncated distribution's quantiles), so payments thin out day by day to it
    # rather than pile up on it
    late_days = np.where(ip == 0, 1 + _truncated_days(lateness, NOTICE_DAYS["cancellation"] - 1), late_days)
    early = np.floor(v * np.minimum(np.maximum(idue - iissue, 0), 14) + 0.999).astype(np.int64).clip(0)
    paid = np.where(late, idue + late_days, idue - early)
    # a new customer pays the first bill when the policy is bound, between the quote and the effective date
    bind = first & t.new_business.to_numpy()[it]
    paid = np.where(bind, offer[it] + np.floor(v * (s[it] - offer[it] + 1)).astype(np.int64).clip(0, None), paid)
    paid = np.where(bind, np.minimum(paid, s[it]), paid)
    late &= ~bind
    eft = method == "EFT"
    paid = np.where(eft, cal.next_business(idue), np.where(method == "Check", cal.next_business(paid), paid))
    returned = eft & (key("returned", *bill_id) < np.clip(rp["base"] * np.exp(rp["stability"] * stab[it]), rp["low"], rp["high"]))
    bounce = cal._offset(paid, 2 + np.floor(3 * key("bounce", *bill_id)).astype(np.int64))      # the bank returns the draft
    redraft = cal.next_business(bounce + 3 + np.floor(5 * key("redraft", *bill_id)).astype(np.int64))
    fee2 = np.where(returned, RETURNED_PAYMENT_FEE, np.where(late & (paid - idue > LATE_FEE_AFTER_DAYS), LATE_FEE, 0))
    final = np.where(returned, redraft, paid)                                     # the day the bill is settled

    # the instalment that was never paid, and anything unpaid when a cancellation is processed
    miss = t.missed_installment.to_numpy()[it]
    # (and any endorsement bill due from then on: a household that has stopped paying pays nothing more)
    nonpay = (reason[it] == "Non-Payment") & (miss >= 0)
    is_end = inv.kind.to_numpy() == "Endorsement"
    first_miss = nonpay & ~is_end & (inv.inst.to_numpy() - 1 == miss)
    missed_due = np.full(nt, 10 ** 9)
    np.minimum.at(missed_due, it[first_miss], idue[first_miss])
    never = nonpay & ((~is_end & (inv.inst.to_numpy() - 1 >= miss)) | (is_end & (idue >= missed_due[it])))
    # A term cancelled for non-payment and reinstated: the instalment missed and every bill that fell due before the
    # reinstatement are paid that day, by the household's own method (a bank draft for the missed instalment was
    # attempted and came back), with a late or returned-payment fee and, on the missed bill, the reinstatement fee.
    # A later bill already sent is not paid before then either.
    lapse, back = _lapse(t)
    rein = (lapse[it] < 10 ** 9) & (miss >= 0)
    first_held = rein & ~is_end & (inv.inst.to_numpy() - 1 == miss)
    np.minimum.at(missed_due, it[first_held], idue[first_held])
    since = rein & ((~is_end & (inv.inst.to_numpy() - 1 >= miss)) | (is_end & (idue >= missed_due[it])))
    held = since & (idue <= back[it])
    draft = eft.copy()                                  # billed to the bank account (the notices differ: _notices)
    final = np.where(held, back[it], np.where(since, np.maximum(final, back[it]), final))
    # the bills paid on the reinstatement carry its fees; the later ones are paid, late or returned, as any others are
    fee2 = np.where(held, np.where(first_held & eft, RETURNED_PAYMENT_FEE, np.where(back[it] - idue > LATE_FEE_AFTER_DAYS, LATE_FEE, 0))
                    + np.where(first_held, REINSTATEMENT_FEE, 0), fee2)
    returned &= ~held
    method = np.where(held, np.array(METHODS)[own[tp[it]]], method)
    settled = ~(never | (final > pc[it]))
    inv["late_fee"] = np.where(settled, fee2, 0)
    inv["total"] = inv.prem + inv.fee + inv.late_fee
    inv["paid_day"] = np.where(settled, final, NO_DAY)
    inv["status"] = np.where(settled, "Paid", np.where(pc[it] < 10 ** 9, "Canceled", "Open"))
    inv["method"] = method
    # a returned draft leaves its first attempt and the bank's reversal on the account, even if the term is
    # cancelled before it is collected again. The draft for the instalment a leaving household does not pay is
    # attempted on its due date too, and comes back (the account is closed or the authorisation withdrawn)
    inv["missed"] = (never | held) & (inv.inst.to_numpy() - 1 == miss)
    inv["draft"], inv["quiet_from"], inv["quiet_to"] = draft, lapse[it], back[it]
    inv["try_day"] = np.where(((returned & ~never) | (inv.missed.to_numpy() & eft)) & (paid < pc[it]), paid, NO_DAY)
    inv["bounce_day"] = np.where(inv.try_day != NO_DAY, bounce, NO_DAY)
    inv["stop"] = pc[it]                                 # nothing is chased once the cancellation is processed
    inv["write_off"] = NO_DAY

    # a return premium refunded on its own goes out once the bills already sent by then are paid: only then is the
    # account in credit. If one of them never is (the term is cancelled first), the cancellation settles it instead
    ref0 = pd.concat(refunds, ignore_index=True).reset_index(drop=True)
    if len(ref0):
        sent = pd.DataFrame(dict(term=it, issue=iissue, final=np.where(settled, final, 10 ** 9)))
        m = ref0.reset_index().merge(sent, on="term")
        m = m[m.issue.to_numpy() <= m.day.to_numpy()]
        need = m.groupby("index").final.max().reindex(ref0.index).fillna(NO_DAY).to_numpy().astype(np.int64)
        ref0 = ref0.assign(day=np.maximum(ref0.day.to_numpy(), need))[need < 10 ** 9].reset_index(drop=True)
        ref0 = _covered(ref0, it, np.where(settled, final, 10 ** 9), inv.prem.to_numpy())
    refunds = [ref0]

    # ---- settling a cancelled account: premium kept against premium paid (less anything already refunded)
    paid_prem = np.bincount(it[settled], inv.prem.to_numpy()[settled], nt).astype(np.int64)
    refunded = np.bincount(ref0.term.to_numpy(), ref0.cents.to_numpy(), nt).astype(np.int64)
    c = np.flatnonzero(pc < 10 ** 9)
    owed = net[c] - (paid_prem[c] - refunded[c])
    bal = owed > 0
    # the account is settled once the term's last transaction is booked (a change keyed after the cancellation)
    booked = np.maximum(pc, pd.Series(tx.processed.to_numpy()).groupby(tx.term.to_numpy()).max().reindex(np.arange(nt)).fillna(0).to_numpy().astype(np.int64))
    # (and once any bank draft still in flight has come back: the balance is not known before)
    back_day = pd.Series(inv.bounce_day.to_numpy()).groupby(it).max().reindex(np.arange(nt)).fillna(NO_DAY).to_numpy().astype(np.int64)
    booked = np.maximum(booked, back_day)
    # A cancellation for non-payment can be reinstated for config.REINSTATEMENT's window (the payment posted on a
    # business day, as simulate.run draws it): until that window has closed the account is held, not settled, whether
    # or not the household will in fact come back, so a final balance (or a refund) is never a sign of who will not
    booked = np.where(reason == "Non-Payment", np.maximum(booked, reinstatement_window_closes(cal, pc)), booked)
    fb_issue = cal.next_business(booked[c] + 1)          # the next business day after
    collect = key("collect", c) < np.where(reason[c] == "Non-Payment", COLLECT_P["Non-Payment"], COLLECT_P["other"])
    fb_paid = fb_issue + 3 + np.floor(-12.0 * np.log1p(-key("final-paid", c))).astype(np.int64)
    fb_method = np.array(METHODS)[own[tp[c]]]
    fb_paid = np.where(fb_method == "Check", cal.next_business(fb_paid), fb_paid)     # as for any bill: a cheque is banked on a business day
    fb = pd.DataFrame(dict(term=c[bal], inst=0, kind="Final Balance", issue=fb_issue[bal], due=fb_issue[bal] + FINAL_BALANCE_DUE_DAYS,
                           prem=owed[bal], fee=0, src=NO_DAY, late_fee=0, total=owed[bal], paid_day=np.where(collect[bal], fb_paid[bal], NO_DAY),
                           status=np.where(collect[bal], "Paid", "Written Off"),
                           method=np.where(collect[bal], fb_method[bal], ""),
                           try_day=NO_DAY, bounce_day=NO_DAY, stop=10 ** 9, missed=False, draft=False, quiet_from=10 ** 9, quiet_to=10 ** 9,
                           write_off=np.where(collect[bal], NO_DAY, cal.next_business(fb_issue[bal] + WRITE_OFF_DAYS))))
    inv = pd.concat([inv, fb], ignore_index=True)
    back = owed < 0
    refunds.append(pd.DataFrame(dict(term=c[back], day=booked[c][back], cents=-owed[back], src=0, settle=True)))
    ref = pd.concat(refunds, ignore_index=True)
    ref_id = (ref.term.to_numpy(), ref.settle.to_numpy().astype(np.int64), ref.src.to_numpy())
    ref["day"] = cal.spread_business(ref.day.to_numpy() + 3 + np.floor(8 * key("refund-lag", *ref_id)).astype(np.int64),
                                     key("refund-day", *ref_id))

    # ---- what the extract shows: nothing after the valuation date
    inv = inv[inv.issue <= V].sort_values(["issue", "term", "inst"], kind="stable").reset_index(drop=True)
    inv["invoice"] = np.arange(len(inv))
    # other regions' bills fall between (a geometric gap, mean 4, keyed to the bill: a bill issued later does not
    # renumber the ones before it)
    gap = 1 + np.floor(np.log1p(-key("number", inv.term.to_numpy(), inv.inst.to_numpy(), inv.src.to_numpy())) / np.log1p(-1 / 4.0))
    number = 100_000 + np.cumsum(gap.astype(np.int64))
    yy = (cal.date(inv.issue.to_numpy()).astype("M8[Y]").astype(int) + 1970) % 100
    inv["number"] = [f"INV-{y:02d}-{x:09d}" for y, x in zip(yy, number)]
    ok, rt = inv[inv.status == "Paid"], inv[inv.try_day != NO_DAY]
    rec = pd.concat([
        pd.DataFrame(dict(term=ok.term, invoice=ok.invoice, day=ok.paid_day, kind="Payment", method=ok.method, cents=ok.total)),
        pd.DataFrame(dict(term=rt.term, invoice=rt.invoice, day=rt.try_day, kind="Payment", method="EFT", cents=rt.prem + rt.fee)),
        pd.DataFrame(dict(term=rt.term, invoice=rt.invoice, day=rt.bounce_day, kind="Returned Payment", method="EFT", cents=-(rt.prem + rt.fee))),
        pd.DataFrame(dict(term=ref.term, invoice=-1, day=ref.day, kind="Refund", method="Check", cents=-ref.cents))], ignore_index=True)
    rec = rec[rec.day <= V].sort_values(["day", "term", "invoice", "kind"], kind="stable").reset_index(drop=True)
    rec["receipt"] = np.arange(len(rec))
    # a draft taken by the valuation date whose return has not yet come back looks paid on that date, a bill cancelled
    # after the draft was taken included (a cancellation booked the next day, the valuation date: its refund follows)
    drafted_first = inv.try_day.to_numpy() <= pc[inv.term.to_numpy()]
    in_flight = (inv.try_day != NO_DAY) & (inv.try_day <= V) & (inv.bounce_day > V) & ((inv.status != "Canceled") | drafted_first)
    inv.loc[in_flight, "paid_day"] = inv.try_day[in_flight]
    inv.loc[in_flight, "total"] = inv.prem[in_flight] + inv.fee[in_flight]
    inv.loc[in_flight, "late_fee"], inv.loc[in_flight, "status"] = 0, "Paid"
    not_yet = (inv.status == "Paid") & (inv.paid_day > V)                         # paid after the valuation date
    inv.loc[not_yet, "status"], inv.loc[not_yet, "paid_day"] = "Open", NO_DAY
    inv.loc[not_yet, "total"] = inv.total[not_yet] - inv.late_fee[not_yet]
    inv.loc[not_yet, "late_fee"] = 0
    pending = (inv.status == "Written Off") & (inv.write_off > V)
    inv.loc[pending, "status"], inv.loc[pending, "write_off"] = "Open", NO_DAY
    # a policy that was not renewed ends with its last term: from its expiration day nothing threatens to cancel it
    renewed = pd.MultiIndex.from_arrays([tp, t.e.to_numpy()]).isin(pd.MultiIndex.from_arrays([tp, s]))
    ended = np.where(renewed | (pc < 10 ** 9), 10 ** 9, t.e.to_numpy())
    return inv, rec, _notices(cal, inv, V, ended), pd.Series(owed, index=c), crumbs


def _notices(cal, inv: pd.DataFrame, V: int, ended=None) -> pd.DataFrame:
    """What billing sent the customer: a past-due notice when a bill is still unpaid some days after its due
    date, a notice of cancellation after that (rescinded if the customer pays), and a notice when a bank draft
    comes back unpaid. A returned bank draft gets its notice of cancellation the day the bank returns it, as well as
    the returned-payment notice, whether or not it will clear when taken again. `ended`: for each term, the day the policy ended
    with it, not renewed (or a day that never comes): from then on there is no cover to cancel, so a bill still unpaid
    (an endorsement billed late in the last term) gets its past-due notice but no notice of cancellation.
    Returns (term, day, purpose)."""
    reg = inv[inv.kind != "Final Balance"]
    end = np.asarray(ended)[reg.term.to_numpy()] if ended is not None else np.full(len(reg), 10 ** 9)
    unpaid_on = lambda d: (((reg.paid_day == NO_DAY) | (reg.paid_day > d)) & (d < reg.stop) & (d <= V)
                           & ~((d >= reg.quiet_from) & (d < reg.quiet_to)))      # (none while the policy stands cancelled)
    out = []
    for purpose, lag in (("Past Due Notice", NOTICE_DAYS["past_due"]), ("Notice of Cancellation", NOTICE_DAYS["cancellation"])):
        d = pd.Series(cal.next_business(reg.due.to_numpy() + lag), index=reg.index)     # mailed on a business day
        m = unpaid_on(d) & ~reg.draft.astype(bool)
        if purpose == "Notice of Cancellation":
            m &= d.to_numpy() < end
        out.append(pd.DataFrame(dict(term=reg.term[m], day=d[m], purpose=purpose)))
    rt = reg[(reg.bounce_day != NO_DAY) & (reg.bounce_day <= V)]
    out.append(pd.DataFrame(dict(term=rt.term, day=rt.bounce_day, purpose="Returned Payment Notice")))
    # Every draft the bank returns leaves the bill unpaid past its due date, so billing mails the notice of
    # cancellation with the returned-payment notice, whether the draft taken again a few days later will clear or the
    # household has stopped paying: on the day the draft comes back nobody knows which (a draft that clears rescinds it)
    bd = rt.bounce_day.to_numpy()
    lost = rt[rt.draft.astype(bool) & (bd < end[reg.index.get_indexer(rt.index)]) & (bd < rt.stop.to_numpy())
              & ~((bd >= rt.quiet_from.to_numpy()) & (bd < rt.quiet_to.to_numpy()))]
    out.append(pd.DataFrame(dict(term=lost.term, day=lost.bounce_day, purpose="Notice of Cancellation")))
    return pd.concat(out, ignore_index=True)
