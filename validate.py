#!/usr/bin/env python3
"""Check a generated dataset against its calibration targets and for internal consistency.

    python validate.py [--out output]

Reads only the CSV files, exactly as a user of the data would. Exits non-zero if an
integrity check fails or a calibrated figure falls outside its tolerance band.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

# The generator's own tuning bands: paid claim frequency per 100 earned car-years and average paid loss
# over the whole extract, every deductible and cause, loss only. They keep the book stable from seed to
# seed. They are NOT on the published benchmark's definitions; that comparison is BENCHMARK below.
TARGETS = {
    "BI":   dict(freq=(0.70, 1.15), sev=(20_000, 30_000)),
    "PD":   dict(freq=(2.40, 3.40), sev=(5_800, 7_400)),
    "COLL": dict(freq=(4.00, 6.20), sev=(5_400, 7_400)),
    "COMP": dict(freq=(4.60, 6.80), sev=(2_200, 3_400)),
}
# Triple-I / ISO "Private Passenger Auto Insurance Losses, 2015-2024" (national; source: ISO, a Verisk
# business): (claims per 100 earned car years, claim severity) by calendar year. Its footnotes define the
# figures: paid claims, all limits combined; bodily injury and property damage severity include loss
# adjustment expenses; collision and comprehensive are for coverage with a $500 deductible; comprehensive
# excludes wind and water losses and includes glass; some states are excluded (Massachusetts throughout,
# most no-fault states for bodily injury, Michigan and New Jersey for property damage).
# The table does not say whether salvage and subrogation come off physical damage payments. They are taken
# off here (ASSUMED), for two reasons. Insurers report recoveries to statistical agents as negative paid
# losses. And Verisk's own report on the same data (2024 Executive Insights: Personal Auto) puts collision
# severity at a $500 deductible at $6,951 for the year to March 2024 with salvage and subrogation offsetting
# 24% of collision payments (10.1% and 14.0%), which leaves about the $5,500 this table shows; that report's
# figures are developed accident-year ones, so the match is not exact. On this reading payments before
# recoveries, loss ratios and Illinois' average premiums (ILLINOIS below) are consistent with each other.
BENCHMARK = {
    "BI":   {2022: (0.70, 24_681), 2023: (0.78, 26_178), 2024: (0.80, 28_278)},
    "PD":   {2022: (2.54, 6_024), 2023: (2.59, 6_554), 2024: (2.50, 6_770)},
    "COLL": {2022: (4.48, 5_377), 2023: (4.48, 5_521), 2024: (4.16, 5_489)},
    "COMP": {2022: (3.78, 2_175), 2023: (4.08, 2_305), 2024: (3.95, 2_306)},
}
BENCHMARK_DEDUCTIBLE = 500
# NAIC Auto Insurance Database, average premium supplement (2024 edition), Illinois: average premium per
# insured car-year of each coverage, and (2023) the share of liability car-years that carry collision and
# comprehensive. The book is the Chicago area, not the state, and one carrier, so the bands are wide.
ILLINOIS = {"liability": {2022: 524.36, 2023: 597.70, 2024: 649.14}, "collision": {2022: 384.29, 2023: 440.06, 2024: 473.00},
            "comprehensive": {2022: 171.50, 2023: 218.89, 2024: 260.75}}
ILLINOIS_TAKE_UP = {"collision": 0.826, "comprehensive": 0.875}
ILLINOIS_PREMIUM_BAND = {"liability": (0.90, 1.30), "collision": (0.80, 1.20), "comprehensive": (0.75, 1.20)}
ILLINOIS_TAKE_UP_BAND = (-0.04, 0.04)     # difference from the state's share
WIND_AND_WATER = ["WEATHER", "FLOOD", "HAIL_CAT", "WIND_CAT", "FLOOD_CAT"]
# Bands for the like-for-like comparison, as a ratio to the national figure. Frequency is allowed to run
# above national because the book is urban; severity should sit near it. The first calendar year is shown
# but not held to a band for bodily injury: with no claims from before the warm-up year, its payments are too few.
BENCHMARK_FREQ_BAND = (0.85, 1.45)
BENCHMARK_SEV_BAND = (0.85, 1.15)
TOWING_LIMIT = 100                      # towing and labor pays up to this per claim
MAX_SALES_TAX_RATE, TITLE_FEES = 0.0725, 190.0   # sales tax and title fees reimbursed on a total loss (config.TOTAL_LOSS_TAX)
STALE_CHECK_ROWS = ["Void", "Reissue", "Unclaimed Property Remittance"]   # what a stale check's follow-up adds (payments.py)
STALE_REISSUE_MIN, STALE_DAYS_MAX = 250.0, 215     # a stale check of this much is reissued within this many days of issue
UNCLAIMED_YEARS, UNCLAIMED_NOTICE_MIN = 3, 50.0     # 765 ILCS 1026: presumed abandoned after three years; notice from $50
MIN_CLAIM_PAYMENT = 25.00                           # no loss payment is smaller (config.MIN_CLAIM_PAYMENT)
REINSTATEMENT_FEE = 25.00                           # on the missed bill of a reinstated policy (config.REINSTATEMENT)
# the insured's collision deductible passed on out of a subrogation recovery (claims.DEDUCTIBLE_REIMBURSEMENT; 215 ILCS 5/143b)
DEDUCTIBLE_REIMBURSEMENT = "Deductible Reimbursement"
OFF_ROAD_CAUSES = ["AF_MV", "AF_SV", "NAF", "ANIMAL"]   # losses a car in the shop cannot have (config.OFF_ROAD_PERILS)
UMPD_LIMIT, UMPD_DEDUCTIBLE = 15_000, 250           # uninsured motorist property damage (215 ILCS 5/143a(2); config.UMPD)
# Assumptions the generator makes about what it added from docs/limitations.md (config.ROADSIDE, UMPD, EXCLUDED),
# held to a band around each: roadside assistance calls a year per 100 cars with towing cover (about 8), the share of
# car-years without collision that carry uninsured motorist property damage (35%), and the share of policies that
# list an excluded driver (2%)
ROADSIDE_BAND = (6.5, 9.5)
UMPD_TAKE_UP_BAND = (0.25, 0.45)
EXCLUDED_SHARE_BAND = (0.012, 0.030)
# Loan/lease gap cover (config.GAP_*): it pays the lender what the loan or lease balance exceeds the car's value by, up
# to this share of the value, and costs this share of the car's collision and comprehensive premiums
GAP_MAX_SHARE, GAP_PREMIUM_LOAD = 0.25, 0.06
PLATE_FORMAT = r"[A-Z]{2} \d{5}|[A-Z]\d{2} \d{4}"     # Illinois passenger plates: AB 12345, and the older A12 3456
LOAN_TERMS = {"Financed": [36, 48, 60, 72, 84], "Leased": [24, 36, 39, 48]}      # months (config.LOAN_TERM_P, LEASE_TERM_P)
# the longest loan term (months) lenders write on a car this many years after its model year went on sale, and the
# smallest loan they write (config.LOAN_MAX_TERM_BY_AGE, LOAN_MIN_AMOUNT)
LOAN_MAX_TERM_BY_AGE = {0: 84, 5: 72, 8: 60, 10: 48, 13: 36}
LOAN_MIN_AMOUNT = 5_000
LOAN_APR_PCT = (1.9, 24.0)                          # config.LOAN_APR: the lowest and highest annual rate
ODOMETER_MOST_PER_YEAR = 20_000                     # no car joins with more miles for each year since its model year went on
                                                    # sale (twice config.MILEAGE_NORM, rounded up)
MAILED_ELSEWHERE_BAND = (0.015, 0.045)              # share of policies whose mailing ZIP is not the garaging one (3% assumed)
WAIVER_UNDER = 5.00                                 # an additional or return premium under this is waived (config.PREMIUM_WAIVER_UNDER)
CANCEL_KEYING_MAX_DAYS = 10                         # staff key a cancellation at most this many days after it takes effect,
                                                    # then on a business day (config.CANCEL_KEYING_MAX_DAYS)
RENEWAL_DUE_DAYS = 10                               # a renewal's first bill, issued on the renewal date, is due this many
                                                    # days later (billing.RENEWAL_DUE_DAYS)
PAID_IN_FULL_LATEST_DAYS = 6                        # a household paying in full pays within this many days of the due date,
                                                    # before a notice of cancellation would go (billing.NOTICE_DAYS)
NONPAY_NOTICE_DAYS = 10                             # a notice of cancellation for non-payment is mailed at least this many
                                                    # days before the cancellation takes effect (215 ILCS 5/143.15)


# Cars bought and the fleet in force (integrity_audit_v1118_vehicles). A car bought new joins with at most delivery
# miles (config.DELIVERY_MILES). About a quarter of the cars households buy are new (config.NEW_PURCHASE; Cox
# Automotive's 2024 retail sales: 13.1 million new, 37.4 million used); each of the two latest full model years is
# about 5% to 6% of the cars in force (new cars come in at about 5% of the fleet a year; config.FLEET_AGE); the mean
# age of the cars in force (calendar year less model year) and the share ten or more years old stay in the range of
# Chicago's crash fleet 2021-25 (City of Chicago Traffic Crashes - Vehicles: 8.9 to 9.8 years, 41% to 48%). A
# household handing back a lease takes a new car at least four times in five, and leases it about half the time
# (config.LEASE_RETURN_REPLACEMENT); the share of car-years on a lease falls by at most half a point, or rises by at
# most 0.3, from the extract's first full year to its last (it drifts down a little across seeds, as leasing did:
# leases fell from about three in ten new-vehicle financings before 2020 to about two in ten in 2023, Experian's State
# of the Automotive Finance Market). A telematics trip gets longer as a car is driven more (the correlation of log trip
# length with log annualized miles over scored periods), and few periods average more than 8 trips a day.
DELIVERY_MILES_MOST = 150
NEW_PURCHASE_SHARE_BAND = (0.20, 0.35)
LATEST_MODEL_YEAR_SHARE_BAND = (0.04, 0.07)
FLEET_MEAN_AGE_BAND = (8.9, 9.8)
FLEET_TEN_PLUS_BAND = (0.41, 0.48)
LESSEE_NEW_BAND, LESSEE_LEASED_BAND = (0.80, 1.00), (0.40, 0.70)
LEASE_SHARE_DRIFT_BAND = (-0.5, 0.3)
TRIP_LENGTH_CORR_BAND = (0.40, 1.00)
TRIPS_PER_DAY_P99_BAND = (2.0, 8.0)

# Each full accident year's actual loss ratio against its expected one (answer key): the claims simulated are
# consistent with their expectation, give or take claim luck. Calibration itself is held by the expected loss
# ratio against industry (below). A year of the default book has about 250 paid bodily injury claims, whose
# total alone varies by 1.5 to 3 loss-ratio points (one standard deviation; scripts/readme_figures.py). The
# answer key's expected losses exclude catastrophes, so the actual ratio is taken without them. (This replaced
# an absolute band of 52% to 88% on the actual ratio, which mixed calibration with luck.)
ACTUAL_TO_EXPECTED_BAND = (0.85, 1.15)
OVERALL_LOSS_RATIO_BAND = (0.62, 0.76)
# Expected (noise-free, from the answer key) loss ratio by accident year plus the year's catastrophe losses
# (which industry figures include and the answer key's expected losses leave out), against industry pure loss
# ratios (incurred losses excluding LAE / earned premium, direct). US private auto: 80.2% (2022, APCIA), 75.4% (2023),
# 66.1% (2024) and 61.5% (2025) (S&P Global); Illinois: 79.6%, 72.8%, 63.4% and 60.1% (Illinois DOI market
# share reports). Bands are about +/-5 points around those figures.
INDUSTRY_LOSS_RATIO_BAND = {2022: (0.74, 0.85), 2023: (0.68, 0.80), 2024: (0.59, 0.70), 2025: (0.55, 0.67)}


def standing_cancellations(ledger: pd.DataFrame) -> pd.DataFrame:
    """The cancellations that stand: not one reversed by a reinstatement of the same term effective the same day (a
    household cancelled for non-payment that paid what was past due)."""
    can = ledger[ledger["transaction_type"] == "Cancellation"]
    back = ledger[ledger["transaction_type"] == "Reinstatement"]
    if len(back) == 0:
        return can
    reversed_ = pd.MultiIndex.from_frame(can[["policy_term_id", "effective_date"]]).isin(
        pd.MultiIndex.from_frame(back[["policy_term_id", "effective_date"]]))
    return can[~reversed_]


def completed_age(on, born) -> np.ndarray:
    """Whole years completed on dates `on` since dates `born` (YYYY-MM-DD text or dates): an age goes up on the
    birthday, and a 29 February birthday is reached on 1 March in a common year."""
    on, born = pd.to_datetime(pd.Series(np.asarray(on))), pd.to_datetime(pd.Series(np.asarray(born)))
    before = (on.dt.month < born.dt.month) | ((on.dt.month == born.dt.month) & (on.dt.day < born.dt.day))
    return (on.dt.year - born.dt.year - before.astype(int)).to_numpy()


def completed_months(since, on) -> np.ndarray:
    """Whole calendar months completed on dates `on` since dates `since` (a month is completed on the same day of the
    month, or on the 1st of the next when that month is shorter); NaN where either date is missing. An event is in
    "the n months preceding" a date when fewer than n are completed."""
    on, since = pd.to_datetime(pd.Series(np.asarray(on))), pd.to_datetime(pd.Series(np.asarray(since)))
    m = (on.dt.year - since.dt.year) * 12 + (on.dt.month - since.dt.month) - (on.dt.day < since.dt.day).astype(float)
    return m.where(on.notna() & since.notna()).to_numpy()


CLASS_AGES = {"16-17": (16, 17), "18-20": (18, 20), "21-24": (21, 24), "25-29": (25, 29), "30-39": (30, 39),
              "40-49": (40, 49), "50-64": (50, 64), "65-74": (65, 74), "75+": (75, 200)}


def load(out: Path) -> dict:
    """Every table of an output folder, read exactly as a user of the data would read the CSV files."""
    read = lambda f: pd.read_csv(f, keep_default_na=False, na_values=[""], low_memory=False, dtype={"zip_code": str, "mailing_zip_code": str, "change_reason": str})
    return {f.stem: read(f) for f in sorted(Path(out).glob("*.csv"))}


def rebuild(t: dict, start, valuation) -> dict:
    """Add back the totals the tables leave to their users, worked out from the records they hold, so the checks
    below can use them. The tables keep what an insurer's systems record (payments, reserve changes, premium
    transactions, coverage dates) and leave out what an analyst totals from them; this is how:

    * a feature's paid loss, recoveries, expenses and case and expense reserves as of the valuation date are its
      claim_payment rows and its last claim_reserve_transaction balance of each type (a loss run); a claim's are
      the sum of its features';
    * an exposure row earns from its cover start (or the extract start) to its cover end (or the day after the
      valuation date): its earned exposure in years and its premium pro rata over the term's days;
    * a term's endorsement and return premium are its premium transactions of those types, its earned premium
      that of its exposure rows, its vehicles at the start the rows beginning on its effective date;
    * a driver's prior violations and at-fault accidents are those in driver_incident dated in the three years
      before joining and known by then.
    Changes and returns `t` (a dict of the tables by name)."""
    start, valuation = pd.Timestamp(start), pd.Timestamp(valuation)
    dt = lambda x: pd.to_datetime(x)
    feat, pay, res = t["claim_feature"], t["claim_payment"], t["claim_reserve_transaction"]
    fid = feat["claim_feature_id"]
    total = lambda m: pay[m].groupby("claim_feature_id")["amount"].sum().reindex(fid).fillna(0).round(2).to_numpy()
    kind, txn = pay["payment_type"], pay["transaction_type"]
    feat["paid_loss"] = total(kind == "Loss")
    feat["paid_tax_and_fees"] = total(txn == "Tax and Fees")
    feat["paid_deductible_reimbursement"] = total(txn == DEDUCTIBLE_REIMBURSEMENT)
    feat["salvage_recovery"] = -total(kind == "Salvage Recovery") + 0.0
    feat["subrogation_recovery"] = -total(kind == "Subrogation Recovery") + 0.0
    feat["paid_dcc_expense"], feat["paid_ao_expense"] = total(txn == "DCC Expense"), total(txn == "A&O Expense")
    feat["paid_expense"] = (feat["paid_dcc_expense"] + feat["paid_ao_expense"]).round(2)
    last = res.sort_values(["claim_feature_id", "reserve_type", "transaction_date", "reserve_transaction_id"], kind="stable") \
        .groupby(["claim_feature_id", "reserve_type"])["outstanding_reserve"].last().unstack()
    for col, rtype in (("case_reserve", "Loss"), ("expense_reserve", "Expense")):
        feat[col] = last[rtype].reindex(fid).fillna(0).to_numpy() if rtype in last else 0.0
    feat["incurred_loss"] = (feat["paid_loss"] + feat["case_reserve"]).round(2)
    feat["net_incurred_loss"] = (feat["incurred_loss"] - feat["salvage_recovery"] - feat["subrogation_recovery"]).round(2)
    clm = t["claim"]
    by_claim = feat.groupby("claim_id")
    for col in ("paid_loss", "case_reserve", "net_incurred_loss", "paid_expense", "expense_reserve"):
        clm[col] = by_claim[col].sum().reindex(clm["claim_id"]).fillna(0).round(2).to_numpy()
    clm["recoveries"] = (by_claim["salvage_recovery"].sum() + by_claim["subrogation_recovery"].sum()).reindex(clm["claim_id"]).fillna(0).to_numpy()

    risk, term = t["exposure"], t["policy_term"]
    tm = term.set_index("policy_term_id")
    span = (dt(tm["expiration_date"]) - dt(tm["effective_date"])).dt.days.reindex(risk["policy_term_id"]).to_numpy()
    s_ = np.maximum(dt(risk["coverage_start_date"]), start)
    e_ = np.minimum(dt(risk["coverage_end_date"]), valuation + pd.Timedelta(days=1))
    days = (e_ - s_).dt.days.clip(lower=0).to_numpy()
    risk["earned_exposure"] = days / 365.25
    risk["earned_premium"] = (risk["total_premium"] * days / span).round(2)
    before = (np.minimum(dt(risk["coverage_end_date"]), start) - dt(risk["coverage_start_date"])).dt.days.clip(lower=0).to_numpy()
    veh, vmy = t["insured_vehicle"], t["vehicle_model_year"]
    risk["vehicle_model_year_id"] = veh.set_index("insured_vehicle_id")["vehicle_model_year_id"].reindex(risk["insured_vehicle_id"]).to_numpy()
    risk["model_year"] = vmy.set_index("vehicle_model_year_id")["model_year"].reindex(risk["vehicle_model_year_id"]).to_numpy()
    tx = t["premium_transaction"].groupby(["policy_term_id", "transaction_type"])["written_premium"].sum().unstack()
    tid = term["policy_term_id"]
    term["endorsement_premium"] = tx.get("Endorsement", pd.Series(dtype=float)).reindex(tid).fillna(0).round(2).to_numpy()
    # (a cancellation for non-payment reversed by a reinstatement returns nothing in the end: the two cancel out)
    term["return_premium"] = (tx.get("Cancellation", pd.Series(dtype=float)).reindex(tid).fillna(0)
                              + tx.get("Reinstatement", pd.Series(dtype=float)).reindex(tid).fillna(0)).round(2).to_numpy()
    # premium the waiver rule did not charge or return (a few dollars on a change or a cancellation)
    pt_ = t["premium_transaction"]
    waived = pt_.groupby("policy_term_id")["waived_premium"].sum() if "waived_premium" in pt_ else pd.Series(dtype=float)
    term["waived_premium"] = waived.reindex(tid).fillna(0).round(2).to_numpy()
    term["earned_premium"] = risk.groupby("policy_term_id")["earned_premium"].sum().reindex(tid).fillna(0).round(2).to_numpy()
    # a change in effect by the valuation date but keyed after it is on the policy's records (its exposure rows, from
    # the day it took effect) but not yet in the premium ledger, which earns the term as it stood before the change:
    # what such changes earned by the valuation date (rows begun on the day of a change the ledger has no transaction
    # for, less the rows that change ended)
    kinds = pt_["transaction_type"].isin(["Endorsement", "Cancellation"])
    booked_on = pd.MultiIndex.from_frame(pt_.loc[kinds, ["policy_term_id", "effective_date"]])
    upto = (valuation + pd.Timedelta(days=1))
    expires = tm["expiration_date"].reindex(risk["policy_term_id"]).to_numpy()
    share = lambda d: ((upto - dt(d)).dt.days.clip(lower=0) / span).to_numpy()
    began = (risk["endorsement_number"] > 0).to_numpy() & (dt(risk["coverage_start_date"]) <= valuation).to_numpy() \
        & (dt(risk["coverage_start_date"]) >= start).to_numpy() \
        & ~pd.MultiIndex.from_arrays([risk["policy_term_id"], risk["coverage_start_date"]]).isin(booked_on)
    ended = (risk["coverage_end_date"].to_numpy() < expires) & (dt(risk["coverage_end_date"]) <= valuation).to_numpy() \
        & (dt(risk["coverage_end_date"]) >= start).to_numpy() \
        & ~pd.MultiIndex.from_arrays([risk["policy_term_id"], risk["coverage_end_date"]]).isin(booked_on)
    unbooked = risk["total_premium"].to_numpy() * (np.where(began, share(risk["coverage_start_date"]), 0.0)
                                                   - np.where(ended, share(risk["coverage_end_date"]), 0.0))
    term["earned_premium_not_yet_booked"] = pd.Series(unbooked).groupby(risk["policy_term_id"].to_numpy()).sum() \
        .reindex(tid).fillna(0).round(2).to_numpy()
    # and what the waiver rule left unwritten on a change (the rows carry the change; the ledger writes nothing), earned
    # pro rata over the rest of the term from the change
    if "waived_premium" in pt_:
        w = pt_[pt_["waived_premium"].fillna(0) != 0]
        w_eff = dt(w["effective_date"])
        w_end = dt(tm["expiration_date"].reindex(w["policy_term_id"])).to_numpy()
        w_days = ((np.minimum(w_end, (upto).to_datetime64()) - np.maximum(w_eff, start).to_numpy()) / np.timedelta64(1, "D")).clip(0)
        w_left = np.maximum((w_end - w_eff.to_numpy()) / np.timedelta64(1, "D"), 1)
        on_books = (np.maximum(w_eff, dt(w["processed_date"])) <= valuation).to_numpy()
        w_earned = w["waived_premium"].to_numpy() * w_days / w_left * on_books
        term["earned_premium_waived"] = pd.Series(w_earned).groupby(w["policy_term_id"].to_numpy()).sum() \
            .reindex(tid).fillna(0).round(2).to_numpy()
    term["earned_premium_before_extract"] = pd.Series(risk["total_premium"].to_numpy() * before / span) \
        .groupby(risk["policy_term_id"].to_numpy()).sum().reindex(tid).fillna(0).round(2).to_numpy()
    at_start = dt(risk["coverage_start_date"]).to_numpy() == dt(tm["effective_date"]).reindex(risk["policy_term_id"]).to_numpy()
    term["vehicles_at_term_start"] = risk[at_start].groupby("policy_term_id").size().reindex(tid).fillna(0).astype(int).to_numpy()

    drv, inc = t["driver"], t["driver_incident"]
    j = inc.merge(drv[["driver_id", "added_date"]], on="driver_id")
    j = j[(dt(j["incident_date"]) <= dt(j["added_date"])) & (dt(j["incident_date"]) > dt(j["added_date"]) - pd.Timedelta(days=3 * 365))
          & (dt(j["known_date"]) <= dt(j["added_date"]))]
    count = lambda m: j[m].groupby("driver_id").size().reindex(drv["driver_id"]).fillna(0).astype(int).to_numpy()
    drv["prior_violations"] = count(j["incident_type"] != "At-Fault Accident")
    drv["prior_accidents"] = count(j["incident_type"] == "At-Fault Accident")
    return t


def integrity_claims_and_quotes(rep, term, veh, clm, feat, reserves, quotes) -> None:
    """Reserve history, claim detail, vehicle identifiers and the quote funnel."""
    r = reserves.sort_values(["claim_feature_id", "reserve_type", "transaction_date", "reserve_transaction_id"], kind="stable")
    running = r.groupby(["claim_feature_id", "reserve_type"])["change_amount"].cumsum()
    last = r.groupby(["claim_feature_id", "reserve_type"])["outstanding_reserve"].last().unstack()
    at_val = lambda kind: (last[kind] if kind in last else pd.Series(dtype=float)).reindex(feat["claim_feature_id"]).fillna(0).to_numpy()
    rep.check("each reserve balance is the running total of the changes before it, and a closed feature has none left",
              np.allclose(running, r["outstanding_reserve"], atol=0.01)
              and np.allclose(at_val("Loss")[(feat["feature_status"] == "Closed").to_numpy()], 0, atol=0.01),
              f"{len(reserves):,} reserve transactions")
    dt = lambda x: pd.to_datetime(x)
    f = feat.merge(clm[["claim_id", "loss_date", "at_fault", "insured_fault_pct", "report_date", "siu_referral_date"]], on="claim_id")
    suits = f[f["suit_date"].notna()]
    rep.check("suits follow the attorney and the claim, precede the close, and fall within Illinois' two-year limit",
              (dt(suits["suit_date"]) >= dt(suits["attorney_date"])).all()
              and (dt(suits["suit_date"]) >= dt(suits["open_date"])).all()
              and (suits["close_date"].isna() | (dt(suits["suit_date"]) < dt(suits["close_date"]))).all()
              and ((dt(suits["suit_date"]) - dt(suits["loss_date"])).dt.days <= 730).all(),
              f"{feat['attorney_date'].notna().sum():,} represented claimants, {len(suits):,} suits")
    fault = clm.dropna(subset=["insured_fault_pct"])
    att = f[f["attorney_date"].notna()]
    rep.check("attorneys are retained after the loss and before the feature closes",
              (dt(att["attorney_date"]) >= dt(att["loss_date"])).all()
              and (att["close_date"].isna() | (dt(att["attorney_date"]) <= dt(att["close_date"]))).all())
    rep.check("an insured at fault is over 50% at fault, and one not at fault is under 51%",
              ((fault["at_fault"] == "Y") == (fault["insured_fault_pct"] > 50)).all())
    siu = clm[clm["siu_referral_date"].notna()]
    rep.check("fraud referrals are made while the claim is open: on or after its report, and on or before its close",
              (siu["siu_referral_date"] >= siu["report_date"]).all()
              and ~(siu["siu_referral_date"] > siu["close_date"]).any(), f"{len(siu):,} referrals")
    b = quotes[quotes["bound"] == "Y"].merge(term[term["business_type"] == "New"], on="policy_id")
    decided = quotes[quotes["quote_status"] != "Superseded"]      # conversion counts quotes (their last version), not versions
    rep.check("every bound quote is a new-business policy starting on the quoted date",
              (b["proposed_effective_date"] == b["effective_date"]).all() and (quotes["quote_date"] <= quotes["proposed_effective_date"]).all(),
              f"{len(decided):,} quotes in {len(quotes):,} versions, {(decided['bound'] == 'Y').mean():.1%} bound")


# The quote table's statuses and underwriting's reasons for a decline (autoins/quotes.py), and the shares of quotes
# revised and declined that its assumptions give (about 29% and 2% to 3%)
QUOTE_STATUSES = ["Bound", "Not Taken", "Superseded", "Declined"]
QUOTE_DECLINE_SCORE = 550
QUOTE_DECLINE_REASONS = ["Two at-fault accidents in three years", "Two major violations in three years",
                         "An at-fault accident and a major violation in three years",
                         f"No prior insurance and an insurance score under {QUOTE_DECLINE_SCORE}", "Ineligible vehicle"]
QUOTE_REVISED_BAND = (0.26, 0.33)
QUOTE_DECLINED_BAND = (0.025, 0.060)
# A claim denied at the desk (an excluded driver at the wheel): closed within DENIAL_CLOSE_MAX_DAYS of opening (as
# autoins/claims.py) without payment, on its coverage's ordinary first-notice reserve meanwhile
DENIAL_CLOSE_MAX_DAYS = 35
# No car is worth more than NEW_VALUE_CAP times its price new (config.NEW_VALUE_CAP); a lease's capitalized cost is
# LEASE_COST_RANGE of the price new (config.LEASE_COST)
NEW_VALUE_CAP, LEASE_COST_RANGE = 1.15, (0.94, 1.02)
QUOTE_LEAD_DAYS = 14                    # a quote is given up to this many days before the start date it proposes


def integrity_quote_versions(rep, quotes, term, pol) -> None:
    """Quote versions and underwriting declines. A quote's versions are numbered in the order they were given and
    share what a revision cannot change; only the last one carries the outcome (Bound, Not Taken or Declined) and
    every earlier one is Superseded; a revision changes one thing the customer chose, priced consistently; the last
    version of a bound quote is the policy as it was written; a declined quote has a reason the data supports."""
    q = quotes.sort_values(["original_quote_id", "quote_version"], kind="stable").reset_index(drop=True)
    g = q.groupby("original_quote_id", sort=False)
    size, status = g["quote_id"].transform("size"), q["quote_status"]
    last, first, is_bound = q["quote_version"] == size, q["quote_version"] == 1, status == "Bound"
    n = int(first.sum())
    rep.check("quote statuses are Bound, Not Taken, Superseded or Declined; only a Bound quote is marked bound and names "
              "its policy, and no policy has two",
              bool(status.isin(QUOTE_STATUSES).all() and ((q["bound"] == "Y") == is_bound).all()
                   and (q["policy_id"].notna() == is_bound).all() and q.loc[is_bound, "policy_id"].is_unique),
              f"{status.value_counts().to_dict()}")
    # the version each row replaced (blank on a first version)
    before = g[[c for c in q.columns if c not in ("original_quote_id", "quote_version")]].shift(1)
    rev = before["quote_id"].notna().to_numpy()
    now, was = q[rev], before[rev]
    lead = (pd.to_datetime(q["proposed_effective_date"]) - pd.to_datetime(q["quote_date"])).dt.days
    rep.check("a quote's versions are numbered 1, 2, 3 from its first, which the others point to, share its quote number, "
              "and were given in that order, each up to 14 days before the start date it proposes",
              bool((q["quote_version"] == g.cumcount() + 1).all() and (q.loc[first, "quote_id"] == q.loc[first, "original_quote_id"]).all()
                   and g["quote_number"].nunique().eq(1).all()
                   and (now["quote_id"] > was["quote_id"]).all() and (now["quote_date"] >= was["quote_date"]).all()
                   and lead.between(0, QUOTE_LEAD_DAYS).all()),
              f"{n:,} quotes in {len(q):,} versions; {(size[first] == 2).sum():,} revised once, {(size[first] == 3).sum():,} "
              f"twice; {(now['quote_date'] == was['quote_date']).mean() if len(now) else 0:.0%} of revisions on the same day")
    rep.check("only the last version of a quote is Bound, Not Taken or Declined; every earlier one is Superseded",
              bool(((status == "Superseded") == ~last).all()), f"{(~last).sum():,} superseded versions")
    same = lambda c: (now[c] == was[c]) | (now[c].isna() & was[c].isna())
    rep.check("the versions of a quote share its channel, agency, garaging location, named insured's age, prior insurance "
              "and insurance score; the youngest driver's age changes only with the number of drivers",
              bool(all(same(c).all() for c in ("distribution_channel", "agency_id", "location_id", "named_insured_age",
                                               "prior_insurance", "insurance_score"))
                   and (same("youngest_driver_age") | ~same("number_of_drivers")).all()))
    chosen = {"limit": "bi_limit", "term": "term_months", "start date": "proposed_effective_date",
              "telematics": "telematics_opt_in", "vehicles": "number_of_vehicles", "drivers": "number_of_drivers"}
    changed = pd.DataFrame({k: ~same(c) for k, c in chosen.items()})
    rep.check("each revision changes one thing: the liability limit, the term, the start date, the telematics answer, or "
              "the number of vehicles or drivers",
              bool((changed.sum(axis=1) == 1).all()),
              ", ".join(f"{k} {v:.0%}" for k, v in changed.mean().sort_values(ascending=False).items()) if len(changed) else "")
    # priced consistently: the premium moves with the limit and against the telematics discount; a term alone moves it
    # by no more than the rounding of each car's coverages to the cent
    per_person = lambda x: x.str.split("/").str[0].astype(float)
    move = now["quoted_annual_premium"] - was["quoted_annual_premium"]
    lim, tel, trm = changed["limit"].to_numpy(), changed["telematics"].to_numpy(), changed["term"].to_numpy()
    rep.check("between versions a higher liability limit costs more and a lower one less, joining the telematics program "
              "costs less and leaving it more, and a change of term leaves the annual premium where it was",
              bool((np.sign(move[lim]) == np.sign(per_person(now["bi_limit"][lim]) - per_person(was["bi_limit"][lim]))).all()
                   and (np.sign(move[tel]) == np.where(now["telematics_opt_in"][tel] == "Y", -1, 1)).all()
                   and (move[trm].abs() <= 0.10 * now["number_of_vehicles"][trm]).all()),
              f"{lim.sum():,} limit, {tel.sum():,} telematics and {trm.sum():,} term revisions")
    # the quote that bound is the policy as written
    # (the account moves on after the quote: the first term holds the score the policy was written on)
    first_term = term[term["business_type"] == "New"].rename(columns={c: c + "_term" for c in ("insurance_score", "payment_plan", "company_id")})
    b = q[is_bound].merge(first_term, on="policy_id", how="left").merge(pol, on="policy_id", how="left", suffixes=("", "_policy"))
    new = term[(term["business_type"] == "New") & (term["offer_date"] >= quotes["quote_date"].min())]
    rep.check("the last version of a bound quote is the policy as written: given on the first term's offer date for its "
              "effective date at its written premium, with the policy's channel, agency, term, prior insurance and score; "
              "every new policy offered since the first quote has one",
              bool((b["quote_date"] == b["offer_date"]).all() and (b["proposed_effective_date"] == b["effective_date"]).all()
                   and ((b["quoted_annual_premium"] - b["written_premium"] * 12 / b["term_months"]).abs() < 0.006).all()
                   and all((b[c] == b[c + "_policy"]).all() for c in ("distribution_channel", "agency_id", "term_months", "prior_insurance"))
                   and ((b["insurance_score"] == b["insurance_score_term"])
                        | (b["insurance_score"].isna() & b["insurance_score_term"].isna())).all()
                   and new["policy_id"].isin(b["policy_id"]).all()),
              f"{len(b):,} bound quotes, {(size[is_bound] > 1).sum():,} of them after a revision")
    declined, reason = status == "Declined", q["decline_reason"]
    low = reason == QUOTE_DECLINE_REASONS[3]
    rep.check("a declined quote gives one of underwriting's reasons and has one version, and no other quote gives a "
              "reason; a decline for no prior insurance and a low score shows both",
              bool((reason.notna() == declined).all() and reason.dropna().isin(QUOTE_DECLINE_REASONS).all()
                   and (size[declined] == 1).all()
                   and ((q.loc[low, "prior_insurance"] == "N") & (q.loc[low, "insurance_score"] < QUOTE_DECLINE_SCORE)).all()),
              f"{reason.value_counts().to_dict()}")
    if n:
        rep.band("share of quotes revised before the customer decided", (size[first] > 1).mean(), QUOTE_REVISED_BAND, "{:.1%}")
        rep.band("share of quotes declined by underwriting", declined.sum() / n, QUOTE_DECLINED_BAND, "{:.1%}")


def business_day(dates) -> np.ndarray:
    """Whether each date is a business day: a weekday that is not a US federal holiday (as observed) or the day
    after Thanksgiving. Worked out here from pandas' holiday calendar, independently of the generator's."""
    from pandas.tseries.holiday import USFederalHolidayCalendar
    d = pd.to_datetime(pd.Series(dates).dropna()).reset_index(drop=True)
    if d.empty:
        return np.ones(0, dtype=bool)
    hol = USFederalHolidayCalendar().holidays(d.min() - pd.Timedelta(days=7), d.max() + pd.Timedelta(days=7))
    after_thanksgiving = [h + pd.Timedelta(days=1) for h in hol if h.month == 11 and h.dayofweek == 3 and h.day >= 22]
    off = set(hol) | set(after_thanksgiving)
    return ((d.dt.dayofweek < 5) & ~d.isin(off)).to_numpy()


def vin_check_digit(vin: pd.Series) -> pd.Series:
    """The check digit a 17-character VIN should carry in position 9 (49 CFR 565)."""
    value = {**{str(i): i for i in range(10)}, **dict(zip("ABCDEFGH", range(1, 9))), **dict(zip("JKLMN", range(1, 6))),
             "P": 7, "R": 9, **dict(zip("STUVWXYZ", range(2, 10)))}
    weights = [8, 7, 6, 5, 4, 3, 2, 10, 0, 9, 8, 7, 6, 5, 4, 3, 2]
    total = sum(vin.str[i].map(value).fillna(0).astype(int) * w for i, w in enumerate(weights))
    return (total % 11).map(lambda r: "X" if r == 10 else str(r))


def integrity_calendar(rep, term, clm, feat, pay, reserves, inc, drv, ledger, contact, emp, agency, producer, inv) -> None:
    """Work done by staff, banks and courts falls on business days."""
    all_on = lambda *cols: all(business_day(c).all() for c in cols)
    reviews = reserves.loc[reserves["transaction_type"] != "Initial Reserve", "transaction_date"]
    rep.check("claim payments, file closes, reserve changes after the first, suits and fraud referrals fall on business days",
              all_on(pay["payment_date"], pay["cleared_date"], clm["close_date"], feat["close_date"], reviews, feat["suit_date"],
                     clm["siu_referral_date"]),
              f"{len(pay):,} payments; {1 - business_day(clm['report_date']).mean():.1%} of claims are reported on a weekend or holiday")
    rep.check("staff are hired and leave, agencies are appointed, producers start and bills are written off on business days",
              all_on(emp["hire_date"], emp["termination_date"], agency["appointment_date"], producer["start_date"],
                     inv["write_off_date"]),
              f"{len(emp):,} staff, {len(agency):,} agencies, {len(producer):,} producers, "
              f"{inv['write_off_date'].notna().sum():,} write-offs")
    mvr = inc[inc["source"] == "Motor Vehicle Record"]
    renewals = term[term["business_type"] == "Renewal"]
    keyed = ledger[ledger["transaction_type"] == "Endorsement"]
    rep.check("convictions, driving-record postings, SR-22 filings, renewal offers, keyed policy changes and letters fall on "
              "business days",
              all_on(mvr["conviction_date"], mvr["known_date"], drv["sr22_filed_date"], renewals["offer_date"], keyed["processed_date"],
                     contact.loc[contact["contact_method"] == "Written Letter", "contact_date"]))
    hh = clm["loss_time"].str.slice(0, 2).astype(int)
    rep.check("every loss has a time of day", clm["loss_time"].str.fullmatch(r"\d\d:\d\d").all() and hh.between(0, 23).all())


def integrity_identifiers(rep, pol, term, drv, veh, risk, clm, feat, quotes, vmy) -> None:
    """Business keys are well formed and unique; surrogate keys follow the order records were created in."""
    parts = pol["policy_number"].str.split("-", expand=True)
    digits = parts[0] + parts[1].map(lambda c: "".join(str(ord(ch) - 55) for ch in c)) + parts[2]
    # the code is the company that first wrote the policy (its first term in the extract): a policy that moves company at
    # a renewal keeps its number
    code_of = {1: "LFP", 2: "LFM", 3: "PPC"}
    first_co = term.sort_values(["policy_id", "term_number"], kind="stable").groupby("policy_id").head(1) \
        .set_index("policy_id")["company_id"].reindex(pol["policy_id"]).map(code_of).to_numpy()
    moved = int((pol["company_id"].map(code_of).to_numpy() != first_co).sum())
    rep.check("policy numbers are unique, carry the code of the underwriting company that first wrote the policy (its "
              "first term's) and pass their check digits",
              pol["policy_number"].is_unique and pol["policy_number"].str.fullmatch(r"\d{7}-[A-Z]{3}-\d{2}").all()
              and digits.map(lambda x: int(x) % 97 == 1).all() and (parts[1].to_numpy() == first_co).all(),
              f"{moved:,} policies now in another company keep their number")
    pattern = vmy.set_index("vehicle_model_year_id")["vin_pattern"].reindex(veh["vehicle_model_year_id"]).to_numpy()
    vin = veh["vin"]
    rep.check("every VIN is unique, has 17 characters and a valid check digit, and follows its model year's pattern "
              "(position 7 a digit to 2009 and a letter after, telling the year code's 30-year cycles apart)",
              vin.is_unique and (vin.str.len() == 17).all() and (vin.str[8] == vin_check_digit(vin)).all()
              and (vin.str[:8] == pd.Series(pattern).str[:8]).all() and (vin.str[9] == pd.Series(pattern).str[9]).all()
              and (vmy["vin_pattern"].str[6].str.isdigit() == (vmy["model_year"] <= 2009)).all())
    number = clm.set_index("claim_id")["claim_number"].reindex(feat["claim_id"]).to_numpy()
    rep.check("claim, feature and quote numbers are unique (the versions of a quote share its number); a feature's "
              "number extends its claim's",
              clm["claim_number"].is_unique and feat["feature_number"].is_unique
              and quotes.loc[quotes["quote_version"] == 1, "quote_number"].is_unique
              and (feat["feature_number"].str[:-3] == number).all()
              and (clm["claim_number"].str[:2].astype(int) == pd.to_datetime(clm["report_date"]).dt.year % 100).all())
    units = veh.groupby("policy_id")["unit_number"].agg(["min", "max", "nunique", "size"])
    dnum = drv.groupby("policy_id")["driver_number"].agg(["min", "max", "nunique", "size"])
    rep.check("vehicles and drivers are numbered 1, 2, 3... on each policy",
              all(((g["min"] == 1) & (g["max"] == g["size"]) & (g["nunique"] == g["size"])).all() for g in (units, dnum)))
    first = term.sort_values(["policy_id", "term_number"], kind="stable").groupby("policy_id").head(1).set_index("policy_id")
    f = first.reindex(pol["policy_id"])
    written = np.where(f["business_type"].to_numpy() == "New", f["offer_date"].to_numpy(), pol["original_inception_date"].to_numpy())
    in_order = lambda key, date: pd.Series(np.asarray(date)).iloc[np.argsort(np.asarray(key), kind="stable")].is_monotonic_increasing
    # (a term is issued when bound, new business, or when it takes effect, a renewal: until then it is an offer; an
    # exposure row when rated, a renewal's no sooner than the renewal is issued)
    issued = pd.Series(np.where(term["business_type"] == "New", term["rating_date"], term["effective_date"]),
                       index=term["policy_term_id"].to_numpy())
    row_issued = pd.concat([risk["rating_date"].reset_index(drop=True),
                            pd.Series(issued.reindex(risk["policy_term_id"]).to_numpy())], axis=1).max(axis=1).to_numpy()
    rep.check("record IDs follow the order records were created in (policies by the day written, terms by the day "
              "issued, drivers and vehicles by the day added, exposure rows by the day issued, claims by report date, "
              "features by open date)",
              in_order(pol["policy_id"], written) and in_order(term["policy_term_id"], issued.to_numpy())
              and in_order(drv["driver_id"], drv["added_date"]) and in_order(veh["insured_vehicle_id"], veh["added_date"])
              and in_order(risk["exposure_id"], row_issued) and in_order(clm["claim_id"], clm["report_date"])
              and in_order(feat["claim_feature_id"], feat["open_date"]))
    serial = pol.sort_values("policy_id")["policy_number"].str[:7].astype(int)
    rep.check("policy serial numbers rise with the day the policy was written", serial.is_monotonic_increasing,
              f"from {pol['policy_number'].min()} to {pol['policy_number'].max()}")


def integrity_billing(rep, inv, rec, term, ledger, pol, valuation, contact=None) -> None:
    """Bills and cash: every finished term's bills reconcile with the premium ledger, and with the cash received."""
    dt = lambda x: pd.to_datetime(x)
    val = pd.Timestamp(valuation)
    t = term.set_index("policy_term_id")
    net = ledger.groupby("policy_term_id")["written_premium"].sum()
    kept = inv[inv["invoice_status"] != "Canceled"].groupby("policy_term_id")["premium_amount"].sum()
    refund = -rec[rec["receipt_type"] == "Refund"].groupby("policy_term_id")["amount"].sum()
    end = dt(t["cancel_date"].fillna(t["expiration_date"]))
    # (and its last change booked a month before the valuation date: a cancellation backdated to a write-off reported
    # late is refunded after it is booked)
    booked_last = dt(ledger.groupby("policy_term_id")["processed_date"].max().reindex(t.index))
    done = t.index[(end < val - pd.Timedelta(days=150)) & (booked_last < val - pd.Timedelta(days=30))]
    gap = kept.reindex(done).fillna(0) - refund.reindex(done).fillna(0) - net.reindex(done).fillna(0)
    rep.check("for every finished term, premium billed (less canceled bills) minus premium refunded equals the ledger's "
              "written, endorsement and return premium", (gap.abs() <= 0.02).all(),
              f"{len(done):,} terms, largest difference ${gap.abs().max():.2f}; {len(inv):,} bills, {len(rec):,} receipts")
    by_bill = rec[rec["invoice_id"].notna()].groupby("invoice_id")["amount"].sum()
    got = by_bill.reindex(inv["invoice_id"]).fillna(0).to_numpy()
    paid = (inv["invoice_status"] == "Paid").to_numpy()
    rep.check("cash received on a paid bill equals its amount due, and nets to zero on any other bill",
              np.allclose(got[paid], inv["amount_due"].to_numpy()[paid], atol=0.011) and np.allclose(got[~paid], 0, atol=0.011)
              and np.allclose(inv["premium_amount"] + inv["installment_fee"] + inv["late_fee"], inv["amount_due"], atol=0.011))
    rep.check("bills are dated in order and by the valuation date; only a paid bill has a paid date; only a balance billed "
              "after cancellation is written off",
              (dt(inv["issue_date"]) <= val).all() and (dt(rec["receipt_date"]) <= val).all()
              and (inv.loc[paid, "paid_date"] >= inv.loc[paid, "issue_date"]).all() and (inv["paid_date"].notna() == paid).all()
              and (inv.loc[inv["invoice_status"] == "Written Off", "invoice_type"] == "Final Balance").all()
              and (inv["write_off_date"].notna() == (inv["invoice_status"] == "Written Off")).all(),
              f"{inv['invoice_status'].value_counts().to_dict()}")
    plan = term.set_index("policy_term_id")["payment_plan"].reindex(inv["policy_term_id"]).to_numpy()     # the term's own plan
    regular = inv["installment_number"].notna()
    months = pol.set_index("policy_id")["term_months"].reindex(inv["policy_id"]).to_numpy()
    rep.check("a paid-in-full term has one bill and a monthly term one installment a month",
              (inv.loc[regular & (plan == "Paid in Full"), "installment_number"] == 1).all()
              and (inv.loc[regular, "installment_number"] <= months[regular]).all()
              and not inv[regular].duplicated(["policy_term_id", "installment_number"]).any())
    # a cancellation for non-payment follows an instalment that was billed and never paid: every one of them
    np_terms = term[term["cancel_reason"] == "Non-Payment"]
    unpaid = inv[(inv["invoice_status"] == "Canceled") & (inv["invoice_type"] == "Installment") & (inv["amount_due"] > 0)]
    missed = unpaid.groupby("policy_term_id")["due_date"].min()
    lag = (dt(np_terms["cancel_date"]) - dt(missed.reindex(np_terms["policy_term_id"]).to_numpy())).dt.days
    rep.check("every cancellation for non-payment follows an unpaid installment, billed and due three to four weeks before it",
              lag.between(21, 28).all(),
              f"{len(np_terms):,} cancellations; median {lag.median():.0f} days after the missed due date; "
              f"{(~lag.between(21, 28)).sum():,} without a matching unpaid bill")
    if contact is not None:
        # Illinois: a notice of cancellation for non-payment is mailed at least ten days before cover ends (215 ILCS
        # 5/143.15). Contacts start with the extract, so cancellations whose missed bill fell due before it are skipped
        notice = contact.loc[contact["purpose"] == "Notice of Cancellation", ["policy_id", "contact_date", "contact_method"]]
        due = missed.reindex(np_terms["policy_term_id"]).to_numpy()
        x = np_terms[["policy_term_id", "policy_id", "cancel_date"]].assign(due=due)
        x = x[x["due"] >= contact["contact_date"].min()].merge(notice, on="policy_id", how="left")
        mailed = ((x["contact_date"] >= x["due"]) & (x["contact_method"] == "Written Letter")
                  & ((dt(x["cancel_date"]) - dt(x["contact_date"])).dt.days >= 10))
        got = mailed.groupby(x["policy_term_id"]).any()
        rep.check("every cancellation for non-payment had a notice of cancellation mailed at least ten days before it",
                  got.all(), f"{len(got):,} cancellations whose missed bill fell due in the extract; {(~got).sum():,} without")
        # any other cancellation by the company: at least 30 days' notice, mailed in the policy's first 60 days
        uw = term.loc[term["cancel_reason"] == "Underwriting", ["policy_term_id", "policy_id", "effective_date", "cancel_date"]]
        y = uw[uw["effective_date"] >= contact["contact_date"].min()].merge(notice, on="policy_id", how="left")
        ahead = (dt(y["cancel_date"]) - dt(y["contact_date"])).dt.days
        warned = ((y["contact_method"] == "Written Letter") & (ahead >= 30)
                  & (dt(y["contact_date"]) - dt(y["effective_date"])).dt.days.between(0, 59)).groupby(y["policy_term_id"]).any()
        rep.check("every underwriting cancellation had a notice of cancellation mailed in the policy's first 60 days, at "
                  "least 30 days before it", warned.all(),
                  f"{len(warned):,} underwriting cancellations; {(~warned).sum():,} without")
        # a notice for an unpaid bill goes while one is past due and unpaid
        nt = notice.reset_index(drop=True)
        w = nt.reset_index().merge(uw[["policy_id", "cancel_date"]], on="policy_id")
        is_uw = (dt(w["cancel_date"]) - dt(w["contact_date"])).dt.days.between(30, 60).groupby(w["index"]).any()
        bill_notice = nt[~is_uw.reindex(nt.index, fill_value=False).to_numpy()]
        bills = inv.loc[inv["invoice_type"] != "Final Balance", ["policy_id", "due_date", "paid_date"]]
        z = bill_notice.reset_index().merge(bills, on="policy_id")
        owing = (z["due_date"] < z["contact_date"]) & (z["paid_date"].isna() | (z["paid_date"] > z["contact_date"]))
        late = int((~owing.groupby(z["index"]).any().reindex(bill_notice.index, fill_value=False)).sum())
        rep.check("every billing notice of cancellation is mailed while a bill on the policy is past due and unpaid",
                  late == 0, f"{len(bill_notice):,} notices; {late:,} after the bill was paid")
    # money moved by a bank or by staff (a cheque banked, a bank draft taken or returned, a refund cheque) moves on
    # a business day; a card, online or agency payment can be made any day
    banked = rec[rec["payment_method"].isin(["Check", "EFT"])]
    rep.check("check and bank-draft receipts, returned drafts and refunds are dated on business days",
              business_day(banked["receipt_date"]).all(),
              f"{len(banked):,} receipts; {(~business_day(rec['receipt_date'])).sum():,} card, online or agency payments on other days")


def integrity_payments(rep, pay, clm, feat, emp, vend, ledger, agency, pol, term) -> None:
    """Claim payment detail (payee, check numbers, approval) and commissions."""
    dt = lambda x: pd.to_datetime(x)
    cut = pay[pay["check_number"].notna() & (pay["transaction_type"] != "Void")]
    numbers = cut["check_number"].astype(int).sort_values()
    void = pay[pay["transaction_type"] == "Void"].merge(cut[["check_number", "amount", "payment_status", "claim_feature_id",
                                                              "payment_id", "payment_date"]],
                                                         on="check_number", suffixes=("", "_cheque"))
    rep.check("check numbers run in one unbroken sequence in the order checks were cut; a void carries the number and "
              "amount of the check it cancels",
              numbers.is_unique and (numbers.diff().dropna() == 1).all() and cut["check_number"].is_monotonic_increasing
              and len(void) == (pay["transaction_type"] == "Void").sum() and np.allclose(void["amount"], -void["amount_cheque"])
              and (void["payment_status_cheque"] == "Voided").all() and (void["claim_feature_id"] == void["claim_feature_id_cheque"]).all()
              and (pay.loc[pay["payment_method"] != "Check", "check_number"].isna()).all(),
              f"{len(cut):,} checks from {numbers.min()} to {numbers.max()}; {pay['payment_method'].value_counts().to_dict()}")
    # replayed in payment order, a void comes after the check it cancels (on the same day too)
    rep.check("a void comes after the check it cancels, in payment order as well as by date",
              bool((void["payment_id"] > void["payment_id_cheque"]).all() and (void["payment_date"] >= void["payment_date_cheque"]).all()),
              f"{len(void):,} voids, {(void['payment_date'] == void['payment_date_cheque']).sum():,} on the day of their check")
    e = emp.set_index("employee_id")
    who = e.reindex(pay["approved_by_employee_id"])
    on = dt(pay["payment_date"]).to_numpy()
    employed = (dt(who["hire_date"]).to_numpy() <= on) & (who["termination_date"].isna().to_numpy() | (on < dt(who["termination_date"]).to_numpy()))
    rep.check("every payment is approved by someone employed that day and within their payment authority",
              employed.all() and (pay["amount"].abs().to_numpy() <= who["payment_authority"].to_numpy()).all(),
              f"approved by {who['job_title'].value_counts().to_dict()}")
    adj = e.reindex(clm["adjuster_id"])
    rep.check("every claim has an adjuster, from its own office unless the desk is being covered",
              adj["job_title"].notna().all() and ((adj["claim_office_id"].to_numpy() == clm["claim_office_id"].to_numpy())
                                                  | (adj["job_title"].to_numpy() == "Claims Manager")).all())
    kind = vend.set_index("vendor_id")["vendor_type"].reindex(pay["vendor_id"]).to_numpy()
    org = pay["payee_type"].isin(["Vendor", "Lienholder", "Other Insurer", "Claimant and Attorney", "Insured and Attorney",
                                  "State Treasurer"]).to_numpy()
    rep.check("a payment to an organization names a vendor of the right kind; a payment to a person names none",
              (pay["vendor_id"].notna().to_numpy() == org).all() and pay["payee_name"].notna().all()
              and (kind[(pay["payee_type"] == "Lienholder").to_numpy()] == "Lienholder").all()
              and (kind[(pay["payee_type"] == "Other Insurer").to_numpy()] == "Other Insurer").all()
              and (kind[(pay["payee_type"] == "State Treasurer").to_numpy()] == "Government Agency").all()
              and (kind[pay["payee_type"].isin(["Claimant and Attorney", "Insured and Attorney"]).to_numpy()] == "Plaintiff Law Firm").all(),
              f"{pay['payee_type'].value_counts().to_dict()}")
    cleared = pay["payment_status"] == "Cleared"
    rep.check("a cleared payment cleared on or after the day it was issued; outstanding and voided ones have no cleared date",
              (pay.loc[cleared, "cleared_date"] >= pay.loc[cleared, "payment_date"]).all()
              and pay.loc[pay["payment_status"].isin(["Outstanding", "Voided"]), "cleared_date"].isna().all(),
              f"{pay['payment_status'].value_counts().to_dict()}")
    a = agency.set_index("agency_id").reindex(pol.set_index("policy_id")["agency_id"].reindex(ledger["policy_id"]).to_numpy())
    new = term.set_index("policy_term_id")["business_type"].reindex(ledger["policy_term_id"]).to_numpy() == "New"
    rate = np.where(new, a["new_business_commission_pct"].to_numpy(), a["renewal_commission_pct"].to_numpy())
    rep.check("commission is the agency's new-business or renewal rate on each transaction's written premium; direct "
              "business pays none",
              np.allclose(ledger["commission_rate_pct"], rate) and np.allclose(ledger["commission_amount"], ledger["written_premium"] * rate / 100, atol=0.006)
              and (rate[(a["channel"] == "Direct").to_numpy()] == 0).all(),
              f"${ledger['commission_amount'].sum():,.0f} commission on ${ledger['written_premium'].sum():,.0f} written premium")


def integrity_payees(rep, pay, clm, feat, veh, drv) -> None:
    """Who each claim payment goes to agrees with the rest of the record on the payment date."""
    dt = lambda x: pd.to_datetime(x)
    f = feat.set_index("claim_feature_id")
    c = clm.set_index("claim_id")
    v = veh.set_index("insured_vehicle_id")
    # a lender or lessor is paid only on a total loss of a financed or leased car, never more than the settlement,
    # and one lender per car. (The vehicle shows its latest ownership; a car the owner kept after a total loss has
    # had its loan or lease paid off by the settlement, so it shows as owned.)
    lien = pay[pay["payee_type"] == "Lienholder"]
    car = c["insured_vehicle_id"].reindex(lien["claim_id"]).to_numpy()
    fl = f.reindex(lien["claim_feature_id"])
    financed = v["ownership"].reindex(car).isin(["Financed", "Leased"]).to_numpy()
    loss = pay[pay["payment_type"] == "Loss"].groupby("claim_feature_id")["amount"].sum()
    tl = feat[(feat["total_loss"] == "Y") & (feat["owner_retained_salvage"] == "N") & (feat["feature_status"] == "Closed")
              & (feat["paid_loss"] > 0)]
    tl_car = c["insured_vehicle_id"].reindex(tl["claim_id"]).to_numpy()
    owed = tl[v["ownership"].reindex(tl_car).isin(["Financed", "Leased"]).to_numpy()]
    rep.check("a lienholder or lessor is paid only on a total loss of a financed or leased car, never more than the "
              "settlement and one lender per car; every closed, paid total loss of a financed or leased car pays one",
              # (on the total loss itself, or under the car's gap cover, which is the lender's)
              ((fl["total_loss"] == "Y") | (fl["coverage_code"] == "GAP")).all()
              and (financed | (fl["owner_retained_salvage"] == "Y").to_numpy()).all()
              and (lien["amount"].to_numpy() <= loss.reindex(lien["claim_feature_id"]).to_numpy() + 0.005).all()
              and (pd.Series(lien["vendor_id"].to_numpy()).groupby(car).nunique() == 1).all()
              and owed["claim_feature_id"].isin(lien["claim_feature_id"]).all(),
              f"{len(lien):,} payments, ${lien['amount'].sum():,.0f}; "
              f"{v['ownership'].reindex(car).value_counts().to_dict()} (latest ownership)")
    kept = f.loc[f["owner_retained_salvage"] == "Y"].index
    leased_tl = feat[(feat["total_loss"] == "Y")
                     & (v["ownership"].reindex(c["insured_vehicle_id"].reindex(feat["claim_id"])).to_numpy() == "Leased")]
    # (the sales tax and title fees on the replacement are the lessee's own cost, reimbursed to them; so is the
    # deductible the lessee bore, when subrogation recovers it)
    to_lessee = pay[pay["claim_feature_id"].isin(leased_tl["claim_feature_id"]) & (pay["payment_type"] == "Loss")
                    & (pay["payee_type"] != "Lienholder") & ~pay["transaction_type"].isin(["Tax and Fees", DEDUCTIBLE_REIMBURSEMENT])]
    rep.check("an owner keeps the salvage only of a car owned outright (no lender is paid on it), and a leased car's "
              "settlement and supplements all go to the leasing company",
              not lien["claim_feature_id"].isin(kept).any() and len(to_lessee) == 0,
              f"{len(kept):,} owner-retained total losses, {len(leased_tl):,} leased total losses")
    # an injury claimant is paid jointly with an attorney only from the day the attorney is retained, and from then
    # on always (a void is made out like the check it cancels)
    inj = pay.assign(att=f["attorney_date"].reindex(pay["claim_feature_id"]).to_numpy(),
                     cvg=f["coverage_code"].reindex(pay["claim_feature_id"]).to_numpy())
    joint = inj["payee_type"].isin(["Claimant and Attorney", "Insured and Attorney"])
    after = inj["att"].notna() & (inj["payment_date"] >= inj["att"]) & inj["cvg"].isin(["BI", "UM"]) \
        & (inj["payment_type"] == "Loss") & (inj["transaction_type"] != "Void")
    rep.check("a claimant is paid jointly with an attorney only on or after the day the attorney was retained, and "
              "always after it",
              (inj.loc[joint, "payment_date"] >= inj.loc[joint, "att"]).all() and joint[after].all(),
              f"{joint.sum():,} joint payments; {(joint & inj['transaction_type'].eq('Partial Payment')).sum():,} of them "
              f"advances; {(~joint & inj['att'].notna() & inj['cvg'].isin(['BI', 'UM']) & (inj['payment_type'] == 'Loss')).sum():,} "
              "earlier payments on represented features went to the claimant alone")
    # identities as they stood: a claim's driver was on the policy on the loss date, and a payment to the insured
    # names someone on the policy on the payment date (the named insured can change later)
    d = drv.set_index("driver_id")
    who = clm["involved_driver_id"]
    loss_day = dt(clm["loss_date"]).to_numpy()
    on = ((dt(d["added_date"]).reindex(who).to_numpy() <= loss_day)
          & ~(dt(d["removed_date"]).reindex(who).to_numpy() <= loss_day)
          & (d["policy_id"].reindex(who).to_numpy() == clm["policy_id"].to_numpy()))
    # (by first name: a named insured who married since may now carry another surname than the one on the check).
    # The insured's own uninsured motorist claim pays the person injured, who was on the policy on the loss date
    # (a void is not a payment due to anyone: it carries the payee of the check it cancels, written while they lived,
    # so a stale check voided after the insured has died still names them)
    ins = pay[pay["payee_type"].isin(["Insured", "Insured and Attorney"]) & (pay["transaction_type"] != "Void")][
        ["payment_id", "claim_id", "payment_date", "payee_name"]]
    estate = ins["payee_name"].str.startswith("Estate of ")
    person = ins["payee_name"].str.removeprefix("Estate of ")
    ins = ins.assign(policy_id=c["policy_id"].reindex(ins["claim_id"]).to_numpy(),
                     loss_date=c["loss_date"].reindex(ins["claim_id"]).to_numpy(),
                     first_name=person.str.split(" ", n=1).str[0], person=person, estate=estate)
    m = ins.merge(drv[["policy_id", "first_name", "last_name", "added_date", "removed_date", "removal_reason"]],
                  on=["policy_id", "first_name"], how="left")
    on_day = lambda col: (m["added_date"] <= m[col]) & ~(m["removed_date"] <= m[col])
    # someone who has died since the loss is paid through their estate
    named = on_day("payment_date") | on_day("loss_date")
    same = named & pd.Series([str(a).startswith(f"{b} {c}") for a, b, c in zip(m["person"], m["first_name"], m["last_name"])],
                             index=m.index)
    dead = (m["removal_reason"] == "Deceased") & (m["removed_date"] <= m["payment_date"])
    right = (m["estate"] == dead) & same
    ok_pay, known = right.groupby(m["payment_id"]).any(), same.groupby(m["payment_id"]).any()
    rep.check("a payment due to an insured who has died goes to their estate, and only then",
              bool((ok_pay | ~known).all()), f"{int(estate.sum()):,} payments to an estate")
    rep.check("each claim's driver was on the policy on the loss date, and each payment to the insured (an uninsured "
              "motorist claimant's included) names someone on the policy on the loss or payment date",
              on.all() and named.groupby(m["payment_id"]).any().all(),
              f"{len(clm):,} claims ({(c['at_fault'] == 'N').sum():,} not at fault); {len(ins):,} payments to the insured, "
              f"{(~same.groupby(m['payment_id']).any()).sum():,} under a surname the insured has since changed")


def integrity_producers(rep, t: dict, valuation) -> None:
    """Producers leave and their books pass to colleagues: producer.end_date, policy_producer_history and
    policy.producer_id agree with each other and with the policies' terms. A producer works from start_date up to,
    not including, end_date. A policy is in force on a day one of its terms covers (from its effective date up to
    its cancellation or its expiry), and from its original inception to the first term the extract holds."""
    dt = pd.to_datetime
    valuation = pd.Timestamp(valuation)
    prod, pol, term, hist = t["producer"], t["policy"], t["policy_term"], t["policy_producer_history"]
    start, end = dt(prod["start_date"]), dt(prod["end_date"])
    left = end.notna()
    rep.check("a producer who left did so on a business day, after starting and by the valuation date",
              bool(business_day(prod["end_date"]).all() and (end[left] > start[left]).all() and (end[left] <= valuation).all()),
              f"{int(left.sum()):,} of {len(prod):,} producers have left" + (f", from {end.min().date()} to {end.max().date()}" if left.any() else ""))
    principal = prod["producer_code"].str.endswith("-01")
    # an agency's staff shrinks only when someone leaves: on each such day somebody who had started was still there
    mates = prod.loc[left, ["agency_id", "end_date"]].merge(prod[["agency_id", "start_date", "end_date"]], on="agency_id",
                                                           suffixes=("", "_mate"))
    working = (dt(mates["start_date"]) <= dt(mates["end_date"])) & ~(dt(mates["end_date_mate"]) <= dt(mates["end_date"]))
    staffed = working.groupby([mates["agency_id"], mates["end_date"]]).any()
    agents = t["agency"][t["agency"]["channel"] != "Direct"].set_index("agency_id")
    opened = prod.groupby("agency_id")["start_date"].min().reindex(agents.index)        # its first producer's first day
    rep.check("an agency's principal (producer code -01) never leaves, and an agency never has no producer working, "
              "from its appointment date on",
              bool((principal.groupby(prod["agency_id"]).sum().reindex(agents.index).fillna(0) == 1).all()
                   and not left[principal].any() and (opened <= agents["appointment_date"]).all() and staffed.all()),
              f"{int(principal.sum()):,} principals; {len(staffed):,} departures at {mates['agency_id'].nunique():,} agencies")

    h = hist.merge(pol[["policy_id", "agency_id", "producer_id", "original_inception_date"]].rename(columns={"producer_id": "current"}),
                   on="policy_id", how="left")
    h = h.sort_values(["policy_id", "from_date", "policy_producer_history_id"], kind="stable").reset_index(drop=True)
    frm, to = dt(h["from_date"]), dt(h["to_date"])
    first, last = ~h.duplicated("policy_id"), ~h.duplicated("policy_id", keep="last")
    chain = np.where(first, (frm == dt(h["original_inception_date"])) & (h["reason"] == "Wrote the Policy"),
                     (frm == to.shift(1)) & (h["reason"] == "Book Transfer"))
    sold = pol["producer_id"].notna()
    rep.check("an agent-written policy's producer history starts at its inception with the producer who wrote it, each "
              "later row is a book transfer starting the day the row before it ends, and only the last row is open; "
              "direct business has no producer and no history",
              bool(chain.all() and (to.isna() == last).all() and (to[~last] > frm[~last]).all()
                   and hist["policy_producer_history_id"].is_unique
                   and set(hist["policy_id"]) == set(pol.loc[sold, "policy_id"])
                   and (sold == (pol["distribution_channel"] != "Direct")).all()),
              f"{len(hist):,} rows for {int(first.sum()):,} policies, {int((~first).sum()):,} of them transfers; "
              f"{h.groupby('policy_id').size().max() if len(h) else 0} producers at most on one policy")
    rep.check("policy.producer_id is the last producer in the policy's history",
              bool((h.loc[last, "producer_id"].to_numpy() == h.loc[last, "current"].to_numpy()).all()),
              f"{int((h.loc[first, 'producer_id'].to_numpy() != h.loc[first, 'current'].to_numpy()).sum()):,} policies are no "
              "longer with the producer who wrote them")

    who = prod.set_index("producer_id").reindex(h["producer_id"])
    p_start, p_end = dt(who["start_date"]).reset_index(drop=True), dt(who["end_date"]).reset_index(drop=True)
    there = (who["agency_id"].to_numpy() == h["agency_id"].to_numpy()) & (p_start <= frm) & ~(p_end <= frm)
    rep.check("the producer who wrote a policy worked at its agency on its inception date: started by then, not yet gone",
              bool(there[first].all()), f"{int(first.sum()):,} policies written by {h.loc[first, 'producer_id'].nunique():,} producers")

    tm = term[["policy_id", "effective_date", "expiration_date", "cancel_date"]]
    first_term = dt(term.groupby("policy_id")["effective_date"].min())
    inception = dt(pol.set_index("policy_id")["original_inception_date"])

    def in_force(policy_id, day) -> np.ndarray:
        q = pd.DataFrame({"policy_id": np.asarray(policy_id), "day": np.asarray(day), "i": np.arange(len(policy_id))})
        j = q.merge(tm, on="policy_id")
        covers = (dt(j["effective_date"]) <= j["day"]) & (j["day"] < dt(j["cancel_date"].fillna(j["expiration_date"])))
        covered = covers.groupby(j["i"]).any().reindex(q["i"], fill_value=False).to_numpy().astype(bool)
        early = ((inception.reindex(q["policy_id"]).to_numpy() <= q["day"].to_numpy())
                 & (q["day"].to_numpy() < first_term.reindex(q["policy_id"]).to_numpy()))
        return covered | early

    # a row ends the day its producer leaves; an open row's producer is still there, or left once the cover had ended
    kept = (last & p_end.notna()).to_numpy()
    orphan = in_force(h.loc[kept, "policy_id"], p_end[kept])
    rep.check("every producer in a policy's history is of the policy's agency and worked there over the whole row; a "
              "policy in force the day its producer left passed to a colleague, and one that had ended stays with them",
              bool(there.all() and (to[~last] <= p_end[~last]).all() and not orphan.any()),
              f"{int(kept.sum()):,} ended policies are with a producer who has since left")
    moved = (~first).to_numpy()
    giver = h["producer_id"].shift(1)[moved]            # the producer on the policy's row before
    rep.check("a book transfer is dated the day the producer before left, by the valuation date, and moves only policies "
              "in force that day",
              bool((frm[moved] == p_end.shift(1)[moved]).all() and (frm <= valuation).all()
                   and in_force(h.loc[moved, "policy_id"], frm[moved]).all()),
              f"{int(moved.sum()):,} transfers of {h.loc[moved, 'policy_id'].nunique():,} policies from {giver.nunique():,} "
              f"producers who left; {int(h.loc[moved, 'producer_id'].groupby(giver).nunique().gt(1).sum()):,} books were split")
    # a policy's first row is made when the policy is written (integrity_identifiers), a transfer on its day
    opening = term.sort_values(["policy_id", "term_number"], kind="stable").groupby("policy_id").head(1).set_index("policy_id")
    written = opening["offer_date"].where(opening["business_type"] == "New",
                                          pol.set_index("policy_id")["original_inception_date"].reindex(opening.index))
    made = written.reindex(hist["policy_id"]).to_numpy().astype(str)
    made = pd.Series(np.where(hist["reason"] == "Wrote the Policy", made, hist["from_date"].to_numpy().astype(str)))
    rep.check("a policy's producer history is numbered in the order its rows were made: the first when the policy was "
              "written, a transfer on its day",
              bool(made.iloc[np.argsort(hist["policy_producer_history_id"].to_numpy(), kind="stable")].is_monotonic_increasing))


def recoveries_ahead(pay: pd.DataFrame) -> pd.Index:
    """The features that on some payment date had recovered (salvage and subrogation) more than they had paid in
    loss by then."""
    flow = pay[pay["payment_type"].isin(["Loss", "Salvage Recovery", "Subrogation Recovery"])]
    flow = flow.assign(paid=np.where(flow["payment_type"] == "Loss", flow["amount"], 0.0),
                       back=np.where(flow["payment_type"] == "Loss", 0.0, -flow["amount"]))
    run = flow.groupby(["claim_feature_id", "payment_date"])[["paid", "back"]].sum().groupby(level=0).cumsum()
    return run[run["back"] > run["paid"] + 0.005].index.get_level_values(0).unique()


# Passive immobilizers on 2015-19 Kias and Hyundais as HLDI Bulletin 38(28), December 2021, Table 1 documents them:
# series where it was not available, and series where it was standard (those its table of optional and unavailable
# series leaves out, and two it marks standard)
KH_NO_IMMOBILIZER = [("Kia", "Rio", 2015, 2019), ("Hyundai", "Accent", 2015, 2017)]
KH_STANDARD_IMMOBILIZER = [("Kia", "Sorento", 2017, 2019), ("Hyundai", "Veloster", 2019, 2019)] + [
    (mk, md, 2015, 2019) for mk, md in (("Hyundai", "Azera"), ("Hyundai", "Equus"), ("Hyundai", "Genesis"),
                                         ("Hyundai", "Genesis Coupe"), ("Hyundai", "Ioniq"), ("Kia", "Cadenza"),
                                         ("Kia", "K900"), ("Kia", "Niro"), ("Kia", "Stinger"))]


def integrity_vehicles(rep, vmy, veh, risk, clm, vtruth=None, pol=None) -> None:
    """The make, model and model-year catalog and the vehicles that point to it. `pol`: the policies, to tell the cars
    that joined after a policy began (bought then) from those it began with."""
    rep.check("each make, model and model year appears once in the vehicle catalog",
              not vmy.duplicated(["make", "model", "model_year"]).any() and vmy["vehicle_model_year_id"].is_unique,
              f"{len(vmy):,} model years of {vmy.groupby(['make', 'model']).ngroups:,} models from {vmy['make'].nunique()} makes")
    known = vmy.set_index("vehicle_model_year_id")
    rep.check("insured vehicles and claims point to catalog rows, a claim to its vehicle's",
              veh["vehicle_model_year_id"].isin(known.index).all() and clm["vehicle_model_year_id"].isin(known.index).all()
              and (veh.set_index("insured_vehicle_id")["vehicle_model_year_id"].reindex(clm["insured_vehicle_id"]).to_numpy()
                   == clm["vehicle_model_year_id"].to_numpy()).all())
    years = risk.groupby("model_year")["earned_exposure"].sum()
    first = int(vmy["model_year"].min())
    at, after = years.get(first, 0.0), years.reindex(range(first + 1, first + 4)).fillna(0).mean()
    rep.check("no pile-up of older cars at the catalog's first model year", at <= 1.5 * after + 10,
              f"{first}: {at:,.0f} car-years, the next three years {after:,.0f} each on average", statistical=True)
    x = veh.merge(vmy, on="vehicle_model_year_id")
    cohort = x["make"].isin(["Kia", "Hyundai"]) & (x["fuel_type"] != "Electric") & x["model_year"].between(2011, 2021)
    has = x["anti_theft_device"] == "Y"
    of = lambda spans: np.logical_or.reduce([(x["make"] == mk) & (x["model"] == md) & x["model_year"].between(y0, y1)
                                             for mk, md, y0, y1 in spans])
    none_, std_ = of(KH_NO_IMMOBILIZER), of(KH_STANDARD_IMMOBILIZER)
    # where it was an option some cars have it and some not (the book has enough of the big series to show both)
    opt_ = cohort & ~none_ & ~std_ & x["model"].isin(["Elantra", "Sonata", "Optima", "Forte", "Soul", "Sportage", "Tucson"])
    exposure = "" if vtruth is None else "; the answer key's theft-wave exposure is exactly the 2011-21 Kias and Hyundais without one"
    ok_truth = True
    if vtruth is not None:
        flag = vtruth.set_index("insured_vehicle_id")["kia_hyundai_theft_exposure"].reindex(x["insured_vehicle_id"]).to_numpy() == "Y"
        ok_truth = bool((flag == (cohort & ~has).to_numpy()).all())
    rep.check("2011-21 Kias and Hyundais have an immobilizer as their series did that model year (HLDI): none on the "
              "series without one, always on those with it standard, on some cars of those offering it" + exposure,
              bool((~has[none_]).all() and has[std_].all() and has[opt_].any() and (~has[opt_]).any()) and ok_truth,
              f"{cohort.sum():,} cars, {has[cohort].mean():.0%} with an immobilizer ({(~has[cohort]).sum():,} without, the theft "
              f"wave's); {none_.sum():,} on series without one, {std_.sum():,} on series with it standard; anti-theft on "
              f"{has[~cohort].mean():.0%} of other cars, automatic emergency braking on {(x['automatic_emergency_braking'] == 'Y').mean():.0%}")
    # (a car that joined after the policy began was bought then, as a replacement or as an extra car)
    began = pol.set_index("policy_id")["original_inception_date"].reindex(x["policy_id"]).to_numpy() if pol is not None else None
    joined = x["replaces_insured_vehicle_id"].notna() if began is None else (x["added_date"].to_numpy() > began)
    lease = x[joined & (x["ownership"] == "Leased")]
    rep.check("a car taken on a new lease when it joined the policy (a replacement or an extra car) is new (its model year "
              "no older than the year before)",
              (pd.to_datetime(lease["added_date"]).dt.year - lease["model_year"] <= 1).all(),
              f"{len(lease):,} leased cars that joined after the policy began, {int(lease['replaces_insured_vehicle_id'].isna().sum()):,} "
              f"of them extra cars")
    drawn = vmy[vmy["vehicle_model_year_id"].isin(veh["vehicle_model_year_id"])]
    print(f"  {drawn.groupby(['make', 'model']).ngroups:,} models from {drawn['make'].nunique()} makes are insured; "
          f"top makes {veh.merge(vmy, on='vehicle_model_year_id')['make'].value_counts(normalize=True).head(6).round(3).to_dict()}")


def integrity_telematics(rep, enrol, scores, risk, term, valuation, pol=None, veh=None, drv=None) -> None:
    """The telematics program: enrollments, scores and the discounts rated on each exposure row."""
    dt = lambda x: pd.to_datetime(x)
    e = enrol.set_index("enrollment_id")
    if pol is not None:
        inception = dt(pol.set_index("policy_id")["original_inception_date"])
        added_v = dt(veh.set_index("insured_vehicle_id")["added_date"]).reindex(scores["insured_vehicle_id"]).to_numpy()
        added_d = dt(drv.set_index("driver_id")["added_date"]).reindex(scores["driver_id"]).to_numpy()
        start = dt(scores["period_start_date"]).to_numpy()
        rep.check("a policy joins the program after it was written, and a car is scored only while it and its "
                  "driver are on the policy",
                  (dt(enrol["enrollment_date"]).to_numpy() >= inception.reindex(enrol["policy_id"]).to_numpy()).all()
                  and (start >= added_v).all() and (start >= added_d).all())
    rep.check("enrollments end after they start and by the valuation date",
              (e["end_date"].isna() | (dt(e["end_date"]) >= dt(e["enrollment_date"]))).all()
              and (dt(e["enrollment_date"]) <= valuation).all() and (dt(e["end_date"]).dropna() <= valuation).all(),
              f"{len(enrol):,} enrollments; {enrol['device_type'].value_counts().to_dict()}; ended {enrol['end_reason'].value_counts().to_dict()}")
    s_ = scores
    within = (dt(s_["period_start_date"]) >= dt(e["enrollment_date"]).reindex(s_["enrollment_id"]).to_numpy()) \
        & (dt(s_["period_end_date"]) <= dt(e["end_date"]).reindex(s_["enrollment_id"]).fillna(pd.Timestamp.max).to_numpy())
    rule = np.round(np.clip((s_["driving_score"] - 45) / 50, 0, 1) * 30)
    scored = s_["driving_score"].notna()
    rep.check("scores fall inside their enrollment, cover their stated days, and earn the published discount",
              within.all() and ((dt(s_["period_end_date"]) - dt(s_["period_start_date"])).dt.days == s_["days_monitored"]).all()
              and s_.loc[scored, "driving_score"].between(1, 100).all()
              and ((s_.loc[scored, "earned_discount_pct"] == rule[scored]) | (s_.loc[scored, "earned_discount_pct"] == 0)).all(),
              f"{len(s_):,} scores, mean {s_['driving_score'].mean():.1f}, average earned discount {s_['earned_discount_pct'].mean():.1f}%")
    # the device counts whole events over whole miles: each rate per 100 miles is a whole number of events over the
    # miles driven (none over none)
    whole = []
    for col in ("hard_brakes_per_100_miles", "rapid_accelerations_per_100_miles"):
        miles, rate = s_["miles_driven"].to_numpy(dtype=float), s_[col].to_numpy(dtype=float)
        events = np.round(rate * miles / 100)
        again = np.where(miles > 0, np.round(100 * events / np.maximum(miles, 1), 2), 0.0)
        whole.append(np.isclose(again, rate, rtol=0, atol=1e-9))
    rep.check("each hard-braking and rapid-acceleration rate is a whole number of events over the miles driven",
              bool(np.logical_and(*whole).all()),
              f"{(~whole[0]).sum():,} and {(~whole[1]).sum():,} rates that are not; "
              f"{(s_['hard_brakes_per_100_miles'] == 0).sum():,} periods without a hard brake")
    plug = e["device_type"].reindex(s_["enrollment_id"]).to_numpy() == "Plug-in Device"
    phone = s_["phone_use_minutes_per_100_miles"]
    rep.check("a plug-in device records no phone use and the other devices always do; any mileage takes a trip",
              phone[plug].isna().all() and phone[~plug].notna().all()
              and ((s_["miles_driven"] > 0) == (s_["trips"] > 0)).all(),
              f"{plug.sum():,} plug-in scores without phone use")
    # a score is one driver's driving of one car: the driver is the car's rated driver (exposure rows) on every day
    # scored, and a period before the car's first exposure row is its first row's driver (the opening assignment)
    x = s_[["score_id", "insured_vehicle_id", "driver_id", "period_start_date", "period_end_date"]].merge(
        risk[["insured_vehicle_id", "driver_id", "coverage_start_date", "coverage_end_date"]], on="insured_vehicle_id",
        suffixes=("", "_rated"))
    x = x[(x["period_start_date"] < x["coverage_end_date"]) & (x["period_end_date"] > x["coverage_start_date"])]
    other = x.loc[x["driver_id"] != x["driver_id_rated"], "score_id"].nunique()
    nxt = s_[["enrollment_id", "insured_vehicle_id", "period_start_date", "driver_id"]].merge(
        s_[["enrollment_id", "insured_vehicle_id", "period_end_date", "driver_id"]], left_on=["enrollment_id", "insured_vehicle_id", "period_start_date"],
        right_on=["enrollment_id", "insured_vehicle_id", "period_end_date"], suffixes=("", "_before"))
    split = int((nxt["driver_id"] != nxt["driver_id_before"]).sum())
    first = risk.sort_values(["insured_vehicle_id", "coverage_start_date"], kind="stable").groupby("insured_vehicle_id").head(1)
    first = first.set_index("insured_vehicle_id")
    before = s_["period_end_date"].to_numpy() <= first["coverage_start_date"].reindex(s_["insured_vehicle_id"]).to_numpy()
    opening = s_[before]
    rep.check("each score is the driving of the driver assigned to the car on the days scored (by the exposure rows; "
              "the opening assignment before the car's first row)",
              other == 0 and (opening["driver_id"].to_numpy()
                              == first["driver_id"].reindex(opening["insured_vehicle_id"]).to_numpy()).all()
              and s_.loc[~before, "score_id"].isin(x["score_id"]).all(),
              f"{other:,} scores overlap another driver's exposure; {before.sum():,} scores before the car's first exposure row; "
              f"{split:,} scoring periods split where the car's driver changed")
    # the discount a car is rated with at the start of a term is the days-weighted average of the discounts its scores
    # applied to that term earned (rounded half up), or the participation discount if none of them was scored
    ap = s_[s_["applied_to_policy_term_id"].notna() & s_["driving_score"].notna()]
    g = ap.assign(w=ap["days_monitored"] * ap["earned_discount_pct"]).groupby(
        ["applied_to_policy_term_id", "insured_vehicle_id"])[["w", "days_monitored"]].sum()
    rule_pct = np.floor((2 * g["w"] + g["days_monitored"]) / (2 * g["days_monitored"]))
    applied = term.set_index("policy_term_id").reindex(s_["applied_to_policy_term_id"].dropna().astype(int))
    rep.check("a score's discount applies to a later term of the same policy, starting on or after the period scored",
              (applied["effective_date"].to_numpy() >= s_.loc[s_["applied_to_policy_term_id"].notna(), "period_end_date"].to_numpy()).all()
              and (applied["policy_id"].to_numpy() == s_.loc[s_["applied_to_policy_term_id"].notna(), "policy_id"].to_numpy()).all())
    first_rows = risk[(risk["endorsement_number"] == 0) & (risk["telematics_enrolled"] == "Y")]
    want = rule_pct.reindex(pd.MultiIndex.from_arrays([first_rows["policy_term_id"], first_rows["insured_vehicle_id"]])).fillna(5)
    rep.check("each enrolled car starts a term on the days-weighted discount its scores for that term earned, or 5% if "
              "none was scored", (first_rows["telematics_discount_pct"].to_numpy() == want.to_numpy()).all(),
              f"{len(first_rows):,} enrolled car-terms")
    on = risk[risk["telematics_enrolled"] == "Y"].merge(term[["policy_term_id", "offer_date"]], on="policy_term_id")
    j = on[["exposure_id", "policy_id", "coverage_start_date", "offer_date"]].merge(
        enrol[["policy_id", "enrollment_date", "end_date"]], on="policy_id")
    ok = (dt(j["enrollment_date"]) <= dt(j["coverage_start_date"])) \
        & (j["end_date"].isna() | (dt(j["end_date"]) >= dt(j["offer_date"])))
    rep.check("rows rated in the program belong to an enrollment that began by the row's start and was live when its term "
              "was offered; other rows carry no telematics discount",
              on["exposure_id"].isin(j.loc[ok, "exposure_id"]).all() and (risk.loc[risk["telematics_enrolled"] == "N", "telematics_discount_pct"] == 0).all()
              and risk["telematics_discount_pct"].between(0, 30).all())


def writeoff_known(veh, clm, feat) -> pd.DataFrame:
    """The day the company knew a car written off or wrecked had gone, where that was later than its removal: a car
    claimed here (a physical damage, rental or towing feature) is taken off once the claim is reported, its removal
    backdated to the day after the loss. One row per such car: insured_vehicle_id, removed_date and known (the
    claim's report date)."""
    gone = veh[veh["removal_reason"].isin(["Total Loss", "Destroyed or Stolen"])][["insured_vehicle_id", "removed_date"]]
    pdc = feat.loc[feat["coverage_code"].isin(["COLL", "COMP", "RENT", "TOW", "UMPD"]), "claim_id"]
    c = clm.loc[clm["claim_id"].isin(pdc), ["insured_vehicle_id", "loss_date", "report_date"]]
    c = c.assign(removed_date=(pd.to_datetime(c["loss_date"]) + pd.Timedelta(days=1)).dt.strftime("%Y-%m-%d"))
    hit = gone.merge(c, on=["insured_vehicle_id", "removed_date"])
    return hit.groupby(["insured_vehicle_id", "removed_date"])["report_date"].max().rename("known").reset_index()


def known_in_force(rows, day, gone_known=None) -> np.ndarray:
    """Which exposure rows (with every row of their terms) were in force on `day` (aligned with rows) as the company
    knew the policy then: rows rated by that day, and a row that ended at a change learned of later still running (a
    car written off before the day but reported after it, and the other cars' rows re-rated from the day after the
    loss once it was reported). A row's end is known when the term's rows starting where it ends were rated, or, with
    none, when its car was known to have gone (`gone_known`, by exposure row; otherwise its end)."""
    key = ["policy_term_id", "coverage_start_date"]
    nxt = rows.groupby(key)["rating_date"].min()
    succ = nxt.reindex(pd.MultiIndex.from_arrays([rows["policy_term_id"], rows["coverage_end_date"]])).to_numpy()
    end = rows["coverage_end_date"].to_numpy()
    if gone_known is not None:
        end = np.where(pd.isna(gone_known), end, gone_known)
    end_known = np.where(pd.isna(succ), end, succ)
    day = np.asarray(day)
    return ((rows["coverage_start_date"].to_numpy() <= day) & (rows["rating_date"].to_numpy() <= day)
            & ((rows["coverage_end_date"].to_numpy() > day) | (end_known > day)))


def integrity_renewals(rep, offers, term, risk, valuation, veh=None, clm=None, feat=None) -> None:
    """Renewal offers: each is dated inside its expiring term and made from the policy as it stood on the offer date,
    as the company knew it then (the expiring term's exposure rows in force that day, rated by then: a car written off
    before the offer but reported after it is still on it), and its outcome agrees with the policy terms."""
    o = offers
    t = term.set_index("policy_term_id")
    exp = t.reindex(o["expiring_policy_term_id"])
    val = str(pd.Timestamp(valuation).date())
    rep.check("each renewal offer is made during its expiring term, by the valuation date, for the term that follows",
              (exp["policy_id"].to_numpy() == o["policy_id"].to_numpy()).all()
              and (o["offer_date"].to_numpy() >= exp["effective_date"].to_numpy()).all()
              and (o["offer_date"] < o["renewal_effective_date"]).all() and (o["offer_date"] <= val).all()
              and (exp["expiration_date"].to_numpy() == o["renewal_effective_date"].to_numpy()).all()
              and not o["expiring_policy_term_id"].duplicated().any(),
              f"{len(o):,} offers: {o['outcome'].value_counts().to_dict()}")
    # the snapshot: the vehicles and the premium in force on the offer date, as the company knew them that day
    cols = ["policy_term_id", "insured_vehicle_id", "coverage_start_date", "coverage_end_date", "rating_date", "total_premium"]
    r = risk[cols].merge(o[["renewal_offer_id", "expiring_policy_term_id", "offer_date"]], left_on="policy_term_id",
                         right_on="expiring_policy_term_id")
    gk = None
    if veh is not None:
        wk = writeoff_known(veh, clm, feat)
        gk = r[["insured_vehicle_id", "coverage_end_date"]].merge(
            wk, left_on=["insured_vehicle_id", "coverage_end_date"], right_on=["insured_vehicle_id", "removed_date"],
            how="left")["known"].to_numpy()
    held = known_in_force(r, r["offer_date"].to_numpy(), gk)
    later = held & (r["coverage_end_date"] <= r["offer_date"])
    r_all, r = r, r[held]
    g = r.groupby("renewal_offer_id").agg(n=("total_premium", "size"), prem=("total_premium", "sum")).reindex(o["renewal_offer_id"]).fillna(0)
    # a term written before a write-off was reported is re-rated back to its start on the report day (its first rows
    # rated then): an offer made before the report saw it as written, its written premium for its cars and the lost one
    if veh is not None:
        tt = term.set_index("policy_term_id")
        first = r_all[r_all["coverage_start_date"] == tt["effective_date"].reindex(r_all["policy_term_id"]).to_numpy()]
        redo = first.groupby("renewal_offer_id").agg(n=("total_premium", "size"), rated=("rating_date", "min"),
                                                       term_id=("policy_term_id", "first"), offer=("offer_date", "first"))
        redo = redo[(redo["rated"] > tt["rating_date"].reindex(redo["term_id"]).to_numpy()) & (redo["rated"] > redo["offer"])]
        if len(redo):
            lost = writeoff_known(veh, clm, feat).merge(veh[["insured_vehicle_id", "policy_id"]], on="insured_vehicle_id")
            x = redo.join(tt[["policy_id", "effective_date", "written_premium"]], on="term_id").reset_index().merge(lost, on="policy_id")
            x = x[(x["removed_date"] <= x["effective_date"]) & (x["known"] == x["rated"])]
            n_lost = x.groupby("renewal_offer_id").size()
            g.loc[redo.index, "n"] = redo["n"] + n_lost.reindex(redo.index).fillna(0)
            g.loc[redo.index, "prem"] = tt["written_premium"].reindex(redo["term_id"]).to_numpy()
        # a renewal cancelled from its first day, the policy having ended before it (its last car written off and reported
        # after the renewal date), has no rows: an offer made before the report saw it as written, with the lost cars
        void = term[(term["cancel_date"] == term["effective_date"]) & ~term["policy_term_id"].isin(risk["policy_term_id"])]
        vo = o[o["expiring_policy_term_id"].isin(void["policy_term_id"])][["renewal_offer_id", "expiring_policy_term_id",
                                                                           "offer_date", "policy_id"]]
        if len(vo):
            lost = writeoff_known(veh, clm, feat).merge(veh[["insured_vehicle_id", "policy_id"]], on="insured_vehicle_id")
            x = vo.merge(tt[["effective_date"]], left_on="expiring_policy_term_id", right_index=True).merge(lost, on="policy_id")
            x = x[(x["removed_date"] <= x["effective_date"]) & (x["known"] > x["offer_date"])]
            g.loc[vo["renewal_offer_id"], "n"] = x.groupby("renewal_offer_id").size().reindex(vo["renewal_offer_id"]).fillna(0).to_numpy()
            g.loc[vo["renewal_offer_id"], "prem"] = tt["written_premium"].reindex(vo["expiring_policy_term_id"]).to_numpy()
    rep.check("each offer covers the vehicles in force on its offer date as the company then knew them, at the premium "
              "they were then insured for (a car written off before the offer and reported after it is still on it)",
              (g["n"].to_numpy() == o["vehicles_offered"].to_numpy()).all()
              and np.allclose(g["prem"].to_numpy(), o["expiring_premium"].to_numpy(), atol=0.05),
              f"{(o['vehicles_offered'] == 0).sum():,} offers with no vehicle on the policy that day (a replacement to come); "
              f"{later.sum():,} rows ended by a change learned of after the offer")
    # outcomes
    ren = o[o["outcome"] == "Renewed"]
    new = t.reindex(ren["renewal_policy_term_id"].astype(int))
    # (a term already running on the start date was renewed before the extract: its offer is not in it)
    later = term["term_number"] > term.groupby("policy_id")["term_number"].transform("min")
    renewals = term.loc[(term["business_type"] == "Renewal") & later, "policy_term_id"]
    # a renewal is rated on its offer date, or on its revised offer's date after a household change; one whose terms the
    # customer changed at the renewal (a plan, limits, cover, a declared use or mileage) on the renewal date itself,
    # revised before or not (integrity_audit_v1118_renewals)
    rated, rev = new["rating_date"].to_numpy().astype(str), ren["revised_offer_date"].fillna("").to_numpy().astype(str)
    offered, eff = ren["offer_date"].to_numpy().astype(str), ren["renewal_effective_date"].to_numpy().astype(str)
    at_renewal = rated == eff
    as_rated = np.where(rev == "", (rated == offered) | at_renewal, (rev > offered) & (rev <= eff) & ((rated == rev) | at_renewal))
    rep.check("every renewal term after the first in the data is a renewed offer, with the offer's date, rated on it, on "
              "its revised offer's date after a household change, or on the renewal date when the customer changed its "
              "terms then",
              set(ren["renewal_policy_term_id"].astype(int)) == set(renewals) and len(ren) == len(renewals)
              and (new["offer_date"].to_numpy() == ren["offer_date"].to_numpy()).all()
              and (new["effective_date"].to_numpy() == ren["renewal_effective_date"].to_numpy()).all()
              and bool(as_rated.all())
              and o.loc[o["outcome"] != "Renewed", "renewal_policy_term_id"].isna().all(),
              f"{ren['revised_offer_date'].notna().sum():,} renewals revised after a household change; "
              f"{int(at_renewal.sum()):,} rated on the renewal date")
    nr = o[o["outcome"].isin(["Company Non-Renewal", "Insured Did Not Renew"])]
    nr_terms = term[term["nonrenewal_reason"].notna()]
    rep.check("every non-renewed term has one offer whose outcome is its non-renewal reason",
              t["nonrenewal_reason"].reindex(nr["expiring_policy_term_id"]).tolist() == nr["outcome"].tolist()
              and set(nr["expiring_policy_term_id"]) == set(nr_terms["policy_term_id"]))
    cx = exp["cancel_date"].notna().to_numpy()
    # (a cancellation from the day after the last car was written off is known only once the claim is reported)
    seen = exp["cancel_date"].fillna("").to_numpy().astype(object)
    if veh is not None:
        # (known when the company knew every car had gone: the latest report of a write-off in the term up to then)
        wk = writeoff_known(veh, clm, feat).merge(veh[["insured_vehicle_id", "policy_id"]], on="insured_vehicle_id")
        ec = pd.DataFrame({"i": np.arange(len(exp)), "policy_id": exp["policy_id"].to_numpy(),
                           "s": exp["effective_date"].to_numpy(), "c": exp["cancel_date"].fillna("").to_numpy(),
                           "request": (exp["cancel_reason"] == "Insured Request").to_numpy()})
        ec = ec[ec["request"] & (ec["c"] != "")]
        # (only a cancellation for want of a car: none left on the policy that day. A customer's own cancellation with
        # a car still on it is known the day it is made, though a car written off earlier in the term is reported later)
        vc = veh[["policy_id", "added_date", "removed_date"]].merge(ec[["i", "policy_id", "c"]], on="policy_id")
        left = vc[(vc["added_date"] <= vc["c"]) & ~(vc["removed_date"] <= vc["c"])]["i"].unique()
        ec = ec[~ec["i"].isin(left)].merge(wk, on="policy_id")
        # (a renewal cancelled from its first day, the policy having ended before it: by the write-off before it)
        ec = ec[((ec["removed_date"] > ec["s"]) & (ec["removed_date"] <= ec["c"]))
                | ((ec["c"] == ec["s"]) & (ec["removed_date"] <= ec["c"]) & (ec["known"] > ec["c"]))]
        kk = np.full(len(exp), "", dtype=object)
        top = ec.groupby("i")["known"].max()
        kk[top.index.to_numpy()] = top.to_numpy()
        kk = kk.astype(str)
        seen = np.where(kk > seen.astype(str), kk, seen)
    # (a cancellation the company learned of only after the renewal took effect, backdated to the day after the last car
    # was written off, does not decide the offer: the renewal was decided as the policy then stood, integrity_audit_v1112)
    by_eff = seen.astype(str) <= o["renewal_effective_date"].to_numpy().astype(str)
    cbr = cx & by_eff
    rep.check("an offer ends 'Canceled Before Renewal' exactly when its expiring term was canceled after the offer date, "
              "or before it but known only after it (a cancellation backdated to a write-off reported later), and known "
              "by the renewal date",
              ((o["outcome"] == "Canceled Before Renewal").to_numpy() == cbr).all()
              and (seen[cx].astype(str) > o.loc[cx, "offer_date"].to_numpy().astype(str)).all(),
              f"{(cx & (exp['cancel_date'].fillna('').to_numpy() <= o['offer_date'].to_numpy())).sum():,} offers sent after a "
              f"backdated cancellation not yet known; {(cx & ~by_eff).sum():,} known only after the renewal date")
    pending = o["outcome"] == "Pending"
    company = o["underwriting_decision"] == "Non-Renew"
    rep.check("a renewal is pending only when it takes effect after the valuation date; a company non-renewal is never "
              "sent a telematics offer or a revision",
              (o.loc[pending, "renewal_effective_date"] > val).all() and (ren["renewal_effective_date"] <= val).all()
              and (company == (o["outcome"] == "Company Non-Renewal") | (company & (o["outcome"] == "Canceled Before Renewal"))).all()
              and o.loc[company, "telematics_opt_in"].isna().all() and o.loc[company, "revised_offer_date"].isna().all(),
              f"{pending.sum():,} pending; telematics opt-in {o['telematics_opt_in'].value_counts().to_dict()}")


def integrity_limits(rep, f) -> None:
    """Every coverage's payments against the terms on the risk row the claim arose under. `f` is the
    coverage features joined to their claim's risk row. Amounts are compared to the cent."""
    cent = 0.005
    paid, code, claim = f["paid_loss"], f["coverage_code"], f["claim_id"]
    split = lambda col, i: f[col].str.split("/").str[i].astype(float) * 1000
    by_accident = lambda m, x: x[m].groupby(claim[m]).sum()
    first = lambda m, x: x[m].groupby(claim[m]).first()
    bi, um, uim = code == "BI", code == "UM", f["um_uim_type"] == "Underinsured"
    rep.check("bodily injury payments stay within the per-person and per-accident limits",
              (paid[bi] <= split("bi_limit", 0)[bi] + cent).all()
              and (by_accident(bi, paid) <= first(bi, split("bi_limit", 1)) + cent).all(),
              f"{(by_accident(bi, paid) >= first(bi, split('bi_limit', 1)) - cent).sum():,} accidents paid the per-accident limit in full")
    rep.check("property damage and medical payments stay within their limits",
              (paid[code == "PD"] <= f.loc[code == "PD", "pd_limit"] + cent).all()
              and (paid[code == "MED"] <= f.loc[code == "MED", "med_pay_limit"] + cent).all())
    offset = f["other_insurer_payment"].fillna(0)
    # (what the at-fault driver's insurer paid is known once it tenders its limit, before the company pays: an
    # underinsured feature still open and unpaid may not know it yet)
    known = f["other_insurer_payment"].notna()
    waiting = uim & ~known
    rep.check("uninsured and underinsured motorist payments stay within the per-person and per-accident limits, "
              "less what the at-fault driver's insurer paid, known on every underinsured feature paid or closed",
              (paid[um] <= split("um_limit", 0)[um] - offset[um] + cent).all()
              and (by_accident(um, paid) <= first(um, split("um_limit", 1)) - by_accident(um, offset) + cent).all()
              and (um == f["um_uim_type"].notna()).all() and not (known & ~uim).any()
              and not (waiting & ((f["feature_status"] == "Closed") | (paid > 0))).any(),
              f"{(um & ~uim).sum():,} uninsured and {uim.sum():,} underinsured motorist features, "
              f"{int(waiting.sum()):,} of them awaiting the other insurer's tender")
    rep.check("underinsured motorist claims arise only on policies whose uninsured motorist limits are above the "
              "25/50 minimum (215 ILCS 5/143a-2(4))", not (uim & (f["um_limit"] == "25/50")).any(),
              f"{uim.sum():,} underinsured features: {f.loc[uim, 'um_limit'].value_counts().to_dict()}")
    # a vehicle is worth at most its value on the risk row (rounded to $10), and the deductible comes off
    value = f["vehicle_value"] + 5
    glass_free = (f["cause_of_loss"] == "GLASS") & (f["full_glass_coverage"] == "Y")
    comp_ded = np.where(glass_free, 0, f["comprehensive_deductible"])
    # (the sales tax and title fees reimbursed on a total loss come on top: 215 ILCS 5/154.9; so does the insured's
    # deductible passed on out of a subrogation recovery, which is the other insurer's money: 215 ILCS 5/143b)
    tax = f["paid_tax_and_fees"] if "paid_tax_and_fees" in f else pd.Series(0.0, index=f.index)
    passed_on = f["paid_deductible_reimbursement"] if "paid_deductible_reimbursement" in f else pd.Series(0.0, index=f.index)
    car = paid - tax - passed_on
    # (uninsured motorist property damage pays the car's value up to its limit, less its deductible)
    umpd_cap = (np.minimum(value, UMPD_LIMIT) - UMPD_DEDUCTIBLE).clip(lower=0)
    rep.check("collision, comprehensive and uninsured motorist property damage payments stay within the vehicle's value "
              "(and that last coverage's limit) less the deductible (the tax and fees on a total loss, and a deductible "
              "passed on out of a subrogation recovery, aside)",
              (car[code == "COLL"] <= (value - f["collision_deductible"]).clip(lower=0)[code == "COLL"] + cent).all()
              and (car[code == "COMP"] <= (value - comp_ded).clip(lower=0)[code == "COMP"] + cent).all()
              and (car[code == "UMPD"] <= umpd_cap[code == "UMPD"] + cent).all())
    taxed = tax > 0
    rep.check("tax and fees are reimbursed only on a total loss whose owner did not keep the wreck, for no more than "
              "the sales tax on the car's value and the title fees",
              (code[taxed].isin(["COLL", "COMP", "UMPD"]) & (f.loc[taxed, "total_loss"] == "Y")
               & (f.loc[taxed, "owner_retained_salvage"] == "N")).all()
              and (tax[taxed] <= value[taxed] * MAX_SALES_TAX_RATE + TITLE_FEES + cent).all()
              and (tax[taxed] >= TITLE_FEES - cent).all(),
              f"{int(taxed.sum()):,} of {int(((f['total_loss'] == 'Y') & (f['owner_retained_salvage'] == 'N') & (paid > 0)).sum()):,} "
              f"paid total losses; ${tax.sum():,.0f}")
    rent = code == "RENT"
    rep.check("rental and towing payments stay within the per-claim maximum",
              (paid[rent] <= f.loc[rent, "rental_reimbursement"].str.split("/").str[1].astype(float) + cent).all()
              and (paid[code == "TOW"] <= TOWING_LIMIT + cent).all())
    gap = code == "GAP"
    rep.check("gap cover pays no more than a quarter of the vehicle's value",
              (paid[gap] <= GAP_MAX_SHARE * value[gap] + cent).all(), f"{int((gap & (paid > 0)).sum()):,} paid gap features")
    # case reserves too: an adjuster reserves within the limits, so paid plus case reserve obeys every limit above
    inc = f["paid_loss"] + f["case_reserve"] - tax - passed_on
    lim = pd.Series(np.inf, index=f.index)
    lim[bi] = split("bi_limit", 0)[bi]
    lim[um] = split("um_limit", 0)[um] - offset[um]
    lim[code == "PD"], lim[code == "MED"] = f.loc[code == "PD", "pd_limit"], f.loc[code == "MED", "med_pay_limit"]
    lim[code == "COLL"] = (value - f["collision_deductible"]).clip(lower=0)[code == "COLL"]
    lim[code == "COMP"] = pd.Series((value - comp_ded).clip(lower=0), index=f.index)[code == "COMP"]
    # (a total loss's reserve can hold the tax and fees still to be reimbursed)
    lim[code == "UMPD"] = umpd_cap[code == "UMPD"]
    waits = code.isin(["COLL", "COMP", "UMPD"]) & (f["total_loss"] == "Y") & (tax == 0)
    lim[waits] = lim[waits] + value[waits] * MAX_SALES_TAX_RATE + TITLE_FEES
    lim[rent] = f.loc[rent, "rental_reimbursement"].str.split("/").str[1].astype(float)
    lim[code == "TOW"] = TOWING_LIMIT
    lim[gap] = GAP_MAX_SHARE * value[gap]
    rep.check("paid loss plus case reserve stays within every per-person, per-accident and per-claim limit",
              (inc <= lim + cent).all() and (by_accident(bi, inc) <= first(bi, split("bi_limit", 1)) + cent).all()
              and (by_accident(um, inc) <= first(um, split("um_limit", 1)) - by_accident(um, offset) + cent).all(),
              f"{(f['case_reserve'] > 0).sum():,} features with a case reserve")
    on = lambda k, col: (f.loc[code == k, col] > 0).all()
    rep.check("the coverage terms on each risk row agree with its premiums",
              ((f["rental_premium"] > 0) == f["rental_reimbursement"].notna()).all()
              and ((f["towing_premium"] > 0) == (f["towing_and_labor"] == "Y")).all()
              and ((f["umpd_premium"] > 0) == (f["umpd_coverage"] == "Y")).all()
              and ((f["gap_premium"] > 0) == (f["gap_coverage"] == "Y")).all()
              and on("COLL", "collision_deductible") and on("COMP", "comprehensive_deductible"))


def integrity_reserve_sharing(rep, f, pay, reserves) -> None:
    """At the end of every day with a payment or reserve change, an accident's injury claimants under one coverage
    have been paid, and are reserved for, no more than the coverage's per-accident limit in total (for underinsured
    motorist, less what the at-fault driver's insurer paid, from the day it tendered). `f` is the coverage features
    joined to their risk rows."""
    cent = 0.005
    inj = f[f["coverage_code"].isin(["BI", "UM"])].copy()
    inj["g"] = inj.groupby(["claim_id", "coverage_code"]).ngroup()
    inj = inj[inj.groupby("g")["claim_feature_id"].transform("size") > 1]
    lim = np.where(inj["coverage_code"] == "BI", inj["bi_limit"].str.split("/").str[1].astype(float) * 1000,
                   inj["um_limit"].str.split("/").str[1].astype(float) * 1000)
    gross = pd.Series(lim, index=inj.index).groupby(inj["g"]).first()
    limit = gross - inj["other_insurer_payment"].fillna(0).groupby(inj["g"]).sum()
    # (for underinsured motorist, what the at-fault driver's insurer paid comes off the limit from the day it tendered,
    # other_insurer_payment_date: before then the policy's own per-accident limit is all the company knows)
    tendered = (inj["other_insurer_payment_date"].groupby(inj["g"]).min() if "other_insurer_payment_date" in inj
                else pd.Series(np.nan, index=gross.index))
    group = inj.set_index("claim_feature_id")["g"]
    r = reserves[(reserves["reserve_type"] == "Loss") & reserves["claim_feature_id"].isin(group.index)]
    r = r.sort_values(["claim_feature_id", "transaction_date", "reserve_transaction_id"], kind="stable") \
        .groupby(["claim_feature_id", "transaction_date"])["outstanding_reserve"].last()
    p = pay[(pay["payment_type"] == "Loss") & pay["claim_feature_id"].isin(group.index)] \
        .groupby(["claim_feature_id", "payment_date"])["amount"].sum()
    p.index.names = r.index.names
    st = pd.concat([r.rename("out"), p.rename("pay")], axis=1).reset_index().rename(columns={"transaction_date": "date"})
    st["g"] = st["claim_feature_id"].map(group).to_numpy()
    grid = st[["g", "date"]].drop_duplicates().merge(st[["g", "claim_feature_id"]].drop_duplicates(), on="g")
    grid = grid.merge(st, on=["g", "claim_feature_id", "date"], how="left").sort_values(["claim_feature_id", "date"])
    grid["paid"] = grid["pay"].fillna(0).groupby(grid["claim_feature_id"]).cumsum()
    grid["out"] = grid.groupby("claim_feature_id")["out"].ffill().fillna(0)
    tot = (grid["paid"] + grid["out"]).groupby([grid["g"], grid["date"]]).sum()
    g_ = tot.index.get_level_values(0)
    d_ = np.asarray(tot.index.get_level_values(1), dtype=object).astype(str)
    sw = tendered.reindex(g_)
    before = sw.notna().to_numpy() & (d_ < np.asarray(sw.fillna(""), dtype=object).astype(str))
    on_day = np.where(before, gross.reindex(g_).to_numpy(), limit.reindex(g_).to_numpy())
    over = tot > on_day + cent
    shared = tot.index.get_level_values(0).unique()
    full = (tot >= on_day - 1.0).groupby(level=0).any()
    rep.check("on every day, paid loss plus case reserve across an accident's injury claimants under one coverage stays "
              "within its per-accident limit", not over.any(),
              f"{len(shared):,} accidents with several claimants under one coverage; {full.sum():,} of them reserved or "
              f"paid up to the limit at some point; {over.sum():,} days over")


def integrity_records(rep, risk, veh, pay, stmt, quotes, inv, rec, vend, feat, reserves, offers, term) -> None:
    """Record-level consistency the audits of November 2026 asked for: discounts that match the policy as it stood,
    one firm of each kind per claim, keys in creation order and no leak of the outcome into a quote's number."""
    v = veh[["policy_id", "added_date", "removed_date"]].merge(risk[["exposure_id", "policy_id", "coverage_start_date",
                                                                     "multi_car_discount"]], on="policy_id")
    on = (v["added_date"] <= v["coverage_start_date"]) & ~(v["removed_date"] <= v["coverage_start_date"])
    cars = on.groupby(v["exposure_id"]).sum().reindex(risk["exposure_id"]).fillna(0).to_numpy()
    multi = (risk["multi_car_discount"] == "Y").to_numpy()
    rep.check("the multi-car discount is on a row only while the policy has two or more cars (a car totaled and not yet "
              "replaced does not count)", (cars[multi] >= 2).all(),
              f"{multi.sum():,} rows with the discount; {(cars[multi] < 2).sum():,} with fewer than two cars")
    firms = pay[pay["transaction_type"].isin(["DCC Expense", "A&O Expense"])]
    kind = vend.set_index("vendor_id")["vendor_type"].reindex(firms["vendor_id"]).to_numpy()
    per = firms.groupby([firms["claim_id"].to_numpy(), kind])["vendor_id"].nunique()
    rep.check("a claim uses one firm of each kind: one defense counsel, one bill review service, one appraiser",
              (per <= 1).all(), f"{len(per):,} claim and expense kinds")
    order = stmt.sort_values("statement_id")
    rep.check("agency statements are numbered in the order they were drawn up (by month), paid or not",
              pd.to_datetime(order["statement_month"] + "-01").is_monotonic_increasing,
              f"{stmt['payment_date'].isna().sum():,} unpaid")
    q = quotes[quotes["quote_status"] != "Superseded"]        # a quote's last version: earlier ones come first by nature
    q = q.assign(rank=q.groupby("quote_date")["quote_id"].rank(pct=True))
    gap = q.loc[q["bound"] == "Y", "rank"].mean() - q.loc[q["bound"] == "N", "rank"].mean()
    rep.check("a quote's number says nothing about whether it bound: within a day bound and lost quotes are mixed",
              abs(gap) < 0.05, f"mean within-day rank of bound quotes less lost ones {gap:+.3f}")
    claims_open = feat[feat["feature_status"] == "Open"]
    # (a total loss is settled by the payment for the car too; it reserves again, for the tax and fees, only once the
    # insured shows a replacement was bought: integrity_audit_v1115 checks those)
    fin = pay[pay["transaction_type"] == "Final Payment"].groupby("claim_feature_id")["payment_date"].max()
    total = set(feat.loc[feat["total_loss"] == "Y", "claim_feature_id"])
    settled = claims_open[claims_open["claim_feature_id"].isin(fin.index) & claims_open["reopen_date"].isna()
                          & ~claims_open["claim_feature_id"].isin(total)]
    rev = reserves[(reserves["transaction_type"] == "Reserve Review") & (reserves["reserve_type"] == "Loss")]
    rev = rev.assign(fin=fin.reindex(rev["claim_feature_id"]).to_numpy(),
                     reo=feat.set_index("claim_feature_id")["reopen_date"].reindex(rev["claim_feature_id"]).to_numpy())
    after = (rev["transaction_date"] > rev["fin"]) & ~(rev["transaction_date"] >= rev["reo"]) & ~rev["claim_feature_id"].isin(total)
    rep.check("a final payment settles a feature: no loss reserve is held, or reviewed, after it (until a reopening)",
              (settled["case_reserve"] == 0).all() and not after.any(),
              f"{len(settled):,} open features awaiting closure after their final payment")
    offers_ok = (offers["vehicles_offered"] >= 1).all() and (offers["renewal_premium"] > 0).all()
    # (except a renewal issued before the company knew the policy had ended before it, its last car written off and
    # reported after the renewal date: cancelled from its first day, so no car was ever on it; integrity_audit_v1112)
    carless = term[~term["policy_term_id"].isin(risk["policy_term_id"])]
    flat = (carless["cancel_date"] == carless["effective_date"]) & (carless["business_type"] == "Renewal")
    rep.check("every renewal offer is for at least one car and a premium; every term has cars on it, but a renewal "
              "cancelled from its first day",
              offers_ok and bool(flat.all()), f"{len(offers):,} offers, {len(term):,} terms, {len(carless):,} renewals "
              "cancelled from their first day with no car")
    paid_in = rec.groupby("invoice_id")["amount"].sum()
    can = inv[inv["invoice_status"] == "Canceled"]["invoice_id"]
    rep.check("a canceled bill keeps no money: what was received on it was returned or refunded",
              (paid_in.reindex(can).fillna(0).abs() < 0.005).all(), f"{len(can):,} canceled bills")


def integrity_people(rep, pol, term, drv, inc) -> None:
    """Who is on a policy, and what the insurer learns about them, while they are on it."""
    d = drv.merge(pol[["policy_id", "named_insured_driver_id"]], on="policy_id")
    current = d[(d["driver_role"] == "Named Insured") & d["removed_date"].isna()]
    rep.check("a policy has one current named insured, the one it names (a deceased one keeps the role, removed)",
              current.groupby("policy_id").size().max() <= 1
              and (current["driver_id"] == current["named_insured_driver_id"]).all())
    dead = term[term["cancel_reason"] == "Insured Deceased"][["policy_id", "cancel_date"]]
    ni = dead.merge(pol[["policy_id", "named_insured_driver_id"]], on="policy_id").merge(
        drv[["driver_id", "removed_date", "removal_reason"]], left_on="named_insured_driver_id", right_on="driver_id")
    rep.check("every policy cancelled because its insured died shows that named insured as deceased on that day",
              ((ni["removal_reason"] == "Deceased") & (ni["removed_date"] == ni["cancel_date"])).all(), f"{len(ni):,} policies")
    adults = drv[drv["driver_role"].isin(["Named Insured", "Spouse", "Other Adult"])]
    joined_at = (pd.to_datetime(adults["added_date"]) - pd.to_datetime(adults["date_of_birth"])).dt.days / 365.25
    rep.check("adults join a policy at 18 or older, and no two drivers on a policy share a full name",
              (joined_at >= 18).all() and not drv.duplicated(["policy_id", "first_name", "last_name"]).any(),
              f"youngest adult on joining {joined_at.min():.2f}")
    # the last day each driver was insured here: their removal or the end of the policy's cover
    last = term.sort_values(["policy_id", "effective_date"]).groupby("policy_id").tail(1).set_index("policy_id")
    pol_end = last["cancel_date"].where(last["cancel_date"].notna(),
                                        last["expiration_date"].where(last["nonrenewal_reason"].notna(), "9999-12-31"))
    end = drv.set_index("driver_id")["removed_date"].fillna("9999-12-31")
    a, b = end.to_numpy().astype(str), pol_end.reindex(drv.set_index("driver_id")["policy_id"]).to_numpy().astype(str)
    end = np.where(a < b, a, b)
    end = pd.Series(end, index=drv["driver_id"].to_numpy())
    mvr = inc[inc["source"].isin(["Motor Vehicle Record", "Prior Carrier Report"])]
    late = mvr["known_date"].to_numpy().astype(str) > end.reindex(mvr["driver_id"]).to_numpy()
    sr = drv[drv["sr22_filed_date"].notna()]
    rep.check("violations and prior-carrier losses reach the insurer, and SR-22s are filed, only while the driver is "
              "insured here", not late.any() and (sr["sr22_filed_date"].to_numpy().astype(str) <= end.reindex(sr["driver_id"]).to_numpy()).all(),
              f"{len(mvr):,} driving-record violations and prior-carrier losses, {len(sr):,} SR-22 filings")


def integrity_links(rep, risk, term, veh, drv, clm, feat, pay, reserves) -> None:
    """Every key points to an existing row, and keys that a row carries more than once (a claim's policy and its
    exposure row's policy, a payment's claim and its feature's claim) agree. A key can exist and still name the
    wrong record, so agreement is checked as well as existence."""
    rep.check("risk rows reference valid policy terms", risk["policy_term_id"].isin(term["policy_term_id"]).all())
    rep.check("risk rows reference valid vehicles and drivers", risk["insured_vehicle_id"].isin(veh["insured_vehicle_id"]).all()
              and risk["driver_id"].isin(drv["driver_id"]).all())
    t = term.set_index("policy_term_id")
    v = veh.set_index("insured_vehicle_id")
    rep.check("each risk row's policy is its term's and its vehicle's policy",
              (t["policy_id"].reindex(risk["policy_term_id"]).to_numpy() == risk["policy_id"].to_numpy()).all()
              and (v["policy_id"].reindex(risk["insured_vehicle_id"]).to_numpy() == risk["policy_id"].to_numpy()).all())
    rep.check("claims reference valid risk rows", clm["exposure_id"].isin(risk["exposure_id"]).all())
    c = clm.merge(risk[["exposure_id", "policy_id", "policy_term_id", "insured_vehicle_id", "vehicle_model_year_id"]],
                  on="exposure_id", how="left", suffixes=("", "_r"))
    rep.check("claim policy, term, vehicle and model year match the risk row",
              len(c) == len(clm) and (c["policy_id"] == c["policy_id_r"]).all()
              and (c["policy_term_id"] == c["policy_term_id_r"]).all()
              and (c["insured_vehicle_id"] == c["insured_vehicle_id_r"]).all()
              and (c["vehicle_model_year_id"] == c["vehicle_model_year_id_r"]).all())
    rep.check("features, payments and reserve changes reference valid claims and features",
              feat["claim_id"].isin(clm["claim_id"]).all() and pay["claim_feature_id"].isin(feat["claim_feature_id"]).all()
              and reserves["claim_feature_id"].isin(feat["claim_feature_id"]).all())
    f = feat.set_index("claim_feature_id")["claim_id"]
    rep.check("each payment's and reserve change's claim is its feature's claim",
              (f.reindex(pay["claim_feature_id"]).to_numpy() == pay["claim_id"].to_numpy()).all()
              and (f.reindex(reserves["claim_feature_id"]).to_numpy() == reserves["claim_id"].to_numpy()).all())


def integrity_lifecycle(rep, risk, term, pol, veh, drv, clm, feat, pay, inc, r_start, r_end, valuation) -> None:
    """Checks on vehicle lifecycles, information timing, policy dates, premium and payments."""
    dt = lambda x: pd.to_datetime(x)
    valuation = pd.Timestamp(valuation)
    v = veh.set_index("insured_vehicle_id")
    added, removed = dt(v["added_date"]), dt(v["removed_date"])

    # vehicles: cover, claims and total losses
    rv = risk["insured_vehicle_id"]
    cov_s, cov_e = dt(risk["coverage_start_date"]), dt(risk["coverage_end_date"])
    rep.check("no cover before a vehicle was added or after it was removed",
              (cov_s >= added.reindex(rv).to_numpy()).all() and (cov_e <= removed.reindex(rv).fillna(pd.Timestamp.max).to_numpy()).all())
    loss = dt(clm["loss_date"])
    vid = clm["insured_vehicle_id"]
    rep.check("no loss on a vehicle before it was added or on or after it was removed",
              (loss >= added.reindex(vid).to_numpy()).all() and (loss < removed.reindex(vid).fillna(pd.Timestamp.max).to_numpy()).all())
    o = pd.DataFrame({"v": rv, "s": r_start, "e": r_end}).sort_values(["v", "s"], kind="stable")
    prev_end = o.groupby("v").e.shift()
    rep.check("a vehicle's earned exposure is never counted twice", (prev_end.isna() | (o.s >= prev_end)).all())
    # (a total loss not yet valued, open and unpaid, may still be one its owner will keep: the car may be on the
    # policy yet, or off it as destroyed or stolen)
    paid_on = pay.loc[(pay["payment_type"] == "Loss") & (pay["amount"] > 0), "claim_feature_id"]
    settled_tl = (feat["feature_status"] != "Open") | feat["claim_feature_id"].isin(paid_on)
    tl = feat[(feat["total_loss"] == "Y") & (feat["owner_retained_salvage"] == "N") & settled_tl]
    tl = tl.merge(clm[["claim_id", "insured_vehicle_id", "loss_date"]], on="claim_id").groupby("insured_vehicle_id")["loss_date"].min()
    gone = dt(tl) + pd.Timedelta(days=1)
    known = gone <= valuation                       # a loss on the valuation date takes the car off the day after
    rep.check("every total loss the company takes the wreck from (paid or closed) ends the vehicle's cover the day after "
              "the loss",
              (removed.reindex(tl.index)[known] == gone[known]).all() and removed.reindex(tl.index)[~known].isna().all()
              and (v["removal_reason"].reindex(tl.index)[known] == "Total Loss").all(),
              f"{len(tl):,} vehicles; {(feat['owner_retained_salvage'] == 'Y').sum():,} owner-retained; "
              f"{(veh['removal_reason'] == 'Destroyed or Stolen').sum():,} destroyed or stolen without a company total loss")
    rp = veh.dropna(subset=["replaces_insured_vehicle_id"])
    old = v.reindex(rp["replaces_insured_vehicle_id"].astype(int))
    rep.check("replacement vehicles follow the vehicle they replace on the same policy",
              (old["policy_id"].to_numpy() == rp["policy_id"].to_numpy()).all()
              and (dt(old["removed_date"]).to_numpy() <= dt(rp["added_date"]).to_numpy()).all(),
              f"{len(rp):,} replacements, {(old['removal_reason'] == 'Total Loss').sum():,} after a total loss")
    rep.check("nothing is dated after the valuation date",
              all((dt(t_[c]).dropna() <= valuation).all() for t_, c in
                  ((veh, "added_date"), (veh, "removed_date"), (drv, "added_date"), (drv, "removed_date"), (clm, "report_date"),
                   (feat, "open_date"), (feat, "close_date"), (feat, "suit_date"), (feat, "attorney_date"),
                   (pay, "payment_date"), (inc, "known_date"), (term, "cancel_date"), (risk, "coverage_start_date"))))

    # the policy as it stands: its status is its latest term's; on the valuation date if in force, else on its last
    # day of cover, the cars its exposure rows cover are the cars the vehicle table lists
    latest = term.assign(es=dt(term["effective_date"])).sort_values(["policy_id", "es"], kind="stable").groupby("policy_id").tail(1) \
        .set_index("policy_id").reindex(pol["policy_id"])
    status = np.where(latest["cancel_date"].notna(), "Canceled", np.where(latest["nonrenewal_reason"].notna(), "Non-Renewed", "In Force"))
    rep.check("each policy's status is its latest term's (canceled, not renewed or in force)",
              (pol["policy_status"].to_numpy() == status).all(), f"{pol['policy_status'].value_counts().to_dict()}")
    end = dt(latest["cancel_date"].fillna(latest["expiration_date"])).to_numpy()
    as_at = np.where(status == "In Force", valuation.to_datetime64(), end - np.timedelta64(1, "D"))
    as_at = pd.Series(np.minimum(as_at, valuation.to_datetime64()), index=pol["policy_id"].to_numpy())
    day = as_at.reindex(risk["policy_id"]).to_numpy()
    covered = risk[(cov_s.to_numpy() <= day) & (cov_e.to_numpy() > day)].groupby("policy_id")["insured_vehicle_id"].nunique()
    day = as_at.reindex(veh["policy_id"]).to_numpy()
    listed = veh[(dt(veh["added_date"]).to_numpy() <= day) & ~(dt(veh["removed_date"]).to_numpy() <= day)].groupby("policy_id").size()
    count = lambda g: g.reindex(pol["policy_id"]).fillna(0).to_numpy()
    in_force = (status == "In Force")
    rep.check("the cars covered at each policy's latest status are the cars the vehicle table lists on it then",
              (count(covered) == count(listed)).all(),
              f"{count(covered)[in_force].sum():,.0f} vehicles on {in_force.sum():,} policies in force, "
              f"{(count(covered)[in_force] == 0).sum():,} of them waiting for a replacement car")
    at_start = cov_s.to_numpy() == dt(term.set_index("policy_term_id")["effective_date"]).reindex(risk["policy_term_id"]).to_numpy()
    rep.check("a term's first exposure rows (endorsement 0) are the ones starting on its effective date",
              ((risk["endorsement_number"] == 0) == at_start).all())

    # information timing: every rated record is exactly the incidents with a known date on or before the
    # row's rating date (the term's rating date, before it takes effect, or the day of a mid-term change),
    # dated in the three years up to the row's cover start. Dates carry no time of day, so the order of
    # events on one day is fixed by convention: a known date of D means usable by any rating dated D or
    # later, and the company's own claim is known the day after the payment that makes it chargeable, so a
    # loss or payment on the rating date itself is never part of that rating.
    t = term.set_index("policy_term_id")
    eff, rdate = dt(t["effective_date"]), dt(t["rating_date"])
    rep.check("every term is offered, then rated, before it takes effect", (dt(t["offer_date"]) <= rdate).all()
              and (rdate <= eff).all(),
              f"{(dt(t['offer_date']) < rdate).sum():,} renewals re-rated after a change between offer and effective date")
    # a renewal or endorsement is rated with the household as it stood that day: its car and rated driver are
    # already on the policy, and its address is the one in force (new business is quoted before its first day)
    later = (risk["endorsement_number"] > 0) | (t["business_type"].reindex(risk["policy_term_id"]).to_numpy() == "Renewal")
    r_ = risk[later]
    # (a row re-rated after a car's backdated removal is rated later than it starts, for the household of its own
    # period: judged as of its start)
    rated = np.minimum(dt(r_["rating_date"]).to_numpy(), dt(r_["coverage_start_date"]).to_numpy())
    on_v = (dt(v["added_date"]).reindex(r_["insured_vehicle_id"]).to_numpy() <= rated)
    on_d = (dt(drv.set_index("driver_id")["added_date"]).reindex(r_["driver_id"]).to_numpy() <= rated)
    cover = risk[["policy_id", "location_id"]].assign(s=cov_s.to_numpy(), e=cov_e.to_numpy())
    x = r_[["exposure_id", "policy_id", "location_id"]].assign(d=rated).merge(cover, on="policy_id", suffixes=("", "_then"))
    x = x[(x.s.to_numpy() <= x.d.to_numpy()) & (x.e.to_numpy() > x.d.to_numpy())]
    moved = (x.location_id != x.location_id_then).groupby(x.exposure_id).all()
    rep.check("renewals and changes are rated with the car, driver and address on the policy on the rating date",
              on_v.all() and on_d.all() and not moved.any(), f"{len(r_):,} rows; {len(x.exposure_id.unique()):,} had cover on their rating date")
    i = inc.assign(d=dt(inc["incident_date"]), k=dt(inc["known_date"]))
    # (a term's first rows re-rated back to its start on a later report, a car written off or a kept wreck's cover,
    # keep the record as known on the term's rating date: the adjustment changes only what the report concerns)
    known_by = risk["rating_date"].where(~((risk["endorsement_number"] == 0)
                                           & (risk["rating_date"].to_numpy() > t["rating_date"].reindex(risk["policy_term_id"]).to_numpy())),
                                         t["rating_date"].reindex(risk["policy_term_id"]).to_numpy())
    j = risk[["exposure_id", "driver_id", "coverage_start_date"]].assign(rating_date=known_by).merge(
        i[["driver_id", "d", "k", "incident_type", "source"]], on="driver_id")
    je, jr = dt(j["coverage_start_date"]).to_numpy(), dt(j["rating_date"]).to_numpy()
    # (the company's own claim for a loss on the day a row starts happens under that row, after it: it is not part of
    # the row's record, even when the row is rated later than it starts, on the report of a car's backdated removal)
    by_start = (j.d.to_numpy() < je) | ((j.d.to_numpy() == je) & (j["source"] != "Company Claim").to_numpy())
    j = j[by_start & (j.d.to_numpy() > je - np.timedelta64(3 * 365, "D")) & (j.k.to_numpy() <= jr)]
    pts = j["incident_type"].map({"Minor Violation": 1, "Major Violation": 3}).fillna(0).groupby(j["exposure_id"]).sum()
    acc = (j["incident_type"] == "At-Fault Accident").groupby(j["exposure_id"]).sum()
    rep.check("rated violations and accidents are those known on the rating date",
              (risk["exposure_id"].map(pts).fillna(0) == risk["rated_violation_points"]).all()
              and (risk["exposure_id"].map(acc).fillna(0) == risk["rated_at_fault_accidents"]).all())
    rep.check("an incident is known only after it happened", (i.k >= i.d).all())
    cv = i[i["conviction_date"].notna()]
    rep.check("a conviction falls after the violation and on or before it reaches the driving record",
              ((dt(cv["conviction_date"]) > cv.d) & (dt(cv["conviction_date"]) <= cv.k)).all(), f"{len(cv):,} convictions")
    s22 = drv[drv["sr22_filed_date"].notna()]
    rep.check("an SR-22 is filed before it ends, and only after the driver joined the policy",
              ((dt(s22["sr22_filed_date"]) < dt(s22["sr22_end_date"]))
               & (dt(s22["sr22_filed_date"]) >= dt(s22["added_date"]))).all(), f"{len(s22):,} filings")
    own = i[i["source"] == "Company Claim"]
    rep.check("the company's own claims reach the driving record after the loss date, never on it", (own.k > own.d).all(),
              f"{len(own):,} chargeable company claims")
    rep.check("no good-student discount at 25 or older", not ((risk["rated_good_student"] == "Y") & (risk["rated_driver_age"] >= 25)).any())
    # a rated age is the driver's age in completed years on the day the row starts, and the class is filed by it
    ra = risk[["rated_driver_age", "rated_driver_class", "coverage_start_date", "driver_id"]].merge(
        drv[["driver_id", "date_of_birth"]], on="driver_id", how="left")
    want = completed_age(ra["coverage_start_date"], ra["date_of_birth"])
    band = ra["rated_driver_class"].str.split(" ").str[0].map(CLASS_AGES)
    lo, hi = band.str[0].to_numpy(dtype=float), band.str[1].to_numpy(dtype=float)
    rep.check("each row's rated age is its driver's completed age on the day the row starts, and its class is the "
              "filed class for that age (a driver moves class on the birthday)",
              bool((ra["rated_driver_age"].to_numpy() == want).all()
                   and ((ra["rated_driver_age"] >= lo) & (ra["rated_driver_age"] <= hi)).all()),
              f"{(ra['rated_driver_age'].to_numpy() != want).sum():,} rows whose age is not; "
              f"{(~((ra['rated_driver_age'] >= lo) & (ra['rated_driver_age'] <= hi))).sum():,} outside their class")
    in_force = drv["policy_id"].isin(pol.loc[pol["policy_status"] == "In Force", "policy_id"])
    known = drv[drv["removed_date"].notna() | in_force]
    last_day = np.where(known["removed_date"].notna(), known["removed_date"], str(valuation.date()))
    age_then = completed_age(last_day, known["date_of_birth"])
    rep.check("a driver's good-student status is as of their last day insured (by the valuation date), as the rest "
              "of the driver record", not ((known["good_student"] == "Y") & (age_then >= 25)).any())

    # drivers: rated and claiming drivers were on the policy at the time
    d = drv.set_index("driver_id")
    d_add, d_rem = dt(d["added_date"]), dt(d["removed_date"]).fillna(pd.Timestamp.max)
    rep.check("each risk row's driver was on the policy throughout the row",
              (d_add.reindex(risk["driver_id"]).to_numpy() <= cov_s.to_numpy()).all()
              and (d_rem.reindex(risk["driver_id"]).to_numpy() >= np.minimum(cov_e, pd.Timestamp(r_end.max())).to_numpy()).all())
    af = clm[clm["at_fault"] == "Y"]
    rep.check("drivers in at-fault claims were on the policy on the loss date",
              (d_add.reindex(af["involved_driver_id"]).to_numpy() <= dt(af["loss_date"]).to_numpy()).all()
              and (d_rem.reindex(af["involved_driver_id"]).to_numpy() > dt(af["loss_date"]).to_numpy()).all(),
              f"{drv['removed_date'].notna().sum():,} drivers left a policy; "
              f"{(risk['endorsement_number'] > 0).sum():,} risk rows start at a mid-term change")

    # policy dates: terms chain without gaps, on anniversaries of the original inception day
    tt = term.merge(pol[["policy_id", "original_inception_date"]], on="policy_id")
    es, inc_day = dt(tt["effective_date"]), dt(tt["original_inception_date"]).dt.day
    tt = tt.assign(es=es).sort_values(["policy_id", "es"], kind="stable")
    nxt = tt.groupby("policy_id")["effective_date"].shift(-1)
    rep.check("each term starts on the anniversary day (month-end days kept, no drift) and follows the last",
              (es.dt.day == np.minimum(inc_day, es.dt.days_in_month)).all()
              and (nxt.isna() | (nxt == tt["expiration_date"])).all(),
              f"{(es.dt.day >= 29).mean():.1%} of terms start on the 29th to 31st")

    # premium: written + endorsements + returns = earned before the extract + earned in it, for terms finished long
    # enough before the valuation date that every change to them has been processed (premium_transaction holds only
    # transactions processed by then)
    ended = dt(term["cancel_date"].fillna(term["expiration_date"]))
    done = ended <= valuation - pd.Timedelta(days=90)
    gap = (term["written_premium"] + term["endorsement_premium"] + term["return_premium"] + term["waived_premium"]
           - term["earned_premium_before_extract"] - term["earned_premium"])[done]
    rep.check("finished terms' written, endorsement and return premium, with what the waiver rule waived, equal their "
              "earned premium",
              (gap.abs() <= 0.01 * term["vehicles_at_term_start"][done] + 0.05).all(),
              f"largest difference ${gap.abs().max():.2f}; ${term['waived_premium'].sum():,.0f} net waived on "
              f"{int((term['waived_premium'] != 0).sum()):,} terms")

    # payments
    f = feat.set_index("claim_feature_id")
    pd_ = dt(pay["payment_date"])
    rep.check("no payment before its feature opened", (pd_ >= dt(f["open_date"]).reindex(pay["claim_feature_id"]).to_numpy()).all())
    lp = pay[pay["payment_type"] == "Loss"]
    closed = f["feature_status"] == "Closed"
    # (a check never cashed is voided and reissued, or remitted to the State Treasurer, long after: not a payment on the
    # file; nor is the insured's deductible passed on out of a subrogation recovery, which comes in after the close)
    live = lp[~lp["transaction_type"].isin(STALE_CHECK_ROWS + [DEDUCTIBLE_REIMBURSEMENT])]
    last = dt(live.groupby("claim_feature_id")["payment_date"].max()).reindex(f.index[closed])
    rep.check("closed features have no loss payment after their close date (a stale check's void and reissue, and a "
              "deductible passed on out of a subrogation recovery, aside)",
              (last.isna() | (last <= dt(f.loc[closed, "close_date"]))).all())
    n = lp.groupby("claim_feature_id").size()
    print(f"  loss payments per paid feature: {n.value_counts().sort_index().to_dict()}; "
          f"{(lp['transaction_type'] == 'Void').sum():,} voids; {f['reopen_date'].notna().sum():,} features reopened")


def benchmark(rep, risk, f, pay, s, e, last_full_year: int) -> None:
    """Frequency and severity on the Triple-I / ISO table's own definitions, by calendar year.

    A claim is counted in the year of its first loss payment, and severity is the year's payments over
    the claims counted in it (paid claims on a calendar-year basis). Liability payments include loss
    adjustment expense. Collision and comprehensive are restricted to risk rows with a $500 deductible, are net
    of the year's salvage and subrogation recoveries (see BENCHMARK), and comprehensive leaves out wind and water
    losses. What still differs is printed with the table."""
    pay = pay.assign(year=pd.to_datetime(pay["payment_date"]).dt.year)
    loss = pay[pay["payment_type"] == "Loss"]
    first_paid = loss[loss.amount > 0].groupby("claim_feature_id").year.min()
    premium = {"BI": "bi_premium", "PD": "pd_premium", "COLL": "collision_premium", "COMP": "comprehensive_premium"}
    deductible = {"COLL": "collision_deductible", "COMP": "comprehensive_deductible"}
    first_year = int(pd.Timestamp(s.min()).year)
    years = range(first_year, last_full_year + 1)
    print(f"  {'':5s}{'year':>5s}{'car-years':>11s}{'claims/100':>12s}{'national':>10s}{'ratio':>7s}{'avg paid':>10s}{'national':>10s}{'ratio':>7s}")
    for k, national in BENCHMARK.items():
        rows = (risk[premium[k]] > 0).to_numpy()
        g = f[f["coverage_code"] == k]
        if k in deductible:
            rows = rows & (risk[deductible[k]] == BENCHMARK_DEDUCTIBLE).to_numpy()
        if k == "COMP":
            g = g[~g["cause_of_loss"].isin(WIND_AND_WATER)]
        g = g[g["exposure_id"].isin(risk.loc[rows, "exposure_id"])]
        kinds = ["Loss", "Expense"] if k in ("BI", "PD") else ["Loss", "Salvage Recovery", "Subrogation Recovery"]
        dollars = pay[pay["claim_feature_id"].isin(g["claim_feature_id"]) & pay["payment_type"].isin(kinds)].groupby("year").amount.sum()
        n = first_paid.reindex(g["claim_feature_id"]).dropna().astype(int).value_counts()
        # totals over the years held to a band: what the national figures would give on this book's exposure and claims
        held = dict(claims=0.0, at_national=0.0, dollars=0.0, dollars_at_national=0.0)
        for y in years:
            a, b = np.datetime64(f"{y}-01-01"), np.datetime64(f"{y + 1}-01-01")
            car_years = (np.minimum(e, b) - np.maximum(s, a)).astype("timedelta64[D]").astype(int).clip(0)[rows].sum() / 365.25
            claims, paid = n.get(y, 0), dollars.get(y, 0.0)
            freq, sev = claims / car_years * 100, paid / max(claims, 1)
            nf, ns = national.get(y, (np.nan, np.nan))
            note = ""
            if k == "BI" and y == first_year:
                note = "   (not held: short of payments on accidents before the warm-up year)"
            elif y in national:
                held["claims"] += claims
                held["at_national"] += nf * car_years / 100
                held["dollars"] += paid
                held["dollars_at_national"] += ns * claims
            show = lambda x, fmt: fmt.format(x) if not np.isnan(x) else "-"
            print(f"  {k:5s}{y:>5d}{car_years:11,.0f}{freq:12.2f}{show(nf, '{:.2f}'):>10s}{show(freq / nf, '{:.2f}'):>7s}"
                  f"{sev:10,.0f}{show(ns, '{:,.0f}'):>10s}{show(sev / ns, '{:.2f}'):>7s}{note}")
        if held["at_national"] > 0:
            rep.band(f"{k} frequency relative to national, like for like", held["claims"] / held["at_national"], BENCHMARK_FREQ_BAND)
            rep.band(f"{k} severity relative to national, like for like", held["dollars"] / held["dollars_at_national"], BENCHMARK_SEV_BAND)
    print("  Still different from the national table: it covers the whole country (less a few states) and this book is")
    print("  one metropolitan area, so frequency is expected above it; national figures are not a Chicago or a")
    print("  single-carrier benchmark. The first calendar year has payments on the year before (the warm-up) but none on")
    print("  earlier accidents, which matters for bodily injury. Glass claims under full glass cover carry no deductible here. The table's")
    print("  claim-counting rules (per claimant or per accident, and when a claim counts as paid) are not published, nor")
    print("  is its treatment of salvage and subrogation: they are taken off collision and comprehensive payments here.")


def illinois(rep, risk, s, e) -> None:
    """Average premium per insured car-year by coverage and physical damage take-up, against Illinois (NAIC)."""
    # (uninsured motorist property damage is counted with the liability coverages, as uninsured motorist cover is)
    cols = {"liability": ["bi_premium", "pd_premium", "um_premium", "med_pay_premium", "umpd_premium"], "collision": ["collision_premium"],
            "comprehensive": ["comprehensive_premium"]}
    days = np.maximum((e - s).astype("timedelta64[D]").astype(int), 0)
    earned_share = (risk["earned_premium"] / risk["total_premium"].where(risk["total_premium"] > 0)).fillna(0).to_numpy()
    print("  average premium per insured car-year against Illinois (NAIC Auto Insurance Database):")
    for k, c in cols.items():
        prem, has = risk[c].sum(axis=1).to_numpy() * earned_share, (risk[c].sum(axis=1) > 0).to_numpy()
        rate = np.divide(prem, days, out=np.zeros(len(risk)), where=days > 0)
        ours, theirs = 0.0, 0.0
        for y, state in ILLINOIS[k].items():
            a, b = np.datetime64(f"{y}-01-01"), np.datetime64(f"{y + 1}-01-01")
            overlap = (np.minimum(e, b) - np.maximum(s, a)).astype("timedelta64[D]").astype(int).clip(0)
            cy = (overlap * has).sum() / 365.25
            if cy == 0:
                continue
            ours, theirs = ours + (overlap * rate).sum(), theirs + state * cy
            print(f"    {k:14s}{y}: ${(overlap * rate).sum() / cy:7,.0f}   Illinois ${state:7,.0f}   ratio {(overlap * rate).sum() / cy / state:.2f}")
        if theirs:
            rep.band(f"{k} premium per insured car-year relative to Illinois, {min(ILLINOIS[k])}-{max(ILLINOIS[k])}", ours / theirs,
                     ILLINOIS_PREMIUM_BAND[k])
    a, b = np.datetime64("2023-01-01"), np.datetime64("2024-01-01")
    overlap = (np.minimum(e, b) - np.maximum(s, a)).astype("timedelta64[D]").astype(int).clip(0)
    if overlap.sum():
        for k, state in ILLINOIS_TAKE_UP.items():
            share = (overlap * (risk[cols[k][0]] > 0)).sum() / overlap.sum()
            rep.check(f"share of 2023 car-years carrying {k} ({share:.1%}) against Illinois ({state:.1%})",
                      ILLINOIS_TAKE_UP_BAND[0] <= share - state <= ILLINOIS_TAKE_UP_BAND[1], statistical=True)


def market_cycle(rep, quotes, term, clm, offers, plan_changes, valuation) -> None:
    """What the market model leaves in the data: seasonal shopping, conversion that dips after the company's own
    rate increases, customers who leave after a claim, and the company's own non-renewals."""
    quotes = quotes[quotes["quote_status"] != "Superseded"]   # one row per quote, its last version: the prospect's decision
    q = quotes.assign(month=quotes["quote_date"].str[5:7].astype(int), bound=quotes["bound"] == "Y")
    full = q[q["quote_date"].str[:4].isin(q["quote_date"].str[:4].value_counts().loc[lambda n: n > 0].index)]
    by_month = full.groupby("month").size()
    if len(by_month) == 12:
        rep.band("quotes in February to April relative to October to December", by_month[[2, 3, 4]].sum() / by_month[[10, 11, 12]].sum(),
                 (1.08, 1.40))
    qd = pd.to_datetime(q["quote_date"])
    before = after = n_before = n_after = 0
    for d, chg in plan_changes:
        d = pd.Timestamp(d)
        if chg < 5 or d - pd.Timedelta(days=75) < qd.min() or d + pd.Timedelta(days=75) > pd.Timestamp(valuation):
            continue
        b, a = q[(qd >= d - pd.Timedelta(days=75)) & (qd < d - pd.Timedelta(days=15))], q[(qd >= d) & (qd < d + pd.Timedelta(days=60))]
        before, n_before, after, n_after = before + b["bound"].sum(), n_before + len(b), after + a["bound"].sum(), n_after + len(a)
    if n_before and n_after:
        print(f"  quote conversion in the two months before a rate increase of 5% or more {before / n_before:.1%}, in the two months after {after / n_after:.1%}")
        rep.band("conversion after a rate increase relative to before it", (after / n_after) / (before / n_before), (0.60, 0.92))
    ended = term[pd.to_datetime(term["cancel_date"].fillna(term["expiration_date"])) <= pd.Timestamp(valuation)]
    lost = ended["cancel_date"].notna() | ended["nonrenewal_reason"].notna()
    years = (pd.to_datetime(ended["cancel_date"].fillna(ended["expiration_date"])) - pd.to_datetime(ended["effective_date"])).dt.days / 365.25
    # (a roadside assistance call is a service used, not a claim that sends a customer shopping: config.NOT_A_CLAIM_AT_RENEWAL)
    had = ended["policy_term_id"].isin(clm.loc[clm["cause_of_loss"] != "ROADSIDE", "policy_term_id"])
    ann = lambda m: 1 - np.exp(-lost[m].sum() / years[m].sum())
    print(f"  policies lost per year: {ann(had):.1%} of terms with a claim, {ann(~had):.1%} of terms without")
    # a real motor portfolio lost contracts with a claim 1.45 times as often (docs/real_data_comparison.md)
    rep.band("terms with a claim end the policy more often than terms without (ratio)", ann(had) / ann(~had), (1.20, 1.70))
    out = offers["outcome"].value_counts()
    share = out.get("Company Non-Renewal", 0) / max(out.get("Company Non-Renewal", 0) + out.get("Insured Did Not Renew", 0), 1)
    rep.band("share of non-renewals that are the company's decision", share, (0.03, 0.15), "{:.1%}")


def integrity_audit_records(rep, t: dict, valuation) -> None:
    """Record-level consistency found by the audit of the merged PR #16 (each is a check of what the records say
    together): payees and vendors, bills and refunds, reserves after a close or a supplement, endorsements,
    drivers at inception, quotes, crash deaths, the vehicle snapshot and the catalog."""
    pol, term, risk, drv, veh = t["policy"], t["policy_term"], t["exposure"], t["driver"], t["insured_vehicle"]
    clm, feat, pay, res = t["claim"], t["claim_feature"], t["claim_payment"], t["claim_reserve_transaction"]
    inv, rec, ledger, contact, vend = t["billing_invoice"], t["billing_receipt"], t["premium_transaction"], t["customer_contact"], t["vendor"]
    offers, quotes, vmy = t["renewal_offer"], t["quote"], t["vehicle_model_year"]
    V = str(np.datetime64(valuation, "D"))
    cov = feat.set_index("claim_feature_id")["coverage_code"]
    loss = pay[pay["payment_type"] == "Loss"]

    # medical payments go to the medical provider or to the person (their estate, once they have died)
    med = loss[loss["claim_feature_id"].map(cov).eq("MED")]
    vshare = (med["payee_type"] == "Vendor").mean() if len(med) else np.nan
    mp = vend.loc[vend["vendor_type"] == "Medical Provider", "vendor_id"]
    rep.check("medical payments are paid to medical providers or the injured person, never jointly with an attorney",
              len(med) < 200 or (pay["vendor_id"].isin(mp).any() and 0.35 <= vshare <= 0.85
                                 and not med["payee_type"].isin(["Insured and Attorney", "Claimant and Attorney"]).any()),
              f"{len(med):,} medical payments, {vshare:.0%} to a provider" if len(med) else "none")
    # no vendor type is all one vendor
    pv = pay.dropna(subset=["vendor_id"]).merge(vend[["vendor_id", "vendor_type"]], on="vendor_id")
    top = pv.groupby("vendor_type")["vendor_id"].agg(lambda x: x.value_counts(normalize=True).iloc[0])
    big = pv.groupby("vendor_type").size()
    n_v = vend.groupby("vendor_type").size()
    # (rentals excepted: an insurer bills most replacement rentals directly through one main rental company)
    worst = top[(big >= 200) & (n_v.reindex(top.index) >= 6) & (top.index != "Rental Company")]
    rep.check("no vendor trade is all one vendor: where a trade has six or more vendors, none takes three quarters of its "
              "work (rentals, mostly with one main rental company, apart)",
              bool((worst <= 0.75).all()), f"largest share {worst.max():.0%} ({worst.idxmax()})" if len(worst) else "too few payments")
    # a payment to an estate is a cheque
    est = pay[pay["payee_name"].fillna("").str.startswith("Estate of ")]
    rep.check("a payment to an estate is by check", bool((est["payment_method"] == "Check").all()), f"{len(est):,} payments to an estate")

    # bills and cash: the first bill after the term is rated, a refund only once the cash received covers it, the
    # final balance only once any bank draft has come back, every cancellation in force by the valuation date booked
    first = inv[inv["invoice_type"].isin(["Paid in Full", "Down Payment"])].merge(term[["policy_term_id", "rating_date"]], on="policy_term_id")
    paid = inv[inv["paid_date"].notna()]
    cum = rec.groupby(["policy_term_id", "receipt_date"])["amount"].sum().groupby(level=0).cumsum()
    fb = inv[inv["invoice_type"] == "Final Balance"].groupby("policy_term_id")["issue_date"].min()
    back = rec[rec["receipt_type"] == "Returned Payment"].groupby("policy_term_id")["receipt_date"].max()
    both = pd.concat([fb, back], axis=1, keys=["fb", "back"]).dropna()
    gone = term[term["cancel_date"].notna() & (term["cancel_date"] <= V)]
    booked = gone["policy_term_id"].isin(standing_cancellations(ledger)["policy_term_id"])
    # (a cancellation keyed after the valuation date is not on the books yet: staff key one within
    # CANCEL_KEYING_MAX_DAYS, on a business day, and one backdated to a write-off once the claim is reported, so only
    # a cancellation that took effect in the last weeks, or whose last car's claim came in the last few days, can be)
    ago = lambda d: (pd.Timestamp(V) - pd.to_datetime(pd.Series(np.asarray(d)))).dt.days.to_numpy()
    recent = ago(gone["cancel_date"]) <= CANCEL_KEYING_MAX_DAYS + 9
    reported = clm.groupby("policy_id")["report_date"].max().reindex(gone["policy_id"]).to_numpy()
    written_off = (gone["cancel_reason"] == "Insured Request").to_numpy() & (ago(reported) <= 5)
    booked = booked | ((recent | written_off) & (gone["cancel_reason"] != "Non-Payment").to_numpy())
    rep.check("a term's first bill goes out on or after its rating date (a revised renewal bills its revised premium), and "
              "no bill is paid before it is sent", bool((first["issue_date"] >= first["rating_date"]).all()
                                                        and (paid["paid_date"] >= paid["issue_date"]).all()),
              f"{len(first):,} first bills")
    rep.check("a term's cash received never goes below zero (a refund goes out once what was paid covers it), and a final "
              "balance is billed only after any returned bank draft", bool((cum >= -0.01).all() and (both["fb"] > both["back"]).all()),
              f"lowest running balance ${cum.min():,.2f}; {len(both):,} final balances after a returned draft")
    rep.check("every cancellation in effect by the valuation date is booked in the premium ledger, but for one keyed "
              "after it (staff key a cancellation within days; non-payment is booked the day it takes effect)",
              bool(booked.all()), f"{len(gone):,} cancellations, {(~booked).sum():,} not booked in time, "
              f"{int((~gone['policy_term_id'].isin(standing_cancellations(ledger)['policy_term_id'])).sum()):,} keyed after the valuation date")

    # reserves: none after a supplemental payment settles a reopening, no expense reserve on a closed feature
    sup = pay[pay["transaction_type"] == "Supplemental Payment"].groupby("claim_feature_id")["payment_date"].max()
    lr = res[(res["reserve_type"] == "Loss") & res["claim_feature_id"].isin(sup.index)]
    after = lr[lr["transaction_date"] >= lr["claim_feature_id"].map(sup)]
    held = after.sort_values(["claim_feature_id", "transaction_date", "reserve_transaction_id"]).groupby("claim_feature_id").tail(1)
    er = res[res["reserve_type"] == "Expense"].sort_values(["claim_feature_id", "transaction_date", "reserve_transaction_id"])
    first_close = res[(res["reserve_type"] == "Loss") & (res["transaction_type"] == "Close")].groupby("claim_feature_id")["transaction_date"].min()
    er = er[er["claim_feature_id"].isin(first_close.index)]
    e_at = er[er["transaction_date"] <= er["claim_feature_id"].map(first_close)].groupby("claim_feature_id").tail(1)
    closed = feat.loc[feat["feature_status"] == "Closed", "expense_reserve"]
    rep.check("a supplemental payment settles a reopening (no loss reserve after it), and a feature holds no expense "
              "reserve once closed", bool((held["outstanding_reserve"] == 0).all() and (e_at["outstanding_reserve"] == 0).all()
                                          and (closed == 0).all()),
              f"{len(sup):,} supplements; {len(e_at):,} litigated features closed")

    # endorsements record their change; a revised offer is known by the valuation date
    e_rows = risk[risk["endorsement_number"] > 0]
    e_tx = ledger[ledger["transaction_type"] == "Endorsement"]
    rep.check("every endorsement records its change (no period ends at a change that did not happen)",
              bool(e_rows["change_reason"].notna().all() and e_tx["change_reason"].notna().all()),
              f"{len(e_tx):,} endorsements, {e_rows['change_reason'].isna().sum():,} rows without a reason")
    rep.check("a revised renewal offer is dated by the valuation date",
              bool((offers["revised_offer_date"].dropna() <= V).all()), f"{offers['revised_offer_date'].notna().sum():,} revised offers")

    # injuries: the type is the harm, not the payment (a fracture denied or withdrawn is still a fracture), so injuries
    # closed without payment are not all soft tissue; a fatal crash has a police report
    loss_paid = loss.groupby("claim_feature_id")["amount"].sum()
    inj = feat[feat["coverage_code"].isin(["BI", "UM", "MED"]) & (feat["feature_status"] == "Closed")]
    unpaid = inj[inj["claim_feature_id"].map(loss_paid).fillna(0) <= 0.005]
    serious = unpaid["injury_type"].isin(["Laceration", "Fracture", "Head or Spinal Injury"])
    fatal = clm[clm["claim_id"].isin(feat.loc[feat["injury_type"] == "Fatality", "claim_id"])]
    rep.check("an injury's type is coded from the harm, not from whether the feature pays: injury claims closed without "
              "payment include lacerations, fractures and worse (denied or withdrawn), and a crash that killed someone has "
              "a police report", bool((len(unpaid) < 300 or serious.any()) and (fatal["police_report"] == "Y").all()),
              f"{len(unpaid):,} injury features closed without payment, {serious.sum():,} of them beyond soft tissue; "
              f"{len(fatal):,} fatal crashes")
    # no rental after a crash that killed every driver of the household
    own = feat.dropna(subset=["injured_driver_id"])
    died = own[own["injury_type"] == "Fatality"].groupby("claim_id")["injured_driver_id"].nunique()
    c = clm[clm["claim_id"].isin(died.index)][["claim_id", "policy_id", "loss_date"]]
    on = c.merge(drv[["driver_id", "policy_id", "added_date", "removed_date"]], on="policy_id")
    on = on[(on["added_date"] <= on["loss_date"]) & ~(on["removed_date"] < on["loss_date"])]
    n_on = on.groupby("claim_id").size()
    all_dead = died[died >= n_on.reindex(died.index).fillna(0)].index
    rent = feat[(feat["coverage_code"] == "RENT") & feat["claim_id"].isin(all_dead)]
    rep.check("no rental car is paid after a crash that killed every driver of the household",
              len(rent) == 0, f"{len(all_dead):,} crashes that left no driver")

    # people: the first driver is the named insured, an adult and licensed when the policy was first written
    d1 = drv[drv["driver_number"] == 1].merge(pol[["policy_id", "original_inception_date"]], on="policy_id")
    dob = pd.to_datetime(d1["date_of_birth"])
    age = (pd.to_datetime(d1["original_inception_date"]) - dob).dt.days / 365.25
    rep.check("each policy's first driver joined it at its inception, licensed and at least 18",
              bool((d1["added_date"] == d1["original_inception_date"]).all() and (d1["date_first_licensed"] <= d1["original_inception_date"]).all()
                   and (age >= 18).all()), f"{len(d1):,} policies; youngest first driver {age.min():.1f} at inception")
    rep.check("a quote's youngest driver is no older than its named insured (the same person on a one-driver quote)",
              bool((quotes["youngest_driver_age"] <= quotes["named_insured_age"]).all()
                   and (quotes.loc[quotes["number_of_drivers"] == 1, "youngest_driver_age"]
                        == quotes.loc[quotes["number_of_drivers"] == 1, "named_insured_age"]).all()), f"{len(quotes):,} quote versions")

    # cars: every car insured has a row; its main driver is the one on its last row; a multi-car discount lasts only
    # while the policy has another car
    rows = risk[risk["coverage_start_date"] <= V].sort_values(["insured_vehicle_id", "coverage_start_date", "exposure_id"])
    lastrow = rows.groupby("insured_vehicle_id").tail(1).set_index("insured_vehicle_id")["driver_id"]
    rep.check("every insured vehicle has exposure, and its main driver is the driver on its latest exposure row",
              bool(veh["insured_vehicle_id"].isin(risk["insured_vehicle_id"]).all()
                   and (veh.set_index("insured_vehicle_id")["primary_driver_id"].reindex(lastrow.index) == lastrow).all()),
              f"{len(veh):,} vehicles")
    y = risk.loc[risk["multi_car_discount"] == "Y", ["exposure_id", "policy_id", "insured_vehicle_id", "coverage_end_date"]]
    other = risk[["policy_id", "insured_vehicle_id", "coverage_start_date", "coverage_end_date"]].rename(
        columns={"insured_vehicle_id": "insured_vehicle_id_o", "coverage_start_date": "coverage_start_date_o",
                 "coverage_end_date": "coverage_end_date_o"})
    m = y.merge(other, on="policy_id")
    lastday = (pd.to_datetime(m["coverage_end_date"]) - pd.Timedelta(days=1)).dt.strftime("%Y-%m-%d")
    m = m[(m["insured_vehicle_id_o"] != m["insured_vehicle_id"]) & (m["coverage_start_date_o"] <= lastday) & (m["coverage_end_date_o"] > lastday)]
    alone = ~y["exposure_id"].isin(m["exposure_id"])
    rep.check("a multi-car discount lasts only while the policy has another car (a car written off ends it that day)",
              not alone.any(), f"{len(y):,} multi-car rows, {alone.sum():,} with no other car on their last day")

    # contacts after a policy ended with its insured's death are letters to the estate
    dead = term[term["cancel_reason"] == "Insured Deceased"].groupby("policy_id")["cancel_date"].max()
    late = contact[contact["policy_id"].isin(dead.index)]
    late = late[late["contact_date"] >= late["policy_id"].map(dead)]
    rep.check("after a policy ends with its insured's death, contacts are letters to the estate, with no notice of "
              "cancellation or change confirmation", bool((late["contact_method"] == "Written Letter").all()
                                                          and not late.loc[late["contact_date"] > late["policy_id"].map(dead), "purpose"]
                                                          .isin(["Notice of Cancellation", "Policy Change Confirmation"]).any()),
              f"{len(late):,} contacts after such a cancellation")

    # one claim's subrogation comes back together: the repair, the rental and the tow
    sub = pay[pay["payment_type"] == "Subrogation Recovery"].assign(cov=lambda d: d["claim_feature_id"].map(cov))
    sub = sub[sub["claim_feature_id"].isin(feat.loc[feat["reopen_date"].isna(), "claim_feature_id"])]
    firsts = sub.groupby(["claim_id", "cov"])["payment_date"].min().unstack()
    pair = [c for c in ("RENT", "TOW") if c in firsts and "COLL" in firsts]
    same = all((firsts.dropna(subset=["COLL", c])[c] == firsts.dropna(subset=["COLL", c])["COLL"]).all() for c in pair)
    rep.check("a claim's subrogation is recovered together: the rental and the tow with the repair", bool(same),
              ", ".join(f"{len(firsts.dropna(subset=['COLL', c])):,} claims with {c}" for c in pair) or "none")

    # the catalog gives every combustion model year its engine
    gas = vmy[~vmy["fuel_type"].isin(["Electric", "Hydrogen"])]
    rep.check("every combustion model year in the catalog has its engine (cylinders and displacement)",
              bool(gas[["engine_cylinders", "engine_displacement_l"]].notna().all().all()), f"{len(gas):,} model years")


def integrity_audit_v119(rep, t: dict, valuation, out: Path = None) -> None:
    """Record-level consistency found by the audit of v1.1.9: a write-off is removed (backdated) only once the
    company knows of it; occasional youthful operators; marital status on divorce; fatal crashes; endorsement bills
    on a lapsing policy; contacts after a cancellation; company placement on the quote day; opening telematics
    enrollment dates; and a salvage car's later losses."""
    pol, term, risk, drv, veh = t["policy"], t["policy_term"], t["exposure"], t["driver"], t["insured_vehicle"]
    clm, feat, pay, ledger, contact = t["claim"], t["claim_feature"], t["claim_payment"], t["premium_transaction"], t["customer_contact"]
    inv, inc, enrol = t["billing_invoice"], t["driver_incident"], t["telematics_enrollment"]
    V = str(np.datetime64(valuation, "D"))
    nextday = lambda col: (pd.to_datetime(col) + pd.Timedelta(days=1)).dt.strftime("%Y-%m-%d")

    # a car written off or wrecked, claimed here, is taken off once the claim is reported: its removal is backdated
    # to the day after the loss, but booked, re-rated and cancelled no earlier than the report
    gone = veh[veh["removal_reason"].isin(["Total Loss", "Destroyed or Stolen"])][["insured_vehicle_id", "policy_id", "removed_date"]]
    # (a wreck claimed here only through liability features, presented later, is the customer taking it off)
    pdc = feat.loc[feat["coverage_code"].isin(["COLL", "COMP", "RENT", "TOW", "UMPD"]), "claim_id"]
    c = clm.loc[clm["claim_id"].isin(pdc), ["claim_id", "policy_id", "insured_vehicle_id", "loss_date", "report_date"]].assign(
        next_=lambda d: nextday(d["loss_date"]))
    hit = gone.merge(c, left_on=["insured_vehicle_id", "removed_date"], right_on=["insured_vehicle_id", "next_"], suffixes=("", "_c"))
    hit = hit.groupby(["policy_id", "removed_date"])["report_date"].max().reset_index()
    # (a cancellation for a death or for non-payment that day is not the removal's, and a car lost on a term's last
    # day is simply not renewed: the renewal was rated when it was offered)
    # (a cancellation is the removal's when the policy had no other car left that day)
    left_cars = veh[["policy_id", "added_date", "removed_date"]].merge(hit[["policy_id", "removed_date"]].rename(
        columns={"removed_date": "on"}), on="policy_id")
    left_cars = left_cars[(left_cars["added_date"] <= left_cars["on"]) & ~(left_cars["removed_date"] <= left_cars["on"])]
    emptied = hit[~pd.MultiIndex.from_frame(hit[["policy_id", "removed_date"]]).isin(
        pd.MultiIndex.from_frame(left_cars[["policy_id", "on"]]))][["policy_id", "removed_date"]]
    canc = ledger[(ledger["transaction_type"] == "Cancellation") & (ledger["change_reason"] == "Insured Request")].merge(
        emptied, left_on=["policy_id", "effective_date"], right_on=["policy_id", "removed_date"])[ledger.columns]
    tx = pd.concat([ledger[ledger["transaction_type"] == "Endorsement"], canc]).merge(
        hit, left_on=["policy_id", "effective_date"], right_on=["policy_id", "removed_date"])
    rr = risk.loc[risk["endorsement_number"] > 0, ["policy_id", "coverage_start_date", "rating_date"]].merge(
        hit, left_on=["policy_id", "coverage_start_date"], right_on=["policy_id", "removed_date"])
    path = (out / "answer_key" / "unreported_claim.csv") if out is not None else None
    unrep = pd.read_csv(path) if path is not None and path.exists() else pd.DataFrame(columns=["insured_vehicle_id", "loss_date", "coverage_code"])
    # (a car traded or sold the day after a loss its owner has not reported yet left for its own reason)
    u = unrep[unrep["coverage_code"].isin(["COLL", "COMP", "UMPD"])].merge(
        veh.loc[veh["removal_reason"].isin(["Total Loss", "Destroyed or Stolen"]) | veh["removal_reason"].isna(),
                ["insured_vehicle_id", "removed_date"]], on="insured_vehicle_id")
    early_known = u["removed_date"].notna() & (u["removed_date"] == nextday(u["loss_date"])) if len(u) else pd.Series([], dtype=bool)
    rep.check("a car lost in a physical damage claim is taken off, re-rated and booked only once the claim is reported "
              "(backdated), and one whose claim is not yet reported is still on the policy",
              bool((tx["processed_date"] >= tx["report_date"]).all() and (rr["rating_date"] >= rr["report_date"]).all()
                   and not early_known.any()), f"{len(hit):,} removals after a claim, {len(u):,} unreported physical damage claims")
    # rows are rated on or before they start, except a period re-rated by a write-off removal, rated on the report
    late = risk[risk["rating_date"] > risk["coverage_start_date"]]
    lt = late.merge(clm[["policy_id", "report_date", "loss_date"]], on="policy_id")
    ok = lt[(lt["report_date"] == lt["rating_date"]) & (lt["loss_date"] < lt["coverage_start_date"])]["exposure_id"].unique()
    rep.check("an exposure row is rated by the day it starts, unless it follows a car's backdated removal (rated the "
              "day the claim was reported)", bool(late["exposure_id"].isin(ok).all()), f"{len(late):,} rows rated after they start")

    # occasional youthful operator: one car a period, and only when a young listed driver has no car of their own
    key = ["policy_term_id", "endorsement_number"]
    oy = risk.groupby(key)["occasional_youthful_operator"].apply(lambda x: (x == "Y").sum())
    per = risk.drop_duplicates(key)[key + ["policy_id", "coverage_start_date"]]
    # (an excluded driver is not rated: a young one brings no surcharge)
    listed = drv[drv["driver_status"] != "Excluded"]
    d = per.merge(listed[["driver_id", "policy_id", "date_of_birth", "added_date", "removed_date"]], on="policy_id")
    d = d[(d["added_date"] <= d["coverage_start_date"]) & ~(d["removed_date"] <= d["coverage_start_date"])]
    young = completed_age(d["coverage_start_date"], d["date_of_birth"]) < 25
    d = d[young].merge(risk[key + ["driver_id"]].drop_duplicates().assign(own=1), on=key + ["driver_id"], how="left")
    free = d[d["own"].isna()].groupby(key).size()
    want = pd.Series(pd.MultiIndex.from_frame(per[key]).isin(free.index), index=pd.MultiIndex.from_frame(per[key]))
    rep.check("an occasional youthful operator is charged on one car, and only when a rated driver under 25 has no car "
              "of their own", bool((oy <= 1).all() and ((oy.reindex(want.index) > 0) == want).all()),
              f"{(oy > 0).sum():,} periods charged, {int(want.sum()):,} with a young driver without a car")

    # marital status: a divorced spouse is divorced; a couple killed together leaves no widow
    div = drv[drv["removal_reason"] == "Divorce"]
    dead = drv[drv["removal_reason"] == "Deceased"]
    pair = dead.merge(dead, on=["policy_id", "removed_date"])
    # (a couple: the named insured and the spouse. Two other members of a household can die the same day, when the
    # named insured's death ends the policy, and one of them may long have been widowed)
    pair = pair[(pair["driver_id_x"] != pair["driver_id_y"]) & pair["driver_role_x"].isin(["Named Insured", "Spouse"])
                & pair["driver_role_y"].isin(["Named Insured", "Spouse"])]
    rep.check("a spouse who leaves in a divorce is divorced, and a couple killed together leaves no widow",
              bool((div["marital_status"] == "D").all() and not (pair["marital_status_x"] == "W").any()),
              f"{len(div):,} divorces, {len(pair) // 2:,} couples killed together")

    # a crash whose driver died by the next day has a police report; a rental stops at the death of the only driver
    crash = clm[clm["cause_of_loss"].isin(["AF_MV", "AF_SV", "NAF"])].merge(
        dead[["driver_id", "removed_date"]], left_on="involved_driver_id", right_on="driver_id")
    nd = crash[crash["removed_date"] == nextday(crash["loss_date"])]
    ends = term[term["cancel_reason"] == "Insured Deceased"][["policy_id", "cancel_date"]]
    rent = feat[feat["coverage_code"] == "RENT"].merge(clm[["claim_id", "policy_id", "loss_date", "exposure_id"]], on="claim_id").merge(ends, on="policy_id")
    rent = rent[rent["cancel_date"] >= rent["loss_date"]].merge(risk[["exposure_id", "rental_reimbursement"]], on="exposure_id")
    # (only where no listed driver was left: a household member who survives may still need the car)
    on_loss = rent[["claim_id", "policy_id", "loss_date", "cancel_date"]].merge(drv[["policy_id", "added_date", "removed_date"]], on="policy_id")
    on_loss = on_loss[(on_loss["added_date"] <= on_loss["loss_date"]) & ~(on_loss["removed_date"] < on_loss["loss_date"])]
    survivor = on_loss[on_loss["removed_date"].isna() | (on_loss["removed_date"] > on_loss["cancel_date"])]["claim_id"].unique()
    rent = rent[~rent["claim_id"].isin(survivor)]
    loss = pay[pay["payment_type"] == "Loss"].groupby("claim_feature_id")["amount"].sum()
    paid = rent["claim_feature_id"].map(loss).fillna(0)
    days = (pd.to_datetime(rent["cancel_date"]) - pd.to_datetime(rent["loss_date"])).dt.days
    daily = rent["rental_reimbursement"].str.split("/").str[0].astype(float)
    rep.check("a crash whose driver died by the next day has a police report, and a rental stops when the household's "
              "only driver dies", bool((nd["police_report"] == "Y").all() and (paid <= days * daily + 0.01).all()),
              f"{len(nd):,} crashes with a death the next day, {len(rent):,} rentals on a policy ended by a death")

    # a lapsing policy pays no endorsement bill due after the installment it missed
    npt = term.loc[term["cancel_reason"] == "Non-Payment", "policy_term_id"]
    iv = inv[inv["policy_term_id"].isin(npt)]
    regular = iv[iv["invoice_type"].isin(["Installment", "Down Payment", "Paid in Full"])]
    missed = regular[regular["invoice_status"] != "Paid"].groupby("policy_term_id")["due_date"].min()
    after = iv[(iv["invoice_type"] != "Final Balance") & (iv["due_date"] >= iv["policy_term_id"].map(missed))]
    rep.check("a policy cancelled for non-payment pays no bill due after the installment it missed",
              bool((after["invoice_status"] != "Paid").all()), f"{len(npt):,} lapsed terms, {len(after):,} later bills")

    # contacts: no staff call on a Sunday or a holiday; nothing confirmed or chased once a policy is cancelled
    calls = contact[contact["contact_method"] == "Phone Call"]
    cdays = pd.to_datetime(calls["contact_date"])
    from pandas.tseries.holiday import USFederalHolidayCalendar
    observed = USFederalHolidayCalendar().holidays(cdays.min() - pd.Timedelta(days=7), cdays.max() + pd.Timedelta(days=7)) \
        if len(calls) else pd.DatetimeIndex([])
    # (the holidays themselves too: a Saturday New Year's Day is observed on the Friday, but no one calls that Saturday)
    fixed = calls["contact_date"].str[5:].isin(["01-01", "06-19", "07-04", "11-11", "12-25"]) & (cdays.dt.year >= 2021)
    hol = set(observed.strftime("%Y-%m-%d")) | set(calls.loc[fixed, "contact_date"])
    # (once the cancellation is on the books: one backdated to a write-off is booked when the claim is reported, and
    # what was confirmed or chased before then stands)
    # (an insured's death ends the policy that day: checked above)
    cx = term.dropna(subset=["cancel_date"])[["policy_term_id", "policy_id", "cancel_date", "cancel_reason"]]
    booked = standing_cancellations(ledger).groupby("policy_term_id")["processed_date"].min()
    cd_, bk = cx["cancel_date"].to_numpy().astype(str), booked.reindex(cx["policy_term_id"]).fillna("").to_numpy().astype(str)
    cx = cx.assign(on_books=np.where((bk > cd_) & (cx["cancel_reason"] != "Insured Deceased").to_numpy(), bk, cd_))
    ended = cx.groupby("policy_id")["on_books"].max()
    after_end = contact[contact["purpose"].isin(["Policy Change Confirmation", "Past Due Notice", "Notice of Cancellation"])]
    after_end = after_end[after_end["contact_date"] >= after_end["policy_id"].map(ended).fillna("9999")]
    dup = contact[contact["purpose"] == "Cancellation Confirmation"].duplicated(["policy_id", "contact_date"]).sum()
    rep.check("no staff call on a Sunday or a holiday; no change confirmation, past-due notice or notice of "
              "cancellation once the policy's cancellation is on the books, and one cancellation confirmation a day",
              bool(not ((cdays.dt.weekday == 6) | calls["contact_date"].isin(hol)).any() and len(after_end) == 0 and dup == 0),
              f"{len(calls):,} calls; {len(after_end):,} contacts after a cancellation; {dup:,} repeated confirmations")

    # a new policy is placed with its company on what the insurer knew on the quote day
    nb = term[term["business_type"] == "New"][["policy_id", "offer_date", "effective_date", "company_id", "insurance_score"]]
    p = pol.drop(columns=["company_id", "insurance_score"]).merge(nb, on="policy_id")     # as first written
    # (the record of its rated drivers: an excluded driver's is left out of the placement, as of the rating)
    first = drv[drv["driver_status"] != "Excluded"].merge(p[["policy_id", "effective_date"]], on="policy_id")
    first = first[first["added_date"] <= first["effective_date"]][["driver_id", "policy_id"]]
    i = inc.merge(first, on="driver_id").merge(p[["policy_id", "offer_date"]], on="policy_id")
    back = (pd.to_datetime(i["offer_date"]) - pd.Timedelta(days=3 * 365)).dt.strftime("%Y-%m-%d")
    i = i[(i["incident_date"] <= i["offer_date"]) & (i["incident_date"] > back) & (i["known_date"] <= i["offer_date"])]
    pts = i["incident_type"].map({"Minor Violation": 1, "Major Violation": 4}).fillna(3).groupby(i["policy_id"]).sum()
    pts = p["policy_id"].map(pts).fillna(0).to_numpy()
    score, no_hit, prior = p["insurance_score"].to_numpy(), p["insurance_score"].isna().to_numpy(), (p["prior_insurance"] == "Y").to_numpy()
    weak = (score < 680) | no_hit | (pts >= 2)
    tier = np.where((pts >= 5) | ((score < 560) & ~no_hit) | (~prior & weak), "Non-Standard",
                    np.where((score >= 740) & ~no_hit & (pts == 0) & prior, "Preferred", "Standard"))
    placed = p["company_id"].map(t["underwriting_company"].set_index("company_id")["tier"]).to_numpy()
    rep.check("a new policy is placed with its company on the score, prior insurance and record known on its quote day",
              bool((placed == tier).all()), f"{len(p):,} new policies, {(placed != tier).sum():,} placed otherwise")

    # an enrollment begins with a term: the policy's effective date then (an earlier one, before the extract)
    e = enrol.merge(pol[["policy_id", "original_inception_date", "term_months"]], on="policy_id")
    a, b_ = pd.to_datetime(e["original_inception_date"]), pd.to_datetime(e["enrollment_date"])
    months = (b_.dt.year - a.dt.year) * 12 + (b_.dt.month - a.dt.month)
    day_ok = (b_.dt.day == a.dt.day) | (b_.dt.is_month_end & (b_.dt.day < a.dt.day))
    rep.check("a telematics enrollment begins on one of the policy's term effective dates",
              bool(((months % e["term_months"] == 0) & day_ok & (months >= 0)).all()), f"{len(e):,} enrollments")

    # a car its owner kept after a total loss has no further loss in that term
    kept = feat[feat["owner_retained_salvage"] == "Y"].merge(clm[["claim_id", "policy_term_id", "insured_vehicle_id", "loss_date"]], on="claim_id")
    more = kept.merge(clm[["claim_id", "policy_term_id", "insured_vehicle_id", "loss_date"]], on=["policy_term_id", "insured_vehicle_id"],
                      suffixes=("", "_later"))
    more = more[(more["loss_date_later"] > more["loss_date"]) | ((more["loss_date_later"] == more["loss_date"]) & (more["claim_id_later"] > more["claim_id"]))]
    rep.check("a car its owner kept after a total loss has no further loss in that term", len(more) == 0,
              f"{len(kept):,} owner-retained total losses")


def integrity_audit_v1111(rep, t: dict, valuation) -> None:
    """Record-level consistency found by the audit of v1.1.11: a renewal is issued, booked and billed as the company
    knew the policy, and adjusted when a write-off is reported later; a cancellation backdated to a write-off does not
    stop the offer sent before it was known; a company non-renewal records its reason, driver and incident, and a
    policy in force five years or more is non-renewed only on a ground 215 ILCS 5/143.19.1 lists."""
    term, risk, veh, clm, feat = t["policy_term"], t["exposure"], t["insured_vehicle"], t["claim"], t["claim_feature"]
    offers, ledger, inv, pol, drv, inc = (t["renewal_offer"], t["premium_transaction"], t["billing_invoice"], t["policy"],
                                          t["driver"], t["driver_incident"])
    V = str(np.datetime64(valuation, "D"))
    day = lambda x: pd.to_datetime(x)
    shift = lambda x, n: (day(x) + pd.Timedelta(days=n)).dt.strftime("%Y-%m-%d")
    wk = writeoff_known(veh, clm, feat).merge(veh[["insured_vehicle_id", "policy_id"]], on="insured_vehicle_id")
    wk = wk[wk["known"] > wk["removed_date"]]

    # renewal chronology: a car written off before a renewal took effect, reported after the renewal was rated
    ren = offers[offers["outcome"] == "Renewed"][["policy_id", "renewal_policy_term_id", "renewal_effective_date",
                                                     "revised_offer_date"]].astype({"renewal_policy_term_id": "int64"})
    r = wk.merge(ren, on="policy_id").merge(term[["policy_term_id", "rating_date", "written_premium"]],
                                             left_on="renewal_policy_term_id", right_on="policy_term_id")
    r = r[(r["removed_date"] <= r["renewal_effective_date"]) & (r["known"] > r["rating_date"]) & (r["known"] <= V)]
    # (a renewal voided because the policy had ended before it, its last car gone, is integrity_audit_v1112's)
    flat = term.loc[term["cancel_date"] == term["effective_date"], "policy_term_id"]
    r = r[~r["policy_term_id"].isin(flat)]
    r = r.sort_values("known").groupby("policy_term_id").tail(1)
    adj = ledger[ledger["transaction_type"] == "Endorsement"].merge(
        r[["policy_term_id", "renewal_effective_date", "known"]], left_on=["policy_term_id", "effective_date"],
        right_on=["policy_term_id", "renewal_effective_date"])
    # (with the few dollars the waiver rule may take off the adjustment: premium_transaction.waived_premium)
    adj = adj[adj["processed_date"] >= adj["known"]].assign(
        written_premium=lambda d: d["written_premium"] + (d["waived_premium"] if "waived_premium" in d else 0.0)
    ).groupby("policy_term_id")["written_premium"].sum()
    first_rows = risk[risk["endorsement_number"] == 0].groupby("policy_term_id").agg(
        prem=("total_premium", "sum"), rated=("rating_date", "min"))
    rr = r.set_index("policy_term_id").join(first_rows).join(adj.rename("adjust"))
    booked = ledger[ledger["transaction_type"] == "Renewal"].set_index("policy_term_id")["processed_date"]
    bills = inv[inv["invoice_type"].isin(["Paid in Full", "Down Payment"])].set_index("policy_term_id")
    plan = term.set_index("policy_term_id")["payment_plan"].reindex(rr.index).to_numpy()
    n_inst = np.where(plan == "Paid in Full", 1, pol.set_index("policy_id")["term_months"].reindex(rr["policy_id"]).to_numpy())
    first_bill = bills["premium_amount"].reindex(rr.index).to_numpy()
    issued_ok = np.abs(first_bill * n_inst - rr["written_premium"].to_numpy()) <= 0.01 * n_inst + 0.005
    rep.check("a renewal rated before a write-off was reported is written, booked and first billed with the lost car, "
              "and re-rated back to its first day once the claim is reported (an endorsement booked then)",
              bool((rr["adjust"].notna()).all() and np.allclose(rr["adjust"].fillna(0), rr["prem"] - rr["written_premium"], atol=0.011)
                   and (booked.reindex(rr.index) < rr["known"]).all() and (rr["rated"] >= rr["known"]).all()
                   and issued_ok.all()),
              f"{len(rr):,} renewals adjusted after the report; written ${rr['written_premium'].sum():,.0f}, "
              f"adjustments ${rr['adjust'].fillna(0).sum():,.0f}")
    # reported after the offer and by the time the renewal took effect: the renewal is revised no earlier than the report
    q = wk.merge(offers[offers["outcome"] == "Renewed"][["policy_id", "offer_date", "renewal_effective_date",
                                                          "renewal_policy_term_id"]], on="policy_id")
    q = q[(q["removed_date"] <= q["renewal_effective_date"]) & (q["known"] > q["offer_date"]) & (q["known"] <= q["renewal_effective_date"])]
    rated_on = term.set_index("policy_term_id")["rating_date"].reindex(q["renewal_policy_term_id"].astype("int64")).to_numpy()
    # (or, when the car was already off the policy as the company knew it, the loss reported a term late, written with
    # it and adjusted back to its first day on the report)
    rem = ledger[(ledger["transaction_type"] == "Endorsement") & ledger["change_reason"].str.contains("Vehicle Removed (", regex=False, na=False)]
    adj_on = rem.groupby(["policy_term_id", "effective_date"])["processed_date"].min()
    adj_on = adj_on.reindex(pd.MultiIndex.from_arrays([q["renewal_policy_term_id"].astype("int64"), q["renewal_effective_date"]])).to_numpy()
    revised = rated_on >= q["known"].to_numpy()
    adjusted = ~revised & ~pd.isna(adj_on) & (adj_on.astype(str) >= q["known"].to_numpy().astype(str))
    rep.check("a renewal whose car was written off and reported between the offer and the renewal date is re-rated on or "
              "after the report, not on the backdated removal (or written with the car and adjusted back to its start on "
              "the report, when the loss was a term earlier)", bool((revised | adjusted).all()),
              f"{len(q):,} such renewals, {adjusted.sum():,} of them adjusted")

    # a cancellation backdated to a write-off, known only at the claim's report, leaves the offer sent before then
    last_car = term[term["cancel_reason"] == "Insured Request"][["policy_term_id", "policy_id", "cancel_date", "expiration_date"]]
    lc = last_car.merge(wk, left_on=["policy_id", "cancel_date"], right_on=["policy_id", "removed_date"])
    must = lc[(lc["cancel_date"] <= shift(lc["expiration_date"], -45)) & (lc["known"] > shift(lc["expiration_date"], -30))
              & (lc["known"] <= lc["expiration_date"]) & (shift(lc["expiration_date"], -30) <= V)].drop_duplicates("policy_term_id")
    got = offers.set_index("expiring_policy_term_id")["outcome"].reindex(must["policy_term_id"])
    rep.check("a term cancelled from the day after its last car was written off, the claim reported only after the "
              "renewal offer was due (and by the renewal date), still had its offer sent, ending 'Canceled Before Renewal'",
              bool((got == "Canceled Before Renewal").all()), f"{len(must):,} such terms")

    # company non-renewals: a reason, the driver and the incident it rests on; the five-year rule
    o = offers.copy()
    nr = o["underwriting_decision"] == "Non-Renew"
    rep.check("a company non-renewal records its reason, driver and incident, and a renewal none",
              bool(o.loc[nr, "underwriting_reason"].notna().all() and o.loc[nr, "underwriting_driver_id"].notna().all()
                   and o.loc[nr, "underwriting_incident_id"].notna().all()
                   and o.loc[~nr, ["underwriting_driver_id", "underwriting_incident_id"]].isna().all().all()
                   and o.loc[~nr, "underwriting_reason"].fillna("").eq("").all()),
              f"{nr.sum():,} company non-renewals: {o.loc[nr, 'underwriting_reason'].str.split(';').str[0].value_counts().to_dict()}")
    x = o[nr].merge(pol[["policy_id", "original_inception_date"]], on="policy_id").merge(
        drv[["driver_id", "policy_id", "added_date", "removed_date"]].rename(columns={"policy_id": "drv_policy"}),
        left_on="underwriting_driver_id", right_on="driver_id", how="left")
    on_day = ((x["drv_policy"] == x["policy_id"]) & (x["added_date"] <= x["offer_date"])
              & ~(x["removed_date"] <= x["offer_date"]))
    i = inc.set_index("incident_id").reindex(x["underwriting_incident_id"].astype("int64"))
    own = (i["driver_id"].to_numpy() == x["underwriting_driver_id"].to_numpy()) & (i["known_date"].to_numpy() <= x["offer_date"].to_numpy())
    mature = completed_age(x["renewal_effective_date"], x["original_inception_date"]) >= 5    # by the renewal date
    # the grounds, from the driver's record known on the notice day
    rec = x[["renewal_offer_id", "underwriting_driver_id", "offer_date"]].merge(
        inc[["driver_id", "incident_date", "known_date", "conviction_date", "incident_type", "description"]],
        left_on="underwriting_driver_id", right_on="driver_id")
    rec = rec[rec["known_date"] <= rec["offer_date"]]
    # (in calendar months back from the notice: a conviction by its court date, a suspension by the day the driver was
    # caught driving on it)
    within = lambda col, n: completed_months(rec[col], rec["offer_date"]) < n
    viol = rec["incident_type"].isin(["Minor Violation", "Major Violation"]) & rec["conviction_date"].notna()
    conv = rec["description"].isin(["DUI", "Leaving the scene"]) & viol & within("conviction_date", 36)
    susp = (rec["description"] == "Driving while suspended") & within("incident_date", 12)
    three = (viol & within("conviction_date", 12)).groupby(rec["renewal_offer_id"]).transform("sum") >= 3
    ground = (conv | susp | three).groupby(rec["renewal_offer_id"]).any().reindex(x["renewal_offer_id"]).fillna(False).to_numpy()
    cites = x["underwriting_reason"].str.contains("143.19.1", regex=False).to_numpy()
    rep.check("a company non-renewal rests on a driver on the policy on the notice date and an incident of theirs known "
              "by then; a policy in force five years or more only on a ground 215 ILCS 5/143.19.1 lists (a DUI or "
              "leaving-the-scene conviction in the 36 calendar months before the notice, by its court date, a suspended "
              "license or convictions for three moving violations in 12), cited",
              bool(on_day.all() and own.all() and (ground[mature] & cites[mature]).all() and not cites[~mature].any()),
              f"{mature.sum():,} of {len(x):,} on policies in force five years or more")


def integrity_audit_v1112(rep, t: dict, valuation) -> None:
    """Record-level consistency found by the audit of v1.1.12: a car its owner kept after a total loss loses its
    physical damage cover at the renewal only once the company knows of the loss (the claim's report), so a renewal
    issued before the report is billed with the cover and adjusted after it; a renewal that took effect before the
    company learned the policy had ended (its last car written off) was issued and billed, and is cancelled from its
    first day once the claim is reported; one claimant number is one person on every injury coverage of a claim."""
    term, risk, clm, feat, veh = t["policy_term"], t["exposure"], t["claim"], t["claim_feature"], t["insured_vehicle"]
    offers, ledger, inv, pol = t["renewal_offer"], t["premium_transaction"], t["billing_invoice"], t["policy"]
    V = str(np.datetime64(valuation, "D"))
    tid = lambda x: x.astype("int64")
    booked = ledger[ledger["transaction_type"] == "Renewal"].set_index("policy_term_id")["processed_date"]
    first = inv[inv["installment_number"] == 1].set_index("policy_term_id")
    plan, months = term.set_index("policy_term_id")["payment_plan"], pol.set_index("policy_id")["term_months"]
    n_inst = lambda pid, tid_: np.where(plan.reindex(tid_).to_numpy() == "Paid in Full", 1, months.reindex(pid).to_numpy())

    # retained salvage: the renewal after the loss, by when the claim was reported, and each later one rated before the
    # report too (a six-month policy can renew twice before it): every renewal the company issued not knowing of the
    # loss keeps the cover as issued and is adjusted on the report
    kept = feat[feat["coverage_code"].isin(["COLL", "COMP"]) & (feat["total_loss"] == "Y") & (feat["owner_retained_salvage"] == "Y")]
    k = clm[clm["claim_id"].isin(kept["claim_id"])][["claim_id", "policy_term_id", "insured_vehicle_id", "loss_date", "report_date"]]
    k = k.merge(term[["policy_term_id", "policy_id", "effective_date"]].rename(columns={"effective_date": "loss_term_start"}),
                on="policy_term_id")
    ren = offers[offers["outcome"] == "Renewed"][["expiring_policy_term_id", "renewal_policy_term_id", "policy_id"]]
    k = k.drop(columns="policy_term_id").merge(ren, on="policy_id")
    k["renewal_policy_term_id"] = tid(k["renewal_policy_term_id"])
    k = k.merge(term[["policy_term_id", "effective_date", "rating_date", "written_premium"]],
                left_on="renewal_policy_term_id", right_on="policy_term_id", suffixes=("", "_r"))
    k = k[k["effective_date"] > k["loss_term_start"]].sort_values(["claim_id", "effective_date"], kind="stable")
    k = k[(k.groupby("claim_id").cumcount() == 0) | (k["rating_date"] < k["report_date"])].reset_index(drop=True)
    e0 = risk[risk["endorsement_number"] == 0]
    car = e0.set_index(["policy_term_id", "insured_vehicle_id"])[["collision_premium", "comprehensive_premium", "rating_date"]]
    car = car.reindex(pd.MultiIndex.from_arrays([k["renewal_policy_term_id"], k["insured_vehicle_id"]]))
    pd_prem = car["collision_premium"].fillna(0).to_numpy() + car["comprehensive_premium"].fillna(0).to_numpy()
    salv = ledger[(ledger["transaction_type"] == "Endorsement")
                  & ledger["change_reason"].str.contains("Physical Damage Removed (Salvage Title)", regex=False, na=False)]
    s_tx = salv.groupby("policy_term_id").agg(amount=("written_premium", "sum"), eff=("effective_date", "min"),
                                              processed=("processed_date", "min"), reason=("change_reason", "first"))
    sx = s_tx.reindex(k["renewal_policy_term_id"])
    # (a kept wreck traded in or sold before the renewal is not on it: nothing to remove)
    on_it = car["rating_date"].notna().to_numpy()
    before = (k["report_date"] <= k["rating_date"]).to_numpy() & on_it
    after = ((k["report_date"] > k["rating_date"]) & (k["report_date"] <= V)).to_numpy() & on_it
    unknown = (k["report_date"] > V).to_numpy() & on_it
    rows_prem = e0.groupby("policy_term_id")["total_premium"].sum().reindex(k["renewal_policy_term_id"]).to_numpy()
    alone = (sx["reason"].to_numpy() == "Physical Damage Removed (Salvage Title)")
    n_k = n_inst(k["policy_id"], k["renewal_policy_term_id"])
    bill_ok = np.abs(first["premium_amount"].reindex(k["renewal_policy_term_id"]).to_numpy() * n_k
                     - k["written_premium"].to_numpy()) <= 0.01 * n_k + 0.005
    ok_before = (pd_prem[before] == 0).all() and sx["amount"].isna().to_numpy()[before].all()
    ok_after = ((pd_prem[after] == 0).all() and sx["amount"].notna().to_numpy()[after].all()
                and (sx["eff"].to_numpy()[after] == k["effective_date"].to_numpy()[after]).all()
                and (sx["processed"].to_numpy()[after] >= k["report_date"].to_numpy()[after]).all()
                and (car["rating_date"].to_numpy()[after] >= k["report_date"].to_numpy()[after]).all()
                and (booked.reindex(k["renewal_policy_term_id"]).to_numpy()[after] < k["report_date"].to_numpy()[after]).all()
                and np.allclose(sx["amount"].to_numpy()[after & alone],
                                rows_prem[after & alone] - k["written_premium"].to_numpy()[after & alone], atol=0.011)
                and (sx["amount"].to_numpy()[after] < 0).all() and bill_ok[after].all())
    ok_unknown = sx["amount"].isna().to_numpy()[unknown].all()
    rep.check("a car its owner kept after a total loss loses its physical damage cover at the renewal as the company knew "
              "it: reported by the renewal's rating date, the renewal is written without the cover; reported after, the "
              "renewal is written, booked and first billed with it and adjusted back to its start once the claim is "
              "reported (an endorsement booked then); not reported by the valuation date, the cover stays",
              bool(ok_before and ok_after and ok_unknown and len(salv) == int(after.sum())),
              f"{before.sum():,} reported by the rating date, {after.sum():,} after (adjustments "
              f"${sx['amount'].fillna(0).to_numpy()[after].sum():,.0f}), {unknown.sum():,} not yet reported")

    # a renewal voided once the company learned its policy had ended before it
    wk = writeoff_known(veh, clm, feat).merge(veh[["insured_vehicle_id", "policy_id"]], on="insured_vehicle_id")
    exp = term[(term["cancel_reason"] == "Insured Request")][["policy_term_id", "policy_id", "effective_date", "cancel_date",
                                                              "expiration_date"]]
    lc = exp.merge(wk, left_on=["policy_id", "cancel_date"], right_on=["policy_id", "removed_date"])
    ew = exp.merge(wk, on="policy_id")
    ew = ew[(ew["removed_date"] > ew["effective_date"]) & (ew["removed_date"] <= ew["cancel_date"])]
    known = ew.groupby("policy_term_id")["known"].max()
    lc = lc.drop_duplicates("policy_term_id").assign(known=lambda d: known.reindex(d["policy_term_id"]).to_numpy())
    late = lc[lc["known"] > lc["expiration_date"]]
    o = offers.set_index("expiring_policy_term_id").reindex(late["policy_term_id"])
    decided = o["outcome"].isin(["Renewed", "Insured Did Not Renew", "Company Non-Renewal"]).all()
    rn = late.assign(renewal=o["renewal_policy_term_id"].to_numpy())[o["outcome"].to_numpy() == "Renewed"]
    rn = rn.assign(renewal=tid(rn["renewal"]))
    nt = term.set_index("policy_term_id").reindex(rn["renewal"])
    can = standing_cancellations(ledger).set_index("policy_term_id").reindex(rn["renewal"])
    issued = first["issue_date"].reindex(rn["renewal"]).to_numpy()
    voided = term[(term["cancel_date"] == term["effective_date"]) & (term["business_type"] == "Renewal")
                  & ~term["policy_term_id"].isin(risk["policy_term_id"])]
    ok = (decided and (nt["cancel_date"].to_numpy() == nt["effective_date"].to_numpy()).all()
          and (nt["cancel_reason"] == "Insured Request").all()
          and ~rn["renewal"].isin(risk["policy_term_id"]).any()
          and (booked.reindex(rn["renewal"]).to_numpy() < rn["known"].to_numpy()).all()
          and (can["effective_date"].to_numpy() == nt["effective_date"].to_numpy()).all()
          and (can["processed_date"].to_numpy() >= rn["known"].to_numpy()).all()
          and np.allclose(-can["written_premium"].to_numpy(), nt["written_premium"].to_numpy(), atol=0.011)
          and (pd.isna(issued) | (issued < rn["known"].to_numpy())).all()
          and set(voided["policy_term_id"]) <= set(rn["renewal"]))
    rep.check("a term cancelled from the day after its last car was written off, the claim reported only after the "
              "renewal date, had its renewal decided as the policy then stood: a renewal the customer took was issued, "
              "booked and billed, and is cancelled from its first day once the claim is reported, returning all it wrote",
              bool(ok), f"{len(late):,} such terms: {o['outcome'].value_counts().to_dict()}; "
              f"{len(voided):,} renewals cancelled from their first day")

    # one claimant number, one person: the same listed driver on every coverage they claim under, and a bodily injury
    # claimant (someone outside the car) never numbered as one of the car's own people
    inj = feat[feat["coverage_code"].isin(["BI", "UM", "MED"])]
    key = ["claim_id", "claimant_number"]
    who = inj.assign(who=inj["injured_driver_id"].fillna(-1)).groupby(key)["who"].nunique()
    mixed = inj.assign(bi=inj["coverage_code"] == "BI").groupby(key)["bi"].nunique()
    drv = clm.set_index("claim_id")["involved_driver_id"].reindex(inj["claim_id"]).to_numpy()
    at_wheel = inj[(inj["injured_driver_id"].to_numpy() == drv)]
    rep.check("a claimant number is one person within a claim: one listed driver (or none) on every injury coverage "
              "under it, no bodily injury claimant numbered as one of the insured car's people, and the driver at the "
              "wheel, when they claim, claimant 1",
              bool((who <= 1).all() and (mixed <= 1).all() and (at_wheel["claimant_number"] == 1).all()),
              f"{len(who):,} injured people on {inj['claim_id'].nunique():,} claims; "
              f"{int(((inj['coverage_code'] == 'BI').groupby(inj['claim_id']).any() & (inj['coverage_code'] == 'MED').groupby(inj['claim_id']).any()).sum()):,} "
              "claims with both bodily injury and medical payments")


def integrity_audit_v1113(rep, t: dict, valuation) -> None:
    """Record-level consistency found by the audit of v1.1.13: the telematics program works from the policy as the
    company knew it (a car written off but not yet reported is scored, and its discount applied; a renewal the company
    later cancels from its first day keeps the discount it was written with, and its enrollment ends with it); a car on
    an enrolled policy from a term's first day is in the program; a kept wreck reported before the renewal takes effect
    revises it; a claimant killed in the crash is paid through their estate, by check."""
    term, risk, veh, clm, feat = t["policy_term"], t["exposure"], t["insured_vehicle"], t["claim"], t["claim_feature"]
    offers, enrol, scores, pay = t["renewal_offer"], t["telematics_enrollment"], t["telematics_score"], t["claim_payment"]
    tt = term.set_index("policy_term_id")
    wk = writeoff_known(veh, clm, feat).merge(veh[["insured_vehicle_id", "policy_id"]], on="insured_vehicle_id")

    # every car on a term's first day, on a policy enrolled then, is in the program
    e0 = risk[risk["endorsement_number"] == 0][["exposure_id", "policy_id", "policy_term_id", "telematics_enrolled"]]
    e0 = e0.assign(s=tt["effective_date"].reindex(e0["policy_term_id"]).to_numpy())
    j = e0.merge(enrol[["policy_id", "enrollment_date", "end_date"]], on="policy_id")
    live = j[(j["enrollment_date"] <= j["s"]) & (j["end_date"].isna() | (j["end_date"] > j["s"]))]
    rep.check("every car on an enrolled policy on a term's first day is rated in the program (a replacement arriving that "
              "day too)", bool((live["telematics_enrolled"] == "Y").all()),
              f"{live['exposure_id'].nunique():,} first-day rows on enrolled terms, {(live['telematics_enrolled'] != 'Y').sum():,} not in it")

    # a renewal cancelled from its first day (the policy had ended before it, unknown) is written as offered, and an
    # enrollment on the policy then ends with it
    void = term[(term["cancel_date"] == term["effective_date"]) & (term["business_type"] == "Renewal")
                & ~term["policy_term_id"].isin(risk["policy_term_id"])]
    o = offers.dropna(subset=["renewal_policy_term_id"]).set_index("renewal_policy_term_id").reindex(void["policy_term_id"])
    plain = o["revised_offer_date"].isna().to_numpy()
    as_offered = np.isclose(void["written_premium"].to_numpy()[plain], o["renewal_premium"].to_numpy()[plain], atol=0.011)
    ve = enrol.merge(void[["policy_id", "effective_date", "cancel_date"]], on="policy_id")
    ve = ve[(ve["enrollment_date"] <= ve["effective_date"]) & (ve["end_reason"] == "Policy Canceled")
            & ~(ve["end_date"] < ve["effective_date"])]
    rep.check("a renewal cancelled from its first day, once the company learned the policy had ended before it, was "
              "written as offered (its cars' telematics discounts included), and the policy's enrollment ends with it",
              bool(as_offered.all() and (ve["end_date"] == ve["cancel_date"]).all()),
              f"{len(void):,} such renewals, {plain.sum():,} not revised; {len(ve):,} enrollments ending with one")

    # a car written off before a renewal offer but reported after it is on the policy as the company knew it: an
    # enrolled car is scored on its driving up to the loss, and the discount applies to the renewal written with it
    s_ = scores.merge(veh[["insured_vehicle_id", "removed_date"]], on="insured_vehicle_id")
    lost = wk.merge(veh[["insured_vehicle_id", "added_date"]], on="insured_vehicle_id").merge(
        offers[["policy_id", "expiring_policy_term_id", "offer_date", "renewal_effective_date", "outcome", "renewal_policy_term_id"]],
        on="policy_id")
    # (monitored: on the policy when the expiring term began; a car added mid-term joins at the next renewal)
    began = tt["effective_date"].reindex(lost["expiring_policy_term_id"]).to_numpy()
    lost = lost[(lost["removed_date"] <= lost["offer_date"]) & (lost["known"] > lost["offer_date"])
                & (lost["added_date"].to_numpy() <= began) & (lost["removed_date"].to_numpy() > began)]
    on = lost.merge(enrol[["policy_id", "enrollment_date", "end_date"]], on="policy_id")
    on = on[(on["enrollment_date"] < on["offer_date"]) & (on["end_date"].isna() | (on["end_date"] > on["offer_date"]))]
    # (one scored up to its loss; none if its monitoring started after the last score before it)
    got = on.merge(s_[["insured_vehicle_id", "period_end_date"]], on="insured_vehicle_id", how="left")
    hit = (got["period_end_date"] == got["removed_date"]).groupby([got["insured_vehicle_id"], got["offer_date"]]).any()
    late = on[(on["outcome"] == "Renewed") & (on["known"] > on["renewal_effective_date"])]
    ls = s_.merge(late[["insured_vehicle_id", "renewal_policy_term_id"]], on="insured_vehicle_id")
    ls = ls[ls["period_end_date"] == ls["removed_date"]]
    applied_ok = (ls["applied_to_policy_term_id"].astype("Int64") == ls["renewal_policy_term_id"].astype("Int64")).fillna(False)
    rep.check("an enrolled car written off before a renewal offer but reported after it is scored on its driving up to "
              "the loss, and a renewal written with it carries that score's discount",
              bool(hit.all() and applied_ok.all()),
              f"{len(hit):,} such cars, {int(hit.sum()):,} scored to the loss; {len(ls):,} scores applied to a renewal written "
              "with the car")

    # a kept wreck reported between a renewal's offer and its effective date revises the renewal on the report
    kept = feat[feat["coverage_code"].isin(["COLL", "COMP"]) & (feat["total_loss"] == "Y") & (feat["owner_retained_salvage"] == "Y")]
    k = clm[clm["claim_id"].isin(kept["claim_id"])][["policy_term_id", "report_date"]].merge(
        offers[offers["outcome"] == "Renewed"][["expiring_policy_term_id", "offer_date", "renewal_effective_date",
                                                "renewal_policy_term_id"]], left_on="policy_term_id", right_on="expiring_policy_term_id")
    k = k[(k["report_date"] > k["offer_date"]) & (k["report_date"] <= k["renewal_effective_date"])]
    rated = tt["rating_date"].reindex(k["renewal_policy_term_id"].astype("int64")).to_numpy()
    rep.check("a kept wreck reported after a renewal's offer and by its effective date revises the renewal on the report "
              "(its rating date)", bool((rated >= k["report_date"].to_numpy()).all()), f"{len(k):,} such renewals")

    # a claimant killed in the crash is paid through their estate, by check (a listed driver who died days after the
    # crash can be reimbursed for medical bills before then)
    fatal = feat.loc[feat["injury_type"] == "Fatality", ["claim_feature_id", "injured_driver_id"]]
    fp = pay[pay["claim_feature_id"].isin(fatal["claim_feature_id"]) & (pay["payment_type"] == "Loss") & (pay["amount"] > 0)
             & (pay["payee_type"] != "Vendor")].merge(fatal, on="claim_feature_id")
    unnamed = fp[fp["injured_driver_id"].isna()]
    rep.check("every loss payment to a person on a fatality feature of someone outside the policy is made to their "
              "estate, by check", bool(unnamed["payee_name"].str.startswith("Estate of ").all()
                                       and (unnamed["payment_method"] == "Check").all()),
              f"{len(unnamed):,} such payments; {len(fp) - len(unnamed):,} on listed drivers' fatality features")


def integrity_audit_v1115(rep, t: dict, valuation, vehicle_truth=None) -> None:
    """Checks added for the audit of v1.1.15 (docs/realism-audit-v1.1.15.md; the company's books by term, reinstatement
    and the policy's score are checked in integrity_ledger, integrity_ledger_extension, integrity_reinstatement and
    integrity_account_changes): a renewal is billed on the plan it chose; a total loss reserves tax and fees only once a
    replacement is bought; the pre-renewal review counts the drivers on the policy on its review date (the date of its
    notice of transfer, integrity_audit_v1118_transfers; the offer date until the review moved ahead of it); a crash with an
    excluded driver at the wheel is denied and closed at the desk; underwriting declines do not empty a segment's quotes
    not taken, and a competitor's premium moves with what it prices; a single-vehicle crash pays no body shop; a person
    has one injury; no car is worth more than its cap; a producer is hired while the agency is appointed."""
    dt = pd.to_datetime
    term, ledger, clm, feat, pay = t["policy_term"], t["premium_transaction"], t["claim"], t["claim_feature"], t["claim_payment"]
    reserves, veh, drv, inc, contact = t["claim_reserve_transaction"], t["insured_vehicle"], t["driver"], t["driver_incident"], t["customer_contact"]
    val = pd.Timestamp(valuation)

    # ---- 2. a renewal is billed, and paid or not, on the plan it chose: a term on the paid-in-full plan is never
    # cancelled for non-payment, a term that switched to a monthly plan can be, at about the rate of that plan
    nonpay = set(ledger.loc[(ledger["transaction_type"] == "Cancellation") & (ledger["change_reason"] == "Non-Payment"), "policy_term_id"])
    tt = term.sort_values(["policy_id", "term_number"], kind="stable")
    tt = tt.assign(was=tt.groupby("policy_id")["payment_plan"].shift(), nonpay=tt["policy_term_id"].isin(nonpay))
    ren = tt[tt["was"].notna() & (tt["effective_date"] >= str(dt(term["effective_date"]).min().year + 1))]
    rate = ren.groupby(["was", "payment_plan"])["nonpay"].agg(["mean", "size"])
    full = ren["payment_plan"] == "Paid in Full"
    rep.check("a term on the paid-in-full plan is never canceled for non-payment (a renewal is billed on the plan chosen "
              "for it, so a non-payment is drawn on that plan)", not ren.loc[full, "nonpay"].any(),
              "; ".join(f"{a} to {b} {r['mean']:.1%} of {int(r['size']):,}" for (a, b), r in rate.iterrows() if a != b))
    switched = ren[(ren["was"] == "Paid in Full") & (ren["payment_plan"] != "Paid in Full")]
    stayed = ren[(ren["was"] != "Paid in Full") & (ren["was"] == ren["payment_plan"])]
    if len(switched) >= 500:
        expect = stayed.groupby("payment_plan")["nonpay"].mean().reindex(switched["payment_plan"]).to_numpy().mean()
        rep.band("non-payment cancellations of renewals switched from paid in full to a monthly plan, against that plan's "
                 "rate on terms already on it (those who paid in full are steadier payers, so below 1)",
                 float(switched["nonpay"].mean() / max(expect, 1e-9)), (0.1, 2.0), "{:.2f}x")

    # ---- 4. tax and fees on a total loss: reserved only once the insured has bought a replacement (the purchase shown),
    # never in foresight of it: the payment for the car settles the reserve, a reserve set after it comes after the
    # replacement joined the policy (a household may also insure the new car elsewhere, or leave at the renewal: the
    # purchase is then not in the data), and leads to the reimbursement
    fin = pay[pay["transaction_type"] == "Final Payment"].groupby("claim_feature_id")["payment_date"].max()
    tl = feat[(feat["total_loss"] == "Y")].merge(clm[["claim_id", "insured_vehicle_id"]], on="claim_id")
    bought = veh.dropna(subset=["replaces_insured_vehicle_id"]).groupby("replaces_insured_vehicle_id")["added_date"].min()
    tl = tl.assign(settled=fin.reindex(tl["claim_feature_id"]).to_numpy(), bought=bought.reindex(tl["insured_vehicle_id"]).to_numpy())
    r = reserves[(reserves["reserve_type"] == "Loss") & reserves["claim_feature_id"].isin(tl["claim_feature_id"])]
    r = r.merge(tl[["claim_feature_id", "settled", "bought", "feature_status"]], on="claim_feature_id")
    supplemented = set(pay.loc[pay["transaction_type"] == "Supplemental Payment", "claim_feature_id"])
    later = r[(r["transaction_date"] > r["settled"]) & (r["change_amount"] > 0) & ~r["claim_feature_id"].isin(supplemented)]
    foresight = later[later["bought"].notna() & ~(later["bought"] < later["transaction_date"])]
    taxed = pay.loc[pay["transaction_type"] == "Tax and Fees", "claim_feature_id"]
    idle = later[~later["claim_feature_id"].isin(taxed) & (later["feature_status"] == "Closed")]
    reserved_for = later.groupby("claim_feature_id")["transaction_date"].min()
    rep.check("a total loss is settled by the payment for the car: a reserve for its tax and fees is set only once the "
              "insured has bought a replacement (after it joined the policy, if it did), reopening the file if it has "
              "closed, and is paid; every reimbursement follows such a reserve",
              len(foresight) == 0 and len(idle) == 0 and bool(taxed.isin(reserved_for.index).all()),
              f"{len(later):,} reserves set after a settlement ({int(later['bought'].isna().sum()):,} for a car not insured "
              f"here), {len(foresight):,} before the purchase, {len(idle):,} never paid; "
              f"{int(tl['reopen_date'].notna().sum()):,} total losses reopened")

    # ---- 5. the pre-renewal review places a policy on the drivers on it on its review date and their records known
    # then. The review runs at least 60 days before the renewal date, ahead of the offer, so that a move is notified in
    # time (215 ILCS 5/143.11b): its date is the notice of transfer's (transfer_notices). (Until the notices, the review
    # ran on the offer date, and this check read that date.) A renewal reviewed before the extract opened, its notice in
    # 2021 before the contacts begin, cannot be dated from the extract and is left out.
    W = {"Minor Violation": 1, "Major Violation": 4, "At-Fault Accident": 3}      # as simulate._renewal_review counts them
    moved = transfer_notices(term, contact).dropna(subset=["review_date"])
    on = drv[drv["driver_status"] == "Rated"][["driver_id", "policy_id", "added_date", "removed_date"]].merge(
        moved[["policy_id", "review_date", "renewal_effective_date"]], on="policy_id")
    on = on[(on["added_date"] <= on["review_date"]) & (on["removed_date"].isna() | (on["removed_date"] > on["review_date"]))]
    pts = on.merge(inc[inc["incident_type"].isin(list(W))], on="driver_id")
    eff = dt(pts["renewal_effective_date"])
    pts = pts[(pts["known_date"] <= pts["review_date"]) & (dt(pts["incident_date"]) <= eff)
              & (dt(pts["incident_date"]) > eff - pd.Timedelta(days=3 * 365))]
    points = pts.assign(w=pts["incident_type"].map(W)).groupby(["policy_id", "review_date"])["w"].sum()
    moved = moved.assign(points=points.reindex(pd.MultiIndex.from_frame(moved[["policy_id", "review_date"]])).fillna(0).to_numpy())
    score = moved["renewal_policy_term_id"].map(term.set_index("policy_term_id")["insurance_score"])     # (ordered on the review date)
    up, down = moved["company_id"] < moved["was"], moved["company_id"] > moved["was"]
    bad_up = up & (((moved["company_id"] == 1) & (moved["points"] > 0)) | ((moved["company_id"] == 2) & (moved["points"] >= 2)))
    # (moved down for its record, or its score: below the standard company's for the preferred, the non-standard
    # company's for the standard one; config.RETIER)
    bad_down = down & (((moved["was"] == 1) & (moved["points"] < 2) & ~(score < 680))
                       | ((moved["was"] == 2) & (moved["points"] < 5) & ~(score < 560)))
    rep.check("a renewal moved to another company had, on its review date (its notice of transfer), the record or score "
              "that move asks for: moved up, a clean record; moved down, a record or a score below the company's: the "
              "drivers on the policy that day, with what was known of them then (one who joins or leaves later, or an "
              "incident known later, does not count)",
              not bad_up.any() and not bad_down.any(),
              f"{int(up.sum()):,} renewals moved up and {int(down.sum()):,} down; {int(bad_up.sum()):,} and {int(bad_down.sum()):,} "
              "without the grounds on the review date")

    # ---- 7. a crash with an excluded driver at the wheel: the share of fault as for any crash, denied at the desk
    # (closed within weeks without payment: reserved meanwhile as any claim of its coverage is at first notice, as
    # integrity_audit_v1119_claims checks) and never referred for investigation
    dc = clm[clm["denial_reason"].notna()]
    df = feat[feat["claim_id"].isin(dc["claim_id"])]
    days = (dt(df["close_date"]).fillna(val) - dt(df["open_date"])).dt.days
    peak = reserves[(reserves["reserve_type"] == "Loss") & reserves["claim_feature_id"].isin(df["claim_feature_id"])] \
        .groupby("claim_feature_id")["outstanding_reserve"].max()
    paid_on = t["claim_payment"]
    paid_on = paid_on[(paid_on["payment_type"] == "Loss") & paid_on["claim_feature_id"].isin(df["claim_feature_id"])]["amount"].sum()
    siu = t["siu_referral"] if "siu_referral" in t else pd.DataFrame(columns=["claim_id"])
    crash = clm[clm["cause_of_loss"].isin(["AF_MV", "AF_SV", "NAF"])]
    rep.check("every crash has the insured's share of fault; one with an excluded driver at the wheel is denied at the desk: "
              "its features close within 35 days of opening (on a business day) without a loss payment, and it is never "
              "referred to special investigations",
              bool(crash["insured_fault_pct"].notna().all()) and bool((days <= DENIAL_CLOSE_MAX_DAYS).all())
              and abs(paid_on) < 0.005 and not siu["claim_id"].isin(dc["claim_id"]).any(),
              f"{len(dc):,} denied claims, {len(df):,} features: longest open {int(days.max()) if len(days) else 0} days, "
              f"largest reserve ${peak.max() if len(peak) else 0:,.0f}, paid ${paid_on:,.2f}")
    out = drv[drv["driver_status"] == "Excluded"]
    adults = out[out["driver_role"] == "Other Adult"]
    majors = inc[(inc["incident_type"] == "Major Violation")].groupby("driver_id").size()
    first = term.sort_values(["policy_id", "term_number"], kind="stable").groupby("policy_id").head(1).set_index("policy_id")
    opening = out[out["policy_id"].map(first["business_type"]) == "Renewal"]
    late = opening["added_date"].to_numpy() > opening["policy_id"].map(first["rating_date"]).to_numpy()
    rep.check("an excluded adult was excluded for a record: at least one major violation on it when the policy was "
              "written; an exclusion on a policy already renewing when the extract opens was on it before that term was rated",
              bool(majors.reindex(adults["driver_id"]).fillna(0).ge(1).all()) and not late.any(),
              f"{len(adults):,} excluded adults, {int(majors.reindex(adults['driver_id']).fillna(0).eq(0).sum()):,} without one; "
              f"{len(opening):,} exclusions on the opening book, {int(late.sum()):,} added after the term was rated")

    # ---- 8. underwriting declines are prospects of their own: the quotes offered convert in the segment it refers as
    # the funnel made them (no emptying of its quotes not taken), and a competitor's premium follows what it prices
    q = t["quote"]
    last = q[q["quote_status"] != "Superseded"]
    offered = last[last["quote_status"] != "Declined"]
    low = (offered["prior_insurance"] == "N") & (offered["insurance_score"] < QUOTE_DECLINE_SCORE)
    conv = lambda m: float((offered.loc[m, "bound"] == "Y").mean()) if m.any() else 0.0
    if low.sum() >= 300:
        rep.band("conversion of quotes offered to prospects with no prior insurance and a low score, against the rest's "
                 "(underwriting declines do not empty its quotes not taken)", conv(low) / max(conv(~low), 1e-9), (0.4, 1.4), "{:.2f}x")
    qs = q[q["competitor_annual_premium"].notna()].sort_values(["original_quote_id", "quote_version"])
    nxt = qs.groupby("original_quote_id").shift(-1)
    pair = nxt["quote_version"].notna()
    ours = nxt["quoted_annual_premium"] / qs["quoted_annual_premium"]
    theirs = nxt["competitor_annual_premium"] / qs["competitor_annual_premium"]
    own = pair & ((nxt["telematics_opt_in"] != qs["telematics_opt_in"]) | (nxt["term_months"] != qs["term_months"])
                  | (nxt["proposed_effective_date"] != qs["proposed_effective_date"]))
    theirs_too = pair & ((nxt["bi_limit"] != qs["bi_limit"]) | (nxt["number_of_vehicles"] != qs["number_of_vehicles"])
                         | (nxt["number_of_drivers"] != qs["number_of_drivers"])) & ((ours - 1).abs() > 0.01)
    same = (theirs - ours).abs() < 0.002
    rep.check("between versions of an agent's quote the best competing premium stays put when only something the company "
              "alone prices changes (its telematics discount, the term, its filed rate on another start date), and moves "
              "the same way as the company's, but not by the same factor every time, when the limit, cars or drivers change",
              bool(((theirs[own] - 1).abs() < 0.0005).all()) and bool((np.sign(theirs[theirs_too] - 1) == np.sign(ours[theirs_too] - 1)).all())
              and (not theirs_too.any() or float(same[theirs_too].mean()) < 0.5),
              f"{int(own.sum()):,} revisions of the company's own terms; {int(theirs_too.sum()):,} of limits, cars or drivers, "
              f"{same[theirs_too].mean() if theirs_too.any() else 0:.0%} with the competitor's premium moved by the same factor")

    # ---- 9. a single-vehicle crash damages property, not another car: its property damage pays the owner or the
    # owner's insurer, never a body shop
    vend = t["vendor"]
    sv = pay[pay["claim_id"].isin(clm.loc[clm["cause_of_loss"] == "AF_SV", "claim_id"])
             & pay["claim_feature_id"].isin(feat.loc[feat["coverage_code"] == "PD", "claim_feature_id"]) & (pay["payment_type"] == "Loss")]
    shop = sv["vendor_id"].map(vend.set_index("vendor_id")["vendor_type"]).eq("Body Shop")
    rep.check("a single-vehicle crash's property damage liability pays the property's owner or the owner's insurer, never a "
              "body shop", not shop.any(), f"{len(sv):,} payments: {sv['payee_type'].value_counts().to_dict()}")

    # ---- 10. one person, one injury: a listed driver or passenger claiming medical payments and uninsured motorist
    # cover on one crash has the same injury on both
    own = feat[feat["coverage_code"].isin(["MED", "UM"]) & feat["injured_driver_id"].notna()]
    kinds = own.groupby(["claim_id", "injured_driver_id"])["injury_type"].nunique()
    both = own.groupby(["claim_id", "injured_driver_id"])["coverage_code"].nunique() == 2
    rep.check("a person claiming medical payments and uninsured motorist cover on one crash has one injury type on both",
              bool((kinds[both] == 1).all()), f"{int(both.sum()):,} people with both, {int((kinds[both] > 1).sum()):,} coded two ways")

    # ---- 12. no car is worth more than NEW_VALUE_CAP times its price new, however clean and little driven; a lease is
    # written at about the price new
    msrp = veh.set_index("insured_vehicle_id")["vehicle_model_year_id"].map(t["vehicle_model_year"].set_index("vehicle_model_year_id")["msrp"])
    ratio = t["exposure"]["vehicle_value"].to_numpy() / msrp.reindex(t["exposure"]["insured_vehicle_id"]).to_numpy()
    lease_ok, note = True, ""
    if vehicle_truth is not None and "loan_original_amount" in vehicle_truth:
        vt = vehicle_truth.merge(veh[["insured_vehicle_id", "ownership"]], on="insured_vehicle_id")
        lr = vt["loan_original_amount"] / msrp.reindex(vt["insured_vehicle_id"]).to_numpy()
        leased, financed = vt["ownership"] == "Leased", vt["ownership"] == "Financed"
        lease_ok = bool(lr[leased].between(LEASE_COST_RANGE[0] - 0.001, LEASE_COST_RANGE[1] + 0.001).all())
        note = (f"; leases at {lr[leased].median():.0%} of the price at the median, loans at most {lr[financed].max():.0%} "
                f"of it" if leased.any() and financed.any() else "")
    rep.check(f"no car is valued above {NEW_VALUE_CAP:.0%} of its price new (to the $10 a value is rounded to), and a lease's "
              "capitalized cost is 94% to 102% of it",
              bool((ratio <= NEW_VALUE_CAP + 10 / msrp.min()).all()) and lease_ok,
              f"highest {np.nanmax(ratio):.0%} of the price new{note}")

    # ---- a producer is hired while the agency holds its appointment
    prod, ag = t["producer"], t["agency"]
    ended = prod.merge(ag[["agency_id", "termination_date"]], on="agency_id")
    ended = ended[ended["termination_date"].notna()]
    rep.check("a producer starts at an agency before any termination of its appointment",
              bool((ended["start_date"] < ended["termination_date"]).all()),
              f"{ended['agency_id'].nunique():,} agencies terminated, {len(ended):,} producers there")


def integrity_audit_v1114(rep, t: dict, valuation, truth=None) -> None:
    """Checks added for the audit of v1.1.14 (docs/realism-audit-v1.1.14.md): a wrecked car is not taken off the policy
    before the company has first notice of the crash; the sales tax and title fees on a total loss go to an insured who
    replaced the car in time; no bill or refund for a few dollars; a feature's payments are numbered as they were made,
    one a day to a payee; a check never cashed is reissued or remitted to the State Treasurer; drivers were first
    licensed at the ages people are; cars are driven about as far as real ones."""
    dt = pd.to_datetime
    veh, clm, feat, pay = t["insured_vehicle"], t["claim"], t["claim_feature"], t["claim_payment"]
    ledger, inv, rec, drv, contact = t["premium_transaction"], t["billing_invoice"], t["billing_receipt"], t["driver"], t["customer_contact"]
    val = pd.Timestamp(valuation)

    # ---- 1. first notice comes no later than the removal of a car destroyed in the crash, or of a driver killed in it
    lost = veh[veh["removal_reason"] == "Destroyed or Stolen"][["insured_vehicle_id", "policy_id", "removed_date"]]
    c = clm.assign(next_day=(dt(clm["loss_date"]) + pd.Timedelta(days=1)).dt.strftime("%Y-%m-%d"))
    lost = lost.merge(c[["claim_id", "insured_vehicle_id", "next_day", "report_date"]], left_on=["insured_vehicle_id", "removed_date"],
                      right_on=["insured_vehicle_id", "next_day"])
    # (a cancellation for non-payment the same day is the billing's, booked the day it takes effect, not the car's
    # removal or the driver's: the policy's other changes follow the first notice as usual)
    lapse = (ledger["change_reason"] == "Non-Payment").to_numpy()
    off = ledger[((ledger["transaction_type"] == "Cancellation") & ~lapse)
                 | ledger["change_reason"].fillna("").str.contains("Destroyed or Stolen", regex=False)]
    booked = lost.merge(off[["policy_id", "effective_date", "processed_date", "transaction_type"]], left_on=["policy_id", "removed_date"],
                        right_on=["policy_id", "effective_date"])
    # (a cancellation is the car's only where it was the policy's last car: one of a policy with another car on it that
    # day is the household's own, which can fall on any day, the day after a loss included)
    others = booked[["policy_id", "insured_vehicle_id", "removed_date"]].merge(
        veh[["policy_id", "insured_vehicle_id", "added_date", "removed_date"]], on="policy_id", suffixes=("", "_other"))
    others = others[(others["insured_vehicle_id_other"] != others["insured_vehicle_id"]) & (others["added_date"] <= others["removed_date"])
                    & (others["removed_date_other"].isna() | (others["removed_date_other"] > others["removed_date"]))]
    kept_car = booked["insured_vehicle_id"].isin(others["insured_vehicle_id"])
    booked = booked[~((booked["transaction_type"] == "Cancellation") & kept_car)]
    early = booked["processed_date"] < booked["report_date"]
    killed = feat[(feat["injury_type"] == "Fatality") & feat["injured_driver_id"].notna()].merge(
        clm[["claim_id", "report_date"]], on="claim_id").merge(
        drv[["driver_id", "policy_id", "removed_date"]], left_on="injured_driver_id", right_on="driver_id").drop_duplicates("driver_id")
    gone = ledger[((ledger["transaction_type"] == "Cancellation") & ~lapse) | ledger["change_reason"].fillna("").str.contains("Driver Removed", regex=False)]
    kb = killed.merge(gone[["policy_id", "effective_date", "processed_date"]], left_on=["policy_id", "removed_date"],
                      right_on=["policy_id", "effective_date"])
    rep.check("a car destroyed in a crash with a claim on the policy, and a driver killed in one, are taken off no earlier "
              "than the claim's first notice (the customer's call is that notice)",
              not early.any() and not (kb["processed_date"] < kb["report_date"]).any(),
              f"{len(lost):,} destroyed cars with a claim on the loss day, {int(early.sum()):,} removed before first notice; "
              f"{len(killed):,} drivers killed in crashes")

    # ---- 3. tax and fees on a total loss: paid after the settlement, to the insured, when a replacement came in time
    loss = pay[pay["payment_type"] == "Loss"]
    tax = loss[loss["transaction_type"] == "Tax and Fees"]
    settle = loss[loss["transaction_type"] == "Final Payment"].groupby("claim_feature_id")["payment_date"].max()
    tl = feat[(feat["total_loss"] == "Y") & (feat["owner_retained_salvage"] == "N")].merge(
        clm[["claim_id", "insured_vehicle_id"]], on="claim_id")
    tl = tl.assign(settled=settle.reindex(tl["claim_feature_id"]).to_numpy())
    tl = tl[tl["settled"].notna()]
    new = veh.dropna(subset=["replaces_insured_vehicle_id"])
    tl = tl.merge(new[["replaces_insured_vehicle_id", "added_date"]].rename(columns={"added_date": "bought"}),
                  left_on="insured_vehicle_id", right_on="replaces_insured_vehicle_id", how="left")
    paid_tax = tax.groupby("claim_feature_id")["payment_date"].min()
    tl = tl.assign(tax_date=paid_tax.reindex(tl["claim_feature_id"]).to_numpy())
    in_time = tl["bought"].notna() & (dt(tl["bought"]) <= dt(tl["settled"]) + pd.Timedelta(days=30))
    due = dt(pd.concat([tl["bought"].fillna(""), tl["settled"]], axis=1).max(axis=1)) + pd.Timedelta(days=25) <= val
    got = tl["tax_date"].notna()
    seen_late = got & tl["bought"].notna() & ~in_time
    rep.check("the tax and fees on a total loss are reimbursed to the insured, after the settlement and the purchase, when "
              "the replacement was bought within 30 days of the settlement (215 ILCS 5/154.9), and not for one bought later",
              bool((got | ~(in_time & due)).all()) and not seen_late.any()
              and bool((tl.loc[got, "tax_date"] >= tl.loc[got, "settled"]).all())
              and bool((tax["payee_type"].isin(["Insured", "State Treasurer"])).all()),
              f"{len(tl):,} settled total losses; {int(in_time.sum()):,} replaced on the policy within 30 days, "
              f"{int(got.sum()):,} reimbursed tax and fees")

    # ---- 4. the waiver rule: no bill and no refund for a few dollars
    refunds = rec[rec["receipt_type"] == "Refund"]
    waived = ledger["waived_premium"] if "waived_premium" in ledger else pd.Series(0.0, index=ledger.index)
    rep.check("no bill and no refund is for less than the waiver amount: a few dollars of additional or return premium "
              "are waived on the change or the cancellation (premium_transaction.waived_premium)",
              bool((inv["premium_amount"] >= WAIVER_UNDER - 0.005).all()) and bool((refunds["amount"] <= -WAIVER_UNDER + 0.005).all())
              and bool(ledger.loc[waived != 0, "transaction_type"].isin(["Endorsement", "Cancellation"]).all())
              and bool((waived.abs() < 2 * WAIVER_UNDER).all()),
              f"{int((waived != 0).sum()):,} transactions waive ${waived.abs().sum():,.0f} (net ${waived.sum():,.0f}); "
              f"smallest bill ${inv['premium_amount'].min():,.2f}, smallest refund ${-refunds['amount'].max():,.2f}")

    # ---- 5. payments in the order made: nothing partial after the final payment, one payment a day to a payee
    made = loss[loss["transaction_type"].isin(["Partial Payment", "Final Payment", "Tax and Fees", "Supplemental Payment",
                                               DEDUCTIBLE_REIMBURSEMENT])]
    final_id = made[made["transaction_type"] == "Final Payment"].groupby("claim_feature_id")["payment_id"].max()
    part = made[made["transaction_type"] == "Partial Payment"]
    after = part["payment_id"].to_numpy() > final_id.reindex(part["claim_feature_id"]).fillna(np.inf).to_numpy()
    twice = made.groupby(["claim_feature_id", "payment_date", "payee_name"]).size()
    rep.check("replayed by payment_id, no partial payment follows its feature's final payment, and a feature pays one "
              "payee once a day", not after.any() and bool((twice == 1).all()),
              f"{len(part):,} partial payments, {int(after.sum()):,} after the final; {int((twice > 1).sum()):,} same-day pairs")

    # ---- 6. checks never cashed: reissued once stale, or remitted to the State Treasurer as unclaimed property
    chk = pay[(pay["payment_method"] == "Check") & pay["payee_type"].isin(["Insured", "Claimant"])]
    out_ = chk[chk["payment_status"] == "Outstanding"]
    age = (val - dt(out_["payment_date"])).dt.days
    issued = dt(out_["payment_date"])
    report_year = issued.dt.year + UNCLAIMED_YEARS + (issued.dt.month > 6)
    report_day = pd.to_datetime(report_year.astype(str) + "-10-31") - pd.offsets.BDay(0)
    report_day = report_day.where(pd.to_datetime(report_year.astype(str) + "-10-31").dt.dayofweek < 5,
                                  pd.to_datetime(report_year.astype(str) + "-10-31") - pd.offsets.BDay(1))
    remit = pay[pay["transaction_type"] == "Unclaimed Property Remittance"]
    void = pay[pay["transaction_type"] == "Void"]
    orig = pay[(pay["payment_status"] == "Voided") & (pay["transaction_type"] != "Void")].set_index("check_number")
    rv = remit.merge(void[["claim_feature_id", "payment_date", "amount", "check_number"]], on=["claim_feature_id", "payment_date"],
                     suffixes=("", "_void"))
    rv = rv[np.isclose(rv["amount"], -rv["amount_void"])]
    cut = orig.reindex(rv["check_number_void"])
    old_enough = (dt(rv["payment_date"]).dt.year.to_numpy() - dt(cut["payment_date"]).dt.year.to_numpy()
                  - (dt(cut["payment_date"]).dt.month.to_numpy() > 6) >= UNCLAIMED_YEARS)
    rep.check("a check to a person that is never cashed does not stay outstanding: one of $250 or more is voided and "
              "reissued once stale, and a smaller one is remitted to the State Treasurer with the report before November 1 "
              "of the year it has been outstanding three years by June 30 (765 ILCS 1026/15-201, 15-403, 15-603)",
              not ((out_["amount"] >= STALE_REISSUE_MIN) & (age > STALE_DAYS_MAX)).any()
              and bool((report_day > val).all())
              and len(rv) == len(remit) and bool(old_enough.all())
              and bool((remit["payee_type"] == "State Treasurer").all()) and bool((remit["payment_method"] == "EFT").all()),
              f"{len(out_):,} checks to people outstanding (oldest {int(age.max()) if len(age) else 0:,} days, largest "
              f"${out_['amount'].max() if len(out_) else 0:,.2f}); {len(remit):,} remitted, ${remit['amount'].sum():,.2f}")
    owner = cut.rename_axis("check_number").reset_index().assign(remitted=rv["payment_date"].to_numpy(), claim_id=rv["claim_id"].to_numpy())
    owner = owner[(owner["payee_type"] == "Insured") & (owner["amount"] >= UNCLAIMED_NOTICE_MIN)]
    owner = owner.merge(clm[["claim_id", "policy_id"]], on="claim_id")
    notes = contact[contact["purpose"] == "Unclaimed Property Notice"][["policy_id", "contact_date"]]
    m = owner.merge(notes, on="policy_id", how="left")
    lead = (dt(m["remitted"]) - dt(m["contact_date"])).dt.days
    ok = m.assign(ok=(lead >= 60) & (lead <= 365)).groupby(["claim_id", "check_number"])["ok"].any()
    rep.check("an insured is sent a notice 60 days to a year before their uncashed check of $50 or more is reported as "
              "unclaimed property (765 ILCS 1026/15-501)", bool(ok.all()),
              f"{len(ok):,} such checks, {len(notes):,} notices")

    # ---- small items: no payment of a few dollars, and no collision deductible that swallows the car's value
    made = pay[(pay["payment_type"] == "Loss") & ~pay["transaction_type"].isin(STALE_CHECK_ROWS)]
    risk = t["exposure"]
    cover = risk[risk["collision_deductible"] > 0]
    share = cover["collision_deductible"] / cover["vehicle_value"]
    rep.check("no loss payment is under the minimum a claim pays, and a collision deductible is at most half the car's "
              "value when rated (never more than 0.6 of its value later in the term)",
              bool((made["amount"] >= MIN_CLAIM_PAYMENT - 0.005).all()) and bool((share <= 0.60).all()),
              f"smallest loss payment ${made['amount'].min():,.2f}; highest deductible share of value {share.max():.2f}")

    # ---- 7 and 2. licensing ages and mileage (calibration)
    born, licensed = dt(drv["date_of_birth"]), dt(drv["date_first_licensed"])
    at = (licensed - born).dt.days / 365.25
    grown = ((val - born).dt.days / 365.25) >= 25
    rep.check("no driver was licensed before 16", bool((completed_age(licensed.to_numpy().astype("M8[D]"), born.to_numpy().astype("M8[D]")) >= 16).all()))
    rep.band("drivers 25 and over first licensed before 17 (FHWA DL-20: about a third of people by 17)",
             float((at[grown] < 17).mean()), (0.22, 0.45), "{:.1%}", key="licensed before 17")
    rep.band("drivers 25 and over first licensed at 21 or later (adults who learned late or arrived from abroad)",
             float((at[grown] >= 21).mean()), (0.08, 0.30), "{:.1%}", key="licensed at 21 or later")
    if truth is not None and "true_annual_mileage" in truth:
        risk = t["exposure"]
        w = risk["earned_exposure"].to_numpy()
        miles = truth.set_index("exposure_id")["true_annual_mileage"].reindex(risk["exposure_id"]).to_numpy()
        rep.band("average miles a car is driven a year, by car-year (FHWA VM-1: 11,026 in 2023 for the nation's light-duty "
                 "vehicles; a metropolitan book runs below)", float((miles * w).sum() / w.sum()), (9_000, 11_500), "{:,.0f}",
                 key="mean true annual mileage")


SIU_LONGEST_DAYS = 180         # ASSUMED (autoins/claim_files.py): the longest an investigation runs
SIU_CLOSE_SLACK_DAYS = 14      # a file due to close on a weekend or holiday closes within the next five business days


def integrity_audit_v1117(rep, t: dict, valuation, vehicle_truth=None) -> None:
    """Checks added for the audit of v1.1.17 (docs/realism-audit-v1.1.17.md; the premium split by coverage is tested in
    tests/test_audit_v1116.py, the account's history in tests/test_audit_v1117.py): a total loss's case reserve holds no
    replacement tax and fees before the replacement is bought; an investigation runs at most SIU_LONGEST_DAYS and closes
    with its claim; a lease's end is shown only for a car still insured when it matured, and a car that leaves after its
    buyout leaves as bought; a policy that ended unrenewed gets no notice of cancellation, and a revised renewal offer
    reaches the customer by the renewal date."""
    clm, feat, pay, res, veh = t["claim"], t["claim_feature"], t["claim_payment"], t["claim_reserve_transaction"], t["insured_vehicle"]
    ex, term, contact, offers = t["exposure"], t["policy_term"], t["customer_contact"], t["renewal_offer"]
    V = str(pd.Timestamp(valuation).date())

    # ---- 1. a total loss's reserve before the insured buys a replacement: at most the car's value less the deductible
    # (the replacement's sales tax and fees come into it only once the purchase is shown), to the reserve's rounding
    tl = feat[(feat["total_loss"] == "Y") & feat["coverage_code"].isin(["COLL", "COMP"])].merge(
        clm[["claim_id", "exposure_id", "insured_vehicle_id"]], on="claim_id").merge(
        ex[["exposure_id", "vehicle_value", "collision_deductible", "comprehensive_deductible"]], on="exposure_id")
    ded = np.where(tl["coverage_code"] == "COLL", tl["collision_deductible"], tl["comprehensive_deductible"]).astype(float)
    tl = tl.assign(cap=np.maximum(tl["vehicle_value"].to_numpy(dtype=float) - ded, 0))
    settled = pay[pay["transaction_type"] == "Final Payment"].groupby("claim_feature_id")["payment_date"].min()
    bought = veh.dropna(subset=["replaces_insured_vehicle_id"]).groupby("replaces_insured_vehicle_id")["added_date"].min()
    tl = tl.assign(settled=settled.reindex(tl["claim_feature_id"]).fillna("9999-12-31").to_numpy(),
                   bought=bought.reindex(tl["insured_vehicle_id"]).fillna("9999-12-31").to_numpy())
    r = res[res["reserve_type"] == "Loss"].merge(tl[["claim_feature_id", "cap", "settled", "bought"]], on="claim_feature_id")
    early = r[(r["transaction_date"] < r["settled"]) & (r["transaction_date"] < r["bought"])]
    over = early["outstanding_reserve"] - early["cap"]
    rep.check("a total loss's case reserve before the car is paid for and before the insured buys a replacement is at most "
              "the car's value less the deductible (no replacement tax and fees in foresight of a purchase)",
              bool((over <= 5.0).all()),
              f"{early['claim_feature_id'].nunique():,} collision and comprehensive total losses; largest excess ${max(over.max(), 0) if len(over) else 0:,.2f}")

    # ---- 3. an investigation runs at most SIU_LONGEST_DAYS (one that has found nothing by then is cleared) and closes a
    # few days after its claim stands closed: no file is still open on a claim closed weeks before the valuation date
    siu = t["siu_referral"].merge(clm[["claim_id", "claim_status", "close_date"]], on="claim_id")
    done = siu[siu["closed_date"].notna()]
    took = (pd.to_datetime(done["closed_date"]) - pd.to_datetime(done["referral_date"])).dt.days
    still = siu[siu["closed_date"].isna()]
    behind = still[(still["claim_status"] == "Closed") & (pd.to_datetime(still["close_date"]) < pd.Timestamp(valuation) - pd.Timedelta(days=25))]
    rep.check("a special investigation runs at most 180 days (cleared then if it has found nothing) and is not left open on "
              "a claim closed weeks before the valuation date",
              bool((took <= SIU_LONGEST_DAYS + SIU_CLOSE_SLACK_DAYS).all() and behind.empty),
              f"{len(done):,} closed files, longest {int(took.max()) if len(took) else 0} days; {len(still):,} open "
              f"({int((still['claim_status'] == 'Closed').sum())} on claims closed in the last days)")

    # ---- 4. a lease's end (answer key) is shown only for a car on the policy when the lease matured, and a car that left
    # the policy after its lease was bought out is recorded as bought (owned, or financed), not still leased
    if vehicle_truth is not None and "lease_end" in vehicle_truth:
        last = term.sort_values(["policy_id", "term_number"], kind="stable").groupby("policy_id").tail(1)
        ends = last["cancel_date"].where(last["cancel_date"].notna(),
                                         last["expiration_date"].where(last["nonrenewal_reason"].notna(), "9999-12-31"))
        vm = veh.merge(vehicle_truth[["insured_vehicle_id", "lease_end", "lease_end_date"]], on="insured_vehicle_id")
        vm = vm[vm["lease_end"].notna()]
        gone = vm["removed_date"].fillna("9999-12-31")
        policy_end = vm["policy_id"].map(pd.Series(ends.to_numpy(), index=last["policy_id"].to_numpy())).fillna("9999-12-31")
        on_until = gone.where(gone < policy_end, policy_end)
        # (a lease extended and still running: its date is the day the extension runs to)
        shown_late = vm[(vm["lease_end"] != "Extended") & ((vm["lease_end_date"] > on_until) | (vm["lease_end_date"] > V))]
        bought_ = vm["lease_end"].isin(["Purchased", "Purchased with a Loan"])
        left_leased = vm[bought_ & vm["removed_date"].notna() & (vm["removed_date"] >= vm["lease_end_date"]) & (vm["ownership"] == "Leased")]
        rep.check("a lease's end is shown only for a car still insured on the day it matured (by the valuation date), and a "
                  "car that left the policy after its lease was bought out is recorded as owned or financed, not leased",
                  shown_late.empty and left_leased.empty,
                  f"{vm['lease_end'].value_counts().to_dict()}; bought out and still leased on the policy (recorded at the "
                  f"next renewal): {int((bought_ & vm['removed_date'].isna() & (vm['ownership'] == 'Leased')).sum())}")

    # ---- 6. a policy that ended unrenewed (its last term expired, not cancelled) has no cover to cancel from its
    # expiration: billing chases what is still owed with past-due notices, but sends no notice of cancellation
    last = term.sort_values(["policy_id", "term_number"], kind="stable").groupby("policy_id").tail(1)
    lapsed = last[last["cancel_date"].isna() & (last["expiration_date"] <= V)].set_index("policy_id")["expiration_date"]
    noc = contact[contact["purpose"] == "Notice of Cancellation"]
    after = noc[noc["contact_date"] >= noc["policy_id"].map(lapsed).fillna("9999-12-31")]
    # ... and a revised renewal offer reaches the customer by the renewal date (the offer revised last on or before it)
    rv = contact[contact["purpose"] == "Revised Renewal Offer"].assign(t=lambda d: pd.to_datetime(d["contact_date"])).sort_values("t")
    ro = offers.dropna(subset=["revised_offer_date"]).assign(t=lambda d: pd.to_datetime(d["revised_offer_date"])).sort_values("t")
    rv = pd.merge_asof(rv, ro[["t", "policy_id", "renewal_effective_date"]], on="t", by="policy_id")
    late = rv[rv["renewal_effective_date"].isna() | (rv["contact_date"] > rv["renewal_effective_date"])]
    rep.check("a policy that ended unrenewed gets no notice of cancellation from its expiration date, and every revised "
              "renewal offer reaches the customer on or before the renewal date",
              after.empty and late.empty,
              f"{len(lapsed):,} policies ended unrenewed; {len(rv):,} revised offers sent "
              f"({int((rv['contact_method'] == 'Phone Call').sum())} by phone)")


NOMINAL_INJURY_RESERVE_MOST = 3_500   # the nominal injury reserve (claims.NOMINAL_RESERVE, $2,500, trended) stays under this
PRESENTATION_PURITY_MOST = 0.95       # neither side of the nominal-reserve split is (almost) all of one outcome
VALUATION_LEAST_BUSINESS_DAYS = 3     # ASSUMED (autoins/claims.py VALUATION_BUSINESS_DAYS): business days to a valuation, at least
TOTAL_LOSS_RENTAL_GRACE_DAYS = 5      # ASSUMED (autoins/claims.py): a total loss's rental ends at most this long after settlement
NEAR_SETTLEMENT_MOST = 0.03           # share of total losses whose first reserve is within $1 of the settlement


def integrity_audit_v1118_reserves(rep, t: dict, valuation, feature_truth=None, start=None) -> None:
    """Checks added after the review of v1.1.18's claim reserves (tests/test_audit_v1118_reserves.py): an injury
    feature's reserve does not tell, from its opening or at a quarter's end, whether the claimant will be paid; a total
    loss is settled no sooner than the business day after its valuation, reserved on the company's own estimate (a
    multiple of $50) until then; a total loss's rental is paid for at most a few days past the car's settlement, and a
    rental's ultimate in the answer key is what it paid."""
    from pandas.tseries.holiday import USFederalHolidayCalendar
    clm, feat, pay, res, ex = t["claim"], t["claim_feature"], t["claim_payment"], t["claim_reserve_transaction"], t["exposure"]
    V = str(pd.Timestamp(valuation).date())
    loss = res[res["reserve_type"] == "Loss"].sort_values("reserve_transaction_id", kind="stable")
    first = loss.groupby("claim_feature_id")["outstanding_reserve"].first()
    lp = pay[pay["payment_type"] == "Loss"]

    # ---- 1. injury claims on an at-fault crash: a feature on the nominal reserve may yet be paid, and one above it may
    # never be. By its opening reserve, and among the features open at each quarter's end by whether the reserve has
    # ever been above the nominal one, both outcomes are on each side, neither side nearly all one
    bi = feat[feat["coverage_code"] == "BI"].merge(clm[["claim_id", "cause_of_loss", "denial_reason"]], on="claim_id")
    bi = bi[bi["cause_of_loss"].isin(["AF_MV", "AF_SV"]) & bi["denial_reason"].isna()]
    if feature_truth is not None:
        pays = bi["claim_feature_id"].map(feature_truth.set_index("claim_feature_id")["ultimate_paid_loss"]).fillna(0) > 0
    else:                                   # (without the answer key: the features closed by the valuation date)
        bi = bi[bi["feature_status"] == "Closed"]
        pays = bi["claim_feature_id"].map(lp.groupby("claim_feature_id")["amount"].sum()).fillna(0) > 0
    pays = pays.to_numpy()

    def split(low, among=True):
        """(nominal and unpaid, nominal and paid, above and unpaid, above and paid) among the features `among`, and the
        larger purity of a side (the share of its larger outcome: unpaid on the nominal side, paid above it)"""
        cells = [int((among & low & ~pays).sum()), int((among & low & pays).sum()), int((among & ~low & ~pays).sum()),
                 int((among & ~low & pays).sum())]
        return cells, max(cells[0] / max(cells[0] + cells[1], 1), cells[3] / max(cells[2] + cells[3], 1))

    cells, purity = split((bi["claim_feature_id"].map(first) <= NOMINAL_INJURY_RESERVE_MOST).to_numpy())
    rep.check("an injury feature's opening reserve on an at-fault crash does not tell whether it will be paid: some opened on "
              "the nominal reserve are paid, some opened above it never are", min(cells) > 0 and purity <= PRESENTATION_PURITY_MOST,
              f"{len(bi):,} features; opened nominal {cells[0]:,} unpaid and {cells[1]:,} paid, above {cells[2]:,} unpaid and "
              f"{cells[3]:,} paid", statistical=True)
    hist = t["claim_status_history"].sort_values("status_id", kind="stable")
    hist = hist[hist["claim_feature_id"].isin(bi["claim_feature_id"])]
    lr = loss[loss["claim_feature_id"].isin(bi["claim_feature_id"])]
    # (the quarters from the extract's start, the first left out: few claims are open then)
    worst, empty = 0.0, 0
    quarters = pd.date_range(str(pd.Timestamp(start).date()) if start is not None else str(clm["loss_date"].min()), V, freq="QE")[1:]
    for d in quarters.strftime("%Y-%m-%d"):
        status = bi["claim_feature_id"].map(hist[hist["status_date"] <= d].groupby("claim_feature_id")["status"].last())
        most = bi["claim_feature_id"].map(lr[lr["transaction_date"] <= d].groupby("claim_feature_id")["outstanding_reserve"].max())
        c, p = split((most <= NOMINAL_INJURY_RESERVE_MOST).to_numpy(), status.isin(["Open", "Reopened"]).to_numpy())
        empty += min(c) == 0
        worst = max(worst, p)
    rep.check("among the injury features on at-fault crashes open at each quarter's end, those whose reserve has never been "
              "above the nominal one include some that will be paid, and those above it some that never will",
              empty == 0 and worst <= PRESENTATION_PURITY_MOST,
              f"{len(quarters)} quarter ends, {empty} with an empty side; largest purity {worst:.1%}", statistical=True)

    # ---- 2. a total loss is valued some business days after its feature opens and settled no sooner than the business
    # day after: its first settlement payment is at least four business days after it opened (no settlement on the day
    # of the loss). Until the valuation its reserve is the company's own estimate of the car's value (the exposure
    # row's, less the deductible, rounded down to $50), so the opening reserve is seldom the settlement to the dollar
    tl = feat[(feat["total_loss"] == "Y") & feat["coverage_code"].isin(["COLL", "COMP", "UMPD"])].merge(
        clm[["claim_id", "exposure_id", "loss_date"]], on="claim_id").merge(
        ex[["exposure_id", "vehicle_value", "collision_deductible", "comprehensive_deductible"]], on="exposure_id")
    settle = lp[lp["transaction_type"].isin(["Partial Payment", "Final Payment"])]
    tl = tl.assign(paid_from=tl["claim_feature_id"].map(settle.groupby("claim_feature_id")["payment_date"].min()),
                   settled=tl["claim_feature_id"].map(settle.groupby("claim_feature_id")["amount"].sum()),
                   first=tl["claim_feature_id"].map(first))
    paid = tl.dropna(subset=["paid_from"])
    if len(paid):
        lo, hi = pd.Timestamp(paid["open_date"].min()), pd.Timestamp(paid["paid_from"].max())
        hol = USFederalHolidayCalendar().holidays(lo - pd.Timedelta(days=7), hi + pd.Timedelta(days=7))
        hol = list(hol) + [h + pd.Timedelta(days=1) for h in hol if h.month == 11 and h.dayofweek == 3 and h.day >= 22]
        # (business days after the opening day up to and including the payment's)
        days = np.busday_count((pd.to_datetime(paid["open_date"]) + pd.Timedelta(days=1)).to_numpy().astype("M8[D]"),
                               (pd.to_datetime(paid["paid_from"]) + pd.Timedelta(days=1)).to_numpy().astype("M8[D]"),
                               holidays=np.array(hol, dtype="M8[D]"))
    else:
        days = np.zeros(0, dtype=int)
    rep.check("a total loss is settled no sooner than the business day after it is valued, which is at least three business "
              "days after its feature opens: no settlement payment within three business days of the opening",
              bool((days >= VALUATION_LEAST_BUSINESS_DAYS + 1).all()),
              f"{len(paid):,} settled total losses; fewest business days from opening to the first settlement payment "
              f"{int(days.min()) if len(days) else 0}, on the day of the loss {int((paid['paid_from'] == paid['loss_date']).sum())}")
    ded = np.where(tl["coverage_code"] == "COMP", tl["comprehensive_deductible"], tl["collision_deductible"]).astype(float)
    estimate = np.maximum(np.floor((tl["vehicle_value"].to_numpy(dtype=float) - ded) / 50) * 50, 250.0)
    own = tl[tl["coverage_code"] != "UMPD"]
    near = (paid["first"] - paid["settled"]).abs() <= 1.0
    rep.check("a total loss's opening reserve is at most the car's value on its exposure row less the deductible, rounded "
              "down to $50 (the company's estimate before the valuation)",
              bool((own["first"].to_numpy() <= estimate[(tl["coverage_code"] != "UMPD").to_numpy()] + 0.005).all()),
              f"{len(own):,} collision and comprehensive total losses")
    rep.check("a total loss's opening reserve is seldom its settlement to the dollar",
              near.mean() <= NEAR_SETTLEMENT_MOST if len(paid) else True,
              f"{int(near.sum()):,} of {len(paid):,} ({near.mean() if len(paid) else 0:.1%}) within $1", statistical=True)
    # every opening loss reserve is a multiple of $50 but where a limit not itself one binds: an injury feature sharing
    # its per-accident limit with others (bodily injury, uninsured motorist), the uninsured motorist limit less what
    # the other driver's insurer paid, and gap cover's share of the car's value
    odd = feat.assign(first=feat["claim_feature_id"].map(first)).dropna(subset=["first"])
    odd = odd[(odd["first"] / 50 - np.round(odd["first"] / 50)).abs() > 1e-6]
    rep.check("every opening loss reserve is a multiple of $50, except where a bodily injury or uninsured motorist limit "
              "shared with other features (or less what another insurer paid), or gap cover's limit, binds",
              bool(odd["coverage_code"].isin(["BI", "UM", "GAP"]).all()),
              f"{len(first):,} opening reserves, {len(odd):,} not a multiple of $50: {odd['coverage_code'].value_counts().to_dict()}")

    # ---- 3. a total loss's rental: paid for the days to the car's settlement and at most a few more (at its daily limit
    # at the most: the amount paid over the daily limit is a floor on the days paid for)
    car = paid.groupby("claim_id")["paid_from"].min()
    rent = feat[feat["coverage_code"] == "RENT"].merge(clm[["claim_id", "loss_date", "exposure_id"]], on="claim_id").merge(
        ex[["exposure_id", "rental_reimbursement"]], on="exposure_id")
    rent = rent.assign(paid=rent["claim_feature_id"].map(lp.groupby("claim_feature_id")["amount"].sum()).fillna(0),
                       car=rent["claim_id"].map(car))
    on_total = rent[(rent["paid"] > 0) & rent["car"].notna()]
    least = on_total["paid"] / on_total["rental_reimbursement"].str.split("/").str[0].astype(float)
    to_settle = (pd.to_datetime(on_total["car"]) - pd.to_datetime(on_total["loss_date"])).dt.days
    over = least - to_settle - TOTAL_LOSS_RENTAL_GRACE_DAYS
    rep.check("a total loss's rental is paid for at most five days past the car's settlement (the amount over the daily "
              "limit, to the day)", bool((over <= 1 + 1e-6).all()),
              f"{len(on_total):,} rentals on settled total losses; most days past settlement {max(float((least - to_settle).max()), 0) if len(on_total) else 0:.1f}")
    if feature_truth is not None:
        done = rent[rent["feature_status"] == "Closed"]
        ultimate = done["claim_feature_id"].map(feature_truth.set_index("claim_feature_id")["ultimate_paid_loss"]).fillna(0)
        rep.check("a closed rental feature's ultimate in the answer key is what it paid", bool(np.isclose(ultimate, done["paid"], atol=0.005).all()),
                  f"{len(done):,} closed rental features")


def integrity_audit_v1118_renewals(rep, t: dict, valuation) -> None:
    """Checks added with the renewal timing fixes (tests/test_audit_v1118_renewals.py):

    * a renewal is written, booked and first billed on the day it takes effect (statutory accounting records written
      premium on the contract's effective date, SSAP No. 53), so whatever became of an offer nothing of the term after
      it is dated before that day, and its first bill is due RENEWAL_DUE_DAYS later (drafted that day on the bank-draft
      plan);
    * a renewal taken as offered is written at the offered premium; one whose terms the customer changed at the renewal
      (a plan, limits, cover, a declared use or mileage) is rated on the renewal date, with what was known that day;
    * an offer judges the occasional youthful operator surcharge on the renewal date, as the term written is rated: a
      driver who has turned 25 by then no longer brings it;
    * a household paying in full that pays late does so before a notice of cancellation would go, fewer each day late;
    * every cancellation for non-payment, whether it stands or a reinstatement reversed it, follows a written notice of
      cancellation mailed after the missed bill fell due and at least NONPAY_NOTICE_DAYS before it (215 ILCS 5/143.15)."""
    dt = pd.to_datetime
    ledger, term, inv, rec = t["premium_transaction"], t["policy_term"], t["billing_invoice"], t["billing_receipt"]
    offers, ex, drv, contact = t["renewal_offer"], t["exposure"], t["driver"], t["customer_contact"]
    V = str(pd.Timestamp(valuation).date())
    tt = term.set_index("policy_term_id")
    s_ = lambda x: np.asarray(x).astype(str)

    # ---- 1. nothing of a renewal before it takes effect: its premium transactions are processed, its bills issued and
    # its receipts dated on or after its first day, and the renewal transaction itself on that day. By offer: the term,
    # if any, that took effect on the policy on the renewal date (a renewal not taken has none, and nothing billed)
    first = pd.concat([ledger.groupby("policy_term_id")["processed_date"].min(), inv.groupby("policy_term_id")["issue_date"].min(),
                       rec.groupby("policy_term_id")["receipt_date"].min()], axis=1).min(axis=1)
    nxt = term[["policy_id", "effective_date", "policy_term_id"]].drop_duplicates(["policy_id", "effective_date"]).rename(
        columns={"effective_date": "renewal_effective_date", "policy_term_id": "next_term"})
    o = offers[["renewal_offer_id", "policy_id", "renewal_effective_date", "outcome"]].merge(nxt, on=["policy_id", "renewal_effective_date"], how="left")
    dated = first.reindex(o["next_term"].fillna(-1).astype("int64")).fillna("9999-12-31")
    o = o.assign(early=s_(dated) < s_(o["renewal_effective_date"]))
    by_outcome = o.groupby("outcome")["early"].agg(["sum", "size"])
    rt = term[term["business_type"] == "Renewal"]
    before = s_(first.reindex(rt["policy_term_id"]).fillna("9999-12-31")) < s_(rt["effective_date"])
    rn = ledger[ledger["transaction_type"] == "Renewal"]
    rep.check("nothing of a renewal is dated before it takes effect: the renewal is booked on its first day, and none of "
              "its transactions, bills or receipts comes earlier, whatever became of the offer",
              bool((rn["processed_date"] == rn["effective_date"]).all()) and not o["early"].any() and not before.any(),
              f"{len(rn):,} renewals booked; offers with a renewal record before the renewal date, by outcome: "
              + ", ".join(f"{k} {int(r['sum'])} of {int(r['size']):,}" for k, r in by_outcome.iterrows()))
    fb = inv[inv["installment_number"] == 1].merge(term[["policy_term_id", "business_type", "effective_date", "payment_plan"]], on="policy_term_id")
    fr, fn = fb[fb["business_type"] == "Renewal"], fb[fb["business_type"] != "Renewal"]
    lag = (dt(fr["due_date"]) - dt(fr["effective_date"])).dt.days
    # (on the bank-draft plan the first instalment is drafted on the renewal date: there is no post to wait for)
    want = np.where(fr["payment_plan"] == "Monthly EFT", 0, RENEWAL_DUE_DAYS)
    rep.check(f"a renewal's first bill (paid in full, or the down payment) is issued on the renewal date and due "
              f"{RENEWAL_DUE_DAYS} days later, or that day on the bank-draft plan; a new policy's goes out before it "
              f"starts and is due on its first day",
              bool((fr["issue_date"] == fr["effective_date"]).all() and (lag.to_numpy() == want).all()
                   and (fn["issue_date"] <= fn["effective_date"]).all() and (fn["due_date"] == fn["effective_date"]).all()),
              f"{len(fr):,} renewals' and {len(fn):,} new policies' first bills "
              f"({int((fr['payment_plan'] == 'Monthly EFT').sum()):,} renewals drafted on the renewal date)")
    # (so a renewal's premium is booked in the month it takes effect: the last December in the data books about what
    # the one before it did, not only the few renewals offered and taken within the month)
    last = int(V[:4]) if V[5:] == "12-31" else int(V[:4]) - 1
    dec = {y: rn.loc[rn["processed_date"].str.startswith(f"{y}-12"), "written_premium"].sum() for y in (last - 1, last)}
    if dec[last - 1] > 0:
        rep.check(f"renewal premium booked in December {last} is within 25% of December {last - 1}'s",
                  bool(0.75 <= dec[last] / dec[last - 1] <= 1.25),
                  f"${dec[last - 1]:,.0f} and ${dec[last]:,.0f}", statistical=True)

    # ---- 2. a renewal taken as offered (not revised, rated on the offer date) is written at the offered premium; one
    # written at another premium without a revision was changed by the customer at the renewal and rated that day; and
    # a renewal on another payment plan than the term before it (a change made at the renewal) is rated on the renewal date
    ren = offers[offers["outcome"] == "Renewed"]
    rid = ren["renewal_policy_term_id"].astype("int64")
    written = tt["written_premium"].reindex(rid).to_numpy()
    rated = s_(tt["rating_date"].reindex(rid))
    offered, eff = s_(ren["offer_date"]), s_(ren["renewal_effective_date"])
    unrevised = ren["revised_offer_date"].isna().to_numpy()
    differs = np.abs(written - ren["renewal_premium"].to_numpy()) > 0.011
    as_offered = unrevised & (rated == offered)
    switched = tt["payment_plan"].reindex(rid).to_numpy() != tt["payment_plan"].reindex(ren["expiring_policy_term_id"]).to_numpy()
    rep.check("a renewal taken as offered is written at the offered premium; one written at another premium without a "
              "revision, and any on another payment plan than the term before it, was changed by the customer at the "
              "renewal and is rated on the renewal date",
              not (as_offered & differs).any() and bool(((rated > offered) & (rated == eff))[unrevised & differs].all())
              and bool((rated == eff)[switched].all()),
              f"{int(as_offered.sum()):,} renewals taken as offered; {int((unrevised & ~as_offered).sum()):,} changed at the "
              f"renewal ({int((unrevised & differs).sum()):,} at another premium, {int(switched.sum()):,} on another plan)")

    # ---- 3. the occasional youthful operator surcharge on an offer is judged on the renewal date: an offer whose
    # snapshot (the expiring term's rows in force on the offer date, as known then) carries it, but whose policy listed no
    # rated driver on the offer date who is under 25 on the renewal date and has no car of their own, does not charge
    # it, so taken as offered it is written at the premium offered (the term written is rated on the renewal date)
    veh, clm, feat = t["insured_vehicle"], t["claim"], t["claim_feature"]
    cols = ["policy_term_id", "insured_vehicle_id", "driver_id", "coverage_start_date", "coverage_end_date", "rating_date",
            "occasional_youthful_operator"]
    r = ex[cols].merge(offers[["renewal_offer_id", "expiring_policy_term_id", "offer_date"]], left_on="policy_term_id",
                       right_on="expiring_policy_term_id")
    gk = r[["insured_vehicle_id", "coverage_end_date"]].merge(
        writeoff_known(veh, clm, feat), left_on=["insured_vehicle_id", "coverage_end_date"],
        right_on=["insured_vehicle_id", "removed_date"], how="left")["known"].to_numpy()
    r = r[known_in_force(r, r["offer_date"].to_numpy(), gk)]
    charged = r.loc[r["occasional_youthful_operator"] == "Y", "renewal_offer_id"].unique()
    own = r[["renewal_offer_id", "driver_id"]].drop_duplicates().assign(own=1)
    listed = drv.loc[drv["driver_status"] != "Excluded", ["driver_id", "policy_id", "date_of_birth", "added_date", "removed_date"]]
    d = offers.loc[offers["renewal_offer_id"].isin(charged), ["renewal_offer_id", "policy_id", "offer_date", "renewal_effective_date"]]
    d = d.merge(listed, on="policy_id")
    d = d[(d["added_date"] <= d["offer_date"]) & ~(d["removed_date"] <= d["offer_date"])]
    d = d[completed_age(d["renewal_effective_date"], d["date_of_birth"]) < 25].merge(own, on=["renewal_offer_id", "driver_id"], how="left")
    young = d.loc[d["own"].isna(), "renewal_offer_id"].unique()
    aged_out = ren["renewal_offer_id"].isin(charged).to_numpy() & ~ren["renewal_offer_id"].isin(young).to_numpy()
    n_out = int(offers["renewal_offer_id"].isin(charged).sum() - offers["renewal_offer_id"].isin(young).sum())
    rep.check("a renewal offer judges the occasional youthful operator surcharge on the renewal date: one whose expiring "
              "term charged it but with no driver without a car under 25 on the renewal date, taken as offered, is "
              "written at the premium offered",
              not (aged_out & as_offered & differs).any(),
              f"{n_out:,} offers charged for a young driver in the expiring term with none by the renewal date; "
              f"{int(aged_out.sum()):,} renewed, {int((aged_out & as_offered).sum()):,} as offered")

    # ---- 4. a household paying in full that pays late pays before a notice of cancellation would go: within
    # PAID_IN_FULL_LATEST_DAYS days by card, online bank payment or through its agency (a check is banked on the next
    # business day), and fewer each day late, none piled up on the last day
    pif = inv[(inv["invoice_type"] == "Paid in Full") & inv["paid_date"].notna()]
    how = rec[rec["receipt_type"] == "Payment"].drop_duplicates("invoice_id").set_index("invoice_id")["payment_method"]
    pif = pif.assign(method=how.reindex(pif["invoice_id"]).to_numpy(), late=(dt(pif["paid_date"]) - dt(pif["due_date"])).dt.days)
    late = pif[(pif["late"] > 0) & pif["method"].isin(["Credit Card", "Online Bank Payment", "Agency"])]
    days = late["late"].value_counts().reindex(range(1, PAID_IN_FULL_LATEST_DAYS + 1), fill_value=0).to_numpy()
    rep.check(f"a paid-in-full bill paid late by card, online bank payment or agency is paid within "
              f"{PAID_IN_FULL_LATEST_DAYS} days of its due date", bool((late["late"] <= PAID_IN_FULL_LATEST_DAYS).all()),
              f"{len(late):,} such bills paid late, {int((pif['late'] > 0).sum()):,} with checks")
    rep.check(f"late paid-in-full payments thin out day by day to the {PAID_IN_FULL_LATEST_DAYS}th day late (none piled "
              f"up on the last day)", bool((np.diff(days) < 0).all()),
              "by days late: " + ", ".join(f"{k + 1}: {int(n):,}" for k, n in enumerate(days)), statistical=True)

    # ---- 5. every cancellation for non-payment in the ledger, reinstated or not, follows a written notice of
    # cancellation mailed on or after the missed instalment's due date (the instalment due three to four weeks before)
    # and at least NONPAY_NOTICE_DAYS before the cancellation. Contacts start with the extract, so a cancellation whose
    # missed instalment fell due before then is skipped
    can = ledger.loc[(ledger["transaction_type"] == "Cancellation") & (ledger["change_reason"] == "Non-Payment"),
                     ["policy_term_id", "policy_id", "effective_date"]].drop_duplicates()
    m = can.merge(inv.loc[inv["invoice_type"] == "Installment", ["policy_term_id", "due_date"]], on="policy_term_id")
    m = m[(dt(m["effective_date"]) - dt(m["due_date"])).dt.days.between(21, 28)]
    found = len(m.drop_duplicates(["policy_term_id", "effective_date"]))
    m = m[m["due_date"] >= contact["contact_date"].min()]
    letters = contact.loc[(contact["purpose"] == "Notice of Cancellation") & (contact["contact_method"] == "Written Letter"),
                          ["policy_id", "contact_date"]]
    x = m.merge(letters, on="policy_id", how="left")
    x = x[(x["contact_date"] >= x["due_date"]) & (x["contact_date"] <= x["effective_date"])]
    lead = (dt(x["effective_date"]) - dt(x["contact_date"])).dt.days.groupby([x["policy_term_id"], x["effective_date"]]).max()
    lead = lead.reindex(pd.MultiIndex.from_frame(m[["policy_term_id", "effective_date"]]).unique())
    rep.check(f"every cancellation for non-payment, standing or reversed by a reinstatement, follows an unpaid instalment "
              f"and a written notice of cancellation mailed after it fell due and at least {NONPAY_NOTICE_DAYS} days before "
              f"the cancellation (215 ILCS 5/143.15)",
              found == len(can) and bool((lead >= NONPAY_NOTICE_DAYS).all()),
              f"{len(can):,} cancellations ({int(ledger['transaction_type'].eq('Reinstatement').sum()):,} reinstated), "
              f"{len(lead):,} with the instalment due in the extract; shortest notice {int(lead.min()) if lead.notna().any() else 0} days, "
              f"{int(lead.isna().sum())} without one")


# ---- the ledger findings of the audit of v1.1.18. These restate autoins/ledger.py: the claims department's annual
# wages by job title, the benefits load and each year's pay level; the parent and the capital rule.
CLAIMS_STAFF_COST = {"Claims Adjuster": 61_700, "Senior Claims Adjuster": 79_540, "SIU Investigator": 79_540,
                     "Claims Supervisor": 110_700, "Claims Manager": 146_600}
CLAIMS_STAFF_LOAD = 1.30
CLAIMS_WAGE_LEVEL = {2022: 0.96, 2023: 1.00, 2024: 1.04, 2025: 1.08, 2026: 1.12}
PARENT_COMPANY = "LFM"
CAPITAL_THRESHOLD, CAPITAL_TARGET, CAPITAL_UNIT, CAPITAL_PAY_DAY = 3.0, 2.5, 100_000, 10


def integrity_audit_v1118_ledger(rep, t: dict, valuation) -> None:
    """Checks added for the ledger findings of the audit of v1.1.18: the claims department's salaries and benefits are
    adjusting expenses, booked month by month from `employee` and shared between the companies by the claim features
    each had open; Lakefront Mutual pays capital into the companies it owns when a quarter end finds one writing more
    than three dollars of net premium per dollar of surplus, out of surplus it can spare, and carries them at their
    surplus; and the bulk reserve's experience rolls a month at a time, so it does not step each January. Each is
    recomputed from the published tables and the ledger's own balances at the date it was decided."""
    gl, uw, emp = t["gl_journal"], t["underwriting_company"], t["employee"]
    V = pd.Timestamp(valuation)
    opening, closing = gl["journal_type"] == "Opening balances", gl["journal_type"] == "Year-end closing"
    start = pd.Timestamp(gl.loc[opening, "posting_date"].iloc[0]) + pd.Timedelta(days=1)
    periods = sorted(gl.loc[~opening, "accounting_period"].unique())
    companies = sorted(uw["company_id"])
    signed = gl["debit"] - gl["credit"]
    near = lambda a, b, tol=0.0151: bool((np.abs(np.asarray(a, dtype=float) - np.asarray(b, dtype=float)) <= tol).all())

    def moved(account, journal=None, rows=None) -> pd.DataFrame:
        """Net debits to the account by period and company: every entry but the closing ones, or one journal's."""
        on = ~closing & (gl["account_number"] == account) & ((gl["journal_type"] == journal) if journal else True)
        on &= rows if rows is not None else True
        return signed[on].groupby([gl.loc[on, "accounting_period"], gl.loc[on, "company_id"]]).sum().unstack() \
            .reindex(index=periods, columns=companies).fillna(0.0)

    def allocate(total: int, weights) -> np.ndarray:
        """total cents in proportion to the weights, to the cent: rounded down, the cents left to the largest remainders."""
        w = np.maximum(np.asarray(weights, dtype=float), 0.0)
        if total == 0 or w.sum() <= 0:
            return np.zeros(len(w), dtype=np.int64)
        exact = total * w / w.sum()
        out = np.floor(exact).astype(np.int64)
        out[np.argsort(-(exact - out), kind="stable")[:int(total - out.sum())]] += 1
        return out

    # ---- 1. the claims department: each month's salaries and benefits, for the days each person was employed, shared
    # between the companies by the claim features open at some time in the month, paid in the month
    first = [max(pd.Timestamp(p + "-01"), start) for p in periods]
    last = [min(pd.Timestamp(p + "-01") + pd.offsets.MonthEnd(0), V) for p in periods]
    month_days = [(pd.Timestamp(p + "-01") + pd.offsets.MonthEnd(0)).day for p in periods]
    hired = pd.to_datetime(emp["hire_date"])
    left = (pd.to_datetime(emp["termination_date"]) - pd.Timedelta(days=1)).fillna(pd.Timestamp("2200-01-01"))
    annual = emp["job_title"].map(CLAIMS_STAFF_COST).fillna(CLAIMS_STAFF_COST["Claims Adjuster"]).to_numpy(dtype=float)
    years = sorted(CLAIMS_WAGE_LEVEL)
    level = lambda y: CLAIMS_WAGE_LEVEL[min(max(y, years[0]), years[-1])]
    hist = t["claim_status_history"].assign(d=lambda h: pd.to_datetime(h["status_date"])) \
        .sort_values(["claim_feature_id", "d", "status_id"], kind="stable").reset_index(drop=True)
    until = hist["d"].shift(-1).where(hist["claim_feature_id"].shift(-1) == hist["claim_feature_id"], pd.Timestamp("2200-01-01"))
    of_term = t["policy_term"].set_index("policy_term_id")["company_id"]
    of_claim = of_term.reindex(t["claim"].set_index("claim_id")["policy_term_id"]).set_axis(t["claim"]["claim_id"].to_numpy())
    spells = hist.assign(until=until, company_id=of_claim.reindex(hist["claim_id"]).to_numpy())
    spells = spells[spells["status"].isin(["Open", "Reopened"]) & spells["company_id"].notna()]
    want, workload = pd.DataFrame(0.0, index=periods, columns=companies), {}
    for p, a, b, n in zip(periods, first, last, month_days):
        days = ((left.clip(upper=b) - hired.clip(lower=a)).dt.days + 1).clip(lower=0).to_numpy()
        cost = int(round((annual * days).sum() * CLAIMS_STAFF_LOAD * level(a.year) / 12 / n * 100))
        on = spells[(spells["d"] <= b) & (spells["until"] >= a)].drop_duplicates("claim_feature_id")
        count = on.groupby("company_id").size().reindex(companies).fillna(0).to_numpy()
        workload[p] = count
        want.loc[p] = allocate(cost, count if count.sum() > 0 else np.ones(len(companies))) / 100
    staff, paid = moved(5120, "Claims staff expenses"), -moved(1000, "Claims staff expenses")
    rep.check("the claims department's salaries and benefits are an adjusting expense each month: every employee's wage "
              "for their job title with benefits, for the days employed, shared between the companies by the claim "
              "features each had open in the month, and paid in the month",
              near(staff, want) and near(paid, staff) and near(moved(5120), staff),
              f"${want.to_numpy().sum():,.0f} in all; {len(emp):,} people; features open in {periods[-1]}: "
              + ", ".join(f"company {c} {int(n):,}" for c, n in zip(companies, workload[periods[-1]])))
    # calendar-year adjustment expenses: the claim files' (defense and cost containment, adjusting and other, the change
    # in the case reserves for them) and the claims department's
    act = gl[~opening & ~closing]
    year_net = (act["debit"] - act["credit"]).groupby([act["accounting_period"].str[:4], act["account_number"]]).sum().unstack(fill_value=0.0)
    for y, r in year_net.iterrows():
        if pd.Timestamp(f"{y}-12-31") > V or pd.Timestamp(f"{y}-01-01") < start:
            continue
        earned = -(r.get(4000, 0.0) + r.get(4010, 0.0))
        lae = sum(r.get(a, 0.0) for a in (5100, 5110, 5120, 5210))
        rep.band(f"calendar year {y}: adjustment expenses as a share of earned premium (claims staff "
                 f"{r.get(5120, 0.0) / max(earned, 1):.1%})", lae / max(earned, 1), (0.09, 0.16), "{:.1%}", key=f"lae_ratio_{y}")

    # ---- 2. capital: the balances at each quarter end, the contributions they call for and the entries that pay them
    codes = uw.set_index("company_id")["company_code"]
    parent = int(codes.index[codes == PARENT_COMPANY][0]) if (codes == PARENT_COMPANY).any() else None
    kind = t["gl_account"].set_index("account_number")["account_type"]
    in_period = gl["accounting_period"].where(~opening, periods[0])          # (the opening entry counts from the start)

    def balance(rows, sign: int = 1) -> pd.DataFrame:
        """Each period end's balance of the rows (debit positive, or credit with sign -1), by company."""
        on = rows & ~closing
        return (sign * signed[on]).groupby([in_period[on], gl.loc[on, "company_id"]]).sum().unstack() \
            .reindex(index=periods, columns=companies).fillna(0.0).cumsum()

    surplus = balance(gl["account_number"].isin(kind.index[kind.isin(["Equity", "Revenue", "Expense"])]), -1)
    cash = balance(gl["account_number"] == 1000)
    net_written = -(moved(4000) + moved(4020))
    count = pd.Series(np.arange(1, len(periods) + 1), index=periods)
    twelve = net_written.rolling(12, min_periods=1).sum().mul(12 / count.clip(upper=12), axis=0)
    expected = pd.DataFrame(0.0, index=periods, columns=companies)
    decided, ratios, helds = [], [], []
    unit = CAPITAL_UNIT
    for i, q in enumerate(periods):
        quarter_end = pd.Timestamp(q + "-01") + pd.offsets.MonthEnd(0)
        if parent is None or int(q[5:]) % 3 or quarter_end > V:
            continue
        nxt = quarter_end + pd.Timedelta(days=CAPITAL_PAY_DAY)
        days = pd.date_range(nxt, periods=10)
        pay = days[business_day(days)][0]
        if pay > V:
            continue
        nw, s = twelve.loc[q], surplus.loc[q]
        gap = np.maximum(nw, 0) / CAPITAL_TARGET - s
        need = np.where(((s <= 0) | (nw > CAPITAL_THRESHOLD * s)) & (gap > 0), np.ceil(gap / unit - 1e-9) * unit, 0.0)
        need = pd.Series(need, index=companies).where(lambda x: x.index != parent, 0.0)
        can = max(np.floor(min(s[parent] - max(nw[parent], 0) / CAPITAL_TARGET, cash.loc[q, parent]) / unit) * unit, 0.0)
        given = need if need.sum() <= can else np.floor(need * (can / need.sum()) / unit) * unit
        paid_in = pay.strftime("%Y-%m")
        expected.loc[paid_in] += given
        expected.loc[paid_in, parent] -= given.sum()
        decided += [(q, c, v) for c, v in given.items() if v]
        ratios.append((q, (nw / (s + given)).where(s + given > 0, np.inf)))
        helds.append((q, s + given))
    cc = gl["journal_type"] == "Capital contribution"
    av = gl["journal_type"] == "Change in carrying value of affiliates"
    rep.check("Lakefront Mutual pays capital into a company it owns when a quarter end finds it writing more than 3.0 "
              "times its surplus in net premium (the latest twelve months'): what brings it back to 2.5 times, rounded up "
              "to $100,000, out of the surplus the parent can spare at 2.5 times its own premium and the cash it holds, "
              "paid on the tenth of the next month or the next business day; cash to the company's paid-in surplus, the "
              "parent's cash into its investment in affiliates",
              near(moved(1000, "Capital contribution"), expected, 0.01) and near(-moved(3010, "Capital contribution"), expected.clip(lower=0), 0.01)
              and near(moved(1400, "Capital contribution"), (-expected).clip(lower=0), 0.01)
              and set(gl.loc[cc, "account_number"]) <= {1000, 1400, 3010}
              and near(moved(3010, rows=~cc), 0.0, 0.0) and near(moved(1400, rows=~cc & ~av), 0.0, 0.0),
              f"{len(decided)} contributions, ${sum(v for _, _, v in decided):,.0f}"
              + (": " + ", ".join(f"{q} company {c} ${v / 1e6:,.1f}m" for q, c, v in decided[:12]) if decided else "")
              + (" ..." if len(decided) > 12 else ""))
    # the parent carries the companies it owns at their surplus (never below zero), month end by month end: the change
    # beyond the capital it paid in is an unrealized gain or loss, straight to its surplus
    if parent is not None:
        owned = [c for c in companies if c != parent]
        carried = balance(gl["account_number"] == 1400)[parent]
        worth = surplus[owned].clip(lower=0).sum(axis=1)
        rep.check("Lakefront Mutual carries the companies it owns at their surplus at every month end (statutory equity, never "
                  "below zero); the change other than capital paid in is an unrealized gain or loss in its surplus",
                  near(carried, worth, 0.02) and set(gl.loc[av, "account_number"]) <= {1400, 3020}
                  and set(gl.loc[av | (cc & (gl["account_number"] == 1400)), "company_id"]) <= {parent}
                  and near(-moved(3020), moved(1400, "Change in carrying value of affiliates"), 0.0),
                  f"${worth.iloc[-1]:,.0f} at the valuation date; unrealized ${-moved(3020)[parent].sum():+,.0f} in all")
        after = pd.DataFrame([r for _, r in ratios], index=[q for q, _ in ratios], columns=companies)
        held = pd.DataFrame([r for _, r in helds], index=[q for q, _ in helds], columns=companies)
        rep.check("after the contributions each quarter end calls for, every company writes at most 3.0 times its surplus "
                  "in net premium and has surplus",
                  bool((after <= CAPITAL_THRESHOLD + 1e-9).all().all() and (held > 0).all().all()),
                  "highest " + ", ".join(f"company {c} {after[c].max():.2f}x" for c in companies)
                  + "; least surplus " + ", ".join(f"${held[c].min() / 1e6:,.2f}m" for c in companies), statistical=True)

    # ---- 3. the bulk reserve's experience rolls a month at a time: no January moves it more than the year's other months
    est = t["ibnr_estimate"]
    bulk = est.groupby("accounting_period")["ibnr_estimate"].sum().reindex(periods).fillna(0.0)
    change = bulk.diff()
    steps = []
    for p in periods[12:]:
        if p.endswith("-01"):
            before = change.loc[periods[periods.index(p) - 11]:periods[periods.index(p) - 1]]
            steps.append((p, change[p], before.abs().max()))
    rep.check("the bulk reserve does not step each January: the a priori loss ratio's experience rolls a month at a time, so "
              "each January's change is no larger than the largest of the eleven months before it",
              all(abs(c) <= m for _, c, m in steps),
              "; ".join(f"{p} {c:+,.0f} (largest before {m:,.0f})" for p, c, m in steps), statistical=True)


# The claim offices (autoins/payments.py routing): catastrophes, injury, total loss and theft, glass and roadside, Chicago,
# the suburbs; and how a claim moves between them
CATASTROPHE_OFFICE, INJURY_OFFICE, TOTAL_LOSS_OFFICE, EXPRESS_OFFICE, CITY_OFFICE, SUBURBAN_OFFICE = 6, 3, 5, 4, 1, 2
ROADSIDE_DISPATCH_DAYS = 1     # ASSUMED (payments.py): a call the company dispatched was notified the day of the call or the next


def claim_routing(t: dict, valuation) -> dict:
    """Which office the routing rule names for each claim, worked out from the published tables: on its report day, the
    transfers after it and on its last day (its close, or the valuation date). By the first rule that applies on a day:
    a catastrophe (6); a bodily injury or uninsured motorist feature open (3); a vehicle theft, or a car found a total
    loss (the day the company valued it, claim_feature.total_loss_date, or its gap cover opened, which is no sooner) (5); glass or roadside assistance (4); a car garaged in the City of Chicago (1); the
    rest (2). Something that happens after the report day moves the file on that day, or the next business day.
    Returns dict(first, final: Series by claim_id; moves: frame of claim_id, day, office)."""
    clm, feat = t["claim"], t["claim_feature"]
    V = str(pd.Timestamp(valuation).date())
    never = "9999-12-31"
    c = clm.set_index("claim_id")
    report = c["report_date"]
    injury = feat[feat["coverage_code"].isin(["BI", "UM"])].groupby("claim_id")["open_date"].min().reindex(c.index).fillna(never)
    tl = feat[(feat["total_loss"] == "Y") & feat["total_loss_date"].notna()]
    found = tl["total_loss_date"].astype(str).to_numpy()
    gap = feat[feat["coverage_code"] == "GAP"]
    wreck = pd.concat([pd.Series(found, index=tl["claim_id"].to_numpy()),
                       pd.Series(gap["open_date"].to_numpy(), index=gap["claim_id"].to_numpy())])
    wreck = wreck.groupby(level=0).min().reindex(c.index).fillna(never)
    wreck = wreck.where(c["cause_of_loss"] != "THEFT_TOTAL", report)

    def known(day: pd.Series) -> pd.Series:           # (what happens after the report day moves the file on a business day)
        later = (day > report) & (day < never)
        out = day.copy()
        out[later] = on_or_after_business_day(day[later])
        return out

    injury, wreck = known(injury).astype(str), known(wreck).astype(str)
    region = t["location"].set_index("location_id")["region"]
    city = (region.reindex(t["exposure"].set_index("exposure_id")["location_id"].reindex(c["exposure_id"])).to_numpy()
            == "City of Chicago")
    cat, express = c["catastrophe_id"].notna().to_numpy(), c["cause_of_loss"].isin(["GLASS", "ROADSIDE"]).to_numpy()

    def office_on(day) -> np.ndarray:
        day = np.asarray(day).astype(str)
        return np.select([cat, injury.to_numpy().astype(str) <= day, wreck.to_numpy().astype(str) <= day, express, city],
                         [CATASTROPHE_OFFICE, INJURY_OFFICE, TOTAL_LOSS_OFFICE, EXPRESS_OFFICE, CITY_OFFICE], SUBURBAN_OFFICE)

    last = c["close_date"].fillna(V).to_numpy().astype(str)
    rd = report.to_numpy().astype(str)
    first = office_on(rd)
    moves, now = [], first.copy()
    for d in np.sort(np.column_stack([injury.to_numpy().astype(str), wreck.to_numpy().astype(str)]), axis=1).T:
        due = (d > rd) & (d <= last)
        then = np.where(due, office_on(np.where(due, d, rd)), now)
        moved = due & (then != now)
        moves.append(pd.DataFrame({"claim_id": c.index.to_numpy()[moved], "day": d[moved], "office": then[moved]}))
        now = then
    return dict(first=pd.Series(first, index=c.index), final=pd.Series(office_on(last), index=c.index),
                moves=pd.concat(moves, ignore_index=True), injury=injury)


def integrity_audit_v1118_claims(rep, t: dict, valuation) -> None:
    """Checks added for the claims-operations findings of the audit of v1.1.18: a claim is routed on what is known on its
    report day and transferred when an injury feature opens or its car is found a total loss, so no one in the
    Casualty and Injury Unit holds it before its first injury feature (C2); a feature's loss payments of one day, the
    legs of a total loss's settlement to the lender and the owner, are approved together within the approver's
    authority (C4); a roadside call first reported more than a day after it was made is reimbursed to the insured,
    never paid to a towing company (C6)."""
    clm, feat, pay, asg, emp, vend = (t[n] for n in ("claim", "claim_feature", "claim_payment", "claim_assignment",
                                                     "employee", "vendor"))
    e = emp.set_index("employee_id")
    never = "9999-12-31"

    # ---- C2. routed on the report day; transferred on the day an injury feature opens or the car is found a total loss
    r = claim_routing(t, valuation)
    a = asg.sort_values(["claim_id", "assigned_date", "assignment_id"], kind="stable").reset_index(drop=True)
    office = e["claim_office_id"].reindex(a["employee_id"]).to_numpy(dtype=float)       # (blank: the claims manager)
    moved = (a["reason"] == "Transferred").to_numpy()
    leg = pd.Series(moved.astype(int)).groupby(a["claim_id"].to_numpy()).cumsum().to_numpy()
    first_leg = pd.DataFrame({"claim_id": a["claim_id"], "office": office})[(leg == 0) & ~np.isnan(office)] \
        .groupby("claim_id")["office"].first()
    routed = r["first"].reindex(first_leg.index).to_numpy() == first_leg.to_numpy()
    final = clm.set_index("claim_id")["claim_office_id"]
    rep.check("a claim goes on its report day to the office the routing rule names on what is known that day (a "
              "catastrophe, an injury feature already open, a theft or a car already found a total loss, glass or "
              "roadside, a car garaged in Chicago, the rest), and is with the office the rule names on its close or the "
              "valuation date",
              bool(routed.all() and (final.reindex(r["final"].index).to_numpy() == r["final"].to_numpy()).all()),
              f"{len(first_leg):,} claims; on the report day {r['first'].value_counts().sort_index().to_dict()}, at the "
              f"end {final.value_counts().sort_index().to_dict()}")
    got = a.loc[moved, ["claim_id", "assigned_date"]].assign(office=office[moved]).rename(columns={"assigned_date": "day"})
    want = r["moves"]
    both = want.merge(got, on=["claim_id", "day"], how="outer", suffixes=("", "_got"), indicator=True)
    to = both["office_got"].to_numpy()
    rep.check("a claim's file is transferred exactly when the rule then names another office: on the day an injury "
              "feature opens on a claim handled elsewhere (to the Casualty and Injury Unit), or the day its car is found "
              "a total loss (to the Total Loss and Theft Unit), or the next business day, to a desk of that office",
              bool((both["_merge"] == "both").all() and (np.isnan(to) | (to == both["office"].to_numpy())).all()),
              f"{len(got):,} transfers on {got['claim_id'].nunique():,} claims: "
              f"{pd.Series(want['office']).value_counts().sort_index().to_dict()} by office; "
              f"{int((both['_merge'] == 'right_only').sum())} unexplained, {int((both['_merge'] == 'left_only').sum())} missing")
    injury = r["injury"]                     # the day an injury feature opened (moved to a business day), or never
    opened = feat[feat["coverage_code"].isin(["BI", "UM"])].groupby("claim_id")["open_date"].min()
    unit = a[office == INJURY_OFFICE]
    early = unit[unit["assigned_date"].to_numpy() < opened.reindex(unit["claim_id"]).fillna(never).to_numpy()]
    # as of each year end: crash claims reported by then with no injury feature yet, and how many of those the Casualty
    # and Injury Unit then held (none: the handler's office says nothing of an injury feature still to come)
    crash = clm[clm["cause_of_loss"].isin(["AF_MV", "AF_SV", "NAF"])].set_index("claim_id")
    asof, year = [], pd.Timestamp(valuation).year
    for y in range(year - 4, year):
        d = f"{y}-12-31"
        on = crash[(crash["report_date"] <= d) & (opened.reindex(crash.index).fillna(never).to_numpy() > d)]
        held = a[a["claim_id"].isin(on.index) & (a["assigned_date"] <= d)].groupby("claim_id").tail(1)
        in_unit = int((e["claim_office_id"].reindex(held["employee_id"]).to_numpy() == INJURY_OFFICE).sum())
        later = int((opened.reindex(on.index).fillna(never) < never).sum())
        asof.append(f"{d}: {len(on):,} ({later} later get one), {in_unit} held by the unit")
    rep.check("no one in the Casualty and Injury Unit holds a claim before its first bodily injury or uninsured motorist "
              "feature opened (so on any day, the unit holds only claims with an injury feature already open)",
              bool(early.empty and (injury.reindex(unit["claim_id"]).to_numpy() <= unit["assigned_date"].to_numpy()).all()),
              f"{unit['claim_id'].nunique():,} claims held by the unit; crash claims with no injury feature yet as of "
              + "; ".join(asof))

    # ---- C4. a feature's loss payments of one day (the legs of a settlement) are one approval, within authority
    loss = pay[(pay["payment_type"] == "Loss") & (pay["transaction_type"] != "Void")]
    day = loss.groupby(["claim_feature_id", "payment_date"]).agg(total=("amount", "sum"), legs=("amount", "size"),
                                                                approvers=("approved_by_employee_id", "nunique"),
                                                                approver=("approved_by_employee_id", "first"))
    day["authority"] = e["payment_authority"].reindex(day["approver"]).to_numpy()
    split = day[day["legs"] > 1]
    rep.check("a feature's loss payments of one day (a settlement paid to the lender and the owner) are approved by one "
              "person, whose payment authority covers their total",
              bool((day["approvers"] == 1).all() and (day["total"] <= day["authority"] + 0.005).all()),
              f"{len(split):,} feature-days paid in more than one check, the largest ${split['total'].max() if len(split) else 0:,.2f}; "
              f"{int((split['authority'] > 25_000).sum()):,} of them approved above an adjuster")

    # ---- C6. a roadside call reported after its dispatch window was the insured's own tow, reimbursed to them. The window
    # is counted in business days: a notice made the day of the call or the next, on file as claims' intake takes it
    road = clm[clm["cause_of_loss"] == "ROADSIDE"]
    called = pd.to_datetime(road["loss_date"])
    lag = (pd.to_datetime(road["report_date"]) - called).dt.days
    window = np.full(len(road), "", dtype=object)
    for k in range(ROADSIDE_DISPATCH_DAYS + 1):
        by = notice_on_file_by((called + pd.Timedelta(days=k)).dt.strftime("%Y-%m-%d").to_numpy())
        window = np.where(by > window, by, window)
    late = road.loc[road["report_date"].astype(str).to_numpy() > window, "claim_id"]
    rp = pay[pay["claim_id"].isin(road["claim_id"]) & (pay["payment_type"] == "Loss")]
    kind = vend.set_index("vendor_id")["vendor_type"].reindex(rp["vendor_id"]).to_numpy()
    towed = rp[(kind == "Towing Company")]
    paid = road[road["claim_id"].isin(rp["claim_id"])]
    to_tow = paid["claim_id"].isin(towed["claim_id"])
    by_weekday = to_tow.groupby(pd.to_datetime(paid["loss_date"]).dt.dayofweek).mean()
    rep.check("a roadside call first reported after its dispatch window (the day after the call, or the second business "
              "day after the call when it or the next day falls on a weekend or a holiday) was not dispatched by the "
              "company: it is reimbursed to the insured, never paid to a towing company",
              bool(not towed["claim_id"].isin(late).any()),
              f"{len(late):,} of {len(road):,} calls reported later, longest {int(lag.max()) if len(lag) else 0} days; "
              f"{to_tow.mean() if len(paid) else 0:.0%} of paid calls paid to the tow operator, "
              f"{by_weekday.min() if len(paid) else 0:.0%} to {by_weekday.max() if len(paid) else 0:.0%} by the call's weekday")


# A transfer between insurers of one group is not a non-renewal, but the named insured must be sent notice of it at
# least this many days before the renewal date (215 ILCS 5/143.11b; Illinois Department of Insurance, Review
# Requirements Checklist - Private Passenger Auto, rev. 08/22/2025)
TRANSFER_NOTICE_DAYS = 60
TRANSFER_REVIEW_DAYS = (65, 79)     # the pre-renewal review, and its notice, this many days ahead (config.TRANSFER_REVIEW_LEAD_DAYS)


def transfer_notices(term: pd.DataFrame, contact: pd.DataFrame) -> pd.DataFrame:
    """Each renewal written in another of the group's companies than the term it renews (renewal_policy_term_id,
    expiring_policy_term_id, policy_id, company_id, was: the expiring term's company, renewal_effective_date,
    expiring_effective_date), with the notice of transfer sent for it: the policy's latest `Notice of Transfer` dated
    in the expiring term before the renewal date, whose date is the pre-renewal review's (review_date, notice_method;
    blank when the extract has none) and the number of such notices (notices)."""
    tt = term.sort_values(["policy_id", "term_number"], kind="stable")
    prev = tt.groupby("policy_id")[["policy_term_id", "company_id", "effective_date"]].shift()
    ren = tt[prev["policy_term_id"].notna()].assign(
        expiring_policy_term_id=prev["policy_term_id"].dropna().astype("int64"), was=prev["company_id"].dropna().astype("int64"),
        expiring_effective_date=prev["effective_date"])
    moved = ren[ren["company_id"] != ren["was"]].rename(
        columns={"policy_term_id": "renewal_policy_term_id", "effective_date": "renewal_effective_date"})
    moved = moved[["renewal_policy_term_id", "expiring_policy_term_id", "policy_id", "company_id", "was",
                   "renewal_effective_date", "expiring_effective_date"]].reset_index(drop=True)
    n = contact.loc[contact["purpose"] == "Notice of Transfer", ["policy_id", "contact_date", "contact_method"]]
    m = moved[["renewal_policy_term_id", "policy_id", "renewal_effective_date", "expiring_effective_date"]].merge(n, on="policy_id")
    m = m[(m["contact_date"] >= m["expiring_effective_date"]) & (m["contact_date"] < m["renewal_effective_date"])]
    last = m.sort_values("contact_date", kind="stable").groupby("renewal_policy_term_id").tail(1).set_index("renewal_policy_term_id")
    key = moved["renewal_policy_term_id"]
    return moved.assign(review_date=last["contact_date"].reindex(key).to_numpy(),
                        notice_method=last["contact_method"].reindex(key).to_numpy(),
                        notices=m.groupby("renewal_policy_term_id").size().reindex(key).fillna(0).astype(int).to_numpy())


def integrity_audit_v1118_transfers(rep, t: dict, valuation) -> None:
    """Moves between the group's companies at a renewal, under Illinois law: a transfer between insurers of one group is
    not a non-renewal, but the named insured must be told of it at least 60 days before the renewal date (215 ILCS
    5/143.11b). The company's pre-renewal review (the score ordered again and the company reviewed) runs 65 to 79 days
    ahead, before the renewal offer, and a policy it moves gets a `Notice of Transfer` that day; the offer then rates the
    renewal in its new company. A renewal written in another company has its notice at least 60 days ahead, by letter,
    before its offer and by the valuation date (only one whose review fell before the contacts begin, in 2021, has none
    in the extract); every notice is for a renewal of the term the policy had in force that day as the company knew it,
    on a business day 65 to 79 days before the term ends, never while the policy stood canceled for non-payment, and the
    renewal, if it was written, is in another company: a notice stands whatever then became of the renewal. (That the
    move rests on what was known on the review date is checked in integrity_audit_v1115, check 5.)"""
    dt = pd.to_datetime
    term, contact, offers, ledger = t["policy_term"], t["customer_contact"], t["renewal_offer"], t["premium_transaction"]
    V = str(pd.Timestamp(valuation).date())
    notice = contact[contact["purpose"] == "Notice of Transfer"]
    first = str(contact["contact_date"].min()) if len(contact) else V        # (contacts begin on the extract's start)

    # ---- 1. every renewal written in another company: its notice at least 60 days ahead, by letter, before the offer
    moved = transfer_notices(term, contact)
    renewals = int(term.groupby("policy_id").cumcount().gt(0).sum())
    has = moved["review_date"].notna()
    lead = (dt(moved["renewal_effective_date"]) - dt(moved["review_date"])).dt.days
    offer_day = moved["renewal_policy_term_id"].map(
        offers.dropna(subset=["renewal_policy_term_id"]).astype({"renewal_policy_term_id": "int64"})
        .set_index("renewal_policy_term_id")["offer_date"])
    early = dt(moved["renewal_effective_date"]) < dt(first) + pd.Timedelta(days=TRANSFER_REVIEW_DAYS[1])
    rep.check("every renewal written in another of the group's companies than the term it renews has a notice of transfer "
              f"for it, by letter, at least {TRANSFER_NOTICE_DAYS} days before the renewal date (215 ILCS 5/143.11b), before "
              "the renewal offer and by the valuation date; only one whose pre-renewal review fell before the contacts "
              "begin (in 2021) has none in the extract",
              bool((lead[has] >= TRANSFER_NOTICE_DAYS).all()) and bool((moved.loc[has, "notice_method"] == "Written Letter").all())
              and bool((moved.loc[has, "review_date"] <= V).all()) and bool((moved.loc[has, "review_date"] < offer_day[has]).all())
              and bool(early[~has].all()),
              f"{len(moved):,} of {renewals:,} renewals ({len(moved) / max(renewals, 1):.1%}) in another company: "
              f"{int(has.sum()):,} with a notice, {int(lead[has].min()) if has.any() else 0} to "
              f"{int(lead[has].max()) if has.any() else 0} days ahead (median {lead[has].median() if has.any() else 0:.0f}); "
              f"{int((~has).sum()):,} reviewed before the contacts begin")

    # ---- 2. every notice: for the policy's term in force that day, 65 to 79 days before its end, on a business day, once
    nt = notice[["contact_id", "policy_id", "contact_date", "contact_method"]].merge(
        term[["policy_term_id", "policy_id", "effective_date", "expiration_date", "company_id", "cancel_date"]], on="policy_id")
    nt = nt[(nt["contact_date"] >= nt["effective_date"]) & (nt["contact_date"] < nt["expiration_date"])]
    ahead = (dt(nt["expiration_date"]) - dt(nt["contact_date"])).dt.days
    # the renewal that followed, if it was written: in another company
    nxt = term[["policy_id", "effective_date", "company_id"]].rename(columns={"effective_date": "expiration_date",
                                                                              "company_id": "renewed_in"})
    nt = nt.merge(nxt, on=["policy_id", "expiration_date"], how="left")
    stayed = nt["renewed_in"].notna() & (nt["renewed_in"] == nt["company_id"])
    # a policy the company knew to be canceled is not reviewed: a notice on or after the term's cancellation date only
    # where the cancellation was booked after it (backdated to the day after a last car was written off, the claim
    # reported later), and none while the policy stood canceled for non-payment, before a reinstatement
    booked = standing_cancellations(ledger).groupby("policy_term_id")["processed_date"].min()
    cx = nt["cancel_date"].notna() & (nt["cancel_date"] <= nt["contact_date"])
    known_cancelled = cx & ~(nt["policy_term_id"].map(booked).fillna("") > nt["contact_date"])
    back = ledger[ledger["transaction_type"] == "Reinstatement"][["policy_term_id", "effective_date", "processed_date"]]
    lapse = nt[["contact_id", "policy_term_id", "contact_date"]].merge(back, on="policy_term_id")
    lapsed = lapse[(lapse["contact_date"] >= lapse["effective_date"]) & (lapse["contact_date"] < lapse["processed_date"])]
    o = offers.set_index("expiring_policy_term_id")["outcome"]
    fate = nt["policy_term_id"].map(o).fillna("no offer by the valuation date").value_counts()
    rep.check("every notice of transfer is for the renewal of the policy's term in force that day as the company knew it, "
              f"sent on a business day {TRANSFER_REVIEW_DAYS[0]} to {TRANSFER_REVIEW_DAYS[1]} days before the term ends, by "
              "the valuation date, once per renewal and never while the policy stood canceled; the renewal, if written, is "
              "in another company, and the notice stands whatever became of it",
              len(nt) == len(notice) and bool(ahead.between(*TRANSFER_REVIEW_DAYS).all())
              and bool(business_day(nt["contact_date"]).all()) and bool((notice["contact_date"] <= V).all())
              and not nt["policy_term_id"].duplicated().any() and not stayed.any() and not known_cancelled.any()
              and len(lapsed) == 0,
              f"{len(notice):,} notices ({int(nt['renewed_in'].notna().sum()):,} renewals written in another company); "
              + ", ".join(f"{k} {v:,}" for k, v in fate.items()) + f"; {int(stayed.sum()):,} renewed in the same company, "
              f"{int(known_cancelled.sum()):,} after a cancellation on the books, {len(lapsed):,} while canceled for non-payment")


def _car_year_shares(ex: pd.DataFrame, model_year: np.ndarray, years: list, valuation, leased_until=None) -> dict:
    """For each calendar year, the car-years in force that year (each risk row's days in it, to the valuation date)
    and, by them, the cars' mean age (the year less the model year, as the City of Chicago's crash data counts it),
    the share ten or more years old, the shares of the two latest full model years (a year and two years old), and,
    with `leased_until` (per row: the last day the car was on a lease, NaT if never), the share on a lease."""
    s_ = pd.to_datetime(ex["coverage_start_date"])
    e_ = pd.to_datetime(ex["coverage_end_date"]).fillna(pd.Timestamp(valuation) + pd.Timedelta(days=1))
    e_ = e_.clip(upper=pd.Timestamp(valuation) + pd.Timedelta(days=1))
    out = {}
    for y in years:
        a, b = pd.Timestamp(f"{y}-01-01"), pd.Timestamp(f"{y + 1}-01-01")
        lo, hi = np.maximum(s_, a), np.minimum(e_, b)
        w = (hi - lo).dt.days.clip(lower=0).to_numpy(dtype=float)
        if w.sum() <= 0:
            continue
        age = y - np.asarray(model_year)
        out[y] = {"mean_age": float(np.average(age, weights=w)), "ten_plus": float(w[age >= 10].sum() / w.sum()),
                  "one": float(w[age == 1].sum() / w.sum()), "two": float(w[age == 2].sum() / w.sum())}
        if leased_until is not None:
            on = (np.minimum(hi, leased_until) - lo).dt.days.clip(lower=0).fillna(0)
            out[y]["leased"] = float(on.to_numpy(dtype=float).sum() / w.sum())
    return out


def integrity_audit_v1118_vehicles(rep, t: dict, valuation, vehicle_truth=None, start=None) -> None:
    """Checks added for the vehicle findings of the audit of v1.1.18 (tests/test_audit_v1118_vehicles.py): new cars
    enter the book (about a quarter of the cars bought while insured here, the next model year from 1 October), so
    the newest model years keep their share and the fleet's age holds; a household handing back a lease takes a new
    car, leased about half the time, and the share of cars on a lease holds; a lease bought out is recorded at the
    first renewal offered on or after it, or as the policy ends, and no row rated before it shows it; telematics trips
    get longer as a car is driven more; and an excluded driver's accidents reported by other insurers all came before
    the driver was listed here. (Loan terms by the car's age: integrity_vehicle_finance.) `vehicle_truth`: the answer
    key's insured_vehicle_truth (how and when each lease ended); `start`: the first day of the extract (by default
    the first 1 January after the earliest term began)."""
    dt = pd.to_datetime
    veh, vmy, pol, ex, term = t["insured_vehicle"], t["vehicle_model_year"], t["policy"], t["exposure"], t["policy_term"]
    val = pd.Timestamp(valuation)
    start = pd.Timestamp(start) if start is not None else pd.Timestamp(f"{dt(term['effective_date']).min().year + 1}-01-01")
    my = vmy.set_index("vehicle_model_year_id")["model_year"]
    v = veh.assign(model_year=my.reindex(veh["vehicle_model_year_id"]).to_numpy(),
                   inception=pol.set_index("policy_id")["original_inception_date"].reindex(veh["policy_id"]).to_numpy())
    added = dt(v["added_date"])
    lease_info = vehicle_truth is not None and "lease_end" in vehicle_truth
    if lease_info:
        lt = vehicle_truth.set_index("insured_vehicle_id")
        v["lease_end"] = lt["lease_end"].reindex(v["insured_vehicle_id"]).to_numpy()
        v["lease_end_date"] = lt["lease_end_date"].reindex(v["insured_vehicle_id"]).to_numpy()

    # ---- 1. new cars enter the book: of the cars bought while insured here during the extract (replacements, and cars
    # added after the policy began), about a quarter are new (joined with delivery miles); a car bought new from
    # 1 October can be the next model year (where the catalog has it); and no car joins before its model year went on
    # sale, nor is of a model year later than the year after it joined
    bought = v[(v["added_date"] > v["inception"]) & (added >= start) & (added <= val)]
    new = bought[bought["odometer_at_inception"] <= DELIVERY_MILES_MOST]
    rep.band("share of the cars bought while insured here during the extract that were bought new",
             len(new) / max(len(bought), 1), NEW_PURCHASE_SHARE_BAND, "{:.1%}")
    on_sale = dt((v["model_year"] - 1).astype(str) + "-10-01")
    early = v[(added < on_sale) | (v["model_year"] > added.dt.year + 1)]
    nd = dt(new["added_date"])
    q4 = new[(nd.dt.month >= 10) & (nd.dt.year < int(vmy["model_year"].max()))]
    nxt = q4[q4["model_year"] > dt(q4["added_date"]).dt.year]
    rep.check("no car joins before its model year went on sale (1 October of the year before) or is of a model year later "
              "than the year after it joined; cars bought new from 1 October include the next model year",
              early.empty and (len(nxt) > 0 or len(q4) < 20),
              f"{len(new):,} of {len(bought):,} cars bought during the extract new; of {len(q4):,} bought new from October "
              f"to December, {len(nxt):,} the next model year")

    # ---- 2. the fleet in force, year by year: the two latest full model years each hold their share (new cars keep
    # coming), and the mean age and the share ten or more years old stay in the range of Chicago's crash fleet
    years = [y for y in range(start.year, val.year + 1) if pd.Timestamp(f"{y}-01-01") >= start and pd.Timestamp(f"{y}-12-31") <= val]
    car_my = v.set_index("insured_vehicle_id")["model_year"].reindex(ex["insured_vehicle_id"]).to_numpy()
    leased_until = None
    if lease_info:
        # (a car on a lease: until the lease ended, if it has; one still shown leased, through all its cover; NaT if
        # never leased)
        lv = v.set_index("insured_vehicle_id")
        ended = dt(lv["lease_end_date"].replace("", None)).reindex(ex["insured_vehicle_id"]).reset_index(drop=True)
        still = pd.Series((lv["ownership"] == "Leased").reindex(ex["insured_vehicle_id"]).to_numpy()) & ended.isna()
        leased_until = ended.mask(still, pd.Timestamp("2262-01-01"))
    fleet = _car_year_shares(ex.reset_index(drop=True), car_my, years, val, leased_until)
    if fleet:
        f = pd.DataFrame(fleet).T
        latest = f.loc[[y for y in f.index if y >= start.year + 2], ["one", "two"]]
        if len(latest):
            rep.band(f"lowest share of car-years in a year of one of its two latest full model years ({latest.index.min()}-"
                     f"{latest.index.max()})", float(latest.min().min()), LATEST_MODEL_YEAR_SHARE_BAND, "{:.1%}",
                     key="lowest share of the two latest full model years")
            rep.band("highest share of car-years in a year of one of its two latest full model years",
                     float(latest.max().max()), LATEST_MODEL_YEAR_SHARE_BAND, "{:.1%}")
        rep.band(f"lowest mean age of the cars in force in a year, {f.index.min()}-{f.index.max()} (year less model year)",
                 float(f["mean_age"].min()), FLEET_MEAN_AGE_BAND, key="lowest mean age of the cars in force")
        rep.band("highest mean age of the cars in force in a year (year less model year)", float(f["mean_age"].max()),
                 FLEET_MEAN_AGE_BAND)
        rep.band("lowest share of car-years ten or more model years old in a year", float(f["ten_plus"].min()),
                 FLEET_TEN_PLUS_BAND, "{:.1%}")
        rep.band("highest share of car-years ten or more model years old in a year", float(f["ten_plus"].max()),
                 FLEET_TEN_PLUS_BAND, "{:.1%}")
        if "leased" in f and len(f) > 1:
            rep.band(f"change in the share of car-years on a lease from {f.index.min()} ({f['leased'].iloc[0]:.2%}) to "
                     f"{f.index.max()} ({f['leased'].iloc[-1]:.2%}), points", float(f["leased"].iloc[-1] - f["leased"].iloc[0]) * 100,
                     LEASE_SHARE_DRIFT_BAND, key="change in the share of car-years on a lease")

    # ---- 3. a household handing back a lease (or losing a leased car) takes a new car, leased again about half the time
    own = veh.set_index("insured_vehicle_id")["ownership"]
    repl = v[v["replaces_insured_vehicle_id"].notna() & (added >= start)]
    lessee = repl[own.reindex(repl["replaces_insured_vehicle_id"]).to_numpy() == "Leased"]
    if len(lessee):
        leased = (lessee["ownership"] == "Leased") | (lessee["lease_end"].notna() if lease_info else False)
        rep.band(f"share of the {len(lessee):,} cars replacing a leased car that were bought new",
                 float((lessee["odometer_at_inception"] <= DELIVERY_MILES_MOST).mean()), LESSEE_NEW_BAND, "{:.1%}",
                 key="share of the cars replacing a leased car bought new")
        rep.band("share of the cars replacing a leased car that were leased", float(leased.mean()), LESSEE_LEASED_BAND, "{:.1%}")

    # ---- 4. a lease bought out is recorded at the first renewal offered on or after the buyout, or as the policy ends:
    # no car bought out shows leased once its policy has ended (by the valuation date), and no row rated before the
    # buyout shows it (a car bought with cash drops its gap cover only on a row rated on or after the buyout)
    if lease_info:
        last = term.sort_values(["policy_id", "term_number"], kind="stable").groupby("policy_id").tail(1)
        ends = last["cancel_date"].where(last["cancel_date"].notna(), last["expiration_date"].where(last["nonrenewal_reason"].notna()))
        pol_end = pd.Series(ends.to_numpy(), index=last["policy_id"].to_numpy())
        bo = v[v["lease_end"].isin(["Purchased", "Purchased with a Loan"])]
        end = bo["policy_id"].map(pol_end)
        stuck = bo[(bo["ownership"] == "Leased") & bo["removed_date"].isna() & end.notna() & (end <= str(val.date()))
                   & (end >= bo["lease_end_date"])]
        cash = bo.loc[bo["lease_end"] == "Purchased"].set_index("insured_vehicle_id")["lease_end_date"]
        r = ex[ex["insured_vehicle_id"].isin(cash.index)].sort_values(["insured_vehicle_id", "coverage_start_date", "exposure_id"])
        r = r.assign(prev_gap=r.groupby("insured_vehicle_id")["gap_coverage"].shift(),
                     bought=cash.reindex(r["insured_vehicle_id"]).to_numpy())
        dropped = r[(r["prev_gap"] == "Y") & (r["gap_coverage"] == "N") & (r["collision_premium"] > 0)]
        foresight = dropped[dropped["rating_date"] < dropped["bought"]]
        rep.check("a lease bought out is recorded at the first renewal offered on or after the buyout, or as the policy ends: "
                  "no car bought out still shows leased after its policy ended, and no row rated before the buyout shows "
                  "it (a car bought with cash drops its gap cover only on a row rated on or after the buyout)",
                  stuck.empty and foresight.empty,
                  f"{len(bo):,} leases bought out, {int((bo['ownership'] == 'Leased').sum()):,} not yet recorded (their "
                  f"policy still in force); {len(dropped):,} cash buyouts shown by gap cover dropping, {len(foresight)} "
                  f"on a row rated before the buyout; {len(stuck)} still leased after the policy ended")

    # ---- 5. telematics: a car driven more makes longer trips, not only more of them (trips a day stay few)
    ts = t["telematics_score"]
    ts = ts[(ts["days_monitored"] >= 45) & (ts["trips"] > 0) & (ts["miles_driven"] > 0)]
    if len(ts) >= 50:
        annual = ts["miles_driven"] / ts["days_monitored"] * 365.25
        corr = float(np.corrcoef(np.log(ts["miles_driven"] / ts["trips"]), np.log(annual))[0, 1])
        per_day = ts["trips"] / ts["days_monitored"]
        rep.band(f"correlation of a scored period's log trip length with its log annualized miles ({len(ts):,} periods of 45 "
                 "days or more)", corr, TRIP_LENGTH_CORR_BAND, key="correlation of log trip length with log annual miles")
        rep.band("99th percentile of trips a day in a scored period", float(per_day.quantile(0.99)), TRIPS_PER_DAY_P99_BAND, "{:.1f}")

    # ---- 6. an excluded driver's accidents reported by other insurers (Prior Carrier Report) all came before the driver
    # was listed on the policy: the company keeps no record of the driver from before then
    inc, drv = t["driver_incident"], t["driver"]
    x = inc.merge(drv[["driver_id", "added_date", "driver_status"]], on="driver_id")
    pc = x[(x["source"] == "Prior Carrier Report") & (x["incident_date"] >= x["added_date"])]
    rep.check("no incident reported by a prior carrier is dated on or after the day its driver was listed on the policy",
              pc.empty, f"{int((x['source'] == 'Prior Carrier Report').sum()):,} prior carrier reports; {len(pc)} dated after the "
              f"driver was listed (statuses {pc['driver_status'].value_counts().to_dict()})")


# ---------------------------------------------------------------------------- the audit of v1.1.18 -> v1.1.19
REINSTATEMENT_WINDOW_DAYS = 30          # a household cancelled for non-payment can pay its way back this long
                                        # (config.REINSTATEMENT): its account is settled only after
LAST_DAY_PILEUP_MOST = 2.0              # the endorsements booked on the last business day by the valuation date, at most
                                        # this many times the mean of the 20 business days before (plus noise)
PRESENTATION_REVIEW_BUSINESS_DAYS = 3   # an injury reserve is reviewed within this many business days of an attorney's
                                        # letter or a suit (claims.PRESENTATION_REVIEW_BUSINESS_DAYS)
DENIED_SAME_RESERVE_MOST = 0.5          # no one amount is the opening reserve of more than half the denied features of a
                                        # coverage
UIM_OPEN_WEEK_MOST = 0.25               # underinsured motorist features opened within a week of the crash, on claims with
                                        # another coverage (claims.OPEN_LAG)
NEW_BUSINESS_NEW_CAR_BAND = (0.01, 0.08)   # a new policy's first car bought new around the day it was written
                                        # (config.NEW_BUSINESS_NEW_CAR)
SAME_DAY_ORDER_BAND = (0.45, 0.55)      # P(a crash numbered before a roadside call reported the same day)
CAT_SHARE_TOLERANCE = 0.02              # a company's share of the catastrophe treaty's cost against its share of the
                                        # physical damage premium in force, net of the quota share


def integrity_audit_v1119_billing(rep, t: dict, valuation) -> None:
    """Checks added for the billing findings of the audit of v1.1.18 -> v1.1.19 (tests/test_audit_v1119_billing.py):
    a returned bank draft gets its notice of cancellation the day it comes back, whatever then happens; after a
    cancellation for non-payment the account is settled only once the household can no longer be reinstated; a
    change is booked when it is keyed, not pulled onto the valuation date; and a monthly instalment is billed only
    after the one before it has fallen due (a bank-draft renewal's first instalment is drafted on the renewal date)."""
    dt = pd.to_datetime
    inv, rec, term, ledger, contact = (t["billing_invoice"], t["billing_receipt"], t["policy_term"], t["premium_transaction"],
                                       t["customer_contact"])
    V = str(pd.Timestamp(valuation).date())
    first = str(contact["contact_date"].min()) if len(contact) else V

    # ---- 1. every bank draft the bank returns, on a bill of a term in force and not standing canceled, is followed
    # the same day by a notice of cancellation (as well as the returned-payment notice): on that day nobody knows
    # whether the draft taken again will clear, so the notice does not tell which households will be canceled
    rp = rec.loc[(rec["receipt_type"] == "Returned Payment") & (rec["receipt_date"] >= first) & (rec["receipt_date"] <= V),
                 ["invoice_id", "policy_id", "policy_term_id", "receipt_date"]].reset_index(drop=True)
    rp = rp.merge(term[["policy_term_id", "expiration_date", "cancel_date"]], on="policy_term_id", how="left")
    back = ledger.loc[ledger["transaction_type"] == "Reinstatement", ["policy_term_id", "effective_date", "processed_date"]]
    lap = rp.reset_index().merge(back, on="policy_term_id")
    lapsed = set(lap.loc[(lap["receipt_date"] >= lap["effective_date"]) & (lap["receipt_date"] < lap["processed_date"]), "index"])
    live = ((rp["receipt_date"] < rp["expiration_date"]) & ~(rp["cancel_date"].notna() & (rp["cancel_date"] <= rp["receipt_date"]))
            & ~rp.index.isin(lapsed))
    noc = contact.loc[contact["purpose"] == "Notice of Cancellation", ["policy_id", "contact_date"]].drop_duplicates()
    has = pd.MultiIndex.from_frame(rp[["policy_id", "receipt_date"]]).isin(pd.MultiIndex.from_frame(noc))
    status = rp["invoice_id"].map(inv.set_index("invoice_id")["invoice_status"])
    fate = pd.Series(np.where(status == "Paid", "paid when taken again", np.where(status == "Canceled", "canceled",
                                                                                   status.fillna("?").str.lower())))
    rep.check("every bank draft returned unpaid on a term in force (not standing canceled) gets a notice of cancellation "
              "the day it comes back, whether the draft taken again clears or the policy is canceled for non-payment",
              bool(has[live.to_numpy()].all()),
              f"{int(live.sum()):,} returned drafts, " + ", ".join(
                  f"{k} {int(has[(live & (fate == k)).to_numpy()].sum()):,}/{int((live & (fate == k)).sum()):,}"
                  for k in fate[live].value_counts().index) + " with a notice that day")

    # ---- 2. after a cancellation for non-payment the account is settled (a final balance billed) only once the
    # reinstatement window has closed, so a final balance never tells who will not come back
    can = ledger.loc[(ledger["transaction_type"] == "Cancellation") & (ledger["change_reason"] == "Non-Payment"),
                     ["policy_term_id", "effective_date"]]
    fb = inv.loc[inv["invoice_type"] == "Final Balance", ["policy_term_id", "issue_date"]].merge(can, on="policy_term_id")
    fb = fb[fb["issue_date"] >= fb["effective_date"]]
    closes = (dt(fb["effective_date"]) + pd.Timedelta(days=REINSTATEMENT_WINDOW_DAYS)).dt.strftime("%Y-%m-%d")
    early = fb[fb["issue_date"].to_numpy() <= on_or_after_business_day(closes)]
    rep.check("after a cancellation for non-payment the account is settled (a final balance billed) only once the "
              f"{REINSTATEMENT_WINDOW_DAYS} days in which the household can pay its way back have passed, reinstated or not",
              early.empty,
              f"{len(fb):,} final balances after a non-payment cancellation, the earliest "
              f"{int((dt(fb['issue_date']) - dt(fb['effective_date'])).dt.days.min()) if len(fb) else 0} days after it; "
              f"{len(early):,} sooner")

    # ---- 3. a change is booked when staff key it: none is pulled onto the valuation date because it took effect by
    # then (a change keyed after it is not in the ledger yet, as at every year end), so the last business day by the
    # valuation date books no more endorsements than the days before it
    en = ledger[ledger["transaction_type"] == "Endorsement"]
    days = pd.Series(pd.bdate_range(end=V, periods=60).strftime("%Y-%m-%d"))
    days = days[business_day(days)].tail(21).to_numpy()
    per_day = en.groupby("processed_date").size().reindex(days).fillna(0)
    last, before = float(per_day.iloc[-1]), float(per_day.iloc[:-1].mean())
    rep.check("a change is booked when it is keyed, not pulled onto the valuation date: the last business day by the "
              "valuation date books no more endorsements than about the days before it",
              last <= LAST_DAY_PILEUP_MOST * before + 3 * np.sqrt(max(before, 1.0)) + 3,
              f"{last:.0f} on {days[-1]} against {before:.1f} a business day over the 20 before", statistical=True)

    # ---- 4. one bill out at a time: each instalment after the first is billed after the one before it has fallen due;
    # on the bank-draft plan a renewal's first instalment is drafted on the renewal date
    regular = inv[inv["invoice_type"].isin(["Down Payment", "Installment"])].sort_values(["policy_term_id", "installment_number"])
    prev_due = regular.groupby("policy_term_id")["due_date"].shift()
    follow = regular["installment_number"].eq(regular.groupby("policy_term_id")["installment_number"].shift() + 1)
    later = regular[follow & prev_due.notna()]
    too_soon = later[later["issue_date"] <= prev_due[later.index]]
    ren = term[(term["business_type"] == "Renewal") & (term["payment_plan"] == "Monthly EFT")]
    dp = regular[regular["installment_number"] == 1].set_index("policy_term_id")["due_date"]
    off = ren[dp.reindex(ren["policy_term_id"]).notna().to_numpy()
              & (dp.reindex(ren["policy_term_id"]).to_numpy() != ren["effective_date"].to_numpy())]
    rep.check("each monthly instalment after the first is billed after the one before it has fallen due (one bill out at a "
              "time), and a bank-draft renewal's first instalment falls due on the renewal date",
              too_soon.empty and off.empty,
              f"{len(later):,} instalments after the first, {len(too_soon):,} billed by the one before's due date; "
              f"{len(ren):,} bank-draft renewals, {len(off):,} with their first instalment due another day")


def integrity_audit_v1119_claims(rep, t: dict, valuation) -> None:
    """Checks added for the claim findings of the audit of v1.1.18 -> v1.1.19 (tests/test_audit_v1119_claims.py): an
    injury reserve on an at-fault crash is raised (or kept up) once an attorney's letter or a suit shows the claim is
    pursued; a claim denied at the desk opens on its coverage's ordinary reserve, not one amount; underinsured motorist
    cover is claimed weeks after the crash; claims and features opened the same day are numbered in no order of peril
    or coverage; and an open total loss shows the company's finding (the owner keeping the wreck, the car's removal as a
    total loss) only once the car has been valued."""
    dt = pd.to_datetime
    clm, feat, pay, res = t["claim"], t["claim_feature"], t["claim_payment"], t["claim_reserve_transaction"]
    V = str(pd.Timestamp(valuation).date())
    loss = res[res["reserve_type"] == "Loss"].sort_values(["transaction_date", "reserve_transaction_id"], kind="stable")
    lp = pay[(pay["payment_type"] == "Loss") & (pay["amount"] > 0)]

    # ---- 1. an injury feature on an at-fault crash whose claimant has an attorney (or has sued) is shown to be pursued:
    # within three business days of the letter its reserve has been above the nominal one (raised, or opened above it), while the
    # file is open and nothing has been paid; and one never paid is not cut back to the nominal reserve after it
    bi = feat[feat["coverage_code"] == "BI"].merge(clm[["claim_id", "cause_of_loss", "denial_reason"]], on="claim_id")
    bi = bi[bi["cause_of_loss"].isin(["AF_MV", "AF_SV"]) & bi["denial_reason"].isna()]
    letter = pd.concat([bi["attorney_date"], bi["suit_date"]], axis=1).min(axis=1)
    bi = bi.assign(letter=letter)[letter.notna()]
    # (the letter, or the feature's opening if the attorney came first: a feature opened on a represented claim opens
    # above the nominal reserve)
    by = business_days_after(np.maximum(dt(bi["letter"]), dt(bi["open_date"])).dt.strftime("%Y-%m-%d"),
                             PRESENTATION_REVIEW_BUSINESS_DAYS)
    bi = bi.assign(by=by, first_paid=bi["claim_feature_id"].map(lp.groupby("claim_feature_id")["payment_date"].min()))
    open_then = bi[(bi["by"] <= V) & (bi["close_date"].isna() | (bi["close_date"] > bi["by"]))
                   & (bi["first_paid"].isna() | (bi["first_paid"] > bi["by"]))]
    lr = loss[loss["claim_feature_id"].isin(bi["claim_feature_id"])].merge(
        bi[["claim_feature_id", "by", "close_date", "first_paid"]], on="claim_feature_id")
    most = lr[lr["transaction_date"] <= lr["by"]].groupby("claim_feature_id")["outstanding_reserve"].max()
    still = open_then[~(open_then["claim_feature_id"].map(most) > NOMINAL_INJURY_RESERVE_MOST)]
    prior = lr.groupby("claim_feature_id")["outstanding_reserve"].shift()
    # (closed without payment: a feature still open may yet be paid a small sum, its reserve developing down to it)
    unpaid = lr["first_paid"].isna() & lr["claim_feature_id"].map(bi.set_index("claim_feature_id")["feature_status"]).eq("Closed")
    cut = lr[unpaid & (lr["transaction_type"] == "Reserve Review") & (lr["transaction_date"] > lr["by"])
             & (lr["outstanding_reserve"] <= NOMINAL_INJURY_RESERVE_MOST) & (prior > NOMINAL_INJURY_RESERVE_MOST)]
    rep.check("an injury feature on an at-fault crash is raised off the nominal reserve (or opened above it) within three "
              "business days of an attorney's letter of representation or a suit, while the file is open and unpaid, and "
              "one closed without payment was not cut back to the nominal reserve while represented",
              still.empty and cut.empty,
              f"{len(bi):,} represented or sued, {len(open_then):,} open and unpaid three business days after the letter: "
              f"{len(still):,} never above the nominal reserve by then; {cut['claim_feature_id'].nunique():,} closed unpaid "
              "cut to it afterwards")

    # ---- 2. a claim denied at the desk opens on its coverage's ordinary reserve: no one amount is the opening reserve
    # of more than half of a coverage's denied features
    first = loss.groupby("claim_feature_id")["outstanding_reserve"].first()
    den = feat.merge(clm.loc[clm["denial_reason"].notna(), ["claim_id"]], on="claim_id")
    den = den.assign(first=den["claim_feature_id"].map(first)).dropna(subset=["first"])
    top = den.groupby("coverage_code")["first"].agg(lambda x: x.round(2).value_counts(normalize=True).iloc[0])
    n_den = den.groupby("coverage_code").size()
    worst = top[n_den.reindex(top.index) >= 10]
    rep.check("a claim denied at the desk opens on its coverage's ordinary reserve: no one amount opens more than half of a "
              "coverage's denied features",
              bool((worst <= DENIED_SAME_RESERVE_MOST).all()),
              ", ".join(f"{c} {n_den[c]:,} (top amount {worst[c]:.0%})" for c in worst.index) or "too few denied features")

    # ---- 3. underinsured motorist cover is claimed once the injury is shown to be worth more than the other driver's
    # limit: weeks after the crash, seldom within a week. A crash the company first hears of from the insured's own call,
    # taking the wrecked car off the policy (the car `Destroyed or Stolen`, the claim reported by its removal), or from
    # the family reporting a death in it (a listed driver on the claim removed as `Deceased`), is set up on its first
    # coverage that day, which can be the underinsured motorist injury claim: those claims are counted apart, by that
    # recorded fact (the audit of a43648e, finding 4), not by the claim's having no other coverage
    uim = feat[feat["um_uim_type"] == "Underinsured"].merge(clm[["claim_id", "loss_date", "report_date", "insured_vehicle_id"]],
                                                           on="claim_id")
    veh, drv = t["insured_vehicle"].set_index("insured_vehicle_id"), t["driver"].set_index("driver_id")
    within = lambda d, lo: d.notna() & (d.fillna("").astype(str) >= lo) & (dt(d) <= dt(lo) + pd.Timedelta(days=31))
    gone = uim["insured_vehicle_id"].map(veh["removed_date"])
    car_call = (uim["insured_vehicle_id"].map(veh["removal_reason"]) == "Destroyed or Stolen") & within(gone, uim["loss_date"]) \
        & (uim["report_date"] <= gone.fillna(""))
    hurt = feat[feat["injured_driver_id"].notna()][["claim_id", "injured_driver_id"]].merge(
        clm[["claim_id", "loss_date", "report_date"]], on="claim_id")
    hurt["died"] = hurt["injured_driver_id"].map(drv["removed_date"])
    dead = hurt[(hurt["injured_driver_id"].map(drv["removal_reason"]) == "Deceased") & within(hurt["died"], hurt["loss_date"])
                & (hurt["report_date"] <= hurt["died"].fillna(""))]["claim_id"]
    called = (car_call | uim["claim_id"].isin(dead)).to_numpy()
    lag = (dt(uim["open_date"]) - dt(uim["loss_date"])).dt.days
    week = float((lag[~called] <= 7).mean()) if (~called).any() else 0.0
    rep.check("an underinsured motorist feature is opened weeks after the crash, seldom within a week of it (on a claim "
              "not first reported by the insured's own call about the wrecked car or a death)",
              week <= UIM_OPEN_WEEK_MOST or int((~called).sum()) < 20,
              f"{int((~called).sum()):,} features, {week:.1%} opened within a week, median "
              f"{lag[~called].median() if (~called).any() else 0:.0f} days; {int(called.sum()):,} on claims first reported "
              f"by that call, {int((lag[called] <= 7).sum()):,} of them within a week",
              statistical=True)

    # ---- 4. numbered in the order reported, in no order within a day: a crash and a roadside call reported the same day
    # are as likely to be numbered either way
    af = clm.loc[clm["cause_of_loss"] == "AF_MV", ["report_date", "claim_id"]]
    rs = clm.loc[clm["cause_of_loss"] == "ROADSIDE", ["report_date", "claim_id"]]
    pairs = af.merge(rs, on="report_date", suffixes=("_crash", "_roadside"))
    p = float((pairs["claim_id_crash"] < pairs["claim_id_roadside"]).mean()) if len(pairs) else 0.5
    # (a claim's own features opened together stay together, in its order: each claim's group of the day is ranked,
    # by the coverage of its first feature)
    grp = feat.groupby(["open_date", "claim_id"], as_index=False).agg(first=("claim_feature_id", "min"))
    grp["coverage_code"] = grp["first"].map(feat.set_index("claim_feature_id")["coverage_code"])
    fr = grp.assign(n=grp.groupby("open_date")["first"].transform("size"),
                    rank=(grp.groupby("open_date")["first"].rank() - 0.5) / grp.groupby("open_date")["first"].transform("size"))
    cov = fr[fr["n"] >= 5].groupby("coverage_code")["rank"].agg(["mean", "size"])
    cov = cov[cov["size"] >= 200]
    rep.check("claims and features reported or opened the same day are numbered in no order of peril or coverage: a crash "
              "is numbered before a roadside call of its day about half the time, and no coverage's features sit early or "
              "late in their day",
              (len(pairs) < 500 or SAME_DAY_ORDER_BAND[0] <= p <= SAME_DAY_ORDER_BAND[1])
              and bool(cov["mean"].between(*SAME_DAY_ORDER_BAND).all()),
              f"{len(pairs):,} same-day pairs, crash first {p:.1%}; claims' mean rank in the day of features opened, by the first's coverage "
              + ", ".join(f"{c} {m:.2f}" for c, m in cov["mean"].items()), statistical=True)

    # ---- 5. an open total loss the company cannot yet have valued (a valuation comes at least three business days
    # after the feature opens): the owner is not yet shown keeping the wreck, and the car's removal is not yet recorded
    # as a total loss (but for another claim's total loss of the car already valued)
    tl = feat[(feat["total_loss"] == "Y") & feat["coverage_code"].isin(["COLL", "COMP", "UMPD"])]
    fresh = (business_days_after(tl["open_date"], VALUATION_LEAST_BUSINESS_DAYS) > V) & (tl["feature_status"] == "Open").to_numpy()
    unvalued = tl[fresh & ~tl["claim_feature_id"].isin(lp["claim_feature_id"]).to_numpy()]
    kept = unvalued[unvalued["owner_retained_salvage"] == "Y"]
    of_claim = clm.set_index("claim_id")["insured_vehicle_id"]
    car = of_claim.reindex(unvalued["claim_id"]).dropna()
    other = set(of_claim.reindex(tl.loc[~tl["claim_feature_id"].isin(unvalued["claim_feature_id"]), "claim_id"]).dropna())
    car = car[~car.isin(other)]
    removed_tl = car[t["insured_vehicle"].set_index("insured_vehicle_id")["removal_reason"].reindex(car).to_numpy() == "Total Loss"]
    rep.check("an open total loss opened too recently to have been valued (fewer than three business days before the "
              "valuation date) shows neither the owner keeping the wreck nor the car's removal as a total loss: both are "
              "the company's finding once it has valued the car", kept.empty and removed_tl.empty,
              f"{len(tl):,} total losses, {len(unvalued):,} open and not yet valued; {len(kept):,} owner-retained, "
              f"{len(removed_tl):,} cars removed as a total loss")


def integrity_audit_v1119_policies(rep, t: dict, valuation, vehicle_truth=None) -> None:
    """Checks added for the policy findings of the audit of v1.1.18 -> v1.1.19 (tests/test_audit_v1119_policies.py):
    some new policies' first cars are bought new; a car's loan that matured before it left the book (or its policy
    ended) is paid off by then; a quote revision that takes a driver off moves the premium; no policy is moved to
    another company at its pre-renewal review and then non-renewed on a record known that day; a customer leaving the
    telematics programme never leaves on a day a score was taken; and the catastrophe treaty's cost is shared by the
    premium it protects. `vehicle_truth`: the answer key's insured_vehicle_truth (each car's loan)."""
    dt = pd.to_datetime
    veh, pol, term, quote, offers, contact = (t["insured_vehicle"], t["policy"], t["policy_term"], t["quote"],
                                              t["renewal_offer"], t["customer_contact"])
    V = str(pd.Timestamp(valuation).date())
    start = f"{dt(term['effective_date']).min().year + 1}-01-01"

    # ---- 1. some new policies' first cars are bought new, around the day the policy is written
    inc = pol.set_index("policy_id")["original_inception_date"]
    v = veh.assign(inception=inc.reindex(veh["policy_id"]).to_numpy())
    nb = v[(v["added_date"] == v["inception"]) & (v["added_date"] >= start) & (v["added_date"] <= V)]
    share = float((nb["odometer_at_inception"] <= DELIVERY_MILES_MOST).mean()) if len(nb) else 0.0
    rep.band("share of the cars on new policies written during the extract that joined with delivery miles (bought new)",
             share, NEW_BUSINESS_NEW_CAR_BAND, "{:.1%}", key="share of new policies' cars bought new")

    # ---- 2. a car's loan that matured while it was insured is paid off: no car is still financed past its loan's last
    # payment when it left the book or its policy ended (by the valuation date)
    if vehicle_truth is not None and "loan_term_months" in vehicle_truth:
        last = term.sort_values(["policy_id", "term_number"], kind="stable").groupby("policy_id").tail(1)
        ends = last["cancel_date"].where(last["cancel_date"].notna(), last["expiration_date"].where(last["nonrenewal_reason"].notna()))
        pol_end = pd.Series(ends.to_numpy(), index=last["policy_id"].to_numpy())
        lt = vehicle_truth.set_index("insured_vehicle_id")
        fin = veh[veh["ownership"] == "Financed"].copy()
        start_loan = dt(lt["loan_start_date"].reindex(fin["insured_vehicle_id"])).reset_index(drop=True)
        months = lt["loan_term_months"].reindex(fin["insured_vehicle_id"]).reset_index(drop=True)
        ok = start_loan.notna() & months.notna()
        matures = pd.Series(pd.NaT, index=start_loan.index)
        matures[ok] = [s + pd.DateOffset(months=int(m)) for s, m in zip(start_loan[ok], months[ok])]
        gone = fin["removed_date"].fillna(fin["policy_id"].map(pol_end)).reset_index(drop=True)
        gone = gone.where(gone.isna() | (gone <= V))
        stuck = matures.notna() & gone.notna() & (matures.dt.strftime("%Y-%m-%d") <= gone)
        rep.check("a car's loan that matured while it was insured is paid off by the time the car leaves the book or its "
                  "policy ends: no car is still shown financed past its loan's last payment then",
                  not stuck.any(), f"{len(fin):,} cars shown financed, {int(gone.notna().sum()):,} gone by the valuation "
                  f"date, {int(stuck.sum()):,} of them past their loan's end")

    # ---- 3. a quote revision that takes a driver off moves the quoted premium (the driver was rated)
    q = quote.sort_values(["original_quote_id", "quote_version"], kind="stable")
    prev = q.groupby("original_quote_id")[["number_of_drivers", "quoted_annual_premium"]].shift()
    off = q[prev["number_of_drivers"].notna() & (q["number_of_drivers"] < prev["number_of_drivers"])]
    same = (off["quoted_annual_premium"] - prev.loc[off.index, "quoted_annual_premium"]).abs() < 0.005
    rep.check("a quote revision that takes a driver off changes the quoted premium: only a driver the rating plan prices "
              "is taken off", not same.any(), f"{len(off):,} revisions taking a driver off, {int(same.sum()):,} at the same premium")

    # ---- 4. a policy moved to another company at its pre-renewal review is not then non-renewed for that renewal on an
    # incident the company knew on the review day: such a policy is left where it is for the offer to decide
    nr = offers.loc[offers["outcome"] == "Company Non-Renewal", ["renewal_offer_id", "policy_id", "renewal_effective_date",
                                                                  "underwriting_incident_id"]]
    xf = contact.loc[contact["purpose"] == "Notice of Transfer", ["policy_id", "contact_date"]]
    m = nr.merge(xf, on="policy_id")
    m = m[(dt(m["renewal_effective_date"]) - dt(m["contact_date"])).dt.days.between(*TRANSFER_REVIEW_DAYS)]
    known = m["underwriting_incident_id"].map(t["driver_incident"].set_index("incident_id")["known_date"])
    moved_then_dropped = m[known.notna() & (known <= m["contact_date"])]
    rep.check("no policy is moved to another company at its pre-renewal review and then non-renewed for that renewal on an "
              "incident the company knew on the review day",
              moved_then_dropped.empty, f"{len(nr):,} non-renewals, {len(m):,} after a notice of transfer for the same "
              f"renewal, {len(moved_then_dropped):,} on an incident known by the notice")

    # ---- 5. a customer leaving the telematics programme never leaves on the day a score was taken for a renewal (the
    # window's last day): that score would carry a discount into a term after they left
    enrol, score = t["telematics_enrollment"], t["telematics_score"]
    out_ = enrol.loc[enrol["end_reason"] == "Opted Out", ["enrollment_id", "end_date"]]
    sc = score.merge(out_, on="enrollment_id")
    clash = sc[sc["applied_to_policy_term_id"].notna() & (sc["period_end_date"] == sc["end_date"])]
    rep.check("no customer leaves the telematics programme on the day a score of theirs was taken for a renewal",
              clash.empty, f"{len(out_):,} opted out; {len(clash):,} scores taken on the day of leaving")

    # ---- 6. the catastrophe treaty's cost is shared by what it protects: each company's physical damage premium in
    # force the day before the treaty incepts (annualized), the quota-shared company's net of its cession
    tre, ces, ex = t["reinsurance_treaty"], t["reinsurance_cession"], t["exposure"]
    xol = tre[tre["treaty_type"] == "Catastrophe Excess of Loss"]
    qs = tre[tre["treaty_type"] == "Quota Share"]
    pd_cols = [c for c in ["collision_premium", "comprehensive_premium", "rental_premium", "towing_premium", "umpd_premium",
                           "gap_premium"] if c in ex]
    months = pol.set_index("policy_id")["term_months"]
    rows = ex.drop(columns=[c for c in ("policy_id", "company_id", "cancel_date") if c in ex]).merge(
        term[["policy_term_id", "policy_id", "company_id", "cancel_date"]], on="policy_term_id")
    annual = rows[pd_cols].fillna(0).sum(axis=1) * 12 / rows["policy_id"].map(months)
    worst, shown_years = 0.0, []
    for _, x in xol.iterrows():
        d = str((dt(x["effective_date"]) - pd.Timedelta(days=1)).date())
        on = ((rows["coverage_start_date"] <= d) & (rows["coverage_end_date"] > d) & (rows["rating_date"] <= d)
              & ~(rows["cancel_date"].notna() & (rows["cancel_date"] <= d)))
        by = annual[on].groupby(rows.loc[on, "company_id"]).sum()
        net = by * [1 - qs.loc[(qs["company_id"] == c) & (qs["treaty_year"] == x["treaty_year"]), "cession_pct"].sum() / 100
                    for c in by.index]
        bore = ces[ces["treaty_id"] == x["treaty_id"]].groupby("company_id")["ceded_premium"].sum()
        if bore.sum() <= 0 or net.sum() <= 0:
            continue
        gap = (bore / bore.sum() - (net / net.sum()).reindex(bore.index).fillna(0)).abs().max()
        worst = max(worst, float(gap))
        shown_years.append(f"{int(x['treaty_year'])}: " + ", ".join(f"{int(c)} {bore[c] / bore.sum():.1%}" for c in bore.index))
    rep.check("each catastrophe treaty's cost is shared among the companies by the physical damage premium each had in force "
              "when it incepted (the quota-shared company's net of its cession)",
              worst <= CAT_SHARE_TOLERANCE, f"largest gap {worst:.2%}; " + "; ".join(shown_years[-2:]))


VALUATION_MOST_BUSINESS_DAYS = 10     # ASSUMED (autoins/claims.py VALUATION_BUSINESS_DAYS): business days to a valuation, at most
SETTLEMENT_RESERVE_ROUNDING = 50      # (autoins/claims.py RESERVE_ROUNDING) the reserve set at the valuation is the settlement
                                      # rounded to this, within the car's value


def integrity_audit_a43648e_claims(rep, t: dict, valuation) -> None:
    """Checks added for the audit of a43648e (tests/test_audit_a43648e.py): a car is found a total loss the day the company
    values it (claim_feature.total_loss_date), the day its reserve is set to the settlement (whether or not that changes
    it: a valuation can leave the reserve where it was and write no row) and the claim moves to the Total Loss and Theft
    Unit, never before (finding 2); and an underinsured motorist claim is reserved within the policy's own limits until
    the at-fault driver's insurer tenders (claim_feature.other_insurer_payment_date), and within them less what that
    insurer paid only from then on (finding 3)."""
    clm, feat, pay, res = t["claim"], t["claim_feature"], t["claim_payment"], t["claim_reserve_transaction"]
    asg, emp = t["claim_assignment"], t["employee"]
    V = str(pd.Timestamp(valuation).date())
    cent = 0.005
    lp = pay[(pay["payment_type"] == "Loss") & (pay["amount"] > 0)
             & ~pay["transaction_type"].isin(["Void", "Reissue", "Unclaimed Property Remittance"])]
    first_paid = lp.groupby("claim_feature_id")["payment_date"].min()
    loss = res[res["reserve_type"] == "Loss"].sort_values(["claim_feature_id", "transaction_date", "reserve_transaction_id"],
                                                          kind="stable")

    def reserve_on(fid, day) -> np.ndarray:
        """Each feature's case reserve at the end of a day (the outstanding of its last row by then; 0 if none)."""
        q = pd.DataFrame({"claim_feature_id": np.asarray(fid), "d": np.asarray(day, dtype=object).astype(str)})
        m = q.reset_index().merge(loss[["claim_feature_id", "transaction_date", "outstanding_reserve"]], on="claim_feature_id")
        m = m[m["transaction_date"].astype(str) <= m["d"]]
        return m.groupby("index")["outstanding_reserve"].last().reindex(q.index).fillna(0.0).to_numpy()

    # ---- 1. the valuation date: on total losses only, 3 to 10 business days after the feature opened, a business day by
    # the valuation date, before anything is paid on the feature; every total loss paid or closed has one, and one still
    # without it opened too recently to have been valued
    tl = feat[feat["total_loss"] == "Y"].assign(first=lambda d: d["claim_feature_id"].map(first_paid))
    dated = tl[tl["total_loss_date"].notna()]
    d_ = dated["total_loss_date"].astype(str).to_numpy()
    lo = business_days_after(dated["open_date"], VALUATION_LEAST_BUSINESS_DAYS).astype(str)
    hi = business_days_after(dated["open_date"], VALUATION_MOST_BUSINESS_DAYS).astype(str)
    paid_first = dated["first"].fillna("9999-12-31").astype(str).to_numpy()
    undated = tl[tl["total_loss_date"].isna()]
    waiting = business_days_after(undated["open_date"], VALUATION_MOST_BUSINESS_DAYS).astype(str) > V
    rep.check("a car is found a total loss the day the company values it (claim_feature.total_loss_date): only on total "
              "losses, 3 to 10 business days after the feature opened, on a business day by the valuation date and before "
              "anything is paid on it; every total loss paid or closed has been valued, and one not yet valued opened within "
              "10 business days of the valuation date",
              not (feat["total_loss_date"].notna() & (feat["total_loss"] != "Y")).any()
              and bool(((lo <= d_) & (d_ <= hi) & (d_ <= V) & (paid_first > d_)).all())
              and bool(business_day(pd.Series(d_)).all())
              and not ((undated["feature_status"] != "Open") | undated["first"].notna()).any() and bool(waiting.all()),
              f"{len(dated):,} total losses valued, {len(undated):,} still to be; "
              f"{int(((lo > d_) | (d_ > hi)).sum()):,} outside 3 to 10 business days, "
              f"{int((paid_first <= d_).sum()):,} paid on or before the valuation")

    # ---- 2. the claim moves to the Total Loss and Theft Unit no sooner than the car is found a total loss (a theft
    # apart, known from the report; a gap claim is set up only once the car has been valued)
    office = emp.set_index("employee_id")["claim_office_id"]
    moves = asg[asg["reason"] == "Transferred"].assign(office=lambda d: d["employee_id"].map(office))
    gap = feat[feat["coverage_code"] == "GAP"].groupby("claim_id")["open_date"].min()
    found = pd.concat([dated.groupby("claim_id")["total_loss_date"].min(), gap], axis=1).min(axis=1)
    to_tl = moves[(moves["office"] == TOTAL_LOSS_OFFICE)].merge(clm[["claim_id", "cause_of_loss"]], on="claim_id")
    to_tl = to_tl[to_tl["cause_of_loss"] != "THEFT_TOTAL"]
    when = to_tl["claim_id"].map(found)
    early = when.isna() | (to_tl["assigned_date"].astype(str) < when.fillna("9999-12-31").astype(str))
    rep.check("a claim moves to the Total Loss and Theft Unit no sooner than its car is valued (claim_feature.total_loss_date)",
              not early.any(), f"{len(to_tl):,} transfers to office {TOTAL_LOSS_OFFICE} on claims other than vehicle thefts, "
                               f"{int(early.sum()):,} before the valuation")

    # ---- 3. the reserve at the end of the valuation day is the settlement the valuation supports (paid by the valuation
    # date, rounded to the reserve's $50), whether the valuation wrote a row or found the reserve already there
    legs = lp[lp["transaction_type"].isin(["Partial Payment", "Final Payment"])]
    settled = dated[dated["claim_feature_id"].isin(legs.loc[legs["transaction_type"] == "Final Payment", "claim_feature_id"])]
    amount = settled["claim_feature_id"].map(legs.groupby("claim_feature_id")["amount"].sum()).to_numpy()
    held = reserve_on(settled["claim_feature_id"], settled["total_loss_date"])
    on_day = loss.merge(settled[["claim_feature_id", "total_loss_date"]], on="claim_feature_id")
    wrote = on_day["transaction_date"].astype(str) == on_day["total_loss_date"].astype(str)
    gap_ = np.abs(held - amount)
    rep.check("on the day a total loss is valued its case reserve is set to the settlement then paid (to the reserve's $50), "
              "whether or not the valuation changed it",
              bool((gap_ <= SETTLEMENT_RESERVE_ROUNDING / 2 + 0.01).all()),
              f"{len(settled):,} valued and settled; {int(on_day.loc[wrote, 'claim_feature_id'].nunique()):,} with a reserve row "
              f"that day; largest gap ${gap_.max() if len(gap_) else 0:,.2f}")

    # ---- 4. the at-fault driver's insurer tenders once for the accident: the date is filled exactly when the amount is,
    # the same on all of a claim's underinsured features, a business day by the valuation date, after its first such
    # feature opened and before the company's first loss payment on any of them (or the close of one that paid nothing)
    uim = feat[feat["um_uim_type"] == "Underinsured"].merge(clm[["claim_id", "exposure_id"]], on="claim_id") \
        .merge(t["exposure"][["exposure_id", "um_limit"]], on="exposure_id", how="left")
    uim["first"] = uim["claim_feature_id"].map(first_paid)
    td = uim["other_insurer_payment_date"]
    per_claim = uim.groupby("claim_id")
    same = per_claim["other_insurer_payment_date"].nunique(dropna=False) <= 1
    known = uim[td.notna()]
    kc = known.groupby("claim_id")
    t_ = kc["other_insurer_payment_date"].first().astype(str)
    opened = per_claim["open_date"].min().reindex(t_.index).astype(str)
    stop = pd.concat([per_claim["first"].min(), per_claim["close_date"].min()], axis=1).min(axis=1).reindex(t_.index)
    paid_after = per_claim["first"].min().reindex(t_.index)
    # (a claim paid the day it opened was tendered that day, before the payment)
    pa = paid_after.fillna("9999-12-31").astype(str)
    ok_window = (t_ >= opened) & (t_ <= V) & (paid_after.isna() | (pa > t_) | ((pa == t_) & (opened == t_))) \
        & (stop.isna() | (stop.fillna("9999-12-31").astype(str) >= t_))
    rep.check("the at-fault driver's insurer tenders once for an accident's underinsured motorist claims "
              "(claim_feature.other_insurer_payment_date): filled exactly when other_insurer_payment is, the same day on all "
              "of a claim's underinsured features, a business day by the valuation date, after the first of them opened and "
              "before the company's first loss payment on any of them (that day, on one paid the day it opened)",
              bool((td.notna() == uim["other_insurer_payment"].notna()).all()) and bool(same.all())
              and not feat.loc[feat["um_uim_type"] != "Underinsured", "other_insurer_payment_date"].notna().any()
              and bool(ok_window.all()) and bool(business_day(t_).all()),
              f"{len(uim):,} underinsured features on {uim['claim_id'].nunique():,} claims, {len(t_):,} claims tendered by the "
              f"valuation date")

    # ---- 5. an underinsured motorist reserve before the tender stays within the policy's own per-person limit and is not
    # held at the limit less a payment not yet known; from the tender on, within the limit less what that insurer paid
    if len(uim):
        r = loss[loss["claim_feature_id"].isin(uim["claim_feature_id"])].merge(
            uim[["claim_feature_id", "um_limit", "other_insurer_payment", "other_insurer_payment_date"]], on="claim_feature_id")
        pp = r["um_limit"].str.split("/").str[0].astype(float) * 1000
        net = pp - r["other_insurer_payment"].fillna(0.0)
        paid_by = np.array([lp[(lp["claim_feature_id"] == f) & (lp["payment_date"] <= d)]["amount"].sum()
                            for f, d in zip(r["claim_feature_id"], r["transaction_date"].astype(str))]) if len(r) else np.zeros(0)
        before = r["other_insurer_payment_date"].isna() | (r["transaction_date"].astype(str) < r["other_insurer_payment_date"].fillna("").astype(str))
        out = r["outstanding_reserve"].to_numpy() + paid_by
        within = np.where(before, out <= pp + cent, out <= net + cent)
        at_net = before & (net < pp) & (np.abs(out - net) < 0.01) & (r["outstanding_reserve"] > 0)
    else:
        within, at_net, before = np.ones(0, dtype=bool), np.zeros(0, dtype=bool), np.zeros(0, dtype=bool)
    rep.check("an underinsured motorist claim is reserved within the policy's own per-person limit until the at-fault "
              "driver's insurer tenders, and within that limit less what it paid from then on; no reserve before the "
              "tender sits at the limit less a payment not yet known",
              bool(np.all(within)) and not bool(np.any(at_net)),
              f"{len(within):,} reserve rows on underinsured features, {int(np.sum(before)):,} before the tender; "
              f"{int(np.sum(~within)):,} over the limit then known, {int(np.sum(at_net)):,} at the net limit before the tender")


def integrity_reinstatement(rep, t: dict, valuation) -> None:
    """Reinstatement after a cancellation for non-payment: the reinstatement reverses a non-payment cancellation of the
    same term, effective the same day, within the window; the term runs on; everything past due is paid the day of the
    reinstatement, with the fee; and no bill or billing notice goes out while the policy stands canceled."""
    dt = pd.to_datetime
    ledger, term, inv, con = t["premium_transaction"], t["policy_term"], t["billing_invoice"], t["customer_contact"]
    back = ledger[ledger["transaction_type"] == "Reinstatement"]
    can = ledger[(ledger["transaction_type"] == "Cancellation") & (ledger["change_reason"] == "Non-Payment")]
    m = back.merge(can, on=["policy_term_id", "effective_date"], suffixes=("", "_cancel"), how="left")
    days = (dt(m["processed_date"]) - dt(m["effective_date"])).dt.days
    stays = term.set_index("policy_term_id").reindex(m["policy_term_id"])
    later = stays["cancel_date"].isna().to_numpy() | (stays["cancel_date"].fillna("").to_numpy().astype(str) > m["effective_date"].to_numpy().astype(str))
    rep.check("a reinstatement reverses a cancellation for non-payment of the same term, effective the same day: it puts "
              "back the premium and the commission the cancellation returned, is processed 1 to 35 days later on a weekday, "
              "and the term is not canceled that day",
              len(m) == len(back) and bool(m["transaction_id_cancel"].notna().all())
              and bool(np.isclose(m["written_premium"], -m["written_premium_cancel"]).all())
              and bool(np.isclose(m["commission_amount"], -m["commission_amount_cancel"]).all())
              and bool((m["processed_date_cancel"] == m["effective_date"]).all())
              and bool(days.between(1, 35).all()) and bool((dt(m["processed_date"]).dt.dayofweek < 5).all()) and bool(later.all()),
              f"{len(back):,} reinstatements, {days.median() if len(days) else 0:.0f} days after the cancellation at the median")
    rep.band("cancellations for non-payment that are reinstated", len(back) / max(len(can), 1), (0.12, 0.35), "{:.1%}",
             key="reinstated share of non-payment cancellations")
    # billing: on the day of the reinstatement the bills past due are paid, one with the reinstatement fee; none is
    # issued, and no billing notice sent, while the policy stands canceled
    span = m[["policy_term_id", "policy_id", "effective_date", "processed_date"]]
    bills = inv.merge(span, on="policy_term_id")
    due = bills[(bills["due_date"] <= bills["processed_date"]) & (bills["due_date"] >= bills["effective_date"])]
    paid_then = bills[(bills["paid_date"] == bills["processed_date"]) & (bills["late_fee"] >= REINSTATEMENT_FEE)].groupby("policy_term_id").size()
    inside = (bills["issue_date"] >= bills["effective_date"]) & (bills["issue_date"] < bills["processed_date"])
    notes = con[con["purpose"].isin(["Past Due Notice", "Notice of Cancellation", "Policy Change Confirmation"])].merge(span, on="policy_id")
    quiet = (notes["contact_date"] >= notes["effective_date"]) & (notes["contact_date"] < notes["processed_date"])
    told = con[con["purpose"] == "Reinstatement Notice"].merge(span, on="policy_id")
    told = told[told["contact_date"] >= told["processed_date"]].groupby("policy_term_id").size()
    rep.check("a reinstated policy pays everything past due on the day it is reinstated, the missed bill with the "
              "reinstatement fee; no bill is issued and no past-due notice, notice of cancellation or change confirmation "
              "sent while it stands canceled; the customer is told of the reinstatement",
              bool((due["invoice_status"] == "Paid").all()) and bool((due["paid_date"] <= due["processed_date"]).all())
              and bool(paid_then.reindex(span["policy_term_id"]).fillna(0).ge(1).all())
              and not inside.any() and not quiet.any() and bool(told.reindex(span["policy_term_id"]).fillna(0).ge(1).all()),
              f"{len(due):,} bills due while canceled, {int(inside.sum()):,} issued and {int(quiet.sum()):,} notices sent in that time")
    # after the reinstatement the term's bills are paid as anyone's are: a bill paid more than 5 days late carries the
    # late fee, as on every other term (the reinstatement's fees are on the bills it paid, not on the rest of the term)
    after = bills[(bills["invoice_type"] == "Installment") & (bills["due_date"] > bills["processed_date"]) & bills["paid_date"].notna()]
    slow = (dt(after["paid_date"]) - dt(after["due_date"])).dt.days > 5
    others = inv[(inv["invoice_type"] == "Installment") & inv["paid_date"].notna() & ~inv["policy_term_id"].isin(span["policy_term_id"])]
    slow_other = (dt(others["paid_date"]) - dt(others["due_date"])).dt.days > 5
    rep.check("after a reinstatement the term is billed as any other: an instalment due after it and paid more than five "
              "days late carries a late fee",
              bool((after.loc[slow, "late_fee"] > 0).all()),
              f"{int(slow.sum()):,} paid late after a reinstatement, {int((after.loc[slow, 'late_fee'] > 0).sum()):,} with the fee "
              f"(other terms: {int((others.loc[slow_other, 'late_fee'] > 0).sum()):,} of {int(slow_other.sum()):,})")
    # a loss while the policy stood canceled is not paid before the reinstatement restores the cover (one before the
    # cancellation is paid as it would be anyway: it happened while covered)
    clm, pay = t["claim"], t["claim_payment"]
    lost = clm.merge(span, on="policy_term_id")
    lost = lost[(lost["loss_date"] >= lost["effective_date"]) & (lost["loss_date"] < lost["processed_date"])]
    early = pay.merge(lost[["claim_id", "processed_date"]], on="claim_id")
    early = early[early["payment_date"] < early["processed_date"]]
    rep.check("a loss while a policy stood canceled for non-payment is paid nothing before the policy is reinstated",
              len(early) == 0, f"{len(lost):,} such losses, {len(early):,} payments before the reinstatement")


def integrity_coverage_changes(rep, t: dict, valuation) -> None:
    """Mid-term coverage changes: an endorsement whose only reason is `Coverage Change` changes some coverage of the
    policy that day (a limit, a deductible, an add-on, collision or comprehensive) and nothing about its household."""
    dt = pd.to_datetime
    ledger, risk, term = t["premium_transaction"], t["exposure"], t["policy_term"]
    cc = ledger[(ledger["transaction_type"] == "Endorsement") & (ledger["change_reason"] == "Coverage Change")]
    cover = ["bi_limit", "pd_limit", "um_limit", "med_pay_limit", "collision_deductible", "comprehensive_deductible",
             "full_glass_coverage", "rental_reimbursement", "towing_and_labor"]
    cover = [c for c in cover if c in risk.columns]
    rows = risk[risk["policy_term_id"].isin(cc["policy_term_id"])].copy()
    rows[cover] = rows[cover].fillna("").astype(str)
    after = rows.merge(cc[["policy_term_id", "effective_date"]], left_on=["policy_term_id", "coverage_start_date"],
                       right_on=["policy_term_id", "effective_date"])
    before = rows.merge(cc[["policy_term_id", "effective_date"]], left_on=["policy_term_id", "coverage_end_date"],
                        right_on=["policy_term_id", "effective_date"])
    both = after.merge(before, on=["policy_term_id", "effective_date", "insured_vehicle_id"], suffixes=("", "_before"))
    moved = pd.concat([both[c] != both[c + "_before"] for c in cover], axis=1).any(axis=1)
    changed = moved.groupby([both["policy_term_id"], both["effective_date"]]).any()
    same = ((both["driver_id"] == both["driver_id_before"]) & (both["location_id"] == both["location_id_before"]))
    first = dt(t["exposure"]["coverage_start_date"]).min()            # the first day of the extract
    s, e = dt(term["effective_date"]).clip(lower=first), dt(term["cancel_date"].fillna(term["expiration_date"])).clip(upper=pd.Timestamp(valuation))
    years = ((e - s).dt.days.clip(lower=0) / 365.25).sum()
    rep.check("an endorsement for a coverage change alone changes a limit, a deductible or a coverage of the policy that "
              "day, with the same drivers at the same address", len(changed) == len(cc.drop_duplicates(["policy_term_id", "effective_date"]))
              and bool(changed.all()) and bool(same.all()),
              f"{len(cc):,} such endorsements, {int((~changed).sum()):,} changing no coverage")
    rep.band("coverage-change endorsements per 100 policy-years", 100 * len(cc) / max(years, 1), (3.0, 6.5), "{:.1f}",
             key="coverage changes per 100 policy-years")


def calibration_work_changes(rep, t: dict) -> None:
    """First jobs and retirement: at a renewal, a car whose main driver and address are unchanged can go from commute
    to pleasure use (its driver has retired) or the other way (a first job); the retirements are people in their
    sixties."""
    risk = t["exposure"]
    e0 = risk[risk["endorsement_number"] == 0].sort_values(["insured_vehicle_id", "coverage_start_date"])
    prev = e0.groupby("insured_vehicle_id")[["rated_primary_use", "driver_id", "location_id"]].shift()
    same = prev["rated_primary_use"].notna() & (prev["driver_id"] == e0["driver_id"]) & (prev["location_id"] == e0["location_id"])
    stop = same & (prev["rated_primary_use"] == "Commute") & (e0["rated_primary_use"] == "Pleasure")
    start = same & (prev["rated_primary_use"] == "Pleasure") & (e0["rated_primary_use"] == "Commute")
    if stop.sum() >= 20:
        rep.band("median age of the main driver when a car goes from commute to pleasure use at a renewal (retirement)",
                 float(e0.loc[stop, "rated_driver_age"].median()), (58, 69), "{:.0f}", key="median age at retirement")
    rep.check("at renewals some cars go from commute to pleasure use and others the other way, their driver and address "
              "unchanged (retirements and first jobs)", bool(stop.any()) and bool(start.any()),
              f"{int(stop.sum()):,} to pleasure, {int(start.sum()):,} to commute, of {int(same.sum()):,} renewals of a car")


def integrity_account_changes(rep, t: dict, valuation) -> None:
    """The account over time: a policy's company and payment plan are those of its last term; a term's first rows carry
    the paid-in-full discount exactly on that plan; the score changes only between terms; a policy changes company one
    step at a time."""
    term, pol, risk = t["policy_term"], t["policy"], t["exposure"]
    tt = term.sort_values(["policy_id", "term_number"])
    last = tt.groupby("policy_id").tail(1).set_index("policy_id").reindex(pol["policy_id"])
    same_score = (pol["insurance_score"].to_numpy() == last["insurance_score"].to_numpy()) \
        | (pol["insurance_score"].isna().to_numpy() & last["insurance_score"].isna().to_numpy())
    rep.check("a policy's company, payment plan and insurance score are its last term's (a score ordered for a renewal "
              "not taken, or not yet in effect, was never rated on)",
              bool((pol["company_id"].to_numpy() == last["company_id"].to_numpy()).all())
              and bool((pol["payment_plan"].to_numpy() == last["payment_plan"].to_numpy()).all()) and bool(same_score.all()))
    plan = term.set_index("policy_term_id")["payment_plan"].reindex(risk["policy_term_id"]).to_numpy()
    rep.check("every exposure row has the paid-in-full discount exactly when its term is on the paid-in-full plan",
              bool(((risk["paid_in_full_discount"] == "Y").to_numpy() == (plan == "Paid in Full")).all()))
    prev = tt.groupby("policy_id")[["company_id", "payment_plan", "insurance_score"]].shift()
    renewal = prev["company_id"].notna()
    step = (tt["company_id"] - prev["company_id"])[renewal]
    scored = renewal & tt["insurance_score"].notna() & prev["insurance_score"].notna()
    moved = (tt["insurance_score"] - prev["insurance_score"])[scored]
    rep.check("a renewal moves a policy at most one company up or down, a household keeps having a score or not, and a "
              "score ordered again moves by less than 100 points",
              bool(step.abs().le(1).all()) and bool((tt["insurance_score"].isna() == prev["insurance_score"].isna())[renewal].all())
              and bool(moved.abs().lt(100).all()),
              f"{int(renewal.sum()):,} renewals: {int((step != 0).sum()):,} change company, {int((moved != 0).sum()):,} a new score")
    if renewal.sum() >= 5_000:
        rep.band("renewals on another payment plan than the term before", float((tt["payment_plan"] != prev["payment_plan"])[renewal].mean()),
                 (0.010, 0.045), "{:.1%}", key="payment plan changes at renewal")
        rep.band("renewals written in another of the group's companies", float((step != 0).mean()), (0.010, 0.050), "{:.1%}",
                 key="company changes at renewal")
        rep.band("renewals rated on a newly ordered score, of those with a score", float((moved != 0).mean()), (0.15, 0.45), "{:.1%}",
                 key="score reordered at renewal")


# ICD-10-CM codes the claim files use, by injury type (one regular expression each; [12] is the side, right or left),
# written out here independently of the generator's list (autoins/claim_files.py). All are codes of the injury chapter
# for the initial encounter (seventh character A).
DIAGNOSIS_CODES = {
    "Soft Tissue": r"S13\.4XXA|S16\.1XXA|S39\.012A|S33\.5XXA|S23\.3XXA|S29\.012A|S43\.40[12]A|S46\.91[12]A|S83\.9[12]XA|"
                   r"S63\.50[12]A|S93\.40[12]A|S20\.21[12]A|S80\.0[12]XA|S40\.01[12]A|S30\.0XXA",
    "Laceration": r"S01\.01XA|S01\.81XA|S01\.41[12]A|S01\.511A|S51\.81[12]A|S61\.41[12]A|S81\.81[12]A|S81\.01[12]A|S41\.11[12]A",
    "Fracture": r"S42\.00[12]A|S22\.3[12]XA|S22\.4[12]XA|S22\.20XA|S52\.50[12]A|S62\.10[12]A|S82\.20[12]A|S82\.6[12]XA|"
                r"S72\.00[12]A|S72\.30[12]A|S32\.89XA|S02\.2XXA|S42\.20[12]A|S92\.30[12]A",
    "Head or Spinal Injury": r"S06\.0X1A|S06\.2X1A|S06\.5X0A|S06\.6X0A|S06\.330A|S02\.0XXA|S13\.0XXA|S33\.0XXA|S12\.9XXA|"
                             r"S22\.009A|S32\.009A|S14\.109A|S24\.109A|S34\.109A",
    "Fatality": r"S06\.2X7A|S06\.5X7A|S14\.101A|S25\.00XA|S26\.90XA|S36\.116A|T07\.XXXA",
}
INJURY_SEVERITY = list(DIAGNOSIS_CODES)                 # least to most severe
# The body regions of ICD-10-CM's injury chapter, by a code's first two characters (S0 head, S1 neck, S2 thorax, S3
# abdomen, lower back and pelvis, S4 shoulder and upper arm, S5 elbow and forearm, S6 wrist and hand, S7 hip and
# thigh, S8 knee and lower leg, which takes in ankle fractures, S9 ankle and foot, T07 multiple regions), and the
# body parts the data may name for each
BODY_REGIONS = {"S0": {"Head", "Face"}, "S1": {"Neck"}, "S2": {"Chest", "Upper Back"}, "S3": {"Lower Back", "Pelvis", "Abdomen"},
                "S4": {"Shoulder", "Upper Arm"}, "S5": {"Forearm"}, "S6": {"Wrist", "Hand"}, "S7": {"Hip", "Thigh"},
                "S8": {"Knee", "Lower Leg", "Ankle"}, "S9": {"Ankle", "Foot"}, "T0": {"Multiple Body Parts"}}
ASSIGNMENT_REASONS = ["New Claim", "Desk Vacant", "Desk Filled", "Supervisor Change", "Transferred"]
SIU_REASONS = ["Vehicle Theft", "Late Report", "Injury Claim", "Other Indicators"]
SIU_UNPAID_OUTCOMES = ["Claim Denied", "Claim Withdrawn", "Referred to Prosecution"]     # only where nothing was paid
SIU_OUTCOMES = SIU_UNPAID_OUTCOMES + ["Partial Denial", "No Fraud Found"]
SIU_LATE_REPORT_DAYS = 30
CLAIMANT_MIN_AGE, CLAIMANT_MAX_AGE = 16, 90     # completed years at a claimant's first accident here (payments.CLAIMANT_AGE_BANDS)
REPEAT_CLAIMANT_MIN_GAP_DAYS = 180      # a claimant's two accidents are at least this far apart


def next_business_day(dates) -> np.ndarray:
    """The first business day after each date (YYYY-MM-DD text), as text (business_day)."""
    d = pd.to_datetime(pd.Series(np.asarray(dates))).reset_index(drop=True) + pd.Timedelta(days=1)
    for _ in range(8):                  # no run of closed days is longer than a holiday weekend
        d = d.where(pd.Series(business_day(d), dtype=bool), d + pd.Timedelta(days=1))
    return d.dt.strftime("%Y-%m-%d").to_numpy()


def on_or_after_business_day(dates) -> np.ndarray:
    """Each date (YYYY-MM-DD text) if it is a business day, else the next one, as text (business_day)."""
    d = pd.Series(np.asarray(dates, dtype=object)).reset_index(drop=True)
    if d.empty:
        return np.array([], dtype=object)
    return np.where(business_day(d), d.to_numpy(), next_business_day(d))


def business_days_after(dates, k: int) -> np.ndarray:
    """The k-th business day after each date (a closed day counts from the business day after it), as text."""
    d = on_or_after_business_day(dates)
    for _ in range(k):
        d = next_business_day(d) if len(d) else d
    return d


def notice_on_file_by(dates) -> np.ndarray:
    """The latest day a notice made on each date (YYYY-MM-DD text) is on file, as text: the day itself if it is a
    business day; a notice at a weekend or on a holiday is taken on the next business day or the one after."""
    d = pd.Series(np.asarray(dates, dtype=object)).reset_index(drop=True)
    if d.empty:
        return np.array([], dtype=object)
    return np.where(business_day(d), d.to_numpy(), next_business_day(next_business_day(d)))


def settlement_amounts(pay: pd.DataFrame) -> np.ndarray:
    """The amount each payment's approval is tested on: a feature's loss payments of one day (voids aside: the legs of a
    settlement, a lender's payoff and the owner's balance, with anything else paid on the feature that day) are one
    approval, on their total; any other row on its own amount."""
    loss = ((pay["payment_type"] == "Loss") & (pay["transaction_type"] != "Void")).to_numpy()
    total = pay["amount"].where(loss, 0.0).groupby([pay["claim_feature_id"], pay["payment_date"]]).transform("sum").to_numpy()
    return np.where(loss, total, pay["amount"].abs().to_numpy())


def integrity_claim_files(rep, t: dict, valuation) -> None:
    """The claim files agree with the records they are kept about: each claim's handling history with the desk roster
    (the staff file, the claim's adjuster and who approved its payments), each feature's status history with its
    dates and status, the special investigations files with the referral, the staff and what the claim paid, the
    diagnoses with the injury types, and the claimants and their attorneys with the features and the payments."""
    clm, feat, pay, emp, vend = t["claim"], t["claim_feature"], t["claim_payment"], t["employee"], t["vendor"]
    asg, hist, siu, people = t["claim_assignment"], t["claim_status_history"], t["siu_referral"], t["claimant"]
    V = str(np.datetime64(valuation, "D"))
    never = "9999-12-31"
    e, c, f = emp.set_index("employee_id"), clm.set_index("claim_id"), feat.set_index("claim_feature_id")

    # ---- handling history: one unbroken chain per claim, ending with the claim's adjuster
    a = asg.sort_values(["claim_id", "assigned_date", "assignment_id"], kind="stable").reset_index(drop=True)
    first = (a["claim_id"] != a["claim_id"].shift()).to_numpy()
    last = (a["claim_id"] != a["claim_id"].shift(-1)).to_numpy()
    start, end = a["assigned_date"].to_numpy(), a["end_date"].fillna("").to_numpy()
    following = np.r_[start[1:], [""]]
    closed_on = c["close_date"].reindex(a["claim_id"]).fillna("").to_numpy()
    chain = (asg["assignment_id"].is_unique and set(a["claim_id"]) == set(clm["claim_id"])
             and (start[first] == c["report_date"].reindex(a["claim_id"]).to_numpy()[first]).all()
             and (end[~last] == following[~last]).all() and (end[~last] > start[~last]).all()
             and (end[last] == closed_on[last]).all() and (start <= V).all() and (end <= V).all())
    rep.check("each claim's assignments run without a gap from its report date to its close date (the last still "
              "running on an open claim), none dated after the valuation date",
              bool(chain), f"{len(a):,} assignments on {a['claim_id'].nunique():,} claims, {int((~first).sum()):,} of them "
                           f"reassignments on {a.loc[~first, 'claim_id'].nunique():,} claims")
    rep.check("the last assignment of each claim is the claim's adjuster",
              bool((a["employee_id"].to_numpy()[last] == c["adjuster_id"].reindex(a["claim_id"]).to_numpy()[last]).all()))
    who = e.reindex(a["employee_id"])
    left = who["termination_date"].fillna(never).to_numpy()
    until = np.where(end == "", "9999-12-30", end)                # a running assignment needs someone still employed
    title = who["job_title"].fillna("").to_numpy()
    # the office holding the claim: a transfer to another office's desk starts a new leg of the file. The last leg is at
    # the claim's office (claim_office_id), each earlier one at one office of its own, another than the next leg's
    transferred = a["reason"].to_numpy() == "Transferred"
    leg = pd.Series(transferred.astype(int)).groupby(a["claim_id"].to_numpy()).cumsum().to_numpy()
    final_leg = leg == pd.Series(leg).groupby(a["claim_id"].to_numpy()).transform("max").to_numpy()
    office = who["claim_office_id"].to_numpy(dtype=float)               # (blank for the claims manager)
    manager = title == "Claims Manager"
    home = np.where(final_leg, office == c["claim_office_id"].reindex(a["claim_id"]).to_numpy(), True) | manager
    per_leg = pd.DataFrame(dict(claim=a["claim_id"].to_numpy(), leg=leg, office=office))[~manager] \
        .groupby(["claim", "leg"])["office"].agg(["nunique", "first"]).reset_index()
    same_claim = per_leg["claim"].to_numpy()[1:] == per_leg["claim"].to_numpy()[:-1]
    moved_on = per_leg["first"].to_numpy()[1:] != per_leg["first"].to_numpy()[:-1]
    legs_ok = bool((per_leg["nunique"] <= 1).all() and moved_on[same_claim].all())
    rep.check("everyone was employed over the whole of each assignment, at the claim's office (or as claims manager)",
              bool((who["hire_date"].fillna(never).to_numpy() <= start).all() and np.where(last, until < left, until <= left).all()
                   and home.all() and legs_ok),
              f"held by {pd.Series(title).value_counts().to_dict()}; {int(transferred.sum()):,} transfers to another office, "
              f"the earlier assignments at the office the claim was then with")
    adjuster = pd.Series(title).str.contains("Adjuster").to_numpy()
    # (a transfer is checked in integrity_audit_v1118_claims: on the day the claim's injury feature opened or its car
    # was found a total loss)
    expected = np.where(first, "New Claim", np.where(transferred, "Transferred", np.where(adjuster, "Desk Filled",
                        np.where(np.r_[False, adjuster[:-1]], "Desk Vacant", "Supervisor Change"))))
    moved = a.loc[~first, "assigned_date"]
    rep.check("an assignment's reason is what happened (the claim was new, its adjuster left and a supervisor or the "
              "manager covers the desk, a new adjuster took the desk, or the person covering changed), and files change "
              "hands on business days",
              bool((a["reason"].to_numpy() == expected).all() and a["reason"].isin(ASSIGNMENT_REASONS).all()
                   and business_day(moved).all()), f"{a['reason'].value_counts().to_dict()}")
    # the handler in force on a payment's date approves it when it is within their authority, and someone else when not
    # (a feature's loss payments of one day, the legs of a settlement, are one approval: on their total)
    p = pay[["claim_id", "payment_date", "amount", "approved_by_employee_id"]].assign(
        day=pd.to_datetime(pay["payment_date"]), approval=settlement_amounts(pay))
    held = a[["claim_id", "employee_id"]].assign(day=pd.to_datetime(a["assigned_date"]))
    m = pd.merge_asof(p.sort_values("day", kind="stable"), held.sort_values("day", kind="stable"), on="day", by="claim_id")
    # (a recovery banked after the claim closed is approved by whoever holds the desk then: the history ends at the close)
    during = (m["payment_date"].to_numpy() <= c["close_date"].reindex(m["claim_id"]).fillna(never).to_numpy())
    h = m[during & m["employee_id"].notna().to_numpy()].astype({"employee_id": "int64"})
    within = h["approval"].to_numpy() <= e["payment_authority"].reindex(h["employee_id"]).to_numpy()
    by_handler = h["approved_by_employee_id"].to_numpy() == h["employee_id"].to_numpy()
    rep.check("the assignment in force on a payment's date is the handler the approval went by (they approve what is "
              "within their authority, and someone above them the rest)",
              bool(len(h) == during.sum() and (by_handler == within).all()),
              f"{len(h):,} payments up to the claim's close, {within.mean() if len(h) else 0:.1%} approved by the handler; "
              f"{int((~during).sum()):,} later ones (recoveries after the close) not compared")

    # ---- status history: Open, Closed, Reopened, Closed, as far as the feature has come
    s = hist.sort_values(["claim_feature_id", "status_date", "status_id"], kind="stable").reset_index(drop=True)
    k = s.groupby("claim_feature_id").cumcount().to_numpy()
    steps = np.array(["Open", "Closed", "Reopened", "Closed"])
    order = (k < 4).all() and (s["status"].to_numpy() == steps[np.minimum(k, 3)]).all() \
        and (s["status_date"] > s.groupby("claim_feature_id")["status_date"].shift().fillna("")).all()
    at = lambda step: s[k == step].set_index("claim_feature_id")["status_date"].reindex(feat["claim_feature_id"]).fillna("").to_numpy()
    rows = s.groupby("claim_feature_id").size().reindex(feat["claim_feature_id"]).fillna(0).to_numpy()
    status, again = feat["feature_status"].to_numpy(), feat["reopen_date"].notna().to_numpy()
    want = np.where(status == "Open", 1, np.where(status == "Reopened", 3, np.where(again, 4, 2)))
    latest = np.where(rows == 4, at(3), at(1))                    # the feature's latest close
    agrees = ((rows == want).all() and (at(0) == feat["open_date"].to_numpy()).all()
              and (at(2) == feat["reopen_date"].fillna("").to_numpy()).all()
              and (latest[status == "Closed"] == feat["close_date"].fillna("").to_numpy()[status == "Closed"]).all()
              and (s["claim_id"].to_numpy() == f["claim_id"].reindex(s["claim_feature_id"]).to_numpy()).all())
    rep.check("each feature's status history is its open date, its closes and its reopening in order, ends in its "
              "status, and holds nothing after the valuation date; files are closed and reopened on business days",
              bool(hist["status_id"].is_unique and order and agrees and (s["status_date"] <= V).all()
                   and business_day(s.loc[k > 0, "status_date"]).all()),
              f"{len(s):,} status changes: {s['status'].value_counts().to_dict()}; "
              f"{int((rows == 4).sum()):,} features reopened and closed again, {int((status == 'Reopened').sum()):,} reopened and still open")
    res = t["claim_reserve_transaction"]
    released = res.loc[res["transaction_type"] == "Close", ["claim_feature_id", "transaction_date"]].drop_duplicates()
    closes = s.loc[s["status"] == "Closed", ["claim_feature_id", "status_date"]]
    met = released.merge(closes, left_on=["claim_feature_id", "transaction_date"], right_on=["claim_feature_id", "status_date"], how="left")
    rep.check("every reserve released at a close is released on a day the status history shows the feature closing",
              bool(met["status_date"].notna().all()), f"{len(released):,} closes with a reserve to release")

    # ---- special investigations: one file per referral, a working investigator, an outcome the claim bears out
    u = siu.merge(clm[["claim_id", "siu_referral_date", "report_date", "loss_date", "cause_of_loss", "claim_status"]],
                  on="claim_id", how="left")
    rep.check("every claim with a referral date has one special investigations file, opened on that date",
              bool(siu["siu_referral_id"].is_unique and siu["claim_id"].is_unique
                   and set(siu["claim_id"]) == set(clm.loc[clm["siu_referral_date"].notna(), "claim_id"])
                   and (u["referral_date"] == u["siu_referral_date"]).all()), f"{len(siu):,} files")
    inv = e.reindex(u["investigator_employee_id"])
    referred = u["referral_date"].to_numpy()
    after = next_business_day(referred) if len(u) else np.array([], dtype=object)
    leaves = inv["termination_date"].fillna(never).to_numpy()
    role = inv["job_title"].fillna("").to_numpy()
    unit = emp[emp["job_title"] == "SIU Investigator"]
    # (someone on their last working day takes no new file; the claims manager, to whom the unit reports, only while
    # no investigator is at work on the referral day and the next business day)
    staffed = np.array([bool(((unit["hire_date"] <= d) & (unit["termination_date"].fillna(never) > n)).any())
                        for d, n in zip(referred, after)], dtype=bool)
    # (the file shows whoever holds it when it closes, or at the valuation date: one taken on the referral day, or
    # handed over by an investigator who left while it was open)
    hired = inv["hire_date"].fillna(never).to_numpy()
    gone = emp.loc[emp["job_title"].isin(["SIU Investigator", "Claims Manager"]), "termination_date"].dropna().to_numpy()
    until = u["closed_date"].fillna(str(V)).to_numpy()
    handed = np.array([bool(((gone > d) & (gone <= c)).any()) for d, c in zip(referred, until)], dtype=bool)
    rep.check("each file's investigator is an SIU investigator at work on the referral day and the next business day, "
              "or one it was handed to when its investigator left; the claims manager takes a file only while both SIU "
              "desks are vacant",
              bool((((hired <= referred) & (after < leaves)) | (handed & (hired <= until))).all()
                   and (((role == "SIU Investigator") & staffed) | ((role == "Claims Manager") & ~staffed) | handed).all()),
              f"{pd.Series(role).value_counts().to_dict()}; {u['investigator_employee_id'].nunique():,} people, "
              f"{int(handed.sum()):,} files whose unit lost someone while they were open")
    done = u["closed_date"].notna().to_numpy()
    shut = u["closed_date"].fillna("9999-12-30").to_numpy()
    rep.check("a file is closed after its referral, on a business day by the valuation date and while its investigator "
              "is employed (who is still employed if it is open); it has an outcome exactly when it is closed",
              bool((shut[done] > referred[done]).all() and (shut[done] <= V).all() and business_day(u.loc[done, "closed_date"]).all()
                   and (shut < leaves).all() and (u["outcome"].notna().to_numpy() == done).all()
                   and u["outcome"].dropna().isin(SIU_OUTCOMES).all()),
              f"{int(done.sum()):,} closed, {int((~done).sum()):,} open; outcomes {u['outcome'].value_counts().to_dict()}")
    hurt = feat[feat["coverage_code"].isin(["BI", "UM", "MED"])].merge(siu[["claim_id", "referral_date"]], on="claim_id")
    hurt = set(hurt.loc[hurt["open_date"] <= hurt["referral_date"], "claim_id"])
    lag = (pd.to_datetime(u["report_date"]) - pd.to_datetime(u["loss_date"])).dt.days
    why = u["referral_reason"]
    rep.check("a referral's reason is a signal the claim shows (a stolen car, a report more than 30 days after the loss, "
              "or an injury or medical payments feature opened by the referral)",
              bool(why.isin(SIU_REASONS).all() and (u.loc[why == "Vehicle Theft", "cause_of_loss"] == "THEFT_TOTAL").all()
                   and (lag[why == "Late Report"] > SIU_LATE_REPORT_DAYS).all() and u.loc[why == "Injury Claim", "claim_id"].isin(hurt).all()),
              f"{why.value_counts().to_dict()}")
    # what the claim showed on the day its file closed: each feature's latest status by then (claim_status_history, in
    # date and id order) and the loss it had paid by then (positive loss payments; a cheque's void, reissue or
    # remittance moves a cheque, not a loss). A later feature, payment or reopening does not change a decision made
    shut_on = u.loc[done, ["claim_id", "closed_date"]]
    st = hist.merge(shut_on, on="claim_id")
    st = st[st["status_date"] <= st["closed_date"]].sort_values(["claim_feature_id", "status_date", "status_id"], kind="stable")
    st = st.groupby("claim_feature_id").tail(1)
    lp = pay[(pay["payment_type"] == "Loss") & (pay["amount"] > 0)
             & ~pay["transaction_type"].isin(["Void", "Reissue", "Unclaimed Property Remittance"])]
    first_paid = lp.groupby("claim_feature_id")["payment_date"].min()
    st = st.assign(paid=first_paid.reindex(st["claim_feature_id"]).fillna("9999-12-31").to_numpy() <= st["closed_date"].to_numpy())
    st = st.assign(open_=st["status"] != "Closed", unpaid=(st["status"] == "Closed") & ~st["paid"])
    by = st.groupby("claim_id")[["paid", "open_", "unpaid"]].any()
    then = by.reindex(u["claim_id"]).fillna(False).astype(bool)
    known = u["claim_id"].isin(by.index).to_numpy()
    nothing = known & ~then["paid"].to_numpy() & ~then["open_"].to_numpy()
    denied = u["outcome"].isin(SIU_UNPAID_OUTCOMES).to_numpy()
    partly = (u["outcome"] == "Partial Denial").to_numpy()
    rep.check("an investigation's outcome agrees with what the claim showed on the day its file closed (a denial, a "
              "withdrawal or a referral to the prosecutor only on a claim then standing closed with no loss paid, a "
              "partial denial only where a feature then stood closed unpaid beside one that had paid)",
              bool(nothing[denied].all() and (then["paid"].to_numpy() & then["unpaid"].to_numpy())[partly].all()),
              f"{int(denied.sum()):,} denied or withdrawn of {int((nothing & done).sum()):,} files closed on claims then closed "
              f"with nothing paid; {int(partly.sum()):,} partial denials")

    # ---- diagnoses: on injury and medical payments features, one per person, of the injury type's kind
    injury = feat["coverage_code"].isin(["BI", "UM", "MED"])
    x = feat[injury]
    person = [x["claim_id"], x["claimant_number"]]
    rank = x["injury_type"].map({kind: i for i, kind in enumerate(INJURY_SEVERITY)})
    worst = rank.groupby(person).transform("max")                  # a person's most severe type on the claim
    codes = x["diagnosis_code"].fillna("").astype(str)
    listed = all(codes[worst == i].str.fullmatch(DIAGNOSIS_CODES[kind]).all() for i, kind in enumerate(INJURY_SEVERITY))
    region = np.array([part in BODY_REGIONS.get(code[:2], ()) for code, part in zip(codes, x["body_part"].fillna(""))], dtype=bool)
    per_person = x.groupby(["claim_id", "claimant_number"])["diagnosis_code"].nunique()
    mixed = rank.groupby(person).nunique()
    rep.check("injury and medical payments features, and only they, carry an ICD-10-CM diagnosis, a listed code of the "
              "person's injury type (the most severe, where their features differ), the same on each of the person's "
              "features on the claim, with a body part in the code's body region",
              bool((feat["diagnosis_code"].notna() == injury).all() and (feat["body_part"].notna() == injury).all()
                   and rank.notna().all() and listed and region.all() and (per_person <= 1).all()),
              f"{len(x):,} features of {len(per_person):,} injured people, {x['diagnosis_code'].nunique():,} codes; "
              f"{int((mixed > 1).sum()):,} people with features of different types")

    # ---- claimants: the people outside the policy, the same person wherever they claim
    outside = feat["coverage_code"].isin(["BI", "PD"]) | ((feat["coverage_code"] == "UM") & feat["injured_driver_id"].isna()
                                                           & (feat["claimant_number"] > 1))
    has = feat["claimant_id"].notna()
    cf = feat[has].astype({"claimant_id": "int64"})
    hurt = cf[cf["coverage_code"].isin(["BI", "UM"])]
    numbered = hurt.drop_duplicates(["claim_id", "claimant_number", "claimant_id"])
    # the owner of the other property is the other driver: the claim's first bodily injury claimant, when it has one
    first_bi = cf[cf["coverage_code"] == "BI"].sort_values(["claim_id", "claimant_number"], kind="stable").groupby("claim_id")["claimant_id"].first()
    owner = cf[(cf["coverage_code"] == "PD") & cf["claim_id"].isin(first_bi.index)]
    rep.check("bodily injury and property damage liability features, and uninsured motorist features of occupants who "
              "are not listed drivers, name a claimant, and no other feature does; one claimant number on a claim is "
              "one claimant, two numbers two; the owner of the other property is the claim's first bodily injury claimant",
              bool((has == outside).all() and people["claimant_id"].is_unique and set(cf["claimant_id"]) == set(people["claimant_id"])
                   and not numbered.duplicated(["claim_id", "claimant_number"]).any()
                   and not numbered.duplicated(["claim_id", "claimant_id"]).any()
                   and (owner["claimant_id"].to_numpy() == first_bi.reindex(owner["claim_id"]).to_numpy()).all()),
              f"{len(people):,} claimants on {int(has.sum()):,} features ({cf['coverage_code'].value_counts().to_dict()})")
    named = pay[pay["payee_type"].isin(["Claimant", "Claimant and Attorney"])].merge(
        feat[["claim_feature_id", "claimant_id"]], on="claim_feature_id", how="left")
    who = people.set_index("claimant_id").reindex(named["claimant_id"])
    name = (who["first_name"].fillna("?") + " " + who["last_name"].fillna("?")).to_numpy()
    firm = vend.set_index("vendor_id")["vendor_name"].reindex(named["vendor_id"]).fillna("").to_numpy()
    printed = named["payee_name"].str.removeprefix("Estate of ").to_numpy()
    rep.check("a payment to a claimant, alone or jointly with their attorney, is made out in the claimant's name (their "
              "estate's, for someone killed) and, jointly, the law firm's",
              bool((printed == np.where(named["payee_type"] == "Claimant and Attorney", name + " and " + firm, name)).all()),
              f"{len(named):,} payments naming {named['claimant_id'].nunique():,} claimants")
    on = cf.drop_duplicates(["claimant_id", "claim_id"]).merge(clm[["claim_id", "policy_id", "loss_date"]], on="claim_id")
    g = on.groupby("claimant_id")
    count = g.size()
    killed = cf.loc[cf["injury_type"] == "Fatality", ["claimant_id", "claim_id"]].merge(clm[["claim_id", "loss_date"]], on="claim_id")
    apart = (pd.to_datetime(g["loss_date"].max()) - pd.to_datetime(g["loss_date"].min())).dt.days
    rep.check("a claimant on more than one claim claims against different policies in accidents at least six months "
              "apart, on no more than two claims, and is never someone killed in the earlier one",
              bool((g["policy_id"].nunique() == count).all() and (apart[count > 1] >= REPEAT_CLAIMANT_MIN_GAP_DAYS).all()
                   and (count <= 2).all()
                   and (killed["loss_date"].to_numpy() == g["loss_date"].max().reindex(killed["claimant_id"]).to_numpy()).all()),
              f"{int((count > 1).sum()):,} of {len(count):,} claimants on two claims ({(count > 1).mean():.2%})")
    first_loss = g["loss_date"].min().reindex(people["claimant_id"])
    age = completed_age(first_loss.fillna(V), people["date_of_birth"])
    known = (first_loss >= "2021-01-01").to_numpy()               # (a warm-up before 2021 could reach back past a 16th birthday)
    rep.check("every claimant has a name, a sex, a ZIP code of the area and a date of birth at least 16 and at most "
              "90 years before their first accident here (an age drawn the same way in every year, not a fixed range "
              "of birth years)",
              bool(people[["first_name", "last_name"]].notna().all().all() and people["gender"].isin(["M", "F"]).all()
                   and people["zip_code"].isin(t["location"]["zip_code"]).all()
                   and (age[known] >= CLAIMANT_MIN_AGE).all() and (age <= CLAIMANT_MAX_AGE).all()),
              f"aged {age.min()} to {age.max()} at their first accident; {people['gender'].value_counts().to_dict()}" if len(people) else "none")
    firms = feat["attorney_vendor_id"]
    joint = pay[pay["payee_type"].isin(["Claimant and Attorney", "Insured and Attorney"])]
    acting = feat[firms.notna()].groupby(["claim_id", "claimant_number"])["attorney_vendor_id"].nunique()
    rep.check("a feature names a law firm exactly when its claimant is represented, a plaintiff firm, the one on the "
              "feature's joint payments, and one firm for a person on a claim",
              bool((firms.notna() == feat["attorney_date"].notna()).all()
                   and (vend.set_index("vendor_id")["vendor_type"].reindex(firms.dropna().astype("int64")) == "Plaintiff Law Firm").all()
                   and (joint["vendor_id"].to_numpy() == f["attorney_vendor_id"].reindex(joint["claim_feature_id"]).to_numpy()).all()
                   and (acting <= 1).all()),
              f"{int(firms.notna().sum()):,} represented features, {firms.nunique():,} firms; {len(joint):,} joint payments")


def integrity_agency_terminations(rep, t: dict, valuation) -> None:
    """A terminated agency gives no quote and writes no policy from its termination date; the date is a weekday after
    its appointment and by the valuation date; the direct units are never terminated."""
    ag, pol, q = t["agency"], t["policy"], t["quote"]
    if "termination_date" not in ag:
        return
    gone = ag[ag["termination_date"].notna()]
    ended = gone.set_index("agency_id")["termination_date"]
    wrote = pol[pol["agency_id"].isin(ended.index)]
    late_pol = wrote["original_inception_date"].to_numpy().astype(str) >= ended.reindex(wrote["agency_id"]).to_numpy().astype(str)
    quoted = q[q["agency_id"].isin(ended.index)]
    late_q = quoted["quote_date"].to_numpy().astype(str) >= ended.reindex(quoted["agency_id"]).to_numpy().astype(str)
    when = pd.to_datetime(gone["termination_date"])
    rep.check("a terminated agency gives no quote and writes no new policy from its termination date, a weekday after its "
              "appointment and by the valuation date; the direct units are never terminated",
              not late_pol.any() and not late_q.any() and bool((when.dt.dayofweek < 5).all())
              and bool((gone["termination_date"] > gone["appointment_date"]).all()) and bool((when <= pd.Timestamp(valuation)).all())
              and bool((gone["channel"] != "Direct").all()),
              f"{len(gone):,} of {len(ag):,} agencies terminated; they wrote {len(wrote):,} policies before, {int(late_pol.sum()):,} after")


def integrity_claim_economics(rep, t: dict, valuation) -> None:
    """The share of fault, the deductible and the repair shop, as they show in the records.

    Comparative fault (735 ILCS 5/2-1116: a party more than 50% at fault recovers nothing, anyone else's damages are
    reduced by their own share): liability is paid only where the insured is at least half at fault; subrogation is
    recovered only where the insured is not more than half at fault, and for no more than the other party's share of
    what was paid (for collision: the payment net of salvage, plus the deductible, which is part of the demand).
    The deductible (215 ILCS 5/143b): a collision feature that recovers by subrogation passes the insured's
    deductible on, in the share recovered, the day the recovery is banked. The recovery is recorded gross.
    The repair shop: a car has no driving loss while a paid repair keeps it in the shop. The days are not published;
    the checks use what is: at least the day after the loss, and at least as many days as the rental paid on the
    claim costs at the daily limit."""
    dt = pd.to_datetime
    clm, feat, pay, risk = t["claim"], t["claim_feature"], t["claim_payment"], t["exposure"]
    cent = 0.005
    f = feat.merge(clm[["claim_id", "exposure_id", "insured_vehicle_id", "loss_date", "cause_of_loss", "insured_fault_pct"]],
                   on="claim_id").merge(risk[["exposure_id", "collision_deductible", "rental_reimbursement"]], on="exposure_id")
    code = f["coverage_code"]
    fault = f["insured_fault_pct"].fillna(0).astype(float)          # none assessed (a car hit while parked): none of it
    other = (1 - fault / 100).where(fault <= 50, 0.0)                 # the other party's share of the insured's loss
    sub, passed_on = f["subrogation_recovery"], f["paid_deductible_reimbursement"]
    got = sub > 0
    liab = code.isin(["BI", "PD"]) & (f["paid_loss"] > 0)
    rep.check("liability is paid only where the insured is at least half at fault, and subrogation recovered only where "
              "the insured is not more than half at fault (735 ILCS 5/2-1116)",
              bool((fault[liab] >= 50).all()) and not (got & (fault > 50)).any(),
              f"{int(liab.sum()):,} paid liability features, {int((liab & (fault < 100)).sum()):,} of them on a shared fault; "
              f"{int(got.sum()):,} features with a subrogation recovery, {int((got & (fault > 0)).sum()):,} of them reduced "
              "by the insured's share")
    # what the other party owed: its share of the payment (net of salvage; with the deductible, for collision). A
    # feature reopened and not yet paid its supplement is left out: its recovery so far covers part of the claim
    sup = set(pay.loc[pay["transaction_type"] == "Supplemental Payment", "claim_feature_id"])
    whole = f["reopen_date"].isna() | f["claim_feature_id"].isin(sup)
    ded = f["collision_deductible"].where(code == "COLL", 0.0)
    base = f["paid_loss"] - f["paid_tax_and_fees"] - passed_on - f["salvage_recovery"] + ded
    over = got & whole & (sub > other * base + 4 * cent)
    rep.check("a subrogation recovery is no more than the other party's share of the payment: (100 - insured_fault_pct)% "
              "of the loss paid net of salvage, plus, for collision, of the deductible",
              not over.any(), f"${sub[got & whole].sum():,.0f} recovered of ${(other * base)[got & whole].sum():,.0f} owed "
                              f"by the other parties on {int((got & whole).sum()):,} features; {int(over.sum()):,} over")
    # the deductible passed on: one payment to the insured on each collision feature that recovers, the day of a
    # recovery, for the share of the deductible that the recovery is of the loss
    back = pay[pay["transaction_type"] == DEDUCTIBLE_REIMBURSEMENT]
    rec_days = set(zip(pay.loc[pay["payment_type"] == "Subrogation Recovery", "claim_feature_id"],
                       pay.loc[pay["payment_type"] == "Subrogation Recovery", "payment_date"]))
    with_rec = pd.Series([k in rec_days for k in zip(back["claim_feature_id"], back["payment_date"])], index=back.index, dtype=bool)
    fb = f.set_index("claim_feature_id")
    b_code = fb["coverage_code"].reindex(back["claim_feature_id"]).to_numpy()
    b_cap = (other * f["collision_deductible"]).set_axis(f["claim_feature_id"]).reindex(back["claim_feature_id"]).to_numpy()
    coll_sub = (code == "COLL") & got
    rep.check("the insured's deductible is passed on out of a subrogation recovery (215 ILCS 5/143b): once on every "
              "collision feature that recovers, to the insured, the day the recovery is banked, and for no more than the "
              "other party's share of the deductible",
              bool((b_code == "COLL").all()) and bool(back["payee_type"].eq("Insured").all()) and bool(with_rec.all())
              and not back["claim_feature_id"].duplicated().any() and bool((back["amount"].to_numpy() <= b_cap + 2 * cent).all())
              and bool((passed_on[coll_sub] > 0).all()) and not (passed_on[~coll_sub].abs() > cent).any(),
              f"{len(back):,} deductible reimbursements, ${back['amount'].sum():,.0f}; {int(coll_sub.sum()):,} collision "
              "features with a subrogation recovery")
    # pro rata: on a repair settled in full (no salvage, no reopening), the deductible comes back in the share that the
    # company's own payment does
    tie = coll_sub & (f["total_loss"] == "N") & f["reopen_date"].isna() & (f["feature_status"] == "Closed")
    own = (sub - passed_on)[tie] / (f["paid_loss"] - passed_on)[tie]
    theirs = passed_on[tie] / f.loc[tie, "collision_deductible"]
    rep.check("the deductible comes back pro rata: in the share of it that the company recovers of its own payment",
              bool(((own - theirs).abs() <= 0.001).all()),
              f"{int(tie.sum()):,} repairs recovered and closed; mean share {theirs.mean():.1%}" if tie.any() else "none")

    # ---- a car in the shop is off the road: no driving loss during a paid repair
    phys = f[code.isin(["COLL", "COMP", "UMPD"]) & (f["total_loss"] == "N") & (f["cause_of_loss"] != "GLASS") & (f["paid_loss"] > 0)]
    rent = f[(code == "RENT") & (f["paid_loss"] > 0)]
    daily = rent["rental_reimbursement"].str.split("/").str[0].astype(float)
    rent_days = np.ceil(rent["paid_loss"] / daily - 1e-9).set_axis(rent["claim_id"])
    rep_ = phys[["claim_id", "insured_vehicle_id", "loss_date"]].drop_duplicates("claim_id")
    rep_ = rep_.assign(days=np.maximum(rent_days.reindex(rep_["claim_id"]).fillna(1).to_numpy(), 1))
    later = clm.loc[clm["cause_of_loss"].isin(OFF_ROAD_CAUSES), ["claim_id", "insured_vehicle_id", "loss_date"]].rename(
        columns={"claim_id": "next_claim_id", "loss_date": "next_loss"})
    m = rep_.merge(later, on="insured_vehicle_id")
    gap = (dt(m["next_loss"]) - dt(m["loss_date"])).dt.days
    m, gap = m[gap > 0], gap[gap > 0]
    inside = gap <= m["days"]
    rep.check("a car has no crash while a paid repair keeps it in the shop: none the day after the loss, nor within the "
              "days its rental car was paid for",
              not inside.any(),
              f"{len(rep_):,} paid repairs, {int(rent_days.index.isin(rep_['claim_id']).sum()):,} with a rental paid; the "
              f"soonest later crash of a repaired car came {int(gap.min()) if len(gap) else 0:,} days after the loss; "
              f"{int(inside.sum()):,} inside the repair")


def integrity_new_coverages(rep, t: dict, valuation) -> None:
    """Roadside assistance, uninsured motorist property damage and excluded drivers (docs/limitations.md items the
    generator now covers): a roadside call is a towing claim and nothing else, about as frequent as assumed; uninsured
    motorist property damage is carried only without collision and pays within its limit, with nothing recovered; an
    excluded driver is listed and never rated, and a claim with one at the wheel is denied and pays nothing."""
    dt = pd.to_datetime
    pol, term, risk, drv, veh = t["policy"], t["policy_term"], t["exposure"], t["driver"], t["insured_vehicle"]
    clm, feat, pay, inc, vend = t["claim"], t["claim_feature"], t["claim_payment"], t["driver_incident"], t["vendor"]
    offers, scores = t["renewal_offer"], t["telematics_score"]
    val = pd.Timestamp(valuation)
    # the first day of the extract: where the earned exposure of a row already running then begins (rebuild)
    earned = risk[risk["earned_exposure"] > 0]
    ends = np.minimum(dt(earned["coverage_end_date"]).to_numpy(), (val + pd.Timedelta(days=1)).to_datetime64())
    start = (ends - np.round(earned["earned_exposure"].to_numpy() * 365.25).astype("timedelta64[D]")).min()
    in_extract = dt(clm["loss_date"]).to_numpy() >= start

    # ---- roadside assistance
    road = clm[clm["cause_of_loss"] == "ROADSIDE"]
    rf = feat[feat["claim_id"].isin(road["claim_id"])]
    rp = pay[pay["claim_id"].isin(road["claim_id"])]
    kind = vend.set_index("vendor_id")["vendor_type"].reindex(rp["vendor_id"]).to_numpy()
    to_vendor = (rp["payee_type"] == "Vendor").to_numpy()
    one = rf.groupby("claim_id").size().reindex(road["claim_id"]).fillna(0)
    rep.check("a roadside assistance claim is one towing and labor feature and nothing else: no fault, no police report, "
              "no fraud referral, no expense, no recovery, nothing on a driving record; paid within the towing limit to a "
              "towing company or the insured; handled by the express desk",
              bool((one == 1).all() and (rf["coverage_code"] == "TOW").all()
                   and (road["at_fault"] == "N").all() and (road["police_report"] == "N").all()
                   and road["insured_fault_pct"].isna().all() and road["siu_referral_date"].isna().all()
                   and road["catastrophe_id"].isna().all() and (road["claim_office_id"] == 4).all()
                   and (rp["payment_type"] == "Loss").all() and rp["payee_type"].isin(["Vendor", "Insured", "State Treasurer"]).all()
                   and (kind[to_vendor] == "Towing Company").all() and (rf["paid_loss"] <= TOWING_LIMIT + 0.005).all()
                   and not inc["claim_id"].isin(road["claim_id"]).any()),
              f"{len(road):,} roadside claims, {(rf['paid_loss'] > 0).sum():,} paid, ${rf['paid_loss'].sum():,.0f}; "
              f"{to_vendor[(rp['transaction_type'] == 'Final Payment').to_numpy()].mean():.0%} of them paid to the tow operator"
              if len(rp) else f"{len(road):,} roadside claims")
    tow_years = risk.loc[risk["towing_premium"] > 0, "earned_exposure"].sum()
    if tow_years > 0:
        rep.band("roadside assistance claims a year per 100 cars with towing and labor cover (assumed: about 8)",
                 float((in_extract & (clm["cause_of_loss"] == "ROADSIDE").to_numpy()).sum() / tow_years * 100), ROADSIDE_BAND)

    # ---- uninsured motorist property damage
    on = risk["umpd_coverage"] == "Y"
    rep.check("uninsured motorist property damage is carried only by cars without collision, and charged exactly where "
              "it is carried",
              bool(((risk["umpd_premium"] > 0) == on).all() and (risk.loc[on, "collision_premium"] == 0).all()
                   and (risk.loc[on, "collision_deductible"] == 0).all()
                   and not ((veh["umpd_coverage"] == "Y") & (veh["collision_coverage"] == "Y")).any()),
              f"{int(on.sum()):,} exposure rows, ${(risk.loc[on, 'umpd_premium'] * risk.loc[on, 'earned_premium'] / risk.loc[on, 'total_premium']).sum():,.0f} earned")
    uf = feat[feat["coverage_code"] == "UMPD"].merge(clm[["claim_id", "exposure_id", "cause_of_loss", "at_fault"]], on="claim_id").merge(
        risk[["exposure_id", "umpd_coverage", "vehicle_value"]], on="exposure_id")
    cap = (np.minimum(uf["vehicle_value"] + 5, UMPD_LIMIT) - UMPD_DEDUCTIBLE).clip(lower=0)
    whole = uf["total_loss"] == "Y"
    waits = whole & (uf["paid_tax_and_fees"] == 0)      # (a total loss's reserve can hold the tax and fees still to come)
    room = cap + np.where(waits, (uf["vehicle_value"] + 5) * MAX_SALES_TAX_RATE + TITLE_FEES, 0.0)
    others = feat[feat["claim_id"].isin(uf["claim_id"]) & (feat["coverage_code"] == "COLL")]
    rep.check("an uninsured motorist property damage claim is a not-at-fault crash of a car carrying the cover and no "
              "collision: one feature, paid (and reserved) within the limit or the car's value, less the deductible; "
              "nothing recovered from the uninsured driver; a total loss only of a car worth no more than the limit, "
              "which the company takes",
              bool((uf["cause_of_loss"] == "NAF").all() and (uf["umpd_coverage"] == "Y").all() and not uf.duplicated("claim_id").any()
                   and len(others) == 0 and (uf["paid_loss"] - uf["paid_tax_and_fees"] <= cap + 0.005).all()
                   and (uf["paid_loss"] + uf["case_reserve"] - uf["paid_tax_and_fees"] <= room + 0.005).all()
                   and (uf["subrogation_recovery"] == 0).all() and (uf.loc[~whole, "salvage_recovery"] == 0).all()
                   and (uf.loc[whole, "vehicle_value"] <= UMPD_LIMIT).all() and (uf["owner_retained_salvage"] == "N").all()),
              f"{len(uf):,} features, {(uf['paid_loss'] > 0).sum():,} paid, ${uf['paid_loss'].sum():,.0f}; {int(whole.sum()):,} total losses")
    bare = risk.loc[risk["collision_premium"] == 0, "earned_exposure"].sum()
    if bare > 0:
        rep.band("share of car-years without collision that carry uninsured motorist property damage (assumed: 35%)",
                 float(risk.loc[on, "earned_exposure"].sum() / bare), UMPD_TAKE_UP_BAND, "{:.1%}")

    # ---- excluded drivers
    out = drv[drv["driver_status"] == "Excluded"]
    ids = out["driver_id"]
    rated = pd.concat([risk["driver_id"], veh["primary_driver_id"], scores["driver_id"], pol["named_insured_driver_id"],
                       feat["injured_driver_id"].dropna(), offers["underwriting_driver_id"].dropna()])
    rep.check("an excluded driver is never rated: not an exposure row's driver, a car's main driver, a scored driver, a "
              "named insured, an injured insured or the driver a non-renewal rests on; one at most on a policy, a child or "
              "another adult, listed for as long as the policy, with no good-student discount and no SR-22",
              bool(drv["driver_status"].isin(["Rated", "Excluded"]).all() and not rated.isin(ids).any()
                   and not out.duplicated("policy_id").any() and out["driver_role"].isin(["Child", "Other Adult"]).all()
                   and out["removed_date"].isna().all() and (out["good_student"] == "N").all() and out["sr22_filed_date"].isna().all()),
              f"{len(out):,} excluded drivers ({out['driver_role'].value_counts().to_dict()})")
    first = term.sort_values(["policy_id", "effective_date"], kind="stable").groupby("policy_id").head(1).set_index("policy_id")
    xi = inc[inc["driver_id"].isin(ids)].merge(out[["driver_id", "policy_id"]], on="driver_id")
    seen_by = first["offer_date"].reindex(xi["policy_id"]).to_numpy()
    rep.check("an excluded driver's record is what the company saw when it underwrote the policy: driving-record and "
              "prior-carrier entries known by the first term's offer date, never a company claim",
              bool(xi["source"].isin(["Motor Vehicle Record", "Prior Carrier Report"]).all() and (xi["known_date"].to_numpy() <= seen_by).all()
                   and xi["claim_id"].isna().all()),
              f"{len(xi):,} incidents on {xi['driver_id'].nunique():,} of {len(out):,} excluded drivers")
    by_excluded = clm["involved_driver_id"].isin(ids)
    denied = clm["denial_reason"].notna()
    dc = clm[denied]
    df = feat[feat["claim_id"].isin(dc["claim_id"])]
    dp = pay[pay["claim_id"].isin(dc["claim_id"])]
    rep.check("every claim whose driver is excluded is denied, and only those: an at-fault crash on which every feature "
              "closes without payment (no loss, expense or recovery, no total loss, no reserve left on a closed feature), "
              "and which reaches no driving record",
              bool((denied == by_excluded).all() and (dc["denial_reason"] == "Excluded Driver").all() and len(dp) == 0
                   and (df["paid_loss"] == 0).all() and (df["total_loss"] == "N").all()
                   and (df.loc[df["feature_status"] == "Closed", "case_reserve"] == 0).all()
                   and (dc["at_fault"] == "Y").all() and dc["cause_of_loss"].isin(["AF_MV", "AF_SV"]).all()
                   and not inc["claim_id"].isin(dc["claim_id"]).any()),
              f"{len(dc):,} denied claims with {len(df):,} features ({df['coverage_code'].value_counts().to_dict()})")
    rep.band("share of policies that list an excluded driver (assumed: 2%)", float(out["policy_id"].nunique() / len(pol)),
             EXCLUDED_SHARE_BAND, "{:.1%}")


def amortized_balance(amount, apr_pct, term_months, months_paid, balloon) -> np.ndarray:
    """What a loan of `amount` at `apr_pct` percent a year, repaid in `term_months` equal monthly instalments, still
    owes after `months_paid` of them, with `balloon` left owing after the last (a lease's residual value): the
    standard amortization formula, to the cent. Worked out here independently of the generator."""
    amount, n, balloon = (np.asarray(x, dtype=float) for x in (amount, term_months, balloon))
    i = np.asarray(apr_pct, dtype=float) / 1200
    k = np.clip(np.asarray(months_paid, dtype=float), 0, n)
    with np.errstate(divide="ignore", invalid="ignore"):
        payment = (amount - balloon * (1 + i) ** -n) * i / (1 - (1 + i) ** -n)
        owed = np.where(i > 0, amount * (1 + i) ** k - payment * ((1 + i) ** k - 1) / i, amount - (amount - balloon) * k / n)
    return np.round(np.maximum(owed, 0.0), 2)


def integrity_vehicle_finance(rep, t: dict, valuation, vtruth=None) -> None:
    """A vehicle's plate, odometer, lienholder and gap cover, and the policy's mailing ZIP code: every car has an
    Illinois plate of its own; the mailing ZIP is one of the area's and nearly always the garaging one; a car names a
    lienholder exactly while it is financed or leased; a total loss pays that lienholder the loan's balance, never
    more than the settlement; gap cover is carried only with collision on a financed or leased car, costs its filed
    share of the collision and comprehensive premiums, and pays the lender only what the balance exceeds the car's
    value by; the odometer when a car joined fits its age. `vtruth`: the answer key's insured_vehicle_truth, which
    holds each loan (start, term, rate, amount), for the checks that work the balance out again."""
    dt = pd.to_datetime
    pol, veh, risk, loc, vend, vmy = t["policy"], t["insured_vehicle"], t["exposure"], t["location"], t["vendor"], t["vehicle_model_year"]
    clm, feat, pay = t["claim"], t["claim_feature"], t["claim_payment"]
    val = pd.Timestamp(valuation)
    cent = 0.005

    # ---- plates and the mailing address
    plate = veh["license_plate"].astype(str)
    older = plate.str.fullmatch(r"[A-Z]\d{2} \d{4}")
    rep.check("every vehicle has an Illinois passenger plate (AB 12345, or the older A12 3456), and no two share one",
              bool(plate.str.fullmatch(PLATE_FORMAT).all()) and plate.is_unique,
              f"{len(plate):,} plates, {int(older.sum()):,} of the older series")
    garage = loc.set_index("location_id")["zip_code"].reindex(pol["location_id"]).to_numpy()
    mail = pol["mailing_zip_code"].astype(str)
    rep.check("every mailing ZIP code is one of the area's ZIP codes", bool(mail.isin(loc["zip_code"]).all()))
    rep.band("share of policies mailed to another ZIP code than the garaging one", float((mail.to_numpy() != garage).mean()),
             MAILED_ELSEWHERE_BAND, "{:.1%}")

    # ---- the lienholder: named exactly while the car is financed or leased, and paid on its total loss
    car = veh.set_index("insured_vehicle_id")
    fin = veh["ownership"].isin(["Financed", "Leased"]).to_numpy()
    kind = vend.set_index("vendor_id")["vendor_type"].reindex(veh["lienholder_vendor_id"]).to_numpy()
    rep.check("a vehicle names a lienholder exactly while it is financed or leased, and it is a vendor of that type",
              bool((veh["lienholder_vendor_id"].notna().to_numpy() == fin).all()) and bool((kind[fin] == "Lienholder").all()),
              f"{int(fin.sum()):,} of {len(veh):,} vehicles financed or leased at their latest status, with "
              f"{veh['lienholder_vendor_id'].nunique():,} lienholders")
    loss = pay[pay["payment_type"] == "Loss"]
    lien = loss[loss["payee_type"] == "Lienholder"].merge(clm[["claim_id", "insured_vehicle_id"]], on="claim_id")
    named = car["lienholder_vendor_id"].reindex(lien["insured_vehicle_id"]).to_numpy(dtype=float)
    rep.check("a payment to a lienholder goes to the lienholder named on the vehicle",
              bool((lien["vendor_id"].to_numpy(dtype=float) == named).all()), f"{len(lien):,} payments")

    # ---- gap cover: where it is carried and what it costs
    carried = risk["gap_coverage"] == "Y"
    load = (GAP_PREMIUM_LOAD * (risk["collision_premium"] + risk["comprehensive_premium"])).round(2)
    held = veh["gap_coverage"] == "Y"
    rep.check("gap cover is carried only with collision cover, on a car financed or leased, and its premium is "
              f"{GAP_PREMIUM_LOAD:.0%} of the row's collision and comprehensive premiums",
              bool(((risk["gap_premium"] > 0) == carried).all()) and bool((risk.loc[carried, "collision_premium"] > 0).all())
              and bool(((risk["gap_premium"] - load)[carried].abs() <= 0.011).all())
              and bool((veh.loc[held, "collision_coverage"] == "Y").all()) and bool(fin[held.to_numpy()].all()),
              f"{int(held.sum()):,} vehicles carry it at their latest status ({held[fin].mean():.1%} of those financed or "
              f"leased); {risk.loc[carried, 'earned_exposure'].sum():,.0f} car-years")

    # ---- a total loss: the lender is paid the loan's balance on the loss date, never more than the settlement, and
    # gap cover the rest of it, up to its limit
    f = feat.merge(clm[["claim_id", "insured_vehicle_id", "loss_date", "exposure_id"]], on="claim_id").merge(
        risk[["exposure_id", "vehicle_value", "gap_premium"]], on="exposure_id")
    to_lender = lien.groupby("claim_feature_id")["amount"].sum()
    settled = set(loss.loc[loss["transaction_type"] == "Final Payment", "claim_feature_id"])
    tl = f[(f["total_loss"] == "Y") & (f["owner_retained_salvage"] == "N") & (f["paid_loss"] > 0) & f["claim_feature_id"].isin(settled)]
    # (the settlement of the car itself: not the tax and fees reimbursed on top of it, nor a deductible passed on to the
    # insured out of a subrogation recovery)
    passed_on = tl["paid_deductible_reimbursement"] if "paid_deductible_reimbursement" in tl else 0.0
    tl = tl.assign(settlement=tl["paid_loss"] - tl["paid_tax_and_fees"] - passed_on,
                   lender=to_lender.reindex(tl["claim_feature_id"]).fillna(0.0).to_numpy(),
                   ownership=car["ownership"].reindex(tl["insured_vehicle_id"]).to_numpy())
    gapf = f[f["coverage_code"] == "GAP"]
    gap_paid = gapf[gapf["paid_loss"] > 0]
    own = tl.drop_duplicates("claim_id").set_index("claim_id")
    car_claim = own.reindex(gap_paid["claim_id"])
    gap_lien = to_lender.reindex(gap_paid["claim_feature_id"]).fillna(0.0).to_numpy()
    rep.check("gap cover pays only the lender, on a total loss the company paid whose settlement all went to the lender",
              bool(car_claim["settlement"].notna().all()) and bool(np.allclose(gap_lien, gap_paid["paid_loss"], atol=0.01))
              and bool((car_claim["lender"] >= car_claim["settlement"] - cent).all()),
              f"{len(gapf):,} gap features, {len(gap_paid):,} paid, ${gap_paid['paid_loss'].sum():,.0f}")
    if vtruth is None:
        rep.check("a total loss pays the lender no more than the settlement (no answer key: the balance is not checked)",
                  bool((tl["lender"] <= tl["settlement"] + cent).all()), f"{len(tl):,} settled total losses")
    else:
        k = vtruth.set_index("insured_vehicle_id")
        loan = k.reindex(tl["insured_vehicle_id"])
        paid_months = completed_months(loan["loan_start_date"], tl["loss_date"].to_numpy())
        owed = amortized_balance(loan["loan_original_amount"], loan["loan_apr_pct"], loan["loan_term_months"], paid_months,
                                 loan["loan_balloon_amount"])
        owed = np.where(tl["ownership"].isin(["Financed", "Leased"]), np.nan_to_num(owed), 0.0)
        # (a lessor owns the car and takes the settlement whatever is owed; a balance or a remainder under the least
        # a claim pays goes with the other payee's part, so the lender's payment can differ by that much)
        due = np.where(tl["ownership"] == "Leased", tl["settlement"], np.minimum(owed, tl["settlement"]))
        off = (tl["lender"] - due).abs()
        fl = tl["ownership"].isin(["Financed", "Leased"]).to_numpy()
        share = (tl["lender"] / tl["settlement"])[tl["ownership"].to_numpy() == "Financed"]
        rep.check("a total loss pays the lender the loan's amortized balance on the loss date (worked out again from the "
                  "answer key's loan), never more than the settlement, and the owner the rest; a lessor takes all of it",
                  bool((off <= MIN_CLAIM_PAYMENT + cent).all()) and bool((tl["lender"] <= tl["settlement"] + cent).all())
                  and bool((tl["lender"] <= owed + MIN_CLAIM_PAYMENT + cent)[tl["ownership"].to_numpy() == "Financed"].all()),
                  f"{int(fl.sum()):,} settled total losses of financed or leased cars; of the financed ones the lender took "
                  f"{share.median():.0%} of the settlement at the median and all of it on {(share > 0.999).mean():.0%}"
                  if len(share) else f"{len(tl):,} settled total losses, none financed")
        # gap cover: the balance on the loss date less the car's value (as on the exposure row, rounded to $10), up to
        # a quarter of the value; and no total loss with such a shortfall on a car carrying it goes without a gap feature
        g = gap_paid.assign(owed=pd.Series(owed, index=tl["claim_id"].to_numpy()).groupby(level=0).first().reindex(gap_paid["claim_id"]).to_numpy())
        short = np.minimum(g["owed"] - g["vehicle_value"], GAP_MAX_SHARE * g["vehicle_value"])
        due_gap = tl.assign(short=np.minimum(owed - tl["vehicle_value"], GAP_MAX_SHARE * tl["vehicle_value"]))
        due_gap = due_gap[(due_gap["gap_premium"] > 0) & (due_gap["short"] >= MIN_CLAIM_PAYMENT + 7.5)
                          & (dt(due_gap["open_date"]) <= val - pd.Timedelta(days=120))]
        rep.check("gap cover pays what the loan or lease balance on the loss date exceeds the car's value by, up to a "
                  "quarter of that value, and nothing without such a shortfall; a total loss with one on a car that "
                  "carries it has a gap feature",
                  bool(((g["paid_loss"] - short).abs() <= 6.5).all()) and bool(due_gap["claim_id"].isin(gapf["claim_id"]).all()),
                  f"{len(g):,} paid, average ${g['paid_loss'].mean():,.0f}, {int((g['paid_loss'] >= GAP_MAX_SHARE * g['vehicle_value'] - 1.5).sum()):,} "
                  f"at the limit; {len(due_gap):,} total losses with a shortfall on cars carrying it" if len(g) else
                  f"no paid gap feature; {len(due_gap):,} total losses with a shortfall on cars carrying it")
        # the loans themselves: one for each car financed or leased at its latest status, begun once its model year
        # was on sale and the day the car joined the policy (or before the policy began), on terms lenders write
        v = veh.merge(k.reset_index(), on="insured_vehicle_id").merge(vmy[["vehicle_model_year_id", "model_year"]], on="vehicle_model_year_id") \
            .merge(pol[["policy_id", "original_inception_date"]], on="policy_id")
        has = v["loan_start_date"].notna()
        ln = v[has]
        on_sale = (ln["model_year"] - 1).astype(str) + "-10-01"
        joined = np.maximum(dt(ln["original_inception_date"]).to_numpy(), dt(ln["loan_start_date"]).to_numpy())
        # (or, for a loan taken to buy the car at the end of its lease, the day of the buyout)
        bought_out = ((ln["lease_end"] == "Purchased with a Loan") & (ln["loan_start_date"] == ln["lease_end_date"])
                      & (ln["ownership"] == "Financed")).to_numpy()
        lease = (ln["ownership"] == "Leased").to_numpy()
        # (a loan no longer than lenders write on a car of its age when the loan began, and none under the smallest
        # they write: an older car's loans are shorter)
        age = (dt(ln["loan_start_date"]) - dt(on_sale)).dt.days.to_numpy() / 365.25
        caps = np.array(list(LOAN_MAX_TERM_BY_AGE.values()))
        cap = caps[np.clip(np.searchsorted(list(LOAN_MAX_TERM_BY_AGE), age, side="right") - 1, 0, len(caps) - 1)]
        terms_ok = np.where(lease, ln["loan_term_months"].isin(LOAN_TERMS["Leased"]),
                            ln["loan_term_months"].isin(LOAN_TERMS["Financed"]) & (ln["loan_term_months"] <= cap)
                            & (ln["loan_original_amount"] >= LOAN_MIN_AMOUNT))
        by_age = ln[~lease].groupby(pd.cut(age[~lease], [0, 5, 8, 10, 99], right=False, labels=["under 5", "5-8", "8-10", "10+"]),
                                    observed=True)["loan_term_months"].mean()
        rep.check("the answer key holds a loan or lease for exactly the cars financed or leased at their latest status: "
                  "begun once the model year was on sale, on the day the car joined the policy (or before the policy "
                  "began, or for a loan the day the car was bought at the end of its lease), with a term, rate and amount "
                  "lenders write (a loan no longer than they write on a car of its age when it began, and none under "
                  f"${LOAN_MIN_AMOUNT:,}), and a residual value only on a lease",
                  bool((has.to_numpy() == v["ownership"].isin(["Financed", "Leased"]).to_numpy()).all())
                  and bool((ln["loan_start_date"] >= on_sale).all())
                  and bool(((dt(ln["added_date"]).to_numpy() == joined) | bought_out).all())
                  and bool(terms_ok.all()) and bool(ln["loan_apr_pct"].between(*LOAN_APR_PCT).all())
                  and bool((ln["loan_original_amount"] > 0).all())
                  and bool(((ln["loan_balloon_amount"] > 0).to_numpy() == lease).all())
                  and bool((ln["loan_balloon_amount"] < ln["loan_original_amount"]).all()),
                  f"{len(ln):,} loans and leases; average loan term {ln.loc[~lease, 'loan_term_months'].mean():.1f} months "
                  f"(by the car's age when it began, years: {by_age.round(1).to_dict()}), average rate "
                  f"{ln['loan_apr_pct'].mean():.1f}%; {int(bought_out.sum()):,} loans taken to buy a leased car")
        # ---- a lease's end (the answer key's lease_end and lease_end_date): a car is insured on its lease only until
        # the lease ends. Handed back (in the lease's last weeks, or earlier as a trade): its cover ends that day.
        # Extended: month to month, for at most six months past the lease's end, then handed back. Bought: on the
        # lease's last day; the policy records it (owned, or financed from that day) at the first renewal offered on or
        # after it (or as the car or the policy leaves), so a car still recorded as leased was on no term offered after
        # it; a lease that has not ended has no cover past its end
        term = t["policy_term"].set_index("policy_term_id")
        rows = risk.assign(term_start=term["effective_date"].reindex(risk["policy_term_id"]).to_numpy(),
                           term_offer=term["offer_date"].reindex(risk["policy_term_id"]).to_numpy())
        cover = rows.groupby("insured_vehicle_id")["coverage_end_date"].max()
        start = rows[rows["coverage_start_date"] == rows["term_start"]].groupby("insured_vehicle_id")["term_offer"].max()
        lv = v.assign(cover_end=cover.reindex(v["insured_vehicle_id"]).to_numpy(),
                      last_term=start.reindex(v["insured_vehicle_id"]).to_numpy())
        lv = lv[(lv["ownership"] == "Leased") & lv["cover_end"].notna()]
        begun = dt(lv["loan_start_date"])
        month = begun.dt.to_period("M") + lv["loan_term_months"].astype(int)
        end = (month.dt.to_timestamp() + pd.to_timedelta(np.minimum(begun.dt.day - 1, month.dt.days_in_month), unit="D"))
        cover_end = np.minimum(dt(lv["cover_end"]), val + pd.Timedelta(days=1))
        how, until = lv["lease_end"].fillna(""), dt(lv["lease_end_date"].replace("", None))
        running, back, bought = how == "", how == "Returned", how.str.startswith("Purchased")
        longer = how.isin(["Extended and Returned", "Extended"])
        ok = ((cover_end <= end) | ~running) & ((cover_end <= until) | ~(back | longer)) & ((until <= end) | ~back)
        ok &= ((until > end) & (until <= end + pd.DateOffset(months=6) + pd.Timedelta(days=3)) & (cover_end <= until)) | ~longer
        ok &= ((until == end) & (lv["last_term"].fillna("0000") < lv["lease_end_date"].fillna(""))) | ~bought
        past = (cover_end - end).dt.days
        owned = v[v["lease_end"].fillna("").str.startswith("Purchased") & (v["ownership"] != "Leased")]
        rep.check("a car is insured on its lease only until the lease ends: handed back (its cover ends that day), extended "
                  "for at most six months and then handed back, or bought on its last day (recorded at the first renewal "
                  "offered on or after it: a car still shown leased was on no term offered after it); a car bought shows "
                  "owned or financed",
                  bool(ok.all()) and bool(owned["ownership"].isin(["Owned", "Financed"]).all())
                  and bool((owned.loc[owned["lease_end"] == "Purchased", "ownership"] == "Owned").all()),
                  f"{len(lv):,} cars leased at their latest status, the longest insured {int(max(past.max(), 0)):,} days past "
                  f"the lease's end; lease ends {v['lease_end'].fillna('').replace('', None).value_counts().to_dict()}")

    # ---- the odometer when the car joined: none over what its age allows, more on older cars, a new car's near nothing
    v = veh.merge(vmy[["vehicle_model_year_id", "model_year"]], on="vehicle_model_year_id")
    years = (dt(v["added_date"]) - dt((v["model_year"] - 1).astype(str) + "-10-01")).dt.days / 365.25
    odo = v["odometer_at_inception"]
    corr = float(np.corrcoef(odo.rank(), years.rank())[0, 1])
    rep.check("a vehicle's odometer when it joined fits its age: a whole number of miles, never more than "
              f"{ODOMETER_MOST_PER_YEAR:,} for each year since its model year went on sale, and higher on older cars",
              bool((odo >= 0).all()) and bool((odo <= ODOMETER_MOST_PER_YEAR * years + 1_000).all()) and corr > 0.6,
              f"median {odo.median():,.0f} miles, highest {odo.max():,.0f}; rank correlation with age {corr:.2f}; "
              f"{(odo < 500).mean():.1%} joined new (under 500 miles)")
    rep.band("median miles per year of age on the odometer of cars three or more years old when they joined",
             float((odo / years)[years >= 3].median()), (6_000, 11_000), "{:,.0f}", key="odometer miles per year of age")


def integrity_animal_drivers(rep, clm, risk, pol) -> None:
    """A collision with an animal happens while someone drives the car: its claim names one of the car's drivers, drawn
    as for other crashes, not the named insured by default."""
    x = clm[["claim_id", "policy_id", "exposure_id", "involved_driver_id", "cause_of_loss"]].merge(
        risk[["exposure_id", "driver_id"]], on="exposure_id").merge(pol[["policy_id", "named_insured_driver_id"]], on="policy_id")
    other = x[x["driver_id"] != x["named_insured_driver_id"]]          # cars mostly driven by someone else
    share = lambda cause: (other.loc[other["cause_of_loss"] == cause, "involved_driver_id"]
                           != other.loc[other["cause_of_loss"] == cause, "named_insured_driver_id"]).mean()
    n = int((other["cause_of_loss"] == "ANIMAL").sum())
    rep.check("a collision with an animal names the driver at the wheel, as other crashes do: on cars whose rated driver "
              "is not the named insured, most animal claims name someone other than the named insured",
              n == 0 or share("ANIMAL") > 0.5,
              f"{n:,} such animal claims, {share('ANIMAL'):.0%} naming another driver (not-at-fault crashes {share('NAF'):.0%})"
              if n else "no animal claims on such cars")


def integrity_ledger(rep, gl, acct, stmt, ledger, pol, term, inv, rec, pay, clm, feat, reserves, agency, start, valuation) -> None:
    """The general ledger balances and ties to the subledgers it summarizes."""
    j = gl.groupby("journal_number")[["debit", "credit"]].sum()
    rep.check("every journal entry balances, uses the chart of accounts and posts on one side of each line",
              ((j["debit"] - j["credit"]).abs() < 0.005).all() and gl["account_number"].isin(acct["account_number"]).all()
              and ((gl["debit"] >= 0) & (gl["credit"] >= 0) & ((gl["debit"] == 0) | (gl["credit"] == 0))).all()
              and gl["journal_number"].str.count("-").ge(4).all(), f"{len(j):,} journals, {len(gl):,} lines")
    opening, closing = gl["journal_type"] == "Opening balances", gl["journal_type"] == "Year-end closing"
    net = lambda rows: (rows["debit"] - rows["credit"]).groupby(rows["account_number"]).sum()
    activity, balance = net(gl[~opening & ~closing]), net(gl)
    get = lambda s_, a: float(s_.get(a, 0.0))
    booked = np.maximum(pd.to_datetime(ledger["effective_date"]).to_numpy(), pd.to_datetime(ledger["processed_date"]).to_numpy())
    inside = (booked >= start) & (booked <= valuation)
    close = lambda a, b, tol=0.05: abs(a - b) <= tol + 2e-9 * abs(b)
    income = acct.loc[acct["financial_statement"] == "Income statement", "account_number"]
    year = gl["accounting_period"].str[:4]
    closed = sorted(year[closing].unique())
    on_income = gl[gl["account_number"].isin(income) & year.isin(closed)]
    left = (on_income["debit"] - on_income["credit"]).groupby([year[on_income.index], on_income["company_id"]]).sum()
    moved = gl[closing & (gl["account_number"] == 3000)]
    # a year is closed on its 31 December and only once that day is in the extract: a year the valuation date falls in
    # (in December too) is left open, every year before it closed
    V = pd.Timestamp(valuation)
    want = [str(y) for y in range(pd.Timestamp(start).year, V.year + 1) if pd.Timestamp(f"{y}-12-31") <= V]
    rep.check("each year-end closes the year's income statement accounts to surplus, on 31 December, once for each "
              "company and only for years ended by the valuation date",
              (left.abs() < 0.005).all() and (gl.loc[closing, "accounting_period"].str[5:] == "12").all()
              and (gl.loc[closing, "posting_date"].str[5:] == "12-31").all() and closed == want
              and not gl[closing & (gl["account_number"] == 3000)].duplicated(["company_id", "accounting_period"]).any()
              and close(-(moved["debit"] - moved["credit"]).sum(),
                           -(gl.loc[~opening & ~closing & gl["account_number"].isin(income) & year.isin(closed), "debit"]
                             - gl.loc[~opening & ~closing & gl["account_number"].isin(income) & year.isin(closed), "credit"]).sum()),
              f"years closed {closed}; surplus at the valuation date ${-get(balance, 3000):,.0f}")
    rep.check("premiums written and commission expense in the ledger are the premium transactions booked in the extract "
              "(on the later of their effective and processed dates)",
              close(-get(activity, 4000), ledger.loc[inside, "written_premium"].sum(), 1.0)
              and close(get(activity, 6100), ledger.loc[inside, "commission_amount"].sum(), 1.0),
              f"written ${-get(activity, 4000):,.0f}, commission ${get(activity, 6100):,.0f}")
    earned = -(get(activity, 4000) + get(activity, 4010))
    # (less what changes in effect by the valuation date but keyed after it earned: they are not in the ledger yet)
    pending = term["earned_premium_not_yet_booked"].sum() if "earned_premium_not_yet_booked" in term else 0.0
    waived = term["earned_premium_waived"].sum() if "earned_premium_waived" in term else 0.0
    want = term["earned_premium"].sum() - pending - waived
    rep.check("earned premium in the ledger (written less the change in unearned) is the earned premium of the policy terms, "
              "less what changes keyed after the valuation date, and premium waived on changes, earned by then",
              abs(earned - want) <= 2e-5 * term["earned_premium"].sum(),
              f"${earned:,.0f} against ${want:,.0f} (${pending:+,.0f} on changes not yet booked, ${waived:+,.0f} waived); "
              f"unearned at the valuation date ${-get(balance, 2100):,.0f}")
    r_in = (pd.to_datetime(rec["receipt_date"]).to_numpy() >= start)
    p_ = pay[pd.to_datetime(pay["payment_date"]).to_numpy() >= start]        # earlier payments belong to earlier years
    kinds = p_.groupby("payment_type")["amount"].sum()
    paid_stmt = stmt[stmt["payment_date"].notna()]
    cash = rec.loc[r_in, "amount"].sum() - kinds.get("Loss", 0) - kinds.get("Expense", 0) \
        - kinds.get("Salvage Recovery", 0) - kinds.get("Subrogation Recovery", 0) - paid_stmt["commission_amount"].sum()
    # (the cash of these four subledger journals; expenses, taxes, reinsurance and investment income move cash too:
    # integrity_ledger_extension)
    from_subledgers = get(net(gl[gl["journal_type"].isin(["Premium cash receipts", "Commissions paid", "Claim payments",
                                                          "Claim recoveries"])]), 1000)
    rep.check("cash in the ledger moves with the receipts, claim payments, recoveries and commission payments",
              close(from_subledgers, cash, 1.0) and close(get(activity, 5000), kinds.get("Loss", 0), 1.0)
              and close(get(activity, 5100) + get(activity, 5110), kinds.get("Expense", 0), 1.0)
              and close(get(activity, 5010) + get(activity, 5020), kinds.get("Salvage Recovery", 0) + kinds.get("Subrogation Recovery", 0), 1.0),
              f"net cash flow from them ${from_subledgers:,.0f}, from everything ${get(activity, 1000):,.0f}")
    rep.check("case reserves in the ledger are the reserves outstanding on the claim features",
              close(-get(balance, 2500), feat["case_reserve"].sum(), 1.0) and close(-get(balance, 2510), feat["expense_reserve"].sum(), 1.0),
              f"loss ${-get(balance, 2500):,.0f}, expense ${-get(balance, 2510):,.0f}")
    # each company's books are its own terms': a policy moved to another company at a renewal leaves its earlier terms'
    # premium, claims and reserves where they were written (policy_term.company_id, not policy.company_id, the latest)
    of_term = term.set_index("policy_term_id")["company_id"]
    of_claim = of_term.reindex(clm.set_index("claim_id")["policy_term_id"]).set_axis(clm["claim_id"].to_numpy())
    by_co = lambda account: (gl.loc[~opening & ~closing & (gl["account_number"] == account), "debit"]
                             - gl.loc[~opening & ~closing & (gl["account_number"] == account), "credit"]) \
        .groupby(gl.loc[~opening & ~closing & (gl["account_number"] == account), "company_id"]).sum()
    companies = sorted(term["company_id"].unique())
    want_wp = ledger.loc[inside, "written_premium"].groupby(of_term.reindex(ledger.loc[inside, "policy_term_id"]).to_numpy()).sum()
    loss_ = p_[p_["payment_type"] == "Loss"]
    want_paid = loss_["amount"].groupby(of_claim.reindex(loss_["claim_id"]).to_numpy()).sum()
    on_books = feat.assign(company_id=of_claim.reindex(feat["claim_id"]).to_numpy()).groupby("company_id")["case_reserve"].sum()
    held = -(gl.loc[gl["account_number"] == 2500, "debit"] - gl.loc[gl["account_number"] == 2500, "credit"]) \
        .groupby(gl.loc[gl["account_number"] == 2500, "company_id"]).sum()
    rep.check("each company's premiums written, losses paid and case reserves in the ledger are those of the policy "
              "terms written in it (policy_term.company_id), to the cent",
              all(close(-by_co(4000).get(c, 0.0), want_wp.get(c, 0.0), 0.02) and close(by_co(5000).get(c, 0.0), want_paid.get(c, 0.0), 0.02)
                  and close(held.get(c, 0.0), on_books.get(c, 0.0), 0.02) for c in companies),
              "written " + ", ".join(f"company {c} ${want_wp.get(c, 0.0) / 1e6:,.1f}m" for c in companies)
              + "; paid " + ", ".join(f"${want_paid.get(c, 0.0) / 1e6:,.1f}m" for c in companies))
    unpaid = stmt[stmt["payment_date"].isna()]
    agent = agency.loc[agency["channel"] != "Direct", "agency_id"]
    by_pol = pol.set_index("policy_id")["agency_id"].reindex(ledger["policy_id"]).to_numpy()
    first_month = (start.astype("M8[M]") - np.timedelta64(1, "M")).astype("M8[D]")
    in_stmt = (booked >= first_month) & (booked <= valuation) & np.isin(by_pol, agent)
    rep.check("commission statements hold every agent's commission from the month before the extract; those not yet paid "
              "are the ledger's commissions payable",
              close(stmt["commission_amount"].sum(), ledger.loc[in_stmt, "commission_amount"].sum(), 1.0)
              and close(-get(balance, 2200), unpaid["commission_amount"].sum(), 1.0) and stmt["agency_id"].isin(agent).all()
              and not stmt.duplicated(["agency_id", "statement_month"]).any()
              and (paid_stmt["payment_date"] > paid_stmt["statement_month"] + "-31").all(),
              f"{len(stmt):,} statements, ${-get(balance, 2200):,.0f} payable")
    # premiums receivable: written by the valuation date, less premium collected (through the bill each receipt pays),
    # plus refunds, less write-offs
    bill = inv.set_index("invoice_id")["premium_amount"]
    on_bill = bill.reindex(rec["invoice_id"]).fillna(0).to_numpy()
    kind = rec["receipt_type"].to_numpy()
    collected = np.where(kind == "Refund", rec["amount"], np.where(kind == "Returned Payment", -on_bill, on_bill)).sum()
    owed = ledger.loc[booked <= valuation, "written_premium"].sum() - collected - inv.loc[inv["write_off_date"].notna(), "amount_due"].sum()
    fees = rec.loc[r_in, "amount"].sum() - np.where(kind == "Refund", rec["amount"], np.where(kind == "Returned Payment", -on_bill, on_bill))[r_in].sum()
    rep.check("premiums receivable in the ledger is premium written less premium collected, refunded and written off; "
              "fee income is the fees collected", close(get(balance, 1200), owed, 1.0) and close(-get(activity, 4200), fees, 1.0)
              and close(get(activity, 6300), inv.loc[pd.to_datetime(inv["write_off_date"]).to_numpy() >= start, "amount_due"].sum(), 1.0),
              f"receivable ${get(balance, 1200):,.0f}, fees ${-get(activity, 4200):,.0f}, written off ${get(activity, 6300):,.0f}")
    rep.check("the ledger's periods run month by month from the start to the valuation date",
              sorted(gl.loc[~opening, "accounting_period"].unique()) == [str(m) for m in np.arange(start.astype("M8[M]"), valuation.astype("M8[M]") + np.timedelta64(1, "M"))]
              and (gl["posting_date"].str[:7] == gl["accounting_period"]).all())


def integrity_ledger_extension(rep, t: dict, valuation) -> None:
    """What the ledger holds beyond the subledgers: general expenses, premium taxes, investment income, the bulk loss
    reserve (ibnr_estimate) and reinsurance (reinsurance_treaty, _cession, _recovery). Each follows its stated rule,
    ties to its table, and uses nothing dated after the month it is booked in."""
    gl, est = t["gl_journal"], t["ibnr_estimate"]
    treaty, ces, rcv = t["reinsurance_treaty"], t["reinsurance_cession"], t["reinsurance_recovery"]
    clm, feat, pay, reserves = t["claim"], t["claim_feature"], t["claim_payment"], t["claim_reserve_transaction"]
    V = pd.Timestamp(valuation)
    opening, closing = gl["journal_type"] == "Opening balances", gl["journal_type"] == "Year-end closing"
    start = pd.Timestamp(gl.loc[opening, "posting_date"].iloc[0]) + pd.Timedelta(days=1)     # the books open the day before
    periods = sorted(gl.loc[~opening, "accounting_period"].unique())
    companies = sorted(t["underwriting_company"]["company_id"])
    posted = gl[~opening].drop_duplicates("accounting_period").set_index("accounting_period")["posting_date"]
    year = pd.Series([int(p[:4]) for p in periods], index=periods)
    signed = gl["debit"] - gl["credit"]
    grid = lambda s: s.unstack().reindex(index=periods, columns=companies).fillna(0.0)       # period by company

    def moved(account, journal=None) -> pd.DataFrame:
        """Net debits to the account by period and company: every entry but the opening and closing ones, or one journal's."""
        rows = ~opening & ~closing & (gl["account_number"] == account) & ((gl["journal_type"] == journal) if journal else True)
        return grid(signed[rows].groupby([gl.loc[rows, "accounting_period"], gl.loc[rows, "company_id"]]).sum())

    owed = lambda account: -signed[gl["account_number"] == account].groupby(gl["company_id"]).sum().reindex(companies).fillna(0.0)
    by_period = lambda rows, col, when="accounting_period": grid(rows.groupby([rows[when], rows["company_id"]])[col].sum())
    near = lambda a, b, tol=0.0051: bool((np.abs(np.asarray(a, dtype=float) - np.asarray(b, dtype=float)) <= tol).all())

    def mid_month(first_of_month) -> pd.Timestamp:
        """The first business day on or after the 15th of a month."""
        days = pd.date_range(pd.Timestamp(first_of_month) + pd.Timedelta(days=14), periods=7)
        return days[business_day(days)][0]

    after = {p: mid_month(pd.Timestamp(p + "-01") + pd.offsets.MonthBegin(1)) for p in periods}   # when a month's dues are paid
    following = lambda accrued: pd.DataFrame([accrued.loc[q] * (after[q] <= V) if i else accrued.iloc[0] * 0
                                              for i, q in enumerate([periods[0]] + periods[:-1])], index=periods)
    earned, written = -(moved(4000) + moved(4010)), -moved(4000)

    # ---- general expenses, premium taxes, investment income
    expense, total = moved(6200), earned.to_numpy().sum()
    ratio = round(expense.to_numpy().sum() / total, 4) if total else 0.0
    rep.check("general expenses are one share of each month's earned premium, accrued in the month and paid by the middle "
              "of the next; what is unpaid is the ledger's general expenses payable",
              0.05 <= ratio <= 0.30 and near(expense, ratio * earned) and near(moved(2300, "General expenses paid"), following(expense))
              and near(owed(2300), (expense - following(expense)).sum(), 0.02),
              f"{ratio:.1%} of earned premium, ${expense.to_numpy().sum():,.0f}; ${owed(2300).sum():,.0f} payable")
    PREMIUM_TAX_RATE = 0.005        # Illinois' privilege tax (215 ILCS 5/409)
    tax, tax_paid = moved(6210), moved(2400, "Premium taxes paid")
    due = pd.DataFrame(0.0, index=periods, columns=companies)
    for y in sorted(year.unique()):
        if mid_month(f"{y + 1}-03-01") <= V:
            due.loc[f"{y + 1}-03"] = tax[(year == y).to_numpy()].sum()
    rep.check("premium tax is 0.5% of each month's premiums written (Illinois' privilege tax), accrued in the month and paid "
              "for the year on 15 March of the next; what is unpaid is the ledger's premium taxes payable",
              near(tax, PREMIUM_TAX_RATE * written) and near(tax_paid, due, 0.02) and near(owed(2400), (tax - due).sum(), 0.02),
              f"${tax.to_numpy().sum():,.0f} accrued, ${tax_paid.to_numpy().sum():,.0f} paid, ${owed(2400).sum():,.0f} payable")
    cash = signed[gl["account_number"] == 1000].groupby([gl["accounting_period"], gl["company_id"]]).sum().unstack() \
        .reindex(columns=companies).fillna(0.0).sort_index().cumsum()
    at_open = cash.shift(1).reindex(periods).clip(lower=0)                # a month's opening balance: the month before's closing one
    month_start = np.maximum(pd.to_datetime([p + "-01" for p in periods]), start)
    days = pd.Series((pd.to_datetime(posted.reindex(periods).to_numpy()) - month_start).days + 1, index=periods)
    income, base = -moved(4300), at_open.mul(days, axis=0) / 365
    rate = {y: round(income[(year == y).to_numpy()].to_numpy().sum() / max(base[(year == y).to_numpy()].to_numpy().sum(), 1e-9), 4)
            for y in sorted(year.unique())}
    rep.check("investment income is each month's opening balance of cash and short-term investments at one yield for the "
              "calendar year, for the days of the month",
              near(income, base.mul(year.map(rate), axis=0)) and all(0 <= r <= 0.10 for r in rate.values()),
              ", ".join(f"{y} {r:.1%}" for y, r in rate.items()) + f"; ${income.to_numpy().sum():,.0f} in all")

    # ---- the bulk loss reserve. These restate autoins/reserving.py: the plan loss ratio, the credibility premium and
    # the accident months behind the a priori loss ratio; the coverage codes of each coverage group.
    PLAN = {"Injury": 0.70, "Property Damage Liability": 0.70, "Physical Damage": 0.80}
    CREDIBILITY = {"Injury": 5_000_000, "Property Damage Liability": 2_000_000, "Physical Damage": 2_000_000}
    EXPERIENCE_MONTHS = 36
    GROUP = {"BI": "Injury", "UM": "Injury", "MED": "Injury", "PD": "Property Damage Liability",
             "COLL": "Physical Damage", "COMP": "Physical Damage", "RENT": "Physical Damage", "TOW": "Physical Damage",
             "UMPD": "Physical Damage", "GAP": "Physical Damage"}
    bulk = by_period(est, "ibnr_estimate")
    rep.check("the bulk loss reserve in the ledger is ibnr_estimate: each month's entry is the change in the company's "
              "estimates, and the balance their latest total",
              near(moved(5220), bulk.diff().fillna(bulk.iloc[0]), 0.02) and near(owed(2520), bulk.iloc[-1], 0.02)
              and near(-moved(2520), moved(5220)), f"${bulk.iloc[-1].sum():,.0f} at the valuation date, {len(est):,} estimates")
    key = ["accounting_period", "company_id", "coverage_group"]
    # the experience rolls a month at a time: each accident year's row counts for the share of its months (in the
    # extract, to the month end) among the latest 36 accident months
    now = est["accounting_period"].str[:4].astype(int) * 12 + est["accounting_period"].str[5:7].astype(int) - 1
    first_month = np.maximum(est["accident_year"] * 12, start.year * 12 + start.month - 1)
    last_month = np.minimum(est["accident_year"] * 12 + 11, now)
    inside = (last_month - np.maximum(first_month, now - EXPERIENCE_MONTHS + 1) + 1).clip(lower=0)
    window = est.assign(w=inside / (last_month - first_month + 1))
    cape = window.assign(seen=window["w"] * window["reported_incurred"], used=window["w"] * window["earned_premium"] * window["percent_reported"]) \
        .groupby(key)[["seen", "used"]].sum()
    K, plan = cape.index.get_level_values("coverage_group").map(CREDIBILITY), cape.index.get_level_values("coverage_group").map(PLAN)
    prior = ((cape["seen"] + K * plan) / (cape["used"] + K)).rename("cape_cod")
    e = est.join(prior, on=key)
    rep.check("each IBNR estimate is earned premium x a priori loss ratio x the share not yet reported; the a priori loss "
              "ratio is the Cape Cod ratio of the same month end's rows (the latest 36 accident months, each accident year "
              "weighted by its months among them, with the plan)",
              near(e["ibnr_estimate"], e["earned_premium"] * e["a_priori_loss_ratio"] * (1 - e["percent_reported"]), 0.0101)
              and near(e["a_priori_loss_ratio"], e["cape_cod"], 0.000101) and e["percent_reported"].between(0, 1).all()
              and not est.duplicated(key + ["accident_year"]).any() and set(est["coverage_group"]) <= set(PLAN)
              and est["accident_year"].between(start.year, est["accounting_period"].str[:4].astype(int)).all()
              and est.groupby(key)["accident_year"].nunique()
              .eq(est.groupby(key)["accounting_period"].first().str[:4].astype(int) - start.year + 1).all(),
              f"a priori loss ratios {est['a_priori_loss_ratio'].min():.3f} to {est['a_priori_loss_ratio'].max():.3f}")
    # what a month end knew: the loss payments and case loss reserve changes dated by then, on accidents in the extract.
    # A claim is the company's of the policy term the loss happened in (policy_term.company_id: a policy can move
    # company at a renewal, and policy.company_id is only its latest term's)
    company_of = t["policy_term"].set_index("policy_term_id")["company_id"]
    c = pd.DataFrame({"claim_id": clm["claim_id"], "company_id": company_of.reindex(clm["policy_term_id"]).to_numpy(),
                      "loss_date": clm["loss_date"], "loss_year": clm["loss_date"].str[:4].astype(int), "event": clm["catastrophe_id"]})
    c = c[c["loss_date"] >= str(start.date())]
    f = feat[["claim_feature_id", "claim_id", "coverage_code"]].merge(c, on="claim_id")
    f["coverage_group"] = f["coverage_code"].map(GROUP)
    as_flow = lambda rows: rows.set_axis(["claim_feature_id", "date", "v"], axis=1)
    # (a deductible reimbursement is left out, as its subrogation recovery is: the insured's money passed on)
    passed_on = pay["transaction_type"] == DEDUCTIBLE_REIMBURSEMENT
    flows = pd.concat([as_flow(pay.loc[(pay["payment_type"] == "Loss") & ~passed_on, ["claim_feature_id", "payment_date", "amount"]]),
                       as_flow(reserves.loc[reserves["reserve_type"] == "Loss", ["claim_feature_id", "transaction_date", "change_amount"]])]) \
        .merge(f, on="claim_feature_id")
    seen = flows.groupby(["company_id", "coverage_group", "loss_year", flows["date"].str[:7]])["v"].sum().unstack() \
        .reindex(columns=periods).fillna(0.0).cumsum(axis=1).stack().rename("known")
    e = est.join(seen, on=["company_id", "coverage_group", "accident_year", "accounting_period"])
    to_date = earned.groupby(year.to_numpy()).cumsum().stack().rename("booked")       # the ledger's earned premium, year to date
    by_year = est.groupby(["accounting_period", "company_id", "accident_year"])["earned_premium"].sum().reset_index()
    by_year = by_year[by_year["accident_year"] == by_year["accounting_period"].str[:4].astype(int)] \
        .join(to_date, on=["accounting_period", "company_id"])
    rep.check("an IBNR estimate uses only what its month end knew: its reported losses are the loss payments (other than "
              "deductible reimbursements) and case reserves dated by then on the year's accidents, its earned premium the "
              "ledger's to that date",
              near(e["reported_incurred"], e["known"].fillna(0.0), 0.011) and near(by_year["earned_premium"], by_year["booked"], 0.011)
              and (est["evaluation_date"] == est["accounting_period"].map(posted)).all() and set(est["accounting_period"]) == set(periods),
              f"{len(periods)} month ends from {est['evaluation_date'].min()} to {est['evaluation_date'].max()}")

    # ---- reinsurance: the treaties
    quota, xol = treaty[treaty["treaty_type"] == "Quota Share"], treaty[treaty["treaty_type"] == "Catastrophe Excess of Loss"]
    years = list(range(start.year, V.year + 1))
    rep.check("the reinsurance program has one quota share and one catastrophe treaty for each year of the extract, from "
              "1 January (or the extract's first day) to 31 December, with a retention below the top of its layer",
              sorted(quota["treaty_year"]) == years and sorted(xol["treaty_year"]) == years and treaty["treaty_id"].is_unique
              and (treaty["effective_date"] == [max(f"{y}-01-01", str(start.date())) for y in treaty["treaty_year"]]).all()
              and (treaty["expiration_date"] == [f"{y}-12-31" for y in treaty["treaty_year"]]).all()
              and quota["cession_pct"].between(1, 99).all() and quota["ceding_commission_pct"].between(0, 60).all()
              and quota["company_id"].isin(companies).all() and xol["company_id"].isna().all()
              and (xol["retention_amount"] > 0).all() and (xol["limit_amount"] > 0).all() and (xol["annual_premium"] > 0).all(),
              f"quota share {quota['cession_pct'].iloc[0]:.0f}% of company {int(quota['company_id'].iloc[0])}; catastrophe layer "
              f"${xol['limit_amount'].iloc[0]:,.0f} excess of ${xol['retention_amount'].iloc[0]:,.0f} in {years[0]}, "
              f"${xol['limit_amount'].iloc[-1]:,.0f} excess of ${xol['retention_amount'].iloc[-1]:,.0f} in {years[-1]}")
    # the catastrophe treaty's subject premium: the annual premium of the terms in force at the end of the day before it
    # incepts as the books then stood (written and not expired), less those then standing canceled; a term canceled for
    # non-payment and reinstated by then is in force. Each term at the rates then booked: its new business or renewal
    # premium and the endorsements booked on it by then, each at its full-term rate (an endorsement writes its change
    # only for what is left of the term)
    tx, pol_months = t["premium_transaction"], t["policy"].set_index("policy_id")["term_months"]
    booked_tx = np.maximum(pd.to_datetime(tx["effective_date"]), pd.to_datetime(tx["processed_date"]))
    of_term = t["policy_term"].set_index("policy_term_id")
    expires = pd.to_datetime(of_term["expiration_date"].reindex(tx["policy_term_id"])).to_numpy()
    begins = pd.to_datetime(of_term["effective_date"].reindex(tx["policy_term_id"])).to_numpy()
    kind_tx = tx["transaction_type"]
    endorsed = (kind_tx == "Endorsement").to_numpy()
    left = (expires - pd.to_datetime(tx["effective_date"]).to_numpy()) / np.timedelta64(1, "D")
    whole = (expires - begins) / np.timedelta64(1, "D")
    annual = tx["written_premium"] * np.where(endorsed, whole / np.maximum(left, 1), 1.0) * 12 / pol_months.reindex(tx["policy_id"]).to_numpy()
    subject_ok, reinstated_in, changes_in = True, [], []
    for _, x in xol.iterrows():
        d = pd.Timestamp(x["effective_date"]) - pd.Timedelta(days=1)
        last = lambda k: booked_tx[(kind_tx == k) & (booked_tx <= d)].groupby(tx["policy_term_id"]).max()
        can, rein = last("Cancellation"), last("Reinstatement")
        standing = can.index[~(rein.reindex(can.index) >= can).to_numpy()]
        on = kind_tx.isin(["New Business", "Renewal"]) & (booked_tx <= d) & (expires > d.to_datetime64())
        live = set(tx.loc[on & ~tx["policy_term_id"].isin(standing), "policy_term_id"])
        added = endorsed & (booked_tx <= d) & tx["policy_term_id"].isin(live)
        reinstated_in.append(int((on & tx["policy_term_id"].isin(rein.index) & ~tx["policy_term_id"].isin(standing)).sum()))
        changes_in.append(float(annual[added].sum()))
        subject_ok &= abs(annual[(on & ~tx["policy_term_id"].isin(standing)) | added].sum() - x["subject_premium"]) <= 1.0
    rep.check("each catastrophe treaty's subject premium is the annual premium of the terms in force the day before it "
              "incepts, as the books then stood: a term canceled is left out, one canceled for non-payment and reinstated "
              "by then is in, and the endorsements booked on the terms by then count at their full-term rate", bool(subject_ok),
              ", ".join(f"{y}: {k:,} reinstated terms in, endorsements ${c:+,.0f}" for y, k, c in zip(xol["treaty_year"], reinstated_in, changes_in)))
    # the quota share: its share of every payment and recovery on the ceding company's claims, by the accident's year;
    # a stale cheque's void, its reissue or its remittance as unclaimed property moves a cheque, not a loss, and is
    # not ceded (the loss was when the cheque was first issued)
    q = quota.assign(company_id=quota["company_id"].astype(int))[["treaty_id", "treaty_year", "company_id", "cession_pct", "ceding_commission_pct"]]
    housekeeping = pay["transaction_type"].isin(["Void", "Reissue", "Unclaimed Property Remittance"])
    p = pay.loc[~housekeeping, ["payment_id", "claim_id", "payment_date", "amount"]].merge(c, on="claim_id")
    ceded = p.merge(q, left_on=["company_id", "loss_year"], right_on=["company_id", "treaty_year"])
    shared = rcv[rcv["payment_id"].notna()].astype({"payment_id": "int64"})
    both = ceded.merge(shared, on="payment_id", how="outer", suffixes=("", "_ceded"), indicator=True)
    rep.check("the quota share cedes its share of every payment and recovery on the ceding company's claims (the company "
              "of the term the loss happened in) from accidents in the extract, to the treaty of the accident's year, on "
              "the payment's date; not a stale cheque's void, reissue or remittance as unclaimed property",
              (both["_merge"] == "both").all() and shared["payment_id"].is_unique and shared["catastrophe_id"].isna().all()
              and not shared["payment_id"].isin(pay.loc[housekeeping, "payment_id"]).any()
              and (both["treaty_id"] == both["treaty_id_ceded"]).all() and (both["company_id"] == both["company_id_ceded"]).all()
              and (both["payment_date"] == both["recovery_date"]).all()
              and near(both["recovery_amount"], both["amount"] * both["cession_pct"] / 100),
              f"{len(shared):,} payments shared, ${shared['recovery_amount'].sum():,.0f} ceded")
    # the catastrophe treaty: each event's payments to date, net of the quota share, through the year's layer
    layer = lambda loss, terms: (loss - terms["retention_amount"]).clip(lower=0, upper=terms["limit_amount"])
    cut = shared.set_index("payment_id")["recovery_amount"].reindex(p["payment_id"]).fillna(0.0).to_numpy()
    storm = p.assign(net=p["amount"] - cut, period=p["payment_date"].str[:7]).dropna(subset=["event"])
    paid_to = storm.groupby(["event", "company_id", "period"])["net"].sum().unstack().reindex(columns=periods).fillna(0.0).cumsum(axis=1)
    part = (q.set_index(["company_id", "treaty_year"])["cession_pct"] / 100) \
        .reindex(pd.MultiIndex.from_frame(c[["company_id", "loss_year"]])).fillna(0.0).to_numpy()
    r = reserves[["claim_id", "transaction_date", "change_amount"]].merge(c.assign(kept=1 - part), on="claim_id").dropna(subset=["event"])
    held_to = (r.groupby(["event", "company_id", "kept", r["transaction_date"].str[:7]])["change_amount"].sum().unstack()
               .reindex(columns=periods).fillna(0.0).cumsum(axis=1))
    held_to = held_to.mul(held_to.index.get_level_values("kept"), axis=0).groupby(level=["event", "company_id"]).sum()
    event_year = t["catastrophe"].set_index("catastrophe_id")["event_date"].str[:4].astype(int)
    terms_of = xol.set_index("treaty_year")
    taken = rcv[rcv["catastrophe_id"].notna()]
    got = taken.assign(period=taken["recovery_date"].str[:7]).groupby(["catastrophe_id", "company_id", "period"])["recovery_amount"].sum() \
        .unstack().reindex(columns=periods).fillna(0.0).cumsum(axis=1)
    ok, reached, unpaid = set(taken["catastrophe_id"]) <= set(paid_to.index.get_level_values(0)), [], {}
    for event, losses in paid_to.groupby(level=0):
        terms = terms_of.loc[event_year[event]]
        losses = losses.droplevel(0)
        due_ = layer(losses.sum(), terms)                                  # the group's recovery to each month end
        have = got.loc[event].reindex(losses.index).fillna(0.0) if event in got.index.get_level_values(0) else losses * 0
        split = losses.clip(lower=0) / losses.clip(lower=0).sum().replace(0, 1)
        rows = taken[taken["catastrophe_id"] == event]
        ok &= near(have.sum(), due_, 0.011) and near(have, split * due_, 0.011) and (rows["treaty_id"] == terms["treaty_id"]).all() \
            and (rows["recovery_date"] == rows["recovery_date"].str[:7].map(posted)).all() and rows["payment_id"].isna().all()
        reached += [event] if due_.max() > 0 else []
        reserve = held_to.loc[event].sum() if event in held_to.index.get_level_values(0) else 0.0
        unpaid[terms["treaty_id"]] = unpaid.get(terms["treaty_id"], 0.0) + layer(losses.sum() + reserve, terms) - due_
    rep.check("the catastrophe treaty pays each event's payments to date (net of the quota share) above the retention and "
              "up to the limit, month by month, split between the companies by their share of them",
              bool(ok), f"{len(reached)} of {paid_to.index.get_level_values(0).nunique()} events reached the layer"
              + (f" ({', '.join(reached)})" if reached else "") + f"; ${taken['recovery_amount'].sum():,.0f} recovered")
    # ---- reinsurance: the monthly accounts
    # the quota share's accounts as its terms give them: every month from the treaty year's first, run-off included
    r_all = reserves[["claim_id", "transaction_date", "change_amount"]].merge(c, on="claim_id")
    case = (r_all.groupby(["company_id", "loss_year", r_all["transaction_date"].str[:7]])["change_amount"].sum().unstack()
            .reindex(columns=periods).fillna(0.0).cumsum(axis=1).stack().rename("case"))
    ibnr = est.groupby(["company_id", "accident_year", "accounting_period"])["ibnr_estimate"].sum().rename("bulk")
    want = q.merge(pd.DataFrame({"accounting_period": periods}), how="cross")
    of_year = want["accounting_period"].str[:4].astype(int)
    want = want.assign(booked=earned.stack().reindex(pd.MultiIndex.from_frame(want[["accounting_period", "company_id"]])).to_numpy())
    want = want.join(case, on=["company_id", "treaty_year", "accounting_period"]).join(ibnr, on=["company_id", "treaty_year", "accounting_period"])
    want, of_year = want[of_year >= want["treaty_year"]], of_year[of_year >= want["treaty_year"]]
    part = want["cession_pct"] / 100
    want = want.assign(premium=(want["booked"] * part).where(of_year == want["treaty_year"], 0.0), case=want["case"].fillna(0.0) * part,
                       bulk=want["bulk"].fillna(0.0) * part)
    amounts = ["ceded_premium", "ceding_commission", "ceded_case_reserve", "ceded_ibnr"]
    account = ["accounting_period", "company_id", "treaty_id"]
    cq = want.merge(ces[ces["treaty_id"].isin(q["treaty_id"])], on=account, how="outer", indicator=True)
    cq[amounts] = cq[amounts].fillna(0.0)
    # the catastrophe treaty's premium: the year's, by the days of each month
    cx = ces[ces["treaty_id"].isin(xol["treaty_id"])]
    spread = xol.merge(pd.DataFrame({"accounting_period": periods}), how="cross")
    first = np.maximum(pd.to_datetime(spread["accounting_period"] + "-01"), pd.to_datetime(spread["effective_date"]))
    last = np.minimum(pd.to_datetime(spread["accounting_period"].map(posted)), pd.to_datetime(spread["expiration_date"]))
    span = (pd.to_datetime(spread["expiration_date"]) - pd.to_datetime(spread["effective_date"])).dt.days + 1
    ceded_x = cx.groupby(["treaty_id", "accounting_period"])["ceded_premium"].sum()
    spread = spread.assign(ceded=ceded_x.reindex(pd.MultiIndex.from_frame(spread[["treaty_id", "accounting_period"]])).fillna(0.0).to_numpy())
    rep.check("ceded premium: the quota share's is its share of the ceding company's earned premium each month, with its "
              "ceding commission; the catastrophe treaty's annual premium is spread evenly over its year",
              (cq["_merge"] != "right_only").all() and near(cq["ceded_premium"], cq["premium"])
              and near(cq["ceding_commission"], cq["ceded_premium"] * cq["ceding_commission_pct"] / 100)
              and near(spread["ceded"], spread["annual_premium"] * ((last - first).dt.days + 1).clip(lower=0) / span, 0.031)
              and abs(spread["ceded"].sum() - cx["ceded_premium"].sum()) < 0.005 and (cx["ceded_premium"] >= 0).all()
              and (cx["ceding_commission"] == 0).all() and (cx["ceded_ibnr"] == 0).all()
              and len(cx) + int(ces["treaty_id"].isin(q["treaty_id"]).sum()) == len(ces) and not ces.duplicated(account).any(),
              f"quota share ${cq['ceded_premium'].sum():,.0f} less ${cq['ceding_commission'].sum():,.0f} commission; "
              f"catastrophe treaty ${cx['ceded_premium'].sum():,.0f}")
    layer_unpaid = cx.groupby(["treaty_id", "accounting_period"])["ceded_case_reserve"].sum().unstack() \
        .reindex(index=xol["treaty_id"], columns=periods).fillna(0.0)
    expected = pd.DataFrame(unpaid, index=periods).T.reindex(index=xol["treaty_id"]).fillna(0.0)
    rep.check("ceded reserves are the reinsurers' share of the reserves at each month end: the quota share's part of the case "
              "and bulk reserves on the treaty year's accidents, and what the catastrophe layer would pay on an event's "
              "case reserves beyond what it has paid",
              near(cq["ceded_case_reserve"], cq["case"]) and near(cq["ceded_ibnr"], cq["bulk"])
              and near(layer_unpaid, expected, 0.031) and (ces[["ceded_case_reserve", "ceded_ibnr"]] >= 0).all().all(),
              f"${ces.loc[ces['accounting_period'] == periods[-1], ['ceded_case_reserve', 'ceded_ibnr']].sum().sum():,.0f} at the valuation date")
    # ---- reinsurance in the ledger: the journals are the accounts, settled in the middle of the next month
    settle = ces["accounting_period"].map(after)
    settled = ces["settlement_date"].notna()
    ces_ = ces.assign(owed=ces["ceded_premium"] - ces["ceding_commission"], reserve=ces["ceded_case_reserve"] + ces["ceded_ibnr"],
                      paid_in=ces["settlement_date"].astype("string").str[:7])
    recoveries = rcv.assign(accounting_period=rcv["recovery_date"].str[:7])
    of_account = recoveries.groupby(account)["recovery_amount"].sum()            # a month's recoveries are settled with its account
    ces_["recovered"] = of_account.reindex(pd.MultiIndex.from_frame(ces_[account])).fillna(0.0).to_numpy()
    reserve = by_period(ces_, "reserve")
    rep.check("the reinsurance journals are the monthly accounts: premium ceded less ceding commission is owed to the "
              "reinsurers, their share of paid losses is recoverable, and each month's balance is settled in the middle "
              "of the next; what is not yet settled is the ledger's reinsurance payable and recoverable",
              near(moved(4020), by_period(ces_, "ceded_premium"), 0.02) and near(-moved(6110), by_period(ces_, "ceding_commission"), 0.02)
              and near(-moved(5300), by_period(recoveries, "recovery_amount"), 0.02)
              and near(moved(1310), reserve.diff().fillna(reserve.iloc[0]), 0.02) and near(-moved(5310), moved(1310))
              and near(moved(2600, "Reinsurance settlements"), by_period(ces_[settled], "owed", "paid_in"), 0.02)
              and near(-moved(1300, "Reinsurance settlements"), by_period(ces_[settled], "recovered", "paid_in"), 0.02)
              and near(owed(2600), by_period(ces_[~settled], "owed").sum(), 0.02)
              and near(-owed(1300), by_period(ces_[~settled], "recovered").sum(), 0.02) and near(-owed(1310), reserve.iloc[-1], 0.02)
              and (ces.loc[settled, "settlement_date"] == settle[settled].dt.strftime("%Y-%m-%d")).all() and (settle[~settled] > V).all()
              and of_account.index.isin(pd.MultiIndex.from_frame(ces[account])).all(),
              f"${owed(2600).sum():,.0f} payable, ${-owed(1300).sum():,.0f} recoverable on paid and ${-owed(1310).sum():,.0f} "
              f"on unpaid losses at the valuation date; {int(settled.sum()):,} of {len(ces):,} accounts settled")
    last_day = str(V.date())
    rep.check("nothing in the bulk reserve and reinsurance tables is dated after the valuation date",
              (est["evaluation_date"] <= last_day).all() and (rcv["recovery_date"] <= last_day).all()
              and (ces["settlement_date"].astype("string").dropna() <= last_day).all() and (treaty["effective_date"] <= last_day).all()
              and (ces["accounting_period"] <= last_day[:7]).all())


MIN_POLICIES_FOR_CALIBRATION = 20_000   # smaller books have too few claims for the calibration bands
MIN_AGENCY_CAR_YEARS = 500              # agencies compared with each other on their expected loss ratio


class Report:
    """Integrity checks (check) always count. Calibration bands (band) are statistical: on a small book
    a miss is reported as a warning rather than a failure."""

    def __init__(self, calibrate: bool = True) -> None:
        self.failures = self.warnings = 0
        self.calibrate = calibrate
        self.bands = []                 # every band's figure, for --json (scripts/seed_spread.py)

    def check(self, label: str, ok: bool, detail: str = "", statistical: bool = False) -> None:
        soft = statistical and not self.calibrate
        self.failures += not ok and not soft
        self.warnings += not ok and soft
        print(f"  [{'ok' if ok else 'warn' if soft else 'FAIL'}] {label}{(': ' + detail) if detail else ''}")

    def band(self, label: str, value: float, band: tuple[float, float], fmt: str = "{:,.2f}", key: str = None) -> None:
        """key: a name for the figure that stays the same from run to run, where the label includes figures."""
        ok = bool(band[0] <= value <= band[1])
        self.bands.append({"key": key or label, "value": float(value), "low": band[0], "high": band[1], "ok": ok,
                           "percent": "%" in fmt})
        self.check(label, ok, f"{fmt.format(value)} (target {fmt.format(band[0])} to {fmt.format(band[1])})", statistical=True)


def payload_hash(folder: Path, pattern: str) -> str:
    """The generator's content hash (run_summary.json "hash_method"), worked out here independently."""
    digest = hashlib.sha256()
    for f in sorted(folder.glob(pattern)):
        digest.update(f.relative_to(folder).as_posix().encode() + f.read_bytes())
    return digest.hexdigest()[:16]


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", type=Path, default=Path(__file__).resolve().parent / "output")
    ap.add_argument("--json", type=Path, help="also write every calibration band's figure to this file")
    args = ap.parse_args()
    out = args.out
    summary = json.loads((out / "run_summary.json").read_text())
    start, valuation = np.datetime64(summary["start"]), np.datetime64(summary["valuation"])
    t = rebuild(load(out), start, valuation)          # the totals an analyst works out from the records
    pol, term, risk = t["policy"], t["policy_term"], t["exposure"]
    drv, veh, loc = t["driver"], t["insured_vehicle"], t["location"]
    clm, feat, pay = t["claim"], t["claim_feature"], t["claim_payment"]
    inc, ledger = t["driver_incident"], t["premium_transaction"]
    reserves, quotes, vmy = t["claim_reserve_transaction"], t["quote"], t["vehicle_model_year"]
    enrol, tscores = t["telematics_enrollment"], t["telematics_score"]
    offers = t["renewal_offer"]
    inv, rec, emp, vend = t["billing_invoice"], t["billing_receipt"], t["employee"], t["vendor"]
    agency, contact = t["agency"], t["customer_contact"]
    gl, acct, stmt, rates = t["gl_journal"], t["gl_account"], t["agency_statement"], t["rate_change"]
    truth = pd.read_csv(out / "answer_key" / "exposure_truth.csv")
    plan = json.loads((out / "answer_key" / "rating_plan.json").read_text())
    pd.set_option("display.width", 200)
    rep = Report(calibrate=len(pol) >= MIN_POLICIES_FOR_CALIBRATION)
    if not rep.calibrate:
        print(f"note: {len(pol):,} policies is too few to hold calibration bands; misses are warnings, integrity checks still count")
    if "tables_hash" in summary:
        build = summary.get("build", {})
        print(f"\nBUILD\n  source {build.get('source_revision')} (modified: {build.get('source_modified')}), python {build.get('python')}, "
              f"numpy {build.get('numpy')}, pandas {build.get('pandas')}")
        key = out / "answer_key"
        rep.check("the CSV files are the ones the generator wrote (their hashes match run_summary.json)",
                  payload_hash(out, "*.csv") == summary["tables_hash"]
                  and (not key.is_dir() or payload_hash(key, "*.csv") == summary["answer_key_hash"]),
                  f"tables {summary['tables_hash']}" + (f", answer key {summary['answer_key_hash']}" if key.is_dir() else ""))

    print("\nSIZE")
    cy = risk["earned_exposure"].sum()
    ep = risk["earned_premium"].sum()
    print(f"  {len(pol):,} policies, {len(term):,} policy terms, {len(veh):,} vehicles, {len(drv):,} drivers")
    print(f"  {cy:,.0f} earned car-years, ${ep:,.0f} earned premium, {len(clm):,} claims, {len(feat):,} coverage features")
    term_years = (pd.to_datetime(term["expiration_date"]) - pd.to_datetime(term["effective_date"])).dt.days.sum() / 365.25
    written = term["written_premium"].sum() + term["endorsement_premium"].sum()
    print(f"  average premium ${ep / cy:,.0f} per car-year, ${written / term_years:,.0f} per policy-year")
    # each risk row earns from its cover start (or the extract start, if later) for its earned exposure
    r_start = np.maximum(pd.to_datetime(risk["coverage_start_date"]).to_numpy(), start)
    r_days = np.round(risk["earned_exposure"].to_numpy() * 365.25).astype(int)
    r_end = r_start + r_days.astype("timedelta64[D]")

    print("\nINTEGRITY")
    integrity_links(rep, risk, term, veh, drv, clm, feat, pay, reserves)
    c = clm.merge(term, on="policy_term_id")
    end = c["cancel_date"].fillna(c["expiration_date"])
    rep.check("every loss date falls inside its policy term", ((c["loss_date"] >= c["effective_date"]) & (c["loss_date"] < end)).all())
    rep.check("report date is on or after loss date", (clm["report_date"] >= clm["loss_date"]).all())
    rep.check("no negative premiums", (risk[[x for x in risk.columns if x.endswith("_premium")]] >= 0).all().all())
    cov_ok = feat.merge(clm[["claim_id", "exposure_id", "cause_of_loss"]], on="claim_id").merge(risk, on="exposure_id")
    rep.check("physical damage, rental, towing, uninsured motorist property damage and gap claims only on risk rows "
              "carrying that coverage",
              all((cov_ok.loc[cov_ok["coverage_code"] == k, col] > 0).all() for k, col in
                  (("COLL", "collision_premium"), ("COMP", "comprehensive_premium"), ("RENT", "rental_premium"),
                   ("TOW", "towing_premium"), ("UMPD", "umpd_premium"), ("GAP", "gap_premium"))))
    integrity_limits(rep, cov_ok)
    integrity_reserve_sharing(rep, cov_ok, pay, reserves)
    integrity_records(rep, risk, veh, pay, stmt, quotes, inv, rec, vend, feat, reserves, offers, term)
    integrity_people(rep, pol, term, drv, inc)
    age = (pd.to_datetime(drv["added_date"]) - pd.to_datetime(drv["date_of_birth"])).dt.days.to_numpy() / 365.25
    rep.check("all drivers are 16 or older when first insured", age.min() >= 16, f"youngest {age.min():.1f}, oldest {age.max():.1f}")
    integrity_lifecycle(rep, risk, term, pol, veh, drv, clm, feat, pay, inc, r_start, r_end, valuation)
    integrity_claims_and_quotes(rep, term, veh, clm, feat, reserves, quotes)
    integrity_quote_versions(rep, quotes, term, pol)
    vt = out / "answer_key" / "insured_vehicle_truth.csv"
    integrity_vehicles(rep, vmy, veh, risk, clm, pd.read_csv(vt) if vt.exists() else None, pol=pol)
    # a car's use and mileage are what its last period rated by the valuation date was rated on
    by_v = risk[risk["coverage_start_date"] <= str(pd.Timestamp(valuation).date())]
    last = by_v[by_v["coverage_start_date"] == by_v.groupby("insured_vehicle_id")["coverage_start_date"].transform("max")]
    both = last.merge(veh[["insured_vehicle_id", "annual_mileage", "primary_use"]], on="insured_vehicle_id")
    match = ((both["annual_mileage"] == both["rated_annual_mileage"]) & (both["primary_use"] == both["rated_primary_use"]))
    changed = risk.groupby("insured_vehicle_id")["rated_annual_mileage"].nunique()
    rep.check("each vehicle's use and mileage are those its latest period by the valuation date was rated on",
              bool(match.groupby(both["insured_vehicle_id"]).any().all()),
              f"{(changed > 1).sum():,} vehicles rated on more than one mileage over time")
    # recoveries repay what has been paid: on no day has a feature recovered more than it had paid in loss by then
    ahead = recoveries_ahead(pay)
    rep.check("on no day has a feature recovered (salvage and subrogation) more than it had paid in loss by then",
              len(ahead) == 0, f"{len(ahead):,} features ahead on some day")
    # a car handed to another driver is driven as they drive: its mileage or use is declared again
    e = risk.sort_values(["insured_vehicle_id", "coverage_start_date", "exposure_id"], kind="stable")
    before = e.groupby("insured_vehicle_id")[["driver_id", "rated_annual_mileage", "rated_primary_use"]].shift(1)
    switch = before["driver_id"].notna() & (e["driver_id"] != before["driver_id"])
    redrawn = ((e["rated_annual_mileage"] != before["rated_annual_mileage"])
               | (e["rated_primary_use"] != before["rated_primary_use"]))[switch]
    rep.check("most cars that pass to another driver are rated on a newly declared mileage or use (a redraw can land "
              "on the same rounded figure)", len(redrawn) == 0 or redrawn.mean() >= 0.5,
              f"{switch.sum():,} driver switches on kept cars, {redrawn.mean():.0%} re-rated" if len(redrawn) else "none")
    # the policy's own people's features (medical payments, uninsured motorist) name the listed driver they are for:
    # the claim's driver as the first claimant, or a household member on the policy riding along
    own = feat.dropna(subset=["injured_driver_id"]).astype({"injured_driver_id": "int64"}).merge(clm[["claim_id", "policy_id", "involved_driver_id", "loss_date"]],
                                                          on="claim_id")
    who = drv.set_index("driver_id").reindex(own["injured_driver_id"])
    loss = pd.to_datetime(own["loss_date"]).to_numpy()
    aboard = ((who["policy_id"].to_numpy() == own["policy_id"].to_numpy())
              & (pd.to_datetime(who["added_date"]).to_numpy() <= loss) & ~(pd.to_datetime(who["removed_date"]).to_numpy() <= loss))
    first = own["claimant_number"] == 1
    rep.check("a feature's injured driver is on the claim's policy on the loss date, only on medical payments and "
              "uninsured motorist features, and the first claimant is the claim's driver",
              bool(aboard.all() and own["coverage_code"].isin(["MED", "UM"]).all()
                   and (own.loc[first, "injured_driver_id"] == own.loc[first, "involved_driver_id"]).all()),
              f"{len(own):,} features for the policy's own people, {(~first).sum():,} for a household member riding along")
    # someone killed in a crash, at the wheel or riding along, is recorded as deceased, leaving the policy within a
    # month of the crash (or after the valuation date), and drives in no later claim
    fatal = own[own["injury_type"] == "Fatality"].drop_duplicates(["claim_id", "injured_driver_id"]).merge(
        drv[["driver_id", "removal_reason", "removed_date"]], left_on="injured_driver_id", right_on="driver_id", how="left")
    after = (pd.to_datetime(fatal["removed_date"]) - pd.to_datetime(fatal["loss_date"])).dt.days
    not_yet = fatal["removed_date"].isna() & ((pd.Timestamp(valuation) - pd.to_datetime(fatal["loss_date"])).dt.days < 31)
    passenger = fatal["injured_driver_id"] != fatal["involved_driver_id"]
    later = clm.merge(fatal[["injured_driver_id", "loss_date"]].rename(columns={"loss_date": "died_in"}),
                      left_on="involved_driver_id", right_on="injured_driver_id")
    later = later[(later["loss_date"] > later["died_in"]) & later["cause_of_loss"].isin(["AF_MV", "AF_SV", "NAF"])]
    rep.check("someone killed in a crash, at the wheel or riding along, is recorded as deceased, leaving the policy "
              "within a month of the crash, and drives in no later crash",
              bool((((fatal["removal_reason"] == "Deceased") & after.between(1, 31)) | not_yet).all()) and len(later) == 0,
              f"{len(fatal):,} people killed in {fatal['claim_id'].nunique():,} crashes ({int(passenger.sum()):,} riding "
              f"along); {(feat['injury_type'] == 'Fatality').sum():,} fatality features in all")
    # a rental is paid once the car is returned: no sooner after the loss than its cost at the daily limit allows
    rent = feat.loc[feat["coverage_code"] == "RENT", ["claim_feature_id", "claim_id"]].merge(
        clm[["claim_id", "loss_date", "exposure_id"]], on="claim_id").merge(risk[["exposure_id", "rental_reimbursement"]], on="exposure_id")
    lp = pay[pay["payment_type"] == "Loss"]
    rent = rent.assign(paid=rent["claim_feature_id"].map(lp.groupby("claim_feature_id")["amount"].sum()).fillna(0),
                       last=rent["claim_feature_id"].map(lp[lp["transaction_type"] != "Void"].groupby("claim_feature_id")["payment_date"].max()))
    rent = rent[rent["paid"] > 0]
    least = np.ceil(rent["paid"] / rent["rental_reimbursement"].str.split("/").str[0].astype(float) - 1e-9)
    elapsed = (pd.to_datetime(rent["last"]) - pd.to_datetime(rent["loss_date"])).dt.days
    rep.check("a rental is paid in full only once enough days have passed since the loss for it to cost that much at "
              "its daily limit", bool((elapsed >= least).all()),
              f"{len(rent):,} paid rentals, median {elapsed.median():.0f} days from loss to payment")
    storm = clm.dropna(subset=["catastrophe_id"]).merge(t["catastrophe"], on="catastrophe_id")
    rep.check("a catastrophe claim's loss is on its event's day, within the storm's hours",
              (storm["loss_date"] == storm["event_date"]).all()
              and storm["loss_time"].between(storm["start_time"], storm["end_time"]).all(),
              f"{len(storm):,} catastrophe claims")
    integrity_telematics(rep, enrol, tscores, risk, term, pd.Timestamp(valuation), pol, veh, drv)
    integrity_renewals(rep, offers, term, risk, valuation, veh, clm, feat)
    integrity_calendar(rep, term, clm, feat, pay, reserves, inc, drv, ledger, contact, emp, agency, t["producer"], inv)
    integrity_identifiers(rep, pol, term, drv, veh, risk, clm, feat, quotes, vmy)
    integrity_billing(rep, inv, rec, term, ledger, pol, valuation, contact)
    integrity_payments(rep, pay, clm, feat, emp, vend, ledger, agency, pol, term)
    integrity_payees(rep, pay, clm, feat, veh, drv)
    integrity_audit_records(rep, t, valuation)
    integrity_audit_v119(rep, t, valuation, out)
    integrity_animal_drivers(rep, clm, risk, pol)
    integrity_audit_v1111(rep, t, valuation)
    integrity_audit_v1112(rep, t, valuation)
    integrity_audit_v1113(rep, t, valuation)
    integrity_audit_v1114(rep, t, valuation, truth)
    integrity_audit_v1115(rep, t, valuation, pd.read_csv(vt) if vt.exists() else None)
    integrity_audit_v1117(rep, t, valuation, pd.read_csv(vt) if vt.exists() else None)
    ft = out / "answer_key" / "claim_feature_truth.csv"
    integrity_audit_v1118_reserves(rep, t, valuation, pd.read_csv(ft) if ft.exists() else None, start)
    integrity_audit_v1118_renewals(rep, t, valuation)
    integrity_audit_v1118_ledger(rep, t, valuation)
    integrity_audit_v1118_claims(rep, t, valuation)
    integrity_audit_v1118_transfers(rep, t, valuation)
    integrity_audit_v1118_vehicles(rep, t, valuation, pd.read_csv(vt) if vt.exists() else None, start=start)
    integrity_audit_v1119_billing(rep, t, valuation)
    integrity_audit_v1119_claims(rep, t, valuation)
    integrity_audit_v1119_policies(rep, t, valuation, pd.read_csv(vt) if vt.exists() else None)
    integrity_audit_a43648e_claims(rep, t, valuation)
    integrity_reinstatement(rep, t, valuation)
    integrity_coverage_changes(rep, t, valuation)
    calibration_work_changes(rep, t)
    integrity_account_changes(rep, t, valuation)
    integrity_agency_terminations(rep, t, valuation)
    integrity_claim_files(rep, t, valuation)
    integrity_claim_economics(rep, t, valuation)
    integrity_new_coverages(rep, t, valuation)
    integrity_vehicle_finance(rep, t, valuation, pd.read_csv(vt) if vt.exists() else None)
    integrity_ledger(rep, gl, acct, stmt, ledger, pol, term, inv, rec, pay, clm, feat, reserves, agency, start, valuation)
    integrity_ledger_extension(rep, t, valuation)
    filed = plan["filed_discounts"]
    rep.check("the rating plan charges the filed discounts and surcharges, on the coverages they are filed for",
              all(list(plan["relativities"][cov][k].values()) == (list(d["factors"].values()) if cov in d["coverages"]
                                                                  else [1.0] * len(d["factors"]))
                  for k, d in filed.items() for cov in plan["relativities"]),
              "; ".join(f"{k} {list(d['factors'].values())}" for k, d in filed.items()))
    agent_of = pol.merge(t["agency"][["agency_id", "appointment_date"]], on="agency_id", how="left").merge(
        t["producer"][["producer_id", "agency_id", "start_date"]], on="producer_id", how="left", suffixes=("", "_producer"))
    sold = agent_of[agent_of["producer_id"].notna()]
    # (the producer servicing a policy today may have started after it was written: who wrote it, and who has had it
    # since, is its producer history, checked by integrity_producers)
    rep.check("a policy is written by an appointed agency, and serviced by a producer of that agency",
              (agent_of["original_inception_date"] >= agent_of["appointment_date"]).all()
              and (sold["agency_id"] == sold["agency_id_producer"]).all(),
              f"{len(t['producer']):,} producers, {(t['producer']['start_date'] >= '2022').sum():,} hired since 2022")
    integrity_producers(rep, t, valuation)
    first_tx = ledger[ledger["transaction_type"].isin(["New Business", "Renewal"])].groupby("policy_term_id")["written_premium"].sum()
    gap = term["written_premium"] - first_tx.reindex(term["policy_term_id"]).fillna(0).to_numpy()
    rep.check("each term's written premium is its new-business or renewal transaction",
              (gap.abs() <= 0.005).all(), f"{ledger['transaction_type'].value_counts().to_dict()}")

    print("\nFREQUENCY AND SEVERITY (paid claims by coverage: accidents in the extract, every deductible and cause, loss only)")
    f_all = feat.merge(clm[["claim_id", "exposure_id", "loss_date", "catastrophe_id", "cause_of_loss"]], on="claim_id")
    # claims open when the extract begins come from accidents before it, outside the exposure it earns: measures by
    # accident leave them out; the calendar-year benchmark counts their payments, as the published figures do
    f = f_all[pd.to_datetime(f_all["loss_date"]).to_numpy() >= start]
    has = {"BI": risk["bi_premium"] > 0, "PD": risk["pd_premium"] > 0, "UM": risk["um_premium"] > 0,
           "MED": risk["med_pay_premium"] > 0, "COLL": risk["collision_premium"] > 0, "COMP": risk["comprehensive_premium"] > 0,
           "RENT": risk["rental_premium"] > 0, "TOW": risk["towing_premium"] > 0, "UMPD": risk["umpd_premium"] > 0,
           "GAP": risk["gap_premium"] > 0}
    prem_col = {"BI": "bi_premium", "PD": "pd_premium", "UM": "um_premium", "MED": "med_pay_premium",
                "RENT": "rental_premium", "TOW": "towing_premium", "UMPD": "umpd_premium", "GAP": "gap_premium",
                "COLL": "collision_premium", "COMP": "comprehensive_premium"}
    share = risk["earned_premium"] / risk["total_premium"]
    exp_total = 0.0
    print(f"  {'coverage':9s}{'car-years':>11s}{'claims/100':>12s}{'avg paid':>10s}{'loss ratio':>12s}{'actual/expected':>17s}")
    for k in ["BI", "PD", "UM", "MED", "COLL", "COMP", "RENT", "TOW", "UMPD", "GAP"]:
        g = f[f["coverage_code"] == k]
        gp = g[g["paid_loss"] > 0]
        years = risk.loc[has[k], "earned_exposure"].sum()
        e_prem = (risk[prem_col[k]] * share).sum()
        expected = truth[f"expected_loss_{k.lower()}"].sum()
        noncat = g[g["catastrophe_id"].isna()]["net_incurred_loss"].sum()
        if not (years > 0 and e_prem > 0 and expected > 0):       # a coverage no one carries in a very small book
            print(f"  {k:9s}{years:11,.0f}")
            continue
        print(f"  {k:9s}{years:11,.0f}{len(gp) / years * 100:12.2f}{gp['paid_loss'].mean() if len(gp) else 0.0:10,.0f}"
              f"{g['net_incurred_loss'].sum() / e_prem:12.1%}{noncat / expected:17.3f}")
        if k in TARGETS:
            rep.band(f"{k} frequency per 100 car-years (tuning band)", len(gp) / years * 100, TARGETS[k]["freq"])
            rep.band(f"{k} average paid loss (tuning band)", gp["paid_loss"].mean(), TARGETS[k]["sev"], "{:,.0f}")
        exp_total += expected
    noncat_all = f[f["catastrophe_id"].isna()]["net_incurred_loss"].sum()
    rep.band("non-catastrophe incurred vs answer-key expected (all coverages)", noncat_all / exp_total, (0.93, 1.07), "{:.3f}")

    print("\nBENCHMARK COMPARISON (Triple-I / ISO definitions: paid claims by calendar year, liability with LAE, "
          f"physical damage at a ${BENCHMARK_DEDUCTIBLE} deductible net of salvage and subrogation, comprehensive without wind and water)")
    benchmark(rep, risk, f_all, pay, r_start, r_end, pd.Timestamp(valuation).year - 1)
    illinois(rep, risk, r_start, r_end)

    print("\nLOSS RATIO BY ACCIDENT YEAR (net incurred as of the valuation date / earned premium; losses exclude LAE,\n"
          "which is shown beside it; add the two for a loss-and-LAE ratio; neither is a combined ratio)")
    s, e, days = r_start, r_end, r_days
    rate = np.divide(risk["earned_premium"].to_numpy(), days, out=np.zeros(len(risk)), where=days > 0)
    loss_year = pd.to_datetime(clm["loss_date"]).dt.year
    years = sorted(loss_year[loss_year >= pd.Timestamp(start).year].unique())
    lr, cat_lr = {}, {}
    for y in years:
        a, b = np.datetime64(f"{y}-01-01"), np.datetime64(f"{y + 1}-01-01")
        overlap = (np.minimum(e, b) - np.maximum(s, a)).astype("timedelta64[D]").astype(int).clip(0)
        prem = (overlap * rate).sum()
        m = loss_year == y
        lr[y] = clm.loc[m, "net_incurred_loss"].sum() / prem
        cat = cat_lr[y] = clm.loc[m & clm["catastrophe_id"].notna(), "net_incurred_loss"].sum() / prem
        print(f"  {y}: earned premium ${prem:>12,.0f}   car-years {(overlap * (days > 0)).sum() / 365.25:>8,.0f}   "
              f"loss ratio {lr[y]:6.1%}   (catastrophe {cat:5.1%})   LAE ratio {clm.loc[m, 'paid_expense'].sum() / prem:5.1%}")
    full = [y for y in years if y < years[-1]]
    exp_loss = truth.set_index("exposure_id")["expected_loss_total"].reindex(risk["exposure_id"]).to_numpy()
    exp_rate = np.divide(exp_loss, days, out=np.zeros(len(risk)), where=days > 0)
    for y in full:
        a_, b_ = np.datetime64(f"{y}-01-01"), np.datetime64(f"{y + 1}-01-01")
        overlap = (np.minimum(e, b_) - np.maximum(s, a_)).astype("timedelta64[D]").astype(int).clip(0)
        expected_lr = (overlap * exp_rate).sum() / (overlap * rate).sum()
        # the answer key's expected losses leave out the (fictional, dated) catastrophes, so they are compared
        # with the year's losses excluding catastrophes
        rep.band(f"{y} loss ratio excluding catastrophes ({lr[y] - cat_lr[y]:.1%}) relative to its expected "
                 f"({expected_lr:.1%})", (lr[y] - cat_lr[y]) / expected_lr, ACTUAL_TO_EXPECTED_BAND, "{:.2f}",
                 key=f"{y} loss ratio excluding catastrophes relative to its expected")
    for y, b in INDUSTRY_LOSS_RATIO_BAND.items():
        a_, b_ = np.datetime64(f"{y}-01-01"), np.datetime64(f"{y + 1}-01-01")
        overlap = (np.minimum(e, b_) - np.maximum(s, a_)).astype("timedelta64[D]").astype(int).clip(0)
        if y in years and y < years[-1]:     # industry ratios include catastrophes: the year's are added
            rep.band(f"{y} expected loss ratio (answer key) plus catastrophes vs industry",
                     (overlap * exp_rate).sum() / (overlap * rate).sum() + cat_lr[y], b, "{:.1%}")
    in_extract = pd.to_datetime(clm["loss_date"]) >= pd.Timestamp(start)      # the warm-up's 2021 accidents earned no premium here
    rep.band("overall loss ratio", clm.loc[in_extract, "net_incurred_loss"].sum() / ep, OVERALL_LOSS_RATIO_BAND, "{:.1%}")
    whole = pd.Timestamp(valuation).strftime("%m-%d") == "12-31"
    print(f"  note: {years[-1]} is {'the latest accident year, the least developed' if whole else 'a partial year'}: its "
          "claims not yet reported are missing and its injury claims are young, so it looks better than it will develop.")
    # the book in force on the start date is there from day one: no artificial ramp-up in the first year
    bounds = (start.astype("M8[M]") + np.arange(13).astype("timedelta64[M]")).astype("M8[D]")
    per_day = [(np.minimum(e, b) - np.maximum(s, a)).astype(int).clip(0).sum() / (b - a).astype(int)
               for a, b in zip(bounds[:-1], bounds[1:])]
    rep.band("first month's exposure relative to the first year's average", per_day[0] / np.mean(per_day), (0.85, 1.15), "{:.2f}")

    print("\nBOOK PROFILE")
    age_now = age
    print(f"  drivers: {np.mean(age_now < 25):.1%} under 25, {np.mean(age_now >= 65):.1%} 65+, median age {np.median(age_now):.0f}, "
          f"{(drv.gender == 'M').mean():.1%} male, {(drv['marital_status'] == 'M').mean():.1%} married")
    rep.band("share of drivers with no violation in 3 years", (drv["prior_violations"] == 0).mean(), (0.78, 0.90), "{:.1%}")
    rep.band("share of drivers with no at-fault accident in 3 years", (drv["prior_accidents"] == 0).mean(), (0.86, 0.95), "{:.1%}")
    vage = pd.to_datetime(veh["added_date"]).dt.year.to_numpy() - \
        vmy.set_index("vehicle_model_year_id")["model_year"].reindex(veh["vehicle_model_year_id"]).to_numpy()
    print(f"  vehicles: mean age {vage.mean():.1f} years, {(veh['collision_coverage'] == 'Y').mean():.1%} with collision, "
          f"{(veh['comprehensive_coverage'] == 'Y').mean():.1%} with comprehensive, {(veh['removed_date'].isna()).sum() / len(pol):.2f} per policy, removals {veh['removal_reason'].value_counts().to_dict()}")
    now = risk[(pd.to_datetime(risk["coverage_start_date"]) <= valuation) & (pd.to_datetime(risk["coverage_end_date"]) > valuation)]
    print(f"  BI limits of the cars in force at the valuation date: {now['bi_limit'].value_counts(normalize=True).round(3).to_dict()}")
    print(f"  underwriting company mix: {pol['company_id'].value_counts(normalize=True).sort_index().round(3).to_dict()}")
    ended = term[(pd.to_datetime(term["expiration_date"]) <= pd.Timestamp(valuation))]
    lapsed = ended["cancel_date"].notna() | ended["nonrenewal_reason"].notna()
    months = (pd.to_datetime(ended["expiration_date"]) - pd.to_datetime(ended["effective_date"])).dt.days / 30.44
    annual_retention = float(np.exp(np.log(1 - lapsed.mean()) * 12 / months.mean()))
    rep.band("annualized policy retention", annual_retention, (0.78, 0.90), "{:.1%}")
    print(f"  cancellations: {term['cancel_reason'].value_counts().to_dict()}; non-renewals: {term['nonrenewal_reason'].value_counts().to_dict()}")
    print(f"  claims: {(clm['claim_status'] == 'Open').mean():.1%} open at valuation; cause mix "
          f"{clm['cause_of_loss'].value_counts(normalize=True).round(3).head(8).to_dict()}")

    print("\nRISK SIGNAL (does the data reward analysis?)")
    r = risk.merge(truth, on="exposure_id")
    cl = clm.groupby("exposure_id")["net_incurred_loss"].sum().reindex(r["exposure_id"]).fillna(0).to_numpy()
    r["loss"] = cl
    young = r["rated_driver_age"] < 21
    for label, m in [("drivers under 21", young), ("drivers 30-64", (r["rated_driver_age"] >= 30) & (r["rated_driver_age"] < 65)),
                     ("1+ at-fault accident", r["rated_at_fault_accidents"] > 0), ("clean record", (r["rated_at_fault_accidents"] == 0) & (r["rated_violation_points"] == 0))]:
        g = r[m]
        print(f"  {label:22s} loss ratio {g.loss.sum() / g['earned_premium'].sum():6.1%}   expected {g['expected_loss_total'].sum() / g['earned_premium'].sum():6.1%}"
              f"   claims per 100 car-years {clm['exposure_id'].isin(g['exposure_id']).sum() / g['earned_exposure'].sum() * 100:5.1f}")
    for label, m in [("telematics: not enrolled", r["telematics_enrolled"] == "N"), ("telematics: enrolled", r["telematics_enrolled"] == "Y"),
                     ("  discount 0-10%", (r["telematics_enrolled"] == "Y") & (r["telematics_discount_pct"] <= 10)),
                     ("  discount 11-20%", r["telematics_discount_pct"].between(11, 20)),
                     ("  discount 21-30%", r["telematics_discount_pct"].between(21, 30))]:
        g = r[m]
        print(f"  {label:22s} loss ratio {g.loss.sum() / g['earned_premium'].sum():6.1%}   expected {g['expected_loss_total'].sum() / g['earned_premium'].sum():6.1%}"
              f"   car-years {g['earned_exposure'].sum():9,.0f}   average premium ${g['earned_premium'].sum() / g['earned_exposure'].sum():,.0f}")
    # what the hidden stability, the new-customer effect and the agencies' book quality leave in the data
    elr = lambda g: g["expected_loss_total"].sum() / g["earned_premium"].sum()
    # (the payment plan each row's own term was on: policy.payment_plan is only the latest term's)
    r = r.merge(term[["policy_term_id", "business_type", "payment_plan"]], on="policy_term_id").merge(
        pol[["policy_id", "distribution_channel", "agency_id"]], on="policy_id")
    new_b, ren_b = r[r["business_type"] == "New"], r[r["business_type"] == "Renewal"]
    print(f"  new business expected loss ratio {elr(new_b):.1%}, renewals {elr(ren_b):.1%}; by channel "
          + ", ".join(f"{k} {elr(g):.1%}" for k, g in r.groupby("distribution_channel"))
          + "; by payment plan " + ", ".join(f"{k} {elr(g):.1%}" for k, g in r.groupby("payment_plan")))
    rep.band("new business expected loss ratio above renewals (points)", (elr(new_b) - elr(ren_b)) * 100, (5.0, 16.0), "{:.1f}")
    # agencies with enough business for their own mix not to dominate (most independent agencies are small)
    big = r.groupby("agency_id")["earned_exposure"].sum().loc[lambda x: x >= MIN_AGENCY_CAR_YEARS].index
    by_agency = r[r["agency_id"].isin(big)].groupby("agency_id").apply(elr, include_groups=False)
    rep.band(f"spread of expected loss ratio across the {len(by_agency)} agencies with {MIN_AGENCY_CAR_YEARS:,}+ car-years "
             "(90th less 10th percentile, points)", (by_agency.quantile(0.9) - by_agency.quantile(0.1)) * 100, (6.0, 25.0), "{:.1f}",
             key=f"spread of expected loss ratio across agencies with {MIN_AGENCY_CAR_YEARS:,}+ car-years (90th less 10th percentile, points)")
    market_cycle(rep, quotes, term, clm, offers, list(zip(rates.iloc[:, 0], rates.iloc[:, 1])), valuation)
    decided = offers[(offers["underwriting_decision"] == "Renew") & offers["outcome"].isin(["Renewed", "Insured Did Not Renew"])]
    kept_by = (decided["outcome"] == "Renewed").groupby(pol.set_index("policy_id")["distribution_channel"].reindex(decided["policy_id"]).to_numpy()).mean()
    rep.band("renewal rate of exclusive-agent customers above direct customers (points)",
             (kept_by["Exclusive Agent"] - kept_by["Direct"]) * 100, (1.0, 8.0), "{:.1f}")
    bi_paid = feat[(feat["coverage_code"] == "BI") & (feat["paid_loss"] > 0)]["paid_loss"]
    rep.band("share of paid bodily injury settlements that are whole-dollar amounts", (np.round(bi_paid * 100) % 100 == 0).mean(),
             (0.75, 0.95), "{:.1%}")
    wd = pd.to_datetime(clm.loc[clm["cause_of_loss"].isin(["AF_MV", "AF_SV", "NAF"]), "loss_date"]).dt.dayofweek.value_counts(normalize=True)
    # Chicago's daily crash counts put Thursdays and Fridays about 16% above Sundays and Mondays
    rep.band("crashes on Thursdays and Fridays relative to Sundays and Mondays", (wd[3] + wd[4]) / (wd[6] + wd[0]), (1.05, 1.28))
    z = r.merge(loc[["location_id", "region"]], on="location_id").groupby("region").agg(
        car_years=("earned_exposure", "sum"), premium=("earned_premium", "sum"), loss=("loss", "sum"), expected=("expected_loss_total", "sum"))
    z["avg premium"] = (z.premium / z.car_years).round(0)
    z["loss ratio"] = (z.loss / z.premium).round(3)
    z["expected loss ratio"] = (z.expected / z.premium).round(3)
    print("  " + z[["car_years", "avg premium", "loss ratio", "expected loss ratio"]].round(3).to_string().replace("\n", "\n  "))

    warned = f" ({rep.warnings} calibration warning(s) on a small book)" if rep.warnings else ""
    print(f"\n{'ALL CHECKS PASSED' if rep.failures == 0 else str(rep.failures) + ' CHECK(S) FAILED'}{warned}")
    if args.json:
        args.json.write_text(json.dumps({"seed": summary["seed"], "policies": summary["policies"], "failures": rep.failures,
                                         "warnings": rep.warnings, "bands": rep.bands}, indent=1) + "\n")
    sys.exit(1 if rep.failures else 0)


if __name__ == "__main__":
    main()
