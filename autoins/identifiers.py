"""Identifiers as an insurer's systems issue them.

Two things happen here, after every table is built:

* Business keys. A policy gets a policy number (a serial issued in the order policies were written, the
  underwriting company's code and two check digits), a quote a quote number, a claim a claim number (report
  year and a sequence) and each of its features a suffix, a vehicle a 17-character VIN with a valid check
  digit and a unit number on its policy, a driver a driver number and a masked licence number, an agency a
  producer code. Serial numbers have gaps: this extract is the Chicago-area part of a regional carrier, and
  the rest of the company draws numbers from the same counters. A vehicle also has an Illinois licence plate
  (license_plates, called by tables.build, which knows when each car was bought).

* Surrogate keys. The integer ..._id columns are renumbered in the order the records were created (a policy
  by the day it was written, a term by the day it was issued (new business when bound, a renewal when it takes
  effect: until then it is an offer), a driver or vehicle by the day it joined, an exposure row by the day it was
  rated or, for a renewal's, issued, a claim feature by the day it was opened), as an auto-increment key
  would be. The simulation builds its records in another order (the opening book first, then one pass per
  term), and that order must not show in the data.

* Key counters (surrogate_keys, run last). An integer key is the auto-increment counter of the system that
  creates the record, shared by the whole company, so it does not start at 1. The company was founded in 2000
  and its systems went live over the years (KEY_SYSTEMS, ASSUMED); each counter runs from its go-live. Between
  two records of this book the rest of the company creates records of its own, as many as its size implies
  (this book's share of new policies, against the SERIALS_PER_DAY the company issues, and the company's growth
  since 2000), so keys have gaps that track time. Records created before a system went live were migrated into
  it that day, in their original order. Reference tables (ZIP codes, the vehicle catalogue, the three companies,
  the claim offices, the chart of accounts) keep their own codes.

Everything is fictional. VINs keep the catalogue's made-up manufacturer prefix (position 1 is "0", which no
real manufacturer uses); licence numbers are masked and are NOT computed the way Illinois computes real ones
(from the name, birth date and sex), so no synthetic driver carries a real person's number. Plate numbers follow
Illinois' passenger formats but are drawn from a made-up sequence: any match with a real plate is chance.
"""
from __future__ import annotations

import re
import zlib

import numpy as np
import pandas as pd

from . import config as C
from . import schema
from .refdata import stream

COMPANY_CODE = ["LFP", "LFM", "PPC"]             # Lakefront Preferred, Lakefront Mutual, Prairie Path Casualty
NAIC_STYLE_CODE = [98412, 98413, 98427]          # fictional five-digit company codes, in the NAIC's format
SERIAL_START, SERIALS_PER_DAY = 100_000, 60.0    # policy serials the whole company issues, of which this book is part
VIN_VALUE = {**{str(d): d for d in range(10)},
             **dict(zip("ABCDEFGH", range(1, 9))), **dict(zip("JKLMN", range(1, 6))), "P": 7, "R": 9,
             **dict(zip("STUVWXYZ", range(2, 10)))}
VIN_WEIGHT = np.array([8, 7, 6, 5, 4, 3, 2, 10, 0, 9, 8, 7, 6, 5, 4, 3, 2])
PLANT_CODES = "ABCDEFGHJKLMNPRSTUVWXYZ"
# Licence plates, in Illinois' standard passenger formats: the current series, two letters and five digits
# (`AB 12345`, issued since the 2017 plate design), and the one before it, a letter and six digits (`A12 3456`).
# The formats are Illinois'; everything else is ASSUMED: each series is issued in order from the day it began
# (PLATE_SERIES: older series or not -> first day, numbers in the series), PLATES_PER_DAY numbers a day statewide,
# so a plate number rises with the day the plate was issued, with gaps for the state's other cars. A car's plate
# was issued the day its household bought it. Illinois has been replacing its older plates since 2017: a car bought
# before then still carries its older-series plate with probability PLATE_KEPT_OLDER_P, and otherwise was given a
# current-series one some day from 2017 to PLATE_REPLACED_BY.
PLATE_SERIES = {False: ("2017-01-01", 26 ** 2 * 100_000), True: ("2006-01-01", 26 * 1_000_000)}
PLATES_PER_DAY = 4_000.0
PLATE_KEPT_OLDER_P = 0.40
PLATE_REPLACED_BY = "2021-12-31"
PLATE_FORMAT = re.compile(r"[A-Z]{2} \d{5}|[A-Z]\d{2} \d{4}")


# table: (the column dating each record's creation, the day the system that keys it went live). ASSUMED history:
# the policy, agency, ledger and personnel systems date from the founding; billing was replaced in 2008 and claims
# in 2012; comparative-rater and online quoting came in 2014, the correspondence system in 2016 and the telematics
# program in 2018.
KEY_SYSTEMS = {
    "policy": ("written", C.FOUNDED), "policy_term": ("issued", C.FOUNDED), "driver": ("added_date", C.FOUNDED),
    "insured_vehicle": ("added_date", C.FOUNDED), "exposure": ("issued", C.FOUNDED),
    "premium_transaction": ("processed_date", C.FOUNDED), "renewal_offer": ("offer_date", C.FOUNDED),
    "driver_incident": ("known_date", C.FOUNDED), "agency": ("appointment_date", C.FOUNDED),
    "producer": ("start_date", C.FOUNDED), "agency_statement": ("statement_month", C.FOUNDED),
    "gl_journal": ("posting_date", C.FOUNDED), "employee": ("hire_date", C.FOUNDED),
    "billing_invoice": ("issue_date", "2008-07-01"), "billing_receipt": ("receipt_date", "2008-07-01"),
    "claim": ("report_date", "2012-10-01"), "claim_feature": ("open_date", "2012-10-01"),
    "claim_payment": ("payment_date", "2012-10-01"), "claim_reserve_transaction": ("transaction_date", "2012-10-01"),
    "vendor": (None, "2012-10-01"), "quote": ("quote_date", "2014-03-01"), "customer_contact": ("contact_date", "2016-01-01"),
    "telematics_enrollment": ("enrollment_date", "2018-04-01"), "telematics_score": ("period_end_date", "2018-04-01"),
    # (last, so that the counters of the tables above draw what they drew before this table existed; a policy's first
    # row is made the day the policy is written, not on from_date: _assigned)
    "policy_producer_history": ("from_date", C.FOUNDED),
    # the claim files (claim_files.py), keyed by the claims system. Listed last, so that the counters above draw the
    # same numbers as before these tables existed. A claimant's record is set up when their first feature is opened
    "claim_assignment": ("assigned_date", "2012-10-01"), "claim_status_history": ("status_date", "2012-10-01"),
    "siu_referral": ("referral_date", "2012-10-01"), "claimant": (None, "2012-10-01"),
}


# ------------------------------------------------------------------------------------------- check digits
def mod97_check(serial: np.ndarray, code: list[str]) -> np.ndarray:
    """Two check digits for serial + company code, as an IBAN's are (ISO 7064 MOD 97-10): the letters count as
    A = 10 ... Z = 35, and the digits are chosen so that the whole number, check digits last, leaves 1 when
    divided by 97."""
    letters = np.array([int("".join(str(ord(ch) - 55) for ch in c)) for c in code], dtype=np.int64)
    width = np.array([10 ** len(str(x)) for x in letters], dtype=np.int64)
    return 98 - (np.asarray(serial, dtype=np.int64) * width + letters) * 100 % 97


def policy_number_is_valid(number: str) -> bool:
    """Check a policy number of the form 0830512-LFM-47."""
    serial, code, check = number.split("-")
    return int(serial + "".join(str(ord(ch) - 55) for ch in code) + check) % 97 == 1


def vin_check_digit(vin17) -> np.ndarray:
    """The check digit (position 9) of each 17-character VIN: the weighted sum of its characters' values,
    modulo 11, with 10 written X (49 CFR 565)."""
    chars = np.array([list(v) for v in vin17])
    lut = np.zeros(128, dtype=np.int64)
    for ch, val in VIN_VALUE.items():
        lut[ord(ch)] = val
    values = lut[chars.view(np.uint32).reshape(chars.shape)]
    r = (values * VIN_WEIGHT).sum(axis=1) % 11
    return np.where(r == 10, "X", r.astype(str))


def full_vins(patterns: np.ndarray, makes: np.ndarray, group: np.ndarray, rng: np.random.Generator) -> np.ndarray:
    """A 17-character VIN for each vehicle from its catalogue pattern (positions 1-8, a masked check digit, the
    model-year code): a plant letter from the make, a six-digit serial unique within the model year, and the
    check digit computed last. `group` is the vehicle's catalogue row."""
    n = len(patterns)
    plant = np.array([PLANT_CODES[zlib.crc32(m.encode()) % len(PLANT_CODES)] for m in pd.unique(makes)])
    plant = pd.Series(plant, index=pd.unique(makes)).reindex(makes).to_numpy()
    order = np.lexsort((rng.random(n), group))
    seq = np.empty(n, dtype=np.int64)
    seq[order] = pd.Series(group[order]).groupby(group[order]).cumcount().to_numpy()
    start = pd.Series(rng.integers(0, 900_000, len(pd.unique(group))), index=pd.unique(group)).reindex(group).to_numpy()
    serial = 100_000 + (start + seq * 7_919) % 900_000            # 7,919 is prime: no repeats within a model year
    body = np.char.add(np.char.add(np.char.replace(patterns.astype(str), "*", "0"), plant.astype(str)), serial.astype(str))
    check = vin_check_digit(body)
    return np.char.add(np.char.add(np.array([b[:8] for b in body]), check), np.array([b[9:] for b in body]))


def plate_text(serial: int, older: bool = False) -> str:
    """The plate with this number in its series' sequence: `AB 12345` in the current series (the letters turn over
    every 100,000 plates), `A12 3456` in the older one (the letter every million). One number, one plate."""
    serial = int(serial) % PLATE_SERIES[bool(older)][1]
    letter = lambda k: chr(65 + k)
    if older:
        return f"{letter(serial // 1_000_000)}{serial // 10_000 % 100:02d} {serial % 10_000:04d}"
    return f"{letter(serial // 2_600_000)}{letter(serial // 100_000 % 26)} {serial % 100_000:05d}"


def plate_is_valid(plate: str) -> bool:
    """Whether a plate is in one of the two Illinois passenger formats used here: `AB 12345` or `A12 3456`."""
    return PLATE_FORMAT.fullmatch(str(plate)) is not None


def license_plates(cfg: C.Config, cal, registered: np.ndarray) -> np.ndarray:
    """A licence plate for each vehicle, no two alike, from the day (number) its household bought and registered it
    (see PLATE_SERIES). Within a series the numbers rise with the day of issue: plates are numbered in that order,
    each after a random gap for the plates the state issued to other cars in between. Draws of its own."""
    R = stream(cfg.seed, "license plates")
    registered = np.asarray(registered, dtype=np.int64)
    n = len(registered)
    day = lambda d: int((np.datetime64(d) - cal.start.astype("M8[D]")).astype(int))
    began = {older: day(first) for older, (first, _) in PLATE_SERIES.items()}
    u, w = R.random(n), R.random(n)
    older = (registered < began[False]) & (u < PLATE_KEPT_OLDER_P)
    replaced = began[False] + np.floor(w * (day(PLATE_REPLACED_BY) - began[False] + 1)).astype(np.int64)
    issued = np.where(registered >= began[False], registered, np.where(older, np.maximum(registered, began[True]), replaced))
    moment = issued + R.random(n)                           # plates issued on one day, in a random order
    out = np.empty(n, dtype=object)
    for series in (True, False):
        m = np.flatnonzero(older == series)
        m = m[np.argsort(moment[m], kind="stable")]
        serial = np.cumsum(1 + R.poisson(PLATES_PER_DAY * np.diff(np.r_[float(began[series]), moment[m]])))
        out[m] = [plate_text(k, series) for k in serial]
    return out


# ------------------------------------------------------------------------------------------- numbering
def _gapped(order_key: np.ndarray, rng: np.random.Generator, mean_gap: float, start: int = 0, by=None) -> np.ndarray:
    """Sequence numbers in the order of `order_key`, with random gaps (other business draws from the same
    counter), restarting near 1 within each `by` group (a year) if given."""
    idx = np.argsort(order_key, kind="stable")
    step = 1 + rng.geometric(1 / mean_gap, len(idx)) - 1 if mean_gap > 1 else np.ones(len(idx), dtype=np.int64)
    out = np.empty(len(idx), dtype=np.int64)
    if by is None:
        out[idx] = start + np.cumsum(step)
    else:
        g = np.asarray(by)[idx]
        cs = np.cumsum(step)
        first = np.r_[True, g[1:] != g[:-1]]
        base = np.maximum.accumulate(np.where(first, cs - step, 0))
        offs = pd.Series(rng.geometric(1 / max(mean_gap, 1.0), len(pd.unique(g))) - 1,
                         index=pd.unique(g)).reindex(g).to_numpy()        # the year's first records elsewhere in the company
        out[idx] = cs - base + offs
    return out


def _rank(*keys) -> np.ndarray:
    """1-based rank of each row when sorted by the keys (first key most significant); ties keep row order."""
    order = np.lexsort(tuple(reversed(keys)))
    r = np.empty(len(order), dtype=np.int64)
    r[order] = np.arange(1, len(order) + 1)
    return r


def term_issued(term: pd.DataFrame, day) -> np.ndarray:
    """The day each policy term was issued, as a day number (`day` turns dates into them): new business on its rating
    date, when it was quoted and bound; a renewal on its effective date, when it is booked and billed (until then it
    is an offer: renewal_offer, which the company keeps for every renewal, taken or not)."""
    return np.where(term.business_type.to_numpy() == "New", day(term.rating_date), day(term.effective_date))


def exposure_issued(e: pd.DataFrame, term: pd.DataFrame, day) -> np.ndarray:
    """The day each exposure row was issued: the day it was rated, but no sooner than its term was issued (term_issued:
    a renewal's rows, rated with the offer or a revision of it, are issued with the renewal)."""
    issued = pd.Series(term_issued(term, day), index=term.policy_term_id.to_numpy())
    return np.maximum(day(e.rating_date), issued.reindex(e.policy_term_id).to_numpy())


def _remap(tables: dict, table: str, new_id: np.ndarray) -> None:
    """Give `table` new primary key values (aligned with its rows) and carry them to every foreign key that
    points at it, in the data tables and the answer key alike. The table is then sorted by its key."""
    pk = schema.PRIMARY_KEYS[table]
    mapping = pd.Series(new_id, index=tables[table][pk].to_numpy())
    for t, fks in schema.FOREIGN_KEYS.items():
        if t not in tables:
            continue
        for col, (ref, ref_col) in fks.items():
            if ref == table and ref_col == pk:
                old = tables[t][col]
                mapped = old.map(mapping)
                tables[t][col] = mapped.astype("Int64") if old.isna().any() else mapped.astype(np.int64)
    tables[table][pk] = new_id
    for t in tables:                                    # the table itself, and the answer-key table keyed like it
        if schema.PRIMARY_KEYS.get(t) == pk:
            tables[t] = tables[t].sort_values(pk, kind="stable").reset_index(drop=True)


def _assigned(hist: pd.DataFrame, policy_id, written: np.ndarray, day) -> np.ndarray:
    """The day each row of policy_producer_history was made: a policy's first producer is recorded the day the policy
    is written (`written`, for the policies `policy_id`), before it takes effect; a book transfer on its day."""
    first = pd.Series(written, index=np.asarray(policy_id)).reindex(hist.policy_id).to_numpy()
    return np.where(hist.reason == "Wrote the Policy", first, day(hist.from_date))


def finish(cfg: C.Config, cal, T: dict, K: dict) -> None:
    """Add the business keys and renumber the surrogate keys (see the module docstring). T and K are the data
    tables and the answer key; both are changed in place."""
    R = stream(cfg.seed, "identifiers")
    both = {**T, **K}
    day = lambda s: (pd.to_datetime(s).to_numpy().astype("M8[D]") - cal.start.astype("M8[D]")).astype(np.int64)
    pol, term = T["policy"], T["policy_term"]

    # ---- policies: numbered in the order they were written (the opening book by its original inception, new
    # business by the day its quote was bound); the company issues serials at a steady rate, so the number
    # tracks the date with gaps
    first = term.sort_values(["policy_id", "term_number"], kind="stable").groupby("policy_id").head(1).set_index("policy_id")
    written = np.where(first.business_type.reindex(pol.policy_id).to_numpy() == "New",
                       day(first.offer_date.reindex(pol.policy_id)), day(pol.original_inception_date))
    order = np.argsort(written, kind="stable")
    elapsed = np.diff(np.r_[written[order][0], written[order]])
    serial = np.empty(len(pol), dtype=np.int64)
    serial[order] = SERIAL_START + np.cumsum(1 + R.poisson(SERIALS_PER_DAY * elapsed))
    # the company code is the company that first wrote the policy (its first term in the extract); a policy moved to
    # another company at a renewal keeps its number
    code = np.array(COMPANY_CODE)[first.company_id.reindex(pol.policy_id).to_numpy() - 1]
    check = mod97_check(serial, list(code))
    number = [f"{s:07d}-{c}-{k:02d}" for s, c, k in zip(serial, code, check)]
    pol.insert(1, "policy_number", number)
    _remap(both, "policy", 1_000_000 + _rank(serial))
    h = both.get("policy_producer_history")             # a policy's producers, in the order they were recorded
    if h is not None:                                   # (`pol` is still in the order of `written`, with its new keys)
        _remap(both, "policy_producer_history", _rank(_assigned(h, pol.policy_id, written, day), h.policy_id.to_numpy()))
    pol = both["policy"]

    # ---- terms, drivers, vehicles, exposure rows: in the order they were created
    t = both["policy_term"]
    _remap(both, "policy_term", _rank(term_issued(t, day), t.policy_id.to_numpy(), t.term_number.to_numpy()))
    d = both["driver"]
    d.insert(2, "driver_number", d.assign(a=day(d.added_date)).sort_values(["policy_id", "a", "driver_id"], kind="stable")
             .groupby("policy_id").cumcount().add(1).reindex(d.index).to_numpy())
    initial = d.last_name.str[0].str.upper().where(d.last_name.str[0].str.upper().str.match("[A-Z]"), "X")
    d.insert(d.columns.get_loc("date_first_licensed"), "license_state", "IL")
    d.insert(d.columns.get_loc("date_first_licensed"), "license_number_masked",
             initial.to_numpy() + "***-****-*" + pd.Series(R.integers(0, 1000, len(d))).astype(str).str.zfill(3).to_numpy())
    _remap(both, "driver", _rank(day(d.added_date), d.policy_id.to_numpy(), d.driver_id.to_numpy()))
    v = both["insured_vehicle"]
    v.insert(2, "unit_number", v.assign(a=day(v.added_date)).sort_values(["policy_id", "a", "insured_vehicle_id"], kind="stable")
             .groupby("policy_id").cumcount().add(1).reindex(v.index).to_numpy())
    make = both["vehicle_model_year"].set_index("vehicle_model_year_id").make.reindex(v.vehicle_model_year_id).to_numpy()
    v.insert(v.columns.get_loc("vin_prefix"), "vin",
             full_vins(v.vin_prefix.to_numpy(), make, v.vehicle_model_year_id.to_numpy(), R))
    both["insured_vehicle"] = v = v.drop(columns="vin_prefix")       # the catalogue's pattern: the VIN's first ten characters
    _remap(both, "insured_vehicle", _rank(day(v.added_date), v.policy_id.to_numpy(), v.insured_vehicle_id.to_numpy()))
    e = both["exposure"]
    _remap(both, "exposure", _rank(exposure_issued(e, both["policy_term"], day), e.policy_term_id.to_numpy(),
                                   e.endorsement_number.to_numpy(), e.insured_vehicle_id.to_numpy()))

    # ---- claims: a number from the report year and a sequence; features opened later are numbered later
    c = both["claim"]
    yy = pd.to_datetime(c.report_date).dt.year.to_numpy() % 100
    seq = _gapped(c.claim_id.to_numpy(), R, mean_gap=7.0, by=yy)
    c.insert(1, "claim_number", [f"{y:02d}-{s:07d}" for y, s in zip(yy, seq)])
    f = both["claim_feature"]
    k = f.assign(o=day(f.open_date)).sort_values(["claim_id", "o", "claim_feature_id"], kind="stable").groupby("claim_id").cumcount().add(1)
    f.insert(2, "feature_number", c.set_index("claim_id").claim_number.reindex(f.claim_id).to_numpy()
             + "-" + k.reindex(f.index).astype(str).str.zfill(2).to_numpy())
    # numbered in the order opened. Within a day the claims a feature is opened on come in no particular order (by
    # claim_id, a feature opened late on an older claim would come first); a claim's own features opened together
    # stay together, in the order the claim lists them
    o = day(f.open_date)
    together = f.claim_id.to_numpy().astype(np.int64) * 100_000 + (o - o.min())
    groups, which = np.unique(together, return_inverse=True)
    shuffle = stream(cfg.seed, "feature order").random(len(groups))[which]
    _remap(both, "claim_feature", _rank(o, shuffle, f.claim_feature_id.to_numpy()))
    en = both["telematics_enrollment"]
    _remap(both, "telematics_enrollment", _rank(day(en.enrollment_date), en.policy_id.to_numpy()))

    # ---- quotes, agencies, companies
    q = both["quote"]
    v1 = q[q.quote_version == 1]                # a quote is numbered when first given; its later versions keep the number
    yy = pd.to_datetime(v1.quote_date).dt.year.to_numpy() % 100
    number = pd.Series([f"Q{y:02d}-{s:07d}" for y, s in zip(yy, _gapped(v1.quote_id.to_numpy(), R, mean_gap=5.0, by=yy))],
                       index=v1.quote_id.to_numpy())
    q.insert(1, "quote_number", number.reindex(q.original_quote_id).to_numpy())
    a = both["agency"]
    codes = np.sort(R.choice(np.arange(1_000, 99_000), len(a), replace=False))
    direct = (a.channel == "Direct").to_numpy()
    a.insert(1, "agency_code", np.where(direct, [f"HO-{i:05d}" for i in np.cumsum(direct)], [f"IL-{x:05d}" for x in codes]))
    pr = both["producer"]
    k = pr.groupby("agency_id").cumcount().add(1)
    pr.insert(1, "producer_code", a.set_index("agency_id").agency_code.reindex(pr.agency_id).to_numpy() + "-" + k.astype(str).str.zfill(2).to_numpy())
    u = both["underwriting_company"]
    u.insert(1, "company_code", COMPANY_CODE[:len(u)])
    u.insert(2, "naic_style_code", NAIC_STYLE_CODE[:len(u)])

    for name in T:
        T[name] = both[name]
    for name in K:
        K[name] = both[name]


def surrogate_keys(cfg: C.Config, cal, T: dict, K: dict) -> None:
    """Give every table in KEY_SYSTEMS the keys its system's counter would have issued (see the module docstring),
    carrying them to every foreign key. Runs after every table, the ledger included, is built. Changes T and K."""
    R = stream(cfg.seed, "key counters")
    both = {**T, **K}
    V = cal.valuation_day
    day = lambda s: (pd.to_datetime(s).to_numpy().astype("M8[D]") - cal.start.astype("M8[D]")).astype(np.int64)
    # the company's size by day, relative to its size from 2022 on: growing evenly from the founding
    founded = int(day([C.FOUNDED])[0])
    days = np.arange(founded, cal.horizon + 2)
    size = np.where(days < 0, C.COMPANY_SIZE_AT_FOUNDING + (1 - C.COMPANY_SIZE_AT_FOUNDING) * (days - founded) / -founded, 1.0)
    cum = np.r_[0.0, np.cumsum(size)]                  # company-days from the founding to the start of each day
    # this book's share of the company: its new policies a day against the serials the company issues
    pol, term = both["policy"], both["policy_term"]
    first = term.sort_values(["policy_id", "term_number"], kind="stable").groupby("policy_id").head(1).set_index("policy_id")
    written = np.where(first.business_type.reindex(pol.policy_id).to_numpy() == "New",
                       day(first.offer_date.reindex(pol.policy_id)), day(pol.original_inception_date))
    share = min(((written >= 0) & (written <= V)).sum() / (V + 1) / SERIALS_PER_DAY, 1.0)
    hist = both.get("policy_producer_history")
    assigned = _assigned(hist, pol.policy_id, written, day) if hist is not None else None
    for table, (col, live) in KEY_SYSTEMS.items():
        if table not in both:
            continue
        t, pk = both[table], schema.PRIMARY_KEYS[table]
        live = int(day([live])[0])
        n = len(t)
        if table == "policy":
            created = written
        elif table == "policy_producer_history":
            created = assigned
        elif table == "agency_statement":                       # a statement is drawn up when its month closes
            created = day(pd.to_datetime(t[col] + "-01") + pd.offsets.MonthEnd(0))
        elif table == "policy_term":                             # issued: new business when bound, a renewal when
            created = term_issued(t, day)                        # it takes effect (an offer until then)
        elif table == "exposure":
            created = exposure_issued(t, both["policy_term"], day)        # (its keys as renumbered above)
        elif table == "claimant":                                # set up when the person's first feature was opened
            f = both["claim_feature"].dropna(subset=["claimant_id"])
            created = day(f.groupby(f.claimant_id.astype(np.int64)).open_date.min().reindex(t[pk]))
        elif col:
            created = day(t[col])
            assert (created > np.iinfo(np.int64).min).all(), f"{table}.{col} dates its records' creation, so it cannot be blank"
        else:                                                    # undated (the vendor file): set up over the years in no
            created = np.sort(R.integers(live, V + 1, n))[R.permutation(n)]     # particular order of vendor type
        created = np.clip(created, live, cal.horizon)            # a record older than its system was migrated in
        # the company's records a day from 2022 on: from this book's own rate in the extract, or over the system's
        # life for a table the book rarely adds to (agencies, staff)
        rate = max(((created >= 0) & (created <= V)).sum() / (V + 1), n / (V + 1 - live)) / share
        order = np.lexsort((np.arange(n), created))              # tables are in creation order already: ties keep it
        c = created[order]
        new_day = np.r_[True, c[1:] != c[:-1]]
        pos = np.arange(n) - np.maximum.accumulate(np.where(new_day, np.arange(n), 0))
        per_day = np.bincount(c - live)[c - live]
        moment = cum[c - founded] + size[c - founded] * (pos + 0.5) / per_day          # a day's records spread over it
        so_far = rate * (moment - cum[live - founded])           # records the company created since go-live
        between = np.diff(np.r_[0.0, so_far]) * (1 - share)      # the rest of the company's, between two of this book's
        key = np.empty(n, dtype=np.int64)
        # (the ledger's lines draw from a stream of their own: a journal added to the ledger renumbers no other table)
        gaps = stream(cfg.seed, "key counters: gl_journal") if table == "gl_journal" else R
        key[order] = np.cumsum(1 + gaps.poisson(between))
        if pd.api.types.is_integer_dtype(t[pk]):
            _remap(both, table, key)
        else:                                                    # a coded key: the counter behind the code
            prefix = t[pk].astype(str).str.extract(r"^([A-Z]+)")[0].fillna("").to_numpy()
            t[pk] = [f"{p_}{k:09d}" for p_, k in zip(prefix, key)]
            both[table] = t.sort_values(pk, kind="stable").reset_index(drop=True)
    for name in T:
        T[name] = both[name]
    for name in K:
        K[name] = both[name]
