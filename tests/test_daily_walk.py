import io
import json
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from zoneinfo import ZoneInfo

import daily_walk
import daily_app


ZONE = ZoneInfo("America/Argentina/Buenos_Aires")


def make_route(origin, destination, distance_m=12_000):
    return {
        "distance_m": distance_m,
        "duration_s": distance_m * 0.8,
        "geometry": [[origin["lon"], origin["lat"]], [destination["lon"], destination["lat"]]],
        "steps": [{"instruction": "Continue on the mapped walkway", "distance_m": distance_m,
                   "start_m": 0, "end_m": distance_m, "name": "Test Street"}],
    }


def make_generated_leg(origin, settings):
    destination = {"label": "Daily test checkpoint", "lat": origin["lat"], "lon": origin["lon"] + 0.001}
    return {
        "bearing_degrees": 90.0,
        "candidate_distance_m": 7_000.0,
        "destination": destination,
        "snap_distance_m": 5.0,
        "attempts": 1,
        "rejections": [],
        "route": make_route(origin, destination),
    }


class MemoryStateStore:
    def __init__(self):
        self.value = None
        self.save_count = 0

    def load(self):
        return json.loads(json.dumps(self.value)) if self.value is not None else None

    def save(self, value):
        self.value = json.loads(json.dumps(value))
        self.save_count += 1


class DailyWalkTests(unittest.TestCase):
    def test_defaults_start_at_obelisco_with_two_hour_walk_and_thirty_minute_rest(self):
        self.assertEqual(daily_walk.DEFAULT_ORIGIN["label"], "Obelisco, Buenos Aires")
        self.assertAlmostEqual(daily_walk.DEFAULT_ORIGIN["lat"], -34.6037, places=3)
        self.assertAlmostEqual(daily_walk.DEFAULT_ORIGIN["lon"], -58.3816, places=3)
        self.assertEqual(daily_walk.DEFAULT_SETTINGS["walk_block_minutes"], 120)
        self.assertEqual(daily_walk.DEFAULT_SETTINGS["rest_delay_minutes"], 30)

    def test_daily_route_state_reloads_from_shared_store_across_instances(self):
        now = datetime(2026, 12, 18, 9, 0, tzinfo=ZONE)
        store = MemoryStateStore()
        generator_calls = []

        def route_generator(origin, settings):
            generator_calls.append(dict(origin))
            return make_generated_leg(origin, settings)

        first_service = daily_walk.DailyWalkState(
            state_store=store, route_generator=route_generator,
            feature_loader=lambda _point: [], clock=lambda: now,
        )
        first = first_service.snapshot()
        second_service = daily_walk.DailyWalkState(
            state_store=store, route_generator=route_generator,
            feature_loader=lambda _point: [], clock=lambda: now,
        )
        second = second_service.snapshot()

        self.assertEqual(len(generator_calls), 1)
        self.assertEqual(store.save_count, 1)
        self.assertEqual(second["current_leg"]["date"], first["current_leg"]["date"])
        self.assertEqual(second["current_leg"]["destination"], first["current_leg"]["destination"])

    def test_interval_status_holds_position_during_rest_then_resumes(self):
        settings = daily_walk.validate_settings({})
        started = datetime(2026, 12, 18, 9, 0, tzinfo=ZONE)
        origin = {"label": "Obelisco", "lat": -34.6037, "lon": -58.3816}
        destination = {"label": "End", "lat": -34.61, "lon": -58.37}
        route = make_route(origin, destination, 12_000)

        at_rest = daily_walk.route_status(route, settings, started, started + timedelta(hours=2))
        later_in_rest = daily_walk.route_status(route, settings, started, started + timedelta(hours=2, minutes=15))
        resumed = daily_walk.route_status(route, settings, started, started + timedelta(hours=3))

        self.assertAlmostEqual(at_rest["distance_m"], 8_000, delta=1)
        self.assertTrue(at_rest["resting_now"])
        self.assertEqual(later_in_rest["distance_m"], at_rest["distance_m"])
        self.assertTrue(later_in_rest["resting_now"])
        self.assertAlmostEqual(resumed["distance_m"], 10_000, delta=1)
        self.assertFalse(resumed["resting_now"])

    def test_daily_destination_is_generated_once_and_next_day_starts_at_last_position(self):
        now = [datetime(2026, 12, 18, 9, 0, tzinfo=ZONE)]
        calls = []

        def route_generator(origin, settings):
            calls.append(dict(origin))
            destination = {"label": f"Checkpoint {len(calls)}", "lat": origin["lat"], "lon": origin["lon"] + 0.001}
            return {"bearing_degrees": 90.0, "candidate_distance_m": 7_000.0,
                    "destination": destination, "snap_distance_m": 3.0,
                    "attempts": 1, "rejections": [],
                    "route": make_route(origin, destination, 100)}

        with TemporaryDirectory() as folder:
            state = daily_walk.DailyWalkState(
                Path(folder) / "state.json", route_generator=route_generator,
                feature_loader=lambda _point: [], clock=lambda: now[0],
            )
            first = state.snapshot()
            state.snapshot()
            self.assertEqual(len(calls), 1)
            self.assertEqual(first["origin"]["label"], "Obelisco, Buenos Aires")

            now[0] += timedelta(days=1)
            next_day = state.snapshot()

        self.assertEqual(len(calls), 2)
        self.assertAlmostEqual(calls[1]["lon"], first["current_leg"]["destination"]["lon"], places=6)
        self.assertEqual(next_day["current_leg"]["date"], "2026-12-19")
        self.assertEqual(len(next_day["route_history"]), 1)

    def test_completed_leg_chains_into_a_new_destination_same_day(self):
        now = [datetime(2026, 12, 18, 9, 0, tzinfo=ZONE)]
        calls = []

        def route_generator(origin, settings):
            calls.append(dict(origin))
            destination = {"label": f"Checkpoint {len(calls)}", "lat": origin["lat"], "lon": origin["lon"] + 0.001}
            return {"bearing_degrees": 90.0, "candidate_distance_m": 7_000.0,
                    "destination": destination, "snap_distance_m": 3.0,
                    "attempts": 1, "rejections": [],
                    "route": make_route(origin, destination, 100)}

        with TemporaryDirectory() as folder:
            state = daily_walk.DailyWalkState(
                Path(folder) / "state.json", route_generator=route_generator,
                feature_loader=lambda _point: [], clock=lambda: now[0],
            )
            first = state.snapshot()
            self.assertEqual(len(calls), 1)

            now[0] += timedelta(minutes=5)
            second = state.snapshot()

        self.assertEqual(len(calls), 2)
        self.assertEqual(second["current_leg"]["date"], "2026-12-18")
        self.assertEqual(len(second["route_history"]), 1)
        self.assertEqual(second["route_history"][0]["destination"]["label"], "Checkpoint 1")
        self.assertNotEqual(second["current_leg"]["destination"]["label"], "Checkpoint 1")
        self.assertAlmostEqual(second["current_leg"]["origin"]["lon"], first["current_leg"]["destination"]["lon"], places=6)

    def test_rest_journal_uses_a_street_map_and_does_not_list_nearby_places(self):
        now = [datetime(2026, 12, 18, 9, 0, tzinfo=ZONE)]
        loaded = []
        features = [{"name": "Plaza de la República", "category": "plaza", "distance_m": 60}]

        def feature_loader(point):
            loaded.append(point)
            return features

        with TemporaryDirectory() as folder:
            state = daily_walk.DailyWalkState(
                Path(folder) / "state.json", route_generator=make_generated_leg,
                feature_loader=feature_loader, clock=lambda: now[0],
                map_image_loader=lambda lat, lon: "/static/daily/rest-maps/test.png",
            )
            state.snapshot()
            now[0] += timedelta(hours=2)
            first = state.snapshot()
            second = state.snapshot()

        self.assertTrue(first["status"]["resting_now"])
        self.assertEqual(len(first["journal"]), 1)
        self.assertEqual(len(second["journal"]), 1)
        text = first["journal"][0]["text"]
        self.assertNotIn("Plaza de la República", text)
        self.assertNotIn("Nearby on the map", text)
        self.assertIn("map, not a photograph", text)
        self.assertIn("street-map view", text)
        self.assertEqual(first["journal"][0]["image"], "/static/daily/rest-maps/test.png")
        self.assertEqual(first["journal"][0]["features"], [])
        self.assertEqual(len(loaded), 0)
        self.assertEqual(first["journal"][0]["source"], "Esri street-map image")

    def test_nearby_lookup_falls_back_when_primary_overpass_is_unavailable(self):
        calls = []
        queries = []

        class Response:
            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def read(self):
                return b'{"elements":[{"type":"node","lat":-34.6038,"lon":-58.3817,"tags":{"name":"Cafe Test","amenity":"cafe"}}]}'

        def opener(request, timeout):
            calls.append(request.full_url)
            from urllib.parse import parse_qs
            queries.append(parse_qs(request.data.decode("utf-8")).get("data", [None])[0])
            if len(calls) == 1:
                raise OSError("primary mirror unavailable")
            return Response()

        result = daily_walk.fetch_nearby_features(
            [-58.3816296, -34.6037093], timeout=1,
            endpoints=["https://overpass.example/primary", "https://overpass.example/fallback"],
            opener=opener,
        )

        self.assertEqual(len(calls), 2)
        self.assertIn("out center;", queries[1])
        self.assertIn('["name"];);out center;', queries[1])
        self.assertEqual(result[0]["name"], "Cafe Test")
        self.assertEqual(result[0]["category"], "amenity: cafe")

    def test_vercel_blob_store_roundtrips_private_json_state(self):
        class FakeBlobAPI:
            def __init__(self):
                self.payload = None
                self.put_path = None
                self.put_options = None
                self.get_path = None
                self.get_access = None

            def put_blob(self, pathname, body, **options):
                self.put_path = pathname
                self.payload = body
                self.put_options = options
                return {"url": "https://example.invalid/state"}

            def get_blob(self, pathname, *, access):
                self.get_path = pathname
                self.get_access = access
                return None if self.payload is None else type("BlobResult", (), {"body": self.payload})()

        fake = FakeBlobAPI()
        state = {"version": 1, "settings": {"walk_block_minutes": 120}, "route_history": []}
        writer = daily_walk.VercelBlobStateStore(blob_api=fake, cache_seconds=0)
        writer.save(state)
        reader = daily_walk.VercelBlobStateStore(blob_api=fake, cache_seconds=0)

        self.assertEqual(reader.load(), state)
        self.assertEqual(fake.get_path, daily_walk.VERCEL_STATE_BLOB_PATH)
        self.assertEqual(fake.get_access, "private")
        self.assertEqual(fake.put_path, daily_walk.VERCEL_STATE_BLOB_PATH)
        self.assertEqual(fake.put_options["access"], "private")
        self.assertTrue(fake.put_options["allow_overwrite"])
        self.assertEqual(fake.put_options["content_type"], "application/json")

    def test_ascii_map_labels_origin_current_position_and_each_route(self):
        origin = {"label": "Obelisco", "lat": -34.6037, "lon": -58.3816}
        first_end = {"label": "One", "lat": -34.61, "lon": -58.37}
        second_end = {"label": "Two", "lat": -34.59, "lon": -58.36}
        routes = [
            {"date": "2026-12-17", "route": make_route(origin, first_end), "origin": origin, "destination": first_end},
            {"date": "2026-12-18", "route": make_route(first_end, second_end), "origin": first_end, "destination": second_end},
        ]

        drawing = daily_walk.ascii_route_map(routes, [-58.36, -34.59], origin)

        self.assertIn("O", drawing)
        self.assertIn("X", drawing)
        self.assertIn("1", drawing)
        self.assertIn("2", drawing)
        self.assertIn("N", drawing)

    def test_dashboard_poll_interval_is_five_minutes(self):
        script = (Path(daily_app.DAILY_STATIC_DIR) / "app.js").read_text(encoding="utf-8")
        self.assertIn("window.setInterval(refresh, 300_000)", script)
        self.assertIn("update every five minutes", script)

    def test_wsgi_serves_text_only_dashboard_health_and_state(self):
        now = datetime(2026, 12, 18, 9, 0, tzinfo=ZONE)
        with TemporaryDirectory() as folder:
            service = daily_walk.DailyWalkState(
                Path(folder) / "state.json", route_generator=make_generated_leg,
                feature_loader=lambda _point: [], clock=lambda: now,
            )
            app = daily_app.create_application(service, Path(daily_app.__file__).parent / "static" / "daily")
            status = {}

            def start_response(code, headers):
                status["code"] = code
                status["headers"] = dict(headers)

            body = b"".join(app({"REQUEST_METHOD": "GET", "PATH_INFO": "/", "QUERY_STRING": ""}, start_response))
            page = body.decode("utf-8")
            self.assertEqual(status["code"], "200 OK")
            self.assertIn("current position", page.lower())
            self.assertIn("ascii map", page.lower())
            self.assertIn("about this project", page.lower())
            self.assertNotIn("leaflet", page.lower())

            body = b"".join(app({"REQUEST_METHOD": "GET", "PATH_INFO": "/api/state", "QUERY_STRING": ""}, start_response))
            state = json.loads(body)
            self.assertEqual(status["code"], "200 OK")
            self.assertEqual(state["origin"]["label"], "Obelisco, Buenos Aires")
            self.assertEqual(state["current_leg"]["date"], "2026-12-18")

            app({"REQUEST_METHOD": "GET", "PATH_INFO": "/api/health", "QUERY_STRING": ""}, start_response)
            self.assertEqual(status["code"], "200 OK")


if __name__ == "__main__":
    unittest.main()
