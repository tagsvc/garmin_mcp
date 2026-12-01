"""Smaller defects: course previews and inline GPX, sweat loss in UK ounces,
the distance check's reason, and the workout shapes callers send."""
import json

import pytest

from garmin_mcp import courses, workouts
from tests.integration.test_coverage_gaps import ACTIVITY, _call, app  # noqa: F401
from tests.integration.test_distance_check import GPS, _check, _fit
from tests.unit.test_course_preview import _client


# --- courses ------------------------------------------------------------------

def test_a_course_preview_keeps_a_zero_distance_and_names_the_activity():
    preview = courses._course_preview(
        _client(course={"courseId": 7, "courseName": "Track", "distanceInMeters": 0,
                        "distanceMeter": 400.0, "activityTypePk": 1}), 7)
    assert preview["distance_m"] == 0
    assert preview["activity"] == "running"


@pytest.mark.asyncio
async def test_a_remote_gpx_too_long_to_return_inline_says_so(
        app_with_courses, mock_garmin_client, monkeypatch):
    monkeypatch.setattr(courses, "is_remote_mode", lambda: True)
    monkeypatch.setattr(courses, "_MAX_INLINE_DOWNLOAD_BYTES", 300)
    mock_garmin_client.client.connectapi.return_value = {
        "courseId": 5, "courseName": "Long",
        "geoPoints": [{"latitude": 46 + i / 1000, "longitude": 8.0} for i in range(50)],
    }
    result = await app_with_courses.call_tool("download_course_gpx", {"course_id": 5})
    data = json.loads(result[0][0].text)
    assert data["status"] == "error" and "inline limit" in data["error"]
    assert "gpx" not in data and data["track_points_count"] == 50


@pytest.fixture
def app_with_courses(mock_garmin_client):
    from mcp.server.fastmcp import FastMCP
    from garmin_mcp.client_resolver import set_global_client
    set_global_client(mock_garmin_client)
    courses.configure(mock_garmin_client)
    return courses.register_tools(FastMCP("Test courses"))


# --- sweat loss -----------------------------------------------------------------

@pytest.mark.asyncio
@pytest.mark.parametrize("system, has_us_ounces", [("statute_us", True), ("statute_uk", False)])
async def test_sweat_loss_in_us_ounces_only_for_a_us_account(app, mock_garmin_client,  # noqa: F811
                                                             system, has_us_ounces):
    mock_garmin_client.get_unit_system.return_value = system
    mock_garmin_client.get_activity.return_value = ACTIVITY
    run = await _call(app, "get_activity", {"activity_id": 1})
    assert run["sweat_loss_ml"] == 591.47
    assert ("sweat_loss_fl_oz" in run) is has_us_ounces


# --- distance check -------------------------------------------------------------

def test_a_short_track_is_not_compared_and_says_why():
    result = _check(_fit(seconds=60, sources=((0, GPS),)), recorded=120)
    assert "gps_track_distance_meters" not in result
    assert "under the 200 m" in result["gps_track_note"]


def test_a_missing_recorded_distance_is_not_compared_and_says_why():
    result = _check(_fit(sources=((0, GPS),)), recorded=None)
    assert "no recorded distance" in result["gps_track_note"]


# --- workout shapes -------------------------------------------------------------

def _workout(step):
    return {"workoutSegments": [{"workoutSteps": [step]}]}


def test_pace_text_on_a_target_given_by_id_alone_is_converted():
    step = {"type": "ExecutableStepDTO", "targetType": {"workoutTargetTypeId": 6},
            "targetValueOne": "10:30/mi", "targetValueTwo": "9:30/mi"}
    workouts._normalize_workout_steps(_workout(step))
    assert isinstance(step["targetValueOne"], float) and isinstance(step["targetValueTwo"], float)
    assert step["targetValueOne"] < step["targetValueTwo"]  # 10:30/mi is the slower bound


def test_watts_on_the_same_id_are_left_alone():
    step = {"type": "ExecutableStepDTO", "targetType": {"workoutTargetTypeId": 6},
            "targetValueOne": 200, "targetValueTwo": "250"}
    workouts._normalize_workout_steps(_workout(step))
    assert step["targetValueOne"] == 200 and step["targetValueTwo"] == "250"


def test_a_repeat_count_sent_as_text_becomes_a_number():
    step = {"type": "RepeatGroupDTO", "numberOfIterations": "3", "workoutSteps": []}
    workouts._fix_repeat_group_step(step)
    assert step["numberOfIterations"] == 3 and step["endConditionValue"] == 3
