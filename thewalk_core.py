"""Core logic for the hardware-free TheWalk dashboard."""

from datetime import datetime, time as clock_time, timedelta, timezone
import math
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


DEFAULT_SETTINGS = {
    "pace_seconds_per_100m": 90,
    "rest_hours_per_night": 6,
    "rest_start_time": "23:00",
    "timezone": "America/Argentina/Buenos_Aires",
}


def validate_settings(values):
    """Validate and normalize simulation pace and nightly rest settings."""
    settings = {**DEFAULT_SETTINGS, **values}
    try:
        pace = float(settings["pace_seconds_per_100m"])
        rest_hours = float(settings["rest_hours_per_night"])
    except (TypeError, ValueError) as exc:
        raise ValueError("pace and rest hours must be numbers") from exc
    if not math.isfinite(pace) or not 1 <= pace <= 86400:
        raise ValueError("pace must be between 1 and 86400 seconds per 100m")
    if not math.isfinite(rest_hours) or not 0 <= rest_hours <= 12:
        raise ValueError("nightly rest must be between 0 and 12 hours")
    try:
        hour, minute = (int(part) for part in str(settings["rest_start_time"]).split(":"))
        clock_time(hour, minute)
    except (ValueError, TypeError) as exc:
        raise ValueError("rest_start_time must use HH:MM") from exc
    try:
        ZoneInfo(str(settings["timezone"]))
    except (ZoneInfoNotFoundError, TypeError) as exc:
        raise ValueError("timezone must be a valid IANA timezone") from exc
    return {
        "pace_seconds_per_100m": pace,
        "rest_hours_per_night": rest_hours,
        "rest_start_time": f"{hour:02d}:{minute:02d}",
        "timezone": str(settings["timezone"]),
    }


def active_seconds_between(start, end, rest_hours_per_night, rest_start_local, timezone_name):
    """Return elapsed seconds excluding each scheduled local-night rest window."""
    if start.tzinfo is None or end.tzinfo is None:
        raise ValueError("start and end must be timezone-aware")
    if end <= start:
        return 0.0

    start_utc = start.astimezone(timezone.utc)
    end_utc = end.astimezone(timezone.utc)
    total_seconds = (end_utc - start_utc).total_seconds()
    rest_hours = float(rest_hours_per_night)
    if rest_hours <= 0:
        return total_seconds
    if rest_hours > 24:
        raise ValueError("rest_hours_per_night cannot exceed 24")

    zone = ZoneInfo(timezone_name)
    hour, minute = (int(part) for part in rest_start_local.split(":"))
    rest_time = clock_time(hour, minute)
    day = start.astimezone(zone).date() - timedelta(days=1)
    last_day = end.astimezone(zone).date()
    rest_seconds = 0.0

    while day <= last_day:
        local_start = datetime.combine(day, rest_time, tzinfo=zone)
        window_start = local_start.astimezone(timezone.utc)
        window_end = window_start + timedelta(hours=rest_hours)
        overlap_start = max(start_utc, window_start)
        overlap_end = min(end_utc, window_end)
        if overlap_end > overlap_start:
            rest_seconds += (overlap_end - overlap_start).total_seconds()
        day += timedelta(days=1)

    return max(0.0, total_seconds - rest_seconds)


def walking_finish_time(started_at, required_active_seconds, rest_hours_per_night, rest_start_local, timezone_name):
    """Estimate arrival while skipping scheduled local-night rest windows."""
    if started_at.tzinfo is None:
        raise ValueError("started_at must be timezone-aware")
    remaining = max(0.0, float(required_active_seconds))
    cursor = started_at.astimezone(timezone.utc)
    rest_hours = float(rest_hours_per_night)
    if remaining == 0 or rest_hours <= 0:
        return (cursor + timedelta(seconds=remaining)).astimezone(started_at.tzinfo)
    if rest_hours > 24:
        raise ValueError("rest_hours_per_night cannot exceed 24")

    zone = ZoneInfo(timezone_name)
    hour, minute = (int(part) for part in rest_start_local.split(":"))
    rest_time = clock_time(hour, minute)
    while remaining > 0:
        local_day = cursor.astimezone(zone).date()
        windows = []
        for offset in (-1, 0, 1):
            rest_day = local_day + timedelta(days=offset)
            local_start = datetime.combine(rest_day, rest_time, tzinfo=zone)
            window_start = local_start.astimezone(timezone.utc)
            window_end = window_start + timedelta(hours=rest_hours)
            if window_end > cursor:
                windows.append((window_start, window_end))
        if not windows:
            cursor += timedelta(seconds=remaining)
            break

        window_start, window_end = min(windows, key=lambda window: window[0])
        if cursor >= window_start:
            cursor = window_end
            continue

        active_until_rest = (window_start - cursor).total_seconds()
        if remaining <= active_until_rest:
            cursor += timedelta(seconds=remaining)
            remaining = 0
        else:
            remaining -= active_until_rest
            cursor = window_end

    return cursor.astimezone(started_at.tzinfo)


def _step_instruction(step):
    maneuver = step.get("maneuver") or {}
    kind = maneuver.get("type", "continue")
    modifier = maneuver.get("modifier")
    road = step.get("name") or ""

    if kind == "depart":
        instruction = "Start walking"
        if modifier:
            instruction += f" {modifier}"
        if road:
            instruction += f" on {road}"
        return instruction
    if kind == "arrive":
        return "Arrive at destination"
    if kind == "turn":
        instruction = f"Turn {modifier}" if modifier else "Turn"
        return f"{instruction} onto {road}" if road else instruction
    if kind in ("roundabout", "rotary", "roundabout turn"):
        exit_number = maneuver.get("exit")
        instruction = "Enter the roundabout"
        if exit_number:
            instruction += f" and take exit {exit_number}"
        return f"{instruction} onto {road}" if road else instruction

    labels = {
        "continue": "Continue",
        "new name": "Continue",
        "merge": "Merge",
        "fork": "Keep",
        "end of road": "At the end of the road, turn",
        "on ramp": "Take the ramp",
        "off ramp": "Take the exit ramp",
        "notification": "Continue",
    }
    instruction = labels.get(kind, kind.replace("_", " ").capitalize())
    if modifier and kind in ("merge", "fork", "end of road"):
        instruction += f" {modifier}"
    if road:
        instruction += f" onto {road}"
    return instruction


def parse_osrm_response(payload):
    """Normalize an OSRM foot-route response for the dashboard."""
    if payload.get("code") != "Ok":
        raise ValueError(payload.get("message") or payload.get("code") or "Routing failed")
    routes = payload.get("routes") or []
    if not routes:
        raise ValueError("No walking route was found")
    route = routes[0]
    geometry = (route.get("geometry") or {}).get("coordinates") or []
    if len(geometry) < 2:
        raise ValueError("Walking route has no usable map geometry")

    steps = []
    cumulative = 0.0
    for leg in route.get("legs") or []:
        for source_step in leg.get("steps") or []:
            distance = float(source_step.get("distance") or 0.0)
            duration = float(source_step.get("duration") or 0.0)
            step = {
                "instruction": _step_instruction(source_step),
                "distance_m": distance,
                "duration_s": duration,
                "name": source_step.get("name") or "",
                "maneuver_type": (source_step.get("maneuver") or {}).get("type", "continue"),
                "modifier": (source_step.get("maneuver") or {}).get("modifier"),
                "start_m": cumulative,
                "end_m": cumulative + distance,
            }
            steps.append(step)
            cumulative += distance

    return {
        "distance_m": float(route.get("distance") or 0.0),
        "duration_s": float(route.get("duration") or 0.0),
        "geometry": [[float(point[0]), float(point[1])] for point in geometry],
        "steps": steps,
    }


def position_at_distance(geometry, distance_m, total_distance_m):
    """Interpolate a [longitude, latitude] point along route geometry."""
    if not geometry:
        return None
    if len(geometry) == 1 or total_distance_m <= 0:
        return list(geometry[0])

    def segment_length(point_a, point_b):
        lon1, lat1 = map(math.radians, point_a)
        lon2, lat2 = map(math.radians, point_b)
        dlat = lat2 - lat1
        dlon = lon2 - lon1
        hav = math.sin(dlat / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2) ** 2
        return 2 * 6_371_008.8 * math.atan2(math.sqrt(hav), math.sqrt(max(0.0, 1 - hav)))

    lengths = [segment_length(a, b) for a, b in zip(geometry, geometry[1:])]
    geometry_length = sum(lengths)
    if geometry_length <= 0:
        return list(geometry[-1] if distance_m >= total_distance_m else geometry[0])

    target = min(max(0.0, distance_m / total_distance_m), 1.0) * geometry_length
    traversed = 0.0
    for index, length in enumerate(lengths):
        if target <= traversed + length or index == len(lengths) - 1:
            fraction = 0.0 if length <= 0 else (target - traversed) / length
            fraction = min(max(fraction, 0.0), 1.0)
            start = geometry[index]
            end = geometry[index + 1]
            return [start[0] + (end[0] - start[0]) * fraction,
                    start[1] + (end[1] - start[1]) * fraction]
        traversed += length
    return list(geometry[-1])


def trip_status(route, settings, started_at, now):
    """Build accumulated trip statistics and the simulated person's position."""
    total_distance = max(0.0, float(route.get("distance_m") or 0.0))
    estimated_arrival = None
    if started_at is None:
        effective_now = now
        elapsed = 0.0
        walking = 0.0
        walked = 0.0
    else:
        pace = float(settings.get("pace_seconds_per_100m", 90))
        rest_hours = float(settings.get("rest_hours_per_night", 6))
        rest_start = settings.get("rest_start_time", "23:00")
        zone_name = settings.get("timezone", "America/Argentina/Buenos_Aires")
        estimated_arrival = walking_finish_time(
            started_at,
            total_distance / 100.0 * pace,
            rest_hours,
            rest_start,
            zone_name,
        )
        effective_now = min(now.astimezone(timezone.utc), estimated_arrival.astimezone(timezone.utc))
        elapsed = max(0.0, (effective_now - started_at.astimezone(timezone.utc)).total_seconds())
        walking = active_seconds_between(
            started_at,
            effective_now,
            rest_hours,
            rest_start,
            zone_name,
        )
        walked = distance_for_active_seconds(walking, pace, total_distance)

    remaining = max(0.0, total_distance - walked)
    progress = 100.0 if total_distance > 0 and remaining == 0 else (walked / total_distance * 100 if total_distance else 0.0)
    steps = route.get("steps") or []
    current_step_index = None
    for index, step in enumerate(steps):
        if float(step.get("distance_m") or 0.0) > 0 and walked < float(step.get("end_m") or 0.0):
            current_step_index = index
            break
    if current_step_index is None and steps:
        current_step_index = len(steps) - 1

    resting_now = False
    if started_at is not None and now.astimezone(timezone.utc) < estimated_arrival.astimezone(timezone.utc):
        recent_active = active_seconds_between(
            now - timedelta(seconds=1),
            now,
            settings.get("rest_hours_per_night", 6),
            settings.get("rest_start_time", "23:00"),
            settings.get("timezone", "America/Argentina/Buenos_Aires"),
        )
        resting_now = recent_active < 0.5

    return {
        "started": started_at is not None,
        "elapsed_seconds": elapsed,
        "walking_seconds": walking,
        "rest_seconds": max(0.0, elapsed - walking),
        "distance_m": walked,
        "remaining_distance_m": remaining,
        "progress_percent": progress,
        "current_position": position_at_distance(route.get("geometry") or [], walked, total_distance),
        "current_step_index": current_step_index,
        "resting_now": resting_now,
        "completed": started_at is not None and now.astimezone(timezone.utc) >= estimated_arrival.astimezone(timezone.utc),
        "estimated_arrival_at": estimated_arrival.isoformat() if estimated_arrival else None,
    }


def distance_for_active_seconds(active_seconds, pace_seconds_per_100m, total_distance_m):
    """Return walked distance for active seconds, capped at the route end."""
    if pace_seconds_per_100m <= 0:
        raise ValueError("pace_seconds_per_100m must be positive")
    distance = max(0.0, active_seconds) * 100.0 / pace_seconds_per_100m
    return min(distance, max(0.0, total_distance_m))
