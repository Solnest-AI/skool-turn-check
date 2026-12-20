#!/usr/bin/env python3
"""Run the checks by themselves every day, or stop them.

    "$PY" scripts/schedule.py install   start the daily schedule (safe to run again)
    "$PY" scripts/schedule.py remove    stop it and remove it
    "$PY" scripts/schedule.py status    say what is scheduled

Times come from .env: MORNING_TIME (default 07:00) runs run.py, and each time in
VERIFY_TIMES (default 12:00,15:00) runs verify.py. After changing them, run
`install` again.

Mac: two launchd agents in ~/Library/LaunchAgents (they run while you are
logged in, and a run missed while the Mac slept happens when it wakes).
Windows: Task Scheduler tasks for your user. Linux: prints the crontab lines.

The jobs only run this folder's own run.py and verify.py, which are read only.
Standard library only. TURN_CHECK_LABEL changes the job name prefix and
--no-load writes the files without starting them (both for tests).
"""
from __future__ import annotations

import argparse
import os
import plistlib
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
LABEL = os.environ.get("TURN_CHECK_LABEL") or "com.solnest.turn-check"
JOBS = ("morning", "verify")
TASK_PREFIX = "Solnest Turn Check"


def _times() -> dict[str, list[tuple[int, int]]]:
    """{'morning': [(7, 0)], 'verify': [(12, 0), (15, 0)]} from .env."""
    import config

    def parse(text: str) -> tuple[int, int]:
        m = re.fullmatch(r"\s*(\d{1,2}):(\d{2})\s*", text)
        if not m or int(m.group(1)) > 23 or int(m.group(2)) > 59:
            raise SystemExit(f"[schedule] '{text}' is not a time like 07:00. Fix it in .env and run this again.")
        return int(m.group(1)), int(m.group(2))

    return {"morning": [parse(config.MORNING_TIME)], "verify": [parse(t) for t in config.VERIFY_TIMES]}


def _python() -> Path:
    for rel in (".venv/bin/python", ".venv/Scripts/python.exe"):
        if (ROOT / rel).is_file():
            return ROOT / rel
    raise SystemExit("[schedule] no .venv in this folder yet. Run: uv run --no-project --python 3.13 python setup_member.py")


def _script(job: str) -> Path:
    return ROOT / ("run.py" if job == "morning" else "verify.py")


def _clock(times) -> str:
    return ", ".join(f"{h:02d}:{m:02d}" for h, m in times)


# ── macOS ──────────────────────────────────────────────────────────────
def _plist(job: str) -> Path:
    return Path.home() / "Library" / "LaunchAgents" / f"{LABEL}.{job}.plist"


def _launchctl(*args: str) -> int:
    return subprocess.run(["launchctl", *args], capture_output=True, text=True).returncode


def mac_install(load: bool) -> None:
    times = _times()
    py = _python()
    (ROOT / "logs").mkdir(exist_ok=True)
    for job in JOBS:
        plist = _plist(job)
        plist.parent.mkdir(parents=True, exist_ok=True)
        data = {
            "Label": f"{LABEL}.{job}",
            "ProgramArguments": [str(py), "-u", str(_script(job))],
            "WorkingDirectory": str(ROOT),
            "StartCalendarInterval": [{"Hour": h, "Minute": m} for h, m in times[job]],
            "EnvironmentVariables": {"PATH": "/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin", "HOME": str(Path.home())},
            "ProcessType": "Background",
            "StandardOutPath": str(ROOT / "logs" / "launchd-stdout.log"),
            "StandardErrorPath": str(ROOT / "logs" / "launchd-stderr.log"),
        }
        with plist.open("wb") as f:
            plistlib.dump(data, f)
        if load:
            target = f"gui/{os.getuid()}"
            _launchctl("bootout", f"{target}/{LABEL}.{job}")
            if _launchctl("bootstrap", target, str(plist)) != 0:
                raise SystemExit(f"[schedule] macOS would not load {plist.name}. Nothing is scheduled for '{job}'.")
            _launchctl("enable", f"{target}/{LABEL}.{job}")
        print(f"[schedule] {job}: every day at {_clock(times[job])}" + ("" if load else " (written, not started)"))


def mac_remove() -> None:
    for job in JOBS:
        _launchctl("bootout", f"gui/{os.getuid()}/{LABEL}.{job}")
        _plist(job).unlink(missing_ok=True)
    print("[schedule] stopped and removed")


def mac_status() -> int:
    found = 0
    for job in JOBS:
        if not _plist(job).is_file():
            print(f"[schedule] {job}: not scheduled")
            continue
        with _plist(job).open("rb") as f:
            data = plistlib.load(f)
        times = [(d["Hour"], d["Minute"]) for d in data.get("StartCalendarInterval", [])]
        loaded = _launchctl("print", f"gui/{os.getuid()}/{LABEL}.{job}") == 0
        here = data.get("WorkingDirectory") == str(ROOT)
        print(f"[schedule] {job}: every day at {_clock(times)}"
              + ("" if loaded else " (NOT loaded: run install again)")
              + ("" if here else f" (points at another folder: {data.get('WorkingDirectory')})"))
        found += loaded
    return 0 if found == len(JOBS) else 1


# ── Windows ────────────────────────────────────────────────────────────
def _tasks() -> list[tuple[str, str, tuple[int, int]]]:
    times = _times()
    out = [(f"{TASK_PREFIX} Morning", "morning", times["morning"][0])]
    out += [(f"{TASK_PREFIX} Verify {i}", "verify", t) for i, t in enumerate(times["verify"], 1)]
    return out


def _existing_tasks() -> list[str]:
    r = subprocess.run(["schtasks", "/Query", "/FO", "CSV", "/NH"], capture_output=True, text=True)
    names = re.findall(r'"\\?(' + re.escape(TASK_PREFIX) + r'[^"]*)"', r.stdout or "")
    return sorted(set(names))


def win_install(load: bool) -> None:
    py = _python()
    pyw = py.with_name("pythonw.exe")       # no console window flashing up
    exe = pyw if pyw.is_file() else py
    win_remove(quiet=True)
    for name, job, (h, m) in _tasks():
        cmd = ["schtasks", "/Create", "/F", "/SC", "DAILY", "/ST", f"{h:02d}:{m:02d}", "/TN", name,
               "/TR", f'"{exe}" "{_script(job)}"']
        if load:
            r = subprocess.run(cmd, capture_output=True, text=True)
            if r.returncode != 0:
                raise SystemExit(f"[schedule] Windows would not create '{name}': {(r.stderr or r.stdout).strip()[:300]}")
        print(f"[schedule] {name}: every day at {h:02d}:{m:02d}" + ("" if load else " (not created)"))


def win_remove(quiet: bool = False) -> None:
    for name in _existing_tasks():
        subprocess.run(["schtasks", "/Delete", "/F", "/TN", name], capture_output=True, text=True)
    if not quiet:
        print("[schedule] stopped and removed")


def win_status() -> int:
    names = _existing_tasks()
    for name in names:
        print(f"[schedule] {name}: scheduled")
    if not names:
        print("[schedule] not scheduled")
    return 0 if names else 1


# ── anything else ──────────────────────────────────────────────────────
def other(_load: bool = True) -> None:
    times, py = _times(), _python()
    print("[schedule] This computer is not a Mac or Windows. Add these lines to your crontab (crontab -e):")
    for job in JOBS:
        for h, m in times[job]:
            print(f'{m} {h} * * * cd "{ROOT}" && "{py}" {_script(job).name} >> logs/cron.log 2>&1')


def main() -> int:
    ap = argparse.ArgumentParser(description="Schedule the daily turn check.")
    ap.add_argument("action", choices=["install", "remove", "status"])
    ap.add_argument("--no-load", action="store_true", help="write the job files only (tests)")
    args = ap.parse_args()
    mac, win = sys.platform == "darwin", os.name == "nt"
    if args.action == "install":
        (mac_install if mac else win_install if win else other)(not args.no_load)
    elif args.action == "remove":
        (mac_remove if mac else win_remove if win else lambda: print("[schedule] remove the lines from your crontab"))()
    else:
        return mac_status() if mac else win_status() if win else 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
