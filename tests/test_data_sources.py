from unittest.mock import Mock, patch
import unittest

from places import get_city_coordinates, get_places_near_city
from routing import get_walking_route
from weather import get_weather_forecast
from event_detector import weather_facts
from planning import normalize_places


class AdapterTests(unittest.TestCase):
    @patch("places.requests.get")
    def test_geocoding_uses_returned_coordinates(self, get):
        get.return_value.json.return_value = [{"display_name": "Rome", "lat": "41.9", "lon": "12.48"}]
        self.assertEqual(get_city_coordinates("Rome"), {"name": "Rome", "lat": 41.9, "lon": 12.48})
        self.assertEqual(get.call_args.kwargs["params"]["q"], "Rome")

    @patch("places.send_overpass_request")
    def test_places_and_exposure_heuristic(self, request):
        request.return_value = {"elements": [{"tags": {"name": "Museum", "tourism": "museum"},
                                             "center": {"lat": 41.9, "lon": 12.48}}]}
        places = normalize_places(get_places_near_city(41.9, 12.48))
        place = next(iter(places.values()))
        self.assertEqual(place.source, "OpenStreetMap")
        self.assertEqual(place.environment, "indoor")
        self.assertIn("unverified", place.environment_source)
        self.assertEqual(normalize_places([{"name": "bad", "lat": float("nan"), "lon": 1}]), {})

    @patch("weather.requests.get")
    def test_weather_fields_and_provenance(self, get):
        get.return_value.json.return_value = {"daily": {"time": ["2026-09-19"], "weather_code": [61],
            "temperature_2m_max": [24], "temperature_2m_min": [18],
            "precipitation_probability_max": [80], "precipitation_sum": [4]}}
        forecast = get_weather_forecast(41.9, 12.48)
        self.assertEqual(forecast[0]["rain_probability"], 80)
        fact = weather_facts(forecast)[0]
        self.assertEqual(fact.source, "Open-Meteo")
        self.assertFalse(fact.simulated)
        self.assertEqual((fact.valid_until-fact.observed_at).total_seconds(), 1800)

    @patch("routing.time.sleep")
    @patch("routing.requests.get")
    def test_routing_coordinates_and_legs(self, get, sleep):
        get.return_value.json.return_value = {"code": "Ok", "routes": [{"geometry": {
            "coordinates": [[12.48, 41.9], [12.49, 41.91]]}, "distance": 1000, "duration": 750,
            "legs": [{"distance": 1000, "duration": 750}]}]}
        route = get_walking_route([{"lat": 41.9, "lon": 12.48}, {"lat": 41.91, "lon": 12.49}])
        self.assertEqual(route["route_points"][0], [41.9, 12.48])
        self.assertEqual(route["legs"][0]["duration_s"], 750)
        self.assertIn("12.48,41.9;12.49,41.91", get.call_args.args[0])


if __name__ == "__main__":
    unittest.main()
