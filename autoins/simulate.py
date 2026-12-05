"""Walk every policy through its terms: rate it, decide renewal and cancellation, simulate claims.

Policies advance one term per pass. Within a pass everything is vectorised across policies,
so the order of random draws is fixed and the run is reproducible for a given seed.

Information timing. The simulator knows every claim's ultimate cost, but the insurer does not.
Each term is rated before its effective date using only incidents known by then: violations once
they post to the driving record, accidents once they appear on a claims-history report, and the
company's own at-fault claims once their payments make them chargeable (claims.Development).
A mid-term change is rated on the day it happens, with what is known that day.

Renewals. Everything about a renewal is decided on its offer date, 30 to 45 days before it takes
effect, from the policy as it stood that day (_renewals): the underwriting review (drivers on the
policy then, records known then), the telematics score and programme offer, the renewal premium
(the expiring term's exposure rows in force that day as the company knew them: its cars, rated
drivers, address and coverage), and the customer's decision (that premium against what the same cars cost, and the
claims reported by then). The policy is simulated a whole term at a time, so by then the rest of
the expiring term has been simulated too; the decision reads the past from effective-dated
histories (the exposure rows, and the histories on Sim) rather than the current state, so it is
the same whatever happens later. Later events still count as later events: a change between the
offer and the effective date (a move, a car or driver added or gone) re-rates the pending renewal on
the day of the change, as a policy system re-issues it (a revised offer: the term's rating date is
that day and the offer date stays on the term), a cancellation ends the policy before it renews,
and a household with no car left has nothing to renew. The customer's own changes at the renewal (another
payment plan, other policies, limits, cover or deductibles, a use or mileage declared then) are made on the
renewal date, and a renewal with any is rated that day (_changed_at_renewal); one taken as offered keeps the
offer's rating. Either way the renewal is written and first billed on the renewal date (tables._transactions,
billing.py). Every renewal evaluated is kept (Result.offers), renewed or not.

Household changes. Households change during a term as well as at renewal: they move within the
area, buy, sell and trade cars, add newly licensed teenagers and new spouses, and lose drivers who
move out, divorce or die. Each change is an endorsement: every risk row of the policy ends that
day and the policy is re-rated from it, so risk_fact holds one row per vehicle per endorsement
period. At renewal, loans are paid off, older owned cars drop physical damage cover and some
customers raise their deductibles.

Vehicle lifecycle. A car destroyed or stolen ends its cover the day after the loss, whether or
not the company pays for it (a car without collision cover can still be wrecked); nothing happens
to it afterwards. Most households buy a replacement, which joins with a new insured-vehicle ID
when it is bought. A few owners keep a car the company paid as a total loss.

Opening book. Policies already in force on the start date enter with the term that spans it.
That term was written before the extract; only exposure and premium after the start are earned.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace

import numpy as np
import pandas as pd

from . import claims
from . import config as C
from . import market, names, population, rating, refdata, telematics, truth
from .refdata import day_weight, stream

CANCEL_REASONS = ["", "Underwriting", "Non-Payment", "Insured Request", "Insured Deceased"]
REMOVAL_REASONS = ["", "Replaced", "Total Loss", "Sold", "Left With Driver", "Destroyed or Stolen"]
DRIVER_REMOVAL_REASONS = ["", "Moved Out", "Moved Out", "Divorce", "Deceased"]   # by leave code 1-4
KIND = {"minor": 0, "major": 1, "accident": 2}
# mid-term changes, in the order they are applied when several fall on one day
ARRIVAL, TRADE, SELL, LEAVE, MARRY, TEEN, ADD, MOVE, COVER = range(9)
CRASH_DEATH = 5         # a LEAVE event's code for an insured killed in a crash (recorded as a death, code 4)
CHANGE_REASONS = ["Replacement Vehicle Added", "Vehicle Replaced", "Vehicle Removed", "Driver Removed",
                  "Spouse Added", "Newly Licensed Driver Added", "Vehicle Added", "Address Change", "Coverage Change"]
END_RAN, END_ENDORSED, END_GONE = 0, 1, 2      # why a risk row ended: term end, endorsement, vehicle gone
EVENT_COLUMNS = ["pol", "day", "kind", "target", "extra"]
WRECKED = 1                     # a SELL event's `extra` when the car has already left (destroyed or stolen): the
                                # endorsement removing it re-rates the policy's other cars (_cut_at_removal)


@dataclass
class Result:
    terms: pd.DataFrame
    rows: pd.DataFrame       # one per policy term x vehicle x endorsement period
    occ: pd.DataFrame        # loss events, with report and chargeable dates
    feat: pd.DataFrame       # coverage-level claim features, developed to ultimate
    pays: pd.DataFrame       # every payment and recovery, including those after the valuation date
    reserves: pd.DataFrame   # every case reserve change, including those after the valuation date
    plan: rating.Plan
    static: truth.Static
    tele: dict = None        # telematics enrolments and scores (see _score_enrolled, _programme_offer)
    offers: pd.DataFrame = None        # every renewal evaluated on its offer day, renewed or not (see _renewals)
    offer_cars: pd.DataFrame = None    # the cars each renewal was offered for, with their telematics discount
    sim: object = None                 # the run's final state (for tests that re-evaluate past decisions)
    # the first rows of renewals as written before a write-off was reported (_issued_before_known): not published,
    # superseded on the report day, but what an offer made before then saw
    issued_rows: pd.DataFrame = None
    # every move to another of the group's companies decided on a pre-renewal review by the valuation date, whether or
    # not the renewal then took effect (_renewal_review): the policy, the review day, the renewal date, the expiring
    # term, and the company tier before and after
    transfers: pd.DataFrame = None


def offense(inc: pd.DataFrame) -> np.ndarray:
    """Which major violation each incident is (its index in config.MAJOR_VIOLATIONS), or -1."""
    if "description" not in inc:
        return np.full(len(inc), -1)
    return inc.description.map({v: i for i, v in enumerate(C.MAJOR_VIOLATIONS)}).fillna(-1).to_numpy().astype(np.int64)


class Records:
    """Driver incidents (violations and at-fault accidents), each with the day it became known, for a major
    violation which offense it was (offense), and for a violation its court date (population.conviction_days;
    population.NO_CONVICTION for an accident)."""

    def __init__(self, inc: pd.DataFrame) -> None:
        self.parts: list[tuple] = []
        self._frame = None
        conv = inc.conviction_day if "conviction_day" in inc else None
        self.add(inc.drv, inc.day, inc.kind.map(KIND), inc.known_day, offense(inc), conv)

    def add(self, drv, day, kind, known, what=None, conv=None) -> None:
        n = len(np.asarray(drv))
        what = np.full(n, -1) if what is None else what
        conv = np.full(n, population.NO_CONVICTION) if conv is None else conv
        self.parts.append(tuple(np.asarray(a, dtype=np.int64) for a in (drv, day, kind, known, what, conv)))
        self._frame = None

    def frame(self) -> pd.DataFrame:
        if self._frame is None:
            d, t, k_, kn, w, cv = (np.concatenate(a) for a in zip(*self.parts))
            self._frame = pd.DataFrame({"drv": d, "t": t, "k": k_, "kn": kn, "w": w, "c": cv})
        return self._frame

    @staticmethod
    def _count(i, k_, n):
        points = np.bincount(i, np.where(k_ == 0, 1, np.where(k_ == 1, 3, 0)), n).astype(int)
        return points, np.bincount(i, k_ == 1, n).astype(int), np.bincount(i, k_ == 2, n).astype(int)

    def as_of(self, nd: int, eff: np.ndarray, asof: np.ndarray):
        """Violation points, major violations and at-fault accidents for each driver: incidents dated in
        the three years up to `eff` that the insurer knew of by `asof` (both arrays are per driver)."""
        f = self.frame()
        d, t = f.drv.to_numpy(), f.t.to_numpy()
        m = (t <= eff[d]) & (t > eff[d] - C.LOOKBACK_DAYS) & (f.kn.to_numpy() <= asof[d])
        return self._count(d[m], f.k.to_numpy()[m], nd)

    def for_rows(self, drv: np.ndarray, anchor: np.ndarray, asof: np.ndarray):
        """The same, for each of a set of risk rows (driver, rated-as-of day, known-by day)."""
        rows = pd.DataFrame({"drv": drv, "i": np.arange(len(drv)), "anchor": anchor, "known_by": asof})
        j = rows.merge(self.frame(), on="drv")
        j = j[(j.t <= j.anchor) & (j.t > j.anchor - C.LOOKBACK_DAYS) & (j.kn <= j.known_by)]
        return self._count(j.i.to_numpy(), j.k.to_numpy(), len(drv))


class History:
    """Values that change over time, each recorded with the day it takes effect. at(ids, days) gives the values in
    effect for each id on each day: the latest recorded on or before that day (for an earlier day, the first one
    recorded). Several records for one id on one day: the last one counts. Every id needs a first record."""
    OFF, SPAN = 2 ** 21, 2 ** 22          # days run from about -10**6 (OPENING) to a few thousand

    def __init__(self) -> None:
        self.parts: list = []
        self._t = None

    def add(self, ids, day, *values) -> None:
        # copies: a caller's array (the policies' named insureds, say) may change later, and must not rewrite the past
        ids = np.atleast_1d(np.array(ids, dtype=np.int64))
        self.parts.append((ids, *(np.broadcast_to(np.array(x, dtype=np.int64), ids.shape) for x in (day, *values))))
        self._t = None

    def table(self) -> list:
        """[ids, days, values...] sorted by id and day, keeping only the records that change a value."""
        if self._t is None:
            cols = [np.concatenate(c) for c in zip(*self.parts)]
            order = np.lexsort((np.arange(len(cols[0])), cols[1], cols[0]))
            cols = [c[order] for c in cols]
            ids, day = cols[0], cols[1]
            last = np.r_[(ids[1:] != ids[:-1]) | (day[1:] != day[:-1]), True]
            cols = [c[last] for c in cols]
            changed = np.r_[True, cols[0][1:] != cols[0][:-1]]
            for c in cols[2:]:
                changed[1:] |= c[1:] != c[:-1]
            self._t = [c[changed] for c in cols]
            self._key = self._t[0] * self.SPAN + self._t[1] + self.OFF
        return self._t

    def at(self, ids, days) -> list:
        t = self.table()
        ids = np.asarray(ids, dtype=np.int64)
        j = np.searchsorted(self._key, ids * self.SPAN + np.asarray(days, dtype=np.int64) + self.OFF, "right") - 1
        j = np.maximum(j, np.searchsorted(t[0], ids, "left"))
        return [c[j] for c in t[2:]]


OPENING = -10 ** 6      # the day recorded for the household as it stood before the first simulated day


@dataclass
class Sim:
    """Run-wide state shared by the helpers below."""
    ref: object
    pop: object
    st: truth.Static
    plan: rating.Plan
    R: np.random.Generator
    dev: claims.Development
    recs: Records
    R_renew: np.random.Generator = None     # the renewal decisions' own draws (see _renewals)
    R_conv: np.random.Generator = None      # court dates of the violations of drivers added during the simulation
    R_fault: np.random.Generator = None     # each crash's share of fault (truth.fault_share)
    R_repair: np.random.Generator = None    # the repair days of cars repaired with no rental car (truth.simulate)
    # streams of their own for what was added to the model later, so that it leaves the other draws where they were:
    R_side: np.random.Generator = None      # roadside assistance calls and excluded drivers' crashes (truth.simulate)
    R_umpd: np.random.Generator = None      # who buys uninsured motorist property damage cover on a car (_umpd)
    R_car: np.random.Generator = None       # the value, loan and gap cover of cars added during the simulation
    R_lease: np.random.Generator = None     # how each lease ends when it matures (_lease_ends)
    R_buy: np.random.Generator = None       # whether a car bought is new or used, and its model year (_purchases)
    # Effective-dated histories, so a decision dated in the past sees the household as it stood then:
    assign: History = field(default_factory=History)    # car -> (rated driver, garaging ZIP), from the exposure rows
    marital: History = field(default_factory=History)   # driver -> married (1) or not
    ni: History = field(default_factory=History)        # policy -> named insured
    home: History = field(default_factory=History)      # policy -> homeowner (1) or renter
    # the account, in two histories so that a change to one part never rewrites the other: the company's pre-renewal
    # review on its review day (insurance score or -1, company tier) and the household's own changes (pay plan,
    # multi-policy), which a move after the review or the offer can bring before the renewal takes effect
    account_score: History = field(default_factory=History)   # policy -> (insurance score or -1, company tier)
    account_plan: History = field(default_factory=History)    # policy -> (pay plan, multi-policy)
    R_review: np.random.Generator = None    # the account's changes at renewals and moves (_renewal_review, _account_changes)
    R_review_day: np.random.Generator = None    # the day of each pre-renewal review (config.TRANSFER_REVIEW_LEAD_DAYS)
    n_rows: int = 0
    n_occ: int = 0
    pending: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=int))      # total-loss cars whose
    pending_day: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=int))  # replacement comes after the term
    clm_pol: list = field(default_factory=list)     # every claim: its policy and the day it was reported
    clm_report: list = field(default_factory=list)
    af_pol: list = field(default_factory=list)      # the at-fault ones again
    af_report: list = field(default_factory=list)
    tele: "Tele" = None
    last_change: np.ndarray = None      # per policy: the latest day its drivers, cars or address changed
    name_changes: list = field(default_factory=list)   # (drv, day, old surname) when a named insured takes a spouse's
    mile_changes: list = field(default_factory=list)   # (car, day, old, new) true annual miles when a car's use changes
    # (car, then each PHYSICAL_DAMAGE flag) the cover a kept wreck still had on the books when a renewal issued before
    # its claim was reported was run without it (_issued_before_known), for the renewals after it (_salvage_at_renewal)
    held_cover: list = field(default_factory=list)
    warm: "Warm" = None                 # the warm-up: losses before the start (see _warm_up)


@dataclass
class Warm:
    """The warm-up (config.warm_up_days): the in-force book's losses in the part of its term before the start,
    simulated and developed on a calendar beginning `off` days earlier (so its day numbers are the extract's plus
    `off`, and every date and working day is right), with draws of their own."""
    cal: object
    off: int
    R: np.random.Generator
    dev: claims.Development
    R_fault: np.random.Generator = None     # as Sim's, for the warm-up's crashes
    R_repair: np.random.Generator = None
    R_side: np.random.Generator = None      # (as Sim.R_side)


@dataclass
class Tele:
    """Telematics programme state: per policy (current enrolment, last scoring day, re-offer date) and the records."""
    R: np.random.Generator
    eid: np.ndarray
    last_scored: np.ndarray
    block: np.ndarray
    device: np.ndarray
    enrol: list = field(default_factory=list)       # (enrolment id, pol, start day, device)
    ended: dict = field(default_factory=dict)       # enrolment id -> (end day, reason)
    void: set = field(default_factory=set)          # opted in with a renewal that did not take effect: never started
    scores: list = field(default_factory=list)      # DataFrames, one per pass

    def end(self, pols: np.ndarray, day: np.ndarray, reason: str, st, void: bool = False) -> None:
        """End the enrolments of policies `pols` on `day` (or, with void, cancel enrolments that never started)."""
        pols, day = np.asarray(pols), np.broadcast_to(np.asarray(day), np.shape(pols))
        on = self.eid[pols] >= 0
        for e, d in zip(self.eid[pols][on], day[on]):
            if void:
                self.void.add(int(e))
            else:
                self.ended.setdefault(int(e), (int(d), reason))
        self.eid[pols] = -1
        cars = np.isin(st.v["pol"], pols)
        st.v["tele_on"][cars] = False
        st.v["tele_disc"][cars] = 0.0


@dataclass
class Term:
    """Per-policy arrays for the pass being simulated (indexed by policy)."""
    s: np.ndarray
    e: np.ndarray
    x_pol: np.ndarray
    cancel_day: np.ndarray
    cancel_reason: np.ndarray
    rate_day: np.ndarray
    tenure: np.ndarray
    ty: np.ndarray
    term_of_pol: np.ndarray
    last_gone: np.ndarray
    # the day the company knew the last car had gone (a car written off is known from the claim's first notice,
    # though its removal is backdated to the day after the loss); a period re-rated after a write-off is rated no
    # earlier than the day it was known (rate_from); the day a cancellation for want of a car was known
    last_known: np.ndarray = None
    rate_from: np.ndarray = None
    cancel_known: np.ndarray = None
    # a renewal issued before a write-off was reported (_issued_before_known): its full-term premium as written, and
    # the day it was adjusted back to its start without the lost car (the claim's report), and why
    issued: np.ndarray = None
    adjust_day: np.ndarray = None
    adjust_reason: np.ndarray = None
    issued_rows: pd.DataFrame = None
    # a renewal issued before the company knew the expiring term had been cancelled (from the day after its last car was
    # written off, the claim reported only after the renewal took effect): cancelled from its first day once known
    voided: np.ndarray = None
    # a term cancelled for non-payment and reinstated (run): the day it stood cancelled from and the day it was
    # reinstated, -1 for the others. A loss in between is not handled until the reinstatement (_simulate_rows)
    lapse_day: np.ndarray = None
    back_day: np.ndarray = None

    def __post_init__(self):
        n = len(self.s)
        self.lapse_day = np.full(n, -1) if self.lapse_day is None else self.lapse_day
        self.back_day = np.full(n, -1) if self.back_day is None else self.back_day
        self.last_known = np.full(n, -1) if self.last_known is None else self.last_known
        self.rate_from = np.full(n, -10 ** 9) if self.rate_from is None else self.rate_from
        self.cancel_known = np.full(n, -10 ** 9) if self.cancel_known is None else self.cancel_known
        self.issued = np.full(n, np.nan) if self.issued is None else self.issued
        self.adjust_day = np.full(n, -1) if self.adjust_day is None else self.adjust_day
        self.adjust_reason = np.full(n, "", dtype=object) if self.adjust_reason is None else self.adjust_reason
        self.voided = np.zeros(n, dtype=bool) if self.voided is None else self.voided


def run(cfg: C.Config, ref, pop) -> Result:
    cal = ref.cal
    V_DAY = cal.valuation_day
    st = truth.Static.build(pop, ref)
    p = st.p
    n = len(pop.pol)
    recs = Records(pop.incidents)
    d_pol = pop.drv.pol.to_numpy()
    fd = p["first_day"][d_pol]
    points0, _, acc0 = recs.as_of(len(d_pol), fd, fd)
    plan = rating.fit(cfg, ref, st, points0, acc0)

    sim = Sim(ref=ref, pop=pop, st=st, plan=plan, R=stream(cfg.seed, "simulate"),
              dev=claims.Development(cal, stream(cfg.seed, "claims"), stream(cfg.seed, "claim detail"),
                                     stream(cfg.seed, "total loss valuation"), stream(cfg.seed, "injury claims presented"),
                                     stream(cfg.seed, "underinsured tender")),
              recs=recs,
              R_renew=stream(cfg.seed, "renewal"), R_conv=stream(cfg.seed, "convictions of drivers added"),
              R_fault=stream(cfg.seed, "fault share"), R_repair=stream(cfg.seed, "repair days"),
              R_side=stream(cfg.seed, "roadside and excluded drivers"), R_umpd=stream(cfg.seed, "umpd changes"),
              R_car=stream(cfg.seed, "finance and value of cars added"), R_lease=stream(cfg.seed, "lease ends"))
    off = C.warm_up_days(cfg)
    if off > 0:
        wcal = refdata.load(replace(cfg, start=str(cal.start - np.timedelta64(off, "D")))).cal
        sim.warm = Warm(cal=wcal, off=off, R=stream(cfg.seed, "warm-up losses"),
                        dev=claims.Development(wcal, stream(cfg.seed, "warm-up claims"), stream(cfg.seed, "warm-up claim detail"),
                                               stream(cfg.seed, "warm-up total loss valuation"),
                                               stream(cfg.seed, "warm-up injury claims presented"),
                                               stream(cfg.seed, "warm-up underinsured tender")),
                        R_fault=stream(cfg.seed, "warm-up fault share"), R_repair=stream(cfg.seed, "warm-up repair days"),
                        R_side=stream(cfg.seed, "warm-up roadside and excluded drivers"))
        sim.warm.dev.n_feat = 10 ** 9           # feature numbers apart from the extract's own
    sim.tele = Tele(R=stream(cfg.seed, "telematics"), eid=np.full(n, -1), last_scored=np.full(n, -10 ** 6),
                    block=np.full(n, -10 ** 6), device=np.zeros(n, dtype=int))
    sim.last_change = np.full(n, -10 ** 6)
    # the household before the first simulated day: who drives each car, where, and who is married
    v0, d0 = st.v, pop.drv
    sim.assign.add(np.arange(len(v0["pol"])), OPENING, v0["primary_drv"], v0["zi"])
    sim.marital.add(d0.drv.to_numpy(), OPENING, d0.marital.to_numpy() == "M")
    sim.ni.add(np.arange(n), OPENING, p["ni_drv"])
    sim.home.add(np.arange(n), OPENING, p["homeowner"])
    sim.R_review = stream(cfg.seed, "account")
    sim.R_review_day = stream(cfg.seed, "pre-renewal review day")
    sim.R_buy = stream(cfg.seed, "new or used purchases")
    p["score_level"] = p["score_z"].copy()               # the household's own level, which its score moves around
    _record_account(sim, np.arange(n), OPENING)
    R = sim.R
    sim.R_life = stream(cfg.seed, "work")
    R_back = stream(cfg.seed, "reinstatement")
    tm = p["term_months"]
    ty = tm / 12
    quote_w = np.array([C.DAY_WEIGHTS["quote"][c] for c in C.CHANNELS])[p["channel"]]
    active = np.ones(n, dtype=bool)
    last_term, last_offer, last_cancel = np.full(n, -1), np.full(n, OPENING), np.full(n, -1)
    void_term = np.zeros(n, dtype=bool)   # the policy's last term was a renewal issued after the policy had ended (voided)
    cancel_seen = np.full(n, -1)          # the day the company knew of the cancellation (a last-car one: the report)
    terms, rows, offers, offer_cars, nonrenew_term, nonrenew_reason, issued_rows = [], [], [], [], [], [], []
    transfers = []
    # the expiring term's lapse, if it was cancelled for non-payment (lapse_day) and reinstated (back_day): set by each
    # pass for its term, read by the next pass's pre-renewal review
    lapse_day, back_day = np.full(n, -1), np.full(n, -1)
    prev_rows, ending = None, (np.zeros(0, dtype=int), np.zeros(0, dtype=int))
    n_terms = k = 0

    while True:
        s_all = cal.day_of(p["first_month"] + k * tm, p["dom"])
        e_all = cal.day_of(p["first_month"] + (k + 1) * tm, p["dom"])
        term_no = p["tenure_terms"] + k + 1
        # renewals are rated and offered by a batch that runs on business days; a new customer is quoted on a day
        # the channel is open (config.DAY_WEIGHTS)
        u_lead = R.random(n)
        lead = np.where(term_no > 1,
                        cal.weighted_lead(s_all, *C.RENEWAL_OFFER_LEAD_DAYS, lambda d: cal.is_business(d).astype(float), u_lead),
                        cal.weighted_lead(s_all, *C.NEW_BUSINESS_QUOTE_LEAD_DAYS, lambda d: day_weight(cal, d, quote_w[:, None, :]), u_lead))
        rate_day = s_all - lead               # the offer day: underwriting, the offer and telematics scoring happen on it
        if k == 0 and "quote_day" in p:       # a new customer is quoted on the day its company was chosen
            rate_day = np.where(term_no == 1, p["quote_day"], rate_day)
        tenure_years = (p["tenure_terms"] + k) * ty
        if k == 0:
            P = np.flatnonzero(active & (s_all <= V_DAY))
        else:
            # every policy in force on its offer day is offered its renewal, if the offer falls by the valuation
            # date: one cancelled later in the expiring term too, and one whose renewal takes effect after it
            # (a cancellation backdated to a write-off, known only once the claim is reported, does not stop the
            # offer the company sends before then: the offer records the cancellation as its outcome)
            P = np.flatnonzero(offer_due(active, last_cancel, cancel_seen, rate_day) & (last_term >= 0) & (rate_day <= V_DAY))
            # Before the offer, the company's pre-renewal review (_renewal_review), on a business day 65 to 79 days
            # before the renewal date (config.TRANSFER_REVIEW_LEAD_DAYS), so a move to another company is notified at
            # least 60 days ahead. It reviews every policy in force that day as the company knew it, by the rule the
            # offer uses (offer_due), whose review falls by the valuation date, its offer after it or not: a policy
            # cancelled after the review is reviewed and not offered. One that stood cancelled for non-payment that day,
            # reinstated later, is not reviewed: it renews in its company, on its score.
            review_day = s_all - cal.weighted_lead(s_all, *C.TRANSFER_REVIEW_LEAD_DAYS,
                                                   lambda d: cal.is_business(d).astype(float), sim.R_review_day.random(n))
            lapsed = (lapse_day >= 0) & (lapse_day <= review_day) & (back_day > review_day)
            Q = np.flatnonzero(offer_due(active, last_cancel, cancel_seen, review_day) & (last_term >= 0)
                               & (review_day <= V_DAY) & ~lapsed)
            transfers.append(_renewal_review(sim, Q, s_all, review_day, ty, tenure_years, last_term))
        if len(P) == 0:
            break
        change = np.zeros(n)
        _score_enrolled(sim, P, s_all, rate_day)
        if k == 0:
            _programme_offer(sim, P, k, s_all, rate_day, term_no)
        else:
            P, off, cars = _renewals(sim, P, k, s_all, rate_day, tenure_years, ty, term_no, last_term, last_offer,
                                     last_cancel, prev_rows, change, cancel_seen, void_term)
            offers.append(off)
            offer_cars.append(cars)
            ended = off[off.outcome.isin(["Company Non-Renewal", "Insured Did Not Renew"])]
            nonrenew_term.append(ended.exp_term.to_numpy())
            nonrenew_reason.append(ended.outcome.to_numpy())
            active[off.pol[off.outcome != "Renewed"].to_numpy()] = False
            last_cancel[off.pol[off.outcome != "Renewed"].to_numpy()] = -1     # (a policy that ends is offered once)
        # a cancelled policy's enrolment ends on its cancellation day, once its renewal offer has been scored. One
        # renewed before the company knew the expiring term had been cancelled (backdated, its last car written off and
        # reported after the renewal date) was renewed in the programme: its renewal is issued with the car's discount,
        # and the enrolment ends with the renewal, cancelled from its first day once the claim is reported
        late = P[last_cancel[P] >= 0] if k > 0 else np.zeros(0, dtype=int)
        stay = np.isin(ending[0], late)
        sim.tele.end(ending[0][~stay], ending[1][~stay], "Policy Canceled", st)
        if len(P) == 0:
            break

        # mid-term cancellation; a term already running on the start date can only end after it
        s, e = s_all[P], e_all[P]
        tdays = e - s
        # a renewal that took effect before the company knew its expiring term had been cancelled (backdated to the day
        # after the last car was written off, the claim reported after the renewal date: _renewals) was issued and
        # billed; once the claim is reported it is cancelled from its first day, as the policy had ended before it
        voided = (last_cancel[P] >= 0) if k > 0 else np.zeros(len(P), dtype=bool)
        renewing = np.zeros(n, dtype=bool)
        renewing[P] = True
        # (a renewal the company issued not knowing the policy had ended, its last car gone, has no customer changes:
        # it is written as offered)
        elect = renewing.copy()
        elect[P[voided]] = False
        if k > 0:
            # the customer's own changes to the account take effect with the renewal, so the term is billed, and paid
            # or not, on the plan it chose: a non-payment and the instalment missed are drawn on the new plan
            # (what the company changes itself, priced in the offer, is applied first: not the customer's change)
            # (a renewal issued not knowing the policy had ended is written as offered: the company's own changes too)
            _scheduled_at_renewal(sim, renewing, s_all, rate_day)
            chosen = _chosen_terms(sim, elect)
            _account_changes(sim, elect, s_all, ty, change)
        p_nonpay = np.array([C.NONPAY_RATE[x] for x in C.PAY_PLANS])[p["pay_plan"][P]] * ty[P] \
            * np.clip(np.exp(-0.6 * p["score_z"][P]), 0.3, 4.0) * np.where(p["tier"][P] == 2, 1.6, 1.0) \
            * np.exp(C.STABILITY_CANCEL["nonpay"] * p["stab"][P]) * np.where(term_no[P] == 1, C.NONPAY_NEW_BUSINESS, 1.0)
        p_request = C.MIDTERM_INSURED_REQUEST_RATE * ty[P] * np.exp(C.STABILITY_CANCEL["request"] * p["stab"][P])
        p_uw = C.UW_CANCEL_NEW_BUSINESS_P * np.where(p["prior_insurance"][P], 1, 3) * ~p["is_initial"][P] * (k == 0)
        u, f = R.random(len(P)), R.random(len(P))
        reason = np.where(u < p_uw, 1, np.where(u < p_uw + p_nonpay, 2, np.where(u < p_uw + p_nonpay + p_request, 3, 0)))
        # underwriting reviews new business in its first 60 days; a policy found ineligible gets a notice of
        # cancellation at least 30 days ahead (215 ILCS 5/143.15; tables._communications mails it)
        cday = s + np.where(reason == 1, C.UW_CANCEL_DAYS[0] + f * (C.UW_CANCEL_DAYS[1] - C.UW_CANCEL_DAYS[0]),
                            5 + f * (tdays - 6)).astype(int)
        # non-payment: the cancellation follows a missed monthly instalment (config.NONPAY_*; billing.py bills it)
        missed, due = _missed_installment(sim, P, p["first_month"][P] + k * tm[P], term_no[P] == 1, R.random(len(P)))
        grace = R.integers(C.NONPAY_GRACE_DAYS[0], C.NONPAY_GRACE_DAYS[1] + 1, len(P))
        reason = np.where((reason == 2) & (missed < 0), 0, reason)          # no instalment left to miss inside the extract
        cday = np.where(reason == 2, np.minimum(due + grace, e - 1), cday)
        cancelled = (reason > 0) & (cday >= 0) & (cday <= V_DAY)
        # (a voided renewal: cancelled from its first day once the claim is reported)
        reason = np.where(voided, CANCEL_REASONS.index("Insured Request"), reason)
        cday = np.where(voided, s, cday)
        cancelled |= voided
        # reinstatement (config.REINSTATEMENT): a household cancelled for non-payment that pays what is past due within
        # the window is reinstated with no lapse in cover, so its term runs on (tables.py books the cancellation and
        # the reinstatement that reverses it, billing.py the payment). Not one cancelled so late that the renewal
        # would be offered first, nor one whose payment would come after the valuation date
        ri = C.REINSTATEMENT
        u_back = R_back.random(n)[P]
        back = cal.next_business(cday + 1 + np.minimum(np.floor(R_back.exponential(ri["mean_days"] - 1, n)[P]).astype(np.int64),
                                                       ri["window_days"] - 1))        # the payment is posted on a business day
        reinstated = (cancelled & ~voided & (reason == 2) & (u_back < ri["p"]) & (back <= V_DAY)
                      & (cday + ri["window_days"] < e - C.RENEWAL_OFFER_LEAD_DAYS[1] - 5))
        cancelled &= ~reinstated
        lapse_day, back_day = np.full(n, -1), np.full(n, -1)
        lapse_day[P[reinstated]], back_day[P[reinstated]] = cday[reinstated], back[reinstated]
        cancel_day, cancel_reason = np.full(n, -1), np.zeros(n, dtype=int)
        cancel_day[P[cancelled]], cancel_reason[P[cancelled]] = cday[cancelled], reason[cancelled]
        x_pol = np.zeros(n, dtype=int)
        x_pol[P] = np.minimum(np.where(cancelled, cday, e), cal.horizon)

        if k > 0:
            _renewal_changes(sim, elect, s_all, ty, change, rate_day)
            _work_changes(sim, elect, s_all, ty)
            chose = _changed_at_renewal(sim, elect, chosen)
        events = _events(_pending_arrivals(sim, renewing, s_all, x_pol), _schedule_events(sim, P, s_all, x_pol))
        _refresh_usage(sim)
        rated = _rerated(sim, rate_day, s_all, term_no)
        term_of_pol = np.full(n, -1)
        term_of_pol[P] = n_terms + np.arange(len(P))
        if k > 0:
            # a renewal re-rated after a household change between its offer and its effective date (_rerated)
            op = off.pol.to_numpy()
            off["term"] = term_of_pol[op]
            off["revised_day"] = np.where(off.term.to_numpy() >= 0, np.where(rated[op] > off.offer_day.to_numpy(), rated[op], -1),
                                          off.revised_day.to_numpy())
            # a renewal whose terms the customer changed at the renewal (_chosen_terms) is rated on the renewal date, the
            # day those changes are made: its premium is not the one offered (or revised) before them, and it is written
            # and first billed that day (one taken as offered keeps the offer's rating date)
            rated = np.where(chose, s_all, rated)
        missed_inst = np.full(n, -1)
        missed_inst[P[(cancelled | reinstated) & (reason == 2)]] = missed[(cancelled | reinstated) & (reason == 2)]
        T = Term(s=s_all, e=e_all, x_pol=x_pol, cancel_day=cancel_day, cancel_reason=cancel_reason, rate_day=rated,
                 tenure=tenure_years, ty=ty, term_of_pol=term_of_pol, last_gone=np.full(n, -1), lapse_day=lapse_day,
                 back_day=back_day)
        T.voided[P[voided]] = True
        T.cancel_known[P[voided]] = cancel_seen[P[voided]]
        if k > 0:
            _issued_before_known(sim, T, P, _salvage_at_renewal(sim, T, P), prev_rows, last_term, chosen)
            # (a renewal voided before any change re-rated it was written exactly as offered: the offer rates the cars
            # as the expiring term's rows had them, a young driver's surcharge included)
            vo = off[np.isin(off.pol.to_numpy(), P[voided]) & (off.revised_day.to_numpy() < 0)]
            T.issued[vo.pol.to_numpy()] = np.where(np.isnan(T.issued[vo.pol.to_numpy()]), np.nan, vo.premium.to_numpy())
        term_rows = _simulate_term(sim, T, P, events)
        # (a term that ended for another reason before the household would have paid its way back never lapsed)
        lapsed = (lapse_day[P] >= 0) & ~((cancel_day[P] >= 0) & (cancel_day[P] <= back_day[P]))

        terms.append(pd.DataFrame(dict(
            term=term_of_pol[P], pol=P, term_no=term_no[P], s=s_all[P], e=e_all[P], offer_day=rate_day[P], rate_day=rated[P],
            cancel_day=cancel_day[P], cancel_reason=np.array(CANCEL_REASONS)[cancel_reason[P]], cancel_known=T.cancel_known[P],
            rate_level=cal.rate_level_at(s_all[P]), new_business=term_no[P] == 1, month0=p["first_month"][P] + k * tm[P],
            # the instalment whose non-payment cancelled the term (a term cancelled earlier for another reason,
            # such as its last car going, keeps that reason)
            missed_installment=np.where((cancel_reason[P] == CANCEL_REASONS.index("Non-Payment")) | lapsed, missed_inst[P], -1),
            lapse_day=np.where(lapsed, lapse_day[P], -1), reinstate_day=np.where(lapsed, back_day[P], -1),
            pay_plan=p["pay_plan"][P], tier=p["tier"][P], score=p["insurance_score"][P],
            issued=T.issued[P], adjust_day=T.adjust_day[P], adjust_reason=T.adjust_reason[P], voided=T.voided[P])))
        rows.append(term_rows)
        prev_rows = term_rows if T.issued_rows is None else pd.concat([term_rows, T.issued_rows], ignore_index=True)
        if T.issued_rows is not None:
            issued_rows.append(T.issued_rows)
        last_offer[P], last_term[P], last_cancel[P] = rate_day[P], term_of_pol[P], cancel_day[P]
        void_term[P] = voided
        cancel_seen[P] = np.where(cancel_day[P] >= 0, np.maximum(cancel_day[P], T.cancel_known[P]), -1)
        done = P[cancel_day[P] >= 0]
        ending = (done, cancel_day[done])
        active[done] = False
        n_terms += len(P)
        k += 1
    sim.tele.end(ending[0], ending[1], "Policy Canceled", st)

    terms = pd.concat(terms, ignore_index=True)
    terms["nonrenewal_reason"] = ""
    if nonrenew_term:
        terms.loc[np.concatenate(nonrenew_term), "nonrenewal_reason"] = np.concatenate(nonrenew_reason)
    _settle_at_end(sim, terms)          # (a lease bought out before its policy ended leaves as bought)
    pop.veh = pd.DataFrame({c: st.v[c] for c in pop.veh.columns})     # now includes every vehicle ever insured
    for c in ("n_drv", "n_veh", "ni_drv", "zi", "homeowner", "bi_opt", "um_opt"):   # the policy as it stands at the end
        pop.pol[c] = st.p[c]
    for c in ("insurance_score", "tier", "pay_plan", "multi_policy"):   # (and its account; the columns themselves stay
        pop.pol[c + "_now"] = st.p[c]                                    # as the policy was first written: the quote)
    occ, feat, pays, reserves = sim.dev.result()
    if sim.warm is not None and sim.warm.dev.occs:
        occ, feat, pays, reserves = (pd.concat([a_, _shifted(b_, -sim.warm.off)], ignore_index=True)
                                     for a_, b_ in zip((occ, feat, pays, reserves), sim.warm.dev.result()))
    tl = sim.tele
    enrol = pd.DataFrame(tl.enrol, columns=["eid", "pol", "start", "device"])
    end = enrol.eid.map(lambda e: tl.ended.get(e, (-1, ""))[0])
    enrol = enrol.assign(end=end, reason=enrol.eid.map(lambda e: tl.ended.get(e, (-1, ""))[1]))
    scores = pd.concat(tl.scores, ignore_index=True) if tl.scores else pd.DataFrame()
    # an opt-in with a renewal that did not take effect never started: drop it and number the rest in order
    enrol = enrol[~enrol.eid.isin(tl.void)].reset_index(drop=True)
    new_id = pd.Series(np.arange(len(enrol)), index=enrol.eid)
    enrol["eid"] = np.arange(len(enrol))
    if len(scores):
        scores["eid"] = new_id.reindex(scores.eid).to_numpy()
    no_offers = pd.DataFrame(columns=["pol"])
    rows = pd.concat(rows, ignore_index=True)
    return Result(terms=terms, rows=rows, occ=occ, feat=feat, pays=pays, reserves=reserves,
                  plan=plan, static=st, tele={"enrol": enrol, "scores": scores},
                  offers=pd.concat(offers, ignore_index=True) if offers else no_offers,
                  offer_cars=pd.concat(offer_cars, ignore_index=True) if offer_cars else no_offers, sim=sim,
                  # (none: an empty table with the rows' own columns and types, so the two can be read together)
                  issued_rows=pd.concat(issued_rows, ignore_index=True) if issued_rows else rows.iloc[:0].copy(),
                  transfers=pd.concat(transfers, ignore_index=True) if transfers else _renewal_review_none())


def revision_day(day, known_from, expires) -> np.ndarray:
    """The day a change on `day` revises a pending renewal: that day, or, while a write-off removed backdated is not yet
    known (known_from, the claim's report), the report; none (-10**9) if that is after the renewal takes effect
    (`expires`, the expiring term's end): the renewal is then adjusted instead (_issued_before_known)."""
    known = np.where(known_from > day, known_from, day)
    return np.where(known <= expires, known, -10 ** 9)


def offer_due(active, cancelled, cancel_seen, offer_day) -> np.ndarray:
    """Whether each policy is sent its renewal offer: in force on its offer day as the company knew it. One cancelled
    after the offer day is offered too, and so is one cancelled before it if the company learned of the cancellation
    only after (`cancel_seen`: a cancellation backdated to the day after the last car was written off, known once the
    claim is reported); the offer then ends 'Canceled Before Renewal' (_renewals). A cancellation the company had
    on its books by the offer day, a customer's request say, stops the offer."""
    return active | ((cancelled >= 0) & (np.maximum(cancelled, cancel_seen) > offer_day))


PHYSICAL_DAMAGE = ("has_coll", "has_comp", "full_glass", "has_rent", "has_tow", "has_umpd", "has_gap")
SALVAGE_ADJUSTMENT = "Physical Damage Removed (Salvage Title)"


def _salvage_at_renewal(sim: Sim, T: Term, P: np.ndarray) -> np.ndarray:
    """A car its owner kept after a total loss is on a salvage title: it loses its physical damage cover at the
    renewal, once the company knows of the loss (the claim's first notice). Known by the day the renewal was rated (its
    offer, or its revision on the report itself when that comes before the renewal takes effect, _rerated), the
    renewal is written without that cover; reported after it took effect, but by the valuation date, the renewal is
    issued with it and adjusted back to its start on the report day
    (_issued_before_known, which this returns those cars for); not reported by then, the company does not know: the
    car keeps its cover and, a wreck no one drives, has no further losses (as a car lost in a claim not yet reported).

    A claim reported only after two renewals (six-month terms) leaves the first one running without the cover, though
    the books still held it: the next renewal, rated before the report too, is issued with the cover the books held
    (sim.held_cover, put back here) and adjusted back to its start on the report day as well."""
    v, V_DAY = sim.st.v, sim.ref.cal.valuation_day
    on = np.zeros(len(T.s), dtype=bool)
    on[P] = True
    vp = v["pol"]
    held = getattr(sim, "held_cover", None)
    if held:
        h = pd.concat(held, ignore_index=True).drop_duplicates("car", keep="last")
        car = h.car.to_numpy().astype(np.int64)
        back = (on[vp[car]] & v["active"][car] & v["salvage_title"][car] & (v["salvage_day"][car] < T.s[vp[car]])
                & (v["salvage_known"][car] > T.rate_day[vp[car]]) & (v["salvage_known"][car] <= V_DAY))
        for c in PHYSICAL_DAMAGE:
            v[c][car[back]] = h[c].to_numpy().astype(bool)[back]
    pd_on = np.zeros(len(vp), dtype=bool)
    for c in PHYSICAL_DAMAGE:
        pd_on |= v[c]
    cars = np.flatnonzero(on[vp] & v["active"] & v["salvage_title"] & pd_on & (v["salvage_day"] < T.s[vp]))
    known = v["salvage_known"][cars]
    now, unknown = cars[known <= T.rate_day[vp[cars]]], cars[known > V_DAY]
    for c in PHYSICAL_DAMAGE:
        v[c][now] = False
    v["lost_unknown"][unknown] = True
    return cars[(known > T.rate_day[vp[cars]]) & (known <= V_DAY)]


def _unbooked_changes(sim: Sim, T: Term, pols: np.ndarray, kept: np.ndarray, lost: np.ndarray, rows: pd.DataFrame = None,
                      exp_term: np.ndarray = None) -> tuple[np.ndarray, np.ndarray, pd.DataFrame]:
    """For the renewals of `pols` issued before a write-off was reported (_issued_before_known): the cars on the policy
    on the renewal date (`kept`) that the books did not yet hold on the term's rating day, and the cars they still held
    then that had gone (other than the `lost` ones). The books are the expiring term's rows (`rows`, the term of each
    policy `exp_term`) in force on the rating day as known that day (known_in_force; the day before the renewal for a
    renewal rated on its first day): a change made after the write-off, in the period re-rated once it is reported,
    reaches them only on the report day. A car joining with the renewal itself has no row in the expiring term and is
    not touched. Returns (unbooked, unseen) car indices and the books (one row per car), or None without rows."""
    none = np.zeros(0, dtype=np.int64)
    if rows is None or exp_term is None or len(rows) == 0 or len(pols) == 0:
        return none, none, None
    v = sim.st.v
    vp = v["pol"]
    r = rows[np.isin(rows.pol.to_numpy(), pols)]
    r = r[r.term.to_numpy() == exp_term[r.pol.to_numpy()]]
    if len(r) == 0:
        return none, none, None
    day = np.minimum(T.rate_day, T.s - 1)                  # (by policy)
    rp = r.pol.to_numpy()
    books = r[known_in_force(r, day[rp])].sort_values("rated_on", kind="stable").drop_duplicates("veh", keep="last")
    on_books = np.unique(books.veh.to_numpy())
    in_term = np.unique(r.veh.to_numpy())
    # a car on the policy by that day that the books did not hold, and one gone by then that they still did (a car
    # written off and reported by the rating day was known gone, whatever the rows of the day before show)
    unbooked = kept[np.isin(kept, in_term) & ~np.isin(kept, on_books) & (v["added_day"][kept] <= day[vp[kept]])]
    wreck = np.isin(v["removal_reason"], [REMOVAL_REASONS.index("Total Loss"), REMOVAL_REASONS.index("Destroyed or Stolen")])
    known_gone = wreck & (v["removal_known"] >= 0) & (v["removal_known"] <= T.rate_day[vp])
    c = on_books[~np.isin(on_books, kept) & ~np.isin(on_books, lost)]
    unseen = c[~v["active"][c] & (v["removed_day"][c] >= 0) & (v["removed_day"][c] <= day[vp[c]]) & ~known_gone[c]]
    return unbooked.astype(np.int64), unseen.astype(np.int64), books


def _as_booked(sim: Sim, T: Term, V: np.ndarray, books: pd.DataFrame = None, chosen: tuple = None) -> tuple[dict, dict]:
    """The household and cover (rating.codes, rating.limit_factors) that cars V of renewals issued before a loss was
    reported (_issued_before_known) are written with: each car as the books held it on the renewal's rating day, its
    expiring term's row then (`books`, from _unbooked_changes: its driver, the address, its use and mileage, its cover
    and deductibles, the policy's limits), not as the live state now has it after losses the company has not heard of
    (a loan the total loss paid off and the gap cover with it, a spare taken over as a main car, a kept wreck's cover
    run without it). What the company did learn by the renewal comes from the policy as it now stands: a car joining
    with the renewal, the household's own changes at it (against `chosen`, its terms before them: _chosen_terms), and
    a kept wreck's cover dropped once its loss was known (_salvage_at_renewal). The multi-car discount follows the
    books, or the cars written when one joins with the renewal; the occasional youthful operator surcharge is judged
    on the renewal date from the drivers listed on the books' day, as an offer's is (_occasional_youthful)."""
    v, p, drv = sim.st.v, sim.st.p, sim.pop.drv
    n = len(p["zi"])
    pol = v["pol"][V]
    d = v["primary_drv"][V]
    house = {"drv": d.astype(np.int64), "zi": np.asarray(v["zi"][V]).copy(),
             "married": (drv.marital.to_numpy()[d] == "M").astype(int), "homeowner": p["homeowner"][pol].astype(int),
             "reported_miles": v["reported_miles"][V].astype(float), "use": v["use"][V].astype(object)}
    cover = {k: np.asarray(p[k][pol]).copy() for k in ("bi_opt", "um_opt", "med_opt")}
    cover.update({k: np.asarray(v[k][V]).copy() for k in ("has_coll", "coll_ded_opt", "has_comp", "comp_ded_opt", "full_glass",
                                                         "has_rent", "rent_opt", "has_tow", "has_umpd", "has_gap")})
    on = np.zeros(len(V), dtype=bool)
    multi = np.zeros(len(V), dtype=int)
    if books is not None and len(books):
        b = books.set_index("veh")
        on = np.isin(V, b.index.to_numpy())
        rb = b.loc[V[on]]
        for k in ("drv", "zi", "married", "homeowner", "reported_miles", "use"):
            house[k][on] = rb[k].to_numpy()
        bc = _cover_of_rows(rb)
        for k in cover:
            cover[k][on] = bc[k]
        multi[on] = rb["multi_car"].to_numpy().astype(int)
        # what the company itself changes at the renewal, known on the rating day, made to the cover the books held as
        # the offer priced it (evaluate_offers, _scheduled_at_renewal): gap cover ends with a contract ended by then,
        # and a collision deductible no longer worth insuring over is stepped down on the car's value at the renewal
        Vb, pb = V[on], pol[on]
        cover["has_gap"][on] = cover["has_gap"][on] & ~_contract_ended(v, Vb, T.rate_day[pb])
        cover["coll_ded_opt"][on], cover["comp_ded_opt"][on] = _stepped_down(
            cover["has_coll"][on], cover["coll_ded_opt"][on], cover["comp_ded_opt"][on], truth.car_value(v, Vb, T.s[pb], sim.ref.cal))
    # what the company learned by the renewal: the household's own changes at it, and a kept wreck's cover dropped
    if chosen is not None:
        cars0, car0, pol0 = chosen
        _, car1, pol1 = _chosen_terms(sim, np.zeros(n, dtype=bool), cars0)
        j = pd.Index(cars0).get_indexer(V)
        at = j >= 0
        fields = {"coll": ("has_coll", "coll_ded_opt"), "comp": ("has_comp", "comp_ded_opt"), "glass": ("full_glass",),
                  "rent": ("has_rent", "rent_opt"), "tow": ("has_tow",), "umpd": ("has_umpd",), "gap": ("has_gap",),
                  "miles": ("reported_miles",), "use": ("use",)}
        for c, keys in fields.items():
            now = np.zeros(len(V), dtype=bool)
            now[at] = car0[c][j[at]] != car1[c][j[at]]
            for k in keys:
                (house if k in house else cover)[k][now] = v[k][V[now]]
        for c in ("bi_opt", "um_opt", "med_opt"):
            now = pol0[c][pol] != pol1[c][pol]
            cover[c][now] = p[c][pol[now]]
    # (a car joining with the renewal: the cars written decide the multi-car discount)
    joins = np.bincount(pol, ~on, n) > 0
    n_cars = np.bincount(pol, minlength=n)
    house["multi_car"] = np.where(joins[pol], (n_cars[pol] > 1).astype(int), multi)
    pols = np.unique(pol)
    i_of = np.full(n, -1)
    i_of[pols] = np.arange(len(pols))
    day = np.minimum(T.rate_day, T.s - 1)[pols]
    house["occasional_youthful"] = _occasional_youthful(sim, i_of, day, T.s[pols], i_of[pol], V, house["drv"])
    return house, cover


def _issued_before_known(sim: Sim, T: Term, P: np.ndarray, salvage: np.ndarray = None, rows: pd.DataFrame = None,
                         exp_term: np.ndarray = None, chosen: tuple = None) -> None:
    """A renewal is issued from the policy as the company knew it on the term's rating day. A car written off before
    the renewal took effect whose claim is reported only after that day (by the valuation date) was still on the
    policy as far as the company knew: the renewal is written with it, and with the other cars as they then stood
    (the drivers assigned to them, their multi-car discount), and billed for that. The expiring term is re-rated from
    the day after the loss only once the claim is reported, and a change it went through after the loss (another car
    replaced, say) is on the books only from then (its rows are rated on the report day, and its endorsement booked
    then): until then the books still held the car it replaced, and not the new one. So the cars written are the
    expiring term's (`rows`, by policy `exp_term`) in force on the rating day as known that day (known_in_force,
    the snapshot its offer was made from), as well as any that join the policy with the renewal, and each is written as
    those rows hold it (_as_booked: its cover, deductibles, use and mileage, its driver), with the household's own
    changes at the renewal (`chosen`, its terms before them). So is a car its owner kept after a
    total loss reported after that day (`salvage`, from _salvage_at_renewal), with its physical damage cover. Once
    the claim is reported, the term is re-rated back to its start without the lost car, or without the kept car's
    physical damage cover: its rows (which hold no lost car, so it has no exposure after the loss) are rated on the
    report day, and the difference is an endorsement effective on the term's first day, booked then
    (tables._transactions), which billing reconciles. A renewal voided because the expiring term had ended (T.voided:
    its last car written off, reported after the renewal date) has no rows: the cancellation from its first day returns
    the premium written instead. Sets T.issued (the full-term premium as written), T.adjust_day, T.adjust_reason
    and T.rate_from for those policies, and T.issued_rows."""
    v = sim.st.v
    n = len(T.s)
    on = np.zeros(n, dtype=bool)
    on[P] = True
    vp = v["pol"]
    salvage = np.zeros(0, dtype=int) if salvage is None else salvage
    wreck = np.isin(v["removal_reason"], [REMOVAL_REASONS.index("Total Loss"), REMOVAL_REASONS.index("Destroyed or Stolen")])
    lost = np.flatnonzero(on[vp] & ~v["active"] & wreck & (v["removed_day"] >= 0) & (v["removed_day"] <= T.s[vp])
                          & (v["removal_known"] > T.rate_day[vp]) & (v["removal_known"] <= sim.ref.cal.valuation_day))
    if len(lost) == 0 and len(salvage) == 0:
        return
    pols = np.unique(np.r_[vp[lost], vp[salvage]])
    mine = np.zeros(n, dtype=bool)
    mine[pols] = True
    kept = np.flatnonzero(mine[vp] & v["active"] & (v["added_day"] <= T.s[vp]))
    # the cars on the books on the rating day: a car that came in a change the books learned of only from the report
    # is not on the renewal as issued (unbooked), and the car it replaced, or any other gone in such a change, still is
    # (unseen). The day is the one before the renewal for one rated on its first day (the expiring term ends then)
    unbooked, unseen, books = _unbooked_changes(sim, T, pols, kept, lost, rows, exp_term)
    kept = np.setdiff1d(kept, unbooked)
    # the policy as issued: the cars on the books (the lost cars back on it, with their drivers, and the kept wrecks still
    # with their physical damage cover) each as the books held it, rated on the renewal date with the records known on
    # the rating day
    V = np.r_[kept, lost, unseen]
    p_ = vp[V]
    s = T.s[p_]
    house, cover = _as_booked(sim, T, V, books, chosen)
    points, _, acc = sim.recs.for_rows(house["drv"], s, T.rate_day[p_])
    prem, cd, _ = _premium(sim, V, s, s, points, acc, T.tenure[p_], T.ty[p_], household=house, cover=cover)
    # the term's first rows as written (superseded at once, from its first day, once the report came): what an offer
    # made before the report saw (evaluate_offers), never published. A voided renewal's run, as far as the company
    # knew, until the report
    T.issued_rows = pd.DataFrame(dict(
        term=T.term_of_pol[p_], pol=p_, veh=V, drv=house["drv"], s=s, x=s,
        gone_known=np.where(T.voided[p_], T.cancel_known[p_], -1), rated_on=T.rate_day[p_],
        issued=True,
        zi=house["zi"], married=cd["married"], homeowner=cd["homeowner"], multi_car=cd["multi_car"],
        occasional_youthful=cd["occasional_youthful"], reported_miles=house["reported_miles"], use=house["use"],
        bi_opt=cover["bi_opt"], um_opt=cover["um_opt"], med_opt=cover["med_opt"],
        coll_ded=np.where(cover["has_coll"], np.array(C.COLL_DEDUCTIBLES)[cover["coll_ded_opt"]], 0),
        comp_ded=np.where(cover["has_comp"], np.array(C.COMP_DEDUCTIBLES)[cover["comp_ded_opt"]], 0),
        full_glass=cover["full_glass"], rent_opt=np.where(cover["has_rent"], cover["rent_opt"], -1), has_tow=cover["has_tow"],
        has_umpd=cover["has_umpd"] & ~cover["has_coll"], has_gap=cover["has_gap"],
        **{f"prem_{c}": prem[c] for c in C.COVERAGES}))
    # the renewal as it runs: the kept wrecks without physical damage cover (what the books held is kept for a renewal
    # after it, made before the report too: _salvage_at_renewal)
    if getattr(sim, "held_cover", None) is not None and len(salvage):
        sim.held_cover.append(pd.DataFrame({"car": salvage.astype(np.int64), **{c: v[c][salvage].copy() for c in PHYSICAL_DAMAGE}}))
    for c in PHYSICAL_DAMAGE:
        v[c][salvage] = False
    T.issued[pols] = np.bincount(p_, sum(prem.values()), n)[pols]
    known = np.full(n, -1)
    np.maximum.at(known, vp[lost], v["removal_known"][lost])
    np.maximum.at(known, vp[salvage], v["salvage_known"][salvage])
    adjusted = pols[~T.voided[pols]]
    T.adjust_day[adjusted] = known[adjusted]
    T.rate_from[adjusted] = np.maximum(T.rate_from[adjusted], known[adjusted])
    why = pd.Series(np.r_["Vehicle Removed (" + np.array(REMOVAL_REASONS, dtype=object)[v["removal_reason"][lost]] + ")",
                          np.full(len(salvage), SALVAGE_ADJUSTMENT, dtype=object)]).groupby(np.r_[vp[lost], vp[salvage]]).agg(
        lambda x: "; ".join(dict.fromkeys(x)))
    T.adjust_reason[adjusted] = why.reindex(adjusted).to_numpy()


# ----------------------------------------------------------------------------------------- one term
def _simulate_term(sim: Sim, T: Term, P: np.ndarray, events: pd.DataFrame) -> pd.DataFrame:
    """Simulate one term of policies P, endorsement period by endorsement period. Returns its risk rows."""
    st, p = sim.st, sim.st.p
    n = len(T.s)
    clock = T.s.copy()
    in_prog = P.copy()
    reason_now = np.full(n, "", dtype=object)          # what changed at the clock, for rows starting there
    out = []
    ev = events
    while len(in_prog):
        live = np.zeros(n, dtype=bool)
        live[in_prog] = True
        nb = T.x_pol.copy()                             # next boundary: the next change, or the end of the term
        # a change that could not happen as the policy now stands (a trade of a car already gone, a sale from a
        # one-car household, a teenager whose parents are too young) is dropped before it can end a period: a
        # period ends only at a change the policy records
        ev = ev[_feasible(sim, T, ev)]
        upcoming = ev[live[ev.pol.to_numpy()]]
        # a death due of a household's only driver ends the policy that day (rentals stop then)
        d_act = sim.pop.drv.active.to_numpy()
        n_drv_on = np.bincount(sim.pop.drv.pol.to_numpy()[d_act], minlength=n)
        dies = upcoming[(upcoming.kind.to_numpy() == LEAVE) & (upcoming.extra.to_numpy() == 4)]
        dies = dies[n_drv_on[dies.pol.to_numpy()] == 1]
        T.death_end = np.full(n, np.iinfo(np.int64).max // 4)
        np.minimum.at(T.death_end, dies.pol.to_numpy(), dies.day.to_numpy())
        # (and one already developed, from a loss late last term, is cut short too)
        sim.dev.stop_rentals(dies.pol.to_numpy(), dies.day.to_numpy())
        if sim.warm is not None:
            sim.warm.dev.stop_rentals(dies.pol.to_numpy(), dies.day.to_numpy() + sim.warm.off)
        np.minimum.at(nb, upcoming.pol.to_numpy(), upcoming.day.to_numpy())
        v = st.v
        V = np.flatnonzero(v["active"] & live[v["pol"]] & (v["added_day"] <= clock[v["pol"]]))
        a, why = clock[v["pol"][V]], reason_now[v["pol"][V]]
        started = np.zeros(n, dtype=bool)
        ran = np.zeros(n, dtype=bool)                   # a row of the policy runs to its boundary
        while len(V):
            # a policy's rows are rated in date order, so a replacement car joining later in the term is rated
            # knowing the claims of cars that joined before it
            vpol = st.v["pol"][V]                       # (vehicle arrays grow as replacements are added)
            first_a = np.full(n, np.iinfo(np.int64).max)
            np.minimum.at(first_a, vpol, a)
            now = a == first_a[vpol]
            # a crash death can cut a policy's rows only in the batch that starts its period (simulate._crash_deaths)
            fresh = ~started[vpol[now]]
            Vn, an, whyn, arrivals = _simulate_rows(sim, T, V[now], a[now], why[now], nb, out, fresh)
            started[vpol[now]] = True
            if len(Vn):
                # a replacement for a car written off joins in the period: who has a car of their own is known again
                # before it is rated (a young driver whose car was lost has none: the occasional youthful surcharge)
                _refresh_usage(sim)
            V, a, why = np.r_[V[~now], Vn], np.r_[a[~now], an], np.r_[why[~now], whyn]
            ev = _events(ev, arrivals)
            r_ = out[-1]
            ran[r_.pol.to_numpy()[r_.end_kind.to_numpy() != END_GONE]] = True
            # a policy whose cars all left in the period (a replacement on its way) has no row running to its
            # boundary yet: if a change to a car now gone set that boundary, the boundary moves to the next change
            # that can still happen, so the replacement's row does not end at a change that does not happen
            loose = live & ~ran
            if loose.any() and len(ev):
                ev = ev[_feasible(sim, T, ev) | ~loose[ev.pol.to_numpy()]]
                up = ev[loose[ev.pol.to_numpy()]]
                again = T.x_pol.copy()
                np.minimum.at(again, up.pol.to_numpy(), up.day.to_numpy())
                nb[loose] = again[loose]

        # a policy whose last car has gone, with no replacement coming, is cancelled the day it went; so is one
        # whose replacement will not come before its renewal can be offered (as _simulate_rows decides for a household
        # left with no car: there would be nothing on the policy to renew). Losing its last car can take more than
        # one period (a car written off while another was left, then that one), so it is judged here again
        v = st.v
        has_car = np.bincount(v["pol"][v["active"]], minlength=n) > 0
        arr = ev[ev.kind.to_numpy() == ARRIVAL]
        ap = arr.pol.to_numpy()
        # (in time to be on the renewal offer; or no offer is to be made in the extract: the term is ending for another
        # reason, or its renewal could only be offered after the valuation date. A term cut at the valuation date still
        # gets its renewal offer if that falls by then, so a replacement due after it does not keep the policy)
        early = ((arr.day.to_numpy() < T.e[ap] - C.RENEWAL_OFFER_LEAD_DAYS[1]) | (T.cancel_day[ap] >= 0)
                 | (T.e[ap] - C.RENEWAL_OFFER_LEAD_DAYS[0] > sim.ref.cal.valuation_day))
        has_car[ap[early]] = True
        # (unless it went the day after the valuation date, or the company does not yet know: a car written off is
        # known from the claim's first notice; the cancellation is then backdated to the day it went)
        empty = in_prog[~has_car[in_prog] & (T.last_gone[in_prog] >= 0) & (T.last_gone[in_prog] <= sim.ref.cal.valuation_day)
                        & (T.last_known[in_prog] <= sim.ref.cal.valuation_day)]
        # an insured killed in the crash that took the last car is dead by then: the death is recorded first (a named
        # insured with no spouse to take over ends the policy as a death), and the policy cancelled after it
        dead = ev[np.isin(ev.pol.to_numpy(), empty) & (ev.kind.to_numpy() == LEAVE) & (ev.extra.to_numpy() == CRASH_DEATH)]
        if len(dead):
            was = T.cancel_day.copy()
            _apply_events(sim, T, dead.assign(day=np.minimum(dead.day.to_numpy(), T.last_gone[dead.pol.to_numpy()])))
            ev = ev.drop(index=dead.index)
            empty = empty[T.cancel_day[empty] == was[empty]]      # not those the death has just ended
        _cancel(T, empty, T.last_gone[empty], "Insured Request")
        T.cancel_known[empty] = T.last_known[empty]
        live[empty] = False
        ev = ev[live[ev.pol.to_numpy()] | (ev.day.to_numpy() > nb[ev.pol.to_numpy()])]

        # apply the changes falling on each policy's boundary
        pe = ev.pol.to_numpy()
        due = live[pe] & (ev.day.to_numpy() == nb[pe]) & (nb[pe] < T.x_pol[pe])
        labels = _apply_events(sim, T, ev[due])
        changed = np.fromiter(labels.keys(), dtype=int, count=len(labels))
        # a change revises a pending renewal the day it is known: a write-off's removal, backdated to the day after the
        # loss, once the claim is reported (and the policy's other changes until then wait for it); one known only
        # after the renewal takes effect does not revise it (the renewal is adjusted then, run)
        sim.last_change[changed] = np.maximum(sim.last_change[changed], revision_day(nb[changed], T.rate_from[changed], T.e[changed]))
        ev = ev[~due & (live[pe] | (ev.kind.to_numpy() == ARRIVAL))]
        reason_now[:] = ""
        for pol, lab in labels.items():
            reason_now[pol] = "; ".join(dict.fromkeys(lab))
        if labels:
            _refresh_usage(sim, nb)
        clock[in_prog] = np.minimum(nb[in_prog], T.x_pol[in_prog])
        in_prog = in_prog[clock[in_prog] < T.x_pol[in_prog]]
        ev = ev[np.isin(ev.pol.to_numpy(), in_prog)]

    rows = pd.concat(out, ignore_index=True)
    pol, x, a = rows.pol.to_numpy(), rows.x.to_numpy(), rows.s.to_numpy()
    span = T.e[pol] - T.s[pol]
    cancelled = T.cancel_day[pol] >= 0
    # rows ending at a change that turned out to be a cancellation are cancelled like any other
    ran = (rows.end_kind.to_numpy() == END_RAN) | ((rows.end_kind.to_numpy() == END_ENDORSED) & cancelled & (x == T.cancel_day[pol]))
    # a car destroyed on the valuation date leaves the day after it, and a car written off whose claim is not yet
    # reported is not yet known to have gone: its row still runs
    ran |= (rows.end_kind.to_numpy() == END_GONE) & ((x > sim.ref.cal.valuation_day)
                                                     | (rows.gone_known.to_numpy() > sim.ref.cal.valuation_day))
    rows["end_kind"] = np.where(ran, END_RAN, rows.end_kind)
    sched = np.where(ran, T.e[pol], x)                  # cover as written, before any cancellation
    return rows.assign(
        sched=sched, earned_exposure=(x - np.maximum(a, 0)) / 365.25, earned_share=(x - np.maximum(a, 0)) / span,
        written_share=(sched - a) / span, return_share=(sched - x) * cancelled / span,
        before_share=(np.minimum(x, 0) - np.minimum(a, 0)) / span, at_start=a == T.s[pol])


def _simulate_rows(sim: Sim, T: Term, V, a, why, nb, out: list, fresh=None):
    """Rate vehicles V from day a and simulate their losses up to their policy's next boundary. Appends risk
    rows to `out`. Returns the replacements that arrive before the boundary (to simulate next), and as events the
    replacements arriving later in the term and the insureds killed in a crash (_crash_deaths, which can bring a
    policy's boundary forward in `nb`). fresh: the vehicle's policy has no other rows yet in this period."""
    st, cal, R, p, v = sim.st, sim.ref.cal, sim.R, sim.st.p, sim.st.v
    drv = sim.pop.drv
    vp = v["pol"][V]
    b = nb[vp]
    dr = v["primary_drv"][V]
    # a change is rated with what is known that day (a write-off's removal, backdated, once the company knows of it).
    # A term's first rows re-rated back to its start on a later report (_issued_before_known) keep the driving record
    # as known when the term was rated: the adjustment changes only what the report concerns (the car, or its cover)
    asof = np.where(a == T.s[vp], np.maximum(T.rate_day[vp], T.rate_from[vp]), np.maximum(a, T.rate_from[vp]))
    points, _, acc = sim.recs.for_rows(dr, a, np.where(a == T.s[vp], T.rate_day[vp], asof))
    prem, cd, fair = _premium(sim, V, a, T.s[vp], points, acc, T.tenure[vp], T.ty[vp])
    ctx = truth.context(st, cal, V, a, b)
    watched = np.where(v["tele_on"][V], telematics.BEHAVIOUR_FACTOR, 1.0)     # drivers take more care while monitored
    for k_ in ("AF_MV", "AF_SV"):
        ctx["rate"][k_] = ctx["rate"][k_] * watched
    # a car its owner kept after a total loss earlier in the term is on a salvage certificate: not driven, no losses
    # (and a car lost in a claim the company will not hear of by the valuation date is still insured, as far as it
    # knows, but has no further losses)
    salvaged = (v["salvage_day"][V] >= T.s[vp]) | v["lost_unknown"][V]
    for k_ in ctx["rate"]:
        ctx["rate"][k_] = ctx["rate"][k_] * ~salvaged
    ctx["idle"] = salvaged                              # (nor is it out in a storm's path)
    row_ids = sim.n_rows + np.arange(len(V))
    sim.n_rows += len(V)
    # the part of these rows before the start first (the warm-up): a repair under way on the start date keeps the car
    # off the road into the extract. (Every loss simulated below is on or after the start, so the part before it ends
    # at the boundary or the start, whatever cuts the rows short later)
    if sim.warm is not None:
        _warm_up(sim, T, V, a, b, row_ids, watched)
    ctx["off_until"] = v["shop_until"][V]               # in the shop for an earlier paid repair: no driving loss
    occ, feat, wrecks, deaths, sim.n_occ = truth.simulate(ctx, st, cal, R, sim.n_occ, sim.R_fault, sim.R_repair, sim.R_side)
    occ["notice"] = _first_notices(sim, cal, occ)
    occ, feat, stop_day, how, stop_occ = _stop_at_total_loss(occ, feat, wrecks, len(V))
    # when the company knows a car has gone: from the claim's first notice when the loss is claimed here (a total
    # loss, or a wreck with any claim on the policy), otherwise from the day after it (the customer takes it off)
    # (claimed here: a total loss, or a wreck with a physical damage, rental or towing claim, all opened at first
    # notice; a wreck with only liability claims is the customer taking the car off)
    pd_feat = feat.occ.to_numpy()[np.isin(feat.cvg.to_numpy(), ["COLL", "COMP", "RENT", "TOW", "UMPD", "GAP"])]
    claimed = (how == 1) | ((how == 2) & np.isin(stop_occ, pd_feat))
    # A customer who takes a wrecked car off the policy says what happened to it, and a family reports a death in a
    # crash: when the crash has a claim on the policy, that call is the company's first notice of it, however much
    # later the other party presents a claim (claims.Development.add opens a coverage that day: `told`)
    told = (how == 2) & (stop_occ >= 0) & ~claimed
    calls = [pd.Series(stop_day[told] + 1, index=stop_occ[told])]
    if len(deaths):
        calls.append(pd.Series((deaths.day.to_numpy() + 1 + deaths.death_delay.to_numpy()).astype(np.int64), index=deaths.occ.to_numpy()))
    call = pd.concat(calls).groupby(level=0).min()
    if len(occ):
        by = occ.occ.map(call)
        occ["told"] = by.notna().to_numpy()
        occ["notice"] = np.where(occ.told.to_numpy(), np.minimum(occ.notice.to_numpy(), by.fillna(0).to_numpy()), occ.notice.to_numpy()).astype(np.int64)
    notice = pd.Series(occ.notice.to_numpy(), index=occ.occ.to_numpy())
    known = np.where(claimed, np.maximum(notice.reindex(stop_occ).fillna(-1).to_numpy().astype(np.int64), stop_day + 1),
                     stop_day + 1)
    fresh = np.ones(len(V), dtype=bool) if fresh is None else fresh
    occ, feat, stop_day, how, b, died = _crash_deaths(T, st.p["ni_drv"], vp, b, nb, fresh, occ, feat, deaths, stop_day, how)
    occ, feat, stop_day, how, b, removed = _cut_at_removal(T, V, vp, b, nb, fresh, occ, feat, stop_day, how, known,
                                                           cal.valuation_day)
    died = _events(died, removed)
    feat = _rentals_until_death(T, vp, occ, feat)
    _note_repairs(v, V, occ, feat)                  # the car's later rows know it is in the shop
    # a car lost in a claim not reported by the valuation date stays on the policy: the company does not know
    unknown = (stop_day >= 0) & (known > cal.valuation_day)
    v["lost_unknown"][V[unknown]] = True
    stop_day, how = np.where(unknown, -1, stop_day), np.where(unknown, 0, how)
    gone = stop_day >= 0
    x = np.where(gone, stop_day + 1, b)
    truth.set_window(ctx, cal, a, x)
    exp_loss = truth.expected(ctx, cal)
    sim.assign.add(V, a, dr, v["zi"][V])           # who drives the car, and where it is kept, from day a
    out.append(pd.DataFrame(dict(
        row=row_ids, term=T.term_of_pol[vp], pol=vp, veh=V, drv=dr, s=a, x=x, gone_known=np.where(gone, known, -1),
        end_kind=np.where(gone, END_GONE, np.where(b < T.x_pol[vp], END_ENDORSED, END_RAN)),
        zi=v["zi"][V], rated_on=asof, reason=why, driver_age=cal.age(a, drv.dob_day.to_numpy()[dr]),
        violation_points=points, at_fault_accidents=acc, tenure_years=T.tenure[vp],
        class_code=cd["class"], score_tier=cd["score_tier"], good_student=cd["good_student"],
        homeowner=cd["homeowner"], married=cd["married"], acv=ctx["acv"], multi_car=cd["multi_car"],
        reported_miles=v["reported_miles"][V], use=v["use"][V], parking=v["parking"][V], true_miles=v["true_miles"][V],
        multi_policy=cd["multi_policy"], paid_in_full=cd["paid_in_full"], inexperienced=cd["inexperienced"],
        occasional_youthful=cd["occasional_youthful"], bi_opt=p["bi_opt"][vp], um_opt=p["um_opt"][vp], med_opt=p["med_opt"][vp],
        coll_ded=np.where(v["has_coll"][V], np.array(C.COLL_DEDUCTIBLES)[v["coll_ded_opt"][V]], 0),
        comp_ded=np.where(v["has_comp"][V], np.array(C.COMP_DEDUCTIBLES)[v["comp_ded_opt"][V]], 0),
        full_glass=v["full_glass"][V], rent_opt=np.where(v["has_rent"][V], v["rent_opt"][V], -1), has_tow=v["has_tow"][V],
        has_umpd=v["has_umpd"][V] & ~v["has_coll"][V], has_gap=v["has_gap"][V], tele_on=v["tele_on"][V], tele_disc=v["tele_disc"][V],
        **{f"prem_{c}": prem[c] for c in C.COVERAGES}, **{f"exp_{c}": exp_loss[c] for c in C.COVERAGES}, fair=fair)))

    # cars destroyed or stolen leave the policy; most households replace them. Decided before the claims are developed:
    # a total loss settled in cash pays the sales tax and title fees on a replacement bought within 30 days
    # (claims._schedule), so the claim needs the day the replacement is bought
    old, left = V[gone], x[gone]
    op = vp[gone]
    seen = known[gone]                          # the day the company knew (its removal is backdated to `left`)
    replace, buy = np.zeros(0, dtype=bool), np.zeros(0, dtype=np.int64)
    if len(old):
        _settle_buyouts(sim, old, left)
        st.retire(old, left, np.where(how[gone] == 1, REMOVAL_REASONS.index("Total Loss"), REMOVAL_REASONS.index("Destroyed or Stolen")),
                  known=seen)
        np.maximum.at(T.last_gone, op, left)
        np.maximum.at(T.last_known, op, seen)
        # the policy's next rows are rated no earlier than the removal is known (a car added the same day, say)
        np.maximum.at(T.rate_from, op, np.where(seen > left, seen, -10 ** 9))
        # a pending renewal is revised once the removal is known; one not known before the renewal takes effect does
        # not revise it (nor hide an earlier change that does)
        np.maximum.at(sim.last_change, op, np.where(seen <= T.e[op], np.maximum(left, seen), -10 ** 9))
        replace = R.random(len(old)) < np.where(p["n_veh"][op] > 1, C.P_REPLACE_AFTER_TOTAL_LOSS["multi"],
                                                 C.P_REPLACE_AFTER_TOTAL_LOSS["single"])
        # (a replacement is put on the policy once the loss has been reported)
        buy = np.maximum(left + population.draw_lag(R, len(old), **C.TOTAL_LOSS_REPLACEMENT_DELAY), seen)
        # a household left with no car that will not have its replacement before the renewal is offered cancels the
        # policy instead (and insures the next car when it buys it): there is nothing on the policy to renew
        no_car = np.bincount(v["pol"][v["active"]], minlength=len(p["zi"]))[op] == 0
        replace &= ~(no_car & (buy >= T.e[op] - C.RENEWAL_OFFER_LEAD_DAYS[1]))

    if len(occ):
        bought = np.full(len(V), claims.NO_DAY, dtype=np.int64)
        bought[np.flatnonzero(gone)[replace]] = buy[replace]
        occ["replaced_day"] = bought[occ.vrow.to_numpy().astype(int)]
        occ["tax_rate"] = truth.sales_tax_rate(sim.ref.zips.region.to_numpy()[v["zi"][occ.veh.to_numpy()]])
        # at the loss: a lender is paid off on a total loss, what it is owed that day (claims._schedule)
        occ["ownership"], occ["loan_balance"] = _lender_interest(sim, occ, feat)
        kept = occ.occ.isin(feat.occ[feat.retained.to_numpy().astype(bool)])
        v["salvage_title"][V[occ.vrow[kept].to_numpy()]] = True      # owner kept a paid total loss
        v["salvage_day"][V[occ.vrow[kept].to_numpy()]] = occ.day[kept].to_numpy()
        # (which the company learns of at the claim's first notice: _salvage_at_renewal), revising a pending renewal
        # then, as a car written off does; one known only after the renewal takes effect adjusts it instead
        v["salvage_known"][V[occ.vrow[kept].to_numpy()]] = occ.notice[kept].to_numpy()
        kp, kn = occ.pol[kept].to_numpy(), occ.notice[kept].to_numpy()
        np.maximum.at(sim.last_change, kp, np.where(kn <= T.e[kp], kn, -10 ** 9))
        v["ownership"][V[occ.vrow[kept].to_numpy()]] = "Owned"        # the settlement paid off any loan or lease on it
        occ["term"] = T.term_of_pol[occ.pol.to_numpy()]
        occ["row"] = row_ids[occ.pop("vrow").to_numpy()]
        # a loss while the policy stood cancelled for non-payment, before it was reinstated: the claim can be reported
        # and set up, but nothing is paid on it until the reinstatement restores the cover (claims.Development: `hold`)
        lapse, back = T.lapse_day[occ.pol.to_numpy()], T.back_day[occ.pol.to_numpy()]
        occ["hold"] = np.where((lapse >= 0) & (occ.day.to_numpy() >= lapse) & (occ.day.to_numpy() < back), back, claims.NO_DAY)
        occ = sim.dev.add(occ, feat)
        _note_claims(sim, occ)

    none = np.zeros(0, dtype=int)
    if len(old) == 0:
        return none, none, np.zeros(0, dtype=object), died
    now = replace & (buy < b[gone])
    later = replace & ~now & (buy < T.x_pol[op])
    after = replace & ~now & ~later & (T.cancel_day[op] < 0) & (T.x_pol[op] == T.e[op])
    np.subtract.at(p["n_veh"], op, 1)          # one car fewer until a replacement arrives (multi-car status follows)
    sim.pending, sim.pending_day = np.r_[sim.pending, old[after]], np.r_[sim.pending_day, buy[after]]
    arrivals = pd.DataFrame(dict(pol=op[later], day=buy[later], kind=ARRIVAL, target=old[later], extra=-1))
    first_new = len(v["pol"])
    if now.any():
        st.add_replacements(old[now], _draw_replacements(sim, old[now], buy[now]))
        np.add.at(p["n_veh"], op[now], 1)
        np.maximum.at(sim.last_change, op[now], buy[now])
    Vn = np.arange(first_new, len(st.v["pol"]))
    return Vn, st.v["added_day"][Vn], np.full(len(Vn), CHANGE_REASONS[ARRIVAL], dtype=object), _events(arrivals, died)


def _note_repairs(v: dict, V, occ: pd.DataFrame, feat: pd.DataFrame, shift: int = 0) -> None:
    """Record until when each car is in the shop (v["shop_until"]): for every paid repair among the losses kept
    (feat.repair_days, truth.simulate), its loss day plus the repair days. The car's later rows, in this term or
    the next, have no driving loss until then (truth.off_the_road). `shift` moves the days to the extract's
    calendar (the warm-up's losses are dated on its own)."""
    if len(feat) == 0 or "repair_days" not in feat:
        return
    r = feat[feat.repair_days.to_numpy() > 0]
    if len(r) == 0:
        return
    o = occ.set_index("occ")
    car = np.asarray(V)[o.vrow.reindex(r.occ).to_numpy().astype(int)]
    back = o.day.reindex(r.occ).to_numpy() + np.ceil(r.repair_days.to_numpy()) + shift
    np.maximum.at(v["shop_until"], car, back.astype(np.int64))


def _lender_interest(sim: Sim, occ: pd.DataFrame, feat: pd.DataFrame) -> tuple[np.ndarray, np.ndarray]:
    """How each loss's car is held on the loss day and what its lender or lessor is then owed (truth.loan_balance).
    A loan is recorded as paid off only at a renewal, so a financed car can be lost after its last instalment and
    before that: nothing (or less than the least a claim pays) is owed, the lender confirms it holds no lien, and the
    loss is settled with the owner. When that loss writes the car off, the vehicle's record is corrected to owned."""
    v = sim.st.v
    car, day = occ.veh.to_numpy(), occ.day.to_numpy()
    owed = truth.loan_balance(v, car, day, sim.ref.cal)
    held = v["ownership"][car].astype(object)
    lost = occ.occ.isin(feat.occ[feat.total.to_numpy().astype(bool)]).to_numpy() if len(feat) else np.zeros(len(occ), dtype=bool)
    # a lease bought out by the loss day (_lease_ends; recorded at the next renewal): the lessor's interest has ended.
    # Bought with cash, the car is the insured's own; with a loan, the new lender is owed what is left of it. A total
    # loss records the buyout then
    # (truth.loan_balance already owes what a buyout leaves: nothing, or the new loan's balance)
    bought = (held == "Leased") & np.isin(v["lease_end"][car], [truth.LEASE_BOUGHT, truth.LEASE_BOUGHT_LOAN]) \
        & (day >= v["lease_until"][car])
    on_loan = bought & (v["lease_end"][car] == truth.LEASE_BOUGHT_LOAN)
    held = np.where(bought, np.where(on_loan, "Financed", "Owned"), held).astype(object)
    _record_buyouts(sim, np.unique(car[bought & lost]))
    clear = (held == "Financed") & (owed < C.MIN_CLAIM_PAYMENT)
    v["ownership"][car[clear & lost]] = "Owned"
    v["has_gap"][car[clear & lost]] = False
    return np.where(clear, "Owned", held), np.where(clear, 0.0, owed)


def _rentals_until_death(T: Term, vp, occ: pd.DataFrame, feat: pd.DataFrame) -> pd.DataFrame:
    """A rental for a crash ends when the household's only driver dies (T.death_end: the day a death is due that
    leaves no driver, ending the policy): it is paid for the days until then, and not at all if that is the day
    of the loss."""
    end = getattr(T, "death_end", None)
    if end is None or len(feat) == 0 or "rent_days" not in feat:
        return feat
    r = np.flatnonzero(feat.cvg.to_numpy() == "RENT")
    if len(r) == 0:
        return feat
    o = occ.set_index("occ")
    fo = feat.occ.to_numpy()[r]
    left = end[vp[o.vrow.reindex(fo).to_numpy().astype(int)]] - o.day.reindex(fo).to_numpy()
    days = feat.rent_days.to_numpy().astype(float)[r]
    short = left < days
    if not short.any():
        return feat
    feat = feat.copy()
    share = np.where(short, np.clip(left, 0, None) / np.maximum(days, 1), 1.0)
    for col in ("gross", "paid", "subro"):
        if col in feat:
            vals = feat[col].to_numpy().astype(float).copy()
            vals[r] = vals[r] * share
            feat[col] = vals
    rd = feat.rent_days.to_numpy().astype(float).copy()
    rd[r] = np.where(short, np.clip(left, 0, None), rd[r])
    feat["rent_days"] = rd
    gone = np.zeros(len(feat), dtype=bool)
    gone[r[short & (left <= 0)]] = True
    return feat[~gone].reset_index(drop=True)


def _cut_rows(T: Term, vp, b, nb, occ, feat, stop_day, how, cut, crash=None, who=None):
    """End the period of the policies with cut[pol] >= 0 on that day: their rows in this batch end there, nothing on
    them from that day is kept (it is simulated again in the next period), a car's loss after it no longer ends the
    car, and the policy's next boundary is that day. With crash and who (per policy: the crash day and the set of
    (policy, driver) keys killed), the dead's own driving after the crash is dropped too."""
    op = vp[occ.vrow.to_numpy().astype(int)]
    oday = occ.day.to_numpy()
    drop = (cut[op] >= 0) & (oday >= cut[op])
    if crash is not None:
        key = lambda q, w: q.astype(np.int64) * (1 << 32) + w.astype(np.int64)
        drop |= (cut[op] >= 0) & np.isin(key(op, occ.drv.to_numpy()), who) & (oday > crash[op])
    occ = occ[~drop].reset_index(drop=True)
    feat = feat[feat.occ.isin(occ.occ)].reset_index(drop=True)
    vc = cut[vp]
    late = (vc >= 0) & (stop_day >= vc)
    stop_day, how = np.where(late, -1, stop_day), np.where(late, 0, how)
    b = np.where(vc >= 0, np.minimum(b, vc), b)
    pol = np.flatnonzero(cut >= 0)
    np.minimum.at(nb, pol, cut[pol])
    return occ, feat, stop_day, how, b


def _cut_at_removal(T: Term, V, vp, b, nb, fresh, occ, feat, stop_day, how, known=None, v_day=None):
    """A car destroyed or stolen leaves the policy the day after the loss, and the policy records its removal that
    day (a SELL event marked WRECKED): the policy's other cars are re-rated from then, so a multi-car discount ends
    with the car it depended on. Only in the batch that starts the policy's period (where all its cars are), and
    before the period's end. `known`: the day the company knew the car had gone (a company total loss from the
    claim's first notice); a removal not known by the valuation date `v_day` is not made (the company still has the
    car on the policy), and the re-rated period is rated no earlier than the day it was known (T.rate_from).
    Returns (occ, feat, stop_day, how, boundary per vehicle, the removal events)."""
    none = pd.DataFrame(columns=EVENT_COLUMNS)
    known = stop_day + 1 if known is None else known
    seen = np.ones(len(stop_day), dtype=bool) if v_day is None else known <= v_day
    gone = np.flatnonzero((stop_day >= 0) & fresh & seen)
    if len(gone) == 0:
        return occ, feat, stop_day, how, b, none
    n = len(T.s)
    left = stop_day[gone] + 1
    cut = np.full(n, np.iinfo(np.int64).max)
    np.minimum.at(cut, vp[gone], left)
    # the policy keeps another car past that day (not one lost the same day), within its period
    stays = (stop_day < 0) | (stop_day + 1 > cut[vp])
    keeps = np.bincount(vp[stays], minlength=n) > 0
    pol = np.unique(vp[gone])
    pol = pol[keeps[pol] & (cut[pol] <= nb[pol]) & (cut[pol] < T.x_pol[pol])]     # (on the boundary: it is the change there)
    if len(pol) == 0:
        return occ, feat, stop_day, how, b, none
    c = np.full(n, -1, dtype=np.int64)
    c[pol] = cut[pol]
    if getattr(T, "rate_from", None) is not None:      # (only the removal the period ends at: a later loss is simulated again)
        at_cut = np.isin(vp[gone], pol) & (left == cut[vp[gone]])
        np.maximum.at(T.rate_from, vp[gone], np.where(at_cut, known[gone], -10 ** 9))
    occ, feat, stop_day, how, b = _cut_rows(T, vp, b, nb, occ, feat, stop_day, how, c)
    first = pd.Series(V[gone], index=vp[gone]).groupby(level=0).first().reindex(pol).to_numpy()
    return occ, feat, stop_day, how, b, pd.DataFrame(dict(pol=pol, day=c[pol], kind=SELL, target=first, extra=WRECKED))


def _feasible(sim: Sim, T: Term, ev: pd.DataFrame) -> np.ndarray:
    """Which scheduled changes could happen as the policy now stands (the guards of _apply_events): a trade or sale
    of a car still on the policy (a sale only from a household with another car), a driver still on it leaving (a
    divorce only from a spouse), a marriage of a named insured not married, a teenager old enough given the
    parents' ages, a car added to a policy with fewer than four."""
    if len(ev) == 0:
        return np.ones(0, dtype=bool)
    v, drv, p = sim.st.v, sim.pop.drv, sim.st.p
    kind, pol, tgt, extra, day = (ev[c].to_numpy() for c in ("kind", "pol", "target", "extra", "day"))
    n_cars = np.bincount(v["pol"][v["active"]], minlength=len(T.s))
    ok = np.ones(len(ev), dtype=bool)
    car = np.clip(tgt, 0, len(v["pol"]) - 1)
    person = np.clip(tgt, 0, len(drv) - 1)
    ok[kind == TRADE] = v["active"][car[kind == TRADE]]
    m = (kind == SELL) & (extra != WRECKED)
    ok[m] = v["active"][car[m]] & (n_cars[pol[m]] >= 2)
    m = kind == LEAVE
    ok[m] = drv.active.to_numpy()[person[m]] & ((extra[m] != 3) | (drv.role.to_numpy()[person[m]] == 1))
    m = kind == MARRY
    ok[m] = drv.marital.to_numpy()[p["ni_drv"][pol[m]]] != "M"
    m = kind == TEEN
    if m.any():
        ok[m] = (day[m] - _youngest_parent_dob(sim, pol[m])) / 365.25 - 18 >= 16
    m = kind == ADD
    ok[m] = n_cars[pol[m]] < 4
    return ok


def _crash_deaths(T: Term, ni, vp, b, nb, fresh, occ, feat, deaths, stop_day, how):
    """Listed drivers killed in a crash (truth.simulate), at the wheel or riding along, leave the policy as a death
    does (a LEAVE event, code 4: a surviving spouse takes the policy over, or it is cancelled; their cars pass to
    others), the day after they die: the day of the crash or up to a month later. They drive no more after the
    crash, and the policy's rows end on the day they leave, so the rest of the period is rated and simulated without
    them. A fatal crash counts only if it happened (not after its car was destroyed), in the batch that starts the
    policy's period, and before the term's last day; otherwise it leaves its victims badly hurt instead. One fatal
    crash per policy and period, with all its dead. Returns (occ, feat, stop_day, how, boundary per vehicle, LEAVE
    events)."""
    none = pd.DataFrame(columns=EVENT_COLUMNS)
    if len(deaths) == 0:
        return occ, feat, stop_day, how, b, none
    d = deaths.sort_values(["pol", "day", "occ"], kind="stable")
    vr, day, pol = d.vrow.to_numpy().astype(int), d.day.to_numpy().astype(np.int64), d.pol.to_numpy().astype(int)
    sd = stop_day[vr]
    leave = np.minimum.reduce([day + 1 + d.death_delay.to_numpy().astype(np.int64), b[vr], T.x_pol[pol] - 1])
    ok = ((sd < 0) | (day < sd) | d.occ.isin(occ.occ).to_numpy()) & fresh[vr] & (leave >= day + 1)
    first = d[ok].drop_duplicates("pol").set_index("pol").occ      # the first fatal crash of each policy, with all its dead
    ok &= d.occ.to_numpy() == pd.Series(pol).map(first).fillna(-1).to_numpy()
    if "death" in feat:                                   # crashes that did not kill: badly hurt instead
        feat = feat.assign(death=feat.death.to_numpy().astype(bool) & feat.occ.isin(d.occ[ok]).to_numpy())
    if not ok.any():
        return occ, feat, stop_day, how, b, none
    occ = occ.assign(fatal_crash=occ.occ.isin(d.occ[ok]).to_numpy())        # someone died in it (a police report)
    pol, day, leave, victim = pol[ok], day[ok], leave[ok], d.drv.to_numpy()[ok].astype(np.int64)
    n = len(T.s)
    cut, crash = np.full(n, -1, dtype=np.int64), np.full(n, -1, dtype=np.int64)
    cut[pol], crash[pol] = leave, day
    # after the crash its dead drive no more; from the day they leave, nothing on the policy is simulated here
    who = pol.astype(np.int64) * (1 << 32) + victim
    occ, feat, stop_day, how, b = _cut_rows(T, vp, b, nb, occ, feat, stop_day, how, cut, crash, who)
    # the named insured last, so that a spouse killed with them does not take the policy over (_drivers_leave)
    last = np.argsort(victim == ni[pol], kind="stable")
    return occ, feat, stop_day, how, b, pd.DataFrame(dict(pol=pol[last], day=leave[last], kind=LEAVE, target=victim[last],
                                                          extra=CRASH_DEATH))


WARM_DAYS = ["day", "report_day", "chargeable_day", "siu_day", "open_day", "close_day", "attorney_day", "suit_day",
             "reopen_day", "final_close_day", "tax_shown_day", "value_day", "tender_day"]


def _shifted(frame: pd.DataFrame, by: int) -> pd.DataFrame:
    """The warm-up's records with their day numbers moved by `by` (claims.NO_DAY and claims.NEVER stay as they are)."""
    frame = frame.copy()
    for c in WARM_DAYS:
        if c in frame:
            d = frame[c].to_numpy().astype(np.int64)
            frame[c] = np.where((d > claims.NO_DAY) & (d < claims.NEVER), d + by, d)
    return frame


def _warm_up(sim: Sim, T: Term, V, a, x, row_ids, watched) -> None:
    """Losses on rows of the in-force book in the part of their term before the start (Warm). They become claims
    like any other, developed on the warm-up calendar: those still open on the start date, or reported after it,
    are in the extract (claims.develop); the at-fault ones reach the driver's record when chargeable, and any claim
    counts in the customer's renewal decision. The book in force on the start date is the cars still insured that
    day, so a car written off, destroyed or stolen before it is not in it: such losses are left out."""
    W = sim.warm
    pre = np.flatnonzero(a < 0)
    s, e = np.maximum(a[pre], -W.off), np.minimum(x[pre], 0)
    pre, s, e = pre[e > s], s[e > s], e[e > s]
    if len(pre) == 0:
        return
    st = sim.st
    ctx = truth.context(st, W.cal, V[pre], s + W.off, e + W.off, day_offset=W.off)
    for k_ in ("AF_MV", "AF_SV"):
        ctx["rate"][k_] = ctx["rate"][k_] * watched[pre]
    ctx["off_until"] = st.v["shop_until"][V[pre]] + W.off        # (on the warm-up's calendar)
    occ, feat, wrecks, deaths, sim.n_occ = truth.simulate(ctx, st, W.cal, W.R, sim.n_occ, W.R_fault, W.R_repair, W.R_side)
    # (the opening book is as it stood on the start date: a car destroyed, or an insured killed, before it is not in it)
    gone = occ.occ.isin(wrecks.occ) | occ.occ.isin(feat.occ[feat.total.to_numpy().astype(bool)]) | occ.occ.isin(deaths.occ)
    occ = occ[~gone.to_numpy()].copy()
    feat = feat[feat.occ.isin(occ.occ)]
    _note_repairs(st.v, V[pre], occ, feat, -W.off)
    if len(occ) == 0:
        return
    occ["term"] = T.term_of_pol[occ.pol.to_numpy()]
    occ["row"] = row_ids[pre][occ.pop("vrow").to_numpy()]
    occ["ownership"], occ["loan_balance"] = _lender_interest(sim, occ.assign(day=occ.day.to_numpy() - W.off), feat)
    _note_claims(sim, _shifted(W.dev.add(occ, feat), -W.off))


def _first_notices(sim: Sim, cal, occ: pd.DataFrame) -> np.ndarray:
    """The day the company first hears of each loss (claims.first_notice). The roadside assistance calls and the
    crashes of excluded drivers draw theirs from their own stream, as their losses do (truth.simulate), so that the
    other losses' notices are drawn as they were."""
    if len(occ) == 0 or getattr(sim, "R_side", None) is None:
        return claims.first_notice(cal, occ, sim.R)
    own = (occ.peril.to_numpy() == "ROADSIDE") | (occ.excl.to_numpy() >= 0)
    notice = np.empty(len(occ), dtype=np.int64)
    notice[~own] = claims.first_notice(cal, occ[~own], sim.R)
    notice[own] = claims.first_notice(cal, occ[own], sim.R_side)
    return notice


def _note_claims(sim: Sim, occ: pd.DataFrame) -> None:
    """What the company's later decisions take from a batch of developed claims: every claim, and the at-fault ones
    again, with the day each was reported, for the customer's renewal decision (evaluate_offers); and the at-fault
    ones on the driver's record from the day they become chargeable. A roadside assistance call is not a claim for
    the renewal decision (config.NOT_A_CLAIM_AT_RENEWAL), and, having no fault, reaches no record. A crash with an
    excluded driver at the wheel counts for the customer (it was denied), and reaches no record: nothing is paid on
    it, and the driver is rated nowhere."""
    counts = ~np.isin(occ.peril.to_numpy(), C.NOT_A_CLAIM_AT_RENEWAL)
    sim.clm_pol.append(occ.pol.to_numpy()[counts])
    sim.clm_report.append(occ.report_day.to_numpy()[counts])
    af = occ.at_fault.to_numpy().astype(bool)
    sim.af_pol.append(occ.pol.to_numpy()[af])
    sim.af_report.append(occ.report_day.to_numpy()[af])
    ch = occ[occ.chargeable_day > claims.NO_DAY]
    sim.recs.add(ch.drv, ch.day, np.full(len(ch), KIND["accident"]), ch.chargeable_day)


def _missed_installment(sim: Sim, P: np.ndarray, month0: np.ndarray, new_business: np.ndarray, u: np.ndarray):
    """For policies P on a monthly plan: which instalment (1 = the first after the down payment) would go unpaid
    if the term were cancelled for non-payment, and the day it falls due. Instalments are due monthly on the
    anniversary day; only those whose cancellation would fall inside the extract count. Returns (instalment or
    -1, due day)."""
    cal, p = sim.ref.cal, sim.st.p
    tm = p["term_months"][P]
    j = np.arange(1, 12)
    due = cal.day_of(month0[:, None] + j[None, :], p["dom"][P][:, None])
    decay = np.where(new_business, C.NONPAY_INSTALLMENT_DECAY["new"], C.NONPAY_INSTALLMENT_DECAY["renewal"])
    w = decay[:, None] ** (j[None, :] - 1) * (j[None, :] < tm[:, None]) * (due + C.NONPAY_GRACE_DAYS[0] >= 0)
    cum = np.cumsum(w, axis=1)
    pick = (u[:, None] * cum[:, -1:] > cum).sum(axis=1).clip(0, len(j) - 1)
    ok = (cum[:, -1] > 0) & (p["pay_plan"][P] > 0)
    return np.where(ok, j[pick], -1), due[np.arange(len(P)), pick]


def _events(*parts: pd.DataFrame) -> pd.DataFrame:
    """Concatenate change schedules (pol, day, kind, target, extra), all integers."""
    return pd.concat([p_[EVENT_COLUMNS] for p_ in parts], ignore_index=True).astype("int64")


def _cancel(T: Term, pols: np.ndarray, day: np.ndarray, reason: str) -> None:
    T.cancel_day[pols], T.cancel_reason[pols], T.x_pol[pols] = day, CANCEL_REASONS.index(reason), day


def _rerated(sim: Sim, offer_day: np.ndarray, s_all: np.ndarray, term_no: np.ndarray) -> np.ndarray:
    """The day each term is finally rated. A renewal is offered on its offer day; if the household changes after
    that and on or before the effective date (a move, a car or driver added or gone, a total loss reported, whether
    the company takes the wreck or the owner keeps it), the policy system re-rates the pending renewal that day, so
    the renewal's premium and rating date reflect the change. New business is
    rated on its quote day: its drivers and cars join on the first day by definition."""
    st, drv = sim.st, sim.pop.drv
    last = sim.last_change.copy()
    v = st.v
    a = np.flatnonzero(v["active"])
    np.maximum.at(last, v["pol"][a], v["added_day"][a])
    # a car's removal, or a kept wreck's loss, that the company learns of between the offer and the effective date
    # revises the pending renewal that day, the claim's report for a car written off (even one lost a term earlier)
    for known in (np.where(~v["active"], v["removal_known"], -1), np.where(v["salvage_title"], v["salvage_known"], -1)):
        c = np.flatnonzero(known >= 0)
        cp, kd = v["pol"][c], known[c]
        ok = (kd > offer_day[cp]) & (kd <= s_all[cp])
        np.maximum.at(last, cp[ok], kd[ok])
    d = np.flatnonzero(drv.active.to_numpy())
    np.maximum.at(last, drv.pol.to_numpy()[d], drv.added_day.to_numpy()[d])
    late = (term_no > 1) & (last > offer_day) & (last <= s_all)
    return np.where(late, last, offer_day)


def _premium(sim, V, day, eff, points, acc, tenure_years, term_years, household: dict = None, cover: dict = None):
    """Full-term premium for vehicles V rated as of `day` on a term effective on `eff` (whose filed rates apply): the
    policy as it now stands, or the household and cover given (rating.codes, rating.limit_factors)."""
    cd = rating.codes(sim.st, sim.ref.cal, V, day, points, acc, tenure_years, household=household)
    lim, level = rating.limit_factors(sim.st, V, cover), sim.ref.cal.rate_level_at(eff)
    prem = rating.premium(sim.plan, cd, lim, level, term_years)
    fair = rating.premium(sim.plan, cd, lim, level, term_years, table="indicated")
    keep = 1 - sim.st.v["tele_disc"][V]
    for c in telematics.DISCOUNTED_COVERAGES:
        prem[c] = np.round(prem[c] * keep, 2)
        fair[c] = fair[c] * keep
    rating.load(prem, lim)                  # (a percentage of the premiums as charged, discount and all)
    rating.load(fair, lim)
    return prem, cd, sum(fair.values())


# ----------------------------------------------------------------------------------------- telematics
def known_on(v: dict, day) -> np.ndarray:
    """Whether each car is on its policy on `day` (aligned with the cars) as the company knew it then: still on it, or
    removed in a way it learned of only after that day (a car written off, removed backdated once the claim is
    reported). Cars added later are the caller's to leave out."""
    return v["active"] | (v["removal_known"] > day)


def _drivers_then(sim: Sim, d: np.ndarray, day: np.ndarray) -> pd.DataFrame:
    """Drivers d as they were on `day` (their marital status then), for truth.driver_multiplier."""
    married = sim.marital.at(d, day)[0]
    return sim.pop.drv.iloc[d].assign(marital=np.where(married == 1, "M", "S"))


def _scored_parts(sim: Sim, V: np.ndarray, ws: np.ndarray, we: np.ndarray):
    """Each car's scoring window [ws, we) in parts driven by one assigned driver (telematics.split_windows, from the
    cars' assignment history), each part starting no earlier than the day the car and its driver were both on the
    policy. Returns (car, start, end, driver)."""
    v, drv = sim.st.v, sim.pop.drv
    ok = we > ws
    t = sim.assign.table()
    w, s, e, d = telematics.split_windows(t[0], t[1], t[2], V[ok], ws[ok], we[ok])
    car = V[ok][w]
    s = np.maximum(s, np.maximum(v["added_day"][car], drv.added_day.to_numpy()[d]))
    keep = e > s
    return car[keep], s[keep], e[keep], d[keep]


def _measure(sim: Sim, car, d, s, e):
    """Driving metrics and score of each car driven by driver d over [s, e), with the driver and the garaging ZIP
    as they were then (telematics.metrics)."""
    mid = (s + e) // 2
    dens = sim.ref.zips.population_density_sqmi.to_numpy()[sim.assign.at(car, mid)[1]]
    mt = telematics.metrics(sim.tele.R, truth.driver_multiplier(_drivers_then(sim, d, mid), mid, sim.ref.cal),
                            (mid - sim.pop.drv.dob_day.to_numpy()[d]) / 365.25, _miles_then(sim, car, s, e), dens, e - s)
    plug_in = sim.tele.device[sim.st.v["pol"][car]] == telematics.DEVICE_TYPES.index("Plug-in Device")
    mt["phone_minutes"] = np.where(plug_in, np.nan, mt["phone_minutes"])     # an OBD dongle cannot see the phone
    return mt, telematics.score(mt, e - s)


def _record_scores(sim: Sim, car, d, s, e, mt, sc, s_all, leave):
    """Publish the scores of window parts (car, driver d, [s, e)). A customer who left the programme on day
    leave[policy] is scored up to then and earns nothing. A car's discount for the term being rated is the average
    of the discounts its scored parts earned, weighted by the days monitored and rounded half up to a whole
    percent, or the participation discount if no part was monitored long enough. Returns (cars, discounts)."""
    v, tl = sim.st.v, sim.tele
    pol = v["pol"][car]
    left = leave[pol] >= 0
    end = np.where(left, np.clip(leave[pol], s, e), e)
    mon = end - s
    frac = np.where(e > s, mon / np.maximum(e - s, 1), 0.0)
    scored = mon >= telematics.MIN_SCORED_DAYS
    earned = scored & ~left
    pct = np.round(telematics.earned_discount(sc) * 100).astype(np.int64)
    # the discount applies from the term being rated, to a car still on the policy when it starts as the company knew it
    # (a car written off before then but reported after is written with it: _issued_before_known). No day number marks
    # none: -1 is a real day, 31 December before the start
    gone = ~v["active"][car] & (v["removal_known"][car] <= s_all[pol])
    applies = np.where(left | gone, -10 ** 9, s_all[pol])
    # what is published is the part monitored: a customer who left part-way is shown the miles and the events up to
    # then, and the score of that driving (a part with any mileage made at least one trip; one with none made none)
    pub = telematics.part_of(tl.R, mt, frac)
    shown = np.where(frac < 1, telematics.score(pub, mon), sc)
    tl.scores.append(pd.DataFrame(dict(
        eid=tl.eid[pol], pol=pol, veh=car, drv=d, s=s, e=end, days=mon,
        miles=pub["miles"], trips=pub["trips"], hard_brakes=pub["hard_brakes"], rapid_accels=pub["rapid_accels"],
        hard_brake_events=pub["hard_brake_events"], rapid_accel_events=pub["rapid_accel_events"],
        speeding_pct=mt["speeding_pct"], phone_minutes=mt["phone_minutes"],
        night_pct=mt["night_pct"], score=np.where(scored, shown, -1), discount=np.where(earned, pct / 100, 0.0),
        applies_s=applies))[mon > 0])
    cars, ci = np.unique(car, return_inverse=True)
    w = np.where(earned, mon, 0).astype(np.int64)
    num = np.bincount(ci, w * pct, len(cars)).astype(np.int64)
    den = np.bincount(ci, w, len(cars)).astype(np.int64)
    car_pct = np.where(den > 0, (2 * num + den) // np.maximum(2 * den, 1), round(telematics.PARTICIPATION_DISCOUNT * 100))
    return cars, np.where(leave[v["pol"][cars]] >= 0, 0.0, car_pct / 100)


def _score_enrolled(sim: Sim, P: np.ndarray, s_all, rate_day) -> None:
    """On each policy's rating date, the cars of policies P in the programme (telematics.py) are scored for the
    driving since the last score: every car monitored and on the policy that day, its window split where its
    assigned driver changed. Some customers leave the programme, more often after poor scores. Cars that joined the
    policy since it enrolled are monitored from the term being rated, on the participation discount."""
    st, p, v, tl = sim.st, sim.st.p, sim.st.v, sim.tele
    n = len(p["zi"])
    enrolled = P[tl.eid[P] >= 0]
    if len(enrolled) == 0:
        return
    on = np.zeros(n, dtype=bool)
    on[enrolled] = True
    day = rate_day[v["pol"]]
    # every car on the policy that day as the company knew it: a car written off before then whose claim is not yet
    # reported is scored too, on its driving up to the loss (the device has nothing after it)
    V = np.flatnonzero(on[v["pol"]] & v["tele_on"] & (v["added_day"] <= day) & known_on(v, day))
    vp = v["pol"][V]
    upto = np.where(v["removed_day"][V] >= 0, np.minimum(rate_day[vp], v["removed_day"][V]), rate_day[vp])
    car, s, e, d = _scored_parts(sim, V, np.maximum(v["tele_since"][V], tl.last_scored[vp]), upto)
    mt, sc = _measure(sim, car, d, s, e)
    # the customer may leave during the window, more often after poor scores (the policy's average car)
    cars, ci = np.unique(car, return_inverse=True)
    car_score = np.bincount(ci, sc * (e - s), len(cars)) / np.maximum(np.bincount(ci, e - s, len(cars)), 1)
    cp = v["pol"][cars]
    avg = np.bincount(cp, car_score, n) / np.maximum(np.bincount(cp, minlength=n), 1)
    start = np.full(n, 10 ** 9)
    np.minimum.at(start, v["pol"][car], s)
    span = np.where(start < 10 ** 9, rate_day - start, 0)
    off = telematics.dropout(tl.R, np.where(span[enrolled] > 0, avg[enrolled], 70.0), span[enrolled], tl.device[enrolled])
    leave = np.full(n, -1)
    leave[enrolled] = np.where(off >= 0, start[enrolled] + off, -1)
    cars, disc = _record_scores(sim, car, d, s, e, mt, sc, s_all, leave)
    v["tele_disc"][cars] = disc
    gone = enrolled[leave[enrolled] >= 0]
    tl.block[gone] = leave[gone] + telematics.REJOIN_WAIT_DAYS
    tl.end(gone, leave[gone], "Opted Out", st)
    stay = enrolled[leave[enrolled] < 0]
    tl.last_scored[stay] = rate_day[stay]
    on[:] = False
    on[stay] = True
    new = np.flatnonzero(on[v["pol"]] & ~v["tele_on"] & known_on(v, day))
    v["tele_on"][new], v["tele_since"][new], v["tele_disc"][new] = True, s_all[v["pol"][new]], telematics.PARTICIPATION_DISCOUNT


def _programme_offer(sim: Sim, P: np.ndarray, k: int, s_all, rate_day, term_no):
    """The programme is offered, with the quote or the renewal offer, to policies P not in it (and not just out of
    it). Take-up depends on the household as quoted (new business) or as it stood on the offer day. A policy joins
    from the term's start, so an opt-in with a renewal that does not take effect never starts (_renewals). A policy
    in the programme when the extract starts joined earlier and was scored before it. Returns (policies offered,
    policies that joined)."""
    st, p, v, cal, tl = sim.st, sim.st.p, sim.st.v, sim.ref.cal, sim.tele
    R, drv, n = tl.R, sim.pop.drv, len(p["zi"])
    offer = P[(tl.eid[P] < 0) & (tl.block[P] <= rate_day[P])]
    if len(offer) == 0:
        return offer, offer
    opening = (k == 0) & p["is_initial"][offer]
    asof = np.where(term_no == 1, s_all, rate_day)
    dp, rem = drv.pol.to_numpy(), drv.removed_day.to_numpy()
    on = np.zeros(n, dtype=bool)
    on[offer] = True
    d = np.flatnonzero(on[dp] & (drv.added_day.to_numpy() <= asof[dp]) & ((rem < 0) | (rem > asof[dp])))
    dpol = dp[d]
    m = truth.driver_multiplier(_drivers_then(sim, d, rate_day[dpol]), rate_day[dpol], cal)
    household = np.bincount(dpol, m, n)[offer] / np.maximum(np.bincount(dpol, minlength=n)[offer], 1)
    young = (rate_day[offer] - drv.dob_day.to_numpy()[sim.ni.at(offer, asof[offer])[0]]) / 365.25 < 30
    base = telematics.base_uptake(cal.year_frac(rate_day[offer]), term_no[offer] == 1, opening)
    join = offer[telematics.uptake(R, base, household, young, p["channel"][offer])]
    if len(join) == 0:
        return offer, join
    was_open = (k == 0) & p["is_initial"][join]
    # a policy in the programme when the extract starts joined it some time after the policy was written
    inception = cal.day_of(p["first_month"][join] - p["tenure_terms"][join] * p["term_months"][join], p["dom"][join])
    # a customer already enrolled when the extract opens joined with an earlier term: on one of the policy's
    # earlier effective dates, within about three years (an enrollment starts with a term, as any opt-in does)
    tmj = p["term_months"][join]
    back_max = np.minimum(p["tenure_terms"][join], np.maximum(36 // tmj, 1))
    back = np.where(back_max > 0, np.floor(R.random(len(join)) * back_max).astype(int) + 1, 0)
    start = np.where(was_open, np.maximum(cal.day_of(p["first_month"][join] - back * tmj, p["dom"][join]), inception), s_all[join])
    dev = telematics.device(R, cal.year_frac(start))
    eid = len(tl.enrol) + np.arange(len(join))
    tl.enrol.extend(zip(eid.tolist(), join.tolist(), start.tolist(), dev.tolist()))
    tl.eid[join], tl.device[join], tl.last_scored[join] = eid, dev, start
    on[:] = False
    on[join] = True
    V = np.flatnonzero(on[v["pol"]] & known_on(v, rate_day[v["pol"]]))
    vp = v["pol"][V]
    since = np.zeros(n, dtype=int)
    since[join] = start
    v["tele_on"][V], v["tele_since"][V], v["tele_disc"][V] = True, since[vp], telematics.PARTICIPATION_DISCOUNT
    # policies already in the programme when the extract starts were scored before it: their earned discount applies
    old = V[was_open[np.searchsorted(join, vp)]]
    if len(old):
        op = v["pol"][old]
        car, s, e, d = _scored_parts(sim, old, np.maximum(since[op], rate_day[op] - 180), rate_day[op])
        mt, sc = _measure(sim, car, d, s, e)
        cars, disc = _record_scores(sim, car, d, s, e, mt, sc, s_all, np.full(n, -1))
        v["tele_disc"][cars] = disc
        scored = v["pol"][cars]
        tl.last_scored[scored] = rate_day[scored]
    return offer, join


# ----------------------------------------------------------------------------------------- renewals
UW_NONRENEW_P = 0.5     # share of the policies the underwriting review flags that the company does not renew
CHANNEL_RETENTION = np.array([C.CHANNEL_RETENTION[c] for c in C.CHANNELS])


MATURE_YEARS = 5                # 215 ILCS 5/143.19.1: a policy in force this long is non-renewed only on listed grounds
SERIOUS = ("DUI", "Leaving the scene")       # convictions in the 36 months before the notice: 143.19.1(e)(5)
# the statute's windows, in calendar months back from the notice: a conviction for one of SERIOUS (e)(5); a license under
# suspension (e)(1); convictions for three or more moving violations (e)(5)
STATUTE_MONTHS = {"conviction": 36, "suspension": 12, "violations": 12}
REVIEW_RULES = ["Two at-fault accidents in three years", "Two major violations in three years",
                "An at-fault accident and a major violation in three years"]
GROUNDS = ["{} conviction within 36 months (215 ILCS 5/143.19.1(e)(5))",
           "License suspended within 12 months (215 ILCS 5/143.19.1(e)(1))",
           "Three moving violations within 12 months (215 ILCS 5/143.19.1(e)(5))"]


def underwriting_grounds(sim: Sim, pols: np.ndarray, offer_day: np.ndarray, eff: np.ndarray) -> pd.DataFrame:
    """The underwriting review on each policy's offer day (when a non-renewal notice would be mailed), driver by driver:
    a driver on the policy that day with two or more at-fault accidents, two or more major violations, or one of each,
    dated in the three years before the renewal and known by then, flags the policy. A policy in force five years or
    more (completed years since it was first written, on the renewal date: the expiring term completes them) may be
    non-renewed only on the grounds 215
    ILCS 5/143.19.1 lists, so its driver must also have one the record shows: a DUI or leaving-the-scene conviction
    (its court date) in the 36 calendar months before the notice, a license under suspension in the 12 months before
    it (driving while suspended), or convictions for three or more moving violations in those 12 months. (The 60-day notice that lets an insurer
    non-renew such a policy without a listed ground is not modeled: those policies are renewed.) Returns, aligned
    with pols: flag, the reason, and the driver and incident (day, kind) the reason rests on (-1 where not
    flagged); for a mature policy, the incident is the one that gives the statutory ground."""
    drv, cal = sim.pop.drv, sim.ref.cal
    m = len(pols)
    i_of = np.full(len(sim.st.p["zi"]), -1)
    i_of[pols] = np.arange(m)
    dp, rem = drv.pol.to_numpy(), drv.removed_day.to_numpy()
    j_d = i_of[dp]
    o_d = np.where(j_d >= 0, offer_day[np.maximum(j_d, 0)], -10 ** 9)
    on = (j_d >= 0) & (drv.added_day.to_numpy() <= o_d) & ((rem < 0) | (rem > o_d))
    f = sim.recs.frame()
    f = f[on[f.drv.to_numpy()]]
    d, t, k_, kn, w, cv = (f[c].to_numpy() for c in ("drv", "t", "k", "kn", "w", "c"))
    j = j_d[d]
    o, e = offer_day[j], eff[j]
    known = kn <= o
    in3 = known & (t <= e) & (t > e - C.LOOKBACK_DAYS)
    nd = len(dp)
    acc = np.bincount(d[in3 & (k_ == 2)], minlength=nd)
    maj = np.bincount(d[in3 & (k_ == 1)], minlength=nd)
    rule = np.select([acc >= 2, maj >= 2, (acc >= 1) & (maj >= 1)], [0, 1, 2], -1)
    # the statutory grounds, from the notice day back in calendar months (fewer than n completed months from the event
    # to the notice: completed_months): a conviction (the court date the driving record shows) in the 36 months before
    # the notice, a license under suspension in the 12 before it (the day the driver was caught driving on it), or
    # convictions for three or more moving violations in those 12 months; each known to the company by the notice day
    convicted = known & (cv > population.NO_CONVICTION) & (cv <= o)
    within = lambda day, n: cal.months_since(o, day) < n
    serious = np.isin(w, [C.MAJOR_VIOLATIONS.index(x) for x in SERIOUS])
    g_conv = convicted & (k_ == 1) & serious & within(cv, STATUTE_MONTHS["conviction"])
    g_susp = known & (k_ == 1) & (w == C.MAJOR_VIOLATIONS.index("Driving while suspended")) & (t <= o) \
        & within(t, STATUTE_MONTHS["suspension"])
    year = convicted & (k_ <= 1) & within(cv, STATUTE_MONTHS["violations"])
    g_three = year & (np.bincount(d[year], minlength=nd)[d] >= 3)
    ground = np.select([g_conv, g_susp, g_three], [0, 1, 2], -1)
    # (in force five years by the renewal date: the term the notice ends completes the fifth year)
    mature = cal.age(eff, sim.st.p["inception_day"][pols]) >= MATURE_YEARS
    # each incident that could carry a driver's reason: on a mature policy one giving a ground, otherwise one the
    # rule counted; the latest known one wins
    use = np.where(mature[j], (ground >= 0) & (rule[d] >= 0), in3 & (k_ >= 1) & (rule[d] >= 0))
    c = pd.DataFrame(dict(i=j[use], drv=d[use], t=t[use], k=k_[use], kn=kn[use], w=w[use], rule=rule[d][use],
                          ground=ground[use])).sort_values(["i", "kn", "t", "drv"], kind="stable")
    c = c.groupby("i").tail(1)
    out = pd.DataFrame(dict(flag=np.zeros(m, dtype=bool), reason=np.full(m, "", dtype=object), drv=np.full(m, -1),
                            day=np.full(m, -10 ** 9), kind=np.full(m, -1)))
    if len(c):
        i = c.i.to_numpy()
        txt = np.array(REVIEW_RULES, dtype=object)[c.rule.to_numpy()]
        g = c.ground.to_numpy()
        names = np.array(C.MAJOR_VIOLATIONS, dtype=object)[np.maximum(c.w.to_numpy(), 0)]
        cite = np.select([g == 0, g == 1, g == 2], [np.array([GROUNDS[0].format(x) for x in names], dtype=object),
                                                    GROUNDS[1], GROUNDS[2]], "")
        txt = np.where(mature[i], txt + "; in force five years or more: " + cite, txt)
        out.loc[i, "flag"] = True
        out.loc[i, "reason"] = txt
        out.loc[i, "drv"], out.loc[i, "day"], out.loc[i, "kind"] = c.drv.to_numpy(), c.t.to_numpy(), c.k.to_numpy()
    return out


def underwriting_review(sim: Sim, pols: np.ndarray, offer_day: np.ndarray, eff: np.ndarray) -> np.ndarray:
    """Whether the underwriting review flags each policy for non-renewal (underwriting_grounds)."""
    return underwriting_grounds(sim, pols, offer_day, eff).flag.to_numpy()


def known_in_force(r: pd.DataFrame, day: np.ndarray) -> np.ndarray:
    """Which of the risk rows `r` (all the rows of their terms) were in force on `day` (aligned with r) as the company
    knew the policy that day. A row is known once it is rated. A row that ended at a change the company learned of
    only later is still running as far as it knew: a car written off is removed from the day after the loss, but only
    once the claim is reported, and the policy's other cars are re-rated from that day then, so on a day in between
    the policy still has the lost car and the others at their old premium (and multi-car discount). The day a row's
    end was known: the day the term's rows starting where it ends were rated, or, with none, the day its car was known
    to have gone (or its end, for any other row)."""
    term, s, x, rated = r.term.to_numpy(), r.s.to_numpy(), r.x.to_numpy(), r.rated_on.to_numpy()
    # (a renewal's rows as written, superseded from its first day after a write-off reported late, run no days: the
    # rows that replace them are their successors, not one another)
    run = ~r.issued.fillna(False).to_numpy().astype(bool) if "issued" in r else np.ones(len(r), dtype=bool)
    nxt = pd.Series(rated[run]).groupby([term[run], s[run]]).min()
    succ = nxt.reindex(pd.MultiIndex.from_arrays([term, x])).to_numpy()
    gone = r.gone_known.to_numpy() if "gone_known" in r else np.full(len(r), -1)
    end_known = np.where(~np.isnan(succ), np.nan_to_num(succ), np.where(gone >= 0, gone, x)).astype(np.int64)
    return (s <= day) & (rated <= day) & ((x > day) | (end_known > day))


def _occasional_youthful(sim: Sim, i_of: np.ndarray, offer_day: np.ndarray, eff: np.ndarray, i: np.ndarray, V: np.ndarray,
                         dr: np.ndarray) -> np.ndarray:
    """The occasional youthful operator surcharge on each car offered (V, of offer i, rated driver dr), judged as
    rating.codes judges a written renewal, on the renewal date: a driver listed on the policy on the offer day (added
    by then, not yet gone) with no car of their own among those offered, and under 25 on the renewal date, puts it on
    the policy's least valuable car offered (the highest rank). The expiring term's rows carry the flag as it stood
    when they were rated; a driver who turns 25 by the renewal date no longer brings it. `i_of` maps a policy to its
    offer (or -1); offer_day and eff are aligned with the offers."""
    drv, v = sim.pop.drv, sim.st.v
    m = len(offer_day)
    k = i_of[drv.pol.to_numpy()]
    on = k >= 0
    k0 = np.maximum(k, 0)
    od = offer_day[k0]
    added, removed = drv.added_day.to_numpy(), drv.removed_day.to_numpy()
    listed = on & (added <= od) & ((removed < 0) | (removed > od))
    own = np.zeros(len(drv), dtype=bool)
    own[dr] = True                                      # the rated driver of a car offered has a car of their own
    young = listed & ~own & (sim.ref.cal.age(eff[k0], drv.dob_day.to_numpy()) < 25)
    has_young = np.bincount(k[young], minlength=m) > 0
    rank = v["rank"][V]
    top = np.full(m, np.iinfo(np.int64).min)
    np.maximum.at(top, i, rank)
    return (has_young[i] & (rank == top[i])).astype(int)


def _cover_of_rows(r: pd.DataFrame) -> dict:
    """The cover of exposure rows `r` in rating.limit_factors' terms (limits, and each car's cover and deductibles as
    the rows record them: a deductible amount, 0 without the cover; a rental option, -1 without it)."""
    coll, comp, rent = r.coll_ded.to_numpy(), r.comp_ded.to_numpy(), r.rent_opt.to_numpy()
    cover = {c: r[c].to_numpy() for c in ("bi_opt", "um_opt", "med_opt")}
    cover.update(has_coll=coll > 0, coll_ded_opt=np.searchsorted(C.COLL_DEDUCTIBLES, coll).clip(0, len(C.COLL_DEDUCTIBLES) - 1),
                 has_comp=comp > 0, comp_ded_opt=np.searchsorted(C.COMP_DEDUCTIBLES, comp).clip(0, len(C.COMP_DEDUCTIBLES) - 1),
                 full_glass=r.full_glass.to_numpy().astype(bool), has_rent=rent >= 0, rent_opt=rent.clip(0),
                 has_tow=r.has_tow.to_numpy().astype(bool),
                 has_umpd=r.has_umpd.to_numpy().astype(bool) if "has_umpd" in r else np.zeros(len(r), dtype=bool),
                 has_gap=r.has_gap.to_numpy().astype(bool) if "has_gap" in r else np.zeros(len(r), dtype=bool))
    return cover


def evaluate_offers(sim: Sim, pols, exp_term, offer_day, eff, since, tenure_years, term_years, ni_age, rows: pd.DataFrame,
                    tele_disc: np.ndarray, worth: np.ndarray | None = None) -> tuple[dict, pd.DataFrame]:
    """The renewal each policy in `pols` is offered on its offer day for the term effective `eff`, from the policy as
    it stood that day: the expiring term's exposure rows in force on the offer day (its cars, their rated drivers,
    the address and the coverage in force), the incidents known by then and the claims reported by then (since the
    previous offer, `since`). Nothing dated later is used, so the offer is the same whatever the rest of the
    expiring term brings: a car written off before the offer but reported after it is still on it (known_in_force).
    What the rating plan judges on the renewal date is judged on it, as for the term written: ages and classes, and
    the occasional youthful operator surcharge (_occasional_youthful, from the drivers listed on the offer day).
    Also the customer's propensity to accept it (the logit of the renewal model).

    rows: exposure rows holding the expiring terms' (any superset). tele_disc: each car's telematics discount
    from the score taken on the offer day. worth: each car's value on the renewal date as the offer valued it (the
    deductible worth insuring over: _stepped_down); by default valued now, as the offer is made (the odometer's later
    course does not reach back). ni_age: the named insured's age at the renewal. All other arrays are aligned with
    pols. Returns (dict of per-policy arrays, the cars offered with their premium and value)."""
    st, cal, p = sim.st, sim.ref.cal, sim.st.p
    m = len(pols)
    i_of = np.full(len(p["zi"]), -1)
    i_of[pols] = np.arange(m)
    i = i_of[rows.pol.to_numpy()]
    r = rows[i >= 0]
    i = i[i >= 0]
    mine = r.term.to_numpy() == exp_term[i]
    r, i = r[mine], i[mine]
    snap = known_in_force(r, offer_day[i])
    r, i = r[snap], i[snap]
    V, dr, e_ = r.veh.to_numpy(), r.drv.to_numpy(), eff[i]
    points, _, acc = sim.recs.for_rows(dr, e_, offer_day[i])
    house = {"drv": dr, **{c: r[c].to_numpy() for c in ("married", "zi", "homeowner", "multi_car", "reported_miles", "use")}}
    house["occasional_youthful"] = _occasional_youthful(sim, i_of, offer_day, eff, i, V, dr)
    # the account as it stood on the offer day (the score and the company the pre-renewal review settled, the plan and
    # the other policies the household then had)
    score_then, tier_then = sim.account_score.at(pols, offer_day)
    plan_then, multi_then = sim.account_plan.at(pols, offer_day)
    house.update(insurance_score=np.where(score_then < 0, np.nan, score_then)[i], tier=tier_then[i], pay_plan=plan_then[i],
                 multi_policy=multi_then[i])
    cover = _cover_of_rows(r)
    # a car its owner kept after a total loss before the renewal, known by the offer day (the claim reported by then), is
    # on a salvage title: the renewal is offered without its physical damage cover, as it will be written
    # (_salvage_at_renewal)
    v = st.v
    salvaged = v["salvage_title"][V] & (v["salvage_known"][V] >= 0) & (v["salvage_known"][V] <= offer_day[i]) & (v["salvage_day"][V] < e_)
    for c in PHYSICAL_DAMAGE:
        cover[c] = cover[c] & ~salvaged
    # what the company itself changes at the renewal, known on the offer day, is in the offer as it will be written
    # (_scheduled_at_renewal): gap cover ends with a loan whose last installment came by then, or a lease bought out
    # with cash by then; a collision deductible no longer worth insuring over is stepped down on the car's value at
    # the renewal
    cover["has_gap"] = cover["has_gap"] & ~_contract_ended(v, V, offer_day[i])
    value = truth.car_value(v, V, e_, cal) if worth is None else worth[V]
    cover["coll_ded_opt"], cover["comp_ded_opt"] = _stepped_down(cover["has_coll"], cover["coll_ded_opt"], cover["comp_ded_opt"],
                                                                 value)
    cd = rating.codes(st, cal, V, e_, points, acc, tenure_years[i], household=house)
    lim = rating.limit_factors(st, V, cover)
    prem = rating.premium(sim.plan, cd, lim, cal.rate_level_at(e_), term_years[i])
    keep = 1 - tele_disc[V]
    for c in telematics.DISCOUNTED_COVERAGES:
        prem[c] = np.round(prem[c] * keep, 2)
    rating.load(prem, lim)
    total = sum(prem.values())
    premium = np.bincount(i, total, m)
    expiring = np.bincount(i, r[[f"prem_{c}" for c in C.COVERAGES]].sum(axis=1).to_numpy(), m)
    change = np.where(expiring > 0, premium / np.maximum(expiring, 1e-9) - 1, 0.0)
    # the customer's own claims reported since the last offer, up to this one
    cp = np.concatenate(sim.clm_pol) if sim.clm_pol else np.zeros(0, dtype=int)
    cr = np.concatenate(sim.clm_report) if sim.clm_report else np.zeros(0, dtype=int)
    j = i_of[cp]
    cr, j = cr[j >= 0], j[j >= 0]
    prev_claims = np.bincount(j[(cr > since[j]) & (cr <= offer_day[j])], minlength=m)
    ap = np.concatenate(sim.af_pol) if sim.af_pol else np.zeros(0, dtype=int)
    ar = np.concatenate(sim.af_report) if sim.af_report else np.zeros(0, dtype=int)
    j = i_of[ap]
    ar, j = ar[j >= 0], j[j >= 0]
    prev_at_fault = np.bincount(j[(ar > since[j]) & (ar <= offer_day[j])], minlength=m)
    after_claim = C.CLAIM_RETENTION
    homeowner = sim.home.at(pols, offer_day)[0]
    tmo = p["term_months"][pols]
    logit = (np.where(tmo == 6, C.RENEWAL_BASE_LOGIT[6], C.RENEWAL_BASE_LOGIT[12])
             + 0.12 * np.minimum(tenure_years, 6) + 0.4 * multi_then + 0.2 * homeowner
             + 0.015 * np.clip(ni_age - 45, -25, 25) - 0.5 * (tier_then == 2)
             # a customer who has just had a claim shops around, more so when it was their fault or the second
             + after_claim["any"] * (prev_claims > 0) + after_claim["at_fault"] * (prev_at_fault > 0)
             + after_claim["repeat"] * (prev_claims > 1)
             - C.PRICE_ELASTICITY * np.maximum(change - C.PRICE_TOLERANCE, 0)
             + 2.0 * np.maximum(-change, 0)
             # what the insurer cannot see: the household's stability, its channel's and its agency's hold on it
             + C.STABILITY_RETENTION * p["stab"][pols] + CHANNEL_RETENTION[p["channel"][pols]] + p["agency_retention"][pols]
             # and what it can: a company dearer than the market that day loses more of its renewals
             - C.MARKET_RETENTION * market.gap(cal, offer_day))
    cars = pd.DataFrame(dict(pol=pols[i], exp_term=exp_term[i], veh=V, tele_disc=tele_disc[V], worth=value, premium=total))
    return dict(n_veh=np.bincount(i, minlength=m), expiring=expiring, premium=premium, change=change,
                prev_claims=prev_claims, logit=logit), cars


def _renewals(sim: Sim, P, k, s_all, rate_day, tenure_years, ty, term_no, last_term, last_offer, last_cancel,
              prev_rows, change, cancel_seen=None, void_term=None):
    """The renewal of each policy in P (in force on its offer day, rate_day), decided on the offer day with the policy
    as it stood then and what was known then, in the order an insurer works: the underwriting review (a company
    non-renewal gets a notice, not an offer), the telematics offer, the renewal premium (evaluate_offers), and the
    customer's decision on it. Nothing after the offer day changes these. Later events still matter: a household
    change before the effective date re-rates the renewal (a revised offer, _rerated), a cancellation before it ends
    the policy, and a household with no car left has nothing to renew. The draws come from the renewal stream, one
    pair per policy per term, so a decision depends only on its own policy's history up to the offer.
    Fills `change` (the offered premium change, by policy). Returns (policies renewing, offers, cars offered)."""
    st, p, v = sim.st, sim.st.p, sim.st.v
    n, V_DAY = len(s_all), sim.ref.cal.valuation_day
    u_company, u_stay = sim.R_renew.random(n)[P], sim.R_renew.random(n)[P]
    o, eff = rate_day[P], s_all[P]
    review = underwriting_grounds(sim, P, o, eff)
    company = review.flag.to_numpy() & (u_company < UW_NONRENEW_P)
    offered, joined = _programme_offer(sim, P[~company], k, s_all, rate_day, term_no)
    # the named insured's age at the renewal, of the person who was the named insured on the offer day (a surviving
    # spouse who took the policy over by then is a different person; a change after the offer is not yet known)
    ni_age = (eff - sim.pop.drv.dob_day.to_numpy()[sim.ni.at(P, o)[0]]) / 365.25
    ev, cars = evaluate_offers(sim, P, last_term[P], o, eff, last_offer[P], tenure_years[P], ty[P], ni_age, prev_rows,
                               v["tele_disc"])
    p_accept = 1 / (1 + np.exp(-ev["logit"]))
    # cancelled after the offer, or before it but known only after it (a last-car cancellation backdated to a write-off
    # reported later): the offer was sent all the same (offer days can fall before the start: negative)
    seen = last_cancel if cancel_seen is None else np.maximum(last_cancel, cancel_seen)
    cancelled = (last_cancel[P] >= 0) & (seen[P] > o) & (seen[P] <= eff)
    # ... known only after the renewal date: the renewal was decided as the policy then stood, with the car still on
    # it as far as anyone at the company knew (the customer's decision stands; run cancels a renewal that took effect
    # from its first day once the claim is reported)
    late = (last_cancel[P] >= 0) & (seen[P] > eff)
    has_car = np.bincount(v["pol"][v["active"]], minlength=n) > 0
    has_car[v["pol"][sim.pending]] = True
    # (a household whose car has long gone, still unreported, took one renewal of the policy as the company knew it;
    # it does not take a second: void_term)
    twice = late & (np.zeros(len(P), dtype=bool) if void_term is None else void_term[P])
    outcome = np.select([cancelled, company, eff > V_DAY, (u_stay >= p_accept) | ~(has_car[P] | late) | twice],
                        ["Canceled Before Renewal", "Company Non-Renewal", "Pending", "Insured Did Not Renew"], "Renewed")
    renew = outcome == "Renewed"
    # a household change after the offer re-rates a renewal still to come: a revised offer (for a renewal that takes
    # effect, the term's final rating date, set by run)
    lc = sim.last_change[P]
    # (a change after the valuation date is not yet known: a car wrecked on the valuation date leaves the next day)
    revised = np.where(~company & (lc > o) & (lc <= eff) & (lc <= V_DAY) & (~cancelled | (lc < last_cancel[P])), lc, -1)
    # A customer sent a revised offer decides on that one: the renewal as it stands on the revision day (the cars and
    # drivers then on the policy, the claims reported by then, the account that day), with the same disposition (the
    # customer's own draw), so a revision that raises the premium loses some who would have stayed and one that
    # lowers it keeps some who would have left.
    p_final = p_accept.copy()
    again = np.flatnonzero((revised >= 0) & np.isin(outcome, ["Renewed", "Insured Did Not Renew"]))
    if len(again):
        q = P[again]
        # (the named insured on the revision day: a surviving spouse who took the policy over since the offer)
        ni_rev = (eff[again] - sim.pop.drv.dob_day.to_numpy()[sim.ni.at(q, revised[again])[0]]) / 365.25
        ev2, _ = evaluate_offers(sim, q, last_term[q], revised[again], eff[again], last_offer[q], tenure_years[q], ty[q],
                                 ni_rev, prev_rows, v["tele_disc"])
        p_final[again] = 1 / (1 + np.exp(-ev2["logit"]))
        stays = (u_stay[again] < p_final[again]) & (has_car[q] | late[again]) & ~twice[again]
        outcome[again] = np.where(stays, "Renewed", "Insured Did Not Renew")
        renew = outcome == "Renewed"
    change[P] = ev["change"]
    joined_now, offered_now = np.isin(P, joined), np.isin(P, offered)
    out = ~renew & (outcome != "Pending")
    tl = sim.tele
    never = out & joined_now
    tl.end(P[never], s_all[P[never]], "", st, void=True)
    gone = P[out & ~cancelled & ~late]          # (a cancelled policy's enrolment ends on its cancellation day: run)
    tl.end(gone, s_all[gone], "Policy Ended", st)
    off = pd.DataFrame(dict(
        pol=P, exp_term=last_term[P], offer_day=o, eff=eff, n_veh=ev["n_veh"], expiring=ev["expiring"],
        premium=ev["premium"], change=ev["change"], tele_opt=np.select([joined_now, offered_now], ["Y", "N"], ""),
        company=company, p_accept=p_accept, p_final=p_final, outcome=outcome, revised_day=revised, term=-1,
        # what the evaluation used, kept so tests can evaluate it again from the history
        k=k, since=last_offer[P], tenure=tenure_years[P], ty=ty[P], ni_age=ni_age, prev_claims=ev["prev_claims"],
        u_company=u_company, u_stay=u_stay,
        # why the company did not renew: the review's reason, and the driver and incident it rests on
        nr_reason=np.where(company, review.reason.to_numpy(), ""), nr_drv=np.where(company, review.drv.to_numpy(), -1),
        nr_day=np.where(company, review.day.to_numpy(), -10 ** 9), nr_kind=np.where(company, review.kind.to_numpy(), -1)))
    return P[renew], off, cars


def _stop_at_total_loss(occ: pd.DataFrame, feat: pd.DataFrame, wrecks: pd.DataFrame, nv: int):
    """Keep each vehicle's losses up to and including the first that destroys it (a total loss the company
    pays and takes the wreck from, or a wreck nobody pays us for). A vehicle's losses form independent Poisson
    processes, so dropping everything after that loss gives exactly the losses of a vehicle insured until
    then. A car its owner keeps after a total loss stays on the policy but has no further losses in the term: on a
    salvage certificate it may not be driven until it is rebuilt and inspected (and at renewal it loses its
    physical damage cover). Returns (occ, feat, day destroyed or -1, 1 for a company total loss / 2 for another
    wreck, the occurrence that destroyed it or -1)."""
    kept = occ[occ.occ.isin(feat.occ[feat.total.to_numpy().astype(bool) & feat.retained.to_numpy().astype(bool)])]
    if len(kept):
        first = kept.sort_values(["vrow", "day", "occ"], kind="stable").drop_duplicates("vrow")
        k_day, k_occ = np.full(nv, -1), np.full(nv, -1)
        k_day[first.vrow.to_numpy().astype(int)], k_occ[first.vrow.to_numpy().astype(int)] = first.day.to_numpy(), first.occ.to_numpy()
        kd = k_day[occ.vrow.to_numpy()]
        later = (kd >= 0) & ((occ.day.to_numpy() > kd) | ((occ.day.to_numpy() == kd) & (occ.occ.to_numpy() != k_occ[occ.vrow.to_numpy()])))
        occ = occ[~later].reset_index(drop=True)
        feat = feat[feat.occ.isin(occ.occ)].reset_index(drop=True)
        wd = k_day[wrecks.vrow.to_numpy().astype(int)]
        wrecks = wrecks[~((wd >= 0) & (wrecks.day.to_numpy() > wd))]
    stop_day, how, first_occ = np.full(nv, -1), np.zeros(nv, dtype=int), np.full(nv, -1)
    company = occ[occ.occ.isin(feat.occ[feat.total.to_numpy().astype(bool) & ~feat.retained.to_numpy().astype(bool)])]
    ends = pd.concat([company[["vrow", "day", "occ"]].assign(how=1), wrecks[["vrow", "day", "occ"]].assign(how=2)],
                     ignore_index=True)
    if len(ends) == 0:
        return occ, feat, stop_day, how, first_occ
    first = ends.sort_values(["vrow", "day", "how", "occ"], kind="stable").drop_duplicates("vrow")
    vr = first.vrow.to_numpy().astype(int)
    stop_day[vr], how[vr], first_occ[vr] = first.day.to_numpy(), first.how.to_numpy(), first.occ.to_numpy()
    ov, day = occ.vrow.to_numpy(), occ.day.to_numpy()
    sd = stop_day[ov]
    drop = (sd >= 0) & ((day > sd) | ((day == sd) & (occ.occ.to_numpy() != first_occ[ov])))
    occ = occ[~drop].reset_index(drop=True)
    feat = feat[feat.occ.isin(occ.occ)].reset_index(drop=True)
    return occ, feat, stop_day, how, first_occ


def _give_spare_car(sim: Sim, pol, day, new_drv) -> None:
    """A driver joining without a car of their own (a newly licensed teenager, a new spouse) takes over a spare car
    the household already has (an extra car of a driver with another): the least valuable one. It is driven as they
    drive from the day they join."""
    v = sim.st.v
    cars, when = [], []
    for q, d, w in zip(pol, day, new_drv):
        spare = np.flatnonzero((v["pol"] == q) & v["active"] & v["extra_vehicle"])
        if len(spare) == 0:
            continue
        car = spare[np.argmax(v["rank"][spare])]
        v["primary_drv"][car], v["extra_vehicle"][car] = w, False
        cars.append(car)
        when.append(d)
    _redraw_mileage(sim, np.array(cars, dtype=np.int64), np.array(when, dtype=np.int64))


def _promote_spares(sim: Sim, day_of_pol: np.ndarray) -> None:
    """A driver left with only a spare car (their main car sold or written off) now drives it as their main car:
    it is no longer an extra car, and its mileage and use are theirs from the day of the change."""
    v = sim.st.v
    act = np.flatnonzero(v["active"])
    main = np.zeros(int(v["primary_drv"].max()) + 1 if len(v["primary_drv"]) else 0, dtype=bool)
    main[v["primary_drv"][act[~v["extra_vehicle"][act]]]] = True
    orphan = act[v["extra_vehicle"][act] & ~main[v["primary_drv"][act]]]
    if len(orphan) == 0:
        return
    first = pd.DataFrame(dict(car=orphan, drv=v["primary_drv"][orphan], rank=v["rank"][orphan])).sort_values(
        ["drv", "rank"], kind="stable").drop_duplicates("drv").car.to_numpy()
    v["extra_vehicle"][first] = False
    _redraw_mileage(sim, first, day_of_pol[v["pol"][first]])


def _refresh_usage(sim: Sim, day_of_pol: np.ndarray = None) -> None:
    """Rebuild who drives which car from the vehicles and drivers now on each policy (first promoting a spare car
    whose driver has lost their main one, when the day of the change is given)."""
    v, drv = sim.st.v, sim.pop.drv
    if day_of_pol is not None:
        _promote_spares(sim, day_of_pol)
    act, da = np.flatnonzero(v["active"]), drv.active.to_numpy()
    usage, assigned = population.usage_table(v["veh"][act], v["pol"][act], v["primary_drv"][act], v["extra_vehicle"][act],
                                             drv.drv.to_numpy()[da], drv.pol.to_numpy()[da])
    full = np.zeros(len(drv), dtype=bool)
    full[:min(len(assigned), len(drv))] = assigned[:len(drv)]
    sim.st.set_usage(usage)
    drv["assigned"] = full


# ----------------------------------------------------------------------------------------- changes
def _window(T_s, x_pol):
    """In-extract part of each policy's term in which a change can happen: days w0+1 .. w1-1."""
    w0 = np.maximum(T_s, 0)
    return w0, x_pol, np.clip(x_pol - w0 - 1, 0, None) / 365.25


def _schedule_events(sim: Sim, P: np.ndarray, s_all: np.ndarray, x_pol: np.ndarray) -> pd.DataFrame:
    """Draw the household changes that will happen during this term, each on a random day."""
    st, R, cal, p, v, drv = sim.st, sim.R, sim.ref.cal, sim.st.p, sim.st.v, sim.pop.drv
    n = len(s_all)
    w0, w1, yrs = _window(s_all, x_pol)
    in_p = np.zeros(n, dtype=bool)
    in_p[P] = True
    parts = []

    def happen(pol, rate, kind, target, extra=-1):
        hit = R.random(len(pol)) < 1 - np.exp(-rate * yrs[pol])
        day = w0[pol] + 1 + np.floor(R.random(len(pol)) * np.maximum(w1[pol] - w0[pol] - 1, 0)).astype(int)
        hit &= w1[pol] - w0[pol] > 1
        parts.append(pd.DataFrame(dict(pol=pol[hit], day=day[hit], kind=np.broadcast_to(kind, hit.shape)[hit],
                                       target=np.broadcast_to(target, hit.shape)[hit], extra=np.broadcast_to(extra, hit.shape)[hit])))

    # vehicles: traded in for another, or sold from a multi-car household
    V = np.flatnonzero(v["active"] & in_p[v["pol"]])
    vp = v["pol"][V]
    age = cal.year_frac(s_all[vp]) - v["model_year"][V]
    h_trade = np.interp(age, C.REPLACE_AGE_KNOTS, C.REPLACE_HAZARD)
    n_cars = np.bincount(v["pol"][v["active"]], minlength=n)
    h_sell = np.where(n_cars[vp] >= 2, C.VEHICLE_SELL_RATE * np.where(v["extra_vehicle"][V], 1.5, 1.0), 0.0)
    kind = np.where(R.random(len(V)) * (h_trade + h_sell) < h_trade, TRADE, SELL)
    happen(vp, h_trade + h_sell, kind, V)
    # a lease maturing by the term's end (its renewal day included): how it ends is decided now (_lease_ends), and a
    # car going back to the lessor leaves the policy on the day it is handed back (by the term's last day of change,
    # and as early as its first, for one due before it), replaced as a trade-in is
    leased = v["ownership"][V] == "Leased"
    due = leased & (v["lease_end"][V] == truth.LEASE_RUNNING) & (v["loan_end"][V] <= w1[vp])
    _lease_ends(sim, V[due], w1[vp[due]] - 1)
    back = leased & np.isin(v["lease_end"][V], [truth.LEASE_RETURNED, truth.LEASE_EXTENDED]) & (v["lease_until"][V] <= w1[vp] - 1)
    back &= w1[vp] - w0[vp] > 1
    parts.append(pd.DataFrame(dict(pol=vp[back], day=np.maximum(v["lease_until"][V[back]], w0[vp[back]] + 1), kind=TRADE,
                                   target=V[back], extra=-1)))

    # drivers: children and other adults moving out, divorce, death
    d_act = drv.active.to_numpy()
    D = np.flatnonzero(d_act & in_p[drv.pol.to_numpy()])
    dp, role = drv.pol.to_numpy()[D], drv.role.to_numpy()[D]
    dob = drv.dob_day.to_numpy()
    age = (s_all[dp] - dob[D]) / 365.25
    ni_married = drv.marital.to_numpy()[p["ni_drv"][dp]] == "M"
    h_leave = np.where(role == 3, np.interp(age, C.CHILD_LEAVE_AGE_KNOTS, C.CHILD_LEAVE_RATE) * (age >= 18),
                       np.where(role == 2, C.OTHER_ADULT_LEAVE_RATE, 0.0))
    h_div = np.where((role == 1) & ni_married, C.DIVORCE_RATE, 0.0)
    h_death = np.where(age >= C.MORTALITY_AGE_KNOTS[0], np.interp(age, C.MORTALITY_AGE_KNOTS, C.MORTALITY_RATE), 0.0)
    h = h_leave + h_div + h_death
    u = R.random(len(D)) * h
    code = np.where(u < h_leave, np.where(role == 3, 1, 2), np.where(u < h_leave + h_div, 3, 4))
    happen(dp, h, LEAVE, D, code)

    # households: moves within the area, an extra car, a newly licensed teenager, a new spouse
    ni = p["ni_drv"][P]
    ni_age = (s_all[P] - dob[ni]) / 365.25
    owner = p["homeowner"][P].astype(bool)
    hit_move = R.random(len(P)) < 1 - np.exp(-np.where(owner, C.MOVE_RATE["owner"], C.MOVE_RATE["renter"]) * yrs[P])
    movers = P[hit_move]
    day = w0[movers] + 1 + np.floor(R.random(len(movers)) * np.maximum(w1[movers] - w0[movers] - 1, 0)).astype(int)
    ok = w1[movers] - w0[movers] > 1
    parts.append(pd.DataFrame(dict(pol=movers[ok], day=day[ok], kind=MOVE, target=-1, extra=_destinations(sim, movers[ok]))))

    d_pol, d_age = drv.pol.to_numpy(), (s_all[drv.pol.to_numpy()] - dob) / 365.25
    no_car = np.bincount(d_pol[d_act & ~drv.assigned.to_numpy() & (d_age >= 17)], minlength=n)
    happen(P, np.where(no_car[P] > 0, C.VEHICLE_ADD_RATE_NO_CAR, C.VEHICLE_ADD_RATE) * (n_cars[P] < 4), ADD, -1)
    teen = np.array(C.KID_RATE_BY_VEHICLES)[np.clip(p["n_veh"][P], 1, 4) - 1] / C.TEEN_YEARS_AT_HOME
    happen(P, teen * (ni_age >= 36) * (ni_age <= 60) * (p["n_drv"][P] < 5), TEEN, -1)
    spouse = np.bincount(d_pol[d_act & (drv.role.to_numpy() == 1)], minlength=n) > 0
    unmarried = (drv.marital.to_numpy()[ni] != "M") & ~spouse[P]
    happen(P, unmarried * np.interp(ni_age, C.MARRIAGE_AGE_KNOTS, C.MARRIAGE_RATE) * (ni_age >= 18), MARRY, -1)
    happen(P, np.full(len(P), C.COVERAGE_CHANGE["rate"]), COVER, -1)        # a change of cover and nothing else
    return _events(*parts)


def _lease_ends(sim: Sim, V: np.ndarray, last: np.ndarray) -> None:
    """How each lease on cars V, maturing in the term being scheduled (by its end), ends (config.LEASE_END_P): the car
    handed back in the lease's last weeks (by `last`, the term's last day of change: a car due back on the renewal day
    goes the day before, and is not renewed); the lease extended month to month for a few months and the car then
    handed back; or the car bought for its residual value, with cash or with a new loan of that amount (its term and a
    used car's rate drawn now). Sets lease_end, lease_until (the day the car goes back, or is bought: the lessor's
    interest ends then) and, for a loan, buy_months and buy_apr. A buyout is recorded on the car at the first renewal
    on or after it (_record_buyouts); a loss before then already settles as the car was then held (_lender_interest)."""
    if len(V) == 0:
        return
    v, cal = sim.st.v, sim.ref.cal
    n = len(V)
    U = sim.R_lease.random((n, 5))
    z_apr = sim.R_lease.standard_normal(n)
    how = population._pick({k: p for k, p in zip(range(3), C.LEASE_END_P.values())}, U[:, 0])     # 0 back, 1 bought, 2 extended
    m = v["loan_end"][V]
    early = np.floor(U[:, 1] * (C.LEASE_RETURN_EARLY_DAYS + 1)).astype(np.int64)
    lo, hi = C.LEASE_EXTENSION_MONTHS
    extended = truth.months_later(cal, m, lo + np.floor(U[:, 1] * (hi - lo + 1)).astype(np.int64))
    loan = (how == 1) & (U[:, 2] < C.LEASE_PURCHASE_LOAN_P)
    v["lease_end"][V] = np.select([how == 0, how == 2, loan], [truth.LEASE_RETURNED, truth.LEASE_EXTENDED, truth.LEASE_BOUGHT_LOAN],
                                  truth.LEASE_BOUGHT)
    v["lease_until"][V] = np.select([how == 0, how == 2], [np.minimum(m - early, last), extended], m)
    A = C.LOAN_APR
    z = np.clip(sim.st.p["score_z"][v["pol"][V]], -2.0, 2.0)
    apr = np.clip(A["used"] * np.exp(A["score"] * z + A["sigma"] * z_apr), A["low"], A["high"])
    v["buy_months"][V] = np.where(loan, population._pick(C.LEASE_PURCHASE_LOAN_TERM_P, U[:, 3]), 0)
    v["buy_apr"][V] = np.where(loan, np.round(apr, 4), 0.0)


def _record_buyouts(sim: Sim, cars: np.ndarray) -> None:
    """Record the buyout of the leases on `cars` (_lease_ends): bought with cash, the car is owned outright (no
    lienholder, and no gap cover: there is nothing owed); bought with a loan, it is financed from the day of the
    buyout, for the lease's residual value, on the term and rate drawn then (the lender the policy names for the car
    holds the new loan)."""
    v = sim.st.v
    cash, loan = cars[v["lease_end"][cars] == truth.LEASE_BOUGHT], cars[v["lease_end"][cars] == truth.LEASE_BOUGHT_LOAN]
    v["ownership"][cash] = "Owned"
    v["has_gap"][cash] = False
    v["ownership"][loan] = "Financed"
    v["loan_start"][loan], v["loan_months"][loan] = v["lease_until"][loan], v["buy_months"][loan]
    v["loan_amount"][loan], v["loan_apr"][loan], v["loan_balloon"][loan] = v["loan_balloon"][loan], v["buy_apr"][loan], 0.0
    v["loan_end"][loan] = truth.months_later(sim.ref.cal, v["loan_start"][loan], v["loan_months"][loan])


def _settle_buyouts(sim: Sim, cars: np.ndarray, day: np.ndarray) -> None:
    """Cars leaving the policy on `day` whose lease was bought out, or whose loan had its last installment, by then:
    the buyout or payoff is recorded as the car leaves (its latest status owned, or financed with the loan taken to
    buy out the lease; a loan paid off takes its lienholder and gap cover with it), rather than waiting for a renewal
    the car will not reach. Only a car leaving by the valuation date."""
    v = sim.st.v
    cars, day = np.atleast_1d(cars), np.atleast_1d(day)
    due = (v["ownership"][cars] == "Leased") & np.isin(v["lease_end"][cars], [truth.LEASE_BOUGHT, truth.LEASE_BOUGHT_LOAN]) \
        & (day >= v["lease_until"][cars])
    _record_buyouts(sim, cars[due])
    paid = cars[(v["ownership"][cars] == "Financed") & (v["loan_end"][cars] <= day) & (day <= sim.ref.cal.valuation_day)]
    v["ownership"][paid] = "Owned"
    v["has_gap"][paid] = False


def _settle_at_end(sim: Sim, terms: pd.DataFrame) -> None:
    """Cars on a policy that ended (cancelled, or not renewed) whose lease was bought out, or whose loan was paid off,
    by its last day: recorded as the policy ends (the car's latest status owned, or financed), as for a car that
    leaves the policy itself (_settle_buyouts), rather than waiting for a renewal that will not come. `terms`: every term simulated
    (pol, s, e, cancel_day, nonrenewal_reason); a policy's last day is its last term's cancellation, or that term's
    end if it was not renewed. Only a policy ended by the valuation date: one still in force then shows the lease."""
    v = sim.st.v
    last = terms.sort_values(["pol", "s"], kind="stable").groupby("pol").tail(1)
    cancel, e = last.cancel_day.to_numpy(), last.e.to_numpy()
    end = np.where(cancel >= 0, cancel, np.where(last.nonrenewal_reason.to_numpy() != "", e, -1))
    ended = np.full(len(sim.st.p["zi"]), -1, dtype=np.int64)
    ended[last.pol.to_numpy()] = np.where((end >= 0) & (end <= sim.ref.cal.valuation_day), end, -1)
    cars = np.flatnonzero(v["active"] & (ended[v["pol"]] >= 0))
    _settle_buyouts(sim, cars, ended[v["pol"][cars]])


def _handed_back(sim: Sim, cars: np.ndarray, day: np.ndarray) -> None:
    """Leased cars leaving the policy on `day` (traded in or sold) go back to the lessor that day: before the lease's
    end (an early return) or at it, or after it at the end of an extension. A car already bought out is the
    insured's own to trade (and its buyout is recorded as it goes: _settle_buyouts)."""
    v = sim.st.v
    _settle_buyouts(sim, cars, day)
    m = (v["ownership"][cars] == "Leased") & ~(np.isin(v["lease_end"][cars], [truth.LEASE_BOUGHT, truth.LEASE_BOUGHT_LOAN])
                                               & (day >= v["lease_until"][cars]))
    c, d = cars[m], day[m]
    v["lease_end"][c] = np.where(d > v["loan_end"][c], truth.LEASE_EXTENDED, truth.LEASE_RETURNED)
    v["lease_until"][c] = d
    v["buy_months"][c], v["buy_apr"][c] = 0, 0.0


def _destinations(sim: Sim, pols: np.ndarray) -> np.ndarray:
    """New home ZIP for each moving policy: mostly nearby, in proportion to households with a vehicle."""
    z = sim.ref.zips
    if len(pols) == 0:
        return np.zeros(0, dtype=int)
    zi = sim.st.p["zi"][pols]
    lat, lon = z.lat.to_numpy(), z.lon.to_numpy()
    dist = 69 * np.hypot(lat[zi, None] - lat[None, :], (lon[zi, None] - lon[None, :]) * 0.745)
    w = z.households_with_vehicle.to_numpy()[None, :] * np.exp(-dist / C.MOVE_DISTANCE_MILES)
    w[np.arange(len(pols)), zi] = 0.0
    return population.row_choice(w, sim.R)


def _pending_arrivals(sim: Sim, renewing: np.ndarray, s_all: np.ndarray, x_pol: np.ndarray) -> pd.DataFrame:
    """Replacements for cars totalled late last term: on the policy from the start if already bought, else
    an ARRIVAL change on the day they are. Dropped if the policy did not renew."""
    pend, pday = sim.pending, sim.pending_day
    sim.pending, sim.pending_day = np.zeros(0, dtype=int), np.zeros(0, dtype=int)
    pp = sim.st.v["pol"][pend]
    arrive = np.maximum(pday, s_all[pp])
    ok = renewing[pp] & (arrive < x_pol[pp])
    now = ok & (arrive == s_all[pp])
    if now.any():
        first = len(sim.st.v["pol"])
        sim.st.add_vehicles(_draw_replacements(sim, pend[now], arrive[now]))
        np.add.at(sim.st.p["n_veh"], pp[now], 1)
        np.maximum.at(sim.last_change, pp[now], arrive[now])
        # on a policy in the telematics programme, a car on it from the term's first day is monitored from then, on the
        # participation discount, as every car on an enrolled policy at the start of a term is
        v = sim.st.v
        new = np.arange(first, len(v["pol"]))
        new = new[sim.tele.eid[v["pol"][new]] >= 0]
        v["tele_on"][new], v["tele_since"][new] = True, s_all[v["pol"][new]]
        v["tele_disc"][new] = telematics.PARTICIPATION_DISCOUNT
    later = ok & ~now
    return pd.DataFrame(dict(pol=pp[later], day=arrive[later], kind=ARRIVAL, target=pend[later], extra=-1))


def _apply_events(sim: Sim, T: Term, due: pd.DataFrame) -> dict:
    """Apply the changes in `due` (each on its own policy's boundary day). Returns {policy: [labels]}."""
    st, p, R = sim.st, sim.st.p, sim.R
    labels: dict = {}
    # drivers leave first: a death that ends the policy that day (no one to take it over) ends it before anything
    # else would change it, so a car traded or a driver added the same day is not put on a canceled policy
    for kind in [LEAVE] + [k for k in range(len(CHANGE_REASONS)) if k != LEAVE]:
        e = due[due.kind == kind].drop_duplicates(["pol", "target"] if kind in (ARRIVAL, TRADE, LEAVE) else ["pol"])
        if kind == SELL:            # one sale a day, and, apart from it, the record of a car written off
            g = due[due.kind == kind]
            w = g.extra.to_numpy() == WRECKED
            e = pd.concat([g[w].drop_duplicates(["pol"]), g[~w].drop_duplicates(["pol"])])
        if kind != LEAVE:
            ended = (T.cancel_day[e.pol.to_numpy()] >= 0) & (T.cancel_day[e.pol.to_numpy()] <= e.day.to_numpy())
            e = e[~ended]
        if len(e) == 0:
            continue
        pol, day, tgt, extra = (e[c].to_numpy() for c in ("pol", "day", "target", "extra"))
        v = st.v
        n_cars = np.bincount(v["pol"][v["active"]], minlength=len(T.s))
        if kind == ARRIVAL:
            ok = np.ones(len(e), dtype=bool)
            st.add_vehicles(_draw_replacements(sim, tgt, day))
            np.add.at(p["n_veh"], pol, 1)
        elif kind == TRADE:
            ok = v["active"][tgt]
            _handed_back(sim, tgt[ok], day[ok])
            st.retire(tgt[ok], day[ok], REMOVAL_REASONS.index("Replaced"))
            st.add_vehicles(_draw_replacements(sim, tgt[ok], day[ok]))
        elif kind == SELL:
            wrecked = extra == WRECKED                  # already gone: the endorsement only records it
            sold = v["active"][tgt] & (n_cars[pol] >= 2) & ~wrecked
            ok = sold | wrecked
            _handed_back(sim, tgt[sold], day[sold])
            st.retire(tgt[sold], day[sold], REMOVAL_REASONS.index("Sold"))
            np.subtract.at(p["n_veh"], pol[sold], 1)
            np.maximum.at(T.last_gone, pol[sold], day[sold])
        elif kind == LEAVE:
            ok = _drivers_leave(sim, T, pol, day, tgt, extra)
        elif kind == MARRY:
            drv = sim.pop.drv
            ni = p["ni_drv"][pol]
            ok = drv.marital.to_numpy()[ni] != "M"
            if ok.any():
                _marry(sim, pol[ok], day[ok])
        elif kind == TEEN:
            ages, probs = zip(*C.TEEN_LICENCE_AGE_P.items())
            age = R.choice(ages, len(e), p=probs) + R.random(len(e)) * 0.95
            # each parent on the policy was at least 18 when the child was born
            age = np.minimum(age, (day - _youngest_parent_dob(sim, pol)) / 365.25 - 18)
            ok = age >= 16
            if ok.any():
                kids = _new_drivers(sim, pol[ok], day[ok], role=3, age=age[ok], male=R.random(ok.sum()) < 0.5,
                                    licensed=day[ok], marital="S")
                _give_spare_car(sim, pol[ok], day[ok], kids)
        elif kind == ADD:
            ok = n_cars[pol] < 4
            _add_vehicles(sim, pol[ok], day[ok], np.full(ok.sum(), -1))
        elif kind == COVER:
            ok = _change_cover(sim, pol, day)
        else:   # MOVE
            ok = np.ones(len(e), dtype=bool)
            _move(sim, pol, day, extra)
        for q in pol[ok]:
            labels.setdefault(int(q), []).append(CHANGE_REASONS[kind])
    return labels


def _drivers_leave(sim: Sim, T: Term, pol, day, who, code) -> np.ndarray:
    """Drivers leave a policy (codes: 1 child or 2 other adult moved out, 3 divorce, 4 death, 5 death in a crash,
    recorded as 4). A leaving driver's own car usually goes with them; otherwise another household driver takes it
    over. Returns which of the drivers left (not one already gone: a teenager killed in a crash who was to move
    out later)."""
    st, p, R = sim.st, sim.st.p, sim.R
    drv = sim.pop.drv
    ok = drv.active.to_numpy()[who]
    went = np.zeros(len(who), dtype=bool)
    pol, day, who, code = pol[ok], day[ok], who[ok], np.where(code[ok] == CRASH_DEATH, 4, code[ok])
    active = drv.active.to_numpy().copy()
    role, marital = drv.role.to_numpy().copy(), drv.marital.to_numpy().copy()
    removed, why = drv.removed_day.to_numpy().copy(), drv.removal_reason.to_numpy().copy()
    d_pol = drv.pol.to_numpy()
    dying = set(zip(who[code == 4].tolist(), day[code == 4].tolist()))    # (a couple killed together: no widow)
    for q, d, w, c in zip(pol, day, who, code):
        # two drivers of one policy can leave on the same day, so each is judged as the policy now stands
        if c == 3 and role[w] != 1:
            continue    # no longer a spouse: widowed earlier today, and now the named insured
        if w == p["ni_drv"][q]:      # the named insured died: a surviving spouse takes the policy over, or it is cancelled
            spouse = np.flatnonzero((d_pol == q) & active & (role == 1))
            spouse = np.array([s_ for s_ in spouse if (int(s_), int(d)) not in dying], dtype=int)  # not dying today too
            if len(spouse):
                s0 = spouse[0]
                role[s0], marital[s0], p["ni_drv"][q] = 0, "W", s0
                sim.marital.add(s0, d, 0)
                sim.ni.add(q, d, s0)
            else:                    # no one to take it over: cancelled, and the named insured shown as deceased
                _cancel(T, np.array([q]), np.array([d]), "Insured Deceased")
        elif c == 3:                 # both are divorced: the named insured, and the spouse who leaves
            marital[p["ni_drv"][q]] = "D"
            sim.marital.add(p["ni_drv"][q], d, 0)
            marital[w] = "D"
            sim.marital.add(w, d, 0)
        elif c == 4 and role[w] == 1 and (int(p["ni_drv"][q]), int(d)) not in dying:
            marital[p["ni_drv"][q]] = "W"
            sim.marital.add(p["ni_drv"][q], d, 0)
        active[w], removed[w], why[w] = False, d, c
        p["n_drv"][q] -= 1
    drv["active"], drv["role"], drv["marital"] = active, role, marital
    drv["removed_day"], drv["removal_reason"] = removed, why
    left = ~active[who]
    went[np.flatnonzero(ok)[left]] = True
    # a policy the death ended (no one to take it over) keeps its cars as they were: nothing is handed over
    ended = (T.cancel_day[pol] >= 0) & (T.cancel_day[pol] <= day)
    left &= ~ended
    _hand_over_cars(sim, T, who[left], day[left], code[left])
    return went


def _hand_over_cars(sim: Sim, T: Term, who, day, code) -> None:
    st, p, R = sim.st, sim.st.p, sim.R
    v, drv = st.v, sim.pop.drv
    take_p = np.array([0.0, C.TAKES_CAR_P["child"], C.TAKES_CAR_P["other"], C.TAKES_CAR_P["divorce"], C.TAKES_CAR_P["death"]])
    owner_day = dict(zip(who, day))
    owner_code = dict(zip(who, code))
    cars = np.flatnonzero(v["active"] & np.isin(v["primary_drv"], who))
    d_assigned = drv.assigned.to_numpy().copy()
    kept, when = [], []
    for car in cars:
        q, w = v["pol"][car], v["primary_drv"][car]
        n_cars = np.count_nonzero(v["active"] & (v["pol"] == q))
        if n_cars > 1 and R.random() < take_p[owner_code[w]]:
            _settle_buyouts(sim, np.array([car]), np.array([owner_day[w]]))
            st.retire(np.array([car]), np.array([owner_day[w]]), REMOVAL_REASONS.index("Left With Driver"))
            p["n_veh"][q] -= 1
            T.last_gone[q] = max(T.last_gone[q], owner_day[w])
            continue
        v["primary_drv"][car], v["extra_vehicle"][car] = _driver_for_car(sim, q, d_assigned, owner_day[w])
        kept.append(car)
        when.append(owner_day[w])
    # the car is now driven as its new driver drives: their commute, age and employment, and whether it is an extra
    # car for them, give its mileage and use from the handover (dated, so earlier periods keep theirs)
    _redraw_mileage(sim, np.array(kept, dtype=np.int64), np.array(when, dtype=np.int64))


def _driver_for_car(sim: Sim, pol: int, assigned: np.ndarray, day: int = None) -> tuple[int, bool]:
    """Who drives a car that needs a new main driver: a current driver without a car of their own if there is
    one, else the named insured (as an extra household car if they already have one). Updates `assigned`."""
    drv, p = sim.pop.drv, sim.st.p
    free = (drv.pol.to_numpy() == pol) & drv.active.to_numpy() & ~assigned
    if day is not None:
        free &= (day - drv.dob_day.to_numpy()) / 365.25 >= 16
    free = np.flatnonzero(free)
    who = int(free[0]) if len(free) else int(p["ni_drv"][pol])
    extra = bool(assigned[who])
    assigned[who] = True
    return who, extra


def _youngest_parent_dob(sim: Sim, pol) -> np.ndarray:
    """The later birth day of each policy's named insured and spouse on the policy (if any)."""
    drv = sim.pop.drv
    dob = drv.dob_day.to_numpy()[sim.st.p["ni_drv"][pol]]
    sp = drv[(drv.role.to_numpy() == 1) & drv.active.to_numpy()]
    sp_dob = pd.Series(sp.dob_day.to_numpy()).groupby(sp.pol.to_numpy()).max().reindex(pol).to_numpy()
    return np.where(np.isnan(sp_dob), dob, np.maximum(dob, np.nan_to_num(sp_dob))).astype(np.int64)


def _new_drivers(sim: Sim, pol, day, role, age, male, licensed, marital) -> np.ndarray:
    """Add drivers to policies from `day`. Returns their IDs. Adults bring a driving record with them."""
    st, p, R, ref, cal = sim.st, sim.st.p, sim.R, sim.ref, sim.ref.cal
    drv = sim.pop.drv
    m = len(pol)
    dob = np.floor(day - age * 365.25).astype(int)
    zr = ref.zips.iloc[p["zi"][pol]]
    in_city = (zr.region == "City of Chicago").to_numpy()
    employed, commute = population.draw_commute(R, age, zr, in_city)
    if role == 3:
        employed, commute = np.zeros(m, dtype=bool), np.zeros(m)
    ni = p["ni_drv"][pol]
    u_keep = R.random(m)
    ids = len(drv) + np.arange(m)
    # a teen takes the household's group and surname; a spouse or other adult usually shares the group (names.py)
    p_same = {1: names.SAME_GROUP_SPOUSE, 2: names.SAME_GROUP_OTHER_ADULT}.get(role, 1.0)
    group = ref.names.related_group(R, drv.race_group.to_numpy()[ni], ref.names.zip_mix(zr), p_same)
    own = ref.names.surname(R, group)
    rename = np.zeros(m, dtype=bool)
    if role == 3:
        last = _household_surname(drv, pol, ni)
    else:
        # a new spouse (names.KEPT_OWN_SURNAME): a wife keeps her surname or takes the named insured's; a husband keeps
        # his, and a woman named insured takes it from the wedding day unless she keeps her own
        husband = male & ~drv.male.to_numpy()[ni]
        keep = u_keep < names.KEPT_OWN_SURNAME[np.where(husband, drv.race_group.to_numpy()[ni], group)]
        last = np.where(husband | keep, own, drv.last_name.to_numpy()[ni])
        rename = husband & ~keep
    # no one shares a full name with anyone who has been on the policy: a clash is named again
    first = ref.names.first_name(R, group, male, np.floor(cal.year_frac(dob)).astype(int))
    on = drv[np.isin(drv.pol.to_numpy(), pol)]
    taken = set(zip(on.pol.to_numpy().tolist(), on.first_name.to_numpy().tolist(), on.last_name.to_numpy().tolist()))
    # a new spouse may come to share the named insured's surname, so does not share their first name either
    ni_first = drv.first_name.to_numpy()[ni]
    # (nor the first name of the policy's excluded household member, who is listed with its drivers: config.EXCLUDED)
    ex = getattr(sim.pop, "excl", None)
    barred = dict(zip(ex.pol.to_numpy().tolist(), ex.first_name.to_numpy().tolist())) if ex is not None and len(ex) else {}
    for _ in range(20):
        clash = np.array([(q, f, l) in taken or barred.get(q) == f
                          for q, f, l in zip(pol.tolist(), first.tolist(), np.asarray(last).tolist())], dtype=bool) \
            | ((role == 1) & (first == ni_first))
        if not clash.any():
            break
        first[clash] = ref.names.first_name(R, group[clash], np.asarray(male)[clash],
                                            np.floor(cal.year_frac(dob[clash])).astype(int))
    new = pd.DataFrame(dict(
        pol=pol, role=role, age=age, drv=ids, ord=p["n_drv"][pol], male=male, marital=marital, dob_day=dob,
        licensed_day=licensed, latent=R.gamma(C.LATENT_GAMMA_SHAPE, 1 / C.LATENT_GAMMA_SHAPE, m) * p["household_factor"][pol],
        good_grades=(role == 3) & (R.random(m) < C.GOOD_STUDENT_GRADES_P),
        school_end_day=dob + (population.school_end_age(R, m) * 365.25).astype(int), commute_miles=commute, employed=employed,
        first_name=first, race_group=group, last_name=last, assigned=False, added_day=day,
        removed_day=-1, removal_reason=0, active=True))
    sim.pop.drv = pd.concat([drv, new[drv.columns]], ignore_index=True)
    if rename.any():
        d, who = sim.pop.drv, ni[rename]
        sim.name_changes.append(pd.DataFrame(dict(drv=who, day=np.broadcast_to(day, m)[rename],
                                                  old=d.last_name.to_numpy()[who])))
        last_now = d.last_name.to_numpy().copy()
        last_now[who] = own[rename]
        d["last_name"] = last_now
    sim.marital.add(ids, day, marital == "M")
    np.add.at(p["n_drv"], pol, 1)
    t0 = np.maximum(day - C.LOOKBACK_DAYS, licensed)
    inc = [population.violations(new, t0, np.full(m, cal.valuation_day), R, cal)]
    if role != 3:      # an adult joining arrives with accidents from a previous insurer
        hazard = sim.pop.zip_truth.true_crash_hazard.to_numpy()[p["zi"][pol]]
        inc.append(population.prior_accidents(R, new.assign(assigned=True), t0, day, day, hazard, cal))
    inc = pd.concat(inc, ignore_index=True)
    inc["pol"] = sim.pop.drv.pol.to_numpy()[inc.drv.to_numpy()]
    inc["conviction_day"] = population.conviction_days(sim.R_conv, cal, inc)
    sim.pop.incidents = pd.concat([sim.pop.incidents, inc[sim.pop.incidents.columns]], ignore_index=True)
    sim.recs.add(inc.drv, inc.day, inc.kind.map(KIND), inc.known_day, offense(inc), inc.conviction_day)
    return ids


def _household_surname(drv: pd.DataFrame, pol: np.ndarray, ni: np.ndarray) -> np.ndarray:
    """The surname a household's children carry: the husband's when a woman named insured is married to him (she
    may have kept her own), otherwise the named insured's."""
    last = drv.last_name.to_numpy()[ni].copy()
    h = drv[(drv.role.to_numpy() == 1) & drv.active.to_numpy() & drv.male.to_numpy()]
    husband = pd.Series(h.last_name.to_numpy(), index=h.pol.to_numpy())
    husband = husband[~husband.index.duplicated(keep="last")].reindex(pol).to_numpy()
    use = ~drv.male.to_numpy()[ni] & pd.notna(husband)
    last[use] = husband[use]
    return last


def _marry(sim: Sim, pol, day) -> None:
    p, R, drv = sim.st.p, sim.R, sim.pop.drv
    ni = p["ni_drv"][pol]
    ni_age = (day - drv.dob_day.to_numpy()[ni]) / 365.25
    age = np.clip(ni_age + R.normal(0, 3.5, len(pol)), 18, 90)
    male = ~drv.male.to_numpy()[ni] ^ (R.random(len(pol)) < 0.03)
    # (first licensed at an age drawn as the opening population's is: population.licence_age)
    u_lic = -np.expm1(-R.exponential(0.8, len(pol)) / 0.8)
    transit = sim.ref.zips.pct_commute_transit.to_numpy()[sim.st.p["zi"][pol]]
    licensed = (day - (age - population.licence_age(u_lic, age, transit)) * 365.25).astype(int)
    marital = drv.marital.to_numpy().copy()
    marital[ni] = "M"
    drv["marital"] = marital
    sim.marital.add(ni, day, 1)
    spouse = _new_drivers(sim, pol, day, role=1, age=age, male=male, licensed=licensed, marital="M")
    brings = R.random(len(pol)) < C.SPOUSE_BRINGS_CAR_P
    _add_vehicles(sim, pol[brings], day[brings], spouse[brings])
    _give_spare_car(sim, pol[~brings], day[~brings], spouse[~brings])


def _add_vehicles(sim: Sim, pol, day, primary) -> None:
    """A household buys an additional car. Its driver is `primary`, or a driver with no car of their own,
    or the named insured (as an extra household car)."""
    if len(pol) == 0:
        return
    st, p, R, ref, cal = sim.st, sim.st.p, sim.R, sim.ref, sim.ref.cal
    v, drv = st.v, sim.pop.drv
    d_assigned = drv.assigned.to_numpy().copy()
    dob = drv.dob_day.to_numpy()
    primary, extra = primary.copy(), np.zeros(len(pol), dtype=bool)
    for i, q in enumerate(pol):
        if primary[i] < 0:
            primary[i], extra[i] = _driver_for_car(sim, q, d_assigned, day[i])
        else:
            d_assigned[primary[i]] = True
    zi = p["zi"][pol]
    density = ref.zips.population_density_sqmi.to_numpy()[zi]
    in_city = (ref.zips.region.to_numpy() == "City of Chicago")[zi]
    # bought new or used (_purchases); a used one is as old as the cars households already have
    bought_new, u_year, _ = _purchases(sim, pol, np.zeros(len(pol), dtype=bool))
    new = population.draw_vehicles(ref, R, pol, cal.year_frac(day), p["inc_rel"][pol], density,
                                   age_scale=C.FLEET_AGE["scale"], age_shape=C.FLEET_AGE["shape"],
                                   bought_new=bought_new, day=day, u_year=u_year)
    new["true_miles"], new["reported_miles"], new["use"] = population.draw_mileage(
        R, drv.commute_miles.to_numpy()[primary], (day - dob[primary]) / 365.25, drv.employed.to_numpy()[primary], extra, in_city)
    new["parking"] = population.draw_parking(R, density, p["homeowner"][pol].astype(bool))
    vage = (cal.year_frac(day) - new.model_year.to_numpy()).clip(0)
    new["ownership"] = population.draw_ownership(R, vage, acquired=True, new=bought_new)   # (a lease only on a new car)
    p_full = population.full_coverage_probability(vage, p["inc_rel"][pol], p["score_z"][pol], p["tier"][pol])
    new["has_coll"] = (new.ownership.to_numpy() != "Owned") | (R.random(len(pol)) < p_full)
    new["has_comp"] = new.has_coll | (R.random(len(pol)) < C.P_COMP_ONLY)
    new["full_glass"] = new.has_comp & (R.random(len(pol)) < C.FULL_GLASS_P)
    new["has_rent"], new["rent_opt"], new["has_tow"] = population.draw_addons(R, new.has_coll.to_numpy(), new.has_comp.to_numpy())
    new["has_umpd"] = _umpd(sim, new.has_coll.to_numpy())
    new["coll_ded_opt"], new["comp_ded_opt"] = population.draw_deductibles(R, p["inc_rel"][pol], p["score_z"][pol])
    new["added_day"] = new["bought_day"] = day
    population.equip_cars(sim.R_car, cal, new, p["score_z"][pol], new=bought_new)
    _affordable(new, day, cal)
    # ranks are never reused: a car written off keeps its rank for the replacement on its way
    last_rank = np.full(len(p["zi"]), -1)
    np.maximum.at(last_rank, v["pol"], v["rank"])
    new["rank"] = last_rank[pol] + 1 + (pd.Series(pol).groupby(pol).cumcount().to_numpy())
    new["primary_drv"], new["extra_vehicle"] = primary, extra
    new["veh"] = len(v["pol"]) + np.arange(len(pol))
    new["added_day"], new["removed_day"], new["active"] = day, -1, True
    new["removal_reason"], new["replaces"], new["salvage_title"] = 0, -1, False
    new["salvage_day"], new["removal_known"], new["lost_unknown"] = -10 ** 9, -1, False
    new["salvage_known"] = -1
    st.add_vehicles(new)
    np.add.at(p["n_veh"], pol, 1)


def _move(sim: Sim, pol, day, new_zi) -> None:
    """The household moves within the area: new garaging ZIP, perhaps a different tenure and parking, and a new
    commute for each working driver, so each car's mileage and use are drawn again (and reported at the change)."""
    st, p, R, ref = sim.st, sim.st.p, sim.R, sim.ref
    v = st.v
    owner = p["homeowner"][pol].astype(bool)
    p["homeowner"][pol] = R.random(len(pol)) < np.where(owner, C.OWNER_AFTER_MOVE_P["owner"], C.OWNER_AFTER_MOVE_P["renter"])
    p["zi"][pol] = new_zi
    sim.home.add(pol, day, p["homeowner"][pol])
    # a home bought is often insured with the company (the multi-policy discount, from the move), and a home sold
    # takes its policy with it unless the household keeps another (config.BUNDLE_CHANGE)
    bc, u_home = C.BUNDLE_CHANGE, sim.R_review.random(len(pol))
    now, has = p["homeowner"][pol].astype(bool), p["multi_policy"][pol].astype(bool)
    p["multi_policy"][pol] = np.where(~owner & now & ~has, u_home < bc["with_new_home"],
                                      np.where(owner & ~now & has, u_home < bc["keep_without_home"], has))
    _record_account(sim, np.asarray(pol), day, score=False)
    where = np.zeros(len(p["zi"]), dtype=bool)
    where[pol] = True
    cars = np.flatnonzero(v["active"] & where[v["pol"]])
    v["zi"][cars] = p["zi"][v["pol"][cars]]
    v["parking"][cars] = population.draw_parking(R, ref.zips.population_density_sqmi.to_numpy()[v["zi"][cars]],
                                                 p["homeowner"][v["pol"][cars]].astype(bool))
    drv = sim.pop.drv
    when = np.zeros(len(p["zi"]), dtype=np.int64)
    when[pol] = day
    d = np.flatnonzero(drv.active.to_numpy() & where[drv.pol.to_numpy()])
    zr = ref.zips.iloc[p["zi"][drv.pol.to_numpy()[d]]]
    age = (when[drv.pol.to_numpy()[d]] - drv.dob_day.to_numpy()[d]) / 365.25
    _, commute = population.draw_commute(R, age, zr, (zr.region == "City of Chicago").to_numpy())
    miles = drv.commute_miles.to_numpy().copy()
    miles[d] = np.where(drv.employed.to_numpy()[d], commute, 0)         # the same job, a new journey to it
    drv["commute_miles"] = miles
    _redraw_mileage(sim, cars, when[v["pol"][cars]])


def _redraw_mileage(sim: Sim, cars: np.ndarray, day: np.ndarray) -> None:
    """Annual mileage (true and reported) and use of vehicles `cars` from their primary drivers as of `day`."""
    if len(cars) == 0:
        return
    v, drv = sim.st.v, sim.pop.drv
    primary = v["primary_drv"][cars]
    in_city = (sim.ref.zips.region.to_numpy() == "City of Chicago")[v["zi"][cars]]
    old = v["true_miles"][cars].astype(float).copy()
    # (the odometer is read that day, at the old rate, and runs on from it at the new one: truth.odometer)
    day = np.broadcast_to(day, len(cars))
    v["odo_at"][cars] = truth.odometer(v, cars, np.maximum(day, v["odo_day"][cars]))
    v["odo_day"][cars] = np.maximum(day, v["odo_day"][cars])
    v["true_miles"][cars], v["reported_miles"][cars], v["use"][cars] = population.draw_mileage(
        sim.R, drv.commute_miles.to_numpy()[primary], (day - drv.dob_day.to_numpy()[primary]) / 365.25,
        drv.employed.to_numpy()[primary], v["extra_vehicle"][cars], in_city)
    v["mile_rel"][cars] = v["true_miles"][cars] / C.MILEAGE_REFERENCE
    v["use_factor"][cars] = np.where(v["use"][cars] == "Business", C.BUSINESS_USE_FACTOR, 1.0)
    sim.mile_changes.append(pd.DataFrame(dict(car=cars.astype(np.int64), day=np.broadcast_to(day, len(cars)).astype(np.int64),
                                              old=old, new=v["true_miles"][cars].astype(float))))


def _miles_then(sim: Sim, car, s, e) -> np.ndarray:
    """Each car's true annual mileage over days [s, e), weighted by the days at each level: what it was driven then,
    whatever changed later (sim.mile_changes; the arrays hold only the latest)."""
    car, s, e = (np.asarray(a, dtype=np.int64) for a in (car, s, e))
    now = sim.st.v["true_miles"][car].astype(float)
    if not sim.mile_changes or len(car) == 0:
        return now
    ch = pd.concat(sim.mile_changes, ignore_index=True)
    w = pd.DataFrame(dict(i=np.arange(len(car)), car=car, s=s, e=e)).merge(ch, on="car")
    w = w[w.day.to_numpy() > w.s.to_numpy()].sort_values(["i", "day"], kind="stable")
    # the level at the start is the one the first later change replaced (or today's, if none came later)
    first = w.groupby("i").head(1)
    level = now.copy()
    level[first.i.to_numpy()] = first.old.to_numpy()
    inside = w[w.day.to_numpy() < w.e.to_numpy()]
    span = np.maximum(e - s, 1)
    total = level * span + np.bincount(inside.i.to_numpy(), (inside.new - inside.old).to_numpy()
                                       * (inside.e - inside.day).to_numpy(), len(car))
    return total / span


def _contract_ended(v: dict, cars: np.ndarray, day) -> np.ndarray:
    """Whether each car's loan had its last installment, or its lease was bought out with cash, by `day`: the lender's
    or lessor's interest has ended, and with it the gap cover only a loan or lease needs. (A lease bought out with a
    loan is financed by the new loan, gap cover and all.) From the contracts' own dates, not the car's ownership as
    recorded now, so the answer for a day is the same whenever it is asked: a payoff or buyout recorded later (at a
    renewal, or as the car or the policy leaves) does not change it. The loan columns hold the car's loan (the one it
    was bought with, or the one taken to buy out its lease, from the buyout day: _record_buyouts), or else the
    lease's own term, with its residual still to pay at the end (a balloon), which is not a loan."""
    cars = np.asarray(cars)
    loan = (v["loan_start"][cars] != truth.NO_LOAN) & (v["loan_balloon"][cars] == 0)
    return ((loan & (v["loan_end"][cars] <= day))
            | ((v["lease_end"][cars] == truth.LEASE_BOUGHT) & (v["lease_until"][cars] <= day)))


def _stepped_down(has_coll, coll_opt, comp_opt, worth) -> tuple[np.ndarray, np.ndarray]:
    """A car with collision cover that has lost value has its collision deductible stepped down to one worth insuring
    over (population.affordable_deductible: config.MAX_DEDUCTIBLE_SHARE), and its comprehensive deductible kept no more
    than one option above it. Returns the (collision, comprehensive) options."""
    has_coll, coll_opt, comp_opt = np.asarray(has_coll, dtype=bool), np.asarray(coll_opt), np.asarray(comp_opt)
    low = np.where(has_coll, population.affordable_deductible(coll_opt, worth), coll_opt)
    return low, np.where(low < coll_opt, np.minimum(comp_opt, low + 1), comp_opt)


def _scheduled_at_renewal(sim: Sim, renewing: np.ndarray, s_all: np.ndarray, offer_day: np.ndarray) -> None:
    """What the company changes itself at each renewing policy's renewal, all known on its offer day (`offer_day`, per
    policy: the day its terms were first rated) and so priced in the offer (evaluate_offers): a loan whose last
    installment came by then is paid off (owned, without gap cover), a lease bought out by then is recorded (owned, or
    financed with the loan taken to buy it), and a car that has lost value has its collision deductible stepped down
    to one worth insuring over on its value at the renewal. A payoff or buyout after the offer day is recorded at the
    next renewal, or when the car or the policy leaves (_settle_buyouts, _settle_at_end). A car on a salvage title is
    left to _salvage_at_renewal. A car written off by the renewal date that the company learns of only after the offer
    day is still on its books, and on the renewal as issued (_issued_before_known): the offer priced these changes on
    it too, so they are made to it as well."""
    v = sim.st.v
    vp = v["pol"]
    wreck = np.isin(v["removal_reason"], [REMOVAL_REASONS.index("Total Loss"), REMOVAL_REASONS.index("Destroyed or Stolen")])
    unknown = ~v["active"] & wreck & (v["removed_day"] >= 0) & (v["removed_day"] <= s_all[vp]) & (v["removal_known"] > offer_day[vp])
    idx = np.flatnonzero((v["active"] | unknown) & renewing[vp] & ~v["salvage_title"])
    pol = vp[idx]
    paid_off = idx[(v["ownership"][idx] == "Financed") & (v["loan_end"][idx] <= offer_day[pol])]
    v["ownership"][paid_off] = "Owned"
    v["has_gap"][paid_off] = False
    _record_buyouts(sim, idx[(v["ownership"][idx] == "Leased") & (v["lease_until"][idx] <= offer_day[pol])
                             & np.isin(v["lease_end"][idx], [truth.LEASE_BOUGHT, truth.LEASE_BOUGHT_LOAN])])
    v["coll_ded_opt"][idx], v["comp_ded_opt"][idx] = _stepped_down(v["has_coll"][idx], v["coll_ded_opt"][idx], v["comp_ded_opt"][idx],
                                                                   truth.car_value(v, idx, s_all[pol], sim.ref.cal))


def _renewal_changes(sim: Sim, renewing: np.ndarray, s_all: np.ndarray, ty: np.ndarray, change: np.ndarray,
                     offer_day: np.ndarray) -> None:
    """The customers' coverage changes at renewal: a few loans are paid off early (the customer's own doing: the lender's
    interest ends, and with it gap cover), older owned cars drop collision, and after a large increase some customers
    raise their deductibles. (A car on a salvage title is not among them: it loses its physical damage cover once the
    company knows of it, _salvage_at_renewal.) What the company changes itself, a loan's scheduled payoff or a lease's
    buyout by the offer day and a deductible stepped down as the car loses value, comes before them and is priced in
    the offer (_scheduled_at_renewal); a deductible a customer raises past what the car is worth is stepped down again."""
    st, R, cal = sim.st, sim.R, sim.ref.cal
    v = st.v
    idx = np.flatnonzero(v["active"] & renewing[v["pol"]] & ~v["salvage_title"])
    pol = v["pol"][idx]
    early = R.random(len(idx)) < 1 - np.exp(-ty[pol] * C.EARLY_PAYOFF_RATE)
    paid_off = idx[(v["ownership"][idx] == "Financed") & early]
    v["ownership"][paid_off] = "Owned"
    v["has_gap"][paid_off] = False
    age = cal.year_frac(s_all[pol]) - v["model_year"][idx]
    h = np.interp(age, C.DROP_PD_AGE_KNOTS, C.DROP_PD_RATE)
    drop = idx[(v["ownership"][idx] == "Owned") & v["has_coll"][idx] & (R.random(len(idx)) < 1 - np.exp(-h * ty[pol]))]
    keep_comp = R.random(len(drop)) < C.KEEP_COMP_WHEN_DROPPING_COLL_P
    v["has_coll"][drop], v["has_comp"][drop], v["has_rent"][drop] = False, keep_comp, False
    v["has_gap"][drop] = False
    v["full_glass"][drop] &= keep_comp
    v["has_tow"][drop] &= keep_comp
    v["has_umpd"][drop] = _umpd(sim, np.zeros(len(drop), dtype=bool))     # offered once the car has no collision
    rd = C.RAISE_DEDUCTIBLE
    p_up = np.clip(rd["base"] + rd["per_increase"] * np.maximum(change[pol] - 0.10, 0), 0, rd["cap"])
    up = idx[v["has_coll"][idx] & (v["coll_ded_opt"][idx] < len(C.COLL_DEDUCTIBLES) - 1) & (R.random(len(idx)) < p_up)]
    v["coll_ded_opt"][up] += 1
    v["comp_ded_opt"][up] = np.minimum(v["comp_ded_opt"][up] + 1, len(C.COMP_DEDUCTIBLES) - 1)
    # (a deductible raised past one worth insuring over is stepped down again: config.MAX_DEDUCTIBLE_SHARE)
    v["coll_ded_opt"][idx], v["comp_ded_opt"][idx] = _stepped_down(v["has_coll"][idx], v["coll_ded_opt"][idx], v["comp_ded_opt"][idx],
                                                                   truth.car_value(v, idx, s_all[pol], cal))
    # liability limits: some customers buy higher limits; after a large increase a few buy lower ones
    p = st.p
    pols = np.flatnonzero(renewing)
    lc = C.LIMIT_CHANGE
    u = R.random(len(pols))
    up = (u < lc["up"] * ty[pols]) & (p["bi_opt"][pols] < len(C.BI_LIMITS) - 1)
    down = (u > 1 - (lc["down"] + lc["down_per_increase"] * np.maximum(change[pols] - 0.10, 0)) * ty[pols]) & (p["bi_opt"][pols] > 0)
    step = up.astype(int) - down.astype(int)
    follows = p["um_opt"][pols] == p["bi_opt"][pols]          # uninsured motorist limits usually match liability
    p["bi_opt"][pols] += step
    p["um_opt"][pols] = np.where(follows, p["bi_opt"][pols], np.minimum(p["um_opt"][pols], p["bi_opt"][pols]))


def _change_cover(sim: Sim, pol, day) -> np.ndarray:
    """Mid-term coverage changes (config.COVERAGE_CHANGE), one per policy in `pol` on `day`, on one of its cars at
    random or on the policy's liability limits. A change that is not open to the household (no collision to drop, an
    add-on it already has) becomes a change of limits, a step in the drawn direction or, at the end of the scale, the
    other way: every policy changes something. Returns that (all True)."""
    st, R, cal = sim.st, sim.R, sim.ref.cal
    v, p, cc = st.v, st.p, C.COVERAGE_CHANGE
    kinds = list(cc["mix"])
    what = R.choice(len(kinds), len(pol), p=list(cc["mix"].values()))
    u_car, u_up, u_opt = R.random(len(pol)), R.random(len(pol)), R.random(len(pol))
    live = np.flatnonzero(v["active"] & ~v["salvage_title"])
    by_pol = pd.Series(np.arange(len(live))).groupby(v["pol"][live]).indices
    for i, (q, d) in enumerate(zip(pol, day)):
        cars = live[by_pol[q]] if q in by_pol else live[:0]
        kind, step, done = kinds[what[i]], (1 if u_up[i] < cc["raise_p"] else -1), False
        if len(cars) and kind != "limits":
            car = cars[int(u_car[i] * len(cars))]
            if kind == "deductible" and v["has_coll"][car]:
                worth = truth.car_value(v, np.array([car]), np.array([d]), cal)[0]
                new = int(population.affordable_deductible(np.clip(v["coll_ded_opt"][car] + step, 0, len(C.COLL_DEDUCTIBLES) - 1), worth))
                if new != v["coll_ded_opt"][car]:
                    v["coll_ded_opt"][car] = new
                    v["comp_ded_opt"][car] = min(max(v["comp_ded_opt"][car] + step, 0), new + 1, len(C.COMP_DEDUCTIBLES) - 1)
                    done = True
            elif kind == "deductible" and v["has_comp"][car]:
                new = v["comp_ded_opt"][car] + step
                if 0 <= new <= min(v["coll_ded_opt"][car] + 1, len(C.COMP_DEDUCTIBLES) - 1):
                    v["comp_ded_opt"][car] = new
                    done = True
            elif kind == "add_on":
                if v["has_coll"][car] and not v["has_rent"][car]:
                    v["has_rent"][car] = done = True
                    v["rent_opt"][car] = int(np.searchsorted(np.cumsum(C.RENTAL_OPTION_P), u_opt[i]).clip(0, len(C.RENTAL_OPTIONS) - 1))
                elif v["has_comp"][car] and not v["has_tow"][car]:
                    v["has_tow"][car] = done = True
                elif v["has_comp"][car] and not v["full_glass"][car]:
                    v["full_glass"][car] = done = True
            elif (kind == "drop_collision" and v["ownership"][car] == "Owned" and v["has_coll"][car]
                  and cal.year_frac(d) - v["model_year"][car] >= cc["drop_age"]):
                keep_comp = u_opt[i] < C.KEEP_COMP_WHEN_DROPPING_COLL_P
                v["has_coll"][car], v["has_comp"][car], v["has_rent"][car] = False, keep_comp, False
                v["full_glass"][car] &= keep_comp
                v["has_tow"][car] &= keep_comp
                done = True
        if not done:
            new = p["bi_opt"][q] + step
            new = new if 0 <= new < len(C.BI_LIMITS) else p["bi_opt"][q] - step
            follows = p["um_opt"][q] == p["bi_opt"][q]          # uninsured motorist limits usually match liability
            p["bi_opt"][q] = new
            p["um_opt"][q] = new if follows else min(p["um_opt"][q], new)
    return np.ones(len(pol), dtype=bool)


def _work_changes(sim: Sim, renewing: np.ndarray, s_all: np.ndarray, ty: np.ndarray) -> None:
    """First jobs and retirement (population.employment_changes), declared at the renewal: a driver who started work
    during the term just ended has a journey to it (drawn as for anyone in work where they live), one who stopped
    has none, and the car each mainly drives is redeclared from the renewal date, its use and its mileage
    (_redraw_mileage)."""
    drv, v, p, R = sim.pop.drv, sim.st.v, sim.st.p, sim.R_life
    u = R.random(len(drv))
    d = np.flatnonzero(drv.active.to_numpy() & renewing[drv.pol.to_numpy()])
    pol = drv.pol.to_numpy()[d]
    age = (s_all[pol] - drv.dob_day.to_numpy()[d]) / 365.25
    starts, stops = population.employment_changes(u[d], age - ty[pol], ty[pol], drv.employed.to_numpy()[d])
    zr = sim.ref.zips.iloc[p["zi"][pol[starts]]]
    employed, miles = drv.employed.to_numpy().copy(), drv.commute_miles.to_numpy().copy()
    employed[d[starts]], miles[d[starts]] = True, population.commute_of_employed(R, zr, (zr.region == "City of Chicago").to_numpy())
    employed[d[stops]], miles[d[stops]] = False, 0
    drv["employed"], drv["commute_miles"] = employed, miles
    changed = np.zeros(len(drv), dtype=bool)
    changed[d[starts | stops]] = True
    cars = np.flatnonzero(v["active"] & changed[v["primary_drv"]])
    _redraw_mileage(sim, cars, s_all[v["pol"][cars]])


def _record_account(sim: Sim, pols: np.ndarray, day, score: bool = True, plan: bool = True) -> None:
    """Record the account of each policy in `pols` as it stands from `day`: its insurance score and company tier
    (sim.account_score: the company's review), its pay plan and other policies (sim.account_plan: the household's
    changes). Each change records only its own part, so a later record of one part never carries an older value of
    the other (a move after a renewal's offer day does not undo the review made on that day)."""
    p = sim.st.p
    if score:
        sim.account_score.add(pols, day, np.nan_to_num(p["insurance_score"][pols], nan=-1), p["tier"][pols])
    if plan:
        sim.account_plan.add(pols, day, p["pay_plan"][pols], p["multi_policy"][pols])


TRANSFER_COLUMNS = ["pol", "day", "eff", "exp_term", "was", "tier"]


def _renewal_review_none() -> pd.DataFrame:
    """No transfers (the columns _renewal_review returns)."""
    return pd.DataFrame({c: pd.Series([], dtype=np.int64) for c in TRANSFER_COLUMNS})


def _renewal_review(sim: Sim, P: np.ndarray, s_all, review_day, ty, tenure_years, last_term=None) -> pd.DataFrame:
    """The company's pre-renewal review of each policy in P, on its review day (review_day: 65 to 79 days before the
    renewal date s_all, config.TRANSFER_REVIEW_LEAD_DAYS) and with what it knows then: it orders the insurance score
    again, about every other year (config.SCORE_REFRESH), and reviews which of its companies the policy belongs in
    (config.RETIER), on the drivers on the policy that day and their records known by then. A policy the underwriting
    review would flag for non-renewal that day (underwriting_grounds) is not moved. A move takes effect at the
    renewal. Illinois does not count a transfer between insurers of one group as a non-renewal, but the named insured
    must be told of it at least 60 days before the renewal date (215 ILCS 5/143.11b): the review runs early enough for
    a notice of transfer to go out on its day (tables._communications), and stands whatever then happens to the
    renewal (a cancellation before it, a non-renewal on the offer day, a customer who leaves). Both are recorded with
    the review day (the score and the company only: sim.account_score), so the offer, 30 to 45 days before the
    renewal, is rated on them in the new company and can be evaluated again later (evaluate_offers), and a household
    change after the review (a move, recorded in sim.account_plan) leaves them alone. The draws are the account
    stream's, one set per policy per term. Returns the moves (TRANSFER_COLUMNS: was and tier are the company tiers
    before and after; exp_term the expiring term, from last_term)."""
    p, R, drv = sim.st.p, sim.R_review, sim.pop.drv
    n = len(s_all)
    u_pull, eps, u_tier = R.random(n)[P], R.normal(0, 1, n)[P], R.random(n)[P]
    sr, rt = C.SCORE_REFRESH, C.RETIER
    pull = (u_pull < ty[P] / sr["every_years"]) & ~np.isnan(p["insurance_score"][P])
    q = P[pull]
    level = p["score_level"][q] + sr["per_year"] * sr["every_years"]
    z = level + sr["keep"] * (p["score_z"][q] - p["score_level"][q]) + sr["sd"] * eps[pull]
    p["score_level"][q], p["score_z"][q] = level, z
    p["insurance_score"][q] = np.clip(np.round(700 + 75 * z), 350, 900)
    # the household's record as the company knows it on the review day: points as at placement (population.build), of
    # the drivers on the policy that day (the expiring term has been simulated to its end by now: a driver who joins or
    # leaves after the review, or an incident that reaches the record after it, is not yet known)
    d_pol = drv.pol.to_numpy()
    points, majors, acc = sim.recs.as_of(len(drv), s_all[d_pol], review_day[d_pol])
    added, removed = drv.added_day.to_numpy(), drv.removed_day.to_numpy()
    act = (added <= review_day[d_pol]) & ((removed < 0) | (removed > review_day[d_pol]))
    pts = np.bincount(d_pol[act], (points + majors + 3 * acc)[act], n)[P]
    score, tier = p["insurance_score"][P], p["tier"][P]
    scored, settled = ~np.isnan(score), tenure_years[P] >= rt["min_tenure_years"]
    up = settled & scored & (((tier == 1) & (score >= rt["preferred_score"]) & (pts == 0))
                             | ((tier == 2) & (score >= rt["standard_score"]) & (pts < 2)))
    down = (((tier == 0) & ((pts >= 2) | (scored & (score < rt["standard_score"]))))
            | ((tier == 1) & ((pts >= 5) | (scored & (score < rt["nonstandard_score"])))))
    # a policy the underwriting review flags for non-renewal on the review day (underwriting_grounds, on what was known
    # then) is left where it is: whether it is renewed at all is decided with its offer, and a transfer notice is not
    # mailed to a policy that may be non-renewed weeks later on the record the company already had
    referred = underwriting_grounds(sim, P, review_day[P], s_all[P]).flag.to_numpy() if len(P) else np.zeros(0, dtype=bool)
    move = (up | down) & (u_tier < rt["p"]) & ~referred
    p["tier"][P[move]] = (tier + np.where(up, -1, 1))[move]
    changed = P[pull | move]
    _record_account(sim, changed, review_day[changed], plan=False)
    m = P[move]
    return pd.DataFrame(dict(pol=m, day=review_day[m], eff=s_all[m],
                             exp_term=np.full(len(m), -1) if last_term is None else last_term[m],
                             was=tier[move], tier=p["tier"][m])).astype(np.int64)


def _account_changes(sim: Sim, renewing: np.ndarray, s_all, ty, change) -> None:
    """The customer's own changes to the account at a renewal (config.PLAN_CHANGE, config.BUNDLE_CHANGE), from the
    renewal date: another payment plan, another policy bought from the company or dropped."""
    p, R = sim.st.p, sim.R_review
    n = len(s_all)
    u, u_kind, u_other = R.random(n), R.random(n), R.random(n)
    pols = np.flatnonzero(renewing)
    pc, bc, yrs = C.PLAN_CHANGE, C.BUNDLE_CHANGE, ty[pols]
    plan = p["pay_plan"][pols]
    to_monthly = (plan == 0) & (u[pols] < (pc["to_monthly"] + pc["to_monthly_per_increase"] * np.maximum(change[pols] - 0.10, 0)) * yrs)
    to_full = (plan != 0) & (u[pols] < pc["to_full"] * yrs)
    to_eft = (plan == 2) & ~to_full & (u[pols] > 1 - pc["bill_to_eft"] * yrs)
    to_bill = (plan == 1) & ~to_full & (u[pols] > 1 - pc["eft_to_bill"] * yrs)
    new = np.select([to_monthly, to_full, to_eft, to_bill], [np.where(u_kind[pols] < pc["monthly_eft_share"], 1, 2), 0, 1, 2], plan)
    has, owner = p["multi_policy"][pols].astype(bool), p["homeowner"][pols].astype(bool)
    gain = ~has & (u_other[pols] < np.where(owner, bc["gain_owner"], bc["gain_renter"]) * yrs)
    lose = has & (u_other[pols] < bc["lose"] * yrs)
    changed = (new != plan) | gain | lose
    p["pay_plan"][pols] = new
    p["multi_policy"][pols] = (has | gain) & ~lose
    _record_account(sim, pols[changed], s_all[pols[changed]], score=False)


# the policy's own terms its household can change at a renewal (_chosen_terms)
CHOSEN_ACCOUNT = ("pay_plan", "multi_policy", "bi_opt", "um_opt", "med_opt")


def _chosen_terms(sim: Sim, renewing: np.ndarray, cars: np.ndarray = None) -> tuple:
    """The terms of each renewing policy that its household can change at a renewal (_account_changes,
    _renewal_changes, _work_changes), as the renewal's exposure rows record them: per policy its payment plan, other
    policies and limits; per car on it its cover and deductibles (as written: a deductible only with its cover), and the
    use and mileage declared for it. Returns (cars, per-car values, per-policy values) for _changed_at_renewal."""
    v, p = sim.st.v, sim.st.p
    if cars is None:
        cars = np.flatnonzero(v["active"] & renewing[v["pol"]])
    coll, comp = v["has_coll"][cars], v["has_comp"][cars]
    car = dict(coll=np.where(coll, v["coll_ded_opt"][cars], -1), comp=np.where(comp, v["comp_ded_opt"][cars], -1),
               glass=v["full_glass"][cars].copy(), rent=np.where(v["has_rent"][cars], v["rent_opt"][cars], -1),
               tow=v["has_tow"][cars].copy(), umpd=v["has_umpd"][cars] & ~coll, gap=v["has_gap"][cars].copy(),
               miles=v["reported_miles"][cars].copy(), use=v["use"][cars].copy())
    return cars, car, {c: p[c].copy() for c in CHOSEN_ACCOUNT}


def _changed_at_renewal(sim: Sim, renewing: np.ndarray, before: tuple) -> np.ndarray:
    """Which renewing policies the household changed at the renewal: another payment plan, another policy bought or
    dropped, other limits, cover or deductibles (a loan paid off early ending gap cover included), or a use or mileage
    declared then. What the company changed itself, priced in the offer (_scheduled_at_renewal), is in `before`. Such a renewal is rated on the renewal date, the day the changes are made (run): the
    offer, made before them, could not price them. `before`: _chosen_terms taken before the changes."""
    cars, car0, pol0 = before
    _, car1, pol1 = _chosen_terms(sim, renewing, cars)
    out = np.zeros(len(renewing), dtype=bool)
    for c in car0:
        out[sim.st.v["pol"][cars[car0[c] != car1[c]]]] = True
    for c in pol0:
        out |= pol0[c] != pol1[c]
    return out & renewing


def _umpd(sim: Sim, has_coll: np.ndarray) -> np.ndarray:
    """Which of these cars take uninsured motorist property damage cover (population.draw_umpd: some of those without
    collision), drawn from its own stream."""
    return population.draw_umpd(sim.R if getattr(sim, "R_umpd", None) is None else sim.R_umpd, has_coll)


def _affordable(new: pd.DataFrame, day, cal) -> None:
    """Steps a new car's deductibles down to ones worth insuring over (population.affordable_deductible), in place."""
    worth = truth.car_value({c: new[c].to_numpy() for c in truth.VALUE_COLUMNS}, slice(None), day, cal)
    coll = population.affordable_deductible(new.coll_ded_opt.to_numpy(), worth)
    new["comp_ded_opt"] = np.where(coll < new.coll_ded_opt.to_numpy(), np.minimum(new.comp_ded_opt.to_numpy(), coll + 1), new.comp_ded_opt.to_numpy())
    new["coll_ded_opt"] = coll


def _purchases(sim: Sim, pol: np.ndarray, lessee: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """For cars bought by the households of policies `pol` (replacements, or cars added to a policy): whether each is
    bought new (population.purchase_new; a household whose old car was on a lease, `lessee`, takes a new one more
    often: config.LEASE_RETURN_REPLACEMENT), a uniform draw for a new car's model year (population.new_model_year),
    and whether a lessee's new car is leased again. Three draws per car from a stream of their own (sim.R_buy), so the
    other draws stay where they were."""
    U = (sim.R if getattr(sim, "R_buy", None) is None else sim.R_buy).random((len(pol), 3))
    lessee = np.asarray(lessee, dtype=bool)
    LR = C.LEASE_RETURN_REPLACEMENT
    new = np.where(lessee, U[:, 0] < LR["new"], population.purchase_new(U[:, 0], sim.st.p["inc_rel"][pol]))
    return new, U[:, 1], lessee & new & (U[:, 2] < LR["lease"])


def _draw_replacements(sim: Sim, old: np.ndarray, day: np.ndarray) -> pd.DataFrame:
    """New vehicles replacing `old`, insured from `day`. They keep the old vehicle's driver, use and deductibles,
    unless that driver has left: then the car goes to another driver and its mileage and use are theirs. Each is
    bought new or used (_purchases): a household whose old car was on a lease (handed back, or written off) usually
    takes a new car, leased again or financed (config.LEASE_RETURN_REPLACEMENT)."""
    st, ref, R = sim.st, sim.ref, sim.R
    cal, v, p = ref.cal, st.v, st.p
    pol = v["pol"][old]
    lessee = v["ownership"][old] == "Leased"
    bought_new, u_year, lease_again = _purchases(sim, pol, lessee)
    density = ref.zips.population_density_sqmi.to_numpy()[p["zi"][pol]]
    new = population.draw_vehicles(ref, R, pol, cal.year_frac(day), p["inc_rel"][pol], density,
                                   age_scale=C.REPLACEMENT_AGE["scale"], age_shape=C.REPLACEMENT_AGE["shape"],
                                   bought_new=bought_new, day=day, u_year=u_year)
    for c in ("rank", "primary_drv", "extra_vehicle", "true_miles", "reported_miles", "use", "parking",
              "coll_ded_opt", "comp_ded_opt"):
        new[c] = v[c][old]
    # the old car's driver may have left the policy since it was written off
    drv = sim.pop.drv
    left = np.flatnonzero(~drv.active.to_numpy()[new.primary_drv.to_numpy()])
    if len(left):
        assigned = drv.assigned.to_numpy().copy()
        primary, extra = new.primary_drv.to_numpy().copy(), new.extra_vehicle.to_numpy().copy()
        for i in left:
            primary[i], extra[i] = _driver_for_car(sim, pol[i], assigned, day[i])
        new["primary_drv"], new["extra_vehicle"] = primary, extra
        zi = p["zi"][pol[left]]
        miles, reported, use = population.draw_mileage(
            R, drv.commute_miles.to_numpy()[primary[left]], (day[left] - drv.dob_day.to_numpy()[primary[left]]) / 365.25,
            drv.employed.to_numpy()[primary[left]], extra[left], (ref.zips.region.to_numpy() == "City of Chicago")[zi])
        for c, x in (("true_miles", miles), ("reported_miles", reported), ("use", use)):
            col = new[c].to_numpy().copy()
            col[left] = x
            new[c] = col
    vage = (cal.year_frac(day) - new.model_year.to_numpy()).clip(0)
    own = population.draw_ownership(R, vage, acquired=True, new=bought_new)
    new["ownership"] = np.where(lessee & bought_new, np.where(lease_again, "Leased", "Financed"), own)
    p_full = population.full_coverage_probability(vage, p["inc_rel"][pol], p["score_z"][pol], p["tier"][pol])
    new["has_coll"] = (new.ownership.to_numpy() != "Owned") | (R.random(len(old)) < p_full)
    new["has_comp"] = new.has_coll | (R.random(len(old)) < C.P_COMP_ONLY)
    new["full_glass"] = new.has_comp & (R.random(len(old)) < C.FULL_GLASS_P)
    new["has_rent"], new["rent_opt"], new["has_tow"] = population.draw_addons(R, new.has_coll.to_numpy(), new.has_comp.to_numpy())
    new["added_day"] = new["bought_day"] = day
    population.equip_cars(sim.R_car, cal, new, p["score_z"][pol], new=bought_new)
    new["has_umpd"] = _umpd(sim, new.has_coll.to_numpy())
    _affordable(new, day, cal)
    new["veh"] = len(v["pol"]) + np.arange(len(old))
    new["added_day"], new["removed_day"], new["active"] = day, -1, True
    new["removal_reason"], new["replaces"], new["salvage_title"] = 0, old, False
    new["salvage_day"], new["removal_known"], new["lost_unknown"] = -10 ** 9, -1, False
    new["salvage_known"] = -1
    return new
