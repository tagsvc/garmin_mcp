"""
Historical analytics tools for Garmin Connect data.

These tools turn daily Garmin records into compact intelligence: baselines,
anomalies, lagged correlations, and weekly review notes. They intentionally
bound date windows so MCP calls stay predictable and do not return raw history.
"""

from __future__ import annotations

import datetime as dt
import json
import logging
import math
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

from mcp.server.fastmcp import Context

from garmin_mcp.client_resolver import get_client, get_user_id, is_remote_mode
from garmin_mcp.times import first_day_of_week, local_today, week_start
from garmin_mcp.units import format_hours
from garmin_mcp.write_errors import _upstream as _garmin_status


logger = logging.getLogger(__name__)

garmin_client = None

MAX_DAYS = 180
DEFAULT_DAYS = 90
DEFAULT_BASELINE_WINDOW = 28
DEFAULT_REPORT_METRICS = "steps,sleep_score,stress_avg,overnight_hrv,training_readiness,recovery_pressure"
REPORT_AGGREGATIONS = {"avg", "sum", "min", "max", "latest"}
REPORT_GROUPS = {"date", "week", "month"}


def configure(client):
    """Configure the module with the Garmin client instance."""
    global garmin_client
    garmin_client = client


def register_tools(app):
    """Register historical analytics tools with the MCP server app."""

    @app.tool()
    async def get_health_baselines(
        ctx: Context,
        end_date: str | None = None,
        days: int = DEFAULT_DAYS,
        baseline_window: int = DEFAULT_BASELINE_WINDOW,
    ) -> str:
        """Compare current health metrics against personal rolling baselines.

        Each metric's latest value is judged against the days before it. Today
        is unfinished: steps, active calories, resting heart rate, average
        stress, activity duration and recovery pressure keep changing all day,
        so for those the latest is the last full day (latest_date) and today's
        value is today_so_far; overnight metrics (sleep, HRV, readiness, Body
        Battery high) count for today. today_partial names the day.
        training_readiness is the day's wake-up score (Garmin's Morning
        Report), not one taken after a workout.

        If Garmin starts refusing requests (HTTP 429) the tool stops and says
        how many days it fetched, rather than judging on fewer days.

        Values in decimal hours (sleep_hours: 6.37 is 6 h 22 min) also get h:mm
        text (latest_hm, baseline_avg_hm, prior_avg_hm).

        Args:
            end_date: Last date to include in YYYY-MM-DD format. Defaults to today.
            days: Number of days to fetch, capped at 180.
            baseline_window: Rolling baseline window in days, capped by fetched history.
        """
        try:
            rows = _daily_rows(get_client(ctx), end_date=end_date, days=days)
            if not rows:
                return "No health data found for the requested window"
            return json.dumps(
                _baseline_payload(rows, baseline_window=baseline_window),
                indent=2,
            )
        except Exception as e:
            return f"Error calculating health baselines: {str(e)}"

    @app.tool()
    async def get_wellness_anomalies(
        ctx: Context,
        end_date: str | None = None,
        days: int = DEFAULT_DAYS,
        baseline_window: int = DEFAULT_BASELINE_WINDOW,
        z_threshold: float = 1.5,
    ) -> str:
        """Find unusual days compared with the user's own recent baseline.

        Today's still-accumulating metrics (steps, active calories, resting
        heart rate, average stress, activity duration, recovery pressure) are
        not judged until the day is over; its overnight metrics are.

        An hours metric also gets value_hm and baseline_avg_hm (h:mm text).

        Args:
            end_date: Last date to include in YYYY-MM-DD format. Defaults to today.
            days: Number of days to fetch, capped at 180.
            baseline_window: Days before each row used as its comparison baseline.
            z_threshold: Minimum absolute z-score to report.
        """
        try:
            rows = _daily_rows(get_client(ctx), end_date=end_date, days=days)
            anomalies = _anomalies(
                rows,
                baseline_window=baseline_window,
                z_threshold=z_threshold,
            )
            return json.dumps(
                {
                    "window": _window(rows),
                    "baseline_window_days": min(max(7, baseline_window), MAX_DAYS),
                    "z_threshold": z_threshold,
                    "count": len(anomalies),
                    "anomalies": anomalies,
                },
                indent=2,
            )
        except Exception as e:
            return f"Error detecting wellness anomalies: {str(e)}"

    @app.tool()
    async def get_lagged_health_correlations(
        ctx: Context,
        end_date: str | None = None,
        days: int = DEFAULT_DAYS,
        max_lag_days: int = 7,
    ) -> str:
        """Find delayed relationships between health and training metrics.

        A lag of 1 means the left metric on one day is compared with the right
        metric on the following day. This is useful for effects such as hard
        training today versus HRV, resting heart rate, or readiness tomorrow.

        Args:
            end_date: Last date to include in YYYY-MM-DD format. Defaults to today.
            days: Number of days to fetch, capped at 180.
            max_lag_days: Largest lag to test, capped at 14 days.
        """
        try:
            rows = _daily_rows(get_client(ctx), end_date=end_date, days=days)
            correlations = _lagged_correlations(rows, max_lag_days=max_lag_days)
            return json.dumps(
                {
                    "window": _window(rows),
                    "max_lag_days": min(max(1, max_lag_days), 14),
                    "minimum_pairs": 8,
                    "strongest": correlations[:12],
                },
                indent=2,
            )
        except Exception as e:
            return f"Error calculating lagged correlations: {str(e)}"

    @app.tool()
    async def get_weekly_health_review(ctx: Context, end_date: str | None = None) -> str:
        """Create a compact weekly review from Garmin history.

        Three views of the week, each naming its dates:
        - comparisons (rolling_7_days): the 7 days ending on the latest day
          with data against the 7 before; always two full spans.
        - garmin_week.this_week_so_far: the current week by the profile's
          first day of the week (Garmin Connect's setting), against the same
          days of the week before, like for like.
        - garmin_week.last_full_week: the last complete week against the one
          before it.
        Averages are per day. Today's still-accumulating metrics (steps,
        active calories, resting heart rate, average stress, activity
        duration, recovery pressure) are left out until the day is over
        (today_partial); its overnight metrics count. It also lists unusual
        days and the strongest delayed metric relationships.

        Args:
            end_date: Last date of the week in YYYY-MM-DD format. Defaults to today.
        """
        try:
            client = get_client(ctx)
            rows = _daily_rows(client, end_date=end_date, days=35)
            if len(rows) < 7:
                return "Not enough health data found for a weekly review"
            review = _weekly_review(rows, first_day=first_day_of_week(client))
            return json.dumps(review, indent=2)
        except Exception as e:
            return f"Error building weekly health review: {str(e)}"

    @app.tool()
    async def list_health_report_metrics(ctx: Context) -> str:
        """List metrics and options supported by custom health reports."""
        try:
            return json.dumps(
                {
                    "metrics": {
                        name: {
                            "label": metadata["label"],
                            "unit": metadata["unit"],
                            "direction": metadata["direction"],
                        }
                        for name, metadata in ANALYTIC_METRICS.items()
                    },
                    "groups": sorted(REPORT_GROUPS),
                    "aggregations": sorted(REPORT_AGGREGATIONS),
                    "saved_report_store": str(_report_store_path(ctx)),
                },
                indent=2,
            )
        except Exception as e:
            return f"Error listing report metrics: {str(e)}"

    @app.tool()
    async def run_custom_health_report(
        ctx: Context,
        end_date: str | None = None,
        days: int = DEFAULT_DAYS,
        metrics: str = DEFAULT_REPORT_METRICS,
        group_by: str = "week",
        aggregation: str = "avg",
        saved_report_name: str | None = None,
        include_daily_rows: bool = False,
    ) -> str:
        """Run a custom historical health report.

        Hours metrics (decimal: 6.37 is 6 h 22 min) also get h:mm text, e.g.
        sleep_hm beside sleep_hours.

        Args:
            end_date: Last date to include in YYYY-MM-DD format. Defaults to today.
            days: Number of days to fetch, capped at 180.
            metrics: Comma-separated metric keys. Use list_health_report_metrics.
            group_by: One of date, week, or month. Weeks start on the profile's
                first day of the week (Garmin Connect's setting) and are
                labelled by their first date.
            aggregation: One of avg, sum, min, max, or latest. Today's
                still-accumulating metrics are left out until the day is over.
            saved_report_name: Optional saved report name to run instead of arguments.
            include_daily_rows: Include compact daily rows used for the report.
        """
        try:
            definition = _report_definition(
                ctx,
                saved_report_name=saved_report_name,
                metrics=metrics,
                group_by=group_by,
                aggregation=aggregation,
                days=days,
                end_date=end_date,
            )
            client = get_client(ctx)
            rows = _daily_rows(
                client,
                end_date=definition.get("end_date"),
                days=int(definition["days"]),
            )
            report = _custom_report(
                rows,
                definition,
                include_daily_rows=include_daily_rows,
                first_day=first_day_of_week(client),
            )
            return json.dumps(report, indent=2)
        except Exception as e:
            return f"Error running custom health report: {str(e)}"

    @app.tool()
    async def save_custom_health_report(
        ctx: Context,
        name: str,
        metrics: str = DEFAULT_REPORT_METRICS,
        group_by: str = "week",
        aggregation: str = "avg",
        days: int = DEFAULT_DAYS,
        end_date: str | None = None,
        description: str | None = None,
    ) -> str:
        """Save a reusable custom health report definition locally.

        Args:
            name: Unique report name.
            metrics: Comma-separated metric keys. Use list_health_report_metrics.
            group_by: One of date, week, or month.
            aggregation: One of avg, sum, min, max, or latest.
            days: Number of days to fetch when the report is run.
            end_date: Optional fixed report end date in YYYY-MM-DD format.
            description: Optional human note for the report.
        """
        try:
            definition = _report_definition(
                ctx,
                saved_report_name=None,
                metrics=metrics,
                group_by=group_by,
                aggregation=aggregation,
                days=days,
                end_date=end_date,
            )
            definition["name"] = _clean_report_name(name)
            definition["description"] = description or ""
            reports = _load_saved_reports(ctx)
            reports[definition["name"]] = definition
            _write_saved_reports(reports, ctx)
            return json.dumps({"saved": True, "report": definition}, indent=2)
        except Exception as e:
            return f"Error saving custom health report: {str(e)}"

    @app.tool()
    async def list_saved_health_reports(ctx: Context) -> str:
        """List locally saved custom health report definitions."""
        try:
            reports = _load_saved_reports(ctx)
            return json.dumps(
                {
                    "store": str(_report_store_path(ctx)),
                    "count": len(reports),
                    "reports": sorted(reports.values(), key=lambda item: item["name"]),
                },
                indent=2,
            )
        except Exception as e:
            return f"Error listing saved health reports: {str(e)}"

    return app


def _daily_rows(client: Any, end_date: str | None, days: int) -> list[dict[str, Any]]:
    safe_days = min(max(1, days), MAX_DAYS)
    # FORK: the profile zone's today, not the server's date -- UTC on Railway,
    # so tomorrow from 8 PM in New York, a day with no data yet.
    today = local_today(client)
    end = _parse_date(end_date) if end_date else today
    start = end - dt.timedelta(days=safe_days - 1)
    try:
        activities_by_date = _activity_totals(client, start, end)
    except GarminRateLimited as e:
        raise _window_rate_limited(0, safe_days, start, end) from e.__cause__
    # A day with no activity is a rest day, zero on every activity metric, when
    # the list was fetched; only a failed fetch leaves the day unknown. Left as
    # None, rest days drop out of every average, so averages run over active
    # days only and correlations lose the low-load days they need.
    no_activity = {} if activities_by_date is None else dict(_NO_ACTIVITY)
    rows: list[dict[str, Any]] = []

    for offset in range(safe_days):
        current = start + dt.timedelta(days=offset)
        date_text = current.isoformat()
        try:
            stats = _safe_call(lambda: client.get_stats(date_text), default={})
            sleep = _safe_call(lambda: client.get_sleep_data(date_text), default={})
            readiness = _safe_call(
                lambda: client.get_training_readiness(date_text), default=[]
            )
        except GarminRateLimited as e:
            raise _window_rate_limited(offset, safe_days, start, end) from e.__cause__
        activity = (activities_by_date or {}).get(date_text, no_activity)
        row = _normalize_day(date_text, stats, sleep, readiness, activity)
        if current == today:
            row["partial_day"] = True
        rows.append(row)

    return [row for row in rows if _has_signal(row)]


def _window_rate_limited(
    fetched: int, days: int, start: dt.date, end: dt.date
) -> GarminRateLimited:
    return GarminRateLimited(
        f"Garmin is limiting requests (HTTP 429) after {fetched} of {days} days "
        f"({start.isoformat()} to {end.isoformat()}). Nothing was computed: the "
        "days not fetched would leave every baseline on fewer days than asked. "
        "Try again later, or ask for fewer days."
    )


_NO_ACTIVITY = {
    "activity_count": 0.0,
    "activity_distance_meters": 0.0,
    "activity_duration_seconds": 0.0,
    "activity_calories": 0.0,
}


def _activity_totals(
    client: Any, start: dt.date, end: dt.date
) -> dict[str, dict[str, float]] | None:
    """Activity totals by local date, or None when the list could not be fetched."""
    activities = _safe_call(
        lambda: client.get_activities_by_date(start.isoformat(), end.isoformat(), ""),
        default=None,
    )
    if not isinstance(activities, list):
        return None
    output: dict[str, dict[str, float]] = {}
    for activity in activities:
        if not isinstance(activity, dict):
            continue
        raw_start = activity.get("startTimeLocal")
        if not isinstance(raw_start, str) or len(raw_start) < 10:
            continue
        key = raw_start[:10]
        bucket = output.setdefault(key, dict(_NO_ACTIVITY))
        bucket["activity_count"] += 1
        bucket["activity_distance_meters"] += _number(activity.get("distance")) or 0
        bucket["activity_duration_seconds"] += _number(activity.get("duration")) or 0
        bucket["activity_calories"] += _number(activity.get("calories")) or 0
    return output


def _normalize_day(
    date_text: str,
    stats: Any,
    sleep: Any,
    readiness: Any,
    activity: dict[str, float],
) -> dict[str, Any]:
    stats = stats if isinstance(stats, dict) else {}
    sleep = sleep if isinstance(sleep, dict) else {}
    daily_sleep = sleep.get("dailySleepDTO") if isinstance(sleep.get("dailySleepDTO"), dict) else {}
    readiness_entry = _morning_readiness(readiness)
    sleep_score = _sleep_score(sleep, daily_sleep)
    readiness_score = _number(readiness_entry.get("score")) if isinstance(readiness_entry, dict) else None

    row = {
        "date": date_text,
        "steps": _number(stats.get("totalSteps")),
        "active_calories": _number(stats.get("activeKilocalories")),
        "distance_meters": _number(stats.get("totalDistanceMeters")),
        "resting_hr": _number(stats.get("restingHeartRate")),
        "stress_avg": _number(stats.get("averageStressLevel")),
        "stress_max": _number(stats.get("maxStressLevel")),
        "body_battery_high": _number(stats.get("bodyBatteryHighestValue")),
        "body_battery_low": _number(stats.get("bodyBatteryLowestValue")),
        "body_battery_charged": _number(stats.get("bodyBatteryChargedValue")),
        "body_battery_drained": _number(stats.get("bodyBatteryDrainedValue")),
        "sleep_score": sleep_score,
        "sleep_hours": _hours(daily_sleep.get("sleepTimeSeconds")),
        "deep_sleep_hours": _hours(daily_sleep.get("deepSleepSeconds")),
        "rem_sleep_hours": _hours(daily_sleep.get("remSleepSeconds")),
        "sleep_stress": _number(daily_sleep.get("avgSleepStress")),
        "overnight_hrv": _number(sleep.get("avgOvernightHrv")),
        "training_readiness": readiness_score,
        "activity_count": activity.get("activity_count"),
        "activity_distance_meters": activity.get("activity_distance_meters"),
        "activity_duration_hours": _hours(activity.get("activity_duration_seconds")),
        "activity_calories": activity.get("activity_calories"),
    }
    row["recovery_pressure"] = _recovery_pressure(row)
    return row


def _add_hm(target: dict[str, Any], unit: str, keys: tuple[str, ...]) -> None:
    """FORK: h:mm text beside decimal hours (6.37 h is 6:22, not 6:37)."""
    if unit != "h":
        return
    for key in keys:
        value = _number(target.get(key))
        if value is not None:
            target[f"{key}_hm"] = format_hours(value)


def _hm_key(metric: str) -> str:
    return f"{metric[:-len('_hours')]}_hm" if metric.endswith("_hours") else f"{metric}_hm"


def _baseline_payload(rows: list[dict[str, Any]], baseline_window: int) -> dict[str, Any]:
    """Each metric's latest counted value against the window of days before it.

    The judged day is left out of the baseline it is compared with, as in
    _anomalies: inside it, an outlier pulls the mean toward itself and widens
    the spread, so its own z-score reads smaller than it is. Windows are
    calendar days, so a day with no data shortens the sample, not the span.
    A metric still accumulating today is judged on its last full day, with
    today's value beside it as today_so_far.
    """
    latest = rows[-1]
    window = min(max(7, baseline_window), MAX_DAYS)
    metrics: dict[str, dict[str, Any]] = {}

    for field, metadata in ANALYTIC_METRICS.items():
        judged = next((row for row in reversed(rows) if _counted(row, field) is not None), latest)
        day = _parse_date(judged["date"])
        baseline_rows = _rows_between(
            rows, day - dt.timedelta(days=window), day - dt.timedelta(days=1)
        )
        prior_rows = _rows_between(
            rows, day - dt.timedelta(days=window * 2), day - dt.timedelta(days=window + 1)
        )
        baseline_values = _values(baseline_rows, field)
        latest_value = _counted(judged, field)
        prior_avg = _average(_values(prior_rows, field))
        baseline_avg = _average(baseline_values)
        baseline_std = _stddev(baseline_values)
        entry: dict[str, Any] = {
            "label": metadata["label"],
            "unit": metadata["unit"],
            "latest": _round(latest_value),
            "baseline_avg": _round(baseline_avg),
            "prior_avg": _round(prior_avg),
            "delta_from_baseline": _round(latest_value - baseline_avg)
            if latest_value is not None and baseline_avg is not None
            else None,
            "z_score": _round((latest_value - baseline_avg) / baseline_std, 2)
            if latest_value is not None and baseline_std
            else None,
            "direction": metadata["direction"],
            "sample_days": len(baseline_values),
        }
        if judged["date"] != latest["date"]:
            entry["latest_date"] = judged["date"]
        so_far = _number(latest.get(field)) if latest.get("partial_day") else None
        if so_far is not None and field in PARTIAL_DAY_METRICS:
            entry["today_so_far"] = _round(so_far)
        _add_hm(entry, metadata["unit"], ("latest", "baseline_avg", "prior_avg", "today_so_far"))
        metrics[field] = entry

    payload: dict[str, Any] = {
        "window": _window(rows),
        "baseline_window_days": window,
        "latest_date": latest["date"],
        "metrics": metrics,
    }
    if latest.get("partial_day"):
        payload["today_partial"] = _partial_note(latest)
    return payload


def _anomalies(
    rows: list[dict[str, Any]], baseline_window: int, z_threshold: float
) -> list[dict[str, Any]]:
    window = min(max(7, baseline_window), MAX_DAYS)
    anomalies: list[dict[str, Any]] = []
    for row in rows:
        day = _parse_date(row["date"])
        history = _rows_between(rows, day - dt.timedelta(days=window), day - dt.timedelta(days=1))
        if len(history) < 7:
            continue
        for field, metadata in ANALYTIC_METRICS.items():
            value = _counted(row, field)
            values = _values(history, field)
            avg = _average(values)
            std = _stddev(values)
            if value is None or avg is None or not std:
                continue
            z_score = (value - avg) / std
            if abs(z_score) < z_threshold:
                continue
            anomaly = {
                "date": row["date"],
                "metric": field,
                "label": metadata["label"],
                "value": _round(value),
                "baseline_avg": _round(avg),
                "z_score": _round(z_score, 2),
                "severity": _severity(abs(z_score)),
                "interpretation": _interpret_anomaly(field, z_score),
            }
            _add_hm(anomaly, metadata["unit"], ("value", "baseline_avg"))
            anomalies.append(anomaly)
    return sorted(anomalies, key=lambda item: abs(float(item["z_score"])), reverse=True)[:25]


def _lagged_correlations(rows: list[dict[str, Any]], max_lag_days: int) -> list[dict[str, Any]]:
    safe_lag = min(max(1, max_lag_days), 14)
    by_date = {row["date"]: row for row in rows}
    output: list[dict[str, Any]] = []
    fields = list(ANALYTIC_METRICS)
    for left in fields:
        for right in fields:
            if left == right:
                continue
            for lag in range(1, safe_lag + 1):
                pairs: list[tuple[float, float]] = []
                for row in rows:
                    # Paired by date: a day with no data drops its pairs,
                    # rather than pairing the days either side of it.
                    later_date = (_parse_date(row["date"]) + dt.timedelta(days=lag)).isoformat()
                    later = by_date.get(later_date)
                    if later is None:
                        continue
                    left_value = _counted(row, left)
                    right_value = _counted(later, right)
                    if left_value is not None and right_value is not None:
                        pairs.append((left_value, right_value))
                correlation = _pearson(pairs)
                if correlation is None:
                    continue
                output.append(
                    {
                        "left_metric": left,
                        "left_label": ANALYTIC_METRICS[left]["label"],
                        "right_metric": right,
                        "right_label": ANALYTIC_METRICS[right]["label"],
                        "lag_days": lag,
                        "correlation": correlation,
                        "pairs": len(pairs),
                        "plain_english": (
                            f"{ANALYTIC_METRICS[left]['label']} tends to move "
                            f"{'with' if correlation > 0 else 'opposite to'} "
                            f"{ANALYTIC_METRICS[right]['label']} {lag} day(s) later."
                        ),
                    }
                )
    return sorted(output, key=lambda item: abs(float(item["correlation"])), reverse=True)


def _weekly_review(rows: list[dict[str, Any]], first_day: str = "monday") -> dict[str, Any]:
    # The seven calendar days ending on the latest day with data, and the
    # seven before them; a day with no data shortens a week, not shifts it.
    last = _parse_date(rows[-1]["date"])
    current = _rows_between(rows, last - dt.timedelta(days=6), last)
    previous = _rows_between(rows, last - dt.timedelta(days=13), last - dt.timedelta(days=7))
    baseline = _baseline_payload(rows, baseline_window=28)
    anomalies = _anomalies(rows[-35:], baseline_window=21, z_threshold=1.75)[:8]
    correlations = _lagged_correlations(rows[-35:], max_lag_days=5)[:6]
    comparisons: dict[str, dict[str, Any]] = {}
    notes: list[str] = []

    for field, metadata in ANALYTIC_METRICS.items():
        current_avg = _average(_values(current, field))
        previous_avg = _average(_values(previous, field))
        delta = current_avg - previous_avg if current_avg is not None and previous_avg is not None else None
        comparisons[field] = {
            "label": metadata["label"],
            "unit": metadata["unit"],
            "current_7d_avg": _round(current_avg),
            "previous_7d_avg": _round(previous_avg),
            "delta": _round(delta),
        }
        if delta is not None and abs(delta) > _material_delta(field):
            notes.append(_comparison_note(field, delta))

    review: dict[str, Any] = {
        "window": {"start": current[0]["date"], "end": current[-1]["date"], "days": len(current)},
        "rolling_7_days": {
            "current": _span(last - dt.timedelta(days=6), last),
            "previous": _span(last - dt.timedelta(days=13), last - dt.timedelta(days=7)),
        },
        "summary_notes": notes[:8],
        "comparisons": comparisons,
        "garmin_week": _garmin_weeks(rows, last, first_day),
        "latest_baselines": baseline["metrics"],
        "notable_anomalies": anomalies,
        "lagged_relationships": correlations,
    }
    if rows[-1].get("partial_day"):
        review["today_partial"] = _partial_note(rows[-1])
    return review


def _garmin_weeks(rows: list[dict[str, Any]], last: dt.date, first_day: str) -> dict[str, Any]:
    """The week by Garmin's first day of the week: this week so far against the
    same days of the week before (like for like, so a Wednesday is never three
    days against seven), and the last full week against the one before it."""
    start = week_start(last, first_day)
    week = dt.timedelta(days=7)
    return {
        "first_day_of_week": first_day,
        "this_week_so_far": _week_comparison(rows, (start, last), (start - week, last - week)),
        "last_full_week": _week_comparison(
            rows,
            (start - week, start - dt.timedelta(days=1)),
            (start - 2 * week, start - week - dt.timedelta(days=1)),
        ),
    }


def _week_comparison(
    rows: list[dict[str, Any]],
    current: tuple[dt.date, dt.date],
    previous: tuple[dt.date, dt.date],
) -> dict[str, Any]:
    current_rows = _rows_between(rows, *current)
    previous_rows = _rows_between(rows, *previous)
    comparisons: dict[str, dict[str, Any]] = {}
    for field, metadata in ANALYTIC_METRICS.items():
        current_avg = _average(_values(current_rows, field))
        previous_avg = _average(_values(previous_rows, field))
        delta = (
            current_avg - previous_avg
            if current_avg is not None and previous_avg is not None
            else None
        )
        comparisons[field] = {
            "label": metadata["label"],
            "unit": metadata["unit"],
            "current_avg": _round(current_avg),
            "previous_avg": _round(previous_avg),
            "delta": _round(delta),
        }
    return {
        "current": _span(*current),
        "compared_with": _span(*previous),
        "comparisons": comparisons,
    }


def _span(first: dt.date, last: dt.date) -> dict[str, Any]:
    return {"start": first.isoformat(), "end": last.isoformat(), "days": (last - first).days + 1}


def _partial_note(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "date": row["date"],
        "still_accumulating": sorted(PARTIAL_DAY_METRICS),
        "note": (
            "Today is not over: these metrics are shown so far but left out of "
            "averages, baselines and anomaly checks until it is."
        ),
    }


def _report_definition(
    ctx,
    saved_report_name: str | None,
    metrics: str,
    group_by: str,
    aggregation: str,
    days: int,
    end_date: str | None,
) -> dict[str, Any]:
    if saved_report_name:
        reports = _load_saved_reports(ctx)
        name = _clean_report_name(saved_report_name)
        if name not in reports:
            raise ValueError(f"Saved report not found: {name}")
        return reports[name]
    return {
        "name": "",
        "description": "",
        "metrics": _parse_metrics(metrics),
        "group_by": _parse_group(group_by),
        "aggregation": _parse_aggregation(aggregation),
        "days": min(max(1, days), MAX_DAYS),
        "end_date": end_date,
    }


def _custom_report(
    rows: list[dict[str, Any]],
    definition: dict[str, Any],
    include_daily_rows: bool,
    first_day: str = "monday",
) -> dict[str, Any]:
    metrics = _parse_metrics(",".join(definition["metrics"]))
    group_by = _parse_group(str(definition["group_by"]))
    aggregation = _parse_aggregation(str(definition["aggregation"]))
    groups: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        groups.setdefault(_report_group_key(row["date"], group_by, first_day), []).append(row)

    report_rows: list[dict[str, Any]] = []
    for group, group_rows in sorted(groups.items()):
        output: dict[str, Any] = {"group": group, "days": len(group_rows)}
        for metric in metrics:
            output[metric] = _aggregate(_values(group_rows, metric), aggregation)
            if ANALYTIC_METRICS[metric]["unit"] == "h" and output[metric] is not None:
                output[_hm_key(metric)] = format_hours(output[metric])
        report_rows.append(output)

    result: dict[str, Any] = {
        "definition": {
            "name": definition.get("name") or None,
            "description": definition.get("description") or "",
            "metrics": metrics,
            "group_by": group_by,
            "aggregation": aggregation,
            "days": int(definition["days"]),
            "end_date": definition.get("end_date"),
            **({"first_day_of_week": first_day} if group_by == "week" else {}),
        },
        "window": _window(rows),
        "columns": ["group", "days", *metrics],
        "rows": report_rows,
        "chart_hint": {
            "x": "group",
            "series": [
                {
                    "metric": metric,
                    "label": ANALYTIC_METRICS[metric]["label"],
                    "unit": ANALYTIC_METRICS[metric]["unit"],
                }
                for metric in metrics
            ],
        },
    }
    if include_daily_rows:
        result["daily_rows"] = []
        for row in rows:
            daily = {"date": row["date"], **{metric: row.get(metric) for metric in metrics}}
            if row.get("partial_day"):
                daily["partial_day"] = True
            for metric in metrics:
                value = _number(daily.get(metric))
                if ANALYTIC_METRICS[metric]["unit"] == "h" and value is not None:
                    daily[_hm_key(metric)] = format_hours(value)
            result["daily_rows"].append(daily)
    return result


def _report_group_key(date_text: str, group_by: str, first_day: str = "monday") -> str:
    """A row's group: its month, its week (labelled by the week's first date,
    the week starting on the profile's first day of the week), or its date."""
    current = _parse_date(date_text)
    if group_by == "month":
        return current.strftime("%Y-%m")
    if group_by == "week":
        return week_start(current, first_day).isoformat()
    return date_text


def _aggregate(values: list[float], aggregation: str) -> float | None:
    if not values:
        return None
    if aggregation == "sum":
        return _round(sum(values))
    if aggregation == "min":
        return _round(min(values))
    if aggregation == "max":
        return _round(max(values))
    if aggregation == "latest":
        return _round(values[-1])
    return _round(sum(values) / len(values))


def _parse_metrics(metrics: str) -> list[str]:
    parsed = [metric.strip() for metric in metrics.split(",") if metric.strip()]
    if not parsed:
        raise ValueError("At least one metric is required")
    invalid = [metric for metric in parsed if metric not in ANALYTIC_METRICS]
    if invalid:
        raise ValueError(f"Unsupported metrics: {', '.join(invalid)}")
    return list(dict.fromkeys(parsed))


def _parse_group(group_by: str) -> str:
    value = group_by.strip().lower()
    if value not in REPORT_GROUPS:
        raise ValueError(f"group_by must be one of: {', '.join(sorted(REPORT_GROUPS))}")
    return value


def _parse_aggregation(aggregation: str) -> str:
    value = aggregation.strip().lower()
    if value not in REPORT_AGGREGATIONS:
        raise ValueError(
            f"aggregation must be one of: {', '.join(sorted(REPORT_AGGREGATIONS))}"
        )
    return value


def _clean_report_name(name: str) -> str:
    cleaned = " ".join(name.split())
    if not cleaned:
        raise ValueError("Report name is required")
    if len(cleaned) > 120:
        raise ValueError("Report name must be 120 characters or less")
    return cleaned


def _report_store_path(ctx=None) -> Path:
    """Location of the saved-report store.

    In remote (multi-user) mode the store is scoped per user: a single shared
    file would let any authenticated user read, overwrite, or delete another
    user's saved report definitions. It defaults to the directory above the
    Garmin sessions (the /data volume on Railway), so saved reports survive a
    redeploy as the sessions do; the container's home directory does not. In
    stdio mode there is only one user, and the store is a file in the home
    directory. GARMIN_REPORTS_PATH overrides both.

    Fails closed: on the remote server a caller who cannot be identified gets
    an error, never the single store the stdio server uses, which every remote
    user would then share.
    """
    user_id = get_user_id(ctx)
    if user_id is None and is_remote_mode():
        raise RuntimeError(
            "Could not identify the signed-in user, and saved reports are kept per user. "
            "Reconnect the connector and try again."
        )
    return _report_store_path_for(user_id)


def _report_store_path_for(user_id: str | None) -> Path:
    """The saved-report store of one user (None: the stdio server's)."""
    configured = os.getenv("GARMIN_REPORTS_PATH")
    if configured:
        base = Path(os.path.expanduser(configured))
    elif user_id:
        sessions = Path(os.getenv("SESSION_STORAGE_PATH", "/data/garmin_sessions"))
        base = sessions.parent / "garmin_mcp_reports.json"
    else:
        base = Path.home() / ".garmin_mcp_reports.json"

    if not user_id:
        return base
    # Server-generated hex id, so it is safe as a path component.
    return base.with_name(f"{base.stem}.{user_id}{base.suffix}")


def merge_saved_reports(keep_id: str, merged_id: str) -> None:
    """Fold one remote user's saved reports into another's, for users being
    merged. A report name both hold keeps keep_id's definition; merged_id's
    store is removed. A store that cannot be read is left in place."""
    source = _report_store_path_for(merged_id)
    if not source.exists():
        return
    target = _report_store_path_for(keep_id)
    try:
        incoming = json.loads(source.read_text())
        existing = json.loads(target.read_text()) if target.exists() else {}
    except (OSError, ValueError):
        logger.warning("Could not merge saved reports %s into %s", source, target, exc_info=True)
        return
    if not isinstance(incoming, dict) or not isinstance(existing, dict):
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps({**incoming, **existing}, indent=2, sort_keys=True))
    source.unlink()


def _load_saved_reports(ctx=None) -> dict[str, dict[str, Any]]:
    path = _report_store_path(ctx)
    if not path.exists():
        return {}
    data = json.loads(path.read_text())
    if not isinstance(data, dict):
        raise ValueError(f"Saved report store is invalid: {path}")
    reports: dict[str, dict[str, Any]] = {}
    for name, definition in data.items():
        if not isinstance(name, str) or not isinstance(definition, dict):
            continue
        reports[name] = _validate_saved_definition(name, definition)
    return reports


def _write_saved_reports(reports: dict[str, dict[str, Any]], ctx=None) -> None:
    path = _report_store_path(ctx)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(reports, indent=2, sort_keys=True))


def _validate_saved_definition(name: str, definition: dict[str, Any]) -> dict[str, Any]:
    raw_metrics = definition.get("metrics") or []
    metric_text = raw_metrics if isinstance(raw_metrics, str) else ",".join(raw_metrics)
    validated = {
        "name": _clean_report_name(str(definition.get("name") or name)),
        "description": str(definition.get("description") or ""),
        "metrics": _parse_metrics(metric_text),
        "group_by": _parse_group(str(definition.get("group_by") or "week")),
        "aggregation": _parse_aggregation(str(definition.get("aggregation") or "avg")),
        "days": min(max(1, int(definition.get("days") or DEFAULT_DAYS)), MAX_DAYS),
        "end_date": definition.get("end_date"),
    }
    return validated


class GarminRateLimited(Exception):
    """Garmin refused a request with HTTP 429 while a window was being fetched."""


def _rate_limited(exc: BaseException) -> bool:
    if _garmin_status(exc)[0] == 429:
        return True
    return getattr(getattr(exc, "response", None), "status_code", None) == 429


def _safe_call(fn: Callable[[], Any], default: Any) -> Any:
    """``fn()``, or ``default`` when it fails or returns None.

    A day Garmin has no data for comes back as an error or None, and reads as
    a day without that metric. A rate limit (HTTP 429) is not that: every call
    after it fails the same way, and answering with the days fetched so far
    would compute baselines on fewer days than asked without saying so. It
    raises GarminRateLimited, which stops the fetch at once.
    """
    try:
        result = fn()
        return default if result is None else result
    except Exception as e:
        if _rate_limited(e):
            raise GarminRateLimited(str(e)) from e
        return default


def _morning_readiness(readiness: Any) -> dict[str, Any]:
    """The day's wake-up Training Readiness snapshot.

    Garmin keeps several snapshots a day, newest first: one at wake-up
    (inputContext AFTER_WAKEUP_RESET) and one after each activity. The first
    entry is therefore the post-workout score on a day with a workout, often
    far below the morning's (20 against 79 on one live day). The morning
    snapshot is the day's reading, as Garmin's Morning Report shows it; without
    an inputContext, the earliest snapshot is.
    """
    if isinstance(readiness, dict):
        return readiness
    if not isinstance(readiness, list):
        return {}
    entries = [entry for entry in readiness if isinstance(entry, dict)]
    for entry in entries:
        if entry.get("inputContext") == "AFTER_WAKEUP_RESET":
            return entry
    timed = [
        entry for entry in entries
        if isinstance(entry.get("timestampLocal") or entry.get("timestamp"), str)
    ]
    if timed:
        return min(timed, key=lambda entry: entry.get("timestampLocal") or entry.get("timestamp"))
    return entries[-1] if entries else {}


def _sleep_score(sleep: dict[str, Any], daily_sleep: dict[str, Any]) -> float | None:
    direct = _number(daily_sleep.get("sleepScoreTotal")) or _number(daily_sleep.get("sleepScore"))
    if direct is not None:
        return direct
    scores = daily_sleep.get("sleepScores")
    if isinstance(scores, dict):
        overall = scores.get("overall")
        if isinstance(overall, dict):
            return _number(overall.get("value"))
    return _number(sleep.get("sleepScore"))


def _recovery_pressure(row: dict[str, Any]) -> float | None:
    drivers = [
        _number(row.get("stress_avg")),
        ((_number(row.get("resting_hr")) or 45) - 45) * 1.5
        if row.get("resting_hr") is not None
        else None,
        (100 - (_number(row.get("body_battery_high")) or 100)) * 0.35
        if row.get("body_battery_high") is not None
        else None,
        (_number(row.get("activity_duration_hours")) or 0) * 4
        if row.get("activity_duration_hours") is not None
        else None,
        (45 - (_number(row.get("overnight_hrv")) or 45)) * 0.7
        if row.get("overnight_hrv") is not None
        else None,
    ]
    values = [float(value) for value in drivers if value is not None]
    # Activity alone is not a recovery reading: a rest day with no other data
    # would read as zero pressure.
    if all(value is None for index, value in enumerate(drivers) if index != 3):
        return None
    return _round(max(0, min(100, sum(values) / len(values))))


def _pearson(pairs: list[tuple[float, float]]) -> float | None:
    if len(pairs) < 8:
        return None
    xs = [x for x, _ in pairs]
    ys = [y for _, y in pairs]
    x_avg = sum(xs) / len(xs)
    y_avg = sum(ys) / len(ys)
    numerator = sum((x - x_avg) * (y - y_avg) for x, y in pairs)
    x_den = math.sqrt(sum((x - x_avg) ** 2 for x in xs))
    y_den = math.sqrt(sum((y - y_avg) ** 2 for y in ys))
    if x_den == 0 or y_den == 0:
        return None
    return _round(numerator / (x_den * y_den), 3)


def _parse_date(value: str) -> dt.date:
    return dt.date.fromisoformat(value)


def _window(rows: list[dict[str, Any]]) -> dict[str, Any]:
    if not rows:
        return {"start": None, "end": None, "days": 0}
    return {"start": rows[0]["date"], "end": rows[-1]["date"], "days": len(rows)}


def _rows_between(rows: list[dict[str, Any]], first: dt.date, last: dt.date) -> list[dict[str, Any]]:
    """The rows dated from first to last, inclusive."""
    first_text, last_text = first.isoformat(), last.isoformat()
    return [row for row in rows if first_text <= row["date"] <= last_text]


def _has_signal(row: dict[str, Any]) -> bool:
    """Whether a day has data: a reading, or an activity. A rest day's zero
    activity totals alone are not data: they fill every day of the window."""
    if (_number(row.get("activity_count")) or 0) > 0:
        return True
    return any(
        _number(row.get(field)) is not None
        for field in ANALYTIC_METRICS
        if field not in _ACTIVITY_FIELDS
    )


_ACTIVITY_FIELDS = frozenset(
    ("activity_count", "activity_distance_meters", "activity_duration_hours", "activity_calories")
)


def _values(rows: list[dict[str, Any]], field: str) -> list[float]:
    return [value for value in (_counted(row, field) for row in rows) if value is not None]


# Metrics that keep changing through the day: steps, calories, stress and
# activity add up, and Garmin revises resting heart rate as the day goes on.
# Until the day is over their values are partial. Overnight metrics (sleep,
# HRV, readiness, Body Battery high) are final once the athlete wakes.
PARTIAL_DAY_METRICS = frozenset(
    (
        "steps",
        "active_calories",
        "resting_hr",
        "stress_avg",
        "activity_duration_hours",
        "recovery_pressure",
    )
)


def _counted(row: dict[str, Any], field: str) -> float | None:
    """A row's value for statistics: None for a metric still accumulating on
    today's unfinished day, which would read as a sharp drop."""
    if row.get("partial_day") and field in PARTIAL_DAY_METRICS:
        return None
    return _number(row.get(field))


def _average(values: list[float]) -> float | None:
    return sum(values) / len(values) if values else None


def _stddev(values: list[float]) -> float | None:
    if len(values) < 3:
        return None
    avg = sum(values) / len(values)
    variance = sum((value - avg) ** 2 for value in values) / (len(values) - 1)
    return math.sqrt(variance)


def _number(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int | float):
        return float(value)
    return None


def _hours(seconds: Any) -> float | None:
    value = _number(seconds)
    return _round(value / 3600) if value is not None else None


def _round(value: float | None, digits: int = 2) -> float | None:
    return round(value, digits) if value is not None and math.isfinite(value) else None


def _severity(abs_z: float) -> str:
    if abs_z >= 3:
        return "high"
    if abs_z >= 2:
        return "medium"
    return "low"


def _interpret_anomaly(field: str, z_score: float) -> str:
    metadata = ANALYTIC_METRICS[field]
    if metadata["direction"] == "higher_is_better":
        return "better than normal" if z_score > 0 else "worse than normal"
    if metadata["direction"] == "lower_is_better":
        return "worse than normal" if z_score > 0 else "better than normal"
    return "higher than normal" if z_score > 0 else "lower than normal"


def _material_delta(field: str) -> float:
    return {
        "steps": 1000,
        "active_calories": 120,
        "resting_hr": 2,
        "stress_avg": 5,
        "body_battery_high": 8,
        "sleep_score": 6,
        "sleep_hours": 0.4,
        "overnight_hrv": 4,
        "training_readiness": 6,
        "activity_duration_hours": 0.3,
        "recovery_pressure": 5,
    }.get(field, 1)


def _comparison_note(field: str, delta: float) -> str:
    label = ANALYTIC_METRICS[field]["label"]
    direction = "up" if delta > 0 else "down"
    return f"{label} is {direction} by {_round(abs(delta))} versus the prior week."


ANALYTIC_METRICS = {
    "steps": {"label": "Steps", "unit": "steps", "direction": "higher_is_better"},
    "active_calories": {
        "label": "Active calories",
        "unit": "kcal",
        "direction": "neutral",
    },
    "resting_hr": {
        "label": "Resting heart rate",
        "unit": "bpm",
        "direction": "lower_is_better",
    },
    "stress_avg": {"label": "Average stress", "unit": "", "direction": "lower_is_better"},
    "body_battery_high": {
        "label": "Body Battery high",
        "unit": "",
        "direction": "higher_is_better",
    },
    "sleep_score": {"label": "Sleep score", "unit": "", "direction": "higher_is_better"},
    "sleep_hours": {"label": "Sleep duration", "unit": "h", "direction": "higher_is_better"},
    "overnight_hrv": {"label": "Overnight HRV", "unit": "ms", "direction": "higher_is_better"},
    "training_readiness": {
        "label": "Training readiness (morning)",
        "unit": "",
        "direction": "higher_is_better",
    },
    "activity_duration_hours": {
        "label": "Activity duration",
        "unit": "h",
        "direction": "neutral",
    },
    "recovery_pressure": {
        "label": "Recovery pressure",
        "unit": "",
        "direction": "lower_is_better",
    },
}
