"""Time labels at the edges: a clock-change night, a UTC+0 day, a profile
zone Garmin will not send, and replies that write times rather than read them.

The profile zone is America/New_York throughout; New York leaves daylight
saving at 2 AM on Sunday 2026-11-01 (06:00 GMT).
"""
import datetime
import json
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from mcp.server.fastmcp import FastMCP

from garmin_mcp import health_wellness, times, weight_management
from garmin_mcp.client_resolver import set_global_client
from tests.units_times_contract import output_violations

UTC = datetime.timezone.utc


@pytest.fixture
def app(mock_garmin_client):
    set_global_client(mock_garmin_client)
    app = FastMCP("Test time edges")
    for module in (health_wellness, weight_management):
        module.configure(mock_garmin_client)
        app = module.register_tools(app)
    mock_garmin_client.get_userprofile_settings.return_value = {"timeZone": "America/New_York"}
    return app


async def _call(app, tool, arguments):
    result = await app.call_tool(tool, arguments)
    return json.loads(result[0][0].text)


def _ms(text):
    """Epoch ms of a GMT time, or of a local wall clock written as if UTC."""
    moment = datetime.datetime.fromisoformat(text).replace(tzinfo=UTC)
    return int(moment.timestamp() * 1000)


# --- sleep on the night the clocks go back ----------------------------------

def _night(start_gmt, start_local, end_gmt, end_local, level_gmt):
    return {
        "dailySleepDTO": {
            "calendarDate": end_local[:10],
            "sleepStartTimestampGMT": _ms(start_gmt), "sleepStartTimestampLocal": _ms(start_local),
            "sleepEndTimestampGMT": _ms(end_gmt), "sleepEndTimestampLocal": _ms(end_local),
        },
        "sleepLevels": [{"startGMT": level_gmt + ".0", "endGMT": level_gmt[:11] + "08:00:00.0",
                         "activityLevel": 1.0}],
    }


@pytest.mark.asyncio
async def test_a_clock_change_night_says_when_the_second_offset_applies(app, mock_garmin_client):
    """Asleep 11:30 PM EDT, awake 6:45 AM EST: the night opens at -4 and,
    from 2 AM, runs at -5. Read at -4 throughout, every epoch after the change
    lands an hour late."""
    mock_garmin_client.get_sleep_data.return_value = _night(
        "2026-11-01T03:30:00", "2026-10-31T23:30:00",
        "2026-11-01T11:45:00", "2026-11-01T06:45:00", "2026-11-01T07:00:00")

    data = await _call(app, "get_sleep_data", {"date": "2026-11-01"})

    assert data["utcOffsetHours"] == -4.0
    assert data["utcOffsetHoursAfterChange"] == -5.0
    assert data["clockChangeGmt"] == "2026-11-01T06:00:00Z"
    assert data["clockChangeLocal"] == "2026-11-01T01:00:00-05:00"
    assert data["localTimeZone"] == "America/New_York"
    assert data["dailySleepDTO"]["sleepEndLocal"] == "2026-11-01T06:45:00-05:00"
    assert data["sleepLevels"][0]["startGMT"] == "2026-11-01T07:00:00Z"


@pytest.mark.asyncio
async def test_an_ordinary_night_has_one_offset(app, mock_garmin_client):
    mock_garmin_client.get_sleep_data.return_value = _night(
        "2026-11-08T04:30:00", "2026-11-07T23:30:00",
        "2026-11-08T11:45:00", "2026-11-08T06:45:00", "2026-11-08T07:00:00")

    data = await _call(app, "get_sleep_data", {"date": "2026-11-08"})

    assert data["utcOffsetHours"] == -5.0
    assert "utcOffsetHoursAfterChange" not in data


# --- a day recorded at UTC+0 ------------------------------------------------

@pytest.mark.asyncio
async def test_spo2_hours_on_a_utc_plus_zero_day_keep_that_offset(app, mock_garmin_client):
    """Travelling at UTC+0 (London in winter), the day's own offset is zero;
    zero is not "no offset", and the New York profile zone is not where the
    watch was."""
    mock_garmin_client.get_spo2_data.return_value = {
        "calendarDate": "2026-11-20",
        "startTimestampGMT": "2026-11-20T00:00:00.0", "startTimestampLocal": "2026-11-20T00:00:00.0",
        "spO2HourlyAverages": [[_ms("2026-11-20T03:00:00"), 96]],
    }

    data = await _call(app, "get_spo2_data", {"date": "2026-11-20"})

    assert data["hourly_averages"][0]["hour_start_local"] == "2026-11-20T03:00:00+00:00"
    assert "local_time_zone" not in data


# --- no profile zone from Garmin ----------------------------------------------

@pytest.mark.asyncio
async def test_step_times_keep_their_z_when_the_profile_zone_cannot_be_read(app, mock_garmin_client):
    mock_garmin_client.get_userprofile_settings.side_effect = Exception("API Error 429")
    mock_garmin_client.get_steps_data.return_value = [
        {"startGMT": "2026-10-27T18:45:00.0", "endGMT": "2026-10-27T19:00:00.0", "steps": 1200},
    ]

    data = await _call(app, "get_steps_data", {"date": "2026-10-27"})

    assert data[0]["startGMT"] == "2026-10-27T18:45:00Z"
    assert data[0]["endGMT"] == "2026-10-27T19:00:00Z"
    assert "startLocal" not in data[0]


def test_a_failed_settings_read_falls_back_to_the_accounts_last_zone(monkeypatch):
    """A settings read can fail on its own (a 429) while the client works, and
    each restored session is a new client; the account's zone is remembered,
    so "today" does not fall back to the server's UTC date."""
    monkeypatch.setattr(times, "_LAST_ZONES", {})

    def client(name, settings):
        c = SimpleNamespace(display_name=name)
        c.get_userprofile_settings = settings
        return c

    first = client("runner", lambda: {"timeZone": "America/New_York"})
    assert times.profile_time_zone(first) == "America/New_York"

    def refused():
        raise Exception("API Error 429")

    later = client("runner", refused)
    assert times.profile_time_zone(later) == "America/New_York"
    assert times.local_today(later) == datetime.datetime.now(ZoneInfo("America/New_York")).date()
    assert times.profile_time_zone(client("someone-else", refused)) is None


# --- blood pressure -----------------------------------------------------------

BLOOD_PRESSURE = {
    "from": "2026-11-30", "until": "2026-11-30",
    "measurementSummaries": [{
        "startDate": "2026-11-30", "endDate": "2026-11-30",
        "measurements": [{
            "systolic": 118, "diastolic": 76, "pulse": 52,
            "measurementTimestampLocal": "2026-11-30T07:15:00.0",
            "measurementTimestampGMT": "2026-11-30T12:15:00.0",
        }],
    }],
}


@pytest.mark.asyncio
async def test_blood_pressure_times_name_their_zone(app, mock_garmin_client):
    mock_garmin_client.get_blood_pressure.return_value = json.loads(json.dumps(BLOOD_PRESSURE))

    data = await _call(app, "get_blood_pressure", {"start_date": "2026-11-30", "end_date": "2026-11-30"})

    reading = data["measurementSummaries"][0]["measurements"][0]
    assert reading["measurementTimestampGMT"] == "2026-11-30T12:15:00Z"
    assert reading["measurementTimestampLocal"] == "2026-11-30T07:15:00-05:00"
    assert reading["systolic"] == 118


# --- a weigh-in's reply -------------------------------------------------------

@pytest.mark.asyncio
@pytest.mark.parametrize("arguments, local, gmt", [
    ({"date_timestamp": "2026-11-30T07:15:00"}, "2026-11-30T07:15:00-05:00", "2026-11-30T12:15:00Z"),
    ({"date_timestamp": "2026-07-30T07:15:00"}, "2026-07-30T07:15:00-04:00", "2026-07-30T11:15:00Z"),
    ({"date_timestamp": "2026-11-30T09:15:00", "gmt_timestamp": "2026-11-30T09:15:00"},
     "2026-11-30T09:15:00+00:00", "2026-11-30T09:15:00Z"),
])
async def test_a_weigh_in_reply_names_its_times_zones(app, mock_garmin_client, arguments, local, gmt):
    """With the local time alone, garminconnect places it in the profile zone
    and derives GMT from it; the reply says the same instant."""
    mock_garmin_client.add_weigh_in_with_timestamps.return_value = {}

    data = await _call(app, "add_weigh_in_with_timestamps",
                       {"weight": 80.0, "unit_key": "kg", **arguments})

    assert data["timestamp_local"] == local
    assert data["timestamp_gmt"] == gmt
    assert not output_violations(data)


@pytest.mark.asyncio
async def test_a_weigh_in_now_reply_names_its_times_zones(app, mock_garmin_client):
    mock_garmin_client.add_weigh_in_with_timestamps.return_value = {}

    data = await _call(app, "add_weigh_in_with_timestamps", {"weight": 80.0, "unit_key": "kg"})

    assert data["timestamp_gmt"].endswith("Z")
    assert data["timestamp_local"][-6:] in ("-05:00", "-04:00")
    assert not output_violations(data)


# --- the contract checker -----------------------------------------------------

@pytest.mark.parametrize("output, finding", [
    ({"start_time_local": "2026-11-30T07:15:00"}, "carries no offset"),
    ({"start_time_gmt": "2026-11-30T12:15:00"}, "does not end in Z"),
    ({"start_time_gmt": "2026-11-30T07:15:00-05:00"}, "does not end in Z"),
])
def test_the_contract_requires_the_zone_its_key_names(output, finding):
    violations = output_violations(output)
    assert violations and finding in violations[0]


def test_the_contract_accepts_labelled_values():
    assert not output_violations({
        "start_time_local": "2026-11-30T07:15:00-05:00",
        "start_time_gmt": "2026-11-30T12:15:00Z",
        "plain_gmt_offset": "2026-11-30T12:15:00+00:00",
    })
