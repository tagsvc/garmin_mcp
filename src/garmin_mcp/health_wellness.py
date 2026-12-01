"""
Health & Wellness Data functions for Garmin Connect MCP Server
"""
import json
import datetime
from zoneinfo import ZoneInfo
from typing import Any, Dict, List, Optional, Union
from garmin_mcp.client_resolver import get_client
from garmin_mcp.profile_settings import profile_settings
from garmin_mcp.units import account_unit_system, add_account_units, add_gram_masses
from garmin_mcp.times import (
    ClockChange,
    add_local_siblings,
    clock_change,
    gmt,
    gmt_iso,
    local_from_offset,
    local_from_zone,
    local_today,
    local_wall_clock,
    offset_from_ms,
    offset_from_pair,
    profile_time_zone,
    put_times,
    zone_garmin_times,
    zone_offset,
    _own_or,
)

# The garmin_client will be set by the main file
garmin_client = None


def configure(client):
    """Configure the module with the Garmin client instance"""
    global garmin_client
    garmin_client = client


def _as_snapshot_list(payload: Any) -> List[Dict[str, Any]]:
    """Normalize training-readiness payloads to a list of dicts."""
    if isinstance(payload, list):
        return [item for item in payload if isinstance(item, dict)]
    if isinstance(payload, dict):
        return [payload] if payload else []
    return []


def _recovery_state(remaining_hours: Optional[float]) -> str:
    """Map remaining recovery hours to a coarse state.

    FORK: from the hours alone. recoveryTimeChangePhrase is not consulted --
    see _hours_from_recovery_minutes for why it is not a reading.
    """
    if remaining_hours is None:
        return "unknown"
    if remaining_hours == 0:
        return "recovered"
    if remaining_hours <= 6:
        return "nearly_recovered"
    if remaining_hours <= 24:
        return "recovering"
    return "not_recovered"


def _hours_from_recovery_minutes(minutes: Any) -> Optional[float]:
    """Convert a snapshot's ``recoveryTime`` (minutes) to hours.

    FORK: ``recoveryTimeChangePhrase`` deliberately plays no part. Upstream
    returns 0.0 whenever it is ``REACHED_ZERO``, on the premise that Garmin
    then keeps a stale minute value. It does not: a snapshot taken straight
    after a run (inputContext AFTER_POST_EXERCISE_RESET) can carry
    recoveryTime 4320 -- the 72h Garmin's own app shows -- with
    recoveryTimeChangePhrase REACHED_ZERO and recoveryTimeFactorPercent 10
    (POOR). The phrase describes what changed at the event that produced the
    snapshot (the morning's last minute running out before the run), not the
    value now. When recovery really has drained, Garmin sends the low value
    itself (a wake snapshot with recoveryTime 1 and phrase NO_CHANGE_SLEEP).
    Garmin Connect's web client has no display text for the phrase at all and
    shows hours from recoveryTime, as this does.
    """
    if isinstance(minutes, bool) or not isinstance(minutes, (int, float)):
        return None
    if minutes < 0:
        return None
    return round(float(minutes) / 60.0, 1)


def _recovery_from_readiness(payload: Any, source: str) -> Optional[Dict[str, Any]]:
    """Build a recovery-time payload from training-readiness snapshots."""
    snapshots = _as_snapshot_list(payload)
    if not snapshots:
        return None
    latest = max(
        snapshots,
        key=lambda item: str(item.get("timestampLocal") or item.get("timestamp") or ""),
    )
    phrase = latest.get("recoveryTimeChangePhrase")
    hours = _hours_from_recovery_minutes(latest.get("recoveryTime"))
    if hours is None:
        return None
    score = latest.get("score")
    if score is None:
        score = latest.get("readinessScore")
    curated = {
        "remaining_hours": hours,
        "remaining_hours_at_snapshot": hours,
        "value_type": "snapshot",
        # FORK: not upstream's "recovery_score". This is the Training
        # Readiness score (0-100), not a recovery measure -- 20 on a day with
        # 72h to go.
        "readiness_score": score,
        "state": _recovery_state(hours),
        # What produced the snapshot. Observed: AFTER_WAKEUP_RESET,
        # AFTER_POST_EXERCISE_RESET, and UPDATE_REALTIME_VARIABLES -- a mid-day
        # update that records the countdown (10.2h after a run, 5.8h four
        # hours later). Naps show in the feedback (e.g. IMPROVED_BY_NAPPING),
        # not as a type of their own. Values hold
        # from as_of until the next snapshot; the watch counts down live.
        "input_context": latest.get("inputContext"),
        "source": source,
        "date": latest.get("calendarDate"),
        "change_phrase": phrase,
        "level": latest.get("level") or latest.get("readinessLevel"),
    }
    # FORK: upstream's "as_of" and "timestamp" are both Garmin's local
    # timestamp with no zone (and the GMT one under the same name when the
    # local is missing). Garmin's `timestamp` is GMT; `timestampLocal` beside
    # it gives the offset.
    put_times(curated, "as_of", latest.get("timestamp"), latest.get("timestampLocal"))
    return {key: value for key, value in curated.items() if value is not None}


def _curate_training_readiness(r: Dict[str, Any]) -> Dict[str, Any]:
    """Curate one training-readiness snapshot.

    Shared by get_training_readiness and get_morning_training_readiness:
    garminconnect's get_morning_training_readiness returns one entry of the
    same payload (the AFTER_WAKEUP_RESET snapshot), not a different shape.
    """
    entry = {
        "date": r.get('calendarDate'),
        "context": r.get('inputContext'),

        # Overall readiness
        "level": r.get('level'),
        "score": r.get('score'),
        "feedback": r.get('feedbackShort'),
        # Garmin's full sentence key, beside the short one; validSleep says
        # whether last night's sleep counted.
        "feedback_long": r.get('feedbackLong'),
        "valid_sleep": r.get('validSleep'),

        # Contributing factors
        "sleep_score": r.get('sleepScore'),
        "sleep_factor_percent": r.get('sleepScoreFactorPercent'),
        "sleep_factor_feedback": r.get('sleepScoreFactorFeedback'),

        "recovery_time_hours": _hours_from_recovery_minutes(r.get('recoveryTime')),
        "recovery_factor_percent": r.get('recoveryTimeFactorPercent'),
        "recovery_factor_feedback": r.get('recoveryTimeFactorFeedback'),

        "training_load_factor_percent": r.get('acwrFactorPercent'),
        "training_load_feedback": r.get('acwrFactorFeedback'),
        "acute_load": r.get('acuteLoad'),

        "hrv_factor_percent": r.get('hrvFactorPercent'),
        "hrv_factor_feedback": r.get('hrvFactorFeedback'),
        "hrv_weekly_avg": r.get('hrvWeeklyAverage'),

        "stress_history_factor_percent": r.get('stressHistoryFactorPercent'),
        "stress_history_feedback": r.get('stressHistoryFactorFeedback'),

        "sleep_history_factor_percent": r.get('sleepHistoryFactorPercent'),
        "sleep_history_feedback": r.get('sleepHistoryFactorFeedback'),
    }
    # Remove None values
    put_times(entry, "timestamp", r.get('timestamp'), r.get('timestampLocal'))
    return {k: v for k, v in entry.items() if v is not None}


def _activity_end_utc(activity: Dict[str, Any]) -> Optional[datetime.datetime]:
    """Estimate activity end time from list-search fields."""
    begin = activity.get("beginTimestamp")
    duration = activity.get("duration") or activity.get("elapsedDuration") or 0
    try:
        duration_s = float(duration)
    except (TypeError, ValueError):
        duration_s = 0.0
    if isinstance(begin, (int, float)) and not isinstance(begin, bool) and begin > 0:
        start = datetime.datetime.fromtimestamp(begin / 1000.0, tz=datetime.timezone.utc)
        return start + datetime.timedelta(seconds=duration_s)
    return None


def _recovery_from_recent_activities(
    client: Any, now: datetime.datetime,
    source_errors: Optional[List[Dict[str, str]]] = None,
) -> Optional[Dict[str, Any]]:
    """Decay activity-assigned recoveryTime when Training Readiness is absent."""
    get_activities = getattr(client, "get_activities", None)
    if not callable(get_activities):
        return None
    try:
        items = get_activities(0, 20)
    except Exception as e:
        if source_errors is not None:
            source_errors.append({"source": "get_activities", "error": str(e)})
        return None
    if not isinstance(items, list):
        return None

    best: Optional[Dict[str, Any]] = None
    best_end: Optional[datetime.datetime] = None
    for item in items:
        if not isinstance(item, dict):
            continue
        recovery = item.get("recoveryTime")
        if isinstance(recovery, bool) or not isinstance(recovery, (int, float)):
            continue
        end = _activity_end_utc(item)
        if end is None:
            continue
        elapsed_min = max(0.0, (now - end).total_seconds() / 60.0)
        remaining_hours = round(max(0.0, float(recovery) - elapsed_min) / 60.0, 1)
        if best_end is None or end > best_end:
            best_end = end
            best = {
                "remaining_hours": remaining_hours,
                "state": _recovery_state(remaining_hours),
                "source": "recent_activity",
                "value_type": "estimate",
                "as_of_gmt": gmt_iso(now),
                "activity_id": item.get("activityId"),
                "activity_name": item.get("activityName"),
            }
    if best is None:
        return None
    return {key: value for key, value in best.items() if value is not None}


def _safe_call(
    fn: Any, *args: Any, source: str,
    source_errors: List[Dict[str, str]],
) -> Any:
    if not callable(fn):
        return None
    try:
        return fn(*args)
    except Exception as e:
        source_errors.append({"source": source, "error": str(e)})
        return None


def _recovery_snapshot_for_date(
    client: Any, date_str: str, source_errors: List[Dict[str, str]]
) -> Optional[Dict[str, Any]]:
    """The latest Training Readiness recovery snapshot filed under ``date_str``."""
    readiness = _safe_call(
        getattr(client, "get_training_readiness", None), date_str,
        source="get_training_readiness", source_errors=source_errors,
    )
    curated = _recovery_from_readiness(readiness, "training_readiness")
    if curated:
        curated.setdefault("date", date_str)
        return curated

    morning = _safe_call(
        getattr(client, "get_morning_training_readiness", None), date_str,
        source="get_morning_training_readiness", source_errors=source_errors,
    )
    curated = _recovery_from_readiness(morning, "morning_training_readiness")
    if curated:
        curated.setdefault("date", date_str)
        if source_errors:
            curated["source_errors"] = list(source_errors)
        return curated
    return None


def _collect_latest_recovery_time(
    client: Any, now: Optional[datetime.datetime] = None
) -> Dict[str, Any]:
    """FORK: the current recovery value -- the most recent snapshot, any day.

    Garmin records recovery in snapshots -- at waking, after an activity, and
    in occasional mid-day updates of the countdown -- and a snapshot holds
    until the next one, so "now" is the latest snapshot,
    whichever day it falls on. Upstream defaults to the SERVER's local date;
    on a UTC server that is already tomorrow for an athlete in the Americas
    every evening, and has no snapshot overnight until the wake-up one exists,
    so the tool would answer "unavailable" while a 72h snapshot is current.

    Snapshots are filed under the athlete's local calendar date, which only
    moves forward, so the latest snapshot is on the latest date that has any.
    The athlete's local date is always within a day of UTC, so this checks
    UTC tomorrow, today and yesterday, newest first -- no timezone lookup, no
    assumption about where the server or the athlete is. A date in the
    athlete's future simply has no snapshots (verified: an empty result).
    """
    if now is None:
        now = datetime.datetime.now(datetime.timezone.utc)
    utc_today = now.astimezone(datetime.timezone.utc).date()
    candidates = [utc_today + datetime.timedelta(days=d) for d in (1, 0, -1)]

    source_errors: List[Dict[str, str]] = []
    for day in candidates:
        curated = _recovery_snapshot_for_date(client, day.isoformat(), source_errors)
        if curated:
            curated["resolved_as"] = "latest_snapshot"
            # A failed lookup on a NEWER date means this may not be the latest.
            if source_errors:
                curated["source_errors"] = list(source_errors)
            return curated

    curated = _recovery_from_recent_activities(client, now, source_errors)
    if curated:
        # The athlete's date, not the server's: UTC is already tomorrow every
        # evening in the Americas.
        zone = profile_time_zone(client)
        local_date = now.astimezone(ZoneInfo(zone)).date() if zone else utc_today
        curated.setdefault("date", local_date.isoformat())
        if zone:
            # The estimate is as of now; its local time is in the profile zone.
            curated["as_of_local"] = now.astimezone(ZoneInfo(zone)).isoformat(timespec="seconds")
            curated["local_time_zone"] = zone
        if source_errors:
            curated["source_errors"] = source_errors
        return curated

    if source_errors:
        raise RuntimeError("; ".join(
            f"{error['source']}: {error['error']}" for error in source_errors
        ))
    return {
        "remaining_hours": None,
        "state": "unavailable",
        "checked_dates": [d.isoformat() for d in candidates],
        "message": (
            "No Training Readiness recovery snapshot in the last day and recent "
            "activities did not include recoveryTime. Some devices (for example "
            "Forerunner 255) show recovery on-device without publishing a Connect "
            "Training Readiness feed."
        ),
    }


def _collect_recovery_time(
    client: Any, date_str: str, now: Optional[datetime.datetime] = None
) -> Dict[str, Any]:
    """Resolve recovery-time remaining for an explicit date: readiness, then activities."""
    source_errors: List[Dict[str, str]] = []
    curated = _recovery_snapshot_for_date(client, date_str, source_errors)
    if curated:
        return curated

    if now is None:
        now = datetime.datetime.now(datetime.timezone.utc)
    # A current estimate from recent activities cannot establish the recovery
    # clock on another day. FORK: "today" is the athlete's (the profile's
    # zone), not the server's -- UTC on Railway, already tomorrow from 8 PM
    # in New York.
    zone = profile_time_zone(client)
    local_now = now.astimezone(ZoneInfo(zone)) if zone else now.astimezone()
    is_today = date_str == local_now.date().isoformat()
    if is_today:
        curated = _recovery_from_recent_activities(client, now, source_errors)
        if curated:
            curated.setdefault("date", date_str)
            if source_errors:
                curated["source_errors"] = source_errors
            return curated

    if source_errors:
        raise RuntimeError("; ".join(
            f"{error['source']}: {error['error']}" for error in source_errors
        ))

    return {
        "remaining_hours": None,
        "state": "unavailable",
        "date": date_str,
        "message": (
            "No Training Readiness recovery snapshot found for this date. "
            "The activity-based recovery estimate is only available for today."
        ) if not is_today else (
            "No recovery time remaining found for this date. Training Readiness "
            "snapshots were empty and recent activities did not include recoveryTime. "
            "Some devices (for example Forerunner 255) show recovery on-device without "
            "publishing a Connect Training Readiness feed."
        ),
    }


# The parts of Garmin's sleep score, and the name each gets in the summary.
_SLEEP_SCORE_PARTS = (
    ("totalDuration", "duration"), ("stress", "stress"), ("awakeCount", "awake_count"),
    ("restlessness", "restlessness"), ("deepPercentage", "deep_sleep"),
    ("lightPercentage", "light_sleep"), ("remPercentage", "rem_sleep"),
)


def _number_pair(low: Any, high: Any) -> Optional[List[float]]:
    if all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in (low, high)):
        return [low, high]
    return None


def _sleep_score_parts(sleep_scores: Dict[str, Any]) -> Dict[str, Any]:
    """Garmin's rating of each part of the score ("GOOD", "FAIR") and the range
    it scores against. For a sleep stage: the night's share of it in percent,
    and its target as a share (percent) and as time (seconds). Total sleep
    time's target is in seconds; stress, awakenings and restlessness are
    Garmin's counts and levels, so their ranges carry no unit."""
    parts: Dict[str, Any] = {}
    for garmin, name in _SLEEP_SCORE_PARTS:
        part = sleep_scores.get(garmin)
        if not isinstance(part, dict):
            continue
        parts[f"{name}_rating"] = part.get('qualifierKey')
        target = _number_pair(part.get('optimalStart'), part.get('optimalEnd'))
        if garmin.endswith("Percentage"):
            parts[f"{name}_percent"] = part.get('value')
            if target:
                parts[f"{name}_target_range_percent"] = target
            seconds = _number_pair(part.get('idealStartInSeconds'), part.get('idealEndInSeconds'))
            if seconds:
                parts[f"{name}_target_range_seconds"] = [round(v) for v in seconds]
        elif target and garmin == "totalDuration":
            parts["duration_target_range_seconds"] = [round(v) for v in target]
        elif target:
            parts[f"{name}_target_range"] = target
    return parts


def _clock_from_midnight(minutes: Any) -> Optional[str]:
    """A local time of day, "HH:MM", from Garmin's minutes after local
    midnight; negative is the evening before (-80 is 22:40).

    Verified live against Garmin Connect's Sleep Coach: bedtime 0/20 reads
    "12:00 AM-12:20 AM", the sleep window -80/420 "10:40 PM ~ 7:00 AM", and a
    last-sleep midpoint of 264 sits at the middle of a night slept
    00:10-08:37.
    """
    if not isinstance(minutes, (int, float)) or isinstance(minutes, bool):
        return None
    whole = int(round(minutes)) % (24 * 60)
    return f"{whole // 60:02d}:{whole % 60:02d}"


def _sleep_alignment(alignment: Any) -> Dict[str, Any]:
    """Garmin's Sleep Alignment: whether the night sat on the athlete's
    internal rhythm, and that rhythm's window, as local times of day."""
    if not isinstance(alignment, dict):
        return {}
    return {
        "sleep_alignment": alignment.get('status'),
        "optimal_sleep_window_start_clock": _clock_from_midnight(alignment.get('optimalSleepWindowStartMins')),
        "optimal_sleep_window_end_clock": _clock_from_midnight(alignment.get('optimalSleepWindowEndMins')),
        "optimal_sleep_midpoint_clock": _clock_from_midnight(alignment.get('optimalSleepWindowMidpointMins')),
        "last_sleep_midpoint_clock": _clock_from_midnight(alignment.get('lastSleepMidpointMins')),
    }


def _sleep_need(need: Any, stem: str) -> Dict[str, Any]:
    """Garmin's sleep need, in minutes: the night's (sleepNeed) or the next
    one's (nextSleepNeed), with the baseline it adjusts and why."""
    if not isinstance(need, dict):
        return {}
    return {
        f"{stem}_minutes": need.get('actual'),
        f"{stem}_baseline_minutes": need.get('baseline'),
        f"{stem}_feedback": need.get('feedback'),
        # What moved it off the baseline (Garmin's words, e.g. "NO_CHANGE").
        f"{stem}_hrv_adjustment": need.get('hrvAdjustment'),
        f"{stem}_nap_adjustment": need.get('napAdjustment'),
        f"{stem}_sleep_history_adjustment": need.get('sleepHistoryAdjustment'),
        f"{stem}_training_feedback": need.get('trainingFeedback'),
        # When to go to sleep to meet it, as local times of day.
        f"{stem}_bedtime_start_clock": _clock_from_midnight(need.get('recommendedBedtimeStartMins')),
        f"{stem}_bedtime_end_clock": _clock_from_midnight(need.get('recommendedBedtimeEndMins')),
    }


def _offset_from_minutes(value: Any) -> Optional[datetime.timedelta]:
    """A nap's UTC offset. Garmin writes minutes (-240 in New York); a value
    small enough to be hours, or large enough to be seconds or milliseconds,
    is read as that."""
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return None
    for limit, unit in ((14, "hours"), (14 * 60, "minutes"), (14 * 3600, "seconds")):
        if abs(value) <= limit:
            return datetime.timedelta(**{unit: value})
    return offset_from_ms(value)


def _curate_naps(daily_sleep: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Each nap's start and end (GMT, and local from the nap's own offset,
    else the night's), its length and Garmin's feedback."""
    night = offset_from_pair(
        daily_sleep.get('sleepStartTimestampGMT'), daily_sleep.get('sleepStartTimestampLocal')
    )
    naps = []
    for nap in daily_sleep.get('dailyNapDTOS') or []:
        if not isinstance(nap, dict):
            continue
        entry: Dict[str, Any] = {}
        for stem, key in (("start", "napStart"), ("end", "napEnd")):
            offset = _offset_from_minutes(nap.get(f"{key}TimeOffset"))
            put_times(entry, stem, nap.get(f"{key}TimestampGMT"),
                      offset=offset if offset is not None else night)
        seconds = nap.get('napTimeSec')
        start, end = gmt(nap.get('napStartTimestampGMT')), gmt(nap.get('napEndTimestampGMT'))
        if seconds is None and start and end:
            seconds = (end - start).total_seconds()
        if isinstance(seconds, (int, float)) and not isinstance(seconds, bool):
            entry['duration_minutes'] = round(seconds / 60)
        entry['feedback'] = nap.get('napFeedback')
        naps.append({k: v for k, v in entry.items() if v is not None})
    return [nap for nap in naps if nap]


def _extract_sleep_summary(sleep_data: Dict[str, Any]) -> Dict[str, Any]:
    """Curate a single night's raw Garmin sleep payload down to essential metrics.

    Shared by get_sleep_summary (single night) and get_sleep_summary_range
    (multi-night) so both endpoints stay in sync.
    """
    summary: Dict[str, Any] = {}

    # Extract data from dailySleepDTO if available
    daily_sleep = sleep_data.get('dailySleepDTO') or {}
    if daily_sleep:
        # Sleep duration and timing
        summary['sleep_seconds'] = daily_sleep.get('sleepTimeSeconds')
        summary['nap_seconds'] = daily_sleep.get('napTimeSeconds')
        # FORK: upstream's sleep_start/sleep_end are bare GMT epoch milliseconds.
        # Garmin's *Local epochs beside them give the offset.
        for stem, key in (("sleep_start", "sleepStart"), ("sleep_end", "sleepEnd")):
            put_times(
                summary, stem,
                daily_sleep.get(f"{key}TimestampGMT"),
                daily_sleep.get(f"{key}TimestampLocal"),
            )

        # Sleep score and quality. Guard each level with `or {}`: a sleep record
        # can exist while `sleepScores` (or its `overall` block) is an explicit
        # null, which would otherwise raise "'NoneType' object has no attribute 'get'".
        sleep_scores = daily_sleep.get('sleepScores') or {}
        overall_score = sleep_scores.get('overall') or {}
        summary['sleep_score'] = overall_score.get('value')
        summary['sleep_score_qualifier'] = overall_score.get('qualifierKey')

        # Sleep phases (in seconds)
        summary['deep_sleep_seconds'] = daily_sleep.get('deepSleepSeconds')
        summary['light_sleep_seconds'] = daily_sleep.get('lightSleepSeconds')
        summary['rem_sleep_seconds'] = daily_sleep.get('remSleepSeconds')
        summary['awake_seconds'] = daily_sleep.get('awakeSleepSeconds')

        # Sleep disruptions
        summary['awake_count'] = daily_sleep.get('awakeCount')

        # Average physiological metrics
        summary['avg_sleep_stress'] = daily_sleep.get('avgSleepStress')

        # FORK: without these a reader cannot say how much sleep was needed, or
        # how the night's heart rate and breathing went, though get_sleep_data
        # has them.
        summary['avg_sleep_heart_rate_bpm'] = daily_sleep.get('avgHeartRate')
        summary['avg_respiration_brpm'] = daily_sleep.get('averageRespirationValue')
        summary['lowest_respiration_brpm'] = daily_sleep.get('lowestRespirationValue')
        summary['highest_respiration_brpm'] = daily_sleep.get('highestRespirationValue')
        summary['highest_spo2_percent'] = daily_sleep.get('highestSpO2Value')
        summary['breathing_disruption_severity'] = daily_sleep.get('breathingDisruptionSeverity')
        summary['sleep_score_feedback'] = daily_sleep.get('sleepScoreFeedback')
        summary['sleep_score_insight'] = daily_sleep.get('sleepScoreInsight')
        summary.update(_sleep_score_parts(sleep_scores))
        summary.update(_sleep_need(daily_sleep.get('sleepNeed'), "sleep_need"))
        summary.update(_sleep_need(daily_sleep.get('nextSleepNeed'), "next_sleep_need"))
        summary.update(_sleep_alignment(daily_sleep.get('sleepAlignment')))
        naps = _curate_naps(daily_sleep)
        if naps:
            summary['naps'] = naps

    # Accept top-level physiological metrics while retaining the nested shape.
    summary['restless_moments_count'] = sleep_data.get(
        'restlessMomentsCount', daily_sleep.get('restlessMomentsCount')
    )
    summary['resting_heart_rate_bpm'] = sleep_data.get(
        'restingHeartRate', daily_sleep.get('restingHeartRate')
    )

    # Extract SpO2 summary if available
    spo2_summary = sleep_data.get('wellnessSpO2SleepSummaryDTO', {})
    if spo2_summary:
        summary['avg_spo2_percent'] = spo2_summary.get('averageSPO2', spo2_summary.get('averageSpo2'))
        summary['lowest_spo2_percent'] = spo2_summary.get('lowestSPO2', spo2_summary.get('lowestSpo2'))
    if summary.get('avg_spo2_percent') is None:
        summary['avg_spo2_percent'] = daily_sleep.get('averageSpO2Value')
    if summary.get('lowest_spo2_percent') is None:
        summary['lowest_spo2_percent'] = daily_sleep.get('lowestSpO2Value')

    # Night-level values Garmin keeps beside dailySleepDTO, not inside it.
    summary['body_battery_change'] = sleep_data.get('bodyBatteryChange')
    summary['hrv_status'] = sleep_data.get('hrvStatus')
    summary['skin_temperature_deviation_celsius'] = sleep_data.get('avgSkinTempDeviationC')
    summary['skin_temperature_deviation_fahrenheit'] = sleep_data.get('avgSkinTempDeviationF')

    # Add HRV data if available at top level
    if 'avgOvernightHrv' in sleep_data:
        summary['avg_overnight_hrv'] = sleep_data.get('avgOvernightHrv')

    # Calculate sleep phase percentages if total sleep time is available.
    # The phase keys above are written unconditionally, so a `.get(key, 0)`
    # default never fires: Garmin can report a total duration while leaving the
    # breakdown as an explicit null, which raised "unsupported operand type(s)
    # for /: 'NoneType' and 'int'". Skip unmeasured phases instead of defaulting
    # them to 0, so an absent breakdown is not reported as 0%.
    total_sleep = summary.get('sleep_seconds')
    if total_sleep and total_sleep > 0:
        for phase_key, percent_key in (
            ('deep_sleep_seconds', 'deep_sleep_percent'),
            ('light_sleep_seconds', 'light_sleep_percent'),
            ('rem_sleep_seconds', 'rem_sleep_percent'),
        ):
            phase_seconds = summary.get(phase_key)
            if phase_seconds is not None:
                summary[percent_key] = round((phase_seconds / total_sleep) * 100, 1)

    # Convert sleep duration to hours for convenience
    if total_sleep:
        summary['sleep_hours'] = round(total_sleep / 3600, 2)

    # Remove None values
    return {k: v for k, v in summary.items() if v is not None}


def _iter_date_chunks(
    start: datetime.date, end: datetime.date, max_days: int
) -> List[tuple]:
    """Split [start, end] into consecutive inclusive windows of at most max_days."""
    chunks = []
    chunk_start = start
    while chunk_start <= end:
        chunk_end = min(end, chunk_start + datetime.timedelta(days=max_days - 1))
        chunks.append((chunk_start, chunk_end))
        chunk_start = chunk_end + datetime.timedelta(days=1)
    return chunks


def _fetch_daily_calories(
    client: Any, start: datetime.date, end: datetime.date
) -> Dict[str, Dict[str, Any]]:
    """Fetch per-day total calories from Garmin, chunked under its 28-day cap.

    Returns a dict keyed by ISO date string; a date absent from the result had
    no data in Garmin (future date, or before the account existed).
    """
    STATS_CHUNK_DAYS = 28
    by_date: Dict[str, Dict[str, Any]] = {}
    for chunk_start, chunk_end in _iter_date_chunks(start, end, STATS_CHUNK_DAYS):
        url = f"/usersummary-service/stats/daily/{chunk_start.isoformat()}/{chunk_end.isoformat()}"
        resp = client.connectapi(url, params={"statsType": "CALORIES"})
        for entry in (resp or {}).get("values") or []:
            date_str = entry.get("calendarDate")
            if date_str:
                by_date[date_str] = entry.get("values") or {}
    return by_date


def _fetch_daily_intake(
    client: Any, start: datetime.date, end: datetime.date
) -> Dict[str, Dict[str, Any]]:
    """Fetch per-day logged calories and item count from Garmin's nutrition range endpoint.

    Returns a dict keyed by ISO date string; a date with item_count 0 had no
    logged food.
    """
    resp = client.connectapi(
        "/nutrition-service/food/logs/range",
        params={"startDate": start.isoformat(), "endDate": end.isoformat()},
    )
    by_date: Dict[str, Dict[str, Any]] = {}
    for day in (resp or {}).get("dailyNutritionSummaries") or []:
        date_str = day.get("mealDate")
        if not date_str:
            continue
        content = day.get("dailyNutritionContent") or {}
        item_count = sum(
            len(meal.get("loggedFoods") or [])
            for meal in (day.get("mealDetails") or [])
        )
        by_date[date_str] = {"calories": content.get("calories"), "item_count": item_count}
    return by_date


def _linear_fit(xs: List[float], ys: List[float]) -> Optional[Dict[str, float]]:
    """Ordinary least-squares fit of ys against xs. Returns slope, intercept,
    and (when there are more than 2 points) the standard error of the slope.

    Used to derive a body-composition trend from all qualifying readings in
    a window instead of just the earliest and latest -- the latter is fully
    determined by two individual measurements and inherits all their noise.
    """
    n = len(xs)
    if n < 2:
        return None
    mean_x = sum(xs) / n
    mean_y = sum(ys) / n
    sxx = sum((x - mean_x) ** 2 for x in xs)
    if sxx == 0:
        return None
    sxy = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys))
    slope = sxy / sxx
    intercept = mean_y - slope * mean_x

    se_slope = None
    if n > 2:
        sse = sum((y - (slope * x + intercept)) ** 2 for x, y in zip(xs, ys))
        dof = n - 2
        if dof > 0:
            se_slope = (sse / dof / sxx) ** 0.5

    return {"slope": slope, "intercept": intercept, "se_slope": se_slope, "n": n}


def _body_comp_gate_failure(xs: List[float]) -> Optional[str]:
    """Check whether body-composition readings are well-conditioned enough to
    fit a trend from, beyond just having 2+ of them.

    Two failure modes, either of which makes a fitted trend unreliable even
    though the arithmetic still "works":
    - The readings don't span enough time for a real trend to be
      distinguishable from ordinary day-to-day water-weight noise.
    - Most of the fit's statistical leverage sits in one tight cluster of
      readings taken within ~48h of each other. A close, low-noise pair
      inside that cluster can make the fit's residual (and therefore its
      reported uncertainty) look small, while the slope is still mostly an
      extrapolation from that cluster to wherever the other reading(s) are --
      exactly the failure mode a naive `n > 2` check misses.
    """
    n = len(xs)
    MIN_SPAN_DAYS = 21
    span = max(xs) - min(xs)
    if span < MIN_SPAN_DAYS:
        return (
            f"readings span only {span} days; need at least {MIN_SPAN_DAYS} to "
            f"separate a real trend from water-weight noise"
        )

    mean_x = sum(xs) / n
    sxx = sum((x - mean_x) ** 2 for x in xs)
    if sxx == 0:
        return "all readings fall on the same day"

    leverages = [1 / n + (x - mean_x) ** 2 / sxx for x in xs]
    total_leverage = sum(leverages)  # == 2 for a 2-parameter fit

    # A cluster is every reading within 2 days of the cluster's first
    # (earliest) reading, tried from each reading in turn. Anchoring to the
    # first reading rather than chaining neighbor-to-neighbor keeps regular
    # daily or every-other-day weigh-ins from merging into one cluster that
    # spans the whole window.
    max_cluster_leverage = max(
        sum(lev for x, lev in zip(xs, leverages) if 0 <= x - anchor <= 2)
        for anchor in xs
    )
    if max_cluster_leverage > total_leverage / 2:
        return (
            f"a single cluster of readings within 48h of each other accounts for "
            f"{max_cluster_leverage / total_leverage:.0%} of the fit's statistical "
            f"leverage -- the trend across the full window is not reliably "
            f"distinguishable from noise in that cluster alone"
        )
    return None



# ---------------------------------------------------------------------------
# FORK: time labels for Garmin payloads these tools return as-is. The payload
# keeps its shape; siblings are added in its own camelCase style. Series
# arrays hold bare [UTC epoch ms, value] pairs, so each payload gets the day's
# own utcOffsetHours (from Garmin's GMT/local pair) to read them locally.
# ---------------------------------------------------------------------------

def _offset_hours(offset: Any) -> Optional[float]:
    return offset.total_seconds() / 3600 if offset is not None else None


def _day_zone(
    client: Any, day_offset: Optional[datetime.timedelta], start_gmt: Any, end_gmt: Any = None
) -> "tuple[Optional[str], Optional[ClockChange]]":
    """(the profile zone, the day's clock change) for a day payload.

    FORK: a day's offset comes from its opening GMT/local pair, which is wrong
    for everything after a daylight saving change that day (a New York day
    leaving daylight saving opens at -04:00 and closes at -05:00). The zone is
    returned only when it is where the watch was -- its offset at the day's
    opening matches the day's own -- so a day recorded elsewhere keeps its own
    offset. The change is None on an ordinary day.
    """
    if client is None:
        return None, None
    zone = profile_time_zone(client)
    if not zone:
        return None, None
    if day_offset is not None and zone_offset(zone, start_gmt) != day_offset:
        return None, None
    return zone, (clock_change(zone, start_gmt, end_gmt) if day_offset is not None else None)


def _add_clock_change(payload: dict, change: ClockChange, zone: str) -> None:
    """A clock-change day's second offset and the moment it took over."""
    payload["utcOffsetHoursAfterChange"] = _offset_hours(change.after)
    payload["clockChangeGmt"] = gmt_iso(change.moment)
    payload["clockChangeLocal"] = local_from_zone(change.moment, zone)
    payload["localTimeZone"] = zone


def _label_day_series(payload: Any, client: Any = None) -> Any:
    """Stress, heart rate, respiration, floors: add the day's utcOffsetHours.

    On a day the clocks change, utcOffsetHours is the offset the day opened
    with, utcOffsetHoursAfterChange the one from clockChangeGmt on.
    """
    if isinstance(payload, dict):
        offset = offset_from_pair(
            payload.get("startTimestampGMT"), payload.get("startTimestampLocal")
        )
        zone, change = _day_zone(client, offset, payload.get("startTimestampGMT"))
        # FORK: endTimestampLocal is the day's end (next midnight) beside the
        # GMT time of the last reading, not its pair, so the pair would read it
        # as "+02:15". It is the wall clock at the zone's offset there.
        end = local_wall_clock(payload.get("endTimestampLocal"), offset=offset, zone=zone)
        if end:
            payload["endTimestampLocal"] = end
        if change:
            zone_garmin_times(payload, None, zone)
            _add_clock_change(payload, change, zone)
        else:
            zone_garmin_times(payload, offset)
        if offset is not None:
            payload["utcOffsetHours"] = _offset_hours(offset)
    return payload


def _label_daily_summary(payload: Any, client: Any = None) -> Any:
    """The daily summary (user summary, stats and body): a local time beside
    each GMT one, and the day's utcOffsetHours.

    Its GMT times -- the last sync, the latest respiration reading, the body
    battery feedback events and the body battery event list -- come with no
    local time, so a 3:17 AM GMT sleep would read as 3:17 local. Each event uses its
    own timezoneOffset; the rest use the day's, from Garmin's
    wellnessStartTimeGmt/wellnessStartTimeLocal pair -- or, on a day the
    clocks change, the profile zone at each time.
    """
    if not isinstance(payload, dict):
        return payload
    offset = offset_from_pair(
        payload.get("wellnessStartTimeGmt"), payload.get("wellnessStartTimeLocal")
    )
    zone, change = _day_zone(
        client, offset, payload.get("wellnessStartTimeGmt"), payload.get("wellnessEndTimeGmt")
    )
    if change:
        add_local_siblings(payload, None, zone)
        zone_garmin_times(payload, None, zone)
        _add_clock_change(payload, change, zone)
    else:
        add_local_siblings(payload, offset)
        zone_garmin_times(payload, offset)
    if offset is not None:
        payload["utcOffsetHours"] = _offset_hours(offset)
    return payload


def _label_sleep_payload(payload: Any, client: Any = None) -> Any:
    """Sleep: ISO GMT/local beside Garmin's epochs, whose *Local values are
    the local wall clock written as if UTC (not real epochs).

    utcOffsetHours is the offset the night began with. On a night the
    profile zone's clocks change (New York leaves daylight saving at 2 AM on
    the first Sunday of November), utcOffsetHoursAfterChange and
    clockChangeGmt say from when the second offset applies, as on the day
    series, and Garmin's own time text is placed by the zone at each time.
    """
    if not isinstance(payload, dict):
        return payload
    daily = payload.get("dailySleepDTO")
    if isinstance(daily, dict):
        for stem in ("sleepStart", "sleepEnd"):
            labelled: Dict[str, Any] = {}
            put_times(
                labelled, stem,
                daily.get(f"{stem}TimestampGMT"), daily.get(f"{stem}TimestampLocal"),
            )
            for suffix, camel in (("_gmt", "Gmt"), ("_local", "Local")):
                if f"{stem}{suffix}" in labelled:
                    daily[f"{stem}{camel}"] = labelled[f"{stem}{suffix}"]
        offset = offset_from_pair(
            daily.get("sleepStartTimestampGMT"), daily.get("sleepStartTimestampLocal")
        )
        if offset is not None:
            payload["utcOffsetHours"] = _offset_hours(offset)
        zone, change = _day_zone(
            client, offset, daily.get("sleepStartTimestampGMT"), daily.get("sleepEndTimestampGMT")
        )
        if change:
            zone_garmin_times(payload, None, zone)
            _add_clock_change(payload, change, zone)
        else:
            zone_garmin_times(payload, offset)
        # SpO2 epochs name no zone; verified GMT (03:18 for a sleep starting
        # 03:17:13 GMT, 11:17 PM local).
        for epoch in payload.get("wellnessEpochSPO2DataDTOList") or []:
            if isinstance(epoch, dict) and isinstance(epoch.get("epochTimestamp"), str):
                epoch["epochTimestamp"] = gmt_iso(epoch["epochTimestamp"]) or epoch["epochTimestamp"]
    return payload


def _label_body_battery_events(events: Any) -> Any:
    """Body battery events: each event's local start, from its own offset."""
    for item in events if isinstance(events, list) else []:
        event = item.get("event") if isinstance(item, dict) else None
        if not isinstance(event, dict):
            continue
        offset = offset_from_ms(event.get("timezoneOffset"))
        if offset is None:
            continue
        local = local_from_offset(event.get("eventStartTimeGmt"), offset)
        if local:
            event["eventStartTimeLocal"] = local
        event["utcOffsetHours"] = _offset_hours(offset)
    return zone_garmin_times(events)


def _battery_series(day: dict) -> List[tuple]:
    """(GMT epoch ms, level) rows of a day's bodyBatteryValuesArray, oldest first.

    The day's descriptor list names the columns (timestamp, bodyBatteryLevel);
    without one, Garmin's usual 0 and 1. Rows with no level are dropped.
    """
    columns = {}
    for descriptor in day.get('bodyBatteryValueDescriptorDTOList') or []:
        if isinstance(descriptor, dict):
            columns[descriptor.get('bodyBatteryValueDescriptorKey')] = \
                descriptor.get('bodyBatteryValueDescriptorIndex')
    time_at, level_at = columns.get('timestamp', 0), columns.get('bodyBatteryLevel', 1)
    if not (isinstance(time_at, int) and isinstance(level_at, int)):
        time_at, level_at = 0, 1
    rows = []
    for row in day.get('bodyBatteryValuesArray') or []:
        if not isinstance(row, list) or max(time_at, level_at) >= len(row):
            continue
        moment, level = row[time_at], row[level_at]
        if all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in (moment, level)):
            rows.append((moment, level))
    return sorted(rows)


def _battery_day_offset(day: dict) -> Optional[datetime.timedelta]:
    """The day's UTC offset from its own GMT/local window pairs.

    None when it has neither, or when the two disagree because the clocks
    changed that day; the profile zone then places each time.
    """
    start = offset_from_pair(day.get('startTimestampGMT'), day.get('startTimestampLocal'))
    end = offset_from_pair(day.get('endTimestampGMT'), day.get('endTimestampLocal'))
    if start is not None and end is not None and start != end:
        return None
    return start if start is not None else end


def _battery_day_levels(day: dict, client: Any) -> Dict[str, Any]:
    """A day's body battery numbers and Garmin's word for them, with times.

    FORK: upstream's curated summary keeps only the feedback event's band
    ("HIGH", as body_battery_level), so a reader cannot give the number;
    Garmin sends it as the bodyBatteryValuesArray series.
    """
    out: Dict[str, Any] = {}
    put_times(out, "start_time", day.get('startTimestampGMT'), day.get('startTimestampLocal'))
    put_times(out, "end_time", day.get('endTimestampGMT'), day.get('endTimestampLocal'))
    offset = _battery_day_offset(day)
    zone: Optional[str] = None

    def place(stem: str, value: Any) -> None:
        nonlocal zone
        if value is None:
            return
        if offset is None and zone is None:
            zone = profile_time_zone(client)
        if put_times(out, stem, value, offset=offset, zone=zone):
            out["local_time_zone"] = zone

    series = _battery_series(day)
    if series:
        out["latest_level"] = series[-1][1]
        place("latest_level_time", series[-1][0])
        out["highest_level"] = max(level for _, level in series)
        out["lowest_level"] = min(level for _, level in series)

    feedback = day.get('bodyBatteryDynamicFeedbackEvent')
    if isinstance(feedback, dict) and feedback:
        out["level_band"] = feedback.get('bodyBatteryLevel')
        out["current_feedback"] = feedback.get('feedbackShortType')
        out["current_feedback_long"] = feedback.get('feedbackLongType')
        place("feedback_time", feedback.get('eventTimestampGmt'))

    # Garmin's verdict on the day as a whole, once the day is over.
    end_of_day = day.get('endOfDayBodyBatteryDynamicFeedbackEvent')
    if isinstance(end_of_day, dict) and end_of_day:
        out["end_of_day_level_band"] = end_of_day.get('bodyBatteryLevel')
        out["end_of_day_feedback"] = end_of_day.get('feedbackShortType')
        out["end_of_day_feedback_long"] = end_of_day.get('feedbackLongType')
        place("end_of_day_feedback_time", end_of_day.get('eventTimestampGmt'))
    return out


def _label_steps(steps: Any, client: Any) -> Any:
    """15-minute step buckets carry GMT only: local from the profile zone."""
    if not isinstance(steps, list) or not steps:
        return steps
    zone = profile_time_zone(client)
    if not zone:
        # No local time to add, but Garmin's GMT text still names its zone.
        return zone_garmin_times(steps)
    for bucket in steps:
        if not isinstance(bucket, dict):
            continue
        for key, local_key in (("startGMT", "startLocal"), ("endGMT", "endLocal")):
            local = local_from_zone(bucket.get(key), zone)
            if local:
                bucket[local_key] = local
        bucket["localTimeZone"] = zone
    return zone_garmin_times(steps)


# Bare grams in the body-composition payloads (79900.0 for 79.9 kg).
_GRAM_MASS_KEYS = ("weight", "boneMass", "muscleMass")


_ML_PER_FL_OZ = 29.5735


def _label_hydration(payload: Any, client: Any) -> Any:
    """Fluid ounces beside Garmin's *InML values, when the profile's own
    hydration unit is not milliliters (a setting separate from the
    measurement system: a US account can log water in ml)."""
    if not isinstance(payload, dict):
        return payload
    # lastEntryTimestampLocal has no GMT partner: its offset is the
    # profile zone's at that wall-clock time.
    zone = profile_time_zone(client)
    if zone and isinstance(payload.get("lastEntryTimestampLocal"), str):
        before = payload["lastEntryTimestampLocal"]
        zone_garmin_times(payload, zone=zone)
        if payload["lastEntryTimestampLocal"] != before:
            payload["localTimeZone"] = zone
    unit = profile_settings(client).get("hydrationMeasurementUnit")
    if unit in (None, "milliliter"):
        return payload
    for key, value in list(payload.items()):
        if key.endswith("InML") and isinstance(value, (int, float)) and not isinstance(value, bool):
            payload[f"{key[:-4]}InFlOz"] = round(value / _ML_PER_FL_OZ, 1)
    return payload


def _label_body_composition(payload: Any, unit_system: Optional[str] = None) -> Any:
    """Weigh-ins: ISO times beside Garmin's epochs, and pounds beside its
    grams. `date` is a local pseudo-epoch (the wall clock as UTC);
    `timestampGMT` a real one."""
    if isinstance(payload, dict):
        add_gram_masses(payload.get("totalAverage"), _GRAM_MASS_KEYS, unit_system)
    entries = payload.get("dateWeightList") if isinstance(payload, dict) else None
    for entry in entries if isinstance(entries, list) else []:
        if not isinstance(entry, dict):
            continue
        add_gram_masses(entry, _GRAM_MASS_KEYS, unit_system)
        local = entry.get("date")
        labelled: Dict[str, Any] = {}
        put_times(
            labelled, "measured_at", entry.get("timestampGMT"),
            local if isinstance(local, (int, float)) and not isinstance(local, bool) else None,
        )
        if "measured_at_gmt" in labelled:
            entry["measuredAtGmt"] = labelled["measured_at_gmt"]
        if "measured_at_local" in labelled:
            entry["measuredAtLocal"] = labelled["measured_at_local"]
    return payload

def _week_end(week_start: Any) -> Optional[str]:
    """The last day of the 7-day week starting on week_start (YYYY-MM-DD)."""
    try:
        start = datetime.date.fromisoformat(str(week_start)[:10])
    except (TypeError, ValueError):
        return None
    return (start + datetime.timedelta(days=6)).isoformat()


def register_tools(app):
    """Register all health and wellness tools with the MCP server app"""

    @app.tool()
    async def get_stats(date: str) -> str:
        """Get daily activity stats with curated essential metrics

        Returns a summary of daily health and activity data including steps,
        calories, heart rate, stress, body battery, and sleep metrics.

        Note: bmr_calories is Garmin's bmrKilocalories field -- per Garmin's
        own documentation this is RMR (BMR plus sedentary-to-light movement),
        not true basal metabolic rate. For the current date, all calorie and
        duration fields are a partial-day accumulator (elapsed hours so far),
        not a full-day total.

        distance_meters gets distance_miles (statute) or distance_km (metric).

        Body battery: body_battery_at_wake and body_battery_during_sleep (the
        overnight gain) beside the day's highest, lowest and current, with
        Garmin's band and feedback. Stress: time and share of the day at each
        level (stress_rest/low/medium/high/activity_seconds and _percent).
        latest_spo2_percent and latest_respiration_brpm come with their reading
        times (_gmt/_local).

        Args:
            date: Date in YYYY-MM-DD format
        """
        try:
            stats = get_client().get_stats(date)
            if not stats:
                return f"No stats found for {date}"

            # Curate to essential fields only
            summary = {
                "date": stats.get('calendarDate'),

                # Activity
                "total_steps": stats.get('totalSteps'),
                "daily_step_goal": stats.get('dailyStepGoal'),
                "distance_meters": stats.get('totalDistanceMeters'),
                "floors_ascended": round(stats['floorsAscended'], 1) if stats.get('floorsAscended') is not None else None,
                "floors_descended": round(stats['floorsDescended'], 1) if stats.get('floorsDescended') is not None else None,

                # Calories
                "total_calories": stats.get('totalKilocalories'),
                "active_calories": stats.get('activeKilocalories'),
                "bmr_calories": stats.get('bmrKilocalories'),

                # Activity duration
                "highly_active_seconds": stats.get('highlyActiveSeconds'),
                "active_seconds": stats.get('activeSeconds'),
                "sedentary_seconds": stats.get('sedentarySeconds'),
                "sleeping_seconds": stats.get('sleepingSeconds'),

                # Intensity minutes
                "moderate_intensity_minutes": stats.get('moderateIntensityMinutes'),
                "vigorous_intensity_minutes": stats.get('vigorousIntensityMinutes'),
                "intensity_minutes_goal": stats.get('intensityMinutesGoal'),

                # Heart rate
                "min_heart_rate_bpm": stats.get('minHeartRate'),
                "max_heart_rate_bpm": stats.get('maxHeartRate'),
                "resting_heart_rate_bpm": stats.get('restingHeartRate'),
                "last_7_days_avg_resting_hr": stats.get('lastSevenDaysAvgRestingHeartRate'),

                # Stress
                "avg_stress_level": stats.get('averageStressLevel'),
                "max_stress_level": stats.get('maxStressLevel'),
                "stress_qualifier": stats.get('stressQualifier'),

                # Body Battery
                "body_battery_charged": stats.get('bodyBatteryChargedValue'),
                "body_battery_drained": stats.get('bodyBatteryDrainedValue'),
                "body_battery_highest": stats.get('bodyBatteryHighestValue'),
                "body_battery_lowest": stats.get('bodyBatteryLowestValue'),
                "body_battery_current": stats.get('bodyBatteryMostRecentValue'),
                # FORK: these and the stress levels below are left out of
                # upstream's summary, though Garmin sends them.
                "body_battery_at_wake": stats.get('bodyBatteryAtWakeTime'),
                "body_battery_during_sleep": stats.get('bodyBatteryDuringSleep'),
                "body_battery_band": (stats.get('bodyBatteryDynamicFeedbackEvent') or {}).get('bodyBatteryLevel'),
                "body_battery_feedback": (stats.get('bodyBatteryDynamicFeedbackEvent') or {}).get('feedbackLongType'),

                # SpO2
                "avg_spo2_percent": stats.get('averageSpo2'),
                "lowest_spo2_percent": stats.get('lowestSpo2'),

                # Respiration
                "avg_waking_respiration": stats.get('avgWakingRespirationValue'),
                "highest_respiration": stats.get('highestRespirationValue'),
                "lowest_respiration": stats.get('lowestRespirationValue'),
                "latest_respiration_brpm": stats.get('latestRespirationValue'),
                "latest_spo2_percent": stats.get('latestSpo2'),

                # Heart rate: the day's lowest and highest two-minute averages
                "min_avg_heart_rate_bpm": stats.get('minAvgHeartRate'),
                "max_avg_heart_rate_bpm": stats.get('maxAvgHeartRate'),

                # Floors, as height
                "floors_ascended_meters": stats.get('floorsAscendedInMeters'),
                "floors_descended_meters": stats.get('floorsDescendedInMeters'),

                # Calories left against the day's goal
                "remaining_calories": stats.get('remainingKilocalories'),
                "net_calorie_goal": stats.get('netCalorieGoal'),
            }
            for level in ("rest", "low", "medium", "high", "activity"):
                summary[f"stress_{level}_seconds"] = stats.get(f"{level}StressDuration")
                summary[f"stress_{level}_percent"] = stats.get(f"{level}StressPercentage")
            # The latest readings' times: Garmin pairs the SpO2 one with its
            # local time; the respiration one is GMT alone, read at the day's offset.
            day_offset = offset_from_pair(
                stats.get('wellnessStartTimeGmt'), stats.get('wellnessStartTimeLocal')
            )
            put_times(summary, "latest_spo2_time", stats.get('latestSpo2ReadingTimeGmt'),
                      stats.get('latestSpo2ReadingTimeLocal'))
            # On a day the clocks change, the profile zone places it instead.
            zone, change = _day_zone(get_client(), day_offset,
                                     stats.get('wellnessStartTimeGmt'), stats.get('wellnessEndTimeGmt'))
            if put_times(summary, "latest_respiration_time", stats.get('latestRespirationTimeGMT'),
                         offset=None if change else day_offset, zone=zone if change else None):
                summary["local_time_zone"] = zone

            # Remove None values for cleaner output
            summary = {k: v for k, v in summary.items() if v is not None}

            return json.dumps(
                add_account_units(summary, account_unit_system(get_client())), indent=2
            )
        except Exception as e:
            return f"Error retrieving stats: {str(e)}"

    @app.tool()
    async def get_stats_range(start_date: str, end_date: str) -> str:
        """Get lightweight per-day calorie and step totals for a date range.

        Returns total/active/resting calories and steps for each day between
        start_date and end_date, inclusive, instead of the full get_stats
        payload per day. Use this for multi-day analysis (e.g. comparing
        measured intake/expenditure against Garmin's calorie model) instead
        of calling get_stats once per day.

        resting_calories is Garmin's bmrKilocalories field -- per Garmin's
        own documentation this is RMR (BMR plus sedentary-to-light movement),
        not true basal metabolic rate.

        is_partial is true for the current date, whose accumulator only
        covers elapsed hours so far -- treating it as a full day will
        overstate a mean. Days with no device data (e.g. before the account
        existed, or future dates within the range) return has_data: false
        and null values rather than zeros, so a missing day never silently
        enters an average as zero.

        Each day also has step_goal and distance_meters (with distance_miles
        or distance_km in the account's units).

        Maximum range: 28 days per call (Garmin's own limit for this endpoint).

        Args:
            start_date: Start date in YYYY-MM-DD format
            end_date: End date in YYYY-MM-DD format
        """
        MAX_DAYS = 28
        try:
            start = datetime.date.fromisoformat(start_date)
            end = datetime.date.fromisoformat(end_date)
        except ValueError as e:
            return f"Invalid date format: {e}. Use YYYY-MM-DD."

        days_requested = (end - start).days + 1
        if days_requested < 1:
            return "end_date must be on or after start_date."
        if days_requested > MAX_DAYS:
            return f"Date range too large ({days_requested} days). Maximum is {MAX_DAYS} days."

        url = f"/usersummary-service/stats/daily/{start_date}/{end_date}"
        try:
            calories_resp = garmin_client.connectapi(url, params={"statsType": "CALORIES"})
            steps_resp = garmin_client.connectapi(url, params={"statsType": "STEPS"})
        except Exception as e:
            return f"Error retrieving stats range: {str(e)}"

        calories_by_date = {
            entry.get("calendarDate"): entry.get("values") or {}
            for entry in (calories_resp or {}).get("values") or []
        }
        steps_by_date = {
            entry.get("calendarDate"): entry.get("values") or {}
            for entry in (steps_resp or {}).get("values") or []
        }

        # The athlete's today, not the server's (UTC on Railway).
        today = local_today(get_client()).isoformat()
        daily = []
        current = start
        while current <= end:
            date_str = current.isoformat()
            cal = calories_by_date.get(date_str)
            steps = steps_by_date.get(date_str)
            daily.append({
                "date": date_str,
                "total_calories": (cal or {}).get("totalCalories"),
                "active_calories": (cal or {}).get("activeCalories"),
                "resting_calories": (cal or {}).get("restingCalories"),
                "steps": (steps or {}).get("totalSteps"),
                "step_goal": (steps or {}).get("stepGoal"),
                "distance_meters": (steps or {}).get("totalDistance"),
                "has_data": cal is not None or steps is not None,
                "is_partial": date_str == today,
            })
            current += datetime.timedelta(days=1)

        if not any(d["has_data"] for d in daily):
            return f"No stats found between {start_date} and {end_date}."

        # distance_meters gets distance_miles (statute) or distance_km (metric).
        return json.dumps(add_account_units({
            "start_date": start_date,
            "end_date": end_date,
            "days": daily,
        }, account_unit_system(garmin_client)), indent=2)

    @app.tool()
    async def get_energy_balance(start_date: str, end_date: str) -> str:
        """Estimate a composition-derived TDEE from logged intake, Garmin's
        claimed expenditure, and body-composition change over a date range.

        Combines three signals Garmin exposes separately -- mean logged intake
        (nutrition log), mean claimed expenditure (Garmin's total_calories from
        daily stats), and a body-composition trend (weight and body-fat % from
        smart-scale readings) -- into composition_derived_tdee, an estimate
        independent of Garmin's calorie model:
        composition_derived_tdee = mean_intake + implied_deficit, where
        implied_deficit comes from the fitted rate of fat and fat-free mass
        change, using the standard energy-density approximations
        7700 kcal/kg fat and 1800 kcal/kg fat-free mass. These are body
        composition literature estimates, not Garmin-provided or measured
        values -- treat the result as a rough estimate, not a lab measurement.
        difference_kcal_per_day (Garmin's claim minus this estimate) has at
        least two explanations -- Garmin overestimating expenditure, or
        under-logged intake, which is common -- and this tool cannot
        distinguish between them.

        The body-composition trend is fit by least-squares regression across
        every qualifying scale reading in range, not just the first and last --
        an endpoint-to-endpoint difference is fully determined by two
        individual measurements and inherits all of their noise (a 0.5%
        body-fat wobble, well within normal scale repeatability, can swing a
        two-point estimate by over a hundred kcal/day). weight_change_kg,
        fat_mass_change_kg, and lean_mass_change_kg in body_composition are
        all fitted values (the fitted line's value at the last reading's day
        offset minus its value at the first), not raw differences between the
        observed_first_*/observed_last_* fields, which are the actual
        readings for reference/sanity-checking, not what the change figures
        are computed from -- fitted_first_weight_kg/fitted_last_weight_kg are
        also included so fitted_last_weight_kg - fitted_first_weight_kg can be
        checked against weight_change_kg directly.

        implied_deficit_kcal_per_day is the slope of a single regression: for
        each reading, compute -(fat_kg * 7700 + lean_kg * 1800) where
        lean_kg = weight_kg - fat_kg, then fit that value against day offset.
        This is mathematically identical to combining separately-fit fat and
        lean slopes, but its standard error -- implied_deficit_uncertainty_kcal_per_day,
        returned whenever more than 2 readings are used -- is that single
        fit's own residual standard error, which is well-defined and
        reproducible from the raw readings alone (fat_kg and lean_kg are both
        derived from the same weight/body-fat pair per reading, so treating
        their separately-fit slopes' errors as independent and combining them
        after the fact, instead of fitting the combined series directly,
        would not be reproducible from outside without also knowing that
        assumption). Treat a deficit within roughly one standard error of
        zero as indistinguishable from no change.

        Below a minimum span, or when most of the fit's statistical leverage
        sits in one tight cluster of readings taken within about 48 hours of
        each other, the fitted trend is not reliable even with 3+ readings --
        a close, low-noise pair inside that cluster makes the fit look
        precise while the slope is still mostly an extrapolation from that
        cluster to wherever the other reading(s) fall. When this gate fails,
        body_composition is still returned (it's just the fitted line, always
        checkable against the observed readings) but derived is omitted and
        gate_note explains which condition failed. Prefer windows of 3+ weeks
        with several readings spread across them, not clustered at one end.

        Short windows are also dominated by water/glycogen shifts (which
        carry little caloric weight, unlike true lean tissue), which biases
        the fat-free-mass term; see assumptions.note.

        Exclusions applied automatically:
        - Intake: the current (partial) day, future days, and days with no
          logged food (item_count 0) are excluded from the mean, not counted
          as zero. Days with a low but nonzero item_count remain included (excluding them requires judgment this
          tool doesn't make unilaterally) but are called out in
          low_item_count_dates so low-confidence days are visible rather than
          silently blended into the mean. A window with many such days (or
          many item_count-0 days) biases composition_derived_tdee downward --
          check days_excluded_unlogged and low_item_count_dates before
          comparing two windows against each other.
        - Expenditure: days with no device data, the current (partial) day,
          and future days are excluded from the mean. days_excluded includes
          days_excluded_future, which is also reported separately.
        - Body composition: only scale readings with both weight and body-fat
          percentage are used (skips weight-only manual entries).

        The current date is the athlete's, in the Garmin profile's time zone.

        Needs at least 2 qualifying body-composition readings to derive a
        trend, and to pass the span/leverage gate above to derive a TDEE from
        it. With 0 or 1 readings, returns the intake/expenditure means and
        whatever body composition data exists, but omits the derived TDEE.

        Maximum range: 61 days per call.

        Weight changes in kg get *_lb companions on a US account.

        Args:
            start_date: Start date in YYYY-MM-DD format
            end_date: End date in YYYY-MM-DD format
        """
        MAX_DAYS = 61
        FAT_KCAL_PER_KG = 7700
        LEAN_MASS_KCAL_PER_KG = 1800
        LOW_ITEM_COUNT_THRESHOLD = 3
        try:
            start = datetime.date.fromisoformat(start_date)
            end = datetime.date.fromisoformat(end_date)
        except ValueError as e:
            return f"Invalid date format: {e}. Use YYYY-MM-DD."

        days_requested = (end - start).days + 1
        if days_requested < 1:
            return "end_date must be on or after start_date."
        if days_requested > MAX_DAYS:
            return f"Date range too large ({days_requested} days). Maximum is {MAX_DAYS} days."

        try:
            intake_by_date = _fetch_daily_intake(garmin_client, start, end)
            expenditure_by_date = _fetch_daily_calories(garmin_client, start, end)
            body_comp = garmin_client.get_body_composition(start_date, end_date)
        except Exception as e:
            return f"Error retrieving energy balance data: {str(e)}"

        # The athlete's today, not the server's (UTC on Railway).
        today_date = local_today(get_client())
        today = today_date.isoformat()

        logged_days = [
            (date_str, v["calories"]) for date_str, v in intake_by_date.items()
            if date_str < today and v.get("item_count", 0) > 0 and v.get("calories") is not None
        ]
        intake_days_included = len(logged_days)
        mean_intake = (
            sum(c for _, c in logged_days) / intake_days_included if intake_days_included else None
        )
        low_item_count_dates = sorted(
            date_str for date_str, v in intake_by_date.items()
            if date_str < today and 0 < v.get("item_count", 0) < LOW_ITEM_COUNT_THRESHOLD
        )
        partial_intake_days = int(start <= today_date <= end)
        future_days = max(0, (end - max(start, today_date + datetime.timedelta(days=1))).days + 1)

        expenditure_values = [
            v["totalCalories"] for date_str, v in expenditure_by_date.items()
            if date_str < today and v.get("totalCalories") is not None
        ]
        expenditure_days_included = len(expenditure_values)
        mean_expenditure = (
            sum(expenditure_values) / expenditure_days_included if expenditure_days_included else None
        )

        # Only readings with both weight and body fat % are usable.
        readings = []
        for entry in (body_comp or {}).get("dateWeightList") or []:
            date_str = entry.get("calendarDate")
            weight_g = entry.get("weight")
            body_fat_pct = entry.get("bodyFat")
            if date_str and weight_g is not None and body_fat_pct is not None:
                readings.append((date_str, weight_g, body_fat_pct))
        readings.sort(key=lambda r: r[0])

        result: Dict[str, Any] = {
            "start_date": start_date,
            "end_date": end_date,
            "days_requested": days_requested,
            "intake": {
                "mean_calories_per_day": round(mean_intake, 1) if mean_intake is not None else None,
                "days_included": intake_days_included,
                "days_excluded_unlogged": days_requested - intake_days_included - partial_intake_days - future_days,
                "days_excluded_partial": partial_intake_days,
                "days_excluded_future": future_days,
                "low_item_count_dates": low_item_count_dates,
            },
            "expenditure_garmin": {
                "mean_total_calories_per_day": round(mean_expenditure, 1) if mean_expenditure is not None else None,
                "days_included": expenditure_days_included,
                "days_excluded": days_requested - expenditure_days_included,
                "days_excluded_future": future_days,
            },
        }

        if len(readings) >= 2:
            first_date = readings[0][0]
            last_date = readings[-1][0]
            day_zero = datetime.date.fromisoformat(first_date)
            xs = [(datetime.date.fromisoformat(d) - day_zero).days for d, _, _ in readings]
            observed_weight_kg = [w / 1000 for _, w, _ in readings]
            observed_body_fat_pct = [bf for _, _, bf in readings]
            fat_kg_series = [w * bf / 100 for w, bf in zip(observed_weight_kg, observed_body_fat_pct)]
            span_days = xs[-1] - xs[0]

            weight_fit = _linear_fit(xs, observed_weight_kg)
            fat_fit = _linear_fit(xs, fat_kg_series)

            result["body_composition"] = {
                "readings_used": len(readings),
                "first_reading_date": first_date,
                "last_reading_date": last_date,
                "days_between_readings": span_days,
                "observed_first_weight_kg": round(observed_weight_kg[0], 2),
                "observed_last_weight_kg": round(observed_weight_kg[-1], 2),
                "observed_first_body_fat_percent": observed_body_fat_pct[0],
                "observed_last_body_fat_percent": observed_body_fat_pct[-1],
            }

            gate_failure = _body_comp_gate_failure(xs)

            if weight_fit and fat_fit and span_days >= 1:
                fat_change_kg = fat_fit["slope"] * span_days
                weight_change_kg = weight_fit["slope"] * span_days
                lean_change_kg = weight_change_kg - fat_change_kg
                result["body_composition"].update({
                    "fitted_first_weight_kg": round(weight_fit["intercept"] + weight_fit["slope"] * xs[0], 2),
                    "fitted_last_weight_kg": round(weight_fit["intercept"] + weight_fit["slope"] * xs[-1], 2),
                    "weight_change_kg": round(weight_change_kg, 2),
                    "fat_mass_change_kg": round(fat_change_kg, 3),
                    "lean_mass_change_kg": round(lean_change_kg, 3),
                })

                if gate_failure:
                    result["gate_note"] = f"Derived TDEE suppressed: {gate_failure}"
                elif mean_intake is not None:
                    # implied_deficit is the slope of a single regression of the
                    # per-reading implied-deficit value against day offset --
                    # not two slopes combined after the fact -- so its standard
                    # error is that one fit's own residual SE, not an assumed-
                    # independent combination of two correlated fits' errors
                    # (fat_kg and lean_kg are both derived from the same
                    # weight/body-fat pair per reading, so they are not
                    # independent).
                    deficit_series = [
                        -(fat_kg * FAT_KCAL_PER_KG + (w - fat_kg) * LEAN_MASS_KCAL_PER_KG)
                        for w, fat_kg in zip(observed_weight_kg, fat_kg_series)
                    ]
                    deficit_fit = _linear_fit(xs, deficit_series)
                    implied_deficit = deficit_fit["slope"]
                    measured_tdee = mean_intake + implied_deficit

                    derived: Dict[str, Any] = {
                        "implied_deficit_kcal_per_day": round(implied_deficit, 1),
                        "implied_deficit_uncertainty_kcal_per_day": (
                            round(deficit_fit["se_slope"], 1) if deficit_fit["se_slope"] is not None else None
                        ),
                        "composition_derived_tdee_kcal_per_day": round(measured_tdee, 1),
                        "garmin_tdee_kcal_per_day": (
                            round(mean_expenditure, 1) if mean_expenditure is not None else None
                        ),
                        "difference_kcal_per_day": (
                            round(mean_expenditure - measured_tdee, 1)
                            if mean_expenditure is not None else None
                        ),
                    }
                    if deficit_fit["se_slope"] is None:
                        derived["uncertainty_note"] = (
                            "Only 2 readings -- no residual variance to estimate uncertainty from. "
                            "More readings in range would let this be quantified."
                        )

                    derived["note"] = (
                        "composition_derived_tdee is a model estimate, not ground truth. "
                        "difference_kcal_per_day is not attributable to Garmin's model or to "
                        "under-logged intake without independent validation of either. A window "
                        "with a high days_excluded_unlogged count biases this estimate downward, "
                        "since under-logged days pull down the intake mean it's built from."
                    )
                    result["derived"] = derived
                    result["assumptions"] = {
                        "fat_kcal_per_kg": FAT_KCAL_PER_KG,
                        "lean_mass_kcal_per_kg": LEAN_MASS_KCAL_PER_KG,
                        "note": "Standard energy-density approximations from body-composition "
                                "literature, not Garmin-provided or measured constants. Fat-free "
                                "mass change over short windows is often water/glycogen rather than "
                                "structural tissue, which carries little caloric weight -- this "
                                "biases lean_mass_kcal_per_kg high for short windows.",
                    }
                else:
                    result["derived_note"] = (
                        "Body composition trend fit but no qualifying intake days to derive a TDEE from."
                    )
            else:
                result["derived_note"] = (
                    "Body composition readings found but a trend could not be fit "
                    "(readings span zero days)."
                )
        elif readings:
            result["body_composition_note"] = (
                f"Only 1 qualifying body-composition reading (weight + body fat %) in range, "
                f"on {readings[0][0]}. Need at least 2 to fit a trend."
            )
        else:
            result["body_composition_note"] = (
                "No body-composition readings with both weight and body fat % in range."
            )

        if intake_days_included == 0 and expenditure_days_included == 0 and not readings:
            return f"No usable data found between {start_date} and {end_date}."

        return json.dumps(add_account_units(result, account_unit_system(garmin_client)), indent=2)

    @app.tool()
    async def get_user_summary(date: str) -> str:
        """Get user summary data (compatible with garminconnect-ha)

        totalDistanceMeters gets totalDistanceMiles (statute) or totalDistanceKm;
        floorsAscendedInMeters/floorsDescendedInMeters get *Feet (statute).

        Times: Garmin's keys are kept, and its time text is given its zone in
        place: *Gmt/*GMT values end in Z and *Local values carry their UTC
        offset (e.g. latestSpo2ReadingTimeLocal 2026-10-28T05:59:00-04:00).
        Beside each GMT time Garmin sends alone the tool adds a *Local with its
        offset (lastSyncTimestampLocal, latestRespirationTimeLocal,
        bodyBatteryDynamicFeedbackEvent.eventTimestampLocal,
        bodyBatteryActivityEventList[].eventStartTimeLocal / eventUpdateTimeLocal,
        each event at its own timezoneOffset), and utcOffsetHours, the day's offset
        from Garmin's wellnessStartTimeGmt/wellnessStartTimeLocal pair.
        On a day the clocks change (daylight saving), each time without its
        own offset is placed by the profile's time zone, and
        utcOffsetHoursAfterChange and clockChangeGmt say when the second
        offset took over.

        Args:
            date: Date in YYYY-MM-DD format
        """
        try:
            summary = get_client().get_user_summary(date)
            if not summary:
                return f"No user summary found for {date}"

            return json.dumps(
                add_account_units(_label_daily_summary(summary, get_client()), account_unit_system(get_client())),
                indent=2,
            )
        except Exception as e:
            return f"Error retrieving user summary: {str(e)}"

    @app.tool()
    async def get_body_composition(start_date: str, end_date: Optional[str] = None) -> str:
        """Get body composition data for a single date or date range

        Each weigh-in also gets measuredAtGmt and measuredAtLocal (ISO). Garmin's
        `date` is a local pseudo-epoch (the wall clock written as UTC) and
        `timestampGMT` a real epoch; weights are grams.

        weight, boneMass and muscleMass are grams; a US account also gets
        weightLb, boneMassLb and muscleMassLb.

        Args:
            start_date: Date in YYYY-MM-DD format or start date if end_date provided
            end_date: Optional end date in YYYY-MM-DD format for date range
        """
        try:
            if end_date:
                composition = get_client().get_body_composition(start_date, end_date)
                if not composition:
                    return f"No body composition data found between {start_date} and {end_date}"
            else:
                composition = get_client().get_body_composition(start_date)
                if not composition:
                    return f"No body composition data found for {start_date}"

            return json.dumps(
                _label_body_composition(composition, account_unit_system(get_client())), indent=2
            )
        except Exception as e:
            return f"Error retrieving body composition data: {str(e)}"

    @app.tool()
    async def get_stats_and_body(date: str) -> str:
        """Get stats and body composition data

        Distance and floor heights get account-unit companions as in
        get_user_summary; weight, boneMass and muscleMass are grams and get *Lb on
        a US account.

        Times: Garmin's keys are kept, and its time text is given its zone in
        place: *Gmt/*GMT values end in Z and *Local values carry their UTC
        offset (e.g. latestSpo2ReadingTimeLocal 2026-10-28T05:59:00-04:00).
        Beside each GMT time Garmin sends alone the tool adds a *Local with its
        offset (lastSyncTimestampLocal, latestRespirationTimeLocal,
        bodyBatteryDynamicFeedbackEvent.eventTimestampLocal,
        bodyBatteryActivityEventList[].eventStartTimeLocal / eventUpdateTimeLocal,
        each event at its own timezoneOffset), and utcOffsetHours, the day's offset
        from Garmin's wellnessStartTimeGmt/wellnessStartTimeLocal pair.
        On a day the clocks change (daylight saving), each time without its
        own offset is placed by the profile's time zone, and
        utcOffsetHoursAfterChange and clockChangeGmt say when the second
        offset took over.

        Args:
            date: Date in YYYY-MM-DD format
        """
        try:
            data = get_client().get_stats_and_body(date)
            if not data:
                return f"No stats and body composition data found for {date}"

            unit_system = account_unit_system(get_client())
            add_gram_masses(data, _GRAM_MASS_KEYS, unit_system)
            _label_daily_summary(data, get_client())
            return json.dumps(add_account_units(data, unit_system), indent=2)
        except Exception as e:
            return f"Error retrieving stats and body composition data: {str(e)}"

    @app.tool()
    async def get_steps_data(date: str) -> str:
        """Get detailed steps data with 15-minute intervals

        Note: This returns full interval data (~14KB). For a compact summary,
        use get_stats() which includes total_steps.

        Buckets are Garmin's, with startGMT/endGMT in GMT (ending in Z);
        startLocal/endLocal are added in the Garmin profile's time zone
        (localTimeZone).

        Args:
            date: Date in YYYY-MM-DD format
        """
        try:
            steps_data = get_client().get_steps_data(date)
            if not steps_data:
                return f"No steps data found for {date}"

            return json.dumps(_label_steps(steps_data, get_client()), indent=2)
        except Exception as e:
            return f"Error retrieving steps data: {str(e)}"

    @app.tool()
    async def get_daily_steps(start_date: str, end_date: str) -> str:
        """Get steps data for a date range

        Each day's totalDistance (meters) gets totalDistanceMiles (statute) or
        totalDistanceKm (metric).

        Args:
            start_date: Start date in YYYY-MM-DD format
            end_date: End date in YYYY-MM-DD format
        """
        try:
            steps_data = get_client().get_daily_steps(start_date, end_date)
            if not steps_data:
                return f"No daily steps data found between {start_date} and {end_date}"

            return json.dumps(
                add_account_units(steps_data, account_unit_system(get_client())), indent=2
            )
        except Exception as e:
            return f"Error retrieving daily steps data: {str(e)}"

    @app.tool()
    async def get_training_readiness(date: str) -> str:
        """Get training readiness data with curated metrics

        Returns training readiness score and contributing factors.

        Each snapshot's time: timestamp_gmt, and timestamp_local with its UTC
        offset.

        Args:
            date: Date in YYYY-MM-DD format
        """
        try:
            readiness_list = _as_snapshot_list(garmin_client.get_training_readiness(date))
            if not readiness_list:
                return f"No training readiness data found for {date}"

            # Curate each readiness entry (usually 1-2 per day)
            curated = [_curate_training_readiness(r) for r in readiness_list]

            # Decimal hours get h:mm text: 10.2 h is 10:12.
            return json.dumps(add_account_units(curated, account_unit_system(garmin_client)), indent=2)
        except Exception as e:
            return f"Error retrieving training readiness data: {str(e)}"

    @app.tool()
    async def get_body_battery(
        start_date: str, end_date: str, raw: bool = False
    ) -> str:
        """Get body battery data with events

        Each day's level is a number (0-100): latest_level is the most recent
        reading, at latest_level_time_gmt/_local, with highest_level and
        lowest_level for the day. level_band is Garmin's word for the level
        ("HIGH"), not the number, with current_feedback, current_feedback_long
        and feedback_time_gmt/_local; end_of_day_* is Garmin's verdict on the
        day once it is over. start_time and end_time (_gmt/_local)
        are the span the day's readings cover; local times come from the
        day's own UTC offset, or the profile zone (named in local_time_zone)
        on a day the clocks change.

        Event times: start_time_gmt, and start_time_local from the event's own
        UTC offset (where the watch was).

        Args:
            start_date: Start date in YYYY-MM-DD format
            end_date: End date in YYYY-MM-DD format
            raw: Return Garmin's daily body battery report exactly as sent (keys,
                values and time text unchanged) instead of the curated summary,
                which leaves fields out. For checking what the summary omits.
        """
        try:
            battery_data = get_client().get_body_battery(start_date, end_date)
            if not battery_data:
                return f"No body battery data found between {start_date} and {end_date}"
            if raw:
                return json.dumps(battery_data, indent=2)

            # Curate each day's data
            curated = []
            for day in battery_data:
                entry = {
                    "date": day.get('date'),
                    "charged": day.get('charged'),
                    "drained": day.get('drained'),
                    **_battery_day_levels(day, get_client()),

                    # Curate activity events
                    "events": []
                }

                for event in (day.get('bodyBatteryActivityEvent') or []):
                    curated_event = {
                        "type": event.get('eventType'),
                        "body_battery_impact": event.get('bodyBatteryImpact'),
                        "feedback": event.get('shortFeedback'),
                    }
                    # FORK: upstream's "start_time" is Garmin's GMT value with
                    # the "Gmt" dropped, so a 2:37 PM run reads as 6:37 PM. Each
                    # event carries its own offset (timezoneOffset, ms).
                    offset = offset_from_ms(event.get('timezoneOffset'))
                    zone = None if offset else profile_time_zone(get_client())
                    if put_times(
                        curated_event, "start_time", event.get('eventStartTimeGmt'),
                        offset=offset, zone=zone,
                    ):
                        curated_event["local_time_zone"] = zone
                    duration = event.get('durationInMilliseconds')
                    if duration is not None:
                        curated_event['duration_minutes'] = round(duration / 60000, 1)
                    entry["events"].append(curated_event)

                curated.append(entry)

            return json.dumps(curated, indent=2)
        except Exception as e:
            return f"Error retrieving body battery data: {str(e)}"

    @app.tool()
    async def get_body_battery_events(date: str) -> str:
        """Get body battery events data

        Garmin's payload with its keys kept, plus event.eventStartTimeLocal and
        event.utcOffsetHours from the event's own offset. eventStartTimeGmt is
        GMT and ends in Z, and the stress/body-battery arrays are [UTC epoch ms,
        ...] pairs: add utcOffsetHours for local time.

        Args:
            date: Date in YYYY-MM-DD format
        """
        try:
            events = get_client().get_body_battery_events(date)
            if not events:
                return f"No body battery events found for {date}"

            return json.dumps(_label_body_battery_events(events), indent=2)
        except Exception as e:
            return f"Error retrieving body battery events: {str(e)}"

    @app.tool()
    async def get_blood_pressure(start_date: str, end_date: str) -> str:
        """Get blood pressure data

        Garmin's payload with its keys kept. Its time text names its zone:
        measurementTimestampGMT ends in Z, and measurementTimestampLocal carries
        its offset (from its GMT partner, else the profile zone).

        Args:
            start_date: Start date in YYYY-MM-DD format
            end_date: End date in YYYY-MM-DD format
        """
        try:
            bp_data = get_client().get_blood_pressure(start_date, end_date)
            if not bp_data:
                return f"No blood pressure data found between {start_date} and {end_date}"

            client = get_client()
            return json.dumps(
                zone_garmin_times(bp_data, None, profile_time_zone(client)), indent=2
            )
        except Exception as e:
            return f"Error retrieving blood pressure data: {str(e)}"

    @app.tool()
    async def get_floors(date: str) -> str:
        """Get floors climbed data

        floorValuesArray times are GMT and end in Z; add utcOffsetHours (the
        day's own offset) for local time.
        On a day the clocks change (daylight saving), utcOffsetHours is the
        offset the day opened with; from clockChangeGmt on, add
        utcOffsetHoursAfterChange instead.

        Args:
            date: Date in YYYY-MM-DD format
        """
        try:
            floors_data = get_client().get_floors(date)
            if not floors_data:
                return f"No floors data found for {date}"

            return json.dumps(_label_day_series(floors_data, get_client()), indent=2)
        except Exception as e:
            return f"Error retrieving floors data: {str(e)}"

    @app.tool()
    async def get_rhr_day(date: str) -> str:
        """Get resting heart rate data

        Args:
            date: Date in YYYY-MM-DD format
        """
        try:
            rhr_data = get_client().get_rhr_day(date)
            if not rhr_data:
                return f"No resting heart rate data found for {date}"

            return json.dumps(rhr_data, indent=2)
        except Exception as e:
            return f"Error retrieving resting heart rate data: {str(e)}"

    @app.tool()
    async def get_heart_rates(date: str) -> str:
        """Get full heart rate time-series data

        Note: This returns detailed 2-minute interval data (~25KB).
        For a compact summary, use get_heart_rates_summary().

        heartRateValues timestamps are UTC epoch milliseconds; add utcOffsetHours
        (the day's own offset) for local time.
        On a day the clocks change (daylight saving), utcOffsetHours is the
        offset the day opened with; from clockChangeGmt on, add
        utcOffsetHoursAfterChange instead.

        Garmin's start/end text is given its zone in place (*GMT ends in Z,
        *Local carries its offset).

        Args:
            date: Date in YYYY-MM-DD format
        """
        try:
            hr_data = get_client().get_heart_rates(date)
            if not hr_data:
                return f"No heart rate data found for {date}"

            return json.dumps(_label_day_series(hr_data, get_client()), indent=2)
        except Exception as e:
            return f"Error retrieving heart rate data: {str(e)}"

    @app.tool()
    async def get_heart_rates_summary(date: str) -> str:
        """Get heart rate summary with essential metrics (lightweight version)

        Returns a compact summary (~500 bytes) instead of full time-series data (~25KB).
        Ideal for daily health checkups and LLM integrations.

        Args:
            date: Date in YYYY-MM-DD format
        """
        try:
            hr_data = get_client().get_heart_rates(date)
            if not hr_data:
                return f"No heart rate data found for {date}"

            summary = {
                "date": hr_data.get('calendarDate'),
                "max_heart_rate_bpm": hr_data.get('maxHeartRate'),
                "min_heart_rate_bpm": hr_data.get('minHeartRate'),
                "resting_heart_rate_bpm": hr_data.get('restingHeartRate'),
                "last_7_days_avg_resting_hr": hr_data.get('lastSevenDaysAvgRestingHeartRate'),
            }

            # Calculate average from time-series if available
            hr_values = hr_data.get('heartRateValues', [])
            if hr_values:
                valid_values = [
                    sample[1]
                    for sample in hr_values
                    if (
                        isinstance(sample, (list, tuple))
                        and len(sample) > 1
                        and isinstance(sample[1], (int, float))
                        and not isinstance(sample[1], bool)
                        and sample[1] > 0
                    )
                ]
                if valid_values:
                    summary["avg_heart_rate_bpm"] = round(sum(valid_values) / len(valid_values), 1)
                    summary["data_points_count"] = len(valid_values)

            # Remove None values
            summary = {k: v for k, v in summary.items() if v is not None}

            return json.dumps(summary, indent=2)
        except Exception as e:
            return f"Error retrieving heart rate summary: {str(e)}"

    @app.tool()
    async def get_hydration_data(date: str) -> str:
        """Get hydration data

        Volumes are milliliters (*InML). When the Garmin profile's hydration unit
        is not milliliters, each also gets *InFlOz. The hydration unit is its own
        setting, separate from the measurement system. lastEntryTimestampLocal
        carries its UTC offset, from the Garmin profile's time zone (named in
        localTimeZone), since Garmin sends no GMT time beside it.

        Args:
            date: Date in YYYY-MM-DD format
        """
        try:
            hydration_data = get_client().get_hydration_data(date)
            if not hydration_data:
                return f"No hydration data found for {date}"

            return json.dumps(_label_hydration(hydration_data, get_client()), indent=2)
        except Exception as e:
            return f"Error retrieving hydration data: {str(e)}"

    @app.tool()
    async def get_sleep_data(date: str) -> str:
        """Get full sleep data with all details

        Note: This returns detailed sleep data (~50KB).
        For a compact summary, use get_sleep_summary().

        Garmin's payload with its keys kept, plus dailySleepDTO.sleepStartGmt/
        sleepStartLocal/sleepEndGmt/sleepEndLocal as ISO times and a top-level
        utcOffsetHours. Garmin's GMT time text ends in Z (sleepLevels[].startGMT,
        dailyNapDTOS[].napStartTimestampGMT, wellnessEpochSPO2DataDTOList[].
        epochTimestamp...). Garmin's *TimestampLocal epochs are the local wall clock
        written as if it were UTC, not real epochs; the *GMT epochs and series
        timestamps are UTC. On a night the profile zone's clocks change,
        utcOffsetHours is the offset the night began with, and
        utcOffsetHoursAfterChange, clockChangeGmt/clockChangeLocal and
        localTimeZone say when the second one took over.

        Args:
            date: Date in YYYY-MM-DD format
        """
        try:
            sleep_data = get_client().get_sleep_data(date)
            if not sleep_data:
                return f"No sleep data found for {date}"

            return json.dumps(_label_sleep_payload(sleep_data, get_client()), indent=2)
        except Exception as e:
            return f"Error retrieving sleep data: {str(e)}"

    @app.tool()
    async def get_sleep_summary(date: str) -> str:
        """Get sleep summary with only essential metrics (lightweight version)

        This endpoint returns a compact summary of sleep data (~1 KB) instead of
        the full granular data (~50KB). Ideal for daily health checkups and LLM integrations
        where the full time-series data would overwhelm the context window.

        Beside the score, stages, HRV and SpO2: sleep_need_minutes (Garmin's
        sleep need for the night, with its baseline and feedback) and
        next_sleep_need_minutes (tonight's); body_battery_change overnight;
        avg_sleep_heart_rate_bpm; respiration (avg/lowest/highest_respiration_brpm);
        breathing_disruption_severity; skin_temperature_deviation_celsius/
        _fahrenheit; Garmin's rating of each part of the score (deep_sleep_rating,
        stress_rating...) and its target: for each stage the night's share
        (deep_sleep_percent...) against *_target_range_percent and
        *_target_range_seconds, duration_target_range_seconds for total sleep,
        and stress/awake_count/restlessness_target_range; and naps.
        Sleep Coach: next_sleep_need_bedtime_start_clock/_end_clock is the
        recommended bedtime for tonight; sleep_alignment (ALIGNED, BEHIND...)
        with optimal_sleep_window_start/end_clock and the optimal and last
        sleep midpoint_clock. A *_clock value is a local time of day, "HH:MM",
        in the zone the night was slept in.

        Sleep window: sleep_start_gmt/sleep_end_gmt, and sleep_start_local/
        sleep_end_local with the night's own UTC offset. Each nap's start/end
        _gmt and _local use the nap's own offset.

        Args:
            date: Date in YYYY-MM-DD format
        """
        try:
            sleep_data = get_client().get_sleep_data(date)
            if not sleep_data:
                return f"No sleep summary found for {date}"

            summary = _extract_sleep_summary(sleep_data)

            # Decimal hours get h:mm text: 6.37 h is 6:22.
            return json.dumps(
                add_account_units(summary, account_unit_system(get_client())), indent=2
            )
        except Exception as e:
            return f"Error retrieving sleep summary: {str(e)}"

    @app.tool()
    async def get_sleep_summary_range(start_date: str, end_date: str) -> str:
        """Get lightweight sleep summaries for every night in a date range.

        Returns the same curated metrics as get_sleep_summary (sleep score, duration,
        sleep stages, HRV, resting HR, etc.) for each night between start_date and
        end_date, inclusive. Use this instead of calling get_sleep_summary once per
        night when analyzing sleep trends over weeks or months.

        Note: Garmin Connect does not expose a native range endpoint for sleep, so
        this makes one request per night internally. Recommended range: up to a
        few weeks for quick checks. Maximum: 90 nights per call.
        Empty nights are skipped; a failed request stops the range and returns
        an error identifying the failed date.

        Each night's sleep_start_gmt/_local and sleep_end_gmt/_local carry the
        night's own UTC offset.

        Args:
            start_date: Start date in YYYY-MM-DD format
            end_date: End date in YYYY-MM-DD format
        """
        MAX_DAYS = 90
        try:
            start = datetime.date.fromisoformat(start_date)
            end = datetime.date.fromisoformat(end_date)
        except ValueError as e:
            return f"Invalid date format: {e}. Use YYYY-MM-DD."

        days = (end - start).days + 1
        if days > MAX_DAYS:
            return f"Date range too large ({days} days). Maximum is {MAX_DAYS} days."
        if days < 1:
            return "end_date must be on or after start_date."

        nights = []
        current = start
        while current <= end:
            date_str = current.isoformat()
            try:
                sleep_data = garmin_client.get_sleep_data(date_str)
                if sleep_data:
                    entry = {"date": date_str}
                    entry.update(_extract_sleep_summary(sleep_data))
                    if len(entry) > 1:  # has more than just date
                        nights.append(entry)
            except Exception as e:
                return f"Error retrieving sleep data for {date_str}: {str(e)}"
            current += datetime.timedelta(days=1)

        if not nights:
            return f"No sleep data found between {start_date} and {end_date}."

        return json.dumps(add_account_units({
            "start_date": start_date,
            "end_date": end_date,
            "nights_requested": days,
            "nights_returned": len(nights),
            "nights": nights,
        }, account_unit_system(garmin_client)), indent=2)

    @app.tool()
    async def get_stress_data(date: str) -> str:
        """Get full stress time-series data

        Note: This returns detailed interval data (~35KB) including body battery.
        For a compact summary, use get_stress_summary().

        Series timestamps are UTC epoch milliseconds; add utcOffsetHours (the
        day's own offset, from Garmin's GMT/local pair) for local time.
        On a day the clocks change (daylight saving), utcOffsetHours is the
        offset the day opened with; from clockChangeGmt on, add
        utcOffsetHoursAfterChange instead.

        Garmin's start/end text is given its zone in place (*GMT ends in Z,
        *Local carries its offset).

        Args:
            date: Date in YYYY-MM-DD format
        """
        try:
            stress_data = get_client().get_stress_data(date)
            if not stress_data:
                return f"No stress data found for {date}"

            return json.dumps(_label_day_series(stress_data, get_client()), indent=2)
        except Exception as e:
            return f"Error retrieving stress data: {str(e)}"

    @app.tool()
    async def get_stress_summary(date: str) -> str:
        """Get stress summary with essential metrics (lightweight version)

        Returns a compact summary (~400 bytes) instead of full time-series data (~35KB).
        Ideal for daily health checkups and LLM integrations.

        Args:
            date: Date in YYYY-MM-DD format
        """
        try:
            stress_data = get_client().get_stress_data(date)
            if not stress_data:
                return f"No stress data found for {date}"

            summary = {
                "date": stress_data.get('calendarDate'),
                "max_stress_level": stress_data.get('maxStressLevel'),
                "avg_stress_level": stress_data.get('avgStressLevel'),
            }

            # Calculate stress distribution from time-series if available
            stress_values = stress_data.get('stressValuesArray', [])
            if stress_values:
                # Filter valid stress readings (exclude -1 and -2 which are gaps/activity);
                # 0 is a reading, the bottom of the rest band.
                valid_values = [
                    v[1] for v in stress_values
                    if isinstance(v[1], (int, float)) and not isinstance(v[1], bool) and v[1] >= 0
                ]
                rest_values = [v for v in valid_values if v < 26]
                low_values = [v for v in valid_values if 26 <= v < 51]
                medium_values = [v for v in valid_values if 51 <= v < 76]
                high_values = [v for v in valid_values if v >= 76]

                total = len(valid_values) if valid_values else 1
                summary["rest_percent"] = round(len(rest_values) / total * 100, 1)
                summary["low_stress_percent"] = round(len(low_values) / total * 100, 1)
                summary["medium_stress_percent"] = round(len(medium_values) / total * 100, 1)
                summary["high_stress_percent"] = round(len(high_values) / total * 100, 1)
                summary["data_points_count"] = len(valid_values)

            # Remove None values
            summary = {k: v for k, v in summary.items() if v is not None}

            return json.dumps(summary, indent=2)
        except Exception as e:
            return f"Error retrieving stress summary: {str(e)}"

    @app.tool()
    async def get_respiration_data(date: str) -> str:
        """Get full respiration time-series data

        Note: This returns detailed interval data (~20KB).
        For a compact summary, use get_respiration_summary().

        Series timestamps are UTC epoch milliseconds; add utcOffsetHours (the
        day's own offset) for local time.
        On a day the clocks change (daylight saving), utcOffsetHours is the
        offset the day opened with; from clockChangeGmt on, add
        utcOffsetHoursAfterChange instead.

        Garmin's start/end text is given its zone in place (*GMT ends in Z,
        *Local carries its offset).

        Args:
            date: Date in YYYY-MM-DD format
        """
        try:
            respiration_data = get_client().get_respiration_data(date)
            if not respiration_data:
                return f"No respiration data found for {date}"

            return json.dumps(_label_day_series(respiration_data, get_client()), indent=2)
        except Exception as e:
            return f"Error retrieving respiration data: {str(e)}"

    @app.tool()
    async def get_respiration_summary(date: str) -> str:
        """Get respiration summary with essential metrics (lightweight version)

        Returns a compact summary (~300 bytes) instead of full time-series data (~20KB).

        Args:
            date: Date in YYYY-MM-DD format
        """
        try:
            resp_data = get_client().get_respiration_data(date)
            if not resp_data:
                return f"No respiration data found for {date}"

            summary = {
                "date": resp_data.get('calendarDate'),
                "lowest_breaths_per_min": resp_data.get('lowestRespirationValue'),
                "highest_breaths_per_min": resp_data.get('highestRespirationValue'),
                "avg_waking_breaths_per_min": resp_data.get('avgWakingRespirationValue'),
                "avg_sleep_breaths_per_min": resp_data.get('avgSleepRespirationValue'),
            }

            # Remove None values
            summary = {k: v for k, v in summary.items() if v is not None}

            return json.dumps(summary, indent=2)
        except Exception as e:
            return f"Error retrieving respiration summary: {str(e)}"

    @app.tool()
    async def get_spo2_data(date: str) -> str:
        """Get SpO2 (blood oxygen) data

        latest_reading_time_gmt/_local are explicit; hourly_averages rows carry
        hour_start_gmt and hour_start_local (the day's own offset, else the
        profile zone named in local_time_zone).

        Args:
            date: Date in YYYY-MM-DD format
        """
        try:
            spo2_data = get_client().get_spo2_data(date)
            if not spo2_data:
                return f"No SpO2 data found for {date}"

            # Curate the response
            summary = {
                "date": spo2_data.get('calendarDate'),
                "avg_spo2_percent": spo2_data.get('averageSpO2'),
                "lowest_spo2_percent": spo2_data.get('lowestSpO2'),
                "latest_spo2_percent": spo2_data.get('latestSpO2'),
                "last_7_days_avg_spo2": spo2_data.get('lastSevenDaysAvgSpO2'),
                "avg_sleep_spo2_percent": spo2_data.get('avgSleepSpO2'),
            }

            # FORK: upstream's latest_reading_time is Garmin's local time with
            # no zone.
            put_times(
                summary, "latest_reading_time",
                spo2_data.get('latestSpO2TimestampGMT'),
                spo2_data.get('latestSpO2TimestampLocal'),
            )

            # Include hourly averages if available. FORK: Garmin sends bare
            # [GMT epoch ms, percent] pairs; each becomes a labelled row, local
            # time from the day's own offset (its GMT/local start pair).
            hourly = spo2_data.get('spO2HourlyAverages')
            if hourly:
                offset = _own_or(
                    offset_from_pair(
                        spo2_data.get('startTimestampGMT'), spo2_data.get('startTimestampLocal')
                    ),
                    offset_from_pair(
                        spo2_data.get('latestSpO2TimestampGMT'),
                        spo2_data.get('latestSpO2TimestampLocal'),
                    ),
                )
                zone = None if offset is not None else profile_time_zone(get_client())
                # On a day the clocks change, each hour by the profile zone.
                day_zone, change = _day_zone(get_client(), offset,
                                             spo2_data.get('startTimestampGMT'),
                                             spo2_data.get('endTimestampGMT'))
                if change:
                    offset, zone = None, day_zone
                rows = []
                for pair in hourly:
                    if not (isinstance(pair, (list, tuple)) and len(pair) >= 2):
                        continue
                    row: Dict[str, Any] = {}
                    if put_times(row, "hour_start", pair[0], offset=offset, zone=zone):
                        summary["local_time_zone"] = zone
                    row["avg_spo2_percent"] = pair[1]
                    rows.append(row)
                summary["hourly_averages"] = rows

            # Remove None values
            summary = {k: v for k, v in summary.items() if v is not None}

            return json.dumps(summary, indent=2)
        except Exception as e:
            return f"Error retrieving SpO2 data: {str(e)}"

    @app.tool()
    async def get_all_day_stress(date: str) -> str:
        """Get all-day stress data

        Series timestamps are UTC epoch milliseconds; add utcOffsetHours (the
        day's own offset) for local time.
        On a day the clocks change (daylight saving), utcOffsetHours is the
        offset the day opened with; from clockChangeGmt on, add
        utcOffsetHoursAfterChange instead.

        Garmin's start/end text is given its zone in place (*GMT ends in Z,
        *Local carries its offset).

        Args:
            date: Date in YYYY-MM-DD format
        """
        try:
            stress_data = get_client().get_all_day_stress(date)
            if not stress_data:
                return f"No all-day stress data found for {date}"

            return json.dumps(_label_day_series(stress_data, get_client()), indent=2)
        except Exception as e:
            return f"Error retrieving all-day stress data: {str(e)}"

    @app.tool()
    async def get_all_day_events(date: str) -> str:
        """Get daily wellness events data

        Garmin's GMT/Local pairs are given their zone in place: *GMT values end
        in Z and *Local values carry their UTC offset.

        Args:
            date: Date in YYYY-MM-DD format
        """
        try:
            events = get_client().get_all_day_events(date)
            if not events:
                return f"No daily wellness events found for {date}"

            return json.dumps(zone_garmin_times(events), indent=2)
        except Exception as e:
            return f"Error retrieving daily wellness events: {str(e)}"

    @app.tool()
    async def get_lifestyle_logging_data(date: str) -> str:
        """Get lifestyle logging data for a specific date

        Returns lifestyle logging data which allows users to track behaviors
        and their impact on health metrics.

        Args:
            date: Date in YYYY-MM-DD format
        """
        try:
            data = get_client().get_lifestyle_logging_data(date)
            if not data:
                return f"No lifestyle logging data found for {date}"

            return json.dumps(data, indent=2)
        except Exception as e:
            return f"Error retrieving lifestyle logging data: {str(e)}"

    @app.tool()
    async def get_weekly_steps(end_date: str, weeks: int = 4) -> str:
        """Get weekly step data aggregates

        Returns weekly step totals for the specified number of weeks ending at end_date.
        Garmin's "weeks" here are 7-day spans counted back from end_date, not
        calendar weeks: for end_date Thursday 2026-11-19 the latest runs from
        Friday 2026-11-13 (week_start) to Thursday 2026-11-19 (week_end).

        Distances in meters get *_miles (statute) or *_km (metric) companions.

        Args:
            end_date: End date in YYYY-MM-DD format
            weeks: Number of weeks to fetch (default 4, max 52)
        """
        try:
            weeks = min(weeks, 52)  # Cap at 52 weeks
            weekly_data = get_client().get_weekly_steps(end_date, weeks)
            if not weekly_data:
                return f"No weekly steps data found for {weeks} weeks ending {end_date}"

            # Curate the weekly steps data (API returns a list with nested 'values')
            curated_weeks = []
            for week in weekly_data:
                values = week.get("values", {})
                week_entry = {
                    "week_start": week.get("calendarDate"),
                    "week_end": _week_end(week.get("calendarDate")),
                    "total_steps": values.get("totalSteps"),
                    "average_steps": values.get("averageSteps"),
                    "total_distance_meters": values.get("totalDistance"),
                    "average_distance_meters": values.get("averageDistance"),
                    "days_with_data": values.get("wellnessDataDaysCount"),
                }
                # Remove None values
                week_entry = {k: v for k, v in week_entry.items() if v is not None}
                curated_weeks.append(week_entry)

            # Sort by date (most recent first)
            curated_weeks.sort(key=lambda x: x.get("week_start") or "", reverse=True)

            return json.dumps(
                add_account_units(
                    {
                        "end_date": end_date,
                        "weeks_requested": weeks,
                        "weeks_returned": len(curated_weeks),
                        "weekly_data": curated_weeks,
                    },
                    account_unit_system(get_client()),
                ),
                indent=2,
            )
        except Exception as e:
            return f"Error retrieving weekly steps data: {str(e)}"

    @app.tool()
    async def get_weekly_stress(end_date: str, weeks: int = 4) -> str:
        """Get weekly stress data aggregates

        Returns weekly stress values for the specified number of weeks ending at end_date.
        Garmin's "weeks" here are 7-day spans counted back from end_date, not
        calendar weeks: for end_date Thursday 2026-11-19 the latest runs from
        Friday 2026-11-13 (week_start) to Thursday 2026-11-19 (week_end).

        Args:
            end_date: End date in YYYY-MM-DD format
            weeks: Number of weeks to fetch (default 4, max 52)
        """
        try:
            weeks = min(weeks, 52)  # Cap at 52 weeks
            weekly_data = get_client().get_weekly_stress(end_date, weeks)
            if not weekly_data:
                return f"No weekly stress data found for {weeks} weeks ending {end_date}"

            # Curate the weekly stress data (API returns a list)
            curated_weeks = []
            for week in weekly_data:
                week_entry = {
                    "week_start": week.get("calendarDate"),
                    "week_end": _week_end(week.get("calendarDate")),
                    "stress_value": week.get("value"),
                }
                # Remove None values
                week_entry = {k: v for k, v in week_entry.items() if v is not None}
                curated_weeks.append(week_entry)

            # Sort by date (most recent first)
            curated_weeks.sort(key=lambda x: x.get("week_start") or "", reverse=True)

            return json.dumps(
                {
                    "end_date": end_date,
                    "weeks_requested": weeks,
                    "weeks_returned": len(curated_weeks),
                    "weekly_data": curated_weeks,
                },
                indent=2,
            )
        except Exception as e:
            return f"Error retrieving weekly stress data: {str(e)}"

    @app.tool()
    async def get_weekly_intensity_minutes(end_date: str, weeks: int = 4) -> str:
        """Get weekly intensity minutes data aggregates

        Returns weekly intensity minutes (moderate and vigorous) for the specified
        number of weeks ending at end_date. total_minutes counts each vigorous
        minute twice (moderate + 2 x vigorous), as Garmin does, so it is the
        figure to compare against weekly_goal; moderate_minutes and
        vigorous_minutes are the raw, unweighted minutes.

        Unlike weekly steps and stress, these are calendar weeks, the weeks
        Garmin Connect counts the weekly goal over (week_start to week_end).
        The week holding end_date is usually unfinished: it is marked
        partial, with days_counted, so its total is not read against a full
        week's goal.

        Args:
            end_date: End date in YYYY-MM-DD format
            weeks: Number of weeks to fetch (default 4, max 52)
        """
        try:
            weeks = min(weeks, 52)  # Cap at 52 weeks

            # Calculate start_date from end_date and weeks
            end_dt = datetime.datetime.strptime(end_date, "%Y-%m-%d")
            start_dt = end_dt - datetime.timedelta(days=(weeks * 7) - 1)
            start_date = start_dt.strftime("%Y-%m-%d")

            weekly_data = get_client().get_weekly_intensity_minutes(start_date, end_date)
            if not weekly_data:
                return f"No weekly intensity minutes data found for {weeks} weeks ending {end_date}"

            # Curate the weekly intensity data (API returns a list)
            curated_weeks = []
            for week in weekly_data:
                week_end = _week_end(week.get("calendarDate"))
                week_entry = {
                    "week_start": week.get("calendarDate"),
                    "week_end": week_end,
                    "weekly_goal": week.get("weeklyGoal"),
                    "moderate_minutes": week.get("moderateValue"),
                    "vigorous_minutes": week.get("vigorousValue"),
                }
                # Calculate total intensity minutes (vigorous counts double per WHO guidelines)
                moderate = week.get("moderateValue") or 0
                vigorous = week.get("vigorousValue") or 0
                week_entry["total_minutes"] = moderate + 2 * vigorous
                if week_end is not None and week_end > end_date:
                    week_entry["partial"] = True
                    week_entry["days_counted"] = (
                        datetime.date.fromisoformat(end_date)
                        - datetime.date.fromisoformat(week["calendarDate"])
                    ).days + 1

                # Remove None values
                week_entry = {k: v for k, v in week_entry.items() if v is not None}
                curated_weeks.append(week_entry)

            # Sort by date (most recent first)
            curated_weeks.sort(key=lambda x: x.get("week_start") or "", reverse=True)

            return json.dumps(
                {
                    "end_date": end_date,
                    "weeks_requested": weeks,
                    "weeks_returned": len(curated_weeks),
                    "weekly_data": curated_weeks,
                },
                indent=2,
            )
        except Exception as e:
            return f"Error retrieving weekly intensity minutes data: {str(e)}"

    @app.tool()
    async def get_morning_training_readiness(date: str) -> str:
        """Get morning training readiness score

        Returns the morning training readiness assessment, which evaluates
        recovery status and readiness to train based on overnight metrics.
        Fields match one get_training_readiness entry (the snapshot taken
        right after waking).

        Snapshot time: timestamp_gmt, and timestamp_local with its UTC offset.

        Args:
            date: Date in YYYY-MM-DD format
        """
        try:
            readiness = get_client().get_morning_training_readiness(date)
            if not readiness:
                return f"No morning training readiness data found for {date}"

            # Same entry shape as get_training_readiness, so curate it the same way
            curated = _curate_training_readiness(readiness)
            curated.setdefault("date", date)

            return json.dumps(
                add_account_units(curated, account_unit_system(get_client())), indent=2
            )
        except Exception as e:
            return f"Error retrieving morning training readiness: {str(e)}"

    @app.tool()
    async def get_health_status(date: str) -> str:
        """Get health status summary comparing sleep metrics against your normal ranges

        Returns health status for the given date with metrics including:
        - Heart Rate Variability (HRV) in ms
        - Respiration rate in breaths per minute
        - Resting Heart Rate in bpm
        - Skin temperature: the deviation from your baseline (not a body
          temperature), in both degrees Celsius and Fahrenheit as Garmin sends
          them (skin_temperature_deviation_celsius / _fahrenheit)
        - Pulse Oximeter (SpO2) percentage

        Each metric includes the measured value, your normal baseline range,
        status (IN_RANGE, ABOVE, or BELOW), and a percentile within the range.

        Args:
            date: Date in YYYY-MM-DD format
        """
        try:
            client = get_client()
            data = client.connectapi(
                f"/healthstatus-service/healthstatus/summary/{date}"
            )
            if not data:
                return f"No health status data found for {date}"

            # Map API metric types to readable names
            metric_names = {
                "HRV": "heart_rate_variability_ms",
                "HR": "heart_rate_bpm",
                "SPO2": "pulse_oximeter_percent",
                # FORK: both are deviations from the athlete's baseline, not
                # temperatures; Garmin sends each unit itself.
                "SKIN_TEMP_C": "skin_temperature_deviation_celsius",
                "SKIN_TEMP_F": "skin_temperature_deviation_fahrenheit",
                "RESPIRATION": "respiration_brpm",
            }

            summary = {
                "date": data.get("calendarDate"),
                "outlier_count": data.get("outliersCount"),
            }

            for metric in data.get("metrics", []):
                metric_type = metric.get("type", "")
                name = metric_names.get(metric_type, metric_type.lower())
                entry = {
                    "value": metric.get("value"),
                    "status": metric.get("status"),
                    "baseline_low": metric.get("baselineLowerLimit"),
                    "baseline_high": metric.get("baselineUpperLimit"),
                    "percentile": metric.get("percentage"),
                    "feedback": metric.get("feedbackKey"),
                }
                # Remove None values from entry
                entry = {k: v for k, v in entry.items() if v is not None}
                summary[name] = entry

            # Remove None values
            summary = {k: v for k, v in summary.items() if v is not None}

            return json.dumps(summary, indent=2)
        except Exception as e:
            return f"Error retrieving health status: {str(e)}"

    @app.tool()
    async def get_health_status_range(start_date: str, end_date: str) -> str:
        """Get health status summaries for a date range

        Returns daily health status data for each day in the range, with metrics
        including HRV, respiration, heart rate, skin temperature, and SpO2.

        Args:
            start_date: Start date in YYYY-MM-DD format
            end_date: End date in YYYY-MM-DD format
        """
        try:
            client = get_client()
            data = client.connectapi(
                f"/healthstatus-service/healthstatus/summary/{start_date}/{end_date}"
            )
            if not data:
                return f"No health status data found between {start_date} and {end_date}"

            # Map API metric types to readable names
            metric_names = {
                "HRV": "heart_rate_variability_ms",
                "HR": "heart_rate_bpm",
                "SPO2": "pulse_oximeter_percent",
                # FORK: both are deviations from the athlete's baseline, not
                # temperatures; Garmin sends each unit itself.
                "SKIN_TEMP_C": "skin_temperature_deviation_celsius",
                "SKIN_TEMP_F": "skin_temperature_deviation_fahrenheit",
                "RESPIRATION": "respiration_brpm",
            }

            curated_days = []
            for day in data:
                day_summary = {
                    "date": day.get("calendarDate"),
                    "outlier_count": day.get("outliersCount"),
                }

                for metric in day.get("metrics", []):
                    metric_type = metric.get("type", "")
                    name = metric_names.get(metric_type, metric_type.lower())
                    entry = {
                        "value": metric.get("value"),
                        "status": metric.get("status"),
                        "baseline_low": metric.get("baselineLowerLimit"),
                        "baseline_high": metric.get("baselineUpperLimit"),
                        "percentile": metric.get("percentage"),
                    "feedback": metric.get("feedbackKey"),
                    }
                    entry = {k: v for k, v in entry.items() if v is not None}
                    day_summary[name] = entry

                day_summary = {k: v for k, v in day_summary.items() if v is not None}
                curated_days.append(day_summary)

            return json.dumps(curated_days, indent=2)
        except Exception as e:
            return f"Error retrieving health status range: {str(e)}"

    @app.tool()
    async def get_recovery_time_remaining(date: str = "") -> str:
        """Get remaining recovery time in hours for a day.

        This is the Firstbeat recovery clock shown on-device, distinct from
        Training Readiness score (missing on some devices such as Forerunner 255)
        and from Training Status ACWR. Training Readiness values are snapshots:
        remaining_hours and state describe the snapshot taken at as_of_gmt
        (as_of_local is the same moment in the watch's local time, with its
        UTC offset), not a live countdown. remaining_hours_at_snapshot
        retains the same value explicitly. Request failures are reported as
        errors, or source_errors when another source supplies usable data.

        Omit `date` for the current value: the most recent snapshot, whichever
        day it was taken (reported with `resolved_as: latest_snapshot`; its own
        `date` and `as_of_local` say when). This does not depend on the server's
        timezone -- in the evening in the Americas a UTC server is already on
        tomorrow's date, which has no snapshot yet. Only when no snapshot exists
        within the last day does it fall back to estimating remaining recovery by
        decaying recent activity assignments. That estimate is as of now: its
        `date` and `as_of_local` are in the Garmin profile's time zone, named in
        local_time_zone. Pass `date` for a specific day's latest snapshot.

        Garmin records recovery in snapshots, and `input_context` says what
        produced each one: AFTER_WAKEUP_RESET, AFTER_POST_EXERCISE_RESET, or
        UPDATE_REALTIME_VARIABLES, a mid-day update that records the countdown
        (e.g. 10.2h right after a run, 5.8h four hours later). A value holds
        until the next snapshot; the watch counts down live in between, so
        subtract the hours since `as_of_gmt` for a live estimate. `change_phrase` (recoveryTimeChangePhrase) says
        what changed at that event and is NOT a reading: REACHED_ZERO has been
        seen on a snapshot carrying 72h. `readiness_score` is the Training
        Readiness score, not a recovery measure.

        Args:
            date: Date in YYYY-MM-DD format. Omit for the current value (the
                most recent snapshot, on whatever day it was taken).
        """
        date = (date or "").strip()
        if date:
            try:
                datetime.datetime.strptime(date, "%Y-%m-%d")
            except ValueError:
                return f"Invalid date {date!r}. Use YYYY-MM-DD."

        try:
            curated = (
                _collect_recovery_time(garmin_client, date) if date
                else _collect_latest_recovery_time(garmin_client)
            )
            # Decimal hours get h:mm text: 10.2 h is 10:12, not 10:20.
            return json.dumps(add_account_units(curated, account_unit_system(garmin_client)), indent=2)
        except Exception as e:
            return f"Error retrieving recovery time remaining: {str(e)}"

    return app
