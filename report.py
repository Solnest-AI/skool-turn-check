"""report.py — turn an Analysis into something a human reads at 7am.

One intermediate representation, three renderers (Telegram HTML, email HTML,
markdown for the log). Adding a delivery channel means adding a renderer, not
rewriting the content.

Report copy avoids the em dash on purpose. Titles carry the member's own
business name when BUSINESS_NAME is set in .env.
"""
from __future__ import annotations

import datetime as dt
import html
import os
from dataclasses import dataclass, field

import config
from rules import CRITICAL, INFO, WARNING, Analysis

_D = "%#d" if os.name == "nt" else "%-d"   # day of month with no leading zero


def _named(text: str) -> str:
    """'turn check' -> 'Acme Stays turn check', or 'Turn check' with no name set."""
    name = config.BUSINESS_NAME
    return f"{name} {text}" if name else text[:1].upper() + text[1:]

SEVERITY_ICON = {CRITICAL: "🔴", WARNING: "🟡", INFO: "🔵"}


@dataclass
class Section:
    title: str
    lines: list[str] = field(default_factory=list)
    empty_note: str = ""

    @property
    def renderable(self) -> bool:
        return bool(self.lines or self.empty_note)


def _time(analysis: Analysis, property_id: str, arriving: bool) -> str:
    checkin, checkout = analysis.times.get(property_id, ("", ""))
    value = checkin if arriving else checkout
    return value or ("check-in" if arriving else "check-out")


def build_sections(analysis: Analysis, today: dt.date, lookahead_days: int) -> list[Section]:
    sections: list[Section] = []

    # --- today ---------------------------------------------------------------
    departures = Section(f"Check-outs today ({len(analysis.roster_checkouts)})")
    for r in analysis.roster_checkouts:
        cleaner = analysis.checkout_cleaner.get(r.id, None)
        if cleaner:
            tail = f"clean: {cleaner}"
        elif cleaner == "":
            tail = "clean scheduled, NO CLEANER"
        else:
            tail = "no clean in Turno"
        departures.lines.append(
            f"{_time(analysis, r.property_id, False)} · {r.property_name} · "
            f"{r.guest_name} · {tail}"
        )
    departures.empty_note = "Nobody checking out today."
    sections.append(departures)

    arrivals = Section(f"Check-ins today ({len(analysis.roster_checkins)})")
    for r in analysis.roster_checkins:
        arrivals.lines.append(
            f"{_time(analysis, r.property_id, True)} · {r.property_name} · "
            f"{r.guest_name} · {r.guests} guest{'s' if r.guests != 1 else ''}"
        )
    arrivals.empty_note = "Nobody checking in today."
    sections.append(arrivals)

    # --- problems ------------------------------------------------------------
    problems = Section("Needs attention")
    for f in analysis.findings:
        icon = SEVERITY_ICON.get(f.severity, "•")
        problems.lines.append(f"{icon} {f.property_name}: {f.detail}")
    problems.empty_note = (
        f"All clear. Every departure through {today + dt.timedelta(days=lookahead_days):%a %b %d} "
        "has a clean with a cleaner on it."
    )
    sections.append(problems)

    # --- lookahead -----------------------------------------------------------
    horizon = today + dt.timedelta(days=lookahead_days)
    upcoming = Section(f"Cleans through {horizon:%a %b %d}")
    for t in analysis.upcoming_turns:
        who = t.cleaner_name or "UNASSIGNED"
        upcoming.lines.append(f"{t.scheduled:%a %b %d} · {t.property_name} · {who}")
    upcoming.empty_note = "No cleans scheduled in this window."
    sections.append(upcoming)

    # --- footer --------------------------------------------------------------
    footer = Section("Coverage")
    footer.lines.append(
        f"{len(analysis.pairings)} propert{'y' if len(analysis.pairings) == 1 else 'ies'} "
        "matched between Hospitable and Turno."
    )
    for p in analysis.exempt:
        footer.lines.append(
            f"{p.name}: in the roster, not checked for cleaning (handled outside Turno)."
        )
    for p in analysis.orphan_turno:
        footer.lines.append(
            f"{p.name}: in Turno but no matching Hospitable property. Worth a look."
        )
    for pair in analysis.pairings:
        if pair.low_confidence:
            footer.lines.append(
                f"Low confidence pairing: Hospitable '{pair.hospitable.name}' to Turno "
                f"'{pair.turno.name}' ({pair.distance_m:.0f}m apart). Verify this is right."
            )
    sections.append(footer)

    return [s for s in sections if s.renderable]


def _headline(analysis: Analysis, today: dt.date) -> str:
    criticals = sum(1 for f in analysis.findings if f.severity == CRITICAL)
    warnings = sum(1 for f in analysis.findings if f.severity == WARNING)
    if criticals:
        return f"🔴 {criticals} thing{'s' if criticals != 1 else ''} to fix today"
    if warnings:
        return f"🟡 {warnings} thing{'s' if warnings != 1 else ''} worth a look"
    return "✅ All clear"


# --------------------------------------------------------------------------- #
#  renderers
# --------------------------------------------------------------------------- #

def telegram(analysis: Analysis, today: dt.date, lookahead_days: int) -> str:
    """Telegram HTML. Only <b> and <i> are used, both safe in Telegram's parser."""
    e = html.escape
    parts = [
        f"<b>{e(_named('turn check'))}</b>",
        f"<i>{today:%A, %B {_D}}</i>",
        "",
        e(_headline(analysis, today)),
    ]
    for section in build_sections(analysis, today, lookahead_days):
        parts.append("")
        parts.append(f"<b>{e(section.title)}</b>")
        if section.lines:
            parts.extend(e(line) for line in section.lines)
        else:
            parts.append(f"<i>{e(section.empty_note)}</i>")
    return "\n".join(parts)


def email_html(analysis: Analysis, today: dt.date, lookahead_days: int) -> str:
    e = html.escape
    blocks = [
        "<div style=\"font-family:-apple-system,Segoe UI,Roboto,Helvetica,sans-serif;"
        "font-size:15px;line-height:1.55;color:#1a1a1a;max-width:640px\">",
        f"<h2 style=\"margin:0 0 2px\">{e(_named('turn check'))}</h2>",
        f"<div style=\"color:#666;margin-bottom:18px\">{today:%A, %B {_D}, %Y}</div>",
        f"<div style=\"font-size:17px;font-weight:600;margin-bottom:20px\">"
        f"{e(_headline(analysis, today))}</div>",
    ]
    for section in build_sections(analysis, today, lookahead_days):
        blocks.append(
            f"<h3 style=\"margin:22px 0 8px;font-size:14px;text-transform:uppercase;"
            f"letter-spacing:.4px;color:#555\">{e(section.title)}</h3>"
        )
        if section.lines:
            blocks.append("<ul style=\"margin:0;padding-left:20px\">")
            blocks.extend(f"<li style=\"margin:3px 0\">{e(l)}</li>" for l in section.lines)
            blocks.append("</ul>")
        else:
            blocks.append(
                f"<div style=\"color:#777;font-style:italic\">{e(section.empty_note)}</div>"
            )
    blocks.append(
        "<div style=\"margin-top:26px;padding-top:12px;border-top:1px solid #e5e5e5;"
        "color:#999;font-size:12px\">Automated by Stays Turn Check. Read-only: this "
        "agent never changes anything in Hospitable or Turno.</div></div>"
    )
    return "\n".join(blocks)


def markdown(analysis: Analysis, today: dt.date, lookahead_days: int) -> str:
    parts = [
        f"# {_named('turn check')}",
        f"_{today:%A, %B {_D}, %Y}_",
        "",
        f"**{_headline(analysis, today)}**",
    ]
    for section in build_sections(analysis, today, lookahead_days):
        parts += ["", f"## {section.title}", ""]
        if section.lines:
            parts.extend(f"- {line}" for line in section.lines)
        else:
            parts.append(f"_{section.empty_note}_")
    return "\n".join(parts) + "\n"


def subject(analysis: Analysis, today: dt.date) -> str:
    return f"[Turn check] {_headline(analysis, today)} · {today:%a %b {_D}}"


def failure_message(error: str, today: dt.date) -> str:
    """Loud, unmistakable. Silence must never be mistaken for an all clear."""
    return (
        f"<b>⛔ {html.escape(_named('turn check'))} FAILED</b>\n"
        f"<i>{today:%A, %B {_D}}</i>\n\n"
        f"The morning check did not run to completion, so today's cleans are "
        f"<b>unverified</b>. Check Turno by hand.\n\n"
        f"<code>{html.escape(error[:600])}</code>"
    )


# --------------------------------------------------------------------------- #
#  afternoon verifier
# --------------------------------------------------------------------------- #

_PHASE_WORD = {"started": "started", "finished": "finished"}


def verify_headline(verification) -> str:
    total = len(verification.rows)
    word = _PHASE_WORD.get(verification.phase, verification.phase)
    if not total:
        return "No cleans scheduled today."
    if not verification.findings:
        return f"✅ all {total} clean{'s' if total != 1 else ''} {word}"
    bad = len(verification.findings)
    icon = "🔴" if verification.criticals else "🟡"
    return f"{icon} {bad} of {total} not {word}"


def _verify_lines(verification) -> list[str]:
    """Findings first. A cleaner's reliability note is worth saying once, not once per clean."""
    lines = []
    for f in verification.findings:
        lines.append(f"{SEVERITY_ICON[f.severity]} {f.property_name}: {f.detail}")
    return lines


def _verify_notes(verification) -> list[str]:
    notes, seen = [], set()
    for f in verification.findings:
        key = f.cleaner_name.casefold()
        if f.note and key not in seen:
            seen.add(key)
            notes.append(f"{f.cleaner_name}: {f.note}")
    return notes


def verify_telegram(verification, today: dt.date, clock: str) -> str:
    """Telegram HTML. Same two-tag discipline as the morning report."""
    e = html.escape
    parts = [
        f"<b>{e(_named('clean check'))} · {e(clock)}</b>",
        f"<i>{today:%A, %B {_D}}</i>",
        "",
        e(verify_headline(verification)),
    ]
    if verification.findings:
        parts += ["", "<b>Needs attention</b>"]
        parts += [e(line) for line in _verify_lines(verification)]
    if verification.passed:
        parts += ["", "<b>On track</b>"]
        parts += [
            e(f"{p.row.property_name} · {p.status}") for p in verification.passed
        ]
    for note in _verify_notes(verification):
        parts += ["", f"<i>{e(note)}</i>"]
    return "\n".join(parts)


def verify_log_lines(verification, clock: str) -> list[str]:
    """The audit trail appended to the handoff file. Also the dedupe state."""
    import handoff

    lines = [
        handoff.log_line(clock, "alerted", f.kind, f.project_id, f"{f.property_name}: {f.detail}")
        for f in verification.findings
    ]
    lines += [
        handoff.log_line(clock, "ok", verification.phase, p.row.project_id,
                         f"{p.row.property_name}: {p.status}")
        for p in verification.passed
    ]
    return lines


def verify_failure_message(error: str, today: dt.date, clock: str) -> str:
    return (
        f"<b>⛔ {html.escape(_named('clean check'))} FAILED</b>\n"
        f"<i>{today:%A, %B {_D}} · {html.escape(clock)}</i>\n\n"
        f"The check did not run to completion, so today's cleans are "
        f"<b>unverified</b>. Open Turno by hand.\n\n"
        f"<code>{html.escape(error[:600])}</code>"
    )


def handoff_missing_message(
    today: dt.date, clock: str, detail: str, exists: bool = False
) -> str:
    """No roster to check. That must never be mistaken for nothing being wrong.

    Two different faults land here and they need different words: the 7:00 run
    never wrote the file, or it wrote one this agent cannot read.
    """
    if exists:
        headline = f"⛔ {html.escape(_named('clean check'))}: handoff file is unreadable"
        cause = (
            "The morning turn check wrote today's clean list but this agent cannot "
            "parse it, so something is wrong with the file or the format."
        )
    else:
        headline = f"⛔ {html.escape(_named('clean check'))}: no handoff file"
        cause = (
            "The morning turn check never wrote today's clean list, so there is "
            "likely an error in the morning agent."
        )
    return (
        f"<b>{headline}</b>\n"
        f"<i>{today:%A, %B {_D}} · {html.escape(clock)}</i>\n\n"
        f"{cause}\n\n"
        f"Nothing has been verified today. Every clean is <b>unchecked</b>, and "
        f"that is not the same as every clean being fine.\n\n"
        f"<b>What to do:</b> check logs/launchd-stderr.log, then re-run the "
        f"morning agent with <code>run.py</code>.\n\n"
        f"<code>{html.escape(detail[:300])}</code>"
    )
