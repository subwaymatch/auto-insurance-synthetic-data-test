"""All assumptions for the synthetic auto insurance generator, in one place.

Three kinds of numbers live here:

* ANCHORED  - tied to a published figure (source named in the comment).
* TUNED     - chosen so the simulated book lands on an anchored target
              (see validate.py for the targets it is checked against).
* ASSUMED   - a judgement call with no direct public source. These are the
              numbers to revisit first if a result looks wrong.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parent.parent
REFERENCE_DIR = REPO / "reference"


@dataclass(frozen=True)
class Config:
    seed: int = 20250101
    n_policies: int = 43_368          # distinct policies ever written (initial book + new business)
    out_dir: Path = REPO / "output"
    start: str = "2022-01-01"         # first day simulated
    valuation: str = "2026-12-31"     # "as of" date of the extract; nothing later is known
    initial_book_share: float = 0.46  # share of policies already in force on the start date (their term in
                                      # force on that date is included, with only the part after it earned)


# --------------------------------------------------------------------------
# Claims open when the extract begins (simulate._warm_up). The book in force on the start date has been insured
# since its current term began, up to a year earlier. That part of the term is simulated too, so the extract
# opens with the claims still open from it (and those reported later), as a real claims system does. Claims from
# earlier terms are not simulated: their accidents stay in the drivers' histories only. The reference calendars
# begin on WARM_UP_FROM, which limits how far back the warm-up can reach.
# --------------------------------------------------------------------------
WARM_UP_FROM = "2021-01-01"


def warm_up_days(cfg: "Config") -> int:
    """How many days before the start the warm-up covers: a year, or back to WARM_UP_FROM (0: none)."""
    start = np.datetime64(cfg.start, "D")
    month = start.astype("M8[M]")
    first = max((month - np.timedelta64(12, "M")).astype("M8[D]") + (start - month.astype("M8[D]")), np.datetime64(WARM_UP_FROM, "D"))
    return int(max((start - first).astype(int), 0))


# --------------------------------------------------------------------------
# Book structure (ASSUMED)
# --------------------------------------------------------------------------
TERM_MONTHS_P = {6: 0.65, 12: 0.35}
ZIP_PENETRATION_SIGMA = 0.35          # lognormal spread of market share by ZIP
CHANNELS = ["Independent Agent", "Exclusive Agent", "Direct"]
CHANNEL_P = [0.45, 0.25, 0.30]

# Household stability (ASSUMED). A hidden trait of each household, standard normal before the shifts below: how
# settled it is, financially and otherwise. It lowers claim frequency, raises retention and payment discipline,
# and makes a household likelier to own its home, bundle other policies, have had continuous insurance, pay in
# full and have been a customer for longer. The insurer never sees it; it sees those consequences, which is why
# the discounts built on them (FILED_DISCOUNTS) carry real signal, and why new business, which arrives less
# stable than the customers who stayed, costs more than it is charged.
STABILITY_FREQ = 0.30                 # log at-fault propensity per unit of stability (lower is safer)
STABILITY_SHIFT = {"opening": 0.30, "new": -0.30}      # the book in force at the start has already been selected
STABILITY_CHANNEL = {"Independent Agent": -0.05, "Exclusive Agent": 0.20, "Direct": -0.15}
STABILITY_ON = dict(homeowner=1.00, married=0.25, multi_policy=0.70, prior_insurance=1.00, paid_in_full=0.30,
                    eft=0.20, tenure=0.60, score=0.25)     # log-odds (or as noted in population.py) per unit
# (paid_in_full and tenure were raised from 0.16 and 0.40 after the audit of v1.1.14: TUNED toward the real portfolio
# of docs/real_data_comparison.md, where installment payers and newer customers claim more than here)
STABILITY_RETENTION = 0.45            # renewal logit per unit of stability
STABILITY_CANCEL = {"nonpay": -0.55, "request": -0.30}    # log mid-term cancellation rate per unit
# Channel and agency effects beyond stability (ASSUMED). Independent agents place harder-to-place risks; direct
# customers shop more at renewal. Each agency also has a hidden book quality (a multiplier on its customers'
# at-fault propensity, lognormal) and a retention effect, correlated: a careless agency also churns its book.
CHANNEL_FREQ = {"Independent Agent": 1.05, "Exclusive Agent": 0.97, "Direct": 1.00}
CHANNEL_RETENTION = {"Independent Agent": 0.0, "Exclusive Agent": 0.15, "Direct": -0.25}   # renewal logit
AGENCY_QUALITY_SIGMA = 0.11           # spread of agencies' book quality (log at-fault propensity)
AGENCY_RETENTION_SIGMA = 0.18         # spread of agencies' retention effect (renewal logit)
AGENCY_QUALITY_RETENTION_CORR = -0.5
# Agencies appointed in the area (ASSUMED). A carrier this size places its independent business through many
# small appointments: about 120 agencies averaging some $150,000 of premium a year each, near the volume
# regional carriers commonly ask of an appointed agency, with a few large ones writing a multiple of that.
N_AGENCIES = {"Independent Agent": 120, "Exclusive Agent": 14}
MULTI_CAR_FREQ = 0.90                 # at-fault and not-at-fault crash frequency of each car on a multi-car policy
# New customers claim more (ASSUMED shape; sized to the new-business penalty real books show: a CAS study of 25
# books, Wu and Lin 2009, found new business loss ratios 13 points above renewal, improving for three to five
# years). The multiplier on the perils below is 1 + sum of amplitude * exp(-days since inception / days): a
# short burst after a policy is written (damage that was already there, claims soon after buying cover) and a
# slow fade as the customers who shopped around settle in. The rating plan sees only its loyalty discount.
NEW_CUSTOMER = {"early": (0.25, 45.0), "slow": (0.26, 540.0)}
NEW_CUSTOMER_PERILS = ["AF_MV", "AF_SV", "PARKED", "THEFT_TOTAL", "THEFT_PARTIAL", "VANDALISM"]

AGE_TILT_IN_FORCE = 0.008            # customers already on the books skew older ...
AGE_TILT_NEW_BUSINESS = -0.016       # ... and new customers younger (per year of age from 45)
KID_RATE_BY_VEHICLES = [0.10, 0.30, 0.75, 0.90]   # expected driving-age children for parents 36-62, by cars owned
TEEN_YEARS_AT_HOME = 9               # a household's teen-driver "slot" turns over about every nine years
PRIOR_ACCIDENT_FACTOR = 0.62         # prior-carrier accidents per true at-fault rate (TUNED to match own-claim experience)
# Trade-ins (a car replaced by another, on any day of a term): annual probability by vehicle age. About
# 13% a year overall, in line with US ownership spells of 5.5 to 6.5 years (S&P Global Mobility / IHS
# Markit: 79 months for new cars, 66 for used) and ~0.4 vehicle purchases per household a year.
REPLACE_AGE_KNOTS = [0, 3, 6, 10, 15, 20]
REPLACE_HAZARD = [0.05, 0.11, 0.13, 0.15, 0.17, 0.20]
# Vehicle ages. The household fleet (gamma, years, before an income tilt: richer households drive newer cars)
# is TUNED so the cars in force match Chicago personal vehicles in crashes 2021-2025 (City of Chicago Traffic
# Crashes - Vehicles: mean age 8.9 years in 2021 rising to 9.8 in 2025; 41-48% ten or more years old, 20-22%
# fifteen or more, 5-8% twenty or more, 1-2% twenty-five or more, 0.25-0.4% thirty or more). Past `scrap_from`
# years a car survives with a chance falling exponentially (`scrap_years` per e-fold), as scrappage thins the
# oldest cars faster than a gamma's tail (shape ASSUMED, fitted to those shares). The ages are truncated at the
# vehicle catalog's first model year (1981): a car drawn older is drawn again. The fit also gives the newest model
# years their share of a fleet that takes in new cars at about 5% of its size a year (as households here buy them:
# NEW_PURCHASE; and about the US rate, 15 to 16 million new light vehicles a year on about 290 million registered),
# about 5% to 6% each for the last few, so the young cars, and with them the leases, hold their share through the
# extract (TUNED with the purchases below; the earlier fit, gamma(2.1, 5.5) scrapped from 20 years, gave the last
# two model years about 1% and 4%).
FLEET_AGE = dict(shape=1.4, scale=11.0, cap=45.0, scrap_from=18.0, scrap_years=5.0)
# A car bought during the simulation (a replacement, or a car added to the policy) is bought new or used
# (population.purchase_new). New: about a quarter of the cars households buy are (ANCHORED: Cox Automotive put 2024
# retail new-vehicle sales at 13.1 million and used-vehicle sales at 37.4 million); richer households buy new more
# often (ASSUMED tilt: the log-odds rise by `income` per unit of log relative income, within `low` and `high`; `p` is
# the chance at the reference income, TUNED so that with the tilt, and with lessees' replacements, a little over a
# quarter of the cars bought here are new). A car bought new is the newest model year on sale, the next year's from
# 1 October (population.on_sale_day), except that in the weeks after a model year goes on sale dealers are still
# selling the outgoing one: the incoming year's share of new sales rises from `launch_share` on its on-sale day to
# all of them `all_by_days` later (ASSUMED; so only October to December mix the two). The vehicle catalog ends at
# model year 2026, so a car bought new from 1 October 2026 is a 2026 model, not a 2027 one. Used: the age of a used
# replacement (REPLACEMENT_AGE) or of a used car added to the policy (FLEET_AGE, as the cars households already
# have); a used car was first sold before the household bought it. A used replacement is about as old as the car it
# replaces: a mean of about 8.8 years, near the 9.0 to 9.4 years Edmunds found trade-ins averaged in 2024 (Used
# Vehicle Report), so that, new cars apart, trading in leaves the fleet's age as it was (TUNED: the in-force fleet's
# mean age and ten-year-plus share hold within a few tenths of a year and two points through the extract). That is
# older than the national used market (Experian: a little over 30% of 2024's used sales were nine or more model
# years old; here about 43%), as this book's own fleet is older and aging (the Chicago crash shares above).
# `lease`: the chance a car bought new is leased (LEASE_SHARE_NEW).
NEW_PURCHASE = dict(p=0.22, income=0.6, low=0.05, high=0.70, launch_share=0.35, all_by_days=92, lease=0.18)
# A household often shops for cover because it has just bought a car, and some of those cars are new: a new-business
# policy's first car is one bought new on the policy's first day with this chance (ASSUMED: a vehicle purchase is
# among the commonest reasons to shop, roughly one bind in eight, and about a quarter of the cars bought are new, as
# NEW_PURCHASE; tilted by income the same way, within `low` and `high`). Its model year, odometer (delivery miles),
# loan or lease are those of any car bought new (population.new_model_year, equip_cars).
NEW_BUSINESS_NEW_CAR = dict(p=0.05, income=0.6, low=0.01, high=0.15)
REPLACEMENT_AGE = dict(shape=2.5, scale=3.8)   # age of a used vehicle bought as a replacement (gamma, years)
# A household handing a leased car back (at the lease's end or before, as a trade) or losing it in a total loss
# usually takes another new car, and leases again about half the time, financing it otherwise. S&P Global Mobility
# found nearly half of lease returnees leased again in 2019, falling to 28% in 2022 when lease deals were scarce;
# the shares are ASSUMED near the pre-pandemic level for 2022-26. A used replacement is drawn as any used car is.
LEASE_RETURN_REPLACEMENT = dict(new=0.85, lease=0.55)
# Model popularity in reference/vehicle_catalogue.csv is measured on vehicles in Chicago crashes, mostly garaged
# in the city (vehicle-weighted density about 16,000 people per square mile). Pickups are commoner where it is
# less dense: their weight scales with (density / this) ** -0.45 (ASSUMED shape).
VEHICLE_DENSITY_REF = 16_000
# After a total loss the wrecked or stolen vehicle leaves the policy on the day after the loss. Most
# households buy a replacement, which joins the policy (as a new insured vehicle) when it is bought.
P_REPLACE_AFTER_TOTAL_LOSS = {"single": 0.93, "multi": 0.80}   # by vehicles on the policy (ASSUMED)
# days from the loss until the replacement is bought (mean ~37). Valuation takes ~12 days and release of a
# total loss ~20 (CCC Crash Course 2020; Hi Marley 2023); buying follows the settlement (ASSUMED).
TOTAL_LOSS_REPLACEMENT_DELAY = dict(min_days=7, shape=2.0, scale=15.0)

# Sales tax and title fees on a total loss. An insurer that settles a total loss in cash reimburses the applicable
# sales tax and the title and transfer fees when the insured buys or leases another vehicle within 30 days of the
# settlement, up to the tax on the value of the car lost (ANCHORED: 215 ILCS 5/154.9; 50 Ill. Adm. Code 919.80).
# The rates are ASSUMED (the 6.25% state rate plus regional taxes on titled vehicles; local rates vary), as are the
# title and registration transfer fees and how often the replacement costs less than the car lost. `takeup` is the
# share of paid total losses that earn it in the simulation (TUNED to the simulated share: the replacement rates and
# delays above against the settlement dates), used only for the expected losses.
TOTAL_LOSS_TAX = dict(window_days=30, rates={"City of Chicago": 0.0725, "Suburban Cook": 0.0725}, rate_default=0.07,
                      fees=190.0, p_costs_less=0.30, costs_less=(0.60, 1.00), takeup=0.55)

# A few owners keep a car the company paid as a total loss (the salvage value comes off the settlement);
# it stays on the policy, without physical damage cover from the next renewal. Illinois allows this only
# for hail damage or a vehicle 9 or more model years old (625 ILCS 5/3-117.1(b)(1)); the share of eligible
# owners who do is ASSUMED.
P_OWNER_RETAINED_SALVAGE = 0.10
OWNER_RETAINED_MIN_AGE = 9

# Household changes during a term. Annual rates; each change happens on a random day of the term and is
# an endorsement: the policy is re-rated from that day (ASSUMED unless a source is named).
# Moves within the area: Chicago metro mover rates of 5.5% (owners) and 20.0% (renters) a year, of which
# 73% stay in the metro (ACS 2024 1-year, tables B07013 and B07201). Moves out of the area are among the
# insured-request cancellations.
MOVE_RATE = {"owner": 0.040, "renter": 0.146}
OWNER_AFTER_MOVE_P = {"owner": 0.85, "renter": 0.22}   # chance of owning the new home (ASSUMED)
MOVE_DISTANCE_MILES = 8.0                            # most moves are short: ZIP weight ~ exp(-distance / this) (ASSUMED)
VEHICLE_ADD_RATE = 0.025                             # household buys an additional car (ASSUMED)
VEHICLE_ADD_RATE_NO_CAR = 0.30                       # ... when a driver aged 17+ has no car of their own (ASSUMED)
VEHICLE_SELL_RATE = 0.04                             # per vehicle on a multi-car policy: sold, not replaced (ASSUMED)
# Children moving out (and onto a policy of their own). Calibrated to 58% of 18-24s and 16% of 25-34s
# living with parents (Census CPS ASEC 2025, table AD-1).
CHILD_LEAVE_AGE_KNOTS = [18, 21, 24, 27, 30]
CHILD_LEAVE_RATE = [0.04, 0.08, 0.14, 0.18, 0.20]
OTHER_ADULT_LEAVE_RATE = 0.12                        # (ASSUMED)
DIVORCE_RATE = 0.013                                 # Illinois: 12.9 divorces per 1,000 married women (ACS 2024)
# Unmarried named insureds marrying (spouse added). Shape ASSUMED; level matches Illinois' 27 to 30
# marriages per 1,000 unmarried women and men (ACS 2024, tables B12001 and B12503).
MARRIAGE_AGE_KNOTS = [21, 25, 30, 35, 45, 60]
MARRIAGE_RATE = [0.02, 0.06, 0.07, 0.05, 0.025, 0.01]
SPOUSE_BRINGS_CAR_P = 0.45                           # (ASSUMED)
TAKES_CAR_P = {"child": 0.55, "other": 0.70, "divorce": 0.80, "death": 0.0}   # a leaving driver's own car goes too (ASSUMED)
# Annual mortality, 2024: 1.77% at 65-74, 4.26% at 75-84, 13.8% at 85+ (CDC NCHS Data Brief 548)
MORTALITY_AGE_KNOTS = [65, 70, 80, 90, 95]
MORTALITY_RATE = [0.012, 0.0177, 0.0426, 0.138, 0.22]
# Age at which a newly licensed teenager joins: 26% of 16-year-olds, 44% of 17s and 60% of 18s hold a
# licence (FHWA Highway Statistics 2024, table DL-20), so many teenagers license after 16.
TEEN_LICENCE_AGE_P = {16: 0.35, 17: 0.24, 18: 0.21, 19: 0.11, 20: 0.09}
# The age at which the drivers already in a household were first licensed (population.licence_age): the share of
# people holding a licence by age (ANCHORED to the same table for 16 to 18, read at mid-year ages; the later ages
# follow its shape: about seven in ten at 19, eight in ten in the early twenties, nine in ten by the thirties:
# ASSUMED values), conditional on being licensed by now, as every listed driver is. So most were licensed in their
# teens, some in their twenties, and a few as adults (people who learned late or arrived from abroad). Licensing is
# later where more people commute by transit: the curve is raised to the power 1 + LICENCE_TRANSIT * that share (ASSUMED).
LICENSED_BY_AGE = {16.0: 0.0, 16.5: 0.26, 17.5: 0.44, 18.5: 0.60, 19.5: 0.69, 20.5: 0.75, 22.5: 0.80, 27.5: 0.87,
                   32.5: 0.90, 40.0: 0.92, 50.0: 0.935, 65.0: 0.94, 92.0: 0.9401}
LICENCE_TRANSIT = 3.0
# Coverage changes at renewal
LOAN_YEARS = 5.75                                    # average auto loan ~69 months (Experian, Q2 2026)
# Car loans and leases (population.equip_cars). A financed or leased car carries a contract from the day it was bought:
# its term, rate and amount decide what is still owed on any day (truth.amortized_balance), so a total loss pays the
# lender the balance and the owner the rest, and a loan ends on a date. Terms in months: the loan mix is ASSUMED
# (72 months the commonest, a quarter at 84) with its average ANCHORED to LOAN_YEARS (68.9 months against Experian's
# ~69); lease terms are ASSUMED (36 months the standard).
LOAN_TERM_P = {36: 0.04, 48: 0.08, 60: 0.22, 72: 0.42, 84: 0.24}
# Lenders cap a loan's term by the car's age when it is bought: the term drawn from LOAN_TERM_P is cut to the longest
# allowed for the car's years since its model year went on sale (key: from this age), so a new car's loans average
# the mix's 69 months and older cars' less. The caps are ASSUMED, in the range lenders publish: national banks
# rarely finance a car more than 10 model years old (Kelley Blue Book), and credit unions that do write shorter
# terms on it (Civic FCU, for one: 84 months up to 10 years old, 60 months from 10 to 18). Lenders also lend no less
# than LOAN_MIN_AMOUNT (ASSUMED; U.S. Bank's minimum is $5,000 and Bank of America's $7,500): a car whose loan would
# be smaller is paid for in cash and owned outright (population.equip_cars).
LOAN_MAX_TERM_BY_AGE = {0: 84, 5: 72, 8: 60, 10: 48, 13: 36}
LOAN_MIN_AMOUNT = 5_000
LEASE_TERM_P = {24: 0.12, 36: 0.58, 39: 0.15, 48: 0.15}
LEASE_NEW_WITHIN_YEARS = 1.26      # a lease starts on a new car: within this long of its model year going on sale, which
                                   # is to the end of the model year's own calendar year (ASSUMED, as population.draw_ownership)
# The share of new cars that are leased (ASSUMED, near the fifth to quarter of new-vehicle financing that was leases
# in 2022-25 by Experian's State of the Automotive Finance Market). The cars a household already has are leased by
# this share times the share of such leases still running at the car's age (population.draw_ownership). A car bought
# new during the simulation is leased by NEW_PURCHASE's `lease` share, lower (TUNED) because a household handing a
# lease back leases again about half the time (LEASE_RETURN_REPLACEMENT): together about this share of the new cars
# bought are leased, so the share of cars on a lease holds through the extract.
LEASE_SHARE_NEW = 0.22
# The annual rate (ASSUMED levels, near the averages lenders reported for 2024-25: under 7% on new cars and 11% to 12%
# on used ones): by whether the car was new when bought, lower for a better insurance score (the household's score in
# standard deviations, config's `score_z`, as a stand-in for credit), with lognormal noise, kept within `low` and `high`.
LOAN_APR = dict(new=0.065, used=0.105, score=-0.30, sigma=0.15, low=0.019, high=0.24)
# The amount borrowed as a share of the car's value on the day it was bought (ASSUMED): a median of 95%, higher for a
# weaker score, lognormal, between 40% and 130% (about the most lenders advance). Above 100% the loan carries the
# sales tax, fees and a previous loan's unpaid balance, so the car is worth less than is owed on it from the first day.
LOAN_TO_VALUE = dict(median=0.95, score=-0.06, sigma=0.18, low=0.40, high=1.30)
# A lease (ASSUMED): the capitalized cost as a share of the car's price new (its MSRP: a lease is written on a new car,
# at about the sticker price), and the residual value the lessor set for the end of the term, as a share of that price
# (lease residuals are quoted so), by term. The lease balance runs down from the one to the other like a loan with a
# final payment (truth.amortized_balance's `balloon`), at a rate drawn as a new car's.
LEASE_COST = (0.94, 1.02)
LEASE_RESIDUAL = {24: 0.62, 36: 0.55, 39: 0.53, 48: 0.47}
# When a lease matures (simulate._lease_ends; ASSUMED shares, with buyouts near the third of maturities industry reports
# gave for 2022-24, when used-car values ran above residuals): the lessee hands the car back in its last weeks (up to
# LEASE_RETURN_EARLY_DAYS before the lease's last day) and replaces it; buys it for its residual value, with cash or
# (LEASE_PURCHASE_LOAN_P of buyers) a new loan of the residual over LEASE_PURCHASE_LOAN_TERM_P months at a used car's
# rate; or extends it month to month for LEASE_EXTENSION_MONTHS months and then hands it back. Before it matures a
# leased car is traded as any car is (an early return). A buyout is recorded at the first renewal offered on or after
# it (the day the renewal's terms are first rated), as a paid-off loan is, or when the policy ends if it ends first;
# from that day the lessor has no interest in the car.
LEASE_END_P = {"Returned": 0.62, "Purchased": 0.30, "Extended": 0.08}
LEASE_RETURN_EARLY_DAYS = 30
LEASE_PURCHASE_LOAN_P = 0.55
LEASE_PURCHASE_LOAN_TERM_P = {36: 0.40, 48: 0.35, 60: 0.25}
LEASE_EXTENSION_MONTHS = (1, 6)
# A loan is recorded as paid off at the first renewal offered on or after its last installment (a renewal offered
# before it still shows the loan); a few borrowers pay early, at this rate a year (ASSUMED), recorded at a renewal too.
EARLY_PAYOFF_RATE = 0.03
# Loan/lease gap cover (ASSUMED take-up and terms, typical of the "loan/lease payoff" endorsements insurers file).
# Offered on a financed or leased car with collision cover, and taken by the share below: more often on a lease,
# on a newer financed car (by the car's age when it is insured) and by those who borrowed more against the car
# (`ltv_factor` multiplies the financed share, from the first value at a loan-to-value of `ltv`'s first or less to
# the second at its second or more: the buyers a lender or dealer tells to buy it, and the ones who claim). On a
# total loss the company pays, it pays the lender what the loan or lease balance on the loss date exceeds the car's
# actual cash value by, up to GAP_MAX_SHARE of that value. The deductible is not covered: the gap is measured from the
# car's value, not from the settlement. The premium is GAP_PREMIUM_LOAD times the car's collision and comprehensive
# premiums (a percentage load, the usual market form at 5% to 7%; not fitted to experience, so its loss ratio is
# whatever the loans make it).
P_GAP = dict(leased=0.35, financed_age=[0, 3, 8], financed=[0.20, 0.12, 0.04], ltv=[0.80, 1.10], ltv_factor=[0.5, 2.0])
GAP_MAX_SHARE = 0.25
GAP_PREMIUM_LOAD = 0.06
# Owned vehicles dropping collision as they age, per year (shape ASSUMED). Overall about 2% of vehicles a
# year, near the 1.9% of drivers who dropped collision or comprehensive in a 2026 consumer survey.
DROP_PD_AGE_KNOTS = [0, 6, 10, 15, 20]
DROP_PD_RATE = [0.003, 0.01, 0.03, 0.06, 0.08]
# Collision on a car the owner is free to insure as they like (financed and leased cars must carry it): the
# log-odds fall with the car's age and rise with income and insurance score (ASSUMED shape; TUNED with
# P_COMP_ONLY to Illinois' take-up: collision on 82.6% and comprehensive on 87.5% of insured cars, NAIC Auto
# Insurance Database 2023).
FULL_COVERAGE = dict(base=4.55, per_year=-0.26, income=0.5, score=0.3, non_standard=-0.6)
KEEP_COMP_WHEN_DROPPING_COLL_P = 0.35                # (ASSUMED)
RAISE_DEDUCTIBLE = dict(base=0.02, per_increase=0.40, cap=0.25)   # after a renewal increase above 10%
LIMIT_CHANGE = dict(up=0.03, down=0.01, down_per_increase=0.15)  # liability limit changes at renewal, per year (ASSUMED)
# Agency terminations (ASSUMED: about 1.5% of agencies a year, the small ones far more often than the large). From
# its termination date an agency gives no quotes and writes no new policies: a household that would have gone to it
# goes to another agency of its channel. The policies it wrote stay with it and renew (vested renewals), and it is
# still paid commission on them. None in the last `quiet_days` before the valuation date.
AGENCY_TERMINATION = dict(rate=0.015, small=2.5, large=0.25, quiet_days=120)
# What changes about an account as the years pass (ASSUMED throughout).
# The company orders the insurance score again when it prepares a renewal (its pre-renewal review, below), about every
# `every_years`. The score moves around the household's own level: `keep` of its distance from that level persists,
# with noise of `sd` (in standard deviations of the score scale), and the level rises `per_year` a year as the
# household ages. A household with no score on file stays without one.
SCORE_REFRESH = dict(every_years=2.0, keep=0.85, sd=0.20, per_year=0.015)
# It also reviews which of its companies the policy belongs in, by the rules it places new business with
# (population.build): a standard policy with a preferred-level score and a clean record moves to the preferred
# company, a non-standard one that is now sound to the standard company, and one whose record or score has slipped
# below its company's rules moves down a company. Each happens with probability `p` at a renewal where it applies,
# upward moves only after `min_tenure_years` with the group. The policy keeps its number.
RETIER = dict(p=0.50, min_tenure_years=1.0, preferred_score=740, standard_score=680, nonstandard_score=560)
# Both run on the company's pre-renewal review, on a business day this many days before the renewal date, ahead of the
# renewal offer (RENEWAL_OFFER_LEAD_DAYS), so that a policy moved to another of the group's companies can be told in
# time. ANCHORED: a transfer between insurers of one group is not a non-renewal, but the named insured must be sent
# notice of it at least 60 days before the renewal date (215 ILCS 5/143.11b; Illinois Department of Insurance, Review
# Requirements Checklist - Private Passenger Auto, rev. 08/22/2025). ASSUMED: the review is a batch spread over two
# weeks, as the offers are, from 65 days ahead, so that a letter mailed that day reaches the insured 60 days ahead:
# 65 to 79 days ahead.
TRANSFER_REVIEW_LEAD_DAYS = (65, 79)
TRANSFER_NOTICE_DAYS = 60            # ANCHORED: the least notice of a transfer, in days before the renewal (as above)
# The customer's own changes at a renewal, per year: the payment plan (from paid in full to a monthly plan, more often
# after an increase above 10%; to paid in full; between the two monthly plans) and the multi-policy discount (another
# policy bought, sooner by homeowners, or dropped). At a move, a renter who becomes an owner insures the home with
# the company `with_new_home` of the time, and an owner who becomes a renter keeps a second policy
# `keep_without_home` of the time.
PLAN_CHANGE = dict(to_monthly=0.02, to_monthly_per_increase=0.25, to_full=0.03, bill_to_eft=0.05, eft_to_bill=0.01,
                   monthly_eft_share=0.60)
BUNDLE_CHANGE = dict(gain_owner=0.025, gain_renter=0.010, lose=0.015, with_new_home=0.45, keep_without_home=0.50)
# Mid-term coverage changes (ASSUMED: about 4 per 100 policy-years, among the commonest endorsements in a real book).
# The household changes what it buys and nothing else: a deductible a step up (`raise_p` of them) or down, the
# liability limits a step up (`raise_p`) or down, rental, towing or full glass added to a car without it, or collision
# dropped on an owned car at least `drop_age` years old. A change that is not open to the household does not happen.
COVERAGE_CHANGE = dict(rate=0.045, mix=dict(deductible=0.35, limits=0.25, add_on=0.25, drop_collision=0.15),
                       raise_p=0.60, drop_age=6)

# Good-student discount: the insurer's eligibility rule, evaluated on each term's effective date (ASSUMED).
# A driver qualifies while under GOOD_STUDENT_MAX_AGE, still in full-time school and keeping B grades.
GOOD_STUDENT_MAX_AGE = 25
GOOD_STUDENT_GRADES_P = 0.40         # children on the policy who keep a B average
P_COLLEGE = 0.60                     # of those, the share who go on to college
SCHOOL_END_AGE = {"high_school": (18.2, 18.8), "college": (21.5, 23.5)}   # age range when full-time school ends

# The working week (ASSUMED weights; the days losses happen on come from Chicago's daily counts, see
# refdata._daily_index). Relative weight of a (weekday, Saturday, Sunday or holiday) for the day a quote is
# given and the day a new policy starts, by channel: agents' offices keep business hours, the website does not.
DAY_WEIGHTS = {
    # (weekday, Saturday, Sunday or holiday, New Year's Day, July 4, Thanksgiving or Christmas): agencies are closed on
    # the last four, while online quoting goes on
    "quote": {"Independent Agent": (1.0, 0.25, 0.08, 0.0), "Exclusive Agent": (1.0, 0.35, 0.08, 0.0),
              "Direct": (1.0, 0.80, 0.70, 0.45)},
    "effective": {"Independent Agent": (1.0, 0.55, 0.40), "Exclusive Agent": (1.0, 0.55, 0.40), "Direct": (1.0, 0.90, 0.85)},
}
FIRST_OF_MONTH_WEIGHT = 3.0          # policies are more often written to start on the 1st
ENDORSEMENT_SAME_DAY_P = 0.60        # changes keyed the day they take effect (else a few days later: backdated)
LOSS_MINUTE_HEAPING = {0: 0.22, 30: 0.14, 15: 0.06, 45: 0.06}   # reported loss times bunch on round minutes

# When information reaches the insurer (ASSUMED). Every rating, underwriting and renewal decision uses
# only what is known on its decision date.
RENEWAL_OFFER_LEAD_DAYS = (30, 45)   # renewal offers are rated and mailed this many days before the effective date
OPENING_CAR_HELD_YEARS = 4.0         # cars on policies renewing at the start: mean years on the policy before the
                                     # first rating in the extract, cut at the policy's inception (ASSUMED)
NEW_BUSINESS_QUOTE_LEAD_DAYS = (0, 14)
MVR_POSTING_LAG = dict(min_days=14, shape=2.0, scale=25.0)   # violation date to conviction on the driving record (mean ~64)
PRIOR_CARRIER_REPORT_LAG = dict(min_days=7, mean=30.0)        # accident date to appearing on the claims-history report

# Named-insured propensity by age band (relative odds of being a policyholder)
HOUSEHOLDER_WEIGHT = {"16_17": 0.0, "18_20": 0.12, "21_24": 0.45, "25_29": 0.85, "30_34": 1.0, "35_39": 1.0,
                      "40_44": 1.0, "45_49": 1.0, "50_54": 1.0, "55_59": 1.0, "60_64": 1.0, "65_69": 1.0,
                      "70_74": 0.95, "75_79": 0.85, "80_84": 0.65, "85_plus": 0.35}
AGE_BAND_BOUNDS = {"16_17": (16, 18), "18_20": (18, 21), "21_24": (21, 25), "25_29": (25, 30), "30_34": (30, 35),
                   "35_39": (35, 40), "40_44": (40, 45), "45_49": (45, 50), "50_54": (50, 55), "55_59": (55, 60),
                   "60_64": (60, 65), "65_69": (65, 70), "70_74": (70, 75), "75_79": (75, 80), "80_84": (80, 85),
                   "85_plus": (85, 93)}

# --------------------------------------------------------------------------
# Coverage options
# --------------------------------------------------------------------------
# Illinois minimum is 25/50/20 with uninsured motorist BI of 25/50 (ANCHORED: Illinois DOI).
BI_LIMITS = [(25_000, 50_000), (50_000, 100_000), (100_000, 300_000), (250_000, 500_000), (500_000, 500_000)]
BI_LIMIT_P = [0.24, 0.20, 0.40, 0.13, 0.03]
PD_LIMITS = [20_000, 50_000, 100_000, 100_000, 250_000]   # goes with the BI option of the same index
MED_LIMITS = [0, 1_000, 2_000, 5_000, 10_000]
MED_LIMIT_P = [0.35, 0.15, 0.15, 0.25, 0.10]
COLL_DEDUCTIBLES = [250, 500, 1_000, 2_000]
COLL_DED_P = [0.08, 0.52, 0.35, 0.05]
COMP_DEDUCTIBLES = [100, 250, 500, 1_000]
COMP_DED_P = [0.10, 0.28, 0.44, 0.18]
FULL_GLASS_P = 0.35

# Rating factors for limits and deductibles (fixed tables, not fitted; ASSUMED, typical of filed plans)
BI_LIMIT_FACTOR = [1.00, 1.24, 1.50, 1.74, 1.86]
PD_LIMIT_FACTOR = [1.00, 1.05, 1.08, 1.08, 1.10]
UM_LIMIT_FACTOR = [1.00, 1.28, 1.62, 1.95, 2.10]
MED_LIMIT_FACTOR = [0.0, 1.00, 1.45, 2.20, 2.80]
COLL_DED_FACTOR = [1.14, 1.00, 0.83, 0.66]
COMP_DED_FACTOR = [1.32, 1.14, 1.00, 0.80]
FULL_GLASS_FACTOR = 1.12

# Optional physical damage add-ons (ASSUMED take-up and terms, typical of filed plans). Rental reimbursement
# pays a daily amount up to a per-claim maximum while a covered car is repaired or replaced; towing and labor
# pays for towing after a crash (and for roadside assistance: ROADSIDE below). Both need comprehensive (rental needs
# collision too).
RENTAL_OPTIONS = [(30, 900), (40, 1_200), (50, 1_500)]       # (daily limit, maximum per claim)
RENTAL_OPTION_P = [0.45, 0.40, 0.15]
RENTAL_FACTOR = [1.00, 1.25, 1.45]
P_RENTAL = 0.50                      # of vehicles with collision
P_TOWING = 0.55                      # of vehicles with comprehensive
TOWING_LIMIT = 100
RENTAL_USE_P = 0.65                  # covered repairs or replacements where the insured rents a car
RENTAL_DAILY_COST = dict(median=48.0, sigma=0.20)
RENTAL_DAYS = {"repair": dict(median=11.0, sigma=0.55), "total": dict(median=21.0, sigma=0.40)}
# losses needing a tow: crashes, and cars flooded, burnt or with a tree on them (ASSUMED)
TOW_P = {"AF_MV": 0.40, "AF_SV": 0.60, "NAF": 0.35, "PARKED": 0.05, "ANIMAL": 0.30, "FLOOD": 0.50, "FLOOD_CAT": 0.50,
         "FIRE": 0.50, "WIND_CAT": 0.10}
TOW_COST = dict(median=135.0, sigma=0.40, least=50.0)     # (least: the hook-up charge alone, ASSUMED; never under MIN_CLAIM_PAYMENT)
# Roadside assistance. Towing and labor also answers a car that will not go without having crashed: a breakdown towed
# to a shop, a flat tire, a lockout, a jump-start, fuel delivery (cause of loss ROADSIDE: no damage to the car, no
# other coverage, no fault, no police report). A call costs what a tow does (TOW_COST, paid up to TOWING_LIMIT) and
# is nearly always dispatched and paid to the tow operator (payments.VENDOR_SHARE). How often: ASSUMED about 8 calls
# a year per 100 cars carrying the cover, far above the 2.75 tows after a crash or a comprehensive loss, as towing
# and labor is the most frequently used coverage on a real policy; `rate` is the annual rate at an age factor of 1.0,
# TUNED so the cars with the cover average those 8 calls. Older cars break down more: the rate follows the car's age
# (`age_factor` at `age_knots`, in years; ASSUMED shape: a car ten or more years old is stranded about twice as often
# as one under five, the direction motor clubs report). No season is modeled. The rating plan picks the cost up by
# itself: it is fitted to the expected losses (truth.expected), which include these calls.
ROADSIDE = dict(rate=0.0708, age_knots=[0, 3, 6, 10, 15, 20], age_factor=[0.6, 0.7, 0.9, 1.2, 1.5, 1.7])
# Uninsured motorist property damage (ANCHORED: 215 ILCS 5/143a(2), as site/content/illinois.md summarizes it: offered
# with uninsured motorist cover, a deductible of $250, nothing paid unless the uninsured driver is identified, and
# only for a car that does not carry collision; the limit, $15,000 or the car's value if less, is the statute's as
# remembered, not checked against a source in this repository). `takeup`: the share of cars without collision that
# buy it (ASSUMED; every policy here carries uninsured motorist cover). `p_claim`: of the not-at-fault crashes of
# such a car whose other driver is uninsured or fled (truth.simulate), the share where that driver is identified and
# the insured claims (ASSUMED: a driver who fled is seldom identified); most of the rest are reported and closed
# without payment (P_FIRST_PARTY_WITHDRAWN). Nothing is recovered from a driver with no insurer. A car destroyed and
# worth no more than the limit is paid as a total loss, as under collision (the company takes the wreck; its owner
# never keeps it: not modeled); one worth more is paid the limit and its owner keeps the wreck. Sales tax and title
# fees follow a total loss as under collision (TOTAL_LOSS_TAX).
UMPD = dict(limit=15_000, deductible=250, takeup=0.35, p_claim=0.55)
# Underinsured motorist (part of the UM coverage, as in Illinois): when an insured hurt by an insured driver
# has damages above that driver's bodily injury limit, the policy pays the excess up to its own UM limit,
# less what the other driver's insurer paid. Other drivers' per-person limits (ASSUMED; Illinois minimum $25,000):
OTHER_DRIVER_BI_LIMIT = {25_000: 0.30, 50_000: 0.22, 100_000: 0.30, 250_000: 0.13, 500_000: 0.05}

# --------------------------------------------------------------------------
# True risk model: frequency (per vehicle-year, for a reference risk)
# --------------------------------------------------------------------------
LATENT_GAMMA_SHAPE = 2.5              # driver frailty ~ Gamma(shape, 1/shape); CV 0.63 (ASSUMED)
HOUSEHOLD_SIGMA = 0.25                # shared household component of frailty

# Driver age curve for at-fault accidents (ASSUMED shape, in line with published age relativities)
AGE_KNOTS = [16, 17, 18, 19, 20, 22, 25, 30, 40, 50, 60, 65, 70, 75, 80, 85, 92]
AGE_FACTOR = [3.6, 3.1, 2.7, 2.4, 2.15, 1.75, 1.30, 1.05, 0.95, 0.90, 0.90, 0.95, 1.02, 1.15, 1.35, 1.65, 2.0]
YOUNG_MALE_EXTRA = 0.30               # +30% at 18 and under, fading to zero by 27
MARRIED_FACTOR = 0.93
GOOD_STUDENT_FACTOR = 0.80
INEXPERIENCE_KNOTS = [0, 1, 3, 5]
INEXPERIENCE_FACTOR = [1.35, 1.25, 1.10, 1.0]
MILEAGE_ELASTICITY = 0.45             # frequency ~ (miles / MILEAGE_REFERENCE) ** elasticity
# Annual mileage (population.draw_mileage). A car is driven NON_COMMUTE_MILES a year on errands and trips (ASSUMED),
# plus its main driver's commute, less in the city, by the old and the young and for a household's spare car. TUNED
# so the cars in the book average about 10,000 miles a year: light-duty vehicles averaged 11,026 miles in 2023 and
# 10,812 in 2024 nationally (ANCHORED: FHWA Highway Statistics, table VM-1), and a dense metropolitan area with
# transit runs somewhat below that (no Chicago-area figure is published on these terms; validate.py holds the mean to
# 9,000 to 11,500). MILEAGE_REFERENCE is the mileage at which the base rates below apply (TUNED with them: it keeps
# the book's average mileage factor where the frequency targets were tuned).
# The share of people in work at each age (ASSUMED, the shape of the US employment-population ratio by age). The
# opening book and every driver added later are drawn from it (population.draw_commute); as drivers age, they start
# and stop work at the rates that keep each age on it (population.employment_changes): the young take first jobs,
# people in their sixties retire. A change is declared at the next renewal, with the use and mileage of the car.
EMPLOYED_BY_AGE = {16: 0.15, 18: 0.45, 22: 0.78, 60: 0.74, 66: 0.30, 75: 0.05}
NON_COMMUTE_MILES = 9_000
MILEAGE_REFERENCE = 15_000
BUSINESS_USE_FACTOR = 1.10
ADAS_FREQ_FACTOR = {"AF_MV": 0.86, "AF_SV": 0.95}   # automatic emergency braking (ASSUMED, direction per IIHS)
# Share of each model year built with automatic emergency braking (ASSUMED, after IIHS's reports on the automakers'
# voluntary commitment: rare before 2015, about half of 2018 models, nearly all from 2023) and with an engine
# immobiliser or factory anti-theft system (ASSUMED: spreading through the 1990s, nearly universal by 2015, except
# Kias and Hyundais: KIA_HYUNDAI_IMMOBILISER). Luxury cars and EVs had them two (braking) and three (immobiliser) years
# early.
AEB_SHARE = {2012: 0.0, 2014: 0.05, 2016: 0.20, 2017: 0.35, 2018: 0.55, 2019: 0.70, 2020: 0.82, 2021: 0.90,
             2022: 0.95, 2023: 0.98, 2026: 0.99}
IMMOBILISER_SHARE = {1986: 0.02, 1995: 0.15, 2000: 0.45, 2005: 0.75, 2010: 0.92, 2015: 0.97, 2020: 0.99}
ZIP_RANDOM_EFFECT_SIGMA = {"crash": 0.12, "theft": 0.20}   # true ZIP hazard the insurer cannot see

# Base annual occurrence rates by peril (TUNED to the frequency targets in validate.py). The national
# benchmark for comprehensive excludes wind and water losses and is for a $500 deductible, so glass, theft,
# vandalism, animal and other losses are tuned against it on that basis, and weather comes on top.
BASE_RATE = {
    "AF_MV": 0.0411,        # insured at fault, another vehicle involved
    "AF_SV": 0.0134,        # insured at fault, single vehicle
    "NAF": 0.0379,          # insured not at fault
    "PARKED": 0.0166,       # hit while parked / unoccupied
    "GLASS": 0.0400,
    "THEFT_TOTAL": 0.0011,
    "THEFT_PARTIAL": 0.0060,
    "VANDALISM": 0.0048,
    "ANIMAL": 0.0046,
    "WEATHER": 0.0062,      # non-catastrophe hail, wind, falling limbs
    "FLOOD": 0.0004,
    "FIRE": 0.0004,
    "OTHER_COMP": 0.0050,
}
SEGMENT_FREQ = {"economy": 1.05, "mainstream": 1.00, "luxury": 1.00, "truck": 0.97, "sports": 1.25,
                "ev": 1.05, "minivan": 0.88}
# Named-driver exclusions. Illinois lets an insurer and its policyholder exclude a named person from a policy (the
# exclusion is noted on the insurance card: 625 ILCS 5/7-602; the reference is ASSUMED, from memory of the statute,
# not checked against a source in this repository). `share` of policies list a household member who is excluded
# (ASSUMED), more often in the non-standard company and less in the preferred one (`tier_weight`, relative odds by
# company tier; ASSUMED): a son or daughter aged 16 to 24 (`youthful_p` of the exclusions in households whose named
# insured is 36 to 62) or another adult with a bad driving record (at least one major violation in the three years
# before the policy was underwritten). The policyholder excludes them to keep the premium down, so they are not
# rated: never a car's rated driver, and their age and record enter no premium, no underwriting review and no
# discount. They are riskier than their age alone says (`latent`: a multiplier on their at-fault propensity,
# ASSUMED), and they still take a household car now and then: `use` is their at-fault crash rate in the household's
# cars as a share of what it would be if they drove one as its main driver (ASSUMED). Such a crash is reported and
# denied: every coverage claimed is opened and closed without payment or expense (claim.denial_reason). An exclusion
# is written with the policy and lasts as long as it does; a driver who joins mid-term is always rated.
EXCLUDED = dict(share=0.020, tier_weight=[0.5, 1.0, 2.5], youthful_p=0.70, latent=1.8, use=0.15,
                majors=0.4, minors=1.5)      # the bad record: one major violation plus Poisson(majors), and Poisson(minors)
PARKING = ["Street", "Driveway/Lot", "Garage"]
PARKING_HIT_FACTOR = [1.5, 1.0, 0.6]      # hit-while-parked, vandalism
PARKING_THEFT_FACTOR = [1.3, 1.0, 0.5]
PARKING_WEATHER_FACTOR = [1.0, 1.0, 0.45]
ANTI_THEFT_FACTOR = 0.80

# Calendar effects. Seasonality and the theft year index come from Chicago police data
# (reference/month_seasonality.csv, reference/year_indices.csv). The rest is below.
FREQ_TREND_CRASH = {2021: 0.96, 2022: 0.98, 2023: 1.01, 2024: 1.00, 2025: 0.99, 2026: 0.98}   # ASSUMED, near flat
THEFT_YEAR_DAMPING = 0.55            # non-Kia/Hyundai theft follows the Chicago index ** damping (ASSUMED)
KIA_HYUNDAI_THEFT = {2021: 1.0, 2022: 4.0, 2023: 6.0, 2024: 3.5, 2025: 2.5, 2026: 1.8}   # extra multiplier (ASSUMED, stylised)
KIA_HYUNDAI_MODEL_YEARS = (2011, 2021)   # key-start models; electric models were not affected
# Which 2011-21 Kias and Hyundais had a passive immobiliser, by series and model year: "std" standard, "opt" optional
# (on some trims, those with push-button start), "na" not available. A car without one has a steel key and a
# turn-to-start ignition, the cars the theft wave targeted (Kia's 2023 software upgrade letters to owners). 2015-19:
# HLDI Bulletin 38(28), December 2021, Table 1, which lists every 2015-19 Hyundai and Kia series with the immobiliser
# optional or not available, so a series it does not list had it as standard (Azera, Cadenza, Equus, Genesis, Genesis
# Coupe, Ioniq, K900, Niro, Stinger). A catalogue model spanning several HLDI series takes its main one (Santa Fe:
# the Santa Fe Sport, which had none, through 2018). Other model years take the nearest year HLDI documents (ASSUMED).
# Series first sold after 2019 follow the 2023 software campaign: the 2020-21 Venue (Hyundai's first wave), the 2021
# K5 and Seltos (Kia's eligible list) had key-start trims; the Telluride is not on Kia's list, and the Palisade on none
# found (both ASSUMED standard). Any other model (a few discontinued before 2015) is ASSUMED to have had it optional,
# as most of the brands' series then. HLDI counts series, not cars: 26% of 2015 and 78% of 2021 series had it standard.
KIA_HYUNDAI_IMMOBILISER = {
    ("Hyundai", "Accent"): [(2011, 2017, "na"), (2018, 2021, "opt")],
    ("Hyundai", "Elantra"): [(2011, 2021, "opt")],
    ("Hyundai", "Kona"): [(2018, 2021, "opt")],
    ("Hyundai", "Santa Fe"): [(2011, 2018, "na"), (2019, 2021, "opt")],
    ("Hyundai", "Sonata"): [(2011, 2021, "opt")],
    ("Hyundai", "Tucson"): [(2011, 2021, "opt")],
    ("Hyundai", "Veloster"): [(2011, 2018, "opt"), (2019, 2021, "std")],
    ("Hyundai", "Venue"): [(2020, 2021, "opt")],
    ("Kia", "Forte"): [(2011, 2021, "opt")],
    ("Kia", "K5"): [(2021, 2021, "opt")],
    ("Kia", "Optima"): [(2011, 2021, "opt")],
    ("Kia", "Rio"): [(2011, 2021, "na")],
    ("Kia", "Sedona"): [(2011, 2021, "opt")],
    ("Kia", "Seltos"): [(2021, 2021, "opt")],
    ("Kia", "Sorento"): [(2011, 2016, "opt"), (2017, 2021, "std")],
    ("Kia", "Soul"): [(2011, 2021, "opt")],
    ("Kia", "Sportage"): [(2011, 2021, "opt")],
    **{("Hyundai", m): [(2011, 2021, "std")] for m in ("Azera", "Equus", "Genesis", "Genesis Coupe", "Ioniq", "Nexo", "Palisade")},
    **{("Kia", m): [(2011, 2021, "std")] for m in ("Cadenza", "K900", "Niro", "Stinger", "Telluride")},
}
# Share of the cars of a series offering the immobiliser as an option that were built with it (its push-button-start
# trims). ASSUMED: no trim mix is published; at 40%, about three in five of the 2011-21 Kias and Hyundais sold had a
# steel key, about what the 2023 software upgrade's 8.3 million eligible US vehicles (3.8 million Hyundais and 4.5
# million Kias, NHTSA) are of the two brands' sales of those years (ASSUMED, roughly 15 million).
KIA_HYUNDAI_OPTIONAL_SHARE = 0.40
ANIMAL_SEASONALITY = [0.75, 0.65, 0.70, 0.80, 1.05, 1.10, 0.85, 0.75, 0.85, 1.40, 1.95, 1.20]
WEATHER_SEASONALITY = [0.55, 0.60, 0.90, 1.30, 1.55, 1.65, 1.55, 1.35, 0.85, 0.65, 0.55, 0.50]
GLASS_SEASONALITY = [1.20, 1.15, 1.10, 1.00, 0.95, 0.90, 0.90, 0.90, 0.90, 0.95, 1.00, 1.05]

# --------------------------------------------------------------------------
# True risk model: who gets paid, and how much
# --------------------------------------------------------------------------
# Ground-up severity trend, 2024 = 1.00 (TUNED). Triple-I/ISO paid severity rose about 15% for BI,
# 12% for PD and 6% for comprehensive from 2022 to 2024, with collision roughly flat. Policy limits
# and total-loss caps mute the trend in what is actually paid, so the ground-up indices are steeper.
SEVERITY_TREND = {
    "BI":   {2021: 0.66, 2022: 0.75, 2023: 0.87, 2024: 1.00, 2025: 1.10, 2026: 1.18},
    "PD":   {2021: 0.76, 2022: 0.86, 2023: 0.955, 2024: 1.00, 2025: 1.04, 2026: 1.08},
    "COLL": {2021: 0.85, 2022: 0.96, 2023: 0.99, 2024: 1.00, 2025: 1.03, 2026: 1.06},
    "COMP": {2021: 0.82, 2022: 0.90, 2023: 0.97, 2024: 1.00, 2025: 1.03, 2026: 1.06},
}
# What a car is worth. RESIDUAL_VALUE is its value as a share of the model year's base price at each age, at
# pre-pandemic used-car prices (ASSUMED shape: buyers pay about a tenth over the base price for trim and
# options, and a car kept roughly half its price at five years and three tenths at ten). USED_CAR_VALUE_INDEX
# lifts it to each year's used-car market: the Manheim Used Vehicle Value Index (Cox Automotive, January 1997
# = 100) stood in the low 150s before the pandemic, 257.7 at the end of 2021, 219.3 at the end of 2022, 204.0
# at the end of 2023, 204.8 at the end of 2024 and 205.5 at the end of 2025; the mid-year levels here are read
# off that path (2026 ASSUMED flat). A used car is never worth more than NEW_VALUE_CAP times the base price.
# Together they put a ten-year-old car at about 40% of its base price in 2024, in line with the vehicles
# insurers wrote off (CCC Crash Course: average total-loss vehicle value $13,400 to $13,700 in 2024-25).
RESIDUAL_VALUE_AGE = [0, 1, 3, 5, 10, 15, 20, 30]
RESIDUAL_VALUE = [1.10, 0.92, 0.71, 0.54, 0.30, 0.17, 0.11, 0.07]
NEW_VALUE_CAP = 1.15
MIN_VEHICLE_VALUE = 1_500.0
USED_CAR_VALUE_INDEX = {2021: 1.39, 2022: 1.52, 2023: 1.42, 2024: 1.31, 2025: 1.34, 2026: 1.34}
# New-car prices by model year against 2019 (approximately the BLS CPI for new vehicles, annual averages; 2026
# ASSUMED). A model year sold after prices rose was already sold at them, so the used-car index lifts a car's
# value only by how far used prices have run ahead of those, and only once it is a used car (fully from a year
# old): a new car is worth what it cost.
NEW_VEHICLE_PRICE_LEVEL = {2019: 1.00, 2020: 1.02, 2021: 1.06, 2022: 1.16, 2023: 1.20, 2024: 1.20, 2025: 1.21, 2026: 1.22}
# The used-car index before the calendars begin, for the value of a car on the day its loan was taken out (ASSUMED,
# read off the same Manheim path: 1.00 through 2019, about 5% up by mid-2020 before the 2021 run-up above).
USED_CAR_VALUE_INDEX_BEFORE = {2019: 1.00, 2020: 1.05}
# One car against another of its model year (truth.car_factor; all ASSUMED). The value above is the model year's; a
# particular car is worth that times its own condition factor (trim, options, condition and history: lognormal with
# this sigma, mean 1, fixed for the car) and a mileage adjustment: MILEAGE_VALUE_PER_1000 of its value for each 1,000
# miles its odometer stands under or over the norm for the years since it was first sold, within MILEAGE_VALUE_RANGE
# (valuation guides adjust a car some 4% to 6% for 10,000 miles either way). A mile matters less on an older car:
# past MILEAGE_VALUE_YEARS years in service the rate per 1,000 miles falls in proportion to the car's years, so the
# same proportional distance from the norm moves the value as much at any age. The norm (truth.norm_miles) is
# MILEAGE_NORM miles a year for a car's first MILEAGE_NORM_YEARS years and MILEAGE_NORM_LATE of that a year afterwards
# (an old car is little driven). MILEAGE_NORM is TUNED to the book's own average (cars here average about 9,750 miles
# a year), so the average adjustment is about nil; the others are ASSUMED.
CAR_CONDITION_SIGMA = 0.10
MILEAGE_NORM = 9_750
MILEAGE_NORM_YEARS = 20
MILEAGE_NORM_LATE = 0.25
MILEAGE_VALUE_PER_1000 = 0.004
MILEAGE_VALUE_YEARS = 5
MILEAGE_VALUE_RANGE = (0.80, 1.20)
# The odometer when a car joins a policy (population.equip_cars; ASSUMED). A model year is first sold over the year
# after it goes on sale (October 1 of the year before), and a car bought before that day comes has delivery miles
# only. Otherwise it has run the norm for its years in service, times a factor of its own: part the household's own
# driving (its true annual mileage against the norm, to the power PRIOR_MILEAGE_OWN: the car was not always theirs),
# part lognormal noise (PRIOR_MILEAGE_SIGMA), within PRIOR_MILEAGE_RANGE. From then on it runs the car's true annual
# mileage. Customers report the reading rounded (ODOMETER_ROUNDING: to the nearest this many miles, with these shares).
DELIVERY_MILES = (5, 150)
PRIOR_MILEAGE_OWN = 0.5
PRIOR_MILEAGE_SIGMA = 0.25
PRIOR_MILEAGE_RANGE = (0.30, 2.00)
ODOMETER_ROUNDING = {1_000: 0.40, 100: 0.40, 1: 0.20}

# Severity medians/sigmas at the 2024 level (lognormal; TUNED to the severity targets, compared with the
# national figures on their own definitions: see BENCHMARK in validate.py). PD_SEV and BI_SEV are the other party's
# damages; the policy pays them times the insured's share of fault (FAULT_SHARE: 92.5% on average in a crash with
# another vehicle). Their medians are TUNED to keep the expected paid loss where it was before the share applied
# (4,450 and 21,000 then): the answer key's expected property damage loss is 0.999 of what it was and its expected
# bodily injury loss 1.000. (The medians rise 7.9% and 8.8%, more than the share takes off the damages: the limits
# cap the largest claims whatever the share)
PD_SEV = dict(median=4_800, sigma=0.95)
BI_SEV = dict(median=22_850, sigma=1.40)
UM_SEV = dict(median=9_500, sigma=1.35)
MED_SEV = dict(median=1_900, sigma=0.95)
COLL_SEV = dict(median=6_900, sigma=0.90)          # ground-up repair cost for a reference vehicle
COLL_PERIL_SEV = {"AF_MV": 1.00, "AF_SV": 1.30, "NAF": 0.95, "PARKED": 0.55}
TOTAL_LOSS_THRESHOLD = 0.75                         # repair cost / actual cash value
SALVAGE_RANGE = (0.12, 0.32)                        # share of actual cash value recovered on a total loss
COMP_SEV = {                                        # lognormal (median, sigma) unless noted
    "GLASS": (800, 0.60), "THEFT_PARTIAL": (3_100, 0.90), "VANDALISM": (2_500, 0.90),
    "ANIMAL": (6_400, 0.70), "WEATHER": (3_000, 0.90), "OTHER_COMP": (2_150, 0.90),
    "HAIL_CAT": (4_300, 0.75), "WIND_CAT": (2_500, 0.85),
}
GLASS_ADAS_FACTOR = 1.7                             # windshield camera recalibration
SEGMENT_PD_SEV = {"truck": 1.15}                    # heavier striking vehicle does more damage
SEGMENT_BI_SEV = {"truck": 1.10}
SUV_PD_SEV = 1.05

# Injury settlements are negotiated, so they land on round figures (ASSUMED): each agreed amount is rounded to
# the step for its size, or to twice that step half the time; one in eight keeps its exact amount (a claim
# settled for its medical bills). Steps divide every policy limit. (upper bound of the size band, step)
SETTLEMENT_STEPS = [(1_000, 50), (5_000, 100), (25_000, 250), (100_000, 500), (np.inf, 2_500)]
SETTLEMENT_EXACT_P = 0.125

# Claim propensities (ASSUMED unless noted)
P_PD_GIVEN_AF_MV = 0.96
P_PD_GIVEN_AF_SV = 0.15
P_BI_GIVEN_AF_MV = 0.26            # TUNED; scaled by ZIP below
P_BI_GIVEN_AF_SV = 0.03
BI_TERRITORY_EXPONENT = 0.6         # injury claims are more common per crash in high-hazard ZIPs
BI_CLAIMANTS_P = [0.72, 0.20, 0.06, 0.02]
P_MED = {"AF_MV": 0.12, "AF_SV": 0.15, "NAF": 0.06}
P_UNINSURED_BASE = 0.16             # other driver uninsured or fled; Chicago hit-and-run share is ~31% of crashes
P_UM_INJURY = 0.20
P_FILE_COLL = {"AF_MV": 0.86, "AF_SV": 0.86, "NAF": 0.48, "NAF_UNINSURED": 0.90, "PARKED": 0.70}
P_SUBROGATION = {"NAF": 0.85, "PARKED": 0.10}
# Of what the other party owes, the part the company collects (ASSUMED). The other party owes the loss less the
# insured's own share of fault (FAULT_SHARE below), so the recovery is this times the other party's share
SUBROGATION_SHARE = (0.75, 1.00)
# The insured's share of fault in a crash with another vehicle, in whole percent, drawn with the crash
# (truth.fault_share). The rule is ANCHORED: Illinois' modified comparative negligence (735 ILCS 5/2-1116) bars a
# party more than 50% at fault from recovering and reduces anyone else's damages by their own share. So an insured
# at fault (AF_MV) is 51% to 100% at fault and pays the other party's damages times that share; an insured not at
# fault (NAF) is 0% to 49% at fault, the other party recovers nothing from the policy, and the company's subrogation
# recovers at most the other party's share of the insured's loss. A single-vehicle crash is the insured's alone
# (100%). The shape is ASSUMED: most crashes are settled as one driver's fault (p_whole: the share of crashes at
# `whole`, 100% or 0%), the rest spread evenly over the whole percents from low to high.
FAULT_SHARE = {"AF_MV": dict(whole=100, p_whole=0.70, low=51, high=99), "AF_SV": dict(whole=100, p_whole=1.0, low=100, high=100),
               "NAF": dict(whole=0, p_whole=0.80, low=5, high=49)}
# The insured's collision deductible comes back with a subrogation recovery (ANCHORED: 215 ILCS 5/143b: an insurer
# whose collision payment was reduced by a deductible is subrogated to the insured's whole collision claim, the
# deductible included, and pays the insured the full pro rata deductible share out of the recovery). The other
# insurer's payment is recorded gross, and the company pays the insured the deductible times the share recovered the
# day it banks the recovery (claims._schedule: a `Deductible Reimbursement`). Nothing is taken off for collection
# costs (ASSUMED: the statute allows only actual attorney, collection and adjuster fees, which are not modeled).
#
# A car is in the shop, off the road, while a paid collision or comprehensive repair (glass aside) is done: for the
# days a rental car is kept (RENTAL_DAYS["repair"], drawn for every paid repair, rented car or not). It has none of
# these losses on those days (truth.off_the_road; ASSUMED which: the ones that happen while it is driven, an animal
# strike among them; a car at a body shop can still be stolen, vandalized, hit where it stands or caught in a storm)
OFF_ROAD_PERILS = ("AF_MV", "AF_SV", "NAF", "ANIMAL")
# How the costs of one crash move together (ASSUMED). Each crash has a severity, a standard normal draw, and each
# of these draws is correlated with it (a Gaussian copula): the damage to the insured car, the damage to the other
# car, whether anyone is hurt and how badly, medical payments, whether the car is towed, and the days in a rental
# car (with the repair). Every coverage keeps its own distribution. An injury or medical payment is likelier in a
# severe crash and costlier there, so the claims that happen would cost more on average than calibrated: their
# costs are scaled back by that selection's known lift (truth.selection_lift), keeping expected costs unchanged.
CRASH_SEVERITY_CORR = {"COLL": 0.6, "PD": 0.5, "INJURY": 0.45, "INJURY_SEV": 0.35, "MED": 0.4, "TOW": 0.6, "RENT_DAYS": 0.5,
                       "DEATH": 0.8}
# A crash can kill the insured at the wheel (ASSUMED, sized on NHTSA's counts: about 20,000 drivers die a year in
# some 10 million vehicles in police-reported crashes, 0.2%; an insurance claim is often a smaller crash than a
# police report, and single-vehicle crashes are about half of fatal ones). The chance is per crash with an insured
# driver, rises for older drivers (frailer), and follows the crash's severity (the copula above). Most die on the
# day of the crash; the rest within a month (NHTSA counts deaths within 30 days). A death in a crash is on top of
# general mortality (MORTALITY_RATE), which includes road deaths, about 1% of all deaths: a negligible overlap.
CRASH_DEATH_P = {"AF_MV": 0.0008, "AF_SV": 0.0035, "NAF": 0.0008}
CRASH_DEATH_AGE_KNOTS, CRASH_DEATH_AGE_FACTOR = [16, 25, 65, 75, 85], [1.2, 1.0, 1.0, 1.7, 2.8]
CRASH_DEATH_SAME_DAY_P = 0.7
CRASH_DEATH_DELAY_MEAN, CRASH_DEATH_DELAY_MAX = 7.0, 30
# The household's other listed drivers ride along in some crashes, by their role (named insured, spouse, other adult,
# child; ASSUMED: a car trip carries about 1.5 people on average, NHTS, and most passengers are family). A passenger
# dies with the same crash severity behind it, at a little less than the driver's risk, and their age's frailty
# (ASSUMED, after NHTSA's occupant fatality counts: about one passenger killed for every three or four drivers, children
# and passengers from outside the household included). Children under 16 and passengers from outside the household are
# not people the data follows: they appear only as unnamed claimants.
RIDE_ALONG_P = [0.18, 0.18, 0.10, 0.12]
PASSENGER_DEATH_FACTOR = 0.8
P_FILE_BELOW_DEDUCTIBLE = 0.75      # claims opened then closed without payment
CWP = {"PD": 0.05, "BI": 0.14, "UM": 0.14, "MED": 0.05, "COLL": 0.03, "COMP": 0.04, "RENT": 0.02, "TOW": 0.02, "UMPD": 0.03,
       "GAP": 0.02}
# Claims opened and closed without payment, beyond those above (ASSUMED rates). Together they bring the share
# of closed claims without payment near the 2025 industry figures: about 45% for liability and medical
# claims and just under 25% for collision and comprehensive (WSJ analysis of insurer filings with the NAIC).
P_LIABILITY_DENIED = {"PD": 0.45, "BI": 0.12}        # the other driver claims against an insured not at fault
P_INJURY_NOT_PURSUED = {"AF_MV": 0.55, "AF_SV": 0.08}   # an injury claim is opened but never paid
P_FIRST_PARTY_WITHDRAWN = 0.60                       # damage reported, then not pursued (or paid by the other insurer)
P_COMP_ONLY = 0.29     # vehicles without collision that carry comprehensive (Illinois: 82.6% collision and 87.5%
                       # comprehensive per liability car-year, NAIC Auto Insurance Database 2023)
CHARGEABLE_THRESHOLD = 1_000        # paid amount that makes an at-fault claim surchargeable: cumulative PD, BI
                                    # and collision payments reaching it
CHARGEABLE_POSTING_DAYS = 1         # the claim goes on the driver's record this many days after that payment is
                                    # booked. With dates only, this fixes the order of events on one day: a
                                    # rating dated D uses records with a known date of D or earlier, and nothing
                                    # that happens on D itself (a loss or a payment) can carry a known date of D

# --------------------------------------------------------------------------
# Driver record (ASSUMED rates; tuned so ~84% of drivers have no violation in 3 years)
# --------------------------------------------------------------------------
VIOLATION_RATE = 0.064              # minor moving violations per driver-year for a reference driver
MAJOR_VIOLATION_RATE = 0.0035
VIOLATION_LATENT_EXPONENT = 0.8     # how strongly violations follow the latent risk
MINOR_VIOLATIONS = ["Speeding 1-14 mph over", "Speeding 15-25 mph over", "Disobeyed traffic signal",
                    "Disobeyed stop sign", "Improper lane usage", "Following too closely",
                    "Using phone while driving", "Failure to yield"]
MINOR_VIOLATION_P = [0.34, 0.16, 0.12, 0.10, 0.09, 0.05, 0.08, 0.06]
MAJOR_VIOLATIONS = ["DUI", "Reckless driving", "Driving while suspended", "Speeding 26+ mph over",
                    "Leaving the scene"]
MAJOR_VIOLATION_P = [0.40, 0.18, 0.17, 0.17, 0.08]
LOOKBACK_DAYS = 3 * 365

# --------------------------------------------------------------------------
# Rating plan (what the insurer charges)
# --------------------------------------------------------------------------
# The plan is fitted by minimum bias to the company's own claims experience, credibility-weighted with a
# bureau complement, then the deliberate distortions below are applied. They are the "answers" a case study
# can look for; they are also written to answer_key/rating_plan.json.
TARGET_LOSS_RATIO = 0.825           # at day-one cost levels, before catastrophes: the book starts under-priced,
                                    # as the industry was entering 2022 after pandemic-era rate cuts (TUNED so
                                    # accident-year loss ratios follow the industry: about 80% in 2022, 73-75%
                                    # in 2023, 63-66% in 2024 and about 61% in 2025; see validate.py)
COMP_CAT_LOAD = 1.16                # catastrophe provision in comprehensive rates
# The experience the plan is fitted to (ASSUMED shapes). It is simulated: what the book as first written would
# produce over EXPERIENCE_YEARS of losses at day-one cost levels, each coverage's claim count Poisson around the
# true expected cost divided by a typical paid claim, each claim gamma-distributed (EXPERIENCE_SEVERITY: mean
# and coefficient of variation, near the paid severities validate.py compares with). Each rating level's
# experience gets limited-fluctuation credibility Z = sqrt(claims / standard), the standard being
# FULL_CREDIBILITY_CLAIMS (the count within 5% of its expected value 90% of the time) times 1 + CV^2 for pure
# premium (Mahler and Dean, "Credibility", Foundations of Casualty Actuarial Science, 2001). The rest, 1 - Z,
# comes from the complement: a bureau relativity, here the relativity the true costs indicate off by a random
# BUREAU_ERROR (lognormal sigma), since an industry book is not this book. The overall rate level is set from
# the whole book's experience.
EXPERIENCE_YEARS = 3
EXPERIENCE_SEVERITY = {"BI": (25_000, 1.5), "PD": (6_500, 1.0), "UM": (25_000, 1.5), "MED": (4_000, 1.3),
                       "COLL": (6_300, 1.0), "COMP": (2_800, 1.5), "RENT": (800, 0.6), "TOW": (120, 0.5),
                       "UMPD": (2_800, 0.9)}
FULL_CREDIBILITY_CLAIMS = 1082
BUREAU_ERROR = 0.05
# Coverages too thin for the company's own experience to set their rate level (ASSUMED practice: a carrier files the
# bureau's loss cost for a minor coverage): the level is the bureau's (the true expected cost, off by BUREAU_ERROR),
# credibility-weighted with the book's own experience by its claim count, as each rating level is. Their experience
# and bureau draws come from a stream of their own (rating.fit), so adding one leaves the other coverages' plan alone.
BUREAU_RATED = ["UMPD"]
N_TERRITORIES = 12
PLANTED_DISTORTIONS = {
    # the class factor multipliers apply to the coverages a driver's age drives (DRIVER_COVERAGES)
    "class": {"16-17 M": 0.80, "16-17 F": 0.80, "18-20 M": 0.82, "18-20 F": 0.82,
              "21-24 M": 0.90, "21-24 F": 0.90, "75+": 0.88},
    "mileage_exponent": 0.5,        # mileage relativities are flattened (square root of the fitted value)
}
# Filed discounts and surcharges (ASSUMED, typical of filed personal auto plans). Unlike the class, territory,
# vehicle and insurance-score relativities, these are not fitted to the experience: a real carrier files
# them as round percentages, partly for marketing and retention, and they are only roughly what the risk
# justifies. The rest of the plan is fitted around them. (levels in the order of rating.LEVELS; coverages they
# apply to). The answer key's rating_plan.json gives what each is truly worth beside what is filed.
LIABILITY_AND_COLLISION = ["BI", "PD", "UM", "MED", "COLL"]
DRIVER_COVERAGES = ["BI", "PD", "MED", "COLL"]
MAIN_COVERAGES = ["BI", "PD", "UM", "MED", "COLL", "COMP"]
FILED_DISCOUNTS = {
    "multi_car": ([1.00, 0.90], MAIN_COVERAGES),                 # 10% multi-car discount
    "multi_policy": ([1.00, 0.92], MAIN_COVERAGES),              # 8% multi-policy (bundling) discount
    "homeowner": ([1.00, 0.95], LIABILITY_AND_COLLISION),        # 5% homeowner discount
    "paid_in_full": ([1.00, 0.94], MAIN_COVERAGES),              # 6% paid-in-full discount
    "prior_insurance": ([1.08, 1.00], LIABILITY_AND_COLLISION),  # 8% surcharge without prior insurance
    "tenure": ([1.00, 0.98, 0.96, 0.94], MAIN_COVERAGES),        # loyalty discount: 2%, 4%, 6%
    "good_student": ([1.00, 0.90], DRIVER_COVERAGES),            # 10% good-student discount
    "married": ([1.00, 0.95], DRIVER_COVERAGES),                 # 5% married discount
}

# Filed rate changes, by effective date (sized to the industry cycle; timing ASSUMED, and TUNED with the target
# loss ratio so accident-year loss ratios, catastrophes included, follow the industry path). US private auto
# rates rose 12.1% in 2022, 16.5% in 2023 and 7.6% in 2024 (S&P Global RateWatch), approved increases slowed to
# 3.7% in 2025 (AM Best), and Illinois' largest writer cut rates in 2025 (State Farm). Cumulative here: +48%.
RATE_CHANGES = [("2022-04-01", 0.04), ("2022-10-01", 0.08), ("2023-01-01", 0.10), ("2023-07-01", 0.09),
                ("2024-03-01", 0.08), ("2025-03-01", 0.02), ("2026-06-01", -0.02)]

# --------------------------------------------------------------------------
# Retention and cancellation (ASSUMED)
# --------------------------------------------------------------------------
RENEWAL_BASE_LOGIT = {6: 2.57, 12: 1.90}
# A customer who had a claim since the last renewal offer is likelier to leave: any claim, more if it was
# at fault (a surcharge is coming, on top of the price effect below), more again after a second (renewal
# logit; ASSUMED, sized to a real motor portfolio in which a contract with a claim in the period was 1.45
# times as likely to end as one without: docs/real_data_comparison.md).
CLAIM_RETENTION = dict(any=-0.55, at_fault=-0.45, repeat=-0.30)
# (a roadside assistance call is a service used, not a claim that sends a customer shopping: it does not count here,
# nor on any driving record or in any underwriting review, which read only at-fault accidents)
NOT_A_CLAIM_AT_RENEWAL = ["ROADSIDE"]
PRICE_ELASTICITY = 6.0              # logit points per 100% premium increase above the tolerance
PRICE_TOLERANCE = 0.03
MIDTERM_INSURED_REQUEST_RATE = 0.030   # per year
NONPAY_RATE = {"Paid in Full": 0.0, "Monthly EFT": 0.022, "Monthly Bill": 0.065}   # per year, mid score
NONPAY_NEW_BUSINESS = 1.6            # new customers miss payments more often in their first term
# A cancellation for non-payment follows a missed instalment (billing.py): instalments fall due monthly on the
# policy's anniversary day, and cover ends some days after the one that went unpaid (a past-due notice, then a
# notice of cancellation at least 10 days ahead, as Illinois requires). Which instalment is missed: each later
# one is this much less likely than the one before (new customers default early).
NONPAY_INSTALLMENT_DECAY = {"new": 0.55, "renewal": 0.85}
NONPAY_GRACE_DAYS = (21, 28)         # from the missed due date to the cancellation taking effect
# Reinstatement (ASSUMED: carriers commonly reinstate a policy cancelled for non-payment when the past-due amount
# is paid within about 30 days). A share `p` of the households cancelled for a missed instalment pay everything past
# due, and a reinstatement fee, `mean_days` after the cancellation on average and within `window_days`; the policy
# is then reinstated with no lapse in cover: a Reinstatement transaction, effective the cancellation date, puts back
# the premium the Cancellation returned. A cancellation too close to the term's end to be reinstated before its
# renewal is offered stands, as does one whose payment would arrive after the valuation date.
REINSTATEMENT = dict(p=0.30, window_days=30, mean_days=7.0, fee=25.00)
UW_CANCEL_NEW_BUSINESS_P = 0.008
UW_CANCEL_DAYS = (36, 60)            # an underwriting cancellation takes effect this many days after inception
UW_NOTICE_DAYS = 31                  # its notice of cancellation is mailed at least this many days before
CANCEL_KEYING_MAX_DAYS = 10                # an insured-request cancellation is keyed within two weeks of taking effect

# The manual's waiver rule (ASSUMED; filed manuals commonly waive a few dollars): an additional or return premium
# under this amount on a mid-term change or a cancellation is waived, not billed or refunded, and a balance under it
# left on a cancelled account, either way, is waived on the cancellation (tables._transactions).
# The least a claim pays (ASSUMED). A physical damage loss that exceeds its deductible by less is not pursued (it is
# filed and closed without payment as often as one under the deductible), and no single payment of a settlement is
# smaller: an interim payment that would be is paid with the settlement.
MIN_CLAIM_PAYMENT = 25.00
# Nobody insures a car against a loss its deductible would swallow: a collision deductible is no more than this share
# of the car's value (ASSUMED), stepped down to the highest option that qualifies when the car is insured and at each
# renewal as it loses value.
MAX_DEDUCTIBLE_SHARE = 0.50
PREMIUM_WAIVER_UNDER = 5.00
# The mailing address (ASSUMED; tables._mailing_zip). Nearly every household gets its mail where the cars are kept. A
# few do not (a post office box, a second home, a student away, a relative who handles the paperwork): their mailing
# ZIP code is another one of the area's, most of them near the garaging address (weighted by population and by
# exp(-miles / MAILING_NEARBY_MILES)), the rest anywhere in it. It is an address only: nothing is rated on it.
MAILING_ELSEWHERE_P = 0.03
MAILING_NEARBY_P = 0.80
MAILING_NEARBY_MILES = 8.0

# --------------------------------------------------------------------------
# Quotes (ASSUMED). Conversion at the market price by channel, how strongly it falls as our price rises
# above the best competing quote, and how widely our price varies around that quote.
# --------------------------------------------------------------------------
QUOTE_CONVERSION = {"Independent Agent": 0.22, "Exclusive Agent": 0.38, "Direct": 0.12}   # at the market's price level
QUOTE_PRICE_ELASTICITY = 5.0         # logit points per unit of log(our price / best competing price)
COMPETITOR_PRICE_SIGMA = 0.18
# Competitors price closer to the risk than our plan does: each quote's competitive position moves by this share of
# our premium's error against what its rating variables are truly worth (the plan's indicated relativities; ASSUMED).
# So we win more of the quotes we under-price (young drivers, high mileage) and fewer of those we over-price.
COMPETITOR_ACCURACY = 0.75
COMPARATIVE_RATER_CHANNELS = ["Independent Agent"]   # competing quotes are seen only through agents' comparative raters
# The market (see market.py). Its rate level: US private auto rates rose 12.1% in 2022, 16.5% in 2023 and 7.6% in
# 2024 (S&P Global RateWatch) and approved increases slowed to 3.7% in 2025 (AM Best); 2026 is ASSUMED. Each
# year's change is spread evenly over the year, while the company's own filed changes (RATE_CHANGES) land on
# their effective dates, so the company is dearer than the market after each increase until the market catches up.
MARKET_RATE_CHANGE = {2021: 0.0, 2022: 0.121, 2023: 0.165, 2024: 0.076, 2025: 0.037, 2026: -0.005}
MARKET_REFERENCE_DATE = "2022-01-01"     # the day the company's rate level and the market's are level
MARKET_RETENTION = 1.5                   # renewal logit per unit of log(own rate level / market's) on the offer day
# How many households shop (ASSUMED shapes). By month: most in late winter and spring, when tax refunds arrive
# and cars are bought, fewest around the year-end holidays. By year: shopping rose as premiums did, to record
# levels in 2024 (as LexisNexis' Insurance Demand Meter reported), and eased afterwards.
SHOPPING_SEASONALITY = [0.98, 1.06, 1.14, 1.08, 1.03, 1.01, 1.00, 1.02, 0.97, 0.95, 0.91, 0.85]
SHOPPING_YEAR = {2021: 0.90, 2022: 0.92, 2023: 1.00, 2024: 1.12, 2025: 1.08, 2026: 1.02}

# --------------------------------------------------------------------------
# The company's history (ASSUMED). It was founded in January 2000: no policy, agency appointment or producer is
# older. Its systems went live over the years (identifiers.KEY_SYSTEMS), and each numbers its records from then.
# --------------------------------------------------------------------------
FOUNDED = "2000-01-01"
COMPANY_SIZE_AT_FOUNDING = 0.25     # its size in 2000 as a share of its size from 2022, growing evenly in between

# --------------------------------------------------------------------------
# General ledger (ledger.py). The books open the day before the extract begins with surplus of this share of the
# annual premium then in force (ASSUMED; US personal auto carriers write roughly two dollars of premium per
# dollar of surplus), held as cash. The parent of the group (ledger.PARENT_COMPANY), a mutual with no shareholders to
# raise capital from, holds the group's capital: it opens with a dollar of surplus of its own for each dollar of its
# premium (ASSUMED: mutual auto insurers run well under the stock companies' leverage), and besides it its investment
# in the two companies it owns, carried at their surplus.
# --------------------------------------------------------------------------
OPENING_SURPLUS_SHARE = 0.50
PARENT_OPENING_SURPLUS_SHARE = 1.00

# --------------------------------------------------------------------------
# Catastrophes: REAL storms in the seven counties, from NOAA's Storm Events Database (scripts/
# build_catastrophe_events.py, which states the thresholds: hail, flash flooding and wind days big enough to
# damage many cars). The date, place, peril and footprint are NOAA's reports; how likely a car is to be hit
# (the peak, at the centre) is ASSUMED, scaled by the storm's severity; the claims are simulated. NOAA's data
# ran to mid-August 2026 when the list was built.
# (id, date, description, peril, centre lat, centre lon, radius miles, peak hit probability)
# --------------------------------------------------------------------------
CAT_EVENTS = [
    ("CAT-2023-01", "2023-04-04", "Large hail - Fox Valley, Kendall County and the North Shore", "HAIL_CAT", 41.91, -88.20, 20.0, 0.0500),
    ("CAT-2023-02", "2023-07-02", "Record rainfall and flash flooding - Cook County and the west suburbs", "FLOOD_CAT", 41.80, -87.87, 10.0, 0.0140),
    ("CAT-2024-01", "2024-02-27", "Hail and tornadoes - southwest suburbs", "HAIL_CAT", 41.72, -88.01, 15.7, 0.0370),
    ("CAT-2024-02", "2024-07-15", "Derecho and 27 tornadoes - metro wide", "WIND_CAT", 41.76, -87.92, 26.5, 0.0120),
    ("CAT-2025-01", "2025-06-08", "Large hail - Batavia and central Kane County", "HAIL_CAT", 41.85, -88.34, 6.0, 0.0400),
    ("CAT-2025-02", "2025-07-25", "Flash flooding - southeast DuPage and central Cook", "FLOOD_CAT", 41.73, -88.06, 7.5, 0.0116),
    ("CAT-2025-03", "2025-08-17", "Flash flooding - Chicago and the south and west suburbs", "FLOOD_CAT", 41.78, -87.87, 10.0, 0.0123),
    ("CAT-2026-01", "2026-03-10", "Giant hail - Fox Valley, Joliet and Chicago", "HAIL_CAT", 41.74, -88.11, 20.0, 0.0350),
    ("CAT-2026-02", "2026-06-10", "Derecho - metro wide", "WIND_CAT", 41.79, -88.05, 24.1, 0.0100),
    ("CAT-2026-03", "2026-07-27", "Hail, wind and flooding - DuPage and the west and southwest suburbs", "HAIL_CAT", 41.80, -87.97, 20.0, 0.0480),
]
# When each storm struck, in local clock hours: from its first NOAA report to the time by which nine in ten of its
# reports had ended (scripts/build_catastrophe_events.py). A catastrophe claim's loss time falls inside it.
CAT_HOURS = {"CAT-2023-01": (12.75, 14.50), "CAT-2023-02": (9.25, 17.00), "CAT-2024-01": (18.75, 20.75),
             "CAT-2024-02": (19.00, 22.00), "CAT-2025-01": (14.50, 15.00), "CAT-2025-02": (11.50, 16.25),
             "CAT-2025-03": (1.75, 8.00), "CAT-2026-01": (16.75, 19.75), "CAT-2026-02": (14.75, 16.25),
             "CAT-2026-03": (10.75, 15.75)}

# --------------------------------------------------------------------------
# Claim handling (ASSUMED)
# --------------------------------------------------------------------------
BRANCHES = [(1, "Chicago City Field Office", "Chicago"), (2, "Suburban Auto Damage Center", "Schaumburg"),
            (3, "Casualty and Injury Unit", "Oak Brook"), (4, "Express and Glass Desk", "Naperville"),
            (5, "Total Loss and Theft Unit", "Chicago"), (6, "Catastrophe Response Team", "Aurora")]
COMPANIES = [(1, "Lakefront Preferred Insurance Company", "Preferred", "Chicago"),
             (2, "Lakefront Mutual Automobile Insurance Company", "Standard", "Chicago"),
             (3, "Prairie Path Casualty Company", "Non-Standard", "Oak Brook")]
TIER_NAMES = ["Preferred", "Standard", "Non-Standard"]
PAY_PLANS = ["Paid in Full", "Monthly EFT", "Monthly Bill"]

PERIL_DESCRIPTION = {
    "AF_MV": "Collision with another vehicle - insured at fault",
    "AF_SV": "Single-vehicle collision - insured at fault",
    "NAF": "Collision with another vehicle - insured not at fault",
    "PARKED": "Struck while parked or unoccupied",
    "GLASS": "Glass damage", "THEFT_TOTAL": "Theft of vehicle", "THEFT_PARTIAL": "Theft of parts or contents",
    "VANDALISM": "Vandalism", "ANIMAL": "Collision with animal", "WEATHER": "Hail, wind or falling object",
    "FLOOD": "Flood or water damage", "FIRE": "Fire", "OTHER_COMP": "Other comprehensive loss",
    "HAIL_CAT": "Hail (catastrophe)", "WIND_CAT": "Wind or tree damage (catastrophe)",
    "FLOOD_CAT": "Flood (catastrophe)",
    "ROADSIDE": "Roadside assistance (breakdown tow, flat tire, lockout, jump-start or fuel delivery)",
}
COVERAGE_NAMES = {"BI": "Bodily Injury Liability", "PD": "Property Damage Liability",
                  "UM": "Uninsured/Underinsured Motorist BI", "MED": "Medical Payments",
                  "COLL": "Collision", "COMP": "Comprehensive", "RENT": "Rental Reimbursement",
                  "TOW": "Towing and Labor", "UMPD": "Uninsured Motorist Property Damage", "GAP": "Loan/Lease Gap"}
DENIAL_REASONS = ["", "Excluded Driver"]          # claim.denial_reason
COVERAGES = list(COVERAGE_NAMES)
# Coverages priced as a percentage of other coverages' premiums, not fitted to experience (rating.premium)
LOADED_COVERAGES = ["GAP"]


def year_series(table: dict[int, float], years: np.ndarray) -> np.ndarray:
    """Look up a per-year table for an array of calendar years (clamped to the table's range)."""
    ks = np.array(sorted(table))
    vals = np.array([table[k] for k in ks])
    return vals[np.clip(np.searchsorted(ks, years), 0, len(ks) - 1)]
