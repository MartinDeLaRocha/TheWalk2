"""Generate an instant, reproducible seven-day pedestrian-route test package.

The live test makes one short random-bearing, OSRM-foot-verified leg per
simulated day. It generates local report/map pages; checkpoint PNGs are captured
from those pages by a browser so the basemap remains a normal low-volume map view.
"""
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo
import argparse
import csv
import html
import json
import math
import random
import zipfile
import xml.etree.ElementTree as ET

import random_route
import thewalk_core


OPENFREEMAP_STYLE = "https://tiles.openfreemap.org/styles/liberty"
MAPLIBRE_MODULE = "https://unpkg.com/maplibre-gl@6.22.0/dist/maplibre-gl.mjs"
MAPLIBRE_CSS = "https://unpkg.com/maplibre-gl@6.22.0/dist/maplibre-gl.css"
OSM_ATTRIBUTION = "© OpenStreetMap contributors · OpenFreeMap"


def _script_json(value):
    """Serialize JSON safely for embedding in an HTML script element."""
    return (
        json.dumps(value, ensure_ascii=False, separators=(",", ":"))
        .replace("</", "<\\/")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )


def _write_json(path, value):
    Path(path).write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def _leg_summary(leg):
    return {
        "day": leg["day"],
        "bearing_degrees": round(leg["bearing_degrees"], 3),
        "candidate_distance_m": round(leg["candidate_distance_m"], 1),
        "snap_distance_m": round(leg["snap_distance_m"], 1),
        "route_distance_m": round(leg["route_distance_m"], 1),
        "origin": leg["origin"],
        "destination": leg["destination"],
        "departure_at": leg["departure_at"],
        "arrival_at": leg["arrival_at"],
        "attempts": leg["attempts"],
        "rejections": leg["rejections"],
        "map_page": f"checkpoints/day_{leg['day']:02d}.html",
        "snapshot_image": f"checkpoints/day_{leg['day']:02d}.png",
    }


def write_checkpoint_map_html(path, leg):
    """Write a MapLibre street-map page centered on one verified checkpoint."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    destination = leg["destination"]
    page_data = {
        "day": leg["day"],
        "bearing_degrees": leg["bearing_degrees"],
        "snap_distance_m": leg["snap_distance_m"],
        "route_distance_m": leg["route_distance_m"],
        "departure_at": leg["departure_at"],
        "arrival_at": leg["arrival_at"],
        "origin": leg["origin"],
        "destination": destination,
        "route_geometry": leg["route"]["geometry"],
    }
    escaped_label = html.escape(destination["label"])
    page_data_json = _script_json(page_data)
    content = f'''<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Day {leg["day"]}: {escaped_label} — TheWalk text test</title>
<link href="{MAPLIBRE_CSS}" rel="stylesheet">
<style>
html,body{{height:100%;margin:0;font:15px/1.4 system-ui,-apple-system,sans-serif;color:#132238;background:#eef2f6}}
#header{{height:78px;box-sizing:border-box;padding:10px 16px;background:#fff;box-shadow:0 1px 5px #0002;position:relative;z-index:2}}
#title{{font-weight:700;font-size:18px}} #meta{{font-size:13px;color:#435267;margin-top:3px}}
#map{{height:calc(100% - 106px);width:100%}} #footer{{height:28px;box-sizing:border-box;padding:4px 12px;background:#fff;color:#435267;font-size:11px}}
#status{{position:absolute;right:16px;top:10px;color:#526173;font-size:12px}}
</style>
</head>
<body>
<div id="header">
  <div id="title">Day {leg["day"]} checkpoint — {escaped_label}</div>
  <div id="meta">Route {leg["route_distance_m"] / 1000:.2f} km · bearing {leg["bearing_degrees"]:.1f}° · pedestrian-network snap {leg["snap_distance_m"]:.0f} m · simulated arrival {html.escape(leg["arrival_at"])}</div>
  <div id="status">Loading street map…</div>
</div>
<div id="map" aria-label="Street map at the verified pedestrian checkpoint"></div>
<div id="footer">{OSM_ATTRIBUTION} · Vector street map, not Street View photography.</div>
<script type="module">
import * as maplibregl from "{MAPLIBRE_MODULE}";
const checkpoint = {page_data_json};
window.mapReady = false;
window.mapError = null;
const map = new maplibregl.Map({{
  container: "map",
  style: "{OPENFREEMAP_STYLE}",
  center: [checkpoint.destination.lon, checkpoint.destination.lat],
  zoom: 15.5,
  attributionControl: true,
  cooperativeGestures: true
}});
map.addControl(new maplibregl.NavigationControl({{showCompass: true}}), "top-right");
map.on("error", event => {{
  const message = event && event.error ? event.error.message : "Map loading error";
  window.mapError = message;
  document.getElementById("status").textContent = "Map error: " + message;
}});
map.on("load", () => {{
  map.addSource("verified-route", {{
    type: "geojson",
    data: {{type: "Feature", properties: {{}}, geometry: {{type: "LineString", coordinates: checkpoint.route_geometry}}}}
  }});
  map.addLayer({{
    id: "verified-route-line", type: "line", source: "verified-route",
    layout: {{"line-cap": "round", "line-join": "round"}},
    paint: {{"line-color": "#dc3f33", "line-width": 5, "line-opacity": 0.88}}
  }});
  map.addSource("checkpoint", {{
    type: "geojson",
    data: {{type: "Feature", properties: {{}}, geometry: {{type: "Point", coordinates: [checkpoint.destination.lon, checkpoint.destination.lat]}}}}
  }});
  map.addLayer({{
    id: "checkpoint-dot", type: "circle", source: "checkpoint",
    paint: {{"circle-radius": 9, "circle-color": "#0e7490", "circle-stroke-color": "#ffffff", "circle-stroke-width": 3}}
  }});
  map.once("idle", () => {{
    document.getElementById("status").textContent = "Map ready · checkpoint verified on pedestrian route";
    window.mapReady = true;
  }});
}});
</script>
</body>
</html>
'''
    path.write_text(content, encoding="utf-8")
    return path


def render_route_overview(path, legs):
    """Render a route-only overview PNG; checkpoint basemaps are separate."""
    from PIL import Image, ImageDraw, ImageFont

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    width, height = 1600, 1000
    left, top, right, bottom = 100, 135, width - 80, height - 145
    plot_w, plot_h = right - left, bottom - top
    try:
        font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 20)
        title_font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 34)
        small_font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 15)
    except OSError:
        font = title_font = small_font = ImageFont.load_default()

    valid_geometries = []
    all_points = []
    for leg in legs:
        geometry = leg.get("route", {}).get("geometry", [])
        points = []
        for coordinate in geometry:
            if len(coordinate) != 2:
                continue
            lon, lat = map(float, coordinate)
            if math.isfinite(lon) and math.isfinite(lat):
                points.append((lon, lat))
        if points:
            valid_geometries.append((leg, points))
            all_points.extend(points)
    if not all_points:
        raise ValueError("Cannot render a route overview without route coordinates")

    mean_lat = sum(lat for _, lat in all_points) / len(all_points)
    longitude_scale = max(0.01, math.cos(math.radians(mean_lat)))
    projected = [(lon * longitude_scale, lat) for lon, lat in all_points]
    min_x = min(x for x, _ in projected)
    max_x = max(x for x, _ in projected)
    min_y = min(y for _, y in projected)
    max_y = max(y for _, y in projected)
    span_x = max(max_x - min_x, 0.0001)
    span_y = max(max_y - min_y, 0.0001)
    scale = min(plot_w / span_x, plot_h / span_y)
    rendered_w, rendered_h = span_x * scale, span_y * scale
    offset_x = left + (plot_w - rendered_w) / 2
    offset_y = top + (plot_h - rendered_h) / 2

    def to_pixel(lon, lat):
        x = lon * longitude_scale
        return (
            round(offset_x + (x - min_x) * scale),
            round(height - (offset_y + (lat - min_y) * scale)),
        )

    image = Image.new("RGB", (width, height), "#f7fafc")
    draw = ImageDraw.Draw(image)
    draw.text((left, 40), "TheWalk — accelerated week route", fill="#142235", font=title_font)
    total_km = sum(float(leg.get("route_distance_m") or 0.0) for leg in legs) / 1000
    draw.text((left, 91), f"{len(legs)} simulated daily legs · {total_km:.1f} routed km · route geometry only", fill="#435267", font=font)

    for fraction in range(1, 6):
        gx = left + plot_w * fraction / 6
        gy = top + plot_h * fraction / 6
        draw.line((gx, top, gx, bottom), fill="#e1e7ee", width=1)
        draw.line((left, gy, right, gy), fill="#e1e7ee", width=1)
    draw.rectangle((left, top, right, bottom), outline="#cbd5e1", width=2)

    colors = ["#dc3f33", "#2563eb", "#0e7490", "#7c3aed", "#d97706", "#059669", "#c026d3"]
    for index, (leg, points) in enumerate(valid_geometries):
        pixels = [to_pixel(lon, lat) for lon, lat in points]
        color = colors[index % len(colors)]
        if len(pixels) >= 2:
            draw.line(pixels, fill=color, width=5, joint="curve")
        for point in pixels[::max(1, len(pixels) // 15)]:
            x, y = point
            draw.ellipse((x - 3, y - 3, x + 3, y + 3), fill=color)
        endpoint = pixels[-1]
        draw.ellipse((endpoint[0] - 8, endpoint[1] - 8, endpoint[0] + 8, endpoint[1] + 8), fill=color, outline="white", width=2)
        draw.text((endpoint[0] + 10, endpoint[1] - 10), f"Day {leg['day']}", fill="#142235", font=small_font)

    start = to_pixel(*valid_geometries[0][1][0])
    draw.ellipse((start[0] - 10, start[1] - 10, start[0] + 10, start[1] + 10), fill="#111827", outline="white", width=3)
    draw.text((left, height - 87), "Start: Plaza de Mayo, Buenos Aires (unless overridden)", fill="#435267", font=small_font)
    draw.text((left, height - 58), "Checkpoint street-map images use OpenFreeMap / OpenStreetMap; they are not Street View photos.", fill="#435267", font=small_font)
    image.save(path, format="PNG", optimize=True)
    return path


def _write_geojson(path, legs):
    features = []
    for leg in legs:
        common = {
            "day": leg["day"],
            "bearing_degrees": round(leg["bearing_degrees"], 3),
            "candidate_distance_m": round(leg["candidate_distance_m"], 1),
            "snap_distance_m": round(leg["snap_distance_m"], 1),
            "route_distance_m": round(leg["route_distance_m"], 1),
            "departure_at": leg["departure_at"],
            "arrival_at": leg["arrival_at"],
        }
        features.append({
            "type": "Feature",
            "properties": {**common, "kind": "verified_walking_route", "origin_label": leg["origin"]["label"], "destination_label": leg["destination"]["label"]},
            "geometry": {"type": "LineString", "coordinates": leg["route"]["geometry"]},
        })
        features.append({
            "type": "Feature",
            "properties": {**common, "kind": "checkpoint", "label": leg["destination"]["label"]},
            "geometry": {"type": "Point", "coordinates": [leg["destination"]["lon"], leg["destination"]["lat"]]},
        })
    _write_json(path, {"type": "FeatureCollection", "features": features})


def _write_gpx(path, legs):
    namespace = "http://www.topografix.com/GPX/1/1"
    ET.register_namespace("", namespace)
    root = ET.Element(f"{{{namespace}}}gpx", {"version": "1.1", "creator": "TheWalk Text accelerated test"})
    metadata = ET.SubElement(root, f"{{{namespace}}}metadata")
    ET.SubElement(metadata, f"{{{namespace}}}name").text = "TheWalk accelerated simulated week"
    ET.SubElement(metadata, f"{{{namespace}}}desc").text = "Virtual route; generated from pedestrian-routed daily legs. Not a physical GPS track."
    for leg in legs:
        destination = leg["destination"]
        waypoint = ET.SubElement(root, f"{{{namespace}}}wpt", {"lat": f"{destination['lat']:.7f}", "lon": f"{destination['lon']:.7f}"})
        ET.SubElement(waypoint, f"{{{namespace}}}name").text = f"Day {leg['day']}: {destination['label']}"
        ET.SubElement(waypoint, f"{{{namespace}}}time").text = leg["arrival_at"]
    track = ET.SubElement(root, f"{{{namespace}}}trk")
    ET.SubElement(track, f"{{{namespace}}}name").text = "Daily verified pedestrian routes"
    for leg in legs:
        segment = ET.SubElement(track, f"{{{namespace}}}trkseg")
        for lon, lat in leg["route"]["geometry"]:
            ET.SubElement(segment, f"{{{namespace}}}trkpt", {"lat": f"{float(lat):.7f}", "lon": f"{float(lon):.7f}"})
    ET.ElementTree(root).write(path, encoding="utf-8", xml_declaration=True)


def _write_csv(path, legs):
    fields = [
        "day", "bearing_degrees", "candidate_distance_m", "snap_distance_m",
        "route_distance_m", "simulated_walking_seconds", "router_duration_seconds",
        "departure_at", "arrival_at", "origin_label", "destination_label", "directions",
    ]
    with Path(path).open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for leg in legs:
            writer.writerow({
                "day": leg["day"],
                "bearing_degrees": f"{leg['bearing_degrees']:.3f}",
                "candidate_distance_m": f"{leg['candidate_distance_m']:.1f}",
                "snap_distance_m": f"{leg['snap_distance_m']:.1f}",
                "route_distance_m": f"{leg['route_distance_m']:.1f}",
                "simulated_walking_seconds": f"{leg['simulated_walking_seconds']:.1f}",
                "router_duration_seconds": f"{leg['route'].get('duration_s', 0):.1f}",
                "departure_at": leg["departure_at"],
                "arrival_at": leg["arrival_at"],
                "origin_label": leg["origin"]["label"],
                "destination_label": leg["destination"]["label"],
                "directions": " | ".join(str(step.get("instruction") or "Continue") for step in leg["route"].get("steps", [])),
            })


def _write_report(path, manifest):
    rows = []
    for leg in manifest["legs"]:
        day = leg["day"]
        label = html.escape(leg["destination"]["label"])
        rows.append(f'''<article class="stop">
  <h2>Day {day}: {label}</h2>
  <p>{leg["route_distance_m"] / 1000:.2f} km · bearing {leg["bearing_degrees"]:.1f}° · snap offset {leg["snap_distance_m"]:.0f} m · {html.escape(leg["arrival_at"])}</p>
  <p><a href="{leg["map_page"]}">Open checkpoint street map</a> · <a href="{leg["snapshot_image"]}">PNG snapshot</a></p>
  <img src="{leg["snapshot_image"]}" alt="Day {day} vector street-map snapshot" loading="lazy">
</article>''')
    content = f'''<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Accelerated week route — TheWalk Text</title>
<style>
body{{max-width:1100px;margin:24px auto;padding:0 18px;font:16px/1.55 system-ui,sans-serif;color:#182333;background:#f4f7fb}}
h1,h2{{line-height:1.2}} .card,.stop{{background:#fff;border:1px solid #dce3eb;border-radius:12px;padding:18px;margin:18px 0}}
img{{max-width:100%;height:auto;border-radius:8px;border:1px solid #dce3eb}} code{{word-break:break-all}} a{{color:#075985}}
</style></head><body>
<h1>Accelerated seven-day route test</h1>
<p><strong>Synthetic simulation only:</strong> one random-bearing pedestrian-routed leg per simulated day. Routes were generated instantly; this is not a live or physical walk.</p>
<section class="card"><p><strong>Start:</strong> {html.escape(manifest["origin"]["label"])} · <strong>Routed distance:</strong> {manifest["total_route_distance_m"] / 1000:.2f} km · <strong>Seed:</strong> {manifest["seed"]}</p>
<p><strong>Pace:</strong> {manifest["settings"]["pace_seconds_per_100m"]:.0f} s/100 m · <strong>Night rest:</strong> {manifest["settings"]["rest_hours_per_night"]:.1f} h from {html.escape(manifest["settings"]["rest_start_time"])}</p>
<p><a href="overview.png">Route-only overview PNG</a> · <a href="weekly_route.geojson">GeoJSON</a> · <a href="weekly_route.gpx">GPX</a> · <a href="route.csv">CSV</a> · <a href="manifest.json">Manifest</a></p>
<img src="overview.png" alt="Overview of all daily route legs"></section>
{''.join(rows)}
<footer><p>{OSM_ATTRIBUTION}. Checkpoint images are vector street-map views, not street-level photography. Pedestrian-network snapping and a successful foot-route do not certify sidewalk legality or rule out every bridge/water-adjacent path.</p></footer>
</body></html>
'''
    Path(path).write_text(content, encoding="utf-8")


def package_week_test(output_dir):
    """Rebuild the ZIP package, including any checkpoint PNGs captured later."""
    output_dir = Path(output_dir)
    archive_path = output_dir / "accelerated_week_test.zip"
    output_dir.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(archive_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for file_path in sorted(output_dir.rglob("*")):
            if not file_path.is_file() or file_path.resolve() == archive_path.resolve():
                continue
            if any(part.startswith(".") for part in file_path.relative_to(output_dir).parts):
                continue
            archive.write(file_path, file_path.relative_to(output_dir).as_posix())
    return archive_path


def run_accelerated_week(
    *,
    days=7,
    seed=20261216,
    output_dir,
    origin,
    start_time,
    settings=None,
    nearest_fn,
    route_builder,
    min_distance_m=4_000,
    max_distance_m=8_000,
    max_snap_distance_m=150,
    max_attempts=8,
    route_provider="injected",
):
    """Generate a bounded daily sequence of random, foot-route-verified legs."""
    days = int(days)
    if not 1 <= days <= 31:
        raise ValueError("days must be between 1 and 31")
    if start_time.tzinfo is None:
        raise ValueError("start_time must be timezone-aware")
    normalized_settings = thewalk_core.validate_settings(settings or {})
    zone = ZoneInfo(normalized_settings["timezone"])
    first_departure = start_time.astimezone(zone)
    current_origin = {"label": str(origin.get("label") or "Start"), "lat": float(origin["lat"]), "lon": float(origin["lon"])}
    rng = random.Random(int(seed))
    legs = []
    previous_arrival = None

    for day in range(1, days + 1):
        scheduled_departure = first_departure + timedelta(days=day - 1)
        departure = max(scheduled_departure, previous_arrival) if previous_arrival else scheduled_departure
        waypoint = random_route.generate_verified_waypoint(
            current_origin,
            rng,
            nearest_fn,
            route_builder,
            min_distance_m=min_distance_m,
            max_distance_m=max_distance_m,
            max_snap_distance_m=max_snap_distance_m,
            max_attempts=max_attempts,
        )
        destination = dict(waypoint["destination"])
        destination["label"] = f"Day {day:02d} — {destination['label']}"
        route = waypoint["route"]
        route_distance = float(route["distance_m"])
        active_seconds = route_distance / 100.0 * normalized_settings["pace_seconds_per_100m"]
        arrival = thewalk_core.walking_finish_time(
            departure,
            active_seconds,
            normalized_settings["rest_hours_per_night"],
            normalized_settings["rest_start_time"],
            normalized_settings["timezone"],
        )
        leg = {
            **waypoint,
            "day": day,
            "origin": dict(current_origin),
            "destination": destination,
            "route_distance_m": route_distance,
            "simulated_walking_seconds": active_seconds,
            "departure_at": departure.isoformat(),
            "arrival_at": arrival.isoformat(),
            "route_provider": route_provider,
        }
        legs.append(leg)
        current_origin = destination
        previous_arrival = arrival

    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    checkpoint_dir = output_dir / "checkpoints"
    checkpoint_dir.mkdir(parents=True, exist_ok=True)
    for leg in legs:
        write_checkpoint_map_html(checkpoint_dir / f"day_{leg['day']:02d}.html", leg)

    total_distance = sum(leg["route_distance_m"] for leg in legs)
    manifest = {
        "schema_version": 1,
        "title": "Accelerated seven-day TheWalk route test",
        "mode": "synthetic accelerated simulation; one route per simulated day; no real-time waiting",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "simulated_days": days,
        "seed": int(seed),
        "origin": {"label": str(origin.get("label") or "Start"), "lat": float(origin["lat"]), "lon": float(origin["lon"])},
        "start_at": legs[0]["departure_at"],
        "finish_at": legs[-1]["arrival_at"],
        "settings": normalized_settings,
        "route_provider": route_provider,
        "total_route_distance_m": round(total_distance, 1),
        "verification": {
            "candidate": "uniform random bearing and distance range from the prior checkpoint",
            "snap": "candidate is replaced by the OSRM foot-network nearest point; snap offset is capped",
            "route": "a pedestrian/foot route with nonempty geometry and direction steps must succeed and end near the snapped point",
            "limits": "This reduces the chance of selecting an off-network or water-interior coordinate; it does not certify sidewalk legality or rule out bridges and water-adjacent paths.",
            "max_snap_distance_m": float(max_snap_distance_m),
            "endpoint_tolerance_m": float(max_snap_distance_m) + 50.0,
        },
        "checkpoint_images": {
            "provider": "OpenFreeMap Liberty vector street map using OpenStreetMap data",
            "attribution": OSM_ATTRIBUTION,
            "image_type": "browser-rendered vector street-map snapshots; not street-level photographs or Google Street View",
            "capture_pages": [f"checkpoints/day_{day:02d}.html" for day in range(1, days + 1)],
        },
        "legs": [_leg_summary(leg) for leg in legs],
    }
    _write_geojson(output_dir / "weekly_route.geojson", legs)
    _write_gpx(output_dir / "weekly_route.gpx", legs)
    _write_csv(output_dir / "route.csv", legs)
    render_route_overview(output_dir / "overview.png", legs)
    _write_json(output_dir / "manifest.json", manifest)
    _write_report(output_dir / "index.html", manifest)
    (output_dir / "README.md").write_text(
        "# Accelerated TheWalk week test\n\n"
        "This is a synthetic software simulation: seven daily random-bearing legs are generated instantly. "
        "Each candidate is snapped to the OSRM foot network, then accepted only if a pedestrian route with directions and geometry reaches the snapped checkpoint.\n\n"
        "Checkpoint pages use the OpenFreeMap Liberty vector street map, with OpenStreetMap attribution. "
        "The PNG captures are map views, not Google Street View or street-level photos. The route-only overview, GeoJSON, GPX, CSV, manifest, pages, and checkpoint images are included in the ZIP.\n\n"
        "Snapping and routing cannot prove every path is legally walkable or exclude all bridge/water-adjacent segments. See `manifest.json` for each snap offset and route verification result.\n",
        encoding="utf-8",
    )
    archive_path = package_week_test(output_dir)
    return {"legs": legs, "manifest": manifest, "output_dir": output_dir, "archive_path": archive_path}


def main():
    parser = argparse.ArgumentParser(description="Run an instant seven-day pedestrian-route simulation")
    parser.add_argument("--days", type=int, default=7)
    parser.add_argument("--seed", type=int, default=20261216)
    parser.add_argument("--min-distance-m", type=float, default=4000)
    parser.add_argument("--max-distance-m", type=float, default=8000)
    parser.add_argument("--max-snap-distance-m", type=float, default=150)
    parser.add_argument("--max-attempts", type=int, default=8)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--start-time", help="ISO-8601 time; defaults to now in the configured timezone")
    args = parser.parse_args()

    import app

    settings = thewalk_core.validate_settings(thewalk_core.DEFAULT_SETTINGS)
    zone = ZoneInfo(settings["timezone"])
    start_time = datetime.fromisoformat(args.start_time) if args.start_time else datetime.now(zone)
    if start_time.tzinfo is None:
        start_time = start_time.replace(tzinfo=zone)
    output_dir = args.output or (Path(__file__).resolve().parent / "static" / f"accelerated-week-test-{datetime.now(zone):%Y%m%d-%H%M%S}")
    result = run_accelerated_week(
        days=args.days,
        seed=args.seed,
        output_dir=output_dir,
        origin=app.DEFAULT_ORIGIN,
        start_time=start_time,
        settings=settings,
        nearest_fn=random_route.osrm_nearest,
        route_builder=app.build_walking_route,
        min_distance_m=args.min_distance_m,
        max_distance_m=args.max_distance_m,
        max_snap_distance_m=args.max_snap_distance_m,
        max_attempts=args.max_attempts,
        route_provider="OSRM foot profile (live)",
    )
    print(json.dumps({
        "simulated_days": result["manifest"]["simulated_days"],
        "total_route_distance_m": result["manifest"]["total_route_distance_m"],
        "output_dir": str(result["output_dir"]),
        "archive_path": str(result["archive_path"]),
        "capture_pages": result["manifest"]["checkpoint_images"]["capture_pages"],
    }, indent=2))


if __name__ == "__main__":
    main()
