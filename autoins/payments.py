"""Who handles each claim and who each claim payment goes to.

The claim simulation (claims.py) decides what is paid and when. This module adds what a claim system and a
bank record around those payments, without changing an amount or a date:

* Employees. Each claim office has adjusters' desks, a supervisor, and above them a claims manager. People
  are hired and leave over time; a claim belongs to a desk, so when an adjuster leaves, whoever takes the desk
  takes the files. Every position has a payment authority.
* Routing. A claim goes to an office on its report day, on what is known that day, and its file moves to the
  Casualty and Injury Unit when an injury feature is opened later, or to the Total Loss and Theft Unit when the
  car is found a total loss (routing).
* Vendors. Body shops, glass, rental and towing companies, medical providers, appraisers, defence and
  plaintiffs' law firms, salvage auctions, lienholders and other insurers: fictional organisations, the local
  ones placed in the area's ZIP codes, with a few large ones taking most of the business as in real vendor
  files.
* Payment detail. Each payment's payee (the insured, a claimant, a claimant jointly with an attorney, a
  vendor, a lienholder, another insurer), how it was paid (cheque or electronic transfer), a cheque number
  from one unbroken sequence, when it cleared the bank (or that it is still outstanding at the valuation
  date, or was voided), and who approved it: the adjuster on the file that day if the amount is within their
  authority, otherwise the supervisor or the claims manager (a settlement paid in several checks the same day, a
  lender's payoff and the owner's balance, is approved as one amount).

Every share and amount here is ASSUMED. Names are made up; any resemblance to a real business is accidental.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from . import config as C
from .claims import DEDUCTIBLE_REIMBURSEMENT, NO_DAY, payment_kind_order
from .refdata import stream

# ------------------------------------------------------------------------------------------- staffing
# New claims a year one adjuster handles, by office (TUNED: a desk adjuster settles a few hundred physical damage
# claims a year, an injury adjuster about a hundred and some; set so that the claims department's cost (ledger.
# CLAIMS_STAFF_COST) brings adjustment expenses near private passenger auto's, 8.7% to 10.2% of earned premium in
# 2022 to 2024 (Texas Department of Insurance, Insurance Expense Exhibit compilations). Six offices, each with a
# supervisor and at least two adjusters, are more than a book this size would need, so they run somewhat above it.)
CASELOAD = {1: 520, 2: 560, 3: 130, 4: 1500, 5: 450, 6: 240}
SENIOR_SHARE = 0.35
AUTHORITY = {"Claims Adjuster": 10_000, "Senior Claims Adjuster": 25_000, "Claims Supervisor": 75_000,
             "Claims Manager": 1_000_000, "SIU Investigator": 0}
GLASS_DESK_AUTHORITY = 2_500
TURNOVER = {"Claims Adjuster": 0.12, "Senior Claims Adjuster": 0.08, "Claims Supervisor": 0.06, "Claims Manager": 0.04,
            "SIU Investigator": 0.07}                               # share leaving each year
VACANCY_DAYS = (5, 45)                                              # a desk stays empty this long before it is filled

# ------------------------------------------------------------------------------------------- routing
# Which office handles a claim, by the first rule that applies on a day (routing): a catastrophe, an injury feature
# open, a vehicle theft or a car found a total loss, glass or roadside assistance, a car garaged in Chicago, the rest
CATASTROPHE_OFFICE, INJURY_OFFICE, TOTAL_LOSS_OFFICE, EXPRESS_OFFICE, CITY_OFFICE, SUBURBAN_OFFICE = 6, 3, 5, 4, 1, 2
INJURY_FEATURES = ("BI", "UM")              # bodily injury and uninsured motorist bodily injury (medical payments stays)
# ASSUMED: a car is found a total loss at its appraisal, this many business days after its physical damage feature is
# opened (the appraisal claims._schedule waits for before an interim repair payment); sooner if the car is paid for,
# or its gap cover set up, before then (either is done only once it has been found one)
TOTAL_LOSS_APPRAISAL_DAYS = 3

# ------------------------------------------------------------------------------------------- vendors
WORDS = ["Lakeland", "Prairie", "Midwest", "Heartland", "Great Lakes", "Tri-State", "Windy City", "Fox Valley", "North Shore",
         "Blackhawk", "Illini", "Calumet", "Riverside", "Parkside", "Cornerstone", "Keystone", "Summit", "Beacon", "Liberty",
         "Premier", "Reliable", "Precision", "Allied", "Central", "Metro", "Suburban", "Lakeshore", "Crosstown", "Heritage",
         "Capitol", "Pioneer", "Sterling", "Guardian", "Frontier", "Compass", "Anchor", "Evergreen", "Meridian", "Union"]
VENDOR_TYPES = {
    # type: (how many, local to a ZIP, concentration of business (higher = a few vendors take most), name patterns)
    "Body Shop": (150, True, 0.9, ["{s}'s Auto Body", "{c} Collision Center", "{w} Auto Rebuilders", "{s} & Sons Collision", "{w} Collision Repair"]),
    "Glass Vendor": (10, True, 2.0, ["{w} Auto Glass", "{w} Glass & Mirror", "{c} Windshield Repair"]),
    "Rental Company": (6, False, 2.2, ["{w} Car Rental", "{w} Rent-A-Car", "{w} Car & Truck Rental"]),
    "Towing Company": (60, True, 0.8, ["{s} Towing", "{c} Towing & Recovery", "{w} Towing Service"]),
    "Medical Provider": (220, True, 1.1, ["{c} Community Medical Group", "{s} Chiropractic", "{c} Physical Therapy Associates",
                                           "{w} Orthopedics", "{w} Health Clinic of {c}", "{w} Imaging Center"]),
    "Independent Appraiser": (10, False, 1.5, ["{w} Appraisal Service", "{w} Claims Services", "{s} Adjusting Company"]),
    "Medical Review Service": (6, False, 1.5, ["{w} Medical Review", "{w} Records Retrieval", "{w} Medical Examiners"]),
    "Defense Law Firm": (14, False, 1.3, ["{s}, {s2} & {s3} LLP", "{s} & {s2} LLC", "{s} {s2} Attorneys at Law"]),
    "Plaintiff Law Firm": (150, False, 1.4, ["Law Offices of {f} {s}", "{s} & {s2}, P.C.", "{s} Injury Law", "{s} Law Group"]),
    "Salvage Auction": (3, False, 1.0, ["{w} Auto Auction", "{w} Salvage Pool", "{w} Vehicle Auctions"]),
    "Lienholder": (30, False, 1.6, ["{w} Federal Credit Union", "{w} Bank & Trust", "{w} Auto Finance", "First {w} Savings Bank"]),
    "Other Insurer": (25, False, 1.7, ["{w} Mutual Insurance Company", "{w} Casualty Company", "{w} Fire & Casualty", "{w} Indemnity Insurance"]),
}
GOVERNMENT = "Government Agency"          # the State Treasurer, to whom unclaimed cheques are remitted (vendors)
NETWORK_SHARE = {"Body Shop": 0.35, "Glass Vendor": 0.6}             # vendors in the company's repair network
OUT_OF_AREA = [("Columbus", "OH"), ("Indianapolis", "IN"), ("Milwaukee", "WI"), ("Des Moines", "IA"), ("St. Louis", "MO"),
               ("Springfield", "IL"), ("Chicago", "IL"), ("Chicago", "IL")]
LOCAL_REACH_MILES = 5.0                                             # a claimant uses a shop or provider this near

# ------------------------------------------------------------------------------------------- payees
# share of a coverage's payments made to a vendor rather than to the person (first-party physical damage is
# often paid straight to the shop; glass almost always to the glass company)
VENDOR_SHARE = {"COLL": 0.55, "COMP": 0.50, "GLASS": 0.85, "MED": 0.60, "RENT": 0.70, "TOW": 0.50,
                # a roadside assistance call reported promptly (ROADSIDE_DISPATCH_DAYS) is dispatched by the company and
                # paid to the tow operator; the rest are insureds who called a tow themselves and are reimbursed
                # (ASSUMED). Uninsured motorist property damage is paid like a collision repair
                "ROADSIDE": 0.90, "UMPD": 0.55}
# ASSUMED: a roadside call the company dispatches is notified (the call for help is the first notice) the day of the
# call or within this many days of it. Claims' intake takes a notice made at a weekend or on a holiday on the next
# business day or the one after (refdata.Calendar.intake_day), so a dispatched call is on file by the day after the
# call when both are business days, and otherwise by the second business day after the call (a call made Friday,
# Saturday or Sunday by Tuesday). A call first reported later was not dispatched by the company: the insured had a tow
# of their own and claims it back, so it is reimbursed to the insured, whenever the receipt comes in
ROADSIDE_DISPATCH_DAYS = 1
PD_PAYEE = {"Claimant": 0.45, "Vendor": 0.20, "Other Insurer": 0.35}  # the other party, their body shop, their insurer
# A single-vehicle crash damages property, not another car (a fence, a guardrail, a pole, a building): its owner is
# paid, or the owner's property insurer, which has paid them, recovers from the company; no body shop (ASSUMED shares)
PD_PAYEE_SINGLE_VEHICLE = {"Claimant": 0.65, "Other Insurer": 0.35}
EFT_SHARE = {"Vendor": 0.80, "Lienholder": 0.70, "Other Insurer": 0.60, "Insured": (0.35, 0.60), "Claimant": 0.12,
             "Claimant and Attorney": 0.05}                         # insureds: rising from the first to the last year
CLEARING_DAYS = {"EFT": (1, 2), "Vendor": (3, 8), "Lienholder": (3, 9), "Other Insurer": (4, 12), "Insured": (4, 20),
                 "Claimant": (4, 25), "Claimant and Attorney": (3, 12), "Insured and Attorney": (3, 12)}   # business days, low to high (cheques)
# Cheques to people that are never cashed (ASSUMED). People lose a small cheque far more often than a settlement: the
# chance is `base` up to `at` dollars and falls with the amount above it (about 1 in 500 at $1,000, 1 in 2,000 at
# $5,000).
NEVER_CASHED = dict(base=0.012, at=100.0, power=0.8)
# What the company does about one (ASSUMED practice). A cheque uncashed after about six months is stale-dated (a bank
# need not pay a cheque more than six months old); if it is for STALE_REISSUE_MIN or more the company traces the payee,
# voids it and issues another, which is then cashed. A smaller one stays outstanding until it is unclaimed property.
STALE_DAYS, STALE_SPREAD_DAYS, STALE_REISSUE_MIN = 180, 21, 250.0
# Unclaimed property (ANCHORED: Illinois Revised Uniform Unclaimed Property Act, 765 ILCS 1026). An instrument a
# business is liable on is presumed abandoned three years after it was issued (15-201(3)); an insurer other than a
# life insurer reports before November 1 what became abandoned in the 12 months before July 1 (15-403(a)), mails the
# owner a notice 60 days to a year before filing when the value is $50 or more (15-501(a)), and pays the property to
# the State Treasurer with the report (15-603(a)). Here the report is filed, and the money remitted, on the last
# business day of October, and the notice mailed 75 to 110 days before (ASSUMED within the statute's window).
UNCLAIMED = dict(years=3, cutoff_month=6, report_month=10, notice_min=50.0, notice_days=(75, 110))
TREASURER = "Illinois State Treasurer"
REMITTANCE = "Unclaimed Property Remittance"
FIRST_CHECK_NUMBER = 3_418_207


def _people(ref, r: np.random.Generator, zi: np.ndarray, birth_year: np.ndarray):
    """First name, surname and sex for people living in ZIPs zi (names.py: realistic for the place)."""
    return _people_and_sex(ref, r, zi, birth_year)[:3]


def _people_and_sex(ref, r: np.random.Generator, zi: np.ndarray, birth_year: np.ndarray):
    """As _people (the same draws in the same order), with whether each person is male."""
    ns = ref.names
    group = ns.draw_group(r, ns.zip_mix(ref.zips.iloc[zi]))
    male = r.random(len(zi)) < 0.5
    return ns.first_name(r, group, male, birth_year), ns.surname(r, group), group, male


def employees(cfg: C.Config, cal, ref, claims_by_office: pd.Series) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Returns (employee, desks). employee: one row per person, with the desk held and the days it was held
    (end -1: still there). desks: one row per desk (desk, office, title)."""
    R = stream(cfg.seed, "employees")
    years = max((cal.valuation_day + 1) / 365.25, 0.5)
    desks = []
    for office, _, _ in C.BRANCHES:
        n = max(2, int(np.ceil(claims_by_office.get(office, 0) / years / CASELOAD[office])))
        senior = int(round(n * SENIOR_SHARE))
        desks += [(office, "Senior Claims Adjuster" if i < senior else "Claims Adjuster") for i in range(n)]
        desks.append((office, "Claims Supervisor"))
    desks += [(3, "SIU Investigator"), (3, "SIU Investigator"), (0, "Claims Manager")]      # office 0: head office
    desks = pd.DataFrame(desks, columns=["office", "title"]).assign(desk=lambda d: np.arange(len(d)))
    rows = []
    for desk, office, title in zip(desks.desk, desks.office, desks.title):
        start, first = -int(R.integers(200, 6_000)), True
        while True:
            stay = int(R.exponential(365.25 / TURNOVER[title]))
            end = (0 if first else start) + stay              # the first holder was already there on day 0
            left = end <= cal.valuation_day
            rows.append((desk, office, title, start, end if left else -1))
            if not left:
                break
            # the manager's desk is never empty; others wait for a hire
            start, first = end + (0 if title == "Claims Manager" else int(R.integers(*VACANCY_DAYS))), False
    e = pd.DataFrame(rows, columns=["desk", "office", "title", "start", "end"])
    # people start and leave on business days (a last day at a weekend or holiday is the working day before it)
    e["start"] = cal.next_business(e.start.to_numpy())
    e["end"] = np.where(e.end >= 0, np.maximum(cal.prev_business(e.end.to_numpy()), e.start.to_numpy()), -1)
    e = e.sort_values(["start", "desk"], kind="stable").reset_index(drop=True)
    e["emp"] = np.arange(len(e))
    zi = R.choice(len(ref.zips), len(e), p=(ref.zips.population / ref.zips.population.sum()).to_numpy())
    age = R.integers(24, 58, len(e))
    e["first_name"], e["last_name"], _ = _people(ref, R, zi, np.floor(cal.year_frac(e.start.to_numpy())).astype(int) - age)
    e["authority"] = np.where((e.office == 4) & e.title.str.contains("Adjuster"), GLASS_DESK_AUTHORITY, e.title.map(AUTHORITY))
    e["number"] = [f"E{x:05d}" for x in 10_000 + np.cumsum(R.integers(3, 60, len(e)))]
    return e, desks


class Roster:
    """Who holds each desk on each day."""

    def __init__(self, emp: pd.DataFrame, desks: pd.DataFrame) -> None:
        e = emp.sort_values(["desk", "start"], kind="stable")
        self.desk, self.start, self.end, self.emp = (e[c].to_numpy() for c in ("desk", "start", "end", "emp"))
        self.key = self.desk * 10 ** 7 + self.start + 10 ** 6
        self.authority = emp.set_index("emp").authority.to_numpy()
        self.supervisor = desks[desks.title == "Claims Supervisor"].set_index("office").desk
        self.manager = int(desks.desk[desks.title == "Claims Manager"].iloc[0])

    def holder(self, desk, day) -> np.ndarray:
        """The employee at `desk` on `day`, or -1 while the desk is empty."""
        desk, day = np.asarray(desk, dtype=np.int64), np.asarray(day, dtype=np.int64)
        j = np.searchsorted(self.key, desk * 10 ** 7 + day + 10 ** 6, "right") - 1
        j = np.clip(j, 0, len(self.key) - 1)
        ok = (self.desk[j] == desk) & (self.start[j] <= day) & ((self.end[j] < 0) | (day < self.end[j]))
        return np.where(ok, self.emp[j], -1)

    def handler(self, desk, office, day) -> np.ndarray:
        """Who works a file on `day`: the adjuster at its desk, the office's supervisor while the desk is empty,
        the claims manager if the supervisor's desk is empty too."""
        h = self.holder(desk, day)
        sup = self.holder(self.supervisor.reindex(office).to_numpy(), day)
        mgr = self.holder(np.full(len(h), self.manager), day)
        return np.where(h >= 0, h, np.where(sup >= 0, sup, mgr))

    def approver(self, desk, office, day, amount) -> np.ndarray:
        """Who approves a payment: the handler if it is within their authority, else the supervisor, else the
        claims manager."""
        h = self.handler(desk, office, day)
        sup = self.holder(self.supervisor.reindex(office).to_numpy(), day)
        mgr = self.holder(np.full(len(h), self.manager), day)
        amount = np.abs(np.asarray(amount, dtype=float))
        out = np.where(amount <= self.authority[h], h, np.where((sup >= 0) & (amount <= self.authority[np.maximum(sup, 0)]), sup, mgr))
        return out


def routing(cal, claims: pd.DataFrame, feats: pd.DataFrame, paid_day: np.ndarray, city: np.ndarray,
            last_day: np.ndarray) -> dict:
    """Which office handles each claim, and from when, decided each day on what is known that day.

    The rule, by the first that applies: a catastrophe claim to the Catastrophe Response Team (6); a claim with a
    bodily injury or uninsured motorist bodily injury feature open to the Casualty and Injury Unit (3); a vehicle theft,
    or a car found a total loss, to the Total Loss and Theft Unit (5); glass and roadside assistance to the Express and
    Glass Desk (4); a car garaged in Chicago to the Chicago City Field Office (1); the rest to the Suburban Auto Damage
    Center (2). On the report day it reads what is known then: the cause, the catastrophe, where the car is garaged, the
    features opened by that day. A theft is known from the report. A car is found a total loss at its appraisal,
    TOTAL_LOSS_APPRAISAL_DAYS business days after its physical damage feature opened, or sooner if it is paid for or
    its gap cover set up before then. When an injury feature opens later on a claim handled elsewhere, or a car on a
    claim handled elsewhere is found a total loss, the file is transferred that day (the next business day, if that day
    is not one) to the office the rule then names, if that changes; an injury claim stays with the Casualty and Injury
    Unit, and a catastrophe claim with its team. Nothing after `last_day` (the claim's close, or the valuation date
    while it is open) is known, so no transfer is made after it.

    claims: the reported claims in claim_id order (peril, cat, report_day); feats: their features (claim_id, cvg,
    open_day, total); paid_day: by feature, the day it first paid a loss (a large number if it has not); city: by
    claim, whether the car was garaged in Chicago at the loss.

    Returns dict(first: the office on the report day; moves: the transfers, a frame of (claim, day, office) in claim
    and day order; final: the office on `last_day`; home: the office the rule names once every feature known at the
    valuation date is known, which the claim reaches unless it is still to be found a total loss at its last day: the
    offices are staffed for these)."""
    nC = len(claims)
    never = np.iinfo(np.int64).max // 4
    ci = feats.claim_id.to_numpy() - 1                        # claims are numbered 1..n in order
    cvg, opened = feats.cvg.to_numpy(), feats.open_day.to_numpy().astype(np.int64)
    report = claims.report_day.to_numpy().astype(np.int64)
    last = np.asarray(last_day, dtype=np.int64)
    cat = claims.cat.to_numpy() >= 0
    peril = claims.peril.to_numpy()
    express, theft, city = np.isin(peril, ["GLASS", "ROADSIDE"]), peril == "THEFT_TOTAL", np.asarray(city, dtype=bool)

    def first_by_claim(mask, day) -> np.ndarray:
        out = np.full(nC, never, dtype=np.int64)
        np.minimum.at(out, ci[mask], np.asarray(day, dtype=np.int64)[mask])
        return out

    injury = first_by_claim(np.isin(cvg, INJURY_FEATURES), opened)
    total = feats.total.to_numpy().astype(bool)
    found = np.full(len(feats), never, dtype=np.int64)
    if total.any():
        appraisal = cal._offset(opened[total], TOTAL_LOSS_APPRAISAL_DAYS)
        found[total] = np.minimum(appraisal, np.asarray(paid_day, dtype=np.int64)[total])
    found = np.where(cvg == "GAP", opened, found)
    wreck = np.minimum(first_by_claim(found < never, found), np.where(theft, report, never))
    # (what happened by the report day is known on it; anything later moves the file on a business day)
    def business(d) -> np.ndarray:
        later = (d > report) & (d < never)
        out = d.copy()
        out[later] = cal.next_business(d[later])
        return out

    injury, wreck = business(injury), business(wreck)

    def office_on(day) -> np.ndarray:
        return np.select([cat, injury <= day, wreck <= day, express, city],
                         [CATASTROPHE_OFFICE, INJURY_OFFICE, TOTAL_LOSS_OFFICE, EXPRESS_OFFICE, CITY_OFFICE], SUBURBAN_OFFICE)

    first = office_on(report)
    home = np.select([cat, injury < never, wreck < never, express, city],
                     [CATASTROPHE_OFFICE, INJURY_OFFICE, TOTAL_LOSS_OFFICE, EXPRESS_OFFICE, CITY_OFFICE], SUBURBAN_OFFICE)
    # the days the rule may name another office, in order: an injury feature opening, a car found a total loss
    days = np.sort(np.column_stack([injury, wreck]), axis=1)
    moves, now = [], first.copy()
    for k in range(days.shape[1]):
        d = days[:, k]
        due = (d > report) & (d <= last)
        then = np.where(due, office_on(np.where(due, d, report)), now)
        moved = due & (then != now)
        moves.append(pd.DataFrame(dict(claim=np.flatnonzero(moved), day=d[moved], office=then[moved])))
        now = then
    moves = pd.concat(moves, ignore_index=True).sort_values(["claim", "day"], kind="stable").reset_index(drop=True)
    return dict(first=first, moves=moves.astype(np.int64), final=office_on(last), home=home)


def file_legs(route: dict, report_day: np.ndarray, first_desk: np.ndarray, move_desk: np.ndarray) -> pd.DataFrame:
    """Each claim's file as legs (claim, start, desk, office), in claim and start order: the desk it was routed to on
    its report day, and each desk it was transferred to (routing)."""
    nC, mv = len(report_day), route["moves"]
    return pd.DataFrame(dict(
        claim=np.r_[np.arange(nC), mv.claim.to_numpy()], start=np.r_[np.asarray(report_day, dtype=np.int64), mv.day.to_numpy()],
        desk=np.r_[first_desk, move_desk], office=np.r_[route["first"], mv.office.to_numpy()])).astype(np.int64) \
        .sort_values(["claim", "start"], kind="stable").reset_index(drop=True)


def leg_on(legs: pd.DataFrame, claim: np.ndarray, day: np.ndarray) -> np.ndarray:
    """For each (claim, day), the row of `legs` (file_legs) in force: the claim's latest leg begun on or before the day (its
    first, for a day before the report)."""
    claim, day = np.asarray(claim, dtype=np.int64), np.asarray(day, dtype=np.int64)
    lc, ls = legs.claim.to_numpy(), legs.start.to_numpy()
    if len(claim) == 0:
        return np.zeros(0, dtype=np.int64)
    lo = min(int(ls.min()), int(day.min()))
    width = max(int(ls.max()), int(day.max())) - lo + 2
    j = np.searchsorted(lc * width + (ls - lo), claim * width + (day - lo), side="right") - 1
    first = np.searchsorted(lc, claim, side="left")
    return np.where((j >= 0) & (lc[np.clip(j, 0, len(lc) - 1)] == claim), j, first)


def approvals(roster: Roster, legs: pd.DataFrame, claim, feature, kind, txn, day, amount) -> np.ndarray:
    """Who approves each payment (claim index, feature, kind, transaction type, day, signed amount): whoever works the
    desk of the office holding the claim that day (`legs`: file_legs) if the amount is within their authority, else
    the office supervisor, else the claims manager (Roster.approver). A feature's loss payments of one day, voids aside,
    are one approval tested on their total: the legs of a settlement (a lender's payoff and the owner's balance, with
    anything else paid on the feature that day) go out under one signature whose authority covers them all, so a
    settlement over the adjuster's authority is not split into checks under it. Any other row is approved on its own
    amount."""
    day, amount = np.asarray(day, dtype=np.int64), np.asarray(amount, dtype=float)
    leg = leg_on(legs, claim, day)
    loss = (np.asarray(kind, dtype=object) == "Loss") & (np.asarray(txn, dtype=object) != "Void")
    together = pd.Series(np.where(loss, amount, 0.0)).groupby([np.asarray(feature), day]).transform("sum").to_numpy()
    return roster.approver(legs.desk.to_numpy()[leg], legs.office.to_numpy()[leg], day, np.where(loss, together, amount))


def own_tow_reimbursed(cal, cvg, peril, call_day, report_day) -> np.ndarray:
    """Which features are a roadside call the company did not dispatch: a roadside assistance call (`TOW` on cause
    `ROADSIDE`) first reported after its dispatch window: the latest day claims' intake takes a notice made the day of
    the call or up to ROADSIDE_DISPATCH_DAYS after it (a notice on a business day that day; one at a weekend or on a
    holiday by the second business day after it, Calendar.intake_day). So a Tuesday call is on file by Wednesday, and
    a call made Friday, Saturday or Sunday by Tuesday; one that reaches the company later was a tow the insured
    arranged and paid for, and is reimbursed to the insured rather than paid to a towing company. Lateness is counted
    in business days, so a call at a weekend is no likelier than one in the week to be found late."""
    call = np.asarray(call_day, dtype=np.int64)

    def taken_by(d) -> np.ndarray:                       # the latest day a notice made on day d is on file
        return np.where(cal.is_business(d), d, cal._offset(d, 1))

    window = np.max([taken_by(call + k) for k in range(ROADSIDE_DISPATCH_DAYS + 1)], axis=0)
    late = np.asarray(report_day, dtype=np.int64) > window
    return (np.asarray(cvg, dtype=object) == "TOW") & (np.asarray(peril, dtype=object) == "ROADSIDE") & late


def vendors(cfg: C.Config, ref) -> pd.DataFrame:
    """The vendor file: one row per organisation the company pays or collects from."""
    R = stream(cfg.seed, "vendors")
    z = ref.zips
    pz = (z.population / z.population.sum()).to_numpy()
    rows, used = [], set()
    for vtype, (count, local, conc, patterns) in VENDOR_TYPES.items():
        zi = R.choice(len(z), count, p=pz) if local else np.full(count, -1)
        _, s1, _ = _people(ref, R, R.choice(len(z), count, p=pz), np.full(count, 1970))
        first, s2, _ = _people(ref, R, R.choice(len(z), count, p=pz), np.full(count, 1970))
        _, s3, _ = _people(ref, R, R.choice(len(z), count, p=pz), np.full(count, 1970))
        # business by size: log-normal, so a few vendors take more than their share but none takes nearly all of
        # it (a Pareto shape below 1, with no mean, once gave one appraiser 99.7% of the work). Rentals are the most
        # concentrated: an insurer bills most replacement rentals directly through one main rental company
        size = np.exp(R.normal(0, conc if conc <= 1 else 0.6 * conc, count))
        for i in range(count):
            city = z.city.iloc[zi[i]] if local else R.choice(WORDS)
            for attempt in range(50):
                name = patterns[int(R.integers(len(patterns)))].format(
                    s=str(s1[i]).title(), s2=str(s2[i]).title(), s3=str(s3[i]).title(), f=str(first[i]).title(),
                    c=city, w=WORDS[int(R.integers(len(WORDS)))])
                if name not in used:
                    break
            else:
                name = f"{name} {i + 1}"
            used.add(name)
            where = (z.city.iloc[zi[i]], "IL", z.zip.iloc[zi[i]]) if local else (*OUT_OF_AREA[int(R.integers(len(OUT_OF_AREA)))], "")
            rows.append(dict(vendor_type=vtype, name=name, zi=int(zi[i]), city=where[0], state=where[1], zip=where[2],
                             size=float(size[i]), network=bool(R.random() < NETWORK_SHARE.get(vtype, 0.0))))
    rows.append(dict(vendor_type=GOVERNMENT, name=TREASURER, zi=-1, city="Springfield", state="IL", zip="", size=1.0, network=False))
    v = pd.DataFrame(rows)
    v["size"] = v["size"] * np.where(v.network, 3.0, 1.0)             # network shops get the steered work
    v["vendor"] = np.arange(len(v))
    v["number"] = [f"V{x:06d}" for x in 100_000 + np.cumsum(R.integers(1, 40, len(v)))]
    return v


def _pick_vendor(v: pd.DataFrame, vtype: str, zi: np.ndarray, ref, r: np.random.Generator) -> np.ndarray:
    """A vendor of the given type for each of len(zi) jobs: by size, and for local trades by distance from zi."""
    c = v[v.vendor_type == vtype]
    w = np.tile(c["size"].to_numpy(), (len(zi), 1))
    if (c.zi >= 0).all() and len(zi):
        z = ref.zips
        lat, lon = z.lat.to_numpy(), z.lon.to_numpy()
        dist = 69 * np.hypot(lat[zi, None] - lat[c.zi.to_numpy()][None, :], (lon[zi, None] - lon[c.zi.to_numpy()][None, :]) * 0.745)
        w = w * np.exp(-dist / LOCAL_REACH_MILES) + 1e-9
    cum = np.cumsum(w, axis=1)
    k = (r.random(len(zi))[:, None] * cum[:, -1:] > cum).sum(axis=1).clip(0, len(c) - 1)
    return c.vendor.to_numpy()[k]


def lenders(cfg: C.Config, v: pd.DataFrame, n: int) -> np.ndarray:
    """The lender or lessor of each of n vehicles (a vendor index), as chosen when the car was insured: a lienholder
    of the vendor file, the bigger ones more often. One draw per vehicle, in vehicle order, whether or not it is
    financed (the policy records the lienholder as loss payee only while there is a loan or lease: tables.build),
    so a car's lender does not depend on how the others are held. A total loss pays this lender (details)."""
    R = stream(cfg.seed, "lienholder")
    c = v[v.vendor_type == "Lienholder"]
    cum = np.cumsum(c["size"].to_numpy())
    return c.vendor.to_numpy()[np.searchsorted(cum, R.random(n) * cum[-1], side="right").clip(0, len(c) - 1)]


def claimant_person(claim_id: np.ndarray, cvg: np.ndarray, claimant: np.ndarray) -> np.ndarray:
    """Which person each feature pays (0, 1, ...): the same person for every coverage they claim under on one claim. An
    injury claimant is one person by their number within the claim (truth.number_claimants: the insured car's people
    first, so a driver's medical payments and uninsured motorist claims share one, and bodily injury claimants after
    them); the owner of the other property, paid under property damage liability, is the claim's first bodily injury
    claimant when there is one (the other driver), else a person of their own. People outside the car (bodily injury,
    property damage) are never one of the car's own."""
    num = np.asarray(claimant).astype(np.int64)
    bi, pd_ = cvg == "BI", cvg == "PD"
    first_bi = pd.Series(num[bi]).groupby(np.asarray(claim_id)[bi]).min()
    num = np.where(pd_, first_bi.reindex(claim_id).fillna(0).to_numpy().astype(np.int64), num)
    side = np.isin(cvg, ["BI", "PD"]).astype(np.int64)
    return pd.MultiIndex.from_arrays([np.asarray(claim_id), side, num]).factorize()[0]


# The age of a claimant outside the policy (an injured person, the owner of the other car) at their first loss here, by
# band of years: ASSUMED from the ages of drivers involved in crashes (NHTSA Traffic Safety Facts: the twenties to the
# forties most, tapering after 65), 16 and over (claim_files.CLAIMANT_MIN_AGE), even within a band. The same in every
# year, so the claimants do not age as the extract goes on.
CLAIMANT_AGE_BANDS = {(16, 21): 0.09, (21, 25): 0.09, (25, 35): 0.21, (35, 45): 0.17, (45, 55): 0.15, (55, 65): 0.14,
                      (65, 75): 0.10, (75, 90): 0.05}


def claimant_age(u) -> np.ndarray:
    """Ages in years (fractional) at the first loss, for uniform draws u (CLAIMANT_AGE_BANDS)."""
    u = np.asarray(u, dtype=float)
    lo, hi = (np.array([b[k] for b in CLAIMANT_AGE_BANDS], dtype=float) for k in (0, 1))
    cum = np.cumsum(list(CLAIMANT_AGE_BANDS.values()))
    cum = cum / cum[-1]
    k = np.clip(np.searchsorted(cum, u, side="right"), 0, len(cum) - 1)
    start = np.r_[0.0, cum[:-1]][k]
    return lo[k] + (hi[k] - lo[k]) * (u - start) / (cum[k] - start)


def details(cfg: C.Config, cal, ref, pays: pd.DataFrame, feats: pd.DataFrame, claims: pd.DataFrame, office: np.ndarray,
            claim_zi: np.ndarray, insured_name: np.ndarray, party_name: np.ndarray, close_day: np.ndarray, emp: pd.DataFrame,
            desks: pd.DataFrame, vend: pd.DataFrame, lender: np.ndarray = None, same_person: np.ndarray = None,
            renamed=None, route: dict = None) -> tuple[dict, np.ndarray]:
    """Payee, method, cheque number, clearing and approval for every payment row of `pays` (as cut off at the
    valuation date and sorted for the claim_payment table), and each claim's current adjuster.

    feats: the reported features (feature_id, claim_id, cvg, claimant, attorney, attorney_day, litigated, total).
    claims: the reported claims in claim_id order (peril, veh, day, report_day), with `office` (the home office of
    routing), `claim_zi` (ZIP index at the loss) and `close_day` (the claim's close, or beyond the horizon if open)
    aligned to them; `route` (routing) says which office holds the claim from when (without it, its home office from
    the report). A payment is approved by whoever works the claim's desk on its day, the desk of the office then
    handling it: the handler if the amount is within their authority, else the office supervisor, else the claims
    manager. A feature's loss payments of one day (a settlement paid to a lender and the owner, with anything else paid
    on it that day) are approved together, by one person whose authority covers their total. `insured_name` is aligned to
    the payments: the policy's named insured on each payment's date, so a later change of named insured leaves an
    earlier payment alone. `party_name`, aligned the same way, is the policy's own person the payment is for: the
    listed driver a feature is for (feats.injured: the driver, or a household member riding along), else the driver
    involved, or the named insured when no driver was. Uninsured motorist cover is the policy's own: its first
    claimant is the driver, paid as the insured (jointly with their attorney once one is retained), as is any of the
    household riding along; the others are the car's other occupants. `lender`: each vehicle's lender or lessor (a
    vendor index, by vehicle: lenders), the loss payee the policy records, paid on a total loss and under gap cover.
    `same_person` (claim_files.same_people), when
    given, names for each person of claimant_person the person they are: themselves, or an earlier claim's claimant,
    whose name they then carry. Returns (columns for the payment table, adjuster employee index per claim); the
    columns' "files" entry holds what the claim files are built from (claim_files.build): each claim's desk on its
    report day and the desks it was transferred to, each feature's person and law firm, and the people's names, sex,
    birth year and ZIP."""
    R = stream(cfg.seed, "payment detail")
    V = cal.valuation_day
    nC, nF = len(claims), len(feats)
    roster = Roster(emp, desks)

    # ---- each claim's desk, and who holds it now. The desk at the claim's home office (routing: where its handling
    # ends once its features are known) is drawn here; the desks of the offices it passes through before a transfer
    # come from their own stream, so the transfers leave every other draw as it was
    desk = np.zeros(nC, dtype=np.int64)
    adj = desks[desks.title.str.contains("Adjuster")]
    for o, d in adj.groupby("office"):
        m = office == o
        desk[m] = d.desk.to_numpy()[R.integers(0, len(d), m.sum())]
    if route is None:                                    # (no transfers: each claim stays at its office)
        route = dict(first=np.asarray(office), moves=pd.DataFrame(dict(claim=[], day=[], office=[]), dtype=np.int64))
    U = stream(cfg.seed, "claim transfers").random((nC, 3))
    adj_desks = {o: d.desk.to_numpy() for o, d in adj.groupby("office")}

    def desk_in(claim, where, leg) -> np.ndarray:
        """The desk of each claim at office `where`: its home desk there, else one of that office's own (U[:, leg])."""
        out, leg = desk[claim].copy(), np.broadcast_to(leg, claim.shape)
        for o in np.unique(where[where != office[claim]]):
            m = (where == o) & (where != office[claim])
            out[m] = adj_desks[o][np.floor(U[claim[m], leg[m]] * len(adj_desks[o])).astype(np.int64)]
        return out

    mv = route["moves"]
    leg_no = mv.groupby("claim").cumcount().to_numpy() + 1 if len(mv) else np.zeros(0, dtype=np.int64)
    legs = file_legs(route, claims.report_day.to_numpy(), desk_in(np.arange(nC), np.asarray(route["first"]), 0),
                     desk_in(mv.claim.to_numpy(), mv.office.to_numpy(), np.minimum(leg_no, 2)))
    at_end = leg_on(legs, np.arange(nC), np.minimum(close_day, V))
    adjuster = roster.handler(legs.desk.to_numpy()[at_end], legs.office.to_numpy()[at_end], np.minimum(close_day, V))

    # ---- each feature's usual payee
    f = feats.reset_index(drop=True)
    ci = f.claim_id.to_numpy() - 1                       # claims are numbered 1..n in order
    cvg, peril = f.cvg.to_numpy(), claims.peril.to_numpy()[ci]
    zi = claim_zi[ci]
    u = R.random(nF)
    share = np.select([cvg == "COLL", (cvg == "COMP") & (peril == "GLASS"), cvg == "COMP", cvg == "MED", cvg == "RENT",
                       (cvg == "TOW") & (peril == "ROADSIDE"), cvg == "TOW", cvg == "UMPD"],
                      [VENDOR_SHARE["COLL"], VENDOR_SHARE["GLASS"], VENDOR_SHARE["COMP"], VENDOR_SHARE["MED"],
                       VENDOR_SHARE["RENT"], VENDOR_SHARE["ROADSIDE"], VENDOR_SHARE["TOW"], VENDOR_SHARE["UMPD"]], default=0.0)
    total = f.total.to_numpy().astype(bool)
    kind = np.where((u < share) & ~total, "Vendor", "Insured").astype(object)
    pd_ = cvg == "PD"
    single = pd_ & (peril == "AF_SV")
    for table, m in ((PD_PAYEE, pd_ & ~single), (PD_PAYEE_SINGLE_VEHICLE, single)):
        cuts = np.cumsum(list(table.values()))
        kind[m] = np.array(list(table))[np.searchsorted(cuts, u[m], side="right").clip(0, len(cuts) - 1)]
    inj = np.isin(cvg, ["BI", "UM"])
    represented = f.attorney.to_numpy().astype(bool)
    # the policy's own injured people: its listed drivers claiming uninsured motorist cover or medical payments.
    # Their uninsured motorist claim pays them as the insured (with their attorney once retained); their medical
    # payments go to the medical provider or to them, as anyone's do (a payment to them names them, or their estate)
    own = (cvg == "UM") & (f.claimant.to_numpy() == 1)
    if "injured" in f:
        own |= f["injured"].fillna(-1).to_numpy().astype(np.int64) >= 0
    kind[inj] = np.where(represented[inj], "Claimant and Attorney", "Claimant")
    own_um = own & inj
    kind[own_um] = np.where(represented[own_um], "Insured and Attorney", "Insured")
    vtype = np.select([np.isin(cvg, ["COLL", "COMP"]) & (peril == "GLASS"), np.isin(cvg, ["COLL", "COMP", "PD", "UMPD"]), cvg == "MED",
                       cvg == "RENT", cvg == "TOW"],
                      ["Glass Vendor", "Body Shop", "Medical Provider", "Rental Company", "Towing Company"], default="")
    vendor = np.full(nF, -1)
    for t in np.unique(vtype[kind == "Vendor"]):
        m = (kind == "Vendor") & (vtype == t)
        vendor[m] = _pick_vendor(vend, t, zi[m], ref, R)
    m = kind == "Other Insurer"
    vendor[m] = _pick_vendor(vend, "Other Insurer", zi[m], ref, R)
    m = np.isin(kind, ["Claimant and Attorney", "Insured and Attorney"])
    vendor[m] = _pick_vendor(vend, "Plaintiff Law Firm", zi[m], ref, R)
    firm = np.where(m, vendor, -1)                       # the law firm of each represented injury feature
    # a roadside call first reported after the dispatch window was the insured's own tow, reimbursed to them. (Decided
    # after the vendors are drawn, so every draw after them stays as it was; the operator drawn for it is not used.)
    own_tow = own_tow_reimbursed(cal, cvg, peril, claims.day.to_numpy()[ci], claims.report_day.to_numpy()[ci])
    kind[own_tow], vendor[own_tow] = "Insured", -1

    # claimants are people: the same person for every coverage they claim under on one claim
    who = claimant_person(f.claim_id.to_numpy(), cvg, f.claimant.to_numpy())
    n_who = who.max() + 1 if nF else 0
    first_zi = np.zeros(n_who, dtype=np.int64)
    first_zi[who] = zi
    # born so many years before their first loss here (CLAIMANT_AGE_BANDS), so the claimants are as old in every year
    # of the extract. (The draw that used to give a fixed range of birth years is still made, so the draws after it
    # are the same.)
    R.integers(1945, 2006, n_who)
    first_loss = np.full(n_who, np.iinfo(np.int64).max)
    np.minimum.at(first_loss, who, claims.day.to_numpy()[ci])
    age = claimant_age(stream(cfg.seed, "claimant ages").random(n_who))
    born = np.floor(cal.year_frac(np.minimum(first_loss, cal.horizon)) - age).astype(np.int64)
    fn, ln, _, male = _people_and_sex(ref, R, first_zi, born)
    # a few people outside the policy are the same person as a claimant of an earlier claim (claim_files.same_people):
    # they carry that person's name, sex, birth year and ZIP
    same = np.arange(n_who) if same_person is None else np.asarray(same_person)
    people = pd.DataFrame(dict(first_name=pd.Series(fn).str.title(), last_name=pd.Series(ln).str.title(), male=male, born=born,
                               zi=first_zi)).iloc[same].reset_index(drop=True).assign(same=same)
    claimant_name = (people.first_name + " " + people.last_name).to_numpy()
    # a claimant killed in the crash (a bodily injury fatality) is paid through their estate, on every feature they claim
    # under (as a listed driver who dies is: tables.name_on); a payment to an estate is a cheque (below)
    if "injury_type" in f:
        died = np.zeros(n_who, dtype=bool)
        np.logical_or.at(died, who, f.injury_type.to_numpy() == "Fatality")
        claimant_name = np.where(died, "Estate of " + claimant_name.astype(object), claimant_name)
    claimant_name = claimant_name[who]

    # ---- each payment
    p = pays.reset_index(drop=True)
    fi = pd.Series(np.arange(nF), index=f.feature_id.to_numpy()).reindex(p.feature_id).to_numpy()
    pc = f.claim_id.to_numpy()[fi] - 1
    n = len(p)
    pk, role, txn = p.kind.to_numpy(), p.role.to_numpy(), p.txn.to_numpy()
    payee = kind[fi].copy()
    pv = vendor[fi].copy()
    pzi = zi[fi]
    # an injury claimant is paid jointly with their attorney only once the attorney is retained; an advance before
    # that goes to the claimant alone (the same person, and the same law firm on every later joint payment)
    early = np.isin(payee, ["Claimant and Attorney", "Insured and Attorney"]) & (p.day.to_numpy() < f.attorney_day.to_numpy()[fi])
    payee[early] = np.where(payee[early] == "Insured and Attorney", "Insured", "Claimant")
    pv[early] = -1
    # a total loss on a financed or leased car pays its lender, and so does its gap cover (claims.py decides that and
    # the amount): the lender or lessor the policy records for the car, whatever else is paid on the claim
    lien = role == "lien"
    payee[lien] = "Lienholder"
    pv[lien] = np.asarray(lender)[claims.veh.to_numpy()[pc][lien]]
    # the deductible recovered by subrogation goes back to the insured, who bore it, whoever repaired the car
    back = txn == DEDUCTIBLE_REIMBURSEMENT
    payee[back], pv[back] = "Insured", -1
    ex = pk == "Expense"
    lit = f.litigated.to_numpy().astype(bool)[fi]
    # one firm of each kind per claim: the appraiser, the defense counsel on a suit, the bill review service, the
    # salvage auction and the insurer recovered from
    for m, t in ((ex & (txn == "A&O Expense"), "Independent Appraiser"), (ex & (txn == "DCC Expense") & lit, "Defense Law Firm"),
                 (ex & (txn == "DCC Expense") & ~lit, "Medical Review Service"), (pk == "Salvage Recovery", "Salvage Auction"),
                 (pk == "Subrogation Recovery", "Other Insurer")):
        payee[m] = "Other Insurer" if t == "Other Insurer" else "Vendor"
        claim_of = pc[m]
        ids, first = np.unique(claim_of, return_index=True)
        pv[m] = _pick_vendor(vend, t, pzi[m][first], ref, R)[np.searchsorted(ids, claim_of)]
    # a void is made out to the payee of the cheque it cancels (its reissue goes to whoever is paid on its own date)
    pair = pd.MultiIndex.from_arrays([p.fid.to_numpy(), p.ref.to_numpy()])
    cheque = np.flatnonzero((p.ref.to_numpy() >= 0) & ~np.isin(txn, ["Void", "Reissue"]))
    vrow = np.flatnonzero(txn == "Void")
    src = pd.Series(cheque, index=pair[cheque]).reindex(pair[vrow]).to_numpy()
    payee[vrow], pv[vrow] = payee[src], pv[src]
    vname = vend.set_index("vendor").name.reindex(np.where(pv >= 0, pv, 0)).to_numpy()
    own_p = own[fi]
    name = np.select([(payee == "Insured") & own_p, payee == "Insured", payee == "Claimant", payee == "Claimant and Attorney",
                      payee == "Insured and Attorney"],
                     [party_name, insured_name, claimant_name[fi], claimant_name[fi] + " and " + vname, party_name + " and " + vname],
                     default=vname)

    # method: one per payee per feature; a voided payment and its reissue are cheques
    incoming = np.isin(pk, ["Salvage Recovery", "Subrogation Recovery"])
    year_pos = np.clip(p.day.to_numpy() / max(V, 1), 0, 1)
    lo, hi = EFT_SHARE["Insured"]
    p_eft = np.select([payee == k for k in ("Vendor", "Lienholder", "Other Insurer", "Claimant", "Claimant and Attorney",
                                            "Insured and Attorney")],
                      [EFT_SHARE[k] for k in ("Vendor", "Lienholder", "Other Insurer", "Claimant", "Claimant and Attorney",
                                              "Claimant and Attorney")],
                      default=lo + (hi - lo) * year_pos)
    per_feature = pd.Series(R.random(n)).groupby([p.feature_id.to_numpy(), payee]).transform("first").to_numpy()
    voided_pair = pd.MultiIndex.from_arrays([p.fid.to_numpy(), p.ref.to_numpy()])
    is_void, is_reissue = txn == "Void", txn == "Reissue"
    in_void = (p.ref.to_numpy() >= 0) & voided_pair.isin(voided_pair[is_void])       # the original, its void and its reissue
    # a payment to a dead person's estate is a cheque made out to the estate (there is no account on file for it)
    estate = pd.Series(name, dtype=object).astype(str).str.startswith("Estate of ").to_numpy()
    method = np.where(incoming, "Deposit", np.where((per_feature < p_eft) & ~in_void & ~estate, "EFT", "Check"))

    # clearing: electronic payments in a day or two, cheques when the payee banks them (a few never do)
    key = np.where(method == "EFT", "EFT", payee)
    lo_d = np.array([CLEARING_DAYS.get(k, (1, 2))[0] for k in key])
    hi_d = np.array([CLEARING_DAYS.get(k, (1, 2))[1] for k in key])
    wait = lo_d + np.floor(R.random(n) ** 2 * (hi_d - lo_d + 1)).astype(np.int64)       # most clear quickly
    cleared = cal._offset(p.day.to_numpy(), wait)
    day, amount = p.day.to_numpy().astype(np.int64), p.amount.to_numpy()
    original = (method == "Check") & in_void & ~is_void & ~is_reissue
    p_never = NEVER_CASHED["base"] * np.minimum(1.0, (NEVER_CASHED["at"] / np.maximum(amount, 1.0)) ** NEVER_CASHED["power"])
    never = (method == "Check") & np.isin(payee, ["Insured", "Claimant"]) & ~original & ~is_void & (R.random(n) < p_never)
    cleared = np.where(incoming, day, cleared)

    # ---- cheques never cashed: stale-dated and reissued, or in the end remitted to the State Treasurer
    R2 = stream(cfg.seed, "stale checks")
    stale_day = cal.next_business(day + STALE_DAYS + R2.integers(0, STALE_SPREAD_DAYS + 1, n))
    reissue = never & (amount >= STALE_REISSUE_MIN) & (stale_day <= V)
    report_day = unclaimed_report_day(cal, day)
    remit = never & ~reissue & (amount < STALE_REISSUE_MIN) & (report_day <= V)
    notice_day = cal.prev_business(report_day - R2.integers(UNCLAIMED["notice_days"][0], UNCLAIMED["notice_days"][1] + 1, n))
    wait2 = 4 + np.floor(R2.random(n) ** 2 * 12).astype(np.int64)
    again = np.flatnonzero(reissue | remit)
    pair = pd.Series(voided_pair.factorize()[0]).where(in_void, -1).to_numpy().astype(np.int64)   # a cheque, its void and its reissue
    pair[again] = pair.max() + 1 + np.arange(len(again))
    base = dict(kind=pk, txn=txn, amount=amount, day=day, payee=payee, name=name, pv=pv, method=method, cleared=cleared,
                never=never, pair=pair, src=np.arange(n), late=np.zeros(n, dtype=np.int64))
    back = {k: v[again] for k, v in base.items()}                    # the void: the cheque's own payee, number and amount
    back.update(txn=np.full(len(again), "Void", dtype=object), amount=-amount[again],
                day=np.where(reissue[again], stale_day[again], report_day[again]), method=np.full(len(again), "Check", dtype=object),
                never=np.zeros(len(again), dtype=bool), late=np.full(len(again), 1))
    forth = {k: v[again] for k, v in base.items()}                   # the new cheque, or the remittance to the Treasurer
    to_state = remit[again]
    # a stale cheque is reissued months later, to the same person as they are named that day: their estate, once they
    # have died (`renamed`: rows of `pays` and days -> those payments' insured and party names on those days)
    again_name = name[again]
    if renamed is not None and len(again):
        ins_then, party_then = renamed(again, back["day"])
        again_name = np.where(payee[again] == "Insured", np.where(own_p[again], party_then, ins_then), again_name)
    # (an advance to an injured person, reissued after they retained an attorney, is made out to both, as every payment
    # from then on is)
    joint_kind = kind[fi][again]
    joint_now = (~to_state & np.isin(joint_kind, ["Claimant and Attorney", "Insured and Attorney"])
                 & np.isin(payee[again], ["Claimant", "Insured"]) & (back["day"] >= f.attorney_day.to_numpy()[fi][again]))
    firm_of = firm[fi][again]
    firm_name = vend.set_index("vendor").name.reindex(np.where(firm_of >= 0, firm_of, 0)).to_numpy()
    again_payee = np.where(joint_now, joint_kind, payee[again])
    again_pv = np.where(joint_now, firm_of, pv[again])
    again_name = np.where(joint_now, again_name.astype(object) + " and " + firm_name.astype(object), again_name)
    forth.update(txn=np.where(to_state, REMITTANCE, "Reissue").astype(object), day=back["day"],
                 payee=np.where(to_state, "State Treasurer", again_payee).astype(object),
                 name=np.where(to_state, TREASURER, again_name).astype(object),
                 pv=np.where(to_state, int(vend.vendor[vend.vendor_type == GOVERNMENT].iloc[0]), again_pv),
                 method=np.where(to_state, "EFT", "Check").astype(object),
                 cleared=cal._offset(back["day"], np.where(to_state, 1, wait2[again])),
                 never=np.zeros(len(again), dtype=bool), late=np.full(len(again), 2))
    q = pd.concat([pd.DataFrame(base), pd.DataFrame(back), pd.DataFrame(forth)], ignore_index=True)
    # in date order, as the payment table is; on a day, a stale cheque's void and what replaces it come last
    kind_order = payment_kind_order(q.kind, q.txn)
    fid_of = p.feature_id.to_numpy()[q.src.to_numpy()]
    order = np.lexsort((q.late.to_numpy(), q.src.to_numpy() * (q.late.to_numpy() == 0), kind_order * (q.late.to_numpy() == 0),
                        fid_of * (q.late.to_numpy() == 0), q.late.to_numpy() > 0, q.day.to_numpy()))
    q = q.iloc[order].reset_index(drop=True)
    src = q.src.to_numpy()
    m = len(q)
    q_void = (q.txn == "Void").to_numpy()
    # the cheque a void cancels: the first of its pair's other rows (the original, or a reissue that went stale itself;
    # what replaces it comes after)
    qp = q.pair.to_numpy()
    in_pair = (qp >= 0) & ~q_void
    voided_cheque = in_pair & ~pd.Series(np.where(in_pair, qp, -1 - np.arange(m))).duplicated().to_numpy()

    # cheque numbers: one unbroken sequence in the order the cheques were cut; a void carries its cheque's number
    cut = (q.method.to_numpy() == "Check") & ~q_void
    check = np.full(m, -1, dtype=np.int64)
    check[np.flatnonzero(cut)] = FIRST_CHECK_NUMBER + np.arange(int(cut.sum()))
    orig_no = pd.Series(check[voided_cheque], index=q.pair.to_numpy()[voided_cheque])
    check[q_void] = orig_no.reindex(q.pair.to_numpy()[q_void]).to_numpy()

    voided = voided_cheque | q_void
    is_cleared = ~voided & ~q.never.to_numpy() & (q.cleared.to_numpy() <= V)
    incoming = np.isin(q.kind.to_numpy(), ["Salvage Recovery", "Subrogation Recovery"])
    status = np.where(voided, "Voided", np.where(incoming, "Deposited", np.where(is_cleared, "Cleared", "Outstanding")))
    approver = approvals(roster, legs, pc[src], p.feature_id.to_numpy()[src], q.kind.to_numpy(), q.txn.to_numpy(),
                         q.day.to_numpy(), q.amount.to_numpy())
    out = p.iloc[src].reset_index(drop=True).assign(day=q.day.to_numpy(), txn=q.txn.to_numpy(), amount=q.amount.to_numpy(),
                                                    payment_id=np.arange(1, m + 1))
    cols = dict(payee_type=q.payee.to_numpy(), payee_name=q.name.to_numpy(), vendor=q.pv.to_numpy(), method=q.method.to_numpy(),
                check=check, cleared=np.where(is_cleared, q.cleared.to_numpy(), NO_DAY), status=status, approver=approver)
    # the notice to the owner before a cheque is reported as unclaimed: to an insured (a policy contact); a claimant
    # has no contact record here. Mailed on its day while the cheque stands uncashed, whether or not the report it warns
    # of falls by the valuation date
    told = never & ~reissue & (amount < STALE_REISSUE_MIN) & (payee == "Insured") & (amount >= UNCLAIMED["notice_min"]) \
        & (notice_day <= V)
    notices = pd.DataFrame(dict(claim_id=p.claim_id.to_numpy()[told], day=notice_day[told]))
    # for claim_files.build: each claim's desk on its report day, and its transfers (claim, day, desk, office)
    first_leg = ~legs.claim.duplicated().to_numpy()
    cols["files"] = dict(desk=legs.desk.to_numpy()[first_leg],
                         moves=legs[~first_leg].rename(columns={"start": "day"}).reset_index(drop=True),
                         person=who, people=people, firm=firm)
    return out, cols, adjuster, notices


def unclaimed_report_day(cal, issued) -> np.ndarray:
    """The day a cheque issued on `issued` and never cashed is reported and remitted as unclaimed property: presumed
    abandoned three years after issue, in the report filed before November 1 for what became abandoned by June 30 of
    that year (UNCLAIMED). The last business day of October."""
    issued = np.asarray(issued, dtype=np.int64)
    d = cal.date(issued).astype("M8[D]")
    year = d.astype("M8[Y]").astype(int) + 1970
    month = d.astype("M8[M]").astype(int) % 12 + 1
    report_year = year + UNCLAIMED["years"] + (month > UNCLAIMED["cutoff_month"])
    last = np.array([f"{y}-{UNCLAIMED['report_month']:02d}-31" for y in report_year], dtype="M8[D]")
    return cal.prev_business((last - cal.start.astype("M8[D]")).astype(np.int64))
