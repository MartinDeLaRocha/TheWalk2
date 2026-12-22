"""Random-bearing destinations validated against a pedestrian route graph."""
from urllib.parse import urlencode
from urllib.request import Request, urlopen
import json
import math


OSRM_URL = "https://router.project-osrm.org"
USER_AGENT = "TheWalkTextWeekTest/0.1 (random pedestrian waypoint verification)"
EARTH_RADIUS_M = 6_371_008.8


def destination_point(latitude, longitude, bearing_degrees, distance_m):
    """Project a point from a WGS84 coordinate along a geodesic bearing."""
    latitude = float(latitude)
    longitude = float(longitude)
    bearing = math.radians(float(bearing_degrees) % 360.0)
    angular_distance = float(distance_m) / EARTH_RADIUS_M
    lat1 = math.radians(latitude)
    lon1 = math.radians(longitude)
    lat2 = math.asin(
        math.sin(lat1) * math.cos(angular_distance)
        + math.cos(lat1) * math.sin(angular_distance) * math.cos(bearing)
    )
    lon2 = lon1 + math.atan2(
        math.sin(bearing) * math.sin(angular_distance) * math.cos(lat1),
        math.cos(angular_distance) - math.sin(lat1) * math.sin(lat2),
    )
    lon2 = (lon2 + 3 * math.pi) % (2 * math.pi) - math.pi
    return {"lat": math.degrees(lat2), "lon": math.degrees(lon2)}


def _request_json(url, timeout=20):
    request = Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    with urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def osrm_nearest(point, base_url=OSRM_URL, timeout=25):
    """Snap a candidate point to the nearest OSRM foot-network segment."""
    coordinates = f"{float(point['lon'])},{float(point['lat'])}"
    payload = _request_json(
        f"{base_url.rstrip('/')}/nearest/v1/foot/{coordinates}?{urlencode({'number': 1})}",
        timeout=timeout,
    )
    if payload.get("code") != "Ok":
        raise ValueError(payload.get("message") or payload.get("code") or "OSRM nearest failed")
    waypoints = payload.get("waypoints") or []
    if not waypoints:
        raise ValueError("OSRM found no pedestrian-network segment near the candidate")
    waypoint = waypoints[0]
    location = waypoint.get("location") or []
    if len(location) != 2:
        raise ValueError("OSRM nearest returned an invalid snapped coordinate")
    return {
        "location": [float(location[0]), float(location[1])],
        "distance_m": float(waypoint.get("distance") or 0.0),
        "name": waypoint.get("name") or "",
        "nodes": waypoint.get("nodes") or [],
    }


def _distance_m(point_a, point_b):
    """Haversine distance between dictionaries containing lat/lon."""
    lat1, lon1 = math.radians(float(point_a["lat"])), math.radians(float(point_a["lon"]))
    lat2, lon2 = math.radians(float(point_b["lat"])), math.radians(float(point_b["lon"]))
    dlat, dlon = lat2 - lat1, lon2 - lon1
    hav = math.sin(dlat / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2) ** 2
    return 2 * EARTH_RADIUS_M * math.atan2(math.sqrt(hav), math.sqrt(max(0.0, 1 - hav)))


def _route_is_valid(route, destination, endpoint_tolerance_m):
    if not isinstance(route, dict):
        return False, "walking router returned no route"
    try:
        distance = float(route.get("distance_m") or 0.0)
        geometry = route.get("geometry") or []
        steps = route.get("steps") or []
        if not math.isfinite(distance) or distance <= 0:
            return False, "walking route has no positive distance"
        if len(geometry) < 2:
            return False, "walking route has no usable geometry"
        if not steps:
            return False, "walking route has no direction steps"
        endpoint = geometry[-1]
        if len(endpoint) != 2:
            return False, "walking route has an invalid endpoint"
        endpoint_distance = _distance_m(
            {"lat": endpoint[1], "lon": endpoint[0]}, destination
        )
        if endpoint_distance > endpoint_tolerance_m:
            return False, f"route endpoint is {endpoint_distance:.0f} m from the snapped point"
    except (TypeError, ValueError, KeyError, OverflowError):
        return False, "walking route data is malformed"
    return True, ""


def generate_verified_waypoint(
    origin,
    rng,
    nearest_fn,
    route_builder,
    *,
    min_distance_m=4_000,
    max_distance_m=8_000,
    max_snap_distance_m=150,
    max_attempts=20,
):
    """Try random bearings until a nearby foot-network point routes successfully.

    The returned destination is the snapped pedestrian-network coordinate, not
    the raw random coordinate. Candidates too far from the walkable graph,
    unroutable candidates, and route geometries that end elsewhere are rejected.
    """
    min_distance_m = float(min_distance_m)
    max_distance_m = float(max_distance_m)
    max_snap_distance_m = float(max_snap_distance_m)
    max_attempts = int(max_attempts)
    if not (0 < min_distance_m <= max_distance_m):
        raise ValueError("random distance range must satisfy 0 < min <= max")
    if max_snap_distance_m < 0 or max_attempts < 1:
        raise ValueError("snap distance must be nonnegative and attempts must be positive")
    if not (-90 <= float(origin["lat"]) <= 90 and -180 <= float(origin["lon"]) <= 180):
        raise ValueError("origin coordinates are outside valid latitude/longitude ranges")

    rejections = []
    for attempt in range(1, max_attempts + 1):
        bearing = float(rng.uniform(0.0, 360.0)) % 360.0
        target_distance = float(rng.uniform(min_distance_m, max_distance_m))
        candidate = destination_point(origin["lat"], origin["lon"], bearing, target_distance)
        try:
            snapped = nearest_fn(candidate)
        except Exception as exc:
            rejections.append({"attempt": attempt, "reason": f"nearest failed: {exc}"})
            continue

        try:
            snap_distance = float(snapped["distance_m"])
            location = snapped["location"]
            if len(location) != 2:
                raise ValueError("missing snapped coordinate")
            snap_lon, snap_lat = map(float, location)
            if not (-90 <= snap_lat <= 90 and -180 <= snap_lon <= 180):
                raise ValueError("snapped coordinate is out of range")
            if not math.isfinite(snap_distance) or snap_distance < 0:
                raise ValueError("invalid snap distance")
        except (TypeError, ValueError, KeyError, OverflowError) as exc:
            rejections.append({"attempt": attempt, "reason": f"invalid nearest result: {exc}"})
            continue

        if snap_distance > max_snap_distance_m:
            rejections.append({
                "attempt": attempt,
                "reason": f"nearest walkable segment is {snap_distance:.0f} m away",
            })
            continue

        destination = {
            "label": snapped.get("name") or "Verified pedestrian waypoint",
            "lat": snap_lat,
            "lon": snap_lon,
        }
        try:
            route = route_builder(origin, destination)
        except Exception as exc:
            rejections.append({"attempt": attempt, "reason": f"walking route failed: {exc}"})
            continue

        valid, reason = _route_is_valid(route, destination, max_snap_distance_m + 50)
        if not valid:
            rejections.append({"attempt": attempt, "reason": reason})
            continue

        return {
            "bearing_degrees": bearing,
            "candidate_distance_m": target_distance,
            "candidate": candidate,
            "destination": destination,
            "snap_distance_m": snap_distance,
            "route": route,
            "attempts": attempt,
            "rejections": rejections,
        }

    last_reason = rejections[-1]["reason"] if rejections else "no candidates were generated"
    raise RuntimeError(
        f"Could not find a verified pedestrian destination after {max_attempts} attempts; {last_reason}"
    )
