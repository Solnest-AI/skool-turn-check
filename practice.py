"""Run both turnover checks with fabricated records. No credentials or delivery."""
from sources import Property,Reservation,Snapshot,Turn
import rules,verify_rules,report,handoff,datetime as dt,json
from pathlib import Path
FIXTURE=Path(__file__).parent/'tests/fixtures/sample_2026-08-13.json'
def load_fixture() -> Snapshot:
    raw = json.loads(FIXTURE.read_text())
    return Snapshot(
        hospitable_properties=[Property(**p) for p in raw["hospitable_properties"]],
        turno_properties=[Property(**p) for p in raw["turno_properties"]],
        reservations=[
            Reservation(**{**r,
                           "check_in": dt.date.fromisoformat(r["check_in"]),
                           "check_out": dt.date.fromisoformat(r["check_out"])})
            for r in raw["reservations"]
        ],
        turns=[
            Turn(**{**t, "scheduled": dt.date.fromisoformat(t["scheduled"])})
            for t in raw["turns"]
        ],
        booking_links={k: int(v) for k, v in raw["booking_links"].items()},
    )
day=dt.date(2026,8,13)
snap=load_fixture()
a=rules.analyze(snap,day,lookahead_days=3,stale_lookback_days=1,exempt_ids=set())
print(report.markdown(a,day,3))
rows=handoff.parse(handoff.render(handoff.build_rows(a,day),day))
for clock,phase in [('12:00','started'),('15:00','finished')]:
 v=verify_rules.verify(rows,{t.project_id:t for t in snap.turns},phase,{},'America/Vancouver')
 print(clock,report.verify_headline(v))
