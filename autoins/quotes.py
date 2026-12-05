"""Quotes: new business as a funnel.

Every new-business policy began as a quote that bound; many more quotes never bound. Each quote has a
competitive position, our premium relative to the best competing quote, and the chance of binding falls
as that ratio rises (config.QUOTE_PRICE_ELASTICITY), from a level that depends on the channel. Positions
are spread around the gap between the company's rate level and the market's on the day of the quote
(market.py), so quotes win less often in the months after a rate increase. Policies in the book are the
quotes that bound, so their competitive position is drawn given that they bound. Quotes that did not bind
come from a separate population of prospects, drawn and rated exactly like new business with the same
rating plan and arriving as shoppers do through the year, keeping those that did not bind. Competing
premiums are visible only on independent-agent quotes, through the agent's comparative rater, as in practice.

Every quote offers the telematics programme. A prospect who opts in is quoted with the participation
discount, bound or not: bound quotes show what the policy was written with, and prospects opt in at the
rate the programme's take-up model gives new business (telematics.uptake), so a discounted quote is no
more likely to be a bound one than its opt-in makes it.

Versions and declines. A rating system keeps every version of a quote, so the table has one row per version.
The funnel above decides each prospect's last version (the quote that bound, or the last one given to a prospect
who did not buy), and that row is exactly what it was before versions were kept. A share of prospects were quoted
once or twice before it (REVISION_P): each earlier version differs from the next in one thing a customer or an
agent changes (REVISION_WAYS), is dated on or before it, and is priced from the last version's premiums by car
and coverage with the rating plan's own factors (_price), so the versions of a quote are consistent with one
another. Its competitive position is the last version's: conversion, and its response to price and to rate
changes, are properties of the prospect and are measured on the last version. Underwriting declines some
prospects before they could buy (_declined): they are households of their own, drawn as the other prospects are and
added to the funnel, not taken from it, so conversion among the quotes offered is what the funnel made it, in every
segment. Each is declined for a reason the quote shows or a stated assumption, and has one version. Both use their
own random streams, so the funnel's draws are untouched.
"""
from __future__ import annotations

from dataclasses import replace

import numpy as np
import pandas as pd

from . import config as C
from . import market, population, rating, telematics, truth
from .refdata import day_weight, stream
from .simulate import REVIEW_RULES, Records

# --------------------------------------------------------------------------
# Quote revisions (ASSUMED throughout: carriers do not publish how often a prospect is quoted again, or what
# changes between versions).
# --------------------------------------------------------------------------
# Share of prospects (other than those underwriting declined) quoted once more, and twice more, before deciding:
# about three quotes in ten are revised, as the realism audit of v1.1.14 proposed. The same for prospects who buy
# and who do not, so the number of versions says nothing about the outcome.
REVISION_P = {1: 0.25, 2: 0.05}
# What changed between a version and the one that replaced it: (item, what happened, relative weight), ASSUMED. One
# thing changes per revision, and a quote revised twice changes two different items. A way that is not open to a
# quote (no lower limit to come down from, no car that could have been the one added) is left out for it. Limits
# lead, more often lowered to save premium than raised; then the start date. Cars and drivers are more often added
# after a correction than removed, and few prospects who took the telematics offer withdraw from it.
REVISION_WAYS = [("limit", "lowered", 0.21), ("limit", "raised", 0.14), ("start date", "moved", 0.20),
                 ("vehicles", "added", 0.12), ("vehicles", "removed", 0.03), ("term", "changed", 0.10),
                 ("telematics", "joined", 0.10), ("telematics", "left", 0.005),
                 ("drivers", "added", 0.13), ("drivers", "removed", 0.015)]
MAX_START_SHIFT = 7              # a start-date revision moves the proposed effective date by up to this many days (ASSUMED)
EXTRA_CAR_PREMIUM = (0.6, 1.3)   # a car since removed cost this much relative to one of the cars that stayed (ASSUMED)
SAME_DAY_REVISION_P = 0.50       # share of revisions made on the day of the version they replace (ASSUMED); the others
                                 # followed one or more days later, on a day the channel quotes
# A competitor quoting the same household again prices a change of limit, cars or drivers with its own rating plan:
# its premium moves in the direction ours does, by a change of its own size: ours (in logs) times a lognormal factor
# of this spread (ASSUMED: rating plans agree on the direction of these changes and differ by about a quarter on their
# size). A change only our own program prices (our telematics discount, our term, our filed rate on another start date)
# leaves its premium where it was.
COMPETITOR_REVISION_SIGMA = 0.25
OWN_ITEMS = ("telematics", "term", "start date")

# --------------------------------------------------------------------------
# Underwriting declines (ASSUMED: carriers do not publish decline rates). Underwriting reviews a prospect before a
# policy can be bound, so a declined prospect never had the chance to buy: the declines are households of their own,
# added to the quotes the funnel offers (_declined), and the quotes offered (bound and not taken) are the funnel's.
# Together they decline about 4% of prospects.
# --------------------------------------------------------------------------
# A prospect without prior insurance whose insurance score is in the rating plan's lowest band (under 550, the
# first of rating.SCORE_EDGES) is referred to underwriting, which declines half (ASSUMED share); the other half are
# offered a policy and buy it as often as anyone at their price.
DECLINE_SCORE_UNDER = rating.SCORE_EDGES[0]
DECLINE_SCORE_P = 0.50
# New business is put to the test the renewal review applies (simulate.underwriting_grounds): a driver with two at-fault
# accidents, two major violations, or one of each in the three years before the proposed effective date, known on
# the quote date. Half of those flagged are declined (ASSUMED, as at renewal: simulate.UW_NONRENEW_P).
DECLINE_RECORD_P = 0.50
assert max(DECLINE_SCORE_P, DECLINE_RECORD_P) <= 0.5      # (_declined draws decline_odds of them, which must be a chance)
# A car the company does not write (used for ride-hailing or delivery, or registered to a business): the chance per
# car quoted (ASSUMED). The quote does not describe the cars, so nothing else in the data shows it.
INELIGIBLE_VEHICLE_P = 0.005
SCORE_REASON = f"No prior insurance and an insurance score under {DECLINE_SCORE_UNDER}"
VEHICLE_REASON = "Ineligible vehicle"
DECLINE_REASONS = [*REVIEW_RULES, SCORE_REASON, VEHICLE_REASON]       # every value of quote.decline_reason

LIMIT_FACTORS = {"BI": C.BI_LIMIT_FACTOR, "PD": C.PD_LIMIT_FACTOR, "UM": C.UM_LIMIT_FACTOR}   # by liability limit option


def _birth_day(first_day, ni_age) -> np.ndarray:
    """The named insured's birth day as the population records it (a whole day, population.build)."""
    return np.floor(np.asarray(first_day) - np.asarray(ni_age, dtype=float) * 365.25).astype(np.int64)


def _age_on(cal, first_day, ni_age) -> np.ndarray:
    """The named insured's age on the first day in completed years, from their birth day as the population records
    it (a whole day, population.build), so it agrees with the youngest driver's age and the rated ages."""
    first_day = np.asarray(first_day)
    return cal.age(first_day, _birth_day(first_day, ni_age))


def build(cfg: C.Config, ref, pop, res) -> pd.DataFrame:
    """One row per version of each quote, bound or not, given between the start and the valuation date."""
    R = stream(cfg.seed, "quotes")
    cal = ref.cal
    t = res.terms
    nb = t[t.new_business & (t.s >= 0)]
    pol = pop.pol.set_index("pol").loc[nb.pol]
    # the policy as quoted: its first term's rows at the start (later moves and limit changes do not count)
    rows = res.rows[res.rows.term.isin(nb.term) & res.rows.at_start]
    first = rows.groupby("pol")
    at_quote = lambda col: first[col].first().reindex(nb.pol).to_numpy()
    annual = (first[[f"prem_{c}" for c in C.COVERAGES]].sum().sum(axis=1)
              .reindex(nb.pol).fillna(0).to_numpy() / (pol.term_months.to_numpy() / 12))
    fair = first["fair"].sum().reindex(nb.pol).fillna(0).to_numpy() / (pol.term_months.to_numpy() / 12)
    drv = pop.drv[pop.drv.added_day.to_numpy() <= pop.pol.first_day.to_numpy()[pop.drv.pol.to_numpy()]]
    young = drv.assign(age=cal.age(pop.pol.first_day.to_numpy()[drv.pol.to_numpy()], drv.dob_day.to_numpy())).groupby("pol").age.min()
    bound = pd.DataFrame(dict(
        quote_day=nb.offer_day.to_numpy(), eff=nb.s.to_numpy(), pol=nb.pol.to_numpy(), channel=pol.channel.to_numpy(),
        agency=pol.agency_id.to_numpy(), zi=at_quote("zi"), ni_age=_age_on(cal, pol.first_day.to_numpy(), pol.ni_age.to_numpy()),
        n_drv=drv.groupby("pol").size().reindex(nb.pol).to_numpy(), n_veh=first.size().reindex(nb.pol).to_numpy(),
        young=young.reindex(nb.pol).to_numpy(), prior=pol.prior_insurance.to_numpy(), score=pol.insurance_score.to_numpy(),
        bi_opt=at_quote("bi_opt"), telematics=first["tele_on"].any().reindex(nb.pol).fillna(False).to_numpy().astype(bool),
        term_months=pol.term_months.to_numpy(), premium=annual, bound=True))
    misprice = np.log(np.maximum(annual, 1) / np.maximum(fair, 1))
    level = np.mean(misprice)                         # our overall level is in the market gap; this is the mix
    bound["log_ratio"] = _position(R, bound.channel.to_numpy(), market.gap(cal, bound.quote_day.to_numpy())
                                   + C.COMPETITOR_ACCURACY * (misprice - level))
    # the household behind each bound quote (for its earlier versions): its cars as first rated and its drivers on
    # the first day; `hh` numbers the households, bound ones first
    hh = pd.Series(np.arange(len(nb)), index=nb.pol.to_numpy())
    bound = bound.assign(hh=hh.to_numpy(), ni_dob=_birth_day(pol.first_day.to_numpy(), pol.ni_age.to_numpy()), rule=-1)
    cars = pd.DataFrame({"hh": hh.reindex(rows.pol).to_numpy(), "multi_car": rows.multi_car.to_numpy(),
                         "occasional": rows.occasional_youthful.to_numpy(), "driver_age": rows.driver_age.to_numpy(),
                         "um_follows": (rows.um_opt == rows.bi_opt).to_numpy(), "keep": 1 - rows.tele_disc.to_numpy(),
                         **{c: rows[f"prem_{c}"].to_numpy() for c in C.COVERAGES}})
    on = drv[drv.pol.isin(nb.pol)]
    rated = pd.MultiIndex.from_arrays([rows.pol.to_numpy(), rows.drv.to_numpy()])
    people = pd.DataFrame({"hh": hh.reindex(on.pol).to_numpy(), "dob": on.dob_day.to_numpy(), "named": on.ord.to_numpy() == 0,
                           "free": ~pd.MultiIndex.from_arrays([on.pol.to_numpy(), on.drv.to_numpy()]).isin(rated)})

    # a channel converting a share c of its quotes needs 1/c quotes per policy it writes; c is its conversion
    # averaged over the months as shoppers arrive
    months = np.arange((cal.date(cal.valuation_day).astype("M8[M]") - cal.start.astype("M8[M]")).astype(int) + 1)
    shop = market.shopping(cal, months)
    conv = (market.conversion(cal, months) * shop).sum(axis=1) / shop.sum()
    need = np.bincount(bound.channel.to_numpy(), minlength=len(C.CHANNELS)) / conv
    lost, lost_cars, lost_people = _prospects(cfg, ref, res.plan, int(need.sum()), 1 / conv, R, level, len(nb))
    # the prospects underwriting declined before they could buy: households of their own, on top of the funnel's
    first_declined = len(nb) + int(need.sum())
    declined, declined_cars, declined_people = _declined(cfg, ref, res.plan, int(need.sum()), 1 / conv, level, first_declined)
    q = pd.concat([bound.assign(reason=""), lost.assign(reason=""), declined], ignore_index=True)
    q = q[(q.quote_day >= 0) & (q.quote_day <= cal.valuation_day) & (q.premium > 0)]
    # within a day, quotes are numbered in the order they were asked for: bound and lost ones mixed
    q = q.assign(order=R.random(len(q))).sort_values(["quote_day", "order"], kind="stable").reset_index(drop=True)

    # ---- versions and declines (their own streams: nothing above depends on them). `quote` is the row of q that
    # each car and driver belongs to: q holds the last version of each quote
    cars = pd.concat([cars, lost_cars, declined_cars], ignore_index=True)
    people = pd.concat([people, lost_people, declined_people], ignore_index=True)
    place = np.full(first_declined + int(need.sum()) + 1, -1)
    place[q.hh.to_numpy()] = np.arange(len(q))
    cars, people = (x.assign(quote=place[x.hh.to_numpy()]).query("quote >= 0").reset_index(drop=True) for x in (cars, people))
    reason = q.reason.to_numpy().astype(object)
    earlier, versions = _revisions(cfg, cal, res.plan, q, cars, people)
    q = q.assign(quote=np.arange(len(q)), version=versions, reason=reason,
                 status=np.where(q.bound.to_numpy().astype(bool), "Bound", np.where(reason != "", "Declined", "Not Taken")))
    q = pd.concat([q, earlier], ignore_index=True)
    # every version takes its place in the day's quotes; versions of one quote given on the same day keep their order
    q = q.sort_values(["quote_day", "order", "version"], kind="stable").reset_index(drop=True)
    quote_id = np.arange(1, len(q) + 1)
    original = np.zeros(len(versions), dtype=np.int64)
    original[q.quote.to_numpy()[q.version.to_numpy() == 1]] = quote_id[q.version.to_numpy() == 1]
    is_bound = q.bound.to_numpy().astype(bool)

    D = lambda day: pd.Series(cal.date(np.asarray(day))).dt.strftime("%Y-%m-%d").to_numpy()
    comp = q.premium.to_numpy() / np.exp(q.log_ratio.to_numpy())
    show = np.isin(np.array(C.CHANNELS)[q.channel.to_numpy()], C.COMPARATIVE_RATER_CHANNELS)
    return pd.DataFrame({
        "quote_id": quote_id, "original_quote_id": original[q.quote.to_numpy()], "quote_version": q.version.to_numpy().astype(int),
        "quote_date": D(q.quote_day), "proposed_effective_date": D(q.eff),
        "distribution_channel": np.array(C.CHANNELS)[q.channel.to_numpy()], "agency_id": q.agency,
        "location_id": ref.zips.location_id.to_numpy()[q.zi.to_numpy()], "term_months": q.term_months,
        "named_insured_age": np.floor(q.ni_age).astype(int), "number_of_drivers": q.n_drv.astype(int),
        "youngest_driver_age": np.floor(q.young).astype(int), "number_of_vehicles": q.n_veh.astype(int),
        "prior_insurance": np.where(q.prior.to_numpy().astype(bool), "Y", "N"), "insurance_score": q.score.astype("Int64"),
        "bi_limit": [f"{C.BI_LIMITS[i][0] // 1000}/{C.BI_LIMITS[i][1] // 1000}" for i in q.bi_opt],
        "telematics_opt_in": np.where(q.telematics.to_numpy().astype(bool), "Y", "N"),
        "quoted_annual_premium": q.premium.round(2),
        "competitor_annual_premium": pd.array(np.where(show, comp.round(2), np.nan), dtype="Float64"),
        "quote_status": q.status.to_numpy(), "decline_reason": q.reason.to_numpy(),
        "bound": np.where(is_bound, "Y", "N"),
        "policy_id": pd.Series(1_000_000 + q.pol.to_numpy() + 1).astype("Int64").where(is_bound)})


def _position(R: np.random.Generator, channel: np.ndarray, centre: np.ndarray) -> np.ndarray:
    """log(our premium / best competing premium) of quotes that bound: spread around `centre` (the market gap on
    the quote day), drawn given that the quote bound (rejection sampling)."""
    out = np.empty(len(channel))
    todo = np.arange(len(channel))
    while len(todo):
        x = centre[todo] + R.normal(0, C.COMPETITOR_PRICE_SIGMA, len(todo))
        ok = R.random(len(todo)) < market.bind_p(channel[todo], x)
        out[todo[ok]] = x[ok]
        todo = todo[~ok]
    return out


def _prospects(cfg: C.Config, ref, plan, n: int, channel_w, R: np.random.Generator, level: float, first_hh: int = 0):
    """Households who asked for a quote and did not buy: drawn like new business, rated with the same plan, their
    competitive position moved by our pricing error as the bound quotes' is (`level`: its average there). Returns
    their quotes, and their cars and drivers (as build makes them for the bound quotes; households are numbered from
    `first_hh`)."""
    out, cars, people, lost = _pool(cfg, ref, plan, n, channel_w, R, level, first_hh, "/prospects")
    vp, dp = cars.hh.to_numpy() - first_hh, people.hh.to_numpy() - first_hh
    return out[lost], cars[lost[vp]], people[lost[dp]]


def _pool(cfg: C.Config, ref, plan, n: int, channel_w, R: np.random.Generator, level: float, first_hh: int, tag: str):
    """n households shopping for a quote (_prospects), all of them: their quotes, cars and drivers, and whether each
    would not buy at its price (`lost`). `tag` keeps the population's draws apart from another pool's."""
    cal = ref.cal
    pp = population.build(replace(cfg, n_policies=max(n, 1), initial_book_share=0.0), ref, tag=tag,
                          channel_w=channel_w, shoppers=True)
    st = truth.Static.build(pp, ref)
    p, v = st.p, st.v
    first = p["first_day"]
    quote_day = p["quote_day"]                # (the day the population placed it with a company)
    d_pol = pp.drv.pol.to_numpy()
    points, major, acc = Records(pp.incidents).as_of(len(d_pol), first[d_pol], quote_day[d_pol])
    V = np.arange(len(v["pol"]))
    vp, dr = v["pol"][V], v["primary_drv"][V]
    ty = p["term_months"] / 12
    cd = rating.codes(st, cal, V, first[vp], points[dr], acc[dr], np.zeros(len(V)))
    lim, rate_level = rating.limit_factors(st, V), cal.rate_level_at(first[vp])
    prem = rating.premium(plan, cd, lim, rate_level, ty[vp])
    fair = rating.premium(plan, cd, lim, rate_level, ty[vp], table="indicated")
    channel = p["channel"]
    # the telematics offer, taken up as by new business (simulate._telematics), with the participation discount
    d_act = np.flatnonzero(pp.drv.active.to_numpy())
    m = truth.driver_multiplier(pp.drv.iloc[d_act], quote_day[d_pol[d_act]], cal)
    household = np.bincount(d_pol[d_act], m, len(first)) / np.maximum(np.bincount(d_pol[d_act], minlength=len(first)), 1)
    young_ni = (quote_day - pp.drv.dob_day.to_numpy()[p["ni_drv"]]) / 365.25 < 30
    base = telematics.base_uptake(cal.year_frac(quote_day), np.ones(len(first), dtype=bool), np.zeros(len(first), dtype=bool))
    opt_in = telematics.uptake(R, base, household, young_ni, channel)
    for c in telematics.DISCOUNTED_COVERAGES:
        prem[c] = np.round(prem[c] * np.where(opt_in[vp], 1 - telematics.PARTICIPATION_DISCOUNT, 1.0), 2)
        fair[c] = fair[c] * np.where(opt_in[vp], 1 - telematics.PARTICIPATION_DISCOUNT, 1.0)
    rating.load(prem, lim)
    rating.load(fair, lim)
    annual = np.bincount(vp, sum(prem.values()), len(first)) / ty
    misprice = np.log(np.maximum(annual, 1) / np.maximum(np.bincount(vp, sum(fair.values()), len(first)) / ty, 1))
    log_ratio = (market.gap(cal, quote_day) + C.COMPETITOR_ACCURACY * (misprice - level)
                 + R.normal(0, C.COMPETITOR_PRICE_SIGMA, len(first)))
    lost = R.random(len(first)) >= market.bind_p(channel, log_ratio)
    young = pp.drv.assign(age=cal.age(first[d_pol], pp.drv.dob_day.to_numpy())).groupby("pol").age.min().to_numpy()
    # the underwriting review's test, driver by driver (simulate.underwriting_grounds): the household's first driver
    # who meets one of REVIEW_RULES gives the rule (-1: none does)
    flagged = np.select([acc >= 2, major >= 2, (acc >= 1) & (major >= 1)], [0, 1, 2], -1)
    rule = np.full(len(first), -1)
    worst = np.flatnonzero(flagged >= 0)[::-1]
    rule[d_pol[worst]] = flagged[worst]
    hh = first_hh + np.arange(len(first))
    out = pd.DataFrame(dict(
        quote_day=quote_day, eff=first, pol=-1, channel=channel, agency=p["agency_id"], zi=p["zi"], ni_age=_age_on(cal, first, p["ni_age"]),
        n_drv=p["n_drv"], n_veh=p["n_veh"], young=young, prior=p["prior_insurance"], score=p["insurance_score"],
        bi_opt=p["bi_opt"], telematics=opt_in, term_months=p["term_months"], premium=annual, bound=False,
        log_ratio=log_ratio, hh=hh, ni_dob=_birth_day(first, p["ni_age"]), rule=rule))
    cars = pd.DataFrame({"hh": hh[vp], "multi_car": cd["multi_car"], "occasional": cd["occasional_youthful"],
                         "driver_age": cal.age(first[vp], pp.drv.dob_day.to_numpy()[dr]),
                         "um_follows": p["um_opt"][vp] == p["bi_opt"][vp],
                         "keep": np.where(opt_in[vp], 1 - telematics.PARTICIPATION_DISCOUNT, 1.0), **prem})
    people = pd.DataFrame({"hh": hh[d_pol], "dob": pp.drv.dob_day.to_numpy(), "named": np.arange(len(d_pol)) == p["ni_drv"][d_pol],
                           "free": ~pp.drv.assigned.to_numpy()})
    return out, cars, people, lost


# ------------------------------------------------------------------------------------------- declines
def decline_odds(p: float) -> float:
    """Declined prospects per prospect offered a quote among those a rule refers: p / (1 - p) when underwriting
    declines a share p of them."""
    return p / (1 - p)


def _declined(cfg: C.Config, ref, plan, n: int, channel_w, level: float, first_hh: int):
    """The prospects underwriting declined: households of their own, drawn and rated as the funnel's prospects are
    (_pool, from the "quote declines" stream), from a pool as large as the funnel's, so that each rule's declines are
    in proportion to the quotes offered that it refers: decline_odds(share declined) times as many as it refers among
    those offered, whether they would have bought or not. A rule declines for a reason the quote itself shows (no prior
    insurance with a score under DECLINE_SCORE_UNDER), the driving record the household was rated on (`rule`, an index
    into simulate.REVIEW_RULES; the quote does not carry the record), or an ineligible car (an assumption: the quote
    does not describe its cars). Where more than one applies, the one the data supports most firmly, in that order, is
    recorded. Returns their quotes (with `reason`), cars and drivers, as _prospects does."""
    R = stream(cfg.seed, "quote declines")
    out, cars, people, _ = _pool(cfg, ref, plan, n, channel_w, R, level, first_hh, "/declined prospects")
    m = len(out)
    rule = out.rule.to_numpy()
    low = ~out.prior.to_numpy().astype(bool) & (np.nan_to_num(out.score.to_numpy(dtype=float), nan=np.inf) < DECLINE_SCORE_UNDER)
    score = low & (R.random(m) < decline_odds(DECLINE_SCORE_P))
    record = (rule >= 0) & (R.random(m) < decline_odds(DECLINE_RECORD_P))
    vehicle = R.random(m) < 1 - (1 - INELIGIBLE_VEHICLE_P) ** out.n_veh.to_numpy()
    reason = np.select([score, record, vehicle], [SCORE_REASON, np.array(REVIEW_RULES, dtype=object)[np.maximum(rule, 0)],
                                                  VEHICLE_REASON], "").astype(object)
    keep = reason != ""
    vp, dp = cars.hh.to_numpy() - first_hh, people.hh.to_numpy() - first_hh
    return out[keep].assign(reason=reason[keep], bound=False), cars[keep[vp]], people[keep[dp]]


# ------------------------------------------------------------------------------------------- revisions
def _choose(u: np.ndarray, w: np.ndarray) -> np.ndarray:
    """The column drawn in each row of weights w by the uniform u (a row of zeros gives column 0)."""
    cum = np.cumsum(w, axis=1)
    return (u[:, None] * cum[:, -1:] > cum).sum(axis=1).clip(0, w.shape[1] - 1)


def _pick(R: np.random.Generator, group: np.ndarray, eligible: np.ndarray, n: int) -> np.ndarray:
    """One eligible row of each group at random (its position), or -1 for a group with none. `group` gives each
    row's group, 0 to n - 1."""
    out = np.full(n, -1)
    key = np.where(eligible, R.random(len(group)), -1.0)
    if len(group) == 0:
        return out
    order = np.lexsort((key, group))                  # within a group, the largest key last
    pick = order[np.r_[group[order][1:] != group[order][:-1], True]]
    pick = pick[key[pick] >= 0]
    out[group[pick]] = pick
    return out


def _price(plan, cars: pd.DataFrame, final: pd.DataFrame, bi, tele, term, level, without, extra, extra_factor,
           no_occasional, with_occasional=None) -> np.ndarray:
    """The annual premium of each quote under a version's choices, from its last version's premiums by car and
    coverage (`cars`) and the rating plan's own factors: the liability limit option `bi` (bodily injury and
    property damage follow it, and uninsured motorist where it matched the bodily injury limit), the telematics
    participation discount `tele`, the term in months (a premium is rounded to the cent for its term), the filed
    rate level on the proposed effective date relative to the last version's (`level`), the multi-car discount as
    cars come and go (`without`: the car this version does not have yet, a row of cars; `extra`: the car that one
    it had and later dropped is priced from, at `extra_factor` times as much) and the occasional youthful operator
    surcharge (`no_occasional`: the driver it applies for was not yet on the quote; `with_occasional`: a driver it
    applies for, since removed, was still on it, the surcharge on its least valuable car). Arguments are per quote;
    with the last version's own choices the result is its premium."""
    n = len(final)
    cq = cars.quote.to_numpy()
    last_bi, last_tele, last_term = (final[k].to_numpy() for k in ("bi_opt", "telematics", "term_months"))
    last_tele = last_tele.astype(bool)
    n_cars = final.n_veh.to_numpy() - (without >= 0) + (extra >= 0)
    kept = np.arange(len(cars)) != without[cq]
    multi, was_multi = (n_cars > 1)[cq], cars.multi_car.to_numpy() == 1
    occasional = no_occasional[cq] & (cars.occasional.to_numpy() == 1)
    # (the rating plan puts the surcharge on the least valuable car: a quote's cars are listed most valuable first)
    pos, least = np.arange(len(cars)), np.full(n, -1)
    np.maximum.at(least, cq[kept], pos[kept])
    surcharged = (np.zeros(len(cars), dtype=bool) if with_occasional is None
                  else with_occasional[cq] & (pos == least[cq]) & (cars.occasional.to_numpy() == 0))
    has = np.flatnonzero(extra >= 0)
    total, parts = np.zeros(n), {}
    for c in rating.FITTED_COVERAGES:
        f = plan.factors[c]
        x = cars[c].to_numpy().astype(float)
        multi_car = f["multi_car"][1] / f["multi_car"][0]
        x = x * np.where(multi & ~was_multi, multi_car, np.where(~multi & was_multi, 1 / multi_car, 1.0))
        x = x / np.where(occasional, f["occasional_youthful"][1] / f["occasional_youthful"][0], 1.0)
        x = x * np.where(surcharged, f["occasional_youthful"][1] / f["occasional_youthful"][0], 1.0)
        if c in LIMIT_FACTORS:
            lf = np.array(LIMIT_FACTORS[c])
            follows = cars.um_follows.to_numpy() if c == "UM" else True
            x = x * np.where(follows, lf[bi[cq]] / lf[last_bi[cq]], 1.0)
        if c in telematics.DISCOUNTED_COVERAGES:
            x = x * np.where(tele[cq] & ~last_tele[cq], 1 - telematics.PARTICIPATION_DISCOUNT,
                             np.where(~tele[cq] & last_tele[cq], 1 / cars.keep.to_numpy(), 1.0))
        x = parts[c] = np.round(x * (level * term / last_term)[cq], 2)
        total += np.bincount(cq, x * kept, n)
        total[has] += np.round(x[extra[has]] * extra_factor[has], 2)
    # a coverage charged as a percentage load (gap cover: rating.load) follows the premiums it is a share of
    for c in C.LOADED_COVERAGES:
        if c in cars:
            x = np.round(C.GAP_PREMIUM_LOAD * (parts["COLL"] + parts["COMP"]) * (cars[c].to_numpy() > 0), 2)
            total += np.bincount(cq, x * kept, n)
            total[has] += np.round(x[extra[has]] * extra_factor[has], 2)
    return total / (term / 12)


def _revisions(cfg: C.Config, cal, plan, q: pd.DataFrame, cars: pd.DataFrame, people: pd.DataFrame):
    """The earlier versions of the quotes in q (each row of q is a quote's last version). Returns their rows, with q's
    columns and `quote` (the row of q), `version`, `status` and `reason`, and the version number of each row of q.

    Versions are built backwards from the last one, one change at a time. A change is one of REVISION_WAYS, and
    each item changes at most once on a quote:
      limit       the liability limit was one option higher (lowered since) or lower (raised since);
      start date  the proposed effective date was up to MAX_START_SHIFT days away, on a day policies start on
                  (config.DAY_WEIGHTS, FIRST_OF_MONTH_WEIGHT) on which every driver's age is the same, so only the
                  filed rate level can differ;
      vehicles    one of the cars had not been added yet (one whose driver is 25 or over and that does not carry the
                  occasional youthful operator surcharge, so the other cars' rating does not change), or a car since
                  removed was still on the quote (priced from one of the cars that stayed: EXTRA_CAR_PREMIUM);
      term        the other term length;
      telematics  the other answer to the program's offer;
      drivers     the household's only driver under 25 rated on none of the cars had been left off (the youngest
                  driver's age follows, and the occasional youthful operator surcharge comes off), or a driver since
                  removed, another under 25 rated on no car, was still listed on a quote with no such driver now
                  (the youngest driver's age follows, and the surcharge is on). These are the driver changes the
                  rating plan prices: an adult rated on no car changes no premium.
    An earlier version is dated on the day of the version that replaced it or on an earlier day its channel quotes
    on, inside the lead time before its own proposed effective date (config.NEW_BUSINESS_QUOTE_LEAD_DAYS) and not
    before the start."""
    R = stream(cfg.seed, "quote revisions")
    n, V = len(q), cal.valuation_day
    lead = C.NEW_BUSINESS_QUOTE_LEAD_DAYS[1]
    u = R.random(n)
    k = np.where(q.reason.to_numpy() != "", 0, (u < REVISION_P[1] + REVISION_P[2]).astype(int) + (u < REVISION_P[2]))
    channel, last_eff, ni_age, ni_dob = (q[c].to_numpy() for c in ("channel", "eff", "ni_age", "ni_dob"))
    # each channel's weight of every day for giving a quote and for starting a policy
    days = np.arange(V + 1)
    open_w = np.stack([day_weight(cal, days, C.DAY_WEIGHTS["quote"][c]) for c in C.CHANNELS])
    opened = np.c_[np.zeros(len(C.CHANNELS)), np.cumsum(open_w, axis=1)]
    first_of_month = cal.date(days).astype("M8[D]") == cal.date(days).astype("M8[M]").astype("M8[D]")
    start_w = np.stack([day_weight(cal, days, C.DAY_WEIGHTS["effective"][c]) for c in C.CHANNELS]) \
        * np.where(first_of_month, C.FIRST_OF_MONTH_WEIGHT, 1.0)
    # the household's part in a vehicle or driver revision, drawn once: the car added, the car a dropped one is
    # priced from, and the driver left off
    cq, pq = cars.quote.to_numpy(), people.quote.to_numpy()
    added = _pick(R, cq, (q.n_veh.to_numpy()[cq] > 1) & (cars.driver_age.to_numpy() >= 25) & (cars.occasional.to_numpy() == 0), n)
    like = _pick(R, cq, np.ones(len(cq), dtype=bool), n)
    extra_factor = R.uniform(*EXTRA_CAR_PREMIUM, n)
    # a driver revision is one the rating plan prices: a driver rated on no car changes the premium only as the
    # occasional youthful operator surcharge (a listed driver under 25 with no car of their own), so the driver left
    # off is the household's only such driver, and a driver since removed was another such driver, on a quote with
    # none now (aged 16 to 24: its own stream)
    age = cal.age(last_eff[pq], people.dob.to_numpy())
    occasional = people.free.to_numpy() & (age < 25)             # drivers the occasional youthful surcharge is for
    sole = np.bincount(pq, occasional, n) == 1
    left_off = _pick(R, pq, people.free.to_numpy() & ~people.named.to_numpy() & occasional & sole[pq], n)
    others = np.arange(len(pq)) != left_off[pq]
    young_without = np.full(n, np.iinfo(np.int64).max)
    np.minimum.at(young_without, pq[others], age[others])
    only_occasional = left_off >= 0
    gone_age = stream(cfg.seed, "quote revisions: a driver removed").integers(16, 25, n)
    unsurcharged = np.bincount(cq, cars.occasional.to_numpy() == 1, n) == 0

    # the version being built: it starts as the last one
    bi, term, eff = (q[c].to_numpy().copy() for c in ("bi_opt", "term_months", "eff"))
    tele = q.telematics.to_numpy().astype(bool).copy()
    n_veh, n_drv, young = (q[c].to_numpy().copy() for c in ("n_veh", "n_drv", "young"))
    most_cars, most_drivers = n_veh.max(initial=0), n_drv.max(initial=0)     # no version has a larger household than any last one
    without, extra, no_occasional = np.full(n, -1), np.full(n, -1), np.zeros(n, dtype=bool)
    with_occasional = np.zeros(n, dtype=bool)
    day, order = q.quote_day.to_numpy().copy(), q.order.to_numpy().copy()
    # each quote's premium and best competing premium as the version being built stands (from the last version's)
    ours, theirs = q.premium.to_numpy().copy(), q.premium.to_numpy() / np.exp(q.log_ratio.to_numpy())
    items = list(dict.fromkeys(item for item, _, _ in REVISION_WAYS))
    item_of = np.array([items.index(item) for item, _, _ in REVISION_WAYS])
    way = {(item, how): col for col, (item, how, _) in enumerate(REVISION_WAYS)}
    used = np.zeros((n, len(items)), dtype=bool)
    shift = np.r_[-MAX_START_SHIFT:0, 1:MAX_START_SHIFT + 1]
    terms = sorted(C.TERM_MONTHS_P)
    out = []
    for step in (1, 2):
        i = np.flatnonzero(k >= step)
        m = len(i)
        ch = channel[i][:, None]
        # the start dates this version could have proposed
        start = eff[i][:, None] + shift[None, :]
        ok = (start >= 0) & (start <= V) & (start <= day[i][:, None] + lead) \
            & (cal.age(start, ni_dob[i][:, None]) == ni_age[i][:, None])
        row = np.full(n, -1)
        row[i] = np.arange(m)
        mine = np.flatnonzero(row[pq] >= 0)
        older = np.zeros((m, len(shift)))
        np.add.at(older, row[pq[mine]], cal.age(last_eff[pq[mine]][:, None] + shift[None, :], people.dob.to_numpy()[mine][:, None])
                  != age[mine][:, None])
        lo, hi = np.maximum(start - lead, 0), np.minimum(day[i][:, None], start)
        inside = lambda x: np.clip(x, 0, V)
        ok &= (older == 0) & ((hi == day[i][:, None]) | (opened[ch, inside(hi) + 1] - opened[ch, inside(lo)] > 0))
        w_start = np.where(ok, start_w[ch, inside(start)], 0.0)
        # what changed, among the ways open to the quote
        w = np.tile([weight for _, _, weight in REVISION_WAYS], (m, 1)) * ~used[i][:, item_of]
        for key, open_ in {("limit", "lowered"): bi[i] + 1 < len(C.BI_LIMITS), ("limit", "raised"): bi[i] > 0,
                           ("start date", "moved"): w_start.sum(axis=1) > 0, ("vehicles", "added"): added[i] >= 0,
                           ("vehicles", "removed"): n_veh[i] < most_cars, ("telematics", "joined"): tele[i],
                           ("telematics", "left"): ~tele[i], ("drivers", "added"): left_off[i] >= 0,
                           ("drivers", "removed"): (n_drv[i] < most_drivers) & unsurcharged[i]}.items():
            w[:, way[key]] *= open_
        pick = _choose(R.random(m), w)
        used[i, item_of[pick]] = True
        u_start, u_same, u_day, u_order = (R.random(m) for _ in range(4))
        z_comp = R.standard_normal(m)
        did = lambda item, how: pick == way[(item, how)]
        bi[i[did("limit", "lowered")]] += 1                 # lowered since: this version had the higher limit
        bi[i[did("limit", "raised")]] -= 1
        moved = did("start date", "moved")
        eff[i[moved]] = start[moved][np.arange(moved.sum()), _choose(u_start[moved], w_start[moved])]
        j = i[did("vehicles", "added")]                     # added since: this version did not have the car
        without[j], n_veh[j] = added[j], n_veh[j] - 1
        j = i[did("vehicles", "removed")]
        extra[j], n_veh[j] = like[j], n_veh[j] + 1
        j = i[did("term", "changed")]
        term[j] = np.where(term[j] == terms[0], terms[-1], terms[0])
        j = i[did("telematics", "joined") | did("telematics", "left")]
        tele[j] = ~tele[j]
        j = i[did("drivers", "added")]                      # added since: this version left the driver off
        n_drv[j] -= 1
        young[j] = np.where(n_drv[j] == 1, ni_age[j], np.minimum(young_without[j], ni_age[j]))
        no_occasional[j] = only_occasional[j]
        j = i[did("drivers", "removed")]                    # removed since: this version still listed them
        n_drv[j] += 1
        young[j] = np.minimum(young[j], gone_age[j])
        with_occasional[j] = True
        # the day it was given: the day of the version that replaced it, or an earlier day the channel quotes on
        later = day[i]
        lo, hi = np.maximum(eff[i] - lead, 0), np.minimum(later, eff[i])
        can_same = hi == later
        before = np.where(can_same, hi - 1, hi)[:, None] - np.arange(lead + 1)[None, :]
        w_day = np.where(before >= lo[:, None], open_w[ch, inside(before)], 0.0)
        another = w_day.sum(axis=1) > 0
        same = can_same & ((u_same < SAME_DAY_REVISION_P) | ~another)
        day[i] = np.where(same, later, np.where(another, before[np.arange(m), _choose(u_day, w_day)], hi))
        order[i] = u_order * np.where(day[i] == later, order[i], 1.0)
        level = cal.rate_level_at(eff) / cal.rate_level_at(last_eff)
        premium = _price(plan, cars, q, bi, tele, term, level, without, extra, extra_factor, no_occasional, with_occasional)
        # the best competing premium: a competitor prices a change of limit, cars or drivers its own way, in the same
        # direction as ours; one only our program prices (our telematics discount, term or filed rate) leaves it be
        own = np.isin(np.array(items, dtype=object)[item_of[pick]], OWN_ITEMS)
        theirs[i] = theirs[i] * np.where(own, 1.0, np.exp(np.log(premium[i] / ours[i]) * np.exp(COMPETITOR_REVISION_SIGMA * z_comp)))
        ours[i] = premium[i]
        out.append(q.iloc[i].assign(
            quote_day=day[i], eff=eff[i], pol=-1, n_drv=n_drv[i], n_veh=n_veh[i], young=young[i], bi_opt=bi[i],
            telematics=tele[i], term_months=term[i], premium=premium[i], bound=False,
            log_ratio=np.log(premium[i] / theirs[i]),
            order=order[i], quote=i, version=k[i] + 1 - step, status="Superseded", reason=""))
    return pd.concat(out, ignore_index=True), k + 1
