"""handoff.py — the file the 7am agent hands to the afternoon verifier.

One module owns both the writing and the parsing, so the two agents can never
drift on format. The file is markdown because a human reads it too: it is the
record of what the morning run believed, and the afternoon run appends what it
actually found.

    handoff/YYYY-MM-DD-cleans.md

The "arrives today" column is the reason this file exists at all. It carries the
Hospitable context forward so the verifier never needs a Hospitable call — the
verifier reads this file and Turno, nothing else.

The verification log at the bottom doubles as the dedupe state: an alert already
recorded there is not sent again on a later run of the same phase.
"""
from __future__ import annotations

import datetime as dt
import os
import re
from dataclasses import dataclass

import config

_D = "%#d" if os.name == "nt" else "%-d"   # day of month with no leading zero

HEADERS = ["project", "property", "cleaner", "scheduled", "checkout", "arrives today"]
LOG_HEADING = "## Verification log"


class HandoffError(RuntimeError):
    """The handoff file is missing or unreadable. Always surfaced loudly."""


@dataclass(frozen=True)
class CleanRow:
    """One clean the morning run expects to happen today."""
    project_id: int
    property_name: str
    cleaner_name: str          # "" when Turno had nobody on it at 7am
    scheduled: dt.date
    checkout_time: str         # "10:00", or "" if unknown
    arrives_today: bool        # a guest checks in behind this clean today

    @property
    def cleaner_label(self) -> str:
        return self.cleaner_name or "UNASSIGNED"


def path_for(day: dt.date) -> "config.Path":
    return config.HANDOFF_DIR / f"{day:%Y-%m-%d}-cleans.md"


# --------------------------------------------------------------------------- #
#  building rows from the morning analysis
# --------------------------------------------------------------------------- #

def build_rows(analysis, today: dt.date) -> list[CleanRow]:
    """Every clean scheduled today, with the Hospitable context attached."""
    turno_to_hosp = {p.turno.id: p.hospitable for p in analysis.pairings}
    arriving = {r.property_id for r in analysis.roster_checkins}

    rows: list[CleanRow] = []
    for turn in analysis.upcoming_turns:
        if turn.scheduled != today:
            continue
        hosp = turno_to_hosp.get(turn.turno_property_id)
        checkout = ""
        arrives = False
        if hosp is not None:
            checkout = analysis.times.get(hosp.id, ("", ""))[1]
            arrives = hosp.id in arriving
        rows.append(
            CleanRow(
                project_id=turn.project_id,
                property_name=hosp.name if hosp else turn.property_name,
                cleaner_name=turn.cleaner_name or "",
                scheduled=turn.scheduled,
                checkout_time=checkout,
                arrives_today=arrives,
            )
        )
    return sorted(rows, key=lambda r: r.property_name)


# --------------------------------------------------------------------------- #
#  rendering
# --------------------------------------------------------------------------- #

def _cell(value: str) -> str:
    """Pipes would break the table, so they never survive into a cell."""
    return str(value).replace("|", "/").strip()


def render(rows: list[CleanRow], today: dt.date, flags: dict[str, str] | None = None) -> str:
    parts = [
        "# Cleans to verify",
        f"_{today:%A, %B {_D}, %Y}_",
        "",
        "Written by the morning turn check. Read by the clean verifier around midday "
        "(has it started) and mid afternoon (is it finished).",
        "",
    ]
    if rows:
        parts.append("| " + " | ".join(HEADERS) + " |")
        parts.append("|" + "|".join("---" for _ in HEADERS) + "|")
        for r in rows:
            parts.append(
                "| "
                + " | ".join(
                    [
                        str(r.project_id),
                        _cell(r.property_name),
                        _cell(r.cleaner_label),
                        f"{r.scheduled:%Y-%m-%d}",
                        _cell(r.checkout_time or "?"),
                        "yes" if r.arrives_today else "no",
                    ]
                )
                + " |"
            )
    else:
        parts.append("_No cleans scheduled today._")

    notes = _flag_notes(rows, flags or {})
    if notes:
        parts += ["", "## Notes", ""]
        parts += [f"- {n}" for n in notes]

    parts += ["", LOG_HEADING, ""]
    parts.append("_Nothing verified yet._")
    return "\n".join(parts) + "\n"


def _flag_notes(rows: list[CleanRow], flags: dict[str, str]) -> list[str]:
    """One note per flagged cleaner, not one per clean they are on."""
    seen: set[str] = set()
    notes: list[str] = []
    for r in rows:
        key = normalize_cleaner(r.cleaner_name)
        if key in seen:
            continue
        note = lookup_flag(r.cleaner_name, flags)
        if note:
            seen.add(key)
            notes.append(f"{r.cleaner_name}: {note}")
    return notes


def normalize_cleaner(name: str) -> str:
    """Fold the curly apostrophe Turno returns, so flags match by hand-typed name."""
    return (name or "").replace("’", "'").strip().casefold()


def lookup_flag(cleaner_name: str, flags: dict[str, str]) -> str:
    target = normalize_cleaner(cleaner_name)
    if not target:
        return ""
    for key, note in flags.items():
        if normalize_cleaner(key) == target:
            return note
    return ""


# --------------------------------------------------------------------------- #
#  parsing
# --------------------------------------------------------------------------- #

def _split_row(line: str) -> list[str]:
    return [c.strip() for c in line.strip().strip("|").split("|")]


def parse(text: str) -> list[CleanRow]:
    """Read the table back. Raises HandoffError rather than returning junk."""
    lines = text.splitlines()
    # The verification log is appended below; never read table rows from it.
    for i, line in enumerate(lines):
        if line.strip() == LOG_HEADING:
            lines = lines[:i]
            break

    header_at = None
    for i, line in enumerate(lines):
        if line.strip().startswith("|") and _split_row(line) == HEADERS:
            header_at = i
            break
    if header_at is None:
        if any("no cleans scheduled" in l.lower() for l in lines):
            return []
        raise HandoffError("no clean table found in the handoff file")

    rows: list[CleanRow] = []
    for line in lines[header_at + 2:]:
        if not line.strip().startswith("|"):
            break
        cells = _split_row(line)
        if len(cells) != len(HEADERS):
            raise HandoffError(f"malformed handoff row: {line!r}")
        try:
            project_id = int(cells[0])
            scheduled = dt.date.fromisoformat(cells[3])
        except ValueError as exc:
            raise HandoffError(f"malformed handoff row: {line!r} ({exc})") from exc
        cleaner = "" if cells[2] == "UNASSIGNED" else cells[2]
        checkout = "" if cells[4] == "?" else cells[4]
        rows.append(
            CleanRow(
                project_id=project_id,
                property_name=cells[1],
                cleaner_name=cleaner,
                scheduled=scheduled,
                checkout_time=checkout,
                arrives_today=cells[5].lower() in ("yes", "true", "y"),
            )
        )
    return rows


# --------------------------------------------------------------------------- #
#  disk
# --------------------------------------------------------------------------- #

def write(rows: list[CleanRow], today: dt.date, flags: dict[str, str] | None = None):
    config.HANDOFF_DIR.mkdir(parents=True, exist_ok=True)
    target = path_for(today)
    target.write_text(render(rows, today, flags), encoding="utf-8")
    return target


def read(today: dt.date) -> list[CleanRow]:
    target = path_for(today)
    if not target.exists():
        raise HandoffError(f"no handoff file for {today:%Y-%m-%d} at {target}")
    return parse(target.read_text(encoding="utf-8"))


# --------------------------------------------------------------------------- #
#  verification log (also the dedupe state)
# --------------------------------------------------------------------------- #

_LOG_LINE = re.compile(r"^- (?P<time>\S+) \| (?P<outcome>\w+) \| (?P<kind>[\w-]+) \| (?P<project>\d+)")


def log_line(clock: str, outcome: str, kind: str, project_id: int, detail: str) -> str:
    return f"- {clock} | {outcome} | {kind} | {project_id} | {_cell(detail)}"


def already_alerted(today: dt.date) -> set[tuple[str, int]]:
    """(kind, project_id) pairs already alerted on today. Empty if no file."""
    target = path_for(today)
    if not target.exists():
        return set()
    out: set[tuple[str, int]] = set()
    for line in target.read_text(encoding="utf-8").splitlines():
        m = _LOG_LINE.match(line.strip())
        if m and m.group("outcome") == "alerted":
            out.add((m.group("kind"), int(m.group("project"))))
    return out


def append_log(today: dt.date, lines: list[str]) -> None:
    """Append this run's outcome. The file is the day's audit trail."""
    target = path_for(today)
    if not target.exists() or not lines:
        return
    text = target.read_text(encoding="utf-8").replace("_Nothing verified yet._\n", "").rstrip("\n")
    target.write_text(text + "\n" + "\n".join(lines) + "\n", encoding="utf-8")
