"""Build the insured population: policies (households), drivers, vehicles, coverages, driver records.

Everything here is fixed at the time a policy is first written. Things that change over
time (age, prior claims, premium, renewal) are handled in simulate.py.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from . import config as C
from . import names, truth
from . import market
from .refdata import Reference, day_weight, stream


@dataclass
class Population:
    pol: pd.DataFrame        # one row per policy
    drv: pd.DataFrame        # one row per driver
    veh: pd.DataFrame        # one row per insured vehicle
    usage: pd.DataFrame      # who drives which vehicle, and how much (sorted by vehicle)
    incidents: pd.DataFrame  # violations and prior-carrier accidents (driver, day, kind, description)
    zip_truth: pd.DataFrame  # true ZIP hazard, including the part the insurer cannot see
    agencies: pd.DataFrame
    # household members excluded from the policy (config.EXCLUDED): one row per person, at most one a policy, with a
    # driver's columns, and their incidents. They are kept apart from `drv` and `incidents`: nothing that rates,
    # underwrites or assigns cars reads them. tables.py lists them in the driver table (with_excluded)
    excl: pd.DataFrame = None
    excl_incidents: pd.DataFrame = None


def row_choice(p: np.ndarray, rng: np.random.Generator) -> np.ndarray:
    """Sample one column index per row of a weight matrix."""
    cum = np.cumsum(p, axis=1)
    u = rng.random(len(p))[:, None] * cum[:, -1:]
    return np.minimum((u > cum).sum(axis=1), p.shape[1] - 1)


AGENCY_WORDS = ["Lakeshore", "Prairie", "Fox Valley", "North Shore", "Midway", "Heartland", "Great Lakes", "Tri-County",
                "Windy City", "Riverwalk", "Parkway", "Cornerstone", "Gateway", "Landmark", "Keystone", "Meridian",
                "Summit", "Harbor", "Liberty", "Unity", "Beacon", "Crossroads", "Evergreen", "Pinnacle", "Blackhawk",
                "Prairie State", "Fox River", "Kane County", "DuPage", "Will County", "McHenry County", "Calumet",
                "Burnham", "Marquette", "Illini", "Tollway", "Southland", "Northwest", "Oak Leaf", "Three Rivers",
                "Lincoln", "Garfield", "Riverside", "Lakeview", "Stonebridge", "Ironwood", "Silver Maple", "Blue Heron",
                "Red Oak", "Cardinal", "Monarch", "Sentinel", "Frontier", "Compass", "Anchor", "Bridgeview", "Heritage",
                "Homestead", "Millennium", "Skyline", "Lighthouse", "Old Mill", "Goldfinch", "Bluestem"]
AGENCY_SUFFIXES = ["Insurance Agency", "Insurance Group", "Insurance Services", "Insurance Brokers", "Agency"]
# How independent agencies are named (ASSUMED): after the owner, two partners, the town, or a trade name.
AGENCY_NAME_STYLE_P = dict(owner=0.42, partners=0.08, town=0.12, trade=0.38)
AGENCY_SIZE_SIGMA = {"Independent Agent": 1.10, "Exclusive Agent": 0.50}   # lognormal spread of agency size (ASSUMED)
# Commission schedules (ASSUMED, typical of personal auto): share of written premium paid to the agency
COMMISSION = {"Independent Agent": dict(new=[0.12, 0.13, 0.15], new_p=[0.35, 0.40, 0.25], renewal_cut=0.02),
              "Exclusive Agent": dict(new=[0.10, 0.11, 0.12], new_p=[0.30, 0.40, 0.30], renewal_cut=0.03)}


def _agency_names(rng: np.random.Generator, exclusive: np.ndarray, city: np.ndarray, first: np.ndarray,
                  last: np.ndarray, partner: np.ndarray) -> list[str]:
    """A name for each agency, no two alike. An exclusive agent's office carries the agent's own name; an
    independent agency is named after its owner, two partners, its town or a trade name."""
    styles = list(AGENCY_NAME_STYLE_P)
    trade = list(rng.permutation(AGENCY_WORDS))
    seen, out = set(), []
    for i in range(len(city)):
        suffix = AGENCY_SUFFIXES[rng.integers(len(AGENCY_SUFFIXES))]
        style = styles[rng.choice(len(styles), p=list(AGENCY_NAME_STYLE_P.values()))]
        options = []
        if exclusive[i]:
            options = [f"{first[i]} {last[i]} Agency", f"{first[i]} {last[i]} Insurance Agency"]
        elif style == "partners" and partner[i] != last[i]:
            options = [f"{last[i]} & {partner[i]} Insurance"]
        elif style == "town":
            options = [f"{city[i]} {suffix}"]
        elif style == "trade" and trade:
            options = [f"{trade.pop()} {suffix}"]
        options += [f"{last[i]} {suffix}", f"{last[i]} & Associates Insurance", f"{last[i]} Insurance of {city[i]}",
                    f"{first[i]} {last[i]} Insurance Agency of {city[i]}"]
        name = next((o for o in options if o not in seen), f"{options[-1]} ({i + 1})")
        seen.add(name)
        out.append(name)
    return out


NO_TERMINATION = 10 ** 9              # an agency still appointed: a day that never comes


def _agencies(ref: Reference, rng: np.random.Generator) -> pd.DataFrame:
    """The agencies and the two direct units. Each agency has a size, a home ZIP, a principal (its owner, who is
    its first producer), a commission schedule and two hidden traits the insurer does not record: the quality
    of the book it writes (a multiplier on its customers' at-fault propensity) and how well it keeps its
    customers (a shift in their renewal odds). Sizes are long-tailed: a carrier's independent agencies are
    mostly small appointments, with a few large ones writing much of the premium."""
    z, ns = ref.zips, ref.names
    n_ind, n_exc = C.N_AGENCIES["Independent Agent"], C.N_AGENCIES["Exclusive Agent"]
    m = n_ind + n_exc
    exclusive = np.arange(m) >= n_ind
    homes = rng.choice(len(z), m, replace=m > len(z), p=(z.population / z.population.sum()).to_numpy())
    group = ns.draw_group(rng, ns.zip_mix(z.iloc[homes]))
    male = rng.random(m) < 0.6
    first = ns.first_name(rng, group, male, 1955 + rng.integers(0, 30, m))
    last, partner = ns.surname(rng, group), ns.surname(rng, group)
    size = np.exp(rng.normal(0, np.where(exclusive, AGENCY_SIZE_SIGMA["Exclusive Agent"], AGENCY_SIZE_SIGMA["Independent Agent"])))
    ag = pd.DataFrame(dict(agency_id=np.arange(1, m + 1),
                           name=_agency_names(rng, exclusive, z.city.to_numpy()[homes], first, last, partner),
                           channel=np.where(exclusive, C.CHANNELS[1], C.CHANNELS[0]), zi=homes.astype(int), size=size,
                           principal_first=first, principal_last=last))
    direct = pd.DataFrame(dict(agency_id=[m + 1, m + 2], name=["Direct - Online", "Direct - Contact Center"], channel="Direct",
                               zi=-1, size=[0.7, 0.3], principal_first="", principal_last=""))
    ag = pd.concat([ag, direct], ignore_index=True)
    rho = C.AGENCY_QUALITY_RETENTION_CORR
    e1, e2 = rng.standard_normal(len(ag)), rng.standard_normal(len(ag))
    agent = (ag.channel != "Direct").to_numpy()
    ag["quality"] = np.where(agent, C.AGENCY_QUALITY_SIGMA * e1, 0.0)            # log at-fault propensity
    ag["retention"] = np.where(agent, C.AGENCY_RETENTION_SIGMA * (rho * e1 + np.sqrt(1 - rho ** 2) * e2), 0.0)
    new, ren = np.zeros(len(ag)), np.zeros(len(ag))
    for ch, c in COMMISSION.items():
        k = (ag.channel == ch).to_numpy()
        new[k] = rng.choice(c["new"], k.sum(), p=c["new_p"])
        ren[k] = new[k] - c["renewal_cut"]
    ag["commission_new"], ag["commission_renewal"] = new, ren
    # appointed (first contracted) some years before the extract begins
    # (no earlier than the company's founding, when its direct units opened)
    since_founding = (ref.cal.start.astype("M8[D]") - np.datetime64(C.FOUNDED, "D")).astype(int)
    appointed = -np.where(agent, rng.integers(400, since_founding, len(ag)), since_founding)
    ag["appointed_days_before_start"] = -ref.cal.next_business(appointed)       # contracts take effect on business days
    # terminations inside the extract (config.AGENCY_TERMINATION): small agencies more often than large ones. Drawn
    # last, so everything above is as it was
    at = C.AGENCY_TERMINATION
    small = ag["size"].to_numpy() < np.median(ag["size"].to_numpy()[agent])
    hazard = at["rate"] * np.where(small, at["small"], at["large"]) / ((at["small"] + at["large"]) / 2)
    after = np.floor(rng.exponential(1.0, len(ag)) / hazard * 365.25).astype(np.int64)
    ended = agent & (after > 30) & (after <= ref.cal.valuation_day - at["quiet_days"])
    ag["terminated_day"] = np.where(ended, ref.cal.next_business(np.minimum(after, ref.cal.valuation_day)), NO_TERMINATION)
    return ag


YOUNG_DIRECT = 0.25        # share of named insureds under 35 who buy direct, online (ASSUMED)


def build(cfg: C.Config, ref: Reference, tag: str = "", channel_w=None, shoppers: bool = False) -> Population:
    """The insured population. `tag` draws different households (for quotes that never bound) while keeping
    the same ZIP hazards and agencies; `channel_w` weights each channel's share of households of a given age (as
    quotes outnumber policies by one over the channel's conversion); `shoppers` spreads the households over the
    months as everyone who asks for a quote, not only those who buy (market.py)."""
    z, cal = ref.zips, ref.cal
    n = cfg.n_policies
    Z = len(z)

    # ---- true ZIP hazard ------------------------------------------------------
    r = stream(cfg.seed, "zip")
    zt = pd.DataFrame({"zip": z.zip, "location_id": z.location_id})
    zt["crash_random_effect"] = r.normal(0, C.ZIP_RANDOM_EFFECT_SIGMA["crash"], Z)
    zt["theft_random_effect"] = r.normal(0, C.ZIP_RANDOM_EFFECT_SIGMA["theft"], Z)
    zt["true_crash_hazard"] = z.crash_hazard_index * np.exp(zt.crash_random_effect)
    zt["true_theft_hazard"] = z.theft_hazard_index * np.exp(zt.theft_random_effect)
    zt["density_factor"] = np.clip((z.population_density_sqmi / 5000) ** 0.25, 0.6, 1.8)
    zt["animal_factor"] = np.clip((z.population_density_sqmi / 3000) ** -0.5, 0.25, 3.0)
    zt["p_other_driver_uninsured"] = np.clip(C.P_UNINSURED_BASE * z.crash_hazard_index ** 0.9, 0.06, 0.40)
    penetration = np.exp(r.normal(0, C.ZIP_PENETRATION_SIGMA, Z))

    # ---- policies ---------------------------------------------------------------
    r = stream(cfg.seed, "policy" + tag)
    w = (z.households_with_vehicle * penetration).to_numpy()
    zi = r.choice(Z, n, p=w / w.sum())
    zr = z.iloc[zi].reset_index(drop=True)
    term_months = r.choice(list(C.TERM_MONTHS_P), n, p=list(C.TERM_MONTHS_P.values()))
    n_init = int(round(n * cfg.initial_book_share))
    is_init = np.arange(n) < n_init
    n_months = (cal.date(cal.valuation_day).astype("M8[M]") - cal.start.astype("M8[M]")).astype(int) + 1
    # The month of each policy's first term in the data. The book already in force on the start date
    # enters with the term that spans that date (it began up to one term earlier, and only the part
    # after the start is earned); new business enters with its first term.
    renew_month = r.integers(0, 12, n) % term_months
    month_u = r.random(n)          # the month a new customer arrives, as a position in its channel's months
    dom_u = r.random(n)            # anniversary day, as a position within the month the policy was written

    bands = list(C.AGE_BAND_BOUNDS)
    band_mid = np.array([np.mean(C.AGE_BAND_BOUNDS[b]) for b in bands])
    tilt = np.exp(np.where(is_init[:, None], C.AGE_TILT_IN_FORCE, C.AGE_TILT_NEW_BUSINESS) * (band_mid[None, :] - 45))
    wb = zr[[f"age_share_{b}" for b in bands]].to_numpy() * np.array([C.HOUSEHOLDER_WEIGHT[b] for b in bands]) * tilt
    bi_ = row_choice(wb, r)
    lo = np.array([C.AGE_BAND_BOUNDS[b][0] for b in bands])[bi_]
    hi = np.array([C.AGE_BAND_BOUNDS[b][1] for b in bands])[bi_]
    ni_age = lo + r.random(n) * (hi - lo)

    # Channel first, then the household's hidden stability (config.STABILITY_*): the book already in force has
    # been selected by years of renewals, new customers arrive less settled, and the channels differ.
    # a quarter of households under 35 buy direct, whatever the rest's mix would be
    if channel_w is None:
        channel = r.choice(3, n, p=C.CHANNEL_P)
        channel = np.where((ni_age < 35) & (r.random(n) < YOUNG_DIRECT), 2, channel)
    else:
        mix = np.array(C.CHANNEL_P)
        young_mix = (1 - YOUNG_DIRECT) * mix + YOUNG_DIRECT * (np.arange(3) == 2)
        channel = row_choice(np.where((ni_age < 35)[:, None], young_mix, mix) * np.asarray(channel_w)[None, :], r)
    # new business arrives when households shop and the company's prices win them (market.month_weights)
    mw = np.cumsum(market.month_weights(cal, n_months, shoppers), axis=1)
    arrive = np.minimum((month_u[:, None] * mw[channel, -1:] > mw[channel]).sum(axis=1), n_months - 1)
    first_month = np.where(is_init, renew_month - term_months, arrive)
    S = C.STABILITY_ON
    stab = r.normal(0, 1, n) + np.where(is_init, C.STABILITY_SHIFT["opening"], C.STABILITY_SHIFT["new"]) \
        + np.array([C.STABILITY_CHANNEL[c] for c in C.CHANNELS])[channel]

    # Households with many vehicles often split them across policies, so the tail is thinned (ASSUMED).
    n_veh = 1 + row_choice(zr[["veh_hh_share_1", "veh_hh_share_2", "veh_hh_share_3", "veh_hh_share_4plus"]].to_numpy()
                           * np.array([1.15, 1.0, 0.65, 0.45]), r)
    p_m = np.interp(ni_age, [18, 24, 28, 35, 50, 65, 85], [0.05, 0.18, 0.42, 0.58, 0.63, 0.60, 0.45])
    odds = p_m / (1 - p_m) * np.array([0.45, 1.8, 2.2, 2.2])[n_veh - 1] * np.exp(S["married"] * stab)
    married = r.random(n) < odds / (1 + odds)
    p_own = zr.pct_owner_occupied.to_numpy().clip(0.03, 0.97)
    odds = p_own / (1 - p_own) * np.interp(ni_age, [18, 25, 35, 50, 70], [0.2, 0.35, 0.9, 1.5, 1.8]) * np.where(married, 1.6, 0.8) \
        * np.exp(S["homeowner"] * stab)
    homeowner = r.random(n) < odds / (1 + odds)
    income = zr.median_household_income.to_numpy() * np.interp(ni_age, [18, 25, 35, 50, 65, 80], [0.5, 0.75, 1.0, 1.15, 0.95, 0.7]) \
        * np.where(married, 1.25, 0.8) * np.exp(r.normal(0, 0.5, n))
    inc_rel = income / 85_000

    agencies = _agencies(ref, stream(cfg.seed, "agency"))
    agency_id = np.zeros(n, dtype=int)
    lat, lon = zr.lat.to_numpy(), zr.lon.to_numpy()
    for ch in range(3):
        a = agencies[agencies.channel == C.CHANNELS[ch]]
        m = np.flatnonzero(channel == ch)
        if ch == 2:
            wgt = np.tile(a["size"].to_numpy(), (len(m), 1))
        else:
            az = z.iloc[a.zi]
            dist = 69 * np.hypot(lat[m, None] - az.lat.to_numpy()[None], (lon[m, None] - az.lon.to_numpy()[None]) * 0.745)
            wgt = a["size"].to_numpy()[None] * np.exp(-dist / 7.0) + 1e-6
        agency_id[m] = a.agency_id.to_numpy()[row_choice(wgt, r)]

    # terms completed before the first term in the data: settled households have been customers for longer
    tenure_mean = 4.5 * np.exp(S["tenure"] * (stab - C.STABILITY_SHIFT["opening"]) - S["tenure"] ** 2 / 2)
    tenure_terms = np.where(is_init, np.floor(r.exponential(tenure_mean) * 12 / term_months), 0).astype(int)
    # no customer is older than the company (config.FOUNDED): a longer tenure is drawn again
    founded = (np.datetime64(C.FOUNDED, "M") - cal.start.astype("M8[M]")).astype(int)
    longest = ((first_month - founded) // term_months).clip(0)
    over = tenure_terms > longest
    while over.any():
        tenure_terms[over] = np.floor(r.exponential(tenure_mean[over]) * 12 / term_months[over]).astype(int)
        over = tenure_terms > longest
    tenure_terms = np.minimum(tenure_terms, ((ni_age - 18).clip(0) * 12 / term_months).astype(int))
    p_mp = np.where(homeowner, 0.55, 0.20) * np.array([1.0, 1.25, 0.7])[channel]
    odds = p_mp / (1 - p_mp) * np.exp(S["multi_policy"] * stab)
    multi_policy = r.random(n) < odds / (1 + odds)
    first_month, tenure_terms, dom = policy_calendar(cal, is_init, first_month, tenure_terms, term_months, dom_u, channel)
    first_day = cal.day_of(first_month, dom)
    inception_day = cal.day_of(first_month - tenure_terms * term_months, dom)     # when the policy was first written
    # a household that would have gone to an agency terminated by then goes to another of its channel, still appointed
    # that day (its own draws, so nothing else moves)
    gone = np.flatnonzero(agencies.terminated_day.to_numpy()[agency_id - 1] <= inception_day)
    if len(gone):
        ra = stream(cfg.seed, "agency terminations" + tag)
        for ch in range(2):
            a = agencies[agencies.channel == C.CHANNELS[ch]]
            m = gone[channel[gone] == ch]
            az = z.iloc[a.zi]
            dist = 69 * np.hypot(lat[m, None] - az.lat.to_numpy()[None], (lon[m, None] - az.lon.to_numpy()[None]) * 0.745)
            wgt = (a["size"].to_numpy()[None] * np.exp(-dist / 7.0) + 1e-6) * (a.terminated_day.to_numpy()[None] > inception_day[m, None])
            agency_id[m] = a.agency_id.to_numpy()[row_choice(wgt, ra)]

    pol = pd.DataFrame(dict(
        pol=np.arange(n), zi=zi, term_months=term_months, first_month=first_month, dom=dom, first_day=first_day,
        is_initial=is_init, tenure_terms=tenure_terms, n_veh=n_veh, married=married, homeowner=homeowner,
        income=income, inc_rel=inc_rel, channel=channel, agency_id=agency_id, multi_policy=multi_policy, ni_age=ni_age,
        stab=stab, agency_retention=agencies.retention.to_numpy()[agency_id - 1], inception_day=inception_day))
    in_city = (zr.region == "City of Chicago").to_numpy()

    # ---- drivers ----------------------------------------------------------------
    r = stream(cfg.seed, "driver" + tag)
    spouse = married & (r.random(n) < 0.93)
    other_adult = ~married & (n_veh >= 2) & (r.random(n) < 0.45) | ~married & (n_veh == 1) & (r.random(n) < 0.06)
    kid_rate = np.where((ni_age >= 36) & (ni_age <= 62), np.array(C.KID_RATE_BY_VEHICLES)[n_veh - 1], 0.0)
    n_kids = np.minimum(r.poisson(kid_rate), 2)
    parts = []
    parts.append(pd.DataFrame(dict(pol=np.arange(n), role=0, age=ni_age)))
    s_idx = np.flatnonzero(spouse)
    sp_age = np.clip(ni_age[s_idx] + r.normal(0, 3.5, len(s_idx)), 18, 92)
    parts.append(pd.DataFrame(dict(pol=s_idx, role=1, age=sp_age)))
    o_idx = np.flatnonzero(other_adult)
    parts.append(pd.DataFrame(dict(pol=o_idx, role=2, age=np.clip(ni_age[o_idx] + r.normal(0, 10, len(o_idx)), 18, 90))))
    k_idx = np.repeat(np.arange(n), n_kids)
    kid_age = 16 + r.random(len(k_idx)) * np.minimum(9, ni_age[k_idx] - 19 - 16).clip(1)
    younger = np.asarray(ni_age, dtype=float).copy()
    younger[s_idx] = np.minimum(younger[s_idx], sp_age)
    kid_age = np.minimum(kid_age, younger[k_idx] - 18)            # each parent was at least 18 at the birth
    parts.append(pd.DataFrame(dict(pol=k_idx, role=3, age=kid_age))[kid_age >= 16])
    drv = pd.concat(parts, ignore_index=True)
    drv["neg_age"] = -drv.age
    drv = drv.sort_values(["pol", "role", "neg_age"], kind="stable").drop(columns="neg_age").reset_index(drop=True)
    nd = len(drv)
    drv["drv"] = np.arange(nd)
    drv["ord"] = drv.groupby("pol").cumcount()
    p_ = drv.pol.to_numpy()
    ni_male = r.random(n) < np.where(married, 0.60, 0.50)
    male = np.where(drv.role == 0, ni_male[p_], np.where(drv.role == 1, ni_male[p_] ^ (r.random(nd) < 0.97), r.random(nd) < 0.5))
    drv["male"] = male
    age = drv.age.to_numpy()
    u = r.random(nd)
    p_div = np.interp(age, [18, 30, 45, 60, 80], [0.0, 0.08, 0.25, 0.28, 0.15])
    p_wid = np.interp(age, [18, 55, 70, 85], [0.0, 0.02, 0.15, 0.45])
    single_status = np.where(u < p_wid, "W", np.where(u < p_wid + p_div, "D", "S"))
    drv["marital"] = np.where((drv.role <= 1) & married[p_], "M", np.where(drv.role == 3, "S", single_status))
    drv["dob_day"] = np.floor(pol.first_day.to_numpy()[p_] - age * 365.25).astype(int)
    transit = zr.pct_commute_transit.to_numpy()[p_]
    scale = np.where(drv.role == 3, 0.6, 0.8 + 5.0 * transit)
    u_lic = -np.expm1(-r.exponential(scale) / scale)       # uniform (an exponential draw, as the stream always made here)
    drv["licensed_day"] = drv.dob_day + (licence_age(u_lic, age, transit) * 365.25).astype(int)
    # the named insured took the policy out: an adult, and licensed, by its inception. A tenure that would start
    # before they turned 18 is shortened (the policy was first written later), and one written after a late
    # licence means they were licensed by then
    ni_row = np.flatnonzero(drv.role.to_numpy() == 0)
    ni_pol = p_[ni_row]
    adult_day = drv.dob_day.to_numpy()[ni_row] + int(18 * 365.25) + 1
    tenure = pol.tenure_terms.to_numpy().copy()
    tm_, fm_, dom_ = pol.term_months.to_numpy(), pol.first_month.to_numpy(), pol.dom.to_numpy()
    young = (tenure[ni_pol] > 0) & (cal.day_of(fm_[ni_pol] - tenure[ni_pol] * tm_[ni_pol], dom_[ni_pol]) < adult_day)
    while young.any():
        tenure[ni_pol[young]] -= 1
        young = (tenure[ni_pol] > 0) & (cal.day_of(fm_[ni_pol] - tenure[ni_pol] * tm_[ni_pol], dom_[ni_pol]) < adult_day)
    pol["tenure_terms"] = tenure
    pol["inception_day"] = cal.day_of(fm_ - tenure * tm_, dom_)
    lic = drv.licensed_day.to_numpy().copy()
    renewing = tenure[ni_pol] > 0
    lic[ni_row[renewing]] = np.minimum(lic[ni_row[renewing]], pol.inception_day.to_numpy()[ni_pol[renewing]])
    drv["licensed_day"] = lic
    # frailty: each driver's own, times what the household shares (a random part and its stability), times the
    # book it came through (its channel and the quality of its agency)
    household = np.exp(r.normal(-C.HOUSEHOLD_SIGMA ** 2 / 2, C.HOUSEHOLD_SIGMA, n)) \
        * np.exp(-C.STABILITY_FREQ * stab - C.STABILITY_FREQ ** 2 / 2)
    book = np.exp(agencies.quality.to_numpy()[agency_id - 1]) * np.array([C.CHANNEL_FREQ[c] for c in C.CHANNELS])[channel]
    drv["latent"] = r.gamma(C.LATENT_GAMMA_SHAPE, 1 / C.LATENT_GAMMA_SHAPE, nd) * (household * book)[p_]
    pol["household_factor"] = household * book
    # good grades are a trait; the discount itself depends on the date (truth.good_student)
    drv["good_grades"] = (drv.role == 3) & (r.random(nd) < C.GOOD_STUDENT_GRADES_P)
    drv["school_end_day"] = drv.dob_day + (school_end_age(r, nd) * 365.25).astype(int)
    drv["employed"], drv["commute_miles"] = draw_commute(r, age, zr.iloc[p_], in_city[p_])
    # names (see autoins/names.py): a synthetic race and ethnicity group from the ZIP's Census mix, used only for names
    nr, ns = stream(cfg.seed, "names" + tag), ref.names
    mix = ns.zip_mix(zr)
    hh_group = ns.draw_group(nr, mix)
    role = drv.role.to_numpy()
    p_same = np.where(role == 1, names.SAME_GROUP_SPOUSE, np.where(role == 2, names.SAME_GROUP_OTHER_ADULT, 1.0))
    group = ns.related_group(nr, hh_group[p_], mix[p_], p_same)
    drv["race_group"] = group
    drv["first_name"] = ns.first_name(nr, group, male, np.floor(cal.year_frac(drv.dob_day.to_numpy())).astype(int))
    # everyone has a surname of their own group; a couple shares the husband's unless the wife kept hers, and the
    # children carry the couple's (names.KEPT_OWN_SURNAME). Other adults keep their own
    own = ns.surname(nr, group)
    keep = nr.random(nd) < names.KEPT_OWN_SURNAME[group]
    ni_of, sp_of = np.full(n, -1), np.full(n, -1)
    ni_of[p_[role == 0]], sp_of[p_[role == 1]] = np.flatnonzero(role == 0), np.flatnonzero(role == 1)
    has_sp = sp_of >= 0
    sp_male = np.where(has_sp, male[np.maximum(sp_of, 0)], False)
    husband = np.where(has_sp & ~male[ni_of] & sp_male, sp_of, ni_of)        # whose surname the household carries
    shared = own[husband]
    partner_male = np.where(role == 0, sp_male[p_], male[ni_of[p_]])
    may_keep = ((role == 0) & has_sp[p_] & ~male & partner_male) | ((role == 1) & ~(male & ~partner_male))
    drv["last_name"] = np.where((role == 2) | (may_keep & keep), own, shared[p_])
    # no two people in a household share a full name: a clash is named again
    born = np.floor(cal.year_frac(drv.dob_day.to_numpy())).astype(int)
    for _ in range(20):
        dup = drv.duplicated(["pol", "first_name", "last_name"]).to_numpy()
        if not dup.any():
            break
        fn = drv.first_name.to_numpy().copy()
        fn[dup] = ns.first_name(nr, group[dup], male[dup], born[dup])
        drv["first_name"] = fn
    n_drv = drv.groupby("pol").size().reindex(range(n)).to_numpy()
    pol["n_drv"] = n_drv

    # ---- vehicles -----------------------------------------------------------------
    r = stream(cfg.seed, "vehicle" + tag)
    vp = np.repeat(np.arange(n), n_veh)
    nv = len(vp)
    # a household shopping because it has just bought a car new: a new-business policy's first car may be one bought
    # that day (config.NEW_BUSINESS_NEW_CAR), of the model year then on sale
    rn = stream(cfg.seed, "new business new cars" + tag)
    u_new, u_year, u_own, u_term = rn.random(n), rn.random(nv), rn.random(nv), rn.random(nv)
    first_car = np.r_[True, vp[1:] != vp[:-1]] if nv else np.zeros(0, dtype=bool)
    written = (pol.tenure_terms.to_numpy() == 0) & (pol.first_day.to_numpy() >= 0)
    fresh = first_car & (written & purchase_new(u_new, inc_rel, C.NEW_BUSINESS_NEW_CAR))[vp]
    veh = draw_vehicles(ref, r, vp, cal.year_frac(pol.first_day.to_numpy()[vp]), inc_rel[vp],
                        zr.population_density_sqmi.to_numpy()[vp], age_scale=C.FLEET_AGE["scale"], age_shape=C.FLEET_AGE["shape"],
                        bought_new=fresh, day=pol.first_day.to_numpy()[vp], u_year=u_year)
    veh["fresh"], veh["u_own"], veh["u_term"] = fresh, u_own, u_term
    model_year = veh.model_year.to_numpy()
    # rank vehicles within the policy by value (most valuable first) and assign primary drivers
    veh["neg_value"] = -truth.actual_cash_value(veh.msrp.to_numpy(), model_year, pol.first_day.to_numpy()[vp], cal)
    veh = veh.sort_values(["pol", "neg_value"], kind="stable").drop(columns="neg_value").reset_index(drop=True)
    veh["veh"] = np.arange(nv)
    veh["rank"] = veh.groupby("pol").cumcount()
    vp = veh.pol.to_numpy()
    first_drv = drv.groupby("pol").drv.first().to_numpy()
    primary_ord = np.where(veh["rank"] < n_drv[vp], veh["rank"], 0)
    veh["primary_drv"] = first_drv[vp] + primary_ord
    veh["extra_vehicle"] = veh["rank"] >= n_drv[vp]
    pd_ = veh.primary_drv.to_numpy()
    model_year = veh.model_year.to_numpy()
    age0 = (cal.year_frac(pol.first_day.to_numpy()[vp]) - model_year).clip(0)
    veh["ownership"] = draw_ownership(r, age0)
    # (a car just bought new is leased by NEW_PURCHASE's `lease` share, or financed or paid for as any new car)
    fresh = veh.fresh.to_numpy()
    veh["ownership"] = np.where(fresh, draw_ownership(None, np.zeros(nv), acquired=True, new=fresh, u=veh.u_own.to_numpy()),
                                veh.ownership.to_numpy())
    veh["true_miles"], veh["reported_miles"], veh["use"] = draw_mileage(
        r, drv.commute_miles.to_numpy()[pd_], drv.age.to_numpy()[pd_], drv.employed.to_numpy()[pd_],
        veh.extra_vehicle.to_numpy(), in_city[vp])
    veh["parking"] = draw_parking(r, zr.population_density_sqmi.to_numpy()[vp], homeowner[vp])

    drv["added_day"] = pol.first_day.to_numpy()[drv.pol.to_numpy()]
    drv["removed_day"] = -1
    drv["removal_reason"] = 0          # see simulate.DRIVER_REMOVAL_REASONS
    drv["active"] = True
    usage, assigned = usage_table(veh.veh.to_numpy(), vp, veh.primary_drv.to_numpy(), veh.extra_vehicle.to_numpy(),
                                  drv.drv.to_numpy(), drv.pol.to_numpy())
    drv["assigned"] = assigned
    pol["ni_drv"] = first_drv

    # ---- insurance score, driver records, underwriting tier -------------------------
    r = stream(cfg.seed, "underwriting" + tag)
    # the insurance score reflects the household itself (its income, age, stability and the named insured's own
    # risk), not the agency it came through; it does not use homeownership
    ni_latent = drv.latent.to_numpy()[first_drv] / book
    zscore = (0.20 + 0.50 * np.log(inc_rel) / 0.6 + 0.30 * np.clip((ni_age - 45) / 20, -1.2, 1.5) + S["score"] * stab
              - 0.55 * (np.log(ni_latent) + 0.25) / 0.72 + 0.50 * r.normal(0, 1, n))
    score = np.clip(np.round(700 + 75 * zscore), 350, 900)
    no_hit = r.random(n) < np.interp(ni_age, [18, 22, 30, 60], [0.20, 0.10, 0.03, 0.02])
    pol["insurance_score"] = np.where(no_hit, np.nan, score)
    pol["score_z"] = zscore

    incidents = _driver_records(cfg, ref, pol, drv, zt, r)
    # placement is decided on what the insurer knows when it quotes: a new customer's quote day (drawn here, and
    # used by the simulation and the quote table: a policy whose first term is simulated, from 2021 on), or, for a
    # policy already renewing when the extract opens, before its opening term could be offered (its record when
    # first written is not retained)
    qr = stream(cfg.seed, "quote day" + tag)
    quote_w = np.array([C.DAY_WEIGHTS["quote"][c] for c in C.CHANNELS])[pol.channel.to_numpy()]
    first = pol.first_day.to_numpy()
    lead = cal.weighted_lead(first, *C.NEW_BUSINESS_QUOTE_LEAD_DAYS, lambda d: day_weight(cal, d, quote_w[:, None, :]), qr.random(n))
    pol["quote_day"] = np.where(pol.tenure_terms.to_numpy() > 0, first - C.RENEWAL_OFFER_LEAD_DAYS[1], first - lead)
    fd = pol.quote_day.to_numpy()[incidents.pol.to_numpy()]
    recent = (incidents.day <= fd) & (incidents.day > fd - C.LOOKBACK_DAYS) & (incidents.known_day <= fd)
    pts = np.bincount(incidents.pol[recent], np.where(incidents.kind[recent] == "minor", 1, np.where(incidents.kind[recent] == "major", 4, 3)), n)
    p_lapse = 1 / (1 + np.exp(-(-2.6 - 0.9 * zscore - 0.04 * (ni_age - 40).clip(-22, 0) - S["prior_insurance"] * stab)))
    prior_ins = is_init | (r.random(n) > p_lapse)
    pol["prior_insurance"] = prior_ins
    # company placement (underwriting rules on what the insurer sees): a poor record or score goes to the
    # non-standard company, as does a customer without prior insurance unless the score and record are sound;
    # a strong score, a clean record and continuous insurance go to the preferred company
    weak = (score < 680) | no_hit | (pts >= 2)
    tier = np.where((pts >= 5) | ((score < 560) & ~no_hit) | (~prior_ins & weak), 2,
                    np.where((score >= 740) & ~no_hit & (pts == 0) & prior_ins, 0, 1))
    pol["tier"] = tier
    u = r.random(n)
    p_pif = np.clip(0.30 + 0.12 * zscore + S["paid_in_full"] * stab, 0.05, 0.80)
    p_eft = (1 - p_pif) * np.clip(0.62 + S["eft"] * stab, 0.30, 0.90)
    pol["pay_plan"] = np.where(u < p_pif, 0, np.where(u < p_pif + p_eft, 1, 2))

    # ---- coverages ------------------------------------------------------------------
    r = stream(cfg.seed, "coverage" + tag)
    lat_cov = 0.9 * zscore + 0.5 * homeowner + 0.4 * np.log(inc_rel) + r.normal(0, 1, n) - 1.6 * (tier == 2)
    cuts = np.quantile(lat_cov[tier != 2], np.cumsum(C.BI_LIMIT_P)[:-1])
    pol["bi_opt"] = np.searchsorted(cuts, lat_cov)
    pol["um_opt"] = np.where(r.random(n) < 0.18, 0, pol.bi_opt)
    med = r.choice(len(C.MED_LIMITS), n, p=C.MED_LIMIT_P)
    pol["med_opt"] = np.where((pol.bi_opt == 0) & (r.random(n) < 0.5), 0, med)
    veh_age = age0
    p_full = full_coverage_probability(veh_age, inc_rel[vp], zscore[vp], tier[vp])
    financed = veh.ownership.to_numpy() != "Owned"
    veh["has_coll"] = financed | (r.random(nv) < p_full)
    veh["has_comp"] = veh.has_coll | (r.random(nv) < C.P_COMP_ONLY)
    veh["coll_ded_opt"], veh["comp_ded_opt"] = draw_deductibles(r, inc_rel[vp], zscore[vp])
    veh["full_glass"] = veh.has_comp & (r.random(nv) < C.FULL_GLASS_P)
    veh["has_rent"], veh["rent_opt"], veh["has_tow"] = draw_addons(r, veh.has_coll.to_numpy(), veh.has_comp.to_numpy())
    veh["has_umpd"] = draw_umpd(stream(cfg.seed, "umpd" + tag), veh.has_coll.to_numpy())
    veh["added_day"] = pol.first_day.to_numpy()[vp]
    veh["removed_day"] = -1
    veh["removal_reason"] = 0          # see simulate.REMOVAL_REASONS
    veh["replaces"] = -1               # the vehicle this one replaced
    veh["salvage_title"] = False       # owner kept it after a total loss
    veh["salvage_day"] = -10 ** 9      # the loss after which they kept it
    veh["salvage_known"] = -1          # the day the company learned of it (the claim's first notice)
    veh["removal_known"] = -1          # the day the company learned the car had left
    veh["lost_unknown"] = False        # lost in a claim the company has not heard of by the valuation date
    veh["active"] = True
    # the loans and leases already running on the cars, when each car was bought and joined the policy, and what makes
    # it one car and not just a model year (its condition, odometer, loan and gap cover: equip_cars)
    fr = stream(cfg.seed, "vehicle finance and value" + tag)
    first = pol.first_day.to_numpy()[vp]
    on_sale = on_sale_day(cal, veh.model_year.to_numpy())
    # (a lease on a car the policy had when the extract began still runs on its first day: one that had ended was
    # handed back or bought before the extract, and a car bought out is the household's own, or financed)
    months, elapsed = running_loans(fr, veh.ownership.to_numpy(), (first - on_sale) / 365.25, np.maximum(1 - first, 0) / 365.25)
    loan_start = np.where(months > 0, np.maximum(first - np.round(elapsed * 365.25).astype(np.int64), on_sale), truth.NO_LOAN)
    # a car bought new on the policy's first day: its loan or lease begins that day, on a term written for a new car
    own, fresh, u_term = veh.ownership.to_numpy(), veh.fresh.to_numpy(), veh.u_term.to_numpy()
    new_months = np.where(own == "Leased", _pick(C.LEASE_TERM_P, u_term),
                          np.where(own == "Financed", np.minimum(_pick(C.LOAN_TERM_P, u_term), loan_term_cap(0.0)), 0))
    months = np.where(fresh, new_months, months)
    loan_start = np.where(fresh, np.where(new_months > 0, first, truth.NO_LOAN), loan_start)
    _opening_book_added_days(cfg, cal, pol, drv, veh, tag, loan_start)
    veh["bought_day"] = np.where(fresh, first, veh.bought_day.to_numpy())
    equip_cars(fr, cal, veh, zscore[vp], loan_start, months, fresh=fresh)
    veh.drop(columns=["fresh", "u_own", "u_term"], inplace=True)
    # a deductible worth insuring over, on the car's own value (drawn above, with the coverages)
    worth = truth.car_value({c: veh[c].to_numpy() for c in truth.VALUE_COLUMNS}, slice(None), first, cal)
    veh["coll_ded_opt"] = affordable_deductible(veh.coll_ded_opt.to_numpy(), worth)
    veh["comp_ded_opt"] = np.minimum(veh.comp_ded_opt.to_numpy(), veh.coll_ded_opt.to_numpy() + 1)
    excl, excl_incidents = excluded_members(cfg, ref, pol, drv, zt, tag)

    return Population(pol=pol, drv=drv, veh=veh, usage=usage, incidents=incidents, zip_truth=zt, agencies=agencies,
                      excl=excl, excl_incidents=excl_incidents)


def excluded_share(tier: np.ndarray) -> np.ndarray:
    """The chance each policy lists an excluded household member, by its company tier: config.EXCLUDED's share over
    the book, tilted by the tier weights (their average over these policies keeps the overall share)."""
    w = np.array(C.EXCLUDED["tier_weight"], dtype=float)[np.asarray(tier)]
    return np.clip(C.EXCLUDED["share"] * w / w.mean(), 0.0, 1.0) if len(w) else w


def excluded_members(cfg, ref, pol: pd.DataFrame, drv: pd.DataFrame, zt: pd.DataFrame, tag: str = "") -> tuple[pd.DataFrame, pd.DataFrame]:
    """The household members excluded from their policies (config.EXCLUDED), and their driving records as the company
    saw them when it underwrote the policy. They are people in addition to the rated drivers: a son or daughter of 16
    to 24 (in a household whose named insured is 36 to 62, each parent at least 18 at the birth), or another adult
    with a bad record. Each has a driver's columns (ids are local: 0, 1, ...; tables.with_excluded numbers them after
    the rated drivers), listed when the exclusion was written (with the policy, or with the term in force when the
    extract opens), and stays for the life of the policy. Their draws come from streams of their own, so the rest of
    the population is as it would be without them.
    Returns (members, incidents); incidents hold only what was on the record by the day the policy was underwritten
    (its quote day): the company orders no later record of someone it does not rate. Their accidents came from other
    insurers' reports, so all are from before the member was listed here."""
    E, cal, z = C.EXCLUDED, ref.cal, ref.zips
    r, nr, ns = stream(cfg.seed, "excluded drivers" + tag), stream(cfg.seed, "excluded names" + tag), ref.names
    n = len(pol)
    idx = np.flatnonzero(r.random(n) < excluded_share(pol.tier.to_numpy()))
    m = len(idx)
    ni = pol.ni_drv.to_numpy()[idx]
    ni_age = pol.ni_age.to_numpy()[idx]
    zr = z.iloc[pol.zi.to_numpy()[idx]]
    # the younger parent on the policy: a child is at least 18 years younger
    sp = drv[drv.role.to_numpy() == 1]
    sp_age = pd.Series(sp.age.to_numpy(), index=sp.pol.to_numpy()).reindex(idx).to_numpy()
    younger = np.where(np.isnan(sp_age), ni_age, np.minimum(ni_age, np.nan_to_num(sp_age)))
    kid_age = np.minimum(16 + r.random(m) * 9, younger - 18)
    # an exclusion is written with the policy: on a policy already renewing when the extract opens, with the term in
    # force that day, so a teenager excluded on it was licensed before that term was rated (`rated_by`)
    renewing = pol.tenure_terms.to_numpy()[idx] > 0
    first = pol.first_day.to_numpy()[idx]
    rated_by = first - (C.RENEWAL_OFFER_LEAD_DAYS[1] + 1)
    young = (ni_age >= 36) & (ni_age <= 62) & (r.random(m) < E["youthful_p"]) \
        & (kid_age >= 16 + np.where(renewing, first - rated_by, 0) / 365.25)
    # (another adult is excluded for a bad record, so is old enough to have earned one)
    age = np.where(young, kid_age, np.clip(ni_age + r.normal(0, 10, m), 19, 85))
    role = np.where(young, 3, 2)
    male = r.random(m) < 0.6                                   # (ASSUMED: more often men)
    u = r.random(m)
    p_div = np.interp(age, [18, 30, 45, 60, 80], [0.0, 0.08, 0.25, 0.28, 0.15])
    p_wid = np.interp(age, [18, 55, 70, 85], [0.0, 0.02, 0.15, 0.45])
    marital = np.where(young, "S", np.where(u < p_wid, "W", np.where(u < p_wid + p_div, "D", "S")))
    dob = np.floor(first - age * 365.25).astype(int)
    transit = zr.pct_commute_transit.to_numpy()
    licensed = dob + (licence_age(r.random(m), age, transit) * 365.25).astype(int)
    # the adult has held a licence for two years or more by the quote (long enough for the record they are excluded
    # for), and the teenager on a renewing policy since before its term was rated
    quote = pol.quote_day.to_numpy()[idx]
    sixteen = dob + int(16 * 365.25)
    licensed = np.where(young, np.where(renewing, np.minimum(licensed, np.maximum(rated_by, sixteen)), licensed),
                        np.minimum(licensed, np.maximum(quote - 2 * 365, sixteen)))
    latent = r.gamma(C.LATENT_GAMMA_SHAPE, 1 / C.LATENT_GAMMA_SHAPE, m) * pol.household_factor.to_numpy()[idx] * E["latent"]
    school_end = dob + (school_end_age(r, m) * 365.25).astype(int)
    employed, commute = draw_commute(r, age, zr, (zr.region == "City of Chicago").to_numpy())
    # names: a child carries the household's surname (the husband's, when the named insured is his wife); another
    # adult their own. No one shares a first name with anyone on the policy
    group = ns.related_group(nr, drv.race_group.to_numpy()[ni], ns.zip_mix(zr), np.where(young, 1.0, names.SAME_GROUP_OTHER_ADULT))
    born = np.floor(cal.year_frac(dob)).astype(int)
    first_name = ns.first_name(nr, group, male, born)
    own = ns.surname(nr, group)
    h = drv[(drv.role.to_numpy() == 1) & drv.male.to_numpy()]
    husband = pd.Series(h.last_name.to_numpy(), index=h.pol.to_numpy())
    husband = husband[~husband.index.duplicated()].reindex(idx).to_numpy()
    family = np.where(~drv.male.to_numpy()[ni] & pd.notna(husband), husband, drv.last_name.to_numpy()[ni])
    last_name = np.where(young, family, own)
    on = drv[np.isin(drv.pol.to_numpy(), idx)]
    taken = set(zip(on.pol.to_numpy().tolist(), on.first_name.to_numpy().tolist()))
    for _ in range(20):
        clash = np.array([(q, f) in taken for q, f in zip(idx.tolist(), first_name.tolist())], dtype=bool)
        if not clash.any():
            break
        first_name[clash] = ns.first_name(nr, group[clash], male[clash], born[clash])
    # listed on the policy when the exclusion was written: for a policy already renewing when the extract opens, with
    # the term in force that day, before it was rated (`rated_by`: the company keeps no earlier record of it, as of the
    # policy's first writing); on its first day for one written in it. So the record the company saw then (below) is
    # all from before the member was listed
    added = np.where(renewing, rated_by, first)
    ex = pd.DataFrame(dict(
        pol=idx, role=role, age=age, drv=np.arange(m), ord=pol.n_drv.to_numpy()[idx], male=male, marital=marital, dob_day=dob,
        licensed_day=licensed, latent=latent, good_grades=False, school_end_day=school_end, employed=employed,
        commute_miles=commute, race_group=group, first_name=first_name, last_name=last_name, added_day=added,
        removed_day=-1, removal_reason=0, active=True, assigned=False))
    # the record the company saw when it underwrote the policy: the three years before, known by the quote day. The
    # adult was excluded for it: at least one major violation, convicted and on the record by then
    t0 = np.maximum(first - C.LOOKBACK_DAYS, licensed)
    hazard = zt.true_crash_hazard.to_numpy()[pol.zi.to_numpy()[idx]]
    # (an accident reached the record from another insurer's report, before the member was listed here)
    inc = [violations(ex, t0, quote, r, cal),
           prior_accidents(r, ex.assign(assigned=True), t0, np.minimum(quote, added), first, hazard, cal)]
    bad = np.flatnonzero(~young)
    for kind, mean, least, labels, probs in (("major", E["majors"], 1, C.MAJOR_VIOLATIONS, C.MAJOR_VIOLATION_P),
                                              ("minor", E["minors"], 0, C.MINOR_VIOLATIONS, C.MINOR_VIOLATION_P)):
        d = np.repeat(bad, least + r.poisson(mean, len(bad)))
        span = np.maximum(quote[d] - 150 - t0[d], 1)           # early enough for the conviction to have posted
        day = (t0[d] + r.random(len(d)) * span).astype(int)
        known = cal.spread_business(day + draw_lag(r, len(d), **C.MVR_POSTING_LAG), r.random(len(d)))
        if least:
            # (the major violation each such adult has was on the record by the quote day: one that would have posted
            # later is moved back, its conviction posted the business day before the quote at the latest)
            one = np.r_[True, d[1:] != d[:-1]] & (known > quote[d])
            known[one] = cal.prev_business(quote[d[one]])
            day[one] = np.maximum(np.minimum(day[one], known[one] - C.MVR_POSTING_LAG["min_days"]), t0[d[one]])
        inc.append(pd.DataFrame(dict(drv=d, day=day, kind=kind, description=r.choice(labels, len(d), p=probs), known_day=known)))
    inc = pd.concat(inc, ignore_index=True)
    inc = inc[(inc.known_day.to_numpy() <= quote[inc.drv.to_numpy()]) & (inc.day.to_numpy() >= t0[inc.drv.to_numpy()])].reset_index(drop=True)
    inc["pol"] = idx[inc.drv.to_numpy()]
    inc["conviction_day"] = conviction_days(stream(cfg.seed, "excluded convictions" + tag), cal, inc)
    return ex, inc.sort_values(["drv", "day"], kind="stable").reset_index(drop=True)


def _opening_book_added_days(cfg, cal, pol: pd.DataFrame, drv: pd.DataFrame, veh: pd.DataFrame, tag: str, loan_start=None) -> None:
    """When the drivers and cars of a policy already renewing on the start date joined it. They were on the policy
    before its first term in the extract was rated, so they joined before that rating date: a driver at the
    policy's inception or on being licensed, a car at inception or when it was bought (its model year on sale,
    then a few years' holding), whichever is later. One that would have joined after the rating date makes the
    insurer re-rate that renewal (simulate.run). Policies first written in the extract add everything on their
    first day, after the quote that rated them, as new business does.
    A financed or leased car was bought the day its loan or lease began (`loan_start`, per car; truth.NO_LOAN
    without one), so that is the day it joined, if the policy was already running. Also sets `bought_day`, the day
    the household bought each car, on every policy."""
    r = stream(cfg.seed, "added days" + tag)
    first, renewing = pol.first_day.to_numpy(), pol.tenure_terms.to_numpy() > 0
    inception = cal.day_of(pol.first_month.to_numpy() - pol.tenure_terms.to_numpy() * pol.term_months.to_numpy(),
                           pol.dom.to_numpy())
    before_rating = first - (C.RENEWAL_OFFER_LEAD_DAYS[1] + 1)
    dp = drv.pol.to_numpy()
    # a child joins on being licensed; a spouse or other adult no younger than 18
    adult = np.where(drv.role.to_numpy() == 3, drv.licensed_day.to_numpy(), drv.dob_day.to_numpy() + int(18 * 365.25) + 1)
    joined = np.minimum(np.maximum(np.maximum(inception[dp], drv.licensed_day.to_numpy()), adult), first[dp])
    drv["added_day"] = np.where(renewing[dp], joined, first[dp])
    vp = veh.pol.to_numpy()
    on_sale = on_sale_day(cal, veh.model_year.to_numpy())
    held = before_rating[vp] - np.floor(r.exponential(C.OPENING_CAR_HELD_YEARS * 365.25, len(vp))).astype(int)
    bought = np.maximum(on_sale, held)
    if loan_start is not None:
        bought = np.where(np.asarray(loan_start) > truth.NO_LOAN, loan_start, bought)
    joined = np.minimum(np.maximum(inception[vp], bought), first[vp])
    veh["added_day"] = np.where(renewing[vp], joined, first[vp])
    veh["bought_day"] = np.minimum(bought, veh.added_day.to_numpy())


def on_sale_day(cal, model_year) -> np.ndarray:
    """The day each model year went on sale: October 1 of the year before."""
    year = (np.asarray(model_year, dtype=np.int64) - 1971).astype("M8[Y]")
    return ((year.astype("M8[M]") + np.timedelta64(9, "M")).astype("M8[D]") - cal.start.astype("M8[D]")).astype(np.int64)


def _pick(table: dict, u) -> np.ndarray:
    """The key of `table` (key: probability) each uniform draw u falls on."""
    keys, cum = np.array(list(table)), np.cumsum(list(table.values()))
    return keys[np.searchsorted(cum, u, side="right").clip(0, len(keys) - 1)]


def running_loans(r: np.random.Generator, ownership, years_on_sale, lease_runs=None) -> tuple[np.ndarray, np.ndarray]:
    """The loans and leases already running on cars a household has when its policy enters the data: each one's
    term in months (0 for a car owned outright) and how many years ago it began. A contract still running was taken
    out less than its term ago, and no earlier than the car's model year went on sale (`years_on_sale` ago); a lease
    began on a new car (config.LEASE_NEW_WITHIN_YEARS) and still has `lease_runs` years to run (by car; none if not
    given). Longer terms are likelier to be found still running, in proportion to the time they leave to be found in,
    and the start is even over that time (config.LOAN_TERM_P, LEASE_TERM_P). A loan's term was written for the car's
    age when it began: the mix cut to the longest lenders write at that age (loan_term_cap), so an older car's
    running loan is a shorter one, begun when the car was younger (_running_loan_terms). Two draws per car, whatever
    it is."""
    ownership, years_on_sale = np.asarray(ownership), np.asarray(years_on_sale, dtype=float)
    n = len(ownership)
    runs = np.zeros(n) if lease_runs is None else np.broadcast_to(np.asarray(lease_runs, dtype=float), (n,))
    u_term, u_at = r.random(n), r.random(n)
    months, elapsed = np.zeros(n, dtype=np.int64), np.zeros(n)
    m = np.flatnonzero(ownership == "Financed")
    months[m], elapsed[m] = _running_loan_terms(years_on_sale[m], u_term[m], u_at[m])
    for kind, table, new_within in (("Leased", C.LEASE_TERM_P, C.LEASE_NEW_WITHIN_YEARS),):
        m = np.flatnonzero(ownership == kind)
        terms, share = np.array(list(table)), np.array(list(table.values()))
        age = years_on_sale[m][:, None]
        left = 0.0 if new_within is None else runs[m][:, None]
        hi = np.minimum(terms[None, :] / 12 - left, age)
        lo = np.zeros_like(hi) if new_within is None else np.broadcast_to(np.maximum(age - new_within, 0.0), hi.shape)
        w = share[None, :] * np.clip(hi - lo, 0.0, None)
        # no term fits: the longest, begun as early as it could be and still run (as late as a lease could start on the
        # car new, if that is later)
        none = w.sum(axis=1) <= 0
        w[none, -1] = 1.0
        if new_within is not None:
            lo = lo.copy()
            lo[none, -1] = np.clip(hi[none, -1], 0.0, None)
        cum = np.cumsum(w, axis=1)
        k = (u_term[m][:, None] * cum[:, -1:] > cum).sum(axis=1).clip(0, len(terms) - 1)
        at = np.arange(len(m))
        months[m] = terms[k]
        elapsed[m] = lo[at, k] + u_at[m] * np.clip(hi[at, k] - lo[at, k], 0.0, None)
    return months, elapsed


def _running_loan_terms(age, u_term, u_at) -> tuple[np.ndarray, np.ndarray]:
    """For cars `age` years after their model year went on sale, each financed with a loan still running: the loan's
    term (months) and how many years ago it began. A loan begun when the car was `a` years old has the term drawn
    from config.LOAN_TERM_P cut to loan_term_cap(a), so a term's share is constant within each age band of
    config.LOAN_MAX_TERM_BY_AGE. A loan of term T still running began less than T months ago (and not before the car
    went on sale): the term is drawn in proportion to its share integrated over the ages it could have begun at, and
    the age it began at from that share over those ages (exact over the bands; even within each)."""
    age = np.asarray(age, dtype=float)
    terms, share = np.array(list(C.LOAN_TERM_P)), np.array(list(C.LOAN_TERM_P.values()))
    lo_age = np.array(list(C.LOAN_MAX_TERM_BY_AGE), dtype=float)
    hi_age = np.r_[lo_age[1:], np.inf]
    caps = np.array(list(C.LOAN_MAX_TERM_BY_AGE.values()))
    # each band's term mix after the cap: a term above it is written at the cap instead
    eff = np.zeros((len(caps), len(terms)))
    for b, cap in enumerate(caps):
        np.add.at(eff[b], np.searchsorted(terms, np.minimum(terms, cap)), share)
    # the ages each term could have begun at, (age - T/12, age] within [0, age], against each band
    a0 = np.maximum(age[:, None] - terms[None, :] / 12, 0.0)                              # (car, term)
    a1 = np.maximum(age, 0.0)[:, None]
    span = np.clip(np.minimum(a1[:, :, None], hi_age[None, None, :]) - np.maximum(a0[:, :, None], lo_age[None, None, :]),
                   0.0, None)                                                             # (car, term, band)
    mass = span * eff.T[None, :, :]
    w = mass.sum(axis=2)
    # (a car whose model year is not yet on sale: a loan begun today, on the longest term)
    none = w.sum(axis=1) <= 0
    w[none, -1] = 1.0
    cum = np.cumsum(w, axis=1)
    k = (u_term[:, None] * cum[:, -1:] > cum).sum(axis=1).clip(0, len(terms) - 1)
    at = np.arange(len(age))
    mk = mass[at, k]                                                                      # (car, band)
    cm = np.cumsum(mk, axis=1)
    target = u_at * cm[:, -1]
    b = (target[:, None] >= cm).sum(axis=1).clip(0, len(caps) - 1)
    before = np.where(b > 0, cm[at, np.maximum(b - 1, 0)], 0.0)
    dens = np.maximum(eff[b, k], 1e-12)
    began = np.minimum(np.maximum(a0[at, k], lo_age[b]) + (target - before) / dens, a1[:, 0])
    # (kept two days inside its band, so the start rounded to a whole day is too)
    began = np.maximum(np.minimum(began, hi_age[b] - 2 / 365.25), a0[at, k])
    elapsed = np.where(none, 0.0, np.clip(age - began, 0.0, None))
    return terms[k], elapsed


def loan_term_cap(years) -> np.ndarray:
    """The longest loan term (months) lenders write on a car `years` after its model year went on sale
    (config.LOAN_MAX_TERM_BY_AGE)."""
    ages, caps = np.array(list(C.LOAN_MAX_TERM_BY_AGE)), np.array(list(C.LOAN_MAX_TERM_BY_AGE.values()))
    return caps[np.clip(np.searchsorted(ages, np.asarray(years, dtype=float), side="right") - 1, 0, len(caps) - 1)]


def equip_cars(r: np.random.Generator, cal, veh: pd.DataFrame, score_z, loan_start=None, loan_months=None, new=None,
               fresh=None) -> None:
    """Gives each car what makes it one car and not just a model year, in place: the day it was first sold, its
    condition factor and its odometer (truth.car_factor values it with them), the loan or lease it was bought with
    (truth.loan_balance), and whether it carries gap cover. All the config parameters behind them are ASSUMED.

    `veh` holds the cars as insured (model year, price, ownership, true annual mileage, collision cover), with
    `added_day`, the day each joined the policy, and `bought_day`, the day the household bought it (the same day for
    a car bought while insured here). `loan_start` and `loan_months`: the loans and leases already running on cars
    the household had before (running_loans); without them every loan or lease starts on `bought_day`, on a term
    drawn from config.LOAN_TERM_P cut to the longest lenders write on a car of its age (loan_term_cap). A loan
    smaller than config.LOAN_MIN_AMOUNT is not written: the car was paid for in cash, and is owned outright
    (`ownership` is set so). `new`: for cars bought during the simulation, whether each was bought new (first sold
    the day the household bought it) or used (first sold before); without it, a car counts as bought new when its
    first sale, drawn over the year after its model year went on sale, would come after the household bought it;
    `fresh` marks cars among those known to have been bought new (first sold the day the household bought them).
    `score_z`: the household's insurance score in standard deviations, per car, as a stand-in for its credit. The
    same draws are made for every car, whatever it is, so the stream does not depend on the fleet's mix."""
    n = len(veh)
    my, own = veh.model_year.to_numpy(), veh.ownership.to_numpy()
    added, bought = veh.added_day.to_numpy().astype(np.int64), veh.bought_day.to_numpy().astype(np.int64)
    u_sold, z_cond, z_prior = r.random(n), r.standard_normal(n), r.standard_normal(n)
    delivery = r.integers(C.DELIVERY_MILES[0], C.DELIVERY_MILES[1] + 1, n)
    u_term, z_apr, z_ltv, u_cost, u_gap = r.random(n), r.standard_normal(n), r.standard_normal(n), r.random(n), r.random(n)
    leased, financed = own == "Leased", own != "Owned"
    start = np.where(financed, bought, truth.NO_LOAN) if loan_start is None else np.asarray(loan_start)
    on_sale = on_sale_day(cal, my)
    # first sold some time in the year after its model year went on sale, or the day this household bought it if
    # that came first (it bought the car new); a lease starts on a new car. A car known to be bought new was first
    # sold that day; one bought used, before it (in the year after its model year went on sale)
    new_lease = leased & (start - on_sale <= C.LEASE_NEW_WITHIN_YEARS * 365.25)
    first_sale = on_sale + np.floor(u_sold * 365).astype(np.int64)
    if new is not None:
        new = np.asarray(new, dtype=bool)
        first_sale = np.where(new, bought, on_sale + np.floor(u_sold * np.clip(bought - on_sale, 1, 365)).astype(np.int64))
    elif fresh is not None:
        first_sale = np.where(np.asarray(fresh, dtype=bool), bought, first_sale)
    sold = np.where(new_lease, start, np.minimum(first_sale, bought))
    sigma = C.CAR_CONDITION_SIGMA
    veh["condition"] = np.exp(sigma * z_cond - sigma ** 2 / 2)
    veh["service_day"] = sold
    # the odometer on the day it joined: delivery miles on a new car, else the norm for its years in service times
    # the car's own factor (part this household's driving, part chance)
    sigma = C.PRIOR_MILEAGE_SIGMA
    own_driving = (veh.true_miles.to_numpy() / C.MILEAGE_NORM) ** C.PRIOR_MILEAGE_OWN
    ratio = np.clip(own_driving * np.exp(sigma * z_prior - sigma ** 2 / 2), *C.PRIOR_MILEAGE_RANGE)
    reading = np.maximum(truth.norm_miles((added - sold) / 365.25) * ratio, delivery)
    veh["odo0"], veh["odo_at"], veh["odo_day"] = reading, reading.copy(), added
    # the loan or lease: its term, the amount (a loan from the car's value on the day it began, a lease from its price
    # new), the rate and (a lease) the residual value left owing at the end
    if loan_months is None:
        # (a loan's term: the mix's, cut to the longest lenders write on a car of its age that day)
        capped = np.minimum(_pick(C.LOAN_TERM_P, u_term), loan_term_cap((start - on_sale) / 365.25))
        months = np.where(leased, _pick(C.LEASE_TERM_P, u_term), np.where(financed, capped, 0))
    else:
        months = np.asarray(loan_months)
    at = np.where(financed, start, added)
    value = truth.car_value({c: veh[c].to_numpy() for c in truth.VALUE_COLUMNS}, slice(None), at, cal, history=True)
    new_then = (sold >= at) | leased
    z = np.clip(np.asarray(score_z, dtype=float), -2.0, 2.0)
    A, L = C.LOAN_APR, C.LOAN_TO_VALUE
    apr = np.clip(np.where(new_then, A["new"], A["used"]) * np.exp(A["score"] * z + A["sigma"] * z_apr), A["low"], A["high"])
    ltv = np.clip(L["median"] * np.exp(L["score"] * z + L["sigma"] * z_ltv), L["low"], L["high"])
    # no lender writes a loan this small: the car was paid for in cash
    cash = financed & ~leased & (np.round(value * ltv) < C.LOAN_MIN_AMOUNT)
    financed = financed & ~cash
    veh["ownership"] = np.where(cash, "Owned", own)
    cost = C.LEASE_COST[0] + (C.LEASE_COST[1] - C.LEASE_COST[0]) * u_cost
    residual = pd.Series(months).map(C.LEASE_RESIDUAL).fillna(0.0).to_numpy()
    veh["loan_start"] = np.where(financed, start, truth.NO_LOAN)
    veh["loan_months"] = np.where(financed, months, 0)
    veh["loan_apr"] = np.where(financed, np.round(apr, 4), 0.0)                  # as published: to a hundredth of a percent
    # (a lease from the car's price new, config.LEASE_COST; a loan from its value that day)
    msrp = veh.msrp.to_numpy()
    veh["loan_amount"] = np.where(financed, np.round(np.where(leased, msrp * cost, value * ltv)), 0.0)        # whole dollars
    veh["loan_balloon"] = np.where(leased, np.round(msrp * residual), 0.0)
    veh["loan_end"] = np.where(financed, truth.months_later(cal, np.where(financed, start, 0), np.where(financed, months, 0)),
                               truth.NO_LOAN)
    # how a lease ends, decided when it matures (simulate._lease_ends): the day the lessor's interest ends and how,
    # and the term and rate of a loan taken to buy the car
    veh["lease_until"], veh["lease_end"] = truth.NO_LOAN, truth.LEASE_RUNNING
    veh["buy_months"], veh["buy_apr"] = 0, 0.0
    # gap cover: offered with collision on a financed or leased car, taken more often on a lease, on a newer car and
    # by those who borrowed more against it
    G = C.P_GAP
    p_gap = np.where(leased, G["leased"], np.interp(cal.year_frac(added) - my, G["financed_age"], G["financed"])
                     * np.interp(ltv, G["ltv"], G["ltv_factor"]))
    veh["has_gap"] = financed & veh.has_coll.to_numpy().astype(bool) & (u_gap < p_gap)


def anniversary_day(cal, month, u, channel) -> np.ndarray:
    """The day of `month` a policy starts on, drawn over the month's real days: more often the 1st, and less
    often a weekend or a holiday, most of all through agents (config.DAY_WEIGHTS)."""
    d = np.arange(1, 32)
    w3 = np.array([C.DAY_WEIGHTS["effective"][c] for c in C.CHANNELS])[channel]
    month = np.asarray(month)
    w = day_weight(cal, cal.day_of(month[:, None], d[None, :]), w3[:, None, :]) \
        * np.where(d == 1, C.FIRST_OF_MONTH_WEIGHT, 1.0)[None, :] * (d[None, :] <= cal.days_in_month(month)[:, None])
    cum = np.cumsum(w, axis=1)
    return d[(np.asarray(u)[:, None] * cum[:, -1:] > cum).sum(axis=1).clip(0, 30)]


def policy_calendar(cal, is_init, first_month, tenure_terms, term_months, dom_u, channel):
    """Fix each policy's anniversary day and first term. Returns (first_month, tenure_terms, dom).

    The anniversary day is a day of the month the policy was originally written, drawn over that
    month's real days (anniversary_day), so policies written on the 29th to 31st exist and renew on the
    last day of shorter months (see Calendar.day_of)."""
    tm = term_months
    dom = anniversary_day(cal, first_month - tenure_terms * tm, dom_u, channel)
    # the in-force book's first term must still be in force on the start date; if it would end on or
    # before it, the policy enters with the next term instead (one more term of tenure, same inception)
    late = is_init & (cal.day_of(first_month + tm, dom) <= 0)
    first_month = first_month + late * tm
    tenure_terms = tenure_terms + late
    # new business must start inside the window: move a policy that would start after the valuation
    # date (or before the start) one month in, and redraw its day within that month
    for shift in (-1, 1):
        day = cal.day_of(first_month, dom)
        bad = ~is_init & ((day > cal.valuation_day) if shift < 0 else (day < 0))
        first_month = first_month + bad * shift
        dom = np.where(bad, anniversary_day(cal, first_month, dom_u, channel), dom)
    return first_month, tenure_terms, dom


def licence_age(u, age, transit) -> np.ndarray:
    """The age each driver was first licensed, for uniform draws u: from the share of people licensed by each age
    (config.LICENSED_BY_AGE, later where more commute by transit), given that the driver is licensed by their age
    now. Never before 16 or after `age`."""
    ages, share = np.array(list(C.LICENSED_BY_AGE)), np.array(list(C.LICENSED_BY_AGE.values()))
    age = np.asarray(age, dtype=float)
    power = 1 + C.LICENCE_TRANSIT * np.asarray(transit, dtype=float)
    by_now = np.interp(age, ages, share) ** power
    q = (np.asarray(u) * by_now) ** (1 / power)
    return np.clip(np.interp(q, share, ages), 16.0, np.maximum(age, 16.0))


def employed_share(age) -> np.ndarray:
    """The share of people in work at `age` (config.EMPLOYED_BY_AGE)."""
    return np.interp(age, list(C.EMPLOYED_BY_AGE), list(C.EMPLOYED_BY_AGE.values()))


def draw_commute(r: np.random.Generator, age, zrows: pd.DataFrame, in_city):
    """Employment and one-way commute miles by car, from each driver's age and home ZIP profile."""
    employed = r.random(len(age)) < employed_share(age)
    return employed, np.where(employed, commute_of_employed(r, zrows, in_city), 0)


def commute_of_employed(r: np.random.Generator, zrows: pd.DataFrame, in_city) -> np.ndarray:
    """One-way commute miles by car of people in work living in `zrows`: 0 for those who work from home or do not
    drive to work."""
    nd = len(zrows)
    wfh = zrows.pct_work_from_home.to_numpy()
    drives = (r.random(nd) < (zrows.pct_commute_drive.to_numpy() / (1 - wfh)).clip(0.05, 0.98)) & (r.random(nd) > wfh)
    miles = zrows.mean_commute_minutes.to_numpy() * np.where(in_city, 0.30, 0.48) * np.exp(r.normal(-0.1, 0.55, nd))
    return np.where(drives, np.clip(np.round(miles), 1, 65), 0)


def employment_changes(u, age, years, employed):
    """Who starts work and who stops in the `years` after `age`, for uniform draws u: at the rates that keep the share
    in work at each age on its profile as people age (employed_share). Someone not working starts while the share
    rises (first jobs), someone working stops while it falls (retirement). Returns (starts, stops)."""
    age, employed = np.asarray(age, dtype=float), np.asarray(employed, dtype=bool)
    p0, p1 = employed_share(age), employed_share(age + years)
    starts = ~employed & (np.asarray(u) < np.clip((p1 - p0) / np.maximum(1 - p0, 1e-9), 0, 1))
    stops = employed & (np.asarray(u) < np.clip((p0 - p1) / np.maximum(p0, 1e-9), 0, 1))
    return starts, stops


def draw_mileage(r: np.random.Generator, commute, driver_age, employed, extra, in_city):
    """True and reported annual mileage and use for vehicles with the given primary drivers."""
    nv = len(commute)
    commute = commute * ~extra
    true_miles = (C.NON_COMMUTE_MILES + commute * 2 * 230) * np.exp(r.normal(-0.06, 0.35, nv)) * np.where(in_city, 0.85, 1.0) \
        * np.interp(driver_age, [16, 25, 60, 70, 85], [0.8, 1.0, 1.0, 0.8, 0.5]) * np.where(extra, 0.45, 1.0)
    true_miles = np.clip(true_miles, 800, 38_000)
    reported = np.clip(np.round(true_miles * np.exp(r.normal(-0.10, 0.22, nv)) / 500) * 500, 1000, 30_000)
    business = employed & ~extra & (r.random(nv) < 0.05)
    return true_miles, reported, np.where(business, "Business", np.where(commute > 0, "Commute", "Pleasure"))


def draw_parking(r: np.random.Generator, density, homeowner) -> np.ndarray:
    """0 street, 1 driveway or lot, 2 garage (see config.PARKING)."""
    p_street = np.clip(0.06 + 0.55 * density / 15000, 0.04, 0.75) * np.where(homeowner, 0.55, 1.0)
    p_garage = np.where(homeowner, 0.60, 0.22) * (1 - p_street)
    u = r.random(len(density))
    return np.where(u < p_street, 0, np.where(u < p_street + p_garage, 2, 1))


def draw_addons(r: np.random.Generator, has_coll, has_comp):
    """Rental reimbursement (needs collision) with its option, and towing and labor (needs comprehensive)."""
    n = len(has_coll)
    return (np.asarray(has_coll) & (r.random(n) < C.P_RENTAL), r.choice(len(C.RENTAL_OPTIONS), n, p=C.RENTAL_OPTION_P),
            np.asarray(has_comp) & (r.random(n) < C.P_TOWING))


def draw_umpd(r: np.random.Generator, has_coll) -> np.ndarray:
    """Uninsured motorist property damage cover: some of the cars without collision buy it (config.UMPD)."""
    return ~np.asarray(has_coll, dtype=bool) & (r.random(len(has_coll)) < C.UMPD["takeup"])


def draw_deductibles(r: np.random.Generator, inc_rel, score_z):
    """Collision and comprehensive deductible options; wealthier, better-scored households choose higher ones."""
    tilt = np.clip(0.25 * np.log(inc_rel) + 0.15 * score_z, -0.6, 0.6)[:, None] * np.array([-1.5, -0.5, 0.6, 1.4])[None, :]
    coll = row_choice(np.array(C.COLL_DED_P)[None, :] * np.exp(tilt), r)
    return coll, np.minimum(row_choice(np.array(C.COMP_DED_P)[None, :] * np.exp(tilt), r), coll + 1)


def affordable_deductible(opt, value) -> np.ndarray:
    """Collision deductible options no more than config.MAX_DEDUCTIBLE_SHARE of each car's value: the option held,
    or the highest that qualifies (the lowest of all for the cheapest cars)."""
    most = np.searchsorted(C.COLL_DEDUCTIBLES, C.MAX_DEDUCTIBLE_SHARE * np.asarray(value, dtype=float), side="right") - 1
    return np.minimum(np.asarray(opt), np.maximum(most, 0))


def school_end_age(r: np.random.Generator, m: int) -> np.ndarray:
    """Age at which a good student leaves full-time school (end of high school or of college)."""
    college = r.random(m) < C.P_COLLEGE
    lo = np.where(college, C.SCHOOL_END_AGE["college"][0], C.SCHOOL_END_AGE["high_school"][0])
    hi = np.where(college, C.SCHOOL_END_AGE["college"][1], C.SCHOOL_END_AGE["high_school"][1])
    return lo + r.random(m) * (hi - lo)


def draw_lag(r: np.random.Generator, m: int, min_days: float, shape: float = 1.0, scale: float = None, mean: float = None) -> np.ndarray:
    """Whole-day reporting lags: min_days plus a gamma (or, given `mean`, exponential) delay."""
    extra = r.exponential(mean, m) if mean is not None else r.gamma(shape, scale, m)
    return (min_days + np.floor(extra)).astype(int)


def purchase_new(u, inc_rel, N: dict = None) -> np.ndarray:
    """Whether each car a household buys (a replacement, or a car added to its policy) is bought new, for uniform
    draws u: about a quarter are, more often in richer households (config.NEW_PURCHASE; or the chances N, as
    config.NEW_BUSINESS_NEW_CAR)."""
    N = C.NEW_PURCHASE if N is None else N
    logit = np.log(N["p"] / (1 - N["p"])) + N["income"] * np.log(np.clip(np.asarray(inc_rel, dtype=float), 0.25, 5))
    return np.asarray(u) < np.clip(1 / (1 + np.exp(-logit)), N["low"], N["high"])


def new_model_year(cal, day, u) -> np.ndarray:
    """The model year of a car bought new on `day`, for uniform draws u: the newest on sale (the next year's from
    October 1, on_sale_day), or, in the weeks after it went on sale, the outgoing year still in dealers' stock: the
    newest year's share rises from config.NEW_PURCHASE's `launch_share` on its on-sale day to all new sales
    `all_by_days` later. Not clipped to the catalog (draw_vehicles does that)."""
    N = C.NEW_PURCHASE
    day = np.asarray(day, dtype=np.int64)
    year = np.floor(cal.year_frac(day)).astype(int)
    newest = np.where(day >= on_sale_day(cal, year + 1), year + 1, year)
    since = day - on_sale_day(cal, newest)
    share = np.clip(N["launch_share"] + (1 - N["launch_share"]) * since / N["all_by_days"], 0.0, 1.0)
    return np.where(np.asarray(u) < share, newest, newest - 1)


def draw_vehicles(ref: Reference, r: np.random.Generator, pol_idx, year_frac, inc_rel, density, age_scale, age_shape,
                  bought_new=None, day=None, u_year=None) -> pd.DataFrame:
    """Pick a make, model and model year (a row of reference/vehicle_catalogue.csv) for each vehicle. Used for
    the starting fleet, added cars and replacements. The model year comes from the vehicle's age; the model is
    drawn among those sold that year, by popularity, tilted by income (luxury and electric models for richer
    households, economy models for poorer ones) and by density (pickups where it is less dense).
    A car bought during the simulation can be bought new (`bought_new`, with the purchase `day` and a uniform draw
    `u_year` each): its model year is the one sold new that day (new_model_year), up to the catalog's last; the age
    drawn for it is not used. The draws from `r` are the same whether a car is new or used."""
    mdl, s = ref.models, ref.vehicle_sampler
    nv = len(pol_idx)
    scale = age_scale * np.clip(inc_rel, 0.3, 4) ** -0.35
    vage = r.gamma(age_shape, scale)
    # Old cars are scrapped faster than the gamma's tail allows: a car past SCRAP_FROM years is kept with a chance
    # falling exponentially with its extra years, else drawn again (config.FLEET_AGE). And the ages are truncated
    # where the catalogue starts: a car drawn older than its first model year is drawn again, not set to that year.
    oldest = np.minimum(np.broadcast_to(year_frac, nv) + 0.4 - s.first_year, C.FLEET_AGE["cap"])
    kept = lambda a, u: u < np.exp(-np.maximum(a - C.FLEET_AGE["scrap_from"], 0) / C.FLEET_AGE["scrap_years"])
    redraw = (vage > oldest) | ~kept(vage, r.random(nv))
    while redraw.any():
        vage[redraw] = r.gamma(age_shape, scale[redraw])
        redraw[redraw] = (vage[redraw] > oldest[redraw]) | ~kept(vage[redraw], r.random(redraw.sum()))
    model_year = np.minimum(np.floor(year_frac - vage + 0.4), np.floor(year_frac)).astype(int)
    if bought_new is not None:
        model_year = np.where(bought_new, new_model_year(ref.cal, day, u_year), model_year)
    model_year = np.clip(model_year, s.first_year, s.last_year)
    yi = model_year - s.first_year
    segs = np.array(truth.SEGMENTS)
    ir = np.clip(inc_rel, 0.25, 5)[:, None]
    aff = np.where(segs == "luxury", ir ** 1.3, np.where(segs == "economy", ir ** -0.5, np.where(segs == "ev", ir ** 1.0, 1.0)))
    geo = np.where(segs == "truck", np.clip(np.asarray(density) / C.VEHICLE_DENSITY_REF, 0.1, 5)[:, None] ** -0.45, 1.0)
    seg = row_choice(s.seg_total[yi] * aff * geo, r)
    g = yi * len(segs) + seg
    target = s.group_offset[g] + r.random(nv) * s.group_total[g]
    pos = np.clip(np.searchsorted(s.cum, target, side="right"), s.group_start[g], s.group_end[g] - 1)
    mi_ = s.order[pos]
    veh = pd.DataFrame(dict(pol=pol_idx, model_idx=mi_, model_year=model_year))
    veh["msrp"] = mdl.msrp.to_numpy()[mi_].astype(float)
    veh["segment"] = mdl.segment.to_numpy()[mi_]
    veh["body_type"] = mdl.body_type.to_numpy()[mi_]
    veh["theft_factor"] = mdl.theft_factor.to_numpy()[mi_]
    make, model = mdl.make.to_numpy()[mi_], mdl.model.to_numpy()[mi_]
    cohort = np.isin(make, ["Kia", "Hyundai"]) & (mdl.fuel_type.to_numpy()[mi_] != "Electric") \
        & (model_year >= C.KIA_HYUNDAI_MODEL_YEARS[0]) & (model_year <= C.KIA_HYUNDAI_MODEL_YEARS[1])
    # equipment by model year (config.AEB_SHARE, IMMOBILISER_SHARE): luxury cars and EVs had both a couple of years
    # early, Teslas from the start; a 2011-21 Kia or Hyundai has an immobiliser as its series and model year had it
    # (config.KIA_HYUNDAI_IMMOBILISER), and the theft wave's cars are those built without one
    lux = np.isin(veh.segment, ["luxury", "ev"])
    tesla = make == "Tesla"
    share = lambda table, year: np.interp(year, list(table), list(table.values()))
    veh["adas"] = r.random(nv) < np.where(tesla & (model_year >= 2015), 1.0, share(C.AEB_SHARE, model_year + 2 * lux))
    p_kh = immobiliser_share(make, model, model_year)
    p = np.where(cohort, p_kh, np.where(tesla, 1.0, share(C.IMMOBILISER_SHARE, model_year + 3 * lux)))
    veh["anti_theft"] = r.random(nv) < p
    veh["kia_hyundai"] = cohort & ~veh.anti_theft.to_numpy()
    return veh


def immobiliser_status(make, model, model_year) -> np.ndarray:
    """Whether each 2011-21 Kia or Hyundai's series had a passive immobiliser that model year: "std", "opt" or "na"
    (config.KIA_HYUNDAI_IMMOBILISER; a model it does not list "opt")."""
    make, model, model_year = np.asarray(make), np.asarray(model), np.asarray(model_year)
    out = np.full(len(make), "opt", dtype=object)
    for (mk, md), spans in C.KIA_HYUNDAI_IMMOBILISER.items():
        m = (make == mk) & (model == md)
        for y0, y1, status in spans:
            out[m & (model_year >= y0) & (model_year <= y1)] = status
    return out


def immobiliser_share(make, model, model_year) -> np.ndarray:
    """The chance a 2011-21 Kia or Hyundai was built with an immobiliser: 1 where its series had one as standard, none
    where it was not available, config.KIA_HYUNDAI_OPTIONAL_SHARE where it was an option."""
    status = immobiliser_status(make, model, model_year)
    return np.select([status == "std", status == "na"], [1.0, 0.0], C.KIA_HYUNDAI_OPTIONAL_SHARE)


def lease_running_share(years_on_sale) -> np.ndarray:
    """The share of leases taken on new cars that are still running `years_on_sale` years after the cars' model year
    went on sale: a lease begins evenly over the time the model year is sold new (config.LEASE_NEW_WITHIN_YEARS, or
    the time so far) and runs its term (config.LEASE_TERM_P)."""
    x = np.maximum(np.asarray(years_on_sale, dtype=float), 1e-9)[..., None]
    sold_over = np.minimum(x, C.LEASE_NEW_WITHIN_YEARS)
    term = np.array(list(C.LEASE_TERM_P)) / 12
    still = np.clip((sold_over - np.maximum(x - term, 0.0)) / sold_over, 0.0, 1.0)     # began less than its term ago
    return (still * np.array(list(C.LEASE_TERM_P.values()))).sum(axis=-1)


def draw_ownership(r: np.random.Generator, vehicle_age, acquired: bool = False, new=None, u=None) -> np.ndarray:
    """How a car is held, by its age. Of the cars a household already has, a share are leased: the share of new cars
    leased (config.LEASE_SHARE_NEW) times the share of those leases still running at the car's age (a model year goes
    on sale about a quarter of a year before its calendar year: lease_running_share), so leases a few years into
    their term are among them. A car the household has just acquired is leased only if (nearly) new, or, when
    whether it was bought new is known (`new`, a car bought during the simulation: purchase_new), only if it was, by
    config.NEW_PURCHASE's `lease` share (its household not coming off a lease: simulate._purchases). One draw per car
    (or the uniform draws u, given)."""
    u = r.random(len(vehicle_age)) if u is None else np.asarray(u)
    p_fin = np.interp(vehicle_age, [0, 3, 6, 10, 15], [0.62, 0.55, 0.30, 0.08, 0.01])
    p_lease = C.LEASE_SHARE_NEW * lease_running_share(np.asarray(vehicle_age, dtype=float) + 0.25)
    if new is not None:
        p_lease = np.where(np.asarray(new, dtype=bool), C.NEW_PURCHASE["lease"], 0.0)
    elif acquired:
        p_lease = np.where(np.asarray(vehicle_age) <= 1.0, p_lease, 0.0)
    return np.where(u < p_lease, "Leased", np.where(u < p_lease + p_fin, "Financed", "Owned"))


def full_coverage_probability(vehicle_age, inc_rel, score_z, tier) -> np.ndarray:
    f = C.FULL_COVERAGE
    return 1 / (1 + np.exp(-(f["base"] + f["per_year"] * vehicle_age + f["income"] * np.log(inc_rel) + f["score"] * score_z
                             + f["non_standard"] * (tier == 2))))


def usage_table(veh_id, veh_pol, veh_primary, veh_extra, drv_id, drv_pol) -> tuple[pd.DataFrame, np.ndarray]:
    """Who drives which vehicle and how much, among the given (current) vehicles and drivers. The primary
    driver does 80% of the driving; the rest is shared by the other household drivers, with drivers who
    have no car of their own counted three times. Returns (usage, assigned flag for every driver id)."""
    v = pd.DataFrame(dict(veh=veh_id, pol=veh_pol, primary_drv=veh_primary))
    d = pd.DataFrame(dict(pol=drv_pol, drv=drv_id))
    usage = v.merge(d, on="pol").sort_values(["veh", "drv"], kind="stable").reset_index(drop=True)
    assigned = np.zeros(int(max(np.max(drv_id, initial=-1), np.max(veh_primary, initial=-1))) + 1, dtype=bool)
    assigned[veh_primary[~veh_extra]] = True
    is_primary = usage.drv.to_numpy() == usage.primary_drv.to_numpy()
    raw = np.where(is_primary, 0.0, np.where(assigned[usage.drv.to_numpy()], 1.0, 3.0))
    tot = np.bincount(usage.veh.to_numpy(), raw, int(veh_id.max()) + 1)[usage.veh.to_numpy()]
    usage["weight"] = np.where(is_primary, np.where(tot > 0, 0.80, 1.0), 0.20 * raw / np.where(tot > 0, tot, 1))
    return usage[["veh", "drv", "weight"]], assigned


def violations(drv: pd.DataFrame, t0: np.ndarray, t1: np.ndarray, r: np.random.Generator, cal) -> pd.DataFrame:
    """Moving violations for each driver between day t0 and day t1. A conviction posts to the driving record
    on a business day."""
    years = (t1 - t0).clip(0) / 365.25
    behaviour = drv.latent.to_numpy() ** C.VIOLATION_LATENT_EXPONENT * np.where(drv.male, 1.25, 0.80) \
        * np.interp(drv.age.to_numpy(), [16, 20, 30, 50, 70], [1.9, 1.8, 1.25, 0.85, 0.5])
    ids, out = drv.drv.to_numpy(), []
    for kind, rate, names, probs in [("minor", C.VIOLATION_RATE, C.MINOR_VIOLATIONS, C.MINOR_VIOLATION_P),
                                     ("major", C.MAJOR_VIOLATION_RATE, C.MAJOR_VIOLATIONS, C.MAJOR_VIOLATION_P)]:
        k = r.poisson(rate * behaviour ** (1.4 if kind == "major" else 1.0) * years)
        d = np.repeat(np.arange(len(drv)), k)
        day = (t0[d] + r.random(len(d)) * (t1[d] - t0[d])).astype(int)
        known = cal.spread_business(day + draw_lag(r, len(d), **C.MVR_POSTING_LAG), r.random(len(d)))     # on the driving record once the conviction posts
        out.append(pd.DataFrame(dict(drv=ids[d], day=day, kind=kind, description=r.choice(names, len(d), p=probs),
                                     known_day=known)))
    return pd.concat(out, ignore_index=True)


def prior_accidents(r: np.random.Generator, drv: pd.DataFrame, t0, t1, joined, crash_hazard, cal) -> pd.DataFrame:
    """At-fault accidents between days t0 and t1 for drivers joining on day `joined` (before this company's
    own claims are simulated), with the day each reaches a claims-history report."""
    hazard = truth.driver_multiplier(drv, joined - 550, cal) * crash_hazard
    years = (t1 - t0).clip(0) / 365.25
    lam = (C.BASE_RATE["AF_MV"] + C.BASE_RATE["AF_SV"]) * C.PRIOR_ACCIDENT_FACTOR * hazard * years * np.where(drv.assigned, 1.0, 0.35)
    d = np.repeat(np.arange(len(drv)), r.poisson(lam))
    day = (t0[d] + r.random(len(d)) * (t1[d] - t0[d])).astype(int)
    known = cal.spread_business(day + draw_lag(r, len(d), **C.PRIOR_CARRIER_REPORT_LAG), r.random(len(d)))
    return pd.DataFrame(dict(drv=drv.drv.to_numpy()[d], day=day, kind="accident", description="At-fault accident", known_day=known))


def _driver_records(cfg, ref, pol, drv, zt, r) -> pd.DataFrame:
    """Violation timelines for the whole period, and at-fault accidents in the three years before
    the first term in the data. For new business those were with a prior carrier; for the book
    already in force some happened while insured here, before the extract starts (tables.py labels them)."""
    cal = ref.cal
    nd = len(drv)
    p_ = drv.pol.to_numpy()
    first_day = pol.first_day.to_numpy()[p_]
    t0 = np.maximum(first_day - C.LOOKBACK_DAYS, drv.licensed_day.to_numpy())
    out = [violations(drv, t0, np.full(nd, cal.valuation_day), r, cal)]
    # accidents before the simulated claims begin (the company's own claims are added during the simulation, from
    # the start of the in-force book's current term when the warm-up reaches back to it: config.warm_up_days)
    t1 = np.where(pol.is_initial.to_numpy()[p_], np.maximum(first_day, -C.warm_up_days(cfg)), first_day)
    out.append(prior_accidents(r, drv, t0, t1, first_day, zt.true_crash_hazard.to_numpy()[pol.zi.to_numpy()[p_]], cal))
    inc = pd.concat(out, ignore_index=True)
    inc["pol"] = p_[inc.drv.to_numpy()]
    inc["conviction_day"] = conviction_days(stream(cfg.seed, "convictions"), cal, inc)
    return inc.sort_values(["drv", "day"], kind="stable").reset_index(drop=True)


NO_CONVICTION = -10 ** 9


def conviction_days(R: np.random.Generator, cal, inc: pd.DataFrame) -> np.ndarray:
    """The court date of each violation: a few days to two weeks before the conviction posts to the driving record
    (known_day), on a day the courts sit, after the offense; NO_CONVICTION for an accident. Drawn once, here: the
    driving record (tables) and the underwriting review (simulate.underwriting_grounds, whose statutory grounds run
    from the conviction) use the same date."""
    day, known = inc.day.to_numpy(), inc.known_day.to_numpy()
    conv = np.minimum(np.maximum(known - R.integers(3, 15, len(inc)), day + 1), known)
    conv = cal.business_between(conv, day + 1, known, R.random(len(inc)))
    return np.where(inc.kind.isin(["minor", "major"]).to_numpy(), conv, NO_CONVICTION)
