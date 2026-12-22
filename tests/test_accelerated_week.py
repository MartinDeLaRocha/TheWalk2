import json
import os
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

try:
    import accelerated_week_test
except ModuleNotFoundError:
    accelerated_week_test = None


class AcceleratedWeekTests(unittest.TestCase):
    def test_checkpoint_page_uses_openfreemap_and_shows_attribution(self):
        write_page = getattr(accelerated_week_test, "write_checkpoint_map_html", None) if accelerated_week_test else None
        self.assertTrue(callable(write_page), "write_checkpoint_map_html is not implemented")
        scratch = os.environ.get("TMPDIR", "/home/rad/.hermes/cache/scratch")
        leg = {
            "day": 1,
            "bearing_degrees": 90,
            "snap_distance_m": 12,
            "route_distance_m": 1200,
            "origin": {"label": "Start", "lat": -34.6, "lon": -58.4},
            "destination": {"label": "Test checkpoint", "lat": -34.601, "lon": -58.401},
            "route": {"geometry": [[-58.4, -34.6], [-58.401, -34.601]]},
            "departure_at": "2026-12-16T09:00:00-03:00",
            "arrival_at": "2026-12-16T09:20:00-03:00",
        }
        with tempfile.TemporaryDirectory(dir=scratch) as folder:
            target = Path(folder) / "day_01.html"
            write_page(target, leg)
            html = target.read_text(encoding="utf-8")
        self.assertIn("tiles.openfreemap.org/styles/liberty", html)
        self.assertIn("OpenStreetMap contributors", html)
        self.assertIn("Test checkpoint", html)

    def test_route_overview_renderer_creates_png(self):
        render = getattr(accelerated_week_test, "render_route_overview", None) if accelerated_week_test else None
        self.assertTrue(callable(render), "render_route_overview is not implemented")
        scratch = os.environ.get("TMPDIR", "/home/rad/.hermes/cache/scratch")
        with tempfile.TemporaryDirectory(dir=scratch) as folder:
            target = Path(folder) / "overview.png"
            render(target, [{
                "day": 1,
                "origin": {"label": "Start", "lat": -34.6, "lon": -58.4},
                "destination": {"label": "Stop", "lat": -34.61, "lon": -58.39},
                "route": {"geometry": [[-58.4, -34.6], [-58.395, -34.605], [-58.39, -34.61]]},
            }])
            from PIL import Image
            with Image.open(target) as image:
                self.assertEqual(image.size, (1600, 1000))
                self.assertEqual(image.format, "PNG")

    def test_accelerated_week_writes_route_pages_and_package(self):
        run_week = getattr(accelerated_week_test, "run_accelerated_week", None) if accelerated_week_test else None
        self.assertTrue(callable(run_week), "run_accelerated_week is not implemented")
        scratch = os.environ.get("TMPDIR", "/home/rad/.hermes/cache/scratch")
        origin = {"label": "Start", "lat": -34.6, "lon": -58.4}
        route_origins = []

        def nearest(candidate):
            return {"location": [candidate["lon"], candidate["lat"]], "distance_m": 12, "name": "Verified street"}

        def route_builder(route_origin, destination):
            route_origins.append(dict(route_origin))
            return {
                "distance_m": 5000,
                "duration_s": 600,
                "geometry": [[route_origin["lon"], route_origin["lat"]], [destination["lon"], destination["lat"]]],
                "steps": [{"instruction": "Walk to the checkpoint", "distance_m": 5000}],
            }

        with tempfile.TemporaryDirectory(dir=scratch) as folder:
            output = Path(folder) / "week"
            result = run_week(
                days=2,
                seed=20261216,
                output_dir=output,
                origin=origin,
                start_time=datetime(2026, 12, 16, 9, 0, tzinfo=ZoneInfo("America/Argentina/Buenos_Aires")),
                settings={
                    "pace_seconds_per_100m": 90,
                    "rest_hours_per_night": 6,
                    "rest_start_time": "23:00",
                    "timezone": "America/Argentina/Buenos_Aires",
                },
                nearest_fn=nearest,
                route_builder=route_builder,
                min_distance_m=4000,
                max_distance_m=5000,
            )

            self.assertEqual(len(result["legs"]), 2)
            self.assertNotEqual(route_origins[0], route_origins[1])
            self.assertTrue((output / "weekly_route.geojson").is_file())
            self.assertTrue((output / "weekly_route.gpx").is_file())
            self.assertTrue((output / "route.csv").is_file())
            self.assertTrue((output / "overview.png").is_file())
            self.assertTrue((output / "index.html").is_file())
            self.assertTrue((output / "accelerated_week_test.zip").is_file())
            self.assertTrue((output / "checkpoints" / "day_01.html").is_file())
            self.assertTrue((output / "checkpoints" / "day_02.html").is_file())
            manifest = json.loads((output / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["simulated_days"], 2)
            self.assertEqual(manifest["seed"], 20261216)
            geojson = json.loads((output / "weekly_route.geojson").read_text(encoding="utf-8"))
            self.assertEqual(len(geojson["features"]), 4)


if __name__ == "__main__":
    unittest.main()
