"""Turn the simulation results into the published tables and the answer key."""
from __future__ import annotations

import json
import zlib
from pathlib import Path

import numpy as np
import pandas as pd

from . import config as C
from . import billing, claim_files, identifiers, names, payments, population, rating, refdata, telematics, truth
from .claims import NO_DAY
from .refdata import stream
from .simulate import DRIVER_REMOVAL_REASONS, END_ENDORSED, END_GONE, REMOVAL_REASONS

POLICY_BASE = 1_000_000
VIN_CHARS = "ABCDEFGHJKLMNPRSTUVWXYZ0123456789"           # characters allowed in a VIN (no I, O or Q)
VIN_YEAR = "ABCDEFGHJKLMNPRSTVWXY123456789"                 # model-year codes (position 10), 1980 = A, cycling every 30
DIGITS, LETTERS = VIN_CHARS[-10:], VIN_CHARS[:-10]
SR22_VIOLATIONS = ["DUI", "Driving while suspended", "Leaving the scene"]   # convictions that require an SR-22 filing
SR22_YEARS = 3
YN = np.array(["N", "Y"])


def _limit(pair) -> str:
    return f"{pair[0] // 1000}/{pair[1] // 1000}"


def build(cfg: C.Config, ref, pop, res, dev) -> tuple[dict, dict]:
    """Returns (tables, answer_key): two dicts of DataFrames keyed by file name (without .csv)."""
    cal, z, mdl = ref.cal, ref.zips, ref.models
    pol, veh = pop.pol, pop.veh
    # the drivers listed on each policy: its rated drivers, then any household member excluded from it
    drv, incidents, excluded = with_excluded(pop)
    terms, rows = res.terms, res.rows
    claims, feats, pays = dev["claims"], dev["features"], dev["payments"]
    # a crash with an excluded member at the wheel names them (truth.simulate carries them apart from the drivers)
    denied = claims.excl.to_numpy() >= 0 if "excl" in claims else np.zeros(len(claims), dtype=bool)
    if denied.any():
        claims = claims.assign(drv=np.where(denied, len(pop.drv) + claims.excl.to_numpy(), claims.drv.to_numpy()))
    opt_date = lambda day: np.where(np.asarray(day) >= 0, D(np.clip(np.asarray(day), 0, None)), "")
    # a claim's dates can fall before the start (a claim open when the extract begins); NO_DAY means none
    claim_date = lambda day: _any_date(np.asarray(day, dtype=np.int64), D, NO_DAY)
    V = cal.valuation_day
    D = lambda day: pd.Series(cal.date(np.asarray(day))).dt.strftime("%Y-%m-%d").to_numpy()
    polno = lambda p: POLICY_BASE + np.asarray(p) + 1
    T, K = {}, {}
    # a total loss is the company's finding once it has valued the car (or closed the feature, valued or not)
    appraised = lambda fr: (np.minimum(fr.value_day.to_numpy(), fr.close_day.to_numpy()) <= V if "value_day" in fr
                            else np.ones(len(fr), dtype=bool))

    # ---- geography ---------------------------------------------------------------------
    terr_l, terr_c = res.plan.terr_liab, res.plan.terr_comp
    T["location"] = pd.DataFrame({
        "location_id": z.location_id, "zip_code": z.zip, "city": z.city, "state": "IL",
        "county": z.county + " County", "region": z.region, "latitude": z.lat.round(4), "longitude": z.lon.round(4),
        "population": z.population, "median_household_income": z.median_household_income.astype(int),
        "population_density_per_sq_mile": z.population_density_sqmi.round(0).astype(int),
        "liability_territory": np.array(rating.LEVELS["territory"])[terr_l],
        "comprehensive_territory": np.array(rating.LEVELS["territory"])[terr_c]})
    share = lambda cols: (z[[f"age_share_{c}" for c in cols]].sum(axis=1) * 100).round(1)
    T["zip_demographics"] = pd.DataFrame({
        "zip_code": z.zip, "population": z.population,
        "pct_age_16_24": share(["16_17", "18_20", "21_24"]),
        "pct_age_25_39": share(["25_29", "30_34", "35_39"]),
        "pct_age_40_64": share(["40_44", "45_49", "50_54", "55_59", "60_64"]),
        "pct_age_65_plus": share(["65_69", "70_74", "75_79", "80_84", "85_plus"]),
        "pct_white_non_hispanic": (z.pct_white_nh * 100).round(1),
        "pct_black_non_hispanic": (z.pct_black_nh * 100).round(1),
        "pct_hispanic": (z.pct_hispanic * 100).round(1),
        "pct_asian_non_hispanic": (z.pct_asian_nh * 100).round(1),
        "households": z.households, "pct_households_owner_occupied": (z.pct_owner_occupied * 100).round(1),
        "pct_households_with_vehicle": (z.households_with_vehicle / z.households * 100).round(1),
        "pct_workers_commute_by_car": (z.pct_commute_drive * 100).round(1),
        "pct_workers_commute_by_transit": (z.pct_commute_transit * 100).round(1),
        "pct_workers_from_home": (z.pct_work_from_home * 100).round(1),
        "mean_commute_minutes": z.mean_commute_minutes.round(1)})

    ag = pop.agencies
    az = z.iloc[ag.zi.clip(0)]
    # an agency was appointed by the day it wrote its first policy here (a policy in the opening book may predate the
    # appointment drawn for its agency)
    inception = cal.day_of(pol.first_month - pol.tenure_terms * pol.term_months, pol.dom)
    first = pd.Series(inception).groupby(pol.agency_id.to_numpy()).min().reindex(ag.agency_id).to_numpy()
    appointed = -ag.appointed_days_before_start.to_numpy()
    appointed = np.where(np.isnan(first), appointed, np.minimum(appointed, cal.prev_business(np.nan_to_num(first).astype(np.int64))))
    T["agency"] = pd.DataFrame({
        "agency_id": ag.agency_id, "agency_name": ag.name, "channel": ag.channel,
        "city": np.where(ag.zi >= 0, az.city.to_numpy(), "Chicago"), "state": "IL",
        "zip_code": np.where(ag.zi >= 0, az.zip.to_numpy(), "60606"),
        "appointment_date": D(appointed),
        "termination_date": _any_date(ag.terminated_day.to_numpy(), D, population.NO_TERMINATION) if "terminated_day" in ag else "",
        "new_business_commission_pct": (ag.commission_new * 100).round(1),
        "renewal_commission_pct": (ag.commission_renewal * 100).round(1)})
    # policy_producer is the producer servicing each policy now (or when it ended); serviced has who did, and from when
    producers, policy_producer, serviced = _producers(cfg, ref, ag, appointed, pol, inception, terms)
    T["producer"] = pd.DataFrame({
        "producer_id": producers.producer + 1, "agency_id": producers.agency_id, "first_name": producers.first_name,
        "last_name": producers.last_name, "start_date": D(producers.start.to_numpy()),
        "end_date": _any_date(producers.end.to_numpy(), D, NEVER)})
    T["policy_producer_history"] = pd.DataFrame({
        "policy_producer_history_id": np.arange(1, len(serviced) + 1), "policy_id": polno(serviced.pol),
        "producer_id": serviced.producer.to_numpy() + 1, "from_date": D(serviced.day.to_numpy()),
        "to_date": _any_date(serviced.until.to_numpy(), D, NEVER), "reason": serviced.reason})
    T["underwriting_company"] = pd.DataFrame(C.COMPANIES, columns=["company_id", "company_name",
                                                                "tier", "city"]).assign(**{"state": "IL"})
    T["claim_office"] = pd.DataFrame(C.BRANCHES, columns=["claim_office_id", "office_name", "city"])
    clock = lambda h: f"{int(min(h * 60, 1439)) // 60:02d}:{int(min(h * 60, 1439)) % 60:02d}"
    T["catastrophe"] = pd.DataFrame(
        [(e[0], e[1], clock(C.CAT_HOURS[e[0]][0]), clock(C.CAT_HOURS[e[0]][1]), e[2], C.PERIL_DESCRIPTION[e[3]])
         for e in C.CAT_EVENTS if cfg.start <= e[1] <= cfg.valuation],
        columns=["catastrophe_id", "event_date", "start_time", "end_time", "description", "peril"]
    ).assign(note="NOAA Storm Events; losses simulated")
    out = [(d, round(chg * 100, 1)) for d, chg in C.RATE_CHANGES if cfg.start <= d <= cfg.valuation]
    T["rate_change"] = pd.DataFrame(out, columns=["effective_date", "rate_change_pct"])

    # ---- policies and terms ---------------------------------------------------------------
    # Premium accounting. Each risk row's premium is a full-term rate; a vehicle added or removed
    # mid-term is an endorsement charged or returned pro rata, and a cancellation returns the rest.
    # For every term: written + endorsement + return = earned before the extract + earned in it
    # (+ unearned, while the term is still running at the valuation date).
    prem_cols = [f"prem_{c}" for c in C.COVERAGES]
    rows = rows.assign(total_premium=rows[prem_cols].sum(axis=1))
    tp = rows.total_premium
    rows["earned_premium"] = (tp * rows.earned_share).round(2)
    rows = rows.assign(written=tp * rows.at_start, net_written=tp * rows.written_share, returned=tp * rows.return_share,
                       before=tp * rows.before_share)
    tg = rows.groupby("term").agg(written=("written", "sum"), net_written=("net_written", "sum"), returned=("returned", "sum"),
                                  earned=("earned_premium", "sum"), before=("before", "sum"), vehicles=("at_start", "sum"))
    terms = terms.join(tg, on="term")
    terms[list(tg.columns)] = terms[list(tg.columns)].fillna(0)
    # a renewal issued before a write-off was reported was written with the lost car (simulate._issued_before_known):
    # its written premium is the premium as issued, and the re-rating back to its start an endorsement (_transactions)
    terms["written_rows"] = terms.written
    if "issued" in terms:
        issued = terms.issued.notna().to_numpy()
        terms.loc[issued, "written"] = terms.issued[issued]
        # a renewal voided once the company learned the policy had ended before it (simulate.Term.voided): cancelled from
        # its first day, which returns all it wrote
        voided = issued & terms.voided.fillna(False).to_numpy().astype(bool) if "voided" in terms else np.zeros(len(terms), dtype=bool)
        terms.loc[voided, "returned"] = terms.issued[voided]
    # A household that stops paying is cancelled for non-payment a few weeks after the instalment it does not pay
    # (simulate._missed_installment chooses it when the term begins). If nothing was left on that instalment (a
    # car written off and not yet replaced, say), no bill was sent and there was nothing to miss: the household,
    # which was leaving, is recorded as cancelling at its own request on the same day.
    quiet = terms.term.isin(billing.without_a_bill_to_miss(cal, pol, terms, _transactions(cfg, cal, pol, ag, terms, rows, veh, D, polno)[1]))
    terms.loc[quiet, "cancel_reason"] = np.where(terms.cancel_day[quiet] >= 0, "Insured Request", terms.cancel_reason[quiet])
    terms.loc[quiet, "missed_installment"] = -1
    if "lapse_day" in terms:              # (and with no bill missed there was no cancellation to reinstate)
        terms.loc[quiet, ["lapse_day", "reinstate_day"]] = -1
    cancelled = terms.cancel_day >= 0
    T["policy_term"] = pd.DataFrame({
        "policy_term_id": terms.term + 1, "policy_id": polno(terms.pol), "term_number": terms.term_no,
        "business_type": np.where(terms.new_business, "New", "Renewal"),
        "company_id": terms.tier + 1, "payment_plan": np.array(C.PAY_PLANS)[terms.pay_plan],
        "insurance_score": terms.score.astype("Int64"),
        "effective_date": D(terms.s), "expiration_date": D(terms.e), "offer_date": D(terms.offer_day),
        "rating_date": D(terms.rate_day),
        "cancel_date": np.where(cancelled, D(terms.cancel_day.clip(0)), ""), "cancel_reason": terms.cancel_reason,
        "nonrenewal_reason": terms.nonrenewal_reason, "written_premium": terms.written.round(2)})
    # (What the tables can rebuild is not repeated in them: a term's endorsements, returns and earned premium are in
    # premium_transaction and exposure, a claim's paid and reserved amounts in its payments and reserve changes.)

    last = terms.sort_values(["pol", "s"], kind="stable").groupby("pol").tail(1).set_index("pol").reindex(pol["pol"])
    status = np.where(last.cancel_day >= 0, "Canceled", np.where(last.nonrenewal_reason != "", "Non-Renewed", "In Force"))
    ni_drv = pol.ni_drv.to_numpy()
    # nothing after the valuation date is known: a car written off whose claim is not yet reported is still on the policy
    known_v = veh.removal_known.to_numpy() if "removal_known" in veh else veh.removed_day.to_numpy()
    removed_v = np.where((veh.removed_day.to_numpy() > V) | (known_v > V), -1, veh.removed_day.to_numpy())
    removed_d = np.where(drv.removed_day.to_numpy() > V, -1, drv.removed_day.to_numpy())
    # the last day each driver was insured here: their removal, or the end of the policy's cover (a cancellation or a
    # non-renewal), or the valuation date. The insurer orders driving records and files SR-22s only until then
    pol_end = np.where(last.cancel_day.to_numpy() >= 0, last.cancel_day.to_numpy(),
                       np.where(last.nonrenewal_reason.to_numpy() != "", last.e.to_numpy(), V)).clip(None, V)
    drv_end = np.where(removed_d >= 0, np.minimum(removed_d, pol_end[drv.pol.to_numpy()]), pol_end[drv.pol.to_numpy()])
    # the account at the latest status (the columns without `_now` are the policy as first written: the quote's)
    now = lambda c: pol[c + "_now"] if c + "_now" in pol else pol[c]
    # (the score of its last term, as the company: a score ordered for a renewal that was not taken, or that has not yet
    # taken effect, was never rated on)
    score = pd.Series(last.score.to_numpy(), index=pol.index) if "score" in last else now("insurance_score")
    T["policy"] = pd.DataFrame({
        "policy_id": polno(pol["pol"]), "location_id": z.location_id.to_numpy()[pol.zi],
        "mailing_zip_code": _mailing_zip(cfg, z, pol.zi.to_numpy()),
        "agency_id": pol.agency_id, "producer_id": pd.array(np.where(policy_producer >= 0, policy_producer + 1, pd.NA), dtype="Int64"),
        # (the company of its last term: a move to another company decided for a renewal that was not taken never happened)
        "company_id": (last.tier.to_numpy() if "tier" in last else now("tier")) + 1,
        "distribution_channel": np.array(C.CHANNELS)[pol.channel],
        "original_inception_date": pd.Series(cal.start + inception.astype("timedelta64[D]")).dt.strftime("%Y-%m-%d").to_numpy(),
        "term_months": pol.term_months, "policy_status": status, "named_insured_driver_id": ni_drv + 1,
        "homeowner": YN[pol.homeowner.astype(int)], "multi_policy": YN[now("multi_policy").astype(int)],
        "prior_insurance": YN[pol.prior_insurance.astype(int)],
        "insurance_score": score.astype("Int64"), "payment_plan": np.array(C.PAY_PLANS)[now("pay_plan")]})

    # ---- drivers ------------------------------------------------------------------------------
    inc = incidents
    inc_excluded = excluded[inc.drv.to_numpy()]
    # as the rest of the driver record: the status on the last day the driver was insured here (by the valuation date)
    good_student = truth.good_student(drv.good_grades, drv.school_end_day, drv.dob_day, np.maximum(drv_end, drv.added_day), cal)
    T["driver"] = pd.DataFrame({
        "driver_id": drv.drv + 1, "policy_id": polno(drv.pol),
        "driver_role": np.array(["Named Insured", "Spouse", "Other Adult", "Child"])[drv.role],
        "driver_status": np.where(excluded, "Excluded", "Rated"),
        "first_name": drv.first_name, "last_name": drv.last_name, "date_of_birth": D(drv.dob_day),
        "gender": np.where(drv.male, "M", "F"), "marital_status": drv.marital, "date_first_licensed": D(drv.licensed_day),
        "added_date": D(drv.added_day), "removed_date": np.where(removed_d >= 0, D(removed_d.clip(0)), ""),
        "removal_reason": np.where(removed_d >= 0, np.array(DRIVER_REMOVAL_REASONS)[drv.removal_reason], ""),
        "good_student": YN[good_student.astype(int)], "miles_to_work": drv.commute_miles.astype(int),
        # (no SR-22 is filed for an excluded driver: the policy does not insure them)
        **_sr22(cfg, cal, inc[~inc_excluded], drv, drv_end, D)})

    # Each incident carries the day the insurer learned of it: a violation when the conviction posts to the
    # driving record, an earlier accident when it appears on a claims-history report, and the company's own
    # claim when its payments make it chargeable. Rating uses an incident only from that day on.
    own = claims[claims.chargeable & (claims.drv >= 0)]
    early = dev["settled_before"]                  # company claims settled and closed before the extract (warm-up)
    acc = (inc.kind == "accident").to_numpy()
    # An accident in a driver's history was a claim with this company only if it happened while the driver was on
    # this policy and before the extract starts (later ones are simulated claims). Earlier ones, and the
    # histories adults bring when they join a policy mid-term, came from a previous insurer.
    inc_day = inc.day.to_numpy()
    # (an excluded driver's accidents were never this company's claims: they come from other carriers' reports)
    with_us = (acc & (inc_day >= inception[inc.pol.to_numpy()]) & (inc_day < 0)
               & (inc_day >= drv.added_day.to_numpy()[inc.drv.to_numpy()]) & ~inc_excluded)
    records = pd.concat([
        pd.DataFrame({"drv": inc.drv, "day": inc.day, "known": inc.known_day, "conv": inc.conviction_day,
                      "incident_type": inc.kind.map({"minor": "Minor Violation", "major": "Major Violation", "accident": "At-Fault Accident"}),
                      "description": np.where(with_us, "At-fault accident (company claim before the extract)",
                                              np.where(acc, "At-fault accident (prior carrier)", inc.description)),
                      "source": np.where(with_us, "Company Claim (Before Extract)", np.where(acc, "Prior Carrier Report", "Motor Vehicle Record")),
                      "claim_id": pd.array([pd.NA] * len(inc), dtype="Int64")}),
        pd.DataFrame({"drv": own.drv, "day": own.day, "known": own.chargeable_day, "incident_type": "At-Fault Accident",
                      "description": "At-fault accident (company claim)", "source": "Company Claim",
                      "claim_id": own.claim_id.astype("Int64")}),
        pd.DataFrame({"drv": early.drv, "day": early.day, "known": early.chargeable_day, "incident_type": "At-Fault Accident",
                      "description": "At-fault accident (company claim before the extract)", "source": "Company Claim (Before Extract)",
                      "claim_id": pd.array([pd.NA] * len(early), dtype="Int64")})], ignore_index=True)
    records = records[(records.day <= V) & (records.known <= V)]
    # a violation, or a loss with a previous insurer, reaches the insurer only through a report it orders (a driving
    # record, a prior-carrier claims report) while the driver is insured here
    ordered = records.source.isin(["Motor Vehicle Record", "Prior Carrier Report"]).to_numpy()
    records = records[~ordered | (records.known.to_numpy() <= drv_end[records.drv.to_numpy()])]
    records = records.sort_values(["day", "drv"], kind="stable").reset_index(drop=True)
    T["driver_incident"] = pd.DataFrame({
        "incident_id": np.arange(1, len(records) + 1), "driver_id": records.drv + 1, "incident_date": D(records.day),
        "known_date": D(records.known), "conviction_date": _conviction_dates(records, D),
        "incident_type": records["incident_type"], "description": records.description,
        "source": records.source, "claim_id": records["claim_id"]})

    # ---- vehicles -----------------------------------------------------------------------------
    codes = _vehicle_codes(mdl)
    T["vehicle_model_year"] = pd.DataFrame({
        "vehicle_model_year_id": mdl.vehicle_id, "make": mdl.make, "model": mdl.model, "model_year": mdl.model_year,
        "body_type": mdl.body_type, "vehicle_class": mdl.vehicle_class,
        "segment": mdl.segment.str.title().replace({"Ev": "Electric"}), "fuel_type": mdl.fuel_type, "drive_type": mdl.drive,
        "engine_cylinders": mdl.cylinders.astype("Int64"), "engine_displacement_l": mdl.displacement,
        "msrp": mdl.msrp, **codes})
    vid = mdl.vehicle_id.to_numpy()[veh.model_idx]
    # A removal is recorded as a total loss only once the company has found the car one: valued it (claims:
    # VALUATION_BUSINESS_DAYS after the feature opens) or closed the feature. Until then the extract shows what the
    # insurer knows: the customer took a destroyed or stolen car off the policy.
    reason_v = np.where(removed_v >= 0, veh.removal_reason.to_numpy(), 0)
    claimed = np.zeros(len(veh), dtype=bool)
    tl = feats[feats.total.to_numpy().astype(bool) & ~feats.retained.to_numpy().astype(bool) & appraised(feats)]
    claimed[claims.set_index("claim_id").veh.reindex(tl.claim_id).to_numpy()] = True
    reason_v = np.where((reason_v == REMOVAL_REASONS.index("Total Loss")) & ~claimed,
                        REMOVAL_REASONS.index("Destroyed or Stolen"), reason_v)
    # what a car's main driver, use, mileage and parking were as of the valuation date (or its removal): its last exposure row
    # starting by then (a move or a new driver re-rates the car on a new row); the arrays hold the simulation's last
    last_row = rows[rows.s.to_numpy() <= V].sort_values(["veh", "s"], kind="stable").groupby("veh").tail(1).set_index("veh")
    has_row = np.isin(veh.veh.to_numpy(), last_row.index)
    as_of = lambda col, latest: np.where(has_row, last_row[col].reindex(veh.veh.to_numpy()).where(has_row, latest[0] if len(latest) else 0)
                                         .to_numpy(), latest).astype(latest.dtype)
    veh = veh.assign(primary_drv=as_of("drv", veh.primary_drv.to_numpy()),
                     use=as_of("use", veh.use.to_numpy()), reported_miles=as_of("reported_miles", veh.reported_miles.to_numpy()),
                     parking=as_of("parking", veh.parking.to_numpy()), true_miles=as_of("true_miles", veh.true_miles.to_numpy()))
    # the lienholder the policy records as loss payee: the car's lender or lessor while it has a loan or lease (the
    # latest status, as the ownership beside it: cleared once the loan is paid off). A total loss pays it (payments.details)
    vend = payments.vendors(cfg, ref)
    lender = payments.lenders(cfg, vend, len(veh))
    financed = (veh.ownership.to_numpy() != "Owned")
    T["insured_vehicle"] = pd.DataFrame({
        "insured_vehicle_id": veh.veh + 1, "policy_id": polno(veh.pol), "vehicle_model_year_id": vid,
        "primary_driver_id": veh.primary_drv + 1, "ownership": veh.ownership,
        "lienholder_vendor_id": pd.array(np.where(financed, lender + 1, pd.NA), dtype="Int64"),
        "added_date": D(veh.added_day), "removed_date": np.where(removed_v >= 0, D(removed_v.clip(0)), ""),
        "primary_use": veh.use, "annual_mileage": veh.reported_miles.astype(int),
        "odometer_at_inception": _odometer_reading(cfg, veh.odo0.to_numpy()),
        "parking": np.array(C.PARKING)[veh.parking], "anti_theft_device": YN[veh.anti_theft.astype(int)],
        "automatic_emergency_braking": YN[veh.adas.astype(int)],
        "collision_coverage": YN[veh.has_coll.astype(int)],
        "collision_deductible": np.where(veh.has_coll, np.array(C.COLL_DEDUCTIBLES)[veh.coll_ded_opt], 0),
        "comprehensive_coverage": YN[veh.has_comp.astype(int)],
        "comprehensive_deductible": np.where(veh.has_comp, np.array(C.COMP_DEDUCTIBLES)[veh.comp_ded_opt], 0),
        "full_glass_coverage": YN[veh.full_glass.astype(int)],
        "rental_reimbursement": np.where(veh.has_rent, [f"{d}/{m}" for d, m in np.array(C.RENTAL_OPTIONS)[veh.rent_opt]], ""),
        "towing_and_labor": YN[veh.has_tow.astype(int)],
        "umpd_coverage": YN[(veh.has_umpd.to_numpy().astype(bool) & ~veh.has_coll.to_numpy().astype(bool)).astype(int)],
        "gap_coverage": YN[veh.has_gap.to_numpy().astype(int)],
        "vin_prefix": codes["vin_pattern"].to_numpy()[veh.model_idx],
        "license_plate": identifiers.license_plates(cfg, cal, veh.bought_day.to_numpy()),
        "removal_reason": np.array(REMOVAL_REASONS)[reason_v],
        "replaces_insured_vehicle_id": pd.Series(veh.replaces + 1).where(veh.replaces >= 0).astype("Int64")})

    # One row per vehicle per endorsement period: a mid-term change ends the policy's rows and re-rates it.
    rv = rows.veh.to_numpy()
    tcan = terms.set_index("term").cancel_day.reindex(rows.term).to_numpy()
    cover_end = np.where(tcan >= 0, np.minimum(rows.sched, tcan), rows.sched)
    # endorsement 0 is the term as written; a term that starts with no car (a replacement still to come) has none
    late = rows.groupby("term").s.transform("min").to_numpy() > terms.set_index("term").s.reindex(rows.term).to_numpy()
    endorsement = rows.groupby("term").s.rank(method="dense").astype(int) - 1 + late
    T["exposure"] = pd.DataFrame({
        "exposure_id": rows.row + 1, "policy_term_id": rows.term + 1, "policy_id": polno(rows.pol),
        "endorsement_number": endorsement, "change_reason": rows.reason,
        "insured_vehicle_id": rv + 1,
        "driver_id": rows.drv + 1, "location_id": z.location_id.to_numpy()[rows.zi], "rating_date": D(rows.rated_on),
        "rated_driver_age": np.floor(rows.driver_age).astype(int),
        "rated_driver_class": np.array(rating.CLASS_LEVELS)[rows.class_code],
        "rated_violation_points": rows.violation_points, "rated_at_fault_accidents": rows.at_fault_accidents,
        "rated_good_student": YN[rows.good_student.astype(int)], "rated_married": YN[rows.married.astype(int)],
        "rated_homeowner": YN[rows.homeowner.astype(int)],
        "rated_annual_mileage": rows.reported_miles.astype(int), "rated_primary_use": rows.use, "inexperienced_operator": YN[rows.inexperienced.astype(int)],
        "occasional_youthful_operator": YN[rows.occasional_youthful.astype(int)],
        "multi_car_discount": YN[rows.multi_car.astype(int)], "multi_policy_discount": YN[rows.multi_policy.astype(int)],
        "paid_in_full_discount": YN[rows.paid_in_full.astype(int)],
        "bi_limit": [_limit(C.BI_LIMITS[i]) for i in rows.bi_opt], "pd_limit": np.array(C.PD_LIMITS)[rows.bi_opt],
        "um_limit": [_limit(C.BI_LIMITS[i]) for i in rows.um_opt], "med_pay_limit": np.array(C.MED_LIMITS)[rows.med_opt],
        "collision_deductible": rows.coll_ded, "comprehensive_deductible": rows.comp_ded,
        "full_glass_coverage": YN[rows.full_glass.to_numpy().astype(int)],
        "rental_reimbursement": np.where(rows.rent_opt >= 0, np.array([f"{d}/{m}" for d, m in C.RENTAL_OPTIONS])[rows.rent_opt.clip(0)], ""),
        "towing_and_labor": YN[rows.has_tow.to_numpy().astype(int)],
        "umpd_coverage": YN[rows.has_umpd.to_numpy().astype(int)],
        "gap_coverage": YN[rows.has_gap.to_numpy().astype(int)],
        "telematics_enrolled": YN[rows.tele_on.to_numpy().astype(int)],
        "telematics_discount_pct": np.round(rows.tele_disc.to_numpy() * 100).astype(int),
        "tenure_years": rows.tenure_years.round(1), "vehicle_value": rows.acv.round(-1).astype(int),
        "bi_premium": rows.prem_BI, "pd_premium": rows.prem_PD, "um_premium": rows.prem_UM,
        "med_pay_premium": rows.prem_MED, "collision_premium": rows.prem_COLL, "comprehensive_premium": rows.prem_COMP,
        "rental_premium": rows.prem_RENT, "towing_premium": rows.prem_TOW, "umpd_premium": rows.prem_UMPD,
        "gap_premium": rows.prem_GAP,
        "total_premium": rows.total_premium.round(2), "coverage_start_date": D(rows.s), "coverage_end_date": D(cover_end)})

    # ---- claims ---------------------------------------------------------------------------------
    f = feats
    f = f.assign(incurred=f.paid_loss + f.case_reserve, recovery=f.salvage_rec + f.subro_rec)
    f["net_incurred"] = f.incurred - f.recovery
    # the policy's own listed driver a medical payments or uninsured motorist feature is for (truth.simulate)
    injured = (f["injured"].fillna(-1) if "injured" in f else pd.Series(-1, index=f.index)).to_numpy().astype(np.int64)
    # coverage and cause-of-loss codes, as the claims system keeps them; their names are in lookup tables
    T["coverage"] = pd.DataFrame({"coverage_code": list(C.COVERAGE_NAMES), "coverage_name": list(C.COVERAGE_NAMES.values())})
    T["cause_of_loss"] = pd.DataFrame({"cause_of_loss": list(C.PERIL_DESCRIPTION), "description": list(C.PERIL_DESCRIPTION.values())})
    # A feature's paid, recovered and reserved amounts are its claim_payment and claim_reserve_transaction rows, as in
    # the claims system: an analyst totals them as of any date (a loss run), so the totals are not stored here
    T["claim_feature"] = pd.DataFrame({
        "claim_feature_id": f.feature_id, "claim_id": f.claim_id, "coverage_code": f.cvg,
        "um_uim_type": f.um_type, "claimant_number": f.claimant,
        "injured_driver_id": pd.array(np.where(injured >= 0, injured + 1, pd.NA), dtype="Int64"),
        "feature_status": np.where(f.closed, "Closed", np.where(f.reopened, "Reopened", "Open")), "open_date": D(f.open_day),
        "close_date": np.where(f.closed, D(f.status_close_day.clip(upper=V)), ""),
        "reopen_date": np.where(f.reopened, claim_date(f.reopen_day), ""),
        # (known once the at-fault driver's insurer has tendered its limits, on the accident's tender day: claims.tender_days)
        "other_insurer_payment": pd.Series(f.offset.to_numpy()).where((f.um_type.to_numpy() == "Underinsured")
                                                                      & (f.tender_day.to_numpy() <= V)).round(2).to_numpy(),
        "other_insurer_payment_date": np.where((f.um_type.to_numpy() == "Underinsured") & (f.tender_day.to_numpy() <= V),
                                               claim_date(np.minimum(f.tender_day.to_numpy(), V)), ""),
        "injury_type": f.injury_type, "attorney_date": np.where(f.attorney, claim_date(f.attorney_day), ""),
        "suit_date": np.where(f.litigated, claim_date(f.suit_day), ""),
        # (whether the owner keeps the wreck is settled with its value: N until the car has been valued)
        "total_loss": YN[f.total.astype(int)],
        # the day the company found the car a total loss, valuing it (claims: value_day); blank until then
        "total_loss_date": np.where(f.total.astype(bool).to_numpy() & (f.value_day.to_numpy() <= V),
                                    claim_date(np.minimum(f.value_day.to_numpy(), V)), ""),
        "owner_retained_salvage": YN[(f.retained.astype(bool).to_numpy() & appraised(f)).astype(int)]})
    cg = f.groupby("claim_id").agg(paid=("paid_loss", "sum"), reserve=("case_reserve", "sum"), recovery=("recovery", "sum"),
                                   net=("net_incurred", "sum"), expense=("paid_expense", "sum"), n=("fid", "size"),
                                   exp_reserve=("expense_reserve", "sum"),
                                   open=("closed", lambda s: (~s).any()), close_day=("status_close_day", "max"),
                                   lit=("litigated", "any"), injury=("cvg", lambda s: s.isin(["BI", "UM"]).any()),
                                   total=("total", "any")).reindex(claims.claim_id)
    zi_at_loss = rows.set_index("row").zi.reindex(claims.row).to_numpy()
    city = (z.region.to_numpy() == "City of Chicago")[zi_at_loss]
    # which office handles each claim, from when (payments.routing): routed on its report day on what is known that
    # day, and transferred when an injury feature opens or the car is found a total loss. `branch` is each claim's home
    # office, where its handling ends once its features are known: the offices are staffed for these
    last_day = np.minimum(np.where(cg.open.to_numpy(), cal.horizon + 1, cg.close_day.to_numpy()), V)
    route = payments.routing(cal, claims, f, city, last_day)
    branch = route["home"]
    # A loss with no driver (a parked car, a theft, the weather) is recorded against the named insured on the loss
    # date, and a payment to the insured is made out to the named insured on the payment date: the policy's named
    # insured can change later (a surviving spouse takes the policy over), and that does not rewrite the past.
    ni_hist = res.sim.ni
    ni_at_loss = ni_hist.at(claims.pol.to_numpy(), claims.day.to_numpy())[0]
    claimant = np.where(claims.drv >= 0, claims.drv, ni_at_loss) + 1
    cat_id = np.where(claims.cat >= 0, np.array([e[0] for e in C.CAT_EVENTS])[claims.cat.clip(0)], "")
    # who handles each claim and who each payment goes to (payments.py)
    emp, desks = payments.employees(cfg, cal, ref, pd.Series(branch).value_counts())
    ni_pay = ni_hist.at(claims.pol.to_numpy()[pays.claim_id.to_numpy() - 1], pays.day.to_numpy())[0]
    changes = (pd.concat(res.sim.name_changes, ignore_index=True).astype({"drv": np.int64, "day": np.int64})
               if res.sim.name_changes else None)

    died = np.where((drv.removal_reason.to_numpy() == DRIVER_REMOVAL_REASONS.index("Deceased"))
                    & (drv.removed_day.to_numpy() >= 0), drv.removed_day.to_numpy(), np.iinfo(np.int64).max)

    def name_on(person: np.ndarray, days: np.ndarray) -> np.ndarray:
        """Each person's name on each day: before a later change of surname, the old one; once they have died (from
        the day they are removed, the day after the death), their estate's (a payment due to someone who has died
        goes to the estate)."""
        surname = drv.last_name.astype(str).to_numpy()[person].astype(object)
        if changes is not None:
            q = pd.DataFrame({"drv": person.astype(np.int64), "day": days.astype(np.int64), "i": np.arange(len(person))})
            m = pd.merge_asof(q.sort_values("day", kind="stable"), changes.sort_values("day", kind="stable"), on="day",
                              by="drv", direction="forward", allow_exact_matches=False)
            hit = m.old.notna().to_numpy()
            surname[m.i.to_numpy()[hit]] = m.old.to_numpy()[hit]
        name = drv.first_name.astype(str).to_numpy()[person] + " " + surname
        return np.where(died[person] <= days, "Estate of " + name, name)

    insured = name_on(ni_pay, pays.day.to_numpy())
    # the policy's own person each payment is for: the listed driver the feature is for (the driver, or a household
    # member riding along), else the driver involved, or the named insured
    drv_pay = claims.drv.to_numpy()[pays.claim_id.to_numpy() - 1]
    inj_pay = pd.Series(injured, index=f.feature_id.to_numpy()).reindex(pays.feature_id.to_numpy()).fillna(-1).to_numpy().astype(np.int64)
    person = np.where(inj_pay >= 0, inj_pay, np.where(drv_pay >= 0, drv_pay, ni_pay))
    party = name_on(person, pays.day.to_numpy())
    # (a stale cheque reissued later names the same people as they are named on that day: an estate, after a death)
    renamed = lambda rows, days: (name_on(ni_pay[rows], days), name_on(person[rows], days))
    # (a cheque never cashed is in the end voided and reissued, or remitted to the State Treasurer: rows details adds,
    # so the payments come back renumbered in date order; `unclaimed`: the notices sent to insureds before a remittance)
    pays, detail, adjuster, unclaimed = payments.details(
        cfg, cal, ref, pays, feats, claims, branch, zi_at_loss, insured, party,
        np.where(cg.open.to_numpy(), cal.horizon + 1, cg.close_day.to_numpy()), emp, desks, vend, lender,
        same_person=claim_files.same_people(cfg, ref, feats, claims, zi_at_loss), renamed=renamed, route=route)
    T["employee"], T["vendor"] = _employee_table(emp, desks, V, D), _vendor_table(vend)
    # a crash whose driver died by the next day had the police there, whatever the death is put down to
    crash = np.isin(claims.peril.to_numpy(), ["AF_MV", "AF_SV", "NAF"])
    cd_ = claims.drv.to_numpy()
    next_day_death = crash & (cd_ >= 0) & (died[np.maximum(cd_, 0)] == claims.day.to_numpy() + 1)
    police = claims.police_report.to_numpy().astype(bool) | next_day_death
    T["claim"] = pd.DataFrame({
        "claim_id": claims.claim_id, "policy_id": polno(claims.pol), "policy_term_id": claims.term + 1,
        "exposure_id": claims.row + 1, "involved_driver_id": claimant, "insured_vehicle_id": claims.veh + 1,
        "vehicle_model_year_id": vid[claims.veh], "loss_date": D(claims.day), "loss_time": _loss_times(cfg, cal, claims),
        "report_date": D(claims.report_day),
        "close_date": np.where(cg.open.to_numpy(), "", D(cg.close_day.clip(upper=V))),
        "claim_status": np.where(cg.open.to_numpy(), "Open", "Closed"), "cause_of_loss": claims.peril,
        "at_fault": YN[claims.at_fault.astype(int)], "catastrophe_id": cat_id,
        "claim_office_id": route["final"], "adjuster_id": adjuster + 1, "police_report": YN[police.astype(int)],
        "insured_fault_pct": pd.array(np.where(claims.fault_pct >= 0, claims.fault_pct, 0), dtype="Int64"),
        "siu_referral_date": claim_date(claims.siu_day),
        # why coverage was denied on the whole claim: an excluded driver was at the wheel (config.EXCLUDED)
        "denial_reason": np.where(denied, C.DENIAL_REASONS[1], C.DENIAL_REASONS[0])})
    T["claim"].loc[claims.fault_pct.to_numpy() < 0, "insured_fault_pct"] = pd.NA
    T["claim_payment"] = pd.DataFrame({
        "payment_id": pays.payment_id, "claim_feature_id": pays.feature_id, "claim_id": pays.claim_id,
        "payment_date": D(pays.day), "payment_type": pays.kind, "transaction_type": pays.txn, "amount": pays.amount,
        "payee_type": detail["payee_type"], "payee_name": detail["payee_name"],
        "vendor_id": pd.array(np.where(detail["vendor"] >= 0, detail["vendor"] + 1, pd.NA), dtype="Int64"),
        "payment_method": detail["method"],
        "check_number": pd.array(np.where(detail["check"] >= 0, detail["check"], pd.NA), dtype="Int64"),
        "payment_status": detail["status"], "cleared_date": claim_date(detail["cleared"]),
        "approved_by_employee_id": detail["approver"] + 1})
    rs = dev["reserves"]
    T["claim_reserve_transaction"] = pd.DataFrame({
        "reserve_transaction_id": rs.reserve_id, "claim_feature_id": rs.feature_id, "claim_id": rs.claim_id,
        "transaction_date": D(rs.day), "reserve_type": rs.rtype, "transaction_type": rs.txn,
        "change_amount": rs.delta.round(2), "outstanding_reserve": rs.outstanding.round(2)})
    # the claim files (claim_files.py): who held each claim and when, each feature's status changes, the special
    # investigations unit's files, the claimants as people, and the features' claimant, attorney and diagnosis columns
    # the day each feature first paid a loss (a positive loss payment; a cheque's void, reissue or remittance moves a
    # cheque, not a loss): what the special investigations unit saw paid by the day it decided a file
    loss_paid = pays[(pays.kind.to_numpy() == "Loss") & (pays.amount.to_numpy() > 0)
                     & ~pays.txn.isin(["Void", "Reissue", payments.REMITTANCE]).to_numpy()]
    feats = feats.assign(paid_day=loss_paid.groupby("feature_id").day.min().reindex(feats.feature_id).fillna(NO_DAY)
                         .to_numpy().astype(np.int64))
    T.update(claim_files.build(cfg, cal, ref, T["claim_feature"], feats, claims, cg.open.to_numpy(), cg.close_day.to_numpy(),
                               route["first"], zi_at_loss, emp, desks, vend, detail["files"]))

    T.update(_telematics_tables(res.tele, terms, V, D, polno))
    of = res.offers.sort_values(["offer_day", "pol"], kind="stable").reset_index(drop=True)
    T["renewal_offer"], K["renewal_offer_truth"] = _renewal_offers(of, D, polno, T["driver_incident"])
    known_veh = veh.assign(removal_reason=reason_v)
    T["premium_transaction"], ledger = _transactions(cfg, cal, pol, ag, terms, rows, known_veh, D, polno)
    inv, rec, notices, owed, crumbs = billing.build(cfg, cal, pol, terms, ledger)
    # a balance of a few dollars left on a cancelled account, either way, or left to bill or refund by a return
    # premium, is waived on that cancellation or endorsement (the waiver rule), and the account billed again from the
    # ledger as it then stands: no bill or refund cheque for cents. (Waiving one can leave another a few dollars: again)
    settle = pd.Series(dtype=float)
    waived = pd.Series(dtype=float, index=pd.MultiIndex.from_arrays([[], []], names=["term", "day"]))
    for _ in range(5):
        small = owed[(owed != 0) & (owed.abs() < round(C.PREMIUM_WAIVER_UNDER * 100))]
        if not len(small) and not len(crumbs):
            break
        settle = settle.add(small / 100, fill_value=0.0)
        waived = waived.add(crumbs.groupby(["term", "day"]).cents.sum() / 100, fill_value=0.0)
        T["premium_transaction"], ledger = _transactions(cfg, cal, pol, ag, terms, rows, known_veh, D, polno, settle=settle, crumbs=waived)
        inv, rec, notices, owed, crumbs = billing.build(cfg, cal, pol, terms, ledger)
    T["billing_invoice"], T["billing_receipt"] = _billing_tables(inv, rec, terms, D, polno)
    T["customer_contact"] = _communications(cfg, cal, pol, terms, rows, claims, cg, known_veh, of, notices, D, polno, ledger,
                                            unclaimed, transfers=getattr(res, "transfers", None))

    # ---- answer key ---------------------------------------------------------------------------------
    exp_cols = [f"exp_{c}" for c in C.COVERAGES]
    K["exposure_truth"] = pd.DataFrame({"exposure_id": rows.row + 1, **{f"expected_loss_{c.lower()}": rows[f"exp_{c}"].round(2) for c in C.COVERAGES},
                                    "expected_loss_total": rows[exp_cols].sum(axis=1).round(2),
                                    "true_annual_mileage": rows.true_miles.round(0).astype(int)})
    K["driver_truth"] = pd.DataFrame({"driver_id": drv.drv + 1, "latent_risk_factor": drv.latent.round(4),
                                      "race_ethnicity": np.array(names.GROUP_LABELS)[drv.race_group.to_numpy().astype(int)]})
    # how and when a lease on the car ended (simulate._lease_ends): handed back (early, at its end, or after an
    # extension) or bought, with cash or a loan; lease_end_date is the day the lessor's interest ended (the hand-back,
    # or the buyout, which the policy records at its next renewal; a planned hand-back after the valuation date for an
    # extension still running). Blank while a lease runs, for one that matured after the valuation date or after the
    # car left the policy, and for a car never leased here
    lease_until, lease_end = veh.lease_until.to_numpy(), veh.lease_end.to_numpy()
    extended = lease_end == truth.LEASE_EXTENDED
    matured = np.where(extended, np.minimum(veh.loan_end.to_numpy(), lease_until), lease_until)
    gone = veh.removed_day.to_numpy()
    # (the car's last day here: its removal, or the end of its policy's cover, a cancellation or a non-renewal)
    left_us = np.where(gone >= 0, np.minimum(gone, pol_end[veh.pol.to_numpy()]), pol_end[veh.pol.to_numpy()])
    lease_shown = (lease_end != truth.LEASE_RUNNING) & (matured <= V) & (left_us >= matured)
    # (an extension the car did not come back from: still running at the valuation date, or cut short by a total loss
    # or the car leaving with a driver; lease_end_date is then the day it was due back)
    lease_label = np.where(extended & (gone != lease_until), "Extended",
                           np.array(truth.LEASE_END_LABELS, dtype=object)[lease_end])
    # the loan or lease a car carries at its latest status (blank once paid off, as the lienholder is): what the
    # lender is owed on any day follows from these (truth.amortized_balance)
    loan = lambda col, kind: pd.array(np.where(financed, veh[col].to_numpy(), pd.NA), dtype=kind)
    K["insured_vehicle_truth"] = pd.DataFrame({
        "insured_vehicle_id": veh.veh + 1, "true_annual_mileage": veh.true_miles.round(0).astype(int),
        "kia_hyundai_theft_exposure": YN[veh.kia_hyundai.astype(int)],
        "condition_factor": veh.condition.round(4),
        "loan_start_date": np.where(financed, D(np.where(financed, veh.loan_start.to_numpy(), 0)), ""),
        "loan_term_months": loan("loan_months", "Int64"),
        "loan_apr_pct": pd.array(np.where(financed, np.round(veh.loan_apr.to_numpy() * 100, 2), np.nan), dtype="Float64"),
        "loan_original_amount": loan("loan_amount", "Int64"), "loan_balloon_amount": loan("loan_balloon", "Int64"),
        "lease_end_date": np.where(lease_shown, D(np.where(lease_shown, lease_until, 0)), ""),
        "lease_end": np.where(lease_shown, lease_label, "")})
    K["policy_truth"] = pd.DataFrame({"policy_id": polno(pol["pol"]), "stability": pol.stab.round(4),
                                      "household_risk_factor": pol.household_factor.round(4)})
    K["agency_truth"] = pd.DataFrame({"agency_id": ag.agency_id, "book_quality_factor": np.exp(ag.quality).round(4),
                                      "retention_effect": ag.retention.round(4)})
    zt = pop.zip_truth
    K["location_truth"] = pd.DataFrame({
        "location_id": zt.location_id, "zip_code": zt.zip, "hazard_basis": z.hazard_basis,
        "public_crash_hazard_index": z.crash_hazard_index.round(4), "true_crash_hazard": zt.true_crash_hazard.round(4),
        "public_theft_hazard_index": z.theft_hazard_index.round(4), "true_theft_hazard": zt.true_theft_hazard.round(4),
        "other_driver_uninsured_probability": zt.p_other_driver_uninsured.round(4)})
    un = dev["unreported"]
    K["unreported_claim"] = pd.DataFrame({
        "unreported_claim_id": np.arange(1, len(un) + 1), "policy_id": polno(un.pol), "exposure_id": un.row + 1, "insured_vehicle_id": un.veh + 1, "coverage_code": un.cvg,
        "cause_of_loss": un.peril, "loss_date": D(un.day), "eventual_report_date": D(un.open_day),
        "ultimate_paid_loss": un.paid.round(2), "ultimate_recovery": (un.salvage + un.subro).round(2)})
    fu = feats
    K["claim_feature_truth"] = pd.DataFrame({
        "claim_feature_id": fu.feature_id, "ultimate_paid_loss": fu.paid.round(2),
        "ultimate_recovery": (fu.salvage + fu.subro).round(2), "ultimate_expense": fu.expense.round(2),
        "eventual_reopen_date": claim_date(fu.reopen_day),
        "eventual_close_date": D(fu.final_close_day)})
    return T, K


def _mailing_zip(cfg, z: pd.DataFrame, zi: np.ndarray) -> np.ndarray:
    """Each policy's mailing ZIP code (config.MAILING_*): the garaging ZIP for nearly everyone; for a few, another of
    the area's ZIP codes, mostly a nearby one (a post office box, a second home, a student away). An address only:
    nothing is rated on it, and nothing else depends on it."""
    R = stream(cfg.seed, "mailing address")
    n = len(zi)
    away, near = R.random(n) < C.MAILING_ELSEWHERE_P, R.random(n) < C.MAILING_NEARBY_P
    k = np.flatnonzero(away)
    lat, lon = z.lat.to_numpy(), z.lon.to_numpy()
    miles = 69 * np.hypot(lat[zi[k], None] - lat[None, :], (lon[zi[k], None] - lon[None, :]) * 0.745)
    w = z.population.to_numpy()[None, :] * np.where(near[k][:, None], np.exp(-miles / C.MAILING_NEARBY_MILES), 1.0)
    w[np.arange(len(k)), zi[k]] = 0.0
    out = zi.copy()
    out[k] = population.row_choice(w, R)
    return z.zip.to_numpy()[out]


def _odometer_reading(cfg, miles: np.ndarray) -> np.ndarray:
    """The odometer reading the customer gave when the car joined the policy, in whole miles: the car's reading that
    day, rounded as people report it (config.ODOMETER_ROUNDING); under 1,000 miles (a new car) it is given exactly."""
    R = stream(cfg.seed, "odometer reading")
    steps, share = np.array(list(C.ODOMETER_ROUNDING)), np.cumsum(list(C.ODOMETER_ROUNDING.values()))
    step = steps[np.searchsorted(share, R.random(len(miles)), side="right").clip(0, len(steps) - 1)]
    step = np.where(miles < 1_000, 1, step)
    return (np.round(miles / step) * step).astype(np.int64)


HOUR_GROUP = {"AF_MV": "crash", "AF_SV": "crash", "NAF": "crash", "PARKED": "parked", "GLASS": "glass",
              "THEFT_TOTAL": "theft", "THEFT_PARTIAL": "theft", "VANDALISM": "night", "FIRE": "night", "ANIMAL": "animal",
              "WEATHER": "weather", "FLOOD": "weather", "HAIL_CAT": "weather", "WIND_CAT": "weather", "FLOOD_CAT": "weather",
              "OTHER_COMP": "day", "ROADSIDE": "day"}


def with_excluded(pop) -> tuple[pd.DataFrame, pd.DataFrame, np.ndarray]:
    """The drivers listed on the policies and their incidents, with each policy's excluded household member
    (population.excluded_members) after the rated drivers: an excluded member's id is the number of rated drivers
    plus their row. Returns (drivers, incidents, whether each driver is excluded)."""
    drv, inc = pop.drv, pop.incidents
    ex = getattr(pop, "excl", None)
    if ex is None or len(ex) == 0:
        return drv, inc, np.zeros(len(drv), dtype=bool)
    n = len(drv)
    ex = ex.assign(drv=n + ex.drv.to_numpy())
    xi = pop.excl_incidents.assign(drv=n + pop.excl_incidents.drv.to_numpy())
    both = pd.concat([drv, ex[drv.columns]], ignore_index=True)
    return both, pd.concat([inc, xi[inc.columns]], ignore_index=True), np.arange(len(both)) >= n


def _loss_times(cfg, cal, claims: pd.DataFrame) -> np.ndarray:
    """Time of day of each loss as the insured reported it (HH:MM). The hour follows the peril's profile for
    that weekday (crashes and thefts from Chicago's records, refdata._hour_profiles); the minute bunches on the
    hour and the half hour, as reported times do. A catastrophe claim's falls in its storm's hours. A descriptive
    attribute: nothing else depends on it."""
    R = stream(cfg.seed, "loss time")
    day, n = claims.day.to_numpy(), len(claims)
    group = claims.peril.map(HOUR_GROUP).to_numpy()
    hour, u = np.zeros(n, dtype=int), R.random(n)
    for g in np.unique(group):
        m = group == g
        hour[m] = cal.loss_hour(g, day[m], u[m])
    heaps = list(C.LOSS_MINUTE_HEAPING)
    p = np.array(list(C.LOSS_MINUTE_HEAPING.values()))
    k = R.choice(len(heaps) + 1, n, p=np.r_[p, 1 - p.sum()])
    minute = np.where(k < len(heaps), np.array(heaps + [0])[k], R.integers(0, 60, n))
    # a catastrophe struck in its storm's hours (config.CAT_HOURS), reported to the nearest five minutes
    cat = claims.cat.to_numpy()
    lo, hi = (np.array([C.CAT_HOURS[e[0]][j] for e in C.CAT_EVENTS]) for j in (0, 1))
    at = np.round((lo[cat.clip(0)] + R.random(n) * (hi - lo)[cat.clip(0)]) * 12) * 5           # minutes after midnight
    at = np.clip(at, lo[cat.clip(0)] * 60, np.minimum(hi[cat.clip(0)] * 60, 1439)).astype(int)
    hour, minute = np.where(cat >= 0, at // 60, hour), np.where(cat >= 0, at % 60, minute)
    return np.char.add(np.char.add(np.char.zfill(hour.astype(str), 2), ":"), np.char.zfill(minute.astype(str), 2))


def _vehicle_codes(mdl: pd.DataFrame) -> dict:
    """Synthetic VIN patterns and vehicle rating symbols, one per make, model and model year.

    The VIN pattern has the shape statistical plans and symbol tables use (positions 1-10, with the check digit in
    position 9 masked) but is fictional: position 1 is "0", which no manufacturing region uses, and positions 2-8
    are derived from the make and model, so it can be joined on but identifies no real vehicle. The symbols are
    this dataset's own scales, not ISO's (which are licensed): a physical damage symbol from 1 to 30 that rises
    with the model year's price new (and for sports, luxury and electric models), and a liability symbol from 1
    to 5 from the model's segment and body type, which drive true liability costs."""
    code = lambda x, k: "".join(VIN_CHARS[(x // len(VIN_CHARS) ** j) % len(VIN_CHARS)] for j in range(k))
    wmi = {m: "0" + code(zlib.crc32(m.encode()), 2) for m in mdl.make.unique()}
    vds = {(a, b): code(zlib.crc32(f"model-{a}-{b}".encode()), 5) for a, b in zip(mdl.make, mdl.model)}
    # position 7 tells the 30-year cycles of the year code apart, as in real VINs: a digit for 1980-2009, a letter after
    p7 = lambda a, b, y: (DIGITS if y <= 2009 else LETTERS)[zlib.crc32(f"p7-{a}-{b}".encode()) % len(DIGITS if y <= 2009 else LETTERS)]
    pattern = [wmi[a] + vds[(a, b)][:3] + p7(a, b, y) + vds[(a, b)][4] + "*" + VIN_YEAR[(y - 1980) % len(VIN_YEAR)]
               for a, b, y in zip(mdl.make, mdl.model, mdl.model_year)]
    seg, body = mdl.segment.to_numpy(), mdl.body_type.to_numpy()
    pd_symbol = np.floor(np.log(np.maximum(mdl.msrp.to_numpy(), 9_000) / 9_000) / np.log(1.09)) + 1 \
        + np.select([seg == "sports", np.isin(seg, ["luxury", "ev"])], [2, 1], default=0)
    liab = np.array([C.SEGMENT_FREQ[x] for x in seg]) * (np.array([C.SEGMENT_PD_SEV.get(x, 1.0) for x in seg])
                                                         * np.where(body == "SUV", C.SUV_PD_SEV, 1.0)
                                                         + np.array([C.SEGMENT_BI_SEV.get(x, 1.0) for x in seg])) / 2
    return {"vin_pattern": pd.Series(pattern), "physical_damage_symbol": np.clip(pd_symbol, 1, 30).astype(int),
            "liability_symbol": 1 + np.searchsorted([0.95, 1.03, 1.10, 1.20], liab)}


def _telematics_tables(tele: dict, terms: pd.DataFrame, V: int, D, polno) -> dict:
    """The telematics programme as the insurer records it: enrolments, and each car's driving scores. A score is
    calculated on a policy's rating date for the driving since the last one, and its discount applies from the
    term being rated. What happened after the valuation date is not shown."""
    en, sc = tele["enrol"], tele["scores"]
    en = en[en.start <= V]
    ended = (en.end >= 0) & (en.end <= V)
    out = {"telematics_enrollment": pd.DataFrame({
        "enrollment_id": en.eid + 1, "policy_id": polno(en.pol), "program": telematics.PROGRAMME,
        "device_type": np.array(telematics.DEVICE_TYPES)[en.device], "enrollment_date": D(en.start),
        "participation_discount_pct": int(round(telematics.PARTICIPATION_DISCOUNT * 100)),
        "end_date": np.where(ended, D(en.end.clip(0)), ""), "end_reason": np.where(ended, en.reason, "")})}
    sc = sc[sc.e <= V].sort_values(["e", "eid", "veh"], kind="stable").reset_index(drop=True)
    term_id = terms.set_index(["pol", "s"]).term
    applied = term_id.reindex(pd.MultiIndex.from_arrays([sc.pol, sc.applies_s])).to_numpy()
    per100 = lambda x: np.round(x, 2)
    out["telematics_score"] = pd.DataFrame({
        "score_id": np.arange(1, len(sc) + 1), "enrollment_id": sc.eid + 1, "policy_id": polno(sc.pol),
        "insured_vehicle_id": sc.veh + 1, "driver_id": sc.drv + 1, "period_start_date": D(sc.s), "period_end_date": D(sc.e),
        "days_monitored": sc.days, "trips": sc.trips, "miles_driven": np.round(sc.miles).astype(int),
        "hard_brakes_per_100_miles": per100(sc.hard_brakes), "rapid_accelerations_per_100_miles": per100(sc.rapid_accels),
        "speeding_pct": per100(sc.speeding_pct), "phone_use_minutes_per_100_miles": per100(sc.phone_minutes),
        "night_driving_pct": per100(sc.night_pct),
        "driving_score": pd.array(np.where(sc.score >= 0, sc.score, pd.NA), dtype="Int64"),
        "earned_discount_pct": pd.array(np.where(sc.score >= 0, np.round(sc.discount * 100), pd.NA), dtype="Int64"),
        "applied_to_policy_term_id": pd.array(np.where(np.isnan(applied), pd.NA, applied + 1), dtype="Int64")})
    return out


def _renewal_offers(of: pd.DataFrame, D, polno, incidents: pd.DataFrame = None) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Every renewal the insurer evaluated, renewed or not: the offer as made on its offer date, from the policy as it
    stood that day (the expiring term's exposure rows in force on it), the underwriting decision with the reason for a
    non-renewal (and the driver and the `driver_incident` it rests on), a revision after a later household change, and
    how it ended. The answer key holds the customer's true chance of accepting it."""
    opt = lambda day: np.where(day >= 0, D(np.clip(day, 0, None)), "")
    oid = np.arange(1, len(of) + 1)
    nr = of.nr_drv.to_numpy() >= 0 if "nr_drv" in of else np.zeros(len(of), dtype=bool)
    incident = pd.array([pd.NA] * len(of), dtype="Int64")
    if nr.any() and incidents is not None:
        kinds = np.array(["Minor Violation", "Major Violation", "At-Fault Accident"])
        want = pd.DataFrame({"i": np.flatnonzero(nr), "driver_id": of.nr_drv.to_numpy()[nr] + 1,
                             "incident_date": D(of.nr_day.to_numpy()[nr]), "incident_type": kinds[of.nr_kind.to_numpy()[nr]]})
        first = incidents.groupby(["driver_id", "incident_date", "incident_type"]).incident_id.min().reset_index()
        hit = want.merge(first, on=["driver_id", "incident_date", "incident_type"], how="left")
        incident[hit.i.to_numpy()] = hit.incident_id.astype("Int64").to_numpy()
    table = pd.DataFrame({
        "renewal_offer_id": oid, "policy_id": polno(of.pol), "expiring_policy_term_id": of.exp_term + 1,
        "offer_date": D(of.offer_day), "renewal_effective_date": D(of.eff), "vehicles_offered": of.n_veh,
        "expiring_premium": of.expiring.round(2), "renewal_premium": of.premium.round(2),
        "telematics_opt_in": of.tele_opt,
        "underwriting_decision": np.where(of.company, "Non-Renew", "Renew"),
        "underwriting_reason": of.nr_reason if "nr_reason" in of else "",
        "underwriting_driver_id": pd.array(np.where(nr, of.nr_drv.to_numpy() + 1 if "nr_drv" in of else 0, pd.NA), dtype="Int64"),
        "underwriting_incident_id": incident,
        "revised_offer_date": opt(of.revised_day.to_numpy()), "outcome": of.outcome,
        "renewal_policy_term_id": pd.array(np.where(of.term >= 0, of.term + 1, pd.NA), dtype="Int64")})
    truth_ = pd.DataFrame({"renewal_offer_id": oid,
                           # (of the offer the customer decided on: the revised one, where a change revised it in time)
                           "acceptance_probability": np.where(of.company, np.nan, (of.p_final if "p_final" in of else of.p_accept).round(4))})
    return table, truth_


def _sr22(cfg, cal, inc: pd.DataFrame, drv: pd.DataFrame, end_day: np.ndarray, D) -> dict:
    """SR-22 filings: after a conviction for driving under the influence, driving while suspended or leaving
    the scene, the insurer files proof of insurance with the state for three years (the latest filing shown).
    Only while the driver is insured here: `end_day` is each driver's last day on the policy (or the valuation
    date), and a filing certifies cover in force, so none is filed after it."""
    known_end = end_day[inc.drv.to_numpy()]
    q = inc[inc.description.isin(SR22_VIOLATIONS) & (inc.known_day.to_numpy() <= known_end)]
    latest = q.groupby("drv").known_day.max().reindex(drv.drv).to_numpy()
    R = stream(cfg.seed, "sr22")
    filed = np.maximum(np.nan_to_num(latest, nan=-10 ** 6), drv.added_day.to_numpy()) + R.integers(0, 8, len(drv))
    filed = np.where(np.isnan(latest), filed, cal.spread_business(np.where(np.isnan(latest), 0, filed), R.random(len(drv))))    # filed with the state on a business day
    end = np.nan_to_num(latest, nan=-10 ** 6) + int(SR22_YEARS * 365.25)
    on = ~np.isnan(latest) & (end > filed) & (filed <= end_day)
    # dates before the start are real dates (day numbers count back from it), so they are written as they are
    return {"sr22_filed_date": np.where(on, D(np.where(on, filed, 0)), ""), "sr22_end_date": np.where(on, D(np.where(on, end, 0)), "")}


def _conviction_dates(records: pd.DataFrame, D) -> np.ndarray:
    """Court conviction date for violations on the driving record: the one drawn with the violation
    (population.conviction_days), which the underwriting review's statutory grounds also run from."""
    mvr = records.source.to_numpy() == "Motor Vehicle Record"
    conv = records.conv.fillna(population.NO_CONVICTION).to_numpy().astype(np.int64) if "conv" in records else np.full(len(records), population.NO_CONVICTION)
    assert (conv[mvr] > population.NO_CONVICTION).all()
    return np.where(mvr, D(np.where(mvr, conv, 0)), "")


def _transactions(cfg, cal, policies, agencies, terms, rows, veh, D, polno, settle=None, crumbs=None) -> tuple[pd.DataFrame, pd.DataFrame]:
    """The premium ledger: one row per policy transaction, as a policy system books it. New business and
    renewals write the premium for the vehicles on the policy at the start; each mid-term change is an
    endorsement adding or returning premium pro rata to the end of the term; a cancellation returns the
    rest. Transactions are booked on a processed (accounting) date: new business when it is quoted and bound, a
    renewal on the day it takes effect, most endorsements and cancellations a few days after the change; those not
    yet processed at the valuation date are not in the extract (though the change itself, on the policy's records
    from the day it took effect, is: its exposure rows, its vehicles and drivers, a cancellation's date).

    The waiver rule (config.PREMIUM_WAIVER_UNDER): an additional or return premium under that amount on a change or a
    cancellation is waived, so the transaction writes nothing and `waived` holds the amount; `settle` (dollars by
    term: the small balance billing found left on a cancelled account, owed positive) is waived on the term's
    cancellation the same way, and `crumbs` (dollars by term and day: the few dollars a return premium would leave
    to bill or refund) on that endorsement, so no bill or refund is made for either."""
    # each change's keying is drawn for the change itself (refdata.keyed: by term and the day it took effect, or the
    # term it cancels), so a change made later does not move when the earlier ones were booked
    key = lambda name, *k: refdata.keyed(cfg.seed, "transactions:" + name, *k)
    t = terms.set_index("term")
    e, s0 = t.e.reindex(rows.term).to_numpy(), t.s.reindex(rows.term).to_numpy()
    span = e - s0
    tp = rows.total_premium.to_numpy()
    x, a = rows.x.to_numpy(), rows.s.to_numpy()
    kind = rows.end_kind.to_numpy()
    starts = a > s0
    ends = np.isin(kind, [END_ENDORSED, END_GONE])
    removal = np.where(kind == END_GONE, np.array(REMOVAL_REASONS)[veh.removal_reason.to_numpy()[rows.veh.to_numpy()]], "")
    removal = np.where(removal == "", "", "Vehicle Removed (" + removal + ")")
    # when the change could be booked: a period's new rows when they were rated, a car's removal once the company
    # knew it had gone (a car written off: the claim's first notice; the removal itself is backdated)
    rated = rows.rated_on.to_numpy() if "rated_on" in rows else a
    gone_known = rows.gone_known.to_numpy() if "gone_known" in rows else x
    # a renewal issued with a car written off before it took effect but reported after: re-rated back to its first day
    # without the car once the claim is reported (the written premium is the premium as issued)
    adj = terms[terms.issued.notna() & (terms.adjust_day >= 0)] if "issued" in terms else terms.iloc[:0]
    endorse = pd.concat([
        pd.DataFrame({"term": rows.term[starts], "day": a[starts], "amount": (tp * (e - a) / span)[starts],
                      "reason": rows.reason[starts].fillna(""), "known": rated[starts]}),
        pd.DataFrame({"term": rows.term[ends], "day": x[ends], "amount": -(tp * (e - x) / span)[ends], "reason": removal[ends],
                      "known": np.where(kind == END_GONE, gone_known, x)[ends]}),
        pd.DataFrame({"term": adj.term, "day": adj.s, "amount": adj.written_rows - adj.issued,
                      "reason": adj.adjust_reason, "known": adj.adjust_day})])
    def reasons(r):
        """The day's changes, once each; a car removed after a loss is named by why (the other cars' re-rating
        the same day, recorded as a removal, adds nothing)."""
        xs = [y for x_ in r if x_ for y in x_.split("; ")]
        if any(x_.startswith("Vehicle Removed (") for x_ in xs):
            xs = [x_ for x_ in xs if x_ != "Vehicle Removed"]
        return "; ".join(dict.fromkeys(xs))

    endorse = endorse.groupby(["term", "day"], sort=True).agg(amount=("amount", "sum"), reason=("reason", reasons),
                                                              known=("known", "max")).reset_index()
    endorse["kind"] = "Endorsement"
    # most changes are keyed the day they take effect (the next business day, for a weekend); the rest a few
    # days later, backdated to the day of the change
    change = (endorse.term.to_numpy(), endorse.day.to_numpy())
    lag = np.where(key("same-day", *change) < C.ENDORSEMENT_SAME_DAY_P, 0,
                   1 + np.floor(-4.0 * np.log1p(-key("lag", *change)))).astype(int)
    endorse["processed"] = cal.spread_business(endorse.day.to_numpy() + lag, key("keyed-on", *change))
    kn = endorse.known.to_numpy().astype(np.int64)
    later_known = kn > endorse.day.to_numpy()
    endorse["processed"] = np.where(later_known, np.maximum(endorse.processed.to_numpy(), cal.next_business(np.where(later_known, kn, endorse.day.to_numpy()))),
                                    endorse.processed.to_numpy())
    # (a change keyed after the valuation date is not on the books by then, however long before it took effect: its
    # row is not in the extract, as at any earlier year end a change made in late December is booked in January)
    # New business is booked when it is rated and bound, before it takes effect. A renewal is written when it takes
    # effect, as statutory accounting records written premium on the contract's effective date (SSAP No. 53): until
    # then the customer has not decided whether to take it, so nothing of a renewal is booked before its first day
    # (and a renewal not taken is never booked at all)
    start = pd.DataFrame({"term": terms.term, "day": terms.s, "amount": terms.written, "reason": "",
                          "kind": np.where(terms.new_business, "New Business", "Renewal"),
                          "processed": np.where(terms.new_business, terms.rate_day, terms.s)})
    c = terms[terms.cancel_day >= 0]
    # a cancellation for non-payment is booked by the billing system on the day it takes effect; the others
    # are keyed by staff, on a business day, usually within days (backdated to the day it took effect). The extract
    # shows only cancellations on the books: one keyed after the valuation date is not in the premium ledger yet
    late = np.minimum(np.floor(-2.0 * np.log1p(-key("cancel-lag", c.term.to_numpy()))), C.CANCEL_KEYING_MAX_DAYS).astype(int)
    keyed = cal.spread_business(c.cancel_day.to_numpy() + late, key("cancel-keyed-on", c.term.to_numpy()))
    # (a policy cancelled because its last car was written off is cancelled once the claim is reported, backdated)
    if "cancel_known" in c:
        ck = c.cancel_known.to_numpy().astype(np.int64)
        keyed = np.where(ck > c.cancel_day.to_numpy(), np.maximum(keyed, cal.next_business(np.maximum(ck, c.cancel_day.to_numpy()))), keyed)
    cancel = pd.DataFrame({"term": c.term, "day": c.cancel_day, "amount": -c.returned, "reason": c.cancel_reason,
                           "kind": "Cancellation",
                           "processed": np.where(c.cancel_reason == "Non-Payment", c.cancel_day, keyed)})
    # A term cancelled for non-payment and reinstated (simulate.run: lapse_day, reinstate_day; config.REINSTATEMENT).
    # The cancellation, booked by the billing system the day it takes effect, returns the unearned premium of the
    # rows then in force; the reinstatement, effective the same day (no lapse in cover) and booked the day the
    # payment is posted, puts the same premium back. A change that would have been keyed while the policy stood
    # cancelled is keyed once it is reinstated.
    back = terms[terms.lapse_day >= 0] if "lapse_day" in terms else terms.iloc[:0]
    lapsed = pd.DataFrame()
    if len(back):
        gap = back.set_index("term")[["lapse_day", "reinstate_day"]]
        L = gap.lapse_day.reindex(rows.term).fillna(-10 ** 9).to_numpy()
        on = (a <= L) & (x > L)
        unearned = pd.Series(np.where(on, tp * (e - L) / span, 0.0)).groupby(rows.term.to_numpy()).sum().reindex(back.term).fillna(0.0).to_numpy()
        both = dict(term=back.term.to_numpy(), day=back.lapse_day.to_numpy(), lapse=True)
        lapsed = pd.concat([pd.DataFrame({**both, "amount": -unearned, "reason": "Non-Payment", "kind": "Cancellation",
                                          "processed": back.lapse_day.to_numpy()}),
                            pd.DataFrame({**both, "amount": unearned, "reason": "Past Due Paid", "kind": "Reinstatement",
                                          "processed": back.reinstate_day.to_numpy()})])
        lo, hi = (gap[c_].reindex(endorse.term).fillna(-1).to_numpy().astype(np.int64) for c_ in ("lapse_day", "reinstate_day"))
        held = (endorse.processed.to_numpy() >= lo) & (endorse.processed.to_numpy() < hi)
        endorse["processed"] = np.where(held, hi, endorse.processed.to_numpy())
    tx = pd.concat([start, endorse, cancel, lapsed], ignore_index=True)
    tx["lapse"] = tx.lapse.fillna(False).astype(bool) if "lapse" in tx else False
    tx = tx[tx.processed <= cal.valuation_day]
    tx["order"] = tx.kind.map({"New Business": 0, "Renewal": 0, "Endorsement": 1, "Cancellation": 2, "Reinstatement": 3})
    tx = tx.sort_values(["processed", "term", "day", "order"], kind="stable").reset_index(drop=True)
    pol = t.pol.reindex(tx.term).to_numpy()
    tx["amount"] = tx.amount.round(2) + 0.0
    change = tx.kind.isin(["Endorsement", "Cancellation"]).to_numpy()
    small = change & ~tx.lapse.to_numpy() & (tx.amount.abs().to_numpy() < C.PREMIUM_WAIVER_UNDER)
    tx["waived"] = np.where(small, tx.amount.to_numpy(), 0.0)
    tx["amount"] = np.where(small, 0.0, tx.amount.to_numpy())
    if settle is not None and len(settle):
        left = np.where((tx.kind.to_numpy() == "Cancellation") & ~tx.lapse.to_numpy(), tx.term.map(settle).fillna(0.0).to_numpy(), 0.0)
        tx["amount"] = (tx.amount.to_numpy() - left).round(2) + 0.0
        tx["waived"] = (tx.waived.to_numpy() + left).round(2) + 0.0
    if crumbs is not None and len(crumbs):
        key = pd.MultiIndex.from_arrays([tx.term.to_numpy(), tx.day.to_numpy()])
        left = np.where(tx.kind.to_numpy() == "Endorsement", crumbs.reindex(key).fillna(0.0).to_numpy(), 0.0)
        tx["amount"] = (tx.amount.to_numpy() - left).round(2) + 0.0
        tx["waived"] = (tx.waived.to_numpy() + left).round(2) + 0.0
    # commission: the agency's rate for new business on a policy's first term and its renewal rate afterwards,
    # on every transaction of the term (so a return premium takes its commission back); direct business pays none
    ag = agencies.set_index("agency_id").reindex(policies.agency_id.to_numpy()[pol])
    rate = np.where(t.new_business.reindex(tx.term).to_numpy(), ag.commission_new.to_numpy(), ag.commission_renewal.to_numpy())
    table = pd.DataFrame({
        "transaction_id": np.arange(1, len(tx) + 1), "policy_id": polno(pol), "policy_term_id": tx.term + 1,
        "transaction_type": tx.kind, "effective_date": D(tx.day), "processed_date": D(tx.processed),
        "change_reason": tx.reason, "written_premium": tx.amount, "waived_premium": tx.waived + 0.0,
        "commission_rate_pct": np.round(rate * 100, 1), "commission_amount": np.round(tx.amount * rate, 2) + 0.0})
    return table, tx[["term", "kind", "day", "processed", "amount", "lapse"]]


def _communications(cfg, cal, pol, terms, rows, claims, cg, veh, offers, notices, D, polno, ledger=None, unclaimed=None,
                    transfers=None) -> pd.DataFrame:
    """Customer contacts tied to real events in the data (welcome kits, renewals, billing, claims). `notices` are
    the notices billing sent (billing._notices: term, day, purpose); `ledger` the premium transactions as booked
    (term, kind, day, processed): a change is confirmed, and a cancellation, when it is booked. `unclaimed`: the
    notices to insureds whose claim cheque is about to be reported as unclaimed property (payments.details: claim_id,
    day). `transfers`: the policies the pre-renewal review moved to another of the group's companies (simulate.
    _renewal_review: pol, day), each told in a notice of transfer on its review day."""
    # each draw is keyed to its policy, or to the contact itself (purpose, policy, day: refdata.keyed), so a contact
    # added later (a notice for a later bill, say) leaves how the others were made as it was
    key = lambda name, *k: refdata.keyed(cfg.seed, "communications:" + name, *k)
    V = cal.valuation_day
    paperless = key("paperless", np.arange(len(pol))) < 0.62
    parts = []

    def add(p, day, purpose, digital_ok=True, phone=0.0, by=None):
        """`by`: the day by which the contact must reach the customer (a revised renewal offer: the renewal date)."""
        p, day = np.asarray(p), np.asarray(day)
        u = key(purpose, p, day)
        kind = np.where(u < phone, "Phone Call", np.where(paperless[p] & digital_ok, "Email", "Written Letter"))
        parts.append(pd.DataFrame(dict(pol=p, day=day, kind=kind, purpose=purpose,
                                       by=np.full(len(p), np.inf) if by is None else np.asarray(by, dtype=float))))

    nb = terms[terms.new_business]
    add(nb.pol, nb.s, "New Business Welcome")
    # every renewal offer, taken up or not; a company non-renewal gets a notice instead
    sent = offers[~offers.company]
    add(sent.pol, sent.offer_day, "Renewal Offer")
    nr = offers[offers.company]
    add(nr.pol, nr.offer_day, "Notice of Non-Renewal", digital_ok=False)
    rr = offers[offers.revised_day >= 0]
    add(rr.pol, rr.revised_day, "Revised Renewal Offer", by=rr.eff)
    term_pol = terms.set_index("term").pol
    for purpose, kw in (("Past Due Notice", dict(phone=0.15)), ("Notice of Cancellation", dict(digital_ok=False)),
                        ("Returned Payment Notice", {})):
        g = notices[notices.purpose == purpose]
        add(term_pol.reindex(g.term).to_numpy(), g.day.to_numpy(), purpose, **kw)
    npay = terms[terms.cancel_reason == "Non-Payment"]
    add(npay.pol, npay.cancel_day, "Cancellation for Non-Payment", digital_ok=False)
    if "lapse_day" in terms:           # cancelled for non-payment, then reinstated when the past-due amount was paid
        back = terms[terms.lapse_day >= 0]
        add(back.pol, back.lapse_day, "Cancellation for Non-Payment", digital_ok=False)
        add(back.pol, back.reinstate_day, "Reinstatement Notice")
    uw = terms[terms.cancel_reason == "Underwriting"]
    add(uw.pol, cal.prev_business(uw.cancel_day.to_numpy() - C.UW_NOTICE_DAYS), "Notice of Cancellation", digital_ok=False)
    other = terms[(terms.cancel_day >= 0) & (terms.cancel_reason != "Non-Payment")]
    if ledger is not None:
        # every cancellation and every endorsement (a mid-term change re-rating the policy, a car taken off after a
        # loss) is confirmed when it is booked
        booked = ledger[(ledger.kind == "Cancellation") & ~ledger.lapse].groupby("term").processed.min()
        # (one letter a day for a policy: an expiring term and the renewal after it cancelled together, once a write-off
        # reported after the renewal date ended the policy, are confirmed once)
        cc = pd.DataFrame({"pol": other.pol.to_numpy(),
                           "day": np.maximum(other.cancel_day.to_numpy(), booked.reindex(other.term).fillna(-1).to_numpy().astype(np.int64))}).drop_duplicates()
        add(cc.pol, cc.day, "Cancellation Confirmation")
        en = ledger[ledger.kind == "Endorsement"][["term", "processed"]].drop_duplicates()
        changes = pd.DataFrame({"pol": term_pol.reindex(en.term).to_numpy(), "day": en.processed.to_numpy()}).drop_duplicates()
    else:
        add(other.pol, other.cancel_day, "Cancellation Confirmation")
        term_start = terms.set_index("term").s.reindex(rows.term).to_numpy()
        changes = rows.loc[rows.s.to_numpy() > term_start, ["pol", "s"]].rename(columns={"s": "day"}).drop_duplicates()
    add(changes.pol, changes.day, "Policy Change Confirmation")
    add(claims.pol, claims.report_day, "Claim Acknowledgment", phone=0.45)
    closed = ~cg.open.to_numpy()
    add(claims.pol[closed], cg.close_day.to_numpy()[closed], "Claim Closure Notice", phone=0.10)
    if unclaimed is not None and len(unclaimed):
        add(claims.pol.to_numpy()[unclaimed.claim_id.to_numpy() - 1], unclaimed.day.to_numpy(), "Unclaimed Property Notice", digital_ok=False)
    if transfers is not None and len(transfers):
        # a policy the pre-renewal review moves to another of the group's companies is told in writing on the review
        # day, a business day at least 60 days before the renewal date (215 ILCS 5/143.11b): a letter, as the other
        # statutory notices are, whatever then becomes of the renewal
        add(transfers.pol.to_numpy(), transfers.day.to_numpy(), "Notice of Transfer", digital_ok=False)

    c = pd.concat(parts, ignore_index=True)
    # a policy that ended with its insured's death writes to the estate: from the cancellation on, every contact
    # is a letter, and there is no notice of cancellation or change confirmation for a policy that has ended
    dead = terms[terms.cancel_reason == "Insured Deceased"].groupby("pol").cancel_day.max()
    since_of = lambda pol: np.nan_to_num(dead.reindex(pol).to_numpy().astype(float), nan=np.inf)
    # letters go out, and staff call, on business days (calls on Saturdays too, but not on a Saturday holiday);
    # email is sent any day
    day = c.day.to_numpy()
    calls_on = lambda d: cal.is_business(d) | ((cal.weekday(d) == 5) & ~cal.is_holiday(d))
    call = day.copy()
    for _ in range(7):                  # the first day from `day` on which staff call (a holiday Friday: the Saturday)
        wait = ~calls_on(call)
        if not wait.any():
            break
        call = np.where(wait, call + 1, call)
    c["day"] = np.where(c.kind == "Written Letter", cal.next_business(day), np.where(c.kind == "Phone Call", call, day))
    # a revised renewal offer reaches the customer by the renewal date: one the post would get there only after it (a
    # change on a weekend just before it) is phoned through on a day staff call; one not even a call can get there in
    # time (a change on the renewal date itself, a Sunday) is not sent: the renewal is issued as revised
    by = c.by.to_numpy()
    over = c.day.to_numpy() > by
    c["kind"] = np.where(over & (call <= by), "Phone Call", c.kind)
    c["day"] = np.where(over & (call <= by), call, c.day.to_numpy())
    c = c[~(over & (call > by))].reset_index(drop=True)
    late = c.day.to_numpy() >= since_of(c.pol.to_numpy())
    c["kind"] = np.where(late, "Written Letter", c.kind)
    c["day"] = np.where(late, cal.next_business(c.day.to_numpy()), c.day.to_numpy())
    # once a policy has been cancelled there is no change to confirm and nothing to chase or warn of: no change
    # confirmation, past-due notice or notice of cancellation from the day the cancellation is on the books (a
    # cancellation backdated to a write-off is booked once the claim is reported: what was sent before then stands)
    gone = terms[terms.cancel_day >= 0]
    when = gone.cancel_day.to_numpy()
    if ledger is not None:
        booked = ledger[(ledger.kind == "Cancellation") & ~ledger.lapse].groupby("term").processed.min()
        # (an insured's death ends the household's policy that day: from then on there is only the estate, above)
        when = np.where(gone.cancel_reason.to_numpy() == "Insured Deceased", when,
                        np.maximum(when, booked.reindex(gone.term).fillna(-1).to_numpy().astype(np.int64)))
    ended = pd.Series(when, index=gone.pol.to_numpy()).groupby(level=0).max()
    end_of = np.nan_to_num(ended.reindex(c.pol.to_numpy()).to_numpy().astype(float), nan=np.inf)
    moot = (c.day.to_numpy() >= end_of) & c.purpose.isin(["Notice of Cancellation", "Policy Change Confirmation",
                                                          "Past Due Notice"]).to_numpy()
    # a policy that was not renewed has no cover to cancel from the day it expired (billing._notices: a bill still
    # unpaid then gets its past-due notice, but no notice of cancellation)
    last = terms.sort_values(["pol", "s"], kind="stable").groupby("pol").tail(1)
    lapsed = last[last.cancel_day.to_numpy() < 0].set_index("pol").e
    lapsed_of = np.nan_to_num(lapsed.reindex(c.pol.to_numpy()).to_numpy().astype(float), nan=np.inf)
    moot |= (c.day.to_numpy() >= lapsed_of) & (c.purpose == "Notice of Cancellation").to_numpy()
    c = c[~moot]
    c = c[(c.day >= 0) & (c.day <= V)].sort_values(["day", "pol", "purpose"], kind="stable").reset_index(drop=True)
    return pd.DataFrame({"contact_id": [f"CM{i:07d}" for i in range(1, len(c) + 1)], "contact_method": c.kind,
                         "policy_id": polno(c.pol), "contact_date": D(c.day), "purpose": c.purpose})


# Producers leave, and their books pass to colleagues (_departures). Nothing public gives producer turnover at agencies
# of this size, and the book has too few producers to tell these figures apart from others near them.
PRODUCER_ANNUAL_DEPARTURE = 0.05    # ASSUMED: the chance that a producer other than the agency's principal leaves in a year
PRODUCER_MIN_TENURE_DAYS = 90       # ASSUMED: nobody leaves in their first three months at an agency
BOOK_TO_ONE_COLLEAGUE = 0.70        # ASSUMED: the share of departures whose whole book passes to one colleague; the rest
                                    # are split, policy by policy, among the colleagues working at the agency that day
NEVER = np.iinfo(np.int64).max      # no such day (days before the start are negative, so -1 is a day). Compare, never add


def _producers(cfg, ref, agencies: pd.DataFrame, appointed_day, pol: pd.DataFrame, inception,
               terms: pd.DataFrame) -> tuple[pd.DataFrame, np.ndarray, pd.DataFrame]:
    """The producers (licensed agents) who work at each agency, the one who services each policy now (-1 for direct
    business, which has none) and who serviced it from when (_departures). Bigger agencies have more, hired over the
    agency's life (its principal from the appointment); a few write most of an agency's business, each only policies
    written while they worked there."""
    R = stream(cfg.seed, "producers")
    count = pol.groupby("agency_id").size().reindex(agencies.agency_id).fillna(0).to_numpy()
    agent = (agencies.channel != "Direct").to_numpy()
    n = np.where(agent, 1 + np.minimum(count // 200, 11), 0).astype(int)
    a = np.repeat(np.arange(len(agencies)), n)
    zi = agencies.zi.to_numpy()[a].clip(0)
    ns = ref.names
    group = ns.draw_group(R, ns.zip_mix(ref.zips.iloc[zi]))
    male = R.random(len(a)) < 0.5
    appointed = np.asarray(appointed_day)[a]
    first_of_agency = np.r_[True, a[1:] != a[:-1]]
    # (hired while the agency held its appointment: before the valuation date, and before any termination)
    ends = agencies.terminated_day.to_numpy()[a] if "terminated_day" in agencies else np.full(len(a), population.NO_TERMINATION)
    life = np.maximum(np.minimum(ref.cal.valuation_day - 60, ends - 1) - appointed, 0)
    start = np.where(first_of_agency, appointed, ref.cal.next_business(appointed + np.floor(R.random(len(a)) * life).astype(np.int64)))
    # an agency's first producer is its principal, whose name the agency often carries
    prod = pd.DataFrame(dict(producer=np.arange(len(a)), agency_id=agencies.agency_id.to_numpy()[a],
                             first_name=np.where(first_of_agency, agencies.principal_first.to_numpy()[a],
                                                 ns.first_name(R, group, male, 1960 + R.integers(0, 35, len(a)))),
                             last_name=np.where(first_of_agency, agencies.principal_last.to_numpy()[a], ns.surname(R, group)),
                             start=start, weight=np.exp(R.normal(0, 0.8, len(a)))))
    out = np.full(len(pol), -1)
    by_agency = pol.agency_id.to_numpy()
    inception = np.asarray(inception)
    for aid, g in prod.groupby("agency_id"):
        m = np.flatnonzero(by_agency == aid)
        g = g.sort_values("start", kind="stable")
        on = np.maximum(np.searchsorted(g.start.to_numpy(), inception[m], side="right"), 1)    # producers working then
        cw = np.cumsum(g.weight.to_numpy())
        pick = np.minimum(np.searchsorted(cw, R.random(len(m)) * cw[on - 1], side="right"), on - 1)
        out[m] = g.producer.to_numpy()[pick]
    return _departures(cfg, ref.cal, prod, out, pol, inception, terms)


def _departures(cfg, cal, prod: pd.DataFrame, wrote: np.ndarray, pol: pd.DataFrame, inception,
                terms: pd.DataFrame) -> tuple[pd.DataFrame, np.ndarray, pd.DataFrame]:
    """Producers leave, and the policies they service pass to colleagues.

    `prod` and `wrote` are _producers' own draws: the producers, and the one who would have written each policy had
    nobody ever left. Each producer but the agency's principal (its first, who never leaves, so an agency always has
    someone working) has the same chance of leaving in any year of their career, from their start and so before the
    extract as well as in it; a departure after the valuation date is not known. A producer works from `start` up
    to, not including, `end` (as an employee's termination date: from that day they write and service nothing). A
    policy that would have been written by someone who had left by its inception was written by a colleague working
    there that day instead. On the day a producer leaves, the policies they service that are in force that day go to
    colleagues working at the agency that day: the whole book to one of them, or split policy by policy, each chosen
    by the weight they write business with. In force is judged from the policy's terms as they stand on the valuation
    date. A policy whose cover had ended by then stays with the producer who last serviced it.

    The draws come from their own stream, after _producers', so producers' names and start dates, and the producer
    of every policy written while that producer worked there, are what they were before producers could leave.

    Returns (the producers with `end`, NEVER for those still there; the producer servicing each policy now, or when
    its cover ended, -1 for direct business; one row per policy and producer who serviced it, in the order the
    assignments were made: pol, producer, day (from), until (the next assignment's day, or NEVER) and reason)."""
    R = stream(cfg.seed, "producer departures")
    V = cal.valuation_day
    start, weight, agency = prod.start.to_numpy().astype(np.int64), prod.weight.to_numpy(), prod.agency_id.to_numpy()
    principal = ~prod.duplicated("agency_id").to_numpy()
    stay = PRODUCER_MIN_TENURE_DAYS + R.exponential(-365.25 / np.log(1 - PRODUCER_ANNUAL_DEPARTURE), len(prod))
    leave = cal.next_business(np.minimum(start + np.ceil(stay).astype(np.int64), V + 1))      # staff leave on business days
    end = np.where(~principal & (leave <= V), leave, NEVER)

    # who wrote each policy: the producer _producers drew, unless they had left by its inception
    inception, by_agency = np.asarray(inception).astype(np.int64), pol.agency_id.to_numpy()
    wrote = np.asarray(wrote).copy()
    gone = (wrote >= 0) & (inception >= end[wrote.clip(0)])
    for aid, g in prod[prod.agency_id.isin(np.unique(by_agency[gone]))].groupby("agency_id"):
        m, i = np.flatnonzero(gone & (by_agency == aid)), g.producer.to_numpy()
        working = (start[i] <= inception[m, None]) & (inception[m, None] < end[i])          # the principal at least
        cw = np.cumsum(working * weight[i], axis=1)
        wrote[m] = i[np.argmax(cw > R.random(len(m))[:, None] * cw[:, -1:], axis=1)]

    # the day each policy's cover ended, from its terms: its first cancellation (a renewal issued and then cancelled
    # from its first day comes after it), else the expiry of a last term that was not renewed; NEVER while in force
    over = np.full(len(pol), NEVER)
    last = terms.sort_values(["pol", "s"], kind="stable").groupby("pol").tail(1)
    over[last.pol.to_numpy()] = np.where(last.nonrenewal_reason.to_numpy() != "", last.e.to_numpy(), NEVER)
    cancelled = terms[terms.cancel_day.to_numpy() >= 0]
    np.minimum.at(over, cancelled.pol.to_numpy(), cancelled.cancel_day.to_numpy())

    servicer, moves = wrote.copy(), []
    leavers = np.flatnonzero(end != NEVER)
    for x in leavers[np.lexsort((leavers, end[leavers]))]:                 # in the order they left
        day = end[x]
        book = np.flatnonzero((servicer == x) & (over > day))             # in force that day (and written before it)
        mates = np.flatnonzero((agency == agency[x]) & (start <= day) & (end > day))
        whole, one = R.random(2)
        if len(book) == 0:
            continue
        cw = np.cumsum(weight[mates])
        u = np.full(len(book), one) if whole < BOOK_TO_ONE_COLLEAGUE else R.random(len(book))
        to = mates[np.minimum(np.searchsorted(cw, u * cw[-1], side="right"), len(mates) - 1)]
        servicer[book] = to
        moves.append(pd.DataFrame({"pol": book, "producer": to, "day": day, "reason": "Book Transfer"}))

    sold = np.flatnonzero(wrote >= 0)
    h = pd.concat([pd.DataFrame({"pol": sold, "producer": wrote[sold], "day": inception[sold], "reason": "Wrote the Policy"})]
                  + moves, ignore_index=True).sort_values(["pol", "day"], kind="stable")
    same = np.r_[h.pol.to_numpy()[1:] == h.pol.to_numpy()[:-1], False][:len(h)]      # the policy's next row follows
    h["until"] = np.where(same, np.r_[h.day.to_numpy()[1:], NEVER][:len(h)], NEVER)
    return prod.assign(end=end), servicer, h.sort_values(["day", "pol"], kind="stable").reset_index(drop=True)


def _employee_table(emp: pd.DataFrame, desks: pd.DataFrame, V: int, D) -> pd.DataFrame:
    """Claims staff as the personnel file shows them: people hired by the valuation date, with their desk's office,
    title and payment authority, and the supervisor they report (or last reported) to."""
    e = emp[emp.start <= V].reset_index(drop=True)
    roster = payments.Roster(emp, desks)
    last = np.where(e.end >= 0, np.minimum(e.end - 1, V), V)
    sup_desk = roster.supervisor.reindex(e.office.where(e.office > 0, 1)).to_numpy()
    sup = roster.holder(sup_desk, last)
    mgr = roster.holder(np.full(len(e), roster.manager), last)
    boss = np.where(e.title.str.contains("Adjuster") & (sup >= 0), sup, mgr)
    boss = np.where(e.title == "Claims Manager", -1, boss)
    ended = (e.end >= 0) & (e.end <= V)
    return pd.DataFrame({
        "employee_id": e.emp + 1, "employee_number": e.number, "first_name": e.first_name, "last_name": e.last_name,
        "job_title": e.title, "claim_office_id": pd.array(np.where(e.office > 0, e.office, pd.NA), dtype="Int64"),
        "hire_date": D(e.start.to_numpy()), "termination_date": np.where(ended, D(e.end.clip(0).to_numpy()), ""),
        "payment_authority": e.authority.astype(int),
        "supervisor_employee_id": pd.array(np.where(boss >= 0, boss + 1, pd.NA), dtype="Int64")})


def _vendor_table(v: pd.DataFrame) -> pd.DataFrame:
    return pd.DataFrame({"vendor_id": v.vendor + 1, "vendor_number": v.number, "vendor_name": v.name, "vendor_type": v.vendor_type,
                         "city": v.city, "state": v.state, "zip_code": v.zip, "in_network": YN[v.network.astype(int)]})


def _billing_tables(inv: pd.DataFrame, rec: pd.DataFrame, terms: pd.DataFrame, D, polno) -> tuple[pd.DataFrame, pd.DataFrame]:
    """The bills and the cash as tables (billing.build)."""
    pol = terms.set_index("term").pol
    money = lambda cents: np.round(np.asarray(cents) / 100, 2)
    invoice = pd.DataFrame({
        "invoice_id": inv.invoice + 1, "invoice_number": inv.number, "policy_id": polno(pol.reindex(inv.term).to_numpy()),
        "policy_term_id": inv.term + 1, "invoice_type": inv.kind,
        "installment_number": pd.array(np.where(inv.inst > 0, inv.inst, pd.NA), dtype="Int64"),
        "issue_date": D(inv.issue.to_numpy()), "due_date": D(inv.due.to_numpy()), "premium_amount": money(inv.prem),
        "installment_fee": money(inv.fee), "late_fee": money(inv.late_fee), "amount_due": money(inv.total),
        "invoice_status": inv.status, "paid_date": _any_date(inv.paid_day.to_numpy(), D),
        "write_off_date": _any_date(inv.write_off.to_numpy(), D)})
    receipt = pd.DataFrame({
        "receipt_id": rec.receipt + 1, "policy_id": polno(pol.reindex(rec.term).to_numpy()), "policy_term_id": rec.term + 1,
        "invoice_id": pd.array(np.where(rec.invoice >= 0, rec.invoice + 1, pd.NA), dtype="Int64"),
        "receipt_date": D(rec.day.to_numpy()), "receipt_type": rec.kind, "payment_method": rec.method, "amount": money(rec.cents)})
    return invoice, receipt


def _any_date(day: np.ndarray, D, none: int = billing.NO_DAY) -> np.ndarray:
    """Dates for day numbers that may fall before the start (negative); `none` marks no date."""
    out = np.full(len(day), "", dtype=object)
    m = day != none
    out[m] = D(day[m])
    return out


def write(tables: dict, key: dict, plan, cfg: C.Config) -> None:
    """The tables, the answer key and the rating plan (pipeline.generate adds run_summary.json, which records the
    files' hashes)."""
    out = Path(cfg.out_dir)
    (out / "answer_key").mkdir(parents=True, exist_ok=True)
    for name, df in tables.items():
        df.to_csv(out / f"{name}.csv", index=False, lineterminator="\n")
    for name, df in key.items():
        df.to_csv(out / "answer_key" / f"{name}.csv", index=False, lineterminator="\n")
    (out / "answer_key" / "rating_plan.json").write_text(json.dumps(rating.to_json(plan), indent=1) + "\n")
