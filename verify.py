"""verify.py — the afternoon entrypoint. Did today's cleans actually happen?

    python verify.py --dry-run            print, send nothing
    python verify.py                      the real thing (phase from the clock)
    python verify.py --phase started      force the noon question
    python verify.py --phase finished     force the 15:00 question
    python verify.py --date 2026-08-20 --at 12:00 --dry-run

Reads the handoff file the 7:00 run wrote, and Turno. Never calls Hospitable:
the guest context it needs travelled in the handoff file.

READ ONLY, like the morning agent. It never writes to Turno.

Two silences are refused. If the check itself breaks, it says so. If there is no
handoff file at all, it says that too, because "nothing to check" and "nothing
wrong" look identical from the outside and only one of them is safe.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import logging
import sys
import traceback

import config
import deliver
import handoff
import report
import sources
import verify_rules

log = logging.getLogger("turncheck.verify")


def load_flags() -> dict[str, str]:
    """Cleaners whose app usage is unreliable. Absent file means no flags."""
    if not config.CLEANER_FLAGS_FILE.exists():
        return {}
    try:
        data = json.loads(config.CLEANER_FLAGS_FILE.read_text(encoding="utf-8"))
        return dict(data.get("flags") or {})
    except (json.JSONDecodeError, OSError) as exc:
        log.warning("could not read %s: %s", config.CLEANER_FLAGS_FILE, exc)
        return {}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Afternoon clean check (Turno, read only)")
    parser.add_argument("--dry-run", action="store_true", help="print, do not send")
    parser.add_argument("--date", help="override today (YYYY-MM-DD)")
    parser.add_argument("--at", help="override the clock label (HH:MM)")
    parser.add_argument(
        "--phase",
        choices=[verify_rules.PHASE_STARTED, verify_rules.PHASE_FINISHED],
        help="force the question. Default: from the clock.",
    )
    parser.add_argument("--no-telegram", action="store_true")
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )

    now = dt.datetime.now()
    if args.at:
        hour, _, minute = args.at.partition(":")
        now = now.replace(hour=int(hour), minute=int(minute or 0))
    today = dt.date.fromisoformat(args.date) if args.date else now.date()
    clock = args.at or f"{now:%H:%M}"
    phase = args.phase or verify_rules.phase_for(now, config.PHASE_CUTOVER_HOUR)

    sending = not args.dry_run and not args.no_telegram

    # --- the roster the morning run handed over -------------------------------
    try:
        rows = handoff.read(today)
    except handoff.HandoffError as exc:
        # Missing and unreadable are different faults. Say which one.
        exists = handoff.path_for(today).exists()
        log.error("no handoff to verify (file exists=%s): %s", exists, exc)
        message = report.handoff_missing_message(today, clock, str(exc), exists=exists)
        if sending:
            deliver.send_alert(message)
        else:
            print(message)
        return 1

    # --- what Turno says right now -------------------------------------------
    try:
        turns = sources.Turno().turns(today, today, {})
    except Exception as exc:  # noqa: BLE001 — surface, never swallow
        detail = f"{type(exc).__name__}: {exc}"
        log.error("verify failed: %s\n%s", detail, traceback.format_exc())
        message = report.verify_failure_message(detail, today, clock)
        if sending:
            deliver.send_alert(message)
        else:
            print(message, file=sys.stderr)
        return 1

    known = {r.project_id for r in rows}
    rows = verify_rules.merge_new_cleans(rows, turns, today)
    verification = verify_rules.verify(
        rows=rows,
        turns_by_id={t.project_id: t for t in turns},
        phase=phase,
        flags=load_flags(),
        tz_name=config.TIMEZONE,
        known_project_ids=known,
    )

    message = report.verify_telegram(verification, today, clock)

    # One alert per clean per kind per day. The 15:00 question is a different
    # kind from the 12:00 one, so an escalation is never swallowed as a repeat.
    already = handoff.already_alerted(today)
    fresh = [f for f in verification.findings if (f.kind, f.project_id) not in already]
    # 15:00 always reports, even when clear: a dead verifier must not read as a quiet day.
    worth_sending = bool(fresh) or phase == verify_rules.PHASE_FINISHED

    if args.dry_run:
        print(message)
        print(f"\n--- phase: {phase} · clock: {clock} · findings: {len(verification.findings)}"
              f" (new: {len(fresh)})")
        print(f"--- would {'SEND to ' + config.delivery_label() if worth_sending else 'STAY SILENT'}")
        print("--- DRY RUN, nothing sent, handoff file untouched")
        return 0

    ok = True
    sent = False
    if worth_sending and not args.no_telegram:
        ok = deliver.send_alert(message)
        sent = ok

    lines = []
    for line in report.verify_log_lines(verification, clock):
        if " | alerted | " in line and not worth_sending:
            line = line.replace(" | alerted | ", " | repeat | ", 1)
        lines.append(line)
    handoff.append_log(today, lines)

    log.info(
        "verify complete phase=%s rows=%d findings=%d sent=%s",
        phase, len(verification.rows), len(verification.findings), sent,
    )
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
