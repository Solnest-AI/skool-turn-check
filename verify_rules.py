"""verify_rules.py — every decision the afternoon verifier makes. Zero I/O.

The morning agent asks "is a clean scheduled and does it have a cleaner". This
one asks the next question: did that clean actually happen. It runs twice.

  12:00  PHASE_STARTED   has the cleaner started?      (cleans run 1-4 hours)
  15:00  PHASE_FINISHED  is the unit finished?         (check-in is 16:00)

One clean produces at most one finding, by precedence: a project that vanished
outranks a missing cleaner, which outranks the phase question — because nobody
can start a clean that has no cleaner on it, and saying so twice is noise.

Severity follows the stakes, not the check: a guest arriving today makes it
critical, an empty night behind it makes it a warning.
"""
from __future__ import annotations

import datetime as dt
import os
from dataclasses import dataclass, field
from zoneinfo import ZoneInfo

from handoff import CleanRow, lookup_flag
from rules import CRITICAL, WARNING, _SEVERITY_ORDER

_D = "%#d" if os.name == "nt" else "%-d"   # day of month with no leading zero

PHASE_STARTED = "started"
PHASE_FINISHED = "finished"

VANISHED = "vanished"
NO_CLEANER = "no_cleaner"
NOT_STARTED = "not_started"
NOT_FINISHED = "not_finished"


@dataclass(frozen=True)
class VerifyFinding:
    kind: str
    severity: str
    project_id: int
    property_name: str
    cleaner_name: str
    detail: str
    note: str = ""                    # cleaner flag, when one applies
    new_since_morning: bool = False


@dataclass(frozen=True)
class Passed:
    """A clean that answered the phase question correctly."""
    row: CleanRow
    status: str


@dataclass
class Verification:
    phase: str
    rows: list[CleanRow] = field(default_factory=list)
    findings: list[VerifyFinding] = field(default_factory=list)
    passed: list[Passed] = field(default_factory=list)
    new_since_morning: list[int] = field(default_factory=list)

    @property
    def all_clear(self) -> bool:
        return not self.findings

    @property
    def criticals(self) -> int:
        return sum(1 for f in self.findings if f.severity == CRITICAL)


def phase_for(now: dt.datetime, cutover_hour: int) -> str:
    """Before the cutover the question is 'started', after it 'finished'."""
    return PHASE_STARTED if now.hour < cutover_hour else PHASE_FINISHED


def local_time(timestamp: str | None, scheduled: dt.date, tz_name: str) -> str:
    """Turno stamps UTC. Show it in local time, dated only when it differs."""
    if not timestamp:
        return ""
    text = str(timestamp).replace("Z", "+00:00")
    try:
        moment = dt.datetime.fromisoformat(text)
    except ValueError:
        return ""
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=dt.timezone.utc)
    # No TIMEZONE in .env means this computer's own time zone.
    local = moment.astimezone(ZoneInfo(tz_name)) if tz_name else moment.astimezone()
    if local.date() != scheduled:
        return f"{local:%b {_D} %H:%M}"
    return f"{local:%H:%M}"


def _severity(row: CleanRow) -> str:
    return CRITICAL if row.arrives_today else WARNING


def _stakes(row: CleanRow) -> str:
    return "a guest checks in today" if row.arrives_today else "nobody arrives today"


def verify(
    rows: list[CleanRow],
    turns_by_id: dict[int, object],
    phase: str,
    flags: dict[str, str],
    tz_name: str,
    known_project_ids: set[int] | None = None,
) -> Verification:
    """Compare what the morning run expected against what Turno now says."""
    known = known_project_ids if known_project_ids is not None else {r.project_id for r in rows}
    result = Verification(phase=phase, rows=list(rows))

    for row in sorted(rows, key=lambda r: (not r.arrives_today, r.property_name)):
        new = row.project_id not in known
        if new:
            result.new_since_morning.append(row.project_id)
        turn = turns_by_id.get(row.project_id)
        note = lookup_flag(row.cleaner_name, flags)
        tail = "" if not new else " This clean was added after the morning run."

        if turn is None:
            result.findings.append(
                VerifyFinding(
                    kind=VANISHED,
                    severity=_severity(row),
                    project_id=row.project_id,
                    property_name=row.property_name,
                    cleaner_name=row.cleaner_name,
                    detail=(
                        f"The clean scheduled today is gone from Turno "
                        f"({_stakes(row)})."
                    ),
                    note=note,
                    new_since_morning=new,
                )
            )
            continue

        cleaner = getattr(turn, "cleaner_name", None) or ""
        started = local_time(getattr(turn, "started_at", None), row.scheduled, tz_name)
        finished = local_time(getattr(turn, "completed_at", None), row.scheduled, tz_name)
        done = bool(getattr(turn, "completed", False) or getattr(turn, "completed_at", None))

        if not cleaner:
            result.findings.append(
                VerifyFinding(
                    kind=NO_CLEANER,
                    severity=CRITICAL,
                    project_id=row.project_id,
                    property_name=row.property_name,
                    cleaner_name="",
                    detail=f"Still no cleaner assigned ({_stakes(row)}).{tail}",
                    new_since_morning=new,
                )
            )
            continue

        if phase == PHASE_STARTED:
            if started:
                result.passed.append(Passed(row=row, status=f"started {started}"))
            else:
                result.findings.append(
                    VerifyFinding(
                        kind=NOT_STARTED,
                        severity=_severity(row),
                        project_id=row.project_id,
                        property_name=row.property_name,
                        cleaner_name=cleaner,
                        detail=(
                            f"{cleaner} has not started the clean "
                            f"({_stakes(row)}).{tail}"
                        ),
                        note=note,
                        new_since_morning=new,
                    )
                )
            continue

        if done:
            result.passed.append(Passed(row=row, status=f"finished {finished or 'ok'}"))
        else:
            middle = (
                f"started {started} but is not marked finished"
                if started
                else "never started it at all"
            )
            result.findings.append(
                VerifyFinding(
                    kind=NOT_FINISHED,
                    severity=_severity(row),
                    project_id=row.project_id,
                    property_name=row.property_name,
                    cleaner_name=cleaner,
                    detail=f"{cleaner} {middle} ({_stakes(row)}).{tail}",
                    note=note,
                    new_since_morning=new,
                )
            )

    result.findings.sort(
        key=lambda f: (_SEVERITY_ORDER[f.severity], f.property_name)
    )
    result.passed.sort(key=lambda p: p.row.property_name)
    return result


def merge_new_cleans(rows: list[CleanRow], turns: list, today: dt.date) -> list[CleanRow]:
    """Fold in cleans Turno has for today that the 7:00 handoff never saw.

    A booking made after the morning run creates a clean nobody has verified.
    Arrival status is unknown for these (the verifier never calls Hospitable),
    so they are treated as no-arrival and flagged as new in the alert.
    """
    known = {r.project_id for r in rows}
    extra = [
        CleanRow(
            project_id=t.project_id,
            property_name=t.property_name,
            cleaner_name=t.cleaner_name or "",
            scheduled=t.scheduled,
            checkout_time="",
            arrives_today=False,
        )
        for t in turns
        if t.scheduled == today and t.project_id not in known
    ]
    return list(rows) + extra
