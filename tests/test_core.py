import unittest
from datetime import datetime
from zoneinfo import ZoneInfo

import thewalk_core


class WalkingProgressTests(unittest.TestCase):
    def test_default_pace_advances_100m_per_90_seconds(self):
        distance_for_active_seconds = getattr(thewalk_core, "distance_for_active_seconds", None)
        self.assertTrue(callable(distance_for_active_seconds), "distance_for_active_seconds is not implemented")
        self.assertEqual(distance_for_active_seconds(90, 90, 1000), 100)

    def test_six_hour_night_rest_is_excluded_from_walk_time(self):
        active_seconds_between = getattr(thewalk_core, "active_seconds_between", None)
        self.assertTrue(callable(active_seconds_between), "active_seconds_between is not implemented")
        zone = ZoneInfo("America/Argentina/Buenos_Aires")
        start = datetime(2026, 6, 1, 22, 0, tzinfo=zone)
        end = datetime(2026, 6, 2, 7, 0, tzinfo=zone)
        self.assertEqual(active_seconds_between(start, end, 6, "23:00", zone.key), 3 * 60 * 60)

    def test_estimated_arrival_skips_nightly_rest_window(self):
        walking_finish_time = getattr(thewalk_core, "walking_finish_time", None)
        self.assertTrue(callable(walking_finish_time), "walking_finish_time is not implemented")
        zone = ZoneInfo("America/Argentina/Buenos_Aires")
        start = datetime(2026, 6, 1, 22, 0, tzinfo=zone)
        finish = walking_finish_time(start, 2 * 60 * 60, 6, "23:00", zone.key)
        self.assertEqual(finish, datetime(2026, 6, 2, 6, 0, tzinfo=zone))

    def test_current_coordinate_is_interpolated_along_route(self):
        position_at_distance = getattr(thewalk_core, "position_at_distance", None)
        self.assertTrue(callable(position_at_distance), "position_at_distance is not implemented")
        geometry = [[-58.38, -34.60], [-58.37, -34.60]]
        position = position_at_distance(geometry, 500, 1000)
        self.assertAlmostEqual(position[0], -58.375, places=6)
        self.assertAlmostEqual(position[1], -34.60, places=6)

    def test_osrm_route_becomes_dashboard_distance_and_turn_instructions(self):
        parse_osrm_response = getattr(thewalk_core, "parse_osrm_response", None)
        self.assertTrue(callable(parse_osrm_response), "parse_osrm_response is not implemented")
        payload = {
            "code": "Ok",
            "routes": [{
                "distance": 250,
                "duration": 300,
                "geometry": {"type": "LineString", "coordinates": [[-58.37, -34.60], [-58.36, -34.60]]},
                "legs": [{"steps": [
                    {"distance": 100, "duration": 120, "name": "Avenida de Mayo", "maneuver": {"type": "depart"}},
                    {"distance": 150, "duration": 180, "name": "Rivadavia", "maneuver": {"type": "turn", "modifier": "right"}},
                ]}],
            }],
        }
        route = parse_osrm_response(payload)
        self.assertEqual(route["distance_m"], 250)
        self.assertEqual(route["steps"][0]["instruction"], "Start walking on Avenida de Mayo")
        self.assertEqual(route["steps"][1]["instruction"], "Turn right onto Rivadavia")

    def test_trip_status_reports_accumulated_distance_and_remaining(self):
        trip_status = getattr(thewalk_core, "trip_status", None)
        self.assertTrue(callable(trip_status), "trip_status is not implemented")
        zone = ZoneInfo("America/Argentina/Buenos_Aires")
        started = datetime(2026, 6, 1, 20, 0, tzinfo=zone)
        now = datetime(2026, 6, 1, 22, 0, tzinfo=zone)
        route = {
            "distance_m": 20000,
            "geometry": [[-58.38, -34.60], [-58.20, -34.60]],
            "steps": [{"start_m": 0, "end_m": 20000, "distance_m": 20000}],
        }
        settings = {
            "pace_seconds_per_100m": 90,
            "rest_hours_per_night": 6,
            "rest_start_time": "23:00",
            "timezone": zone.key,
        }
        status = trip_status(route, settings, started, now)
        self.assertEqual(status["walking_seconds"], 7200)
        self.assertEqual(status["distance_m"], 8000)
        self.assertEqual(status["remaining_distance_m"], 12000)
        self.assertEqual(status["progress_percent"], 40)

    def test_completed_trip_stats_freeze_at_rest_adjusted_arrival(self):
        trip_status = getattr(thewalk_core, "trip_status", None)
        self.assertTrue(callable(trip_status), "trip_status is not implemented")
        zone = ZoneInfo("America/Argentina/Buenos_Aires")
        started = datetime(2026, 6, 1, 22, 0, tzinfo=zone)
        now = datetime(2026, 6, 2, 7, 0, tzinfo=zone)
        route = {"distance_m": 8000, "geometry": [[-58.38, -34.60], [-58.20, -34.60]], "steps": []}
        settings = {
            "pace_seconds_per_100m": 90,
            "rest_hours_per_night": 6,
            "rest_start_time": "23:00",
            "timezone": zone.key,
        }
        status = trip_status(route, settings, started, now)
        self.assertTrue(status["completed"])
        self.assertEqual(status["walking_seconds"], 7200)
        self.assertEqual(status["elapsed_seconds"], 8 * 60 * 60)
        self.assertEqual(status["rest_seconds"], 6 * 60 * 60)

    def test_trip_status_marks_scheduled_rest_as_stationary(self):
        trip_status = getattr(thewalk_core, "trip_status", None)
        self.assertTrue(callable(trip_status), "trip_status is not implemented")
        zone = ZoneInfo("America/Argentina/Buenos_Aires")
        started = datetime(2026, 6, 1, 22, 0, tzinfo=zone)
        now = datetime(2026, 6, 1, 23, 30, tzinfo=zone)
        route = {"distance_m": 20000, "geometry": [[-58.38, -34.60], [-58.20, -34.60]], "steps": []}
        settings = {
            "pace_seconds_per_100m": 90,
            "rest_hours_per_night": 6,
            "rest_start_time": "23:00",
            "timezone": zone.key,
        }
        status = trip_status(route, settings, started, now)
        self.assertTrue(status.get("resting_now", False), "status is missing the scheduled-rest flag")
        self.assertEqual(status["distance_m"], 4000)
        self.assertEqual(status["rest_seconds"], 1800)

    def test_settings_validate_pace_rest_window_and_timezone(self):
        validate_settings = getattr(thewalk_core, "validate_settings", None)
        self.assertTrue(callable(validate_settings), "validate_settings is not implemented")
        values = {
            "pace_seconds_per_100m": 90,
            "rest_hours_per_night": 6,
            "rest_start_time": "23:00",
            "timezone": "America/Argentina/Buenos_Aires",
        }
        self.assertEqual(validate_settings(values), values)
        with self.assertRaises(ValueError):
            validate_settings({**values, "rest_hours_per_night": 25})


if __name__ == "__main__":
    unittest.main()
