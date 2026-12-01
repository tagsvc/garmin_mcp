"""Explicit time zones for Garmin's timestamps.

FORK: Garmin mixes GMT, the watch's local time and epoch milliseconds, often
under keys that do not say which; a 3:17 AM GMT bedtime read as local is
four hours off, and an evening run lands on the next day. The rule:

- GMT stays, under a key ending ``_gmt``, as ISO 8601 ending in ``Z``.
- Local time goes under a key ending ``_local``, as ISO 8601 with its UTC
  offset (``2026-10-27T23:17:13-04:00``). It comes from the record's own
  offset whenever Garmin gives one -- a ``timezoneOffset``, or a ``*Local``
  value beside the ``*GMT`` one -- because that is where the watch was: a
  run in London reads London time, as in the Garmin app.
- Only when a record carries no offset does it come from the profile's time
  zone (Garmin Connect's ``timeZone`` setting), and the tool says so with a
  ``local_time_zone`` field.

Garmin's ``*Local`` epoch values are not real epochs: they encode the local
wall clock as if it were UTC (1793143033000 is "2026-10-27T23:17:13", not
that instant in New York). ``wall_clock`` reads them that way.
"""

import datetime
import re
import threading
from typing import Any, Dict, NamedTuple, Optional, Tuple
from zoneinfo import ZoneInfo

from garmin_mcp.profile_settings import profile_settings

UTC = datetime.timezone.utc

# Garmin epochs are milliseconds; anything this large cannot be seconds.
_EPOCH_MS_FLOOR = 10**11
_ISO_PATTERN = re.compile(
    r"^(\d{4}-\d{2}-\d{2})[T ](\d{2}:\d{2}(?::\d{2})?)(?:\.\d+)?"
    r"\s*(Z|GMT|UTC|[+-]\d{2}:?\d{2})?$",
    re.IGNORECASE,
)


def _parse(value: Any) -> Tuple[Optional[datetime.datetime], bool]:
    """(naive wall-clock datetime, whether the value named UTC or an offset)."""
    if isinstance(value, datetime.datetime):
        if value.tzinfo is not None:
            return value.astimezone(UTC).replace(tzinfo=None), True
        return value, False
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if value < _EPOCH_MS_FLOOR:
            return None, False
        moment = datetime.datetime.fromtimestamp(value / 1000, tz=UTC)
        return moment.replace(tzinfo=None), True
    if not isinstance(value, str):
        return None, False
    match = _ISO_PATTERN.match(value.strip())
    if not match:
        return None, False
    day, clock, zone = match.groups()
    if clock.count(":") == 1:
        clock += ":00"
    parsed = datetime.datetime.fromisoformat(f"{day}T{clock}")
    if zone and zone.upper() not in ("Z", "GMT", "UTC"):
        offset = zone.replace(":", "")
        delta = datetime.timedelta(hours=int(offset[1:3]), minutes=int(offset[3:5]))
        parsed = parsed - delta if offset[0] == "+" else parsed + delta
    return parsed, zone is not None


def gmt(value: Any) -> Optional[datetime.datetime]:
    """An aware UTC datetime from a Garmin GMT value (ISO text or epoch ms).

    Text without a zone is taken as GMT: call this only on values Garmin
    documents as GMT (a ``*GMT``/``*Gmt`` key, or one verified to be).
    """
    parsed, _ = _parse(value)
    return parsed.replace(tzinfo=UTC) if parsed else None


def wall_clock(value: Any) -> Optional[datetime.datetime]:
    """A naive local wall-clock datetime from a Garmin ``*Local`` value.

    ISO text is read as written; an epoch is one of Garmin's local
    pseudo-epochs, whose UTC rendering is the local wall clock.
    """
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if value < _EPOCH_MS_FLOOR:
            return None
        return datetime.datetime.fromtimestamp(value / 1000, tz=UTC).replace(tzinfo=None)
    parsed, _ = _parse(value)
    return parsed


def gmt_iso(value: Any) -> Optional[str]:
    """Garmin's GMT value as ``YYYY-MM-DDTHH:MM:SSZ``, or None."""
    moment = gmt(value)
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ") if moment else None


def _iso_with_offset(moment: datetime.datetime) -> str:
    return moment.isoformat(timespec="seconds")


def local_from_offset(gmt_value: Any, offset: Optional[datetime.timedelta]) -> Optional[str]:
    """Local ISO time for a GMT value shifted by the record's own offset."""
    moment = gmt(gmt_value)
    if moment is None or offset is None:
        return None
    return _iso_with_offset(moment.astimezone(datetime.timezone(offset)))


def _own_or(
    own: Optional[datetime.timedelta], fallback: Optional[datetime.timedelta]
) -> Optional[datetime.timedelta]:
    """A record's own offset, else the fallback. A zero offset (UTC+0: London
    in winter, Reykjavik) is the record's own, though timedelta(0) is falsy."""
    return fallback if own is None else own


def offset_from_ms(offset_ms: Any) -> Optional[datetime.timedelta]:
    """A ``timezoneOffset`` in milliseconds (-14400000) as a timedelta."""
    if isinstance(offset_ms, (int, float)) and not isinstance(offset_ms, bool):
        return datetime.timedelta(milliseconds=offset_ms)
    return None


def offset_from_pair(gmt_value: Any, local_value: Any) -> Optional[datetime.timedelta]:
    """The offset implied by a GMT value and the local one beside it.

    Rounded to the quarter hour, the finest real-world offset step, so a
    second's difference between the two stamps does not leak in.
    """
    moment = gmt(gmt_value)
    local = wall_clock(local_value)
    if moment is None or local is None:
        return None
    minutes = (local - moment.replace(tzinfo=None)).total_seconds() / 60
    minutes = round(minutes / 15) * 15
    if abs(minutes) > 14 * 60:
        return None
    return datetime.timedelta(minutes=minutes)


def local_from_zone(gmt_value: Any, zone: Optional[str]) -> Optional[str]:
    """Local ISO time for a GMT value in an IANA zone (daylight saving applied)."""
    moment = gmt(gmt_value)
    if moment is None or not zone:
        return None
    try:
        return _iso_with_offset(moment.astimezone(ZoneInfo(zone)))
    except Exception:
        return None


class ClockChange(NamedTuple):
    """The moment a zone's UTC offset changed, and the offsets either side."""

    moment: datetime.datetime  # aware UTC
    before: datetime.timedelta
    after: datetime.timedelta


def clock_change(zone: Optional[str], start_gmt: Any, end_gmt: Any = None) -> Optional[ClockChange]:
    """When the zone's clocks changed between two GMT moments, or None.

    FORK: a day read at its opening offset puts everything after a daylight
    saving change an hour off (New York leaves daylight saving at 2 AM on
    the first Sunday of November: that day opens at -04:00 and closes at
    -05:00). Without ``end_gmt`` the span is the 24 hours from
    ``start_gmt``. The moment is found to the second; real changes fall on
    the minute.
    """
    start = gmt(start_gmt)
    if start is None or not zone:
        return None
    end = gmt(end_gmt) if end_gmt is not None else start + datetime.timedelta(hours=24)
    if end is None or end <= start:
        return None
    try:
        tz = ZoneInfo(zone)
    except Exception:
        return None
    before, after = start.astimezone(tz).utcoffset(), end.astimezone(tz).utcoffset()
    if before == after:
        return None
    low, high = start, end
    while high - low > datetime.timedelta(seconds=1):
        middle = low + (high - low) / 2
        if middle.astimezone(tz).utcoffset() == before:
            low = middle
        else:
            high = middle
    return ClockChange(high.replace(microsecond=0), before, after)


def zone_offset(zone: Optional[str], gmt_value: Any) -> Optional[datetime.timedelta]:
    """The zone's UTC offset at a GMT moment, or None."""
    moment = gmt(gmt_value)
    if moment is None or not zone:
        return None
    try:
        return moment.astimezone(ZoneInfo(zone)).utcoffset()
    except Exception:
        return None


def local_wall_clock(
    value: Any, offset: Optional[datetime.timedelta] = None, zone: Optional[str] = None
) -> Optional[str]:
    """A Garmin ``*Local`` wall clock as ISO with its offset, or None.

    The offset is the zone's at that wall clock when ``zone`` is given, else
    ``offset``. For a local value whose GMT partner is not its pair -- a day
    series' ``endTimestampLocal`` is the day's end (next midnight) beside the
    GMT time of its last reading, so the pair implies "+02:15".
    """
    clock = wall_clock(value)
    if clock is None:
        return None
    own = offset
    if zone:
        try:
            own = ZoneInfo(zone).utcoffset(clock)
        except Exception:
            own = offset
    if own is None:
        return None
    return clock.replace(tzinfo=datetime.timezone(own)).isoformat(timespec="seconds")


def put_times(
    target: dict,
    stem: str,
    gmt_value: Any = None,
    local_value: Any = None,
    *,
    offset: Optional[datetime.timedelta] = None,
    zone: Optional[str] = None,
) -> bool:
    """Set ``{stem}_gmt`` and ``{stem}_local`` on target, per the module rule.

    Local time comes from, in order: ``offset`` (the record's own), the
    offset implied by ``local_value`` beside ``gmt_value``, ``local_value``
    alone (written as its wall clock, with no offset to add), and only then
    ``zone`` (the profile's). Returns True when the profile zone was used,
    so the caller can say so.
    """
    gmt_text = gmt_iso(gmt_value)
    if gmt_text:
        target[f"{stem}_gmt"] = gmt_text
    if offset is None and gmt_text and local_value is not None:
        offset = offset_from_pair(gmt_value, local_value)
    if offset is not None and gmt_text:
        target[f"{stem}_local"] = local_from_offset(gmt_value, offset)
        return False
    clock = wall_clock(local_value) if local_value is not None else None
    if clock is not None:
        target[f"{stem}_local"] = clock.isoformat(timespec="seconds")
        return False
    if zone and gmt_text:
        local = local_from_zone(gmt_value, zone)
        if local:
            target[f"{stem}_local"] = local
            return True
    return False


def add_local_siblings(
    node: Any, offset: Optional[datetime.timedelta], zone: Optional[str] = None
) -> Any:
    """Beside each Garmin ``*Gmt``/``*GMT`` time, its ``*Local`` at the offset.

    For Garmin payloads a tool returns as-is: the GMT value stays, and a
    local ISO time with its offset is added under the same name ending in
    ``Local`` (``eventStartTimeGmt`` -> ``eventStartTimeLocal``) unless Garmin
    already sends one. A dict carrying its own ``timezoneOffset`` (ms) uses
    that, and passes it to what it contains. With no offset, ``zone`` (the
    profile's) places each time, daylight saving applied. Walks nested dicts
    and lists.
    """
    if isinstance(node, list):
        for item in node:
            add_local_siblings(item, offset, zone)
        return node
    if not isinstance(node, dict):
        return node
    offset = _own_or(offset_from_ms(node.get("timezoneOffset")), offset)
    for key in list(node):
        value = node[key]
        if isinstance(value, (dict, list)):
            add_local_siblings(value, offset, zone)
            continue
        if not key.endswith(("Gmt", "GMT")) or (offset is None and not zone):
            continue
        sibling = f"{key[:-3]}Local"
        if sibling in node:
            continue
        local = local_from_offset(value, offset) if offset is not None else local_from_zone(value, zone)
        if local:
            node[sibling] = local
    return node


def _zoneless_text(value: Any) -> bool:
    """ISO date-time text with no Z or offset (Garmin's usual form)."""
    if not isinstance(value, str):
        return False
    match = _ISO_PATTERN.match(value.strip())
    return bool(match) and match.group(3) is None


def _gmt_partner(node: dict, local_key: str) -> Any:
    stem = local_key[: -len("Local")]
    for suffix in ("Gmt", "GMT"):
        if f"{stem}{suffix}" in node:
            return node[f"{stem}{suffix}"]
    return None


def _gmt_columns(node: dict) -> set:
    """Row positions a descriptor list in this dict names as GMT.

    Garmin describes series rows with a descriptor list, e.g.
    floorsValueDescriptorDTOList: [{"index": 0, "key": "startTimeGMT"}, ...].
    """
    columns = set()
    for key, value in node.items():
        if not (key.endswith("DTOList") and "Descriptor" in key and isinstance(value, list)):
            continue
        for descriptor in value:
            if not isinstance(descriptor, dict):
                continue
            index = next((v for k, v in descriptor.items() if k.lower().endswith("index")), None)
            name = next((v for k, v in descriptor.items() if k.lower().endswith("key")), None)
            if isinstance(index, int) and isinstance(name, str) and name.endswith(("Gmt", "GMT")):
                columns.add(index)
    return columns


def zone_garmin_times(
    node: Any,
    offset: Optional[datetime.timedelta] = None,
    zone: Optional[str] = None,
) -> Any:
    """Give Garmin's own time text its zone, in place, keeping every key.

    FORK: Garmin writes ``*Gmt``/``*GMT`` values with no ``Z`` and ``*Local``
    values with no offset ("2026-10-28T09:59:00.0"), so a parser can only
    tell them apart by the field name. GMT text becomes ``...Z``; local text
    gains its offset -- from its own GMT partner when Garmin sends one
    (``latestSpo2ReadingTimeGmt`` for ``latestSpo2ReadingTimeLocal``), else a
    ``timezoneOffset`` on the record, else ``offset``, else the IANA ``zone``
    (the profile's) -- and is left as sent only when none is known. Series
    rows get ``Z`` in the columns their descriptor list names as GMT. The
    instant never changes, and epoch numbers stay numbers (read them with
    ``utcOffsetHours``).
    """
    if isinstance(node, list):
        for item in node:
            zone_garmin_times(item, offset, zone)
        return node
    if not isinstance(node, dict):
        return node
    offset = _own_or(offset_from_ms(node.get("timezoneOffset")), offset)
    # Local values first, while their GMT partners still read as Garmin sent.
    for key in list(node):
        value = node[key]
        if key.endswith("Local") and _zoneless_text(value):
            clock = wall_clock(value)
            own = _own_or(offset_from_pair(_gmt_partner(node, key), value), offset)
            if own is None and zone and clock is not None:
                own = ZoneInfo(zone).utcoffset(clock)
            if own is not None and clock is not None:
                node[key] = clock.replace(tzinfo=datetime.timezone(own)).isoformat(timespec="seconds")
    columns = _gmt_columns(node)
    for key in list(node):
        value = node[key]
        if isinstance(value, list) and columns and value and all(isinstance(r, list) for r in value):
            for row in value:
                for index in columns:
                    if index < len(row) and _zoneless_text(row[index]):
                        row[index] = gmt_iso(row[index])
        elif isinstance(value, (dict, list)):
            zone_garmin_times(value, offset, zone)
        elif key.endswith(("Gmt", "GMT")) and _zoneless_text(value):
            node[key] = gmt_iso(value)
    return node


# The last time zone read for each Garmin account (by display name). A
# settings read can fail on its own (Garmin refusing one request with a 429
# while others succeed), and a client lives only as long as its session cache,
# so without this a failed read would leave times and "today" without the
# athlete's zone until the next read succeeds.
_LAST_ZONES: Dict[str, str] = {}
_LAST_ZONES_LOCK = threading.Lock()


def _account_key(client: Any) -> Optional[str]:
    try:
        name = getattr(client, "display_name", None)
    except Exception:
        return None
    return name if isinstance(name, str) and name else None


def profile_time_zone(client: Any) -> Optional[str]:
    """The Garmin Connect profile's time zone (``America/New_York``), or None.

    From the profile settings, read once per client (profile_settings.py).
    When the read fails, the zone last read for the same Garmin account.
    """
    zone = profile_settings(client).get("timeZone")
    key = _account_key(client)
    valid = isinstance(zone, str) and bool(zone)
    if valid:
        try:
            ZoneInfo(zone)
        except Exception:
            valid = False
    with _LAST_ZONES_LOCK:
        if valid:
            if key:
                _LAST_ZONES[key] = zone
            return zone
        return _LAST_ZONES.get(key) if key else None


def local_today(client: Any) -> datetime.date:
    """Today in the profile's time zone; the server's date without one.

    The server's own date is UTC on Railway: from 8 PM in New York it is
    already tomorrow there. It is used only when no zone has been read for
    the account since the server started.
    """
    zone = profile_time_zone(client)
    if zone:
        return datetime.datetime.now(ZoneInfo(zone)).date()
    return datetime.date.today()


# Garmin Connect's "First Day of the Week" choices, as Python weekday numbers.
_WEEK_STARTS = {"monday": 0, "saturday": 5, "sunday": 6}


def first_day_of_week(client: Any) -> str:
    """The profile's first day of the week: "monday", "saturday" or "sunday".

    From the profile settings' ``firstDayOfWeek`` (Garmin Connect, Display
    Preferences). Monday, the ISO week, when the setting cannot be read.
    """
    setting = profile_settings(client).get("firstDayOfWeek")
    name = setting.get("dayName") if isinstance(setting, dict) else None
    name = name.strip().lower() if isinstance(name, str) else ""
    return name if name in _WEEK_STARTS else "monday"


def week_start(day: datetime.date, first_day: str) -> datetime.date:
    """The first day of the week holding day, for a week starting on first_day."""
    offset = (day.weekday() - _WEEK_STARTS.get(first_day, 0)) % 7
    return day - datetime.timedelta(days=offset)
