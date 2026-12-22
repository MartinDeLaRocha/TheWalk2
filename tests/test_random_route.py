import unittest

try:
    import random_route
except ModuleNotFoundError:
    random_route = None


class SequenceRng:
    def __init__(self, values):
        self.values = list(values)

    def uniform(self, _low, _high):
        return self.values.pop(0)


def valid_route(origin, destination):
    return {
        "distance_m": 4200.0,
        "duration_s": 500.0,
        "geometry": [
            [origin["lon"], origin["lat"]],
            [destination["lon"], destination["lat"]],
        ],
        "steps": [{"instruction": "Continue on walkable street", "distance_m": 4200.0}],
    }


class RandomBearingRouteTests(unittest.TestCase):
    def test_bearing_destination_moves_east_for_ninety_degrees(self):
        destination_point = getattr(random_route, "destination_point", None) if random_route else None
        self.assertTrue(callable(destination_point), "destination_point is not implemented")

        point = destination_point(-34.6, -58.4, 90, 1000)

        self.assertGreater(point["lon"], -58.4)
        self.assertAlmostEqual(point["lat"], -34.6, places=3)

    def test_random_destination_rejects_far_snap_then_routes_to_snapped_walkway(self):
        choose = getattr(random_route, "generate_verified_waypoint", None) if random_route else None
        self.assertTrue(callable(choose), "generate_verified_waypoint is not implemented")
        origin = {"label": "start", "lat": -34.60, "lon": -58.40}
        rng = SequenceRng([90, 5000, 180, 4500])
        nearest_calls = []
        route_calls = []

        def nearest(candidate):
            nearest_calls.append(candidate)
            if len(nearest_calls) == 1:
                return {"location": [-58.39, -34.60], "distance_m": 320, "name": "too far"}
            return {"location": [-58.405, -34.64], "distance_m": 20, "name": "Walkable street"}

        def route_builder(route_origin, destination):
            route_calls.append((route_origin, destination))
            return valid_route(route_origin, destination)

        result = choose(
            origin,
            rng,
            nearest,
            route_builder,
            min_distance_m=4000,
            max_distance_m=6000,
            max_snap_distance_m=150,
            max_attempts=4,
        )

        self.assertEqual(result["attempts"], 2)
        self.assertEqual(result["snap_distance_m"], 20)
        self.assertEqual(result["destination"]["label"], "Walkable street")
        self.assertEqual(len(route_calls), 1)
        self.assertEqual(route_calls[0][1]["lon"], -58.405)

    def test_random_destination_retries_a_missing_or_invalid_walking_route(self):
        choose = getattr(random_route, "generate_verified_waypoint", None) if random_route else None
        self.assertTrue(callable(choose), "generate_verified_waypoint is not implemented")
        origin = {"label": "start", "lat": -34.60, "lon": -58.40}
        rng = SequenceRng([45, 5000, 135, 5000])
        route_calls = []

        def nearest(candidate):
            return {"location": [candidate["lon"], candidate["lat"]], "distance_m": 10, "name": "verified segment"}

        def route_builder(route_origin, destination):
            route_calls.append(destination)
            if len(route_calls) == 1:
                return {"distance_m": 0, "geometry": [[destination["lon"], destination["lat"]]], "steps": []}
            return valid_route(route_origin, destination)

        result = choose(origin, rng, nearest, route_builder, max_attempts=3)

        self.assertEqual(result["attempts"], 2)
        self.assertEqual(len(route_calls), 2)
        self.assertGreater(result["route"]["distance_m"], 0)
        self.assertGreaterEqual(len(result["route"]["geometry"]), 2)

    def test_random_destination_fails_after_maximum_unwalkable_candidates(self):
        choose = getattr(random_route, "generate_verified_waypoint", None) if random_route else None
        self.assertTrue(callable(choose), "generate_verified_waypoint is not implemented")
        origin = {"label": "start", "lat": -34.60, "lon": -58.40}
        rng = SequenceRng([0, 5000, 45, 5000, 90, 5000])
        calls = []

        def nearest(candidate):
            calls.append(candidate)
            return {"location": [candidate["lon"], candidate["lat"]], "distance_m": 900, "name": "distant"}

        with self.assertRaisesRegex(RuntimeError, "3 attempts"):
            random_route.generate_verified_waypoint(
                origin, rng, nearest, valid_route, max_snap_distance_m=100, max_attempts=3
            )
        self.assertEqual(len(calls), 3)

    def test_candidate_route_must_end_near_the_verified_destination(self):
        choose = getattr(random_route, "generate_verified_waypoint", None) if random_route else None
        self.assertTrue(callable(choose), "generate_verified_waypoint is not implemented")
        origin = {"label": "start", "lat": -34.60, "lon": -58.40}
        rng = SequenceRng([90, 5000, 180, 5000])
        route_calls = []

        def nearest(candidate):
            return {"location": [candidate["lon"], candidate["lat"]], "distance_m": 10, "name": "walkable"}

        def route_builder(route_origin, destination):
            route_calls.append(destination)
            if len(route_calls) == 1:
                return {
                    "distance_m": 1000,
                    "geometry": [[route_origin["lon"], route_origin["lat"]], [-58.0, -34.0]],
                    "steps": [{"instruction": "wrong endpoint"}],
                }
            return valid_route(route_origin, destination)

        result = choose(origin, rng, nearest, route_builder, max_attempts=3)

        self.assertEqual(result["attempts"], 2)
        self.assertEqual(len(route_calls), 2)


if __name__ == "__main__":
    unittest.main()
