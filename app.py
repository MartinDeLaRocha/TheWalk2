"""Local, no-hardware web dashboard for TheWalk."""

from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen
import json
import math
import mimetypes
import re
import threading
import time

import thewalk_core


ROOT = Path(__file__).resolve().parent
STATIC_DIR = ROOT / "static"
DEFAULT_DATA_DIR = ROOT / "data"
DEFAULT_ORIGIN = {
    "label": "Plaza de Mayo, Buenos Aires",
    "lat": -34.6084453,
    "lon": -58.3721787,
}
NOMINATIM_URL = "https://nominatim.openstreetmap.org/search"
OSRM_URL = "https://router.project-osrm.org"
USER_AGENT = "TheWalkText/0.1 (local prototype; https://github.com/ronibandini/TheWalk)"
_GEOCODE_LOCK = threading.Lock()
_GEOCODE_CACHE = {}
_LAST_GEOCODE_AT = 0.0


class ProviderError(RuntimeError):
    """A network or provider error safe to show in the local dashboard."""


def _request_json(url, service_name, timeout=30):
    request = Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    try:
        with urlopen(request, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8"))
    except HTTPError as exc:
        raise ProviderError(f"{service_name} returned HTTP {exc.code}") from exc
    except (URLError, TimeoutError, json.JSONDecodeError) as exc:
        raise ProviderError(f"Could not reach {service_name}: {exc}") from exc


def resolve_destination(query):
    """Resolve a destination name with Nominatim or accept a lat,lon pair."""
    text = str(query or "").strip()
    if not text:
        raise ValueError("Enter a destination place or latitude,longitude")

    coordinate_match = re.fullmatch(r"\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*", text)
    if coordinate_match:
        lat, lon = map(float, coordinate_match.groups())
        if not (math.isfinite(lat) and math.isfinite(lon) and -90 <= lat <= 90 and -180 <= lon <= 180):
            raise ValueError("Coordinates are outside valid latitude/longitude ranges")
        return {"label": f"{lat:.5f}, {lon:.5f}", "lat": lat, "lon": lon}

    cache_key = text.casefold()
    global _LAST_GEOCODE_AT
    with _GEOCODE_LOCK:
        if cache_key in _GEOCODE_CACHE:
            return dict(_GEOCODE_CACHE[cache_key])
        wait = 1.05 - (time.monotonic() - _LAST_GEOCODE_AT)
        if wait > 0:
            time.sleep(wait)
        params = urlencode({"q": text, "format": "jsonv2", "limit": 1})
        _LAST_GEOCODE_AT = time.monotonic()
        results = _request_json(f"{NOMINATIM_URL}?{params}", "Nominatim", timeout=25)
        if not results:
            raise ProviderError(f"No place found for ‘{text}’")
        result = results[0]
        resolved = {"label": result.get("display_name") or text, "lat": float(result["lat"]), "lon": float(result["lon"])}
        _GEOCODE_CACHE[cache_key] = resolved
        return dict(resolved)


def build_walking_route(origin, destination):
    """Fetch one OSRM foot route and normalize it for TheWalk."""
    coordinates = f"{origin['lon']},{origin['lat']};{destination['lon']},{destination['lat']}"
    params = urlencode({"overview": "full", "geometries": "geojson", "steps": "true"})
    payload = _request_json(f"{OSRM_URL}/route/v1/foot/{coordinates}?{params}", "OSRM walking router", timeout=45)
    try:
        return thewalk_core.parse_osrm_response(payload)
    except ValueError as exc:
        raise ProviderError(str(exc)) from exc


class WalkState:
    def __init__(self, data_dir=None, route_builder=None):
        self.data_dir = Path(data_dir or DEFAULT_DATA_DIR)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.settings_path = self.data_dir / "settings.json"
        self.trip_path = self.data_dir / "trip.json"
        self.settings = dict(thewalk_core.DEFAULT_SETTINGS)
        self.trip = None
        self.route_builder = route_builder or build_walking_route
        self.lock = threading.RLock()
        try:
            saved = json.loads(self.settings_path.read_text(encoding="utf-8"))
            self.settings = thewalk_core.validate_settings(saved)
        except FileNotFoundError:
            pass
        except (json.JSONDecodeError, ValueError, OSError):
            self.settings = dict(thewalk_core.DEFAULT_SETTINGS)
        try:
            saved_trip = json.loads(self.trip_path.read_text(encoding="utf-8"))
            if isinstance(saved_trip, dict) and saved_trip.get("route") and saved_trip.get("destination"):
                self.trip = saved_trip
        except (FileNotFoundError, json.JSONDecodeError, OSError):
            pass

    def _write_json(self, path, payload):
        temporary = path.with_suffix(path.suffix + ".tmp")
        temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        temporary.replace(path)

    def update_settings(self, values):
        with self.lock:
            if self.trip and self.trip.get("started_at"):
                raise RuntimeError("Settings are locked after the walk starts")
            self.settings = thewalk_core.validate_settings(values)
            self._write_json(self.settings_path, self.settings)
            return self.snapshot()

    def create_trip(self, destination_query):
        with self.lock:
            self._ensure_current_trip_replaceable()
        destination = resolve_destination(destination_query)
        route = self.route_builder(DEFAULT_ORIGIN, destination)
        if not isinstance(route, dict) or not route.get("geometry"):
            raise ProviderError("The walking router returned an invalid route")
        with self.lock:
            self._ensure_current_trip_replaceable()
            self.trip = {
                "destination": destination,
                "route": route,
                "settings": None,
                "started_at": None,
            }
            self._write_json(self.trip_path, self.trip)
            return self.snapshot()

    def _ensure_current_trip_replaceable(self):
        if not self.trip or not self.trip.get("started_at"):
            return
        started_at = datetime.fromisoformat(self.trip["started_at"].replace("Z", "+00:00"))
        settings = self.trip.get("settings") or self.settings
        status = thewalk_core.trip_status(self.trip["route"], settings, started_at, datetime.now(timezone.utc))
        if not status["completed"]:
            raise RuntimeError("An active walk must be reset before choosing another route")

    def start_trip(self):
        with self.lock:
            if not self.trip:
                raise RuntimeError("Choose a destination and build a route first")
            if self.trip.get("started_at"):
                raise RuntimeError("This walk has already started; reset it to make a new route")
            self.trip["settings"] = thewalk_core.validate_settings(self.settings)
            self.trip["started_at"] = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
            self._write_json(self.trip_path, self.trip)
            return self.snapshot()

    def reset_trip(self):
        with self.lock:
            self.trip = None
            try:
                self.trip_path.unlink()
            except FileNotFoundError:
                pass
            return self.snapshot()

    def snapshot(self):
        with self.lock:
            trip_view = None
            status = None
            destination = None
            if self.trip:
                destination = self.trip["destination"]
                started_value = self.trip.get("started_at")
                started_at = datetime.fromisoformat(started_value.replace("Z", "+00:00")) if started_value else None
                settings = self.trip.get("settings") or self.settings
                status = thewalk_core.trip_status(
                    self.trip["route"], settings, started_at, datetime.now(timezone.utc)
                )
                trip_view = {
                    "destination": destination,
                    "route": self.trip["route"],
                    "settings": settings,
                    "started_at": started_value,
                }
            return {
                "origin": dict(DEFAULT_ORIGIN),
                "destination": destination,
                "settings": dict(self.settings),
                "trip": trip_view,
                "status": status,
            }


class WalkRequestHandler(BaseHTTPRequestHandler):
    store = None

    def _send_json(self, status_code, payload):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status_code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_file(self, relative_path):
        root = STATIC_DIR.resolve()
        target = (root / relative_path).resolve()
        if target != root and root not in target.parents:
            self._send_json(404, {"error": "Not found"})
            return
        if not target.is_file():
            self._send_json(404, {"error": "Not found"})
            return
        body = target.read_bytes()
        content_type = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        if content_type.startswith("text/") or content_type in ("application/javascript", "application/json"):
            content_type += "; charset=utf-8"
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _read_json_body(self):
        content_length = int(self.headers.get("Content-Length", "0"))
        if content_length <= 0 or content_length > 65536:
            raise ValueError("Request body is empty or too large")
        try:
            payload = json.loads(self.rfile.read(content_length).decode("utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise ValueError("Request body must be valid JSON") from exc
        if not isinstance(payload, dict):
            raise ValueError("Request body must be a JSON object")
        return payload

    def do_GET(self):
        path = urlsplit(self.path).path
        if path == "/api/state":
            self._send_json(200, self.store.snapshot())
            return
        if path == "/api/health":
            self._send_json(200, {"status": "ok"})
            return
        if path == "/":
            self._send_file("index.html")
            return
        if path.startswith("/static/"):
            self._send_file(path.removeprefix("/static/"))
            return
        self._send_json(404, {"error": "Not found"})

    def do_POST(self):
        path = urlsplit(self.path).path
        try:
            body = self._read_json_body()
            if path == "/api/settings":
                self._send_json(200, self.store.update_settings(body))
                return
            if path == "/api/route":
                self._send_json(200, self.store.create_trip(body.get("destination")))
                return
            if path == "/api/start":
                self._send_json(200, self.store.start_trip())
                return
            if path == "/api/reset":
                self._send_json(200, self.store.reset_trip())
                return
            self._send_json(404, {"error": "Not found"})
        except ValueError as exc:
            self._send_json(400, {"error": str(exc)})
        except ProviderError as exc:
            self._send_json(502, {"error": str(exc)})
        except RuntimeError as exc:
            self._send_json(409, {"error": str(exc)})

    def log_message(self, _format, *_args):
        return


def create_server(host="127.0.0.1", port=8765, data_dir=None, route_builder=None):
    store = WalkState(data_dir=data_dir, route_builder=route_builder)
    handler_class = type("BoundWalkRequestHandler", (WalkRequestHandler,), {"store": store})
    server = ThreadingHTTPServer((host, port), handler_class)
    server.daemon_threads = True
    server.walk_store = store
    return server


def main():
    import argparse

    parser = argparse.ArgumentParser(description="Run the local TheWalk text dashboard")
    parser.add_argument("--host", default="127.0.0.1", help="Bind host (default: loopback only)")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--data-dir", default=str(DEFAULT_DATA_DIR))
    args = parser.parse_args()
    server = create_server(args.host, args.port, args.data_dir)
    print(f"TheWalk Text is running at http://{args.host}:{server.server_port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping TheWalk Text")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
