"""rules.py — every decision the agent makes. Pure functions, zero I/O.

Keeping this side effect free is deliberate: the checks can be exercised against
a captured snapshot of both platforms, so a change in reporting or fetching can
never silently alter what counts as a problem.

The five checks:

  unassigned        a cleaning project exists but nobody is on it     CRITICAL
  missing_turn      a guest departs and no cleaning project exists    CRITICAL
  stale             a past turn was never marked complete             WARNING
  unlinked_property live in Hospitable, absent from Turno             WARNING
  same_day          departure and arrival share a date                INFO

Properties are paired between the two platforms by GPS coordinate rather than by
name, because the names genuinely disagree ("The Café Cabin" against "The Cafe
Cabin") while the coordinates agree to within a few metres.
"""
from __future__ import annotations

import datetime as dt
import math
import unicodedata
from dataclasses import dataclass, field
from difflib import SequenceMatcher

from sources import Property, Reservation, Snapshot, Turn

EARTH_RADIUS_M = 6_371_008.8

CRITICAL = "critical"
WARNING = "warning"
INFO = "info"

_SEVERITY_ORDER = {CRITICAL: 0, WARNING: 1, INFO: 2}


@dataclass(frozen=True)
class Finding:
    kind: str
    severity: str
    property_name: str
    date: dt.date | None
    detail: str


@dataclass(frozen=True)
class Pairing:
    """One Hospitable property matched to one Turno property."""
    hospitable: Property
    turno: Property
    distance_m: float
    name_similarity: float

    @property
    def low_confidence(self) -> bool:
        """Close together but named nothing alike. Worth a human glance."""
        return self.name_similarity < 0.5


@dataclass
class Analysis:
    roster_checkins: list[Reservation] = field(default_factory=list)
    roster_checkouts: list[Reservation] = field(default_factory=list)
    upcoming_turns: list[Turn] = field(default_factory=list)
    findings: list[Finding] = field(default_factory=list)
    pairings: list[Pairing] = field(default_factory=list)
    exempt: list[Property] = field(default_factory=list)
    unlinked: list[Property] = field(default_factory=list)
    orphan_turno: list[Property] = field(default_factory=list)
    # reservation id -> cleaner covering that departure ("" = turn exists but
    # unassigned, None = no turn at all / not applicable)
    checkout_cleaner: dict[str, str | None] = field(default_factory=dict)
    # hospitable property id -> display times, for the roster
    times: dict[str, tuple[str, str]] = field(default_factory=dict)

    @property
    def has_problems(self) -> bool:
        return any(f.severity in (CRITICAL, WARNING) for f in self.findings)


# --------------------------------------------------------------------------- #
#  property pairing
# --------------------------------------------------------------------------- #

def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance in metres."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * EARTH_RADIUS_M * math.asin(math.sqrt(a))


def normalize_name(name: str) -> str:
    """Fold accents and drop noise words so 'The Café Cabin' ~ 'The Cafe Cabin'."""
    folded = unicodedata.normalize("NFKD", name or "")
    ascii_only = "".join(c for c in folded if not unicodedata.combining(c))
    cleaned = "".join(c.lower() if c.isalnum() else " " for c in ascii_only)
    words = [w for w in cleaned.split() if w != "the"]
    return " ".join(words)


def name_similarity(a: str, b: str) -> float:
    return SequenceMatcher(None, normalize_name(a), normalize_name(b)).ratio()


def match_properties(
    hospitable: list[Property], turno: list[Property], tolerance_m: float
) -> tuple[dict[str, str], list[Property], list[Property]]:
    """Pair the two portfolios by proximity.

    Returns (hospitable id -> turno id, unmatched hospitable, unmatched turno).
    Candidate pairs are ranked globally by distance (name similarity breaking
    ties) and assigned greedily, so the closest pair always wins and no property
    is used twice.
    """
    candidates = []
    for h in hospitable:
        if h.latitude is None or h.longitude is None:
            continue
        for t in turno:
            if t.latitude is None or t.longitude is None:
                continue
            distance = haversine_m(h.latitude, h.longitude, t.latitude, t.longitude)
            if distance <= tolerance_m:
                candidates.append((distance, -name_similarity(h.name, t.name), h, t))
    candidates.sort(key=lambda c: (c[0], c[1]))

    mapping: dict[str, str] = {}
    used_turno: set[str] = set()
    for _distance, _neg_sim, h, t in candidates:
        if h.id in mapping or t.id in used_turno:
            continue
        mapping[h.id] = t.id
        used_turno.add(t.id)

    unmatched_h = [p for p in hospitable if p.id not in mapping]
    unmatched_t = [p for p in turno if p.id not in used_turno]
    return mapping, unmatched_h, unmatched_t


def build_pairings(
    hospitable: list[Property], turno: list[Property], tolerance_m: float
) -> tuple[list[Pairing], list[Property], list[Property]]:
    mapping, unmatched_h, unmatched_t = match_properties(hospitable, turno, tolerance_m)
    by_h = {p.id: p for p in hospitable}
    by_t = {p.id: p for p in turno}
    pairings = []
    for h_id, t_id in mapping.items():
        h, t = by_h[h_id], by_t[t_id]
        pairings.append(
            Pairing(
                hospitable=h,
                turno=t,
                distance_m=haversine_m(h.latitude, h.longitude, t.latitude, t.longitude),
                name_similarity=name_similarity(h.name, t.name),
            )
        )
    pairings.sort(key=lambda p: p.hospitable.name)
    return pairings, unmatched_h, unmatched_t


# --------------------------------------------------------------------------- #
#  the checks
# --------------------------------------------------------------------------- #

def _covering_turn(resv: Reservation, turno_id: str | None, turns: list[Turn]) -> Turn | None:
    """The cleaning project that covers this departure, if there is one.

    The booking link is authoritative: Turno occasionally schedules a clean for
    the day after checkout, and that is fine. Falling back to same-property,
    same-date catches turns created manually with no booking attached.
    """
    for t in turns:
        if t.reservation_id and t.reservation_id == resv.id:
            return t
    if turno_id is None:
        return None
    for t in turns:
        if t.turno_property_id == turno_id and t.scheduled == resv.check_out:
            return t
    return None


def analyze(
    snapshot: Snapshot,
    today: dt.date,
    lookahead_days: int,
    stale_lookback_days: int,
    exempt_ids: set[str],
) -> Analysis:
    """Turn a snapshot into a roster plus a list of findings."""
    horizon = today + dt.timedelta(days=lookahead_days)
    stale_from = today - dt.timedelta(days=stale_lookback_days)
    stale_to = today - dt.timedelta(days=1)

    pairings, unmatched_h, orphan_turno = build_pairings(
        snapshot.hospitable_properties, snapshot.turno_properties, 100.0
    )
    hosp_to_turno = {p.hospitable.id: p.turno.id for p in pairings}

    exempt = [p for p in snapshot.hospitable_properties if p.id in exempt_ids]
    unlinked = [p for p in unmatched_h if p.id not in exempt_ids]

    result = Analysis(
        pairings=pairings, exempt=exempt, unlinked=unlinked, orphan_turno=orphan_turno
    )
    result.times = {
        p.id: (p.checkin_time, p.checkout_time) for p in snapshot.hospitable_properties
    }
    active = [r for r in snapshot.reservations if r.is_active]

    # --- roster: today only ---------------------------------------------------
    result.roster_checkins = sorted(
        (r for r in active if r.check_in == today), key=lambda r: r.property_name
    )
    result.roster_checkouts = sorted(
        (r for r in active if r.check_out == today), key=lambda r: r.property_name
    )
    result.upcoming_turns = [t for t in snapshot.turns if today <= t.scheduled <= horizon]

    findings: list[Finding] = []

    # --- check 1: turn exists, nobody on it -----------------------------------
    for t in result.upcoming_turns:
        if not t.is_assigned:
            findings.append(
                Finding(
                    kind="unassigned",
                    severity=CRITICAL,
                    property_name=t.property_name,
                    date=t.scheduled,
                    detail=f"Clean scheduled {t.scheduled:%a %b %d} with no cleaner assigned.",
                )
            )

    # --- check 2: guest leaves, no turn ---------------------------------------
    for r in active:
        if not (today <= r.check_out <= horizon):
            continue
        if r.property_id in exempt_ids:
            continue
        turno_id = hosp_to_turno.get(r.property_id)
        if turno_id is None:
            continue  # reported once as unlinked_property, not per reservation
        covering = _covering_turn(r, turno_id, snapshot.turns)
        result.checkout_cleaner[r.id] = (covering.cleaner_name or "") if covering else None
        if covering is None:
            findings.append(
                Finding(
                    kind="missing_turn",
                    severity=CRITICAL,
                    property_name=r.property_name,
                    date=r.check_out,
                    detail=(
                        f"{r.guest_name} checks out {r.check_out:%a %b %d} "
                        f"and there is no clean in Turno."
                    ),
                )
            )

    # --- check 3: same-day turnaround -----------------------------------------
    for r in active:
        if not (today <= r.check_out <= horizon):
            continue
        if r.property_id in exempt_ids:
            continue
        arrivals = [
            a for a in active
            if a.property_id == r.property_id and a.id != r.id and a.check_in == r.check_out
        ]
        for a in arrivals:
            findings.append(
                Finding(
                    kind="same_day",
                    severity=INFO,
                    property_name=r.property_name,
                    date=r.check_out,
                    detail=(
                        f"Same-day turn {r.check_out:%a %b %d}: {r.guest_name} out, "
                        f"{a.guest_name} in."
                    ),
                )
            )

    # --- check 4: past turn never completed -----------------------------------
    for t in snapshot.turns:
        if not (stale_from <= t.scheduled <= stale_to):
            continue
        if t.completed or t.completed_at:
            continue
        who = t.cleaner_name or "nobody assigned"
        findings.append(
            Finding(
                kind="stale",
                severity=WARNING,
                property_name=t.property_name,
                date=t.scheduled,
                detail=(
                    f"Clean from {t.scheduled:%a %b %d} was never marked complete ({who})."
                ),
            )
        )

    # --- check 5: live in Hospitable, missing from Turno -----------------------
    for p in unlinked:
        findings.append(
            Finding(
                kind="unlinked_property",
                severity=WARNING,
                property_name=p.name,
                date=None,
                detail=(
                    "In Hospitable but not connected to Turno, so no cleans are "
                    "being scheduled. Connect it, or add it to turno_exempt.json."
                ),
            )
        )

    findings.sort(
        key=lambda f: (_SEVERITY_ORDER[f.severity], f.date or dt.date.max, f.property_name)
    )
    result.findings = findings
    return result
