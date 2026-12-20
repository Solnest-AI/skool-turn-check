"""deliver.py — outbound only. Telegram message and email.

Telegram uses the member's own bot. Email goes out through the member's own
mailbox over SMTP (for Gmail: an app password), so there is no Google sign-in
to set up. Both are set in .env.

Each sender returns True/False instead of raising, so one dead channel cannot
stop the other from getting the report out.
"""
from __future__ import annotations

import logging
import re
import smtplib
import ssl
from email.mime.text import MIMEText

import requests

import config

log = logging.getLogger("turncheck.deliver")


def send_telegram(text: str, chat_id: str | int | None = None) -> bool:
    """Post an HTML message to Telegram. Returns success."""
    try:
        token = config.telegram_token()
    except config.ConfigError as exc:
        log.error("telegram credentials unavailable: %s", exc)
        return False
    target = chat_id or config.TELEGRAM_CHAT_ID
    if not target:
        log.error("TELEGRAM_CHAT_ID is missing in %s", config.ENV_FILE)
        return False
    try:
        resp = requests.post(
            f"https://api.telegram.org/bot{token}/sendMessage",
            json={
                "chat_id": target,
                "text": text,
                "parse_mode": "HTML",
                "disable_web_page_preview": True,
            },
            timeout=30,
        )
        if resp.status_code != 200:
            log.error("telegram send failed %s: %s", resp.status_code, resp.text[:300])
            return False
        return True
    except requests.RequestException as exc:
        # The request URL holds the bot token, so only the error type is logged.
        log.error("telegram send errored: %s", type(exc).__name__)
        return False


def send_email(subject: str, body_html: str, to: list[str] | None = None) -> bool:
    """Send the report over SMTP. Returns success."""
    recipients = to or config.EMAIL_TO
    if not config.email_enabled():
        log.error("email is not set up in %s (SMTP_HOST, EMAIL_TO)", config.ENV_FILE)
        return False
    try:
        message = MIMEText(body_html, "html", "utf-8")
        message["To"] = ", ".join(recipients)
        message["From"] = config.EMAIL_FROM
        message["Subject"] = subject
        context = ssl.create_default_context()
        if config.SMTP_PORT == 465:
            server = smtplib.SMTP_SSL(config.SMTP_HOST, config.SMTP_PORT, timeout=30, context=context)
        else:
            server = smtplib.SMTP(config.SMTP_HOST, config.SMTP_PORT, timeout=30)
            server.starttls(context=context)
        with server:
            if config.SMTP_USER:
                server.login(config.SMTP_USER, config.smtp_password())
            server.sendmail(config.EMAIL_FROM, recipients, message.as_string())
        return True
    except Exception as exc:  # noqa: BLE001 — a dead channel must not kill the run
        log.error("email send failed: %s", exc)
        return False


def send_alert(text: str) -> bool:
    """An alert that must reach a human: Telegram when it is set up, and email
    when Telegram is not set up or did not go through. `text` is Telegram HTML;
    its first line becomes the email subject."""
    if config.telegram_enabled() and send_telegram(text):
        return True
    if config.email_enabled():
        subject = re.sub(r"<[^>]+>", "", text.splitlines()[0]) if text else "Turn check"
        return send_email(subject, text.replace("\n", "<br>\n"))
    if not config.telegram_enabled():
        log.error("nowhere to send: set up Telegram or email in %s", config.ENV_FILE)
    return False
