"""The claim files around the payments: who handled each claim and when, each feature's status changes, the special
investigations unit's files, the people who claim against a policy and their attorneys, and the injury diagnoses.

Everything here is a record a claims system keeps about claims the simulation has already decided: no claim,
feature, payment or reserve changes its amount or its dates. Each part draws from its own named random stream.

* Handling history (`claim_assignment`). A claim belongs to an adjuster's desk (payments.details draws it) at the
  office it is routed to on its report day, and moves to a desk of another office when an injury feature opens or the
  car is found a total loss later (payments.routing). payments.Roster says who works a desk's files on each day: its
  adjuster, the office supervisor while the desk is empty, the claims manager while the supervisor's desk is empty
  too. The history is that roster read day by day from the claim's report to its close (or the valuation date), desk
  after desk: a new row whenever the handler changes or the file is transferred. So the last row is
  `claim.adjuster_id`, and the handler on a payment's date is the one whose authority decided who approved it.
* Status history (`claim_status_history`). A feature opens, closes, and sometimes reopens and closes again: one row
  for each of those by the valuation date.
* Special investigations (`siu_referral`). Each referral (claims._claim_detail draws whether and when) gets an
  investigator employed that day, the signal it was referred for, and, once the file is closed, an outcome that
  agrees with what the claim's features did.
* Claimants (`claimant`, `claim_feature.claimant_id` and `attorney_vendor_id`). The people outside the policy who
  claim against it are the people payments.details already names on their payments; a few of them are the same
  person as a claimant of an earlier claim on another policy (same_people).
* Diagnoses (`claim_feature.diagnosis_code` and `body_part`). An ICD-10-CM code for each injured person, drawn from
  a short list of real codes for the feature's injury type.

Every share, weight and length of time here is ASSUMED unless marked otherwise.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from . import config as C
from . import payments
from .claims import INJURY_TYPES, NO_DAY, SIU_REFERRAL_P
from .refdata import stream

INJURY_COVERAGES = ["BI", "UM", "MED"]

# ------------------------------------------------------------------------------------------- handling history
NEW_CLAIM, DESK_VACANT, DESK_FILLED, SUPERVISOR_CHANGE = "New Claim", "Desk Vacant", "Desk Filled", "Supervisor Change"
TRANSFERRED = "Transferred"      # the file moved to another office's desk (payments.routing: an injury, a total loss)

# ------------------------------------------------------------------------------------------- claimants
REPEAT_CLAIMANT_P = 0.015        # ASSUMED: share of people outside the policy who were a claimant of an earlier claim
REPEAT_REACH_MILES = 10.0        # ASSUMED: the earlier claim is likelier the nearer its ZIP (people crash near home)
REPEAT_MIN_GAP_DAYS = 180        # ASSUMED: the two accidents are at least six months apart (no overlapping injury claims)
CLAIMANT_MIN_AGE = 16            # ASSUMED: claimants are 16 or older at their first loss (payments.CLAIMANT_AGE_BANDS)

# ------------------------------------------------------------------------------------------- special investigations
# Why a claim was referred: one of the signals claims._claim_detail raises the referral probability for, drawn in
# proportion to what each adds there, or none of them (its base rate, SIU_REFERRAL_P). The weights and the 30 days
# are that function's own (ASSUMED there), repeated here because they are not named constants in claims.py: a total
# theft adds 0.07, a report more than 30 days after the loss 0.06, an injury claimed 0.02
SIU_SIGNALS = {"Vehicle Theft": 0.07, "Late Report": 0.06, "Injury Claim": 0.02}
SIU_OTHER = "Other Indicators"
LATE_REPORT_DAYS = 30
# ASSUMED: an investigation runs `min` days plus a log-normal number of days (half are closed within five weeks of
# the referral, nearly all within three months)
SIU_DAYS = dict(min=10, median=25.0, sigma=0.7)
# ASSUMED shares. The outcome agrees with what the claim's features showed on the day the file closes (a later
# feature, payment or reopening does not change a decision already made). Where the claim then stood closed and no
# feature had paid a loss, most files end in a denial or in the claimant dropping the claim, a few of the denials
# going on to the state's attorney; the rest closed unpaid for an ordinary reason (under the deductible, no
# liability). Where some feature had paid and another stood closed unpaid, part of the claim was denied in a share of
# files (SIU_PARTIAL_DENIAL_P). Anything else was cleared.
SIU_UNPAID_OUTCOME = {"Claim Denied": 0.40, "Claim Withdrawn": 0.30, "Referred to Prosecution": 0.06, "No Fraud Found": 0.24}
SIU_PARTIAL_DENIAL_P = 0.30
SIU_CLEARED, SIU_PARTIAL = "No Fraud Found", "Partial Denial"
SIU_UNPAID_ONLY = ["Claim Denied", "Claim Withdrawn", "Referred to Prosecution"]     # only where no feature paid a loss
SIU_CLOSE_AFTER_CLAIM_DAYS = (0, 10)   # ASSUMED: a file is closed this long after the claim stands closed
SIU_MAX_DAYS = 180                     # ASSUMED: no investigation runs longer; one that has found nothing by then is cleared
SIU_MAX_HANDOVERS = 4                  # the most times an open file changes hands (draws kept for each referral)

# ------------------------------------------------------------------------------------------- diagnoses
# ICD-10-CM codes by injury type: (code, body part, weight). Real, billable codes of the injury chapter (S00-T88),
# all for the initial encounter (seventh character A); "?" is the side, 1 for right and 2 for left, each as likely.
# The lists are short and the weights ASSUMED: whiplash and back strains lead soft-tissue claims, as in any auto
# injury book. A fatality carries the injury that caused the death. validate.py holds the same lists, written out.
DIAGNOSES = {
    "Soft Tissue": [
        ("S13.4XXA", "Neck", 28),            # sprain of ligaments of cervical spine (whiplash)
        ("S16.1XXA", "Neck", 14),            # strain of muscle, fascia and tendon at neck level
        ("S39.012A", "Lower Back", 16),      # strain of muscle, fascia and tendon of lower back
        ("S33.5XXA", "Lower Back", 8),       # sprain of ligaments of lumbar spine
        ("S23.3XXA", "Upper Back", 4),       # sprain of ligaments of thoracic spine
        ("S29.012A", "Upper Back", 3),       # strain of muscle and tendon of back wall of thorax
        ("S43.40?A", "Shoulder", 6),         # unspecified sprain of shoulder joint
        ("S46.91?A", "Shoulder", 2),         # strain of unspecified muscle, fascia and tendon at shoulder and upper arm level
        ("S83.9?XA", "Knee", 4),             # sprain of unspecified site of knee
        ("S63.50?A", "Wrist", 3),            # unspecified sprain of wrist
        ("S93.40?A", "Ankle", 2),            # sprain of unspecified ligament of ankle
        ("S20.21?A", "Chest", 5),            # contusion of front wall of thorax (seat belt)
        ("S80.0?XA", "Knee", 3),             # contusion of knee (dashboard)
        ("S40.01?A", "Shoulder", 1),         # contusion of shoulder
        ("S30.0XXA", "Lower Back", 1)],      # contusion of lower back and pelvis
    "Laceration": [
        ("S01.01XA", "Head", 14),            # laceration without foreign body of scalp
        ("S01.81XA", "Head", 22),            # laceration without foreign body of other part of head (forehead, chin)
        ("S01.41?A", "Face", 8),             # laceration without foreign body of cheek and temporomandibular area
        ("S01.511A", "Face", 6),             # laceration without foreign body of lip
        ("S51.81?A", "Forearm", 14),         # laceration without foreign body of forearm
        ("S61.41?A", "Hand", 14),            # laceration without foreign body of hand
        ("S81.81?A", "Lower Leg", 10),       # laceration without foreign body of lower leg
        ("S81.01?A", "Knee", 8),             # laceration without foreign body of knee
        ("S41.11?A", "Upper Arm", 4)],       # laceration without foreign body of upper arm
    "Fracture": [
        ("S42.00?A", "Shoulder", 10),        # fracture of unspecified part of clavicle
        ("S22.3?XA", "Chest", 12),           # fracture of one rib
        ("S22.4?XA", "Chest", 8),            # multiple fractures of ribs
        ("S22.20XA", "Chest", 4),            # unspecified fracture of sternum
        ("S52.50?A", "Forearm", 12),         # unspecified fracture of the lower end of radius
        ("S62.10?A", "Wrist", 5),            # fracture of unspecified carpal bone
        ("S82.20?A", "Lower Leg", 9),        # unspecified fracture of shaft of tibia
        ("S82.6?XA", "Ankle", 8),            # displaced fracture of lateral malleolus of fibula
        ("S72.00?A", "Hip", 5),              # fracture of unspecified part of neck of femur
        ("S72.30?A", "Thigh", 4),            # unspecified fracture of shaft of femur
        ("S32.89XA", "Pelvis", 4),           # fracture of other parts of pelvis
        ("S02.2XXA", "Face", 7),             # fracture of nasal bones
        ("S42.20?A", "Upper Arm", 6),        # unspecified fracture of upper end of humerus
        ("S92.30?A", "Foot", 6)],            # fracture of unspecified metatarsal bone(s)
    "Head or Spinal Injury": [
        ("S06.0X1A", "Head", 12),            # concussion with loss of consciousness of 30 minutes or less
        ("S06.2X1A", "Head", 8),             # diffuse traumatic brain injury with loss of consciousness of 30 minutes or less
        ("S06.5X0A", "Head", 8),             # traumatic subdural hemorrhage without loss of consciousness
        ("S06.6X0A", "Head", 6),             # traumatic subarachnoid hemorrhage without loss of consciousness
        ("S06.330A", "Head", 6),             # contusion and laceration of cerebrum without loss of consciousness
        ("S02.0XXA", "Head", 4),             # fracture of vault of skull
        ("S13.0XXA", "Neck", 14),            # traumatic rupture of cervical intervertebral disc
        ("S33.0XXA", "Lower Back", 14),      # traumatic rupture of lumbar intervertebral disc
        ("S12.9XXA", "Neck", 6),             # fracture of neck, unspecified
        ("S22.009A", "Upper Back", 5),       # unspecified fracture of unspecified thoracic vertebra
        ("S32.009A", "Lower Back", 7),       # unspecified fracture of unspecified lumbar vertebra
        ("S14.109A", "Neck", 4),             # unspecified injury at unspecified level of cervical spinal cord
        ("S24.109A", "Upper Back", 3),       # unspecified injury at unspecified level of thoracic spinal cord
        ("S34.109A", "Lower Back", 3)],      # unspecified injury to unspecified level of lumbar spinal cord
    "Fatality": [
        ("S06.2X7A", "Head", 30),            # diffuse traumatic brain injury, death before regaining consciousness
        ("S06.5X7A", "Head", 15),            # traumatic subdural hemorrhage, death before regaining consciousness
        ("S14.101A", "Neck", 10),            # unspecified injury at C1 level of cervical spinal cord
        ("S25.00XA", "Chest", 12),           # unspecified injury of thoracic aorta
        ("S26.90XA", "Chest", 8),            # unspecified injury of heart
        ("S36.116A", "Abdomen", 7),          # major laceration of liver
        ("T07.XXXA", "Multiple Body Parts", 18)],   # unspecified multiple injuries
}


def _dates(cal, day, none: int = NO_DAY) -> np.ndarray:
    """YYYY-MM-DD for day numbers (which may fall before the start); blank where the day is `none`."""
    day = np.asarray(day, dtype=np.int64)
    out = np.full(len(day), "", dtype=object)
    m = day != none
    out[m] = pd.Series(cal.date(day[m])).dt.strftime("%Y-%m-%d").to_numpy()
    return out


# ------------------------------------------------------------------------------------------- claimants
def outside(f: pd.DataFrame) -> np.ndarray:
    """Which features are claims by someone outside the policy: bodily injury claimants, the owners of the other
    property (property damage liability), and the insured car's occupants claiming uninsured motorist cover who are
    not its listed drivers. The policy's own people (payments.details: the first uninsured motorist claimant, who is
    the driver, and anyone with a listed driver's id) and first-party coverages are not."""
    cvg = f.cvg.to_numpy()
    own = (cvg == "UM") & (f.claimant.to_numpy() == 1)
    if "injured" in f:
        own |= f["injured"].fillna(-1).to_numpy().astype(np.int64) >= 0
    return np.isin(cvg, ["BI", "PD", "UM"]) & ~own


def same_people(cfg: C.Config, ref, feats: pd.DataFrame, claims: pd.DataFrame, claim_zi: np.ndarray) -> np.ndarray:
    """For each person of payments.claimant_person (one per claim), the person they are: themselves, or, for a few
    people outside the policy (REPEAT_CLAIMANT_P), someone who claimed against another policy in an earlier accident
    and now turns up again. The earlier person is drawn among the people outside the policy on claims of another
    policy whose accident was at least REPEAT_MIN_GAP_DAYS earlier, likelier the nearer the two claims' ZIP codes
    (REPEAT_REACH_MILES), never someone killed in the earlier accident, and nobody twice: a person is on at most two
    claims. Nothing is planted with it: the two claims are otherwise unrelated, as a commuter hit twice in five years
    would be, and far enough apart that the first injury is not still being treated when the second happens. The
    share is of all the people outside the policy: those of the data's first six months of accidents have nobody
    earlier to be, so the later ones are a little likelier.

    feats: the reported features; claims: the reported claims in claim_id order (pol, day), with `claim_zi` the ZIP
    index at each loss."""
    f = feats.reset_index(drop=True)
    who = payments.claimant_person(f.claim_id.to_numpy(), f.cvg.to_numpy(), f.claimant.to_numpy())
    n = int(who.max()) + 1 if len(f) else 0
    same = np.arange(n)
    third, died, claim = np.zeros(n, dtype=bool), np.zeros(n, dtype=bool), np.zeros(n, dtype=np.int64)
    third[who[outside(f)]] = True
    # (the owner of property a car ran off the road into, a fence or a wall, is not followed across claims: only people
    # in the traffic, hurt or with a car damaged, turn up again)
    prop = (f.cvg.to_numpy() == "PD") & (claims.peril.to_numpy()[f.claim_id.to_numpy() - 1] == "AF_SV")
    third[who[prop]] = False
    if not third.any():
        return same
    claim[who] = f.claim_id.to_numpy() - 1                   # claims are numbered 1..n in order
    if "injury_type" in f:
        np.logical_or.at(died, who, f.injury_type.to_numpy() == "Fatality")
    pol, day, zi = claims.pol.to_numpy()[claim], claims.day.to_numpy()[claim], np.asarray(claim_zi)[claim]
    R = stream(cfg.seed, "repeat claimants")
    u, pick = R.random(n), R.random(n)
    late = third & (day >= day[third].min() + REPEAT_MIN_GAP_DAYS)       # those with an earlier accident to have been in
    again = np.flatnonzero(late & (u < min(REPEAT_CLAIMANT_P * third.sum() / max(late.sum(), 1), 1.0)))
    again = again[np.lexsort((again, day[again]))]           # in the order the accidents happened
    free = third & ~died                                     # who can turn up again
    free[again] = False                                      # (someone who is a repeat is not repeated in turn)
    lat, lon = ref.zips.lat.to_numpy(), ref.zips.lon.to_numpy()
    for i in again:
        cand = np.flatnonzero(free & (day <= day[i] - REPEAT_MIN_GAP_DAYS) & (pol != pol[i]))
        if len(cand) == 0:
            continue
        miles = 69 * np.hypot(lat[zi[cand]] - lat[zi[i]], (lon[zi[cand]] - lon[zi[i]]) * 0.745)
        cw = np.cumsum(np.exp(-miles / REPEAT_REACH_MILES) + 1e-12)
        j = cand[min(int(np.searchsorted(cw, pick[i] * cw[-1], side="right")), len(cand) - 1)]
        same[i], free[j] = j, False
    return same


def claimants(cfg: C.Config, cal, ref, f: pd.DataFrame, claims: pd.DataFrame, person: np.ndarray,
              people: pd.DataFrame) -> tuple[pd.DataFrame, np.ndarray]:
    """The people outside the policy as a table, and each feature's row in it (-1 on the other features).

    person: each feature's person (payments.claimant_person); people: by person, the name, sex, birth year and ZIP
    index payments.details printed their payments with, and `same`, the person they are (same_people). One row per
    distinct person, in the order their first feature was opened. The date of birth is a day of the birth year the
    first name was drawn for, 16 or more years before the person's first accident here (CLAIMANT_MIN_AGE)."""
    third = outside(f)
    ident = people.same.to_numpy()[person]                   # the person each feature's claimant is
    key = ident[third]
    opened = pd.Series(f.open_day.to_numpy()[third]).groupby(key).min()
    loss = pd.Series(claims.day.to_numpy()[f.claim_id.to_numpy()[third] - 1]).groupby(key).min()
    ids = opened.index.to_numpy()
    order = np.lexsort((ids, opened.to_numpy()))
    ids, first_loss = ids[order], loss.to_numpy()[order].astype(np.int64)
    p = people.iloc[ids]
    u = stream(cfg.seed, "claimants").random(len(people))[ids]
    year = p.born.to_numpy().astype(np.int64)
    jan1 = (year - 1970).astype("M8[Y]").astype("M8[D]")
    days_in_year = ((year - 1969).astype("M8[Y]").astype("M8[D]") - jan1).astype(np.int64)
    latest = (pd.DatetimeIndex(cal.date(first_loss)) - pd.DateOffset(years=CLAIMANT_MIN_AGE)).to_numpy().astype("M8[D]")
    room = np.clip((latest - jan1).astype(np.int64), 0, days_in_year - 1) + 1
    born = jan1 + np.floor(u * room).astype(np.int64).astype("timedelta64[D]")
    table = pd.DataFrame({
        "claimant_id": np.arange(1, len(ids) + 1), "first_name": p.first_name.to_numpy(), "last_name": p.last_name.to_numpy(),
        "gender": np.where(p.male.to_numpy(), "M", "F"),
        "date_of_birth": pd.Series(born).dt.strftime("%Y-%m-%d").to_numpy() if len(ids) else np.array([], dtype=object),
        "zip_code": ref.zips.zip.to_numpy()[p.zi.to_numpy()]})
    row = pd.Series(np.arange(len(ids)), index=ids).reindex(ident).to_numpy()
    return table, np.where(third, np.nan_to_num(row, nan=-1), -1).astype(np.int64)


def attorney_firms(cfg: C.Config, ref, f: pd.DataFrame, person: np.ndarray, firm: np.ndarray, vend: pd.DataFrame,
                   zi: np.ndarray) -> np.ndarray:
    """The law firm (vendor index) representing the person on each feature, -1 where they are not represented (as
    known at the valuation date). On injury liability and uninsured motorist features it is the firm payments.details
    names on the joint payments (`firm`). Medical payments are never paid jointly, so a represented medical payments
    feature has none there: it takes the firm acting for the same person on the claim's uninsured motorist feature,
    or one picked as the others are (by size) from this module's own stream. zi: each feature's ZIP index."""
    represented = f.attorney.to_numpy().astype(bool)
    firm = np.asarray(firm).copy()
    need = represented & (firm < 0)
    if need.any():
        have = firm >= 0
        known = pd.Series(firm[have]).groupby(person[have]).first()
        firm[need] = known.reindex(person[need]).fillna(-1).to_numpy().astype(np.int64)
        need = represented & (firm < 0)
        firm[need] = payments._pick_vendor(vend, "Plaintiff Law Firm", zi[need], ref, stream(cfg.seed, "attorney firms"))
    return np.where(represented, firm, -1)


# ------------------------------------------------------------------------------------------- diagnoses
def _expand(code: str) -> list[str]:
    """A code pattern's codes: itself, or its right and left sides."""
    return [code.replace("?", "1"), code.replace("?", "2")] if "?" in code else [code]


def diagnosis_codes() -> dict[str, dict[str, str]]:
    """Every code this module can assign, by injury type: {injury type: {code: body part}}."""
    return {kind: {c: part for pattern, part, _ in rows for c in _expand(pattern)} for kind, rows in DIAGNOSES.items()}


def diagnoses(cfg: C.Config, f: pd.DataFrame, person: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """(ICD-10-CM code, body part) for each feature: on injury and medical payments features the injured person's
    diagnosis, blank elsewhere. One diagnosis per person per claim, drawn from DIAGNOSES for their injury type; where
    someone's medical payments and uninsured motorist features carry different types (each is coded from its own
    damages), from the more severe one."""
    n = len(f)
    code, part = np.full(n, "", dtype=object), np.full(n, "", dtype=object)
    injury = np.isin(f.cvg.to_numpy(), INJURY_COVERAGES) & (f.injury_type.to_numpy() != "")
    if not injury.any():
        return code, part
    rank = pd.Series(f.injury_type.to_numpy()[injury]).map({k: i for i, k in enumerate(INJURY_TYPES)}).to_numpy()
    worst = pd.Series(rank).groupby(person[injury]).max()            # by person, in person order
    R = stream(cfg.seed, "diagnosis codes")
    u, left = R.random(len(worst)), R.random(len(worst)) < 0.5
    p_code, p_part = np.empty(len(worst), dtype=object), np.empty(len(worst), dtype=object)
    for i, kind in enumerate(INJURY_TYPES):
        m = np.flatnonzero(worst.to_numpy() == i)
        rows = DIAGNOSES[kind]
        cw = np.cumsum([w for _, _, w in rows], dtype=float)
        k = np.minimum(np.searchsorted(cw, u[m] * cw[-1], side="right"), len(rows) - 1)
        p_code[m] = [rows[j][0].replace("?", "2" if side else "1") for j, side in zip(k, left[m])]
        p_part[m] = [rows[j][1] for j in k]
    at = pd.Series(np.arange(len(worst)), index=worst.index).reindex(person[injury]).to_numpy()
    code[injury], part[injury] = p_code[at], p_part[at]
    return code, part


# ------------------------------------------------------------------------------------------- handling history
def assignments(cal, roster: payments.Roster, desk: np.ndarray, office: np.ndarray, report_day: np.ndarray,
                close_day: np.ndarray, moves: pd.DataFrame = None) -> pd.DataFrame:
    """Who held each claim and when, from the desk roster: columns claim (index), emp, start, end, reason, in the
    order the assignments were made.

    desk, office: each claim's desk and office on its report day; report_day: its first notice; close_day: its close,
    beyond the valuation date while it is open; moves: its transfers to another office (payments.routing), rows of
    (claim, day, desk, office), none if not given. A claim's file follows its desk from the report to the close (or the
    valuation date): the first row is whoever works the desk's files on the report day (NEW_CLAIM), and a new row
    starts on each day the roster names someone else: the supervisor or the claims manager covering once the adjuster
    has left (DESK_VACANT), the adjuster hired to the desk (DESK_FILLED), or another supervisor or manager covering a
    desk still empty (SUPERVISOR_CHANGE). On the day of a transfer the file goes to whoever works its new desk's files
    (TRANSFERRED), and follows that desk from then on. A row ends (`end`) the day the next begins; the last ends on the
    close day, or is still running (NO_DAY) at the valuation date. A claim closed for a time and reopened by a later
    feature stays with its desk throughout (unless the feature moves it)."""
    V = cal.valuation_day
    report, close = np.asarray(report_day, dtype=np.int64), np.asarray(close_day, dtype=np.int64)
    n = len(report)
    cols = ["claim", "emp", "start", "end", "reason"]
    if n == 0:
        return pd.DataFrame({c: np.array([], dtype=object if c == "reason" else np.int64) for c in cols})
    last = np.minimum(close, V)
    # the claim's legs, one per desk it is at: (claim, first day, last day, desk, office, whether it came by transfer)
    mv = moves if moves is not None and len(moves) else pd.DataFrame(dict(claim=[], day=[], desk=[], office=[]), dtype=np.int64)
    legs = pd.DataFrame(dict(claim=np.r_[np.arange(n), mv.claim.to_numpy()], a=np.r_[report, mv.day.to_numpy()],
                             desk=np.r_[np.asarray(desk, dtype=np.int64), mv.desk.to_numpy()],
                             office=np.r_[np.asarray(office, dtype=np.int64), mv.office.to_numpy()],
                             moved=np.r_[np.zeros(n, dtype=bool), np.ones(len(mv), dtype=bool)]))
    legs = legs.astype({"claim": np.int64, "a": np.int64, "desk": np.int64, "office": np.int64})
    legs = legs.sort_values(["claim", "a"], kind="stable").reset_index(drop=True)
    lc = legs.claim.to_numpy()
    more = np.r_[lc[1:] == lc[:-1], False]                              # another leg of the claim follows
    nxt = np.where(more, np.r_[legs.a.to_numpy()[1:], 0], -1)           # the day it begins
    b = np.where(more, nxt - 1, last[lc])
    ld, lo_ = legs.desk.to_numpy(), legs.a.to_numpy()
    lo = int(lo_.min())
    days = np.arange(lo, V + 1)
    width = len(days) + 1
    # each desk's handlers day by day, as runs: (first day, employee, whether they hold the desk itself)
    s_key, s_start, s_emp, s_own = [], [], [], []
    used, at = np.unique(ld, return_index=True)                         # (a desk is in one office)
    for d, o in zip(used.tolist(), legs.office.to_numpy()[at].tolist()):
        h = roster.handler(np.full(len(days), d), np.full(len(days), o), days)
        own = roster.holder(np.full(len(days), d), days) >= 0
        # (a day the roster names nobody, a gap between two claims managers with every desk below empty, changes nothing)
        h = pd.Series(h).where(h >= 0).ffill().bfill().fillna(-1).to_numpy().astype(np.int64)
        first = np.flatnonzero(np.r_[True, h[1:] != h[:-1]])
        s_key.append(d * width + first)
        s_start.append(days[first]), s_emp.append(h[first]), s_own.append(own[first])
    s_key, s_start, s_emp, s_own = (np.concatenate(x) for x in (s_key, s_start, s_emp, s_own))
    base = ld * width
    k0 = np.searchsorted(s_key, base + (lo_ - lo), side="right") - 1
    k1 = np.searchsorted(s_key, base + (b - lo), side="right") - 1
    count = k1 - k0 + 1
    g = np.repeat(np.arange(len(legs)), count)                          # each row's leg
    j = np.arange(len(g)) - np.repeat(np.cumsum(count) - count, count)
    seg = k0[g] + j
    c = lc[g]
    first_row, last_row = j == 0, j == count[g] - 1
    start = np.where(first_row, lo_[g], s_start[seg])
    end = np.where(last_row, np.where(more[g], nxt[g], np.where(close[c] <= V, close[c], NO_DAY)),
                   s_start[np.minimum(seg + 1, len(s_start) - 1)])
    reason = np.where(first_row, np.where(legs.moved.to_numpy()[g], TRANSFERRED, NEW_CLAIM),
                      np.where(s_own[seg], DESK_FILLED, np.where(s_own[np.maximum(seg - 1, 0)], DESK_VACANT, SUPERVISOR_CHANGE)))
    out = pd.DataFrame(dict(claim=c, emp=s_emp[seg], start=start, end=end, reason=reason))
    return out.sort_values(["start", "claim"], kind="stable").reset_index(drop=True)[cols]


# ------------------------------------------------------------------------------------------- status history
def status_history(cal, f: pd.DataFrame) -> pd.DataFrame:
    """Every status change of each feature by the valuation date, in date order: columns feature (row of f), day,
    status. A feature is opened, closed (its first close), and, when it reopens for a supplement, reopened and closed
    again; a change after the valuation date is not yet known."""
    V = cal.valuation_day
    opened, closed = f.open_day.to_numpy(), f.close_day.to_numpy()
    back, again = f.reopen_day.to_numpy(), f.final_close_day.to_numpy()
    reopened = (back > NO_DAY) & (back <= V)
    i = np.arange(len(f))
    parts = [pd.DataFrame(dict(feature=i[m], day=day[m], status=status, step=step))
             for step, (m, day, status) in enumerate(((opened <= V, opened, "Open"), (closed <= V, closed, "Closed"),
                                                      (reopened, back, "Reopened"), (reopened & (again <= V), again, "Closed")))]
    out = pd.concat(parts, ignore_index=True).astype({"feature": np.int64, "day": np.int64})
    return out.sort_values(["day", "feature", "step"], kind="stable").reset_index(drop=True)[["feature", "day", "status"]]


# ------------------------------------------------------------------------------------------- special investigations
def _siu_holder(cal, emp: pd.DataFrame, day: int, until: int, u: float, u_hand: np.ndarray, never: int) -> int:
    """Who holds a special investigations file referred on `day` when it closes (or at the valuation date): `until`.
    Taken on the referral day by an SIU investigator at work that day and the next business day (someone on their
    last day takes no new file), at random (u); the claims manager, to whom the unit reports, while both SIU desks are
    vacant. A holder who leaves before `until` hands the file over on their last working day, chosen the same way
    (u_hand, one draw a handover). Each choice uses only who is at work that day."""
    def pick(t: int, x: float) -> tuple[int, int]:
        nxt = int(cal.next_business(t + 1))
        for title in ("SIU Investigator", "Claims Manager"):
            pool = emp[emp.title == title].sort_values("emp", kind="stable")
            s, e = pool.start.to_numpy(), np.where(pool.end.to_numpy() < 0, never, pool.end.to_numpy())
            on = np.flatnonzero((s <= t) & (nxt < e))
            if len(on):
                j = on[min(int(np.floor(x * len(on))), len(on) - 1)]
                return int(pool.emp.to_numpy()[j]), int(e[j])
        # (no manager at work on both days: the manager changed that day; the one of the day)
        mgr = emp[emp.title == "Claims Manager"].sort_values("start", kind="stable")
        j = int(np.clip(np.searchsorted(mgr.start.to_numpy(), t, side="right") - 1, 0, len(mgr) - 1))
        return int(mgr.emp.to_numpy()[j]), never
    who, leaves = pick(day, u)
    for k in range(len(u_hand)):
        last = int(cal.prev_business(leaves - 1)) if leaves < never else never
        if last >= until:
            break
        who, leaves = pick(max(last, day), u_hand[k])
    return who


def siu_files(cfg: C.Config, cal, emp: pd.DataFrame, claims: pd.DataFrame, f: pd.DataFrame, claim_open: np.ndarray,
              claim_close: np.ndarray) -> pd.DataFrame:
    """The special investigations unit's file on each referred claim: columns claim (index), day (the referral),
    emp (the investigator), reason, closed (NO_DAY while open) and outcome ("" while open), in referral order.

    claims: the reported claims in claim_id order (siu_day, peril, day, report_day); f: their features (claim_id,
    cvg, open_day, close_day: the first close, reopen_day and final_close_day (NO_DAY or later when there is none),
    paid_day: the first day it paid a loss, NO_DAY... or later when it has not); claim_open, claim_close: kept for
    the callers (the files read the features' own dates).

    Reason: one of the signals present on the claim at the referral (SIU_SIGNALS), or none of them (SIU_OTHER).
    When the file closes, each decided on what has happened by then (nothing after the valuation date is known): the
    first of
    - the claim standing closed, paid or not: the file closes a few days later (SIU_CLOSE_AFTER_CLAIM_DAYS), if the
      claim still stands closed then;
    - the end of the investigation (SIU_DAYS), if a loss has been paid by then;
    - otherwise, the day of the claim's first loss payment: the payment was held while the claim was investigated,
      and is made the day the file is cleared (never before it);
    - SIU_MAX_DAYS after the referral, the longest an investigation runs: one that has found nothing by then is
      cleared, while the claim goes on being adjusted.
    Always on a business day after the referral, and only by the valuation date (otherwise the file is open and has
    no outcome yet). Outcome, from the features as they stood on the day the file closed: a claim standing closed
    with nothing paid gets one of SIU_UNPAID_OUTCOME; one where a feature had paid and another stood closed unpaid
    is partly denied in SIU_PARTIAL_DENIAL_P of files; the rest are cleared (SIU_CLEARED). A decision made stays as
    it was when later features, payments or days are added.
    Investigator: one of the SIU investigators at work on the referral day and the next business day (someone on
    their last day takes no new file), at random: when they will leave, and when the file will close, are not known
    then. While both SIU desks are vacant the claims manager, to whom the unit reports, takes the file. One who
    leaves while the file is open hands it over on their last working day, to someone chosen the same way that day
    (_siu_holder); the file shows its holder when it closed, or at the valuation date for an open one.

    The random draws are one row per referral, so adding referrals after the others leaves theirs as they were."""
    V = cal.valuation_day
    at = np.flatnonzero(claims.siu_day.to_numpy() > NO_DAY)
    n = len(at)
    r = claims.siu_day.to_numpy()[at].astype(np.int64)
    U = stream(cfg.seed, "special investigations").random((n, 8))
    U_hand = stream(cfg.seed, "special investigations: handovers").random((n, SIU_MAX_HANDOVERS))
    u_reason, u_outcome, u_partial, u_who, u_day = U[:, 0], U[:, 1], U[:, 2], U[:, 3], U[:, 4]
    z = np.sqrt(-2 * np.log(1 - U[:, 5])) * np.cos(2 * np.pi * U[:, 6])           # a standard normal draw
    length = SIU_DAYS["min"] + np.floor(SIU_DAYS["median"] * np.exp(SIU_DAYS["sigma"] * z)).astype(np.int64)
    lo, hi = SIU_CLOSE_AFTER_CLAIM_DAYS
    after = lo + np.floor(U[:, 7] * (hi - lo + 1)).astype(np.int64)

    # ---- why: the signals the adjuster had seen by the referral
    nC = len(claims)
    ci = f.claim_id.to_numpy() - 1                           # claims are numbered 1..n in order
    hurt = np.isin(f.cvg.to_numpy(), INJURY_COVERAGES) & (f.open_day.to_numpy() <= claims.siu_day.to_numpy()[ci])
    injury = np.bincount(ci[hurt], minlength=nC)[at] > 0
    theft = claims.peril.to_numpy()[at] == "THEFT_TOTAL"
    late = (claims.report_day.to_numpy() - claims.day.to_numpy())[at] > LATE_REPORT_DAYS
    w = np.column_stack([theft * SIU_SIGNALS["Vehicle Theft"], late * SIU_SIGNALS["Late Report"],
                         injury * SIU_SIGNALS["Injury Claim"], np.full(n, SIU_REFERRAL_P)])
    cw = np.cumsum(w, axis=1)
    reason = np.array(list(SIU_SIGNALS) + [SIU_OTHER], dtype=object)[
        (u_reason[:, None] * cw[:, -1:] >= cw).sum(axis=1).clip(0, w.shape[1] - 1)]

    # ---- the features' dated record, as far as the valuation date shows it
    never = np.iinfo(np.int64).max // 4
    seen = lambda col: np.where((np.asarray(col) > NO_DAY) & (np.asarray(col) <= V), np.asarray(col), never).astype(np.int64)
    od, c1, ro, c2, pd_ = (seen(f[c].to_numpy()) for c in ("open_day", "close_day", "reopen_day", "final_close_day", "paid_day"))
    order = np.argsort(ci, kind="stable")
    bounds = np.searchsorted(ci[order], np.r_[at, at + 1].reshape(2, -1))

    def state(rows, t):
        """On day t: (the claim stands closed with no loss paid, a loss has been paid, a feature stands closed unpaid)."""
        opened = od[rows] <= t
        shut = (c1[rows] <= t) & ~((ro[rows] <= t) & (c2[rows] > t))
        paid = pd_[rows] <= t
        return opened.any() and bool(shut[opened].all()) and not paid.any(), bool(paid.any()), bool((opened & shut & ~paid).any())

    def stands_closed(rows, t) -> bool:
        """On day t every feature opened by then stands closed."""
        opened = od[rows] <= t
        shut = (c1[rows] <= t) & ~((ro[rows] <= t) & (c2[rows] > t))
        return bool(opened.any() and shut[opened].all())

    # ---- when the file closes: the first of a few days after the claim stands closed (paid or not), the end of the
    # investigation once a loss has been paid, the day of the claim's first loss payment (never before it: the payment
    # waits for the file to be cleared, and clears it), and the longest an investigation runs (SIU_MAX_DAYS). Each is
    # decided on what has happened by then, so a later payment or feature never moves a close already made
    inv_end = cal.spread_business(r + length, u_day)
    longest = cal.spread_business(r + SIU_MAX_DAYS, u_day)
    plan = np.full(n, never, dtype=np.int64)
    for i in range(n):
        rows = order[bounds[0, i]:bounds[1, i]]
        first_pay = pd_[rows].min() if len(rows) else never
        e2 = inv_end[i] if first_pay <= inv_end[i] else (int(cal.next_business(first_pay)) if first_pay < never else never)
        e2 = min(e2, int(longest[i]))
        days = np.unique(np.r_[r[i], c1[rows], c2[rows]])
        for t in days[(days >= r[i]) & (days < e2)]:
            if stands_closed(rows, t):
                u = int(cal.spread_business(max(t + after[i], r[i] + 1), u_day[i]))
                if u < e2 and stands_closed(rows, u):
                    e2 = u
                    break
        plan[i] = e2

    # ---- who: an investigator at work that day, at random; nothing about how long the file or the investigator will
    # last is known then. An investigator who leaves while the file is open hands it over on their last working day,
    # the same way, and the file shows whoever holds it when it closes (or at the valuation date)
    closed = plan
    who = np.array([_siu_holder(cal, emp, int(r[i]), int(min(closed[i], V)), u_who[i], U_hand[i], never)
                    for i in range(n)], dtype=np.int64).reshape(n)
    done = closed <= V
    # ---- how it ended: from the claim as it stood the day the file closed
    names, cuts = np.array(list(SIU_UNPAID_OUTCOME), dtype=object), np.cumsum(list(SIU_UNPAID_OUTCOME.values()))
    outcome = np.full(n, "", dtype=object)
    for i in np.flatnonzero(done):
        unpaid, paid, denied_part = state(order[bounds[0, i]:bounds[1, i]], closed[i])
        outcome[i] = (names[min(np.searchsorted(cuts, u_outcome[i], side="right"), len(names) - 1)] if unpaid
                      else SIU_PARTIAL if paid and denied_part and u_partial[i] < SIU_PARTIAL_DENIAL_P else SIU_CLEARED)
    out = pd.DataFrame(dict(claim=at, day=r, emp=who, reason=reason, closed=np.where(done, closed, NO_DAY),
                            outcome=outcome))
    return out.sort_values(["day", "claim"], kind="stable").reset_index(drop=True)


# ------------------------------------------------------------------------------------------- the tables
def build(cfg: C.Config, cal, ref, feature_table: pd.DataFrame, feats: pd.DataFrame, claims: pd.DataFrame,
          claim_open: np.ndarray, claim_close: np.ndarray, office: np.ndarray, claim_zi: np.ndarray, emp: pd.DataFrame,
          desks: pd.DataFrame, vend: pd.DataFrame, files: dict) -> dict:
    """The claim-file tables, and `claim_feature` with its claimant, attorney and diagnosis columns.

    feature_table: the claim_feature table, one row per row of `feats` (the reported features) in the same order;
    claims: the reported claims in claim_id order, with `claim_open`, `claim_close` (the day the claim closed),
    `office` (the office it was routed to on its report day: payments.routing) and `claim_zi` (ZIP index at the loss)
    aligned to them; emp, desks, vend: payments.employees and payments.vendors; files: what payments.details hands
    over (each claim's desk on its report day and its transfers, each feature's person and law firm, the people).
    Identifiers are the tables' own row numbers, as everywhere in tables.build."""
    f = feats.reset_index(drop=True)
    V = cal.valuation_day
    person, people = files["person"], files["people"]
    claim_open, claim_close = np.asarray(claim_open, dtype=bool), np.asarray(claim_close, dtype=np.int64)
    key = lambda x: pd.array(np.where(x >= 0, x + 1, pd.NA), dtype="Int64")
    T = {}

    claimant, row = claimants(cfg, cal, ref, f, claims, person, people)
    firm = attorney_firms(cfg, ref, f, person, files["firm"], vend, np.asarray(claim_zi)[f.claim_id.to_numpy() - 1])
    code, part = diagnoses(cfg, f, person)
    ft = feature_table.copy()
    ft.insert(ft.columns.get_loc("injured_driver_id") + 1, "claimant_id", key(row))
    ft.insert(ft.columns.get_loc("injury_type") + 1, "diagnosis_code", code)
    ft.insert(ft.columns.get_loc("diagnosis_code") + 1, "body_part", part)
    ft.insert(ft.columns.get_loc("attorney_date") + 1, "attorney_vendor_id", key(firm))
    T["claim_feature"], T["claimant"] = ft, claimant

    a = assignments(cal, payments.Roster(emp, desks), files["desk"], office, claims.report_day.to_numpy(),
                    np.where(claim_open, V + 1, claim_close), files.get("moves"))
    T["claim_assignment"] = pd.DataFrame({
        "assignment_id": np.arange(1, len(a) + 1), "claim_id": claims.claim_id.to_numpy()[a.claim.to_numpy()],
        "employee_id": a.emp.to_numpy() + 1, "assigned_date": _dates(cal, a.start), "end_date": _dates(cal, a.end),
        "reason": a.reason.to_numpy()})

    h = status_history(cal, f)
    T["claim_status_history"] = pd.DataFrame({
        "status_id": np.arange(1, len(h) + 1), "claim_feature_id": f.feature_id.to_numpy()[h.feature.to_numpy()],
        "claim_id": f.claim_id.to_numpy()[h.feature.to_numpy()], "status_date": _dates(cal, h.day),
        "status": h.status.to_numpy()})

    s = siu_files(cfg, cal, emp, claims, f, claim_open, claim_close)
    T["siu_referral"] = pd.DataFrame({
        "siu_referral_id": np.arange(1, len(s) + 1), "claim_id": claims.claim_id.to_numpy()[s.claim.to_numpy()],
        "referral_date": _dates(cal, s.day), "investigator_employee_id": s.emp.to_numpy() + 1,
        "referral_reason": s.reason.to_numpy(), "closed_date": _dates(cal, s.closed), "outcome": s.outcome.to_numpy()})
    return T
