import os
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from api import Limit, create_app


class DeskTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        with patch.dict(
            os.environ, RETURNS_DB=directory.name + "/ledger.db", GROQ_API_KEY=""
        ):
            self.client = TestClient(create_app(), headers={"X-Workspace": "a" * 64})
        self.addCleanup(self.client.close)

    def request(self, message):
        response = self.client.post("/api/intake", json={"message": message})
        self.assertEqual(response.status_code, 200)
        return response.json()

    def cases(self):
        return self.client.get("/api/cases").json()

    def test_review_and_payment_are_separate(self):
        result = self.request("Refund $12.50 for A109")
        base = "/api/cases/" + result["case_id"]
        self.assertEqual(self.client.post(base + "/process").status_code, 409)
        self.assertEqual(self.request("Return A109")["status"], "existing_case")
        decision = dict(decision="approve", reviewer="Sam")
        self.assertEqual(
            self.client.post(base + "/review", json=decision).status_code, 200
        )
        self.assertEqual(
            self.client.post(base + "/review", json=decision).status_code, 409
        )
        self.assertIsNone(self.cases()[0]["ref"])
        for _ in range(2):
            self.assertEqual(
                self.client.post(base + "/process").json()["status"], "refunded"
            )
        self.assertIn(
            "refunded", self.request("Where is my refund for A109?")["explanation"]
        )
        (case,) = self.cases()
        self.assertEqual(case["amount"], 1250)
        self.assertEqual(len(case["events"]), 4)
        self.assertNotIn("workspace", case)
        self.assertTrue(case["ref"].startswith("sim_"))

    def test_workspace_scope_and_rejection(self):
        base = "/api/cases/" + self.request("Return A101")["case_id"]
        other = {"X-Workspace": "b" * 64}
        decision = dict(decision="reject", reviewer="Lee")
        self.assertEqual(self.client.get("/api/cases", headers=other).json(), [])
        self.assertEqual(
            self.client.post(
                base + "/review", json=decision, headers=other
            ).status_code,
            404,
        )
        self.assertEqual(
            self.client.post(base + "/review", json=decision).json()["status"],
            "rejected",
        )
        self.assertEqual(self.client.post(base + "/process").status_code, 409)

    def test_untrusted_fields_and_invalid_order_do_not_queue(self):
        for body in [
            {"message": "Refund A101", "approved": True},
            {"message": "   "},
            {"message": "a" * 501},
        ]:
            self.assertEqual(
                self.client.post("/api/intake", json=body).status_code, 422
            )
        self.assertEqual(
            self.client.post("/api/intake", json={"message": "a" * 5000}).status_code,
            413,
        )
        self.assertEqual(
            self.client.get("/api/cases", headers={"X-Workspace": "x"}).status_code, 422
        )
        self.assertIsNone(self.request("Return A102")["case_id"])
        self.assertEqual(self.cases(), [])

    @patch.object(Limit, "allow", return_value=False)
    def test_only_valid_workspace_writes_consume_quota(self, allow):
        data = {"message": "Return A101"}
        response = self.client.post(
            "/api/intake", json=data, headers={"X-Workspace": "invalid"}
        )
        self.assertEqual(response.status_code, 422)
        self.assertEqual(self.cases(), [])
        allow.assert_not_called()
        self.assertEqual(self.client.post("/api/intake", json=data).status_code, 429)
        allow.assert_called_once()

    def test_offline_and_ai_limit(self):
        self.assertFalse(self.client.get("/health").json()["ai_available"])
        result = self.client.post(
            "/api/intake", json={"message": "Return A101", "use_ai": True}
        )
        self.assertEqual(result.json()["source"], "fallback")
        limit = Limit(1, 60)
        with patch("api.time.monotonic", side_effect=[0, 59, 60]):
            self.assertEqual([limit.allow() for _ in range(3)], [True, False, True])
