"""Claim lifecycle: reporting, expenses, closure, payments, recoveries and reserves.

The simulation knows the ultimate cost of every claim. `Development` decides when each dollar
moves, as the claims happen, so the simulation can tell when the insurer learns of a claim and
when it becomes chargeable. `develop` then cuts everything off at the valuation date: later
payments are not yet made, open claims carry an (imperfect) case reserve, and claims not yet
reported are left out of the extract entirely and written to the answer key instead.

Payment patterns (ASSUMED, by coverage). Glass and most injury claims settle in one payment.
Physical damage is often paid on the first estimate and topped up by supplements; property
damage liability may pay loss of use before the repair; injury claims sometimes get an advance;
medical payments follow the bills. A total loss on a financed or leased car pays off the lender
first (the loan's balance on the loss day, never more than the settlement; a leasing company, which
owns the car, takes the whole settlement) and the owner gets what is left; the car's gap cover, if
it has it, then pays the lender what the balance exceeds the car's value by, up to its limit. A car
owned outright is paid to its owner. Title and fee costs may be paid later. A few
payments are voided and reissued, and a few closed features reopen for a supplemental payment.
When subrogation recovers on a collision claim, the insured's deductible comes back with the company's
own loss, in the same share, and is paid on to the insured the day the recovery is banked.
Every feature's payments add up to its ultimate paid loss to the cent.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from . import config as C

REPORT_LAG_MEAN = {"AF_MV": 2.0, "AF_SV": 2.0, "NAF": 2.5, "PARKED": 3.0, "GLASS": 4.0, "THEFT_TOTAL": 1.0,
                   "THEFT_PARTIAL": 2.0, "VANDALISM": 3.0, "ANIMAL": 1.5, "WEATHER": 6.0, "FLOOD": 3.0, "FIRE": 1.0,
                   "OTHER_COMP": 4.0, "HAIL_CAT": 9.0, "WIND_CAT": 5.0, "FLOOD_CAT": 3.0,
                   "ROADSIDE": 0.3}       # the call for help is the first notice; a few pay a tow themselves and claim later
# Days from first notice until a coverage is claimed: (probability opened at first notice, mean days for
# most later ones, share opened much later, median days for those). Injury claimants often present weeks or
# months later; a few only near the statute of limitations (2 years for injury, 5 for property damage in
# Illinois: 735 ILCS 5/13-202 and 13-205). Fitted to a US insurer's BI report lags, 27% on the accident
# day, 84% within 5 days, 97.5% within 90 and 99.2% within a year (CAS Loss Simulation Model Working
# Party, Ball State University paper); the other shapes are ASSUMED.
OPEN_LAG = {"BI": (0.80, 8.0, 0.045, 160.0), "UM": (0.78, 12.0, 0.05, 170.0), "MED": (0.90, 20.0, 0.0, 1.0),
            "PD": (0.92, 20.0, 0.02, 90.0),
            # Underinsured motorist cover is excess over the at-fault driver's liability insurance (215 ILCS 5/143a-2):
            # the insured claims it once treatment shows the injury is worth more than that driver's limit, weeks or
            # months after the crash, seldom at first notice (ASSUMED: median about two months, an eighth within a week)
            "UIM": (0.05, 75.0, 0.12, 240.0),
            # gap cover is set up once the car is found a total loss and the lender has quoted its payoff (ASSUMED)
            "GAP": (0.0, 10.0, 0.0, 1.0)}
OPEN_LAG_SIGMA = 1.0
UIM_TENDER_SPAN = (0.2, 0.9)       # ASSUMED: where between an accident's first UIM opening and first payment the other insurer tenders
OPEN_LAG_CAP = {"BI": 700, "UM": 700, "MED": 700, "PD": 1800}      # days after the accident, inside the statute
# The formula (average) reserve set at first notice, at 2024 cost levels (ASSUMED), moved with each coverage's own
# severity trend (RESERVE_TREND, config.SEVERITY_TREND: 2024 = 1.00); rental and towing, paid within fixed dollar
# limits, do not move. Property coverages' are near the average paid per claim opened, nil payments included, as
# carriers set average reserves to be adequate in aggregate (glass separately: GLASS_FORMULA_RESERVE); injury ones
# start low, as injury case reserves do
FORMULA_RESERVE = {"BI": 12_000, "UM": 10_000, "MED": 1_700, "PD": 5_000, "COLL": 5_000, "COMP": 3_000, "RENT": 600, "TOW": 100,
                   "UMPD": 2_500, "GAP": 2_500}
RESERVE_TREND = {"BI": "BI", "UM": "BI", "MED": "BI", "PD": "PD", "COLL": "COLL", "COMP": "COMP", "UMPD": "COLL"}
# Uninsured motorist property damage is handled as a collision claim is (an appraisal, the same payment pattern and
# time to close): the coverage each feature is handled as
HANDLED_AS = {"UMPD": "COLL"}
GLASS_FORMULA_RESERVE = 900
# precautionary injury claims and claims against an insured not at fault get a nominal reserve (ASSUMED)
NOMINAL_RESERVE = {"BI": 2_500, "PD": 750}
# At first notice of an at-fault crash nobody knows which of the injury claims set up will be pursued: a claimant who
# will never come forward and one who has not come forward yet look alike. So a precautionary injury feature (one
# never pursued: truth.simulate's `unpaid`) is not always on the nominal reserve from its first day, nor a pursued one
# always on the formula reserve. Some precautionary features open on the formula reserve, as any injury claim does, and
# are cut to the nominal reserve at a review once the claimant has not come forward; some pursued features set up at
# first notice open on the nominal reserve, the claimant not having presented yet, and are raised to the formula
# reserve at a review once they do (claims._presentation). Claims against an insured not at fault keep the nominal
# reserve throughout: the insured's fault is known at first notice
PRECAUTION_FORMULA_P = 0.65        # ASSUMED: share of precautionary injury features opened on the formula reserve
UNPRESENTED_NOMINAL_P = 0.50       # ASSUMED: share of pursued injury features set up at first notice opened on the nominal one
PRESENTATION_DAYS = (30, 90)       # ASSUMED: days after opening of the review that cuts the reserve (uniform)
PRESENTED_DAYS = (30, 150)         # ASSUMED: days after opening until a claimant presents and the reserve is raised (uniform)
# A claim is shown to be pursued, whatever the review cycle, by an attorney's letter of representation, a suit or a
# payment on it: the adjuster reviews the reserve within a few business days of the letter or the suit (ASSUMED: 0 to
# PRESENTATION_REVIEW_BUSINESS_DAYS, uniform), and on or before the payment. A represented claim is never cut to the
# nominal reserve as given up on, and one on the nominal reserve when the attorney appears is raised (_presentation)
PRESENTATION_REVIEW_BUSINESS_DAYS = 3
# log-scale (bias, noise) of an adjuster's early estimate of ultimate. Injury estimates start at about 86% of
# ultimate on average (exp(bias + noise^2 / 2)), so injury case incurred develops upward as claims mature
RESERVE_ERROR = {"BI": (-0.30, 0.55), "UM": (-0.30, 0.55), "MED": (-0.10, 0.35), "PD": (0.0, 0.20),
                 "COLL": (0.0, 0.20), "COMP": (0.0, 0.20), "RENT": (0.0, 0.20), "TOW": (0.0, 0.20), "UMPD": (0.0, 0.20),
                 "GAP": (0.0, 0.10)}
EXPENSE = {"PD": (0.60, 220), "COLL": (0.80, 260), "COMP": (0.40, 120), "MED": (0.30, 150),
           "UMPD": (0.80, 260)}                                                              # (share with expense, median)

# Interim payments before the final one: (probability of a first, probability of a second)
INTERIM_P = {"PD": (0.30, 0.10), "COLL": (0.28, 0.07), "COMP": (0.15, 0.04), "BI": (0.12, 0.0), "UM": (0.12, 0.0),
             "UMPD": (0.28, 0.07)}
MED_BILLS_MEAN = 1.6                  # extra medical-payments bills beyond the first (Poisson, at most 6)
# A financed car's loan payoff at a total loss is what the loan still owes on the loss day: its balance amortized
# from the day the car was bought (truth.loan_balance; the loan itself is drawn in population.equip_cars). When the
# loan is worth more than the settlement (negative equity) the lender takes the whole settlement, and the car's gap
# cover, if it has it, pays the lender the rest (a GAP feature: truth.simulate). A leased car's settlement all goes
# to the lessor.
GAP_CLOSE_DAYS = 12                   # mean days a gap feature runs once the car is settled (ASSUMED)
REOPEN_P = {"PD": 0.03, "COLL": 0.04, "COMP": 0.02, "BI": 0.04, "UM": 0.04, "MED": 0.05, "UMPD": 0.04}
VOID_P = 0.012                        # an interim payment is voided and reissued
# A claim denied at the desk (an excluded driver at the wheel) is closed once the adjuster has confirmed the exclusion
# and told the parties: mean days from the feature's opening, and the most (ASSUMED)
DENIAL_CLOSE_DAYS, DENIAL_CLOSE_MAX_DAYS = 14, 35
TAX_AND_FEES = "Tax and Fees"         # the sales tax and title fees reimbursed on a total loss (config.TOTAL_LOSS_TAX)
# The insured's collision deductible, recovered by subrogation with the company's own loss and paid on to the insured
# in the share recovered (215 ILCS 5/143b; config.FAULT_SHARE's note). A loss payment on the collision feature the day
# the recovery is banked; the recovery is recorded gross, so the two net to nothing. The feature is not reopened for
# it and holds no reserve for it: the money is the other insurer's, passed on (_schedule, _reserve_history).
DEDUCTIBLE_REIMBURSEMENT = "Deductible Reimbursement"
TXN = ["Partial Payment", "Final Payment", TAX_AND_FEES, "Supplemental Payment", DEDUCTIBLE_REIMBURSEMENT, "Void", "Reissue",
       "DCC Expense", "A&O Expense", "Recovery"]

# Expense categories, as in statutory reporting: defence and cost containment (DCC: litigation, medical
# examinations and records, medical bill review) and adjusting and other (A&O: appraisals and
# independent adjusters). Litigated features carry an expense (DCC) reserve from the suit date.
DCC_COVERAGES = {"BI", "UM", "MED"}

# Reserve history (ASSUMED). An adjuster sets a formula reserve when a feature opens, then re-estimates the
# ultimate on a review cycle. The estimate's error (RESERVE_ERROR: log bias and noise, injury reserves
# starting low) is strongly correlated from one review to the next and shrinks as the claim matures,
# which produces case development in the incurred triangles. Payments erode the reserve; closing takes
# it to zero; a reopening sets it again for the expected supplement. Paid plus case reserve never exceeds
# what the coverage could pay (the feature's `cap`: its per-person or per-claim limit, or the car's value less
# the deductible): adjusters reserve within the policy limits, and expected legal costs are carried in the
# separate expense reserve. Where several claimants of one accident share a per-accident limit, the limit
# left after what has been paid is shared among their open reserves whenever they would add up to more,
# using only what is known that day (claims._share_accident_limit).
RESERVE_REVIEW_DAYS = {"BI": 90, "UM": 90, "MED": 60, "PD": 30, "COLL": 30, "COMP": 30, "RENT": 30, "TOW": 30, "UMPD": 30,
                       "GAP": 30}
RESERVE_PERSISTENCE = 0.75           # correlation of successive estimate errors
MIN_RESERVE = 250                    # an open feature carries at least this, unless less is left under its limit
RESERVE_ROUNDING = 50
# A car's exact value is known only once it is valued. Until then the most its own physical damage cover could pay is
# the company's estimate, the value on the car's exposure row less the deductible (truth.rated_cap), rounded down to
# RESERVE_ROUNDING; a repairable car is never valued, and keeps that estimate. A total loss is valued (an appraisal, or
# for a stolen car a market valuation at the desk) a few business days after its feature opens, and settled no sooner
# than the next business day, once the offer is made and accepted: from the valuation its reserve is the valued
# settlement (Development.add, _reserve_history)
VALUATION_BUSINESS_DAYS = (3, 10)    # ASSUMED: business days from a total loss's opening to its valuation (uniform)
# Rental reimbursement on a total loss ends once the car is settled: it pays for the days to the settlement and at most
# a few days more (to pick up the replacement), however long the insured keeps the rental car (Development.add)
TOTAL_LOSS_RENTAL_GRACE_DAYS = 5     # ASSUMED: the most days after a total loss's settlement a rental is paid for (0 to 5)
NEVER = 10 ** 9                      # a day that never comes (a car never valued)

# Claim detail (ASSUMED shapes). Bodily injury attorney involvement was 57% in 2022 and the litigation rate
# 10% to 18% (Insurance Research Council, 2026); about half of represented claimants hire an attorney
# within days of the accident and 80% within weeks (IRC survey, 2026). Suits are filed within the
# two-year statute of limitations (735 ILCS 5/13-202). Illinois bars recovery by a party more than 50%
# at fault (735 ILCS 5/2-1116), so an insured paying a liability claim is 51% to 100% at fault.
ATTORNEY_LAG_DAYS = ((0.5, 1, 8), (0.3, 8, 31), (0.2, 31, 181))   # (share, from, before) days after the accident
SUIT_LAG_DAYS = (60, 421)            # from the later of retaining an attorney and presenting the claim to filing suit
SUIT_LIMIT_DAYS = 729                # suits are filed inside the two-year statute
SUIT_TO_CLOSE = dict(min_days=30, mean_extra=90.0)   # a filed suit runs at least this long before the feature closes
POLICE_REPORT_P = {"AF_MV": 0.60, "AF_SV": 0.55, "NAF": 0.60, "PARKED": 0.35, "THEFT_TOTAL": 0.97,
                   "THEFT_PARTIAL": 0.85, "VANDALISM": 0.60, "FIRE": 0.70, "ANIMAL": 0.15, "GLASS": 0.02,
                   "WEATHER": 0.05, "FLOOD": 0.10, "OTHER_COMP": 0.20, "HAIL_CAT": 0.01, "WIND_CAT": 0.03, "FLOOD_CAT": 0.05,
                   "ROADSIDE": 0.0}
SIU_REFERRAL_P = 0.012               # base rate of referral to the special investigations unit
INJURY_TYPES = ["Soft Tissue", "Laceration", "Fracture", "Head or Spinal Injury", "Fatality"]
# "No such day" for a claim's optional dates (attorney, suit, reopening, fraud referral, chargeable). Not -1: claims
# open when the extract begins have real dates before its first day, which are negative day numbers.
NO_DAY = -10 ** 9


class Development:
    """Develops claims to ultimate as the simulation produces them. Timing and payments come from one
    random stream; reserve estimates and claim detail from another, so they never move the amounts paid.
    The one link back is a litigated feature's close, which waits for its suit (litigation_timeline).
    A total loss's valuation and settlement days and the end of its rental come from a third stream (`rng_value`),
    the day an injury claimant presents or is given up on from a fourth (`rng_presented`), and the day the at-fault
    driver's insurer tenders its limits on an underinsured motorist claim from a fifth (`rng_tender`): streams of their
    own, so their draws move nothing else (without them, fixed default streams)."""

    def __init__(self, cal, rng: np.random.Generator, rng_detail: np.random.Generator,
                 rng_value: np.random.Generator = None, rng_presented: np.random.Generator = None,
                 rng_tender: np.random.Generator = None) -> None:
        self.cal, self.R, self.R2 = cal, rng, rng_detail
        self.R3 = np.random.default_rng(3) if rng_value is None else rng_value
        self.R4 = np.random.default_rng(4) if rng_presented is None else rng_presented
        self.R5 = np.random.default_rng(5) if rng_tender is None else rng_tender
        self.occs, self.feats, self.pays, self.reserves = [], [], [], []
        self.n_feat = 0
        self.rentals = []           # paid rentals: batch, feature, policy, loss day, days kept (stop_rentals)

    def add(self, occ: pd.DataFrame, feat: pd.DataFrame) -> pd.DataFrame:
        """Develop a batch of new claims. Returns occ with report_day (first notice the company has of any
        feature) and chargeable_day (the day an at-fault claim's payments reach the surcharge threshold, or NO_DAY).
        occ.notice, when given, is the first notice (simulate draws it when the loss happens, since a car written
        off leaves the policy only once the company knows of it)."""
        R = self.R
        occ = occ.copy()
        notice = occ.notice.to_numpy().astype(np.int64) if "notice" in occ else first_notice(self.cal, occ, R)

        # the car's ownership at the loss (Owned, Financed or Leased) decides whether a lender is paid, and the loan's
        # balance that day how much
        keep = ["occ", "day", "peril", "cat", "at_fault"] + [c for c in ("ownership", "loan_balance", "replaced_day", "tax_rate", "told", "excl",
                                                                       "hold") if c in occ]
        f = feat.merge(occ[keep].assign(notice=notice), on="occ", how="left")
        n = len(f)
        f["fid"] = self.n_feat + np.arange(n)
        self.n_feat += n
        cvg = f.cvg.to_numpy()
        like = pd.Series(cvg).replace(HANDLED_AS).to_numpy()          # the coverage each feature is handled as
        # a crash with an excluded driver at the wheel is denied on the coverage question, at the desk: no appraisal,
        # no medical review, nothing spent on it (truth.simulate closes its features without payment)
        denied = f.excl.fillna(-1).to_numpy() >= 0 if "excl" in f else np.zeros(n, dtype=bool)
        f["paid"] = np.round(f.paid.to_numpy(), 2)
        paid = f.paid.to_numpy()
        injury = np.isin(cvg, ["BI", "UM"])
        cap = f.day.to_numpy() + np.array([OPEN_LAG_CAP.get(c, 3650) for c in cvg])
        # a coverage claimed after the first notice is set up by staff, on a business day (underinsured motorist cover
        # on its own lag: OPEN_LAG["UIM"])
        uim = (cvg == "UM") & (f.um_type.fillna("").to_numpy() == "Underinsured") if "um_type" in f else np.zeros(n, dtype=bool)
        later = _open_lag(np.where(uim, "UIM", cvg), R)
        if "told" in f:
            # the insured reported this loss themselves (a wrecked car taken off the policy, a death in the crash):
            # the adjuster sets up the first coverage that day, so the claim is on file from its first notice
            told = f.told.fillna(False).to_numpy().astype(bool)
            soonest = pd.Series(later).groupby(f.occ.to_numpy()).transform("min").to_numpy()
            later = np.where(told & (later == soonest), 0, later)
        opened = np.where(later > 0, self.cal.spread_business(f.notice.to_numpy() + later, R.random(n)), f.notice.to_numpy())
        f["open_day"] = np.minimum(opened, np.maximum(cap, f.notice.to_numpy()))
        # a total loss paid by the company is valued a few business days after its feature opens
        # (VALUATION_BUSINESS_DAYS); its gap cover is set up no sooner, once the car has been found a total loss
        tl = np.isin(like, ["COLL", "COMP"]) & f.total.to_numpy().astype(bool) & (paid > 0)
        V3 = self.R3
        lo_v, hi_v = VALUATION_BUSINESS_DAYS
        valued = self.cal._offset(f.open_day.to_numpy(), V3.integers(lo_v, hi_v + 1, n)) if n else np.zeros(0, dtype=np.int64)
        f["value_day"] = np.where(tl, valued, NEVER)
        car_valued = pd.Series(f.value_day.to_numpy()[tl], index=f.occ.to_numpy()[tl]).groupby(level=0).min()
        gap = np.flatnonzero(cvg == "GAP")
        if len(gap):
            after = f.occ.iloc[gap].map(car_valued).fillna(NO_DAY).to_numpy().astype(np.int64)
            open_day = f.open_day.to_numpy().copy()
            open_day[gap] = np.maximum(open_day[gap], after)
            f["open_day"] = open_day

        # litigation and loss adjustment expense
        lit = injury & (paid > 0) & (R.random(n) < 0.07 + 0.10 * (paid > 15_000) + 0.22 * (paid > 50_000))
        expense = np.zeros(n)
        z, u = R.standard_normal(n), R.random(n)
        expense = np.where(lit, (3_500 + 0.16 * paid) * np.exp(0.5 * z - 0.125), expense)
        expense = np.where(injury & ~lit & (u < 0.70), 500 * np.exp(0.8 * z), expense)
        for k, (share, median) in EXPENSE.items():
            expense = np.where((cvg == k) & (u < share), median * np.exp(0.5 * z), expense)
        # no outside appraisal for glass (the glass shop's invoice is the estimate) or for a stolen car paid as a
        # total loss (valued at the desk from market data: there is no car to inspect)
        peril, total = f.peril.to_numpy(), f.total.to_numpy().astype(bool)
        desk = np.isin(cvg, ["PD", "COLL", "COMP"]) & ((peril == "GLASS") | ((peril == "THEFT_TOTAL") & total))
        expense = np.where(desk | denied, 0.0, expense)
        f["litigated"], f["expense"] = lit, np.round(expense, 2)

        # time to close
        g = R.gamma(2.0, 0.5, n)                       # mean 1
        ln = R.standard_normal(n)
        peril = f.peril.to_numpy()
        total = f.total.to_numpy()
        mean = np.select([cvg == "RENT", cvg == "TOW", cvg == "GAP", cvg == "PD", (like == "COLL") & total, like == "COLL",
                          peril == "GLASS", peril == "THEFT_TOTAL", f.cat.to_numpy() >= 0, cvg == "COMP", cvg == "MED"],
                         [35, 8, GAP_CLOSE_DAYS, 32, 34, 24, 6, 18, 28, 16, 80], default=0.0)
        dur = mean * g + 30 * ((peril == "THEFT_TOTAL") & ~np.isin(cvg, ["TOW", "GAP"]))
        # nothing is paid on a loss while the policy stood cancelled for non-payment before its reinstatement (simulate:
        # `hold`), nor on a rental before the car is back (below)
        hold = f["hold"].fillna(NO_DAY).to_numpy().astype(np.int64) if "hold" in f else np.full(n, NO_DAY, dtype=np.int64)
        f["pay_from"] = np.maximum(np.full(n, -10 ** 9, dtype=np.int64), hold)
        inj_dur = 200 * np.exp(0.8 * ln) * np.clip(paid / 15_000, 0.2, 8) ** 0.15 + lit * 420 * np.exp(0.5 * R.standard_normal(n))
        dur = np.where(injury, np.where(paid > 0, inj_dur, 110 * np.exp(0.7 * ln)), dur)
        cwp = f.cwp.to_numpy().astype(bool)
        dur = np.where(~injury & cwp, 14 * g, dur)
        # a denied claim is closed once coverage has been checked, injury features too: the exclusion is on the policy,
        # so there is nothing to investigate or negotiate (DENIAL_CLOSE_DAYS)
        dur = np.where(denied, np.clip(DENIAL_CLOSE_DAYS * g, 2, DENIAL_CLOSE_MAX_DAYS), dur)
        u_close = R.random(n)

        def closing(d):
            """Files are closed on business days; a held claim only once it can be paid, after the reinstatement."""
            c = self.cal.spread_business(f.open_day.to_numpy() + np.maximum(d, 1).astype(int), u_close)
            return np.where(hold > NO_DAY, np.maximum(c, self.cal.next_business(hold + 1)), c)
        f["close_day"] = closing(dur)
        # A denied claim's features close within DENIAL_CLOSE_MAX_DAYS of opening, on a business day. Spreading a close
        # due on a weekend or holiday over the next business days can carry it a week past the limit (a Sunday opening,
        # 35 days, Juneteenth: 43 days), so one that would land past the limit closes on the last business day within
        # it. Nothing is paid on a denied claim, so a reinstatement does not hold its file open either
        f["close_day"] = np.where(denied, np.minimum(f.close_day.to_numpy(),
                                                     self.cal.prev_business(f.open_day.to_numpy() + DENIAL_CLOSE_MAX_DAYS)),
                                  f.close_day.to_numpy())
        # a total loss is settled no sooner than the business day after its valuation, the file staying open for it
        # (one that would have closed sooner is settled within days of the earliest day it can be). As any feature's,
        # the settlement is otherwise on the close or a few days before it (as _schedule draws it for the others)
        t = np.flatnonzero(tl)
        settle = np.full(n, NO_DAY, dtype=np.int64)
        u_t, lag_t, j_t, w_t = V3.random(len(t)), V3.exponential(6, len(t)), V3.integers(0, 6, len(t)), V3.random(len(t))
        if len(t):
            cd_t = f.close_day.to_numpy()[t]
            first = np.maximum(self.cal._offset(f.value_day.to_numpy()[t], 1),
                               self.cal.next_business(np.maximum(f.open_day.to_numpy()[t], f.pay_from.to_numpy()[t])))
            want = np.maximum(cd_t - np.where(u_t < 0.55, 0, 1 + np.floor(lag_t)).astype(np.int64), first + j_t)
            settle[t] = self.cal.business_between(want, first, np.where(want <= cd_t, cd_t, want + 7), w_t)
            close = f.close_day.to_numpy().copy()
            close[t] = np.maximum(cd_t, settle[t])
            f["close_day"] = close
        f["settle_day"] = settle
        # A rental is paid once the car is returned: the days it was kept after the loss, then the invoice (2 to about 10
        # days). On a total loss it is paid for the days until the car is settled and a few more
        # (TOTAL_LOSS_RENTAL_GRACE_DAYS), however long the car was kept: what it pays, and recovers, shrinks with it
        rent_days = np.nan_to_num(f["rent_days"].to_numpy(dtype=float)) if "rent_days" in f else np.zeros(n)
        car_settled = pd.Series(settle[t], index=f.occ.to_numpy()[t]).groupby(level=0).min()
        r = np.flatnonzero((cvg == "RENT") & (paid > 0) & f.occ.isin(car_settled.index).to_numpy())
        grace = V3.integers(0, TOTAL_LOSS_RENTAL_GRACE_DAYS + 1, len(r))
        if len(r):
            most = f["cap"].to_numpy(dtype=float)[r]
            until = f.occ.iloc[r].map(car_settled).to_numpy() - f.day.to_numpy()[r] + grace
            short = until < rent_days[r]
            if short.any():
                r, until, most = r[short], until[short], most[short]
                daily = pd.Series(most).map({m: d for d, m in C.RENTAL_OPTIONS}).fillna(np.inf).to_numpy()
                per_day = np.minimum(f.gross.to_numpy()[r] / rent_days[r], daily)
                now = np.round(np.minimum(until * per_day, most), 2)
                share = now / f.paid.to_numpy()[r]
                for col, new in (("gross", f.gross.to_numpy()[r] * until / rent_days[r]), ("paid", now),
                                 ("subro", np.round(f.subro.to_numpy()[r] * share, 2))):
                    vals = f[col].to_numpy(dtype=float).copy()
                    vals[r] = new
                    f[col] = vals
                rent_days = rent_days.copy()
                rent_days[r] = until
                f["rent_days"] = rent_days
        returned = f.day.to_numpy() + np.ceil(rent_days)
        f["pay_from"] = np.where(cvg == "RENT", np.maximum(returned + 1, hold), f.pay_from.to_numpy())
        rental = (cvg == "RENT") & ~cwp & ~denied
        f["close_day"] = np.where(rental, closing(np.maximum(dur, returned + 2 + np.floor(3 * g) - f.open_day.to_numpy())),
                                  f.close_day.to_numpy())
        # gap cover is settled once the car is: what the lender is left short is known when the settlement is paid, so
        # nothing is paid on it before the day after the car's own feature closes
        gap = np.flatnonzero(cvg == "GAP")
        if len(gap):
            car = f[np.isin(cvg, ["COLL", "COMP"]) & f.total.to_numpy().astype(bool)].groupby("occ").close_day.max()
            after = f.occ.iloc[gap].map(car).fillna(-10 ** 9).to_numpy().astype(np.int64) + 1
            pay_from, close = f["pay_from"].to_numpy().copy(), f["close_day"].to_numpy().copy()
            pay_from[gap] = after
            close[gap] = self.cal.next_business(np.maximum(close[gap], after + 2 + np.floor(3 * g[gap]).astype(np.int64)))
            f["pay_from"], f["close_day"] = pay_from, close

        f = _injury_detail(f, self.cal, self.R2)          # may move a litigated feature's close later
        f["denied"] = denied
        pays, f = _schedule(f, R, self.cal)
        occ["report_day"] = occ.occ.map(f.groupby("occ").open_day.min()).to_numpy()
        # a claim goes on the driver's record the day after the payment that makes it chargeable is booked
        posted = _chargeable(f, pays) + C.CHARGEABLE_POSTING_DAYS
        occ["chargeable_day"] = occ.occ.map(posted).fillna(NO_DAY).astype(np.int64).to_numpy()
        occ = _claim_detail(occ, f, self.R2, self.cal)
        rent = np.flatnonzero((cvg == "RENT") & (f.paid.to_numpy() > 0))
        if len(rent) and "pol" in occ:
            pol_of = pd.Series(occ.pol.to_numpy(), index=occ.occ.to_numpy())
            self.rentals.append(pd.DataFrame(dict(b=len(self.feats), fid=f.fid.to_numpy()[rent],
                                                  pol=pol_of.reindex(f.occ.to_numpy()[rent]).to_numpy(),
                                                  day=f.day.to_numpy()[rent], days=rent_days[rent])))
        # the day the at-fault driver's insurer tenders its limits on an underinsured motorist claim: drawn with the
        # payments, before the reserves, which know what that insurer paid only from then on
        f["tender_day"] = tender_days(f, pays, self.cal, self.R5)
        self.reserves.append(_reserve_history(f, pays, self.cal, self.R2, self.R4))
        self.occs.append(occ)
        self.feats.append(f.drop(columns=["notice", "at_fault", "settle_day"]
                                 + [c for c in ("loan_balance", "replaced_day", "tax_rate", "told", "excl", "hold", "denied") if c in f]))
        self.pays.append(pays)
        return occ

    def stop_rentals(self, pol: np.ndarray, death: np.ndarray) -> None:
        """A rental under way when the household's only driver dies (policy pol, on day death) is paid for the days
        until the death: the car goes back then. For a death drawn after the rental was developed (one early in the
        next term); simulate cuts a rental short of a death due in its own term before it is developed. The rental's
        payment and its share of the other insurer's repayment shrink with it; its reserve history, set before the
        death, stands (the settlement takes the reserve to nothing either way)."""
        if not self.rentals or len(pol) == 0:
            return
        r = pd.concat(self.rentals, ignore_index=True)
        end = pd.Series(np.asarray(death), index=np.asarray(pol)).groupby(level=0).min()
        left = r.pol.map(end).to_numpy(dtype=float) - r.day.to_numpy()
        hit = (left > 0) & (left < r.days.to_numpy())               # (NaN, no death, compares False)
        if not hit.any():
            return
        r = r[hit].assign(left=left[hit])
        for b, g in r.groupby("b"):
            share = pd.Series((g.left / g.days).to_numpy(), index=g.fid.to_numpy())
            kept = pd.Series(g.left.to_numpy(), index=g.fid.to_numpy())
            f = self.feats[b]
            m = f.fid.isin(share.index).to_numpy()
            s = f.fid[m].map(share).to_numpy()
            paid = np.round(f.paid.to_numpy()[m] * s, 2)
            subro = np.round(f.subro.to_numpy()[m] * s, 2)
            f = f.copy()
            f.loc[m, "gross"] = f.gross.to_numpy()[m] * s
            f.loc[m, "paid"], f.loc[m, "subro"] = paid, subro
            f.loc[m, "rent_days"] = f.fid[m].map(kept).to_numpy()
            self.feats[b] = f
            new_paid = pd.Series(paid, index=f.fid.to_numpy()[m])
            new_subro = pd.Series(subro, index=f.fid.to_numpy()[m])
            p = self.pays[b].copy()
            on = p.fid.isin(share.index).to_numpy()
            loss = on & (p.kind.to_numpy() == "Loss")                 # a rental is one payment, once the car is back
            p.loc[loss, "amount"] = p.fid[loss].map(new_paid).to_numpy()
            rec = on & (p.kind.to_numpy() == "Subrogation Recovery")
            p.loc[rec, "amount"] = -p.fid[rec].map(new_subro).to_numpy()
            self.pays[b] = p[~(on & (p.amount.to_numpy() == 0))].reset_index(drop=True)
        done = pd.MultiIndex.from_frame(r[["b", "fid"]])
        self.rentals = [x[~pd.MultiIndex.from_frame(x[["b", "fid"]]).isin(done)] if len(x) else x for x in self.rentals]

    def result(self):
        cat = lambda parts: pd.concat(parts, ignore_index=True)
        return cat(self.occs), cat(self.feats), cat(self.pays), cat(self.reserves)


def litigation_timeline(day, open_day, close_day, attorney_lag, suit_lag, run):
    """Order a litigated feature's events. The attorney is retained `attorney_lag` days after the accident;
    suit is filed `suit_lag` days after the later of that and the claim being presented, but inside the
    statute of limitations; and the feature closes no sooner than `run` days after the suit. A feature whose
    drawn close would come too soon stays open longer: the suit is never moved ahead of the attorney or the
    claim to make it fit. Returns (attorney day, suit day, close day)."""
    attorney = day + attorney_lag
    ready = np.maximum(attorney, open_day)
    suit = np.maximum(np.minimum(ready + suit_lag, day + SUIT_LIMIT_DAYS), ready)
    return attorney, suit, np.maximum(close_day, suit + run)


def _injury_detail(f: pd.DataFrame, cal, R: np.random.Generator) -> pd.DataFrame:
    """Injury type, attorney representation and suit date for injury and medical features. Litigated
    features get an ordered timeline, which can move their close later."""
    n = len(f)
    cvg, gross, day = f.cvg.to_numpy(), f.gross.to_numpy(), f.day.to_numpy()
    od, cd, lit = f.open_day.to_numpy(), f.close_day.to_numpy(), f.litigated.to_numpy()
    injury = np.isin(cvg, ["BI", "UM", "MED"])
    median = np.select([cvg == "BI", cvg == "UM"], [C.BI_SEV["median"], C.UM_SEV["median"]], default=C.MED_SEV["median"])
    sigma = np.select([cvg == "BI", cvg == "UM"], [C.BI_SEV["sigma"], C.UM_SEV["sigma"]], default=C.MED_SEV["sigma"])
    z = np.log(np.maximum(gross, 1) / (median * cal.sev_trend["BI"][np.clip(day, 0, cal.horizon)])) / sigma
    paid = f.paid.to_numpy()
    # the injury is coded from the harm (its damages, `gross`), whatever the feature pays: liability or coverage
    # denied, a claim withdrawn, a limit used up by other claimants close a fracture without payment as a fracture.
    # Only a claim presented with no injury damages to it (truth.simulate's `unpaid`: a precautionary claim, one never
    # pursued) is an alleged soft-tissue injury
    alleged = f.nominal.to_numpy().astype(bool) if "nominal" in f else gross <= 0
    z = np.where(alleged, -9, z)
    kind = np.searchsorted([0.25, 1.9, 2.75], z) + (z >= 1.9)       # 0 soft, 2 fracture, 3 head/spinal, 4 fatality
    kind = np.where((z >= 0.25) & (z < 1.9), np.where(R.random(n) < 0.4, 1, 2), kind)
    # the people in the insured car (its listed drivers claiming medical payments, and everyone claiming uninsured
    # motorist cover: the driver, household members riding along and the car's other occupants): their claim is a
    # fatality exactly when they died in the crash (truth.simulate, simulate._crash_deaths, which kill only listed
    # drivers), and otherwise at worst a head or spinal injury. Bodily injury claimants, people outside the car whom
    # the data does not follow, can be killed (their payments go to their estates: payments.details)
    own = (cvg == "UM") | (cvg == "MED")
    if "injured" in f:
        own |= f["injured"].fillna(-1).to_numpy().astype(np.int64) >= 0
    died = f["death"].to_numpy().astype(bool) if "death" in f else np.zeros(n, dtype=bool)
    kind = np.where(own, np.where(died, INJURY_TYPES.index("Fatality"), np.minimum(kind, INJURY_TYPES.index("Head or Spinal Injury"))), kind)
    # one person has one injury: a listed driver or passenger claiming both medical payments and uninsured motorist cover
    # is coded on both with the worse of the two (each feature's damages differ, the person's injury does not)
    person = f["injured"].fillna(-1).to_numpy().astype(np.int64) if "injured" in f else np.full(n, -1)
    same = injury & (person >= 0)
    if same.any():
        occ = f["occ"].to_numpy() if "occ" in f else np.zeros(n, dtype=np.int64)     # (no occurrences: one loss)
        kind[same] = pd.Series(kind[same]).groupby([occ[same], person[same]]).transform("max").to_numpy()
    f["injury_type"] = np.where(injury, np.array(INJURY_TYPES)[np.clip(kind, 0, 4)], "")
    p_att = np.where(cvg == "MED", 0.05, np.where(paid > 0, 0.30 + 0.25 * (z > 0) + 0.15 * (z > 1), 0.08))
    attorney = injury & (lit | (R.random(n) < p_att))
    u = R.random(n)
    (p1, a1, b1), (p2, a2, b2), (_, a3, b3) = ATTORNEY_LAG_DAYS
    lag = np.where(u < p1, R.integers(a1, b1, n), np.where(u < p1 + p2, R.integers(a2, b2, n), R.integers(a3, b3, n)))
    run = SUIT_TO_CLOSE["min_days"] + np.floor(R.exponential(SUIT_TO_CLOSE["mean_extra"], n)).astype(int)
    att_lit, suit, cd_lit = litigation_timeline(day, od, cd, lag, R.integers(*SUIT_LAG_DAYS, n), run)
    # courts sit on business days: the suit is filed on one, still inside the statute and after the attorney and
    # the claim; the feature then closes (on a business day) no sooner than `run` days after the suit
    ready = np.maximum(att_lit, od)
    suit = cal.business_between(suit, ready, day + SUIT_LIMIT_DAYS, R.random(n))
    cd_lit = cal.spread_business(np.maximum(cd, suit + run), R.random(n))
    cd = np.where(lit, cd_lit, cd)
    # without a suit the attorney is simply retained before the feature closes
    att = np.where(lit, att_lit, np.minimum(day + lag, np.maximum(cd - 1, day)))
    f["close_day"] = cd
    f["attorney"] = attorney
    f["attorney_day"] = np.where(attorney, att, NO_DAY)
    f["suit_day"] = np.where(lit, suit, NO_DAY)
    return f


def _claim_detail(occ: pd.DataFrame, f: pd.DataFrame, R: np.random.Generator, cal) -> pd.DataFrame:
    """Police report, the insured's share of fault, and referral to the special investigations unit."""
    n = len(occ)
    peril = occ.peril.to_numpy()
    # what is known at the scene and the first notice, not how the claim turns out: someone was hurt (an injury
    # or medical payments claim with damages, paid in the end or not). A crash that killed someone always has a
    # police report: the police investigate every fatal crash
    injured = occ.occ.isin(f.occ[np.isin(f.cvg.to_numpy(), ["BI", "UM", "MED"]) & (f.gross.to_numpy() > 0)]).to_numpy()
    fatal = occ.occ.isin(f.occ[f.injury_type.to_numpy() == "Fatality"]).to_numpy() if "injury_type" in f else np.zeros(n, dtype=bool)
    if "fatal_crash" in occ:                  # an insured killed with no claim of their own (no medical payments)
        fatal = fatal | occ.fatal_crash.fillna(False).to_numpy().astype(bool)
    occ["police_report"] = fatal | (R.random(n) < np.clip(occ.peril.map(POLICE_REPORT_P).fillna(0.1).to_numpy() + 0.30 * injured, 0, 0.98))
    # The share of fault is part of the crash: truth.simulate draws it (occ.fault), and what liability pays and
    # subrogation recovers follow from it. Claims handed in without one are given one here, as it was once drawn for
    # all (still drawn either way, so the draws after it do not move)
    fault = np.select([peril == "AF_MV", peril == "AF_SV", peril == "NAF"],
                      [np.where(R.random(n) < 0.7, 100, R.integers(51, 100, n)), np.full(n, 100),
                       np.where(R.random(n) < 0.8, 0, R.integers(5, 50, n))], default=-1)
    occ["fault_pct"] = occ["fault"].to_numpy().astype(np.int64) if "fault" in occ else fault
    # referral signals an adjuster sees early: a total theft, a late report, an injury claimed on a crash; a glass
    # chip or a storm loss is almost never referred
    routine = np.isin(peril, ["GLASS", "HAIL_CAT", "WIND_CAT", "FLOOD_CAT", "WEATHER"])
    # (a tow bill is never referred, nor a claim denied at the desk: an excluded driver at the wheel leaves nothing to
    # investigate)
    denied = (occ.excl.fillna(-1).to_numpy() >= 0) if "excl" in occ else np.zeros(n, dtype=bool)
    p_siu = (SIU_REFERRAL_P + 0.07 * (peril == "THEFT_TOTAL") + 0.06 * (occ.report_day.to_numpy() - occ.day.to_numpy() > 30)
             + 0.02 * injured) * np.where(routine, 0.1, 1.0) * (peril != "ROADSIDE") * ~denied
    # a referral is made while the claim is open: 5 to 45 days after the report, or before it first closes, on a
    # business day (on the close day itself only if the claim closes on the first business day after its report).
    # It first closes when every feature opened by then has closed (a later feature, even one opened after the
    # valuation date, reopens it)
    report = occ.report_day.to_numpy()
    g = f[["occ", "open_day", "close_day"]].sort_values(["occ", "open_day"], kind="stable")
    run = g.groupby("occ").close_day.cummax()
    nxt = g.groupby("occ").open_day.shift(-1).fillna(np.inf)
    closes = occ.occ.map(run[run.to_numpy() < nxt.to_numpy()].groupby(g.occ[run.to_numpy() < nxt.to_numpy()]).min()).to_numpy()
    hi = np.maximum(closes - 1, cal.next_business(report))
    when = cal.business_between(np.minimum(report + R.integers(5, 46, n), hi), report, hi, R.random(n))
    occ["siu_day"] = np.where(R.random(n) < p_siu, when, NO_DAY)
    return occ


def _presentation(f: pd.DataFrame, settled: np.ndarray, cal, R: np.random.Generator = None, first_paid: np.ndarray = None):
    """When each feature carries the nominal reserve: from `start` (that day included) to `end` (excluded); a review
    moves the reserve on whichever of the two falls while the file is open. A claim against an insured not at fault
    is nominal throughout (one denied at the desk is on the formula reserve: _reserve_history); so is a precautionary
    injury feature on an at-fault crash
    (`nominal`: never pursued), except the PRECAUTION_FORMULA_P of them opened on the formula reserve and cut to the
    nominal one at a review PRESENTATION_DAYS after opening, the claimant not having come forward (if the file is still
    open then). A pursued injury feature on an at-fault crash set up at the claim's first notice opens,
    UNPRESENTED_NOMINAL_P of the time, on the nominal reserve, the claimant not yet having presented, and is raised to
    the formula reserve at a review PRESENTED_DAYS after opening, or before its settlement if that comes first (one
    closed without payment first is closed on the nominal reserve).

    What shows the claim is pursued comes first if it comes sooner: on an at-fault crash's injury feature, an attorney's
    letter of representation or a suit is followed within PRESENTATION_REVIEW_BUSINESS_DAYS by the review that raises
    the reserve, and a payment (`first_paid`: each feature's first loss payment) by one on or before its day. So a
    pursued feature represented, sued or paid from its first notice opens on the formula reserve; a precautionary one
    whose claimant has an attorney is not cut while represented (one already cut is raised again), and one nominal from
    its opening is raised. Reviews fall on business days. Without R (or the claim's fault), every precautionary feature
    is nominal throughout and no other.
    Returns (start, end, change, cut, raised): `change` the review drawn for a cut or a raise, `cut` and `raised` the
    features cut or raised in the end."""
    n = len(f)
    nominal = f.nominal.to_numpy().astype(bool)
    start, end = np.where(nominal, NO_DAY, NEVER).astype(np.int64), np.full(n, NEVER, dtype=np.int64)
    change, none = np.full(n, NEVER, dtype=np.int64), np.zeros(n, dtype=bool)
    if R is None or n == 0 or "at_fault" not in f:
        return start, end, change, none, none
    od = f.open_day.to_numpy()
    denied = f["denied"].to_numpy().astype(bool) if "denied" in f else none
    at_fault = (f.cvg.to_numpy() == "BI") & f.at_fault.fillna(False).to_numpy().astype(bool) & ~denied
    first_notice = (od == f.notice.to_numpy()) if "notice" in f else np.ones(n, dtype=bool)
    u, w, v = R.random(n), R.random(n), R.random(n)
    least = np.where(nominal, PRESENTATION_DAYS[0], PRESENTED_DAYS[0])
    lag = least + np.floor(v * (np.where(nominal, PRESENTATION_DAYS[1], PRESENTED_DAYS[1]) - least + 1)).astype(np.int64)
    # (a claimant who will be paid presents before the settlement)
    hi = np.where(f.paid.to_numpy() > 0, settled - 1, NEVER)
    change = cal.business_between(np.minimum(od + lag, hi), od + 1, hi, w)
    cut = at_fault & nominal & (u < PRECAUTION_FORMULA_P)
    raised = at_fault & ~nominal & first_notice & (u < UNPRESENTED_NOMINAL_P)

    # the day the file shows the claim is pursued: the attorney's letter, the suit, or the first payment; the review
    # follows the letter or the suit within a few business days, and comes on or before the payment
    day_of = lambda c: (np.where(f[c].to_numpy() > NO_DAY, f[c].to_numpy(), NEVER).astype(np.int64) if c in f
                        else np.full(n, NEVER, dtype=np.int64))
    letter = np.minimum(day_of("attorney_day"), day_of("suit_day"))
    paid_on = np.full(n, NEVER, dtype=np.int64) if first_paid is None else np.asarray(first_paid, dtype=np.int64)
    k = R.integers(0, PRESENTATION_REVIEW_BUSINESS_DAYS + 1, n)
    review = np.where(letter < NEVER, cal._offset(np.minimum(letter, 10 ** 8), k), NEVER)
    shown = np.minimum(letter, paid_on)                       # the claim shown to be pursued
    review = np.minimum(np.where(letter < NEVER, review, NEVER), paid_on)
    pursued = at_fault & (shown < settled)
    # a pursued feature shown from its opening (or before) opens on the formula reserve; otherwise it is raised by the
    # review that follows, if that is sooner than the one drawn
    raised = raised & ~(pursued & (shown <= od))
    up = np.where(raised & pursued, np.minimum(change, review), change)
    start = np.where(cut, change, np.where(raised, NO_DAY, start))
    end = np.where(raised, up, end)
    # a precautionary feature (on an at-fault crash) whose claimant has an attorney: represented by the cut, it is not cut
    # (and one opened on the nominal reserve opens on the formula one if represented from the start); represented after
    # it, it is raised again at the review that follows the letter
    prec = at_fault & nominal & pursued
    kept = prec & ((cut & (shown <= change)) | (~cut & (shown <= od)))
    start = np.where(kept, NEVER, start)
    end = np.where(prec & ~kept, review, end)
    cut = cut & ~kept
    raised = raised | (prec & ~kept)
    return start, end, change, cut, raised


def _reserve_history(f: pd.DataFrame, pays: pd.DataFrame, cal, R: np.random.Generator,
                     R_presented: np.random.Generator = None) -> pd.DataFrame:
    """Every change to each feature's loss reserve (and, for litigated features, expense reserve), with the
    reserve outstanding after it. Returns columns fid, day, rtype, txn, delta, outstanding. `R_presented` draws when
    an injury claimant presents or is given up on (_presentation)."""
    n = len(f)
    # (the insured's deductible passed on out of a subrogation recovery is never reserved: it is paid the day the
    # other insurer's money comes in, and is not the company's loss. The reserves are for the rest)
    passed_on = f["ded_back"].fillna(0.0).to_numpy() if "ded_back" in f else np.zeros(n)
    cvg, U = f.cvg.to_numpy(), f.paid.to_numpy() - passed_on
    od, cd = f.open_day.to_numpy(), f.close_day.to_numpy()
    at = np.clip(f.day.to_numpy(), 0, cal.horizon)
    trend = np.ones(n)
    for c, k in RESERVE_TREND.items():
        trend = np.where(cvg == c, cal.sev_trend[k][at], trend)
    formula = np.where(f.peril.to_numpy() == "GLASS", GLASS_FORMULA_RESERVE, pd.Series(cvg).map(FORMULA_RESERVE).to_numpy()) * trend
    nominal_amt = pd.Series(cvg).map(NOMINAL_RESERVE).fillna(0).to_numpy() * trend
    mu = pd.Series(cvg).map(lambda k: RESERVE_ERROR[k][0]).to_numpy()
    sg = pd.Series(cvg).map(lambda k: RESERVE_ERROR[k][1]).to_numpy()
    fid = f.fid.to_numpy()
    cap = (f["cap"].fillna(np.inf).to_numpy() - passed_on) if "cap" in f else np.full(n, np.inf)
    # before the first close the adjuster is estimating the settlement, not a supplement a later reopening will
    # bring, nor the tax and fees on a replacement nobody has yet shown to have been bought; and the final payment
    # settles the feature, taking its reserve to nothing however long the file takes to close
    tax_fees = f.tax_fees.to_numpy() if "tax_fees" in f else np.zeros(n)
    # what the coverage could pay as known before the insured shows a replacement: the car's value less the
    # deductible, without the tax and fees (which only proof of the purchase adds: from tax_shown_day)
    shown = f.tax_shown_day.to_numpy() if "tax_shown_day" in f else np.full(n, NO_DAY)
    cap_early = cap - np.where(shown > NO_DAY, tax_fees, 0.0)
    # and before the car is valued (a total loss, on its valuation day; a repairable car never): the company's own
    # estimate, the value on its exposure row less the deductible, rounded down to the reserve's rounding (truth.rated_cap)
    # (a cover whose limit does not hang on the car's value knows it from the start)
    rated = f["rated"].to_numpy(dtype=float) if "rated" in f else np.full(n, np.nan)
    cap_rated = np.floor(np.nan_to_num(rated) / RESERVE_ROUNDING) * RESERVE_ROUNDING
    value_day = f["value_day"].to_numpy() if "value_day" in f else np.full(n, NEVER)
    exact_from = np.where(np.isnan(rated), NO_DAY, value_day)
    # an underinsured motorist claim is excess over what the at-fault driver's insurer pays, which the company learns
    # when that insurer tenders its limits (tender_days): until then it reserves within its own limits (cap_gross, and
    # room_gross for the accident), from then on within those less what that insurer paid (cap, room), with a review
    # that day. What that insurer will pay never shapes a reserve before it is known
    tender = f["tender_day"].to_numpy().astype(np.int64) if "tender_day" in f else np.full(n, NO_DAY, dtype=np.int64)
    gross = f["cap_gross"].to_numpy(dtype=float) if "cap_gross" in f else np.full(n, np.nan)
    cap_pre = np.where(np.isnan(gross), cap, gross - passed_on)
    cap_on = lambda rows, day: np.where(day < tender[rows], cap_pre[rows],
                                        np.where(day >= shown[rows], cap[rows],
                                                 np.where(day >= exact_from[rows], cap_early[rows], cap_rated[rows])))
    main = U - (f.supp.to_numpy() if "supp" in f else 0.0) - tax_fees
    loss = pays[(pays.kind == "Loss") & (pays.txn != DEDUCTIBLE_REIMBURSEMENT)]
    last_leg = loss[loss.txn.to_numpy() == "Final Payment"]
    final = last_leg.groupby("fid").day.max()
    fin_day = pd.Series(fid).map(final).to_numpy(dtype=float)
    settled = np.where(np.isnan(fin_day), cd, np.minimum(cd, np.nan_to_num(fin_day))).astype(np.int64)

    # reviews: at opening, then on the coverage's review cycle until the settlement (or the first close)
    life = np.maximum(settled - od, 1)
    interval = pd.Series(cvg).map(RESERVE_REVIEW_DAYS).to_numpy()
    m = np.clip(1 + (life - 1) // interval, 1, 24).astype(int)
    i = np.repeat(np.arange(n), m)
    k = np.arange(len(i)) - np.repeat(np.cumsum(m) - m, m)
    day = np.where(k == 0, od[i], np.minimum(od[i] + np.floor(k * interval[i] * R.uniform(0.8, 1.2, len(i))).astype(int),
                                              settled[i] - 1))
    day = np.where(k == 0, day, cal.business_between(day, od[i], settled[i] - 1, R.random(len(i))))      # reviews are done on business days
    eta = R.standard_normal(len(i))
    z = eta.copy()
    rho = RESERVE_PERSISTENCE
    for kk in range(1, int(m.max())):                  # errors persist from one review to the next
        sel = np.flatnonzero(k == kk)
        z[sel] = rho * z[sel - 1] + np.sqrt(1 - rho ** 2) * eta[sel]
    phi = (day - od[i]) / life[i]
    est = np.where(U[i] > 0, main[i] * np.exp((mu[i] + sg[i] * z) * (1 - phi) ** 0.7), formula[i] * np.exp(0.3 * z))
    est = np.where((k == 0) & (U[i] > 0), formula[i] * np.exp(0.3 * z), est)      # formula reserve at first notice
    # the nominal reserve while an injury claimant has not presented, or once given up on (_presentation); a letter of
    # representation, a suit or a payment shows the claim is pursued
    first_paid = pd.Series(fid).map(loss[loss.amount.to_numpy() > 0].groupby("fid").day.min()).fillna(NEVER).to_numpy().astype(np.int64)
    nom_start, nom_end, change, cut, raised = _presentation(f, settled, cal, R_presented, first_paid)
    est = np.where((day >= nom_start[i]) & (day < nom_end[i]), nominal_amt[i] * np.exp(0.3 * z), est)
    # a total loss, once valued, is reserved at the settlement the valuation supports
    est = np.where(day >= value_day[i], main[i], est)
    # a claim denied at the desk (an excluded driver at the wheel) is reserved as any claim of its coverage is at first
    # notice, on the formula reserve: who was at the wheel, and that the policy excludes them, is confirmed after the
    # claim is set up, and the denial closes it without payment (DENIAL_CLOSE_DAYS). (A reserve of its own would tell a
    # denial on the day the claim opens: a collision claim has no nominal reserve, so it sat on the $250 floor)
    denied = f["denied"].to_numpy().astype(bool) if "denied" in f else np.zeros(n, dtype=bool)
    est = np.where(denied[i], formula[i] * np.exp(0.3 * z), est)
    est = np.minimum(est, cap_on(i, day))
    parts = [pd.DataFrame(dict(fid=fid[i], day=day, order=0, est=est, pay=0.0,
                               txn=np.where(k == 0, "Initial Reserve", "Reserve Review")))]
    # the review the day a total loss is valued (VALUATION_BUSINESS_DAYS), and the day an injury claimant is given up on
    # (cut to the nominal reserve) or presents (raised to the formula reserve), while the file is open
    tv = np.flatnonzero((value_day < settled) & (value_day > od))
    parts.append(pd.DataFrame(dict(fid=fid[tv], day=value_day[tv], order=0, est=np.minimum(main[tv], cap_on(tv, value_day[tv])),
                                   pay=0.0, txn="Reserve Review")))
    # the review the day the at-fault driver's insurer tenders on an underinsured motorist claim: the estimate stands,
    # within the limits now net of what that insurer paid (and the accident's room shared again: _share_accident_limit)
    tt = np.flatnonzero((tender > od) & (tender < settled))
    parts.append(pd.DataFrame(dict(fid=fid[tt], day=tender[tt], order=0, est=np.nan, pay=0.0, txn="Reserve Review")))
    # (a feature can be cut and raised again: given up on, then represented)
    pc = np.flatnonzero(cut & (nom_start > od) & (nom_start < settled))
    pr = np.flatnonzero(raised & (nom_end > od) & (nom_end < settled))
    if len(pc) + len(pr):
        zc = R_presented.standard_normal(len(pc) + len(pr))
        on, rows = np.r_[nom_start[pc], nom_end[pr]], np.r_[pc, pr]
        parts.append(pd.DataFrame(dict(fid=fid[rows], day=on, order=0, pay=0.0, txn="Reserve Review",
                                       est=np.minimum(np.r_[nominal_amt[pc], formula[pr]] * np.exp(0.3 * zc), cap_on(rows, on)))))
    ro = np.flatnonzero(f.reopen_day.to_numpy() > NO_DAY)
    supp = f.supp.to_numpy()[ro]
    parts.append(pd.DataFrame(dict(fid=fid[ro], day=f.reopen_day.to_numpy()[ro], order=0,
                                   est=np.minimum(U[ro] - supp + supp * np.exp(0.3 * R.standard_normal(len(ro))),
                                                  cap_on(ro, f.reopen_day.to_numpy()[ro])),
                                   pay=0.0, txn="Reopen")))
    closes = np.r_[cd, f.final_close_day.to_numpy()[ro]]
    parts.append(pd.DataFrame(dict(fid=np.r_[fid, fid[ro]], day=closes, order=2, est=np.nan, pay=0.0, txn="Close")))
    # tax and fees on a total loss: reserved the day the insured shows the purchase of a replacement (claims._schedule:
    # tax_shown_day), for the whole settlement and the tax and fees. A file closed by then is reopened for it (the
    # reopening above, its supplement nil); one still open has its reserve set again by a review
    review = np.flatnonzero((shown > NO_DAY) & (f.reopen_day.to_numpy() <= NO_DAY))
    parts.append(pd.DataFrame(dict(fid=fid[review], day=shown[review], order=0, est=np.minimum(U[review], cap[review]),
                                   pay=0.0, txn="Reserve Review")))
    # (order 2: a final payment ends the reserve, and so does the supplemental payment that settles a reopening, or the
    # reimbursement of tax and fees)
    settles = np.isin(loss.txn.to_numpy(), ["Final Payment", TAX_AND_FEES, "Supplemental Payment"])
    parts.append(pd.DataFrame(dict(fid=loss.fid, day=loss.day, order=np.where(settles, 2, 1), est=np.nan,
                                   pay=loss.amount, txn="Payment")))
    room = f["room"].fillna(np.inf).to_numpy() if "room" in f else np.full(n, np.inf)
    room_gross = f["room_gross"].to_numpy(dtype=float) if "room_gross" in f else np.full(n, np.nan)
    shared = pd.DataFrame(dict(occ=f.occ.to_numpy(), cvg=cvg, room=room, room_before=np.where(np.isnan(room_gross), room, room_gross),
                               net_from=tender), index=fid)
    out = [_outstanding(pd.concat(parts, ignore_index=True), "Loss", MIN_RESERVE, pd.Series(cap, index=fid),
                        lambda ev, bal, paid: _share_accident_limit(ev, bal, paid, shared, cal),
                        early=[(pd.Series(cap_early, index=fid), pd.Series(shown, index=fid)),
                               (pd.Series(cap_rated, index=fid), pd.Series(exact_from, index=fid)),
                               (pd.Series(cap_pre, index=fid), pd.Series(tender, index=fid))])]

    # expense reserve on litigated features: set when the suit is filed, eroded by legal bills, closed with the
    # feature's first close (the legal bills are all paid by then; a reopening pays no further expense)
    li = np.flatnonzero(f.suit_day.to_numpy() > NO_DAY)
    if len(li):
        ep = pays[(pays.kind == "Expense") & pays.fid.isin(fid[li])]
        e_est = f.expense.to_numpy()[li] * np.exp(0.3 * R.standard_normal(len(li)))
        ev = pd.concat([pd.DataFrame(dict(fid=fid[li], day=f.suit_day.to_numpy()[li], order=0, est=e_est, pay=0.0, txn="Initial Reserve")),
                        pd.DataFrame(dict(fid=ep.fid, day=ep.day, order=1, est=np.nan, pay=ep.amount, txn="Payment")),
                        pd.DataFrame(dict(fid=fid[li], day=cd[li], order=2, est=np.nan, pay=0.0, txn="Close"))],
                       ignore_index=True)
        out.append(_outstanding(ev, "Expense", 0))
    return pd.concat(out, ignore_index=True)


def _outstanding(ev: pd.DataFrame, rtype: str, floor: float, cap: pd.Series = None, share=None,
                 early=None) -> pd.DataFrame:
    """Turn dated reserve events (estimates, payments, closes) into reserve changes and balances. With `cap` (by
    feature), a balance never exceeds the cap less what has been paid, even after rounding or the floor; `early`,
    (cap, from day) by feature, is the cap that holds instead on events before that day (a total loss's, before the
    insured shows a replacement: no tax and fees yet), or a list of such pairs, each overriding the ones before it on
    the events before its day (so the latest day first; last of all, before a car is valued, the company's own
    estimate of its value). `share`, given the events and each one's balance and paid to date, returns the events
    again with any limit shared between features applied (and changes it makes to other features added)."""
    ev = ev.sort_values(["fid", "day", "order"], kind="stable").reset_index(drop=True)
    g = ev.groupby("fid")
    paid = g.pay.cumsum().to_numpy()
    est = g.est.ffill().to_numpy()
    is_open = pd.Series(np.where(ev.order == 0, 1.0, np.where(ev.order == 2, 0.0, np.nan))).groupby(ev.fid.to_numpy()).ffill().fillna(0)
    started = ~np.isnan(est)
    bal = np.where((is_open.to_numpy() > 0) & started,
                   np.maximum(np.round((np.nan_to_num(est) - paid) / RESERVE_ROUNDING) * RESERVE_ROUNDING, floor), 0.0)
    if cap is not None:
        limit = cap.reindex(ev.fid).to_numpy()
        for cap_before, day in ([early] if isinstance(early, tuple) else early or []):
            before = ev.day.to_numpy() < day.reindex(ev.fid).to_numpy()
            limit = np.where(before, cap_before.reindex(ev.fid).to_numpy(), limit)
        left = np.floor(np.maximum(limit - paid, 0.0) * 100) / 100
        bal = np.minimum(bal, left)
    if share is not None:
        ev, bal = share(ev, bal, paid)
    prev = pd.Series(bal).groupby(ev.fid.to_numpy()).shift().fillna(0).to_numpy()
    ev = ev.assign(rtype=rtype, delta=bal - prev, outstanding=bal)
    return ev.loc[ev.delta != 0, ["fid", "day", "rtype", "txn", "delta", "outstanding"]]


def _share_accident_limit(ev: pd.DataFrame, bal: np.ndarray, paid: np.ndarray, feat: pd.DataFrame, cal):
    """Keep the case reserves of an accident's claimants within its per-accident limit, using only what is known
    on each day. `ev` holds each feature's loss reserve events in order, `bal` the reserve each sets within the
    feature's own limit and `paid` its payments to date; `feat` (by feature id) gives each feature's accident,
    coverage and the room the coverage's per-accident limit allows (`room`; optionally `room_before` it, on days before
    `net_from`: an underinsured motorist claim's whole limit until the at-fault driver's insurer has tendered). A reserve set during the day takes no more
    than the room the accident's payments and other reserves leave. At the end of each business day on which
    something happened, the adjuster rebalances: if the accident's paid to date plus the reserves wanted would
    exceed the room, the room left after payments is shared among the open reserves in proportion to the
    estimates, in whole dollars; if not, each gets its full estimate back. A change this makes to another
    claimant's reserve is a reserve review that day. Returns the events, with those added, and their balances."""
    f = feat.reindex(ev.fid.to_numpy())
    key = f.groupby(["occ", "cvg"], sort=False).ngroup().to_numpy()          # the accident and coverage
    room = f.room.to_numpy()
    room_before = f.room_before.to_numpy() if "room_before" in f else room
    net_from = f.net_from.to_numpy() if "net_from" in f else np.full(len(f), NO_DAY)
    many = (pd.Series(ev.fid.to_numpy()).groupby(key).transform("nunique").to_numpy() > 1) & np.isfinite(room)
    if not many.any():
        return ev, bal
    rows = np.flatnonzero(many)
    sub = pd.DataFrame(dict(row=rows, g=key[rows], fid=ev.fid.to_numpy()[rows], day=ev.day.to_numpy()[rows],
                            order=ev.order.to_numpy()[rows])).sort_values(["g", "day", "order", "fid"], kind="stable")
    sub["pt"] = np.arange(len(sub))                   # position in the accident's sequence of events
    sub["end"] = cal.is_business(sub.day.to_numpy()) & ((sub.g != sub.g.shift(-1)) | (sub.day != sub.day.shift(-1))).to_numpy()
    new_bal = bal.copy()
    added = []                                          # (fid, day, order, pt, balance) of changes made to other claimants
    for _, grp in sub.groupby("g", sort=False):
        r0 = grp.row.iloc[0]
        lim_after, lim_before, switch = float(room[r0]), float(room_before[r0]), int(net_from[r0])
        want, got, spent = {}, {}, {}                   # each feature's own estimate, its reserve after sharing, paid
        for r, fid, day, order, pt, end in zip(grp.row.to_numpy(), grp.fid.to_numpy(), grp.day.to_numpy(),
                                               grp.order.to_numpy(), grp.pt.to_numpy(), grp.end.to_numpy()):
            lim = lim_before if day < switch else lim_after
            want[fid], spent[fid] = float(bal[r]), float(paid[r])
            free = max(lim - sum(spent.values()), 0.0)
            if end:
                total = sum(want.values())
                target = dict(want) if total <= free else {k: float(np.floor(w * free / total + 1e-7)) for k, w in want.items()}
                added += [(k, day, order, pt, t) for k, t in target.items() if k != fid and t != got.get(k, 0.0)]
                got = target
            else:
                got[fid] = min(want[fid], max(float(np.floor(free - sum(v for k, v in got.items() if k != fid) + 1e-7)), 0.0))
            new_bal[r] = got[fid]
    if not added:
        return ev, new_bal
    pt = np.zeros(len(ev), dtype=np.int64)
    pt[sub.row.to_numpy()] = sub.pt.to_numpy()
    extra = pd.DataFrame(added, columns=["fid", "day", "order", "pt", "bal"]).assign(txn="Reserve Review", est=np.nan, pay=0.0)
    both = pd.concat([ev.assign(bal=new_bal, pt=pt), extra], ignore_index=True)
    both = both.sort_values(["fid", "day", "order", "pt"], kind="stable").reset_index(drop=True)
    return both.drop(columns=["bal", "pt"]), both.bal.to_numpy()


def first_notice(cal, occ: pd.DataFrame, R: np.random.Generator) -> np.ndarray:
    """The day the company first hears of each loss: a few days after it by cause, a few much later. First notice
    comes in every day (app, website, call centre), but much of a weekend's or a holiday's is held over to the next
    business day. A physical damage coverage is opened on this day (OPEN_LAG), so it is the claim's report day when
    the claim has one."""
    lag = np.floor(R.exponential(occ.peril.map(REPORT_LAG_MEAN).to_numpy()))
    lag += (R.random(len(occ)) < 0.03) * np.floor(R.exponential(45, len(occ)))
    return cal.intake_day(occ.day.to_numpy() + lag.astype(int), R.random(len(occ)))


def _open_lag(cvg: np.ndarray, R: np.random.Generator) -> np.ndarray:
    """Extra days from the claim's first notice until each coverage is opened (`cvg`: each feature's key in OPEN_LAG,
    its coverage or "UIM" for underinsured motorist)."""
    n = len(cvg)
    spec = np.array([OPEN_LAG.get(c, (1.0, 1.0, 0.0, 1.0)) for c in cvg]).reshape(n, 4)
    u = R.random(n)
    mid = np.floor(R.exponential(spec[:, 1]))
    tail = np.floor(spec[:, 3] * np.exp(OPEN_LAG_SIGMA * R.standard_normal(n)))
    return np.where(u < spec[:, 0], 0, np.where(u < 1 - spec[:, 2], mid, tail)).astype(int)


def _chargeable(f: pd.DataFrame, pays: pd.DataFrame) -> pd.Series:
    """Day each at-fault occurrence's cumulative PD, BI and collision loss payments reach the threshold."""
    m = f.at_fault.to_numpy().astype(bool) & np.isin(f.cvg.to_numpy(), ["PD", "BI", "COLL"])
    return chargeable_days(pays[pays.kind == "Loss"], f.loc[m, ["fid", "occ"]])


def chargeable_days(loss_pays: pd.DataFrame, fid_occ: pd.DataFrame, threshold: float = C.CHARGEABLE_THRESHOLD) -> pd.Series:
    """For each occurrence, the first day its loss payments (on the features in fid_occ) add up to the
    threshold. Only payments up to that day matter, so a later settlement cannot change it."""
    p = loss_pays.merge(fid_occ, on="fid").sort_values(["occ", "day", "seq"], kind="stable")
    cum = p.groupby("occ").amount.cumsum()
    return p[cum.to_numpy() >= threshold - 0.005].groupby("occ").day.min()


def _legs(f_idx, day, cents, txn, role="", ref=-1) -> pd.DataFrame:
    """Payment legs of features f_idx. role marks who a leg is for when that differs from the feature's usual
    payee (a lienholder); ref numbers an interim payment within its batch so a void and its reissue can point
    back to the payment they replace."""
    return pd.DataFrame(dict(i=f_idx, day=np.asarray(day).astype(int), cents=np.asarray(cents).astype(np.int64), txn=txn,
                             role=role, ref=ref))


def in_order(pays: pd.DataFrame) -> pd.DataFrame:
    """Payment legs (fid, day, kind, txn, cents) in the order they happen, feature by feature and day by day: on a
    day, a void after the payment it cancels and the reissue after the void, whatever their amounts; a settlement in
    the order it is paid out (interim payments, then the lender's payoff, then the payment that completes it, then
    tax and fees and a supplement), and payments of one kind by amount; last of all on its day, the insured's
    deductible paid out of the subrogation recovery banked that day (after the recovery). The order numbers the
    payments (develop), so replaying a feature by payment number never shows a partial payment after its final one."""
    txn = pays.txn.to_numpy()
    step = np.select([txn == "Void", txn == "Reissue"], [1, 2], 0)
    role = pays.role.to_numpy() if "role" in pays else np.full(len(pays), "", dtype=object)
    rank = np.select([txn == "Final Payment", txn == TAX_AND_FEES, txn == "Supplemental Payment", role == "lien"], [2, 3, 4, 1], 0)
    after = (txn == DEDUCTIBLE_REIMBURSEMENT).astype(int)
    return (pays.assign(step=step, rank=rank, after=after)
            .sort_values(["fid", "day", "after", "kind", "step", "rank", "cents"], kind="stable")
            .drop(columns=["rank", "after"]).reset_index(drop=True))


def payment_kind_order(kind, txn) -> np.ndarray:
    """The place of each payment among a feature's payments of one day, by kind: loss payments, expenses, salvage,
    subrogation, and then the insured's deductible paid out of that day's subrogation recovery (a loss payment
    that follows the money it passes on)."""
    order = pd.Series(np.asarray(kind, dtype=object)).map({"Loss": 0, "Expense": 1, "Salvage Recovery": 2, "Subrogation Recovery": 3})
    return np.where(np.asarray(txn, dtype=object) == DEDUCTIBLE_REIMBURSEMENT, 4, order.to_numpy())


def _schedule(f: pd.DataFrame, R: np.random.Generator, cal):
    """Every loss payment, expense payment and recovery of each feature, through to its final close.
    Adds reopen_day and final_close_day to f. Returns (payments, f). Payments are issued, files reopened and
    closed, and recoveries banked on business days (cal.business_between keeps each inside its feature's dates)."""
    n = len(f)
    cvg, peril = f.cvg.to_numpy(), f.peril.to_numpy()
    like = pd.Series(cvg).replace(HANDLED_AS).to_numpy()              # the coverage each feature is handled as
    total = f.total.to_numpy().astype(bool)
    od, cd = f.open_day.to_numpy(), f.close_day.to_numpy()
    dur = cd - od
    P = np.round(f.paid.to_numpy() * 100).astype(np.int64)          # ultimate paid, in cents
    has = P > 0
    injury = np.isin(cvg, ["BI", "UM"])

    # ---- reopening: a closed feature reopens for a supplement carved out of the ultimate. Its days are worked out
    # below, once the first close is known (a total loss waiting to reimburse tax and fees closes later)
    reopen = has & (R.random(n) < pd.Series(cvg).map(REOPEN_P).to_numpy())
    gap_reopen, u_reopen = np.floor(R.exponential(75, n)).astype(int), R.random(n)
    gap_supp, u_supp = np.floor(R.exponential(20, n)).astype(int), R.random(n)
    close_same_day, gap_close, u_close = R.random(n) < 0.5, np.floor(R.exponential(7, n)), R.random(n)
    least = int(round(C.MIN_CLAIM_PAYMENT * 100))                    # no payment is smaller (config.MIN_CLAIM_PAYMENT)
    supp = np.where(reopen, np.maximum(np.round(P * R.uniform(0.05, 0.25, n)), least), 0).astype(np.int64)
    supp = np.where(injury, np.maximum(supp // 10_000, 1) * 10_000, supp)       # injury supplements are round amounts
    reopen &= supp <= P - least
    supp = np.where(reopen, supp, 0)
    main = P - supp                                                  # paid before the first close

    # ---- the main settlement: day and shape
    lag_long = np.where(injury, 12, 6)
    final_day = cd - np.where(R.random(n) < np.where(injury, 0.5, 0.55), 0,
                              np.minimum(1 + np.floor(R.exponential(lag_long)), dur)).astype(int)
    lo = np.maximum(od, f["pay_from"].to_numpy()) if "pay_from" in f else od     # a rental only once returned
    final_day = cal.business_between(np.maximum(final_day, lo), lo, cd, R.random(n))
    # (a total loss is settled on the day Development.add set, after its valuation: the draws above still made)
    if "settle_day" in f:
        final_day = np.where(f["settle_day"].to_numpy() > NO_DAY, f["settle_day"].to_numpy(), final_day)
    settle_day = final_day
    # Sales tax and title fees on a total loss (config.TOTAL_LOSS_TAX; 215 ILCS 5/154.9): reimbursed, on top of the
    # settlement, when the insured buys or leases a replacement within 30 days of it (simulate decides whether and
    # when the household replaces the car: `replaced_day`), up to the tax on the value of the car lost, less when
    # the replacement costs less. An owner who keeps the wreck has replaced nothing. Its days are set below: the
    # reimbursement reopens a closed file, so such a feature is not also reopened for a supplement
    tax = C.TOTAL_LOSS_TAX
    bought = f["replaced_day"].fillna(NO_DAY).to_numpy().astype(np.int64) if "replaced_day" in f else np.full(n, NO_DAY)
    rate = f["tax_rate"].fillna(0.0).to_numpy() if "tax_rate" in f else np.zeros(n)
    taxed = has & total & ~f.retained.to_numpy().astype(bool) & (bought > NO_DAY) & (bought <= settle_day + tax["window_days"]) & (rate > 0)
    reopen &= ~taxed
    supp = np.where(reopen, supp, 0)
    main = P - supp
    u1, u2 = R.random(n), R.random(n)
    p1 = pd.Series(cvg).map(lambda c: INTERIM_P.get(c, (0.0, 0.0))[0]).to_numpy()
    p2 = pd.Series(cvg).map(lambda c: INTERIM_P.get(c, (0.0, 0.0))[1]).to_numpy()
    k = (u1 < p1).astype(int) + ((u1 < p1) & (u2 < p2))
    k = np.where(cvg == "MED", np.minimum(R.poisson(MED_BILLS_MEAN, n), 6), k)
    k = np.where(total | (peril == "GLASS"), 0, k)
    k = np.where(has, np.minimum(k, np.maximum(main // 5_000 - 1, 0)), 0)      # at least ~$50 a payment
    # a total loss on a financed or leased car pays off the lender (the ownership at the loss, from the vehicle), and
    # what its gap cover pays is the lender's too
    loan = f["ownership"].to_numpy() if "ownership" in f else np.full(n, "Owned")
    gap = cvg == "GAP"
    R.random(n)        # (once drew whether a lender was paid; still drawn so the draws after it do not move)
    split = has & ((total & (loan != "Owned")) | gap)
    u_cost = R.random(n)                                             # how the replacement's price compares (below)

    # interim payments: physical damage is paid early on the estimate, injury advances mid-way, bills throughout
    i = np.repeat(np.arange(n), k)
    pos = np.arange(len(i)) - np.repeat(np.cumsum(k) - k, k)
    c_i = like[i]
    t = np.select([np.isin(c_i, ["COLL", "COMP"]), c_i == "PD", np.isin(c_i, ["BI", "UM"])],
                  [R.random(len(i)) ** 2 * 0.9, R.uniform(0.05, 0.9, len(i)), R.uniform(0.15, 0.6, len(i))],
                  default=R.random(len(i)))
    order = np.lexsort((t, i))
    t = t[order]                                                     # times ascend within each feature
    proof_days = 3 + (R.integers(7, 31, n) - 7) // 2                 # from the purchase to the reimbursement: 3 to 14 days
    R.random(n)        # (once placed an earlier settlement day; still drawn so the draws after it do not move)
    lo_, hi_ = tax["costs_less"]
    cost_share = np.where(u_cost < tax["p_costs_less"], lo_ + (hi_ - lo_) * u_cost / tax["p_costs_less"], 1.0)
    tax_cents = np.where(taxed, np.round((f.gross.to_numpy() * rate * cost_share + tax["fees"]) * 100), 0).astype(np.int64)
    # The insured shows the purchase a few days after making it (or after the settlement, for a car bought before it)
    # and is paid once it has been checked. Until it is shown nobody at the company knows whether a car will be bought:
    # the settlement takes the reserve to nothing and the file closes when it would have anyway. The day the purchase
    # is shown the adjuster reserves the tax and fees, reopening the file if it has closed by then (`again`)
    shown = cal.next_business(np.maximum(settle_day, bought) + 1 + (proof_days - 3) // 2)
    tax_day = cal.next_business(np.maximum(np.maximum(settle_day, bought) + proof_days, shown + 1))     # (once checked)
    again = taxed & (shown > cd)
    cd = np.where(taxed & ~again, np.maximum(cd, tax_day), cd)
    reopen_day = cal.spread_business(cd + 20 + gap_reopen, u_reopen)
    supp_day = cal.spread_business(reopen_day + 3 + gap_supp, u_supp)
    final_close = cal.spread_business(supp_day + np.where(close_same_day, 0, 1 + gap_close).astype(int), u_close)
    reopen_day = np.where(again, shown, reopen_day)
    final_close = np.where(again, cal.spread_business(tax_day + np.where(close_same_day, 0, 1 + gap_close).astype(int), u_close),
                           final_close)
    # (from the day anything can be paid: the open, or a reinstatement for a loss while the policy stood cancelled)
    span = np.maximum(settle_day - lo, 0)
    inspect = np.where(np.isin(c_i, ["PD", "COLL", "COMP"]), np.minimum(3, span[i]), 0)   # paid after an appraisal
    interim_day = cal.business_between(lo[i] + inspect + np.floor(t * (span[i] - inspect)).astype(int), lo[i], settle_day[i], R.random(len(i)))
    w_int = np.select([np.isin(c_i, ["COLL", "COMP"]) & (pos == 0), np.isin(c_i, ["COLL", "COMP"]), c_i == "PD",
                       np.isin(c_i, ["BI", "UM"])], [4.0, 1.0, 0.5, 0.6], default=1.5)
    w_fin = np.select([np.isin(like, ["COLL", "COMP"]), cvg == "PD", injury], [1.0, 3.0, 3.0], default=1.5)
    g_int = R.gamma(w_int)
    g_fin = R.gamma(w_fin)
    R.uniform(0.02, 0.06, n)        # (once the share of a settlement held back as fees; still drawn, as above)
    tot_g = np.bincount(i, g_int, n) + g_fin                          # shares are Dirichlet; the final payment takes the rounding
    int_cents = np.floor(main[i] * g_int / tot_g[i]).astype(np.int64)
    int_cents = np.where(injury[i], int_cents // 10_000 * 10_000, int_cents)    # an injury advance is a round amount
    # One payment a day to a payee. An interim payment that falls due on the settlement day is part of the settlement
    # payment (which takes what the interim payments leave), and interim payments due the same day go out as one
    int_cents = np.where(interim_day == settle_day[i], 0, int_cents)
    _, first_leg, same_day = np.unique(i.astype(np.int64) * 10 ** 8 + interim_day + 10 ** 7, return_index=True, return_inverse=True)
    together = np.zeros(len(i), dtype=np.int64)
    together[first_leg] = np.bincount(same_day, int_cents, len(first_leg)).astype(np.int64)
    # nor a payment of a few dollars: an interim payment under the minimum is left to the settlement, and when the
    # interim payments would leave the settlement less than the minimum it is all paid at once
    int_cents = np.where(together < least, 0, together)
    crumb = main - np.bincount(i, int_cents, n).astype(np.int64) < least
    int_cents = np.where(crumb[i], 0, int_cents)
    fin_cents = main - np.bincount(i, int_cents, n).astype(np.int64)
    # the lender's payoff and the owner's balance go out on the settlement day. The payoff is the loan balance on the
    # loss day (`loan_balance`, from simulate; at least the smallest payment, or the car counts as owned), never more
    # than the settlement; a lessor owns the car and takes all of it, as a lender does where no balance is given, and
    # gap cover is all the lender's. When the lender takes the whole settlement its payment is the final one
    R.uniform(0.35, 1.20, n)        # (once the payoff as an assumed share of the settlement; still drawn, as above)
    owed = np.round(f["loan_balance"].fillna(np.inf).to_numpy(dtype=float) * 100) if "loan_balance" in f else np.full(n, np.inf)
    owed = np.where((loan == "Leased") | gap, np.inf, owed)
    lien = np.where(split, np.minimum(owed, fin_cents), 0).astype(np.int64)
    lien = np.where(split & (fin_cents - lien < least), fin_cents, lien)        # and no balance of a few dollars to the owner
    lien_txn = np.where(split & (lien == fin_cents), "Final Payment", "Partial Payment")
    # a supplement after a reopening goes first to a lender the settlement left short (a lessor takes all of it), the
    # rest to the owner; neither is paid a few dollars (they go with the other's part)
    short = np.where(split & ~gap, np.clip(owed - lien, 0, supp), 0).astype(np.int64)
    short = np.where(short < least, 0, np.where(supp - short < least, supp, short))

    legs = [
        _legs(i, interim_day, int_cents, "Partial Payment", ref=np.arange(len(i))),
        _legs(np.flatnonzero(split), settle_day[split], lien[split], lien_txn[split], role="lien"),
        _legs(np.flatnonzero(has), settle_day[has], (fin_cents - lien)[has], "Final Payment"),
        # the tax and fees go to the insured, who paid them, whoever took the settlement (a lender, a lessor)
        _legs(np.flatnonzero(taxed), tax_day[taxed], tax_cents[taxed], TAX_AND_FEES),
        # a leased car's whole settlement goes to the leasing company: any supplement too
        _legs(np.flatnonzero(short > 0), supp_day[short > 0], short[short > 0], "Supplemental Payment", role="lien"),
        _legs(np.flatnonzero(supp > short), supp_day[supp > short], (supp - short)[supp > short], "Supplemental Payment"),
    ]
    # voided and reissued interim payments (net zero)
    # (before the settlement day: the reissue is not a second payment on the day the settlement goes out)
    vd = R.random(len(i)) < VOID_P
    before = np.maximum(settle_day[i] - 1, interim_day)
    void_day = np.minimum(interim_day + 2 + np.floor(R.exponential(5, len(i))).astype(int), before)
    void_day = cal.business_between(void_day, interim_day, before, R.random(len(i)))
    legs += [_legs(i[vd], void_day[vd], -int_cents[vd], "Void", ref=np.flatnonzero(vd)),
             _legs(i[vd], void_day[vd], int_cents[vd], "Reissue", ref=np.flatnonzero(vd))]
    loss = pd.concat(legs, ignore_index=True)
    loss = loss[loss.cents != 0]
    loss["kind"] = "Loss"

    # expenses: appraisal fees early on physical damage, others at close, litigation costs as the suit runs
    exp_c = np.round(f.expense.to_numpy() * 100).astype(np.int64)
    lit = f.suit_day.to_numpy() > NO_DAY
    early = np.isin(like, ["PD", "COLL", "COMP"])
    e_lo = np.maximum(od, f["hold"].fillna(NO_DAY).to_numpy().astype(np.int64)) if "hold" in f else od
    e_day = cal.business_between(np.where(early, e_lo + np.floor(R.uniform(0.05, 0.6, n) * np.where(e_lo > od, cd - e_lo, dur)).astype(int), cd),
                                 e_lo, cd, R.random(n))
    e_legs = [_legs(np.flatnonzero((exp_c > 0) & ~lit), e_day[(exp_c > 0) & ~lit], exp_c[(exp_c > 0) & ~lit], "")]
    li = np.flatnonzero(lit & (exp_c > 0))
    done = np.zeros(len(li), dtype=np.int64)
    suit = f.suit_day.to_numpy()[li]
    for j, (share, when) in enumerate(((0.25, 0.15), (0.35, 0.55), (0.40, 1.0))):      # legal bills as the suit runs
        amt = np.round(exp_c[li] * share).astype(np.int64) if j < 2 else exp_c[li] - done
        done += amt
        e_legs.append(_legs(li, cal.business_between(suit + ((cd[li] - suit) * when).astype(int), suit, cd[li], R.random(len(li))), amt, ""))
    expense = pd.concat(e_legs, ignore_index=True)
    expense["txn"] = np.where(np.isin(cvg[expense.i.to_numpy()], list(DCC_COVERAGES)), "DCC Expense", "A&O Expense")
    expense["kind"] = "Expense"

    salv = np.round(f.salvage.to_numpy() * 100).astype(np.int64)
    subro = np.round(f.subro.to_numpy() * 100).astype(np.int64)
    # subrogation recovers what has been paid: the part for the payments to the first close (never more than they
    # come to, less the salvage) after that close, and a reopening's share after its supplement is paid. The other
    # insurer repays a claim it is shown; the total recovered is the same
    # the wreck is sold after the settlement, or, if it would fetch more than had been paid before a reopening, once
    # the reopening's supplement is paid
    late_sale = reopen & (salv > main)
    salvage_day = cal.spread_business(np.where(late_sale, supp_day, cd) + R.integers(20, 70, n), R.random(n))
    lag = np.exp(np.log(110) + 0.6 * R.standard_normal(n)).astype(int)
    sub_main = np.minimum(np.floor(subro * main / np.maximum(P, 1)).astype(np.int64), np.maximum(main - salv, 0))
    sub_main = np.where(reopen, sub_main, subro)
    sub_supp = subro - sub_main
    u_sub = R.random(n)
    # the other insurer repays one claim at once: the repair, the rental and the tow of a crash come back together,
    # after the last of them has closed (each reopening's share still after its own supplement)
    occ_ = f.occ.to_numpy()
    anchor = pd.Series(np.where(sub_main > 0, cd, NO_DAY)).groupby(occ_).transform("max").to_numpy()
    first_ = lambda x: pd.Series(x).groupby(occ_).transform("first").to_numpy()
    sub_day = cal.spread_business(anchor + first_(lag), first_(u_sub))
    supp_sub_day = cal.spread_business(supp_day + lag, u_sub)
    # (a supplement's share comes after the claim's own recovery, never ahead of it: the deductible goes back with that)
    supp_sub_day = np.where(sub_main > 0, np.maximum(supp_sub_day, cal._offset(sub_day, 1)), supp_sub_day)
    # The insured's deductible comes back with the collision recovery, in the same share (truth.simulate: ded_back;
    # 215 ILCS 5/143b): the other insurer's payment is banked gross, with the feature's first recovery, and the
    # company pays the deductible share on to the insured that day (DEDUCTIBLE_REIMBURSEMENT), on top of the
    # settlement. No feature is reopened for it. (Were the recovery due the day a reopening's supplement is paid,
    # the claim's recovery is banked the next business day: one payment a day to a payee)
    back = np.round(f["ded_back"].fillna(0.0).to_numpy() * 100).astype(np.int64) if "ded_back" in f else np.zeros(n, dtype=np.int64)
    back = np.where((subro > 0) & (back >= least), back, 0)
    with_main = sub_main > 0
    # (nor on the day tax and fees are reimbursed to the insured)
    clash = pd.Series((back > 0) & with_main & ((reopen & (sub_day == supp_day)) | (taxed & (sub_day == tax_day)))) \
        .groupby(occ_).transform("any").to_numpy()
    if clash.any():
        sub_day = np.where(clash, cal._offset(sub_day, 1), sub_day)
    back_day = np.where(with_main, sub_day, supp_sub_day)
    main_in, supp_in = sub_main + np.where(with_main, back, 0), sub_supp + np.where(with_main, 0, back)
    rec = pd.concat([
        _legs(np.flatnonzero(salv > 0), salvage_day[salv > 0], -salv[salv > 0], "Recovery").assign(kind="Salvage Recovery"),
        _legs(np.flatnonzero(sub_main > 0), sub_day[sub_main > 0],
              -main_in[sub_main > 0], "Recovery").assign(kind="Subrogation Recovery"),
        _legs(np.flatnonzero(sub_supp > 0), supp_sub_day[sub_supp > 0],
              -supp_in[sub_supp > 0], "Recovery").assign(kind="Subrogation Recovery")], ignore_index=True)
    passed_on = _legs(np.flatnonzero(back > 0), back_day[back > 0], back[back > 0], DEDUCTIBLE_REIMBURSEMENT).assign(kind="Loss")

    pays = pd.concat([loss, passed_on, expense, rec], ignore_index=True)
    pays["fid"] = f.fid.to_numpy()[pays.i.to_numpy()]
    pays["amount"] = pays.cents / 100
    pays = in_order(pays)
    pays["seq"] = np.arange(len(pays))
    # (a feature's ultimate, and the most it can pay, include the tax and fees it reimburses, and the deductible it
    # passes on to the insured; its subrogation is what the other insurer pays, that deductible share included)
    f = f.assign(paid=(P + tax_cents + back) / 100, reopen_day=np.where(reopen | again, reopen_day, NO_DAY), close_day=cd,
                 final_close_day=np.where(reopen | again, final_close, cd), supp=supp / 100, tax_fees=tax_cents / 100,
                 tax_shown_day=np.where(taxed, shown, NO_DAY),
                 ded_back=back / 100, subro=(subro + back) / 100)
    if "cap" in f:
        f["cap"] = f["cap"].to_numpy() + (tax_cents + back) / 100
    return pays[["fid", "day", "kind", "txn", "amount", "seq", "role", "ref"]], f


def tender_days(f: pd.DataFrame, pay_all: pd.DataFrame, cal, R: np.random.Generator) -> np.ndarray:
    """The day the at-fault driver's insurer tenders its limits on an accident's underinsured motorist features (NO_DAY
    for any other feature): once for the accident, for all its claimants, whose payments share its per-accident limit.
    The company's cover is excess over those payments, so it pays nothing before them: the tender comes on a business
    day after the accident's first underinsured motorist feature opens (on that day when one pays that day or the next) and
    before the company's first loss payment on any of them, or the first close of one that pays nothing, ASSUMED
    uniform over the middle of that span (UIM_TENDER_SPAN). A claimant who presents after it knows the amount from the
    opening. One draw from R for each such accident, in accident order."""
    n = len(f)
    out = np.full(n, NO_DAY, dtype=np.int64)
    uim = (f.cvg.to_numpy() == "UM") & (f.um_type.fillna("").to_numpy() == "Underinsured") if "um_type" in f else np.zeros(n, dtype=bool)
    if not uim.any():
        return out
    first = f.fid.map(pay_all[(pay_all.kind == "Loss") & (pay_all.amount > 0)].groupby("fid").day.min()).to_numpy(dtype=float)
    end = np.where(np.isnan(first), f.close_day.to_numpy(), np.nan_to_num(first)).astype(np.int64)
    occ = f.occ.to_numpy() if "occ" in f else f.fid.to_numpy()
    acc = pd.DataFrame(dict(occ=occ[uim], od=f.open_day.to_numpy()[uim], end=end[uim])).groupby("occ", sort=True) \
        .agg(od=("od", "min"), end=("end", "min"))
    od, end = acc.od.to_numpy().astype(np.int64), acc.end.to_numpy().astype(np.int64)
    u = R.random(len(acc))
    lo, hi = UIM_TENDER_SPAN
    want = od + np.floor((lo + u * (hi - lo)) * np.maximum(end - od, 0)).astype(np.int64)
    day = np.minimum(cal.business_between(want, od, np.maximum(end - 1, od)), np.maximum(end - 1, od))
    out[uim] = pd.Series(day, index=acc.index).reindex(occ[uim]).to_numpy()
    return out


def develop(cfg: C.Config, ref, res) -> dict:
    """Cut the developed claims off at the valuation date."""
    from .refdata import stream
    cal = ref.cal
    V = cal.valuation_day
    occ, f, pay_all = res.occ.copy(), res.feat.copy().reset_index(drop=True), res.pays
    # a claim from before the start (the warm-up) is in the extract only if something happened on it on or after the
    # start date: still open then, reported later, or paid, recovered or re-reserved later. Claims settled and
    # closed before the start are not
    acts = [pay_all[["fid", "day"]], res.reserves[["fid", "day"]], f[["fid", "final_close_day"]].rename(columns={"final_close_day": "day"})]
    last = pd.concat(acts, ignore_index=True).groupby("fid").day.max()
    over = f.assign(last=f.fid.map(last).to_numpy()).groupby("occ")["last"].max()
    f = f[~f.occ.isin(over.index[over < 0])].reset_index(drop=True)
    # (an at-fault one stays on the driver's record: tables.py lists it as a company claim before the extract)
    settled = occ[~occ.occ.isin(f.occ) & (occ.chargeable_day > NO_DAY) & (occ.drv >= 0)]
    occ, pay_all = occ[occ.occ.isin(f.occ)], pay_all[pay_all.fid.isin(f.fid)]
    n = len(f)
    pos = pd.Series(np.arange(n), index=f.fid.to_numpy())
    # (what the at-fault driver's insurer paid an underinsured motorist claimant is known once it tenders its limits:
    # f.tender_day, drawn as the claim developed, Development.add)

    known = pay_all[pay_all.day <= V]
    idx = pos.reindex(known.fid).to_numpy()
    tot = lambda m: np.round(np.bincount(idx[m], known.amount.to_numpy()[m], n), 2)
    kind, txn = known.kind.to_numpy(), known.txn.to_numpy()
    f["paid_loss"], f["paid_expense"] = tot(kind == "Loss"), tot(kind == "Expense")
    f["paid_dcc"], f["paid_ao"] = tot(txn == "DCC Expense"), tot(txn == "A&O Expense")
    f["salvage_rec"], f["subro_rec"] = np.abs(tot(kind == "Salvage Recovery")), np.abs(tot(kind == "Subrogation Recovery"))
    f["reported"] = f.open_day <= V
    reopened = (f.reopen_day > NO_DAY) & (f.reopen_day <= V)
    f["reopened"] = reopened
    f["closed"] = np.where(reopened, f.final_close_day <= V, f.close_day <= V)
    f["status_close_day"] = np.where(reopened, f.final_close_day, f.close_day)
    # case and expense reserves: the balance after the last reserve change on or before the valuation date
    hist = res.reserves[res.reserves.day <= V]
    last = hist.sort_values(["fid", "rtype", "day"], kind="stable").groupby(["fid", "rtype"]).outstanding.last()
    f["case_reserve"] = last.xs("Loss", level="rtype").reindex(f.fid).fillna(0).to_numpy() if len(last) else 0.0
    f["expense_reserve"] = (last.xs("Expense", level="rtype").reindex(f.fid).fillna(0).to_numpy()
                            if "Expense" in last.index.get_level_values("rtype") else 0.0)
    f["litigated"] = (f.suit_day > NO_DAY) & (f.suit_day <= V)          # a suit not yet filed is not known
    f["attorney"] = f.attorney & (f.attorney_day <= V)

    rep = f[f.reported].copy()
    occ["report_day"] = occ.occ.map(rep.groupby("occ").open_day.min())       # first notice the company has
    claims = occ[occ.report_day.notna()].copy()
    claims["report_day"] = claims.report_day.astype(int)
    # numbered in the order reported; within a day in no particular order (the order the losses were drawn in would
    # put crashes before roadside calls)
    claims["tie"] = stream(cfg.seed, "claim order").random(len(claims))
    claims = claims.sort_values(["report_day", "tie"], kind="stable").drop(columns="tie").reset_index(drop=True)
    claims["claim_id"] = np.arange(1, len(claims) + 1)
    claims["chargeable"] = (claims.chargeable_day > NO_DAY) & (claims.chargeable_day <= V)
    claims["siu_day"] = np.where(claims.siu_day <= V, claims.siu_day, NO_DAY)
    rep["claim_id"] = rep.occ.map(claims.set_index("occ").claim_id)
    order = {k: i for i, k in enumerate(C.COVERAGES)}
    rep["cvg_order"] = rep.cvg.map(order)
    rep = rep.sort_values(["claim_id", "cvg_order", "claimant"], kind="stable").reset_index(drop=True)
    rep["feature_id"] = np.arange(1, len(rep) + 1)

    payments = known.merge(rep[["fid", "feature_id", "claim_id"]], on="fid")
    payments["kind_order"] = payment_kind_order(payments.kind, payments.txn)
    payments = payments.sort_values(["day", "feature_id", "kind_order", "seq"], kind="stable").reset_index(drop=True)
    payments["payment_id"] = np.arange(1, len(payments) + 1)
    reserves = hist.merge(rep[["fid", "feature_id", "claim_id"]], on="fid")
    reserves["rtype_order"] = (reserves.rtype == "Expense").astype(int)
    reserves = reserves.sort_values(["day", "feature_id", "rtype_order"], kind="stable").reset_index(drop=True)
    reserves["reserve_id"] = np.arange(1, len(reserves) + 1)

    unreported = f[~f.reported].merge(occ[["occ", "pol", "veh", "row"]], on="occ")
    return dict(claims=claims, features=rep, payments=payments, reserves=reserves, unreported=unreported,
                settled_before=settled[["drv", "day", "chargeable_day"]])
