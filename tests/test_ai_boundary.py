import json
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from ai_planner import parse_candidates, plan_trip_with_ai, propose_candidates
from constraints import validate_candidate
from tests.test_decisions import context


class AIBoundaryTests(unittest.TestCase):
    def client(self, payload, status="completed"):
        client = Mock()
        client.responses.create.return_value = SimpleNamespace(status=status, output_text=json.dumps(payload))
        return client

    def row(self):
        return {"candidate_id": "local-change", "action_type": "SHIFT_ACTIVITY", "affected_activity_ids": ["a1"],
                "proposed_changes": [{"activity_id": "a1", "day": None, "start_time": "10:45", "replacement_place_id": None}],
                "reasoning": "Respond to supplied delay", "assumptions": [], "facts_used": []}

    def test_responses_api_uses_strict_json_and_configured_model(self):
        ctx = context("delay")
        row = self.row()
        row["facts_used"] = ctx.event.facts_used
        client = self.client({"candidates": [row]})
        with patch.dict("os.environ", {"OPENAI_MODEL": "configured-model"}):
            result = propose_candidates(ctx, client)
        self.assertEqual(len(result["candidates"]), 1)
        args = client.responses.create.call_args.kwargs
        self.assertEqual(args["model"], "configured-model")
        self.assertEqual(args["text"]["format"]["type"], "json_schema")
        self.assertTrue(args["text"]["format"]["strict"])
        self.assertFalse(args["store"])
        self.assertEqual(json.loads(args["input"])["event"]["activity_id"], "a1")
        self.assertEqual(validate_candidate(ctx, result["candidates"][0]), [])

    def test_hallucinated_fact_is_not_accepted(self):
        ctx = context("delay")
        row = self.row()
        row["facts_used"] = ctx.event.facts_used + ["invented-opening-hours"]
        candidate = propose_candidates(ctx, self.client({"candidates": [row]}))["candidates"][0]
        self.assertTrue(validate_candidate(ctx, candidate))

    def test_unknown_fact_fields_rejected(self):
        row = self.row()
        row["opening_hours"] = "09:00–18:00"
        with self.assertRaises(ValueError):
            parse_candidates({"candidates": [row]})

    def test_malformed_patch_types_rejected(self):
        row = self.row()
        row["proposed_changes"][0]["day"] = True
        with self.assertRaises(ValueError):
            parse_candidates({"candidates": [row]})

    def test_refusal_incomplete_and_failure_fall_back(self):
        ctx = context()
        for client in [self.client({}, "incomplete"), self.client({"refusal": "cannot comply"})]:
            self.assertEqual(propose_candidates(ctx, client)["candidates"], [])
        client = Mock()
        client.responses.create.side_effect = RuntimeError("sensitive internal details")
        result = propose_candidates(ctx, client)
        self.assertEqual(result["candidates"], [])
        self.assertNotIn("sensitive", result["message"])

    def test_initial_plan_response_and_validation_error(self):
        ctx = {"destination": "Rome", "number_of_days": 1, "places": [{"id": "p1"}],
               "slots": [{"id": "a1"}]}
        client = self.client({"plan": [{"activity_id": "a1", "place_id": "p1"}]})
        self.assertEqual(plan_trip_with_ai(ctx, client)["status"], "ok")
        self.assertEqual(plan_trip_with_ai({"destination": ""}, client)["status"], "error")


if __name__ == "__main__":
    unittest.main()
