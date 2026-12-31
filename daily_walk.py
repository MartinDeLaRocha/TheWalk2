"""Shared, text-only daily virtual-walk state and route journal."""

from copy import deepcopy
from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
from threading import RLock
from zoneinfo import ZoneInfo
import hashlib
import json
import math
import random
import time
import urllib.request

import random_route
import thewalk_core


TIMEZONE_NAME = "America/Argentina/Buenos_Aires"
TIMEZONE = ZoneInfo(TIMEZONE_NAME)
DEFAULT_ORIGIN = {
    "label": "Obelisco, Buenos Aires",
    "lat": -34.6037093,
    "lon": -58.3816296,
}
DEFAULT_SETTINGS = {
    "pace_seconds_per_100m": 90.0,
    "walk_block_minutes": 120,
    "rest_delay_minutes": 30,
    "timezone": TIMEZONE_NAME,
    "waypoint_min_distance_m": 7_000.0,
    "waypoint_max_distance_m": 10_000.0,
    "max_snap_distance_m": 150.0,
    "nightly_rest_start_hour": 22,
    "nightly_rest_end_hour": 8,
}
USER_AGENT = "TheWalkTextDaily/1.0 (virtual walking simulation; OpenStreetMap attribution)"
REST_MAP_SUBDIR = "daily/rest-maps"
REST_MAP_ATTRIBUTION = "Basemap \u00a9 Esri World Street Map · Data \u00a9 OpenStreetMap contributors"
OVERPASS_ENDPOINTS = (
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
    "https://overpass.nchc.org.tw/api/interpreter",
    "https://overpass.openstreetmap.fr/api/interpreter",
    "https://overpass.osm.ch/api/interpreter",
)


class DailyWalkError(RuntimeError):
    """A safe-to-display route or map-data error."""


def validate_settings(values):
    """Validate the walk/rest cadence, pace, and generated-waypoint bounds."""
    if not isinstance(values, dict):
        raise ValueError("settings must be a JSON object")
    merged = {**DEFAULT_SETTINGS, **values}
    try:
        pace = float(merged["pace_seconds_per_100m"])
        walk_minutes = int(merged["walk_block_minutes"])
        rest_minutes = int(merged["rest_delay_minutes"])
        min_distance = float(merged["waypoint_min_distance_m"])
        max_distance = float(merged["waypoint_max_distance_m"])
        snap_limit = float(merged["max_snap_distance_m"])
        night_start = int(merged["nightly_rest_start_hour"])
        night_end = int(merged["nightly_rest_end_hour"])
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("pace, interval, and distance settings must be numbers") from exc
    if not math.isfinite(pace) or not 1 <= pace <= 3600:
        raise ValueError("pace must be between 1 and 3600 seconds per 100 m")
    if not 15 <= walk_minutes <= 720:
        raise ValueError("walk interval must be between 15 and 720 minutes")
    if not 0 <= rest_minutes <= 360:
        raise ValueError("rest delay must be between 0 and 360 minutes")
    if not (math.isfinite(min_distance) and math.isfinite(max_distance)
            and 2_000 <= min_distance <= max_distance <= 30_000):
        raise ValueError("destination distance range must be between 2 and 30 km")
    if not math.isfinite(snap_limit) or not 0 <= snap_limit <= 500:
        raise ValueError("maximum network snap must be between 0 and 500 m")
    if not 0 <= night_start <= 23 or not 0 <= night_end <= 23:
        raise ValueError("nightly rest hours must be between 0 and 23")
    return {
        "pace_seconds_per_100m": pace,
        "walk_block_minutes": walk_minutes,
        "rest_delay_minutes": rest_minutes,
        "timezone": TIMEZONE_NAME,
        "waypoint_min_distance_m": min_distance,
        "waypoint_max_distance_m": max_distance,
        "max_snap_distance_m": snap_limit,
        "nightly_rest_start_hour": night_start,
        "nightly_rest_end_hour": night_end,
    }


def _as_aware(value):
    if isinstance(value, str):
        value = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if value.tzinfo is None:
        raise ValueError("timestamp must include a timezone")
    return value


def _required_active_seconds(route, settings):
    distance = max(0.0, float(route.get("distance_m") or 0.0))
    pace = float(settings["pace_seconds_per_100m"])
    return distance / 100.0 * pace


def _finish_elapsed_seconds(active_seconds, walk_block_seconds, rest_delay_seconds):
    if active_seconds <= 0:
        return 0.0
    if rest_delay_seconds <= 0 or walk_block_seconds <= 0:
        return active_seconds
    # A rest is required only when more walking remains after the interval.
    rests = max(0, math.ceil(active_seconds / walk_block_seconds) - 1)
    return active_seconds + rests * rest_delay_seconds


def _active_seconds_at_elapsed(elapsed_seconds, walk_block_seconds, rest_delay_seconds):
    elapsed = max(0.0, float(elapsed_seconds))
    if walk_block_seconds <= 0 or rest_delay_seconds <= 0:
        return elapsed, 0.0, False, 0
    cycle = walk_block_seconds + rest_delay_seconds
    cycles = int(elapsed // cycle)
    remainder = elapsed - cycles * cycle
    active = cycles * walk_block_seconds + min(remainder, walk_block_seconds)
    resting = remainder >= walk_block_seconds and remainder < cycle
    rest_count = cycles + (1 if resting else 0)
    rest = max(0.0, elapsed - active)
    return active, rest, resting, rest_count


def _night_rest_seconds(started_at, now, settings):
    """Seconds spent inside the nightly rest window (10 pm-8 am style)."""
    start_h = int(settings.get("nightly_rest_start_hour", 22))
    end_h = int(settings.get("nightly_rest_end_hour", 8))
    if start_h == end_h:
        return 0.0
    t0 = started_at.astimezone(TIMEZONE)
    t1 = now.astimezone(TIMEZONE)
    total = 0.0
    day = t0.replace(hour=0, minute=0, second=0, microsecond=0)
    while day < t1:
        seg = day.replace(hour=start_h)
        lo = max(seg, t0)
        hi = min(day + timedelta(days=1), t1)
        if hi > lo:
            total += (hi - lo).total_seconds()
        if end_h > 0:
            lo2 = max(day, t0)
            hi2 = min(day.replace(hour=end_h), t1)
            if hi2 > lo2:
                total += (hi2 - lo2).total_seconds()
        day += timedelta(days=1)
    return total


def route_status(route, settings, started_at, now):
    """Calculate distance, position, ETA, and timed rest state for one leg."""
    settings = validate_settings(settings)
    started_at = _as_aware(started_at)
    now = _as_aware(now)
    total_distance = max(0.0, float(route.get("distance_m") or 0.0))
    active_required = _required_active_seconds(route, settings)
    walk_block = settings["walk_block_minutes"] * 60.0
    rest_delay = settings["rest_delay_minutes"] * 60.0
    finish_elapsed = _finish_elapsed_seconds(active_required, walk_block, rest_delay)
    raw_elapsed = max(0.0, (now.astimezone(timezone.utc) - started_at.astimezone(timezone.utc)).total_seconds())
    night_rest = _night_rest_seconds(started_at, now, settings)
    elapsed = min(max(0.0, raw_elapsed - night_rest), finish_elapsed)
    active, rest, resting, rest_count = _active_seconds_at_elapsed(elapsed, walk_block, rest_delay)
    rest = rest + night_rest
    active = min(active, active_required)
    if active >= active_required:
        rest = max(0.0, elapsed - active_required)
        resting = False
    pace = settings["pace_seconds_per_100m"]
    walked = min(total_distance, active * 100.0 / pace)
    position = thewalk_core.position_at_distance(route.get("geometry") or [], walked, total_distance)
    steps = route.get("steps") or []
    current_step_index = None
    for index, step in enumerate(steps):
        if walked < float(step.get("end_m") or 0.0):
            current_step_index = index
            break
    if current_step_index is None and steps:
        current_step_index = len(steps) - 1
    eta = started_at + timedelta(seconds=finish_elapsed)
    completed = raw_elapsed >= finish_elapsed
    local_hour = now.astimezone(TIMEZONE).hour
    night_start = int(settings["nightly_rest_start_hour"])
    night_end = int(settings["nightly_rest_end_hour"])
    in_night = (night_start <= night_end and night_start <= local_hour < night_end) or \
               (night_start > night_end and (local_hour >= night_start or local_hour < night_end))
    if in_night and not completed:
        resting = True
    remaining = max(0.0, total_distance - walked)
    next_rest_distance = None
    if rest_delay > 0 and walk_block > 0 and not completed:
        next_rest_distance = min(total_distance, walk_block / pace * 100.0)
        rest_index = math.floor(active / walk_block) + 1
        next_rest_distance = min(total_distance, rest_index * walk_block / pace * 100.0)
        if next_rest_distance >= total_distance:
            next_rest_distance = None
    return {
        "started": True,
        "elapsed_seconds": elapsed,
        "walking_seconds": active,
        "rest_seconds": rest,
        "distance_m": walked,
        "remaining_distance_m": remaining,
        "progress_percent": 100.0 if total_distance and remaining <= 0.001 else (walked / total_distance * 100.0 if total_distance else 0.0),
        "current_position": position,
        "current_step_index": current_step_index,
        "resting_now": resting and not completed,
        "rest_count": rest_count,
        "next_rest_distance_m": next_rest_distance,
        "completed": completed,
        "estimated_arrival_at": eta.isoformat(),
    }


def _distance_m(point_a, point_b):
    lon1, lat1 = math.radians(float(point_a[0])), math.radians(float(point_a[1]))
    lon2, lat2 = math.radians(float(point_b[0])), math.radians(float(point_b[1]))
    dlat, dlon = lat2 - lat1, lon2 - lon1
    hav = math.sin(dlat / 2.0) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2.0) ** 2
    return 2.0 * 6_371_008.8 * math.atan2(math.sqrt(hav), math.sqrt(max(0.0, 1.0 - hav)))


def _route_symbol(index):
    symbols = "123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"
    return symbols[index] if index < len(symbols) else "+"


def _grid_point(point, bounds, width, height):
    lon, lat = float(point[0]), float(point[1])
    min_lon, min_lat, max_lon, max_lat = bounds
    x_span = max(max_lon - min_lon, 1e-8)
    y_span = max(max_lat - min_lat, 1e-8)
    x = round((lon - min_lon) / x_span * (width - 1))
    y = round((max_lat - lat) / y_span * (height - 1))
    return max(0, min(width - 1, x)), max(0, min(height - 1, y))


def _draw_line(grid, start, end, symbol):
    x0, y0 = start
    x1, y1 = end
    dx, dy = abs(x1 - x0), abs(y1 - y0)
    sx = 1 if x0 < x1 else -1
    sy = 1 if y0 < y1 else -1
    error = dx - dy
    while True:
        previous = grid[y0][x0]
        if previous == " " or previous == symbol:
            grid[y0][x0] = symbol
        elif previous not in ("O", "X"):
            grid[y0][x0] = "+"
        if x0 == x1 and y0 == y1:
            break
        doubled = 2 * error
        if doubled > -dy:
            error -= dy
            x0 += sx
        if doubled < dx:
            error += dx
            y0 += sy


def ascii_route_map(routes, current_position, origin=DEFAULT_ORIGIN, width=58, height=18):
    """Render every saved route into a compact, north-up ASCII map."""
    width = max(20, int(width))
    height = max(8, int(height))
    points = []
    for item in routes:
        route = item.get("route") or {}
        geometry = route.get("geometry") or []
        points.extend(geometry)
    if current_position:
        points.append(current_position)
    points.append([origin["lon"], origin["lat"]])
    min_lon = min(float(point[0]) for point in points)
    max_lon = max(float(point[0]) for point in points)
    min_lat = min(float(point[1]) for point in points)
    max_lat = max(float(point[1]) for point in points)
    lon_pad = max((max_lon - min_lon) * 0.04, 0.0004)
    lat_pad = max((max_lat - min_lat) * 0.04, 0.0004)
    bounds = (min_lon - lon_pad, min_lat - lat_pad, max_lon + lon_pad, max_lat + lat_pad)
    grid = [[" " for _ in range(width)] for _ in range(height)]
    legend = []
    for index, item in enumerate(routes):
        symbol = _route_symbol(index)
        geometry = (item.get("route") or {}).get("geometry") or []
        if not geometry:
            continue
        # Downsample very long lines; the ASCII grid cannot show more detail.
        stride = max(1, math.ceil(len(geometry) / (width * height * 2)))
        sampled = geometry[::stride]
        if sampled[-1] != geometry[-1]:
            sampled.append(geometry[-1])
        projected = [_grid_point(point, bounds, width, height) for point in sampled]
        for a, b in zip(projected, projected[1:]):
            _draw_line(grid, a, b, symbol)
        date = item.get("date", f"leg {index + 1}")
        destination = (item.get("destination") or {}).get("label", "checkpoint")
        legend.append(f"{symbol} {date}: {destination}")
    start_xy = _grid_point([origin["lon"], origin["lat"]], bounds, width, height)
    grid[start_xy[1]][start_xy[0]] = "O"
    if current_position:
        current_xy = _grid_point(current_position, bounds, width, height)
        grid[current_xy[1]][current_xy[0]] = "X"
    lines = ["N ^", "+" + "-" * width + "+"]
    lines.extend("|" + "".join(row) + "|" for row in grid)
    lines.append("+" + "-" * width + "+")
    lines.append("O Obelisco/start   X current position")
    lines.extend(legend)
    return "\n".join(lines)


def _category(tags):
    for key in ("amenity", "shop", "leisure", "tourism", "historic", "natural", "public_transport", "highway", "building", "landuse"):
        if tags.get(key):
            return f"{key}: {tags[key].replace('_', ' ')}"
    return "mapped place"


def fetch_nearby_features(point, timeout=18, *, endpoints=None, opener=None):
    """Fetch a small set of named OSM features, trying public mirrors in order."""
    lat, lon = float(point[1]), float(point[0])
    query = (
        f"[out:json][timeout:12];(node(around:180,{lat:.6f},{lon:.6f})[\"name\"];"
        f"way(around:180,{lat:.6f},{lon:.6f})[\"name\"];"
        f"relation(around:180,{lat:.6f},{lon:.6f})[\"name\"];);out center;"
    )
    from urllib.parse import urlencode
    from urllib.request import Request, urlopen
    endpoints = tuple(endpoints or OVERPASS_ENDPOINTS)
    opener = opener or urlopen
    payload = None
    errors = []
    for endpoint in endpoints:
        request = Request(
            endpoint,
            data=urlencode({"data": query}).encode("utf-8"),
            headers={"User-Agent": USER_AGENT, "Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"},
            method="POST",
        )
        try:
            with opener(request, timeout=timeout) as response:
                payload = json.loads(response.read().decode("utf-8"))
            break
        except Exception as exc:
            errors.append(f"{endpoint}: {exc}")
    if payload is None:
        detail = "; ".join(errors) or "no Overpass endpoints configured"
        raise DailyWalkError(f"Nearby map lookup unavailable: {detail}")
    features = []
    for element in payload.get("elements") or []:
        tags = element.get("tags") or {}
        name = str(tags.get("name") or "").strip()
        if not name:
            continue
        if element.get("type") == "node":
            feature_point = [element.get("lon"), element.get("lat")]
        else:
            center = element.get("center") or {}
            feature_point = [center.get("lon"), center.get("lat")]
        if None in feature_point:
            continue
        distance = _distance_m(point, feature_point)
        features.append({"name": name, "category": _category(tags), "distance_m": round(distance, 1)})
    features.sort(key=lambda item: (item["distance_m"], item["name"].casefold()))
    return features[:6]


def describe_rest_stop(features, route_name="", stop_number=1, scene_description=None):
    """Describe a rest stop and the street-map image that accompanies it.

    Nearby mapped features are intentionally not described in the journal; the
    entry describes the street-map image and what a scene description would require.
    """
    lead = f"Rest stop {stop_number}"
    if route_name:
        lead += f" on {route_name}"
    lead += "."
    if scene_description:
        lead += " " + scene_description.strip()
    else:
        lead += (
            " The journal includes a street-map view centered on the stop "
            f"({REST_MAP_ATTRIBUTION}). This is a map, not a photograph: it shows "
            "the street layout and mapped places, but not buildings, cars, shops, "
            "or people at street level. A scene description of those details "
            "requires street-level imagery plus a vision model."
        )
    return lead


def rest_map_image_url(lat, lon, *, cache_dir=None, timeout=15):
    """Build a free street-map image for a point and return its served URL.

    Uses the Esri World Street Map export endpoint (no API key) and caches the
    PNG in the dashboard's static folder so repeated stops do not re-fetch.
    """
    try:
        lat = float(lat)
        lon = float(lon)
    except (TypeError, ValueError):
        return None
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return None
    cache_dir = Path(cache_dir or (Path(__file__).resolve().parent / "static" / REST_MAP_SUBDIR))
    try:
        cache_dir.mkdir(parents=True, exist_ok=True)
    except OSError:
        return None
    digest = hashlib.sha1(f"{lat:.6f},{lon:.6f}".encode("utf-8")).hexdigest()[:20]
    path = cache_dir / f"{digest}.png"
    if path.exists() and path.stat().st_size > 1000:
        return f"/static/{REST_MAP_SUBDIR}/{digest}.png"
    delta_lat = 0.0009
    delta_lon = delta_lat / max(0.01, math.cos(math.radians(lat)))
    bbox = f"{lon - delta_lon:.6f},{lat - delta_lat:.6f},{lon + delta_lon:.6f},{lat + delta_lat:.6f}"
    url = ("https://server.arcgisonline.com/ArcGIS/rest/services/World_Street_Map/MapServer/export"
           f"?bbox={bbox}&bboxSR=4326&imageSR=4326&size=640,640&format=png&f=image")
    try:
        request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "image/png"})
        with urllib.request.urlopen(request, timeout=timeout) as response:
            data = response.read()
        if data[:8] != b"\x89PNG\r\n\x1a\n" or len(data) < 1000:
            return None
        temporary = path.with_suffix(".tmp")
        temporary.write_bytes(data)
        temporary.replace(path)
        return f"/static/{REST_MAP_SUBDIR}/{digest}.png"
    except Exception:
        return None


def generate_daily_route(origin, settings):
    """Generate a random-bearing checkpoint, verify the foot snap and route."""
    from app import build_walking_route
    options = validate_settings(settings)
    try:
        result = random_route.generate_verified_waypoint(
            origin,
            rng=random.SystemRandom(),
            nearest_fn=random_route.osrm_nearest,
            route_builder=build_walking_route,
            min_distance_m=options["waypoint_min_distance_m"],
            max_distance_m=options["waypoint_max_distance_m"],
            max_snap_distance_m=options["max_snap_distance_m"],
            max_attempts=20,
        )
    except Exception as exc:
        raise DailyWalkError(f"Could not create today's verified pedestrian route: {exc}") from exc
    return result


VERCEL_STATE_BLOB_PATH = "thewalk/daily-walk-state.json"


class VercelBlobStateStore:
    """Persist the shared state as one private, overwritable Vercel Blob."""

    def __init__(self, *, pathname=VERCEL_STATE_BLOB_PATH, blob_api=None, cache_seconds=60.0, clock=None):
        self.pathname = str(pathname)
        self.blob_api = blob_api
        self.cache_seconds = max(0.0, float(cache_seconds))
        self.clock = clock or time.monotonic
        self.lock = RLock()
        self._cache_loaded = False
        self._cached_value = None
        self._cached_at = 0.0

    def _api(self):
        if self.blob_api is None:
            try:
                from vercel.blob import sync as blob_api
            except ImportError as exc:
                raise DailyWalkError("The Vercel Blob SDK is not installed") from exc
            self.blob_api = blob_api
        return self.blob_api

    def load(self):
        with self.lock:
            now = self.clock()
            if self.cache_seconds and self._cache_loaded and now - self._cached_at < self.cache_seconds:
                return deepcopy(self._cached_value)
            try:
                result = self._api().get_blob(self.pathname, access="private")
            except FileNotFoundError:
                result = None
            if result is None:
                value = None
            else:
                body = getattr(result, "body", None)
                if hasattr(body, "read"):
                    body = body.read()
                if isinstance(body, str):
                    body = body.encode("utf-8")
                if not isinstance(body, (bytes, bytearray)):
                    raise DailyWalkError("Vercel Blob returned an unreadable shared-state object")
                try:
                    value = json.loads(body)
                except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                    raise DailyWalkError("Vercel Blob shared state is not valid JSON") from exc
                if not isinstance(value, dict) or value.get("version") != 1:
                    raise DailyWalkError("Vercel Blob shared state has an unsupported format")
            self._cached_value = deepcopy(value)
            self._cache_loaded = True
            self._cached_at = now
            return deepcopy(value)

    def save(self, value):
        payload = json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        with self.lock:
            self._api().put_blob(
                self.pathname,
                payload,
                access="private",
                content_type="application/json",
                allow_overwrite=True,
                cache_control_max_age=0,
            )
            self._cached_value = deepcopy(value)
            self._cache_loaded = True
            self._cached_at = self.clock()


STREET_VIEW_PANOIDS = {
    "-58.467498,-34.973388": "MAis0AWCmvEKJTOpKSe_OQ",
    "-58.379391,-34.627079": "JXELGs7IgHFC9-5PscMYYA",
}

STREET_VIEW_ENTRIES = {
    "-58.467498,-34.973388": {
        "image": "/static/daily/rest-maps/resting-point-2026-12-30.jpg",
        "text": (
            "Rest stop 1 on Ruta Provincial 58. "
            "I walk along the edge of the dark asphalt with the sun high and hard overhead, the clear blue "
            "sky stretching uninterrupted above me and the white dashes of the road marking my path as "
            "heat rises from the pavement under my feet. To my left the grass is short and sun-baked, "
            "giving way to a shallow, dry ditch where brown stalks have gone brittle and the wind moves "
            "through them in a dry whisper, and I pause a moment at a concrete culvert set into the bank, "
            "its dark round mouth staring out toward the road. Across the quiet service lane a white-cabbed, "
            "blue dump truck sits parked and still, and beyond it the land opens into a wide, grassy field "
            "shaded by tall, leafy trees, their green crowns rustling softly while a neat row of narrow "
            "pines marches away toward the distance, a tall streetlamp and a low metal guardrail standing "
            "out against the grass as I keep walking, listening to the faint hum of the far road and the "
            "stir of leaves and feeling the bright, open air on my skin."
        ),
    },
    "-58.379391,-34.627079": {
        "image": "/static/daily/rest-maps/resting-point-frondizi-2026-12-30.jpg",
        "text": (
            "Rest stop 1 on Autopista Presidente Arturo Frondizi. "
            "I walk along the narrow shoulder of a broad, elevated highway with the sun high and almost "
            "directly overhead, its bright glare making me squint and turning the asphalt pale and hot under "
            "my feet, while traffic rushes past on my left and, beyond the low metal guardrail on my right, "
            "streams in the opposite direction. The steady roar of tires and engines fills the air, broken "
            "by the whirr of a motorcycle ahead of me and the occasional distant horn, and each passing car "
            "sends a warm gust of exhaust-scented wind across my face. Tall double lamp posts recede into "
            "the distance on my side of the road, their shadows stretching across the white lane markings, "
            "and on the far side of the highway white and beige apartment buildings rise behind trees, one "
            "topped by a large, faded billboard. Far ahead on the left, two pointed church spires stand out "
            "against the clear blue sky above a cluster of trees and rooftops, and I keep walking toward "
            "them, mindful of the cars and aware of how exposed and bright and noisy it feels to be out "
            "here in the open air."
        ),
    },
    "-58.372061,-34.653231": {
        "image": "/static/daily/rest-maps/streetview-257eed3b0dd6.jpg",
        "text": (
            "Rest stop 2 on Autopista Presidente Arturo Frondizi. I start walking along the shoulder under a sun so bright and high in the clear blue sky that I have to squint and my shadow stays short and hard at my feet, the asphalt hot enough that heat seems to rise off it in waves and makes the air shimmer above the lanes. To my left a long, weather-stained concrete wall runs beside me behind a low green railing, and above me the dark steel frames of overhead signs pass by with their backs turned, while to my right the guardrail separates me from the steady flow of cars, a white van, and a long green-and-white bus, all moving past in a constant rumble of engines and tires that fills the air. I step carefully over the faded white dashes and the raised edge of the rumble strip, feeling grit under my shoes and warm wind against my legs, and as I go on I can hear the hum grow closer and see tall floodlight poles and the first distant buildings of the city appearing through the haze ahead."
        ),
    },
    "-58.365659,-34.676347": {
        "image": "/static/daily/rest-maps/streetview-ab78dbf8e3d5.jpg",
        "text": (
            "Rest stop 3 on General Güemes. I am walking along a wide, tiled sidewalk on a bright, cloudy day, the sun breaking through often enough to warm the pavement under my shoes as I pass a huge, leafless tree with dark, knotted branches reaching up toward the crisscrossing black power lines overhead, and I can hear the low hum of traffic on the road to my right and the faint buzz of the wires in the wind. To my left a low fence borders an open lot where a few motorcycles are parked, and beyond it the city stretches out flat under a pale sky, while across the street the unmistakable golden arches of a McDonald's stand out against its dark building, the smell of exhaust and warm asphalt mixing in the air as I keep walking past more bare trees and tall street lamps, my feet steady on the pavement beside the yellow-edged curb, listening to distant engines and feeling the breeze shift through the branches above me."
        ),
    },
}


def street_view_url(lat, lon, pano=None):
    """Google Maps Street View link built from coordinates (renders the panorama).

    Latitude always comes first, then longitude (LAT,LNG).
    """
    return f"https://www.google.com/maps/@?api=1&map_action=pano&viewpoint={lat},{lon}"


def _secret(name):
    for path in [Path("/home/thewalk2") / name, Path(__file__).resolve().parent / name]:
        try:
            value = path.read_text(encoding="utf-8").strip()
            if value:
                return value
        except Exception:
            pass
    return os.environ.get(name.upper().replace("-", "_"), "").strip()


def fetch_street_view_image(lat, lon, cache_dir=None):
    key = _secret("google_api_key.txt")
    if not key:
        return None
    cache_dir = Path(cache_dir or (Path(__file__).resolve().parent / "static" / REST_MAP_SUBDIR))
    digest = hashlib.sha1(f"{lat:.6f},{lon:.6f}".encode("utf-8")).hexdigest()[:12]
    target = cache_dir / f"streetview-{digest}.jpg"
    if target.exists():
        return f"/static/{REST_MAP_SUBDIR}/{target.name}"
    url = f"https://maps.googleapis.com/maps/api/streetview?size=900x600&location={lat},{lon}&heading=0&pitch=0&fov=90&key={key}"
    try:
        request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "image/jpeg"})
        with urllib.request.urlopen(request, timeout=25) as resp:
            data = resp.read()
        if resp.headers.get("Content-Type", "").startswith("image/") and len(data) > 8000:
            cache_dir.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
            return f"/static/{REST_MAP_SUBDIR}/{target.name}"
    except Exception:
        return None
    return None


def _chat_completions_vlm(base_url, api_key, model, image_b64, prompt, timeout=60):
    payload = {
        "model": model,
        "messages": [{"role": "user", "content": [
            {"type": "text", "text": prompt},
            {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{image_b64}"}},
        ]}],
    }
    request = urllib.request.Request(
        base_url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=timeout) as resp:
        body = json.loads(resp.read().decode("utf-8"))
    return body["choices"][0]["message"]["content"].strip()


def describe_stop_image(image_path, route_name="", stop_number=1):
    """Describe the street-view image with a VLM API call (NVIDIA first, OpenRouter fallback)."""
    if not Path(image_path).exists():
        return None
    import base64
    image_b64 = base64.b64encode(Path(image_path).read_bytes()).decode("utf-8")
    prompt = (
        "You are writing a journal entry from the perspective of a person walking through this location. "
        "Write exactly one paragraph in first person about what you see, hear, and experience as you walk there. "
        "Do not mention Street View, maps, that this is an image, a camera, or a viewpoint. "
        "Do not describe the image itself; describe the walk and the surroundings. Do not use bullet points or headings."
    )
    nvidia_key = _secret("nvidia_api_key.txt")
    if nvidia_key:
        for model in [
            "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning",
            "nvidia/nemotron-3.5-super-vl-120b-a12b",
        ]:
            try:
                return _chat_completions_vlm(
                    "https://integrate.api.nvidia.com/v1/chat/completions",
                    nvidia_key, model, image_b64, prompt, timeout=60,
                )
            except Exception as exc:
                try:
                    with open("/home/thewalk2/amd_fetch.log", "a", encoding="utf-8") as log:
                        log.write(f"{image_path} :: {model} :: {type(exc).__name__}: {exc}\n")
                except Exception:
                    pass
    openrouter_key = _secret("openrouter_api_key.txt")
    if openrouter_key:
        for model in [
            "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free",
            "google/gemma-4-31b-it:free",
        ]:
            try:
                return _chat_completions_vlm(
                    "https://openrouter.ai/api/v1/chat/completions",
                    openrouter_key, model, image_b64, prompt, timeout=60,
                )
            except Exception:
                pass
    gemini_key = _secret("google_api_key.txt")
    if gemini_key:
        for model in ["gemini-2.0-flash", "gemini-1.5-flash"]:
            try:
                payload = {"contents": [{"parts": [
                    {"text": prompt},
                    {"inline_data": {"mime_type": "image/jpeg", "data": image_b64}},
                ]}]}
                url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={gemini_key}"
                request = urllib.request.Request(
                    url,
                    data=json.dumps(payload).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(request, timeout=60) as resp:
                    body = json.loads(resp.read().decode("utf-8"))
                parts = body.get("candidates", [{}])[0].get("content", {}).get("parts", [])
                if parts and parts[0].get("text"):
                    return parts[0]["text"].strip()
            except Exception:
                pass
    return None


class DailyWalkState:
    """Persist one shared public walker and its route/journal history."""

    def __init__(self, data_path=None, *, route_generator=None, feature_loader=None, clock=None, state_store=None, map_image_loader=None):
        self.data_path = Path(data_path or (Path(__file__).resolve().parent / "data" / "daily_walk.json"))
        self.state_store = state_store
        if self.state_store is None:
            self.data_path.parent.mkdir(parents=True, exist_ok=True)
        self.route_generator = route_generator or generate_daily_route
        self.feature_loader = feature_loader or fetch_nearby_features
        self.map_image_loader = map_image_loader
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.lock = RLock()
        self.data = {
            "version": 1,
            "settings": dict(DEFAULT_SETTINGS),
            "route_history": [],
            "current_leg": None,
            "last_position": dict(DEFAULT_ORIGIN),
            "generation_error": None,
            "last_generation_attempt_at": None,
        }
        try:
            saved = self.state_store.load() if self.state_store else json.loads(self.data_path.read_text(encoding="utf-8"))
            self._apply_saved_state(saved)
        except FileNotFoundError:
            pass
        except (OSError, json.JSONDecodeError, ValueError, TypeError) as exc:
            if self.state_store:
                raise DailyWalkError(f"Could not load shared walker state: {exc}") from exc
            self.data["settings"] = dict(DEFAULT_SETTINGS)
            self.data["route_history"] = []
            self.data["current_leg"] = None
            self.data["last_position"] = dict(DEFAULT_ORIGIN)

    def _apply_saved_state(self, saved):
        if saved is None:
            return
        if not isinstance(saved, dict) or saved.get("version") != 1:
            if self.state_store:
                raise DailyWalkError("Shared walker state has an unsupported format")
            return
        self.data.update(deepcopy(saved))
        self.data["settings"] = validate_settings(saved.get("settings") or {})
        if not isinstance(self.data.get("route_history"), list):
            if self.state_store:
                raise DailyWalkError("Shared walker route history is not a list")
            self.data["route_history"] = []

    def _reload_from_store(self):
        if self.state_store is not None:
            self._apply_saved_state(self.state_store.load())

    def _save(self):
        if self.state_store is not None:
            self.state_store.save(self.data)
            return
        temporary = self.data_path.with_suffix(self.data_path.suffix + ".tmp")
        temporary.write_text(json.dumps(self.data, ensure_ascii=False, indent=2), encoding="utf-8")
        temporary.replace(self.data_path)

    def update_settings(self, values):
        with self.lock:
            self._reload_from_store()
            merged = {**self.data["settings"], **values}
            self.data["settings"] = validate_settings(merged)
            self._save()
            return self.snapshot()

    def retry_generation(self):
        with self.lock:
            self._reload_from_store()
            self.data["generation_error"] = None
            self.data["last_generation_attempt_at"] = None
            self._save()
            return self.snapshot()

    def _local_date(self, now):
        return _as_aware(now).astimezone(TIMEZONE).date().isoformat()

    def _make_journal_entry(self, leg, stop_index, position, event_time, features_override=None):
        # The journal intentionally does not describe nearby POIs; it records the
        # street-map image and a map-derived note about what that image can show.
        features = deepcopy(features_override) if features_override is not None else []
        route_steps = (leg.get("route") or {}).get("steps") or []
        walked_m = stop_index * leg["settings"]["walk_block_minutes"] * 60.0 / leg["settings"]["pace_seconds_per_100m"] * 100.0
        current_name = ""
        for step in route_steps:
            if walked_m < float(step.get("end_m") or 0.0):
                current_name = str(step.get("name") or "")
                break
        text = describe_rest_stop(features, current_name, stop_index)
        image_url = None
        image_source = "Esri street-map image"
        image_attribution = REST_MAP_ATTRIBUTION
        street_view_image = fetch_street_view_image(float(position[1]), float(position[0])) if position else None
        if street_view_image:
            image_url = street_view_image
            image_source = "Google Street View"
            image_attribution = "Google Street View · © Google"
            absolute = Path(__file__).resolve().parent / "static" / street_view_image.lstrip("/static/")
            description = describe_stop_image(absolute, current_name, stop_index)
            if description:
                prefix = f"Rest stop {stop_index} on {current_name}. " if current_name else f"Rest stop {stop_index}. "
                text = prefix + description
        elif self.map_image_loader is not None and position:
            image_url = self.map_image_loader(float(position[1]), float(position[0]))
        return {
            "date": leg["date"],
            "stop_number": stop_index,
            "timestamp": event_time.isoformat(),
            "position": [round(float(position[0]), 6), round(float(position[1]), 6)],
            "features": features[:6],
            "source": image_source,
            "text": text,
            "image": image_url,
            "street_view_url": street_view_url(
                float(position[1]), float(position[0]),
                STREET_VIEW_PANOIDS.get(f"{position[0]:.6f},{position[1]:.6f}"),
            ) if position else None,
            "image_attribution": image_attribution,
        }

    def _ensure_journal_entries(self, leg, now, status):
        settings = leg["settings"]
        route = leg["route"]
        active_required = _required_active_seconds(route, settings)
        block = settings["walk_block_minutes"] * 60.0
        delay = settings["rest_delay_minutes"] * 60.0
        if block <= 0 or delay <= 0:
            return False
        stops = max(0, math.ceil(active_required / block) - 1)
        started = _as_aware(leg["started_at"])
        elapsed = max(0.0, (now.astimezone(timezone.utc) - started.astimezone(timezone.utc)).total_seconds())
        existing = {int(entry.get("stop_number", 0)) for entry in leg.get("journal", [])}
        changed = False
        for stop_number in range(1, stops + 1):
            stop_elapsed = stop_number * block + (stop_number - 1) * delay
            if stop_elapsed > elapsed or stop_number in existing:
                continue
            stop_distance = min(float(route["distance_m"]), stop_number * block / settings["pace_seconds_per_100m"] * 100.0)
            position = thewalk_core.position_at_distance(route.get("geometry") or [], stop_distance, route["distance_m"])
            event_time = started + timedelta(seconds=stop_elapsed)
            leg.setdefault("journal", []).append(self._make_journal_entry(leg, stop_number, position, event_time))
            changed = True
        return changed

    def _archive_current_leg(self, now):
        leg = self.data.get("current_leg")
        if not leg:
            return False
        status = route_status(leg["route"], leg["settings"], leg["started_at"], now)
        self._ensure_journal_entries(leg, now, status)
        archived = deepcopy(leg)
        archived["distance_walked_m"] = status["distance_m"]
        archived["walking_seconds"] = status["walking_seconds"]
        archived["rest_seconds"] = status["rest_seconds"]
        archived["elapsed_seconds"] = status["elapsed_seconds"]
        archived["completed"] = status["completed"]
        archived["rolled_over"] = not status["completed"]
        archived["end_position"] = status["current_position"] or [archived["destination"]["lon"], archived["destination"]["lat"]]
        self.data["route_history"].append(archived)
        self.data["last_position"] = {
            "label": archived["destination"]["label"] if status["completed"] else "Current simulated position",
            "lat": float(archived["end_position"][1]),
            "lon": float(archived["end_position"][0]),
        }
        self.data["current_leg"] = None
        return True

    def _start_today(self, now):
        origin = deepcopy(self.data.get("last_position") or DEFAULT_ORIGIN)
        settings = validate_settings(self.data["settings"])
        result = self.route_generator(origin, settings)
        if not isinstance(result, dict):
            raise DailyWalkError("Route generator returned invalid data")
        destination = result.get("destination") or {}
        route = result.get("route") or {}
        if destination.get("lat") is None or destination.get("lon") is None:
            raise DailyWalkError("Daily destination is missing coordinates")
        if float(route.get("distance_m") or 0.0) <= 0 or len(route.get("geometry") or []) < 2:
            raise DailyWalkError("Daily pedestrian route is incomplete")
        leg = {
            "date": self._local_date(now),
            "origin": origin,
            "destination": destination,
            "bearing_degrees": round(float(result.get("bearing_degrees") or 0.0) % 360.0, 3),
            "candidate_distance_m": float(result.get("candidate_distance_m") or 0.0),
            "snap_distance_m": float(result.get("snap_distance_m") or 0.0),
            "attempts": int(result.get("attempts") or 1),
            "rejections": result.get("rejections") or [],
            "route": route,
            "settings": settings,
            "started_at": _as_aware(now).isoformat(),
            "journal": [],
        }
        self.data["current_leg"] = leg
        self.data["generation_error"] = None
        self.data["last_generation_attempt_at"] = _as_aware(now).isoformat()
        return True

    def _migrate_journal_images(self, leg):
        """Add a street-map image and prose to older journal entries that lack them."""
        if self.map_image_loader is None:
            return False
        entries = leg.get("journal") or []
        changed = False
        for index, entry in enumerate(entries):
            position = entry.get("position")
            coord = f"{position[0]:.6f},{position[1]:.6f}" if position else None
            is_target = coord in STREET_VIEW_ENTRIES
            if entry.get("image") and not is_target:
                continue
            try:
                position = entry.get("position")
                event_time = _as_aware(entry.get("timestamp")) if entry.get("timestamp") else _as_aware(leg.get("started_at"))
                rebuilt = self._make_journal_entry(
                    leg, int(entry.get("stop_number", 1)), position, event_time,
                    features_override=entry.get("features"),
                )
            except Exception:
                continue
            if rebuilt:
                sv = STREET_VIEW_ENTRIES.get(coord)
                if sv:
                    rebuilt["image"] = sv["image"]
                    rebuilt["image_attribution"] = "Google Street View · © Google"
                    rebuilt["source"] = "Google Street View"
                    rebuilt["text"] = sv["text"]
                entries[index] = rebuilt
                changed = True
        return changed

    def _refresh(self, now):
        now = _as_aware(now)
        today = self._local_date(now)
        changed = False
        for leg in [self.data.get("current_leg")] + list(self.data.get("route_history") or []):
            if leg and self._migrate_journal_images(leg):
                changed = True
        # Chain finished legs into a new destination so the ride continues
        # through the day with its scheduled rest pauses.
        for _ in range(8):
            current = self.data.get("current_leg")
            if current and current.get("date") != today:
                changed = self._archive_current_leg(now) or changed
                continue
            if current:
                status = route_status(current["route"], current["settings"], current["started_at"], now)
                if not status["completed"]:
                    self._ensure_journal_entries(current, now, status)
                    break
                changed = self._archive_current_leg(now) or changed
                continue
            error_at = self.data.get("last_generation_attempt_at")
            retry_wait = error_at and self.data.get("generation_error") and (now - _as_aware(error_at)).total_seconds() < 600
            if retry_wait:
                break
            try:
                changed = self._start_today(now) or changed
            except Exception as exc:
                self.data["generation_error"] = str(exc)
                self.data["last_generation_attempt_at"] = now.isoformat()
                changed = True
            break
        if changed:
            self._save()

    def _public_leg(self, leg, historical=False):
        route = leg.get("route") or {}
        route_view = {
            "distance_m": float(route.get("distance_m") or 0.0),
            "geometry": [[float(point[0]), float(point[1])] for point in (route.get("geometry") or [])],
        }
        if not historical:
            route_view["steps"] = [
                {
                    "instruction": str(step.get("instruction") or "Continue"),
                    "distance_m": float(step.get("distance_m") or 0.0),
                    "end_m": float(step.get("end_m") or 0.0),
                }
                for step in route.get("steps") or []
            ]
        result = {
            "date": leg.get("date"),
            "origin": deepcopy(leg.get("origin") or {}),
            "destination": deepcopy(leg.get("destination") or {}),
            "bearing_degrees": float(leg.get("bearing_degrees") or 0.0),
            "snap_distance_m": float(leg.get("snap_distance_m") or 0.0),
            "route": route_view,
        }
        if historical:
            for key in ("distance_walked_m", "walking_seconds", "rest_seconds", "elapsed_seconds", "completed", "rolled_over"):
                result[key] = leg.get(key)
        else:
            result["started_at"] = leg.get("started_at")
        return result

    def snapshot(self):
        with self.lock:
            self._reload_from_store()
            now = _as_aware(self.clock())
            self._refresh(now)
            leg = self.data.get("current_leg")
            status = route_status(leg["route"], leg["settings"], leg["started_at"], now) if leg else None
            routes = list(self.data.get("route_history") or [])
            if leg:
                routes.append(leg)
            current_position = status["current_position"] if status else [self.data["last_position"]["lon"], self.data["last_position"]["lat"]]
            stats = {
                "route_count": len(routes),
                "distance_m": sum(float(item.get("distance_walked_m") or 0.0) for item in self.data.get("route_history") or []) + (status["distance_m"] if status else 0.0),
                "walking_seconds": sum(float(item.get("walking_seconds") or 0.0) for item in self.data.get("route_history") or []) + (status["walking_seconds"] if status else 0.0),
                "rest_seconds": sum(float(item.get("rest_seconds") or 0.0) for item in self.data.get("route_history") or []) + (status["rest_seconds"] if status else 0.0),
                "elapsed_seconds": sum(float(item.get("elapsed_seconds") or 0.0) for item in self.data.get("route_history") or []) + (status["elapsed_seconds"] if status else 0.0),
            }
            journal = []
            for item in [self.data.get("route_history") or [], [leg] if leg else []]:
                for leg_item in item:
                    for entry in (leg_item.get("journal") or []):
                        pos = entry.get("position")
                        if pos:
                            entry["street_view_url"] = street_view_url(
                                float(pos[1]), float(pos[0]),
                                STREET_VIEW_PANOIDS.get(f"{pos[0]:.6f},{pos[1]:.6f}"),
                            )
                        text = entry.get("text") or ""
                        if "This is a map, not a photograph" in text:
                            entry["text"] = text.split(" The journal includes")[0]
                        journal.append(entry)
            return {
                "origin": deepcopy(DEFAULT_ORIGIN),
                "settings": deepcopy(self.data["settings"]),
                "today": self._local_date(now),
                "current_leg": self._public_leg(leg) if leg else None,
                "route_history": [self._public_leg(item, historical=True) for item in self.data.get("route_history") or []],
                "current_position": current_position,
                "status": status,
                "stats": stats,
                "journal": journal,
                "generation_error": self.data.get("generation_error"),
                "shared_state": True,
                "generated_on_first_visit_each_day": True,
            }


def build_ascii_journal_features(point):
    """Compatibility wrapper for the default nearby OSM feature lookup."""
    return fetch_nearby_features(point)
