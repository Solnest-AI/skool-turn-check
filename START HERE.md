# Turn Check

Solnest AI  |  STR Tools  |  Member edition 1.0

These are working files. Keep the installed folder on a private local drive, outside a shared or synced folder. Do not send your configured folder to support. Keep passwords, tokens, signed URLs, property addresses and guest details out of chat. Use your accounts and the least access available for the task. Verify the account and property before reading live records. Check costs first. The classroom installer adds a release check to Claude Code. Keep the backup separate.

Open this folder in Claude Code. Ask it to read this guide and prepare a single test. Claude runs the commands. The account owner signs in or fills in blank settings locally. The commands below assume uv is installed. On a machine missing uv use the STR Tool Installer lesson first. Each Python environment belongs to its own tool. Use its .venv/bin/python on Mac or .venv/Scripts/python.exe on Windows wherever the instructions say PY. Use Git Bash for bash commands on Windows.

## Practice without accounts

Run `uv run --no-project --python 3.13 python setup_member.py`. It runs practice.py using made-up properties. Look for a missing start at noon and a missing finish at 15:00. No provider or messaging account is needed for practice. The sample does not create a real handoff.

## Connect and test

1. The owner fills .env with their Hospitable personal access token, production Turno API token and partner ID. A regular Turno login alone is insufficient. Leave the job off if access is unavailable. Choose a private Telegram destination, an SMTP mailbox or both. Confirm the recipient. Reports can include sensitive stay information. Leave the unused delivery settings blank. Local times use the computer's clock. Match its timezone with the property and TIMEZONE setting.
2. Use `PY check.py` with no send flag. Verify both property lists, IDs, nearby units and mappings. Copy the two example JSON files without .example only when needed. Keep exclusions specific. A missing mapping is a problem to investigate.
3. Run `PY run.py --dry-run` and inspect today's markdown in handoff. It skips messages but refreshes that local handoff. Run `PY verify.py --at 12:00 --dry-run` and again at 15:00. Verify the handoff date and project in Turno. The clock override changes the question, not the underlying live data. Resolve gaps before relying on alerts.
4. With explicit permission to send one test to the chosen recipient, use `PY check.py --send-test` and confirm receipt. With permission for recurring delivery, run `PY scripts/schedule.py install`. Check `PY scripts/schedule.py status`. The morning job runs at 07:00, checks today and the next three days, and writes the afternoon handoff. Noon checks starts and can be quiet. 15:00 checks finishes. If the Mac slept through the intended time, look at the actual run time and handoff date. A quiet channel does not prove a job ran. Check logs and a real delivery.
5. Stop with `PY scripts/schedule.py remove` and verify status. Keep logs and settings private. Removing jobs cannot recall messages or revoke tokens. There is no independent uptime monitor. The scripts read Hospitable and Turno. They do not modify cleaning assignments or bookings.
