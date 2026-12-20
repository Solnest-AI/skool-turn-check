"""run.py — the 7am entrypoint.

    python run.py                 fetch, analyse, send Telegram + email, write log
    python run.py --dry-run       everything except sending; prints the report
    python run.py --date 2026-08-13   pretend it is another day (testing)
    python run.py --no-email      Telegram only
    python run.py --no-telegram   email only

This agent is READ ONLY. It never writes to Hospitable or to Turno.

Failure is loud by design. If either API breaks, it sends an explicit FAILED
message instead of going quiet, because a silent morning would be indistinguishable
from an all-clear.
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
import rules
import sources

log = logging.getLogger("turncheck.run")


def load_flags() -> dict[str, str]:
    """Cleaner reliability notes, carried into the handoff for the verifier."""
    if not config.CLEANER_FLAGS_FILE.exists():
        return {}
    try:
        return dict((json.loads(config.CLEANER_FLAGS_FILE.read_text(encoding="utf-8")).get("flags") or {}))
    except (json.JSONDecodeError, OSError) as exc:
        log.warning("could not read %s: %s", config.CLEANER_FLAGS_FILE, exc)
        return {}


def load_exempt_ids() -> set[str]:
    """Hospitable properties intentionally not managed in Turno."""
    if not config.EXEMPT_FILE.exists():
        return set()
    try:
        data = json.loads(config.EXEMPT_FILE.read_text(encoding="utf-8"))
        return set((data.get("exempt") or {}).keys())
    except (json.JSONDecodeError, OSError) as exc:
        log.warning("could not read %s: %s", config.EXEMPT_FILE, exc)
        return set()


def write_log(text: str, today: dt.date) -> None:
    config.LOG_DIR.mkdir(parents=True, exist_ok=True)
    (config.LOG_DIR / f"{today:%Y-%m-%d}-turn-check.md").write_text(text, encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Daily turn check (Hospitable + Turno, read only)")
    parser.add_argument("--dry-run", action="store_true", help="print, do not send")
    parser.add_argument("--date", help="override today (YYYY-MM-DD)")
    parser.add_argument("--no-email", action="store_true")
    parser.add_argument("--no-telegram", action="store_true")
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )

    today = dt.date.fromisoformat(args.date) if args.date else dt.date.today()

    try:
        snapshot = sources.collect(
            today, config.LOOKAHEAD_DAYS, config.STALE_LOOKBACK_DAYS
        )
        analysis = rules.analyze(
            snapshot,
            today,
            lookahead_days=config.LOOKAHEAD_DAYS,
            stale_lookback_days=config.STALE_LOOKBACK_DAYS,
            exempt_ids=load_exempt_ids(),
        )
    except Exception as exc:  # noqa: BLE001 — surface, never swallow
        detail = f"{type(exc).__name__}: {exc}"
        log.error("run failed: %s\n%s", detail, traceback.format_exc())
        if not args.dry_run and not args.no_telegram:
            deliver.send_alert(report.failure_message(detail, today))
        else:
            print(report.failure_message(detail, today), file=sys.stderr)
        return 1

    tg = report.telegram(analysis, today, config.LOOKAHEAD_DAYS)
    md = report.markdown(analysis, today, config.LOOKAHEAD_DAYS)
    subject = report.subject(analysis, today)

    write_log(md, today)

    # Hand today's cleans to the afternoon verifier. Written on every run,
    # dry-run included: an absent file is how verify.py knows this run died.
    rows = handoff.build_rows(analysis, today)
    handoff_path = handoff.write(rows, today, load_flags())
    log.info("handoff written: %s (%d cleans today)", handoff_path, len(rows))

    if args.dry_run:
        print(md)
        print(f"\n--- subject: {subject}")
        print(f"--- would send to: {config.delivery_label()}")
        print("--- DRY RUN, nothing sent")
        return 0

    send_tg = not args.no_telegram and config.telegram_enabled()
    send_mail = not args.no_email and config.email_enabled()
    if not (send_tg or send_mail):
        log.error("nothing sent: no Telegram or email is set up in %s", config.ENV_FILE)
        return 1

    ok = True
    if send_tg:
        ok &= deliver.send_telegram(tg)
    if send_mail:
        ok &= deliver.send_email(
            subject, report.email_html(analysis, today, config.LOOKAHEAD_DAYS)
        )

    counts = {
        "checkouts": len(analysis.roster_checkouts),
        "checkins": len(analysis.roster_checkins),
        "findings": len(analysis.findings),
    }
    log.info("run complete %s delivered=%s", counts, ok)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
