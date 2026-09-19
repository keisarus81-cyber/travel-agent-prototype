from pathlib import Path
import unittest
from unittest.mock import patch

from streamlit.testing.v1 import AppTest


APP = str(Path(__file__).resolve().parents[1] / "app.py")


def widget(widgets, label):
    return next(w for w in widgets if w.label == label)


class AppTests(unittest.TestCase):
    def start_demo(self):
        app = AppTest.from_file(APP, default_timeout=15).run()
        self.assertEqual(len(app.exception), 0)
        widget(app.button, "Load offline demo").click().run()
        self.assertEqual(len(app.exception), 0)
        return app

    def test_demo_approval_apply_and_undo(self):
        with patch("requests.get", side_effect=AssertionError("Offline test must not call network")), \
             patch("requests.post", side_effect=AssertionError("Offline test must not call network")):
            app = self.start_demo()
            original = app.session_state.trip.itinerary[0].place_id
            widget(app.button, "Simulate and evaluate").click().run()
            self.assertEqual(len(app.exception), 0)
            self.assertEqual(app.session_state.evaluation.autonomy.decision.value, "ASK")
            widget(app.button, "Approve selected change").click().run()
            self.assertEqual(len(app.exception), 0)
            self.assertNotEqual(app.session_state.trip.itinerary[0].place_id, original)
            self.assertTrue(app.session_state.evaluation.applied)
            widget(app.button, "Undo last change").click().run()
            self.assertEqual(len(app.exception), 0)
            self.assertEqual(app.session_state.trip.itinerary[0].place_id, original)
            self.assertEqual([e["outcome"] for e in app.session_state.taste.evidence], ["accepted", "undone"])

    def test_rejection_and_protected_closure(self):
        app = self.start_demo()
        widget(app.button, "Simulate and evaluate").click().run()
        widget(app.button, "Reject selected change").click().run()
        self.assertEqual(app.session_state.taste.evidence[0]["outcome"], "rejected")
        widget(app.selectbox, "Affected activity").select("a2")
        widget(app.selectbox, "Event scenario").select("closure")
        widget(app.button, "Simulate and evaluate").click().run()
        self.assertEqual(len(app.exception), 0)
        self.assertEqual(app.session_state.evaluation.autonomy.decision.value, "BLOCK")

    def test_find_and_build_with_mocked_apis(self):
        data = [{"name": "Park", "category": "park", "lat": 41.9, "lon": 12.48},
                {"name": "Museum", "category": "museum", "lat": 41.902, "lon": 12.481}]
        with patch("places.get_city_coordinates", return_value={"name": "Rome", "lat": 41.9, "lon": 12.48}), \
             patch("places.get_places_near_city", return_value=data), \
             patch("weather.get_weather_forecast", return_value=[]):
            app = AppTest.from_file(APP, default_timeout=15).run()
            widget(app.text_input, "Destination").input("Rome")
            widget(app.button, "Find real places").click().run()
            self.assertEqual(len(app.exception), 0)
            widget(app.button, "Build itinerary").click().run()
            self.assertEqual(len(app.exception), 0)
            self.assertEqual(len(app.session_state.trip.itinerary), 2)
            self.assertFalse(app.session_state.demo)

    def test_auto_timing_change_and_no_change(self):
        app = self.start_demo()
        widget(app.selectbox, "Event scenario").select("small_delay")
        widget(app.button, "Simulate and evaluate").click().run()
        self.assertEqual(len(app.exception), 0)
        self.assertEqual(app.session_state.evaluation.autonomy.decision.value, "AUTO")
        self.assertEqual(app.session_state.trip.itinerary[0].start_time, "10:20")
        widget(app.selectbox, "Event scenario").select("small_weather_change")
        widget(app.button, "Simulate and evaluate").click().run()
        self.assertEqual(app.session_state.evaluation.decision.outcome, "NO_CHANGE")
        self.assertEqual(len(app.exception), 0)

    def test_map_uses_updated_trip_state(self):
        with patch("folium.Marker") as marker:
            app = self.start_demo()
            widget(app.button, "Simulate and evaluate").click().run()
            widget(app.button, "Approve selected change").click().run()
            widget(app.checkbox, "Show day maps").check().run()
            self.assertEqual(len(app.exception), 0)
            actual_coordinates = [call.args[0] for call in marker.call_args_list]
            expected = [[a.lat, a.lon] for a in app.session_state.trip.itinerary]
            self.assertEqual(actual_coordinates, expected)


if __name__ == "__main__":
    unittest.main()
