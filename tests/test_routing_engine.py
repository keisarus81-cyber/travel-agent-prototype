from datetime import datetime, timedelta, timezone
import unittest
from unittest.mock import Mock, patch

import requests
from routing import get_route, get_driving_route, RoutingUnavailable
from routing_engine import RoutingEngine, RouteStatus, TravelMode

A = (41.9, 12.48)
B = (41.91, 12.49)
C = (41.92, 12.5)


class RoutingEngineTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 11, 27, tzinfo=timezone.utc)
        self.provider = Mock(return_value={"distance_m": 1200, "duration_s": 751})
        self.engine = RoutingEngine(route_provider=self.provider, clock=lambda: self.now)

    def test_lookup_is_offline_and_unknown_has_no_metrics(self):
        leg = self.engine.lookup(A, B)
        self.assertEqual(leg.status, RouteStatus.UNKNOWN)
        self.assertIsNone(leg.distance_m)
        self.assertIsNone(leg.duration_minutes)
        self.provider.assert_not_called()

    def test_verified_leg_and_cache(self):
        first = self.engine.fetch(A, B)
        self.assertEqual(first.status, RouteStatus.VERIFIED)
        self.assertEqual(first.distance_m, 1200)
        self.assertEqual(first.duration_minutes, 13)
        self.assertEqual(first.observed_at, self.now)
        self.assertEqual(first.valid_until, self.now + timedelta(hours=1))
        self.assertIs(first, self.engine.fetch(A, B))
        self.provider.assert_called_once()

    def test_reverse_direction_is_not_reused(self):
        self.engine.fetch(A, B)
        self.assertEqual(self.engine.lookup(B, A).status, RouteStatus.UNKNOWN)
        self.provider.return_value = {"distance_m": 2000, "duration_s": 1000}
        self.assertEqual(self.engine.fetch(B, A).distance_m, 2000)
        self.assertEqual(self.provider.call_count, 2)

    def test_driving_is_not_walking(self):
        self.engine.fetch(A, B)
        self.assertEqual(self.engine.lookup(A, B, TravelMode.DRIVING).status, RouteStatus.UNKNOWN)
        self.provider.return_value = {"distance_m": 3000, "duration_s": 300}
        self.assertEqual(self.engine.fetch(A, B, "driving").duration_minutes, 5)
        self.assertEqual(self.provider.call_args.args[1], "driving")
        self.assertEqual(self.engine.lookup(A, B).duration_minutes, 13)

    def test_expired_cache_is_unknown_until_refetched(self):
        self.engine.fetch(A, B)
        self.now += timedelta(hours=1)
        self.assertEqual(self.engine.lookup(A, B).status, RouteStatus.UNKNOWN)
        self.engine.fetch(A, B)
        self.assertEqual(self.provider.call_count, 2)

    def test_no_route_has_no_fallback(self):
        self.provider.return_value = None
        leg = self.engine.fetch(A, B)
        self.assertEqual(leg.status, RouteStatus.NO_ROUTE)
        self.assertIsNone(leg.duration_s)
        self.assertIs(leg, self.engine.fetch(A, B))
        self.provider.assert_called_once()

    def test_unavailable_not_cached_as_no_route(self):
        self.provider.side_effect = RoutingUnavailable("timeout")
        self.assertEqual(self.engine.fetch(A, B).status, RouteStatus.UNAVAILABLE)
        self.assertEqual(self.engine.lookup(A, B).status, RouteStatus.UNKNOWN)
        self.provider.side_effect = None
        self.assertEqual(self.engine.fetch(A, B).status, RouteStatus.VERIFIED)

    def test_malformed_metric_is_not_verified(self):
        for value in (float("nan"), -1, True, None, float("inf")):
            self.provider.return_value = {"distance_m": value, "duration_s": 500}
            self.assertEqual(self.engine.fetch(A, B).status, RouteStatus.UNAVAILABLE)

    def test_invalid_coordinates_and_mode_rejected_before_network(self):
        for origin, mode in [((91, 0), "walking"), (A, "teleport")]:
            with self.assertRaises(ValueError):
                self.engine.fetch(origin, B, mode)
        self.provider.assert_not_called()

    def test_matrix_does_not_call_provider(self):
        self.engine.fetch(A, B)
        table = self.engine.matrix({"a": A, "b": B, "c": C})
        self.assertEqual(table["a"]["b"].status, RouteStatus.VERIFIED)
        self.assertEqual(table["b"]["a"].status, RouteStatus.UNKNOWN)
        self.assertEqual(table["a"]["c"].status, RouteStatus.UNKNOWN)
        self.provider.assert_called_once()

    def test_cache_capacity(self):
        engine = RoutingEngine(max_entries=1, route_provider=self.provider)
        engine.fetch(A, B)
        engine.fetch(B, C)
        self.assertEqual(engine.lookup(A, B).status, RouteStatus.UNKNOWN)


class RoutingAdapterTests(unittest.TestCase):
    @patch("routing.time.sleep")
    @patch("routing.requests.get")
    def test_driving_uses_car_profile(self, get, sleep):
        get.return_value.json.return_value = {"code": "Ok", "routes": [{
            "geometry": {"coordinates": [[A[1], A[0]], [B[1], B[0]]]},
            "distance": 1200, "duration": 180, "legs": [{"distance": 1200, "duration": 180}]}]}
        route = get_driving_route([dict(zip(("lat", "lon"), p)) for p in (A, B)])
        self.assertIn("routed-car/route/v1/driving", get.call_args.args[0])
        self.assertEqual(route["duration_s"], 180)
        self.assertEqual(route["route_points"][0], list(A))

    @patch("routing.time.sleep")
    @patch("routing.requests.get")
    def test_provider_no_route_and_failure_are_distinct(self, get, sleep):
        points = [dict(zip(("lat", "lon"), p)) for p in (A, B)]
        get.return_value.json.return_value = {"code": "NoRoute"}
        self.assertIsNone(get_route(points))
        get.side_effect = requests.Timeout()
        with self.assertRaises(RoutingUnavailable):
            get_route(points)

    @patch("routing.time.sleep")
    @patch("routing.requests.get")
    def test_invalid_provider_payload_rejected(self, get, sleep):
        get.return_value.json.return_value = {"code": "Ok", "routes": []}
        with self.assertRaises(RoutingUnavailable):
            get_route([dict(zip(("lat", "lon"), p)) for p in (A, B)])


if __name__ == "__main__":
    unittest.main()
