"""
Activity Management functions for Garmin Connect MCP Server
"""
import json
import datetime
import sys
from typing import Any, Dict, List, Optional, Union

from mcp.server.fastmcp import Context
from garmin_mcp import distance_check
from garmin_mcp.client_resolver import get_client
from garmin_mcp.times import (
    add_local_siblings,
    offset_from_pair,
    profile_time_zone,
    put_times,
    zone_garmin_times,
)
from garmin_mcp.units import account_unit_system, add_account_units, format_duration
from garmin_mcp.write_errors import WriteTracker

# FIT stores lap distance as uint32 centimetres. A device that writes a small
# negative distance (seen on zero-length laps at a lap/stop boundary) wraps it
# to just under 2**32 / 100 m, e.g. -4 cm -> 42,949,672.92 m. Garmin's own
# splits API passes the wrapped value through unchanged.
_UINT32_DISTANCE_WRAP_M = 2**32 / 100
_MAX_WRAPPED_NEGATIVE_M = 1000.0


def sanitize_lap_distance(value):
    """Return ``value``, or None if it is a wrapped-around negative distance."""
    if (
        isinstance(value, (int, float))
        and _UINT32_DISTANCE_WRAP_M - _MAX_WRAPPED_NEGATIVE_M <= value <= _UINT32_DISTANCE_WRAP_M
    ):
        return None
    return value


def _label_split_times(payload, key):
    """endTimeGMT and the like get a local time, at the split's own offset.

    FORK: Garmin sends startTimeGMT with startTimeLocal but endTimeGMT alone.
    The start pair gives each split's offset.
    """
    splits = payload.get(key) if isinstance(payload, dict) else None
    for split in splits if isinstance(splits, list) else []:
        if isinstance(split, dict):
            offset = offset_from_pair(split.get('startTimeGMT'), split.get('startTimeLocal'))
            add_local_siblings(split, offset)
            zone_garmin_times(split, offset)
    return payload


# Millilitres in a US fluid ounce.
_ML_PER_FL_OZ = 29.5735


def _list_activity_details(a: Dict[str, Any]) -> Dict[str, Any]:
    """Per-activity fields from Garmin's activity list that upstream's list
    tools leave out: training effect, heart rate zones, the fastest km, mile
    and 5K inside the activity, and more.

    Garmin's list keys; hrTimeInZone_N and fastestSplit_N are in seconds.
    """
    details = {
        "aerobic_training_effect": a.get('aerobicTrainingEffect'),
        "anaerobic_training_effect": a.get('anaerobicTrainingEffect'),
        "training_effect_label": a.get('trainingEffectLabel'),
        "training_load": a.get('activityTrainingLoad'),
        "body_battery_impact": a.get('differenceBodyBattery'),
        "vo2_max": a.get('vO2MaxValue'),
        "moderate_intensity_minutes": a.get('moderateIntensityMinutes'),
        "vigorous_intensity_minutes": a.get('vigorousIntensityMinutes'),
        "avg_respiration_brpm": a.get('avgRespirationRate'),
        "avg_cadence": a.get('averageRunningCadenceInStepsPerMinute'),
        "avg_power_watts": a.get('avgPower'),
        "lap_count": a.get('lapCount'),
        "location_name": a.get('locationName'),
        "personal_record": a.get('pr'),
    }
    details["max_power_watts"] = a.get('maxPower')
    details["normalized_power_watts"] = a.get('normPower')
    for zone in range(1, 6):
        details[f"hr_zone_{zone}_seconds"] = a.get(f'hrTimeInZone_{zone}')
        details[f"power_zone_{zone}_seconds"] = a.get(f'powerTimeInZone_{zone}')
    for meters, name in ((1000, "km"), (1609, "mile"), (5000, "5k")):
        details[f"fastest_{name}_seconds"] = a.get(f'fastestSplit_{meters}')
    return details


def _sensor_names(client: Any):
    """Product id -> a paired sensor's name, from Garmin's sensor list (fetched once, on demand)."""
    cache: Dict[str, List[Dict[str, Any]]] = {}

    def name(product: Any) -> Optional[str]:
        if "sensors" not in cache:
            try:
                sensors = client.get_sensors()
            except Exception:
                sensors = []
            cache["sensors"] = [s for s in sensors if isinstance(s, dict)] if isinstance(sensors, list) else []
        return next(
            (s["deviceName"] for s in cache["sensors"]
             if s.get("productId") == product and isinstance(s.get("deviceName"), str)),
            None,
        )

    return name


def _distance_check(client: Any, activity_id: int, recorded_meters: float) -> Optional[Dict[str, Any]]:
    """distance_check.check on the activity's original FIT file, or None when unavailable.

    FORK: get_activity reads the FIT file for runs, walks and hikes to say
    where the distance came from (distance_check.py). The activity is still
    returned when the file cannot be fetched or read.
    """
    try:
        from garminconnect import Garmin
        from garmin_mcp.activity_analysis import _extract_fit_bytes

        raw = client.download_activity(activity_id, dl_fmt=Garmin.ActivityDownloadFormat.ORIGINAL)
        if not isinstance(raw, (bytes, bytearray)) or not raw:
            return None
        return distance_check.check(_extract_fit_bytes(bytes(raw)), recorded_meters, _sensor_names(client))
    except Exception as error:
        print(f"distance check skipped for activity {activity_id}: {type(error).__name__}: {error}",
              file=sys.stderr)
        return None


def _laps_are_swim(laps) -> bool:
    """True when splits laps are swim laps, which name no sport of their own."""
    return any(
        isinstance(lap, dict)
        and (lap.get('lengthDTOs') or lap.get('averageSwimCadence') is not None)
        for lap in laps
    )


# The garmin_client will be set by the main file
garmin_client = None


# Garmin's fastest-split distances, in meters, by the name a runner uses.
_SPLIT_NAMES = {1000: "1K", 1609: "mile", 5000: "5K", 10000: "10K",
                21097: "half marathon", 42195: "marathon"}


def _curate_fastest_splits(data: Any) -> List[Dict[str, Any]]:
    """Garmin's best efforts, grouped by distance and ranked by time."""
    by_distance: Dict[Any, List[Dict[str, Any]]] = {}
    for effort in data if isinstance(data, list) else []:
        if not isinstance(effort, dict):
            continue
        meters, seconds = effort.get("distance"), effort.get("time")
        if not isinstance(meters, (int, float)) or not isinstance(seconds, (int, float)) or seconds <= 0:
            continue
        by_distance.setdefault(meters, []).append({
            "duration_seconds": round(seconds, 1),
            "duration": format_duration(seconds),
            "avg_speed_mps": round(meters / seconds, 3),
            "date": effort.get("activityDate"),
            "activity_id": effort.get("activityId"),
        })
    bests = []
    for meters in sorted(by_distance):
        efforts = sorted(by_distance[meters], key=lambda e: e["duration_seconds"])
        for rank, effort in enumerate(efforts, 1):
            effort["rank"] = rank
        bests.append({"distance": _SPLIT_NAMES.get(int(meters), f"{meters:g} m"),
                      "distance_meters": meters, "efforts": efforts})
    return bests


def configure(client):
    """Configure the module with the Garmin client instance"""
    global garmin_client
    garmin_client = client


def _first_present(*values: Any) -> Any:
    """The first value that is not None; a 0 counts."""
    return next((value for value in values if value is not None), None)


def _activity_preview(client: Any, activity_id: int) -> Dict[str, Any]:
    """Build a compact preview of an activity before deleting it."""
    preview: Dict[str, Any] = {"activity_id": activity_id}

    activity = None
    try:
        activity = client.get_activity(activity_id)
    except Exception:
        activity = None

    if isinstance(activity, dict) and activity:
        summary = activity.get("summaryDTO")
        summary = summary if isinstance(summary, dict) else {}
        type_dto = activity.get("activityTypeDTO")
        type_dto = type_dto if isinstance(type_dto, dict) else {}
        preview.update(
            {
                "name": activity.get("activityName"),
                "type": type_dto.get("typeKey"),
                # A 0 (a yoga session's distance) is a value, not a missing one.
                "distance_meters": _first_present(summary.get("distance"), activity.get("distance")),
                "duration_seconds": _first_present(summary.get("duration"), activity.get("duration")),
            }
        )
        put_times(
            preview, "start_time",
            summary.get("startTimeGMT") or activity.get("startTimeGMT"),
            summary.get("startTimeLocal") or activity.get("startTimeLocal"),
        )
        return {key: value for key, value in preview.items() if value is not None}

    get_activities = getattr(client, "get_activities", None)
    if not callable(get_activities):
        return preview
    try:
        items = get_activities(0, 50)
    except Exception:
        items = None
    if not isinstance(items, list):
        return preview
    for item in items:
        if not isinstance(item, dict):
            continue
        if str(item.get("activityId")) != str(activity_id):
            continue
        type_info = item.get("activityType")
        type_info = type_info if isinstance(type_info, dict) else {}
        preview.update(
            {
                "name": item.get("activityName"),
                "type": type_info.get("typeKey"),
                "distance_meters": item.get("distance"),
                "duration_seconds": item.get("duration"),
            }
        )
        put_times(preview, "start_time", item.get("startTimeGMT"), item.get("startTimeLocal"))
        break
    return {key: value for key, value in preview.items() if value is not None}


def _label_set_weights(payload: Any, unit_system: Optional[str]) -> Any:
    """Kilograms (and pounds on a US account) beside each set's weight.

    FORK: Garmin's exercise-set `weight` is bare grams, with -1 or null for
    an unweighted set -- the same convention the write path sends.
    """
    sets = payload.get("exerciseSets") if isinstance(payload, dict) else None
    for exercise_set in sets if isinstance(sets, list) else []:
        if not isinstance(exercise_set, dict):
            continue
        grams = exercise_set.get("weight")
        if isinstance(grams, (int, float)) and not isinstance(grams, bool) and grams > 0:
            exercise_set["weightKg"] = round(grams / 1000, 2)
            if unit_system == "statute_us":
                exercise_set["weightLb"] = round(grams / 1000 / 0.45359237, 1)
    return payload


def _put_activity_update(activity_id: int, payload: Dict[str, Any]) -> Any:
    """Send a partial activity update via PUT to the activity-service endpoint.

    Garmin's activity endpoint accepts a partial ActivityDTO keyed by
    activityId, so callers only include the top-level fields they want to
    change. This mirrors how the library's set_activity_name works.
    """
    url = f"{garmin_client.garmin_connect_activity}/{activity_id}"
    body = {"activityId": activity_id, **payload}
    return garmin_client.client.put("connectapi", url, json=body, api=True)


def _update_activity_summary(activity_id: int, fields: Dict[str, Any]) -> Any:
    """Update fields nested in an activity's summaryDTO.

    Garmin merges a partial summaryDTO into the stored summary, so we send only
    the fields being changed and the other recorded metrics are preserved.

    We deliberately avoid a read-modify-write. The full summaryDTO returned by
    get_activity contains a complete GPS coordinate pair (startLatitude and
    startLongitude); PUTting both halves of a coordinate together is rejected by
    the endpoint with a 400. Each field is individually writable, so it is the
    coordinate pair specifically that trips validation, and a minimal update
    sidesteps it.
    """
    return _put_activity_update(activity_id, {"summaryDTO": fields})


def _build_exercise_sets(sets: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Convert friendly set dicts into Garmin's exerciseSets wire format.

    Mirrors what the Garmin Connect web editor sends: weight in grams with -1
    meaning unweighted, the exercise name nulled when it equals the category,
    and rest as a separate REST set following the active set it belongs to.
    """
    out: List[Dict[str, Any]] = []
    for i, s in enumerate(sets, start=1):
        category = str(s.get("category") or "").strip().upper()
        if not category:
            raise ValueError(f"set {i}: category is required")
        name = str(s.get("exercise_name") or "").strip().upper() or None

        if s.get("weight_kg") is not None and s.get("weight_lb") is not None:
            raise ValueError(f"set {i}: give weight_kg or weight_lb, not both")
        if s.get("weight_kg") is not None:
            kg = float(s["weight_kg"])
        elif s.get("weight_lb") is not None:
            kg = float(s["weight_lb"]) * 0.45359237
        else:
            kg = None
        if kg is not None and kg < 0:
            raise ValueError(f"set {i}: weight cannot be negative")

        reps = s.get("reps")
        if reps is not None and (int(reps) != reps or reps < 0):
            raise ValueError(f"set {i}: reps must be a non-negative whole number")

        out.append({
            "setType": "ACTIVE",
            "exercises": [{
                "category": category,
                "name": None if name == category else name,
                "probability": 100,
            }],
            "repetitionCount": None if reps is None else int(reps),
            "weight": -1 if kg is None else round(kg * 1000),
            "duration": s.get("duration_seconds"),
        })
        if s.get("rest_seconds"):
            out.append({
                "setType": "REST",
                "exercises": [],
                "repetitionCount": None,
                "weight": -1,
                "duration": s["rest_seconds"],
            })
    return out


def register_tools(app):
    """Register all activity management tools with the MCP server app"""

    @app.tool()
    async def get_activities_by_date(
        ctx: Context,
        start_date: str,
        end_date: str,
        activity_type: str = "",
        page: int = 0,
        page_size: int = 100,
    ) -> str:
        """Get activities between specified dates with pagination support.

        For accounts with large activity histories, broad date ranges can return
        thousands of activities in a single response. Use page and page_size to
        retrieve activities in manageable chunks and avoid "result too large" errors.
        Activities are ordered newest-first.

        Pagination: when has_more is true the response includes next_page — pass
        that value as page on the next call to retrieve the following page. Repeat
        until has_more is false.

        Note: total_count for a date range is not available from the Garmin API
        without fetching all results. Use has_more / next_page to walk pages.

        Each activity includes an event_type field with values such as:
          - "race"          — explicitly tagged as a race by the user
          - "training"      — explicitly tagged as a training activity
          - "uncategorized" — no event type set; common for Peloton imports and
                              untagged outdoor runs. Distinct from "training":
                              filter for races with event_type == "race" rather
                              than excluding "training", since many non-race
                              activities appear as "uncategorized" not "training"
          - field absent    — API returned no eventType for this activity; not
                              observed in practice in any activity back to 2012
                              (oldest activities sampled on this account)

        Distances, speeds and elevations are Garmin's metric values
        (distance_meters, avg_speed_mps, elevation_gain_meters). Each also gets
        a companion in the account's units: distance_miles, avg_pace_per_mile,
        avg_speed_mph and elevation_gain_feet for a US account; distance_km and
        avg_pace_per_km for a metric one. Quote the companion; do not convert.

        Start times: start_time_gmt, and start_time_local with the activity's own
        UTC offset.

        Each activity also has its training effect (aerobic, anaerobic,
        label, load), time in each heart rate zone (hr_zone_1..5_seconds), the
        fastest km, mile and 5K inside it (fastest_km/mile/5k_seconds),
        body_battery_impact, vo2_max, intensity minutes and location_name.

        Args:
            start_date: Start date in YYYY-MM-DD format
            end_date: End date in YYYY-MM-DD format
            activity_type: Optional activity type filter (e.g., cycling, running, swimming)
            page: Zero-based page number (default 0)
            page_size: Number of activities per page, max 200 (default 100)
        """
        try:
            # Clamp page_size to [1, 200]
            page_size = min(max(1, page_size), 200)
            if page < 0:
                return "Error retrieving activities: page must be non-negative"
            start = page * page_size

            # Call the Garmin API directly with explicit pagination params.
            # The library's get_activities_by_date auto-fetches ALL matching
            # activities in a loop (hardcoded limit=20 per request), which causes
            # "Tool result is too large" errors on accounts with large histories.
            # Calling connectapi directly lets us fetch exactly one page at a time.
            params: Dict[str, Any] = {
                "startDate": start_date,
                "endDate": end_date,
                "start": str(start),
                "limit": str(page_size),
            }
            if activity_type:
                params["activityType"] = activity_type

            activities = garmin_client.connectapi(
                garmin_client.garmin_connect_activities,
                params=params,
            )

            if not activities:
                return json.dumps({
                    "count": 0,
                    "page": page,
                    "page_size": page_size,
                    "has_more": False,
                    "date_range": {"start": start_date, "end": end_date},
                    "activities": [],
                }, indent=2)

            has_more = len(activities) == page_size
            curated: Dict[str, Any] = {
                "count": len(activities),
                "page": page,
                "page_size": page_size,
                "has_more": has_more,
                "date_range": {"start": start_date, "end": end_date},
                "activities": [],
            }
            if has_more:
                curated["next_page"] = page + 1

            for a in activities:
                activity = {
                    "id": a.get('activityId'),
                    "name": a.get('activityName'),
                    "type": (a.get('activityType') or {}).get('typeKey'),
                    "event_type": (a.get('eventType') or {}).get('typeKey'),
                    "distance_meters": a.get('distance'),
                    "duration_seconds": a.get('duration'),
                    "avg_speed_mps": a.get('averageSpeed'),
                    "calories": a.get('calories'),
                    "avg_hr_bpm": a.get('averageHR'),
                    "max_hr_bpm": a.get('maxHR'),
                    "steps": a.get('steps'),
                    "elevation_gain_meters": a.get('elevationGain'),
                    "elevation_loss_meters": a.get('elevationLoss'),
                }
                activity.update(_list_activity_details(a))
                # FORK: upstream's "start_time" is local time with no zone --
                # the same key its get_activity_fit_data uses for UTC. Garmin's
                # GMT/local pair gives the activity's own offset.
                put_times(activity, "start_time", a.get('startTimeGMT'), a.get('startTimeLocal'))
                # Remove None values
                activity = {k: v for k, v in activity.items() if v is not None}
                curated["activities"].append(activity)

            return json.dumps(
                add_account_units(curated, account_unit_system(garmin_client)), indent=2
            )
        except Exception as e:
            return f"Error retrieving activities by date: {str(e)}"

    @app.tool()
    async def get_activities_fordate(ctx: Context, date: str) -> str:
        """Get activities for a specific date

        Distances, speeds and elevations are Garmin's metric values
        (distance_meters, avg_speed_mps, elevation_gain_meters). Each also gets
        a companion in the account's units: distance_miles, avg_pace_per_mile,
        avg_speed_mph and elevation_gain_feet for a US account; distance_km and
        avg_pace_per_km for a metric one. Quote the companion; do not convert.

        Start times: start_time_local (and start_time_gmt when Garmin sends it).

        Args:
            date: Date in YYYY-MM-DD format
        """
        try:
            data = get_client(ctx).get_activities_fordate(date)
            if not data:
                return f"No activities found for {date}"

            # Extract just the activities, not the embedded HR data
            activities_data = data.get('ActivitiesForDay') or {}
            payload = activities_data.get('payload') or []

            if not payload:
                return f"No activities found for {date}"

            curated = {
                "date": date,
                "count": len(payload),
                "activities": []
            }

            for a in payload:
                activity = {
                    "id": a.get('activityId'),
                    "name": a.get('activityName'),
                    "type": (a.get('activityType') or {}).get('typeKey'),
                    "event_type": (a.get('eventType') or {}).get('typeKey'),
                    "distance_meters": a.get('distance'),
                    "duration_seconds": a.get('duration'),
                    "avg_speed_mps": a.get('averageSpeed'),
                    "calories": a.get('calories'),
                    "avg_hr_bpm": a.get('averageHR'),
                    "steps": a.get('steps'),
                    "lap_count": a.get('lapCount'),
                    "moderate_intensity_minutes": a.get('moderateIntensityMinutes'),
                    "vigorous_intensity_minutes": a.get('vigorousIntensityMinutes'),
                }
                activity.update(_list_activity_details(a))
                # FORK: upstream's "start_time" is local time with no zone --
                # the same key its get_activity_fit_data uses for UTC. Garmin's
                # GMT/local pair gives the activity's own offset.
                put_times(activity, "start_time", a.get('startTimeGMT'), a.get('startTimeLocal'))
                # Remove None values
                activity = {k: v for k, v in activity.items() if v is not None}
                curated["activities"].append(activity)

            return json.dumps(
                add_account_units(curated, account_unit_system(get_client(ctx))), indent=2
            )
        except Exception as e:
            return f"Error retrieving activities for date: {str(e)}"

    @app.tool()
    async def get_activity(ctx: Context, activity_id: Union[int, str]) -> str:
        """Get detailed information for a single activity.

        Returns a comprehensive summary including timing, distance, heart rate,
        elevation, training effect, and an event_type field. Common event_type
        values: "race", "training", "uncategorized" (no event type set by the
        user). The field is omitted when Garmin returns no eventTypeDTO.

        Distances, speeds and elevations are Garmin's metric values
        (distance_meters, avg_speed_mps, elevation_gain_meters). Each also gets
        a companion in the account's units: distance_miles, avg_pace_per_mile,
        avg_speed_mph and elevation_gain_feet for a US account; distance_km and
        avg_pace_per_km for a metric one. Quote the companion; do not convert.

        Times are explicit: *_gmt is GMT (ends in Z) and *_local is local time
        with its UTC offset (e.g. 2026-10-27T14:37:26-04:00). time_zone is the
        zone the activity was recorded in.

        Also: stamina (stamina_start/end/min_available_percent), respiration
        (avg/min/max_respiration_brpm), sweat_loss_ml (and sweat_loss_fl_oz for
        a US account), impact_load, Garmin's training effect messages,
        temperature at the watch, running dynamics (vertical ratio, ground
        contact balance, step speed loss as step_speed_loss_percent and
        step_speed_loss_mps), location_name and personal_record.

        For a run, walk or hike, distance_check says where the distance came
        from and whether it matches the GPS track: distance_source ("gps",
        "watch_accelerometer" or "paired_sensor", with distance_source_sensor
        such as "HRM 600"), distance_source_changes when it switched during
        the activity, gps_track_distance_meters (the track's own length) and
        recorded_vs_gps_track_percent. agrees_with_gps_track is false past 5%,
        with a warning: then the activity's distance, pace and speed follow
        that sensor, and gps_track_distance_meters is the better measure of ground
        covered. A strap or foot pod set to supply pace and distance Always
        overrides GPS outdoors. The check reads the activity's FIT file (about
        a second for an hour's run); it is omitted when that file is
        unavailable.

        Args:
            activity_id: ID of the activity to retrieve
        """
        try:
            activity_id = int(activity_id)
            activity = get_client(ctx).get_activity(activity_id)
            if not activity:
                return f"No activity found with ID {activity_id}"

            # Extract summary data
            summary = activity.get('summaryDTO') or {}
            activity_type = activity.get('activityTypeDTO') or {}
            metadata = activity.get('metadataDTO') or {}

            curated = {
                "id": activity.get('activityId'),
                "name": activity.get('activityName'),
                "description": activity.get('description'),
                "type": activity_type.get('typeKey'),
                "event_type": (activity.get('eventTypeDTO') or {}).get('typeKey'),
                "parent_type": activity_type.get('parentTypeId'),

                # Timing
                "duration_seconds": summary.get('duration'),
                "moving_duration_seconds": summary.get('movingDuration'),
                "elapsed_duration_seconds": summary.get('elapsedDuration'),

                # Distance and speed
                "distance_meters": summary.get('distance'),
                "avg_speed_mps": summary.get('averageSpeed'),
                "avg_moving_speed_mps": summary.get('averageMovingSpeed'),
                "max_speed_mps": summary.get('maxSpeed'),

                # Heart rate
                "avg_hr_bpm": summary.get('averageHR'),
                "max_hr_bpm": summary.get('maxHR'),
                "min_hr_bpm": summary.get('minHR'),

                # Calories
                "calories": summary.get('calories'),
                "bmr_calories": summary.get('bmrCalories'),

                # Running metrics
                "avg_cadence": summary.get('averageRunCadence'),
                "max_cadence": summary.get('maxRunCadence'),
                "avg_stride_length_cm": summary.get('strideLength'),
                "avg_ground_contact_time_ms": summary.get('groundContactTime'),
                "avg_vertical_oscillation_cm": summary.get('verticalOscillation'),
                "steps": summary.get('steps'),

                # Power
                "avg_power_watts": summary.get('averagePower'),
                "max_power_watts": summary.get('maxPower'),
                "normalized_power_watts": summary.get('normalizedPower'),

                # Training effect
                "training_effect": summary.get('trainingEffect'),
                "anaerobic_training_effect": summary.get('anaerobicTrainingEffect'),
                "training_effect_label": summary.get('trainingEffectLabel'),
                "training_load": summary.get('activityTrainingLoad'),

                # Intensity minutes
                "moderate_intensity_minutes": summary.get('moderateIntensityMinutes'),
                "vigorous_intensity_minutes": summary.get('vigorousIntensityMinutes'),

                # Elevation
                "elevation_gain_meters": summary.get('elevationGain'),
                "elevation_loss_meters": summary.get('elevationLoss'),
                "max_elevation_meters": summary.get('maxElevation'),
                "min_elevation_meters": summary.get('minElevation'),

                # Recovery
                "recovery_hr_bpm": summary.get('recoveryHeartRate'),
                "body_battery_impact": summary.get('differenceBodyBattery'),

                # Workout feedback
                "workout_feel": summary.get('directWorkoutFeel'),
                "workout_rpe": summary.get('directWorkoutRpe'),

                # FORK: left out of upstream's summary, though Garmin sends
                # them in summaryDTO.
                "training_effect_message": summary.get('aerobicTrainingEffectMessage'),
                "anaerobic_training_effect_message": summary.get('anaerobicTrainingEffectMessage'),
                "impact_load": summary.get('impactLoad'),
                # Stamina, as Garmin's percentages of full potential
                "stamina_start_percent": summary.get('beginPotentialStamina'),
                "stamina_end_percent": summary.get('endPotentialStamina'),
                "stamina_min_available_percent": summary.get('minAvailableStamina'),
                # Breathing
                "avg_respiration_brpm": summary.get('avgRespirationRate'),
                "min_respiration_brpm": summary.get('minRespirationRate'),
                "max_respiration_brpm": summary.get('maxRespirationRate'),
                # Estimated sweat loss
                "sweat_loss_ml": summary.get('waterEstimated'),
                # Running dynamics beyond cadence, stride and oscillation
                "avg_vertical_ratio_percent": summary.get('verticalRatio'),
                "avg_ground_contact_balance_left_percent": summary.get('groundContactBalanceLeft'),
                "step_speed_loss_percent": summary.get('stepSpeedLossPercent'),
                # The speed lost on each step's ground contact, in m/s as Garmin
                # sends it; the percent is the same loss against running speed.
                "step_speed_loss_mps": summary.get('stepSpeedLoss'),
                "avg_grade_adjusted_speed_mps": summary.get('avgGradeAdjustedSpeed'),
                "min_power_watts": summary.get('minPower'),
                # Temperature at the watch
                "avg_temperature_c": summary.get('averageTemperature'),
                "min_temperature_c": summary.get('minTemperature'),
                "max_temperature_c": summary.get('maxTemperature'),
                # Where and in which zone it was recorded
                "location_name": activity.get('locationName'),
                "time_zone": (activity.get('timeZoneUnitDTO') or {}).get('timeZone'),
                "personal_record": metadata.get('personalRecord'),

                # Metadata
                "lap_count": metadata.get('lapCount'),
                "has_splits": metadata.get('hasSplits'),
                "device_manufacturer": metadata.get('manufacturer'),
            }

            put_times(curated, "start_time", summary.get('startTimeGMT'), summary.get('startTimeLocal'))

            # Remove None values
            curated = {k: v for k, v in curated.items() if v is not None}
            if distance_check.applies(curated.get("type"), curated.get("distance_meters")):
                checked = _distance_check(get_client(ctx), activity_id, curated["distance_meters"])
                if checked:
                    curated["distance_check"] = checked
            unit_system = account_unit_system(get_client(ctx))
            # US fluid ounces, so a US account only: a UK one would read
            # imperial ounces, 4% larger.
            if unit_system == "statute_us" and isinstance(curated.get("sweat_loss_ml"), (int, float)):
                curated["sweat_loss_fl_oz"] = round(curated["sweat_loss_ml"] / _ML_PER_FL_OZ, 1)

            return json.dumps(add_account_units(curated, unit_system), indent=2)
        except Exception as e:
            return f"Error retrieving activity: {str(e)}"

    @app.tool()
    async def set_activity_name(ctx: Context, activity_id: Union[int, str], activity_name: str) -> str:
        """Set or update the name of an activity.

        Args:
            activity_id: ID of the activity to update
            activity_name: New activity name. Max 200 characters; Garmin rejects longer.
        """
        try:
            activity_id = int(activity_id)
            activity_name = activity_name.strip()
            if not activity_name:
                return "Activity name cannot be empty"

            get_client(ctx).set_activity_name(activity_id, activity_name)

            return json.dumps(
                {
                    "success": True,
                    "activity_id": activity_id,
                    "activity_name": activity_name,
                    "message": "Activity name successfully updated",
                },
                indent=2,
            )
        except Exception as e:
            return f"Error updating activity name: {str(e)}"

    @app.tool()
    async def set_activity_type(ctx: Context, activity_id: Union[int, str], type_key: str) -> str:
        """Change the activity type (sport) of an activity.

        Useful for reclassifying a mislabelled activity, e.g. flipping a run
        logged as 'trail_running' to 'running', or a 'treadmill_running' walk to
        'treadmill_walking'. Call get_activity_types to see all valid type keys.

        Args:
            activity_id: ID of the activity to update
            type_key: Target activity type key (e.g. 'running', 'trail_running',
                'treadmill_running', 'cycling', 'lap_swimming')
        """
        try:
            activity_id = int(activity_id)
            type_key = type_key.strip()
            client = get_client(ctx)

            types = client.get_activity_types() or []
            match = next((t for t in types if t.get("typeKey") == type_key), None)
            if not match:
                valid = ", ".join(
                    sorted(t.get("typeKey") for t in types if t.get("typeKey"))
                )
                return f"Unknown activity type '{type_key}'. Valid type keys: {valid}"

            client.set_activity_type(
                activity_id,
                match["typeId"],
                match["typeKey"],
                match.get("parentTypeId"),
            )

            return json.dumps(
                {
                    "success": True,
                    "activity_id": activity_id,
                    "type_key": match["typeKey"],
                    "type_id": match["typeId"],
                    "message": "Activity type successfully updated",
                },
                indent=2,
            )
        except Exception as e:
            return f"Error updating activity type: {str(e)}"

    @app.tool()
    async def set_activity_description(
        ctx: Context,
        activity_id: Union[int, str], description: str
    ) -> str:
        """Set or update the free-text description (notes) of an activity.

        This is the notes field shown on the activity page — useful for
        recording how a session felt, kit used, conditions, niggles, etc.
        Pass an empty string to clear an existing description.

        Args:
            activity_id: ID of the activity to update
            description: New description text (empty string clears it).
                Max 2000 characters; Garmin rejects longer.
                Emoji and other non-BMP characters count as two.
        """
        try:
            activity_id = int(activity_id)
            _put_activity_update(activity_id, {"description": description})

            return json.dumps(
                {
                    "success": True,
                    "activity_id": activity_id,
                    "description": description,
                    "message": "Activity description successfully updated",
                },
                indent=2,
            )
        except Exception as e:
            return f"Error updating activity description: {str(e)}"

    @app.tool()
    async def set_activity_event_type(
        ctx: Context,
        activity_id: Union[int, str], event_type: str
    ) -> str:
        """Set the event type of an activity.

        Event type categorises the activity's purpose. Valid keys:
        race, recreation, specialEvent, training, transportation, touring,
        geocaching, fitness, uncategorized.

        Args:
            activity_id: ID of the activity to update
            event_type: Target event type key (e.g. 'race', 'training')
        """
        try:
            activity_id = int(activity_id)
            event_type = event_type.strip()

            event_types = (
                garmin_client.connectapi("/activity-service/activity/eventTypes") or []
            )
            match = next(
                (e for e in event_types if e.get("typeKey") == event_type), None
            )
            if not match:
                valid = ", ".join(e.get("typeKey") for e in event_types if e.get("typeKey"))
                return f"Unknown event type '{event_type}'. Valid event types: {valid}"

            _put_activity_update(
                activity_id,
                {
                    "eventTypeDTO": {
                        "typeId": match["typeId"],
                        "typeKey": match["typeKey"],
                        "sortOrder": match.get("sortOrder"),
                    }
                },
            )

            return json.dumps(
                {
                    "success": True,
                    "activity_id": activity_id,
                    "event_type": match["typeKey"],
                    "message": "Activity event type successfully updated",
                },
                indent=2,
            )
        except Exception as e:
            return f"Error updating activity event type: {str(e)}"

    @app.tool()
    async def set_perceived_effort(
        ctx: Context,
        activity_id: Union[int, str], rpe: float
    ) -> str:
        """Set the perceived effort (RPE) for an activity.

        Mirrors Garmin Connect's 'Perceived Effort' rating on a 0-10 scale,
        where 0 clears the rating. Internally Garmin stores this multiplied by
        10 (so RPE 7 is stored as 70); this tool handles the conversion.

        Args:
            activity_id: ID of the activity to update
            rpe: Perceived effort from 0 to 10 (0 clears the rating)
        """
        try:
            activity_id = int(activity_id)
            rpe = float(rpe)
            if not 0 <= rpe <= 10:
                return "rpe must be between 0 and 10"

            _update_activity_summary(
                activity_id, {"directWorkoutRpe": int(round(rpe * 10))}
            )

            return json.dumps(
                {
                    "success": True,
                    "activity_id": activity_id,
                    "rpe": rpe,
                    "message": "Perceived effort successfully updated",
                },
                indent=2,
            )
        except Exception as e:
            return f"Error updating perceived effort: {str(e)}"

    @app.tool()
    async def set_activity_feel(ctx: Context, activity_id: Union[int, str], feel: int) -> str:
        """Set how an activity felt ('How did you feel?').

        Mirrors Garmin Connect's 5-point feel rating, stored as one of:
          0   = very tired / poor
          25  = tired
          50  = normal
          75  = good
          100 = strong
        Higher is better.

        Args:
            activity_id: ID of the activity to update
            feel: One of 0, 25, 50, 75, 100
        """
        try:
            activity_id = int(activity_id)
            feel = int(feel)
            if feel not in (0, 25, 50, 75, 100):
                return "feel must be one of 0, 25, 50, 75, 100"

            _update_activity_summary(activity_id, {"directWorkoutFeel": feel})

            return json.dumps(
                {
                    "success": True,
                    "activity_id": activity_id,
                    "feel": feel,
                    "message": "Activity feel successfully updated",
                },
                indent=2,
            )
        except Exception as e:
            return f"Error updating activity feel: {str(e)}"

    @app.tool()
    async def get_activity_splits(ctx: Context, activity_id: Union[int, str]) -> str:
        """Get splits for an activity

        Lap and nested length start_time_gmt timestamps are GMT (UTC).
        Garmin's laps carry no offset, so start_time_local uses the Garmin
        profile's time zone, named in local_time_zone; a run while travelling
        is shown in that zone, not the one it was run in (get_activity has the
        activity's own local start).

        Distances, speeds and elevations are Garmin's metric values
        (distance_meters, avg_speed_mps, elevation_gain_meters). Each also gets
        a companion in the account's units: distance_miles, avg_pace_per_mile,
        avg_speed_mph and elevation_gain_feet for a US account; distance_km and
        avg_pace_per_km for a metric one. Quote the companion; do not convert.

        Each lap also has its running dynamics (ground contact time and
        balance, stride length, vertical oscillation and ratio, step speed
        loss), power (max, min, normalized), respiration and temperature.

        Args:
            activity_id: ID of the activity to retrieve splits for
        """
        try:
            activity_id = int(activity_id)
            splits = get_client(ctx).get_activity_splits(activity_id)
            if not splits:
                return f"No splits found for activity with ID {activity_id}"

            # Curate the splits data
            laps = splits.get('lapDTOs') or []

            curated = {
                "activity_id": splits.get('activityId'),
                "lap_count": len(laps),
                "laps": []
            }
            zone = profile_time_zone(get_client(ctx))
            if zone:
                curated["local_time_zone"] = zone

            for lap in laps:
                lap_data = {
                    "lap_number": lap.get('lapIndex'),
                    "distance_meters": lap.get('distance'),
                    "duration_seconds": lap.get('duration'),
                    "moving_duration_seconds": lap.get('movingDuration'),
                    "elapsed_duration_seconds": lap.get('elapsedDuration'),
                    "avg_speed_mps": lap.get('averageSpeed'),
                    "avg_moving_speed_mps": lap.get('averageMovingSpeed'),
                    "max_speed_mps": lap.get('maxSpeed'),
                    "avg_hr_bpm": lap.get('averageHR'),
                    "max_hr_bpm": lap.get('maxHR'),
                    "calories": lap.get('calories'),
                    "bmr_calories": lap.get('bmrCalories'),
                    "avg_cadence": lap.get('averageRunCadence'),
                    "avg_power_watts": lap.get('averagePower'),
                    "avg_swim_cadence": lap.get('averageSwimCadence'),
                    "active_length_count": lap.get('numberOfActiveLengths'),
                    "total_strokes": lap.get('totalNumberOfStrokes'),
                    "avg_strokes": lap.get('averageStrokes'),
                    "avg_swolf": lap.get('averageSWOLF'),
                    "avg_stroke_distance": lap.get('averageStrokeDistance'),
                    "intensity_type": lap.get('intensityType'),
                    "elevation_gain_meters": lap.get('elevationGain'),
                    "elevation_loss_meters": lap.get('elevationLoss'),
                    "workout_step_index": lap.get('wktStepIndex'),
                    # FORK: lap-level fields Garmin sends that upstream's laps
                    # leave out.
                    "max_cadence": lap.get('maxRunCadence'),
                    "max_power_watts": lap.get('maxPower'),
                    "min_power_watts": lap.get('minPower'),
                    "normalized_power_watts": lap.get('normalizedPower'),
                    "avg_ground_contact_time_ms": lap.get('groundContactTime'),
                    "avg_ground_contact_balance_left_percent": lap.get('groundContactBalanceLeft'),
                    "avg_stride_length_cm": lap.get('strideLength'),
                    "avg_vertical_oscillation_cm": lap.get('verticalOscillation'),
                    "avg_vertical_ratio_percent": lap.get('verticalRatio'),
                    "step_speed_loss_percent": lap.get('stepSpeedLossPercent'),
                    "step_speed_loss_mps": lap.get('stepSpeedLoss'),
                    "avg_respiration_brpm": lap.get('avgRespirationRate'),
                    "max_respiration_brpm": lap.get('maxRespirationRate'),
                    "avg_temperature_c": lap.get('averageTemperature'),
                    "min_temperature_c": lap.get('minTemperature'),
                    "max_temperature_c": lap.get('maxTemperature'),
                    "max_elevation_meters": lap.get('maxElevation'),
                    "min_elevation_meters": lap.get('minElevation'),
                }
                put_times(lap_data, "start_time", lap.get('startTimeGMT'), zone=zone)
                if lap.get('distance') is not None and sanitize_lap_distance(lap.get('distance')) is None:
                    lap_data["distance_meters"] = None
                    lap_data["distance_invalid"] = True

                length_dtos = lap.get('lengthDTOs') or []
                if length_dtos:
                    lap_data["lengths"] = []
                    for length in length_dtos:
                        length_data = {
                            "length_number": length.get('lengthIndex'),
                            "distance_meters": length.get('distance'),
                            "duration_seconds": length.get('duration'),
                            "avg_speed_mps": length.get('averageSpeed'),
                            "max_speed_mps": length.get('maxSpeed'),
                            "calories": length.get('calories'),
                            "avg_hr_bpm": length.get('averageHR'),
                            "max_hr_bpm": length.get('maxHR'),
                            "total_strokes": length.get('totalNumberOfStrokes'),
                            "avg_swolf": length.get('averageSWOLF'),
                            "stroke": length.get('swimStroke'),
                        }
                        put_times(length_data, "start_time", length.get('startTimeGMT'), zone=zone)
                        length_data = {
                            k: v for k, v in length_data.items() if v is not None
                        }
                        lap_data["lengths"].append(length_data)

                # Remove None values
                lap_data = {k: v for k, v in lap_data.items() if v is not None}
                curated["laps"].append(lap_data)

            return json.dumps(
                add_account_units(
                    curated,
                    account_unit_system(get_client(ctx)),
                    swim=_laps_are_swim(laps),
                ),
                indent=2,
            )
        except Exception as e:
            return f"Error retrieving activity splits: {str(e)}"

    @app.tool()
    async def get_activity_typed_splits(ctx: Context, activity_id: Union[int, str]) -> str:
        """Get typed splits for an activity

        Garmin's metric fields (distance in meters, speeds in m/s, elevation in
        meters) also get companions in the account's units: distanceMiles,
        averagePacePerMile, averageSpeedMph and elevationGainFeet for a US
        account; distanceKm and averagePacePerKm for a metric one. Quote the
        companion; do not convert.

        The watch's temperature (averageTemperature etc.) is degrees Celsius;
        a US account also gets averageTemperatureFahrenheit. strideLength and
        verticalOscillation are centimeters (avgStepLength is meters); statute
        accounts also get *Inches.

        Garmin sends startTimeGMT with startTimeLocal but endTimeGMT alone; each
        split also gets endTimeLocal, with its UTC offset, at the split's own offset.
        Garmin's time text is given its zone in place: *GMT values end in Z and
        startTimeLocal carries its offset.

        Args:
            activity_id: ID of the activity to retrieve typed splits for
        """
        try:
            activity_id = int(activity_id)
            typed_splits = get_client(ctx).get_activity_typed_splits(activity_id)
            if not typed_splits:
                return f"No typed splits found for activity with ID {activity_id}"

            return json.dumps(
                add_account_units(
                    _label_split_times(typed_splits, "splits"),
                    account_unit_system(get_client(ctx)),
                    swim=isinstance(typed_splits, dict)
                    and _laps_are_swim(typed_splits.get('splits') or []),
                ),
                indent=2,
            )
        except Exception as e:
            return f"Error retrieving activity typed splits: {str(e)}"

    @app.tool()
    async def get_activity_split_summaries(ctx: Context, activity_id: Union[int, str]) -> str:
        """Get split summaries for an activity

        Garmin's metric fields (distance in meters, speeds in m/s, elevation in
        meters) also get companions in the account's units: distanceMiles,
        averagePacePerMile, averageSpeedMph and elevationGainFeet for a US
        account; distanceKm and averagePacePerKm for a metric one. Quote the
        companion; do not convert.

        Temperatures are degrees Celsius (US account: *Fahrenheit beside them);
        strideLength and verticalOscillation are centimeters (statute: *Inches).

        Garmin sends startTimeGMT with startTimeLocal but endTimeGMT alone; each
        split also gets endTimeLocal, with its UTC offset, at the split's own offset.
        Garmin's time text is given its zone in place: *GMT values end in Z and
        startTimeLocal carries its offset.

        Args:
            activity_id: ID of the activity to retrieve split summaries for
        """
        try:
            activity_id = int(activity_id)
            split_summaries = get_client(ctx).get_activity_split_summaries(activity_id)
            if not split_summaries:
                return f"No split summaries found for activity with ID {activity_id}"

            return json.dumps(
                add_account_units(
                    _label_split_times(split_summaries, "splitSummaries"),
                    account_unit_system(get_client(ctx)),
                    swim=isinstance(split_summaries, dict)
                    and _laps_are_swim(split_summaries.get('splitSummaries') or []),
                ),
                indent=2,
            )
        except Exception as e:
            return f"Error retrieving activity split summaries: {str(e)}"

    @app.tool()
    async def get_activity_weather(ctx: Context, activity_id: Union[int, str]) -> str:
        """Get weather data for an activity.

        Garmin's weather endpoint returns temperatures in Fahrenheit (from the
        weather-station source) with no unit indicator, regardless of account
        settings. This tool converts them to the account's display unit: metric
        accounts get Celsius, statute_us accounts keep Fahrenheit. The
        temperature_unit field ("F" or "C") states which unit was returned.

        Wind speed, unlike temperature, is already returned in the account's
        display unit (km/h for metric, mph for statute_us), so it is passed
        through unconverted and labeled via the wind_speed_unit field.

        issue_time_gmt is when the report was issued; issue_time_local uses the
        Garmin profile's time zone (named in local_time_zone).

        Args:
            activity_id: ID of the activity to retrieve weather data for
        """
        try:
            activity_id = int(activity_id)
            weather = get_client(ctx).get_activity_weather(activity_id)
            if not weather:
                return f"No weather data found for activity with ID {activity_id}"

            # Garmin's activity-weather endpoint returns temperatures in
            # FAHRENHEIT (from the METAR/station source), regardless of the
            # account's measurement system — the payload carries no unit field.
            # (Confirmed: a metric account still gets °F here, e.g. temp 57.)
            # So convert the raw Fahrenheit values to the account's display unit.
            def _f_to_c(value):
                return round((value - 32) * 5 / 9, 1) if value is not None else None

            try:
                unit_system = get_client(ctx).get_unit_system()
            except Exception:
                unit_system = None

            raw_temp = weather.get('temp')
            raw_apparent = weather.get('apparentTemp')
            raw_dew = weather.get('dewPoint')

            if unit_system is not None and unit_system != "statute_us":
                # Metric (or non-US-statute) account → present in Celsius.
                temp_unit = "C"
                out_temp, out_apparent, out_dew = (
                    _f_to_c(raw_temp), _f_to_c(raw_apparent), _f_to_c(raw_dew)
                )
            else:
                # statute_us account (or unknown) → leave the raw Fahrenheit.
                temp_unit = "F" if unit_system == "statute_us" else None
                out_temp, out_apparent, out_dew = raw_temp, raw_apparent, raw_dew

            # Wind, unlike temperature, IS already returned in the account's
            # display unit (verified against a local weather station: metric
            # accounts get km/h, not mph). So don't convert it — just label it.
            wind_unit = "mph" if unit_system == "statute_us" else (
                "km/h" if unit_system is not None else None
            )

            weather_type_dto = weather.get('weatherTypeDTO') or {}
            station_dto = weather.get('weatherStationDTO') or {}

            curated = {
                "activity_id": activity_id,
                "temperature": out_temp,
                "temperature_unit": temp_unit,
                "apparent_temperature": out_apparent,
                "dew_point": out_dew,
                "humidity_percent": weather.get('relativeHumidity'),
                "wind_speed": weather.get('windSpeed'),
                "wind_speed_unit": wind_unit,
                "wind_direction_degrees": weather.get('windDirection'),
                "wind_direction_compass": weather.get('windDirectionCompassPoint'),
                "wind_gust": weather.get('windGust'),
                "weather_type": weather_type_dto.get('weatherTypeName'),
                "weather_description": weather_type_dto.get('desc') or weather_type_dto.get('weatherTypeDesc'),
                "location": weather.get('issueLocation'),
                "station_id": station_dto.get('id'),
                "station_name": station_dto.get('name'),
            }
            # FORK: issue_time_gmt/_local, not upstream's bare "issue_time".
            # Garmin's issueDate carries +00:00; the report has no local
            # offset, so local uses the profile's zone.
            zone = profile_time_zone(get_client(ctx))
            if put_times(curated, "issue_time", weather.get('issueDate'), zone=zone):
                curated["local_time_zone"] = zone

            # Remove None values
            curated = {k: v for k, v in curated.items() if v is not None}

            return json.dumps(curated, indent=2)
        except Exception as e:
            return f"Error retrieving activity weather data: {str(e)}"

    @app.tool()
    async def get_activity_hr_in_timezones(ctx: Context, activity_id: Union[int, str]) -> str:
        """Get heart rate data in different time zones for an activity

        Args:
            activity_id: ID of the activity to retrieve heart rate time zone data for
        """
        try:
            activity_id = int(activity_id)
            hr_zones = get_client(ctx).get_activity_hr_in_timezones(activity_id)
            if not hr_zones:
                return f"No heart rate time zone data found for activity with ID {activity_id}"

            return json.dumps(hr_zones, indent=2)
        except Exception as e:
            return f"Error retrieving activity heart rate time zone data: {str(e)}"

    @app.tool()
    async def get_activity_power_in_timezones(ctx: Context, activity_id: Union[int, str]) -> str:
        """Get power distribution across training zones for an activity.

        Returns time spent in each power zone with watt thresholds and duration.
        Requires a power meter. Zones are based on the athlete's FTP configured in Garmin Connect.

        Args:
            activity_id: ID of the activity to retrieve power zone data for
        """
        try:
            activity_id = int(activity_id)
            power_zones = get_client(ctx).get_activity_power_in_timezones(activity_id)
            if not power_zones:
                return f"No power zone data found for activity {activity_id}. Ensure the activity was recorded with a power meter."

            return json.dumps(power_zones, indent=2)
        except Exception as e:
            return f"Error retrieving activity power zone data: {str(e)}"

    @app.tool()
    async def get_activity_gear(ctx: Context, activity_id: Union[int, str]) -> str:
        """Get gear data used for an activity

        maximumMeters gets maximumMiles (statute) or maximumKm (metric).

        Args:
            activity_id: ID of the activity to retrieve gear data for
        """
        try:
            activity_id = int(activity_id)
            gear = get_client(ctx).get_activity_gear(activity_id)
            if not gear:
                return f"No gear data found for activity with ID {activity_id}"

            return json.dumps(
                add_account_units(gear, account_unit_system(get_client(ctx))), indent=2
            )
        except Exception as e:
            return f"Error retrieving activity gear data: {str(e)}"

    @app.tool()
    async def get_activity_exercise_sets(ctx: Context, activity_id: Union[int, str]) -> str:
        """Get exercise sets for strength training activities

        Garmin's set `weight` is grams (-1 or null when unweighted); each
        weighted set also gets weightKg, and weightLb on a US account.

        Args:
            activity_id: ID of the activity to retrieve exercise sets for
        """
        try:
            activity_id = int(activity_id)
            exercise_sets = get_client(ctx).get_activity_exercise_sets(activity_id)
            if not exercise_sets:
                return f"No exercise sets found for activity with ID {activity_id}"

            return json.dumps(
                _label_set_weights(exercise_sets, account_unit_system(get_client(ctx))), indent=2
            )
        except Exception as e:
            return f"Error retrieving activity exercise sets: {str(e)}"

    @app.tool()
    async def set_activity_exercise_sets(
        activity_id: Union[int, str],
        sets: List[Dict[str, Any]],
        keep_timing: bool = False,
    ) -> str:
        """Replace the exercise sets on a strength (or other rep-counting) activity.

        Writes Garmin's structured per-set data, the same grid the Garmin Connect
        "Edit sets" screen saves, so the sets feed Garmin's exercise history,
        volume and muscle-map charts. This OVERWRITES every existing set,
        including watch-detected sets and their recorded timing; to keep some,
        read them with get_activity_exercise_sets and include them in the list.

        When the watch already recorded the right sets but misidentified the
        exercises, pass keep_timing=True: the existing sets keep their start
        times, durations and rest periods, and only the exercise, reps and
        weight are replaced, in order. The number of sets must match the
        activity's recorded active sets, and duration_seconds/rest_seconds are
        ignored.

        Exercises must use Garmin's own keys. category is an exercise category
        (e.g. DEADLIFT, BENCH_PRESS, PULL_UP, SQUAT) and exercise_name an
        exercise within it (e.g. BARBELL_DEADLIFT, ROMANIAN_DEADLIFT). Garmin
        rejects anything else with "Invalid Category" or "Invalid Sub-Category",
        and rejects the whole request, so a typo leaves the activity unchanged.
        Valid keys, grouped by category, are in
        https://connect.garmin.com/web-data/exercises/Exercises.json

        Args:
            activity_id: ID of the activity to update
            sets: Active sets in the order performed. Each is a dict with:
                category (required): Garmin exercise category key
                exercise_name: Garmin exercise key within the category; omit to
                    record just the category
                reps: Repetition count; omit for timed exercises
                weight_kg or weight_lb: Load lifted; omit for bodyweight
                duration_seconds: Time under work for the set
                rest_seconds: Rest after this set, recorded as a REST set
            keep_timing: Keep the recorded set timing and rest periods,
                replacing only exercise, reps and weight (default False)
        """
        try:
            activity_id = int(activity_id)
            if not sets:
                return "sets cannot be empty"
            exercise_sets = _build_exercise_sets(sets)

            if keep_timing:
                existing = (
                    garmin_client.get_activity_exercise_sets(activity_id) or {}
                ).get("exerciseSets") or []
                recorded = sum(s.get("setType") == "ACTIVE" for s in existing)
                if recorded != len(sets):
                    return (
                        f"keep_timing needs one set per recorded set: activity "
                        f"{activity_id} has {recorded} active sets, got {len(sets)}"
                    )
                new_active = iter(s for s in exercise_sets if s["setType"] == "ACTIVE")
                for s in existing:
                    if s.get("setType") == "ACTIVE":
                        new = next(new_active)
                        s.update(
                            exercises=new["exercises"],
                            repetitionCount=new["repetitionCount"],
                            weight=new["weight"],
                        )
                exercise_sets = existing

            url = f"{garmin_client.garmin_connect_activity}/{activity_id}/exerciseSets"
            garmin_client.client.put(
                "connectapi",
                url,
                json={"activityId": activity_id, "exerciseSets": exercise_sets},
                api=True,
            )

            return json.dumps(
                {
                    "success": True,
                    "activity_id": activity_id,
                    "sets_written": len(sets),
                    "message": "Activity exercise sets successfully replaced",
                },
                indent=2,
            )
        except Exception as e:
            return f"Error updating activity exercise sets: {str(e)}"

    @app.tool()
    async def count_activities(ctx: Context) -> str:
        """Get total count of activities in the user's Garmin account

        Returns the total number of activities recorded.
        """
        try:
            count = get_client(ctx).count_activities()
            if count is None:
                return "Unable to retrieve activity count"

            return json.dumps({
                "total_activities": count,
                "note": "Use get_activities() with pagination to retrieve activity details"
            }, indent=2)
        except Exception as e:
            return f"Error counting activities: {str(e)}"

    @app.tool()
    async def get_activities(ctx: Context, start: int = 0, limit: int = 20) -> str:
        """Get activities with pagination support.

        Retrieves a paginated list of activities ordered newest-first. Use this
        for browsing through large activity lists when you do not need to filter
        by date range, or as a complement to get_activities_by_date.

        Each activity includes an event_type field. Common values: "race",
        "training", "uncategorized" (no event type set by the user — common for
        Peloton imports and untagged runs). Filter for races with
        event_type == "race" rather than excluding "training", as many non-race
        activities appear as "uncategorized" rather than "training".

        Distances, speeds and elevations are Garmin's metric values
        (distance_meters, avg_speed_mps, elevation_gain_meters). Each also gets
        a companion in the account's units: distance_miles, avg_pace_per_mile,
        avg_speed_mph and elevation_gain_feet for a US account; distance_km and
        avg_pace_per_km for a metric one. Quote the companion; do not convert.

        Start times: start_time_gmt, and start_time_local with the activity's own
        UTC offset.

        Each activity also has its training effect (aerobic, anaerobic,
        label, load), time in each heart rate zone (hr_zone_1..5_seconds), the
        fastest km, mile and 5K inside it (fastest_km/mile/5k_seconds),
        body_battery_impact, vo2_max, intensity minutes and location_name.

        Args:
            start: Starting index (default 0)
            limit: Maximum number of activities to return (default 20, max 100)
        """
        try:
            if start < 0:
                return "Error retrieving activities: start must be non-negative"
            # Cap limit at 100 for safety and performance
            limit = min(max(1, limit), 100)

            activities = get_client(ctx).get_activities(start, limit)
            if not activities:
                return f"No activities found at index {start}"

            # Curate the activity list
            curated = {
                "start": start,
                "limit": limit,
                "count": len(activities),
                "has_more": len(activities) == limit,
                "next_start": start + limit if len(activities) == limit else None,
                "activities": []
            }

            for a in activities:
                activity = {
                    "id": a.get('activityId'),
                    "name": a.get('activityName'),
                    "type": (a.get('activityType') or {}).get('typeKey'),
                    "event_type": (a.get('eventType') or {}).get('typeKey'),
                    "distance_meters": a.get('distance'),
                    "duration_seconds": a.get('duration'),
                    "avg_speed_mps": a.get('averageSpeed'),
                    "moving_duration_seconds": a.get('movingDuration'),
                    "calories": a.get('calories'),
                    "avg_hr_bpm": a.get('averageHR'),
                    "max_hr_bpm": a.get('maxHR'),
                    "steps": a.get('steps'),
                    "elevation_gain_meters": a.get('elevationGain'),
                    "elevation_loss_meters": a.get('elevationLoss'),
                    "owner_display_name": a.get('ownerDisplayName'),
                }
                activity.update(_list_activity_details(a))
                # FORK: upstream's "start_time" is local time with no zone --
                # the same key its get_activity_fit_data uses for UTC. Garmin's
                # GMT/local pair gives the activity's own offset.
                put_times(activity, "start_time", a.get('startTimeGMT'), a.get('startTimeLocal'))
                # Remove None values
                activity = {k: v for k, v in activity.items() if v is not None}
                curated["activities"].append(activity)

            return json.dumps(
                add_account_units(curated, account_unit_system(get_client(ctx))), indent=2
            )
        except Exception as e:
            return f"Error retrieving activities: {str(e)}"

    @app.tool()
    async def create_manual_activity(
        ctx: Context,
        type_key: str,
        date: str,
        duration_minutes: int,
        start_time: str = "09:00",
        activity_name: str = "",
        distance_km: float = 0.0,
        time_zone: Optional[str] = None,
    ) -> str:
        """Log a manual activity in Garmin Connect — useful for activities done without a watch.

        The type_key must match a Garmin activity type. Use get_activity_types to see
        the full list. Common values: yoga, strength_training, meditation, indoor_cycling,
        pilates, bouldering, fitness_equipment.

        Args:
            type_key: Activity type key (e.g. "yoga", "strength_training")
            date: Date of the activity in YYYY-MM-DD format
            duration_minutes: Duration of the activity in minutes
            start_time: Start time as HH:MM (24-hour, default 09:00)
            activity_name: Optional title; defaults to the type_key if not provided
            distance_km: Distance in kilometres (default 0.0 for non-distance activities)
            time_zone: IANA time zone for the activity; defaults to the Garmin
                profile's zone (UTC when the profile has none), so start_time is
                read as the athlete's own wall-clock time

        If a write fails with write_committed="unknown", check whether the
        activity exists before retrying to avoid creating a duplicate.
        """
        tracker = WriteTracker("create_manual_activity", "Error creating manual activity")
        try:
            type_key = type_key.strip()
            if not type_key:
                return "Error: type_key is required"
            if duration_minutes <= 0:
                return "Error: duration_minutes must be greater than 0"
            if distance_km < 0:
                return "Error: distance_km must be non-negative"

            try:
                parsed_date = datetime.date.fromisoformat(date)
                if parsed_date.isoformat() != date:
                    raise ValueError
            except ValueError:
                return "Error: date must be a valid date in YYYY-MM-DD format"
            try:
                parsed_time = datetime.datetime.strptime(start_time, "%H:%M")
                if parsed_time.strftime("%H:%M") != start_time:
                    raise ValueError
            except ValueError:
                return "Error: start_time must be in HH:MM (24-hour) format"

            name = activity_name.strip() or type_key.replace("_", " ").title()
            start_datetime = f"{date}T{start_time}:00.000"

            zone = time_zone or profile_time_zone(get_client(ctx)) or "UTC"

            tracker.sending()
            result = garmin_client.create_manual_activity(
                start_datetime=start_datetime,
                time_zone=zone,
                type_key=type_key,
                distance_km=distance_km,
                duration_min=duration_minutes,
                activity_name=name,
            )
            tracker.committed()

            return json.dumps({
                "success": True,
                "activity": result,
            }, indent=2)
        except Exception as e:
            return tracker.error(e)

    @app.tool()
    async def delete_activity(
        activity_id: Union[int, str], confirm: bool = False
    ) -> str:
        """Permanently delete an activity from Garmin Connect.

        This cannot be undone. Call once with confirm=false (the default) to
        preview the activity, then call again with confirm=true to delete it.
        confirm=true is the scripting equivalent of a force flag.

        Args:
            activity_id: ID of the activity to delete
            confirm: Must be true to actually delete. Default false returns a preview.
        """
        try:
            activity_id = int(activity_id)
        except (TypeError, ValueError):
            return f"Invalid activity ID: {activity_id}"

        try:
            preview = _activity_preview(garmin_client, activity_id)
            if not confirm:
                return json.dumps(
                    {
                        "status": "needs_confirmation",
                        "activity": preview,
                        "message": (
                            "This permanently deletes the activity from Garmin Connect "
                            "and cannot be undone. Call again with confirm=true to proceed."
                        ),
                    },
                    indent=2,
                )

            garmin_client.delete_activity(activity_id)
            print(
                "delete_activity: deleted activity "
                f"{activity_id} name={preview.get('name')!r} "
                f"at {datetime.datetime.now(datetime.timezone.utc).isoformat()}",
                file=sys.stderr,
            )
            return json.dumps(
                {
                    "status": "deleted",
                    "activity": preview,
                    "message": f"Activity {activity_id} permanently deleted.",
                },
                indent=2,
            )
        except Exception as e:
            return f"Error deleting activity: {str(e)}"

    @app.tool()
    async def get_activity_types(ctx: Context) -> str:
        """Get all available activity types

        Returns a list of all activity types supported by Garmin Connect,
        useful for filtering activities by type.
        """
        try:
            activity_types = get_client(ctx).get_activity_types()
            if not activity_types:
                return "No activity types found"

            # Curate the activity types list
            curated = {
                "count": len(activity_types),
                "activity_types": []
            }

            for at in activity_types:
                activity_type = {
                    "type_id": at.get('typeId'),
                    "type_key": at.get('typeKey'),
                    "display_name": at.get('displayName'),
                    "parent_type_id": at.get('parentTypeId'),
                    "is_hidden": at.get('isHidden'),
                }
                # Remove None values
                activity_type = {k: v for k, v in activity_type.items() if v is not None}
                curated["activity_types"].append(activity_type)

            return json.dumps(curated, indent=2)
        except Exception as e:
            return f"Error retrieving activity types: {str(e)}"

    @app.tool()
    async def get_fastest_splits(
        ctx: Context,
        start_date: str,
        end_date: str,
        activity_type: str = "running",
        number_of_bests: int = 3,
    ) -> str:
        """Your fastest 1K, mile, 5K (and longer, where run) in a date range (FORK).

        Garmin's best efforts inside activities, ranked by time for each
        distance: duration_seconds and duration (m:ss), the average pace and
        speed in the account's units, the date and the activity_id (check it
        with get_activity). Each best comes from the activity's recorded
        distance, so a run whose distance was wrong gives a wrong best.

        Args:
            start_date: First day, YYYY-MM-DD.
            end_date: Last day, YYYY-MM-DD.
            activity_type: Garmin activity type (default running).
            number_of_bests: How many bests per distance (default 3).
        """
        try:
            client = get_client(ctx)
            data = client.get_fastest_splits(start_date, end_date, activity_type, number_of_bests)
            bests = _curate_fastest_splits(data)
            if not bests:
                return f"No {activity_type} bests between {start_date} and {end_date}."
            result = {"start_date": start_date, "end_date": end_date,
                      "activity_type": activity_type, "bests": bests}
            return json.dumps(add_account_units(result, account_unit_system(client)), indent=2)
        except Exception as e:
            return f"Error retrieving fastest splits: {str(e)}"

    return app
