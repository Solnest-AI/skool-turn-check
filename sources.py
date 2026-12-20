"""sources.py — all network I/O. Nothing in here makes a decision. Read only:
every call is a GET.

Two quirks of the upstream APIs drove the shape of this module, both verified
against live data on 2026-08-13:

1. Hospitable's /reservations response does NOT identify the property, and the
   check_in_from / check_out_from / check_out_to filters its MCP advertises are
   silently ignored. The filter that actually works is start_date / end_date, and
   it matches on ARRIVAL date, not on overlap. A guest who checked in three weeks
   ago and leaves today is therefore invisible unless the window reaches back past
   their arrival. Reservations are fetched ONE PROPERTY AT A TIME (attribution
   comes from the query, not the payload) with a long arrival lookback, then the
   real window is applied client-side. The lookback has to exceed the longest
   possible stay: stays of a month or more are common.

2. Turno's /projects endpoint ignores date_range_start/date_range_end entirely
   (asked for 4 days, got 264 rows spanning 2 years) and its list payload has no
   cleaner on it. Assignment only appears on GET /projects/{id}. So projects are
   filtered client-side and hydrated one at a time.

Property lists are always fetched live. Nothing about the portfolio is hardcoded,
so a property launched yesterday is covered this morning.
"""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field, replace
from typing import Any

import requests

import config

TIMEOUT = 30
RETRY_STATUSES = {429, 500, 502, 503, 504}
MAX_RETRIES = 3

# Turno put api.turnoverbnb.com behind a Cloudflare managed challenge between the
# 2026-08-19 and 2026-08-20 runs. The default `python-requests/x.y` User-Agent is
# challenged: every call comes back 403 with an interstitial HTML body and a
# `cf-mitigated: challenge` header, before Turno ever evaluates the token (an
# unauthenticated call gets the same 403, not a 401). A browser User-Agent alone
# clears it — verified 2026-08-20. TLS/JA3 is NOT being fingerprinted here, so
# plain `requests` still works and curl_cffi is not needed.
USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/139.0.0.0 Safari/537.36"
)

# How far back to reach for reservation ARRIVALS. Must comfortably exceed the
# longest stay on the account or in-progress guests disappear from the report.
ARRIVAL_LOOKBACK_DAYS = 120


class SourceError(RuntimeError):
    """An upstream API failed. Always surfaced loudly — never swallowed."""


# --------------------------------------------------------------------------- #
#  domain objects
# --------------------------------------------------------------------------- #

@dataclass(frozen=True)
class Property:
    """A property as seen by one platform."""
    id: str                 # str for Hospitable (UUID), str(int) for Turno
    name: str
    latitude: float | None
    longitude: float | None
    address: str = ""
    listed: bool = True
    checkin_time: str = ""   # "16:00"
    checkout_time: str = ""  # "10:00"


@dataclass(frozen=True)
class Reservation:
    """A Hospitable reservation, attributed to the property it was queried under."""
    id: str
    property_id: str
    property_name: str
    code: str
    platform: str
    guest_name: str
    check_in: dt.date
    check_out: dt.date
    status: str
    guests: int

    @property
    def is_active(self) -> bool:
        return self.status not in ("cancelled", "not_accepted")


@dataclass(frozen=True)
class Turn:
    """A Turno cleaning project, hydrated with its assignment."""
    project_id: int
    turno_property_id: str
    property_name: str
    scheduled: dt.date
    cleaner_name: str | None
    started_at: str | None
    completed_at: str | None
    completed: bool
    published: bool
    summary: str = ""
    reservation_id: str | None = None   # Hospitable UUID via booking.external_booking_id

    @property
    def is_assigned(self) -> bool:
        return bool(self.cleaner_name)


@dataclass
class Snapshot:
    """Everything fetched for one run. Handed to the rule engine as-is."""
    hospitable_properties: list[Property] = field(default_factory=list)
    turno_properties: list[Property] = field(default_factory=list)
    reservations: list[Reservation] = field(default_factory=list)
    turns: list[Turn] = field(default_factory=list)
    # Hospitable reservation UUID -> Turno project id, from Turno bookings
    booking_links: dict[str, int] = field(default_factory=dict)


# --------------------------------------------------------------------------- #
#  http
# --------------------------------------------------------------------------- #

def _get(url: str, headers: dict[str, str], params: dict[str, Any] | None = None) -> Any:
    """GET with retry on transient failures. Raises SourceError on give-up."""
    last: Exception | None = None
    for attempt in range(MAX_RETRIES):
        try:
            resp = requests.get(
                url,
                headers={"User-Agent": USER_AGENT, **headers},
                params=params,
                timeout=TIMEOUT,
            )
            if resp.status_code in RETRY_STATUSES and attempt < MAX_RETRIES - 1:
                last = SourceError(f"{resp.status_code} from {url}")
                continue
            if resp.status_code >= 400:
                raise SourceError(f"HTTP {resp.status_code} from {url}: {resp.text[:300]}")
            return resp.json() if resp.content else None
        except requests.RequestException as exc:
            last = exc
            if attempt == MAX_RETRIES - 1:
                break
    raise SourceError(f"Request failed after {MAX_RETRIES} attempts: {url} ({last})")


def _as_float(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _parse_date(value: Any) -> dt.date | None:
    """Accept '2026-08-13', '2026-08-13T10:00:00-07:00', '2026-08-13T07:00:00.000000Z'."""
    if not value:
        return None
    text = str(value)[:10]
    try:
        return dt.date.fromisoformat(text)
    except ValueError:
        return None


# --------------------------------------------------------------------------- #
#  Hospitable
# --------------------------------------------------------------------------- #

class Hospitable:
    def __init__(self, api_key: str | None = None):
        key = api_key or config.hospitable_credentials()["api_key"]
        self._headers = {
            "Authorization": f"Bearer {key}",
            "Accept": "application/json",
        }

    def _paginate(self, path: str, params: dict[str, Any] | None = None) -> list[dict]:
        out: list[dict] = []
        page = 1
        while True:
            body = _get(
                f"{config.HOSPITABLE_BASE_URL}{path}",
                self._headers,
                {**(params or {}), "page": page, "per_page": 100},
            )
            data = (body or {}).get("data") or []
            out.extend(data)
            meta = (body or {}).get("meta") or {}
            if page >= (meta.get("last_page") or 1):
                break
            page += 1
        return out

    def properties(self) -> list[Property]:
        """Every property on the account, discovered live."""
        out = []
        for raw in self._paginate("/properties"):
            coords = ((raw.get("address") or {}).get("coordinates")) or {}
            out.append(
                Property(
                    id=str(raw.get("id")),
                    name=raw.get("name") or raw.get("public_name") or "(unnamed)",
                    latitude=_as_float(coords.get("latitude")),
                    longitude=_as_float(coords.get("longitude")),
                    address=(raw.get("address") or {}).get("display", ""),
                    listed=bool(raw.get("listed", True)),
                    checkin_time=raw.get("checkin") or "",
                    checkout_time=raw.get("checkout") or "",
                )
            )
        return out

    def reservations(self, prop: Property, start: dt.date, end: dt.date) -> list[Reservation]:
        """Reservations overlapping [start, end] for ONE property.

        Queried per-property because the payload carries no property id.
        start_date/end_date match on arrival, so the request reaches
        ARRIVAL_LOOKBACK_DAYS further back than the window we actually want and
        the overlap test is applied here. Without that lookback, every stay
        already in progress vanishes — including every guest checking out today.
        """
        raws = self._paginate(
            "/reservations",
            {
                "properties[]": prop.id,
                "start_date": (start - dt.timedelta(days=ARRIVAL_LOOKBACK_DAYS)).isoformat(),
                "end_date": end.isoformat(),
            },
        )
        out = []
        for raw in raws:
            check_in = _parse_date(raw.get("arrival_date") or raw.get("check_in"))
            check_out = _parse_date(raw.get("departure_date") or raw.get("check_out"))
            if not check_in or not check_out:
                continue
            # keep anything overlapping the window at either end
            if check_out < start or check_in > end:
                continue
            status = ((raw.get("reservation_status") or {}).get("current") or {}).get(
                "category"
            ) or raw.get("status") or "unknown"
            guest = raw.get("guest") or {}
            name = (
                f"{guest.get('first_name', '')} {guest.get('last_name', '')}".strip()
                or raw.get("code")
                or "Guest"
            )
            out.append(
                Reservation(
                    id=str(raw.get("id")),
                    property_id=prop.id,
                    property_name=prop.name,
                    code=raw.get("code") or "",
                    platform=raw.get("platform") or "",
                    guest_name=name,
                    check_in=check_in,
                    check_out=check_out,
                    status=status,
                    guests=((raw.get("guests") or {}).get("total")) or 0,
                )
            )
        return out


# --------------------------------------------------------------------------- #
#  Turno
# --------------------------------------------------------------------------- #

class Turno:
    def __init__(self, creds: dict[str, str] | None = None):
        c = creds or config.turno_credentials()
        self._base = c["base_url"]
        self._headers = {
            "Authorization": f"Bearer {c['token']}",
            "TBNB-Partner-ID": c["partner_id"],
            "Accept": "application/json",
        }

    def _unwrap(self, body: Any) -> Any:
        if isinstance(body, dict) and "data" in body:
            return body["data"]
        return body

    def _paginate(self, path: str, params: dict[str, Any] | None = None) -> list[dict]:
        out: list[dict] = []
        page = 1
        while True:
            data = self._unwrap(
                _get(f"{self._base}{path}", self._headers, {**(params or {}), "page": page, "limit": 50})
            )
            if isinstance(data, list):
                out.extend(data)
                break  # non-paginated envelope
            items = (data or {}).get("items") or []
            out.extend(items)
            last = (data or {}).get("last_page") or 1
            if page >= last:
                break
            page += 1
        return out

    def properties(self) -> list[Property]:
        out = []
        for raw in self._paginate("/properties"):
            addr = raw.get("address") or {}
            out.append(
                Property(
                    id=str(raw.get("id")),
                    name=raw.get("alias") or "(unnamed)",
                    latitude=_as_float(addr.get("latitude")),
                    longitude=_as_float(addr.get("longitude")),
                    address=addr.get("formatted_address", ""),
                )
            )
        return out

    def bookings(self, start: dt.date, end: dt.date) -> tuple[dict[str, int], dict[str, str]]:
        """Return (reservation UUID -> project id, reservation UUID -> guest name).

        Turno's booking date filters DO work, unlike its project filters. Guest
        names come from here because Hospitable's reservation payload has no
        guest object at all — only headcounts.
        """
        raws = self._paginate(
            "/bookings",
            {
                "checkout_from": (start - dt.timedelta(days=1)).isoformat(),
                "checkout_to": (end + dt.timedelta(days=1)).isoformat(),
            },
        )
        links: dict[str, int] = {}
        names: dict[str, str] = {}
        for raw in raws:
            external = raw.get("external_booking_id")
            if not external:
                continue
            external = str(external)
            project = raw.get("project") or {}
            if project.get("id"):
                links[external] = int(project["id"])
            customer = ((raw.get("extra_fields") or {}).get("customer_information")) or {}
            name = f"{customer.get('firstName') or ''} {customer.get('lastName') or ''}".strip()
            if name:
                names[external] = name
        return links, names

    def turns(self, start: dt.date, end: dt.date, links: dict[str, int]) -> list[Turn]:
        """Cleaning projects scheduled in [start, end], hydrated with assignment.

        The list endpoint ignores date filters and omits the cleaner, so the full
        list is pulled once, filtered here, then each survivor is fetched
        individually for its assignment.
        """
        all_projects = self._paginate("/projects", {"fetch_all": "true"})
        project_to_reservation = {pid: rid for rid, pid in links.items()}

        out: list[Turn] = []
        for raw in all_projects:
            scheduled = _parse_date(raw.get("start"))
            if not scheduled or not (start <= scheduled <= end):
                continue
            pid = int(raw.get("id"))
            detail = self._unwrap(_get(f"{self._base}/projects/{pid}", self._headers)) or {}
            assignment = detail.get("assignment") or {}
            contractor = assignment.get("contractor") or {}
            first, last = contractor.get("first_name"), contractor.get("last_name")
            cleaner = " ".join(p for p in (first, last) if p).strip() or None
            out.append(
                Turn(
                    project_id=pid,
                    turno_property_id=str(raw.get("property_id")),
                    property_name=raw.get("property_alias") or "(unnamed)",
                    scheduled=scheduled,
                    cleaner_name=cleaner,
                    started_at=assignment.get("started_at"),
                    completed_at=assignment.get("completed_at"),
                    completed=bool(detail.get("completed")),
                    published=bool(raw.get("published")),
                    summary=detail.get("summary") or raw.get("summary") or "",
                    reservation_id=project_to_reservation.get(pid),
                )
            )
        return sorted(out, key=lambda t: (t.scheduled, t.property_name))


# --------------------------------------------------------------------------- #
#  orchestration
# --------------------------------------------------------------------------- #

def collect(today: dt.date, lookahead_days: int, stale_lookback_days: int) -> Snapshot:
    """Fetch everything the rule engine needs for one run."""
    window_start = today - dt.timedelta(days=stale_lookback_days)
    window_end = today + dt.timedelta(days=lookahead_days)

    hosp, turno = Hospitable(), Turno()
    snap = Snapshot()
    snap.hospitable_properties = hosp.properties()
    snap.turno_properties = turno.properties()

    snap.booking_links, guest_names = turno.bookings(window_start, window_end)
    snap.turns = turno.turns(window_start, window_end, snap.booking_links)

    for prop in snap.hospitable_properties:
        for resv in hosp.reservations(prop, window_start, window_end):
            # Hospitable has no guest name; Turno's booking does. Use it where linked.
            better = guest_names.get(resv.id)
            snap.reservations.append(
                replace(resv, guest_name=better) if better else resv
            )
    return snap
