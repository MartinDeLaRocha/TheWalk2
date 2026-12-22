import json
import os
import tempfile
import threading
import unittest
from pathlib import Path
from urllib.request import Request, urlopen
from urllib.error import HTTPError

try:
    import app
except ModuleNotFoundError:
    app = None


class LocalDashboardTests(unittest.TestCase):
    def test_local_state_endpoint_starts_with_buenos_aires_defaults(self):
        create_server = getattr(app, "create_server", None) if app else None
        self.assertTrue(callable(create_server), "create_server is not implemented")
        scratch = os.environ.get("TMPDIR", "/home/rad/.hermes/cache/scratch")
        with tempfile.TemporaryDirectory(dir=scratch) as data_dir:
            server = create_server("127.0.0.1", 0, data_dir=data_dir)
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()
            try:
                url = f"http://127.0.0.1:{server.server_port}/api/state"
                with urlopen(url, timeout=5) as response:
                    payload = json.loads(response.read().decode("utf-8"))
                self.assertEqual(payload["settings"]["rest_hours_per_night"], 6)
                self.assertEqual(payload["origin"]["label"], "Plaza de Mayo, Buenos Aires")
                self.assertIsNone(payload["trip"])
            finally:
                server.shutdown()
                server.server_close()
                worker.join(timeout=5)

    def test_settings_can_be_saved_before_starting(self):
        create_server = getattr(app, "create_server", None) if app else None
        self.assertTrue(callable(create_server), "create_server is not implemented")
        scratch = os.environ.get("TMPDIR", "/home/rad/.hermes/cache/scratch")
        with tempfile.TemporaryDirectory(dir=scratch) as data_dir:
            server = create_server("127.0.0.1", 0, data_dir=data_dir)
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()
            try:
                url = f"http://127.0.0.1:{server.server_port}/api/settings"
                body = json.dumps({
                    "pace_seconds_per_100m": 90,
                    "rest_hours_per_night": 7,
                    "rest_start_time": "22:30",
                    "timezone": "America/Argentina/Buenos_Aires",
                }).encode("utf-8")
                request = Request(url, data=body, headers={"Content-Type": "application/json"}, method="POST")
                try:
                    with urlopen(request, timeout=5) as response:
                        payload = json.loads(response.read().decode("utf-8"))
                except HTTPError as exc:
                    self.fail(f"settings endpoint returned HTTP {exc.code}")
                self.assertEqual(payload["settings"]["rest_hours_per_night"], 7)
                self.assertEqual(payload["settings"]["rest_start_time"], "22:30")
            finally:
                server.shutdown()
                server.server_close()
                worker.join(timeout=5)

    def test_dashboard_root_serves_text_map_interface(self):
        create_server = getattr(app, "create_server", None) if app else None
        self.assertTrue(callable(create_server), "create_server is not implemented")
        scratch = os.environ.get("TMPDIR", "/home/rad/.hermes/cache/scratch")
        with tempfile.TemporaryDirectory(dir=scratch) as data_dir:
            server = create_server("127.0.0.1", 0, data_dir=data_dir)
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()
            try:
                url = f"http://127.0.0.1:{server.server_port}/"
                try:
                    with urlopen(url, timeout=5) as response:
                        html = response.read().decode("utf-8")
                except HTTPError as exc:
                    self.fail(f"dashboard returned HTTP {exc.code}")
                self.assertIn("TheWalk Text", html)
                self.assertIn('id="map"', html)
            finally:
                server.shutdown()
                server.server_close()
                worker.join(timeout=5)

    def test_coordinates_route_can_be_started_without_hardware(self):
        create_server = getattr(app, "create_server", None) if app else None
        self.assertTrue(callable(create_server), "create_server is not implemented")
        route_fixture = {
            "distance_m": 100.0,
            "duration_s": 120.0,
            "geometry": [[-58.38, -34.60], [-58.379, -34.60]],
            "steps": [{"instruction": "Start walking", "distance_m": 100.0, "duration_s": 120.0, "start_m": 0.0, "end_m": 100.0}],
        }
        scratch = os.environ.get("TMPDIR", "/home/rad/.hermes/cache/scratch")
        with tempfile.TemporaryDirectory(dir=scratch) as data_dir:
            try:
                server = create_server("127.0.0.1", 0, data_dir=data_dir, route_builder=lambda _origin, _destination: route_fixture)
            except TypeError as exc:
                self.fail(f"route builder injection is missing: {exc}")
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()
            try:
                base = f"http://127.0.0.1:{server.server_port}"
                route_request = Request(
                    base + "/api/route",
                    data=json.dumps({"destination": "-34.6037,-58.3816"}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                try:
                    with urlopen(route_request, timeout=5) as response:
                        route_state = json.loads(response.read().decode("utf-8"))
                except HTTPError as exc:
                    self.fail(f"route endpoint returned HTTP {exc.code}")
                self.assertEqual(route_state["trip"]["route"]["distance_m"], 100.0)
                start_request = Request(
                    base + "/api/start",
                    data=b"{}",
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urlopen(start_request, timeout=5) as response:
                    started_state = json.loads(response.read().decode("utf-8"))
                self.assertTrue(started_state["status"]["started"])
                self.assertIsNotNone(started_state["trip"]["started_at"])
                replacement = Request(
                    base + "/api/route",
                    data=json.dumps({"destination": "-34.60,-58.38"}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with self.assertRaises(HTTPError) as raised:
                    urlopen(replacement, timeout=5)
                self.assertEqual(raised.exception.code, 409)
                raised.exception.close()
            finally:
                server.shutdown()
                server.server_close()
                worker.join(timeout=5)


if __name__ == "__main__":
    unittest.main()
