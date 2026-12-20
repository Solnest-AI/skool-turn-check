"""config.py — keys and settings for the turn check.

Everything the member owns lives in this folder and is never touched by an update:

  .env                 keys (Hospitable, Turno, Telegram, email) and settings
  turno_exempt.json    properties cleaned outside Turno          (optional)
  cleaner_flags.json   notes about cleaners who skip the app     (optional)
  handoff/  logs/      what the checks wrote

Nothing about a portfolio is built in. Property lists are fetched live on every
run, and both JSON files are empty until the member adds to them.
"""
from __future__ import annotations

import os
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent
# TURN_CHECK_ENV_FILE points at another .env (tests only).
ENV_FILE = Path(os.environ.get("TURN_CHECK_ENV_FILE") or PROJECT_DIR / ".env")

# --- API endpoints -----------------------------------------------------------
HOSPITABLE_BASE_URL = "https://public.api.hospitable.com/v2"
TURNO_PRODUCTION_URL = "https://api.turnoverbnb.com/v2"


class ConfigError(RuntimeError):
    """A required key or setting is missing or unreadable."""


def _read_env_file(path: Path) -> dict[str, str]:
    """Parse a .env file into a dict. Tolerates comments, blanks, quotes."""
    out: dict[str, str] = {}
    try:
        text = path.read_text(encoding="utf-8-sig")
    except OSError:
        return out
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        out[key.strip()] = value.strip().strip('"').strip("'")
    return out


_FILE = _read_env_file(ENV_FILE)


def setting(key: str, default: str = "") -> str:
    """A value from the environment, then .env. A PASTE_... placeholder counts as empty."""
    value = (os.environ.get(key) or _FILE.get(key) or "").strip()
    if not value or value.upper().startswith("PASTE_"):
        return default
    return value


def _require(key: str) -> str:
    value = setting(key)
    if not value:
        raise ConfigError(f"{key} is missing or empty in {ENV_FILE}")
    return value


def _int(key: str, default: int) -> int:
    try:
        return int(setting(key, str(default)))
    except ValueError:
        return default


def _list(key: str) -> list[str]:
    return [v.strip() for v in setting(key).split(",") if v.strip()]


# --- delivery ----------------------------------------------------------------
BUSINESS_NAME = setting("BUSINESS_NAME")        # shown in report titles, optional
TELEGRAM_CHAT_ID = setting("TELEGRAM_CHAT_ID")
EMAIL_TO = _list("EMAIL_TO")
EMAIL_FROM = setting("EMAIL_FROM") or setting("SMTP_USER")
SMTP_HOST = setting("SMTP_HOST")
SMTP_PORT = _int("SMTP_PORT", 587)
SMTP_USER = setting("SMTP_USER")

# --- behaviour ---------------------------------------------------------------
LOOKAHEAD_DAYS = _int("LOOKAHEAD_DAYS", 3)   # today + N days for the forward-looking checks
STALE_LOOKBACK_DAYS = 1                      # how far back the "never completed" check reaches
COORD_MATCH_METRES = 100.0                   # Hospitable <-> Turno property pairing tolerance
TIMEZONE = setting("TIMEZONE")               # "" = this computer's own time zone

LOG_DIR = PROJECT_DIR / "logs"
EXEMPT_FILE = PROJECT_DIR / "turno_exempt.json"

# --- afternoon verifier ------------------------------------------------------
HANDOFF_DIR = PROJECT_DIR / "handoff"          # the morning run writes here, the verifier reads it
CLEANER_FLAGS_FILE = PROJECT_DIR / "cleaner_flags.json"
PHASE_CUTOVER_HOUR = _int("PHASE_CUTOVER_HOUR", 14)  # before it the question is "started", after it "finished"

# --- schedule (read by scripts/schedule.py) ----------------------------------
MORNING_TIME = setting("MORNING_TIME", "07:00")
VERIFY_TIMES = _list("VERIFY_TIMES") or ["12:00", "15:00"]


def hospitable_credentials() -> dict[str, str]:
    """Bearer token for the Hospitable public API."""
    return {"api_key": _require("HOSPITABLE_API_KEY")}


def turno_credentials() -> dict[str, str]:
    """Bearer JWT + partner id for the Turno External API v2.

    Refuses to run against sandbox: this agent reports on live cleaning
    schedules, and a sandbox 'all clear' would be a dangerous lie.
    """
    env_name = setting("TURNO_ENV", "production").lower()
    if env_name != "production":
        raise ConfigError(
            f"TURNO_ENV is {env_name!r} in {ENV_FILE}. This agent reports on live "
            "cleaning schedules and must not run against sandbox data."
        )
    return {
        "token": _require("TURNO_API_TOKEN"),
        "partner_id": _require("TURNO_PARTNER_ID"),
        "base_url": TURNO_PRODUCTION_URL,
    }


def telegram_token() -> str:
    return _require("TELEGRAM_BOT_TOKEN")


def telegram_enabled() -> bool:
    return bool(setting("TELEGRAM_BOT_TOKEN") and TELEGRAM_CHAT_ID)


def email_enabled() -> bool:
    return bool(SMTP_HOST and EMAIL_TO and EMAIL_FROM)


def smtp_password() -> str:
    return setting("SMTP_PASSWORD")


def delivery_label() -> str:
    """Where reports go, in words, with no key in it."""
    parts = []
    if telegram_enabled():
        parts.append(f"Telegram chat {TELEGRAM_CHAT_ID}")
    if email_enabled():
        parts.append("email to " + ", ".join(EMAIL_TO))
    return " and ".join(parts) or "NOWHERE (no Telegram or email set up in .env)"
