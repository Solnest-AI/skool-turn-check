"""check.py — is everything connected? Read only, sends nothing unless asked.

    python check.py              keys present, both platforms answer, properties paired
    python check.py --send-test  the same, then one test message to Telegram / email

Prints every Hospitable property with its id. That id is what goes into
turno_exempt.json for a property that is cleaned outside Turno.

Never prints a key. Exit code 0 means every check passed.
"""
from __future__ import annotations

import argparse
import datetime as dt
import sys

import config
import deliver
import rules
import sources


def _line(ok: bool, label: str, detail: str = "") -> bool:
    print(f"  {'OK  ' if ok else 'FAIL'}  {label}" + (f": {detail}" if detail else ""))
    return ok


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Turn check connection test (read only)")
    parser.add_argument("--send-test", action="store_true", help="also send one test message")
    args = parser.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass

    good = True
    print("Keys and settings (.env)")
    if not config.ENV_FILE.exists():
        _line(False, ".env", f"not found at {config.ENV_FILE}")
        return 1
    for key in ("HOSPITABLE_API_KEY", "TURNO_API_TOKEN", "TURNO_PARTNER_ID"):
        good &= _line(bool(config.setting(key)), key, "" if config.setting(key) else "missing")
    delivery = config.telegram_enabled() or config.email_enabled()
    good &= _line(delivery, "where reports go", config.delivery_label())

    hosp_props, turno_props = [], []
    print("\nHospitable")
    try:
        hosp_props = sources.Hospitable().properties()
        _line(True, "connected", f"{len(hosp_props)} properties")
    except Exception as exc:  # noqa: BLE001 — report every failure, never crash
        good = _line(False, "not connected", f"{type(exc).__name__}: {str(exc)[:200]}")

    print("\nTurno")
    try:
        turno_props = sources.Turno().properties()
        _line(True, "connected", f"{len(turno_props)} properties")
    except Exception as exc:  # noqa: BLE001
        good = _line(False, "not connected", f"{type(exc).__name__}: {str(exc)[:200]}")

    if hosp_props:
        exempt = set()
        try:
            import run
            exempt = run.load_exempt_ids()
        except Exception:  # noqa: BLE001
            pass
        pairings, unmatched_h, unmatched_t = rules.build_pairings(
            hosp_props, turno_props, config.COORD_MATCH_METRES
        )
        paired = {p.hospitable.id: p.turno.name for p in pairings}
        print("\nYour properties (Hospitable id, name, how it is covered)")
        for p in sorted(hosp_props, key=lambda p: p.name):
            if p.id in exempt:
                how = "exempt (cleaned outside Turno)"
            elif p.id in paired:
                how = f"matched to Turno '{paired[p.id]}'"
            else:
                how = "NOT in Turno (connect it, or add it to turno_exempt.json)"
            print(f"  {p.id}  {p.name}  ->  {how}")
        for p in unmatched_t:
            print(f"  (Turno only)  {p.name}  ->  no matching Hospitable property")

    if args.send_test:
        print("\nTest message")
        text = (f"<b>{report_name()} test</b>\n<i>{dt.date.today():%Y-%m-%d}</i>\n\n"
                "This is a test. Your turn check can reach you here.")
        if config.telegram_enabled():
            good &= _line(deliver.send_telegram(text), "Telegram")
        if config.email_enabled():
            good &= _line(deliver.send_email("Turn check test", text.replace("\n", "<br>")), "email")

    print("\n" + ("All good." if good else "Something needs fixing (see FAIL above)."))
    return 0 if good else 1


def report_name() -> str:
    return f"{config.BUSINESS_NAME} turn check" if config.BUSINESS_NAME else "Turn check"


if __name__ == "__main__":
    raise SystemExit(main())
