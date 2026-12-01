"""Fields Garmin sends that the curated tools keep.

scripts/field_coverage.py compares each tool's output with the reply Garmin
sent it. Each test here pins one field it would otherwise list: a value Garmin
sends that, left out of the output, a reader would conclude does not exist.
Field names are Garmin's, from live replies; the values are synthetic.
"""
import datetime
import json

import pytest
from mcp.server.fastmcp import FastMCP

from garmin_mcp import (
    activity_management, challenges, devices, gear_management, health_wellness, nutrition,
    training, weight_management, workouts,
)
from garmin_mcp.client_resolver import set_global_client
from garmin_mcp.health_wellness import _offset_from_minutes

D = "2026-10-29"


@pytest.fixture
def app(mock_garmin_client):
    set_global_client(mock_garmin_client)
    mock_garmin_client.get_unit_system.return_value = "statute_us"
    mock_garmin_client.get_userprofile_settings.return_value = {"timeZone": "America/New_York"}
    app = FastMCP("Coverage gaps")
    for module in (activity_management, challenges, devices, gear_management, health_wellness,
                   nutrition, training, weight_management, workouts):
        module.configure(mock_garmin_client)
        app = module.register_tools(app)
    yield app
    set_global_client(None)


async def _call(app, tool, arguments):
    result = await app.call_tool(tool, arguments)
    return json.loads(result[0][0].text)


# --- sleep ------------------------------------------------------------------

NIGHT = {
    "dailySleepDTO": {
        "calendarDate": D, "sleepTimeSeconds": 27000,
        # 03:17:13 GMT, 11:17:13 PM the evening before in New York.
        "sleepStartTimestampGMT": 1793157433000, "sleepStartTimestampLocal": 1793143033000,
        "avgHeartRate": 52.0, "averageRespirationValue": 14.0,
        "lowestRespirationValue": 10.0, "highestRespirationValue": 18.0,
        "averageSpO2Value": 95, "lowestSpO2Value": 88, "highestSpO2Value": 99,
        "breathingDisruptionSeverity": "LOW",
        "sleepScoreFeedback": "POSITIVE_LONG_AND_DEEP", "sleepScoreInsight": "NONE",
        "sleepScores": {
            "overall": {"value": 81, "qualifierKey": "GOOD"},
            "totalDuration": {"qualifierKey": "GOOD", "optimalStart": 28800.0, "optimalEnd": 28800.0},
            "stress": {"qualifierKey": "FAIR", "optimalStart": 0.0, "optimalEnd": 15.0},
            "deepPercentage": {"value": 20, "qualifierKey": "GOOD",
                               "optimalStart": 16.0, "optimalEnd": 33.0},
        },
        "sleepNeed": {"actual": 490, "baseline": 480, "feedback": "INCREASED"},
        "nextSleepNeed": {"actual": 470, "baseline": 480, "feedback": "DECREASED"},
        "dailyNapDTOS": [
            {"napStartTimestampGMT": "2026-10-29T17:58:51", "napEndTimestampGMT": "2026-10-29T18:28:51",
             "napStartTimeOffset": -240, "napEndTimeOffset": -240, "napFeedback": "IDEAL_TIMING"},
            {"napStartTimestampGMT": "2026-10-29T21:00:00", "napTimeSec": 1200},
        ],
    },
    "bodyBatteryChange": 49, "hrvStatus": "BALANCED",
    "avgSkinTempDeviationC": -0.3, "avgSkinTempDeviationF": -0.5,
}


@pytest.mark.asyncio
@pytest.mark.parametrize("tool, arguments", [
    ("get_sleep_summary", {"date": D}),
    ("get_sleep_summary_range", {"start_date": D, "end_date": D}),
])
async def test_sleep_summary_gives_sleep_need_and_the_nights_vitals(app, mock_garmin_client, tool, arguments):
    mock_garmin_client.get_sleep_data.return_value = NIGHT

    night = await _call(app, tool, arguments)
    night = night["nights"][0] if isinstance(night, dict) and "nights" in night else night

    assert (night["sleep_need_minutes"], night["sleep_need_baseline_minutes"]) == (490, 480)
    assert night["sleep_need_feedback"] == "INCREASED"
    assert night["next_sleep_need_minutes"] == 470
    assert night["body_battery_change"] == 49
    assert night["avg_sleep_heart_rate_bpm"] == 52.0
    assert (night["avg_respiration_brpm"], night["lowest_respiration_brpm"],
            night["highest_respiration_brpm"]) == (14.0, 10.0, 18.0)
    assert night["highest_spo2_percent"] == 99
    assert night["breathing_disruption_severity"] == "LOW"
    assert night["hrv_status"] == "BALANCED"
    assert night["skin_temperature_deviation_celsius"] == -0.3
    assert night["skin_temperature_deviation_fahrenheit"] == -0.5  # Garmin's, not recomputed
    assert night["sleep_score_feedback"] == "POSITIVE_LONG_AND_DEEP"
    assert (night["duration_rating"], night["stress_rating"], night["deep_sleep_rating"]) == \
        ("GOOD", "FAIR", "GOOD")
    assert night["deep_sleep_target_range_percent"] == [16.0, 33.0]
    # Only the stages' targets are shares of the night.
    assert "duration_target_range_percent" not in night
    assert "stress_target_range_percent" not in night


# The sleepScores block as Garmin sends it (shape from a live night; the
# numbers here are made up).
SLEEP_SCORES = {
    "totalDuration": {"qualifierKey": "GOOD", "optimalStart": 28800.0, "optimalEnd": 28800.0},
    "stress": {"qualifierKey": "EXCELLENT", "optimalStart": 0.0, "optimalEnd": 15.0},
    "awakeCount": {"qualifierKey": "GOOD", "optimalStart": 0.0, "optimalEnd": 1.0},
    "overall": {"value": 81, "qualifierKey": "GOOD"},
    "restlessness": {"qualifierKey": "FAIR", "optimalStart": 0.0, "optimalEnd": 5.0},
    "remPercentage": {"value": 22, "qualifierKey": "GOOD", "optimalStart": 21.0,
                      "optimalEnd": 31.0, "idealStartInSeconds": 6048.4,
                      "idealEndInSeconds": 8928.6},
    "lightPercentage": {"value": 58, "qualifierKey": "GOOD", "optimalStart": 30.0,
                        "optimalEnd": 64.0, "idealStartInSeconds": 8640.0,
                        "idealEndInSeconds": 18432.0},
    "deepPercentage": {"value": 12, "qualifierKey": "FAIR", "optimalStart": 16.0,
                       "optimalEnd": 33.0, "idealStartInSeconds": 4608.0,
                       "idealEndInSeconds": 9504.0},
}


@pytest.mark.asyncio
@pytest.mark.parametrize("tool, arguments", [
    ("get_sleep_summary", {"date": D}),
    ("get_sleep_summary_range", {"start_date": D, "end_date": D}),
])
async def test_each_part_of_the_sleep_score_comes_with_its_target(
        app, mock_garmin_client, tool, arguments):
    night_data = json.loads(json.dumps(NIGHT))
    night_data["dailySleepDTO"]["sleepScores"] = SLEEP_SCORES
    mock_garmin_client.get_sleep_data.return_value = night_data

    night = await _call(app, tool, arguments)
    night = night["nights"][0] if isinstance(night, dict) and "nights" in night else night

    assert (night["deep_sleep_percent"], night["light_sleep_percent"],
            night["rem_sleep_percent"]) == (12, 58, 22)
    assert night["deep_sleep_target_range_percent"] == [16.0, 33.0]
    assert night["deep_sleep_target_range_seconds"] == [4608, 9504]
    assert night["rem_sleep_target_range_seconds"] == [6048, 8929]
    assert night["duration_target_range_seconds"] == [28800, 28800]
    assert night["stress_target_range"] == [0.0, 15.0]
    assert night["awake_count_target_range"] == [0.0, 1.0]
    assert night["restlessness_target_range"] == [0.0, 5.0]


@pytest.mark.asyncio
async def test_sleep_summary_falls_back_to_the_nights_own_spo2(app, mock_garmin_client):
    """With no wellnessSpO2SleepSummaryDTO, dailySleepDTO's own SpO2 counts."""
    mock_garmin_client.get_sleep_data.return_value = NIGHT

    night = await _call(app, "get_sleep_summary", {"date": D})

    assert (night["avg_spo2_percent"], night["lowest_spo2_percent"]) == (95, 88)


@pytest.mark.asyncio
async def test_sleep_summary_lists_naps_with_their_own_local_times(app, mock_garmin_client):
    mock_garmin_client.get_sleep_data.return_value = NIGHT

    naps = (await _call(app, "get_sleep_summary", {"date": D}))["naps"]

    assert naps[0] == {
        "start_gmt": "2026-10-29T17:58:51Z", "start_local": "2026-10-29T13:58:51-04:00",
        "end_gmt": "2026-10-29T18:28:51Z", "end_local": "2026-10-29T14:28:51-04:00",
        "duration_minutes": 30, "feedback": "IDEAL_TIMING",
    }
    # No offset of its own: the night's (-04:00); length from napTimeSec.
    assert naps[1]["start_local"] == "2026-10-29T17:00:00-04:00"
    assert naps[1]["duration_minutes"] == 20


@pytest.mark.parametrize("value, hours", [(-240, -4), (330, 5.5), (-4, -4), (-14400, -4), (-14400000, -4)])
def test_a_nap_offset_is_read_in_whichever_unit_its_size_says(value, hours):
    assert _offset_from_minutes(value) == datetime.timedelta(hours=hours)


@pytest.mark.parametrize("value", [None, True, "−240"])
def test_a_nap_offset_that_is_not_a_number_is_none(value):
    assert _offset_from_minutes(value) is None


# --- daily stats ------------------------------------------------------------

DAY = {
    "calendarDate": D,
    "wellnessStartTimeGmt": "2026-10-29T04:00:00.0", "wellnessStartTimeLocal": "2026-10-29T00:00:00.0",
    "bodyBatteryMostRecentValue": 62, "bodyBatteryAtWakeTime": 89, "bodyBatteryDuringSleep": 49,
    "bodyBatteryDynamicFeedbackEvent": {"bodyBatteryLevel": "MODERATE",
                                        "feedbackLongType": "DAY_RECOVERING_AND_INACTIVE"},
    "restStressDuration": 25260, "restStressPercentage": 35.1,
    "lowStressDuration": 15000, "lowStressPercentage": 20.8,
    "mediumStressDuration": 6000, "mediumStressPercentage": 8.3,
    "highStressDuration": 1200, "highStressPercentage": 1.7,
    "activityStressDuration": 3600, "activityStressPercentage": 5.0,
    "latestSpo2": 96, "latestSpo2ReadingTimeGmt": "2026-10-29T10:59:00.0",
    "latestSpo2ReadingTimeLocal": "2026-10-29T06:59:00.0",
    "latestRespirationValue": 15.0, "latestRespirationTimeGMT": "2026-10-29T13:00:00.0",
    "minAvgHeartRate": 47, "maxAvgHeartRate": 131,
    "floorsAscendedInMeters": 30.48, "floorsDescendedInMeters": 27.0,
    "remainingKilocalories": 412.0, "netCalorieGoal": 2200,
}


@pytest.mark.asyncio
async def test_daily_stats_give_body_battery_at_wake_and_stress_by_level(app, mock_garmin_client):
    mock_garmin_client.get_stats.return_value = DAY

    day = await _call(app, "get_stats", {"date": D})

    assert (day["body_battery_at_wake"], day["body_battery_during_sleep"]) == (89, 49)
    assert day["body_battery_band"] == "MODERATE"
    assert day["body_battery_feedback"] == "DAY_RECOVERING_AND_INACTIVE"
    assert (day["stress_rest_seconds"], day["stress_rest_percent"]) == (25260, 35.1)
    assert (day["stress_high_seconds"], day["stress_activity_percent"]) == (1200, 5.0)
    assert (day["min_avg_heart_rate_bpm"], day["max_avg_heart_rate_bpm"]) == (47, 131)
    assert day["remaining_calories"] == 412.0
    assert day["net_calorie_goal"] == 2200


@pytest.mark.asyncio
async def test_daily_stats_give_the_latest_readings_and_when_they_were_taken(app, mock_garmin_client):
    mock_garmin_client.get_stats.return_value = DAY

    day = await _call(app, "get_stats", {"date": D})

    assert day["latest_spo2_percent"] == 96
    assert day["latest_spo2_time_local"] == "2026-10-29T06:59:00-04:00"
    assert day["latest_respiration_brpm"] == 15.0
    assert day["latest_respiration_time_gmt"] == "2026-10-29T13:00:00Z"
    assert day["latest_respiration_time_local"] == "2026-10-29T09:00:00-04:00"  # the day's offset


@pytest.mark.asyncio
async def test_daily_floors_as_height_get_feet_for_a_us_account(app, mock_garmin_client):
    mock_garmin_client.get_stats.return_value = DAY

    day = await _call(app, "get_stats", {"date": D})

    assert day["floors_ascended_meters"] == 30.48
    assert day["floors_ascended_feet"] == 100
    assert day["floors_descended_feet"] == 89


# --- readiness and body battery ----------------------------------------------

@pytest.mark.asyncio
@pytest.mark.parametrize("tool", ["get_training_readiness", "get_morning_training_readiness"])
async def test_readiness_gives_garmins_full_feedback(app, mock_garmin_client, tool):
    snapshot = {"calendarDate": D, "score": 71, "feedbackShort": "WELL_RECOVERED",
                "feedbackLong": "WELL_RECOVERED_RESTED", "validSleep": True,
                "inputContext": "AFTER_WAKEUP_RESET",
                "recoveryTimeChangePhrase": "REACHED_ZERO"}
    mock_garmin_client.get_training_readiness.return_value = [snapshot]
    mock_garmin_client.get_morning_training_readiness.return_value = snapshot

    data = await _call(app, tool, {"date": D})
    entry = data[0] if isinstance(data, list) else data

    assert entry["feedback_long"] == "WELL_RECOVERED_RESTED"
    assert entry["valid_sleep"] is True
    # FORK.md invariant: recovery comes from recoveryTime, never the phrase.
    assert "REACHED_ZERO" not in json.dumps(data)


@pytest.mark.asyncio
async def test_body_battery_gives_garmins_end_of_day_verdict(app, mock_garmin_client):
    mock_garmin_client.get_body_battery.return_value = [{
        "date": D, "charged": 51, "drained": 40,
        "startTimestampGMT": "2026-10-29T04:00:00.0", "startTimestampLocal": "2026-10-29T00:00:00.0",
        "endOfDayBodyBatteryDynamicFeedbackEvent": {
            "eventTimestampGmt": "2026-10-30T03:59:00.0", "bodyBatteryLevel": "MODERATE",
            "feedbackShortType": "BALANCED_DAY", "feedbackLongType": "BALANCED_DAY_WITH_RECOVERY"},
    }]

    day = (await _call(app, "get_body_battery", {"start_date": D, "end_date": D}))[0]

    assert day["end_of_day_level_band"] == "MODERATE"
    assert day["end_of_day_feedback"] == "BALANCED_DAY"
    assert day["end_of_day_feedback_long"] == "BALANCED_DAY_WITH_RECOVERY"
    assert day["end_of_day_feedback_time_local"] == "2026-10-29T23:59:00-04:00"


# --- activities ---------------------------------------------------------------

ACTIVITY = {
    "activityId": 1, "activityName": "Morning Run", "locationName": "Brooklyn",
    "activityTypeDTO": {"typeKey": "running"},
    "timeZoneUnitDTO": {"unitKey": "America/New_York", "timeZone": "America/New_York"},
    "metadataDTO": {"personalRecord": True, "lapCount": 5},
    "summaryDTO": {
        "startTimeGMT": "2026-10-29T11:00:00.0", "startTimeLocal": "2026-10-29T07:00:00.0",
        "distance": 8046.72, "duration": 2700.0, "averageSpeed": 2.98,
        "aerobicTrainingEffectMessage": "IMPROVING_AEROBIC_BASE_8",
        "anaerobicTrainingEffectMessage": "NO_ANAEROBIC_BENEFIT_0",
        "impactLoad": 41.2,
        "beginPotentialStamina": 100.0, "endPotentialStamina": 72.0, "minAvailableStamina": 68.0,
        "avgRespirationRate": 32.5, "minRespirationRate": 18.0, "maxRespirationRate": 44.0,
        "waterEstimated": 591.47,
        "verticalRatio": 8.1, "groundContactBalanceLeft": 49.6, "stepSpeedLossPercent": 4.2,
        "stepSpeedLoss": 0.125,
        "avgGradeAdjustedSpeed": 3.05, "minPower": 120,
        "averageTemperature": 12.0, "minTemperature": 10.0, "maxTemperature": 15.0,
    },
}


@pytest.mark.asyncio
async def test_activity_gives_stamina_breathing_sweat_and_where_it_was(app, mock_garmin_client):
    mock_garmin_client.get_activity.return_value = ACTIVITY

    run = await _call(app, "get_activity", {"activity_id": 1})

    assert (run["stamina_start_percent"], run["stamina_end_percent"],
            run["stamina_min_available_percent"]) == (100.0, 72.0, 68.0)
    assert (run["avg_respiration_brpm"], run["min_respiration_brpm"],
            run["max_respiration_brpm"]) == (32.5, 18.0, 44.0)
    assert run["sweat_loss_ml"] == 591.47
    assert run["sweat_loss_fl_oz"] == 20.0
    assert run["impact_load"] == 41.2
    assert run["training_effect_message"] == "IMPROVING_AEROBIC_BASE_8"
    assert run["anaerobic_training_effect_message"] == "NO_ANAEROBIC_BENEFIT_0"
    assert (run["avg_vertical_ratio_percent"], run["avg_ground_contact_balance_left_percent"],
            run["step_speed_loss_percent"]) == (8.1, 49.6, 4.2)
    assert run["step_speed_loss_mps"] == 0.125
    assert run["min_power_watts"] == 120
    assert run["location_name"] == "Brooklyn"
    assert run["time_zone"] == "America/New_York"
    assert run["personal_record"] is True


@pytest.mark.asyncio
async def test_activity_temperature_and_grade_adjusted_pace_get_us_companions(app, mock_garmin_client):
    mock_garmin_client.get_activity.return_value = ACTIVITY

    run = await _call(app, "get_activity", {"activity_id": 1})

    assert (run["min_temperature_c"], run["max_temperature_c"]) == (10.0, 15.0)
    assert (run["min_temperature_f"], run["max_temperature_f"]) == (50.0, 59.0)
    assert run["avg_temperature_f"] == 53.6
    assert run["avg_grade_adjusted_speed_mps"] == 3.05
    assert run["avg_grade_adjusted_pace_per_mile"] == "8:48"  # 1609.344 / 3.05 = 527.7 s


@pytest.mark.asyncio
async def test_activity_sweat_loss_stays_in_ml_for_a_metric_account(app, mock_garmin_client):
    mock_garmin_client.get_unit_system.return_value = "metric"
    mock_garmin_client.get_activity.return_value = ACTIVITY

    run = await _call(app, "get_activity", {"activity_id": 1})

    assert run["sweat_loss_ml"] == 591.47
    assert "sweat_loss_fl_oz" not in run


LISTED = {
    "activityId": 1, "activityName": "Morning Run", "activityType": {"typeKey": "running"},
    "startTimeGMT": "2026-10-29 11:00:00", "startTimeLocal": "2026-10-29 07:00:00",
    "distance": 8046.72, "duration": 2700.0, "averageSpeed": 2.98,
    "aerobicTrainingEffect": 3.4, "anaerobicTrainingEffect": 0.8,
    "trainingEffectLabel": "AEROBIC_BASE", "activityTrainingLoad": 112.5,
    "differenceBodyBattery": -14, "vO2MaxValue": 51.0,
    "moderateIntensityMinutes": 12, "vigorousIntensityMinutes": 30,
    "avgRespirationRate": 32.5, "averageRunningCadenceInStepsPerMinute": 168.0, "avgPower": 255.0,
    "lapCount": 5, "locationName": "Brooklyn", "pr": True,
    "hrTimeInZone_1": 60.0, "hrTimeInZone_2": 600.0, "hrTimeInZone_3": 1500.0,
    "hrTimeInZone_4": 480.0, "hrTimeInZone_5": 60.0,
    "fastestSplit_1000": 318.2, "fastestSplit_1609": 520.4, "fastestSplit_5000": 1650.9,
}


def _assert_list_details(activity):
    assert [activity[f"hr_zone_{n}_seconds"] for n in range(1, 6)] == [60.0, 600.0, 1500.0, 480.0, 60.0]
    assert (activity["fastest_km_seconds"], activity["fastest_mile_seconds"],
            activity["fastest_5k_seconds"]) == (318.2, 520.4, 1650.9)
    assert (activity["aerobic_training_effect"], activity["anaerobic_training_effect"]) == (3.4, 0.8)
    assert activity["training_effect_label"] == "AEROBIC_BASE"
    assert activity["training_load"] == 112.5
    assert activity["body_battery_impact"] == -14
    assert activity["vo2_max"] == 51.0
    assert activity["avg_respiration_brpm"] == 32.5
    assert activity["location_name"] == "Brooklyn"
    assert activity["personal_record"] is True


@pytest.mark.asyncio
async def test_activity_list_gives_zones_fastest_splits_and_training_effect(app, mock_garmin_client):
    mock_garmin_client.get_activities.return_value = [LISTED]

    data = await _call(app, "get_activities", {"start": 0, "limit": 1})

    _assert_list_details(data["activities"][0])


@pytest.mark.asyncio
async def test_activities_by_date_give_the_same_details(app, mock_garmin_client):
    mock_garmin_client.connectapi.return_value = [LISTED]

    data = await _call(app, "get_activities_by_date", {"start_date": D, "end_date": D})

    _assert_list_details(data["activities"][0])


@pytest.mark.asyncio
async def test_activities_for_a_date_give_the_same_details(app, mock_garmin_client):
    mock_garmin_client.get_activities_fordate.return_value = {"ActivitiesForDay": {"payload": [LISTED]}}

    activity = (await _call(app, "get_activities_fordate", {"date": D}))["activities"][0]

    _assert_list_details(activity)


@pytest.mark.asyncio
async def test_laps_give_running_dynamics_power_breathing_and_temperature(app, mock_garmin_client):
    mock_garmin_client.get_activity_splits.return_value = {"activityId": 1, "lapDTOs": [{
        "lapIndex": 1, "startTimeGMT": "2026-10-29T11:00:00.0", "distance": 1609.34,
        "duration": 540.0, "averageSpeed": 2.98,
        "maxRunCadence": 182, "maxPower": 390, "minPower": 140, "normalizedPower": 262,
        "groundContactTime": 248.0, "groundContactBalanceLeft": 49.7, "strideLength": 107.0,
        "verticalOscillation": 8.6, "verticalRatio": 8.0, "stepSpeedLossPercent": 4.1,
        "stepSpeedLoss": 0.122,
        "avgRespirationRate": 31.0, "maxRespirationRate": 40.0,
        "averageTemperature": 12.0, "minTemperature": 11.0, "maxTemperature": 13.0,
        "maxElevation": 30.0, "minElevation": 12.0,
    }]}

    lap = (await _call(app, "get_activity_splits", {"activity_id": 1}))["laps"][0]

    assert (lap["max_cadence"], lap["max_power_watts"], lap["min_power_watts"],
            lap["normalized_power_watts"]) == (182, 390, 140, 262)
    assert (lap["avg_ground_contact_time_ms"], lap["avg_ground_contact_balance_left_percent"]) == (248.0, 49.7)
    assert (lap["avg_stride_length_cm"], lap["avg_stride_length_in"]) == (107.0, 42.1)
    assert (lap["avg_vertical_oscillation_cm"], lap["avg_vertical_ratio_percent"]) == (8.6, 8.0)
    assert (lap["step_speed_loss_percent"], lap["step_speed_loss_mps"]) == (4.1, 0.122)
    assert (lap["avg_respiration_brpm"], lap["max_respiration_brpm"]) == (31.0, 40.0)
    assert (lap["min_temperature_c"], lap["max_temperature_f"]) == (11.0, 55.4)
    assert (lap["max_elevation_feet"], lap["min_elevation_feet"]) == (98, 39)


# --- training ---------------------------------------------------------------

@pytest.mark.asyncio
async def test_training_status_says_whether_it_is_paused_and_since_when(app, mock_garmin_client):
    mock_garmin_client.get_devices.return_value = [
        {"deviceId": 100, "displayName": "Forerunner", "primaryDevice": True}]
    mock_garmin_client.get_training_status.return_value = {"mostRecentTrainingStatus": {
        "latestTrainingStatusData": {"100": {
            "calendarDate": D, "trainingStatus": "PRODUCTIVE", "trainingPaused": True,
            "sinceDate": "2026-10-20",
            "acuteTrainingLoadDTO": {"dailyTrainingLoadAcute": 410, "acwrStatus": "OPTIMAL",
                                     "acwrStatusFeedback": "FEEDBACK_2"}}}}}

    status = await _call(app, "get_training_status", {"date": D})

    assert status["training_paused"] is True
    assert status["status_since_date"] == "2026-10-20"
    assert status["acwr_status_feedback"] == "FEEDBACK_2"


@pytest.mark.asyncio
async def test_hrv_trend_gives_each_nights_baseline_band(app, mock_garmin_client):
    mock_garmin_client.get_hrv_data.return_value = {"hrvSummary": {
        "lastNightAvg": 52.0, "status": "BALANCED",
        "baseline": {"lowUpper": 40, "balancedLow": 45, "balancedUpper": 60, "markerValue": 0.55}}}

    night = (await _call(app, "get_hrv_trend", {"start_date": D, "end_date": D}))["trend"][0]

    assert (night["baseline_low_upper_ms"], night["baseline_balanced_low_ms"],
            night["baseline_balanced_high_ms"]) == (40, 45, 60)


@pytest.mark.asyncio
async def test_endurance_score_gives_garmins_feedback(app, mock_garmin_client):
    mock_garmin_client.get_endurance_score.return_value = {"enduranceScoreDTO": {
        "overallScore": 6420, "classification": 3, "feedbackPhrase": "ENDURANCE_SCORE_INCREASING"}}

    score = await _call(app, "get_endurance_score", {"start_date": D, "end_date": D})

    assert score["feedback"] == "ENDURANCE_SCORE_INCREASING"


@pytest.mark.asyncio
async def test_personal_records_name_the_activity_and_when_the_record_began(app, mock_garmin_client):
    mock_garmin_client.get_personal_record.return_value = [{
        "typeId": 3, "value": 1500.0, "activityId": 7, "activityName": "Parkrun",
        "activityType": "running",
        # 13:05 GMT, 9:05 AM in New York
        "prStartTimeGmt": 1792587900000, "prStartTimeLocal": 1792573500000,
        "prStartTimeLocalFormatted": "2026-10-21T09:05:00.0"}]

    record = (await _call(app, "get_personal_record", {}))[0]

    assert (record["activity_name"], record["activity_type"]) == ("Parkrun", "running")
    assert record["pr_start_time_gmt"] == "2026-10-21T13:05:00Z"
    assert record["pr_start_time_local"] == "2026-10-21T09:05:00-04:00"


@pytest.mark.asyncio
async def test_coach_plans_give_the_goal_in_seconds_and_the_schedule(app, mock_garmin_client):
    def connectapi(path, **_):
        if path.endswith("/active"):
            return [{"athletePlanId": 9, "goalTimeSeconds": 6300, "workoutsPerWeek": 4,
                     "workoutCalendarDays": ["TUESDAY", "THURSDAY", "SATURDAY", "SUNDAY"],
                     "longRunDay": "SUNDAY", "athleteRace": {"raceName": "Half"}}]
        return []
    mock_garmin_client.connectapi.side_effect = connectapi

    plan = (await _call(app, "get_coach_plans", {"include_completed": False}))["plans"][0]

    assert plan["goal_time"] == "1:45:00"
    assert plan["goal_time_seconds"] == 6300
    assert plan["workout_days"] == ["TUESDAY", "THURSDAY", "SATURDAY", "SUNDAY"]
    assert plan["long_run_day"] == "SUNDAY"


# --- nutrition, devices, weigh-ins, gear -------------------------------------

@pytest.mark.asyncio
async def test_nutrition_summary_gives_the_rest_of_each_days_totals_and_goals(app, mock_garmin_client):
    mock_garmin_client.connectapi.return_value = {"dailyNutritionSummaries": [{
        "mealDate": D,
        "dailyNutritionContent": {"calories": 2100, "carbs": 240, "protein": 130, "fat": 70,
                                  "fiber": 31, "sugar": 52, "addedSugars": 18, "saturatedFat": 21,
                                  "transFat": 0, "cholesterol": 310, "sodium": 2300,
                                  "potassium": 3400, "vitaminC": 95, "iron": None},
        "dailyNutritionGoals": {"calories": 2200, "adjustedCalories": 2650, "protein": 140,
                                "carbs": 250, "fat": 73, "fiber": 30, "addedSugars": 36,
                                "saturatedFat": 24, "calcium": 1000, "iron": 8,
                                "vitaminA": 900, "vitaminD": 15},
        "mealDetails": [{"loggedFoods": [{}, {}]}],
    }]}

    day = (await _call(app, "get_nutrition_summary_between_dates",
                       {"start_date": D, "end_date": D}))["days"][0]

    assert (day["fiber"], day["sugar"], day["added_sugars"], day["saturated_fat"]) == (31, 52, 18, 21)
    assert day["trans_fat"] == 0  # a logged zero is kept
    assert (day["cholesterol"], day["sodium"], day["potassium"], day["vitamin_c"]) == (310, 2300, 3400, 95)
    assert "iron" not in day  # Garmin had none
    assert (day["calorie_goal"], day["adjusted_calorie_goal"]) == (2200, 2650)
    assert (day["protein_goal"], day["carbs_goal"], day["fat_goal"], day["fiber_goal"]) == (140, 250, 73, 30)
    assert (day["added_sugars_goal"], day["saturated_fat_goal"]) == (36, 24)
    assert (day["calcium_goal"], day["iron_goal"], day["vitamin_a_goal"],
            day["vitamin_d_goal"]) == (1000, 8, 900, 15)
    assert day["item_count"] == 2


@pytest.mark.asyncio
async def test_devices_name_the_product_beside_a_custom_name(app, mock_garmin_client):
    mock_garmin_client.get_devices.return_value = [
        {"deviceId": 100, "displayName": "Morning watch", "productDisplayName": "Forerunner 970"}]

    device = (await _call(app, "get_devices", {}))
    device = device[0] if isinstance(device, list) else device["devices"][0]

    assert device["device_name"] == "Morning watch"
    assert device["product_name"] == "Forerunner 970"


@pytest.mark.asyncio
@pytest.mark.parametrize("tool, arguments", [
    ("get_weigh_ins", {"start_date": D, "end_date": D}),
    ("get_daily_weigh_ins", {"date": D}),
])
async def test_weigh_ins_give_the_change_from_the_last_one(app, mock_garmin_client, tool, arguments):
    weigh_in = {"calendarDate": D, "weight": 72000.0, "weightDelta": -453.6,
                "timestampGMT": 1793277000000, "date": 1793262600000}
    mock_garmin_client.get_weigh_ins.return_value = {
        "dailyWeightSummaries": [{"allWeightMetrics": [weigh_in]}]}
    mock_garmin_client.get_daily_weigh_ins.return_value = {"dateWeightList": [weigh_in]}

    measurement = (await _call(app, tool, arguments))["measurements"][0]

    assert measurement["weight_change_grams"] == -453.6
    assert measurement["weight_change_lb"] == -1.0


@pytest.mark.asyncio
async def test_gear_gives_make_and_model(app, mock_garmin_client):
    mock_garmin_client.get_device_last_used.return_value = {"userProfileNumber": 1}
    mock_garmin_client.get_gear.return_value = [{
        "uuid": "g1", "displayName": "Daily trainers", "customMakeModel": "Ghost 16",
        "gearMakeName": "Brooks", "gearModelName": "Ghost 16", "gearStatusName": "active"}]
    mock_garmin_client.get_gear_defaults.return_value = []

    gear = await _call(app, "get_gear", {"include_stats": False})
    item = (gear["gear"] if isinstance(gear, dict) else gear)[0]

    assert (item["make"], item["model"]) == ("Brooks", "Ghost 16")


@pytest.mark.asyncio
async def test_gear_takes_brand_and_model_from_v2_not_the_legacy_placeholders(app, mock_garmin_client):
    """For gear picked from Garmin's catalog, the legacy list reads "Other" /
    "Unknown Shoes". The v2 list has
    the names for active gear; a retired shoe's are in its v2 record by UUID
    (the list ignores a status filter)."""
    mock_garmin_client.get_device_last_used.return_value = {"userProfileNumber": 1}
    placeholders = {"gearMakeName": "Other", "gearModelName": "Unknown Shoes"}
    mock_garmin_client.get_gear.return_value = [
        {"uuid": "aaaa1111bbbb2222cccc3333dddd4444", "customMakeModel": "Brooks Ghost AMP",
         "gearStatusName": "active", **placeholders},
        {"uuid": "eeee5555ffff6666aaaa7777bbbb8888", "customMakeModel": "ASICS Gel-Cumulus 28",
         "gearStatusName": "retired", **placeholders},
        {"uuid": "99990000aaaabbbbccccddddeeeeffff", "customMakeModel": "Old shoe",
         "gearStatusName": "retired", **placeholders},
    ]
    mock_garmin_client.get_gear_defaults.return_value = []
    asked = []

    def connectapi(path, **_):
        asked.append(path)
        if path == "/gear-service/gear/v2/list":
            # Hyphenated, as v2 writes UUIDs; the model is the text typed for "Other".
            return [{"uuid": "aaaa1111-bbbb-2222-cccc-3333dddd4444", "status": "ACTIVE",
                     "brand": "Brooks", "model": "Ghost AMP", "notes": "Sunday easy",
                     "durationUsedSeconds": 26000, "daysUsed": 10, "usageType": "DISTANCE",
                     "maxUsageDurationSeconds": 0}]
        if path == "/gear-service/gear/v2/eeee5555-ffff-6666-aaaa-7777bbbb8888":
            return {"uuid": "eeee5555-ffff-6666-aaaa-7777bbbb8888", "status": "RETIRED",
                    "brand": "ASICS", "model": "Gel-Cumulus 28", "notes": "Replaced"}
        if path == "/gear-service/gear/v2/99990000-aaaa-bbbb-cccc-ddddeeeeffff":
            return []  # an answer that is not a record
        raise RuntimeError("API call client error (404)")
    mock_garmin_client.connectapi.side_effect = connectapi

    active, retired, unknown = (await _call(app, "get_gear", {"include_stats": False}))["gear"]

    assert (active["make"], active["model"], active["notes"]) == ("Brooks", "Ghost AMP", "Sunday easy")
    # Time on the shoe and days used, from the v2 record; a limit by distance
    # has no duration limit to give.
    assert (active["duration_used_seconds"], active["days_used"], active["limit_by"]) == (26000, 10, "distance")
    assert "max_duration_seconds" not in active
    assert (retired["make"], retired["model"], retired["notes"]) == ("ASICS", "Gel-Cumulus 28", "Replaced")
    # Garmin has no record: no names rather than its placeholders.
    assert (unknown["make"], unknown["model"]) == (None, None)
    # Only gear the list left out is asked for by UUID.
    assert "/gear-service/gear/v2/aaaa1111-bbbb-2222-cccc-3333dddd4444" not in asked


@pytest.mark.asyncio
async def test_gear_stats_count_activities_by_type_from_the_v2_record(app, mock_garmin_client):
    """The v2 list leaves the per-type counts out, even for active gear; the
    gear's own v2 record has them."""
    mock_garmin_client.get_device_last_used.return_value = {"userProfileNumber": 1}
    mock_garmin_client.get_gear.return_value = [
        {"uuid": "aaaa1111bbbb2222cccc3333dddd4444", "displayName": "Daily", "gearStatusName": "active"}]
    mock_garmin_client.get_gear_defaults.return_value = []
    mock_garmin_client.get_gear_stats.return_value = {"totalActivities": 14, "totalDistance": 47083.9}

    def connectapi(path, **_):
        if path == "/gear-service/gear/v2/list":
            return [{"uuid": "aaaa1111-bbbb-2222-cccc-3333dddd4444", "status": "ACTIVE"}]
        if path == "/gear-service/gear/v2/aaaa1111-bbbb-2222-cccc-3333dddd4444":
            return {"uuid": "aaaa1111-bbbb-2222-cccc-3333dddd4444", "countsByActivityType": [
                {"activityTypeKey": "running", "count": 10}, {"activityTypeKey": "walking", "count": 4}]}
        raise RuntimeError("API call client error (404)")
    mock_garmin_client.connectapi.side_effect = connectapi

    item = (await _call(app, "get_gear", {}))["gear"][0]

    assert item["stats"]["total_activities"] == 14
    assert item["stats"]["activities_by_type"] == {"running": 10, "walking": 4}


@pytest.mark.parametrize("uuid, expected", [
    ("0a5f2f9e63a742b4bf326dcc84fe8ce6", "0a5f2f9e-63a7-42b4-bf32-6dcc84fe8ce6"),
    ("0A5F2F9E-63A7-42B4-BF32-6DCC84FE8CE6", "0a5f2f9e-63a7-42b4-bf32-6dcc84fe8ce6"),
    ("short", None),
    (None, None),
])
def test_a_legacy_gear_uuid_is_hyphenated_for_the_v2_record(uuid, expected):
    from garmin_mcp.gear_management import _hyphenated_gear_uuid

    assert _hyphenated_gear_uuid(uuid) == expected


@pytest.mark.parametrize("names, expected", [
    (("adidas", "Other"), "adidas"),
    ((None, "Brooks"), "Brooks"),
    (("Other", "Unknown Shoes"), None),
    (("", "  "), None),
    (("unknown bike", None), None),
    ((" ASICS ",), "ASICS"),
])
def test_catalog_name_skips_garmins_placeholders(names, expected):
    from garmin_mcp.gear_management import _catalog_name

    assert _catalog_name(*names) == expected


# --- devices and the small gaps -----------------------------------------------

@pytest.mark.asyncio
async def test_devices_read_garmins_live_names_for_firmware_status_and_primary(app, mock_garmin_client):
    """Upstream reads softwareVersionString, deviceStatusName and
    primaryDevice; a live device list has currentFirmwareVersion,
    deviceStatus and primary instead, so all three drop out."""
    mock_garmin_client.get_devices.return_value = [
        {"deviceId": 1, "productDisplayName": "fenix 8", "currentFirmwareVersion": "21.19",
         "deviceStatus": "ACTIVE", "primary": True},
        {"deviceId": 2, "productDisplayName": "Older", "softwareVersionString": "9.10",
         "currentFirmwareVersion": "9.1", "deviceStatusName": "Active", "deviceStatus": "ACTIVE",
         "primaryDevice": False, "primary": True},
    ]

    live, upstream = await _call(app, "get_devices", {})

    assert (live["software_version"], live["status"], live["is_primary"]) == ("21.19", "ACTIVE", True)
    # Upstream's names, where a device has them, still win.
    assert (upstream["software_version"], upstream["status"], upstream["is_primary"]) == \
        ("9.10", "Active", False)


@pytest.mark.asyncio
async def test_device_settings_give_auto_detect_do_not_disturb_and_intensity_zones(app, mock_garmin_client):
    mock_garmin_client.get_device_settings.return_value = {
        "deviceId": 1, "timeFormat": "time_twelve_hr",
        "autoActivityDetect": {"autoActivityDetectEnabled": True, "runningEnabled": True,
                               "walkingEnabled": True, "cyclingEnabled": False,
                               "swimmingEnabled": False, "drivingEnabled": None},
        "dndEnabled": False, "startOfWeek": "SUNDAY", "mountingSide": "LEFT",
        "moderateIntensityMinutesHrZone": 2, "vigorousIntensityMinutesHrZone": 4,
        "intensityMinutesCalcMethod": "AUTO", "lactateThresholdAutoDetectEnabled": True,
        "language": 0, "supportedLanguages": [{"id": 0, "name": "English"}, {"id": 1, "name": "French"}],
    }

    settings = await _call(app, "get_device_settings", {"device_id": 1})

    assert settings["auto_activity_detect"] == {
        "enabled": True, "running": True, "walking": True, "cycling": False, "swimming": False}
    assert (settings["do_not_disturb_enabled"], settings["start_of_week"], settings["wrist"]) == \
        (False, "SUNDAY", "LEFT")
    assert (settings["moderate_intensity_minutes_hr_zone"],
            settings["vigorous_intensity_minutes_hr_zone"]) == (2, 4)
    assert settings["lactate_threshold_auto_detect"] is True
    assert settings["language"] == "English"  # Garmin's id, named from its own list


@pytest.mark.asyncio
async def test_health_status_gives_garmins_feedback_for_each_metric(app, mock_garmin_client):
    day = {"calendarDate": D, "metrics": [
        {"type": "HRV", "value": 55, "status": "IN_RANGE", "feedbackKey": "HRV_NORMAL"}]}
    mock_garmin_client.connectapi.side_effect = lambda path, **_: [day] if path.count("/") > 4 else day

    single = await _call(app, "get_health_status", {"date": D})
    ranged = await _call(app, "get_health_status_range", {"start_date": D, "end_date": D})

    assert single["heart_rate_variability_ms"]["feedback"] == "HRV_NORMAL"
    days = ranged["days"] if isinstance(ranged, dict) else ranged
    assert days[0]["heart_rate_variability_ms"]["feedback"] == "HRV_NORMAL"


@pytest.mark.asyncio
async def test_sleep_need_says_what_moved_it_off_the_baseline(app, mock_garmin_client):
    night = json.loads(json.dumps(NIGHT))
    night["dailySleepDTO"]["sleepNeed"].update(
        hrvAdjustment="INCREASING", napAdjustment="NO_CHANGE",
        sleepHistoryAdjustment="DECREASING", trainingFeedback="CHRONIC")
    mock_garmin_client.get_sleep_data.return_value = night

    summary = await _call(app, "get_sleep_summary", {"date": D})

    assert (summary["sleep_need_hrv_adjustment"], summary["sleep_need_nap_adjustment"],
            summary["sleep_need_sleep_history_adjustment"], summary["sleep_need_training_feedback"]) == \
        ("INCREASING", "NO_CHANGE", "DECREASING", "CHRONIC")


@pytest.mark.asyncio
async def test_stats_range_gives_each_days_step_goal_and_distance(app, mock_garmin_client):
    def connectapi(path, params=None, **_):
        if (params or {}).get("statsType") == "STEPS":
            return {"values": [{"calendarDate": D, "values": {
                "totalSteps": 12061, "stepGoal": 5000, "totalDistance": 9624}}]}
        return {"values": [{"calendarDate": D, "values": {"totalCalories": 2594}}]}
    mock_garmin_client.connectapi.side_effect = connectapi

    day = (await _call(app, "get_stats_range", {"start_date": D, "end_date": D}))["days"][0]

    assert (day["steps"], day["step_goal"], day["distance_meters"]) == (12061, 5000, 9624)
    assert day["distance_miles"] == 5.98


@pytest.mark.asyncio
async def test_activity_list_gives_power_zones_and_power(app, mock_garmin_client):
    mock_garmin_client.get_activities.return_value = [dict(
        LISTED, maxPower=410.0, normPower=262.0,
        **{f"powerTimeInZone_{n}": float(n * 60) for n in range(1, 6)})]

    activity = (await _call(app, "get_activities", {"start": 0, "limit": 1}))["activities"][0]

    assert [activity[f"power_zone_{n}_seconds"] for n in range(1, 6)] == [60.0, 120.0, 180.0, 240.0, 300.0]
    assert (activity["max_power_watts"], activity["normalized_power_watts"]) == (410.0, 262.0)


@pytest.mark.asyncio
async def test_sleep_summary_gives_sleep_coach_bedtime_and_alignment_as_clock_times(app, mock_garmin_client):
    """Garmin's minutes after local midnight, negative for the evening
    before; verified live against the Sleep Coach screen."""
    night = json.loads(json.dumps(NIGHT))
    night["dailySleepDTO"]["sleepNeed"].update(recommendedBedtimeStartMins=-30, recommendedBedtimeEndMins=-10)
    night["dailySleepDTO"]["nextSleepNeed"].update(recommendedBedtimeStartMins=15, recommendedBedtimeEndMins=35)
    night["dailySleepDTO"]["sleepAlignment"] = {
        "status": "AHEAD", "optimalSleepWindowStartMins": -60, "optimalSleepWindowEndMins": 450,
        "optimalSleepWindowMidpointMins": 195, "lastSleepMidpointMins": 150}
    mock_garmin_client.get_sleep_data.return_value = night

    summary = await _call(app, "get_sleep_summary", {"date": D})

    assert (summary["next_sleep_need_bedtime_start_clock"],
            summary["next_sleep_need_bedtime_end_clock"]) == ("00:15", "00:35")
    assert (summary["sleep_need_bedtime_start_clock"],
            summary["sleep_need_bedtime_end_clock"]) == ("23:30", "23:50")
    assert summary["sleep_alignment"] == "AHEAD"
    assert (summary["optimal_sleep_window_start_clock"],
            summary["optimal_sleep_window_end_clock"]) == ("23:00", "07:30")
    assert (summary["optimal_sleep_midpoint_clock"], summary["last_sleep_midpoint_clock"]) == ("03:15", "02:30")


@pytest.mark.parametrize("minutes, clock", [
    (0, "00:00"), (20, "00:20"), (-80, "22:40"), (420, "07:00"), (1440, "00:00"),
    (-1, "23:59"), (89.6, "01:30"), (None, None), (True, None), ("60", None),
])
def test_minutes_from_midnight_read_as_a_local_time_of_day(minutes, clock):
    from garmin_mcp.health_wellness import _clock_from_midnight

    assert _clock_from_midnight(minutes) == clock


@pytest.mark.asyncio
async def test_devices_say_what_kind_each_is_and_which_tracks_activity(app, mock_garmin_client):
    """A watch, a scale and a strap can each be primary -- primary for their
    kind. The kind and the activity tracker say which is which."""
    # The live shape: a type name, feature categories, a scale flag.
    mock_garmin_client.get_devices.return_value = [
        {"deviceId": 1, "productDisplayName": "fenix 8", "deviceTypeSimpleName": "Garmin fenix 8",
         "deviceCategories": ["FITNESS", "WELLNESS", "GOLF", "OUTDOOR"], "weightScale": False,
         "primary": True, "primaryActivityTrackerIndicator": True},
        {"deviceId": 2, "productDisplayName": "Index S2", "deviceTypeSimpleName": None,
         "deviceCategories": ["WELLNESS"], "weightScale": True,
         "primary": True, "primaryActivityTrackerIndicator": False},
    ]

    watch, scale = await _call(app, "get_devices", {})

    assert (watch["device_type"], watch["is_primary"], watch["is_primary_activity_tracker"]) == \
        ("Garmin fenix 8", True, True)
    assert watch["categories"] == ["FITNESS", "WELLNESS", "GOLF", "OUTDOOR"]
    assert watch["is_weight_scale"] is False
    assert "device_type" not in scale  # Garmin gives a scale no type name
    assert (scale["categories"], scale["is_weight_scale"], scale["is_primary_activity_tracker"]) == \
        (["WELLNESS"], True, False)
